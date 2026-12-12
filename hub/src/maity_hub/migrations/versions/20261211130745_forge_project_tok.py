"""A GitLab project's access token (docs/api.md §17.4.1).

- `forge_project_token`: one row per project whose namespace owner gave the hub a GitLab
  project access token (`PUT …/forge/token`). The token sealed with `MAITY_SECRET_KEY`
  (AES-256-GCM, `maity_hub.secretbox`), the repository URL it was checked for, who set it and
  when, a random `generation` every save writes anew (a later check's answer lands only on the
  token it asked about), and what GitLab said of it at the last check: its expiry date, its
  scopes and the result. `set_by` is indexed for the account deletion, which removes the
  tokens a deleted account set.

Empty, no backfill: no project could store a GitLab token before. The downgrade drops the
table, and with it every token set since: those projects read as having none.

Revision ID: 20261211130745_forge_project_tok
Revises: 20261210125948_event_merges_inde
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision: str = "20261211130745_forge_project_tok"
down_revision: str | None = "20261210125948_event_merges_inde"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)
ID = 40


def upgrade() -> None:
    op.create_table(
        "forge_project_token",
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("token_sealed", sa.LargeBinary(), nullable=False),
        sa.Column("set_by", sa.String(ID), nullable=False),
        sa.Column("set_at", TIMESTAMP, nullable=False),
        sa.Column("generation", sa.String(32), nullable=False),
        sa.Column("checked_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", sa.Date(), nullable=True),
        sa.Column("scopes", JSON_VALUE, nullable=False),
        sa.Column("last_result", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["set_by"], ["human.id"]),
        sa.PrimaryKeyConstraint("project_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    op.create_index("ix_forge_project_token_set_by", "forge_project_token", ["set_by"])


def downgrade() -> None:
    # The table with its index: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("forge_project_token")
