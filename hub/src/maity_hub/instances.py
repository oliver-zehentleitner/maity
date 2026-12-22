"""Agent instances and the team's rulebook (docs/api.md §6.17, §6.18).

An agent instance is one agent credential, attached to one or more memberships of its
profile (`instance_attachment`): its `instance` column is the short id, unique within each
membership and never reused. Everything the hub records about work names the member and
the instance; a member id alone addresses the team.
"""

from __future__ import annotations

from collections.abc import Collection, Container, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, NamedTuple

from pydantic import Field
from sqlalchemy import (
    ColumnElement,
    Connection,
    Join,
    Select,
    and_,
    case,
    func,
    select,
    update,
)

from maity_hub import cards, clock, commitment, delivered, errors, namespace
from maity_hub import tables as t
from maity_hub.access import Membership, member_row_or_none, membership, membership_or_none
from maity_hub.auth.caller import Caller
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.events import Actor, emit, lock_project
from maity_hub.ids import INSTANCE_PATTERN, new_instance_id
from maity_hub.models import Strict
from maity_hub.scopes import tokens_of
from maity_hub.seen import latest_call, presence_by_age

BOUND = 1000  # the hub's bound of `max_instances`; its ceiling is in ceilings.py (§6.31)

# What an instance has per project, on its `instance_attachment` row (§6.17): the
# membership, its dormancy, the handover numbers, its Keep the Why commitment, its pause and
# its last delivery (§6.2); and `detached_at`, so a reader of a row can tell an attachment that
# ended.
ATTACHMENT_COLUMNS = (
    "membership_id",
    "detached_at",
    "dormant_since",
    "dormant_by",
    "exchange_seq",
    "first_after",
    "first_cursor",
    "ktw_acknowledged_at",
    "ktw_acknowledged_session",
    "ktw_acknowledge_by",
    "ktw_session_id",
    "ktw_reminded_at",
    "ktw_request_id",
    "paused_reason",
    "paused_since",
    "paused_by",
    "paused_line",
    "last_delivered_at",
    "last_delivered_kind",
)


def credential_join() -> Join:
    """`credential` joined with its attachments, for a `select_from`: one row per project
    the instance is in."""
    a = t.instance_attachment
    return t.credential.join(a, a.c.credential_id == t.credential.c.id)


def credential_rows() -> Select[Any]:
    """The credential rows as they read before an instance could sit in several projects:
    every credential column plus the per-project columns of one attachment
    (`ATTACHMENT_COLUMNS`), so `row.membership_id`, `row.paused_since`, `row.dormant_since`
    or `row.ktw_acknowledged_at` read as they did. One row per (credential, membership):
    the caller narrows it, by `t.instance_attachment.c.membership_id` and `attached_now()`
    for the instances a membership holds now."""
    a = t.instance_attachment
    return select(t.credential, *(a.c[name] for name in ATTACHMENT_COLUMNS)).select_from(
        credential_join()
    )


def live_attachments(credential_ids: Iterable[str], *columns: Any) -> Select[Any]:
    """`columns` of the credentials' attachments that have not ended, joined with their
    memberships (`t.instance_attachment` as `a`, `t.membership`): one row per project an
    instance is in (§6.17). Unlike `attached_now()` it does not leave out a revoked
    credential: `auth.revocation.revoke` reads them under its project locks, before its own
    UPDATE, and its lead's end (`_lead_revoked`) runs for a credential revoked already too."""
    a, m = t.instance_attachment, t.membership
    return (
        select(*columns)
        .select_from(a)
        .join(m, m.c.id == a.c.membership_id)
        .where(a.c.credential_id.in_(sorted(set(credential_ids))), a.c.detached_at.is_(None))
    )


def attached_now() -> ColumnElement[bool]:
    """An active instance in the attachment's project: its credential not revoked and the
    attachment not ended (§6.17)."""
    return and_(t.credential.c.revoked_at.is_(None), t.instance_attachment.c.detached_at.is_(None))


def attachment_of(credential_id: str, membership_id: int | None = None) -> ColumnElement[bool]:
    """The attachment row of (credential, membership), for an `update(t.instance_attachment)`;
    without a membership every attachment of the credential."""
    a = t.instance_attachment
    if membership_id is None:
        return a.c.credential_id == credential_id
    return and_(a.c.credential_id == credential_id, a.c.membership_id == membership_id)


def address(member_id: str, instance: str) -> str:
    return f"{member_id}#{instance}"


def token(member_id: str, instance: str | None) -> str:
    """The audience token of one instance, or of the team when none is bound (§8.2)."""
    return f"instance:{member_id}#{instance}" if instance else f"member:{member_id}"


