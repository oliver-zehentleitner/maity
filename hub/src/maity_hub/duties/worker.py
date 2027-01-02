"""The calendar's clock (docs/api.md §21.2, §21.3): it opens the occurrences of the due times
that came, writes their `duty_due`, `duty_offered` and reminders, escalates, and ends what
expired, once every half minute, one transaction per project under its lock. It waits during a
maintenance window (§16.12); the window's shift moves its times (`maintenance.shift`).

Not built yet (C3b, §21.4): the hooks on leaving, isolation and a demotion to `guest`. Until
then a duty whose agent is no active member, isolated, `guest` or `outside` opens nothing and
its pending occurrence waits, unreminded."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, and_, insert, not_, or_, select, update

from maity_hub import availability, clock, cover, events, worker_runs
from maity_hub import tables as t
from maity_hub.duties import duties, occurrences
from maity_hub.duties import schedule as sched
from maity_hub.ids import new_id
from maity_hub.policy import CLOSED_STATES
from maity_hub.principals import member_id
from maity_hub.scopes import OUTSIDE

log = logging.getLogger(__name__)
INTERVAL = 30.0  # seconds; tests set it out of reach and call `sweep` themselves
GATE = timedelta(minutes=15)  # between two wakes of an agent's own duties (§21.1)
PROJECTS_MAX = 200  # projects one pass handles; the rest are due again on the next


def due_projects(conn: Connection, now: datetime) -> list[str]:
    """The projects with work due now, as the takeover sweep reads its own (`takeovers.
    due_projects`): a duty whose next due time came, and a pending occurrence whose due wake,
    offer, reminder or expiry came, that a closed project ends, or whose holder a human paused
    and the pause has not been acted on yet. A project with nothing due is not locked."""
    d, o, m, p = t.duty.c, t.duty_occurrence.c, t.membership.c, t.project.c
    pending = o.state == "pending"
    human_paused = and_(
        m.paused_since.is_not(None), or_(m.paused_by.is_(None), m.paused_by != m.agent_id)
    )
    held = t.duty_occurrence.join(t.membership, m.id == o.holder_member_id)
    found: set[str] = set()
    for query in (
        select(d.project_id).where(
            d.enabled.is_(True), d.next_due_at.is_not(None), d.next_due_at <= now
        ),
        select(o.project_id).where(pending, o.due_at <= now - occurrences.EXPIRY),
        # Untaken role occurrences due for offer or re-offer (§21.2).
        select(o.project_id).where(
            pending,
            o.holder_member_id.is_(None),
            or_(o.next_remind_at.is_(None), o.next_remind_at <= now),
        ),
        # A wake or reminder due; a snoozed one waits (`next_remind_at` ahead), and so does a
        # paused holder's after the pause was acted on, until the pause ends.
        select(o.project_id)
        .select_from(held)
        .where(
            pending,
            or_(o.next_remind_at.is_(None), o.next_remind_at <= now),
            not_(human_paused),
        ),
        select(o.project_id)
        .select_from(held)
        .where(
            pending,
            human_paused,
            or_(o.escalated_at.is_(None), o.next_remind_at.is_(None), o.next_remind_at > now),
        ),
        select(o.project_id)
        .join(t.project, p.id == o.project_id)
        .where(pending, p.state.in_(CLOSED_STATES)),
    ):
        found |= set(conn.execute(query.distinct()).scalars())
    return sorted(found)


def sweep(engine: Engine, stop: worker_runs.Stopping | None = None) -> None:
    """One pass over the projects with work due, at most `PROJECTS_MAX`, one transaction each;
    `stop` (the claim) is asked between two, so a stopping worker or one whose pass another
    pod took ends there, and the projects left wait for the next pass."""
    with engine.connect() as conn:
        ids = due_projects(conn, clock.now())
    for project_id in ids[:PROJECTS_MAX]:
        if stop is not None and stop.is_set():
            break
        try:
            with events.transaction(engine) as conn:
                handle(conn, project_id)
        except Exception:  # one project's failure must not stop the others
            log.exception("the duty sweep of %s failed", project_id)


def _can_hold(holder: Any) -> bool:
    """A member the hub opens and reminds duties for."""
    return (
        bool(holder.active)
        and holder.isolated_since is None
        and holder.trust not in ("guest", OUTSIDE)
    )


def _available_in_role(conn: Connection, project: Any, role: str, now: datetime) -> list[Any]:
    """The role's active eligible agent members that are `available` now (§21.2)."""
    rows = duties.role_members(conn, project.id, role)
    if not rows:
        return []
    presences = availability.presences_of(conn, rows)
    humans = availability.humans_of(conn, rows)
    dormants = availability.dormants_of(conn, rows)
    ready = []
    for row in rows:
        found = availability.computed(
            row,
            presences[row.id],
            humans.get(row.human_id) if row.human_id else None,
            project,
            now,
            dormant=row.id in dormants,
        )
        if found["state"] == "available":
            ready.append(row)
    return ready


