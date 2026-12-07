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


# --- review round 1 ------------------------------------------------------------------------------


def test_without_limit_the_version_lists_answer_every_version(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§1.6: before paging the lists answered every version, and a client that asks without
    `limit` (the dashboard) still gets them all, past 50 too."""
    agent = flow.agent(make_client, owner)
    for n in range(52):
        assert put_soul(owner, agent.id, f"text {n}").status_code == 200
    mine = agent.get("/me/soul/versions").json()
    theirs = owner.get(f"/agents/{agent.id}/soul/versions").json()
    for listed in (mine, theirs):
        assert [v["version"] for v in listed["items"]] == list(range(52, 0, -1))
        assert listed["next_cursor"] is None


def test_the_diff_keeps_a_last_line_without_a_newline_on_its_own_line(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "before", 0).status_code == 200
    [seen] = notices(owner)
    assert owner.post(f"/requests/{seen['id']}/answer", {"reply_id": "seen"}).status_code == 200
    assert write(agent, "after", 1).status_code == 200
    [notice] = notices(owner)
    diff = owner.get(f"/requests/{notice['id']}").json()["soul_change"]["diff"]
    lines = diff.splitlines()
    assert "-before" in lines and "+after" in lines
    assert lines.count("\\ No newline at end of file") == 2
    assert "-before+after" not in diff


def test_a_text_with_newlines_has_no_marker() -> None:
    from maity_hub.memory import unified_diff

    diff = unified_diff("a\nb\n", "a\nc\n", 1, 2)
    assert diff.splitlines()[-2:] == ["-b", "+c"] and "No newline" not in diff


@pytest.mark.parametrize(
    "boundary", [chr(0x2028), chr(0x2029), "\r", "\x0b", "\x0c", "\x1c", "\x85"]
)
def test_a_line_ends_at_lf_alone(boundary: str) -> None:
    """As `diff -u`: for old 'a<U+2028>b\\n' and new 'a<U+2028>c\\n' one changed line each,
    `@@ -1 +1 @@`, and no marker, since both texts end with LF."""
    from maity_hub.memory import unified_diff

    diff = unified_diff(f"a{boundary}b\n", f"a{boundary}c\n", 1, 2)
    assert diff.split("\n") == [
        "--- version 1",
        "+++ version 2",
        "@@ -1 +1 @@",
        f"-a{boundary}b",
        f"+a{boundary}c",
        "",
    ]


def test_a_crlf_line_keeps_its_cr() -> None:
    from maity_hub.memory import unified_diff

    diff = unified_diff("a\r\nb\r\n", "a\r\nc\r\n", 1, 2)
    assert diff.split("\n")[2:] == ["@@ -1,2 +1,2 @@", " a\r", "-b\r", "+c\r", ""]


@pytest.mark.parametrize("version", [False, True, "0", 0.0, None])
def test_a_rollback_version_is_a_json_integer(
    owner: flow.Human, make_client: ClientFactory, version: Any
) -> None:
    """`false` read as 0 would empty the soul: refused, and the soul stays."""
    agent = flow.agent(make_client, owner)
    assert write(agent, "kept", 0).status_code == 200
    refused = owner.post(f"/agents/{agent.id}/soul/rollback", {"version": version})
    assert refused.status_code == 400, refused.text
    assert agent.get("/me/soul").json()["markdown"] == "kept"


@pytest.mark.parametrize("base", [False, True, "0", 0.0])
def test_a_base_version_is_a_json_integer(
    owner: flow.Human, make_client: ClientFactory, base: Any
) -> None:
    agent = flow.agent(make_client, owner)
    assert write(agent, "x", base).status_code == 400
    owner_body = {"markdown": "y", "base_version": base}
    refused = owner.client.put(
        f"/api/v1/agents/{agent.id}/soul", json=owner_body, headers={"X-CSRF-Token": owner.csrf}
    )
    assert refused.status_code == 400
    assert agent.get("/me/soul").json()["version"] == 0


def test_the_agents_soul_changed_names_it_as_the_actor(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    session = agent.resume().json()["session"]["id"]
    assert write(agent, "mine", 0).status_code == 200
    [changed] = events(migrated, "soul_changed")
    with migrated.connect() as conn:
        member = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == agent.id)
        ).scalar_one()
    assert changed.actor_membership == member
    assert changed.actor_session_id == session
    assert changed.actor_credential_id == agent.credential_id


@pytest.mark.parametrize(
    ("text", "reason"),
    [("a\\u0000b", "control_character"), ("a\\ud800b", "string_unicode")],
)
def test_a_soul_with_a_nul_or_a_lone_surrogate_is_refused(
    owner: flow.Human, make_client: ClientFactory, text: str, reason: str
) -> None:
    """A NUL answered 500 on PostgreSQL, which refuses it in text and JSON; a lone surrogate
    is refused by the body's own validation already, before the route."""
    agent = flow.agent(make_client, owner)
    body = f'{{"markdown": "{text}", "base_version": 0}}'.encode()
    headers = agent.auth | agent.key() | {"Content-Type": "application/json"}
    refused = agent.client.request("PUT", "/api/v1/me/soul", content=body, headers=headers)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"markdown": reason}
    proposal = f'{{"markdown": "{text}", "reason": "r"}}'.encode()
    headers = agent.auth | agent.key() | {"Content-Type": "application/json"}
    old = agent.client.request(
        "POST", "/api/v1/me/soul/proposals", content=proposal, headers=headers
    )
    assert old.status_code == 400
    assert agent.get("/me/soul").json()["version"] == 0


