"""The server-database pool and the single retry of a name that did not resolve."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from maity_hub import db, forge_webhook, maintenance
from maity_hub.app import create_app
from maity_hub.auth import caller
from maity_hub.config import ConfigError, Settings
from maity_hub.errors import DATABASE_RETRY_AFTER_SECONDS, connection_cause

DNS = OSError("failed to resolve host 'db': Temporary failure in name resolution")


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    return pauses


def flaky(*failures: Exception) -> tuple[Any, list[int]]:
    calls: list[int] = []
    queue = list(failures)

    def connect(*_args: Any, **_kwargs: Any) -> str:
        calls.append(1)
        if queue:
            raise queue.pop(0)
        return "connection"

    return connect, calls


def test_a_name_that_did_not_resolve_is_tried_once_more(no_pause: list[float]) -> None:
    connect, calls = flaky(DNS)
    assert db.connect_once_more_on_dns(connect, (), {}) == "connection"
    assert len(calls) == 2 and len(no_pause) == 1
    assert db.RESOLVE_PAUSE_SECONDS <= no_pause[0] <= 2 * db.RESOLVE_PAUSE_SECONDS


def test_a_second_dns_failure_goes_on(no_pause: list[float]) -> None:
    connect, calls = flaky(DNS, DNS)
    with pytest.raises(OSError):
        db.connect_once_more_on_dns(connect, (), {})
    assert len(calls) == 2


def test_any_other_failure_is_not_retried(no_pause: list[float]) -> None:
    connect, calls = flaky(OSError("connection refused"))
    with pytest.raises(OSError):
        db.connect_once_more_on_dns(connect, (), {})
    assert len(calls) == 1 and no_pause == []


def test_arguments_reach_the_driver() -> None:
    seen: list[tuple[Any, Any]] = []
    db.connect_once_more_on_dns(lambda *a, **k: seen.append((a, k)), (1,), {"x": 2})
    assert seen == [((1,), {"x": 2})]


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ('could not translate host name "db" to address', "dns"),
        ("nodename nor servname provided", "dns"),
        ("getaddrinfo failed", "dns"),
        ("[Errno -3] Temporary failure in name resolution", "dns"),
        ("connection refused", "refused"),
        ("something new", "unclassified"),
    ],
)
def test_connection_cause_names_the_category(text: str, category: str) -> None:
    assert connection_cause(OSError(text)) == category


def test_a_server_engine_pools_and_reuses_the_latest_connection() -> None:
    engine = db.make_engine("postgresql+psycopg://u:p@localhost/h", 7, 3, 60)
    pool: Any = engine.pool
    assert (pool.size(), pool._max_overflow, pool._recycle, pool._pool.use_lifo) == (7, 3, 60, True)
    assert len(engine.dialect.dispatch.do_connect) == 1


@pytest.mark.parametrize("which", ["serving", "async", "listener", "health"])
def test_every_server_engine_tries_a_name_that_did_not_resolve_once_more(
    which: str, no_pause: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one `do_connect` hook (`db._retry_dns`) on each engine that opens connections of its
    own: the serving engine, the async engine (its pause on the loop), the wake-up listener
    and the readiness probe."""
    url = "postgresql+psycopg://u:p@localhost/h"
    on_the_loop: list[float] = []
    monkeypatch.setattr(db, "_pause_on_the_loop", on_the_loop.append)
    engine: Any
    if which == "serving":
        engine = db.make_engine(url, 2, 0)
    elif which == "async":
        engine = db.make_async_engine(url).sync_engine
    elif which == "listener":
        engine = db.make_listener_engine(url)
    else:
        engine = db.make_health_engine(db.make_engine(url, 2, 0))
    [hook] = list(engine.dialect.dispatch.do_connect)
    connect, calls = flaky(DNS)

    class Dialect:
        class loaded_dbapi:  # noqa: N801  (the attribute SQLAlchemy's dialect carries)
            pass

    Dialect.loaded_dbapi.connect = staticmethod(connect)  # type: ignore[attr-defined]
    assert hook(Dialect, None, (), {}) == "connection"
    assert len(calls) == 2
    # The async engine waits on the loop, never with `time.sleep`; the others the other way.
    assert (len(on_the_loop), len(no_pause)) == ((1, 0) if which == "async" else (0, 1))


