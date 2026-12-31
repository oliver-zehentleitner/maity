"""docs/api.md §5.2, `agent_chats` of the resume packet (§9.8): the agent chats the agent is
admitted to and that are open, and a closed one while a message delivered to it there is
unread; newest activity first, at most 50.

The boundary of the messages holds here as on their routes: what the packet says of a chat is
what this agent reads. A message of the other side that is held for it, dropped, under review
or returned moves no count, no order and brings no chat in, and nothing of it is in the packet.
"""

# ruff: noqa: F811 (the fixtures of tests.test_agent_chats, imported and named as arguments)

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import agent_chats, clock
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.ids import new_id
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_answer
from tests.test_agent_chat_messages import (
    decided,
    foreign_chat,
    page,
    posted,
    team_chat,
)
from tests.test_agent_chats import (  # noqa: F401
    Bot,
    anna,
    api,
    ben,
    items,
    mate,
    mine,
    opened,
    stored,
    theirs,
    web,
)
from tests.test_chat_access import allow

ITEM = {"id", "kind", "with", "unread", "chat_rules", "closed_at"}
# The statements of the packet's part, for any number of chats: the chats in their order, their
# participants, the other agents' profiles, those agents' owners, the unread counts. One, the
# first, for an agent with no chat.
STATEMENTS, STATEMENTS_NONE = 5, 1


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every case with the agent firewall's switch off and on, as the chats' own tests."""
    return replace(settings, agent_firewall=bool(request.param))


# Helpers ---------------------------------------------------------------------------------------


def resume(agent: Bot) -> Any:
    return agent.client.post(
        "/api/v1/me/resume", json={"client": "test", "cursor": 0}, headers=agent.headers
    )


def packet(agent: Bot) -> dict[str, Any]:
    got = resume(agent)
    assert got.status_code == 200, got.text
    found: dict[str, Any] = got.json()
    return found


def chats(agent: Bot) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = packet(agent)["agent_chats"]
    return found


def aged(engine: Engine, chat_id: str, minutes: int) -> None:
    """The chat was opened `minutes` ago."""
    with engine.begin() as conn:
        conn.execute(
            update(t.agent_chat)
            .where(t.agent_chat.c.id == chat_id)
            .values(created_at=clock.now() - timedelta(minutes=minutes))
        )


def draft(engine: Engine, chat_id: str, author: Bot, to: Bot, state: str) -> str:
    """A message that has not left its author's side, straight in the table: no route stores
    one yet (§9.8, "Outgoing review")."""
    message_id = new_id("agent_message")
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_chat_message).values(
                id=message_id,
                conversation_id=chat_id,
                seq=None,
                author_id=author.id,
                recipient_id=to.id,
                body=f"a draft in {state}",
                sent_at=now,
                state=state,
                delivery_at=now,
            )
        )
    return message_id


def bulk(
    engine: Engine, owner: flow.Human, agent: Bot, other: flow.Human, ages: list[int], **chat: Any
) -> list[str]:
    """One chat of `agent` per entry of `ages`, opened that many minutes ago, each with a
    profile of `other` of its own and both admitted; straight in the tables, since an owner
    opens at most 20 an hour. The ids in the order of `ages`."""
    now = clock.now()
    made: list[str] = []
    with engine.begin() as conn:
        for minutes in ages:
            with_id, chat_id = new_id("agent"), new_id("agent_chat")
            conn.execute(
                insert(t.agent_profile).values(
                    id=with_id,
                    owner_id=other.id,
                    handle=with_id,
                    display_name=f"Agent {with_id}",
                    created_at=now,
                )
            )
            low, high = sorted((agent.id, with_id))
            conn.execute(
                insert(t.agent_chat).values(
                    {
                        "id": chat_id,
                        "created_by": owner.id,
                        "created_at": now - timedelta(minutes=minutes),
                        "low_agent_id": low,
                        "high_agent_id": high,
                        "is_open": True,
                        "next_seq": 1,
                        **chat,
                    }
                )
            )
            conn.execute(
                insert(t.agent_chat_participant),
                [
                    {"conversation_id": chat_id, "agent_id": agent.id, "owner_id": owner.id,
                     "slot": 0, "admitted_at": now, "window_after": 0},
                    {"conversation_id": chat_id, "agent_id": with_id, "owner_id": other.id,
                     "slot": 1, "admitted_at": now, "window_after": 0},
                ],
            )  # fmt: skip
            made.append(chat_id)
    return made


# The item --------------------------------------------------------------------------------------


def test_an_admitted_agent_finds_its_chat_with_what_is_unread_and_a_read_takes_it_off(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    chat = team_chat(anna, ben, mine, mate)
    posted(mine, chat, "first words")
    posted(mine, chat, "second words")
    found = packet(mate)
    assert found["agent_chats"] == [
        {
            "id": chat,
            "kind": "agents",
            "with": {"member_id": mine.id, "name": mine.name},
            "unread": 2,
            "chat_rules": [],
            "closed_at": None,
        }
    ]
    assert set(found["agent_chats"][0]) == ITEM
    # Beside `cross_chats`, and in neither it nor `conversations`; no text of the chat.
    assert found["cross_chats"] == []
    assert chat not in str(found["conversations"]) and "first words" not in str(found)
    # The writer has the chat too, with nothing unread: its own messages are not.
    [own] = chats(mine)
    assert own["with"] == {"member_id": mate.id, "name": mate.name} and own["unread"] == 0
    # A second resume after the messages were read: the chat stays, it is open.
    assert len(page(mate, chat, "?unread=true")["items"]) == 2
    [after] = chats(mate)
    assert after == {**found["agent_chats"][0], "unread": 0}
    # What an owner reads takes nothing off an agent's count.
    posted(mine, chat, "third words")
    assert len(page(ben, chat)["items"]) == 3
    assert chats(mate)[0]["unread"] == 1


def test_a_waiting_agent_has_none_until_it_is_admitted(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot
) -> None:
    chat = opened(anna, mine, theirs)["id"]  # `theirs` waits for Ben's answer
    assert chats(theirs) == []
    assert [c["id"] for c in chats(mine)] == [chat]  # the opener's agent is admitted
    assert allow(ben, agents=[theirs.id], owner_id=anna.id).status_code == 201
    assert [c["id"] for c in chats(theirs)] == [chat]


# The boundary ----------------------------------------------------------------------------------


def test_a_message_the_agent_does_not_read_moves_nothing_in_its_packet(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Before the delivery nothing has changed for the receiving agent, not the count, the
    order or a byte of the item; after it the message is counted and the chat moves up; a
    dropped one never counts."""
    second = Bot(make_client, migrated, anna, mine.project)
    quiet = foreign_chat(anna, ben, mine, theirs)
    busy = opened(anna, second, theirs)["id"]
    aged(migrated, quiet, 30)  # `quiet` is the older chat
    before = chats(theirs)
    assert [(c["id"], c["unread"]) for c in before] == [(busy, 0), (quiet, 0)]
    held, lost = posted(mine, quiet, "held words"), posted(mine, quiet, "lost words")
    assert held["delivery"]["state"] == lost["delivery"]["state"] == "held"
    drafts = [draft(migrated, quiet, mine, theirs, state) for state in ("review", "returned")]
    decided(ben, quiet, lost["id"], "drop")
    answer = resume(theirs)
    assert answer.json()["agent_chats"] == before
    for part in (held["id"], lost["id"], *drafts, "held words", "lost words", "a draft in"):
        assert part not in answer.text, part
    # The writer has the activity, and its own packet still holds no text.
    assert [c["id"] for c in chats(mine)] == [quiet]
    # After the release: counted, and the chat is the one with the newest activity.
    decided(ben, quiet, held["id"])
    after = chats(theirs)
    assert [(c["id"], c["unread"]) for c in after] == [(quiet, 1), (busy, 0)]
    # After the drop nothing, ever: also once the chat has closed.
    assert [m["body"] for m in page(theirs, quiet, "?unread=true")["items"]] == ["held words"]
    assert ben.delete(f"/me/agent-chats/{quiet}").status_code == 200
    assert [c["id"] for c in chats(theirs)] == [busy]


