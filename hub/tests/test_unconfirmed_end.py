"""docs/api.md §2.11.4: the end of an unconfirmed account. The reminder a day before the
deadline; the deletion at the deadline, by its own deletion and by a rejection, each freeing the
handle at once and leaving nothing of the account; what blocks it (an open report or a
moderation hold, the lead's rulings, seq 329699 and seq 329731); the tombstone a closed report
keeps; the approval that waits for a confirmed address.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, String, insert, select, update

from maity_hub import (
    account_deletion,
    clock,
    events,
    registration_accounts,
    shared_counts,
    unconfirmed,
    unconfirmed_purge,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import known_sources, password_limits, password_resets, passwords
from maity_hub.db import metadata
from maity_hub.errors import ApiError
from maity_hub.ids import new_id
from maity_hub.mail import address as addresses
from maity_hub.routes import password_reset
from tests import factory, flow, stored_keys
from tests.conftest import ClientFactory
from tests.test_oauth_sign_in import GitHub
from tests.test_oauth_signup import github as github  # noqa: F401  (the fake GitHub)
from tests.test_oauth_signup import hub, outbox
from tests.test_oauth_signup import maintainer as maintainer  # noqa: F401
from tests.test_registration import PASSWORD
from tests.test_registration import _fresh as _limits  # noqa: F401  (autouse: fresh limiters)
from tests.test_unconfirmed import ADDRESS, CONFIRM, account, code_and_token, mailed, signed_up
from tests.test_unconfirmed_factor import signed_up as signed_up_by_mail

SETTINGS = hub("open")
# What stays of an ended account: the registration's row (without address and source) and the
# mail rows, which lose the account and their text and stay for the budgets' counts.
KEPT = {"account_registration"}


def traces(engine: Engine, *values: str) -> set[str]:
    """The tables that still hold one of `values` in a text column."""
    found: set[str] = set()
    with engine.begin() as conn:
        for table in metadata.tables.values():
            for column in table.columns:
                if not isinstance(column.type, String):
                    continue
                if conn.execute(select(column).where(column.in_(values)).limit(1)).first():
                    found.add(table.name)
    return found


def full(make_client: ClientFactory, migrated: Engine, github: GitHub) -> flow.Human:
    """An unconfirmed account that made a project with an agent in it."""
    ada = signed_up(make_client, github)
    flow.project(ada, "mine")
    flow.agent(make_client, ada, "adalove/mine")
    return ada


def past_deadline(engine: Engine, human_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.unconfirmed_account)
            .where(t.unconfirmed_account.c.human_id == human_id)
            .values(deadline=clock.now() - timedelta(minutes=1))
        )


def sweep(engine: Engine) -> dict[str, int]:
    return unconfirmed_purge.sweep(engine, SETTINGS)


def report(engine: Engine, human_id: str, by: str, status: str = "open") -> str:
    report_id = new_id("abuse_report")
    with engine.begin() as conn:
        conn.execute(
            insert(t.abuse_report).values(
                id=report_id,
                reporter=by,
                account_id=human_id,
                target_type="profile",
                target_id=human_id,
                reason="spam",
                status=status,
                created_at=clock.now(),
            )
        )
    return report_id


REAUTHENTICATE = password_limits.REAUTHENTICATE.name  # keyed by a human's id
RESET_HOUR = password_resets.RequestLimits().recipient_hour.name  # keyed by an address


def write_count(engine: Engine, bucket: str, subject: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(t.rate_count).values(
                bucket=bucket, subject=subject, window_start=clock.now(), count=1
            )
        )


def counted(engine: Engine, human_id: str) -> tuple[tuple[str, str], ...]:
    """Counts of the account by its id, and two that are not its own: another account's by its
    id, and the address's (by its `known_sources.address_key`), as PostgreSQL keeps them
    (`shared_counts`; SQLite counts in the process, so the test writes them). The address's
    count may be another holder's: the end leaves it. Returns the two that stay."""
    with engine.begin() as conn:
        by_address = known_sources.address_key(conn, addresses.normalized(ADDRESS))
    write_count(engine, REAUTHENTICATE, human_id)
    write_count(engine, unconfirmed.SENDS_BY_ACCOUNT.name, human_id)
    write_count(engine, REAUTHENTICATE, "hum-someoneelse")
    write_count(engine, RESET_HOUR, by_address)
    return (REAUTHENTICATE, "hum-someoneelse"), (RESET_HOUR, by_address)


def counts_left(engine: Engine) -> set[tuple[str, str]]:
    with engine.begin() as conn:
        rows = conn.execute(select(t.rate_count.c.bucket, t.rate_count.c.subject)).all()
    return {(row.bucket, row.subject) for row in rows}


def own_counts_gone(engine: Engine, human_id: str, kept: tuple[tuple[str, str], ...]) -> None:
    """None of the account's counts is left, the real ones on PostgreSQL included; the address's
    (a peppered digest, never the address: `traces` of the address finds nothing in it) and
    someone else's stay."""
    left = counts_left(engine)
    assert not {row for row in left if row[1] == human_id}, left
    assert set(kept) <= left, left


RateRow = tuple[str, str, Any, int]


