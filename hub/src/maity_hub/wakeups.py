"""Wake-ups across replicas on PostgreSQL (hub/context/replicas.md 387c2409).

`events.emit` adds `pg_notify('maity_events', '<project_id>:<seq>')` to the writing transaction,
the seq with a leading `0` for an event that wakes no bell (`events.notice`, 7030a981);
PostgreSQL delivers it at commit. Each process holds one connection outside the pool that runs
`LISTEN maity_events` in a thread and hands every wake-up to the notifier, as a commit in this
process does, so a long-poll on one replica wakes when another writes. The same connection
listens on `maity_supersede`: a wait that opens announces itself there (`opened`), and a replica
holding an older wait of the same key ends it as superseded (§8.3, point 3 of 387c2409).
It also listens on `maity_forget`: a forge token that was removed and the reads of a repository
that changed go from every replica's caches (83da2bfa). When that connection drops, every waiter
reads once (spread over `RESPREAD_SECONDS`), since
what was announced meanwhile is lost, and the listener connects again with a growing pause.
The long-poll's 2-second fallback read stays as the safety net. SQLite and MariaDB run one
replica and have no listener.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, Engine, func, select
from starlette.concurrency import run_in_threadpool

from maity_hub import events, github_app, ktw, longpoll
from maity_hub.db import make_listener_engine
from maity_hub.github_app import GitHubApp

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0  # how often the listening thread looks whether it should stop
RESPREAD_SECONDS = 2.0  # the waiters' reads after a lost connection, spread over this
BACKOFF_FIRST, BACKOFF_MAX = 1.0, 30.0  # the pause before connecting again, doubling
SUPERSEDE = "maity_supersede"  # `<sha256 of kind:key>:<start in µs on the database clock>`
# `<sha256 of kind:key>`: what a held bell or device-code wait shows changed (point 5).
RINGS = {"bell": "maity_bell", "device": "maity_device"}
FORGET = "maity_forget"  # `token:<app id>:<installation id>` or `repository:<project id>`
FALLBACK_SECONDS = 2.0  # a rung wait looks again at the latest after this, as the events do
# While this process listens, an idle bell or event wait looks again only this often: its
# notices wake it, and this re-check is the safety net for what announces nothing
# (tsk-pekzwky49pa8: 378 statements per idle 56-second bell wait, 51 per event wait, at 2 s).
SAFETY_SECONDS = 20.0
# The bell's (`Held.safety`): longer than its longest wait (55 s), so an idle bell looks only at
# its deadline, from which it answers. What sends no notice shows at that look, within about
# 55 s; the owner accepted the slower bell on 2026-12-04 for the ~3,000 clients
# (tsk-03bdryjrp9bt). The event waits keep `SAFETY_SECONDS`.
BELL_SAFETY_SECONDS = 60.0
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Set while a `Listener` of this process has `LISTEN` in effect: only then does a notice reach
# its waits, so only then may they sleep past the short fallback. One listener per process
# (`app.py`, each worker its own); a second one in the same process, as only tests make, clears
# it when either stops, which errs toward the short fallback.
_listening = threading.Event()


def fallback(short: float, safety: float | None = None) -> float:
    """How long a held wait sleeps at most before it looks again with nothing woken: `short`
    (the 2-second fallback) where no listener of this process hears the notices (SQLite,
    MariaDB, a PostgreSQL listener that is down or not yet up), else the slow safety re-check,
    `safety` or else `SAFETY_SECONDS`, never shorter than `short`. A listener's drop wakes the
    waits sleeping a safety pause (`lost`), and from then on each pause is the short fallback
    until a `LISTEN` is back."""
    if not _listening.is_set():
        return short
    return max(short, SAFETY_SECONDS if safety is None else safety)


# The waits this process holds, by the hash of their kind and key: per wait its start on the
# database clock and what ends it.
_held: dict[str, dict[object, tuple[int, Callable[[], None]]]] = {}
_held_lock = threading.Lock()


def _digest(kind: str, key: str) -> str:
    """Only the hash goes through the channel, never a credential or session id."""
    return hashlib.sha256(f"{kind}:{key}".encode()).hexdigest()


def _forget(digest: str, token: object) -> None:
    with _held_lock:
        waits = _held.get(digest)
        if waits is not None:
            waits.pop(token, None)
            if not waits:
                del _held[digest]


def _announce(
    engine: Engine,
    digest: str,
    token: object,
    end: Callable[[], None],
    on_start: Callable[[int], None] | None = None,
) -> None:
    """Tell every replica a wait opens now, its start read from the database's clock, which
    every replica shares, unlike their own. The wait is held from the moment its start is
    known, before the notice commits: a newer wait's notice arriving right after the commit
    finds it (c47w at #877), and its own notice ends nothing, not being older."""
    try:
        with engine.begin() as conn:
            now = conn.execute(select(func.clock_timestamp())).scalar_one()
            started = int((now - _EPOCH) // timedelta(microseconds=1))
            if on_start is not None:
                on_start(started)
            with _held_lock:
                _held.setdefault(digest, {})[token] = (started, end)
            conn.execute(select(func.pg_notify(SUPERSEDE, f"{digest}:{started}")))
    except BaseException:
        _forget(digest, token)
        raise


async def opened(
    engine: Engine,
    kind: str,
    key: str,
    on_superseded: Callable[[], None],
    on_start: Callable[[int], None] | None = None,
) -> Callable[[], None]:
    """A wait of `kind` and `key` opens: on PostgreSQL announce it, and end it with
    `on_superseded` when a newer one of the same key opens on another replica, which may
    happen before this returns: the caller holds the wait before it calls, or, like the event
    routes, keeps a flag that `on_superseded` sets and checks it first. Returns what
    the wait calls when it closes. Superseding inside the process stays the caller's, and
    `on_start` gives it the start, so that it decides by the same order as the notices."""
    if engine.dialect.name != "postgresql":
        return lambda: None
    digest, token = _digest(kind, key), object()
    await run_in_threadpool(_announce, engine, digest, token, on_superseded, on_start)
    return lambda: _forget(digest, token)


# --- the bell and the device codes (point 5) ------------------------------------------------

_rings: dict[str, set[Callable[[], None]]] = {}


def ring(conn: Connection, kind: str, key: str) -> None:
    """In the caller's transaction: on PostgreSQL, wake every held `kind` wait of `key` at
    commit, on every replica this one included. Elsewhere those waits poll."""
    if conn.dialect.name == "postgresql":
        conn.execute(select(func.pg_notify(RINGS[kind], _digest(kind, key))))


def rung(payload: str) -> None:
    with _held_lock:
        wakes = list(_rings.get(payload, ()))
    for wake in wakes:
        wake()


@dataclass
class Held:
    """What a held bell or device-code wait waits on between two looks: on PostgreSQL its
    ring, an event in `project_ids` and the fallback; elsewhere the old poll. `slow`: what the
    wait compares changes only with a notice, so while this process listens the fallback is
    the slow safety re-check (`fallback`), `safety` or else `SAFETY_SECONDS`; otherwise it stays
    `FALLBACK_SECONDS`. Its `waiter` holds the wait's key in `longpoll.registry`, on every
    database, and `superseded` says when a newer wait of the key took over
    (hub/context/replicas.md 1f6ab2ea).
    """

    poll: float
    waiter: longpoll.Waiter
    shared: bool = False  # PostgreSQL: rung and announced; elsewhere it polls
    digest: str = ""
    slow: bool = False
    safety: float | None = None
    _closed: Callable[[], None] = field(default=lambda: None)

    @property
    def superseded(self) -> bool:
        return self.waiter.superseded

    async def pause(self, remaining: float) -> None:
        if not self.shared:
            await asyncio.sleep(max(0.0, min(self.poll, remaining)))
            return
        limit = fallback(FALLBACK_SECONDS, self.safety) if self.slow else FALLBACK_SECONDS
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.waiter.event.wait(), max(0.0, min(limit, remaining)))
        self.waiter.event.clear()  # what rings from here on wakes the next pause

    def wake(self) -> None:
        self.waiter.wake()

    def close(self) -> None:
        if self.shared:
            with _held_lock:
                wakes = _rings.get(self.digest)
                if wakes is not None:
                    wakes.discard(self.waiter.wake)
                    if not wakes:
                        del _rings[self.digest]
        longpoll.registry.leave(self.waiter)
        self._closed()


async def held(
    engine: Engine,
    kind: str,
    *,
    wait_key: str,
    ring_key: str,
    poll: float,
    project_ids: frozenset[str] = frozenset(),
    slow: bool = False,
    safety: float | None = None,
) -> Held:
    """Open a bell or device-code wait (`wait_key`, one per key), woken by `ring` of
    `ring_key` and by the events in `project_ids`: a bell by those that wake bells
    (`notifications.bell_wake`), any other kind by every one. The wait is announced
    (`opened`) with its start on the database clock, and only then entered in
    `longpoll.registry`, which keeps the newer start of a key in this process as
    `supersede` does across replicas; without a clock (SQLite, MariaDB) the later arrival.
    The wait it replaces is woken and ends as `Held.superseded`. `slow` and `safety`: see
    `Held`. The caller closes it."""
    shared = engine.dialect.name == "postgresql"
    waiter = longpoll.Waiter(
        key=f"{kind}:{wait_key}",
        project_id=None,
        session_id=None,
        loop=asyncio.get_running_loop(),
        project_ids=project_ids if shared else frozenset(),
        bell=kind == "bell",
    )
    digest = _digest(kind, ring_key) if shared else ""
    hold = Held(poll, waiter, shared, digest, slow, safety)
    if shared:
        # Rung from here on: a ring that commits while the wait announces itself is not lost.
        with _held_lock:
            _rings.setdefault(digest, set()).add(waiter.wake)
    try:
        hold._closed = await opened(
            engine, kind, wait_key, lambda: longpoll.registry.supersede(waiter), waiter.started_at
        )
    except BaseException:
        hold.close()
        raise
    longpoll.registry.enter(waiter)
    return hold


def supersede(payload: str) -> None:
    """A wait opened somewhere: every wait of the same key here that started before it ends.
    This process's own announcement comes back too and ends nothing (it is not older)."""
    digest, _, digits = payload.rpartition(":")
    # The start is microseconds on the database clock (`_announce`), which a `bigint` holds
    # for every timestamp PostgreSQL has; anything longer is no start (`events.bigint`).
    started = events.bigint(digits) if digest else None
    if started is None:
        log.warning("a supersede notice that is not <hash>:<start> was ignored")
        return
    with _held_lock:
        older = [
            (token, end) for token, (begun, end) in _held.get(digest, {}).items() if begun < started
        ]
        for token, _ in older:
            _held[digest].pop(token, None)
    for _, end in older:
        end()


def handle(payload: str) -> None:
    """One wake-up: `<project_id>:<seq>`, marked or not as waking no bell (`events.notice`);
    anything else is ignored."""
    found = events.parse_notice(payload)
    if found is None:
        log.warning("a wake-up that is not <project>:<seq> was ignored")
        return
    project_id, seq, bell = found
    events.notifier.notify_from_elsewhere(project_id, seq, bell=bell)


# --- what no replica may keep using (hub/context/replicas.md 83da2bfa) ----------------------


def announce_forget(conn: Connection, what: str) -> None:
    """In the caller's transaction: on PostgreSQL, tell every replica at commit, this one too.
    Elsewhere there is one replica, and its caller forgets by itself as well."""
    if conn.dialect.name == "postgresql":
        conn.execute(select(func.pg_notify(FORGET, what)))


def _inside_transaction(conn: Connection, what: str) -> None:
    """A forget runs in an `events.transaction`, which runs it once more after the commit. On a
    plain `engine.begin()` that second run would be lost unnoticed, so it is refused before
    anything is forgotten (review A2595 P3-1)."""
    if not events.in_transaction(conn):
        raise RuntimeError(f"wakeups.{what} outside events.transaction()")


def forget_token_everywhere(conn: Connection, app: GitHubApp, installation_id: int) -> None:
    """This process at once, as a token that was removed must not be read with from here on, and
    the others at commit; this one again after the caller's `events.transaction` committed,
    as `forget_repository_everywhere` does. Only ids go through the channel, never a token."""
    _inside_transaction(conn, "forget_token_everywhere")
    github_app.forget_token(app.app_id, installation_id)
    app_id = app.app_id
    events.on_commit(conn, lambda: github_app.forget_token(app_id, installation_id))
    announce_forget(conn, f"token:{app.app_id}:{installation_id}")


def forget_refusal_everywhere(conn: Connection, app: GitHubApp, installation_id: int) -> None:
    """A change of the link's status, a recovery included: a refused mint kept for the
    installation is dropped here at once, after the commit, and on every replica at commit;
    the held tokens stay (`forget_token_everywhere` drops those)."""
    _inside_transaction(conn, "forget_refusal_everywhere")
    github_app.forget_refusal(app.app_id, installation_id)
    app_id = app.app_id
    events.on_commit(conn, lambda: github_app.forget_refusal(app_id, installation_id))
    announce_forget(conn, f"refusal:{app.app_id}:{installation_id}")


def _forget_reads(project_id: str | None) -> None:
    """The project's Keep the Why reads (every project's for None), the members' and the
    outsiders' alike (`ktw_reads.OUTSIDE_CACHE`, hub/context/public-pages.md 3f9c2d71)."""
    from maity_hub import ktw_reads  # it imports ktw and forge, which this module's peers use

    for cache in (ktw.CACHE, ktw_reads.OUTSIDE_CACHE):
        if project_id is None:
            cache.forget_all()
        else:
            cache.forget(project_id)


def _forget_except_app(project_id: str) -> None:
    # The outsiders' cache never reads through an owner's grant (ktw_reads.OUTSIDE_CACHE).
    ktw.CACHE.forget_except_app(project_id)


def forget_repository_everywhere(
    conn: Connection, project_id: str, *, keep_app: bool = False
) -> None:
    """At once, once more after the caller's `events.transaction` has committed
    (`events.on_commit`), on every engine, and on PostgreSQL on every replica at commit. A
    forget that changes what may be read runs in an `events.transaction`: an answer kept
    before the commit never stands after it, also where no notice follows the commit."""
    _inside_transaction(conn, "forget_repository_everywhere")
    if keep_app:
        _forget_except_app(project_id)
        events.on_commit(conn, lambda: _forget_except_app(project_id))
        announce_forget(conn, f"repository-except-app:{project_id}")
        return
    _forget_reads(project_id)
    events.on_commit(conn, lambda: _forget_reads(project_id))
    announce_forget(conn, f"repository:{project_id}")


def forgotten(payload: str) -> None:
    """One notice on `FORGET`; anything else is ignored."""
    kind, _, rest = payload.partition(":")
    if kind == "repository" and rest:
        _forget_reads(rest)
        return
    if kind == "repository-except-app" and rest:
        _forget_except_app(rest)
        return
    app_id, _, digits = rest.rpartition(":")
    # An installation id as its column holds it (`forge_link.installation_id`, a
    # `bigint`): a longer digit string names none (`events.bigint`).
    known = kind in ("token", "refusal") and app_id
    installation = events.bigint(digits) if known else None
    if installation is not None:
        if kind == "token":
            github_app.forget_token(app_id, installation)
        else:
            github_app.forget_refusal(app_id, installation)
        return
    log.warning("a notice to forget that names nothing known was ignored")


def forget_all() -> None:
    """What was announced while nobody listened is lost. Asking the forge again costs a read; a
    token that stays could be used for up to an hour after it was removed."""
    github_app.forget_all_tokens()
    _forget_reads(None)


class Listener:
    def __init__(self, url: str) -> None:
        self._engine: Engine = make_listener_engine(url)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.listening = threading.Event()  # set while `LISTEN` is in effect

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="maity-wakeups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=POLL_SECONDS * 5)
        self._engine.dispose()

    def _run(self) -> None:
        pause, again = BACKOFF_FIRST, False
        while not self._stop.is_set():
            try:
                self._listen(catch_up=again)
            except Exception:
                log.warning(
                    "the wake-up listener has no connection; connecting again", exc_info=True
                )
                forget_all()  # no notice reaches this process until it is back
            again = True
            if self.listening.is_set():  # it was up: the first try again comes soon
                self.listening.clear()
                pause = BACKOFF_FIRST
            self._stop.wait(pause)
            pause = min(pause * 2, BACKOFF_MAX)

    def _listen(self, *, catch_up: bool) -> None:
        raw = self._engine.raw_connection()
        listened = False  # whether this connection had `LISTEN` in effect
        try:
            conn = raw.driver_connection
            if conn is None:
                raise RuntimeError("the listener's connection has no driver connection")
            conn.autocommit = True
            conn.execute(f"LISTEN {events.CHANNEL}")
            conn.execute(f"LISTEN {SUPERSEDE}")
            for channel in RINGS.values():
                conn.execute(f"LISTEN {channel}")
            conn.execute(f"LISTEN {FORGET}")
            self.listening.set()
            _listening.set()
            listened = True
            if catch_up:
                # What was announced while nobody listened is lost: every waiter reads once.
                longpoll.registry.wake_all(spread=RESPREAD_SECONDS)
                forget_all()
            while not self._stop.is_set():
                for note in conn.notifies(timeout=POLL_SECONDS):
                    if note.channel == SUPERSEDE:
                        supersede(note.payload)
                    elif note.channel in RINGS.values():
                        rung(note.payload)
                    elif note.channel == FORGET:
                        forgotten(note.payload)
                    else:
                        handle(note.payload)
        finally:
            raw.close()
            if listened:
                lost(stopping=self._stop.is_set())


def lost(*, stopping: bool = False) -> None:
    """A listener's connection that had `LISTEN` in effect ended: no notice reaches this
    process's waits from here on. Each next pause is the short fallback again (`fallback`), and
    the waits sleeping a safety pause now are woken once, spread over `RESPREAD_SECONDS`, so
    each looks within that spread and then every `FALLBACK_SECONDS` until a `LISTEN` is in
    effect again, whose catch-up wakes them all once more. Once per drop, never per failed
    reconnect (only a connection that listened calls this), and not at a stop, whose waits
    end anyway (review A3164)."""
    _listening.clear()
    if not stopping:
        longpoll.registry.wake_all(spread=RESPREAD_SECONDS)
