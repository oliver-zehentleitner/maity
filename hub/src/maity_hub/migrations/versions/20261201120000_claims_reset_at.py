"""When a card was last reopened or reassigned (docs/api.md §6.5, "An outsider's claim"):
a confirmer's decline of an outsider's claim request refuses that agent's next request on
the card until then.

- `card.claims_reset_at`: stamped by a claim that takes the card, a confirmation, a `PATCH`
  of `status` or `assigned_to` and an `assign` to another member (`claim_requests.reset`).

Nullable, no backfill (the lead's ruling of 2026-12-01 on tsk-twcfh75nfsa0): a card nobody
reopened since reads null, so a decline from before the deploy refuses from the deploy on.
The downgrade drops the column; the code before this revision has no such block.

Revision ID: 20261201120000_claims_reset_at
Revises: 20261130120000_outsider_block
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261201120000_claims_reset_at"
down_revision: str | None = "20261130120000_outsider_block"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")


def upgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.add_column(sa.Column("claims_reset_at", TIMESTAMP, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.drop_column("claims_reset_at")
