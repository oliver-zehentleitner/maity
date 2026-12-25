"""A human's forge write credentials, part 2: who acts with which (docs/api.md §11.8).

- `forge_assignment`: one row per entry of an agent profile's assignments
  (`PUT /agents/{id}/forge-credentials`): the profile, one of its owner's credentials, and the
  project by its id, null for every project. Indexed by the profile (the owner's read and the
  resolution) and by the credential (its own answer, its deletion).
- `forge_default`: one row per entry of an owner's defaults
  (`PUT /me/forge/credential-defaults`): the owner, the project by its id, a membership role of
  it, and one of the owner's credentials. Indexed by the owner and by the credential.

Empty, no backfill: no assignment or default could be stored before. The downgrade drops both
tables, and with them every assignment and default stored since.

Revision ID: 20261225130000_forge_assignment
Revises: 20261225120000_forge_credential
Create Date: 2026-12-25
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261225130000_forge_assignment"
down_revision: str | None = "20261225120000_forge_credential"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
ID = 40
MYSQL: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
}


def upgrade() -> None:
    op.create_table(
        "forge_assignment",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("agent_id", sa.String(ID), nullable=False),
        sa.Column("credential_id", sa.String(ID), nullable=False),
        sa.Column("project_id", sa.String(ID), nullable=True),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agent_profile.id"]),
        sa.ForeignKeyConstraint(["credential_id"], ["forge_credential.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.PrimaryKeyConstraint("id"),
        **MYSQL,
    )
    op.create_index("ix_forge_assignment_agent_id", "forge_assignment", ["agent_id"])
    op.create_index("ix_forge_assignment_credential_id", "forge_assignment", ["credential_id"])
    op.create_table(
        "forge_default",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("human_id", sa.String(ID), nullable=False),
        sa.Column("project_id", sa.String(ID), nullable=False),
        sa.Column("role", sa.String(24), nullable=False),
        sa.Column("credential_id", sa.String(ID), nullable=False),
        sa.Column("created_at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(["human_id"], ["human.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"]),
        sa.ForeignKeyConstraint(["credential_id"], ["forge_credential.id"]),
        sa.PrimaryKeyConstraint("id"),
        **MYSQL,
    )
    op.create_index("ix_forge_default_human_id", "forge_default", ["human_id"])
    op.create_index("ix_forge_default_credential_id", "forge_default", ["credential_id"])


def downgrade() -> None:
    # The tables with their indexes: on MariaDB an index a foreign key uses cannot go first.
    op.drop_table("forge_default")
    op.drop_table("forge_assignment")
