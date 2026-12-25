"""A human member's own settings in a project (docs/api.md §6.2), as the membership's
`own_settings` stores them.

Each setting is `null` (use the human's personal default from their notification settings,
§18.4) or a value for this project only. The first is `not_listening.minutes`, how long an
episode of one of the human's agent instances there lasts before it counts as away (§5.3).
The route (`routes/member_settings`), the hourly digest (`not_listening_digest`) and the
export read the stored value, and the rule "the override, else the personal default", here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, select

from maity_hub import tables as t
from maity_hub.notifications import preferences


def own_minutes(stored: dict[str, Any] | None) -> Any:
    """The member's `not_listening.minutes` override in `stored` (a membership's
    `own_settings`), `None` where none is set."""
    return ((stored or {}).get("not_listening") or {}).get("minutes")


def own(stored: dict[str, Any] | None) -> dict[str, Any]:
    """The member's overrides as stored, every setting present, `null` where none is set."""
    return {"not_listening": {"minutes": own_minutes(stored)}}


def _personal_minutes(conn: Connection, human_id: str) -> int:
    return int(preferences.preferences(conn, human_id)["not_listening"]["minutes"])


def minutes(conn: Connection, stored: dict[str, Any] | None, human_id: str) -> int:
    """The threshold the hub uses for this member's agents in the project whose membership
    stores `stored`: the override, or else the human's personal `not_listening.minutes`
    (§5.3, §6.2)."""
    override = own_minutes(stored)
    return int(override) if override is not None else _personal_minutes(conn, human_id)


def thresholds(conn: Connection, human_id: str, project_ids: set[str]) -> dict[str, int]:
    """`minutes` for each of `project_ids`, for this human: their override there, else their
    personal default, whether or not they are a member of the project."""
    personal = _personal_minutes(conn, human_id)
    found = dict.fromkeys(project_ids, personal)
    if not project_ids:
        return found
    for project_id, stored in conn.execute(
        select(t.membership.c.project_id, t.membership.c.own_settings).where(
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
            t.membership.c.project_id.in_(project_ids),
        )
    ):
        override = own_minutes(stored)
        if override is not None:
            found[project_id] = int(override)
    return found
