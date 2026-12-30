"""The ceilings of a project's limits and the quota details (docs/api.md §6.31, §16.5.1).

Four values limit what a project may hold, each set inside the project: `max_placements`,
`member_agents_max`, `max_open_claims` and an agent membership's `max_instances`. Each is set
at most up to its ceiling: the instance admin's override on the project, else the override
on an account (the agent profile owner's for `max_instances`, the project owner's for the
three others; a project in an organisation's namespace has no owner's account), else the
default ceiling, the product bound as it was before ceilings. `unlimited` lifts the ceiling
to the hub's bound of 1000 (`BOUND`), never past it: the lists that carry these things are
read in one answer without pages.

The value in effect is the stored value, or the ceiling when that is lower. A ceiling lowered
below a stored value keeps the stored value and ends nothing that exists; only new things
are refused. Without an override nothing changes for anybody: the default ceilings are the
bounds the hub had before.

`max_open_claims` has no field and no check yet (tsk-ybc2ma72dzvq): only its override is
stored here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, and_, select

from maity_hub import tables as t
from maity_hub.chunks import chunks

BOUND = 1000
UNLIMITED = "unlimited"
DEFAULT_CEILINGS = {
    "max_placements": 1000,
    "member_agents_max": 20,
    "max_open_claims": 1000,
    "max_instances": 16,
}
VALUES = tuple(DEFAULT_CEILINGS)
# The value a project or a membership has while nobody set it (§6.1, §6.18): `source`
# says `default` for it.
UNSET = {"max_placements": 8, "member_agents_max": 3, "max_instances": 1}


@dataclass(frozen=True)
class Ceiling:
    value: int
    source: str  # `default`, `project_override` or `account_override`


@dataclass(frozen=True)
class Limit:
    name: str
    limit: int
    source: str  # `default`, `project`, `agent_owner` or `ceiling`
    ceiling: Ceiling
    stored: int


def on(*, project_id: str | None = None, human_id: str | None = None) -> Any:
    """The `limit_override` rows of one project or of one account (§16.5.1): exactly one of
    the two is named, since a clause for neither would read the rows of no owner, or of all."""
    assert (project_id is None) != (human_id is None), "name a project or an account"
    lo = t.limit_override.c
    return lo.project_id == project_id if project_id is not None else lo.human_id == human_id


def overrides(
    conn: Connection,
    *,
    project_id: str | None = None,
    human_id: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """The override rows on the project or on the account by value name, only `name`'s when
    given; a value with no row is not set there."""
    where = on(project_id=project_id, human_id=human_id)
    if name is not None:
        where = and_(where, t.limit_override.c.name == name)
    return {row.name: row for row in conn.execute(select(t.limit_override).where(where))}


def account_overrides(
    conn: Connection, human_ids: set[str], name: str
) -> dict[str, dict[str, Any]]:
    """`overrides` of `name` on several accounts, by human id: an account with no row is not in
    the answer. The query runs once per chunk of at most `chunks.CHUNK` ids, as every IN list
    over ids does (hub/context/persistence.md 63ffb6dc), and none runs for no ids."""
    lo = t.limit_override.c
    found: dict[str, dict[str, Any]] = {}
    for ids in chunks(human_ids):
        rows = conn.execute(select(t.limit_override).where(lo.human_id.in_(ids), lo.name == name))
        for row in rows:
            found.setdefault(row.human_id, {})[row.name] = row
    return found


def project_overrides(conn: Connection, project_ids: list[str], name: str) -> dict[str, Any]:
    """The override row of `name` on each of several projects, by project id: a project with
    no row is not in the answer. One statement for every `chunks.CHUNK` ids, none for none."""
    lo = t.limit_override.c
    found: dict[str, Any] = {}
    for ids in chunks(project_ids):
        for row in conn.execute(
            select(t.limit_override).where(lo.project_id.in_(ids), lo.name == name)
        ):
            found[row.project_id] = row
    return found


def _number(value: object) -> int:
    from maity_hub import limits

    number = limits.cap_of(value)
    return BOUND if number is None else number


def account_of(project: Any, name: str, agent_owner_id: str | None) -> str | None:
    """The account whose override applies: the agent profile owner's for `max_instances`,
    the project owner's for the others, none for a project in an organisation's namespace."""
    if name == "max_instances":
        return agent_owner_id
    owner = str(project.owner_id)
    return owner if owner.startswith("hum-") else None


def ceiling(
    conn: Connection, name: str, project: Any, agent_owner_id: str | None = None
) -> Ceiling:
    """The ceiling in effect for `name` in `project`, first to last: the override on the
    project, the override on the account (`account_of`), the default ceiling."""
    on_project = overrides(conn, project_id=project.id, name=name)
    if name in on_project:
        return of_rows(name, on_project, {})
    account = account_of(project, name, agent_owner_id)
    on_account = {} if account is None else overrides(conn, human_id=account, name=name)
    return of_rows(name, on_project, on_account)


def of_rows(name: str, on_project: dict[str, Any], on_account: dict[str, Any]) -> Ceiling:
    """`ceiling` from override rows already read (`overrides`): the project's, then the
    account's that `account_of` names, then the default ceiling."""
    if name in on_project:
        return Ceiling(_number(on_project[name].value), "project_override")
    if name in on_account:
        return Ceiling(_number(on_account[name].value), "account_override")
    return Ceiling(DEFAULT_CEILINGS[name], "default")


