"""The caps of the admin section Limits (docs/api.md §16.5): agent profiles and organisations
owned by a human, the live instances of all their profiles (`max_instances_per_human`, counted
and checked in `owner_instances`), projects in one namespace (a human's or an organisation's),
the aliases of one id (`max_aliases`, 1–8, never `unlimited`), the starred projects of one human
(`max_starred_per_human`, 1–1000, never `unlimited`), the attachment storage of each project,
of one human in one project and of the whole instance, and the reads one credential may make
per minute (`max_reads_per_minute`, 60–100000, read through `read_limits`' cache), each from the
environment, else from the instance admin, else its
default, by `instance_settings.effective`. A cap on an account is a whole number from 1 to
10000, a project's storage a number of bytes from 1 MiB to 1 PiB, the instance's from 1 GiB
to 1 PiB, either one or `unlimited`; the creations, moves and uploads the caps gate read the
effective value through `of`, and lowering one never deletes anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Select, func, or_, select

from maity_hub import attachments, principal_locks
from maity_hub import instance_settings as store
from maity_hub import tables as t
from maity_hub.config import CAP_RANGES, Settings
from maity_hub.errors import ApiError, invalid

UNLIMITED = "unlimited"
STORAGE = "max_attachment_storage"
PROJECT_STORAGE = "max_attachment_storage_per_project"
HUMAN_STORAGE = "max_attachment_storage_per_human"
ALIASES = "max_aliases"
STARRED = "max_starred_per_human"
READS = "max_reads_per_minute"
INSTANCES_PER_HUMAN = "max_instances_per_human"
# The default of `max_reads_per_minute` (§1.7, §16.5): about 3.6 times the highest sum of all
# clients' reads per minute measured on the hosted instance, 279 (hub/context/serving.md
# aaf47866).
READS_PER_MINUTE_DEFAULT = 1000
DEFAULTS: dict[str, object] = {
    "max_agents_per_human": 100,
    # Twice `max_agents_per_human`, the owner's decision (req-yht0tff059xq; context/scope.md
    # b5ee56c1): every profile the default allows can run as two instances.
    INSTANCES_PER_HUMAN: 200,
    "max_orgs_per_human": 5,
    "max_projects_per_owner": 10,
    ALIASES: 3,
    STARRED: 100,
    # 200 MiB with the files view, where a member sees and frees what they store (§8.7.1).
    PROJECT_STORAGE: 200 * 1024**2,
    HUMAN_STORAGE: 50 * 1024**2,
    READS: READS_PER_MINUTE_DEFAULT,
    STORAGE: UNLIMITED,
}
# The caps that have no `unlimited` (`out_of_range`): the aliases, whose 8 other bounds rest on
# (§6.25), and the stars, at most 1000 by the lead's decision of 2026-11-14 (§16.5).
BOUNDED = (ALIASES, STARRED)
NAMES = tuple(DEFAULTS)
READ_ONLY = (
    "humans_at_limit",
    "humans_at_instance_limit",
    "humans_at_org_limit",
    "owners_at_project_limit",
    "names_at_alias_limit",
    "attachment_storage_used",
)
RANGES = CAP_RANGES  # one table with the environment's bounds (config.py)


def in_range(value: object, low: int, high: int) -> bool:
    """A whole number (not a boolean) from `low` to `high`: the check of every cap's number,
    here and on the overrides (`limit_overrides`)."""
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def cap_of(value: object) -> int | None:
    """A stored or configured cap as a number, None for `unlimited`."""
    return None if value == UNLIMITED else int(str(value))


def _checker(name: str) -> Any:
    low, high = RANGES[name]

    def check(value: object) -> object | None:
        """The value to store, or None when it is no cap."""
        if value == UNLIMITED:
            return None if name in BOUNDED else value
        return value if in_range(value, low, high) else None

    return check


CHECKS = {name: _checker(name) for name in NAMES}
store.register(*(store.Setting(f"limits.{name}", CHECKS[name], DEFAULTS[name]) for name in NAMES))


def resolve(conn: Connection, hub: Settings | None) -> dict[str, tuple[Any, str]]:
    """(value, source) of every cap. `hub` None: the environment sets none of them, for a
    caller that has looked at the environment's value itself (`read_limits.instance_value`)."""
    stored = store.stored(conn, "limits")
    return {
        name: store.effective(f"limits.{name}", None if hub is None else getattr(hub, name), stored)
        for name in NAMES
    }


