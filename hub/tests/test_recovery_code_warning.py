"""The humans whose recovery codes a key rotation ends are told, in the web and by mail
(docs/api.md §2.8.1, §16.2; hub/context/secrets.md; tsk-zrq6xd39axpw)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, rekey, secretbox
from maity_hub import tables as t
from maity_hub.auth import second_factor
from maity_hub.config import Settings
from maity_hub.notifications import retention
from tests import factory
from tests.conftest import ClientFactory
from tests.test_notification_address import outbox_rows
from tests.test_notification_mail import at as at  # noqa: F401  (the clock fixture)
from tests.test_notification_mail import run, setup
from tests.test_rekey import NEW, OLD, TOTP, _seed
from tests.test_two_factor import Clock, enrol, records_of, signed_in

EXPIRING = "recovery_codes_expiring"
TITLE = "Your recovery codes stop working soon: make new ones"


@pytest.fixture
def moment() -> Clock:
    return Clock()


def _told(engine: Engine, human_id: str | None = None) -> list[Any]:
    return [
        r
        for r in records_of(engine, "second_factor_changed")
        if r.data["change"] == EXPIRING and (human_id is None or r.human_id == human_id)
    ]


def _enrolled(
    engine: Engine, human_id: str, codes_key: bytes | None, sealed_with: bytes = OLD
) -> None:
    """An enrolled factor, its secret sealed with `sealed_with`, whose ten recovery codes are
    under `codes_key`; None: one code from before key ids were stored."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.second_factor).values(
                human_id=human_id,
                secret=secretbox.seal(sealed_with, second_factor.SECRET_FIELD, TOTP),
                enrolled_at=clock.now(),
            )
        )
        if codes_key is None:
            conn.execute(
                insert(t.recovery_code).values(human_id=human_id, code_hash="b" * 64, key_id=None)
            )
        else:
            second_factor._new_recovery_codes(conn, codes_key, human_id)


def _key_ids(engine: Engine, human_id: str) -> set[str | None]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                select(t.recovery_code.c.key_id).where(t.recovery_code.c.human_id == human_id)
            ).scalars()
        )


def _counts(engine: Engine, human_id: str) -> tuple[int, int]:
    with engine.connect() as conn:
        return (
            second_factor.recovery_codes_left(conn, human_id),
            second_factor.recovery_codes_expiring(conn, human_id),
        )


# --- once per rotation -------------------------------------------------------------------


def test_a_start_with_both_keys_tells_each_human_with_old_codes_once(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    human = signed_in(make_client, migrated, secret_key=OLD)
    enrol(human, moment)
    assert _told(migrated) == []
    make_client(secret_key=NEW, secret_key_old=OLD)  # the first pod of the rollout
    told = _told(migrated, human.id)
    assert [r.data for r in told] == [
        {"change": EXPIRING, "by": "operator", "rotation": secretbox.key_id(OLD)}
    ]
    make_client(secret_key=NEW, secret_key_old=OLD)  # another pod, or a restart
    assert len(_told(migrated, human.id)) == 1


def test_a_human_still_holding_old_codes_is_reminded_once_the_record_expires(
    migrated: Engine,
) -> None:
    """The warning record is how the hub knows a human was told, and retention deletes it
    after 90 days like every account record. While the old key stays set, a human who still
    holds an unused code under it is therefore told again at the next start or run, as a
    reminder (the owner's decision, 2026-12-04); one who replaced the codes is not."""
    holding = factory.human(migrated, "still-holding")
    renewed = factory.human(migrated, "renewed")
    _enrolled(migrated, holding, OLD)
    _enrolled(migrated, renewed, OLD)
    now = clock.now()
    clock.set_source(lambda: now - timedelta(days=92))
    try:
        with migrated.begin() as conn:
            assert second_factor.tell_rotation(conn, NEW, OLD) == 2
    finally:
        clock.set_source(lambda: now)
    with migrated.begin() as conn:  # within the 90 days: nobody is told twice
        assert second_factor.tell_rotation(conn, NEW, OLD) == 0
        second_factor._new_recovery_codes(conn, NEW, renewed)  # this one replaced the codes
    retention.prune(migrated)  # the records of day 0 are past 90 days and a margin
    assert _told(migrated) == []
    with migrated.begin() as conn:  # the next start or run: a reminder for the one still holding
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    assert [r.human_id for r in _told(migrated)] == [holding]
    with migrated.begin() as conn:  # and once only, until that record expires in its turn
        assert second_factor.tell_rotation(conn, NEW, OLD) == 0


def test_codes_a_pod_on_the_old_key_makes_later_are_told_at_the_next_reconciliation(
    migrated: Engine,
) -> None:
    """During the rollout a pod with the old key alone can still make recovery
    codes after the first run told everyone it found. The next start with both keys, or the
    final `rekey`, tells that human; a repeated run tells nobody twice."""
    first = factory.human(migrated, "first")
    late = factory.human(migrated, "late")
    _enrolled(migrated, first, OLD)
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    _enrolled(migrated, late, OLD)  # made by a pod still on the old key alone
    with migrated.connect() as conn:
        assert second_factor.untold_about_rotation(conn, OLD) == 1
    report = rekey.run(migrated, NEW, OLD)  # the final rekey after the rollout
    assert report.told == 1 and report.untold == 0 and report.recovery_humans == 2
    assert sorted(r.human_id for r in _told(migrated)) == sorted([first, late])
    with migrated.begin() as conn:  # a repeated reconciliation tells nobody again
        assert second_factor.tell_rotation(conn, NEW, OLD) == 0
    assert len(_told(migrated)) == 2


def test_only_enrolled_humans_with_unused_codes_on_the_old_key_are_told(
    migrated: Engine,
) -> None:
    old = factory.human(migrated, "old-codes")
    new = factory.human(migrated, "new-codes")
    used = factory.human(migrated, "used-codes")
    off = factory.human(migrated, "factor-off")
    _enrolled(migrated, old, OLD)
    _enrolled(migrated, new, NEW)
    _enrolled(migrated, used, OLD)
    _enrolled(migrated, off, OLD)
    with migrated.begin() as conn:
        conn.execute(
            t.recovery_code.update()
            .where(t.recovery_code.c.human_id == used)
            .values(used_at=clock.now())
        )
        conn.execute(
            t.second_factor.update().where(t.second_factor.c.human_id == off).values(secret=None)
        )
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    assert [r.human_id for r in _told(migrated)] == [old]


def test_no_rotation_tells_nobody(migrated: Engine) -> None:
    human = factory.human(migrated, "maintainer")
    _enrolled(migrated, human, OLD)
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, OLD, None) == 0
        assert second_factor.tell_rotation(conn, None, OLD) == 0
    assert _told(migrated) == []
    assert _key_ids(migrated, human) == {secretbox.key_id(OLD)}


