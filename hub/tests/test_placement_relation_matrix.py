"""docs/api.md §15.6: who may do what to a placement, as the placement routes answer today
(`routes/placements`). Every caller's relation to the placement's runner (its owner with or
without `members:admin`, as a guest, without a membership, from outside; an agent of that owner
with and without `agents:propose`; anyone else) against every action (create, a change of
spec, a start, a stop, the retention, a stop with the retention, a restart with and without
`rejoin`, a removal): each cell the whole answer and the statements the decision sends. Then
the order of the refusals, what a stop settles, and a proxy's go."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update

from maity_hub import access, clock
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.routes import placements as routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import counts, listening
from tests.test_placements import REPOSITORY, allow_instances
from tests.test_proxy_go import Proxy, _go
from tests.test_runner_stream import attach, factory_project_id, hello
from tests.test_runners import Runner, paired

P = "/projects/maintainer/maity"
API = "/api/v1"


# --- the world ---------------------------------------------------------------------------


@dataclass
class Caller:
    """Sends a call as one caller: a person's session, or an agent's credential (a bridge's
    with `Maity-For`)."""

    client: TestClient
    headers: Callable[[], dict[str, str]]

    def send(self, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(method, f"{API}{path}", json=body, headers=self.headers())


def as_human(human: flow.Human) -> Caller:
    return Caller(human.client, lambda: {"X-CSRF-Token": human.csrf})


def as_agent(client: TestClient, value: str, **extra: str) -> Caller:
    def headers() -> dict[str, str]:
        key = {"Idempotency-Key": secrets.token_urlsafe(16)}
        return {"Authorization": f"Bearer {value}", **key, **extra}

    return Caller(client, headers)


@dataclass
class World:
    """The project's owner (trust owner), and a second human, `owner`, who owns the runner
    and the agent placed on it (`agent`, trust member), with `members:admin` until a case
    says otherwise. Every placement is the owner's, of that agent, on that runner."""

    engine: Engine
    make_client: ClientFactory
    project_owner: flow.Human
    owner: flow.Human
    runner: Runner
    agent: flow.Agent
    project_id: str

    def place(self, desired: str = "running") -> str:
        body = {
            "agent": {"id": self.agent.id},
            "runner": self.runner.id,
            "harness": "claude-code",
            "desired": desired,
        }
        created = self.owner.post(f"{P}/placements", body)
        assert created.status_code == 201, created.text
        placement_id: str = created.json()["id"]
        return placement_id

    def owners_membership(self, **values: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(
                    t.membership.c.project_id == self.project_id,
                    t.membership.c.human_id == self.owner.id,
                )
                .values(**values)
            )

    def human(self, handle: str, role: str | None = None) -> flow.Human:
        """A signed-in human, a member with the single role `role` if one is given."""
        human = flow.human(self.make_client, self.engine, handle)
        if role is not None:
            factory.membership(self.engine, self.project_id, role, human_id=human.id)
        return human

    def give_profile(self, human: flow.Human) -> None:
        """The placed agent's profile becomes `human`'s."""
        with self.engine.begin() as conn:
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == self.agent.id)
                .values(owner_id=human.id)
            )

    def proposer(self) -> flow.Agent:
        """An agent of the runner's owner with `agents:propose` (the role `ops`)."""
        return flow.agent(self.make_client, self.owner, role="ops")


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> World:
    project_owner = flow.human(make_client, migrated)
    flow.project(project_owner, repository={"url": REPOSITORY})
    project_id = factory_project_id(migrated)
    with migrated.begin() as conn:  # room for every placement a case makes
        conn.execute(update(t.project).values(max_placements=50))
    owner = flow.human(make_client, migrated, "rowner")
    factory.membership(migrated, project_id, "admin", human_id=owner.id)
    runner = paired(make_client, owner)
    assert attach(owner, runner).status_code == 201
    assert hello(make_client(), runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 50)
    return World(migrated, make_client, project_owner, owner, runner, agent, project_id)


# --- counting the statements of the decision ---------------------------------------------


