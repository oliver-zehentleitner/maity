"""Sign-up with GitHub or GitLab, part 2a: the sign-up draft, and the identity a pending
registration carries (docs/api.md §2.11.3).

- `oauth_signup`: one row per browser whose provider callback found an identity no account has
  (§2.11.3, step 4), keyed by the `sha256` of its cookie `maity_signup`: the provider, the
  provider's user id, the login name, the address the provider reported, the flow's checked
  `next`, and an expiry 10 minutes away; `used_at` is set once, by the `POST` that uses it.
- `pending_registration.provider`, `.provider_user_id`, `.provider_login`: the identity a
  registration made through `POST /auth/oauth/signup` links at completion; `.handle` and
  `.display_name`: what the sign-up page asked for. All null on a registration of §2.7.1 and on
  every row that exists now.

Empty, no backfill: no draft and no provider registration existed before. The downgrade drops
the table and the columns; a pending provider registration then completes as one of §2.7.1,
whose page asks for the handle and the display name again.

Revision ID: 20261225120000_oauth_signup
Revises: 20261225120000_forge_credential
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261225120000_oauth_signup"
down_revision: str | None = "20261225120000_forge_credential"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
HEX_SHA256 = 64
HANDLE = 64
TITLE = 200


def upgrade() -> None:
    op.create_table(
        "oauth_signup",
        sa.Column("cookie_hash", sa.String(HEX_SHA256), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_user_id", sa.String(255), nullable=False),
        sa.Column("login", sa.String(255), nullable=False),
        sa.Column("address", sa.String(254), nullable=False),
        sa.Column("next_path", sa.String(512), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.Column("expires_at", TIMESTAMP, nullable=False),
        sa.Column("used_at", TIMESTAMP, nullable=True),
        sa.PrimaryKeyConstraint("cookie_hash"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    op.create_index("ix_oauth_signup_expires_at", "oauth_signup", ["expires_at"])
    with op.batch_alter_table("pending_registration", schema=None) as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(16), nullable=True))
        batch_op.add_column(sa.Column("provider_user_id", sa.String(255), nullable=True))
        batch_op.add_column(sa.Column("provider_login", sa.String(255), nullable=True))
        batch_op.add_column(sa.Column("handle", sa.String(HANDLE), nullable=True))
        batch_op.add_column(sa.Column("display_name", sa.String(TITLE), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pending_registration", schema=None) as batch_op:
        batch_op.drop_column("display_name")
        batch_op.drop_column("handle")
        batch_op.drop_column("provider_login")
        batch_op.drop_column("provider_user_id")
        batch_op.drop_column("provider")
    op.drop_table("oauth_signup")
