"""docs/api.md §9.6 "The request", the answers with the modes: the reply `chat_mode` and its
entries, `chat_access.incoming` in an allow reply, what a request about foreign pairs' agent
chats alone takes, the fields of `chat_access_request` that say so, and `chat_mode` and
`incoming` in the history's answer item. Each on a request about agent chats alone, about a
project's chats alone and about both; every refusal leaves everything as it was."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import chat_access, chat_access_history, chat_gate, chat_request, events
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory
from tests.test_agent_chats import Bot, gate, opened, shown, written
from tests.test_chat_access_history import items as history
from tests.test_chat_access_incoming import judged
from tests.test_chat_request import answer, left, requests, the_request

ALLOWS = ("allow_hour", "allow_day", "allow_week", "allow_always")
SIX = [*ALLOWS, "no", "block"]  # the replies of a request about no agent chat
# The four refusals of the mode answer under one key (§9.6): `needs_decision_model` and
# `format` beside `use_chat_mode` and `allow_only`. The lists and the opening of an agent chat
# say `incoming`.
NEEDS_MODEL = {"chat_access.incoming": "needs_decision_model"}
FORMAT = {"chat_access.incoming": "format"}
ROOMS = "/projects/anna/web/conversations"


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """With the agent firewall's switch off and on: an agent chat's request is filed and
    answered in both (§9.6, "The switch"). What a project's chat or a held message needs runs
    with it on only (`switched_on`)."""
    return replace(settings, agent_firewall=bool(request.param))


def switched_on(settings: Settings) -> None:
    if not settings.agent_firewall:
        pytest.skip("with the switch off no agent waits in a project's chat and nothing is held")


@pytest.fixture
def anna(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "anna")


@pytest.fixture
def ben(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "ben")


@pytest.fixture
def web(anna: flow.Human) -> str:
    return str(flow.project(anna, "web")["id"])


@pytest.fixture
def api(ben: flow.Human, migrated: Engine) -> str:
    from tests import factory

    return factory.project(migrated, "api", owner_id=ben.id)


@pytest.fixture
def mine(make_client: ClientFactory, migrated: Engine, anna: flow.Human, web: str) -> Bot:
    return Bot(make_client, migrated, anna, web)


@pytest.fixture
def theirs(make_client: ClientFactory, migrated: Engine, ben: flow.Human, api: str) -> Bot:
    """Ben's agent, in another project than Anna's: with `mine` a foreign pair."""
    return Bot(make_client, migrated, ben, api)


@pytest.fixture
def mate(make_client: ClientFactory, migrated: Engine, ben: flow.Human, web: str) -> Bot:
    """Ben's agent in Anna's project: with `mine` a team pair."""
    return Bot(make_client, migrated, ben, web)


def asked(engine: Engine, who: flow.Human) -> tuple[Any, dict[str, Any], list[str]]:
    """The human's one open request: its row, its `chat_access_request` and its reply ids."""
    row = the_request(engine, who.id)
    got = who.get(f"/requests/{row.id}")
    assert got.status_code == 200, got.text
    body = got.json()
    return row, body["chat_access_request"], [r["id"] for r in body["replies"]]


def refused(response: Any) -> Any:
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid", error
    return error["details"]["fields"]


def state(engine: Engine, who: flow.Human) -> Any:
    """Everything an answer could write: the human's lists, every history item, every request,
    every agent chat with who is admitted, and every stay of a project's chat."""
    c, p, s, r, h = (
        t.agent_chat.c,
        t.agent_chat_participant.c,
        t.conversation_participant.c,
        t.request.c,
        t.chat_access_history.c,
    )
    with engine.connect() as conn:
        found = [
            conn.execute(select(c.id, c.is_open, c.closed_reason).order_by(c.id)).all(),
            conn.execute(
                select(p.conversation_id, p.agent_id, p.admitted_at).order_by(
                    p.conversation_id, p.agent_id
                )
            ).all(),
            conn.execute(select(s.id, s.here, s.waiting, s.waiting_for).order_by(s.id)).all(),
            conn.execute(
                select(r.id, r.status, r.summary, r.options, r.proposal, r.answer).order_by(r.id)
            ).all(),
            conn.execute(select(h.id, h.human_id, h.data).order_by(h.n)).all(),
        ]
    return who.get("/me/chat-access").json(), [[tuple(row) for row in rows] for rows in found]


def allows(who: flow.Human) -> dict[str, dict[str, Any]]:
    """The human's allow entries by the one agent each names."""
    listed = who.get("/me/chat-access").json()["allow"]
    assert all(len(e["agents"]) == 1 for e in listed)
    found = {e["agents"][0]: e for e in listed}
    assert len(found) == len(listed)  # one entry per agent
    return found


def group(who: flow.Human, *agents: Bot, title: str = "Release") -> dict[str, Any]:
    """A group chat in Anna's project `web`, with Anna in it."""
    made = who.post(ROOMS, {"title": title, "participants": [a.id for a in agents]})
    assert made.status_code == 201, made.text
    room: dict[str, Any] = made.json()
    return room


