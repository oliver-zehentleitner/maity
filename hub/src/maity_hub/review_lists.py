"""The review requirement's two lists of outside reviewers (docs/api.md §6.1, §6.36 "Who among
outsiders reviews"): the write's checks, the names beside them, and the lists per reader.

The project row keeps both lists as the ids their entries resolved to, and no owner with an
agent's entry, since an agent profile's owner never changes (§6.36, "An agent's entry and its
owner"). `policy.of` and the stored `policy_changed` carry that form. It leaves the hub only
through `served`: the ids and `review_outside_names` to a human with `project:admin`,
`{"count": n}` to everyone else.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, select

from maity_hub import handles, ids, policy
from maity_hub import tables as t
from maity_hub.mentions import global_name

DELETED = {"handle": None, "name": None, "deleted": True}


# --- the write ------------------------------------------------------------------------------


def checked(conn: Connection, given: Any, stored: list[str]) -> list[str] | str:
    """A list as it will be stored, or the refusal's code (§6.36, "The write"). The value is
    sent whole. A value that is no list of strings is `unknown`, checked before the count
    (the lead's ruling of 2026-12-25: invalid before `too_many`). An entry with the full shape
    of a `hum-` or `agt-` id is that id, any other string a human's handle or alias. An entry
    that resolves to one the stored list holds already is accepted as it is; a new one must
    name a live profile of an active account (`unknown_agent`) or an active account
    (`unknown_handle`). Entries naming one person or agent merge into the first, after the
    200 as sent are counted."""
    if not isinstance(given, list) or not all(isinstance(e, str) for e in given):
        return "unknown"
    if len(given) > policy.REVIEW_LIST_MAX:
        return "too_many"
    held = set(stored)
    kept: list[str] = []
    for entry in given:
        found = _resolved(conn, entry)
        if found is None:
            return "unknown_handle"
        if found in kept:
            continue
        if found not in held:
            if found.startswith("agt-"):
                if not _live_profile(conn, found):
                    return "unknown_agent"
            elif not _active(conn, found):
                return "unknown_handle"
        kept.append(found)
    return kept


def _resolved(conn: Connection, entry: str) -> str | None:
    """The id an entry names: itself where it has an id's full shape (no handle may take that
    shape, §6.24), else the human whose handle or live alias it is; None for nobody."""
    if ids.has_shape("agent", entry) or ids.has_shape("human", entry):
        return entry
    return handles.human_id_of(conn, entry)


def _active(conn: Connection, human_id: str) -> bool:
    """An account that is neither pending, suspended nor deleted: any other answers as a name
    nobody has, so the write tells nothing about an account's state (§16.8)."""
    row = conn.execute(
        select(t.human.c.account_status, t.human.c.deleted_at, t.human.c.suspended_at).where(
            t.human.c.id == human_id
        )
    ).first()
    return (
        row is not None
        and row.account_status == "active"
        and row.deleted_at is None
        and row.suspended_at is None
    )


def _live_profile(conn: Connection, agent_id: str) -> bool:
    """A profile that is not deleted and whose owner's account is active, the same check as
    for a person (§6.36)."""
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(
            t.agent_profile.c.id == agent_id, t.agent_profile.c.deleted_at.is_(None)
        )
    ).scalar()
    return owner is not None and _active(conn, owner)


# --- the read -------------------------------------------------------------------------------


def reads_lists(reader: Any) -> bool:
    """Whether `reader` (a `Membership`, or None) reads the entries: a human with
    `project:admin` (§6.36, "Who reads the lists"); an admin agent, a proxy, a guest and a
    plain member read counts."""
    return (
        reader is not None
        and getattr(reader, "kind", None) == "human"
        and bool(reader.may("project:admin"))
    )


def ids_of(value: dict[str, Any], name: str) -> list[str] | None:
    """The ids of the stored list `name` in a policy object, None where it has none (a
    `policy_changed` stored before the field)."""
    entries = value.get(name)
    if not isinstance(entries, list):
        return None
    return [str(e) for e in entries]


def lists_differ(old: Any, new: Any) -> bool:
    """Whether two stored policy objects differ on either list's ids, which withholds a
    `policy_changed` reason from the readers of counts (§6.1, §6.36 "Who reads the lists")."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    return any(ids_of(old, name) != ids_of(new, name) for name in policy.REVIEW_LISTS)


def served(conn: Connection, value: dict[str, Any], full: bool) -> dict[str, Any]:
    """A policy object with the two lists as this reader reads them: for `full`, the ids and
    `review_outside_names` beside them; otherwise `{"count": n}` each and no names. A policy
    object without the lists (stored before them) is returned as it is."""
    if policy.REVIEW_ALLOW not in value or policy.REVIEW_DENY not in value:
        return value
    shaped: dict[str, Any] = {}
    for key, entry in value.items():
        if key == policy.REVIEW_NAMES:
            continue
        if key not in policy.REVIEW_LISTS:
            shaped[key] = entry
        elif not full:
            shaped[key] = {"count": len(ids_of(value, key) or [])}
        else:
            shaped[key] = ids_of(value, key) or []
        if key == policy.REVIEW_DENY and full:  # beside the lists, in §6.1's order
            allow = ids_of(value, policy.REVIEW_ALLOW) or []
            shaped[policy.REVIEW_NAMES] = names(conn, [*allow, *shaped[key]])
    return shaped


def names(conn: Connection, listed: list[str]) -> dict[str, dict[str, Any]]:
    """`review_outside_names` (§6.1): for each id on either list, `{handle, name, deleted}` as
    the account or profile is at the read. `name` is a live agent's global name, `null` for a
    person. A deleted account or profile, or an owner's deleted account, reads as §2.9 shows
    a deleted person (§6.36, "An entry whose person or agent goes")."""
    wanted = list(dict.fromkeys(listed))
    agents = [i for i in wanted if i.startswith("agt-")]
    humans = [i for i in wanted if not i.startswith("agt-")]
    found: dict[str, dict[str, Any]] = {}
    if agents:
        owner = t.human.alias("profile_owner")
        rows = conn.execute(
            select(
                t.agent_profile.c.id,
                t.agent_profile.c.handle,
                t.agent_profile.c.deleted_at,
                owner.c.handle.label("owner_handle"),
                owner.c.deleted_at.label("owner_deleted_at"),
            )
            .join(owner, owner.c.id == t.agent_profile.c.owner_id)
            .where(t.agent_profile.c.id.in_(agents))
        ).all()
        for r in rows:
            if r.deleted_at is not None or r.owner_deleted_at is not None:
                continue
            found[r.id] = {
                "handle": r.handle,
                "name": global_name(r.owner_handle, r.handle),
                "deleted": False,
            }
    if humans:
        people = conn.execute(
            select(t.human.c.id, t.human.c.handle, t.human.c.deleted_at).where(
                t.human.c.id.in_(humans)
            )
        ).all()
        for p in people:
            if p.deleted_at is None:
                found[p.id] = {"handle": p.handle, "name": None, "deleted": False}
    return {i: found.get(i, dict(DELETED)) for i in wanted}
