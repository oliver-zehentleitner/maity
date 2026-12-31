"""Writing events (docs/api.md §8, docs/architecture.md §7).

Writers serialise per project on the project row, so that a lower `seq`
never becomes visible after a higher one and a cursor never skips an
event. Every write that emits runs in `transaction()`, which signals the
waiters after the transaction committed, never before: a woken reader
must find the row.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict, namedtuple
from collections.abc import (
    AsyncIterator,
    Callable,
    Collection,
    Iterable,
    Iterator,
    MutableMapping,
    Sequence,
)
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC
from functools import partial
from types import SimpleNamespace
from typing import Any, cast

import anyio
from sqlalchemy import ColumnElement, Connection, Engine, and_, func, insert, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from maity_hub import clock, restricted, ticker_read
from maity_hub import tables as t
from maity_hub.cards import done_roles
from maity_hub.ids import PREFIXES
from maity_hub.scopes import OUTSIDE, counts_as, in_admin_team, role_tokens, tokens_of

_PENDING = "maity_pending_events"
_UNDO = "maity_undo_on_rollback"
_AFTER = "maity_after_commit"
_SCRATCH = "maity_transaction_scratch"
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Actor:
    membership_id: int | None  # null for a runner, which is no member (§15.10)
    session_id: str | None = None
    credential_id: str | None = None
    via: str | None = None  # signed, bearer, cookie
    harness: str | None = None
    model: str | None = None
    runner_id: str | None = None
    human_id: str | None = None  # a human who is no member of the project (§8.1)
    report_id: str | None = None  # the abuse report a moderation change is made for (§16.8)
    # An agent profile that is no member of the project the event is written in (§8.1, §9.5).
    agent_id: str | None = None
    agent_instance: str | None = None
    # The bridge that made the call for the member (§2.3): `{member_id, instance, bridge_id}`.
    bridge: dict[str, str | None] | None = None


CHANNEL = "maity_events"  # PostgreSQL's wake-ups across replicas (`wakeups`, replicas.md 387c2409)
ANNOUNCED_KEPT = 4096  # events this process announced itself, so their wake-up is not repeated


@dataclass(frozen=True)
class WakeHint:
    """Who an event this process wrote can concern, for its own long-poll waiters only
    (`longpoll.could_concern`, hub/context/events.md c6d62f26): never on the
    PostgreSQL notice, whose payload stays `project:seq`. `tokens` is the audience as written,
    `watchers` the private watcher list written to `event_watcher` (§6.4), and `always` marks
    an event that may wake a reader its audience does not name (`WAKES_OUTSIDE_AUDIENCE`).
    `bell` is whether the event wakes the held bells of the project
    (`notifications.bell_wake.wakes`); unlike the rest it does travel with the notice
    (`notice`), as one mark that names nobody."""

    tokens: frozenset[str]
    watchers: frozenset[int]
    always: bool
    bell: bool = True


# Kinds `wakes` may wake a reader for without a token of the audience naming it: a card's
# restricted change by its private list and `row.wakes` (§6.4), a merge by the done authority's
# role (§6.6), a forward by its payload's holder (§7), a ticker item by its payload's reasons
# (§17.5). Their hint wakes every waiter of the project, as every event did before.
WAKES_OUTSIDE_AUDIENCE = frozenset({restricted.KIND, "task_merged", "request_forwarded", "ticker"})

# Another replica's event that wakes no bell (`notice`, `parse_notice`): all this process
# knows of it. Every other waiter wakes for it as for a notice without a hint.
ELSEWHERE_NO_BELL = WakeHint(frozenset(), frozenset(), always=True, bell=False)


def notice(project_id: str, seq: int, *, bell: bool) -> str:
    """The payload on `CHANNEL`: `<project_id>:<seq>`, the seq written with a leading `0` for
    an event that wakes no bell. A replica of a release before the mark reads either form as
    the same project and seq (`int("0412") == 412`) and wakes every waiter, as it always did;
    a payload such a replica wrote carries no mark and wakes the bells here. So replicas of
    both releases may run side by side during an update
    (hub/context/replicas.md 7030a981)."""
    return f"{project_id}:{seq}" if bell else f"{project_id}:0{seq}"


_BIGINT_MAX = 2**63 - 1  # the most a `bigint` column holds (`types.BIG_ID`, `event.seq`)
_BIGINT_DIGITS = len(str(_BIGINT_MAX))  # 19


def bigint(text: str, *, mark: bool = False) -> int | None:
    """The number `text` writes in ASCII digits when a `bigint` column can hold it, else None;
    it never raises. A notice's payload is read with it: whoever may publish on a channel can
    send up to 8000 bytes, and `int()` of a digit string past Python's limit (4300 digits)
    raises, which would end the listener's connection and wake every wait of the process.
    `mark`: one digit more may stand in front, the `0` of `notice`."""
    if not (text.isascii() and text.isdigit()) or len(text) > _BIGINT_DIGITS + mark:
        return None
    value = int(text)
    return value if value <= _BIGINT_MAX else None


def parse_notice(payload: str) -> tuple[str, int, bool] | None:
    """`(project_id, seq, bell)` of a payload `notice` wrote; None for anything else, a seq
    no `event.seq` can be included (`bigint`)."""
    project_id, _, digits = payload.rpartition(":")
    seq = bigint(digits, mark=True) if project_id else None
    if seq is None:
        return None
    return project_id, seq, not digits.startswith("0")


Listener = Callable[[str, int], None]
HintedListener = Callable[[str, int, "WakeHint | None"], None]


class Notifier:
    """Post-commit fan-out of new events to whoever waits on a project.

    Listeners are called from the committing thread; the long-poll
    (slice 5) registers one that wakes its asyncio waiters thread-safely.
    A listener subscribed with `hinted=True` also gets the event's `WakeHint`, or None
    for an event another replica wrote; any other is called with the project and seq alone.
    """

    def __init__(self) -> None:
        self._listeners: list[tuple[Callable[..., None], bool]] = []
        self._lock = threading.Lock()
        self._announced: OrderedDict[tuple[str, int], None] = OrderedDict()

    def subscribe(
        self, listener: Listener | HintedListener, *, hinted: bool = False
    ) -> Callable[[], None]:
        entry = (listener, hinted)
        with self._lock:
            self._listeners.append(entry)

        def unsubscribe() -> None:
            with self._lock:
                self._listeners.remove(entry)

        return unsubscribe

    def own(self, project_id: str, seq: int) -> None:
        """An event this process is writing: its notice, which PostgreSQL also delivers back
        to this process, wakes nobody here. Taken when the event is written, not after the
        commit, since the listener may hear the notice before the commit's own announcement
        has run; an event rolled back leaves an entry that names no row, harmless."""
        with self._lock:
            self._announced[(project_id, seq)] = None
            if len(self._announced) > ANNOUNCED_KEPT:
                self._announced.popitem(last=False)

    def notify(self, project_id: str, seq: int, hint: WakeHint | None = None) -> None:
        with self._lock:
            listeners = list(self._listeners)
        self._call(listeners, project_id, seq, hint)

    def notify_from_elsewhere(self, project_id: str, seq: int, *, bell: bool = True) -> None:
        """An event another replica committed (`wakeups`); this process's own (`own`), which
        it announces at its commit itself, comes back through PostgreSQL too and is skipped.
        It carries no hint, the notice naming only the project and the seq, unless the notice
        is marked as waking no bell: then the hint says that and nothing else
        (`ELSEWHERE_NO_BELL`)."""
        with self._lock:
            if (project_id, seq) in self._announced:
                return
            listeners = list(self._listeners)
        self._call(listeners, project_id, seq, None if bell else ELSEWHERE_NO_BELL)

    @staticmethod
    def _call(
        listeners: list[tuple[Callable[..., None], bool]],
        project_id: str,
        seq: int,
        hint: WakeHint | None,
    ) -> None:
        for listener, hinted in listeners:
            if hinted:
                listener(project_id, seq, hint)
            else:
                listener(project_id, seq)


notifier = Notifier()


@dataclass
class _Open:
    """What a `transaction` gathers while it is open, under `conn.info` keys its helpers read."""

    # `(project_id, seq)`, or `(project_id, seq, hint)` as `emit` appends it.
    pending: list[tuple[str, int] | tuple[str, int, WakeHint]]
    undo: list[Callable[[], None]]
    after: list[Callable[[], None]]
    scratch: dict[str, Any]

    def bind(self, info: MutableMapping[Any, Any]) -> None:
        info[_PENDING] = self.pending
        info[_UNDO] = self.undo
        info[_AFTER] = self.after
        info[_SCRATCH] = self.scratch

    @staticmethod
    def unbind(info: MutableMapping[Any, Any]) -> None:
        for key in (_PENDING, _UNDO, _AFTER, _SCRATCH):
            info.pop(key, None)

    def rolled_back(self) -> None:
        for step in reversed(self.undo):
            step()

    def announce(self) -> None:
        for entry in self.pending:
            if len(entry) == 3:
                notifier.notify(entry[0], entry[1], entry[2])
            else:
                notifier.notify(entry[0], entry[1])

    def run_after(self) -> None:
        for step in self.after:
            try:
                step()
            except Exception:  # committed already: a failed clean-up is the sweep's to retry
                log.exception("a step after the commit failed")


def _opened() -> _Open:
    return _Open([], [], [], {})


@contextmanager
def transaction(engine: Engine) -> Iterator[Connection]:
    """`engine.begin()` that announces the events it wrote once they are committed.

    SQLAlchemy's `commit` event fires before the database has committed, so
    a waiter woken there could read before the row is visible; the
    announcement waits until `begin()` has returned cleanly.
    """
    opened = _opened()
    try:
        with engine.begin() as conn:
            info = conn.info
            opened.bind(info)
            try:
                yield conn
            finally:
                _Open.unbind(info)
    except BaseException:
        opened.rolled_back()
        raise
    opened.announce()
    opened.run_after()


@asynccontextmanager
async def async_transaction(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """`transaction` on the async engine: the same `conn.info` keys, so `on_commit`,
    `on_rollback`, `scratch` and the event writers work unchanged on the `Connection` that
    `AsyncConnection.run_sync` hands them. The announcement waits for the commit as there.

    The steps of a rollback and those after the commit run in a worker thread: a rate given
    back may write the shared counter (`shared_counts`), a step after the commit removes blobs
    and files, and the event loop would wait for either. Both are shielded from a cancelled
    request, which must still give back what it counted."""
    opened = _opened()
    try:
        async with engine.begin() as conn:
            # The dict bound here is the one unbound: a statement cancelled in the driver
            # invalidates the connection, and `conn.info` read again would ask SQLAlchemy to
            # revalidate it inside the transaction, raising `PendingRollbackError` in place of
            # the cancellation that must unwind the request.
            info = conn.info
            opened.bind(info)
            try:
                yield conn
            finally:
                _Open.unbind(info)
    except BaseException:
        if opened.undo:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(opened.rolled_back)
        raise
    opened.announce()
    if opened.after:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(opened.run_after)


def in_transaction(conn: Connection) -> bool:
    """Whether `conn` is the connection of an open `transaction`, so `on_commit` and
    `scratch` may be used."""
    return _AFTER in conn.info


def scratch(conn: Connection) -> dict[str, Any]:
    """A dict that lives as long as the caller's `transaction`: what a module gathers for its
    `on_commit` step. Not `conn.info` itself, which belongs to the pooled connection and
    outlives the transaction."""
    found = conn.info.get(_SCRATCH)
    if found is None:
        raise RuntimeError("events.scratch outside events.transaction()")
    return cast(dict[str, Any], found)


def on_commit(conn: Connection, step: Callable[[], None]) -> None:
    """Run `step` once the caller's `transaction` has committed (a blob removed after the
    row that named it is gone); a failure is logged, never the request's. A step registered
    inside a savepoint that was rolled back still runs after the outer commit, so a step must
    be idempotent and harmless when what it follows did not happen."""
    after = conn.info.get(_AFTER)
    if after is None:
        raise RuntimeError("events.on_commit outside events.transaction()")
    after.append(step)


def on_rollback(conn: Connection, step: Callable[[], None]) -> None:
    """Run `step` when the caller's `transaction` does not commit: in-process state
    (a rate charged) must not outlive a write that never happened."""
    undo = conn.info.get(_UNDO)
    if undo is None:
        raise RuntimeError("events.on_rollback outside events.transaction()")
    undo.append(step)


def lock_project(conn: Connection, project_id: str) -> Any:
    """`SELECT … FOR UPDATE` on the project row, returned as it is now.

    Decisions that depend on the project (its state, its policy) are taken
    from this row, read under the lock; SQLite took its write lock at BEGIN.
    """
    return conn.execute(
        select(t.project).where(t.project.c.id == project_id).with_for_update()
    ).one()


def lock_projects(conn: Connection, project_ids: Iterable[str]) -> None:
    """Lock each of several projects once, in the order of their ids, before any write of
    the caller's: a write that reaches several projects (a revocation of an instance in
    each, §6.17) takes them all up front, so two such writes over overlapping projects never
    wait on each other in a cycle. `emit`'s own lock of a project locked here is harmless:
    the transaction holds it already."""
    for project_id in sorted(set(project_ids)):
        lock_project(conn, project_id)


def newest_seq(conn: Connection, project_id: str) -> int:
    """The project's newest event seq, 0 for none: one step down the index (project_id, seq).
    A new membership stores it as `joined_seq`, read under the project's lock that its
    caller holds, so no event of the project lands between this read and the insert."""
    found = conn.execute(
        select(func.max(t.event.c.seq)).where(t.event.c.project_id == project_id)
    ).scalar()
    return int(found or 0)


WATCHERS = "watchers:"
# A notice about an event, and the payload field that names that event.
_READ_AS_THEIR_EVENT = {"event_redacted": "seq", "attachment_deleted": "message_seq"}


def _watched_card(
    kind: str, payload: dict[str, Any], subject: tuple[str, str] | None
) -> str | None:
    """The card whose watchers this event reaches (§6.4): a status change, and an `update`
    message. Written whoever watches, so the audience never tells whether anyone does."""
    if kind == "task_updated" and "status" in (payload.get("fields") or []):
        return subject[1] if subject and subject[0] == "task" else payload.get("id")
    if kind == "message" and payload.get("type") == "update":
        task_id: str | None = payload.get("task_id")
        return task_id
    return None


def watched_seqs(conn: Connection, rows: Sequence[Any], membership: Any) -> frozenset[int]:
    """The events among `rows` whose private watcher list holds this member (§6.4)."""
    seqs = [
        r.seq
        for r in rows
        if any(isinstance(token, str) and token.startswith(WATCHERS) for token in r.audience or [])
    ]
    if not seqs or membership is None:
        return frozenset()
    return frozenset(
        conn.execute(
            select(t.event_watcher.c.seq).where(
                t.event_watcher.c.membership_id == membership.id, t.event_watcher.c.seq.in_(seqs)
            )
        ).scalars()
    )


def emit(
    conn: Connection,
    project_id: str,
    kind: str,
    audience: list[str],
    payload: dict[str, Any],
    *,
    actor: Actor | None = None,
    subject: tuple[str, str] | None = None,
    conversation_id: str | None = None,
    restricted_list: Sequence[int] | None = None,
    card_watchers: Sequence[int] | None = None,
    review_record: tuple[bool, int | None] | None = None,
    moves_bell_counts: bool = False,
    actor_row: Any = None,
    wake_target: str | None = None,
    wake_instances: Collection[str] = frozenset(),
) -> int:
    """Append one event inside the caller's transaction; returns its `seq` (`emit_row` for the
    row as written, which only a writer answering with the event's view pays for).
    `wake_target`: a `task_reported` or `task_merged`'s reviewer to wake in place of the
    reviewing role (`review_wake.target`, §8.2), stored with the row and never served;
    `wake_instances` are its usable instances, one of which its team rule must choose."""
    seq, _ = _append(
        conn,
        project_id,
        kind,
        audience,
        payload,
        actor=actor,
        subject=subject,
        conversation_id=conversation_id,
        restricted_list=restricted_list,
        card_watchers=card_watchers,
        review_record=review_record,
        moves_bell_counts=moves_bell_counts,
        actor_row=actor_row,
        as_read=False,
        wake_target=wake_target,
        wake_instances=wake_instances,
    )
    return seq


# An event as `emit_row` wrote it: every column of `event`, as a read of the row gives them.
EventRow = namedtuple("EventRow", [column.name for column in t.event.c])  # type: ignore[misc]


def _as_read(values: dict[str, Any], seq: int) -> Any:
    """The event row a `SELECT` right after the insert would give, from the values inserted:
    the JSON columns through a JSON round trip, as the database hands them back (a tuple a
    list, the keys' order not kept by jsonb, which nothing reads: hub/context/persistence.md),
    `at` in UTC to the microsecond, as every engine stores it (`types.UtcDateTime`)."""
    row = {column.name: values.get(column.name) for column in t.event.c}
    for name in ("actor_bridge", "audience", "payload", "wakes"):
        if row[name] is not None:
            row[name] = json.loads(json.dumps(row[name]))
    row["at"] = values["at"].astimezone(UTC)
    row["seq"] = seq
    return EventRow(**row)


def emit_row(
    conn: Connection,
    project_id: str,
    kind: str,
    audience: list[str],
    payload: dict[str, Any],
    *,
    actor: Actor | None = None,
    subject: tuple[str, str] | None = None,
    conversation_id: str | None = None,
    restricted_list: Sequence[int] | None = None,
    card_watchers: Sequence[int] | None = None,
    review_record: tuple[bool, int | None] | None = None,
    moves_bell_counts: bool = False,
    actor_row: Any = None,
) -> Any:
    """Append one event inside the caller's transaction; returns its row as a read of it would
    give it, built from the values written (`_as_read`), so a writer that answers with the
    event's view reads nothing back (tsk-vq4aph0fd6bs). Only such a writer calls this: `emit`
    builds no row. The arguments are `_append`'s."""
    _, written = _append(
        conn,
        project_id,
        kind,
        audience,
        payload,
        actor=actor,
        subject=subject,
        conversation_id=conversation_id,
        restricted_list=restricted_list,
        card_watchers=card_watchers,
        review_record=review_record,
        moves_bell_counts=moves_bell_counts,
        actor_row=actor_row,
        as_read=True,
    )
    return written


def _claims_held(
    conn: Connection,
    project_id: str,
    kind: str,
    payload: dict[str, Any],
    subject: tuple[str, str] | None,
) -> bool | None:
    """`event.claims_held` (§8.2): whether the member a presence event is about holds open
    claims as the event is written (`cards.open_claims`), the instance's own for a
    `session_model_changed`, the member's for a `session_paused` and for a
    `member_availability_changed` whose `cover` is `wait`. None on every other event: no wake
    rule asks for it there. Decided here, so `wakes` reads no database: one query, on these
    events only."""
    from maity_hub.cards import EITHER, open_claims  # cards stays a leaf

    if kind == "session_model_changed":
        instance = payload.get("instance") or EITHER
    elif kind == "session_paused" or (
        kind == "member_availability_changed" and payload.get("cover") == "wait"
    ):
        instance = EITHER
    else:
        return None
    if subject is None or subject[0] != "member":
        return None
    m = t.membership.c
    holders = select(m.id).where(
        m.project_id == project_id, or_(m.agent_id == subject[1], m.human_id == subject[1])
    )
    found = conn.execute(
        select(t.card.c.id)
        .where(open_claims(None, instance=instance), t.card.c.claim_holder.in_(holders))
        .limit(1)
    ).first()
    return found is not None


def _append(
    conn: Connection,
    project_id: str,
    kind: str,
    audience: list[str],
    payload: dict[str, Any],
    *,
    actor: Actor | None,
    subject: tuple[str, str] | None,
    conversation_id: str | None,
    restricted_list: Sequence[int] | None,
    card_watchers: Sequence[int] | None,
    review_record: tuple[bool, int | None] | None,
    moves_bell_counts: bool,
    actor_row: Any,
    as_read: bool,
    wake_target: str | None = None,
    wake_instances: Collection[str] = frozenset(),
) -> tuple[int, Any]:
    """Append one event; returns its `seq` and, with `as_read`, its row as written (`_as_read`),
    else None: the JSON round trip is paid only by the writer that answers with the event's
    view, never by the many that keep only the `seq`. `actor_row` is the writer's membership
    row as its route read it in this transaction, for the onboarding check
    (`onboarding.observe`), which reads it again otherwise. A `restricted_changed` names its
    private list (`restricted_list`, §6.4): stored apart from the event, never served, read
    again against the set at every read. `card_watchers` is the watcher list (§6.4) the caller
    already read with `card_watches.at_write` for this event's card, so that what it decided
    from that list and the list stored here are one read. `review_record` is a
    `review_result`'s `(review_signer, review_pr)` (§2.3 "Own approvals"), written with the
    row, so the event stays insert-only but for its tombstone. `moves_bell_counts`: the write
    this event belongs to changes a count a held bell answers on although the event's kind
    makes no notification (a claim request's confirmation, §18.2), so it wakes the bells all
    the same (`notifications.bell_wake.wakes`)."""
    project = lock_project(conn, project_id)
    if kind in MEMBER_KINDS:
        # Every writer of these passes a member view built for HTTP reads too; the event's copy
        # never carries `last_delivered` (§6.2, §8.2), which changes without an event.
        from maity_hub import delivered

        payload = delivered.without(payload)
    if actor is not None and actor.bridge is not None:
        # The connection was read live before the route ran (`bridges.carry`); ended since, under
        # this lock, nothing more is written through it (§2.3).
        from maity_hub import bridges

        bridges.still_live(conn, str(actor.bridge["bridge_id"]))
    if kind == "member_updated":
        # Everyone reads it; these tokens are who it wakes (§8.2).
        from maity_hub.availability import coordinator_token  # availability writes events itself

        audience = list(
            dict.fromkeys([*audience, f"member:{payload['id']}", coordinator_token(conn, project)])
        )
    watched_card = _watched_card(kind, payload, subject)
    watchers: list[int] = []
    if watched_card is not None:
        from maity_hub import card_watches

        audience = [*audience, f"{WATCHERS}{watched_card}"]
        watchers = (
            list(card_watchers)
            if card_watchers is not None
            else card_watches.at_write(conn, watched_card)
        )
    elif kind in _READ_AS_THEIR_EVENT and any(
        isinstance(token, str) and token.startswith(WATCHERS) for token in audience
    ):
        # Readable as the event they are about (§8.5, §8.7): its list as written then.
        watchers = list(
            conn.execute(
                select(t.event_watcher.c.membership_id).where(
                    t.event_watcher.c.seq == payload[_READ_AS_THEIR_EVENT[kind]]
                )
            ).scalars()
        )
    wakes = None
    if project.team_wake:  # only a project with a narrowing team pays the lookup
        from maity_hub.instances import team_wakes  # instances writes events itself

        wakes = team_wakes(
            conn,
            project_id,
            audience,
            actor.membership_id if actor else None,
            [*watchers, *(restricted_list or ())],
        )
    chosen = (wakes or {}).get(wake_target) if wake_target is not None else None
    if chosen is not None and not set(chosen) & set(wake_instances):
        # The target's team rule wakes none of its usable instances: none at all (`lead` or
        # `next_free` with no wait open), or one that waits while paused or with a runner
        # revocation due, which nothing would wake or wait for. No reviewer to rely on, so the
        # row names none. A rule that narrowed nothing (`all`) wakes every instance: kept.
        # For a rule that chose none, `wakes` decides the same at read (`_review_narrowed`).
        wake_target = None
    claims_held = _claims_held(conn, project_id, kind, payload, subject)
    # Under the project's lock `seq` follows commit order; `at` must not run backwards
    # against it (a clock step back, replicas whose clocks differ): never before the
    # project's last event. The contract promises only `seq` (§8.1); this floor is the hub's own.
    last = conn.execute(
        select(t.event.c.at)
        .where(t.event.c.project_id == project_id)
        .order_by(t.event.c.seq.desc())
        .limit(1)
    ).scalar()
    now = clock.now()
    at = now if last is None or now >= last else last
    values: dict[str, Any] = {
        "project_id": project_id,
        "kind": kind,
        "at": at,
        "actor_membership": actor.membership_id if actor else None,
        "actor_session_id": actor.session_id if actor else None,
        "actor_credential_id": actor.credential_id if actor else None,
        "actor_via": actor.via if actor else None,
        "actor_harness": actor.harness if actor else None,
        "actor_model": actor.model if actor else None,
        "actor_runner_id": actor.runner_id if actor else None,
        "actor_human_id": actor.human_id if actor else None,
        "actor_report_id": actor.report_id if actor else None,
        "actor_agent_id": actor.agent_id if actor else None,
        "actor_instance": actor.agent_instance if actor else None,
        "actor_bridge": actor.bridge if actor else None,
        "subject_type": subject[0] if subject else None,
        "subject_id": subject[1] if subject else None,
        "audience": audience,
        "conversation_id": conversation_id,
        "payload": payload,
        "redacted": False,
        "wakes": wakes,
        "review_signer": review_record[0] if review_record is not None else None,
        "review_pr": review_record[1] if review_record is not None else None,
        "wake_target": wake_target,
        "claims_held": claims_held,
    }
    result = conn.execute(insert(t.event).values(**values))
    key = result.inserted_primary_key
    if key is None:
        raise RuntimeError("the event insert returned no seq")
    seq = int(key[0])
    # Built before anything below can change a value it holds (the payload is the caller's).
    written = _as_read(values, seq) if as_read else None
    if watchers:
        conn.execute(
            insert(t.event_watcher),
            [{"seq": seq, "membership_id": watcher} for watcher in watchers],
        )
    if restricted_list:
        conn.execute(
            insert(t.restricted_event_list),
            [{"seq": seq, "membership_id": member} for member in restricted_list],
        )
    recipients: list[dict[str, Any]] = []
    if kind == "message":
        recipients = notification_recipients(audience, conversation_id, payload)
        if recipients:
            conn.execute(
                insert(t.notification_recipient),
                [{"seq": seq, "project_id": project_id, "at": at, **row} for row in recipients],
            )
    if kind in {"message", "task_claimed"}:
        from maity_hub import onboarding

        onboarding.observe(
            conn,
            project,
            kind,
            payload,
            actor.membership_id if actor else None,
            at,
            actor_row,
        )
    pending = conn.info.get(_PENDING)
    if pending is None:
        raise RuntimeError("events.emit outside events.transaction(): nobody would be woken")
    # Only this process's waiters read the hint; a token that is no string cannot be judged,
    # so its event wakes every waiter, as `always` does.
    from maity_hub.notifications import bell_wake  # the notifications read events

    bell = moves_bell_counts or bell_wake.wakes(kind, recipients=bool(recipients))
    hint = WakeHint(
        tokens=frozenset(token for token in audience if isinstance(token, str)),
        watchers=frozenset(watchers),
        always=kind in WAKES_OUTSIDE_AUDIENCE
        or any(not isinstance(token, str) for token in audience),
        bell=bell,
    )
    pending.append((project_id, seq, hint))
    notifier.own(project_id, seq)
    if conn.dialect.name == "postgresql":
        # Every replica's listener hears it at commit, never for a rollback, so a wake-up
        # neither precedes its row nor announces one that does not exist. Only where to look,
        # never what happened: the row is read with the reader's own rights. The one mark it
        # may carry says that no bell needs to look (`notice`).
        conn.execute(select(func.pg_notify(CHANNEL, notice(project_id, seq, bell=bell))))
    if kind in MEMBER_KINDS and project.public_page == "on" and _shown_member_change(kind, payload):
        # Who a public page shows follows who is a member (§16.9): a join adds, any other
        # change may take someone off. A change no page shows renders nothing: this
        # transaction holds the project row (hub/context/public-pages.md 721bcdfa).
        from maity_hub import public_pages, public_projects

        # Of the card pages only those that name the member: no other shows one (fe966f9c).
        others = (
            partial(public_projects.member_dependents, conn, project_id, subject[1])
            if subject and subject[0] == "member"
            else None
        )
        public_pages.touch(
            conn, "project", project_id, removal=kind != "member_joined", others=others
        )
    elif kind in CARD_KINDS and project.public_page == "on":
        # The Board follows its cards: a new one adds, any other change may take one off.
        from maity_hub import public_pages

        public_pages.touch(conn, "project_views", project_id, removal=kind != "task_created")
        card_id = subject[1] if subject and subject[0] == "task" else payload.get("id")
        if isinstance(card_id, str) and _hides_ticker_entries(conn, kind, payload, card_id):
            # A card turning `security`, or a `security` card leaving `done`, takes its ticker
            # entries off the project's page: that page alone, at once. Every other change
            # waits for the snapshot worker; this transaction holds the project row
            # (hub/context/public-pages.md 721bcdfa).
            public_pages.touch(conn, "project", project_id, dependents=False)
        # The card's own page follows it like the Board (§16.9, "Card").
        if isinstance(card_id, str):
            public_pages.touch(conn, "card", card_id, removal=kind != "task_created")
    elif kind in NOTE_KINDS and project.public_page == "on" and subject and subject[0] == "task":
        # A card's notes are on its page (§16.9): a new one adds and a resolution changes its
        # state, which may wait for an `interval` run; an edit takes the old text off, so it
        # renders the page at once under either mode. The redaction of one renders the page
        # from `notes.redact`.
        from maity_hub import public_pages

        public_pages.touch(conn, "card", subject[1], removal=kind == "note_edited")
    if (
        kind in MEMBER_KINDS
        and project.public_page != "on"
        and subject
        and subject[0] == "member"
        and _shown_member_change(kind, payload)
    ):
        # Under `public_agents: all` an agent's membership in any project lists it on its
        # owner's page (§16.9, "A person's agents"); a public project's change reaches
        # that page above, as a dependent of the project's page.
        from maity_hub import public_people

        public_people.touch_owner_of(
            conn, subject[1], removal=kind != "member_joined", only_all=True
        )
    return seq, written


# The `changed` fields of a `member_updated` that no public page shows: the language, the
# line consent, and the availability (a dormant instance, the outage policy), which only
# changes who is online, and that waits for the snapshot (§16.9).
UNSHOWN_MEMBER_FIELDS = frozenset({"language", "line_consent", "dormant", "availability_policy"})


_HUMAN = f"{PREFIXES['human']}-"  # a human's principal id, as a `member:` token names it


def notification_recipients(
    audience: Sequence[str], conversation_id: str | None, payload: dict[str, Any]
) -> list[dict[str, Any]]:
    """The humans a message may make a notification of (§18.1), as `notification_recipient`
    rows without the event's columns: `chat` for a conversation's message whose audience names
    them, `mention` for one whose mentions name them. What `notifications.items._classify`
    tests exactly, read from the message as written; the migration's backfill reads the stored
    messages the same way."""
    chat = (
        {
            token.removeprefix("member:")
            for token in audience
            if isinstance(token, str) and token.startswith(f"member:{_HUMAN}")
        }
        if conversation_id is not None
        else set()
    )
    mention: set[str] = {
        m["member_id"]
        for m in payload.get("mentions") or []
        if isinstance(m, dict)
        and isinstance(m.get("member_id"), str)
        and m["member_id"].startswith(_HUMAN)
    }
    from maity_hub import mentions  # mentions counts its pings through this module

    if mentions.has_all(payload.get("mentions")):
        # `@all` in a group chat mentions every human participant (§8.6); the writer's own
        # row is left out where the items are read, as for every message of its own.
        mention |= chat
    return [
        {"human_id": human_id, "chat": human_id in chat, "mention": human_id in mention}
        for human_id in sorted(chat | mention)
    ]


def _shown_member_change(kind: str, payload: dict[str, Any]) -> bool:
    """Whether a membership event may change a public page. A join always may; an update
    that names its `changed` fields only when one of them is not in `UNSHOWN_MEMBER_FIELDS`;
    one that names none (a role, a handle, a bridge) is taken as one that may."""
    if kind != "member_updated":
        return True
    changed = payload.get("changed")
    if not isinstance(changed, list) or not changed:
        return True
    return bool(set(changed) - UNSHOWN_MEMBER_FIELDS)


def _hides_ticker_entries(
    conn: Connection, kind: str, payload: dict[str, Any], card_id: str
) -> bool:
    """Whether a card event may take a ticker entry off its project's page (§16.9): an entry
    names a card only while `public_cards.shown` holds, which reads the card's label and
    status. A new label, or a new status of a `security` card, may end that; a claim, a
    release, an assignment or a merge (into `done`, which only adds) never does. A new title
    changes the text of the card's decision entries, which the page builds from the card
    (`public_snapshot._text`), so it renders at once too. A hold is `moderation.apply`'s."""
    if kind == "task_updated":
        fields = payload.get("fields") or []
        if "label" in fields or "title" in fields:
            return True
        if "status" not in fields:
            return False
    elif kind == "task_reported":
        if payload.get("status_before") == payload.get("status_after"):
            return False
    else:
        return False
    label = conn.execute(select(t.card.c.label).where(t.card.c.id == card_id)).scalar()
    return (label or "").lower() == "security"


# The events of a membership: what a public page shows of the team follows them (§16.9).
MEMBER_KINDS = frozenset({"member_joined", "member_updated"})

# The events of a card: the Board of a public page follows them (§16.9).
CARD_KINDS = frozenset(
    {
        "task_created",
        "task_updated",
        "task_claimed",
        "task_released",
        "task_assigned",
        "task_reported",
        "task_merged",
    }
)

# The events of a card's notes: the card's public page follows them (§16.9).
NOTE_KINDS = frozenset({"note_added", "note_resolved", "note_edited"})

# The trusts that read every event of the project, a proxy included (§2.3, §8.2).
SEE_ALL_TRUSTS = ("owner", "admin")
# Kinds no agent reads, whatever its role or audience (§8.2): one names who shares an
# environment, which only the humans responsible may know; invitations are a human's
# business from issue to use, and never wake an agent (§3.4); so is a join's revocation (§3.1).
HUMANS_ONLY_KINDS = frozenset(
    {
        "shared_environment_detected",
        "join_revoked",
        "invitation_created",
        "invitation_revoked",
        "invitation_voided",
        "invitation_used",
        "invitation_declined",
    }
)


# What an agent with trust `outside` reads of the events the rules give it (§2.3 "Outside",
# §8.2): the events of a card it reads now and of that card's notes (`OUTSIDE_CARD_KINDS`), and
# the changes of its own membership and credentials (`OUTSIDE_OWN_KINDS`), and the ticker items
# the project's page shows (`OUTSIDE_TICKER`); no other kind, a kind added later included.
OUTSIDE_CARD_KINDS = CARD_KINDS | NOTE_KINDS
# An outsider's claim request on a card (§6.5): read as the card's events are, for a card the
# agent reads now, and only within their audience (the requesting instance). Their payload
# names no card field, so no card projection applies to them (`event_views.event_views`).
OUTSIDE_CLAIM_KINDS = frozenset({"claim_requested", "claim_declined"})
OUTSIDE_READ_KINDS = OUTSIDE_CARD_KINDS | OUTSIDE_CLAIM_KINDS
OUTSIDE_OWN_KINDS = MEMBER_KINDS | frozenset({"credential_revoked"})
OUTSIDE_CARD = "outside_card:"  # a card a reader with trust `outside` reads now (`hidden`)


def event_card(row: Any) -> str | None:
    """The card an event of `OUTSIDE_CARD_KINDS` is about: its subject, as `emit` writes it,
    else the payload's `id` or `task_id`."""
    if row.subject_type == "task" and row.subject_id:
        return str(row.subject_id)
    payload = row.payload or {}
    found = payload.get("id") if row.kind in CARD_KINDS else payload.get("task_id")
    return found if isinstance(found, str) else None


def _outside_cards(conn: Connection, rows: Sequence[Any], membership: Any) -> set[str]:
    """For a reader with trust `outside`, `outside_card:<id>` for each card the batch's card
    and note events name that it reads now (`public_cards.outside_clause`), decided in one
    statement on the cards' rows; nothing for any other reader."""
    if getattr(membership, "trust", None) != OUTSIDE:
        return set()
    named = {event_card(r) for r in rows if r.kind in OUTSIDE_READ_KINDS} - {None}
    if not named:
        return set()
    from maity_hub import public_cards  # the public pages' modules read events

    read = conn.execute(
        select(t.card.c.id, t.project.c.repository_public)
        .select_from(t.card.join(t.project, t.project.c.id == t.card.c.project_id))
        .where(t.card.c.id.in_(named), public_cards.outside_clause())
    ).all()
    return {f"{OUTSIDE_CARD}{row.id}" for row in read} | {
        f"{OUTSIDE_OBSERVABLE}{row.id}" for row in read if row.repository_public is True
    }


# A ticker item a reader with trust `outside` reads now (`hidden`): one the project's page shows
# (§16.9 "Recently", §17.5), so it reads at most what its owner reads from outside.
OUTSIDE_TICKER = "outside_ticker:"


def _outside_ticker(conn: Connection, rows: Sequence[Any], membership: Any) -> set[str]:
    """For a reader with trust `outside`, `outside_ticker:<seq>` for each live ticker item of
    the batch that the project's page shows now (`public_snapshot.shown_seqs`: its rule, its
    7 days and its 20 items), while the project has a page and the instance serves public
    pages (`public_projects.public_for_outsiders`); nothing for any other reader."""
    if getattr(membership, "trust", None) != OUTSIDE:
        return set()
    items = [r for r in rows if r.kind == "ticker" and not r.redacted]
    if not items:
        return set()
    from maity_hub import public_projects, public_snapshot  # the public pages read events

    project_ids = {r.project_id for r in items}
    shown = public_projects.public_for_outsiders(conn, project_ids)
    if not shown:
        return set()
    seqs: set[int] = set()
    for project in conn.execute(select(t.project).where(t.project.c.id.in_(shown))).all():
        seqs |= public_snapshot.shown_seqs(conn, project)
    return {f"{OUTSIDE_TICKER}{r.seq}" for r in items if r.seq in seqs}


# A card whose project's repository the hub last found public (`_outside_cards`): only there
# does a reader with trust `outside` read the probe's own events about it (`PROBE_KINDS`).
OUTSIDE_OBSERVABLE = "outside_observable:"
# The card events that exist only because the probe observed the forge (§6.6): a merge the
# probe saw. A report does not prove that the pull request it names is the reporter's, so on
# a repository not last seen public the event's existence would tell an outside reader
# whether any pull request it names merged (hub/context/probe.md).
PROBE_KINDS = frozenset({"task_merged"})


# What an agent with trust `outside` reads of its direct conversation with its owner (§9.1): its
# chat messages and their redactions and verdicts, of that conversation alone.
OUTSIDE_CHAT_KINDS = frozenset({"message", "event_redacted", "chat_verdict"})

# The request events an agent with trust `outside` reads (§7, "An outside asker"), of its own
# asks of its owner alone (`_outside_requests`): a personal request is never forwarded or
# claimed, and nothing else closes one.
OUTSIDE_REQUEST_KINDS = frozenset({"request_created", "request_answered", "request_withdrawn"})
# A request of the batch that reader asked of its owner (`inbox.outside_ask`), read once.
OUTSIDE_REQUEST = "outside_request:"


def _outside_requests(conn: Connection, rows: Sequence[Any], membership: Any) -> set[str]:
    """For a reader with trust `outside`, `outside_request:<id>` for each request the batch's
    request events name that it asked of its own owner, decided in one statement on the rows
    by `request_sql.outside_ask`, the SQL of `inbox.outside_ask`; nothing for any other reader."""
    from maity_hub import request_sql  # it reads `inbox`, whose imports read this module

    if getattr(membership, "trust", None) != OUTSIDE or membership.agent_id is None:
        return set()
    named = {
        r.subject_id
        for r in rows
        if r.kind in OUTSIDE_REQUEST_KINDS and r.subject_type == "request" and r.subject_id
    }
    if not named:
        return set()
    r = t.request.c
    found = conn.execute(
        select(r.id).where(r.id.in_(named), request_sql.outside_ask(membership))
    ).scalars()
    return {f"{OUTSIDE_REQUEST}{request_id}" for request_id in found}


def _outside_reads(row: Any, principal: str, hidden: frozenset[str], carried: bool) -> bool:
    """Whether a reader with trust `outside` reads `row` (§2.3 "Outside", §8.2): an event of a
    card it reads now (`_outside_cards`; its claim request's events, `OUTSIDE_CLAIM_KINDS`,
    included), but of `PROBE_KINDS` only while the hub last found the project's repository
    public, a change of its own membership or credentials, a ticker item the project's page
    shows (`_outside_ticker`), or an event of its direct conversation with its owner
    (`OUTSIDE_CHAT_KINDS`, §9.1), whose id is its own member id, or an event of a request it
    asked of its own owner (`OUTSIDE_REQUEST_KINDS`, `_outside_requests`, §7), but never through
    a bridge (`carried`); the rules after this one still decide by the audience."""
    if row.kind in OUTSIDE_REQUEST_KINDS:
        # Its own asks of its owner alone, never a member's request, nor through a bridge (§7).
        return (
            not carried
            and row.subject_type == "request"
            and f"{OUTSIDE_REQUEST}{row.subject_id}" in hidden
        )
    if row.kind == "ticker":
        # Only what the project's page shows, never through a bridge (§17.5).
        return not carried and f"{OUTSIDE_TICKER}{row.seq}" in hidden
    if row.kind in OUTSIDE_CHAT_KINDS and row.conversation_id is not None:
        # No bridge reads or wakes on the outsider's chat (§9.1), as no bridge calls its routes
        # (`access.refuse_outside_call`): its events read through `for` or `Maity-For` neither.
        return not carried and bool(row.conversation_id == principal)
    if row.kind in OUTSIDE_READ_KINDS:
        card_id = event_card(row)
        if row.kind in PROBE_KINDS and f"{OUTSIDE_OBSERVABLE}{card_id}" not in hidden:
            return False
        return card_id is not None and f"{OUTSIDE_CARD}{card_id}" in hidden
    if row.kind == AGENT_CHAT_KIND:
        # The agent it names, never through a bridge (§8.2): its payload is a pointer into a
        # chat that is no project's, so the project's text does not reach it this way.
        return not carried and f"member:{principal}" in (row.audience or [])
    if row.kind == "chat_rules_changed":
        # The one written for an agent chat (§9.6, "Rules per side"): it names the agent
        # chats, which are no project's, and its own owner's entry. The one of a project's
        # chats stays unread, as the chats it is about are.
        return (
            not carried
            and "agent_chats" in (row.payload or {})
            and f"member:{principal}" in (row.audience or [])
        )
    if row.kind in OUTSIDE_OWN_KINDS:
        if row.subject_type == "member":
            return bool(row.subject_id == principal)
        return f"member:{principal}" in (row.audience or [])
    return False


# Kinds a bridge's read for an agent (`carried`, §2.3) never reads nor wakes on: the rules the
# agent's owner set for it (§9.6) and a mention from a chat across projects, whose payload
# names that chat's title (§9.5).
CARRIED_EXCLUDED = frozenset({"chat_rules_changed", "cross_chat_mention", "agent_chat_message"})
# The pointer to a message of an agent chat (§9.8, "Wake"): read by the agent it names alone,
# with trust `outside` too, since it carries no text of the project, and it wakes that agent.
AGENT_CHAT_KIND = "agent_chat_message"


def hidden_redactions(
    conn: Connection, rows: Sequence[Any], membership: Any = None
) -> frozenset[str]:
    """What a batch needs read once to judge its rows (§8.5, §17.5):
    - the `subject_id`s of `event_redacted` that name an event of a humans-only kind,
      as unreadable to agents as the event they redact;
    - `notice:<seq>` for each `event_redacted` whose subject is a ticker item: it is
      shaped like the item and never wakes;
    - with `membership`, `ticker:<seq>` for each decision item, and for the notice of
      one, whose request it may not read now: no item, no placeholder, no notice;
    - with a human's `membership`, `owns:<agent id>` for each agent it owns that a group
      chat's event in the batch names, waiting or not, or that a free work message holds
      (`held:`): the owner reads along (§9.2, §9.6);
    - with `membership`, `watching:<seq>` for each event its private list holds it on (§6.4);
    - with `membership`, `restricted:<seq>` for each `restricted_changed` it reads now: on
      the event's private list and in the project's restricted-access set (§6.4);
    - `circle:<seq>` for each jour fixe event of a round or series with `circle: owner`:
      it reaches only its audience, never an owner's or admin's see-all (§20.1, §20.7);
    - `outside:<conversation>` for each thread of such a round whose `circle_owner` the
      human is not: owning an agent in it does not let them read along (§20.5);
    - with a `membership` with trust `outside`, `outside_card:<id>` for each card a card or
      note event of the batch names that it reads now (§2.3 "Outside", `_outside_cards`),
      and `outside_ticker:<seq>` for each ticker item the project's page shows now
      (§17.5, `_outside_ticker`), and `outside_request:<id>` for each request it asked of
      its own owner that a request event of the batch names (§7, `_outside_requests`)."""
    hidden = {f"ticker:{seq}" for seq in ticker_read.withheld(conn, rows, membership)}
    hidden |= _outside_cards(conn, rows, membership)
    hidden |= _outside_requests(conn, rows, membership)
    hidden |= _outside_ticker(conn, rows, membership)
    hidden |= {f"watching:{seq}" for seq in watched_seqs(conn, rows, membership)}
    hidden |= {f"restricted:{seq}" for seq in restricted.readable_seqs(conn, rows, membership)}
    hidden |= _owned_in_chats(conn, rows, membership)
    hidden |= _owners_circles(conn, rows)
    hidden |= _outside_rounds(conn, rows, membership)
    # Only an event's redaction names a seq; a round's (§20.8) names the round.
    seqs = {
        int(r.subject_id)
        for r in rows
        if r.kind == "event_redacted" and r.subject_type == "event" and r.subject_id
    }
    if not seqs:
        return frozenset(hidden)
    subjects = conn.execute(select(t.event).where(t.event.c.seq.in_(seqs))).all()
    # Redacting an event of an owner's round is as private as that event (§20.8).
    marked = _owners_circles(conn, subjects)
    hidden |= {
        f"circle:{r.seq}"
        for r in rows
        if r.kind == "event_redacted" and f"circle:{r.subject_id}" in marked
    }
    for subject in subjects:
        if subject.kind in HUMANS_ONLY_KINDS:
            hidden.add(str(subject.seq))
        if subject.kind == "ticker":
            hidden.add(f"notice:{subject.seq}")
    hidden |= {f"ticker:{seq}" for seq in ticker_read.withheld(conn, subjects, membership)}
    return frozenset(hidden)


def _jour_fixe_ref(row: Any) -> tuple[str | None, str | None]:
    """The round and the series a jour fixe event concerns, from its payload or subject."""
    payload = getattr(row, "payload", None) or {}
    kind = getattr(row, "kind", "") or ""
    if not (kind.startswith("jour_fixe_") or "round_id" in payload or "jour_fixe" in payload):
        return None, None
    found = payload.get("jour_fixe")
    marker: dict[str, Any] = found if isinstance(found, dict) else {}
    round_id = payload.get("round_id") or marker.get("round_id")
    if round_id is None and getattr(row, "subject_type", None) == "jour_fixe":
        round_id = row.subject_id
    return round_id, payload.get("series_id")


def _owners_circles(conn: Connection, rows: Sequence[Any]) -> set[str]:
    """`circle:<seq>` for the jour fixe events of an owner's round or series (§20.7): a round
    is judged by the `config` it opened with, so it stays private after its series goes."""
    refs = {r.seq: _jour_fixe_ref(r) for r in rows if getattr(r, "seq", None) is not None}
    refs.update(_tombstoned_request_rounds(conn, rows, refs))
    round_ids = {rid for rid, _ in refs.values() if rid}
    series_ids = {sid for rid, sid in refs.values() if sid and not rid}
    owners: set[str] = set()
    if round_ids:
        for rid, config in conn.execute(
            select(t.jour_fixe_round.c.id, t.jour_fixe_round.c.config).where(
                t.jour_fixe_round.c.id.in_(round_ids)
            )
        ):
            if (config or {}).get("circle") == "owner":
                owners.add(rid)
    if series_ids:
        owners |= set(
            conn.execute(
                select(t.jour_fixe_series.c.id).where(
                    t.jour_fixe_series.c.id.in_(series_ids),
                    t.jour_fixe_series.c.circle == "owner",
                )
            ).scalars()
        )
    return {
        f"circle:{seq}"
        for seq, (rid, sid) in refs.items()
        if (rid and rid in owners) or (not rid and sid in owners)
    }


def _tombstoned_request_rounds(
    conn: Connection, rows: Sequence[Any], refs: dict[int, tuple[str | None, str | None]]
) -> dict[int, tuple[str | None, str | None]]:
    """The round of each redacted event about a request that a round filed (§20.6), read from
    the request in one statement: the tombstone replaced the payload that named the round
    (§8.5, §20.8), and it is never read through the see-all of owners and admins (§20.7)."""
    asked: dict[int, str] = {}
    for r in rows:
        seq = getattr(r, "seq", None)
        if (
            seq is not None
            and getattr(r, "redacted", False)
            and getattr(r, "subject_type", None) == "request"
            and getattr(r, "subject_id", None)
            and refs.get(seq) == (None, None)
        ):
            asked[seq] = r.subject_id
    if not asked:
        return {}
    rounds = {
        request_id: (marker or {}).get("round_id")
        for request_id, marker in conn.execute(
            select(t.request.c.id, t.request.c.jour_fixe).where(
                t.request.c.id.in_(set(asked.values())), t.request.c.jour_fixe.isnot(None)
            )
        )
    }
    return {seq: (rounds[rid], None) for seq, rid in asked.items() if rounds.get(rid)}


def _outside_rounds(conn: Connection, rows: Sequence[Any], membership: Any) -> set[str]:
    if membership is None or membership.human_id is None:
        return set()
    chats = {r.conversation_id for r in rows if (r.conversation_id or "").startswith("cnv-")}
    if not chats:
        return set()
    found = conn.execute(
        select(t.jour_fixe_round.c.conversation_id, t.jour_fixe_round.c.config).where(
            t.jour_fixe_round.c.conversation_id.in_(chats)
        )
    ).all()
    return {
        f"outside:{chat}"
        for chat, config in found
        if (config or {}).get("circle") == "owner"
        and (config or {}).get("circle_owner") != membership.human_id
    }


def _owned_in_chats(conn: Connection, rows: Sequence[Any], membership: Any) -> set[str]:
    if membership is None or membership.human_id is None:
        return set()
    named = {
        chat_agent(token)
        for r in rows
        if r.conversation_id is not None and r.conversation_id.startswith("cnv-")
        for token in (r.audience or [])
        if chat_agent(token)
    } | {held_agent(token) for r in rows for token in (r.audience or []) if held_agent(token)}
    if not named:
        return set()
    owned = conn.execute(
        select(t.agent_profile.c.id).where(
            t.agent_profile.c.id.in_(named), t.agent_profile.c.owner_id == membership.human_id
        )
    ).scalars()
    return {f"owns:{agent_id}" for agent_id in owned}


def chat_agent(token: Any) -> str:
    """The agent a group chat's audience token names, `member:agt-…` or a waiting agent's
    `waiting:agt-…` (§9.6), whose owner reads along by it; else ``."""
    if not isinstance(token, str):
        return ""
    for prefix in ("member:", "waiting:"):
        if token.startswith(f"{prefix}agt-"):
            return token.removeprefix(prefix)
    return ""


def held_agent(token: Any) -> str:
    """The agent a free work message's `held:agt-…` token names (§9.6), whose owner reads it
    along by it; else ``."""
    if isinstance(token, str) and token.startswith("held:agt-"):
        return token.removeprefix("held:")
    return ""


def held_for(row: Any, principal: str) -> bool:
    """A free work message holds `principal` back (§9.6): no token reaches it for this one.
    Read from the audience, not the payload: a redaction replaces the payload, and the
    `event_redacted` and `attachment_deleted` of a held message copy its audience."""
    return f"held:{principal}" in (row.audience or ())


def _names_team(audience: list[str], principal: str) -> bool:
    """`member:<id>`, or `instance:<id>#…`: one instance's token is readable by its whole
    team (§8.2)."""
    team = f"instance:{principal}#"
    return f"member:{principal}" in audience or any(
        isinstance(token, str) and token.startswith(team) for token in audience
    )


class CarriedRow:
    """A served agent's membership row as its bridge reads it (`Maity-For`, `for`, §2.3):
    every column as the row has it but `trust`, which is the agent's without what `owner` and
    `admin` add, as `access.Membership.trust` reads it, so that no read through a bridge
    serves the admin team's see-all; and as the reader's hidden windows those of the agent and
    of the bridge's own membership (§6.2), so that a bridge reads nothing of a window it was
    hidden from by reading for an agent. Only `windows_of` reads `reader_windows`; the
    row's own `isolation_windows`, as the member view shows it, stays the agent's."""

    __slots__ = ("_row", "reader_windows")
    # A bridge's read: `ticker_read.RequestReader` withholds the governance scopes from it, as
    # `access.Membership.may` does for a bridged call (§2.3).
    bridged_read = True

    def __init__(self, row: Any, bridge_windows: Sequence[dict[str, int]]) -> None:
        own: list[dict[str, int]] = list(getattr(row, "isolation_windows", None) or [])
        self._row = row
        self.reader_windows = own + [w for w in bridge_windows if w not in own]

    @property
    def trust(self) -> str:
        return bridged_trust(self._row.trust)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._row, name)


