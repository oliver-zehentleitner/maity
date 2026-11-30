"""Availability per member, the limit, the policy and the outage (docs/api.md §6.12).

Availability is computed, never set: from the membership's pause, the stored limit
(an agent's on its membership, a human's on the account), the owner's `absence` and
presence. The hub keeps the state it last announced on the membership
(`availability_state`, `availability_since`) and when the current outage began
(`outage_since`), so that `reconcile` announces each end of an outage once, whether a
request or the worker's sweep notices it first.

An outage is the state leaving `available`. A human's `offline` is shown and triggers
nothing (§6.12): for a human only a limit, or the owner's absence, is an outage.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, case, literal, or_, select, update

from maity_hub import cards, clock, maintenance, worker_runs
from maity_hub import tables as t
from maity_hub.events import Actor, emit, lock_project, lock_projects, transaction

log = logging.getLogger(__name__)

ON_UNAVAILABLE = ("wait", "substitute")
DEFAULT_POLICY: dict[str, Any] = {"on_unavailable": "wait", "substitutes": [], "grace_minutes": 15}
MAX_SUBSTITUTES = 8
GRACE_MAX = 1440
LIMIT_AHEAD = timedelta(days=7)  # `until` at most this far ahead (§6.12)
LEASE_HOLD = timedelta(hours=24)  # a limit keeps the member's cards at most this long
REASON_MAX = 200
INTERVAL = 60.0  # seconds between the worker's sweeps


def policy_errors(
    conn: Connection, project_id: str, target: Any, policy: dict[str, Any]
) -> dict[str, str]:
    """What is wrong with a policy for `target` as the project is now, keyed
    `availability_policy.<field>`: on a PATCH, and again when an admin agent's proposal
    gets its go, since a substitute may have left in the meantime."""
    from maity_hub import project_roles
    from maity_hub.access import member_row
    from maity_hub.errors import ApiError
    from maity_hub.scopes import token_known

    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    custom = project_roles.names(project)
    errors: dict[str, str] = {}
    if policy["on_unavailable"] not in ON_UNAVAILABLE:
        errors["availability_policy.on_unavailable"] = "unknown"
    if not 0 <= policy["grace_minutes"] <= GRACE_MAX:
        errors["availability_policy.grace_minutes"] = "out_of_range"
    for entry in policy["substitutes"]:
        if entry.startswith(("role:", "trust:")):
            if not token_known(entry, custom):
                errors["availability_policy.substitutes"] = "unknown_role"
            elif entry == "role:expert":  # an expert takes no cards (§2.3 "The expert")
                errors["availability_policy.substitutes"] = "expert"
            elif entry == "role:steward":  # no cover's substitute (§2.3 "The steward")
                errors["availability_policy.substitutes"] = "steward"
            continue
        if entry == (target.agent_id or target.human_id):
            errors["availability_policy.substitutes"] = "self"
            continue
        try:
            found = member_row(conn, project_id, entry)
        except ApiError:
            errors["availability_policy.substitutes"] = "not_a_member"
            continue
        if found.role == "expert":
            errors["availability_policy.substitutes"] = "expert"
    if policy["on_unavailable"] == "substitute" and not policy["substitutes"]:
        errors.setdefault("availability_policy.substitutes", "required")
    return errors


def policy_of(row: Any) -> dict[str, Any]:
    """The membership's `availability_policy`; a row that never set one has the default."""
    stored = row.availability_policy or {}
    return {**DEFAULT_POLICY, **stored, "substitutes": list(stored.get("substitutes", []))}


def _live(until: datetime | None, now: datetime) -> bool:
    return until is not None and until > now


def computed(
    row: Any,
    presence: str,
    human: Any | None,
    project: Any,
    now: datetime,
    *,
    dormant: bool = False,
) -> dict[str, Any]:
    """The state of §6.12's table and what goes with it, before any reader's shaping:
    `{state, until?, source?, harness?, reason?, show_reason_in?}`."""
    if row.agent_id is not None and row.paused_since is not None:
        return {"state": "paused"}
    if row.agent_id is not None and _live(row.limit_until, now):
        return {
            "state": "limited",
            "until": row.limit_until,
            "source": row.limit_source,
            "harness": row.limit_harness,
            "reason": row.limit_reason,
        }
    if row.agent_id is not None and dormant:
        # Every active instance is dormant: only an instance address reaches the team (§6.17).
        return {"state": "limited", "until": None, "source": "dormant"}
    if row.agent_id is None and human is not None and _live(human.limit_until, now):
        return {
            "state": "limited",
            "until": human.limit_until,
            "source": "self",
            "reason": human.limit_reason,
            "show_reason_in": list(human.limit_show_reason_in or []),
        }
    if row.agent_id is None and row.trust == "owner" and _live(project.absence_until, now):
        return {"state": "limited", "until": project.absence_until, "source": "absence"}
    if presence == "offline":
        return {"state": "offline"}
    return {"state": "available"}


