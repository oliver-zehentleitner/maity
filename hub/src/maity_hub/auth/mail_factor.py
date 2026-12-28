"""Mail as the second factor (docs/api.md §2.8.8).

With `second_factor: email` every human who has not enrolled TOTP gets a second step after
the first factor: the hub mails a link and a six-digit code to the verified address, bound to
the one second-factor session they were sent for, valid while it lives (15 minutes) and single
use. Token and code are stored as HMAC-SHA-256 under `MAITY_MAIL_SIGNING_KEY` on the session,
never in a log or an event. This module sends the mail and checks what comes back; the session's
state and the gate are `second_factor`'s.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, select, true, update

from maity_hub import catalog, clock
from maity_hub import tables as t
from maity_hub.auth import totp
from maity_hub.config import Settings
from maity_hub.errors import ApiError, rate_limited
from maity_hub.mail import outbox
from maity_hub.mail import settings as mail_settings
from maity_hub.notifications.address import verified_row
from maity_hub.ratelimit import Limiter
from maity_hub.text_language import text_language

LIFETIME = timedelta(minutes=15)  # a mail-factor session's life, and the link's and code's
PER_SESSION = 3  # mails one session may be sent, the first included
# 10 mails per human and hour, the first factor's mail counting (§2.8.8).
BY_HUMAN = Limiter(10, 60 * 60, name="auth.mail_factor.BY_HUMAN")
VIA = "email"
UNAVAILABLE = "email_unavailable"  # the `method` of the account record when no mail can go


def _token_mac(key: bytes, id_hash: str, token: str) -> str:
    return hmac.new(
        key, f"mail-factor-token:{id_hash}:{token}".encode(), hashlib.sha256
    ).hexdigest()


def _code_mac(key: bytes, id_hash: str, code: str) -> str:
    return hmac.new(key, f"mail-factor-code:{id_hash}:{code}".encode(), hashlib.sha256).hexdigest()


def _key(hub: Settings) -> bytes | None:
    return hub.mail.signing_key


def mail_ready(conn: Connection, hub: Settings) -> bool:
    """Whether the mail settings are complete and enabled, and the signing key is there."""
    resolved = mail_settings.resolve(conn, hub.mail, hub.secret_key)
    return mail_settings.ready(resolved, signing_key=True)


def address_of(conn: Connection, human_id: str) -> Any:
    """The human's notification row when its address is verified, else None. Kept for
    `second_factor`, which moves to `address.verified_row` after #1756."""
    return verified_row(conn, human_id)


def ever_had_address(conn: Connection, human_id: str) -> bool:
    flag = conn.execute(
        select(t.notification_settings.c.address_ever_verified).where(
            t.notification_settings.c.human_id == human_id
        )
    ).scalar()
    return bool(flag)


def _body(
    language: str,
    name: str,
    *,
    link: str | None,
    code: str,
    method: str,
    when: str,
    ip: str | None,
    browser: str | None,
    system: str | None,
) -> str:
    """The mail: the first factor's method, what the hub observed (time, address) and what the
    browser claims, the link (not in a step-up's mail), the code, and what to do if it was not
    the human (§2.8.8)."""
    name = " ".join(name.split())
    where = ip or "?"
    claimed = f"{browser or '?'} / {system or '?'}"
    words = catalog.section("factor", language)
    by_password = method == "password"
    use = (
        words["with_link"].format(link=link, code=code)
        if link
        else words["without_link"].format(code=code)
    )
    return words["mail"].format(
        name=name,
        how=words["how_password" if by_password else "how_session"],
        use=use,
        when=when,
        where=where,
        claimed=claimed,
        advice=words["advice_password" if by_password else "advice_session"],
    )


