"""What the chat request's sync costs in statements (§9.6 "The request"; card
tsk-sb4pc3190w20, finding A6-12): every chat_gate.settle, every entry change and the
worker's sweep end in one, so its reads must not grow with the chats an owner's agents wait
in. The id of a new request counts the pair's closed requests in one read."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, update

from maity_hub import chat_request, events
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_statements, listening
from tests.test_chat_request import create, other_human, the_request

# A sync of an owner whose agent waits in n chats of one project: with its open request up to
# date (nothing to write), and with the stored summary stale (written again), the same for
# every n. Before the card the summary read each chat's people and the project one by one,
# who waits twice and the side's handle again for the title: 10, 14, 18 and 12, 16, 20.
# One more than the card left (8 and 9) since the agent chats (§9.8): who of the owner's agents
# waits in an agent chat is one read of its own, whatever the number of chats, and the summary
# is built from that read and reads it no second time.
SYNC_SAME = dict.fromkeys((1, 3, 5), 9)
SYNC_STALE = dict.fromkeys((1, 3, 5), 10)


def _sync(engine: Engine, owner: str) -> int:
    with events.transaction(engine) as conn:
        return count_statements(engine, lambda: chat_request.sync(conn, owner))


def _sent(engine: Engine, call: Any) -> list[str]:
    """The reads and writes \x60call\x60 sends, one line each."""
    sent: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        text = " ".join(statement.split())
        if text.upper().startswith(("SELECT", "INSERT", "UPDATE", "DELETE", "WITH")):
            sent.append(text)

    with listening(engine, heard):
        call()
    return sent


def test_a_sync_reads_the_same_for_more_waiting_chats(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    chats: list[str] = []
    for n in SYNC_SAME:
        while len(chats) < n:
            chats.append(create(owner, theirs.id, title=f"Room {len(chats)}")["id"])
        before = the_request(migrated, other.id)
        assert all(c in before.summary for c in chats)
        with events.transaction(migrated) as conn:
            conn.execute(update(t.request).where(t.request.c.id == before.id).values(summary="x"))
        assert _sync(migrated, other.id) == SYNC_STALE[n], n
        after = the_request(migrated, other.id)
        assert after.id == before.id
        assert after.summary == before.summary and after.title == before.title
        assert _sync(migrated, other.id) == SYNC_SAME[n], n
        assert the_request(migrated, other.id).summary == before.summary


def test_the_next_request_id_is_one_read(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    create(owner, theirs.id)
    with migrated.connect() as conn:
        found: list[str] = []
        sent = _sent(
            migrated, lambda: found.append(chat_request._request_id(conn, other.id, owner.id))
        )
    assert len(sent) == 1, sent
    # The proposals alone, not the closed requests' whole rows with their summaries.
    assert sent[0].startswith("SELECT request.proposal FROM request "), sent
    assert found[0].startswith("req-")
