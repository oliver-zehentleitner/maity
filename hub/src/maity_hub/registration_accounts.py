"""Registration, part 2 (docs/api.md §2.7.1 step 6, §2.7.4, §2.7.5, §16.4): completing a
pending registration into an account, and the accounts that wait for approval.

Completion runs as one transaction under the address's lock, the lock registration and
the address verification of §18.4 share. The admission is checked again there: the mode,
the lists, a block and an admitting invitation are read as they are at that moment, not
as they were when the mail went out. Whatever refuses after the password was checked
leaves nothing behind but the voided pending registration, or the pending registration
as it was where the contract keeps it (a wrong password, a taken handle, changed terms,
the hourly cap).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, Engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import (
    campaigns,
    catalog,
    clock,
    handle_register,
    handles,
    invitations,
    paths,
    public_pages,
    registration,
    worker_runs,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.admin import instance_admin_id
from maity_hub.auth import passwords, sessions
from maity_hub.ids import new_id
from maity_hub.mail.text import quoted
from maity_hub.notifications import records
from maity_hub.plain_text import display_name_ok
from maity_hub.text_language import text_language

WRONG_PASSWORDS_BEFORE_VOID = 5  # §2.7.3
PENDING_ACCOUNT_FOR = timedelta(days=30)  # undecided, then deleted (§2.7.5)
BLOCK_FOR = timedelta(days=30)  # after a rejection or an expiry (§16.4)
REASON_MAX = 1024
PENDING_PAGE = "/account/pending"
# A `registration_lock` key no address can be (it has no `@`): the instance-wide budget.
BUDGET_LOCK = "*new-accounts-per-hour*"
# The tables with a `human_id` that a removed pending account leaves alone: its decision
# stays with the registration, and a pending account holds no membership.
KEPT_FOR_THE_RECORD = ("account_registration", "membership")
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Completion:
    """What a completion came to; the link page turns it into its answer.

    `kind` is `created`, `closed` (no longer admitted: the page says registration is
    closed), `gone` (the link no longer works, never why), `wrong_password`, `invalid`
    (`fields` names them), `terms_changed` (show the current terms again) or `later`
    (the hourly cap: try again later, the pending registration kept)."""

    kind: str
    fields: dict[str, str] = field(default_factory=dict)
    human_id: str | None = None
    account_status: str | None = None
    next: str | None = None
    session_id: str | None = None
    csrf: str | None = None


def claim_address(
    conn: Connection, normalized: str, human_id: str, *, secret_key: bytes | None
) -> bool:
    """Write the address as the account's verified address (§18.4), unique across the
    accounts; False when another account holds it."""
    from maity_hub.notifications import address

    return address.claim_verified(conn, normalized, human_id, secret_key=secret_key)


def admitted(
    conn: Connection, resolved: registration.Resolved, given: str, *, lock: bool = False
) -> bool:
    """§2.7.1: the mode and the lists, or an open address-bound invitation that admits;
    with `lock` (completion) the invitations stay as read until the account exists."""
    if resolved.allows(given):
        return True
    return resolved.mail_ready and invitations.admits_address(
        conn, registration.normalized(given), lock=lock
    )


def _blocked(conn: Connection, normalized: str, now: Any) -> bool:
    return (
        conn.execute(
            select(t.registration_block.c.until).where(
                t.registration_block.c.address_normalized == normalized,
                t.registration_block.c.until > now,
            )
        ).first()
        is not None
    )


def held_back(conn: Connection, normalized: str, now: Any) -> bool:
    """What makes no account of an address in any mode (§2.11.3, §2.7): the instance's operator
    has no account yet (the first account would be the instance admin, §16), or the address
    is blocked (§16.4). The provider sign-up's `open` path asks it in the transaction that
    would make the account, under the address's lock."""
    return instance_admin_id(conn) is None or _blocked(conn, normalized, now)


def check_names(conn: Connection, handle: str, display_name: str) -> dict[str, str]:
    """§2.7.4: the handle's syntax and uniqueness among humans, the display name."""
    errors: dict[str, str] = {}
    if not handles.FORMAT.fullmatch(handle):
        errors["handle"] = "invalid"
    # `reserved`: a first segment of the hub or the dashboard (§16.11), or held for the
    # operator's token (§11.4); `taken`: a human's or an organisation's handle, or a human's
    # alias (§6.24, §6.26).
    elif refused := handles.refusal(conn, None, handle):
        errors["handle"] = refused
    if not display_name_ok(display_name):
        errors["display_name"] = "invalid"
    return errors


