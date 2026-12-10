"""`db.ensure_row`: insert the row if absent, then lock it, in one place for every caller
(hub/context/persistence.md "One ensure_row"). The races run on two real connections and skip
on SQLite, which has one writer; CI runs them on PostgreSQL and MariaDB."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, delete, event, func, select
from sqlalchemy.sql import Insert

from maity_hub import db
from maity_hub import tables as t
from tests.concurrency import finished, race, waiting

AT = datetime(2026, 12, 8, 4, 0, tzinfo=UTC)


def _budget(conn: Any, *, read_first: bool = True, lock: bool = True) -> Any:
    return db.ensure_row(
        conn,
        t.mail_budget,
        {"kind": "test"},
        {"window_start": AT, "admitted": 0},
        read_first=read_first,
        lock=lock,
    )


def _handle(conn: Any) -> Any:
    return db.ensure_row(conn, t.handle_lock, {"scope": "humans", "handle": "ensure"})


def _count(engine: Engine, table: Any) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table)).scalar_one())


@pytest.mark.parametrize("read_first", [False, True])
def test_a_missing_row_is_made_from_key_and_defaults_and_then_found(
    migrated: Engine, read_first: bool
) -> None:
    with migrated.begin() as conn:
        made = _budget(conn, read_first=read_first)
    assert (made.kind, made.admitted) == ("test", 0)
    with migrated.begin() as conn:
        conn.execute(t.mail_budget.update().values(admitted=3))
    with migrated.begin() as conn:
        found = _budget(conn, read_first=read_first)  # the defaults are for a new row only
    assert found.admitted == 3 and _count(migrated, t.mail_budget) == 1


def test_an_empty_key_is_refused_before_any_statement(migrated: Engine) -> None:
    """Without a key the read has no condition and would take the table's first row, locked."""
    with migrated.begin() as conn:
        _handle(conn)
        statements: list[Any] = []

        @event.listens_for(conn, "before_execute")
        def seen(conn: Any, statement: Any, *args: Any) -> None:
            statements.append(statement)

        with pytest.raises(ValueError, match="non-empty key"):
            db.ensure_row(conn, t.handle_lock, {})
        assert statements == []


def test_a_row_deleted_between_the_insert_and_the_read_is_made_once_more(
    migrated: Engine,
) -> None:
    """As a sweep forgets a lock row (`mail.address.forget_locks`): the second attempt makes
    it again; a row that vanishes twice raises instead of going on unlocked."""
    with migrated.begin() as conn:
        deletions = [1]

        @event.listens_for(conn, "after_execute")
        def gone(conn: Any, statement: Any, *args: Any) -> None:
            if isinstance(statement, Insert) and deletions:
                deletions.pop()
                conn.execute(delete(t.handle_lock))

        assert _handle(conn).handle == "ensure"
        assert deletions == []
        conn.execute(delete(t.handle_lock))
        deletions.extend([1, 1])
        with pytest.raises(RuntimeError, match="vanished twice"):
            _handle(conn)


@pytest.mark.parametrize("read_first", [False, True])
def test_two_first_callers_make_one_row_and_the_second_waits_for_the_first(
    migrated: Engine, read_first: bool
) -> None:
    """Neither finds a row; the first makes and locks it, the second waits on the key, and
    once the first commits it finds that row instead of failing on the duplicate."""
    with race(migrated) as r:
        first = _budget(r.first, read_first=read_first)
        step = r.run(r.second, lambda: _budget(r.second, read_first=read_first))
        assert waiting(step)
        r.first.commit()
        second = finished(step)
        r.second.commit()
    assert first.kind == second.kind == "test"
    assert _count(migrated, t.mail_budget) == 1


def test_an_existing_row_is_locked_until_the_holder_commits(migrated: Engine) -> None:
    with migrated.begin() as conn:
        _handle(conn)
    with race(migrated) as r:
        _handle(r.first)
        step = r.run(r.second, lambda: _handle(r.second))
        assert waiting(step)
        r.first.commit()
        assert finished(step).handle == "ensure"


def test_without_the_lock_an_existing_row_is_read_past_a_holder(migrated: Engine) -> None:
    """`lock=False` (the notification mail's state): the read does not wait for a writer."""
    with migrated.begin() as conn:
        _budget(conn)
    with race(migrated) as r:
        _budget(r.first)  # locked by the first
        step = r.run(r.second, lambda: _budget(r.second, lock=False))
        assert finished(step).kind == "test"
