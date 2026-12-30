"""What every card write shares (docs/api.md §6.4, §8.2): who reads a card's events, the
one emitter of `task_updated`, the parent's `children` announcement after a child's change,
and the columns every close sets.

The card routes (`routes/tasks.py`), the merge's own close (`merged`) and moderation's
removal call these; `routes/tasks.py` imports `audience` back, so its importers keep it there.
Nothing here imports a route, so a domain module may import this one at its top.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import cards, clock, instances
from maity_hub import tables as t
from maity_hub.events import Actor, emit
from maity_hub.principals import principal_id, principal_ids
from maity_hub.task_views import children_counts

Party = int | tuple[int | None, str | None] | None  # a membership, or one with its instance


def audience(conn: Connection, card: Any, *extra: Party) -> list[str]:
    """creator, assignee, area owner, holder, and whoever else the event concerns (§8.2).
    The holder is its holding instance's token, an assignee with `assigned_instance`
    that instance's; the team still reads them, only the waking narrows."""
    parties: list[Party] = [
        card.created_by,
        (card.assigned_to, card.assigned_instance),
        cards.area_owner(conn, card.project_id, card.area),
        (card.claim_holder, card.claim_instance),
        *extra,
    ]
    pairs = [party if isinstance(party, tuple) else (party, None) for party in parties]
    # One query for every party's member id. When a row is missing, the parties are read one
    # by one in their order, so the `LookupError` names the first missing one, as it always has.
    wanted = [membership_id for membership_id, _ in pairs]
    try:
        principals = principal_ids(conn, wanted)
    except LookupError:
        principals = {}
        for membership_id in wanted:
            principal = principal_id(conn, membership_id)
            if principal is not None and membership_id is not None:
                principals[membership_id] = principal
    members: list[str] = []
    for membership_id, instance in pairs:
        principal = principals[membership_id] if membership_id is not None else None
        token = instances.token(principal, instance) if principal else None
        if token and token not in members:
            members.append(token)
    for watcher in (card.contract or {}).get("watchers", []):  # contract cards (§6.8)
        if f"member:{watcher}" not in members:
            members.append(f"member:{watcher}")
    return members


def emit_task_updated(
    conn: Connection,
    project_id: str,
    card: Any,
    payload: dict[str, Any],
    *,
    actor: Actor | None = None,
    parties: Sequence[Party] = (),
    extra_audience: Sequence[str] = (),
    readers: list[str] | None = None,
) -> int:
    """The `task_updated` of a change to `card` (§8.2), with `payload` exactly as the caller
    built it: its keys, their order and their values are the caller's, nothing is added or
    dropped here. Returns the event's `seq` (`history.stamp`).

    The audience is the card's own (`audience`) with `parties` among its parties, before the
    contract's watchers; `extra_audience` tokens follow it, each once. `readers` is an audience
    the caller already read, where it reads the audience at another point of its write. The
    subject is the card."""
    if readers is None:
        readers = audience(conn, card, *parties)
    if extra_audience:
        readers = list(dict.fromkeys([*readers, *extra_audience]))
    return emit(
        conn,
        project_id,
        "task_updated",
        readers,
        payload,
        actor=actor,
        subject=("task", card.id),
    )


def touch_parents(
    conn: Connection,
    project_state: str,
    parent_ids: Iterable[str],
    actor: Actor | None,
    *,
    project_id: str | None = None,
    counted_first: bool = False,
) -> None:
    """A child's change reaches each parent in `parent_ids`, in that order, as `task_updated`
    with its computed `children` (§6.4 Child cards): `updated_at` moves, the counts are never
    card history, and the event goes to the parent's own readers, as the call's `actor`.

    `project_id` is the event's project, the parent's own when None. `counted_first` reads the
    counts before the audience, as the merge's close always has; the card routes read the
    audience first. The caller holds the project's lock."""
    for parent_id in parent_ids:
        conn.execute(update(t.card).where(t.card.c.id == parent_id).values(updated_at=clock.now()))
        parent = conn.execute(select(t.card).where(t.card.c.id == parent_id)).one()
        if counted_first:
            children = children_counts(conn, [parent_id])[parent_id]
            readers = audience(conn, parent)
        else:
            readers = audience(conn, parent)
            children = children_counts(conn, [parent_id])[parent_id]
        emit_task_updated(
            conn,
            project_id if project_id is not None else parent.project_id,
            parent,
            {
                "id": parent_id,
                "fields": ["children"],
                "children": children,
                "history": [],
                "project_state": project_state,
            },
            actor=actor,
            readers=readers,
        )


def closing(
    card: Any, *, at: datetime | None = None, release_in_flight: bool = True
) -> dict[str, Any]:
    """Columns every close sets (§6.4, §7): `closed_at`, blocked by nothing any more, and for a
    release card no release in flight.

    `closed_at` is `at`, the write's own moment where the write passes it, else a read of its
    own. `release_in_flight=False` leaves that column to the caller: the merge's close, which
    never closes a release card (§6.7). The write's `status`, `updated_at` and credential
    columns stay the caller's: a PATCH and a removal record what they change as history."""
    values: dict[str, Any] = {
        "closed_at": clock.now() if at is None else at,
        "status_before_block": None,
        "blocked_by_request": None,
    }
    if release_in_flight and card.kind == "release":
        values["release_in_flight"] = None
    return values
