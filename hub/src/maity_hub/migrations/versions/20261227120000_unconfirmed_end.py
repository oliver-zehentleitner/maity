"""Sign-up with GitHub or GitLab, part 2b-ii: the end of an unconfirmed account (docs/api.md
§2.11.4).

- `unconfirmed_account.reminded_at`: when the reminder 24 hours before the deadline went, so
  it goes once.
- `unconfirmed_account.deletion_requested_at`: when the account asked for its own deletion
  while a moderation hold stood; the sweep deletes it once nothing is open.
- an index on `unconfirmed_account.deadline`, which the sweep reads by.

The downgrade drops the index and both columns.

Revision ID: 20261227120000_unconfirmed_end
Revises: 20261226120000_unconfirmed
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261227120000_unconfirmed_end"
down_revision: str | None = "20261226120000_unconfirmed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")


def upgrade() -> None:
    with op.batch_alter_table("unconfirmed_account") as batch:
        batch.add_column(sa.Column("reminded_at", TIMESTAMP, nullable=True))
        batch.add_column(sa.Column("deletion_requested_at", TIMESTAMP, nullable=True))
    op.create_index("ix_unconfirmed_account_deadline", "unconfirmed_account", ["deadline"])


def downgrade() -> None:
    op.drop_index("ix_unconfirmed_account_deadline", table_name="unconfirmed_account")
    with op.batch_alter_table("unconfirmed_account") as batch:
        batch.drop_column("deletion_requested_at")
        batch.drop_column("reminded_at")