def dormants_of(conn: Connection, rows: Sequence[Any]) -> set[int]:
    """The agent memberships among `rows` whose every active instance is dormant (§6.17)."""
    from maity_hub import instances  # instances reads the tables availability also reads

    return instances.dormant_members(conn, [r.id for r in rows if r.agent_id is not None])


def in_outage(row: Any, state: str) -> bool:
    if row.agent_id is None:
        return state == "limited"
    return state != "available"


def _since(row: Any, found: dict[str, Any], unknown: datetime) -> datetime:
    """When the state was entered: the announced moment once `reconcile` has stored it,
    until then the best the row says, else `unknown`: the moment of the change for
    `reconcile`, which records it; the member's joining for a read, so that two reads
    of a state never stored answer the same `since`."""
    if row.availability_state == found["state"] and row.availability_since is not None:
        since: datetime = row.availability_since
        return since
    if found["state"] == "paused" and row.paused_since is not None:
        paused: datetime = row.paused_since
        return paused
    if found["state"] == "limited" and found.get("source") != "absence":
        limit_since: datetime | None = row.limit_since if row.agent_id else None
        if limit_since is not None:
            return limit_since
    return unknown


def view(
    row: Any,
    presence: str,
    human: Any | None,
    project: Any,
    *,
    own: bool = False,
    project_name: str | None = None,
    dormant: bool = False,
) -> dict[str, Any]:
    """`availability` of a member view. A human's `reason` only in a project its limit
    names in `show_reason_in` by its full name `project_name` (§6.25), or to the human
    itself (`own`, `GET /me`)."""
    now = clock.now()
    found = computed(row, presence, human, project, now, dormant=dormant)
    shown: dict[str, Any] = {
        "state": found["state"],
        "since": clock.rfc3339(_since(row, found, min(row.joined_at, now))),
    }
    if found["state"] != "limited":
        return shown
    if found.get("until") is not None:  # a dormant member has none (§6.17)
        shown["until"] = clock.rfc3339(found["until"])
    shown["source"] = found["source"]
    if row.agent_id is not None:
        shown["harness"] = found.get("harness")
        shown["reason"] = found.get("reason")
    elif found.get("reason") is not None and (
        own or (project_name is not None and project_name in found["show_reason_in"])
    ):
        shown["reason"] = found["reason"]
    return shown


# --- who is told --------------------------------------------------------------------------


def coordinator_of(conn: Connection, project: Any) -> str:
    """The coordinator seat as routing reads it: the policy's, but an isolated agent is
    routed past as if the seat held its default, `trust:admin` (§6.2, "Isolation")."""
    seat: str = project.coordinator
    if seat != "trust:admin" and seat in isolation_principals(conn, project.id):
        return "trust:admin"
    return seat


def isolation_principals(conn: Connection, project_id: str) -> set[str]:
    """The agent ids isolated in the project."""
    return set(
        conn.execute(
            select(t.membership.c.agent_id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.active.is_(True),
                t.membership.c.isolated_since.isnot(None),
            )
        ).scalars()
    )


def coordinator_ids(conn: Connection, project: Any) -> set[int]:
    """The membership rows that coordinate (§6.1): the named agent, or under the default
    `trust:admin` the project's agent admins (an isolated one coordinates nothing)."""
    seat = coordinator_of(conn, project)
    if seat == "trust:admin":
        query = select(t.membership.c.id).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.isnot(None),
            t.membership.c.trust == "admin",
            t.membership.c.role != "proxy",
            t.membership.c.isolated_since.is_(None),
        )
    else:
        query = select(t.membership.c.id).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id == seat,
        )
    return set(conn.execute(query).scalars())


def coordinator_token(conn: Connection, project: Any) -> str:
    seat = coordinator_of(conn, project)
    return "trust:admin" if seat == "trust:admin" else f"member:{seat}"


def _owner_member(conn: Connection, row: Any) -> str | None:
    """For an agent, its human's member id when the human is a member of the project."""
    if row.agent_id is None:
        return None
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == row.agent_id)
    ).scalar_one()
    member = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == owner,
            t.membership.c.active.is_(True),
        )
    ).first()
    return str(owner) if member is not None else None


def changed_audience(conn: Connection, row: Any, project: Any) -> list[str]:
    """`member_availability_changed` (§8.2): the member's boss unless of another owner (§6.2),
    its human, the admins, the coordinator; the owners too when the member is the coordinator."""
    from maity_hub import cross_owner  # cross_owner reads views, which reads this module

    audience: list[str] = []
    boss = cross_owner.notice_boss(conn, row)
    if boss is not None:
        audience.append(f"member:{boss}")
    owner = _owner_member(conn, row)
    if owner is not None:
        audience.append(f"member:{owner}")
    audience.append("trust:admin")
    audience.append(coordinator_token(conn, project))
    if row.id in coordinator_ids(conn, project):
        audience.append("trust:owner")
    return list(dict.fromkeys(audience))