def bridged_trust(trust: str) -> str:
    """A trust as a bridge's call for an agent holds it (§2.3): never `owner` or `admin`."""
    return "member" if trust in SEE_ALL_TRUSTS else trust


def carried_row(row: Any, bridge_windows: Sequence[dict[str, int]] = ()) -> Any:
    """`row` as read through a bridge, with these windows of the bridge's own (`CarriedRow`)."""
    if isinstance(row, CarriedRow):
        row = row._row
    return CarriedRow(row, bridge_windows)


def windows_of(membership: Any) -> list[dict[str, int]]:
    """The reader's effective hidden windows (§6.2): its own `isolation_windows`, and for a
    bridge's read for an agent the bridge's too (`CarriedRow`). A reader that is no
    membership row has none. Every read that hides a window asks this one function."""
    if isinstance(membership, CarriedRow):
        return membership.reader_windows
    found: list[dict[str, int]] = getattr(membership, "isolation_windows", None) or []
    return found


def in_window(row: Any, membership: Any) -> bool:
    """The event lies in one of the reader's hidden windows (§6.2). `row.seq` is read only
    for a reader with windows: `readable_by` asks this of every event."""
    return bool(windows_of(membership)) and seq_in_window(row.seq, membership)


def seq_in_window(seq: int, membership: Any) -> bool:
    """`seq` lies in one of the reader's hidden windows (§6.2): also what a copy of an event
    kept elsewhere, such as a jour fixe round's statement and posts, is hidden by."""
    windows = windows_of(membership)
    return bool(windows) and any(w["from_seq"] <= seq <= w["to_seq"] for w in windows)


