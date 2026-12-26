"""Handles and their aliases (docs/api.md §6.24).

A human, an organisation or an agent profile has a fixed id and a handle that can change; a
handle given up stays with the id as an alias, which nobody else can take. A handle is unique
among all humans and organisations, and among the live profiles of one owner (§6.3). An
organisation's creation and a new agent profile (`POST /agents`, a join, a pickup:
`routes.agents.create_profile`) ask `ensure_free`, which takes the handle's lock; registration
takes the lock itself and asks `refusal`, the same answer collected per field; a rename is
`rename`. Two paths keep their own reading under
the same lock (`lock`, then `holder`): the operator's `owner create`, which is not held to the
length nor to the instance's names (§11.4) and answers on the console, and a placement, which
tells a placement's reservation apart in its answer (§15.5). The words nobody may take are
`paths.handle_reserved`, which each of those paths asks too.

The lock is a row per (scope, handle) in `handle_lock`, taken after the renamed id's own row: two
claims of one handle in one scope run one after the other, and the second sees the first's
result. Nothing reads under it, and a rename of another handle never waits for it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, true, update
from sqlalchemy.exc import IntegrityError

from maity_hub import clock, db, mentions, namespace, paths, ratelimit
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.models import HANDLE_PATTERN

RENAME_LIMIT = 3
RENAME_WINDOW = timedelta(hours=24)
HUMANS = "human"  # the scope of every human's handle
# The handle's syntax, compiled once for every module that checks one (§6.24); the request
# models check the same pattern (`models.HANDLE_PATTERN`).
FORMAT = re.compile(HANDLE_PATTERN)
# MAITY_FORGE_INSTANCE_NAMESPACES (§11.4), set when the hub starts: a listed name nobody carries
# is held for the operator, so that nobody else can register it and be read with its token.
_instance_names: frozenset[str] = frozenset()


def hold_instance_names(names: frozenset[str]) -> None:
    """The operator's own namespaces, from the settings (§11.4)."""
    global _instance_names
    _instance_names = names


def held_for_instance(conn: Connection, handle: str) -> bool:
    """Whether a human's or an organisation's `handle` is a listed name that is neither the
    handle nor an alias of any id (§11.4): `reserved` while it is listed. An alias needs no
    hold, it is never another's (§6.24), and its own id may take it back."""
    return handle in _instance_names and holder(conn, HUMANS, handle) is None


def fixed_reserved(handle: str) -> bool:
    """Whether a human's `handle` hits one of §2.7.4's fixed reservations, looking nothing up:
    a first segment or a product word of §16.11, five characters or fewer, or a name the
    operator lists for the instance token (§11.4). The provider sign-up's suggestion and its
    `POST` under `allowlist` and `closed` ask this alone; whether a listed name is somebody's
    handle already, as whether any handle is taken, is the completion's answer (§2.11.3)."""
    return paths.handle_reserved(handle, of_agent=False) or handle in _instance_names


def unserved_instance_names(conn: Connection, names: frozenset[str]) -> tuple[list[str], list[str]]:
    """The listed `names` the hub warns about at start (§11.4): those held because nobody has
    them, and those that are only an alias, whose namespace is not served under that name. Given
    from the settings, not the held set: the parent of several workers checks before any app
    (and so `hold_instance_names`) exists."""
    held, aliases = [], []
    for name in sorted(names):
        found = holder(conn, HUMANS, name)
        if found is None:
            held.append(name)
        elif namespace.current_handle(conn, found) != name:
            aliases.append(name)
    return held, aliases


def _alias_id() -> Any:
    """The id an alias belongs to, whichever of its three columns holds it."""
    c = t.handle_alias.c
    return func.coalesce(c.human_id, c.org_id, c.agent_id).label("owner")


def scope_of(owner_id: str | None) -> str:
    """Where a handle is unique: all humans (`None`), or one owner's profiles."""
    return HUMANS if owner_id is None else owner_id


