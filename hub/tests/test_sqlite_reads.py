"""A transaction that only reads takes no write lock on SQLite (hub/context/persistence.md,
`db.read_transaction`): it neither waits for the one writer nor holds it up, and it cannot
write. The server engines lock no row for a read; there the helper is `engine.begin()`."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update
from sqlalchemy.exc import OperationalError

from maity_hub import db, export, task_views
from maity_hub import tables as t
from maity_hub.db import read_transaction
from maity_hub.notifications import records
from maity_hub.routes import me as me_routes
from maity_hub.routes import notifications as notification_routes
from maity_hub.routes import tasks as task_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_tasks import task

# The busy timeout is five seconds (db.py): a transaction that waited for the lock takes
# at least that long, one that did not takes a small part of it.
QUICK = 1.5


@pytest.fixture
def sqlite(migrated: Engine) -> Engine:
    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only: the server engines take no lock for a read")
    return migrated


@pytest.fixture
def owner(make_client: ClientFactory, sqlite: Engine) -> flow.Human:
    human = flow.human(make_client, sqlite)
    flow.project(human)
    return human


def _write(engine: Engine, card_id: str, title: str) -> float:
    """The seconds one write of a card's title takes, its commit included."""
    started = time.monotonic()
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(title=title))
    return time.monotonic() - started


def test_a_read_transaction_does_not_wait_for_the_writer(sqlite: Engine) -> None:
    with sqlite.begin() as writer:  # BEGIN IMMEDIATE: holds the write lock
        writer.execute(update(t.project).values(name="held"))
        started = time.monotonic()
        with read_transaction(sqlite) as reader:
            # The snapshot before the writer's change: nothing of it is committed yet.
            names = reader.execute(select(t.project.c.name)).scalars().all()
        assert time.monotonic() - started < QUICK
        assert "held" not in names


def test_a_writer_does_not_wait_for_a_read_transaction(sqlite: Engine) -> None:
    with read_transaction(sqlite) as reader:
        reader.execute(select(t.project.c.id)).all()
        started = time.monotonic()
        with sqlite.begin() as writer:
            writer.execute(update(t.project).values(name="written"))
        assert time.monotonic() - started < QUICK


def test_a_read_transaction_cannot_write(sqlite: Engine) -> None:
    with pytest.raises(OperationalError, match="readonly"), read_transaction(sqlite) as reader:
        reader.execute(update(t.project).values(name="never"))


def test_the_connection_writes_again_after_a_read_transaction(sqlite: Engine) -> None:
    """`query_only` belongs to the pooled connection: the next transaction on it that is
    not a read writes as before."""
    with read_transaction(sqlite) as reader:
        reader.execute(select(t.project.c.id)).all()
    with sqlite.begin() as writer:
        writer.execute(update(t.project).values(name="written"))


