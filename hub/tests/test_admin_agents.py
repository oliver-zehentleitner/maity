"""docs/api.md §2.3 ᵃ and "What no agent may do": an admin agent manages the agent
memberships below it; every agent is refused what is a human's (`humans_only`)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def patch(who: Any, member_id: str, body: dict[str, Any]) -> Any:
    return who.patch(f"/projects/maintainer/maity/members/{member_id}", body)


def events_of(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def reason(response: Any) -> Any:
    return response.json()["error"]["details"].get("reason")


def test_an_admin_agent_manages_a_member_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    boss = flow.agent(make_client, owner)
    changed = patch(
        admin,
        member.id,
        {"areas": ["web/"], "reports_to": boss.id, "briefing": "the web", "role": "reviewer"},
    )
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert (body["areas"], body["reports_to"], body["role"]) == (["web/"], boss.id, "reviewer")
    [event] = events_of(migrated, "member_changed_by_agent")
    assert event.audience == ["trust:owner"]
    assert event.payload == {
        "member_id": member.id,
        "change": "role",
        "old": "coder",
        "new": "reviewer",
        "actor": admin.id,
    }


@pytest.mark.parametrize("role", ["member", "reviewer", "proxy", "admin"])
def test_no_agent_touches_a_humans_membership(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, role: str
) -> None:
    agent = flow.agent(make_client, owner, role=role)
    second = flow.human(make_client, migrated, "second")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=second.id)
    for target in (owner.id, second.id):
        for body in ({"trust": "member"}, {"areas": ["x/"]}, {"paused": {"reason": "x"}}):
            refused = patch(agent, target, body)
            assert (refused.status_code, reason(refused)) == (403, "humans_only"), body
        removed = agent.client.delete(
            f"/api/v1/projects/maintainer/maity/members/{target}", headers=agent.auth | agent.key()
        )
        assert (removed.status_code, reason(removed)) == (403, "humans_only")


@pytest.mark.parametrize("role", ["member", "reviewer", "proxy", "admin"])
@pytest.mark.parametrize(
    "body",
    [
        {"policy": {"spawn_consent_by": "role"}, "reason": "x"},
        {"policy": {"signing": "required"}, "reason": "x"},
        {"policy": {"tag_authority": "capability"}, "reason": "x"},
        {"policy": {"spawn_requests": "direct"}, "reason": "x"},
        {"rules_markdown": "agents rule"},
        {"state": "archived", "reason": "x"},
    ],
)
def test_no_agent_changes_what_humans_decide(
    owner: flow.Human, make_client: ClientFactory, role: str, body: dict[str, Any]
) -> None:
    agent = flow.agent(make_client, owner, role=role)
    refused = agent.patch("/projects/maintainer/maity", body)
    assert (refused.status_code, reason(refused)) == (403, "humans_only")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"capabilities": ["tag"]}, "humans_only"),
        ({"role": "proxy"}, "humans_only"),
        ({"trust": "admin"}, "humans_only"),
        ({"trust": "owner"}, "humans_only"),
    ],
)
def test_an_admin_agent_sets_no_humans_lever(
    owner: flow.Human, make_client: ClientFactory, body: dict[str, Any], expected: str
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    refused = patch(admin, member.id, body)
    assert (refused.status_code, reason(refused)) == (403, expected)


def test_an_admin_agent_manages_neither_itself_nor_its_peers(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    other_admin = flow.agent(make_client, owner, role="admin")
    proxy = flow.agent(make_client, owner, role="proxy")
    for target in (admin, other_admin, proxy):
        refused = patch(admin, target.id, {"areas": ["x/"]})
        assert refused.status_code == 403
        assert refused.json()["error"]["details"] == {"scope": "members:admin"}, target.id


def test_a_reviewers_role_change_waits_for_the_owners_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    waiting = patch(admin, reviewer.id, {"role": "coder", "areas": ["docs/"]})
    assert waiting.status_code == 202, waiting.text
    request = waiting.json()
    assert (request["class"], request["status"]) == ("consent", "open")
    assert request["title"].startswith("Change ") and request["title"].endswith(" to member coder")
    unchanged = owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()
    assert (unchanged["role"], unchanged["areas"]) == ("reviewer", [])  # the whole PATCH waits
    other = flow.agent(make_client, owner, role="admin")
    by_agent = other.post(
        f"/projects/maintainer/maity/requests/{request['id']}/answer", {"reply_id": "go"}
    )
    assert (by_agent.status_code, reason(by_agent)) == (403, "humans_only")
    go = owner.post(
        f"/projects/maintainer/maity/requests/{request['id']}/answer", {"reply_id": "go"}
    )
    assert go.status_code == 200, go.text
    applied = owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()
    assert (applied["role"], applied["areas"]) == ("coder", ["docs/"])
    [event] = events_of(migrated, "member_changed_by_agent")
    assert (event.payload["actor"], event.payload["request_id"]) == (admin.id, request["id"])
    assert event.actor_membership is not None  # the agent, not the approving human


def _handle(engine: Engine, agent_id: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent_id)
        ).scalar_one()
    return found


def test_no_changes_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    request = patch(admin, reviewer.id, {"paused": {"reason": "quota"}}).json()
    # Named by handle, the asker too, never by member id (tsk-kj17zr6m1mv2 item 4).
    name = _handle(migrated, reviewer.id)
    assert request["title"] == f"Pause {name}"
    assert request["summary"] == (
        f"{_handle(migrated, admin.id)} asks for this change of {name}'s membership."
    )
    owner.post(f"/projects/maintainer/maity/requests/{request['id']}/answer", {"reply_id": "no"})
    assert owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()["paused"] is None


def test_the_arbiters_role_waits_too(owner: flow.Human, make_client: ClientFactory) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    arbiter = flow.agent(make_client, owner)
    owner.patch(
        "/projects/maintainer/maity", {"policy": {"contract_arbiter": arbiter.id}, "reason": "x"}
    )
    assert patch(admin, arbiter.id, {"role": "reviewer"}).status_code == 202
    assert patch(admin, arbiter.id, {"areas": ["cli/"]}).status_code == 200  # no consent


def test_a_removal_always_waits_and_is_done_on_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    waiting = admin.client.delete(
        f"/api/v1/projects/maintainer/maity/members/{member.id}", headers=admin.auth | admin.key()
    )
    assert waiting.status_code == 202, waiting.text
    request = waiting.json()
    assert request["title"].startswith("Remove ")
    assert member.get("/me").status_code == 200  # still a member until the go
    owner.post(f"/projects/maintainer/maity/requests/{request['id']}/answer", {"reply_id": "go"})
    assert member.get("/me").headers["Maity-Error"] == "credential_revoked"
    with migrated.connect() as conn:
        revoked = conn.execute(
            select(t.credential.c.revoked_by).where(t.credential.c.id == member.credential_id)
        ).scalar()
    assert revoked == owner.id  # on the approver's authority
    [event] = events_of(migrated, "member_changed_by_agent")
    assert (event.payload["change"], event.payload["new"]) == ("removed", None)


def test_an_admin_agents_pause_and_a_humans(owner: flow.Human, make_client: ClientFactory) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    paused = patch(admin, member.id, {"paused": {"reason": "too many cards"}})
    assert paused.json()["paused"]["by"] == admin.id
    member.resume()  # an admin agent's pause outlasts the paused agent's resume
    assert owner.get(f"/projects/maintainer/maity/members/{member.id}").json()["paused"] is not None
    assert patch(admin, member.id, {"paused": None}).json()["paused"] is None  # its own: lifted
    owner.patch(f"/projects/maintainer/maity/members/{member.id}", {"paused": {"reason": "mine"}})
    for body in ({"paused": None}, {"paused": {"reason": "other"}}):
        refused = patch(admin, member.id, body)
        assert (refused.status_code, reason(refused)) == (403, "humans_only")
    assert (
        owner.get(f"/projects/maintainer/maity/members/{member.id}").json()["paused"]["by"]
        == owner.id
    )


def test_the_packet_lists_the_limited_scope_and_its_operations(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    admin_packet = admin.resume().json()
    assert "members:admin" in admin_packet["membership"]["scopes"]
    assert "PATCH /projects/maintainer/maity/members/{id}" in admin_packet["operations"]
    member_packet = member.resume().json()
    assert "members:admin" not in member_packet["membership"]["scopes"]
    assert "PATCH /projects/maintainer/maity/members/{id}" not in member_packet["operations"]


def test_a_go_applies_only_what_is_still_allowed(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    first = patch(admin, reviewer.id, {"role": "coder"}).json()["id"]
    owner.patch(
        f"/projects/maintainer/maity/members/{reviewer.id}", {"trust": "admin", "role": "proxy"}
    )
    refused = owner.post(f"/projects/maintainer/maity/requests/{first}/answer", {"reply_id": "go"})
    assert (refused.status_code, refused.headers["Maity-Error"]) == (409, "target_role_changed")
    assert owner.get(f"/projects/maintainer/maity/requests/{first}").json()["status"] == "open"
    owner.patch(
        f"/projects/maintainer/maity/members/{reviewer.id}", {"trust": "member", "role": "reviewer"}
    )
    second = patch(admin, reviewer.id, {"role": "coder"}).json()["id"]
    owner.patch(f"/projects/maintainer/maity/members/{admin.id}", {"trust": "member"})
    refused = owner.post(f"/projects/maintainer/maity/requests/{second}/answer", {"reply_id": "go"})
    assert (refused.status_code, refused.headers["Maity-Error"]) == (409, "proposer_not_admin")
    assert (
        owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()["role"] == "reviewer"
    )


def test_only_a_human_with_members_admin_gives_the_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    proxy = flow.human(make_client, migrated, "proxy")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "proxy", human_id=proxy.id)
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    request_id = patch(admin, reviewer.id, {"role": "coder"}).json()["id"]
    refused = proxy.post(
        f"/projects/maintainer/maity/requests/{request_id}/answer",
        {"reply_id": "go", "on_behalf_of": owner.id},
    )
    assert (refused.status_code, refused.json()["error"]["details"]) == (
        403,
        {"scope": "members:admin"},
    )


@pytest.mark.parametrize("pause", [{"reason": "quota"}, None])
def test_a_go_never_touches_a_pause_a_human_set_meanwhile(
    owner: flow.Human, make_client: ClientFactory, pause: Any
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    waiting = patch(admin, reviewer.id, {"paused": pause})
    assert waiting.status_code == 202, waiting.text
    owner.patch(f"/projects/maintainer/maity/members/{reviewer.id}", {"paused": {"reason": "mine"}})
    go = owner.post(
        f"/projects/maintainer/maity/requests/{waiting.json()['id']}/answer", {"reply_id": "go"}
    )
    assert (go.status_code, go.headers["Maity-Error"]) == (409, "pause_changed")
    paused = owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()["paused"]
    assert (paused["by"], paused["reason"]) == (owner.id, "mine")


def test_a_go_refuses_a_cycle_made_meanwhile(owner: flow.Human, make_client: ClientFactory) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    other = flow.agent(make_client, owner)
    waiting = patch(admin, reviewer.id, {"role": "coder", "reports_to": other.id})
    assert waiting.status_code == 202, waiting.text
    owner.patch(f"/projects/maintainer/maity/members/{other.id}", {"reports_to": reviewer.id})
    go = owner.post(
        f"/projects/maintainer/maity/requests/{waiting.json()['id']}/answer", {"reply_id": "go"}
    )
    assert go.json()["error"]["details"]["fields"] == {"reports_to": "cycle"}
    assert (
        owner.get(f"/projects/maintainer/maity/members/{reviewer.id}").json()["reports_to"] is None
    )


def test_an_admin_agent_lifts_no_other_agents_pause(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    first = flow.agent(make_client, owner, role="admin")
    second = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    assert patch(first, member.id, {"paused": {"reason": "too many cards"}}).status_code == 200
    for body in ({"paused": None}, {"paused": {"reason": "mine now"}}):
        refused = patch(second, member.id, body)
        assert refused.status_code == 403, body
    assert patch(first, member.id, {"paused": None}).status_code == 200  # its setter may


@pytest.mark.parametrize("target", ["self", "peer_admin", "proxy", "removed_peer_admin"])
def test_an_admin_agent_removes_no_one_but_member_and_reviewer_agents(
    owner: flow.Human, make_client: ClientFactory, target: str
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    other = {
        "self": admin,
        "peer_admin": flow.agent(make_client, owner, role="admin"),
        "removed_peer_admin": flow.agent(make_client, owner, role="admin", briefing="secret"),
        "proxy": flow.agent(make_client, owner, role="proxy"),
    }[target]
    if target == "removed_peer_admin":
        owner.client.delete(
            f"/api/v1/projects/maintainer/maity/members/{other.id}",
            headers={"X-CSRF-Token": owner.csrf},
        )
    refused = admin.client.delete(
        f"/api/v1/projects/maintainer/maity/members/{other.id}", headers=admin.auth | admin.key()
    )
    assert refused.status_code == 403, refused.text
    assert "secret" not in refused.text
