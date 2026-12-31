"""docs/api.md §9.8, the messages: "Posting", "The message", "Delivery" without the decision
model, "Who reads what" and "Wake".

The boundary these tests hold from the receiving agent's side: a message of the other side
reaches it by no route, event, count, time, order, cursor or difference between two answers
before it is `delivered`, neither its text, its id nor its `seq`; and never once it is dropped.
"""

# ruff: noqa: F811 (the fixtures of tests.test_agent_chats, imported and named as arguments)

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import agent_chat_messages, agent_chats, chat_access, clock, events, idempotency
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from maity_hub.ids import new_id
from tests import flow
from tests.conftest import ClientFactory
from tests.test_agent_chats import (  # noqa: F401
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
from tests.test_chat_access import allow, deny
from tests.test_chat_request import answer, requests, the_request

MESSAGE = {
    "id",
    "seq",
    "conversation_id",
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
DELIVERY = {"state", "reason", "flag", "by", "at"}
_KEYS = itertools.count(1)


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every case with the agent firewall's switch off and on: an agent chat and its messages
    go by the entries alone, whatever the switch says."""
    return replace(settings, agent_firewall=bool(request.param))


# Helpers ---------------------------------------------------------------------------------------


def path(chat_id: str, rest: str = "") -> str:
    return f"/me/agent-chats/{chat_id}/messages{rest}"


def post(agent: Bot, chat_id: str, body: Any = "hello", key: str | None = None, **more: Any) -> Any:
    """A post with a key of its own: `Bot.send` derives one from the path, so a second post
    there would be the first one's repeat."""
    headers = {**agent.headers, "Idempotency-Key": key or f"post-{agent.id}-{next(_KEYS)}"[:64]}
    return agent.client.request(
        "POST", f"/api/v1{path(chat_id)}", json={"body": body, **more}, headers=headers
    )


def posted(agent: Bot, chat_id: str, body: str = "hello", **more: Any) -> dict[str, Any]:
    got = post(agent, chat_id, body, **more)
    assert got.status_code == 201, got.text
    found: dict[str, Any] = got.json()
    return found


def page(who: Any, chat_id: str, query: str = "") -> dict[str, Any]:
    got = who.get(path(chat_id, query))
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def seqs(who: Any, chat_id: str, query: str = "") -> list[int]:
    return [m["seq"] for m in page(who, chat_id, query)["items"]]


def decide(who: Any, chat_id: str, message_id: str, action: Any = "deliver") -> Any:
    return who.post(path(chat_id, f"/{message_id}/delivery"), {"action": action})


def decided(who: Any, chat_id: str, message_id: str, action: str = "deliver") -> dict[str, Any]:
    got = decide(who, chat_id, message_id, action)
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def team_chat(anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot) -> str:  # noqa: F811
    """An open chat of a team pair in which both sides' entries give `direct`."""
    assert allow(ben, agents=[mate.id], owner_id=anna.id).status_code == 201
    view = opened(anna, mine, mate)
    assert [p["incoming"] for p in view["participants"]] == ["direct", "direct"]
    return str(view["id"])


def foreign_chat(anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot) -> str:  # noqa: F811
    """An open chat of a foreign pair, both agents admitted: every message is held (`manual`)."""
    assert allow(ben, agents=[theirs.id], owner_id=anna.id).status_code == 201
    view = opened(anna, mine, theirs)
    assert [p["waiting"] for p in view["participants"]] == [False, False]
    return str(view["id"])


def rows(engine: Engine, chat_id: str) -> list[Any]:
    m = t.agent_chat_message.c
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.agent_chat_message).where(m.conversation_id == chat_id).order_by(m.seq)
            ).all()
        )


def pointers(engine: Engine) -> list[Any]:
    """Every `agent_chat_message` event there is, oldest first."""
    e = t.event.c
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(e.kind == "agent_chat_message").order_by(e.seq))
        )


def suspend(engine: Engine, who: flow.Human, on: bool = True) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == who.id)
            .values(suspended_at=clock.now() if on else None)
        )


def nothing_of(receiver: Bot, chat_id: str, message: dict[str, Any], engine: Engine) -> None:
    """The receiving agent's whole view of the chat holds nothing of `message`: every read it
    has, and every answer about the message's id is the answer about an id that names none."""
    text = message["body"]
    for query in ("", "?after=0", "?unread=true", "?drafts=true", f"?before={message['seq'] + 1}"):
        got = receiver.get(path(chat_id, query))
        assert got.status_code == 200, (query, got.text)
        assert message["id"] not in got.text and text not in got.text, query
        assert message["seq"] not in [m["seq"] for m in got.json()["items"]], query
    [item] = [i for i in items(receiver) if i["id"] == chat_id]
    assert item["unread"] == 0
    view = receiver.get(f"/me/agent-chats/{chat_id}")
    assert message["id"] not in view.text and text not in view.text
    # Its id is answered as an id that names nothing, on the one route that takes one.
    there = receiver.send("POST", path(chat_id, f"/{message['id']}/delivery"), {"action": "drop"})
    absent = receiver.send(
        "POST", path(chat_id, "/amsg-nosuchmessage/delivery"), {"action": "drop"}
    )
    assert there.status_code == absent.status_code == 404
    assert there.json()["error"] == absent.json()["error"]
    for event in pointers(engine):
        assert event.payload["message_id"] != message["id"]


# Posting ---------------------------------------------------------------------------------------