def aliases(
    conn: Connection, ids: Iterable[str], *, include_retired: bool = False
) -> dict[str, list[str]]:
    """Per id its aliases, oldest first (the order the handles were given up); `[]` for none.
    A deleted profile's aliases are retired (`live` NULL, they left its owner's scope): only
    the tombstone's own view asks for them, which keeps them for the record (§6.3, §6.24)."""
    wanted = set(ids)
    found: dict[str, list[str]] = {i: [] for i in wanted}
    if not wanted:
        return found
    rows = conn.execute(
        select(_alias_id(), t.handle_alias.c.handle)
        .where(
            _alias_id().in_(wanted),
            true() if include_retired else t.handle_alias.c.live.is_(True),
        )
        .order_by(t.handle_alias.c.id)
    )
    for row in rows:
        found[row.owner].append(row.handle)
    return found


def human_id_of(conn: Connection, handle: str) -> str | None:
    """The human whose current handle or alias is `handle`: unique among all humans (§6.24)."""
    found = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).scalar()
    if found is None:
        found = conn.execute(
            select(t.handle_alias.c.human_id).where(
                t.handle_alias.c.scope == HUMANS,
                t.handle_alias.c.handle == handle,
                t.handle_alias.c.live.is_(True),
            )
        ).scalar()
    return None if found is None else str(found)


def org_id_of(conn: Connection, handle: str) -> str | None:
    """The organisation whose current handle or alias is `handle`, a deleted one's included:
    both stay reserved for good (§6.24, §6.26)."""
    found = conn.execute(select(t.org.c.id).where(t.org.c.handle == handle)).scalar()
    if found is None:
        found = conn.execute(
            select(t.handle_alias.c.org_id).where(
                t.handle_alias.c.scope == HUMANS,
                t.handle_alias.c.handle == handle,
                t.handle_alias.c.live.is_(True),
            )
        ).scalar()
    return None if found is None else str(found)


# The handle of one principal, as stored on its row: a deleted account's and a deleted
# profile's included, their rows stay (§2.9, §6.3). The plain form answers None for an id that
# names no row and the caller picks what stands in for it; the `_required` form raises
# `NoResultFound` there, for a caller whose id is known to exist. Several ids at once:
# `principals.handles_of`, one statement per table (human, agent profile) for each `chunks.CHUNK`
# (500) ids of that kind, so a batch above 500 ids of one kind sends more than one.


def _of(conn: Connection, table: Any, row_id: str, *, required: bool) -> str | None:
    found = conn.execute(select(table.c.handle).where(table.c.id == row_id))
    handle = found.scalar_one() if required else found.scalar()
    return None if handle is None else str(handle)


def of_human(conn: Connection, human_id: str) -> str | None:
    return _of(conn, t.human, human_id, required=False)


def of_agent(conn: Connection, agent_id: str) -> str | None:
    return _of(conn, t.agent_profile, agent_id, required=False)


def of(conn: Connection, principal_id: str) -> str | None:
    """An agent profile's (`agt-…`) or a human's handle, as `principals.handles_of` tells them."""
    if principal_id.startswith("agt-"):
        return of_agent(conn, principal_id)
    return of_human(conn, principal_id)


def named(conn: Connection, principal_id: str) -> str:
    """How a text a human reads names a member (`rules.NAMING`): its handle, the member id
    only when it has none."""
    return of(conn, principal_id) or principal_id


def of_member(conn: Connection, row: Any) -> str | None:
    """The handle of a row that carries a membership's `agent_id` and `human_id`."""
    if row.agent_id is not None:
        return of_agent(conn, row.agent_id)
    return of_human(conn, row.human_id)


def of_human_required(conn: Connection, human_id: str) -> str:
    return str(_of(conn, t.human, human_id, required=True))


def of_agent_required(conn: Connection, agent_id: str) -> str:
    return str(_of(conn, t.agent_profile, agent_id, required=True))


