"""An agent whose owner is no member (docs/api.md §6.1 `agent_owners`, `outside_roles`; §6.2).

In a project that reads `members`, an agent leaves with its owner: the hub isolates every
agent whose owner holds no active membership, when the membership ends and when the setting
comes to read `members`. Under `anyone` an owner from outside may keep an agent working, within
`outside_roles`: trust `member` or `guest` and a role that does the work, so the project's own
members check what outsiders deliver; one beyond those limits when its owner leaves is isolated.
`reconcile` is the one pass for all of it. It isolates, never lifts, and an isolation
already in place stays as it is; the one role it changes is `blue-team`, which an outside
owner's agent may not hold, falling back to `coder` where the list allows it (`fall_back`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, select
from sqlalchemy.exc import NoResultFound

from maity_hub import isolation, policy, project_roles, public_projects
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.errors import invalid
from maity_hub.events import Actor
from maity_hub.scopes import OUTSIDE

OWNER_LEFT = "The agent's owner is no longer a member of this project."
HUB = Actor(None)  # the events name no actor: the hub's own change
OUTSIDE_TRUST = ("member", "guest")
# The roles an agent with trust `outside` may hold (§6.1 `outside_roles`, B.1 of §6.30): every
# role but `manager`, `ops`, `proxy`, `blue-team` and `steward`, and a project role on one of
# the five work bases (`coder`, `reviewer`, `tester`, `designer`, `writer`: the bases of
# `scopes.BASES` in this tuple; the security teams, `marketing` and `expert` are no base).
OUTSIDE_ROLE_BASES = (
    "coder",
    "reviewer",
    "tester",
    "designer",
    "writer",
    "marketing",
    "red-team",
    "purple-team",
    "expert",
)


def effective(conn: Connection, project: Any) -> str:
    """`members` or `anyone`: what a human set, else `anyone` while the project has a public
    page and `members` otherwise (§6.1)."""
    if project.agent_owners is not None:
        return str(project.agent_owners)
    return "anyone" if public_projects.served(conn, project) else "members"


# --- who owns an agent ------------------------------------------------------------------------
#
# The one reader of `agent_profile.owner_id` (tsk-k99tjt34dzhd). A profile keeps its row and its
# owner when it is deleted, and no membership is asked: an outsider's agent answers its outside
# owner. The six readers differ only in what an id that names no profile, or no agent at all,
# gives; each caller keeps the answer it had (hub/context/foreign-agent.md 2caafd17). `owns` is
# `owner_of` asked as a yes or no for one human (tsk-63b6qqk1q9vb).


def owner_of(conn: Connection, agent_id: str | None) -> str | None:
    """The human who owns the agent profile `agent_id`, deleted or not; None for None or an id
    that names no profile."""
    if agent_id is None:
        return None
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    return None if owner is None else str(owner)


def owns(conn: Connection, human_id: str | None, agent_id: str | None) -> bool:
    """Whether `human_id` owns the agent profile `agent_id`, deleted or not (`owner_of`): no
    for an id that names no profile, and no statement for a None on either side."""
    if human_id is None or agent_id is None:
        return False
    return owner_of(conn, agent_id) == human_id


def owners_of(conn: Connection, agent_ids: Iterable[str]) -> dict[str, str]:
    """`owner_of` for many agents in one read per `chunks.CHUNK` ids: agent id → owner, an id
    that names no profile left out."""
    found: dict[str, str] = {}
    for part in chunks(agent_ids):
        rows = conn.execute(
            select(t.agent_profile.c.id, t.agent_profile.c.owner_id).where(
                t.agent_profile.c.id.in_(part)
            )
        )
        found.update({str(row.id): str(row.owner_id) for row in rows if row.owner_id is not None})
    return found


def require_owner(conn: Connection, agent_id: str | None) -> str:
    """`owner_of` for a caller that has no answer without an owner: an id that names no
    profile, None included, raises `NoResultFound`."""
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar_one()
    return str(owner)


def human_behind(conn: Connection, row: Any) -> str | None:
    """The human behind a membership row: an agent's profile owner (`owner_of`), a human
    itself. "For a human boss, that human" (docs/api.md §6.2, "Across owners"). Decided by the
    row (`agent_id` None or not), where `owner_behind` decides by an id's prefix."""
    if row.agent_id is None:
        return str(row.human_id)
    return owner_of(conn, row.agent_id)


def owner_behind(conn: Connection, principal_id: str | None) -> str | None:
    """The account behind a principal id: an `agt-` id's profile owner (`owner_of`, None for
    one that names no profile), any other id itself, unchecked: a human's, and an `org-` id
    as well. None for None. Decided by the id's prefix, where `human_behind` decides by a
    membership row; the moderation's rule (§16.8)."""
    if principal_id is None:
        return None
    if principal_id.startswith("agt-"):
        return owner_of(conn, principal_id)
    return principal_id


