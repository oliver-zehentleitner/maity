"""A forgotten password and the sign-in link by mail reach an account that waits for approval
(docs/api.md §2.7.5, §2.6.3, §2.10): the mail goes out, the way in gives the restricted pending
session and never good standing, and a disabled account gets neither."""

from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import moderation
from maity_hub import tables as t
from maity_hub.auth import email_links, password_resets
from maity_hub.routes import email_sign_in, password_reset
from tests import factory
from tests.conftest import ClientFactory
from tests.test_email_sign_in import setup

ADDRESS = "ada@example.com"
NEW = "a brand new long password"
LINK = "/api/v1/auth/email-link"
CODE = "/api/v1/auth/email-code"
RESET = "/api/v1/auth/password-reset"


@pytest.fixture(autouse=True)
def limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email_sign_in, "LIMITS", email_links.RequestLimits())
    monkeypatch.setattr(password_reset, "LIMITS", password_resets.RequestLimits())


def active(make_client: ClientFactory, engine: Engine) -> tuple[Any, str]:
    """An account with a verified address and a password, on an instance whose first human is
    somebody else."""
    factory.human(engine, "root")
    return setup(make_client, engine)


def wait(engine: Engine, human: str) -> None:
    """The account as one that waits for approval."""
    with engine.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == human).values(account_status="pending"))


def waiting(make_client: ClientFactory, engine: Engine) -> tuple[Any, str]:
    client, human = active(make_client, engine)
    wait(engine, human)
    return client, human


def disable(engine: Engine, human: str, how: str) -> None:
    with engine.begin() as conn:
        if how == "suspended":
            moderation.suspend(conn, human, "rpt-000000000000")
        else:
            conn.execute(
                update(t.human).where(t.human.c.id == human).values(account_status="disabled")
            )


def mails(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.mail_outbox)
                .where(t.mail_outbox.c.kind == kind)
                .order_by(t.mail_outbox.c.id)
            ).all()
        )


def sign_in_mail(engine: Engine) -> tuple[str, str]:
    row = mails(engine, "sign_in")[-1]
    token = re.search(r"/mail/sign-in/(\S+)", row.body)
    code = re.search(r"(?<![\w-])(\d{6})(?![\w-])", row.body)
    assert token and code
    return "/mail/sign-in/" + token[1], code[1]


def reset_token(engine: Engine) -> str:
    found = re.search(r"/sign-in/reset#(\S+)", mails(engine, "password_reset")[-1].body)
    assert found
    return found.group(1)


def ask_link(client: Any) -> Any:
    return client.post(
        LINK,
        json={"address": ADDRESS},
        headers={"x-csrf-token": client.cookies.get("maity_csrf", "")},
    )


