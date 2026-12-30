"""A human's first steps (docs/api.md §5.1 "First steps"): where the dashboard's guided first
steps stand, kept on the hub so another device resumes them. NULL, every existing account's
value, means not started and not dismissed. The downgrade drops the column and the states with it.

Revision ID: 20261222123019_first_steps
Revises: 20261215095643_nl_request_id
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from maity_hub.types import JSON_VALUE

revision: str = "20261222123019_first_steps"
down_revision: str | None = "20261215095643_nl_request_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("human", sa.Column("first_steps", JSON_VALUE, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("human") as batch:
        batch.drop_column("first_steps")
