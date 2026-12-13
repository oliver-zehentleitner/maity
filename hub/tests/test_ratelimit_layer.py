"""The counter and breaker layer of `ratelimit` (`Counter`, `Breaker`) in the process, and the
call sites on it: the registration breaker and its dropped count, the device-code breaker, the
wrong codes of a second-factor session. Each call site's refusal at its limit is pinned here
once more, as its route answers it."""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import ratelimit, registration, shared_counts
from maity_hub.auth import second_factor
from maity_hub.ratelimit import Breaker, Counter
from maity_hub.routes import device_codes as device_routes
from tests.conftest import ClientFactory


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The layer's clock, standing still until a test moves it; the counts in the process."""
    moment = [1000.0]
    clock = SimpleNamespace(monotonic=lambda: moment[0], time=lambda: moment[0])
    monkeypatch.setattr(ratelimit, "time", clock)
    monkeypatch.setattr(shared_counts, "active", lambda: False)
    return moment


@pytest.fixture
def fresh_breakers() -> Iterator[None]:
    registration.BREAKER.reset()
    device_routes.BREAKER.reset()
    yield
    registration.BREAKER.reset()
    device_routes.BREAKER.reset()


# --- Counter -------------------------------------------------------------------------------


def test_a_counter_counts_per_key_and_reads_without_counting(now: list[float]) -> None:
    counter = Counter("test.counter", 60)
    assert [counter.add("a").current for _ in range(3)] == [1, 2, 3]
    assert counter.add("b", 2).current == 2
    assert counter.read("a").current == 3 and counter.read("a").current == 3
    assert counter.read("nobody").current == 0
    window = counter.add("a")
    # One number, whichever way a caller reads it.
    assert window.current + window.previous == round(window.estimate()) == 4
    assert shared_counts.fits(window, 4) and not shared_counts.fits(window, 3)


def test_a_counter_forgets_what_left_the_window_and_the_edge_is_a_parameter(
    now: list[float],
) -> None:
    out, inside = Counter("test.out", 60), Counter("test.in", 60, edge_in=True)
    out.add("k")
    inside.add("k")
    now[0] += 30
    out.add("k")
    inside.add("k")
    now[0] += 30  # the first is exactly one window old
    assert out.read("k").current == 1  # left
    assert inside.read("k").current == 2  # still counts
    now[0] += 0.5
    assert inside.read("k").current == 1
    now[0] += 60
    assert out.read("k").current == inside.read("k").current == 0


def test_a_counter_forgets_idle_keys_and_clears_one(now: list[float]) -> None:
    counter = Counter("test.keys", 60)
    for i in range(100):
        counter.add(f"old-{i}")
    now[0] += 61
    counter.add("fresh")
    assert list(counter._at) == ["fresh"]
    counter.add("other")
    counter.clear("fresh")
    assert counter.read("fresh").current == 0 and counter.read("other").current == 1
    counter.reset()
    assert counter.read("other").current == 0


