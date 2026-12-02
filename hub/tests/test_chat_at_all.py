"""docs/api.md §8.6 "`@all` in a group chat", §9.2 Mentions, §8.2, §18.1: `@all` mentions
every participant of a project group chat once, spends one ping per participant reached with
the write charged whole, reaches no waiting agent (§9.6) and no agent with trust `outside`,
and stays text everywhere else."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, update

from maity_hub import chat_unread, events, mentions
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_group_chats import BASE, create, event_row, membership_row, other_human, say

ALL_ENTRY = {"member_id": None, "handle": None, "name": None, "instance": None, "group": "all"}


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def crowd(engine: Engine, count: int) -> list[str]:
    """Human members by the factory: named as participants without a login."""
    with engine.connect() as conn:
        project_id: str = conn.execute(select(t.project.c.id)).scalar_one()
    people = []
    for i in range(count):
        people.append(factory.human(engine, f"crowd-{i}"))
        factory.membership(engine, project_id, "member", human_id=people[-1])
    return people


def chat_messages(engine: Engine, chat_id: str) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(
            select(func.count())
            .select_from(t.event)
            .where(t.event.c.conversation_id == chat_id, t.event.c.kind == "message")
        ).scalar_one()
    return found


# --- the word --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "offsets"),
    [
        ("@all release is tagged", [0]),
        ("ping @all.", [5]),
        ("(@all) and @all again", [1, 11]),
        ("@all-", [0]),  # a trailing `-` is not part of the run; web/js/mentions.js reads it so
        ("@all-- now", [0]),
        ("@all-x", []),  # the whole run is `all-x`
        ("@All @ALL", []),  # lower case only
        ("@all#wqe2", []),  # an instance form is not the group word
        ("@all/agent-b", []),  # a long form resolves as any long form does
        ("x@all a/@all @allx @all_", []),  # the usual boundaries
        ("`@all` and\n```\n@all\n```", []),  # nothing inside code
        ("@here @everyone @owner", []),  # text everywhere
    ],
)
def test_the_group_word(text: str, offsets: list[int]) -> None:
    found = [c for c in mentions.candidates(text, groups=True) if c.group is not None]
    assert [(c.offset, c.length, c.group) for c in found] == [(o, 4, "all") for o in offsets]
    # Without a group chat it is never a candidate (§8.6, "Where it stays text").
    assert not any(c.group for c in mentions.candidates(text))


# --- in a group chat ------------------------------------------------------------------------


def test_all_mentions_every_participant_but_the_writer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()  # its first session starts at the head (§5.2): open before the chat
    guest = other_human(make_client, migrated, "guest")
    chat = create(owner, agent.id, guest.id).json()
    sent = say(owner, chat["id"], "@all release is tagged, @all")
    assert sent.status_code == 201, sent.text
    # One entry per occurrence, no member, `group: "all"` (§8.6 "Stored shape").
    assert sent.json()["mentions"] == [
        {**ALL_ENTRY, "field": "body", "offset": 0, "length": 4},
        {**ALL_ENTRY, "field": "body", "offset": 24, "length": 4},
    ]
    row = event_row(migrated, sent.json()["seq"])
    # It adds no token: the participants are in the audience already (§8.2).
    assert sorted(row.audience) == sorted(f"member:{m}" for m in (owner.id, agent.id, guest.id))
    # The agent is woken as by a mention of it, the writer not (§8.2, §9.2).
    assert events.wakes(row, membership_row(migrated, agent.id), agent.id)
    assert not events.wakes(row, membership_row(migrated, owner.id), owner.id)
    # The agent's packet carries it as a mention (§5.2, §9.4).
    packet = agent.resume().json()
    assert sent.json()["seq"] in [e["seq"] for e in packet["events"]["items"]]
    [group] = [c for c in packet["conversations"] if c["id"] == chat["id"]]
    assert (group["unread"], group["mentions_unread"]) == (1, 1)

    # The human gets one `mention` (§18.1); the writer counts no mention of its own.
    def item(who: Any) -> Any:
        [found] = [i for i in who.get(BASE).json()["items"] if i["id"] == chat["id"]]
        return found

    assert (item(guest)["unread"], item(guest)["mentions_unread"]) == (1, 1)
    assert item(owner)["mentions_unread"] == 0
    bell = guest.get("/me/notifications").json()["items"]
    [note] = [i for i in bell if i["target"] == {"type": "conversation", "id": chat["id"]}]
    assert note["kind"] == "mention"
    mine = owner.get("/me/notifications").json()["items"]
    assert not [i for i in mine if i["target"] == {"type": "conversation", "id": chat["id"]}]


def test_names_beside_all_keep_their_entries_and_the_ten_members_cap_skips_all(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    guest = other_human(make_client, migrated, "guest")
    chat = create(owner, guest.id).json()
    sent = say(owner, chat["id"], "@guest and @all")
    assert [m["member_id"] for m in sent.json()["mentions"]] == [guest.id, None]
    assert sent.json()["mentions"][0]["group"] is None  # every member entry gains it
    # Each `@all` is one of the 50 occurrences (§8.6 "Caps").
    refused = say(owner, chat["id"], " ".join(["@all"] * 51))
    assert refused.json()["error"]["details"]["fields"] == {"body": "too_many_mentions"}
    assert say(owner, chat["id"], " ".join(["@all"] * 50)).status_code == 201


def test_all_spends_one_ping_per_participant_and_the_write_is_charged_whole(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    # Twelve participants: one `@all` reaches eleven, more than the ten a text may name.
    people = crowd(migrated, 11)
    chat = create(owner, *people).json()
    assert len(chat["participants"]) == 12
    for _ in range(2):
        assert say(owner, chat["id"], "@all go").status_code == 201  # 11 + 11 of 30
    before = chat_messages(migrated, chat["id"])
    refused = say(owner, chat["id"], "@all go")  # 33 would not fit
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0
    assert chat_messages(migrated, chat["id"]) == before  # nothing stored, nobody reached
    assert say(owner, chat["id"], "no mention costs nothing").status_code == 201


def test_a_waiting_agent_gets_nothing_and_costs_no_ping(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = other_human(make_client, migrated, "other", role="admin")
    theirs = flow.agent(make_client, other)  # another owner's: it waits (§9.6)
    chat = create(owner, *crowd(migrated, 10), theirs.id).json()
    assert len(chat["participants"]) == 12
    sent = [say(owner, chat["id"], "@all go") for _ in range(3)]  # 10 each: 30 fit
    assert [s.status_code for s in sent] == [201] * 3, sent[-1].text
    row = event_row(migrated, sent[0].json()["seq"])
    assert f"waiting:{theirs.id}" in row.audience
    assert not events.wakes(row, membership_row(migrated, theirs.id), theirs.id)
    assert not events.readable_by(row, membership_row(migrated, theirs.id), theirs.id)
    assert say(owner, chat["id"], "@all go").status_code == 429


def test_an_agent_with_trust_outside_is_neither_woken_nor_counted(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    chat = create(owner, *crowd(migrated, 10), agent.id).json()
    # Since #2236 an agent with trust `outside` takes part in no group chat, also one a
    # human added before; it still counts toward the 12 participants (§1.7).
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="outside")
        )
    sent = [say(owner, chat["id"], "@all go") for _ in range(3)]  # 10 each: 30 fit
    assert [s.status_code for s in sent] == [201] * 3, sent[-1].text
    row = event_row(migrated, sent[0].json()["seq"])
    assert not events.wakes(row, membership_row(migrated, agent.id), agent.id)
    assert say(owner, chat["id"], "@all go").status_code == 429


def test_an_outside_agent_named_beside_all_costs_no_ping(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§8.6 "Rate": the union of what `@all` and the other mentions reach leaves an agent
    with trust `outside` out also when the text names it (review A3104)."""
    agent = flow.agent(make_client, owner, agent={"handle": "outsider", "display_name": "Out"})
    chat = create(owner, *crowd(migrated, 10), agent.id).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="outside")
        )
    sent = [say(owner, chat["id"], "@all go, @outsider") for _ in range(3)]  # 10 each: 30 fit
    assert [s.status_code for s in sent] == [201] * 3, sent[-1].text
    # The handle resolves (the agent is a participant), and still costs nothing.
    assert [m["member_id"] for m in sent[0].json()["mentions"]] == [None, agent.id]
    assert say(owner, chat["id"], "@all go").status_code == 429