def send(
    conn: Connection,
    hub: Settings,
    row: Any,
    *,
    with_link: bool = True,
) -> str:
    """Mail a new link and code to the session `row` (a second-factor session, or a full one for
    a step-up, which gets a code only). Returns `sent`; `rate_limited`, `mail_not_configured`
    and `address_unverified` are refused (§2.8.8). The session's three count for a
    second-factor session only: a full session that steps up often is held by the hour's ten
    alone. A new mail voids the earlier link and code."""
    key = _key(hub)
    if key is None or not mail_ready(conn, hub):
        raise ApiError(409, "mail_not_configured", "the instance's mail settings are not complete")
    to, suppressed = _target(conn, row.human_id)
    now = clock.now()
    # the session's three: it will not send again, so the wait is the session's life left
    left = max(int((row.created_at + LIFETIME - now).total_seconds()), 1)
    if row.state == "second_factor" and row.mail_sent >= PER_SESSION:
        raise rate_limited(left)
    wait = BY_HUMAN.blocked(row.human_id)  # the human's ten an hour; a step-up counts here only
    if wait:
        raise rate_limited(wait)
    token = secrets.token_urlsafe(32)
    code = totp.new_six()
    if suppressed:
        # An unconfirmed address that is blocked or another account's (§2.11.4): stored values
        # that are no MAC of anything sent, so no link or code exists that could match, while
        # the session reads `mail: sent` as for a mail that went out.
        token_mac, code_mac = secrets.token_hex(32), secrets.token_hex(32)
    else:
        token_mac, code_mac = _token_mac(key, row.id_hash, token), _code_mac(key, row.id_hash, code)
    stored = conn.execute(
        update(t.human_session)
        .where(t.human_session.c.id_hash == row.id_hash)
        # the count in the statement, not only the row read above: two sends at once both
        # read two, and only one of them may take the third
        .where(
            t.human_session.c.mail_sent < PER_SESSION if row.state == "second_factor" else true()
        )
        .values(
            mail_token_mac=token_mac if with_link else None,
            mail_code_mac=code_mac,
            mail_sent=t.human_session.c.mail_sent + 1,
            mail_sent_at=now,
        )
    )
    if stored.rowcount != 1:
        raise rate_limited(left)
    BY_HUMAN.hit(row.human_id)  # after the update: the loser of a race has sent nothing
    if suppressed:
        return "sent"  # the same answer, and the same buckets spent (§2.11.4)
    human = conn.execute(select(t.human).where(t.human.c.id == row.human_id)).one()
    language = text_language(conn, row.human_id)
    link = (
        f"{hub.public_url.rstrip('/')}/sign-in/second-factor/email#{token}" if with_link else None
    )
    body = _body(
        language,
        human.display_name,
        link=link,
        code=code,
        method="password" if row.method == "password" else row.method,
        when=clock.rfc3339(clock.now()),
        ip=row.ip,
        browser=row.browser,
        system=row.os,
    )
    outbox.enqueue(
        conn,
        kind="second_factor",  # a late code is useless: over its budget it is dropped, not held
        to=to,
        human_id=row.human_id,
        subject=catalog.section("factor", language)["subject"],
        body=body,
    )
    return "sent"


def _target(conn: Connection, human_id: str) -> tuple[str, bool]:
    """Where the mail goes and whether it is held back: the verified address; else, for an
    unconfirmed account (§2.11.4, §2.8.8), its unconfirmed address, checked at this moment and
    held back when it is blocked or another account's verified address. Without either,
    `address_unverified`, an `address_taken` that voided the unconfirmed address included."""
    from maity_hub import unconfirmed

    address = verified_row(conn, human_id)
    if address is not None:
        return str(address.address), False
    target = unconfirmed.factor_target(conn, human_id)
    if target is None:
        raise ApiError(409, "address_unverified", "the account has no verified address")
    return target


def check(
    conn: Connection, hub: Settings, row: Any, *, code: str | None, token: str | None
) -> bool:
    """Whether the code or the token is the one mailed to this session and still unused. It is
    used up by the one conditional update, so of two concurrent checks one wins; a wrong or used
    value is the caller's to count (§2.8.6)."""
    key = _key(hub)
    if key is None:
        return False
    # A mail lives 15 minutes, in a session that lives for days too (a step-up's code, §2.8.8).
    if row.mail_sent_at is None or clock.now() - row.mail_sent_at >= LIFETIME:
        return False
    column = t.human_session.c
    if code is not None:
        text = totp.normalise_six(code)
        if text is None:
            return False
        match = column.mail_code_mac == _code_mac(key, row.id_hash, text)
    elif token is not None:
        match = column.mail_token_mac == _token_mac(key, row.id_hash, token)
    else:
        return False
    return _use(conn, row, match)


