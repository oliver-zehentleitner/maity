"""`policy.head_approvals` (docs/api.md §6.1; §2.3, "Approved head"): how many approvals make
a head of a card an approved head.

- `project.head_approvals`: integer, not null, default 0. `0` is off and is what every
  existing project gets, so nothing changes for a project until a human with `project:admin`
  sets the field (the maintainer's decision of 2026-12-22: the rule is opt-in).

No backfill beyond the column's default. The downgrade drops the column; the code before
this revision has neither the field nor the read that answers by it.

Revision ID: 20261224120000_head_approvals
Revises: 20261223100000_public_note
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261224120000_head_approvals"
down_revision: str | None = "20261223100000_public_note"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("head_approvals", sa.Integer(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_column("head_approvals")
