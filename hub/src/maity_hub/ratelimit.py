"""Sliding-window limits (login, join exchange, and every other limit of the hub).

On PostgreSQL every replica counts in one table (`shared_counts`, hub/context/replicas.md
2bd65fec): a small limit (`EXACT_UP_TO`) keeps a row per attempt and counts exactly, a larger
one reads a sliding window estimated from two fixed ones. On
SQLite and MariaDB, where the hub runs one replica, and before the counts are configured, a
limit counts in the process, exactly.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from types import TracebackType

from maity_hub import shared_counts
from maity_hub.errors import rate_limited

Mark = float | datetime | None  # what `place` recorded: a moment, or a fixed window's start
# Up to this limit a shared limit counts every attempt exactly: the estimate from two windows
# assumes attempts spread evenly, which a handful do not (one export in ten minutes would wait
# up to twenty), and a row per attempt costs no more than the limit's few rows.
EXACT_UP_TO = 20


def estimate_wait(
    current: int, previous: int, elapsed: float, count: int, limit: int, seconds: float
) -> int:
    """Seconds until a sliding window estimated from two fixed ones (`current` + `previous` ×
    what still overlaps) with `count` more fits `limit` again; `current` holds those `count`
    already, `elapsed` is how far into the current window `now` is (0 to 1). Within this window
    the previous one's weight falls; when even an empty previous window would not make room,
    the wait runs into the next window, where this window's attempts are the previous ones and
    fall in turn."""
    remaining = (1 - elapsed) * seconds
    if current <= limit and previous > 0:
        fits_at = 1 - (limit - current) / previous  # the fraction of this window
        if fits_at < 1:
            return max(1, math.ceil((fits_at - elapsed) * seconds))
    before = current - count  # what this window already held, the next window's previous
    if before <= 0:
        return max(1, math.ceil(remaining))
    fits_at = max(0.0, 1 - (limit - count) / before)  # the fraction of the next window
    return max(1, math.ceil(remaining + fits_at * seconds))


def refuse_if_full(times: Sequence[datetime], limit: int, window: timedelta, now: datetime) -> None:
    """A limit counted from the database's own rows, so a restart forgets nothing:
    `rate_limited` when `times`, the moments inside `window`, oldest first, hold `limit` or
    more. `Retry-After` is when the `limit`-th newest of them leaves the window, in whole
    seconds past it, at least 1. Each caller reads its own rows."""
    if len(times) >= limit:
        wait = times[-limit] + window - now
        raise rate_limited(max(1, int(wait.total_seconds()) + 1))


class Limiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        name: str,
        local: bool = False,
        exact: bool = False,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.name = name  # the bucket the counts share across replicas
        # Across replicas a row per attempt: always up to EXACT_UP_TO, and above it where a
        # stated bound must hold in any window, not only as the two-window estimate.
        self.always_exact = exact
        self.exact = exact or limit <= EXACT_UP_TO
        # Counted in this process only, never in `shared_counts`: a limit asked of every call
        # of a route (MAITY_ROUTE_LIMITS) would otherwise write to the database each time.
        self.local = local
        # In the order of each key's newest attempt, the oldest first: the keys to forget are
        # always at the front (`_prune`).
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def configure(self, limit: int, window_seconds: float) -> None:
        """A new limit and window from the settings, when the app is built: what this process
        counted is forgotten. The shared counts stay, and nothing reads the database here:
        every worker and replica builds its app, and one starting must not clear what the
        others count; the shared rows age out with the window."""
        self.limit = limit
        self.window = window_seconds
        self.exact = self.always_exact or limit <= EXACT_UP_TO
        with self._lock:
            self._hits.clear()

    def _shared(self) -> bool:
        return not self.local and shared_counts.active()

    def hit(self, key: str) -> int:
        """Record an attempt; 0 when allowed, else the seconds until the next one is."""
        return self.take(key, 1)

    def take(self, key: str, count: int) -> int:
        """Record `count` attempts at once; 0 when all fit, else the seconds until
        enough have left the window for all of them (none is recorded then). `count`
        is at most the limit: more never fits, and no wait would be true."""
        return self.place(key, count)[0]

    def _shared_take(
        self, key: str, count: int, at: datetime | None = None
    ) -> tuple[int, datetime]:
        if self.exact:
            log, at = shared_counts.log_take(self.name, key, self.window, count, self.limit, at=at)
            return (0, at) if at is not None else (self._log_wait(log, count), log.now)
        window = shared_counts.add(self.name, key, self.window, count)
        if shared_counts.fits(window, self.limit):
            return 0, window.start
        shared_counts.subtract(self.name, key, window.start, count)  # none is recorded
        return self._wait(window, count), window.start

    def _wait(self, window: shared_counts.Window, count: int) -> int:
        return estimate_wait(
            window.current, window.previous, window.elapsed, count, self.limit, self.window
        )

    def _log_wait(self, log: shared_counts.Log, count: int) -> int:
        """Seconds until enough attempts of an exact log have left the window for `count`
        more, as the process counts."""
        over = log.total + count - self.limit  # at most `log.total`: `count` fits the limit
        seen = 0
        for at, held in log.entries:
            seen += held
            if seen >= over:
                return max(1, math.ceil((at - log.now).total_seconds() + self.window))
        return 1  # not reached: the entries hold `log.total`

    def _take_at(self, key: str, count: int, now: float) -> int:
        """`take` at a moment the caller read from the clock."""
        with self._lock:
            self._prune(now)
            hits = self._hits.setdefault(key, deque())
            wait = self._wait_at(hits, count, now)
            if wait:
                return wait
            hits.extend([now] * count)
            self._hits.move_to_end(key)
            return 0

    def _wait_at(self, hits: deque[float], count: int, now: float) -> int:
        """Drop what left the window from `hits`, under the lock; 0 when `count` more fit,
        else the seconds until enough have left for them."""
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        over = len(hits) + count - self.limit
        if over > 0:  # at most len(hits), as `count` is at most the limit
            return max(1, math.ceil(hits[over - 1] + self.window - now))
        return 0

    def place(self, key: str, count: int = 1, *, at: Mark = None) -> tuple[int, Mark]:
        """Like `take`, and the mark of the attempts it recorded (None when refused), for
        `release` to give back exactly those later: work that did not happen after all.

        `at`, another exact limiter's mark from `place`, records the attempts at that moment
        instead of now, so that they leave the window together with those (the mark that a
        network holds a place, `single_use.recipient_over`). Only for a limit of 1, where an
        attempt at a later moment refuses it anyway: an earlier moment behind a later one
        would break the order the window relies on. Checked here: the limit of 1, and the
        kind of moment (shared: an exact limit and a time; in the process: its own clock).
        Not checked: that `at` came from an exact limiter's `place` and is past, which the
        caller holds to."""
        if count > self.limit:
            raise ValueError(f"{self.name}: {count} attempts never fit a limit of {self.limit}")
        if at is not None and self.limit != 1:
            raise ValueError(f"{self.name}: `at` needs a limit of 1, not {self.limit}")
        if self._shared():
            if at is not None and not (self.exact and isinstance(at, datetime)):
                raise ValueError(f"{self.name}: `at` needs an exact limit and a recorded moment")
            wait, start = self._shared_take(key, count, at if isinstance(at, datetime) else None)
            return wait, (None if wait else start)
        if at is not None and not isinstance(at, float):
            raise ValueError(f"{self.name}: `at` must be a moment this process recorded")
        now = time.monotonic() if at is None else at
        wait = self._take_at(key, count, now)
        return wait, (None if wait else now)

    def release(self, key: str, mark: Mark, count: int = 1) -> None:
        """Give back the `count` attempts `place` recorded at `mark`; nothing when they have
        left the window already, so a late release never frees an attempt made after them."""
        if mark is None:
            return
        if isinstance(mark, datetime) and self.exact:
            # The attempts' own row; once it has left the window it counts for nothing anyway.
            shared_counts.subtract(self.name, key, mark, count)
            return
        if isinstance(mark, datetime):
            # The window they were counted in, while that window is still read (current or
            # previous); an older one counts for nothing any more.
            current = shared_counts.read(self.name, key, self.window).start
            if mark >= current - timedelta(seconds=self.window):
                shared_counts.subtract(self.name, key, mark, count)
            return
        with self._lock:
            hits = self._hits.get(key)
            for _ in range(count):
                if hits is None or mark not in hits:
                    break
                hits.remove(mark)

    def blocked(self, key: str) -> int:
        """Like `hit`, without recording an attempt."""
        if self._shared() and self.exact:
            log = shared_counts.log_read(self.name, key, self.window)
            return 0 if log.total + 1 <= self.limit else self._log_wait(log, 1)
        if self._shared():
            window = shared_counts.read(self.name, key, self.window)
            one_more = replace(window, current=window.current + 1)  # as if one more were taken
            if shared_counts.fits(one_more, self.limit):  # what `hit` would let through
                return 0
            return self._wait(one_more, 1)
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            # A dry run of `hit`: the process never holds more than the limit (`configure`
            # forgets what it counted), so the oldest attempt is the one to wait for.
            return 0 if hits is None else self._wait_at(hits, 1, now)

    def _prune(self, now: float) -> int:
        """Forget keys with no attempt inside the window; every new handle or address would
        otherwise stay in memory for good. Only from the front, where the oldest newest attempt
        is, up to the first key still inside the window: the keys behind it were hit later, so
        each attempt costs the keys it forgets and one look more, never a pass over all of
        them. A key whose newest attempt was given back (`release`) may stay behind a live
        one a little longer; it is forgotten when the keys before it are. Returns how many
        keys were looked at."""
        looked = 0
        edge = now - self.window
        while self._hits:
            looked += 1
            key, hits = next(iter(self._hits.items()))
            if hits and hits[-1] > edge:
                break
            del self._hits[key]
        return looked

    def __len__(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
        if self._shared():
            shared_counts.clear(self.name)


class Counter:
    """Events per key over a sliding window, with no limit of its own: the caller reads the
    count its own way. Across replicas on PostgreSQL in `shared_counts` (two fixed windows,
    the `Window` that `add` and `read` return); else in this process, exactly, as a `Window`
    whose `current` is the count and whose `previous` is 0, so `fits`, `estimate()` and
    `current + previous` all read the same number. `edge_in`: in the process, an event exactly
    one window old still counts (the registration's dropped requests); else it has left."""

    def __init__(self, name: str, window_seconds: float, *, edge_in: bool = False) -> None:
        self.name = name  # the bucket the counts share across replicas
        self.window = window_seconds
        self.edge_in = edge_in
        # As `Limiter._hits`: in the order of each key's newest event, the oldest first.
        self._at: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, key: str, count: int = 1) -> shared_counts.Window:
        """Count `count` events now; the counts with them."""
        if shared_counts.active():
            return shared_counts.add(self.name, key, self.window, count)
        now = time.monotonic()
        with self._lock:
            while self._at:  # forget the keys whose newest event has left (`Limiter._prune`)
                first, events = next(iter(self._at.items()))
                if events and not self._gone(events[-1], now):
                    break
                del self._at[first]
            events = self._at.setdefault(key, deque())
            events.extend([now] * count)
            self._at.move_to_end(key)
            return self._counted(events, now)

    def read(self, key: str) -> shared_counts.Window:
        """The counts now, counting nothing."""
        if shared_counts.active():
            return shared_counts.read(self.name, key, self.window)
        now = time.monotonic()
        with self._lock:
            return self._counted(self._at.get(key, deque()), now)

    def clear(self, key: str) -> None:
        """Forget one key's events, here and across replicas."""
        with self._lock:
            self._at.pop(key, None)
        if shared_counts.active():
            shared_counts.clear(self.name, key)

    def reset(self) -> None:
        """Forget what this process counted (tests)."""
        with self._lock:
            self._at.clear()

    def _gone(self, at: float, now: float) -> bool:
        edge = now - self.window
        return at < edge if self.edge_in else at <= edge

    def _counted(self, events: deque[float], now: float) -> shared_counts.Window:
        while events and self._gone(events[0], now):
            events.popleft()
        length = shared_counts.ticks(self.window)
        return shared_counts.Window(len(events), 0, shared_counts.UNTIL_WINDOW, 0, length)