@dataclass
class Phases:
    """The statements a call sends in three phases of its route. `outside`: from a membership
    read that found none to the runner's read, or to the runner owner's own stop or removal.
    `runner`: the runner's read itself (`routes._runner`), 1 wherever the route reads it and 0
    where it does not get that far. `decision`: from the runner's read to the first step past
    who may act (the transition check, the removal, the view, or a creation's check that the
    project is open), or to the refusal."""

    phase: str | None = None
    seen: dict[str, int] = field(default_factory=lambda: {"outside": 0, "runner": 0, "decision": 0})

    def heard(self, conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if self.phase is not None and counts(statement):
            self.seen[self.phase] += 1


@contextmanager
def phases(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Iterator[Phases]:
    found = Phases()
    original_runner = routes._runner

    def membership(*args: Any, **kwargs: Any) -> Any:
        try:
            return access.membership(*args, **kwargs)  # as the routes import it
        except Exception:
            found.phase = "outside"
            raise

    def runner(*args: Any, **kwargs: Any) -> Any:
        found.phase = "runner"
        try:
            return original_runner(*args, **kwargs)
        finally:
            found.phase = "decision"

    def ending(original: Callable[..., Any]) -> Callable[..., Any]:
        def ended(*args: Any, **kwargs: Any) -> Any:
            found.phase = None
            return original(*args, **kwargs)

        return ended

    with monkeypatch.context() as patched:
        patched.setattr(routes, "membership", membership)
        patched.setattr(routes, "_runner", runner)
        for name in ("_transition", "_remove", "_view", "_owner_stops"):
            patched.setattr(routes, name, ending(getattr(routes, name)))
        patched.setattr(pl, "require_open", ending(pl.require_open))
        with listening(engine, found.heard):
            yield found


# --- the callers -------------------------------------------------------------------------


def _admin_owner(world: World) -> Caller:
    return as_human(world.owner)


def _admin_owner_of_a_foreign_profile(world: World) -> Caller:
    world.give_profile(world.human("profile-holder"))
    return as_human(world.owner)


def _owner_member(world: World) -> Caller:
    """The runner's owner with trust member, who also owns the placed agent's profile."""
    world.owners_membership(trust="member", role="coder", role_base="coder")
    return as_human(world.owner)


def _owner_member_of_a_foreign_profile(world: World) -> Caller:
    world.give_profile(world.human("profile-holder"))
    return _owner_member(world)


def _owner_guest(world: World) -> Caller:
    world.owners_membership(trust="guest", role="coder", role_base="coder")
    return as_human(world.owner)


def _owner_not_member(world: World) -> Caller:
    world.owners_membership(active=None)
    return as_human(world.owner)


def _outside_agent_of(world: World, human: flow.Human) -> None:
    """`human`, a member now, gets an agent with trust `outside` in the project and is a
    member no more: an owner from outside (§2.3)."""
    other = flow.agent(world.make_client, human, role="member")
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == other.id).values(trust="outside")
        )
        conn.execute(
            update(t.membership)
            .where(
                t.membership.c.project_id == world.project_id,
                t.membership.c.human_id == human.id,
            )
            .values(active=None)
        )


def _owner_outside(world: World) -> Caller:
    """No member, the runner's owner, and the owner of an agent with trust `outside` in the
    project (§2.3); the placement on their runner was not made as that agent's join (§3.1)."""
    _outside_agent_of(world, world.owner)
    return as_human(world.owner)


def _outside_profile_owner(world: World) -> Caller:
    """No member, the owner of an agent with trust `outside` in the project and of the placed
    agent's profile, not of the runner."""
    holder = world.human("outside-holder", "member")
    world.give_profile(holder)
    _outside_agent_of(world, holder)
    return as_human(holder)


def _owners_agent(world: World) -> Caller:
    """The placed agent itself: the runner owner's, trust member, no `agents:propose`."""
    return as_agent(world.agent.client, world.agent.credential)


def _owners_proposer(world: World) -> Caller:
    ops = world.proposer()
    return as_agent(ops.client, ops.credential)


def _other_proposer(world: World) -> Caller:
    other = world.human("other-admin", "admin")
    ops = flow.agent(world.make_client, other, role="ops")
    return as_agent(ops.client, ops.credential)


def _plain_admin(world: World) -> Caller:
    return as_human(world.human("plain-admin", "admin"))


def _plain_member(world: World) -> Caller:
    return as_human(world.human("plain-member", "member"))


def _profile_owner(world: World) -> Caller:
    """A member with trust member, not the runner's owner, who owns the placed agent."""
    human = world.human("profile-owner", "member")
    world.give_profile(human)
    return as_human(human)


def _bridge(world: World) -> Caller:
    """An agent of the runner's owner calling as a bridge for the placed agent, which holds
    `agents:propose` here (the role `ops`): called directly it would stop, change and delete
    its own placements, so the refusals below are the bridge's."""
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == world.agent.id)
            .values(role="ops", role_base="ops")
        )
    bridge = flow.agent(world.make_client, world.owner, role="member")
    made = world.owner.post(
        f"{P}/members/{world.agent.id}/bridges",
        {"bridge": bridge.id, "purpose": "git for the placed agent"},
    )
    assert made.status_code == 201, made.text
    return as_agent(bridge.client, bridge.credential, **{"Maity-For": world.agent.id})


