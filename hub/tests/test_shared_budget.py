"""The forge's budget across replicas on PostgreSQL (hub/context/replicas.md 83da2bfa). Clearing
`forge._budgets` is what another process looks like: it knows only what the row says."""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import forge, shared_budget
from maity_hub import tables as t

SOURCE = "s" * 64
HOUR = 3600


def headers(remaining: int, reset: float, limit: int = 5000) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(int(reset)),
    }


@pytest.fixture
def shared(migrated: Engine) -> Iterator[Engine]:
    if migrated.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL runs replicas")
    forge._budgets.clear()
    shared_budget.configure(migrated)
    yield migrated
    shared_budget.configure(None)
    forge._budgets.clear()


def _row(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.forge_budget)).one()


def _other_pod_starts() -> None:
    forge._budgets.clear()


def test_every_other_database_keeps_the_budget_in_the_process(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL shares it")
    shared_budget.configure(migrated)
    forge._budgets.clear()
    forge._note(SOURCE, headers(100, time.time() + HOUR), spent=False)
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_budget)).all() == []
    forge._budgets.clear()


def test_another_pod_stops_at_the_reserve_this_one_reached(shared: Engine) -> None:
    reset = time.time() + HOUR
    forge._note(SOURCE, headers(100, reset), spent=False)  # under 5 % of 5000
    _other_pod_starts()
    held = forge._take(SOURCE)
    assert held is not None and abs(held.timestamp() - int(reset)) < 1


def test_another_pods_read_counts_what_this_one_spent(shared: Engine) -> None:
    """Just above the reserve here; one read later it is under it."""
    reset = time.time() + HOUR
    forge._note(SOURCE, headers(251, reset), spent=False)
    _other_pod_starts()
    assert forge._take(SOURCE) is None
    assert forge._budgets[SOURCE].remaining == 251
    assert forge._take(SOURCE) is not None  # one in flight: 250 - 1 under the 250 kept


def test_a_hold_reaches_retry_at_on_another_pod(shared: Engine) -> None:
    token_source = forge.source_of("a token")
    forge._note(token_source, {"Retry-After": "120"}, spent=True)
    _other_pod_starts()
    held = forge.retry_at("a token")
    assert held is not None and 110 < held.timestamp() - time.time() <= 121


def test_within_a_window_the_lowest_remaining_counts_in_any_order(shared: Engine) -> None:
    reset = time.time() + HOUR
    forge._note(SOURCE, headers(4000, reset), spent=False)
    _other_pod_starts()
    forge._note(SOURCE, headers(4500, reset), spent=False)
    assert _row(shared).remaining == 4000


def test_a_later_window_replaces_and_an_earlier_changes_nothing(shared: Engine) -> None:
    now = time.time()
    forge._note(SOURCE, headers(4000, now + HOUR), spent=False)
    _other_pod_starts()
    forge._note(SOURCE, headers(4900, now + 2 * HOUR), spent=False)
    assert _row(shared).remaining == 4900
    _other_pod_starts()
    forge._note(SOURCE, headers(10, now + HOUR), spent=False)
    row = _row(shared)
    assert row.remaining == 4900 and row.reset == int(now + 2 * HOUR)


def test_a_new_window_opens_again_on_every_pod(shared: Engine) -> None:
    """A spent window's row says nothing any more once its reset has passed."""
    past = time.time() - 1
    forge._note(SOURCE, headers(100, past), spent=False)
    with shared.begin() as conn:
        conn.execute(update(t.forge_budget).values(until=past))
    _other_pod_starts()
    assert forge._take(SOURCE) is None


def test_a_database_that_does_not_answer_costs_the_sharing_not_the_read(
    shared: Engine,
) -> None:
    with mock.patch.object(shared, "begin", side_effect=OSError("gone")):
        assert forge._take(SOURCE) is None
        forge._note(SOURCE, headers(100, time.time() + HOUR), spent=False)
    assert forge._budgets[SOURCE].remaining == 100  # the process still knows


