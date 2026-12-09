"""Which sessions hold an open events long-poll right now (docs/api.md §5.3, §8.3).

On PostgreSQL every replica's waits are rows of `long_poll` (hub/context/replicas.md 387c2409,
point 4): a wait's row is inserted when it opens and deleted by its own `wait_id` when it closes,
so two waits of one key never remove each other's. Each process refreshes its `hub_pod` row
every `HEARTBEAT`; a wait whose pod has not been seen for `STALE` does not count, and the next
heartbeat of any pod removes it. The writes go through one thread per process, so opening a wait
never waits for the database; this process's own waits count at once, from memory. The same
heartbeat rewrites this process's rows when they are missing (the tables are UNLOGGED: a crash
or a failover empties them while the waits go on). Elsewhere, and before `start`, the registry
stays in the process.
"""

from __future__ import annotations

import logging
import queue
import secrets
import socket
import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    delete,
    func,
    insert,
    literal_column,
    select,
)
from sqlalchemy.dialects import postgresql

from maity_hub import tables as t
from maity_hub import write_guard
from maity_hub.db import insert_ignoring_duplicates

log = logging.getLogger(__name__)

POD = f"{socket.gethostname()[:40]}-{secrets.token_hex(4)}"  # this process, in `hub_pod`
HEARTBEAT = timedelta(seconds=15)
STALE = timedelta(seconds=45)  # three heartbeats missed: the pod is gone
# Every moment of the registry is the database's (c47w at #903): pods whose clocks differ by
# more than a heartbeat would otherwise count each other as gone.
_STALE_SQL: ColumnElement[Any] = literal_column(f"interval '{int(STALE.total_seconds())} seconds'")
# The columns hold UTC without a zone (`UtcDateTime`): the database's `now()` compared with them
# must be taken in UTC, or a server not on UTC shifts it by its offset.
_DB_NOW: ColumnElement[Any] = func.timezone("UTC", func.now())

_open: dict[str, int] = {}  # this process's open waits per key
_rows: dict[str, str] = {}  # this process's waits as they should stand in `long_poll`
_lock = threading.Lock()
_engine: list[Engine | None] = [None]
_writes: queue.Queue[tuple[str, str, str] | None] = queue.Queue()
_thread: list[threading.Thread | None] = [None]
_stopping: list[threading.Event | None] = [None]  # the running writer's own signal to end
_starts = [0]  # apps that started the registry in this process and have not stopped it


def _now() -> datetime:
    return datetime.now(UTC)


def which(keys: Iterable[str], conn: Connection | None = None) -> set[str]:
    """The keys among `keys` that hold an open wait on any live replica, in one read."""
    wanted = list(dict.fromkeys(keys))
    with _lock:
        found = {key for key in wanted if _open.get(key, 0) > 0}
    rest = [key for key in wanted if key not in found]
    engine = _engine[0]
    if engine is None or not rest:
        return found
    w, p = t.long_poll.c, t.hub_pod.c
    query = (
        select(w.listening_key)
        .join(t.hub_pod, p.pod == w.pod)
        .where(w.listening_key.in_(rest), p.seen_at > _DB_NOW - _STALE_SQL)
        .distinct()
    )
    if conn is not None:
        return found | set(conn.execute(query).scalars())
    with engine.connect() as own:
        return found | set(own.execute(query).scalars())


def is_listening(key: str, conn: Connection | None = None) -> bool:
    return key in which([key], conn)


def opened(key: str) -> str:
    """A wait of `key` opens; the token `closed` takes."""
    wait_id = secrets.token_hex(16)
    with _lock:
        _open[key] = _open.get(key, 0) + 1
        if _engine[0] is not None:
            _rows[wait_id] = key
            _writes.put(("open", wait_id, key))
    return wait_id


def closed(key: str, wait_id: str) -> None:
    with _lock:
        remaining = _open.get(key, 0) - 1
        if remaining > 0:
            _open[key] = remaining
        else:
            _open.pop(key, None)
        if _rows.pop(wait_id, None) is not None:
            _writes.put(("close", wait_id, key))


