"""The request log's `ms=` and `route=`, and the `stats` line once a minute
(hub/context/serving.md)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import anyio
import anyio.to_thread
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update

from maity_hub import clock, db, events, middleware, request_stats
from maity_hub import tables as t
from maity_hub.app import create_app
from maity_hub.auth.revocation import revoke_runner_credential
from maity_hub.config import RouteLimit, Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_auth_agent import bearer, signed
from tests.test_runner_stream import attach, hello, stream
from tests.test_runners import Runner, call, error, paired

ACCESS = "maity_hub.access"


@pytest.fixture(autouse=True)
def _fresh_window() -> None:
    request_stats.WINDOW.take()


def access_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == ACCESS]


def test_the_route_is_the_declared_pattern_whatever_the_values_look_like(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Values that are also words of the prefix or of the pattern (`api`, `v1`, `badge`) must
    neither shift the pattern nor reach the log: it is the route's own text, not a rebuilt path."""
    with caplog.at_level(logging.INFO, logger=ACCESS):
        client.get("/api/v1/projects/api/v1/tasks")
        client.get("/api/v1/join/api")
        client.get("/badge/badge/badge.svg")
    project, join, badge = access_lines(caplog)
    assert " route=/api/v1/projects/{owner}/{slug}/tasks" in project
    assert join.startswith("GET /api/v1/join/… 404 ") and join.endswith(
        "route=/api/v1/join/{token}"
    )
    assert badge.endswith("route=/badge/{owner}/{slug}.svg")


