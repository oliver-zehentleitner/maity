"""Removing a member resets every seat that names it (docs/api.md §6.2), and a trust or
role change resets the seats the new trust or role may not hold.

A seat names one member to act for the project or a card, or to stand in for one. The
removal's transaction sets each seat the removed member held to its fallback — never to
another member chosen in passing, and never a reason to refuse the removal — and tells
the humans who name the next holder. Every removal comes through here: `DELETE
…/members/{id}` and an agent profile's cascade (§6.3) alike.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, or_, select, update

from maity_hub import availability, cards, clock, policy, rules
from maity_hub import tables as t
from maity_hub.events import Actor
from maity_hub.principals import member_id
from maity_hub.restricted import SEATED_TRUSTS
from maity_hub.scopes import counts_as, in_admin_team

REASON = "member_removed"
DEMOTED = "member_demoted"


def reset(conn: Connection, project_id: str, removed: Any, actor: Actor | None) -> None:
    """Reset the seats `removed` (its membership row, already inactive) held."""
    _reset(conn, project_id, removed, actor, REASON, arbiter=True, coordinator=True)
    principal = member_id(removed)
    deciders = _deciders(conn, project_id)
    availability.drop_substitute(conn, project_id, principal, deciders, actor)


def demoted(conn: Connection, project_id: str, member: Any, actor: Actor | None) -> None:
    """After a trust or role change of `member` (its row as it is now): a guest holds no
    arbiter seat, only an admin agent stands in for the coordinator, and only a reviewing
    agent with trust `owner`, `admin` or `member` leads the review (§2.3, §6.1). A seat it
    may no longer hold goes to the fallback a removal gives it (§6.2)."""
    _reset(
        conn,
        project_id,
        member,
        actor,
        DEMOTED,
        arbiter=member.trust == "guest",
        coordinator=False,
        substitute=not (member.agent_id is not None and in_admin_team(member.trust, member.role)),
        review_lead=not may_lead_review(member),
    )


def may_lead_review(member: Any | None) -> bool:
    """Whether a membership row may hold `policy.review_lead` (§6.1): an active agent with
    trust `owner`, `admin` or `member` (`restricted.SEATED_TRUSTS`, named, so that `guest`,
    `outside` and any trust added later stay out) whose role counts as reviewer (the built-in
    `reviewer` or `purple-team`, or a project role based on `reviewer`: `purple-team` is no
    project role's base, `scopes.BASES`). A human never holds it."""
    return bool(
        member is not None
        and member.active is True
        and member.agent_id is not None
        and member.trust in SEATED_TRUSTS
        and counts_as(member.role_base) == "reviewer"
    )


def review_lead_of(conn: Connection, project: Any) -> str | None:
    """The review lead as a reader takes it: the policy's agent id, or None while the seat is
    unset or its holder is isolated or may not hold it now, which reads as unset, as the
    coordinator seat routes past an isolated agent (§6.1, §6.2 "Isolation")."""
    held = review_lead_row(conn, project)
    return None if held is None else str(held.agent_id)


def review_lead_row(conn: Connection, project: Any) -> Any | None:
    """`review_lead_of` as the holder's membership row, for a caller that reads it further
    (`review_wake`): one read, none while the seat is unset."""
    seat: str | None = project.review_lead
    if seat is None:
        return None
    m = t.membership.c
    held = conn.execute(
        select(t.membership).where(
            m.project_id == project.id, m.agent_id == seat, m.active.is_(True)
        )
    ).first()
    if held is None or held.isolated_since is not None or not may_lead_review(held):
        return None
    return held


def rebased(conn: Connection, project_id: str, actor: Actor | None) -> None:
    """After a `PUT …/roles` moved project roles to another base (§2.3): a review lead whose
    role no longer counts as reviewer loses the seat, as at a role change (§6.2)."""
    principal = conn.execute(
        select(t.project.c.review_lead).where(t.project.c.id == project_id)
    ).scalar()
    if principal is None:
        return
    held = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project_id,
            t.membership.c.agent_id == principal,
            t.membership.c.active.is_(True),
        )
    ).first()
    if held is not None and not may_lead_review(held):
        _reset(
            conn,
            project_id,
            held,
            actor,
            DEMOTED,
            arbiter=False,
            coordinator=False,
            substitute=False,
            review_lead=True,
        )


