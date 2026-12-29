"""The mode of an allow entry (docs/api.md §9.6, "Modes of an allow").

- `chat_access.incoming`: `direct`, `screened` or `manual`, not null, default `direct`. How a
  message of an agent chat from the other side reaches the agents an allow entry covers.
  `direct` is what every entry stored before this revision gets and reads as, so each admits
  in a project exactly as it did. A deny entry carries the default and nothing reads it there.
- `ck_chat_access_incoming`: only those three values are stored.

No backfill beyond the column's default. An insert that names no `incoming` (the code before
this revision, a hub of the older version beside a new one) stores `direct`. The downgrade
drops the check and the column, and with them every `manual` set since: the code before this
revision reads no mode, so such an entry admits in a project again as an entry without one.

Revision ID: 20261229050000_allow_incoming
Revises: 20261225215500_unlinked_ids
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261229050000_allow_incoming"
down_revision: str | None = "20261225215500_unlinked_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALUES = "incoming IN ('direct', 'screened', 'manual')"


def upgrade() -> None:
    with op.batch_alter_table("chat_access", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("incoming", sa.String(length=8), nullable=False, server_default="direct")
        )
        batch_op.create_check_constraint(op.f("ck_chat_access_incoming"), VALUES)


def downgrade() -> None:
    with op.batch_alter_table("chat_access", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_chat_access_incoming"), type_="check")
        batch_op.drop_column("incoming")