def test_a_method_the_route_refuses_still_names_the_route(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """A 405 on a project route (`ProjectRoute` rewrites its path parameters before the endpoint)
    logs the same pattern as an answered request would."""
    with caplog.at_level(logging.INFO, logger=ACCESS):
        client.delete("/api/v1/projects/o/s/tasks")
        client.put("/api/v1/health")
    project, health = access_lines(caplog)
    assert " 405 " in project and project.endswith("route=/api/v1/projects/{owner}/{slug}/tasks")
    assert " 405 " in health and health.endswith("route=/api/v1/health")


def test_a_route_that_cannot_be_told_from_the_path_is_a_dash() -> None:
    import re as regex

    class Route:
        path = "/x/{id}"
        path_format = "/x/{id}"
        path_regex = regex.compile(r"^/x/(?P<id>[^/]+)$")

    assert request_stats.route_of({"route": Route(), "path": "/x/1"}) == "/x/{id}"
    assert request_stats.route_of({"route": Route(), "path": "/api/v1/x/1"}) == "/api/v1/x/{id}"
    assert request_stats.route_of({"route": Route(), "path": "/elsewhere"}) == "-"
    assert request_stats.route_of({"route": object(), "path": "/x/1"}) == "-"
    assert request_stats.route_of({"path": "/x"}) == "-"


def test_a_routed_request_logs_its_time_and_the_pattern_not_the_values(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=ACCESS):
        client.get("/api/v1/health")
        client.get("/api/v1/projects/someone/nothing-here")
    health, project = access_lines(caplog)
    assert re.fullmatch(r"GET /api/v1/health 200 ms=\d+ route=/api/v1/health", health)
    assert project.startswith("GET /api/v1/projects/someone/nothing-here 4")
    assert re.search(r" ms=\d+ route=/api/v1/\S*\{\S+\}", project)  # a pattern, not the slug


def test_an_unrouted_request_has_a_dash(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=ACCESS):
        client.get("/api/v1/no/such/route/at/all")
    (only,) = access_lines(caplog)
    assert re.fullmatch(r"GET /api/v1/no/such/route/at/all 404 ms=\d+ route=-", only)


def test_the_window_counts_requests_errors_and_the_slowest_and_starts_again() -> None:
    window = request_stats.Window()
    for status, ms in ((200, 5), (404, 7), (500, 90), (503, 12)):
        window.record(status, ms)
    assert window.take() == request_stats.Snapshot(requests=4, errors=2, slowest_ms=90)
    assert window.take() == request_stats.Snapshot(requests=0, errors=0, slowest_ms=0)


def test_every_logged_request_is_counted(client: TestClient) -> None:
    client.get("/api/v1/health")
    client.get("/api/v1/health")
    taken = request_stats.WINDOW.take()
    assert taken.requests >= 2 and taken.errors == 0


def test_a_server_error_is_counted_as_5xx(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr("maity_hub.app.current_revision", boom)
    quiet = TestClient(client.app, raise_server_exceptions=False)  # no lifespan: it checks too
    assert quiet.get("/api/v1/health").status_code == 500
    assert request_stats.WINDOW.take().errors >= 1


def test_the_stats_line_is_key_value_and_names_the_pool_of_a_server_database() -> None:
    engine = db.make_engine("postgresql+psycopg://u:p@localhost/h", 5, 3)
    window = request_stats.Window()
    window.record(200, 41)
    window.record(502, 80)
    assert request_stats.lines(window, engine, 60, request_stats.LoadWindow()) == [
        "stats window=60s requests=2 5xx=1 max_ms=80 slow_routes=0 "
        "pool_open=0 pool_checked_out=0 pool_max=8 loop_late_avg_ms=0 loop_late_max_ms=0 "
        "threads_busy_avg=0.0 threads_busy_max=0 threads_waiting_max=0 threads_limit=0 "
        f"refused_401=0 refused_403=0 refused_429=0 pid={os.getpid()}"
    ]


def test_the_stats_line_names_the_async_engines_pool_after_the_sync_one() -> None:
    """Every call authenticates on the async engine (`deps._resolve`): its pool is the one a
    burst of calls waits for first, so the line names it beside the sync engine's."""
    engine = db.make_engine("postgresql+psycopg://u:p@localhost/h", 5, 3)
    async_engine = db.make_async_engine("postgresql+psycopg://u:p@localhost/h", 2)
    [line] = request_stats.lines(
        request_stats.Window(), engine, 60, request_stats.LoadWindow(), async_engine.sync_engine
    )
    assert (
        " pool_open=0 pool_checked_out=0 pool_max=8 "
        "async_pool_open=0 async_pool_checked_out=0 async_pool_max=2 loop_late_avg_ms=0 "
    ) in line


def test_a_file_sqlite_names_both_pools_with_their_counts(tmp_path: Any) -> None:
    """SQLite takes no pool sizes from the hub: each engine keeps SQLAlchemy's default for a
    file database (5 + 10), and the line counts both; `pool=none` is for a pool without counts."""
    url = f"sqlite:///{tmp_path / 'hub.db'}"
    engine = db.make_engine(url, 16, 16)
    async_engine = db.make_async_engine(url)
    [line] = request_stats.lines(
        request_stats.Window(), engine, 60, request_stats.LoadWindow(), async_engine.sync_engine
    )
    assert (
        " pool_open=0 pool_checked_out=0 pool_max=15 "
        "async_pool_open=0 async_pool_checked_out=0 async_pool_max=15 "
    ) in line


def _engine() -> Engine:
    return db.make_engine("postgresql+psycopg://u:p@localhost/h", 5, 3)


def test_a_route_with_a_slow_request_gets_its_line_and_a_fast_one_none() -> None:
    window = request_stats.Window()
    window.record(200, 40, "GET", "/api/v1/fast")
    window.record(200, 200, "GET", "/api/v1/tasks/{id}")
    window.record(200, 1200, "GET", "/api/v1/tasks/{id}")
    window.record(500, 3100, "GET", "/api/v1/tasks/{id}")
    stats, *routes = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())
    assert " requests=4 5xx=1 max_ms=3100 slow_routes=1 " in stats
    assert routes == [
        "stats_route window=60s method=GET route=/api/v1/tasks/{id} requests=3 over_1s=2 "
        "over_3s=1 total_ms=4500 max_ms=3100"
    ]
    assert (
        request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())[1:] == []
    )  # the window started again


