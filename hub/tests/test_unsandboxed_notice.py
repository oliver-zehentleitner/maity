"""docs/api.md §15.7, "The owner is told when an agent runs without its sandbox": one inbox
notice per unsandboxed episode, across generations, withdrawn when the episode ends, beside
the `sandbox_unavailable` security record (§18.1), also once per episode."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import tables as t
from maity_hub.notifications import security_events
from tests import flow
from tests.conftest import ClientFactory
from tests.test_placements import REPOSITORY, Setup, allow_instances, placed, report
from tests.test_runner_stream import CAPABILITIES, attach, hello
from tests.test_runners import paired
from tests.test_security_events import records_of

M = "/projects/maintainer/maity"
OFF = {"detail": "sandbox_unavailable"}


@pytest.fixture
def setup(make_client: ClientFactory, migrated: Engine) -> Setup:
    """As in test_placements: a project with a repository, an attached runner, an agent."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 2)  # the joined clone and a placement's (§15.5)
    return Setup(owner, runner, client, agent, migrated)


def notices(s: Setup) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = s.owner.get("/requests", params={"status": "all"}).json()["items"]
    return [r for r in found if r["filed_by"] == "hub" and "sandbox" in r["title"]]


def statuses(s: Setup) -> list[str]:
    return sorted(n["status"] for n in notices(s))


def records(s: Setup) -> list[dict[str, Any]]:
    return records_of(s.engine, s.owner.id, security_events.SANDBOX)


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response


def test_running_without_the_sandbox_files_one_notice_to_the_profiles_owner(
    setup: Setup,
) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    [notice] = notices(setup)
    handle, runner = body["agent"]["handle"], body["runner"]["name"]
    assert notice["title"] == f"{handle} on {runner} runs without its sandbox"
    assert notice["summary"].startswith(
        f"Placement {body['id']} on runner {runner} reported running without the harness's"
        " sandbox at "
    )
    assert notice["summary"].endswith(" (UTC).")
    assert (notice["class"], notice["status"], notice["personal"]) == ("info", "open", True)
    assert [o["id"] for o in notice["options"]] == ["seen"]
    assert notice["asked_by"]["member_id"] == setup.agent.id
    assert [r["generation"] for r in records(setup)] == [1]


def test_the_episode_spans_restarts_and_generations(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    ok(report(setup, body, 2, **OFF, since="2026-10-22T13:05:00Z"))
    ok(report(setup, body, 3, state="exited", reason="network"))  # not running: no end
    ok(report(setup, body, 4, **OFF, since="2026-10-22T13:10:00Z"))
    restarted = ok(setup.owner.post(f"{M}/placements/{body['id']}/restart")).json()
    assert restarted["generation"] == 2
    ok(report(setup, restarted, 5, **OFF, since="2026-10-22T13:20:00Z"))
    assert statuses(setup) == ["open"]
    assert [r["generation"] for r in records(setup)] == [1]


def test_running_with_the_sandbox_ends_the_episode_and_withdraws_the_notice(
    setup: Setup,
) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    ok(report(setup, body, 2, since="2026-10-22T13:05:00Z"))
    assert statuses(setup) == ["withdrawn"]
    ok(report(setup, body, 3, **OFF, since="2026-10-22T13:10:00Z"))  # a new episode
    assert statuses(setup) == ["open", "withdrawn"]
    assert [r["generation"] for r in records(setup)] == [1, 1]  # the records stay


def test_a_missing_keep_the_why_skill_runs_with_the_sandbox(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    ok(report(setup, body, 2, detail="keep_the_why_unavailable", since="2026-10-22T13:05:00Z"))
    assert statuses(setup) == ["withdrawn"]


def test_an_upgraded_placement_opens_its_episode_on_an_activity_only_report(
    setup: Setup,
) -> None:
    """A placement already running without its sandbox at the upgrade: its stored report is
    unsandboxed, its episode columns null (the migration backfills nothing). A busy agent then
    sends only activity-only reports, which write no event; the episode still opens."""
    body = placed(setup)
    ok(report(setup, body, 1, **OFF, last_activity_at="2026-10-22T13:01:00Z"))
    assert len(notices(setup)) == 1
    with setup.engine.begin() as conn:  # the row as the upgrade leaves it
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(unsandboxed_since=None, unsandboxed_request_id=None)
        )
    ok(report(setup, body, 2, **OFF, last_activity_at="2026-10-22T13:02:00Z"))
    assert statuses(setup) == ["open", "open"]  # the second is the upgraded row's episode
    assert len(records(setup)) == 2
    ok(report(setup, body, 3, **OFF, last_activity_at="2026-10-22T13:03:00Z"))
    assert len(notices(setup)) == 2  # open now: activity files nothing more


def test_running_with_the_sandbox_files_nothing(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1))
    assert notices(setup) == []
    assert records(setup) == []


