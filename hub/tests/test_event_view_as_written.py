"""A posted message answers with the view of its event built from the row as written, not read
back (tsk-vq4aph0fd6bs): for every kind of message, that view and that row are what a read of
the row right after the insert gives (`load_event`), field by field, in the same transaction."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, select

from maity_hub import attachments, events
from maity_hub import tables as t
from maity_hub.event_views import event_views
from maity_hub.routes import events as event_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_attachments import put
from tests.test_bridge_calls import Calls, _pair, _say
from tests.test_review_result import post as post_review
from tests.test_review_result import review

EVENTS = "/projects/maintainer/maity/events"
CHATS = "/projects/maintainer/maity/conversations"


@pytest.fixture(autouse=True)
def _fresh_limits() -> Iterator[None]:
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()
    yield
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()


@pytest.fixture
def stored(make_client: ClientFactory, tmp_path: Path) -> ClientFactory:
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    return lambda **overrides: make_client(attachment_dir=blobs, **overrides)


@pytest.fixture
def owner(stored: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(stored, migrated)
    flow.project(human)
    return human


@pytest.fixture
def compared(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any, Any]]:
    """Every view `post_message` builds from a written row, beside the row read back and the
    view `load_event` gives in the same transaction, with the same reader."""
    found: list[tuple[str, Any, Any]] = []

    def spy(conn: Connection, rows: Any, reader: Any = None) -> list[dict[str, Any]]:
        built = event_views(conn, rows, reader)
        if len(rows) == 1 and isinstance(rows[0], events.EventRow):
            written: Any = rows[0]
            read = conn.execute(select(t.event).where(t.event.c.seq == written.seq)).one()
            for column in t.event.c:
                found.append((column.name, getattr(written, column.name), read._mapping[column]))
            # `load_event` calls this spy again with the row it read, which compares nothing.
            found.append(
                ("view", built[0], event_routes.load_event(conn, str(written.seq), reader))
            )
        return built

    monkeypatch.setattr(event_routes, "event_views", spy)
    return found


def _same(compared: list[tuple[str, Any, Any]]) -> None:
    assert compared, "no view was built from a written row"
    for name, written, read in compared:
        assert written == read, name
        assert type(written) is type(read), name


def _project_and_member(engine: Engine, human_id: str) -> tuple[str, int]:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.membership.c.project_id, t.membership.c.id).where(
                t.membership.c.human_id == human_id
            )
        ).one()
    return str(row.project_id), int(row.id)


def test_a_notice(
    stored: ClientFactory, owner: flow.Human, compared: list[tuple[str, Any, Any]]
) -> None:
    agent = flow.agent(stored, owner)
    sent = agent.post(EVENTS, {"kind": "message", "type": "notice", "to": owner.id, "body": "x"})
    assert sent.status_code == 201, sent.text
    _same(compared)
    assert compared[-1][1] == sent.json()


def test_a_direct_chat_message_either_way(
    stored: ClientFactory, owner: flow.Human, compared: list[tuple[str, Any, Any]]
) -> None:
    agent = flow.agent(stored, owner)
    chat = {"kind": "message", "type": "chat", "conversation_id": agent.id}
    assert owner.post(EVENTS, {**chat, "body": "how is it going?"}).status_code == 201
    assert agent.post(EVENTS, {**chat, "body": "**fine**, `thanks`"}).status_code == 201
    assert len([c for c in compared if c[0] == "view"]) == 2
    _same(compared)


def test_a_go_request(
    stored: ClientFactory, owner: flow.Human, compared: list[tuple[str, Any, Any]]
) -> None:
    agent = flow.agent(stored, owner)
    asked = {"kind": "message", "type": "go_request", "to": owner.id, "body": "may I merge?"}
    assert agent.post(EVENTS, asked).status_code == 201
    _same(compared)


def test_a_message_on_a_card(
    stored: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    compared: list[tuple[str, Any, Any]],
) -> None:
    """A notice that names a card, and an update, which reaches the card's watchers (§6.4)."""
    agent = flow.agent(stored, owner)
    card = factory.card(migrated, *_project_and_member(migrated, owner.id))
    noted = {"kind": "message", "type": "notice", "to": "all", "body": "x", "task_id": card}
    assert agent.post(EVENTS, noted).status_code == 201
    news = {"kind": "message", "type": "update", "body": "half done", "task_id": card}
    assert agent.post(EVENTS, news).status_code == 201
    assert len([c for c in compared if c[0] == "view"]) == 2
    _same(compared)