def as_postgres_keeps(engine: Engine) -> None:
    """The counts the limiters hold, as `rate_count` rows the way PostgreSQL keeps them
    (`shared_counts`): under the limiter's bucket and the very key it was taken with, an id, a
    source, an address's key or the pair of address key and source (`single_use.recipient_over`).
    SQLite counts in the process, so here they are written from the limiters' own keys; on
    PostgreSQL they are there already. A row the test wrote itself stays as it is."""
    if shared_counts.active():
        return
    from tests.conftest import process_limiters

    with engine.begin() as conn:
        present = {
            (row.bucket, row.subject)
            for row in conn.execute(select(t.rate_count.c.bucket, t.rate_count.c.subject))
        }
        held: dict[tuple[str, str], int] = {}
        for limiter in process_limiters():
            if limiter.local:
                continue
            for key, hits in list(limiter._hits.items()):
                if hits and (limiter.name, key) not in present:
                    held[(limiter.name, key)] = len(hits)
        for (bucket, subject), count in held.items():
            conn.execute(
                insert(t.rate_count).values(
                    bucket=bucket, subject=subject, window_start=clock.now(), count=count
                )
            )


def rate_rows(engine: Engine) -> set[RateRow]:
    c = t.rate_count.c
    with engine.begin() as conn:
        rows = conn.execute(select(c.bucket, c.subject, c.window_start, c.count)).all()
    return {(str(bucket), str(subject), start, int(n)) for bucket, subject, start, n in rows}


def own_rows(rows: set[RateRow], human_id: str) -> set[RateRow]:
    """The rows of the account: its id, in a limiter keyed by an id."""
    buckets = {limiter.name for limiter in unconfirmed_purge.account_limiters()}
    return {row for row in rows if row[0] in buckets and row[1] == human_id}


def handle_free(engine: Engine, handle: str) -> bool:
    with engine.begin() as conn:
        taken = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).first()
        registered = conn.execute(
            select(t.handle_register).where(t.handle_register.c.handle == handle)
        ).first()
    return taken is None and registered is None


# --- the deadline ------------------------------------------------------------------------------


