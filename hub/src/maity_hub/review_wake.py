"""The reviewer a report or a merge wakes in place of the reviewing role (docs/api.md §8.2,
§6.6, §6.1 `review_lead`; tsk-640bgvqgd5qy).

Decided once, at write, under the project's lock, and stored on the event (`wake_target`,
never served): `events.wakes` reads it and asks no database. The target is the card's named
reviewer, its assignee when that membership's role counts as reviewer, else the review lead
(`seats.review_lead_row`, the read of `seats.review_lead_of`). There is none, and the event
wakes by the existing rules, whenever the target cannot be relied on (the owner's balance
note: an empty wake is better than a missed one):

- no named reviewer and no review lead;
- the named reviewer is a human, a guest, an outside agent or isolated (a seat holder that is
  any of these `review_lead_of` reads as unset already);
- the target wrote the event itself;
- its stored or its computed availability is not `available`, a stored state not set yet
  included (§6.12);
- no instance of it is online: attached, not dormant, not paused, and with an open long-poll
  or a call within the last 120 seconds (§5.3);
- one of its live sessions has an open not-listening episode in this project (§5.3);
- its team's wake rule chooses none of its usable instances for the event (`lead` or
  `next_free` with no wait open, or one that waits while paused or with a runner revocation
  due): `events._append` then stores no target (`Target.instances`), and `events.wakes`
  decides the same at read for a rule that chose none, on the row's own `wakes` (§6.18).

Only the reviewing role is narrowed: a `task_merged` names a target only while the done
authority is `reviewer` or `reviewer_and_tester` and the hub did not close the card itself;
testers, the holder and the admins are woken as before."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, NamedTuple

from sqlalchemy import Connection, select

from maity_hub import availability, clock, instances, listening, runner_revoke, seats
from maity_hub import tables as t
from maity_hub.cards import DONE_AUTHORITY
from maity_hub.scopes import counts_as

# The done authorities a merge narrows: those that include the reviewing role (§6.6).
NARROWED_AUTHORITIES = tuple(a for a, roles in DONE_AUTHORITY.items() if "reviewer" in roles)


class Target(NamedTuple):
    """The reviewer to wake, and its usable instances: attached, not dormant, not paused, no
    runner revocation due. `events._append` keeps the target only while its team's wake rule
    chooses one of these, or narrows nothing (a rule may choose a paused instance that waits,
    which nothing would wake)."""

    agent_id: str
    instances: frozenset[str]


def emit_args(found: Target | None) -> dict[str, Any]:
    """`events.emit`'s `wake_target` and `wake_instances` for a decision of this module."""
    if found is None:
        return {"wake_target": None, "wake_instances": frozenset()}
    return {"wake_target": found.agent_id, "wake_instances": found.instances}


def target(
    conn: Connection, project: Any, card: Any, actor_membership: int | None
) -> Target | None:
    """The reviewer the event wakes in place of the reviewing role, or None: no target, or
    one that cannot be relied on, and the event wakes by the existing rules."""
    row = _named_reviewer(conn, card)
    if row is False:
        return None  # a named reviewer that is no target: the existing rules
    if row is None:
        row = seats.review_lead_row(conn, project)
        if row is None:
            return None  # unset, or a holder `review_lead_of` reads as unset
    if row.id == actor_membership:
        return None  # its own event never wakes it (§8.2)
    usable = _reachable(conn, project, row)
    if not usable:
        return None
    from maity_hub import own_approvals  # own_approvals reaches events through cards

    if own_approvals.outside_agent(conn, SimpleNamespace(id=project.id), str(row.agent_id)):
        return None  # no done authority through a role (§2.3), and no reviewer to rely on
    return Target(str(row.agent_id), usable)


def merge_target(
    conn: Connection, project: Any, card: Any, authority: str, closed: bool
) -> Target | None:
    """`target` for a `task_merged`: only under a reviewing done authority, and never for a
    card the hub closed itself, which wakes nobody (§6.6)."""
    if closed or authority not in NARROWED_AUTHORITIES:
        return None
    return target(conn, project, card, None)


def _named_reviewer(conn: Connection, card: Any) -> Any:
    """The card's assignee when its role counts as reviewer: its membership row when it may be
    a target, False when it may not (a human, a guest, an outside agent, an isolated one), None
    when the card names no reviewer."""
    if card.assigned_to is None:
        return None
    row = conn.execute(select(t.membership).where(t.membership.c.id == card.assigned_to)).first()
    if row is None or row.active is not True or counts_as(row.role_base) != "reviewer":
        return None
    if not seats.may_lead_review(row) or row.isolated_since is not None:
        return False
    return row


def _reachable(conn: Connection, project: Any, row: Any) -> frozenset[str]:
    """The target's usable instances while it is `available`, stored and computed, has an
    online instance, and has no open not-listening episode in this project (§5.3, §6.12);
    empty when any of that fails."""
    if row.availability_state != "available":
        return frozenset()
    credentials = [
        c
        for c in conn.execute(
            instances.credential_rows().where(
                t.instance_attachment.c.membership_id == row.id, instances.attached_now()
            )
        )
        # A revocation after a runner's stop that fell due: gone at its next call, so it
        # counts as no instance, as for the not-listening check (§5.3, `runner_revoke.due`).
        if not runner_revoke.due(c)
    ]
    if not credentials:
        return frozenset()
    sessions, episodes = instances.live_sessions_and_episodes(
        conn, [c.id for c in credentials], [row.id]
    )
    if any((s.id, row.id) in episodes for s in sessions.values()):
        return frozenset()
    heard = listening.which((s.id for s in sessions.values()), conn)
    usable = [c for c in credentials if c.dormant_since is None and c.paused_since is None]
    online = any(
        instances.presence(
            c.last_used_at, c.id in sessions, c.id in sessions and sessions[c.id].id in heard
        )
        == "online"
        for c in usable
    )
    dormant = all(c.dormant_since is not None for c in credentials)
    found = availability.computed(
        row, "online" if online else "offline", None, project, clock.now(), dormant=dormant
    )
    if not online or found["state"] != "available":
        return frozenset()
    return frozenset(str(c.instance) for c in usable)