# --- the coordinator gate ------------------------------------------------------------------


def _out_beyond_grace(row: Any, found: dict[str, Any], now: datetime) -> bool:
    """Not `available` (a human only when limited), for longer than the member's grace."""
    if not in_outage(row, found["state"]):
        return False
    start: datetime = row.outage_since or now
    return now - start >= timedelta(minutes=policy_of(row)["grace_minutes"])


def _any_available(
    conn: Connection, project: Any, membership_ids: list[int], now: datetime
) -> bool:
    """Whether one of these covering substitutes is `available`. A substitute whose
    membership has ended (removed or left, §6.2) is not, at once, as `cover.routed` skips
    it for a new card (§6.12)."""
    rows = conn.execute(
        select(t.membership).where(
            t.membership.c.id.in_(membership_ids), t.membership.c.removed_at.is_(None)
        )
    ).all()
    presences = presences_of(conn, rows)
    humans = humans_of(conn, rows)
    dormant = dormants_of(conn, rows)
    return any(
        computed(r, presences[r.id], humans.get(r.human_id), project, now, dormant=r.id in dormant)[
            "state"
        ]
        == "available"
        for r in rows
    )


def refuse_coordinator_out(conn: Connection, mine: Any, what: str) -> None:
    """No new moves by agents while the coordinator and its substitute are out (§6.12):
    an assignment, a claim on another's behalf, a new takeover (§6.19). Humans are never
    gated, and work in progress goes on. `what` names the move in the message."""
    from maity_hub.errors import ApiError

    if mine.kind != "agent":
        return
    gate = coordinator_gate(conn, mine.project)
    if gate is not None:
        raise ApiError(
            409,
            "coordinator_unavailable",
            f"the coordinator is out; agents make no {what} until it is back",
            gate,
        )


def substitute_stands_in(conn: Connection, project: Any) -> bool:
    """Whether `policy.coordinator_substitute` stands in for the coordinator now (§6.12): one
    is set, and the coordinator — under `trust:admin` every agent admin — is out beyond its
    grace, as `coordinator_gate` reads it. The confirmers of an outsider's claim count the
    substitute only then (§6.5, "Who confirms")."""
    if project.coordinator_substitute is None:
        return False
    ids = coordinator_ids(conn, project)
    if not ids:
        return False
    now = clock.now()
    rows = conn.execute(select(t.membership).where(t.membership.c.id.in_(ids))).all()
    presences = presences_of(conn, rows)
    dormant = dormants_of(conn, rows)
    return all(
        _out_beyond_grace(
            r, computed(r, presences[r.id], None, project, now, dormant=r.id in dormant), now
        )
        for r in rows
    )


def coordinator_gate(conn: Connection, project: Any) -> dict[str, Any] | None:
    """`{coordinator, until}` while new assignments by agents are held (§6.12): the
    coordinator — under `trust:admin` every agent admin — is out beyond its grace, and
    its `coordinator_substitute` is unset or not `available` either. None otherwise,
    and always for a project with no coordinator."""
    ids = coordinator_ids(conn, project)
    if not ids:
        return None
    now = clock.now()
    rows = conn.execute(select(t.membership).where(t.membership.c.id.in_(ids))).all()
    presences = presences_of(conn, rows)
    dormant = dormants_of(conn, rows)
    found = {
        r.id: computed(r, presences[r.id], None, project, now, dormant=r.id in dormant)
        for r in rows
    }
    if not all(_out_beyond_grace(r, found[r.id], now) for r in rows):
        return None
    # A coordinator under cover: its substitute is the coordinator for the gate too.
    stand_ins = [r.cover_by for r in rows if r.cover_state == "covered" and r.cover_by]
    if stand_ins and _any_available(conn, project, stand_ins, now):
        return None
    if project.coordinator_substitute is not None:
        stand_in = conn.execute(
            select(t.membership).where(
                t.membership.c.project_id == project.id,
                t.membership.c.agent_id == project.coordinator_substitute,
                t.membership.c.active.is_(True),
                t.membership.c.isolated_since.is_(None),  # routed past (§6.2)
            )
        ).first()
        if stand_in is not None:
            shown = computed(
                stand_in,
                presences_of(conn, [stand_in])[stand_in.id],
                None,
                project,
                now,
                dormant=stand_in.id in dormants_of(conn, [stand_in]),
            )
            if shown["state"] == "available":
                return None
    # The gate lifts when the first of them returns; unknown when one has no `until`.
    untils = [f.get("until") for f in found.values()]
    known = None if None in untils else min(u for u in untils if u is not None)
    return {
        "coordinator": coordinator_of(conn, project),
        "until": clock.rfc3339_or_none(known),
    }


# --- announcing ---------------------------------------------------------------------------