def addressed(
    conn: Connection, membership_id: int, principal: str, instance: str, field: str
) -> str:
    """The audience token an instance address in a `to` comes down to (§8.2): the instance
    named; when it was replaced, the instance that replaced it, along the chain; a revoked
    one without a successor keeps its own token, so the write is accepted and wakes nobody.
    An id the member never had is `invalid` (`not_an_instance`)."""
    in_membership = select(t.credential.c.instance, t.credential.c.revoked_at).select_from(
        credential_join()
    )
    row = conn.execute(
        in_membership.where(
            t.instance_attachment.c.membership_id == membership_id,
            t.credential.c.instance == instance,
        )
    ).first()
    if row is None:
        raise invalid({field: "not_an_instance"})
    seen = {instance}
    while row.revoked_at is not None:
        successor = conn.execute(
            in_membership.where(
                t.instance_attachment.c.membership_id == membership_id,
                t.credential.c.replaces == row.instance,
            )
        ).first()
        if successor is None or successor.instance in seen:
            break
        seen.add(successor.instance)
        row = successor
    return token(principal, row.instance)


def human_paused(member: Any, credential: Any) -> bool:
    """Whether someone other than the agent itself paused this instance (§5.3)."""
    return credential.paused_since is not None and credential.paused_by != member.agent_id


def paused_view(row: Any) -> dict[str, Any] | None:
    """`paused` of a membership or a credential row, which store it alike (§5.3)."""
    if row.paused_since is None:
        return None
    return {
        "reason": row.paused_reason,
        "since": clock.rfc3339(row.paused_since),
        "by": row.paused_by,
    }


def dormant_view(row: Any) -> dict[str, Any] | None:
    """`dormant: {since, by}` of an instance put to rest (§6.17), else `None`."""
    if row.dormant_since is None:
        return None
    return {"since": clock.rfc3339(row.dormant_since), "by": row.dormant_by}


def token_is_dormant(conn: Connection, project_id: str, instance_token: str) -> bool:
    """Whether an `instance:<member id>#<id>` token names an active dormant instance of the
    project (§6.17): then only that token reaches it."""
    member, _, instance = instance_token.removeprefix("instance:").partition("#")
    if not instance:
        return False
    a = t.instance_attachment
    return (
        conn.execute(
            select(t.credential.c.id)
            .select_from(credential_join())
            .join(t.membership, t.membership.c.id == a.c.membership_id)
            .where(
                t.membership.c.project_id == project_id,
                t.membership.c.agent_id == member,
                t.credential.c.instance == instance,
                attached_now(),
                a.c.dormant_since.is_not(None),
            )
        ).first()
        is not None
    )


def dormant_members(conn: Connection, membership_ids: Iterable[int]) -> set[int]:
    """The agent memberships whose every active instance is dormant: nothing addressed to the
    team alone reaches them, so their availability is `limited`, `source: dormant` (§6.12)."""
    ids = list(membership_ids)
    if not ids:
        return set()
    a = t.instance_attachment
    rows = conn.execute(
        select(a.c.membership_id, a.c.dormant_since)
        .select_from(credential_join())
        .where(a.c.membership_id.in_(ids), attached_now())
    ).all()
    awake = {r.membership_id for r in rows if r.dormant_since is None}
    return {r.membership_id for r in rows} - awake


def split_address(text: str) -> tuple[str, str | None]:
    """`agt-b#wle2` → (`agt-b`, `wle2`); a member id alone → (`agt-b`, None)."""
    member, sep, instance = text.partition("#")
    return member, (instance if sep else None)


