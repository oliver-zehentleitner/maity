"""Unconfirmed accounts (docs/api.md §2.11.4): an account made under `open` through a sign-in
provider, whose address nobody has proved yet.

The address reserves nothing: it is kept here, as the settings row's `pending` address
(§18.4) beside it, and no lookup of a verified address sees it. Whatever makes the address
verified on another account voids it here, in that write's transaction and under its
per-address lock (`void_claimed`): the account keeps no address, its open link and code die,
and it gets the account record `address_taken`. The account itself is confirmed only from a
browser signed in to it (`confirm`), by the link or the code of its own last mail, again
under the per-address lock, and only while the address is neither blocked nor another
account's. Until then the account is held to the list of §2.11.4 (`deps`, `WAITS`).

What the account sees never tells whether its mail went out: a replaced address that is
another account's or blocked shows exactly as one that was mailed (`send_again`).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import catalog, clock
from maity_hub import tables as t
from maity_hub.auth import totp
from maity_hub.auth.permitted import API, Calls
from maity_hub.errors import ApiError, invalid, rate_limited
from maity_hub.mail import address as addresses
from maity_hub.mail import outbox
from maity_hub.notifications import address as settings_address
from maity_hub.notifications import records, tokens
from maity_hub.ratelimit import Limiter
from maity_hub.text_language import text_language

LIFETIME = timedelta(days=7)  # the deadline, after the account was made (the owner's decision)
LINK_FOR = timedelta(hours=24)  # a confirmation mail's link and code
WRONG_CODES = 5  # wrong codes that void the link and the code
# `POST /me/address-confirmation`: 3 mails a day per account. Spent alike whether a mail goes
# out or the address is another account's or blocked, so the count tells nothing.
SENDS_BY_ACCOUNT = Limiter(3, 86400, name="unconfirmed.SENDS_BY_ACCOUNT")
REASON = "address_unconfirmed"
PURPOSE = "address_confirmation"  # the token's purpose (§18.6)
CONFIRM_PAGE = "/account/confirm-address"


def refusal(what: str = "this waits until the account's address is confirmed") -> ApiError:
    """`forbidden` with `details.reason: address_unconfirmed` (§2.11.4)."""
    return ApiError(403, "forbidden", what, {"reason": REASON})


# --- what waits (§2.11.4) --------------------------------------------------------------------

# The writes an unconfirmed account, and every agent it owns, may make outside a project: its
# sessions and second factor, its address, its own deletion, its other settings, its agents and
# runners, a project of its own, and the personal requests addressed to it. Every other write
# outside a project waits, a route added later included: closed by construction. Reads wait for
# nothing; "Others do not find it" keeps the account out of what others read.
MAY = Calls(
    ("POST", "/auth/logout"),
    ("DELETE", "/auth/sessions/{public_id}"),
    ("POST", "/auth/sessions/{public_id}/confirm"),
    ("POST", "/auth/sessions/end-others"),
    ("POST", "/auth/reauthenticate"),
    ("POST", "/auth/second-factor/totp"),
    ("POST", "/auth/second-factor/totp/confirm"),
    ("POST", "/auth/second-factor/recovery-codes"),
    ("DELETE", "/auth/second-factor"),
    ("POST", "/auth/second-factor/verify"),
    ("POST", "/auth/second-factor/email"),
    ("POST", "/me/address-confirmation"),
    ("POST", "/me/address-confirmation/confirm"),
    ("POST", "/me/deletion"),
    ("DELETE", "/me/deletion"),
    # Its other settings; `PATCH /me` and the notification settings refuse inside what waits:
    # a rename, a public profile or presence, and the address (`refusal`).
    ("PATCH", "/me"),
    ("PUT", "/me/avatar"),
    ("DELETE", "/me/avatar"),
    ("POST", "/me/presence"),
    ("PATCH", "/me/notification-settings"),
    ("POST", "/me/limit"),
    ("PUT", "/me/preferences"),
    ("PATCH", "/me/preferences"),
    ("PUT", "/me/preferences/projects/{owner}/{slug}"),
    ("PATCH", "/me/briefings"),
    ("PATCH", "/me/broadcasts"),
    ("POST", "/me/notifications/read"),
    ("POST", "/me/chat-access/allow"),
    ("PATCH", "/me/chat-access/allow/{entry_id}"),
    ("DELETE", "/me/chat-access/allow/{entry_id}"),
    ("POST", "/me/chat-access/deny"),
    ("DELETE", "/me/chat-access/deny/{entry_id}"),
    # Its decision model (§11.9): removing it lets nothing more through, and a `PATCH` refuses
    # inside what waits, when it would need the step-up (`routes.decision_model`). `PUT` waits.
    ("PATCH", "/me/decision-model"),
    ("DELETE", "/me/decision-model"),
    # Its own agents, and an agent's calls about itself.
    ("POST", "/agents"),
    ("PATCH", "/agents/{agent_id}"),
    ("DELETE", "/agents/{agent_id}"),
    ("PUT", "/agents/{agent_id}/avatar"),
    ("DELETE", "/agents/{agent_id}/avatar"),
    ("PUT", "/agents/{agent_id}/soul"),
    ("POST", "/agents/{agent_id}/soul/rollback"),
    ("POST", "/me/resume"),
    ("POST", "/me/keep-the-why/ack"),
    ("PUT", "/me/soul"),
    ("POST", "/me/soul/proposals"),
    # Its runners and their pairing.
    ("POST", "/runners/enrollments"),
    ("DELETE", "/runners/enrollments/{enrollment_id}"),
    ("PATCH", "/runners/{runner_id}"),
    ("POST", "/runners/{runner_id}/updates"),
    ("POST", "/runners/{runner_id}/revoke"),
    ("DELETE", "/runners/{runner_id}"),
    # A project of its own, private (`routes.projects` keeps its page off).
    ("POST", "/projects"),
    # The personal requests addressed to it: its agents' proposals, the hub's own notices.
    ("POST", "/requests/{request_id}/answer"),
    ("POST", "/requests/{request_id}/withdraw"),
)
PROJECT = "/projects/"
# The writes that wait in a project of its own: what reaches another person (an invitation,
# a group chat and its participants, a transfer) and forge access (§11.4). Every other write
# in its own projects is open; every write in a project of anyone else waits.
PROJECT_WAITS = Calls(
    ("POST", "/projects/{owner}/{slug}/invitations"),
    ("POST", "/projects/{owner}/{slug}/transfer"),
    ("POST", "/projects/{owner}/{slug}/repository/confirm"),
    ("PUT", "/projects/{owner}/{slug}/forge/token"),
    ("DELETE", "/projects/{owner}/{slug}/forge/token"),
    ("POST", "/projects/{owner}/{slug}/forge/webhook/secret"),
    ("DELETE", "/projects/{owner}/{slug}/forge/webhook/secret"),
    ("POST", "/projects/{owner}/{slug}/tasks/import"),
    ("POST", "/projects/{owner}/{slug}/conversations"),
    ("POST", "/projects/{owner}/{slug}/conversations/{conversation_id}/participants"),
)
READS = ("GET", "HEAD", "OPTIONS")


def admits(method: str, path: str, handle: str) -> bool:
    """Whether an unconfirmed account whose handle is `handle`, or an agent it owns, may make
    the write `method` on `path` (below `/api/v1`)."""
    if path.startswith(PROJECT):
        owner = path[len(PROJECT) :].split("/", 1)[0]
        return owner == handle and not PROJECT_WAITS.admits(method, path)
    return MAY.admits(method, path)


def refuse_waiting(conn: Connection, caller: Any, method: str, path: str) -> None:
    """The gate of §2.11.4, before any route runs: a write of an unconfirmed account, or of an
    agent it owns, that is off the lists is `forbidden` `address_unconfirmed`. Whether the
    account is unconfirmed comes with the caller's own read (`auth.caller.unconfirmed_column`,
    the lead's ruling, seq 329922), so the gate costs no statement; only an unconfirmed
    account's write reads its handle, for its own project."""
    # Here: `auth.caller` is imported through the address lifecycle this module imports.
    from maity_hub.auth.caller import UNCONFIRMED

    if method in READS or not path.startswith(API + "/"):
        return
    if caller.kind == "human":
        read, human_id, read_for = caller.session_row, caller.human_id, "human_id"
    elif caller.kind == "agent":
        read, human_id, read_for = caller.credential_row, caller.owner_id, "owner_id"
    else:
        return
    # The flag holds only for the account its read was made for. A call carried by a bridge
    # (`Maity-For`, `bridges.carry`) acts as the served agent's owner but keeps the bridge's
    # credential row: that owner is read here, one statement on a carried write only.
    if read is not None and getattr(read, read_for, None) == human_id:
        unconfirmed = bool(getattr(read, UNCONFIRMED))
    else:
        unconfirmed = is_unconfirmed(conn, human_id)
    if not unconfirmed:
        return
    handle = conn.execute(select(t.human.c.handle).where(t.human.c.id == human_id)).scalar()
    if not admits(method, path[len(API) :], handle or ""):
        raise refusal()


