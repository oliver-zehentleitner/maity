"""`maity_hub.placement_access` on its own: the caller's relation to a placement's runner,
known for a human without a statement and read for an agent only when its side is asked, and
the one table of what each relation, the profile's ownership and the scopes let through,
held against the gates the placement routes wrote out by hand before it (docs/api.md §15.6).
The routes' answers themselves are `tests/test_placement_relation_matrix.py`."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from maity_hub import agent_owners
from maity_hub import placement_access as pa
from maity_hub.placement_access import Action, RunnerRelation

RUNNER = SimpleNamespace(owner_id="hum-owner")
# No database: a human's relation sends nothing, an agent's goes through `Owners`.
NO_CONN: Any = None


def _human(principal: str, admin: bool) -> Any:
    return SimpleNamespace(kind="human", principal_id=principal, may=lambda _scope: admin)


def _agent() -> Any:
    def may(scope: str) -> bool:
        raise AssertionError(f"an agent's {scope} is the route's input, never asked here")

    return SimpleNamespace(kind="agent", principal_id="agt-a", may=may)


class Owners:
    """`agent_owners.require_owner` as the relation calls it: the agent's human, counted."""

    def __init__(self, owner: str) -> None:
        self.owner, self.calls = owner, 0

    def __call__(self, conn: Any, agent_id: str) -> str:
        self.calls += 1
        return self.owner


@pytest.fixture
def owners(monkeypatch: pytest.MonkeyPatch) -> Owners:
    found = Owners(RUNNER.owner_id)
    monkeypatch.setattr(agent_owners, "require_owner", found)
    return found


def test_a_humans_relation_is_known_without_a_read(owners: Owners) -> None:
    cases = [
        (_human("hum-owner", True), RunnerRelation.ADMIN_OWNER, True, True),
        (_human("hum-owner", False), RunnerRelation.OWNER, False, True),
        (_human("hum-other", True), RunnerRelation.NONE, False, False),
        (_human("hum-other", False), RunnerRelation.NONE, False, False),
    ]
    for mine, value, right, side in cases:
        found = pa.relation(mine, RUNNER)
        assert (found.known, found.of(NO_CONN), found.has_right) == (value, value, right)
        assert found.on_side(NO_CONN) is side
    assert pa.relation(_human("hum-owner", True), None).on_side(NO_CONN) is False
    assert owners.calls == 0


@pytest.mark.parametrize(("agents_human", "value"), [("hum-owner", "owners_agent"), ("x", "none")])
def test_an_agents_side_is_read_once_and_only_when_asked(
    owners: Owners, agents_human: str, value: str
) -> None:
    owners.owner = agents_human
    found = pa.relation(_agent(), RUNNER)
    assert (found.known, found.has_right, found.owns) == (RunnerRelation.NONE, False, False)
    # What needs no side reads nothing: a stop, the retention, a removal, a refused scope.
    for action in (Action.STOP, Action.RETENTION, Action.DELETE):
        refused = found.refusal(NO_CONN, action, profile_owner=False, proposer=True, admin=False)
        assert refused is None
    refused = found.refusal(NO_CONN, Action.SPEC, profile_owner=False, proposer=False, admin=False)
    assert refused == "scope"
    assert owners.calls == 0
    assert found.on_side(NO_CONN) is (value == "owners_agent")
    assert found.of(NO_CONN) is RunnerRelation(value)
    assert found.on_side(NO_CONN) is (value == "owners_agent")
    assert owners.calls == 1


def test_the_table() -> None:
    assert {
        RunnerRelation.ADMIN_OWNER: frozenset(Action),
        RunnerRelation.OWNER: frozenset({Action.CREATE, Action.STOP, Action.DELETE}),
        RunnerRelation.OWNERS_AGENT: frozenset(),
        RunnerRelation.NONE: frozenset(),
    } == pa.BY_RELATION
    profile_owner = {Action.START, Action.STOP, Action.RETENTION, Action.RESTART, Action.DELETE}
    assert profile_owner == pa.BY_PROFILE_OWNER
    assert {Action.SPEC, Action.START, Action.RESTART} == pa.BY_ADMIN
    assert frozenset(Action) == pa.BY_PROPOSER
    assert {Action.CREATE, Action.SPEC, Action.START, Action.RESTART} == pa.RUNNER_SIDE_ONLY
    side = {RunnerRelation.ADMIN_OWNER, RunnerRelation.OWNER, RunnerRelation.OWNERS_AGENT}
    assert side == pa.RUNNER_SIDE