def test_a_counter_loses_no_count_when_threads_add_at_once(now: list[float]) -> None:
    counter = Counter("test.threads", 60)
    threads, each = 8, 500
    start = threading.Barrier(threads)

    def add() -> None:
        start.wait()
        for _ in range(each):
            counter.add("k")

    workers = [threading.Thread(target=add) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert counter.read("k").current == threads * each


# --- Breaker -------------------------------------------------------------------------------


def test_a_breaker_trips_holds_and_opens_again(now: list[float]) -> None:
    breaker = Breaker("test.breaker", 60)
    assert breaker.shut_for() <= 0
    breaker.trip()
    assert breaker.shut_for() == 60
    now[0] += 59.5
    assert breaker.shut_for() == 0.5
    now[0] += 0.5
    assert breaker.shut_for() == 0  # open again
    breaker.trip()
    breaker.trip(now[0] - 30)  # an earlier trip never shortens the shut
    assert breaker.shut_for() == 60
    assert breaker.shut_for(now[0] + 10) == 50  # at a moment the caller read
    breaker.reset()
    assert breaker.shut_for() <= 0


# --- the call sites --------------------------------------------------------------------------


def test_the_registration_breaker_refuses_the_request_that_goes_over(
    now: list[float], fresh_breakers: None
) -> None:
    """More than the limit trips it, the request that goes over included; whole seconds
    past the minute's end, so 61 at the trip; refused requests count."""
    breaker = registration.Breaker()
    assert [breaker.hit(3) for _ in range(5)] == [0, 0, 0, 61, 61]
    now[0] += 59.5
    assert breaker.hit(3) == 61  # still over: every request counts, the shut runs on
    now[0] += 61
    assert breaker.hit(3) == 0  # the minute without requests emptied the count


def test_the_second_factor_count_ends_a_session_at_five() -> None:
    second_factor._forget_wrong("session-a")
    assert [second_factor._count_wrong("session-a") for _ in range(5)] == [1, 2, 3, 4, 5]
    assert second_factor.WRONG_PER_SESSION == 5
    second_factor._forget_wrong("session-a")
    assert second_factor._count_wrong("session-a") == 1
    second_factor._forget_wrong("session-a")


def test_wrong_second_factor_codes_at_once_lose_no_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one change of behaviour: two wrong codes of one session at the same moment in one
    process both count (the count in the process had no lock; a switch between its read and
    its write lost one, and the session got more than five tries)."""
    monkeypatch.setattr(shared_counts, "active", lambda: False)
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads as often as possible: the race shows at once
    threads, each = 8, 2000
    start = threading.Barrier(threads)

    def wrong() -> None:
        start.wait()
        for _ in range(each):
            second_factor._count_wrong("session-race")

    second_factor._forget_wrong("session-race")
    try:
        workers = [threading.Thread(target=wrong) for _ in range(threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
    finally:
        sys.setswitchinterval(interval)
    assert second_factor._count_wrong("session-race") == threads * each + 1
    second_factor._forget_wrong("session-race")


def test_the_last_slot_of_the_registration_breaker_goes_to_one_request(
    now: list[float], fresh_breakers: None
) -> None:
    """In the process the count, the trip and the answer are one step: with one slot left, the
    request that took it passes even when the next one trips the breaker before the first has
    read the shut. The first is held between its count and its read until the second has
    answered, or for a second when the second cannot run meanwhile."""
    breaker = registration.Breaker()
    assert [breaker.hit(3) for _ in range(2)] == [0, 0]  # one slot left
    first_counted, second_done = threading.Event(), threading.Event()
    shut_for = breaker._shut.shut_for
    answers: dict[str, int] = {}

    def held(at: float | None = None) -> float:
        if threading.current_thread().name == "first":
            first_counted.set()
            second_done.wait(timeout=1)
        return shut_for(at)

    breaker._shut.shut_for = held  # type: ignore[method-assign]

    def first() -> None:
        answers["first"] = breaker.hit(3)

    def second() -> None:
        first_counted.wait(timeout=5)
        answers["second"] = breaker.hit(3)
        second_done.set()

    threads = [threading.Thread(target=first, name="first"), threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers == {"first": 0, "second": 61}


CALL_SITES: list[tuple[str, int, str]] = [
    # (call site, the attempts that pass, the Retry-After of the first refusal)
    ("registration", 3, "61"),
    ("device-codes", 60, "60"),
]


@pytest.mark.parametrize(("site", "passing", "retry_after"), CALL_SITES)
def test_each_call_site_refuses_at_its_limit_as_before(
    make_client: ClientFactory,
    migrated: Engine,
    now: list[float],
    fresh_breakers: None,
    site: str,
    passing: int,
    retry_after: str,
) -> None:
    from tests import test_device_codes, test_registration

    if site == "registration":  # a breaker of 3: the fourth request is refused itself
        client = test_registration.open_hub(make_client, migrated, MAITY_REGISTRATION_BREAKER="3")
        answers = [
            test_registration.register(client, f"r{n}@example.com") for n in range(passing + 1)
        ]
        assert [a.status_code for a in answers] == [202] * passing + [429]
    else:  # 60 wrong codes from 60 sources: each answered 403, the next redemption refused
        device_routes.WRONG_CODES.reset()
        answers = [
            test_device_codes.redeem(make_client(peer=f"192.0.2.{n + 1}"), "ZZZZ-ZZZZ")
            for n in range(passing)
        ]
        assert {a.json()["error"]["code"] for a in answers} == {"code_invalid"}
        answers.append(test_device_codes.redeem(make_client(peer="198.51.100.1"), "ZZZZ-ZZZZ"))
        device_routes.WRONG_CODES.reset()
    refused: Any = answers[-1]
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
    assert refused.json()["error"]["message"] == "too many attempts"
    assert refused.headers["Retry-After"] == retry_after
