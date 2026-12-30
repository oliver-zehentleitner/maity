"""Cover by a substitute (docs/api.md §6.12): a member out beyond its grace under the
`substitute` policy hands its open work to the first available member of its cover
order, visibly; on return what the substitute touched stays with it, the rest goes back.

`start` and `end` are called from `availability.reconcile`, under the project lock; the
cover set and the moves are one transaction with the announcement.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, and_, or_, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.cards import CLOSED, done_scopes, open_claims
from maity_hub.errors import ApiError
from maity_hub.events import Actor, emit
from maity_hub.principals import member_id, principal_id
from maity_hub.scopes import counts_as, has_scope, in_admin_team

HELD = ("in_progress", "blocked", "review")  # the cards a member holds that cover moves


def _principal(row: Any) -> str:
    return str(member_id(row))


def _kind(row: Any) -> str:
    return "agent" if row.agent_id else "human"


def cover_order(conn: Connection, project: Any, row: Any) -> list[Any]:
    """The policy's `substitutes`, expanded: `role:<role>` is that role's agent members by
    handle, a security team and a project role counted as the role they are built on,
    `trust:admin` the admin agents (§2.3), a human only when named; never the member
    itself, each once. Every entry is checked again as it stands now: one that has become
    a guest or a proxy since the policy was set does not cover (§6.12)."""
    from maity_hub import availability

    members = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project.id, t.membership.c.active.is_(True)
        )
    ).all()
    by_principal = {_principal(m): m for m in members}
    handles: dict[str, str] = {}

    def by_handle(agents: list[Any]) -> list[Any]:
        # Every agent member's handle in one read, at the first expansion that needs it,
        # not one read per agent and key.
        if not handles:
            ids = [m.agent_id for m in members if m.agent_id]
            handles.update(
                (str(i), str(h))
                for i, h in conn.execute(
                    select(t.agent_profile.c.id, t.agent_profile.c.handle).where(
                        t.agent_profile.c.id.in_(ids)
                    )
                )
            )
        return sorted(agents, key=lambda m: handles[str(m.agent_id)])

    order: list[Any] = []
    for entry in availability.policy_of(row)["substitutes"]:
        if entry.startswith("role:"):
            role = entry.removeprefix("role:")
            agents = [m for m in members if m.agent_id and role in (m.role, counts_as(m.role_base))]
            order += by_handle(agents)
        elif entry == "trust:admin":
            agents = [m for m in members if m.agent_id and in_admin_team(m.trust, m.role)]
            order += by_handle(agents)
        elif entry in by_principal:
            order.append(by_principal[entry])
    seen: set[int] = set()
    shown = []
    for member in order:
        if not may_substitute(member):
            continue  # never a substitute, whatever the policy said when it was set
        if member.id != row.id and member.id not in seen:
            seen.add(member.id)
            shown.append(member)
    return shown


def takes_cards(member: Any) -> bool:
    """Whether cover may hand this membership a card at all, as it stands now: an active
    one that is no guest, no expert and not isolated (§2.3, §6.2). The return asks it of the
    covered member, and `may_substitute` builds on it, so the two cannot drift."""
    return (
        bool(member.active)
        and member.removed_at is None
        and member.trust != "guest"
        and member.role != "expert"  # an expert takes no cards (§2.3 "The expert")
        and member.isolated_since is None
    )


def may_substitute(member: Any) -> bool:
    """Whether this membership may be a cover's substitute, as it stands now (§6.12): it
    takes cards, and is no outsider's agent, no proxy and no steward. The one rule of the
    cover order when a cover starts and of area routing while it runs (`routed`)."""
    from maity_hub import outsiders  # its imports reach member_views, which reads this module

    return (
        takes_cards(member)
        # An outsider's agent takes no card but its own confirmed claim or a human's hand
        # (§6.5, "Only a human, or a confirmation, puts an outsider to work"; §6.12
        # `substitutes`): it never covers.
        and not outsiders.handed_only_by_a_human(member)
        # A proxy never covers, and a steward is no cover's substitute (§2.3).
        and member.role not in ("proxy", "steward")
    )


def available(conn: Connection, project: Any, rows: list[Any], now: datetime) -> list[Any]:
    """Those of `rows` that are `available` and not themselves covered."""
    from maity_hub import availability

    if not rows:
        return []
    presences = availability.presences_of(conn, rows)
    humans = availability.humans_of(conn, rows)
    dormant = availability.dormants_of(conn, rows)
    return [
        r
        for r in rows
        if r.cover_state is None
        and availability.computed(
            r, presences[r.id], humans.get(r.human_id), project, now, dormant=r.id in dormant
        )["state"]
        == "available"
    ]


# --- who may take what -----------------------------------------------------------------------


def may_take_card(conn: Connection, project: Any, card: Any, sub: Any) -> bool:
    """A card with an open takeover (an objection hold included) stays with the covered
    member: the takeover's `from` is not rewritten under it (§6.12, §6.19). Never its own
    review: a `review` card moves to the substitute as its author, and never to one that
    holds the done authority, with its own trust and role (§6.12)."""
    from maity_hub import takeovers

    if takeovers.open_on(conn, card.id) is not None:
        return False
    if card.status != "review":
        return True
    # A substitute holding one of the scopes that hold the done authority never takes a
    # `review` card it would then review or test itself (§6.4).
    held = done_scopes(project.done_authority)
    return not any(has_scope(sub.trust, sub.role_base, _kind(sub), scope) for scope in held)


class _Handed:
    """`request` as it would read once handed to a substitute: `cover` names it."""

    def __init__(self, request: Any, cover: dict[str, Any]) -> None:
        self._request = request
        self.cover = cover

    def __getattr__(self, name: str) -> Any:
        return getattr(self._request, name)


def may_take_request(conn: Connection, project: Any, request: Any, covered: Any, sub: Any) -> bool:
    """A substitute answers as the addressee would, with its own trust and role; cover
    moves no scope (§6.12, §2.3). A request moves only to a substitute that may answer it
    there: `inbox.may_answer`, the answer's own test, read as if it were handed over. That
    holds the scope, `humans_only`, a proposal kind's own rule on who answers, a placement's
    runner owner and the gate's `held` to the substitute, so none is moved to answer `403`."""
    from maity_hub import inbox

    if sub.id in (request.asked_by, request.on_behalf_of):
        return False  # never its own question
    klass = getattr(request, "class")
    # Every request to the project's owner — `owner`, `trust:owner` or their member id —
    # is an owner decision and moves only to a human (§6.12).
    to_owner = (
        request.to_kind == "owner"
        or (request.to_kind == "role" and request.to_role == "trust:owner")
        or (covered.trust == "owner" and covered.human_id is not None)
    )
    if (to_owner or covered.agent_id is None and klass in ("consent", "contract")) and sub.agent_id:
        return False  # an owner decision, or what only a human may do
    handed = _Handed(request, {"for": _principal(covered), "by": _principal(sub)})
    # No go is handed in: a proxy's gated scope reads as not held, and none is spent.
    return inbox.may_answer(conn, handed, Membership(project, sub, _kind(sub)))