# --- reading ---------------------------------------------------------------------------------


def row_of(conn: Connection, human_id: str | None, *, lock: bool = False) -> Any:
    """The account's row while it is unconfirmed, else None."""
    if human_id is None:
        return None
    query = select(t.unconfirmed_account).where(t.unconfirmed_account.c.human_id == human_id)
    return conn.execute(query.with_for_update() if lock else query).first()


def is_unconfirmed(conn: Connection, human_id: str | None) -> bool:
    return row_of(conn, human_id) is not None


def view(conn: Connection, human_id: str) -> dict[str, Any] | None:
    """`GET /me`'s `member.address_confirmation`: the address and the deadline while the
    account is unconfirmed, else null. After an `address_taken` the address is null and the
    deadline stays: the address is another account's now, and nothing is left to show
    (§2.11.4, as `GET /auth/session` gives no hint and §16.4's item no address then)."""
    row = row_of(conn, human_id)
    if row is None:
        return None
    return {"address": row.address, "deadline": clock.rfc3339(row.deadline)}


def session_view(conn: Connection, human_id: str) -> dict[str, Any] | None:
    """`GET /auth/session`'s `unconfirmed`: the deadline and whether an `address_taken` left
    the account without an address; null for every other account (§2.11.4)."""
    row = row_of(conn, human_id)
    if row is None:
        return None
    return {"deadline": clock.rfc3339(row.deadline), "address_taken": bool(row.address_taken)}


