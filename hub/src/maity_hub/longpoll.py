"""Who waits for events right now, and how they are woken (hub/context/events.md).

One waiter per credential (or per dashboard session): a second long-poll of
the same key supersedes the first (docs/api.md §8.3). Waiters wait on an
`asyncio.Event` in the loop that serves them; the notifier of
`maity_hub.events` calls in from whatever thread committed, so the wake
goes through `call_soon_threadsafe`.
"""

from __future__ import annotations

import asyncio
import random
import threading
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy.event

from maity_hub import events, listening

# The most skipped seqs a waiter keeps for its look (`Waiter.skip`): the look binds each one.
SKIPPED_MAX = 64

# The audience token forms `could_concern` knows; any other wakes.
_KNOWN_FORMS = frozenset(
    {"member", "instance", "role", "trust", "watchers", "held", "waiting", "runner", "restricted"}
)


@dataclass(frozen=True)
class Identity:
    """What a waiter is for its whole wait, fixed at its registration: never a trust, a role
    or anything else that changes while it waits (hub/context/events.md c6d62f26)."""

    membership_id: int | None
    principal: str | None  # the reader's member id, a bridge's served agent's included
    instance: str | None = None
    served: str | None = None  # a bridge's served agent (`for`, `Maity-For`, §2.3)
    runner_id: str | None = None


def could_concern(identity: Identity, hint: events.WakeHint) -> bool:
    """Whether an event this process wrote may wake or end this waiter's read: False only when
    its audience provably cannot, judged from the waiter's immutable identity alone.

    A role or trust token always wakes: whether the reader holds it can change while it waits,
    and a cached answer would be stale between that change and its refresh. So does `all`,
    a `restricted:` token, a kind that wakes outside its audience (`hint.always`), any token
    naming the reader's principal or served agent (`member:`, `instance:<id>#…`, also `held:`
    and `waiting:`, which only take readers away but are not proven so here), a `watchers:`
    token whose list holds the reader or is empty, its own `runner:` token, and every token of
    a form this function does not know. Tokens naming someone else, another runner, or a
    watcher list without the reader are the only ones that leave it asleep."""
    if hint.always or identity.principal is None:
        return True
    names = {identity.principal} | ({identity.served} if identity.served else set())
    for token in hint.tokens:
        if token == "all":
            return True
        form, colon, rest = token.partition(":")
        if not colon or form not in _KNOWN_FORMS:
            return True
        if form in ("role", "trust", "restricted"):
            return True
        if form in ("member", "held", "waiting"):
            if rest in names:
                return True
        elif form == "instance":
            principal, hash_sign, _ = rest.partition("#")
            if not hash_sign or principal in names:
                return True
        elif form == "watchers":
            if (
                identity.membership_id is None
                or not hint.watchers
                or identity.membership_id in hint.watchers
            ):
                return True
        elif form == "runner" and rest == identity.runner_id:
            return True
    return False


@dataclass(eq=False)
class Waiter:
    key: str
    project_id: str | None
    session_id: str | None
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event = field(default_factory=asyncio.Event)
    superseded: bool = False
    # Set when the agent's membership was isolated: the wait ends at once (§6.2).
    ended: bool = False
    membership_id: int | None = None
    # A bridge's wait for a served agent (§2.3): ended with the connection or with the
    # bridge's own isolation, as well as with the served agent's.
    bridge_id: str | None = None
    bridge_membership_id: int | None = None
    # A runner's waiter reads several projects (docs/api.md §15.8); the reader
    # replaces the set on every pass, an assignment the notifier reads atomically.
    project_ids: frozenset[str] = frozenset()
    listening_wait: str | None = None  # its row in the listening registry (`listening`)
    # Its start on the database clock (`wakeups.opened`); 0 where no clock is announced.
    started: int = 0
    # Set for a held `…/events` wait: an in-process event whose hint cannot concern it does
    # not wake it (`could_concern`); without it every notice wakes, as before.
    identity: Identity | None = None
    # Set for a held bell (`wakeups.held`): an event marked as waking no bell, this process's
    # or another replica's, leaves it asleep (`events.WakeHint.bell`). Nothing is kept for its
    # look, which compares a stamp and reads no event by seq.
    bell: bool = False
    # The seqs it was not woken for, which its look leaves out (at most SKIPPED_MAX), whether
    # one more did not fit (`saturated`), and how many it skipped in all during the wait. The
    # notifier writes them from the committing thread, the wait reads them in the loop.
    skipped: set[int] = field(default_factory=set)
    saturated: bool = False
    skips: int = 0
    _skip_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def started_at(self, started: int) -> None:
        self.started = started

    def skip(self, seq: int) -> None:
        """An event that cannot concern it: kept for the look rather than woken for. One past
        SKIPPED_MAX saturates the set and wakes it, so that pass reads in full."""
        with self._skip_lock:
            self.skips += 1
            if self.saturated:
                return  # the read that saturation forces is already on its way
            if len(self.skipped) < SKIPPED_MAX:
                self.skipped.add(seq)
                return
            self.saturated = True
        self.wake()

    def skipped_now(self) -> tuple[frozenset[int], bool]:
        """A copy of the skipped seqs and the saturation, for one look."""
        with self._skip_lock:
            return frozenset(self.skipped), self.saturated

    def saturated_now(self) -> bool:
        with self._skip_lock:
            return self.saturated

    def skipped_past(self, since: int) -> bool:
        """Whether a skipped event past `since` is kept. After a quiet look from `since`, every
        event past it was in the look's copy, and only a full read (`read_up_to`) takes seqs
        out: True exactly when that look left one out. An event skipped after the look's copy
        came after the pass, as it could for a read; it does no harm either way."""
        with self._skip_lock:
            return any(seq > since for seq in self.skipped)

    def read_up_to(self, examined: int) -> None:
        """A full read examined every seq up to `examined`: those skipped are done with."""
        with self._skip_lock:
            self.skipped = {seq for seq in self.skipped if seq > examined}
            if len(self.skipped) <= SKIPPED_MAX:
                self.saturated = False

    def wake(self) -> None:
        self.loop.call_soon_threadsafe(self.event.set)

    def wake_later(self, seconds: float) -> None:
        self.loop.call_soon_threadsafe(self.loop.call_later, seconds, self.event.set)


