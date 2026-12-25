"""The one reader of an agent's owner, in its six forms (`agent_owners`, tsk-k99tjt34dzhd and
tsk-9tj3p6ca30m6; hub/context/foreign-agent.md 2caafd17). Each form answers an agent alike: its
profile's owner, the profile deleted or not. They differ, on purpose, where the callers they
replace differed: a human row, an id that names no profile, and None. Each answer and statement
count is pinned here."""

from __future__ import annotations

import subprocess
import sys
from functools import partial
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import Engine, update
from sqlalchemy.exc import NoResultFound

from maity_hub import (
    access,
    agent_owners,
    availability,
    chat_request,
    chat_rules,
    clock,
    commitment,
    group_chats,
    instances,
    moderation,
    placements,
    reports,
    takeovers,
)
from maity_hub import tables as t
from maity_hub.jourfixe import rounds
from maity_hub.routes import placements as placement_routes
from maity_hub.routes import project_limits, requests
from tests import factory
from tests.statements import count_statements

UNKNOWN = "agt-nobody000000"
MISSING_MEMBER = 987654321  # a membership id that names nothing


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
    project_id: str
    human_member: int  # the owner's membership id
    live_member: int
    deleted_member: int
    outside_member: int


@pytest.fixture
def world(migrated: Engine) -> World:
    project_id = factory.project(migrated, "owners")
    owner = factory.human(migrated, "owner-reader")
    other = factory.human(migrated, "outside-reader")
    human_member = factory.membership(migrated, project_id, "owner", human_id=owner)
    live_agent = factory.agent(migrated, project_id, owner)
    deleted_agent = factory.agent(migrated, project_id, owner)
    outside_agent = factory.agent(migrated, project_id, other)
    live, deleted = live_agent.agent_id, deleted_agent.agent_id
    outside = outside_agent.agent_id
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
        project_id=project_id, human_member=human_member,
        live_member=live_agent.membership_id, deleted_member=deleted_agent.membership_id,
        outside_member=outside_agent.membership_id,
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


def test_owners_of_reads_500_ids_in_one_statement_and_501_in_two(
    migrated: Engine, world: World
) -> None:
    """The batch the chat gate and `chat_request` read (the held message's audience, a chat's
    stays) is chunked by design, to stay under the engines' bind-parameter limits: one
    statement up to 500 distinct ids, then one per 500, with the same answer. The former
    `chat_gate.owners_of` sent one statement for any number (tsk-9tj3p6ca30m6)."""
    filler = [f"agt-filler{n:06d}" for n in range(498)]
    five_hundred = [world.live, world.outside, *filler]
    five_hundred_one = [*five_hundred, world.deleted]
    assert len(set(five_hundred)) == 500 and len(set(five_hundred_one)) == 501
    with migrated.connect() as conn:
        agent_owners.owner_of(conn, world.live)  # the transaction's own BEGIN, not counted
        read = partial(agent_owners.owners_of, conn)
        assert count_statements(migrated, partial(read, five_hundred)) == 1
        assert count_statements(migrated, partial(read, five_hundred_one)) == 2
        assert read(five_hundred_one) == {
            world.live: world.owner,
            world.outside: world.other,
            world.deleted: world.owner,
        }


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


# --- the two added forms (tsk-9tj3p6ca30m6) ----------------------------------------------------


def test_owner_behind_decides_by_the_prefix(migrated: Engine, world: World) -> None:
    """An `agt-` id: its owner (deleted profile included), None when it names no profile. Any
    other id is itself, unchecked and with no statement: a human's, and an `org-` id too, as
    `moderation.owner_account` gave. None: None."""
    with migrated.connect() as conn:
        agent_owners.owner_of(conn, world.live)  # the transaction's own BEGIN, not counted
        assert agent_owners.owner_behind(conn, world.live) == world.owner
        assert agent_owners.owner_behind(conn, world.deleted) == world.owner
        assert agent_owners.owner_behind(conn, world.outside) == world.other
        assert agent_owners.owner_behind(conn, UNKNOWN) is None
        assert agent_owners.owner_behind(conn, world.owner) == world.owner
        assert agent_owners.owner_behind(conn, "org-nobody000000") == "org-nobody000000"
        assert agent_owners.owner_behind(conn, None) is None
        count = partial(count_statements, migrated)
        assert count(lambda: agent_owners.owner_behind(conn, world.live)) == 1
        assert count(lambda: agent_owners.owner_behind(conn, world.owner)) == 0
        assert count(lambda: agent_owners.owner_behind(conn, "org-nobody000000")) == 0
        assert count(lambda: agent_owners.owner_behind(conn, None)) == 0


