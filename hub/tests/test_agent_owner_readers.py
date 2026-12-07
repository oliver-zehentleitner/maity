"""The one reader of an agent's owner, in its four forms (`agent_owners`, tsk-k99tjt34dzhd;
hub/context/foreign-agent.md 2caafd17). Each form answers an agent alike: its profile's owner,
the profile deleted or not. They differ, on purpose, where the callers they replace differed: a
human row, an id that names no profile, and None. Each answer and statement count is pinned
here."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import Engine, update
from sqlalchemy.exc import NoResultFound

from maity_hub import agent_owners, clock
from maity_hub import tables as t
from tests import factory
from tests.statements import count_statements

UNKNOWN = "agt-nobody000000"


class World(SimpleNamespace):
    owner: str
    other: str  # an outsider: owns an agent in the project, holds no membership
    live: str  # an agent of `owner`
    deleted: str  # a deleted agent profile of `owner`
    outside: str  # an agent of `other`
    human_row: SimpleNamespace  # the owner's own membership row
    live_row: SimpleNamespace
    deleted_row: SimpleNamespace
    unknown_row: SimpleNamespace  # an agent row whose profile does not exist


@pytest.fixture
def world(migrated: Engine) -> World:
    project_id = factory.project(migrated, "owners")
    owner = factory.human(migrated, "owner-reader")
    other = factory.human(migrated, "outside-reader")
    factory.membership(migrated, project_id, "owner", human_id=owner)
    live = factory.agent(migrated, project_id, owner).agent_id
    deleted = factory.agent(migrated, project_id, owner).agent_id
    outside = factory.agent(migrated, project_id, other).agent_id
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == deleted)
            .values(deleted_at=clock.now(), live=None)
        )
    return World(
        owner=owner, other=other, live=live, deleted=deleted, outside=outside,
        human_row=SimpleNamespace(agent_id=None, human_id=owner),
        live_row=SimpleNamespace(agent_id=live, human_id=None),
        deleted_row=SimpleNamespace(agent_id=deleted, human_id=None),
        unknown_row=SimpleNamespace(agent_id=UNKNOWN, human_id=None),
    )  # fmt: skip


def test_owner_of_answers_an_agent_s_owner_and_none_otherwise(
    migrated: Engine, world: World
) -> None:
    """(a) live, (c) deleted, (d) an outsider's agent: the owner. (b) a human row (its
    `agent_id`), (e) an unknown id, None: None, which `claim_requests` and `memory` keep."""
    with migrated.connect() as conn:
        assert agent_owners.owner_of(conn, world.live) == world.owner
        assert agent_owners.owner_of(conn, world.deleted) == world.owner
        assert agent_owners.owner_of(conn, world.outside) == world.other
        assert agent_owners.owner_of(conn, world.human_row.agent_id) is None
        assert agent_owners.owner_of(conn, UNKNOWN) is None
        assert agent_owners.owner_of(conn, None) is None


def test_owners_of_answers_many_in_one_read(migrated: Engine, world: World) -> None:
    """The same for many ids, an unknown one left out, in one statement; none for no ids."""
    ids = [world.live, world.deleted, world.outside, UNKNOWN]
    with migrated.connect() as conn:
        assert agent_owners.owners_of(conn, ids) == {
            world.live: world.owner,
            world.deleted: world.owner,
            world.outside: world.other,
        }
        assert agent_owners.owners_of(conn, []) == {}
        assert count_statements(migrated, lambda: agent_owners.owners_of(conn, ids)) == 1
        assert count_statements(migrated, lambda: agent_owners.owners_of(conn, [])) == 0


def test_require_owner_raises_where_its_callers_raised(migrated: Engine, world: World) -> None:
    """(a), (c), (d): the owner. (b) a human row, (e) an unknown id, None: `NoResultFound`, as
    the old `agent_owners.owner_of(row)`, `group_chats._owner_of` and `preferences._owner_of`
    raised; no caller reaches it today, and none of them decides on a missing owner."""
    with migrated.connect() as conn:
        assert agent_owners.require_owner(conn, world.live) == world.owner
        assert agent_owners.require_owner(conn, world.deleted) == world.owner
        assert agent_owners.require_owner(conn, world.outside) == world.other
        for missing in (world.human_row.agent_id, UNKNOWN, None):
            with pytest.raises(NoResultFound):
                agent_owners.require_owner(conn, missing)


def test_human_behind_is_a_human_itself_and_an_agent_s_owner(
    migrated: Engine, world: World
) -> None:
    """(b) a human row: that human ("for a human boss, that human", §6.2), with no statement.
    (a), (c), (d): the owner. (e) an agent row whose profile is unknown: None, the old
    `cross_owner.owner_of`'s answer that `same_side` reads as another owner."""
    with migrated.connect() as conn:
        assert agent_owners.human_behind(conn, world.human_row) == world.owner
        assert agent_owners.human_behind(conn, world.live_row) == world.owner
        assert agent_owners.human_behind(conn, world.deleted_row) == world.owner
        outside_row = SimpleNamespace(agent_id=world.outside, human_id=None)
        assert agent_owners.human_behind(conn, outside_row) == world.other
        assert agent_owners.human_behind(conn, world.unknown_row) is None
        assert (
            count_statements(migrated, lambda: agent_owners.human_behind(conn, world.human_row))
            == 0
        )
        assert (
            count_statements(migrated, lambda: agent_owners.human_behind(conn, world.live_row)) == 1
        )


def test_one_statement_for_an_agent_and_none_without_an_id(migrated: Engine, world: World) -> None:
    """`owner_of` and `require_owner` read once for an agent. `owner_of` reads nothing for
    None (a human row's `agent_id`, a join for a new agent): the old `memory.owner_of` and
    `outsiders.still_holds` read `WHERE id IS NULL` there, one statement more. `require_owner`
    still asks, to raise as its callers did."""
    with migrated.connect() as conn:
        agent_owners.owner_of(conn, world.deleted)  # the transaction's own BEGIN, not counted
        assert count_statements(migrated, lambda: agent_owners.owner_of(conn, world.live)) == 1
        assert count_statements(migrated, lambda: agent_owners.owner_of(conn, None)) == 0
        assert count_statements(migrated, lambda: agent_owners.require_owner(conn, world.live)) == 1