class Registry:
    def __init__(self) -> None:
        self._by_key: dict[str, Waiter] = {}
        self._lock = threading.Lock()

    def enter(self, waiter: Waiter) -> None:
        """The newer start decides, as in `wakeups.supersede`, and not the order of arrival: a
        wait can reach this after a newer one of its key, and if it took over, that one's notice
        would end it too, leaving neither. At the same start, the later arrival takes over."""
        with self._lock:
            previous = self._by_key.get(waiter.key)
            if previous is not None and previous.started > waiter.started:
                waiter.superseded = True
                return
            self._by_key[waiter.key] = waiter
        if previous is not None:
            previous.superseded = True
            previous.wake()
        if waiter.session_id:
            waiter.listening_wait = listening.opened(waiter.session_id)

    def leave(self, waiter: Waiter) -> None:
        with self._lock:
            if self._by_key.get(waiter.key) is waiter:
                del self._by_key[waiter.key]
        if waiter.session_id and waiter.listening_wait is not None:
            listening.closed(waiter.session_id, waiter.listening_wait)
            waiter.listening_wait = None

    def supersede(self, waiter: Waiter) -> None:
        """A newer wait of the same key took over on another replica (`wakeups`)."""
        with self._lock:
            if self._by_key.get(waiter.key) is waiter:
                del self._by_key[waiter.key]
        waiter.superseded = True
        waiter.wake()

    def notify(self, project_id: str, seq: int, hint: events.WakeHint | None = None) -> None:
        """Wake each waiter of the project, but for a held `…/events` wait (`identity`) an
        event this process wrote whose hint cannot concern it (`could_concern`): that one is
        skipped (`Waiter.skip`). A held bell stays asleep for an event whose hint says it
        wakes no bell (`hint.bell`), another replica's included. Any other waiter of several
        projects (a device, a runner) and any notice without a hint (another replica's) wake
        as before."""
        with self._lock:
            waiting = [
                w
                for w in self._by_key.values()
                if w.project_id == project_id or project_id in w.project_ids
            ]
        for waiter in waiting:
            if waiter.bell:
                if hint is None or hint.bell:
                    waiter.wake()
            elif (
                hint is None
                or waiter.project_ids
                or waiter.identity is None
                or could_concern(waiter.identity, hint)
            ):
                waiter.wake()
            else:
                waiter.skip(seq)

    def end(self, membership_id: int) -> None:
        """End every open wait of an isolated agent's credentials (§6.2, "Isolation"), and
        every wait a bridge holds for it or as it."""
        with self._lock:
            waiting = [
                w
                for w in self._by_key.values()
                if membership_id in (w.membership_id, w.bridge_membership_id)
            ]
        self._end(waiting)

    def end_keys(self, keys: set[str]) -> None:
        """End every open wait of these credentials or dashboard sessions (`session:<hash>`),
        a bridge's waits for a served agent under its credential included: the credential or
        the session is gone, revoked, replaced or ended (§8.3)."""
        with self._lock:
            waiting = [w for w in self._by_key.values() if w.key.split("|", 1)[0] in keys]
        self._end(waiting)

    def end_keys_after(self, conn: Any, keys: set[str]) -> None:
        """`end_keys` once the caller's transaction commits: through `events.on_commit`, and
        on a plain `engine.begin()` (a sign-out, a password change) at the connection's
        commit. The wait's next pass reads the credential or session too (`routes/events`),
        on any replica."""
        if events.in_transaction(conn):
            events.on_commit(conn, lambda: self.end_keys(keys))
        else:  # a caller with a plain `engine.begin()`
            sqlalchemy.event.listen(conn, "commit", lambda _conn: self.end_keys(keys), once=True)

    def end_bridge(self, bridge_id: str) -> None:
        """End every wait a bridge holds through a connection that ended (§2.3)."""
        with self._lock:
            waiting = [w for w in self._by_key.values() if w.bridge_id == bridge_id]
        self._end(waiting)

    @staticmethod
    def _end(waiting: list[Waiter]) -> None:
        for waiter in waiting:
            waiter.ended = True
            waiter.wake()

    def wake_all(self, spread: float = 0.0) -> None:
        """Wake every waiter to read once; with `spread`, each at a random moment within
        that many seconds, so many waits do not all read the database in the same instant."""
        with self._lock:
            waiting = list(self._by_key.values())
        for waiter in waiting:
            if spread > 0:
                waiter.wake_later(random.uniform(0, spread))
            else:
                waiter.wake()

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_key)


registry = Registry()
events.notifier.subscribe(registry.notify, hinted=True)

# Set when the process is told to stop: every long-poll answers at once with what it has,
# so a restart does not wait out the open waits (hub/context/kubernetes.md).
stopping = threading.Event()


def begin_shutdown() -> None:
    stopping.set()
    registry.wake_all()
