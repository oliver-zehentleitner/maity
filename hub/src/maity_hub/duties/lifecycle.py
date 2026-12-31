"""Membership lifecycle hooks for the agent calendar (docs/api.md §21.4): leaving, isolation
(and lift), and demotion to `guest` (and raising back)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import clock, cover
from maity_hub import tables as t
from maity_hub.duties import duties, occurrences, worker
from maity_hub.duties import schedule as sched
from maity_hub.policy import CLOSED_STATES
from maity_hub.principals import member_id


def _skip_member_duty_occurrences(
    conn: Connection, project_id: str, membership_id: int, reason: str
) -> None:
    """Every `pending` occurrence of `membership_id`'s member duties ends `skipped` (§21.4)."""
    o, d = t.duty_occurrence.c, t.duty.c
    rows = conn.execute(
        select(t.duty_occurrence)
        .select_from(t.duty_occurrence.join(t.duty, d.id == o.duty_id))
        .where(
            o.project_id == project_id,
            o.state == "pending",
            d.owner_member_id == membership_id,
        )
        .order_by(o.due_at, o.id)
    ).all()
    for occ in rows:
        occurrences.end_by_hub(conn, occ, duties.load(conn, occ.duty_id), "skipped", reason)


def _reoffer_held_role_occurrences(
    conn: Connection, project: Any, membership_id: int, now: datetime
) -> None:
    """Every `pending` role-duty occurrence held by `membership_id` goes back on offer
    (`holder: null`, `duty_offered`), leaving the departing/isolated/guest member out (§21.4)."""
    o, d = t.duty_occurrence.c, t.duty.c
    rows = conn.execute(
        select(t.duty_occurrence)
        .select_from(t.duty_occurrence.join(t.duty, d.id == o.duty_id))
        .where(
            o.project_id == project.id,
            o.state == "pending",
            o.holder_member_id == membership_id,
            d.owner_role.is_not(None),
        )
        .order_by(o.due_at, o.id)
    ).all()
    if not rows:
        return
    if project.state in CLOSED_STATES:
        for occ in rows:
            occurrences.end_by_hub(
                conn, occ, duties.load(conn, occ.duty_id), "skipped", "project_closed"
            )
        return
    for occ in rows:
        duty = duties.load(conn, occ.duty_id)
        if duty is None or duty.owner_role is None:
            continue
        conn.execute(
            update(t.duty_occurrence)
            .where(o.id == occ.id, o.state == "pending")
            .values(holder_member_id=None, holder_instance=None, cover=None)
        )
        fresh = conn.execute(select(t.duty_occurrence).where(o.id == occ.id)).one()
        if fresh.state != "pending":
            continue
        offered = worker.available_in_role(conn, project, duty.owner_role, now)
        offered_ids = occurrences.write_offered(conn, fresh, duty, offered, 0, now)
        fresh = conn.execute(select(t.duty_occurrence).where(o.id == occ.id)).one()
        if not offered_ids and fresh.escalated_at is None:
            occurrences.escalate(conn, fresh, duty, "nobody_available")


def _reassign_covered_member_occurrences(
    conn: Connection, project: Any, membership_id: int, reason: str, now: datetime
) -> None:
    """Every `pending` member-duty occurrence held by `membership_id` as a substitute for
    someone else leaves `membership_id`: while the owner can hold and is covered, route via
    `cover.duty_substitute`; otherwise return to the owner; if neither can hold, skip with
    `reason` (§21.4)."""
    o, d = t.duty_occurrence.c, t.duty.c
    rows = conn.execute(
        select(t.duty_occurrence)
        .select_from(t.duty_occurrence.join(t.duty, d.id == o.duty_id))
        .where(
            o.project_id == project.id,
            o.state == "pending",
            o.holder_member_id == membership_id,
            d.owner_member_id.is_not(None),
            d.owner_member_id != membership_id,
        )
        .order_by(o.due_at, o.id)
    ).all()
    if not rows:
        return
    if project.state in CLOSED_STATES:
        for occ in rows:
            occurrences.end_by_hub(
                conn, occ, duties.load(conn, occ.duty_id), "skipped", "project_closed"
            )
        return
    for occ in rows:
        duty = duties.load(conn, occ.duty_id)
        if duty is None or duty.owner_member_id is None:
            continue
        owner_row = duties.member_row(conn, duty.owner_member_id)
        if not duties.can_hold(owner_row):
            occurrences.end_by_hub(conn, occ, duty, "skipped", reason)
            continue
        sub = cover.duty_substitute(conn, project, owner_row, now)
        if sub is not None:
            occ_cover = {
                "for": member_id(owner_row),
                "by": member_id(sub),
                "since": clock.rfc3339(owner_row.cover_since),
            }
            conn.execute(
                update(t.duty_occurrence)
                .where(o.id == occ.id, o.state == "pending")
                .values(
                    holder_member_id=sub.id,
                    holder_instance=None,
                    cover=occ_cover,
                    next_remind_at=now,
                )
            )
        else:
            conn.execute(
                update(t.duty_occurrence)
                .where(o.id == occ.id, o.state == "pending")
                .values(
                    holder_member_id=owner_row.id,
                    holder_instance=None,
                    cover=None,
                    next_remind_at=now,
                )
            )


