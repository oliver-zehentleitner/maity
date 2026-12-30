"""Follow a person, H2 (docs/api.md §3.4, "Contacts, once and the pause"; §6.26, §6.29): an
inviter invites a person by handle once, and an invitation to someone who follows the inviter is
exempt from the ten open invitations to one person.

- `invitation_once (inviter_id, invitee_id, at)`: that the inviter invited the person by handle
  to a project once, `at` the first such invitation. Deleted with either account (§2.9), not
  exported.
- `exempt` on `invitation` and `org_invitation`: issued to a person who had the inviter as a
  contact; such a row takes no place among the ten. Every stored row reads `false`: before this
  revision no invitation was issued past the ten.

The backfill (the lead's ruling Q3 on tsk-sgtnf846er2s) records "once" for every pair of an
inviter and a person that an existing invitation by handle names (`invitee_id` set), whatever
became of it, with the time of the pair's first invitation. An invitation by address names no
person and records nothing, and neither does a pair one of whose accounts is deleted, as the
deletion would have removed the record (§2.9). It is one `INSERT … SELECT`, set-based on every
engine (hub/context/persistence.md 319da070), and leaves out a pair that is recorded already,
so running it again adds nothing.

The downgrade drops the table and both columns: an older hub knows neither "once" nor the
exemption, and counts every open invitation among the ten again, an exempt one included.

Revision ID: 20261230120000_invitation_once
Revises: 20261228120000_agent_duties
Create Date: 2026-12-30
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "20261230120000_invitation_once"
down_revision: str | None = "20261228120000_agent_duties"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# maity_hub.types.UtcDateTime stores naive UTC; microseconds on MySQL/MariaDB.
TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
TABLE: dict[str, Any] = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_bin",
    "mariadb_charset": "utf8mb4",
    "mariadb_collate": "utf8mb4_bin",
}

_invitation = sa.table(
    "invitation",
    sa.column("created_by", sa.String),
    sa.column("invitee_id", sa.String),
    sa.column("created_at", TIMESTAMP),
)
_human = sa.table("human", sa.column("id", sa.String), sa.column("deleted_at", TIMESTAMP))
_once = sa.table(
    "invitation_once",
    sa.column("inviter_id", sa.String),
    sa.column("invitee_id", sa.String),
    sa.column("at", TIMESTAMP),
)


def backfill(conn: sa.Connection) -> None:
    """One `invitation_once` row per (inviter, person) of the existing invitations by handle
    whose two accounts are not deleted, at the pair's first invitation; a pair recorded already
    is left as it is."""
    i = _invitation.c
    inviter = _human.alias("inviter")
    invitee = _human.alias("invitee")
    recorded = (
        sa.select(sa.literal(1))
        .select_from(_once)
        .where(_once.c.inviter_id == i.created_by, _once.c.invitee_id == i.invitee_id)
        .exists()
    )
    pairs = (
        sa.select(i.created_by, i.invitee_id, sa.func.min(i.created_at))
        .select_from(
            _invitation.join(inviter, inviter.c.id == i.created_by).join(
                invitee, invitee.c.id == i.invitee_id
            )
        )
        .where(
            i.invitee_id.isnot(None),
            i.created_by != i.invitee_id,
            inviter.c.deleted_at.is_(None),
            invitee.c.deleted_at.is_(None),
            ~recorded,
        )
        .group_by(i.created_by, i.invitee_id)
    )
    conn.execute(_once.insert().from_select(["inviter_id", "invitee_id", "at"], pairs))


def upgrade() -> None:
    op.create_table(
        "invitation_once",
        sa.Column("inviter_id", sa.String(length=40), nullable=False),
        sa.Column("invitee_id", sa.String(length=40), nullable=False),
        sa.Column("at", TIMESTAMP, nullable=False),
        sa.ForeignKeyConstraint(
            ["inviter_id"], ["human.id"], name=op.f("fk_invitation_once_inviter_id_human")
        ),
        sa.ForeignKeyConstraint(
            ["invitee_id"], ["human.id"], name=op.f("fk_invitation_once_invitee_id_human")
        ),
        sa.PrimaryKeyConstraint("inviter_id", "invitee_id", name=op.f("pk_invitation_once")),
        **TABLE,
    )
    op.create_index("ix_invitation_once_invitee", "invitation_once", ["invitee_id"])
    with op.batch_alter_table("invitation") as batch:
        batch.add_column(
            sa.Column("exempt", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
    with op.batch_alter_table("org_invitation") as batch:
        batch.add_column(
            sa.Column("exempt", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
    backfill(op.get_bind())


def downgrade() -> None:
    with op.batch_alter_table("org_invitation") as batch:
        batch.drop_column("exempt")
    with op.batch_alter_table("invitation") as batch:
        batch.drop_column("exempt")
    # The index goes with the table: MariaDB refuses to drop one alone while a foreign key
    # needs it (error 1553).
    op.drop_table("invitation_once")
