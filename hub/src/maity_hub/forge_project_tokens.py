"""A GitLab project's access token, the one grant of a GitLab project (docs/api.md §17.4.1).

GitLab has no App installation: the namespace owner (for an organisation's project one of its
owners) gives the hub a project access token of the project's own repository, role Reporter or
higher, scope `read_api` and nothing else. This module holds what the hub keeps of it:

- the check before anything is stored (`judge`), on what GitLab says of the token
  (`gitlab.read_token`);
- the conditional save (`save`): stored only while the project's `repository.url` and its
  namespace owner are still what the check started from;
- the binding to that URL: every change or clearing of `repository.url`, and a transfer,
  removes the token (`unbind`);
- what a read may use (`grant`): the token only while the repository is confirmed by the very
  human who set it, a token GitLab refused (an expired one included: GitLab decides, never
  the stored `expires_at`) answers `token_rejected`, and one the instance key no longer opens
  counts as none.

The token is a credential. It is sealed with `MAITY_SECRET_KEY` under associated data naming
the field and the project, so a sealed value copied into another project's row does not open;
`maity-hub rekey` reseals it. It is never in an answer, an event, the log or the export, and no
agent sets or reads it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import clock, events, forge, gitlab, namespace, orgs, secretbox
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid, probe_not_configured
from maity_hub.forge_access import grants_of, note_via

FIELD = "forge_project_token"
EVENT = "forge_token_changed"
AUDIENCE = ["trust:owner", "trust:admin"]  # as `forge_webhook_changed` (§17.12)
READ_API = "read_api"

# GitLab's numeric access levels, by the fixed lowercase names `details.role` may carry: no
# string of GitLab's own reaches an answer (§17.4.1). A level not listed here is `unknown`.
ROLES: dict[int, str] = {
    0: "no_access",
    5: "minimal_access",
    10: "guest",
    15: "planner",
    20: "reporter",
    30: "developer",
    40: "maintainer",
    50: "owner",
}
REPORTER = 20


def field(project_id: str) -> str:
    """The associated data of a project's sealed token: the field and the project."""
    return f"{FIELD}:{project_id}"


def role_name(level: int | None) -> str:
    """`details.role` for GitLab's numeric access level: a name of `ROLES`, else `unknown`."""
    return ROLES.get(level, "unknown") if level is not None else "unknown"


# --- which projects take one ------------------------------------------------------------


def gitlab_refusal(hosts: tuple[tuple[str, str], ...], project: Any) -> str | None:
    """None for a GitLab project: the host of its `repository.url` is on the operator's read
    list with kind `gitlab` (§17.4.1, §16.14). Otherwise the reason of its `409
    probe_not_configured`: `host_not_listed` exactly where the probe's gate says so
    (`forge.gate_reason`: a host the list does not name at all, GitLab by its name or by
    `settings.repository_forge`), `forge_not_gitlab` for any other repository, a URL that
    names none and a host the list gives another kind included (that kind wins over the
    name). The URL is read as creation stores one (`target`), so a row stored before URLs were
    normalised is judged by its host, not by its spelling."""
    found = target(project.repository_url)
    if found is None:
        return "forge_not_gitlab"
    stored = "https://{}/{}".format(*found)
    if forge.gitlab_project(stored, hosts):
        return None
    setting = (project.settings or {}).get("repository_forge")
    if forge.gate_reason(stored, hosts, setting) == forge.HOST_NOT_LISTED:
        return forge.HOST_NOT_LISTED
    return "forge_not_gitlab"


def target(url: str | None) -> tuple[str, str] | None:
    """The host and the project's full path that GitLab is asked at for a repository URL, the
    URL first written as creation stores one (§6.1: the host in lower case, one trailing slash
    and a `.git` dropped); None for a URL that names no repository (a row stored before the
    check, or none at all)."""
    if url is None:
        return None
    try:
        stored = forge.stored_repository_url(url)
    except forge.RepositoryURLError:
        return None
    host, _, path = stored.removeprefix("https://").partition("/")
    return host, path


def repository_changed(url: str | None) -> ApiError:
    """`409 conflict`, `repository_changed`: the URL the owner saw is not the project's, or
    stopped being it while the token was checked (§17.4.1)."""
    return ApiError(
        409,
        "conflict",
        "the project's repository is not the one the token was checked for",
        {"reason": "repository_changed", "url": url},
    )


# --- the check --------------------------------------------------------------------------


def judge(read: gitlab.TokenRead) -> None:
    """Refuse a token GitLab described but the hub does not take (§17.4.1), as
    `invalid` on `token`: not a project access token of this project (a group or personal
    token included) `not_a_project_token`; inactive or without `read_api` `rejected`; with any
    scope beside it `too_broad`; with a role below Reporter `rejected` with `details.role`."""
    own = (
        read.kind == "project"
        and read.token_project_id is not None
        and read.token_project_id == read.project_id
    )
    if not own:
        raise invalid(
            {"token": "not_a_project_token"}, "not a project access token of this project"
        )
    if not read.active or READ_API not in read.scopes:
        raise invalid({"token": "rejected"}, "GitLab does not accept the token with read_api")
    if set(read.scopes) != {READ_API}:
        raise invalid({"token": "too_broad"}, "the token may have the scope read_api alone")
    level = read.access_level
    if level is None or level not in ROLES or level < REPORTER:
        raise ApiError(
            400,
            "invalid",
            "the token's role in the project is below Reporter",
            {"fields": {"token": "rejected"}, "role": role_name(level)},
        )


