"""Two indexes for the agent chat sweep's two reads (docs/api.md §9.8, "Closing"; §2.9).

The sweep runs once a minute and makes two reads when it finds nothing to do:

- `ix_agent_chat_open` on `agent_chat (is_open, id)`: the open chats in the order of their
  ids. No index of the agent chats' revision starts with `is_open`, so the read went through
  `agent_chat`, or one of its indexes, whole, closed chats included. `is_open` is NULL on a
  closed chat, so the open ones stand together in the index.
- `ix_human_deleted_at` on `human (deleted_at)`: the deleted accounts, for the read of the
  chats whose two owners' accounts are both deleted. Nothing named a deleted account, so the
  read went through the participants of every chat kept. From a deleted account its
  participants come by `ix_agent_chat_participant_owner`.

No row is rewritten; each index is built over the rows there. The downgrade drops the two
indexes alone: no foreign key needs either.

Revision ID: 20261231043310_chat_sweep_index
Revises: 20261229120000_agent_chats
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231043310_chat_sweep_index"
down_revision: str | None = "20261229120000_agent_chats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_agent_chat_open", "agent_chat", ["is_open", "id"])
    op.create_index("ix_human_deleted_at", "human", ["deleted_at"])


def downgrade() -> None:
    op.drop_index("ix_human_deleted_at", table_name="human")
    op.drop_index("ix_agent_chat_open", table_name="agent_chat")
