"""Two-factor sign-in for humans (docs/api.md §2.8): the enrolment and its proof, the
second step of a sign-in, step-up before sensitive calls, recovery codes, and the
instance policy's effect on a session.

A session's stored `state` is `full`, `second_factor` (the first factor is done, the
code is not) or `enrolment` (the policy wants a factor first). Whether a full session
must enrol is worked out on every call, not stored: a session the human already held
when the policy was turned on, or when they became an owner, is held at enrolment from
its next call without a write (§2.8.5).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, delete, false, func, insert, or_, select, true, update

from maity_hub import admin, clock, handles, secretbox, write_guard
from maity_hub import tables as t
from maity_hub.auth import mail_factor, passwords, sessions, totp
from maity_hub.auth.caller import Caller, account_status_of, session_expires_at
from maity_hub.auth.permitted import API, Calls
from maity_hub.auth.sign_in_settings import second_factor_policy
from maity_hub.chunks import slices
from maity_hub.config import Settings
from maity_hub.db import xact_lock
from maity_hub.errors import (
    ApiError,
    invalid,
    rate_limited,
    require_secret_key,
    unauthenticated,
)
from maity_hub.notifications import records, tokens
from maity_hub.ratelimit import Attempt, Counter, Limiter
from maity_hub.text_language import text_language

SECOND_STEP = timedelta(minutes=5)  # a second-factor session's life
# The longest of them, a mail session's: what the wrong codes of one session are counted over, so
# that none of its 15 minutes leaves the window (§2.8.8).
SESSION_LIFE = mail_factor.LIFETIME
FRESH = timedelta(minutes=10)  # the password's proof and the step-up's window
TRUSTED_AGE = timedelta(hours=24)  # the proof for an account without a password
ENROLMENT = timedelta(minutes=10)  # an unconfirmed enrolment
RECOVERY_CODES = 10
WRONG_PER_SESSION = 5

# 10 wrong codes per human in 15 minutes, every kind of check alike (§2.8.6).
WRONG_BY_HUMAN = Limiter(10, 15 * 60, name="auth.second_factor.WRONG_BY_HUMAN")


# The method of the `second_factor_failed` written when a human's wrong codes reach the daily cap
# (§2.8.6); its mail carries the link that lifts the cap (`UNLOCK_PURPOSE`, §18.6).
DAILY_LIMIT = "daily_limit"
UNLOCK_PURPOSE = "second_factor_unlock"

ENROLMENTS_BY_HUMAN = Limiter(5, 60 * 60, name="auth.second_factor.ENROLMENTS_BY_HUMAN")
WRONG_IN_SESSION = "auth.second_factor.wrong_in_session"  # its bucket across replicas
# Wrong codes per second-factor session, by its hash, over the longest session's life: no
# session outlives the window, so every wrong code of a live session counts.
WRONG_CODES_IN_SESSION = Counter(WRONG_IN_SESSION, SESSION_LIFE.total_seconds())

SECRET_FIELD = "second_factor.secret"
_CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"
_CROCKFORD_READ = str.maketrans({"i": "1", "l": "1", "o": "0"})

# What a second-factor and an enrolment session may call (§2.8.2, §2.8.5).
SECOND_STEP_CALLS = Calls(
    ("GET", "/bootstrap"),  # its parts are gated one by one (§5.4)
    ("GET", "/auth/session"),
    ("POST", "/auth/second-factor/verify"),
    ("POST", "/auth/second-factor/email"),  # under `via: email` (§2.8.8)
    ("POST", "/auth/logout"),
)
# A session in good standing that was full before it was held at enrolment keeps the
# decisions its standing allows, "This was me" on a sign-in alert among them (§2.8.5): the
# list that shows the alert, the call that marks it and the confirm itself.
MOVED_ENROLMENT_CALLS = Calls(
    ("GET", "/me/notifications"),
    ("POST", "/me/notifications/read"),
    ("POST", "/auth/sessions/{public_id}/confirm"),
)
ENROLMENT_CALLS = Calls(
    ("GET", "/bootstrap"),  # its parts are gated one by one (§5.4)
    ("GET", "/auth/session"),
    ("POST", "/auth/logout"),
    ("POST", "/auth/reauthenticate"),
    ("GET", "/auth/second-factor"),
    ("POST", "/auth/second-factor/totp"),
    ("POST", "/auth/second-factor/totp/confirm"),
)
# An unconfirmed account's enrolment session also reaches its address's confirmation, so that
# neither waits on the other (§2.8.5, §2.11.4); a confirmed account's does not.
UNCONFIRMED_ENROLMENT_CALLS = Calls(
    ("POST", "/me/address-confirmation"),
    ("POST", "/me/address-confirmation/confirm"),
)
# The two ways out of a `via: email` second-factor session of an unconfirmed account without
# TOTP, so an address that was taken or never arrives does not hold the identity (§2.8.2,
# §2.11.4); each takes the password in its body.
UNCONFIRMED_SECOND_STEP_CALLS = Calls(
    ("POST", "/me/address-confirmation"),
    ("POST", "/me/deletion"),
)


# --- reading -------------------------------------------------------------------------


def policy(conn: Connection, hub: Settings) -> str:
    return second_factor_policy(conn, hub)


def factor_of(conn: Connection, human_id: str, *, lock: bool = False) -> Any:
    query = select(t.second_factor).where(t.second_factor.c.human_id == human_id)
    return conn.execute(query.with_for_update() if lock else query).first()


def enrolled(factor: Any) -> bool:
    return factor is not None and factor.secret is not None


def owns_a_project(conn: Connection, human_id: str) -> bool:
    found = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.human_id == human_id,
            t.membership.c.trust == "owner",
            t.membership.c.removed_at.is_(None),
        )
    ).first()
    return found is not None


def must_enrol(
    conn: Connection, hub: Settings, human_id: str, *, current: str | None = None
) -> bool:
    """`required_admins` for an instance admin or a project owner, or after a reset,
    and no factor yet; never while the policy is `off` (§2.8.3, §2.8.5). `current` is the
    policy when the caller has read it already."""
    if current is None:
        current = policy(conn, hub)
    if current == "off":
        return False
    factor = factor_of(conn, human_id)
    if enrolled(factor):
        return False
    reset = factor is not None and factor.reset_required
    if current == "email":
        # With a verified address the mail is the factor, after a reset too: the reset itself
        # went through that mailbox (§2.8.3, §2.8.8), and an enrolment on the first factor
        # alone would let whoever holds the password install their own app. Without one:
        # enrol when there never was one or the operator reset it; an address that was and is
        # lost fails closed at the second step.
        if mail_factor.address_of(conn, human_id) is not None:
            return False
        if _unconfirmed(conn, human_id):
            # Never "never had one": its mail factor goes to the unconfirmed address, which an
            # enrolment on the first factor alone would skip (§2.8.8, §2.11.3).
            return False
        return reset or not mail_factor.ever_had_address(conn, human_id)
    if reset:
        return True
    return current == "required_admins" and (
        admin.is_instance_admin(conn, human_id) or owns_a_project(conn, human_id)
    )


def _unconfirmed(conn: Connection, human_id: str) -> bool:
    from maity_hub import unconfirmed  # here: `unconfirmed` imports from the auth package

    return unconfirmed.is_unconfirmed(conn, human_id)


def asks(conn: Connection, hub: Settings, human_id: str, *, current: str | None = None) -> bool:
    """Whether a sign-in of this human has a second step: TOTP when enrolled, and under
    `email` the mail for everyone else who has, or once had, an address (§2.8.8). `current`
    is the policy when the caller has read it already."""
    if current is None:
        current = policy(conn, hub)
    if current == "off":
        return False
    if enrolled(factor_of(conn, human_id)):
        return True
    return current == "email" and not must_enrol(conn, hub, human_id, current=current)


def via(conn: Connection, hub: Settings, human_id: str) -> str:
    """`totp` for an enrolled human, else `email` (§2.8.8): TOTP before mail."""
    return "totp" if enrolled(factor_of(conn, human_id)) else mail_factor.VIA


def step_life(conn: Connection, hub: Settings, row: Any) -> timedelta:
    """A second-factor session's life: 5 minutes, 15 under `via: email` (§2.8.2, §2.8.8)."""
    if via(conn, hub, row.human_id) == mail_factor.VIA:
        return mail_factor.LIFETIME
    return SECOND_STEP


