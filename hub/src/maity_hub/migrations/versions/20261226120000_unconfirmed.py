"""Sign-up with GitHub or GitLab, part 2b-i: unconfirmed accounts, and the accounts made in the
hour (docs/api.md §2.11.3, §2.11.4).

- `unconfirmed_account`: one row per account made under `open` through a sign-in provider,
  until its address is confirmed: the provider, the unconfirmed address (null once another
  account claimed it, `address_taken`), the deadline 7 days after the account was made, and the
  open confirmation (a link's nonce, a code's HMAC-SHA256 under the mail signing key, their
  expiry, the wrong codes).
- `account_made`: one row per account a registration made, with only the time: the hourly
  budget `max_new_accounts_per_hour` counts accounts made, not accounts that still exist.

The rows of the last two hours are filled from `human.registered_at`, so the budget counts the
accounts made just before the upgrade too. The downgrade drops both tables; an unconfirmed
account then reads as an account without an address.

Revision ID: 20261226120000_unconfirmed
Revises: 20261225120000_oauth_signup
Create Date: 2026-12-26
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261226120000_unconfirmed"
down_revision: str | None = "20261225120000_oauth_signup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
BIG_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
HEX_SHA256 = 64
TABLE: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
}


def upgrade() -> None:
    op.create_table(
        "unconfirmed_account",
        sa.Column("human_id", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(16), nullable=True),
        sa.Column("address", sa.String(254), nullable=True),
        sa.Column("address_normalized", sa.String(254), nullable=True),
        sa.Column("address_taken", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.Column("deadline", TIMESTAMP, nullable=False),
        sa.Column("link_nonce", sa.String(32), nullable=True),
        sa.Column("code_hash", sa.String(HEX_SHA256), nullable=True),
        sa.Column("link_expires_at", TIMESTAMP, nullable=True),
        sa.Column("wrong_codes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["human_id"], ["human.id"], name=op.f("fk_unconfirmed_account_human_id_human")
        ),
        sa.PrimaryKeyConstraint("human_id"),
        **TABLE,
    )
    op.create_index("ix_unconfirmed_account_address", "unconfirmed_account", ["address_normalized"])
    made = op.create_table(
        "account_made",
        sa.Column("id", BIG_ID, autoincrement=True, nullable=False),
        sa.Column("made_at", TIMESTAMP, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
        **TABLE,
    )
    op.create_index("ix_account_made_made_at", "account_made", ["made_at"])
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
    human = sa.table("human", sa.column("registered_at", TIMESTAMP))
    recent = op.get_bind().execute(
        sa.select(human.c.registered_at).where(human.c.registered_at > since)
    )
    rows = [{"made_at": row.registered_at} for row in recent]
    if rows:
        op.bulk_insert(made, rows)


def downgrade() -> None:
    op.drop_table("account_made")
    op.drop_table("unconfirmed_account")
