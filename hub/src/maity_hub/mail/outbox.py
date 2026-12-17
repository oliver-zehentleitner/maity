"""Mail waiting to be sent, and the worker that sends it (docs/api.md §16.2, §18.5, §18.7).

A mail is written to `mail_outbox` in the transaction that decides it, so it goes out
only if that commits. The worker sends what is due with the settings in effect at that
moment and counts each outcome in `mail_delivery` by its budget kind. Security mail over
`security_max_per_hour` waits for the next hour, in order, never dropped; `enabled:
false` holds every mail. A failure of the instance's own setting (connection, TLS,
`AUTH`) is retried with backoff for up to 24 hours, whoever the mail was for. One row
never stops the outbox: a row whose message cannot be built, or whose handling fails in
any other way than the database, is `failed`, logged without its content, and the pass
goes on with the next row. A notification mail whose quoted events changed since it was built
is not sent: its items go back to the mailer, which builds a new mail (`notifications.quotes`).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, delete, func, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from maity_hub import clock, db, worker_runs, write_guard
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.mail import headers, settings, smtp
from maity_hub.mail.environment import MailEnvironment
from maity_hub.notifications import quotes, records, retention

log = logging.getLogger(__name__)

INTERVAL = 5.0  # seconds between looks at the outbox
RETRY_FOR = timedelta(hours=24)
BUDGETS = {
    "notification": "max_per_hour",
    "security": "security_max_per_hour",
    "verification": "verification_max_per_hour",
    "invitation": "invitation_max_per_hour",
    "sign_in": "sign_in_max_per_hour",
    "second_factor": "second_factor_max_per_hour",
    "password_reset": "password_reset_max_per_hour",
    "registration": "registration_max_per_hour",
}
# Answers to an anonymous request: over their budget they are dropped, never held; a late
# link is useless (§16.2).
DROPPED_OVER_BUDGET = ("sign_in", "second_factor", "password_reset", "registration")
# A failure here is the instance's setting, not the recipient's address (§18.7).
SETTING_STAGES = ("resolve", "connect", "tls", "auth", "timeout")


def enqueue(
    conn: Connection,
    *,
    kind: str,
    to: str,
    subject: str,
    body: str,
    human_id: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> int:
    """Put one mail in the outbox; `to` is a checked address (§18.4)."""
    now = clock.now()
    result = conn.execute(
        insert(t.mail_outbox).values(
            kind=kind,
            human_id=human_id,
            recipient=to,
            subject=headers.clean(subject)[:255],
            body=body,
            headers=extra_headers or {},
            created_at=now,
            not_before=now,
            attempts=0,
            status="waiting",
        )
    )
    key = result.inserted_primary_key
    assert key is not None
    return int(key[0])


def _count(conn: Connection, kind: str, outcome: str) -> None:
    conn.execute(insert(t.mail_delivery).values(kind=kind, outcome=outcome, at=clock.now()))


def send_due(
    engine: Engine,
    env: MailEnvironment,
    secret_key: bytes | None,
    stop: worker_runs.Stopping | None = None,
) -> int:
    """Send what is due now; returns how many left the hub.

    The settings in effect are read again before every delivery, so `enabled: false` and
    any other change reach the rest of a pass: a delivery under way ends, the rest stays
    in the queue (§16.2). A row is claimed and admitted in one transaction: the claim, so
    of two processes passing over the outbox only one takes it, and the admission, which
    counts it against the hour's budget of its kind under a lock on that kind's row. No
    clock and no commit of another worker decides who gets the last place."""
    if _resolved(engine, env, secret_key) is None:
        return 0
    with engine.begin() as conn:
        due = conn.execute(
            select(t.mail_outbox)
            .where(_claimable(clock.now()))
            .order_by(t.mail_outbox.c.id)
            .limit(50)
        ).all()
    sent = 0
    legacy = {"rebuilt": 0, "dropped": 0}
    for row in due:
        if stop is not None and stop.is_set():
            break
        resolved = _resolved(engine, env, secret_key)
        if resolved is None:
            break
        claimed: list[Any] = []
        try:
            sent += _deliver(engine, resolved, row, legacy, claimed)
        except SQLAlchemyError:
            raise  # the database, not this row: the pass ends and the worker tries again
        except Exception as error:  # one row never stops the outbox
            _failed(engine, row, "sent", error, claimed[0] if claimed else None)
    if legacy["rebuilt"] or legacy["dropped"]:
        # One line per pass, counts only: these rows are left once, after the upgrade.
        log.info(
            "mail: %s queued notification mails built before the upgrade were not sent: "
            "%s handed back to be built again, %s dropped with items that could not be found",
            legacy["rebuilt"] + legacy["dropped"],
            legacy["rebuilt"],
            legacy["dropped"],
        )
    return sent


def _deliver(
    engine: Engine,
    resolved: settings.Resolved,
    row: Any,
    legacy: dict[str, int] | None = None,
    claimed: list[Any] | None = None,
) -> int:
    """Claim, build, admit and send one row; 1 when it left the hub.

    The message is built before the row is admitted: a row that cannot be built is
    `failed` in the claim's own transaction and takes no place in its kind's budget, so
    it neither comes back on the next pass nor holds back the mail behind it. `legacy`
    counts the notification mails queued before the marks, which are never sent as built.
    `claimed` gets the claim's deadline, which every later write of this delivery names."""
    marks = row.headers or {}
    # Compared whenever the mark is there and not the empty string a mail quoting nothing
    # carries; a mark of another type is compared too, and counts as changed (`quotes.parse`).
    quoting = (
        row.human_id is not None and quotes.QUOTES_MARK in marks and marks[quotes.QUOTES_MARK] != ""
    )
    old = quotes.legacy(row)
    # Its records' items are looked at again below, and may go back to the mailer.
    recorded = row.human_id is not None and bool(_record_numbers(marks))
    with engine.begin() as conn:
        if quoting or old or recorded:
            # The human's account lock first, shared, before the claim: a give-back writes the
            # human's rows, and a deletion takes this lock exclusively before it empties the
            # outbox rows, so taken after the claim the two could wait for each other.
            write_guard.share(conn, row.human_id)
        claim = _claim(conn, row.id)
        if claim is None:
            return 0  # another process took it
        if _disabled_address(conn, row):
            # No further mail to it (§18.7); the subject goes too, as nothing will be sent.
            _finish(conn, row.id, "dropped", forget_subject=True)
            return 0
        if _membership_ended(conn, row):
            # It carries a project they left (§18.5); its subject may name that project's text.
            _finish(conn, row.id, "dropped", forget_subject=True)
            return 0
        if recorded and _records_ended(conn, row.human_id, marks):
            # A record it carries is gone (`retention`), or a security event of a project it
            # carries no longer reaches the human (demoted, or no longer the agent's owner,
            # §18.1), as the bell no longer lists it: the items go back to the mailer, which
            # mails the others again without it.
            _finish(conn, row.id, "dropped", forget_subject=True)
            quotes.give_back(conn, row.human_id, marks)
            return 0
        if quoting and quotes.changed(conn, marks):
            # What it quotes was redacted or rewritten since it was built: the items go back
            # to the mailer, which builds a new mail from them as they are now (§18.5). The
            # subject goes too, since it may quote what was redacted.
            _finish(conn, row.id, "dropped", forget_subject=True)
            quotes.give_back(conn, row.human_id, marks)
            return 0
        if old:
            # Queued before the marks: what it quotes cannot be compared, and it may have waited
            # any time. Its items, where its own sent marks still name them, go back to the
            # mailer, which builds the mail again with the marks; else it is dropped (§18.5).
            _finish(conn, row.id, "dropped", forget_subject=True)
            keys = quotes.legacy_items(conn, row)
            if keys:
                quotes.give_back(conn, row.human_id, {quotes.ITEMS_MARK: " ".join(keys)})
            if legacy is not None:
                legacy["rebuilt" if keys else "dropped"] += 1
            return 0
        try:
            mail = _built(resolved, row)
        except Exception as error:
            _unsendable(conn, row, "built", error)
            return 0
        # A retry was admitted when it first went out; a claim that lapsed is
        # admitted again, which errs on the side of the budget.
        attempts = conn.execute(
            select(t.mail_outbox.c.attempts).where(t.mail_outbox.c.id == row.id)
        ).scalar_one()
        if attempts == 0 and not _admit(conn, row.kind, int(resolved.value(BUDGETS[row.kind]))):
            if row.kind in DROPPED_OVER_BUDGET:
                _finish(conn, row.id, "dropped")
                _count(conn, row.kind, "dropped")
            else:
                # Over the budget: security mail waits for the next hour (§16.2).
                _release(conn, row.id, clock.now() + timedelta(minutes=5))
            return 0
    # Handed out only once the claim committed: a failure inside that transaction rolled the
    # claim back, so `_failed` gets none and marks the row failed by its id; a failure after it
    # names the claim and leaves a row another process took since as that process left it.
    if claimed is not None:
        claimed.append(claim)
    outcome = smtp.send(resolved, mail)
    with engine.begin() as conn:
        return _settle(conn, row, outcome, claim)


