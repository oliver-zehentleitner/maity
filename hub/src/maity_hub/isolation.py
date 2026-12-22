"""Isolating an agent member (docs/api.md §6.2, "Isolation").

A human with `members:admin` stops any agent of the project at once, whoever brought it,
and lifts that again. The membership stays with its history; what it held is let go
(claims, group chats, runner placements), what it reads and is told ends, and every call
of its credentials into the project answers `forbidden` with `details.reason: isolated`.
Lifting gives access back, nothing else. The seats that name it stay, and routing skips it
(`principals`, `ids`): see the callers.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple

from sqlalchemy import Connection, Update, case, func, select, update

from maity_hub import (
    cards,
    clock,
    group_chats,
    handles,
    longpoll,
    placements,
    restricted,
    takeovers,
)
from maity_hub import tables as t
from maity_hub.errors import ApiError
from maity_hub.events import Actor, emit, lock_project, newest_seq, on_commit
from maity_hub.member_views import isolated, member_view
from maity_hub.principals import member_id

REASON = "membership_isolated"
BY_HUB = "hub"  # `isolated.by` of an isolation the hub made itself (§6.2)


def is_isolated(row: Any) -> bool:
    return bool(row.isolated_since is not None)


def refusal(row: Any) -> ApiError:
    """Every call of an isolated agent's credentials, but the two that tell it why."""
    shown = isolated(row)
    return ApiError(
        403,
        "forbidden",
        "this agent is isolated in the project",
        {"reason": "isolated", "isolated": shown},
    )


class Released(NamedTuple):
    """The cards `release_claims` gave back, for `tell_released`."""

    # Left `in_progress` or `blocked`: a status change, told to their watchers. A blocked
    # card went to the status it had before the block (`open` from `in_progress`, `review`
    # from `review`), read again by `tell_released`.
    moved: list[str]
    kept: list[str]  # in another status (`review`, `open`): only the holder went, as pages show


MOVES = ("in_progress", "blocked")  # the statuses a release changes


def release_updates(membership_id: int, held: Sequence[tuple[str, str]]) -> list[Update]:
    """The updates of `release_claims` for the held cards `held` (id, status before the
    release): one for the `blocked` cards, one for the others, each only when it has cards.

    Two updates split by the status before the release, so no assignment reads a column
    another one of the same statement already changed: MariaDB and MySQL evaluate a
    single-table UPDATE's SET left to right, so in one statement a `case` on
    `status = 'blocked'` after the status assignment saw the new status and kept the block
    (review A3105, hub/context/isolation.md 732e4c5d). Both keep `open_claims` beside the ids,
    so nothing outside the held predicate is touched."""
    c = t.card.c
    now = clock.now()
    holder: list[tuple[Any, Any]] = [
        (c.claim_holder, None),
        (c.claim_instance, None),
        (c.claim_session_id, None),
        (c.claim_since, None),
        (c.lease_until, None),
        (c.claims_epoch, c.claims_epoch + 1),
        (c.updated_at, now),
    ]
    blocked = [card_id for card_id, status in held if status == "blocked"]
    others = [card_id for card_id, status in held if status != "blocked"]
    statements: list[Update] = []
    if blocked:
        statements.append(
            update(t.card).where(cards.open_claims(membership_id), c.id.in_(blocked))
            # `status` first: on MariaDB the SET runs left to right, so its `case` must read
            # `status_before_block` before the next assignment clears it.
            .ordered_values(
                (c.status, case((c.status_before_block == "review", "review"), else_="open")),
                (c.status_before_block, None),
                (c.blocked_by_request, None),
                *holder,
            )
        )
    if others:
        statements.append(
            update(t.card)
            .where(cards.open_claims(membership_id), c.id.in_(others))
            .ordered_values(
                (c.status, case((c.status == "in_progress", "open"), else_=c.status)),
                *holder,
            )
        )
    return statements