# --- making ----------------------------------------------------------------------------------


def make(
    conn: Connection, hub: Any, human_id: str, *, address: str, provider: str, now: Any
) -> None:
    """The new account's unconfirmed address and its deadline, in the transaction that makes
    the account (§2.11.3 `open`), and the settings row's `pending` address beside it."""
    conn.execute(
        insert(t.unconfirmed_account).values(
            human_id=human_id,
            provider=provider,
            address=address,
            address_normalized=addresses.normalized(address),
            created_at=now,
            deadline=now + LIFETIME,
            updated_at=now,
        )
    )
    _mirror(conn, human_id, address)


def _mirror(conn: Connection, human_id: str, address: str | None) -> None:
    """The settings row as §18.4 shows it: the unconfirmed address `pending`, with no nonce, so
    the verification link of §18.6 never confirms it; `none` once no address is left."""
    settings_address.row_of(conn, human_id, lock=True)  # made when missing
    conn.execute(
        update(t.notification_settings)
        .where(t.notification_settings.c.human_id == human_id)
        .values(
            address_status="pending" if address else "none",
            pending_address=address,
            pending_nonce=None,
            pending_expires_at=None,
            **settings_address.NO_PENDING_ORIGIN,
            updated_at=clock.now(),
        )
    )


# --- the mail --------------------------------------------------------------------------------


def _code_mac(key: bytes, human_id: str, nonce: str, code: str) -> str:
    message = f"address-confirmation-code:{human_id}:{nonce}:{code}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _blocked(conn: Connection, normalized: str) -> bool:
    found = conn.execute(
        select(t.registration_block.c.until).where(
            t.registration_block.c.address_normalized == normalized,
            t.registration_block.c.until > clock.now(),
        )
    ).first()
    return found is not None


