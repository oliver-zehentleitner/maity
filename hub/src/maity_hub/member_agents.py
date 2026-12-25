"""The agents one owner holds in a project, as `policy.member_agents_max` counts them (docs/api.md
§3.1, §6.31): read by the joins, the outsiders' joins and the limits overview, so it lives
beside them rather than in one of their route modules. With them `open_joins`, the one answer
to which joins are open now, for every count, list and check of open joins."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import clock
from maity_hub import tables as t


def open_joins(now: datetime | None = None) -> tuple[Any, ...]:
    """The joins open at `now` (the hub's clock when left out), as conditions on `join_link`:
    neither used, burned nor revoked, and `expires_at` after `now`. A join that expires at
    exactly `now` is not open, as the join page and the exchange refuse it (`expires_at <=
    now`, `routes.joins._spent`). A caller that dates something else in the same statement
    passes its own `now`, so both read one moment; its own filters (the project, the creator,
    `placement_id`) stay with the caller."""
    j = t.join_link.c
    return (
        j.used_at.is_(None),
        j.burned_at.is_(None),
        j.revoked_at.is_(None),
        j.expires_at > (clock.now() if now is None else now),
    )


def agents_held(conn: Connection, project_id: str, owner_id: str) -> set[str]:
    """The owner's distinct agent profiles with an active membership in the project or an
    open first join to it (§3.1): a profile counts once, an instance join not at all."""
    owned = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == owner_id)
    members = conn.execute(
        select(t.membership.c.agent_id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.in_(owned),
        )
    ).scalars()
    j = t.join_link.c
    first_joins = conn.execute(
        select(j.agent_id).where(
            j.project_id == project_id,
            j.agent_id.in_(owned),
            j.new_instance.is_(False),
            j.replaces.is_(None),
            j.placement_id.is_(None),
            *open_joins(),
        )
    ).scalars()
    # An active placement that admits a profile not a member yet is its open first join
    # (§15.6); its pickups are the placement's, counted here, not as joins.
    p = t.placement.c
    admitting = conn.execute(
        select(p.agent_id).where(
            p.project_id == project_id,
            p.agent_id.in_(owned),
            p.membership_id.is_(None),
            p.active.is_(True),
        )
    ).scalars()
    return set(members) | set(first_joins) | set(admitting)
