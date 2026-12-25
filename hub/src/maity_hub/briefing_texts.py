"""The briefing texts of an account and of a project (docs/api.md §6.28).

A human writes texts once on the account, for every project in their namespace: a global
briefing, a briefing per built-in role and a guide per trust and per built-in role, the guide
replacing the hub's default. A project replaces them with its own texts, and adds its project
briefing and the texts of its own roles. Every text keeps each version, a removal included;
an event says only that a text changed (`briefing_changed`, §8.2). No text changes a scope.

This module stores and checks the texts; `briefing_layers` assembles them into the layers an
agent receives, and `briefing_firewall` tells another owner's agent's owner of a change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, insert, or_, select, update

from maity_hub import briefings, clock, events, project_roles, scopes
from maity_hub import tables as t
from maity_hub.clock import ts
from maity_hub.errors import invalid
from maity_hub.plain_text import plain

ACCOUNT, PROJECT = "account", "project"
# The trusts a guide is written for (§6.28): never `owner`, whose guide is none (§5.2).
TRUSTS = ("admin", "member", "guest")
# Characters, as the Markdown bodies of §1.7 are counted: a guide 2 KiB, a global and a role
# briefing 8 KiB, the project's briefing 16 KiB.
GUIDE_MAX, GLOBAL_MAX, ROLE_MAX, PROJECT_MAX = 2048, 8192, 8192, 16384
RED_TEAM_GUIDE = "guides.role.red-team"
# What a read sent back may carry beside `markdown`: the hub's facts, ignored as the onboarding
# setting ignores them (§6.1).
READ_BACK = frozenset({"version", "updated_at", "by"})


@dataclass(frozen=True)
class Text:
    """One stored text as it stands: `markdown` None once removed."""

    scope: str
    scope_id: str
    path: str
    markdown: str | None
    version: int
    by_kind: str
    by_id: str | None
    updated_at: datetime


def _text(row: Any) -> Text:
    return Text(
        row.scope,
        row.scope_id,
        row.path,
        row.markdown,
        row.version,
        row.by_kind,
        row.by_id,
        getattr(row, "updated_at", None) or row.at,
    )


def head_of(scope: str) -> str:
    """The key of the scope's own text: `global` on an account, `project` in a project."""
    return "global" if scope == ACCOUNT else "project"


def layer_of(path: str) -> str:
    """The layer a text is (§6.28): its path's first part names it."""
    if path == "global":
        return "owner_global"
    if path == "project":
        return "project"
    if path.startswith("roles."):
        return "role"
    if path.startswith("guides.trust."):
        return "guide_trust"
    return "guide_role"


def cap_of(path: str) -> int:
    if path.startswith("guides."):
        return GUIDE_MAX
    if path == "project":
        return PROJECT_MAX
    return GLOBAL_MAX if path == "global" else ROLE_MAX


def role_keys(scope: str, project: Any | None) -> list[str]:
    """The roles a role briefing or a role guide is written for: the built-in roles (§2.3,
    `proxy` included), and in a project its own roles too."""
    keys = list(scopes.ROLES)
    if scope == PROJECT and project is not None:
        keys += [name for name in project_roles.names(project) if name not in keys]
    return keys


def known(scope: str, path: str, project: Any | None = None) -> bool:
    """Whether `path` names a text of the scope (§6.28)."""
    if path == head_of(scope):
        return True
    for prefix, keys in (
        ("roles.", role_keys(scope, project)),
        ("guides.role.", role_keys(scope, project)),
        ("guides.trust.", list(TRUSTS)),
    ):
        if path.startswith(prefix):
            return path[len(prefix) :] in keys
    return False


# --- reading ----------------------------------------------------------------------------------


def load(conn: Connection, owners: list[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Text]]:
    """The current texts of each `(scope, scope_id)`, by path, in one query; a scope without
    texts maps to `{}`."""
    found: dict[tuple[str, str], dict[str, Text]] = {key: {} for key in owners}
    if not owners:
        return found
    c = t.briefing_text.c
    rows = conn.execute(
        select(t.briefing_text).where(
            or_(*((c.scope == scope) & (c.scope_id == scope_id) for scope, scope_id in owners))
        )
    ).all()
    for row in rows:
        found[(row.scope, row.scope_id)][row.path] = _text(row)
    return found


