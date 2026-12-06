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


def json_value(value: Any) -> dict[str, Any] | list[Any] | None:
    """A JSON object or array column as read, the same on every engine: the text a raw read
    (`sa.text`) hands on SQLite and MariaDB is decoded, the dict or list a typed read
    (`sa.column(..., JSON_VALUE)`) hands is returned as it is, and SQL NULL stays None.

    For object and array columns only (a payload, an audience, a policy, a config): a Python
    string is taken as the column's text and must decode to an object or array. A column that
    may hold a JSON scalar cannot tell its text from a decoded string (`"region-eu"`, `"null"`,
    `"123"`), so such a value raises ValueError rather than being changed silently; read such
    a column typed and use the value as it comes."""
    if value is None or isinstance(value, dict | list):
        return value
    if isinstance(value, str | bytes):
        try:
            decoded = json.loads(value)
        except ValueError as error:
            raise ValueError(f"not the text of a JSON object or array: {value!r}") from error
        if isinstance(decoded, dict | list):
            return decoded
        raise ValueError(f"not the text of a JSON object or array: {value!r}")
    raise ValueError(f"not a JSON object or array as read: {value!r}")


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
