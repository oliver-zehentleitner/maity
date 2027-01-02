"""Regressions of calendar C3a (docs/api.md §21): available cover substitutes, bridged take,
consent of a suspended asker, and the end of a cover."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, namespace
from maity_hub import tables as t
from maity_hub.duties import worker
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_duties import BASE, body, create, kinds
from tests.test_duty_worker import at, member_row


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


def _coder(make_client: ClientFactory, owner: flow.Human, handle: str) -> flow.Agent:
    return flow.agent(
        make_client, owner, agent={"handle": handle, "display_name": handle}, role="coder"
    )


def _patch(owner: flow.Human, member: str, values: dict[str, Any]) -> None:
    answer = owner.patch(f"{BASE}/members/{member}", values)
    assert answer.status_code == 200, answer.text


def _start_cover(owner: flow.Human, agent: flow.Agent, substitutes: list[str]) -> None:
    _patch(
        owner,
        agent.id,
        {
            "availability_policy": {
                "on_unavailable": "substitute",
                "substitutes": substitutes,
                "grace_minutes": 0,
            }
        },
    )
    _patch(owner, agent.id, {"paused": {"reason": "away"}})


def _open_one(
    owner: flow.Human,
    agent: flow.Agent,
    engine: Engine,
    now: list[datetime],
    **fields: Any,
) -> dict[str, Any]:
    made = create(
        owner,
        body(
            agent.id, now, schedule={"at": clock.rfc3339(now[0] + timedelta(minutes=20))}, **fields
        ),
    )
    assert made.status_code == 201, made.text
    at(now, timedelta(minutes=20), engine)
    [occ] = owner.get(f"{BASE}/duties/{made.json()['id']}/occurrences").json()["items"]
    return dict(occ)


@pytest.mark.parametrize("second_available", [True, False])
def test_a_paused_primary_substitute_gets_no_new_occurrence(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    second_available: bool,
) -> None:
    first = _coder(make_client, owner, "first")
    second = _coder(make_client, owner, "second")
    for a in (agent, first, second):
        a.resume()
    _start_cover(owner, agent, [first.id, second.id])
    assert member_row(migrated, agent.id).cover_by == member_row(migrated, first.id).id

    _patch(owner, first.id, {"paused": {"reason": "away"}})
    if not second_available:
        _patch(owner, second.id, {"paused": {"reason": "away"}})
    occ = _open_one(owner, agent, migrated, now)
    assert member_row(migrated, agent.id).cover_state == "covered"
    if second_available:
        assert occ["holder"]["member_id"] == second.id
        assert occ["cover"]["by"] == second.id
    else:
        assert occ["holder"]["member_id"] == agent.id
        assert occ["cover"] is None


def test_a_new_occurrence_goes_to_the_first_available_entry_of_the_cover_order(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    first = _coder(make_client, owner, "first")
    second = _coder(make_client, owner, "second")
    # The cover starts with the first entry paused, so the second one holds it.
    agent.resume()
    second.resume()
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == first.id)
            .values(paused_since=now[0], paused_by=owner.id)
        )
    _start_cover(owner, agent, [first.id, second.id])
    assert member_row(migrated, agent.id).cover_by == member_row(migrated, second.id).id

    _patch(owner, first.id, {"paused": None})
    first.resume()
    second.resume()
    occ = _open_one(owner, agent, migrated, now)
    assert occ["holder"]["member_id"] == first.id


@pytest.mark.parametrize("bridged", [True, False])
def test_take_records_only_the_takers_own_instance(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    bridged: bool,
) -> None:
    bridge = _coder(make_client, owner, "bridge")
    peer = _coder(make_client, owner, "peer")
    assert bridge.instance and bridge.instance != agent.instance
    made_bridge = owner.post(
        f"{BASE}/members/{agent.id}/bridges",
        {"bridge": bridge.id, "purpose": "report duties"},
    )
    assert made_bridge.status_code == 201, made_bridge.text
    agent.resume()
    peer.resume()
    made = create(
        owner,
        body(
            agent.id,
            now,
            owner="role:coder",
            title="Check queue",
            escalate_to=owner.id,
            remind_minutes=15,
            escalate_after=1,
        ),
    )
    assert made.status_code == 201, made.text
    at(now, timedelta(minutes=60), migrated)
    [occ] = owner.get(f"{BASE}/duty-occurrences").json()["items"]
    path = f"{BASE}/duty-occurrences/{occ['id']}/take"
    if bridged:
        taken = bridge.client.post(
            f"/api/v1{path}",
            headers=(bridge.auth | bridge.key()) | {"Maity-For": agent.id},
        )
    else:
        taken = agent.post(path)
    assert taken.status_code == 200, taken.text
    expected = {"member_id": agent.id, "instance": None if bridged else agent.instance}
    assert taken.json()["holder"] == expected
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.duty_occurrence).where(t.duty_occurrence.c.id == occ["id"])
        ).one()
    assert row.holder_instance == expected["instance"]
    [event] = kinds(migrated, "duty_taken")
    assert event.payload["holder"] == expected

    lost = peer.post(path)
    assert lost.status_code == 409, lost.text
    assert lost.json()["error"]["details"]["holder"] == expected

    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(paused_since=now[0], paused_by=owner.id)
        )
    worker.sweep(migrated)
    [escalated] = kinds(migrated, "duty_escalated")
    assert escalated.payload["holder"] == expected
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.duty_occurrence).where(t.duty_occurrence.c.id == occ["id"])
        ).one()
        title = conn.execute(
            select(t.request.c.title).where(t.request.c.id == row.request_id)
        ).scalar_one()
        project = conn.execute(select(t.project.c.id)).scalar_one()
        full = namespace.full_names(conn, [project])[project]
    shown = agent.get(f"{BASE}/members/{agent.id}").json()["handle"]
    suffix = "" if bridged else f"#{agent.instance}"
    assert title == f"{shown}{suffix} has not confirmed a duty in {full}"
    if bridged:
        assert bridge.instance not in title


@pytest.mark.parametrize("asker_kind", ["human", "agent"])
@pytest.mark.parametrize("op", ["create", "update"])
def test_go_is_refused_when_the_askers_account_is_suspended(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    asker_kind: str,
    op: str,
) -> None:
    admin = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(
        migrated,
        project_id,
        "admin" if asker_kind == "human" else "owner",
        human_id=admin.id,
        last_seen_at=clock.now(),
    )
    asker: Any = admin
    if asker_kind == "agent":
        asker = flow.agent(
            make_client,
            admin,
            agent={"handle": "bossbot", "display_name": "bossbot"},
            trust="admin",
            role="coder",
        )
    if op == "create":
        pending = create(asker, body(agent.id, now))
    else:
        duty = create(owner, body(agent.id, now)).json()
        pending = asker.patch(
            f"{BASE}/duties/{duty['id']}",
            {"remind_minutes": 60, "reason": "slower", "base_version": duty["version"]},
        )
    assert pending.status_code == 202, pending.text
    request_id = pending.json()["id"]
    before = owner.get(f"{BASE}/duties").json()["items"]
    changes = len(kinds(migrated, "duty_changed"))

    with migrated.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == admin.id).values(suspended_at=clock.now())
        )
    refused = owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "asker_not_allowed"
    assert owner.get(f"{BASE}/duties").json()["items"] == before
    assert len(kinds(migrated, "duty_changed")) == changes
    with migrated.begin() as conn:
        status = conn.execute(
            select(t.request.c.status).where(t.request.c.id == request_id)
        ).scalar_one()
        assert status == "open"
        conn.execute(update(t.human).where(t.human.c.id == admin.id).values(suspended_at=None))

    accepted = owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert accepted.status_code == 200, accepted.text
    assert len(kinds(migrated, "duty_changed")) == changes + 1


@pytest.mark.parametrize("ending", ["done", "skip"])
def test_cover_end_tells_a_duty_substitute_whose_occurrences_closed(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    ending: str,
) -> None:
    sub = _coder(make_client, owner, "sub")
    agent.resume()
    sub.resume()
    initial = create(owner, body(agent.id, now)).json()
    at(now, timedelta(minutes=60), migrated)
    sub.resume()
    [first_occ] = owner.get(f"{BASE}/duties/{initial['id']}/occurrences").json()["items"]

    # The human starts the cover but holds no duty; the agent holds both duties.
    asker = _coder(make_client, owner, "asker")
    request = asker.post(
        f"{BASE}/requests", {"class": "decision", "title": "A decision", "to": agent.id}
    )
    assert request.status_code == 201, request.text
    owner.get("/me")
    _start_cover(owner, agent, [owner.id, sub.id])
    started = {e.payload["substitute_id"] for e in kinds(migrated, "cover_started")}
    assert sub.id in started
    second = _open_one(owner, agent, migrated, now)
    assert second["holder"]["member_id"] == sub.id
    payload = {"note": "finished"} if ending == "done" else {"reason": "not needed"}
    closed = sub.post(f"{BASE}/duty-occurrences/{first_occ['id']}/{ending}", payload)
    assert closed.status_code == 200, closed.text
    closed = sub.post(f"{BASE}/duty-occurrences/{second['id']}/{ending}", payload)
    assert closed.status_code == 200, closed.text

    _patch(owner, agent.id, {"paused": None})
    agent.resume()
    events = kinds(migrated, "cover_ended")
    ended = {e.payload["substitute_id"]: e.payload for e in events}
    assert len(events) == 2
    assert set(ended) == {owner.id, sub.id}
    assert ended[owner.id]["returned"] == [request.json()["id"]]
    assert ended[sub.id]["kept"] == []
    assert ended[sub.id]["returned"] == []
