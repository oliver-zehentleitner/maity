"""docs/api.md §15.5–15.7: placements, proposals and consent, reports, closing."""

from __future__ import annotations

import typing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from maity_hub import events, moderation
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.config import KTW_SKILL_COMMIT, KTW_SKILL_SOURCE
from maity_hub.routes import placements as placement_routes
from maity_hub.routes import runner as runner_routes
from tests import factory, flow, statements
from tests.conftest import ClientFactory
from tests.test_runner_stream import CAPABILITIES, attach, hello, member, send
from tests.test_runners import Runner, call, enroll, error, paired
from tests.test_runners import exchange as pair_exchange

REPOSITORY = "https://github.com/oliver-zehentleitner/maity"


@dataclass
class Setup:
    owner: flow.Human
    runner: Runner
    client: TestClient  # the runner's
    agent: flow.Agent
    engine: Engine


@pytest.fixture
def setup(make_client: ClientFactory, migrated: Engine) -> Setup:
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 2)  # the joined clone plus the placement's (§15.5)
    return Setup(owner, runner, client, agent, migrated)


def allow_instances(engine: Engine, agent_id: str, count: int) -> None:
    """The agent's `max_instances` (§6.18), which only its owner sets through the API."""
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent_id)
            .values(max_instances=count)
        )


def place(s: Setup, who: Any = None, **body: Any) -> Any:
    payload = {
        "agent": {"id": s.agent.id},
        "runner": s.runner.id,
        "harness": "claude-code",
        **body,
    }
    return (who or s.owner).post("/projects/maintainer/maity/placements", payload)


def placed(s: Setup, **body: Any) -> dict[str, Any]:
    response = place(s, **body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def report(s: Setup, placement: dict[str, Any], seq: int, **body: Any) -> Any:
    payload = {
        "seq": seq,
        "observed_generation": placement["generation"],
        "state": "running",
        "restarts": 0,
        "target": "local",
        "since": "2026-10-22T13:00:00Z",
        **body,
    }
    path = f"/api/v1/runner/placements/{placement['id']}/status"
    return send(s.client, s.runner, "POST", path, payload)


def runner_reads(s: Setup) -> list[str]:
    response = call(s.client, s.runner, "GET", "/api/v1/runner/placements")
    assert response.status_code == 200, response.text
    return [p["id"] for p in response.json()["items"]]


def events_of(s: Setup, kind: str) -> list[dict[str, Any]]:
    items = s.owner.get("/projects/maintainer/maity/events?after=0&limit=200").json()["items"]
    return [e for e in items if e["kind"] == kind]


def admin_agent(make_client: ClientFactory, s: Setup) -> flow.Agent:
    return flow.agent(make_client, s.owner, role="admin")


def get(s: Setup, placement_id: str) -> dict[str, Any]:
    found: dict[str, Any] = s.owner.get(
        f"/projects/maintainer/maity/placements/{placement_id}"
    ).json()
    return found


# --- creating --------------------------------------------------------------------------


def test_a_placement_has_the_contract_shape(setup: Setup) -> None:
    body = placed(setup)
    assert set(body) == {
        "id",
        "project",
        "project_id",
        "agent",
        "runner",
        "target",
        "harness",
        "mode",
        "model",
        "effort",  # the reasoning effort, null: the harness's default (§15.5)
        "workspace",
        "desired",
        "generation",
        "rejoin",
        "fresh_session",  # a reset's generation (§15.6)
        "stop_grace_seconds",
        "workspace_retention",
        "workspace_epoch",
        "workspace_outcome",
        "approval",
        "credential_id",
        "instance",  # the instance it runs, null before the first pickup (§15.5)
        "reported_current",
        "active",
        "closed_at",
        "closed_reason",
        "created_by",
        "proposed_by",
        "foreign",
        "created_at",
        "updated_by",
        "updated_at",
        "reported",
        "health",  # the check-in state and the settings that apply (§15.14)
        "nudge",  # the latest nudge, null before the first (§15.14)
        "session_hint",
        "logs_hint",
    }
    assert body["instance"] is None
    assert body["id"].startswith("plc-") and body["project"] == "maintainer/maity"
    assert body["agent"]["id"] == setup.agent.id
    assert body["runner"] == {"id": setup.runner.id, "name": "home-laptop"}
    assert (body["mode"], body["desired"], body["generation"]) == ("interactive", "running", 1)
    assert body["workspace"]["clone"] == body["agent"]["handle"]
    assert body["approval"] == {"status": "approved", "request_id": None, "pending_change": None}
    assert (body["reported"], body["reported_current"], body["active"]) == (None, False, True)
    assert body["logs_hint"] == f"maity-runner logs {body['id']}"
    [created] = events_of(setup, "placement_created")
    assert created["audience"][0] == f"runner:{setup.runner.id}"
    assert "briefing" not in created["payload"] and "session_hint" not in created["payload"]
    assert runner_reads(setup) == [body["id"]]


def test_the_runner_reads_the_placement_with_its_repository(setup: Setup) -> None:
    body = placed(setup, workspace={"branch": "main"})
    [seen] = call(setup.client, setup.runner, "GET", "/api/v1/runner/placements").json()["items"]
    assert seen == {
        "id": body["id"],
        "project": "maintainer/maity",
        "project_id": body["project_id"],
        "project_aliases": [],
        "generation": 1,
        "desired": "running",
        "agent": {
            "id": setup.agent.id,
            "handle": body["agent"]["handle"],
            "member": True,
            "credential_expected": False,
        },
        "instance": None,  # until the pickup's exchange (§15.5)
        "harness": "claude-code",
        "mode": "interactive",
        "model": None,
        "effort": None,
        "target": None,
        "workspace": {
            "clone": body["agent"]["handle"],
            "branch": "main",
            "repository": REPOSITORY,
            "forge_kind": None,  # github.com is never on MAITY_FORGE_HOSTS (§15.8)
        },
        "rejoin": False,
        "fresh_session": False,
        "keep_the_why": {"source": KTW_SKILL_SOURCE, "commit": KTW_SKILL_COMMIT},
        "stop_grace_seconds": 120,
        "workspace_retention": "24h",
        "workspace_epoch": 1,
        # The runner's owner owns the agent; no credential yet, so no session (§15.8).
        "session": {
            "started_at": None,
            "not_listening_since": None,
            "paused": False,
            "dormant": False,
        },
        "health": {"flapping": False, "settings": dict(pl.HEALTH_DEFAULTS)},  # §15.14
        "nudge": None,
        "seq": 0,
    }
    packet = hello(setup.client, setup.runner).json()
    assert [p["id"] for p in packet["placements"]] == [body["id"]]


def test_the_runner_reads_the_skill_only_for_a_project_that_uses_keep_the_why(
    setup: Setup,
) -> None:
    # §15.5: `keep_the_why` names what the runner delivers to the session, the instance's
    # source at its commit; `null` once the project's memory is off. Not part of the spec: no
    # new generation, so a running placement takes the change at its next start.
    body = placed(setup)
    skill = {"source": KTW_SKILL_SOURCE, "commit": KTW_SKILL_COMMIT}
    assert runner_view(setup, body["id"])["keep_the_why"] == skill
    assert hello(setup.client, setup.runner).json()["placements"][0]["keep_the_why"] == skill
    off = setup.owner.patch("/projects/maintainer/maity", {"memory": {"provider": "none"}})
    assert off.status_code == 200, off.text
    seen = runner_view(setup, body["id"])
    assert (seen["keep_the_why"], seen["generation"]) == (None, 1)
    assert "keep_the_why" not in get(setup, body["id"])  # the runner's alone


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"model": "gpt-9"}, "harness_not_offered"),
        # A runner that advertises no efforts (one from before them) takes no named effort.
        ({"effort": "medium"}, "harness_not_offered"),
        ({"mode": "supervised", "harness": "codex"}, "harness_not_offered"),
        ({"target": "build-1"}, "harness_not_offered"),
        ({"runner": "rnr-nope"}, "runner_not_attached"),
    ],
)
def test_what_the_runner_does_not_offer_is_refused(
    setup: Setup, body: dict[str, Any], code: str
) -> None:
    response = place(setup, **body)
    assert (response.status_code, error(response)) == (409, code)
    if code == "harness_not_offered":
        assert response.json()["error"]["details"]["offered"][0]["id"] == "claude-code"


def test_a_restart_on_a_tool_waiting_for_its_login_ends_as_harness_missing_today(
    setup: Setup,
) -> None:
    """tsk-2amevk951g7h, the behaviour as it is. A harness advertised as `available: false`
    with `reason: login_needed` (§15.3) is not offered to a new spec, but a restart of a
    placement that is already there checks no offer, so its new generation reaches the
    runner's start gate. The report that gate sends, `harness_missing` with the detail
    `login_needed`, is refused for its detail and stores nothing; the runner's second report,
    the same `seq` with `detail: null`, is taken. The owner then reads `harness_missing` and
    nothing of a login. The refusal is to flip with the fix."""
    body = placed(setup)
    report(setup, body, 1)
    waiting = {**CAPABILITIES["harnesses"][0], "available": False, "reason": "login_needed"}
    capabilities = {**CAPABILITIES, "harnesses": [waiting]}
    assert hello(setup.client, setup.runner, capabilities=capabilities).status_code == 200
    one = f"/projects/maintainer/maity/placements/{body['id']}"
    changed = setup.owner.patch(one, {"model": "opus"})
    assert (changed.status_code, error(changed)) == (409, "harness_not_offered")
    restarted = setup.owner.post(f"{one}/restart", {})
    assert restarted.status_code == 200, restarted.text
    assert restarted.json()["generation"] == body["generation"] + 1
    failed = {"state": "failed", "reason": "harness_missing"}
    refused = report(setup, restarted.json(), 2, **failed, detail="login_needed")
    assert (refused.status_code, error(refused)) == (400, "invalid")
    assert refused.json()["error"]["details"] == {"fields": {"detail": "unknown"}}
    assert get(setup, body["id"])["reported"]["state"] == "running"  # nothing stored
    taken = report(setup, restarted.json(), 2, **failed, detail=None)
    assert taken.status_code == 200, taken.text
    reported = get(setup, body["id"])["reported"]
    assert (reported["state"], reported["reason"], reported["detail"]) == (
        "failed",
        "harness_missing",
        None,
    )
    items = setup.owner.get("/requests", params={"status": "all"}).json()["items"]
    [notice] = [r for r in items if r["filed_by"] == "hub"]
    assert notice["title"].endswith(" stopped: harness_missing")
    assert " reported failed (harness_missing) at " in notice["summary"]


def advertise_efforts(s: Setup, efforts: list[str]) -> None:
    claude = {**CAPABILITIES["harnesses"][0], "efforts": efforts}
    capabilities = {**CAPABILITIES, "harnesses": [claude, *CAPABILITIES["harnesses"][1:]]}
    assert hello(s.client, s.runner, capabilities=capabilities).status_code == 200


def test_a_placement_names_an_effort_the_runner_offers(setup: Setup) -> None:
    """§15.5 (tsk-0fr0xzy2ce95): `effort` is one of the harness's advertised efforts; the
    owner, the runner and the request summary read it, and a change makes a new generation."""
    advertise_efforts(setup, ["low", "medium"])
    body = placed(setup, effort="medium")
    assert body["effort"] == "medium"
    assert runner_view(setup, body["id"])["effort"] == "medium"
    one = f"/projects/maintainer/maity/placements/{body['id']}"
    other = setup.owner.patch(one, {"effort": "high"})
    assert (other.status_code, error(other)) == (409, "harness_not_offered")
    assert other.json()["error"]["details"]["offered"][0]["efforts"] == ["low", "medium"]
    changed = setup.owner.patch(one, {"effort": "low"}).json()
    assert (changed["effort"], changed["generation"]) == ("low", 2)
    # Null takes the harness's default again; a spec change like any other.
    back = setup.owner.patch(one, {"effort": None})
    assert back.status_code == 200, back.text
    assert (back.json()["effort"], back.json()["generation"]) == (None, 3)


def test_an_agents_proposed_effort_waits_for_consent(
    setup: Setup, make_client: ClientFactory
) -> None:
    advertise_efforts(setup, ["medium"])
    body = placed(setup)
    admin = admin_agent(make_client, setup)
    changed = admin.patch(
        f"/projects/maintainer/maity/placements/{body['id']}",
        {"effort": "medium", "reason": "reviews need it"},
    ).json()
    assert changed["approval"]["pending_change"] == {"effort": "medium"}
    assert (changed["effort"], changed["generation"]) == (None, 1)
    request = setup.owner.get(f"/requests/{changed['approval']['request_id']}").json()
    assert request["placement"]["effort"] == "medium"
    setup.owner.post(f"/requests/{changed['approval']['request_id']}/answer", {"reply_id": "go"})
    after = get(setup, body["id"])
    assert (after["effort"], after["generation"]) == ("medium", 2)


