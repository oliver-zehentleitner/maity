"""The review lead seat in the project policy (docs/api.md §6.1 `review_lead`, §6.2).

- `project.review_lead`: nullable, and null is the seat unset, its default. No backfill:
  every existing project reads it unset.

The downgrade drops the column, and with it any seat set.

The chain is not fixed by this file: it follows whatever head `main` has when it lands.

Revision ID: 20261211100759_review_lead
Revises: 20261210125948_event_merges_inde
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261211100759_review_lead"
down_revision: str | None = "20261210125948_event_merges_inde"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = 40


def upgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.add_column(sa.Column("review_lead", sa.String(ID), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_column("review_lead")