# --- the session's state and the gate ------------------------------------------------


class SessionEnded(Exception):
    """The gate found a session that has to end at this call. The gate runs inside the
    authentication transaction, which a refusal rolls back, so it cannot end the
    session itself: `deps` ends it in a transaction of its own, then answers 401."""

    def __init__(self, id_hash: str, by: str) -> None:
        super().__init__(by)
        self.id_hash, self.by = id_hash, by


def state(conn: Connection, hub: Settings, row: Any) -> str:
    """The effective state of a live session: `full`, `second_factor`, `enrolment`, or
    `ended` / `expired` when the session has to end at this call."""
    current = policy(conn, hub)  # read once: this runs before every dashboard call
    off = current == "off"
    if row.state == "second_factor":
        if off:
            return "ended"  # §2.8.5: open second steps end when the policy turns off
        if via(conn, hub, row.human_id) == mail_factor.VIA and current != "email":
            return "ended"  # switched away from `email`: the first factor is done again (§2.8.8)
        if clock.now() - row.created_at >= step_life(conn, hub, row):
            return "expired"
        return "second_factor"
    if not row.sign_in_complete:  # an enrolment session (§2.8.5)
        if off:
            return "ended"
        if asks(conn, hub, row.human_id, current=current):
            # The human enrolled elsewhere meanwhile, or the policy came to ask for a factor
            # they have (the mail): this sign-in never gave a code, so it ends rather than
            # becoming a full session without one.
            return "ended"
        if must_enrol(conn, hub, row.human_id, current=current):
            return "enrolment"
        # The policy no longer asks and no factor exists: the sign-in completes as it is,
        # unless the session was ended since `row` was read: then the call is an ended
        # session's, refused as authentication refuses one.
        if not sessions.complete_in_place(conn, row):
            raise unauthenticated("the session has ended or expired")
        return "full"
    return "enrolment" if must_enrol(conn, hub, row.human_id, current=current) else "full"


def gate(conn: Connection, hub: Settings, caller: Caller, method: str, path: str) -> None:
    """Refuse every call a second-factor or enrolment session may not make, before any
    side effect of the route (§2.8.2, §2.8.5)."""
    if caller.kind != "human" or caller.human_session is None:
        return
    # The row authentication read in this transaction, after its writes locked it; `_session`
    # only for a caller built without it.
    row = caller.session_row
    if row is None:
        row = _session(conn, caller.human_session)
    current = state(conn, hub, row)
    if current == "full":
        return
    if current in ("ended", "expired"):
        by = "expired" if current == "expired" else "second_factor_disabled"
        raise SessionEnded(row.id_hash, by)
    # A path without `/api/v1` is read as one below it; only API routes come here.
    below = path.removeprefix(API)
    if current == "second_factor" and _way_out(conn, hub, row, method, below):
        return  # replacing the address, or the deletion, with the password (§2.11.4)
    if current == "second_factor" and not SECOND_STEP_CALLS.admits(method, below):
        raise refused("second_factor_required", "this session owes the second factor")
    if current == "enrolment" and _moved_call(conn, caller, row, method, below):
        return  # a session in good standing moved into enrolment keeps "This was me" (§2.8.5)
    if current == "enrolment" and _unconfirmed_call(conn, row, method, below):
        return  # its address's confirmation (§2.11.4)
    if current == "enrolment" and not ENROLMENT_CALLS.admits(method, below):
        raise refused("second_factor_enrolment_required", "set up the second factor first")


def _unconfirmed_call(conn: Connection, row: Any, method: str, path: str) -> bool:
    """Whether the call is one of an unconfirmed account's two confirmation calls, which its
    enrolment session reaches (§2.8.5, §2.11.4)."""
    if not UNCONFIRMED_ENROLMENT_CALLS.admits(method, path):
        return False
    return _unconfirmed(conn, row.human_id)


