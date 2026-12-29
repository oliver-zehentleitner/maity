"""The calendar's worker, C1 (docs/api.md §21.2, §21.3): due, reminder, escalation, the late
hub, the maintenance window, the one open occurrence, expiry, a paused holder, the gate on an
agent's own wakes, and the confirmations and the snooze."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, maintenance, not_listening
from maity_hub import tables as t
from maity_hub.duties import worker
from maity_hub.events import wakes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_duties import BASE, body, create, kinds, reason_of

DUE = timedelta(minutes=60)  # `body` sets the due time an hour after the fixture's now


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(second=0, microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, now: list[datetime]) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def agent(make_client: ClientFactory, owner: flow.Human) -> flow.Agent:
    return flow.agent(make_client, owner)


def occurrences(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.duty_occurrence).order_by(t.duty_occurrence.c.due_at)).all()
        )


def at(now: list[datetime], delta: timedelta, engine: Engine) -> None:
    now[0] = now[0] + delta
    worker.sweep(engine)


def member_row(engine: Engine, agent_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).one()


def test_due_opens_one_occurrence_and_wakes_the_holder(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    start = now[0]
    duty = create(owner, body(agent.id, now)).json()
    at(now, timedelta(minutes=30), migrated)
    assert occurrences(migrated) == []
    at(now, timedelta(minutes=30), migrated)
    [row] = occurrences(migrated)
    assert row.due_at == start + DUE
    assert row.state == "pending" and row.missed_slots == 0
    [due] = kinds(migrated, "duty_due")
    assert due.audience == [f"member:{agent.id}"]
    assert due.payload["attempt"] == 0
    assert due.payload["title"] == duty["title"]
    assert due.payload["created_by"] == owner.id
    assert due.payload["escalate_at_attempt"] == 3
    assert row.holder_instance is None  # no instance was listening (§21.2, "The holder")
    assert row.next_remind_at == start + DUE + timedelta(minutes=30)
    worker.sweep(migrated)  # the same minute again opens nothing more
    assert len(occurrences(migrated)) == 1
    assert len(kinds(migrated, "duty_due")) == 1
    shown = agent.get(f"{BASE}/duties/{duty['id']}").json()
    assert shown["next_due_at"] == clock.rfc3339(start + DUE + timedelta(days=1))


def test_a_duty_due_wakes_the_holder_but_waits_for_nobody(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    # §21.3, "Waits for nobody": the escalation reports a silent holder, not-listening never.
    create(owner, body(agent.id, now))
    at(now, DUE, migrated)
    [due] = kinds(migrated, "duty_due")
    row = member_row(migrated, agent.id)
    assert wakes(due, row, agent.id) is True
    credential = SimpleNamespace(dormant_since=None, instance=None, id=None)
    assert not_listening.waits_for(due, row, agent.id, credential) is False
    session = SimpleNamespace(acknowledged_seq=due.seq - 1)
    with migrated.connect() as conn:
        assert not_listening.oldest_waiting(conn, session, row, credential) is None


def test_a_reminder_goes_to_the_instance_only_once_it_read(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    assert agent.resume().status_code == 200
    create(owner, body(agent.id, now))
    at(now, DUE, migrated)
    at(now, timedelta(minutes=30), migrated)
    reminder = kinds(migrated, "duty_due")[-1]
    assert reminder.payload["attempt"] == 1
    assert reminder.audience == [f"member:{agent.id}"]  # no instance chosen yet
    with migrated.begin() as conn:  # as if the wake rule had chosen the listening instance
        conn.execute(update(t.duty_occurrence).values(holder_instance=agent.instance))
    at(now, timedelta(minutes=30), migrated)
    unread = kinds(migrated, "duty_due")[-1]
    assert unread.audience == [f"member:{agent.id}"]  # it acknowledged nothing since
    with migrated.begin() as conn:
        conn.execute(update(t.duty_occurrence).values(holder_instance=agent.instance))
        conn.execute(update(t.agent_session_project).values(acknowledged_seq=unread.seq))
    at(now, timedelta(minutes=30), migrated)
    third = kinds(migrated, "duty_due")[-1]
    assert third.payload["attempt"] == 3
    assert third.audience == [f"instance:{agent.id}#{agent.instance}"]
    [row] = occurrences(migrated)
    assert (row.reminders, row.unanswered) == (3, 3)


def test_unanswered_reminders_escalate_once_and_done_withdraws_the_request(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now, escalate_after=1, remind_minutes=15))
    at(now, DUE, migrated)
    assert kinds(migrated, "duty_due")[-1].payload["escalate_at_attempt"] == 1
    at(now, timedelta(minutes=15), migrated)
    reminder = kinds(migrated, "duty_due")[-1]
    assert (reminder.payload["attempt"], reminder.payload["escalate_at_attempt"]) == (1, 1)
    [escalated] = kinds(migrated, "duty_escalated")
    assert escalated.payload["reason"] == "unanswered"
    assert f"member:{agent.id}" in escalated.audience
    assert "trust:admin" not in escalated.audience
    [row] = occurrences(migrated)
    assert row.escalated_at == now[0]
    assert row.request_id is not None
    at(now, timedelta(minutes=15), migrated)
    assert len(kinds(migrated, "duty_escalated")) == 1  # once per occurrence
    done = agent.post(f"{BASE}/duty-occurrences/{row.id}/done", {"note": "all green"})
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "done"
    assert done.json()["unanswered"] == 0
    assert done.json()["closed"]["note"] == "all green"
    with migrated.connect() as conn:
        status = conn.execute(
            select(t.request.c.status).where(t.request.c.id == row.request_id)
        ).scalar_one()
    assert status == "withdrawn"
    [told] = kinds(migrated, "duty_done")
    assert told.payload["by"] == agent.id
    again = agent.post(f"{BASE}/duty-occurrences/{row.id}/skip", {"reason": "twice"})
    assert again.status_code == 409
    assert reason_of(again) == "occurrence_closed"


def test_a_late_hub_opens_one_occurrence_for_the_latest_due_time(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    start = now[0]
    create(owner, body(agent.id, now))
    at(now, DUE + timedelta(days=2, minutes=5), migrated)
    [row] = occurrences(migrated)
    assert row.due_at == start + DUE + timedelta(days=2)
    assert row.missed_slots == 2
    assert len(kinds(migrated, "duty_due")) == 1


def test_a_pending_occurrence_is_missed_at_the_next_due_time(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    times = [(now[0] + DUE + timedelta(hours=h)).strftime("%H:%M") for h in (0, 12)]
    schedule = {"recurrence": {"freq": "daily"}, "times": times, "timezone": "UTC"}
    create(owner, body(agent.id, now, remind_minutes=1440, schedule=schedule))
    at(now, DUE, migrated)
    at(now, timedelta(hours=12), migrated)
    first, second = occurrences(migrated)
    assert first.state == "missed"
    assert first.closed["reason"] == "next_due"
    assert second.state == "pending"
    [missed] = kinds(migrated, "duty_missed")
    assert missed.payload["reason"] == "next_due"
    assert f"member:{owner.id}" in missed.audience


def test_a_one_off_duty_opens_once_disables_itself_and_expires(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    due = now[0] + timedelta(hours=2)
    duty = create(owner, body(agent.id, now, schedule={"at": clock.rfc3339(due)})).json()
    at(now, timedelta(hours=2), migrated)
    shown = owner.get(f"{BASE}/duties/{duty['id']}").json()
    assert shown["enabled"] is False and shown["next_due_at"] is None
    disabled = kinds(migrated, "duty_changed")[-1]
    assert (disabled.payload["change"], disabled.payload["by"]) == ("disabled", None)
    assert (disabled.payload["fields"], disabled.payload["reason"]) == ([], None)
    at(now, timedelta(hours=24), migrated)
    [row] = occurrences(migrated)
    assert row.state == "missed"
    assert row.closed["reason"] == "expired"


def test_the_hubs_end_keeps_the_unanswered_count(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    # §21.3: only a confirmation sets `unanswered` back to 0.
    create(owner, body(agent.id, now, remind_minutes=15, escalate_after=10))
    at(now, DUE, migrated)
    at(now, timedelta(minutes=15), migrated)
    at(now, timedelta(minutes=15), migrated)
    at(now, timedelta(hours=24), migrated)
    first = occurrences(migrated)[0]
    assert (first.state, first.closed["reason"]) == ("missed", "expired")
    assert first.unanswered == 2


def test_one_duty_s_occurrence_list_carries_no_text_the_project_s_does(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    duty = create(owner, body(agent.id, now)).json()
    at(now, DUE, migrated)
    [one] = owner.get(f"{BASE}/duties/{duty['id']}/occurrences").json()["items"]
    assert not {"title", "body", "created_by", "edited_by"} & set(one)
    [listed] = owner.get(f"{BASE}/duty-occurrences").json()["items"]
    assert listed["title"] == duty["title"]
    assert {k: v for k, v in listed.items() if k in one} == one


def test_done_and_snooze_take_no_body(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    at(now, DUE, migrated)
    [row] = occurrences(migrated)
    snoozed = agent.post(f"{BASE}/duty-occurrences/{row.id}/snooze")
    assert snoozed.status_code == 200, snoozed.text
    assert snoozed.json()["snoozes"] == 1
    done = agent.post(f"{BASE}/duty-occurrences/{row.id}/done")
    assert done.status_code == 200, done.text
    assert done.json()["closed"]["note"] is None


def test_a_maintenance_window_moves_the_due_time_past_it(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    start = now[0]
    create(owner, body(agent.id, now))
    window = (start + timedelta(minutes=50), start + timedelta(minutes=80))
    with migrated.begin() as conn:
        maintenance.shift(conn, *window)
    at(now, DUE, migrated)
    assert occurrences(migrated) == []
    at(now, timedelta(minutes=30), migrated)
    [row] = occurrences(migrated)
    assert row.due_at == start + DUE + timedelta(minutes=30)
    assert row.missed_slots == 0


def test_a_paused_holder_escalates_in_place_of_the_due_wake(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(paused_since=now[0], paused_by=owner.id)
        )
    at(now, DUE, migrated)
    assert kinds(migrated, "duty_due") == []
    [escalated] = kinds(migrated, "duty_escalated")
    assert escalated.payload["reason"] == "paused"
    at(now, timedelta(minutes=60), migrated)
    assert kinds(migrated, "duty_due") == []  # reminders wait while paused
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(paused_since=None, paused_by=None)
        )
    worker.sweep(migrated)
    [first] = kinds(migrated, "duty_due")
    assert first.payload["attempt"] == 1


def test_the_first_reminder_after_a_pause_goes_out_at_once(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    # Its `duty_due` came before the pause: the reminder then due waits for no old time.
    create(owner, body(agent.id, now, remind_minutes=120))
    at(now, DUE, migrated)
    assert len(kinds(migrated, "duty_due")) == 1
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(paused_since=now[0], paused_by=owner.id)
        )
    at(now, timedelta(minutes=10), migrated)
    [escalated] = kinds(migrated, "duty_escalated")
    assert escalated.payload["reason"] == "paused"
    at(now, timedelta(minutes=10), migrated)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(paused_since=None, paused_by=None)
        )
    at(now, timedelta(minutes=1), migrated)  # long before the old reminder, 120 minutes on
    reminder = kinds(migrated, "duty_due")[-1]
    assert reminder.payload["attempt"] == 1


def test_an_expired_catch_up_is_missed_at_once_and_wakes_nobody(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    due = now[0] + timedelta(hours=2)
    create(owner, body(agent.id, now, schedule={"at": clock.rfc3339(due)}))
    at(now, timedelta(hours=2 + 25), migrated)  # the hub was down past the expiry
    [row] = occurrences(migrated)
    assert (row.state, row.closed["reason"]) == ("missed", "expired")
    assert kinds(migrated, "duty_due") == []
    assert kinds(migrated, "duty_escalated") == []
    [missed] = kinds(migrated, "duty_missed")
    assert missed.payload["reason"] == "expired"


def test_a_snooze_of_a_gated_wake_holds(
    agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(agent, body(agent.id, now))
    row = member_row(migrated, agent.id)
    with migrated.begin() as conn:
        conn.execute(
            t.duty_wake.insert().values(
                project_id=row.project_id,
                membership_id=row.id,
                last_at=now[0] + DUE - timedelta(minutes=5),
            )
        )
    at(now, DUE, migrated)
    [held] = occurrences(migrated)
    assert held.due_done is False
    snoozed = agent.post(f"{BASE}/duty-occurrences/{held.id}/snooze", {"minutes": 60})
    assert snoozed.status_code == 200, snoozed.text
    at(now, timedelta(minutes=15), migrated)  # the gate is open, the snooze is not over
    assert kinds(migrated, "duty_due") == []
    at(now, timedelta(minutes=45), migrated)
    [due] = kinds(migrated, "duty_due")
    assert due.payload["attempt"] == 0


def test_a_window_never_moves_a_pending_due_time_onto_the_next(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    start = now[0]
    times = [(start + DUE).strftime("%H:%M"), (start + 2 * DUE).strftime("%H:%M")]
    schedule = {"recurrence": {"freq": "daily"}, "times": times, "timezone": "UTC"}
    create(owner, body(agent.id, now, schedule=schedule, remind_minutes=1440))
    at(now, DUE, migrated)
    with migrated.begin() as conn:  # an hour-long window that ended the minute before it
        maintenance.shift(conn, start, start + DUE)
    at(now, DUE, migrated)
    first, second = occurrences(migrated)
    assert (first.due_at, first.state) == (start + DUE, "missed")
    assert first.closed["reason"] == "next_due"
    assert (second.due_at, second.state) == (start + 2 * DUE, "pending")


def test_the_sweep_locks_only_projects_with_due_work(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    with migrated.connect() as conn:
        assert worker.due_projects(conn, now[0]) == []
        assert len(worker.due_projects(conn, now[0] + DUE)) == 1
    at(now, DUE, migrated)
    with migrated.connect() as conn:
        assert worker.due_projects(conn, now[0]) == []  # woken; the reminder is 30 min on
        assert len(worker.due_projects(conn, now[0] + timedelta(minutes=30))) == 1


def test_a_stopping_sweep_handles_no_further_project(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    now[0] += DUE
    stopped = SimpleNamespace(is_set=lambda: True)
    worker.sweep(migrated, stopped)
    assert occurrences(migrated) == []
    worker.sweep(migrated, SimpleNamespace(is_set=lambda: False))
    assert len(occurrences(migrated)) == 1


def test_an_agents_own_duties_wait_for_the_15_minute_gate(
    agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(agent, body(agent.id, now))
    row = member_row(migrated, agent.id)
    with migrated.begin() as conn:
        conn.execute(
            t.duty_wake.insert().values(
                project_id=row.project_id,
                membership_id=row.id,
                last_at=now[0] + DUE - timedelta(minutes=5),
            )
        )
    at(now, DUE, migrated)
    assert kinds(migrated, "duty_due") == []
    at(now, timedelta(minutes=10), migrated)
    [due] = kinds(migrated, "duty_due")
    assert due.payload["attempt"] == 0


def test_a_snooze_puts_the_reminder_off_and_keeps_unanswered(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now, max_snoozes=1))
    at(now, DUE, migrated)
    at(now, timedelta(minutes=30), migrated)
    [row] = occurrences(migrated)
    path = f"{BASE}/duty-occurrences/{row.id}/snooze"
    assert owner.post(path, {"minutes": 60}).status_code == 403
    snoozed = agent.post(path, {"minutes": 60})
    assert snoozed.status_code == 200, snoozed.text
    assert snoozed.json()["next_remind_at"] == clock.rfc3339(now[0] + timedelta(minutes=60))
    assert (snoozed.json()["snoozes"], snoozed.json()["unanswered"]) == (1, 1)
    again = agent.post(path, {"minutes": 60})
    assert again.status_code == 409
    assert reason_of(again) == "snooze_limit"
    short = agent.post(path, {"minutes": 5})
    assert short.status_code == 400


def test_a_skip_needs_a_reason_and_a_keeper_may_close(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    at(now, DUE, migrated)
    [row] = occurrences(migrated)
    path = f"{BASE}/duty-occurrences/{row.id}/skip"
    assert agent.post(path, {}).status_code == 400
    skipped = owner.post(path, {"reason": "not today"})
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["closed"]["by"] == owner.id
    assert skipped.json()["closed"]["reason"] == "not today"


def test_an_archived_project_skips_the_pending_occurrence(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    create(owner, body(agent.id, now))
    at(now, DUE, migrated)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    at(now, timedelta(days=1), migrated)
    [row] = occurrences(migrated)
    assert row.state == "skipped"
    assert row.closed["reason"] == "project_closed"


def _event(kind: str, audience: list[str], payload: dict[str, Any]) -> Any:
    return SimpleNamespace(
        kind=kind,
        audience=audience,
        payload=payload,
        actor_membership=None,
        actor_credential_id=None,
        conversation_id=None,
        wakes=None,
        seq=1,
        subject_type="duty_occurrence",
        subject_id="doc-x",
    )


def _reader(agent_id: str) -> Any:
    return SimpleNamespace(
        id=1,
        agent_id=agent_id,
        trust="member",
        role="developer",
        role_base="developer",
        isolated_since=None,
    )


def test_an_escalation_wakes_its_target_never_the_holder() -> None:
    row = _event(
        "duty_escalated",
        ["member:agt-holder", "member:agt-boss"],
        {"holder": {"member_id": "agt-holder", "instance": None}},
    )
    assert wakes(row, _reader("agt-boss"), "agt-boss") is True
    assert wakes(row, _reader("agt-holder"), "agt-holder") is False


def test_an_escalation_to_a_human_wakes_nobody_its_request_tells_them() -> None:
    row = _event(
        "duty_escalated",
        ["member:agt-holder", "member:hum-owner"],
        {"holder": {"member_id": "agt-holder", "instance": None}},
    )
    human = SimpleNamespace(**{**vars(_reader("hum-owner")), "agent_id": None})
    assert wakes(row, human, "hum-owner") is False


@pytest.mark.parametrize("kind", ["duty_done", "duty_skipped", "duty_missed", "duty_changed"])
def test_a_duty_end_or_change_wakes_nobody(kind: str) -> None:
    row = _event(kind, ["member:agt-holder"], {})
    assert wakes(row, _reader("agt-holder"), "agt-holder") is False