def owner_of_membership(conn: Connection, membership_id: int) -> str | None:
    """`human_behind` for a membership by its id, in one read: a human membership's human, an
    agent's profile owner, None for an agent whose profile is unknown. A membership id that
    names no membership raises `NoResultFound`, so no caller compares a missing member."""
    m, a = t.membership.c, t.agent_profile.c
    row = conn.execute(
        select(m.agent_id, m.human_id, a.owner_id)
        .outerjoin(t.agent_profile, a.id == m.agent_id)
        .where(m.id == membership_id)
    ).one()
    if row.agent_id is None:
        return str(row.human_id)
    return None if row.owner_id is None else str(row.owner_id)


def owner_is_member(conn: Connection, project_id: str, owner_id: str) -> bool:
    """Whether the human holds an active membership in the project, an organisation's
    `org_owner` seat the hub keeps for them included (§6.26)."""
    return (
        conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == owner_id,
                t.membership.c.active.is_(True),
            )
        ).first()
        is not None
    )


# The columns `_agents_at_work` reads beside a membership: the owner of the agent's profile
# (NULL where it has none) and whether that owner holds an active membership of the project.
_PROFILE_OWNER = "profile_owner"
_OWNER_IS_MEMBER = "owner_is_member"


def is_outside(conn: Connection, project: Any, row: Any) -> bool:
    """An active agent member whose profile's owner is no member of the project. A row that
    `_agents_at_work` read for `project` carries the answer and asks nothing more; any other
    row, one it read for another project too, asks its owner (`require_owner`) and the
    owner's membership. An agent with no profile raises `NoResultFound` either way, as
    `require_owner` does."""
    if row.agent_id is None or row.active is None:
        return False
    if _OWNER_IS_MEMBER in getattr(row, "_fields", ()) and row.project_id == project.id:
        if getattr(row, _PROFILE_OWNER) is None:
            raise NoResultFound("No row was found when one was required")
        return not getattr(row, _OWNER_IS_MEMBER)
    return not owner_is_member(conn, project.id, require_owner(conn, row.agent_id))


def _at_work(project_id: str) -> tuple[Any, ...]:
    """The filter of the project's agent members at work: active and not isolated (paused or
    not). `reconcile` and `_agents_at_work` both read by it."""
    m = t.membership.c
    return (
        m.project_id == project_id,
        m.agent_id.is_not(None),
        m.active.is_(True),
        m.isolated_since.is_(None),
    )


def _agents_at_work(conn: Connection, project_id: str) -> list[Any]:
    """The project's agent members at work (`_at_work`), in the order of their memberships,
    as `check_policy` reads them. Each row carries what `is_outside` asks of it: whether the
    owner of the agent's profile (which a deleted profile keeps) holds an active membership of
    the project, a human's own seat or one the hub keeps (`owner_is_member`)."""
    m, a = t.membership.c, t.agent_profile.c
    seat = t.membership.alias("owner_seat")
    members = select(seat.c.human_id).where(
        seat.c.project_id == project_id,
        seat.c.human_id.is_not(None),
        seat.c.active.is_(True),
    )
    return list(
        conn.execute(
            select(
                t.membership,
                a.owner_id.label(_PROFILE_OWNER),
                a.owner_id.in_(members).label(_OWNER_IS_MEMBER),
            )
            .outerjoin(t.agent_profile, a.id == m.agent_id)
            .where(*_at_work(project_id))
            .order_by(m.id)
        ).all()
    )


def bound_by_outside_roles(conn: Connection, project: Any, row: Any) -> bool:
    """Whether the membership `row` is held to `outside_roles` (§6.2, §2.3 "Outside"): its own
    trust is `outside`, whoever its owner is now, or its owner is no member. `check_policy` and
    `refuse_lift` ask it; `check_assignment` applies the same rule inline, its trust-`outside`
    branch first, then the owner's. It reads the membership's own trust, so a rejoin as a
    member's agent, §2.3's one way out of `outside`, leaves it."""
    return bool(row.trust == OUTSIDE or is_outside(conn, project, row))


def trust_ok(trust: str | None) -> bool:
    """A trust `outside_roles` lets an outsider's agent hold: `member` or `guest` (§6.2)."""
    return trust in OUTSIDE_TRUST