def outside_windows(membership: Any) -> Any:
    """SQL for the events the reader may read besides its hidden windows, or `None`."""
    windows = windows_of(membership)
    if not windows:
        return None
    return and_(*(not_(t.event.c.seq.between(w["from_seq"], w["to_seq"])) for w in windows))


def window_times(conn: Connection, project_id: str, membership: Any) -> list[tuple[Any, Any]]:
    """Each hidden window of the reader as the times of its first and last event: what a card's
    history, which is not an event, hides by `at` (§6.2, §6.15)."""
    found = []
    for window in windows_of(membership):
        first = conn.execute(
            select(t.event.c.at)
            .where(t.event.c.project_id == project_id, t.event.c.seq >= window["from_seq"])
            .order_by(t.event.c.seq)
            .limit(1)
        ).scalar()
        last = conn.execute(
            select(t.event.c.at)
            .where(t.event.c.project_id == project_id, t.event.c.seq <= window["to_seq"])
            .order_by(t.event.c.seq.desc())
            .limit(1)
        ).scalar()
        if first is not None and last is not None:
            found.append((first, last))
    return found


def outside_window_times(conn: Connection, project_id: str, membership: Any, column: Any) -> Any:
    """SQL for the rows whose time `column` lies outside every hidden window of the reader
    (`window_times`), or `None` without a window: what a listing of things that are no event
    (a card's history and notes, a restricted text's entries) hides (§6.2)."""
    times = window_times(conn, project_id, membership)
    if not times:
        return None
    return and_(*(or_(column < start, column > end) for start, end in times))