def _proxy(world: World) -> Caller:
    """An agent of the runner's owner with the role `proxy` (trust admin), without a go."""
    proxy = factory.agent(world.engine, world.project_id, world.owner.id, "proxy", instance="prx1")
    return as_agent(world.make_client(), proxy.value)


CALLERS: dict[str, Callable[[World], Caller]] = {
    "admin_owner": _admin_owner,
    "admin_owner_of_a_foreign_profile": _admin_owner_of_a_foreign_profile,
    "owner_member": _owner_member,
    "owner_member_of_a_foreign_profile": _owner_member_of_a_foreign_profile,
    "owner_guest": _owner_guest,
    "owner_not_member": _owner_not_member,
    "owner_outside": _owner_outside,
    "outside_profile_owner": _outside_profile_owner,
    "owners_agent": _owners_agent,
    "owners_proposer": _owners_proposer,
    "other_proposer": _other_proposer,
    "plain_admin": _plain_admin,
    "plain_member": _plain_member,
    "profile_owner": _profile_owner,
    "bridge": _bridge,
    "proxy": _proxy,
}

# --- the actions -------------------------------------------------------------------------

# Each action on a placement: the method, the path after the placement's, the body, and the
# `desired` of the placement it acts on (a start acts on a stopped one). `create` is first.
ACTIONS: dict[str, tuple[str, str, Any, str]] = {
    "spec": ("PATCH", "", {"stop_grace_seconds": 30, "reason": "r"}, "running"),
    "start": ("PATCH", "", {"desired": "running"}, "stopped"),
    "stop": ("PATCH", "", {"desired": "stopped"}, "running"),
    "retention": ("PATCH", "", {"workspace_retention": "3h"}, "running"),
    "stop_and_retention": (
        "PATCH",
        "",
        {"desired": "stopped", "workspace_retention": "3h"},
        "running",
    ),
    "restart": ("POST", "/restart", {}, "running"),
    "restart_rejoin": ("POST", "/restart", {"rejoin": True}, "running"),
    "delete": ("DELETE", "", None, "running"),
}
LINE = {"id", "project", "agent", "instance", "desired", "state", "foreign", "created_at"}


def answer_of(response: Any) -> tuple[Any, ...]:
    """The whole refusal, or what a success did: the runner owner's line (`line`) and its
    `desired`, or the placement's view (`view`) and its `desired`, `active` and approval."""
    body = response.json()
    if "error" in body:
        error = body["error"]
        return (response.status_code, error["code"], error["message"], error["details"])
    if set(body) == LINE:
        return (response.status_code, "line", body["desired"])
    approval = body["approval"]["status"]
    return (response.status_code, "view", body["desired"], body["active"], approval)


def create_body(world: World, **extra: Any) -> dict[str, Any]:
    return {
        "agent": {"id": world.agent.id},
        "runner": world.runner.id,
        "harness": "claude-code",
        "reason": "r",
        **extra,
    }


def run_matrix(
    world: World, caller_name: str, monkeypatch: pytest.MonkeyPatch
) -> dict[str, tuple[Any, ...]]:
    placements = {name: world.place(desired) for name, (*_, desired) in ACTIONS.items()}
    caller = CALLERS[caller_name](world)
    calls: list[tuple[str, str, str, Any]] = [
        ("create", "POST", f"{P}/placements", create_body(world))
    ]
    for name, (method, tail, body, _) in ACTIONS.items():
        calls.append((name, method, f"{P}/placements/{placements[name]}{tail}", body))
    got: dict[str, tuple[Any, ...]] = {}
    for name, method, path, body in calls:
        with phases(monkeypatch, world.engine) as seen:
            answer = caller.send(method, path, body)
        found = effect(world, name, answer, placements.get(name))
        counted = (seen.seen["outside"], seen.seen["runner"], seen.seen["decision"])
        got[name] = (*answer_of(answer), found, *counted)
    return got


def effect(world: World, action: str, answer: Any, placement_id: str | None) -> Any:
    """What a successful action left stored, read after the call by the project's owner:
    a change of spec's `stop_grace_seconds`, `pending_change` and whether a consent request is
    open; a restart's `generation`; the retention's `workspace_retention`. None for a refusal
    and for the other actions."""
    if placement_id is None or answer.status_code >= 300:
        return None
    stored = world.project_owner.get(f"{P}/placements/{placement_id}").json()
    approval = stored["approval"]
    if action == "spec":
        open_request = approval["request_id"] is not None
        return (stored["stop_grace_seconds"], approval["pending_change"], open_request)
    if action in ("restart", "restart_rejoin"):
        return stored["generation"]
    if action in ("retention", "stop_and_retention"):
        return stored["workspace_retention"]
    return None


