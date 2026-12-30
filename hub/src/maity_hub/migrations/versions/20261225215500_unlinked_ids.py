"""Sign-in identity unlinked ids (docs/api.md §2.11.5): idempotent unlink of a caller's own id.

- `sign_in_identity_unlinked`: the id of an identity a human has already unlinked, with their
  `human_id` and `unlinked_at`, so a repeated `DELETE /me/identities/{id}` of the caller's own
  unlinked id answers 204 while an unknown or another account's id answers `not_found`. Deleted
  with the account.

Empty, no backfill: no identity was unlinked before linking and unlinking landed. The downgrade
drops the table.

Revision ID: 20261225215500_unlinked_ids
Revises: 20261227120000_unconfirmed_end
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261225215500_unlinked_ids"
down_revision: str | None = "20261227120000_unconfirmed_end"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = 40
# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")


def upgrade() -> None:
    op.create_table(
        "sign_in_identity_unlinked",
        sa.Column("id", sa.String(ID), nullable=False),
        sa.Column("human_id", sa.String(ID), nullable=False),
        sa.Column("unlinked_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["human_id"], ["human.id"]),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    op.create_index("ix_sign_in_identity_unlinked_human", "sign_in_identity_unlinked", ["human_id"])


def downgrade() -> None:
    # The table with its index: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("sign_in_identity_unlinked")
