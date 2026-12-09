"""docs/api.md §15.14, "Flapping": six restarts of one placement within an hour set
`health.flapping`; a human, or an agent with trust `admin` or `owner`, clears it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, insert, select, update

from maity_hub import clock, events
from maity_hub import placements as pl
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_placements import Setup, allow_instances, get, placed, report, runner_view
from tests.test_placements import setup as setup  # noqa: F401  (the fixture)
from tests.test_runner_stream import attach, hello, member, stream
from tests.test_runners import paired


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


def updates_since(s: Setup, cursor: Any) -> int:
    """The `placement_updated` events the runner's stream carries after `cursor`."""
    items = stream(s.client, s.runner, f"after={cursor}").json()["items"]
    return sum(1 for e in items if e["kind"] == "placement_updated")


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
    cursor = stream(setup.client, setup.runner, "after=latest").json()["cursor"]
    runner.exit_and_start()
    assert updates_since(setup, cursor) == 1  # the runner learns of the flag
    view = get(setup, body["id"])
    assert view["health"]["flapping"] is True
    assert view["health"]["flapping_since"] == clock.rfc3339(now[0])
    assert runner_view(setup, body["id"])["health"] == {
        "flapping": True,
        "settings": view["health"]["settings"],
    }
    cursor = stream(setup.client, setup.runner, "after=latest").json()["cursor"]
    runner.exit_and_start()  # the flag stays, and so does its time
    assert get(setup, body["id"])["health"]["flapping_since"] == clock.rfc3339(now[0])
    assert updates_since(setup, cursor) == 0  # and is not announced again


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


def test_a_restart_counts_and_an_agents_is_refused_while_flapping(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    ops = flow.agent(make_client, setup.owner, role="ops")  # trust `member`
    for _ in range(5):
        restart(ops, body["id"])
    assert not flapping(setup, body["id"])
    restart(ops, body["id"])
    assert flapping(setup, body["id"])
    refused = ops.post(f"/projects/maintainer/maity/placements/{body['id']}/restart")
    assert_flapping(refused, now[0])
    assert get(setup, body["id"])["generation"] == body["generation"] + 6  # nothing restarted
    assert flapping(setup, body["id"])


def assert_flapping(response: Any, since: datetime) -> None:
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert (error["code"], error["details"]) == (
        "placement_flapping",
        {"flapping_since": clock.rfc3339(since)},
    )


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
    # Proposed before the flag: a proposal while flapping is refused (below).
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    ops = flow.agent(make_client, setup.owner, role="ops")
    proposed = ops.patch(path, {"model": "opus", "reason": "smarter"})
    assert proposed.status_code == 200, proposed.text
    request_id = proposed.json()["approval"]["request_id"]
    flapped(setup, Runner(setup, body))
    answered = setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text
    after = get(setup, body["id"])
    assert (after["model"], after["health"]["flapping"]) == ("opus", False)


def test_a_runner_owners_go_from_outside_the_project_clears(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    # The runner's owner answers its placement's consent member or not (§15.6); their go on
    # a proposed change of spec clears as their restart does (§15.14, review of PR 2550).
    other = member(make_client, setup.engine, "admin")
    theirs = flow.agent(make_client, other, role="member")
    allow_instances(setup.engine, theirs.id, 2)
    their_ops = flow.agent(make_client, other, role="ops")
    their_runner = paired(make_client, other)
    assert attach(other, their_runner).status_code in (200, 201)
    assert hello(make_client(), their_runner).status_code == 200
    created = other.post(
        "/projects/maintainer/maity/placements",
        {"agent": {"id": theirs.id}, "runner": their_runner.id, "harness": "claude-code"},
    )
    assert created.status_code == 201, created.text
    placement_id = created.json()["id"]
    path = f"/projects/maintainer/maity/placements/{placement_id}"
    proposed = their_ops.patch(path, {"model": "opus", "reason": "smarter"})
    assert proposed.status_code == 200, proposed.text
    request_id = proposed.json()["approval"]["request_id"]
    with setup.engine.begin() as conn:  # six restarts within the hour, as reported
        for _ in range(6):
            conn.execute(
                insert(t.placement_restart).values(
                    placement_id=placement_id, at=now[0], source="runner"
                )
            )
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == placement_id)
            .values(flapping_since=now[0])
        )
    with setup.engine.begin() as conn:  # they leave the project; their runner stays attached
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == other.id).values(active=None)
        )
        before = conn.execute(select(func.max(t.event.c.seq))).scalar_one()
    answered = other.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text
    after = get(setup, placement_id)
    assert (after["model"], after["health"]["flapping"]) == ("opus", False)
    e = t.event.c
    with setup.engine.connect() as conn:
        assert not conn.execute(
            select(t.placement_restart).where(t.placement_restart.c.placement_id == placement_id)
        ).first()
        actors = conn.execute(
            select(e.actor_human_id, e.actor_membership).where(
                e.kind == "placement_updated", e.seq > before
            )
        ).all()
    assert [tuple(a) for a in actors] == [(other.id, None)]


