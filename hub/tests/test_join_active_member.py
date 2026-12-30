"""`routes.joins._active_member` (docs/api.md §3.1, §3.3): the one read of an agent's active
membership in a project that the join routes make, and the exchange's single read of it under
the project's lock."""

from __future__ import annotations

import re
import traceback
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import tables as t
from maity_hub.routes import joins
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import count_answer, listening

# The read of an agent's active membership by project and agent id, as `_active_member` sends it.
_ACTIVE_AGENT = re.compile(
    r"FROM membership\s+WHERE membership\.project_id = \S+ AND membership\.agent_id = \S+"
    r" AND membership\.active IS",
    re.IGNORECASE,
)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def test_the_active_membership_of_an_agent_in_a_project_or_none(
    owner: flow.Human, migrated: Engine
) -> None:
    pid = project_id(migrated)
    agent = factory.agent(migrated, pid, owner.id)
    with migrated.begin() as conn:
        found = joins._active_member(conn, pid, agent.agent_id)
        assert found is not None and found.id == agent.membership_id
        assert joins._active_member(conn, "prj-elsewhere", agent.agent_id) is None
        assert joins._active_member(conn, pid, "agt-nobody") is None
        conn.execute(
            update(t.membership).where(t.membership.c.id == agent.membership_id).values(active=None)
        )
        assert joins._active_member(conn, pid, agent.agent_id) is None


def test_a_profile_that_does_not_exist_yet_asks_nothing(
    owner: flow.Human, migrated: Engine
) -> None:
    """A pickup's new profile has no id before the exchange makes it: no statement."""
    pid = project_id(migrated)
    with migrated.begin() as conn:
        sent, found = count_answer(migrated, lambda: joins._active_member(conn, pid, None))
    assert (sent, found) == (0, None)


def _member_reads_in_consume(engine: Engine, call: Any) -> tuple[int, Any]:
    """How many reads of the agent's active membership `_consume` sends during `call`."""
    seen = [0]

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if not _ACTIVE_AGENT.search(statement):
            return
        if any(frame.name == "_consume" for frame in traceback.extract_stack()):
            seen[0] += 1

    with listening(engine, heard):
        answer = call()
    return seen[0], answer


@pytest.mark.parametrize("kind", ["first_join", "new_instance"])
def test_the_exchange_reads_the_agents_membership_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, kind: str
) -> None:
    """The creator's re-check and the exchange's own choice (add an instance, or make the
    membership) take the same read, under the same lock: one statement, not two."""
    if kind == "first_join":
        created = flow.join(owner, "maity")
    else:
        agent = flow.agent(make_client, owner)
        room = owner.patch(
            f"/projects/maintainer/maity/members/{agent.id}", {"team": {"max_instances": 2}}
        )
        assert room.status_code == 200, room.text
        created = flow.join(owner, "maity", agent={"id": agent.id}, new_instance=True)
    reads, answer = _member_reads_in_consume(
        migrated, lambda: flow.exchange(make_client(), created)
    )
    assert answer.status_code == 201, answer.text
    assert reads == 1