def waits(who: flow.Human, room_id: str, agent: Bot) -> Any:
    """`waiting_for` of the agent in the group chat, or "gone" when it is in it no more."""
    people = who.get(f"{ROOMS}/{room_id}").json()["participants"]
    found = [p for p in people if p["member_id"] == agent.id]
    return found[0].get("waiting_for") if found else "gone"


def hold_for(writer: Bot, agent: Bot) -> None:
    """A member's notice in `web` to an agent of another side: held for it."""
    sent = writer.send(
        "POST",
        "/projects/anna/web/events",
        {"kind": "message", "type": "notice", "to": agent.id, "body": f"for {agent.id}"},
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["payload"]["held"] == [agent.id]


# The predicate that keeps one branch dark ------------------------------------------------------


def test_nobody_has_a_working_decision_model_until_a_stored_one_can_work(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """`chat_access.decision_model_works` is the one question §9.6 asks of a decision model,
    and its answer is no for everyone: nothing puts a message to a decision model yet (§11.9),
    whether one can be stored or not. So a request says `decision_model: false`, and what an
    answer does with a working one (`test_with_a_working_decision_model_…`) cannot occur. The
    slice that puts a message to a stored model replaces the predicate's body (D3 of
    tsk-h4h8eymcwy11), and this test with it."""
    opened(anna, mine, theirs)
    with migrated.connect() as conn:
        assert chat_access.decision_model_works(conn, anna.id) is False
        assert chat_access.decision_model_works(conn, ben.id) is False
    assert asked(migrated, ben)[1]["decision_model"] is False


# A request about agent chats alone, its agents in foreign pairs ----------------------------


def test_a_request_about_a_foreign_pairs_agent_chat_alone_says_so_and_offers_chat_mode(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    _, car, replies = asked(migrated, ben)
    assert replies == [*SIX, "chat_mode"]
    assert car == {
        "side": {"id": anna.id, "handle": "anna"},
        "agents": [{"id": theirs.id, "handle": theirs.id, "waiting": True, "held": False}],
        "their_human_in_chat": False,
        "foreign": True,
        "decision_model": False,
        "agent_chats": [view["id"]],
        "project_chats": False,
    }


def test_without_a_decision_model_such_a_request_takes_no_allow_reply(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§9.6: "without a working decision model of the answering owner, only `chat_mode`, `no`
    and `block` are taken". Each of the four, with a time or without one, whatever reach, ticks
    or mode the answer names; and nothing is written."""
    view = opened(anna, mine, theirs)
    row, _, _ = asked(migrated, ben)
    before = state(migrated, ben)
    beside: list[dict[str, Any] | None] = [
        None,
        {"their_agents": "all", "their_human": True},
        {"agents": []},
        {"incoming": "direct"},
        {"incoming": "screened"},
    ]
    for reply in ALLOWS:
        for sent in beside:
            body = {} if sent is None else {"chat_access": sent}
            got = answer(ben, row.id, reply_id=reply, **body)
            assert refused(got) == NEEDS_MODEL, (reply, sent)
    assert state(migrated, ben) == before
    assert shown(ben, view["id"])["participants"][1]["waiting"] is True


def test_chat_mode_admits_the_agent_in_its_agent_chat_and_nowhere_else(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    api: str,
    web: str,
    migrated: Engine,
) -> None:
    """The row of `chat_mode`: an allow entry without an end and `manual`, for the ticked
    agent and the other agent of its agent chat. It admits there, and in no project."""
    view = opened(anna, mine, theirs)
    row, _, _ = asked(migrated, ben)
    got = answer(ben, row.id, reply_id="chat_mode", chat_access={"allowed": "the fix only"})
    assert got.status_code == 200, got.text
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["agents"], entry["owner_id"]) == ([theirs.id], anna.id)
    assert (entry["their_agents"], entry["their_human"]) == ([mine.id], False)
    assert (entry["duration"], entry["until"], entry["incoming"]) == (None, None, "manual")
    assert (entry["allowed"], entry["denied"]) == ("the fix only", None)
    after = shown(theirs, view["id"])
    assert after["access"] == "participant" and after["closed_at"] is None
    assert [p["waiting"] for p in after["participants"]] == [False, False]
    assert after["participants"][1]["incoming"] == "manual"
    assert gate(migrated, ben, theirs, mine, None) == []
    for project in (api, web):  # not in a group chat, not for a work message
        assert gate(migrated, ben, theirs, mine, project) == [anna.id]
    assert requests(migrated, ben.id) == []  # answered, and nothing waits
    said, made = history(ben)[:2]
    assert (said["kind"], said["reply_id"], said["incoming"]) == ("answer", "chat_mode", "manual")
    assert (said["agents"], said["entries"]) == ([theirs.id], [entry["id"]])
    assert (said["their_human"], said["their_agents"]) == (False, None)
    assert (said["allowed"], said["denied"], said["withdrawn"]) == ("the fix only", None, False)
    assert (made["cause"], made["request_id"]) == ("request", row.id)
    assert made["entry"]["id"] == entry["id"] and made["entry"]["incoming"] == "manual"
    # Once closed the request is about nothing.
    closed = ben.get(f"/requests/{row.id}").json()["chat_access_request"]
    assert closed == {
        "side": {"id": anna.id, "handle": "anna"},
        "agents": [],
        "their_human_in_chat": False,
        "foreign": False,
        "decision_model": False,
        "agent_chats": [],
        "project_chats": False,
    }


@pytest.mark.parametrize("reply", ["no", "block"])
def test_no_and_block_are_taken_and_record_no_mode(
    reply: str, anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    row, _, _ = asked(migrated, ben)
    assert answer(ben, row.id, reply_id=reply).status_code == 200
    assert shown(anna, view["id"])["closed_reason"] == "declined"
    said = history(ben)[0]
    assert (said["reply_id"], said["incoming"], said["agents"]) == (reply, None, [theirs.id])
    assert ben.get("/me/chat-access").json()["allow"] == []


@pytest.mark.parametrize("sent", [None, "screened"])
def test_with_a_working_decision_model_an_allow_reply_is_screened_and_direct_is_refused(
    sent: str | None,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§9.6: with a working decision model the four allow replies "write `incoming:
    "screened"`, also when the answer sends no `incoming`, and `direct` is `invalid`". No owner
    has one before a stored model can work (the test above), so the predicate is given a yes
    here: the branch is built and cannot occur yet."""
    monkeypatch.setattr(chat_access, "decision_model_works", lambda conn, owner: owner == ben.id)
    view = opened(anna, mine, theirs)
    row, car, _ = asked(migrated, ben)
    assert (car["foreign"], car["decision_model"], car["project_chats"]) == (True, True, False)
    before = state(migrated, ben)
    direct = answer(ben, row.id, reply_id="allow_day", chat_access={"incoming": "direct"})
    assert refused(direct) == NEEDS_MODEL
    assert state(migrated, ben) == before
    body = {} if sent is None else {"chat_access": {"incoming": sent}}
    assert answer(ben, row.id, reply_id="allow_day", **body).status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["duration"]) == ("screened", "day")
    assert entry["their_agents"] == [mine.id]
    assert history(ben)[0]["incoming"] == "screened"
    seen = shown(ben, view["id"])["participants"][1]
    assert (seen["waiting"], seen["incoming"]) == (False, "screened")


def test_one_foreign_pair_makes_the_agent_foreign_and_chat_mode_writes_it_one_entry(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    web: str,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """An agent asked about for two agent chats, one with a team agent and one with a foreign
    one of the same side, is in a foreign pair with that side, so the request takes no allow
    reply; `chat_mode` writes it one entry for both chats (§9.6: "one per ticked agent that is
    in one of them, covering as `their_agents` the other agents of those chats")."""
    far = Bot(make_client, migrated, anna, str(flow.project(anna, "far")["id"]))
    team, foreign = opened(anna, mine, mate), opened(anna, far, mate)
    assert (team["foreign"], foreign["foreign"]) == (False, True)
    row, car, _ = asked(migrated, ben)
    assert car["foreign"] is True
    assert car["agent_chats"] == sorted([team["id"], foreign["id"]])
    before = state(migrated, ben)
    assert refused(answer(ben, row.id, reply_id="allow_always")) == NEEDS_MODEL
    assert state(migrated, ben) == before
    assert answer(ben, row.id, reply_id="chat_mode").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert entry["incoming"] == "manual"
    assert sorted(entry["their_agents"]) == sorted([mine.id, far.id])
    for chat in (team, foreign):
        seen = shown(mate, chat["id"])["participants"][1]
        assert (seen["waiting"], seen["incoming"]) == (False, "manual")
    assert gate(migrated, ben, mate, mine, web) == [anna.id]


def test_the_rule_is_the_requests_and_one_team_agent_lifts_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§9.6 refuses more only where "all of whose waiting and held agents are in foreign pairs
    with that side". With one agent in a team pair the request is not `foreign`, and an allow
    reply is taken for both agents, each entry `direct`; in the agent chat of the foreign pair
    that entry still gives `manual` ("In an agent chat")."""
    team, alone = opened(anna, mine, mate), opened(anna, mine, theirs)
    row, car, replies = asked(migrated, ben)
    assert (car["foreign"], car["project_chats"]) == (False, False)
    assert car["agent_chats"] == sorted([team["id"], alone["id"]])
    assert replies == [*SIX, "chat_mode"]
    assert answer(ben, row.id, reply_id="allow_always").status_code == 200
    assert {a: e["incoming"] for a, e in allows(ben).items()} == {
        mate.id: "direct",
        theirs.id: "direct",
    }
    assert history(ben)[0]["incoming"] == "direct"
    assert shown(mate, team["id"])["participants"][1]["incoming"] == "direct"
    assert shown(theirs, alone["id"])["participants"][1]["incoming"] == "manual"


# The mode of an allow reply, and the reach of chat_mode ------------------------------------


def test_the_mode_an_allow_reply_names_and_each_refusal_of_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, mate)
    row, car, _ = asked(migrated, ben)
    assert (car["foreign"], car["project_chats"], car["agent_chats"]) == (
        False,
        False,
        [view["id"]],
    )
    before = state(migrated, ben)

    def said(reply: str, incoming: Any) -> Any:
        return refused(answer(ben, row.id, reply_id=reply, chat_access={"incoming": incoming}))

    assert said("allow_day", "manual") == {"chat_access.incoming": "use_chat_mode"}
    assert said("allow_day", "screened") == NEEDS_MODEL
    # A text that is none of the three, and `null`: under the answer's key too, not the lists'.
    for unknown in ("held", "", "Direct", "x" * 64, None):
        assert said("allow_day", unknown) == FORMAT, unknown
    # A value that is no text, and a text over 64 characters, are the body model's refusals,
    # under the same key and whatever the reply: before `allow_only`.
    for reply in ("allow_day", "chat_mode", "no"):
        for no_text in (1, 1.5, True, [], ["direct"], {}, {"incoming": "direct"}):
            assert said(reply, no_text) == {"chat_access.incoming": "string_type"}, no_text
        assert said(reply, "x" * 65) == {"chat_access.incoming": "string_too_long"}
    # Also in an answer that writes no entry: the mode is checked with the reply, not by the
    # first entry.
    for mode, why in (("screened", NEEDS_MODEL), ("held", FORMAT)):
        unticked = {"incoming": mode, "agents": []}
        got = answer(ben, row.id, reply_id="allow_day", chat_access=unticked)
        assert refused(got) == why
    for incoming in ("direct", "manual", None):
        assert said("chat_mode", incoming) == {"chat_access.incoming": "allow_only"}, incoming
    # `incoming` beside `chat_mode` is refused before the tick of the side's human is.
    both = {"incoming": "direct", "their_human": True}
    got = answer(ben, row.id, reply_id="chat_mode", chat_access=both)
    assert refused(got) == {"chat_access.incoming": "allow_only"}
    for reply in ("no", "block"):
        assert said(reply, "direct") == {"chat_access": "allow_only"}
    stray = answer(ben, row.id, reply_id="chat_mode", chat_access={"agents": [mine.id]})
    assert refused(stray) == {"chat_access.agents": "not_on_this_request"}
    long = answer(ben, row.id, reply_id="chat_mode", chat_access={"denied": "x" * 1001})
    assert refused(long) == {"denied": "format"}
    assert state(migrated, ben) == before
    got = answer(ben, row.id, reply_id="allow_day", chat_access={"incoming": "direct"})
    assert got.status_code == 200, got.text
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["duration"]) == ("direct", "day")
    assert history(ben)[0]["incoming"] == "direct"
    assert written(ben)[0]["incoming"] == "direct"


def test_chat_mode_on_a_team_pairs_agent_chat_holds_what_direct_would_deliver(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, web: str, migrated: Engine
) -> None:
    """Inside the team the chat mode is not required, and the owner may switch it on (§9.6,
    "Modes of an allow"): in the answer, with `chat_mode`."""
    view = opened(anna, mine, mate)
    row, _, _ = asked(migrated, ben)
    assert answer(ben, row.id, reply_id="chat_mode").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["their_agents"], entry["duration"]) == (
        "manual",
        [mine.id],
        None,
    )
    seen = shown(mate, view["id"])["participants"][1]
    assert (seen["waiting"], seen["incoming"]) == (False, "manual")
    assert gate(migrated, ben, mate, mine, web) == [anna.id]  # a `manual` entry: no one there


def test_the_entry_of_chat_mode_reaches_the_other_agents_of_those_chats_and_nobody_else(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    api: str,
    web: str,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Both directions: who the entry admits the agent for, and who it still waits for.
    `their_agents: "all"` adds nobody, not that side's other agents and not its human."""
    far = Bot(make_client, migrated, anna, str(flow.project(anna, "far")["id"]))
    apart = Bot(make_client, migrated, anna, web)  # Anna's too, in no chat with `theirs`
    opened(anna, mine, theirs)
    opened(anna, far, theirs)
    row, _, _ = asked(migrated, ben)
    wide = {"their_agents": "all", "their_human": False}
    assert answer(ben, row.id, reply_id="chat_mode", chat_access=wide).status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert sorted(entry["their_agents"]) == sorted([mine.id, far.id])
    assert entry["their_human"] is False
    for agent in (mine, far):
        assert gate(migrated, ben, theirs, agent, None) == []
    assert gate(migrated, ben, theirs, apart, None) == [anna.id]
    human = chat_gate.Party(anna.id, "human", anna.id)
    for project in (None, api, web):
        assert judged(migrated, ben.id, theirs.id, human, project).waiting_for == [anna.id]
        assert gate(migrated, ben, theirs, apart, project) == [anna.id]
    # The item records what the answer sent beside the reply, the entry what was written.
    said = history(ben)[0]
    assert (said["their_agents"], said["their_human"], said["incoming"]) == (
        "all",
        False,
        "manual",
    )


@pytest.mark.parametrize("beside", [{}, {"their_agents": "all"}, {"agents": []}])
def test_chat_mode_refuses_the_tick_of_the_sides_human(
    beside: dict[str, Any],
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
) -> None:
    """§9.6: the entries of `chat_mode` never cover that side's human, so `their_human: true`
    beside it is `invalid` and nothing is written, also in an answer that would write no
    entry. `false`, or no `their_human`, is taken."""
    view = opened(anna, mine, theirs)
    row, _, _ = asked(migrated, ben)
    before = state(migrated, ben)
    sent = {**beside, "their_human": True}
    got = answer(ben, row.id, reply_id="chat_mode", chat_access=sent)
    assert refused(got) == {"chat_access.their_human": "allow_only"}
    assert state(migrated, ben) == before
    assert shown(ben, view["id"])["participants"][1]["waiting"] is True
    taken = answer(ben, row.id, reply_id="chat_mode", chat_access={"their_human": False})
    assert taken.status_code == 200, taken.text
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["their_agents"], entry["their_human"]) == ([mine.id], False)


def test_a_reach_named_with_chat_mode_only_cuts_it_down(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    far = Bot(make_client, migrated, anna, str(flow.project(anna, "far")["id"]))
    first, second = opened(anna, mine, theirs), opened(anna, far, theirs)
    row, _, _ = asked(migrated, ben)
    before = state(migrated, ben)
    own = answer(ben, row.id, reply_id="chat_mode", chat_access={"their_agents": [theirs.id]})
    assert refused(own) == {"their_agents": "not_theirs"}
    assert state(migrated, ben) == before
    # Nobody of that side: no entry, the agent goes on waiting and is asked about again.
    none = answer(ben, row.id, reply_id="chat_mode", chat_access={"their_agents": "none"})
    assert none.status_code == 200, none.text
    assert ben.get("/me/chat-access").json()["allow"] == []
    assert history(ben)[0]["entries"] == []
    again, car, _ = asked(migrated, ben)
    assert again.id != row.id and car["agent_chats"] == sorted([first["id"], second["id"]])
    # One of the two: the entry covers that one, and the other chat still waits.
    one = answer(ben, again.id, reply_id="chat_mode", chat_access={"their_agents": [far.id]})
    assert one.status_code == 200, one.text
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["their_agents"], entry["incoming"]) == ([far.id], "manual")
    assert shown(ben, second["id"])["participants"][1]["waiting"] is False
    assert shown(ben, first["id"])["participants"][1]["waiting"] is True
    third, car, _ = asked(migrated, ben)
    assert third.id != again.id and car["agent_chats"] == [first["id"]]


# A request about a project's chats alone ---------------------------------------------------


@pytest.mark.parametrize("about", ["a-chat", "a-held-message"])
def test_a_request_about_no_agent_chat_takes_no_chat_mode(
    about: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    mate: Bot,
    settings: Settings,
    migrated: Engine,
) -> None:
    switched_on(settings)
    if about == "a-chat":
        group(anna, mine, mate)
    else:
        hold_for(mine, mate)
    row, car, replies = asked(migrated, ben)
    assert replies == SIX
    assert (car["agent_chats"], car["project_chats"], car["foreign"]) == ([], True, False)
    assert car["decision_model"] is False
    assert car["their_human_in_chat"] is (about == "a-chat")
    before = state(migrated, ben)
    beside: tuple[dict[str, Any], ...] = ({}, {"chat_access": {"agents": [mate.id]}})
    for sent in beside:
        got = answer(ben, row.id, reply_id="chat_mode", **sent)
        assert refused(got) == {"reply_id": "no_agent_chat"}
    assert state(migrated, ben) == before
    # An allow reply is taken as before, with the mode it names.
    named = {"incoming": "direct", "their_human": True}
    assert answer(ben, row.id, reply_id="allow_week", chat_access=named).status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["incoming"], entry["duration"], entry["their_human"]) == ("direct", "week", True)
    assert history(ben)[0]["incoming"] == "direct"


def test_a_request_offers_chat_mode_only_while_it_is_about_an_agent_chat(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, settings: Settings, migrated: Engine
) -> None:
    switched_on(settings)
    group(anna, mine, mate)
    row, _, replies = asked(migrated, ben)
    assert replies == SIX
    view = opened(anna, mine, mate)
    joined, car, replies = asked(migrated, ben)
    assert joined.id == row.id and replies == [*SIX, "chat_mode"]
    assert (car["agent_chats"], car["project_chats"]) == ([view["id"]], True)
    assert anna.delete(f"/me/agent-chats/{view['id']}").status_code == 200
    after, car, replies = asked(migrated, ben)
    assert after.id == row.id and replies == SIX and car["agent_chats"] == []


def test_a_request_stored_without_the_reply_takes_chat_mode_all_the_same(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """The reply is the kind's, not the stored row's: a request whose stored options do not
    list it (one filed before the reply existed, not yet written again) takes it while it is
    about an agent chat, and refuses it by its own name while it is not."""
    view = opened(anna, mine, theirs)
    row, _, _ = asked(migrated, ben)
    with migrated.begin() as conn:
        conn.execute(
            update(t.request).where(t.request.c.id == row.id).values(options=chat_request.OPTIONS)
        )
    assert asked(migrated, ben)[2] == SIX
    assert refused(answer(ben, row.id, reply_id="maybe")) == {"reply_id": "not_a_reply"}
    assert answer(ben, row.id, reply_id="chat_mode").status_code == 200
    assert shown(ben, view["id"])["participants"][1]["waiting"] is False


# A request about both ------------------------------------------------------------------------


def both_kinds(
    make_client: ClientFactory, engine: Engine, anna: flow.Human, ben: flow.Human, mine: Bot
) -> dict[str, Any]:
    """Ben's `outside` waits in a chat of `web` and in an agent chat, his `solo` in the chat of
    `web` only, with a message held for it besides; all for Anna's side."""
    web = mine.project
    outside = Bot(make_client, engine, ben, web, trust="outside")  # foreign with `mine`
    solo = Bot(make_client, engine, ben, web)
    room = group(anna, mine, outside, solo)
    hold_for(mine, solo)
    return {
        "outside": outside,
        "solo": solo,
        "room": room["id"],
        "both": opened(anna, mine, outside)["id"],
    }


def test_chat_mode_writes_for_the_agent_chats_and_acts_as_no_in_the_project(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    web: str,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§9.6: "for the group chats and held work messages of the same request the answer acts
    as `no` does", and "an agent of the request that only waits in a project's chat, or for
    which only a work message is held, gets no entry, ticked or not"."""
    switched_on(settings)
    made = both_kinds(make_client, migrated, anna, ben, mine)
    outside, solo, room = made["outside"], made["solo"], made["room"]
    alone = opened(anna, mine, theirs)["id"]
    row, car, replies = asked(migrated, ben)
    assert replies == [*SIX, "chat_mode"]
    assert (car["project_chats"], car["their_human_in_chat"]) == (True, True)
    assert car["agent_chats"] == sorted([made["both"], alone])
    assert {a["id"]: (a["waiting"], a["held"]) for a in car["agents"]} == {
        outside.id: (True, False),
        solo.id: (True, True),
        theirs.id: (True, False),
    }
    wide = {"their_agents": "all"}
    assert answer(ben, row.id, reply_id="chat_mode", chat_access=wide).status_code == 200
    # One entry per ticked agent that is in an agent chat, for the other agent of it alone.
    assert {
        agent: (e["their_agents"], e["their_human"], e["duration"], e["incoming"])
        for agent, e in allows(ben).items()
    } == {
        outside.id: ([mine.id], False, None, "manual"),
        theirs.id: ([mine.id], False, None, "manual"),
    }
    for chat, agent in ((made["both"], outside), (alone, theirs)):
        seen = shown(agent, chat)
        assert seen["closed_at"] is None and seen["participants"][1]["waiting"] is False
    # As `no` in the project: the waiting agents leave its chat, the held message stays held.
    gone = left(migrated, room)
    assert sorted((g["member_id"], g["by"], g["reason"]) for g in gone) == sorted(
        (agent.id, ben.id, "declined") for agent in (outside, solo)
    )
    assert waits(anna, room, outside) == "gone" and waits(anna, room, solo) == "gone"
    for agent in (outside, solo):
        assert gate(migrated, ben, agent, mine, web) == [anna.id]
    assert requests(migrated, ben.id) == []  # nothing waits, and what was held is not asked again
    said = history(ben)[0]
    assert (said["reply_id"], said["incoming"]) == ("chat_mode", "manual")
    assert sorted(said["agents"]) == sorted([outside.id, solo.id, theirs.id])
    assert sorted(said["entries"]) == sorted(e["id"] for e in allows(ben).values())


def test_an_agent_left_unticked_under_chat_mode_keeps_waiting_and_is_asked_about_again(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    switched_on(settings)
    made = both_kinds(make_client, migrated, anna, ben, mine)
    outside, solo, room = made["outside"], made["solo"], made["room"]
    alone = opened(anna, mine, theirs)["id"]
    row, _, _ = asked(migrated, ben)
    ticks = {"agents": [theirs.id]}
    assert answer(ben, row.id, reply_id="chat_mode", chat_access=ticks).status_code == 200
    assert list(allows(ben)) == [theirs.id]
    assert shown(ben, alone)["participants"][1]["waiting"] is False
    kept = shown(ben, made["both"])
    assert kept["closed_at"] is None and kept["participants"][1]["waiting"] is True
    assert left(migrated, room) == []
    assert waits(anna, room, outside) == [anna.id] and waits(anna, room, solo) == [anna.id]
    fresh, car, _ = asked(migrated, ben)
    assert fresh.id != row.id
    assert sorted(a["id"] for a in car["agents"]) == sorted([outside.id, solo.id])
    assert car["agent_chats"] == [made["both"]]
    # The answered request is about nothing, although what it asked about still waits.
    old = ben.get(f"/requests/{row.id}").json()["chat_access_request"]
    assert (old["agents"], old["agent_chats"]) == ([], [])
    assert (old["foreign"], old["project_chats"]) == (False, False)
    assert old["their_human_in_chat"] is False


def test_an_allow_reply_to_a_request_with_a_project_part_is_taken_as_before(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    web: str,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§9.6: "An allow reply to a request in which an agent waits in a project's chat, or a
    work message is held, is taken as it is today and admits there as today, an outsider's
    agent included; what its entry gives in an agent chat is what "Modes of an allow" says."
    The request is about agent chats, one of them alone for its agent, and about a project."""
    switched_on(settings)
    made = both_kinds(make_client, migrated, anna, ben, mine)
    outside, solo = made["outside"], made["solo"]
    alone = opened(anna, mine, theirs)["id"]
    row, car, _ = asked(migrated, ben)
    assert (car["project_chats"], car["decision_model"]) == (True, False)
    reach = {"their_human": True}
    assert answer(ben, row.id, reply_id="allow_always", chat_access=reach).status_code == 200
    assert {a: e["incoming"] for a, e in allows(ben).items()} == {
        outside.id: "direct",
        solo.id: "direct",
        theirs.id: "direct",
    }
    for agent in (outside, solo):
        assert gate(migrated, ben, agent, mine, web) == []  # admitted there, as before
        assert waits(anna, made["room"], agent) == []
    for chat, agent in ((made["both"], outside), (alone, theirs)):
        seen = shown(agent, chat)["participants"][1]
        assert (seen["waiting"], seen["incoming"]) == (False, "manual")  # never direct there
    assert history(ben)[0]["incoming"] == "direct"


@pytest.mark.parametrize("reply", ["no", "block"])
def test_no_and_block_on_a_request_about_both_act_as_before_and_record_no_mode(
    reply: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§9.6: `no` and `block` act on an agent chat as the two rows say for a group chat, and
    nothing else about them changes: on a request about an agent chat and a project's chat,
    the agent chat closes with `declined`, the waiting agents leave the project's chat, and
    `block` writes its one deny entry for every waiting and held agent. No mode is recorded."""
    switched_on(settings)
    made = both_kinds(make_client, migrated, anna, ben, mine)
    outside, solo, room = made["outside"], made["solo"], made["room"]
    row, car, replies = asked(migrated, ben)
    assert replies == [*SIX, "chat_mode"]
    assert (car["project_chats"], car["agent_chats"]) == (True, [made["both"]])
    assert answer(ben, row.id, reply_id=reply).status_code == 200
    assert shown(anna, made["both"])["closed_reason"] == "declined"
    why = "declined" if reply == "no" else "denied_participant"
    gone = left(migrated, room)
    assert sorted((g["member_id"], g["reason"]) for g in gone) == sorted(
        (agent.id, why) for agent in (outside, solo)
    )
    lists = ben.get("/me/chat-access").json()
    assert lists["allow"] == []
    if reply == "block":
        [deny] = lists["deny"]
        assert (sorted(deny["agents"]), deny["owner_id"]) == (
            sorted([outside.id, solo.id]),
            anna.id,
        )
    else:
        assert lists["deny"] == []
    said = history(ben)[0]
    assert (said["reply_id"], said["incoming"]) == (reply, None)
    assert sorted(said["agents"]) == sorted([outside.id, solo.id])


@pytest.mark.parametrize("held", [True, False], ids=["a-message-held", "none-held"])
def test_a_held_message_beside_the_agent_chat_decides_whether_an_allow_reply_is_taken(
    held: bool,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    web: str,
    settings: Settings,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """The same outsider's agent and the same agent chat: with a work message held for it the
    request has a project part and the allow reply is taken (`foreign` or not); with none it is
    about a foreign pair's agent chat alone and takes none."""
    switched_on(settings)
    outside = Bot(make_client, migrated, ben, web, trust="outside")  # foreign with `mine`
    if held:
        hold_for(mine, outside)
    view = opened(anna, mine, outside)
    row, car, _ = asked(migrated, ben)
    assert (car["foreign"], car["project_chats"]) == (True, held)
    got = answer(ben, row.id, reply_id="allow_always")
    if not held:
        assert refused(got) == NEEDS_MODEL
        assert ben.get("/me/chat-access").json()["allow"] == []
        return
    assert got.status_code == 200, got.text
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["agents"], entry["incoming"]) == ([outside.id], "direct")
    assert gate(migrated, ben, outside, mine, web) == []
    seen = shown(outside, view["id"])["participants"][1]
    assert (seen["waiting"], seen["incoming"]) == (False, "manual")


def test_a_team_pair_that_turns_foreign_before_the_answer_is_judged_at_the_answer(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, web: str, migrated: Engine
) -> None:
    """§9.6 judges a pair "each time it matters": a request filed while the two agents were a
    team pair is read and answered by what holds at the answer. Here the other side's agent
    turns to trust `outside` in the one project they share after the request was filed, so the
    request is about a foreign pair's agent chat alone when the owner answers."""
    view = opened(anna, mine, mate)
    assert view["foreign"] is False
    row, car, _ = asked(migrated, ben)
    assert car["foreign"] is False
    m = t.membership.c
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(m.agent_id == mate.id, m.project_id == web)
            .values(trust="outside")
        )
    now, car, _ = asked(migrated, ben)
    assert now.id == row.id  # the same request, read again
    assert (car["foreign"], car["project_chats"], car["agent_chats"]) == (True, False, [view["id"]])
    before = state(migrated, ben)
    for reply in ALLOWS:
        assert refused(answer(ben, row.id, reply_id=reply)) == NEEDS_MODEL, reply
    assert state(migrated, ben) == before
    assert answer(ben, row.id, reply_id="chat_mode").status_code == 200
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert (entry["agents"], entry["their_agents"]) == ([mate.id], [mine.id])
    assert (entry["incoming"], entry["until"]) == ("manual", None)


# A replay of an answer (§1.5) ----------------------------------------------------------------


def keyed(who: flow.Human, request_id: str, key: str, **body: Any) -> Any:
    """An answer sent with the given `Idempotency-Key`."""
    headers = {"X-CSRF-Token": who.csrf, "Idempotency-Key": key}
    return who.client.post(f"/api/v1/requests/{request_id}/answer", json=body, headers=headers)


@pytest.mark.parametrize("kind", ["chat-mode", "allow-with-incoming"])
def test_a_replayed_answer_writes_nothing_twice_and_a_refused_one_keeps_no_key(
    kind: str,
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    mate: Bot,
    migrated: Engine,
) -> None:
    """§1.5 on the answers with the modes: a replay of the same `Idempotency-Key` answers as
    the first call did and writes no second entry and no second history item. A refused call
    stores no key, so the same key then carries another, valid answer."""
    if kind == "chat-mode":
        view = opened(anna, mine, theirs)  # a foreign pair's agent chat alone
        wrong: dict[str, Any] = {"reply_id": "allow_day"}
        why = NEEDS_MODEL
        right: dict[str, Any] = {"reply_id": "chat_mode"}
        mode = "manual"
    else:
        view = opened(anna, mine, mate)  # a team pair's
        wrong = {"reply_id": "allow_day", "chat_access": {"incoming": "manual"}}
        why = {"chat_access.incoming": "use_chat_mode"}
        right = {"reply_id": "allow_day", "chat_access": {"incoming": "direct"}}
        mode = "direct"
    row, _, _ = asked(migrated, ben)
    key = f"modes-replay-{kind}"
    before = state(migrated, ben)
    assert refused(keyed(ben, row.id, key, **wrong)) == why
    assert state(migrated, ben) == before
    first = keyed(ben, row.id, key, **right)
    assert first.status_code == 200, first.text
    assert "idempotent-replayed" not in first.headers
    after = state(migrated, ben)
    again = keyed(ben, row.id, key, **right)
    assert again.status_code == 200, again.text
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json() == first.json()
    assert state(migrated, ben) == after
    [entry] = ben.get("/me/chat-access").json()["allow"]
    assert entry["incoming"] == mode
    said = [i for i in history(ben) if i["kind"] == "answer"]
    assert [(i["reply_id"], i["incoming"]) for i in said] == [(right["reply_id"], mode)]
    assert [i["entry_id"] for i in history(ben) if i["kind"] == "entry"] == [entry["id"]]
    assert shown(ben, view["id"])["participants"][1]["waiting"] is False


# The history ---------------------------------------------------------------------------------


def test_an_answer_item_stored_before_the_field_reads_what_its_entries_were_written_with(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    """§9.6, "History": the item carries `incoming`. An item written before the field has
    none stored: an allow reply wrote `direct` entries then, `no` and `block` none."""
    with events.transaction(migrated) as conn, chat_access_history.flushing(conn):
        for reply in ("allow_week", "no", "block"):
            chat_access_history.answered(
                conn,
                ben.id,
                request_id="req-before",
                side=anna.id,
                reply_id=reply,
                withdrawn=False,
                agents=[],
                body={},
                entries=[],
            )
    h = t.chat_access_history.c
    with migrated.begin() as conn:
        for row in conn.execute(select(h.id, h.data)).all():
            assert "incoming" in row.data
            old = {k: v for k, v in row.data.items() if k != "incoming"}
            conn.execute(update(t.chat_access_history).where(h.id == row.id).values(data=old))
    read = {i["reply_id"]: i for i in history(ben)}
    assert {reply: i["incoming"] for reply, i in read.items()} == {
        "allow_week": "direct",
        "no": None,
        "block": None,
    }
    assert all(i["entries"] == [] for i in read.values())
