"""Agent chats (docs/api.md §9.8): the room, its two agents, its messages and read marks.

Every table and column of §9.8, so the later parts of it (messages, review, redaction, the
resume packet, the export, screening by a decision model) need no revision of their own:

- `agent_chat`: the room. The pair is kept in the order of the two ids, and `is_open` is true
  while the chat is open and NULL after: `uq_agent_chat_one_open` over the three lets a pair
  have one open chat and any number of closed ones, on every engine.
- `agent_chat_participant`: the two agents, each with its owner at the opening, the opening
  owner's first (`slot` 0); `admitted_at` null while the agent waits for its owner's yes.
- `agent_chat_message`: a message with its delivery state, one of six; `seq` is null until the
  message leaves its author's side; the columns of the review, of the redaction and of the
  decision model (since when it waits, the `set_at` it entered `screening` under, the claim),
  and `flag`, what the model's verdict left on it: `model_hold`, `model_failed` or NULL.
  Nothing writes `flag` yet.
- `agent_chat_read`: an agent's read mark.
- `agent_profile.agent_chat_outgoing`: `direct` or `review`, not null, default `direct`, which
  every profile stored before reads as.

Nothing is filled: no agent chat exists before this revision. The downgrade drops the tables
whole, with every chat and message in them, and the column.

Revision ID: 20261229120000_agent_chats
Revises: 20261229050000_allow_incoming
Create Date: 2026-12-29
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

from maity_hub.types import BIG_ID, JSON_VALUE, MARKDOWN_TEXT

revision: str = "20261229120000_agent_chats"
down_revision: str | None = "20261229050000_allow_incoming"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
MYSQL: dict[str, Any] = {
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
}
OUTGOING = "agent_chat_outgoing IN ('direct', 'review')"
STATES = "state IN ('review', 'returned', 'screening', 'held', 'delivered', 'dropped')"
SEQ = (
    "(state IN ('review', 'returned') AND seq IS NULL)"
    " OR state = 'dropped'"
    " OR (state IN ('screening', 'held', 'delivered') AND seq IS NOT NULL)"
)
FLAG = "flag IS NULL OR flag IN ('model_hold', 'model_failed')"
OPEN_OR_CLOSED = (
    "(is_open IS NOT NULL AND closed_at IS NULL) OR (is_open IS NULL AND closed_at IS NOT NULL)"
)


def _id(name: str, nullable: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(length=40), nullable=nullable)


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}")
    )


def upgrade() -> None:
    with op.batch_alter_table("agent_profile", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "agent_chat_outgoing",
                sa.String(length=8),
                nullable=False,
                server_default="direct",
            )
        )
        batch_op.create_check_constraint(op.f("ck_agent_profile_agent_chat_outgoing"), OUTGOING)
    op.create_table(
        "agent_chat",
        _id("id"),
        _id("created_by"),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        _id("low_agent_id"),
        _id("high_agent_id"),
        sa.Column("is_open", sa.Boolean(), nullable=True),
        sa.Column("closed_at", TIMESTAMP, nullable=True),
        sa.Column("closed_reason", sa.String(length=32), nullable=True),
        _id("closed_by", nullable=True),
        sa.Column("last_message_at", TIMESTAMP, nullable=True),
        sa.Column("next_seq", BIG_ID, nullable=False),
        sa.CheckConstraint("is_open IS NOT FALSE", name=op.f("ck_agent_chat_is_open_true_or_null")),
        sa.CheckConstraint("low_agent_id < high_agent_id", name=op.f("ck_agent_chat_pair_order")),
        sa.CheckConstraint(OPEN_OR_CLOSED, name=op.f("ck_agent_chat_open_or_closed")),
        _fk("agent_chat", "created_by", "human"),
        _fk("agent_chat", "low_agent_id", "agent_profile"),
        _fk("agent_chat", "high_agent_id", "agent_profile"),
        _fk("agent_chat", "closed_by", "human"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_chat")),
        sa.UniqueConstraint(
            "low_agent_id", "high_agent_id", "is_open", name="uq_agent_chat_one_open"
        ),
        **MYSQL,
    )
    op.create_index("ix_agent_chat_created_by", "agent_chat", ["created_by", "is_open"])
    op.create_index("ix_agent_chat_high_agent", "agent_chat", ["high_agent_id"])
    op.create_table(
        "agent_chat_participant",
        _id("conversation_id"),
        _id("agent_id"),
        _id("owner_id"),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("admitted_at", TIMESTAMP, nullable=True),
        sa.Column("window_after", BIG_ID, server_default="0", nullable=False),
        sa.CheckConstraint("slot IN (0, 1)", name=op.f("ck_agent_chat_participant_slot")),
        _fk("agent_chat_participant", "conversation_id", "agent_chat"),
        _fk("agent_chat_participant", "agent_id", "agent_profile"),
        _fk("agent_chat_participant", "owner_id", "human"),
        sa.PrimaryKeyConstraint(
            "conversation_id", "agent_id", name=op.f("pk_agent_chat_participant")
        ),
        sa.UniqueConstraint("conversation_id", "slot", name="uq_agent_chat_participant_slot"),
        **MYSQL,
    )
    op.create_index("ix_agent_chat_participant_agent", "agent_chat_participant", ["agent_id"])
    op.create_index("ix_agent_chat_participant_owner", "agent_chat_participant", ["owner_id"])
    op.create_table(
        "agent_chat_message",
        _id("id"),
        _id("conversation_id"),
        sa.Column("seq", BIG_ID, nullable=True),
        _id("author_id"),
        _id("recipient_id"),
        sa.Column("from_instance", sa.String(length=5), nullable=True),
        sa.Column("body", MARKDOWN_TEXT, nullable=True),
        sa.Column("sent_at", TIMESTAMP, nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=True),
        sa.Column("flag", sa.String(length=16), nullable=True),
        _id("delivery_by", nullable=True),
        sa.Column("delivery_at", TIMESTAMP, nullable=False),
        sa.Column("delivered_at", TIMESTAMP, nullable=True),
        sa.Column("read_at", TIMESTAMP, nullable=True),
        sa.Column("screening_since", TIMESTAMP, nullable=True),
        sa.Column("screening_set_at", TIMESTAMP, nullable=True),
        sa.Column("screening_claimed_at", TIMESTAMP, nullable=True),
        _id("screening_claim", nullable=True),
        sa.Column("reviewed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("review_action", sa.String(length=8), nullable=True),
        sa.Column("review_feedback", sa.String(length=2000), nullable=True),
        _id("review_by", nullable=True),
        sa.Column("review_at", TIMESTAMP, nullable=True),
        sa.Column("redacted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("redaction", JSON_VALUE, nullable=True),
        sa.CheckConstraint(STATES, name=op.f("ck_agent_chat_message_state")),
        sa.CheckConstraint(SEQ, name=op.f("ck_agent_chat_message_seq_shape")),
        sa.CheckConstraint(FLAG, name=op.f("ck_agent_chat_message_flag")),
        sa.CheckConstraint(
            "author_id <> recipient_id", name=op.f("ck_agent_chat_message_two_agents")
        ),
        _fk("agent_chat_message", "conversation_id", "agent_chat"),
        _fk("agent_chat_message", "author_id", "agent_profile"),
        _fk("agent_chat_message", "recipient_id", "agent_profile"),
        _fk("agent_chat_message", "delivery_by", "human"),
        _fk("agent_chat_message", "review_by", "human"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_chat_message")),
        sa.UniqueConstraint(
            "conversation_id", "seq", name="uq_agent_chat_message_conversation_id_seq"
        ),
        **MYSQL,
    )
    op.create_index(
        "ix_agent_chat_message_state", "agent_chat_message", ["conversation_id", "state"]
    )
    op.create_index(
        "ix_agent_chat_message_recipient",
        "agent_chat_message",
        ["recipient_id", "conversation_id", "state"],
    )
    op.create_index(
        "ix_agent_chat_message_author",
        "agent_chat_message",
        ["author_id", "conversation_id", "state"],
    )
    op.create_index(
        "ix_agent_chat_message_screening", "agent_chat_message", ["state", "screening_since"]
    )
    op.create_table(
        "agent_chat_read",
        _id("agent_id"),
        _id("conversation_id"),
        sa.Column("last_seq", BIG_ID, nullable=False),
        _fk("agent_chat_read", "agent_id", "agent_profile"),
        _fk("agent_chat_read", "conversation_id", "agent_chat"),
        sa.PrimaryKeyConstraint("agent_id", "conversation_id", name=op.f("pk_agent_chat_read")),
        **MYSQL,
    )
    op.create_index(
        op.f("ix_agent_chat_read_conversation_id"), "agent_chat_read", ["conversation_id"]
    )


def downgrade() -> None:
    # The tables go whole: MariaDB refuses to drop an index a foreign key still needs
    # (hub/context/persistence.md, "A downgrade drops a table whole").
    op.drop_table("agent_chat_read")
    op.drop_table("agent_chat_message")
    op.drop_table("agent_chat_participant")
    op.drop_table("agent_chat")
    with op.batch_alter_table("agent_profile", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_agent_profile_agent_chat_outgoing"), type_="check")
        batch_op.drop_column("agent_chat_outgoing")
