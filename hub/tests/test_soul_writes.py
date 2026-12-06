"""The agent writes its own soul; the owner reads every version, edits and rolls it back (§19.1)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_memory import put_soul


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def write(agent: flow.Agent, markdown: str, base_version: Any, **headers: str) -> Any:
    body: dict[str, Any] = {"markdown": markdown}
    if base_version is not None:
        body["base_version"] = base_version
    return agent.client.put(
        "/api/v1/me/soul", json=body, headers=agent.auth | (headers or agent.key())
    )


def rollback(owner: flow.Human, agent_id: str, version: int) -> Any:
    return owner.post(f"/agents/{agent_id}/soul/rollback", {"version": version})


def owner_put(owner: flow.Human, agent_id: str, markdown: str, base_version: int) -> Any:
    return owner.client.put(
        f"/api/v1/agents/{agent_id}/soul",
        json={"markdown": markdown, "base_version": base_version},
        headers={"X-CSRF-Token": owner.csrf},
    )


def notices(owner: flow.Human, status: str = "open") -> list[dict[str, Any]]:
    items = owner.get("/requests", params={"status": status}).json()["items"]
    return [r for r in items if r.get("filed_by") == "hub" and r["title"].endswith("its soul")]


def events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def test_an_agent_writes_on_the_current_version_and_its_owner_gets_one_notice(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    session = agent.resume().json()["session"]["id"]
    response = write(agent, "I prefer small pull requests.", 0)
    assert response.status_code == 200, response.text
    soul = response.json()
    assert soul["version"] == 1 and soul["markdown"] == "I prefer small pull requests."
    assert soul["rollback_of"] is None and soul["confirmed_by"] is None
    by = soul["by"]
    assert by["kind"] == "agent" and by["id"] == agent.id and by["member_id"] == agent.id
    assert by["instance"] == agent.instance and by["project"] == "maintainer/maity"
    assert by["session_id"] == session
    assert agent.get("/me/soul").json() == soul
    [notice] = notices(owner)
    assert notice["class"] == "info" and notice["to"] == f"profile_owner:{agent.id}"
    assert [o["id"] for o in notice["options"]] == ["seen"]
    assert notice["title"].endswith(" changed its soul") and notice["summary"] == "Version 0 -> 1"
    assert notice["has_proposal"] is True and "soul_change" not in notice  # only its detail
    change = owner.get(f"/requests/{notice['id']}").json()["soul_change"]
    assert change["seen_version"] == 0 and change["version"] == 1
    assert change["old"] == "" and change["new"] == "I prefer small pull requests."
    assert "+I prefer small pull requests." in change["diff"]
    changed = events(migrated, "soul_changed")
    assert [e.payload["version"] for e in changed] == [1]
    assert changed[0].payload["rollback_of"] is None
    for event in events(migrated, "request_created"):  # the notice's event: ids and status only
        assert "small pull requests" not in json.dumps(event.payload)


def test_a_second_version_before_the_owner_has_seen_it_updates_the_notice(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "First text.", 0).status_code == 200
    [first] = notices(owner)
    second = write(agent, "Second text.", 1)
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 2
    [notice] = notices(owner)
    assert notice["id"] == first["id"] and notice["summary"] == "Version 0 -> 2"
    change = owner.get(f"/requests/{notice['id']}").json()["soul_change"]
    assert change["seen_version"] == 0 and change["old"] == ""  # what the owner last saw
    assert change["version"] == 2 and change["new"] == "Second text."
    assert "First text." not in change["diff"]


def test_a_version_after_the_owner_saw_the_notice_files_a_new_one(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "First text.", 0).status_code == 200
    [first] = notices(owner)
    assert owner.post(f"/requests/{first['id']}/answer", {"reply_id": "seen"}).status_code == 200
    assert write(agent, "Second text.", 1).status_code == 200
    [notice] = notices(owner)
    assert notice["id"] != first["id"]
    change = owner.get(f"/requests/{notice['id']}").json()["soul_change"]
    assert (change["seen_version"], change["old"]) == (1, "First text.")
    assert (change["version"], change["new"]) == (2, "Second text.")


def test_a_stale_base_version_is_a_conflict_and_writes_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "First text.", 0).status_code == 200
    stale = write(agent, "Written on version 0.", 0)
    assert stale.status_code == 409, stale.text
    error = stale.json()["error"]
    assert error["code"] == "conflict"
    assert error["details"] == {"current_version": 1, "base_version": 0}
    assert agent.get("/me/soul").json()["markdown"] == "First text."
    assert len(events(migrated, "soul_changed")) == 1
    owner_stale = owner_put(owner, agent.id, "Owner on 0.", 0)
    assert owner_stale.status_code == 409
    assert owner_stale.json()["error"]["details"] == {"current_version": 1, "base_version": 0}


def test_base_version_is_required_of_the_agent_and_optional_for_the_owner(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "No base.", None).status_code == 400
    assert put_soul(owner, agent.id, "The owner, without a base.").status_code == 200
    assert owner_put(owner, agent.id, "The owner, on 1.", 1).json()["version"] == 2
    assert notices(owner) == []  # the owner's versions file nothing


def test_an_owner_rollback_is_a_new_version_and_files_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "First text.", 0).status_code == 200
    assert write(agent, "Second text.", 1).status_code == 200
    [notice] = notices(owner)
    response = rollback(owner, agent.id, 1)
    assert response.status_code == 200, response.text
    soul = response.json()
    assert soul["version"] == 3 and soul["markdown"] == "First text."
    assert soul["rollback_of"] == 1 and soul["by"]["kind"] == "human"
    [still] = notices(owner)  # no new notice, and the open one is as it was
    assert still["id"] == notice["id"] and still["summary"] == "Version 0 -> 2"
    versions = owner.get(f"/agents/{agent.id}/soul/versions").json()
    assert [v["version"] for v in versions["items"]] == [3, 2, 1]
    assert versions["items"][0]["rollback_of"] == 1 and versions["next_cursor"] is None
    assert events(migrated, "soul_changed")[-1].payload["rollback_of"] == 1
    emptied = rollback(owner, agent.id, 0).json()
    assert (emptied["markdown"], emptied["version"], emptied["rollback_of"]) == ("", 4, 0)


def test_a_rollback_to_a_version_the_soul_never_had_is_invalid(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    refused = rollback(owner, agent.id, 1)
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"version": "unknown"}
    assert rollback(owner, agent.id, -1).status_code == 400
    assert agent.post(f"/agents/{agent.id}/soul/rollback", {"version": 0}).status_code == 403


def test_the_agent_reads_its_versions_paged(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    for base in range(3):
        assert write(agent, f"text {base}", base).status_code == 200
    first = agent.get("/me/soul/versions", params={"limit": 2}).json()
    assert [v["version"] for v in first["items"]] == [3, 2] and first["next_cursor"] == "2"
    rest = agent.get("/me/soul/versions", params={"limit": 2, "cursor": "2"}).json()
    assert [v["version"] for v in rest["items"]] == [1] and rest["next_cursor"] is None
    assert agent.get("/me/soul/versions", params={"cursor": "x"}).status_code == 400
    assert owner.get("/me/soul/versions").status_code == 403


def test_an_isolated_agent_writes_no_soul(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(isolated_since=clock.now())
        )
    refused = write(agent, "Isolated.", 0)
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "isolated"
    assert put_soul(owner, agent.id, "x").json()["version"] == 1  # nothing was written


def test_a_guest_writes_its_soul_and_a_human_cannot_use_the_agents_route(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    guest = flow.agent(make_client, owner, role="guest")
    assert write(guest, "A guest's soul.", 0).status_code == 200
    refused = owner.client.put(
        "/api/v1/me/soul",
        json={"markdown": "x", "base_version": 0},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert refused.status_code == 403


def test_the_notice_reaches_an_owner_outside_every_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    outside = flow.human(make_client, migrated, "outside")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    stored = factory.agent(migrated, project_id, outside.id)
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    assert write(agent, "Seen from outside.", 0).status_code == 200
    assert notices(owner) == []
    [notice] = notices(outside)
    assert outside.get(f"/requests/{notice['id']}").json()["soul_change"]["version"] == 1


def test_an_instance_in_two_projects_writes_once_and_both_hear_of_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    flow.project(owner, "second")
    sibling = flow.agent(make_client, owner, "second", agent={"id": agent.id})
    assert write(agent, "From the first.", 0).status_code == 200
    assert write(sibling, "From the second.", 1).status_code == 200
    changed = events(migrated, "soul_changed")
    assert len(changed) == 4 and len({e.project_id for e in changed}) == 2  # two in each
    [notice] = notices(owner)  # one notice, kept in the project it was filed in
    assert notice["summary"] == "Version 0 -> 2"


def test_a_replayed_write_answers_the_version_it_wrote(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    key = {"Idempotency-Key": "soul-put-replay-key-0001"}
    first = write(agent, "one", 0, **key)
    assert first.status_code == 200
    assert put_soul(owner, agent.id, "two").status_code == 200
    replay = write(agent, "one", 0, **key)
    assert replay.status_code == 200 and replay.json() == first.json()
    assert len(notices(owner)) == 1
