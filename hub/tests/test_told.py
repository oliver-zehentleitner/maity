"""The parts the resume packet (docs/api.md §5.2) and the view of what an agent is told
(§19.3.1) build from the same builders (`told`), and the rules' arbiter (`rules.arbiter_text`)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, rules
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
ME = ("member_id", "handle", "name", "display_name")
HEAD = ("id", "full_name", "slug", "name", "state")
# What both tell of the briefing (§5.2, §6.28), and the keys of before the layers.
BRIEFING = ("briefing", "discuss_first")
GONE = ("guide", "briefing_source", "briefing_by", "briefing_version")


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _ids(engine: Engine, agent_id: str) -> tuple[str, int]:
    with engine.connect() as conn:
        project_id = str(conn.execute(select(t.project.c.id)).scalar_one())
        membership_id = int(
            conn.execute(
                select(t.membership.c.id).where(t.membership.c.agent_id == agent_id)
            ).scalar_one()
        )
    return project_id, membership_id


def _view(owner: flow.Human, agent_id: str, **query: str) -> dict[str, Any]:
    response = owner.get(f"{PROJECT}/members/{agent_id}/briefing", params=query)
    assert response.status_code == 200, response.text
    view: dict[str, Any] = response.json()
    return view


def test_the_resume_and_the_view_tell_one_membership_the_same(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    project_id, membership_id = _ids(migrated, agent.id)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(keep_the_why=True))
    factory.card(migrated, project_id, membership_id, kind="setup", title="Set it up")
    packet = agent.resume().json()
    view = _view(owner, agent.id, instance=agent.instance)

    # `me` starts alike, each route's own keys after it; the packet's project after `language`.
    assert list(packet["me"])[:4] == list(view["me"])[:4] == list(ME)
    assert {k: packet["me"][k] for k in ME} == {k: view["me"][k] for k in ME}
    assert list(packet["project"])[1:6] == list(HEAD)
    # The layered briefing alike in both (§5.2, §6.28); `guide` and the one-text fields are gone.
    for key in BRIEFING:
        assert packet["membership"][key] == view["membership"][key], key
    assert set(packet["membership"]["briefing"]) == {"notice", "layers"}
    for key in GONE:
        assert key not in packet["membership"] and key not in view["membership"], key
    assert packet["setup"] and packet["setup"] == view["setup"]
    assert packet["rules"]["markdown"] == view["rules"]["markdown"]
    # The same block; the view keeps its own order, the instruction last.
    assert packet["keep_the_why"] == view["keep_the_why"]
    assert packet["keep_the_why"]["instruction"] == rules.KEEP_THE_WHY
    assert list(packet["keep_the_why"])[:2] == ["enabled", "instruction"]
    assert list(view["keep_the_why"])[-1] == "instruction"


def test_an_outside_agent_is_shown_only_the_parts_its_resume_gets(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    # An outsider's own agent (§2.3 "Outside") gets no rules text, no setup and no Keep the Why
    # at resume, so the view its owner reads of it shows none either (§19.3.1).
    # Nor onboarding, a human's preferences or the project's memory stores: its soul alone.
    agent = flow.agent(make_client, owner)
    project_id, membership_id = _ids(migrated, agent.id)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(keep_the_why=True))
    factory.card(migrated, project_id, membership_id, kind="setup", title="Set it up")
    for path, body in (
        ("/me/preferences", {"markdown": "be brief"}),
        (f"/agents/{agent.id}/soul", {"markdown": "the soul"}),
    ):
        written = owner.client.put(
            f"/api/v1{path}", json=body, headers={"X-CSRF-Token": owner.csrf}
        )
        assert written.status_code == 200, written.text
    entry = owner.post(f"{PROJECT}/memory", {"store": "community", "text": "Never on a Friday."})
    assert entry.status_code == 201, entry.text
    # As a member, the view carries every part the outside resume leaves out.
    member = _view(owner, agent.id, instance=agent.instance)
    assert member["onboarding"] and member["preferences"]["items"]
    assert member["memory"]["community"]["items"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.id == membership_id).values(trust="outside")
        )
    response = agent.resume()
    assert response.status_code == 200, response.text
    packet = response.json()
    view = _view(owner, agent.id, instance=agent.instance)
    assert packet["membership"]["trust"] == view["membership"]["trust"] == "outside"
    for part in ("setup", "keep_the_why", "onboarding"):
        assert part not in packet and part not in view, part
    assert "markdown" not in packet["rules"] and "markdown" not in view["rules"]
    assert view["rules"] == {"version": packet["rules"]["version"]}
    for key in BRIEFING:
        assert packet["membership"][key] == view["membership"][key], key
    # None of the project's layers for an agent from outside (§2.3), in either.
    layers = {item["layer"] for item in packet["membership"]["briefing"]["layers"]}
    assert layers.isdisjoint({"owner_global", "role", "project"})
    for key in GONE:
        assert key not in packet["membership"] and key not in view["membership"], key
    # The packet's own blocks, without the resume's `changed_since_cursor`.
    for part in ("preferences", "memory"):
        packet[part].pop("changed_since_cursor")
        assert view[part] == packet[part], part
    assert view["preferences"]["items"] == []
    assert view["memory"]["soul"]["markdown"] == "the soul"
    assert view["memory"]["community"] == {"items": [], "total": 0, "truncated": False}


def test_an_isolated_agent_gets_the_same_small_packet_in_both(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(isolated_since=clock.now(), isolated_reason="a test", isolated_by=owner.id)
        )
    response = agent.resume()
    assert response.status_code == 200, response.text
    packet = response.json()
    view = _view(owner, agent.id)
    assert set(packet) == {
        "server_time",
        "api_version",
        "hub_version",
        "me",
        "membership",
        "project",
    }
    assert set(view) == {"generated_at", "me", "membership", "project"}
    assert packet["membership"] == view["membership"]
    assert packet["membership"]["isolated"]["reason"] == "a test"
    assert packet["project"] == view["project"] and list(packet["project"]) == list(HEAD)
    assert list(packet["me"]) == [*ME, "instance"]
    assert {k: packet["me"][k] for k in ME} == {k: view["me"][k] for k in ME}


def test_the_arbiter_is_the_admin_role_a_member_or_a_former_members_id(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    project_id, _ = _ids(migrated, agent.id)

    def arbiter(value: str) -> str:
        with migrated.connect() as conn:
            return rules.arbiter_text(conn, SimpleNamespace(id=project_id, contract_arbiter=value))

    assert arbiter("trust:admin") == "the admin role"
    assert arbiter(agent.id) == f"`{agent.id}`"
    assert arbiter("agt-gone") == "`agt-gone`"