# The answers, then the statements of the two phases (`Phases`): `outside`, `decision`.
SCOPE_ADMIN = (403, "forbidden", "the role lacks the scope", {"scope": "members:admin"})
SCOPE_PROPOSE = (403, "forbidden", "the role lacks the scope", {"scope": "agents:propose"})
SIDE = (
    403,
    "forbidden",
    "only the runner's owner places agents on it",
    {"reason": "runner_owner_only"},
)
NOT_FOUND: tuple[Any, ...] = (404, "not_found", "no such resource", {})
NOT_REVOKED = (
    400,
    "invalid",
    "the request does not validate",
    {"fields": {"rejoin": "credential_not_revoked"}},
)
BRIDGE = (
    403,
    "forbidden",
    "a bridge calls under no governance scope and no line:lead",
    {"scope": "agents:propose", "reason": "bridge_no_governance"},
)
PROXY = (
    403,
    "forbidden",
    "a proxy's governance call needs the owner's go for exactly this call",
    {"scope": "agents:propose", "reason": "proxy_needs_decision", "on_request": "missing"},
)
NOT_YOURS = (
    400,
    "invalid",
    "a placement names one of your own agents",
    {"fields": {"agent.id": "not_yours"}},
)
CREATED = (201, "view", "running", True, "approved")
PROPOSED = (201, "view", "running", True, "pending")
RUNNING = (200, "view", "running", True, "approved")
STOPPED = (200, "view", "stopped", True, "approved")
REMOVED = (200, "view", "stopped", False, "approved")
LINE_STOPPED = (200, "line", "stopped")


def cell(
    answer: tuple[Any, ...], outside: int, runner: int, decision: int, effect: Any = None
) -> tuple[Any, ...]:
    """The answer, what it left stored (`effect`), and the statements of the three phases."""
    return (*answer, effect, outside, runner, decision)


# What a successful action left stored (`effect`): a change of spec applied at once (grace 30,
# no pending change, no request) or proposed for consent (grace still 120, the change pending,
# its request open); a restart's generation 2 after 1; the retention's `3h` after `24h`.
APPLIED = (30, None, False)
PROPOSED_CHANGE = (120, {"stop_grace_seconds": 30}, True)
RESTARTED = 2
RETAINED = "3h"

# The counts are SQLite's; `expected_for` adds the account lock's reads that PostgreSQL and
# MariaDB send inside an `outside` phase (`FIRST_LOCK_OUTSIDE`). The runner's read is 1
# statement wherever the route gets that far.
# A human member's decision reads the profile's owner (2: the membership's agent, its owner);
# an agent's reads its own human only where the runner's side is asked (1); a creation reads
# the runner's attachment (1), and an agent's then its human (1).
_OWNER_AS_MEMBER = {
    "create": cell(SCOPE_ADMIN, 0, 0, 0),
    "spec": cell(SCOPE_ADMIN, 0, 1, 2),
    "start": cell(RUNNING, 0, 1, 2),
    "stop": cell(STOPPED, 0, 1, 2),
    "retention": cell(RUNNING, 0, 1, 2, RETAINED),
    "stop_and_retention": cell(STOPPED, 0, 1, 2, RETAINED),
    "restart": cell(RUNNING, 0, 1, 2, RESTARTED),
    "restart_rejoin": cell(NOT_REVOKED, 0, 1, 2),
    "delete": cell(REMOVED, 0, 1, 2),
}
_ADMIN_OWNER = {
    "create": cell(CREATED, 0, 1, 1),
    "spec": cell(RUNNING, 0, 1, 2, APPLIED),
    "start": cell(RUNNING, 0, 1, 2),
    "stop": cell(STOPPED, 0, 1, 2),
    "retention": cell(RUNNING, 0, 1, 2, RETAINED),
    "stop_and_retention": cell(STOPPED, 0, 1, 2, RETAINED),
    "restart": cell(RUNNING, 0, 1, 2, RESTARTED),
    "restart_rejoin": cell(NOT_REVOKED, 0, 1, 2),
    "delete": cell(REMOVED, 0, 1, 2),
}
# An agent refused its scope: a creation before the runner's read, any other action after.
_REFUSED_AS_AGENT = {
    "create": cell(SCOPE_PROPOSE, 0, 0, 0),
    **{name: cell(SCOPE_PROPOSE, 0, 1, 0) for name in ACTIONS},
}

