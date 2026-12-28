"""No write of a deleted account commits (docs/api.md §2.9, "ends access at once").

A call authenticates in a transaction of its own (`deps._resolve`) and works in later
ones, so an account deleted in between would otherwise still get its write: a profile,
a runner, a project created after the deletion committed. Every transaction of a human
caller therefore passes one check, wherever it is opened: before its first locking
statement (a write, or a `SELECT … FOR UPDATE`/`FOR SHARE`), it takes the human's
`account_lock` row with a shared lock and refuses (`unauthenticated`, as an ended
session) when the account is deleted. The lock is held to the end of the transaction.

One lock order: the deletion takes the same row exclusively before anything else
(`account_deletion.lock_account`), every human caller's transaction takes it shared
before any other lock. A write either holds the shared lock first, commits, and is then
removed with the rest by the deletion, or waits for the deletion's commit and is refused.
Neither waits for the other while holding a lock the other wants, so the two cannot
form a cycle. A deletion the human asks for in their own call (an unconfirmed account's,
§2.11.4) keeps that order too: it skips the shared take (`own_lock_first`), takes the row
exclusively as its first lock, and then refuses as the check does (`refuse_ended`); a
shared lock first and the exclusive one after would wait for a second deletion of the same
account holding its own shared lock.

`account_lock` is a row of its own, not the human row: the human row is locked `FOR UPDATE`
by ordinary work (account records, a slug claim, the preferences, the avatar), often after
project locks, and a shared lock on it held from a transaction's start would deadlock
against those. Nothing but this module and the deletion locks `account_lock`.

Every human has the row from the transaction that makes the account (`make_row`; 0076 and
a later backfill for the humans before). It is never made on first need: two transactions
that each inserted their own row and then reached for the other's waited for each other's
uncommitted insert (#1532). A human found without one is a bug (`AccountLockMissing`).

Read-only transactions take no lock: under READ COMMITTED (and SQLite's serialised
writer) a plain read holds nothing the deletion waits for, and what it reads of a
deleted account is shaped by the views (§2.9). SQLite ignores the lock clause; its
`BEGIN IMMEDIATE` already makes one transaction wait for the other.

A call a bridge makes for an agent (`Maity-For`, §2.3) passes a second check the same way:
before its first locking statement the transaction takes the project's lock and refuses
(`not_your_bridge`) when the connection has ended since `bridges.carry` read it. An ending
holds the same project lock, so a carried write either commits before the ending or waits
for it and is refused, whether or not it emits an event. The project lock comes first, as
in every write of the project, after its organisation's lock where it has one.

Only `deleted_at` is checked, not the calling session's end: a logout ends its own
session inside the transaction that is checked; the deletion ends every session and
sets `deleted_at` in one transaction, so the account is what tells.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import Any

from sqlalchemy import Connection, Engine, event, insert, select

from maity_hub import tables as t
from maity_hub.errors import unauthenticated

_HUMAN: ContextVar[str | None] = ContextVar("maity_write_guard_human", default=None)
_HELD = "maity_write_guard_held"  # conn.info: this transaction passed the check
# A bridge's call for an agent: the project and the connection it was carried through.
_BRIDGE: ContextVar[tuple[str, str] | None] = ContextVar("maity_write_guard_bridge", default=None)
_BRIDGE_HELD = "maity_write_guard_bridge_held"  # conn.info: the connection was checked
_LOCKING = re.compile(
    r"^\s*(INSERT|UPDATE|DELETE)\b|\bFOR\s+(NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(KEY\s+)?SHARE\b"
    r"|\bLOCK\s+IN\s+SHARE\s+MODE\b",
    re.IGNORECASE,
)


def bind(human_id: str) -> None:
    """The calling human of this request (its context, copied into the thread the route
    runs in); set once the caller is authenticated."""
    _HUMAN.set(human_id)


def bind_bridge(project_id: str, bridge_id: str) -> None:
    """The connection a bridge's call is carried through; set once the caller is resolved."""
    _BRIDGE.set((project_id, bridge_id))


def install(engine: Engine) -> None:
    """Hook the engine once."""
    if event.contains(engine, "before_cursor_execute", _before):
        return
    event.listen(engine, "before_cursor_execute", _before)
    # Cleared when a transaction begins, not only when it ends: `info` belongs to the
    # pooled connection, and a pool's reset ends a transaction without either event.
    event.listen(engine, "begin", _forget)
    event.listen(engine, "commit", _forget)
    event.listen(engine, "rollback", _forget)


def locking(statement: str) -> bool:
    """Whether a statement takes a row lock: a write, or a locking read."""
    return _LOCKING.search(statement) is not None