def is_isolated(membership: Any) -> bool:
    """An isolated agent member (§6.2)."""
    return _isolated(membership)


def _isolated(membership: Any) -> bool:
    """An isolated agent member (§6.2); a reader that is no membership row, such as an owner
    outside the project, is none."""
    return (
        getattr(membership, "agent_id", None) is not None
        and getattr(membership, "isolated_since", None) is not None
    )


def readable_by(
    row: Any,
    membership: Any,
    principal: str,
    hidden: frozenset[str] = frozenset(),
    *,
    carried: bool = False,
) -> bool:
    """§8.2: audience `all`, `member:<id>` or an instance of it, `role:<role>`, or one's
    own; owners and admins read every event of the project. `carried` is a bridge's read for
    the agent (`Maity-For`, §2.3), which reads as the agent without what `owner` and `admin`
    add (`bridged_trust`) and never `CARRIED_EXCLUDED`, and hides the bridge's own windows too
    (`windows_of`, §6.2). A `CarriedRow` is such a read whatever `carried` says."""
    carried = carried or isinstance(membership, CarriedRow)
    trust = bridged_trust(membership.trust) if carried else membership.trust
    if _isolated(membership):
        return False  # an isolated agent is left out of every audience (§6.2)
    if in_window(row, membership):
        return False  # as if it had never been a member then, whatever its trust (§8.2)
    if trust == OUTSIDE and not _outside_reads(row, principal, hidden, carried):
        # An agent with trust `outside` reads, of what the rules below give it, only the
        # events of a card it reads now and of its own membership (§2.3 "Outside"), its own
        # events included: what it wrote on a card hides with the card.
        return False
    if trust == OUTSIDE and row.kind == "ticker":
        # What the project's page shows, as its owner reads it from outside (§17.5, §16.9):
        # a decision on a card with a page of its own too, which names no `all`. An item
        # written while manual posts still held agents stays unread by an agent it held.
        return not held_for(row, principal)
    if row.kind == restricted.KIND:
        # Its private list intersected with the set at this read, and nothing else: not the
        # see-all of owners and admins, not its actor once out of the set (§6.4).
        return f"restricted:{row.seq}" in hidden
    audience = row.audience or []
    humans_only = row.kind in HUMANS_ONLY_KINDS or (
        row.kind == "event_redacted" and row.subject_id in hidden
    )
    if humans_only and membership.agent_id is not None:
        return False
    if row.kind == "ticker" and f"ticker:{row.seq}" in hidden:
        return False  # a decision whose request it may not read: no item at all (§17.5)
    if row.kind == "event_redacted" and f"ticker:{row.subject_id}" in hidden:
        return False  # nor the notice of its removal
    if row.kind == "ticker_subscription_changed":
        # The member's own business, and the human owners' and admins' (§17.12).
        return (row.payload or {}).get("member_id") == principal or (
            membership.agent_id is None and trust in SEE_ALL_TRUSTS
        )
    if row.kind in CARRIED_EXCLUDED and carried:
        # The rules an owner sets are for its own agent: a bridge serving it across owners
        # (§2.3) neither reads nor wakes on their change (§9.6). A mention from a chat across
        # projects carries that chat's title, which is the agent's and its owner's (§9.5):
        # the bridge neither reads nor wakes on it either. The unread nudge below makes no such
        # promise; a bridge reads it for the agent as the agent would.
        return False
    if row.kind in ("cross_chat_mention", "chat_unread", "chat_rules_changed", AGENT_CHAT_KIND):
        # The agent it names, and nobody else: not the author, not an admin's see-all (§9.5);
        # the unread nudge names a group chat's title, which the see-all does not read (§9.2);
        # a change of the rules its owner set is the agent's alone, not its owner's (§9.6);
        # the pointer to a message of an agent chat says that one was delivered there, which
        # is the agent's and no project's, not its owner's through the project either (§9.8).
        return _names_team(audience, principal)
    if row.actor_membership == membership.id:
        return True
    if held_for(row, principal):
        return False  # held for its owner's yes: not `all`, a role or a trust either (§9.6)
    if any(f"owns:{held_agent(token)}" in hidden for token in audience if held_agent(token)):
        return True  # the owner of an agent held for it reads it along (§9.6)
    if row.conversation_id is not None:
        # A conversation is its two parties' or participants' alone, admins included;
        # the owner of an agent a group chat's event names reads along (§9.2). An
        # instance's token is its whole team's (§8.2).
        return (
            _names_team(audience, principal)
            or (
                f"outside:{row.conversation_id}" not in hidden
                and any(f"owns:{chat_agent(token)}" in hidden for token in audience)
            )
            # A round's thread names `trust:owner`: every human owner reads along (§20.5).
            or (
                "trust:owner" in audience
                and membership.agent_id is None
                and membership.trust == "owner"
            )
        )
    if trust in SEE_ALL_TRUSTS and f"circle:{row.seq}" not in hidden:
        return True  # an owner's jour fixe reaches only its own audience (§20.7)
    return (
        "all" in audience
        or _names_team(audience, principal)
        or f"watching:{row.seq}" in hidden
        or bool(tokens_of(trust, membership.role, membership.role_base) & set(audience))
    )


