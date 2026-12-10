"""`max_instances_per_human`: the live instances of all the agent profiles one human owns,
across every project (docs/api.md §16.5 "What `max_instances_per_human` gates", §6.31 "The
owner's instances").

The owner's count is every live instance of their profiles (a credential not revoked, with an
attachment that has not ended), each once however many projects it is in, plus every active
placement of their profiles that holds no live credential yet: before its first pickup, or
waiting to rejoin. A placement that creates a profile is its creator's. An issued join that is
not exchanged does not count. A step that adds an instance meets the membership's
`max_instances` first and this value after it; lowering the value ends nothing.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, Select, and_, func, not_, or_, select, union_all

from maity_hub import instance_settings as store
from maity_hub import limits
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.errors import ApiError

NAME = limits.INSTANCES_PER_HUMAN
# Where the operator lifts it (§6.31): the instance's value, or under an account override
# the account route as a template that names no person.
RAISE_PATHS = {
    "instance": "/api/v1/admin/settings/limits",
    "account_override": "/api/v1/admin/users/{id}/limits",
}


def _live() -> Any:
    """A live instance: its credential not revoked and attached to a project now (§6.17)."""
    a = t.instance_attachment.c
    attached = (
        select(a.credential_id)
        .where(a.credential_id == t.credential.c.id, a.detached_at.is_(None))
        .exists()
    )
    return and_(t.credential.c.revoked_at.is_(None), attached)


def _instances(owner_id: str | None) -> Select[Any]:
    """One row per live instance, with the human who owns its profile (`owner`); only
    `owner_id`'s when given. One row per credential, whatever its attachments."""
    profile = t.agent_profile.c
    query = (
        select(profile.owner_id.label("owner"))
        .select_from(t.credential.join(t.agent_profile, profile.id == t.credential.c.agent_id))
        .where(_live())
    )
    return query if owner_id is None else query.where(profile.owner_id == owner_id)


def _waiting(owner_id: str | None) -> Select[Any]:
    """One row per active placement that holds no live credential, with the human who owns
    its profile (`owner`): its membership's, the one it admits, or for a profile it will
    create its creator; only `owner_id`'s when given."""
    p, m, profile = t.placement.c, t.membership.c, t.agent_profile.c
    live = select(t.credential.c.id).where(t.credential.c.id == p.credential_id, _live()).exists()
    owner = func.coalesce(profile.owner_id, p.created_by)
    query = (
        select(owner.label("owner"))
        .select_from(
            t.placement.outerjoin(t.membership, m.id == p.membership_id).outerjoin(
                t.agent_profile, profile.id == func.coalesce(m.agent_id, p.agent_id)
            )
        )
        .where(p.active.is_(True), or_(p.credential_id.is_(None), not_(live)))
    )
    return query if owner_id is None else query.where(owner == owner_id)


def count(conn: Connection, owner_id: str) -> int:
    """The owner's count (§16.5) at this moment."""
    rows = union_all(_instances(owner_id), _waiting(owner_id)).subquery()
    return int(conn.execute(select(func.count()).select_from(rows)).scalar_one())


def humans_at(conn: Connection, limit: int | None) -> int:
    """`humans_at_instance_limit` (§16.5): the humans whose count is at or over the
    instance's value, an account override not applied; 0 under `unlimited`."""
    if limit is None:
        return 0
    rows = union_all(_instances(None), _waiting(None)).subquery()
    owners = select(rows.c.owner).group_by(rows.c.owner).having(func.count() >= limit)
    return int(conn.execute(select(func.count()).select_from(owners.subquery())).scalar_one())


def limit_for(conn: Connection, hub: Settings | None, owner_id: str) -> tuple[int | None, str]:
    """(value, source) for one human: an override on their account first, else the
    instance's value from whichever source (§16.5.1); None is no limit. Without the hub's
    settings (a caller that has none at hand) the environment is not known here, so the
    admin's value or the default applies, as `limits.bounded` reads it."""
    if hub is not None:
        instance = limits.of(conn, hub, NAME)
    else:
        stored = store.stored(conn, "limits")
        instance = limits.cap_of(store.effective(f"limits.{NAME}", None, stored)[0])
    return limits.for_account(conn, NAME, owner_id, instance)


def refuse(
    conn: Connection,
    hub: Settings | None,
    owner_id: str,
    *,
    adding: int,
    lock: bool | None = None,
) -> None:
    """`instance_quota` with `details.scope: "human"` (§6.31) when the owner's count plus
    `adding` would pass the value in effect for them. A step that adds an instance passes 1:
    an exchange that makes one, a placement's creation or a proposal that will start one.
    A join's creation passes 1 as well, as the exchange it prepares, so it is refused once the
    count has reached the value; it adds nothing to the count, so it takes no lock (`lock`
    False) and two joins issued at `limit - 1` are both created. A pickup and its exchange
    pass 0, their placement being counted already: refused only above a value lowered since.

    A step that adds one (`lock`, by default whenever `adding`) locks the owner's `human` row
    before it counts, as `agent_limit` does its creations (§16.5): two such steps at
    `limit - 1`, in any projects, give one success and one `instance_quota`."""
    limit, source = limit_for(conn, hub, owner_id)
    if limit is None:
        return
    if adding if lock is None else lock:
        conn.execute(select(t.human.c.id).where(t.human.c.id == owner_id).with_for_update())
    held = count(conn, owner_id)
    if held + adding > limit:
        raise quota(limit, held, source)


def quota(limit: int, held: int, source: str) -> ApiError:
    """The refusal with the quota details of §6.31, "The owner's instances": no `ceiling`,
    `member` or `project`; `raise` names the operator's right and never a person."""
    return ApiError(
        409,
        "instance_quota",
        "the agents' owner runs as many instances as this hub allows one person",
        {
            "name": NAME,
            "limit": limit,
            "count": held,
            "max": limit,
            "scope": "human",
            "source": source,
            "raise": {"right": "instance:admin", "path": RAISE_PATHS[source], "field": NAME},
        },
    )