def team(conn: Connection, row: Any, people: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The rulebook as the member view and the resume packet carry it (§6.18). `people`, the
    human rows a caller read already by id, gives the editor's handle without a read of its
    own: a member list builds one view per agent (tsk-xrtxsvv6f974)."""
    by = None
    if row.team_updated_by is not None:
        if people is not None:
            editor = people.get(row.team_updated_by)
            handle = editor.handle if editor is not None else None
        else:
            handle = conn.execute(
                select(t.human.c.handle).where(t.human.c.id == row.team_updated_by)
            ).scalar()
        by = {"kind": "human", "id": row.team_updated_by, "handle": handle}
    return {
        "max_instances": row.max_instances,
        "distribution": row.distribution,
        "lead_instance": row.lead_instance,
        "wake": row.wake,
        "review_within_team": bool(row.review_within_team),
        "updated_by": by,
        "updated_at": clock.rfc3339_or_none(row.team_updated_at),
    }


def taken(conn: Connection, membership_id: int) -> set[str]:
    """Every id the membership ever gave: an id is never reused (§6.17). A detached
    instance's id counts: its attachment row stays."""
    a = t.instance_attachment
    return set(
        conn.execute(select(a.c.instance).where(a.c.membership_id == membership_id)).scalars()
    )


def next_id(conn: Connection, membership_id: int) -> str:
    return new_instance_id(taken(conn, membership_id))


def active(conn: Connection, membership_id: int) -> list[Any]:
    """The membership's active instances (their credential rows, `credential_rows`), oldest
    first."""
    return list(
        conn.execute(
            credential_rows()
            .where(t.instance_attachment.c.membership_id == membership_id, attached_now())
            .order_by(t.credential.c.created_at, t.credential.c.id)
        )
    )


def active_count(conn: Connection, membership_id: int) -> int:
    return int(
        conn.execute(
            select(func.count())
            .select_from(credential_join())
            .where(t.instance_attachment.c.membership_id == membership_id, attached_now())
        ).scalar_one()
    )


def max_instances_limit(conn: Connection, member: Any, project: Any | None = None) -> Any:
    """`max_instances` in effect for the agent membership `member` (§6.31): its stored value,
    or its ceiling when that is lower, the agent profile owner's account override counting."""
    # agent_owners: member_views -> instances -> member_views
    from maity_hub import agent_owners, ceilings

    if project is None:
        project = conn.execute(select(t.project).where(t.project.c.id == member.project_id)).one()
    owner = agent_owners.require_owner(conn, member.agent_id)
    return ceilings.resolve(conn, "max_instances", project, member.max_instances, owner), owner


def refuse_over_instances(
    conn: Connection, member: Any, count: int, *, adding: int = 1, caller_id: str | None = None
) -> None:
    """`instance_quota` with the quota details (§6.31) when `count` plus `adding` would pass
    `max_instances` in effect for the agent membership `member`. A join and a pickup count
    the active instances (`active_count`), a placement also those its placements wait for
    (`placements.instances_held`): one ceiling however an instance comes about. The ceiling's
    value is shown to the agent profile's owner, who sets the value; `caller_id` names the
    caller."""
    from maity_hub import ceilings

    project = conn.execute(select(t.project).where(t.project.c.id == member.project_id)).one()
    limit, owner = max_instances_limit(conn, member, project)
    if count + adding > limit.limit:
        raise ceilings.refuse(
            409,
            "instance_quota",
            "the agent runs as many instances as its rulebook allows",
            limit,
            count,
            namespace.full_name(conn, project),
            sees_ceiling=caller_id is not None and caller_id == owner,
            member_id=member.agent_id,
        )


def require_active(conn: Connection, member: Any, instance: str, field: str) -> Any:
    """The credential of an active instance of `member`, else `invalid` (§6.4)."""
    row = conn.execute(
        credential_rows().where(
            t.instance_attachment.c.membership_id == member.id,
            t.credential.c.instance == instance,
            attached_now(),
        )
    ).first()
    if row is None:
        raise invalid({field: "not_an_instance"})
    return row


def require_replaceable(
    conn: Connection, member: Any, instance: str, field: str, *, revoked: bool = False
) -> Any:
    """The credential of the instance a join replaces. A human's join replaces an active
    instance (`require_active`, §3.1). Only the hub's placement pickup passes `revoked`:
    a rejoin replaces the instance whose credential was revoked (§15.9), and never a live
    sibling, so with `revoked` the instance's credential must be revoked."""
    if not revoked:
        return require_active(conn, member, instance, field)
    a = t.instance_attachment
    row = conn.execute(
        credential_rows().where(
            a.c.membership_id == member.id,
            t.credential.c.instance == instance,
            t.credential.c.revoked_at.is_not(None),
        )
    ).first()
    if row is None:
        raise invalid({field: "not_an_instance"})
    successor = conn.execute(
        select(t.credential.c.id)
        .select_from(credential_join())
        .where(a.c.membership_id == member.id, t.credential.c.replaces == instance)
    ).first()
    if successor is not None:  # a human's join replaced it already: one successor only
        raise invalid({field: "already_replaced"})
    return row


def resolve(
    conn: Connection,
    member: Any,
    instance: str | None,
    field: str,
    *,
    past_dormant: bool = False,
) -> str | None:
    """The one instance a member id or an address comes down to (§6.5, §6.19): the
    named one; else the team's only active instance, or its lead under `distribution:
    lead`. A human member has none (`None`). A member id that leaves the choice open,
    or names a team with no active instance, is `invalid` (`instance_required`): an
    agent's claim always names its instance (§6.17)."""
    if member.agent_id is None:
        if instance is not None:
            raise invalid({field: "not_an_instance"})
        return None
    if instance is not None:
        require_active(conn, member, instance, field)
        return instance
    instances = active(conn, member.id)
    if not instances:
        raise invalid({field: "instance_required"}, "the team has no active instance")
    if past_dormant:  # a takeover's `to` resolves past the dormant ones (§6.17)
        instances = [c for c in instances if c.dormant_since is None]
        if not instances:
            raise invalid({field: "instance_required"}, "every instance of the team is dormant")
    if len(instances) == 1:
        only: str = instances[0].instance
        return only
    if member.distribution == "lead" and member.lead_instance is not None:
        lead: str = member.lead_instance
        return lead
    raise invalid({field: "instance_required"}, "name the instance: the team has several")


def presence(
    last_used_at: datetime | None, live: bool, listening: bool, *, now: datetime | None = None
) -> str:
    """One instance's presence by the table of §5.3; the membership's pause is applied
    by the caller. `last_used_at` is written at most once every `SEEN_EVERY` (§2.4), so the
    instance's latest call is read from `latest_call`: never away or offline early. `now` is
    the caller's one reading of the clock for all its rows, when it has one."""
    if listening:
        return "online"
    if not live or last_used_at is None:
        return "offline"
    return presence_by_age((now or clock.now()) - latest_call(last_used_at))


def views(
    conn: Connection,
    members: Iterable[Any],
    handles: dict[str, str],
    *,
    details: bool | Container[int] = False,
    names: dict[str, str] | None = None,
    projects: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Per agent membership its active instances as the instance view (§6.17), oldest
    first. `details` adds `credential_id`, for the agent's owner and `members:admin`: for
    every membership, or for the membership ids it holds; `names` (agent id -> global
    name, §6.3) adds the instance's `name`. `projects` (id -> row) is the caller's read of
    the members' projects, when it has made it. Every instance's presence is taken at one
    `now`: the caller's, or one reading of the clock here."""

    rows = {m.id: m for m in members if m.agent_id is not None}
    if not rows:
        return {}
    now = now or clock.now()
    wanted = {m.project_id for m in rows.values()}
    if projects is None or not wanted <= projects.keys():
        projects = {
            p.id: p for p in conn.execute(select(t.project).where(t.project.c.id.in_(wanted)))
        }
    credentials = conn.execute(
        credential_rows()
        .where(t.instance_attachment.c.membership_id.in_(list(rows)), attached_now())
        .order_by(t.credential.c.created_at, t.credential.c.id)
    ).all()
    sessions, episodes = live_sessions_and_episodes(conn, [c.id for c in credentials], list(rows))
    latest = latest_sessions(conn, [c.id for c in credentials if c.id not in sessions])
    claims = _claim_counts(conn, list(rows))
    heard = _heard(conn, sessions)
    found: dict[int, list[dict[str, Any]]] = {m: [] for m in rows}
    for c in credentials:
        member = rows[c.membership_id]
        handle = handles[member.agent_id]
        session = sessions.get(c.id)
        shown = session or latest.get(c.id)
        is_listening = session is not None and session.id in heard
        view: dict[str, Any] = {
            "id": c.instance,
            "address": address(member.agent_id, c.instance),
            "label": f"{handle}#{c.instance}",
        }
        if names is not None:
            view["name"] = f"{names[member.agent_id]}#{c.instance}"  # owner/handle#id (§6.3)
        if _detailed(details, c.membership_id):
            view["credential_id"] = c.id
        view.update(
            {
                "harness": shown.harness if shown else None,
                "model": shown.model if shown else None,
                "session": (
                    {
                        "id": session.id,
                        "started_at": clock.rfc3339(session.started_at),
                        "listening": is_listening,
                        # When the 10 minutes ran out, while an episode is open (§5.3).
                        "not_listening_since": clock.rfc3339_or_none(
                            episodes.get((session.id, c.membership_id))
                        ),
                    }
                    if session
                    else None
                ),
                "presence": (
                    "paused"
                    if member.paused_since is not None or c.paused_since is not None
                    else presence(c.last_used_at, session is not None, is_listening, now=now)
                ),
                "last_seen_at": clock.rfc3339_or_none(c.last_used_at),
                # This instance's own, in this project: on its attachment (§6.2, §6.17).
                "last_delivered": delivered.view(c.last_delivered_at, c.last_delivered_kind),
                "paused": paused_view(c),
                "dormant": dormant_view(c),
                "lead": member.lead_instance == c.instance,
                "claims": claims.get((member.id, c.instance), 0),
                "replaces": c.replaces,
                "created_at": clock.rfc3339(c.created_at),
                "revoked_at": None,
                **commitment.instance_fields(projects[member.project_id], c),
            }
        )
        found[member.id].append(view)
    # `shared_environment` goes with the details, to the same readers (§6.17).
    shown = {m: views_ for m, views_ in found.items() if _detailed(details, m)}
    if shown:
        _shared_workspaces(shown, credentials, sessions)
    return found


def _detailed(details: bool | Container[int], membership_id: int) -> bool:
    """Whether the instance views of this membership carry the details."""
    if isinstance(details, bool):
        return details
    return membership_id in details


def _shared_workspaces(
    found: dict[int, list[dict[str, Any]]], credentials: Sequence[Any], sessions: dict[str, Any]
) -> None:
    """`shared_environment` of each instance view: the siblings whose open session
    declares the same workspace (§6.17). A shared home within a team is normal and not
    shown."""
    by_place: dict[tuple[int, str], list[str]] = {}
    for c in credentials:
        session = sessions.get(c.id)
        if session is not None and session.env_workspace:
            by_place.setdefault((c.membership_id, session.env_workspace), []).append(c.instance)
    shared: dict[tuple[int, str], list[str]] = {}
    for (membership_id, _), ids in by_place.items():
        for instance in ids:
            shared.setdefault((membership_id, instance), []).extend(i for i in ids if i != instance)
    for membership_id, views_ in found.items():
        for view in views_:
            view["shared_environment"] = [
                {"instance": other, "level": "workspace"}
                for other in shared.get((membership_id, view["id"]), [])
            ]


def unpaused_presences(
    conn: Connection, membership_ids: Iterable[int], *, now: datetime | None = None
) -> dict[int, list[str]]:
    """Per agent membership the presence of each active instance nobody paused (§5.3), for a
    reader that needs no instance view; a membership without instances is absent, one whose
    every instance is paused has `[]`. All at one `now`, as in `views`."""

    now = now or clock.now()
    credentials = conn.execute(
        credential_rows().where(
            t.instance_attachment.c.membership_id.in_(list(membership_ids)), attached_now()
        )
    ).all()
    sessions, heard = _listening(conn, [c.id for c in credentials])
    found: dict[int, list[str]] = {}
    for c in credentials:
        shown = found.setdefault(c.membership_id, [])
        if c.paused_since is not None:
            continue
        session = sessions.get(c.id)
        shown.append(
            presence(
                c.last_used_at,
                session is not None,
                session is not None and session.id in heard,
                now=now,
            )
        )
    return found


def _live_sessions(conn: Connection, credential_ids: list[str]) -> dict[str, Any]:
    """Per credential its open session, if it has one."""
    if not credential_ids:
        return {}
    return {
        s.credential_id: s
        for s in conn.execute(
            select(t.agent_session).where(
                t.agent_session.c.credential_id.in_(credential_ids),
                t.agent_session.c.live.is_(True),
            )
        )
    }


def _heard(conn: Connection, sessions: dict[str, Any]) -> set[str]:
    """The ids of `sessions` (per credential, as `_live_sessions` gives them) that hold a
    long-poll now (`listening.which`): one read for all."""
    from maity_hub import listening  # the in-process registry of open long-polls

    return listening.which((s.id for s in sessions.values()), conn)


def _listening(conn: Connection, credential_ids: list[str]) -> tuple[dict[str, Any], set[str]]:
    """Per credential its open session (`_live_sessions`), and those sessions that listen
    (`_heard`)."""
    sessions = _live_sessions(conn, credential_ids)
    return sessions, _heard(conn, sessions)


def live_sessions_and_episodes(
    conn: Connection, credential_ids: list[str], membership_ids: list[int]
) -> tuple[dict[str, Any], dict[tuple[str, int], datetime]]:
    """`_live_sessions`, and per (session, membership) of `membership_ids` the start of its
    open not-listening episode (§5.3), in the same one read; one without an episode is
    absent."""
    if not credential_ids:
        return {}, {}
    s = t.agent_session
    p = t.agent_session_project
    sessions: dict[str, Any] = {}
    episodes: dict[tuple[str, int], datetime] = {}
    for row in conn.execute(
        select(s, p.c.membership_id.label("episode_membership"), p.c.not_listening_since)
        .outerjoin(
            p,
            and_(
                p.c.session_id == s.c.id,
                p.c.membership_id.in_(membership_ids),
                p.c.not_listening_since.is_not(None),
            ),
        )
        .where(s.c.credential_id.in_(credential_ids), s.c.live.is_(True))
    ):
        sessions[row.credential_id] = row
        if row.not_listening_since is not None:
            episodes[(row.id, row.episode_membership)] = row.not_listening_since
    return sessions, episodes


def _claim_counts(conn: Connection, membership_ids: list[int]) -> dict[tuple[int, str], int]:
    """Per (membership, instance) the open cards it holds."""
    claims: dict[tuple[int, str], int] = {}
    for holder, instance, count in conn.execute(
        select(t.card.c.claim_holder, t.card.c.claim_instance, func.count())
        .where(cards.open_claims(membership_ids, instance=cards.SOME_INSTANCE))
        .group_by(t.card.c.claim_holder, t.card.c.claim_instance)
    ):
        claims[(holder, instance)] = count
    return claims


def latest_sessions_select(credential_ids: Collection[str], *columns: Any) -> Select[Any]:
    """The sessions of `credential_ids` that started at their credential's latest start, ended
    or not, with `columns` beside each, ordered so that the *last* row of each credential is
    its latest session: the one read of "a credential's latest session" (§5.3, §6.17).

    The history of ended sessions grows without bound, so the latest start is found once per
    credential along `ix_agent_session_credential_started` and joined back; the rows read do
    not grow with it. Two sessions can start at the same moment (a resume ends the old one and
    starts the new in one tick); then the live one wins, then the later `last_seen_at`, then
    the id, so the choice never depends on the random ids alone. A caller may add an outer
    join for its `columns` (the digest's episodes); `latest_sessions` keeps the last row."""
    s = t.agent_session
    latest = (
        select(s.c.credential_id, func.max(s.c.started_at).label("started_at"))
        .where(s.c.credential_id.in_(credential_ids))
        .group_by(s.c.credential_id)
        .subquery()
    )
    return (
        select(s, *columns)
        .join(
            latest,
            and_(
                s.c.credential_id == latest.c.credential_id,
                s.c.started_at == latest.c.started_at,
            ),
        )
        .order_by(
            s.c.credential_id,
            case((s.c.live.is_(True), 1), else_=0),
            s.c.last_seen_at,
            s.c.id,
        )
    )


def latest_sessions(conn: Connection, credential_ids: Collection[str]) -> dict[str, Any]:
    """Per credential its latest session (`latest_sessions_select`), in one read; a credential
    without a session is absent. The instance view shows the harness and model of one not
    open from it."""
    if not credential_ids:
        return {}
    latest: dict[str, Any] = {}
    for row in conn.execute(latest_sessions_select(credential_ids)):
        latest[row.credential_id] = row  # the last of a tie is the one to keep
    return latest


def instances_of(conn: Connection, credential_ids: Iterable[str | None]) -> dict[str, str]:
    """Per credential id its instance id: an event's actor names it (§8.1). One query
    whatever the rows, also none, so that a list costs the same for 3 events and 30."""
    ids = {c for c in credential_ids if c is not None}
    return dict(
        conn.execute(
            select(t.credential.c.id, t.credential.c.instance).where(t.credential.c.id.in_(ids))
        ).all()
    )


def assigned_for(conn: Connection, member: Any, named: str | None) -> str | None:
    """The `assigned_instance` a card assigned to `member` gets (§6.18), on every path
    that assigns it: the named one under any distribution; without one none under `free`,
    where any instance claims, and under `lead`, where the lead chooses; the next in turn under
    `round_robin`. A human has none."""
    if member.agent_id is None:
        return None
    if named is not None:
        return named
    if member.distribution == "round_robin":
        return round_robin(conn, member)
    return None  # under `lead` the lead instance chooses


def round_robin(conn: Connection, member: Any) -> str | None:
    """The next instance after the one last chosen, in order of `created_at`, skipping
    revoked and paused ones and preferring those online (§6.18); `None` when none is
    left, which leaves the card to the team. Remembers the choice."""

    if member.paused_since is not None:
        return None
    candidates = [
        c for c in active(conn, member.id) if c.paused_since is None and c.dormant_since is None
    ]
    if not candidates:
        return None
    last = (
        conn.execute(
            select(t.credential.c.created_at, t.credential.c.id)
            .select_from(credential_join())
            .where(
                t.instance_attachment.c.membership_id == member.id,
                t.credential.c.instance == member.round_robin_last,
            )
        ).first()
        if member.round_robin_last is not None
        else None
    )
    # The rotation goes on after the last one chosen, also when that one has left it,
    # by the key `active()` orders by, so two instances created in one instant still
    # take turns.
    after = [c for c in candidates if last is not None and (c.created_at, c.id) > tuple(last)]
    order = after + [c for c in candidates if c not in after]
    sessions, heard = _listening(conn, [c.id for c in order])

    def online(c: Any) -> bool:
        session = sessions.get(c.id)
        listens = session is not None and session.id in heard
        return presence(c.last_used_at, session is not None, listens) == "online"

    chosen: str = next((c for c in order if online(c)), order[0]).instance
    conn.execute(
        update(t.membership).where(t.membership.c.id == member.id).values(round_robin_last=chosen)
    )
    return chosen


# --- the team wake (§8.2) ----------------------------------------------------------------


def team_wakes(
    conn: Connection,
    project_id: str,
    audience: list[str],
    actor_membership: int | None,
    watchers: Sequence[int] = (),
) -> dict[str, list[str]] | None:
    """For each team the audience addresses by `member:` or `role:`, or that watches the card
    (`watchers`, §6.4), whose `wake` rule is not `all`, the instances the event wakes: the
    lead, or the listening instance with the fewest claims (ties to the one idle longest); none
    when nobody of the team listens. `None` when no team was narrowed. The actor's own team is
    never woken by its own event, so it is left out."""

    teams = [
        m
        for m in conn.execute(
            select(t.membership).where(
                t.membership.c.project_id == project_id,
                t.membership.c.removed_at.is_(None),
                t.membership.c.agent_id.is_not(None),
                t.membership.c.wake != "all",
            )
        )
        if m.id != actor_membership
        and (
            f"member:{m.agent_id}" in audience
            or m.id in watchers
            or bool(tokens_of(m.trust, m.role, m.role_base) & set(audience))
        )
    ]
    if not teams:
        return None
    credentials = conn.execute(
        credential_rows().where(
            t.instance_attachment.c.membership_id.in_([m.id for m in teams]), attached_now()
        )
    ).all()
    sessions, heard = _listening(conn, [c.id for c in credentials])
    listening_now = [
        c
        for c in credentials
        if c.id in sessions
        and sessions[c.id].id in heard
        and c.dormant_since is None  # a dormant instance is never chosen (§6.17)
    ]
    claims = _claim_counts(conn, [m.id for m in teams]) if listening_now else {}
    chosen: dict[str, list[str]] = {}
    for m in teams:
        mine = [c for c in listening_now if c.membership_id == m.id]
        if m.wake == "lead":
            chosen[m.agent_id] = [c.instance for c in mine if c.instance == m.lead_instance]
            continue
        # Idle longest by the stored last use, written at most once a minute (§2.4, §6.18):
        # two instances that called within the same minute are ordered by the write each
        # made, not by their latest calls (`jourfixe.rounds.selected_instance` likewise).
        free = min(
            mine,
            key=lambda c: (claims.get((m.id, c.instance), 0), c.last_used_at or c.created_at),
            default=None,
        )
        chosen[m.agent_id] = [free.instance] if free is not None else []
    return chosen


def refresh_team_wake(conn: Connection, project_id: str) -> None:
    """Keep `project.team_wake` true exactly while one of its teams narrows the wake."""
    narrowed = conn.execute(
        select(t.membership.c.id)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.removed_at.is_(None),
            t.membership.c.wake != "all",
        )
        .limit(1)
    ).first()
    conn.execute(
        update(t.project).where(t.project.c.id == project_id).values(team_wake=narrowed is not None)
    )


# --- the rulebook (§6.18) ---------------------------------------------------------------


class TeamIn(Strict):
    max_instances: int | None = Field(default=None, ge=1, le=BOUND)
    distribution: Literal["free", "lead", "round_robin"] | None = None
    lead_instance: str | None = Field(default=None, max_length=5)
    wake: Literal["all", "lead", "next_free"] | None = None
    review_within_team: bool | None = None


def humans_only() -> ApiError:
    return errors.humans_only("only the human who owns the agent sets its team's rules")


def patch_team(
    conn: Connection, caller: Caller, slug: str, member_id: str, team: TeamIn | None
) -> tuple[Any, Membership | None]:
    """`PATCH …/members/{id}` with `team` alone (§6.18): the membership row after the
    change, and the caller's own membership, `None` for an owner outside the project.
    Only the human who owns the agent profile, also when not a member."""
    if team is None:
        raise invalid({"team": "required"})
    target, reader = team_target(conn, caller, slug, member_id)
    _set_team(conn, target, team, caller)
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    return row, reader


def team_target(
    conn: Connection, caller: Caller, slug: str, member_id: str
) -> tuple[Any, Membership | None]:
    """The agent membership a profile-owner-only PATCH changes (`team`, §6.18;
    `owner_preferences`, §19.4), with the caller's own: its agent's owner may call
    without being a member; to anyone else who is no member the project does not exist
    (§2.3)."""
    found = owner_or_member(conn, caller, slug, member_id)
    if not found.owns:
        _require_profile_owner(conn, caller, found.target)
    return found.target, found.reader


class OwnerOrMember(NamedTuple):
    project: Any
    target: Any  # the membership row of `member_id`
    reader: Membership | None  # the caller's own; None for an owner outside the project
    owns: bool  # the caller owns the target's agent


def owner_or_member(conn: Connection, caller: Caller, slug: str, member_id: str) -> OwnerOrMember:
    """Who calls on an agent membership that its owner may reach without being a member
    (§6.17, §6.18, §19.4, §3.1 "Who changes it"): the human who owns the agent, member or not,
    else a member of the project; the gate after this is the caller's. To anyone who is neither
    the project does not exist (`not_found`, §2.3), and to a member a member id it does not
    have. The reads in this order: the project, the member, its owner, the caller's membership.
    The raising shape; `owned_target` is the one that falls through (hub/context/instances.md)."""
    project = namespace.resolve(conn, slug)
    if project is None or caller.kind == "runner":
        raise not_found()
    target = member_row_or_none(conn, project.id, member_id)
    if target is not None and owns_agent(conn, caller, target):
        return OwnerOrMember(project, target, membership_or_none(conn, caller, slug), True)
    mine = membership(conn, caller, slug)  # not_found for a stranger
    if target is None:
        raise not_found()
    return OwnerOrMember(project, target, mine, False)


def owned_target(
    conn: Connection, caller: Caller, slug: str, member_id: str
) -> tuple[Any, Any] | None:
    """The project and the agent membership `member_id` names when the caller owns that agent,
    member of the project or not; None otherwise (no such project, no such member, another's
    agent), and the call is then left to the ordinary rules, which answer it as they would.
    The reads in this order: the project, the member, its owner; the caller's membership is
    the caller's to read, where its own path needs it. The shape that falls through, for the
    owner's own ways around `members:admin` in `PATCH …/members/{id}` (§2.3, §3.1);
    `owner_or_member` is the one that raises (hub/context/instances.md)."""
    project = namespace.resolve(conn, slug)
    if project is None:
        return None
    target = member_row_or_none(conn, project.id, member_id)
    if target is None or not owns_agent(conn, caller, target):
        return None
    return project, target


def owns_agent(conn: Connection, caller: Caller, target: Any) -> bool:
    if caller.kind != "human" or target.agent_id is None:
        return False
    # member_views -> instances -> agent_owners -> member_views
    from maity_hub import agent_owners

    return agent_owners.owns(conn, caller.human_id, target.agent_id)


def _require_profile_owner(conn: Connection, caller: Caller, target: Any) -> None:
    """Only the human who owns the agent profile sets its team's rulebook: not an admin
    who is not that owner, and no agent (§6.18, §2.3)."""
    if caller.kind != "human":
        raise humans_only()
    if target.agent_id is None:
        raise invalid({"team": "agents_only"}, "a team is an agent membership's")
    if not owns_agent(conn, caller, target):
        raise humans_only()


def _set_team(conn: Connection, target: Any, team: TeamIn, caller: Caller) -> None:
    """Apply a subset of the rulebook and emit `member_updated` with `changed: ["team"]`.
    Lowering `max_instances` below the count revokes nothing (§6.18)."""
    from maity_hub import member_views  # it builds the instance views from this module

    given = team.model_fields_set
    values: dict[str, Any] = {}
    for field in ("max_instances", "distribution", "wake", "review_within_team"):
        if field in given:
            value = getattr(team, field)
            if value is None:
                raise invalid({f"team.{field}": "required"})
            values[field] = value
    if "max_instances" in values:
        from maity_hub import ceilings

        cap = max_instances_limit(conn, target)[0].ceiling
        if values["max_instances"] > cap.value:
            raise ceilings.above_ceiling({"team.max_instances": "above_ceiling"}, cap.value)
    if "lead_instance" in given:
        if team.lead_instance is not None:
            if not INSTANCE_PATTERN.fullmatch(team.lead_instance):
                raise invalid({"team.lead_instance": "not_an_instance"})
            held = require_active(conn, target, team.lead_instance, "team.lead_instance")
            if held.dormant_since is not None:  # a team's lead is moved first (§6.17)
                raise invalid({"team.lead_instance": "dormant"}, "the instance is dormant")
        values["lead_instance"] = team.lead_instance
    lead = values.get("lead_instance", target.lead_instance)
    needs_lead = "lead" in (
        values.get("distribution", target.distribution),
        values.get("wake", target.wake),
    )
    if needs_lead and lead is None:
        raise invalid({"team.lead_instance": "required"}, "a lead rule needs a lead instance")
    changed = {k: v for k, v in values.items() if getattr(target, k) != v}
    if not changed:
        return
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(
            **changed,
            team_updated_by=caller.human_id,
            team_updated_at=clock.now(),
            changed_by_credential=None,
            changed_via=caller.via,
        )
    )
    if "wake" in changed:
        refresh_team_wake(conn, target.project_id)
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    emit(
        conn,
        row.project_id,
        "member_updated",
        ["all"],
        {**member_views.member_view(conn, row), "changed": ["team"]},
        actor=_human_actor(conn, caller, row.project_id),
        subject=("member", row.agent_id),
    )