def _standing(conn: Connection, normalized: str, human_id: str) -> str:
    """The check at the moment of sending (§2.11.4): `blocked` (§16.4), `taken` (another
    account's verified address, §18.4) or `ok`."""
    if _blocked(conn, normalized):
        return "blocked"
    if settings_address.holder_of(conn, normalized) not in (None, human_id):
        return "taken"
    return "ok"


def _issue(conn: Connection, hub: Any, row: Any, *, reminder: bool = False) -> None:
    """A new link and code for the account's address, the earlier ones void, and the mail with
    both, in the account's language, on the registration budget (§16.2). The `reminder` 24
    hours before the deadline says the deadline, in the account's time zone, else in UTC."""
    key = hub.mail.signing_key
    nonce = secrets.token_urlsafe(16)
    code = totp.new_six()
    now = clock.now()
    until = now + LINK_FOR
    conn.execute(
        update(t.unconfirmed_account)
        .where(t.unconfirmed_account.c.human_id == row.human_id)
        .values(
            link_nonce=nonce,
            code_hash=_code_mac(key, row.human_id, nonce, code),
            link_expires_at=until,
            wrong_codes=0,
            updated_at=now,
        )
    )
    token = tokens.make(
        key,
        {
            "p": PURPOSE,
            "h": row.human_id,
            "a": row.address_normalized,
            "n": nonce,
            "x": int(until.timestamp()),
        },
    )
    words = catalog.section("address_confirmation", text_language(conn, row.human_id))
    base = hub.public_url.rstrip("/")
    body = words["reminder" if reminder else "mail"].format(
        url=base,
        link=f"{base}{CONFIRM_PAGE}#{token}",
        code=code,
        until=clock.rfc3339(until),
        deadline=_local_deadline(conn, row),
    )
    outbox.enqueue(
        conn,
        kind="registration",
        to=row.address,
        human_id=row.human_id,
        subject=words["reminder_subject" if reminder else "subject"],
        body=body,
    )


def _local_deadline(conn: Connection, row: Any) -> str:
    """The deadline as the reminder writes it: in the account's time zone (§18.4), else UTC."""
    from maity_hub.notifications import preferences

    zone = preferences.mail_zone(preferences.preferences(conn, row.human_id)["email"])
    return f"{row.deadline.astimezone(zone):%Y-%m-%d %H:%M} ({zone.key})"


def remind(conn: Connection, hub: Any, human_id: str) -> bool:
    """The reminder 24 hours before the deadline (§2.11.4), once: a new link and code, the
    earlier ones void, outside the account's 3 a day, with the check at the moment of sending
    (a blocked address or another account's gets nothing, and no link or code is made). Skipped
    when an `address_taken` left no address. True when a mail went."""
    from maity_hub.auth.mail_factor import mail_ready

    row = row_of(conn, human_id)
    if row is None or row.reminded_at is not None or row.deletion_requested_at is not None:
        return False
    if row.address_normalized is None:
        _mark_reminded(conn, human_id)
        return False
    addresses.lock(conn, hub.secret_key, row.address_normalized)  # the address, then the row
    row = row_of(conn, human_id, lock=True)
    if row is None or row.reminded_at is not None or row.address_normalized is None:
        return False
    _mark_reminded(conn, human_id)
    if not mail_ready(conn, hub) or hub.mail.signing_key is None:
        return False
    _void_link(conn, human_id)
    if _standing(conn, row.address_normalized, human_id) != "ok":
        return False
    _issue(conn, hub, row, reminder=True)
    return True


def _mark_reminded(conn: Connection, human_id: str) -> None:
    conn.execute(
        update(t.unconfirmed_account)
        .where(t.unconfirmed_account.c.human_id == human_id)
        .values(reminded_at=clock.now())
    )


def _void_link(conn: Connection, human_id: str) -> None:
    conn.execute(
        update(t.unconfirmed_account)
        .where(t.unconfirmed_account.c.human_id == human_id)
        .values(link_nonce=None, code_hash=None, link_expires_at=None, updated_at=clock.now())
    )


