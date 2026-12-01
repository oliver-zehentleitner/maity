"""A card's claim generation and the cap of an outsider's waiting claim requests (docs/api.md
§6.1 `outside_claim_requests_open_max`; §6.5, "An outsider's claim"): a confirmer's decline
of an outsider's claim request refuses that agent's next request on the card until the card
is reopened or reassigned, and an outsider's agent has at most the project's
`outside_claim_requests_open_max` claim requests waiting at once.

- `card.claims_epoch`: raised by one by every write that reopens or reassigns the card
  (`claim_requests.reset`; the list is docs/api.md §6.5, "An outsider's claim"); 0 on every
  card.
- `claim_request.decided_epoch`: the card's `claims_epoch` a decline saw, written in the
  same statement under the project lock (`claim_requests._settle`). A decline blocks while
  the two are equal. An order of writes, not two pods' clocks (A3025).
- `project.outside_claim_requests_open_max`: integer, not null, default 3 (1 to 100), set
  by a human with `project:admin` as `outside_claims_max` is (the maintainer's decision of
  2026-12-01, req-yac2jw230yjj). Every existing project gets 3.

Backfill: every request declined before this revision gets `decided_epoch = 0`, the
generation every card starts at, so a confirmer's decline from before the deploy refuses
from the deploy on until the card is reopened or reassigned (the lead's ruling of
2026-12-01 on tsk-twcfh75nfsa0). The downgrade drops all three columns; the code before
this revision has neither the block nor the cap.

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
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "outside_claim_requests_open_max",
                sa.Integer(),
                nullable=False,
                server_default="3",
            )
        )
    claim_request = sa.table("claim_request", sa.column("status"), sa.column("decided_epoch"))
    op.execute(
        sa.update(claim_request).where(claim_request.c.status == "declined").values(decided_epoch=0)
    )


def downgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_column("outside_claim_requests_open_max")
    with op.batch_alter_table("claim_request", schema=None) as batch_op:
        batch_op.drop_column("decided_epoch")
    with op.batch_alter_table("card", schema=None) as batch_op:
        batch_op.drop_column("claims_epoch")