def may_take_duty(sub: Any) -> bool:
    """Whether a substitute may hold a duty occurrence (§21.4): an eligible agent in the cover
    order, never a human, guest, proxy, expert, steward, outside agent or isolated member."""
    return sub.agent_id is not None and may_substitute(sub)


# --- the cover set ---------------------------------------------------------------------------


def _cover_set(conn: Connection, project: Any, row: Any) -> tuple[list[Any], list[Any], list[Any]]:
    from maity_hub import inbox

    cards = conn.execute(
        select(t.card)
        .where(
            t.card.c.project_id == project.id,
            t.card.c.cover.is_(None),
            or_(
                open_claims(row.id, status=HELD),
                and_(
                    t.card.c.assigned_to == row.id,
                    t.card.c.status == "open",
                    t.card.c.claim_holder.is_(None),
                ),
            ),
        )
        .order_by(t.card.c.created_at, t.card.c.id)
    ).all()
    addressed = [t.request.c.to_member == row.id]
    if row.trust == "owner" and row.human_id is not None:
        addressed += [
            t.request.c.to_kind == "owner",
            and_(t.request.c.to_kind == "role", t.request.c.to_role == "trust:owner"),
        ]
    requests = conn.execute(
        select(t.request)
        .where(
            t.request.c.project_id == project.id,
            t.request.c.status == "open",
            t.request.c.personal.is_(False),
            t.request.c.cover.is_(None),
            # A forwarded request is its holder's now, not the addressee's (§7).
            t.request.c.holder_member.is_(None),
            or_(t.request.c.holder_pool.is_(None), t.request.c.holder_pool.is_(False)),
            or_(*addressed),
        )
        .order_by(t.request.c.created_at, t.request.c.id)
    ).all()
    # A substitute would read it: what an owner's round filed stays with that owner (§20.7).
    alone = inbox.owners_alone(conn, requests)
    # One the gate held for the covered agent (§9.6) is not its work to hand on: the
    # substitute would read and answer what the agent may not, and a later yes releases
    # nothing. It is neither moved nor named in `left`, as it is in no inbox of the agent's.
    duty_occs = conn.execute(
        select(t.duty_occurrence)
        .where(
            t.duty_occurrence.c.project_id == project.id,
            t.duty_occurrence.c.holder_member_id == row.id,
            t.duty_occurrence.c.state == "pending",
            t.duty_occurrence.c.cover.is_(None),
        )
        .order_by(t.duty_occurrence.c.due_at, t.duty_occurrence.c.id)
    ).all()
    return (
        list(cards),
        [r for r in requests if r.id not in alone and not inbox.held_back(r, _principal(row))],
        list(duty_occs),
    )