def written() -> None:
    """For tests: return once the writer has handled every open and close queued so far
    (PostgreSQL), so a read of the registry right after `closed` does not still find the
    wait's row. A write that failed is handled too (logged); with no writer, `TimeoutError`
    after `DRAIN_SECONDS` instead of a hang."""
    if _engine[0] is not None:
        _drained()


def reset() -> None:
    """Forget every wait of this process, in memory and, once what was queued is written, in
    the database: a test that makes an agent stop listening."""
    with _lock:
        _open.clear()
        _rows.clear()
    engine = _engine[0]
    if engine is None:
        return
    _drained()
    with engine.begin() as conn:
        write_guard.exempt(conn)
        conn.execute(delete(t.long_poll).where(t.long_poll.c.pod == POD))


DRAIN_SECONDS = 30.0  # how long `reset` waits for the writer before it fails instead of hanging
STOP_SECONDS = 5.0  # how long `stop` waits for the writer to end


def _drained(seconds: float | None = None) -> None:
    """Return once the writer has handled everything queued; raise `TimeoutError` after
    `DRAIN_SECONDS` instead of waiting for ever when no writer runs (tsk-xz3bxa5cwv4v)."""
    deadline = time.monotonic() + (DRAIN_SECONDS if seconds is None else seconds)
    with _writes.all_tasks_done:
        while _writes.unfinished_tasks:
            left = deadline - time.monotonic()
            if left <= 0:
                alive = _thread[0] is not None and _thread[0].is_alive()
                raise TimeoutError(
                    f"the listening writer left {_writes.unfinished_tasks} write(s) undone"
                    f" (writer alive: {alive})"
                )
            _writes.all_tasks_done.wait(left)


def _discard_queued() -> None:
    """Drop what no writer will handle, so a later wait for the queue does not hang."""
    while True:
        try:
            _writes.get_nowait()
        except queue.Empty:
            return
        _writes.task_done()


# --- the writer and the heartbeat (PostgreSQL) ----------------------------------------------


def start(engine: Engine) -> None:
    """Share the registry through `engine` when it is PostgreSQL, from now on. One writer per
    process, however many apps start it (the tests start one per client): the last `stop`
    ends it."""
    if engine.dialect.name != "postgresql":
        return
    with _lock:
        _starts[0] += 1
        # A second app returns here at once, before the first's heartbeat is through: should
        # that fail, the second goes on with the waits of this process alone, in memory. One
        # app per process outside the tests, so only tests can see it (dzse at #1256).
        if _engine[0] is not None:
            return
        _engine[0] = engine
    try:
        _heartbeat(engine)
    except BaseException:
        # No writer will run: the registry is left as if never started, or a later
        # `reset` would wait for writes nobody makes (tsk-xz3bxa5cwv4v).
        with _lock:
            _engine[0] = None
            _starts[0] = max(0, _starts[0] - 1)
            _rows.clear()
        _discard_queued()
        raise
    stopping = threading.Event()
    thread = threading.Thread(
        target=_write, args=(engine, stopping), name="maity-listening", daemon=True
    )
    _thread[0], _stopping[0] = thread, stopping
    thread.start()