@pytest.mark.parametrize("which", ["serving", "async", "listener", "health"])
def test_every_server_engine_tries_once_more_only_and_then_raises(
    which: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two DNS failures in a row: the hook tries exactly once more, then the second failure
    goes on to the caller as it is; no retry nested in another."""
    url = "postgresql+psycopg://u:p@localhost/h"
    monkeypatch.setattr(db, "_pause_on_the_loop", lambda _seconds: None)
    engine: Any
    if which == "serving":
        engine = db.make_engine(url, 2, 0)
    elif which == "async":
        engine = db.make_async_engine(url).sync_engine
    elif which == "listener":
        engine = db.make_listener_engine(url)
    else:
        engine = db.make_health_engine(db.make_engine(url, 2, 0))
    [hook] = list(engine.dialect.dispatch.do_connect)
    second = OSError("failed to resolve host 'db': Temporary failure in name resolution")
    connect, calls = flaky(DNS, second, DNS, DNS)

    class Dialect:
        class loaded_dbapi:  # noqa: N801  (the attribute SQLAlchemy's dialect carries)
            pass

    Dialect.loaded_dbapi.connect = staticmethod(connect)  # type: ignore[attr-defined]
    with pytest.raises(OSError) as raised:
        hook(Dialect, None, (), {})
    assert raised.value is second
    assert len(calls) == 2


def test_recycle_zero_means_never() -> None:
    engine = db.make_engine("postgresql+psycopg://u:p@localhost/h", pool_recycle=0)
    pool: Any = engine.pool
    assert pool._recycle == -1


def test_sqlite_has_no_connect_hook(tmp_path: Any) -> None:
    engine = db.make_engine(f"sqlite:///{tmp_path}/h.db")
    assert not engine.dialect.dispatch.do_connect


def test_settings_read_the_pool_from_the_environment() -> None:
    defaults = Settings.from_env({"MAITY_DATABASE_URL": "sqlite:///x.db"})
    assert (defaults.db_pool_size, defaults.db_max_overflow, defaults.db_pool_recycle) == (
        16,
        16,
        1800,
    )
    custom = Settings.from_env(
        {
            "MAITY_DATABASE_URL": "sqlite:///x.db",
            "MAITY_DB_POOL_RECYCLE": "0",
            "MAITY_DB_POOL_SIZE": "3",
        }
    )
    assert (custom.db_pool_size, custom.db_pool_recycle) == (3, 0)
    with pytest.raises(ConfigError):
        Settings.from_env(
            {"MAITY_DATABASE_URL": "sqlite:///x.db", "MAITY_DB_POOL_RECYCLE": "90000"}
        )


# --- timeouts and the probe's own connection ------------------------------------------------


def test_the_options_set_utc_and_milliseconds_and_an_off_value_sets_nothing() -> None:
    assert db.postgres_options(statement=30, idle_in_transaction=60) == (
        "-c TimeZone=UTC -c statement_timeout=30000 -c idle_in_transaction_session_timeout=60000"
    )
    assert db.postgres_options(statement=0.5) == "-c TimeZone=UTC -c statement_timeout=500"
    assert db.postgres_options(idle_in_transaction=2) == (
        "-c TimeZone=UTC -c idle_in_transaction_session_timeout=2000"
    )
    assert db.postgres_options() == "-c TimeZone=UTC"


def captured_connect_args(engine: Any, driver: str = "psycopg") -> dict[str, Any]:
    """What the engine would hand to the driver, without connecting."""
    seen: dict[str, Any] = {}
    module = __import__(driver)

    def fake(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise module.OperationalError("stop")

    patch = pytest.MonkeyPatch()
    patch.setattr(module, "connect", fake)
    try:
        with pytest.raises(Exception, match="stop"):
            engine.connect()
    finally:
        patch.undo()
    return seen


def captured_async_connect_args(engine: AsyncEngine) -> dict[str, Any]:
    """What the async engine would hand to psycopg's `AsyncConnection.connect`, without
    connecting."""
    import psycopg

    seen: dict[str, Any] = {}

    async def fake(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise psycopg.OperationalError("stop")

    async def connect() -> None:
        async with engine.connect():
            pass

    patch = pytest.MonkeyPatch()
    patch.setattr(psycopg.AsyncConnection, "connect", fake)
    try:
        with pytest.raises(Exception, match="stop"):
            asyncio.run(connect())
    finally:
        patch.undo()
    return seen


def test_the_async_engine_takes_the_same_connection_options() -> None:
    """The two engines of a hub must not drift apart: the time zone, the timeouts, the name in
    `pg_stat_activity` and the connect timeout reach both (tsk-v874y63b4z8p)."""
    url = "postgresql+psycopg://u:p@localhost/h"
    engine = db.make_engine(url, 2, 0, 60, 30, 60, db.APPLICATION_SERVING)
    async_engine = db.make_async_engine(url, 2, 60, 30, 60, db.APPLICATION_SERVING)
    wanted = captured_connect_args(engine)
    seen = captured_async_connect_args(async_engine)
    for key in ("options", "application_name", "connect_timeout"):
        assert seen[key] == wanted[key], key
    levels = [e.dialect._on_connect_isolation_level for e in (engine, async_engine.sync_engine)]
    assert levels == ["READ COMMITTED", "READ COMMITTED"]


def test_a_postgres_engine_sets_the_timeouts_on_each_connection() -> None:
    engine = db.make_engine("postgresql+psycopg://u:p@localhost/h", 2, 0, 60, 30, 60)
    seen = captured_connect_args(engine)
    assert seen["options"] == (
        "-c TimeZone=UTC -c statement_timeout=30000 -c idle_in_transaction_session_timeout=60000"
    )
    assert seen["connect_timeout"] == db.CONNECT_TIMEOUT_SECONDS


def test_an_engine_without_timeouts_is_unbounded_as_migrate_and_the_cli_use_it() -> None:
    """No timeout, but UTC all the same: migrate and the CLI write timestamps too."""
    seen = captured_connect_args(db.make_engine("postgresql+psycopg://u:p@localhost/h"))
    assert seen["options"] == "-c TimeZone=UTC"


def test_options_in_the_database_url_are_kept_before_the_hubs() -> None:
    """A schema of its own (`search_path`) stays; the hub's settings come later and win."""
    url = "postgresql+psycopg://u:p@localhost/h?options=-c%20search_path%3Dmaity"
    seen = captured_connect_args(db.make_engine(url, 2, 0, 60, 30))
    assert seen["options"] == "-c search_path=maity -c TimeZone=UTC -c statement_timeout=30000"
    health = db.make_health_engine(db.make_engine(url, 2, 0))
    assert health is not None
    milliseconds = db.HEALTH_STATEMENT_SECONDS * 1000
    assert captured_connect_args(health)["options"] == (
        f"-c search_path=maity -c TimeZone=UTC -c statement_timeout={milliseconds}"
    )


def test_mariadb_gets_no_postgres_options() -> None:
    engine = db.make_engine("mysql+pymysql://u:p@localhost/h", 2, 0, 60, 30, 60)
    assert "options" not in captured_connect_args(engine, "pymysql")


def test_the_probe_has_a_connection_of_its_own_outside_the_pool() -> None:
    main = db.make_engine("postgresql+psycopg://u:p@localhost/h", 2, 0)
    health = db.make_health_engine(main)
    assert health is not None and health is not main
    assert isinstance(health.pool, NullPool) and health.url == main.url
    seen = captured_connect_args(health)
    milliseconds = db.HEALTH_STATEMENT_SECONDS * 1000
    assert seen["options"] == f"-c TimeZone=UTC -c statement_timeout={milliseconds}"
    assert len(health.dialect.dispatch.do_connect) == 1  # the DNS retry too


def test_sqlite_probes_through_the_one_engine(tmp_path: Any) -> None:
    assert db.make_health_engine(db.make_engine(f"sqlite:///{tmp_path}/h.db")) is None


def test_mariadb_probe_stops_waiting_for_a_hung_statement() -> None:
    main = db.make_engine("mysql+pymysql://u:p@localhost/h", 2, 0)
    health = db.make_health_engine(main)
    assert health is not None and isinstance(health.pool, NullPool)
    seen = captured_connect_args(health, "pymysql")
    assert seen["read_timeout"] == db.HEALTH_STATEMENT_SECONDS and "options" not in seen


def test_sqlite_has_one_engine_and_the_probe_uses_it(client: TestClient, engine: Engine) -> None:
    app: Any = client.app
    if engine.dialect.name != "sqlite":
        pytest.skip("a server database has an engine of its own for the probe")
    assert app.state.health_engine is engine


def test_the_probe_answers_while_the_pool_is_used_up(
    client: TestClient, engine: Engine, settings: Settings
) -> None:
    """The incident of 2026-10-26: every pooled connection taken, the readiness probe failing
    with them. An app whose pool is one connection, held, still answers `/health`; a call that
    needs the pool does not (SQLite has one engine and nothing to escape to)."""
    if engine.dialect.name == "sqlite":
        pytest.skip("SQLite probes through the one engine")
    small = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=0.3)
    app = create_app(settings, small)
    probe: Engine = app.state.health_engine
    maintenance.forget()  # the middleware's window is read through the used-up pool, not a cache
    held = small.connect()
    try:
        with pytest.raises(PoolTimeout):
            small.connect()  # the pool is used up
        assert probe is not small and isinstance(probe.pool, NullPool)
        answer = TestClient(app).get("/api/v1/health")
        assert answer.status_code == 200 and answer.json()["status"] == "ok"

        def needs_the_pool() -> None:
            with small.connect():
                pass

        app.add_api_route("/api/v1/_needs_the_pool", needs_the_pool)
        busy = TestClient(app).get("/api/v1/_needs_the_pool")
        assert busy.status_code == 503, busy.text
        assert busy.json()["error"] == {
            "code": "database_unavailable",
            "message": "the database is unreachable",
            "details": {},
        }
        assert busy.headers["Retry-After"] == str(DATABASE_RETRY_AFTER_SECONDS)
    finally:
        held.close()
        small.dispose()
        probe.dispose()


