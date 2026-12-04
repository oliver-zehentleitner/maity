"""The humans whose recovery codes a key rotation ends are told, in the web and by mail
(docs/api.md §2.8.1, §16.2; hub/context/secrets.md; tsk-zrq6xd39axpw)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, rekey, secretbox
from maity_hub import instance_settings as store
from maity_hub import tables as t
from maity_hub.auth import second_factor
from maity_hub.config import Settings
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


def _enrolled(engine: Engine, human_id: str, codes_key: bytes | None) -> None:
    """An enrolled factor whose ten recovery codes are under `codes_key`; None: one code from
    before key ids were stored."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.second_factor).values(
                human_id=human_id,
                secret=secretbox.seal(OLD, second_factor.SECRET_FIELD, TOTP),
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
    assert [r.data for r in told] == [{"change": EXPIRING, "by": "operator"}]
    make_client(secret_key=NEW, secret_key_old=OLD)  # another pod, or a restart
    assert len(_told(migrated, human.id)) == 1
    with migrated.connect() as conn:
        mark = store.stored(conn, "secret_key")[second_factor.ROTATION_TOLD]
    assert mark == secretbox.key_id(OLD)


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
        "recovery codes on another key: 1 human(s), warned in the web and by mail, 1 told by "
        "this run; their codes stop working when MAITY_SECRET_KEY_OLD is removed. Keep it "
        "until this line is gone, or accept that they lose them"
    ) in rekey.lines(report, dry_run=False)
    again = rekey.run(migrated, NEW, OLD)
    assert again.told == 0 and again.recovery_humans == 1
    assert len(_told(migrated, seeded.human_id)) == 1
    assert any(
        line.startswith("recovery codes on another key: 1 human(s), warned in the web and by mail;")
        for line in rekey.lines(again, dry_run=False)
    )


def test_a_dry_run_tells_nobody_and_labels_nothing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    seeded = _seed(make_client, migrated)
    report = rekey.run(migrated, NEW, OLD, dry_run=True)
    assert report.told == 0 and report.recovery_humans == 1
    assert _told(migrated) == []
    assert _key_ids(migrated, seeded.human_id) == {None}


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