def redeem(client: Any, engine: Engine, how: str) -> None:
    url, code = sign_in_mail(engine)
    if how == "code":
        answer = client.post(
            CODE,
            json={"code": code},
            headers={"x-csrf-token": client.cookies.get("maity_csrf", "")},
        )
        assert answer.status_code == 200, answer.text
        return
    assert client.get(url).status_code == 200
    done = client.post(
        url,
        data={"form": client.cookies.get("maity_form")},
        headers={"sec-fetch-site": "same-origin"},
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text


def still_pending(client: Any, method: str) -> None:
    """`GET /me` shows an account that waits, and the one session is not in good standing."""
    me = client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    assert me.json()["member"]["account_status"] == "pending"
    listed = client.get("/api/v1/auth/sessions")
    assert listed.status_code == 200, listed.text
    assert [(s["method"], s["good_standing"]) for s in listed.json()["items"]] == [(method, False)]


# --- the sign-in link by mail ------------------------------------------------------------


@pytest.mark.parametrize("how", ["link", "code"])
def test_a_pending_account_gets_the_sign_in_mail_and_the_restricted_session(
    make_client: ClientFactory, migrated: Engine, how: str
) -> None:
    client, _ = waiting(make_client, migrated)
    assert ask_link(client).status_code == 202
    assert len(mails(migrated, "sign_in")) == 1
    redeem(client, migrated, how)
    still_pending(client, "email_link" if how == "link" else "email_code")
    refused = client.get("/api/v1/projects")
    assert refused.status_code == 403
    assert refused.json()["error"]["details"] == {"reason": "account_pending"}


@pytest.mark.parametrize("how", ["suspended", "disabled"])
def test_a_disabled_account_gets_no_sign_in_mail_and_no_way_in(
    make_client: ClientFactory, migrated: Engine, how: str
) -> None:
    client, human = active(make_client, migrated)
    assert ask_link(client).status_code == 202
    url, code = sign_in_mail(migrated)
    assert client.get(url).status_code == 200  # the page, and with it the form's cookie
    form = client.cookies.get("maity_form")
    assert form
    wait(migrated, human)  # asked for before; now the account waits and is disabled
    disable(migrated, human, how)
    assert client.get(url).status_code == 404
    posted = client.post(
        url, data={"form": form}, headers={"sec-fetch-site": "same-origin"}, follow_redirects=False
    )
    assert posted.status_code == 404
    assert client.get("/api/v1/auth/session").status_code == 401  # nobody was signed in
    answer = client.post(
        CODE, json={"code": code}, headers={"x-csrf-token": client.cookies.get("maity_csrf", "")}
    )
    assert answer.status_code == 403
    assert ask_link(client).status_code == 202
    assert len(mails(migrated, "sign_in")) == 1  # the new request sent nothing


# --- the forgotten password --------------------------------------------------------------


def test_a_pending_account_gets_the_reset_mail_and_a_pending_session_after_it(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client, _ = waiting(make_client, migrated)
    assert client.post(RESET, json={"address": ADDRESS}).status_code == 202
    [row] = mails(migrated, "password_reset")
    assert row.recipient == ADDRESS
    checked = client.post(f"{RESET}/check", json={"token": reset_token(migrated)})
    assert checked.status_code == 200, checked.text
    done = client.post(f"{RESET}/complete", json={"token": reset_token(migrated), "new": NEW})
    assert done.status_code == 200, done.text
    assert "set-cookie" not in done.headers  # a reset signs nobody in (§2.10)
    signing_in = make_client()
    answer = signing_in.post("/api/v1/auth/login", json={"email": ADDRESS, "password": NEW})
    assert answer.status_code == 200, answer.text
    still_pending(signing_in, "password")
    old = make_client().post(
        "/api/v1/auth/login", json={"email": ADDRESS, "password": factory.PASSWORD}
    )
    assert old.status_code == 401  # the password before the reset is void


@pytest.mark.parametrize("how", ["suspended", "disabled"])
def test_a_disabled_account_gets_no_reset_mail_and_its_link_dies(
    make_client: ClientFactory, migrated: Engine, how: str
) -> None:
    client, human = active(make_client, migrated)
    assert client.post(RESET, json={"address": ADDRESS}).status_code == 202
    token = reset_token(migrated)
    wait(migrated, human)  # asked for before; now the account waits and is disabled
    disable(migrated, human, how)
    checked = client.post(f"{RESET}/check", json={"token": token})
    done = client.post(f"{RESET}/complete", json={"token": token, "new": NEW})
    assert (checked.status_code, done.status_code) == (403, 403)
    assert done.json()["error"]["code"] == "code_invalid"
    assert client.post(RESET, json={"address": ADDRESS}).status_code == 202
    assert len(mails(migrated, "password_reset")) == 1  # the new request sent nothing


@pytest.mark.parametrize("waits", [False, True])
def test_a_reset_link_asked_for_before_a_suspension_stays_dead_after_it_is_lifted(
    make_client: ClientFactory, migrated: Engine, waits: bool
) -> None:
    client, human = active(make_client, migrated)
    if waits:
        wait(migrated, human)
    assert client.post(RESET, json={"address": ADDRESS}).status_code == 202
    token = reset_token(migrated)
    disable(migrated, human, "suspended")
    with migrated.begin() as conn:
        assert moderation.unsuspend(conn, human)
    checked = client.post(f"{RESET}/check", json={"token": token})
    done = client.post(f"{RESET}/complete", json={"token": token, "new": NEW})
    assert (checked.status_code, done.status_code) == (403, 403)
    assert done.json()["error"]["code"] == "code_invalid"
    assert client.post(RESET, json={"address": ADDRESS}).status_code == 202
    fresh = reset_token(migrated)  # a link asked for after the suspension works
    assert client.post(f"{RESET}/check", json={"token": fresh}).status_code == 200


# --- both together -----------------------------------------------------------------------


def test_after_the_mail_link_and_the_reset_the_account_still_waits_without_good_standing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client, human = waiting(make_client, migrated)
    assert ask_link(client).status_code == 202
    redeem(client, migrated, "link")
    by_mail = client
    hub = client.app.state.settings
    anonymous = make_client(mail=hub.mail, secret_key=hub.secret_key)  # no session asks a reset
    assert anonymous.post(RESET, json={"address": ADDRESS}).status_code == 202
    done = anonymous.post(f"{RESET}/complete", json={"token": reset_token(migrated), "new": NEW})
    assert done.status_code == 200, done.text
    assert by_mail.get("/api/v1/me").status_code == 401  # the reset ended the mail session
    by_password = make_client()
    assert (
        by_password.post("/api/v1/auth/login", json={"email": ADDRESS, "password": NEW}).status_code
        == 200
    )
    still_pending(by_password, "password")
    with migrated.connect() as conn:
        status = conn.execute(
            select(t.human.c.account_status).where(t.human.c.id == human)
        ).scalar()
    assert status == "pending"
