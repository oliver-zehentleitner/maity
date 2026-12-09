"""The agent writes its own soul, and the owner rolls it back (docs/api.md §19.1).

`soul` and `soul_version` gain four nullable columns: `by_instance`, `by_project` and
`by_session`, the instance, project and session an agent wrote a version from (`by` of
§19.1), and `rollback_of`, the version a rollback restored. Rows written before this
revision keep null in all four: nobody recorded the instance, and none was a rollback.
Additive only; the downgrade drops the columns again.

Revision ID: 20261206150000_soul_writes
Revises: 20261206104504_briefing_texts
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261206150000_soul_writes"
down_revision: str | None = "20261206104504_briefing_texts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("soul", "soul_version")


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("by_instance", sa.String(5), nullable=True))
            batch_op.add_column(sa.Column("by_project", sa.String(40), nullable=True))
            batch_op.add_column(sa.Column("by_session", sa.String(40), nullable=True))
            batch_op.add_column(sa.Column("rollback_of", sa.Integer(), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column("rollback_of")
            batch_op.drop_column("by_session")
            batch_op.drop_column("by_project")
            batch_op.drop_column("by_instance")
