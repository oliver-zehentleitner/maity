"""An unsandboxed episode of a placement (docs/api.md §15.7, §18.1).

- `placement.unsandboxed_since`: when the placement started running without a sandbox the
  runner confirmed; null while it runs with one, or before it ran. Kept across generations,
  so a restart still without the sandbox tells the owner nothing new.
- `placement.unsandboxed_request_id`: the personal request the hub filed to the profile's
  owner for the episode, withdrawn when the episode ends; null otherwise.

New nullable columns, no backfill: a placement that runs without its sandbox at the upgrade
opens its episode at its next `running` report, so its owner is told once more then, as the
per-generation rule before this revision would have done at its next restart. The downgrade
drops both; the code before this revision reads neither.

Revision ID: 20261225203000_plc_unsandboxed
Revises: 20261223120000_note_confirm
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from maity_hub.types import UtcDateTime

revision: str = "20261225203000_plc_unsandboxed"
down_revision: str | None = "20261223120000_note_confirm"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.add_column(sa.Column("unsandboxed_since", UtcDateTime(), nullable=True))
        batch_op.add_column(
            sa.Column("unsandboxed_request_id", sa.String(length=40), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.drop_column("unsandboxed_request_id")
        batch_op.drop_column("unsandboxed_since")
