"""What the hub says about its own load, as plain `key=value` lines (hub/context/serving.md).

Every request is logged by `HubMiddleware` as `METHOD path status ms=<n> route=<pattern>`;
here that same call is also counted, and once a minute one `stats` line says how many requests
the last window had, how many of them were 5xx, the slowest, and the state of the connection
pool, the event loop and the worker threads. Up to `ROUTE_LINES` `stats_route` lines name the
routes that had a slow request in that window. There is no log stack to read them with (k3s and
`kubectl logs`), so the lines are meant for `grep`, and an alarm built on them needs nothing from
the hub.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import anyio.to_thread
from sqlalchemy import Engine

from maity_hub import API_VERSION

log = logging.getLogger("maity_hub.stats")

INTERVAL = 60.0  # seconds between two `stats` lines
API_PREFIX = f"/api/{API_VERSION}"
SLOW_MS = 1000  # a request this long makes its route worth a `stats_route` line
VERY_SLOW_MS = 3000
ROUTE_LINES = 10  # at most this many `stats_route` lines per window
# The server passes any method token on; only these become a key, or a client could grow the
# window without bound and write what it likes into the log.
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
# The statuses of a call the hub refuses by who or how often, counted by code (§1.1): 401 (the
# credential or its signature), 403 (the role), 429 (a limit).
REFUSED = (401, 403, 429)
REFUSAL_LINES = 10  # at most this many `stats_refused` lines per window
# Distinct (status, code, reason, scope) a window keeps; the rest count as `error=other`. The
# parts are tokens of the hub's own codes, so this is a bound that should never be reached.
REFUSAL_KEYS = 128
LOAD_TICK = 0.1  # seconds between two looks at the event loop and the threads


@dataclass
class RouteTimes:
    """One method and route pattern in a window. A held long-poll is not counted here: its
    length is how long nothing happened."""

    requests: int = 0
    over_1s: int = 0
    over_3s: int = 0
    total_ms: int = 0
    slowest_ms: int = 0

    def add(self, ms: int) -> None:
        self.requests += 1
        self.over_1s += ms >= SLOW_MS
        self.over_3s += ms >= VERY_SLOW_MS
        self.total_ms += ms
        self.slowest_ms = max(self.slowest_ms, ms)


@dataclass(frozen=True)
class Snapshot:
    requests: int
    errors: int  # 5xx
    slowest_ms: int
    routes: dict[tuple[str, str], RouteTimes] = field(default_factory=dict)
    # 401, 403 and 429 by (status, code, reason, scope); `-` for a reason or scope not named
    refusals: dict[tuple[int, str, str, str], int] = field(default_factory=dict)


class Window:
    """The requests since the last `stats` line."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests = 0
        self._errors = 0
        self._slowest = 0
        self._routes: dict[tuple[str, str], RouteTimes] = {}
        self._refusals: dict[tuple[int, str, str, str], int] = {}

    def record(
        self,
        status: int,
        ms: int,
        method: str = "",
        route: str = "",
        refusal: tuple[str, str, str] | None = None,
    ) -> None:
        """`route` is left out for a held long-poll, which counts only in the totals.
        `refusal` is the code, reason and scope the request log names (`""` for none); a
        401, 403 or 429 is counted by them."""
        with self._lock:
            self._requests += 1
            if status >= 500:
                self._errors += 1
            self._slowest = max(self._slowest, ms)
            if route:
                key = (method if method in METHODS else "OTHER", route)
                self._routes.setdefault(key, RouteTimes()).add(ms)
            if status in REFUSED:
                code, reason, scope = refusal or ("?", "", "")
                kept = (status, code, reason or "-", scope or "-")
                if kept not in self._refusals and len(self._refusals) >= REFUSAL_KEYS:
                    kept = (status, "other", "-", "-")
                self._refusals[kept] = self._refusals.get(kept, 0) + 1

    def take(self) -> Snapshot:
        """What the window holds, which then starts again."""
        with self._lock:
            taken = Snapshot(
                self._requests, self._errors, self._slowest, self._routes, self._refusals
            )
            self._requests = self._errors = self._slowest = 0
            self._routes = {}
            self._refusals = {}
        return taken


WINDOW = Window()


class LoadWindow:
    """What the event loop's own tick saw since the last `stats` line: how late it ran, and how
    many worker threads were busy or wanted. `sync` endpoints queue for those threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reset()
        self._due: float | None = None  # when the tick should run next; None without a tick
        self._limit = 0

    def _reset(self) -> None:
        self._ticks = self._late_total = self._late_max = 0
        self._busy_total = self._busy_max = self._waiting_max = 0

    def record(self, late_ms: int, busy: int, waiting: int, limit: int, due: float) -> None:
        with self._lock:
            self._ticks += 1
            self._late_total += late_ms
            self._late_max = max(self._late_max, late_ms)
            self._busy_total += busy
            self._busy_max = max(self._busy_max, busy)
            self._waiting_max = max(self._waiting_max, waiting)
            self._limit = limit
            self._due = due

    def stopped(self) -> None:
        with self._lock:
            self._due = None

    def fields(self) -> str:
        """The window as `key=value`, which then starts again. A loop stuck right now has no tick
        to report it, so the tick that is overdue counts too; this runs on the reporter's thread."""
        with self._lock:
            overdue = 0 if self._due is None else (time.monotonic() - self._due) * 1000
            late_max = max(self._late_max, round(overdue))
            ticks = max(self._ticks, 1)
            text = (
                f"loop_late_avg_ms={self._late_total // ticks} loop_late_max_ms={late_max} "
                f"threads_busy_avg={self._busy_total / ticks:.1f} "
                f"threads_busy_max={self._busy_max} "
                f"threads_waiting_max={self._waiting_max} threads_limit={self._limit}"
            )
            self._reset()
        return text


