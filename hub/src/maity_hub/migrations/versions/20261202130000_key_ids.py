"""Which instance key a keyed row is under (`maity-hub rekey`, hub/context/secrets.md).

A recovery code's hash and a known source's fingerprint are HMACs under the instance key,
and neither input is stored, so a rotation cannot recompute them, nor tell from the value
which key made it. Each new row now names its key:

- `recovery_code.key_id`, `known_source.key_id`: `secretbox.key_id` of the key, 12 hex
  characters, public; nullable.

No backfill: a row older than this revision keeps None, which stands for the key in force
when it was written. `rekey` counts the recovery codes on a key other than the new one and
deletes such fingerprints. The downgrade drops both columns; the code before this revision
reads neither.

Revision ID: 20261202130000_key_ids
Revises: 20261201120000_claims_epoch
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261202130000_key_ids"
down_revision: str | None = "20261201120000_claims_epoch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("recovery_code", schema=None) as batch_op:
        batch_op.add_column(sa.Column("key_id", sa.String(length=12), nullable=True))
    with op.batch_alter_table("known_source", schema=None) as batch_op:
        batch_op.add_column(sa.Column("key_id", sa.String(length=12), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("known_source", schema=None) as batch_op:
        batch_op.drop_column("key_id")
    with op.batch_alter_table("recovery_code", schema=None) as batch_op:
        batch_op.drop_column("key_id")
