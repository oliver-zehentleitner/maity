"""docs/api.md §2.11.3, §2.11.4 and §2.8.8: an unconfirmed account under `second_factor: email`.
Its mail factor goes to the unconfirmed address, checked at the moment of sending; the verify
that succeeds also confirms the address; a `via: email` second-factor session of such an account
reaches the way out of "another address" with the password in the body.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import clock, instance_settings, registration_accounts
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_oauth_sign_in import GitHub
from tests.test_oauth_signup import BODY, SIGNUP, arrive, browser_of, hub, outbox, verified
from tests.test_oauth_signup import github as github  # noqa: F401  (the fake GitHub)
from tests.test_oauth_signup import maintainer as maintainer  # noqa: F401
from tests.test_registration import PASSWORD
from tests.test_registration import _fresh as _limits  # noqa: F401  (autouse: fresh limiters)
from tests.test_unconfirmed import ADDRESS, CONFIRM, account, mailed

FACTOR_LINK = "/sign-in/second-factor/email#"
VERIFY = "/auth/second-factor/verify"
RESEND = "/auth/second-factor/email"


def by_mail(engine: Engine) -> None:
    with engine.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", "email", None)


def factor_code(engine: Engine, to: str = ADDRESS) -> str:
    body = mailed(engine, to)[-1].body
    assert FACTOR_LINK in body, body
    found = re.search(r"\b(\d{6})\b", body)
    assert found, body
    return found.group(1)


def signed_up(make_client: ClientFactory, engine: Engine, github: GitHub) -> flow.Human:
    """A sign-up under `open` and `email`: the second-factor session it ends in."""
    by_mail(engine)
    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    answer = browser.post(SIGNUP, json=BODY)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"second_factor": "required", "via": "email", "expires_in": 900}
    session = browser.get("/api/v1/auth/session").json()
    human_id = account_id(engine)
    return flow.Human(browser, session["csrf_token"], human_id, "adalove")


def account_id(engine: Engine) -> str:
    with engine.begin() as conn:
        return str(conn.execute(select(t.human.c.id).where(t.human.c.handle == "adalove")).one()[0])


def session_of(human: flow.Human) -> dict[str, Any]:
    return dict(human.client.get("/api/v1/auth/session").json())


def records(engine: Engine, human_id: str) -> list[str]:
    with engine.begin() as conn:
        return list(
            conn.execute(
                select(t.account_record.c.type).where(t.account_record.c.human_id == human_id)
            ).scalars()
        )


# --- the sign-up and its mail factor -----------------------------------------------------------


def test_the_sign_up_ends_in_the_mail_factor_to_the_unconfirmed_address(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Under `email` the account is made, its session owes the mail factor, and only that mail
    goes out, to the unconfirmed address, with no confirmation mail it could not use. Guard: the
    unconfirmed account in `second_factor.must_enrol` (without it the account falls under
    "never had one" and enrols on the first factor alone)."""
    ada = signed_up(make_client, migrated, github)
    shown = session_of(ada)
    assert (shown["second_factor"], shown["via"], shown["mail"]) == ("required", "email", "sent")
    assert shown["address_hint"] == "a***@example.org"
    assert shown["unconfirmed"]["address_taken"] is False and "member" not in shown
    [mail] = mailed(migrated, ADDRESS)
    assert FACTOR_LINK in mail.body and "/account/confirm-address#" not in mail.body