def handle(conn: Connection, project_id: str) -> None:
    project = events.lock_project(conn, project_id)
    now = clock.now()
    if project.state in CLOSED_STATES:
        _closed(conn, project_id, now)
        return
    _expire(conn, project_id, now)
    for duty in _due_duties(conn, project_id, now):
        _open(conn, project, duty, now)
    _remind(conn, project, now)


def _due_duties(conn: Connection, project_id: str, now: datetime) -> list[Any]:
    d = t.duty.c
    return list(
        conn.execute(
            select(t.duty)
            .where(
                d.project_id == project_id,
                d.enabled.is_(True),
                d.next_due_at.is_not(None),
                d.next_due_at <= now,
            )
            .order_by(d.next_due_at, d.id)
        ).all()
    )


def _pending(conn: Connection, project_id: str) -> list[Any]:
    o = t.duty_occurrence.c
    return list(
        conn.execute(
            select(t.duty_occurrence)
            .where(o.project_id == project_id, o.state == "pending")
            .order_by(o.due_at, o.id)
        ).all()
    )


def _advance(conn: Connection, duty: Any, now: datetime) -> None:
    """The due times up to now are handled: the next one counts from now."""
    upcoming = None if sched.is_one_off(duty.schedule) else occurrences.next_after(duty, now)
    conn.execute(
        update(t.duty).where(t.duty.c.id == duty.id).values(last_slot=now, next_due_at=upcoming)
    )


def _closed(conn: Connection, project_id: str, now: datetime) -> None:
    """An archived project (§21.2): a `pending` occurrence ends `skipped` (`project_closed`),
    and no due time opens: each is passed over as it comes. The anchor stays, so on leaving
    `archived` the due times keep their rhythm."""
    for row in _pending(conn, project_id):
        occurrences.end_by_hub(
            conn, row, duties.load(conn, row.duty_id), "skipped", "project_closed"
        )
    for duty in _due_duties(conn, project_id, now):
        _advance(conn, duty, now)
        if sched.is_one_off(duty.schedule):
            duties.disable_by_hub(conn, duty)


def _expire(conn: Connection, project_id: str, now: datetime) -> None:
    for row in _pending(conn, project_id):
        if row.due_at + occurrences.EXPIRY <= now:
            occurrences.end_by_hub(conn, row, duties.load(conn, row.duty_id), "missed", "expired")


def _insert_occurrence(
    conn: Connection,
    duty: Any,
    due_at: datetime,
    holder_member_id: int | None,
    occ_cover: dict[str, Any] | None,
    missed_slots: int,
    now: datetime,
) -> None:
    o = t.duty_occurrence.c
    exists = conn.execute(select(o.id).where(o.duty_id == duty.id, o.due_at == due_at)).first()
    if exists is not None:
        return
    occurrence_id = new_id("duty_occurrence")
    conn.execute(
        insert(t.duty_occurrence).values(
            id=occurrence_id,
            project_id=duty.project_id,
            duty_id=duty.id,
            due_at=due_at,
            holder_member_id=holder_member_id,
            cover=occ_cover,
            missed_slots=missed_slots,
            **occurrences.first_due_values(now),
        )
    )
    if due_at + occurrences.EXPIRY <= now:
        # Even the latest due time is past its 24 hours: the catch-up is recorded as
        # `missed` (`expired`) at once, and wakes and escalates nobody (§21.2).
        row = conn.execute(select(t.duty_occurrence).where(o.id == occurrence_id)).one()
        occurrences.end_by_hub(conn, row, duty, "missed", "expired")


def _open(conn: Connection, project: Any, duty: Any, now: datetime) -> None:
    """The due times since the last one handled open one occurrence, for the latest of them,
    `missed_slots` counting the earlier ones (§21.2, "The hub was down"). Due times at or
    before `next_due_at` are one: a maintenance window moved `next_due_at` past them (§21.2)."""
    slots = sched.due_between(duty.schedule, duty.last_slot or duty.anchor, now, duty.anchor)
    later = [s for s in slots if s > duty.next_due_at]
    due = [duty.next_due_at, *later]
    if duty.owner_role is not None:
        for row in occurrences.pending_of(conn, duty.id):
            occurrences.end_by_hub(conn, row, duty, "missed", "next_due")
        _insert_occurrence(conn, duty, due[-1], None, None, len(due) - 1, now)
    else:
        holder = duties.member_row(conn, duty.owner_member_id)
        if _can_hold(holder):
            for row in occurrences.pending_of(conn, duty.id):
                occurrences.end_by_hub(conn, row, duty, "missed", "next_due")
            sub = cover.duty_substitute(conn, project, holder, now)
            if sub is not None:
                occ_cover = {
                    "for": member_id(holder),
                    "by": member_id(sub),
                    "since": clock.rfc3339(holder.cover_since),
                }
                _insert_occurrence(conn, duty, due[-1], sub.id, occ_cover, len(due) - 1, now)
            else:
                _insert_occurrence(conn, duty, due[-1], holder.id, None, len(due) - 1, now)
    _advance(conn, duty, now)
    if sched.is_one_off(duty.schedule):
        duties.disable_by_hub(conn, duty)