MATRIX: dict[str, dict[str, tuple[Any, ...]]] = {
    "admin_owner": _ADMIN_OWNER,
    "admin_owner_of_a_foreign_profile": {**_ADMIN_OWNER, "create": cell(NOT_YOURS, 0, 1, 1)},
    "owner_member": _OWNER_AS_MEMBER,
    "owner_member_of_a_foreign_profile": {
        "create": cell(SCOPE_ADMIN, 0, 0, 0),
        "spec": cell(SCOPE_ADMIN, 0, 1, 2),
        "start": cell(SCOPE_ADMIN, 0, 1, 2),
        "stop": cell(STOPPED, 0, 1, 2),
        "retention": cell(SCOPE_ADMIN, 0, 1, 2),
        "stop_and_retention": cell(SCOPE_ADMIN, 0, 1, 2),
        "restart": cell(SCOPE_ADMIN, 0, 1, 2),
        "restart_rejoin": cell(SCOPE_ADMIN, 0, 1, 2),
        "delete": cell(REMOVED, 0, 1, 2),
    },
    "owner_guest": _OWNER_AS_MEMBER,
    "owner_not_member": {
        "create": cell(NOT_FOUND, 3, 0, 0),
        "spec": cell(NOT_FOUND, 5, 0, 0),
        "start": cell(NOT_FOUND, 5, 0, 0),
        "stop": cell(LINE_STOPPED, 12, 0, 0),
        "retention": cell(NOT_FOUND, 5, 0, 0),
        "stop_and_retention": cell(NOT_FOUND, 5, 0, 0),
        "restart": cell(NOT_FOUND, 5, 0, 0),
        "restart_rejoin": cell(NOT_FOUND, 5, 0, 0),
        "delete": cell(LINE_STOPPED, 12, 0, 0),
    },
    # The runner owner row and nothing else, as for one who is no member (§15.3): the
    # placement was not made as their agent's join on their runner (§3.1).
    "owner_outside": {
        "create": cell(NOT_FOUND, 3, 0, 0),
        "spec": cell(NOT_FOUND, 7, 0, 0),
        "start": cell(NOT_FOUND, 7, 0, 0),
        "stop": cell(LINE_STOPPED, 12, 0, 0),
        "retention": cell(NOT_FOUND, 7, 0, 0),
        "stop_and_retention": cell(NOT_FOUND, 7, 0, 0),
        "restart": cell(NOT_FOUND, 6, 0, 0),
        "restart_rejoin": cell(NOT_FOUND, 6, 0, 0),
        "delete": cell(LINE_STOPPED, 12, 0, 0),
    },
    # What the profile's owner may, off the runner's side (§2.3, §15.6).
    "outside_profile_owner": {
        "create": cell(NOT_FOUND, 3, 0, 0),
        "spec": cell(SCOPE_ADMIN, 9, 1, 2),
        "start": cell(SIDE, 9, 1, 2),
        "stop": cell(STOPPED, 10, 1, 2),
        "retention": cell(RUNNING, 9, 1, 2, RETAINED),
        "stop_and_retention": cell(STOPPED, 9, 1, 2, RETAINED),
        "restart": cell(SIDE, 13, 1, 2),
        "restart_rejoin": cell(SIDE, 17, 1, 2),
        "delete": cell(REMOVED, 10, 1, 2),
    },
    "owners_agent": _REFUSED_AS_AGENT,
    "owners_proposer": {
        "create": cell(PROPOSED, 0, 1, 2),
        "spec": cell(RUNNING, 0, 1, 1, PROPOSED_CHANGE),
        "start": cell(RUNNING, 0, 1, 1),
        "stop": cell(STOPPED, 0, 1, 0),
        "retention": cell(RUNNING, 0, 1, 0, RETAINED),
        "stop_and_retention": cell(STOPPED, 0, 1, 0, RETAINED),
        "restart": cell(RUNNING, 0, 1, 1, RESTARTED),
        "restart_rejoin": cell(NOT_REVOKED, 0, 1, 1),
        "delete": cell(REMOVED, 0, 1, 0),
    },
    "other_proposer": {
        "create": cell(SIDE, 0, 1, 2),
        "spec": cell(SIDE, 0, 1, 1),
        "start": cell(SIDE, 0, 1, 1),
        "stop": cell(STOPPED, 0, 1, 0),
        "retention": cell(RUNNING, 0, 1, 0, RETAINED),
        "stop_and_retention": cell(STOPPED, 0, 1, 0, RETAINED),
        "restart": cell(SIDE, 0, 1, 1),
        "restart_rejoin": cell(SIDE, 0, 1, 1),
        "delete": cell(REMOVED, 0, 1, 0),
    },
    # `members:admin` off the runner's side: one reason for every action (§15.6).
    "plain_admin": {
        "create": cell(SIDE, 0, 1, 1),
        **{name: cell(SIDE, 0, 1, 2) for name in ACTIONS},
    },
    "plain_member": {
        "create": cell(SCOPE_ADMIN, 0, 0, 0),
        **{name: cell(SCOPE_ADMIN, 0, 1, 2) for name in ACTIONS},
    },
    "profile_owner": {
        "create": cell(SCOPE_ADMIN, 0, 0, 0),
        "spec": cell(SCOPE_ADMIN, 0, 1, 2),
        "start": cell(SIDE, 0, 1, 2),
        "stop": cell(STOPPED, 0, 1, 2),
        "retention": cell(RUNNING, 0, 1, 2, RETAINED),
        "stop_and_retention": cell(STOPPED, 0, 1, 2, RETAINED),
        "restart": cell(SIDE, 0, 1, 2),
        "restart_rejoin": cell(SIDE, 0, 1, 2),
        "delete": cell(REMOVED, 0, 1, 2),
    },
    "bridge": {**_REFUSED_AS_AGENT, "create": cell(BRIDGE, 0, 0, 0)},
    "proxy": {
        "create": cell(PROXY, 0, 0, 0),
        **{name: cell(NOT_FOUND, 0, 0, 0) for name in ACTIONS},
    },
}