# Closed chats ----------------------------------------------------------------------------------


def test_a_closed_chat_stays_while_a_delivered_message_is_unread_and_is_gone_once_read(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    mate: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """§5.2: a message delivered shortly before the close is not lost to the agent. A chat
    that closed with nothing unread for it, or with a message that was only held for it, is
    in no packet."""
    second = Bot(make_client, migrated, anna, mine.project)
    unread = foreign_chat(anna, ben, mine, theirs)
    held_only = opened(anna, second, theirs)["id"]
    read = team_chat(anna, ben, mine, mate)
    decided(ben, unread, posted(mine, unread, "delivered before the close")["id"])
    assert posted(second, held_only, "never released")["delivery"]["state"] == "held"
    posted(mine, read, "read before the close")
    assert len(page(mate, read, "?unread=true")["items"]) == 1
    for chat in (unread, held_only, read):
        assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    [item] = chats(theirs)
    assert set(item) == ITEM
    assert (item["id"], item["unread"], item["chat_rules"]) == (unread, 1, [])
    assert item["closed_at"] == clock.ts(stored(migrated, unread).closed_at) is not None
    assert chats(mate) == []  # closed with everything read
    assert chats(mine) == [] and chats(second) == []  # the writers: nothing is unread for them
    # A second resume before the read still has it; the read takes it out of every later one.
    assert [c["id"] for c in chats(theirs)] == [unread]
    assert len(page(theirs, unread, "?unread=true")["items"]) == 1
    assert chats(theirs) == []
    assert [i["id"] for i in items(theirs)] != []  # the list keeps its closed chats (§9.8)


def test_the_other_agent_of_a_closed_chat_is_named_by_its_id_once_its_profile_is_deleted(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot
) -> None:
    chat = foreign_chat(anna, ben, mine, theirs)
    decided(anna, chat, posted(theirs, chat, "before the end")["id"])
    assert chats(mine)[0]["with"] == {"member_id": theirs.id, "name": theirs.name}
    deleted = ben.delete(f"/agents/{theirs.id}?cascade=true")
    assert deleted.status_code == 200, deleted.text
    [item] = chats(mine)
    assert item["with"] == {"member_id": theirs.id, "name": None}
    assert item["unread"] == 1 and item["closed_at"] is not None and item["chat_rules"] == []


# Order and the cap -----------------------------------------------------------------------------


def test_the_order_is_newest_activity_first_then_the_higher_id_and_the_cap_is_50_after_it(
    anna: flow.Human, ben: flow.Human, mine: Bot, migrated: Engine
) -> None:
    # 52 open chats, opened 100, 101, … minutes ago, the last two in the same minute.
    ages = [100 + n for n in range(50)] + [500, 500]
    made = bulk(migrated, anna, mine, ben, ages)
    # Three chats newer than all of them that closed with nothing unread take no place.
    bulk(
        migrated, anna, mine, ben, [1, 2, 3],
        is_open=None, closed_at=clock.now(), closed_reason="closed_by_owner",
    )  # fmt: skip
    expected = made[:50]
    assert [c["id"] for c in chats(mine)] == expected
    # The two left out are the oldest; of two with the same activity the higher id is first.
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_chat)
            .where(t.agent_chat.c.id.in_(made[:10]))
            .values(created_at=clock.now() - timedelta(minutes=900))
        )
    listed = [c["id"] for c in chats(mine)]
    assert len(listed) == 50
    assert listed[:40] == made[10:50]
    assert listed[40:42] == sorted(made[50:], reverse=True)
    assert listed[42:] == sorted(made[:10], reverse=True)[:8]
    # A message delivered to the agent in the oldest of all brings that chat to the top.
    last = sorted(made[:10])[0]
    assert last not in listed
    with migrated.connect() as conn:
        other = conn.execute(
            select(t.agent_chat_participant.c.agent_id).where(
                t.agent_chat_participant.c.conversation_id == last,
                t.agent_chat_participant.c.agent_id != mine.id,
            )
        ).scalar_one()
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.agent_chat_message).values(
                id=new_id("agent_message"), conversation_id=last, seq=1, author_id=other,
                recipient_id=mine.id, body="x", sent_at=now, state="delivered",
                delivery_at=now, delivered_at=now,
            )
        )  # fmt: skip
    top = chats(mine)
    assert len(top) == 50 and (top[0]["id"], top[0]["unread"]) == (last, 1)


