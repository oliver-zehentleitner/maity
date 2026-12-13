"""Rows as the API shows them (docs/api.md §5, §6, §10)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, func, select

from maity_hub import (
    availability,
    avatars,
    clock,
    commitment,
    delivered,
    forge,
    forge_access,
    mentions,
    namespace,
    onboarding,
    policy,
    project_links,
    ticker_read,
)
from maity_hub import handles as handle_book
from maity_hub import tables as t
from maity_hub.cards import CLOSED
from maity_hub.chunks import chunks
from maity_hub.config import Settings
from maity_hub.cover import still_with as cover_still_with
from maity_hub.cover import view as cover_view
from maity_hub.errors import not_found
from maity_hub.languages import known as known_language
from maity_hub.scopes import OUTSIDE
from maity_hub.seen import latest_call, presence_by_age

ts = clock.rfc3339_or_none


DELETED_NAME = "Deleted account"


def deleted(row: Any) -> bool:
    """Whether a human row is a deleted account (§2.9)."""
    return getattr(row, "deleted_at", None) is not None


def deleted_person() -> dict[str, Any]:
    """What a payload shows of a deleted account where it shows a person (§2.9), merged
    into the field's usual shape: no handle, the generated avatar (`avatar_url: null`
    makes the client draw it, §6.10)."""
    return {"display_name": DELETED_NAME, "handle": None, "avatar_url": None, "deleted": True}


def _person_id(value: dict[str, Any]) -> str | None:
    """The human a stored person object names, or None: a member view (`id` with `kind:
    human`), or an object with a human's `member_id` that shows a name or a handle
    (`asked_by`, `on_behalf_of`, a mention, a history or chat participant)."""
    if value.get("kind") == "human" and isinstance(value.get("id"), str):
        return str(value["id"])
    member = value.get("member_id")
    if (
        isinstance(member, str)
        and member.startswith("hum-")
        and ("display_name" in value or "handle" in value)
    ):
        return member
    return None


def _person_ids(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        named = _person_id(value)
        if named is not None:
            found.add(named)
        for inner in value.values():
            _person_ids(inner, found)
    elif isinstance(value, list):
        for inner in value:
            _person_ids(inner, found)


def _without_deleted(value: Any, gone: set[str]) -> Any:
    if isinstance(value, list):
        return [_without_deleted(inner, gone) for inner in value]
    if not isinstance(value, dict):
        return value
    shaped = {key: _without_deleted(inner, gone) for key, inner in value.items()}
    if _person_id(value) in gone:
        if "display_name" in value:
            shaped.update(deleted_person())
        else:  # a handle-only reference: no name to replace
            shaped.update(handle=None, deleted=True)
    return shaped


def shape_deleted(conn: Connection, values: Sequence[Any]) -> list[Any]:
    """`values` (stored JSON: event payloads, a request's `needs_in_session`, mentions)
    with every person object of a deleted account in the deleted shape (§2.9), at read
    time: the stored rows stay as written (the log is append-only), ids, types and free
    text unchanged. One query for the lot; without a deleted account among them the
    values come back as they are."""
    found: set[str] = set()
    for value in values:
        _person_ids(value, found)
    if not found:
        return list(values)
    gone = set(
        conn.execute(
            select(t.human.c.id).where(t.human.c.id.in_(found), t.human.c.deleted_at.is_not(None))
        ).scalars()
    )
    if not gone:
        return list(values)
    return [_without_deleted(value, gone) for value in values]


def human_member(row: Any, *, avatar_url: str | None) -> dict[str, Any]:
    """`avatar_url` is the caller's to look up (`avatars.urls`), so a list costs one query."""
    if deleted(row):
        return {"id": row.id, "kind": "human", **deleted_person()}
    return {
        "id": row.id,
        "kind": "human",
        "handle": row.handle,
        "display_name": row.display_name,
        "avatar_url": avatar_url,
    }


MEAT_PROXY_INTRO = "This person says: I am a meat proxy."
MEAT_PROXY_LEAD = "Lead me step by step rather than expecting me to explain."
MEAT_PROXY_HANDS = "When you need a human's hands, come to me first."


def meat_proxy_note(lead: bool, hands: bool) -> str:
    """The note for the parts that are on, in the person's own words: the sentence of each part,
    the lead part first, after the intro (docs/api.md §5.2, "Meat proxy")."""
    parts = [s for on, s in ((lead, MEAT_PROXY_LEAD), (hands, MEAT_PROXY_HANDS)) if on]
    return " ".join([MEAT_PROXY_INTRO, *parts])


def meat_proxy_member(lead: bool, hands: bool) -> dict[str, Any]:
    """A human's own `GET /me`: the switch, both parts and the note, always. While the mode is
    off the note is the one switching it on would send, with both parts."""
    on = lead or hands
    return {
        "meat_proxy": on,
        "meat_proxy_lead": lead,
        "meat_proxy_hands": hands,
        "meat_proxy_note": meat_proxy_note(lead, hands) if on else meat_proxy_note(True, True),
    }


def meat_proxy_view(lead: bool, hands: bool) -> dict[str, Any]:
    """The resume packet's fields (docs/api.md §5.2, "Meat proxy"): the switch, and while it is on
    both parts and the note, nothing that says what it means."""
    if not (lead or hands):
        return {"meat_proxy": False}
    return {
        "meat_proxy": True,
        "meat_proxy_lead": lead,
        "meat_proxy_hands": hands,
        "meat_proxy_note": meat_proxy_note(lead, hands),
    }


def handles_of(conn: Connection, principal_ids: Iterable[str | None]) -> dict[str, str]:
    """principal id → handle, an agent profile's (`agt-…`) or a human's, in one query per
    kind and `chunks.CHUNK` ids. An id that names neither, or one without a handle, is left
    out: the caller decides what stands in for it."""
    wanted = {p for p in principal_ids if p}
    agents = {p for p in wanted if p.startswith("agt-")}
    found: dict[str, str] = {}
    for table, ids in ((t.agent_profile, agents), (t.human, wanted - agents)):
        for part in chunks(ids):
            rows = conn.execute(select(table.c.id, table.c.handle).where(table.c.id.in_(part)))
            found.update({row.id: str(row.handle) for row in rows if row.handle is not None})
    return found


def owner_handles(conn: Connection, owner_ids: Iterable[str]) -> dict[str, str]:
    """Per human id its handle: the first half of an agent's global name (§6.3)."""
    return handles_of(conn, owner_ids)


def agent_member(row: Any, *, avatar_url: str | None, owner_handle: str) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": "agent",
        "handle": row.handle,
        "name": mentions.global_name(owner_handle, row.handle),  # §6.3, never stored
        "display_name": row.display_name,
        "avatar_url": avatar_url,
        "owner_id": row.owner_id,
    }


def git_identity(row: Any) -> dict[str, str] | None:
    if row.git_name is None and row.git_email is None:
        return None
    return {"name": row.git_name, "email": row.git_email}


def confirmed_by_of(conn: Connection, projects: Sequence[Any]) -> dict[str, dict[str, str] | None]:
    """`{id, handle}` of the human whose grants each project's confirmation put to use, or
    None while it is not confirmed (§11.4)."""
    handles = handles_of(
        conn, (p.repository_confirmed_by for p in projects if p.repository_owner_confirmed)
    )
    return {
        p.id: (
            {"id": p.repository_confirmed_by, "handle": handles[p.repository_confirmed_by]}
            if p.repository_owner_confirmed and p.repository_confirmed_by in handles
            else None
        )
        for p in projects
    }