def _membership_id(s: Setup, agent: flow.Agent, slug: str) -> int:
    with s.engine.connect() as conn:
        return int(
            conn.execute(
                select(t.membership.c.id)
                .join(t.project, t.project.c.id == t.membership.c.project_id)
                .where(t.membership.c.agent_id == agent.id, t.project.c.slug == slug)
            ).scalar_one()
        )


@pytest.mark.parametrize("case", ["another_project", "inactive", "bridged"])
def test_an_admins_membership_clears_only_active_in_the_project_and_unbridged(
    setup: Setup, make_client: ClientFactory, case: str
) -> None:
    body = placed(setup)
    flow.project(setup.owner, "elsewhere")
    slug = "elsewhere" if case == "another_project" else "maity"
    admin = flow.agent(make_client, setup.owner, slug, role="admin")
    membership_id = _membership_id(setup, admin, slug)
    bridge = {"member_id": "x", "instance": None, "bridge_id": "brg-x"}
    actor = events.Actor(membership_id, bridge=bridge if case == "bridged" else None)
    with setup.engine.begin() as conn:
        placement = pl.row(conn, body["id"])
        assert pl.clears_flapping(conn, placement, events.Actor(membership_id)) is (
            case != "another_project"
        )
        if case == "inactive":
            conn.execute(
                update(t.membership).where(t.membership.c.id == membership_id).values(active=None)
            )
        assert pl.clears_flapping(conn, placement, actor) is False


@pytest.mark.parametrize("spawn_requests", ["consent", "direct"])
def test_an_agents_change_of_spec_is_refused_proposed_or_direct(
    setup: Setup, now: list[datetime], make_client: ClientFactory, spawn_requests: str
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    setup.owner.patch(
        "/projects/maintainer/maity",
        {"policy": {"spawn_requests": spawn_requests}, "reason": "go"},
    )
    ops = flow.agent(make_client, setup.owner, role="ops")
    with_retention = {"model": "opus", "workspace_retention": "24h", "reason": "smarter"}
    for change in ({"model": "opus", "reason": "smarter"}, with_retention):
        assert_flapping(ops.patch(path, change), now[0])
    after = get(setup, body["id"])
    assert (after["model"], after["approval"]["request_id"]) == (body["model"], None)
    assert after["workspace_retention"] == body["workspace_retention"]


def test_retention_and_desired_alone_are_not_refused(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    # §15.6: a change of anything but `desired` and `workspace_retention` is the spec's.
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    ops = flow.agent(make_client, setup.owner, role="ops")
    for change in ({"workspace_retention": "24h"}, {"desired": "stopped"}, {"desired": "running"}):
        answered = ops.patch(path, change)
        assert answered.status_code == 200, answered.text
    assert get(setup, body["id"])["workspace_retention"] == "24h"
    assert flapping(setup, body["id"])  # neither clears


@pytest.mark.parametrize("trust", ["admin", "owner"])
def test_an_admin_or_owner_agents_change_of_spec_is_taken_and_clears(
    setup: Setup, now: list[datetime], make_client: ClientFactory, trust: str
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "direct"}, "reason": "go"}
    )
    lead = flow.agent(make_client, setup.owner, role="admin")
    if trust == "owner":
        make_trust_owner(setup, lead)
    changed = lead.patch(path, {"model": "opus", "reason": "smarter"})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["model"], changed.json()["health"]["flapping"]) == ("opus", False)


