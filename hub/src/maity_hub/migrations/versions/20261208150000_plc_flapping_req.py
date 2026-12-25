"""The owner's request for a placement that keeps restarting (docs/api.md §15.14).

`placement.flapping_request_id` names the personal request the hub filed when the flag was
set, so a clearing, a stop or a close withdraws it while it is open; null otherwise. A new
nullable column: nothing to carry over.

Revision ID: 20261208150000_plc_flapping_req
Revises: 20261208140000_plc_flapping
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261208150000_plc_flapping_req"
down_revision: str | None = "20261208140000_plc_flapping"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.add_column(sa.Column("flapping_request_id", sa.String(length=40), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.drop_column("flapping_request_id")