def role_ok(project: Any, role: str, base: str | None) -> bool:
    """A role `outside_roles` lets an outsider's agent hold (§6.1): one on the project's list,
    built on a base `policy.OUTSIDE_BASES` opens (never one that manages, deploys, relays
    decisions or defends, whatever the list says; one that reviews or tests is held without
    done authority, `cards.outside_caller`). `base` as the caller resolved it: the
    `role_base` held or given, else the role's own (`project_roles.base_of`). `within_limits`,
    `outside_role_allowed` and `check_assignment` judge a role by it alone."""
    return role in policy.outside_roles(project) and base in policy.OUTSIDE_BASES


def within_limits(project: Any, trust: str, role: str, role_base: str | None) -> bool:
    """What `outside_roles` lets an outsider's agent hold: a trust `trust_ok` gives and a role
    `kept_role_ok` gives; for trust `outside`, which only an outsider's join gives (§2.3
    "Outside"), a role `outside_role_allowed` gives."""
    if trust == OUTSIDE:
        return outside_role_allowed(project, role, role_base)
    return trust_ok(trust) and kept_role_ok(
        project, role, role_base or project_roles.base_of(project, role)
    )


def kept_role_ok(project: Any, role: str, base: str | None) -> bool:
    """A role an agent with trust `member` or `guest` whose owner is no member may hold (§6.1,
    §6.2): one `role_ok` gives, never on `policy.OUTSIDE_ONLY_BASES`. Its reads follow its
    trust, a member's (`access.reads_from_outside`), so the reviewing, testing and security
    roles are held only at trust `outside` (the lead's ruling of 2026-12-26)."""
    return role_ok(project, role, base) and base not in policy.OUTSIDE_ONLY_BASES


def outside_role_allowed(project: Any, role: str, base: str | None) -> bool:
    """A role an agent with trust `outside` may hold in `project` (§6.1 `outside_roles`, B.1
    of §6.30): one `role_ok` gives, as the list is checked when it is set, and on one of the
    contract's `OUTSIDE_ROLE_BASES`, so that a stored list that still names `blue-team`, or a
    wider `OUTSIDE_BASES`, never lets more in."""
    base = base or project_roles.base_of(project, role)
    return role_ok(project, role, base) and base in OUTSIDE_ROLE_BASES


def role_errors(project: Any, roles: list[str]) -> str | None:
    """`unknown` or `role_not_allowed` for the first role of a list that cannot be one (§6.1)."""
    for role in roles:
        base = project_roles.base_of(project, role)
        if base is None:
            return "unknown"
        if base not in policy.OUTSIDE_BASES:
            return "role_not_allowed"
    return None


def isolate_by_hub(conn: Connection, project: Any, row: Any, actor: Actor) -> None:
    """Isolate the agent as the hub, with the owner's notice, and withdraw the open requests
    to its owner about it (`owner_not_member`). An isolation in place is never overwritten."""
    from maity_hub import cross_owner, foreign_agent

    if isolation.is_isolated(row):
        return
    isolation.isolate(conn, project, row, OWNER_LEFT, isolation.BY_HUB, actor)
    foreign_agent.withdraw_open(conn, row.id, actor, "owner_not_member")
    cross_owner.withdraw_for_member(conn, row.id, actor, "owner_not_member")


def falls_back(conn: Connection, project: Any, row: Any) -> bool:
    """Whether the membership `row` is an agent that holds `blue-team` with trust `member` or
    `guest` while its owner is no member, under `anyone`, with `coder` on `outside_roles`: it
    falls back to `coder` rather than being isolated (§6.2, "An agent whose owner is no
    member"; the lead's decision of 2026-11-13, seq 135670). `blue-team` is never a project
    role's base, so the role itself says it."""
    return bool(
        row.agent_id is not None
        and row.active is not None
        and row.isolated_since is None
        and row.role == policy.OUTSIDE_CLOSED
        and row.trust in OUTSIDE_TRUST
        and "coder" in policy.outside_roles(project)
        and is_outside(conn, project, row)
        and effective(conn, project) == "anyone"
    )


