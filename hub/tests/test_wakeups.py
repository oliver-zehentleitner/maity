"""Wake-ups across replicas on PostgreSQL (hub/context/replicas.md 387c2409)."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import psycopg
import pytest
from sqlalchemy import Engine, text

from maity_hub import events, github_app, ktw, longpoll, wakeups
from maity_hub.db import APPLICATION_LISTENER
from maity_hub.deps import WAIT_MAX
from tests import factory
from tests.conftest import patch_method_of


def _url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _mine(heard: list[tuple[str, int]], *projects: str) -> list[tuple[str, int]]:
    """The wake-ups of this test's own projects: another writer on the same database (a
    background worker of an earlier test) may notify meanwhile, which says nothing here."""
    return [(project, seq) for project, seq in heard if project in projects]


def _until(check: Callable[[], bool], seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


@pytest.fixture
def postgres(migrated: Engine) -> Engine:
    if migrated.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB run one replica: no listener")
    return migrated


@pytest.fixture
def heard() -> Iterator[list[tuple[str, int]]]:
    received: list[tuple[str, int]] = []
    unsubscribe = events.notifier.subscribe(lambda p, s: received.append((p, s)))
    yield received
    unsubscribe()


@pytest.fixture
def listener(postgres: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[wakeups.Listener]:
    monkeypatch.setattr(wakeups, "BACKOFF_FIRST", 0.05)
    running = wakeups.Listener(_url(postgres))
    running.start()
    assert running.listening.wait(10)
    yield running
    running.stop()


def _notify(engine: Engine, payload: str) -> None:
    """What another replica's commit sends."""
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {
                "channel": events.CHANNEL,
                "payload": payload,
            },
        )


def test_an_event_another_replica_commits_wakes_this_one(
    postgres: Engine, listener: wakeups.Listener, heard: list[tuple[str, int]]
) -> None:
    _notify(postgres, "prj-elsewhere:42")
    _notify(postgres, "prj-marker-elsewhere:1")  # after it: a duplicate would come before
    assert _until(lambda: ("prj-marker-elsewhere", 1) in heard)
    assert _mine(heard, "prj-elsewhere") == [("prj-elsewhere", 42)]  # exactly once


def test_emit_announces_at_commit_and_never_for_a_rollback(postgres: Engine) -> None:
    project_id = factory.project(postgres)
    with psycopg.connect(_url(postgres).replace("+psycopg", ""), autocommit=True) as watch:
        watch.execute(f"LISTEN {events.CHANNEL}")
        with pytest.raises(RuntimeError, match="abort"), events.transaction(postgres) as conn:
            events.emit(conn, project_id, "state_changed", ["all"], {})
            raise RuntimeError("abort")
        with events.transaction(postgres) as conn:
            seq = events.emit(conn, project_id, "state_changed", ["all"], {"old": "build"})
        # Everything for two seconds: another writer on the database may notify meanwhile.
        payloads = [n.payload for n in watch.notifies(timeout=2)]
    mine = [p for p in payloads if p.startswith(f"{project_id}:")]
    assert mine == [f"{project_id}:{seq}"]  # where to look, never what happened


def test_an_event_of_this_process_wakes_its_waiters_once(
    postgres: Engine, listener: wakeups.Listener, heard: list[tuple[str, int]]
) -> None:
    project_id = factory.project(postgres)
    with events.transaction(postgres) as conn:
        seq = events.emit(conn, project_id, "state_changed", ["all"], {})
    _notify(postgres, "prj-marker:1")  # delivered after the event's own, in commit order
    assert _until(lambda: ("prj-marker", 1) in heard)
    assert _mine(heard, project_id, "prj-marker") == [(project_id, seq), ("prj-marker", 1)]


