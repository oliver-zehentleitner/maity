"""docs/api.md §6.2, "Last delivered" (tsk-y4dvapb4yte2): an agent's member view, each of its
`instances` and the instance view carry when it last delivered a report, a review result or a
checkpoint with a new head; a bridge's counts on the served member alone; a replay counts
nothing; the member events never carry it; the migration fills it once from the kept events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.db import downgrade, migrate
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridge_calls import Calls, _pair
from tests.test_review_result import post as post_review
from tests.test_review_result import review
from tests.test_tasks import _report, task
from tests.test_work_gate import human as work_gate_human

PROJECT = "/projects/maintainer/maity"
HEAD_A = "a" * 40
HEAD_B = "b" * 40


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


@pytest.fixture
def start() -> datetime:
    # Whole seconds: the views give a time to the second (§1.2).
    return clock.now().replace(microsecond=0)


def _at(start: datetime, minutes: int) -> datetime:
    """Hold the hub's clock at `minutes` after `start`; returns that time."""
    moment = start + timedelta(minutes=minutes)
    clock.set_source(lambda: moment)
    return moment


def _member(reader: Any, member_id: str, project: str = PROJECT) -> dict[str, Any]:
    answer = reader.get(f"{project}/members/{member_id}")
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


def _delivered(view: dict[str, Any]) -> tuple[datetime, str] | None:
    value = view["last_delivered"]
    return None if value is None else (factory.at(value["at"]), value["kind"])


def _claimed(owner: flow.Human, agent: Any) -> dict[str, Any]:
    card = task(owner)
    claimed = agent.post(f"{PROJECT}/tasks/{card['id']}/claim", {})
    assert claimed.status_code == 200, claimed.text
    return card


def _checkpoint(agent: Any, card: dict[str, Any], head: str | None) -> None:
    body = {"last_step": "step", "next_step": "next", "branch": "agent/x", "head": head}
    answer = agent.post(f"{PROJECT}/tasks/{card['id']}/checkpoint", body)
    assert answer.status_code == 200, answer.text


def test_a_report_counts_on_the_member_and_its_instance_and_a_human_has_none(
    owner: flow.Human, make_client: ClientFactory, start: datetime
) -> None:
    agent = flow.agent(make_client, owner)
    card = _claimed(owner, agent)  # a claim is no delivery
    view = _member(owner, agent.id)
    assert view["last_delivered"] is None
    assert [i["last_delivered"] for i in view["instances"]] == [None]
    # A message other than a review result counts nothing (§6.2).
    noticed = agent.post(
        f"{PROJECT}/events", {"kind": "message", "type": "notice", "to": "all", "body": "on it"}
    )
    assert noticed.status_code == 201, noticed.text
    assert _member(owner, agent.id)["last_delivered"] is None
    at = _at(start, 5)
    reported = agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report())
    assert reported.status_code == 200, reported.text
    view = _member(agent, agent.id)  # every reader of the member view gets it
    assert _delivered(view) == (at, "report")
    [instance] = view["instances"]
    assert instance["id"] == agent.instance and _delivered(instance) == (at, "report")
    # A refresh of the report counts again (§6.2).
    later = _at(start, 9)
    again = agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report(summary="Again."))
    assert again.status_code == 200, again.text
    assert _delivered(_member(owner, agent.id)) == (later, "report")
    assert "last_delivered" not in _member(owner, owner.id)