def _instance(conn: Connection, sub: Any) -> str | None:
    """The instance a claim moves to; None when the team leaves it open (then the
    substitute takes no held card)."""
    from maity_hub import instances

    try:
        return instances.resolve(conn, sub, None, "holder")
    except ApiError:
        raise _NoInstance from None


class _NoInstance(Exception):
    pass


def start(conn: Connection, row: Any, actor: Actor | None) -> str:
    """Hand the covered member's open work to its cover order. Returns the event's
    `cover`: `substitute`, or `none_available` (retried when a listed member returns)."""
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    now = clock.now()
    ready = available(conn, project, cover_order(conn, project, row), now)
    if not ready:
        _set_state(conn, row, "none_available", None, None)
        return "none_available"
    for_id = _principal(row)
    since = clock.rfc3339(now)
    moved: dict[int, dict[str, list[str]]] = {}
    left: list[str] = []
    cards, requests, duty_occs = _cover_set(conn, project, row)
    for card in cards:
        holds = card.claim_holder == row.id
        for sub in ready:
            if not may_take_card(conn, project, card, sub):
                continue
            try:
                instance = _instance(conn, sub) if holds else None
            except _NoInstance:
                continue
            _move_card(conn, project, card, row, sub, holds, instance, since, actor)
            moved.setdefault(sub.id, {"tasks": [], "requests": [], "duties": []})["tasks"].append(
                card.id
            )
            break
        else:
            left.append(card.id)
    for request in requests:
        for sub in ready:
            if may_take_request(conn, project, request, row, sub):
                cover = {"for": for_id, "by": _principal(sub), "since": since}
                conn.execute(
                    update(t.request).where(t.request.c.id == request.id).values(cover=cover)
                )
                moved.setdefault(sub.id, {"tasks": [], "requests": [], "duties": []})[
                    "requests"
                ].append(request.id)
                break
        else:
            left.append(request.id)
    for occ in duty_occs:
        for sub in ready:
            if may_take_duty(sub):
                occ_cover = {"for": for_id, "by": _principal(sub), "since": since}
                conn.execute(
                    update(t.duty_occurrence)
                    .where(t.duty_occurrence.c.id == occ.id)
                    .values(holder_member_id=sub.id, holder_instance=None, cover=occ_cover)
                )
                moved.setdefault(sub.id, {"tasks": [], "requests": [], "duties": []})[
                    "duties"
                ].append(occ.id)
                break
        else:
            left.append(occ.id)
    first = next((s for s in ready if s.id in moved), ready[0])
    _set_state(conn, row, "covered", first.id, now)
    subs = {s.id: s for s in ready}
    for sub_id in moved or {first.id: {"tasks": [], "requests": [], "duties": []}}:
        items = moved.get(sub_id, {"tasks": [], "requests": [], "duties": []})
        emit(
            conn,
            project.id,
            "cover_started",
            _audience(conn, row, subs[sub_id]),
            {
                "member_id": for_id,
                "substitute_id": _principal(subs[sub_id]),
                "tasks": items["tasks"],
                "requests": items["requests"],
                "duties": items["duties"],
                "left": left if sub_id == first.id else [],
            },
            actor=actor,
            subject=("member", for_id),
        )
    return "substitute"