@pytest.mark.parametrize("effort", ["High", "", "x" * 17, "me dium"])
def test_an_effort_of_the_wrong_shape_is_invalid(setup: Setup, effort: str) -> None:
    advertise_efforts(setup, ["medium"])
    response = place(setup, effort=effort)
    assert (response.status_code, error(response)) == (400, "invalid")


def test_a_hello_without_efforts_is_taken_and_offers_none(setup: Setup) -> None:
    """A runner from before `efforts` sends no key (§15.3): its hello is taken as it was."""
    assert "efforts" not in CAPABILITIES["harnesses"][0]
    assert hello(setup.client, setup.runner).status_code == 200
    with setup.engine.begin() as conn:
        stored = conn.execute(
            select(t.runner.c.capabilities).where(t.runner.c.id == setup.runner.id)
        ).scalar_one()
    assert stored["harnesses"][0]["efforts"] == []


def test_a_runner_refusing_an_effort_reports_effort_unsupported(setup: Setup) -> None:
    advertise_efforts(setup, ["medium"])
    body = placed(setup, effort="medium")
    response = report(
        setup, body, 1, state="failed", reason="harness_refused", detail="effort_unsupported"
    )
    assert response.status_code == 200, response.text
    assert get(setup, body["id"])["reported"]["detail"] == "effort_unsupported"


def test_a_runner_that_advertises_antigravity_takes_its_placements(setup: Setup) -> None:
    """§15.3: `antigravity` is a harness id a runner advertises and a placement names."""
    agy = {**CAPABILITIES["harnesses"][0], "id": "antigravity", "version": "1.5.7",
           "models": [], "sandbox": "off"}  # fmt: skip
    capabilities = {**CAPABILITIES, "harnesses": [*CAPABILITIES["harnesses"], agy]}
    assert hello(setup.client, setup.runner, capabilities=capabilities).status_code == 200
    body = placed(setup, harness="antigravity", mode="supervised")
    [seen] = call(setup.client, setup.runner, "GET", "/api/v1/runner/placements").json()["items"]
    assert (body["harness"], seen["harness"], seen["mode"]) == (
        "antigravity",
        "antigravity",
        "supervised",
    )


def test_a_repository_the_runner_does_not_offer_is_refused(
    setup: Setup, make_client: ClientFactory
) -> None:
    flow.project(setup.owner, "other", repository={"url": "https://github.com/someone/else"})
    attach(setup.owner, setup.runner, "other")
    agent = flow.agent(make_client, setup.owner, "other")
    response = setup.owner.post(
        "/projects/maintainer/other/placements",
        {"agent": {"id": agent.id}, "runner": setup.runner.id, "harness": "claude-code"},
    )
    assert (response.status_code, error(response)) == (409, "repository_not_offered")


def test_one_placement_per_instance_and_per_clone(setup: Setup, make_client: ClientFactory) -> None:
    first = placed(setup)
    # A member that runs is placed again as another instance, within `max_instances` (§15.5):
    # the joined clone and the first placement fill the two it has here.
    again = place(setup, workspace={"clone": "elsewhere"})
    assert (again.status_code, error(again)) == (409, "instance_quota")
    allow_instances(setup.engine, setup.agent.id, 3)
    assert place(setup, workspace={"clone": "elsewhere"}).status_code == 201
    taken = place(setup, workspace={"clone": first["workspace"]["clone"]})
    assert (taken.status_code, error(taken)) == (409, "placement_exists")
    assert taken.json()["error"]["details"] == {"placement": first["id"]}
    other = flow.agent(make_client, setup.owner)
    same_clone = place(
        setup, agent={"id": other.id}, workspace={"clone": first["workspace"]["clone"]}
    )
    assert (same_clone.status_code, error(same_clone)) == (409, "placement_exists")


def test_a_new_profile_is_held_by_its_handle(setup: Setup) -> None:
    body = placed(
        setup,
        agent={"handle": "agent-f", "display_name": "Agent F"},
        trust="member",
        role="coder",
        briefing="You own the Runners view.",
    )
    assert body["agent"] == {
        "id": None,
        "handle": "agent-f",
        "name": "maintainer/agent-f",  # the global name, the runner view's (§6.3)
        "display_name": "Agent F",
        "avatar_url": None,  # no profile yet (§6.10)
    }
    assert body["briefing"] == "You own the Runners view."
    assert body["workspace"]["clone"] == "agent-f"
    twice = place(
        setup, agent={"handle": "agent-f", "display_name": "F"}, workspace={"clone": "f2"}
    )
    assert (twice.status_code, error(twice)) == (409, "placement_exists")
    handle = setup.owner.get(f"/projects/maintainer/maity/members/{setup.agent.id}").json()[
        "handle"
    ]
    taken = place(setup, agent={"handle": handle, "display_name": "x"})
    assert taken.json()["error"]["details"]["fields"] == {"handle": "taken"}
    with_fields = place(setup, trust="admin", role="coder")
    assert with_fields.json()["error"]["details"]["fields"] == {
        "trust": "not_with_agent_id",
        "role": "not_with_agent_id",
    }


def test_the_quota_the_closed_project_and_the_revoked_runner(
    setup: Setup, make_client: ClientFactory
) -> None:
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"max_placements": 1}, "reason": "one"}
    )
    placed(setup)
    other = flow.agent(make_client, setup.owner)
    over = place(setup, agent={"id": other.id})
    assert (over.status_code, over.json()["error"]["details"]) == (
        409,
        {
            "name": "max_placements",
            "limit": 1,
            "count": 1,
            "max": 1,
            "scope": "project",
            "project": "maintainer/maity",
            "source": "project",
            "ceiling": {"value": 1000, "source": "default"},
            "raise": {
                "right": "project:admin",
                "path": "/api/v1/projects/maintainer/maity",
                "field": "policy.max_placements",
            },
        },
    )
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"max_placements": 8}, "reason": "more"}
    )
    setup.owner.patch("/projects/maintainer/maity", {"state": "review", "reason": "release"})
    reasonless = place(setup, agent={"id": other.id})
    assert reasonless.json()["error"]["details"]["fields"] == {"reason": "required"}
    setup.owner.patch("/projects/maintainer/maity", {"state": "archived", "reason": "done"})
    closed = place(setup, agent={"id": other.id}, reason="late")
    assert (closed.status_code, error(closed)) == (409, "project_closed")
    setup.owner.patch("/projects/maintainer/maity", {"state": "build", "reason": "again"})
    setup.owner.post(f"/runners/{setup.runner.id}/revoke")
    revoked = place(setup, agent={"id": other.id})
    assert (revoked.status_code, error(revoked)) == (409, "runner_revoked")


# --- proposals and consent ---------------------------------------------------------------


def test_an_agents_proposal_waits_for_consent(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    reasonless = place(setup, admin)
    assert reasonless.json()["error"]["details"]["fields"] == {"reason": "required"}
    proposed = place(setup, admin, reason="a second pair of hands")
    assert proposed.status_code == 201, proposed.text
    body = proposed.json()
    assert body["approval"]["status"] == "pending" and body["proposed_by"] == admin.id
    assert body["created_by"] == setup.owner.id  # the profile's owner, a human
    request_id = body["approval"]["request_id"]
    assert runner_reads(setup) == []  # the runner never sees a pending placement
    request = setup.owner.get(f"/requests/{request_id}").json()
    assert request["class"] == "consent" and request["title"].startswith("Start ")
    assert request["placement"]["id"] == body["id"]
    assert request["placement"]["isolation"] == {"kind": "shared_user", "runner_separate": False}
    assert "reason: a second pair of hands" in request["summary"]
    assert request["personal"] is True and request["to"] == f"human:{setup.owner.id}"
    # A personal request of the runner's owner: no agent answers it, the proposer neither.
    own = admin.post(f"/projects/maintainer/maity/requests/{request_id}/answer", {"reply_id": "go"})
    assert (own.status_code, error(own)) == (409, "self_answer")
    go = setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert get(setup, body["id"])["approval"]["status"] == "approved"
    assert runner_reads(setup) == [body["id"]]


def test_only_the_runners_owner_answers_a_placements_consent(
    setup: Setup, make_client: ClientFactory
) -> None:
    proposer, other = admin_agent(make_client, setup), admin_agent(make_client, setup)
    body = place(setup, proposer, reason="more hands").json()
    request_id = body["approval"]["request_id"]
    path = f"/projects/maintainer/maity/requests/{request_id}/answer"
    refused = other.post(path, {"reply_id": "go"})
    assert (refused.status_code, error(refused)) == (404, "not_found")  # personal: not here
    assert other.post(path, {"reply_id": "no"}).status_code == 404  # nor a refusal
    assert get(setup, body["id"])["approval"]["status"] == "pending"
    packet = other.resume().json()["requests"]
    assert request_id not in [r["id"] for r in packet["to_answer"]]
    # An agent cannot change who answers: setting the policy is a human's.
    change = {"policy": {"spawn_consent_by": "role"}, "reason": "let us"}
    assert other.patch("/projects/maintainer/maity", change).status_code == 403
    assert setup.owner.post(path, {"reply_id": "go"}).status_code == 404
    assert setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"}).status_code == 200


def test_spawn_consent_by_decides_nothing_for_a_placement(
    setup: Setup, make_client: ClientFactory
) -> None:
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_consent_by": "role"}, "reason": "agreed"}
    )
    proposer, other = admin_agent(make_client, setup), admin_agent(make_client, setup)
    body = place(setup, proposer, reason="more hands").json()
    request_id = body["approval"]["request_id"]
    packet = other.resume().json()["requests"]
    assert request_id not in [r["id"] for r in packet["to_answer"]]
    go = other.post(f"/projects/maintainer/maity/requests/{request_id}/answer", {"reply_id": "go"})
    assert go.status_code == 404
    assert get(setup, body["id"])["approval"]["status"] == "pending"
    # Never the proposer itself, whatever the policy.
    allow_instances(setup.engine, other.id, 2)  # its joined clone and this placement's
    again = place(setup, proposer, agent={"id": other.id}, reason="you too").json()
    self_answer = proposer.post(
        f"/projects/maintainer/maity/requests/{again['approval']['request_id']}/answer",
        {"reply_id": "go"},
    )
    assert (self_answer.status_code, error(self_answer)) == (409, "self_answer")


def test_no_refuses_and_a_withdrawal_closes(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    first = place(setup, admin, reason="try").json()
    setup.owner.post(
        f"/requests/{first['approval']['request_id']}/answer",
        {"reply_id": "no"},
    )
    refused = get(setup, first["id"])
    assert (refused["approval"]["status"], refused["closed_reason"]) == ("refused", "refused")
    second = place(setup, admin, reason="again").json()  # a refused one blocks nothing
    # The proposer takes it back with a DELETE: the request is personal, its human's (§15.6).
    assert admin.delete(f"/projects/maintainer/maity/placements/{second['id']}").status_code == 200
    assert get(setup, second["id"])["closed_reason"] == "removed"
    request = setup.owner.get(f"/requests/{second['approval']['request_id']}").json()
    assert request["status"] == "withdrawn"


def test_spawn_requests_off_and_direct(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "off"}, "reason": "no"}
    )
    off = place(setup, admin, reason="please")
    assert (off.status_code, error(off)) == (403, "forbidden")
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "direct"}, "reason": "go"}
    )
    direct = place(setup, admin, reason="urgent")
    assert direct.json()["approval"]["status"] == "approved"
    [created] = events_of(setup, "placement_created")
    assert created["payload"]["reason"] == "urgent"


def test_who_may_propose(setup: Setup, make_client: ClientFactory) -> None:
    member = place(setup, setup.agent, reason="me")
    assert (member.status_code, member.json()["error"]["details"]) == (
        403,
        {"scope": "agents:propose"},
    )
    admin = admin_agent(make_client, setup)
    new_profile = place(setup, admin, agent={"handle": "x-y", "display_name": "X"}, reason="r")
    assert new_profile.json()["error"]["details"]["fields"] == {"agent": "id_required"}


