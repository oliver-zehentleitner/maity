"""The agent calendar, C3a (docs/api.md §21.1, §21.2): role duties, untaken occurrences,
and multi-target escalations.

- `duty.owner_role`: names a built-in or project role for `role:<role>` duties, with
  `owner_member_id` null; indexed by `ix_duty_project_role`.
- `duty_occurrence.holder_member_id`: nullable, because a role duty's occurrence opens
  untaken (`holder: null`) until a member of the role takes it.
- `duty_occurrence.escalated_targets` and `request_ids`: JSON lists of reached member ids
  and filed inbox requests, because an untaken role duty can escalate to several bosses or
  several project owners.

Empty, no backfill: no role duty existed before. Downgrade removes any role duties and
untaken occurrences, then restores the C1 columns.

Revision ID: 20261231003000_calendar_c3_roles
Revises: 20261230120000_invitation_once
Create Date: 2026-12-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261231003000_calendar_c3_roles"
down_revision: str | None = "20261230120000_invitation_once"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)


def upgrade() -> None:
    with op.batch_alter_table("duty", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_role", sa.String(24), nullable=True))
    op.create_index("ix_duty_project_role", "duty", ["project_id", "owner_role", "enabled"])
    with op.batch_alter_table("duty_occurrence", schema=None) as batch_op:
        batch_op.alter_column("holder_member_id", existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(sa.Column("escalated_targets", JSON_VALUE, nullable=True))
        batch_op.add_column(sa.Column("request_ids", JSON_VALUE, nullable=True))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM duty_occurrence WHERE holder_member_id IS NULL"))
    op.execute(sa.text("DELETE FROM duty WHERE owner_role IS NOT NULL"))
    with op.batch_alter_table("duty_occurrence", schema=None) as batch_op:
        batch_op.drop_column("request_ids")
        batch_op.drop_column("escalated_targets")
        batch_op.alter_column("holder_member_id", existing_type=sa.Integer(), nullable=False)
    op.drop_index("ix_duty_project_role", table_name="duty")
    with op.batch_alter_table("duty", schema=None) as batch_op:
        batch_op.drop_column("owner_role")
