"""The limiter, in the process and across replicas on PostgreSQL, and the scrypt slots."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub.auth import passwords
from maity_hub.errors import ApiError
from maity_hub.ratelimit import Limiter, refuse_if_full
from tests.conftest import process_limiters


def test_a_limit_counted_from_rows_waits_for_the_limit_th_newest_to_leave() -> None:
    """`refuse_if_full`, the one rule of a handle's renames, a project's name changes and an
    organisation's invitations: below the limit nothing, at it `rate_limited` until the
    `limit`-th newest leaves the window, in whole seconds past it and at least 1."""
    now = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    window = timedelta(hours=24)
    times = [now - timedelta(hours=h) for h in (20, 10, 5)]  # oldest first
    refuse_if_full(times, 4, window, now)  # three of four: nothing
    with pytest.raises(ApiError) as refused:
        refuse_if_full(times, 3, window, now)
    # The third newest is the oldest here, 20 hours ago: it leaves in 4 hours, plus one.
    assert (refused.value.status, refused.value.code) == (429, "rate_limited")
    assert refused.value.headers == {"Retry-After": str(4 * 3600 + 1)}
    with pytest.raises(ApiError) as refused:
        refuse_if_full(times, 2, window, now)  # the second newest, 10 hours ago
    assert refused.value.headers == {"Retry-After": str(14 * 3600 + 1)}
    with pytest.raises(ApiError) as refused:  # one past the window's end already: at least 1
        refuse_if_full([now - window - timedelta(seconds=5)], 1, window, now)
    assert refused.value.headers == {"Retry-After": "1"}


def test_the_limit_and_the_retry_after() -> None:
    limiter = Limiter(2, 60, name="test")
    assert limiter.hit("a") == 0
    assert limiter.hit("a") == 0
    assert limiter.hit("a") >= 1
    assert limiter.blocked("a") >= 1
    assert limiter.blocked("b") == 0
    assert len(limiter) == 1  # `blocked` records nothing


def test_stale_keys_are_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]

    class Clock:  # the limiter's own view of time, nobody else's
        @staticmethod
        def monotonic() -> float:
            return now[0]

    monkeypatch.setattr("maity_hub.ratelimit.time", Clock)
    limiter = Limiter(10, 60, name="test")
    for i in range(1100):
        limiter.hit(f"address-{i}")
    assert len(limiter) > 1024  # all inside the window: nothing to forget
    now[0] += 61
    limiter.hit("fresh")
    assert len(limiter) == 1


def test_a_hit_forgets_idle_keys_without_scanning_the_live_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]

    class Clock:
        @staticmethod
        def monotonic() -> float:
            return now[0]

    monkeypatch.setattr("maity_hub.ratelimit.time", Clock)
    limiter = Limiter(10, 60, name="test")
    looked: list[int] = []
    prune = limiter._prune

    def counted(at: float) -> int:
        looked.append(prune(at))
        return looked[-1]

    monkeypatch.setattr(limiter, "_prune", counted)
    for i in range(5000):
        limiter.hit(f"old-{i}")
    now[0] += 30
    for i in range(5000):
        limiter.hit(f"new-{i}")
    assert len(limiter) == 10_000  # all inside the window
    # Each hit looked at one key, the front one, which was still live: no pass over all.
    assert max(looked) == 1
    looked.clear()
    now[0] += 31  # the old keys are idle now, the new ones are not
    limiter.hit("fresh")
    assert looked == [5001]  # the 5000 idle keys and the first live one
    assert len(limiter) == 5001
    looked.clear()
    for i in range(100):
        limiter.hit(f"another-{i}")
    assert max(looked) == 1
    # A key hit again, while the others of its batch are still live, moves behind them: once
    # they are idle the front pass forgets them and stops at the live ones, not at it.
    now[0] += 20  # 1081: the new-* keys, hit at 1030, are still inside the window
    limiter.hit("new-0")
    now[0] += 11  # 1092: those hit only at 1030 are idle now
    limiter.hit("fresh-2")
    assert "new-0" in limiter._hits and "new-1" not in limiter._hits


def test_release_and_reset_keep_working_with_the_ordered_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [0.0]

    class Clock:
        @staticmethod
        def monotonic() -> float:
            return now[0]

    monkeypatch.setattr("maity_hub.ratelimit.time", Clock)
    limiter = Limiter(1, 10, name="test")
    wait, mark = limiter.place("a")
    assert wait == 0
    limiter.hit("b")
    limiter.release("a", mark)  # "a" holds no attempt now, ahead of "b"
    assert limiter.hit("a") == 0  # its place is free again
    now[0] = 11.0
    limiter.hit("c")
    assert len(limiter) == 1  # "b" and "a" left the window
    limiter.reset()
    assert len(limiter) == 0 and limiter.hit("c") == 0


def test_several_at_once_wait_for_room_for_all(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]

    class Clock:
        @staticmethod
        def monotonic() -> float:
            return now[0]

    monkeypatch.setattr("maity_hub.ratelimit.time", Clock)
    limiter = Limiter(3, 10, name="test")
    assert limiter.take("k", 1) == 0
    now[0] = 5.0
    assert limiter.take("k", 2) == 0
    now[0] = 6.0
    assert limiter.take("k", 1) == 4  # the hit at 0 leaves at 10
    assert limiter.take("k", 2) == 9  # two need the hit at 5 gone too: at 15
    with pytest.raises(ValueError):
        limiter.take("k", 4)  # never fits: no wait would be true
    now[0] = 15.0
    wait, mark = limiter.place("k", 2)
    assert wait == 0
    limiter.release("k", mark, 2)  # work that did not happen: both come back
    assert limiter.take("k", 3) == 0


def test_a_late_release_frees_no_later_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]

    class Clock:
        @staticmethod
        def monotonic() -> float:
            return now[0]

    monkeypatch.setattr("maity_hub.ratelimit.time", Clock)
    limiter = Limiter(2, 10, name="test")
    wait, mark = limiter.place("k")
    assert (wait, mark) == (0, 0.0)
    now[0] = 11.0  # the place has left the window
    assert limiter.hit("k") == 0
    assert limiter.hit("k") == 0
    limiter.release("k", mark)  # its own place only: gone already
    assert limiter.hit("k") >= 1
    # Inside the window the release frees exactly that place.
    wait, mark = limiter.place("j")
    limiter.hit("j")
    limiter.release("j", mark)
    assert limiter.hit("j") == 0
    wait, mark = limiter.place("j")  # full now: refused, nothing to release
    assert wait >= 1 and mark is None


# --- the window's edge: an exact fit passes, every excess is refused --------------------------

MINUTE = 60_000_000  # ticks (µs)
DAY = 86_400_000_000
START = datetime(2026, 12, 7, tzinfo=UTC)


def _window(current: int, previous: int, elapsed: int, length: int) -> Any:
    from maity_hub import shared_counts

    return shared_counts.Window(current, previous, START, elapsed, length)


class _Counts:
    """`shared_counts` in memory, frozen `elapsed` ticks into a window of `length` ticks whose
    previous one holds `previous`: what the database would answer, without one. By default 20 s
    into a minute after 60, where 1 - 20/60 is a hair over 2/3 in binary: a float compare put 20
    more at 60.00000000000001 of 60, which fit exactly."""

    def __init__(self, previous: int = 60, elapsed: int = 20_000_000, length: int = MINUTE) -> None:
        self.current = 0
        self.previous = previous
        self.elapsed = elapsed
        self.length = length
        self.shut_until = 0.0

    def window(self) -> Any:
        return _window(self.current, self.previous, self.elapsed, self.length)

    def add(self, bucket: str, key: str, seconds: float, count: int = 1) -> Any:
        self.current += count
        return self.window()

    def subtract(self, bucket: str, key: str, start: datetime, count: int) -> None:
        self.current -= count

    def read(self, bucket: str, key: str, seconds: float) -> Any:
        return self.window()

    def set_until(self, bucket: str, key: str, until_epoch: float) -> None:
        self.shut_until = max(self.shut_until, until_epoch)

    def until(self, bucket: str, key: str) -> float:
        return self.shut_until


@pytest.fixture
def edge(monkeypatch: pytest.MonkeyPatch) -> _Counts:
    from maity_hub import shared_counts

    counts = _Counts()
    monkeypatch.setattr(shared_counts, "active", lambda: True)
    for name in ("add", "subtract", "read", "set_until", "until"):
        monkeypatch.setattr(shared_counts, name, getattr(counts, name))
    return counts


def test_the_shared_rule_lets_an_exact_fit_through_at_any_moment() -> None:
    from maity_hub import shared_counts

    exact = _window(20, 60, 20_000_000, MINUTE)
    assert exact.estimate() > 60  # the float's last digit
    assert shared_counts.fits(exact, 60)
    assert not shared_counts.fits(_window(21, 60, 20_000_000, MINUTE), 60)
    # On a day too: 3 before, two thirds in, 1 of them still weighs, so 2 more fit 3 exactly.
    assert shared_counts.fits(_window(2, 3, DAY * 2 // 3, DAY), 3)
    assert not shared_counts.fits(_window(3, 3, DAY * 2 // 3, DAY), 3)


def test_the_shared_rule_refuses_an_excess_however_small() -> None:
    """The review's witness: a limit of 1 on a day (`single_use`'s), 1 now and 1 before, one
    tick before the window ends. The estimate is (D + 1) / D, over 1 by 1/D, about 1.2e-11; a
    float band of 1e-9 let it through."""
    from maity_hub import shared_counts

    assert not shared_counts.fits(_window(1, 1, DAY - 1, DAY), 1)
    assert shared_counts.fits(_window(1, 0, DAY - 1, DAY), 1)  # nothing before: it fits
    assert not shared_counts.fits(_window(1, 1, MINUTE - 1, MINUTE), 1)  # and on a minute


def test_a_shared_limit_refuses_an_excess_on_a_long_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """A day-long limit over `EXACT_UP_TO`: 1 before, 29 now, one tick before the day ends. The
    30th makes 30 + 1/D of 30, refused by `hit` and `blocked` alike; the 29th fit."""
    from maity_hub import shared_counts

    counts = _Counts(previous=1, elapsed=DAY - 1, length=DAY)
    monkeypatch.setattr(shared_counts, "active", lambda: True)
    for name in ("add", "subtract", "read"):
        monkeypatch.setattr(shared_counts, name, getattr(counts, name))
    limiter = Limiter(30, 86400, name="test.edge.day")
    assert not limiter.exact
    for n in range(29):
        assert limiter.hit("ada") == 0, n
    assert limiter.blocked("ada") > 0
    assert limiter.hit("ada") > 0
    assert counts.current == 29  # the refusal was given back


def test_a_shared_limit_lets_through_what_fits_exactly_at_the_edge(edge: _Counts) -> None:
    limiter = Limiter(60, 60, name="test.edge")  # over `EXACT_UP_TO`: the estimate
    for n in range(20):
        assert limiter.blocked("ada") == 0, n
        assert limiter.hit("ada") == 0, n
    assert limiter.blocked("ada") > 0
    assert limiter.hit("ada") > 0
    assert edge.current == 20  # the refusal was given back


def test_the_registration_breaker_does_not_trip_on_an_exact_fit(edge: _Counts) -> None:
    from maity_hub import registration

    breaker = registration.Breaker()
    assert [breaker.hit(60) for _ in range(20)] == [0] * 20
    assert edge.shut_until == 0.0
    assert breaker.hit(60) > 0  # the 21st is over: shut for a minute


def test_at_most_four_scrypt_derivations_run_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    running = 0
    peak = 0
    lock = threading.Lock()
    real = hashlib.scrypt

    def counting(password: bytes, **kwargs: Any) -> bytes:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        try:
            time.sleep(0.02)
            return real(password, **kwargs)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(hashlib, "scrypt", counting)
    threads = [
        threading.Thread(target=passwords.verify_password, args=("x", passwords.DUMMY_HASH))
        for _ in range(12)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak == passwords.CONCURRENT


# --- across replicas, on PostgreSQL (hub/context/replicas.md 2bd65fec) ----------------------


@pytest.fixture
def shared(migrated: Engine) -> Iterator[None]:
    """The counts in the database, as `create_app` configures them on PostgreSQL."""
    from maity_hub import shared_counts

    if migrated.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB keep the counts in the process")
    shared_counts.configure(migrated)
    yield
    shared_counts.configure(None)


def test_a_limit_counts_every_replicas_attempts(shared: None) -> None:
    first, second = Limiter(2, 60, name="test.shared"), Limiter(2, 60, name="test.shared")
    assert first.hit("ada") == 0 and second.hit("ada") == 0  # two replicas, one count
    assert first.hit("ada") > 0 and second.hit("ada") > 0  # the limit holds across both
    assert first.blocked("ada") > 0 and second.hit("bob") == 0  # per key, as before
    assert len(first) == 0  # nothing is kept in the process


def test_what_a_replica_gives_back_frees_the_place_for_every_replica(shared: None) -> None:
    first, second = Limiter(1, 60, name="test.back"), Limiter(1, 60, name="test.back")
    wait, mark = first.place("ada")
    assert wait == 0 and second.hit("ada") > 0
    first.release("ada", mark)
    wait, mark = second.place("ada")
    assert wait == 0
    second.release("ada", mark)
    assert first.hit("ada") == 0
    first.reset()
    assert second.blocked("ada") == 0  # a reset clears the bucket for everyone


def test_a_breaker_tripped_on_one_replica_shuts_every_replica(shared: None) -> None:
    from maity_hub import registration

    one, other = registration.Breaker(), registration.Breaker()
    assert one.hit(2) == 0 and other.hit(2) == 0
    assert one.hit(2) > 0  # the third request of the minute, across both
    assert other.hit(1000) > 0  # shut for every replica, whatever its own count says
    dropped = registration.Dropped(), registration.Dropped()
    dropped[0].add()
    dropped[1].add()
    assert dropped[0].last_hour() == dropped[1].last_hour() == 2  # the instance's sum


def _frozen_shared_clock(monkeypatch: pytest.MonkeyPatch, start: datetime) -> list[datetime]:
    from maity_hub import shared_counts

    now = [start]
    monkeypatch.setattr(shared_counts, "_now", lambda: now[0])
    return now


def test_a_release_returns_to_the_window_it_was_counted_in(
    shared: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """c47w at #822: what a take counted in one window is given back there, not to the
    window that is current when the work fails."""
    from maity_hub import shared_counts

    now = _frozen_shared_clock(monkeypatch, datetime(2026, 10, 31, 0, 0, 50, tzinfo=UTC))
    limiter = Limiter(30, 60, name="test.release")  # over `EXACT_UP_TO`: the estimate
    wait, mark = limiter.place("ada", 2)  # in the window from 0:00
    assert wait == 0
    now[0] += timedelta(seconds=20)  # 0:01:10, the next window
    assert limiter.take("ada", 1) == 0
    limiter.release("ada", mark, 2)
    window = shared_counts.read("test.release", "ada", 60)
    assert (window.current, window.previous) == (1, 0)  # the new window keeps its take


def test_blocked_answers_as_hit_would_with_a_weighted_previous_window(
    shared: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """n3yv at #822: 29 now and 1 before, halfway: 29.5 counted, so one more (30.5) is over a
    limit of 30, and `blocked` says so as `hit` would."""
    now = _frozen_shared_clock(monkeypatch, datetime(2026, 10, 31, 0, 0, 0, tzinfo=UTC))
    limiter = Limiter(30, 60, name="test.blocked")  # over `EXACT_UP_TO`: the estimate
    assert limiter.hit("ada") == 0  # the previous window
    now[0] += timedelta(seconds=90)  # halfway through the next one
    for _ in range(29):
        assert limiter.hit("ada") == 0
    assert limiter.blocked("ada") > 0


def test_an_exact_fit_at_the_edge_passes_across_replicas(
    shared: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """60 in one minute, then 20 s into the next 20 more fit a limit of 60 exactly, and the
    21st does not (`_Counts`, in the database)."""
    now = _frozen_shared_clock(monkeypatch, datetime(2026, 12, 7, 0, 0, 30, tzinfo=UTC))
    limiter = Limiter(60, 60, name="test.edge.shared")  # over `EXACT_UP_TO`: the estimate
    for n in range(60):
        assert limiter.hit("ada") == 0, n
    now[0] = datetime(2026, 12, 7, 0, 1, 20, tzinfo=UTC)
    for n in range(20):
        assert limiter.hit("ada") == 0, n
    assert limiter.blocked("ada") > 0 and limiter.hit("ada") > 0


def test_a_small_limit_counts_every_attempt_exactly_across_replicas(
    shared: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#822's CI: once in ten minutes waited up to twenty with the two-window estimate. A
    small limit keeps a row per attempt and answers as the process does."""
    from maity_hub import shared_counts

    now = [datetime(2026, 10, 31, 0, 9, 50, tzinfo=UTC)]  # late in a fixed window
    monkeypatch.setattr(shared_counts, "_now", lambda: now[0])
    first, second = Limiter(1, 600, name="test.once"), Limiter(1, 600, name="test.once")
    assert first.exact and first.hit("ada") == 0
    assert second.hit("ada") == 600  # the other replica, at once: a whole window
    now[0] += timedelta(seconds=250)  # past the fixed window's end: nothing changes
    assert first.blocked("ada") == 350 and second.hit("ada") == 350
    assert shared_counts.log_read("test.once", "ada", 600).total == 1  # refusals write nothing
    now[0] += timedelta(seconds=350)
    assert second.hit("ada") == 0  # exactly ten minutes after the first


