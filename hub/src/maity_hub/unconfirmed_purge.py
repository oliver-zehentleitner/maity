"""The end of an unconfirmed account (docs/api.md §2.11.4): at its deadline, by its own
deletion, or by a rejection before its address was confirmed. Everything it made goes, through
the foreign-key walk `row_purge` shares with the load test's purge, and its handle is freed at
once, with no alias kept; its address is not blocked.

What stands in the way (`standing`, the lead's rulings, seq 329699 and seq 329731): an open
abuse report against the account or a moderation hold blocks the purge, which the sweep
retries, so letting the deadline pass never erases a record against the account. Once nothing
is open, the purge runs; a closed report keeps pointing at the account as the record, so the
human row then stays as a tombstone, with every other row gone and the handle freed. Any other
row that is someone else's (a row that names the account and another account) refuses the
purge, which is logged and retried, as a hold is. The rows in `OWN_SETTINGS` that describe this
account or its projects go with it, whoever wrote them; one it only wrote stays, without it.

The locks: the account's lock, then every organisation and project the deletion locks
(`account_deletion.lock_first`), then the account's rows; the runners and their credentials go
through the path of `DELETE /runners/{id}` with `agents: stop` (§15.3). The address lock is
never taken here: an end takes no address, and a confirm that holds it waits for the account's
lock and then finds the account gone, or commits first and the end finds it confirmed."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, Engine, delete, exists, select, update

from maity_hub import account_deletion, clock, row_purge, runners, unconfirmed
from maity_hub import tables as t
from maity_hub.db import metadata
from maity_hub.deleted_accounts import DELETED_NAME
from maity_hub.notifications import address as settings_address
from maity_hub.ratelimit import Limiter

log = logging.getLogger(__name__)

ANCHORS = ("human", "project", "agent_profile", "membership")
WHO = "an unconfirmed account"  # how a refusal names it
# Settings that describe an account or project and name whoever wrote them: they go with the
# account only when what they describe goes with it (each table: its subject columns, and the
# column naming its writer). Each with why.
OWN_SETTINGS = {
    # The instance admin's limits (§16.5.1): a limit on this account or on one of its projects
    # is this account's, as `account_deletion` deletes it with the account, although
    # `updated_by` names the admin. A limit this account wrote on someone else stays theirs:
    # only its writer is forgotten.
    "limit_override": ((("human_id", "human"), ("project_id", "project")), "updated_by"),
}
# The records against the account, never followed by the walk: `standing` decides on them.
RECORDS = ("abuse_report", "moderation_hold")
# Tables that name an account without a foreign key (as `loadtest.BY_VALUE`).
BY_VALUE = (
    ("handle_register", "owner_id", ("human", "agent_profile")),
    ("handle_change", "subject_id", ("human", "agent_profile")),
    ("avatar_image", "owner_id", ("human", "agent_profile")),
    ("public_page", "target_id", ("human", "project", "agent_profile")),
    ("idempotency_key", "caller", ("human", "agent_profile", "credential")),
    ("request_nonce", "credential_id", ("credential",)),
)
TOMBSTONE_HANDLE = "~{id}"  # no handle has a `~` (§6.24): the tombstone frees its handle


def standing(conn: Connection, human_id: str) -> str:
    """The one decision of an end: `blocked` while an abuse report against the account is open
    or a moderation hold stands (retried later); `tombstone` when only closed reports point at
    it (they stay as the record, with the human row they name); else `purge` (everything goes).
    The lead's rulings, seq 329699 and seq 329731."""
    reports = t.abuse_report.c
    against = reports.account_id == human_id
    open_report = conn.execute(select(exists().where(against, reports.status == "open"))).scalar()
    on_hold = t.moderation_hold.c.report_id == reports.id
    held = conn.execute(select(exists().where(on_hold, against))).scalar()
    if open_report or held:
        return "blocked"
    if conn.execute(select(exists().where(against))).scalar():
        return "tombstone"
    return "purge"


