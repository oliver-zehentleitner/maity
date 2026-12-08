"""docs/api.md §15.14, "Flapping": six restarts of one placement within an hour set
`health.flapping`; a human, or an agent with trust `admin` or `owner`, clears it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import update

from maity_hub import clock
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_placements import Setup, get, placed, report, runner_view
from tests.test_placements import setup as setup  # noqa: F401  (the fixture)


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


class Runner:
    """The runner's side of one placement: its `seq`, generation and `restarts`."""

    def __init__(self, s: Setup, placement: dict[str, Any]) -> None:
        self.s, self.placement, self.seq, self.restarts = s, dict(placement), 0, 0

    def send(self, **body: Any) -> dict[str, Any]:
        self.seq += 1
        response = report(self.s, self.placement, self.seq, restarts=self.restarts, **body)
        assert response.status_code == 200, response.text
        found: dict[str, Any] = response.json()
        return found

    def exit_and_start(self, **exit: Any) -> None:
        """An exit, then the runner's start after it."""
        self.send(**{"state": "exited", **exit})
        self.restarts += 1
        self.send(state="starting")

    def generation(self, generation: int) -> None:
        self.placement["generation"], self.restarts = generation, 0


def flapping(s: Setup, placement_id: str) -> bool:
    health = get(s, placement_id)["health"]
    assert health["flapping"] is (health["flapping_since"] is not None)
    assert runner_view(s, placement_id)["health"]["flapping"] is health["flapping"]
    return bool(health["flapping"])


def restart(who: Any, placement_id: str) -> dict[str, Any]:
    response = who.post(f"/projects/maintainer/maity/placements/{placement_id}/restart")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def test_six_starts_after_exits_within_an_hour_set_flapping(
    setup: Setup, now: list[datetime]
) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    for _ in range(5):
        runner.exit_and_start()
    assert not flapping(setup, body["id"])
    now[0] += timedelta(minutes=10)
    runner.exit_and_start()
    view = get(setup, body["id"])
    assert view["health"]["flapping"] is True
    assert view["health"]["flapping_since"] == clock.rfc3339(now[0])
    assert runner_view(setup, body["id"])["health"] == {
        "flapping": True,
        "settings": view["health"]["settings"],
    }
    runner.exit_and_start()  # the flag stays, and so does its time
    assert get(setup, body["id"])["health"]["flapping_since"] == clock.rfc3339(now[0])


def test_only_the_last_hour_counts(setup: Setup, now: list[datetime]) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    for _ in range(5):
        runner.exit_and_start()
    now[0] += timedelta(minutes=61)
    runner.exit_and_start()
    assert not flapping(setup, body["id"])


def test_a_start_after_network_does_not_count(setup: Setup, now: list[datetime]) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    for _ in range(6):
        runner.exit_and_start(reason="network")
    assert not flapping(setup, body["id"])
    for _ in range(5):
        runner.exit_and_start()
    assert not flapping(setup, body["id"])
    runner.exit_and_start(reason="hung", detail="idle")
    assert flapping(setup, body["id"])


@pytest.mark.parametrize(
    "exit",
    [
        {"state": "rate_limited", "reason": "quota", "detail": "reset_unknown"},
        {"reason": "updated"},
    ],
)
def test_starts_after_a_limit_or_an_update_count(
    setup: Setup, now: list[datetime], exit: dict[str, Any]
) -> None:
    # Only `network` is exempt (§15.14, req-8epn4jg083hy).
    body = placed(setup)
    runner = Runner(setup, body)
    if exit.get("state") == "rate_limited":
        exit = {**exit, "retry_at": clock.rfc3339(now[0] + timedelta(minutes=15))}
    for _ in range(6):
        runner.exit_and_start(**exit)
    assert flapping(setup, body["id"])