def _void(conn: Connection, pending_id: str, now: Any) -> None:
    conn.execute(
        update(t.pending_registration)
        .where(t.pending_registration.c.id == pending_id)
        .values(voided_at=now)
    )


def complete(
    conn: Connection,
    resolve: Callable[[Connection], registration.Resolved],
    pending_id: str,
    *,
    password: str,
    handle: str,
    display_name: str,
    terms_seen: str | None,
    terms_accepted: bool,
    source: str,
    secret_key: bytes | None,
    user_agent: str | None = None,
) -> Completion:
    """§2.7.1 step 6, in its order. The caller has checked the link's signature and
    nonce (§18.6) and holds the transaction; this commits nothing itself. `resolve`
    reads the registration settings, called under the address's lock, so the admission
    decided on is the one in force when the account is made.

    A registration made through a sign-in provider (§2.11.3) links its identity in the
    transaction that claims the address, if it still carries one: turning the provider off
    strips it (`oauth_signups.void_open`), and that completion makes the account without the
    link (§2.11.1). An identity linked to another account meanwhile makes the completion the
    claim's loser (`gone`)."""
    now = clock.now()
    found = conn.execute(
        select(t.pending_registration.c.address_normalized).where(
            t.pending_registration.c.id == pending_id
        )
    ).first()
    if found is None:
        return Completion("gone")
    from maity_hub.routes.registration import lock_address

    lock_address(conn, secret_key, found.address_normalized)  # first: the claim's lock (§2.7.1)
    pending = conn.execute(
        select(t.pending_registration).where(t.pending_registration.c.id == pending_id)
    ).first()
    if pending is None or pending.voided_at is not None or pending.expires_at <= now:
        return Completion("gone")
    normalized = pending.address_normalized
    resolved = resolve(conn)
    # Before the operator's account exists, a registered account would be the earliest
    # human and so the instance admin (§16): until then the instance registers nobody.
    if (
        instance_admin_id(conn) is None
        or not admitted(conn, resolved, pending.address, lock=True)
        or _blocked(conn, normalized, now)
    ):
        _void(conn, pending.id, now)
        return Completion("closed")
    if not passwords.verify_password(password, pending.password_hash):
        wrong = pending.wrong_passwords + 1
        values: dict[str, Any] = {"wrong_passwords": wrong}
        if wrong >= WRONG_PASSWORDS_BEFORE_VOID:
            values["voided_at"] = now
        conn.execute(
            update(t.pending_registration)
            .where(t.pending_registration.c.id == pending.id)
            .values(**values)
        )
        return Completion("wrong_password")
    terms = resolved.value("terms")
    if terms is not None and terms_seen != terms["version"]:
        return Completion("terms_changed")  # nothing created, no acceptance (§2.7.2)
    if handles.FORMAT.fullmatch(handle):
        handles.lock(conn, handles.HUMANS, handle)  # a rename to it waits for this account (§6.24)
    errors = check_names(conn, handle, display_name)
    if terms is not None and not terms_accepted:
        errors["terms"] = "required"
    if errors:
        return Completion("invalid", fields=errors)
    # The instance's hourly budget: one lock every completion takes, after its address's
    # and held until the account exists, so two addresses never both take the last place.
    if over_budget(conn, secret_key, resolved.value("max_new_accounts_per_hour"), now):
        return Completion("later")
    human_id = new_id("human")
    status = "pending" if resolved.value("approval") == "operator" else "active"
    made = conn.begin_nested()  # the account and its address claim, or neither
    try:
        conn.execute(
            insert(t.human).values(
                id=human_id,
                handle=handle,
                display_name=display_name,
                password_hash=pending.password_hash,
                created_at=now,
                last_login_at=now,
                last_seen_at=now,
                account_status=status,
                registered_at=now,
                interface_language=pending.interface_language,
                terms_version=terms["version"] if terms is not None else None,
                terms_accepted_at=now if terms is not None else None,
            )
        )
    except IntegrityError:  # the handle taken meanwhile, after the check above
        made.rollback()
        return Completion("invalid", fields={"handle": "taken"})
    write_guard.make_row(conn, human_id)
    if not handle_register.claim(conn, handle, handle_register.HUMAN, human_id):
        made.rollback()  # an organisation took it meanwhile
        return Completion("invalid", fields={"handle": "taken"})
    if not claim_address(conn, normalized, human_id, secret_key=secret_key):
        made.rollback()
        _void(conn, pending.id, now)  # a loser: as an expired link, never why (§2.7.1)
        return Completion("gone")
    if not _link(conn, pending, human_id, now):
        made.rollback()
        _void(conn, pending.id, now)  # the identity is another account's: the claim's loser
        return Completion("gone")
    made.commit()
    count_made(conn, now)  # counted for the hourly budget (§16.4)
    if pending.chosen_language is not None:
        from maity_hub.notifications import preferences

        preferences.set_language(conn, human_id, pending.chosen_language)
    campaigns.registered(conn, human_id, pending.origin)  # §16.7.2: counted, kept 30 days
    if status == "pending":
        wait_for_approval(
            conn, human_id, handle, pending.address, normalized, pending.source_ip, now
        )
    conn.execute(  # this one used, every other of the address unusable (§2.7.1)
        update(t.pending_registration)
        .where(
            t.pending_registration.c.address_normalized == normalized,
            t.pending_registration.c.voided_at.is_(None),
        )
        .values(voided_at=now)
    )
    session_id, csrf = start_session(conn, human_id, source, user_agent)
    return Completion(
        "created",
        human_id=human_id,
        account_status=status,
        next=PENDING_PAGE if status == "pending" else paths.safe_next(pending.next),
        session_id=session_id,
        csrf=csrf,
    )


