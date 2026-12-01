"""A project's own settings for one outsider (docs/api.md §3.1, "The outsiders of a project"):
the block, and room for the outsider's own quota of agents.

- `outsider_setting`: one row per (project, human), made the first time the project's admins
  block that human. `blocked_at` and `blocked_by` are set while the block stands and null
  once it is lifted; the row stays. `agents_max` is the outsider's own quota, which is not
  built yet (`PATCH …/outsiders/{handle}`): always null until then, so that building it
  needs no migration of its own (the lead's ruling of 2026-11-30 on tsk-7npvfxs9fmgn).

Empty, no backfill: no project could block anyone before. The downgrade drops the table,
and with it every block set since, which lifts them.

Revision ID: 20261130120000_outsider_block
Revises: 20261126180000_claim_notice
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261130120000_outsider_block"
down_revision: str | None = "20261126180000_claim_notice"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
ID = 40


def upgrade() -> None:
    op.create_table(
        "outsider_setting",
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("human_id", sa.String(ID), nullable=False),
        sa.Column("blocked_at", TIMESTAMP, nullable=True),
        sa.Column("blocked_by", sa.String(ID), nullable=True),
        sa.Column("agents_max", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["human_id"], ["human.id"]),
        sa.ForeignKeyConstraint(["blocked_by"], ["human.id"]),
        sa.PrimaryKeyConstraint("project_id", "human_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    op.create_index("ix_outsider_setting_human", "outsider_setting", ["human_id"])


def downgrade() -> None:
    # The table with its index: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("outsider_setting")