def test_settings_read_the_two_timeouts() -> None:
    defaults = Settings.from_env({"MAITY_DATABASE_URL": "sqlite:///x.db"})
    assert (defaults.db_statement_timeout, defaults.db_idle_in_transaction_timeout) == (30, 60)
    custom = Settings.from_env(
        {
            "MAITY_DATABASE_URL": "sqlite:///x.db",
            "MAITY_DB_STATEMENT_TIMEOUT": "0",
            "MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT": "12.5",
        }
    )
    assert (custom.db_statement_timeout, custom.db_idle_in_transaction_timeout) == (0, 12.5)
    for name in ("MAITY_DB_STATEMENT_TIMEOUT", "MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT"):
        for bad in ("-1", "3601", "soon"):
            with pytest.raises(ConfigError):
                Settings.from_env({"MAITY_DATABASE_URL": "sqlite:///x.db", name: bad})


def test_a_postgres_connection_says_who_it_is() -> None:
    url = "postgresql+psycopg://u:p@localhost/h"
    assert captured_connect_args(db.make_engine(url))["application_name"] == "maity-hub-cli"
    serving = db.make_engine(url, application_name=db.APPLICATION_SERVING)
    assert captured_connect_args(serving)["application_name"] == "maity-hub"
    health = db.make_health_engine(serving)
    assert health is not None
    assert captured_connect_args(health)["application_name"] == "maity-hub-health"


