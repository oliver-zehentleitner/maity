"""`avatar_size.source` takes only the sources of `avatar_image` (docs/api.md §6.10).

A size is scaled from a stored picture and kept by `avatars.keep_size` only while that
picture is the stored one, under the picture's own source, so a kept size can only hold
`uploaded`, `forge` or `generated`; the database now says so too, as it does for
`avatar_image` (`ck_avatar_image_source`).

Before adding the check the upgrade counts the rows outside that set. If any exist it stops
with their number and distinct values, and changes nothing: such a row was not written by the
hub, and rewriting or dropping it would hide that. A size is a cache (it is made again at the
next request), so an operator who finds one can delete those rows and run the upgrade again.

Revision ID: 20261207005429_avatar_size_sourc
Revises: 20261206150000_soul_writes
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207005429_avatar_size_sourc"
down_revision: str | None = "20261206150000_soul_writes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = ("uploaded", "forge", "generated")
avatar_size = sa.table("avatar_size", sa.column("source", sa.String(16)))


def upgrade() -> None:
    conn = op.get_bind()
    wrong = conn.execute(
        sa.select(avatar_size.c.source, sa.func.count())
        .where(avatar_size.c.source.not_in(SOURCES))
        .group_by(avatar_size.c.source)
        .order_by(avatar_size.c.source)
    ).all()
    if wrong:
        count = sum(int(row[1]) for row in wrong)
        values = ", ".join(repr(row[0]) for row in wrong)
        raise RuntimeError(
            f"avatar_size holds {count} row(s) whose source is not one of {', '.join(SOURCES)}:"
            f" {values}. The hub writes none of these; delete those rows (a size is made again"
            " at the next request) and run the upgrade again."
        )
    with op.batch_alter_table("avatar_size") as batch_op:
        batch_op.create_check_constraint(
            op.f("ck_avatar_size_source"), "source IN ('uploaded', 'forge', 'generated')"
        )


def downgrade() -> None:
    with op.batch_alter_table("avatar_size") as batch_op:
        batch_op.drop_constraint(op.f("ck_avatar_size_source"), type_="check")
