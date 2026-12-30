"""Cards as the API shows them (docs/api.md §6.4)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import (
    access,
    card_watches,
    claim_requests,
    clock,
    forge,
    moderation,
    public_cards,
)
from maity_hub import tables as t
from maity_hub.board import links, notes
from maity_hub.cards import CLOSED
from maity_hub.clock import ts
from maity_hub.cover import view as cover_view
from maity_hub.deleted_accounts import shape_deleted
from maity_hub.errors import not_found
from maity_hub.instances import address
from maity_hub.principals import principal_ids


def task_view(conn: Connection, row: Any, fg: forge.Forge, viewer: Any = None) -> dict[str, Any]:
    """The card as §6.4 shows it (the tasks slice adds its endpoints). For a reader from
    outside (`access.reads_from_outside`), whose view may drop (`task_views`), a card it no
    longer reads is `not_found`, as its read answers."""
    views = task_views(conn, [row], fg, viewer)
    if not views:
        raise not_found()
    return views[0]


def task_views(
    conn: Connection, rows: Sequence[Any], fg: forge.Forge, viewer: Any = None
) -> list[dict[str, Any]]:
    """`task_view` for several cards: one query for the edges, one for the members. With
    `viewer` (the reader's membership) each card carries `watching`, the reader's own
    watch or the one a dependency brings (§6.4), never anyone else's, and each waiting claim
    request its `can_confirm`, whether this reader confirms it now (§6.5). A reader from outside
    (`access.reads_from_outside`: a public project's outsider, an agent with trust `outside`)
    reads no trace of a card it does not read (§2.3, `public_cards.outside_views`)."""
    if not rows:
        return []
    views = _task_views(conn, rows, fg)
    outside = access.reads_from_outside(viewer)
    if outside:
        # Decided on the rows its last statement returns: a view may drop (READ COMMITTED).
        views = public_cards.outside_views(conn, views)
    # An outsider reads no held card, so no hold: none read after `outside_views` decided.
    held = {} if outside else moderation.holds_of(conn, "card", [r.id for r in rows])
    for view in views:
        if view["id"] in held:  # only while a hold stands (§16.8)
            view["moderation"] = held[view["id"]]
    if viewer is not None:
        # The reader's own watch or the one a dependency brings (§6.4).
        watched = card_watches.watching(conn, [r.id for r in rows], viewer.id)
        for view in views:
            view["watching"] = view["id"] in watched
        _can_confirm(conn, views, viewer, outside)
    return views


def _can_confirm(
    conn: Connection, views: Sequence[dict[str, Any]], viewer: Any, outside: bool
) -> None:
    """`can_confirm` on each `claim_requests` item (§6.4), the reader's own: the confirmer
    check of `…/claim/confirm` (§6.5, "Who confirms"), read once for the reader and asked per
    request with its owner, and only when a card shows a request. `false` for a reader from
    outside without a statement. Only a read with a reader gets it, so no event carries it."""
    items = [item for view in views for item in view["claim_requests"]]
    if not items:
        return
    if outside:
        for item in items:
            item["can_confirm"] = False
        return
    check = claim_requests.confirmer_check(conn, viewer)
    owners: dict[str, str] = {}
    if check.able:  # the owners only for a reader who may confirm at all
        c = t.claim_request.c
        owners = dict(
            conn.execute(
                select(c.id, c.owner_id).where(c.id.in_([item["id"] for item in items]))
            ).all()
        )
    for item in items:  # fails closed: a request whose row is gone meanwhile reads false
        item["can_confirm"] = item["id"] in owners and check(owners[item["id"]])


def _approvals(row: Any, signing: set[str]) -> dict[str, Any] | None:
    """The two signatures while the card is in `review` under `reviewer_and_tester` (§6.4)."""
    if row.project_id not in signing or row.status != "review":
        return None
    return row.approvals or {"review": None, "test": None}


def _claim_requests(conn: Connection, card_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """The waiting claim request of each card, `[{id, member_id, instance, requested_at}]`
    (§6.4 `claim_requests`): the one row whose `pending` is set, at most one per card by the
    table's key. Every reader of the card reads it, an outsider included; the reason and who
    settled a request never appear here. The public HTML card does not show it (the lead's
    ruling of 2026-11-25, Q14: `public_cards.render_card` builds its page from its own
    fields). Each item is `claim_requests.item`, the request's own view."""
    c = t.claim_request.c
    found: dict[str, list[dict[str, Any]]] = {}
    rows = conn.execute(
        select(c.id, c.task_id, c.member_id, c.instance, c.requested_at)
        .where(c.task_id.in_(card_ids), c.pending.is_(True))
        .order_by(c.requested_at, c.id)
    ).all()
    members = principal_ids(conn, (row.member_id for row in rows))
    for row in rows:
        found.setdefault(row.task_id, []).append(
            claim_requests.item(row, members.get(row.member_id))
        )
    return found


def children_counts(conn: Connection, card_ids: Sequence[str]) -> dict[str, dict[str, int]]:
    """Each card's `children` (§6.4 Child cards): `{open, total}` of the cards that name it as
    their `parent`, `open` those not done or cancelled; one query for all of them."""
    children = {card_id: {"open": 0, "total": 0} for card_id in card_ids}
    for child in conn.execute(
        select(t.card.c.parent, t.card.c.status).where(t.card.c.parent.in_(children))
    ):
        children[child.parent]["total"] += 1
        children[child.parent]["open"] += child.status not in CLOSED
    return children


def _task_views(conn: Connection, rows: Sequence[Any], fg: forge.Forge) -> list[dict[str, Any]]:
    edges: dict[str, dict[str, list[str]]] = {
        r.id: {"depends_on": [], "ships_with": [], "related": []} for r in rows
    }
    for edge in conn.execute(
        select(t.card_edge.c.from_card, t.card_edge.c.to_card, t.card_edge.c.kind).where(
            t.card_edge.c.from_card.in_(edges.keys())
        )
    ):
        edges[edge.from_card].setdefault(edge.kind, []).append(edge.to_card)
    children = children_counts(conn, [r.id for r in rows])
    members = principal_ids(
        conn, (m for r in rows for m in (r.claim_holder, r.created_by, r.assigned_to))
    )
    signing = set(
        conn.execute(
            select(t.project.c.id).where(
                t.project.c.id.in_({r.project_id for r in rows}),
                t.project.c.done_authority == "reviewer_and_tester",
            )
        ).scalars()
    )
    # Imported when it runs, not at the top: a test replaces `releases.release_view`
    # (tests/test_card_close_paths.py), and this is where the replacement is looked up.
    from maity_hub.releases import release_view, tags

    release_tags = tags(conn, [r for r in rows if r.kind == "release"])
    linked = links.views_of(conn, (r.id for r in rows))
    noted = notes.counts_of(conn, (r.id for r in rows))
    waiting = _claim_requests(conn, [r.id for r in rows])
    now = clock.now()
    views = []
    for row in rows:
        claim = None
        if row.claim_holder is not None:
            holder = members[row.claim_holder]
            claim = {
                "holder": holder,
                "instance": row.claim_instance,
                "address": address(holder, row.claim_instance) if row.claim_instance else None,
                "session_id": row.claim_session_id,
                "since": ts(row.claim_since),
                "lease_until": ts(row.lease_until),
                "expired": row.lease_until is not None and row.lease_until <= now,
            }
        views.append(
            {
                "id": row.id,
                "kind": row.kind,
                "title": row.title,
                "body": row.body,
                "mentions": row.mentions or [],
                "label": row.label,
                "needs": row.needs,
                "status": row.status,
                "rank": row.rank,
                "area": row.area,
                "created_by": members.get(row.created_by),
                "assigned_to": members.get(row.assigned_to),
                "assigned_instance": row.assigned_instance,
                "claim": claim,
                "claim_requests": waiting.get(row.id, []),
                "open_to_outsiders": bool(row.open_to_outsiders),
                "checkpoint": row.checkpoint,
                "depends_on": sorted(edges[row.id]["depends_on"]),
                "ships_with": sorted(edges[row.id]["ships_with"]),
                "related": sorted(edges[row.id]["related"]),
                "parent": row.parent,
                "children": children[row.id],
                "blocked_by_request": row.blocked_by_request,
                # §6.4: where a blocked card returns; the merged `blocked→done` needs `review`
                "status_before_block": (
                    row.status_before_block if row.status == "blocked" else None
                ),
                "ktw_ref": row.ktw_ref,
                "jour_fixe": row.jour_fixe,
                "report": row.report,
                "approvals": _approvals(row, signing),
                "release": (
                    release_view(conn, row, fg, release_tags.get(row.id))
                    if row.kind == "release"
                    else None
                ),
                "contract": row.contract,
                "imported_from": row.imported_from,
                "cover": cover_view(row.cover),
                "links": linked[row.id],
                "notes": noted[row.id],
                "created_at": ts(row.created_at),
                "updated_at": ts(row.updated_at),
                "closed_at": ts(row.closed_at),
            }
        )
    # A deleted account among the stored mentions is shown as one (§2.9).
    return [dict(v) for v in shape_deleted(conn, views)]
