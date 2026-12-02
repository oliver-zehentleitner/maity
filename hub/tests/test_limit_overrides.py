"""docs/api.md §6.31 and §16.5.1: the instance admin's limits for one project or one account,
the ceilings they set, and the quota details of a refusal."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import limit_overrides
from maity_hub import tables as t
from tests import factory, flow
from tests.concurrency import finished, race, waiting
from tests.conftest import ClientFactory
from tests.statements import listening

PROJECT = "/projects/maintainer/maity"
ADMIN_PROJECT = "/admin/projects/maintainer/maity/limits"


@pytest.fixture
def admin(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin, owner of `maintainer/maity`."""
    who = flow.human(make_client, migrated)
    flow.project(who, "maity")
    return who


def error(response: Any) -> tuple[int, str, dict[str, Any]]:
    body = response.json()["error"]
    return response.status_code, body["code"], body["details"]


def policy(who: flow.Human, **change: Any) -> Any:
    return who.patch(PROJECT, {"policy": change, "reason": "test"})


def test_without_an_override_every_ceiling_is_its_default(admin: flow.Human) -> None:
    view = admin.get(ADMIN_PROJECT).json()
    empty = {"override": None, "updated_by": None, "updated_at": None}
    assert view["max_placements"] == {**empty, "value": 1000, "source": "default"}
    assert view["member_agents_max"] == {**empty, "value": 20, "source": "default"}
    assert view["max_open_claims"] == {**empty, "value": 1000, "source": "default"}
    assert view["max_instances"] == {**empty, "value": 16, "source": "default"}
    storage = view["max_attachment_storage_per_project"]
    assert (storage["override"], storage["value"], storage["source"]) == (
        None,
        1024**3,
        "default",
    )
    account = admin.get(f"/admin/users/{admin.id}/limits").json()
    assert account["member_agents_max"]["value"] == 20
    assert account["max_agents_per_human"] == {**empty, "value": 100, "source": "default"}


def test_a_project_override_sets_the_ceiling_and_unlimited_is_the_bound(
    admin: flow.Human,
) -> None:
    set_ = admin.patch(ADMIN_PROJECT, {"member_agents_max": 50})
    assert set_.status_code == 200, set_.text
    row = set_.json()["member_agents_max"]
    assert (row["override"], row["value"], row["source"]) == (50, 50, "project_override")
    assert row["updated_by"] == {"kind": "human", "id": admin.id, "handle": "maintainer"}
    assert policy(admin, member_agents_max=50).status_code == 200
    above = policy(admin, member_agents_max=51)
    assert error(above) == (
        400,
        "invalid",
        {"fields": {"policy.member_agents_max": "above_ceiling"}, "ceiling": 50},
    )
    # The same refusal as a rulebook's `max_instances` above its ceiling (§6.31).
    assert above.json()["error"]["message"] == "the value is above its ceiling"
    lifted = admin.patch(ADMIN_PROJECT, {"member_agents_max": "unlimited"}).json()
    assert (lifted["member_agents_max"]["override"], lifted["member_agents_max"]["value"]) == (
        "unlimited",
        1000,
    )
    assert policy(admin, member_agents_max=1000).status_code == 200
    gone = admin.patch(ADMIN_PROJECT, {"member_agents_max": None}).json()
    assert (gone["member_agents_max"]["override"], gone["member_agents_max"]["value"]) == (
        None,
        20,
    )


def test_a_lowered_ceiling_holds_the_value_and_names_the_operator(admin: flow.Human) -> None:
    assert admin.patch(ADMIN_PROJECT, {"max_placements": 0}).status_code == 200
    # The stored value stays 8; the ceiling of 0 is the value in effect.
    assert admin.get(PROJECT).json()["policy"]["max_placements"] == 8