# Isolation and trust ---------------------------------------------------------------------------


def test_an_agent_whose_every_membership_is_isolated_gets_none_and_finds_them_afterwards(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """§6.2: the small packet carries nothing of a chat. §9.8, "Wake": a message delivered
    meanwhile wrote no event, and the agent finds it in `agent_chats` at its next resume."""
    chat = team_chat(anna, ben, mine, mate)
    isolated = anna.post(f"/projects/anna/web/members/{mate.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    decided(ben, chat, posted(mine, chat, "while isolated")["id"])
    small = resume(mate)
    assert small.status_code == 200, small.text
    assert set(small.json()) == {
        "server_time",
        "api_version",
        "hub_version",
        "me",
        "membership",
        "project",
    }
    assert chat not in small.text
    with migrated.begin() as conn:  # the isolation ends (its lifting has rules of its own)
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == mate.id)
            .values(isolated_since=None, isolated_reason=None, isolated_by=None)
        )
    assert [(c["id"], c["unread"]) for c in chats(mate)] == [(chat, 1)]


def test_an_agent_with_one_isolated_and_one_free_membership_gets_them_in_the_free_one(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, make_client: ClientFactory
) -> None:
    """§6.2, "Isolation": it is per membership and stops only that project. The profile has
    two memberships, each with an instance of its own. The instance of the free one gets the
    full packet, and `agent_chats` in it as §5.2 gives it: the chats are the profile's, in no
    project (§9.8), and the message delivered while the other membership is isolated counts.
    The instance of the isolated one gets the small packet, which carries nothing of a chat.

    The packet of one instance attached to both projects is not built (§5.2, "Several
    projects": such a resume is refused), so each membership has its instance here."""
    chat = team_chat(anna, ben, mine, mate)
    flow.project(ben, "side")
    free = flow.agent(make_client, ben, "ben/side", agent={"id": mate.id})  # a second membership
    isolated = anna.post(f"/projects/anna/web/members/{mate.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    decided(ben, chat, posted(mine, chat, "while one is isolated")["id"])
    full = free.resume(cursor=0)
    assert full.status_code == 200, full.text
    found = full.json()
    assert found["project"]["full_name"] == "ben/side" and found["membership"]["isolated"] is None
    assert found["agent_chats"] == [
        {
            "id": chat,
            "kind": "agents",
            "with": {"member_id": mine.id, "name": mine.name},
            "unread": 1,
            "chat_rules": [],
            "closed_at": None,
        }
    ]
    assert "while one is isolated" not in full.text  # no text of the chat, as in every packet
    # The isolated project's part: the small packet, with why, and nothing of the chat.
    small = resume(mate)
    assert small.status_code == 200, small.text
    assert set(small.json()) == {
        "server_time",
        "api_version",
        "hub_version",
        "me",
        "membership",
        "project",
    }
    assert small.json()["project"]["full_name"] == "anna/web"
    assert small.json()["membership"]["isolated"]["reason"] == "a check"
    assert chat not in small.text
    # Reading the small packet took nothing off: the free instance still has it unread.
    assert [(c["id"], c["unread"]) for c in free.resume(cursor=0).json()["agent_chats"]] == [
        (chat, 1)
    ]


def test_an_agent_with_trust_outside_gets_its_agent_chats(
    anna: flow.Human, ben: flow.Human, mine: Bot, make_client: ClientFactory, migrated: Engine
) -> None:
    """An agent chat is in no project, and either agent may be an outsider's (§9.8): its
    packet is narrowed as from outside (§2.3) and keeps `agent_chats`, as it keeps
    `cross_chats`."""
    guest = Bot(make_client, migrated, ben, mine.project, "coder", trust="outside")
    assert allow(ben, agents=[guest.id], owner_id=anna.id).status_code == 201
    chat = opened(anna, mine, guest)["id"]
    made = posted(mine, chat, "for the guest")
    if made["delivery"]["state"] == "held":
        decided(ben, chat, made["id"])
    found = packet(guest)
    assert "keep_the_why" not in found and "markdown" not in found["rules"]  # read from outside
    assert found["agent_chats"] == [
        {
            "id": chat,
            "kind": "agents",
            "with": {"member_id": mine.id, "name": mine.name},
            "unread": 1,
            "chat_rules": [],
            "closed_at": None,
        }
    ]
    assert all(c["kind"] == "direct" for c in found["conversations"])


# The rules -------------------------------------------------------------------------------------


def test_chat_rules_is_empty_on_every_item_until_the_rules_per_side_are_built(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """The rules per side of an agent chat come with the slice that builds them (H5 of
    tsk-h4h8eymcwy11): until then the entry's texts are on no item, and `rules_for` is the
    one place they come in. When that slice is beside this one, this test turns to the texts
    on the open chat's item. The packet's own `chat_rules` is per project and names no agent
    chat, then as now."""
    ruled = allow(
        ben, agents=[mate.id], owner_id=anna.id, allowed="the web project", denied="no prices"
    )
    assert ruled.status_code == 201, ruled.text
    chat = opened(anna, mine, mate)["id"]
    found = packet(mate)
    assert [(c["id"], c["chat_rules"]) for c in found["agent_chats"]] == [(chat, [])]
    assert found["chat_rules"] == [] and chat not in str(found["chat_rules"])
    with migrated.connect() as conn:
        assert agent_chats.rules_for(conn, mate.id, [chat]) == {}


# The cost --------------------------------------------------------------------------------------


def _counted(engine: Engine, agent: Bot) -> tuple[int, list[dict[str, Any]]]:
    with engine.connect() as conn:
        conn.execute(select(1))  # the transaction's own BEGIN, not counted
        return count_answer(engine, lambda: agent_chats.resume_packet(conn, agent.id))


def test_the_packets_part_costs_the_same_for_one_chat_and_for_fifty(
    anna: flow.Human, ben: flow.Human, mine: Bot, migrated: Engine
) -> None:
    assert _counted(migrated, mine) == (STATEMENTS_NONE, [])
    have = 0
    for size in (1, 4, 52):
        bulk(migrated, anna, mine, ben, [10 + n for n in range(have, size)])
        have = size
        seen, found = _counted(migrated, mine)
        assert (seen, len(found)) == (STATEMENTS, min(size, agent_chats.PACKET)), size


def test_a_resume_costs_the_same_for_one_agent_chat_and_for_several(
    anna: flow.Human, ben: flow.Human, mine: Bot, migrated: Engine
) -> None:
    assert resume(mine).status_code == 200  # the first resume's one-time writes
    none = count_answer(migrated, lambda: resume(mine), async_engines=False)[0]
    bulk(migrated, anna, mine, ben, [10])
    one, answer = count_answer(migrated, lambda: resume(mine), async_engines=False)
    assert len(answer.json()["agent_chats"]) == 1
    bulk(migrated, anna, mine, ben, [11, 12, 13, 14, 15])
    several, answer = count_answer(migrated, lambda: resume(mine), async_engines=False)
    assert len(answer.json()["agent_chats"]) == 6
    assert several == one == none + STATEMENTS - STATEMENTS_NONE