def first_mail(conn: Connection, hub: Any, human_id: str) -> None:
    """The confirmation mail at the account's making (§2.11.3 `open`), with the check at the
    moment of sending: an address that is blocked or another account's gets no link and no
    code, and a sign-up sends it nothing else."""
    row = row_of(conn, human_id, lock=True)
    if row is None or row.address is None or hub.mail.signing_key is None:
        return
    if _standing(conn, row.address_normalized, human_id) == "ok":
        _issue(conn, hub, row)


def send_again(
    conn: Connection,
    hub: Any,
    human_id: str,
    address: str | None,
    *,
    factor_session: str | None = None,
) -> dict[str, Any]:
    """`POST /me/address-confirmation` (§2.11.4): a new mail, the earlier link and code void,
    with `address` first replacing the unconfirmed address. The answer is the same in every
    case: the requested address shows as the account's, whether a link went to it, the note to
    an address that has an account went instead, or nothing (a blocked address).

    From a `via: email` second-factor session (`factor_session`, its id hash) the replaced
    address gets that session's mail factor anew instead of a confirmation mail: its earlier
    link and code void, §2.8.6's limits applying, held back as every mail factor to an
    unconfirmed address is when the address is blocked or another account's."""
    from maity_hub.auth import mail_factor
    from maity_hub.auth.mail_factor import mail_ready

    row = row_of(conn, human_id)
    if row is None:
        raise ApiError(409, "conflict", "the address is confirmed", {"reason": "address_confirmed"})
    if address is None and row.address is None:
        raise invalid({"address": "required"})  # an `address_taken` left none
    if address is not None and not addresses.valid(address):
        raise invalid({"address": "invalid"})
    if not mail_ready(conn, hub):
        raise ApiError(409, "mail_not_configured", "the instance's mail settings are not complete")
    wait = SENDS_BY_ACCOUNT.hit(human_id)
    if wait:
        raise rate_limited(wait)
    wanted = address if address is not None else row.address
    normalized = addresses.normalized(wanted)
    # The address's lock first, as every claim takes it: a claim that commits before this
    # call voids nothing here, and the check below then sees its verified address. Then the
    # account's row: the global order of context/sign-in.md, 0863d7b3.
    addresses.lock(conn, hub.secret_key, normalized)
    row = row_of(conn, human_id, lock=True)
    if row is None:  # confirmed meanwhile
        raise ApiError(409, "conflict", "the address is confirmed", {"reason": "address_confirmed"})
    if address is None and row.address_normalized != normalized:
        # The address changed between the first read and the locks, and the lock held is the
        # old address's; taking the new one now would break the global order. Read again
        # under the account's lock and answer for what is there now.
        if row.address is None:  # an `address_taken` voided it meanwhile
            raise invalid({"address": "required"})
        # Another send replaced it meanwhile, with its own mail and check of the new address;
        # this call sends nothing more and answers as every send does.
        shown = view(conn, human_id)
        assert shown is not None
        return shown
    if address is not None:
        conn.execute(
            update(t.unconfirmed_account)
            .where(t.unconfirmed_account.c.human_id == human_id)
            .values(
                address=address,
                address_normalized=normalized,
                address_taken=False,
                updated_at=clock.now(),
            )
        )
        _mirror(conn, human_id, address)
        row = row_of(conn, human_id, lock=True)
    _void_link(conn, human_id)
    standing = _standing(conn, normalized, human_id)
    if standing == "taken":
        _existing_account_mail(conn, hub, human_id, row.address, normalized)
    if factor_session is not None:
        session = conn.execute(
            select(t.human_session).where(t.human_session.c.id_hash == factor_session)
        ).one()
        mail_factor.send(conn, hub, session)  # checks the address again, and holds back
    elif standing == "ok":
        _issue(conn, hub, row)
    # A blocked address gets no mail at all (§16.4).
    shown = view(conn, human_id)
    assert shown is not None
    return shown


