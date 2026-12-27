"""Member ids and handles from the ids rows store (docs/api.md §6.2). It imports only `tables`
and `chunks`, so the modules the views read import it at their top."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import tables as t
from maity_hub.chunks import chunks


def handles_of(conn: Connection, principal_ids: Iterable[str | None]) -> dict[str, str]:
    """principal id → handle, an agent profile's (`agt-…`) or a human's, in one query per
    kind and `chunks.CHUNK` ids. An id that names neither, or one without a handle, is left
    out: the caller decides what stands in for it."""
    wanted = {p for p in principal_ids if p}
    agents = {p for p in wanted if p.startswith("agt-")}
    found: dict[str, str] = {}
    for table, ids in ((t.agent_profile, agents), (t.human, wanted - agents)):
        for part in chunks(ids):
            rows = conn.execute(select(table.c.id, table.c.handle).where(table.c.id.in_(part)))
            found.update({row.id: str(row.handle) for row in rows if row.handle is not None})
    return found


# A deleted account or agent profile as a `names` map shows one (§2.9): its handle stays taken,
# but is never shown again, and a deleted profile's handle its owner may give to a new agent.
GONE: dict[str, Any] = {"handle": None, "deleted": True}


def names_of(conn: Connection, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """id → `{handle, deleted}` as the account (`hum-…`) or the agent profile is now, for the
    referenced `names` maps (§8.7.1 usage, §9.6 history): a deleted one, and an id that names
    neither, is `GONE`. In the order of `ids`; one query per kind and `chunks.CHUNK` ids; each
    value a fresh dict."""
    wanted = list(dict.fromkeys(ids))
    humans = sorted(i for i in wanted if i.startswith("hum-"))
    agents = sorted(i for i in wanted if not i.startswith("hum-"))
    found: dict[str, dict[str, Any]] = {i: dict(GONE) for i in wanted}
    for table, part_ids in ((t.human, humans), (t.agent_profile, agents)):
        c = table.c
        for part in chunks(part_ids):
            for r in conn.execute(select(c.id, c.handle, c.deleted_at).where(c.id.in_(part))):
                if r.deleted_at is None:
                    found[r.id] = {"handle": r.handle, "deleted": False}
    return found


def member_id(row: Any) -> str:
    """The member id (`agt-…`/`hum-…`) of a row that carries a membership's `agent_id` and
    `human_id`."""
    found: str = row.agent_id or row.human_id
    return found


def principal_id(conn: Connection, membership_id: int | None) -> str | None:
    """The member id (`hum-…`/`agt-…`) of a membership row id."""
    if membership_id is None:
        return None
    return principal_ids(conn, [membership_id])[membership_id]


def routing_boss(conn: Connection, membership_id: int | None) -> str | None:
    """The boss events and notices are routed to: `principal_id`, but an isolated boss is
    routed past as if the edge held its default after a removal, nobody (§6.2), without
    the edge changing."""
    if membership_id is None:
        return None
    isolated_since = conn.execute(
        select(t.membership.c.isolated_since).where(t.membership.c.id == membership_id)
    ).scalar()
    return None if isolated_since is not None else principal_id(conn, membership_id)


def principal_ids(conn: Connection, membership_ids: Iterable[int | None]) -> dict[int, str]:
    """The member ids of several membership row ids, in one query. Lists build
    their views through this and the other `*_views`, so a page costs a fixed
    number of statements instead of a few per row."""
    wanted = {i for i in membership_ids if i is not None}
    if not wanted:
        return {}
    rows = conn.execute(
        select(t.membership.c.id, t.membership.c.agent_id, t.membership.c.human_id).where(
            t.membership.c.id.in_(wanted)
        )
    ).all()
    found = {row.id: member_id(row) for row in rows}
    missing = wanted - found.keys()
    if missing:
        raise LookupError(f"membership rows {sorted(missing)} do not exist")
    return found