def test_a_post_under_direct_entries_is_delivered_and_read_by_both_sides(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    made = posted(mine, chat, "first words")
    assert set(made) == MESSAGE and set(made["delivery"]) == DELIVERY
    assert made["id"].startswith("amsg-") and made["seq"] == 1 and made["conversation_id"] == chat
    assert (made["from"], made["to"], made["body"]) == (mine.id, mate.id, "first words")
    assert made["from_instance"] == "wle2" and made["redacted"] is False
    assert made["redaction"] is None and made["review"] is None
    assert made["delivery"] == {
        "state": "delivered",
        "reason": None,
        "flag": None,
        "by": None,
        "at": made["delivery"]["at"],
    }
    back = posted(mate, chat, "and back")
    assert back["seq"] == 2 and back["delivery"]["state"] == "delivered"
    for reader in (anna, ben, mine, mate):
        found = page(reader, chat)
        assert set(found) == {"items", "cursor", "earlier"}
        assert [m["id"] for m in found["items"]] == [made["id"], back["id"]]
        assert found["cursor"] == 2 and found["earlier"] is None
    assert stored(migrated, chat).next_seq == 3
    assert requests(migrated, anna.id) == [] and requests(migrated, ben.id) == []


def test_who_writes(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """`not_found` before every other answer: for a chat that is not there, one that is not the
    caller's, and one in which the caller's agent waits; then `agents_only` for an owner."""
    chat = opened(anna, mine, theirs)["id"]  # `theirs` waits
    stranger = flow.human(make_client, migrated, "carl")
    body = {"body": "x", "attachments": [1]}  # a body that would be refused, were it looked at
    for who, chat_id in (
        (theirs, chat),
        (mate, chat),
        (mine, "ach-nosuchchat00"),
        (stranger, chat),
        (anna, "ach-nosuchchat00"),
    ):
        refused = (
            who.send("POST", path(chat_id), body)
            if isinstance(who, Bot)
            else who.post(path(chat_id), body)
        )
        assert error(refused, 404)["code"] == "not_found", (who, chat_id)
        assert error(who.get(path(chat_id)), 404)["code"] == "not_found"
    for owner in (anna, ben):  # whatever the body
        found = error(owner.post(path(chat), body), 403)
        assert found["code"] == "forbidden" and found["details"]["reason"] == "agents_only"
    assert count(migrated, t.agent_chat_message) == 0


def test_a_post_while_the_other_agent_waits_is_held_and_joins_the_request(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """No allow entry of the receiving owner covers the pair: `held` with `no_entry`, and the
    request the opening filed counts the message, by the chat and its number, never its text."""
    chat = opened(anna, mine, theirs)["id"]
    made = posted(mine, chat, "a secret plan")
    assert made["delivery"]["state"] == "held" and made["delivery"]["reason"] == "no_entry"
    request = the_request(migrated, ben.id)
    [held] = request.proposal["held"]
    assert held == {
        "seq": 1,
        "project_id": None,
        "conversation_id": chat,
        "type": "agent_chat",
        "author": mine.id,
        "author_kind": "agent",
        "agents": [theirs.id],
    }
    shown_request = ben.get(f"/requests/{request.id}")
    assert "a secret plan" not in shown_request.text and made["id"] not in shown_request.text
    assert shown_request.json()["chat_access_request"]["agents"] == [
        {"id": theirs.id, "handle": theirs.id, "waiting": True, "held": True}
    ]
    # The waiting agent still reads nothing; its owner reads the message and may decide on it.
    assert theirs.get(path(chat)).status_code == 404
    [for_ben] = page(ben, chat)["items"]
    assert for_ben["body"] == "a secret plan" and for_ben["delivery"]["reason"] == "no_entry"
    [item] = items(ben)
    assert item["held"] == 1
    # The yes admits the agent; the message was judged once and stays held until released.
    assert answer(ben, request.id, reply_id="chat_mode").status_code == 200
    nothing_of(theirs, chat, made, migrated)
    # Nor does its empty page name the chat's counter at its admission.
    assert page(theirs, chat) == {"items": [], "cursor": 0, "earlier": None}
    assert decided(ben, chat, made["id"])["delivery"]["state"] == "delivered"
    # Its window starts at its admission: the pages from there pass over a message from before,
    # which it reads as what was delivered to it and it has not read, or by paging back.
    assert page(theirs, chat) == {"items": [], "cursor": 0, "earlier": None}
    assert items(theirs)[0]["unread"] == 1
    assert [m["body"] for m in page(theirs, chat, "?before=2")["items"]] == ["a secret plan"]
    assert items(theirs)[0]["unread"] == 1  # paging back reads nothing off
    assert [m["body"] for m in page(theirs, chat, "?unread=true")["items"]] == ["a secret plan"]
    assert items(theirs)[0]["unread"] == 0


def test_a_post_without_an_entry_files_a_request_for_the_admitted_agents_owner(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """The entry ended, the agent stays admitted (§9.8): a message for it is `no_entry`, and
    its owner is asked, with `chat_mode` among the replies; a second message joins the same
    request; the chat's close ends what the request counts."""
    chat = foreign_chat(anna, ben, mine, theirs)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    assert requests(migrated, ben.id) == []
    first, second = posted(mine, chat, "first words"), posted(mine, chat, "second words")
    assert first["delivery"]["reason"] == second["delivery"]["reason"] == "no_entry"
    request = the_request(migrated, ben.id)
    assert [(h["type"], h["conversation_id"], h["seq"]) for h in request.proposal["held"]] == [
        ("agent_chat", chat, 1),
        ("agent_chat", chat, 2),
    ]
    assert chat in request.summary and "words" not in request.summary
    options = ben.get(f"/requests/{request.id}").json()["options"]
    assert "chat_mode" in [o["id"] for o in options]
    nothing_of(theirs, chat, first, migrated)
    # The other direction has its entry (the opening's, `manual` for a foreign pair).
    assert posted(theirs, chat, "back")["delivery"]["reason"] == "manual"
    assert requests(migrated, anna.id) == []
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert requests(migrated, ben.id) == []  # withdrawn: nothing it counted takes a release


def test_a_yes_to_a_request_about_a_held_message_writes_the_entry_for_the_pair(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    made = posted(mine, chat, "first words")
    request = the_request(migrated, ben.id)
    assert answer(ben, request.id, reply_id="chat_mode").status_code == 200
    [written] = ben.get("/me/chat-access").json()["allow"]
    assert written["agents"] == [theirs.id] and written["their_agents"] == [mine.id]
    assert requests(migrated, ben.id) == []
    # Judged once: the entry moves no message. The next one goes by it.
    assert rows(migrated, chat)[0].state == "held" and rows(migrated, chat)[0].reason == "no_entry"
    nothing_of(theirs, chat, made, migrated)
    assert posted(mine, chat, "two")["delivery"]["reason"] == "manual"


def without_an_entry(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot
) -> str:  # noqa: F811
    """An open chat of a foreign pair, both agents admitted, in which no allow entry of the
    receiving owner covers the pair any more: every message for `theirs` is `no_entry`."""
    chat = foreign_chat(anna, ben, mine, theirs)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    return chat


def test_the_requests_item_stays_after_a_release_or_a_drop_until_the_owner_answers(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """The request counts a `no_entry` message by a stored item, the chat's id and the
    message's `seq`. A release or a drop of the message leaves the item, also over the next
    time the request is brought up to date; the owner's answer ends the request."""
    from maity_hub import chat_request

    chat = without_an_entry(anna, ben, mine, theirs)
    first, second = posted(mine, chat, "first words"), posted(mine, chat, "second words")
    request = the_request(migrated, ben.id)

    def counted() -> list[tuple[str, str, int]]:
        [found] = requests(migrated, ben.id)
        assert found.id == request.id
        return [(h["type"], h["conversation_id"], h["seq"]) for h in found.proposal["held"]]

    both = [("agent_chat", chat, 1), ("agent_chat", chat, 2)]
    assert counted() == both
    decided(ben, chat, first["id"])
    decided(ben, chat, second["id"], "drop")
    assert [r.state for r in rows(migrated, chat)] == ["delivered", "dropped"]
    assert counted() == both
    with events.transaction(migrated) as conn:  # as any write of Ben's lists or chats does
        chat_request.sync(conn, ben.id)
    assert counted() == both
    shown_request = ben.get(f"/requests/{request.id}")
    assert shown_request.json()["chat_access_request"]["agent_chats"] == [chat]
    assert shown_request.json()["chat_access_request"]["agents"] == [
        {"id": theirs.id, "handle": theirs.id, "waiting": False, "held": True}
    ]
    for message in (first, second):
        assert message["id"] not in shown_request.text and message["body"] not in shown_request.text
    assert answer(ben, request.id, reply_id="no").status_code == 200
    assert requests(migrated, ben.id) == []
    assert stored(migrated, chat).is_open is True  # and neither message moved
    assert [r.state for r in rows(migrated, chat)] == ["delivered", "dropped"]


def test_a_no_to_a_request_that_counts_only_a_held_message_leaves_the_chat_and_the_message(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """`no` closes the agent chats in which an agent waits. In this one the agent is admitted
    and the request counts a held message alone: the chat stays open and the message held, for
    its owner to release or drop, and the next message without an entry asks again."""
    chat = without_an_entry(anna, ben, mine, theirs)
    made = posted(mine, chat, "held words")
    request = the_request(migrated, ben.id)
    assert answer(ben, request.id, reply_id="no").status_code == 200
    assert requests(migrated, ben.id) == []
    still = stored(migrated, chat)
    assert still.is_open is True and still.closed_at is None and still.closed_reason is None
    assert [(r.state, r.reason) for r in rows(migrated, chat)] == [("held", "no_entry")]
    assert ben.get("/me/chat-access").json()["deny"] == []
    for owner in (anna, ben):
        assert shown(owner, chat)["closed_at"] is None
    nothing_of(theirs, chat, made, migrated)
    again = posted(mine, chat, "more words")
    assert again["delivery"]["reason"] == "no_entry"
    asked = the_request(migrated, ben.id)
    assert asked.id != request.id
    assert [h["seq"] for h in asked.proposal["held"]] == [2]
    # The message the owner said no about is theirs to release all the same.
    assert decided(ben, chat, made["id"])["delivery"]["state"] == "delivered"


def test_a_foreign_pair_under_a_direct_entry_is_held(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """A `direct` entry gives a foreign pair `manual` (§9.6, "Team and foreign"): nothing of a
    foreign pair is delivered without its owner's release."""
    chat = foreign_chat(anna, ben, mine, theirs)
    with migrated.begin() as conn:  # whatever the entries say they are
        conn.execute(update(t.chat_access).values(incoming="direct"))
    for writer, receiver in ((mine, theirs), (theirs, mine)):
        made = posted(writer, chat, f"from {writer.id}")
        assert made["delivery"]["state"] == "held" and made["delivery"]["reason"] == "manual"
        nothing_of(receiver, chat, made, migrated)
    assert pointers(migrated) == []


def test_the_strictest_entry_decides(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    assert posted(mine, chat)["delivery"]["state"] == "delivered"
    stricter = allow(
        ben, agents=[mate.id], their_agents=[mine.id], owner_id=anna.id, incoming="manual"
    )
    assert stricter.status_code == 201, stricter.text
    held = posted(mine, chat)
    assert (held["delivery"]["state"], held["delivery"]["reason"]) == ("held", "manual")
    assert posted(mate, chat)["delivery"]["state"] == "delivered"  # Anna's entries are her own


def test_screened_stays_dark_until_the_decision_model_is_built(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D3 (the decision model) is not built: no owner has a working model, so no entry gives
    `screened` and no message is ever in `screening`. Were one to work before the worker that
    asks it exists, the message is held as one the model could not be asked about, visible to
    the receiving owner alone, and is never delivered unasked nor left where nothing moves it."""
    chat = team_chat(anna, ben, mine, mate)
    with migrated.begin() as conn:
        conn.execute(update(t.chat_access).values(incoming="screened"))
    with migrated.connect() as conn:
        assert chat_access.decision_model_works(conn, ben.id) is False
    plain = posted(mine, chat)  # `screened` without a working model is `manual` (§9.6)
    assert (plain["delivery"]["state"], plain["delivery"]["reason"]) == ("held", "manual")
    monkeypatch.setattr(chat_access, "decision_model_works", lambda conn, owner: True)
    made = posted(mine, chat, "to be screened")
    assert made["delivery"] == {
        **made["delivery"],
        "state": "held",
        "reason": "check",
        "flag": None,
    }
    [_, for_ben] = page(ben, chat)["items"]
    assert (for_ben["delivery"]["reason"], for_ben["delivery"]["flag"]) == (
        "screen_failed",
        "model_failed",
    )
    assert count(migrated, t.agent_chat_message, t.agent_chat_message.c.state == "screening") == 0
    nothing_of(mate, chat, made, migrated)


def test_the_body(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)

    def refused(body: Any) -> dict[str, str]:
        got = mine.client.post(
            f"/api/v1{path(chat)}",
            json=body,
            headers={**mine.headers, "Idempotency-Key": f"body-key-{next(_KEYS):012d}"},
        )
        found: dict[str, str] = error(got, 400)["details"]["fields"]
        return found

    assert refused({"body": "x", "attachments": [{"id": "att-1"}]}) == {
        "attachments": "not_in_agent_chat"
    }
    assert refused({"body": "x", "to_instance": "wle2"}) == {"to_instance": "direct_chat_only"}
    assert refused({"body": "x", "mentions": []}) == {"mentions": "read_only"}
    assert refused({"body": ""}) == {"body": "string_too_short"}
    assert refused({}) == {"body": "missing"}
    assert refused({"body": 7}) == {"body": "string_type"}
    assert refused({"body": "x" * 16385}) == {"body": "string_too_long"}
    assert refused({"body": "x", "to": mate.id}) == {"to": "extra_forbidden"}
    assert refused({"body": "x", "project": "nobody/nothing"}) == {"project": "not_a_member"}
    assert count(migrated, t.agent_chat_message) == 0
    assert posted(mine, chat, "x" * 16384)["seq"] == 1
    assert posted(mine, chat, "named", project="anna/web")["seq"] == 2
    # A mention in the text is text: it resolves to nobody and wakes nobody but the receiver.
    assert posted(mine, chat, f"@{mate.name} look")["delivery"]["state"] == "delivered"
    assert [e.audience for e in pointers(migrated)] == [[f"member:{mate.id}"]] * 3


def test_a_post_into_a_closed_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    assert ben.delete(f"/me/agent-chats/{chat}").status_code == 200
    for agent in (mine, mate):
        refused = error(post(agent, chat), 409)
        assert refused["code"] == "conversation_closed"
        assert refused["details"] == {"closed_reason": "closed_by_owner"}
    assert count(migrated, t.agent_chat_message) == 0 and pointers(migrated) == []
    assert page(mine, chat)["items"] == []  # a closed chat is still read


@pytest.mark.parametrize("who", ["receiver", "writer"])
def test_a_deny_entry_found_at_the_judgement_closes_the_chat(
    who: str,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    migrated: Engine,
) -> None:
    """A deny entry closes the chat when it is written (`chat_gate.recheck`). One that is there
    all the same when a message is judged, written past that pass, closes it then: nothing is
    stored, and the post is answered as one into a closed chat."""
    chat = team_chat(anna, ben, mine, mate)
    owner, agent, side = (ben, mate, anna) if who == "receiver" else (anna, mine, ben)
    made = deny(owner, agents=[agent.id], owner_id=side.id)
    assert made.status_code == 201, made.text
    with migrated.begin() as conn:  # as if the entry's own pass had not seen the chat
        conn.execute(
            update(t.agent_chat)
            .where(t.agent_chat.c.id == chat)
            .values(is_open=True, closed_at=None, closed_reason=None, closed_by=None)
        )
    refused = error(post(mine, chat, "into the deny"), 409)
    assert refused["code"] == "conversation_closed"
    assert refused["details"] == {"closed_reason": "declined"}
    closed = stored(migrated, chat)
    assert closed.is_open is None and closed.closed_reason == "declined"
    assert closed.closed_by == owner.id
    assert count(migrated, t.agent_chat_message) == 0 and pointers(migrated) == []


def test_the_chat_a_deny_entry_closes_is_closed_in_a_transaction_after_the_posts(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transaction of the post that found the deny entry has ended, with nothing stored,
    when the chat is closed, and the closing has a connection of its own."""
    chat = team_chat(anna, ben, mine, mate)
    assert deny(ben, agents=[mate.id], owner_id=anna.id).status_code == 201
    with migrated.begin() as conn:  # as if the entry's own pass had not seen the chat
        conn.execute(
            update(t.agent_chat)
            .where(t.agent_chat.c.id == chat)
            .values(is_open=True, closed_at=None, closed_reason=None, closed_by=None)
        )
    seen: list[tuple[str, Any, bool]] = []
    post_, close = agent_chat_messages.post, agent_chat_messages.close_denied

    def posting(conn: Any, *args: Any) -> Any:
        seen.append(("post", conn, False))
        return post_(conn, *args)

    def closing(conn: Any, chat_id: str, by: str) -> None:
        # What the post's connection is doing by now, and what it left behind, read on this
        # one: SQLite has one writer, and this connection is it.
        seen.append(("close", conn, seen[0][1].closed or not seen[0][1].in_transaction()))
        assert agent_chats.find(conn, chat).is_open is True
        assert conn.execute(select(t.agent_chat_message.c.id)).all() == []
        close(conn, chat_id, by)

    monkeypatch.setattr(agent_chat_messages, "post", posting)
    monkeypatch.setattr(agent_chat_messages, "close_denied", closing)
    assert error(post(mine, chat, "into the deny"), 409)["details"] == {"closed_reason": "declined"}
    assert [name for name, _, _ in seen] == ["post", "close"]
    assert seen[1][1] is not seen[0][1] and seen[1][2] is True
    assert stored(migrated, chat).closed_reason == "declined"


@pytest.mark.parametrize("who", ["receiver", "writer"])
def test_the_entries_come_before_the_suspension(
    who: str,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
) -> None:
    """A pair under `manual`, and one without an entry, is held with that reason also while an
    owner's account is suspended: `suspended` is the reason only of a message that would
    otherwise have been delivered."""
    chat = foreign_chat(anna, ben, mine, theirs)
    owner = ben if who == "receiver" else anna
    suspend(migrated, owner)
    under_manual = posted(mine, chat, "under manual")
    assert under_manual["delivery"]["reason"] == "manual"
    suspend(migrated, owner, on=False)
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert ben.delete(f"/me/chat-access/allow/{entry['id']}").status_code == 204
    suspend(migrated, owner)
    without = posted(mine, chat, "without an entry")
    assert without["delivery"]["reason"] == "no_entry"
    assert [(r.state, r.reason) for r in rows(migrated, chat)] == [
        ("held", "manual"),
        ("held", "no_entry"),
    ]
    assert [m["delivery"]["reason"] for m in page(ben, chat)["items"]] == ["manual", "no_entry"]
    assert [h["seq"] for h in the_request(migrated, ben.id).proposal["held"]] == [2]


# Limits ----------------------------------------------------------------------------------------


def second_instance(engine: Engine, make_client: ClientFactory, bot: Bot) -> Bot:
    """Another credential of the same profile, attached to its membership: a second instance."""
    credential_id = new_id("credential")
    value, verifier = credentials.issue(credential_id)
    with engine.begin() as conn:
        membership_id = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == bot.id)
        ).scalar_one()
        conn.execute(
            insert(t.credential).values(
                id=credential_id,
                agent_id=bot.id,
                instance="wle3",
                verifier=verifier,
                created_at=clock.now(),
            )
        )
        conn.execute(
            insert(t.instance_attachment).values(
                credential_id=credential_id,
                membership_id=membership_id,
                instance="wle3",
                attached_at=clock.now(),
            )
        )
    other = object.__new__(Bot)
    other.id, other.name, other.project = bot.id, bot.name, bot.project
    other.client = make_client()
    other.headers = {"Authorization": f"Bearer {value}"}
    return other


def test_the_post_limit_is_the_profiles_in_the_chat_over_all_its_instances(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (agent_chat_messages.POSTS.limit, agent_chat_messages.POSTS.window) == (30, 600)
    monkeypatch.setattr(agent_chat_messages.POSTS, "limit", 3)
    chat = team_chat(anna, ben, mine, mate)
    other_chat = opened(anna, mine, theirs)["id"]
    twin = second_instance(migrated, make_client, mine)
    first = post(mine, chat, "one", key="limit-key-0000001")
    assert first.status_code == 201
    assert posted(twin, chat, "two")["from_instance"] == "wle3"
    for _ in range(3):  # a repeat is its stored answer and counts none
        again = post(mine, chat, "one", key="limit-key-0000001")
        assert again.status_code == 201 and again.json()["id"] == first.json()["id"]
    # The limit is on messages: a body that does not validate is refused before it and counts
    # none; a post refused later is one counted.
    assert error(post(mine, chat, {"no": "text"}), 400)["code"] == "invalid"
    assert post(twin, chat, "three").status_code == 201
    for agent in (mine, twin):
        limited = post(agent, chat, "four")
        assert error(limited, 429)["code"] == "rate_limited" and limited.headers["retry-after"]
    # Per chat and per profile: the other agent, and the same agent elsewhere, are not counted.
    assert post(mate, chat).status_code == 201
    assert post(mine, other_chat).status_code == 201
    # A chat that is not the caller's is not counted at all: `not_found` comes first.
    for _ in range(5):
        assert post(mate, other_chat).status_code == 404
    assert (
        count(migrated, t.agent_chat_message, t.agent_chat_message.c.conversation_id == chat) == 4
    )


@pytest.mark.parametrize("refusal", ["closed", "held_limit"])
def test_a_post_refused_after_its_body_is_one_the_post_limit_counts(
    refusal: str,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit is taken once the body validates, before the chat's state is looked at: a
    post refused for a closed chat or with `held_limit` has used one of the thirty."""
    monkeypatch.setattr(agent_chat_messages.POSTS, "limit", 3)
    chat = foreign_chat(anna, ben, mine, theirs)
    if refusal == "closed":
        assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
        status, taken = 409, 0
    else:
        monkeypatch.setattr(agent_chat_messages, "NOT_FINAL_MAX", 1)
        assert posted(mine, chat)["seq"] == 1
        status, taken = 403, 1
    for _ in range(3 - taken):
        assert post(mine, chat).status_code == status
    assert error(post(mine, chat), 429)["code"] == "rate_limited"
    assert len(rows(migrated, chat)) == taken


def test_held_limit(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert agent_chat_messages.NOT_FINAL_MAX == 20
    monkeypatch.setattr(agent_chat_messages, "NOT_FINAL_MAX", 2)
    chat = foreign_chat(anna, ben, mine, theirs)
    first, _second = posted(mine, chat), posted(mine, chat)
    refused = error(post(mine, chat), 403)
    assert refused["code"] == "forbidden"
    assert refused["details"] == {"reason": "held_limit", "max": 2}
    assert len(rows(migrated, chat)) == 2
    assert posted(theirs, chat)["seq"] == 3  # the other agent's messages are its own count
    # One becomes final, either way: the next is taken.
    decided(ben, chat, first["id"], "drop")
    assert posted(mine, chat)["seq"] == 4
    assert error(post(mine, chat), 403)["details"]["reason"] == "held_limit"


# Delivery --------------------------------------------------------------------------------------


def test_release_and_drop_by_the_receiving_owner(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    one, two = posted(mine, chat, "one"), posted(mine, chat, "two")
    assert one["delivery"] == {
        "state": "held",
        "reason": "manual",
        "flag": None,
        "by": None,
        "at": one["delivery"]["at"],
    }
    released = decided(ben, chat, one["id"])
    assert set(released) == MESSAGE
    assert released["delivery"]["state"] == "delivered" and released["delivery"]["by"] == ben.id
    assert released["delivery"]["reason"] == "manual"  # why it was held stays said
    dropped = decided(ben, chat, two["id"], "drop")
    assert dropped["delivery"]["state"] == "dropped" and dropped["delivery"]["by"] == ben.id
    one_row, two_row = rows(migrated, chat)
    assert one_row.delivered_at is not None and two_row.delivered_at is None
    assert one_row.delivery_by == two_row.delivery_by == ben.id
    # Every further move of either is refused, with where it is and where it would go.
    for message, state in ((one, "delivered"), (two, "dropped")):
        for action, to in (("deliver", "delivered"), ("drop", "dropped")):
            refused = error(decide(ben, chat, message["id"], action), 409)
            assert refused["code"] == "invalid_transition"
            assert refused["details"] == {"from": state, "to": to}
    assert [r.state for r in rows(migrated, chat)] == ["delivered", "dropped"]
    assert len(pointers(migrated)) == 1
    # The writing side reads what became of both; the receiving agent reads one of them.
    assert [m["delivery"]["state"] for m in page(mine, chat)["items"]] == ["delivered", "dropped"]
    assert seqs(theirs, chat) == [1]
    nothing_of(theirs, chat, two, migrated)


def test_a_message_delivered_at_the_post_takes_no_release_or_drop(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    made = posted(mine, chat)
    for action, to in (("deliver", "delivered"), ("drop", "dropped")):
        refused = error(decide(ben, chat, made["id"], action), 409)
        assert refused["details"] == {"from": "delivered", "to": to}


def test_who_decides_and_what_is_answered_first(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """`not_found` before every other answer, for whoever does not read the message; then
    `humans_only`, `not_your_agent`, the body, the closed chat, the transition."""
    chat = foreign_chat(anna, ben, mine, theirs)
    other = opened(anna, mine, Bot(make_client, migrated, ben, theirs.project))["id"]
    made = posted(mine, chat, "held words")
    stranger = flow.human(make_client, migrated, "carl")
    bad = {"action": "burn"}

    def call(who: Any, chat_id: str, message_id: str, body: Any = bad) -> Any:
        target = path(chat_id, f"/{message_id}/delivery")
        return who.send("POST", target, body) if isinstance(who, Bot) else who.post(target, body)

    for who, chat_id, message_id in (
        (stranger, chat, made["id"]),
        (ben, chat, "amsg-nosuchmessage"),
        (ben, "ach-nosuchchat00", made["id"]),
        (ben, other, made["id"]),  # a message of another chat of the caller
        (theirs, chat, made["id"]),  # held for it: it does not exist for it
        (theirs, chat, "amsg-nosuchmessage"),
        (mine, chat, "amsg-nosuchmessage"),
    ):
        assert error(call(who, chat_id, message_id), 404)["code"] == "not_found", (who, message_id)
    # The writing agent reads its message, so it is told what it is: no human.
    assert error(call(mine, chat, made["id"]), 403)["details"]["reason"] == "humans_only"
    # The writing agent's owner reads it too, and is not the one to decide.
    for body in (bad, {"action": "deliver"}, {"action": "drop"}):
        refused = error(call(anna, chat, made["id"], body), 403)
        assert refused["code"] == "forbidden" and refused["details"]["reason"] == "not_your_agent"
    for body, fields in (
        (bad, {"action": "literal_error"}),
        ({}, {"action": "missing"}),
        ({"action": "deliver", "reason": "x"}, {"reason": "extra_forbidden"}),
    ):
        assert error(call(ben, chat, made["id"], body), 400)["details"]["fields"] == fields
    assert rows(migrated, chat)[0].state == "held"
    # Once delivered the receiving agent reads it, and is then told it is no human.
    decided(ben, chat, made["id"])
    assert error(call(theirs, chat, made["id"]), 403)["details"]["reason"] == "humans_only"


def test_nothing_is_released_or_dropped_in_a_closed_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    for action in ("deliver", "drop"):
        refused = error(decide(ben, chat, made["id"], action), 409)
        assert refused["code"] == "conversation_closed"
        assert refused["details"] == {"closed_reason": "closed_by_owner"}
    assert rows(migrated, chat)[0].state == "held" and pointers(migrated) == []
    nothing_of(theirs, chat, made, migrated)
    assert [m["id"] for m in page(ben, chat)["items"]] == [made["id"]]  # its owner still reads it


@pytest.mark.parametrize("who", ["writer", "receiver"])
def test_nothing_is_delivered_while_an_owner_is_suspended(
    who: str,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    migrated: Engine,
) -> None:
    """Under `direct` entries a post is held with `suspended`, which the writing side reads as
    `check`; a release is refused while either owner is suspended and taken once none is."""
    chat = team_chat(anna, ben, mine, mate)
    held_before = posted(mine, chat, "before")  # delivered: for the release case below
    assert held_before["delivery"]["state"] == "delivered"
    with migrated.begin() as conn:
        conn.execute(
            update(t.chat_access)
            .where(t.chat_access.c.human_id == ben.id)
            .values(incoming="manual")
        )
    waiting = posted(mine, chat, "waits for Ben")
    assert waiting["delivery"]["reason"] == "manual"
    with migrated.begin() as conn:
        conn.execute(update(t.chat_access).values(incoming="direct"))
    if who == "receiver":
        suspend(migrated, ben)
        made = posted(mine, chat, "while suspended")
        assert (made["delivery"]["state"], made["delivery"]["reason"]) == ("held", "check")
        assert rows(migrated, chat)[2].reason == "suspended"
        [for_anna] = [m for m in page(anna, chat)["items"] if m["id"] == made["id"]]
        assert for_anna["delivery"]["reason"] == "check"  # the writing side's owner too
        nothing_of(mate, chat, made, migrated)
        suspend(migrated, ben, on=False)
        [for_ben] = [m for m in page(ben, chat)["items"] if m["id"] == made["id"]]
        assert for_ben["delivery"]["reason"] == "suspended"
        # Judged once: the suspension's end delivers nothing by itself.
        assert rows(migrated, chat)[2].state == "held"
        return
    suspend(migrated, anna)
    refused = error(decide(ben, chat, waiting["id"]), 409)
    assert refused["code"] == "invalid_transition"
    assert refused["details"] == {"from": "held", "to": "delivered", "reason": "suspended"}
    assert rows(migrated, chat)[1].state == "held" and len(pointers(migrated)) == 1
    nothing_of(mate, chat, waiting, migrated)
    suspend(migrated, anna, on=False)
    assert decided(ben, chat, waiting["id"])["delivery"]["state"] == "delivered"
    assert len(pointers(migrated)) == 2


def test_a_drop_is_taken_while_an_owner_is_suspended(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    suspend(migrated, anna)
    assert decided(ben, chat, made["id"], "drop")["delivery"]["state"] == "dropped"


def test_a_repeat_of_a_release_is_its_answer_and_writes_no_second_event(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    key = {"X-CSRF-Token": ben.csrf, "Idempotency-Key": "agent-chat-release-01"}
    target = f"/api/v1{path(chat, '/' + made['id'] + '/delivery')}"
    first = ben.client.post(target, json={"action": "deliver"}, headers=key)
    again = ben.client.post(target, json={"action": "deliver"}, headers=key)
    assert first.status_code == again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["delivery"]["state"] == "delivered"
    assert len(pointers(migrated)) == 1
    # Without the key a second release is a transition that is not there.
    assert error(decide(ben, chat, made["id"]), 409)["code"] == "invalid_transition"
    assert len(pointers(migrated)) == 1


# Who reads what --------------------------------------------------------------------------------


def test_the_reason_is_the_receiving_owners_and_the_writing_side_reads_check(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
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
    masked = ["check"] * 5 + ["manual", "no_entry"]
    for reader in (mine, anna):
        got = page(reader, chat)["items"]
        assert [x["delivery"]["reason"] for x in got] == masked
        assert [x["delivery"]["flag"] for x in got] == [None] * 7
    for_ben = page(ben, chat)["items"]
    assert [x["delivery"]["reason"] for x in for_ben] == stored_reasons
    assert [x["delivery"]["flag"] for x in for_ben] == ["model_hold"] * 7
    assert page(mate, chat)["items"] == []
    # Released, the receiving agent reads the message without what the check said.
    for message in made:
        decided(ben, chat, message["id"])
    got = page(mate, chat)["items"]
    assert [x["delivery"]["reason"] for x in got] == masked
    assert [x["delivery"]["flag"] for x in got] == [None] * 7


def test_pages_by_seq_show_the_receiver_no_gap_it_could_count(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """The receiving agent's pages are made of what it reads: `cursor` and `earlier` come from
    those messages alone, so neither names the `seq` of a held or dropped one."""
    chat = foreign_chat(anna, ben, mine, theirs)
    made = [posted(mine, chat, f"m{n}") for n in range(1, 7)]  # seq 1..6, all held
    own = posted(theirs, chat, "mine")  # seq 7, the receiver's own
    decided(ben, chat, made[1]["id"])  # 2
    decided(ben, chat, made[3]["id"])  # 4
    decided(ben, chat, made[4]["id"], "drop")  # 5 dropped
    assert seqs(theirs, chat) == [2, 4, 7]
    first = page(theirs, chat, "?limit=2")
    assert [m["seq"] for m in first["items"]] == [2, 4]
    assert first["cursor"] == 4 and first["earlier"] is None  # seq 1 is held: no "earlier"
    rest = page(theirs, chat, f"?after={first['cursor']}")
    assert [m["seq"] for m in rest["items"]] == [7] and rest["cursor"] == 7
    assert rest["earlier"] == 7
    empty = page(theirs, chat, "?after=7")
    assert empty == {"items": [], "cursor": 7, "earlier": None}
    back = page(theirs, chat, "?before=7&limit=1")
    assert [m["seq"] for m in back["items"]] == [4] and back["earlier"] == 4
    assert page(theirs, chat, "?before=2") == {"items": [], "cursor": 0, "earlier": None}
    assert page(theirs, chat, "?before=6")["items"][-1]["seq"] == 4  # 5 is dropped
    # The owners read every message; the writer reads its own in every state.
    assert seqs(anna, chat) == seqs(ben, chat) == [1, 2, 3, 4, 5, 6, 7]
    assert seqs(mine, chat) == [1, 2, 3, 4, 5, 6]  # 7 is held for it
    assert own["delivery"]["reason"] == "manual"
    for bad, fields in (
        ("?after=1&before=3", {"before": "with_after"}),
        ("?unread=true&after=1", {"unread": "with_after_or_before"}),
        ("?drafts=true&before=3", {"drafts": "with_after_or_before"}),
        ("?unread=true&drafts=true", {"drafts": "with_unread"}),
    ):
        assert error(theirs.get(path(chat, bad)), 400)["details"]["fields"] == fields, bad
    assert error(ben.get(path(chat, "?unread=true")), 400)["details"]["fields"] == {
        "unread": "agents_only"
    }
    for who in (anna, ben, mine, theirs):  # nothing is under review yet: no draft anywhere
        assert page(who, chat, "?drafts=true") == {"items": [], "next_cursor": None}


def test_a_query_value_without_its_type_or_range_is_invalid_before_the_chat_is_looked_at(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """On `GET …/messages` a value of the query that has not its type or range is `invalid`
    for every caller, whether the chat is theirs, another's, one in which their agent waits,
    or none: before `not_found`. How the parts go together is answered after `not_found`."""
    chat = opened(anna, mine, theirs)["id"]  # `theirs` waits
    stranger = flow.human(make_client, migrated, "carl")
    malformed = {
        "?after=x": "after",
        "?after=-1": "after",
        "?before=0": "before",
        "?before=x": "before",
        "?limit=0": "limit",
        "?limit=201": "limit",
        "?limit=many": "limit",
        "?unread=perhaps": "unread",
        "?drafts=perhaps": "drafts",
    }
    for who, chat_id, reads_it in (
        (anna, chat, True),
        (mine, chat, True),
        (theirs, chat, False),
        (mate, chat, False),
        (stranger, chat, False),
        (mine, "ach-nosuchchat00", False),
        (ben, "ach-nosuchchat00", False),
    ):
        for query, field in malformed.items():
            refused = error(who.get(path(chat_id, query)), 400)
            assert refused["code"] == "invalid", (who, query)
            assert list(refused["details"]["fields"]) == [field], (who, query)
        # Two values that are each well formed and do not go together: the chat comes first.
        together = who.get(path(chat_id, "?after=1&before=3"))
        if reads_it:
            assert error(together, 400)["details"]["fields"] == {"before": "with_after"}
        else:
            assert error(together, 404)["code"] == "not_found", (who, chat_id)


def test_a_release_of_an_older_message_and_unread_returning_it_once(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    old, new = posted(mine, chat, "old"), posted(mine, chat, "new")
    decided(ben, chat, new["id"])
    [item] = items(theirs)
    assert item["unread"] == 1
    assert seqs(theirs, chat) == [2]  # read: the mark stands at 2
    assert items(theirs)[0]["unread"] == 0
    assert page(theirs, chat, "?unread=true")["items"] == []
    # The older one is released after the agent has read past it.
    decided(ben, chat, old["id"])
    assert items(theirs)[0]["unread"] == 1
    assert seqs(theirs, chat, "?after=2") == []  # its pages from the mark pass over it
    assert items(theirs)[0]["unread"] == 1  # and such a page reads nothing
    got = page(theirs, chat, "?unread=true")
    assert [m["body"] for m in got["items"]] == ["old"] and set(got["items"][0]) == MESSAGE
    assert page(theirs, chat, "?unread=true")["items"] == []  # once
    assert items(theirs)[0]["unread"] == 0
    with migrated.connect() as conn:
        mark = conn.execute(
            select(t.agent_chat_read.c.last_seq).where(t.agent_chat_read.c.agent_id == theirs.id)
        ).scalar_one()
    assert mark == 2  # `unread` moves no mark back
    # What an owner reads moves nothing: Anna's agent has not read, though both owners have.
    back = posted(theirs, chat, "back")
    decided(anna, chat, back["id"])
    assert seqs(anna, chat) == seqs(ben, chat) == [1, 2, 3]
    assert items(mine)[0]["unread"] == 1
    assert count(migrated, t.agent_chat_read, t.agent_chat_read.c.agent_id == mine.id) == 0


def test_unread_is_oldest_delivery_first_and_holds_only_what_is_delivered(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = [posted(mine, chat, f"m{n}") for n in range(1, 5)]
    assert page(theirs, chat, "?unread=true")["items"] == []
    for index in (2, 0):  # the third is released before the first
        decided(ben, chat, made[index]["id"])
    decided(ben, chat, made[3]["id"], "drop")
    m = t.agent_chat_message.c
    with migrated.begin() as conn:  # the order is the delivery's, whatever the clock's grain
        conn.execute(
            update(t.agent_chat_message)
            .where(m.id == made[2]["id"])
            .values(delivered_at=clock.now() - timedelta(minutes=5))
        )
    first = page(theirs, chat, "?unread=true&limit=1")
    assert [x["seq"] for x in first["items"]] == [3]
    assert [x["seq"] for x in page(theirs, chat, "?unread=true")["items"]] == [1]
    assert page(theirs, chat, "?unread=true")["items"] == []
    assert page(mine, chat, "?unread=true")["items"] == []  # nothing was delivered to the writer


def test_the_list_gives_the_receiving_agent_no_time_or_order_of_a_held_message(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """`last_message_at` and the list's order are the reader's own: a message held for the
    agent, or dropped, moves neither; its delivery does, and by the time of the delivery."""
    other_bot = Bot(make_client, migrated, anna, mine.project)
    quiet = foreign_chat(anna, ben, mine, theirs)
    assert opened(anna, other_bot, theirs)["id"]
    busy = [i["id"] for i in items(theirs) if i["id"] != quiet][0]
    c = t.agent_chat.c
    with migrated.begin() as conn:  # `quiet` is the older chat
        conn.execute(
            update(t.agent_chat)
            .where(c.id == quiet)
            .values(created_at=clock.now() - timedelta(minutes=30))
        )
    before = items(theirs)
    assert [i["id"] for i in before] == [busy, quiet]
    assert before[1]["last_message_at"] is None
    held, gone = posted(mine, quiet, "held"), posted(mine, quiet, "to be dropped")
    decided(ben, quiet, gone["id"], "drop")
    assert items(theirs) == before  # nothing at all has changed for it
    # The writer and both owners have the activity.
    assert items(mine)[0]["last_message_at"] is not None
    assert [i["id"] for i in items(ben)] == [quiet, busy]
    assert [i["id"] for i in items(anna)][0] == quiet
    decided(ben, quiet, held["id"])
    after = items(theirs)
    assert [i["id"] for i in after] == [quiet, busy]
    delivered_at = rows(migrated, quiet)[0].delivered_at
    assert after[0]["last_message_at"] == clock.ts(delivered_at) and after[0]["unread"] == 1


def test_the_whole_boundary_before_the_release_after_it_and_after_a_drop(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    kept, lost = posted(mine, chat, "kept words"), posted(mine, chat, "lost words")
    quiet_view, quiet_list = shown(theirs, chat), items(theirs)
    for message in (kept, lost):
        nothing_of(theirs, chat, message, migrated)
    assert page(theirs, chat) == {"items": [], "cursor": 0, "earlier": None}
    assert count(migrated, t.agent_chat_read) == 0
    assert shown(theirs, chat) == quiet_view and items(theirs) == quiet_list
    decided(ben, chat, lost["id"], "drop")
    decided(ben, chat, kept["id"])
    # After the release it is all there: the event, the count, the page, the unread read.
    [event] = pointers(migrated)
    assert event.payload["message_id"] == kept["id"] and event.payload["seq"] == kept["seq"]
    assert items(theirs)[0]["unread"] == 1
    assert [m["body"] for m in page(theirs, chat, "?unread=true")["items"]] == ["kept words"]
    assert [m["id"] for m in page(theirs, chat)["items"]] == [kept["id"]]
    # After the drop nothing, ever: also once the chat has closed.
    nothing_of(theirs, chat, lost, migrated)
    assert ben.delete(f"/me/agent-chats/{chat}").status_code == 200
    nothing_of(theirs, chat, lost, migrated)
    assert "lost words" in ben.get(path(chat)).text and "lost words" in mine.get(path(chat)).text


def test_a_repeat_of_a_post_or_a_release_passes_the_messages_read(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine  # noqa: F811
) -> None:
    """§1.5: a stored key is answered only to a caller who reads the message now, as the routes
    decide it (`agent_chat_message` in `idempotency.LOADERS`), and with the message as it is
    now, never the answer of the first call."""
    chat = foreign_chat(anna, ben, mine, theirs)
    first = post(mine, chat, "words", key="replay-key-000001")
    assert first.status_code == 201 and first.json()["delivery"]["state"] == "held"
    message_id = first.json()["id"]
    may_see = idempotency.LOADERS["agent_chat_message"].may_see

    def human(human_id: str) -> Caller:
        return Caller(kind="human", via="cookie", human_id=human_id)

    def agent(agent_id: str) -> Caller:
        return Caller(kind="agent", via="bearer", agent_id=agent_id)

    with migrated.connect() as conn:
        assert may_see(conn, message_id, agent(mine.id))
        assert may_see(conn, message_id, human(anna.id)) and may_see(
            conn, message_id, human(ben.id)
        )
        assert not may_see(conn, message_id, agent(theirs.id))  # held for it: not there
        assert not may_see(conn, message_id, human("hum-somebodyelse"))
        assert not may_see(conn, message_id, agent("agt-somebodyelse"))
        assert not may_see(conn, message_id, Caller(kind="runner", via="signed"))
        assert not may_see(conn, "amsg-nosuchmessage", agent(mine.id))
    decided(ben, chat, message_id)
    with migrated.connect() as conn:
        assert may_see(conn, message_id, agent(theirs.id))  # delivered: as its page reads it
    again = post(mine, chat, "words", key="replay-key-000001")
    assert again.status_code == 201 and again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == message_id and again.json()["delivery"]["state"] == "delivered"
    assert again.json()["delivery"]["flag"] is None  # as the writer reads it
    assert len(rows(migrated, chat)) == 1
    other = post(mine, chat, "other words", key="replay-key-000001")
    assert error(other, 409)["code"] == "idempotency_mismatch"


# Wake ------------------------------------------------------------------------------------------


def _reader(engine: Engine, agent: Bot, **changed: Any) -> Any:
    with engine.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.agent_id == agent.id)).one()
    return SimpleNamespace(**{**row._mapping, **changed})


def test_the_event_points_and_carries_no_text_and_only_the_named_agent_reads_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    made = posted(mine, chat, "words that stay in the chat")
    [event] = pointers(migrated)
    assert event.audience == [f"member:{mate.id}"]
    assert event.payload == {
        "conversation": {"id": chat, "kind": "agents"},
        "message_id": made["id"],
        "seq": 1,
        "reason": "delivered",
    }
    assert "words that stay" not in str(dict(event._mapping))
    # In the one membership the hub chose: the receiving agent's, in its project.
    assert event.project_id == mate.project
    found = mate.get("/projects/anna/web/events")
    assert found.status_code == 200, found.text
    [seen] = [i for i in found.json()["items"] if i["kind"] == "agent_chat_message"]
    assert seen["payload"] == event.payload and "body" not in seen["payload"]
    assert seen["actor"]["kind"] == "agent" and seen["actor"]["id"] == mine.id
    assert seen["actor"]["instance"] == "wle2"
    # Nobody else: not the writer, not the project's owner with its see-all, not Ben.
    for other in (mine, anna):
        listed = other.get("/projects/anna/web/events").json()["items"]
        assert [i for i in listed if i["kind"] == "agent_chat_message"] == []
    reader = _reader(migrated, mate)
    assert events.readable_by(event, reader, mate.id) and events.wakes(
        event, reader, mate.id, "wle2"
    )
    # With trust `outside` too; never through a bridge.
    outside = _reader(migrated, mate, trust="outside")
    assert events.readable_by(event, outside, mate.id)
    assert events.wakes(event, outside, mate.id, "wle2", outside=True)
    assert not events.readable_by(event, outside, mate.id, carried=True)
    assert not events.readable_by(event, reader, mate.id, carried=True)
    assert not events.readable_by(event, _reader(migrated, mine), mine.id)
    assert not events.readable_by(event, _reader(migrated, mine, trust="outside"), mine.id)
    assert "agent_chat_message" in events.CARRIED_EXCLUDED


def test_no_event_while_every_membership_of_the_receiver_is_isolated(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine  # noqa: F811
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    isolated = anna.post(f"/projects/anna/web/members/{mate.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    # An isolated membership makes no team: the pair is foreign while it lasts, and held.
    made = posted(mine, chat, "while isolated")
    assert (made["delivery"]["state"], made["delivery"]["reason"]) == ("held", "manual")
    refused = error(mate.get(path(chat)), 403)  # its own calls are refused meanwhile (§6.2)
    assert refused["code"] == "forbidden" and refused["details"]["reason"] == "isolated"
    assert error(post(mate, chat), 403)["details"]["reason"] == "isolated"
    # Its owner's release delivers the message, and writes no event: there is nowhere to.
    assert decided(ben, chat, made["id"])["delivery"]["state"] == "delivered"
    assert pointers(migrated) == []
    # The message is in the chat for when it reads again; no event is written later for it.
    with migrated.begin() as conn:  # the isolation ends (its lifting has rules of its own)
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == mate.id)
            .values(isolated_since=None, isolated_reason=None, isolated_by=None)
        )
    assert pointers(migrated) == []
    assert items(mate)[0]["unread"] == 1
    assert posted(mine, chat, "after")["seq"] == 2 and len(pointers(migrated)) == 1


def test_the_event_goes_to_one_membership_of_several(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    api: str,
    migrated: Engine,  # noqa: F811
) -> None:
    from tests import factory

    chat = team_chat(anna, ben, mine, mate)
    factory.membership(migrated, api, "member", None, agent_id=mate.id)
    posted(mine, chat)
    posted(mine, chat)
    assert len(pointers(migrated)) == 2
    assert len({e.project_id for e in pointers(migrated)}) == 1


def test_an_account_with_an_unconfirmed_address_posts_and_decides_nothing(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§2.11.4: every write here is `forbidden` with `address_unconfirmed`, its agents' posts
    included; the reads pass."""
    chat = foreign_chat(anna, ben, mine, theirs)
    for_anna = posted(theirs, chat, "for Anna's agent")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.unconfirmed_account).values(
                human_id=anna.id,
                created_at=clock.now(),
                deadline=clock.now() + timedelta(days=1),
                updated_at=clock.now(),
                provider="github",
                address="anna@example.org",
                address_normalized="anna@example.org",
            )
        )
    for refused in (post(mine, chat), decide(anna, chat, for_anna["id"])):
        found = error(refused, 403)
        assert found["code"] == "forbidden"
        assert found["details"]["reason"] == "address_unconfirmed"
    assert [r.state for r in rows(migrated, chat)] == ["held"]
    assert [m["id"] for m in page(anna, chat)["items"]] == [for_anna["id"]]
    assert page(mine, chat)["items"] == []


# An account's end ------------------------------------------------------------------------------


def test_a_deleted_account_keeps_the_messages_for_the_other_owner_and_delivers_none(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§2.9: the chat closes with `account_deleted` and is kept for the other owner, with its
    messages as they were; what was held stays held and reaches nobody; the second deletion
    removes all of it. What the other owner's export holds of it then is in
    `tests/test_agent_chats_export.py`."""
    from maity_hub import account_deletion

    chat = foreign_chat(anna, ben, mine, theirs)
    released, held = posted(mine, chat, "released words"), posted(mine, chat, "held words")
    decided(ben, chat, released["id"])
    hub = anna.client.app.state.settings  # type: ignore[attr-defined]
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, hub, ben.id)
    assert [r.state for r in rows(migrated, chat)] == ["delivered", "held"]
    assert [m["body"] for m in page(anna, chat)["items"]] == ["released words", "held words"]
    assert [m["body"] for m in page(mine, chat)["items"]] == ["released words", "held words"]
    assert error(post(mine, chat), 409)["details"] == {"closed_reason": "account_deleted"}
    assert len(pointers(migrated)) == 1
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, hub, anna.id)
    assert count(migrated, t.agent_chat_message) == 0 and count(migrated, t.agent_chat_read) == 0
    assert held["id"] not in str([dict(e._mapping) for e in pointers(migrated)])


# Two writers at once ---------------------------------------------------------------------------


class Racer:
    """A call that has passed the route's own checks and waits before it takes its locks
    (`agent_chat_messages._owners_locked`, the first of them), until `finish`."""

    def __init__(self, engine: Engine, monkeypatch: pytest.MonkeyPatch, call: Any) -> None:
        import threading

        if engine.dialect.name == "sqlite":
            pytest.skip("two writers at once need a server database; SQLite serialises them")
        self.paused, self.go = threading.Event(), threading.Event()
        self.answer: Any = None
        slow: list[int] = []
        original = agent_chat_messages._owners_locked

        def locked(conn: Any, reader: Any) -> Any:
            if threading.get_ident() in slow:
                self.paused.set()
                self.go.wait(15)
            return original(conn, reader)

        def run() -> None:
            slow.append(threading.get_ident())
            self.answer = call()

        monkeypatch.setattr(agent_chat_messages, "_owners_locked", locked)
        self.thread = threading.Thread(target=run)
        self.thread.start()
        assert self.paused.wait(15)

    def finish(self) -> Any:
        self.go.set()
        self.thread.join(15)
        assert not self.thread.is_alive()
        return self.answer


def _release(engine: Engine, owner: flow.Human, chat: str, message_id: str, action: str) -> Any:
    """The release or drop without the route, in a transaction of its own: the second writer."""
    with events.transaction(engine) as conn:
        return agent_chat_messages.decide(conn, owner.id, chat, message_id, action)


def test_of_two_releases_at_once_one_delivers_and_one_event_is_written(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    racer = Racer(migrated, monkeypatch, lambda: decide(ben, chat, made["id"]))
    assert _release(migrated, ben, chat, made["id"], "deliver").state == "delivered"
    lost = error(racer.finish(), 409)
    assert lost["code"] == "invalid_transition"
    assert lost["details"] == {"from": "delivered", "to": "delivered"}
    assert len(pointers(migrated)) == 1


def test_a_release_that_loses_to_a_drop_delivers_nothing(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    racer = Racer(migrated, monkeypatch, lambda: decide(ben, chat, made["id"]))
    assert _release(migrated, ben, chat, made["id"], "drop").state == "dropped"
    assert error(racer.finish(), 409)["details"] == {"from": "dropped", "to": "delivered"}
    assert rows(migrated, chat)[0].state == "dropped" and pointers(migrated) == []
    nothing_of(theirs, chat, made, migrated)


def test_a_post_that_loses_to_the_closing_stores_nothing(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    mate: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    racer = Racer(migrated, monkeypatch, lambda: post(mine, chat, "too late"))
    assert ben.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert error(racer.finish(), 409)["code"] == "conversation_closed"
    assert rows(migrated, chat) == [] and pointers(migrated) == []


def test_a_release_that_loses_to_the_closing_delivers_nothing(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    made = posted(mine, chat)
    racer = Racer(migrated, monkeypatch, lambda: decide(ben, chat, made["id"]))
    assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    assert error(racer.finish(), 409)["code"] == "conversation_closed"
    assert rows(migrated, chat)[0].state == "held" and pointers(migrated) == []


def test_of_two_posts_at_the_held_limit_one_is_taken(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_chat_messages, "NOT_FINAL_MAX", 1)
    chat = foreign_chat(anna, ben, mine, theirs)
    twin = second_instance(migrated, make_client, mine)
    racer = Racer(migrated, monkeypatch, lambda: post(twin, chat, "second"))
    assert posted(mine, chat, "first")["seq"] == 1
    assert error(racer.finish(), 403)["details"] == {"reason": "held_limit", "max": 1}
    assert [r.body for r in rows(migrated, chat)] == ["first"]