def presences_of(conn: Connection, rows: Sequence[Any]) -> dict[int, str]:
    from maity_hub.views import member_views  # views reads this module for its fields

    return {row.id: v["presence"] for row, v in zip(rows, member_views(conn, rows), strict=True)}


def humans_of(conn: Connection, rows: Sequence[Any]) -> dict[str, Any]:
    ids = {r.human_id for r in rows if r.human_id is not None}
    if not ids:
        return {}
    return {h.id: h for h in conn.execute(select(t.human).where(t.human.c.id.in_(ids)))}


# The event's `cover` for a membership's stored cover state (§8.2).
COVER_SHOWN = {"wait": "wait", "covered": "substitute", "none_available": "none_available"}


def policy_due(row: Any, found: dict[str, Any], now: datetime) -> bool:
    """Whether the outage has lasted the grace, so that the policy acts; never for a
    limit whose `until` falls within the grace (§6.12)."""
    if row.outage_since is None:
        return False
    grace = timedelta(minutes=policy_of(row)["grace_minutes"])
    if now - row.outage_since < grace:
        return False
    until = found.get("until") if found["state"] == "limited" else None
    return not (until is not None and until <= row.outage_since + grace)


def act_due(conn: Connection, project_id: str, actor: Actor | None = None) -> None:
    """Every outage of the project whose grace has passed gets its policy, and a cover
    that found nobody tries again (§6.12): from the sweep, and when a member returns."""
    rows = conn.execute(
        select(t.membership)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.active.is_(True),
            t.membership.c.outage_since.isnot(None),
            or_(
                t.membership.c.cover_state.is_(None),
                t.membership.c.cover_state == "none_available",
            ),
        )
        .order_by(t.membership.c.id)
    ).all()
    if not rows:
        return
    now = clock.now()
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    presences = presences_of(conn, rows)
    humans = humans_of(conn, rows)
    dormant = dormants_of(conn, rows)
    for row in rows:
        found = computed(
            row,
            presences[row.id],
            humans.get(row.human_id),
            project,
            now,
            dormant=row.id in dormant,
        )
        if not in_outage(row, found["state"]) or not policy_due(row, found, now):
            continue
        if row.cover_state == "none_available" and policy_of(row)["on_unavailable"] != "substitute":
            continue
        act(conn, row, actor)


def outcome(conn: Connection, row: Any) -> str:
    """What `act` will answer for this row now: `wait`, `substitute` or `none_available`."""
    from maity_hub import cover

    if policy_of(row)["on_unavailable"] == "wait":
        return "wait"
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    found = cover.available(conn, project, cover.cover_order(conn, project, row), clock.now())
    return "substitute" if found else "none_available"


def act(conn: Connection, row: Any, actor: Actor | None) -> str:
    """The policy acts on an outage past its grace: `wait`, `substitute` or
    `none_available`."""
    from maity_hub import cover

    if policy_of(row)["on_unavailable"] == "wait":
        return cover.wait(conn, row)
    return cover.start(conn, row, actor)


def reconcile(
    conn: Connection, rows: Sequence[Any], actor: Actor | None = None
) -> list[dict[str, Any]]:
    """Store each row's state as it is now and announce an outage's start and end.
    Returns the events' payloads, for tests and callers that report them.

    The rows are read again under their projects' locks, so that a request and the
    sweep noticing the same change announce it once."""
    lock_projects(conn, (r.project_id for r in rows))
    ids = [r.id for r in rows]
    if not ids:
        return []
    rows = conn.execute(
        select(t.membership)
        .where(t.membership.c.id.in_(ids), t.membership.c.active.is_(True))
        .order_by(t.membership.c.id)
    ).all()
    if not rows:
        return []
    now = clock.now()
    presences = presences_of(conn, rows)
    humans = humans_of(conn, rows)
    dormant = dormants_of(conn, rows)
    projects: dict[str, Any] = {}
    announced = []
    returned: set[str] = set()
    for row in rows:
        project = projects.get(row.project_id)
        if project is None:
            project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
            projects[row.project_id] = project
        found = computed(
            row,
            presences[row.id],
            humans.get(row.human_id),
            project,
            now,
            dormant=row.id in dormant,
        )
        state = found["state"]
        if row.availability_state is None and row.agent_id is not None:
            # An agent's first look after the migration or the join is a baseline, not
            # news. A human starts available: only a limit or an absence takes them out.
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == row.id)
                .values(
                    availability_state=state,
                    availability_since=_since(row, found, now),
                    outage_since=now if in_outage(row, state) else None,
                )
            )
            continue
        previous = row.availability_state or "available"
        if state == previous:
            continue
        since = _since(row, found, now)
        values: dict[str, Any] = {"availability_state": state, "availability_since": since}
        was_out = row.outage_since is not None
        is_out = in_outage(row, state)
        payload = None
        shown_cover: str | None = None
        if is_out and not was_out:
            values["outage_since"] = now
        elif was_out and not is_out:
            values["outage_since"] = None
            shown_cover = COVER_SHOWN.get(row.cover_state or "")
        conn.execute(update(t.membership).where(t.membership.c.id == row.id).values(**values))
        acts_now = None
        if is_out and not was_out:
            fresh = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
            if policy_due(fresh, found, now):  # a grace of 0: the policy acts at once
                acts_now = fresh
                shown_cover = outcome(conn, fresh)
            payload = _payload(row, found, since, shown_cover)
        elif was_out and not is_out:
            payload = _payload(row, found, since, shown_cover)
        if payload is not None:
            emit(
                conn,
                row.project_id,
                "member_availability_changed",
                changed_audience(conn, row, project),
                payload,
                actor=actor,
                subject=("member", payload["member_id"]),
            )
            announced.append(payload)
        if acts_now is not None:
            act(conn, acts_now, actor)  # after the outage is announced, as on return
        if was_out and not is_out and row.cover_state is not None:
            from maity_hub import cover

            cover.end(conn, row, actor)  # after the return is announced (§6.12)
        if was_out and not is_out:
            returned.add(row.project_id)
    for project_id in sorted(returned):
        act_due(conn, project_id, actor)  # a cover that found nobody may find this one
    return announced


