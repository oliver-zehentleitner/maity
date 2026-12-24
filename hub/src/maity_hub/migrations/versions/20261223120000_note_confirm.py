"""An agent's public note waits for its owner's go (docs/api.md §6.3, "The public note").

- `agent_profile.public_note_changes`: `autonomous` (a write is live at once, with a notice
  to the owner) or `confirm` (each new text waits for the owner's go); the owner's choice,
  `autonomous` for every profile, the existing ones included.
- `public_note_pending`: the text that waits for the owner's go, at most one per profile,
  keyed by the profile, with the request filed for it and who wrote it (as the note's
  `by_*`). Empty, no backfill: nothing waited before.
- `ix_request_to_profile_status` on `request (to_profile, status)`: the note's lookups of a
  profile's open requests and of the owner's last answer (`public_note._open`,
  `last_decision`) read every request of the instance without it. On MariaDB the foreign key
  on `to_profile` had made an index of its own, named after the key; InnoDB may drop that
  one now that this one serves the key.

The downgrade drops the table, and with it every text that waits, and the column; the open
requests stay open (no downgrade closes requests). A `go` on one after the upgrade again
finds no text waiting for it and is refused (`proposer_lost`,
`public_note._settle_consent`); a `no` or the owner's withdrawal closes it. The index goes
too: on MariaDB it may be the only one the foreign key on `to_profile` has, and MariaDB refuses
to drop an index a foreign key needs (error 1553), so there the key goes first and comes back
after, making its own index again, as 20261213011231_verdict_set_seq does. No row is
rewritten.

Revision ID: 20261223120000_note_confirm
Revises: 20261224120000_head_approvals
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261223120000_note_confirm"
down_revision: str | None = "20261224120000_head_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
ID = 40
INSTANCE = 5
PROFILE_INDEX = "ix_request_to_profile_status"
PROFILE_KEY = "fk_request_to_profile_agent_profile"


def upgrade() -> None:
    op.create_index(PROFILE_INDEX, "request", ["to_profile", "status"])
    with op.batch_alter_table("agent_profile") as batch:
        batch.add_column(
            sa.Column(
                "public_note_changes",
                sa.String(16),
                server_default="autonomous",
                nullable=False,
            )
        )
    op.create_table(
        "public_note_pending",
        sa.Column("agent_id", sa.String(ID), nullable=False),
        sa.Column("text", sa.String(280), nullable=False),
        sa.Column("request_id", sa.String(ID), nullable=False),
        sa.Column("by_instance", sa.String(INSTANCE), nullable=True),
        sa.Column("by_project", sa.String(ID), nullable=True),
        sa.Column("by_session", sa.String(ID), nullable=True),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agent_profile.id"]),
        sa.ForeignKeyConstraint(["request_id"], ["request.id"]),
        sa.PrimaryKeyConstraint("agent_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )


def downgrade() -> None:
    op.drop_table("public_note_pending")
    with op.batch_alter_table("agent_profile") as batch:
        batch.drop_column("public_note_changes")
    mariadb = op.get_bind().dialect.name in ("mariadb", "mysql")
    if mariadb:
        op.drop_constraint(PROFILE_KEY, "request", type_="foreignkey")
    op.drop_index(PROFILE_INDEX, table_name="request")
    if mariadb:
        op.create_foreign_key(PROFILE_KEY, "request", "agent_profile", ["to_profile"], ["id"])