def test_the_routes_are_kept_apart_by_method_and_the_worst_come_first() -> None:
    window = request_stats.Window()
    window.record(200, 1000, "POST", "/x")
    window.record(200, 1000, "GET", "/x")
    window.record(200, 1000, "GET", "/x")
    window.record(200, 9000, "GET", "/y")
    routes = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())[1:]
    assert [line.split()[2:4] for line in routes] == [
        ["method=GET", "route=/x"],  # two slow requests outrank one long one
        ["method=GET", "route=/y"],
        ["method=POST", "route=/x"],
    ]


def test_the_lines_are_capped_and_the_stats_line_says_how_many_there_were() -> None:
    window = request_stats.Window()
    for n in range(request_stats.ROUTE_LINES + 5):
        window.record(200, 2000 + n, "GET", f"/r{n}")
    stats, *routes = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())
    assert f" slow_routes={request_stats.ROUTE_LINES + 5} " in stats
    assert len(routes) == request_stats.ROUTE_LINES


def test_a_method_a_client_made_up_neither_grows_the_window_nor_reaches_the_line() -> None:
    window = request_stats.Window()
    for n in range(50):
        window.record(405, 1500, f"M{n}", "/x")
    routes = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())[1:]
    assert len(routes) == 1 and " method=OTHER route=/x requests=50 " in routes[0]


def test_a_held_long_poll_counts_in_the_totals_but_not_for_its_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from starlette.requests import Request

    from maity_hub import deps

    scope: dict[str, Any] = {"type": "http", "query_string": b"wait=5", "state": {}}
    assert deps.wait_of(Request(scope)) == 5
    assert scope["state"]["held"] is True
    plain: dict[str, Any] = {"type": "http", "query_string": b"wait=0", "state": {}}
    assert deps.wait_of(Request(plain)) == 0
    assert "held" not in plain["state"]

    window = request_stats.Window()
    monkeypatch.setattr(request_stats, "WINDOW", window)
    middleware._access(
        {
            "method": "GET",
            "path": "/api/v1/x",
            "state": {"began": time.monotonic() - 2, "held": True},
        },
        200,
    )
    middleware._access(
        {"method": "GET", "path": "/api/v1/x", "state": {"began": time.monotonic() - 2}}, 200
    )
    taken = window.take()
    assert taken.requests == 2 and taken.slowest_ms >= 2000
    assert {key: times.requests for key, times in taken.routes.items()} == {("GET", "-"): 1}


def test_a_pool_that_cannot_be_counted_says_none() -> None:
    class Bare:
        pool = object()

    assert request_stats.pool_fields(Bare()) == "pool=none"  # type: ignore[arg-type]


def test_the_reporter_logs_once_per_interval_and_stops(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    window = request_stats.Window()
    window.record(500, 3)
    reporter = request_stats.Reporter(engine, interval=0.05, window=window)
    with caplog.at_level(logging.INFO, logger="maity_hub.stats"):
        reporter.start()
        deadline = 100
        while deadline and not [r for r in caplog.records if r.name == "maity_hub.stats"]:
            import time

            time.sleep(0.05)
            deadline -= 1
        reporter.stop()
    lines = [r.getMessage() for r in caplog.records if r.name == "maity_hub.stats"]
    assert lines and lines[0].startswith("stats window=0.05s requests=1 5xx=1 max_ms=3 ")


def stats_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "maity-stats" and t.is_alive()]


def test_the_serving_hub_starts_and_stops_its_reporter(
    settings: Settings, migrated: Engine
) -> None:
    before = len(stats_threads())
    with TestClient(create_app(settings, migrated)):  # the lifespan runs inside `with`
        assert len(stats_threads()) == before + 1
    assert len(stats_threads()) == before


