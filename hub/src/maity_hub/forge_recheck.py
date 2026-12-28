"""The daily check of the forge write credentials (docs/api.md §11.8, "The check").

Every live credential whose stored status is `active` is checked with its forge again at most
once a day: a token the forge refuses sets `rejected` and writes the owner's record
`token_rejected` (no notification), an expiry passed sets `expired`, a new `login` or
`expires_at` is stored, and a check the forge does not answer changes nothing but
`checked_at`. A `rejected` or `expired` credential is not sent to the forge again: it stays so
until its token is replaced, so asking would only hand a dead token out once more. The forge is
asked with no connection held; what it said lands only on the token it was asked about (the
credential's `generation`), so a token replaced meanwhile keeps the replacement's check. A
change of an agent's resolved identity emits `forge_identity_changed` (§8.2), with no actor:
the hub's own.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, select, update

from maity_hub import (
    clock,
    events,
    forge,
    forge_credentials,
    forge_identity,
    principal_locks,
    secretbox,
    worker_runs,
)
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.errors import ApiError

log = logging.getLogger(__name__)

EVERY = timedelta(days=1)  # at most once a day per credential
INTERVAL = 3600.0  # seconds between two passes
BATCH = 50  # credentials per pass, the longest unchecked first


def due(conn: Any, now: Any, limit: int = BATCH) -> list[Any]:
    c = t.forge_credential.c
    return list(
        conn.execute(
            select(t.forge_credential)
            .where(c.status == "active", c.checked_at <= now - EVERY)
            .order_by(c.checked_at, c.id)
            .limit(limit)
        ).all()
    )


def _apply(engine: Engine, row: Any, values: dict[str, Any], *, rejected: bool = False) -> None:
    """Store what the check found on the credential, while it still holds the token that was
    checked; the owner's record and the identity events with it."""
    with events.transaction(engine) as conn:
        principal_locks.lock_human(conn, row.human_id)
        current = conn.execute(
            select(t.forge_credential).where(t.forge_credential.c.id == row.id)
        ).first()
        if current is None or current.generation != row.generation:
            return  # deleted, or its token replaced while the forge was asked
        # Compared as stored: a passed expiry already reads `expired` (and so would the
        # snapshot), but nothing emitted its event; it is emitted once, here, as it is stored.
        before = forge_identity.snapshot(conn, row.human_id, stored=True)
        conn.execute(
            update(t.forge_credential).where(t.forge_credential.c.id == row.id).values(values)
        )
        if rejected:
            forge_credentials.record_rejected(conn, row.id)
        forge_identity.emit_changes(
            conn, row.human_id, before, lambda _project_id: None, stored=True
        )


def check_one(engine: Engine, settings: Settings, key: bytes, row: Any) -> None:
    now = clock.now()
    if row.expires_at is not None and row.expires_at <= now:
        _apply(engine, row, {"status": "expired", "checked_at": now})
        return
    try:
        token = secretbox.open_sealed(key, forge_credentials.field(row.id), row.token_sealed)
    except secretbox.SealedError:
        log.warning("forge credential %s does not open with this key; left unchecked", row.id)
        return
    try:
        found = forge_credentials.check(row.forge, row.host, token.decode(), settings.forge_hosts)
    except ApiError:  # `invalid`, `token: rejected`: the forge refused the token
        _apply(engine, row, {"status": "rejected", "checked_at": clock.now()}, rejected=True)
        return
    except forge.ForgeUnavailableError:
        _apply(engine, row, {"checked_at": clock.now()})
        return
    at = clock.now()
    _apply(
        engine,
        row,
        {
            "token_type": found.token_type,
            "login": found.login,
            "scopes": found.scopes,
            "expires_at": found.expires_at,
            "status": found.status(at),
            "checked_at": at,
        },
    )


def run(engine: Engine, settings: Settings, stop: Any = None) -> int:
    """One pass: the due credentials, each checked on its own; how many were looked at."""
    key = settings.secret_key
    if key is None:  # nothing could be stored without it, and nothing opens
        return 0
    with engine.connect() as conn:
        rows = due(conn, clock.now())
    for row in rows:
        if stop is not None and stop.is_set():
            break
        check_one(engine, settings, key, row)
    return len(rows)


class Worker(worker_runs.SweepWorker):
    """Checks the due forge write credentials every hour."""

    claim_name, thread_name, logger = "forge_credentials", "maity-forge-credentials", log
    failed = "the daily check of the forge write credentials failed"
    pass_stop = True

    def __init__(self, engine: Engine, settings: Settings, interval: float | None = None) -> None:
        super().__init__(engine)
        self.settings = settings
        self.interval = INTERVAL if interval is None else interval

    def step(self, held: worker_runs.Claim) -> None:
        run(self.engine, self.settings, held)