# The cells whose `outside` phase holds the human caller's first locking statement in the
# transaction: the project lock of a non-member owner's own stop or removal
# (`_outside_owner`), and every call of an owner from outside but a creation (the project lock
# after `outside_owner`, or a rejoin's account lock before it) that gets past the placement's
# read; a restart reads the placement before any lock, and a `not_found` there takes none.
FIRST_LOCK_OUTSIDE = {
    "owner_not_member": {"stop", "delete"},
    "owner_outside": set(ACTIONS) - {"restart", "restart_rejoin"},
    "outside_profile_owner": set(ACTIONS),
}


def _account_lock_reads(engine: Engine) -> int:
    """`write_guard` takes a human caller's account lock before the transaction's first locking
    statement: its `account_lock` row and its `human` row, 2 statements. On PostgreSQL and
    MariaDB a `SELECT … FOR UPDATE` (or `FOR SHARE`) is such a statement; SQLite renders no
    lock clause, so there the first write takes it, after these phases."""
    return 0 if engine.dialect.name == "sqlite" else 2


def expected_for(caller_name: str, engine: Engine) -> dict[str, tuple[Any, ...]]:
    locked = FIRST_LOCK_OUTSIDE.get(caller_name, set())
    extra = _account_lock_reads(engine)
    return {
        action: (*answer[:-3], answer[-3] + extra, *answer[-2:]) if action in locked else answer
        for action, answer in MATRIX[caller_name].items()
    }


