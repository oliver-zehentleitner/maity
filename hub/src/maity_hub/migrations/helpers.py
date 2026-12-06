"""What a data migration needs again and again, for new revisions to import
(`from maity_hub.migrations.helpers import json_value, each_batch_commits`).

Not a revision: alembic reads revisions from `versions/` only. The revisions written before
this module keep their own copies, as they are history and are not edited.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from typing import Any

from alembic import op


def json_value(value: Any) -> Any:
    """A JSON column as read, decoded on every engine: SQLite and MariaDB may hand the text,
    PostgreSQL the decoded value."""
    return json.loads(value) if isinstance(value, str) else value


@contextmanager
def each_batch_commits() -> Iterator[None]:
    """One batch of a data migration commits on its own on MariaDB and MySQL, where DDL
    commits anyway; on PostgreSQL and SQLite it stays inside the chain's one transaction, which
    `migrations/env.py` keeps so a failed run leaves the schema the running hub expects. Use it
    around each batch's write (`with each_batch_commits(): conn.execute(...)`), and write the
    batches so that a run stopped part way is safe to start again (skip what is there)."""
    context = op.get_context()
    mariadb = context.dialect.name in ("mariadb", "mysql")
    with context.autocommit_block() if mariadb else nullcontext():
        yield