def test_a_proposed_change_waits_and_the_owner_settles_it(
    setup: Setup, make_client: ClientFactory
) -> None:
    body = placed(setup)
    admin = admin_agent(make_client, setup)
    proposed = admin.patch(
        f"/projects/maintainer/maity/placements/{body['id']}",
        {"model": "opus", "reason": "smarter"},
    )
    assert proposed.status_code == 200, proposed.text
    changed = proposed.json()
    assert changed["approval"]["pending_change"] == {"model": "opus"}
    assert (changed["model"], changed["generation"]) == (None, 1)
    restart = admin.post(f"/projects/maintainer/maity/placements/{body['id']}/restart")
    assert (restart.status_code, error(restart)) == (409, "approval_pending")
    request_id = changed["approval"]["request_id"]
    setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    after = get(setup, body["id"])
    assert (after["model"], after["generation"], after["approval"]["pending_change"]) == (
        "opus",
        2,
        None,
    )


def test_the_runners_owner_settles_by_acting(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    pending = place(setup, admin, reason="r").json()
    started = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{pending['id']}", {"desired": "running"}
    )
    assert started.json()["approval"]["status"] == "approved"
    answered = setup.owner.get(f"/requests/{pending['approval']['request_id']}").json()
    assert answered["status"] == "answered" and answered["answer"]["reply_id"] == "go"
    proposal = admin.patch(
        f"/projects/maintainer/maity/placements/{pending['id']}", {"model": "opus", "reason": "r"}
    ).json()
    own = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{pending['id']}", {"stop_grace_seconds": 30}
    )
    assert own.json()["approval"]["pending_change"] is None
    assert own.json()["stop_grace_seconds"] == 30 and own.json()["model"] is None
    withdrawn = setup.owner.get(f"/requests/{proposal['approval']['request_id']}").json()
    assert withdrawn["status"] == "withdrawn"


# --- visibility --------------------------------------------------------------------------


def test_who_sees_which_placement(setup: Setup, make_client: ClientFactory) -> None:
    mine = placed(setup)
    other_agent = flow.agent(make_client, setup.owner)
    allow_instances(setup.engine, other_agent.id, 2)
    theirs = placed(setup, agent={"id": other_agent.id})
    own = setup.agent.get("/projects/maintainer/maity/placements").json()["items"]
    assert [p["id"] for p in own] == [mine["id"]]
    assert "session_hint" not in own[0] and "logs_hint" not in own[0]
    assert (
        setup.agent.get(f"/projects/maintainer/maity/placements/{theirs['id']}").status_code == 404
    )
    admin = admin_agent(make_client, setup)
    seen = {p["id"] for p in admin.get("/projects/maintainer/maity/placements").json()["items"]}
    assert seen == {mine["id"], theirs["id"]}
    assert admin.get("/projects/maintainer/maity/runners").status_code == 200
    assert setup.agent.get("/projects/maintainer/maity/runners").status_code == 403


# --- reports -----------------------------------------------------------------------------


def test_a_report_is_stored_once_per_seq(setup: Setup) -> None:
    body = placed(setup)
    first = report(setup, body, 1, session_hint="tmux -L maity attach -t x")
    assert first.status_code == 200, first.text
    assert first.json()["reported"]["state"] == "running"
    view = get(setup, body["id"])
    assert view["reported_current"] is True and view["session_hint"] == "tmux -L maity attach -t x"
    again = report(setup, body, 1, state="failed", reason="crash_loop")
    assert again.json()["reported"]["state"] == "running"  # not above the stored seq
    assert len(events_of(setup, "placement_reported")) == 1
    stale = report(setup, {**body, "generation": 2}, 2)
    assert (stale.status_code, error(stale)) == (409, "stale_generation")
    reports = setup.agent.get(f"/projects/maintainer/maity/placements/{body['id']}/reports").json()[
        "items"
    ]
    assert [e["actor"]["kind"] for e in reports] == ["runner"]


def test_an_older_generation_becomes_an_event_only(setup: Setup) -> None:
    body = placed(setup)
    setup.owner.post(f"/projects/maintainer/maity/placements/{body['id']}/restart")
    old = report(setup, body, 1)  # about generation 1, the placement is at 2
    assert old.status_code == 200 and old.json()["reported"] is None
    assert get(setup, body["id"])["reported_current"] is False
    assert len(events_of(setup, "placement_reported")) == 1


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"state": "pending"}, {"reason": "required_with_pending"}),
        ({"state": "running", "reason": "crash_loop"}, {"reason": "not_with_state"}),
        ({"state": "failed", "reason": "made_up"}, {"reason": "unknown"}),
        (
            {"state": "failed", "reason": "clone_failed", "detail": "binary_not_found"},
            {"detail": "not_with_reason"},
        ),
        ({"state": "running", "detail": "nonsense"}, {"detail": "unknown"}),
        (
            {"state": "failed", "reason": "join_failed", "detail": "Not A Code"},
            {"detail": "unknown"},
        ),
        (
            {"state": "failed", "reason": "join_failed", "detail": "instance_quota\n"},
            {"detail": "unknown"},
        ),
        (
            {"state": "failed", "reason": "join_failed", "detail": "a" * 64 + "\n"},
            {"detail": "unknown"},
        ),
        (
            {"state": "failed", "reason": "join_failed", "detail": "a" * 65},
            {"detail": "unknown"},
        ),
        ({"state": "failed", "reason": "clone_failed", "detail": "made_up"}, {"detail": "unknown"}),
    ],
)
def test_reported_codes_are_closed_lists(
    setup: Setup, body: dict[str, Any], fields: dict[str, str]
) -> None:
    response = report(setup, placed(setup), 1, **body)
    assert (response.status_code, response.json()["error"]["details"]["fields"]) == (400, fields)


@pytest.mark.parametrize(
    "detail", ["instance_quota", "member_agents_max", "code_invalid", "origin_mismatch", "a" * 64]
)
def test_join_failed_takes_any_hub_error_code_as_its_detail(setup: Setup, detail: str) -> None:
    body = placed(setup)
    taken = report(setup, body, 1, state="failed", reason="join_failed", detail=detail)
    assert taken.status_code == 200, taken.text
    assert get(setup, body["id"])["reported"]["detail"] == detail


@pytest.mark.parametrize("detail", ["origin_mismatch", "not_a_plain_clone"])
def test_workspace_in_use_takes_its_details(setup: Setup, detail: str) -> None:
    body = placed(setup)
    taken = report(setup, body, 1, state="failed", reason="workspace_in_use", detail=detail)
    assert taken.status_code == 200, taken.text
    assert get(setup, body["id"])["reported"]["detail"] == detail


@pytest.mark.parametrize(
    ("state", "reason", "detail"),
    [
        ("failed", "workspace_in_use", "workspace_in_repository"),
        ("failed", "workspace_in_use", "workspace_not_bare"),
        ("failed", "harness_refused", "target_unknown"),
        ("exited", "network", None),
        ("exited", "context_full", None),
        ("failed", "context_full", None),
        ("failed", "auth", None),
        ("failed", "harness_config", None),
    ],
)
def test_the_codes_the_contract_listed_before_the_hub_are_taken(
    setup: Setup, state: str, reason: str, detail: str | None
) -> None:
    """§15.7 named these before the hub took them; a runner that sent one got `invalid`
    (tsk-m1mkmx0ncckr). test_placement_codes.py keeps the lists equal from now on."""
    body = placed(setup)
    taken = report(setup, body, 1, state=state, reason=reason, detail=detail)
    assert taken.status_code == 200, taken.text
    reported = get(setup, body["id"])["reported"]
    assert (reported["state"], reported["reason"], reported["detail"]) == (state, reason, detail)


@pytest.mark.parametrize(("state", "detail"), [("exited", "idle"), ("failed", "tool")])
def test_hung_takes_its_details(setup: Setup, state: str, detail: str) -> None:
    """§15.14: a runner that ended a silent run reports `hung` (tsk-cbz655mvt4ss)."""
    body = placed(setup)
    taken = report(setup, body, 1, state=state, reason="hung", detail=detail)
    assert taken.status_code == 200, taken.text
    assert get(setup, body["id"])["reported"]["reason"] == "hung"
    refused = report(setup, body, 2, state="running", reason="hung", detail="idle")
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"reason": "not_with_state"}


def test_updated_goes_with_exited(setup: Setup) -> None:
    """§15.16: a session an older `maity` started, ended at its idle point and resumed."""
    body = placed(setup)
    taken = report(setup, body, 1, state="exited", reason="updated")
    assert taken.status_code == 200, taken.text
    assert get(setup, body["id"])["reported"]["reason"] == "updated"
    refused = report(setup, body, 2, state="failed", reason="updated")
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"reason": "not_with_state"}


def test_since_is_clamped_to_hub_time(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1, since="2999-01-01T00:00:00Z")
    since = get(setup, body["id"])["reported"]["since"]
    assert since < "2999"


# --- closing -----------------------------------------------------------------------------


def test_delete_closes_at_once_when_the_runner_never_acted(setup: Setup) -> None:
    body = placed(setup)
    deleted = setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").json()
    assert (deleted["active"], deleted["closed_reason"]) == (False, "removed")
    assert (
        setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").status_code == 200
    )


def test_a_capacity_report_carries_the_runners_quota(setup: Setup) -> None:
    body = placed(setup)
    quota = {"scope": "target", "target": "local", "count": 4, "max": 4}
    held = report(setup, body, 1, state="pending", reason="capacity", quota=quota)
    assert held.status_code == 200, held.text
    assert get(setup, body["id"])["reported"]["quota"] == {
        "name": "max_agents",
        "limit": 4,
        "count": 4,
        "max": 4,
        "scope": "target",
        "runner": setup.runner.id,
        "target": "local",
        "source": "runner",
        "raise": {
            "right": "runner_owner",
            "path": None,
            "field": "backend.ssh.hosts[].max_agents",
        },
    }
    # Without `quota` (a runner from before it) the report is valid, and holds none.
    assert report(setup, body, 2, state="pending", reason="capacity").status_code == 200
    assert "quota" not in get(setup, body["id"])["reported"]


def test_quota_goes_with_capacity_and_a_target_with_its_scope(setup: Setup) -> None:
    body = placed(setup)
    runner_wide = {"scope": "runner", "count": 2, "max": 2}
    other = report(setup, body, 1, state="running", quota=runner_wide)
    assert other.status_code == 400
    assert other.json()["error"]["details"]["fields"] == {"quota": "only_with_capacity"}
    named = {"scope": "runner", "target": "local", "count": 2, "max": 2}
    assert (
        report(setup, body, 1, state="pending", reason="capacity", quota=named).status_code == 400
    )