def _before(
    conn: Any, cursor: Any, statement: str, params: Any, context: Any, executemany: bool
) -> None:
    human_id, carried = _HUMAN.get(), _BRIDGE.get()
    held = conn.info.get(_HELD) or human_id is None
    bridge_held = conn.info.get(_BRIDGE_HELD) or carried is None
    if held and bridge_held:
        return
    # Taken before the first savepoint too: a lock taken inside a savepoint is given up
    # when that savepoint rolls back (PostgreSQL), and the flag would not know it.
    if not (locking(statement) or statement.lstrip()[:9].upper() == "SAVEPOINT"):
        return
    if not bridge_held:
        assert carried is not None
        conn.info[_BRIDGE_HELD] = True  # set first: the check's own statements pass here
        still_carried(conn, *carried)
    if not held:
        assert human_id is not None
        conn.info[_HELD] = True  # set first: the check's own statements pass through here
        hold(conn, human_id)


def still_carried(conn: Connection, project_id: str, bridge_id: str) -> None:
    """Take the project's lock and refuse a connection that ended since the call was
    carried (§2.3). Called before a carried transaction's first locking statement."""
    from maity_hub import bridges, events, orgs  # they reach this module through `db`

    # The order every write keeps: an organisation's lock before its project's (§6.26).
    owner_org = conn.execute(
        select(t.project.c.owner_org_id).where(t.project.c.id == project_id)
    ).scalar()
    if owner_org is not None:
        orgs.lock(conn, owner_org)
    events.lock_project(conn, project_id)
    bridges.still_live(conn, bridge_id)


def _forget(conn: Any) -> None:
    # An invalidated connection (a statement cancelled in the driver, a connection lost) takes
    # its pooled connection and that `info` with it, so there is nothing to clear; reading
    # `conn.info` there would ask SQLAlchemy to revalidate it inside the transaction and raise
    # `PendingRollbackError` in place of what ended the transaction.
    if conn.invalidated:
        return
    conn.info.pop(_HELD, None)
    conn.info.pop(_BRIDGE_HELD, None)


def exempt(conn: Connection) -> None:
    """Let this transaction write without the check: one that changes nothing of an account,
    opened beside the caller's own transaction (`shared_counts`). It needs no account lock, and
    taking one there could wait for the caller's own transaction (on MariaDB a deletion waiting
    for the caller's shared lock queues ahead of a second shared request): a request waiting on
    itself. Before the rows were made with the account, the caller's transaction could also hold
    the row's uncommitted insert."""
    conn.info[_HELD] = True
    conn.info[_BRIDGE_HELD] = True


class AccountLockMissing(RuntimeError):
    """A human without an `account_lock` row: the account was made by a path that skipped
    `make_row`. A bug, refused loudly, since a lock on no row would guard nothing."""


def make_row(conn: Connection, human_id: str) -> None:
    """The human's `account_lock` row, made in the transaction that makes the human (every
    `insert(t.human)`; 0076 and its backfill made the rows of the humans before). Never made
    lazily inside a locking transaction: two of them each inserting their own row and then
    waiting for the other's uncommitted insert deadlock (#1532)."""
    conn.execute(insert(t.account_lock).values(human_id=human_id))


def lock_row(conn: Connection, human_id: str, *, shared: bool) -> None:
    """Take the human's `account_lock` row, shared or exclusively; `AccountLockMissing` when
    the human exists without one. No human, nothing to lock: the caller's own read of the
    human row decides what that means."""
    found = conn.execute(
        select(t.account_lock.c.human_id)
        .where(t.account_lock.c.human_id == human_id)
        .with_for_update(read=shared)
    ).first()
    if found is not None:
        return
    if conn.execute(select(t.human.c.id).where(t.human.c.id == human_id)).first() is not None:
        raise AccountLockMissing(f"the human {human_id} has no account_lock row")


def share(conn: Connection, human_id: str) -> None:
    """Take the human's `account_lock` shared, refusing nothing: for a change of the
    account that no caller of it makes (the address's confirmation link, the mail links of a
    password reset, the daily cap's unlock and an admin's second-factor reset), so it takes
    its place in the same order against a deletion."""
    lock_row(conn, human_id, shared=True)


def hold(conn: Connection, human_id: str) -> None:
    """Take the human's `account_lock` shared and refuse a deleted or suspended account.
    Called before the transaction's first locking statement (`_before`), and by tests."""
    share(conn, human_id)
    refuse_ended(conn, human_id)


def own_lock_first(conn: Connection) -> None:
    """This transaction of the calling human takes the human's `account_lock` exclusively
    itself, as its first lock (an unconfirmed account's own deletion, §2.11.4): the check's
    shared take is skipped, so that no shared lock comes before the exclusive one. Called
    before the transaction's first locking statement; the caller then takes the lock
    (`account_deletion.lock_account`) and calls `refuse_ended`. A bridge's check is left as it
    is (no bridge makes that call: it is a human's own)."""
    conn.info[_HELD] = True


def refuse_ended(conn: Connection, human_id: str) -> None:
    """The check's refusal, under the account's lock: a deleted, suspended or missing account
    answers as an ended session."""
    row = conn.execute(
        select(t.human.c.deleted_at, t.human.c.suspended_at).where(t.human.c.id == human_id)
    ).first()
    # A suspension ends the sessions (§16.8): a request that got past them before it
    # committed waits here for it, and then finds the account suspended.
    if row is None or row.deleted_at is not None or row.suspended_at is not None:
        raise unauthenticated("the session has ended or expired")