def test_old_sources_go(shared: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    forge._note(SOURCE, headers(4000, time.time() + HOUR), spent=False)
    with shared.begin() as conn:
        conn.execute(
            update(t.forge_budget).values(seen_at=_row(shared).seen_at - shared_budget.KEPT * 2)
        )
    monkeypatch.setattr(shared_budget, "SWEEP_EVERY", 1)
    other = "o" * 64
    forge._note(other, headers(4000, time.time() + HOUR), spent=False)
    assert [_row(shared).source] == [other]


def test_a_later_window_without_a_remaining_takes_it_as_the_row_does() -> None:
    budget = forge._Budget(remaining=7, reset=100.0)
    forge._merge(budget, SimpleNamespace(until=0.0, limit=None, remaining=None, reset=200.0))
    assert (budget.remaining, budget.reset) == (None, 200.0)


@pytest.mark.parametrize("local", [4000, None])
def test_a_warm_window_keeps_its_count_when_it_merges_a_legacy_count_without_a_window(
    local: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A count an older version left in the shared row without a window says nothing of the
    window this process holds; the hold that row carries still counts."""
    now = float(int(time.time()))
    monkeypatch.setattr(time, "time", lambda: now)
    reset = now + HOUR
    legacy = SimpleNamespace(until=0.0, limit=5000, remaining=0, reset=None)
    budget = forge._Budget(limit=5000, remaining=local, reset=reset)
    forge._merge(budget, legacy, now)
    assert (budget.remaining, budget.reset, budget.until) == (local, reset, 0.0)

    monkeypatch.setattr(forge, "_budgets", {})
    monkeypatch.setattr(shared_budget, "read", lambda source: legacy)
    forge._budgets[SOURCE] = forge._Budget(limit=5000, remaining=local, reset=reset)
    assert forge._take(SOURCE) is None
    assert (forge._budgets[SOURCE].remaining, forge._budgets[SOURCE].reset) == (local, reset)

    legacy.until = now + 30
    held = forge._take(SOURCE)
    assert held is not None and held.timestamp() == now + 30
    assert (forge._budgets[SOURCE].remaining, forge._budgets[SOURCE].reset) == (local, reset)


# --- a count is what the column holds, and a poisoned row is healed (`forge._shared`) -----------


def test_the_largest_integer_is_stored_and_the_next_is_not_stored(shared: Engine) -> None:
    reset = time.time() + HOUR
    forge._note(SOURCE, headers(2**31 - 1, reset, limit=2**31 - 1), spent=False)
    row = _row(shared)
    assert (row.limit, row.remaining) == (2**31 - 1, 2**31 - 1)
    other = "o" * 64
    forge._note(other, headers(2**31, reset, limit=2**31), spent=True)  # no count: but the hold
    with shared.connect() as conn:
        stored = conn.execute(select(t.forge_budget).where(t.forge_budget.c.source == other)).one()
    assert (stored.limit, stored.remaining) == (None, None) and stored.until > time.time()


@pytest.mark.parametrize("poison", [1e18, float("inf"), float("nan")])
def test_a_poisoned_row_is_rewritten_once_and_its_hold_lapses(
    shared: Engine, poison: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge._note(SOURCE, headers(4000, time.time() + HOUR), spent=False)
    with shared.begin() as conn:
        conn.execute(update(t.forge_budget).values(until=poison, reset=1e18, remaining=7))
    _other_pod_starts()
    held = forge._take(SOURCE)
    now = time.time()
    row = _row(shared)
    if poison != poison:
        assert held is None and row.until == 0.0  # not a time: no hold
    else:
        assert held is not None and abs(held.timestamp() - (now + forge.WAIT_UNKNOWN)) < 5
        assert abs(row.until - (now + forge.WAIT_UNKNOWN)) < 5
    assert row.reset is None and row.remaining is None and row.limit == 5000
    until = row.until
    for _ in range(3):  # every pod reads the same time: nothing renews it
        _other_pod_starts()
        again = forge._take(SOURCE)
        assert (again is None) == (held is None)
        assert _row(shared).until == until
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + forge.WAIT_UNKNOWN + 10)
    _other_pod_starts()
    assert forge._take(SOURCE) is None, "a retry is possible after one interval"
    assert forge.source_retry_at(SOURCE) is None


def test_a_poisoned_row_that_is_only_read_by_retry_at_is_healed_too(shared: Engine) -> None:
    forge._note(SOURCE, headers(4000, time.time() + HOUR), spent=False)
    with shared.begin() as conn:
        conn.execute(update(t.forge_budget).values(until=1e18))
    _other_pod_starts()
    retry = forge.source_retry_at(SOURCE)
    assert retry is not None and retry.timestamp() - time.time() < forge.WAIT_UNKNOWN + 5
    assert _row(shared).until < time.time() + forge.WAIT_UNKNOWN + 5


def test_a_healthy_row_is_not_touched_by_a_read(shared: Engine) -> None:
    reset = time.time() + HOUR
    forge._note(SOURCE, headers(4000, reset), spent=False)
    before = _row(shared)
    _other_pod_starts()
    assert forge._take(SOURCE) is None
    assert _row(shared) == before


@pytest.mark.parametrize("poison", [1e18, float("inf"), float("nan")])
def test_a_write_does_not_keep_a_stored_time_that_is_no_time(shared: Engine, poison: float) -> None:
    """PostgreSQL's greatest keeps a NaN, which is above every number: a later write of the
    row would keep the poisoned hold. It gives way to what is written."""
    forge._note(SOURCE, headers(4000, time.time() + HOUR), spent=False)
    with shared.begin() as conn:
        conn.execute(update(t.forge_budget).values(until=poison, reset=poison))
    _other_pod_starts()
    shared_budget.write(SOURCE, 5000, 4000, time.time() + HOUR, 0.0)
    row = _row(shared)
    assert row.until == 0.0
    assert row.reset is not None and abs(row.reset - (time.time() + HOUR)) < 5


@pytest.mark.parametrize("poison", [1e18, float("inf"), float("nan")])
@pytest.mark.parametrize("window", [True, False])
@pytest.mark.parametrize("write_first", [True, False])
def test_a_write_and_the_repair_of_a_poisoned_window_leave_the_same_row_in_either_order(
    shared: Engine, poison: float, window: bool, write_first: bool
) -> None:
    """The count goes with its window: a stored count whose window is no window is not the
    write's to keep (it was 0 for a write first, and 4000 for the repair first)."""
    forge._note(SOURCE, headers(4000, time.time() + HOUR), spent=False)
    with shared.begin() as conn:
        conn.execute(update(t.forge_budget).values(until=poison, reset=poison, remaining=0))
    reset = time.time() + HOUR if window else None
    now = time.time()
    write = lambda: shared_budget.write(SOURCE, 5000, 4000, reset, 0.0)  # noqa: E731
    repair = lambda: shared_budget.repair(  # noqa: E731
        SOURCE, now + forge.HOLD_MAX, now + forge.WAIT_UNKNOWN
    )
    for step in (write, repair) if write_first else (repair, write):
        step()
    row = _row(shared)
    counted = 4000 if window else None  # a count no window bounds says nothing
    assert row.remaining == counted
    assert (row.reset is None) == (not window)
    if window:
        assert abs(row.reset - reset) < 1
    _other_pod_starts()
    # the count is the same; only the repair's own hold (the one interval it makes of an
    # until that is no time) is there when it came first
    assert (forge._take(SOURCE) is None) == write_first
    assert _row(shared).remaining == counted


def test_a_count_without_a_window_is_not_shared_and_holds_another_pod_once(
    shared: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A spent count whose answer names no usable window is the one hold of WAIT_UNKNOWN on
    every pod, and no count in the row that holds again after it."""
    forge._note(SOURCE, {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "0"}, spent=False)
    row = _row(shared)
    assert (row.remaining, row.reset) == (None, None) and row.until > time.time()
    _other_pod_starts()
    assert forge._take(SOURCE) is not None
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + forge.WAIT_UNKNOWN + 10)
    _other_pod_starts()
    assert forge._take(SOURCE) is None


def test_a_row_an_older_version_left_with_a_count_and_no_window_holds_nothing_after_its_hold(
    shared: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    shared_budget.write(SOURCE, 5000, 0, None, now + 30)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + forge.WAIT_UNKNOWN + 10)
    assert forge._take(SOURCE) is None
    forge._note(SOURCE, {}, spent=False)
    assert _row(shared).remaining is None


@pytest.mark.parametrize("stored", [4000, None])
@pytest.mark.parametrize("written", [0, 3000, 4500, None])
def test_a_write_without_a_window_keeps_the_count_of_the_stored_window(
    shared: Engine, stored: int | None, written: int | None
) -> None:
    """A direct write that names no window changes no count of the window the row has, and its
    hold still reaches the row."""
    now = float(int(time.time()))
    reset = now + HOUR
    shared_budget.write(SOURCE, 5000, stored, reset, 0.0)
    shared_budget.write(SOURCE, 5000, written, None, now + 30)
    row = _row(shared)
    assert (row.remaining, row.reset, row.until) == (stored, reset, now + 30)