def resolve(
    conn: Connection, name: str, project: Any, stored: int, agent_owner_id: str | None = None
) -> Limit:
    """The value in effect: `stored`, or the ceiling when that is lower (`source:
    "ceiling"`)."""
    return limit_of(name, ceiling(conn, name, project, agent_owner_id), stored)


def limit_of(name: str, cap: Ceiling, stored: int) -> Limit:
    """`resolve` from a ceiling already known (`of_rows`)."""
    if stored > cap.value:
        return Limit(name, cap.value, "ceiling", cap, stored)
    if stored == UNSET.get(name):
        source = "default"
    else:
        source = "agent_owner" if name == "max_instances" else "project"
    return Limit(name, stored, source, cap, stored)


def raise_of(limit: Limit, project: str, member_id: str | None = None) -> dict[str, Any] | None:
    """`raise` (§6.31): who can lift `limit.limit` and where, for the project of the full
    name `project` (`<owner>/<slug>`); None at the hub's bound."""
    if limit.limit >= BOUND:
        return None
    if limit.limit >= limit.ceiling.value:
        return {
            "right": "instance:admin",
            "path": f"/api/v1/admin/projects/{project}/limits",
            "field": limit.name,
        }
    if limit.name == "max_instances":
        return {
            "right": "agent_owner",
            "path": f"/api/v1/projects/{project}/members/{member_id}",
            "field": "team.max_instances",
        }
    return {
        "right": "project:admin",
        "path": f"/api/v1/projects/{project}",
        "field": f"policy.{limit.name}",
    }


def ceiling_view(limit: Limit, sees_value: bool) -> dict[str, Any]:
    """`ceiling`: its `value` only to a caller who holds the right that sets the value."""
    view: dict[str, Any] = {"source": limit.ceiling.source}
    if sees_value:
        view = {"value": limit.ceiling.value, **view}
    return view


def details(
    limit: Limit,
    count: int,
    project: str,
    *,
    sees_ceiling: bool,
    member_id: str | None = None,
) -> dict[str, Any]:
    """The quota details of a refusal by `limit` (§6.31). `member_id` puts the refusal in
    the scope of one membership (`member_agents_max`, `max_instances`), else the project."""
    scope: dict[str, Any] = (
        {"scope": "member", "member": member_id}
        if member_id is not None
        else {"scope": "project", "project": project}
    )
    return {
        "name": limit.name,
        "limit": limit.limit,
        "count": count,
        "max": limit.limit,
        **scope,
        "source": limit.source,
        "ceiling": ceiling_view(limit, sees_ceiling),
        "raise": raise_of(limit, project, member_id),
    }


def refuse(
    status: int,
    code: str,
    message: str,
    limit: Limit,
    count: int,
    project: str,
    *,
    sees_ceiling: bool,
    member_id: str | None = None,
    reason: str | None = None,
) -> Any:
    """The refusal of a quota (§6.31): `code` with the quota details of `limit` (`details`),
    after `reason` where the code is a general one (`forbidden`)."""
    from maity_hub.errors import ApiError

    quota = details(limit, count, project, sees_ceiling=sees_ceiling, member_id=member_id)
    return ApiError(status, code, message, {"reason": reason, **quota} if reason else quota)


def above_ceiling(fields: dict[str, str], ceiling: int) -> Any:
    """`invalid` for a value set above its ceiling (§6.31): `fields` names the field with
    `above_ceiling`, beside any other field of the same request that does not validate, and
    `ceiling` is the ceiling in effect."""
    from maity_hub.errors import ApiError

    return ApiError(
        400, "invalid", "the value is above its ceiling", {"fields": fields, "ceiling": ceiling}
    )