def lock(conn: Connection, scope: str, handle: str) -> None:
    """Take the lock of `handle` in `scope`, making its row first when there is none."""
    db.ensure_row(conn, t.handle_lock, {"scope": scope, "handle": handle})


def holder(conn: Connection, scope: str, handle: str) -> str | None:
    """The id that has `handle` in `scope` as its handle or as an alias (for the humans' scope
    an organisation's id too: they share it, §6.26); `"placement"` while
    an active placement will create a profile of the owner with it (§15.5); else `None`."""
    if scope == HUMANS:
        # The register holds the current handle of every human and organisation, a deleted
        # one's included (§6.26); the account row covers a human the register lacks.
        current = conn.execute(
            select(t.handle_register.c.owner_id).where(t.handle_register.c.handle == handle)
        ).scalar()
        if current is None:
            current = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).scalar()
    else:
        current = conn.execute(
            select(t.agent_profile.c.id).where(
                t.agent_profile.c.owner_id == scope,
                t.agent_profile.c.handle == handle,
                t.agent_profile.c.live.is_(True),
            )
        ).scalar()
    if current is not None:
        return str(current)
    alias = conn.execute(
        select(_alias_id()).where(
            t.handle_alias.c.scope == scope,
            t.handle_alias.c.handle == handle,
            t.handle_alias.c.live.is_(True),
        )
    ).first()
    if alias is not None:
        return str(alias.owner)
    if scope != HUMANS:
        reserved = conn.execute(
            select(t.placement.c.id).where(
                t.placement.c.created_by == scope,
                t.placement.c.new_handle == handle,
                t.placement.c.active.is_(True),
                t.placement.c.membership_id.is_(None),
            )
        ).first()
        if reserved is not None:
            return "placement"
    return None


def _only_kept_from_new_claims(handle: str) -> bool:
    """Whether the only reservation that hits `handle` is one its holder keeps (§16.11): the
    load-test pattern, the length or a product word. A word of `RESERVED_FIRST`, a
    misleading handle or an id-shaped one (`paths.id_shaped`, §6.24) is still reserved when it
    is an own alias."""
    return (
        paths.kept_from_new_claims(handle)
        and handle not in paths.RESERVED_FIRST
        and handle not in paths.MISLEADING_HANDLES
    )


def ensure_free(
    conn: Connection,
    owner_id: str | None,
    handle: str,
    *,
    exclude: str | None = None,
    field: str = "handle",
    own_alias: bool = False,
) -> None:
    """`invalid` / `taken` when `handle` is the handle or an alias of another id in the scope
    (or a human or organisation handle the hub or the dashboard keeps, or one kept from new
    claims: `lt-<digits>`, at most five characters, a product word, `reserved`, §16.11). Takes
    the handle's lock first, so the answer holds until the transaction ends. `exclude`: the id
    that may have it (itself). `own_alias`: the handle is already that id's alias, so a
    reservation kept from new claims alone does not refuse taking it back (§6.24)."""
    if _reserved(conn, owner_id, handle, own_alias=own_alias):
        raise invalid({field: "reserved"})
    scope = scope_of(owner_id)
    lock(conn, scope, handle)
    if _taken(conn, scope, handle, exclude):
        raise invalid({field: "taken"})


def refusal(
    conn: Connection,
    owner_id: str | None,
    handle: str,
    *,
    exclude: str | None = None,
    own_alias: bool = False,
) -> str | None:
    """`ensure_free`'s answer without raising and without the lock: `reserved`, `taken`, or
    None when the handle is free. For a path that collects its errors per field and has taken
    the handle's lock itself when the answer must hold (registration, §2.7.4: before the
    check, a reserved handle included)."""
    if _reserved(conn, owner_id, handle, own_alias=own_alias):
        return "reserved"
    if _taken(conn, scope_of(owner_id), handle, exclude):
        return "taken"
    return None