def end(
    conn: Connection,
    hub: Any,
    human_id: str,
    *,
    when_due: bool = False,
    ending: str | None = None,
) -> str:
    """End the unconfirmed account in the caller's transaction, which must be an
    `events.transaction`: the runners' removal defers work to the commit. Returns `gone` (no
    longer unconfirmed: confirmed or ended meanwhile; with `when_due`, also not due: its
    deadline not passed and no deletion asked for), `blocked` (a hold or an open report),
    `refused` (a row of someone else's; logged), `tombstone` or `purge` (done). Nothing is
    written unless it returns one of the last two.

    A registration still pending for it (§16.4) ends with it, in a state no pass takes up
    again: `ending` (`rejected` from a rejection), else `deleted` once its own deletion was
    asked for, else `expired`."""
    account_deletion.lock_account(conn, human_id)
    account_deletion.lock_first(conn, human_id)
    row = unconfirmed.row_of(conn, human_id, lock=True)
    if row is None:
        return "gone"
    if when_due and row.deadline > clock.now() and row.deletion_requested_at is None:
        return "gone"
    decision = standing(conn, human_id)
    if decision == "blocked":
        return decision
    try:
        _find(conn, human_id)  # the check, before anything is written
    except row_purge.Refused as refusal:
        log.warning("the unconfirmed account %s is not deleted yet: %s", human_id, refusal)
        return "refused"
    _remove_runners(conn, hub, human_id)
    _detach_mail(conn, human_id)
    doomed = _find(conn, human_id)  # again: the runners' removal wrote rows of its own
    keep_human = decision == "tombstone"
    if keep_human:
        doomed.rows["human"] = set()
        # Every human keeps its `account_lock` row (`write_guard`): a later lock of the account
        # finds the tombstone and is refused as an ended session.
        doomed.rows["account_lock"] = set()
    _forget_counts(conn, human_id)
    for name, (_, writer) in OWN_SETTINGS.items():  # what it wrote on others stays theirs
        table = metadata.tables[name]
        conn.execute(update(table).where(table.c[writer] == human_id).values({writer: None}))
    row_purge.delete_all(conn, doomed)
    # The registration's row stays, as for every deleted pending account (§16.4), without the
    # address and the source; a rejection's reason the caller writes.
    registration = t.account_registration.c
    conn.execute(
        update(t.account_registration)
        .where(registration.human_id == human_id)
        .values(address=None, address_normalized=None, source_ip=None)
    )
    if ending is None:
        ending = "deleted" if row.deletion_requested_at is not None else "expired"
    conn.execute(  # ended: the day-30 expiry (`registration_accounts.expire`) never takes it up
        update(t.account_registration)
        .where(registration.human_id == human_id, registration.status == "pending")
        .values(status=ending, decided_at=clock.now())
    )
    if keep_human:
        _tombstone(conn, human_id)
    return decision


def _find(conn: Connection, human_id: str) -> row_purge.Doomed:
    """The account's rows: the human, its projects and agents, their memberships, and every row
    that refers to one of them, but the records against it (`RECORDS`)."""
    projects = set(
        conn.execute(select(t.project.c.id).where(t.project.c.owner_id == human_id)).scalars()
    )
    agents = set(
        conn.execute(
            select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
        ).scalars()
    )
    memberships: set[int] = set()
    # A member of its projects that is someone else's refuses: an unconfirmed account reached
    # nobody (§2.11.4). Its own membership elsewhere the walk refuses (`row_purge.only_ours`).
    for row in row_purge.select_in(conn, t.membership, t.membership.c.project_id, projects):
        other_human = row.human_id is not None and row.human_id != human_id
        other_agent = row.agent_id is not None and row.agent_id not in agents
        if other_human or other_agent:
            raise row_purge.Refused(f"project {row.project_id} has a member of someone else's")
        memberships.add(int(row.id))
    doomed = row_purge.Doomed(
        {
            "human": {(human_id,)},
            "project": {(p,) for p in projects},
            "agent_profile": {(a,) for a in agents},
            "membership": {(m,) for m in memberships},
        }
    )
    row_purge.follow(conn, doomed, ANCHORS, WHO, skip=(*RECORDS, *OWN_SETTINGS))
    for name, (subjects, _) in OWN_SETTINGS.items():  # by what they describe, not who wrote them
        table = metadata.tables[name]
        keys = doomed.rows.setdefault(name, set())
        for column, kind in subjects:
            rows = row_purge.select_in(conn, table, table.c[column], doomed.ids(kind))
            keys.update(row_purge.key_of(table, row) for row in rows)
    row_purge.by_value(conn, doomed, BY_VALUE)
    from maity_hub import handles

    handle = conn.execute(select(t.human.c.handle).where(t.human.c.id == human_id)).scalar()
    locks = row_purge.select_in(conn, t.handle_lock, t.handle_lock.c.handle, {handle})
    doomed.rows.setdefault("handle_lock", set()).update(
        row_purge.key_of(t.handle_lock, row) for row in locks if row.scope == handles.HUMANS
    )
    # And the locks of its namespace: the scope of its projects' names is the account (§6.25).
    own = row_purge.select_in(conn, t.handle_lock, t.handle_lock.c.scope, {human_id})
    doomed.rows["handle_lock"].update(row_purge.key_of(t.handle_lock, row) for row in own)
    return doomed


