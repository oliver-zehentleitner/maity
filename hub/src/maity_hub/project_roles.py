"""A project's own roles (docs/api.md §2.3 "Project roles").

A project role grants exactly the scopes of its base, a built-in role. The membership
keeps the base next to the role (`role_base`), so every reader of scopes and tokens takes
it from the row; only a role's assignment and the role list itself look the roles up.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import Connection, case, select, update

from maity_hub import policy as policy_module
from maity_hub import tables as t
from maity_hub.member_agents import open_joins
from maity_hub.scopes import BASES, ROLES

LIMIT = 12
NAME = re.compile(r"[a-z][a-z0-9-]{1,23}", re.ASCII)
# Built-in trusts and tokens a project role may not be named (§2.3); the built-in roles
# are refused as well.
RESERVED = (
    "owner",
    "admin",
    "member",
    "outside",
    "guest",
    "team",
    "all",
    "proxy",
    "lead",
    "null",
    "none",
)
DESCRIPTION_MAX = 200


def of(project: Any) -> list[dict[str, Any]]:
    """The project's roles as stored, in the order they were put."""
    roles: list[dict[str, Any]] = project.roles or []
    return roles


def names(project: Any) -> list[str]:
    return [role["name"] for role in of(project)]


def find(project: Any, name: str) -> dict[str, Any] | None:
    """The stored entry of the project role `name`, the first one of that name, as it is
    stored (not a copy); None where the project has none. It does not tell a built-in
    role from a project role that kept its name: `base_of` and `custom_of` do."""
    return next((r for r in of(project) if r["name"] == name), None)


def base_of(project: Any, role: str) -> str | None:
    """The built-in role whose scopes `role` has: itself for a built-in role, the base of
    a project role, None for a name this project does not have. A name that is a built-in
    role means the built-in one, also where a project role kept that name (§2.3
    "Marketing")."""
    if role in ROLES:
        return role
    found = find(project, role)
    return found["base"] if found is not None else None


def custom_of(project: Any, role: str, base: str | None = None) -> dict[str, Any] | None:
    """The project role a membership with `role` and `role_base` `base` holds, None for a
    built-in role. A project role that kept the name of a built-in role (`marketing`, §2.3
    "Marketing") is held only by the memberships whose base is not that built-in role:
    `role_base` tells the two apart, and without a base the name is the built-in role."""
    if role in ROLES and base in (None, role):
        return None
    return find(project, role)


def view(project: Any) -> dict[str, Any]:
    """The `custom` half of `GET …/roles` and its version: `{custom: [{name, base,
    description, guide, guide_by}], version}` (§2.3 "Version."). The route (routes/roles.py
    `read_roles`) adds the `builtin` half from `guide.builtin`."""
    return {"custom": of(project), "version": project.roles_version}


def parse(raw: Any, kept: Any = ()) -> list[dict[str, Any]]:
    """The `custom` list of a `PUT …/roles`, checked; `invalid` names every bad field as
    `custom[<i>].<field>`. A role's guide is set with the project's briefings (§6.28): a
    `guide` in any entry is `custom[].guide: "moved"`, unindexed as the contract names it.
    `kept`: the names the project already has. A project role that kept the name of a
    built-in role added after it (`marketing`, §2.3 "Marketing") stays; a new one with
    that name is `reserved`."""
    from maity_hub.errors import invalid

    if not isinstance(raw, list):
        raise invalid({"custom": "not_a_list"})
    if len(raw) > LIMIT:
        raise invalid({"custom": "too_many"})
    errors: dict[str, str] = {}
    seen: set[str] = set()
    parsed: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        at = f"custom[{i}]"
        if not isinstance(item, dict):
            errors[at] = "not_an_object"
            continue
        for key in item:
            if key == "guide":
                errors["custom[].guide"] = "moved"
            elif key not in ("name", "base", "description"):
                errors[f"{at}.{key}"] = "unknown_field"
        name, base = item.get("name"), item.get("base")
        description = item.get("description", "")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            errors[f"{at}.name"] = "format"
        elif (name in ROLES and name not in kept) or name in RESERVED:
            errors[f"{at}.name"] = "reserved"
        elif name in seen:
            errors[f"{at}.name"] = "duplicate"
        else:
            seen.add(name)
        if base not in BASES:
            errors[f"{at}.base"] = "unknown"
        if not isinstance(description, str) or len(description) > DESCRIPTION_MAX:
            errors[f"{at}.description"] = "too_long" if isinstance(description, str) else "format"
        parsed.append({"name": name, "base": base, "description": description})
    if errors:
        raise invalid(errors)
    return parsed


