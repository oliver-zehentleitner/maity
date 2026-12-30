"""The newest release a human has seen in the dashboard's "What's new" (docs/api.md §5.1
"Seen release"), kept on the hub as the first steps are. NULL, every existing account's value,
means nothing marked seen yet. The downgrade drops the column and the marks with it.

Revision ID: 20261223054728_seen_release
Revises: 20261222123019_first_steps
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261223054728_seen_release"
down_revision: str | None = "20261222123019_first_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("human", sa.Column("seen_release", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("human") as batch:
        batch.drop_column("seen_release")
