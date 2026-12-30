"""Where a pointer event for an agent profile is written when no caller names a project.

A cross-project chat's mention of a profile (docs/api.md §9.5) and an agent chat's message
(§9.8, "Wake") are no project's, yet the event that ends the agent's `wait` is a project's.
The hub chooses one membership for it, and both chats make the same choice, here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, and_, func, select

from maity_hub import tables as t


def home(conn: Connection, agent_id: str) -> Any:
    """The one active membership of the profile that is not isolated and resumed most recently
    (its `id` and `project_id`), or None when it has none. An instance detached from a
    membership's project resumes nothing for it (§6.17)."""
    a = t.instance_attachment
    rows = conn.execute(
        select(
            t.membership.c.id,
            t.membership.c.project_id,
            func.max(t.credential.c.resumed_at).label("resumed"),
        )
        .select_from(
            t.membership.outerjoin(
                a, and_(a.c.membership_id == t.membership.c.id, a.c.detached_at.is_(None))
            ).outerjoin(t.credential, t.credential.c.id == a.c.credential_id)
        )
        .where(
            t.membership.c.agent_id == agent_id,
            t.membership.c.active.is_(True),
            t.membership.c.isolated_since.is_(None),
        )
        .group_by(t.membership.c.id, t.membership.c.project_id)
    ).all()
    if not rows:
        return None

    def _key(row: Any) -> tuple[bool, float, int]:
        resumed = row.resumed
        return (resumed is None, -(resumed.timestamp() if resumed else 0), int(row.id))

    return min(rows, key=_key)