def test_a_lost_connection_wakes_every_waiter_and_listens_again(
    postgres: Engine,
    listener: wakeups.Listener,
    heard: list[tuple[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spreads: list[float] = []
    patch_method_of(
        monkeypatch, longpoll.registry, "wake_all", lambda spread=0.0: spreads.append(spread)
    )
    with postgres.begin() as conn:
        ended = (
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE application_name = :name AND datname = current_database()"
                ),
                {"name": APPLICATION_LISTENER},
            )
            .scalars()
            .all()
        )
    assert ended == [True]
    # Woken once at the drop (`wakeups.lost`) and once by the catch-up of the new `LISTEN`.
    assert _until(lambda: spreads == [wakeups.RESPREAD_SECONDS] * 2 and listener.listening.is_set())
    _notify(postgres, "prj-after:7")
    _notify(postgres, "prj-marker-after:1")  # after it: a duplicate would come before
    assert _until(lambda: ("prj-marker-after", 1) in heard)
    assert _mine(heard, "prj-after") == [("prj-after", 7)]  # exactly once


def test_a_wake_up_that_is_no_project_and_seq_is_ignored(heard: list[tuple[str, int]]) -> None:
    wakeups.handle("no seq here")
    wakeups.handle("prj:")
    assert _mine(heard, "", "prj") == []  # what either payload could have named


def test_a_spread_wake_reaches_every_waiter_within_the_spread() -> None:
    async def waiting() -> list[bool]:
        loop = asyncio.get_running_loop()
        registry = longpoll.Registry()
        waiters = [
            longpoll.Waiter(key=f"k{i}", project_id="p", session_id=None, loop=loop)
            for i in range(3)
        ]
        for waiter in waiters:
            registry.enter(waiter)
        threading.Thread(target=registry.wake_all, kwargs={"spread": 0.2}).start()
        woken = await asyncio.wait_for(
            asyncio.gather(*(w.event.wait() for w in waiters)), timeout=2
        )
        return [bool(w) for w in woken]

    assert asyncio.run(waiting()) == [True, True, True]


# --- superseding a wait across replicas (point 3) ------------------------------------------


def test_a_newer_wait_on_another_replica_supersedes_this_one(
    postgres: Engine, listener: wakeups.Listener, heard: list[tuple[str, int]]
) -> None:
    ended: list[str] = []
    closed = asyncio.run(
        wakeups.opened(postgres, "events", "cred-1", lambda: ended.append("cred-1"))
    )
    other = asyncio.run(wakeups.opened(postgres, "bell", "cred-1", lambda: ended.append("bell")))
    _notify(postgres, "prj-marker-supersede:1")  # after both announcements, in commit order
    assert _until(lambda: ("prj-marker-supersede", 1) in heard)
    assert ended == []  # its own announcement ends nothing
    elsewhere = wakeups._digest("events", "cred-1")
    with postgres.begin() as conn:  # what the other replica's `opened` sends, a moment later
        conn.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": wakeups.SUPERSEDE, "payload": f"{elsewhere}:{2**62}"},
        )
    assert _until(lambda: ended == ["cred-1"])  # the bell's wait of that key is another kind
    closed()
    other()


def test_only_a_wait_that_started_earlier_is_superseded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two waits opening at almost the same moment on two replicas: each announcement may
    arrive after the other wait opened; only the older one ends, never both."""
    monkeypatch.setattr(wakeups, "_held", {})
    digest = wakeups._digest("events", "cred-1")
    ended: list[str] = []
    wakeups._held[digest] = {
        object(): (100, lambda: ended.append("older")),
        object(): (300, lambda: ended.append("newer")),
    }
    wakeups.supersede(f"{digest}:200")
    wakeups.supersede(f"{digest}:200")  # told twice: ended once
    wakeups.supersede("not a notice")
    assert ended == ["older"]


def test_a_wait_without_postgresql_announces_nothing(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("the announcement is PostgreSQL's")
    closed = asyncio.run(wakeups.opened(migrated, "events", "cred-1", lambda: None))
    assert wakeups._held == {}
    closed()


def test_the_listener_notices_a_dead_connection(postgres: Engine) -> None:
    """c47w at #869: without keepalives a connection dropped silently would leave the listener
    waiting for good, and its session would hold the server's notice queue."""
    from maity_hub.db import make_listener_engine

    engine = make_listener_engine(_url(postgres))
    try:
        raw = engine.raw_connection()
        try:
            assert raw.driver_connection is not None
            parameters = raw.driver_connection.info.get_parameters()
        finally:
            raw.close()
    finally:
        engine.dispose()
    assert parameters["keepalives"] == "1"
    assert parameters["keepalives_idle"] == "30"