def test_an_account_override_reaches_the_projects_the_human_owns(admin: flow.Human) -> None:
    account = f"/admin/users/{admin.id}/limits"
    assert admin.patch(account, {"member_agents_max": 30}).status_code == 200
    assert policy(admin, member_agents_max=30).status_code == 200
    # The project's own override comes first.
    assert admin.patch(ADMIN_PROJECT, {"member_agents_max": 25}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()["member_agents_max"]
    assert (view["value"], view["source"]) == (25, "project_override")
    assert admin.patch(ADMIN_PROJECT, {"member_agents_max": None}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()["member_agents_max"]
    assert (view["value"], view["source"]) == (30, "account_override")


def test_the_admin_project_view_reads_its_overrides_once(
    admin: flow.Human, migrated: Engine
) -> None:
    """§16.5.1: the project view reads the project's and the owner's override rows once and
    their setters' handles together, so it sends as many statements for one override as for
    every value set."""

    def statements() -> int:
        seen = [0]

        def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
            if not statement.lstrip().upper().startswith("PRAGMA"):
                seen[0] += 1

        with listening(migrated, heard, async_engines=False):
            answer = admin.get(ADMIN_PROJECT)
        assert answer.status_code == 200, answer.text
        return seen[0]

    assert admin.patch(ADMIN_PROJECT, {"max_placements": 20}).status_code == 200
    admin.get(ADMIN_PROJECT)  # a first read's one-time writes are not counted
    one = statements()
    every = {"member_agents_max": 15, "max_open_claims": 30, "max_instances": 4}
    assert admin.patch(ADMIN_PROJECT, every).status_code == 200
    account = f"/admin/users/{admin.id}/limits"
    assert admin.patch(account, {"max_open_claims": 40}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()
    assert {name: view[name]["value"] for name in ("max_placements", *every)} == {
        "max_placements": 20,
        **every,
    }
    assert view["max_instances"]["updated_by"] == {
        "kind": "human",
        "id": admin.id,
        "handle": "maintainer",
    }
    assert statements() == one


def test_an_account_override_comes_before_the_instance_value(admin: flow.Human) -> None:
    assert admin.patch("/admin/settings/limits", {"max_agents_per_human": 1}).status_code == 200
    first = admin.post("/agents", {"handle": "one", "display_name": "One"})
    assert first.status_code == 201, first.text
    refused = admin.post("/agents", {"handle": "two", "display_name": "Two"})
    assert error(refused) == (
        409,
        "agent_limit",
        {"limit": 1, "count": 1, "source": "instance"},
    )
    account = f"/admin/users/{admin.id}/limits"
    view = admin.patch(account, {"max_agents_per_human": 2}).json()["max_agents_per_human"]
    assert (view["value"], view["source"]) == (2, "account_override")
    assert admin.post("/agents", {"handle": "two", "display_name": "Two"}).status_code == 201
    refused = admin.post("/agents", {"handle": "three", "display_name": "Three"})
    assert error(refused) == (
        409,
        "agent_limit",
        {"limit": 2, "count": 2, "source": "account_override"},
    )


def test_the_project_storage_override_comes_before_the_environment(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(
        lambda **kw: make_client(max_attachment_storage_per_project=2 * 1024**2, **kw), migrated
    )
    flow.project(who, "maity")
    storage = who.get(ADMIN_PROJECT).json()["max_attachment_storage_per_project"]
    assert (storage["value"], storage["source"]) == (2 * 1024**2, "env")
    set_ = who.patch(ADMIN_PROJECT, {"max_attachment_storage_per_project": 4 * 1024**2})
    storage = set_.json()["max_attachment_storage_per_project"]
    assert (storage["value"], storage["source"]) == (4 * 1024**2, "project_override")
    assert who.get(PROJECT).json()["attachments"]["quota"] == 4 * 1024**2


def test_a_value_out_of_range_or_unknown_changes_nothing(admin: flow.Human) -> None:
    refused = admin.patch(
        ADMIN_PROJECT,
        {
            "max_placements": 1001,
            "max_open_claims": 0,
            "max_agents_per_human": 5,
            "member_agents_max": 30,
        },
    )
    assert error(refused) == (
        400,
        "invalid",
        {
            "fields": {
                "max_placements": "out_of_range",
                "max_open_claims": "out_of_range",
                "max_agents_per_human": "extra_forbidden",
            }
        },
    )
    assert admin.get(ADMIN_PROJECT).json()["member_agents_max"]["override"] is None
    account = f"/admin/users/{admin.id}/limits"
    refused = admin.patch(account, {"max_attachment_storage_per_project": 1024**3})
    assert error(refused)[2] == {
        "fields": {"max_attachment_storage_per_project": "extra_forbidden"}
    }


def test_only_the_instance_admin_reads_or_sets_them(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, handle="someone")
    for path in (ADMIN_PROJECT, f"/admin/users/{other.id}/limits"):
        assert error(other.get(path))[:2] == (403, "forbidden")
        assert error(other.patch(path, {"max_placements": 5}))[:2] == (403, "forbidden")
    assert admin.get("/admin/projects/maintainer/nothing/limits").status_code == 404
    assert admin.get("/admin/users/hum-nobody/limits").status_code == 404


# --- the overview (§6.31) ------------------------------------------------------------------


def test_the_overview_shows_each_limit_with_its_source_and_who_raises_it(
    admin: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, admin)
    view = admin.get(f"{PROJECT}/limits").json()
    assert view["project"]["max_placements"] == {
        "limit": 8,
        "source": "default",
        "count": 0,
        "ceiling": {"value": 1000, "source": "default"},
        "editable": True,
        "raise": {
            "right": "project:admin",
            "path": "/api/v1/projects/maintainer/maity",
            "field": "policy.max_placements",
        },
    }
    assert view["project"]["member_agents_max"]["count"] == 1  # the owner's own agent
    [mine] = view["agents"]
    assert (mine["member"], mine["max_instances"]["limit"], mine["max_instances"]["count"]) == (
        agent.id,
        1,
        1,
    )
    assert mine["max_instances"]["editable"] is True
    assert view["runners"] == []
    # The agent reads its own row, and no ceiling's value: it sets nothing here.
    own = agent.get(f"{PROJECT}/limits").json()
    assert own["project"]["max_placements"]["ceiling"] == {"source": "default"}
    assert own["project"]["max_placements"]["editable"] is False
    assert [a["member"] for a in own["agents"]] == [agent.id]


def test_never_listened_is_an_instance_without_a_session(
    admin: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, admin)
    # A read with the credential sets `last_seen_at`; the instance still never listened.
    assert agent.get("/me").status_code == 200
    [row] = admin.get(f"{PROJECT}/limits").json()["agents"]
    [never] = row["never_listened"]
    assert (never["credential_id"], never["instance"]) == (agent.credential_id, agent.instance)
    assert set(never) == {"credential_id", "instance", "created_at"}


@pytest.mark.parametrize("on", ["project", "account"])
def test_two_patches_of_one_field_both_land_the_second_wins(migrated: Engine, on: str) -> None:
    """Two `PATCH`es of the same field at once: the second waits for the first's lock on the
    project's or the human's row and then replaces its row; never the unique key's error
    (a 500). Skipped on SQLite, which serialises every write (`tests.concurrency`)."""
    by = factory.human(migrated)
    target: dict[str, str] = (
        {"project_id": factory.project(migrated)}
        if on == "project"
        else {"human_id": factory.human(migrated)}
    )
    with race(migrated) as r:
        limit_overrides.patch(r.first, {"max_placements": 5}, by, **target)

        def second() -> None:
            limit_overrides.patch(r.second, {"max_placements": 7}, by, **target)

        step = r.run(r.second, second)
        assert waiting(step)  # blocked on the row lock the first holds
        r.first.commit()
        finished(step)  # no IntegrityError on uq_limit_override_*
        r.second.commit()
    lo = t.limit_override.c
    column = lo.project_id if on == "project" else lo.human_id
    where = column == next(iter(target.values()))
    with migrated.connect() as conn:
        rows = conn.execute(select(lo.name, lo.value).where(where)).all()
    assert [(row.name, row.value) for row in rows] == [("max_placements", 7)]
