"""The row lock on a principal: `SELECT id … FOR UPDATE` on the `human`, `agent_profile` or
`org` row, held until the caller's transaction ends.

One statement for every module that serialises on such a row and reads nothing from it: a
picture's changes, a namespace's slugs, a cap's count, an account's records, a single-use link,
a soul's versions. Which table an id means is the caller's choice, and the callers do not all
choose alike, so the table is never guessed for them (hub/context/persistence.md):

- `lock_principal` picks the table by the id's prefix (`org-`, `agt-`, anything else a human),
  for the callers that have exactly this mapping: a picture's owner and a profile's hold;
- `lock_human` always locks `human`, whatever the id looks like, for a caller that means a
  human and must not lock another table if some other id ever reached it;
- `lock_row` takes the table from a caller with a mapping of its own (`limits.lock_owner`,
  `namespace.taken`) or a fixed table (`memory.write_soul`).

A missing row locks nothing and is ignored, unless `must_exist`: then it raises
`sqlalchemy.exc.NoResultFound`. This module orders nothing: each caller keeps its own place in
its transaction's lock order.

Not here, on purpose: `chat_access`'s lock on the human row (`FOR NO KEY UPDATE`, a recorded
deadlock fix), the account lock (`write_guard`), and every statement that reads the locked row
or adds a condition to the id.

Imports only SQLAlchemy and the tables, so any module may import it.
"""

from __future__ import annotations

from sqlalchemy import Connection, Table, select

from maity_hub import tables as t


def lock_row(conn: Connection, table: Table, row_id: str, *, must_exist: bool = False) -> None:
    """Lock the row `row_id` of `table`, one of `human`, `agent_profile` and `org`: for a
    caller that knows the table, or maps ids to tables in a way of its own."""
    assert table is t.human or table is t.agent_profile or table is t.org, table.name
    result = conn.execute(select(table.c.id).where(table.c.id == row_id).with_for_update())
    if must_exist:
        result.one()
    else:
        result.first()


def table_of(principal_id: str) -> Table:
    """The table `lock_principal` locks for an id: `org-…` an organisation, `agt-…` an agent
    profile, anything else a human."""
    if principal_id.startswith("org-"):
        return t.org
    if principal_id.startswith("agt-"):
        return t.agent_profile
    return t.human


def lock_principal(conn: Connection, principal_id: str, *, must_exist: bool = False) -> None:
    """Lock the row of the human, agent profile or organisation `principal_id` names."""
    lock_row(conn, table_of(principal_id), principal_id, must_exist=must_exist)


def lock_human(conn: Connection, human_id: str, *, must_exist: bool = False) -> None:
    """Lock the `human` row with this id, whatever its prefix."""
    lock_row(conn, t.human, human_id, must_exist=must_exist)