def test_a_lowered_ceiling_refuses_the_next_placement(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = "/admin/projects/maintainer/maity/limits"
    assert setup.owner.patch(admin, {"max_placements": 1}).status_code == 200
    placed(setup)
    other = flow.agent(make_client, setup.owner)
    over = place(setup, agent={"id": other.id})
    details = over.json()["error"]["details"]
    assert (over.status_code, details["limit"], details["source"]) == (409, 1, "ceiling")
    assert details["ceiling"] == {"value": 1, "source": "project_override"}
    assert details["raise"] == {
        "right": "instance:admin",
        "path": f"/api/v1{admin}",
        "field": "max_placements",
    }
    # The stored value stays as it was (§6.31).
    assert setup.owner.get("/projects/maintainer/maity").json()["policy"]["max_placements"] == 8


def test_the_placement_quota_names_the_project_by_its_current_name(
    setup: Setup, make_client: ClientFactory
) -> None:
    """§6.25, §6.31: a placement created through an old name of a renamed project meets
    `placement_quota` with the project's current full name, never the alias it came by."""
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"max_placements": 1}, "reason": "one"}
    )
    placed(setup)
    renamed = setup.owner.patch("/projects/maintainer/maity", {"slug": "maity-hub"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["aliases"] == ["maintainer/maity"]
    other = flow.agent(make_client, setup.owner)
    over = setup.owner.post(
        "/projects/maintainer/maity/placements",
        {"agent": {"id": other.id}, "runner": setup.runner.id, "harness": "claude-code"},
    )
    assert (over.status_code, over.json()["error"]["code"]) == (409, "placement_quota")
    details = over.json()["error"]["details"]
    assert details["project"] == "maintainer/maity-hub"
    assert details["raise"]["path"] == "/api/v1/projects/maintainer/maity-hub"


def test_delete_closes_on_the_runners_terminal_report(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    deleted = setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").json()
    assert (deleted["active"], deleted["desired"], deleted["closed_reason"]) == (
        True,
        "stopped",
        None,
    )
    [stop] = events_of(setup, "agent_stop_requested")
    assert stop["audience"] == [f"member:{setup.agent.id}"]
    assert stop["payload"]["grace_seconds"] == 120
    assert runner_reads(setup) == [body["id"]]  # it still reads what it must stop
    still = report(setup, body, 2, state="stopping")
    assert still.json()["active"] is True
    done = report(setup, body, 3, state="stopped", reason="stopped_by_hub")
    assert done.json()["active"] is False
    assert get(setup, body["id"])["closed_reason"] == "removed"
    late = report(setup, body, 4, state="running")
    assert late.status_code == 200 and late.json()["reported"]["state"] == "stopped"


def test_a_failure_closes_too_and_a_second_delete_is_the_escape(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    failed = report(setup, body, 2, state="failed", reason="harness_missing")
    assert failed.json()["active"] is False
    other = placed(setup)
    report(setup, other, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{other['id']}")
    assert get(setup, other["id"])["active"] is True
    escape = setup.owner.delete(f"/projects/maintainer/maity/placements/{other['id']}").json()
    assert escape["active"] is False and escape["closed_reason"] == "removed"


def test_revoking_the_agents_credential_stops_without_closing(setup: Setup) -> None:
    body = placed(setup)
    with setup.engine.begin() as conn:  # as the pickup will set it (§15.9)
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(credential_id=setup.agent.credential_id)
        )
    leaked = setup.agent.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": setup.agent.credential},
    )
    assert error(leaked) == "credential_in_payload"
    after = get(setup, body["id"])
    assert (after["desired"], after["active"]) == ("stopped", True)
    assert events_of(setup, "agent_stop_requested") == []


def test_removing_the_member_closes_at_once(setup: Setup) -> None:
    body = placed(setup)
    setup.owner.delete(f"/projects/maintainer/maity/members/{setup.agent.id}")
    assert get(setup, body["id"])["closed_reason"] == "membership_removed"


def test_removing_the_runner_closes_and_names_what_still_runs(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    removed = setup.owner.delete(f"/runners/{setup.runner.id}").json()
    assert removed["still_running"] == [body["id"]]
    assert get(setup, body["id"])["closed_reason"] == "runner_removed"


def test_detaching_and_archiving_close_the_uniform_way(
    setup: Setup, make_client: ClientFactory
) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/runners/{setup.runner.id}")
    detached = get(setup, body["id"])
    assert (detached["active"], detached["desired"]) == (True, "stopped")
    report(setup, body, 2, state="stopped", reason="stopped_by_hub")
    assert get(setup, body["id"])["closed_reason"] == "detached"
    attach(setup.owner, setup.runner)
    other = placed(setup)
    setup.owner.patch("/projects/maintainer/maity", {"state": "archived", "reason": "over"})
    assert get(setup, other["id"])["closed_reason"] == "project_archived"  # never reported


# The three ways a placement is ended from outside, each with the reason it closes under:
# a detach of its runner, the archive of its project and a DELETE of the placement.
ENDINGS = pytest.mark.parametrize("ending", ["detach", "archive", "delete"])
CLOSED_AS = {"detach": "detached", "archive": "project_archived", "delete": "removed"}


def end(setup: Setup, ending: str, placement: dict[str, Any]) -> Any:
    if ending == "detach":
        return setup.owner.delete(f"/projects/maintainer/maity/runners/{setup.runner.id}")
    if ending == "archive":
        return setup.owner.patch(
            "/projects/maintainer/maity", {"state": "archived", "reason": "over"}
        )
    return setup.owner.delete(f"/projects/maintainer/maity/placements/{placement['id']}")


def closing_of(setup: Setup, placement_id: str) -> str | None:
    """The stored closing reason: what the placement closes as on the runner's report."""
    with setup.engine.connect() as conn:
        found: str | None = conn.execute(
            select(t.placement.c.closing).where(t.placement.c.id == placement_id)
        ).scalar_one()
    return found


@ENDINGS
def test_every_ending_closes_a_proposal_the_runner_never_saw_at_once(
    setup: Setup, make_client: ClientFactory, ending: str
) -> None:
    proposed = place(setup, admin_agent(make_client, setup), reason="try").json()
    request_id = proposed["approval"]["request_id"]
    end(setup, ending, proposed)
    closed = get(setup, proposed["id"])
    assert (closed["active"], closed["closed_reason"]) == (False, CLOSED_AS[ending])
    assert setup.owner.get(f"/requests/{request_id}").json()["status"] == "withdrawn"


@ENDINGS
def test_every_ending_stops_what_runs_and_closes_on_its_terminal_report(
    setup: Setup, ending: str
) -> None:
    body = placed(setup)
    report(setup, body, 1)
    end(setup, ending, body)
    closing = get(setup, body["id"])
    assert (closing["active"], closing["desired"], closing["closed_reason"]) == (
        True,
        "stopped",
        None,
    )
    assert len(events_of(setup, "agent_stop_requested")) == 1
    report(setup, body, 2, state="stopped", reason="stopped_by_hub")
    closed = get(setup, body["id"])
    assert (closed["active"], closed["closed_reason"]) == (False, CLOSED_AS[ending])


@pytest.mark.parametrize("ending", ["detach", "archive"])
def test_only_a_delete_escapes_a_placement_that_is_closing(setup: Setup, ending: str) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    assert closing_of(setup, body["id"]) == "removed"  # closing, as the first DELETE left it
    answer = end(setup, ending, body)  # a detach or an archive waits for the runner's report
    assert answer.status_code == 200  # the ending went through ...
    assert closing_of(setup, body["id"]) == CLOSED_AS[ending]  # ... and reached this placement
    waiting = get(setup, body["id"])
    assert (waiting["active"], waiting["desired"]) == (True, "stopped")
    escape = setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").json()
    assert (escape["active"], escape["closed_reason"]) == (False, "removed")


def test_the_agents_handle_for_a_consent_request_is_one_query_or_none(setup: Setup) -> None:
    """One joined query for a placement with a membership, one for an admitted profile, none
    for a profile still to be created (its handle is on the placement)."""
    body = placed(setup)
    with setup.engine.connect() as conn:
        placement = pl.row(conn, body["id"])
        handle = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == setup.agent.id)
        ).scalar_one()
    admitted = SimpleNamespace(membership_id=None, agent_id=setup.agent.id, new_handle=None)
    created = SimpleNamespace(membership_id=None, agent_id=None, new_handle="fresh-agent")

    def asked(of: Any) -> tuple[int, str]:
        reads: list[str] = []

        def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
            reads.append(statement)

        with (
            setup.engine.connect() as conn,
            statements.listening(setup.engine, heard, async_engines=False),
        ):
            answer = pl.agent_handle(conn, of)
        return len([r for r in reads if r.lstrip().upper().startswith("SELECT")]), answer

    assert asked(placement) == (1, handle)
    assert asked(admitted) == (1, handle)
    assert asked(created) == (0, "fresh-agent")


def test_a_revoked_runner_closes_what_is_closing(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    setup.owner.post(f"/runners/{setup.runner.id}/revoke")
    assert get(setup, body["id"])["closed_reason"] == "removed"


def test_a_leaked_runner_credential_closes_what_is_closing(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    leaked = setup.owner.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": setup.runner.value},
    )
    assert error(leaked) == "credential_in_payload"
    assert get(setup, body["id"])["closed_reason"] == "removed"


def test_a_leaked_detached_runner_locks_its_closing_placements_project_first(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runner detached from the project while its placement there is still closing: the
    leak's revocation closes that placement, in that project, so the project is locked in the
    sorted set before the runner's credential is revoked, never late (persistence.md)."""
    from maity_hub.auth import credentials, leaks

    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/runners/{setup.runner.id}")
    closing = get(setup, body["id"])
    assert (closing["active"], closing["desired"]) == (True, "stopped")
    with setup.engine.connect() as conn:
        project_id = conn.execute(
            select(t.placement.c.project_id).where(t.placement.c.id == body["id"])
        ).scalar_one()
    real = events.lock_project
    taken: list[tuple[str, bool]] = []

    def recording(conn: Any, locked: str) -> Any:
        revoked = conn.execute(
            select(t.runner_credential.c.revoked_at).where(
                t.runner_credential.c.id == setup.runner.credential_id
            )
        ).scalar_one()
        taken.append((locked, revoked is not None))
        return real(conn, locked)

    monkeypatch.setattr(events, "lock_project", recording)
    presented = credentials.parse(setup.runner.value)
    assert presented is not None
    with events.transaction(setup.engine) as conn:
        assert leaks.revoke_leaked(conn, [presented]) == [setup.runner.credential_id]
    assert taken[0] == (project_id, False)
    assert get(setup, body["id"])["closed_reason"] == "detached"


def test_a_leaked_runner_takes_its_rows_before_its_projects_as_the_owners_revoke_does(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner's revoke holds the runner's credential and runner rows (`runners.lock`) and
    then locks the projects; a leak of the same runner takes them in that order too, so the
    two never wait on each other in a cycle (d4kb and suqj on #2105)."""
    from maity_hub import runners
    from maity_hub.auth import credentials, leaks

    body = placed(setup)
    report(setup, body, 1)
    real_rows, real_project = runners.lock, events.lock_project
    taken: list[str] = []

    def rows(conn: Any, *where: Any) -> Any:
        taken.append("rows")
        return real_rows(conn, *where)

    def project(conn: Any, locked: str) -> Any:
        taken.append("project")
        return real_project(conn, locked)

    monkeypatch.setattr(runners, "lock", rows)
    monkeypatch.setattr(events, "lock_project", project)
    presented = credentials.parse(setup.runner.value)
    assert presented is not None
    with events.transaction(setup.engine) as conn:
        assert leaks.revoke_leaked(conn, [presented]) == [setup.runner.credential_id]
    assert taken[0] == "rows"
    assert "project" in taken


def test_a_suspended_owners_runner_closes_what_is_closing(setup: Setup) -> None:
    """The suspension stops the runner (§15.3): what was closing closes at once too."""
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    assert get(setup, body["id"])["active"] is True
    with events.transaction(setup.engine) as conn:
        moderation.suspend(conn, setup.owner.id, "rpt-000000000000")
    with setup.engine.connect() as conn:
        closed = conn.execute(
            select(t.placement.c.active, t.placement.c.closed_reason).where(
                t.placement.c.id == body["id"]
            )
        ).one()
    assert (closed.active, closed.closed_reason) == (None, "runner_revoked")


@pytest.mark.parametrize("revoked_before", [False, True])
def test_a_suspension_stops_the_owners_runners_whatever_the_rule(
    setup: Setup, revoked_before: bool
) -> None:
    """As the owner's `agents: "stop"` (§15.3): the placements close and the agent
    credentials they named go at once, another human's agent's included, also on a
    runner whose key a `keep` revoked before."""
    body = placed(setup)
    other = factory.human(setup.engine, "pat")
    with setup.engine.begin() as conn:  # as the pickup sets it (§15.9), for pat's agent
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(credential_id=setup.agent.credential_id)
        )
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == setup.agent.id)
            .values(owner_id=other)
        )
    if revoked_before:
        assert setup.owner.post(f"/runners/{setup.runner.id}/revoke").status_code == 200
        assert get(setup, body["id"])["active"] is True  # `keep`, the default
    with events.transaction(setup.engine) as conn:
        moderation.suspend(conn, setup.owner.id, "rpt-000000000000")
    with setup.engine.connect() as conn:
        closed = conn.execute(
            select(t.placement.c.active, t.placement.c.closed_reason).where(
                t.placement.c.id == body["id"]
            )
        ).one()
        agent = conn.execute(
            select(t.credential.c.revoked_reason, t.credential.c.revoked_by).where(
                t.credential.c.id == setup.agent.credential_id
            )
        ).one()
        runner = conn.execute(
            select(t.runner_credential.c.revoked_reason, t.runner_credential.c.stopped).where(
                t.runner_credential.c.id == setup.runner.credential_id
            )
        ).one()
    assert (closed.active, closed.closed_reason) == (None, "runner_revoked")
    assert tuple(agent) == ("runner_revoked", None)  # the hub's act, not the suspended human's
    assert runner.revoked_reason == ("revoked" if revoked_before else "suspended")
    assert [(a["rule"], a["stopped"]) for a in runner.stopped] == [("stop", [body["id"]])]
    refused = setup.agent.get("/me")
    assert (refused.status_code, error(refused)) == (401, "credential_revoked")


def _running_on_the_runner(s: Setup) -> dict[str, Any]:
    body = placed(s)
    with s.engine.begin() as conn:  # as the pickup sets it (§15.9)
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(credential_id=s.agent.credential_id)
        )
    return body


def test_a_suspension_revokes_the_accounts_own_placed_agent_as_suspended(setup: Setup) -> None:
    """The account's own agent on its own runner ends as every credential it holds
    (`suspended`, §16.8), not as the runner's stop; nobody is named as having revoked it,
    and the one `credential_revoked` event names the report as its actor."""
    body = _running_on_the_runner(setup)
    with events.transaction(setup.engine) as conn:
        moderation.suspend(conn, setup.owner.id, "rpt-000000000000")
    with setup.engine.connect() as conn:
        agent = conn.execute(
            select(t.credential.c.revoked_reason, t.credential.c.revoked_by).where(
                t.credential.c.id == setup.agent.credential_id
            )
        ).one()
        closed = conn.execute(
            select(t.placement.c.closed_reason).where(t.placement.c.id == body["id"])
        ).scalar_one()
        told = conn.execute(
            select(t.event.c.payload, t.event.c.actor_report_id, t.event.c.subject_id).where(
                t.event.c.kind == "credential_revoked"
            )
        ).all()
    assert tuple(agent) == ("suspended", None)
    assert closed == "runner_revoked"
    credential = setup.agent.credential_id
    assert [tuple(r) for r in told] == [
        ({"credential_id": credential, "reason": "suspended"}, "rpt-000000000000", credential)
    ]  # none with `runner_revoked`: the runner's stop does not revoke it a second time


def test_a_suspension_locks_the_runner_rows_before_any_project(setup: Setup) -> None:
    """Runner credentials, then runner rows, as a runner's own call takes them; then the
    projects in one pass; then the account's own credentials, then the runners' stop. The
    runners' ids are read before, without a lock: the credentials are locked by that list,
    not through a subquery (`runners.lock`)."""
    from tests.test_moderation import transactions

    _running_on_the_runner(setup)
    with transactions(setup.engine) as seen, events.transaction(setup.engine) as conn:
        moderation.suspend(conn, setup.owner.id, "rpt-000000000000")
    [statements] = [x for x in seen if any("UPDATE human_session" in y for y in x)]

    def first(test: typing.Callable[[str], bool]) -> int:
        return next(i for i, x in enumerate(statements) if test(x))

    ids = first(lambda x: x.startswith("SELECT runner.id \nFROM runner \nWHERE runner.owner_id"))
    keys = first(lambda x: x.startswith("SELECT runner_credential.id \nFROM runner_credential"))
    rows = first(
        lambda x: x.startswith("SELECT runner.id, ")
        and "\nFROM runner \nWHERE runner.owner_id" in x
    )
    project = first(lambda x: x.startswith("SELECT project.id,") and "WHERE project.id =" in x)
    own = first(lambda x: x.startswith("UPDATE credential "))
    runner = first(lambda x: x.startswith("UPDATE runner_credential "))
    assert ids < keys < rows < project < own < runner, statements
    assert "FOR UPDATE" not in statements[ids] and "SELECT" not in statements[keys][6:]
    if setup.engine.dialect.name != "sqlite":  # SQLite renders no lock clause
        assert "FOR UPDATE" in statements[keys] and "FOR UPDATE" in statements[rows]


def test_a_re_paired_runner_reports_the_end_of_what_is_closing(
    setup: Setup, make_client: ClientFactory
) -> None:
    """A re-pair's new credential takes over the same placements (§15.3): it stays closing."""
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    answer = pair_exchange(make_client(), enroll(setup.owner, name=None, runner_id=setup.runner.id))
    assert answer.status_code == 201, answer.text
    new = Runner(setup.runner.id, answer.headers["Maity-Credential-Id"], answer.text)
    assert get(setup, body["id"])["active"] is True
    again = replace(setup, runner=new)
    assert hello(again.client, new).status_code == 200
    assert runner_reads(again) == [body["id"]]
    done = report(again, body, 2, state="stopped", reason="stopped_by_hub")
    assert done.json()["active"] is False
    assert get(setup, body["id"])["closed_reason"] == "removed"


# --- restart, carry-over, views -------------------------------------------------------------


def test_restart_bumps_the_generation_and_rejoin_needs_a_revoked_credential(
    setup: Setup,
) -> None:
    body = placed(setup, desired="stopped")
    restarted = setup.owner.post(
        f"/projects/maintainer/maity/placements/{body['id']}/restart"
    ).json()
    assert (restarted["generation"], restarted["desired"]) == (2, "running")
    rejoin = setup.owner.post(
        f"/projects/maintainer/maity/placements/{body['id']}/restart", {"rejoin": True}
    )
    assert rejoin.json()["error"]["details"]["fields"] == {"rejoin": "credential_not_revoked"}


def runner_view(s: Setup, placement_id: str) -> dict[str, Any]:
    response = call(s.client, s.runner, "GET", "/api/v1/runner/placements")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = next(p for p in response.json()["items"] if p["id"] == placement_id)
    return found


def test_a_reset_is_a_restart_whose_generation_starts_a_fresh_session(setup: Setup) -> None:
    # §15.6: `fresh_session: true` makes the restart a reset. The flag belongs to the
    # generation the reset made: the runner reads it there, and the next new generation
    # (a plain restart, a change of spec) ends it without a write of its own.
    body = placed(setup)
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    assert (body["fresh_session"], runner_view(setup, body["id"])["fresh_session"]) == (
        False,
        False,
    )
    reset = setup.owner.post(f"{path}/restart", {"fresh_session": True})
    assert reset.status_code == 200, reset.text
    assert (reset.json()["generation"], reset.json()["fresh_session"]) == (2, True)
    assert get(setup, body["id"])["fresh_session"] is True
    assert runner_view(setup, body["id"])["fresh_session"] is True
    # A stop and a start keep the generation, so the reset still holds for its start.
    assert setup.owner.patch(path, {"desired": "stopped"}).json()["fresh_session"] is True
    assert setup.owner.patch(path, {"desired": "running"}).json()["fresh_session"] is True
    again = setup.owner.post(f"{path}/restart", {}).json()
    assert (again["generation"], again["fresh_session"]) == (3, False)
    assert runner_view(setup, body["id"])["fresh_session"] is False
    changed = setup.owner.post(f"{path}/restart", {"fresh_session": True}).json()
    assert (changed["generation"], changed["fresh_session"]) == (4, True)
    spec = setup.owner.patch(path, {"stop_grace_seconds": 60}).json()
    assert (spec["generation"], spec["fresh_session"]) == (5, False)
    wrong = setup.owner.post(f"{path}/restart", {"fresh_session": "maybe"})
    assert wrong.status_code == 400, wrong.text


def test_a_report_carries_the_fresh_sessions_of_its_generation(setup: Setup) -> None:
    # §15.7 `sessions`: stored with the report when the runner sends it; a runner from
    # before it sends none, and its report is taken as it was.
    body = placed(setup)
    older = report(setup, body, 1)
    assert older.status_code == 200, older.text
    assert "sessions" not in get(setup, body["id"])["reported"]
    newer = report(setup, body, 2, sessions=1)
    assert newer.status_code == 200, newer.text
    assert get(setup, body["id"])["reported"]["sessions"] == 1
    negative = report(setup, body, 3, sessions=-1)
    assert negative.status_code == 400, negative.text


# --- placement health (§15.7, §15.14) ---------------------------------------------------------


def test_a_report_stores_run_and_last_activity_at(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    older = report(setup, body, 1)  # a runner from before them sends neither
    assert older.status_code == 200, older.text
    assert {"run", "last_activity_at"}.isdisjoint(get(setup, body["id"])["reported"])
    taken = report(setup, body, 2, run="open", last_activity_at="2999-01-01T00:00:00Z")
    assert taken.status_code == 200, taken.text
    reported = get(setup, body["id"])["reported"]
    assert reported["run"] == "open"
    assert reported["last_activity_at"] < "2999"  # clamped like `since`
    assert "open_run" not in taken.json()  # the hub opens no run yet (§15.15)
    early = report(setup, body, 3, run="waiting", last_activity_at="2000-01-01T00:00:00Z")
    assert early.status_code == 200, early.text
    stored = get(setup, body["id"])["reported"]
    assert stored["last_activity_at"] == reported["reported_at"]  # not before the last report


@pytest.mark.parametrize(
    ("mode", "body", "fields"),
    [
        ("supervised", {"state": "exited", "run": "open"}, {"run": "only_with_running"}),
        ("interactive", {"run": "open"}, {"run": "only_supervised"}),
    ],
)
def test_run_goes_with_a_running_supervised_placement(
    setup: Setup, mode: str, body: dict[str, Any], fields: dict[str, str]
) -> None:
    response = report(setup, placed(setup, mode=mode), 1, **body)
    assert (response.status_code, response.json()["error"]["details"]["fields"]) == (400, fields)


def test_a_nudge_outcome_is_checked_and_ignored_without_a_nudge(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    wrong = report(setup, body, 1, nudge={"id": "ndg-1", "outcome": "made_up"})
    assert wrong.status_code == 400, wrong.text
    taken = report(setup, body, 1, nudge={"id": "ndg-1", "outcome": "woken"})
    assert taken.status_code == 200, taken.text
    assert taken.json()["nudge"] is None and "nudge" not in taken.json()["reported"]


def test_a_report_of_activity_only_writes_no_event(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    report(setup, body, 1, run="open", last_activity_at="2026-10-22T13:00:00Z")
    since = get(setup, body["id"])["reported"]["since"]
    busy = report(setup, body, 2, run="open", last_activity_at="2026-10-22T13:05:00Z")
    assert busy.status_code == 200, busy.text
    assert len(events_of(setup, "placement_reported")) == 1
    stored = get(setup, body["id"])["reported"]
    assert stored["since"] == since  # the state was not entered again
    assert stored["last_activity_at"] > "2026-10-22T13:00:00Z"
    assert busy.json()["seq"] == 2
    report(setup, body, 3, run="waiting", last_activity_at="2026-10-22T13:06:00Z")
    assert len(events_of(setup, "placement_reported")) == 2  # a change of `run` is one


def test_a_state_entered_again_with_activity_is_a_report_of_its_own(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    report(setup, body, 1, run="open", last_activity_at="2026-10-22T13:00:00Z")
    entered = report(
        setup,
        body,
        2,
        run="open",
        since="2999-01-01T00:00:00Z",
        last_activity_at="2999-01-01T00:00:00Z",
    )
    assert entered.status_code == 200, entered.text
    assert entered.json()["reported"]["since"] > "2026-10-22T13:00:00Z"  # the new entry, clamped
    assert len(events_of(setup, "placement_reported")) == 2


def test_a_state_entered_after_a_since_clamped_up_writes_its_event(setup: Setup) -> None:
    # The runner's own `since` is compared, not the one the hub clamped up to the last report.
    body = placed(setup, mode="supervised")
    report(setup, body, 1, state="starting", since="2026-10-22T12:59:00Z")
    report(setup, body, 2, run="open", since="2026-10-22T13:00:00Z", last_activity_at=None)
    entered = report(
        setup,
        body,
        3,
        run="open",
        since="2026-10-22T13:01:00Z",
        last_activity_at="2999-01-01T00:00:00Z",
    )
    assert entered.status_code == 200, entered.text
    assert len(events_of(setup, "placement_reported")) == 3


def test_the_same_future_since_with_new_activity_is_activity_only(setup: Setup) -> None:
    # A `since` ahead of hub time is clamped down; sent again unchanged, it is no new entry.
    body = placed(setup, mode="supervised")
    future = "2999-01-01T00:00:00Z"
    report(setup, body, 1, run="open", since=future, last_activity_at="2026-10-22T13:00:00Z")
    busy = report(setup, body, 2, run="open", since=future, last_activity_at="2999-01-01T00:00:00Z")
    assert busy.status_code == 200, busy.text
    assert len(events_of(setup, "placement_reported")) == 1


def test_the_runners_own_since_is_never_served(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    answer = report(setup, body, 1, run="open", since="2999-01-01T00:00:00Z").json()
    assert "since_reported" not in answer["reported"]
    assert "since_reported" not in get(setup, body["id"])["reported"]
    [event] = events_of(setup, "placement_reported")
    assert "since_reported" not in event["payload"]
    with setup.engine.begin() as conn:
        stored = conn.execute(
            select(t.placement.c.reported).where(t.placement.c.id == body["id"])
        ).scalar_one()
    assert stored["since_reported"] == "2999-01-01T00:00:00Z"  # kept for the comparison only


def test_a_report_stored_before_the_runners_own_since_compares_with_since(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    report(setup, body, 1, run="open", last_activity_at="2026-10-22T13:00:00Z")
    with setup.engine.begin() as conn:
        stored = conn.execute(
            select(t.placement.c.reported).where(t.placement.c.id == body["id"])
        ).scalar_one()
        older = {k: v for k, v in stored.items() if k != "since_reported"}
        conn.execute(
            update(t.placement).where(t.placement.c.id == body["id"]).values(reported=older)
        )
    busy = report(
        setup, body, 2, run="open", since=older["since"], last_activity_at="2999-01-01T00:00:00Z"
    )
    assert busy.status_code == 200, busy.text
    assert len(events_of(setup, "placement_reported")) == 1


def test_a_repeated_failed_report_with_activity_takes_the_normal_path(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    failed = {"state": "failed", "reason": "crash_loop"}
    report(setup, body, 1, **failed, last_activity_at="2026-10-22T13:00:00Z")
    again = report(setup, body, 2, **failed, last_activity_at="2026-10-22T13:05:00Z")
    assert again.status_code == 200, again.text
    assert len(events_of(setup, "placement_reported")) == 2  # only `running` is activity only


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"last_activity_at": 42}, {"last_activity_at": "datetime_type"}),
        ({"last_activity_at": "42"}, {"last_activity_at": "format"}),
        ({"last_activity_at": "2026-10-22"}, {"last_activity_at": "format"}),
        ({"run": None}, {"run": "literal_error"}),
        ({"nudge": None}, {"nudge": "model_type"}),
        ({"nudge": {"id": "n" * 65, "outcome": "woken"}}, {"nudge.id": "string_too_long"}),
    ],
)
def test_health_fields_take_only_their_wire_forms(
    setup: Setup, body: dict[str, Any], fields: dict[str, str]
) -> None:
    response = report(setup, placed(setup, mode="supervised"), 1, **body)
    assert (response.status_code, response.json()["error"]["details"]["fields"]) == (400, fields)


@pytest.mark.parametrize("field", ["since", "retry_at", "deadline_at", "last_activity_at"])
@pytest.mark.parametrize(
    ("value", "code"),
    [
        (42, "datetime_type"),
        ("42", "format"),
        ("2026-10-22", "format"),
        (True, "datetime_type"),
        # RFC 3339 text, a day the calendar does not have: the parser's reason (§1.1).
        ("2026-02-31T13:00:00Z", "datetime_from_date_parsing"),
        # In range as written, outside it once in UTC: never a 500 (§1.1).
        ("0001-01-01T00:00:00+02:00", "out_of_range"),
        ("0001-01-01T01:59:59.999999+02:00", "out_of_range"),
        ("9999-12-31T23:59:59-02:00", "out_of_range"),
        ("9999-12-31T22:00:00-02:00", "out_of_range"),
    ],
)
def test_status_timestamps_take_only_rfc_3339_text(
    setup: Setup, field: str, value: Any, code: str
) -> None:
    response = report(setup, placed(setup), 1, **{field: value})
    assert (response.status_code, response.json()["error"]["details"]["fields"]) == (
        400,
        {field: code},
    )


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"since": "2026-10-22T15:00:00+02:00"}, "since"),
        ({"state": "exited", "retry_at": "2026-10-22T15:00:00+02:00"}, "retry_at"),
        ({"state": "stopping", "deadline_at": "2026-10-22T15:00:00+02:00"}, "deadline_at"),
    ],
)
def test_status_timestamps_take_an_offset_and_store_utc(
    setup: Setup, body: dict[str, Any], field: str
) -> None:
    taken = report(setup, placed(setup), 1, **body)
    assert taken.status_code == 200, taken.text
    assert taken.json()["reported"][field] == "2026-10-22T13:00:00Z"


@pytest.mark.parametrize("field", ["retry_at", "deadline_at"])
def test_optional_status_timestamps_take_null_and_omission(setup: Setup, field: str) -> None:
    body = placed(setup)
    assert report(setup, body, 1, **{field: None}).status_code == 200
    taken = report(setup, body, 2, state="exited")
    assert taken.status_code == 200, taken.text
    assert taken.json()["reported"][field] is None


def test_since_stays_required_and_not_null(setup: Setup) -> None:
    body = placed(setup)
    payload = {"seq": 1, "observed_generation": body["generation"], "state": "running"}
    payload |= {"restarts": 0, "target": "local"}
    path = f"/api/v1/runner/placements/{body['id']}/status"
    missing = send(setup.client, setup.runner, "POST", path, payload)
    assert (missing.status_code, missing.json()["error"]["details"]["fields"]) == (
        400,
        {"since": "missing"},
    )
    null = report(setup, body, 1, since=None)
    assert (null.status_code, null.json()["error"]["details"]["fields"]) == (
        400,
        {"since": "datetime_type"},
    )


@pytest.mark.parametrize(
    ("body", "field", "stored"),
    [
        # The edges of the range, once in UTC, are taken.
        ({"since": "0001-01-01T02:00:00+02:00"}, "since", None),
        ({"state": "stopping", "deadline_at": "9999-12-31T21:59:59-02:00"}, "deadline_at",
         "9999-12-31T23:59:59Z"),
        ({"state": "exited", "retry_at": "9999-12-31T23:59:59Z"}, "retry_at",
         "9999-12-31T23:59:59Z"),
    ],
)  # fmt: skip
def test_status_timestamps_at_the_edges_of_the_range_are_taken(
    setup: Setup, body: dict[str, Any], field: str, stored: str | None
) -> None:
    taken = report(setup, placed(setup), 1, **body)
    assert taken.status_code == 200, taken.text
    if stored is not None:
        assert taken.json()["reported"][field] == stored


def test_last_activity_at_takes_an_explicit_null(setup: Setup) -> None:
    # PR 2544's runner sends it on `starting` and for an interactive placement.
    body = placed(setup)
    taken = report(setup, body, 1, state="starting", last_activity_at=None)
    assert taken.status_code == 200, taken.text
    assert "last_activity_at" not in taken.json()["reported"]


def test_last_activity_at_takes_a_timestamp_with_an_offset(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    taken = report(setup, body, 1, run="open", last_activity_at="2026-10-22T15:00:00+02:00")
    assert taken.status_code == 200, taken.text
    assert taken.json()["reported"]["last_activity_at"] == "2026-10-22T13:00:00Z"


def test_an_older_generations_run_is_taken_after_a_change_to_interactive(setup: Setup) -> None:
    body = placed(setup, mode="supervised")
    changed = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{body['id']}", {"mode": "interactive"}
    )
    assert changed.status_code == 200, changed.text
    assert report(setup, body, 1, run="open").status_code == 200  # about generation 1


def test_placements_carry_health_with_the_default_settings(setup: Setup) -> None:
    body = placed(setup)
    settings = {"hang_after_minutes": 30, "reply_within_minutes": 10, "tool_call_max_minutes": 120}
    view = get(setup, body["id"])
    assert view["health"] == {
        "state": "ok",
        "asked_at": None,
        "reply_by": None,
        "flapping": False,
        "flapping_since": None,
        "settings": settings,
    }
    assert view["nudge"] is None
    runner = {"flapping": False, "settings": settings}
    items = call(setup.client, setup.runner, "GET", "/api/v1/runner/placements").json()["items"]
    assert [(p["health"], p["nudge"]) for p in items] == [(runner, None)]
    answer = report(setup, body, 1).json()
    assert (answer["health"], answer["nudge"]) == (runner, None)
    packet = hello(setup.client, setup.runner).json()
    assert [p["health"] for p in packet["placements"]] == [runner]


# Who revoked and why, as `auth.revocation.revoke` stores it; "runner_owner" and "owner" name a
# human of the setup, filled in by the test. `True`: anyone with the restart's right undoes it.
REVOCATIONS = [
    ("revoked", "owner", False),  # a person, through the member routes
    ("leaked_in_payload", None, False),
    ("suspended", None, False),
    ("workspace_removed", None, True),  # the runner removed the clone
    ("workspace_removed", "owner", False),  # a person who wrote that reason
    ("runner_revoked", "runner_owner", True),  # the runner's owner revoked the runner
    ("runner_revoked", "someone", False),  # anyone else who wrote that reason
]


@pytest.mark.parametrize(("reason", "by", "anyone"), REVOCATIONS)
@pytest.mark.parametrize("caller", ["profile_owner", "runner_owner", "proposing_agent"])
@pytest.mark.parametrize("how", ["asked", "stored_restart", "stored_patch"])
def test_only_the_owner_undoes_a_revocation_no_system_made(
    setup: Setup,
    make_client: ClientFactory,
    reason: str,
    by: str | None,
    anyone: bool,
    caller: str,
    how: str,
) -> None:
    # §15.6: a rejoin issues a new credential for the agent, so after a person's or a leak's
    # revocation only the agent's owner asks for one; the runner's owner or a proposing agent
    # only after the hub's own (a removed clone) or the runner's owner's revocation of the
    # runner. "runner_owner" is the setup's owner with the profile moved to someone else.
    # The same however the start comes: `rejoin: true`, or a `rejoin` stored on the placement
    # (the clone's removal sets it) carried out by a `restart` with `{}` or a `PATCH
    # desired: running`.
    body = placed(setup, desired="stopped")
    someone = flow.human(make_client, setup.engine, "someone")
    who = {"owner": setup.owner.id, "runner_owner": setup.owner.id, "someone": someone.id}
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == setup.agent.credential_id)
            .values(
                revoked_at=datetime.now(UTC), revoked_by=who.get(by or ""), revoked_reason=reason
            )
        )
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(credential_id=setup.agent.credential_id)
        )
        if caller == "runner_owner":
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == setup.agent.id)
                .values(owner_id=someone.id)
            )
        if how != "asked":
            conn.execute(
                update(t.placement).where(t.placement.c.id == body["id"]).values(rejoin=True)
            )
    asker = admin_agent(make_client, setup) if caller == "proposing_agent" else setup.owner
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    if how == "stored_patch":
        response = asker.patch(path, {"desired": "running", "reason": "go on"})
    else:
        response = asker.post(f"{path}/restart", {"rejoin": True} if how == "asked" else {})
    if caller == "profile_owner" or anyone:
        assert response.status_code == 200, response.text
        assert response.json()["rejoin"] is True
    else:
        assert response.status_code == 403, response.text
        assert response.json()["error"]["details"] == {"reason": "owner_only"}
        after = get(setup, body["id"])
        assert after["generation"] == body["generation"] and after["desired"] == "stopped"