def of(conn: Connection, hub: Settings | None, name: str) -> int | None:
    """The cap in force, None for `unlimited`."""
    return cap_of(resolve(conn, hub)[name][0])


def bounded(conn: Connection, hub: Settings | None, name: str) -> int:
    """A cap with no `unlimited` in force (§16.5): `max_aliases` or `max_starred_per_human`
    (§5.1 "Stars"; no account override yet, §16.5.1). Without the hub's settings (a request
    the hub closes itself) the environment is not known here, so the admin's value or the
    default applies."""
    assert name in BOUNDED
    env = None if hub is None else getattr(hub, name)
    return int(store.effective(f"limits.{name}", env, store.stored(conn, "limits"))[0])


def for_account(
    conn: Connection, name: str, owner_id: str, instance_value: int | None
) -> tuple[int | None, str]:
    """(cap, source) of an account value for one human (§16.5.1): the instance admin's
    override on their account first, whatever the instance's value's source, else
    `instance_value`; None is no cap. An organisation has no account override."""
    from maity_hub import ceilings

    row = None
    if owner_id.startswith("hum-"):
        row = ceilings.overrides(conn, human_id=owner_id, name=name).get(name)
    if row is None:
        return instance_value, "instance"
    return cap_of(row.value), "account_override"


def project_storage(conn: Connection, hub: Settings, project_id: str) -> int | None:
    """`max_attachment_storage_per_project` for one project (§16.5.1): the instance admin's
    override on the project before the instance's value from any source, the environment
    included; None is no cap."""
    from maity_hub import ceilings

    row = ceilings.overrides(conn, project_id=project_id, name=PROJECT_STORAGE).get(PROJECT_STORAGE)
    if row is None:
        return of(conn, hub, PROJECT_STORAGE)
    return cap_of(row.value)


def project_storages(
    conn: Connection, hub: Settings, project_ids: list[str]
) -> dict[str, int | None]:
    """`project_storage` for several projects, by project id: their overrides in one read,
    and the instance's value once, only when a project has none."""
    from maity_hub import ceilings

    rows = ceilings.project_overrides(conn, project_ids, PROJECT_STORAGE)
    instance: list[int | None] = []
    found: dict[str, int | None] = {}
    for project_id in project_ids:
        row = rows.get(project_id)
        if row is not None:
            found[project_id] = cap_of(row.value)
            continue
        if not instance:
            instance.append(of(conn, hub, PROJECT_STORAGE))
        found[project_id] = instance[0]
    return found


def human_storage(conn: Connection, hub: Settings, human_id: str) -> tuple[int | None, str]:
    """(cap, source) of `max_attachment_storage_per_human` for one human (§8.7.1, §16.5.1), as
    `attachment_quota` names its source: `account_override`, else `instance` for the
    instance's value from any source; None is no cap."""
    return for_account(conn, HUMAN_STORAGE, human_id, of(conn, hub, HUMAN_STORAGE))


def human_storage_shown(conn: Connection, hub: Settings, human_id: str) -> tuple[Any, str]:
    """(value, source) of `max_attachment_storage_per_human` for one human as the account's
    limits show it (§16.5.1): the override with `account_override`, else the instance's value
    with `default`, `env` or `admin`. The value is `unlimited` or bytes."""
    from maity_hub import ceilings

    row = ceilings.overrides(conn, human_id=human_id, name=HUMAN_STORAGE).get(HUMAN_STORAGE)
    if row is not None:
        return row.value, "account_override"
    value, source = resolve(conn, hub)[HUMAN_STORAGE]
    return value, source