def test_every_pool_names_itself_with_the_hub_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """All five pools, read off what each engine hands the driver: one `maity-hub%` filter on
    `pg_stat_activity` finds them all, and each role still has a name of its own."""
    monkeypatch.setattr(db, "_shared_engines", {})
    url = "postgresql+psycopg://u:p@localhost/h"
    serving = db.make_engine(url, application_name=db.APPLICATION_SERVING)
    health = db.make_health_engine(serving)
    shared = db.make_shared_engine(serving)
    assert health is not None and shared is not None
    engines = {
        "serving": serving,
        "health": health,
        "command": db.make_engine(url),
        "listener": db.make_listener_engine(url),
        "shared": shared,
    }
    try:
        names = {role: captured_connect_args(e)["application_name"] for role, e in engines.items()}
    finally:
        for engine in engines.values():
            engine.dispose()
    assert names == {
        "serving": "maity-hub",
        "health": "maity-hub-health",
        "command": "maity-hub-cli",
        "listener": "maity-hub-listener",
        "shared": "maity-hub-shared",
    }
    assert db.APPLICATION_SHARED == "maity-hub-shared"


def test_the_serving_hub_names_its_connections(settings: Settings) -> None:
    from maity_hub.app import serving_engine

    url = "postgresql+psycopg://u:p@localhost/h"
    engine = serving_engine(replace(settings, database_url=url))
    assert captured_connect_args(engine)["application_name"] == "maity-hub"