def _load_fields(load: request_stats.LoadWindow) -> dict[str, str]:
    return dict(pair.split("=") for pair in load.fields().split())


def test_a_blocked_event_loop_shows_as_late_ticks() -> None:
    load = request_stats.LoadWindow()

    async def run() -> None:
        watch = asyncio.create_task(request_stats.watch_load(load, tick=0.01))
        await asyncio.sleep(0.05)
        time.sleep(0.3)  # what a blocking call in an `async def` does to every request
        await asyncio.sleep(0.05)
        watch.cancel()

    asyncio.run(run())
    fields = _load_fields(load)
    assert int(fields["loop_late_max_ms"]) >= 250
    assert int(fields["loop_late_avg_ms"]) > 0
    assert _load_fields(load)["loop_late_max_ms"] == "0"  # the window started again


def test_a_loop_stuck_right_now_shows_in_the_line_without_a_tick() -> None:
    load = request_stats.LoadWindow()
    load.record(0, 0, 0, 40, due=time.monotonic() - 2)
    assert int(_load_fields(load)["loop_late_max_ms"]) >= 2000
    load.record(0, 0, 0, 40, due=time.monotonic() - 2)
    load.stopped()
    assert _load_fields(load)["loop_late_max_ms"] == "0"  # no loop, nothing overdue


def test_the_threads_busy_and_waiting_are_those_of_the_loops_limiter() -> None:
    load = request_stats.LoadWindow()

    async def run() -> None:
        anyio.to_thread.current_default_thread_limiter().total_tokens = 2
        watch = asyncio.create_task(request_stats.watch_load(load, tick=0.01))
        async with anyio.create_task_group() as group:
            for _ in range(3):  # one more than there are threads: it has to wait
                group.start_soon(anyio.to_thread.run_sync, time.sleep, 0.1)
        watch.cancel()

    asyncio.run(run())
    fields = _load_fields(load)
    assert fields["threads_busy_max"] == "2"
    assert fields["threads_waiting_max"] == "1"
    assert fields["threads_limit"] == "2"
    assert float(fields["threads_busy_avg"]) > 0


def test_the_running_hub_watches_its_load(client: TestClient) -> None:
    """The fixture's client has run the lifespan, and with it the first tick."""
    assert _load_fields(request_stats.LOAD)["threads_limit"] == "40"


