"""A provider sign-up's draft (docs/api.md §2.11.3, step 4): made by the callback for an identity
no account has, read by `GET /auth/oauth/signup`, used up once by its `POST`.

A draft is a row of `oauth_signup`, keyed by the `sha256` of the browser's cookie
`maity_signup`: one draft per browser, and a new draft, or a new `start`, replaces the one the
browser presents. It holds what the provider said (the identity, the login name, the verified
address) and the flow's checked `next`, and lives 10 minutes, the same as a flow: it does not
outlive the visit that made it (context/sign-in.md 76500e7a).

`use` is the only way a draft acts: a conditional update from unused to used, so of two `POST`s
with the same cookie only one passes.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import clock
from maity_hub import tables as t

COOKIE = "maity_signup"
COOKIE_PATH = "/api/v1/auth/oauth"  # the flow cookie's: `start` sees it, and so do GET and POST
LIFETIME = timedelta(minutes=10)
# A value the hub made is 43 characters (`secrets.token_urlsafe(32)`); anything longer, or not
# ASCII, names no draft and is not hashed at all.
_PRESENTED_MAX = 128


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _presented(value: str | None) -> str | None:
    if not value or len(value) > _PRESENTED_MAX or not value.isascii():
        return None
    return _digest(value)


def forget_expired(conn: Connection, now: datetime) -> None:
    """Delete every draft past its expiry: a draft lives 10 minutes (§2.11.6). A used draft is
    kept 10 minutes past its use as well, whatever its expiry: it can never be used again, but
    the `POST`'s step 3, which runs after the answer, reads it (`carried`), so a draft used in
    its last second is not gone before that read."""
    draft = t.oauth_signup.c
    conn.execute(
        delete(t.oauth_signup).where(
            draft.expires_at <= now,
            draft.used_at.is_(None) | (draft.used_at <= now - LIFETIME),
        )
    )


def void_presented(conn: Connection, presented: str | None) -> None:
    """The draft the browser's cookie names is gone: a new `start` voids it (§2.11.2)."""
    replaced = _presented(presented)
    if replaced is not None:
        conn.execute(delete(t.oauth_signup).where(t.oauth_signup.c.cookie_hash == replaced))


def make(
    conn: Connection,
    *,
    provider: str,
    user_id: str,
    login: str,
    address: str,
    next_path: str,
    presented: str | None,
) -> str:
    """A new draft for this browser, replacing the one its cookie names; the cookie's value."""
    now = clock.now()
    forget_expired(conn, now)
    void_presented(conn, presented)
    cookie = secrets.token_urlsafe(32)
    conn.execute(
        insert(t.oauth_signup).values(
            cookie_hash=_digest(cookie),
            provider=provider,
            provider_user_id=user_id,
            login=login,
            address=address,
            next_path=next_path,
            created_at=now,
            expires_at=now + LIFETIME,
            used_at=None,
        )
    )
    return cookie


def live(conn: Connection, cookie: str | None) -> Any | None:
    """The unused, unexpired draft the cookie names, or None."""
    cookie_hash = _presented(cookie)
    if cookie_hash is None:
        return None
    draft = t.oauth_signup.c
    return conn.execute(
        select(t.oauth_signup).where(
            draft.cookie_hash == cookie_hash,
            draft.used_at.is_(None),
            draft.expires_at > clock.now(),
        )
    ).first()


def use(conn: Connection, cookie: str | None) -> bool:
    """Use the draft the cookie names, once: True for the one caller whose conditional update
    from unused to used took it, False for every other (§2.11.3)."""
    cookie_hash = _presented(cookie)
    if cookie_hash is None:
        return False
    now = clock.now()
    draft = t.oauth_signup.c
    done = conn.execute(
        update(t.oauth_signup)
        .where(
            draft.cookie_hash == cookie_hash,
            draft.used_at.is_(None),
            draft.expires_at > now,
        )
        .values(used_at=now)
    )
    return done.rowcount == 1


def carried(conn: Connection, cookie_hash: str) -> bool:
    """Whether the used draft `cookie_hash` names still stands, read under lock in the
    transaction that inserts its pending registration (§2.11.3): only then does that
    registration carry the draft's identity.

    The `POST` uses the draft and answers; §2.7.1's step 3 inserts the pending registration
    after the answer, with the identity copied at the use. A provider turned off in between
    deletes its drafts, used ones included, in the transaction that strips its pending
    registrations (`void_open`), and turning it on again brings no draft back. With the row
    locked here, the two serialize: either the insert commits first and the switch-off strips
    it, or the switch-off commits first and this finds no row, and the registration goes ahead
    without the identity, silently, as the answer was already the same `202`."""
    draft = t.oauth_signup.c
    found = conn.execute(
        select(draft.cookie_hash)
        .where(draft.cookie_hash == cookie_hash, draft.used_at.is_not(None))
        .with_for_update()
    ).first()
    return found is not None


def void_open(conn: Connection, provider: str) -> None:
    """A provider turned off voids its drafts at once, as it voids its flows, and strips the
    identity from its pending registrations in the same transaction: they stay, and complete
    without the link, also when the provider is on again by then (§2.11.1, §2.11.3). Used
    drafts go too: a pending registration whose insert has not run yet finds its draft gone and
    carries no identity (`carried`)."""
    conn.execute(delete(t.oauth_signup).where(t.oauth_signup.c.provider == provider))
    conn.execute(
        update(t.pending_registration)
        .where(t.pending_registration.c.provider == provider)
        .values(provider=None, provider_user_id=None, provider_login=None)
    )