def _move_card(
    conn: Connection,
    project: Any,
    card: Any,
    covered: Any,
    sub: Any,
    holds: bool,
    instance: str | None,
    since: str,
    actor: Actor | None,
) -> None:
    if sub.role == "expert":
        return  # an expert takes no cards (§2.3 "The expert"); `cover_order` skips it too
    cover = {
        "for": _principal(covered),
        "by": _principal(sub),
        "since": since,
        "moved": "claim" if holds else "assignment",
        "instance": card.claim_instance,  # the covered holder's, for the return
        "touched": False,
    }
    now = clock.now()
    values: dict[str, Any] = {"cover": cover, "updated_at": now}
    if holds:
        # Claims move, they are not dropped: holder and session change, the lease
        # restarts, checkpoint and branch stay on the card. `claim_since` is the move: the
        # start of the current holder, as on every change of holder (requests `_unblock`).
        values.update(
            claim_holder=sub.id,
            claim_instance=instance,
            claim_session_id=None,
            claim_since=now,
            lease_until=now + timedelta(seconds=project.lease_seconds),
        )
    else:
        from maity_hub.routes.tasks import _assigned_instance

        # The substitute's team distribution picks the instance, as on an assignment.
        values.update(assigned_to=sub.id, assigned_instance=_assigned_instance(conn, sub.id))
    conn.execute(update(t.card).where(t.card.c.id == card.id).values(**values))
    from maity_hub import claim_requests  # claim_requests reaches routes, which read this

    claim_requests.reset(conn, card.id)  # reassigned, or its claim moved, as an `assign` (§6.5)
    _announce_card(conn, project, card.id, actor)


def _announce_card(conn: Connection, project: Any, card_id: str, actor: Actor | None) -> None:
    from maity_hub.routes.tasks import audience  # tasks reads availability for its gate

    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    emit(
        conn,
        project.id,
        "task_assigned",
        audience(conn, card),
        {
            "assignee": principal_id(conn, card.assigned_to),
            "assigned_instance": card.assigned_instance,
            "holder": principal_id(conn, card.claim_holder),
            "instance": card.claim_instance,
            "lease_until": clock.rfc3339_or_none(card.lease_until),
            "project_state": project.state,
            "reason": "cover",
        },
        actor=actor,
        subject=("task", card.id),
    )


def _audience(conn: Connection, covered: Any, sub: Any) -> list[str]:
    from maity_hub import cross_owner

    audience = [f"member:{_principal(covered)}", f"member:{_principal(sub)}"]
    boss = cross_owner.notice_boss(conn, covered)  # none of another owner (§6.2)
    if boss is not None:
        audience.append(f"member:{boss}")
    audience.append("trust:admin")
    return list(dict.fromkeys(audience))


def still_with(card: Any, sub_id: int | None) -> bool:
    """Whether the substitute named in `card.cover` still holds the card: a moved claim
    while it holds the claim, a moved assignment while it is assigned and nobody else
    claimed the card. Reassigned or taken over since, the cover relation ended there."""
    if card.cover.get("moved") == "claim":
        return bool(card.claim_holder == sub_id)
    return bool(card.assigned_to == sub_id and card.claim_holder in (None, sub_id))


def gives_back(card: Any, sub_id: int | None) -> bool:
    """Whether a cover's end gives this covered card back to the member (§6.12), the
    member's role aside: still with its substitute, not touched by it, not closed. The role
    guard of §2.3 asks the same, so the two cannot drift."""
    return still_with(card, sub_id) and not card.cover.get("touched") and card.status not in CLOSED


def _set_state(
    conn: Connection, row: Any, state: str | None, by: int | None, since: datetime | None
) -> None:
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == row.id)
        .values(cover_state=state, cover_by=by, cover_since=since)
    )


def wait(conn: Connection, row: Any) -> str:
    _set_state(conn, row, "wait", None, None)
    return "wait"


# --- the return ------------------------------------------------------------------------------