def test_the_tick_ends_before_the_hub_stops_reporting(
    settings: Settings, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelled by the lifespan itself, not left for the closing loop to clean up."""
    seen: list[float | None] = []
    stop = request_stats.Reporter.stop

    def noting(reporter: request_stats.Reporter) -> None:
        seen.append(request_stats.LOAD._due)
        stop(reporter)

    monkeypatch.setattr(request_stats.Reporter, "stop", noting)
    with TestClient(create_app(settings, migrated)):
        assert request_stats.LOAD._due is not None
    assert seen == [None]


# --- tsk-j9dca058zqyk: every 401, 403 and 429 names its code, and the stats count them -------

EVENTS = "/api/v1/projects/{owner}/{slug}/events"
EVENTS_PATH = "/api/v1/projects/maintainer/maity/events"


def test_the_window_counts_401_403_and_429_by_code_reason_and_scope_and_starts_again() -> None:
    window = request_stats.Window()
    window.record(401, 3, "GET", "/a", ("signature_invalid", "", ""))
    window.record(401, 3, "GET", "/a", ("signature_invalid", "", ""))
    window.record(401, 3, "GET", "/a", ("nonce_reused", "", ""))
    window.record(403, 3, "POST", "/b", ("forbidden", "", "members:admin"))
    window.record(403, 3, "POST", "/b", ("forbidden", "owner_only", ""))
    window.record(429, 3, "GET", "/c", ("rate_limited", "", ""))
    window.record(404, 3, "GET", "/d", None)  # not one of the three: not counted
    window.record(400, 3, "GET", "/d", ("invalid", "", ""))
    window.record(200, 3, "GET", "/d")
    assert window.take().refusals == {
        (401, "signature_invalid", "-", "-"): 2,
        (401, "nonce_reused", "-", "-"): 1,
        (403, "forbidden", "-", "members:admin"): 1,
        (403, "forbidden", "owner_only", "-"): 1,
        (429, "rate_limited", "-", "-"): 1,
    }
    assert window.take().refusals == {}


def test_a_401_403_or_429_without_a_code_is_counted_as_a_question_mark() -> None:
    window = request_stats.Window()
    window.record(403, 1)
    assert window.take().refusals == {(403, "?", "-", "-"): 1}


def test_the_stats_line_counts_each_status_and_one_line_per_code_follows() -> None:
    window = request_stats.Window()
    for _ in range(3):
        window.record(401, 1, "GET", "/a", ("signature_invalid", "", ""))
    window.record(401, 1, "GET", "/a", ("timestamp_skew", "", ""))
    window.record(403, 1, "GET", "/a", ("forbidden", "", "members:admin"))
    stats, *rest = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())
    assert " refused_401=4 refused_403=1 refused_429=0 pid=" in stats
    assert stats.endswith(f" pid={os.getpid()}")  # the process stays the last field
    assert rest == [
        "stats_refused window=60s status=401 error=signature_invalid reason=- scope=- requests=3",
        "stats_refused window=60s status=401 error=timestamp_skew reason=- scope=- requests=1",
        "stats_refused window=60s status=403 error=forbidden reason=- scope=members:admin "
        "requests=1",
    ]
    stats, *rest = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())
    assert " refused_401=0 refused_403=0 refused_429=0 " in stats and rest == []


def test_the_refusal_lines_are_capped_but_the_totals_count_every_refusal() -> None:
    window = request_stats.Window()
    for n in range(request_stats.REFUSAL_LINES + 4):
        window.record(401, 1, "GET", "/a", (f"code_{n}", "", ""))
    stats, *rest = request_stats.lines(window, _engine(), 60, request_stats.LoadWindow())
    assert f" refused_401={request_stats.REFUSAL_LINES + 4} " in stats
    assert len(rest) == request_stats.REFUSAL_LINES


def test_the_window_keeps_a_bounded_number_of_codes_and_counts_the_rest_as_other() -> None:
    window = request_stats.Window()
    for n in range(request_stats.REFUSAL_KEYS + 5):
        window.record(401, 1, "GET", "/a", (f"code_{n}", "", ""))
    kept = window.take().refusals
    assert len(kept) == request_stats.REFUSAL_KEYS + 1
    assert kept[(401, "other", "-", "-")] == 5


def test_a_401_and_a_429_name_their_code_in_the_log_and_the_count(
    make_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    client = make_client(route_limits=(RouteLimit("GET", EVENTS, 1, 60),))
    secret = "mty1.cred_0000000000.not-a-real-secret"
    with caplog.at_level(logging.INFO, logger=ACCESS):
        first = client.get(EVENTS_PATH, headers={"Authorization": f"Bearer {secret}"})
        second = client.get(EVENTS_PATH, headers={"Authorization": f"Bearer {secret}"})
    assert (first.status_code, second.status_code) == (401, 429)
    unauthenticated, limited = access_lines(caplog)
    assert re.fullmatch(
        rf"GET {re.escape(EVENTS_PATH)} 401 ms=\d+ route={re.escape(EVENTS)}"
        rf" error={first.headers['Maity-Error']}",
        unauthenticated,
    )
    # the route's limit answers before any route is looked up: `route=-`
    assert re.fullmatch(
        rf"GET {re.escape(EVENTS_PATH)} 429 ms=\d+ route=- error=rate_limited", limited
    )
    assert request_stats.WINDOW.take().refusals == {
        (401, first.headers["Maity-Error"], "-", "-"): 1,
        (429, "rate_limited", "-", "-"): 1,
    }
    assert all(secret not in line for line in access_lines(caplog))


def test_a_malformed_signature_names_signature_invalid(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=ACCESS):
        refused = client.get("/api/v1/me", headers={"Authorization": "Maity-HMAC cred_0000000000"})
    assert refused.status_code == 401
    (line,) = access_lines(caplog)
    assert line.endswith(f" error={refused.headers['Maity-Error']}")
    assert " 401 " in line and refused.headers["Maity-Error"] == "signature_invalid"
    assert (401, "signature_invalid", "-", "-") in request_stats.WINDOW.take().refusals


def test_a_404_and_a_validation_error_add_nothing_to_their_line(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=ACCESS):
        assert client.get("/api/v1/projects/someone/nothing-here").status_code in (401, 404)
        assert client.get("/api/v1/no/such/route").status_code == 404
        invalid = client.post("/api/v1/auth/login", json={"email": "", "password": "x"})
        assert invalid.status_code == 400 and invalid.headers["Maity-Error"] == "invalid"
    assert all(
        "error=" not in line for line in access_lines(caplog) if " 404 " in line or " 400 " in line
    )
    assert request_stats.WINDOW.take().refusals.keys() <= {(401, "unauthenticated", "-", "-")}


def _noted_refusal(
    status: int, code: str, details: dict[str, object], log_reason: str | None = None
) -> tuple[tuple[str, str, str] | None, bytes]:
    """The log tokens `_refusal_of` would write for this 4xx envelope, and the body the
    client is sent: `_noting_refusal` must leave the answer unchanged. `log_reason` is what
    the emitter vouched for in the request's state, if anything."""
    body = json.dumps({"error": {"code": code, "message": "refused", "details": details}}).encode()
    state: dict[str, Any] = {} if log_reason is None else {"log_reason": log_reason}
    sent: list[MutableMapping[str, Any]] = []

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    wrapped = middleware._noting_refusal(send, state)

    async def run() -> None:
        await wrapped(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"maity-error", code.encode()),
                    (b"content-type", b"application/json"),
                ],
            }
        )
        await wrapped({"type": "http.response.body", "body": body, "more_body": False})

    asyncio.run(run())
    assert sent[1]["body"] == body
    return middleware._refusal_of({"state": state}, status), body