def _way_out(conn: Connection, hub: Settings, row: Any, method: str, path: str) -> bool:
    """Whether the call is one of the two ways out a `via: email` second-factor session of an
    unconfirmed account without TOTP reaches, each with the password in its body (§2.8.2,
    §2.11.4); never from a `via: totp` session, nor for a confirmed account."""
    if not UNCONFIRMED_SECOND_STEP_CALLS.admits(method, path):
        return False
    return via(conn, hub, row.human_id) == mail_factor.VIA and _unconfirmed(conn, row.human_id)


def is_way_out(conn: Connection, hub: Settings, caller: Caller) -> bool:
    """Whether the caller is such a second-factor session (§2.11.4, "From a second-factor
    session"): the route then takes the password in the body as its proof."""
    row = caller.session_row
    if caller.kind != "human" or row is None or row.state != "second_factor":
        return False
    return via(conn, hub, row.human_id) == mail_factor.VIA and _unconfirmed(conn, row.human_id)


def _moved_call(conn: Connection, caller: Caller, row: Any, method: str, path: str) -> bool:
    """Whether the call is one a session moved into enrolment keeps (§2.8.5): only a session
    whose sign-in was complete before it was moved (a fresh enrolment sign-in is not), and
    only while it is in good standing."""
    if not row.sign_in_complete or not MOVED_ENROLMENT_CALLS.admits(method, path):
        return False
    return sessions.good_standing(row, account_status=account_status_of(conn, caller))


def _session(conn: Connection, id_hash: str) -> Any:
    return conn.execute(select(t.human_session).where(t.human_session.c.id_hash == id_hash)).one()


def session_view(conn: Connection, hub: Settings, row: Any) -> dict[str, Any] | None:
    """What `GET /auth/session` answers for a session that owes a step, else None."""
    current = state(conn, hub, row)
    if current not in ("second_factor", "enrolment"):
        return None
    if current == "second_factor":
        expires = row.created_at + step_life(conn, hub, row)
    else:
        expires = session_expires_at(row)
    shown: dict[str, Any] = {
        "second_factor": "required" if current == "second_factor" else "enrolment_required",
        "session_id": row.public_id,
        "csrf_token": row.csrf_token,
        "expires_at": clock.rfc3339(expires),
    }
    if current == "second_factor":
        shown["via"] = via(conn, hub, row.human_id)
        if shown["via"] == mail_factor.VIA:
            shown.update(mail_factor.state_of(row))
            hint = mail_factor.address_hint(conn, row.human_id)
            if hint is not None:
                shown["address_hint"] = hint
    return shown


# --- after the first factor ----------------------------------------------------------


def begin(
    conn: Connection,
    hub: Settings,
    human_id: str,
    *,
    method: str,
    address: str,
    user_agent: str | None,
    approved_by: str | None = None,
    next_route: str | None = None,
    provider: str | None = None,
) -> tuple[str, str, str, str]:
    """The session a completed first factor gets: (cookie value, CSRF token, public id,
    state). An enrolled human's goes to the second step; one the policy wants enrolled
    to enrolment; everyone else's is a full sign-in at once (§2.8.2, §2.8.5). `provider` names
    the sign-in provider of `method: provider` (§2.11.3)."""
    if asks(conn, hub, human_id):
        chosen = "second_factor"
    elif must_enrol(conn, hub, human_id):
        chosen = "enrolment"
    else:
        chosen = "full"
    session_id, csrf, public_id = sessions.create(
        conn,
        human_id,
        method=method,
        address=address,
        user_agent=user_agent,
        approved_by=approved_by,
        state=chosen,
        next_route=next_route if chosen != "full" else None,
        provider=provider,
    )
    if chosen == "second_factor" and via(conn, hub, human_id) == mail_factor.VIA:
        _first_mail(conn, hub, public_id)
    return session_id, csrf, public_id, chosen


def _first_mail(conn: Connection, hub: Settings, public_id: str) -> None:
    """The mail of the first factor, sent the moment it succeeds (§2.8.8). No mail is no failure
    of the sign-in: the session stands, `GET /auth/session` says `mail: unavailable` or
    `rate_limited`, and an account that had an address and lost it gets its record."""
    row = conn.execute(
        select(t.human_session).where(t.human_session.c.public_id == public_id)
    ).one()
    try:
        mail_factor.send(conn, hub, row)
    except ApiError as refused_mail:
        if refused_mail.code == "address_unverified" and mail_factor.ever_had_address(
            conn, row.human_id
        ):
            failed(conn, row.human_id, mail_factor.UNAVAILABLE, row.ip, row.browser, row.os)


# --- codes -----------------------------------------------------------------------------


def _key(hub: Settings) -> bytes:
    return require_secret_key(hub.secret_key)


def _open(hub: Settings, sealed: bytes) -> bytes:
    """Either key during a rotation (`secretbox.open_either`); `maity-hub rekey` reseals."""
    try:
        return secretbox.open_either(_key(hub), SECRET_FIELD, sealed)
    except secretbox.SealedError:
        raise ApiError(
            409, "secret_key_missing", "MAITY_SECRET_KEY no longer opens the stored secrets"
        ) from None


def _recovery_hash(key: bytes, human_id: str, code: str) -> str:
    message = f"recovery_code\x00{human_id}\x00{code}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def normalised_recovery(code: str) -> str | None:
    """Case, spaces and the hyphen ignored, `i`/`l` read as `1`, `o` as `0`."""
    text = "".join(code.split()).replace("-", "").lower().translate(_CROCKFORD_READ)
    if len(text) != 10 or any(c not in _CROCKFORD for c in text):
        return None
    return text


