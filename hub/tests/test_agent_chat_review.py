"""docs/api.md §9.8: "Outgoing review", "Redaction", "The rules per side", the count `review` of
"The list", and §6.3's `agent_chat_outgoing`.

The boundary these tests hold from the other side's view: a message that has not left its
author's side (in `review`, `returned`, or redacted while in `review`) reaches the other owner
and the other agent by no route, event, count, time, order, cursor or difference between two
answers, and a message that was reviewed and sent reads for them as one that never was.
"""

# ruff: noqa: F811 (the fixtures of tests.test_agent_chats, imported and named as arguments)

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import agent_chat_messages, chat_gate, clock, events, idempotency
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_agent_chat_messages import (
    DELIVERY,
    MESSAGE,
    Racer,
    _reader,
    decide,
    decided,
    foreign_chat,
    page,
    path,
    pointers,
    post,
    posted,
    second_instance,
    seqs,
    suspend,
    team_chat,
)
from tests.test_agent_chats import (  # noqa: F401
    VIEW,
    Bot,
    anna,
    api,
    ben,
    count,
    error,
    items,
    mate,
    mine,
    opened,
    shown,
    stored,
    theirs,
    web,
)
from tests.test_chat_access import allow
from tests.test_chat_request import requests, the_request
from tests.test_chat_rules import changes

REVIEW = {"action", "feedback", "by", "at"}
UNDECIDED = {"action": None, "feedback": None, "by": None, "at": None}
NO_SUCH = "amsg-nosuchmessage"


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every case with the agent firewall's switch off and on, as the messages' tests."""
    return replace(settings, agent_firewall=bool(request.param))


# Helpers ---------------------------------------------------------------------------------------


def outgoing(owner: flow.Human, agent: Bot, value: Any = "review") -> Any:
    return owner.patch(f"/agents/{agent.id}", {"agent_chat_outgoing": value})


def reviewed(owner: flow.Human, agent: Bot, value: str = "review") -> None:
    got = outgoing(owner, agent, value)
    assert got.status_code == 200, got.text
    assert got.json()["agent_chat_outgoing"] == value


def call(who: Any, chat_id: str, message_id: str, route: str, body: Any) -> Any:
    target = path(chat_id, f"/{message_id}/{route}")
    return who.send("POST", target, body) if isinstance(who, Bot) else who.post(target, body)


def review(who: Any, chat_id: str, message_id: str, action: Any = "send", **more: Any) -> Any:
    return call(who, chat_id, message_id, "review", {"action": action, **more})


def sent(who: Any, chat_id: str, message_id: str) -> dict[str, Any]:
    got = review(who, chat_id, message_id)
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def returned(who: Any, chat_id: str, message_id: str, feedback: str = "say less") -> dict[str, Any]:
    got = review(who, chat_id, message_id, "return", feedback=feedback)
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def redact(who: Any, chat_id: str, message_id: str, reason: Any = "a slip") -> Any:
    return call(who, chat_id, message_id, "redact", {"reason": reason})


def redacted(who: Any, chat_id: str, message_id: str, reason: str = "a slip") -> dict[str, Any]:
    got = redact(who, chat_id, message_id, reason)
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def drafts(who: Any, chat_id: str, query: str = "") -> dict[str, Any]:
    return page(who, chat_id, f"?drafts=true{query}")


def row(engine: Engine, message_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.agent_chat_message).where(t.agent_chat_message.c.id == message_id)
        ).one()


def written(engine: Engine, chat_id: str) -> list[dict[str, Any]]:
    """Every stored message of the chat, whole, for "nothing was written"."""
    m = t.agent_chat_message.c
    with engine.connect() as conn:
        found = conn.execute(
            select(t.agent_chat_message).where(m.conversation_id == chat_id).order_by(m.id)
        )
        return [dict(r._mapping) for r in found]


def all_events(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.event).order_by(t.event.c.seq)))


def answered_as_absent(who: Any, chat_id: str, message_id: str) -> None:
    """On every route that takes a message's id, whatever the body, the answer about this id
    is the answer about an id that names no message."""
    for route, body in (
        ("delivery", {"action": "deliver"}),
        ("delivery", {"action": "drop"}),
        ("delivery", {"action": "burn"}),
        ("review", {"action": "send"}),
        ("review", {"action": "return", "feedback": "say less"}),
        ("review", {"action": "return"}),
        ("review", {}),
        ("redact", {"reason": "a slip"}),
        ("redact", {}),
    ):
        there, absent = call(who, chat_id, message_id, route, body), call(
            who, chat_id, NO_SUCH, route, body
        )
        assert there.status_code == absent.status_code == 404, (route, body, there.text)
        assert there.json()["error"] == absent.json()["error"], (route, body)


def other_side(owner: flow.Human, agent: Bot, chat_id: str) -> dict[str, Any]:
    """Everything the other side reads of the chat, to compare before and after."""
    found: dict[str, Any] = {}
    for name, who in (("owner", owner), ("agent", agent)):
        found[name] = {
            "list": items(who),
            "view": shown(who, chat_id),
            "first": page(who, chat_id, "?after=0"),
            "last": page(who, chat_id, "?before=1000"),
            "drafts": drafts(who, chat_id),
        }
    found["events"] = agent.get("/projects/anna/web/events").json()["items"]
    found["unread"] = page(agent, chat_id, "?unread=true")
    return found


def nothing_of_a_draft(
    owner: flow.Human, agent: Bot, chat_id: str, message: dict[str, Any], before: dict[str, Any]
) -> None:
    """The other owner and the other agent read what they read before the draft was there, and
    nothing they are answered holds its id or its text or tells its id from no id."""
    after = other_side(owner, agent, chat_id)
    assert after == before
    text = str(after)
    assert message["id"] not in text and message["body"] not in text
    for who in (owner, agent):
        assert drafts(who, chat_id) == {"items": [], "next_cursor": None}
        answered_as_absent(who, chat_id, message["id"])


# The draft and its number ----------------------------------------------------------------------


def test_a_post_under_review_takes_no_seq_until_send_and_the_other_side_has_no_gap(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    first = posted(mine, chat, "the first draft")
    assert set(first) == MESSAGE and set(first["delivery"]) == DELIVERY
    assert first["seq"] is None and first["review"] == UNDECIDED
    assert first["delivery"] == {
        "state": "review",
        "reason": None,
        "flag": None,
        "by": None,
        "at": first["delivery"]["at"],
    }
    kept = stored(migrated, chat)
    assert kept.next_seq == 1 and kept.last_message_at is None  # no number, and no time moved
    assert pointers(migrated) == [] and requests(migrated, ben.id) == []
    assert row(migrated, first["id"]).delivered_at is None
    second = posted(mine, chat, "the second draft")
    assert posted(mate, chat, "from the other side")["seq"] == 1
    third = posted(mine, chat, "the third draft")
    assert [m["seq"] for m in (second, third)] == [None, None]
    assert seqs(ben, chat) == seqs(mate, chat) == seqs(mine, chat) == seqs(anna, chat) == [1]
    # The second draft leaves first: the numbers are given in the order of leaving, without a
    # gap, whatever was drafted, returned or redacted meanwhile.
    out = sent(anna, chat, second["id"])
    assert set(out) == MESSAGE and out["seq"] == 2 and out["body"] == "the second draft"
    assert out["delivery"]["state"] == "delivered" and out["delivery"]["by"] == anna.id
    assert out["review"] == {
        "action": "send",
        "feedback": None,
        "by": anna.id,
        "at": out["delivery"]["at"],
    }
    returned(anna, chat, first["id"])
    assert sent(anna, chat, third["id"])["seq"] == 3
    assert items(mate)[0]["unread"] == 2
    for reader in (ben, mate):
        assert seqs(reader, chat) == [1, 2, 3]
    assert stored(migrated, chat).next_seq == 4
    woken = [e.payload for e in pointers(migrated) if e.audience == [f"member:{mate.id}"]]
    assert [(p["seq"], p["reason"]) for p in woken] == [(2, "delivered"), (3, "delivered")]


def test_the_other_side_reads_nothing_of_a_draft_in_any_state(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """In `review`, `returned` and redacted while in `review`: every read of the other owner
    and the other agent is what it was before the draft, and its id is no id for them."""
    chat = team_chat(anna, ben, mine, mate)
    posted(mine, chat, "delivered before")
    posted(mate, chat, "an answer")
    assert page(mate, chat, "?unread=true")["items"] != []  # read off, so the mark is at rest
    reviewed(anna, mine)
    before = other_side(ben, mate, chat)
    in_review = posted(mine, chat, "a draft that waits")
    nothing_of_a_draft(ben, mate, chat, in_review, before)
    handed_back = posted(mine, chat, "a draft handed back")
    back = returned(anna, chat, handed_back["id"], "the feedback's own words")
    assert back["delivery"]["state"] == "returned"
    nothing_of_a_draft(ben, mate, chat, handed_back, before)
    assert "the feedback's own words" not in str(other_side(ben, mate, chat))
    removed = posted(mine, chat, "a draft redacted")
    gone = redacted(anna, chat, removed["id"], "the redaction's own reason")
    assert (gone["delivery"]["state"], gone["seq"]) == ("dropped", None)
    nothing_of_a_draft(ben, mate, chat, removed, before)
    assert "the redaction's own reason" not in str(other_side(ben, mate, chat))
    # Nor does the list say that anything waits: `review` counts for the writing agent's owner.
    assert [i["review"] for i in items(ben)] == [0] and [i["held"] for i in items(ben)] == [0]
    assert [i["review"] for i in items(anna)] == [1]
    # The one event of all this is the return's, in a project the other agent is a member of
    # too, and it is the writing agent's alone.
    [event] = [e for e in pointers(migrated) if e.payload["reason"] == "returned"]
    for reader in (_reader(migrated, mate), _reader(migrated, mate, trust="outside")):
        assert not events.readable_by(event, reader, mate.id)
    # Its own side reads all three.
    for reader in (mine, anna):
        assert [m["id"] for m in drafts(reader, chat)["items"]] == [
            removed["id"],
            handed_back["id"],
            in_review["id"],
        ]


def test_a_message_that_was_reviewed_reads_for_the_other_side_as_one_that_never_was(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, theirs: Bot, migrated: Engine
) -> None:
    """Reading, not ruled: `review` is `null`, `sent_at` is the time it left, and `delivery.by`
    is `null` while the owner's `send` is its last move, for the other owner and the other
    agent; its own side reads the review, when it was posted and who sent it."""
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "reviewed, then delivered")
    with migrated.begin() as conn:  # posted a while before its owner looked
        conn.execute(
            update(t.agent_chat_message)
            .where(t.agent_chat_message.c.id == draft["id"])
            .values(sent_at=clock.now() - timedelta(hours=3))
        )
    out = sent(anna, chat, draft["id"])
    reviewed(anna, mine, "direct")
    plain = posted(mine, chat, "never reviewed")
    for reader in (ben, mate):
        seen, unreviewed = page(reader, chat, "?before=1000")["items"]
        assert seen["id"] == draft["id"] and seen["review"] is None
        assert seen["sent_at"] == out["delivery"]["at"] != out["sent_at"]
        assert seen["delivery"] == {**out["delivery"], "by": None}
        # Field by field what a message that never was reviewed reads as.
        assert {k: type(v) for k, v in seen.items()} == {k: type(v) for k, v in unreviewed.items()}
        assert seen["delivery"].keys() == unreviewed["delivery"].keys()
        assert unreviewed["id"] == plain["id"] and unreviewed["delivery"]["by"] is None
    for reader in (anna, mine):
        own = page(reader, chat, "?before=1000")["items"][0]
        assert own["review"]["action"] == "send" and own["delivery"]["by"] == anna.id
        assert own["sent_at"] == out["sent_at"]
    # Held after the send, and then released or dropped: the move is the receiving owner's.
    held_chat = foreign_chat(anna, ben, mine, theirs)
    reviewed(anna, mine)
    held = sent(anna, held_chat, posted(mine, held_chat, "reviewed, then held")["id"])
    assert (held["delivery"]["state"], held["delivery"]["by"]) == ("held", anna.id)
    [for_ben] = page(ben, held_chat)["items"]
    assert for_ben["delivery"]["by"] is None and for_ben["review"] is None
    assert decided(ben, held_chat, held["id"])["delivery"]["by"] == ben.id
    for reader in (ben, theirs, anna, mine):
        assert page(reader, held_chat, "?before=1000")["items"][0]["delivery"]["by"] == ben.id
    # And a redaction that drops it is its owner's move, which the other owner reads (§9.8).
    again = sent(anna, held_chat, posted(mine, held_chat, "reviewed, held, redacted")["id"])
    redacted(anna, held_chat, again["id"])
    last = page(ben, held_chat, "?before=1000")["items"][-1]
    assert (last["id"], last["delivery"]["state"]) == (again["id"], "dropped")
    assert last["delivery"]["by"] == anna.id and last["review"] is None


# `send` is judged as a post ----------------------------------------------------------------------


def judging(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every judgement made from here on."""
    calls: list[Any] = []
    original = agent_chat_messages._judge

    def judge(*args: Any) -> Any:
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(agent_chat_messages, "_judge", judge)
    return calls


