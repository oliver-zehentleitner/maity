"""The instance admin's limits for one project or one human account (docs/api.md §16.5.1).

On a project: the ceilings of its four values (§6.31) and its attachment storage. On an
account: the ceilings of the same four values for the projects the human owns (`max_instances`
for the agent profiles the human owns) and the account values of §16.5. Each is a whole
number within its range, `unlimited`, or `null`, which removes the override. One row per
value set (`limit_override`); no row is the instance's value or the default ceiling.

`max_starred_per_human` is not here yet: the hub keeps stars (§5.1), bounded by the instance's
value alone, and a `PATCH` naming it is `extra_forbidden`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, delete, insert, select

from maity_hub import ceilings, clock, events, limits, write_guard
from maity_hub import tables as t
from maity_hub.clock import ts
from maity_hub.config import Settings
from maity_hub.errors import invalid, not_found
from maity_hub.principals import handles_of

UNLIMITED = ceilings.UNLIMITED
# The lowest value of each of the four (§6.31): a project may hold no placement and let no
# member bring an agent, but a claim limit and an instance limit start at 1.
LOWEST = {"max_placements": 0, "member_agents_max": 0, "max_open_claims": 1, "max_instances": 1}
# `max_instances_per_human` is the instance's value for this human, apart from the account
# override of `max_instances` above, which lifts the ceiling of each membership's own value:
# neither raises the other (§16.5.1).
ACCOUNT_VALUES = (
    "max_agents_per_human",
    limits.INSTANCES_PER_HUMAN,
    "max_orgs_per_human",
    "max_projects_per_owner",
    limits.HUMAN_STORAGE,  # the human's share in every project (§8.7.1)
)
# The four values up to the hub's bound, the storage and account values in the instance's own
# ranges (`limits.RANGES`).
RANGES: dict[str, tuple[int, int]] = {
    **{name: (LOWEST[name], ceilings.BOUND) for name in ceilings.VALUES},
    **{name: limits.RANGES[name] for name in (limits.PROJECT_STORAGE, *ACCOUNT_VALUES)},
}
ON_PROJECT = (*ceilings.VALUES, limits.PROJECT_STORAGE)
ON_ACCOUNT = (*ceilings.VALUES, *ACCOUNT_VALUES)


def _valid(name: str, value: object) -> bool:
    return value == UNLIMITED or limits.in_range(value, *RANGES[name])


def _lock(conn: Connection, *, project_id: str | None, human_id: str | None) -> None:
    """The row the overrides hang on, `FOR UPDATE`, before the first write: the project's, or
    the human's after their `account_lock` shared (the order of `write_guard`, as an admin's
    change of another account takes it). Two `PATCH`es of one field otherwise both delete the
    row that is not there yet and both insert, and the second fails on the unique key (500 on
    PostgreSQL); under the lock the second waits and replaces the first's row. A deletion of
    the account holds `account_lock` exclusively: a `PATCH` waiting for it finds the account
    gone, `not_found`, as before the wait. SQLite's `BEGIN IMMEDIATE` serialises it anyway."""
    if project_id is not None:
        events.lock_project(conn, project_id)
        return
    assert human_id is not None
    write_guard.share(conn, human_id)
    deleted = conn.execute(
        select(t.human.c.deleted_at).where(t.human.c.id == human_id).with_for_update()
    ).first()
    if deleted is None or deleted.deleted_at is not None:
        raise not_found()


def patch(
    conn: Connection,
    body: dict[str, Any],
    by: str,
    *,
    project_id: str | None = None,
    human_id: str | None = None,
) -> None:
    """All of the body or nothing; `invalid` names each refused field. `null` removes the
    override, and a body names only the fields it changes."""
    names = ON_PROJECT if project_id is not None else ON_ACCOUNT
    errors: dict[str, str] = {}
    for name, value in body.items():
        if name not in names:
            errors[name] = "extra_forbidden"
        elif value is not None and not _valid(name, value):
            errors[name] = "out_of_range"
    if errors:
        raise invalid(errors)
    _lock(conn, project_id=project_id, human_id=human_id)
    target = ceilings.on(project_id=project_id, human_id=human_id)
    for name, value in body.items():
        conn.execute(delete(t.limit_override).where(target, t.limit_override.c.name == name))
        if value is None:
            continue
        conn.execute(
            insert(t.limit_override).values(
                project_id=project_id,
                human_id=human_id,
                name=name,
                value=value,
                updated_at=clock.now(),
                updated_by=by,
            )
        )


def _handles(conn: Connection, rows: dict[str, Any]) -> dict[str, str]:
    """The handles of the humans who set `rows`, in one statement (`principals.handles_of`)."""
    return handles_of(conn, (row.updated_by for row in rows.values()))


def _field(handles: dict[str, str], row: Any, value: object, source: str) -> dict[str, Any]:
    by = None
    if row is not None and row.updated_by is not None:
        by = {"kind": "human", "id": row.updated_by, "handle": handles.get(row.updated_by)}
    return {
        "override": None if row is None else row.value,
        "value": value,
        "source": source,
        "updated_by": by,
        "updated_at": None if row is None else ts(row.updated_at),
    }


def project_view(conn: Connection, hub: Settings, project: Any) -> dict[str, Any]:
    """`GET /admin/projects/{owner}/{slug}/limits`: each field as `{override, value, source,
    updated_by, updated_at}`. `max_instances` has no single account here: its value is the
    project override's or the default ceiling. The ceilings come from the project's rows and
    the project owner's account rows, each read once (`ceilings.of_rows`)."""
    rows = ceilings.overrides(conn, project_id=project.id)
    owner = ceilings.account_of(project, "max_placements", None)  # the project owner's account
    on_account = {} if owner is None else ceilings.overrides(conn, human_id=owner)
    handles = _handles(conn, rows)
    view: dict[str, Any] = {}
    for name in ceilings.VALUES:
        cap = ceilings.of_rows(name, rows, {} if name == "max_instances" else on_account)
        view[name] = _field(handles, rows.get(name), cap.value, cap.source)
    storage = rows.get(limits.PROJECT_STORAGE)
    if storage is not None:
        view[limits.PROJECT_STORAGE] = _field(handles, storage, storage.value, "project_override")
    else:
        value, source = limits.resolve(conn, hub)[limits.PROJECT_STORAGE]
        view[limits.PROJECT_STORAGE] = _field(handles, None, value, source)
    return view


def account_view(conn: Connection, hub: Settings, human_id: str) -> dict[str, Any]:
    """`GET /admin/users/{id}/limits`: the same fields for one account."""
    rows = ceilings.overrides(conn, human_id=human_id)
    handles = _handles(conn, rows)
    view: dict[str, Any] = {}
    for name in ceilings.VALUES:
        cap = ceilings.of_rows(name, {}, rows)
        view[name] = _field(handles, rows.get(name), cap.value, cap.source)
    instance = limits.resolve(conn, hub)
    for name in ACCOUNT_VALUES:
        row = rows.get(name)
        if row is None:
            value, source = instance[name]
            view[name] = _field(handles, None, value, source)
        else:
            view[name] = _field(handles, row, row.value, "account_override")
    return view