def _new_recovery_codes(conn: Connection, key: bytes, human_id: str) -> list[str]:
    conn.execute(delete(t.recovery_code).where(t.recovery_code.c.human_id == human_id))
    codes = ["".join(secrets.choice(_CROCKFORD) for _ in range(10)) for _ in range(RECOVERY_CODES)]
    key_id = secretbox.key_id(key)  # which key: a rotation counts the codes it cannot rekey
    conn.execute(
        insert(t.recovery_code),
        [
            {"human_id": human_id, "code_hash": _recovery_hash(key, human_id, c), "key_id": key_id}
            for c in codes
        ],
    )
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def _recovery_hashes(hub: Settings, human_id: str, text: str) -> list[str]:
    """What a recovery code may be stored as: its HMAC under the instance key and, during a
    rotation, under the previous key too. The code itself is not stored, so `maity-hub rekey`
    cannot recompute it: a code made before the rotation works until the old key is removed,
    then gets the answer of any wrong code (hub/context/secrets.md)."""
    hashes = [_recovery_hash(_key(hub), human_id, text)]
    old = secretbox.previous()
    if old is not None:
        hashes.append(_recovery_hash(old, human_id, text))
    return hashes


def _working(column: Any) -> Any:
    """The recovery codes the hub accepts now, by their key id: under the key in force, under
    the old one while a rotation runs, and from before key ids were stored (the key in force
    then: the start of a rotation labels them with the old key, `tell_rotation`). A code under
    any other key gets the answer of a wrong one (§2.8.1), so it is not counted as left. Where
    no key was configured nothing can be judged and every code counts."""
    current = secretbox.current_id()
    if current is None:
        return true()
    ids = [current]
    old = secretbox.previous()
    if old is not None:
        ids.append(secretbox.key_id(old))
    return or_(column.is_(None), column.in_(ids))


def _expiring(column: Any) -> Any:
    """The recovery codes that work only while the old key is set: under it, or from before
    key ids were stored, which a rotation's start labels with it (`tell_rotation`)."""
    old = secretbox.previous()
    if old is None or secretbox.current_id() is None:
        return false()
    return or_(column.is_(None), column == secretbox.key_id(old))


def recovery_codes_left(conn: Connection, human_id: str) -> int:
    """The unused recovery codes that work now: after a rotation, a code under the removed
    key is not one (§2.8.1)."""
    return _count_unused(conn, human_id, _working)


def recovery_codes_expiring(conn: Connection, human_id: str) -> int:
    """The unused recovery codes that stop working when the old key is removed; 0 outside a
    rotation (§2.8.1)."""
    return _count_unused(conn, human_id, _expiring)


def _count_unused(conn: Connection, human_id: str, which: Any) -> int:
    return int(
        conn.execute(
            select(func.count())
            .select_from(t.recovery_code)
            .where(
                t.recovery_code.c.human_id == human_id,
                t.recovery_code.c.used_at.is_(None),
                which(t.recovery_code.c.key_id),
            )
        ).scalar_one()
    )


def _consume_totp(conn: Connection, hub: Settings, factor: Any, code: str) -> bool:
    """The code's step is consumed only if newer than the last one used, and only
    while the factor is still the one the code was checked against — same generation,
    same sealed secret — by one conditional update: of two concurrent checks with one
    code one wins, and a code of a factor replaced meanwhile wins nothing (§2.8.2)."""
    secret = _open(hub, factor.secret)
    step = totp.matching_step(secret, code, clock.now().timestamp(), factor.last_step)
    if step is None:
        return False
    row = t.second_factor.c
    done = conn.execute(
        update(t.second_factor)
        .where(
            row.human_id == factor.human_id,
            row.generation == factor.generation,
            row.secret == factor.secret,
            row.last_step.is_(None) | (row.last_step < step),
        )
        .values(last_step=step, last_used_at=clock.now())
    )
    return done.rowcount == 1


def _consume_recovery(conn: Connection, hub: Settings, human_id: str, code: str) -> bool:
    text = normalised_recovery(code)
    if text is None:
        return False
    done = conn.execute(
        update(t.recovery_code)
        .where(
            t.recovery_code.c.human_id == human_id,
            t.recovery_code.c.code_hash.in_(_recovery_hashes(hub, human_id, text)),
            t.recovery_code.c.used_at.is_(None),
        )
        .values(used_at=clock.now())
    )
    if done.rowcount != 1:
        return False
    _move_generation(conn, human_id)
    return True


def check(
    conn: Connection,
    hub: Settings,
    human_id: str,
    *,
    code: str | None,
    recovery_code: str | None,
    seen: tuple[str | None, str | None, str | None] = (None, None, None),
) -> str | None:
    """Check one code of an enrolled human: `totp` or `recovery_code` when right, None
    when wrong (counted against the human's limits). `rate_limited` once a limit is
    spent, before anything is checked (§2.8.6). `seen` is the caller's address, browser and
    system, for the alert at the daily cap."""
    with Attempt(WRONG_BY_HUMAN, human_id) as attempt:
        # The factor's row first, locked to the end of the transaction: a confirmation, a
        # reset or new recovery codes (which lock it first too) wait for this check, in one
        # lock order with the recovery codes below, and so does the day's count.
        factor = factor_of(conn, human_id, lock=True)
        if not enrolled(factor):
            return None
        refuse_over_day(conn, hub, human_id)
        if code is not None and _consume_totp(conn, hub, factor, code):
            return "totp"
        if recovery_code is not None and _consume_recovery(conn, hub, human_id, recovery_code):
            changed(
                conn,
                human_id,
                "recovery_code_used",
                handles.of_human_required(conn, human_id),
                recovery_codes_left=recovery_codes_left(conn, human_id),
            )
            return "recovery_code"
        attempt.wrong()
        _count_day(conn, hub, human_id, seen)
        return None


# --- the daily cap (§2.8.6) -----------------------------------------------------------------


def _today() -> str:
    return clock.now().astimezone(UTC).date().isoformat()


def _until_tomorrow() -> int:
    """Seconds until the UTC day ends, when the day's count no longer applies."""
    now = clock.now().astimezone(UTC)
    tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    return max(1, int((tomorrow - now).total_seconds()) + 1)


def _day(conn: Connection, human_id: str, day: str) -> Any:
    return conn.execute(
        select(t.second_factor_day).where(
            t.second_factor_day.c.human_id == human_id, t.second_factor_day.c.day == day
        )
    ).first()