def fall_back(conn: Connection, project: Any, row: Any, actor: Actor | None = None) -> bool:
    """Give an agent `falls_back` names the role `coder`, as a `PATCH` gives it: the
    `member_updated` naming `role` and `role_base`, the rules bump, the signatures and the
    connections the role change ends (`members.apply_patch`, with `actor`: whoever's change
    settles it, the hub's own where nobody acts, as at resume), and a personal notice to its
    owner with the project, the old role and the reason. Decided under the project lock on
    the rows as they are then, so a change committed meanwhile is never written over, and the
    owner is told only when the role did change here. True when it did."""
    from maity_hub.events import lock_project
    from maity_hub.routes import members

    lock_project(conn, project.id)
    row = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
    project = conn.execute(select(t.project).where(t.project.c.id == project.id)).one()
    if not falls_back(conn, project, row):
        return False
    old = row.role
    change = members.Change(project, actor or HUB, isolation.BY_HUB, isolation.BY_HUB, None, None)
    changed = members.apply_patch(
        conn, change, row, {"role": "coder", "role_base": "coder"}, (False, None)
    )
    if "role" not in changed:
        return False
    isolation.tell_owner(
        conn,
        project,
        row,
        isolation.BY_HUB,
        "{handle} continues as a coder",
        [
            f"Old role: `{old}`.",
            "Reason: an agent whose owner is no member of the project may not hold "
            f"`{old}`; it continues with the role `coder`.",
        ],
    )
    return True


def settle_closed_role(conn: Connection, project: Any, row: Any, actor: Actor) -> None:
    """At the agent's `POST /me/resume`, before the packet is built (§6.2): an agent on
    `blue-team` with trust `member` or `guest` whose owner is no member falls back to `coder`
    where it may (`fall_back`), and is isolated as beyond the limits otherwise, so the packet
    already names `coder` or answers as isolated. Any other agent is left to `reconcile`'s
    triggers."""
    if (
        row.agent_id is None
        or row.isolated_since is not None
        or row.role != policy.OUTSIDE_CLOSED
        or row.trust not in OUTSIDE_TRUST
        or not is_outside(conn, project, row)
    ):
        return
    if fall_back(conn, project, row, actor):
        return
    # Read again under the lock `fall_back` took: an agent another call already settled (now
    # `coder`, or isolated) is left as it is; only one still on `blue-team` is beyond the limits.
    row = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
    if (
        row.active is not None
        and row.isolated_since is None
        and row.role == policy.OUTSIDE_CLOSED
        and is_outside(conn, project, row)
    ):
        isolate_by_hub(conn, project, row, actor)


def reconcile(
    conn: Connection, project_id: str, actor: Actor | None = None, *, runners: bool = True
) -> None:
    """Isolate what the project's setting does not let stay: under `members` every agent whose
    owner is no member, under `anyone` those of an outside owner beyond `outside_roles`. An
    agent on `blue-team` that may fall back to `coder` does so first (`fall_back`). With
    `runners`, every way the project stops taking outsiders' agents also closes the
    attachments of runners whose owners are no members (`runners.close_outsiders`, §15.4;
    ruling Q3 of 2026-11-29 on tsk-s80r0zyp5ya3); a member's leaving (`human_left`) does not."""
    if runners:
        from maity_hub import runners as runner_rows

        runner_rows.close_outsiders(conn, project_id, actor)
    found = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    mode = effective(conn, found)
    # Each owner is read at its row's turn, not up front with the rows (`_agents_at_work`), on
    # purpose: on the moderation path this runs without the project lock, and an owner read
    # early could have joined meanwhile, so that their agent would be isolated wrongly.
    rows = conn.execute(
        select(t.membership).where(*_at_work(project_id)).order_by(t.membership.c.id)
    ).all()
    for row in rows:
        if not is_outside(conn, found, row):
            continue
        if fall_back(conn, found, row, actor):
            continue
        if mode == "anyone" and within_limits(found, row.trust, row.role, row.role_base):
            continue
        isolate_by_hub(conn, found, row, actor or HUB)


def human_left(conn: Connection, project: Any, human_id: str, actor: Actor, by: str) -> None:
    """A human's membership ended (§6.2): the joins they created and nobody used are revoked,
    the placements they proposed that made no membership yet are closed, and what the
    project's setting does not let stay without its owner is isolated. Under both settings."""
    from maity_hub import bridges, join_revocation, placements

    j = t.join_link.c
    # Attributed to whoever ended the membership, and told (§3.1); an end the hub carries out
    # with its `HUB` actor (an account's deletion, §2.9; an organisation owner's seat it kept,
    # released, §6.26) names nobody and tells nobody.
    join_revocation.revoke(
        conn,
        j.project_id == project.id,
        j.created_by == human_id,
        j.used_at.is_(None),
        j.burned_at.is_(None),
        by=None if actor == HUB else by,
        actor_in=lambda _project_id: actor,
    )
    placements.creator_left(conn, project.id, human_id, actor, by)
    bridges.owner_left(conn, project.id, human_id, actor)  # §2.3, "Ending on its own"
    reconcile(conn, project.id, actor, runners=False)  # a leaving member keeps their runner


