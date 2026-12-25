"""An index on the event table for the project overview's merges (docs/api.md §6.11).

The overview reads a project's newest merge items: ticker events about a pull request, newest
first. `(project_id, kind, seq)` finds the ticker events in order but not the merges among them,
so the read walked every newer ticker item of the project. `(project_id, kind, subject_type,
seq, subject_id)` seeks to the pull request items in seq order; a redacted one is left out among
the few rows read. `subject_id` after `seq` serves no seek: it keeps the index wider than
`ix_event_subject`, so SQLite's planner without statistics still reads a card's own events
through that one. No row is rewritten; the index is built over every event row.

Revision ID: 20261210125948_event_merges_inde
Revises: 20261210113135_last_delivered
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261210125948_event_merges_inde"
down_revision: str | None = "20261210113135_last_delivered"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_event_project_kind_subject_seq",
        "event",
        ["project_id", "kind", "subject_type", "seq", "subject_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_event_project_kind_subject_seq", table_name="event")