def account_limiters() -> tuple[Limiter, ...]:
    """The limiters whose key is a human's id (or a caller's `principal_id`, which is that id
    for a human): their counts of the account are the account's own. Every other limiter keys
    by something else (an address, a source, a membership, a credential, a session), and a
    count of its may hold the same text as some account's id without being that account's.
    `tests/test_unconfirmed_end.py` checks every limiter of the hub is sorted one way or the
    other."""
    # Here: these modules import much of the hub, this module among it.
    from maity_hub import agent_chats, avatars, contacts, contract_text, cross_chats
    from maity_hub.auth import mail_factor, password_limits, second_factor, second_factor_reset
    from maity_hub.routes import (
        agents,
        decision_model,
        device_codes,
        forge_links,
        identities,
        joins,
        mail_settings,
        me,
    )

    return (
        password_limits.LOGIN,  # an account's id, else `address:` and the address's key
        password_limits.CHANGE,
        password_limits.REAUTHENTICATE,
        password_limits.ADDRESS_CHANGE,
        second_factor.WRONG_BY_HUMAN,
        second_factor.ENROLMENTS_BY_HUMAN,
        second_factor_reset.BY_HUMAN,
        mail_factor.BY_HUMAN,
        account_deletion.PER_HUMAN,
        unconfirmed.SENDS_BY_ACCOUNT,
        settings_address.VERIFY_BY_HUMAN_HOUR,
        settings_address.VERIFY_BY_HUMAN_DAY,
        me.EXPORTS,
        identities.LINK_START_BY_HUMAN,  # §2.11.7: 5 per hour per human
        device_codes.CODES_BY_HUMAN,
        forge_links.LISTS,
        avatars.CHANGES,  # an avatar's owner: a human's id or an agent's
        contacts.ADDED,
        contract_text.BY_CALLER,
        cross_chats.OWNER_PINGS,
        agent_chats.OPENINGS,
        agents.PROFILE_DELETIONS_DAY,
        joins.OUTSIDER_JOINS_HOUR,
        joins.OUTSIDER_JOINS_DAY,
        mail_settings.test_limiter,
        decision_model.PUTS,
        decision_model.TEST_CALLS,  # a place held during the test call, by the same id
        decision_model.PATCHES,
    )


def _forget_counts(conn: Connection, human_id: str) -> None:
    """The limits' counts of the account (`rate_count`, which PostgreSQL keeps; SQLite and
    MariaDB count in the process): those of the limiters keyed by a human's id
    (`account_limiters`) under its id, and no other. The same text in another limiter's count
    is not the account's (a handle, say, may read as another account's id), and a count keyed
    by an address (`known_sources.address_key`) is the address's, which may be another
    holder's: no unconfirmed account holds a proven address. Those stay until they expire."""
    buckets = sorted({limiter.name for limiter in account_limiters()})
    count = t.rate_count.c
    conn.execute(delete(t.rate_count).where(count.bucket.in_(buckets), count.subject == human_id))


def _remove_runners(conn: Connection, hub: Any, human_id: str) -> None:
    """Its runners, as `DELETE /runners/{id}` with `agents: stop` (§15.3), as a completed
    deletion of §2.9 removes them: placements closed, the agents' and the runner's credentials
    revoked."""
    from maity_hub.routes import runners as runner_routes

    for runner in runners.lock(
        conn, t.runner.c.owner_id == human_id, t.runner.c.removed_at.is_(None)
    ):
        runner_routes.remove(
            conn, runner.id, agents="stop", instance_rule=hub.on_runner_revoke, by=human_id
        )


def _detach_mail(conn: Connection, human_id: str) -> None:
    """The account's mail rows stay for the budgets' counts, as after a deletion of §2.9: what
    waits is dropped, and each row loses its recipient, text and the account."""
    conn.execute(
        update(t.mail_outbox)
        .where(
            t.mail_outbox.c.human_id == human_id,
            t.mail_outbox.c.status.in_(("waiting", "sending")),
        )
        .values(status="dropped")
    )
    conn.execute(
        update(t.mail_outbox)
        .where(t.mail_outbox.c.human_id == human_id)
        .values(recipient="", subject="", body="", headers={}, human_id=None)
    )


