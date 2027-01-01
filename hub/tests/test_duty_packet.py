"""The resume packet's `duties` (docs/api.md §21.5): always present, `due` and `next` from the
member's own duties, a long `body` cut at 1 KiB, and three empty lists for `outside`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import Engine

from maity_hub import clock
from maity_hub.duties import packet, worker
from tests import flow
from tests.conftest import ClientFactory
from tests.test_duties import body, create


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


def duties_of(agent: flow.Agent) -> dict[str, list[dict[str, object]]]:
    answer = agent.resume()
    assert answer.status_code == 200, answer.text
    found: dict[str, list[dict[str, object]]] = answer.json()["duties"]
    return found


def test_the_packet_has_three_empty_lists_without_duties(agent: flow.Agent) -> None:
    assert duties_of(agent) == {"due": [], "offered": [], "next": []}


def test_the_packet_lists_the_due_occurrence_and_the_next_due_times(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    start = now[0]
    long_body = "x" * 2000
    duty = create(owner, body(agent.id, now, body=long_body)).json()
    upcoming = duties_of(agent)["next"]
    assert [entry["due_at"] for entry in upcoming] == [
        clock.rfc3339(start + timedelta(hours=1, days=day)) for day in range(3)
    ]
    assert upcoming[0]["duty_id"] == duty["id"]
    assert upcoming[0]["created_by"] == owner.id
    now[0] = start + timedelta(hours=1)
    worker.sweep(migrated)
    shown = duties_of(agent)
    [due] = shown["due"]
    assert due["duty_id"] == duty["id"]
    assert due["attempt"] == 0
    assert due["body"] == "x" * 1024
    assert due["body_truncated"] is True
    assert due["cover"] is None
    assert shown["offered"] == []


@pytest.mark.parametrize("trust", ["outside", "guest"])
def test_an_outside_or_guest_agent_reads_three_empty_lists(trust: str) -> None:
    reader = SimpleNamespace(trust=trust, kind="agent")
    assert packet.block(None, reader) == {"due": [], "offered": [], "next": []}  # type: ignore[arg-type]


def test_next_merges_the_earliest_due_times_of_several_duties(
    owner: flow.Human, agent: flow.Agent, now: list[datetime]
) -> None:
    start = now[0]
    for minutes in (90, 60, 120, 150):
        at = (start + timedelta(minutes=minutes)).strftime("%H:%M")
        schedule = {"recurrence": {"freq": "daily"}, "times": [at], "timezone": "UTC"}
        assert create(owner, body(agent.id, now, schedule=schedule)).status_code == 201
    upcoming = duties_of(agent)["next"]
    assert [entry["due_at"] for entry in upcoming] == [
        clock.rfc3339(start + timedelta(minutes=m)) for m in (60, 90, 120)
    ]


def test_a_closed_project_lists_no_next_due_time(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    from sqlalchemy import update

    from maity_hub import tables as t

    create(owner, body(agent.id, now))
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    assert duties_of(agent)["next"] == []


def test_the_packet_lists_offered_role_occurrences_and_next_role_due_times(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    peer = flow.agent(
        make_client, owner, agent={"handle": "peer", "display_name": "peer"}, role="coder"
    )
    agent.resume()
    peer.resume()
    due_at = now[0] + timedelta(hours=1)
    made = create(
        owner,
        body(
            agent.id,
            now,
            owner="role:coder",
            title="Triage queue",
            body="x" * 1500,
            schedule={"at": clock.rfc3339(due_at)},
        ),
    )
    assert made.status_code == 201, made.text
    duty = made.json()

    # Before due_at, the role duty appears in `next`.
    before = duties_of(agent)
    assert before["offered"] == []
    assert [n["duty_id"] for n in before["next"]] == [duty["id"]]

    # Once due, both available developers see it in `offered`, with body cut at 1 KiB.
    now[0] = due_at
    worker.sweep(migrated)
    offered = duties_of(agent)["offered"]
    assert len(offered) == 1
    assert offered[0]["duty_id"] == duty["id"]
    assert offered[0]["role"] == "coder"
    assert offered[0]["body_truncated"] is True
    assert len(str(offered[0]["body"]).encode()) == 1024

    # Once peer takes it, agent's `offered` is empty and peer's `due` holds it.
    occ_id = offered[0]["occurrence"]
    assert (
        peer.post(f"/projects/maintainer/maity/duty-occurrences/{occ_id}/take").status_code == 200
    )
    assert duties_of(agent)["offered"] == []
    assert [d["occurrence"] for d in duties_of(peer)["due"]] == [occ_id]