def daily_limited() -> ApiError:
    return ApiError(
        429,
        "rate_limited",
        "too many wrong second-factor codes today",
        {"reason": DAILY_LIMIT},
        headers={"Retry-After": str(_until_tomorrow())},
    )


def refuse_over_day(conn: Connection, hub: Settings, human_id: str) -> None:
    """`rate_limited` (`reason: daily_limit`) while the human's wrong codes of the UTC day are
    at the cap and the human was told so, before a code is compared: a right one is refused
    too. A count at a cap lowered during the day that was never told lets one more code be
    compared, whose wrong answer writes the alert with its link (`_count_day`): nobody is
    refused without a way back. The caller holds the factor's row."""
    row = _day(conn, human_id, _today())
    if row is not None and row.alerted and row.wrong_codes >= hub.second_factor_wrong_per_day:
        raise daily_limited()


def _count_day(
    conn: Connection,
    hub: Settings,
    human_id: str,
    seen: tuple[str | None, str | None, str | None],
) -> None:
    """One more wrong code today, under the factor's row lock; the first one at or over the
    cap since the day began or the cap was last lifted writes `second_factor_failed`
    (`method: daily_limit`), whose mail carries the link that lifts the cap. The record names
    the human's password generation, which the link carries: a password change kills it.
    Earlier days of the human go: nothing reads them.

    The human's row is locked before the day's: the alert's record locks it too, and a
    password change locks it before it clears `alerted` (`password_resets.password_changed`),
    so every path takes the human before the day row. The factor's row comes before both:
    `check` holds it here, and a reset by mail locks it before the human's
    (`routes/password_reset._live`)."""
    records.lock_human(conn, human_id)
    day = _today()
    row = _day(conn, human_id, day)
    if row is None:
        conn.execute(
            delete(t.second_factor_day).where(
                t.second_factor_day.c.human_id == human_id, t.second_factor_day.c.day != day
            )
        )
        conn.execute(
            insert(t.second_factor_day).values(
                human_id=human_id, day=day, wrong_codes=1, unlocks=0, alerted=False
            )
        )
        wrong, unlocks, alerted = 1, 0, False
    else:
        wrong, unlocks, alerted = row.wrong_codes + 1, row.unlocks, bool(row.alerted)
    alert = not alerted and wrong >= hub.second_factor_wrong_per_day
    conn.execute(
        update(t.second_factor_day)
        .where(t.second_factor_day.c.human_id == human_id, t.second_factor_day.c.day == day)
        .values(wrong_codes=wrong, alerted=alerted or alert)
    )
    if alert:
        generation = conn.execute(
            select(t.human.c.password_generation).where(t.human.c.id == human_id)
        ).scalar_one()
        ip, browser, os = seen
        failed(
            conn,
            human_id,
            DAILY_LIMIT,
            ip,
            browser,
            os,
            day=day,
            unlocks=unlocks,
            password_generation=generation,
        )


def unlock_token(key: bytes, human_id: str, day: str, unlocks: int, generation: int) -> str:
    """The link's token: the human, the day, how often the cap was lifted that day and the
    password generation at the alert, so it works once, only that day, and not after a
    password change (§18.6)."""
    return tokens.make(
        key, {"h": human_id, "p": UNLOCK_PURPOSE, "d": day, "g": unlocks, "w": generation}
    )


def _unlockable(conn: Connection, hub: Settings, token: str, *, lock: bool) -> Any | None:
    """The day row the link lifts while the link still works, else None: signed by the hub,
    for today, not used, the alert written, and the password unchanged since."""
    payload = tokens.read(hub.mail.signing_key, token)
    if payload is None or payload.get("p") != UNLOCK_PURPOSE:
        return None
    human_id, day = payload.get("h"), payload.get("d")
    unlocks, generation = payload.get("g"), payload.get("w")
    if not isinstance(human_id, str) or day != _today():
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in (unlocks, generation)):
        return None
    if lock:
        write_guard.share(conn, human_id)  # before any other, as against a deletion
        factor_of(conn, human_id, lock=True)  # the lock order of every check
    row = _day(conn, human_id, day)
    current = conn.execute(
        select(t.human.c.password_generation).where(t.human.c.id == human_id)
    ).scalar()
    if row is None or row.unlocks != unlocks or not row.alerted or current != generation:
        return None
    return row


def unlock_page(conn: Connection, hub: Settings, token: str) -> str | None:
    """The human's language while the link works, else None; changes nothing."""
    row = _unlockable(conn, hub, token, lock=False)
    if row is None:
        return None
    return text_language(conn, row.human_id)


def unlock(conn: Connection, hub: Settings, token: str) -> bool:
    """The human pressed the button: today's count starts again from zero. Once per link: the
    update takes only the row at the link's count of lifts."""
    row = _unlockable(conn, hub, token, lock=True)
    if row is None:
        return False
    done = conn.execute(
        update(t.second_factor_day)
        .where(
            t.second_factor_day.c.human_id == row.human_id,
            t.second_factor_day.c.day == row.day,
            t.second_factor_day.c.unlocks == row.unlocks,
        )
        .values(wrong_codes=0, unlocks=row.unlocks + 1, alerted=False)
    )
    return done.rowcount == 1


def _check_mail(
    conn: Connection,
    hub: Settings,
    row: Any,
    code: str | None,
    token: str | None,
    *,
    refuse: bool = False,
) -> str | None:
    """`email` when the mailed code or token is right, None when wrong, counted against the
    human's limit like any wrong code (§2.8.6, §2.8.8). Only for a human without TOTP, under the
    `email` policy. `refuse` counts it wrong whatever it is: a blocked unconfirmed address."""
    with Attempt(WRONG_BY_HUMAN, row.human_id) as attempt:
        if policy(conn, hub) != "email" or via(conn, hub, row.human_id) != mail_factor.VIA:
            return None
        if not refuse and mail_factor.check(conn, hub, row, code=code, token=token):
            return mail_factor.VIA
        attempt.wrong()
        return None


def _refuse_off(conn: Connection, hub: Settings) -> None:
    if policy(conn, hub) == "off":
        raise refused("method_disabled", "the second factor is switched off")


