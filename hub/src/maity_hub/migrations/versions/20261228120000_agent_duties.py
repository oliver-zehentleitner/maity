"""The agent calendar, C1 (docs/api.md §21): member duties, their occurrences and the gate on an
agent's own wakes.

- `duty`: a duty of one agent membership (§21.1), its schedule, where its due times count from
  (`anchor`) and the last one handled (`last_slot`), the reminder settings, whether the agent set
  it for itself (`self_set`) and who wrote its text.
- `duty_occurrence`: one due time of a duty (§21.2), its holder, state, counters, close and the
  owner's inbox request of an escalation; unique per duty and due time, the worker's key. No
  foreign key on `duty_id`: a deleted duty's occurrences keep it.
- `duty_wake`: when the last `duty_due` of an agent's own duties went to it (§21.1, the
  15-minute gate).

Empty, no backfill: no duty existed before. The downgrade drops the three tables, and with them
every duty and occurrence written since.

Revision ID: 20261228120000_agent_duties
Revises: 20261229050000_allow_incoming
Create Date: 2026-12-28
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision: str = "20261228120000_agent_duties"
down_revision: str | None = "20261229050000_allow_incoming"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)
BIG_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TABLE_OPTIONS: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
}
ID = 40
INSTANCE = 5
TITLE = 200


def upgrade() -> None:
    op.create_table(
        "duty",
        sa.Column("id", sa.String(ID), nullable=False),
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("owner_member_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(TITLE), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("schedule", JSON_VALUE, nullable=False),
        sa.Column("anchor", TIMESTAMP, nullable=False),
        sa.Column("last_slot", TIMESTAMP, nullable=True),
        sa.Column("next_due_at", TIMESTAMP, nullable=True),
        sa.Column("remind_minutes", sa.Integer(), nullable=False),
        sa.Column("escalate_after", sa.Integer(), nullable=False),
        sa.Column("max_snoozes", sa.Integer(), nullable=False),
        sa.Column("escalate_to", sa.String(ID), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("self_set", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(ID), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.Column("edited_by", sa.String(ID), nullable=True),
        sa.Column("edited_at", TIMESTAMP, nullable=True),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["owner_member_id"], ["membership.id"]),
        sa.PrimaryKeyConstraint("id"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_duty_next_due_at", "duty", ["next_due_at"])
    op.create_index("ix_duty_project_owner", "duty", ["project_id", "owner_member_id", "enabled"])
    op.create_table(
        "duty_occurrence",
        sa.Column("id", sa.String(ID), nullable=False),
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("duty_id", sa.String(ID), nullable=False),
        sa.Column("due_at", TIMESTAMP, nullable=False),
        sa.Column("holder_member_id", sa.Integer(), nullable=False),
        sa.Column("holder_instance", sa.String(INSTANCE), nullable=True),
        sa.Column("offered_to", JSON_VALUE, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("reminders", sa.Integer(), nullable=False),
        sa.Column("unanswered", sa.Integer(), nullable=False),
        sa.Column("snoozes", sa.Integer(), nullable=False),
        sa.Column("missed_slots", sa.Integer(), nullable=False),
        sa.Column("next_remind_at", TIMESTAMP, nullable=True),
        sa.Column("escalated_at", TIMESTAMP, nullable=True),
        sa.Column("escalated_to", sa.String(ID), nullable=True),
        sa.Column("last_attempt", sa.Integer(), nullable=True),
        sa.Column("due_done", sa.Boolean(), nullable=False),
        sa.Column("last_due_seq", BIG_ID, nullable=True),
        sa.Column("cover", JSON_VALUE, nullable=True),
        sa.Column("closed", JSON_VALUE, nullable=True),
        sa.Column("request_id", sa.String(ID), nullable=True),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["holder_member_id"], ["membership.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("duty_id", "due_at", name="uq_duty_occurrence_duty_due"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_duty_occurrence_state_remind", "duty_occurrence", ["state", "next_remind_at"]
    )
    op.create_index(
        "ix_duty_occurrence_holder",
        "duty_occurrence",
        ["project_id", "holder_member_id", "state"],
    )
    op.create_table(
        "duty_wake",
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("membership_id", sa.Integer(), nullable=False),
        sa.Column("last_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["membership_id"], ["membership.id"]),
        sa.PrimaryKeyConstraint("project_id", "membership_id"),
        **TABLE_OPTIONS,
    )


def downgrade() -> None:
    # drop_table alone: the tables take their indexes along. On MariaDB ix_duty_project_owner and
    # ix_duty_occurrence_holder are the indexes the foreign keys on project_id use, and an index a
    # foreign key needs cannot be dropped on its own (error 1553; hub/context/persistence.md).
    op.drop_table("duty_wake")
    op.drop_table("duty_occurrence")
    op.drop_table("duty")