def test_owner_of_membership_is_the_row_rule_and_raises_for_no_membership(
    migrated: Engine, world: World
) -> None:
    """A human membership: its human. An agent's: its owner, deleted profile included. One
    statement each. A membership id that names nothing raises `NoResultFound`, as
    `takeovers._owner`'s `.one()` did."""
    with migrated.connect() as conn:
        agent_owners.owner_of(conn, world.live)  # the transaction's own BEGIN, not counted
        assert agent_owners.owner_of_membership(conn, world.human_member) == world.owner
        assert agent_owners.owner_of_membership(conn, world.live_member) == world.owner
        assert agent_owners.owner_of_membership(conn, world.deleted_member) == world.owner
        assert agent_owners.owner_of_membership(conn, world.outside_member) == world.other
        with pytest.raises(NoResultFound):
            agent_owners.owner_of_membership(conn, MISSING_MEMBER)
        of = partial(agent_owners.owner_of_membership, conn)
        assert count_statements(migrated, partial(of, world.human_member)) == 1
        assert count_statements(migrated, partial(of, world.live_member)) == 1


# --- the same-owner sites moved onto the forms keep their answer for a missing profile ----------


def test_the_strict_sites_still_raise_no_result_found(migrated: Engine, world: World) -> None:
    """`reports.account_of`: an agent caller with no profile raises, never a report against
    no account. `placements.profile_owner_of` (left on its own one-statement join, which
    `require_owner` would make two): a human's membership and one that is gone raise.
    `routes/placements._callers_human` and `routes/project_limits._owner_of_caller`:
    an agent caller with no profile raises. Each is a 500 on its route, as before."""
    agent_caller = cast(Any, SimpleNamespace(kind="agent", principal_id=UNKNOWN, human_id=None))
    with migrated.connect() as conn:
        with pytest.raises(NoResultFound):
            reports.account_of(conn, agent_caller)
        for member in (world.human_member, MISSING_MEMBER):
            with pytest.raises(NoResultFound):
                placements.profile_owner_of(conn, {"membership_id": member})
        assert placements.profile_owner_of(conn, {"membership_id": world.live_member}) == (
            world.owner
        )
        with pytest.raises(NoResultFound):
            placement_routes._callers_human(conn, agent_caller)
        with pytest.raises(NoResultFound):
            project_limits._owner_of_caller(conn, agent_caller)


def test_takeovers_compare_sides_and_raise_for_a_member_that_is_gone(
    migrated: Engine, world: World
) -> None:
    """`is_cross_owner`: an agent and its owner are one side, another owner's agent is not;
    a membership id that names nothing raises instead of comparing None. `_same_owner`: an
    agent of the caller's owner passes, another owner's does not, and an unknown caller owns
    nothing (None)."""
    row = SimpleNamespace(from_member=world.live_member, to_member=world.human_member)
    with migrated.connect() as conn:
        assert not takeovers.is_cross_owner(conn, world.live_member, world.human_member, None)
        assert takeovers.is_cross_owner(
            conn, world.live_member, world.human_member, world.outside_member
        )
        with pytest.raises(NoResultFound):
            takeovers.is_cross_owner(conn, world.live_member, MISSING_MEMBER, None)
        assert takeovers._same_owner(
            conn, world.deleted, SimpleNamespace(**vars(row), requested_by=None)
        )
        theirs = SimpleNamespace(**vars(row), requested_by=world.outside_member)
        assert not takeovers._same_owner(conn, world.live, theirs)
        assert not takeovers._same_owner(
            conn, UNKNOWN, SimpleNamespace(**vars(row), requested_by=None)
        )