def test_seen_closes_the_notice_not_the_episode(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    [notice] = notices(setup)
    ok(setup.owner.post(f"/requests/{notice['id']}/answer", {"reply_id": "seen"}))
    ok(report(setup, body, 2, **OFF, since="2026-10-22T13:05:00Z"))
    assert statuses(setup) == ["answered"]
    ok(report(setup, body, 3, since="2026-10-22T13:10:00Z"))
    assert statuses(setup) == ["answered"]  # an answered notice stays answered


def test_the_stop_ends_the_episode_once_carried_out(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    stopped = ok(setup.owner.patch(f"{M}/placements/{body['id']}", {"desired": "stopped"}))
    assert statuses(setup) == ["open"]  # still running until the runner reports the stop
    ok(report(setup, stopped.json(), 2, state="stopped"))
    assert statuses(setup) == ["withdrawn"]


def test_a_delete_ends_the_episode(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    setup.owner.delete(f"{M}/placements/{body['id']}")
    assert statuses(setup) == ["withdrawn"]


@pytest.mark.parametrize("activity_only", [False, True])
def test_a_report_in_flight_after_a_delete_opens_no_second_episode(
    setup: Setup, activity_only: bool
) -> None:
    """The delete ends the episode at once, while the runner has not seen the stop yet: a
    `running` report still on its way, a new state or only advancing activity, files no
    second notice and writes no second record."""
    body = placed(setup)
    ok(report(setup, body, 1, **OFF, last_activity_at="2026-10-22T13:01:00Z"))
    setup.owner.delete(f"{M}/placements/{body['id']}")
    assert statuses(setup) == ["withdrawn"]
    late = (
        {"last_activity_at": "2026-10-22T13:02:00Z"}
        if activity_only
        else {"since": "2026-10-22T13:05:00Z"}
    )
    ok(report(setup, body, 2, **OFF, **late))
    assert statuses(setup) == ["withdrawn"]
    assert len(records(setup)) == 1


def test_a_report_in_flight_after_an_archive_opens_no_second_episode(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    setup.owner.patch(M, {"state": "archived", "reason": "done"})
    ok(report(setup, body, 2, **OFF, since="2026-10-22T13:05:00Z"))
    assert statuses(setup) == ["withdrawn"]
    assert len(records(setup)) == 1


def test_archiving_the_project_ends_the_episode(setup: Setup) -> None:
    body = placed(setup)
    ok(report(setup, body, 1, **OFF))
    setup.owner.patch(M, {"state": "archived", "reason": "done"})
    assert statuses(setup) == ["withdrawn"]


def test_an_older_generation_opens_nothing(setup: Setup) -> None:
    body = placed(setup)
    ok(setup.owner.post(f"{M}/placements/{body['id']}/restart", {}))
    ok(report(setup, body, 1, **OFF))  # generation 1 of 2
    assert notices(setup) == []
    assert records(setup) == []


def offers_opencode(s: Setup) -> None:
    """The runner advertises opencode beside Claude Code (§15.3), with no sandbox (§15.13)."""
    opencode = {**CAPABILITIES["harnesses"][0], "id": "opencode", "sandbox": "off"}
    capabilities = {**CAPABILITIES, "harnesses": [*CAPABILITIES["harnesses"], opencode]}
    ok(hello(s.client, s.runner, capabilities=capabilities))


def test_opencode_counts_as_running_without_a_confirmed_sandbox(setup: Setup) -> None:
    offers_opencode(setup)
    body = placed(setup, harness="opencode")
    ok(report(setup, body, 1))
    [notice] = notices(setup)
    assert notice["summary"].startswith(
        f"Placement {body['id']} on runner {body['runner']['name']} reported running with"
        " opencode, which has no sandbox the runner confirms, at "
    )
    assert len(records(setup)) == 1
    ok(report(setup, body, 2, since="2026-10-22T13:05:00Z"))  # every run of it: no end
    assert statuses(setup) == ["open"]
