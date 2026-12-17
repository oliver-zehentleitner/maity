"""The shared reads of an agent's owner who may act without being a member (docs/api.md §2.3,
§3.1, §6.2; hub/context/instances.md): `access.member_row_or_none`, `access.membership_or_none`,
the raising `instances.owner_or_member` and the falling-through `instances.owned_target`,
`Change.of_owner` and `join_rule`. Each is pinned here as its callers rely on it."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import access, instances, line
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.errors import ApiError
from maity_hub.routes.members import Change, join_rule
from tests import factory, flow
from tests.conftest import ClientFactory

SLUG = "maintainer/maity"


def human(human_id: str) -> Caller:
    return Caller(kind="human", via="cookie", human_id=human_id)


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """`maintainer/maity` of `owner`, with `theirs`, an agent of `outside` (no member), `own`, an
    agent of `owner`, and `stranger`, a human with nothing to do with the project."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    outside = flow.human(make_client, migrated, "outside")
    stranger = flow.human(make_client, migrated, "stranger")
    return {
        "project_id": project_id,
        "owner": owner,
        "outside": outside,
        "stranger": stranger,
        "theirs": factory.agent(migrated, project_id, outside.id),
        "own": factory.agent(migrated, project_id, owner.id),
    }


def not_found(call: Any) -> None:
    with pytest.raises(ApiError) as raised:
        call()
    assert (raised.value.status, raised.value.code) == (404, "not_found")


# --- access.member_row_or_none ----------------------------------------------------------------


def test_member_row_or_none_is_member_row_with_none_for_not_found(
    world: dict[str, Any], migrated: Engine
) -> None:
    project_id, theirs = world["project_id"], world["theirs"]
    with migrated.begin() as conn:
        for principal in (world["owner"].id, theirs.agent_id):
            found = access.member_row_or_none(conn, project_id, principal)
            assert found is not None
            assert found == access.member_row(conn, project_id, principal)
        assert access.member_row_or_none(conn, project_id, "agt-nobody") is None
        not_found(lambda: access.member_row(conn, project_id, "agt-nobody"))
        assert access.member_row_or_none(conn, "prj-elsewhere", theirs.agent_id) is None
        # a removed membership is no member (`active` NULL, the true-or-null marker)
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == theirs.membership_id)
            .values(active=None)
        )
        assert access.member_row_or_none(conn, project_id, theirs.agent_id) is None
        not_found(lambda: access.member_row(conn, project_id, theirs.agent_id))


# --- access.membership_or_none ----------------------------------------------------------------


def test_membership_or_none_is_the_callers_membership_or_none_for_any_refusal(
    world: dict[str, Any], migrated: Engine
) -> None:
    with migrated.begin() as conn:
        mine = access.membership_or_none(conn, human(world["owner"].id), SLUG)
        assert mine is not None and mine.principal_id == world["owner"].id
        assert mine.project.id == world["project_id"]
        assert access.membership_or_none(conn, human(world["stranger"].id), SLUG) is None
        assert access.membership_or_none(conn, human(world["owner"].id), "maintainer/nope") is None
        runner = Caller(kind="runner", via="bearer", runner_id="run-x")
        assert access.membership_or_none(conn, runner, SLUG) is None