def release_claims(conn: Connection, membership_id: int) -> Released:
    """Every open card the member holds goes back to the board (§6.5). Returns those cards,
    for `tell_released` after the caller's own event.

    `in_progress` becomes `open`; `review` stays. A `blocked` card goes to the status it had
    before the block without the holder: `review` from `review`, else `open`, and its block
    ends (`status_before_block`, `blocked_by_request` cleared); the blocking request stays
    open, and its answer later finds the card not blocked (§7, hub/context/isolation.md 732e4c5d).
    Every card whose holder goes has its claim generation raised in the statements that clear
    the holders, the ones that keep `review` too: a changed holder resets as a reopen does
    (`claim_requests.reset`, review A3025). The blocked cards and the others are two updates
    (`release_updates`, review A3105)."""
    c = t.card.c
    held = conn.execute(select(c.id, c.status).where(cards.open_claims(membership_id))).all()
    for statement in release_updates(membership_id, [(row.id, row.status) for row in held]):
        conn.execute(statement)
    return Released(
        moved=sorted(card_id for card_id, status in held if status in MOVES),
        kept=sorted(card_id for card_id, status in held if status not in MOVES),
    )


def _state(conn: Connection, project_id: str) -> Any:
    """The project's state as the database holds it now."""
    return conn.execute(select(t.project.c.state).where(t.project.c.id == project_id)).scalar_one()


def tell_released(conn: Connection, released: Released, actor: Actor | None, project: Any) -> None:
    """The status change of cards `release_claims` gave back, for their watchers (§6.4),
    which renders their public pages too; a card back in `review` from a block tells a merge
    remembered while it was blocked (§6.6), as an unblock does. A card that kept its status
    (`review`) makes no event, but its page named the holder: in a project with a public page
    it is touched here, after the caller's event took the project lock, since the member's own
    event no longer finds it by its holder (hub/context/public-pages.md fe966f9c). Without
    one there is no card page to touch, as `events.emit` gates its own touches."""
    if project.public_page == "on":
        from maity_hub import public_pages

        for card_id in released.kept:
            public_pages.touch(conn, "card", card_id)
    if not released.moved:
        return
    from maity_hub.routes.tasks import status_moved  # tasks reads availability, and this

    # The state as the database holds it, read once: every caller holds the project lock
    # here, so it cannot change during the loop, and `project` may be a row read before that
    # lock (tsk-5whysgm79amz item 10). The released cards are the project's; a card of
    # another one, which a membership never holds, would read its own as before.
    state = _state(conn, project.id)
    for card in conn.execute(select(t.card).where(t.card.c.id.in_(released.moved))).all():
        told = state if card.project_id == project.id else _state(conn, card.project_id)
        status_moved(conn, card, told, actor)
        if card.status == "review":  # only from `blocked`: `in_progress` went to `open`
            from maity_hub import merged

            merged.returned_to_review(conn, card.id)  # a merge remembered is told now (§6.6)


def _announce(conn: Connection, project: Any, target: Any, actor: Actor) -> None:
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    view = member_view(conn, row)  # to everyone: never the briefing
    view["changed"] = ["isolated"]
    emit(
        conn,
        project.id,
        "member_updated",
        ["all"],
        view,
        actor=actor,
        subject=("member", view["id"]),
    )


def tell_owner(
    conn: Connection, project: Any, target: Any, human_id: str, title: str, lines: list[str]
) -> None:
    """A personal notice (class `info`, §7) to the agent's owner, naming the project and who
    made the change (`the hub` for `BY_HUB`)."""
    from maity_hub import namespace
    from maity_hub.routes.requests import file_hub_notice

    handle = handles.of_agent_required(conn, target.agent_id)
    who = "the hub" if human_id == BY_HUB else handles.of_human_required(conn, human_id)
    summary = "\n".join(
        [f"Project: `{namespace.full_name(conn, project)}`.", *lines, f"By: `{who}`."]
    )
    file_hub_notice(
        conn, project.id, target.id, target.agent_id, title.format(handle=handle), summary
    )