def _payload(row: Any, found: dict[str, Any], since: datetime, cover: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "member_id": row.agent_id or row.human_id,
        "state": found["state"],
        "since": clock.rfc3339(since),
    }
    if found["state"] == "limited":
        if found.get("until") is not None:
            payload["until"] = clock.rfc3339(found["until"])
        payload["source"] = found["source"]
    payload["cover"] = cover
    return payload


def reconcile_ids(conn: Connection, membership_ids: Sequence[int], actor: Actor | None) -> None:
    rows = conn.execute(select(t.membership).where(t.membership.c.id.in_(membership_ids))).all()
    reconcile(conn, rows, actor)


def human_memberships(conn: Connection, human_id: str) -> list[int]:
    return list(
        conn.execute(
            select(t.membership.c.id)
            .where(t.membership.c.human_id == human_id, t.membership.c.active.is_(True))
            .order_by(t.membership.c.id)
        ).scalars()
    )


# --- the limit ----------------------------------------------------------------------------


def hold_leases(conn: Connection, membership_ids: Sequence[int], until: datetime) -> None:
    """Extend the leases a member holds when a limit is stored (§6.12): to `until` plus
    the grace, never past 24 hours after the outage began. A lease already longer stays."""
    rows = conn.execute(select(t.membership).where(t.membership.c.id.in_(membership_ids))).all()
    for row in rows:
        start = row.outage_since or clock.now()
        target = min(until + timedelta(minutes=policy_of(row)["grace_minutes"]), start + LEASE_HOLD)
        conn.execute(
            update(t.card)
            .where(
                cards.open_claims(row.id),
                or_(t.card.c.lease_until.is_(None), t.card.c.lease_until < target),
            )
            .values(lease_until=target)
        )


