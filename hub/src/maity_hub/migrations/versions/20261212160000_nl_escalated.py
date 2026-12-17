"""`agent_session_project.not_listening_escalated_at` (docs/api.md §5.3, §8.2; tsk-e10jxtfgyrp2).

A not-listening episode's start wakes nobody now; when the same episode is still open 30
minutes after the agent stopped listening, the hub writes `member_not_listening_escalated`,
which wakes the member the agent reports to. The column is when it did, on the episode's row
beside `not_listening_since`, so the minute worker writes it once per episode across passes,
restarts and replicas; the end of the episode clears it with the other episode columns.

Existing rows get nothing: null. An episode open at the deploy has woken its boss at its start
already (the rule before), and it is escalated once more when it reaches 30 minutes. Adding a
nullable column without a default rewrites nothing; the downgrade drops it, and the episode
then has no mark, which the code before this revision never reads.

The chain is not fixed by this file: it follows whatever head `main` has when it lands.

Revision ID: 20261212160000_nl_escalated
Revises: 20261212105343_oauth_sign_in
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261212160000_nl_escalated"
down_revision: str | None = "20261212105343_oauth_sign_in"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")


def upgrade() -> None:
    op.add_column(
        "agent_session_project",
        sa.Column("not_listening_escalated_at", TIMESTAMP, nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("agent_session_project", schema=None) as batch_op:
        batch_op.drop_column("not_listening_escalated_at")
