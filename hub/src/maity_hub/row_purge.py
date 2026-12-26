"""Deleting a set of accounts with every row that refers to them, in one transaction: the walk
along every foreign key from a set of anchor rows until nothing new turns up, the tables that
name an account without a foreign key, and the deletion in an order the foreign keys allow.

Shared by `maity-hub loadtest purge` (`loadtest`) and the end of an unconfirmed account
(`unconfirmed_purge`, docs/api.md §2.11.4). Neither ever deletes what is someone else's: a row
that refers to the accounts and also to an anchor outside them is refused (`Refused`), unless
the caller names its table as going with the accounts."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Column, Connection, Table, and_, delete, select, update

from maity_hub.chunks import chunks
from maity_hub.db import metadata


@dataclass
class Doomed:
    """The rows a purge deletes, by table: each row as its primary key."""

    rows: dict[str, set[tuple[Any, ...]]] = field(default_factory=dict)

    def ids(self, table: str) -> set[Any]:
        """The single-column primary keys of a table's rows."""
        return {key[0] for key in self.rows.get(table, set())}

    def count(self) -> dict[str, int]:
        return {name: len(keys) for name, keys in sorted(self.rows.items()) if keys}


class Refused(Exception):
    """The purge would touch something that is not the accounts' alone."""


def key_of(table: Table, row: Any) -> tuple[Any, ...]:
    return tuple(row._mapping[c.name] for c in table.primary_key.columns)


def select_in(conn: Connection, table: Table, column: Column[Any], values: set[Any]) -> list[Any]:
    found: list[Any] = []
    for chunk in chunks(values):
        found.extend(conn.execute(select(table).where(column.in_(chunk))).all())
    return found


def follow(
    conn: Connection,
    doomed: Doomed,
    anchors: Collection[str],
    who: str,
    *,
    goes_along: Collection[str] = (),
    skip: Collection[str] = (),
) -> None:
    """Add to `doomed`, following every foreign key to a single-column primary key, each row
    that refers to a doomed row, until nothing new turns up. Each new row must be the
    accounts' alone (`only_ours`), but a row of a table in `goes_along`, which describes the
    accounts and goes with them whoever else it names. A table in `skip` is not followed."""
    tables = [table for table in metadata.tables.values() if table.name not in skip]
    grew = True
    while grew:
        grew = False
        for table in tables:
            for fk in table.foreign_keys:
                target = fk.column.table
                referenced = {key[0] for key in doomed.rows.get(target.name, set())}
                if not referenced or len(target.primary_key.columns) != 1:
                    continue
                if fk.column is not list(target.primary_key.columns)[0]:
                    continue
                keys = doomed.rows.setdefault(table.name, set())
                for row in select_in(conn, table, fk.parent, referenced):
                    key = key_of(table, row)
                    if key not in keys:
                        if table.name not in goes_along:
                            only_ours(table, row, doomed, anchors, who)
                        keys.add(key)
                        grew = True


def by_value(
    conn: Connection, doomed: Doomed, named: Iterable[tuple[str, str, tuple[str, ...]]]
) -> None:
    """Add the rows of the tables that name a doomed row without a foreign key: each entry is
    the table, its column, and the tables whose ids the column holds."""
    for name, column_name, kinds in named:
        table = metadata.tables[name]
        values = set().union(*(doomed.ids(kind) for kind in kinds))
        rows = select_in(conn, table, table.c[column_name], values)
        doomed.rows.setdefault(name, set()).update(key_of(table, row) for row in rows)


def only_ours(table: Table, row: Any, doomed: Doomed, anchors: Collection[str], who: str) -> None:
    """A row that refers to an account must not refer to anyone else's: deleting it would take
    something of theirs with it."""
    if table.name in anchors:
        raise Refused(f"{table.name} {key_of(table, row)} refers to {who}")
    for fk in table.foreign_keys:
        target = fk.column.table.name
        value = row._mapping[fk.parent.name]
        if target in anchors and value is not None and value not in doomed.ids(target):
            raise Refused(f"a row of {table.name} refers to {who} and to {value}")


def delete_all(conn: Connection, doomed: Doomed) -> None:
    """Delete what was found, children before parents. A foreign key on a cycle of the tables
    (credential, join link and placement refer to each other) is nullable; on the rows that go it
    is set to null first, which breaks the cycle."""
    tables = {name: metadata.tables[name] for name, keys in doomed.rows.items() if keys}
    refers = {  # table → the tables it refers to, among those that lose rows
        name: {fk.column.table.name for fk in table.foreign_keys} & set(tables)
        for name, table in tables.items()
    }

    def reaches(start: str, goal: str) -> bool:
        seen, todo = set(), [start]
        while todo:
            here = todo.pop()
            if here == goal:
                return True
            if here not in seen:
                seen.add(here)
                todo.extend(refers[here])
        return False

    cut: set[tuple[str, str]] = set()  # (table, column) set to null first
    for name, table in tables.items():
        for fk in table.foreign_keys:
            target = fk.column.table.name
            if target in tables and reaches(target, name):
                if not fk.parent.nullable:
                    raise Refused(f"{name}.{fk.parent.name} is on a cycle and cannot be null")
                cut.add((name, fk.parent.name))
    for name, column in sorted(cut):
        table = tables[name]
        _each(conn, table, doomed.rows[name], _nulling(table, column))
    after = {  # a table goes after every other table that still refers to it
        name: {
            other
            for other, table_ in tables.items()
            for fk in table_.foreign_keys
            if fk.column.table.name == name and other != name and (other, fk.parent.name) not in cut
        }
        for name in tables
    }
    gone: set[str] = set()
    while len(gone) < len(tables):
        ready = sorted(name for name in tables if name not in gone and after[name] <= gone)
        if not ready:
            raise Refused(f"no order to delete {sorted(set(tables) - gone)}")
        for name in ready:
            _each(conn, tables[name], doomed.rows[name], _deleting(tables[name]))
            gone.add(name)


def _nulling(table: Table, column: str) -> Any:
    return lambda where: update(table).where(where).values({table.c[column]: None})


def _deleting(table: Table) -> Any:
    return lambda where: delete(table).where(where)


def _each(conn: Connection, table: Table, keys: set[tuple[Any, ...]], statement: Any) -> None:
    """Run `statement(where)` over `keys` in chunks."""
    pk = list(table.primary_key.columns)
    if len(pk) == 1:
        for chunk in chunks({k[0] for k in keys}):
            conn.execute(statement(pk[0].in_(chunk)))
    else:
        for key in keys:
            conn.execute(statement(_match(table, key)))


def _match(table: Table, key: tuple[Any, ...]) -> Any:
    return and_(*(c == v for c, v in zip(table.primary_key.columns, key, strict=True)))