def hold_cap(conn: Connection, membership_id: int, now: datetime) -> datetime | None:
    """While a limit (or the owner's absence) holds the member's leases, the latest a
    lease may reach: 24 hours after the outage began. None when nothing holds them."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).first()
    if row is None:
        return None
    human = None
    if row.human_id is not None:
        human = conn.execute(select(t.human).where(t.human.c.id == row.human_id)).one()
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    # A limit that exists holds, whether or not a pause shows first; a pause alone
    # holds nothing. Presence decides nothing here.
    held = _live(row.limit_until, now) if row.agent_id is not None else False
    if row.agent_id is None and human is not None:
        held = _live(human.limit_until, now) or (
            row.trust == "owner" and _live(project.absence_until, now)
        )
    if not held:
        return None
    start: datetime = row.outage_since or now
    return start + LEASE_HOLD


def renewed_lease(conn: Connection, membership_id: int, now: datetime, lease_seconds: int) -> Any:
    """The `lease_until` an ordinary call renews a member's leases to (§6.5): `now` plus
    the lease, and while a limit holds them never shorter than the hold and never past
    its 24-hour cap (§6.12). A value or an SQL expression on the card row."""
    target = now + timedelta(seconds=lease_seconds)
    cap = hold_cap(conn, membership_id, now)
    if cap is None:
        return target
    target = min(target, cap)
    # Typed as the column: an untyped bind goes to PostgreSQL as timestamptz and would be
    # stored in the session's time zone (hub/context/persistence.md).
    held = literal(target, t.card.c.lease_until.type)
    return case((t.card.c.lease_until > held, t.card.c.lease_until), else_=held)


def set_agent_limit(
    conn: Connection,
    row: Any,
    until: datetime | None,
    *,
    source: str,
    harness: str | None,
    reason: str | None,
    placement_id: str | None,
    actor: Actor | None,
    continues: bool = False,
) -> None:
    """Store, replace or (`until` None) clear an agent membership's limit, announce what it
    changes and, when stored, hold its leases. `continues`: the limit takes over without a
    gap from one that just ended (§6.12), so it is no start and stalls no holder again."""
    now = clock.now()
    lock_project(conn, row.project_id)  # the lock the expiry reads under
    running = conn.execute(
        select(t.membership.c.limit_until).where(t.membership.c.id == row.id)
    ).scalar()
    starts = until is not None and until > now and not _live(running, now) and not continues
    values: dict[str, Any] = (
        {
            "limit_until": until,
            "limit_since": now,
            "limit_source": source,
            "limit_harness": harness,
            "limit_reason": reason,
            "limit_placement_id": placement_id,
        }
        if until is not None
        else NO_LIMIT
    )
    conn.execute(update(t.membership).where(t.membership.c.id == row.id).values(**values))
    reconcile_ids(conn, [row.id], actor)
    if until is not None:
        hold_leases(conn, [row.id], until)
    if starts:  # only the start counts, not a moved `until` (§6.5)
        from maity_hub import holder_stalled

        holder_stalled.limit_started(conn, row.id)


NO_LIMIT: dict[str, Any] = {
    "limit_until": None,
    "limit_since": None,
    "limit_source": None,
    "limit_harness": None,
    "limit_reason": None,
    "limit_placement_id": None,
}


def set_human_limit(
    conn: Connection,
    human_id: str,
    until: datetime | None,
    *,
    reason: str | None,
    show_reason_in: list[str],
    actor_of: Any,
) -> None:
    """A human's limit applies to every membership of the account (§6.12). `actor_of`
    gives the event actor per membership row id."""
    now = clock.now()
    conn.execute(
        update(t.human)
        .where(t.human.c.id == human_id)
        .values(
            limit_until=until,
            limit_since=now if until is not None else None,
            limit_reason=reason if until is not None else None,
            limit_show_reason_in=show_reason_in if until is not None else None,
        )
    )
    ids = human_memberships(conn, human_id)
    for membership_id in ids:
        reconcile_ids(conn, [membership_id], actor_of(membership_id))
    if until is not None:
        hold_leases(conn, ids, until)


def absence_changed(conn: Connection, project: Any, until: datetime | None, actor: Actor) -> None:
    """The owner's absence makes the owner `limited` (§6.1, §6.12); with an `until` it
    holds the owner's leases as a stored limit does."""
    owners = list(
        conn.execute(
            select(t.membership)
            .where(
                t.membership.c.project_id == project.id,
                t.membership.c.trust == "owner",
                t.membership.c.human_id.isnot(None),
                t.membership.c.active.is_(True),
            )
            .order_by(t.membership.c.id)
        ).all()
    )
    reconcile(conn, owners, actor)
    if until is not None:
        hold_leases(conn, [o.id for o in owners], until)


def runner_reported(
    conn: Connection, placement: Any, state: str, retry_at: datetime | None, actor: Actor
) -> None:
    """A placement's report (§15.7, §6.12): the runner's limit computed again, with this
    report standing for the placement's state (it may not be stored yet)."""
    limited = retry_at if state == "rate_limited" else None
    recompute_runner_limit(conn, placement.membership_id, actor, (placement.id, state, limited))


def recompute_runner_limit(
    conn: Connection,
    membership_id: int | None,
    actor: Actor | None,
    reporting: tuple[str, str, datetime | None] | None = None,
    continues: bool = False,
) -> None:
    """The runner's limit of an agent from every active placement of it with `desired:
    running` (§6.12), after a report, a close, a change of `desired` or the end of a limit
    the agent set itself (at its `until`, by a resume, or by `POST /me/limit` with
    `until: null`); creating or proposing a placement recomputes nothing, since a new one
    has not reported and is neutral. The agent is limited while at least one of them last
    reported `rate_limited` with a `retry_at` still ahead and none of them runs (last
    report `starting` or `running`, or `rate_limited` with its `retry_at` passed), until
    the earliest of those `retry_at`; the record names the placement that reported it, the
    one created first on a tie. A placement that has not reported, or last reported
    anything else (`pending`, `failed`, …), is neutral. Otherwise the runner's limit ends.
    One that runs keeps the agent available, as an awake instance beside a dormant one
    does. A recomputation creates, changes or clears only a limit with
    `source: runner`: while one the agent declared itself (`POST /me/limit`) is stored,
    it stores nothing, and that limit ends as a self-set limit does. `continues`: a
    limit was live until this moment, so a runner's limit stored now is no new start."""
    if membership_id is None:
        return
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).first()
    if row is None or row.active is not True:
        return
    if row.limit_source != "runner" and _live(row.limit_until, clock.now()):
        return  # the agent's own limit: never replaced or cleared by a runner's (§6.12)
    found = _all_limited(conn, row.id, reporting)
    if found is not None:
        until, by = found
        if (row.limit_until, row.limit_placement_id) != (until, by.id):
            set_agent_limit(
                conn,
                row,
                until,
                source="runner",
                harness=by.harness,
                reason="quota",
                placement_id=by.id,
                actor=actor,
                continues=continues,
            )
        return
    if row.limit_placement_id is not None:
        # One that should run runs, or none is limited any more: the runner's limit ends. A
        # limit the agent declared itself (`source: self`) names no placement and stays.
        set_agent_limit(
            conn,
            row,
            None,
            source="runner",
            harness=None,
            reason=None,
            placement_id=None,
            actor=actor,
        )