def refused(reason: str, message: str) -> ApiError:
    return ApiError(403, "forbidden", message, {"reason": reason})


def _totp_is_the_only_way_in(conn: Connection, hub: Settings, human_id: str) -> bool:
    """Under `email` without a verified address, TOTP off would stop the human at the second step
    or send them back to enrolment (§2.8.8)."""
    return policy(conn, hub) == "email" and mail_factor.address_of(conn, human_id) is None


def refuse_losing_the_address(conn: Connection, hub: Settings, human_id: str) -> None:
    """Removing the verified address under `email` would lock out a human without TOTP (§2.8.8)."""
    if policy(conn, hub) == "email" and via(conn, hub, human_id) == mail_factor.VIA:
        raise refused(
            "second_factor_required", "the verified address is this account's second factor"
        )


def _count_wrong(id_hash: str) -> int:
    """The wrong codes of a second-factor session, this one included: across replicas on
    PostgreSQL (replicas.md 2bd65fec), counted over the current and the previous window of
    the longest second-factor session's life (`SESSION_LIFE`, a mail session's 15 minutes),
    which counts at least every wrong code of the session; in
    the process exactly, under a lock, so two wrong codes at once both count."""
    window = WRONG_CODES_IN_SESSION.add(id_hash)
    return window.current + window.previous


def _forget_wrong(id_hash: str) -> None:
    WRONG_CODES_IN_SESSION.clear(id_hash)


def code_invalid() -> ApiError:
    return ApiError(403, "code_invalid", "the code is wrong or was used")


# --- the second step of a sign-in ----------------------------------------------------


def verify(
    conn: Connection,
    hub: Settings,
    caller: Caller,
    *,
    code: str | None,
    recovery_code: str | None,
    email_code: str | None = None,
    email_token: str | None = None,
) -> tuple[str, str] | datetime | None:
    """`POST /auth/second-factor/verify`. From a second-factor session: the new cookie
    value and CSRF token of the completed sign-in. From a full session: a step-up, the
    time it is good until (§2.8.4). None for a wrong code, whose consequences — the
    count, the ended session, the alert — the caller commits before it refuses."""
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    _refuse_off(conn, hub)
    row = _session(conn, caller.human_session)
    human_id = row.human_id
    second_step = row.state == "second_factor"
    confirming: str | None = None
    if email_code is not None or email_token is not None:
        from maity_hub import unconfirmed  # here: `unconfirmed` imports from the auth package

        if second_step and policy(conn, hub) == "email":
            # An unconfirmed account's verify also confirms its address (§2.11.3): the
            # address's lock before the session's code is read and used, the global order.
            confirming = unconfirmed.lock_for_factor(conn, hub, human_id)
        used = _check_mail(
            conn,
            hub,
            row,
            email_code,
            # a step-up takes the code only, never the link's token (§2.8.8)
            email_token if second_step else None,
            # a blocked address is refused as a wrong code, a code issued before the block too
            refuse=confirming is not None and unconfirmed.blocked_for_factor(conn, confirming),
        )
        if used is not None and confirming is not None:
            outcome = unconfirmed.confirm_by_factor(conn, human_id, confirming)
            if outcome == "taken":
                raise ApiError(
                    409, "conflict", "another account has this address", {"reason": "address_taken"}
                )
            if outcome == "wrong":
                used = None
    else:
        used = check(
            conn,
            hub,
            human_id,
            code=code,
            recovery_code=recovery_code,
            seen=(row.ip, row.browser, row.os),
        )
    if used is None:
        if second_step:
            wrong = _count_wrong(row.id_hash)
            if wrong >= WRONG_PER_SESSION:
                _forget_wrong(row.id_hash)
                failed(conn, human_id, row.method, row.ip, row.browser, row.os)
                sessions.end(conn, [row], "second_factor_failed")
        elif WRONG_BY_HUMAN.blocked(human_id):
            # The tenth wrong step-up code in the window is told too (§2.8.2).
            failed(conn, human_id, "step_up", row.ip, row.browser, row.os)
        return None  # the caller commits what a wrong code caused, then refuses
    if second_step:
        _forget_wrong(row.id_hash)
        try:
            return sessions.complete_sign_in(conn, row, used)
        except LookupError:
            raise code_invalid() from None
    now = clock.now()
    conn.execute(
        update(t.human_session)
        .where(t.human_session.c.id_hash == row.id_hash)
        .values(second_factor_at=now)
    )
    return now + FRESH


# --- step-up ---------------------------------------------------------------------------


def require_step_up(conn: Connection, hub: Settings, caller: Caller) -> None:
    """A sensitive call of an enrolled human needs the factor within the last 10
    minutes on the calling session (§2.8.4); otherwise it changes nothing."""
    step_up_if_asked(conn, hub, caller)


def step_up_if_asked(conn: Connection, hub: Settings, caller: Caller) -> bool:
    """`require_step_up`, and whether the factor was asked for: True when the human is asked
    and the factor is fresh, False when nobody asks. A caller that picks another proof for a
    human who is not asked reads the answer here, from the one reading that also enforced the
    factor, never from a second one."""
    if caller.kind != "human" or caller.human_session is None:
        return False
    if not asks(conn, hub, caller.principal_id):
        return False
    row = _session(conn, caller.human_session)
    if row.second_factor_at is None or clock.now() - row.second_factor_at >= FRESH:
        raise refused("step_up_required", "this call needs your second factor first")
    return True


# --- enrolment ---------------------------------------------------------------------------


def require_proof(conn: Connection, caller: Caller) -> Any:
    """§2.8.1: the password within the last 10 minutes on the calling session, or, for an
    account without one, a session in good standing at least 24 hours old. Returns the
    session row."""
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    row = _session(conn, caller.human_session)
    human = conn.execute(select(t.human).where(t.human.c.id == row.human_id)).one()
    now = clock.now()
    if has_password(human):
        if row.password_at is None or now - row.password_at >= FRESH:
            raise refused("reauthentication_required", "give your password again first")
        return row
    if not sessions.good_standing(row, account_status=human.account_status):
        raise sessions.not_in_good_standing("only a session in good standing may do this")
    if now - row.created_at < TRUSTED_AGE:
        raise refused("session_too_new", "this session is too new for this")
    return row


