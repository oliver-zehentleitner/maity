"""The review requirement's seven policy fields (docs/api.md §6.1, §6.35).

- `project.review_approvals`, `project.review_distinct_vendors`, `project.review_own_min`:
  integers, not null, default 0. `review_approvals: 0` is no requirement, and it is what every
  existing project gets, so nothing changes for a project until a human sets the fields.
- `project.review_outside_max`: integer, null for no cap.
- `project.review_outside_allow`: JSON `[{id, owner}]`, the id an entry resolved to and, for
  an agent profile's entry, the profile's owner when the entry was added; null reads `[]`.
- `project.review_outside_deny`: JSON list of ids, no owner; null reads `[]`.
- `project.review_merge_role`: a role name, null for none.

No backfill beyond the columns' defaults. The downgrade drops the columns; the code before
this revision has neither the fields nor anything that reads them.

Revision ID: 20261225201715_review_settings
Revises: 20261223120000_note_confirm
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261225201715_review_settings"
down_revision: str | None = "20261223120000_note_confirm"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)

COUNTS = ("review_approvals", "review_distinct_vendors", "review_own_min")


def upgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        for name in COUNTS:
            batch_op.add_column(sa.Column(name, sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("review_outside_max", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("review_outside_allow", JSON_VALUE, nullable=True))
        batch_op.add_column(sa.Column("review_outside_deny", JSON_VALUE, nullable=True))
        batch_op.add_column(sa.Column("review_merge_role", sa.String(32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_column("review_merge_role")
        batch_op.drop_column("review_outside_deny")
        batch_op.drop_column("review_outside_allow")
        batch_op.drop_column("review_outside_max")
        for name in reversed(COUNTS):
            batch_op.drop_column(name)