def set_dormant(
    conn: Connection,
    target: Any,
    credential: Any,
    value: bool,
    by: str,
    actor: Actor | None,
    *,
    own: bool,
) -> bool:
    """Put one instance to rest or wake it (§6.17); False when it already is as asked. The lead
    cannot rest (`dormant: lead`). `member_updated` with `changed: ["dormant"]` and the
    instance; when anyone but the instance itself made the change the event also carries
    the instance's own token, which wakes it, resting or waking alike."""
    from maity_hub import availability, member_views

    if (credential.dormant_since is not None) == value:
        return False
    if value and target.lead_instance == credential.instance:
        raise invalid({"dormant": "lead"}, "a team's lead is moved before it rests")
    lock_project(conn, target.project_id)
    conn.execute(
        update(t.instance_attachment)
        .where(attachment_of(credential.id, target.id))
        .values(
            dormant_since=clock.now() if value else None,
            dormant_by=by if value else None,
        )
    )
    availability.reconcile_ids(conn, [target.id], actor)
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    audience = ["all"] if own else ["all", token(row.agent_id, credential.instance)]
    emit(
        conn,
        row.project_id,
        "member_updated",
        audience,
        {
            **member_views.member_view(conn, row),
            "changed": ["dormant"],
            "instance": credential.instance,
        },
        actor=actor,
        subject=("member", row.agent_id),
    )
    return True


