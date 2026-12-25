"""A human's forge write credentials (docs/api.md §11.8).

- `forge_credential`: one row per write credential a human keeps (`POST /me/forge/credentials`),
  their own and of no project. The token sealed with `MAITY_SECRET_KEY` (AES-256-GCM,
  `maity_hub.secretbox`), a random `generation` every stored token writes anew, the owner's name
  and memo for it, its forge and host, the repositories it is limited to (null for every one),
  and what the forge said of it at the last check: the token's type, login, scopes, expiry and
  the status. Indexed by its human and creation time, the order the owner's list reads.

Empty, no backfill: no credential could be stored before. The downgrade drops the table, and
with it every credential stored since.

Revision ID: 20261225120000_forge_credential
Revises: 20261225203000_plc_unsandboxed
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision: str = "20261225120000_forge_credential"
down_revision: str | None = "20261225203000_plc_unsandboxed"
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
        "forge_credential",
        sa.Column("id", sa.String(ID), nullable=False),
        sa.Column("human_id", sa.String(ID), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("forge", sa.String(16), nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("token_type", sa.String(32), nullable=False),
        sa.Column("login", sa.String(255), nullable=False),
        sa.Column("scopes", JSON_VALUE, nullable=True),
        sa.Column("expires_at", TIMESTAMP, nullable=True),
        sa.Column("repositories", JSON_VALUE, nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("token_sealed", sa.LargeBinary(), nullable=False),
        sa.Column("generation", sa.String(32), nullable=False),
        sa.Column("checked_at", TIMESTAMP, nullable=False),
        sa.Column("set_at", TIMESTAMP, nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["human_id"], ["human.id"]),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    op.create_index("ix_forge_credential_human_id", "forge_credential", ["human_id", "created_at"])


def downgrade() -> None:
    # The table with its index: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("forge_credential")