def refuse_lift(conn: Connection, project: Any, row: Any) -> None:
    """No lift while the owner is no member and the agent may not stay (§6.2): `owner_not_member`
    under `members`, `outside_owner` under `anyone` while it is beyond the limits; and for an
    agent with trust `outside` whose owner is a member by now, `outside_owner` while its role
    is beyond `outside_roles` (`bound_by_outside_roles`)."""
    if not bound_by_outside_roles(conn, project, row):
        return
    if is_outside(conn, project, row) and effective(conn, project) == "members":
        raise invalid({"member": "owner_not_member"}, "the agent's owner is no member")
    if not within_limits(project, row.trust, row.role, row.role_base):
        raise invalid(
            {"member": "outside_owner"},
            "the agent is beyond what an outside owner's agent may hold",
        )


def check_assignment(conn: Connection, project: Any, row: Any, values: dict[str, Any]) -> None:
    """A trust or role an outsider's agent is set to must be one it may hold: `invalid` with
    `trust` / `role: outside_owner` otherwise (§6.2). Each field is judged by its own new value,
    so an isolated agent is brought within the limits one field after the other, and no PATCH,
    isolated or not, gives it trust `admin` or a role that reviews. A project that reads
    `members` holds no limits."""
    if row.agent_id is None or not ({"trust", "role"} & values.keys()):
        return
    if row.trust == OUTSIDE:  # `bound_by_outside_roles`, whatever the setting and the owner
        # Trust `outside` holds only a role `outside_roles` gives (§2.3 "Outside"); the trust
        # itself never changes (`members.validate_assignment`).
        if "role" in values and not outside_role_allowed(
            project, values["role"], values.get("role_base")
        ):
            raise invalid(
                {"role": "outside_owner"}, "an outsider's agent stays within outside_roles"
            )
        return
    if effective(conn, project) != "anyone" or not is_outside(conn, project, row):
        return
    errors: dict[str, str] = {}
    if "trust" in values and not trust_ok(values["trust"]):
        errors["trust"] = "outside_owner"
    if "role" in values:
        base = values.get("role_base") or project_roles.base_of(project, values["role"])
        if not kept_role_ok(project, values["role"], base):
            errors["role"] = "outside_owner"
    if errors:
        raise invalid(errors, "an agent of an owner from outside stays within outside_roles")


def check_outside_fields(conn: Connection, row: Any, values: dict[str, Any]) -> None:
    """An agent with trust `outside` keeps no areas or capabilities and reports to its owner
    or to nobody (§2.3 "Outside"), for as long as it holds the membership: the join's limits
    (`joins._outside_values`), with its error, `member_join_limit` and `details.field`, for
    every later change, whoever asks and whoever consents. `values` holds the new columns,
    `reports_to` as a membership id; its owner is a target only while the owner is a member."""
    if row.trust != OUTSIDE or row.agent_id is None:
        return
    from maity_hub.routes.joins import member_join_limit  # the join's error, one definition

    boss = values.get("reports_to")
    if boss is not None and boss != _owner_membership(conn, row):
        raise member_join_limit("reports_to")
    if values.get("areas"):
        raise member_join_limit("areas")
    if values.get("capabilities"):
        raise member_join_limit("capabilities")


def check_outside_boss(conn: Connection, row: Any, principal_id: str) -> None:
    """A `reports_to` naming anyone but the owner, for an agent with trust `outside`, refused
    by the principal id alone, before any member is looked up: a hidden member, a shown one, a
    guest and an id nobody holds answer alike (§2.3 "Outside", "whoever asks"); the owner who
    calls learns nothing of who is a member. `check_outside_fields` holds the same rule for the
    membership the lookup finds."""
    if row.trust != OUTSIDE or row.agent_id is None:
        return
    if principal_id != require_owner(conn, row.agent_id):
        from maity_hub.routes.joins import member_join_limit  # the join's error, one definition

        raise member_join_limit("reports_to")


def _owner_membership(conn: Connection, row: Any) -> int | None:
    """The active membership of the agent's owner in the agent's project, if any."""
    found = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == require_owner(conn, row.agent_id),
            t.membership.c.active.is_(True),
        )
    ).scalar()
    return None if found is None else int(found)


def check_policy(conn: Connection, project: Any, roles: list[str]) -> str | None:
    """`outside_owner` when a new `outside_roles` would leave an outsider's agent that is at
    work with a role not on it. An agent on `blue-team` is not counted: no list holds that
    role any more, and the pass after the change settles it (`fall_back`, §6.2)."""
    for row in _agents_at_work(conn, project.id):
        if row.role == policy.OUTSIDE_CLOSED and row.trust in OUTSIDE_TRUST:
            continue
        if bound_by_outside_roles(conn, project, row) and row.role not in roles:
            return "outside_owner"
    return None