def test_starts_the_hub_did_not_see_count_without_a_reason(
    setup: Setup, now: list[datetime]
) -> None:
    # Reports the runner coalesced: the exit before each start is unknown, so even after a
    # `network` exit the hub saw, a jump in `restarts` counts every start it makes.
    body = placed(setup)
    runner = Runner(setup, body)
    runner.send(state="exited", reason="network")
    runner.restarts = 6
    runner.send(state="running")
    assert flapping(setup, body["id"])


def test_a_new_generations_first_report_counts_its_restarts(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    for _ in range(2):
        runner.exit_and_start()
    ops = flow.agent(make_client, setup.owner, role="ops")  # trust `member`
    restart(ops, body["id"])  # the third
    runner.generation(2)
    runner.restarts = 3
    runner.send(state="running")
    assert flapping(setup, body["id"])


def test_a_restart_counts_and_an_agents_does_not_clear(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    ops = flow.agent(make_client, setup.owner, role="ops")
    for _ in range(5):
        restart(ops, body["id"])
    assert not flapping(setup, body["id"])
    restart(ops, body["id"])
    assert flapping(setup, body["id"])
    restart(ops, body["id"])
    assert flapping(setup, body["id"])


def flapped(s: Setup, runner: Runner) -> None:
    for _ in range(6):
        runner.exit_and_start()
    assert flapping(s, runner.placement["id"])


def make_trust_owner(s: Setup, agent: flow.Agent) -> None:
    with s.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="owner")
        )


@pytest.mark.parametrize("who", ["human", "admin_agent", "owner_agent"])
def test_a_restart_by_a_human_or_an_admin_clears_and_starts_a_new_window(
    setup: Setup, now: list[datetime], make_client: ClientFactory, who: str
) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    flapped(setup, runner)
    by: Any = setup.owner
    if who != "human":
        by = flow.agent(make_client, setup.owner, role="admin")
        if who == "owner_agent":
            make_trust_owner(setup, by)
    restarted = restart(by, body["id"])
    assert restarted["health"]["flapping"] is False
    assert restarted["health"]["flapping_since"] is None
    assert not flapping(setup, body["id"])
    # The clearing restart is the first of a new window: five more starts make six.
    runner.generation(restarted["generation"])
    for _ in range(4):
        runner.exit_and_start()
    assert not flapping(setup, body["id"])
    runner.exit_and_start()
    assert flapping(setup, body["id"])


def test_a_humans_change_of_spec_clears_and_a_stop_does_not(
    setup: Setup, now: list[datetime]
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    runner = Runner(setup, body)
    flapped(setup, runner)
    assert setup.owner.patch(path, {"desired": "stopped"}).status_code == 200
    assert setup.owner.patch(path, {"desired": "running"}).status_code == 200
    assert flapping(setup, body["id"])
    changed = setup.owner.patch(path, {"stop_grace_seconds": 60})
    assert changed.status_code == 200, changed.text
    assert changed.json()["health"]["flapping"] is False
    # A change of spec is no restart of its own: six starts make the next flag.
    runner.generation(changed.json()["generation"])
    for _ in range(5):
        runner.exit_and_start()
    assert not flapping(setup, body["id"])
    runner.exit_and_start()
    assert flapping(setup, body["id"])


def test_a_humans_go_on_a_proposed_change_clears(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    ops = flow.agent(make_client, setup.owner, role="ops")
    proposed = ops.patch(path, {"model": "opus", "reason": "smarter"})
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["health"]["flapping"] is True  # proposed, nothing changed yet
    request_id = proposed.json()["approval"]["request_id"]
    answered = setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text
    after = get(setup, body["id"])
    assert (after["model"], after["health"]["flapping"]) == ("opus", False)


def test_an_agents_direct_change_of_spec_does_not_clear(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "direct"}, "reason": "go"}
    )
    ops = flow.agent(make_client, setup.owner, role="ops")
    changed = ops.patch(path, {"model": "opus", "reason": "smarter"})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["model"], changed.json()["health"]["flapping"]) == ("opus", True)