def read(
    conn: Connection,
    project_id: str,
    membership: Any,
    principal: str,
    after: int,
    limit: int,
    *,
    chat_windows: dict[str, int] | None = None,
    until: int | None = None,
    carried: bool = False,
) -> tuple[list[Any], int, bool]:
    """Readable events after `after` (and up to `until`, when given), oldest first: (rows,
    highest seq examined, truncated).
    With `chat_windows` (the resume packet, §5.2: each group chat the member is in now,
    and the seq its current stay's window starts after), a group chat's message is kept
    only when it mentions `principal` and lies in that window; any other is passed over
    and does not count against `limit`. `carried`: a bridge's read for the agent
    (`readable_by`)."""
    from maity_hub import mentions  # mentions counts its pings through this module

    def wanted(row: Any, hidden: frozenset[str]) -> bool:
        if (
            chat_windows is not None
            and row.kind == "chat_verdict"
            and (row.payload or {}).get("author") != principal
        ):
            return False  # in the packet only for the member whose message it names (§5.2, §9.7)
        if chat_windows is not None and _group_chat(row) and row.kind == "message":
            window = chat_windows.get(row.conversation_id)
            mentioned = (row.payload or {}).get("mentions") or []
            if window is None or row.seq <= window:
                return False
            # An `@all` mentions every participant it reached, the writer not (§8.6).
            own = row.actor_membership == getattr(membership, "id", None)
            if not mentions.reaches(mentioned, principal, row.audience, own=own):
                return False
        return readable_by(row, membership, principal, hidden, carried=carried)

    scope = t.event.c.project_id == project_id
    if until is not None:
        scope = scope & (t.event.c.seq <= until)
    return _scan(conn, scope, wanted, after, limit, membership)