def _all_limited(
    conn: Connection,
    membership_id: int,
    reporting: tuple[str, str, datetime | None] | None,
) -> tuple[datetime, Any] | None:
    """When at least one active placement of the membership with `desired: running` is
    `rate_limited` with a `retry_at` still ahead and none of them runs, the earliest
    `retry_at` and the placement that named it, the one created first on a tie; otherwise
    None, also when none should run (§6.12, variant (a) of tsk-rfa7fwa2sz5g). `reporting`:
    a placement's id, the state of the report it just made and its `retry_at` (None when
    that report is not `rate_limited`). A placement runs when its last report is `starting`
    or `running`, or `rate_limited` with a `retry_at` that has passed (the runner starts it
    again then). Every other one is neutral and neither sets nor ends the limit: one that
    has not reported (just created, proposed, waiting for its approval), or that last
    reported `pending` (`capacity` among others), `failed`, `exited`, `hung`, …"""
    rows = conn.execute(
        select(t.placement)
        .where(
            t.placement.c.membership_id == membership_id,
            t.placement.c.active.is_(True),
            t.placement.c.desired == "running",
        )
        .order_by(t.placement.c.created_at, t.placement.c.id)
    ).all()
    now = clock.now()
    earliest: tuple[datetime, Any] | None = None
    for p in rows:
        state: str | None
        at: datetime | None
        if reporting is not None and p.id == reporting[0]:
            state, at = reporting[1], reporting[2]
        else:
            reported = p.reported or {}
            state = reported.get("state")
            stored = reported.get("retry_at")
            at = None
            if state == "rate_limited" and isinstance(stored, str):
                at = datetime.fromisoformat(stored)  # stored by `clock.rfc3339`
        if state in ("starting", "running"):
            return None  # it runs: the runner's limit ends
        if state != "rate_limited":
            continue  # neutral: not reported yet, pending, failed, …
        if at is None or at <= now:
            return None  # rate-limited, but runs again: its `retry_at` has passed
        if earliest is None or at < earliest[0]:  # strictly: a tie keeps the older one
            earliest = (at, p)
    return earliest


def placement_closed(conn: Connection, placement: Any, actor: Actor | None) -> None:
    """A closed placement no longer counts: the runner's limit is computed again from the
    agent's other placements (§15.7, Stopping; §6.12)."""
    recompute_runner_limit(conn, placement.membership_id, actor)


# --- the sweep ----------------------------------------------------------------------------


def _has_active_placement(conn: Connection, membership_id: int) -> bool:
    return (
        conn.execute(
            select(t.placement.c.id).where(
                t.placement.c.membership_id == membership_id, t.placement.c.active.is_(True)
            )
        ).first()
        is not None
    )


def due_limits(conn: Connection, project_id: str) -> list[Any]:
    """The agent memberships whose limit's `until` has passed."""
    return list(
        conn.execute(
            select(t.membership)
            .where(
                t.membership.c.project_id == project_id,
                t.membership.c.active.is_(True),
                t.membership.c.limit_until.isnot(None),
                t.membership.c.limit_until <= clock.now(),
            )
            .order_by(t.membership.c.id)
        ).all()
    )


def end_limit(conn: Connection, project: Any, row: Any) -> bool:
    """Clear one passed limit as it was read, and tell the coordinator and the agent's
    human (`member_limit_ended`) when no placement restarts the agent. A limit renewed,
    cleared or replaced since the read is not this one's: nothing happens, False."""
    cleared = conn.execute(
        update(t.membership)
        .where(t.membership.c.id == row.id, t.membership.c.limit_until == row.limit_until)
        .values(**NO_LIMIT)
    ).rowcount
    if cleared != 1:
        return False
    if not _has_active_placement(conn, row.id):
        audience = [coordinator_token(conn, project)]
        owner = _owner_member(conn, row)
        if owner is not None:
            audience.append(f"member:{owner}")
        emit(
            conn,
            project.id,
            "member_limit_ended",
            audience,
            {
                "member_id": row.agent_id,
                "until": clock.rfc3339(row.limit_until),
                "harness": row.limit_harness,
            },
            subject=("member", row.agent_id),
        )
    if row.limit_source != "runner":
        # The end of the agent's own limit recomputes the runner's (§6.12): a rate limit
        # every placement still reports takes over now, not at the next report, and
        # without a gap, so it is no new start.
        recompute_runner_limit(conn, row.id, None, continues=True)
    return True


