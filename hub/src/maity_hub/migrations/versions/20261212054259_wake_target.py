"""`event.wake_target` (docs/api.md §8.2, §6.6; tsk-640bgvqgd5qy).

On a `task_reported` and a `task_merged` the hub records, when it writes the event, the agent
it wakes in place of the reviewing role: the card's reviewer or the review lead, or null when
there is none it can rely on, and the event wakes by the existing rules. It is internal: no view
of an event serves it.

Existing events get nothing: null, so they wake as they always did. Adding a nullable column
without a default rewrites nothing.

The chain is not fixed by this file: it follows whatever head `main` has when it lands.

Revision ID: 20261212054259_wake_target
Revises: 20261211130745_forge_project_tok
Create Date: 2026-12-12
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "20261212054259_wake_target"
down_revision: str | None = "20261211130745_forge_project_tok"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = 40
# SQLite rebuilds `event` for the drop from what it reflects, which has no AUTOINCREMENT:
# kept, or a deleted event's seq could be handed out again (0002, as in 0021).
EVENT_TABLE: dict[str, Any] = {"sqlite_autoincrement": True}


def upgrade() -> None:
    # A nullable column without a default: no backend copies the table for it (SQLite's
    # ADD COLUMN included), as for `review_signer` before.
    op.add_column("event", sa.Column("wake_target", sa.String(ID), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("event", table_kwargs=EVENT_TABLE) as batch:
        batch.drop_column("wake_target")