def test_a_newer_notice_right_after_the_commit_finds_the_wait(
    postgres: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """c47w at #877: the wait is held before its announcement commits, so a newer wait's
    notice arriving before `opened` has returned still ends it; else both stayed open."""
    monkeypatch.setattr(wakeups, "_held", {})
    digest, ended = wakeups._digest("events", "cred-2"), []
    wakeups._announce(postgres, digest, object(), lambda: ended.append("older"))
    ((started, _),) = wakeups._held[digest].values()
    wakeups.supersede(f"{digest}:{started}")  # its own notice: not older, nothing ends
    assert ended == []
    wakeups.supersede(f"{digest}:{started + 1}")  # a newer wait elsewhere, at once
    assert ended == ["older"]


def test_a_failed_announcement_holds_nothing(
    postgres: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "_held", {})
    monkeypatch.setattr(wakeups, "SUPERSEDE", "")  # PostgreSQL refuses an empty channel
    with pytest.raises(Exception, match="channel"):
        wakeups._announce(postgres, wakeups._digest("events", "x"), object(), lambda: None)
    assert wakeups._held == {}


# --- the bell and the device codes (point 5) -----------------------------------------------


# The fallback a held bell test waits under: far beyond the ring's 0.1 s, so a loaded runner
# cannot carry the ring past it (2.06 s against 2 s on CI, tsk-ywdwd6w93rx4), and a pause that
# ends before it was ended by the ring or the event, never by the timer.
_SLOW_FALLBACK = 30.0


def test_a_ring_on_another_replica_wakes_a_held_bell(
    postgres: Engine, listener: wakeups.Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", _SLOW_FALLBACK)

    async def hold_and_wait() -> float:
        hold = await wakeups.held(postgres, "bell", wait_key="s-1", ring_key="hum-1", poll=0.5)
        try:
            began = time.monotonic()

            def other_replica() -> None:
                with postgres.begin() as conn:
                    wakeups.ring(conn, "bell", "hum-1")

            threading.Timer(0.1, other_replica).start()
            await hold.pause(_SLOW_FALLBACK)
            return time.monotonic() - began
        finally:
            hold.close()

    assert asyncio.run(hold_and_wait()) < _SLOW_FALLBACK  # the ring, not the fallback


def test_an_event_in_its_projects_wakes_a_held_bell(
    postgres: Engine, listener: wakeups.Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", _SLOW_FALLBACK)

    async def hold_and_wait() -> float:
        hold = await wakeups.held(
            postgres,
            "bell",
            wait_key="s-2",
            ring_key="hum-2",
            poll=0.5,
            project_ids=frozenset({"prj-bell"}),
        )
        try:
            began = time.monotonic()
            threading.Timer(0.1, _notify, args=(postgres, "prj-bell:9")).start()
            await hold.pause(_SLOW_FALLBACK)
            return time.monotonic() - began
        finally:
            hold.close()

    assert asyncio.run(hold_and_wait()) < _SLOW_FALLBACK  # the event, not the fallback


def test_a_ring_names_only_a_hash_and_comes_at_commit(postgres: Engine) -> None:
    with psycopg.connect(_url(postgres).replace("+psycopg", ""), autocommit=True) as watch:
        watch.execute(f"LISTEN {wakeups.RINGS['device']}")
        with pytest.raises(RuntimeError, match="abort"), postgres.begin() as conn:
            wakeups.ring(conn, "device", "code:rolled-back")
            raise RuntimeError("abort")
        with postgres.begin() as conn:
            wakeups.ring(conn, "device", "code:abc")
        payloads = [n.payload for n in watch.notifies(timeout=2, stop_after=2)]
    assert payloads == [wakeups._digest("device", "code:abc")]


def test_without_postgresql_a_held_wait_polls(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL rings")

    async def hold_and_wait() -> float:
        hold = await wakeups.held(migrated, "bell", wait_key="s-3", ring_key="hum-3", poll=0.05)
        began = time.monotonic()
        await hold.pause(5)
        hold.close()
        return time.monotonic() - began

    assert asyncio.run(hold_and_wait()) < 0.5


# --- the slow safety re-check while listening (tsk-pekzwky49pa8) ----------------------------


@pytest.fixture
def not_listening() -> Iterator[None]:
    """Whatever an earlier test's listener left, each case sets the flag itself."""
    wakeups._listening.clear()
    yield
    wakeups._listening.clear()


def test_the_fallback_is_the_safety_only_while_listening(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 20.0)
    assert wakeups.fallback(2.0) == 2.0  # SQLite, MariaDB, a listener down or not yet up
    wakeups._listening.set()
    assert wakeups.fallback(2.0) == 20.0
    assert wakeups.fallback(30.0) == 30.0  # never shorter than the short one
    wakeups._listening.clear()
    assert wakeups.fallback(2.0) == 2.0


def test_the_bell_has_a_safety_of_its_own(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bell looks again with nothing woken only after its longest wait, so it looks at its
    deadline alone; the event waits keep the 20 s (tsk-03bdryjrp9bt)."""
    assert wakeups.SAFETY_SECONDS == 20.0
    assert wakeups.BELL_SAFETY_SECONDS == 60.0 > WAIT_MAX
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 20.0)
    assert wakeups.fallback(2.0, wakeups.BELL_SAFETY_SECONDS) == 2.0  # not listening
    wakeups._listening.set()
    assert wakeups.fallback(2.0, wakeups.BELL_SAFETY_SECONDS) == 60.0
    assert wakeups.fallback(2.0) == 20.0  # an event wait's


def test_a_held_bell_sleeps_its_own_safety(postgres: Engine) -> None:
    """`held` hands the bell's safety to its pause; the device codes keep the short fallback."""

    async def built() -> tuple[wakeups.Held, wakeups.Held]:
        bell = await wakeups.held(
            postgres, "bell", wait_key="s", ring_key="h", poll=0.5, slow=True, safety=0.6
        )
        device = await wakeups.held(postgres, "device", wait_key="d", ring_key="d", poll=0.5)
        bell.close()
        device.close()
        return bell, device

    bell, device = asyncio.run(built())
    assert (bell.slow, bell.safety) == (True, 0.6)
    assert (device.slow, device.safety) == (False, None)


def test_a_slow_held_wait_sleeps_the_safety_it_was_given(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", 0.05)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 0.1)
    assert _paused(slow=True, listening=True, safety=0.6) >= 0.55
    wakeups._listening.clear()
    assert _paused(slow=True, listening=True) < 0.4  # the event waits' safety


def _paused(*, slow: bool, listening: bool, safety: float | None = None) -> float:
    """How long a held wait with a registry waiter (the PostgreSQL shape, built here on any
    engine) sleeps with nothing woken."""

    async def hold_and_wait() -> float:
        waiter = longpoll.Waiter(
            key="bell:slow-test",
            project_id=None,
            session_id=None,
            loop=asyncio.get_running_loop(),
        )
        hold = wakeups.Held(0.01, waiter, shared=True, slow=slow, safety=safety)
        if listening:
            wakeups._listening.set()
        began = time.monotonic()
        await hold.pause(5)
        return time.monotonic() - began

    return asyncio.run(hold_and_wait())


def test_a_slow_held_wait_sleeps_the_safety_only_while_listening(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", 0.05)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 0.6)
    assert _paused(slow=True, listening=True) >= 0.55
    wakeups._listening.clear()
    assert _paused(slow=True, listening=False) < 0.4
    assert _paused(slow=False, listening=True) < 0.4  # the device codes keep the short one


def test_a_listener_listens_and_stops_listening(
    postgres: Engine, monkeypatch: pytest.MonkeyPatch, not_listening: None
) -> None:
    monkeypatch.setattr(wakeups, "BACKOFF_FIRST", 0.05)
    running = wakeups.Listener(_url(postgres))
    running.start()
    try:
        assert _until(wakeups._listening.is_set)
    finally:
        running.stop()
    assert not wakeups._listening.is_set()


def _paused_through_a_drop(drop: Callable[[], None], after: float = 0.2) -> tuple[float, float]:
    """A slow held wait registered as a bell is (`longpoll.registry`), its pause begun while
    listening; `drop` runs `after` seconds into it. Returns how long that pause and the next
    one took, with nothing else waking it."""

    async def hold_and_wait() -> tuple[float, float]:
        waiter = longpoll.Waiter(
            key="bell:drop-test",
            project_id=None,
            session_id=None,
            loop=asyncio.get_running_loop(),
        )
        longpoll.registry.enter(waiter)
        try:
            hold = wakeups.Held(0.01, waiter, shared=True, slow=True)
            wakeups._listening.set()
            threading.Timer(after, drop).start()
            began = time.monotonic()
            await hold.pause(30)
            first = time.monotonic() - began
            began = time.monotonic()
            await hold.pause(30)
            return first, time.monotonic() - began
        finally:
            longpoll.registry.leave(waiter)

    return asyncio.run(hold_and_wait())


def test_a_drop_wakes_a_pause_begun_while_listening(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drop comes after the pause began and no `LISTEN` follows: the pause ends within the
    spread, not at the safety, and the next one is the short fallback (review A3164)."""
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", 0.3)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 20.0)
    monkeypatch.setattr(wakeups, "RESPREAD_SECONDS", 0.2)
    first, second = _paused_through_a_drop(wakeups.lost)
    assert first < 1.5, first  # 0.2 s in, woken within the 0.2 s spread
    assert 0.25 <= second < 1.5, second  # the short fallback, not 20 s
    assert not wakeups._listening.is_set()


def test_a_stopping_listener_wakes_nobody(
    not_listening: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    woken: list[float] = []
    patch_method_of(
        monkeypatch, longpoll.registry, "wake_all", lambda spread=0.0: woken.append(spread)
    )
    wakeups._listening.set()
    wakeups.lost(stopping=True)
    assert woken == [] and not wakeups._listening.is_set()


def test_a_dropped_listener_wakes_a_held_wait_before_any_reconnect(
    postgres: Engine, monkeypatch: pytest.MonkeyPatch, not_listening: None
) -> None:
    """A real drop on PostgreSQL, with the reconnect held off past the test: a pause begun
    while listening ends within the spread, and the next pause is the short fallback."""
    monkeypatch.setattr(wakeups, "BACKOFF_FIRST", 30.0)  # no new `LISTEN` during the test
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", 0.5)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 20.0)
    monkeypatch.setattr(wakeups, "RESPREAD_SECONDS", 0.2)
    running = wakeups.Listener(_url(postgres))
    running.start()
    try:
        assert _until(wakeups._listening.is_set)

        def terminate() -> None:
            with postgres.begin() as conn:
                conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                        " WHERE application_name = :name AND datname = current_database()"
                    ),
                    {"name": APPLICATION_LISTENER},
                )

        # The pause began while listening (`_paused_through_a_drop` sets the flag again, as
        # the listener has); the drop is noticed at the listener's next poll (`POLL_SECONDS`).
        first, second = _paused_through_a_drop(terminate)
        assert first < 5.0, first  # the drop, within a poll and the spread: not 20 s
        assert second < 2.0, second  # the short fallback until a `LISTEN` is back
        assert _until(lambda: not running.listening.is_set())
    finally:
        running.stop()


def test_two_waits_arriving_in_the_opposite_order_of_their_starts_leave_the_newer(
    postgres: Engine,
) -> None:
    async def waiting() -> tuple[longpoll.Waiter, longpoll.Waiter]:
        loop = asyncio.get_running_loop()
        older = longpoll.Waiter("order", None, None, loop)
        newer = longpoll.Waiter("order", None, None, loop)
        registry = longpoll.Registry()
        await wakeups.opened(
            postgres, "events", "order", lambda: registry.supersede(older), older.started_at
        )
        await wakeups.opened(
            postgres, "events", "order", lambda: registry.supersede(newer), newer.started_at
        )
        assert older.started < newer.started
        registry.enter(newer)
        registry.enter(older)
        digest = hashlib.sha256(b"events:order").hexdigest()
        wakeups.supersede(f"{digest}:{newer.started}")  # as the listener hears it
        return older, newer

    older, newer = asyncio.run(waiting())
    assert older.superseded and not newer.superseded


def test_the_later_arrival_takes_over_where_no_clock_decides() -> None:
    async def waiting() -> tuple[longpoll.Waiter, longpoll.Waiter]:
        loop = asyncio.get_running_loop()
        first = longpoll.Waiter("same", None, None, loop)
        second = longpoll.Waiter("same", None, None, loop)
        registry = longpoll.Registry()
        registry.enter(first)
        registry.enter(second)
        assert len(registry) == 1
        return first, second

    first, second = asyncio.run(waiting())
    assert first.superseded and not second.superseded


def _forget_notice(engine: Engine, payload: str) -> None:
    """What another replica's commit sends."""
    with engine.begin() as conn:
        wakeups.announce_forget(conn, payload)


def test_a_token_removed_on_another_replica_goes_from_this_one(
    postgres: Engine, listener: wakeups.Listener
) -> None:
    key = ("app-1", 7)
    github_app._tokens[key] = ("a token", time.time() + 3000)
    github_app._tokens[("app-1", 8)] = ("another", time.time() + 3000)
    _forget_notice(postgres, "token:app-1:7")
    try:
        assert _until(lambda: key not in github_app._tokens)
        assert ("app-1", 8) in github_app._tokens
    finally:
        github_app._tokens.clear()


def test_a_repository_changed_on_another_replica_goes_from_this_one(
    postgres: Engine, listener: wakeups.Listener
) -> None:
    ktw.CACHE.entries["prj-1"] = object()  # type: ignore[assignment]
    ktw.CACHE.entries["prj-2"] = object()  # type: ignore[assignment]
    _forget_notice(postgres, "repository:prj-1")
    try:
        assert _until(lambda: "prj-1" not in ktw.CACHE.entries)
        assert "prj-2" in ktw.CACHE.entries
    finally:
        ktw.CACHE.entries.clear()


def test_a_notice_lost_with_the_connection_forgets_everything(
    postgres: Engine, listener: wakeups.Listener
) -> None:
    github_app._tokens[("app-1", 7)] = ("a token", time.time() + 3000)
    ktw.CACHE.entries["prj-1"] = object()  # type: ignore[assignment]
    listener.listening.clear()
    with postgres.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT").execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE application_name = :name AND datname = current_database()"
            ),
            {"name": APPLICATION_LISTENER},
        )
    assert _until(lambda: not github_app._tokens and not ktw.CACHE.entries)


def test_a_dropped_connection_forgets_at_once_not_only_when_it_is_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = wakeups.Listener.__new__(wakeups.Listener)
    running._stop, running.listening = threading.Event(), threading.Event()
    forgot_while_down: list[bool] = []

    def down(*, catch_up: bool) -> None:
        running._stop.set()
        raise OSError("gone")

    monkeypatch.setattr(running, "_listen", down)
    monkeypatch.setattr(wakeups, "forget_all", lambda: forgot_while_down.append(True))
    running._run()
    assert forgot_while_down == [True]


def test_only_ids_go_through_the_channel_and_at_commit(postgres: Engine) -> None:
    app = SimpleNamespace(app_id="app-1")
    github_app._tokens[("app-1", 7)] = ("a secret token", time.time() + 3000)
    with psycopg.connect(_url(postgres).replace("+psycopg", ""), autocommit=True) as watch:
        watch.execute(f"LISTEN {wakeups.FORGET}")
        with pytest.raises(RuntimeError, match="abort"), events.transaction(postgres) as conn:
            wakeups.forget_token_everywhere(conn, app, 9)  # type: ignore[arg-type]
            raise RuntimeError("abort")
        with events.transaction(postgres) as conn:
            wakeups.forget_token_everywhere(conn, app, 7)  # type: ignore[arg-type]
        payloads = [n.payload for n in watch.notifies(timeout=2, stop_after=2)]
    assert payloads == ["token:app-1:7"]
    assert ("app-1", 7) not in github_app._tokens


@pytest.mark.parametrize("payload", ["", "token:", "token:app:x", "repository:", "other:1"])
def test_a_notice_that_names_nothing_is_ignored(payload: str) -> None:
    wakeups.forgotten(payload)


def test_elsewhere_the_token_goes_and_nothing_is_announced(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL announces")
    github_app._tokens[("app-1", 7)] = ("a token", time.time() + 3000)
    with events.transaction(migrated) as conn:
        wakeups.forget_token_everywhere(conn, SimpleNamespace(app_id="app-1"), 7)  # type: ignore[arg-type]
    assert ("app-1", 7) not in github_app._tokens


@pytest.mark.parametrize("forget", ["repository", "token"])
def test_a_forget_on_a_plain_begin_raises_and_forgets_nothing(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, forget: str
) -> None:
    """Review A2595 P3-1: the second forget runs only after an `events.transaction` commits, so a
    forget on a plain `engine.begin()` fails loudly instead of forgetting only before it."""
    forgotten: list[object] = []
    patch_method_of(monkeypatch, ktw.CACHE, "forget", forgotten.append)
    monkeypatch.setattr(github_app, "forget_token", lambda *ids: forgotten.append(ids))
    with pytest.raises(RuntimeError, match="outside events.transaction"), migrated.begin() as conn:
        if forget == "repository":
            wakeups.forget_repository_everywhere(conn, "prj-x")
        else:
            wakeups.forget_token_everywhere(conn, SimpleNamespace(app_id="app-1"), 7)  # type: ignore[arg-type]
    assert forgotten == []


def test_a_lost_listener_connection_logs_its_cause(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A background loop: the broad catch stays, and the warning carries the cause
    (tsk-mpqqc07cww6v, item 6)."""
    listener = object.__new__(wakeups.Listener)
    listener._stop = threading.Event()
    listener.listening = threading.Event()

    def listen(catch_up: bool) -> None:
        listener._stop.set()  # one pass of the loop, then it ends
        raise RuntimeError("the connection went away")

    monkeypatch.setattr(listener, "_listen", listen)
    monkeypatch.setattr(wakeups, "forget_all", lambda: None)
    with caplog.at_level("WARNING", logger=wakeups.log.name):
        listener._run()
    [warned] = [r for r in caplog.records if "has no connection" in r.getMessage()]
    assert warned.exc_info is not None