def delete_own(conn: Connection, hub: Any, human_id: str) -> bool:
    """`POST /me/deletion` of an unconfirmed account (§2.11.4), after its proof and `confirm`:
    deleted at once. While a hold or an open report stands (or a row of someone else's), the
    account is locked at once instead and the sweep deletes it once nothing is open (the lead's
    ruling, seq 329731); the caller answers the same either way. False when the account is no
    longer unconfirmed (`end`'s `gone`): nothing was done, and the caller must not answer it
    deleted."""
    outcome = end(conn, hub, human_id, ending="deleted")
    if outcome == "gone":
        return False
    if outcome in ("blocked", "refused"):
        lock_now(conn, hub, human_id)
    return True


def lock_now(conn: Connection, hub: Any, human_id: str) -> None:
    """The account locked until the sweep deletes it: the deletion asked for, every session
    ended, its runners removed and its agents' credentials revoked, and the row marked deleted,
    which no sign-in passes (`sessions.create`, §2.11.3). Under the account's lock `end` took."""
    from maity_hub.auth import revocation, sessions

    now = clock.now()
    conn.execute(
        update(t.unconfirmed_account)
        .where(t.unconfirmed_account.c.human_id == human_id)
        .values(deletion_requested_at=now, updated_at=now)
    )
    sessions.end_where(conn, t.human_session.c.human_id == human_id, account_deletion.ENDED_BY)
    _remove_runners(conn, hub, human_id)
    owned = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    for credential_id in conn.execute(
        select(t.credential.c.id)
        .where(t.credential.c.agent_id.in_(owned), t.credential.c.revoked_at.is_(None))
        .order_by(t.credential.c.id)
    ).scalars():
        revocation.revoke(conn, credential_id, account_deletion.ENDED_BY, human_id)
    conn.execute(update(t.human).where(t.human.c.id == human_id).values(deleted_at=now))


REMIND_BEFORE = timedelta(hours=24)


def sweep(engine: Engine, hub: Any) -> dict[str, int]:
    """The pass of the registrations' worker (`registration_accounts.Worker`): the reminders
    24 hours before a deadline, then the end of every account past its deadline or whose own
    deletion waits, each in a transaction of its own, so one that is blocked or fails holds
    back no other. The counts by outcome."""
    from maity_hub import events
    from maity_hub.mail import address as addresses

    addresses.prepare(engine, hub.secret_key)  # the reminder's address lock
    now = clock.now()
    c = t.unconfirmed_account.c
    with engine.begin() as conn:
        reminding = list(
            conn.execute(
                select(c.human_id).where(
                    c.reminded_at.is_(None),
                    c.deletion_requested_at.is_(None),
                    c.deadline > now,
                    c.deadline <= now + REMIND_BEFORE,
                )
            ).scalars()
        )
        due = (c.deadline <= now) | c.deletion_requested_at.is_not(None)
        ending = list(conn.execute(select(c.human_id).where(due)).scalars())
    counts: dict[str, int] = {}
    for human_id in reminding:
        with engine.begin() as conn:
            if unconfirmed.remind(conn, hub, human_id):
                counts["reminded"] = counts.get("reminded", 0) + 1
    for human_id in ending:
        try:
            with events.transaction(engine) as conn:
                outcome = end(conn, hub, human_id, when_due=True)
        except Exception:  # one account's failure holds back no other; retried next pass
            log.exception("the end of the unconfirmed account %s failed", human_id)
            outcome = "failed"
        if outcome == "blocked":
            log.info("the unconfirmed account %s waits for a moderation hold", human_id)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def _tombstone(conn: Connection, human_id: str) -> None:
    """The human row a closed report keeps pointing at: no name, no password, no handle (a value
    no handle can take, so the handle is free at once), deleted."""
    conn.execute(
        update(t.human)
        .where(t.human.c.id == human_id)
        .values(
            handle=TOMBSTONE_HANDLE.format(id=human_id),
            display_name=DELETED_NAME,
            password_hash=account_deletion.NO_PASSWORD,
            public_profile=False,
            public_presence=False,
            public_bio=None,
            website=None,
            social=None,
            interface_language=None,
            deleted_at=clock.now(),
        )
    )