def test_a_review_result_counts(
    owner: flow.Human, make_client: ClientFactory, start: datetime
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    at = _at(start, 3)
    sent = post_review(reviewer, review())
    assert sent.status_code == 201, sent.text
    view = _member(owner, reviewer.id)
    assert _delivered(view) == (at, "review_result")
    assert [_delivered(i) for i in view["instances"]] == [(at, "review_result")]


def test_a_review_result_the_firewall_holds_for_every_recipient_counts(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, start: datetime
) -> None:
    """§6.2: the hold (§9.6) is the recipients' gate; the review was written. The tests' hub
    runs with the firewall on (tests/test_work_gate.py), so another owner's agent named in
    `to` with no card behind the result, no allow entry and no lead is held."""
    other = work_gate_human(make_client, migrated, "other", "admin")
    theirs = flow.agent(make_client, other)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    at = _at(start, 4)
    sent = post_review(reviewer, review(), to=theirs.id)
    assert sent.status_code == 201, sent.text
    assert sent.json()["payload"]["held"] == [theirs.id]  # held for its one recipient
    view = _member(owner, reviewer.id)
    assert _delivered(view) == (at, "review_result")
    assert [_delivered(i) for i in view["instances"]] == [(at, "review_result")]
    assert _member(owner, theirs.id)["last_delivered"] is None  # a recipient delivered nothing


def test_a_checkpoint_counts_only_with_a_head_new_against_the_last_non_null_one(
    owner: flow.Human, make_client: ClientFactory, start: datetime, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    card = _claimed(owner, agent)
    _at(start, 1)
    _checkpoint(agent, card, None)  # without a head: no delivery
    assert _member(owner, agent.id)["last_delivered"] is None
    first = _at(start, 2)
    _checkpoint(agent, card, HEAD_A)  # the card's first with a head
    assert _delivered(_member(owner, agent.id)) == (first, "checkpoint")
    _at(start, 3)
    _checkpoint(agent, card, None)  # overwrites `checkpoint`, keeps the last head
    _at(start, 4)
    _checkpoint(agent, card, HEAD_A)  # A, null, A: counts once
    _at(start, 5)
    _checkpoint(agent, card, HEAD_A)  # the same head again
    view = _member(owner, agent.id)
    assert _delivered(view) == (first, "checkpoint")
    assert [_delivered(i) for i in view["instances"]] == [(first, "checkpoint")]
    with migrated.connect() as conn:
        stored = conn.execute(
            select(t.card.c.checkpoint, t.card.c.checkpoint_head).where(t.card.c.id == card["id"])
        ).one()
    assert (stored.checkpoint["head"], stored.checkpoint_head) == (HEAD_A, HEAD_A)
    # The card's own checkpoint shows no such field (§6.2: "shown in no view").
    shown = owner.get(f"{PROJECT}/tasks/{card['id']}").json()
    assert "checkpoint_head" not in shown and "checkpoint_head" not in shown["checkpoint"]
    new = _at(start, 6)
    _checkpoint(agent, card, HEAD_B)
    assert _delivered(_member(owner, agent.id)) == (new, "checkpoint")


def test_an_idempotency_key_replay_counts_nothing(
    owner: flow.Human, make_client: ClientFactory, start: datetime
) -> None:
    agent = flow.agent(make_client, owner)
    card = _claimed(owner, agent)
    headers = agent.auth | {"Idempotency-Key": "last-delivered-replay"}
    path = f"/api/v1{PROJECT}/tasks/{card['id']}/report"
    at = _at(start, 2)
    first = agent.client.post(path, json=_report(), headers=headers)
    assert first.status_code == 200, first.text
    _at(start, 30)
    replay = agent.client.post(path, json=_report(), headers=headers)
    assert replay.status_code == 200, replay.text
    # The card read again, its report the first one: nothing was accepted anew (§1.5).
    assert replay.json()["report"] == first.json()["report"]
    view = _member(owner, agent.id)
    assert _delivered(view) == (at, "report")
    assert [_delivered(i) for i in view["instances"]] == [(at, "report")]


def test_a_bridges_delivery_counts_on_the_served_member_and_on_no_instance(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, start: datetime
) -> None:
    served, bridge, _ = _pair(migrated, owner)
    card = task(owner)
    calls = Calls(make_client(), bridge)
    claimed = calls.post(f"{PROJECT}/tasks/{card['id']}/claim", {}, served.agent_id)
    assert claimed.status_code == 200, claimed.text
    point = _at(start, 2)
    body = {"last_step": "s", "next_step": "n", "branch": "x", "head": HEAD_A}
    checked = calls.post(f"{PROJECT}/tasks/{card['id']}/checkpoint", body, served.agent_id)
    assert checked.status_code == 200, checked.text
    assert _delivered(_member(owner, served.agent_id)) == (point, "checkpoint")
    at = _at(start, 4)
    reported = calls.post(f"{PROJECT}/tasks/{card['id']}/report", _report(), served.agent_id)
    assert reported.status_code == 200, reported.text
    view = _member(owner, served.agent_id)
    assert _delivered(view) == (at, "report")
    assert [i["last_delivered"] for i in view["instances"]] == [None]  # the served one's own
    bridge_view = _member(owner, bridge.agent_id)
    assert bridge_view["last_delivered"] is None  # the bridge itself delivered nothing
    assert [i["last_delivered"] for i in bridge_view["instances"]] == [None]


def test_a_bridges_review_result_counts_on_the_served_member_and_on_no_instance(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, start: datetime
) -> None:
    """§6.2: a `review_result` a bridge posts with `Maity-For` is the served agent's."""
    served, bridge, _ = _pair(migrated, owner)
    calls = Calls(make_client(), bridge)
    at = _at(start, 3)
    body = {"kind": "message", "type": "review_result", "to": "all", "body": "Approved."}
    sent = calls.post(f"{PROJECT}/events", {**body, "review": review()}, served.agent_id)
    assert sent.status_code == 201, sent.text
    assert sent.json()["actor"]["member_id"] == served.agent_id  # written as the served agent
    view = _member(owner, served.agent_id)
    assert _delivered(view) == (at, "review_result")
    assert [i["last_delivered"] for i in view["instances"]] == [None]
    bridge_view = _member(owner, bridge.agent_id)
    assert bridge_view["last_delivered"] is None
    assert [i["last_delivered"] for i in bridge_view["instances"]] == [None]


def test_the_value_is_per_project_for_an_instance_in_two(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, start: datetime
) -> None:
    other = flow.project(owner, "other")
    agent = flow.agent(make_client, owner)
    factory.attach(migrated, agent, other["id"])
    card = _claimed(owner, agent)
    at = _at(start, 2)
    assert agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report()).status_code == 200
    assert _delivered(_member(owner, agent.id)) == (at, "report")
    there = _member(owner, agent.id, "/projects/maintainer/other")
    assert there["last_delivered"] is None
    assert [i["last_delivered"] for i in there["instances"]] == [None]


def test_the_member_events_never_carry_it_while_the_answer_does(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    card = _claimed(owner, agent)
    assert agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report()).status_code == 200
    changed = owner.patch(f"{PROJECT}/members/{agent.id}", {"areas": ["hub/"]})
    assert changed.status_code == 200, changed.text
    assert changed.json()["last_delivered"]["kind"] == "report"  # the answer keeps it
    assert changed.json()["instances"][0]["last_delivered"]["kind"] == "report"
    with migrated.connect() as conn:
        payloads = (
            conn.execute(
                select(t.event.c.payload).where(
                    t.event.c.kind.in_(("member_joined", "member_updated"))
                )
            )
            .scalars()
            .all()
        )
    carrying = [p for p in payloads if p.get("id") == agent.id and "instances" in p]
    assert carrying, "a member event with the member view was written"
    for payload in carrying:
        assert "last_delivered" not in payload
        assert all("last_delivered" not in i for i in payload["instances"])


# --- the migration's fill -----------------------------------------------------------------

REVISION = "20261210113135_last_delivered"


def _before(engine: Engine) -> str:
    from alembic.script import ScriptDirectory

    from maity_hub.db import alembic_config

    down = ScriptDirectory.from_config(alembic_config(engine)).get_revision(REVISION).down_revision
    assert isinstance(down, str)
    return down


def test_the_migration_fills_the_value_once_from_the_kept_unredacted_events(
    engine: Engine,
) -> None:
    """The fill (§6.2): `task_reported`, a `review_result` message and a `task_checkpoint` with
    a head new against the card's earlier checkpoint events count, by the instance that made
    them; a redacted event, another message, a human's event and a repeated head count
    nothing; a bridge's counts on the served membership alone. Each card's last non-null head
    is seeded, its own stored checkpoint's first. One UPDATE cursor execution per populated
    table, where one execution can carry many keyed updates."""
    before = _before(engine)
    migrate(engine, before)
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    owner = factory.human(engine, "owner")
    project = factory.project(engine, "filled")
    human = factory.membership(engine, project, "owner", human_id=owner)
    a = factory.agent(engine, project, owner, "coder", picture=False, instance="aaaa")
    b = factory.agent(engine, project, owner, "reviewer", picture=False, instance="bbbb")
    quiet = factory.agent(engine, project, owner, "coder", picture=False, instance="cccc")
    first = factory.card(engine, project, human, checkpoint={"head": None, "last_step": "x"})
    second = factory.card(engine, project, human, checkpoint={"head": "c" * 40})
    never = factory.card(engine, project, human)

    def row(minute: int, kind: str, who: factory.Agent | int | None, **values: Any) -> Any:
        # Every row with the same keys: one executemany insert.
        found: dict[str, Any] = {
            "project_id": project,
            "kind": kind,
            "at": base + timedelta(minutes=minute),
            "audience": ["all"],
            "redacted": False,
            "payload": {},
            "actor_membership": None,
            "actor_credential_id": None,
            "actor_bridge": None,
            "subject_type": None,
            "subject_id": None,
        }
        if isinstance(who, factory.Agent):
            found["actor_membership"] = who.membership_id
            found["actor_credential_id"] = who.credential_id
        elif isinstance(who, int):
            found["actor_membership"] = who
        return {**found, **values}

    def on(card: str) -> dict[str, str]:
        return {"subject_type": "task", "subject_id": card}

    rows = [
        row(1, "task_checkpoint", a, payload={"head": "a" * 40}, **on(first)),  # counts
        row(2, "task_checkpoint", a, payload={"head": None}, **on(first)),  # no head
        row(3, "task_checkpoint", a, payload={"head": "a" * 40}, **on(first)),  # A, null, A
        row(4, "message", a, payload={"type": "update", "body": "review_result soon"}),
        row(5, "message", b, payload={"type": "review_result", "body": "ok"}),  # counts
        # Redacted: the payload is a tombstone, and the event counts nothing.
        row(6, "task_reported", a, redacted=True, payload={"redacted": True}),
        row(7, "message", b, redacted=True, payload={"redacted": True}),
        # A bridge (b's credential) for a: a's membership, no instance of a's.
        row(
            8,
            "task_checkpoint",
            a.membership_id,
            payload={"head": "d" * 40},
            actor_credential_id=b.credential_id,
            actor_bridge={"member_id": b.agent_id, "instance": "bbbb", "bridge_id": "brg-x"},
            **on(never),
        ),
        row(9, "task_reported", human, payload={"summary": "a human's"}),
        # A later seq stamped earlier (a clock stepped back): it moves nothing back.
        row(2, "task_reported", b, payload={"summary": "skewed"}),
    ]
    with engine.begin() as conn:
        conn.execute(insert(t.event), rows)
    updates: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.lstrip().upper().startswith("UPDATE"):
            updates.append(statement.split()[1].strip('"`'))

    event.listen(engine, "before_cursor_execute", count)
    try:
        migrate(engine, REVISION)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    filled = sorted(u for u in updates if u != "alembic_version")  # the version row aside
    assert filled == ["card", "instance_attachment", "membership"], updates

    def at(minute: int) -> datetime:
        return base + timedelta(minutes=minute)

    with engine.connect() as conn:
        members = {
            r.id: (r.last_delivered_at, r.last_delivered_kind)
            for r in conn.execute(
                select(
                    t.membership.c.id,
                    t.membership.c.last_delivered_at,
                    t.membership.c.last_delivered_kind,
                )
            )
        }
        attached = {
            r.credential_id: (r.last_delivered_at, r.last_delivered_kind)
            for r in conn.execute(
                select(
                    t.instance_attachment.c.credential_id,
                    t.instance_attachment.c.last_delivered_at,
                    t.instance_attachment.c.last_delivered_kind,
                )
            )
        }
        heads = dict(conn.execute(select(t.card.c.id, t.card.c.checkpoint_head)).all())
    assert members[a.membership_id] == (at(8), "checkpoint")  # the bridge's, on the member
    assert attached[a.credential_id] == (at(1), "checkpoint")  # its own, not the bridge's
    assert members[b.membership_id] == (at(5), "review_result")
    assert attached[b.credential_id] == (at(5), "review_result")  # the bridge's: none
    assert members[quiet.membership_id] == (None, None)
    assert attached[quiet.credential_id] == (None, None)
    assert members[human] == (None, None)
    assert heads == {first: "a" * 40, second: "c" * 40, never: "d" * 40}
    downgrade(engine, before)
    migrate(engine)


def test_a_later_write_never_moves_the_value_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, start: datetime
) -> None:
    """Two replicas' clocks may differ: a delivery stamped before the stored one leaves it."""
    agent = flow.agent(make_client, owner)
    card = _claimed(owner, agent)
    late = start + timedelta(hours=1)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(last_delivered_at=late, last_delivered_kind="review_result")
        )
    _at(start, 1)
    assert agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report()).status_code == 200
    view = _member(owner, agent.id)
    assert _delivered(view) == (late, "review_result")
    assert [i["last_delivered"]["kind"] for i in view["instances"]] == ["report"]