def test_membership_or_none_swallows_every_api_error_not_only_not_found(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As each `try: membership(…) except ApiError` it replaces did."""

    def isolated(*_args: Any) -> Any:
        raise ApiError(403, "forbidden", "isolated", {"reason": "isolated"})

    monkeypatch.setattr(access, "membership", isolated)
    with migrated.begin() as conn:
        assert access.membership_or_none(conn, human(world["owner"].id), SLUG) is None


# --- instances.owner_or_member: raises for anyone but the owner or a member ----------------------


def test_owner_or_member_lets_the_owner_through_member_or_not(
    world: dict[str, Any], migrated: Engine
) -> None:
    theirs, own = world["theirs"], world["own"]
    with migrated.begin() as conn:
        outside = instances.owner_or_member(conn, human(world["outside"].id), SLUG, theirs.agent_id)
        assert (outside.owns, outside.reader) == (True, None)
        assert outside.project.id == world["project_id"]
        assert outside.target.id == theirs.membership_id
        owner = instances.owner_or_member(conn, human(world["owner"].id), SLUG, own.agent_id)
        assert owner.owns is True and owner.reader is not None
        assert owner.reader.principal_id == world["owner"].id
        # a member on another's agent: through, as no owner, with its membership
        member = instances.owner_or_member(conn, human(world["owner"].id), SLUG, theirs.agent_id)
        assert member.owns is False and member.reader is not None
        assert member.target.id == theirs.membership_id


def test_owner_or_member_is_not_found_for_anyone_else(
    world: dict[str, Any], migrated: Engine
) -> None:
    theirs = world["theirs"]
    stranger, outside = human(world["stranger"].id), human(world["outside"].id)
    with migrated.begin() as conn:
        not_found(lambda: instances.owner_or_member(conn, stranger, SLUG, theirs.agent_id))
        # the owner outside the project, on an id that is not their agent: a stranger there
        not_found(lambda: instances.owner_or_member(conn, outside, SLUG, world["own"].agent_id))
        not_found(lambda: instances.owner_or_member(conn, outside, SLUG, "agt-nobody"))
        owner = human(world["owner"].id)
        not_found(lambda: instances.owner_or_member(conn, owner, SLUG, "agt-nobody"))
        not_found(
            lambda: instances.owner_or_member(conn, owner, "maintainer/nope", theirs.agent_id)
        )
        runner = Caller(kind="runner", via="bearer", runner_id="run-x")
        not_found(lambda: instances.owner_or_member(conn, runner, SLUG, theirs.agent_id))


# --- instances.owned_target: falls through for anyone but the owner -----------------------------


def test_owned_target_is_the_owners_agent_member_of_the_project_or_not(
    world: dict[str, Any], migrated: Engine
) -> None:
    theirs, own = world["theirs"], world["own"]
    with migrated.begin() as conn:
        found = instances.owned_target(conn, human(world["outside"].id), SLUG, theirs.agent_id)
        assert found is not None
        assert (found[0].id, found[1].id) == (world["project_id"], theirs.membership_id)
        mine = instances.owned_target(conn, human(world["owner"].id), SLUG, own.agent_id)
        assert mine is not None and mine[1].id == own.membership_id


def test_owned_target_is_none_where_the_ordinary_rules_answer(
    world: dict[str, Any], migrated: Engine
) -> None:
    owner, theirs = human(world["owner"].id), world["theirs"]
    with migrated.begin() as conn:
        assert instances.owned_target(conn, owner, SLUG, theirs.agent_id) is None  # another's
        assert instances.owned_target(conn, owner, SLUG, world["owner"].id) is None  # a human
        assert instances.owned_target(conn, owner, SLUG, "agt-nobody") is None
        assert instances.owned_target(conn, owner, "maintainer/nope", theirs.agent_id) is None
        stranger = human(world["stranger"].id)
        assert instances.owned_target(conn, stranger, SLUG, theirs.agent_id) is None
        agent = Caller(kind="agent", via="bearer", agent_id=world["own"].agent_id)
        assert instances.owned_target(conn, agent, SLUG, theirs.agent_id) is None


def test_owned_target_reads_no_membership_of_the_caller(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller's membership is the caller's to read, where its own path reads it (the line
    pause after its instance and pause checks): `owned_target` reads the project, the member
    and its owner only."""

    def no(*_args: Any) -> Any:
        raise AssertionError("owned_target read the caller's membership")

    monkeypatch.setattr(instances, "membership", no)
    monkeypatch.setattr(instances, "membership_or_none", no)
    with migrated.begin() as conn:
        found = instances.owned_target(conn, human(world["owner"].id), SLUG, world["own"].agent_id)
    assert found is not None


# --- Change.of_owner and join_rule ------------------------------------------------------------


@pytest.mark.parametrize("member", [True, False])
def test_change_of_owner_names_the_owner_as_actor_by_and_approver(
    world: dict[str, Any], migrated: Engine, member: bool
) -> None:
    caller = Caller(
        kind="human", via="cookie", human_id=world["outside"].id, credential_id="cred-x"
    )
    project = object()
    membership_id = 41 if member else None
    change = Change.of_owner(project, caller, membership_id)
    assert change == Change(
        project,
        line.owner_actor(caller, membership_id),
        world["outside"].id,
        world["outside"].id,
        "cred-x",
        "cookie",
    )
    assert change.line is False
    expected = caller.actor(41) if member else caller.nonmember_actor()
    assert change.actor == expected


def test_join_rule_is_the_one_refusal() -> None:
    refused = join_rule()
    assert (refused.status, refused.code, refused.message, refused.details) == (
        403,
        "forbidden",
        "only whoever may let the agent join",
        {"reason": "join_rule"},
    )