def _reset_escalate_to(conn: Connection, project_id: str, principal: str, now: datetime) -> None:
    """Every duty naming `principal` in `escalate_to` goes back to `reports_to`
    (`by: null`, `duty_changed`, §21.1, §21.4)."""
    d = t.duty.c
    rows = conn.execute(
        select(t.duty).where(d.project_id == project_id, d.escalate_to == principal).order_by(d.id)
    ).all()
    for row in rows:
        conn.execute(
            update(t.duty)
            .where(d.id == row.id)
            .values(escalate_to=None, updated_at=now, version=row.version + 1)
        )
        fresh = conn.execute(select(t.duty).where(d.id == row.id)).one()
        duties.announce(conn, fresh, "updated", None, ["escalate_to"], None, None)


def _pause_member_duties(conn: Connection, project_id: str, membership_id: int) -> None:
    """Pause `membership_id`'s member duties: they stay `enabled` but open no occurrence while
    isolated or `guest`, and restart their due times from when that ends (§21.4)."""
    d = t.duty.c
    conn.execute(
        update(t.duty)
        .where(
            d.project_id == project_id,
            d.owner_member_id == membership_id,
            d.enabled.is_(True),
        )
        .values(next_due_at=None)
    )


def member_removed(conn: Connection, project: Any, target: Any) -> None:
    """Leaving or removal (§21.4): disable member duties, skip their pending occurrences
    (`member_removed`), put held role-duty occurrences back on offer, and reset `escalate_to`."""
    now = clock.now()
    if target.agent_id is not None:
        d = t.duty.c
        enabled = conn.execute(
            select(t.duty)
            .where(
                d.project_id == project.id,
                d.owner_member_id == target.id,
                d.enabled.is_(True),
            )
            .order_by(d.id)
        ).all()
        for row in enabled:
            duties.disable_by_hub(conn, row)
        _skip_member_duty_occurrences(conn, project.id, target.id, "member_removed")
        _reassign_covered_member_occurrences(conn, project, target.id, "member_removed", now)
        _reoffer_held_role_occurrences(conn, project, target.id, now)
    _reset_escalate_to(conn, project.id, member_id(target), now)


def member_isolated(conn: Connection, project: Any, target: Any) -> None:
    """Isolation (§21.4): pause member duties, skip their pending occurrences (`member_isolated`),
    and put held role-duty occurrences back on offer. `escalate_to` stays (passed over while
    isolated, §21.1)."""
    if target.agent_id is None:
        return
    now = clock.now()
    _pause_member_duties(conn, project.id, target.id)
    _skip_member_duty_occurrences(conn, project.id, target.id, "member_isolated")
    _reassign_covered_member_occurrences(conn, project, target.id, "member_isolated", now)
    _reoffer_held_role_occurrences(conn, project, target.id, now)


def member_demoted_to_guest(conn: Connection, project: Any, target: Any) -> None:
    """Demotion to `guest` (§21.4): pause member duties, skip their pending occurrences
    (`member_guest`), put held role-duty occurrences back on offer, and reset `escalate_to`."""
    now = clock.now()
    if target.agent_id is not None:
        _pause_member_duties(conn, project.id, target.id)
        _skip_member_duty_occurrences(conn, project.id, target.id, "member_guest")
        _reassign_covered_member_occurrences(conn, project, target.id, "member_guest", now)
        _reoffer_held_role_occurrences(conn, project, target.id, now)
    _reset_escalate_to(conn, project.id, member_id(target), now)


def member_resumed(conn: Connection, project_id: str, membership_id: int) -> None:
    """Isolation lifted or trust raised from `guest` (§21.4): enabled member duties count their
    due times again from now."""
    now = clock.now()
    d = t.duty.c
    rows = conn.execute(
        select(t.duty)
        .where(
            d.project_id == project_id,
            d.owner_member_id == membership_id,
            d.enabled.is_(True),
        )
        .order_by(d.id)
    ).all()
    for row in rows:
        upcoming = occurrences.next_after(row, now)
        if upcoming is None and sched.is_one_off(row.schedule):
            duties.disable_by_hub(conn, row)
            continue
        conn.execute(
            update(t.duty).where(d.id == row.id).values(last_slot=now, next_due_at=upcoming)
        )
