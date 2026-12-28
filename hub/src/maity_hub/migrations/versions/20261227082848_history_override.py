"""The override kept with a card's history entry (docs/api.md §6.4 "The override", §6.15).

- `card_history.override`: JSON `{gate, reason, merged_head}`, null. Written on the `status`
  entry of a move to `done` a human with `project:admin` made with `head_override`, past the
  refusal of `policy.head_approvals`; every other entry keeps null. A redaction of the entry
  removes `reason` from it and keeps `gate` and `merged_head`.

No backfill: no move before this revision took an override. The downgrade drops the column,
and with it the overrides recorded since; the code before this revision neither writes nor
reads it.

Revision ID: 20261227082848_history_override
Revises: 20261225120000_forge_credential
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261227082848_history_override"
down_revision: str | None = "20261225120000_forge_credential"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)


def upgrade() -> None:
    with op.batch_alter_table("card_history", schema=None) as batch_op:
        batch_op.add_column(sa.Column("override", JSON_VALUE, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("card_history", schema=None) as batch_op:
        batch_op.drop_column("override")