def has_password(human: Any) -> bool:
    return bool(human.password_hash) and human.password_hash != passwords.DUMMY_HASH


def reauthenticate(conn: Connection, caller: Caller, password: str) -> datetime:
    """`POST /auth/reauthenticate`: the password given again on this session."""
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    human = conn.execute(select(t.human).where(t.human.c.id == caller.principal_id)).one()
    if not has_password(human) or not passwords.verify_password(password, human.password_hash):
        raise invalid({"password": "mismatch"}, "the password is wrong")
    now = clock.now()
    conn.execute(
        update(t.human_session)
        .where(t.human_session.c.id_hash == caller.human_session)
        .values(password_at=now)
    )
    return now + FRESH


def start(conn: Connection, hub: Settings, caller: Caller, issuer: str) -> dict[str, Any]:
    """`POST /auth/second-factor/totp`: a new secret, shown this once."""
    key = _key(hub)
    _refuse_off(conn, hub)
    row = require_proof(conn, caller)
    human_id = row.human_id
    if enrolled(factor_of(conn, human_id)):
        require_step_up(conn, hub, caller)  # enrolling again (§2.8.1)
    wait = ENROLMENTS_BY_HUMAN.hit(human_id)
    if wait:
        raise rate_limited(wait)
    secret = totp.new_secret()
    values = {
        "pending_secret": secretbox.seal(key, SECRET_FIELD, secret),
        "pending_session": row.id_hash,
        "pending_expires_at": clock.now() + ENROLMENT,
    }
    _ensure_row(conn, human_id)
    conn.execute(
        update(t.second_factor).where(t.second_factor.c.human_id == human_id).values(**values)
    )
    handle = conn.execute(select(t.human.c.handle).where(t.human.c.id == human_id)).scalar_one()
    return {
        "secret": totp.base32(secret),
        "otpauth_uri": totp.uri(secret, handle, issuer),
        "expires_in": int(ENROLMENT.total_seconds()),
    }


def confirm(conn: Connection, hub: Settings, caller: Caller, code: str) -> dict[str, Any]:
    """`POST /auth/second-factor/totp/confirm`: a current code turns the started
    enrolment on; the old factor, if any, stays valid until now (§2.8.1)."""
    key = _key(hub)
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    _refuse_off(conn, hub)
    human_id = caller.principal_id
    with Attempt(WRONG_BY_HUMAN, human_id) as attempt:
        factor = factor_of(conn, human_id, lock=True)
        now = clock.now()
        if (
            factor is None
            or factor.pending_secret is None
            or factor.pending_session != caller.human_session
            or factor.pending_expires_at is None
            or factor.pending_expires_at <= now
        ):
            raise code_invalid()
        secret = _open(hub, factor.pending_secret)
        step = totp.matching_step(secret, code, now.timestamp(), None)
        if step is None:
            attempt.wrong()
            raise code_invalid()
    conn.execute(
        update(t.second_factor)
        .where(t.second_factor.c.human_id == human_id)
        .values(
            # Sealed again, not copied: a pending secret from before a rotation is under the
            # old key, and every write uses the new one (hub/context/secrets.md).
            secret=secretbox.seal(key, SECRET_FIELD, secret),
            enrolled_at=now,
            last_step=step,
            last_used_at=now,
            pending_secret=None,
            pending_session=None,
            pending_expires_at=None,
            reset_required=False,
            generation=factor.generation + 1,
        )
    )
    codes = _new_recovery_codes(conn, key, human_id)
    row = _session(conn, caller.human_session)
    completion = None
    if not row.sign_in_complete:
        # An enrolment session's sign-in completes as the verify's does (§2.8.5).
        completion = sessions.complete_sign_in(conn, row, "totp")
    else:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.id_hash == row.id_hash)
            .values(second_factor_at=now, state="full")
        )
    changed(conn, human_id, "enrolled", handles.of_human_required(conn, human_id))
    return {"recovery_codes": codes, "completion": completion}


def regenerate(conn: Connection, hub: Settings, caller: Caller) -> list[str]:
    key = _key(hub)
    _refuse_off(conn, hub)
    require_proof(conn, caller)
    require_step_up(conn, hub, caller)
    human_id = caller.principal_id
    if not enrolled(factor_of(conn, human_id, lock=True)):
        raise ApiError(409, "conflict", "no second factor is enrolled")
    codes = _new_recovery_codes(conn, key, human_id)
    _move_generation(conn, human_id)
    changed(conn, human_id, "recovery_codes", handles.of_human_required(conn, human_id))
    return codes


def disable(conn: Connection, hub: Settings, caller: Caller) -> None:
    """`DELETE /auth/second-factor`: off, and every other session ends (§2.8.1)."""
    _refuse_off(conn, hub)
    require_proof(conn, caller)
    require_step_up(conn, hub, caller)
    human_id = caller.principal_id
    if not enrolled(factor_of(conn, human_id, lock=True)):
        raise ApiError(409, "conflict", "no second factor is enrolled")
    if policy(conn, hub) == "required_admins" and (
        admin.is_instance_admin(conn, human_id) or owns_a_project(conn, human_id)
    ):
        raise refused("second_factor_required", "the instance requires your second factor")
    if _totp_is_the_only_way_in(conn, hub, human_id):
        raise refused("second_factor_required", "without a verified address it is your only one")
    remove(conn, human_id)
    sessions.end_where(
        conn,
        (t.human_session.c.human_id == human_id)
        & (t.human_session.c.id_hash != caller.human_session),
        "second_factor_disabled",
    )
    changed(conn, human_id, "disabled", handles.of_human_required(conn, human_id))


def remove(conn: Connection, human_id: str, *, reset: bool = False) -> None:
    """The factor and its recovery codes go; the generation moves."""
    conn.execute(delete(t.recovery_code).where(t.recovery_code.c.human_id == human_id))
    _ensure_row(conn, human_id)
    conn.execute(
        update(t.second_factor)
        .where(t.second_factor.c.human_id == human_id)
        .values(
            secret=None,
            enrolled_at=None,
            last_step=None,
            pending_secret=None,
            pending_session=None,
            pending_expires_at=None,
            reset_required=reset,
            generation=t.second_factor.c.generation + 1,
        )
    )


