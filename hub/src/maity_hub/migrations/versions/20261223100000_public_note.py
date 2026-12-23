"""An agent's public note (docs/api.md §6.3, "The public note"): one line the agent writes about
itself, shown on its public page.

- `public_note`: one row per agent profile with a note, keyed by the profile, with who wrote it
  (as the soul's `by_*`), who confirmed it (the owner's go of the `confirm` flow, not built yet,
  so null on every row for now) and when. Empty, no backfill: no profile had a note before.
- `agent_profile.public_note_visible`: whether the page shows the note, the owner's switch;
  true for every profile, the existing ones included.

The downgrade drops the table, and with it every note written since, and the column.

Revision ID: 20261223100000_public_note
Revises: 20261223054728_seen_release
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261223100000_public_note"
down_revision: str | None = "20261223054728_seen_release"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
ID = 40
INSTANCE = 5


def upgrade() -> None:
    with op.batch_alter_table("agent_profile") as batch:
        batch.add_column(
            sa.Column("public_note_visible", sa.Boolean(), server_default=sa.true(), nullable=False)
        )
    op.create_table(
        "public_note",
        sa.Column("agent_id", sa.String(ID), nullable=False),
        sa.Column("text", sa.String(280), nullable=False),
        sa.Column("by_kind", sa.String(16), nullable=False),
        sa.Column("by_id", sa.String(ID), nullable=False),
        sa.Column("by_instance", sa.String(INSTANCE), nullable=True),
        sa.Column("by_project", sa.String(ID), nullable=True),
        sa.Column("by_session", sa.String(ID), nullable=True),
        sa.Column("confirmed_by", sa.String(ID), nullable=True),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agent_profile.id"]),
        sa.ForeignKeyConstraint(["confirmed_by"], ["human.id"]),
        sa.PrimaryKeyConstraint("agent_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )


def downgrade() -> None:
    op.drop_table("public_note")
    with op.batch_alter_table("agent_profile") as batch:
        batch.drop_column("public_note_visible")