def test_a_slow_card_list_does_not_hold_up_a_write(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET …/tasks reads in a read transaction: while it builds its answer, a write of the
    same project commits at once instead of waiting for the read to end."""
    card = task(owner)
    inside, release = threading.Event(), threading.Event()
    shown = task_views.task_views

    def slow_views(*args: Any, **kwargs: Any) -> Any:
        inside.set()
        release.wait(10)
        return shown(*args, **kwargs)

    monkeypatch.setattr(task_routes, "task_views", slow_views)
    answers: list[int] = []
    reading = threading.Thread(
        target=lambda: answers.append(owner.get("/projects/maintainer/maity/tasks").status_code)
    )
    reading.start()
    try:
        assert inside.wait(10), "the list never reached its views"
        took = _write(sqlite, card["id"], "written while the list is read")
    finally:
        release.set()
        reading.join(15)
    assert answers == [200]
    assert took < QUICK, f"the write waited {took:.2f} s for the read"


@pytest.mark.parametrize(
    "path",
    [
        "/projects/maintainer/maity/tasks",
        "/projects/maintainer/maity/tasks/{card}",
        "/projects/maintainer/maity/tasks/{card}/history",
        "/projects/maintainer/maity/tasks/{card}/notes",
        "/projects/maintainer/maity/overview",
        "/projects/maintainer/maity/swarm",
        "/projects/maintainer/maity/requests?to=all&status=all",
        "/requests?to=all&status=all",
    ],
)
def test_the_read_routes_answer_under_query_only(owner: flow.Human, path: str) -> None:
    """Each route moved to a read transaction answers as before: none of them writes in it
    (a write there would fail with `readonly`)."""
    card = task(owner)
    owner.post(f"/projects/maintainer/maity/tasks/{card['id']}/notes", {"body": "a note"})
    response = owner.get(path.format(card=card["id"]))
    assert response.status_code == 200, response.text


# A read whose parts must agree reads one moment (`db.read_snapshot`): on SQLite that is a read
# transaction too, the export's and the notifications' among them.


class Reads:
    """The `db.read_snapshot` transactions of a call: per transaction, the `BEGIN` statements
    sent on its connection and `PRAGMA query_only` read inside it."""

    def __init__(self) -> None:
        self.opened: list[tuple[Any, Any]] = []  # (connection, query_only inside it)
        self.sent: list[tuple[Any, str]] = []  # every statement of the engine, by connection

    def begins(self) -> list[list[str]]:
        return [
            [s for c, s in self.sent if c is conn and s.lstrip().upper().startswith("BEGIN")]
            for conn, _ in self.opened
        ]

    def query_only(self) -> list[Any]:
        return [value for _, value in self.opened]


@contextmanager
def watched_reads(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Reads]:
    reads = Reads()
    real = db.read_snapshot

    @contextmanager
    def watched(of: Engine) -> Iterator[Any]:
        with real(of) as conn:
            reads.opened.append((conn, conn.exec_driver_sql("PRAGMA query_only").scalar()))
            yield conn

    def note(conn: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        reads.sent.append((conn, statement))

    monkeypatch.setattr(db, "read_snapshot", watched)
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield reads
    finally:
        event.remove(engine, "before_cursor_execute", note)
        monkeypatch.setattr(db, "read_snapshot", real)


def _held(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    name: str,
    call: Callable[[], Any],
    write: Callable[[], None],
) -> tuple[Any, float]:
    """`call` in a thread, held in `module.name`, a step inside its snapshot after the
    snapshot's first read, while `write` runs: the call's answer and the seconds the write
    took, its commit included."""
    inside, release = threading.Event(), threading.Event()
    real = getattr(module, name)

    def gate(*args: Any, **kwargs: Any) -> Any:
        inside.set()
        release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, gate)
    answers: list[Any] = []
    reading = threading.Thread(target=lambda: answers.append(call()))
    reading.start()
    try:
        assert inside.wait(10), f"the call never reached {name}"
        started = time.monotonic()
        write()
        took = time.monotonic() - started
    finally:
        release.set()
        reading.join(15)
        monkeypatch.setattr(module, name, real)
    assert len(answers) == 1, "the call gave no answer"
    return answers[0], took


def _serving(who: flow.Human) -> Engine:
    """The engine the hub behind `who`'s test client serves from."""
    app: Any = who.client.app
    engine: Engine = app.state.engine
    return engine


def _security_record(engine: Engine, human_id: str) -> None:
    """An account record the export lists and the bell pins (an unread security item)."""
    with engine.begin() as conn:
        records.write(conn, human_id, "second_factor_changed", {"change": "enabled"})


def test_the_export_reads_one_snapshot_without_the_write_lock(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /me/export reads §2.9's one moment in a read transaction: a plain `BEGIN` under
    `query_only`, so a write commits while the document is read, and the document is of the
    moment before it."""
    engine = _serving(owner)

    def call() -> Any:
        me_routes.EXPORTS.reset()  # one export per ten minutes; the limit has its own test
        return owner.get("/me/export")

    with watched_reads(engine, monkeypatch) as reads:
        response, took = _held(
            monkeypatch, export, "_memberships", call, lambda: _security_record(sqlite, owner.id)
        )
    assert response.status_code == 200, response.text
    assert reads.begins() == [["BEGIN"]]
    assert reads.query_only() == [1]
    assert took < QUICK, f"the write waited {took:.2f} s for the export"
    held = response.json()["account_records"]
    assert len(call().json()["account_records"]) == len(held) + 1  # committed, but not seen


def test_the_bell_reads_one_snapshot_without_the_write_lock(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /me/notifications derives its items, counts and position in a read transaction
    (§18.2): a write commits while the answer is derived, and the answer is of the moment
    before it."""
    engine = _serving(owner)

    def call() -> Any:
        return owner.get("/me/notifications")

    with watched_reads(engine, monkeypatch) as reads:
        response, took = _held(
            monkeypatch,
            notification_routes,
            "_answer",
            call,
            lambda: _security_record(sqlite, owner.id),
        )
    assert response.status_code == 200, response.text
    assert reads.begins() == [["BEGIN"]]
    assert reads.query_only() == [1]
    assert took < QUICK, f"the write waited {took:.2f} s for the bell"
    held = response.json()["pinned"]
    assert len(call().json()["pinned"]) == len(held) + 1  # committed, but not seen


def test_the_marks_choose_and_count_without_the_write_lock(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /me/notifications/read chooses in one read transaction and counts in a fresh one
    (§18.3); only the marks themselves are a write. A write commits while the items are
    chosen; the counts, read after it, see it."""
    engine = _serving(owner)
    before = owner.get("/me/notifications").json()["counts"]

    def call() -> Any:
        return owner.post("/me/notifications/read", {"ids": ["ntf-none"]})

    with watched_reads(engine, monkeypatch) as reads:
        response, took = _held(
            monkeypatch,
            notification_routes,
            "_chosen",
            call,
            lambda: _security_record(sqlite, owner.id),
        )
    assert response.status_code == 200, response.text
    assert reads.begins() == [["BEGIN"], ["BEGIN"]]
    assert reads.query_only() == [1, 1]
    assert took < QUICK, f"the write waited {took:.2f} s for the marks"
    # The counts' fresh snapshot, after the write, sees it.
    assert response.json()["counts"]["security"] == before["security"] + 1


# A held bell's checks between its answers: `unchanged` (the look every pass) and
# `still_live` (before a superseded wait answers) only read, in read transactions too.


class Inside:
    """What a check's read transaction was when one of its reads began: the connection, its
    `query_only`, the seconds a write on another connection took right then, and every
    statement of the engine, by connection."""

    def __init__(self) -> None:
        self.conn: Any = None
        self.query_only: Any = None
        self.took: float | None = None
        self.sent: list[tuple[Any, str]] = []

    def begins(self) -> list[str]:
        return [
            s for c, s in self.sent if c is self.conn and s.lstrip().upper().startswith("BEGIN")
        ]


@contextmanager
def inside(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    name: str,
    write: Callable[[], None],
    *,
    skip: int = 0,
) -> Iterator[Inside]:
    """`module.name`, a read that takes the connection first, observed at its call after
    `skip` others: before it reads, the write runs on another connection and is timed."""
    seen = Inside()
    real = getattr(module, name)
    calls = [0]

    def gate(conn: Any, *args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        if calls[0] == skip + 1:
            seen.conn = conn
            seen.query_only = conn.exec_driver_sql("PRAGMA query_only").scalar()
            started = time.monotonic()
            write()
            seen.took = time.monotonic() - started
        return real(conn, *args, **kwargs)

    def note(conn: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        seen.sent.append((conn, statement))

    monkeypatch.setattr(module, name, gate)
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", note)
        monkeypatch.setattr(module, name, real)


def test_a_held_bells_look_takes_no_write_lock(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`unchanged`, the held loop's look between answers, reads in a read transaction: a plain
    `BEGIN` under `query_only`, and a write commits while it is open."""
    from maity_hub.notifications import listing

    start = owner.get("/me/notifications", params={"limit": 0}).json()["next_after"]
    # The opening answer's look is the first call; the loop's first pass looks at once.
    with inside(
        _serving(owner),
        monkeypatch,
        listing,
        "look",
        lambda: _security_record(sqlite, owner.id),
        skip=1,
    ) as seen:
        response = owner.get("/me/notifications", params={"after": start, "wait": 1})
    assert response.status_code == 200, response.text
    assert seen.conn is not None, "the held loop never looked"
    assert seen.begins() == ["BEGIN"]
    assert seen.query_only == 1
    assert seen.took is not None and seen.took < QUICK, f"the write waited {seen.took:.2f} s"


def test_a_superseded_bells_session_check_takes_no_write_lock(
    owner: flow.Human, sqlite: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`still_live`, the session's check before a superseded wait answers, reads in a read
    transaction: a plain `BEGIN` under `query_only`, and a write commits while it is open."""
    from tests.test_notifications import _slow_registration

    start = owner.get("/me/notifications", params={"limit": 0}).json()["next_after"]
    _slow_registration(monkeypatch, lambda superseded: superseded())
    # A held call reads the session with its look; `_require_live` is the check's alone.
    with inside(
        _serving(owner),
        monkeypatch,
        notification_routes,
        "_require_live",
        lambda: _security_record(sqlite, owner.id),
    ) as seen:
        response = owner.get("/me/notifications", params={"after": start, "wait": 1})
    assert response.status_code == 200, response.text
    assert response.json()["superseded"] is True
    assert seen.conn is not None, "the superseded wait never checked its session"
    assert seen.begins() == ["BEGIN"]
    assert seen.query_only == 1
    assert seen.took is not None and seen.took < QUICK, f"the write waited {seen.took:.2f} s"