def test_the_chat_gate_and_moderation_keep_their_missing_profile_answers(
    migrated: Engine, world: World
) -> None:
    """The chat gate indexes its batch: an agent with no profile is a `KeyError`
    (`chat_request.note_held`, as `chat_gate.owners_of` left it out before). `chat_rules`
    gives no items for it. The moderation's `account_of` reads a profile report naming an
    unknown agent as no account, and an `org-` author as no account (no human row)."""
    with migrated.connect() as conn:
        with pytest.raises(KeyError):
            chat_request.note_held(
                conn, world.project_id, 1, "notice", (world.owner, "human"), world.owner, [UNKNOWN]
            )
        assert chat_rules.packet(conn, UNKNOWN, world.project_id) == []
        assert chat_rules.for_chat(conn, UNKNOWN, "cnv-nobody000000") == []
        profile = SimpleNamespace(target_type="profile", target_id=UNKNOWN, snapshot=None)
        assert moderation.account_of(conn, profile) is None
        assert (
            moderation.account_of(
                conn, SimpleNamespace(target_type="profile", target_id=world.live, snapshot=None)
            )
            == world.owner
        )
        by_org = SimpleNamespace(
            target_type="card",
            target_id="tsk-nobody000000",
            project_id=world.project_id,
            snapshot={"author": {"id": "org-nobody000000"}},
        )
        assert agent_owners.owner_behind(conn, "org-nobody000000") == "org-nobody000000"
        assert moderation.account_of(conn, by_org) is None


# --- the remaining reads moved onto the forms keep their answer (tsk-9tj3p6ca30m6, 2 of 2) -----


def test_the_remaining_strict_reads_still_raise_no_result_found(
    migrated: Engine, world: World
) -> None:
    """The strict reads now on `require_owner` raise for an agent id that names no profile,
    as their `scalar_one()` did: `availability._owner_member`, `instances.max_instances_limit`,
    `routes/requests` `_refuse_outside_ask`, `file_personal` and `file_hub_notice`. Each read
    comes first, so nothing else is needed of the arguments, except in
    `instances.max_instances_limit`, which reads the project (`t.project`) before
    `require_owner`: `unknown.project_id` names a real project for that."""
    unknown = SimpleNamespace(agent_id=UNKNOWN, project_id=world.project_id, max_instances=None)
    nothing = cast(Any, None)
    with migrated.connect() as conn:
        live = SimpleNamespace(agent_id=world.live, project_id=world.project_id)
        assert availability._owner_member(conn, live) == world.owner
        with pytest.raises(NoResultFound):
            availability._owner_member(conn, unknown)
        with pytest.raises(NoResultFound):
            instances.max_instances_limit(conn, unknown)
        with pytest.raises(NoResultFound):
            requests._refuse_outside_ask(conn, cast(Any, SimpleNamespace(row=unknown)), nothing)
        with pytest.raises(NoResultFound):
            requests.file_personal(conn, nothing, nothing, UNKNOWN, "info", "title", "summary")
        with pytest.raises(NoResultFound):
            requests.file_hub_notice(conn, world.project_id, None, UNKNOWN, "title", "summary")