def _existing_account_mail(
    conn: Connection, hub: Any, human_id: str, to: str, normalized: str
) -> None:
    """§2.7.1's note to an address that has an account, within §2.7.3's limits per address:
    beyond them nothing goes, silently, as for a registration."""
    from maity_hub import registration_mail
    from maity_hub.auth import known_sources
    from maity_hub.net import limit_key
    from maity_hub.routes.registration import LIMITS

    keyed = known_sources.address_key(conn, normalized)
    if not LIMITS.take_pair_and_recipient(keyed, limit_key(human_id)):
        return
    registration_mail.send(
        conn,
        kind="already_registered",
        to=to,
        language=text_language(conn, human_id),
        hub=hub,
    )


# --- the mail factor to the unconfirmed address (§2.8.8, §2.11.3) ----------------------------


def factor_target(conn: Connection, human_id: str) -> tuple[str, bool] | None:
    """Where the mail factor of an unconfirmed account goes, and whether it is held back: its
    unconfirmed address, checked at the moment of sending (blocked, or another account's
    verified address: held back, §2.11.4). None for an account that is not unconfirmed, or
    whose address an `address_taken` voided."""
    row = row_of(conn, human_id)
    if row is None or row.address is None:
        return None
    return row.address, _standing(conn, row.address_normalized, human_id) != "ok"


def lock_for_factor(conn: Connection, hub: Any, human_id: str) -> str | None:
    """Before the mail factor's verify reads the session's code: the unconfirmed address's
    lock, which the verify that confirms needs, taken first as every claim takes it (the
    global order of context/sign-in.md, 0863d7b3: the address, then the account's rows, the
    session's among them). The normalized address it locked, or None for an account that is
    not unconfirmed or has no address left."""
    row = row_of(conn, human_id)
    if row is None or row.address_normalized is None:
        return None
    addresses.lock(conn, hub.secret_key, row.address_normalized)
    return str(row.address_normalized)


def blocked_for_factor(conn: Connection, normalized: str) -> bool:
    """A blocked address is never confirmed, by a code issued before the block too (§2.11.4):
    the verify refuses it as a wrong code."""
    return _blocked(conn, normalized)


def confirm_by_factor(conn: Connection, human_id: str, normalized: str) -> str:
    """The mail factor's verify that confirms the unconfirmed address (§2.11.3), in the
    verify's transaction, under the lock `lock_for_factor` took: `confirmed`, `wrong` (the
    address changed meanwhile: the code was another address's), or `taken` (another account
    claimed it meanwhile: `409 address_taken`, the session stays a second-factor session)."""
    row = row_of(conn, human_id, lock=True)
    if row is None:
        return "confirmed"  # confirmed meanwhile, by the link: nothing left to confirm
    if row.address_normalized != normalized or clock.now() >= row.deadline:
        return "wrong"  # another address's code, or past the deadline (§2.11.4)
    if settings_address.holder_of(conn, normalized) not in (None, human_id):
        return "taken"
    if not _claim(conn, human_id, row.address, normalized, clock.now()):
        return "taken"
    conn.execute(delete(t.unconfirmed_account).where(t.unconfirmed_account.c.human_id == human_id))
    records.write(conn, human_id, "address_confirmed", {})
    void_claimed(conn, normalized, human_id)
    return "confirmed"


# --- confirming ------------------------------------------------------------------------------