def _use(conn: Connection, row: Any, match: Any) -> bool:
    column = t.human_session.c
    used = conn.execute(
        update(t.human_session)
        .where(column.id_hash == row.id_hash, column.ended_at.is_(None), match)
        .values(mail_token_mac=None, mail_code_mac=None)
    )
    return used.rowcount == 1


# --- the admin's confirmation of turning it on -----------------------------------------


def _confirm_mac(key: bytes, id_hash: str, nonce: str, code: str) -> str:
    """Its own domain, so a step-up's code never turns the setting on, nor the other way round;
    the nonce is the open confirmation's, so a newer `PATCH` by any admin voids this one."""
    return hmac.new(
        key, f"mail-factor-confirm:{id_hash}:{nonce}:{code}".encode(), hashlib.sha256
    ).hexdigest()


def send_confirmation(conn: Connection, hub: Settings, row: Any, nonce: str) -> None:
    """Mail the admin in session `row` the code that turns `email` on (§2.8.8, "Turning it on"):
    proof that a mail of this hub arrived, not just that the server took it."""
    key = _key(hub)
    address = verified_row(conn, row.human_id)
    if key is None or address is None:  # the caller refused both before it came here
        raise ApiError(409, "mail_not_configured", "the instance's mail settings are not complete")
    wait = BY_HUMAN.hit(row.human_id)
    if wait:
        raise rate_limited(wait)
    code = totp.new_six()
    conn.execute(
        update(t.human_session)
        .where(t.human_session.c.id_hash == row.id_hash)
        .values(
            mail_token_mac=None,
            mail_code_mac=_confirm_mac(key, row.id_hash, nonce, code),
            mail_sent_at=clock.now(),
        )
    )
    words = catalog.section("factor", text_language(conn, row.human_id))
    outbox.enqueue(
        conn,
        kind="second_factor",
        to=address.address,
        human_id=row.human_id,
        subject=words["confirm_subject"],
        body=words["confirm_mail"].format(code=code),
    )


def check_confirmation(conn: Connection, hub: Settings, row: Any, nonce: str, code: str) -> bool:
    key, text = _key(hub), totp.normalise_six(code)
    if key is None or text is None:
        return False
    if row.mail_sent_at is None or clock.now() - row.mail_sent_at >= LIFETIME:
        return False
    match = t.human_session.c.mail_code_mac == _confirm_mac(key, row.id_hash, nonce, text)
    return _use(conn, row, match)


def address_hint(conn: Connection, human_id: str) -> str | None:
    """The verified address as the second step may show it: its first character and its domain
    (§2.8.7); for an unconfirmed account its unconfirmed address (§2.8.2). None without one."""
    from maity_hub import unconfirmed

    row = verified_row(conn, human_id)
    if row is not None:
        shown = str(row.address)
    else:
        target = unconfirmed.factor_target(conn, human_id)
        if target is None:
            return None
        shown = target[0]
    local, _, domain = shown.rpartition("@")
    return f"{local[:1]}***@{domain}"


def state_of(row: Any) -> dict[str, Any]:
    """What `GET /auth/session` says of the mail of a second-factor session: `sent`,
    `rate_limited` with `retry_after` (the session's three, or the human's ten an hour), or
    `unavailable` (no mail could be sent: §2.8.8)."""
    if row.mail_code_mac is not None:
        return {"mail": "sent"}
    wait = BY_HUMAN.blocked(row.human_id)
    if row.mail_sent >= PER_SESSION:
        left = row.created_at + LIFETIME - clock.now()
        return {"mail": "rate_limited", "retry_after": max(int(left.total_seconds()), 1)}
    if wait:
        return {"mail": "rate_limited", "retry_after": max(int(wait), 1)}
    return {"mail": "unavailable"}