def test_an_aborted_rotation_tells_the_humans_whose_codes_the_swap_ends(
    migrated: Engine,
) -> None:
    """Swapping the keys back makes the new key the outgoing one: a code made under it during
    the rotation now ends with the abort (chart README, 'Rotating the instance key')."""
    before = factory.human(migrated, "made-before")
    during = factory.human(migrated, "made-during")
    _enrolled(migrated, before, OLD)
    _enrolled(migrated, during, NEW)
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, OLD, NEW) == 1
    assert [r.human_id for r in _told(migrated)] == [before, during]


# --- what counts as left -----------------------------------------------------------------


def test_codes_from_before_key_ids_take_the_old_key_at_the_rotation_s_start(
    migrated: Engine,
) -> None:
    human = factory.human(migrated, "maintainer")
    _enrolled(migrated, human, None)
    secretbox.configure(None, OLD)  # before any rotation: the code works
    assert _counts(migrated, human) == (1, 0)
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    assert _key_ids(migrated, human) == {secretbox.key_id(OLD)}
    secretbox.configure(OLD, NEW)  # in the window: it works, and ends with it
    assert _counts(migrated, human) == (1, 1)
    secretbox.configure(None, NEW)  # the old key removed: none left
    assert _counts(migrated, human) == (0, 0)


