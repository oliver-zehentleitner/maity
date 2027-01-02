"""The forge's budget per source as every replica sees it, on PostgreSQL (hub/context/replicas.md
83da2bfa). One small UNLOGGED row per source: what the last answers said is left, and until when
the source is held. `in_flight` stays with the process, as it bounds that process's reads.

The budget guards the forge, not a decision of the hub: a database that does not answer costs the
sharing, never a read, and the process goes on with what it knows itself.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, case, delete, func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

from maity_hub import tables as t
from maity_hub import write_guard

log = logging.getLogger(__name__)

# What a database that does not answer raises: the driver's errors, wrapped by SQLAlchemy (a
# refused or broken connection, a pool with none free), and a socket's own. Anything else is a
# fault of the statement here and is raised, not logged as the sharing being down.
DOWN = (SQLAlchemyError, OSError)

KEPT = timedelta(hours=2)  # a window is an hour; installation tokens are minted anew every hour
HOLD_MAX = 86400.0  # as forge.HOLD_MAX: no answer of the forge holds a source longer
SWEEP_EVERY = 1000  # writes per process between deletes of the sources nobody reads any more

_engine: list[Engine | None] = [None]
_writes = [0]
_lock = threading.Lock()


def configure(engine: Engine | None) -> None:
    """Share the budgets through `engine` when it is PostgreSQL; None turns sharing off."""
    _engine[0] = engine if engine is not None and engine.dialect.name == "postgresql" else None


def _failed(what: str, failure: Exception) -> None:
    """Logs that the budget could not be `what`, by the kind of failure alone. The call runs
    while a forge answer is being handled (`forge.request`'s `except`), so a traceback
    would carry that answer's chained exception, the upstream's reason text with it, into
    the log; the database's own message may quote a statement. Neither is needed to see that
    the shared budget is down."""
    log.warning("the shared forge budget could not be %s (%s)", what, type(failure).__name__)


def read(source: str) -> Any | None:
    """The source's row, or None: nothing shared yet, or the database did not answer."""
    engine = _engine[0]
    if engine is None:
        return None
    try:
        with engine.begin() as conn:
            write_guard.exempt(conn)  # a forge read may run inside a human's request
            return conn.execute(
                select(t.forge_budget).where(t.forge_budget.c.source == source)
            ).first()
    except DOWN as failure:
        _failed("read", failure)
        return None


def repair(source: str, latest: float, until: float) -> bool:
    """Rewrite what the row of `source` holds that cannot be a time of the forge's: an `until`
    beyond `latest` (or not a number, which PostgreSQL orders above every number) becomes
    `until`; a `reset` beyond it is no window, and its count goes with it. A row a replica or
    an older version poisoned would otherwise be read as a hold by every process for as
    long as it is kept, and each would make it a new one."""
    engine = _engine[0]
    if engine is None:
        return True
    b = t.forge_budget.c
    try:
        with engine.begin() as conn:
            write_guard.exempt(conn)
            conn.execute(
                update(t.forge_budget)
                .where(b.source == source, (b.until > latest) | (b.reset > latest))
                .values(
                    until=case((b.until > latest, until), else_=b.until),
                    remaining=case((b.reset > latest, None), else_=b.remaining),
                    reset=case((b.reset > latest, None), else_=b.reset),
                )
            )
    except DOWN as failure:
        _failed("repaired", failure)
        return False
    return True


def write(
    source: str, limit: int | None, remaining: int | None, reset: float | None, until: float
) -> None:
    """Merge what this process knows, the same way `forge._merge` does: answers of one window keep
    the lowest `remaining`, a later reset replaces it, an earlier one changes nothing."""
    engine = _engine[0]
    if engine is None:
        return
    b = t.forge_budget.c
    statement = postgresql.insert(t.forge_budget).values(
        source=source,
        limit=limit,
        remaining=remaining,
        reset=reset,
        until=until,
        seen_at=func.timezone("UTC", func.now()),
    )
    new = statement.excluded
    latest = time.time() + HOLD_MAX  # a stored time beyond it is no time of the forge's
    newer = (new.reset.is_not(None)) & (b.reset.is_(None) | (new.reset > b.reset))
    statement = statement.on_conflict_do_update(
        index_elements=["source"],
        set_={
            "limit": func.coalesce(new.limit, b.limit),
            # the count goes with its window: a stored window that is no window says nothing,
            # so the write's count stands with the write's reset, whichever of a write and
            # the repair of that row (`repair`) comes first
            "remaining": case(
                # no window on either side (a stored one that is no window is none): a count
                # no window bounds says nothing, whichever of this write and the repair of
                # the row comes first (what an older version stored goes with the next write)
                (new.reset.is_(None) & (b.reset.is_(None) | (b.reset > latest)), None),
                # a write without a window says nothing of the stored window's count
                (new.reset.is_(None), b.remaining),
                (b.reset > latest, new.remaining),
                (newer, new.remaining),
                (new.reset < b.reset, b.remaining),
                else_=func.least(new.remaining, b.remaining),
            ),
            # a stored time that is no time (beyond a day ahead, or not a number: PostgreSQL's
            # greatest keeps a NaN, which is above every number) gives way to the new one
            "reset": case((b.reset > latest, new.reset), else_=func.greatest(new.reset, b.reset)),
            "until": case((b.until > latest, new.until), else_=func.greatest(new.until, b.until)),
            "seen_at": new.seen_at,
        },
    )
    with _lock:
        _writes[0] += 1
        sweep = _writes[0] % SWEEP_EVERY == 0
    try:
        with engine.begin() as conn:
            write_guard.exempt(conn)
            conn.execute(statement)
            if sweep:
                conn.execute(
                    delete(t.forge_budget).where(
                        b.seen_at < func.timezone("UTC", func.now()) - KEPT
                    )
                )
    except DOWN as failure:
        _failed("written", failure)
