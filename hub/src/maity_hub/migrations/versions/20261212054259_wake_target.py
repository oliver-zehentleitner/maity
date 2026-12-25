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
    bind = op.get_bind()
    # SQLite's rebuild starts the new table's sequence from the rows it copies: a deleted highest
    # event's seq would be handed out again, and a reader that read it would skip the next one
    # (§8.1). Its high-water mark is read before and restored after. No other engine rebuilds.
    high = _sequence(bind) if bind.dialect.name == "sqlite" else None
    with op.batch_alter_table("event", table_kwargs=EVENT_TABLE) as batch:
        batch.drop_column("wake_target")
    if high is not None:
        _restore_sequence(bind, high)


def _sequence(bind: Any) -> int | None:
    """The `event` row of SQLite's `sqlite_sequence`: the highest seq ever handed out."""
    found = bind.exec_driver_sql("SELECT seq FROM sqlite_sequence WHERE name = 'event'").scalar()
    return None if found is None else int(found)


def _restore_sequence(bind: Any, high: int) -> None:
    """Never lower than before the rebuild; the row is made when the rebuild left none."""
    if bind.exec_driver_sql("SELECT 1 FROM sqlite_sequence WHERE name = 'event'").first():
        bind.exec_driver_sql(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'event'", (high,)
        )
    else:
        bind.exec_driver_sql("INSERT INTO sqlite_sequence (name, seq) VALUES ('event', ?)", (high,))