class _Gate:
    """The 15-minute gate on an agent's own duties' wakes (§21.1), decided once per member per
    sweep, so the wakes that waited go out together."""

    def __init__(self, conn: Connection, project_id: str, now: datetime) -> None:
        self.conn, self.project_id, self.now = conn, project_id, now
        self.open: dict[int, bool] = {}
        self.used: set[int] = set()

    def allows(self, duty: Any, holder: Any) -> bool:
        if not duty.self_set:
            return True
        if holder.id not in self.open:
            w = t.duty_wake.c
            last = self.conn.execute(
                select(w.last_at).where(
                    w.project_id == self.project_id, w.membership_id == holder.id
                )
            ).scalar()
            self.open[holder.id] = last is None or last + GATE <= self.now
        return self.open[holder.id]

    def used_by(self, duty: Any, holder: Any) -> None:
        if duty.self_set:
            self.used.add(holder.id)

    def close(self) -> None:
        w = t.duty_wake.c
        for membership_id in sorted(self.used):
            done = self.conn.execute(
                update(t.duty_wake)
                .where(w.project_id == self.project_id, w.membership_id == membership_id)
                .values(last_at=self.now)
            ).rowcount
            if not done:
                self.conn.execute(
                    insert(t.duty_wake).values(
                        project_id=self.project_id, membership_id=membership_id, last_at=self.now
                    )
                )


def _remind(conn: Connection, project: Any, now: datetime) -> None:
    """The due step, offers, reminders and escalations of the pending occurrences (§21.2, §21.3)."""
    gate = _Gate(conn, project.id, now)
    o = t.duty_occurrence.c
    for row in _pending(conn, project.id):
        duty = duties.load(conn, row.duty_id)
        if duty is None:
            continue
        if row.holder_member_id is None:
            if duty.owner_role is None:
                continue
            if row.next_remind_at is not None and row.next_remind_at > now:
                continue
            if row.due_done and row.next_remind_at is None:
                continue
            attempt = 0 if not row.due_done else (row.last_attempt or 0) + 1
            offered = _available_in_role(conn, project, duty.owner_role, now)
            offered_ids = occurrences.write_offered(conn, row, duty, offered, attempt, now)
            fresh = conn.execute(select(t.duty_occurrence).where(o.id == row.id)).one()
            if not offered_ids:
                if fresh.escalated_at is None:
                    occurrences.escalate(conn, fresh, duty, "nobody_available")
            elif fresh.escalated_at is None and fresh.unanswered >= duty.escalate_after:
                occurrences.escalate(conn, fresh, duty, "unanswered")
            continue
        holder = duties.member_row(conn, row.holder_member_id)
        if not _can_hold(holder):
            continue
        if occurrences.paused(holder):
            # In place of `duty_due`, or when the pause began while pending: once (§21.3).
            # Reminders wait while the pause lasts, and the first goes out at once when it
            # ends: a reminder still ahead, or a snooze, is brought to now.
            if not row.due_done:
                values: dict[str, Any] = {"due_done": True, "next_remind_at": row.due_at}
            elif row.next_remind_at is None or row.next_remind_at > now:
                values = {"next_remind_at": now}
            else:
                values = {}
            if values:
                conn.execute(update(t.duty_occurrence).where(o.id == row.id).values(**values))
            if row.escalated_at is None:
                occurrences.escalate(conn, row, duty, "paused")
            continue
        if row.next_remind_at is not None and row.next_remind_at > now:
            continue  # the next reminder, or a snooze of a wake the gate still holds
        if row.due_done and row.next_remind_at is None:
            continue
        if not gate.allows(duty, holder):
            continue
        attempt = 0 if not row.due_done else (row.last_attempt or 0) + 1
        occurrences.write_due(conn, row, duty, attempt, now)
        gate.used_by(duty, holder)
        fresh = conn.execute(select(t.duty_occurrence).where(o.id == row.id)).one()
        if fresh.escalated_at is None and fresh.unanswered >= duty.escalate_after:
            occurrences.escalate(conn, fresh, duty, "unanswered")
    gate.close()


class Worker(worker_runs.SweepWorker):
    claim_name, thread_name, logger = "duties", "maity-duties", log
    failed = "the duty sweep failed"
    skip_in_window = True
    pass_stop = True

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        super().__init__(engine)
        self.interval = INTERVAL if interval is None else interval  # read now: tests set it

    def step(self, held: worker_runs.Claim) -> None:
        sweep(self.engine, held)
