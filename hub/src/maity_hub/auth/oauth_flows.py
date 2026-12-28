"""A sign-in provider's flow (docs/api.md §2.11.2): made by `start`, used up once by its callback.

A flow is a row of `oauth_flow`, keyed by the `sha256` of the browser's flow cookie
`maity_oauth`: one flow per browser, and a new `start` replaces the one the browser presents.
The `state` is stored as its `sha256` only; the PKCE verifier and GitLab's `nonce` as they are,
since the callback sends the one to the provider and compares the other with the ID token.

`consume` is every check the callback makes before it reads any other query parameter or asks
the provider anything, and it uses the flow up in the same statement: a conditional update from
unused to used, which of two callbacks with the same flow only one passes. A callback that fails
it changes nothing, so a navigation another site forces with a made-up `state` neither uses nor
ends the human's flow (hub/context/auth.md).
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, and_, delete, insert, or_, select, update

from maity_hub import b64url, clock
from maity_hub import tables as t

COOKIE = "maity_oauth"
# Covers both /api/v1/auth/oauth/* and /api/v1/me/identities/*/start so every start
# receives the browser's previous flow cookie and retires it across both flow types (§2.11.2).
COOKIE_PATH = "/api/v1"
# The path `maity_oauth` had before it was widened to `/api/v1`. A browser that started a
# flow before the upgrade still holds its cookie there, and `/api/v1/me/identities/*/start`
# never receives it, so every start and every consumed callback expires that path too.
LEGACY_COOKIE_PATH = "/api/v1/auth/oauth"
LIFETIME = timedelta(minutes=10)
SIGN_IN = "sign_in"
LINK = "link"
# A value the hub made is 43 characters (`secrets.token_urlsafe(32)`); anything longer, or not
# ASCII, names no flow and is not hashed at all.
_PRESENTED_MAX = 128


@dataclass(frozen=True)
class Started:
    """What `start` hands the route: the cookie's value, and what goes to the provider."""

    cookie: str
    state: str
    verifier: str
    nonce: str | None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _presented(value: str | None) -> str | None:
    """The `sha256` of a presented cookie or `state`, or None for one that names nothing."""
    if not value or len(value) > _PRESENTED_MAX or not value.isascii():
        return None
    return _digest(value)


def challenge(verifier: str) -> str:
    """The PKCE S256 challenge of a verifier (RFC 7636 §4.2)."""
    return b64url.encode(hashlib.sha256(verifier.encode("ascii")).digest())


def forget_expired(conn: Connection, now: datetime) -> None:
    """Delete every flow past its expiry: a flow lives 10 minutes (§2.11.6). A used flow is kept
    10 minutes past its use as well, whatever its expiry: it can never be used again, but its
    callback reads it once more after the provider answered (`standing`), so a flow used in its
    last second is not gone before that read."""
    flow = t.oauth_flow.c
    conn.execute(
        delete(t.oauth_flow).where(
            flow.expires_at <= now,
            flow.used_at.is_(None) | (flow.used_at <= now - LIFETIME),
        )
    )


def start(
    conn: Connection,
    *,
    provider: str,
    next_path: str,
    presented: str | None,
    purpose: str = SIGN_IN,
    session_hash: str | None = None,
) -> Started:
    """A new `sign_in` or `link` flow of `provider` for this browser, replacing the flow its
    cookie names (one flow per browser). Every value is 32 random bytes."""
    if purpose not in (SIGN_IN, LINK):
        raise ValueError(f"unknown flow purpose: {purpose!r}")
    if purpose == LINK and not session_hash:
        raise ValueError("a link flow needs its session's hash")
    now = clock.now()
    forget_expired(conn, now)
    replaced = _presented(presented)
    if replaced is not None:
        conn.execute(delete(t.oauth_flow).where(t.oauth_flow.c.cookie_hash == replaced))
    made = Started(
        cookie=secrets.token_urlsafe(32),
        state=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32) if provider == "gitlab" else None,
    )
    conn.execute(
        insert(t.oauth_flow).values(
            cookie_hash=_digest(made.cookie),
            state_hash=_digest(made.state),
            provider=provider,
            purpose=purpose,
            verifier=made.verifier,
            nonce=made.nonce,
            session_hash=session_hash if purpose == LINK else None,
            next_path=next_path,
            created_at=now,
            expires_at=now + LIFETIME,
            used_at=None,
        )
    )
    return made


def consume(
    conn: Connection,
    *,
    provider: str,
    cookie: str | None,
    state: str | None,
    session_hash: str | None = None,
) -> Any | None:
    """The flow the cookie names, used up now, or None when a check fails: the cookie names
    a live, unused flow of this provider, `state` is that flow's, and for a `link` flow
    (§2.11.5) `session_hash` matches the session that started it. Run in a transaction of its
    own, committed before the provider is asked anything (§2.11.2)."""
    cookie_hash, state_hash = _presented(cookie), _presented(state)
    if cookie_hash is None or state_hash is None:
        return None
    now = clock.now()
    flow = t.oauth_flow.c
    purpose_matches = (
        flow.purpose == SIGN_IN
        if session_hash is None
        else or_(
            flow.purpose == SIGN_IN,
            and_(flow.purpose == LINK, flow.session_hash == session_hash),
        )
    )
    done = conn.execute(
        update(t.oauth_flow)
        .where(
            flow.cookie_hash == cookie_hash,
            flow.state_hash == state_hash,
            flow.provider == provider,
            purpose_matches,
            flow.used_at.is_(None),
            flow.expires_at > now,
        )
        .values(used_at=now)
    )
    if done.rowcount != 1:
        return None
    return conn.execute(select(t.oauth_flow).where(flow.cookie_hash == cookie_hash)).one()


def standing(conn: Connection, cookie_hash: str) -> bool:
    """Whether the consumed flow `cookie_hash` names still stands, read under lock in the
    transaction that acts on the provider's answer: the session of a linked identity, or the
    sign-up draft of one no account has (§2.11.3).

    The callback consumes the flow and commits before it asks the provider anything, and the
    exchange may take up to its deadline. A provider turned off meanwhile deletes its flows,
    consumed ones included (`void_open`), and turning it on again brings none back. With the
    row locked here, the two serialize: either this transaction commits first, and the
    switch-off then voids what it made (its draft; a session already made stays, §2.11.1), or
    the switch-off commits first and this finds no row, so nothing is made."""
    flow = t.oauth_flow.c
    found = conn.execute(
        select(flow.cookie_hash)
        .where(flow.cookie_hash == cookie_hash, flow.used_at.is_not(None))
        .with_for_update()
    ).first()
    return found is not None


def void_open(conn: Connection, provider: str) -> None:
    """A provider turned off voids its flows at once (§2.11.1): the open ones, and the consumed
    ones whose callback is still waiting for the provider, which then make nothing
    (`standing`). A consumed flow is never used again, so deleting it ends nothing else."""
    conn.execute(delete(t.oauth_flow).where(t.oauth_flow.c.provider == provider))
