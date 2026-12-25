"""Pins for the small copies in the hub's routes (tsk-63b6qqk1q9vb), written against the code
before they were folded, so the clean-up keeps each site's answer.

- "The caller owns this agent profile": the join's `takes_over` and named agent, the profile
  owner's team rulebook (`instances.owns_agent`), the jour fixe's owner circle, and the two
  checks of an outsider's own agent in `routes/members` (one of them with its bridge check).
  Each for the owner, another human and an id that names no profile.
- `routes/projects._apply_policy`: the three integer fields, refused as a bool, a non-integer,
  below and above their range with their own codes, and the `own_agents` path's answer with
  and without another field that reads the project's row.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import agent_owners, clock, instances, policy
from maity_hub import tables as t
from maity_hub.errors import ApiError
from maity_hub.jourfixe import circle
from maity_hub.routes import joins, members
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import count_statements

UNKNOWN = "agt-nobody000000"


class World(SimpleNamespace):
    owner: str
    other: str
    live: str  # an agent of `owner`
    deleted: str  # a deleted agent profile of `owner`
    theirs: str  # an agent of `other`


@pytest.fixture
def world(migrated: Engine) -> World:
    project_id = factory.project(migrated, "copies")
    owner = factory.human(migrated, "copy-owner")
    other = factory.human(migrated, "copy-other")
    live = factory.agent(migrated, project_id, owner).agent_id
    deleted = factory.agent(migrated, project_id, owner).agent_id
    theirs = factory.agent(migrated, project_id, other).agent_id
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == deleted)
            .values(deleted_at=clock.now(), live=None)
        )
    return World(owner=owner, other=other, live=live, deleted=deleted, theirs=theirs)


def _human(human_id: str | None, bridge: Any = None) -> Any:
    return cast(
        Any, SimpleNamespace(kind="human", human_id=human_id, principal_id=human_id, bridge=bridge)
    )


# --- the caller owns this agent profile -------------------------------------------------------


def test_joins_owns_answers_the_owner_alone(migrated: Engine, world: World) -> None:
    """An outsider's `takes_over` (formerly `joins._owns(conn, agent, owner)`, now
    `agent_owners.owns(conn, owner, agent)` at that site): the owner of the profile, deleted
    or not; another human and an unknown id are not. One statement each; none for a None."""

    def owns(agent_id: str, owner_id: str) -> bool:
        return agent_owners.owns(conn, owner_id, agent_id)

    with migrated.connect() as conn:
        assert owns(world.live, world.owner)
        assert owns(world.deleted, world.owner)
        assert not owns(world.live, world.other)
        assert not owns(world.theirs, world.owner)
        assert not owns(UNKNOWN, world.owner)
        assert count_statements(migrated, lambda: owns(world.live, world.owner)) == 1
        assert not agent_owners.owns(conn, None, world.live)
        assert not agent_owners.owns(conn, world.owner, None)
        assert count_statements(migrated, lambda: agent_owners.owns(conn, None, world.live)) == 0


def _named(agent_id: str) -> Any:
    return cast(Any, SimpleNamespace(id=agent_id, handle=None, display_name=None))


def _refusal(conn: Any, agent_id: str, owner_id: str, member_rule: bool) -> tuple[Any, ...]:
    with pytest.raises(ApiError) as refused:
        joins._agent_for_join(conn, _named(agent_id), owner_id, member_rule)
    error = refused.value
    return error.status, error.code, error.details


def test_a_join_names_only_an_agent_of_its_own(migrated: Engine, world: World) -> None:
    """`joins._agent_for_join` with an id: the owner's live agent passes; another human's
    agent and an unknown id are `not_yours`, or `member_join_limit` on `agent` under the
    member rule; the owner's deleted profile passes the owner check and is then `not_found`
    (`live_profile`)."""
    with migrated.begin() as conn:
        assert joins._agent_for_join(conn, _named(world.live), world.owner) == world.live
        for agent_id, owner_id in ((world.theirs, world.owner), (UNKNOWN, world.owner)):
            assert _refusal(conn, agent_id, owner_id, False) == (
                400,
                "invalid",
                {"fields": {"agent.id": "not_yours"}},
            )
            assert _refusal(conn, agent_id, owner_id, True) == (
                403,
                "forbidden",
                {"reason": "member_join_limit", "field": "agent"},
            )
        assert _refusal(conn, world.deleted, world.owner, False)[:2] == (404, "not_found")
        assert _refusal(conn, world.live, world.other, False)[2] == {
            "fields": {"agent.id": "not_yours"}
        }


def test_instances_owns_agent(migrated: Engine, world: World) -> None:
    """The profile owner's team rulebook and the other `instances.owns_agent` callers: a human
    who owns the profile, deleted or not; not another human, an unknown profile, a human's
    own row, or an agent caller."""
    row = SimpleNamespace
    with migrated.connect() as conn:
        assert instances.owns_agent(conn, _human(world.owner), row(agent_id=world.live))
        assert instances.owns_agent(conn, _human(world.owner), row(agent_id=world.deleted))
        assert not instances.owns_agent(conn, _human(world.other), row(agent_id=world.live))
        assert not instances.owns_agent(conn, _human(world.owner), row(agent_id=UNKNOWN))
        assert not instances.owns_agent(conn, _human(world.owner), row(agent_id=None))
        agent = cast(Any, SimpleNamespace(kind="agent", human_id=None, principal_id=world.live))
        assert not instances.owns_agent(conn, agent, row(agent_id=world.live))
        assert (
            count_statements(
                migrated,
                lambda: instances.owns_agent(conn, _human(world.owner), row(agent_id=world.live)),
            )
            == 1
        )


def _round(owner: str | None) -> Any:
    config = {"circle": "owner", "circle_owner": owner} if owner else {"circle": "all"}
    return SimpleNamespace(config=config, moderator=None, series_id=None)


def test_the_owner_circle_reads_the_owner_s_agents(migrated: Engine, world: World) -> None:
    """A round of an owner's series (`circle.reads`, `circle.reads_member`): the circle owner's
    agents read it, deleted profile included; another human's agent and an unknown one do
    not; any other circle is read by all."""
    rnd = _round(world.owner)

    def caller(kind: str, principal_id: str) -> SimpleNamespace:
        """A caller as `access.Membership` carries it: `reads` reads its row."""
        agent_id, human_id = (principal_id, None) if kind == "agent" else (None, principal_id)
        row = SimpleNamespace(agent_id=agent_id, human_id=human_id, id=0)
        return SimpleNamespace(kind=kind, principal_id=principal_id, id=0, row=row)

    def reads(agent_id: str) -> bool:
        return circle.reads(conn, rnd, caller("agent", agent_id))

    def reads_member(agent_id: str) -> bool:
        return circle.reads_member(conn, rnd, SimpleNamespace(agent_id=agent_id, human_id=None))

    with migrated.connect() as conn:
        for check in (reads, reads_member):
            assert check(world.live) and check(world.deleted)
            assert not check(world.theirs)
            assert not check(UNKNOWN)
        assert circle.reads(conn, _round(None), caller("agent", UNKNOWN))
        assert not circle.reads(conn, rnd, caller("human", world.other))


def test_members_owner_from_outside_keeps_its_bridge_check(migrated: Engine, world: World) -> None:
    """`members._owner_from_outside`: the human who owns an agent with trust `outside`, on no
    bridge. Not another human, not an unknown profile, not a row of another trust, not a
    caller on a bridge (even the owner), not a human caller with no id; no statement where
    the trust or the caller already says no."""
    outside = SimpleNamespace(trust="outside", agent_id=world.live)
    with migrated.connect() as conn:
        owns = members._owner_from_outside
        assert owns(conn, outside, _human(world.owner))
        assert owns(
            conn, SimpleNamespace(trust="outside", agent_id=world.deleted), _human(world.owner)
        )
        assert not owns(conn, outside, _human(world.other))
        assert not owns(
            conn, SimpleNamespace(trust="outside", agent_id=UNKNOWN), _human(world.owner)
        )
        assert not owns(
            conn, SimpleNamespace(trust="member", agent_id=world.live), _human(world.owner)
        )
        assert not owns(conn, SimpleNamespace(trust="outside", agent_id=None), _human(world.owner))
        bridged = _human(world.owner, bridge=SimpleNamespace(bridge_id="brg-x"))
        assert not owns(conn, outside, bridged)  # the bridge check
        assert not owns(conn, outside, _human(None))
        assert count_statements(migrated, lambda: owns(conn, outside, bridged)) == 0
        assert count_statements(migrated, lambda: owns(conn, outside, _human(world.owner))) == 1


def test_members_owns_outside(migrated: Engine, world: World) -> None:
    """`members._owns_outside`: the human who owns an agent member with trust `outside`; not
    another human, an unknown profile, or a row of another trust."""
    with migrated.connect() as conn:
        owns = members._owns_outside
        outside = SimpleNamespace(trust="outside", agent_id=world.live)
        assert owns(conn, _human(world.owner), outside)
        assert not owns(conn, _human(world.other), outside)
        assert not owns(
            conn, _human(world.owner), SimpleNamespace(trust="outside", agent_id=UNKNOWN)
        )
        assert not owns(
            conn, _human(world.owner), SimpleNamespace(trust="member", agent_id=world.live)
        )


# --- routes/projects._apply_policy ------------------------------------------------------------

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _set(who: flow.Human, **values: Any) -> Any:
    return who.patch(PROJECT, {"policy": values, "reason": "pins"})


def _fields(response: Any) -> dict[str, Any]:
    assert response.status_code == 400, response.text
    fields: dict[str, Any] = response.json()["error"]["details"]["fields"]
    return fields


INTEGER_FIELDS = (
    # field, lowest, highest, whether null is taken (no cap)
    ("own_approvals", 1, policy.OWN_APPROVALS_MAX, False),
    ("head_approvals", 0, policy.HEAD_APPROVALS_MAX, False),  # 0 is off, taken (§6.1)
    ("outside_claims_max", 1, policy.OUTSIDE_CLAIMS_MAX_MAX, True),
    (
        "outside_claim_requests_open_max",
        policy.OUTSIDE_CLAIM_REQUESTS_OPEN_MIN,
        policy.OUTSIDE_CLAIM_REQUESTS_OPEN_MAX,
        False,
    ),
)


@pytest.mark.parametrize(("name", "low", "high", "nullable"), INTEGER_FIELDS)
def test_the_integer_fields_refuse_alike(
    owner: flow.Human, name: str, low: int, high: int, nullable: bool
) -> None:
    """A bool, a non-integer, one below and one above the range: `out_of_range`, named plain.
    Both ends of the range are taken; null only by `outside_claims_max`."""
    wrongs: tuple[Any, ...] = (True, False, "2", 1.5, [], low - 1, high + 1)
    for wrong in wrongs:
        assert _fields(_set(owner, **{name: wrong})) == {name: "out_of_range"}, wrong
    for good in (low, high):
        done = _set(owner, **{name: good})
        assert done.status_code == 200, done.text
        assert done.json()["policy"][name] == good
    if nullable:
        done = _set(owner, **{name: None})
        assert done.status_code == 200 and done.json()["policy"][name] is None
    else:
        assert _fields(_set(owner, **{name: None})) == {name: "out_of_range"}


def _member(make_client: ClientFactory, engine: Engine, handle: str) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    with engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(engine, project_id, "coder", trust="member", human_id=human.id)
    return human


@pytest.mark.parametrize("with_row_field", [False, True])
def test_own_agents_answers_alike_with_or_without_a_row_field(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, with_row_field: bool
) -> None:
    """`own_agents` alone, and beside `member_agents_max` (a field that reads the project's
    row too): a member is taken, a stranger is `not_a_member`, a list read and sent back
    after its member has left still passes (the stored list read from the row), and the
    `owners` choice is taken."""
    extra: dict[str, Any] = {"member_agents_max": 3} if with_row_field else {}
    picked = _member(make_client, migrated, "picked")
    flow.human(make_client, migrated, "stranger")
    done = _set(owner, own_agents={"owners_of": ["picked"]}, **extra)
    assert done.status_code == 200, done.text
    assert done.json()["policy"]["own_agents"] == {"owners_of": ["picked"]}
    assert _fields(_set(owner, own_agents={"owners_of": ["stranger"]}, **extra)) == {
        "own_agents": "not_a_member"
    }
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == picked.id).values(active=None)
        )
    kept = _set(owner, own_agents={"owners_of": ["picked"]}, **extra)
    assert kept.status_code == 200, kept.text
    assert kept.json()["policy"]["own_agents"] == {"owners_of": ["picked"]}
    done = _set(owner, own_agents="owners", **extra)
    assert done.status_code == 200 and done.json()["policy"]["own_agents"] == "owners"
    assert _fields(_set(owner, own_agents=None, **extra)) == {"own_agents": "unknown"}
