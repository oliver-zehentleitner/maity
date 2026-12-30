"""What the hot chat paths cost in statements (card tsk-sb4pc3190w20): a group-chat post, the
cross-chat list and resume packet, the cross-chat routes' access check and the mention count
of the conversation list (a round-thread post: tests/test_jour_fixe_exchange.py). Each count
is pinned: a list's does not grow with its chats, and a post or a check sends no read whose
result it does not use."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from sqlalchemy import Engine, select

from maity_hub import conversation_list, cross_chats
from maity_hub.routes import cross_chats as cross_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_answer, count_statements, listening
from tests.test_cross_chats import create as create_cross
from tests.test_group_chats import BASE, create, say

# What each engine sends beyond the others, for the counts that include a write: SQLite's
# transaction start is a statement of its own (`BEGIN IMMEDIATE`, `db._sqlite_begin_immediate`)
# and PostgreSQL announces an event with `pg_notify` (`events.emit`, at the post and once
# more at its commit) and reads the poster's owner for it; MariaDB sends neither. A count a
# call cannot make the same on all three is pinned for each (`_pinned`); the lists' (below)
# is the same on every engine, after a warm-up query, and so is pinned once.
#
# A group-chat post by its owner, the route's own statements (not the sign-in's). Before the
# card it read the chat's sides for chat_gate.boundary, which uses none: 2 more on each engine.
GROUP_POST = {"sqlite": 31, "postgresql": 33, "mariadb": 30}
# The cross-chat list of a page of n chats, for the owner and for an agent in them: the same
# for every n. Before the card it read each chat's stays twice: 10, 14 and 20 for 1, 3, 6.
CROSS_LIST = dict.fromkeys((1, 3, 6), 9)
# Whether the caller reads a cross chat (the routes' access check, an idempotent replay's),
# and the owner's rename of one, the route's own statements. Before the card the check built
# the whole view (people and projects): 6, and the rename 17.
SEES_CHAT = 2
RENAME = {"sqlite": 13, "postgresql": 12, "mariadb": 12}
# The participant rooms' entries of the conversation list, for 1 and 4 rooms with a mention;
# the count did not change with the card, which reads only the mentions of the messages. The
# same on every engine once the connection has begun its transaction (a warm-up query).
GROUP_ENTRIES = 17


def _pinned(engine: Engine, counts: dict[str, int]) -> int:
    """The count pinned for `engine`'s dialect."""
    return counts[engine.dialect.name]


def _owner(make_client: ClientFactory, engine: Engine) -> flow.Human:
    human = flow.human(make_client, engine)
    flow.project(human)
    return human


def test_a_group_chat_post_reads_no_sides_it_does_not_use(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = _owner(make_client, migrated)
    agents = [flow.agent(make_client, owner) for _ in range(2)]
    room = create(owner, *(a.id for a in agents)).json()
    assert say(owner, room["id"], "first").status_code == 201
    counted = []
    for n in range(2):
        seen, answer = count_answer(
            migrated, lambda n=n: say(owner, room["id"], f"again {n}"), async_engines=False
        )
        assert answer.status_code == 201, answer.text
        counted.append(seen)
    assert counted == [_pinned(migrated, GROUP_POST)] * 2


def _cross(make_client: ClientFactory, engine: Engine, chats: int) -> tuple[Any, list[Any]]:
    owner = _owner(make_client, engine)
    flow.project(owner, "other")
    home = flow.agent(make_client, owner)
    away = flow.agent(make_client, owner, "other")
    made = []
    for i in range(chats):
        created = create_cross(owner, home.id, away.id, title=f"c{i}")
        assert created.status_code == 201, created.text
        made.append(created.json())
    return SimpleNamespace(owner=owner, home=home, away=away), made


def _listed(engine: Engine, reader: str, as_owner: bool, n: int) -> tuple[int, Any]:
    """The statements of the cross-chat list of a page of n, and the list."""
    with engine.connect() as conn:
        conn.execute(select(1))  # the transaction's own BEGIN, not counted
        return count_answer(
            engine,
            lambda: cross_chats.listing(
                conn, reader, as_owner=as_owner, limit=n, cursor=None, bound="b"
            ),
        )


def test_the_cross_chat_list_reads_the_stays_of_a_page_at_once(
    make_client: ClientFactory, migrated: Engine
) -> None:
    people, _ = _cross(make_client, migrated, 6)
    everyone = {people.owner.id, people.home.id, people.away.id}
    for n in CROSS_LIST:
        for reader, as_owner in ((people.owner.id, True), (people.home.id, False)):
            counted, listed = _listed(migrated, reader, as_owner, n)
            assert counted == CROSS_LIST[n], (n, as_owner)
            items = listed["items"]
            assert len(items) == n
            assert all({p["member_id"] for p in i["participants"]} == everyone for i in items)
            assert all(i["access"] == "participant" for i in items)


def test_the_cross_chat_access_check_builds_no_view(
    make_client: ClientFactory, migrated: Engine
) -> None:
    people, [chat] = _cross(make_client, migrated, 1)
    owner: Any = SimpleNamespace(kind="human", human_id=people.owner.id, agent_id=None)
    stranger: Any = SimpleNamespace(kind="human", human_id="hum-nobody", agent_id=None)
    with migrated.connect() as conn:
        conn.execute(select(1))
        seen, sees = count_answer(
            migrated, lambda: cross_routes._sees_chat(conn, chat["id"], owner)
        )
        assert sees is True and seen == SEES_CHAT
        assert cross_routes._sees_chat(conn, chat["id"], stranger) is False
    renamed, answer = count_answer(
        migrated,
        lambda: people.owner.patch(f"/me/cross-chats/{chat['id']}", {"title": "New"}),
        async_engines=False,
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["title"] == "New" and len(answer.json()["participants"]) == 3
    assert renamed == _pinned(migrated, RENAME)


def _sent(engine: Engine, call: Any) -> list[str]:
    """The statements `call` sends, upper-cased."""
    sent: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement.upper())

    with listening(engine, heard):
        call()
    return sent


def test_the_mention_count_costs_the_same_for_more_rooms(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = _owner(make_client, migrated)
    agents = [flow.agent(make_client, owner) for _ in range(2)]
    rooms: list[str] = []

    def entries(conn: Any) -> Any:
        return conversation_list.group_entries(
            conn, conversation_list.memberships(conn, owner.id), False
        )

    def sent_by_entries() -> list[str]:
        with migrated.connect() as conn:
            return _sent(migrated, lambda: entries(conn))

    for size in (1, 4):
        while len(rooms) < size:
            room = create(owner, *(a.id for a in agents)).json()
            said = agents[0].post(
                f"{BASE}/{room['id']}/messages", {"body": f"@{owner.handle} look"}
            )
            assert said.status_code == 201, said.text
            other = agents[1].post(f"{BASE}/{room['id']}/messages", {"body": "no mention"})
            assert other.status_code == 201, other.text
            rooms.append(room["id"])
        with migrated.connect() as conn:
            conn.execute(select(1))  # the transaction's own BEGIN, as in `_listed`: not counted
            assert count_statements(migrated, lambda: entries(conn)) == GROUP_ENTRIES, size
            found = entries(conn)
        assert not [s for s in sent_by_entries() if " LIKE " in s], "a text match"
        assert sorted(e["id"] for e in found) == sorted(rooms)
        assert [(e["unread"], e["mentions_unread"]) for e in found] == [(2, 1)] * size
