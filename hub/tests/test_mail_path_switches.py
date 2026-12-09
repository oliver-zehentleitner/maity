"""The account's two mail path switches, `email.sign_in_link` and `email.password_reset`
(docs/api.md §18.4, §2.8.4): turning one off is free; turning one back on needs a session in
good standing and the second factor within the last ten minutes, or for a human without a
second factor the current password (for one with neither, a session at least 24 hours old),
and the account records it."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.auth import password_limits, second_factor
from maity_hub.errors import ApiError
from maity_hub.notifications import mailer, preferences
from maity_hub.notifications.address import APPROVER_AGE
from maity_hub.ratelimit import Attempt
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_address_step_up import given, person
from tests.test_email_sign_in import setup
from tests.test_notification_address import S, mail_env, outbox_rows
from tests.test_password_changed import PUBLIC
from tests.test_password_changed import signed_in as ada_signed_in
from tests.test_two_factor import KEY, Clock, signed_in
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

PATHS = ("sign_in_link", "password_reset")
RECORD = "mail_path_enabled"
TITLES = {
    "sign_in_link": "Sign-in link by mail turned back on: ",
    "password_reset": "Password reset by mail turned back on: ",
}


def switch(human: flow.Human, key: str, value: bool) -> Any:
    return human.patch(S, {"email": {key: value}})


def stored(human: flow.Human, key: str) -> Any:
    return human.get(S).json()["email"][key]


def recorded(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.account_record)
                .where(t.account_record.c.type == RECORD)
                .order_by(t.account_record.c.n)
            ).all()
        )


def out_of_good_standing(engine: Engine, human: flow.Human) -> None:
    """The human's session as a sign-in by mail link leaves it: not by password, not
    confirmed from another session, no authenticator code at its sign-in (§2.6.5)."""
    with engine.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.human_id == human.id)
            .values(method="email_link", confirmed_at=None, second_factor=None)
        )


def plain(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """A human signed in by password who has no second factor."""
    return signed_in(make_client, migrated, secret_key=KEY, mail=mail_env().mail)


@pytest.mark.parametrize("key", PATHS)
def test_turning_a_mail_path_back_on_needs_a_session_in_good_standing(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    human = plain(make_client, migrated)
    assert switch(human, key, False).status_code == 200
    out_of_good_standing(migrated, human)
    refused = switch(human, key, True)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "forbidden"
    assert refused.json()["error"]["details"]["reason"] == "not_in_good_standing"
    assert stored(human, key) is False
    assert recorded(migrated) == []


@pytest.mark.parametrize("key", PATHS)
def test_turning_a_mail_path_back_on_needs_a_recent_factor_and_is_recorded(
    make_client: ClientFactory, migrated: Engine, moment: Clock, key: str  # noqa: F811
) -> None:
    human, secret = person(make_client, migrated, moment)  # enrolled, the factor long ago
    assert switch(human, key, False).status_code == 200  # off asks for nothing
    refused = switch(human, key, True)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert stored(human, key) is False
    assert recorded(migrated) == []
    given(human, secret, moment)
    on = switch(human, key, True)
    assert on.status_code == 200, on.text
    assert on.json()["email"][key] is True
    [record] = recorded(migrated)
    assert record.human_id == human.id
    assert record.data["path"] == key
    assert set(record.data) == {"path", "ip", "browser", "os"}
    # The human sees it: a security item in the bell.
    bell = human.get("/me/notifications").json()["items"]
    [item] = [i for i in bell if i["title"].startswith(TITLES[key])]
    assert item["kind"] == "security"


@pytest.mark.parametrize("key", PATHS)
def test_a_human_without_a_second_factor_turns_a_mail_path_back_on_with_the_password(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    """Nobody is asked for a factor they do not have (§2.8.4); a human with a password gives
    it in the same request instead, as for the address (§18.4). The record is still written."""
    human = plain(make_client, migrated)
    assert switch(human, key, False).status_code == 200  # off asks for nothing
    missing = human.patch(S, {"email": {key: True, "daily_at": "06:30"}})
    assert missing.status_code == 400, missing.text
    assert missing.json()["error"]["code"] == "invalid"
    assert missing.json()["error"]["details"]["fields"] == {"current_password": "required"}
    wrong = human.patch(S, {"email": {key: True}, "current_password": "not it at all"})
    assert wrong.status_code == 400, wrong.text
    assert wrong.json()["error"]["details"]["fields"] == {"current_password": "mismatch"}
    email = human.get(S).json()["email"]
    assert email[key] is False and email["daily_at"] == "08:00"  # nothing else changed
    assert recorded(migrated) == []
    on = human.patch(S, {"email": {key: True}, "current_password": factory.PASSWORD})
    assert on.status_code == 200, on.text
    assert stored(human, key) is True
    assert [r.data["path"] for r in recorded(migrated)] == [key]


@pytest.mark.parametrize("key", PATHS)
def test_a_human_with_a_second_factor_is_not_let_in_by_the_password_alone(
    make_client: ClientFactory, migrated: Engine, moment: Clock, key: str  # noqa: F811
) -> None:
    """The password does not stand in for an owed factor; the factor alone turns it back on
    (`test_turning_a_mail_path_back_on_needs_a_recent_factor_and_is_recorded`)."""
    human, _ = person(make_client, migrated, moment)  # enrolled, the factor long ago
    assert switch(human, key, False).status_code == 200
    refused = human.patch(S, {"email": {key: True}, "current_password": factory.PASSWORD})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert stored(human, key) is False
    assert recorded(migrated) == []


@pytest.mark.parametrize("key", PATHS)
def test_a_human_without_a_second_factor_turns_a_mail_path_off_without_the_password(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    human = plain(make_client, migrated)
    off = switch(human, key, False)
    assert off.status_code == 200, off.text
    assert off.json()["email"][key] is False
    assert recorded(migrated) == []


@pytest.mark.parametrize("key", PATHS)
def test_the_proof_is_chosen_once_per_request(
    make_client: ClientFactory,
    migrated: Engine,
    moment: Clock,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    """Whether the human is asked for a factor is read once: a request that was told the
    factor applies needs it fresh, even when a later reading would say it no longer does."""
    human, _ = person(make_client, migrated, moment)  # enrolled, the factor long ago
    assert switch(human, key, False).status_code == 200
    readings: list[bool] = []

    def asks_once(*_args: Any, **_kwargs: Any) -> bool:
        readings.append(not readings)
        return readings[-1]  # True the first time, False after

    real = second_factor.asks
    monkeypatch.setattr(second_factor, "asks", asks_once)
    refused = switch(human, key, True)
    monkeypatch.setattr(second_factor, "asks", real)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert readings == [True]
    assert stored(human, key) is False
    assert recorded(migrated) == []


def test_both_mail_paths_turned_back_on_in_one_call_are_recorded_each(
    make_client: ClientFactory, migrated: Engine
) -> None:
    human = plain(make_client, migrated)
    off = human.patch(S, {"email": {"sign_in_link": False, "password_reset": False}})
    assert off.status_code == 200, off.text
    on = human.patch(
        S,
        {
            "email": {"sign_in_link": True, "password_reset": True},
            "current_password": factory.PASSWORD,
        },
    )
    assert on.status_code == 200, on.text
    assert sorted(r.data["path"] for r in recorded(migrated)) == ["password_reset", "sign_in_link"]


@pytest.mark.parametrize("key", PATHS)
def test_turning_a_mail_path_off_is_free_and_writes_no_record(
    make_client: ClientFactory, migrated: Engine, moment: Clock, key: str  # noqa: F811
) -> None:
    human, _ = person(make_client, migrated, moment)  # enrolled, the factor long ago
    out_of_good_standing(migrated, human)
    off = switch(human, key, False)
    assert off.status_code == 200, off.text
    assert off.json()["email"][key] is False
    assert recorded(migrated) == []


@pytest.mark.parametrize("key", PATHS)
def test_a_mail_path_sent_as_it_already_is_asks_for_nothing(
    make_client: ClientFactory, migrated: Engine, moment: Clock, key: str  # noqa: F811
) -> None:
    human, _ = person(make_client, migrated, moment)  # enrolled, the factor long ago
    out_of_good_standing(migrated, human)
    assert switch(human, key, True).status_code == 200  # on by default, sent on
    assert stored(human, key) is True
    assert switch(human, key, False).status_code == 200
    assert switch(human, key, False).status_code == 200  # off, sent off
    assert recorded(migrated) == []


def test_turning_a_mail_path_back_on_queues_no_mail_of_its_own(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The record is an item in the bell; the mailer sends nothing for it, whatever it is set
    to send of the `security` kind (§18.4)."""
    anonymous, human_id = setup(make_client, migrated)  # a verified address, mail configured
    ada = ada_signed_in(make_client, anonymous, human_id)
    hub = anonymous.app.state.settings
    assert switch(ada, "password_reset", False).status_code == 200
    mailer.run(migrated, hub.mail, None, PUBLIC)  # what the sign-in itself may mail goes first
    before = len(outbox_rows(migrated))
    on = ada.patch(S, {"email": {"password_reset": True}, "current_password": factory.PASSWORD})
    assert on.status_code == 200, on.text
    assert [r.data["path"] for r in recorded(migrated)] == ["password_reset"]
    mailer.run(migrated, hub.mail, None, PUBLIC)
    assert len(outbox_rows(migrated)) == before
    bell = ada.get("/me/notifications").json()["items"]
    assert [i["kind"] for i in bell if i["title"].startswith(TITLES["password_reset"])] == [
        "security"
    ]