def test_the_deadline_ends_the_account_and_frees_the_handle(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Past the deadline the sweep deletes everything the account made, its projects, agents,
    identity link and sessions, and an admin's limit on it; the handle is free at once and the
    address is not blocked. Guard: `OWN_SETTINGS` (without it the admin's limit, which names
    the admin, refuses the purge and everything stays)."""
    ada = full(make_client, migrated, github)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.limit_override).values(
                human_id=ada.id,
                name="projects",
                value=3,
                updated_at=clock.now(),
                updated_by=maintainer,
            )
        )
    assert sweep(migrated) == {}  # not due yet: nothing happens
    kept = counted(migrated, ada.id)
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"purge": 1}
    assert traces(migrated, ada.id, "adalove", ADDRESS) <= KEPT
    own_counts_gone(migrated, ada.id, kept)
    assert handle_free(migrated, "adalove")
    assert ada.get("/auth/session").status_code == 401
    with migrated.begin() as conn:
        assert conn.execute(select(t.registration_block)).first() is None
        assert conn.execute(select(t.limit_override)).first() is None
    factory.human(migrated, "adalove")  # the handle is anyone's again


def test_the_counts_of_its_address_outlive_the_end(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A count keyed by an address is the address's, not the account's: here the password
    reset's for the same address, spent by other sources before the end. The end leaves it to
    its own expiry, so the next reset for the address is still held back, and only the
    account's own counts go: every other row, the sign-up's counts by source included, stays as
    it was. Guard: `_forget_counts` deletes only the account's id in the
    limiters keyed by an id (with the address's key among them, the reset's rows go and its
    limit with them)."""
    monkeypatch.setattr(password_reset, "LIMITS", password_resets.RequestLimits())
    limits = password_reset.LIMITS
    ada = signed_up(make_client, github)
    with migrated.begin() as conn:
        keyed = known_sources.address_key(conn, addresses.normalized(ADDRESS))
    sent = [limits.take(keyed, f"198.51.100.{n}")[1] for n in range(1, 13)]
    assert sent.count(True) == 5 and not sent[-1]  # the address's hour is spent
    counted(migrated, ada.id)
    # The sign-up's counts and the reset's, as their limiters keyed them.
    as_postgres_keeps(migrated)
    past_deadline(migrated, ada.id)
    before = rate_rows(migrated)
    own = own_rows(before, ada.id)
    # Each of the reset's limiters under the keys it took (the address's, or for the networks
    # the pair of address and source), read from the limiter rather than spelled here.
    keys = {
        limiter.name: set(stored_keys.stored(migrated, limiter)) for limiter in limits.recipient()
    }
    assert own and all(keys.values()), (own, keys)
    assert sweep(migrated) == {"purge": 1}
    after = rate_rows(migrated)
    assert after == before - own, after  # every other row stays, unchanged
    for bucket, held in keys.items():
        assert held <= {row[1] for row in after if row[0] == bucket}, bucket
    assert not limits.take(keyed, "198.51.100.200")[1]  # still held back
    assert traces(migrated, ada.id, "adalove") <= KEPT  # its own counts are gone


def test_the_same_text_in_a_count_of_another_kind_stays(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Only the account's id, in a limiter keyed by an id, is the account's. Another account's
    id may read as this account's handle, and so may a key of another kind: both counts
    stay. Guard: `_forget_counts` qualifies the subject by the limiter's bucket and takes no
    handle (with the handle among the subjects, or every bucket taken, they are deleted)."""
    ada = signed_up(make_client, github)
    write_count(migrated, REAUTHENTICATE, ada.id)
    write_count(migrated, REAUTHENTICATE, "adalove")  # an id that reads as its handle
    write_count(migrated, RESET_HOUR, "adalove")  # a key of another kind, the same text
    write_count(migrated, RESET_HOUR, ada.id)  # and one that reads as its id
    as_postgres_keeps(migrated)  # and the sign-up's own counts, by source and by address
    past_deadline(migrated, ada.id)
    before = rate_rows(migrated)
    own = own_rows(before, ada.id)
    assert {(row[0], row[1]) for row in own} >= {(REAUTHENTICATE, ada.id)}, own
    assert sweep(migrated) == {"purge": 1}
    after = rate_rows(migrated)
    assert after == before - own, after  # every other row stays, unchanged
    assert {(row[0], row[1]) for row in after} >= {
        (REAUTHENTICATE, "adalove"),
        (RESET_HOUR, "adalove"),
        (RESET_HOUR, ada.id),
    }


def test_every_limiter_is_sorted_by_its_key() -> None:
    """Every limiter of the hub is either keyed by a human's id (`account_limiters`, whose
    counts the end deletes) or listed here as keyed by something else, so a new limiter keyed
    by an id is not left out silently: it fails here until it is sorted."""
    import importlib
    import pkgutil

    import maity_hub
    from tests.conftest import process_limiters

    for module in pkgutil.walk_packages(maity_hub.__path__, "maity_hub."):
        if ".migrations" not in module.name and not module.name.endswith("__main__"):
            importlib.import_module(module.name)
    by_id = {limiter.name for limiter in unconfirmed_purge.account_limiters()}
    found = {limiter.name for limiter in process_limiters()}
    assert by_id <= found and not by_id & NOT_BY_ID
    unsorted = found - by_id - NOT_BY_ID
    assert not unsorted, f"sort into account_limiters or NOT_BY_ID: {sorted(unsorted)}"
    assert not NOT_BY_ID - found, sorted(NOT_BY_ID - found)  # a limiter renamed or gone


def _request_limits(prefix: str) -> set[str]:
    """`single_use.RequestLimits`'s nine: the source, the pairs of address key and source, and
    the address key's."""
    return {
        f"{prefix}.{name}"
        for name in (
            "by_source",
            "pair_quarter",
            "pair_day",
            "recipient_hour",
            "recipient_day",
            "recipient_hour_networks",
            "recipient_day_networks",
            "recipient_mails_hour",
            "recipient_mails_day",
        )
    }


# The limiters keyed by something other than a human's id, each with its key.
NOT_BY_ID = {
    "agent_chat_messages.POSTS",  # an agent and an agent chat
    *_request_limits("auth.email_links"),
    *_request_limits("auth.password_resets"),
    *_request_limits("routes.registration"),
    "attachments.UPLOADS",  # a membership
    "attachments.VOLUME",  # a membership
    "auth.password_limits.LOGIN_FROM",  # an account and a source
    "board.notes.POSTED",  # a membership
    "forge_webhook.NOBODY",  # a source
    "forge_webhook.UNVERIFIED",  # a source's bucket
    "forge_webhook.VERIFIED",  # a project
    "invitations.PER_PROJECT",  # a project
    "mentions.PINGS",  # a membership
    "notifications.verify.recipient_hour",  # an address's key
    "notifications.verify.recipient_day",  # an address's key
    "notifications.verify.recipient_hour_accounts",  # an address's key and an account
    "notifications.verify.recipient_day_accounts",  # an address's key and an account
    "notifications.verify.recipient_mails_hour",  # an address's key
    "notifications.verify.recipient_mails_day",  # an address's key
    "presence.CALLS",  # a session
    "public_note.CHANGES",  # an agent
    "public_pages.BY_ADDRESS",  # a source
    "routes.auth.LOGIN_BY_ADDRESS",  # a source
    "routes.badges.BY_ADDRESS",  # a source
    "routes.badges.NOT_SERVED",  # the instance
    "routes.device_codes.REDEEM_BY_ADDRESS",  # a source
    "routes.device_codes.WRONG_CODES",  # the instance
    "routes.joins.EXCHANGE_BY_ADDRESS",  # a source
    "routes.joins.OUTSIDER_FIRST_JOINS_DAY",  # a project and a human
    "routes.me.CONFIRMS_BY_ADDRESS",  # a source
    "routes.oauth.CALLBACK_BY_ADDRESS",  # a source
    "routes.oauth.SIGNUP_PAGE_BY_ADDRESS",  # a source
    "routes.runners.PAIR_BY_ADDRESS",  # a source
    "routes.ticker.POSTS",  # a membership
    "routes.ticker.POSTS_TO_ALL",  # a membership
}


def test_a_limit_it_wrote_on_someone_else_stays(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A limit on another account that names the ended account only as its writer stays that
    account's, without the writer. Guard: `OWN_SETTINGS` goes by the row's subject (taken
    table-wide, the walk deleted it with its writer)."""
    ada = signed_up(make_client, github)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.limit_override).values(
                human_id=maintainer,
                name="projects",
                value=3,
                updated_at=clock.now(),
                updated_by=ada.id,
            )
        )
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"purge": 1}
    with migrated.begin() as conn:
        kept = conn.execute(select(t.limit_override)).one()
    assert (kept.human_id, kept.value, kept.updated_by) == (maintainer, 3, None)
    assert handle_free(migrated, "adalove")


def test_a_confirm_past_the_deadline_is_refused(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Between the deadline and the sweep nothing confirms the address. Guard: the deadline in
    `unconfirmed.confirm`."""
    ada = signed_up(make_client, github)
    code, _ = code_and_token(migrated)
    past_deadline(migrated, ada.id)
    answer = ada.post(f"{CONFIRM}/confirm", {"code": code})
    assert answer.status_code == 400, answer.text
    assert account(migrated, ada.id) is not None


def test_the_end_rereads_the_account_under_its_lock(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A confirm that commits while the sweep waits for the account's lock wins: the end reads
    the account again under the lock and leaves a confirmed account alone. Guard: the reread in
    `unconfirmed_purge.end`."""
    ada = signed_up(make_client, github)
    code, _ = code_and_token(migrated)
    past_deadline(migrated, ada.id)
    real = account_deletion.lock_account

    def confirmed_meanwhile(conn: Any, human_id: str) -> None:
        real(conn, human_id)
        # What the lock lets the end see: the confirm that held it committed first (SQLite
        # has one writer, so the confirm's write is made here, as it stands once granted).
        conn.execute(
            t.unconfirmed_account.delete().where(t.unconfirmed_account.c.human_id == human_id)
        )

    monkeypatch.setattr(account_deletion, "lock_account", confirmed_meanwhile)
    assert sweep(migrated) == {"gone": 1}
    assert not handle_free(migrated, "adalove")
    assert code  # the code the confirm would have used


# --- what blocks it ----------------------------------------------------------------------------


def test_an_open_report_blocks_and_a_closed_one_keeps_a_tombstone(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """An open report against the account blocks the purge, which the next pass retries; once
    it is closed the purge runs, the report keeps pointing at a tombstone human row, and the
    handle is free and can be taken again. Guard: `standing`'s open report (without it the
    record against the account is erased with it)."""
    ada = full(make_client, migrated, github)
    report_id = report(migrated, ada.id, maintainer)
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"blocked": 1}
    assert account(migrated, ada.id) is not None
    assert sweep(migrated) == {"blocked": 1}  # retried at every pass
    with migrated.begin() as conn:
        conn.execute(
            update(t.abuse_report).where(t.abuse_report.c.id == report_id).values(status="resolved")
        )
    assert sweep(migrated) == {"tombstone": 1}
    with migrated.begin() as conn:
        kept = conn.execute(select(t.abuse_report)).one()
        stone = conn.execute(select(t.human).where(t.human.c.id == ada.id)).one()
    assert kept.account_id == ada.id
    assert stone.deleted_at is not None and stone.handle != "adalove"
    assert stone.display_name == "Deleted account"
    assert traces(migrated, ada.id) <= KEPT | {"human", "account_lock", "abuse_report"}
    assert handle_free(migrated, "adalove")
    factory.human(migrated, "adalove")


def test_a_tombstone_keeps_its_account_lock_and_later_locks_are_refused(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The tombstone keeps the human's `account_lock` row (every human has one, `write_guard`): a
    later guarded transaction of that human is refused as an ended session, and a later end of
    the account finds it gone. Guard: the kept `account_lock` in `unconfirmed_purge.end` (without
    it both meet `AccountLockMissing`)."""
    ada = full(make_client, migrated, github)
    report_id = report(migrated, ada.id, maintainer)
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"blocked": 1}
    with migrated.begin() as conn:
        conn.execute(
            update(t.abuse_report).where(t.abuse_report.c.id == report_id).values(status="resolved")
        )
    assert sweep(migrated) == {"tombstone": 1}
    with migrated.begin() as conn:
        kept = conn.execute(
            select(t.account_lock).where(t.account_lock.c.human_id == ada.id)
        ).first()
    assert kept is not None
    with pytest.raises(ApiError) as refused, migrated.begin() as conn:
        write_guard.hold(conn, ada.id)
    assert (refused.value.status, refused.value.code) == (401, "unauthenticated")
    with events.transaction(migrated) as conn:
        assert unconfirmed_purge.end(conn, SETTINGS, ada.id) == "gone"


def test_a_moderation_hold_blocks_the_purge(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A hold blocks while it stands, even on a closed report. Guard: `standing`'s hold."""
    ada = signed_up(make_client, github)
    report_id = report(migrated, ada.id, maintainer, status="resolved")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.moderation_hold).values(
                report_id=report_id,
                target_type="profile",
                target_id=ada.id,
                action="hide",
                at=clock.now(),
            )
        )
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"blocked": 1}
    assert account(migrated, ada.id) is not None
    with migrated.begin() as conn:
        conn.execute(t.moderation_hold.delete())
    assert sweep(migrated) == {"tombstone": 1}