def load_one(conn: Connection, scope: str, scope_id: str) -> dict[str, Text]:
    return load(conn, [(scope, scope_id)])[(scope, scope_id)]


def version_of(conn: Connection, scope: str, scope_id: str, path: str, version: int) -> Text | None:
    """One version of a text, as it was written."""
    c = t.briefing_text_version.c
    row = conn.execute(
        select(t.briefing_text_version).where(
            c.scope == scope, c.scope_id == scope_id, c.path == path, c.version == version
        )
    ).first()
    return None if row is None else _text(row)


def writers_of(conn: Connection, texts: list[Text]) -> dict[str, dict[str, Any]]:
    """`{kind, id, handle}` of each human or agent writer of `texts`."""
    return briefings.writers(conn, {x.by_id for x in texts if x.by_id and x.by_kind != "hub"})


def by_view(text: Text, writers: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """A text's `by` (§5.2): `{kind: hub}` for the hub, `{kind, id, handle}` for a person or an
    agent, None when the writer is not known (a stored guide whose writer no longer resolves)."""
    if text.by_kind == "hub":
        return {"kind": "hub"}
    if text.by_id is None:
        return None
    return writers.get(text.by_id)


def view(scope: str, texts: dict[str, Text], conn: Connection) -> dict[str, Any]:
    """`GET /me/briefings` or `GET …/briefings` (§6.28): each text that is set, nested by its
    path. A project's texts carry `by`; an account's are its human's own."""
    writers = writers_of(conn, list(texts.values())) if scope == PROJECT else {}
    shaped: dict[str, Any] = {"roles": {}, "guides": {"trust": {}, "role": {}}}
    for path in sorted(texts):
        text = texts[path]
        if text.markdown is None:
            continue
        item: dict[str, Any] = {"markdown": text.markdown, "version": text.version}
        if scope == PROJECT:
            item["by"] = by_view(text, writers)
        item["updated_at"] = ts(text.updated_at)
        parts = path.split(".")
        if len(parts) == 1:
            shaped[path] = item
        elif parts[0] == "roles":
            shaped["roles"][parts[1]] = item
        else:
            shaped["guides"][parts[1]][".".join(parts[2:])] = item
    return shaped


def versions(
    conn: Connection,
    scope: str,
    scope_id: str,
    path: str,
    before: int | None,
    limit: int,
) -> dict[str, Any]:
    """`GET …/briefings/versions?text=` (§6.28): newest first, paged by version as the
    preferences' versions are (§19.4); a project's carry `by`."""
    c = t.briefing_text_version.c
    query = select(t.briefing_text_version).where(
        c.scope == scope, c.scope_id == scope_id, c.path == path
    )
    if before is not None:
        query = query.where(c.version < before)
    rows = [_text(r) for r in conn.execute(query.order_by(c.version.desc()).limit(limit + 1))]
    page = rows[:limit]
    writers = writers_of(conn, page) if scope == PROJECT else {}
    items = []
    for text in page:
        item: dict[str, Any] = {"version": text.version, "markdown": text.markdown}
        if scope == PROJECT:
            item["by"] = by_view(text, writers)
        item["at"] = ts(text.updated_at)
        items.append(item)
    return {"items": items, "next_cursor": str(page[-1].version) if len(rows) > limit else None}


# --- writing ----------------------------------------------------------------------------------


def is_plain(markdown: str) -> bool:
    """The one check every briefing text passes before it is stored, by whichever route: plain
    text of several lines (§1.7.1, line feed and tab kept), as the preferences are. An agent
    reads it, so nothing in it may hide from the human who wrote it or who consents to it; a
    NUL is no text either. `parse` (the briefing routes) asks it; the onboarding setting takes
    no briefing since the layers (§6.1, `moved`)."""
    return plain(markdown, keep="\n\t")


def parse(scope: str, body: Any, project: Any | None = None) -> dict[str, str | None]:
    """A `PATCH` body (§6.28) as `{path: markdown or None}`: each text `{"markdown": "…"}` to
    set it or `null` to remove it; an empty text removes it too. Every error at once, as
    `invalid` with `details.fields.<path>`: `unknown` for a key the scope does not have,
    `too_long` past the text's cap, `control_character` for a character the plain-text rule
    refuses (§1.7.1; line feed and tab stay), `format` for anything that is not such a text."""
    errors: dict[str, str] = {}
    found: dict[str, str | None] = {}
    if not isinstance(body, dict):
        raise invalid({"body": "format"})

    def one(path: str, value: Any) -> None:
        if not known(scope, path, project):
            errors[path] = "unknown"
            return
        if value is None:
            found[path] = None
            return
        if not isinstance(value, dict) or not isinstance(value.get("markdown"), str):
            errors[path] = "format"
            return
        extra = set(value) - {"markdown"} - READ_BACK
        if extra:
            errors[path] = "format"
            return
        markdown = value["markdown"]
        if len(markdown) > cap_of(path):
            errors[path] = "too_long"
            return
        if not is_plain(markdown):
            errors[path] = "control_character"
            return
        found[path] = markdown or None

    for key, value in body.items():
        if key == head_of(scope):
            one(key, value)
        elif key == "roles" and isinstance(value, dict):
            for role, text in value.items():
                one(f"roles.{role}", text)
        elif key == "guides" and isinstance(value, dict):
            for kind, texts in value.items():
                if kind not in ("trust", "role") or not isinstance(texts, dict):
                    errors[f"guides.{kind}"] = (
                        "unknown" if kind not in ("trust", "role") else "format"
                    )
                    continue
                for name, text in texts.items():
                    one(f"guides.{kind}.{name}", text)
        elif key in ("roles", "guides"):
            errors[key] = "format"
        else:
            errors[key] = "unknown"
    if errors:
        raise invalid(errors)
    return found


def write(
    conn: Connection,
    scope: str,
    scope_id: str,
    path: str,
    markdown: str | None,
    by: tuple[str, str | None],
) -> Text | None:
    """The next version of one text, or None when it would not change (the same text, or a
    removal of a text that is not set). The caller holds the lock of the scope's owner: the
    human's row for an account, the project's row for a project."""
    c = t.briefing_text.c
    row = conn.execute(
        select(t.briefing_text).where(c.scope == scope, c.scope_id == scope_id, c.path == path)
    ).first()
    if (row.markdown if row is not None else None) == markdown:
        return None
    now = clock.now()
    version = row.version + 1 if row is not None else 1
    values = {
        "markdown": markdown,
        "version": version,
        "by_kind": by[0],
        "by_id": by[1],
    }
    if row is None:
        conn.execute(
            insert(t.briefing_text).values(
                scope=scope, scope_id=scope_id, path=path, updated_at=now, **values
            )
        )
    else:
        conn.execute(
            update(t.briefing_text)
            .where(c.scope == scope, c.scope_id == scope_id, c.path == path)
            .values(updated_at=now, **values)
        )
    conn.execute(
        insert(t.briefing_text_version).values(
            scope=scope, scope_id=scope_id, path=path, at=now, **values
        )
    )
    return Text(scope, scope_id, path, markdown, version, by[0], by[1], now)


def seed_onboarding(conn: Connection, project: Any) -> None:
    """A project with an onboarding briefing (§6.1) and no `project` text yet, as an older pod
    can leave it during a rolling deploy, gets that briefing as its `project` text first, with
    the setting's version and writer: before anything is compared or written, so the text the
    agents had is a stored version a hold can keep, never the setting that the write changes
    next (the backfill's own copy, for a row it did not see)."""
    c = t.briefing_text.c
    found = conn.execute(
        select(c.version).where(c.scope == PROJECT, c.scope_id == project.id, c.path == "project")
    ).first()
    value = (project.settings or {}).get("onboarding")
    if found is not None or not isinstance(value, dict) or not value.get("briefing"):
        return
    stored = value.get("by")
    by: dict[str, Any] = stored if isinstance(stored, dict) else {}
    kind = str(by["kind"]) if by.get("kind") in ("human", "agent", "hub") else "unknown"
    principal = by.get("id") if kind in ("human", "agent") else None
    version = value.get("version")
    values = {
        "scope": PROJECT,
        "scope_id": project.id,
        "path": "project",
        "markdown": value["briefing"],
        "version": (
            version
            if isinstance(version, int) and not isinstance(version, bool) and version > 0
            else 1
        ),
        "by_kind": kind,
        "by_id": principal if isinstance(principal, str) else None,
    }
    now = clock.now()
    conn.execute(insert(t.briefing_text).values(updated_at=now, **values))
    conn.execute(insert(t.briefing_text_version).values(at=now, **values))


# The rollback mirror, until 0.1.6 (hub/context/briefings.md 6488d96d): the setting's
# `briefing` is kept equal to the `project` text, never read and never shown
# (`onboarding.settings` leaves it out; the setting refuses it as `moved`). A 0.1.4 hub after a
# rollback (never beside this one: the upgrade takes the full stop of
# `deploy/scripts/helm-upgrade.sh`) shows the copy in its setting and writes the `briefing` of
# each `PATCH` of the setting as the next `project` text: a request that sends back the briefing
# it read, as its dashboard's form does, writes the same text and changes nothing; one that
# sends the setting without a briefing still removes the text, as 0.1.4 always did (6488d96d,
# "What it does not cover"). A removed text (a null version) and an empty one,
# which `parse` stores as a removal, have no copy: 0.1.4 writes `markdown or None`, a removal
# of a removed text, which `write` leaves as it is.
MIRROR_DEFAULT = {"check_in_with": "coordinator"}


def project_markdown(conn: Connection, project_id: str) -> str | None:
    """The `project` text as it applies, None where none is set or it was removed."""
    c = t.briefing_text.c
    found: str | None = conn.execute(
        select(c.markdown).where(c.scope == PROJECT, c.scope_id == project_id, c.path == "project")
    ).scalar()
    return found or None


def mirrored(value: Any, markdown: str | None) -> Any:
    """The onboarding setting `value` with its `briefing` copy set to `markdown`, or removed. A
    project without the key that has a text gets the default setting with the copy: it reads as
    the default on both versions (`{"check_in_with": "coordinator"}`); when the text goes, that
    default goes with it (`mirror_only`), so the key is absent again."""
    if not isinstance(value, dict):
        if markdown is None:
            return value
        value = dict(MIRROR_DEFAULT)
    elif markdown is None and mirror_only(value):
        return None  # the default the copy alone made goes with the copy: no key, as before
    out = {k: v for k, v in value.items() if k != "briefing"}
    if markdown is not None:
        out["briefing"] = markdown
    return out


def mirror_only(value: Any) -> bool:
    """A stored onboarding value that is the default with the copy alone (`mirrored(None, …)`):
    no version, the default check-in, the copy. It reads as no key at all, so a reset to the
    default (`null`) finds nothing to change."""
    return (
        isinstance(value, dict)
        and set(value) <= {"check_in_with", "briefing"}
        and value.get("check_in_with") == MIRROR_DEFAULT["check_in_with"]
    )


def mirror_onboarding(conn: Connection, project_id: str) -> None:
    """After a write of the `project` text: the setting's copy follows it, silently (no version
    of the setting, no event: no member reads it). The caller holds the project's lock."""
    row = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    settings = dict(row.settings or {})
    value = mirrored(settings.get("onboarding"), project_markdown(conn, project_id))
    if value == settings.get("onboarding"):
        return
    if value is None:
        settings.pop("onboarding", None)
    else:
        settings["onboarding"] = value
    conn.execute(update(t.project).where(t.project.c.id == project_id).values(settings=settings))


def warnings_of(changed: list[Text]) -> list[dict[str, str]]:
    """The red team's guide (§6.28): set or removed, the change applies and is answered with
    this warning, since that text is today the only guard on its targets."""
    if any(text.path == RED_TEAM_GUIDE for text in changed):
        return [{"path": RED_TEAM_GUIDE, "code": "red_team_guard"}]
    return []


def namespace_projects(conn: Connection, human_id: str) -> list[str]:
    """The ids of the projects in a human's namespace, the ones an account text reaches."""
    return list(
        conn.execute(
            select(t.project.c.id)
            .where(t.project.c.owner_human_id == human_id)
            .order_by(t.project.c.id)
        ).scalars()
    )


def announce(
    conn: Connection,
    text: Text,
    project_ids: list[str],
    actor_of: Any = None,
) -> None:
    """`briefing_changed` (§8.2) in each project the text reaches: `all`, `{scope, text,
    version}`, never the text. It wakes nobody; the next resume carries the new text."""
    for project_id in project_ids:
        events.emit(
            conn,
            project_id,
            "briefing_changed",
            ["all"],
            {"scope": text.scope, "text": text.path, "version": text.version},
            actor=actor_of(project_id) if actor_of is not None else None,
            subject=("briefing", f"{text.scope}:{text.path}"),
        )
