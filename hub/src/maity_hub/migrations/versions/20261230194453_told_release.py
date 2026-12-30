"""The release an agent instance was last told of in the resume packet's `whats_new`
(docs/api.md §5.2): `credential.told_release`, a version of the hub's release list, NULL.

NULL, every existing instance's value, means told of nothing yet: such an instance starts at
the newest mark of its agent profile's instances, and while none has one, at the hub's newest
release, told nothing. So on the upgrade every agent is told nothing at its first resume, as
the owner decided (O2 of the contract). The downgrade drops the column and the marks with it;
after an upgrade again every agent starts over the same way.

Revision ID: 20261230194453_told_release
Revises: 20261228120000_agent_duties
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261230194453_told_release"
down_revision: str | None = "20261228120000_agent_duties"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("credential", sa.Column("told_release", sa.String(64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("credential") as batch:
        batch.drop_column("told_release")
