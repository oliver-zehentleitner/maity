"""The resume packet's `duties` (docs/api.md §21.5): `{due, offered, next}`, always present, all
three empty without duties and for an agent with trust `outside` or `guest`."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, or_, select

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.duties import duties, occurrences
from maity_hub.duties import schedule as sched
from maity_hub.policy import CLOSED_STATES
from maity_hub.scopes import OUTSIDE, counts_as

DUE_MAX = OFFERED_MAX = 20
NEXT_MAX = 3


def empty() -> dict[str, list[Any]]:
    return {"due": [], "offered": [], "next": []}


def _text(duty: Any | None, cut: bool) -> dict[str, Any]:
    text = occurrences.text_of(duty)
    if cut:
        body, truncated = occurrences.cut_body(text["body"])
        text["body"] = body
        if truncated:
            text["body_truncated"] = True
    return text


def _due(conn: Connection, mine: Membership) -> list[dict[str, Any]]:
    o = t.duty_occurrence.c
    rows = conn.execute(
        select(t.duty_occurrence)
        .where(
            o.project_id == mine.project.id,
            o.holder_member_id == mine.id,
            o.state == "pending",
        )
        .order_by(o.due_at, o.id)
        .limit(DUE_MAX)
    ).all()
    loaded = {
        duty.id: duty
        for duty in conn.execute(
            select(t.duty).where(t.duty.c.id.in_({row.duty_id for row in rows}))
        ).all()
    }  # one read for the page, as the occurrence list reads its duties
    items = []
    for row in rows:
        duty = loaded.get(row.duty_id)
        items.append(
            {
                "occurrence": row.id,
                "duty_id": row.duty_id,
                **_text(duty, cut=True),
                "due_at": clock.rfc3339(row.due_at),
                "attempt": row.last_attempt or 0,
                "reminders": row.reminders,
                "unanswered": row.unanswered,
                "snoozes": row.snoozes,
                "next_remind_at": clock.rfc3339_or_none(row.next_remind_at),
                "escalated_at": clock.rfc3339_or_none(row.escalated_at),
                "cover": row.cover,
            }
        )
    return items


def _offered(conn: Connection, mine: Membership) -> list[dict[str, Any]]:
    """Untaken occurrences offered to `mine`, oldest `due_at` first, at most `OFFERED_MAX`."""
    o = t.duty_occurrence.c
    candidates = conn.execute(
        select(t.duty_occurrence)
        .where(
            o.project_id == mine.project.id,
            o.holder_member_id.is_(None),
            o.state == "pending",
        )
        .order_by(o.due_at, o.id)
    ).all()
    rows = [r for r in candidates if mine.principal_id in (r.offered_to or [])][:OFFERED_MAX]
    if not rows:
        return []
    loaded = {
        duty.id: duty
        for duty in conn.execute(
            select(t.duty).where(t.duty.c.id.in_({row.duty_id for row in rows}))
        ).all()
    }
    items = []
    for row in rows:
        duty = loaded.get(row.duty_id)
        items.append(
            {
                "occurrence": row.id,
                "duty_id": row.duty_id,
                **_text(duty, cut=True),
                "role": duty.owner_role if duty is not None else None,
                "due_at": clock.rfc3339(row.due_at),
                "attempt": row.last_attempt or 0,
            }
        )
    return items


def _eligible_roles(mine: Membership) -> set[str]:
    if (
        mine.row.isolated_since is not None
        or mine.role in duties.NO_OWNER_ROLES
        or mine.role_base in duties.NO_OWNER_ROLES
    ):
        return set()
    return {mine.role, mine.role_base, counts_as(mine.role_base)}


def _next(conn: Connection, mine: Membership) -> list[dict[str, Any]]:
    """The next `NEXT_MAX` due times of the member's own duties and of the role duties it may
    be offered. A duty's later times all come after its `next_due_at`, so they are among the
    duties with the `NEXT_MAX` earliest ones: only those are read, and only theirs computed."""
    if mine.project.state in CLOSED_STATES:
        return []  # nothing opens while the project is closed (§21.2)
    d = t.duty.c
    roles = _eligible_roles(mine)
    owner_match = (
        or_(d.owner_member_id == mine.id, d.owner_role.in_(roles))
        if roles
        else (d.owner_member_id == mine.id)
    )
    found: list[tuple[datetime, str, Any]] = []
    for duty in conn.execute(
        select(t.duty)
        .where(
            d.project_id == mine.project.id,
            owner_match,
            d.enabled.is_(True),
            d.next_due_at.is_not(None),
        )
        .order_by(d.next_due_at, d.id)
        .limit(NEXT_MAX)
    ).all():
        times = [duty.next_due_at]
        if not sched.is_one_off(duty.schedule):
            times += sched.next_due(duty.schedule, duty.next_due_at, duty.anchor, NEXT_MAX - 1)
        found += [(at, duty.id, duty) for at in times]
    found.sort(key=lambda entry: (entry[0], entry[1]))
    return [
        {
            "duty_id": duty.id,
            "title": duty.title,
            "created_by": duty.created_by,
            "edited_by": duty.edited_by,
            "due_at": clock.rfc3339(at),
        }
        for at, _, duty in found[:NEXT_MAX]
    ]


def block(conn: Connection, mine: Membership) -> dict[str, list[Any]]:
    """Empty for an agent with trust `outside` or `guest`: neither holds a duty (§21.1)."""
    if mine.trust in (OUTSIDE, "guest") or mine.kind != "agent":
        return empty()
    return {"due": _due(conn, mine), "offered": _offered(conn, mine), "next": _next(conn, mine)}
