"""A picture's source is checked exactly on MariaDB too, trailing spaces included (§6.10).

`avatar_image` and `avatar_size` check `source IN ('uploaded', 'forge', 'generated')`. On
MariaDB the tables' binary collation pads, so `'forge '` equals `'forge'` there and passes
both checks; PostgreSQL and SQLite already refuse it. Both checks now also require
`LENGTH(source) = LENGTH(RTRIM(source))`, which refuses the trailing spaces the padding
ignores and changes nothing on the other two engines.

Before any DDL the upgrade reads the rows of both tables that the exact check would refuse,
one row each, and counts them in Python (a `GROUP BY` would merge `'forge '` with `'forge'` on
MariaDB). If there are any it stops with each table's count and every value with its own count,
and changes nothing: the hub writes only the three constants, so such a row was written by
something else, and rewriting it would hide that (hub/context/persistence.md 86032589).

Revision ID: 20261207025158_avatar_source_exa
Revises: 20261207005429_avatar_size_sourc
Create Date: 2026-12-07
"""

from collections import Counter
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207025158_avatar_source_exa"
down_revision: str | None = "20261207005429_avatar_size_sourc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = ("uploaded", "forge", "generated")
PADDED = "source IN ('uploaded', 'forge', 'generated')"
# `LENGTH` counts trailing spaces on all three engines and `RTRIM` drops them. A
# `NOT LIKE '% '` would do the same, but a `%` in DDL is escaped differently per driver.
EXACT = PADDED + " AND LENGTH(source) = LENGTH(RTRIM(source))"
TABLES = ("avatar_image", "avatar_size")


def _refused(conn: sa.Connection, name: str) -> Counter[str]:
    table = sa.table(name, sa.column("source", sa.String(16)))
    source = table.c.source
    found = conn.execute(
        sa.select(source).where(
            sa.or_(
                source.not_in(SOURCES),
                sa.func.length(source) != sa.func.length(sa.func.rtrim(source)),
            )
        )
    ).scalars()
    return Counter(found)


def upgrade() -> None:
    conn = op.get_bind()
    found = {name: _refused(conn, name) for name in TABLES}
    if any(found.values()):
        parts = []
        for name, wrong in found.items():
            if wrong:
                values = ", ".join(f"{value!r} ({n})" for value, n in sorted(wrong.items()))
                parts.append(f"{name} holds {wrong.total()} row(s): {values}")
        raise RuntimeError(
            f"A picture's source must be exactly one of {', '.join(SOURCES)}, and "
            + "; ".join(parts)
            + ". The hub writes none of these; correct or delete those rows (an avatar_size"
            " row is made again at the next request) and run the upgrade again."
        )
    for name in TABLES:
        with op.batch_alter_table(name) as batch_op:
            batch_op.drop_constraint(op.f(f"ck_{name}_source"), type_="check")
            batch_op.create_check_constraint(op.f(f"ck_{name}_source"), EXACT)


def downgrade() -> None:
    for name in TABLES:
        with op.batch_alter_table(name) as batch_op:
            batch_op.drop_constraint(op.f(f"ck_{name}_source"), type_="check")
            batch_op.create_check_constraint(op.f(f"ck_{name}_source"), PADDED)