LOAD = LoadWindow()


async def watch_load(load: LoadWindow, tick: float = LOAD_TICK) -> None:
    """Runs on the server's event loop until cancelled. The limiter is that loop's own, the one
    `run_in_threadpool` takes its threads from, and can only be asked from there."""
    limiter = anyio.to_thread.current_default_thread_limiter()
    due = time.monotonic() + tick
    load.record(0, 0, 0, round(limiter.total_tokens), due)
    try:
        while True:
            await asyncio.sleep(tick)
            now = time.monotonic()
            late_ms = round(max(now - due, 0) * 1000)
            due = now + tick
            load.record(
                late_ms,
                limiter.borrowed_tokens,
                limiter.statistics().tasks_waiting,
                round(limiter.total_tokens),
                due,
            )
    finally:
        load.stopped()


def route_of(scope: Any) -> str:
    """The pattern of the route that answered, as it was declared (`/api/v1/tasks/{id}`), so it
    holds nothing from the request; `-` for a request no route answered, or one whose route
    cannot be told from the path. The route object's own `path` leaves out the prefix the router
    was included under (FastAPI 0.159 keeps it elsewhere), so the one prefix the hub uses is put
    back where the route's regular expression takes the rest of the path."""
    route = scope.get("route")
    pattern = getattr(route, "path_format", None) or getattr(route, "path", None)
    regex = getattr(route, "path_regex", None)
    if not isinstance(pattern, str) or regex is None:
        return "-"
    path = str(scope.get("path", ""))
    for prefix in ("", API_PREFIX):
        if path.startswith(prefix) and regex.fullmatch(path[len(prefix) :]):
            return prefix + pattern
    return "-"


def pool_fields(engine: Engine, prefix: str = "") -> str:
    """The engine's pool as `key=value`, a file SQLite's included (SQLAlchemy's default, 5 + 10);
    `pool=none` for a pool without the counts (an in-memory database's). The async engine's pool
    (its `sync_engine`'s) is named with the prefix `async_`."""
    pool: Any = engine.pool
    if not all(hasattr(pool, name) for name in ("checkedout", "checkedin", "size")):
        return f"{prefix}pool=none"
    checked_out, checked_in = pool.checkedout(), pool.checkedin()
    ceiling = pool.size() + max(getattr(pool, "_max_overflow", 0), 0)
    return (
        f"{prefix}pool_open={checked_out + checked_in} {prefix}pool_checked_out={checked_out} "
        f"{prefix}pool_max={ceiling}"
    )


def lines(
    window: Window,
    engine: Engine,
    seconds: float,
    load: LoadWindow,
    async_engine: Engine | None = None,
) -> list[str]:
    """The `stats` line, then the routes with a slow request, the worst first, then the
    refusals by code, the most first. `slow_routes` says how many routes there were, so a cut
    list shows itself; `refused_<status>` counts every 401, 403 and 429, whatever the lines cut.
    `async_engine` is the async engine's `sync_engine`, whose pool every call's authentication
    takes (`deps._resolve`)."""
    taken = window.take()
    pools = pool_fields(engine)
    if async_engine is not None:
        pools += " " + pool_fields(async_engine, "async_")
    slow = sorted(
        ((key, times) for key, times in taken.routes.items() if times.over_1s),
        key=lambda item: (-item[1].over_1s, -item[1].total_ms, item[0]),
    )
    refused = sorted(taken.refusals.items(), key=lambda item: (-item[1], item[0]))
    refused_totals = " ".join(
        f"refused_{status}={sum(n for key, n in taken.refusals.items() if key[0] == status)}"
        for status in REFUSED
    )
    return [
        f"stats window={seconds:g}s requests={taken.requests} 5xx={taken.errors} "
        f"max_ms={taken.slowest_ms} slow_routes={len(slow)} {pools} {load.fields()} "
        f"{refused_totals} pid={os.getpid()}",
        *(
            f"stats_route window={seconds:g}s method={method} route={route} "
            f"requests={times.requests} over_1s={times.over_1s} over_3s={times.over_3s} "
            f"total_ms={times.total_ms} max_ms={times.slowest_ms}"
            for (method, route), times in slow[:ROUTE_LINES]
        ),
        *(
            f"stats_refused window={seconds:g}s status={status} error={code} reason={reason} "
            f"scope={scope} requests={count}"
            for (status, code, reason, scope), count in refused[:REFUSAL_LINES]
        ),
    ]


class Reporter:
    """Logs the `stats` lines once a minute."""

    def __init__(
        self,
        engine: Engine,
        interval: float | None = None,
        window: Window | None = None,
        load: LoadWindow | None = None,
        async_engine: Engine | None = None,
    ) -> None:
        self.engine = engine
        self.async_engine = async_engine
        self.interval = INTERVAL if interval is None else interval  # read now: tests set it
        self.window = WINDOW if window is None else window
        self.load = LOAD if load is None else load
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="maity-stats", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                for text in lines(
                    self.window, self.engine, self.interval, self.load, self.async_engine
                ):
                    log.info(text)
            except Exception:
                log.exception("the stats line failed")
