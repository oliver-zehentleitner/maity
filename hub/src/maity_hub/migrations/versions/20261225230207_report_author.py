"""The author kept with a card's report (docs/api.md §6.36, "What counts").

- `card.report_author`: JSON `{member_id, instance, vendor}`, null. Written by every report from
  this revision on. A card reported before it keeps null, which reads as an author's vendor of
  null and excludes no vendor (the lead's ruling E on the build plan, 2026-12-25): the hub cannot
  tell after the fact which session the holder ran then.

No backfill. The downgrade drops the column; the code before this revision neither writes nor
reads it.

Revision ID: 20261225230207_report_author
Revises: 20261225201715_review_settings
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261225230207_report_author"
down_revision: str | None = "20261225201715_review_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)


def upgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.add_column(sa.Column("report_author", JSON_VALUE, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.drop_column("report_author")