def _reset(
    conn: Connection,
    project_id: str,
    member: Any,
    actor: Actor | None,
    reason: str,
    *,
    arbiter: bool,
    coordinator: bool,
    substitute: bool = True,
    review_lead: bool = True,
) -> None:
    principal = member_id(member)
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    deciders = _deciders(conn, project_id)
    new = policy.of(project)
    if arbiter and project.contract_arbiter == principal:
        new["contract_arbiter"] = _arbiter_fallback(conn, project_id, member)
    if coordinator and project.coordinator == principal:
        new["coordinator"] = "trust:admin"  # its default (§6.1)
    if substitute and project.coordinator_substitute == principal:
        new["coordinator_substitute"] = None
    if review_lead and project.review_lead == principal:
        new["review_lead"] = None  # unset, its default (§6.1)
    # One `policy_changed` carries every policy field the change reset (§6.2).
    if new != policy.of(project):
        conn.execute(
            update(t.project).where(t.project.c.id == project_id).values(**policy.columns(new))
        )
        rules.bump(
            conn,
            project,
            "policy_changed",
            ["all", *deciders],
            {
                "old": policy.shown(conn, policy.of(project)),
                "new": policy.shown(conn, new),
                "reason": reason,
            },
            actor=actor,
        )
    if arbiter:
        _reset_card_arbiters(conn, project, principal, member, new, deciders, actor)


def routed_arbiter(conn: Connection, project: Any, seat: str | None = None) -> str:
    """The contract arbiter as routing reads it, the policy's or the one a card names
    (`seat`): an isolated agent, or a member with trust `guest`, is routed past as if the
    seat held its default after a removal (§2.3, §6.2 "Isolation")."""
    seat = project.contract_arbiter if seat is None else seat
    if seat == "trust:admin":
        return seat
    m = t.membership.c
    held = conn.execute(
        select(t.membership).where(
            m.project_id == project.id,
            or_(m.agent_id == seat, m.human_id == seat),
            m.active.is_(True),
            or_(m.isolated_since.isnot(None), m.trust == "guest"),
        )
    ).first()
    if held is None:
        return seat
    if seat != project.contract_arbiter:
        # A card's seat as at a removal (§6.2): a human's to the owner, never on to the
        # policy's arbiter, which may be an agent; an agent's to the policy's first.
        if held.human_id is not None:
            return _owner(conn, project.id)
        return routed_arbiter(conn, project)
    return _arbiter_fallback(conn, project.id, held)


def _deciders(conn: Connection, project_id: str) -> list[str]:
    """`member:<id>` of every human with trust `owner` or `admin`: they name the next
    holder, so each reset is addressed to them, not only broadcast. A proxy holds no seat
    and names none (§2.3)."""
    from maity_hub import access

    return access.admin_humans(conn, project_id)


def _owner(conn: Connection, project_id: str) -> str:
    """The human with trust `owner` (with several, the one who joined first). None is
    left only in an archived project whose last owner deleted the account (§2.9): there
    the seat falls to `trust:admin`, the policy's default (§6.1)."""
    owner: str | None = conn.execute(
        select(t.membership.c.human_id)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.trust == "owner",
            t.membership.c.active.is_(True),
        )
        .order_by(t.membership.c.joined_at)
        .limit(1)
    ).scalar()
    return owner if owner is not None else "trust:admin"


def _arbiter_fallback(conn: Connection, project_id: str, removed: Any) -> str:
    """An agent's seat goes to `trust:admin` while an admin is left, a human's to the
    owner: a seat a human held never lands on an agent this way (§6.12)."""
    if removed.agent_id is not None:
        admin = conn.execute(
            select(t.membership.c.id)
            .where(
                t.membership.c.project_id == project_id,
                t.membership.c.trust == "admin",
                t.membership.c.role != "proxy",
                t.membership.c.active.is_(True),
                t.membership.c.isolated_since.is_(None),  # an isolated admin is none (§6.2)
            )
            .limit(1)
        ).first()
        if admin is not None:
            return "trust:admin"
    return _owner(conn, project_id)


def _reset_card_arbiters(
    conn: Connection,
    project: Any,
    principal: str,
    removed: Any,
    new_policy: dict[str, Any],
    deciders: list[str],
    actor: Actor | None,
) -> None:
    """An open contract card's arbiter: the policy's after the reset for an agent, the
    owner for a human — never `trust:admin`. A closed card keeps it, as a record."""
    from maity_hub.card_events import audience, emit_task_updated

    fallback = (
        new_policy["contract_arbiter"] if removed.agent_id is not None else _owner(conn, project.id)
    )
    found = conn.execute(
        select(t.card)
        .where(
            t.card.c.project_id == project.id,
            t.card.c.kind == "contract",
            t.card.c.status.notin_(cards.CLOSED),
        )
        .order_by(t.card.c.id)
    ).all()
    for card in found:
        contract = dict(card.contract or {})
        if contract.get("arbiter") != principal:
            continue
        contract["arbiter"] = fallback
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(contract=contract, updated_at=clock.now())
        )
        updated = conn.execute(select(t.card).where(t.card.c.id == card.id)).one()
        usual = audience(conn, updated)
        emit_task_updated(
            conn,
            project.id,
            updated,
            {
                "id": card.id,
                "fields": ["contract"],
                "contract": contract,
                # The hub's own change: an event, not history (§6.15), so no entry to name.
                "history": [],
                "project_state": project.state,
            },
            actor=actor,
            readers=[*usual, *(d for d in deciders if d not in usual)],
        )