@pytest.mark.parametrize(
    ("spec", "starts", "stop_only", "action"),
    [
        (True, True, False, Action.SPEC),
        (True, False, False, Action.SPEC),
        (False, True, False, Action.START),
        (False, False, True, Action.STOP),
        (False, False, False, Action.RETENTION),
    ],
)
def test_what_a_patch_is(spec: bool, starts: bool, stop_only: bool, action: Action) -> None:
    assert pa.patch_action(spec=spec, starts=starts, stop_only=stop_only) is action


def _by_hand(
    value: RunnerRelation, action: Action, profile_owner: bool, proposer: bool, admin: bool
) -> str | None:
    """The gates as `routes/placements` wrote them before the table, booleans and all."""
    right = value is RunnerRelation.ADMIN_OWNER
    owns = value in (RunnerRelation.ADMIN_OWNER, RunnerRelation.OWNER)
    side = value is not RunnerRelation.NONE
    if action is Action.RESTART:
        allowed, needs_side = right or profile_owner or admin or proposer, True
    elif action is Action.DELETE:
        allowed, needs_side = right or proposer or owns or profile_owner, False
    else:
        spec, starts = action is Action.SPEC, action is Action.START
        stop_only = action is Action.STOP
        allowed = right or proposer or (profile_owner and not spec) or (stop_only and owns)
        allowed = allowed or (admin and (spec or starts))
        needs_side = spec or starts
    if not allowed:
        return "scope"
    return "side" if needs_side and not side else None


# Every caller a route can meet, as (kind, relation, profile's owner, `agents:propose`,
# `members:admin`): a human who owns the runner with or without `members:admin`, or does not
# own it, with or without it, each the profile's owner or not; an agent of the runner's owner
# or of someone else, with `agents:propose` or without.
CALLERS = [
    *(
        ("human", value, profile_owner, False, admin)
        for value, admin in (
            (RunnerRelation.ADMIN_OWNER, True),
            (RunnerRelation.OWNER, False),
            (RunnerRelation.NONE, True),
            (RunnerRelation.NONE, False),
        )
        for profile_owner in (False, True)
    ),
    *(
        ("agent", value, False, proposer, False)
        for value in (RunnerRelation.OWNERS_AGENT, RunnerRelation.NONE)
        for proposer in (False, True)
    ),
]
PATCH_LIKE = [a for a in Action if a is not Action.CREATE]


@pytest.mark.parametrize("action", PATCH_LIKE, ids=[a.value for a in PATCH_LIKE])
def test_the_table_refuses_as_the_routes_did_by_hand(owners: Owners, action: Action) -> None:
    assert len(CALLERS) == 12
    for kind, value, profile_owner, proposer, admin in CALLERS:
        if kind == "human":
            principal = "hum-other" if value is RunnerRelation.NONE else "hum-owner"
            mine = _human(principal, admin)
        else:
            owners.owner = "hum-owner" if value is RunnerRelation.OWNERS_AGENT else "hum-x"
            mine = _agent()
        found = pa.relation(mine, RUNNER).refusal(
            NO_CONN, action, profile_owner=profile_owner, proposer=proposer, admin=admin
        )
        case = (kind, value, profile_owner, proposer, admin)
        assert found == _by_hand(value, action, profile_owner, proposer, admin), case


def test_a_creation_is_its_own_consent_for_the_runners_owner_alone(owners: Owners) -> None:
    """`create_placement`: with `members:admin`, or without it under the member rule its scope
    let through, the runner's owner places by right; nobody else does, an agent of theirs
    neither, which is asked for its side instead."""
    assert pa.relation(_human("hum-owner", True), RUNNER).grants(Action.CREATE)
    assert pa.relation(_human("hum-owner", False), RUNNER).grants(Action.CREATE)
    assert not pa.relation(_human("hum-other", True), RUNNER).grants(Action.CREATE)
    assert not pa.relation(_agent(), RUNNER).grants(Action.CREATE)
    assert owners.calls == 0


def test_it_imports_first_without_a_cycle() -> None:
    done = subprocess.run(
        [sys.executable, "-c", "import maity_hub.placement_access"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