def _refusal(code: str, message: str) -> Callable[[int, int, str], ApiError]:
    def refusal(limit: int, count: int, source: str = "instance") -> ApiError:
        return ApiError(409, code, message, {"limit": limit, "count": count, "source": source})

    return refusal


agent_limit = _refusal("agent_limit", "the human holds as many agent profiles as allowed")
org_limit = _refusal("org_limit", "the human owns as many organisations as allowed")
project_limit = _refusal("project_limit", "the namespace holds as many projects as allowed")


@dataclass(frozen=True)
class Cap:
    """A cap on what one owner holds (§16.5): its name, the rows it counts as a query of one
    column (the owner's id), the same query for the gate and for the admin's count in `view`,
    and its refusal."""

    name: str
    rows: Callable[[], Select[Any]]
    refusal: Callable[[int, int, str], ApiError]


# Agent profiles not deleted, by their owner.
AGENTS = Cap(
    "max_agents_per_human",
    lambda: select(t.agent_profile.c.owner_id).where(t.agent_profile.c.deleted_at.is_(None)),
    agent_limit,
)
# The owners of organisations not deleted, once per organisation.
ORGS = Cap(
    "max_orgs_per_human",
    lambda: select(t.org_member.c.human_id)
    .join(t.org, t.org.c.id == t.org_member.c.org_id)
    .where(t.org_member.c.role == "owner", t.org.c.deleted_at.is_(None)),
    org_limit,
)
# Every project of a namespace, archived ones included.
PROJECTS = Cap("max_projects_per_owner", lambda: select(t.project.c.owner_id), project_limit)


def lock_owner(conn: Connection, owner_id: str) -> None:
    """`SELECT … FOR UPDATE` on the owner's row, the human's or the organisation's."""
    table = t.human if owner_id.startswith("hum-") else t.org
    principal_locks.lock_row(conn, table, owner_id)


def refuse_over(
    conn: Connection, cap: Cap, owner_id: str, limit: int | None, *, locked: bool = False
) -> None:
    """`cap`'s refusal when `owner_id` holds `limit` of its rows or more; nothing under
    `unlimited`. `limit` is the instance's value; an override on a human owner's account comes
    first (§16.5.1). Under a cap the owner's row is locked for the count, after the override
    is read, so that two creations at `limit - 1` give one success and one refusal. `locked`:
    the caller has locked it already, before the override (`orgs.create`, which locks it
    whatever the cap)."""
    limit, source = for_account(conn, cap.name, owner_id, limit)
    if limit is None:
        return
    if not locked:
        lock_owner(conn, owner_id)
    rows = cap.rows()
    mine = rows.where(rows.selected_columns[0] == owner_id).subquery()
    count = int(conn.execute(select(func.count()).select_from(mine)).scalar_one())
    if count >= limit:
        raise cap.refusal(limit, count, source)


def refuse_project_over(conn: Connection, owner_id: str, limit: int | None) -> None:
    """`project_limit` when the namespace owner `owner_id` (a human or an organisation) holds
    `limit` projects or more, archived ones included; nothing under `unlimited`. Two creations
    or moves at `limit - 1` give one project and one `project_limit`; a caller that locks an
    organisation before a project has locked it already (§6.26)."""
    refuse_over(conn, PROJECTS, owner_id, limit)


def _owners_at(conn: Connection, per_owner: Any, limit: int | None) -> int:
    """The owners (humans, organisations, agent profiles or projects) with at least `limit` of
    the rows `per_owner` selects (a query of one column, the owner's id); 0 under
    `unlimited`."""
    if limit is None:
        return 0
    counted = per_owner.group_by(*per_owner.selected_columns).having(func.count() >= limit)
    return int(conn.execute(select(func.count()).select_from(counted.subquery())).scalar_one())