def clear_agent_limit(conn: Connection, row: Any, actor: Actor | None) -> None:
    """`POST /me/limit` with `until: null` from an agent: the stored limit, its own or a
    runner's, is cleared, and the runner's is recomputed (§6.12), so a rate limit every
    placement still reports stays or takes over without a gap. Announced once, as it
    ends up."""
    now = clock.now()
    lock_project(conn, row.project_id)
    was_live = _live(
        conn.execute(
            select(t.membership.c.limit_until).where(t.membership.c.id == row.id)
        ).scalar(),
        now,
    )
    conn.execute(update(t.membership).where(t.membership.c.id == row.id).values(**NO_LIMIT))
    recompute_runner_limit(conn, row.id, actor, continues=was_live)
    reconcile_ids(conn, [row.id], actor)


def expire_limits(conn: Connection, project_id: str) -> None:
    """At `until` the hub clears the limit (§6.12). Read under the lock every limit
    write takes; the clearing compares `until` all the same, so that a second replica
    or a write that slipped in clears and announces nothing."""
    project = lock_project(conn, project_id)
    for row in due_limits(conn, project_id):
        end_limit(conn, project, row)


def expire_human_limits(conn: Connection) -> list[str]:
    """Clear the humans' limits whose `until` has passed; returns whose."""
    now = clock.now()
    due = conn.execute(
        select(t.human.c.id, t.human.c.limit_until).where(
            t.human.c.limit_until.isnot(None), t.human.c.limit_until <= now
        )
    ).all()
    cleared = []
    for human_id, until in due:
        # Compared with the `until` read: a limit declared again since stays.
        won = conn.execute(
            update(t.human)
            .where(t.human.c.id == human_id, t.human.c.limit_until == until)
            .values(
                limit_until=None, limit_since=None, limit_reason=None, limit_show_reason_in=None
            )
        ).rowcount
        if won == 1:
            cleared.append(human_id)
    return cleared


def sweep(engine: Engine) -> None:
    """Expire passed limits and announce what time alone changed: a limit or an absence
    ending, an agent's session going away. One transaction per project."""
    with transaction(engine) as conn:
        expire_human_limits(conn)
        # No work per project for an archived one (§6.1; the human limits above stay global);
        # unarchived, what passed is acted on then.
        project_ids = list(
            conn.execute(
                select(t.project.c.id)
                .where(t.project.c.state != "archived")
                .order_by(t.project.c.id)
            ).scalars()
        )
    for project_id in project_ids:
        try:
            with transaction(engine) as conn:
                expire_limits(conn, project_id)
                rows = conn.execute(
                    select(t.membership)
                    .where(
                        t.membership.c.project_id == project_id,
                        t.membership.c.active.is_(True),
                    )
                    .order_by(t.membership.c.id)
                ).all()
                reconcile(conn, rows)
                act_due(conn, project_id)
        except Exception:  # one project's failure must not stop the others
            log.exception("the availability sweep of %s failed", project_id)


class Worker:
    """Runs `sweep` in the background (§6.12: the hub acts at `until` on its own)."""

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        self.engine = engine
        self.interval = INTERVAL if interval is None else interval  # read now: tests set it
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="maity-availability", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                if maintenance.running_now(self.engine):
                    continue  # nobody can answer during a window; it decides after (§16.12)
                with worker_runs.claim(self.engine, "availability", self.interval) as held:
                    if held is not None:
                        sweep(self.engine)
            except Exception:
                log.exception("the availability sweep failed")


# --- a member leaves ----------------------------------------------------------------------


def drop_substitute(
    conn: Connection, project_id: str, removed_id: str, audience: list[str], actor: Actor | None
) -> None:
    """Take a removed member out of every `substitutes` list (§6.2), a `substitute`
    policy left with none becoming `wait`; the policy seats are `seats.reset`'s. Each
    change is told to everyone and, by name, to every human who decides."""
    from maity_hub.views import member_view

    audience = ["all", *audience]
    rows = conn.execute(
        select(t.membership)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.active.is_(True),
            t.membership.c.availability_policy.isnot(None),
        )
        .order_by(t.membership.c.id)
    ).all()
    for row in rows:
        current = policy_of(row)
        if removed_id not in current["substitutes"]:
            continue
        left = [s for s in current["substitutes"] if s != removed_id]
        changed = {**current, "substitutes": left}
        if not left:
            changed["on_unavailable"] = "wait"
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == row.id)
            .values(availability_policy=changed)
        )
        after = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
        view = member_view(conn, after)
        emit(
            conn,
            project_id,
            "member_updated",
            audience,
            {**view, "changed": ["availability_policy"]},
            actor=actor,
            subject=("member", view["id"]),
        )