def _scan(
    conn: Connection,
    scope: ColumnElement[bool],
    readable: Callable[[Any, frozenset[str]], bool],
    after: int,
    limit: int,
    membership: Any = None,
) -> tuple[list[Any], int, bool]:
    found: list[Any] = []
    examined = after
    while True:
        batch = conn.execute(
            select(t.event)
            .where(scope, t.event.c.seq > examined)
            .order_by(t.event.c.seq)
            .limit(500)
        ).all()
        hidden = hidden_redactions(conn, batch, membership)
        for row in batch:
            if readable(row, hidden):
                if len(found) == limit:
                    return found, found[-1].seq, True
                found.append(row)
            examined = row.seq
        if len(batch) < 500:
            return found, examined, False


# Readable by everyone they name, but never a reason to wake (§8.2): what a project
# shows changed, nothing anybody has to act on. Memory is read on the next resume (§19.3).
NON_WAKING = frozenset(
    {
        "project_updated",
        "avatar_changed",
        "memory_added",
        "memory_deleted",
        "soul_changed",
        "briefing_changed",  # the next resume carries the new text (§6.28)
        "request_claimed",  # a claim wakes nobody (§7)
        "request_action_used",  # the record of a proxy's call; its owner already said go (§2.3)
        "keep_the_why_acknowledged",  # the owner's and the admins' record only (§6.23)
        "attachment_deleted",  # a deleted file wakes nobody (§8.7)
        "jour_fixe_skipped",  # a skip and a series change wake nobody (§20.9)
        "jour_fixe_series_changed",
        "maintenance_cancelled",  # nothing to plan around any more (§16.12)
        "forge_identity_changed",  # who pushes as whom, read at the next wake-up (§11.8)
        # A not-listening episode's start and end: its boss is woken only by
        # `member_not_listening_escalated`, 30 minutes on (§5.3).
        "member_not_listening",
        # A duty's end and its change are read, never work (§21.5): only `duty_due` wakes the
        # holder, and `duty_escalated` its target (`wakes`).
        "duty_done",
        "duty_skipped",
        "duty_missed",
        "duty_changed",
    }
)