def stop(*, every: bool = False) -> None:
    """One app stops; with the last (or `every`, between tests) this process leaves the
    registry: its waits and its pod row."""
    with _lock:
        _starts[0] = 0 if every else max(0, _starts[0] - 1)
        if _starts[0] > 0:
            return
    engine, thread, stopping = _engine[0], _thread[0], _stopping[0]
    if engine is None:
        return
    if thread is not None and thread.is_alive():
        # This writer's own signal ends it; the `None` only wakes it. A writer still busy after
        # the join (a write held by a lock) ends after that write without taking another, so
        # the `None` it leaves ends no other writer (tsk-xz3bxa5cwv4v).
        if stopping is not None:
            stopping.set()
        _writes.put(None)
        thread.join(timeout=STOP_SECONDS)
        if thread.is_alive():
            log.warning("the listening writer is still in a write; it ends after that write")
    # What is still queued is this app's and goes with its rows below, whether or not its
    # writer has ended; the next app's writer would write it into its own database (dzse at
    # #1256, hub/context/replicas.md 387c2409 point 4).
    _discard_queued()
    _engine[0], _thread[0], _stopping[0] = None, None, None
    with _lock:
        _rows.clear()
    try:
        with engine.begin() as conn:
            write_guard.exempt(conn)
            conn.execute(delete(t.long_poll).where(t.long_poll.c.pod == POD))
            conn.execute(delete(t.hub_pod).where(t.hub_pod.c.pod == POD))
    except Exception:
        log.warning("the listening registry could not remove this process's rows")


def _write(engine: Engine, stopping: threading.Event) -> None:
    due = _now() + HEARTBEAT  # when the next heartbeat is owed, on this process's clock
    while not stopping.is_set():
        try:
            item = _writes.get(timeout=max(0.0, (due - _now()).total_seconds()))
            queued = True
        except queue.Empty:
            item, queued = ("beat", "", ""), False
        beat = item is not None and (item[0] == "beat" or _now() >= due)
        if beat:
            # Owed again a whole interval from now, whether this one succeeds or not: with the
            # database gone (a failover) a failed beat must not be retried at once, on every pod.
            due = _now() + HEARTBEAT
        try:
            if item is None:
                continue  # a wake: the loop ends only on this writer's own `stopping`
            if beat:
                _heartbeat(engine)
            if item[0] in ("open", "close"):
                _apply(engine, *item)
        except Exception:
            log.warning("the listening registry could not write; the heartbeat retries")
        finally:
            if queued:
                _writes.task_done()  # `reset` waits until what was queued is written


def _apply(engine: Engine, kind: str, wait_id: str, key: str) -> None:
    with engine.begin() as conn:
        write_guard.exempt(conn)  # the registry is no write of an account
        if kind == "open":
            conn.execute(
                insert_ignoring_duplicates(conn, t.long_poll).values(
                    wait_id=wait_id, listening_key=key, pod=POD, opened_at=_DB_NOW
                )
            )
        else:
            conn.execute(delete(t.long_poll).where(t.long_poll.c.wait_id == wait_id))


def _heartbeat(engine: Engine) -> None:
    """This pod is alive; the waits of pods gone longer than `STALE` go; this pod's own rows
    are written again when what the table holds differs from what is open here (the same
    `wait_id`s, not merely as many: a lost open and a lost close would cancel out)."""
    w, p = t.long_poll.c, t.hub_pod.c
    with engine.begin() as conn:
        write_guard.exempt(conn)  # the registry is no write of an account
        # `now()` itself, aware, not `_DB_NOW`: bound back into `UtcDateTime` it is turned into
        # UTC once; `_DB_NOW` is already UTC without a zone and is for comparisons in SQL.
        now = conn.execute(select(func.now())).scalar_one()
        statement = postgresql.insert(t.hub_pod).values(pod=POD, seen_at=now)
        conn.execute(statement.on_conflict_do_update(index_elements=["pod"], set_={"seen_at": now}))
        gone = select(p.pod).where(p.seen_at <= now - STALE).scalar_subquery()
        conn.execute(delete(t.long_poll).where(w.pod.in_(gone)))
        conn.execute(delete(t.hub_pod).where(p.seen_at <= now - STALE))
        with _lock:
            expected = dict(_rows)
        held = set(conn.execute(select(w.wait_id).where(w.pod == POD)).scalars())
        if held != set(expected):
            conn.execute(delete(t.long_poll).where(w.pod == POD))
            if expected:
                conn.execute(
                    insert(t.long_poll),
                    [
                        {"wait_id": wait_id, "listening_key": key, "pod": POD, "opened_at": now}
                        for wait_id, key in expected.items()
                    ],
                )