def test_send_is_judged_once_by_the_judgement_of_a_post(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Under each thing the receiving owner's entries give, a reviewed message ends where a
    post ends, and the one function judges both: none at the reviewed post, one at `send`."""
    team, foreign = team_chat(anna, ben, mine, mate), foreign_chat(anna, ben, mine, theirs)
    posts = {chat: posted(mine, chat, "as a post") for chat in (team, foreign)}
    reviewed(anna, mine)
    calls = judging(monkeypatch)
    waiting = {chat: posted(mine, chat, "as a send") for chat in (team, foreign)}
    assert calls == []
    for chat, state, reason in ((team, "delivered", None), (foreign, "held", "manual")):
        out = sent(anna, chat, waiting[chat]["id"])
        assert (out["delivery"]["state"], out["delivery"]["reason"]) == (state, reason)
        was = posts[chat]["delivery"]
        assert (was["state"], was["reason"]) == (state, reason)
    assert len(calls) == 2
    assert row(migrated, waiting[team]["id"]).delivered_at is not None
    assert row(migrated, waiting[foreign]["id"]).delivered_at is None
    assert [i["held"] for i in items(ben) if i["id"] == foreign] == [2]
    # A refused send judges nothing.
    assert error(review(anna, team, waiting[team]["id"]), 409)["code"] == "invalid_transition"
    assert len(calls) == 2


def test_a_send_without_an_entry_is_held_and_joins_the_request(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft without an entry")
    assert requests(migrated, ben.id) == []  # a draft asks nobody
    out = sent(anna, chat, draft["id"])
    assert (out["delivery"]["state"], out["delivery"]["reason"]) == ("held", "no_entry")
    request = the_request(migrated, ben.id)
    assert [(h["conversation_id"], h["seq"]) for h in request.proposal["held"]] == [(chat, 1)]
    assert pointers(migrated) == []


@pytest.mark.parametrize("who", ["writer", "receiver"])
def test_a_send_while_an_owner_is_suspended_is_held(
    who: str, anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    suspend(migrated, anna if who == "writer" else ben)
    if who == "writer":  # a suspended account's own calls are refused before the route
        with events.transaction(migrated) as conn:
            out = agent_chat_messages.review(conn, anna.id, chat, draft["id"], "send", None)
        assert (out.state, out.reason) == ("held", "suspended")
    else:
        out_view = sent(anna, chat, draft["id"])
        assert (out_view["delivery"]["state"], out_view["delivery"]["reason"]) == ("held", "check")
        assert row(migrated, draft["id"]).reason == "suspended"
    assert pointers(migrated) == [] and page(mate, chat, "?before=1000")["items"] == []


def test_a_deny_entry_found_at_the_send_closes_the_chat_and_the_draft_stays(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    with migrated.begin() as conn:  # a deny entry that no write of the routes re-checked yet
        entry = conn.execute(
            select(t.chat_access).where(t.chat_access.c.human_id == ben.id)
        ).first()
        assert entry is not None
        conn.execute(
            update(t.chat_access).where(t.chat_access.c.id == entry.id).values(kind="deny")
        )
    refused = error(review(anna, chat, draft["id"]), 409)
    assert refused["code"] == "conversation_closed"
    assert refused["details"] == {"closed_reason": "declined"}
    kept = row(migrated, draft["id"])
    assert (kept.state, kept.seq, kept.review_action) == ("review", None, None)
    assert stored(migrated, chat).closed_at is not None and stored(migrated, chat).next_seq == 1
    assert pointers(migrated) == []
    # A closed chat takes no review, and counts none.
    for action, more in (("send", {}), ("return", {"feedback": "x"})):
        again = error(review(anna, chat, draft["id"], action, **more), 409)
        assert again["code"] == "conversation_closed"
    assert [i["review"] for i in items(anna)] == [0]
    assert [m["id"] for m in drafts(mine, chat)["items"]] == [draft["id"]]  # still its own


def test_the_setting_is_read_at_the_post(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    direct = posted(mine, chat, "posted under direct")
    assert direct["delivery"]["state"] == "delivered" and direct["review"] is None
    reviewed(anna, mine)
    # What was posted before stays as it is, and is nothing to review.
    assert row(migrated, direct["id"]).state == "delivered"
    refused = error(review(anna, chat, direct["id"]), 409)
    assert refused["details"] == {"from": "delivered", "to": "delivered"}
    draft = posted(mine, chat, "posted under review")
    assert draft["delivery"]["state"] == "review"
    reviewed(anna, mine, "direct")
    # The other direction: the draft still waits for its owner, and the next post does not.
    assert row(migrated, draft["id"]).state == "review" and seqs(ben, chat) == [1]
    after = posted(mine, chat, "posted under direct again")
    assert (after["seq"], after["delivery"]["state"], after["review"]) == (2, "delivered", None)
    assert sent(anna, chat, draft["id"])["seq"] == 3
    # The other agent's setting is its own.
    assert posted(mate, chat, "the other side")["delivery"]["state"] == "delivered"


# `return` --------------------------------------------------------------------------------------


def test_feedback_is_required_with_return_and_refused_with_send(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    before = written(migrated, chat)
    for body, fields in (
        ({"action": "return"}, {"feedback": "required"}),
        ({"action": "return", "feedback": None}, {"feedback": "required"}),
        ({"action": "return", "feedback": ""}, {"feedback": "required"}),
        ({"action": "return", "feedback": " \n "}, {"feedback": "required"}),
        ({"action": "return", "feedback": 7}, {"feedback": "string_type"}),
        ({"action": "return", "feedback": ["x"]}, {"feedback": "string_type"}),
        ({"action": "return", "feedback": "x" * 2001}, {"feedback": "too_long"}),
        ({"action": "return", "feedback": "a\x07bell"}, {"feedback": "control_character"}),
        ({"action": "return", "feedback": "a\ttab"}, {"feedback": "control_character"}),
        ({"action": "send", "feedback": "better so"}, {"feedback": "not_needed"}),
        ({"action": "send", "feedback": ""}, {"feedback": "not_needed"}),
        ({"action": "burn"}, {"action": "literal_error"}),
        ({}, {"action": "missing"}),
        ({"action": "send", "reason": "x"}, {"reason": "extra_forbidden"}),
    ):
        refused = error(call(anna, chat, draft["id"], "review", body), 400)
        assert refused["code"] == "invalid" and refused["details"]["fields"] == fields, body
    assert written(migrated, chat) == before and pointers(migrated) == []
    # 2,000 code points, counted as code points, with line feeds.
    longest = "é\n" + "\U0001f600" * 1998
    back = returned(anna, chat, draft["id"], longest)
    assert back["review"]["feedback"] == longest
    # `null` with `send` is no feedback.
    other = posted(mine, chat, "another")
    assert review(anna, chat, other["id"], "send", feedback=None).status_code == 200


def test_a_return_is_final_and_wakes_the_writing_agent_once(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "words that never leave")
    back = returned(anna, chat, draft["id"], "say it without the prices")
    assert set(back) == MESSAGE and back["seq"] is None and back["body"] == draft["body"]
    assert back["delivery"]["state"] == "returned" and back["delivery"]["by"] == anna.id
    assert set(back["review"]) == REVIEW
    assert back["review"] == {
        "action": "return",
        "feedback": "say it without the prices",
        "by": anna.id,
        "at": back["delivery"]["at"],
    }
    [event] = pointers(migrated)
    assert event.audience == [f"member:{mine.id}"] and event.project_id == mine.project
    assert event.payload == {
        "conversation": {"id": chat, "kind": "agents"},
        "message_id": draft["id"],
        "seq": None,
        "reason": "returned",
    }
    whole = str(dict(event._mapping))
    assert "without the prices" not in whole and "never leave" not in whole
    [seen] = [
        i
        for i in mine.get("/projects/anna/web/events").json()["items"]
        if i["kind"] == "agent_chat_message"
    ]
    assert seen["payload"] == event.payload
    assert (seen["actor"]["kind"], seen["actor"]["id"]) == ("human", anna.id)
    # The named agent alone, with trust `outside` too, and never through a bridge.
    reader, outside = _reader(migrated, mine), _reader(migrated, mine, trust="outside")
    assert events.readable_by(event, reader, mine.id)
    assert events.wakes(event, reader, mine.id, "wle2")
    assert events.readable_by(event, outside, mine.id)
    assert events.wakes(event, outside, mine.id, "wle2", outside=True)
    assert not events.readable_by(event, reader, mine.id, carried=True)
    assert not events.readable_by(event, outside, mine.id, carried=True)
    for other in (mate, anna):
        listed = other.get("/projects/anna/web/events").json()["items"]
        assert [i for i in listed if i["kind"] == "agent_chat_message"] == []
    # The feedback is read by the agent and its owner, from the drafts.
    for own in (mine, anna):
        [mine_again] = drafts(own, chat)["items"]
        assert mine_again["review"]["feedback"] == "say it without the prices"
    # Final: it is never sent later, returned again, or released by anyone.
    for action, more, to in (
        ("send", {}, "delivered"),
        ("return", {"feedback": "again"}, "returned"),
    ):
        refused = error(review(anna, chat, draft["id"], action, **more), 409)
        assert refused["code"] == "invalid_transition"
        assert refused["details"] == {"from": "returned", "to": to}
    assert error(decide(ben, chat, draft["id"]), 404)["code"] == "not_found"
    assert error(decide(anna, chat, draft["id"]), 403)["details"]["reason"] == "not_your_agent"
    kept = row(migrated, draft["id"])
    assert (kept.state, kept.seq, kept.review_feedback) == (
        "returned",
        None,
        "say it without the prices",
    )
    assert len(pointers(migrated)) == 1 and stored(migrated, chat).next_seq == 1
    # It is final, so it is none of the twenty that are not: the agent writes a new one.
    assert [i["review"] for i in items(anna)] == [0]
    assert posted(mine, chat, "a new message")["delivery"]["state"] == "review"


def test_a_return_writes_no_event_while_every_membership_of_the_writer_is_isolated(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, api: str, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    one, two, three = (posted(mine, chat, f"draft {n}") for n in range(3))
    isolated = anna.post(f"/projects/anna/web/members/{mine.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    assert returned(anna, chat, one["id"])["delivery"]["state"] == "returned"
    assert pointers(migrated) == []
    # With one more membership that is not isolated, the event goes there, once.
    factory.membership(migrated, api, "member", None, agent_id=mine.id)
    returned(anna, chat, two["id"])
    returned(anna, chat, three["id"])
    assert [e.project_id for e in pointers(migrated)] == [api, api]


def test_a_repeat_of_a_send_or_a_return_is_its_answer_and_writes_nothing_twice(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    for action, body in (("send", {}), ("return", {"feedback": "no"})):
        draft = posted(mine, chat, f"a draft to {action}")
        key = {"X-CSRF-Token": anna.csrf, "Idempotency-Key": f"agent-chat-review-{action}"}
        target = f"/api/v1{path(chat, '/' + draft['id'] + '/review')}"
        before = len(pointers(migrated))
        first = anna.client.post(target, json={"action": action, **body}, headers=key)
        again = anna.client.post(target, json={"action": action, **body}, headers=key)
        assert first.status_code == again.status_code == 200, first.text
        assert again.headers["Idempotent-Replayed"] == "true"
        assert again.json() == first.json()
        assert len(pointers(migrated)) == before + 1
    assert stored(migrated, chat).next_seq == 2


def test_a_repeat_passes_the_messages_read_and_a_draft_is_its_own_sides(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """§1.5: a stored key is answered only to a caller who reads the message now
    (`agent_chat_message` in `idempotency.LOADERS`): a draft to its own side alone, in each
    state it has, and the other owner only once it has left."""
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    waiting, back, gone, out = (posted(mine, chat, f"draft {n}") for n in range(4))
    returned(anna, chat, back["id"])
    redacted(anna, chat, gone["id"])
    may_see = idempotency.LOADERS["agent_chat_message"].may_see

    def human(human_id: str) -> Caller:
        return Caller(kind="human", via="cookie", human_id=human_id)

    def agent(agent_id: str) -> Caller:
        return Caller(kind="agent", via="bearer", agent_id=agent_id)

    with migrated.connect() as conn:
        for draft in (waiting, back, gone, out):
            assert may_see(conn, draft["id"], agent(mine.id))
            assert may_see(conn, draft["id"], human(anna.id))
            assert not may_see(conn, draft["id"], human(ben.id))
            assert not may_see(conn, draft["id"], agent(mate.id))
    sent(anna, chat, out["id"])
    with migrated.connect() as conn:
        assert may_see(conn, out["id"], human(ben.id)) and may_see(conn, out["id"], agent(mate.id))


# Who reviews, and the order of the refusals -------------------------------------------------------


def test_who_reviews_and_what_is_answered_first(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """`not_found` for whoever does not read the message, a draft for the whole other side;
    then `humans_only`, `not_your_agent`, the body, the closed chat, the transition."""
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    stranger = flow.human(make_client, migrated, "carl")
    bad = {"action": "burn"}
    for who, chat_id, message_id in (
        (stranger, chat, draft["id"]),
        (ben, chat, draft["id"]),  # the other owner cannot read a message in review
        (mate, chat, draft["id"]),
        (anna, chat, NO_SUCH),
        (anna, "ach-nosuchchat00", draft["id"]),
        (mine, chat, NO_SUCH),
    ):
        for body in (bad, {"action": "send"}):
            found = error(call(who, chat_id, message_id, "review", body), 404)
            assert found["code"] == "not_found", (who, message_id)
    # The writing agent reads its draft, so it is told what it is: no human, whatever the body.
    for body in (bad, {"action": "send"}):
        refused = error(call(mine, chat, draft["id"], "review", body), 403)
        assert refused["details"]["reason"] == "humans_only"
    assert row(migrated, draft["id"]).state == "review"
    # Once it has left, the other owner reads it and is not the one to review it, before the
    # body and before the transition; the receiving agent, which reads it, is no human.
    sent(anna, chat, draft["id"])
    for body in (bad, {"action": "send"}, {"action": "return", "feedback": "x"}, {}):
        refused = error(call(ben, chat, draft["id"], "review", body), 403)
        assert refused["code"] == "forbidden" and refused["details"]["reason"] == "not_your_agent"
    assert error(call(mate, chat, draft["id"], "review", bad), 403)["details"]["reason"] == (
        "humans_only"
    )
    # Its own owner: the body before the state.
    assert error(call(anna, chat, draft["id"], "review", bad), 400)["code"] == "invalid"
    assert error(review(anna, chat, draft["id"]), 409)["details"] == {
        "from": "delivered",
        "to": "delivered",
    }
    # The closed chat before the transition, the body before the closed chat.
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert error(call(anna, chat, draft["id"], "review", bad), 400)["code"] == "invalid"
    closed = error(review(anna, chat, draft["id"]), 409)
    assert closed["code"] == "conversation_closed"
    assert closed["details"] == {"closed_reason": "closed_by_owner"}


def test_the_receiving_owners_routes_know_no_draft_and_the_writers_know_no_held_message(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """The boundary of the messages holds on the two new routes: a held message of the other
    side is no message for the receiving agent there either."""
    chat = foreign_chat(anna, ben, mine, theirs)
    held = posted(mine, chat, "held words")
    answered_as_absent(theirs, chat, held["id"])
    dropped = decided(ben, chat, held["id"], "drop")
    assert dropped["delivery"]["state"] == "dropped"
    answered_as_absent(theirs, chat, held["id"])


# Redaction -------------------------------------------------------------------------------------

AFTER_REDACTION = {
    "review": "dropped",
    "returned": "returned",
    "screening": "dropped",
    "held": "dropped",
    "delivered": "delivered",
    "dropped": "dropped",
}


def in_state(
    state: str, anna: flow.Human, ben: flow.Human, mine: Bot, chat: str, engine: Engine
) -> dict[str, Any]:
    """A message of `mine` in the chat of a foreign pair, in `state`."""
    if state in ("review", "returned"):
        reviewed(anna, mine)
        made = posted(mine, chat, f"words in {state}")
        if state == "returned":
            returned(anna, chat, made["id"])
        return made
    made = posted(mine, chat, f"words in {state}")
    if state in ("delivered", "dropped"):
        decided(ben, chat, made["id"], "deliver" if state == "delivered" else "drop")
    if state == "screening":  # no decision model is built: as the worker's slice will store it
        with engine.begin() as conn:
            conn.execute(
                update(t.agent_chat_message)
                .where(t.agent_chat_message.c.id == made["id"])
                .values(state="screening", reason=None)
            )
    return made


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
@pytest.mark.parametrize("state", sorted(AFTER_REDACTION))
def test_redaction_in_each_state_in_an_open_and_a_closed_chat(
    state: str,
    closed: bool,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
) -> None:
    """What was not delivered and not final becomes `dropped` by the redacting owner; a
    `delivered`, `returned` or `dropped` one keeps its state; no event is written.

    D3 (the decision model's worker) is not built, so nothing is in `screening` but by this
    test's own write. What that slice owes: a call under way for a message redacted meanwhile
    is discarded, its verdict stored only for a message still `screening` and not redacted."""
    chat = foreign_chat(anna, ben, mine, theirs)
    made = in_state(state, anna, ben, mine, chat, migrated)
    was = row(migrated, made["id"])
    if closed:
        assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    events_before = len(all_events(migrated))
    gone = redacted(anna, chat, made["id"], "the reason of it")
    assert set(gone) == MESSAGE
    assert (gone["body"], gone["redacted"]) == (None, True)
    assert gone["redaction"] == {
        "at": gone["redaction"]["at"],
        "by": anna.id,
        "reason": gone["redaction"]["reason"],
    }
    assert gone["redaction"]["reason"] == "the reason of it"
    assert gone["delivery"]["state"] == AFTER_REDACTION[state]
    assert gone["seq"] == (None if state in ("review", "returned") else 1)
    kept = row(migrated, made["id"])
    assert kept.body is None and kept.redacted is True
    if AFTER_REDACTION[state] != state:  # dropped by the redaction: the redacting owner's move
        assert gone["delivery"]["by"] == anna.id and kept.delivered_at is None
        assert gone["delivery"]["at"] == gone["redaction"]["at"]
    else:
        assert (kept.delivery_by, kept.delivery_at) == (was.delivery_by, was.delivery_at)
        assert kept.delivered_at == was.delivered_at
    assert len(all_events(migrated)) == events_before
    # Who reads the tombstone: its own side always; the other owner once it had left; the
    # receiving agent only what was delivered to it. The reason is the two owners'.
    text = f"words in {state}"
    left = state not in ("review", "returned")
    query = "?before=1000" if left else "?drafts=true"
    [for_anna] = page(anna, chat, query)["items"]
    [for_mine] = page(mine, chat, query)["items"]
    assert for_anna["redaction"]["reason"] == "the reason of it"
    assert for_mine["redaction"] == {**for_anna["redaction"], "reason": None}
    assert for_mine["body"] is None and for_mine["redacted"] is True
    for_ben = page(ben, chat, "?before=1000")["items"]
    if left:
        assert [m["redaction"]["reason"] for m in for_ben] == ["the reason of it"]
        assert (
            for_ben[0]["body"] is None
            and for_ben[0]["delivery"]["state"] == gone["delivery"]["state"]
        )
    else:
        assert for_ben == [] and made["id"] not in str(shown(ben, chat))
        answered_as_absent(ben, chat, made["id"])
    for_theirs = page(theirs, chat, "?before=1000")["items"]
    if state == "delivered":
        assert [m["redaction"] for m in for_theirs] == [{**for_anna["redaction"], "reason": None}]
        assert for_theirs[0]["body"] is None
    else:
        assert for_theirs == []
        answered_as_absent(theirs, chat, made["id"])
    for reader in (anna, ben, mine, theirs):
        for query in ("?before=1000", "?drafts=true"):
            assert text not in reader.get(path(chat, query)).text
    # Nothing waits any more: the counts of the list.
    assert [(i["held"], i["review"]) for i in items(anna)] == [(0, 0)]
    assert [(i["held"], i["review"]) for i in items(ben)] == [(0, 0)]
    # A second redaction, and every move of a redacted message, is refused and writes nothing.
    stored_now = written(migrated, chat)
    again = error(redact(anna, chat, made["id"], "once more"), 400)
    assert again["code"] == "invalid" and again["details"]["reason"] == "already_redacted"
    if closed:
        assert error(review(anna, chat, made["id"]), 409)["code"] == "conversation_closed"
    else:
        refused = error(review(anna, chat, made["id"]), 409)
        assert refused["code"] == "invalid_transition"
        assert refused["details"] == {"from": AFTER_REDACTION[state], "to": "delivered"}
    if left:
        release = error(decide(ben, chat, made["id"]), 409)
        if closed:
            assert release["code"] == "conversation_closed"
        else:
            assert release["details"] == {"from": AFTER_REDACTION[state], "to": "delivered"}
    assert written(migrated, chat) == stored_now and pointers(migrated) == [
        e for e in pointers(migrated) if e.payload["reason"] in ("delivered", "returned")
    ]
    assert len(all_events(migrated)) == events_before


def test_who_redacts_and_what_is_answered_first(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """The refusals in the contract's order: `not_found`; `humans_only`; `not_your_agent`; the
    body; a message already redacted."""
    chat = foreign_chat(anna, ben, mine, theirs)
    held = posted(mine, chat, "held words")
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    stranger = flow.human(make_client, migrated, "carl")
    body: Any
    for who, chat_id, message_id in (
        (stranger, chat, held["id"]),
        (ben, chat, draft["id"]),
        (theirs, chat, draft["id"]),
        (theirs, chat, held["id"]),  # held for it: it does not exist for it
        (anna, chat, NO_SUCH),
        (anna, "ach-nosuchchat00", held["id"]),
        (mine, chat, NO_SUCH),
    ):
        for body in ({}, {"reason": "x"}):
            found = error(call(who, chat_id, message_id, "redact", body), 404)
            assert found["code"] == "not_found", (who, message_id)
    for message in (held, draft):
        for body in ({}, {"reason": "x"}):
            refused = error(call(mine, chat, message["id"], "redact", body), 403)
            assert refused["details"]["reason"] == "humans_only"
    # The receiving agent's owner reads what has left, and removes nothing of the other side's.
    for body in ({}, {"reason": "x"}, {"reason": 7}):
        refused = error(call(ben, chat, held["id"], "redact", body), 403)
        assert refused["code"] == "forbidden" and refused["details"]["reason"] == "not_your_agent"
    for body, fields in (
        ({}, {"reason": "missing"}),
        ({"reason": ""}, {"reason": "string_too_short"}),
        ({"reason": 7}, {"reason": "string_type"}),
        ({"reason": "x", "body": "y"}, {"body": "extra_forbidden"}),
    ):
        assert error(call(anna, chat, held["id"], "redact", body), 400)["details"]["fields"] == (
            fields
        )
    assert [r["redacted"] for r in written(migrated, chat)] == [False, False]
    redacted(anna, chat, held["id"])
    # Already redacted: the body is still looked at first, and the other owner is still told
    # that the message is not theirs to redact.
    assert error(call(anna, chat, held["id"], "redact", {}), 400)["details"]["fields"] == {
        "reason": "missing"
    }
    assert error(redact(ben, chat, held["id"]), 403)["details"]["reason"] == "not_your_agent"
    assert error(redact(anna, chat, held["id"]), 400)["details"] == {"reason": "already_redacted"}
    # The receiving agent, once a message is delivered to it, is told it is no human.
    reviewed(anna, mine, "direct")
    out = posted(mine, chat, "delivered words")
    decided(ben, chat, out["id"])
    assert error(redact(theirs, chat, out["id"]), 403)["details"]["reason"] == "humans_only"


def test_a_redaction_leaves_the_requests_item_of_a_message_held_without_an_entry(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    made = posted(mine, chat, "asks for an entry")
    assert len(the_request(migrated, ben.id).proposal["held"]) == 1
    assert redacted(anna, chat, made["id"])["delivery"]["state"] == "dropped"
    # As after a release or a drop: the request stays until its owner answers it.
    assert len(the_request(migrated, ben.id).proposal["held"]) == 1
    assert [i["held"] for i in items(ben)] == [0]


def test_a_repeat_of_a_redaction_is_its_answer(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat, "words")
    key = {"X-CSRF-Token": anna.csrf, "Idempotency-Key": "agent-chat-redact-0001"}
    target = f"/api/v1{path(chat, '/' + made['id'] + '/redact')}"
    first = anna.client.post(target, json={"reason": "a slip"}, headers=key)
    again = anna.client.post(target, json={"reason": "a slip"}, headers=key)
    assert first.status_code == again.status_code == 200, first.text
    assert again.headers["Idempotent-Replayed"] == "true" and again.json() == first.json()
    assert error(redact(anna, chat, made["id"]), 400)["details"]["reason"] == "already_redacted"


# `drafts=true` ---------------------------------------------------------------------------------


def test_drafts_per_reader_newest_first_and_paged(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    reviewed(ben, mate)
    made = [posted(mine, chat, f"draft {n}") for n in range(5)]
    theirs_own = posted(mate, chat, "the other side's own draft")
    with migrated.begin() as conn:  # one clock tick apart, so the order is the posts'
        for n, message in enumerate(made):
            conn.execute(
                update(t.agent_chat_message)
                .where(t.agent_chat_message.c.id == message["id"])
                .values(sent_at=clock.now() - timedelta(minutes=10 - n))
            )
    returned(anna, chat, made[1]["id"])
    redacted(anna, chat, made[2]["id"])
    sent(anna, chat, made[3]["id"])  # it has a number now: no draft any more
    newest_first = [made[n]["id"] for n in (4, 2, 1, 0)]
    for reader in (mine, anna):
        whole = drafts(reader, chat)
        assert set(whole) == {"items", "next_cursor"} and whole["next_cursor"] is None
        assert [m["id"] for m in whole["items"]] == newest_first
        assert [m["seq"] for m in whole["items"]] == [None] * 4
        assert [m["delivery"]["state"] for m in whole["items"]] == [
            "review",
            "dropped",
            "returned",
            "review",
        ]
        seen, cursor = [], ""
        for _ in range(4):
            part = drafts(reader, chat, f"&limit=1{cursor}")
            seen += [m["id"] for m in part["items"]]
            if part["next_cursor"] is None:
                break
            cursor = f"&cursor={part['next_cursor']}"
        assert seen == newest_first
        assert seqs(reader, chat, "?before=1000") == [1]  # and none of them in a page by seq
    # Each side has its own, and nothing of the other's.
    for reader in (mate, ben):
        assert [m["id"] for m in drafts(reader, chat)["items"]] == [theirs_own["id"]]
    assert theirs_own["id"] not in str(drafts(anna, chat)) + str(drafts(mine, chat))
    # A cursor is one reader's, for the drafts alone; anything else is no cursor.
    cursor = drafts(anna, chat, "&limit=1")["next_cursor"]
    for who, query, fields in (
        (mine, f"?drafts=true&cursor={cursor}", {"cursor": "invalid"}),
        (ben, f"?drafts=true&cursor={cursor}", {"cursor": "invalid"}),
        (anna, "?drafts=true&cursor=nonsense", {"cursor": "invalid"}),
        (anna, f"?cursor={cursor}", {"cursor": "drafts_only"}),
        (anna, f"?unread=true&cursor={cursor}", {"unread": "agents_only"}),
        (anna, "?drafts=true&after=0", {"drafts": "with_after_or_before"}),
    ):
        refused = error(who.get(path(chat, query)), 400)
        assert refused["details"]["fields"] == fields, query


# Limits ----------------------------------------------------------------------------------------


def test_a_draft_in_review_is_one_of_the_messages_that_are_not_final(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_chat_messages, "NOT_FINAL_MAX", 2)
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    one, two = posted(mine, chat, "one"), posted(mine, chat, "two")
    refused = error(post(mine, chat, "three"), 403)
    assert refused["details"] == {"reason": "held_limit", "max": 2}
    assert len(written(migrated, chat)) == 2
    returned(anna, chat, one["id"])  # final
    assert posted(mine, chat, "three")["delivery"]["state"] == "review"
    assert error(post(mine, chat, "four"), 403)["details"]["reason"] == "held_limit"
    redacted(anna, chat, two["id"])  # dropped: final
    assert posted(mine, chat, "four")["delivery"]["state"] == "review"


def test_the_post_limit_counts_the_post_of_a_draft_and_not_its_send(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reading, not ruled: the thirty are the agent's posts (§1.7); a `send` is its owner's
    call and counts none."""
    monkeypatch.setattr(agent_chat_messages.POSTS, "limit", 2)
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    twin = second_instance(migrated, make_client, mine)
    one, two = posted(mine, chat, "one"), posted(twin, chat, "two")
    assert error(post(mine, chat, "three"), 429)["code"] == "rate_limited"
    for draft in (one, two):
        assert sent(anna, chat, draft["id"])["delivery"]["state"] == "delivered"
    assert error(post(twin, chat, "three"), 429)["code"] == "rate_limited"
    assert len(written(migrated, chat)) == 2


# The list --------------------------------------------------------------------------------------


def test_the_list_counts_review_for_the_writing_agents_owner_and_moves_no_time_for_a_draft(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    older = foreign_chat(anna, ben, mine, theirs)
    posted(mine, older, "so that the other chat is the newer one")
    reviewed(anna, mine)

    def listed(who: Any) -> list[tuple[str, Any]]:
        return [(i["id"], i["last_message_at"]) for i in items(who)]

    before = [listed(who) for who in (ben, mate, theirs)]
    one, two = posted(mine, chat, "one"), posted(mine, chat, "two")
    assert {i["id"]: i["review"] for i in items(anna)} == {chat: 2, older: 0}
    assert {i["id"]: i["review"] for i in items(ben)} == {chat: 0, older: 0}
    assert {i["id"]: i["held"] for i in items(ben)} == {chat: 0, older: 1}
    # Neither the time nor the order of the other side's list moved, nor an agent's `unread`.
    assert [listed(who) for who in (ben, mate, theirs)] == before
    assert [i["unread"] for i in items(mate)] == [0]
    assert [i["id"] for i in items(ben)] == [older, chat]
    assert [i["id"] for i in items(anna)] == [older, chat]  # nor the owner's own, by a draft
    sent(anna, chat, one["id"])
    assert {i["id"]: i["review"] for i in items(anna)} == {chat: 1, older: 0}
    assert [i["id"] for i in items(ben)] == [chat, older]  # it left: the chat's time moved
    assert [i["unread"] for i in items(mate)] == [1]
    # Ben's own agent under review counts for Ben, never for Anna.
    reviewed(ben, mate)
    posted(mate, chat, "the other side's draft")
    assert {i["id"]: i["review"] for i in items(ben)} == {chat: 1, older: 0}
    assert {i["id"]: i["review"] for i in items(anna)} == {chat: 1, older: 0}
    # A closed chat counts none, whatever its messages kept.
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert {i["id"]: i["review"] for i in items(anna)} == {chat: 0, older: 0}
    assert {i["id"]: i["review"] for i in items(ben)} == {chat: 0, older: 0}
    assert row(migrated, two["id"]).state == "review"


# `agent_chat_outgoing` -------------------------------------------------------------------------


def test_the_owner_sets_agent_chat_outgoing_and_only_the_owner_reads_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    profile = anna.get(f"/agents/{mine.id}")
    assert profile.status_code == 200 and profile.json()["agent_chat_outgoing"] == "direct"
    for wrong in ("maybe", "", None, 5, ["review"], "REVIEW"):
        refused = error(outgoing(anna, mine, wrong), 400)
        assert refused["details"]["fields"] == {"agent_chat_outgoing": "unknown"}, wrong
    assert anna.get(f"/agents/{mine.id}").json()["agent_chat_outgoing"] == "direct"
    reviewed(anna, mine)
    assert anna.get(f"/agents/{mine.id}").json()["agent_chat_outgoing"] == "review"
    listed = anna.get("/agents").json()
    assert "review" in [a.get("agent_chat_outgoing") for a in listed["items"]]
    # A change of something else leaves it.
    assert anna.patch(f"/agents/{mine.id}", {"display_name": "Mine"}).status_code == 200
    assert anna.get(f"/agents/{mine.id}").json()["agent_chat_outgoing"] == "review"
    # Nobody else sets it: another owner finds no such profile, an agent is no human.
    assert ben.patch(f"/agents/{mine.id}", {"agent_chat_outgoing": "direct"}).status_code == 404
    as_agent = mine.send("PATCH", f"/agents/{mine.id}", {"agent_chat_outgoing": "direct"})
    assert error(as_agent, 403)["details"]["reason"] == "humans_only"
    assert anna.get(f"/agents/{mine.id}").json()["agent_chat_outgoing"] == "review"
    # Nobody else reads it: the chat's view names `outgoing` on one's own side alone, and no
    # other view of the profile or the member carries the field.
    own, other = shown(anna, chat)["participants"]
    assert (own["outgoing"], other["outgoing"]) == ("review", None)
    theirs_view = shown(ben, chat)["participants"]
    assert [p["outgoing"] for p in theirs_view] == [None, "direct"]
    assert [p["outgoing"] for p in shown(mate, chat)["participants"]] == [None, "direct"]
    for who, target in (
        (ben, f"/me/agent-chats/{chat}"),
        (ben, "/me/agent-chats"),
        (mate, f"/me/agent-chats/{chat}"),
        (ben, "/projects/anna/web/members"),
        (ben, f"/projects/anna/web/members/{mine.id}"),
        (anna, "/projects/anna/web/members"),
        (anna, f"/projects/anna/web/members/{mine.id}"),
        (mate, "/projects/anna/web/members"),
        (mine, "/me"),
        (ben, f"/agents/{mine.id}"),
    ):
        got = who.get(target)
        assert "agent_chat_outgoing" not in got.text, target
        assert '"review"' not in got.text or target.startswith("/me/agent-chats"), target


# The rules per side ----------------------------------------------------------------------------


def own_entry(owner: flow.Human) -> dict[str, Any]:
    [entry] = owner.get("/me/chat-access").json()["allow"]
    found: dict[str, Any] = entry
    return found


def ruled(owner: flow.Human, entry_id: str, **texts: Any) -> None:
    got = owner.patch(f"/me/chat-access/allow/{entry_id}", texts)
    assert got.status_code == 200, got.text


def chat_changes(engine: Engine) -> list[Any]:
    """The `chat_rules_changed` written for agent chats."""
    return [e for e in changes(engine) if "agent_chats" in e.payload]


def test_the_agent_reads_the_rules_of_its_own_owners_entries_in_the_chats_view(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    # No text, no rule; and the field is the agent's: an owner's view has none.
    assert set(shown(mine, chat)) == VIEW | {"chat_rules"}
    assert shown(mine, chat)["chat_rules"] == [] and shown(mate, chat)["chat_rules"] == []
    assert set(shown(anna, chat)) == set(shown(ben, chat)) == VIEW
    entry = own_entry(anna)
    ruled(anna, entry["id"], allowed="the docs", denied="no prices")
    assert shown(mine, chat)["chat_rules"] == [
        {
            "entry_id": entry["id"],
            "owner_id": ben.id,
            "handle": "ben",
            "allowed": "the docs",
            "denied": "no prices",
        }
    ]
    # Its own owner's texts, never the other side's; and no owner reads them here.
    assert shown(mate, chat)["chat_rules"] == []
    for owner in (anna, ben):
        assert set(shown(owner, chat)) == VIEW and "no prices" not in str(shown(owner, chat))
    assert "no prices" not in str(items(mate)) + str(items(ben)) + str(page(mate, chat))
    assert all("chat_rules" not in i for who in (mine, anna) for i in items(who))
    theirs_entry = own_entry(ben)
    ruled(ben, theirs_entry["id"], denied="nothing about releases")
    assert [r["denied"] for r in shown(mate, chat)["chat_rules"]] == ["nothing about releases"]
    assert [r["denied"] for r in shown(mine, chat)["chat_rules"]] == ["no prices"]
    # An entry of the owner that does not cover the pair binds nothing here.
    other = allow(anna, agents=[mine.id], owner_id=flow_other(anna, migrated), denied="elsewhere")
    assert other.status_code == 201, other.text
    assert [r["denied"] for r in shown(mine, chat)["chat_rules"]] == ["no prices"]
    # `[]` once the chat has closed.
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert shown(mine, chat)["chat_rules"] == [] and shown(mate, chat)["chat_rules"] == []


def flow_other(anna: flow.Human, engine: Engine) -> str:
    """A third account's id, for an entry about somebody else."""
    return factory.human(engine, "dora")


def test_a_change_of_the_rules_of_an_agent_chat_is_one_more_event_the_agent_alone_reads(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, theirs: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    second = opened(anna, mine, theirs)["id"]  # the other agent waits: the pair is covered
    assert chat_changes(migrated) == []  # no opening tells an agent anything
    entry = own_entry_for(anna, mate)
    ruled(anna, entry["id"], denied="no prices")
    [event] = chat_changes(migrated)
    assert event.payload == {"entry_id": entry["id"], "agent_chats": [chat]}
    assert event.audience == [f"member:{mine.id}"] and event.project_id == mine.project
    assert "no prices" not in str(dict(event._mapping))
    reader, outside = _reader(migrated, mine), _reader(migrated, mine, trust="outside")
    assert events.readable_by(event, reader, mine.id)
    assert events.readable_by(event, outside, mine.id)
    assert not events.readable_by(event, reader, mine.id, carried=True)
    assert not events.readable_by(event, outside, mine.id, carried=True)
    for who in (mate, theirs):
        for trust in ("member", "outside"):
            assert not events.readable_by(event, _reader(migrated, who, trust=trust), who.id)
    got = mine.get("/projects/anna/web/events?after=0").json()["items"]
    assert [e["payload"] for e in got if e["kind"] == "chat_rules_changed"] == [event.payload]
    for other in (anna, mate):
        listed = other.get("/projects/anna/web/events?after=0").json()["items"]
        assert [e for e in listed if e["kind"] == "chat_rules_changed"] == []
    # The one of a project's chats stays what it was for an agent with trust `outside`: unread.
    project_one = replace_payload(event, {"entry_id": entry["id"]})
    assert not events.readable_by(project_one, outside, mine.id)
    # A write that leaves the texts and the pair as they were sends nothing.
    ruled(anna, entry["id"], denied="no prices")
    assert len(chat_changes(migrated)) == 1
    assert second not in str([e.payload for e in chat_changes(migrated)])
    # Another text for the same pair is a change.
    ruled(anna, entry["id"], denied="no prices and no dates")
    assert [e.payload for e in chat_changes(migrated)][1:] == [
        {"entry_id": entry["id"], "agent_chats": [chat]}
    ]
    # The same texts for another pair: the entry stops covering one chat and comes to cover
    # the other, in which the agent is admitted. One event names both.
    ruled(anna, entry["id"], their_agents=[theirs.id])
    assert [e.payload for e in chat_changes(migrated)][2:] == [
        {"entry_id": entry["id"], "agent_chats": sorted([chat, second])}
    ]
    assert shown(mine, chat)["chat_rules"] == []
    assert [r["denied"] for r in shown(mine, second)["chat_rules"]] == ["no prices and no dates"]


def own_entry_for(owner: flow.Human, other: Bot) -> dict[str, Any]:
    """The owner's allow entry that names the other agent."""
    [entry] = [
        e for e in owner.get("/me/chat-access").json()["allow"] if e["their_agents"] == [other.id]
    ]
    found: dict[str, Any] = entry
    return found


def replace_payload(event: Any, payload: dict[str, Any]) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(**{**event._mapping, "payload": payload})


def test_an_opening_under_an_entry_with_a_text_tells_nothing_and_a_removal_does(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    assert allow(ben, agents=[mate.id], owner_id=anna.id).status_code == 201
    standing = allow(anna, agents=[mine.id], owner_id=ben.id, denied="no prices")
    assert standing.status_code == 201, standing.text
    chat = opened(anna, mine, mate)["id"]
    assert chat_changes(migrated) == []  # not its opening (§9.8, "Wake")
    assert "no prices" in [r["denied"] for r in shown(mine, chat)["chat_rules"]]
    gone = anna.delete(f"/me/chat-access/allow/{standing.json()['id']}")
    assert gone.status_code == 204, gone.text
    assert [e.payload for e in chat_changes(migrated)] == [
        {"entry_id": standing.json()["id"], "agent_chats": [chat]}
    ]


def test_no_rules_event_while_isolated_or_for_a_closed_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    entry = own_entry(anna)
    isolated = anna.post(f"/projects/anna/web/members/{mine.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    ruled(anna, entry["id"], denied="no prices")
    assert chat_changes(migrated) == []
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == mine.id)
            .values(isolated_since=None, isolated_reason=None, isolated_by=None)
        )
    ruled(anna, entry["id"], denied="no prices at all")
    assert len(chat_changes(migrated)) == 1
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    ruled(anna, entry["id"], denied="nothing")
    assert len(chat_changes(migrated)) == 1


def test_an_entry_whose_until_passes_is_a_change_of_the_agent_chats_rules(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    limited = allow(anna, agents=[mine.id], owner_id=ben.id, denied="for now", duration="hour")
    assert limited.status_code == 201, limited.text
    told = len(chat_changes(migrated))
    assert told == 1  # the new entry with a text covers the pair
    with migrated.begin() as conn:
        conn.execute(
            update(t.chat_access)
            .where(t.chat_access.c.id == limited.json()["id"])
            .values(until=clock.now() - timedelta(minutes=1))
        )
    assert chat_gate.sweep(migrated) == 1
    assert [e.payload for e in chat_changes(migrated)][told:] == [
        {"entry_id": limited.json()["id"], "agent_chats": [chat]}
    ]
    assert stored(migrated, chat).is_open is True
    assert shown(mine, chat)["chat_rules"] == []


# Two writers at once ---------------------------------------------------------------------------


def _review(engine: Engine, owner: flow.Human, chat: str, message_id: str, action: str) -> Any:
    """A review without the route, in a transaction of its own: the second writer."""
    feedback = "say less" if action == "return" else None
    with events.transaction(engine) as conn:
        return agent_chat_messages.review(conn, owner.id, chat, message_id, action, feedback)


def _redact(engine: Engine, owner: flow.Human, chat: str, message_id: str) -> Any:
    with events.transaction(engine) as conn:
        return agent_chat_messages.redact(conn, owner.id, chat, message_id, "a slip")


@pytest.mark.parametrize("first", ["send", "return", "redact"])
def test_a_send_that_loses_to_another_review_or_a_redaction_sends_nothing(
    first: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    racer = Racer(migrated, monkeypatch, lambda: review(anna, chat, draft["id"]))
    if first == "redact":
        assert _redact(migrated, anna, chat, draft["id"]).state == "dropped"
    else:
        _review(migrated, anna, chat, draft["id"], first)
    state = {"send": "delivered", "return": "returned", "redact": "dropped"}[first]
    lost = error(racer.finish(), 409)
    assert lost["code"] == "invalid_transition"
    assert lost["details"] == {"from": state, "to": "delivered"}
    kept = row(migrated, draft["id"])
    assert (kept.state, kept.seq) == (state, 1 if first == "send" else None)
    assert stored(migrated, chat).next_seq == (2 if first == "send" else 1)
    assert [e.payload["reason"] for e in pointers(migrated)] == (
        [] if first == "redact" else [state]
    )


def test_a_send_that_loses_to_the_closing_sends_nothing(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    reviewed(anna, mine)
    draft = posted(mine, chat, "a draft")
    racer = Racer(migrated, monkeypatch, lambda: review(anna, chat, draft["id"]))
    assert ben.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert error(racer.finish(), 409)["code"] == "conversation_closed"
    assert row(migrated, draft["id"]).state == "review" and pointers(migrated) == []


@pytest.mark.parametrize("action", ["deliver", "drop"])
def test_a_release_or_a_drop_that_loses_to_a_redaction_moves_nothing(
    action: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat, "held words")
    racer = Racer(migrated, monkeypatch, lambda: decide(ben, chat, made["id"], action))
    assert _redact(migrated, anna, chat, made["id"]).state == "dropped"
    lost = error(racer.finish(), 409)
    assert lost["details"] == {"from": "dropped", "to": agent_chat_messages.ACTIONS[action]}
    kept = row(migrated, made["id"])
    assert (kept.state, kept.delivery_by, kept.body) == ("dropped", anna.id, None)
    assert pointers(migrated) == []


def test_a_redaction_that_loses_to_a_release_tombstones_a_delivered_message(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat, "held words")
    racer = Racer(migrated, monkeypatch, lambda: redact(anna, chat, made["id"]))
    with events.transaction(migrated) as conn:
        assert agent_chat_messages.decide(conn, ben.id, chat, made["id"], "deliver").state == (
            "delivered"
        )
    won = racer.finish()
    assert won.status_code == 200, won.text
    # It keeps the state the release gave it, and whoever reads it reads no text.
    assert won.json()["delivery"]["state"] == "delivered" and won.json()["delivery"]["by"] == ben.id
    assert row(migrated, made["id"]).body is None