def wait_for_approval(
    conn: Connection,
    human_id: str,
    handle: str,
    address: str,
    normalized: str,
    source_ip: str | None,
    now: Any,
) -> None:
    """The new account waits for the instance admin (§2.7.5, §16.4): its registration row and
    the admin's `inbox` item, open until the registration is decided (§18.1); never mailed."""
    conn.execute(
        insert(t.account_registration).values(
            human_id=human_id,
            address=address,
            address_normalized=normalized,
            source_ip=(source_ip or "")[:64] or None,
            created_at=now,
            expires_at=now + PENDING_ACCOUNT_FOR,
            status="pending",
        )
    )
    admin = instance_admin_id(conn)
    if admin is not None:
        records.write(conn, admin, "registration_pending", {"human": human_id, "handle": handle})


def _link(conn: Connection, pending: Any, human_id: str, now: Any) -> bool:
    """Link the identity the pending registration still carries to the new account
    (§2.11.3); False when it is linked to another account already. Nothing to link (a
    registration of §2.7.1, or one whose provider was turned off, which stripped it) is True:
    the account is made without the link (§2.11.1). The unique constraint on the provider's user
    id is the guard, as the address's is for the claim."""
    if pending.provider is None or pending.provider_user_id is None:
        return True
    linking = conn.begin_nested()
    try:
        conn.execute(
            insert(t.sign_in_identity).values(
                id=new_id("sign_in_identity"),
                human_id=human_id,
                provider=pending.provider,
                provider_user_id=pending.provider_user_id,
                login=pending.provider_login or "",
                linked_at=now,
            )
        )
    except IntegrityError:
        linking.rollback()
        return False
    linking.commit()
    return True


def _registered_last_hour(conn: Connection, now: Any) -> int:
    """The accounts registration made in the hour, whatever became of them since: a deletion
    (an expiry, its own deletion, a rejection) gives no place back (§2.11.3, §16.4)."""
    return int(
        conn.execute(
            select(func.count())
            .select_from(t.account_made)
            .where(t.account_made.c.made_at > now - timedelta(hours=1))
        ).scalar_one()
    )


def over_budget(conn: Connection, secret_key: bytes | None, limit: int, now: Any) -> bool:
    """Take the instance's hourly budget lock, after the address's and held until the account
    exists, so two registrations never both take the last place; True when the hour's places
    are taken (`max_new_accounts_per_hour`, §16.4)."""
    from maity_hub.routes.registration import lock_address

    lock_address(conn, secret_key, BUDGET_LOCK)
    return _registered_last_hour(conn, now) >= limit


def count_made(conn: Connection, now: Any) -> None:
    """Count one account made, in the transaction that makes it."""
    conn.execute(insert(t.account_made).values(made_at=now))


def forget_made(conn: Connection) -> None:
    """The counted accounts older than two hours: the budget reads one hour back."""
    conn.execute(
        delete(t.account_made).where(t.account_made.c.made_at <= clock.now() - timedelta(hours=2))
    )


def start_session(
    conn: Connection, human_id: str, source: str, user_agent: str | None = None
) -> tuple[str, str]:
    """A fresh dashboard session (§2.1), `method: "register"` in the session list
    (§2.6.5): the session id and its CSRF token. It is a sign-in like any other, with its
    account record and the password given at the completion; the link page sets the
    cookies. The account is new, so it has no second factor to ask for."""
    session_id, csrf, _ = sessions.create(
        conn, human_id, method="register", address=source, user_agent=user_agent
    )
    return session_id, csrf


