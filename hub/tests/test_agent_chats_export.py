"""docs/api.md §2.9: the agent chats in `GET /me/export`, and `agent_chat_outgoing` per profile.

The boundary these tests hold: an export holds no text of the other side and no draft of it,
no reason of a check the caller may not read, and nothing of a chat the caller does not read.
Every expectation about a message is read from the chat's own routes as the same caller, so
the export is compared with what the caller reads there and never with a second rule.
"""

# ruff: noqa: F811 (the fixtures of tests.test_agent_chats, imported and named as arguments)

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import account_deletion, agent_chat_messages, clock, db, events
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.routes import me
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_statements
from tests.test_agent_chat_messages import (
    DELIVERY,
    decided,
    foreign_chat,
    page,
    posted,
    team_chat,
)
from tests.test_agent_chat_review import drafts, redacted, returned, reviewed, sent
from tests.test_agent_chats import (  # noqa: F401
    Bot,
    anna,
    api,
    ben,
    items,
    mate,
    mine,
    opened,
    shown,
    theirs,
    web,
)

CHAT = {"id", "created_at", "closed_at", "closed_reason", "agents", "messages", "other_messages"}
AGENT = {"id", "name", "owner_id", "deleted"}
OWN = {
    "id",
    "seq",
    "from",
    "to",
    "body",
    "sent_at",
    "from_instance",
    "redacted",
    "redaction",
    "delivery",
    "review",
}
OTHER = {"seq", "sent_at", "delivery"}


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every case with the agent firewall's switch off and on, as the messages' tests."""
    return replace(settings, agent_firewall=bool(request.param))


# Helpers ---------------------------------------------------------------------------------------


def export(who: flow.Human) -> Any:
    me.EXPORTS.reset()  # each test reads several exports; the limit has its own test
    response = who.get("/me/export")
    assert response.status_code == 200, response.text
    return response


def chats_of(who: flow.Human) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = export(who).json()["agent_chats"]
    for chat in found:
        assert set(chat) == CHAT
        assert all(set(agent) == AGENT for agent in chat["agents"])
        assert all(set(m) == OWN and set(m["delivery"]) == DELIVERY for m in chat["messages"])
        assert all(
            set(m) == OTHER and set(m["delivery"]) == DELIVERY for m in chat["other_messages"]
        )
    return found


def the_chat(who: flow.Human, chat_id: str) -> dict[str, Any]:
    [found] = [chat for chat in chats_of(who) if chat["id"] == chat_id]
    return found


def _by_id(message: dict[str, Any]) -> str:
    return str(message["id"])


def read_in_the_chat(who: flow.Human, agent: Bot, chat_id: str) -> tuple[list[Any], list[Any]]:
    """What the export must hold of the chat, taken from what `who` is answered by the chat's
    own routes: the messages of `who`'s agent, numbered ones and then drafts, whole but for
    `conversation_id`; and of the other agent's `seq`, `sent_at` and `delivery` alone."""
    numbered = page(who, chat_id, "?after=0&limit=200")["items"]
    unnumbered = drafts(who, chat_id, "&limit=200")["items"]
    assert all(m["from"] == agent.id for m in unnumbered)
    own = [m for m in numbered if m["from"] == agent.id] + sorted(unnumbered, key=_by_id)
    other = [m for m in numbered if m["from"] != agent.id]
    return (
        [{key: m[key] for key in sorted(OWN)} for m in own],
        [{key: m[key] for key in sorted(OTHER)} for m in other],
    )


def as_the_chat_reads(who: flow.Human, agent: Bot, chat_id: str) -> dict[str, Any]:
    """The chat in `who`'s export, after comparing its messages with the chat's own answers."""
    found = the_chat(who, chat_id)
    own, other = read_in_the_chat(who, agent, chat_id)
    # The export promises no order beyond `seq` (the card's boundary): the drafts by id here.
    numbered = [m for m in found["messages"] if m["seq"] is not None]
    unnumbered = [m for m in found["messages"] if m["seq"] is None]
    assert found["messages"] == numbered + unnumbered  # what has a `seq` first, in its order
    assert numbered + sorted(unnumbered, key=_by_id) == own
    assert found["other_messages"] == other
    return found


def delete_account(engine: Engine, who: flow.Human, by: flow.Human) -> None:
    hub = by.client.app.state.settings  # type: ignore[attr-defined]
    with events.transaction(engine) as conn:
        account_deletion.delete_account(conn, hub, who.id)