def test_a_row_of_someone_else_s_refuses_the_purge(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A member of its project who is someone else refuses the purge (logged, retried), so
    nothing of theirs goes with it. Guard: the membership check in `unconfirmed_purge._find`."""
    ada = full(make_client, migrated, github)
    with migrated.begin() as conn:
        project_id = conn.execute(
            select(t.project.c.id).where(t.project.c.owner_id == ada.id)
        ).scalar_one()
    factory.membership(migrated, project_id, human_id=maintainer)
    past_deadline(migrated, ada.id)
    assert sweep(migrated) == {"refused": 1}
    assert account(migrated, ada.id) is not None


# --- its own deletion --------------------------------------------------------------------------


def test_its_own_deletion_deletes_at_once(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """`POST /me/deletion` of an unconfirmed account deletes it at once, after §2.9's proof,
    without the `namespace_owner` check: `200 {"deleted": true}`, and the session ends."""
    ada = full(make_client, migrated, github)
    unproved = ada.post("/me/deletion", {"confirm": "adalove"})
    assert unproved.json()["error"]["details"]["reason"] == "reauthentication_required"
    with migrated.begin() as conn:  # the password it chose at sign-up
        conn.execute(
            update(t.human)
            .where(t.human.c.id == ada.id)
            .values(password_hash=passwords.hash_password(PASSWORD))
        )
    assert ada.post("/auth/reauthenticate", {"password": PASSWORD}).status_code == 200
    wrong = ada.post("/me/deletion", {"confirm": "someone"})
    assert wrong.json()["error"]["details"]["fields"]["confirm"] == "mismatch"
    kept = counted(migrated, ada.id)
    answer = ada.post("/me/deletion", {"confirm": "adalove"})
    assert (answer.status_code, answer.json()) == (200, {"deleted": True}), answer.text
    # Its counts are gone, the real ones too on PostgreSQL (the re-authentication's, keyed by
    # its id; `traces` reads `rate_count` as well).
    assert traces(migrated, ada.id, "adalove") <= KEPT
    own_counts_gone(migrated, ada.id, kept)
    assert ada.get("/auth/session").status_code == 401


def test_its_own_deletion_during_a_hold_locks_it_until_the_sweep(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """During a hold the own deletion answers alike, ends the sessions and locks the account at
    once (no sign-in), and the sweep deletes it once the hold is resolved (the lead's ruling,
    seq 329731). Guard: `lock_now` in `delete_own` (without it the account stays usable)."""
    ada = full(make_client, migrated, github)
    report_id = report(migrated, ada.id, maintainer)
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == ada.id)
            .values(password_hash=passwords.hash_password(PASSWORD))
        )
    assert ada.post("/auth/reauthenticate", {"password": PASSWORD}).status_code == 200
    answer = ada.post("/me/deletion", {"confirm": "adalove"})
    assert (answer.status_code, answer.json()) == (200, {"deleted": True}), answer.text
    assert ada.get("/auth/session").status_code == 401
    with migrated.begin() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == ada.id)).one()
        live = conn.execute(select(t.credential).where(t.credential.c.revoked_at.is_(None))).all()
    assert human.deleted_at is not None
    assert not [c for c in live if c.agent_id.startswith("agt")]  # its agents' too
    again = signed_up_again(make_client, github)
    assert again.status_code == 404  # the dead flow's page: no sign-in
    assert sweep(migrated) == {"blocked": 1}  # not due by its deadline, due by its request
    with migrated.begin() as conn:
        conn.execute(
            update(t.abuse_report).where(t.abuse_report.c.id == report_id).values(status="resolved")
        )
    assert sweep(migrated) == {"tombstone": 1}
    assert handle_free(migrated, "adalove")


def test_a_confirm_before_its_own_deletion_takes_the_lock_leaves_the_account(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A confirm that commits after the call chose the unconfirmed path and before it holds the
    account's lock leaves a confirmed account: the call reads it again under the lock, goes
    §2.9's way, and never answers `deleted` while the account stays. Guard: the reread in
    `routes.me._delete_unconfirmed` (without it `end` finds it gone and the call answers
    deleted)."""
    ada = signed_up(make_client, github)
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == ada.id)
            .values(password_hash=passwords.hash_password(PASSWORD))
        )
    assert ada.post("/auth/reauthenticate", {"password": PASSWORD}).status_code == 200
    real = account_deletion.lock_account

    def confirmed_meanwhile(conn: Any, human_id: str) -> None:
        real(conn, human_id)
        # The confirm that held the lock committed first (SQLite has one writer, so its
        # write is made here, as it stands once the lock is granted).
        conn.execute(
            t.unconfirmed_account.delete().where(t.unconfirmed_account.c.human_id == human_id)
        )

    monkeypatch.setattr(account_deletion, "lock_account", confirmed_meanwhile)
    answer = ada.post("/me/deletion", {"confirm": "adalove"})
    # §2.9's answer: the simulated confirm verified no address, so §2.9 has none to mail.
    assert answer.status_code == 409, answer.text
    assert answer.json()["error"]["code"] == "address_unverified"
    with migrated.begin() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == ada.id)).one()
    assert (human.handle, human.deleted_at) == ("adalove", None)