# --- the accounts that wait (§16.4) -----------------------------------------------------


def item(conn: Connection, row: Any) -> dict[str, Any]:
    """A pending account as the instance admin decides on it."""
    return items(conn, [row])[0]


def items(conn: Connection, rows: Sequence[Any]) -> list[dict[str, Any]]:
    """`item` for several rows, the people read in one query: the list costs the same for
    any number of rows."""
    wanted = {row.human_id for row in rows}
    people = (
        {h.id: h for h in conn.execute(select(t.human).where(t.human.c.id.in_(wanted)))}
        if wanted
        else {}
    )
    c = t.unconfirmed_account.c
    query = select(c.human_id).where(c.human_id.in_(wanted))
    waiting = {row.human_id for row in conn.execute(query)} if wanted else set()
    confirmed = {row.human_id: row.human_id not in waiting for row in rows}
    return [_item(row, people.get(row.human_id), confirmed=confirmed[row.human_id]) for row in rows]


def _item(row: Any, human: Any, *, confirmed: bool) -> dict[str, Any]:
    return {
        # False while the account is unconfirmed (§2.11.4): approval waits for it.
        "address_confirmed": confirmed,
        "id": row.human_id,
        "handle": human.handle if human is not None else None,
        "display_name": human.display_name if human is not None else None,
        "address": row.address,
        "created_at": clock.rfc3339(row.created_at),
        "expires_at": clock.rfc3339(row.expires_at),
        "source_ip": row.source_ip,
        "terms": (
            {
                "version": human.terms_version,
                "accepted_at": clock.rfc3339(human.terms_accepted_at),
            }
            if human is not None and human.terms_version is not None
            else None
        ),
    }


def locked(conn: Connection, human_id: str) -> Any:
    """The row, taken for this transaction: two admins deciding at once go in turn."""
    return conn.execute(
        select(t.account_registration)
        .where(t.account_registration.c.human_id == human_id)
        .with_for_update()
    ).first()


def approve(conn: Connection, row: Any, by: str, hub: Any) -> None:
    now = clock.now()
    conn.execute(
        update(t.human).where(t.human.c.id == row.human_id).values(account_status="active")
    )
    public_pages.touch(conn, "person", row.human_id, removal=False)
    conn.execute(
        update(t.account_registration)
        .where(t.account_registration.c.human_id == row.human_id)
        .values(status="active", decided_at=now, decided_by=by)
    )
    # The admin's `registration_pending` item reads as closed from this decision; nothing to
    # write for it. The person learns of it by mail and at the next sign-in (§2.7.5): the
    # account record is no notification (§18.1).
    records.write(conn, row.human_id, "registration_approved", {"human": row.human_id, "by": by})
    if row.address:
        words = catalog.section("registration_mail", text_language(conn, row.human_id))
        _mail(
            conn,
            hub,
            row.address,
            row.human_id,
            words["approved_subject"],
            words["approved"].format(url=hub.public_url, login=f"{hub.public_url}/login"),
        )


def remove(
    conn: Connection,
    row: Any,
    status: str,
    by: str | None,
    reason: str | None,
    hub: Any,
) -> None:
    """Delete the pending account with its sessions and block its address for 30 days:
    a rejection (`by`, `reason`) or an expiry (§2.7.5). The row keeps the decision and
    the reason, no longer the address or where the request came from."""
    now = clock.now()
    # The language of the mail below (§6.2), read while the account and its settings exist.
    language = text_language(conn, row.human_id)
    # What the account itself has made, whatever the table: its sessions, records, devices,
    # its settings row (which holds the address's claim), the mail waiting for it and the
    # state of the notification mail. A pending account holds no project or membership.
    for table in t.human.metadata.tables.values():  # unsorted: no order among them
        if table.name not in KEPT_FOR_THE_RECORD and "human_id" in table.c:
            conn.execute(delete(table).where(table.c.human_id == row.human_id))
    conn.execute(delete(t.human).where(t.human.c.id == row.human_id))
    block(conn, row.address_normalized, now + BLOCK_FOR)
    conn.execute(
        update(t.account_registration)
        .where(t.account_registration.c.human_id == row.human_id)
        .values(
            status=status,
            decided_at=now,
            decided_by=by,
            reason=reason,
            address=None,
            address_normalized=None,
            source_ip=None,
        )
    )
    if row.address:  # the address was read before the row forgot it
        _mail(conn, hub, row.address, None, *_ending(status, reason, hub.public_url, language))