ROUND_THREAD_KINDS = frozenset({"message", "conversation_created", "conversation_updated"})


def runner_reads(row: Any, runner_id: str) -> bool:
    """§15.8: addressed to the runner by audience, and not caused by the runner itself;
    `all` never reaches a runner."""
    return f"runner:{runner_id}" in (row.audience or []) and row.actor_runner_id != runner_id


def read_for_runner(
    conn: Connection, project_ids: Sequence[str], runner_id: str, after: int, limit: int
) -> tuple[list[Any], int]:
    """The runner's events after `after` over its projects: (rows, highest seq examined)."""
    if not project_ids:
        return [], after
    rows, examined, _ = _scan(
        conn,
        t.event.c.project_id.in_(project_ids),
        lambda row, _hidden: runner_reads(row, runner_id),
        after,
        limit,
    )
    return rows, examined


# What still wakes a supervised session though addressed only to `all` (§15.11).
SUPERVISED_ALL_WAKES = frozenset({"state_changed", "policy_changed", "rules_changed"})

# A change everyone's addressing depends on: `member_updated` naming one of these still wakes
# the whole project; any other wakes only the member and the coordinators (§8.2).
ADDRESSING_CHANGES = frozenset({"reports_to", "owner_id"})


# Readable by everyone through `all`, but woken only through their other tokens: a linked
# issue's new title or a commit's checks are something the board shows; the holder is woken
# by `member:` when the state changed or `ahead` turned `true` (§8.2, §6.13).
ALL_READS_ONLY = frozenset({"link_observed"})


def _wakes_everyone(row: Any) -> bool:
    """`all` in the audience wakes, except on a kind in ALL_READS_ONLY and on a
    `member_updated` that moves no address."""
    if row.kind in ALL_READS_ONLY:
        return False
    if row.kind != "member_updated":
        return True
    payload = row.payload or {}
    return bool(ADDRESSING_CHANGES & set(payload.get("changed") or ())) or bool(
        payload.get("removed_at")
    )


# Presence events whose audience wakes only in part (§8.2, §6.12, §5.3; `_presence_waking`).
# `session_model_changed`, the third presence kind under the same rule, has its branch in `wakes`.
PRESENCE_KINDS = frozenset({"member_availability_changed", "session_paused"})


def _presence_waking(row: Any) -> list[str]:
    """The tokens of a presence event's audience that wake; the audience itself is unchanged.

    `member_availability_changed`: all of them while the cover policy leaves the member's work
    with nobody, `cover` `none_available`, or with the member, `wait`, while it holds open
    claims, and within the grace (`null`), since the hub writes no event when the grace ends;
    none under `substitute` (the substitute and the boss get `cover_started`) nor under `wait`
    without open claims. `session_paused`: the paused member's own token always, the member it
    reports to only while the member holds open claims, `trust:admin` never. The claims are the
    ones recorded at write (`claims_held`); a row without a record wakes as before (the balance
    note: an empty wake is better than a missed one)."""
    audience = [token for token in (row.audience or []) if isinstance(token, str)]
    held = getattr(row, "claims_held", None) is not False
    if row.kind == "member_availability_changed":
        cover = (row.payload or {}).get("cover")
        if cover is None or cover == "none_available" or (cover == "wait" and held):
            return audience
        return []
    member = getattr(row, "subject_id", None)
    own = [
        token
        for token in audience
        if token == f"member:{member}" or token.startswith(f"instance:{member}#")
    ]
    boss = [token for token in audience if token.startswith("member:") and token not in own]
    return own + boss if held else own


class _WithAudience:
    """An event row read with only some of its audience, for the wake rule alone."""

    def __init__(self, row: Any, audience: list[str]) -> None:
        self._row = row
        self._audience = audience

    def __getattr__(self, name: str) -> Any:
        return self._audience if name == "audience" else getattr(self._row, name)


def wakes(
    row: Any,
    membership: Any,
    principal: str,
    instance: str | None = None,
    credential_id: str | None = None,
    supervised: bool = False,
    dormant: bool = False,
    carried: bool = False,
    watched: frozenset[int] = frozenset(),
    outside: bool = False,
) -> bool:
    """§8.2 wake-relevant: addressed to the reader by audience (or a conversation naming
    it), and not caused by the reader's own membership. Seeing everything as an owner or
    admin never wakes, and neither does a kind in NON_WAKING.

    For an agent instance: its own `instance:` token wakes it, also when a sibling of its
    team caused the event, never when it did itself. A team addressed by `member:` or
    `role:` whose wake rule narrowed the event (`row.wakes`) wakes only the chosen
    instances; `all` and a conversation are never narrowed.

    A session a runner supervises is not woken by `all`, but for SUPERVISED_ALL_WAKES:
    each wake is a model run there (§15.11). `all` beside another member's term (a
    sender's own) is still `all`.

    `carried` is a bridge's read for the agent (§2.3): without an instance of its own it reads
    as the `member:` token, so an instance mention or a direct message to one instance does
    not wake it.

    `watched`: the events the reader's private watcher list holds it on (`watched_seqs`), which
    wake it as its `member:` token would (§6.4).

    `outside`: the reader is an agent `own_approvals.outside_agent` counts as outside, which a
    `task_merged` never wakes as the done authority through a role (§2.3); the caller asks,
    since this filter reads no database.

    A `task_reported` or `task_merged` with a `wake_target` (`review_wake.target`) wakes, of
    the agents it reaches through the reviewing role alone, only that one; every other way it
    reaches a reader is as before (§8.2, `_review_narrowed`).

    A presence event wakes only where the cover policy leaves a person something to do: a
    `member_availability_changed` or `session_paused` through part of its audience
    (`_presence_waking`), a `session_model_changed` its boss only while the instance holds open
    claims (`claims_held`, recorded at write) (§8.2, §6.12, §5.3)."""
    if row.kind in NON_WAKING or _isolated(membership) or held_for(row, principal):
        return False
    if row.kind == "member_updated" and (row.payload or {}).get("changed") == ["language"]:
        return False  # read at the next wake-up, never a reason for one (§6.2)
    from maity_hub import holder_stalled  # holder_stalled writes events itself

    if row.kind in holder_stalled.KINDS:
        # A holder that stops (§6.5): the member the agent reports to re-routes; the admins,
        # the owner and the holding instance itself only read, so its `instance:` token never
        # makes such an event wait for it (§8.2).
        # Before the dormant rule: that one wakes by the instance token, which here is the
        # holder's, never a reason to wake (a dormant boss is woken by its own token only).
        if (
            dormant
            or membership.agent_id is None
            or f"member:{principal}" not in (row.audience or [])
        ):
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind in PRESENCE_KINDS:
        # Presence wakes only where the cover policy leaves a person something to do (§8.2,
        # §6.12, §5.3): of the audience, only these tokens wake; every reader still reads it.
        waking = _presence_waking(row)
        if not waking:
            return False
        row = _WithAudience(row, waking)
    if dormant:
        # A dormant instance (§6.17) is woken by its own token alone: not by `all`, the team's
        # tokens, a group chat's messages, nor under a runner by the supervised set. The
        # actor rule is the ordinary one: what it caused itself never wakes it.
        own = instance is not None and f"instance:{principal}#{instance}" in (row.audience or [])
        if row.actor_membership == membership.id:
            return own and row.actor_credential_id != credential_id
        return own
    if row.kind == restricted.KIND:
        # A card's change wakes the agents on its list that are in the set, as a `member:`
        # token does, never the writer's own; a change of the set wakes nobody (§6.4).
        if (row.payload or {}).get("task_id") is None or row.actor_membership == membership.id:
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind == "task_merged":
        return _merge_wakes(row, membership, principal, instance, outside)
    if row.kind == "member_not_listening_escalated":
        # An episode still open 30 minutes on wakes the member the agent reports to, so it
        # can re-route, and of a team only the instances its wake rule chose; the copies to
        # the admins and the owner wake nobody, nor does the episode's start or end
        # (NON_WAKING) (§5.3, §8.2). Humans hear of it through the owner's digest.
        if membership.agent_id is None or f"member:{principal}" not in (row.audience or []):
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind == "duty_escalated":
        # It wakes its one target, of a team the instances its wake rule chose; the holder
        # reads it in its `member:` and is not woken by it (§21.3, §8.2). A human target is
        # told by the inbox request the escalation files, never woken by the event itself.
        holder = ((row.payload or {}).get("holder") or {}).get("member_id")
        if (
            membership.agent_id is None
            or principal == holder
            or f"member:{principal}" not in (row.audience or [])
        ):
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind == "session_model_changed":
        # Like the escalation above: the member the agent reports to re-routes, the admins
        # and the owner only read (§5.3, §8.2); and only while the instance holds open claims,
        # as recorded at write (`claims_held`; none recorded wakes as before).
        if (
            membership.agent_id is None
            or f"member:{principal}" not in (row.audience or [])
            or getattr(row, "claims_held", None) is False
        ):
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind == "ticker":
        # An agent with trust `outside` reads an item only as the page shows it and is woken by
        # none, also by an item stored before with its token and a waking reason (§17.5).
        if getattr(membership, "trust", None) == OUTSIDE:
            return False
        return ticker_read.wakes(row, principal, instance)
    if row.kind in ROUND_THREAD_KINDS and (row.payload or {}).get("jour_fixe"):
        # A round's thread, its statement and its posts wake nobody: each step wakes its
        # eligible members once (§20.5).
        return False
    if row.kind == "jour_fixe_reported":
        # The report wakes each agent on the series' report list once, at the instance its
        # team's rule selected; `all` and the round's readers read it unwoken (§20.9).
        own = instance is not None and f"instance:{principal}#{instance}" in (row.audience or [])
        return own and row.actor_membership != membership.id
    if row.kind == "chat_verdict":
        # It wakes the message's author when that is an agent, as a reply would, by its
        # team's `wake` rule (§6.18), and nobody else of the chat (§9.7). A redacted one
        # names no author any more and wakes nobody.
        if (
            membership.agent_id is None
            or (row.payload or {}).get("author") != principal
            or f"member:{principal}" not in (row.audience or [])
            or row.actor_membership == membership.id
        ):
            return False
        chosen = (row.wakes or {}).get(principal)
        return chosen is None or instance is None or instance in chosen
    if row.kind == "request_forwarded":
        # Only a forward to a member wakes, and only that member; an opening to the
        # admins wakes no agent, it would wake every admin agent at once (§7).
        payload = row.payload or {}
        return (
            payload.get("holder") == principal
            and payload.get("step", {}).get("action") == "forwarded"
        )
    if membership.agent_id is not None and _group_chat(row):
        # An agent in a group chat is woken by a message that mentions it, by nothing
        # else there: being added is not work, and every message waking every agent
        # would loop two agents answering each other (§9.2).
        # An instance mention wakes that instance only (§8.6): the one named, or the one that
        # replaced it, whose token the write put in the audience (§8.2).
        mentioned = (row.payload or {}).get("mentions") or []
        resolved = instance is not None and f"instance:{principal}#{instance}" in (
            row.audience or []
        )
        from maity_hub import mentions  # mentions counts its pings through this module

        if (
            row.kind == "message"
            and row.actor_membership != membership.id
            and getattr(membership, "trust", None) != OUTSIDE  # in no group chat (§2.3)
            and mentions.has_all(mentioned)
            and f"member:{principal}" in (row.audience or [])
        ):
            # `@all` (§8.6) wakes each participant it reached as a mention of the agent
            # would, not of an instance: the writer's team not, a waiting agent's token
            # being `waiting:` (§9.6); a dormant instance returned above.
            return True
        return row.kind == "message" and any(
            m.get("member_id") == principal
            and (
                m.get("instance") is None
                or (instance is None and not carried)
                or m["instance"] == instance
                or resolved
            )
            for m in mentioned
        )
    audience = row.audience or []
    own = instance is not None and f"instance:{principal}#{instance}" in audience
    if row.actor_membership == membership.id:
        return own and row.actor_credential_id != credential_id
    if own:
        return True
    if row.conversation_id == principal and (row.payload or {}).get("to_instance") is not None:
        # A direct chat message that names an instance wakes that one only (§9.1); without one
        # it goes on to the team's wake rule below (§6.18).
        return instance is None and not carried
    if (
        "all" in audience
        and _wakes_everyone(row)
        and (not supervised or row.kind in SUPERVISED_ALL_WAKES)
    ):
        return True
    reached = tokens_of(membership.trust, membership.role, membership.role_base) & set(audience)
    if f"member:{principal}" not in audience and row.seq not in watched:
        if not reached:
            return False
        if (
            row.kind == "task_reported"
            and reached <= REVIEW_TOKENS
            and _review_narrowed(row, membership, principal)
        ):
            # Reached through the reviewing role alone: the target wakes, no other agent
            # (§8.2). A `trust:admin` or `role:tester` it also holds wakes as before.
            return False
    chosen = (row.wakes or {}).get(principal)
    return chosen is None or instance is None or instance in chosen