def _unsendable(conn: Connection, row: Any, stage: str, error: Exception) -> None:
    """The row leaves the queue as `failed`, emptied as every finished row is. The log
    names the row, its kind and the error's class, never the mail's text or headers."""
    log.error(
        "mail: outbox row %s (%s) could not be %s (%s); marked failed",
        row.id,
        row.kind,
        stage,
        type(error).__name__,
    )
    _finish(conn, row.id, "failed")
    _count(conn, row.kind, "failed")


def _failed(
    engine: Engine, row: Any, stage: str, error: Exception, claim: datetime | None = None
) -> None:
    """`_unsendable` outside the claim's transaction, and only on the row as this delivery
    left it: after the send, while it is still this delivery's claim (`claim`); with no claim
    (the claim's transaction rolled back, or never claimed), while it is still as this pass
    read it (`status`, `not_before`), which a claim by another process changes. Either way a
    row another process took since is left as that process left it."""
    with engine.begin() as conn:
        done = (
            _finish(conn, row.id, "failed", as_read=row)
            if claim is None
            else _finish(conn, row.id, "failed", claim=claim)
        )
        if done:
            _count(conn, row.kind, "failed")
            log.error(
                "mail: outbox row %s (%s) could not be %s (%s); marked failed",
                row.id,
                row.kind,
                stage,
                type(error).__name__,
            )
        else:
            log.error(
                "mail: outbox row %s (%s) could not be %s (%s); another pass has taken it "
                "since, the row left as that pass left it",
                row.id,
                row.kind,
                stage,
                type(error).__name__,
            )


