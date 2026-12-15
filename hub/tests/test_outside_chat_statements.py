"""The statements of the three readers of a human's outside chats (`outside_chat.owner_marks`,
`unread_by_project`, `entries`) do not grow with the chats: one grouped read of the marks,
the unread counts and the last messages serves all of them (tsk-cegwjfz94y97). Before it they
read a mark, a count and a last message per agent, on every bell read and conversation list."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, outside_chat
from maity_hub import tables as t
from tests import factory
from tests.statements import count_statements

SIZES = (1, 3, 10)
# The statements each reader sends, the same for every size: the agents with their marks, then
# for `unread_by_project` the counts, for `entries` the counts, the last messages, the people,
# the owner and the meat-proxy fields (two). On the code before, for 1, 3 and 10 chats:
# `owner_marks` 2, 4, 11; `unread_by_project` 3, 7, 21; `entries` 8, 14, 35.
EXPECTED = {"owner_marks": 1, "unread_by_project": 2, "entries": 7}


def _human_with(engine: Engine, n: int) -> str:
    """A human with `n` agents of trust `outside`, over two projects it is no member of, each
    chat with a message of the agent and of the owner and a mark between them."""
    human = factory.human(engine, f"oc-count-{n}")
    projects = [factory.project(engine, f"oc-count-{n}-{i}") for i in range(2)]
    for i in range(n):
        project = projects[i % 2]
        made = factory.agent(engine, project, human, trust="outside", role="coder")
        with engine.begin() as conn:
            seqs = []
            for by, who in ((made.membership_id, None), (None, human), (made.membership_id, None)):
                key = conn.execute(
                    insert(t.event).values(
                        project_id=project,
                        kind="message",
                        at=clock.now(),
                        actor_membership=by,
                        actor_human_id=who,
                        audience=[f"member:{made.agent_id}", f"member:{human}"],
                        conversation_id=made.agent_id,
                        payload={"type": "chat", "body": "hello"},
                        redacted=False,
                    )
                ).inserted_primary_key
                assert key is not None
                seqs.append(int(key[0]))
            conn.execute(
                insert(t.conversation_read).values(
                    reader=made.membership_id, conversation_id=made.agent_id, last_seq=seqs[1]
                )
            )
    return human


@pytest.mark.parametrize("reader", sorted(EXPECTED))
def test_each_reader_sends_the_same_statements_for_1_3_and_10_chats(
    migrated: Engine, reader: str
) -> None:
    call = getattr(outside_chat, reader)
    counted: dict[int, int] = {}
    for n in SIZES:
        human = _human_with(migrated, n)
        with migrated.connect() as conn:
            conn.execute(select(1))  # the transaction's own BEGIN, not counted
            found: Any = None

            def run(human: str = human, conn: Any = conn) -> None:
                nonlocal found
                found = call(conn, human)

            counted[n] = count_statements(migrated, run)
        assert len(found) == (n if reader != "unread_by_project" else min(n, 2))
    assert counted == dict.fromkeys(SIZES, EXPECTED[reader])