def end(conn: Connection, row: Any, actor: Actor | None) -> None:
    """The member is back: what the substitute touched stays with it, the rest returns;
    `cover` is cleared on both, and one `cover_ended` goes out per substitute (§6.12)."""
    state, since, first = row.cover_state, row.cover_since, row.cover_by
    _set_state(conn, row, None, None, None)
    if state != "covered" or since is None:
        return
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    for_id, this_cover = _principal(row), clock.rfc3339(since)
    now = clock.now()
    # Read once. The moves below insert or delete no membership, so the ids and principals
    # read here stay right. They can write one membership column: an assignment returned
    # to a round_robin team sets `round_robin_last` (`_assigned_instance`). Nothing below
    # reads that from this map, and `covering` is read again after the moves.
    members = {
        _principal(m): m
        for m in conn.execute(select(t.membership).where(t.membership.c.project_id == project.id))
    }

    def member_id(principal: str) -> int | None:
        found = members.get(principal)
        return None if found is None else found.id

    # per substitute: (kept, returned) card ids and request ids
    cards_of: dict[str, tuple[list[str], list[str]]] = {}
    requests_of: dict[str, tuple[list[str], list[str]]] = {}
    for card in conn.execute(
        select(t.card)
        .where(t.card.c.project_id == project.id, t.card.c.cover.isnot(None))
        .order_by(t.card.c.id)
    ).all():
        cover = card.cover
        if cover.get("for") != for_id or cover.get("since") != this_cover:
            continue
        kept, returned = cards_of.setdefault(cover["by"], ([], []))
        values: dict[str, Any] = {"cover": None}
        if not still_with(card, member_id(cover["by"])):
            # Reassigned or taken over since: the cover relation ended there, and a third
            # party's claim or assignment is never overwritten.
            conn.execute(update(t.card).where(t.card.c.id == card.id).values(**values))
            continue
        if not gives_back(card, member_id(cover["by"])) or not takes_cards(row):
            # A member that takes no cards now (an expert, a guest, an isolated member,
            # §2.3, §6.2) gets none back: the substitute keeps it, never nobody, so a
            # claim in progress is not dropped (§6.12).
            kept.append(card.id)
        else:
            returned.append(card.id)
            values["updated_at"] = now
            if cover.get("moved") == "claim" and card.claim_holder is not None:
                values.update(
                    claim_holder=row.id,
                    claim_instance=cover.get("instance"),
                    claim_session_id=None,
                    claim_since=now,  # the return is a change of holder too
                    lease_until=now + timedelta(seconds=project.lease_seconds),
                )
            elif cover.get("moved") == "assignment":
                from maity_hub.routes.tasks import _assigned_instance

                # Back to the member's team distribution, as on every assignment (§6.18).
                values.update(
                    assigned_to=row.id, assigned_instance=_assigned_instance(conn, row.id)
                )
        conn.execute(update(t.card).where(t.card.c.id == card.id).values(**values))
        if card.id in returned:
            if "claim_holder" in values or "assigned_to" in values:
                from maity_hub import claim_requests  # see `_move_card`

                claim_requests.reset(conn, card.id)  # reassigned, or its claim moved (§6.5)
            _announce_card(conn, project, card.id, actor)
    for request in conn.execute(
        select(t.request)
        .where(t.request.c.project_id == project.id, t.request.c.cover.isnot(None))
        .order_by(t.request.c.id)
    ).all():
        cover = request.cover
        if cover.get("for") != for_id or cover.get("since") != this_cover:
            continue
        kept, returned = requests_of.setdefault(cover["by"], ([], []))
        # An answered request was touched; an open one simply loses `cover`.
        (kept if request.status != "open" else returned).append(request.id)
        conn.execute(update(t.request).where(t.request.c.id == request.id).values(cover=None))
    duties_of: dict[str, list[str]] = {}
    for occ in conn.execute(
        select(t.duty_occurrence)
        .where(t.duty_occurrence.c.project_id == project.id, t.duty_occurrence.c.cover.isnot(None))
        .order_by(t.duty_occurrence.c.id)
    ).all():
        cover = occ.cover
        if cover.get("for") != for_id or cover.get("since") != this_cover:
            continue
        if occ.state == "pending" and occ.holder_member_id == member_id(cover["by"]):
            duties_of.setdefault(cover["by"], []).append(occ.id)
        conn.execute(
            update(t.duty_occurrence).where(t.duty_occurrence.c.id == occ.id).values(cover=None)
        )
    covering = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
    substitutes = sorted(set(cards_of) | set(requests_of) | set(duties_of))
    if not substitutes and first is not None:  # nothing moved: the one told it started
        first_row = conn.execute(select(t.membership).where(t.membership.c.id == first)).one()
        substitutes = [_principal(first_row)]
    for by in substitutes:
        card_kept, card_back = cards_of.get(by, ([], []))
        request_kept, request_back = requests_of.get(by, ([], []))
        duty_kept = duties_of.get(by, [])
        emit(
            conn,
            project.id,
            "cover_ended",
            _audience(conn, covering, members[by]),
            {
                "member_id": for_id,
                "substitute_id": by,
                "tasks": card_kept + card_back,
                "requests": request_kept + request_back,
                "kept": card_kept + request_kept + duty_kept,
                "returned": card_back + request_back,
            },
            actor=actor,
            subject=("member", for_id),
        )