def _resolved(engine: Engine, env: MailEnvironment, secret_key: bytes | None) -> Any:
    """The settings in effect now, or None while mail cannot or must not be sent."""
    with engine.begin() as conn:
        resolved = settings.resolve(conn, env, secret_key)
    return resolved if settings.ready(resolved, signing_key=False) else None


def _admit(conn: Connection, kind: str, budget: int) -> bool:
    """Count one mail of `kind` against the hour's budget, if there is room: the kind's row
    is locked (`FOR UPDATE`; on SQLite the transaction already is), the hour rolls when it
    has passed, and `admitted` grows by one only below `budget`. Counted when a mail is
    admitted, not when it is sent: one that then fails for good keeps its place, which is
    the strict side of a budget against abuse."""
    now = clock.now()
    row = db.ensure_row(
        conn, t.mail_budget, {"kind": kind}, {"window_start": now, "admitted": 0}, read_first=True
    )
    admitted = row.admitted
    window = row.window_start
    if now - window >= timedelta(hours=1):
        window, admitted = now, 0
    if admitted >= budget:
        return False
    conn.execute(
        update(t.mail_budget)
        .where(t.mail_budget.c.kind == kind)
        .values(window_start=window, admitted=admitted + 1)
    )
    return True


def _disabled_address(conn: Connection, row: Any) -> bool:
    """Whether the mail goes to a human's address that three hard failures disabled, as
    it stands now (§18.7): decided before each delivery, so what was queued earlier and
    the rest of a batch after the third failure stop too. Only the confirmation link of
    the address being set again passes (it is marked `_purpose: verify` and goes to the
    pending address): it is the way back, and nothing else follows it while the address
    stays disabled, the link used or not."""
    if row.human_id is None:
        return False
    found = conn.execute(
        select(t.notification_settings).where(t.notification_settings.c.human_id == row.human_id)
    ).first()
    return (
        found is not None
        and found.address_status == "disabled"
        and found.address == row.recipient
        and not (
            (row.headers or {}).get("_purpose") == "verify"
            and found.pending_address == row.recipient
        )
    )


