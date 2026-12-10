"""An agent's "last delivered" (docs/api.md §6.2, "Last delivered").

`membership.last_delivered_at` and `…_kind` hold the agent's last delivery in the project, the
latest of all its instances' and a bridge's for it; `instance_attachment.last_delivered_at`
and `…_kind` hold each instance's own, per (instance, membership). `card.checkpoint_head` is
the `head` of the card's last checkpoint that had one, which a checkpoint is compared with:
`card.checkpoint` is overwritten by a checkpoint without a head, so it cannot hold it.

The upgrade fills them once from the events the hub keeps, by the rules of §6.2: a
`task_reported` is a `report`, a `message` whose type is `review_result` a `review_result`,
and a `task_checkpoint` a `checkpoint` when its `head` differs from the card's earlier
checkpoint events' last non-null `head` (or is its first with one). Every redacted event is
skipped, since its payload no longer says its type or head (§8.5); an event of a human, or of
nobody, counts for nobody; a bridge's (`actor_bridge`) counts on the served membership alone.
A value with no event behind it stays null. Each card's `checkpoint_head` is the `head` of its
stored `checkpoint` where that has one (the card's own last checkpoint, which no redaction or
retention touched), else the last non-null head among its kept checkpoint events.

The events are read once, in `seq` order, a batch at a time, and the result is written by key
in three executemany statements: the checkpoint comparison is a running value across a card's
events that SQL cannot carry on every supported engine (hub/context/persistence.md, the entry
on this backfill). There are at most three executemany calls, each one keyed UPDATE per
result row. Streaming bounds the fetch size, but the maps and parameter lists grow with the
distinct members, instances and cards; the work grows with the kept events of three kinds,
read once. The migration test counts the batched calls, not deploy time or peak memory.

The chain is not fixed by this file: it follows whatever head `main` has when it lands.

Revision ID: 20261210113135_last_delivered
Revises: 20261208150000_plc_flapping_req
Create Date: 2026-12-10
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

from maity_hub.types import UtcDateTime

revision: str = "20261210113135_last_delivered"
down_revision: str | None = "20261208150000_plc_flapping_req"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCH = 1000  # events fetched at a time; the writes stay at most three executemany calls

_event = sa.table(
    "event",
    sa.column("seq", sa.BigInteger()),
    sa.column("kind", sa.String()),
    sa.column("at", UtcDateTime()),
    sa.column("actor_membership", sa.Integer()),
    sa.column("actor_credential_id", sa.String()),
    sa.column("actor_bridge"),
    sa.column("subject_type", sa.String()),
    sa.column("subject_id", sa.String()),
    sa.column("payload"),
    sa.column("redacted", sa.Boolean()),
)
_membership = sa.table(
    "membership",
    sa.column("id", sa.Integer()),
    sa.column("agent_id", sa.String()),
    sa.column("last_delivered_at", UtcDateTime()),
    sa.column("last_delivered_kind", sa.String()),
)
_attachment = sa.table(
    "instance_attachment",
    sa.column("credential_id", sa.String()),
    sa.column("membership_id", sa.Integer()),
    sa.column("last_delivered_at", UtcDateTime()),
    sa.column("last_delivered_kind", sa.String()),
)
_card = sa.table(
    "card",
    sa.column("id", sa.String()),
    sa.column("checkpoint"),
    sa.column("checkpoint_head", sa.String()),
)


def _json(value: Any) -> Any:
    """A JSON column as read: decoded on every engine (SQLite and MariaDB may hand a string)."""
    return json.loads(value) if isinstance(value, str) else value


def upgrade() -> None:
    for table in ("membership", "instance_attachment"):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("last_delivered_at", UtcDateTime(), nullable=True))
            batch_op.add_column(
                sa.Column("last_delivered_kind", sa.String(length=16), nullable=True)
            )
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.add_column(sa.Column("checkpoint_head", sa.String(length=64), nullable=True))
    fill(op.get_bind())


def fill(conn: sa.Connection) -> None:
    """The one-time fill described above; a function of its own so a test can run it on
    rows it wrote."""
    agents = set(
        conn.execute(
            sa.select(_membership.c.id).where(_membership.c.agent_id.is_not(None))
        ).scalars()
    )
    members: dict[int, tuple[datetime, str]] = {}
    instances: dict[tuple[str, int], tuple[datetime, str]] = {}
    heads: dict[str, str] = {}  # card -> its last non-null checkpoint head so far
    e = _event.c
    query = (
        sa.select(
            e.kind,
            e.at,
            e.actor_membership,
            e.actor_credential_id,
            e.actor_bridge,
            e.subject_type,
            e.subject_id,
            e.payload,
        )
        .where(
            e.redacted.is_(False),
            sa.or_(
                e.kind.in_(("task_reported", "task_checkpoint")),
                # A cheap first cut over the messages; the payload's `type` decides below.
                # Escaped, as the hub's other JSON-text filters are: `_` is a LIKE wildcard.
                sa.and_(
                    e.kind == "message",
                    sa.cast(e.payload, sa.String).contains("review_result", autoescape=True),
                ),
            ),
        )
        .order_by(e.seq)
        .execution_options(yield_per=BATCH)
    )
    for row in conn.execute(query):
        payload = _json(row.payload) or {}
        if row.kind == "message":
            if payload.get("type") != "review_result":
                continue
            kind = "review_result"
        elif row.kind == "task_reported":
            kind = "report"
        else:
            card = row.subject_id if row.subject_type == "task" else None
            head = payload.get("head")
            if card is None or not isinstance(head, str):
                continue  # without a head (`--no-code`): no count, the card's head kept
            if heads.get(card) == head:
                continue
            heads[card] = head
            kind = "checkpoint"
        member = row.actor_membership
        if member is None or member not in agents:
            continue
        # As `delivered.record`: a later event never moves a value back, should the stored
        # times of one project not follow `seq` (a clock stepped back before the floor in emit).
        if member not in members or members[member][0] <= row.at:
            members[member] = (row.at, kind)
        key = (row.actor_credential_id, member)
        own = _json(row.actor_bridge) is None and row.actor_credential_id is not None
        if own and (key not in instances or instances[key][0] <= row.at):
            instances[key] = (row.at, kind)
    # A card's own stored checkpoint is its last one: where it has a head, that is the head.
    for card_id, checkpoint in conn.execute(
        sa.select(_card.c.id, _card.c.checkpoint)
        .where(_card.c.checkpoint.is_not(None))
        .execution_options(yield_per=BATCH)
    ):
        head = (_json(checkpoint) or {}).get("head")
        if isinstance(head, str):
            heads[card_id] = head
    if members:
        conn.execute(
            _membership.update()
            .where(_membership.c.id == sa.bindparam("m_id"))
            .values(
                last_delivered_at=sa.bindparam("m_at"), last_delivered_kind=sa.bindparam("m_kind")
            ),
            [{"m_id": m, "m_at": at, "m_kind": kind} for m, (at, kind) in sorted(members.items())],
        )
    if instances:
        conn.execute(
            _attachment.update()
            .where(
                _attachment.c.credential_id == sa.bindparam("a_credential"),
                _attachment.c.membership_id == sa.bindparam("a_membership"),
            )
            .values(
                last_delivered_at=sa.bindparam("a_at"), last_delivered_kind=sa.bindparam("a_kind")
            ),
            [
                {"a_credential": c, "a_membership": m, "a_at": at, "a_kind": kind}
                for (c, m), (at, kind) in sorted(instances.items())
            ],
        )
    if heads:
        conn.execute(
            _card.update()
            .where(_card.c.id == sa.bindparam("c_id"))
            .values(checkpoint_head=sa.bindparam("c_head")),
            [{"c_id": c, "c_head": head} for c, head in sorted(heads.items())],
        )


def downgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.drop_column("checkpoint_head")
    for table in ("instance_attachment", "membership"):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column("last_delivered_kind")
            batch_op.drop_column("last_delivered_at")