# --- touching -----------------------------------------------------------------------------


def touch(conn: Connection, card: Any, principal: str) -> None:
    """The substitute worked on a card it was handed: it stays with it on return."""
    cover = card.cover
    if cover is None or cover.get("by") != principal or cover.get("touched"):
        return
    conn.execute(
        update(t.card).where(t.card.c.id == card.id).values(cover={**cover, "touched": True})
    )


def _assignment_cover(covered: Any, sub: Any) -> dict[str, Any]:
    """`cover` on a card area routing assigns while this cover runs (§6.12).

    `since` is the running cover's, so the return groups the card with it."""
    return {
        "for": _principal(covered),
        "by": _principal(sub),
        "since": clock.rfc3339(covered.cover_since),
        "moved": "assignment",
        "instance": None,
        "touched": False,
    }


def routed(
    conn: Connection, membership_id: int | None, card: Any
) -> tuple[int | None, dict[str, Any] | None]:
    """Area routing while a cover runs (§6.12). Returns the assignee and the card's cover.

    A new card for the covered member goes to its substitute while the substitute is an
    agent and still a valid target by the rules the cover started with: in the cover order
    as it stands now (`cover_order`: still named by the policy, and `may_substitute`, so not
    a guest, an expert, a steward, a proxy, an outsider's agent or isolated since) and
    allowed to take this card (`may_take_card`). Its availability is not asked again: the
    cover does not move with the substitute's every outage. Routing assigns no human
    (§6.2), so a human substitute, like a substitute no longer valid, gets no card: it goes
    to the covered member, as without cover. When the substitute's membership has ended,
    the cover itself runs on (`cover_by` stays who it started with) and the card goes to
    the first agent entry of the cover order, as it stands now, that is available, not
    itself covered, and may take the card; with no such entry to the covered member.

    `card` is the card that does not exist yet, as the caller states it: an empty `id`
    (no takeover can be open on it) and the `status` it is created with, `proposed`
    included, which `may_take_card` reads."""
    if membership_id is None:
        return None, None
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    if row.cover_state != "covered" or row.cover_by is None:
        return membership_id, None
    sub = conn.execute(select(t.membership).where(t.membership.c.id == row.cover_by)).one()
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    if sub.removed_at is None:
        if sub.agent_id is None:
            return membership_id, None  # a human is assigned no card by routing (§6.2)
        # Trust, role, isolation and the policy may have changed since the cover started;
        # most of those changes wait for no cover (§2.3), so the check is here, at use.
        still = any(m.id == sub.id for m in cover_order(conn, project, row))
        if still and may_take_card(conn, project, card, sub):
            return sub.id, _assignment_cover(row, sub)
        return membership_id, None
    # The substitute's membership has ended. The removal already took them out of every
    # `substitutes` list (`availability.drop_substitute`); walk what remains.
    ready = available(conn, project, cover_order(conn, project, row), clock.now())
    for entry in ready:
        if entry.agent_id is not None and may_take_card(conn, project, card, entry):
            return entry.id, _assignment_cover(row, entry)
    return membership_id, None


def view(cover: dict[str, Any] | None) -> dict[str, Any] | None:
    """`cover` as cards and requests show it: `{for, by, since}`."""
    if cover is None:
        return None
    return {"for": cover["for"], "by": cover["by"], "since": cover["since"]}


def duty_substitute(conn: Connection, project: Any, row: Any, now: datetime) -> Any | None:
    """The substitute that holds a new occurrence of `row`'s duty while `row` is covered
    (§21.4): the running cover's substitute if it is an eligible agent still in the cover
    order, else the first available eligible agent in the cover order; None when none fits."""
    if row.cover_state != "covered" or row.cover_by is None or row.cover_since is None:
        return None
    order = cover_order(conn, project, row)
    by_id = {m.id: m for m in order}
    primary = by_id.get(row.cover_by)
    if primary is not None and may_take_duty(primary):
        return primary
    for sub in available(conn, project, order, now):
        if may_take_duty(sub):
            return sub
    return None