# A mark (never a header, as every name with `_`): the ids of the membership rows a
# notification mail's items were read through, separated by spaces (§18.5).
MEMBERSHIPS_MARK = "_memberships"


def _membership_ended(conn: Connection, row: Any) -> bool:
    """Whether the mail carries items read through a membership that is no longer active,
    or has a `removed_at` (§18.5): a mail that waited for its budget does not take a
    project's items to someone who was removed from it, or left, in the meantime, whether
    they joined again since (a new row) or not. The rows are the row's `MEMBERSHIPS_MARK`,
    written by the notification mailer; a row that is gone counts as ended."""
    marked = str((row.headers or {}).get(MEMBERSHIPS_MARK) or "").split()
    ids = {int(i) for i in marked if i.isdigit()}
    if not ids:
        return False
    active = conn.execute(
        select(func.count())
        .select_from(t.membership)
        .where(
            t.membership.c.id.in_(ids),
            t.membership.c.active.is_(True),
            t.membership.c.removed_at.is_(None),
        )
    ).scalar_one()
    return int(active) != len(ids)


def _record_numbers(marks: dict[str, Any]) -> set[int]:
    """The account records whose items a notification mail carries (`quotes.ITEMS_MARK`)."""
    keys = str(marks.get(quotes.ITEMS_MARK) or "").split()
    return {int(k[2:]) for k in keys if k.startswith("r:") and k[2:].isdigit()}


def _records_ended(conn: Connection, human_id: str, marks: dict[str, Any]) -> bool:
    """Whether a record the mail carries is gone, or is a security event of a project whose
    human is no longer what made them its recipient (`security_events.still_for`), read as the
    bell reads it. Every record the mail names must still be the human's: one deleted since
    (`retention`, while the mail waited for its budget) is evidence missing, and fails closed
    as a quote whose rows are gone does (`quotes.changed`), whatever the other records."""
    from maity_hub.notifications import security_events

    c = t.account_record.c
    expected = _record_numbers(marks)
    rows = [
        row
        for part in chunks(sorted(expected))
        for row in conn.execute(
            select(c.n, c.type, c.data).where(c.human_id == human_id, c.n.in_(part))
        )
    ]
    if {int(row.n) for row in rows} != expected:
        return True
    found = [
        (row.type, row.data if isinstance(row.data, dict) else {})
        for row in rows
        if row.type in records.PROJECT_SECURITY
    ]
    if not found:
        return False
    recipients = security_events.Recipients(conn, human_id, found)
    return not all(recipients.still_for(kind, data) for kind, data in found)


def _release(conn: Connection, row_id: int, not_before: datetime) -> None:
    """Give a claimed row back to the queue, due again at `not_before`."""
    conn.execute(
        update(t.mail_outbox)
        .where(t.mail_outbox.c.id == row_id, t.mail_outbox.c.status == "sending")
        .values(status="waiting", not_before=not_before)
    )


# A claim holds a row while it is sent; one that outlives this (the process died
# mid-send) is taken again, so a mail is sent at least once, and by one process at a time.
CLAIM_FOR = timedelta(minutes=2)


def _claimable(now: datetime) -> Any:
    """Waiting and due, or claimed by a process that did not finish in time."""
    return t.mail_outbox.c.status.in_(("waiting", "sending")) & (t.mail_outbox.c.not_before <= now)


def _claim(conn: Connection, row_id: int) -> datetime | None:
    """Take the row with one conditional UPDATE: for the one process that did, the claim's
    deadline as the database holds it, the fence of every write after the send (`_fenced`);
    None for any other."""
    now = clock.now()
    taken = conn.execute(
        update(t.mail_outbox)
        .where(t.mail_outbox.c.id == row_id, _claimable(now))
        .values(status="sending", not_before=now + CLAIM_FOR)
    ).rowcount
    if taken != 1:
        return None
    deadline: datetime = conn.execute(
        select(t.mail_outbox.c.not_before).where(t.mail_outbox.c.id == row_id)
    ).scalar_one()
    return deadline