def check(url: str, token: str, hosts: tuple[tuple[str, str], ...]) -> gitlab.TokenRead:
    """Ask GitLab about `token` for the repository at `url`, the URL the owner checked: every
    request goes to that URL's host alone, a host on the operator's list `hosts` (§17.4.1). A
    refused or unacceptable token is `invalid`; a project GitLab answers under another path is
    `409 probe_not_configured`, `repository_moved` (§11.4); `forge.ForgeUnavailableError`
    when GitLab does not answer. Makes GitLab reads: no connection is held."""
    found = target(url)
    if found is None:  # `gitlab_refusal` refused it before; never sent anywhere
        raise probe_not_configured("forge_not_gitlab")
    try:
        read = gitlab.read_token(found[0], found[1], token, hosts)
    except gitlab.TokenRefusedError:
        raise invalid({"token": "rejected"}, "GitLab refused the token") from None
    except forge.NotCoveredError as refused:
        if refused.reason == "repository_moved":
            raise probe_not_configured("repository_moved") from None
        raise
    judge(read)
    return read


# --- the store --------------------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    """What `PUT` checked when it started: the save stores only while it still holds."""

    project_id: str
    url: str
    owner_id: str  # the namespace owner, a human's or an organisation's id
    org_id: str | None
    human_id: str  # who sets it


def _opens(key: bytes | None, project_id: str, sealed: bytes) -> bytes | None:
    if key is None:
        return None
    try:
        return secretbox.open_either(key, field(project_id), sealed)
    except secretbox.SealedError:
        return None


def unconfigured() -> dict[str, Any]:
    return {
        "configured": False,
        "url": None,
        "set_at": None,
        "set_by": None,
        "expires_at": None,
        "scopes": None,
        "last_result": None,
    }


def _row(conn: Connection, project_id: str) -> Any:
    return conn.execute(
        select(t.forge_project_token).where(t.forge_project_token.c.project_id == project_id)
    ).first()


def view(conn: Connection, project_id: str, key: bytes | None) -> dict[str, Any]:
    """`GET …/forge/token`: never the token. One the instance key does not open (unset,
    changed or lost) counts as none (§17.4.1)."""
    row = _row(conn, project_id)
    if row is None or _opens(key, project_id, row.token_sealed) is None:
        return unconfigured()
    return {
        "configured": True,
        "url": row.url,
        "set_at": clock.rfc3339(row.set_at),
        "set_by": {"id": row.set_by, "handle": namespace.current_handle(conn, row.set_by)},
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "scopes": list(row.scopes),
        "last_result": row.last_result,
    }


def save(
    conn: Connection,
    key: bytes,
    checked: Checked,
    token: str,
    read: gitlab.TokenRead,
    actor: events.Actor,
) -> dict[str, Any]:
    """Store the checked token, compare-and-set: only while the project's `repository.url`
    and namespace owner are what `checked` started from, and, for an organisation's project,
    while the caller is still one of its owners; else `409 repository_changed` (or
    `org_role`), nothing stored and no event. The organisation's row before the project's
    (§6.26)."""
    if checked.org_id is not None:
        orgs.lock(conn, checked.org_id)
    project = events.lock_project(conn, checked.project_id)
    if project.repository_url != checked.url or project.owner_id != checked.owner_id:
        raise repository_changed(project.repository_url)
    if checked.org_id is not None and (
        orgs.role_of(conn, checked.org_id, checked.human_id) != "owner"
    ):
        raise orgs.org_role()
    existing = _row(conn, project.id)
    replaced = existing is not None and _opens(key, project.id, existing.token_sealed) is not None
    now = clock.now()
    columns = {
        "url": checked.url,
        "token_sealed": secretbox.seal(key, field(project.id), token.encode()),
        "set_by": checked.human_id,
        "set_at": now,
        "generation": uuid.uuid4().hex,  # unique per save, unlike `set_at` (equal clocks)
        "checked_at": now,
        "expires_at": read.expires_at,
        "scopes": list(read.scopes),
        "last_result": "ok",
    }
    if existing is None:
        conn.execute(insert(t.forge_project_token).values(project_id=project.id, **columns))
    else:
        conn.execute(
            update(t.forge_project_token)
            .where(t.forge_project_token.c.project_id == project.id)
            .values(columns)
        )
    changed(conn, project.id, "replaced" if replaced else "set", actor, checked.human_id)
    try:
        grant(conn, key, project)
    except NoGrant:
        note_via(conn, project.id, None)  # stored, not used: another owner confirmed (§11.4)
    else:
        note_via(conn, project.id, "owner_token")
    return view(conn, project.id, key)