def test_a_credential_revoked_reason_is_logged_only_where_the_emitter_vouched_for_it() -> None:
    """The reason in the answer is kept whatever it is; the log has `?` for it unless the
    emitter said the hub wrote it (`ApiError.log_reason`). Spelling decides nothing."""
    spelled = {"reason": "leaked_in_payload"}
    human, body = _noted_refusal(401, "credential_revoked", spelled)
    assert json.loads(body)["error"]["details"] == spelled  # the answer is unchanged
    assert human == ("credential_revoked", "?", "")
    hub, body = _noted_refusal(401, "credential_revoked", spelled, log_reason="leaked_in_payload")
    assert json.loads(body)["error"]["details"] == spelled
    assert hub == ("credential_revoked", "leaked_in_payload", "")
    assert middleware._refusal_text(hub) == " error=credential_revoked reason=leaked_in_payload"
    # a vouched word that is not a token never reaches the log either
    odd, _ = _noted_refusal(401, "credential_revoked", spelled, log_reason="Fired Bob!")
    assert odd == ("credential_revoked", "?", "")


def test_the_reasons_of_every_other_refusal_are_logged_as_the_hub_wrote_them() -> None:
    """Only a revocation carries a person's text in `details.reason`: the other codes' reasons
    are the hub's own words, so no list of them is kept to be out of date."""
    for status, code, reason in (
        (403, "forbidden", "member_agents_max"),
        (409, "conflict", "not_public"),
        (409, "probe_not_configured", "installation_suspended"),
        (403, "forbidden", "leaked_in_payload"),
    ):
        tokens, _ = _noted_refusal(status, code, {"reason": reason})
        assert tokens == (code, reason, "")
    tokens, _ = _noted_refusal(403, "forbidden", {"reason": "Some Text, with spaces"})
    assert tokens == ("forbidden", "?", "")