def test_the_verify_confirms_the_address(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The mail factor's verify completes the sign-in and confirms the address in the same
    transaction. Guard: `unconfirmed.confirm_by_factor` in `second_factor.verify` (without it
    the sign-in completes and the address stays unconfirmed)."""
    ada = signed_up(make_client, migrated, github)
    answer = ada.post(VERIFY, {"email_code": factor_code(migrated)})
    assert answer.status_code == 200, answer.text
    assert account(migrated, ada.id) is None
    with migrated.begin() as conn:
        settings = conn.execute(
            select(t.notification_settings).where(t.notification_settings.c.human_id == ada.id)
        ).one()
    assert (settings.address_status, settings.address) == ("verified", ADDRESS)
    assert "address_confirmed" in records(migrated, ada.id)


def test_a_verify_that_loses_the_claim_is_address_taken(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Another account holds the address as verified by the time of the verify: `409
    address_taken`, and the session stays a second-factor session. Guard: the claim in
    `unconfirmed.confirm_by_factor`, its holder check and the unique constraint behind it (each
    alone suffices; without the call the sign-in completes and the address stays unconfirmed)."""
    ada = signed_up(make_client, migrated, github)
    code = factor_code(migrated)
    verified(migrated, factory.human(migrated, "bob"), ADDRESS)  # as a claim that voided nothing
    answer = ada.post(VERIFY, {"email_code": code})
    assert answer.status_code == 409, answer.text
    assert answer.json()["error"]["details"]["reason"] == "address_taken"
    assert session_of(ada)["second_factor"] == "required"
    assert account(migrated, ada.id) is not None


def test_a_blocked_address_is_not_confirmed_by_the_factor(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A code mailed before the block began confirms nothing: it is refused as a wrong code.
    Guard: `blocked_for_factor` in `second_factor.verify`."""
    ada = signed_up(make_client, migrated, github)
    code = factor_code(migrated)
    with migrated.begin() as conn:
        registration_accounts.block(conn, ADDRESS, clock.now() + timedelta(days=30))
    answer = ada.post(VERIFY, {"email_code": code})
    assert answer.status_code == 403 and answer.json()["error"]["code"] == "code_invalid"
    assert account(migrated, ada.id) is not None


@pytest.mark.parametrize("why", ["blocked", "taken"])
def test_a_resend_to_a_blocked_or_taken_address_answers_alike_and_sends_nothing(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str, why: str
) -> None:
    """The check at the moment of sending (§2.11.4): the resend answers `200 {"mail": "sent"}`
    and the session reads `mail: sent`, but no mail goes out and no code exists that could
    match. Guard: `mail_factor._target`'s held-back address (without it a code is mailed)."""
    ada = signed_up(make_client, migrated, github)
    old = factor_code(migrated)
    with migrated.begin() as conn:
        if why == "blocked":
            registration_accounts.block(conn, ADDRESS, clock.now() + timedelta(days=30))
    if why == "taken":
        verified(migrated, factory.human(migrated, "bob"), ADDRESS)
    before = len(outbox(migrated))
    answer = ada.post(RESEND, {})
    assert (answer.status_code, answer.json()) == (200, {"mail": "sent"})
    assert session_of(ada)["mail"] == "sent"
    assert len(outbox(migrated)) == before  # no mail, not even the existing-account note
    refused = ada.post(VERIFY, {"email_code": old})
    assert refused.json()["error"]["code"] == "code_invalid"


def test_a_sign_in_after_address_taken_sends_nothing(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """After an `address_taken`, a provider sign-in makes the second-factor session and sends no
    mail; `GET /auth/session` says `unavailable`, no hint, and `address_taken: true`; the resend
    is `409 address_unverified`, and no `second_factor_failed` record is written."""
    ada = signed_up(make_client, migrated, github)
    with migrated.begin() as conn:
        conn.execute(
            t.unconfirmed_account.update().values(
                address=None, address_normalized=None, address_taken=True
            )
        )
    before = len(outbox(migrated))
    browser = browser_of(make_client, hub("open"))
    answer = arrive(browser, github)
    assert answer.status_code == 303 and answer.headers["location"] == "/sign-in/second-factor"
    again = flow.Human(browser, browser.get("/api/v1/auth/session").json()["csrf_token"], ada.id)
    shown = session_of(again)
    assert shown["mail"] == "unavailable" and "address_hint" not in shown
    assert shown["unconfirmed"]["address_taken"] is True
    resend = again.post(RESEND, {})
    assert resend.status_code == 409 and resend.json()["error"]["code"] == "address_unverified"
    assert len(outbox(migrated)) == before
    assert "second_factor_failed" not in records(migrated, ada.id)


# --- the way out of a second-factor session (§2.11.4) -----------------------------------------


def test_the_second_factor_session_replaces_the_address_with_the_password(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A `via: email` second-factor session of an unconfirmed account replaces its address with
    the password in the body; the new address gets the session's mail factor anew, the earlier
    code void, and its verify confirms the new address. Guard: `second_factor._way_out` in the
    gate (without it the call is `second_factor_required`)."""
    ada = signed_up(make_client, migrated, github)
    old = factor_code(migrated)
    wanted = "ada.new@example.org"
    missing = ada.post(CONFIRM, {"password": PASSWORD})
    assert missing.json()["error"]["details"]["fields"]["address"] == "required"
    wrong = ada.post(CONFIRM, {"address": wanted, "password": "not-the-password-1"})
    assert wrong.status_code == 400
    assert wrong.json()["error"]["details"]["fields"]["password"] == "mismatch"
    answer = ada.post(CONFIRM, {"address": wanted, "password": PASSWORD})
    assert answer.status_code == 202, answer.text
    assert answer.json()["address_confirmation"]["address"] == wanted
    assert session_of(ada)["address_hint"] == "a***@example.org"
    assert ada.post(VERIFY, {"email_code": old}).json()["error"]["code"] == "code_invalid"
    done = ada.post(VERIFY, {"email_code": factor_code(migrated, wanted)})
    assert done.status_code == 200, done.text
    with migrated.begin() as conn:
        settings = conn.execute(
            select(t.notification_settings).where(t.notification_settings.c.human_id == ada.id)
        ).one()
    assert (settings.address_status, settings.address) == ("verified", wanted)


def test_a_confirmed_account_s_second_factor_session_has_no_way_out(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Only an unconfirmed account's `via: email` session reaches it: a confirmed account's
    second-factor session is `second_factor_required` there."""
    settings = hub("open")
    bob = factory.human(migrated, "bob")
    verified(migrated, bob, "bob@example.org")
    by_mail(migrated)
    client = make_client(mail=settings.mail, registration=settings.registration)
    factory.login(client, bob, engine=migrated)
    held = flow.Human(client, client.get("/api/v1/auth/session").json()["csrf_token"], bob)
    assert session_of(held)["second_factor"] == "required"
    answer = held.post(CONFIRM, {"address": "x@example.org", "password": PASSWORD})
    assert answer.json()["error"]["details"]["reason"] == "second_factor_required"
