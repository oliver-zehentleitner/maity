"""The calendar's clock (docs/api.md §21.2, §21.3): it opens the occurrences of the due times
that came, writes their `duty_due` and reminders, escalates, and ends what expired, once
every half minute, one transaction per project under its lock. It waits during a maintenance
window (§16.12); the window's shift moves its times (`maintenance.shift`).

Not built yet (C3, §21.4): the hooks on leaving, isolation and a demotion to `guest`. Until
then a duty whose agent is no active member, isolated, `guest` or `outside` opens nothing and
its pending occurrence waits, unreminded."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import clock, events, worker_runs
from maity_hub import tables as t
from maity_hub.duties import duties, occurrences
from maity_hub.duties import schedule as sched
from maity_hub.ids import new_id
from maity_hub.policy import CLOSED_STATES
from maity_hub.scopes import OUTSIDE

log = logging.getLogger(__name__)
INTERVAL = 30.0  # seconds; tests set it out of reach and call `sweep` themselves
GATE = timedelta(minutes=15)  # between two wakes of an agent's own duties (§21.1)


def sweep(engine: Engine) -> None:
    with events.transaction(engine) as conn:
        d, o = t.duty.c, t.duty_occurrence.c
        ids = set(conn.execute(select(d.project_id).where(d.enabled.is_(True))).scalars())
        ids |= set(conn.execute(select(o.project_id).where(o.state == "pending")).scalars())
    for project_id in sorted(ids):
        try:
            with events.transaction(engine) as conn:
                handle(conn, project_id)
        except Exception:  # one project's failure must not stop the others
            log.exception("the duty sweep of %s failed", project_id)


def _can_hold(holder: Any) -> bool:
    """A member the hub opens and reminds duties for in C1 (module docstring)."""
    return (
        bool(holder.active)
        and holder.isolated_since is None
        and holder.trust not in ("guest", OUTSIDE)
    )


def handle(conn: Connection, project_id: str) -> None:
    project = events.lock_project(conn, project_id)
    now = clock.now()
    if project.state in CLOSED_STATES:
        _closed(conn, project_id, now)
        return
    _expire(conn, project_id, now)
    for duty in _due_duties(conn, project_id, now):
        _open(conn, duty, now)
    _remind(conn, project_id, now)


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


def _open(conn: Connection, duty: Any, now: datetime) -> None:
    """The due times since the last one handled open one occurrence, for the latest of them,
    `missed_slots` counting the earlier ones (§21.2, "The hub was down"). Due times at or
    before `next_due_at` are one: a maintenance window moved `next_due_at` past them (§21.2)."""
    slots = sched.due_between(duty.schedule, duty.last_slot or duty.anchor, now, duty.anchor)
    later = [s for s in slots if s > duty.next_due_at]
    due = [duty.next_due_at, *later]
    holder = duties.member_row(conn, duty.owner_member_id)
    if _can_hold(holder):
        for row in occurrences.pending_of(conn, duty.id):
            occurrences.end_by_hub(conn, row, duty, "missed", "next_due")
        due_at = due[-1]
        o = t.duty_occurrence.c
        exists = conn.execute(select(o.id).where(o.duty_id == duty.id, o.due_at == due_at)).first()
        if exists is None:
            conn.execute(
                insert(t.duty_occurrence).values(
                    id=new_id("duty_occurrence"),
                    project_id=duty.project_id,
                    duty_id=duty.id,
                    due_at=due_at,
                    holder_member_id=holder.id,
                    missed_slots=len(due) - 1,
                    **occurrences.first_due_values(now),
                )
            )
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


def _remind(conn: Connection, project_id: str, now: datetime) -> None:
    """The due step, the reminders and the escalations of the pending occurrences (§21.3)."""
    gate = _Gate(conn, project_id, now)
    o = t.duty_occurrence.c
    for row in _pending(conn, project_id):
        duty = duties.load(conn, row.duty_id)
        holder = duties.member_row(conn, row.holder_member_id)
        if duty is None or not _can_hold(holder):
            continue
        if occurrences.paused(holder):
            # In place of `duty_due`, or when the pause began while pending: once (§21.3).
            if not row.due_done:
                conn.execute(
                    update(t.duty_occurrence)
                    .where(o.id == row.id)
                    .values(due_done=True, next_remind_at=row.due_at)
                )
            if row.escalated_at is None:
                occurrences.escalate(conn, row, duty, "paused")
            continue  # reminders wait while the pause lasts
        if row.due_done and (row.next_remind_at is None or row.next_remind_at > now):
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

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        super().__init__(engine)
        self.interval = INTERVAL if interval is None else interval  # read now: tests set it

    def step(self, held: worker_runs.Claim) -> None:
        sweep(self.engine)