def test_the_state_counts_working_and_expiring_codes_in_the_window(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    human = signed_in(make_client, migrated, secret_key=NEW, secret_key_old=OLD)
    enrol(human, moment)
    state = human.get("/auth/second-factor").json()
    assert (state["recovery_codes_left"], state["recovery_codes_expiring"]) == (10, 0)
    with migrated.begin() as conn:  # codes the old key made, as a pod without the new one would
        second_factor._new_recovery_codes(conn, OLD, human.id)
    state = human.get("/auth/second-factor").json()
    assert (state["recovery_codes_left"], state["recovery_codes_expiring"]) == (10, 10)


def test_after_the_rotation_only_codes_under_the_key_in_force_are_left(
    migrated: Engine, settings: Settings
) -> None:
    human = factory.human(migrated, "maintainer")
    _enrolled(migrated, human, OLD)
    secretbox.configure(None, NEW)
    with migrated.connect() as conn:
        state = second_factor.view(conn, settings, human)
    assert (state["recovery_codes_left"], state["recovery_codes_expiring"]) == (0, 0)
    with migrated.begin() as conn:
        second_factor._new_recovery_codes(conn, NEW, human)
    assert _counts(migrated, human) == (10, 0)


def test_an_unused_code_from_before_key_ids_counts_where_no_rotation_ran(
    migrated: Engine,
) -> None:
    human = factory.human(migrated, "maintainer")
    _enrolled(migrated, human, None)
    secretbox.configure(None, NEW)
    assert _counts(migrated, human) == (1, 0)


# --- rekey -------------------------------------------------------------------------------


def test_rekey_tells_when_no_pod_did_and_a_second_run_does_not(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)  # a code from before key ids, under OLD
    report = rekey.run(migrated, NEW, OLD)
    assert report.told == 1 and report.recovery_humans == 1
    assert len(_told(migrated, seeded.human_id)) == 1
    assert _key_ids(migrated, seeded.human_id) == {secretbox.key_id(OLD)}
    assert (
        "recovery codes on the old key: 1 human(s), warned in the web and by mail, 1 told by "
        "this run; their codes stop working when MAITY_SECRET_KEY_OLD is removed. Keep it "
        "until this line is gone, or accept that they lose them"
    ) in rekey.lines(report, dry_run=False)
    again = rekey.run(migrated, NEW, OLD)
    assert again.told == 0 and again.recovery_humans == 1 and again.untold == 0
    assert len(_told(migrated, seeded.human_id)) == 1
    assert any(
        line.startswith("recovery codes on the old key: 1 human(s), warned in the web and by mail;")
        for line in rekey.lines(again, dry_run=False)
    )


def test_a_dry_run_tells_nobody_labels_nothing_and_says_so(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Before any start with both keys, a dry run must not claim a warning."""
    seeded = _seed(make_client, migrated)
    report = rekey.run(migrated, NEW, OLD, dry_run=True)
    assert report.told == 0 and report.recovery_humans == 1 and report.untold == 1
    assert _told(migrated) == []
    assert _key_ids(migrated, seeded.human_id) == {None}
    lines = rekey.lines(report, dry_run=True)
    assert (
        "recovery codes on the old key: 1 human(s), 1 of them not warned yet: a start with both "
        "keys, or a run without --dry-run, warns them in the web and by mail; their codes stop "
        "working when MAITY_SECRET_KEY_OLD is removed. Keep it until this line is gone, or "
        "accept that they lose them"
    ) in lines
    assert not any("warned in the web and by mail;" in line for line in lines)


def test_a_second_rotation_counts_codes_of_an_earlier_removed_key_apart(
    migrated: Engine,
) -> None:
    """A human who kept codes through the first rotation's end has codes that
    no longer work. The second rotation neither warns them nor asks to keep its old key for
    them; it names them on a line of their own."""
    third = bytes(range(200, 232))
    kept = factory.human(migrated, "kept-old-codes")  # first rotation OLD -> NEW, never renewed
    renewed = factory.human(migrated, "renewed")  # made new codes under NEW in the first one
    _enrolled(migrated, kept, OLD, sealed_with=NEW)
    _enrolled(migrated, renewed, NEW, sealed_with=NEW)
    report = rekey.run(migrated, third, NEW)  # the second rotation: NEW -> third
    assert not report.refused
    assert (report.recovery_humans, report.recovery_dead, report.told) == (1, 1, 1)
    assert [r.human_id for r in _told(migrated)] == [renewed]
    lines = rekey.lines(report, dry_run=False)
    assert any(
        line.startswith("recovery codes on the old key: 1 human(s), warned") for line in lines
    )
    assert (
        "recovery codes on a removed key: 1 human(s); those codes no longer work, and the "
        "security page shows these humans none left"
    ) in lines
    with migrated.begin() as conn:  # the renewed human makes new codes under the third key
        second_factor._new_recovery_codes(conn, third, renewed)
    after = rekey.run(migrated, third, NEW)
    assert (after.recovery_humans, after.recovery_dead) == (0, 1)
    assert not any(
        line.startswith("recovery codes on the old key") for line in rekey.lines(after, False)
    )


def test_the_run_after_the_old_key_is_gone_says_the_codes_no_longer_work(
    make_client: ClientFactory, migrated: Engine
) -> None:
    _seed(make_client, migrated)
    rekey.run(migrated, NEW, OLD)
    after = rekey.run(migrated, NEW, None)
    assert after.told == 0
    assert (
        "recovery codes on a removed key: 1 human(s); those codes no longer work, and the "
        "security page shows these humans none left"
    ) in rekey.lines(after, dry_run=False)


# --- the mail ----------------------------------------------------------------------------


def test_the_warning_is_a_security_mail_at_once_that_links_to_security(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    _enrolled(migrated, owner.id, OLD)
    with migrated.begin() as conn:
        assert second_factor.tell_rotation(conn, NEW, OLD) == 1
    at(minutes=1)
    run(migrated)
    mails = [r for r in outbox_rows(migrated) if r.kind == "security" and r.status == "waiting"]
    [mail] = [m for m in mails if m.subject == f"[Maity] {TITLE}"]
    assert "https://hub.example/account/security" in mail.body
    # Why, and that nothing is wrong: no takeover alarm.
    assert "The operator of this hub is changing its key." in mail.body
    assert "Nothing is wrong with your account." in mail.body
    assert "If this was not you" not in mail.body