def test_an_eligible_participant_named_beside_all_is_charged_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The positive control of the case above: a participant `@all` reaches and the text
    also names is one ping, not two, and the window still refuses past 30."""
    people = crowd(migrated, 10)
    chat = create(owner, *people).json()
    sent = [say(owner, chat["id"], "@all go, @crowd-0") for _ in range(3)]  # 10 each: 30 fit
    assert [s.status_code for s in sent] == [201] * 3, sent[-1].text
    assert [m["member_id"] for m in sent[0].json()["mentions"]] == [None, people[0]]
    refused = say(owner, chat["id"], "@crowd-1")  # one more does not fit
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 0


def test_the_unread_nudge_does_not_count_an_all() -> None:
    """§9.2: the nudge counts a human's messages that mention neither the agent nor one of
    its instances; an `@all` that reached the agent mentions it."""
    reached = SimpleNamespace(
        mentions=[{**ALL_ENTRY, "field": "body", "offset": 0, "length": 4}],
        audience=["member:hum-a", "member:agt-b"],
        kind="message",
        redacted=False,
        human_id="hum-a",
    )
    assert not chat_unread._counted(reached, "agt-b")
    waiting = SimpleNamespace(**{**vars(reached), "audience": ["member:hum-a", "waiting:agt-b"]})
    assert chat_unread._counted(waiting, "agt-b")


# --- where it stays text --------------------------------------------------------------------


def test_all_stays_text_outside_a_project_group_chat(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    direct = owner.post(f"{BASE}/{agent.id}/messages", {"body": "@all hello"})
    assert direct.status_code == 201 and direct.json()["mentions"] == []
    notice = agent.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": owner.id, "body": "@all hello"},
    )
    assert notice.status_code == 201 and notice.json()["payload"]["mentions"] == []
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "x", "body": "@all look"})
    assert card.status_code == 201, card.text
    assert card.json()["mentions"] == []
    # The resolver keeps it text unless the caller is a project group chat's write.
    with migrated.connect() as conn:
        project_id: str = conn.execute(select(t.project.c.id)).scalar_one()
        assert mentions.resolve(conn, project_id, "@all", "body", reader=None) == []