def test_many_human_revocation_reasons_count_as_one_stats_key() -> None:
    """Distinct notes, hub spellings among them, would each take a slot and push a real
    refusal into `error=other`; the placeholder keeps them under one key."""
    window = request_stats.Window()
    notes = ["fired-bob", "leaked_in_payload", "suspended", "compromised:alice"] + [
        f"note_{n}" for n in range(request_stats.REFUSAL_KEYS)
    ]
    for note in notes:
        tokens, body = _noted_refusal(401, "credential_revoked", {"reason": note})
        assert json.loads(body)["error"]["details"]["reason"] == note
        assert tokens == ("credential_revoked", "?", "")
        window.record(401, 1, "GET", "/me", tokens)
    window.record(401, 1, "GET", "/me", ("signature_invalid", "", ""))
    assert window.take().refusals == {
        (401, "credential_revoked", "?", "-"): len(notes),
        (401, "signature_invalid", "-", "-"): 1,
    }
    filled = request_stats.Window()
    for _ in notes:
        filled.record(401, 1, "GET", "/me", ("credential_revoked", "?", ""))
    filled.record(401, 1, "GET", "/me", ("signature_invalid", "", ""))
    stats, *rest = request_stats.lines(filled, _engine(), 60, request_stats.LoadWindow())
    assert f" refused_401={len(notes) + 1} " in stats
    assert (
        f"stats_refused window=60s status=401 error=credential_revoked reason=? "
        f"scope=- requests={len(notes)}"
    ) in rest
    assert (
        "stats_refused window=60s status=401 error=signature_invalid reason=- scope=- requests=1"
    ) in rest
    joined = "\n".join(rest)
    assert "reason=leaked_in_payload" not in joined and "reason=fired-bob" not in joined
    assert all("error=other" not in line for line in rest)


# --- who revoked decides what the log shows: through the real emitters -----------------------


@pytest.fixture
def agent(migrated: Engine) -> factory.Agent:
    project_id = factory.project(migrated, "maity")
    owner = factory.human(migrated, "maintainer")
    factory.membership(migrated, project_id, human_id=owner)
    return factory.agent(migrated, project_id, owner)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, repository={"url": "https://github.com/oliver-zehentleitner/maity"})
    return human


def _revoked_agent(engine: Engine, agent: factory.Agent, by: str | None, reason: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(revoked_at=clock.now(), revoked_by=by, revoked_reason=reason)
        )


def _revoked_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [line for line in access_lines(caplog) if " 401 " in line]


@pytest.mark.parametrize("how", ["bearer", "signed"])
def test_a_revocation_by_a_human_logs_a_placeholder_whatever_the_reason_is_spelled(
    make_client: ClientFactory,
    migrated: Engine,
    agent: factory.Agent,
    caplog: pytest.LogCaptureFixture,
    how: str,
) -> None:
    """The caller's 401 (`auth.caller._refuse_revoked`), by bearer and by signature."""
    person = factory.human(migrated, "revoker")
    _revoked_agent(migrated, agent, person, "leaked_in_payload")
    headers = (
        bearer(agent) if how == "bearer" else signed(agent, "GET", "/api/v1/me")
    )
    with caplog.at_level(logging.INFO, logger=ACCESS):
        refused = make_client().get("/api/v1/me", headers=headers)
    assert refused.status_code == 401 and refused.headers["Maity-Error"] == "credential_revoked"
    assert refused.json()["error"]["details"] == {"reason": "leaked_in_payload"}  # unchanged
    (line,) = _revoked_lines(caplog)
    assert line.endswith(" error=credential_revoked reason=?")
    assert request_stats.WINDOW.take().refusals == {(401, "credential_revoked", "?", "-"): 1}