# The chat and both owners' exports -------------------------------------------------------------


def test_each_owner_exports_the_chat_with_its_own_agents_text_and_never_the_other_sides(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    posted(mine, chat, "words-of-annas-agent")
    posted(mate, chat, "words-of-bens-agent")
    posted(mine, chat, "more-words-of-annas-agent")
    view = shown(anna, chat)
    for owner, agent, own_texts, other_text in (
        (anna, mine, ["words-of-annas-agent", "more-words-of-annas-agent"], "words-of-bens-agent"),
        (ben, mate, ["words-of-bens-agent"], "words-of-annas-agent"),
    ):
        document = export(owner)
        [found] = chats_of(owner)
        assert found == as_the_chat_reads(owner, agent, chat)
        assert (found["id"], found["created_at"]) == (chat, view["created_at"])
        assert found["closed_at"] is None and found["closed_reason"] is None
        assert found["agents"] == [
            {"id": mine.id, "name": mine.name, "owner_id": anna.id, "deleted": False},
            {"id": mate.id, "name": mate.name, "owner_id": ben.id, "deleted": False},
        ]
        assert [m["body"] for m in found["messages"]] == own_texts
        assert [m["seq"] for m in found["messages"] + found["other_messages"]] == (
            [1, 3, 2] if owner is anna else [2, 1, 3]
        )
        # Of the other agent's messages no text, anywhere in the document.
        assert other_text not in document.text
        assert all(text in document.text for text in own_texts)


def test_the_export_holds_agent_chat_outgoing_as_the_owner_reads_it(
    anna: flow.Human, mine: Bot
) -> None:
    def exported() -> Any:
        [profile] = [p for p in export(anna).json()["agent_profiles"] if p["id"] == mine.id]
        return profile["agent_chat_outgoing"]

    def listed() -> Any:
        return anna.get(f"/agents/{mine.id}").json()["agent_chat_outgoing"]

    assert exported() == listed() == "direct"
    reviewed(anna, mine)
    assert exported() == listed() == "review"


# The other side's messages, in every state ----------------------------------------------------


def test_of_the_other_side_only_what_left_it_and_never_its_text_its_drafts_or_its_review(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """Ben's export of a chat in which Anna's agent wrote in every state there is. Each text
    is a marker of its own; none is anywhere in Ben's document, the released one included,
    which Ben reads in the chat (§2.9: never their text)."""
    chat = foreign_chat(anna, ben, mine, theirs)
    held = posted(mine, chat, "marker-held")
    released = posted(mine, chat, "marker-released")
    dropped = posted(mine, chat, "marker-dropped")
    pulled = posted(mine, chat, "marker-redacted-while-held")
    late = posted(mine, chat, "marker-redacted-after-delivery")
    decided(ben, chat, released["id"])
    decided(ben, chat, dropped["id"], "drop")
    decided(ben, chat, late["id"])
    redacted(anna, chat, pulled["id"], "marker-reason-one")
    redacted(anna, chat, late["id"], "marker-reason-two")
    reviewed(anna, mine)
    draft = posted(mine, chat, "marker-draft")
    back = posted(mine, chat, "marker-returned")
    gone = posted(mine, chat, "marker-redacted-in-review")
    out = posted(mine, chat, "marker-reviewed-and-sent")
    returned(anna, chat, back["id"], "marker-feedback")
    redacted(anna, chat, gone["id"], "marker-reason-three")
    with migrated.begin() as conn:  # posted a while before its owner looked
        conn.execute(
            update(t.agent_chat_message)
            .where(t.agent_chat_message.c.id == out["id"])
            .values(sent_at=clock.now() - timedelta(hours=3))
        )
    sent(anna, chat, out["id"])
    assert held["delivery"]["state"] == "held"

    document = export(ben)
    found = as_the_chat_reads(ben, theirs, chat)
    assert found["messages"] == []
    theirs_read = found["other_messages"]
    # The five that left Anna's side when posted and the one her owner sent: six numbers,
    # without a gap, and nothing of the three that never left.
    assert [m["seq"] for m in theirs_read] == [1, 2, 3, 4, 5, 6]
    assert [m["delivery"]["state"] for m in theirs_read] == [
        "held",
        "delivered",
        "dropped",
        "dropped",
        "delivered",
        "held",
    ]
    # Ben's own release and drop are his; the hub's move names nobody.
    assert [m["delivery"]["by"] for m in theirs_read[:3]] == [None, ben.id, ben.id]
    assert "marker-" not in document.text
    for message in (held, released, dropped, pulled, late, draft, back, gone, out):
        assert message["id"] not in document.text

    # Anna's export holds her agent's nine as she reads them: the texts that are left, the
    # drafts, her review with its feedback, her redactions with their reasons.
    own = as_the_chat_reads(anna, mine, chat)
    assert own["other_messages"] == []
    by_id = {m["id"]: m for m in own["messages"]}
    assert len(by_id) == 9
    assert [m["seq"] for m in own["messages"]][:6] == [1, 2, 3, 4, 5, 6]
    assert {m["id"] for m in own["messages"][6:]} == {draft["id"], back["id"], gone["id"]}
    assert by_id[draft["id"]]["body"] == "marker-draft"
    assert by_id[draft["id"]]["delivery"]["state"] == "review"
    assert by_id[back["id"]]["review"]["feedback"] == "marker-feedback"
    assert by_id[back["id"]]["delivery"]["state"] == "returned"
    assert by_id[gone["id"]]["body"] is None and by_id[gone["id"]]["seq"] is None
    assert by_id[gone["id"]]["redaction"]["reason"] == "marker-reason-three"
    assert by_id[pulled["id"]]["redaction"]["reason"] == "marker-reason-one"
    assert by_id[late["id"]]["body"] is None and by_id[late["id"]]["redacted"] is True
    assert by_id[out["id"]]["review"]["action"] == "send"
    # The reviewed message reads for Ben as one that never was: his export has the time of
    # the `send`, Anna's the time of the post, three hours before.
    assert by_id[out["id"]]["sent_at"] < theirs_read[5]["sent_at"]


def test_delivery_by_of_a_reviewed_message_is_what_the_chat_answers_each_owner(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot
) -> None:
    """`delivery.by` comes from the chat's own function for each owner's role, so the export
    says what the chat says to the same caller, whichever way that is ruled."""
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    out = sent(anna, chat, posted(mine, chat, "reviewed")["id"])
    assert out["delivery"]["state"] == "delivered"
    [for_anna] = page(anna, chat)["items"]
    [for_ben] = page(ben, chat)["items"]
    [own] = the_chat(anna, chat)["messages"]
    [other] = the_chat(ben, chat)["other_messages"]
    assert own["delivery"] == for_anna["delivery"]
    assert other["delivery"] == for_ben["delivery"]
    assert own["delivery"]["by"] == for_anna["delivery"]["by"]
    assert other["delivery"]["by"] == for_ben["delivery"]["by"]
    # The writing owner reads their own review; the two answers are not one value copied.
    assert own["delivery"]["by"] == anna.id


def test_the_writing_side_exports_check_where_the_receiving_owner_exports_the_reason(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    stored_reasons = [
        "hold",
        "screen_failed",
        "over_limit",
        "too_long",
        "suspended",
        "manual",
        "no_entry",
    ]
    made = [posted(mine, chat, f"m{n}") for n in range(len(stored_reasons))]
    m = t.agent_chat_message.c
    with migrated.begin() as conn:
        for message, reason in zip(made, stored_reasons, strict=True):
            conn.execute(
                update(t.agent_chat_message)
                .where(m.id == message["id"])
                .values(state="held", reason=reason, flag="model_hold", delivered_at=None)
            )
    own = as_the_chat_reads(anna, mine, chat)["messages"]
    assert [x["delivery"]["reason"] for x in own] == ["check"] * 5 + ["manual", "no_entry"]
    assert [x["delivery"]["flag"] for x in own] == [None] * 7
    document = export(anna)
    for word in ("screen_failed", "over_limit", "too_long", "model_hold"):
        assert word not in document.text, word
    other = as_the_chat_reads(ben, mate, chat)["other_messages"]
    assert [x["delivery"]["reason"] for x in other] == stored_reasons
    assert [x["delivery"]["flag"] for x in other] == ["model_hold"] * 7


# Which chats -----------------------------------------------------------------------------------


def test_a_closed_chat_stays_in_both_exports_with_when_and_why(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    posted(mine, chat, "before-the-close")
    closed = anna.delete(f"/me/agent-chats/{chat}")
    assert closed.status_code == 200, closed.text
    for owner, agent in ((anna, mine), (ben, mate)):
        found = as_the_chat_reads(owner, agent, chat)
        assert found["closed_at"] == closed.json()["closed_at"] is not None
        assert found["closed_reason"] == "closed_by_owner"
    assert [m["body"] for m in the_chat(anna, chat)["messages"]] == ["before-the-close"]
    assert "before-the-close" not in export(ben).text


def test_a_chat_in_which_the_owners_agent_only_waits_is_exported_as_the_owner_reads_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot
) -> None:
    """Ben has not answered: his agent waits and reads nothing, and Ben reads the chat and
    what is held for it. His export holds that, without the text."""
    chat = str(opened(anna, mine, theirs)["id"])
    made = posted(mine, chat, "held-without-an-entry")
    assert made["delivery"]["reason"] == "no_entry"
    assert [i["id"] for i in items(ben)] == [chat]
    found = as_the_chat_reads(ben, theirs, chat)
    assert [m["seq"] for m in found["other_messages"]] == [1]
    assert found["other_messages"][0]["delivery"]["reason"] == "no_entry"
    assert "held-without-an-entry" not in export(ben).text


def test_an_export_holds_nothing_of_a_chat_the_caller_does_not_read(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    cara = flow.human(make_client, migrated, "cara")
    with_mate = team_chat(anna, ben, mine, mate)
    posted(mine, with_mate, "words-in-the-team-chat")
    with_theirs = str(opened(ben, theirs, Bot(make_client, migrated, cara, mine.project))["id"])
    assert [c["id"] for c in chats_of(anna)] == [with_mate]
    assert sorted(c["id"] for c in chats_of(ben)) == sorted([with_mate, with_theirs])
    assert [c["id"] for c in chats_of(cara)] == [with_theirs]
    document = export(cara)
    assert with_mate not in document.text and "words-in-the-team-chat" not in document.text
    assert mine.id not in str(document.json()["agent_chats"])


# After a deletion ------------------------------------------------------------------------------


def test_after_the_other_accounts_deletion_the_export_keeps_what_the_owner_reads(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    posted(mine, chat, "annas-words")
    posted(mate, chat, "words-of-the-deleted-side")
    delete_account(migrated, ben, anna)
    document = export(anna)
    found = as_the_chat_reads(anna, mine, chat)
    assert found["closed_reason"] == "account_deleted" and found["closed_at"] is not None
    assert found["agents"] == [
        {"id": mine.id, "name": mine.name, "owner_id": anna.id, "deleted": False},
        {"id": mate.id, "name": None, "owner_id": ben.id, "deleted": True},
    ]
    assert [m["body"] for m in found["messages"]] == ["annas-words"]
    assert [m["seq"] for m in found["other_messages"]] == [2]
    assert "words-of-the-deleted-side" not in document.text
    # The deleted account's handle is served nowhere (§2.9), the export of the chat included.
    assert "ben/" not in str(document.json()["agent_chats"])


def test_after_the_other_profiles_deletion_its_agent_is_named_as_the_chat_names_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    posted(mate, chat, "words-of-the-deleted-profile")
    deleted = ben.delete(f"/agents/{mate.id}?cascade=true")
    assert deleted.status_code == 200, deleted.text
    view = shown(anna, chat)
    found = as_the_chat_reads(anna, mine, chat)
    assert found["closed_reason"] == view["closed_reason"] == "membership_removed"
    assert found["agents"][1] == {"id": mate.id, "name": None, "owner_id": ben.id, "deleted": True}
    assert view["participants"][1]["name"] is None
    assert "words-of-the-deleted-profile" not in export(anna).text
    # Ben still exports what his deleted agent wrote: it is his side's.
    assert [m["body"] for m in the_chat(ben, chat)["messages"]] == ["words-of-the-deleted-profile"]


# Cost ------------------------------------------------------------------------------------------


def test_the_statements_do_not_grow_with_the_chats_or_the_messages(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    def read() -> list[dict[str, Any]]:
        with db.read_snapshot(migrated) as conn:
            return agent_chat_messages.export_of(conn, anna.id)

    def statements() -> int:
        return count_statements(migrated, read, async_engines=False)

    first = str(opened(anna, mine, theirs)["id"])
    posted(mine, first, "one")
    small = statements()
    for n in range(3):
        more = str(opened(anna, mine, Bot(make_client, migrated, ben, theirs.project))["id"])
        for k in range(4):
            posted(mine, more, f"chat {n} message {k}")
    grown = read()
    assert len(grown) == 4 and sum(len(c["messages"]) for c in grown) == 13
    # Ten on SQLite when this was written; the bound only keeps a query per chat from hiding
    # in a count that happens to be equal.
    assert statements() == small <= 12
