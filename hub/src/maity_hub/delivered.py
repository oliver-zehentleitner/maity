"""An agent's "last delivered" (docs/api.md §6.2, "Last delivered").

Three acts count: a completion report the hub accepts (`report`), a `review_result` message it
stores, held by the agent firewall included (`review_result`), and a checkpoint whose `head`
differs from the card's last non-null checkpoint `head` (`checkpoint`). Each is written here,
in place and in the transaction of the write that accepts it, on the instance's attachment in
that project and on the membership; a bridge's act for the served agent on the membership
alone, since the bridge's call carries no instance of it. Nothing is read back from the events:
a redaction or the events' retention leaves the value as it is. An `Idempotency-Key` replay
never runs the route's action, so it counts nothing.

The value is self-attested and a reading aid: nothing in the hub reads it to decide anything.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, or_, update

from maity_hub import clock
from maity_hub import tables as t

REPORT = "report"
REVIEW_RESULT = "review_result"
CHECKPOINT = "checkpoint"
KINDS = (REPORT, REVIEW_RESULT, CHECKPOINT)


def new_head(stored: str | None, head: str | None) -> bool:
    """Whether a checkpoint with `head` counts against the card's last non-null head: a head
    that differs from it, or the card's first with one; never a checkpoint without a head."""
    return head is not None and head != stored


def record(conn: Connection, mine: Any, credential_id: str | None, kind: str, at: datetime) -> None:
    """`kind` delivered at `at` by the caller of `mine` (an `access.Membership`), whose call
    came with `credential_id`. A human's membership carries no value (§6.2). The instance's
    row first, then the membership's: the order authentication's side effects write them
    (hub/context/persistence.md 308ec265). A later write never moves a value back: two
    replicas' clocks may differ by a little."""
    if kind not in KINDS:
        raise ValueError(f"not a delivery: {kind!r}")
    if mine.kind != "agent":
        return
    if not mine.bridged and mine.instance is not None and credential_id is not None:
        a = t.instance_attachment
        conn.execute(
            update(a)
            .where(
                a.c.credential_id == credential_id,
                a.c.membership_id == mine.id,
                or_(a.c.last_delivered_at.is_(None), a.c.last_delivered_at <= at),
            )
            .values(last_delivered_at=at, last_delivered_kind=kind)
        )
    m = t.membership
    conn.execute(
        update(m)
        .where(
            m.c.id == mine.id,
            or_(m.c.last_delivered_at.is_(None), m.c.last_delivered_at <= at),
        )
        .values(last_delivered_at=at, last_delivered_kind=kind)
    )


def view(at: datetime | None, kind: str | None) -> dict[str, str] | None:
    """`last_delivered` as the member view and the instance view carry it: `{at, kind}`, or
    null while the hub has no delivery on record."""
    if at is None or kind is None:
        return None
    return {"at": clock.rfc3339(at), "kind": kind}


def without(payload: dict[str, Any]) -> dict[str, Any]:
    """The member view a `member_joined` or `member_updated` carries (§8.2): without
    `last_delivered`, at the top level and in every entry of `instances`, so the event log
    holds no stale copy of it. A copy; the caller's view, which may be its HTTP answer, keeps
    the field."""
    if "last_delivered" not in payload and not any(
        isinstance(i, dict) and "last_delivered" in i for i in payload.get("instances") or ()
    ):
        return payload
    shown = {k: v for k, v in payload.items() if k != "last_delivered"}
    if isinstance(payload.get("instances"), list):
        shown["instances"] = [
            ({k: v for k, v in i.items() if k != "last_delivered"} if isinstance(i, dict) else i)
            for i in payload["instances"]
        ]
    return shown
