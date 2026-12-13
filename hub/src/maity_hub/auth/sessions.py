"""A human's sessions as the session list shows them, and who may end which
(docs/api.md §2.6.5).

A session is in good standing when it was signed in by password or with the second factor,
or when its sign-in was confirmed ("This was me", `confirmed_at`); reading its alert never
confirms it (§2.6.5, §18.3).
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, insert, not_, select, update

from maity_hub import clock, ids
from maity_hub import tables as t
from maity_hub.auth import known_sources
from maity_hub.auth.caller import (
    SESSION_ABSOLUTE,
    account_status_of,
    live_session_clause,
    session_alive,
    session_expires_at,
    session_id_hash,
)
from maity_hub.codes import digest
from maity_hub.errors import ApiError, unauthenticated
from maity_hub.notifications import records
from maity_hub.views import ts

# Ended sessions stay in the list for this long (`?ended=true`).
ENDED_SHOWN = timedelta(days=30)
# A session not in good standing ends no older session while it is younger than this.
YOUNG = timedelta(hours=1)

# What a browser says about itself, matched in this order: Edge and Opera name Chrome
# too, Chrome names Safari, and every iOS browser is Safari underneath.
_VERSION = re.compile(r"\bVersion/[\d.]")
_SAFARI = re.compile(r"\bSafari/")


def _safari(text: str) -> object:
    """`Version/<digits or dots>` and, later on the same line, `Safari/`: two searches per
    line, so the work grows with the header's length. The single pattern it replaces,
    `\\bVersion/[\\d.]+.*\\bSafari/`, tried every split between its two runs."""
    for line in text.split("\n"):
        version = _VERSION.search(line)
        if version and _SAFARI.search(line, version.end()):
            return True
    return None


_BROWSERS = (
    ("Edge", re.compile(r"\bEdg(?:e|A|iOS)?/").search),
    ("Opera", re.compile(r"\bOPR/|\bOpera\b").search),
    ("Firefox", re.compile(r"\b(?:Firefox|FxiOS)/").search),
    ("Chrome", re.compile(r"\b(?:Chrome|CriOS|Chromium)/").search),
    ("Safari", _safari),
)
_SYSTEMS = (
    ("iOS", re.compile(r"\b(?:iPhone|iPad|iPod)\b")),
    ("Android", re.compile(r"\bAndroid\b")),
    ("ChromeOS", re.compile(r"\bCrOS\b")),
    ("Windows", re.compile(r"\bWindows\b")),
    ("macOS", re.compile(r"\bMac OS X\b|\bMacintosh\b")),
    ("Linux", re.compile(r"\bLinux\b")),
)


def describe(user_agent: str | None) -> tuple[str | None, str | None]:
    """(browser, operating system) from a `User-Agent`, each None when unknown. A name
    from the list only, never text from the header: the list is shown to the human."""
    text = user_agent or ""
    browser = next((name for name, found in _BROWSERS if found(text)), None)
    system = next((name for name, pattern in _SYSTEMS if pattern.search(text)), None)
    return browser, system


def good_standing(row: Any, *, account_status: str) -> bool:
    """§2.6.5: signed in by password, or its sign-in confirmed from another session; and
    since §2.8.2 a sign-in that included the second factor, whatever its first. Never while
    the session's account waits for approval, however the session was made (§2.7.5):
    `account_status` is that account's, as it is now (`caller.account_status_of`). Any
    status other than `active` answers as `pending` does, so one added later gives no good
    standing until this rule says so."""
    if account_status != "active":
        return False
    return bool(
        row.method in ("password", "register")  # a registration gave its password too
        or row.confirmed_at is not None
        # TOTP and a recovery code give standing whatever the first factor was; the mail does
        # not (§2.8.2, §2.8.8): it proved the mailbox, which neither stands for the account's
        # own key nor is the thing standing guards against.
        or row.second_factor in ("totp", "recovery_code")
    )


def caller_in_good_standing(conn: Connection, caller: Any) -> bool:
    """Whether the calling human's own session (`caller.human_session`) is in good standing
    (`good_standing`, with the account's status as `account_status_of` reads it). A caller
    without a session, `None` included, and a session row not found answer False."""
    session_hash = getattr(caller, "human_session", None)
    if session_hash is None:
        return False
    session = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == session_hash)
    ).first()
    return session is not None and good_standing(
        session, account_status=account_status_of(conn, caller)
    )


def not_in_good_standing(message: str) -> ApiError:
    """The refusal of a call only a session in good standing may make (§2.6.5): `forbidden`
    with `details.reason: not_in_good_standing`; the message is the call site's."""
    return ApiError(403, "forbidden", message, {"reason": "not_in_good_standing"})


def ended(row: Any, now: datetime) -> tuple[datetime, str] | None:
    """When and why a session ended, or None while it is alive; an expired session
    ended at its expiry."""
    if row.ended_at is not None:
        return row.ended_at, row.ended_by or "logout"
    if not session_alive(row, now):
        return session_expires_at(row), "expired"
    return None


def view(
    row: Any,
    current: str | None,
    now: datetime,
    sign_ins: dict[str, Any] | None = None,
    *,
    account_status: str,
) -> dict[str, Any]:
    finished = ended(row, now)
    record = (sign_ins or {}).get(row.public_id)
    # A provider sign-in names its provider beside `method: provider` (§2.6.5); no other
    # session carries the key.
    named = {"provider": row.provider} if row.method == "provider" else {}
    return {
        "id": row.public_id,
        "current": row.id_hash == current,
        "method": row.method,
        **named,
        "created_at": ts(row.created_at),
        "last_seen_at": ts(row.last_seen_at),
        "expires_at": ts(session_expires_at(row)),
        "browser": row.browser,
        "os": row.os,
        "ip": None if finished else row.ip,
        "approved_by": row.approved_by,
        "good_standing": good_standing(row, account_status=account_status),
        "confirmed_at": ts(row.confirmed_at) if row.confirmed_at else None,
        "confirmed_by": row.confirmed_by,
        "second_factor": row.second_factor is not None,
        "created": (
            {
                "record": f"acr-{record.n}",
                "ip": record.data.get("ip"),
                "browser": record.data.get("browser"),
                "os": record.data.get("os"),
            }
            if record is not None
            else None
        ),
        "ended_at": ts(finished[0]) if finished else None,
        "ended_by": finished[1] if finished else None,
    }


def listing(conn: Connection, human_id: str, current: str, *, with_ended: bool) -> list[Any]:
    """The human's sessions, newest first: the live ones, and with `with_ended` those
    ended in the last 30 days."""
    now = clock.now()
    rows = conn.execute(
        select(t.human_session)
        .where(
            t.human_session.c.human_id == human_id,
            # A session that still owes the second step is no sign-in yet (§2.8.2).
            t.human_session.c.sign_in_complete.is_(True),
        )
        .order_by(t.human_session.c.created_at.desc(), t.human_session.c.public_id.desc())
    ).all()
    forget_expired_addresses(conn)
    shown = []
    for row in rows:
        finished = ended(row, now)
        if finished is None or (with_ended and finished[0] > now - ENDED_SHOWN):
            shown.append(row)
    return shown


def refusal(actor: Any, target: Any, now: datetime, *, account_status: str) -> str | None:
    """Why `actor` may not end `target`, or None (§2.6.5 "Who may end which session"). Both
    are sessions of one human, whose `account_status` it is."""
    if actor.id_hash == target.id_hash or good_standing(actor, account_status=account_status):
        return None
    if good_standing(target, account_status=account_status):
        return "not_in_good_standing"
    if now - actor.created_at < YOUNG and target.created_at < actor.created_at:
        return "session_too_new"
    return None


def forbidden_to_end(reason: str) -> ApiError:
    return ApiError(403, "forbidden", "this session may not end that one", {"reason": reason})


def forbidden_to_confirm(reason: str) -> ApiError:
    return ApiError(403, "forbidden", "this session may not confirm that one", {"reason": reason})


def end(conn: Connection, rows: Iterable[Any], by: str) -> None:
    """End each live session among `rows`; an ended one keeps its end."""
    end_where(conn, t.human_session.c.id_hash.in_([row.id_hash for row in rows]), by)


def end_where(conn: Connection, which: Any, by: str) -> None:
    """End the live sessions `which` selects. The addresses go with the end: the table
    keeps no address history of an ended session (personal data), and the device codes a
    session made die with it (§2.6.2)."""
    live = which & t.human_session.c.ended_at.is_(None)
    ending = conn.execute(
        select(
            t.human_session.c.id_hash,
            t.human_session.c.human_id,
            t.human_session.c.public_id,
            t.human_session.c.sign_in_complete,
        ).where(live)
    ).all()
    hashes = [row.id_hash for row in ending]
    if not hashes:
        return
    from maity_hub import longpoll

    # The sessions' open waits end with them (§8.3); another replica's at its next pass.
    longpoll.registry.end_keys_after(conn, {f"session:{h}" for h in hashes})
    conn.execute(
        update(t.human_session)
        .where(t.human_session.c.id_hash.in_(hashes))
        .values(ended_at=clock.now(), ended_by=by, ip=None, source=None)
    )
    from maity_hub.auth import device_codes  # it imports this module

    device_codes.void_open(conn, t.device_code.c.session_hash.in_(hashes))
    for row in ending:
        if row.sign_in_complete:  # a session that never counted as a sign-in has no end
            records.session_ended(conn, row.human_id, row.public_id, by)


def forget_expired_addresses(conn: Connection) -> None:
    """An expired session ended without a write; its addresses go the next time anyone
    signs in or reads a session list, for every human's sessions at once."""
    now = clock.now()
    conn.execute(
        update(t.human_session)
        .where(
            t.human_session.c.ended_at.is_(None),
            not_(live_session_clause(now)),  # not ended, so expired or idle
            (t.human_session.c.ip.is_not(None)) | (t.human_session.c.source.is_not(None)),
        )
        .values(ip=None, source=None)
    )


def approved_by_chain(conn: Connection, human_id: str, public_id: str) -> list[Any]:
    """The sessions `public_id` approved by device code, and those they approved in turn
    (§2.6.5, "End this session")."""
    rows = conn.execute(select(t.human_session).where(t.human_session.c.human_id == human_id)).all()
    children: dict[str, list[Any]] = {}
    for row in rows:
        if row.approved_by is not None:
            children.setdefault(row.approved_by, []).append(row)
    found: list[Any] = []
    queue = [public_id]
    while queue:
        for row in children.get(queue.pop(), []):
            if row not in found:
                found.append(row)
                queue.append(row.public_id)
    return found


def create(
    conn: Connection,
    human_id: str,
    *,
    method: str,
    address: str,
    user_agent: str | None,
    approved_by: str | None = None,
    state: str = "full",
    next_route: str | None = None,
    provider: str | None = None,
) -> tuple[str, str, str]:
    """A new session of `human_id`: (cookie value, CSRF token, public id). Only the
    cookie value's hash is stored. `provider` names the sign-in provider of `method:
    provider` (§2.11.3). A session that still owes the second step of a
    two-factor sign-in (`state` other than `full`, §2.8.2) is not a sign-in yet: no
    record, no `last_login_at`; `complete_sign_in` makes it one."""
    account = conn.execute(
        select(t.human.c.deleted_at, t.human.c.suspended_at).where(t.human.c.id == human_id)
    ).first()
    if account is not None and account.deleted_at is not None:
        # Every way in ends here: none for a deleted account,
        raise unauthenticated("this account was deleted")
    if account is not None and account.suspended_at is not None:
        # and none for a suspended one, answered as a wrong password is (§16.8).
        raise unauthenticated("address or password is wrong")
    now = clock.now()
    session_id, csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
    browser, system = describe(user_agent)
    public_id = ids.new_id("human_session")
    complete = state == "full"
    conn.execute(
        insert(t.human_session).values(
            id_hash=session_id_hash(session_id),
            human_id=human_id,
            csrf_token=csrf,
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_ABSOLUTE,
            source=address[:64],
            public_id=public_id,
            method=method,
            browser=browser,
            os=system,
            ip=address[:64],
            approved_by=approved_by,
            state=state,
            sign_in_complete=complete,
            password_at=now if method in ("password", "register") else None,
            next=next_route,
            provider=provider,
        )
    )
    if complete:
        _signed_in(conn, human_id, public_id, now)
    else:
        conn.execute(update(t.human).where(t.human.c.id == human_id).values(last_seen_at=now))
    return session_id, csrf, public_id


def _signed_in(conn: Connection, human_id: str, public_id: str, now: datetime) -> None:
    """A sign-in counts: `last_login_at` moves and the human is told (§2.6.5)."""
    row = conn.execute(
        select(t.human_session).where(t.human_session.c.public_id == public_id)
    ).one()
    conn.execute(
        update(t.human).where(t.human.c.id == human_id).values(last_login_at=now, last_seen_at=now)
    )
    # A sign-in is a call (§2.4): the session's `last_seen_at` starts now, and a call within the
    # next 60 s writes no presence (`seen.SEEN_EVERY`), so the human and their memberships
    # are seen here.
    conn.execute(
        update(t.membership)
        .where(t.membership.c.human_id == human_id, t.membership.c.removed_at.is_(None))
        .values(last_seen_at=now)
    )
    known_sources.remember(conn, human_id, row.source)  # a known source from now on (§2.1)
    # Every new session tells its human, whichever the method (§2.6.5).
    data: dict[str, Any] = {
        "session_id": public_id,
        "method": row.method,
        "browser": row.browser,
        "os": row.os,
        "ip": row.ip,
        "approved_by": row.approved_by,
    }
    if row.provider is not None:
        data["provider"] = row.provider  # beside `method: provider` (§2.6.5, §2.11.3)
    if row.second_factor is not None:
        data["second_factor"] = row.second_factor
    records.session_created(conn, human_id, data)


def complete_in_place(conn: Connection, row: Any) -> bool:
    """A session held at enrolment whose reason went away completes its sign-in as it
    is, without a new cookie: it never gave a second factor to rotate for.

    Conditional on the row still owing the step and not ended, as `complete_sign_in` is:
    `row` is what authentication read, and the session may have been ended since ("End my
    other sessions", a password change). False when it was: an ended session completes
    nothing and is no sign-in. True when the sign-in is complete, by this call or by another
    call of the session that came first."""
    c = t.human_session.c
    done = conn.execute(
        update(t.human_session)
        .where(c.id_hash == row.id_hash, c.sign_in_complete.is_(False), c.ended_at.is_(None))
        .values(state="full", sign_in_complete=True)
    )
    if done.rowcount == 1:
        _signed_in(conn, row.human_id, row.public_id, clock.now())
        return True
    # Read after the update, so it is the row as the update found it (READ COMMITTED).
    found = conn.execute(select(c.ended_at).where(c.id_hash == row.id_hash)).first()
    return found is not None and found.ended_at is None


def complete_sign_in(conn: Connection, row: Any, second_factor: str | None) -> tuple[str, str]:
    """The second step of a two-factor sign-in is done (§2.8.2): the session gets a fresh
    cookie value and CSRF token (the fixation rule applies now, not at the first
    factor), becomes `full`, and only now counts as a sign-in. Conditional on the row
    still owing that step, so of two concurrent completions one wins; the other raises
    `LookupError`."""
    deleted = conn.execute(select(t.human.c.deleted_at).where(t.human.c.id == row.human_id))
    if deleted.scalar() is not None:  # every way in ends here: none for a deleted account
        raise unauthenticated("this account was deleted")
    now = clock.now()
    session_id, csrf = secrets.token_urlsafe(32), secrets.token_hex(32)
    values: dict[str, Any] = {
        "id_hash": session_id_hash(session_id),
        "csrf_token": csrf,
        "state": "full",
        "sign_in_complete": True,
        "last_seen_at": now,
        "next": None,  # answered now
    }
    if second_factor is not None:
        values.update(second_factor=second_factor, second_factor_at=now)
    done = conn.execute(
        update(t.human_session)
        .where(
            t.human_session.c.id_hash == row.id_hash,
            t.human_session.c.sign_in_complete.is_(False),
            t.human_session.c.ended_at.is_(None),
        )
        .values(**values)
    )
    if done.rowcount != 1:
        raise LookupError("the sign-in was completed or ended meanwhile")
    _signed_in(conn, row.human_id, row.public_id, now)
    return session_id, csrf


# --- the device cookie (§2.6.5) ------------------------------------------------------

DEVICE_COOKIE = "maity_device"
DEVICE_LIFETIME = timedelta(days=400)
# One value per human who signed in on this browser; the oldest drop out past this.
DEVICE_VALUES = 4
# One value as `remember_device` makes it (`secrets.token_urlsafe`). Anything else in the
# presented cookie is dropped: Starlette unquotes a quoted cookie (octal escapes become control
# characters), and such a value joined into the new cookie fails `set_cookie` or comes back
# escaped.
_DEVICE_VALUE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _device_values(cookie: str | None) -> list[str]:
    values = (cookie or "").split(".")
    return [v for v in values if _DEVICE_VALUE.fullmatch(v)][-DEVICE_VALUES:]


def knows_device(conn: Connection, human_id: str, cookie: str | None) -> bool:
    """Whether this browser's device cookie holds a value of this human."""
    hashes = [digest(v) for v in _device_values(cookie)]
    if not hashes:
        return False
    found = conn.execute(
        select(t.human_device.c.value_hash).where(
            t.human_device.c.human_id == human_id, t.human_device.c.value_hash.in_(hashes)
        )
    ).first()
    return found is not None


def remember_device(conn: Connection, human_id: str, cookie: str | None) -> str | None:
    """At a completed sign-in: the cookie's new value when this browser held no value of
    this human, else None (the cookie stays as it is)."""
    if knows_device(conn, human_id, cookie):
        return None
    value = secrets.token_urlsafe(32)
    conn.execute(
        insert(t.human_device).values(
            value_hash=digest(value),
            human_id=human_id,
            created_at=clock.now(),
        )
    )
    return ".".join([*_device_values(cookie), value][-DEVICE_VALUES:])