def view(conn: Connection, hub: Settings) -> dict[str, Any]:
    from maity_hub import owner_instances  # it reads this module's values

    values = resolve(conn, hub)  # the one read of the stored limits

    def value(name: str) -> int | None:
        return cap_of(values[name][0])

    # A namespace owner whose account or organisation is deleted keeps its archived projects
    # (account_deletion.py), but creates nothing more: it is not counted at the limit.
    namespaces = PROJECTS.rows().where(
        or_(
            t.project.c.owner_id.in_(select(t.human.c.id).where(t.human.c.deleted_at.is_(None))),
            t.project.c.owner_id.in_(select(t.org.c.id).where(t.org.c.deleted_at.is_(None))),
        )
    )
    return {
        "max_agents_per_human": _answer(values["max_agents_per_human"]),
        "humans_at_limit": _owners_at(conn, AGENTS.rows(), value(AGENTS.name)),
        INSTANCES_PER_HUMAN: _answer(values[INSTANCES_PER_HUMAN]),
        # By the owner's count, against the instance's value: an account override not applied.
        "humans_at_instance_limit": owner_instances.humans_at(conn, value(INSTANCES_PER_HUMAN)),
        "max_orgs_per_human": _answer(values["max_orgs_per_human"]),
        "humans_at_org_limit": _owners_at(conn, ORGS.rows(), value(ORGS.name)),
        "max_projects_per_owner": _answer(values["max_projects_per_owner"]),
        "owners_at_project_limit": _owners_at(conn, namespaces, value(PROJECTS.name)),
        ALIASES: _answer(values[ALIASES]),
        # A cap with no `unlimited`, as `bounded` reads it from the same values.
        "names_at_alias_limit": _names_at(conn, int(values[ALIASES][0])),
        # No count beside it: the stars are private, nobody counts them (§5.1, §16.5).
        STARRED: _answer(values[STARRED]),
        PROJECT_STORAGE: _answer(values[PROJECT_STORAGE]),
        # No count beside it: what one human holds is in the files view (§8.7.1, §16.5).
        HUMAN_STORAGE: _answer(values[HUMAN_STORAGE]),
        READS: _answer(values[READS]),
        STORAGE: _answer(values[STORAGE]),
        "attachment_storage_used": attachments.used(conn),
    }


def _names_at(conn: Connection, limit: int) -> int:
    """The humans, organisations, agent profiles and projects holding `limit` aliases or more
    (§16.5); a deleted profile's retired aliases do not count."""
    alias = t.handle_alias.c
    owner = func.coalesce(alias.human_id, alias.org_id, alias.agent_id).label("owner")
    handles = select(owner).where(alias.live.is_(True))
    projects = select(t.project_alias.c.project_id)
    return _owners_at(conn, handles, limit) + _owners_at(conn, projects, limit)


def _answer(resolved: tuple[Any, str]) -> dict[str, Any]:
    return {"value": resolved[0], "source": resolved[1]}


def patch(conn: Connection, hub: Settings, body: dict[str, Any], by: str) -> None:
    """All of the body or nothing; `invalid` names each refused field. `null` restores the
    default (§16.2). A value outside its range is `out_of_range`, as on the limits of one
    project or account (§16.5.1)."""
    errors: dict[str, str] = {}
    changes: dict[str, object] = {}
    for name, value in body.items():
        if name in READ_ONLY:
            errors[name] = "read_only"
        elif name not in NAMES:
            errors[name] = "extra_forbidden"
        elif getattr(hub, name) is not None:
            errors[name] = "set_by_environment"
        elif value is None:
            changes[name] = None
        elif CHECKS[name](value) is None:
            errors[name] = "out_of_range"
        else:
            changes[name] = value
    if errors:
        raise invalid(errors)
    for name, value in changes.items():
        store.put(conn, f"limits.{name}", value, by)