def test_a_project_admin_reads_only_their_projects_part_of_the_runner(
    setup: Setup, make_client: ClientFactory
) -> None:
    # §15.3: a project admin who is not the runner's owner sees what concerns the projects
    # they are a member of: not the runner's other projects, not the repository patterns no
    # repository of theirs matches, not the OS user its agents run as. The owner reads it all.
    advertised = {
        **CAPABILITIES,
        "projects": ["maintainer/maity", "maintainer/secret"],
        "repositories": ["github.com/oliver-zehentleitner/*", "gitlab.example/private/*"],
    }
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.runner).where(t.runner.c.id == setup.runner.id).values(capabilities=advertised)
        )
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    colleague = flow.human(make_client, setup.engine, "colleague")
    factory.membership(setup.engine, project_id, role="admin", human_id=colleague.id)
    [listed] = colleague.get("/projects/maintainer/maity/runners").json()["items"]
    read = colleague.get(f"/runners/{setup.runner.id}").json()
    for seen in (listed["runner"]["capabilities"], read["capabilities"]):
        assert seen["projects"] == ["maintainer/maity"]
        assert seen["repositories"] == ["github.com/oliver-zehentleitner/*"]
        assert seen["targets"][0]["isolation"] == {"kind": "shared_user", "runner_separate": False}
        assert seen["harnesses"] == advertised["harnesses"]
    own = setup.owner.get(f"/runners/{setup.runner.id}").json()["capabilities"]
    assert own == advertised