def reauthenticated(make_client: ClientFactory, migrated: Engine, github: GitHub) -> flow.Human:
    """An unconfirmed account with a password, re-authenticated: ready for its own deletion."""
    ada = signed_up(make_client, github)
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == ada.id)
            .values(password_hash=passwords.hash_password(PASSWORD))
        )
    assert ada.post("/auth/reauthenticate", {"password": PASSWORD}).status_code == 200
    return ada


def test_its_own_deletion_takes_the_account_lock_exclusively_first(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deleting transaction's first take of the account's `account_lock` is exclusive, with
    no shared take before it (`write_guard`'s one order: a deletion takes the row exclusively
    before anything else). SQLite drops the lock clause, so the order is observed: the guard is
    told that `lock_row`'s read of `account_lock` locks, as it does with its `FOR UPDATE`/`FOR
    SHARE` on PostgreSQL and MariaDB, and every take through `write_guard.lock_row` is recorded
    once its statement has run, with its transaction, so a shared take the guard makes before
    the exclusive one's statement comes first. Guard: `write_guard.own_lock_first` in
    `routes.me._delete_unconfirmed`."""
    ada = reauthenticated(make_client, migrated, github)
    taken = lock_takes(monkeypatch)
    answer = ada.post("/me/deletion", {"confirm": "adalove"})
    assert (answer.status_code, answer.json()) == (200, {"deleted": True}), answer.text
    assert_exclusive_first(taken, ada.id)


def lock_takes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, str, bool]]:
    """Every take of an `account_lock` row from now on, as (transaction, human, shared), each
    recorded once its statement has run. SQLite drops the lock clause, so the guard is told that
    `lock_row`'s read of `account_lock` locks, as it does on PostgreSQL and MariaDB."""
    # The transaction object itself, kept alive, so that no later one can reuse its id.
    taken: list[tuple[Any, str, bool]] = []
    real, really_locking = write_guard.lock_row, write_guard.locking

    def recorded(conn: Any, human_id: str, *, shared: bool) -> None:
        real(conn, human_id, shared=shared)
        taken.append((conn.get_transaction(), human_id, shared))

    def locking(statement: str) -> bool:
        return (
            really_locking(statement) or re.search(r"\bFROM account_lock\b", statement) is not None
        )

    monkeypatch.setattr(write_guard, "lock_row", recorded)
    monkeypatch.setattr(write_guard, "locking", locking)
    return taken


def assert_exclusive_first(taken: list[tuple[Any, str, bool]], human_id: str) -> None:
    """One transaction took the human's `account_lock` exclusively, and its first take of that
    row was the exclusive one, with no shared take in it."""
    exclusive = [txn for txn, whose, shared in taken if whose == human_id and not shared]
    assert exclusive and all(txn is exclusive[0] for txn in exclusive), taken
    own = [shared for txn, whose, shared in taken if txn is exclusive[0] and whose == human_id]
    assert own[0] is False and True not in own, own


@pytest.mark.parametrize("column", ["deleted_at", "suspended_at"])
def test_its_own_deletion_refuses_an_account_ended_under_the_lock(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
    column: str,
) -> None:
    """An account deleted or suspended after the call was authenticated and before it holds the
    account's lock answers as an ended session, and nothing of the deletion is done. Guard:
    `write_guard.refuse_ended` after the lock in `routes.me._delete_unconfirmed`."""
    ada = reauthenticated(make_client, migrated, github)
    real = account_deletion.lock_account

    def ended_meanwhile(conn: Any, human_id: str) -> None:
        real(conn, human_id)
        # The ending that held the lock committed first (SQLite has one writer, so its write
        # is made here, as it stands once the lock is granted).
        conn.execute(update(t.human).where(t.human.c.id == human_id).values({column: clock.now()}))

    monkeypatch.setattr(account_deletion, "lock_account", ended_meanwhile)
    answer = ada.post("/me/deletion", {"confirm": "adalove"})
    assert answer.status_code == 401, answer.text
    assert answer.json()["error"]["code"] == "unauthenticated"
    with migrated.begin() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == ada.id)).one()
        still = conn.execute(
            select(t.unconfirmed_account).where(t.unconfirmed_account.c.human_id == ada.id)
        ).first()
    assert human.handle == "adalove" and still is not None
    assert (human.deleted_at, human.suspended_at) == (None, None)  # rolled back with the call


def signed_up_again(make_client: ClientFactory, github: GitHub) -> Any:
    from tests.test_oauth_signup import arrive, browser_of

    return arrive(browser_of(make_client, SETTINGS), github)


def test_a_second_factor_session_deletes_with_the_password(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """From a `via: email` second-factor session the password in the body is the proof,
    checked and counted before `confirm` is compared: a wrong password says nothing about
    `confirm`. Guard: `password_in_body` before the comparison."""
    ada = signed_up_by_mail(make_client, migrated, github)
    wrong = ada.post("/me/deletion", {"confirm": "someone", "password": "not-it-at-all"})
    assert wrong.status_code == 400
    assert wrong.json()["error"]["details"]["fields"] == {"password": "mismatch"}
    answer = ada.post("/me/deletion", {"confirm": "adalove", "password": PASSWORD})
    assert (answer.status_code, answer.json()) == (200, {"deleted": True}), answer.text
    assert handle_free(migrated, "adalove")


# --- the reminder ------------------------------------------------------------------------------


def test_the_reminder_goes_once_with_a_new_code(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A day before the deadline one reminder goes: a new link and code, the earlier ones void,
    the deadline in UTC for an account that set no zone, and outside the 3 a day. Guard:
    `reminded_at` (without it every pass mails again)."""
    ada = signed_up(make_client, github)
    old, _ = code_and_token(migrated)
    for _ in range(2):
        assert ada.post(CONFIRM, {}).status_code == 202  # with the first mail: 3 today
    with migrated.begin() as conn:
        conn.execute(
            update(t.unconfirmed_account).values(deadline=clock.now() + timedelta(hours=23))
        )
    before = len(mailed(migrated, ADDRESS))
    assert sweep(migrated) == {"reminded": 1}
    assert sweep(migrated) == {}
    sent = mailed(migrated, ADDRESS)
    assert len(sent) == before + 1
    assert sent[-1].subject == "[Maity] Confirm your address within 24 hours"
    assert re.search(r"Confirm it by \d{4}-\d\d-\d\d \d\d:\d\d \(UTC\)", sent[-1].body)
    assert "adalove" not in sent[-1].body and "Ada" not in sent[-1].body
    assert ada.post(f"{CONFIRM}/confirm", {"code": old}).status_code == 400
    code, _ = code_and_token(migrated)
    assert ada.post(f"{CONFIRM}/confirm", {"code": code}).status_code == 200


def test_no_reminder_after_address_taken(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    with migrated.begin() as conn:
        conn.execute(
            update(t.unconfirmed_account).values(
                address=None,
                address_normalized=None,
                address_taken=True,
                deadline=clock.now() + timedelta(hours=23),
            )
        )
    before = len(outbox(migrated))
    assert sweep(migrated) == {}
    assert len(outbox(migrated)) == before
    assert account(migrated, ada.id).reminded_at is not None


# --- approval and rejection (§16.4) ------------------------------------------------------------


def pending_unconfirmed(make_client: ClientFactory, migrated: Engine, github: GitHub) -> Any:
    """An unconfirmed account that waits for approval, and the instance admin's client."""
    settings = hub("open", MAITY_REGISTRATION_APPROVAL="operator")
    from tests.test_oauth_signup import BODY, SIGNUP, arrive, browser_of

    browser = browser_of(make_client, settings)
    assert arrive(browser, github).status_code == 303
    assert browser.post(SIGNUP, json=BODY).status_code in (200, 202)
    with migrated.begin() as conn:
        human_id = conn.execute(select(t.human.c.id).where(t.human.c.handle == "adalove")).scalar()
    client = make_client(mail=settings.mail, registration=settings.registration)
    assert factory.login_handle(client, "maintainer").status_code == 200
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return human_id, flow.Human(client, csrf, "", "maintainer")


def test_approval_waits_for_a_confirmed_address(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The list shows `address_confirmed: false`, and the approval is `409 conflict`
    `address_unconfirmed`. Guard: the check in `approve_registration`."""
    human_id, admin = pending_unconfirmed(make_client, migrated, github)
    [item] = admin.get("/admin/registrations").json()["items"]
    assert item["address_confirmed"] is False
    answer = admin.post(f"/admin/registrations/{human_id}/approve", {})
    assert answer.status_code == 409, answer.text
    assert answer.json()["error"]["details"]["reason"] == "address_unconfirmed"


def test_a_rejection_deletes_without_mail_or_block(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A rejection before the address is proved deletes the account as the deadline does,
    sends nothing, blocks nothing, and keeps the reason in the admin's record. Guard:
    `_reject_unconfirmed` (without it §16.4's rejection mails and blocks an address nobody
    proved)."""
    human_id, admin = pending_unconfirmed(make_client, migrated, github)
    before = len(outbox(migrated))
    answer = admin.post(f"/admin/registrations/{human_id}/reject", {"reason": "not us"})
    assert answer.status_code == 200, answer.text
    assert len(outbox(migrated)) == before
    with migrated.begin() as conn:
        assert conn.execute(select(t.registration_block)).first() is None
        row = conn.execute(
            select(t.account_registration).where(t.account_registration.c.human_id == human_id)
        ).one()
    assert (row.status, row.reason, row.address, row.source_ip) == (
        "rejected",
        "not us",
        None,
        None,
    )
    assert traces(migrated, human_id, "adalove") <= KEPT
    assert handle_free(migrated, "adalove")


def registration_of(engine: Engine, human_id: str) -> Any:
    with engine.begin() as conn:
        return conn.execute(
            select(t.account_registration).where(t.account_registration.c.human_id == human_id)
        ).one()


def thirty_days_on(engine: Engine, human_id: str) -> None:
    """The registration's 30 days over (§2.7.5), and with them the account's 7."""
    past_deadline(engine, human_id)
    with engine.begin() as conn:
        conn.execute(
            update(t.account_registration)
            .where(t.account_registration.c.human_id == human_id)
            .values(expires_at=clock.now() - timedelta(minutes=1))
        )


def expire(engine: Engine) -> int:
    with engine.begin() as conn:
        return registration_accounts.expire(conn, SETTINGS)


def test_the_day_30_expiry_leaves_an_unconfirmed_account_under_a_hold(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The registrations' day-30 expiry never takes an unconfirmed account's registration: it
    would delete the account past a hold and block an address nobody proved. Its end is the
    sweep's, which the hold keeps waiting. Guard: the unconfirmed filter in
    `registration_accounts.expire`."""
    human_id, _ = pending_unconfirmed(make_client, migrated, github)
    report(migrated, human_id, maintainer)
    thirty_days_on(migrated, human_id)
    assert expire(migrated) == 0
    assert sweep(migrated) == {"blocked": 1}
    assert account(migrated, human_id) is not None
    assert registration_of(migrated, human_id).status == "pending"
    with migrated.begin() as conn:
        assert conn.execute(select(t.registration_block)).first() is None


def test_an_ended_registration_is_not_expired_again(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The end at the deadline closes the pending registration (`expired`), so the day-30
    expiry does not take it up again: no second ending, no block. Guard: the registration's
    state written in `unconfirmed_purge.end`."""
    human_id, _ = pending_unconfirmed(make_client, migrated, github)
    past_deadline(migrated, human_id)
    assert sweep(migrated) == {"purge": 1}
    ended = registration_of(migrated, human_id)
    assert (ended.status, ended.address, ended.source_ip) == ("expired", None, None)
    assert ended.decided_at is not None
    thirty_days_on(migrated, human_id)
    assert expire(migrated) == 0
    assert registration_of(migrated, human_id).status == "expired"
    with migrated.begin() as conn:
        assert conn.execute(select(t.registration_block)).first() is None


def test_the_admin_routes_answer_with_a_held_account_past_day_30(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The admin list and decisions run the day-30 expiry first; a held unconfirmed account past
    its 30 days does not break them: the list shows it unconfirmed, the approval waits for the
    address, the rejection for the hold. Guard: the unconfirmed filter in
    `registration_accounts.expire` (without it every one of them answers 500)."""
    human_id, admin = pending_unconfirmed(make_client, migrated, github)
    report(migrated, human_id, maintainer)
    thirty_days_on(migrated, human_id)
    listed = admin.get("/admin/registrations")
    assert listed.status_code == 200, listed.text
    [item] = listed.json()["items"]
    assert (item["id"], item["address_confirmed"]) == (human_id, False)
    approve = admin.post(f"/admin/registrations/{human_id}/approve", {})
    assert approve.status_code == 409, approve.text
    assert approve.json()["error"]["details"]["reason"] == "address_unconfirmed"
    reject = admin.post(f"/admin/registrations/{human_id}/reject", {"reason": "not us"})
    assert reject.status_code == 409, reject.text
    assert reject.json()["error"]["details"]["reason"] == "moderation_hold"
    assert account(migrated, human_id) is not None


@pytest.mark.parametrize("closed_report", [False, True], ids=["purged", "tombstone"])
def test_an_ended_account_leaves_the_admin_list(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    closed_report: bool,
) -> None:
    """An ended account, purged or kept as a tombstone, is no longer pending: the list does not
    show it (as pending and confirmed, its unconfirmed row gone), and past its 30 days the list
    still answers, never blocking an address it no longer holds. Guard: the registration's
    state written in `unconfirmed_purge.end`."""
    human_id, admin = pending_unconfirmed(make_client, migrated, github)
    if closed_report:
        report(migrated, human_id, maintainer, status="resolved")
    past_deadline(migrated, human_id)
    assert sweep(migrated) == {"tombstone" if closed_report else "purge": 1}
    thirty_days_on(migrated, human_id)
    listed = admin.get("/admin/registrations")
    assert (listed.status_code, listed.json()["items"]) == (200, []), listed.text
    assert registration_of(migrated, human_id).status == "expired"
    with migrated.begin() as conn:
        assert conn.execute(select(t.registration_block)).first() is None


def test_a_rejection_during_a_hold_is_refused(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """During a hold the rejection is `409 conflict` `moderation_hold` and the registration
    stays pending (the lead's ruling, seq 329731). Guard: the outcome check in
    `_reject_unconfirmed`."""
    human_id, admin = pending_unconfirmed(make_client, migrated, github)
    report(migrated, human_id, maintainer)
    answer = admin.post(f"/admin/registrations/{human_id}/reject", {"reason": "not us"})
    assert answer.status_code == 409, answer.text
    assert answer.json()["error"]["details"]["reason"] == "moderation_hold"
    with migrated.begin() as conn:
        status = conn.execute(
            select(t.account_registration.c.status).where(
                t.account_registration.c.human_id == human_id
            )
        ).scalar()
    assert status == "pending"
    assert account(migrated, human_id) is not None


def test_an_admin_s_rejection_of_its_own_account_takes_the_lock_exclusively_first(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The instance admin naming its own account answers as for any account that is not
    pending, and the transaction's first take of its `account_lock` is the exclusive one, with
    no shared take before it (`write_guard`'s one order). Guard: `write_guard.own_lock_first` in
    `reject_registration` for the caller's own account."""
    _, admin = pending_unconfirmed(make_client, migrated, github)
    taken = lock_takes(monkeypatch)
    answer = admin.post(f"/admin/registrations/{maintainer}/reject", {"reason": "not us"})
    assert answer.status_code in (404, 409), answer.text
    assert answer.json()["error"]["code"] in ("not_found", "invalid_transition")
    assert_exclusive_first(taken, maintainer)
    assert account(migrated, maintainer) is None  # nothing of an unconfirmed end
    with migrated.begin() as conn:
        me = conn.execute(select(t.human).where(t.human.c.id == maintainer)).one()
    assert me.deleted_at is None