def confirm(
    conn: Connection, hub: Any, human_id: str, *, token: str | None, code: str | None
) -> str:
    """`POST /me/address-confirmation/confirm` from the account's own session (§2.11.4), one
    transaction under the per-address lock. Returns what the route answers, so that a wrong
    code is counted even though the call is refused: `confirmed`, `confirmed_already`,
    `not_found` (a token that does not work, of another account included, or no address
    left), `wrong_code`, or `taken` (another account claimed the address meanwhile). A
    blocked address is refused as a token or code that does not work."""
    row = row_of(conn, human_id)
    if row is None:
        return "confirmed_already"
    if row.address_normalized is None:
        return "not_found"
    normalized = row.address_normalized
    # The address's lock, then the account's row, then the other accounts' rows in
    # `void_claimed`: the global order of context/sign-in.md, 0863d7b3.
    addresses.lock(conn, hub.secret_key, normalized)
    row = row_of(conn, human_id, lock=True)
    if row is None:
        return "confirmed_already"
    if row.address_normalized is None:
        return "not_found"  # taken by another account meanwhile: no address left
    if row.address_normalized != normalized:
        return "not_found" if token is not None else "wrong_code"
    now = clock.now()
    key = hub.mail.signing_key
    live = (
        key is not None
        and now < row.deadline  # past it the account is deleted at the next sweep (§2.11.4)
        and row.deletion_requested_at is None
        and row.link_nonce is not None
        and row.link_expires_at is not None
        and now < row.link_expires_at
    )
    if token is not None:
        payload = tokens.read(key, token) if live else None
        if (
            payload is None
            or payload.get("p") != PURPOSE
            or payload.get("h") != human_id
            or payload.get("n") != row.link_nonce
            or payload.get("a") != normalized
            or _blocked(conn, normalized)
        ):
            return "not_found"
    else:
        assert code is not None
        right = live and hmac.compare_digest(
            _code_mac(key, human_id, row.link_nonce, code), row.code_hash or ""
        )
        if not right or _blocked(conn, normalized):
            return _wrong(conn, row)
    if settings_address.holder_of(conn, normalized) not in (None, human_id):
        return "taken"
    if not _claim(conn, human_id, row.address, normalized, now):
        return "taken"
    conn.execute(delete(t.unconfirmed_account).where(t.unconfirmed_account.c.human_id == human_id))
    records.write(conn, human_id, "address_confirmed", {})
    void_claimed(conn, normalized, human_id)
    return "confirmed"


def _wrong(conn: Connection, row: Any) -> str:
    """One wrong code; the fifth voids the link and the code."""
    wrong = row.wrong_codes + 1
    values: dict[str, Any] = {"wrong_codes": wrong, "updated_at": clock.now()}
    if wrong >= WRONG_CODES:
        values.update(link_nonce=None, code_hash=None, link_expires_at=None)
    conn.execute(
        update(t.unconfirmed_account)
        .where(t.unconfirmed_account.c.human_id == row.human_id)
        .values(**values)
    )
    return "wrong_code"


def _claim(conn: Connection, human_id: str, address: str, normalized: str, now: Any) -> bool:
    """The address as the account's verified address, unique across the accounts (§18.4)."""
    settings_address.row_of(conn, human_id, lock=True)
    try:
        with conn.begin_nested():
            conn.execute(
                update(t.notification_settings)
                .where(t.notification_settings.c.human_id == human_id)
                .values(
                    address=address,
                    address_normalized=normalized,
                    address_status="verified",
                    verified_at=now,
                    address_ever_verified=True,
                    pending_address=None,
                    pending_nonce=None,
                    pending_expires_at=None,
                    hard_failures=0,
                    disabled_at=None,
                    updated_at=now,
                )
            )
    except IntegrityError:  # the unique constraint caught what the lock did not
        return False
    return True


# --- what voids it ---------------------------------------------------------------------------


def void_claimed(conn: Connection, normalized: str, claimer: str | None) -> None:
    """A write made `normalized` the verified address of `claimer` (§2.11.4, "What voids it"):
    every other unconfirmed account holding it loses it, with its open confirmation link and
    code and its open mail-factor link and code, and gets the account record `address_taken`.
    The caller holds the per-address lock and the transaction of its claim."""
    c = t.unconfirmed_account.c
    holders = conn.execute(
        select(c.human_id)
        .where(c.address_normalized == normalized, c.human_id != (claimer or ""))
        .order_by(c.human_id)  # the rows locked in one order by every writer
        .with_for_update()
    ).scalars()
    now = clock.now()
    for human_id in list(holders):
        conn.execute(
            update(t.unconfirmed_account)
            .where(c.human_id == human_id)
            .values(
                address=None,
                address_normalized=None,
                address_taken=True,
                link_nonce=None,
                code_hash=None,
                link_expires_at=None,
                updated_at=now,
            )
        )
        _mirror(conn, human_id, None)
        conn.execute(  # a second-factor session waiting stays; its verify can no longer succeed
            update(t.human_session)
            .where(t.human_session.c.human_id == human_id)
            .values(mail_token_mac=None, mail_code_mac=None)
        )
        records.write(conn, human_id, "address_taken", {})