@pytest.mark.parametrize("how", ["bearer", "signed"])
def test_a_revocation_by_the_hub_logs_its_reason_and_counts_it_apart(
    make_client: ClientFactory,
    migrated: Engine,
    agent: factory.Agent,
    caplog: pytest.LogCaptureFixture,
    how: str,
) -> None:
    """A leak's revocation has no `revoked_by`: its reason is the hub's, in the log and the
    stats line, apart from the placeholder of a person's."""
    _revoked_agent(migrated, agent, None, "leaked_in_payload")
    headers = (
        bearer(agent) if how == "bearer" else signed(agent, "GET", "/api/v1/me")
    )
    with caplog.at_level(logging.INFO, logger=ACCESS):
        refused = make_client().get("/api/v1/me", headers=headers)
    assert refused.status_code == 401
    assert refused.json()["error"]["details"] == {"reason": "leaked_in_payload"}
    (line,) = _revoked_lines(caplog)
    assert line.endswith(" error=credential_revoked reason=leaked_in_payload")
    assert request_stats.WINDOW.take().refusals == {
        (401, "credential_revoked", "leaked_in_payload", "-"): 1
    }


def test_a_removed_runner_logs_its_own_reason(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """`runner_removed` is the hub's word in the caller's 401, whatever is stored."""
    runner = paired(make_client, owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.runner)
            .where(t.runner.c.id == runner.id)
            .values(removed_at=clock.now())
        )
    with caplog.at_level(logging.INFO, logger=ACCESS):
        refused = call(make_client(), runner, "GET", "/api/v1/runner/events")
    assert refused.status_code == 401 and error(refused) == "credential_revoked"
    (line,) = _revoked_lines(caplog)
    assert line.endswith(" error=credential_revoked reason=runner_removed")


def _long_poll_ended_by(
    make_client: ClientFactory,
    owner: flow.Human,
    revoke: Callable[[Runner], None],
    caplog: pytest.LogCaptureFixture,
) -> Any:
    """A runner's open long-poll, ended by `revoke`: the 401 of `routes.runner._refuse_revoked`."""
    runner = paired(make_client, owner)
    client = make_client()
    attach(owner, runner)
    cursor = hello(client, runner).json()["cursor"]
    with caplog.at_level(logging.INFO, logger=ACCESS), ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(stream, client, runner, f"after={cursor}&wait=20")
        time.sleep(0.5)
        revoke(runner)
        ended = waiting.result(timeout=10)
    assert (ended.status_code, error(ended)) == (401, "credential_revoked")
    return ended


def test_a_long_poll_ended_by_a_human_revocation_logs_a_placeholder(
    make_client: ClientFactory, owner: flow.Human, caplog: pytest.LogCaptureFixture
) -> None:
    def revoke(runner: Runner) -> None:
        owner.post(f"/runners/{runner.id}/revoke", {"reason": "leaked_in_payload"})

    ended = _long_poll_ended_by(make_client, owner, revoke, caplog)
    assert ended.json()["error"]["details"] == {"reason": "leaked_in_payload"}  # unchanged
    (line,) = _revoked_lines(caplog)
    assert line.endswith(" error=credential_revoked reason=?")
    assert request_stats.WINDOW.take().refusals == {(401, "credential_revoked", "?", "-"): 1}


def test_a_long_poll_ended_by_a_hub_revocation_logs_its_reason(
    make_client: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def revoke(runner: Runner) -> None:
        with events.transaction(migrated) as conn:
            assert revoke_runner_credential(conn, runner.credential_id, "leaked_in_payload", None)

    ended = _long_poll_ended_by(make_client, owner, revoke, caplog)
    assert ended.json()["error"]["details"] == {"reason": "leaked_in_payload"}
    (line,) = _revoked_lines(caplog)
    assert line.endswith(" error=credential_revoked reason=leaked_in_payload")
    assert request_stats.WINDOW.take().refusals == {
        (401, "credential_revoked", "leaked_in_payload", "-"): 1
    }
