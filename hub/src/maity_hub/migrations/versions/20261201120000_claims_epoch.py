"""A card's claim generation (docs/api.md §6.5, "An outsider's claim"): a confirmer's
decline of an outsider's claim request refuses that agent's next request on the card until
the card is reopened or reassigned.

- `card.claims_epoch`: raised by one by a claim that takes the card, a confirmation, a
  `PATCH` of `status` or `assigned_to` and an `assign` to another member
  (`claim_requests.reset`); 0 on every card.
- `claim_request.decided_epoch`: the card's `claims_epoch` a decline saw, written in the
  same statement under the project lock (`claim_requests._settle`). A decline blocks while
  the two are equal. An order of writes, not two pods' clocks (A3025).

Backfill: every request declined before this revision gets `decided_epoch = 0`, the
generation every card starts at, so a confirmer's decline from before the deploy refuses
from the deploy on until the card is reopened or reassigned (the lead's ruling of
2026-12-01 on tsk-twcfh75nfsa0). The downgrade drops both columns; the code before this
revision has no such block.

Revision ID: 20261201120000_claims_epoch
Revises: 20261130120000_outsider_block
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261201120000_claims_epoch"
down_revision: str | None = "20261130120000_outsider_block"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("claims_epoch", sa.Integer(), nullable=False, server_default="0")
        )
    with op.batch_alter_table("claim_request", schema=None) as batch_op:
        batch_op.add_column(sa.Column("decided_epoch", sa.Integer(), nullable=True))
    claim_request = sa.table("claim_request", sa.column("status"), sa.column("decided_epoch"))
    op.execute(
        sa.update(claim_request)
        .where(claim_request.c.status == "declined")
        .values(decided_epoch=0)
    )


def downgrade() -> None:
    with op.batch_alter_table("claim_request", schema=None) as batch_op:
        batch_op.drop_column("decided_epoch")
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.drop_column("claims_epoch")