def test_a_proposing_agent_reads_its_projects_part_of_the_runner(
    setup: Setup, make_client: ClientFactory
) -> None:
    # §15.3, §15.4: an agent that proposes placements is not the runner's owner either, and
    # reads the part of its own project as a project admin does, not an empty one.
    advertised = {
        **CAPABILITIES,
        "projects": ["maintainer/maity", "maintainer/secret"],
        "repositories": ["github.com/oliver-zehentleitner/*", "gitlab.example/private/*"],
    }
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.runner).where(t.runner.c.id == setup.runner.id).values(capabilities=advertised)
        )
    proposer = admin_agent(make_client, setup)
    [listed] = proposer.get("/projects/maintainer/maity/runners").json()["items"]
    seen = listed["runner"]["capabilities"]
    assert seen["projects"] == ["maintainer/maity"]
    assert seen["repositories"] == ["github.com/oliver-zehentleitner/*"]
    assert seen["targets"][0]["isolation"] == {"kind": "shared_user", "runner_separate": False}
    assert listed["runner"]["projects"] == ["maintainer/maity"]


def test_a_credential_carries_over_to_the_same_clone(setup: Setup) -> None:
    body = placed(setup)
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(credential_id=setup.agent.credential_id)
        )
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    again = placed(setup)
    assert again["credential_id"] == setup.agent.credential_id
    assert again["workspace"]["continues_existing"] is True