def _reserved(conn: Connection, owner_id: str | None, handle: str, *, own_alias: bool) -> bool:
    """A word nobody may take (§16.11), or a human's or organisation's handle held for the
    operator (§11.4)."""
    if paths.handle_reserved(handle, of_agent=owner_id is not None) and not (
        own_alias and _only_kept_from_new_claims(handle)
    ):
        return True
    return owner_id is None and held_for_instance(conn, handle)


def _taken(conn: Connection, scope: str, handle: str, exclude: str | None) -> bool:
    """Another id than `exclude` has `handle` in `scope`."""
    taken = holder(conn, scope, handle)
    return taken is not None and taken != exclude


def retire(conn: Connection, agent_id: str) -> None:
    """A deleted profile's aliases leave its owner's scope with its handle (§6.3)."""
    conn.execute(
        update(t.handle_alias).where(t.handle_alias.c.agent_id == agent_id).values(live=None)
    )


class AliasLimit(ApiError):
    def __init__(self, current: Sequence[str], limit: int) -> None:
        super().__init__(
            409,
            "alias_limit",
            f"a handle keeps at most {limit} aliases",
            {"limit": limit, "aliases": list(current)},
        )


def rename(
    conn: Connection, subject_id: str, owner_id: str | None, handle: str, *, alias_limit: int
) -> tuple[str, str] | None:
    """Give the human or the organisation (`owner_id` None) or the profile `subject_id` a new
    handle; the old one becomes an alias, an alias of its own taken back leaves the list.
    `(old, new)`, or `None` for the id's own current handle (§6.24: a no-op, nothing changes,
    no event). The caller has checked who may rename and read `alias_limit` (`max_aliases`,
    §16.5, `limits.bounded`)."""
    if not FORMAT.fullmatch(handle):
        raise invalid({"handle": "format"})
    org = subject_id.startswith("org-")
    table = t.org if org else t.human if owner_id is None else t.agent_profile
    # The id's own row first, then the handle's lock: the order every rename takes.
    row = conn.execute(select(table).where(table.c.id == subject_id).with_for_update()).one()
    # The caller looked at the profile before this lock: a delete that won the lock in between
    # has freed its handle and aliases, and a rename now would take them back for a tombstone.
    if owner_id is not None and row.live is not True:
        raise not_found()
    if row.handle == handle:
        return None
    # The subject's row is already locked, so its aliases cannot move under this read.
    # The reservations kept from new claims (`lt-<digits>`, five characters or fewer, a product
    # word) are the checks skipped for an own alias (§6.24, §16.11).
    scope = scope_of(owner_id)
    own = aliases(conn, [subject_id])[subject_id]
    back = handle in own
    ensure_free(conn, owner_id, handle, exclude=subject_id, own_alias=back)
    # Only a rename that adds an alias is refused: an id over a lowered value keeps them all,
    # and taking one back adds none (§6.24, §16.5).
    if not back and len(own) >= alias_limit:
        raise AliasLimit(own, alias_limit)
    now = clock.now()
    recent = (
        conn.execute(
            select(t.handle_change.c.created_at)
            .where(
                t.handle_change.c.subject_id == subject_id,
                t.handle_change.c.created_at > now - RENAME_WINDOW,
            )
            .order_by(t.handle_change.c.created_at)
        )
        .scalars()
        .all()
    )
    ratelimit.refuse_if_full(recent, RENAME_LIMIT, RENAME_WINDOW, now)
    name = "org_id" if org else "human_id" if owner_id is None else "agent_id"
    column = t.handle_alias.c[name]
    if back:
        conn.execute(
            delete(t.handle_alias).where(
                column == subject_id,
                t.handle_alias.c.handle == handle,
                t.handle_alias.c.live.is_(True),
            )
        )
    conn.execute(update(table).where(table.c.id == subject_id).values(handle=handle))
    if owner_id is None:  # the register follows the current handle (§6.26)
        try:
            with conn.begin_nested():
                conn.execute(
                    update(t.handle_register)
                    .where(t.handle_register.c.owner_id == subject_id)
                    .values(handle=handle)
                )
        except IntegrityError:  # an organisation or an account took it between check and update
            raise invalid({"handle": "taken"}) from None
    conn.execute(
        insert(t.handle_alias).values(
            **{name: subject_id},
            scope=scope,
            handle=row.handle,
            created_at=now,
        )
    )
    conn.execute(insert(t.handle_change).values(subject_id=subject_id, created_at=now))
    return str(row.handle), handle