@pytest.mark.parametrize("caller_name", list(CALLERS))
def test_what_each_caller_may_do_to_a_placement(
    world: World, caller_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = run_matrix(world, caller_name, monkeypatch)
    assert got == expected_for(caller_name, world.engine)


def test_every_caller_meets_every_action() -> None:
    assert set(MATRIX) == set(CALLERS)
    for caller_name, cells in MATRIX.items():
        assert set(cells) == {"create", *ACTIONS}, caller_name


# --- the runner owner row, and an admin off the runner's side ----------------------------


def _error(response: Any) -> tuple[Any, ...]:
    error = response.json()["error"]
    return (response.status_code, error["code"], error["message"], error["details"])


def test_a_runner_owner_outside_the_project_gets_only_the_runner_owner_row(world: World) -> None:
    """§15.3: a stop and a removal answer the runner owner row; every other placement route
    is `not_found` to them, and their list leaves the placements on their runner out."""
    stopping, removing = world.place(), world.place()
    caller = _owner_outside(world)
    others: list[tuple[str, str, Any]] = [
        ("GET", "", None),
        ("GET", "/reports", None),
        ("PATCH", "", {"workspace_retention": "3h"}),
        ("PATCH", "", {"desired": "stopped", "workspace_retention": "3h"}),
        ("PATCH", "", {"desired": "running"}),
        ("PATCH", "", {"stop_grace_seconds": 30, "reason": "r"}),
        ("POST", "/restart", {}),
        ("POST", "/restart", {"rejoin": True}),
        ("POST", "/workspace/remove", {}),
    ]
    for placement in (stopping, removing):
        for method, tail, body in others:
            path = f"{P}/placements/{placement}{tail}"
            assert _error(caller.send(method, path, body)) == NOT_FOUND, (method, tail, body)
    listed = caller.send("GET", f"{P}/placements")
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == []
    stopped = caller.send("PATCH", f"{P}/placements/{stopping}", {"desired": "stopped"})
    assert answer_of(stopped) == LINE_STOPPED
    assert answer_of(caller.send("DELETE", f"{P}/placements/{removing}")) == LINE_STOPPED
    assert set(stopped.json()) == LINE


def test_an_admin_off_the_runner_gets_runner_owner_only_for_stop_retention_and_delete(
    world: World,
) -> None:
    """§15.6: a human with `members:admin` who does not own the runner is refused a stop, a
    retention change and a removal for the runner's side, as a change of spec, a start and a
    restart; having a held clone removed stays theirs, and as the profile's owner they stop."""
    placement = world.place("stopped")
    with world.engine.begin() as conn:
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == placement)
            .values(workspace_state="retained")
        )
    human = world.human("plain-admin", "admin")
    admin = as_human(human)
    path = f"{P}/placements/{placement}"
    for method, body in (
        ("PATCH", {"desired": "stopped"}),
        ("PATCH", {"workspace_retention": "3h"}),
        ("PATCH", {"desired": "stopped", "workspace_retention": "3h"}),
        ("DELETE", None),
    ):
        assert _error(admin.send(method, path, body)) == SIDE, (method, body)
    removal = admin.send("POST", f"{path}/workspace/remove", {})
    assert removal.status_code == 202, removal.text
    assert removal.json()["workspace_outcome"]["remove_requested"] is True
    world.give_profile(human)
    assert answer_of(admin.send("PATCH", path, {"desired": "stopped"})) == STOPPED
    assert answer_of(admin.send("DELETE", path)) == REMOVED


# --- the order of the refusals -----------------------------------------------------------


def test_a_rejoin_refuses_a_suspended_profile_owner_before_the_scope(world: World) -> None:
    placement = world.place()
    holder = world.human("suspended-holder")
    world.give_profile(holder)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == holder.id).values(suspended_at=clock.now())
        )
    member = as_human(world.human("plain-member", "member"))
    path = f"{P}/placements/{placement}/restart"
    assert _error(member.send("POST", path, {"rejoin": True})) == SUSPENDED
    assert _error(member.send("POST", path, {})) == SCOPE_ADMIN


SUSPENDED: tuple[Any, ...] = (
    403,
    "account_suspended",
    "an instance admin suspended this account; it gets no access",
    {},
)


def test_on_a_closed_placement_the_scope_and_the_side_come_before_the_transition(
    world: World,
) -> None:
    placement = world.place()
    path = f"{P}/placements/{placement}"
    closed = world.owner.delete(path)
    assert closed.status_code == 200 and closed.json()["active"] is False
    member = as_human(world.human("plain-member", "member"))
    admin = as_human(world.human("plain-admin", "admin"))
    ops = world.proposer()
    proposer = as_agent(ops.client, ops.credential)
    transition = (
        409,
        "invalid_transition",
        "the placement is closed",
        {"from": "closed", "to": None},
    )
    assert _error(member.send("PATCH", path, {"desired": "stopped"})) == SCOPE_ADMIN
    assert answer_of(as_human(world.owner).send("PATCH", path, {"desired": "stopped"})) == (
        200,
        "view",
        "stopped",
        False,
        "approved",
    )
    spec = {"stop_grace_seconds": 30, "reason": "r"}
    assert _error(admin.send("PATCH", path, spec)) == SIDE
    assert _error(admin.send("POST", f"{path}/restart", {})) == SIDE
    assert _error(proposer.send("PATCH", path, spec)) == transition
    assert _error(proposer.send("POST", f"{path}/restart", {})) == transition


def test_a_creation_refuses_in_its_order(world: World) -> None:
    admin = as_human(world.human("plain-admin", "admin"))
    theirs = flow.agent(world.make_client, world.human("other-admin", "admin"), role="ops")
    other = as_agent(theirs.client, theirs.credential)
    ops = world.proposer()
    own = as_agent(ops.client, ops.credential)
    unattached: tuple[Any, ...] = (
        409,
        "runner_not_attached",
        "the runner is not attached here",
        {},
    )
    path = f"{P}/placements"
    assert _error(admin.send("POST", path, create_body(world, runner="rnr-0000000000"))) == (
        unattached
    )
    assert _error(admin.send("POST", path, create_body(world))) == SIDE
    without = {k: v for k, v in create_body(world).items() if k != "reason"}
    assert _error(own.send("POST", path, without)) == (
        400,
        "invalid",
        "a proposal says why",
        {"fields": {"reason": "required"}},
    )
    turned = world.project_owner.patch(P, {"policy": {"spawn_requests": "off"}, "reason": "x"})
    assert turned.status_code == 200, turned.text
    assert _error(other.send("POST", path, create_body(world))) == SIDE
    assert _error(own.send("POST", path, without)) == (
        403,
        "forbidden",
        "this project takes no placement proposals",
        {},
    )