def test_the_member_view_and_the_attachment_count_placements(setup: Setup) -> None:
    body = placed(setup)
    member = setup.owner.get(f"/projects/maintainer/maity/members/{setup.agent.id}").json()
    assert member["placement"] == {
        "id": body["id"],
        "state": None,
        "desired": "running",
        "runner_name": "home-laptop",
    }
    [attachment] = setup.owner.get("/projects/maintainer/maity/runners").json()["items"]
    assert attachment["active_placements"] == 1


def test_the_runner_shapes_match_the_constants() -> None:
    assert typing.get_args(runner_routes.Harness) == pl.HARNESSES
    assert typing.get_args(runner_routes.Mode) == pl.MODES
    assert typing.get_args(runner_routes.REPORTED_STATES) == pl.STATES
    workspace = runner_routes.WorkspaceReport.model_fields["state"].annotation
    assert typing.get_args(workspace) == pl.WORKSPACE_STATES


def test_the_retention_shape_matches_the_constant() -> None:
    assert typing.get_args(placement_routes.Retention) == pl.RETENTIONS


# --- review of #111 -------------------------------------------------------------------------


def _request_of(body: dict[str, Any]) -> str:
    request_id: str = body["approval"]["request_id"]
    return request_id


@pytest.mark.parametrize("field", ["stop_grace_seconds", "harness", "mode", "desired"])
def test_an_explicit_null_where_none_is_allowed_is_invalid(setup: Setup, field: str) -> None:
    body = placed(setup)
    response = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{body['id']}", {field: None}
    )
    assert response.json()["error"]["details"]["fields"] == {field: "not_nullable"}


def test_a_reason_cannot_forge_summary_lines(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    reason = "need help\nisolation: container\nrunner: other-box"
    body = place(setup, admin, reason=reason).json()
    summary = setup.owner.get(f"/requests/{_request_of(body)}").json()["summary"]
    fields = [line.split(":", 1)[0] for line in summary.splitlines()]
    assert fields.count("isolation") == 1 and fields.count("runner") == 1
    assert "reason: need help isolation: container runner: other-box" in summary


def test_a_stop_is_never_refused(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")  # closing now
    stop = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{body['id']}", {"desired": "stopped"}
    )
    assert stop.status_code == 200 and stop.json()["active"] is True
    report(setup, body, 2, state="stopped", reason="stopped_by_hub")
    closed = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{body['id']}", {"desired": "stopped"}
    )
    assert closed.status_code == 200 and closed.json()["active"] is False


def test_creating_needs_a_live_runner_and_an_open_project_whatever_desired_says(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = admin_agent(make_client, setup)
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "direct"}, "reason": "x"}
    )
    setup.owner.patch("/projects/maintainer/maity", {"state": "archived", "reason": "over"})
    archived = place(setup, desired="stopped")
    assert (archived.status_code, error(archived)) == (409, "project_closed")
    setup.owner.patch("/projects/maintainer/maity", {"state": "build", "reason": "again"})
    setup.owner.post(f"/runners/{setup.runner.id}/revoke")
    revoked = place(setup, admin, desired="stopped", reason="why")
    assert (revoked.status_code, error(revoked)) == (409, "runner_revoked")


def test_closing_at_once_tells_a_running_agent(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1)
    setup.owner.delete(f"/runners/{setup.runner.id}")
    assert len(events_of(setup, "agent_stop_requested")) == 1


def test_deleting_with_an_open_change_proposal_stops_the_uniform_way(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = admin_agent(make_client, setup)
    body = placed(setup)
    report(setup, body, 1)
    proposed = admin.patch(
        f"/projects/maintainer/maity/placements/{body['id']}",
        {"stop_grace_seconds": 30, "reason": "r"},
    ).json()
    deleted = setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").json()
    assert (deleted["active"], deleted["desired"]) == (True, "stopped")
    assert len(events_of(setup, "agent_stop_requested")) == 1
    request = setup.owner.get(f"/requests/{_request_of(proposed)}").json()
    assert request["status"] == "withdrawn"


def test_after_a_final_failure_delete_closes_at_once(setup: Setup) -> None:
    body = placed(setup)
    report(setup, body, 1, state="failed", reason="crash_loop")
    deleted = setup.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}").json()
    assert (deleted["active"], deleted["closed_reason"]) == (False, "removed")


def test_a_go_checks_the_rules_as_they_are_now(setup: Setup, make_client: ClientFactory) -> None:
    admin = admin_agent(make_client, setup)
    body = place(setup, admin, reason="r").json()
    setup.owner.post(f"/runners/{setup.runner.id}/revoke")
    go = setup.owner.post(f"/requests/{_request_of(body)}/answer", {"reply_id": "go"})
    assert (go.status_code, error(go)) == (409, "runner_revoked")
    request = setup.owner.get(f"/requests/{_request_of(body)}").json()
    assert request["status"] == "open" and get(setup, body["id"])["approval"]["status"] == "pending"


def test_a_removed_proposers_requests_are_withdrawn(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = admin_agent(make_client, setup)
    body = place(setup, admin, reason="r").json()
    setup.owner.delete(f"/projects/maintainer/maity/members/{admin.id}")
    request = setup.owner.get(f"/requests/{_request_of(body)}").json()
    assert request["status"] == "withdrawn"
    assert get(setup, body["id"])["closed_reason"] == "withdrawn"


def test_the_owners_stop_on_a_pending_proposal_turns_it_down(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = admin_agent(make_client, setup)
    body = place(setup, admin, reason="r").json()
    stopped = setup.owner.patch(
        f"/projects/maintainer/maity/placements/{body['id']}", {"desired": "stopped"}
    )
    assert (stopped.json()["active"], stopped.json()["closed_reason"]) == (False, "withdrawn")
    request = setup.owner.get(f"/requests/{_request_of(body)}").json()
    assert request["status"] == "withdrawn"


def test_removing_the_boss_clears_a_new_profiles_stored_reports_to(
    setup: Setup, make_client: ClientFactory
) -> None:
    boss = flow.agent(make_client, setup.owner)
    body = placed(
        setup,
        agent={"handle": "agent-n", "display_name": "Agent N"},
        reports_to=boss.id,
    )
    assert setup.owner.delete(f"/projects/maintainer/maity/members/{boss.id}").status_code == 200
    with setup.engine.connect() as conn:
        row = conn.execute(select(t.placement).where(t.placement.c.id == body["id"])).one()
    assert row.new_profile["reports_to"] is None
    assert get(setup, body["id"])["generation"] == body["generation"]  # nothing to re-read


def test_a_deleted_profile_s_placement_closes_and_none_follows(setup: Setup) -> None:
    """§6.3: a placement makes the profile in use; the cascade closes it with
    `membership_removed`; a deleted profile is never placed again."""
    first = placed(setup)
    headers = {"X-CSRF-Token": setup.owner.csrf}
    url = f"/api/v1/agents/{setup.agent.id}"
    refused = setup.owner.client.delete(url, headers=headers)
    assert refused.json()["error"]["details"]["placements"] == [first["id"]]
    assert setup.owner.client.delete(f"{url}?cascade=true", headers=headers).status_code == 200
    closed = setup.owner.get(f"/projects/maintainer/maity/placements/{first['id']}").json()
    assert closed["closed_reason"] == "membership_removed"
    assert place(setup).status_code == 404


def test_a_placement_its_proposer_leaves_behind_closes_when_they_leave(setup: Setup) -> None:
    """docs/api.md §6.2: the placements a leaving human created that made no membership yet
    are closed, so no runner outlives the person who set it going."""
    with setup.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    pal = factory.human(setup.engine, "pal")
    factory.membership(setup.engine, project_id, "member", human_id=pal)
    pending = placed(setup, agent={"handle": "agent-pal", "display_name": "Agent Pal"})
    kept = placed(setup, agent={"id": setup.agent.id}, workspace={"clone": "kept"})
    with setup.engine.begin() as conn:  # the person who proposed the new profile is pal
        conn.execute(
            update(t.placement).where(t.placement.c.id == pending["id"]).values(created_by=pal)
        )
    left = setup.owner.delete(f"/projects/maintainer/maity/members/{pal}")
    assert left.status_code == 200, left.text
    with setup.engine.connect() as conn:
        rows = {r.id: r for r in conn.execute(select(t.placement))}
    assert rows[pending["id"]].active is None
    assert rows[pending["id"]].closed_reason == "withdrawn"
    assert rows[kept["id"]].active is True  # another person's, and it has its membership


def test_a_new_profile_cannot_have_a_handle_that_speaks_for_the_hub(setup: Setup) -> None:
    refused = place(setup, agent={"handle": "hub", "display_name": "Looks official"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"handle": "reserved"}


@pytest.mark.parametrize("handle", ["hum-0123456789ab", "agt-zyxwvtsrqpnm"])
def test_a_new_profile_cannot_have_an_id_shaped_handle(setup: Setup, handle: str) -> None:
    """A placement that creates a profile is held to the shape as every other path (§6.24)."""
    refused = place(setup, agent={"handle": handle, "display_name": "Shaped"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"handle": "reserved"}


@pytest.mark.parametrize("caller", ["runner_owner", "proposing_agent"])
def test_an_existing_member_of_another_owner_is_not_yours(
    setup: Setup, make_client: ClientFactory, caller: str
) -> None:
    # §15.6: with `{"id"}` the calling human owns the profile, and an agent with
    # `agents:propose` names only a profile its own human owns; otherwise `not_yours` and no
    # placement. Another human's agent, a member of the project, on the owner's runner.
    other = flow.human(make_client, setup.engine, "someone")
    with setup.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    theirs = factory.agent(setup.engine, project_id, other.id)
    who = setup.owner if caller == "runner_owner" else admin_agent(make_client, setup)
    response = place(setup, who, agent={"id": theirs.agent_id}, reason="theirs")
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {"agent.id": "not_yours"}
    with setup.engine.connect() as conn:
        assert conn.execute(select(t.placement.c.id)).first() is None


# --- a profile that is not a member yet (§15.6) ---------------------------------------------


def _own_profile(who: flow.Human, handle: str = "agent-own") -> str:
    made = who.post("/agents", {"handle": handle, "display_name": "Own agent"})
    assert made.status_code == 201, made.text
    agent_id: str = made.json()["id"]
    return agent_id


def _stored(s: Setup, placement_id: str) -> Any:
    with s.engine.connect() as conn:
        return conn.execute(select(t.placement).where(t.placement.c.id == placement_id)).one()


def _as_member_with_member_agents(s: Setup, **project: Any) -> None:
    """The runner's owner as a member with trust `member` under "Bringing your own agent"
    (§3.1); the runner stays attached, as an admin attached it before."""
    with s.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == s.owner.id).values(trust="member")
        )
        conn.execute(update(t.project).values(member_agents="on", **project))


def test_a_profile_not_yet_a_member_is_placed_with_a_first_joins_fields(setup: Setup) -> None:
    agent_id = _own_profile(setup.owner)
    body = placed(
        setup, agent={"id": agent_id}, role="reviewer", briefing="Review it.", subagents=True
    )
    assert body["agent"]["id"] == agent_id and body["agent"]["handle"] == "agent-own"
    assert body["briefing"] == "Review it." and body["instance"] is None
    row = _stored(setup, body["id"])
    assert (row.agent_id, row.membership_id, row.new_handle) == (agent_id, None, None)
    assert row.new_profile["trust"] == "member" and row.new_profile["role"] == "reviewer"
    assert row.new_profile["subagents"] is True


def test_an_agent_never_admits_a_profile(setup: Setup, make_client: ClientFactory) -> None:
    agent_id = _own_profile(setup.owner)  # its own human's
    response = place(setup, admin_agent(make_client, setup), agent={"id": agent_id}, reason="in")
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {"agent.id": "not_a_member"}


def test_another_owners_profile_that_is_not_a_member_is_not_yours(
    setup: Setup, make_client: ClientFactory
) -> None:
    other = flow.human(make_client, setup.engine, "someone")
    response = place(setup, agent={"id": _own_profile(other, "theirs")})
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {"agent.id": "not_yours"}
    with setup.engine.connect() as conn:
        assert conn.execute(select(t.placement.c.id)).first() is None


def test_only_an_owner_admits_a_profile_with_trust_admin(setup: Setup) -> None:
    agent_id = _own_profile(setup.owner)
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == setup.owner.id)
            .values(trust="admin")
        )
    refused = place(setup, agent={"id": agent_id}, trust="admin")
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "owner_only"