def view(conn: Connection, hub: Settings, human_id: str) -> dict[str, Any]:
    factor = factor_of(conn, human_id)
    on = enrolled(factor)
    return {
        "instance_off": policy(conn, hub) == "off",
        "enrolled": on,
        "enrolled_at": clock.rfc3339(factor.enrolled_at) if on else None,
        "recovery_codes_left": recovery_codes_left(conn, human_id) if on else 0,
        "recovery_codes_expiring": recovery_codes_expiring(conn, human_id) if on else 0,
        "last_used_at": (
            clock.rfc3339(factor.last_used_at) if on and factor.last_used_at else None
        ),
        "via": via(conn, hub, human_id) if asks(conn, hub, human_id) else None,
        "required": must_enrol(conn, hub, human_id)
        or (
            on
            and policy(conn, hub) == "required_admins"
            and (admin.is_instance_admin(conn, human_id) or owns_a_project(conn, human_id))
        )
        or (on and _totp_is_the_only_way_in(conn, hub, human_id)),
    }


def _ensure_row(conn: Connection, human_id: str) -> None:
    if factor_of(conn, human_id) is None:
        conn.execute(insert(t.second_factor).values(human_id=human_id))


def _move_generation(conn: Connection, human_id: str) -> None:
    conn.execute(
        update(t.second_factor)
        .where(t.second_factor.c.human_id == human_id)
        .values(generation=t.second_factor.c.generation + 1)
    )


# --- telling the human -------------------------------------------------------------------


def changed(conn: Connection, human_id: str, change: str, by: str, **extra: Any) -> None:
    """`second_factor_changed`, a security notification with a security mail (§2.8.1)."""
    records.write(conn, human_id, "second_factor_changed", {"change": change, "by": by, **extra})


def failed(
    conn: Connection,
    human_id: str,
    method: str,
    ip: str | None,
    browser: str | None,
    os: str | None,
    **extra: Any,
) -> None:
    records.write(
        conn,
        human_id,
        "second_factor_failed",
        {"method": method, "ip": ip, "browser": browser, "os": os, **extra},
    )


def told_instance_off(conn: Connection, by: str) -> None:
    """Every enrolled human learns the instance turned the factor off (§2.8.5)."""
    who = conn.execute(select(t.human.c.handle).where(t.human.c.id == by)).scalar() or by
    for human_id in conn.execute(
        select(t.second_factor.c.human_id).where(t.second_factor.c.secret.is_not(None))
    ).scalars():
        changed(conn, human_id, "instance_off", who)


EXPIRING = "recovery_codes_expiring"
# Serialises the reconciliations of a rotation's warnings: pods starting together and `rekey`
# (hub/context/secrets.md).
ROTATION_LOCK = "second_factor.rotation_warning"
_IN_CHUNK = 500  # humans per IN list, below every engine's bound on parameters


def _expiring_humans(conn: Connection, old_id: str) -> list[str]:
    """Enrolled humans with unused recovery codes under the old key, or from before key ids
    (the key in force then, which a rotation's start labels with the old key)."""
    code = t.recovery_code.c
    return list(
        conn.execute(
            select(code.human_id)
            .distinct()
            .join(t.second_factor, t.second_factor.c.human_id == code.human_id)
            .where(
                t.second_factor.c.secret.is_not(None),
                code.used_at.is_(None),
                or_(code.key_id.is_(None), code.key_id == old_id),
            )
            .order_by(code.human_id)
        ).scalars()
    )


def _told_about(conn: Connection, humans: list[str], old_id: str) -> set[str]:
    """Of `humans`, those already told about the rotation away from `old_id`: their warning
    record names it (`rotation`)."""
    record = t.account_record.c
    told: set[str] = set()
    for batch in slices(humans, _IN_CHUNK):
        rows = conn.execute(
            select(record.human_id, record.data).where(
                record.type == "second_factor_changed",
                record.human_id.in_(batch),
            )
        ).all()
        told |= {
            row.human_id
            for row in rows
            if isinstance(row.data, dict)
            and row.data.get("change") == EXPIRING
            and row.data.get("rotation") == old_id
        }
    return told


def untold_about_rotation(conn: Connection, old: bytes) -> int:
    """The humans `tell_rotation` would tell now; for `rekey --dry-run`, which writes nothing."""
    old_id = secretbox.key_id(old)
    humans = _expiring_humans(conn, old_id)
    return len(humans) - len(_told_about(conn, humans, old_id))


def tell_rotation(conn: Connection, new: bytes | None, old: bytes | None) -> int:
    """Once per human and rotation, keyed by the old key's id: label the recovery codes from
    before key ids were stored with the old key (the key in force when they were made), then
    tell every enrolled human with unused codes under it, not yet told about this rotation,
    that they stop working when the old key goes: `second_factor_changed`
    `recovery_codes_expiring` with `rotation` (the old key's id), a security notification with
    its mail at once (§2.8.1). Run at every start with both keys and by every real `maity-hub
    rekey`, under a lock, so pods starting together tell once, and a code a pod with the old
    key alone made after an earlier run is told at the next one. Returns the
    humans told."""
    if new is None or old is None:
        return 0
    old_id = secretbox.key_id(old)
    if old_id == secretbox.key_id(new):
        return 0  # a pair the start and `rekey` refuse (secrets.md, 9f976457)
    xact_lock(conn, ROTATION_LOCK)
    code = t.recovery_code.c
    conn.execute(update(t.recovery_code).where(code.key_id.is_(None)).values(key_id=old_id))
    humans = _expiring_humans(conn, old_id)
    told = _told_about(conn, humans, old_id)
    todo = [human_id for human_id in humans if human_id not in told]
    for human_id in todo:
        changed(conn, human_id, EXPIRING, "operator", rotation=old_id)
    return len(todo)