def test_a_large_limit_asked_exact_counts_every_attempt_across_replicas(
    shared: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bound stated for any window (the mails to one address, §2.6.4) holds across replicas
    only with a row per attempt: the two-window estimate lets a burst at a window's end pass."""
    from maity_hub import shared_counts

    now = [datetime(2026, 11, 17, 0, 9, 50, tzinfo=UTC)]  # late in a fixed window
    monkeypatch.setattr(shared_counts, "_now", lambda: now[0])
    first = Limiter(30, 600, name="test.exact", exact=True)
    second = Limiter(30, 600, name="test.exact", exact=True)
    assert first.exact and not Limiter(30, 600, name="test.estimate").exact
    for n in range(30):
        assert (first if n % 2 else second).hit("ada") == 0
    now[0] += timedelta(seconds=20)  # the next fixed window: the estimate would weigh these
    assert first.hit("ada") > 0 and second.hit("ada") > 0
    first.configure(30, 600)  # the settings' configure keeps it exact
    assert first.exact
    assert shared_counts.log_read("test.exact", "ada", 600).total == 30


def test_an_exact_limit_gives_back_exactly_what_was_taken(shared: None) -> None:
    limiter = Limiter(3, 60, name="test.exact.back")
    wait, one = limiter.place("ada")
    assert wait == 0
    wait, two = limiter.place("ada", 2)
    assert wait == 0 and limiter.hit("ada") > 0
    limiter.release("ada", one)  # the first place's own row
    limiter.release("ada", two, 1)  # one of the two placed together
    assert limiter.take("ada", 2) == 0
    assert limiter.hit("ada") > 0


def test_the_suite_finds_the_limiters_one_attribute_down() -> None:
    """The conftest resets every limiter it finds between tests (tsk-knmx8yw3s1xa): the sign-in
    link's and the password reset's limits sit in a `RequestLimits` of three, and are found too."""
    from maity_hub.routes import email_sign_in, mail_settings, password_reset

    found = {id(limiter) for limiter in process_limiters()}
    for limits in (email_sign_in.LIMITS, password_reset.LIMITS):
        for limiter in (limits.by_source, limits.pair_quarter, limits.pair_day):
            assert id(limiter) in found, limiter.name
    assert id(mail_settings.test_limiter) in found


def test_a_moment_given_to_place_is_refused_but_for_a_limit_of_one() -> None:
    # `place(at=)` holds only where a later attempt refuses an earlier moment anyway.
    wide, one = Limiter(3, 60, name="test.at.wide"), Limiter(1, 60, name="test.at.one")
    _, mark = wide.place("k")
    with pytest.raises(ValueError, match="limit of 1"):
        wide.place("j", at=mark)
    with pytest.raises(ValueError, match="this process recorded"):
        one.place("k", at=datetime.now(UTC))
    assert one.place("k", at=mark) == (0, mark)
    assert one.place("k", at=mark)[0] > 0


def test_a_shared_moment_given_to_place_needs_an_exact_limit_and_a_time(shared: None) -> None:
    one = Limiter(1, 60, name="test.at.shared")
    with pytest.raises(ValueError, match="exact limit and a recorded moment"):
        one.place("k", at=1.0)
    _, mark = Limiter(1, 60, name="test.at.source").place("k")
    assert one.place("k", at=mark) == (0, mark)