def test_a_member_admits_an_agent_of_their_own_within_the_member_rule(setup: Setup) -> None:
    # §15.6 with §3.1 "Bringing your own agent": no members:admin needed, the join's limits.
    agent_id = _own_profile(setup.owner)
    _as_member_with_member_agents(setup)
    over = place(setup, agent={"id": agent_id}, areas=["hub"])
    assert over.status_code == 403, over.text
    assert over.json()["error"]["details"] == {"reason": "member_join_limit", "field": "areas"}
    assert (
        place(setup, agent={"id": agent_id}, trust="admin").json()["error"]["details"]["field"]
        == "trust"
    )
    body = placed(setup, agent={"id": agent_id})
    row = _stored(setup, body["id"])
    with setup.engine.connect() as conn:
        mine = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == setup.owner.id)
        ).scalar_one()
    assert row.created_by == setup.owner.id and row.new_profile["reports_to"] == mine
    assert body["approval"]["status"] == "approved"
    # A member placed by id still needs members:admin.
    refused = place(setup)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "members:admin"}


def test_a_members_placement_counts_as_the_profiles_open_first_join(setup: Setup) -> None:
    # The owner already holds setup.agent; with member_agents_max 2 one more profile fits,
    # and the placement holds that slot as its open first join (§3.1, §15.6).
    first, second = _own_profile(setup.owner, "first"), _own_profile(setup.owner, "second")
    _as_member_with_member_agents(setup, member_agents_max=2)
    placed(setup, agent={"id": first})
    refused = place(setup, agent={"id": second})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "member_agents_max"
    assert place(setup, agent={"id": first}).status_code == 201  # the same profile again


def test_without_member_agents_a_member_admits_nothing(setup: Setup) -> None:
    agent_id = _own_profile(setup.owner)
    _as_member_with_member_agents(setup)
    with setup.engine.begin() as conn:
        conn.execute(update(t.project).values(member_agents="off"))
    refused = place(setup, agent={"id": agent_id})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "members:admin"}  # as before


def test_a_member_changes_an_admitting_placement_only_as_its_profiles_owner(setup: Setup) -> None:
    # §15.6: "Bringing your own agent" covers creating the placement only. A spec change
    # still needs members:admin and the runner; `desired` stays the profile owner's.
    agent_id = _own_profile(setup.owner)
    _as_member_with_member_agents(setup)
    body = placed(setup, agent={"id": agent_id})
    path = f"/projects/maintainer/maity/placements/{body['id']}"
    refused = setup.owner.patch(path, {"stop_grace_seconds": 30})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"scope": "members:admin"}
    assert _stored(setup, body["id"]).stop_grace_seconds != 30
    for desired in ("stopped", "running"):
        changed = setup.owner.patch(path, {"desired": desired})
        assert changed.status_code == 200, changed.text
        assert changed.json()["desired"] == desired


@pytest.mark.parametrize("field", [{"trust": "member"}, {"briefing": "x"}, {"subagents": True}])
def test_a_member_by_id_takes_no_join_fields(setup: Setup, field: dict[str, Any]) -> None:
    refused = place(setup, **field)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {next(iter(field)): "not_with_agent_id"}


def test_a_replay_shows_a_placement_only_while_the_agent_still_sees_it(
    setup: Setup, make_client: ClientFactory
) -> None:
    admin = admin_agent(make_client, setup)
    setup.owner.patch(
        "/projects/maintainer/maity", {"policy": {"spawn_requests": "direct"}, "reason": "go"}
    )
    other_agent = flow.agent(make_client, setup.owner)
    allow_instances(setup.engine, other_agent.id, 2)
    path = "/api/v1/projects/maintainer/maity/placements"
    body = {"agent": {"id": other_agent.id}, "runner": setup.runner.id, "harness": "claude-code"}
    headers = admin.auth | {"Idempotency-Key": "placement-replay-0001"}
    first = admin.client.post(path, json={**body, "reason": "go"}, headers=headers)
    assert first.status_code == 201, first.text
    trust, role = factory.trust_and_role("member")
    with setup.engine.begin() as conn:  # no longer `agents:propose`: the GET refuses it
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == admin.id)
            .values(trust=trust, role=role, role_base=role)
        )
    placement = first.json()["id"]
    assert admin.get(f"/projects/maintainer/maity/placements/{placement}").status_code == 404
    again = admin.client.post(path, json={**body, "reason": "go"}, headers=headers)
    assert again.status_code == 404, again.text


# --- only the runner's owner places agents on it (§15.4, §15.6) -------------------------


def _theirs(make_client: ClientFactory, s: Setup) -> tuple[flow.Human, flow.Agent, flow.Agent]:
    """A second human with `members:admin` who does not own the runner, an agent of theirs,
    and an agent of theirs that may propose (role `ops`, §2.3)."""
    other = member(make_client, s.engine, "admin")
    theirs = flow.agent(make_client, other, role="member")
    allow_instances(s.engine, theirs.id, 2)  # its joined clone and a placement's
    return (other, theirs, flow.agent(make_client, other, role="ops"))


def _reason(response: Any) -> Any:
    return (response.status_code, response.json()["error"]["details"].get("reason"))


def test_nobody_off_the_runners_side_places_starts_or_changes(
    setup: Setup, make_client: ClientFactory
) -> None:
    other, theirs, their_admin = _theirs(make_client, setup)
    path = "/projects/maintainer/maity/placements"
    assert _reason(place(setup, other, agent={"id": theirs.id})) == (403, "runner_owner_only")
    proposed = place(setup, their_admin, agent={"id": theirs.id}, reason="r")
    assert _reason(proposed) == (403, "runner_owner_only")
    body = placed(setup)
    one = f"{path}/{body['id']}"
    for who in (other, their_admin):
        assert _reason(who.patch(one, {"model": "opus", "reason": "r"})) == (
            403,
            "runner_owner_only",
        )
        assert _reason(who.post(f"{one}/restart")) == (403, "runner_owner_only")
    assert _reason(their_admin.patch(one, {"desired": "running"})) == (403, "runner_owner_only")
    # The safe direction stays open to an agent that may propose (§15.6).
    kept = their_admin.patch(one, {"workspace_retention": "24h"})
    assert kept.status_code == 200, kept.text
    stopped = their_admin.patch(one, {"desired": "stopped"})
    assert stopped.status_code == 200 and stopped.json()["desired"] == "stopped"
    # An admin human off the runner's side does not stop it: not their runner, nor agent.
    assert other.patch(one, {"desired": "stopped"}).status_code == 403
    assert their_admin.delete(one).status_code == 200


def test_the_runner_owners_agent_proposes_and_the_owner_alone_says_go(
    setup: Setup, make_client: ClientFactory
) -> None:
    other = member(make_client, setup.engine, "admin")
    body = place(setup, admin_agent(make_client, setup), reason="r").json()
    request_id = body["approval"]["request_id"]
    # A project admin who is not the runner's owner never sees or answers it.
    assert other.get(f"/requests/{request_id}").status_code == 404
    assert other.post(f"/requests/{request_id}/answer", {"reply_id": "go"}).status_code == 404
    go = setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert get(setup, body["id"])["approval"]["status"] == "approved"


def test_the_owners_list_shows_every_placement_on_the_runner(
    setup: Setup, make_client: ClientFactory
) -> None:
    other = member(make_client, setup.engine, "admin")
    body = placed(setup)
    listed = setup.owner.get(f"/runners/{setup.runner.id}/placements")
    assert listed.status_code == 200, listed.text
    [line] = listed.json()["items"]
    assert set(line) == {
        "id",
        "project",
        "agent",
        "instance",  # null until the pickup; tells two instances of one agent apart (§15.3)
        "desired",
        "state",
        "foreign",
        "created_at",
    }
    assert line["instance"] is None
    assert (line["id"], line["project"], line["foreign"]) == (body["id"], "maintainer/maity", False)
    assert line["agent"] == {"handle": body["agent"]["handle"]} and line["state"] is None
    # Owner-only: a project admin who sees the runner gets `not_found`.
    assert setup.owner.get(f"/runners/{setup.runner.id}").status_code == 200
    assert other.get(f"/runners/{setup.runner.id}/placements").status_code == 404


def test_a_runner_owner_outside_the_project_stops_and_removes_only(
    setup: Setup, make_client: ClientFactory
) -> None:
    other, theirs, _ = _theirs(make_client, setup)
    their_runner = paired(make_client, other)
    assert attach(other, their_runner).status_code in (200, 201)
    assert hello(make_client(), their_runner).status_code == 200
    created = other.post(
        "/projects/maintainer/maity/placements",
        {"agent": {"id": theirs.id}, "runner": their_runner.id, "harness": "claude-code"},
    )
    assert created.status_code == 201, created.text
    one = f"/projects/maintainer/maity/placements/{created.json()['id']}"
    with setup.engine.begin() as conn:  # they leave the project; their runner stays attached
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == other.id).values(active=None)
        )
    assert other.get(one).status_code == 404
    assert other.patch(one, {"model": "opus"}).status_code == 404
    assert other.patch(one, {"desired": "running"}).status_code == 404
    [line] = other.get(f"/runners/{their_runner.id}/placements").json()["items"]
    assert line["id"] == created.json()["id"]
    stopped = other.patch(one, {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text
    assert set(stopped.json()) == set(line) and stopped.json()["desired"] == "stopped"
    removed = other.delete(one)
    assert removed.status_code == 200, removed.text
    assert get(setup, created.json()["id"])["closed_reason"] in (None, "removed")
    # Anyone else outside the project still gets `not_found`.
    stranger = flow.human(make_client, setup.engine, "stranger")
    assert stranger.delete(one).status_code == 404


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_a_runner_owner_outside_the_project_replays_their_own_stop_and_removal(
    setup: Setup, make_client: ClientFactory, method: str
) -> None:
    """A repeat with the same Idempotency-Key answers what the first call did (§1.5): the
    runner owner's line, though they read nothing else of the project."""
    other, theirs, _ = _theirs(make_client, setup)
    their_runner = paired(make_client, other)
    assert attach(other, their_runner).status_code in (200, 201)
    assert hello(make_client(), their_runner).status_code == 200
    created = other.post(
        "/projects/maintainer/maity/placements",
        {"agent": {"id": theirs.id}, "runner": their_runner.id, "harness": "claude-code"},
    )
    assert created.status_code == 201, created.text
    url = f"/api/v1/projects/maintainer/maity/placements/{created.json()['id']}"
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == other.id).values(active=None)
        )
    headers = {"X-CSRF-Token": other.csrf, "Idempotency-Key": f"outside-owner-{method}-0001"}
    body = {"desired": "stopped"} if method == "PATCH" else None
    first = other.client.request(method, url, json=body, headers=headers)
    again = other.client.request(method, url, json=body, headers=headers)
    assert first.status_code == 200, first.text
    assert again.status_code == 200, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == first.json()
    # The key is theirs: a stranger with it replays nothing of the placement.
    stranger = flow.human(make_client, setup.engine, "stranger")
    taken = stranger.client.request(
        method, url, json=body, headers={**headers, "X-CSRF-Token": stranger.csrf}
    )
    assert taken.status_code == 404, taken.text


def test_a_consent_filed_before_the_rule_is_the_runner_owners_too(
    setup: Setup, make_client: ClientFactory
) -> None:
    other = member(make_client, setup.engine, "admin")
    body = place(setup, admin_agent(make_client, setup), reason="r").json()
    request_id = body["approval"]["request_id"]
    with setup.engine.begin() as conn:  # as it was filed before: a project request
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(personal=False, to_kind="owner", to_human=None)
        )
    path = f"/projects/maintainer/maity/requests/{request_id}/answer"
    assert _reason(other.post(path, {"reply_id": "go"})) == (403, "runner_owner_only")
    go = setup.owner.post(path, {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert get(setup, body["id"])["approval"]["status"] == "approved"


def test_the_profiles_owner_ends_a_foreign_placement_and_places_again(
    setup: Setup, make_client: ClientFactory
) -> None:
    other, theirs, _ = _theirs(make_client, setup)
    their_runner = paired(make_client, other)
    assert attach(other, their_runner).status_code in (200, 201)
    assert hello(make_client(), their_runner).status_code == 200
    path = "/projects/maintainer/maity/placements"
    payload = {"agent": {"id": theirs.id}, "runner": their_runner.id, "harness": "claude-code"}
    first = other.post(path, payload)
    assert first.status_code == 201, first.text
    with setup.engine.begin() as conn:  # as one placed before the rule, on the owner's runner
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == first.json()["id"])
            .values(runner_id=setup.runner.id)
        )
    one = f"{path}/{first.json()['id']}"
    assert get(setup, first.json()["id"])["foreign"] is True
    assert _reason(other.post(f"{one}/restart")) == (403, "runner_owner_only")
    ended = other.delete(one)
    assert ended.status_code == 200, ended.text
    again = other.post(path, payload)
    assert again.status_code == 201, again.text
    assert again.json()["foreign"] is False
