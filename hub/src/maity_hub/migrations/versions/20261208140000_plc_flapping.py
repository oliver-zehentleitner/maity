"""A placement that keeps restarting (docs/api.md §15.14, "Flapping").

`placement_restart` holds one row per restart of a placement that may count toward flapping:
a start the runner reported after an exit, a restart (§15.6), later a nudge that resumed. Its
`reason` is the exit the start followed, as far as the hub saw it; a start after `network`
is kept and not counted. Rows older than an hour are deleted when the next one is written,
and a clearing drops them all. `placement.flapping_since` is null while the placement is not
flapping. A new table and a new nullable column: nothing to carry over.

Revision ID: 20261208140000_plc_flapping
Revises: 20261207025158_avatar_source_exa
Create Date: 2026-12-08
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

from maity_hub.types import UtcDateTime

revision: str = "20261208140000_plc_flapping"
down_revision: str | None = "20261207025158_avatar_source_exa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BIG_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
MYSQL: dict[str, Any] = {
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
}


def upgrade() -> None:
    op.create_table(
        "placement_restart",
        sa.Column("n", BIG_ID, autoincrement=True, nullable=False),
        sa.Column("placement_id", sa.String(length=40), nullable=False),
        sa.Column("at", UtcDateTime(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(
            ["placement_id"],
            ["placement.id"],
            name=op.f("fk_placement_restart_placement_id_placement"),
        ),
        sa.PrimaryKeyConstraint("n", name=op.f("pk_placement_restart")),
        sqlite_autoincrement=True,
        **MYSQL,
    )
    op.create_index(
        "ix_placement_restart_placement", "placement_restart", ["placement_id", "at"], unique=False
    )
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.add_column(sa.Column("flapping_since", UtcDateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("placement", schema=None) as batch_op:
        batch_op.drop_column("flapping_since")
    # The index goes with the table: MariaDB refuses to drop it alone while the foreign key on
    # `placement_id` needs it (error 1553).
    op.drop_table("placement_restart")