def _fenced(row_id: int, claim: datetime | None) -> Any:
    """The row, and with a claim only while it is still that claim: the send runs outside a
    transaction, and a claim that lapsed meanwhile may have been taken by another process,
    which dropped or sent the row; a late write of the first must change nothing then."""
    found = t.mail_outbox.c.id == row_id
    if claim is None:
        return found
    return found & (t.mail_outbox.c.status == "sending") & (t.mail_outbox.c.not_before == claim)


def _finish(
    conn: Connection,
    row_id: int,
    status: str,
    *,
    claim: datetime | None = None,
    as_read: Any = None,
    forget_subject: bool = False,
) -> bool:
    """The row leaves the queue: it keeps its recipient and subject for the week, but not
    the text or the headers, which carry the mail's links (a signed unsubscribe link is
    a header): a dump of the table holds no link of a mail that is out. `forget_subject`
    empties the subject too, for a mail dropped for what it quotes. False when the row is no
    longer `claim`'s, or with `as_read` (a row as a pass read it) no longer in its state."""
    values: dict[str, Any] = {"status": status, "body": "", "headers": {}}
    if forget_subject:
        values["subject"] = ""
    where = _fenced(row_id, claim)
    if as_read is not None:
        where = (
            where
            & (t.mail_outbox.c.status == as_read.status)
            & (t.mail_outbox.c.not_before == as_read.not_before)
        )
    done = conn.execute(update(t.mail_outbox).where(where).values(**values))
    return bool(done.rowcount == 1)


def _built(resolved: settings.Resolved, row: Any) -> Any:
    """The row's message, already turned into bytes once, so that whatever cannot be
    serialised fails here and not halfway through the conversation with the server."""
    mail = _message(resolved, row)
    mail.as_bytes()
    return mail


def _message(resolved: settings.Resolved, row: Any) -> Any:
    sender = resolved.sender
    assert sender is not None
    mail = headers.message(
        sender=sender.address,
        sender_name=sender.name,
        to=row.recipient,
        subject=row.subject,
        body=row.body,
        reply_to=resolved.value("reply_to"),
    )
    for name, value in (row.headers or {}).items():
        if not name.startswith("_"):  # a mark for the hub's own use, never a header
            mail[name] = headers.clean(str(value))
    return mail


def _settle(
    conn: Connection, row: Any, outcome: smtp.Outcome, claim: datetime | None = None
) -> int:
    # The human's account lock first, shared, before the mail's row: the third hard failure
    # writes the human's record, and a deletion of the account takes the lock exclusively
    # before anything else, so the two run one after the other (`write_guard.share`).
    if row.human_id is not None:
        write_guard.share(conn, row.human_id)
    # Every write of the row names the claim (`_fenced`): one that lapsed during the send and
    # was taken, dropped or sent by another process stays as that process left it. What the
    # server answered is still counted: the mail did or did not leave.
    if outcome.ok:
        _finish(conn, row.id, "sent", claim=claim)
        _count(conn, row.kind, "sent")
        _delivered(conn, row)
        return 1
    _count(conn, row.kind, "failed")
    permanent = outcome.smtp_code is not None and outcome.smtp_code >= 500
    if permanent and outcome.stage in ("rcpt_to", "data"):
        _finish(conn, row.id, "failed", claim=claim)
        _hard_failure(conn, row)
        return 0
    attempts = row.attempts + 1
    if clock.now() - row.created_at >= RETRY_FOR:
        _finish(conn, row.id, "dropped", claim=claim)
        return 0
    backoff = timedelta(minutes=min(60, 2**attempts))
    scheduled = conn.execute(
        update(t.mail_outbox)
        .where(_fenced(row.id, claim))
        .values(status="waiting", attempts=attempts, not_before=clock.now() + backoff)
    ).rowcount
    if scheduled != 1:
        # The claim lapsed during the send and another pass took the row: no retry is
        # scheduled, so none is announced.
        log.info(
            "mail: outbox row %s (%s) failed at stage %s; another pass has taken it since, "
            "no retry scheduled",
            row.id,
            row.kind,
            outcome.stage,
        )
    elif outcome.stage in SETTING_STAGES:
        log.warning("mail: sending failed at stage %s; retrying", outcome.stage)
    return 0


