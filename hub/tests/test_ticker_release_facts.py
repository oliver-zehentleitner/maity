"""docs/api.md §17.2, §17.6, §17.7: a release item's version, dedupe key and facts come from
`ticker.release_facts`, alike for a manual post and for the hub's own item, so the two keep
deduplicating each other."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import events, ticker
from maity_hub import tables as t
from maity_hub.routes import ticker as ticker_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_tasks import task

# (release_data, release_version, the version the item names)
CASES = [
    ({"version": "0.3.0"}, None, "0.3.0"),
    ({"version": "0.4.0"}, "0.0.9", "0.4.0"),  # release_data's version first
    (None, "0.5.0", "0.5.0"),
    ({}, "0.6.0", "0.6.0"),
    ({"version": ""}, "0.7.0", "0.7.0"),  # an empty version falls through
    ({"version": None}, "0.8.0", "0.8.0"),
    (None, None, ""),  # no version at all: the key is `release:`
    ({"version": ""}, "", ""),
    ({"version": " v1.0 "}, None, " v1.0 "),  # taken as it is, never trimmed or stripped
]


@pytest.fixture(autouse=True)
def _limits() -> None:
    ticker_routes.POSTS.reset()
    ticker_routes.POSTS_TO_ALL.reset()


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    response = owner.patch(
        "/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}}
    )
    assert response.status_code == 200, response.text
    return owner


def done_release(
    owner: flow.Human, migrated: Engine, data: Any, version: str | None
) -> tuple[Any, Any]:
    """A done release card with exactly this `release_data` and `release_version`."""
    card = task(owner, kind="release", release={"version": "9.9.9"}, title="Shipped")
    with migrated.begin() as conn:
        conn.execute(
            t.card.update()
            .where(t.card.c.id == card["id"])
            .values(release_data=data, release_version=version, status="done")
        )
        project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
        row = conn.execute(select(t.card).where(t.card.c.id == card["id"])).one()
    return project, row


def items_of(owner: flow.Human) -> list[dict[str, Any]]:
    response = owner.get("/projects/maintainer/maity/events?after=0&limit=200")
    assert response.status_code == 200, response.text
    return [e for e in response.json()["items"] if e["kind"] == "ticker"]


def item_facts(payload: dict[str, Any]) -> tuple[Any, Any, Any]:
    return payload["dedupe_key"], payload["release"], payload["tasks"]


def expected(card_id: str, version: str) -> tuple[Any, Any, Any]:
    return f"release:{version}", {"task_id": card_id, "version": version}, [card_id]


@pytest.mark.parametrize(("data", "version", "named"), CASES)
def test_release_facts_of_a_card(data: Any, version: str | None, named: str) -> None:
    card = SimpleNamespace(id="tsk-r1", release_data=data, release_version=version)
    got = ticker.release_facts(card)
    assert got == ticker.ReleaseFacts(
        version=named,
        key=f"release:{named}",
        facts={"release": {"task_id": "tsk-r1", "version": named}, "tasks": ["tsk-r1"]},
    )


def test_each_call_hands_out_its_own_facts() -> None:
    card = SimpleNamespace(id="tsk-r1", release_data={"version": "1.0"}, release_version=None)
    first = ticker.release_facts(card)
    first.facts["tasks"].append("tsk-other")
    first.facts["release"]["version"] = "changed"
    assert ticker.release_facts(card).facts == {
        "release": {"task_id": "tsk-r1", "version": "1.0"},
        "tasks": ["tsk-r1"],
    }


@pytest.mark.parametrize(("data", "version", "named"), CASES)
def test_a_manual_post_first_and_the_hub_item_is_its_duplicate(
    owner: flow.Human, migrated: Engine, data: Any, version: str | None, named: str
) -> None:
    project, row = done_release(owner, migrated, data, version)
    response = owner.post(
        "/projects/maintainer/maity/ticker",
        {"type": "release", "text": "Released by hand", "release_task_id": row.id},
    )
    assert response.status_code == 201, response.text
    assert item_facts(response.json()["payload"]) == expected(row.id, named)
    with events.transaction(migrated) as conn:
        ticker.on_release_done(conn, project, row, None, None)
    assert [e["seq"] for e in items_of(owner)] == [response.json()["seq"]]


@pytest.mark.parametrize(("data", "version", "named"), CASES)
def test_the_hub_item_first_and_a_manual_post_is_its_duplicate(
    owner: flow.Human, migrated: Engine, data: Any, version: str | None, named: str
) -> None:
    project, row = done_release(owner, migrated, data, version)
    with events.transaction(migrated) as conn:
        ticker.on_release_done(conn, project, row, None, None)
    [item] = items_of(owner)
    assert item["payload"]["text"] == f"Released {named}: Shipped"
    assert item_facts(item["payload"]) == expected(row.id, named)
    response = owner.post(
        "/projects/maintainer/maity/ticker",
        {"type": "release", "text": "Released by hand", "release_task_id": row.id},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "ticker_duplicate"
    assert response.json()["error"]["details"] == {"seq": item["seq"]}