def remove(conn: Connection, project_id: str, actor: events.Actor | None, by: str | None) -> bool:
    """Remove the project's token; `forge_token_changed` `removed` when one was stored. The
    caller holds the project's lock."""
    gone = conn.execute(
        delete(t.forge_project_token).where(t.forge_project_token.c.project_id == project_id)
    ).rowcount
    if gone:
        changed(conn, project_id, "removed", actor, by)
    return bool(gone)


def unbind(conn: Connection, project_id: str, actor: events.Actor | None, by: str | None) -> None:
    """A change or clearing of `repository.url`, or a transfer: the token was checked for the
    old URL or the old owner, so it goes, `by` whoever made the change (§17.4.1)."""
    remove(conn, project_id, actor, by)


def changed(
    conn: Connection, project_id: str, action: str, actor: events.Actor | None, by: str | None
) -> None:
    """`forge_token_changed` to the owners and admins; never the token (§8.2, §17.12). A
    removal leaves the project no source (`probe_via` null, §17.4.1) from this write on."""
    events.emit(conn, project_id, EVENT, AUDIENCE, {"action": action, "by": by}, actor=actor)
    if action == "removed":
        note_via(conn, project_id, None)


# --- what a read may use ----------------------------------------------------------------


@dataclass(frozen=True)
class Grant:
    """The token a GitLab read of the project uses, for the URL it was checked for.
    `generation` names the stored token it came from: `checked_again` writes a later check's
    result only while the row still holds that token (every `PUT` writes a new generation).
    The token is left out of `repr`, so no log or traceback that prints a grant shows it."""

    token: str = dataclass_field(repr=False)
    url: str = ""
    generation: str = ""


def grant(conn: Connection, key: bytes | None, project: Any) -> Grant:
    """The project's token for a GitLab read (§17.4.1), or `NoGrant` with the reason the read
    answers: `no_grant` without a token, with one the instance key does not open, while the
    repository is not confirmed, or when the human it names in `confirmed_by` (for a human's
    project, the namespace owner) is not the one who set it; `token_rejected` once GitLab
    refused it at a later check, an expired one included. GitLab decides whether a token has
    expired: the stored `expires_at` is only shown (and warned of), never compared here."""
    row = _row(conn, project.id)
    if row is None or row.url != project.repository_url:
        raise NoGrant("no_grant")
    if not project.repository_owner_confirmed or row.set_by != grants_of(project):
        raise NoGrant("no_grant")
    opened = _opens(key, project.id, row.token_sealed)
    if opened is None:
        raise NoGrant("no_grant")
    if row.last_result == "rejected":
        raise NoGrant("token_rejected")
    return Grant(opened.decode(), row.url, row.generation)


class NoGrant(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def checked_again(
    conn: Connection, project_id: str, used: Grant, read: gitlab.TokenRead | None
) -> bool:
    """Record what a later check of the token `used` found (§17.4.1), for the reader that
    checks a stored token again (card 4).

    The reader passes GitLab's answer as `read`, or None when GitLab refused the token
    (`TokenRefusedError`: wrong, revoked, expired). A `read` is judged as at setup (`judge`):
    only a token the hub would take now is `ok`, with its `expires_at` and `scopes` as GitLab
    names them; one it would refuse (inactive, no longer this project's, a scope beside
    `read_api`, a role below Reporter or unknown) is `rejected`, and so is a refusal. A
    rejected check leaves `expires_at` and `scopes` as they were: they describe the token the
    hub took, never one it refuses. `rejected` makes every read answer `token_rejected` until
    the owner sets a token again: a later `ok` for the same token writes nothing. A reader
    that could not reach GitLab records nothing.

    Written only while the row still holds that token, by its `generation`, in one conditional
    update: a token replaced or removed while GitLab was asked keeps its own state, so a late
    `rejected` for the old token never marks the new one. False when nothing was written."""
    values: dict[str, Any] = {"checked_at": clock.now(), "last_result": "rejected"}
    if read is not None:
        try:
            judge(read)
        except ApiError:
            pass  # the hub would not take it now: `rejected`
        else:
            values.update(expires_at=read.expires_at, scopes=list(read.scopes), last_result="ok")
    c = t.forge_project_token.c
    where = [c.project_id == project_id, c.generation == used.generation]
    if values["last_result"] == "ok":
        # A rejection is sticky for its generation: a slow `ok` for the same token that lands
        # after it writes nothing; only a new save (a new generation) clears it.
        where.append(c.last_result != "rejected")
    written = conn.execute(update(t.forge_project_token).where(*where).values(values)).rowcount
    return bool(written)


def set_by_human(conn: Connection, human_id: str) -> list[str]:
    """The projects whose token `human_id` set, in the order of their ids: the account
    deletion removes them."""
    return list(
        conn.execute(
            select(t.forge_project_token.c.project_id)
            .where(t.forge_project_token.c.set_by == human_id)
            .order_by(t.forge_project_token.c.project_id)
        ).scalars()
    )
