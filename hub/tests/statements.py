"""Counting the statements a call sends to the database, for the tests that say a cost does
not grow with the data (the chat lists, a human's sign-in).

A call counts on `engine` and on every async engine on the same database: an app authenticates
on its async engine (`deps._resolve`), whose statements run on that engine's `sync_engine`. The
listener hangs on the `Engine` class for the call, so it reaches the app's async engine without
the test naming it; the hub's other engines (shared counters, health) are sync and not counted,
as before.

Only the call's own statements count: those sent while a context variable that the block sets
is in force. A test client's request runs with the context of the thread that sends it (the
portal's task copies it), and so does every thread or task the request hands work to
(`run_in_threadpool`, `anyio.to_thread`, `asyncio.create_task`, the async engine's greenlet).
The app's background workers run on threads started before the block, with no such context, so
a tick of theirs during the call is not counted (tsk-dbnh1nhcjrc4; `hub/context/tests.md`).
A test that starts its own threads in the call hands each a `contextvars.copy_context()`.

A `PRAGMA` is not counted (`counts`): SQLite's `query_only` comes and goes with the pooled
connection a call gets, not with what the call reads. Only a count compared with the hub's
own (`pragmas=True`) takes it in."""

from __future__ import annotations

import re
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.engine import URL

# The block being counted, as the context its statements run in sees it; None outside one.
_measured: ContextVar[object | None] = ContextVar("measured_call", default=None)

_SELECT = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_TOKEN = re.compile(r"[()]|\bFROM\s+(\w+)", re.IGNORECASE)


def outer_table(statement: str) -> str | None:
    """The first table of a standalone SELECT's own FROM: the first `FROM` at no depth of
    parentheses, so a subquery in its select list (an EXISTS, a scalar subquery) is not taken
    for it. None for any other statement, or a SELECT whose FROM is a subquery."""
    if not _SELECT.match(statement):
        return None
    depth = 0
    for token in _TOKEN.finditer(statement):
        if token.group(0) == "(":
            depth += 1
        elif token.group(0) == ")":
            depth -= 1
        elif depth == 0:
            return token.group(1)
    return None


def _database(url: URL) -> tuple[Any, ...]:
    return (url.get_backend_name(), url.host, url.port, url.database)


@contextmanager
def listening(
    engine: Engine, listener: Callable[..., None], async_engines: bool = True
) -> Iterator[None]:
    """`listener` on `before_cursor_execute` of `engine` and, with `async_engines`, of every
    async engine on its database (an app's, where its calls authenticate), for the statements
    the block itself sends while it runs: not those of the app's background workers."""
    database = _database(engine.url)
    block = object()

    def heard(conn: Any, *args: Any) -> None:
        if _measured.get() is not block:
            return  # another thread's work, not the call's
        on = conn.engine
        if on is engine or (
            async_engines and on.dialect.is_async and _database(on.url) == database
        ):
            listener(conn, *args)

    entered = _measured.set(block)
    event.listen(Engine, "before_cursor_execute", heard)
    try:
        yield
    finally:
        event.remove(Engine, "before_cursor_execute", heard)
        _measured.reset(entered)


def counts(statement: str) -> bool:
    """Whether a statement counts: every one but a `PRAGMA`. SQLite's `PRAGMA query_only` is
    switched on a pooled connection whose last use was a write (`db.read_transaction`), so
    which connection the pool hands out decides it, not the call: seen with a minute between
    the two counts of `…/overview` (`tests/list_rows.py`). PostgreSQL and MariaDB send none."""
    return not statement.lstrip().upper().startswith("PRAGMA")


def _counting(
    engine: Engine, count: Callable[..., None], call: Any, async_engines: bool = True
) -> Any:
    with listening(engine, count, async_engines):
        return call()


def count_answer(
    engine: Engine, call: Any, async_engines: bool = True, pragmas: bool = False
) -> tuple[int, Any]:
    """The statements `call` sends (`counts`), and what it returns. Without `async_engines` only
    those on `engine` itself (not the authentication's, whose presence write comes once a
    minute, `seen.SEEN_EVERY`). With `pragmas` a `PRAGMA` counts too: for a test that compares
    the count with the hub's own, which counts every statement (`Server-Timing`)."""
    seen = [0]

    def counted(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if pragmas or counts(statement):
            seen[0] += 1

    returned = _counting(engine, counted, call, async_engines)
    return seen[0], returned


def count_statements(
    engine: Engine, call: Any, async_engines: bool = True, pragmas: bool = False
) -> int:
    """The statements `call` sends, as `count_answer` counts them."""
    return count_answer(engine, call, async_engines, pragmas)[0]


def count_ok(engine: Engine, call: Any, async_engines: bool = True) -> int:
    """The statements of `call`, a request that must answer 200."""
    seen, answer = count_answer(engine, call, async_engines)
    assert answer.status_code == 200, answer.text
    return seen


def counts_for(
    engine: Engine,
    call: Callable[[], Any],
    grow: Callable[[int], None],
    sizes: tuple[int, ...] = (1, 5),
    have: int = 0,
    async_engines: bool = False,
) -> tuple[int, ...]:
    """The statements `call` sends with each of `sizes` rows, as `count_answer` counts them:
    `grow(n)` adds `n` rows, from the `have` the test starts with to each size in turn. One
    call before the first count, so a one-time write of a first read (a presence, a baseline)
    is not taken for row cost; each counted call must answer 200. Without `async_engines` the
    sign-in's statements on the app's async engine are not counted (`list_rows`, which
    measures 3 against 30 rows the same way)."""
    first = call()
    assert getattr(first, "status_code", 200) == 200, first.text
    found: list[int] = []
    for size in sizes:
        assert size >= have, f"the sizes grow: {sizes}, {have} rows there"
        grow(size - have)
        have = size
        seen, answer = count_answer(engine, call, async_engines)
        assert getattr(answer, "status_code", 200) == 200, answer.text
        found.append(seen)
    return tuple(found)


def in_lists(statement: str) -> list[int]:
    """How many values each `IN (…)` of `statement` binds, as the driver receives it: the
    top-level commas up to the list's own closing bracket, plus one. A named placeholder holds
    brackets of its own (`%(id_1_1)s` on PostgreSQL and MariaDB), so the list ends where its
    brackets balance, not at the first `)`; a qmark list (`?, ?` on SQLite) counts the same."""
    widths: list[int] = []
    upper = statement.upper()
    at = upper.find(" IN (")
    while at != -1:
        end = at + len(" IN (")
        depth, commas = 1, 0
        while depth and end < len(statement):
            char = statement[end]
            depth += {"(": 1, ")": -1}.get(char, 0)
            commas += char == "," and depth == 1
            end += 1
        widths.append(commas + 1)
        at = upper.find(" IN (", end)
    return widths


def count_executions(engine: Engine, call: Any) -> int:
    """Like `count_statements`, but a list of parameters (`executemany`) counts once per row,
    as sqlite3 and psycopg run it: one INSERT with many VALUES rows counts once. A driver that
    folds an INSERT's parameter list into one statement (PyMySQL) runs fewer than this counts;
    the rule is the conservative one, so a regression to a parameter list fails the test."""
    seen = [0]

    def counted(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
    ) -> None:
        if counts(statement):
            seen[0] += len(parameters) if many else 1

    _counting(engine, counted, call)
    return seen[0]


def peak_kib(call: Callable[[], Any]) -> int:
    """The peak of Python memory, in KiB, that `call` allocates; it must answer 200 (the load
    tests print it)."""
    tracemalloc.start()
    try:
        response = call()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert response.status_code == 200, response.text
    return peak // 1024