def test_the_account_export_carries_the_record_of_a_mail_path_turned_back_on(
    make_client: ClientFactory, migrated: Engine
) -> None:
    human = plain(make_client, migrated)
    assert switch(human, "sign_in_link", False).status_code == 200
    on = human.patch(S, {"email": {"sign_in_link": True}, "current_password": factory.PASSWORD})
    assert on.status_code == 200, on.text
    export = human.get("/me/export")
    assert export.status_code == 200, export.text
    [shown] = [r for r in export.json()["account_records"] if r["type"] == RECORD]
    assert shown["data"]["path"] == "sign_in_link"
    assert set(shown["data"]) == {"path", "ip", "browser", "os"}


def test_a_mail_path_refused_for_an_owed_factor_changes_nothing_else_in_the_same_call(
    make_client: ClientFactory, migrated: Engine, moment: Clock  # noqa: F811
) -> None:
    human, _ = person(make_client, migrated, moment)  # enrolled, the factor long ago
    assert switch(human, "sign_in_link", False).status_code == 200
    refused = human.patch(S, {"email": {"sign_in_link": True, "daily_at": "06:30"}})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    email = human.get(S).json()["email"]
    assert email["sign_in_link"] is False and email["daily_at"] == "08:00"
    assert recorded(migrated) == []