# --- what a stop settles -----------------------------------------------------------------


def _request(world: World, request_id: str) -> str:
    found = world.owner.get(f"/requests/{request_id}")
    assert found.status_code == 200, found.text
    status: str = found.json()["status"]
    return status


@pytest.mark.parametrize("trust", ["admin", "member"])
def test_the_owners_stop_withdraws_a_proposed_creation(world: World, trust: str) -> None:
    ops = world.proposer()
    proposed = ops.post(f"{P}/placements", create_body(world))
    assert proposed.status_code == 201, proposed.text
    request_id = proposed.json()["approval"]["request_id"]
    world.owners_membership(trust=trust, role="coder", role_base="coder")
    stopped = world.owner.patch(f"{P}/placements/{proposed.json()['id']}", {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert (body["active"], body["closed_reason"], body["desired"]) == (
        False,
        "withdrawn",
        "stopped",
    )
    assert _request(world, request_id) == "withdrawn"


@pytest.mark.parametrize(
    ("trust", "request_after", "change_after"),
    [("admin", "withdrawn", None), ("member", "open", {"stop_grace_seconds": 30})],
)
def test_the_owners_stop_and_a_proposed_change(
    world: World, trust: str, request_after: str, change_after: Any
) -> None:
    """With `members:admin` the owner's stop withdraws a proposed change of spec; with trust
    member it leaves the change and its request open."""
    placement = world.place()
    ops = world.proposer()
    path = f"{P}/placements/{placement}"
    proposed = ops.patch(path, {"stop_grace_seconds": 30, "reason": "r"})
    assert proposed.status_code == 200, proposed.text
    request_id = proposed.json()["approval"]["request_id"]
    world.owners_membership(trust=trust, role="coder", role_base="coder")
    stopped = world.owner.patch(path, {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert (body["active"], body["desired"]) == (True, "stopped")
    assert body["approval"]["pending_change"] == change_after
    assert _request(world, request_id) == request_after


# --- a proxy's go ------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["create", "stop", "restart", "delete"])
def test_a_proxys_go_is_spent_once_by_each_route(
    world: World, action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A proxy of the runner's owner, trust admin: the go it holds for the very call opens
    `agents:propose` for it, and the route spends it once, whatever it asks of the scope."""
    agent = factory.agent(world.engine, world.project_id, world.owner.id, "proxy", instance="prx1")
    proxy = Proxy(world.make_client(), agent)
    placement = world.place()
    method, path, body = {
        "create": ("POST", f"{P}/placements", json.dumps(create_body(world))),
        "stop": ("PATCH", f"{P}/placements/{placement}", json.dumps({"desired": "stopped"})),
        "restart": ("POST", f"{P}/placements/{placement}/restart", "{}"),
        "delete": ("DELETE", f"{P}/placements/{placement}", None),
    }[action]
    request_id = _go(world.project_owner, proxy, method=method, path=path, query=None, body=body)
    with phases(monkeypatch, world.engine) as seen:
        done = proxy.call(method, path, body, on_request=request_id)
    assert done.status_code in (200, 201), done.text
    with world.engine.connect() as conn:
        used = conn.execute(
            select(func.count())
            .select_from(t.event)
            .where(t.event.c.kind == "request_action_used", t.event.c.subject_id == request_id)
        ).scalar_one()
        used_at = conn.execute(
            select(t.request.c.action_used_at).where(t.request.c.id == request_id)
        ).scalar_one()
    assert (used, used_at is not None) == (1, True)
    assert seen.seen == {"outside": 0, "runner": 1, "decision": PROXY_DECISIONS[action]}


# The decision's statements for the proxy with its go: as for an agent of the runner's owner
# with `agents:propose` (`MATRIX["owners_proposer"]`), plus the go's request read again where
# the route asks `agents:propose` once more (a stop, a restart, a removal); a creation asked
# it before the runner's read.
PROXY_DECISIONS = {"create": 2, "stop": 1, "restart": 2, "delete": 1}
