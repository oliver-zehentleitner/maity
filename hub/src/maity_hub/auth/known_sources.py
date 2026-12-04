"""The sources a human's sign-ins completed from (docs/api.md §2.1): past the limit of wrong
passwords, only such a source keeps the password.

The hub keeps a keyed fingerprint of each source address, never the address: an HMAC-SHA-256
under a key derived (HKDF, purpose `sign_in.known_source`) from `MAITY_SECRET_KEY`, or where no
instance key is set from the per-address lock's pepper, which the hub makes at first use
(`addresses.prepare`; the login runs it before its transaction, as every route that locks an
address does). One pepper serves both, each under its own derived key. Without an instance key
the pepper sits in the same database, so a full copy of it lets an address be found by trying
them all; with one, it does not. Until the pepper exists no source is remembered or known. A
fingerprint goes 30 days after its last sign-in and with the account (§2.9): `Worker` deletes the
old ones every hour whether anyone signs in or not, and every completed sign-in deletes them too.

Every limit keyed by a mail address counts under `address_key`, an HMAC of the normalised
address from the same base under a purpose of its own (`rate_count.address`): a count's row
(`rate_count.subject`) never holds an address, nor a plain hash a guessed address could be
checked against (hub/context/auth.md 7d3f0a52).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
from datetime import timedelta

from sqlalchemy import Connection, Engine, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import clock, secretbox, worker_runs
from maity_hub import tables as t
from maity_hub.mail import address as addresses

log = logging.getLogger(__name__)

KEPT_FOR = timedelta(days=30)
PURPOSE = "sign_in.known_source"
ADDRESS_PURPOSE = "rate_count.address"  # the key of every count keyed by a mail address
INTERVAL = 3600.0  # seconds between sweeps of old fingerprints

# The instance key of the app that serves (`configure`, from `create_app`): a session is made
# far from the settings, in every way of signing in.
_secret_key: list[bytes | None] = [None]


def configure(secret_key: bytes | None) -> None:
    _secret_key[0] = secret_key


def _base(conn: Connection) -> bytes | None:
    """The instance key, else the stored pepper; None while neither exists."""
    base = _secret_key[0]
    if base is None:
        base = secretbox.stored_fallback(conn, addresses.LOCK_PEPPER)
    return base


def _key(conn: Connection, purpose: str = PURPOSE) -> bytes | None:
    base = _base(conn)
    return None if base is None else secretbox.derive(base, purpose)


def fingerprint(conn: Connection, source: str) -> str | None:
    """None without a key (no pepper made yet): then no source is known."""
    key = _key(conn)
    if key is None:
        return None
    return hmac.new(key, source.encode(), hashlib.sha256).hexdigest()


def _old_fingerprint(source: str) -> str | None:
    """The fingerprint under the previous instance key while a rotation runs, else None:
    a source known before the rotation stays known, and its next sign-in rewrites it under
    the new key (hub/context/secrets.md)."""
    old = secretbox.previous()
    if old is None or _secret_key[0] is None or old == _secret_key[0]:
        return None
    key = secretbox.derive(old, PURPOSE)
    return hmac.new(key, source.encode(), hashlib.sha256).hexdigest()


def address_key(conn: Connection, normalized_address: str) -> str:
    """The key of every limit keyed by a mail address: an HMAC-SHA-256 of the address as the
    caller normalised it, under `ADDRESS_PURPOSE`. The caller runs `addresses.prepare` before
    its transaction, as for a lock; without the pepper this fails loudly, since one bucket for
    every address would let a few requests stop every address's mail."""
    key = _key(conn, ADDRESS_PURPOSE)
    if key is None:
        raise RuntimeError("the address lock pepper is not prepared")
    return hmac.new(key, normalized_address.encode(), hashlib.sha256).hexdigest()


def remember(conn: Connection, human_id: str, source: str | None) -> None:
    """A sign-in of `human_id` completed from `source`. Every fingerprint past its 30 days
    goes now, for every human at once. During a rotation the source's old-key row, if any,
    goes too: the row is written under the new key."""
    now = clock.now()
    forget_old(conn)
    base = _base(conn) if source else None
    found = fingerprint(conn, source) if source else None
    if base is None or found is None or source is None:
        return
    key_id = secretbox.key_id(base)
    old = _old_fingerprint(source)
    if old is not None:
        conn.execute(
            delete(t.known_source).where(
                t.known_source.c.human_id == human_id, t.known_source.c.fingerprint == old
            )
        )
    row = (t.known_source.c.human_id == human_id) & (t.known_source.c.fingerprint == found)
    values = {"last_at": now, "key_id": key_id}
    if conn.execute(update(t.known_source).where(row).values(**values)).rowcount:
        return
    try:
        with conn.begin_nested():
            conn.execute(
                insert(t.known_source).values(human_id=human_id, fingerprint=found, **values)
            )
    except IntegrityError:  # a sign-in of the same human from the same source committed first
        conn.execute(update(t.known_source).where(row).values(**values))


def known(conn: Connection, human_id: str, source: str) -> bool:
    """Whether `source` completed a sign-in of `human_id` in the last 30 days; during a
    rotation under either key."""
    found = fingerprint(conn, source)
    if found is None:
        return False
    old = _old_fingerprint(source)
    prints = [found] if old is None else [found, old]
    return (
        conn.execute(
            select(t.known_source.c.human_id).where(
                t.known_source.c.human_id == human_id,
                t.known_source.c.fingerprint.in_(prints),
                t.known_source.c.last_at >= clock.now() - KEPT_FOR,
            )
        ).first()
        is not None
    )


def forget_old(conn: Connection) -> None:
    """Delete every fingerprint 30 days past its last sign-in, for every human (§2.1)."""
    conn.execute(delete(t.known_source).where(t.known_source.c.last_at < clock.now() - KEPT_FOR))


class Worker:
    """Runs `forget_old` every hour, so the 30 days hold on a hub where nobody signs in."""

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        self.engine = engine
        self.interval = INTERVAL if interval is None else interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="maity-known-sources", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                with worker_runs.claim(self.engine, "known_sources", self.interval) as held:
                    if held is None:
                        continue
                    with self.engine.begin() as conn:
                        forget_old(conn)
            except Exception:
                log.exception("the known-source sweep failed")