def _ending(status: str, reason: str | None, public_url: str, language: str) -> tuple[str, str]:
    """Subject and body of the mail that tells the person their pending account is gone
    (§2.7.5), in `language`: the operator's `reason` on a rejection, as plain text (§18.5);
    "was not approved in time" on an expiry. Neither says more about the instance than its
    address."""
    words = catalog.section("registration_mail", language)
    if status == "rejected":
        # The operator's words, defanged: the hub's own address is the only link (§18.5).
        # Each a whole text of the catalog, with the reason and without: none is built from pieces.
        body = (
            words["rejected"].format(url=public_url, reason=quoted(reason))
            if reason
            else words["rejected_no_reason"].format(url=public_url)
        )
        return words["rejected_subject"], body
    return words["expired_subject"], words["expired"].format(url=public_url)


def _mail(
    conn: Connection, hub: Any, to: str, human_id: str | None, subject: str, body: str
) -> None:
    """A security mail of registration (§2.7.5, §16.2), in the caller's transaction: it goes
    out only if the decision commits. Security mail is never dropped over its budget; it
    waits for the next hour. Without mail (not complete or not enabled) nothing is queued:
    a mail held until mail is switched on could arrive weeks after the decision."""
    from maity_hub.mail import outbox

    if not registration.mail_ready(conn, hub):
        return
    outbox.enqueue(conn, kind="security", to=to, human_id=human_id, subject=subject, body=body)


def block(conn: Connection, normalized: str, until: Any) -> None:
    """Block an address from registering until `until`, extending an earlier block."""
    found = conn.execute(
        select(t.registration_block.c.until)
        .where(t.registration_block.c.address_normalized == normalized)
        .with_for_update()
    ).first()
    if found is None:
        conn.execute(
            insert(t.registration_block).values(
                address_normalized=normalized, until=until, created_at=clock.now()
            )
        )
    elif found.until < until:
        conn.execute(
            update(t.registration_block)
            .where(t.registration_block.c.address_normalized == normalized)
            .values(until=until)
        )


def forget_expired_blocks(conn: Connection) -> int:
    """Delete every block whose `until` has passed, with its address: every read of a block
    asks for `until > now`, so an expired row only keeps an address (§16.4)."""
    return conn.execute(
        delete(t.registration_block).where(t.registration_block.c.until <= clock.now())
    ).rowcount


def expire(conn: Connection, hub: Any) -> int:
    """Delete every pending account nobody decided on within 30 days (§2.7.5). An unconfirmed
    account's is not this pass's: its address was never proved, so no block and no mail, and a
    moderation hold keeps it; `unconfirmed_purge.sweep`, run after this in the same step, ends it
    and its registration (§2.11.4)."""
    now = clock.now()
    unproved = select(t.unconfirmed_account.c.human_id)
    due = conn.execute(
        select(t.account_registration.c.human_id).where(
            t.account_registration.c.status == "pending",
            t.account_registration.c.expires_at <= now,
            t.account_registration.c.human_id.not_in(unproved),
        )
    ).scalars()
    count = 0
    for human_id in list(due):
        row = locked(conn, human_id)
        # No account becomes unconfirmed: the filter above stands without a second read.
        if row is not None and row.status == "pending" and row.expires_at <= now:
            remove(conn, row, "expired", None, None, hub)
            count += 1
    return count


INTERVAL = 3600.0  # seconds between expiry sweeps


class Worker(worker_runs.SweepWorker):
    """Runs `expire` in the background: an undecided account goes after 30 days whether
    or not an instance admin looks (§2.7.5). The same pass deletes the blocks that have run
    out (`forget_expired_blocks`, §16.4), and reminds and ends the unconfirmed accounts
    (`unconfirmed_purge.sweep`, §2.11.4)."""

    claim_name, thread_name, logger = "registrations", "maity-registrations", log
    failed = "the registration expiry sweep failed"
    skip_in_window = True

    def __init__(self, engine: Engine, hub: Any, interval: float | None = None) -> None:
        super().__init__(engine)
        self.hub = hub
        self.interval = INTERVAL if interval is None else interval

    def step(self, held: worker_runs.Claim) -> None:
        with self.engine.begin() as conn:
            expire(conn, self.hub)
            forget_expired_blocks(conn)
            forget_made(conn)
            campaigns.purge(conn)  # the origins after 30 days, the sums after 400
        # Unconfirmed accounts (§2.11.4): the reminder a day before the deadline, and the end
        # at it; each account in a transaction of its own. Until the end runs, a confirm past
        # the deadline is refused (`unconfirmed.confirm`).
        from maity_hub import unconfirmed_purge

        unconfirmed_purge.sweep(self.engine, self.hub)