class Breaker:
    """Once tripped, shut for `shut_seconds`: across replicas on PostgreSQL, where a trip on
    one shuts all of them (`shared_counts.set_until`, epoch seconds), else in this process
    (the monotonic clock). What trips it, and how a caller rounds the seconds left into its
    `Retry-After`, are the caller's. A trip never shortens a shut that runs longer."""

    def __init__(self, name: str, shut_seconds: float) -> None:
        self.name = name  # the bucket of the "shut until" row across replicas
        self.shut_seconds = shut_seconds
        self._open_until = 0.0  # in the process: the monotonic moment it opens again
        self._lock = threading.Lock()

    def now(self) -> float:
        """The moment `trip` and `shut_for` take, on the clock of the counts in use."""
        return time.time() if shared_counts.active() else time.monotonic()

    def trip(self, at: float | None = None) -> None:
        """Shut from `at` (`now()` when None) for `shut_seconds`."""
        at = self.now() if at is None else at
        if shared_counts.active():
            shared_counts.set_until(self.name, "instance", at + self.shut_seconds)
            return
        with self._lock:
            self._open_until = max(self._open_until, at + self.shut_seconds)

    def shut_for(self, at: float | None = None) -> float:
        """The seconds it stays shut after `at` (`now()` when None); 0 or less when open."""
        at = self.now() if at is None else at
        if shared_counts.active():
            return shared_counts.until(self.name, "instance") - at
        with self._lock:
            return self._open_until - at

    def reset(self) -> None:
        """Open it in this process (tests)."""
        with self._lock:
            self._open_until = 0.0


class Attempt:
    """One attempt at a secret (a code, a password), counted before it is compared: checks
    running at the same time never get past the limit together. `rate_limited` when the
    limit is spent. Leaving gives the attempt back unless `wrong` kept it: a right secret, a
    check that compared none, or an error before the verdict is no wrong attempt."""

    def __init__(self, limiter: Limiter, key: str) -> None:
        self.limiter = limiter
        self.key = key
        wait, self._mark = limiter.place(key)
        if wait:
            raise rate_limited(wait)
        self._kept = False

    def wrong(self) -> None:
        self._kept = True

    def __enter__(self) -> Attempt:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if not self._kept:
            self.limiter.release(self.key, self._mark)