def test_a_message_with_attachments(
    stored: ClientFactory, owner: flow.Human, compared: list[tuple[str, Any, Any]]
) -> None:
    agent = flow.agent(stored, owner)
    ids = []
    for name, data in (("one.txt", b"1"), ("two.txt", b"22")):
        done = put(agent, name, data)
        assert done.status_code == 201, done.text
        ids.append(done.json()["id"])
    message = {"kind": "message", "type": "notice", "to": owner.id, "body": "", "attachments": ids}
    sent = agent.post(EVENTS, message)
    assert sent.status_code == 201, sent.text
    assert [a["id"] for a in sent.json()["payload"]["attachments"]] == ids
    _same(compared)


def test_a_review_result(
    stored: ClientFactory, owner: flow.Human, compared: list[tuple[str, Any, Any]]
) -> None:
    """Its `review` and its `review_signer` and `review_pr` columns, set only on this type."""
    reviewer = flow.agent(stored, owner, role="reviewer")
    sent = post_review(reviewer, review())
    assert sent.status_code == 201, sent.text
    written = {name: value for name, value, _ in compared}
    assert written["review_signer"] is not None and written["review_pr"] == 743, written
    _same(compared)
    assert compared[-1][1] == sent.json()


def test_a_message_through_a_bridge(
    stored: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    compared: list[tuple[str, Any, Any]],
) -> None:
    """A bridge's message for the agent it serves: `actor_bridge` written, `via` in the view."""
    served, bridge, bridge_id = _pair(migrated, owner)
    sent = _say(Calls(stored(), bridge), served.agent_id)
    assert sent.status_code == 201, sent.text
    assert sent.json()["actor"]["via"]["bridge_id"] == bridge_id
    assert [c[1] for c in compared if c[0] == "actor_bridge"][0]["bridge_id"] == bridge_id
    _same(compared)


def test_a_group_chat_message(
    stored: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    compared: list[tuple[str, Any, Any]],
) -> None:
    agent = flow.agent(stored, owner)
    guest = flow.human(stored, migrated, "guest")
    factory.membership(migrated, _project_and_member(migrated, owner.id)[0], human_id=guest.id)
    chat = owner.post(CHATS, {"title": "Release", "participants": [agent.id, guest.id]})
    assert chat.status_code == 201, chat.text
    said = {"kind": "message", "type": "chat", "conversation_id": chat.json()["id"]}
    assert owner.post(EVENTS, {**said, "body": "the build is green"}).status_code == 201
    assert agent.post(EVENTS, {**said, "body": "tagging"}).status_code == 201
    assert len([c for c in compared if c[0] == "view"]) == 2
    _same(compared)


def test_only_the_writer_that_answers_with_the_view_builds_the_row(
    stored: ClientFactory, owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`emit` keeps only the `seq`: it builds no row as written, whose JSON round trip would run
    under the project lock; a posted message builds exactly one (tsk-vq4aph0fd6bs)."""
    agent = flow.agent(stored, owner)
    built: list[int] = []
    as_read = events._as_read

    def counted(values: dict[str, Any], seq: int) -> Any:
        built.append(seq)
        return as_read(values, seq)

    monkeypatch.setattr(events, "_as_read", counted)
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "A card"})
    assert card.status_code == 201, card.text
    with migrated.connect() as conn:
        created = conn.execute(select(t.event.c.seq).where(t.event.c.kind == "task_created"))
        assert created.all(), "the card was written without an event"
    assert built == []
    sent = agent.post(EVENTS, {"kind": "message", "type": "notice", "to": owner.id, "body": "x"})
    assert sent.status_code == 201, sent.text
    assert built == [sent.json()["seq"]]
