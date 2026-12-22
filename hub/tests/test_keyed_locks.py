"""A lock per key, counted by its callers (`keyed_locks`, card tsk-984ce6mqbn3r): the callers
of one key share one lock, and the last one out drops it, whichever way it leaves."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest

from maity_hub.keyed_locks import KeyedLocks


class _Signalled:
    """A `threading.Lock` that tells, before each `acquire` waits, how many were asked: a test
    steps in once a second call is about to wait, with no sleep in between."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.asked = 0
        self.second = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        self.asked += 1
        if self.asked == 2:
            self.second.set()
        return self.lock.acquire(blocking, timeout)

    def release(self) -> None:
        self.lock.release()


class _Refusing:
    """A lock whose `acquire` raises."""

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        raise RuntimeError("acquire")

    def release(self) -> None:
        raise AssertionError("released what was never got")


def test_two_callers_share_one_lock_and_the_last_one_out_drops_it() -> None:
    keyed: KeyedLocks[str, threading.Lock] = KeyedLocks()
    with keyed.hold("k") as mine:
        assert mine
        lock = keyed._held["k"].lock
        assert lock.locked()
        with keyed.hold("k", blocking=False) as second:  # taken: the same lock, not a new one
            assert not second
            assert keyed._held["k"].lock is lock and keyed._held["k"].users == 2
        assert "k" in keyed and lock.locked(), "the first caller still holds it"
    assert "k" not in keyed and len(keyed) == 0 and not lock.locked()


def test_a_timeout_yields_false_releases_nothing_and_drops_the_key() -> None:
    taken = threading.Lock()
    taken.acquire()  # held by no caller of the map: a timeout is all a call can get
    keyed: KeyedLocks[str, threading.Lock] = KeyedLocks(lambda: taken)
    began = time.monotonic()
    with keyed.hold("k", timeout=0.05) as mine:
        assert not mine
        assert "k" in keyed
    assert time.monotonic() - began >= 0.05
    assert taken.locked(), "a call that did not get the lock releases nothing"
    assert "k" not in keyed


def test_not_blocking_on_a_held_key_yields_false() -> None:
    keyed: KeyedLocks[str, threading.Lock] = KeyedLocks()
    with keyed.hold("k") as mine:
        assert mine
        with keyed.hold("k", blocking=False) as again:
            assert not again
        with keyed.hold("other", blocking=False) as other:  # another key: its own lock
            assert other
    assert list(keyed) == []


def test_an_exception_inside_releases_and_drops_the_key() -> None:
    keyed: KeyedLocks[str, threading.Lock] = KeyedLocks()
    with pytest.raises(RuntimeError), keyed.hold("k") as mine:
        assert mine
        lock = keyed._held["k"].lock
        raise RuntimeError("inside")
    assert not lock.locked() and "k" not in keyed


def test_a_semaphore_lets_n_in_and_the_last_one_out_drops_it() -> None:
    keyed: KeyedLocks[str, threading.BoundedSemaphore] = KeyedLocks(
        lambda: threading.BoundedSemaphore(2)
    )
    with keyed.hold("k") as first, keyed.hold("k", timeout=0.05) as second:
        assert first and second
        with keyed.hold("k", timeout=0.05) as third:
            assert not third, "two at once, no more"
        assert keyed._held["k"].users == 2
    assert "k" not in keyed
    with keyed.hold("k", blocking=False) as fresh:  # made afresh: both permits free again
        assert fresh


def test_a_waiting_caller_keeps_the_key_and_gets_the_same_lock() -> None:
    """The holder leaves while another call waits: the waiter, counted before it waited, keeps
    the entry, so it gets the lock the holder held, not a new one made after a drop."""
    keyed: KeyedLocks[str, _Signalled] = KeyedLocks(_Signalled)
    seen: list[object] = []

    def wait() -> None:
        with keyed.hold("k", timeout=5) as mine:
            assert mine
            entry = keyed._held.get("k")
            seen.append(entry.lock if entry is not None else None)

    with keyed.hold("k") as mine:
        assert mine
        lock = keyed._held["k"].lock
        waiter = threading.Thread(target=wait)
        waiter.start()
        assert lock.second.wait(5), "the waiter asks for the lock"
        # counted before it asked: one entry, one lock, two callers
        assert keyed._held["k"].lock is lock and keyed._held["k"].users == 2
    waiter.join(timeout=10)
    assert not waiter.is_alive()
    assert seen == [lock], "the waiter got the lock the holder left, not a new one"
    assert "k" not in keyed


def test_an_acquire_that_raises_counts_back_down() -> None:
    keyed: KeyedLocks[str, _Refusing] = KeyedLocks(_Refusing)
    ways: list[Callable[[], AbstractContextManager[bool]]] = [
        lambda: keyed.hold("k"),
        lambda: keyed.hold("k", timeout=0.05),
        lambda: keyed.hold("k", blocking=False),
    ]
    for way in ways:
        with pytest.raises(RuntimeError, match="acquire"), way():
            raise AssertionError("entered without the lock")
        assert "k" not in keyed and len(keyed) == 0


def test_a_stale_exit_after_clear_leaves_the_new_entry() -> None:
    """A call still out when `clear` forgot its key: a later call makes a new entry, and the
    stale call's exit leaves that entry alone (the identity check on the last exit). Without
    the check, the stale exit deletes the new caller's entry and this test fails. The check
    guards the map only: across `clear` the old and the new holder hold the key at once."""
    keyed: KeyedLocks[str, threading.Lock] = KeyedLocks()
    stale = keyed.hold("k")
    assert stale.__enter__()
    old = keyed._held["k"]
    keyed.clear()
    assert "k" not in keyed
    later = keyed.hold("k")
    assert later.__enter__(), "a new lock: the forgotten one is still held"
    new = keyed._held["k"]
    assert new is not old
    assert old.lock.locked() and new.lock.locked(), "two holders of one key: no exclusion"
    stale.__exit__(None, None, None)
    assert keyed._held.get("k") is new, "the stale exit removed the new entry"
    assert not old.lock.locked()
    later.__exit__(None, None, None)
    assert "k" not in keyed
