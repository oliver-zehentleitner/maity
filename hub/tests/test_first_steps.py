"""docs/api.md §5.1 "First steps", §5.3, §2.9: where the dashboard's first steps stand, kept
on the account so another device goes on where the person left. The hub judges nothing."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory

OLD = "2026-01-02T03:04:05Z"


def _ids(human: flow.Human) -> dict[str, str]:
    """slug → project id, from `/me`."""
    return {p["slug"]: p["id"] for p in human.get("/me").json()["projects"]}


def _state(human: flow.Human) -> Any:
    return human.get("/me").json()["member"]["first_steps"]


def _fields(response: Any) -> Any:
    assert response.status_code == 400, response.text
    return response.json()["error"]["details"]["fields"]


def test_null_until_started_and_an_empty_object_starts_at_the_first_step(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    assert _state(owner) is None
    done = owner.patch("/me", {"first_steps": {}})
    assert done.status_code == 200, done.text
    state = done.json()["member"]["first_steps"]  # the answer is `/me` as it is now
    assert {k: v for k, v in state.items() if k != "updated_at"} == {
        "project": None,
        "step": "project",
        "skipped": [],
        "dismissed_at": None,
        "completed_at": None,
    }
    assert state["updated_at"].endswith("Z")
    assert _state(owner) == state


def test_a_write_merges_key_by_key_and_null_goes_back(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    mine = _ids(owner)["maity"]
    first = {"project": mine, "step": "repository"}
    assert owner.patch("/me", {"first_steps": first}).status_code == 200
    assert owner.patch("/me", {"first_steps": {"skipped": ["repository"]}}).status_code == 200
    assert owner.patch("/me", {"first_steps": {"step": "agent"}}).status_code == 200
    state = _state(owner)
    assert (state["project"], state["step"], state["skipped"]) == (mine, "agent", ["repository"])
    assert owner.patch("/me", {"first_steps": {"skipped": []}}).status_code == 200
    assert _state(owner)["skipped"] == []  # the list is replaced whole
    assert owner.patch("/me", {"first_steps": {"project": None}}).status_code == 200
    assert _state(owner)["project"] is None
    assert owner.patch("/me", {"first_steps": None}).status_code == 200
    assert _state(owner) is None  # show them again


def test_dismissed_and_completed_take_the_hubs_time_keep_the_first_and_false_clears(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    done = owner.patch("/me", {"first_steps": {"dismissed": True, "completed": True}})
    assert done.status_code == 200, done.text
    state = done.json()["member"]["first_steps"]
    assert state["dismissed_at"] is not None and state["completed_at"] is not None
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == owner.id)
            .values(first_steps={**state, "dismissed_at": OLD})
        )
    assert owner.patch("/me", {"first_steps": {"dismissed": True}}).status_code == 200
    assert _state(owner)["dismissed_at"] == OLD  # a later `true` keeps the first time
    assert owner.patch("/me", {"first_steps": {"dismissed": False}}).status_code == 200
    state = _state(owner)
    assert state["dismissed_at"] is None and state["completed_at"] is not None
    assert owner.patch("/me", {"first_steps": {"completed": False}}).status_code == 200
    assert _state(owner)["completed_at"] is None


def test_what_is_refused_names_its_field_and_changes_nothing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    other = flow.human(make_client, migrated, "other")
    flow.project(other, "theirs")
    theirs = _ids(other)["theirs"]
    assert owner.patch("/me", {"first_steps": {"step": "card"}}).status_code == 200
    kept = _state(owner)
    cases = [
        ({"step": "dance"}, {"first_steps.step": "unknown"}),
        ({"step": None}, {"first_steps.step": "unknown"}),
        ({"skipped": ["dance"]}, {"first_steps.skipped": "unknown"}),
        ({"skipped": ["agent", "agent"]}, {"first_steps.skipped": "duplicate"}),
        ({"skipped": "agent"}, {"first_steps.skipped": "list_type"}),
        ({"project": theirs}, {"first_steps.project": "not_a_member"}),
        ({"project": "prj-nothere"}, {"first_steps.project": "not_a_member"}),
        ({"project": 7}, {"first_steps.project": "string_type"}),
        ({"dismissed": "yes"}, {"first_steps.dismissed": "bool_type"}),
        ({"completed": None}, {"first_steps.completed": "bool_type"}),
        ({"dismissed_at": OLD}, {"first_steps.dismissed_at": "extra_forbidden"}),
    ]
    for given, fields in cases:
        assert _fields(owner.patch("/me", {"first_steps": given})) == fields, given
    assert _fields(owner.patch("/me", {"first_steps": ["card"]})) == {"first_steps": "dict_type"}
    assert _state(owner) == kept  # nothing refused was stored


def test_only_a_human_has_them(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    refused = agent.patch("/me", {"first_steps": {"step": "agent"}})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"
    assert "first_steps" not in agent.get("/me").json()["member"]
    assert _state(owner) is None


def test_a_project_the_human_left_reads_as_null(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    mine = _ids(owner)["maity"]
    assert owner.patch("/me", {"first_steps": {"project": mine}}).status_code == 200
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == owner.id, t.membership.c.project_id == mine)
            .values(removed_at=clock.now(), active=None)
        )
    assert _state(owner)["project"] is None
    with migrated.connect() as conn:
        stored = conn.execute(select(t.human.c.first_steps).where(t.human.c.id == owner.id))
        assert stored.scalar_one()["project"] == mine  # the read decides, the row is as written
    assert owner.patch("/me", {"first_steps": {"step": "card"}}).status_code == 200
    with migrated.connect() as conn:
        stored = conn.execute(select(t.human.c.first_steps).where(t.human.c.id == owner.id))
        assert stored.scalar_one()["project"] is None  # a write keeps what the read showed


def test_the_export_holds_them_as_the_read_shows_them(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    mine = _ids(owner)["maity"]
    assert (
        owner.patch("/me", {"first_steps": {"project": mine, "step": "agent"}}).status_code == 200
    )
    exported = owner.get("/me/export")
    assert exported.status_code == 200, exported.text
    assert exported.json()["account"]["first_steps"] == _state(owner)
