"""docs/api.md §2.3, "The bridge": a bridge that reads for an agent with trust `owner` or
`admin` reads what that agent would read as a member, never what its trust adds: the event
list and one event, a long poll, the project's messages, a message's attachment and a
decision on the ticker (tsk-yb0fm5zwe5d8). Each test reads the same thing as the served
agent itself first, so the negative is about the bridge, not about an event nobody reads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import attachments
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_attachments import put
from tests.test_requests import answer, asked

PROJECT = "/projects/maintainer/maity"
API = "/api/v1"


@pytest.fixture(autouse=True)
def _fresh_limits() -> Any:
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()
    yield
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()


@pytest.fixture
def stored(make_client: ClientFactory, tmp_path: Path) -> ClientFactory:
    """Clients of a hub that keeps attachments."""
    folder = tmp_path / "blobs"
    folder.mkdir()

    def make(**overrides: Any) -> Any:
        return make_client(attachment_dir=folder, **overrides)

    return make


@pytest.fixture
def owner(stored: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(stored, migrated)
    flow.project(human)
    return human


@pytest.fixture
def hana(stored: ClientFactory, migrated: Engine, owner: flow.Human) -> flow.Human:
    """A human member of the project, neither owner nor admin."""
    human = flow.human(stored, migrated, "hana")
    factory.membership(migrated, _project(migrated), "member", human_id=human.id)
    return human


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _served_and_bridge(
    engine: Engine, owner: flow.Human, trust: str = "admin"
) -> tuple[factory.Agent, factory.Agent]:
    """An agent of the owner's with this trust, and a coder agent of the owner's serving it."""
    served = factory.agent(
        engine, _project(engine), owner.id, "coder", trust=trust, instance="srv1"
    )
    bridge = factory.agent(engine, _project(engine), owner.id, "coder", instance="brg1")
    made = owner.post(
        f"{PROJECT}/members/{served.agent_id}/bridges",
        {"bridge": bridge.agent_id, "purpose": "git for the admin agent"},
    )
    assert made.status_code == 201, made.text
    return served, bridge


def _get(client: Any, agent: factory.Agent, path: str, served: str | None = None) -> Any:
    headers = {"Authorization": f"Bearer {agent.value}"}
    if served is not None:
        headers["Maity-For"] = served
    return client.get(f"{API}{path}", headers=headers)


def _seqs(response: Any) -> list[int]:
    assert response.status_code == 200, response.text
    return [e["seq"] for e in response.json()["items"]]


def _hanas_request(stored: ClientFactory, engine: Engine, hana: flow.Human) -> int:
    """A request between hana's own agent and hana: the seq of its `request_created`."""
    agent = factory.agent(engine, _project(engine), hana.id, "coder", instance="hag1")
    client = stored()
    asked_ = client.post(
        f"{API}{PROJECT}/requests",
        json={"class": "info", "title": "Mine", "summary": "hana-only", "to": hana.id},
        headers={"Authorization": f"Bearer {agent.value}", "Idempotency-Key": "k" * 20},
    )
    assert asked_.status_code == 201, asked_.text
    with engine.connect() as conn:
        seq: int = conn.execute(
            select(t.event.c.seq).where(
                t.event.c.kind == "request_created",
                t.event.c.subject_id == asked_.json()["id"],
            )
        ).scalar_one()
    return seq


