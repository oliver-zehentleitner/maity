"""Who may act on a placement, by the caller's relation to its runner (docs/api.md §15.6,
"Who may do what").

A member's relation to the runner of a placement is one of four values (`RunnerRelation`):
its owner with `members:admin` (the right: their action is their own consent), its owner
without it (any trust), an agent whose own human owns it, or none. The runner's side is the
first three (`RUNNER_SIDE`). Whether an agent's human owns the runner is a read of the agent's
profile, so `Relation.of` makes it only when the resolved value is needed: for the
runner's side (`on_side`), which the routes ask where they always did (a creation, a change of
spec, a start and a restart, after the scope passed), and for a grant only where the
`OWNERS_AGENT` row of `BY_RELATION` holds the action, which today it never does. A human's
relation costs no statement.

What a relation lets a caller do is one table (`BY_RELATION`); the other inputs of the gate
stay inputs of their own, read by the route where it always read them: the agent profile's
owner (`BY_PROFILE_OWNER`), `agents:propose` (`BY_PROPOSER`) and a human's `members:admin`
without the runner (`BY_ADMIN`), which passes the scope of every action and then learns it
is not on the runner's side (`runner_owner_only`). The scope comes first (`refusal`).

Not here: a human who is no member of the project (`routes/placements`, the runner owner's
line and `access.OutsideOwner`), which is decided before any membership or runner is read."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

from sqlalchemy import Connection

from maity_hub import agent_owners


class RunnerRelation(Enum):
    ADMIN_OWNER = "admin_owner"  # the runner's owner with `members:admin`: the right
    OWNER = "owner"  # the runner's owner without it, member with any trust or from outside
    OWNERS_AGENT = "owners_agent"  # an agent whose own human owns the runner
    NONE = "none"


class Action(Enum):
    CREATE = "create"
    SPEC = "spec"  # a change of spec, with or without a start
    START = "start"  # `desired: running`
    STOP = "stop"  # `desired: stopped` alone
    RETENTION = "retention"  # any other change: `workspace_retention`, or with a stop
    RESTART = "restart"
    DELETE = "delete"


ALL = frozenset(Action)

# What the relation alone lets through, as its own consent (§15.6, "Who may do what"). The
# owner without `members:admin` creates only what the creation's scope let through (a profile
# of their own under the member rule) and stops and removes every placement on the runner;
# an agent of the owner holds nothing by the relation, only by `agents:propose`.
BY_RELATION: dict[RunnerRelation, frozenset[Action]] = {
    RunnerRelation.ADMIN_OWNER: ALL,
    RunnerRelation.OWNER: frozenset({Action.CREATE, Action.STOP, Action.DELETE}),
    RunnerRelation.OWNERS_AGENT: frozenset(),
    RunnerRelation.NONE: frozenset(),
}
# The agent profile's owner: everything on its placement but a change of spec.
BY_PROFILE_OWNER = ALL - {Action.CREATE, Action.SPEC}
# A human with `members:admin` who does not own the runner passes the scope of every action on
# a placement and is refused below for not being on the runner's side (`runner_owner_only`),
# a stop, the retention and a removal as much as what only that side does.
BY_ADMIN = ALL - {Action.CREATE}
# An agent with `agents:propose`: every action, a creation and a change of spec as proposals.
BY_PROPOSER = ALL
# Only the runner's side: creating, changing the spec, starting and restarting (§15.4).
RUNNER_SIDE_ONLY = frozenset({Action.CREATE, Action.SPEC, Action.START, Action.RESTART})
RUNNER_SIDE = frozenset(
    {RunnerRelation.ADMIN_OWNER, RunnerRelation.OWNER, RunnerRelation.OWNERS_AGENT}
)

Refusal = Literal["scope", "side"]


def patch_action(*, spec: bool, starts: bool, stop_only: bool) -> Action:
    """The action a `PATCH` is, by its fields: a change of spec first, then a start, then a
    stop alone; anything else (the retention, alone or with a stop) is `RETENTION`."""
    if spec:
        return Action.SPEC
    if starts:
        return Action.START
    if stop_only:
        return Action.STOP
    return Action.RETENTION


@dataclass(eq=False)
class Relation:
    """The caller's relation to one runner (`relation`). `mine` is a `Membership` or an
    `access.OutsideOwner` (a human)."""

    mine: Any
    runner: Any
    _resolved: RunnerRelation | None = field(default=None, repr=False)

    @property
    def has_right(self) -> bool:
        """`members:admin` and ownership of the runner: the action is its own consent."""
        return (
            self.mine.kind == "human"
            and self.mine.may("members:admin")
            and self.runner is not None
            and self.runner.owner_id == self.mine.principal_id
        )

    @property
    def owns(self) -> bool:
        """The human who owns the runner, as a member with any trust or from outside."""
        return (
            self.mine.kind == "human"
            and self.runner is not None
            and self.runner.owner_id == self.mine.principal_id
        )

    @property
    def known(self) -> RunnerRelation:
        """The relation as far as it is known without a statement: a human's whole, an agent's
        `NONE` until `of` reads whether its human owns the runner."""
        if self.has_right:
            return RunnerRelation.ADMIN_OWNER
        if self.owns:
            return RunnerRelation.OWNER
        return RunnerRelation.NONE

    def of(self, conn: Connection) -> RunnerRelation:
        """The whole relation. A human's is `known`, with no statement; an agent's is one read
        of its profile's owner (`OWNERS_AGENT` when that human owns the runner, else `NONE`),
        made once and only when asked; none without a runner."""
        if self._resolved is None:
            found = self.known
            if self.mine.kind != "human" and self.runner is not None:
                owner = agent_owners.require_owner(conn, self.mine.principal_id)
                ours = owner == self.runner.owner_id
                found = RunnerRelation.OWNERS_AGENT if ours else RunnerRelation.NONE
            self._resolved = found
        return self._resolved

    def on_side(self, conn: Connection) -> bool:
        """The runner's side (§15.6): the resolved relation is one of `RUNNER_SIDE`."""
        return self.of(conn) in RUNNER_SIDE

    def grants(self, conn: Connection, action: Action) -> bool:
        """Whether the relation alone lets `action` through (`BY_RELATION`). An agent's
        relation is resolved for it only where `OWNERS_AGENT` would grant the action, which no
        action is today: so the scope of an agent's call reads nothing."""
        found = self.known
        if self.mine.kind != "human" and action in BY_RELATION[RunnerRelation.OWNERS_AGENT]:
            found = self.of(conn)
        return action in BY_RELATION[found]

    def refusal(
        self,
        conn: Connection,
        action: Action,
        *,
        profile_owner: bool,
        proposer: bool,
        admin: bool,
    ) -> Refusal | None:
        """What refuses `action`, scope first: `scope` when neither the relation, the profile's
        ownership, `agents:propose` nor `members:admin` lets it through; then `side` when only
        `members:admin` let it through (`BY_ADMIN`: what the runner's owner does, asked by
        one who is not), or when only the runner's side does it and the caller is not on it.
        None: allowed. Not for `CREATE`: a creation's scope is its own (`members:admin`, the
        member rule or `agents:propose`, checked by `create_placement` before the runner is
        read), which these tables do not hold, so it asks `grants` and `on_side` alone."""
        if action is Action.CREATE:
            raise ValueError("a creation decides its scope itself: ask grants and on_side")
        others = (
            (proposer and action in BY_PROPOSER)
            or (profile_owner and action in BY_PROFILE_OWNER)
            or self.grants(conn, action)
        )
        if not others:
            return "side" if admin and action in BY_ADMIN else "scope"
        if action in RUNNER_SIDE_ONLY and not self.on_side(conn):
            return "side"
        return None


def relation(mine: Any, runner: Any) -> Relation:
    """The caller's relation to the placement's runner; no statement until it is resolved."""
    return Relation(mine, runner)
