"""A lock per key, counted by its callers (card tsk-984ce6mqbn3r).

A key's lock (a `threading.Lock`, or a `threading.BoundedSemaphore` for n at once) is made
by the first call that asks for it and dropped by the last one out: every call that holds
it or waits for it is counted, before it waits, so the callers of one key share one lock and
an exit never leaves one behind. One map of them per use: the named repositories' locks
(`ktw_reads.ForeignCache`), a project's read permits and the one read of a file
(`ktw_reads._permits`, `ktw_reads._one_read`). The members' cache (`ktw.Cache`) and the
images' flights (`images._flight`) keep their own: hub/context/keep-the-why.md.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol, overload


class Lock(Protocol):
    """What a key's lock offers: `threading.Lock` and `threading.BoundedSemaphore` alike."""

    def acquire(self, blocking: bool = ..., timeout: float = ...) -> bool: ...

    def release(self) -> None: ...


@dataclass
class _Held[L: Lock]:
    lock: L
    users: int = 0  # the calls holding it or waiting for it


class KeyedLocks[K: Hashable, L: Lock]:
    """A lock per key, made on first use and dropped when its last caller leaves.

    `hold` counts the call under a private guard, then waits for the key's lock outside it:
    the guard is only ever held for the map itself, never while a key's lock is acquired.
    A call that waits keeps the key alive, so the call it waits for, on leaving, does not
    drop the lock it is about to get. A count back down follows every way out: the lock
    got, a timeout, `blocking=False` finding it taken, or `acquire` raising.

    `clear` forgets every key at once, for the tests' reset: no caller outside them. A call
    still out with a forgotten key's lock leaves the new entry for that key alone on its
    exit, and that is all: across a `clear`, the old lock's holder and a new lock's holder
    of the same key may hold at once."""

    @overload
    def __init__(self: KeyedLocks[K, threading.Lock]) -> None: ...

    @overload
    def __init__(self, factory: Callable[[], L]) -> None: ...

    def __init__(self, factory: Callable[[], Any] = threading.Lock) -> None:
        self._factory = factory
        self._held: dict[K, _Held[L]] = {}
        self._guard = threading.Lock()

    @contextmanager
    def hold(
        self,
        key: K,
        timeout: float | None = None,
        *,
        blocking: bool = True,
        left: Callable[[], float] | None = None,
    ) -> Iterator[bool]:
        """Yields True once this call holds the key's lock, released on leaving; False when
        it did not get it (`timeout` seconds passed, or `blocking=False` found it taken),
        and then nothing is released. No `timeout`: waits until it gets it.

        `left`, in place of `timeout`, is a deadline's seconds still to go, asked once, right
        before the wait, after the count and a new lock's making: a call waits only what
        its deadline leaves it then, nothing once it is past.

        `ValueError`, before anything is counted or made, for a negative or non-finite
        `timeout`, both `timeout` and `left`, or either with `blocking=False`:
        `threading.Lock` and `threading.BoundedSemaphore` read those differently (-1 is
        forever for one and nothing for the other), so neither is passed on. A non-finite
        `left()` is `ValueError` too, raised after the count, which then goes back down
        like any other way out: nothing is acquired or released, and no key is left."""
        if (timeout is not None or left is not None) and not blocking:
            raise ValueError("a timeout with blocking=False")
        if timeout is not None and left is not None:
            raise ValueError("both timeout and left")
        if timeout is not None and not (math.isfinite(timeout) and timeout >= 0):
            raise ValueError(f"timeout {timeout!r}: neither negative nor infinite")
        with self._guard:
            slot = self._held.get(key)
            if slot is None:
                slot = self._held[key] = _Held(self._factory())
            slot.users += 1
        try:
            if left is not None:
                seconds = left()
                if not math.isfinite(seconds):
                    raise ValueError(f"left() {seconds!r}: a deadline that is not finite")
                timeout = max(0.0, seconds)  # past the deadline: no wait
            if not blocking:
                got = slot.lock.acquire(blocking=False)
            elif timeout is None:
                got = slot.lock.acquire()  # a Lock's default is -1, a semaphore's None
            else:
                got = slot.lock.acquire(timeout=timeout)
            try:
                yield got
            finally:
                if got:
                    slot.lock.release()
        finally:
            with self._guard:
                slot.users -= 1
                if slot.users == 0 and self._held.get(key) is slot:  # not one made after `clear`
                    del self._held[key]

    def clear(self) -> None:
        with self._guard:
            self._held.clear()

    def __len__(self) -> int:
        with self._guard:
            return len(self._held)

    def __contains__(self, key: object) -> bool:
        with self._guard:
            return key in self._held

    def __iter__(self) -> Iterator[K]:
        with self._guard:
            return iter(list(self._held))
