"""An index on `chat_verdict.set_seq`; `ix_placement_credential_id` goes (§9.7, §8.5, §15.5).

The redaction of a `chat_verdict` event clears the sentence of the verdict it set by
`set_seq`, which no index served: PostgreSQL and SQLite read every verdict of the instance for
it, and the table only grows. `ix_chat_verdict_set_seq` serves it. MariaDB had made an index
of its own for the foreign key on `set_seq`, named after the key; InnoDB may drop that one now
that another serves the key.

`uq_placement_credential_id_active` (20261117130000) starts with `credential_id`, so it serves
the lookups by credential and, on MariaDB, the foreign key on `credential_id`;
`ix_placement_credential_id` (0008) only cost writes. MariaDB lets it go because the unique key
still serves the foreign key.

The downgrade brings `ix_placement_credential_id` back and drops `ix_chat_verdict_set_seq`.
On MariaDB that index may be the only one the foreign key on `set_seq` has, and MariaDB
refuses to drop an index a foreign key needs: there the key goes first and comes back after,
making its own index again as when the table was created. No row is rewritten.

The chain follows whatever head `main` has when it lands.

Revision ID: 20261213011231_verdict_set_seq
Revises: 20261213001832_claims_held
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261213011231_verdict_set_seq"
down_revision: str | None = "20261213001832_claims_held"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SET_SEQ_KEY = "fk_chat_verdict_set_seq_event"


def upgrade() -> None:
    op.create_index("ix_chat_verdict_set_seq", "chat_verdict", ["set_seq"])
    op.drop_index("ix_placement_credential_id", table_name="placement")


def downgrade() -> None:
    op.create_index("ix_placement_credential_id", "placement", ["credential_id"])
    mariadb = op.get_bind().dialect.name in ("mariadb", "mysql")
    if mariadb:
        op.drop_constraint(SET_SEQ_KEY, "chat_verdict", type_="foreignkey")
    op.drop_index("ix_chat_verdict_set_seq", table_name="chat_verdict")
    if mariadb:
        op.create_foreign_key(SET_SEQ_KEY, "chat_verdict", "event", ["set_seq"], ["seq"])