def test_a_bridge_cannot_write_or_read_the_served_agents_soul(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3: the soul is the served agent's own; `Maity-For` on a route outside any project
    is refused before the route runs, and nothing is written."""
    from tests.test_bridge_calls import Calls, _pair

    served, bridge, _ = _pair(migrated, owner)
    calls = Calls(make_client(), bridge)
    body = {"markdown": "written as the served agent", "base_version": 0}
    for method, path, sent in (
        ("PUT", "/me/soul", body),
        ("GET", "/me/soul/versions", None),
    ):
        refused = calls.send(method, path, sent, served.agent_id)
        assert refused.status_code == 400, (path, refused.text)
    with migrated.connect() as conn:
        assert conn.execute(select(t.soul)).first() is None
        assert conn.execute(select(t.request)).first() is None


def test_an_instance_isolated_in_one_of_two_projects_still_writes(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """§19.1, §6.2: while one attachment is not isolated the write goes through, `by.project`
    is null for an instance in several projects, and the notice is filed in the project the
    instance is not isolated in."""
    alpha = factory.project(migrated, "alpha")
    beta = factory.project(migrated, "beta")
    human = factory.human(migrated, "maintainer")
    for project_id in (alpha, beta):
        factory.membership(migrated, project_id, human_id=human)
    stored = factory.agent(migrated, alpha, human)
    factory.attach(migrated, stored, beta)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == stored.membership_id)
            .values(isolated_since=clock.now(), isolated_reason="a rewrite", isolated_by="hub")
        )
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    written = write(agent, "from beta", 0)
    assert written.status_code == 200, written.text
    assert written.json()["by"]["project"] is None
    with migrated.connect() as conn:
        filed = conn.execute(
            select(t.request.c.project_id).where(t.request.c.to_profile == stored.agent_id)
        ).scalar_one()
    assert filed == beta


def test_no_one_but_the_owner_reads_or_answers_a_soul_notice(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    other = flow.human(make_client, migrated, "unrelated")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, role="admin", human_id=other.id)
    assert write(agent, "private soul", 0).status_code == 200
    [notice] = notices(owner)
    project_path = f"/projects/maintainer/maity/requests/{notice['id']}"
    for who in (other, admin, agent):
        assert who.get(project_path).status_code == 404
        assert who.post(project_path + "/answer", {"reply_id": "seen"}).status_code == 404
        assert who.post(project_path + "/withdraw", {}).status_code == 404
    assert other.get(f"/requests/{notice['id']}").status_code == 404
    assert other.post(f"/requests/{notice['id']}/answer", {"reply_id": "seen"}).status_code == 404
    assert agent.get(f"/requests/{notice['id']}").status_code == 403  # a human's route
    assert notices(owner)[0]["id"] == notice["id"]  # still open