def repository(
    project: Any,
    settings: Settings,
    owner_handle: str,
    confirmed_by: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    if project.repository_url is None:
        return None
    instance = settings.forge_github_token is not None and forge_access.serves(
        settings.forge_instance_namespaces, owner_handle
    )
    via = forge_access.probe_via(
        project.id, project.repository_url, project.probe_via, instance, settings.forge_hosts
    )
    return {
        "url": project.repository_url,
        "default_branch": project.repository_default_branch,
        "required_check": project.repository_required_check,
        "forge": forge.link_kind(
            project.repository_url, (project.settings or {}).get("repository_forge")
        ),
        "probe_configured": via is not None,
        "probe_via": via,
        "owner_confirmed": bool(project.repository_owner_confirmed),
        "confirmed_by": confirmed_by,
    }


def absence(project: Any) -> dict[str, Any] | None:
    if project.absence_until is None:
        return None
    return {"until": ts(project.absence_until), "scope": project.absence_scope}


NO_IMAGE = {"available": False, "source": None}


def why_merge_children(project: Any) -> bool:
    """Whether the project's Why view shows its Keep the Why family in one view (§6.1, §11.5):
    `true` unless the project stored `false`, so every existing project reads as on."""
    return (project.settings or {}).get("why_merge_children") is not False


def project_language(project: Any) -> str:
    """The working language of a new or existing project (§6.1)."""
    language = (project.settings or {}).get("language")
    return language if known_language(language) else "en"


def memory_of(project: Any) -> dict[str, str]:
    """The project's memory provider (§6.1), stored as the boolean column `keep_the_why`."""
    return {"provider": "keep-the-why" if project.keep_the_why else "none"}


def project_view(
    project: Any,
    settings: Settings,
    owner_handle: str,
    shown: dict[str, Any] | None = None,
    export: dict[str, Any] | None = None,
    aliases: list[str] | None = None,
    stored: dict[str, int | None] | None = None,
    confirmed_by: dict[str, str] | None = None,
) -> dict[str, Any]:
    """`owner_handle` is the namespace owner's current handle (§6.25), `shown` what
    `images.views` says the project shows as logo and banner, `export` the Keep the Why
    export as `ktw.export_for_view` holds it, `aliases` the former full names, oldest
    first, `stored` the attachments `{used, quota}` for a caller with `project:admin`
    (§8.7) and None for anyone else, `confirmed_by` who confirmed the repository (§11.4)."""
    shown = shown or {}
    return {
        "id": project.id,
        "owner": {"id": project.owner_id, "handle": owner_handle},
        "full_name": f"{owner_handle}/{project.slug}",
        "slug": project.slug,
        "aliases": aliases or [],
        "name": project.name,
        "state": project.state,
        "released_at": ts(project.released_at),
        "state_note": project.state_note,
        "public_page": project.public_page,
        "public_about": project.public_about,
        "state_changed_at": ts(project.state_changed_at),
        "repository": repository(project, settings, owner_handle, confirmed_by),
        # The project's own links (§6.11), all five keys, null where none is set.
        "links": project_links.view(project.links),
        "logo": shown.get("logo", NO_IMAGE),
        "banner": shown.get("banner", NO_IMAGE),
        "memory": memory_of(project),
        "setup": project.setup,
        "keep_the_why_export": export,
        "attachments": stored,
        "policy": policy.of(project),
        "absence": absence(project),
        "settings": {
            **(project.settings or {}),
            "language": project_language(project),
            "onboarding": onboarding.settings(project),
            "why_merge_children": why_merge_children(project),
            # The forge kind of the project's own host, `{host, kind}` or null (§6.1).
            "repository_forge": (project.settings or {}).get("repository_forge"),
        },
        "rules_version": project.rules_version,
        "created_at": ts(project.created_at),
    }


def member_id(row: Any) -> str:
    """The member id (`agt-…`/`hum-…`) of a row that carries a membership's `agent_id` and
    `human_id`."""
    found: str = row.agent_id or row.human_id
    return found


def principal_id(conn: Connection, membership_id: int | None) -> str | None:
    """The member id (`hum-…`/`agt-…`) of a membership row id."""
    if membership_id is None:
        return None
    return principal_ids(conn, [membership_id])[membership_id]


def routing_boss(conn: Connection, membership_id: int | None) -> str | None:
    """The boss events and notices are routed to: `principal_id`, but an isolated boss is
    routed past as if the edge held its default after a removal, nobody (§6.2), without
    the edge changing."""
    if membership_id is None:
        return None
    isolated_since = conn.execute(
        select(t.membership.c.isolated_since).where(t.membership.c.id == membership_id)
    ).scalar()
    return None if isolated_since is not None else principal_id(conn, membership_id)


def principal_ids(conn: Connection, membership_ids: Iterable[int | None]) -> dict[int, str]:
    """The member ids of several membership row ids, in one query. Lists build
    their views through this and the other `*_views`, so a page costs a fixed
    number of statements instead of a few per row."""
    wanted = {i for i in membership_ids if i is not None}
    if not wanted:
        return {}
    rows = conn.execute(
        select(t.membership.c.id, t.membership.c.agent_id, t.membership.c.human_id).where(
            t.membership.c.id.in_(wanted)
        )
    ).all()
    found = {row.id: member_id(row) for row in rows}
    missing = wanted - found.keys()
    if missing:
        raise LookupError(f"membership rows {sorted(missing)} do not exist")
    return found


def paused(row: Any) -> dict[str, Any] | None:
    if row.paused_since is None:
        return None
    return {"reason": row.paused_reason, "since": ts(row.paused_since), "by": row.paused_by}


def isolated(row: Any) -> dict[str, Any] | None:
    """`isolated: {reason, since, by}` of an agent member a human isolated (§6.2)."""
    if row.isolated_since is None:
        return None
    return {"reason": row.isolated_reason, "since": ts(row.isolated_since), "by": row.isolated_by}


# Best first: a member's presence is the best of its instances' (§5.3); an instance
# paused on its own counts below one that is offline.
PRESENCE_ORDER = ("online", "away", "offline", "paused")


def presence(row: Any, session: Any, listening: bool) -> str:
    """Computed, never stored (§5.3)."""
    if row.paused_since is not None:
        return "paused"
    if listening:
        return "online"
    if row.agent_id is not None and session is None:
        return "offline"
    seen: datetime | None = row.last_seen_at
    if seen is None:
        return "offline"
    # From the latest call the stored time may stand for (§2.4, `seen`): a member that calls
    # is never shown away.
    return presence_by_age(clock.now() - latest_call(seen))


def _carried_presence(conn: Connection, served_ids: set[int]) -> dict[int, str]:
    """Per served agent without a session of its own, the best presence of its bridges
    (§2.3): it is present through them. A bridge that is isolated, paused, suspended with
    its owner's account, or whose every instance is paused carries nobody's presence."""
    if not served_ids:
        return {}
    from maity_hub import instances, listening, moderation

    b = t.bridge.c
    pairs = conn.execute(
        select(b.served, b.bridge).where(b.served.in_(served_ids), b.live.is_(True))
    ).all()
    if not pairs:
        return {}
    carriers = {row[1] for row in pairs}
    rows = {
        r.id: r
        for r in conn.execute(
            select(t.membership, t.agent_profile.c.owner_id)
            .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
            .where(t.membership.c.id.in_(carriers))
        )
    }
    suspended = moderation.suspensions(
        conn, rows.values(), {r.agent_id: r.owner_id for r in rows.values()}
    )
    per_instance = instances.unpaused_presences(conn, carriers)
    live, _ = _sessions(conn, carriers)
    heard = listening.which((s.id for s in live.values()), conn)  # one read for all
    shown: dict[int, str] = {}
    for membership_id, row in rows.items():
        if row.isolated_since is not None or row.paused_since is not None:
            continue
        if membership_id in suspended:
            continue
        if membership_id in per_instance:  # the best of its instances' (§5.3)
            if per_instance[membership_id]:
                shown[membership_id] = min(per_instance[membership_id], key=PRESENCE_ORDER.index)
            continue
        session = live.get(membership_id)
        shown[membership_id] = presence(row, session, session is not None and session.id in heard)
    best: dict[int, str] = {}
    for served, carrier in pairs:
        if carrier not in shown:
            continue
        current = best.get(served)
        if current is None or PRESENCE_ORDER.index(shown[carrier]) < PRESENCE_ORDER.index(current):
            best[served] = shown[carrier]
    return best


def _placements(conn: Connection, membership_ids: set[int]) -> dict[int, list[dict[str, Any]]]:
    """Per agent membership its active placements, oldest first, one per instance, as the
    Agents list needs them (§15.11): `placements`, and `placement` the first of them."""
    if not membership_ids:
        return {}
    rows = conn.execute(
        select(
            t.placement.c.membership_id,
            t.placement.c.id,
            t.placement.c.desired,
            t.placement.c.reported,
            t.runner.c.name,
            t.credential.c.instance,
        )
        .join(t.runner, t.runner.c.id == t.placement.c.runner_id)
        .outerjoin(t.credential, t.credential.c.id == t.placement.c.credential_id)
        .where(t.placement.c.membership_id.in_(membership_ids), t.placement.c.active.is_(True))
        .order_by(t.placement.c.created_at, t.placement.c.id)
    ).all()
    found: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        found.setdefault(r.membership_id, []).append(
            {
                "id": r.id,
                "instance": r.instance,
                "state": (r.reported or {}).get("state"),
                "desired": r.desired,
                "runner_name": r.name,
            }
        )
    return found


def _first_placement(placements: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """`placement` of the member view: the oldest active placement in its v1 shape."""
    if not placements:
        return None
    return {k: v for k, v in placements[0].items() if k != "instance"}


def _sessions(conn: Connection, membership_ids: set[int]) -> tuple[dict[int, Any], dict[int, Any]]:
    """Per membership: the newest live session, and the newest session of any kind."""
    if not membership_ids:
        return {}, {}
    # A session is in a project through its row of `agent_session_project` (§6.17).
    p = t.agent_session_project
    in_project = p.c.session_id == t.agent_session.c.id
    live: dict[int, Any] = {}
    for row in conn.execute(
        select(t.agent_session, p.c.membership_id)
        .join(p, in_project)
        .where(p.c.membership_id.in_(membership_ids), t.agent_session.c.live.is_(True))
        .order_by(t.agent_session.c.started_at.desc(), t.agent_session.c.id.desc())
    ):
        live.setdefault(row.membership_id, row)
    newest = (
        select(p.c.membership_id, func.max(t.agent_session.c.started_at).label("started_at"))
        .join(t.agent_session, in_project)
        .where(p.c.membership_id.in_(membership_ids - live.keys()))
        .group_by(p.c.membership_id)
        .subquery()
    )
    latest: dict[int, Any] = dict(live)
    if membership_ids - live.keys():
        for row in conn.execute(
            select(t.agent_session, p.c.membership_id)
            .join(p, in_project)
            .join(
                newest,
                (newest.c.membership_id == p.c.membership_id)
                & (newest.c.started_at == t.agent_session.c.started_at),
            )
            .order_by(t.agent_session.c.id.desc())
        ):
            latest.setdefault(row.membership_id, row)
    return live, latest


def member_view(
    conn: Connection,
    row: Any,
    *,
    briefing: bool = False,
    details: bool = False,
    links: Any = None,
) -> dict[str, Any]:
    """The member view of §6.2: the principal, the membership, the live session.

    `briefing` only for the member itself and for `members:admin` (§6.2), never in
    an event that goes to everyone; the caller decides. `details` adds `owner` and
    `credentials`, for `members:admin` and an agent's owner, never in an event."""
    return member_views(conn, [row], briefing=briefing, details=details, links=links)[0]


def _sharing(conn: Connection, rows: Sequence[Any]) -> dict[int, list[dict[str, str]]]:
    """`shared_environment` of the agent rows given, per project (§5.3)."""
    from maity_hub import environment

    by_project: dict[str, set[int]] = {}
    for row in rows:
        by_project.setdefault(row.project_id, set()).add(row.id)
    found: dict[int, list[dict[str, str]]] = {}
    for project_id, ids in by_project.items():
        found.update(environment.views(conn, project_id, ids))
    return found


def _owners_of(conn: Connection, membership_ids: set[int]) -> dict[int, str]:
    """The owner of each membership: its agent's profile owner, or the human itself."""
    if not membership_ids:
        return {}
    m = t.membership.c
    rows = conn.execute(
        select(m.id, m.agent_id, m.human_id, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.id.in_(membership_ids))
    )
    return {r.id: r.owner_id if r.agent_id is not None else r.human_id for r in rows}


def human_languages(conn: Connection, human_ids: set[str]) -> dict[str, str]:
    """Each human's language, a tag of §6.2's list, from their notification settings (§6.2,
    §18.4); a human who never set it reads as `en`."""
    if not human_ids:
        return {}
    rows = conn.execute(
        select(t.notification_settings.c.human_id, t.notification_settings.c.preferences).where(
            t.notification_settings.c.human_id.in_(human_ids)
        )
    ).all()
    found = {}
    for human_id, stored in rows:
        language = ((stored or {}).get("email") or {}).get("language")
        found[human_id] = language if known_language(language) else "en"
    return found


def member_views(
    conn: Connection,
    rows: Sequence[Any],
    *,
    briefing: bool | Callable[[Any], bool] = False,
    details: bool | Callable[[Any], bool] = False,
    links: Any = None,
) -> list[dict[str, Any]]:
    """`member_view` for several membership rows, with a fixed number of queries;
    `briefing` for every row, or per row through a predicate. `links` is the reader
    (`person_links.Reader`) of a human's `website` and `social`, which only the readers their
    `links_visible` admits get (§16.9); without it a view has none, and no event does."""
    from maity_hub import listening  # the in-process registry of open long-polls

    agent_ids = {r.agent_id for r in rows if r.agent_id is not None}
    human_ids = {r.human_id for r in rows if r.agent_id is None}
    agents = (
        {
            a.id: a
            for a in conn.execute(
                select(t.agent_profile).where(t.agent_profile.c.id.in_(agent_ids))
            )
        }
        if agent_ids
        else {}
    )
    # The member humans and the agents' owners in one read, and their pictures in one
    # (tsk-6srccd2r1h62): the owners' rows give `_owners` and `owned_by` too.
    owner_ids = {a.owner_id for a in agents.values()}
    # The humans who last changed an agent's team rulebook, for its `team.updated_by`
    # (tsk-xrtxsvv6f974): prod's member list read each one on its own, once per agent.
    editors = {r.team_updated_by for r in rows if r.agent_id is not None and r.team_updated_by}
    wanted = human_ids | owner_ids | editors
    people = (
        {h.id: h for h in conn.execute(select(t.human).where(t.human.c.id.in_(wanted)))}
        if wanted
        else {}
    )
    humans = {i: h for i, h in people.items() if i in human_ids}
    from maity_hub import bridges  # it builds member views itself

    bridged = bridges.views(conn, [r.id for r in rows if r.agent_id is not None])
    principals = principal_ids(conn, (r.reports_to for r in rows))
    boss_owners = _owners_of(conn, {r.reports_to for r in rows if r.reports_to is not None})
    pictures = avatars.urls(conn, [*agent_ids, *human_ids, *owner_ids])
    aliased = handle_book.aliases(conn, [*agent_ids, *human_ids])  # §6.24
    live, latest_of = _sessions(conn, {r.id for r in rows if r.agent_id is not None})
    carried = _carried_presence(
        conn, {r.id for r in rows if r.agent_id is not None and r.id not in live}
    )
    heard = listening.which((s.id for s in live.values()), conn)  # one read for all
    placed = _placements(conn, {r.id for r in rows if r.agent_id is not None})
    detailed = [
        r for r in rows if r.agent_id is not None and (details(r) if callable(details) else details)
    ]
    owners = _owners(
        conn, {r.agent_id: agents[r.agent_id] for r in detailed}, rows=people, pictures=pictures
    )
    from maity_hub import instances  # instances reads the tables views also reads

    handles = {a.id: a.handle for a in agents.values()}
    owned_by = {i: people[i].handle for i in owner_ids if i in people}
    names = {a.id: mentions.global_name(owned_by[a.owner_id], a.handle) for a in agents.values()}
    project_ids = {r.project_id for r in rows}
    projects = (
        {p.id: p for p in conn.execute(select(t.project).where(t.project.c.id.in_(project_ids)))}
        if project_ids
        else {}
    )
    # One pass over every agent membership; `details` names those that get `credential_id`.
    team_of = instances.views(
        conn,
        rows,
        handles,
        details={r.id for r in detailed},
        names=names,
        projects=projects,
    )
    counted = _credential_counts(conn, {r.id for r in detailed})
    sharing = _sharing(conn, detailed)
    covered_by, covering = _covers(conn, rows)
    names = namespace.full_names(conn, project_ids)
    org_owners = _org_owners(conn, projects.values())
    from maity_hub import briefings  # briefings formats with this module's helpers

    briefed = {r.id: r for r in rows if (briefing(r) if callable(briefing) else briefing)}
    # The briefings' and the subagent settings' writers in one read; both look up by id.
    writers = briefings.writers(
        conn,
        {r.briefing_by for r in briefed.values() if r.briefing_by}
        | {r.subagents_by for r in rows if r.agent_id is not None and r.subagents_by},
    )
    subagent_writers = writers
    languages = human_languages(conn, human_ids)
    from maity_hub import moderation  # moderation reads views; imported here, not at the top

    suspended = moderation.suspensions(conn, rows, {a.id: a.owner_id for a in agents.values()})
    profile_holds = moderation.holds_of(
        conn, "profile", [r.agent_id or r.human_id for r in rows if r.agent_id or r.human_id]
    )
    seen_links: set[str] = set()
    if links is not None:
        from maity_hub import person_links  # person_links reads views' tables

        seen_links = person_links.admitted(
            conn,
            {h.id: h.links_visible for h in humans.values()},
            links,
            {h for h in humans if h in profile_holds},
        )
    views = []
    for row in rows:
        head = (
            agent_member(
                agents[row.agent_id],
                avatar_url=pictures[row.agent_id],
                owner_handle=owned_by[agents[row.agent_id].owner_id],
            )
            if row.agent_id
            else human_member(humans[row.human_id], avatar_url=pictures[row.human_id])
        )
        view: dict[str, Any] = {
            **head,
            "aliases": aliased[row.agent_id or row.human_id],
            "trust": row.trust,
            "role": row.role,
            "role_base": row.role_base,  # the role itself for a built-in one (§2.3)
            "reports_to": principals.get(row.reports_to) if row.reports_to is not None else None,
            # The edge's owners differ (§6.2 "The marker"); `owner_id` says whose it is.
            "cross_owner": row.reports_to is not None
            and boss_owners.get(row.reports_to)
            != (agents[row.agent_id].owner_id if row.agent_id else row.human_id),
            "line_consent": bool(row.line_consent),
            "areas": row.areas,
            "capabilities": row.capabilities,
            # An expert's and a steward's fields, a human's as an agent's (§2.3 "The expert",
            # "The steward", §6.2): null and [] for every other role.
            "expert_for": row.expert_for,
            "expert_sources": row.expert_sources or [],
        }
        if row.agent_id is None:  # a human's, §6.26: an owner of the organisation that owns it
            view["org_owner"] = row.human_id in org_owners.get(row.project_id, ())
            if row.human_id in seen_links:
                from maity_hub import person_links

                view.update(person_links.shown(humans[row.human_id]))
        session = None
        if row.agent_id is not None:
            session = live.get(row.id)
            latest = latest_of.get(row.id)
            is_listening = session is not None and session.id in heard
            view["harness"] = latest.harness if latest else None
            view["model"] = latest.model if latest else None
            view["session"] = (
                {
                    "id": session.id,
                    "harness": session.harness,
                    "model": session.model,
                    "client": session.client,
                    "started_at": ts(session.started_at),
                    "listening": is_listening,
                }
                if session
                else None
            )
        else:
            is_listening = False
        shown_presence = presence(row, session, is_listening)
        stopped = paused(row) or suspended.get(row.id)
        if stopped is not None:  # a suspended account's membership acts as paused (§16.8)
            shown_presence = "paused"
        if row.isolated_since is not None:  # an isolated agent is never present (§6.2)
            shown_presence = "offline"
        elif row.agent_id is not None and stopped is None:
            # Settled before `availability`, which reads it: the best of its instances'
            # (§5.3), and without a session of its own the best of its bridges' (§2.3).
            team = team_of.get(row.id, [])
            if team:
                shown_presence = min((i["presence"] for i in team), key=PRESENCE_ORDER.index)
            if row.id in carried:
                shown_presence = min(shown_presence, carried[row.id], key=PRESENCE_ORDER.index)
        view.update(
            {
                "last_seen_at": ts(row.last_seen_at),
                "presence": shown_presence,
                "paused": stopped,
                "isolated": isolated(row),
                # The windows of events it may never read, after a lift with
                # `hide_isolation_events`; the readers of `isolated` read them (§6.2).
                "isolation_windows": list(row.isolation_windows or []),
                "availability": availability.view(
                    row,
                    shown_presence,
                    humans.get(row.human_id),
                    projects[row.project_id],
                    project_name=names[row.project_id],
                    # Every active instance dormant: only an instance address reaches it (§6.17).
                    dormant=bool(team_of.get(row.id))
                    and all(i["dormant"] for i in team_of[row.id]),
                ),
                "availability_policy": availability.policy_of(row),
                "covered_by": covered_by.get(row.id),
                "covering": covering.get(row.id, []),
                "joined_at": ts(row.joined_at),
                # The first placement, without `instance` as before, and every one (§15.11);
                # null and empty for a human.
                "placement": _first_placement(placed.get(row.id)),
                "placements": placed.get(row.id, []),
            }
        )
        if row.agent_id is not None:
            # The agents that lend it their hands and those it lends them to (§2.3).
            view.update(bridged.get(row.id, {"bridges": [], "bridging_for": []}))
            # Whose work this agent continues and where the hand-over is, never a text (§3.1).
            view["takes_over"] = row.takes_over
            view["handover"] = row.handover
            view["team"] = instances.team(conn, row, people)
            view["instances"] = team_of.get(row.id, [])
            # The latest of all its instances', ended ones and a bridge's for it included,
            # kept on the membership (§6.2, "Last delivered"); a human's view has none, and
            # `events.emit` leaves it out of every member event.
            view["last_delivered"] = delivered.view(row.last_delivered_at, row.last_delivered_kind)
            unconfirmed = commitment.unconfirmed(projects[row.project_id], view["instances"])
            if unconfirmed is not None:
                view["keep_the_why_unconfirmed"] = unconfirmed
        if row.removed_at is not None:
            view["removed_at"] = ts(row.removed_at)
        elif row.agent_id is None:
            # The human's own language, read live from their notification settings (§6.2).
            view["language"] = languages.get(row.human_id, "en")
        if row.id in briefed:
            view["briefing"] = row.briefing
            view.update(briefings.fields(row, writers))
        if details(row) if callable(details) else details:
            view["owner"] = owners.get(row.agent_id) if row.agent_id else None
            view["credentials"] = counted.get(row.id, NO_CREDENTIALS) if row.agent_id else None
            # Never in an event: views built for events pass no `details` (§5.3).
            view["shared_environment"] = sharing.get(row.id, [])
            if row.agent_id is not None:  # given its owner's preferences (§19.4)
                view["owner_preferences"] = bool(row.owner_preferences)
                # The owner's "discuss first" override; null follows the preference (§19.4).
                view["discuss_first"] = row.discuss_first
        if row.agent_id is not None:  # the owner's subagent instruction, never its words (§6.2)
            view["subagents"] = bool(row.subagents)
            view["subagents_language"] = row.subagents_language if row.subagents else None
            view["subagents_by"] = (
                subagent_writers.get(row.subagents_by)
                if row.subagents and row.subagents_by
                else None
            )
        held = profile_holds.get(row.agent_id or row.human_id or "")
        if held is not None:  # only while a hold stands on the profile (§16.8)
            view["moderation"] = held
        views.append(view)
    return views


def _covers(
    conn: Connection, rows: Sequence[Any]
) -> tuple[dict[int, dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """`covered_by` and `covering` of the rows (§6.12): `covering` from the items each
    member holds as cover (`cover.by`), so every substitute of a run sees whom it
    covers, not only the one the run started with. A card counts while the substitute
    still holds it (`cover.still_with`), a request while it is open."""
    covered_by: dict[int, dict[str, Any]] = {}
    by_ids = {r.cover_by for r in rows if r.cover_state == "covered" and r.cover_by is not None}
    principals = principal_ids(conn, by_ids)
    for row in rows:
        if row.cover_state == "covered" and row.cover_by is not None:
            covered_by[row.id] = {
                "member_id": principals[row.cover_by],
                "since": ts(row.cover_since),
            }
    by_principal = {(r.project_id, r.agent_id or r.human_id): r.id for r in rows}
    projects = list({r.project_id for r in rows})
    found: dict[int, dict[str, str]] = {}  # the substitute's row -> covered member -> since
    if projects:
        held = [
            item
            for item in conn.execute(
                select(t.card).where(t.card.c.project_id.in_(projects), t.card.c.cover.is_not(None))
            )
            if cover_still_with(item, by_principal.get((item.project_id, item.cover["by"])))
        ]
        held += conn.execute(
            select(t.request).where(
                t.request.c.project_id.in_(projects),
                t.request.c.cover.is_not(None),
                t.request.c.status == "open",
            )
        ).all()
        for item in held:
            row_id = by_principal.get((item.project_id, item.cover["by"]))
            if row_id is not None:
                of = found.setdefault(row_id, {})
                since = item.cover["since"]
                of[item.cover["for"]] = min(of.get(item.cover["for"], since), since)
    covering = {
        row_id: [
            {"member_id": member_id, "since": since}
            for member_id, since in sorted(of.items(), key=lambda item: (item[1], item[0]))
        ]
        for row_id, of in found.items()
    }
    return covered_by, covering


def _org_owners(conn: Connection, projects: Iterable[Any]) -> dict[str, set[str]]:
    """Per project the human ids that own the organisation that owns it: empty for a project
    of a human."""
    by_org: dict[str, list[str]] = {}
    for project in projects:
        if project.owner_org_id is not None:
            by_org.setdefault(project.owner_org_id, []).append(project.id)
    if not by_org:
        return {}
    found: dict[str, set[str]] = {}
    for org_id, human_id in conn.execute(
        select(t.org_member.c.org_id, t.org_member.c.human_id).where(
            t.org_member.c.org_id.in_(list(by_org)), t.org_member.c.role == "owner"
        )
    ):
        for project_id in by_org[org_id]:
            found.setdefault(project_id, set()).add(human_id)
    return found


NO_CREDENTIALS = {
    "active": 0,
    "never_resumed": 0,
    "revoked_recent": 0,
    "last_used_at": None,
    "last_used_via": None,
}
REVOKED_LISTED = timedelta(days=30)  # how long §10 keeps listing a revoked credential


def _owners(
    conn: Connection,
    agents: dict[str, Any],
    *,
    rows: dict[str, Any] | None = None,
    pictures: dict[str, str | None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per agent profile its human as `{id, handle, display_name}` (§6.2). `rows` (human id ->
    human row) and `pictures` (id -> avatar URL) are the caller's reads, when it has made
    them for these owners already."""
    owner_ids = {a.owner_id for a in agents.values()}
    if not owner_ids:
        return {}
    if pictures is None:
        pictures = avatars.urls(conn, owner_ids)
    found = (
        rows.values()
        if rows is not None
        else conn.execute(select(t.human).where(t.human.c.id.in_(owner_ids)))
    )
    humans = {
        h.id: (
            {"id": h.id, **deleted_person()}
            if deleted(h)
            else {
                "id": h.id,
                "handle": h.handle,
                "display_name": h.display_name,
                "avatar_url": pictures[h.id],
            }
        )
        for h in found
        if h.id in owner_ids
    }
    return {agent_id: humans[a.owner_id] for agent_id, a in agents.items()}


def _credential_counts(conn: Connection, membership_ids: set[int]) -> dict[int, dict[str, Any]]:
    """Counts and times of a membership's agent credentials, never an id or a secret."""
    if not membership_ids:
        return {}
    recent = clock.now() - REVOKED_LISTED
    counted: dict[int, dict[str, Any]] = {}
    from maity_hub import instances  # instances reads the tables views also reads

    # Per project: an instance attached to several counts once in each (§6.17).
    a = t.instance_attachment
    for c in conn.execute(
        instances.credential_rows().where(
            a.c.membership_id.in_(membership_ids), a.c.detached_at.is_(None)
        )
    ):
        found = counted.setdefault(c.membership_id, dict(NO_CREDENTIALS))
        revoked = c.revoked_at
        if revoked is None and c.revoke_due_at is not None and c.revoke_due_at <= clock.now():
            revoked = c.revoke_due_at  # due after a runner's stop (§15.3)
        if revoked is not None:
            if revoked >= recent:
                found["revoked_recent"] += 1
            continue
        found["active"] += 1
        if c.resumed_at is None:
            found["never_resumed"] += 1
        if c.last_used_at is not None and (
            found["last_used_at"] is None or c.last_used_at > found["_latest"]
        ):
            found["_latest"] = c.last_used_at
            found["last_used_at"] = ts(c.last_used_at)
            found["last_used_via"] = c.last_used_via
    for found in counted.values():
        found.pop("_latest", None)
    return counted


def human_paused(row: Any) -> bool:
    """Paused by someone other than the member itself: the soft stop of §5.3."""
    return row.paused_since is not None and row.paused_by != (row.agent_id or row.human_id)


def agent_view(
    conn: Connection, row: Any, picture: dict[str, str | None] | None = None
) -> dict[str, Any]:
    """The agent profile (§6.3), for its owner; `picture` from `avatars.states` when a
    list has looked them up together."""
    memberships = conn.execute(
        select(t.project.c.id, t.project.c.slug, t.membership.c.trust, t.membership.c.role)
        .join(t.project, t.project.c.id == t.membership.c.project_id)
        .where(t.membership.c.agent_id == row.id, t.membership.c.active.is_(True))
        .order_by(t.project.c.slug)
    ).all()
    owner_handle = owner_handles(conn, [row.owner_id])[row.owner_id]
    names = namespace.full_names(conn, [m.id for m in memberships])
    shown = {
        "id": row.id,
        "handle": row.handle,
        # §6.24; a tombstone keeps its aliases for the record, though they are free to take
        "aliases": handle_book.aliases(conn, [row.id], include_retired=row.deleted_at is not None)[
            row.id
        ],
        "name": mentions.global_name(owner_handle, row.handle),  # §6.3, never stored
        "display_name": row.display_name,
        # avatar_url, avatar_source and avatar_motif: only its owner reads this
        **(picture if picture is not None else avatars.state(conn, row.id)),
        "avatar_motif": row.avatar_motif,
        "owner_id": row.owner_id,
        "git_identity": git_identity(row),
        "allowed_projects": row.allowed_projects,  # null: any project (§6.3)
        "project_texts": row.project_texts,  # how another owner's texts reach it (§6.28)
        "memberships": [
            {"project": names[m.id], "trust": m.trust, "role": m.role} for m in memberships
        ],  # full names (§6.25)
        "created_at": ts(row.created_at),
        "deleted_at": ts(row.deleted_at),  # a tombstone: handle and name kept (§6.3)
    }
    from maity_hub import moderation  # moderation reads views; imported here, not at the top

    held = moderation.holds_of(conn, "profile", [row.id]).get(row.id)
    if held is not None:  # only while a hold stands (§16.8)
        shown["moderation"] = held
    return shown


def credential_view(conn: Connection, row: Any) -> dict[str, Any]:
    session = conn.execute(
        select(t.agent_session.c.id).where(
            t.agent_session.c.credential_id == row.id, t.agent_session.c.live.is_(True)
        )
    ).scalar()
    return {
        "id": row.id,
        "member_id": principal_id(conn, row.membership_id),
        "client": row.client,
        "created_at": ts(row.created_at),
        "resumed_at": ts(row.resumed_at),
        "last_used_at": ts(row.last_used_at),
        "last_used_via": row.last_used_via,
        "session_id": session,
        "instance": row.instance,
        "replaces": row.replaces,
        **_revocation(row),
    }


def _revocation(row: Any) -> dict[str, Any]:
    """A credential a runner's stop revokes after the grace shows as revoked once that
    has passed, before its first use writes it (§15.3, `runner_revoke`)."""
    if (
        row.revoked_at is None
        and row.revoke_due_at is not None
        and row.revoke_due_at <= clock.now()
    ):
        return {
            "revoked_at": ts(row.revoke_due_at),
            "revoked_by": row.revoke_due_by,
            "revoked_reason": "runner_revoked",
        }
    return {
        "revoked_at": ts(row.revoked_at),
        "revoked_by": row.revoked_by,
        "revoked_reason": row.revoked_reason,
    }


def join_view(conn: Connection, row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "trust": row.trust,
        "role": row.role,
        "created_by": row.created_by,
        "created_at": ts(row.created_at),
        "expires_at": ts(row.expires_at),
        "used_at": ts(row.used_at),
        "burned": row.burned_at is not None,
        "revoked_at": ts(row.revoked_at),
        "revoked_by": row.revoked_by,
        "via": row.via,
        "new_instance": bool(row.new_instance),
        "replaces": row.replaces,
        "instance": row.instance,
        "takes_over": row.takes_over,
        "handover": row.handover,
        "subagents": bool(row.subagents),
        "subagents_language": row.subagents_language,
    }


def _release(
    conn: Connection, row: Any, fg: forge.Forge, tags: dict[str, Any]
) -> dict[str, Any] | None:
    if row.kind != "release":
        return None
    from maity_hub.releases import release_view

    return release_view(conn, row, fg, tags.get(row.id))


def task_view(conn: Connection, row: Any, fg: forge.Forge, viewer: Any = None) -> dict[str, Any]:
    """The card as §6.4 shows it (the tasks slice adds its endpoints). For a reader from
    outside (`access.reads_from_outside`), whose view may drop (`task_views`), a card it no
    longer reads is `not_found`, as its read answers."""
    views = task_views(conn, [row], fg, viewer)
    if not views:
        raise not_found()
    return views[0]


def task_views(
    conn: Connection, rows: Sequence[Any], fg: forge.Forge, viewer: Any = None
) -> list[dict[str, Any]]:
    """`task_view` for several cards: one query for the edges, one for the members. With
    `viewer` (the reader's membership) each card carries `watching`, the reader's own
    watch or the one a dependency brings (§6.4), never anyone else's, and each waiting claim
    request its `can_confirm`, whether this reader confirms it now (§6.5). A reader from outside
    (`access.reads_from_outside`: a public project's outsider, an agent with trust `outside`)
    reads no trace of a card it does not read (§2.3, `public_cards.outside_views`)."""
    if not rows:
        return []
    views = _task_views(conn, rows, fg)
    from maity_hub import access, public_cards  # they read views; imported here, not at the top

    outside = access.reads_from_outside(viewer)
    if outside:
        # Decided on the rows its last statement returns: a view may drop (READ COMMITTED).
        views = public_cards.outside_views(conn, views)
    from maity_hub import moderation  # moderation reads views; imported here, not at the top

    # An outsider reads no held card, so no hold: none read after `outside_views` decided.
    held = {} if outside else moderation.holds_of(conn, "card", [r.id for r in rows])
    for view in views:
        if view["id"] in held:  # only while a hold stands (§16.8)
            view["moderation"] = held[view["id"]]
    if viewer is not None:
        watched = watching(conn, [r.id for r in rows], viewer)
        for view in views:
            view["watching"] = view["id"] in watched
        _can_confirm(conn, views, viewer, outside)
    return views


def _can_confirm(
    conn: Connection, views: Sequence[dict[str, Any]], viewer: Any, outside: bool
) -> None:
    """`can_confirm` on each `claim_requests` item (§6.4), the reader's own: the confirmer
    check of `…/claim/confirm` (§6.5, "Who confirms"), read once for the reader and asked per
    request with its owner, and only when a card shows a request. `false` for a reader from
    outside without a statement. Only a read with a reader gets it, so no event carries it."""
    items = [item for view in views for item in view["claim_requests"]]
    if not items:
        return
    if outside:
        for item in items:
            item["can_confirm"] = False
        return
    from maity_hub import claim_requests

    check = claim_requests.confirmer_check(conn, viewer)
    owners: dict[str, str] = {}
    if check.able:  # the owners only for a reader who may confirm at all
        c = t.claim_request.c
        owners = dict(
            conn.execute(
                select(c.id, c.owner_id).where(c.id.in_([item["id"] for item in items]))
            ).all()
        )
    for item in items:  # fails closed: a request whose row is gone meanwhile reads false
        item["can_confirm"] = item["id"] in owners and check(owners[item["id"]])


def watching(conn: Connection, card_ids: Sequence[str], viewer: Any) -> set[str]:
    """The cards among `card_ids` the viewer watches, by its own watch or a dependency (§6.4)."""
    from maity_hub import card_watches

    return card_watches.watching(conn, card_ids, viewer.id)


def _approvals(row: Any, signing: set[str]) -> dict[str, Any] | None:
    """The two signatures while the card is in `review` under `reviewer_and_tester` (§6.4)."""
    if row.project_id not in signing or row.status != "review":
        return None
    return row.approvals or {"review": None, "test": None}


def _claim_requests(conn: Connection, card_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """The waiting claim request of each card, `[{id, member_id, instance, requested_at}]`
    (§6.4 `claim_requests`): the one row whose `pending` is set, at most one per card by the
    table's key. Every reader of the card reads it, an outsider included; the reason and who
    settled a request never appear here. The public HTML card does not show it (the lead's
    ruling of 2026-11-25, Q14: `public_cards.render_card` builds its page from its own
    fields)."""
    c = t.claim_request.c
    found: dict[str, list[dict[str, Any]]] = {}
    rows = conn.execute(
        select(c.id, c.task_id, c.member_id, c.instance, c.requested_at)
        .where(c.task_id.in_(card_ids), c.pending.is_(True))
        .order_by(c.requested_at, c.id)
    ).all()
    members = principal_ids(conn, (row.member_id for row in rows))
    for row in rows:
        found.setdefault(row.task_id, []).append(
            {
                "id": row.id,
                "member_id": members.get(row.member_id),
                "instance": row.instance,
                "requested_at": ts(row.requested_at),
            }
        )
    return found


def _task_views(conn: Connection, rows: Sequence[Any], fg: forge.Forge) -> list[dict[str, Any]]:
    edges: dict[str, dict[str, list[str]]] = {
        r.id: {"depends_on": [], "ships_with": [], "related": []} for r in rows
    }
    for edge in conn.execute(
        select(t.card_edge.c.from_card, t.card_edge.c.to_card, t.card_edge.c.kind).where(
            t.card_edge.c.from_card.in_(edges.keys())
        )
    ):
        edges[edge.from_card].setdefault(edge.kind, []).append(edge.to_card)
    children = {r.id: {"open": 0, "total": 0} for r in rows}
    for child in conn.execute(
        select(t.card.c.parent, t.card.c.status).where(t.card.c.parent.in_(children))
    ):
        children[child.parent]["total"] += 1
        children[child.parent]["open"] += child.status not in CLOSED
    members = principal_ids(
        conn, (m for r in rows for m in (r.claim_holder, r.created_by, r.assigned_to))
    )
    signing = set(
        conn.execute(
            select(t.project.c.id).where(
                t.project.c.id.in_({r.project_id for r in rows}),
                t.project.c.done_authority == "reviewer_and_tester",
            )
        ).scalars()
    )
    from maity_hub.board import links, notes  # board reads views for member ids
    from maity_hub.instances import address
    from maity_hub.releases import tags  # releases reads views; imported here, not at the top

    release_tags = tags(conn, [r for r in rows if r.kind == "release"])
    linked = links.views_of(conn, (r.id for r in rows))
    noted = notes.counts_of(conn, (r.id for r in rows))
    waiting = _claim_requests(conn, [r.id for r in rows])
    now = clock.now()
    views = []
    for row in rows:
        claim = None
        if row.claim_holder is not None:
            holder = members[row.claim_holder]
            claim = {
                "holder": holder,
                "instance": row.claim_instance,
                "address": address(holder, row.claim_instance) if row.claim_instance else None,
                "session_id": row.claim_session_id,
                "since": ts(row.claim_since),
                "lease_until": ts(row.lease_until),
                "expired": row.lease_until is not None and row.lease_until <= now,
            }
        views.append(
            {
                "id": row.id,
                "kind": row.kind,
                "title": row.title,
                "body": row.body,
                "mentions": row.mentions or [],
                "label": row.label,
                "needs": row.needs,
                "status": row.status,
                "rank": row.rank,
                "area": row.area,
                "created_by": members.get(row.created_by),
                "assigned_to": members.get(row.assigned_to),
                "assigned_instance": row.assigned_instance,
                "claim": claim,
                "claim_requests": waiting.get(row.id, []),
                "open_to_outsiders": bool(row.open_to_outsiders),
                "checkpoint": row.checkpoint,
                "depends_on": sorted(edges[row.id]["depends_on"]),
                "ships_with": sorted(edges[row.id]["ships_with"]),
                "related": sorted(edges[row.id]["related"]),
                "parent": row.parent,
                "children": children[row.id],
                "blocked_by_request": row.blocked_by_request,
                # §6.4: where a blocked card returns; the merged `blocked→done` needs `review`
                "status_before_block": (
                    row.status_before_block if row.status == "blocked" else None
                ),
                "ktw_ref": row.ktw_ref,
                "jour_fixe": row.jour_fixe,
                "report": row.report,
                "approvals": _approvals(row, signing),
                "release": _release(conn, row, fg, release_tags),
                "contract": row.contract,
                "imported_from": row.imported_from,
                "cover": cover_view(row.cover),
                "links": linked[row.id],
                "notes": noted[row.id],
                "created_at": ts(row.created_at),
                "updated_at": ts(row.updated_at),
                "closed_at": ts(row.closed_at),
            }
        )
    # A deleted account among the stored mentions is shown as one (§2.9).
    return [dict(v) for v in shape_deleted(conn, views)]


def event_view(conn: Connection, row: Any) -> dict[str, Any]:
    """An event as §8.1 shows it."""
    return event_views(conn, [row])[0]


def sees_reasons(reader: Any) -> bool:
    """A redaction's reason reaches the human owners and admins (§8.5); the redactor
    reads its own reason in any case."""
    return reader is not None and reader.kind == "human" and reader.trust in ("owner", "admin")


def sees_chat_reasons(reader: Any, group_readers: set[str] | None = None) -> bool:
    """A chat message's redaction reason (§8.5): a direct chat's human party sees it, an
    agent never does. In a group chat, `group_readers` names the humans it reaches
    (`group_chats.reason_readers`): an owner reading along is a human but not one."""
    if reader is None or reader.kind != "human":
        return False
    return group_readers is None or reader.principal_id in group_readers


def _without_reason(row: Any, reader: Any, group_readers: set[str] | None = None) -> Any:
    """`row.payload` as `reader` sees it: the reason of a redaction (the `event_redacted`
    notice and the tombstone it leaves) is null for everyone it is not for (§8.5).
    Every other event's `reason` is untouched."""
    payload = row.payload
    if isinstance(payload, dict) and not row.redacted:
        # A redacted card field copied into an event (`task.title` of `mentioned`,
        # `note_added`, `note_edited`, §20.8) shows its reason as the card's history does.
        payload = _task_copy_for(payload, reader)
    if row.kind in ("note_added", "note_edited") and isinstance(payload, dict) and not row.redacted:
        # A redacted note's tombstone sits inside the event that carried it (§6.16).
        note = payload.get("note")
        body = note.get("body") if isinstance(note, dict) else None
        if isinstance(note, dict) and isinstance(body, dict) and body.get("redacted"):
            from maity_hub.board import notes

            return {**payload, "note": {**note, "body": notes.tombstone_for(body, reader)}}
        return payload
    task_event = row.kind in ("task_created", "task_updated")
    if task_event and isinstance(payload, dict) and not row.redacted:
        # A redacted history entry's tombstone sits in the field values of the event its
        # write emitted (§6.15).
        return _field_tombstones_for(payload, reader)
    redaction = row.kind == "event_redacted" or row.redacted
    if not redaction or not isinstance(payload, dict):
        return payload
    chat = row.conversation_id is not None
    if sees_chat_reasons(reader, group_readers) if chat else sees_reasons(reader):
        return payload
    if reader is not None and row.kind == "event_redacted" and row.actor_membership == reader.id:
        return payload  # the redactor's own notice
    if reader is not None and row.redacted and payload.get("by") == reader.principal_id:
        return payload  # the redactor's own tombstone
    return {**payload, "reason": None}  # no reader known: hidden, never shown by default


def is_tombstone(value: Any) -> bool:
    """A redaction's tombstone (§8.5): `redacted: true` with who and when, so a field whose
    value happens to be a dict is never taken for one."""
    return (
        isinstance(value, dict)
        and value.get("redacted") is True
        and "by" in value
        and "at" in value
    )


def _field_tombstones_for(payload: dict[str, Any], reader: Any) -> dict[str, Any]:
    """A task event's field values with each tombstone's reason as `reader` may read it."""
    from maity_hub.board import notes

    if not any(is_tombstone(v) for v in payload.values()):
        return payload
    return {k: notes.tombstone_for(v, reader) if is_tombstone(v) else v for k, v in payload.items()}


def _task_copy_for(payload: dict[str, Any], reader: Any) -> dict[str, Any]:
    """An event's copy of a card (`task`) with each redacted field's reason as `reader` may
    read it."""
    task = payload.get("task")
    if not isinstance(task, dict) or not any(is_tombstone(v) for v in task.values()):
        return payload
    return {**payload, "task": _field_tombstones_for(task, reader)}


def _standing_of(conn: Connection, events: Sequence[Any], reader: Any) -> dict[int, dict[str, Any]]:
    """Per event `seq`, what a sentence of its actor can bind this reader to (docs/agents.md
    rule 4, §8.1): `trust` and `role` today, null once it left, and whether it answers to another
    owner than the reader. Only for a member, who reads all of it in the member list anyway. A
    bridge's call counts as the hub ran it (§2.3): its trust capped as in `Membership.trust`, and
    the bridge's owner counts too, since the text is the bridge's."""
    wanted = {e.actor_membership for e in events if e.actor_membership is not None}
    if getattr(reader, "trust", None) is None or not wanted:  # nobody, or an `Outsider` (§9.2)
        return {}
    m = t.membership.c
    rows = conn.execute(
        select(m.id, m.agent_id, m.human_id, m.trust, m.role, m.active, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.id.in_({*wanted, reader.id}))
    ).all()
    members = {r.id: r for r in rows}
    owners = {r.id: r.owner_id if r.agent_id is not None else r.human_id for r in rows}
    mine = owners.get(reader.id)
    bridges = {e.actor_bridge["member_id"] for e in events if e.actor_bridge}
    bridge_owners: dict[str, str] = (
        dict(
            conn.execute(
                select(t.agent_profile.c.id, t.agent_profile.c.owner_id).where(
                    t.agent_profile.c.id.in_(bridges)
                )
            ).all()
        )
        if bridges
        else {}
    )
    found: dict[int, dict[str, Any]] = {}
    for event in events:
        row = members.get(event.actor_membership)
        if row is None:
            continue
        trust = row.trust if row.active else None
        cross = owners[row.id] != mine
        if event.actor_bridge:
            trust = "member" if trust in ("owner", "admin") else trust
            cross = cross or bridge_owners.get(event.actor_bridge["member_id"]) != mine
        found[event.seq] = {
            "trust": trust,
            "role": row.role if row.active else None,
            "cross_owner": cross,
        }
    return found


def event_views(conn: Connection, rows: Sequence[Any], reader: Any = None) -> list[dict[str, Any]]:
    """`event_view` for several events, with one query for the actors. `reader` (a
    `Membership`) is the member the views are for; without one a redaction's reason is
    hidden, so a caller that forgets to pass it shows less, never more."""
    actors = principal_ids(conn, (r.actor_membership for r in rows))
    from maity_hub.instances import instances_of

    instance_of = instances_of(
        conn, (r.actor_credential_id for r in rows if r.actor_membership is not None)
    )
    human_ids = {r.actor_human_id for r in rows if r.actor_human_id is not None}
    human_rows = (
        {
            h.id: h
            for h in conn.execute(
                select(t.human.c.id, t.human.c.handle, t.human.c.deleted_at).where(
                    t.human.c.id.in_(human_ids)
                )
            )
        }
        if human_ids
        else {}
    )
    agent_ids = {r.actor_agent_id for r in rows if getattr(r, "actor_agent_id", None)}
    agent_rows = {}
    if agent_ids:
        owner = t.human.alias("agent_owner")
        agent_rows = {
            r.id: r
            for r in conn.execute(
                select(
                    t.agent_profile.c.id,
                    t.agent_profile.c.handle,
                    owner.c.handle.label("owner_handle"),
                )
                .join(owner, owner.c.id == t.agent_profile.c.owner_id)
                .where(t.agent_profile.c.id.in_(agent_ids))
            ).all()
        }
    runner_ids = {r.actor_runner_id for r in rows if r.actor_runner_id is not None}
    runner_names = (
        dict(
            conn.execute(
                select(t.runner.c.id, t.runner.c.name).where(t.runner.c.id.in_(runner_ids))
            ).all()
        )
        if runner_ids
        else {}
    )
    from maity_hub.group_chats import reason_readers as group_reason_readers

    reason_readers = group_reason_readers(
        conn,
        {
            r.conversation_id
            for r in rows
            if r.conversation_id and (r.redacted or r.kind == "event_redacted")
        },
    )
    decided = ticker_read.details(conn, rows)
    notices = ticker_read.ticker_subjects(conn, rows)
    standing = _standing_of(conn, rows, reader)
    restricted_reads = _RestrictedReads(conn, reader)
    views = []
    for row in rows:
        actor: dict[str, Any] | None = None
        if row.actor_membership is not None:
            actor = {
                "kind": "member",
                "member_id": actors[row.actor_membership],
                # Through a bridge the served agent has no instance; `via` names the bridge's.
                "instance": (
                    None if row.actor_bridge else instance_of.get(row.actor_credential_id or "")
                ),
                "session_id": row.actor_session_id,
                "harness": row.actor_harness,
                "model": row.actor_model,
            }
            if row.actor_bridge:  # made by a bridge for the member (§2.3)
                actor["via"] = row.actor_bridge
            actor.update(standing.get(row.seq, {}))
        elif row.actor_human_id is not None:  # §8.1
            who = human_rows.get(row.actor_human_id)
            actor = {
                "kind": "human",
                "id": row.actor_human_id,
                "handle": who.handle if who is not None else None,
                "via": row.actor_via,
            }
            if who is not None and deleted(who):
                actor.update(deleted_person())
        elif getattr(row, "actor_agent_id", None) is not None:  # §8.1, §9.5
            who = agent_rows.get(row.actor_agent_id)
            actor = {
                "kind": "agent",
                "id": row.actor_agent_id,
                "handle": who.handle if who is not None else None,
                "name": (
                    mentions.global_name(who.owner_handle, who.handle) if who is not None else None
                ),
                "instance": row.actor_instance,
            }
        elif row.actor_report_id is not None:  # §16.8: the admin is named in the report only
            actor = {"kind": "moderation", "report_id": row.actor_report_id}
        elif row.actor_runner_id is not None:  # §15.10
            actor = {
                "kind": "runner",
                "id": row.actor_runner_id,
                "name": runner_names.get(row.actor_runner_id),
                "credential_id": row.actor_credential_id,
                "session_id": row.actor_session_id,
                "via": row.actor_via,
            }
        payload = _without_reason(row, reader, reason_readers.get(row.conversation_id or ""))
        if row.kind == "project_updated":
            payload = shaped_restricted(row, payload, restricted_reads)
        audience = row.audience
        if row.kind == "event_redacted" and row.subject_id in notices:
            audience = ticker_read.shaped_audience(audience, reader)  # like the item it removed
        as_page = row.kind == "ticker" and getattr(reader, "trust", None) == OUTSIDE
        if as_page:
            # As the project's page shows it, no more (§17.5, §16.9): no actor, no audience
            # but `all`, no `wakes`, no paths, reasons or request.
            from maity_hub import public_snapshot

            actor = None
            audience = ["all"]
            if not row.redacted:
                payload = public_snapshot.entry_of(conn, row.payload or {})
        elif row.kind == "ticker":
            # Shaped per reader on every path that returns it (§17.5), its tombstone too.
            if row.redacted:
                audience = ticker_read.shaped_audience(audience, reader)
            else:
                payload, audience = ticker_read.shaped(
                    payload, audience, reader, decided.get(row.seq)
                )
        views.append(
            {
                "seq": row.seq,
                "kind": row.kind,
                "at": ts(row.at),
                "actor": actor,
                "subject": (
                    {"type": row.subject_type, "id": row.subject_id} if row.subject_type else None
                ),
                "audience": audience,
                **({} if as_page else _wakes(row, reader)),
                "payload": payload,
                "redacted": row.redacted,
            }
        )
    # A deleted account in a stored payload is shown as one, for every reader (§2.9).
    for view, payload in zip(
        views, shape_deleted(conn, [v["payload"] for v in views]), strict=True
    ):
        view["payload"] = payload
    from maity_hub import moderation  # moderation reads views; imported here, not at the top

    held = moderation.holds_of(
        conn, "message", [f"{r.project_id}/{r.seq}" for r in rows if r.kind == "message"]
    )
    for row, view in zip(rows, views, strict=True):
        found = held.get(f"{row.project_id}/{row.seq}") if row.kind == "message" else None
        if found is not None:  # only while a hold stands on the message (§16.8)
            view["moderation"] = found
    from maity_hub import access, events, public_cards

    if access.reads_from_outside(reader):
        # Project the saved edges at read time, the same way as the card itself. A partial
        # update keeps only fields present in that event; the event's stored body stays intact.
        cards = [
            {**view["payload"], "id": events.event_card(row), "_seq": row.seq}
            for row, view in zip(rows, views, strict=True)
            if row.kind in events.OUTSIDE_CARD_KINDS
        ]
        projected = {card["_seq"]: card for card in public_cards.outside_views(conn, cards)}
        kept = []
        for row, view in zip(rows, views, strict=True):
            if row.kind in events.OUTSIDE_CARD_KINDS:
                projected_card = projected.get(row.seq)
                if projected_card is None:
                    continue
                payload = dict(view["payload"])
                # A report and its observation as the card's view shows them (§2.3, §6.6).
                for key in (
                    *public_cards.EDGE_FIELDS,
                    "children",
                    "release",
                    "parent",
                    "report",
                    "observed",
                    "mismatch",
                ):
                    if key in payload:
                        payload[key] = projected_card[key]
                view["payload"] = payload
            kept.append(view)
        return kept
    return views


class _RestrictedReads:
    """How one reader reads `settings.restricted_access` in `project_updated` (§6.1 "Reading
    the setting"), decided once per batch and only when a batch holds such an event."""

    def __init__(self, conn: Connection, reader: Any) -> None:
        self.conn, self.reader = conn, reader
        self._full: bool | None = None

    def shape(self, value: Any) -> Any:
        from maity_hub import restricted

        project = getattr(self.reader, "project", None)
        if project is None:
            return restricted.announced(self.conn, None, value, None, False)
        if self._full is None:
            self._full = restricted.reads_members(self.conn, project, self.reader)
        return restricted.announced(self.conn, project, value, self.reader, self._full)


def shaped_restricted(row: Any, payload: Any, reads: _RestrictedReads) -> Any:
    """A `project_updated` naming `settings.restricted_access`, served per reader at read: the
    stored `{mode, members}` or `{mode, included}` (§6.1)."""
    fields = (payload or {}).get("fields") if isinstance(payload, dict) else None
    if not isinstance(fields, dict) or "settings.restricted_access" not in fields:
        return payload
    value = reads.shape(fields["settings.restricted_access"])
    return {**payload, "fields": {**fields, "settings.restricted_access": value}}


def _wakes(row: Any, reader: Any = None) -> dict[str, Any]:
    """The instances a team's wake rule chose, as addresses; absent when no team's rule
    narrowed the event (§8.2). Where the audience holds a watch's token, or a restricted text's
    (`restricted:`), only the reader's own entries: the others would tell who watches the card,
    or who is in the set (§6.4)."""
    if row.wakes is None:
        return {}
    chosen = row.wakes
    if any(
        isinstance(token, str) and token.startswith(("watchers:", "restricted:"))
        for token in row.audience or []
    ):
        own = getattr(reader, "principal_id", None)
        chosen = {member: ids for member, ids in chosen.items() if member == own}
        if not chosen:
            return {}
    return {"wakes": [f"{member}#{instance}" for member, ids in chosen.items() for instance in ids]}