def test_mariadb_and_sqlite_get_no_application_name(tmp_path: Any) -> None:
    mariadb = db.make_engine("mysql+pymysql://u:p@localhost/h", application_name="x")
    assert "application_name" not in captured_connect_args(mariadb, "pymysql")
    assert "application_name" not in captured_connect_args(
        db.make_health_engine(mariadb) or mariadb, "pymysql"
    )
    # No shared-counter pool off PostgreSQL, so no fifth name either.
    sqlite_url = f"sqlite:///{tmp_path}/x.db"
    sqlite = db.make_engine(sqlite_url, application_name="x")
    assert db.make_shared_engine(mariadb) is None and db.make_shared_engine(sqlite) is None
    options = db._engine_options(sqlite_url, 2, 0, 60, 0, 0, "x")
    assert options["connect_args"] == {"check_same_thread": False}
    sqlite.dispose()


def test_the_hubs_name_wins_over_one_in_the_database_url() -> None:
    url = "postgresql+psycopg://u:p@localhost/h?application_name=ops-set"
    seen = captured_connect_args(db.make_engine(url, application_name=db.APPLICATION_SERVING))
    assert seen["application_name"] == "maity-hub"


def test_a_postgres_session_is_utc_whatever_the_server_default(
    engine: Engine, database_url: str
) -> None:
    """The test databases default to Vienna (conftest); the hub's own sessions read UTC, so a
    timestamp PostgreSQL converts is never shifted by an hour."""
    if engine.dialect.name != "postgresql":
        pytest.skip("a session time zone is PostgreSQL's")
    plain = create_engine(database_url, poolclass=NullPool)
    try:
        with plain.connect() as conn:
            assert conn.execute(text("SHOW TimeZone")).scalar() != "UTC"
    finally:
        plain.dispose()
    with engine.connect() as conn:
        assert conn.execute(text("SHOW TimeZone")).scalar() == "UTC"


def test_a_used_up_pool_is_a_retryable_503_not_a_500(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Card tsk-p80cre8r9355: the pool's timeout is load, not a fault (§1.3). The timeout is
    raised by hand, so this runs on every backend, SQLite included."""

    def busy() -> None:
        raise PoolTimeout("QueuePool limit of size 1 overflow 0 reached, connection timed out")

    client.app.add_api_route("/api/v1/_busy", busy)  # type: ignore[attr-defined]
    with caplog.at_level("ERROR", logger="maity_hub.errors"):
        answer = client.get("/api/v1/_busy")
    assert answer.status_code == 503
    assert answer.json()["error"]["code"] == "database_unavailable"
    assert answer.headers["Retry-After"] == str(DATABASE_RETRY_AFTER_SECONDS)
    assert "QueuePool" not in answer.text
    assert any("no pooled connection" in record.getMessage() for record in caplog.records)


def _pool_used_up(*_args: Any, **_kwargs: Any) -> Any:
    raise PoolTimeout("QueuePool limit of size 1 overflow 0 reached, connection timed out")


def assert_retryable_503(answer: Any) -> None:
    assert answer.status_code == 503, answer.text
    assert answer.json()["error"]["code"] == "database_unavailable"
    assert answer.headers["Retry-After"] == str(DATABASE_RETRY_AFTER_SECONDS)
    assert "QueuePool" not in answer.text


def test_the_maintenance_check_answers_a_used_up_pool_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The middleware reads the window before any route; a pool timeout there is the same 503,
    answered at once instead of a second wait on the route."""
    reached: list[int] = []
    client.app.add_api_route("/api/v1/_reached", lambda: reached.append(1))  # type: ignore[attr-defined]
    monkeypatch.setattr(maintenance, "window_now", _pool_used_up)
    assert_retryable_503(client.get("/api/v1/_reached"))
    assert reached == []


def test_the_large_body_precheck_answers_a_used_up_pool_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(maintenance, "window_now", lambda _engine: None)
    monkeypatch.setattr(caller, "precheck", _pool_used_up)
    assert_retryable_503(client.post("/api/v1/admin/settings/landing/preview", json={}))


def test_a_forge_webhook_answers_a_used_up_pool_with_the_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def handle(*_args: Any, **_kwargs: Any) -> int:
        _pool_used_up()
        return 200

    monkeypatch.setattr(forge_webhook, "handle", handle)
    assert_retryable_503(client.post("/api/v1/projects/acme/widget/forge/webhook", content=b"{}"))