def uses(conn: Connection, project: Any, name: str) -> list[str]:
    """What still names the project role `name` (§2.3 `role_in_use`): a membership, an
    open join or invitation, an open card's `needs`, an open request's `to`, a placement
    that has not made its membership yet, the onboarding's `check_in_with`, an entry in a
    `substitutes` list, live role memory, or the outside-agent policy. A project role that
    kept the name of a built-in role (`marketing`, §2.3 "Marketing") is named only by the
    memberships whose `role_base` is not that built-in role: every other use of the name is
    the built-in role's."""
    from maity_hub import clock
    from maity_hub.cards import CLOSED

    found: list[str] = []
    now = clock.now()
    if conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.role == name,
            t.membership.c.role_base != name,
        )
    ).first():
        found.append("membership")
    if name in ROLES:
        return found
    if conn.execute(
        select(t.join_link.c.id).where(
            t.join_link.c.project_id == project.id,
            t.join_link.c.role == name,
            *open_joins(now),
        )
    ).first():
        found.append("join")
    if conn.execute(
        select(t.invitation.c.id).where(
            t.invitation.c.project_id == project.id,
            t.invitation.c.role == name,
            t.invitation.c.used_at.is_(None),
            t.invitation.c.revoked_at.is_(None),
            t.invitation.c.voided_at.is_(None),
            t.invitation.c.declined_at.is_(None),
            t.invitation.c.expires_at > now,
        )
    ).first():
        found.append("invitation")
    if conn.execute(
        select(t.card.c.id).where(
            t.card.c.project_id == project.id,
            t.card.c.needs == name,
            t.card.c.status.not_in(CLOSED),
        )
    ).first():
        found.append("card")
    if conn.execute(
        select(t.request.c.id).where(
            t.request.c.project_id == project.id,
            t.request.c.to_kind == "role",
            t.request.c.to_role == f"role:{name}",
            t.request.c.status == "open",
        )
    ).first():
        found.append("request")
    placements = conn.execute(
        select(t.placement.c.new_profile).where(
            t.placement.c.project_id == project.id,
            t.placement.c.membership_id.is_(None),
            t.placement.c.closed_at.is_(None),
        )
    ).scalars()
    if any((profile or {}).get("role") == name for profile in placements):
        found.append("placement")
    onboarding = (project.settings or {}).get("onboarding") or {}
    if onboarding.get("check_in_with") == f"role:{name}":
        found.append("check_in_with")
    policies = conn.execute(
        select(t.membership.c.availability_policy).where(
            t.membership.c.project_id == project.id, t.membership.c.active.is_(True)
        )
    ).scalars()
    if any(f"role:{name}" in (policy or {}).get("substitutes", []) for policy in policies):
        found.append("substitutes")
    if conn.execute(
        select(t.memory_entry.c.id).where(
            t.memory_entry.c.project_id == project.id,
            t.memory_entry.c.store == "role",
            t.memory_entry.c.role == name,
            t.memory_entry.c.deleted_at.is_(None),
        )
    ).first():
        found.append("memory")
    if name in policy_module.outside_roles(project):  # what an outsider's agent may hold (§6.1)
        found.append("outside_roles")
    if conn.execute(
        select(t.duty.c.id).where(
            t.duty.c.project_id == project.id,
            t.duty.c.owner_role == name,
        )
    ).first():
        found.append("duties")
    return found


def held_outside(conn: Connection, project: Any, name: str) -> bool:
    """Whether an active member held to `outside_roles` (§6.2, `agent_owners`) holds the
    project role `name`. For a name that is a built-in role too (§2.3 "Marketing"), only the
    project role's own members count: those whose `role_base` is not that built-in role."""
    from maity_hub import agent_owners

    rows = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.role == name,
            t.membership.c.role_base != name,
        )
    ).all()
    return any(agent_owners.bound_by_outside_roles(conn, project, row) for row in rows)


def held_kept(conn: Connection, project: Any, name: str) -> bool:
    """Whether an active agent with trust `member` or `guest` whose owner is no member holds
    the project role `name` (§6.2, a kept agent): such an agent may not move onto one of
    `policy.OUTSIDE_ONLY_BASES` (`agent_owners.kept_role_ok`)."""
    from maity_hub import agent_owners

    rows = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.is_not(None),
            t.membership.c.role == name,
            t.membership.c.role_base != name,
            t.membership.c.trust.in_(agent_owners.OUTSIDE_TRUST),
        )
    ).all()
    return any(agent_owners.is_outside(conn, project, row) for row in rows)


def rebase(conn: Connection, project: Any, new: list[dict[str, Any]], actor: Any) -> None:
    """The memberships of a role whose base a `PUT` changed take the new base, in the
    same transaction (§2.3); a signature a new base no longer gives goes (§6.4), and so does
    a review lead seat the new base may not hold (§6.2), and a connection across owners the
    new base puts beyond the limits (§2.3, "The bridge")."""
    old = {r["name"]: r["base"] for r in of(project)}
    moved = [r for r in new if r["name"] in old and old[r["name"]] != r["base"]]
    if not moved:
        return
    from maity_hub import cards

    # A signature that stopped counting before this change goes first, so that a base
    # given back never brings it back (§6.4); the one the new base ends goes below.
    cards.drop_signatures(conn, project.id, None, actor)
    conn.execute(
        update(t.membership)
        .where(
            t.membership.c.project_id == project.id,
            t.membership.c.role.in_([r["name"] for r in moved]),
            # Not the holders of a built-in role whose name a project role kept (§2.3
            # "Marketing"): their base is the role itself, a project role's never is.
            t.membership.c.role_base != t.membership.c.role,
        )
        .values(role_base=_case(moved))
    )
    cards.drop_signatures(conn, project.id, None, actor)
    from maity_hub import seats  # seats imports availability and rules, which read this module

    seats.rebased(conn, project.id, actor)  # a review lead whose base no longer reviews (§6.2)
    from maity_hub import bridges

    # A connection across owners the new base puts beyond the limits ends, as after a role
    # `PATCH` or a policy change (§2.3, "The bridge"): read from the rows as they are now.
    bridges.after_policy_change(conn, project.id, actor)


def _case(moved: list[dict[str, Any]]) -> Any:
    return case(*((t.membership.c.role == r["name"], r["base"]) for r in moved))