# The `role:` tokens of the reviewing role a report or a merge names (§8.2, `role_tokens`).
REVIEW_TOKENS = frozenset(role_tokens("reviewer"))


def _review_narrowed(row: Any, membership: Any, principal: str) -> bool:
    """Whether a `task_reported` or `task_merged` that names a reviewer to wake
    (`wake_target`, decided at write by `review_wake.target`) leaves this reader unwoken as a
    reviewer: an agent that is not the target. A human reviewer is woken as before, and an
    event without a target (none, or one the write could not rely on) wakes by the existing
    rules (§8.2, §6.6).

    Decided at read on the event's own columns, no query: the target is relied on only while
    its team's wake decision for this event (`row.wakes`, written with it) selects an instance
    of it, or did not narrow its team at all. A team rule that chose none (`next_free` or
    `lead` with no instance waiting) would leave nobody woken, so the existing rules apply."""
    target = getattr(row, "wake_target", None)
    if target is None or membership.agent_id is None or principal == target:
        return False
    return (row.wakes or {}).get(target) != []


def _merge_wakes(
    row: Any, membership: Any, principal: str, instance: str | None, outside: bool = False
) -> bool:
    """§6.6: `task_merged` wakes the done authority only, and nobody once the hub closed
    the card itself; within it, a team's wake rule (`row.wakes`) still picks the
    instances, and the holding instance named directly stays exact. An outside agent is
    no done authority through a role (§2.3, `cards.has_done_authority`), only as holder."""
    payload = row.payload or {}
    if payload.get("closed"):
        return False
    authority = payload.get("done_authority")
    audience = row.audience or []
    if authority == "holder":
        if instance is not None and f"instance:{principal}#{instance}" in audience:
            return True
        allowed = f"member:{principal}" in audience
    elif authority == "admin":
        allowed = in_admin_team(membership.trust, membership.role)
    else:  # a guest holds none of its role's scopes (§2.3); a security team counts as its base
        base = counts_as(membership.role_base)
        allowed = not outside and membership.trust != "guest" and base in done_roles(str(authority))
        if allowed and base == "reviewer" and _review_narrowed(row, membership, principal):
            # A reviewing authority names its reviewer to wake: the others are not (§6.6,
            # §8.2); a tester of `reviewer_and_tester` is woken as before.
            return False
    if not allowed:
        return False
    chosen = (row.wakes or {}).get(principal)
    return chosen is None or instance is None or instance in chosen


def merge_reader_outside(
    conn: Connection, project_id: str, membership: Any, rows: Sequence[Any]
) -> bool:
    """`wakes(outside=…)` for these rows: asked of `own_approvals.outside_agent` only when an
    agent reads a `task_merged`, so every other read costs no query (§2.3)."""
    if membership.agent_id is None or not any(r.kind == "task_merged" for r in rows):
        return False
    from maity_hub import own_approvals  # own_approvals reaches events through cards

    return own_approvals.outside_agent(
        conn, SimpleNamespace(id=project_id), str(membership.agent_id)
    )


def _group_chat(row: Any) -> bool:
    return row.conversation_id is not None and row.conversation_id.startswith("cnv-")


def read_waking(
    conn: Connection,
    project_id: str,
    membership: Any,
    principal: str,
    after: int,
    limit: int,
    *,
    instance: str | None = None,
    credential_id: str | None = None,
    supervised: bool = False,
    carried: bool = False,
) -> tuple[list[Any], int]:
    """Wake-relevant events after `after`: (rows, highest seq examined)."""
    # Dormancy is per project, on the instance's attachment to this membership (§6.17).
    a = t.instance_attachment
    dormant = credential_id is not None and (
        conn.execute(
            select(a.c.dormant_since).where(
                a.c.credential_id == credential_id, a.c.membership_id == membership.id
            )
        ).scalar()
        is not None
    )
    rows, examined, truncated = read(
        conn, project_id, membership, principal, after, 10_000, carried=carried
    )
    # The notice of a removed ticker item is read like the item, and woken by never (§17.5).
    notices = hidden_redactions(conn, [r for r in rows if r.kind == "event_redacted"])
    watched = watched_seqs(conn, rows, membership)
    outside = merge_reader_outside(conn, project_id, membership, rows)
    found = [
        r
        for r in rows
        if wakes(
            r,
            membership,
            principal,
            instance,
            credential_id,
            supervised,
            dormant,
            carried,
            watched,
            outside,
        )
        and not (r.kind == "event_redacted" and f"notice:{r.subject_id}" in notices)
    ][:limit]
    if found and (len(found) == limit or truncated):
        return found, found[-1].seq
    return found, examined


def highest_readable(
    conn: Connection, project_id: str, membership: Any, principal: str, *, carried: bool = False
) -> int:
    """`after=latest`: the highest seq this reader may read, or 0 (`carried`: a bridge's read
    for the agent, `readable_by`)."""
    return _highest(
        conn,
        t.event.c.project_id == project_id,
        lambda row, hidden: readable_by(row, membership, principal, hidden, carried=carried),
        membership,
    )


def highest_for_runner(conn: Connection, project_ids: Sequence[str], runner_id: str) -> int:
    """The runner's `after=latest` and the cursor of its hello packet (§15.8)."""
    if not project_ids:
        return 0
    return _highest(
        conn,
        t.event.c.project_id.in_(project_ids),
        lambda row, _hidden: runner_reads(row, runner_id),
    )


def _highest(
    conn: Connection,
    scope: ColumnElement[bool],
    readable: Callable[[Any, frozenset[str]], bool],
    membership: Any = None,
) -> int:
    query = select(t.event).where(scope).order_by(t.event.c.seq.desc()).limit(500)
    before = None
    while True:
        batch = conn.execute(
            query.where(t.event.c.seq < before) if before is not None else query
        ).all()
        hidden = hidden_redactions(conn, batch, membership)
        for row in batch:
            if readable(row, hidden):
                seq: int = row.seq
                return seq
        if len(batch) < 500:
            return 0
        before = batch[-1].seq


def mark_delivered(conn: Connection, rows: list[Any], reader: str) -> None:
    """The first time a chat message reaches its recipient (docs/api.md §9)."""
    seqs = [
        r.seq
        for r in rows
        if r.kind == "message"
        and not r.redacted
        and (r.payload or {}).get("type") == "chat"
        and (r.payload or {}).get("to") == reader
    ]
    if not seqs:
        return
    known = set(
        conn.execute(
            select(t.message_delivery.c.seq).where(t.message_delivery.c.seq.in_(seqs))
        ).scalars()
    )
    now = clock.now()
    missing = [seq for seq in seqs if seq not in known]
    if not missing:
        return
    try:  # the page's first deliveries in one statement: one INSERT with many VALUES rows,
        # not a list of parameters, which sqlite3 and psycopg run as one INSERT per row
        # (PyMySQL would fold such a list itself; this form needs no driver to do that)
        with conn.begin_nested():
            conn.execute(
                insert(t.message_delivery).values(
                    [{"seq": seq, "delivered_at": now} for seq in missing]
                )
            )
        return
    except IntegrityError:
        pass  # another read delivered one of them a moment earlier: each on its own
    for seq in missing:
        try:
            with conn.begin_nested():
                conn.execute(insert(t.message_delivery).values(seq=seq, delivered_at=now))
        except IntegrityError:
            pass  # another read delivered it a moment earlier: the first time stands