def test_the_remaining_reads_keep_their_answer_for_an_unknown_agent(
    migrated: Engine, world: World
) -> None:
    """An id from user input that names no profile: `access.owns_agent` and
    `instances.owns_agent` say no; `commitment.audience` names the admins alone;
    `routes/placements._lock_named_profile` reads once and takes no lock. The batch reads
    leave it out as before: `group_chats.observers` indexes its owners (`KeyError`), the jour
    fixe circle reads it as nobody's (`.get`), with no statement for no agents."""
    human = cast(Any, SimpleNamespace(kind="human", human_id=world.owner, principal_id=world.owner))
    with migrated.connect() as conn:
        agent_owners.owner_of(conn, world.live)  # the transaction's own BEGIN, not counted
        assert access.owns_agent(conn, human, world.live)
        assert not access.owns_agent(conn, human, UNKNOWN)
        assert instances.owns_agent(conn, human, world.live_row)
        assert not instances.owns_agent(conn, human, world.unknown_row)
        assert commitment.audience(conn, world.project_id, world.live) == [
            f"member:{world.owner}",
            "trust:admin",
        ]
        assert commitment.audience(conn, world.project_id, UNKNOWN) == ["trust:admin"]
        lock = partial(placement_routes._lock_named_profile, conn, human)
        unknown_body = cast(Any, SimpleNamespace(agent=SimpleNamespace(id=UNKNOWN, handle=None)))
        live_body = cast(Any, SimpleNamespace(agent=SimpleNamespace(id=world.live, handle=None)))
        assert count_statements(migrated, partial(lock, unknown_body)) == 1
        assert count_statements(migrated, partial(lock, live_body)) == 2
        stay = SimpleNamespace(agent_id=UNKNOWN, trust="member", human_id=None)
        with pytest.raises(KeyError):
            group_chats.observers(conn, [stay])
        circle = SimpleNamespace(circle="owner", circle_owner=world.owner)
        members = [
            SimpleNamespace(id=1, agent_id=None, human_id=world.owner),
            SimpleNamespace(id=2, agent_id=world.live, human_id=None),
            SimpleNamespace(id=3, agent_id=UNKNOWN, human_id=None),
            SimpleNamespace(id=4, agent_id=world.outside, human_id=None),
        ]
        assert rounds._in_circle(conn, circle, members) == {1, 2}
        humans_only = [members[0]]
        assert count_statements(migrated, lambda: rounds._in_circle(conn, circle, humans_only)) == 0


# The modules this card moved onto `agent_owners`, and `deps`, the first import that cycled
# while `placements` had a module-level import too (hence its import in the function, as in
# `access`). Each is imported first in a fresh interpreter, so a cycle that only one order
# trips shows. `event_views` holds the reader `views` had (`_standing_of`), and since the split
# of `views` (tsk-mdjps8xhj7qv) imports `agent_owners` at its top; the other five modules of
# that split are here for the same first import, `member_views` being the one `agent_owners`
# reaches through `isolation`.
TOP_LEVEL_IMPORTERS = (
    "maity_hub.access",
    "maity_hub.availability",
    "maity_hub.avatars",
    "maity_hub.commitment",
    "maity_hub.conversation_list",
    "maity_hub.environment",
    "maity_hub.group_chats",
    "maity_hub.instances",
    "maity_hub.jourfixe.rounds",
    "maity_hub.maintenance",
    "maity_hub.merged",
    "maity_hub.not_listening",
    "maity_hub.event_views",
    "maity_hub.member_views",
    "maity_hub.task_views",
    "maity_hub.project_views",
    "maity_hub.principals",
    "maity_hub.deleted_accounts",
    "maity_hub.routes.agents",
    "maity_hub.routes.events",
    "maity_hub.routes.members",
    "maity_hub.routes.requests",
    "maity_hub.chat_gate",
    "maity_hub.chat_request",
    "maity_hub.chat_rules",
    "maity_hub.moderation",
    "maity_hub.reports",
    "maity_hub.takeovers",
    "maity_hub.jourfixe.series",
    "maity_hub.jourfixe.moderators",
    "maity_hub.jourfixe.circle",
    "maity_hub.routes.placements",
    "maity_hub.routes.project_limits",
    "maity_hub.routes.joins",
    "maity_hub.placements",
    "maity_hub.deps",
)


@pytest.mark.parametrize("module", TOP_LEVEL_IMPORTERS)
def test_each_module_imports_first_without_a_cycle(module: str) -> None:
    done = subprocess.run(
        [sys.executable, "-c", f"import {module}"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