@pytest.mark.parametrize("trust", ["admin", "owner"])
def test_a_bridge_for_an_admin_agent_reads_on_the_event_list_only_what_a_member_reads(
    trust: str, owner: flow.Human, hana: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    served, bridge = _served_and_bridge(migrated, owner, trust)
    other = _hanas_request(stored, migrated, hana)
    sent = owner.post(
        f"{PROJECT}/events",
        {"kind": "message", "type": "notice", "to": served.agent_id, "body": "for you"},
    )
    assert sent.status_code == 201, sent.text
    mine = sent.json()["seq"]
    client = stored()
    assert {other, mine} <= set(_seqs(_get(client, served, f"{PROJECT}/events")))
    for read in (
        _get(client, bridge, f"{PROJECT}/events", served=served.agent_id),
        _get(client, bridge, f"{PROJECT}/events?for={served.agent_id}"),
        _get(client, bridge, f"{PROJECT}/events?for={served.agent_id}&after={other - 1}&wait=1"),
    ):
        seqs = _seqs(read)
        assert other not in seqs, "a request between two other members is no member's read"
        assert mine in seqs, "what is addressed to the agent itself stays readable"


def test_a_bridge_for_an_admin_agent_reads_no_single_event_a_member_does_not(
    owner: flow.Human, hana: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    served, bridge = _served_and_bridge(migrated, owner)
    other = _hanas_request(stored, migrated, hana)
    client = stored()
    assert _get(client, served, f"{PROJECT}/events/{other}").status_code == 200
    carried = _get(client, bridge, f"{PROJECT}/events/{other}", served=served.agent_id)
    assert carried.status_code == 404, carried.text


def test_a_bridge_for_an_admin_agent_reads_nothing_addressed_to_the_admin_team(
    owner: flow.Human, hana: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    served, bridge = _served_and_bridge(migrated, owner)
    sent = owner.post(
        f"{PROJECT}/events",
        {"kind": "message", "type": "notice", "to": "trust:admin", "body": "admins only"},
    )
    assert sent.status_code == 201, sent.text
    seq = sent.json()["seq"]
    client = stored()
    assert seq in _seqs(_get(client, served, f"{PROJECT}/events"))
    assert seq in _seqs(_get(client, served, f"{PROJECT}/messages"))
    assert seq not in _seqs(_get(client, bridge, f"{PROJECT}/events", served=served.agent_id))
    assert seq not in _seqs(_get(client, bridge, f"{PROJECT}/messages", served=served.agent_id))


def test_a_bridge_for_an_admin_agent_lists_no_message_and_no_file_between_others(
    owner: flow.Human, hana: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    served, bridge = _served_and_bridge(migrated, owner)
    uploaded = put(owner, "plan.txt", b"between the two of us")
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()["id"]
    sent = owner.post(
        f"{PROJECT}/events",
        {
            "kind": "message",
            "type": "notice",
            "to": hana.id,
            "body": "for hana",
            "attachments": [file_id],
        },
    )
    assert sent.status_code == 201, sent.text
    seq = sent.json()["seq"]
    client = stored()
    content = f"{PROJECT}/attachments/{file_id}/content"
    assert seq in _seqs(_get(client, served, f"{PROJECT}/messages"))
    assert _get(client, served, content).status_code == 200
    refused = _get(client, bridge, content, served=served.agent_id)
    assert refused.status_code == 404, refused.text
    assert seq not in _seqs(_get(client, bridge, f"{PROJECT}/messages", served=served.agent_id))


def test_a_bridge_for_an_admin_agent_reads_no_decision_a_member_may_not_read(
    owner: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    enabled = owner.patch(PROJECT, {"settings": {"ticker": {"enabled": True}}})
    assert enabled.status_code == 200, enabled.text
    served, bridge = _served_and_bridge(migrated, owner)
    asker = flow.agent(stored, owner, areas=["hub/"])
    request = asked(
        asker, to="owner", options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]
    )
    assert answer(owner, request, reply_id="a").status_code == 200
    client = stored()

    def tickers(response: Any) -> list[int]:
        assert response.status_code == 200, response.text
        return [e["seq"] for e in response.json()["items"] if e["kind"] == "ticker"]

    decided = tickers(_get(client, served, f"{PROJECT}/events"))
    assert decided, "the admin agent itself reads the decision"
    carried = tickers(_get(client, bridge, f"{PROJECT}/events", served=served.agent_id))
    assert not set(decided) & set(carried)


def test_a_bridge_for_a_member_agent_reads_as_before(
    owner: flow.Human, hana: flow.Human, stored: ClientFactory, migrated: Engine
) -> None:
    """The control on the other side: a member agent's bridge reads what that agent reads, an
    event to `all` and to the agent included, and no more."""
    served, bridge = _served_and_bridge(migrated, owner, "member")
    other = _hanas_request(stored, migrated, hana)
    to_all = owner.post(
        f"{PROJECT}/events", {"kind": "message", "type": "notice", "to": "all", "body": "hi"}
    )
    assert to_all.status_code == 201, to_all.text
    client = stored()
    own = _seqs(_get(client, served, f"{PROJECT}/events"))
    carried = _seqs(_get(client, bridge, f"{PROJECT}/events", served=served.agent_id))
    assert to_all.json()["seq"] in own and to_all.json()["seq"] in carried
    assert other not in own and other not in carried
