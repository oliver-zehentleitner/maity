"""Sign-in with GitHub or GitLab: flows, linked identities, a session's provider (docs/api.md
§2.11).

- `oauth_flow`: one row per browser that started a provider sign-in (`POST
  /auth/oauth/{provider}/start`), keyed by the `sha256` of its flow cookie, with the `sha256` of
  its `state`, the PKCE verifier, GitLab's `nonce`, the provider, the purpose, the checked `next`
  and an expiry 10 minutes away; `used_at` is set once, when a callback consumes it.
- `sign_in_identity`: a provider identity linked to an account, the provider's user id and the
  login name only. `(provider, provider_user_id)` is unique (one identity, one account), and so
  is `(human_id, provider)` (at most one identity per provider and account).
- `human_session.provider`: which provider a session of `method: provider` came from, null on
  every other session and on every session that exists now.

Empty, no backfill: no flow, identity or provider session existed before. The downgrade drops
both tables and the column; a provider session then reads as one of no provider.

Revision ID: 20261212105343_oauth_sign_in
Revises: 20261211130745_forge_project_tok
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261212105343_oauth_sign_in"
down_revision: str | None = "20261211130745_forge_project_tok"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
ID = 40
HEX_SHA256 = 64


def upgrade() -> None:
    op.create_table(
        "oauth_flow",
        sa.Column("cookie_hash", sa.String(HEX_SHA256), nullable=False),
        sa.Column("state_hash", sa.String(HEX_SHA256), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("verifier", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(64), nullable=True),
        sa.Column("session_hash", sa.String(HEX_SHA256), nullable=True),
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
    op.create_index("ix_oauth_flow_expires_at", "oauth_flow", ["expires_at"])
    op.create_table(
        "sign_in_identity",
        sa.Column("id", sa.String(ID), nullable=False),
        sa.Column("human_id", sa.String(ID), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_user_id", sa.String(255), nullable=False),
        sa.Column("login", sa.String(255), nullable=False),
        sa.Column("linked_at", TIMESTAMP, nullable=False),
        sa.Column("last_used_at", TIMESTAMP, nullable=True),
        sa.ForeignKeyConstraint(["human_id"], ["human.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "provider_user_id", name="uq_sign_in_identity_user"),
        sa.UniqueConstraint("human_id", "provider", name="uq_sign_in_identity_human_provider"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
        mariadb_charset="utf8mb4",
        mariadb_collate="utf8mb4_bin",
    )
    with op.batch_alter_table("human_session", schema=None) as batch_op:
        batch_op.add_column(sa.Column("provider", sa.String(16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("human_session", schema=None) as batch_op:
        batch_op.drop_column("provider")
    # Each table with its indexes: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("sign_in_identity")
    op.drop_table("oauth_flow")