def _flapping_events(s: Setup) -> list[Any]:
    e = t.event.c
    with s.engine.connect() as conn:
        return list(
            conn.execute(
                select(e.audience, e.payload, e.actor_membership)
                .where(e.kind == "placement_flapping")
                .order_by(e.seq)
            ).all()
        )


def _flapping_requests(s: Setup) -> list[Any]:
    r = t.request.c
    with s.engine.connect() as conn:
        return list(
            conn.execute(
                select(r.id, r.title, r.summary, r.status, r.to_human, r.withdraw_reason)
                .where(r.title.like("% keeps restarting"))
                .order_by(r.created_at)
            ).all()
        )


def test_the_flag_emits_placement_flapping_once_and_files_one_request(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    for _ in range(4):
        runner.exit_and_start(reason="hung", detail="idle")
    runner.exit_and_start(reason="network")  # kept, not counted, not named
    runner.exit_and_start(reason="updated")
    restart(flow.agent(make_client, setup.owner, role="ops"), body["id"])  # the sixth
    runner.generation(body["generation"] + 1)
    runner.exit_and_start()  # flapping already: nothing new
    [event] = _flapping_events(setup)
    assert set(event.audience) == {
        f"runner:{setup.runner.id}",
        f"member:{setup.agent.id}",
        f"member:{setup.owner.id}",
    }
    assert event.payload == {
        "placement_id": body["id"],
        "flapping_since": clock.rfc3339(now[0]),
        "reasons": ["hung", "hung", "hung", "hung", "updated", "restart"],
    }
    assert event.actor_membership is None  # the hub's own
    [request] = _flapping_requests(setup)
    assert request.status == "open" and request.to_human == setup.owner.id
    handle, name = body["agent"]["handle"], body["runner"]["name"]
    assert request.title == f"{handle} on {name} keeps restarting"
    assert request.summary == (
        f"Placement {body['id']} on runner {name} restarted 6 times within an hour;"
        " last reasons: hung, hung, hung, hung, updated, restart."
    )
    with setup.engine.connect() as conn:
        assert pl.row(conn, body["id"]).flapping_request_id == request.id


@pytest.mark.parametrize("how", ["cleared", "stopped", "closed"])
def test_the_request_is_withdrawn_on_clear_stop_and_close(
    setup: Setup, now: list[datetime], how: str
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    if how == "cleared":
        restart(setup.owner, body["id"])
    elif how == "stopped":
        assert setup.owner.patch(path, {"desired": "stopped"}).status_code == 200
    else:
        assert setup.owner.delete(path).status_code == 200
    [request] = _flapping_requests(setup)
    assert request.status == "withdrawn", how
    if how != "closed":
        assert flapping(setup, body["id"]) is (how == "stopped")  # a stop keeps the flag
    with setup.engine.connect() as conn:
        assert pl.row(conn, body["id"]).flapping_request_id is None


def _withdrawn_events(s: Setup, request_id: str) -> int:
    e = t.event.c
    with s.engine.connect() as conn:
        return int(
            conn.execute(
                select(func.count()).where(
                    e.kind == "request_withdrawn", e.subject_id == request_id
                )
            ).scalar_one()
        )


def test_a_repeated_stop_withdraws_once_and_leaves_nothing_open(
    setup: Setup, now: list[datetime]
) -> None:
    # The second stop returns before any withdrawal (`set_desired`): nothing is left to do.
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    for _ in range(2):
        stopped = setup.owner.patch(path, {"desired": "stopped"})
        assert stopped.status_code == 200, stopped.text
    [request] = _flapping_requests(setup)
    assert request.status == "withdrawn"
    assert _withdrawn_events(setup, request.id) == 1
    with setup.engine.connect() as conn:
        assert pl.row(conn, body["id"]).flapping_request_id is None
    assert flapping(setup, body["id"])


def _late_start(runner: Runner) -> None:
    """A start the runner reports after the hub asked it to stop: coalesced, no exit."""
    runner.restarts += 1
    runner.send(state="running")


@pytest.mark.parametrize("how", ["stopped", "closing"])
def test_a_late_sixth_start_after_a_stop_or_while_closing_files_no_request(
    setup: Setup, now: list[datetime], how: str
) -> None:
    # As for an outage (§15.7): a placement that is not to run has no owner to ask. The flag
    # and the event still come, as the starts were made.
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    runner = Runner(setup, body)
    for _ in range(5):
        runner.exit_and_start()
    if how == "stopped":
        assert setup.owner.patch(path, {"desired": "stopped"}).status_code == 200
    else:
        assert setup.owner.delete(path).status_code == 200
        with setup.engine.connect() as conn:
            assert pl.row(conn, body["id"]).closing is not None
    _late_start(runner)
    with setup.engine.connect() as conn:
        placement = pl.row(conn, body["id"])
    assert placement.flapping_since is not None
    assert placement.flapping_request_id is None
    assert _flapping_requests(setup) == []
    assert len(_flapping_events(setup)) == 1


def test_a_profile_awaiting_its_first_membership_gets_its_owners_request(
    setup: Setup, now: list[datetime]
) -> None:
    # The placement admits a profile that is no member yet (§15.6): it still has an owner.
    body = placed(setup)
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(membership_id=None, agent_id=setup.agent.id)
        )
    flapped(setup, Runner(setup, body))
    [request] = _flapping_requests(setup)
    assert (request.status, request.to_human) == ("open", setup.owner.id)
    handle, name = body["agent"]["handle"], body["runner"]["name"]
    assert request.title == f"{handle} on {name} keeps restarting"
    with setup.engine.connect() as conn:
        assert pl.row(conn, body["id"]).flapping_request_id == request.id
    assert (
        setup.owner.patch(
            f"/projects/maintainer/maity/placements/{body['id']}", {"desired": "stopped"}
        ).json()["desired"]
        == "stopped"
    )
    assert [r.status for r in _flapping_requests(setup)] == ["withdrawn"]


def test_the_runner_stream_carries_placement_flapping_with_no_runner_actor(
    setup: Setup, now: list[datetime]
) -> None:
    body = placed(setup)
    cursor = stream(setup.client, setup.runner, "after=latest").json()["cursor"]
    flapped(setup, Runner(setup, body))
    items = stream(setup.client, setup.runner, f"after={cursor}").json()["items"]
    [item] = [e for e in items if e["kind"] == "placement_flapping"]
    assert item["payload"]["placement_id"] == body["id"]
    assert item["payload"]["flapping_since"] == clock.rfc3339(now[0])
    e = t.event.c
    with setup.engine.connect() as conn:
        assert conn.execute(
            select(e.actor_runner_id, e.actor_membership).where(e.kind == "placement_flapping")
        ).one() == (None, None)


def test_a_start_with_no_reason_reads_unknown_in_the_summary(
    setup: Setup, now: list[datetime]
) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    runner.restarts = 6  # coalesced: the hub saw none of the exits
    runner.send(state="running")
    [event] = _flapping_events(setup)
    assert event.payload["reasons"] == [None] * 6
    [request] = _flapping_requests(setup)
    assert request.summary.endswith("last reasons: " + ", ".join(["unknown"] * 6) + ".")


@pytest.mark.parametrize("how", ["cleared", "stopped", "closed"])
def test_a_seen_request_stays_answered_on_clear_stop_and_close(
    setup: Setup, now: list[datetime], how: str
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    [request] = _flapping_requests(setup)
    seen = setup.owner.post(f"/requests/{request.id}/answer", {"reply_id": "seen"})
    assert seen.status_code == 200, seen.text
    assert flapping(setup, body["id"])  # seeing it is no clearing
    if how == "cleared":
        restart(setup.owner, body["id"])
    elif how == "stopped":
        assert setup.owner.patch(path, {"desired": "stopped"}).status_code == 200
    else:
        assert setup.owner.delete(path).status_code == 200
    [after] = _flapping_requests(setup)
    assert (after.status, after.withdraw_reason) == ("answered", None)
    assert _withdrawn_events(setup, request.id) == 0
    if how == "stopped":
        assert flapping(setup, body["id"])


def test_a_second_cycle_files_a_fresh_request(setup: Setup, now: list[datetime]) -> None:
    body = placed(setup)
    runner = Runner(setup, body)
    flapped(setup, runner)
    # The clock stands still, so both requests share one `created_at`: each is told by its id.
    [first] = _flapping_requests(setup)
    restarted = restart(setup.owner, body["id"])
    runner.generation(restarted["generation"])
    for _ in range(5):
        runner.exit_and_start()
    assert flapping(setup, body["id"])
    status = {r.id: r.status for r in _flapping_requests(setup)}
    [second_id] = set(status) - {first.id}
    assert (status[first.id], status[second_id]) == ("withdrawn", "open")
    assert len(_flapping_events(setup)) == 2
    with setup.engine.connect() as conn:
        assert pl.row(conn, body["id"]).flapping_request_id == second_id


def test_an_agents_reset_is_refused_while_flapping(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    flapped(setup, Runner(setup, body))
    ops = flow.agent(make_client, setup.owner, role="ops")
    refused = ops.post(
        f"/projects/maintainer/maity/placements/{body['id']}/restart", {"fresh_session": True}
    )
    assert_flapping(refused, now[0])
    after = get(setup, body["id"])
    assert after["generation"] == body["generation"]
    assert flapping(setup, body["id"])


def _code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_earlier_refusals_win_over_placement_flapping(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    change = {"model": "opus", "reason": "smarter"}
    # Its own agent, trust member, may not propose: `forbidden`.
    assert _code(setup.agent.patch(path, change)) == (403, "forbidden")
    assert _code(setup.agent.post(f"{path}/restart")) == (403, "forbidden")
    # An agent off the runner's side: `runner_owner_only`.
    other = member(make_client, setup.engine, "admin")
    their_ops = flow.agent(make_client, other, role="ops")
    for response in (their_ops.patch(path, change), their_ops.post(f"{path}/restart")):
        assert _code(response) == (403, "forbidden")
        assert response.json()["error"]["details"]["reason"] == "runner_owner_only"
    # A closing placement: `invalid_transition`.
    ops = flow.agent(make_client, setup.owner, role="ops")
    assert setup.owner.delete(path).status_code == 200
    assert _code(ops.patch(path, change)) == (409, "invalid_transition")
    assert _code(ops.post(f"{path}/restart")) == (409, "invalid_transition")


def test_proposals_off_refuses_a_change_before_placement_flapping(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    flapped(setup, Runner(setup, body))
    turned = setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "off"}, "reason": "go"}
    )
    assert turned.status_code == 200, turned.text
    ops = flow.agent(make_client, setup.owner, role="ops")
    assert _code(ops.patch(path, {"model": "opus", "reason": "smarter"})) == (403, "forbidden")
    # A restart is no proposal: `off` does not refuse it, the flag does.
    assert_flapping(ops.post(f"{path}/restart"), now[0])
    after = get(setup, body["id"])
    assert (after["model"], after["generation"]) == (body["model"], body["generation"])


def test_an_open_consent_answers_approval_pending_before_placement_flapping(
    setup: Setup, now: list[datetime], make_client: ClientFactory
) -> None:
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    ops = flow.agent(make_client, setup.owner, role="ops")
    proposed = ops.patch(path, {"model": "opus", "reason": "smarter"})
    assert proposed.status_code == 200, proposed.text
    request_id = proposed.json()["approval"]["request_id"]
    flapped(setup, Runner(setup, body))
    for response in (
        ops.patch(path, {"model": "sonnet", "reason": "cheaper"}),
        ops.post(f"{path}/restart"),
    ):
        assert _code(response) == (409, "approval_pending")
        assert response.json()["error"]["details"] == {"request": request_id}
    after = get(setup, body["id"])
    assert (after["model"], after["generation"]) == (body["model"], body["generation"])
    assert after["approval"]["request_id"] == request_id
