"""The bell's item of a request reads as read once the request has left the inbox: answered,
withdrawn or lapsed (docs/api.md §18.1, §18.3; tsk-04qy91xkb70v). No read mark is written for
it; a still open request keeps its item unread."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub.events import transaction
from maity_hub.routes.requests import close_request
from tests import flow
from tests.conftest import ClientFactory
from tests.test_personal_requests import _file

N = "/me/notifications"
R = "/projects/maintainer/maity/requests"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


def _ask(agent: flow.Agent, title: str) -> str:
    asked = agent.post(R, {"class": "decision", "title": title, "to": "owner"})
    assert asked.status_code == 201, asked.text
    return str(asked.json()["id"])


def _item(who: flow.Human, request_id: str, **query: Any) -> dict[str, Any] | None:
    got = who.get(N, params=query)
    assert got.status_code == 200, got.text
    found = [
        i
        for i in got.json()["items"]
        if i["kind"] == "inbox" and i["target"] == {"type": "request", "id": request_id}
    ]
    assert len(found) <= 1
    return found[0] if found else None


def test_an_answered_request_reads_as_read(make_client: ClientFactory, owner: flow.Human) -> None:
    agent = flow.agent(make_client, owner)
    request_id = _ask(agent, "Which?")
    before = _item(owner, request_id)
    assert before is not None and before["read"] is False
    answered = owner.post(f"{R}/{request_id}/answer", {"text": "this one"})
    assert answered.status_code == 200, answered.text
    after = _item(owner, request_id)
    assert after is not None and after["read"] is True  # still listed, now read
    assert _item(owner, request_id, unread="true") is None


def test_a_withdrawn_request_reads_as_read(make_client: ClientFactory, owner: flow.Human) -> None:
    agent = flow.agent(make_client, owner)
    request_id = _ask(agent, "Which?")
    gone = agent.post(f"{R}/{request_id}/withdraw", {"reason": "settled elsewhere"})
    assert gone.status_code == 200, gone.text
    item = _item(owner, request_id)
    assert item is not None and item["read"] is True


def test_a_lapsed_request_reads_as_read(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """A request the hub closes itself (its matter went: a takeover, a removed proposer, a
    member who left) leaves the inbox the same way."""
    agent = flow.agent(make_client, owner)
    request_id = _ask(agent, "Which?")
    with transaction(migrated) as conn:
        close_request(conn, request_id, "withdrawn", None, reason="the matter lapsed")
    item = _item(owner, request_id)
    assert item is not None and item["read"] is True


def test_an_open_request_stays_unread(make_client: ClientFactory, owner: flow.Human) -> None:
    agent = flow.agent(make_client, owner)
    still_open = _ask(agent, "Still open?")
    settled = _ask(agent, "Settled?")
    owner.post(f"{R}/{settled}/answer", {"text": "yes"})
    item = _item(owner, still_open)
    assert item is not None and item["read"] is False
    assert _item(owner, still_open, unread="true") is not None
    assert owner.get(N).json()["counts"]["inbox"] == 1  # the open one, as before


def test_a_personal_request_reads_as_read_once_answered(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    request_id = _file(migrated, agent.id)
    before = _item(owner, request_id)
    assert before is not None and before["read"] is False
    answered = owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text
    after = _item(owner, request_id)
    assert after is not None and after["read"] is True


def test_the_askers_answered_item_stays_unread(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    """Only the item that asks the human something follows the request's status: the
    asker's `answered` item is news to them, read by its mark as before."""
    agent = flow.agent(make_client, owner)
    asked = owner.post(R, {"class": "info", "title": "Done yet?", "to": agent.id})
    assert asked.status_code == 201, asked.text
    request_id = str(asked.json()["id"])
    answered = agent.post(f"{R}/{request_id}/answer", {"text": "yes"})
    assert answered.status_code == 200, answered.text
    item = _item(owner, request_id)
    assert item is not None and item["title"].endswith("answered: Done yet?")
    assert item["read"] is False