def isolate(
    conn: Connection, project: Any, target: Any, reason: str, human_id: str, actor: Actor
) -> None:
    """Isolate `target`; an isolated agent stays as it is (§6.2)."""
    lock_project(conn, project.id)
    target = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    if is_isolated(target) or target.active is None:
        return
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(
            isolated_reason=reason,
            isolated_since=clock.now(),
            isolated_by=human_id,
            # Where a hidden window would start: the first event this isolation makes (§6.2).
            isolated_from_seq=newest_seq(conn, project.id) + 1,
        )
    )
    released = release_claims(conn, target.id)
    takeovers.membership_removed(conn, target.id, actor)  # no party any more (§6.19)
    from maity_hub import claim_requests

    claim_requests.member_left(conn, target.id, "isolated", actor)  # its waiting claims (§6.5)
    group_chats.membership_removed(conn, target, actor, human_id, REASON)
    if target.agent_id is not None:
        from maity_hub import cross_chats

        cross_chats.isolation_settled(conn, target.agent_id, human_id)
    placements.membership_isolated(conn, target.id, actor, human_id)
    _announce(conn, project, target, actor)
    cards.drop_signatures(conn, project.id, member_id(target), actor)  # §6.4
    tell_released(conn, released, actor, project)
    tell_owner(
        conn,
        project,
        target,
        human_id,
        "{handle} was isolated",
        [f"Reason: {reason}"],
    )
    on_commit(conn, lambda: longpoll.registry.end(target.id))


def lift(
    conn: Connection,
    project: Any,
    target: Any,
    human_id: str,
    actor: Actor,
    *,
    hide: bool = False,
) -> None:
    """Lift the isolation: access only, not the claims or the chats (§6.2). With `hide` the
    events between the isolation and now stay out of what the agent may read for good: the
    window `{from_seq, to_seq}`, both ends included, joins its `isolation_windows`."""
    lock_project(conn, project.id)
    target = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    if not is_isolated(target) or target.active is None:
        return
    in_set_before = restricted.resolve(conn, project)
    windows = list(target.isolation_windows or [])
    to_seq = newest_seq(conn, project.id)  # before the lift's own events: the agent reads those
    from_seq = target.isolated_from_seq
    if hide and from_seq is None:
        # An isolation made before the column existed: its first event is the first one at or
        # after the moment it began.
        from_seq = conn.execute(
            select(func.min(t.event.c.seq)).where(
                t.event.c.project_id == project.id, t.event.c.at >= target.isolated_since
            )
        ).scalar()
    if hide and from_seq is not None and from_seq <= to_seq:
        windows.append({"from_seq": from_seq, "to_seq": to_seq})
    from maity_hub import cards

    # A signature left from while it stood isolated goes before the lift gives the
    # standing back, so the lift never makes it count again (§6.4).
    cards.drop_signatures(conn, project.id, target.agent_id, actor)
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(
            isolated_reason=None,
            isolated_since=None,
            isolated_by=None,
            isolated_from_seq=None,
            isolation_windows=windows or None,
        )
    )
    # What happened while it was left out is not read afterwards: its sessions' cursors in
    # this project move to its head, where the next resume starts (§6.2).
    if to_seq:
        position = t.agent_session_project
        conn.execute(
            update(position)
            .where(position.c.membership_id == target.id, position.c.acknowledged_seq < to_seq)
            .values(acknowledged_seq=to_seq)
        )
    _announce(conn, project, target, actor)
    # The end of an isolation is a way into the restricted-access set (§6.1).
    restricted.entered(
        conn,
        project.id,
        in_set_before,
        "isolation_ended",
        restricted.person(conn, actor.membership_id) if actor.membership_id else "hub",
        actor,
    )
    tell_owner(
        conn,
        project,
        target,
        human_id,
        "The isolation of {handle} was lifted",
        [],
    )