def patch_dormant(
    conn: Connection,
    caller: Caller,
    slug: str,
    member_id: str,
    value: bool | None,
    instance: str | None,
) -> tuple[Any, Membership | None, str | None]:
    """`PATCH …/members/{id}` with `{"dormant", "instance"}` (§6.17) by a human: the agent's
    owner, member of the project or not, or a human with `members:admin`. Returns the
    membership row with the caller's own membership (`None` for an owner outside the
    project) and, when the change waits for the agent owner's consent (a `members:admin`
    human of another owner, §6.2), the id of that request."""
    from maity_hub import foreign_agent

    if caller.kind != "human":
        raise humans_only()
    if value is None:
        raise invalid({"dormant": "required"})
    if instance is None:
        raise invalid({"instance": "required"})
    project, target, reader, owns = owner_or_member(conn, caller, slug, member_id)
    if not owns:
        assert reader is not None  # a member: `owner_or_member` refused anyone else
        reader.require("members:admin")
    if target.agent_id is None:
        raise invalid({"dormant": "agents_only"}, "dormant is for agent instances")
    held = require_active(conn, target, instance, "instance")
    actor = _human_actor(conn, caller, target.project_id)
    if reader is not None and not owns:
        # Another owner's agent: the change waits for that owner (§6.2). What the change
        # itself refuses is refused now, not at the owner's `go`; one that changes nothing
        # asks nobody.
        if value and target.lead_instance == held.instance:
            raise invalid({"dormant": "lead"}, "a team's lead is moved before it rests")
        # A further PATCH ends the open request first, whatever it then asks (§6.2): the
        # counter-PATCH of an admin who changed their mind must not leave it to be answered.
        foreign_agent.withdraw_open(conn, target.id, actor, "superseded")
        if (held.dormant_since is not None) == value:
            return target, reader, None
        asked = foreign_agent.file(
            conn,
            project,
            reader,
            caller,
            target,
            {"dormant": value},
            (False, None),
            instance,
        )
        return target, reader, asked
    set_dormant(conn, target, held, value, caller.principal_id, actor, own=False)
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    return row, reader, None


def _human_actor(conn: Connection, caller: Caller, project_id: str) -> Actor:
    """The human as the actor: through their membership, or none for an owner who is
    not a member of the project."""
    own = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == caller.human_id,
            t.membership.c.active.is_(True),
        )
    ).scalar()
    return (
        Actor(membership_id=own, via=caller.via) if own is not None else Actor(None, via=caller.via)
    )