def test_a_refused_mail_path_changes_nothing_else_in_the_same_call(
    make_client: ClientFactory, migrated: Engine
) -> None:
    human = plain(make_client, migrated)
    assert switch(human, "sign_in_link", False).status_code == 200
    out_of_good_standing(migrated, human)
    refused = human.patch(S, {"email": {"sign_in_link": True, "daily_at": "06:30"}})
    assert refused.status_code == 403, refused.text
    email = human.get(S).json()["email"]
    assert email["sign_in_link"] is False and email["daily_at"] == "08:00"


# --- a human with neither a password nor a second factor ------------------------------
# No account has no password yet (the accounts design adds them); the rule is there for when
# one does, and is driven here directly, as `test_notification_address` drives the address's.


def _without_password(conn: Connection, human: flow.Human) -> tuple[Any, Any]:
    """The human as one with neither a password nor a second factor, and their session, in
    good standing (signed in by password)."""
    session = conn.execute(
        select(t.human_session).where(t.human_session.c.human_id == human.id)
    ).one()
    bare = SimpleNamespace(
        id=human.id, handle="maintainer", password_hash=None, account_status="active"
    )
    return bare, session


def _patch(conn: Connection, bare: Any, session: Any, email: dict[str, Any]) -> int:
    hub = mail_env()
    return preferences.patch(
        conn,
        human=bare,
        session=session,
        body={"email": email},
        signing_key=hub.mail.signing_key,
        public_url="https://hub.example",
        mail_ready=True,
        password_attempt=lambda: Attempt(password_limits.ADDRESS_CHANGE, bare.id),
        step_up=lambda: None,
        keeps_factor=lambda: None,
        step_up_if_asked=lambda: False,
    )


@pytest.mark.parametrize("key", PATHS)
def test_without_password_or_factor_a_session_under_24_hours_is_refused(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    """The age the approval of a held address change needs (§18.4): refused, not held."""
    human = plain(make_client, migrated)
    with migrated.begin() as conn:
        bare, session = _without_password(conn, human)
        assert _patch(conn, bare, session, {key: False}) == 200
        young = session.created_at + APPROVER_AGE - timedelta(seconds=1)
        clock.set_source(lambda: young)
        with pytest.raises(ApiError) as refused:
            _patch(conn, bare, session, {key: True, "daily_at": "06:30"})
        assert (refused.value.status, refused.value.code) == (403, "forbidden")
        assert refused.value.details == {"reason": "session_too_new"}
        email = preferences.view(conn, human.id, True)["email"]
        assert email[key] is False and email["daily_at"] == "08:00"
        assert "address_change" not in email  # nothing is held
    assert recorded(migrated) == []


@pytest.mark.parametrize("key", PATHS)
def test_without_password_or_factor_a_session_of_24_hours_turns_it_back_on(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    human = plain(make_client, migrated)
    with migrated.begin() as conn:
        bare, session = _without_password(conn, human)
        assert _patch(conn, bare, session, {key: False}) == 200
        old = session.created_at + APPROVER_AGE
        clock.set_source(lambda: old)
        assert _patch(conn, bare, session, {key: True}) == 200
        assert preferences.view(conn, human.id, True)["email"][key] is True
    assert [r.data["path"] for r in recorded(migrated)] == [key]


@pytest.mark.parametrize("key", PATHS)
def test_without_password_or_factor_a_young_session_turns_it_off(
    make_client: ClientFactory, migrated: Engine, key: str
) -> None:
    human = plain(make_client, migrated)
    with migrated.begin() as conn:
        bare, session = _without_password(conn, human)
        assert _patch(conn, bare, session, {key: False}) == 200
        assert preferences.view(conn, human.id, True)["email"][key] is False
    assert recorded(migrated) == []
