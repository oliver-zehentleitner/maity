"""The resume packet's `duties` (docs/api.md §21.5): `{due, offered, next}`, always present, all
three empty without duties and for an agent with trust `outside`. `offered` stays empty until
the role duties' offer (C3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.duties import duties, occurrences
from maity_hub.duties import schedule as sched
from maity_hub.scopes import OUTSIDE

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
    items = []
    for row in rows:
        duty = duties.load(conn, row.duty_id)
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


def _next(conn: Connection, mine: Membership) -> list[dict[str, Any]]:
    d = t.duty.c
    found: list[tuple[datetime, str, Any]] = []
    for duty in conn.execute(
        select(t.duty).where(
            d.project_id == mine.project.id,
            d.owner_member_id == mine.id,
            d.enabled.is_(True),
            d.next_due_at.is_not(None),
        )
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
    if mine.trust == OUTSIDE or mine.kind != "agent":
        return empty()
    return {"due": _due(conn, mine), "offered": [], "next": _next(conn, mine)}