HARD_FAILURES = 3
KEPT = timedelta(days=7)  # what was sent, failed or dropped, then the row goes


def _address_row(conn: Connection, row: Any) -> Any:
    """The human's settings when the mail went to their address in use, else None: a
    verification link to a pending address counts against no address."""
    if row.human_id is None:
        return None
    found = conn.execute(
        select(t.notification_settings)
        .where(t.notification_settings.c.human_id == row.human_id)
        .with_for_update()
    ).first()
    return found if found is not None and found.address == row.recipient else None


def _delivered(conn: Connection, row: Any) -> None:
    """A delivered mail resets the address's count of hard failures (§18.7)."""
    found = _address_row(conn, row)
    if found is not None and found.hard_failures:
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == row.human_id)
            .values(hard_failures=0)
        )


def _hard_failure(conn: Connection, row: Any) -> None:
    """A permanent failure at `RCPT TO` or `DATA` counts against the address; the third
    in a row disables it and tells the human in the dashboard (§18.7)."""
    from maity_hub.notifications.address import is_verified  # it imports this module

    found = _address_row(conn, row)
    # Its address is the mail's recipient, never None: the address check adds nothing.
    if not is_verified(found):
        return
    failures = found.hard_failures + 1
    values: dict[str, Any] = {"hard_failures": failures, "updated_at": clock.now()}
    if failures >= HARD_FAILURES:
        values.update(address_status="disabled", disabled_at=clock.now())
    conn.execute(
        update(t.notification_settings)
        .where(t.notification_settings.c.human_id == row.human_id)
        .values(**values)
    )
    if failures >= HARD_FAILURES:
        records.write(conn, row.human_id, "mail_disabled", {"address": found.address})


def forget_old(conn: Connection) -> None:
    """Rows that left the queue keep their recipient and subject a week, no longer; a row
    still in the queue is not touched. Their text and headers went when they left
    (`_finish`; an account's deletion empties its rows itself)."""
    conn.execute(
        delete(t.mail_outbox).where(
            t.mail_outbox.c.status.in_(("sent", "failed", "dropped")),
            t.mail_outbox.c.created_at < clock.now() - KEPT,
        )
    )


class Worker(worker_runs.SweepWorker):
    """Sends the outbox in the background, one mail at a time, and once an hour deletes what
    the account records and the mail's bookkeeping no longer keep (`retention`)."""

    claim_name, thread_name, logger = "mail", "maity-mail", log
    failed = "mail: a pass over the outbox failed"  # one bad pass must not stop the sender
    pass_stop = True
    join_timeout = 25.0

    def __init__(
        self,
        engine: Engine,
        env: MailEnvironment,
        secret_key: bytes | None,
        interval: float = INTERVAL,
        prune_every: float = retention.EVERY,
    ) -> None:
        super().__init__(engine)
        self.env, self.secret_key, self.interval = env, secret_key, interval
        self.prune_every = prune_every
        self._prune_at = 0.0

    def _run(self) -> None:
        self._prune_at = time.monotonic() + self.prune_every
        super()._run()

    def step(self, held: worker_runs.Claim) -> None:
        send_due(self.engine, self.env, self.secret_key, held)
        with self.engine.begin() as conn:
            forget_old(conn)

    def tick(self) -> bool:
        super().tick()
        if time.monotonic() >= self._prune_at:
            self._prune_at = time.monotonic() + self.prune_every
            self._prune()
        return True

    def _prune(self) -> None:
        """One sweep of `retention`, by one pod per hour (`worker_runs`)."""
        try:
            with worker_runs.claim(
                self.engine, "mail-retention", self.prune_every, self._stop
            ) as held:
                if held is not None:
                    done = retention.prune(self.engine, held)
                    # One line per sweep, also when nothing went: the proof that it runs.
                    log.info(
                        "mail: the retention sweep deleted %s",
                        ", ".join(f"{n} {table}" for table, n in done.items()),
                    )
        except Exception:  # a failed sweep is tried again on the next hour
            log.exception("mail: the retention sweep failed")