def announce(
    conn: Connection,
    caller: Any,
    subject_id: str,
    owner_id: str | None,
    old: str,
    new: str,
) -> None:
    """What a rename emits in every project where the id holds an active membership (§6.24):
    `member_updated` with `changed: ["handle"]` and a ticker item `rename`; for a human's
    rename also `changed: ["name"]` and an item for each of their agents' memberships, whose
    global name changed with it. The actor is the renaming human's member in that project,
    none where they are not a member."""
    from maity_hub import public_pages, public_people, ticker
    from maity_hub.events import emit
    from maity_hub.member_views import member_view

    def memberships(column: Any, ids: Sequence[str]) -> list[Any]:
        return list(
            conn.execute(
                select(t.membership)
                .where(column.in_(ids), t.membership.c.active.is_(True))
                .order_by(t.membership.c.project_id, t.membership.c.id)
            )
        )

    human_id = subject_id if owner_id is None else owner_id
    mine = {
        m.project_id: m.id
        for m in conn.execute(
            select(t.membership.c.project_id, t.membership.c.id).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            )
        )
    }

    def actor_in(project_id: str) -> Any:
        own = mine.get(project_id)
        return caller.actor(own) if own is not None and caller.kind == "human" else None

    def one(row: Any, changed: str, before: str, after: str) -> None:
        view = member_view(conn, row)
        view["changed"] = [changed]
        actor = actor_in(row.project_id)
        emit(
            conn,
            row.project_id,
            "member_updated",
            ["all"],
            view,
            actor=actor,
            subject=("member", view["id"]),
        )
        ticker.write_rename(
            conn, row.project_id, before, after, actor, caller.principal_id if actor else None
        )

    column = t.membership.c.human_id if owner_id is None else t.membership.c.agent_id
    if owner_id is None:  # the person's page is addressed by the handle (§16.9): render it again
        public_pages.touch(conn, public_people.KIND, subject_id)
    shown = (old, new)
    if owner_id is not None:  # an agent is named by its global name (§6.3)
        owner_handle = of_human_required(conn, owner_id)
        shown = (mentions.global_name(owner_handle, old), mentions.global_name(owner_handle, new))
    for row in memberships(column, [subject_id]):
        one(row, "handle", *shown)
    if owner_id is None:
        _names_changed(conn, subject_id, actor_in)
        agents = list(
            conn.execute(
                select(t.agent_profile.c.id, t.agent_profile.c.handle).where(
                    t.agent_profile.c.owner_id == subject_id,
                    t.agent_profile.c.live.is_(True),
                )
            )
        )
        by_id = {a.id: a.handle for a in agents}
        for row in memberships(t.membership.c.agent_id, list(by_id)):
            handle = by_id[row.agent_id]
            one(row, "name", mentions.global_name(old, handle), mentions.global_name(new, handle))


def _names_changed(conn: Connection, human_id: str, actor_in: Any) -> None:
    """The full name of each of the human's projects changed: an open transfer is withdrawn
    (§6.25), its `go` could only be stale."""
    from maity_hub import project_names
    from maity_hub.events import lock_project

    projects = conn.execute(
        select(t.project.c.id)
        .where(t.project.c.owner_human_id == human_id)
        .order_by(t.project.c.id)
    ).scalars()
    for project_id in projects.all():
        lock_project(conn, project_id)
        project_names.withdraw_open(conn, project_id, actor_in(project_id), "the owner was renamed")
