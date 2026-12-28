"""docs/api.md §2.11.3 `open` and §2.11.4, the sign-up with GitHub or GitLab: the account made at
once and unconfirmed, what waits for its address, its confirmation, and what voids its address.
A fresh instance offers none of it: registration is `closed` and every provider off.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts
from sqlalchemy import Engine, delete, func, insert, select

from maity_hub import (
    clock,
    deps,
    instance_settings,
    registration,
    registration_accounts,
    unconfirmed,
)
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.config import Settings
from maity_hub.ids import new_id
from maity_hub.mail import address as mail_addresses
from maity_hub.notifications import address as account_addresses
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_oauth_sign_in import GITHUB_CLIENT, GITLAB_CLIENT, GitHub
from tests.test_oauth_signup import (
    BODY,
    SIGNUP,
    arrive,
    browser_of,
    drafts,
    hub,
    outbox,
    signup_cleared,
    verified,
)
from tests.test_oauth_signup import github as github  # noqa: F401  (the fake GitHub)
from tests.test_oauth_signup import maintainer as maintainer  # noqa: F401
from tests.test_outside_reads import _app_routes
from tests.test_registration import MAIL, SIGNING
from tests.test_registration import _fresh as _limits  # noqa: F401  (autouse: fresh limiters)

ADDRESS = "ada@example.org"  # what the fake GitHub reports
CONFIRM = "/me/address-confirmation"


def signed_up(make_client: ClientFactory, github: GitHub, **env: str) -> flow.Human:
    """A browser that signed up under `open`: its session, as the dashboard holds it."""
    browser = browser_of(make_client, hub("open", **env))
    assert arrive(browser, github).status_code == 303
    answer = browser.post(SIGNUP, json=BODY)
    assert answer.status_code == 200, answer.text
    session = browser.get("/api/v1/auth/session").json()
    return flow.Human(
        browser, session.get("csrf_token", ""), answer.json()["member"]["id"], "adalove"
    )


def mail_human(make_client: ClientFactory, engine: Engine, handle: str) -> flow.Human:
    """`flow.human` on an instance with mail, as the confirmation needs it."""
    settings = hub("open")
    human_id = factory.human(engine, handle)
    client = make_client(mail=settings.mail, registration=settings.registration)
    assert factory.login(client, human_id, engine=engine).status_code == 200
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return flow.Human(client, csrf, human_id, handle)


def account(engine: Engine, human_id: str) -> Any:
    with engine.begin() as conn:
        return conn.execute(
            select(t.unconfirmed_account).where(t.unconfirmed_account.c.human_id == human_id)
        ).first()


def mark_unconfirmed(engine: Engine, human_id: str, address: str = ADDRESS) -> None:
    """The account made unconfirmed, as the `open` path leaves it, without the path."""
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.unconfirmed_account).values(
                human_id=human_id,
                provider="github",
                address=address,
                address_normalized=address,
                created_at=now,
                deadline=now + unconfirmed.LIFETIME,
                updated_at=now,
            )
        )


def mailed(engine: Engine, to: str) -> list[Any]:
    return [m for m in outbox(engine) if m.recipient == to]


def code_and_token(engine: Engine, to: str = ADDRESS) -> tuple[str, str]:
    body = mailed(engine, to)[-1].body
    code = re.search(r"\b(\d{6})\b", body)
    token = re.search(r"/account/confirm-address#(\S+)", body)
    assert code and token, body
    return code.group(1), token.group(1)


def refused(answer: Any) -> bool:
    return bool(
        answer.status_code == 403
        and answer.json()["error"]["details"].get("reason") == "address_unconfirmed"
    )


# --- the defaults ------------------------------------------------------------------------------


def test_a_fresh_instance_offers_no_open_provider_sign_up(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Nothing turns the `open` sign-up on by default (the lead's ruling, seq 329678): it is the
    operator's choice at release. With mail and both provider clients set up but nothing else
    chosen, no provider is offered; with a provider switched on, registration is still `closed`,
    so a sign-up mails at most and makes no account. Guard: the defaults `registration.DEFAULTS`
    (`closed`) and the providers' `False` in `sign_in_settings`."""
    fresh = Settings.from_env({"MAITY_DATABASE_URL": "sqlite://"})
    assert (fresh.sign_in_github, fresh.sign_in_gitlab) == (None, None)
    assert fresh.registration.value("mode") is None  # nothing from the environment
    assert registration.DEFAULTS["mode"] == "closed"
    mailing = Settings.from_env(
        {"MAITY_DATABASE_URL": "sqlite://", "MAITY_MAIL_SIGNING_KEY": SIGNING, **MAIL}
    )
    clients = {"sign_in_github_client": GITHUB_CLIENT, "sign_in_gitlab_client": GITLAB_CLIENT}
    plain = make_client(mail=mailing.mail, registration=mailing.registration, **clients)
    assert plain.get("/api/v1/auth/methods").json()["providers"] == []
    refused_start = plain.post(
        "/api/v1/auth/oauth/github/start", json={}, headers={"sec-fetch-site": "same-origin"}
    )
    assert refused_start.json()["error"]["details"]["reason"] == "method_disabled"
    switched = make_client(
        mail=mailing.mail, registration=mailing.registration, **clients, sign_in_github=True
    )
    assert arrive(switched, github).status_code == 303  # step 4 under `closed`: the mail path
    answer = switched.post(SIGNUP, json=BODY)
    assert answer.status_code == 202, answer.text
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).all() == []
        assert conn.execute(select(t.unconfirmed_account)).all() == []


# --- the open path (§2.11.3) -------------------------------------------------------------------


def test_open_makes_the_account_at_once_unconfirmed(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    row = account(migrated, ada.id)
    assert row.address == ADDRESS and row.provider == "github" and not row.address_taken
    assert row.deadline - row.created_at == timedelta(days=7)
    with migrated.begin() as conn:
        human = conn.execute(select(t.human).where(t.human.c.id == ada.id)).one()
        assert (human.public_profile, human.public_presence) == (False, False)
        assert human.account_status == "active"
        linked = conn.execute(
            select(t.sign_in_identity).where(t.sign_in_identity.c.human_id == ada.id)
        ).one()
        assert (linked.provider, linked.provider_user_id) == ("github", "4242")
        settings = conn.execute(
            select(t.notification_settings).where(t.notification_settings.c.human_id == ada.id)
        ).one()
        assert (settings.address_status, settings.pending_address, settings.address_normalized) == (
            "pending",
            ADDRESS,
            None,
        )
        session = conn.execute(
            select(t.human_session).where(t.human_session.c.human_id == ada.id)
        ).one()
        assert session.method == "provider"
        assert not sessions.good_standing(session, account_status="active")  # §2.11.3
        assert conn.execute(select(func.count()).select_from(t.account_made)).scalar_one() >= 1
    [mail] = mailed(migrated, ADDRESS)
    assert mail.subject == "[Maity] Confirm your address"
    assert re.search(r"/account/confirm-address#", mail.body) and re.search(r"\b\d{6}\b", mail.body)
    assert drafts(migrated)[0].used_at is not None


def test_me_and_the_session_show_the_unconfirmed_address(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    row = account(migrated, ada.id)
    shown = ada.get("/me").json()["member"]["address_confirmation"]
    assert shown == {"address": ADDRESS, "deadline": clock.rfc3339(row.deadline)}
    assert ada.get("/auth/session").json()["unconfirmed"] == {
        "deadline": clock.rfc3339(row.deadline),
        "address_taken": False,
    }


def test_a_confirmed_account_shows_no_confirmation(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    assert owner.get("/me").json()["member"]["address_confirmation"] is None
    assert "unconfirmed" not in owner.get("/auth/session").json()


def test_open_refuses_a_taken_handle_and_keeps_the_draft(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    factory.human(migrated, "adalove")
    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    answer = browser.post(SIGNUP, json=BODY)
    assert (
        answer.status_code == 400
        and answer.json()["error"]["details"]["fields"]["handle"] == "taken"
    )
    assert drafts(migrated)[0].used_at is None
    again = browser.post(SIGNUP, json={**BODY, "handle": "adalove2"})
    assert again.status_code == 200, again.text


def test_open_loses_to_an_address_verified_meanwhile(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """The address verified on an account between the callback and the `POST`: `409
    address_has_account`, nothing made, the draft used. Guard: `has_verified_address` in
    `oauth._made`, under the address's lock (without it the account is made on another's
    verified address)."""
    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    verified(migrated, factory.human(migrated, "ada"), ADDRESS)
    answer = browser.post(SIGNUP, json=BODY)
    assert (
        answer.status_code == 409
        and answer.json()["error"]["details"]["reason"] == "address_has_account"
    )
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).first() is None
    assert drafts(migrated)[0].used_at is not None
    assert browser.post(SIGNUP, json=BODY).status_code == 404


def test_open_loses_to_an_identity_linked_meanwhile(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    from tests.test_oauth_sign_in import link

    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    link(migrated, factory.human(migrated, "ada"), "github", "4242")
    answer = browser.post(SIGNUP, json=BODY)
    assert answer.status_code == 404
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).first() is None


def _held_back(answer: Any, migrated: Engine) -> None:
    """The `allowlist` page's answer (§2.11.3), and nothing made or sent: no human with the
    handle, no unconfirmed account, no mail, no session; the draft used, its cookie cleared."""
    assert (answer.status_code, answer.json()) == (202, {"expires_in": 86400}), answer.text
    assert signup_cleared(answer)
    assert "maity_session" not in answer.cookies
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).first() is None
        assert conn.execute(select(t.unconfirmed_account)).first() is None
        assert conn.execute(select(t.sign_in_identity)).first() is None
        assert conn.execute(select(t.account_made)).first() is None
    assert mailed(migrated, ADDRESS) == []
    assert drafts(migrated)[0].used_at is not None


def test_open_holds_a_blocked_address_back(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A blocked address (§16.4) gets the `allowlist` page's `202` under `open` too, and no
    account. Guard: `registration_accounts.held_back` in `oauth._open_signup` (without it the
    account is made)."""
    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    with migrated.begin() as conn:
        registration_accounts.block(conn, ADDRESS, clock.now() + timedelta(days=1))
    _held_back(browser.post(SIGNUP, json=BODY), migrated)


def test_open_makes_no_account_before_the_operator_s(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """With no human yet, the first account would be the instance admin (§16): the `open`
    path makes none, as a registration's completion makes none. Guard: as above."""
    browser = browser_of(make_client, hub("open"))
    assert arrive(browser, github).status_code == 303
    _held_back(browser.post(SIGNUP, json=BODY), migrated)
    with migrated.begin() as conn:
        assert conn.execute(select(t.human)).first() is None


def test_the_hour_s_budget_counts_accounts_made(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Over `max_new_accounts_per_hour` the `POST` is `429 new_accounts_per_hour` and the draft
    stays; an account made in the hour and deleted since (no human row is left of it here)
    still takes its place. Guard: `account_made`, counted by `_registered_last_hour` (counting
    the humans registered in the hour instead, the deleted account frees its place)."""
    with migrated.begin() as conn:
        conn.execute(insert(t.account_made).values(made_at=clock.now()))
        conn.execute(  # no human left registered in the hour: the one made is deleted
            t.human.update().values(registered_at=clock.now() - timedelta(hours=2))
        )
    browser = browser_of(make_client, hub("open", MAITY_REGISTRATION_MAX_NEW_PER_HOUR="1"))
    assert arrive(browser, github).status_code == 303
    answer = browser.post(SIGNUP, json=BODY)
    assert (
        answer.status_code == 429
        and answer.json()["error"]["details"]["reason"] == "new_accounts_per_hour"
    )
    assert drafts(migrated)[0].used_at is None


def test_the_count_forgets_only_what_the_hour_no_longer_reads(migrated: Engine) -> None:
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(insert(t.account_made).values(made_at=now - timedelta(hours=3)))
        conn.execute(insert(t.account_made).values(made_at=now - timedelta(minutes=90)))
        registration_accounts.count_made(conn, now)
        assert registration_accounts._registered_last_hour(conn, now) == 1
        registration_accounts.forget_made(conn)
        left = conn.execute(select(func.count()).select_from(t.account_made)).scalar_one()
    assert left == 2


# --- confirming (§2.11.4) ----------------------------------------------------------------------


def test_the_code_confirms_from_the_account_s_own_session(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    code, _ = code_and_token(migrated)
    answer = ada.post(f"{CONFIRM}/confirm", {"code": code})
    assert answer.status_code == 200, answer.text
    assert answer.json()["member"]["address_confirmation"] is None
    assert account(migrated, ada.id) is None
    with migrated.begin() as conn:
        settings = conn.execute(
            select(t.notification_settings).where(t.notification_settings.c.human_id == ada.id)
        ).one()
        assert (settings.address_status, settings.address) == ("verified", ADDRESS)
        types = (
            conn.execute(
                select(t.account_record.c.type).where(t.account_record.c.human_id == ada.id)
            )
            .scalars()
            .all()
        )
        assert "address_confirmed" in types
        session = conn.execute(
            select(t.human_session).where(t.human_session.c.human_id == ada.id)
        ).one()
        assert not sessions.good_standing(session, account_status="active")  # none gains standing
    assert (
        ada.post(f"{CONFIRM}/confirm", {"code": code}).json()["error"]["details"]["reason"]
        == "address_confirmed"
    )
    assert ada.post(CONFIRM, {}).json()["error"]["details"]["reason"] == "address_confirmed"


def test_the_token_confirms_and_another_account_s_token_is_not_found(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A token works only in a browser signed in to its account, even one whose own link
    has the same nonce and address. Guard: the `h` check in `unconfirmed.confirm` (without it,
    the link confirms the address onto that other account)."""
    ada = signed_up(make_client, github)
    _, token = code_and_token(migrated)
    other = mail_human(make_client, migrated, "bob")
    mark_unconfirmed(migrated, other.id, ADDRESS)
    mine = account(migrated, ada.id)
    with migrated.begin() as conn:
        conn.execute(
            t.unconfirmed_account.update()
            .where(t.unconfirmed_account.c.human_id == other.id)
            .values(link_nonce=mine.link_nonce, link_expires_at=mine.link_expires_at)
        )
    assert other.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 404
    assert account(migrated, other.id) is not None
    assert ada.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 200


def test_a_code_after_the_address_was_taken_meanwhile_is_not_found(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The address taken by another account between the first read and the lock leaves the
    account no address: a code is `not_found`, as after the claim (§2.11.4), not a wrong code
    that counts. Guard: the reread under the lock in `unconfirmed.confirm` checks for no address
    before it compares (without it, `400` and a counted wrong code)."""
    ada = signed_up(make_client, github)
    code, _ = code_and_token(migrated)
    locked = mail_addresses.lock

    def taken_meanwhile(conn: Any, *args: Any) -> Any:
        found = locked(conn, *args)
        conn.execute(  # what a claim of the address on another account leaves (`void_claimed`)
            t.unconfirmed_account.update()
            .where(t.unconfirmed_account.c.human_id == ada.id)
            .values(address=None, address_normalized=None, address_taken=True)
        )
        return found

    monkeypatch.setattr(mail_addresses, "lock", taken_meanwhile)  # the module `unconfirmed` uses
    answer = ada.post(f"{CONFIRM}/confirm", {"code": code})
    assert answer.status_code == 404, answer.text
    assert account(migrated, ada.id).wrong_codes == 0


def test_five_wrong_codes_void_the_link(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Guard: `unconfirmed._wrong`, counted after the refusal's commit (without it, a code is
    guessed in a million tries)."""
    ada = signed_up(make_client, github)
    code, token = code_and_token(migrated)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(unconfirmed.WRONG_CODES):
        answer = ada.post(f"{CONFIRM}/confirm", {"code": wrong})
        assert (
            answer.status_code == 400
            and answer.json()["error"]["details"]["fields"]["code"] == "mismatch"
        )
    assert ada.post(f"{CONFIRM}/confirm", {"code": code}).status_code == 400
    assert ada.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 404
    assert account(migrated, ada.id) is not None


def test_confirming_has_a_limit_per_source_address_of_its_own(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """§2.11.7: 10 per minute per source address, every attempt (a token that does not work
    counts too, which no link's count of wrong codes does), in a bucket of its own: the login's
    stays unspent. Guard: `CONFIRMS_BY_ADDRESS` in `routes.me.confirm_address`."""
    ada = signed_up(make_client, github)
    answers = [ada.post(f"{CONFIRM}/confirm", {"token": "x"}).status_code for _ in range(11)]
    assert answers[:10] == [404] * 10 and answers[10] == 429, answers
    assert account(migrated, ada.id).wrong_codes == 0
    login = ada.post("/auth/login", {"email": "x@example.org", "password": "wrong"})
    assert login.status_code != 429, login.text


def test_a_blocked_address_is_never_confirmed(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """A link and code issued before the block began confirm nothing. Guard: `_blocked` in
    `unconfirmed.confirm` (without it, a throwaway address replaced by a blocked one gets past
    the registration block)."""
    ada = signed_up(make_client, github)
    code, token = code_and_token(migrated)
    with migrated.begin() as conn:
        registration_accounts.block(conn, ADDRESS, clock.now() + timedelta(days=30))
    assert ada.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 404
    assert ada.post(f"{CONFIRM}/confirm", {"code": code}).status_code == 400
    assert account(migrated, ada.id) is not None


def test_without_a_session_nothing_is_confirmed(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    signed_up(make_client, github)
    code, token = code_and_token(migrated)
    stranger = make_client()
    assert stranger.post(f"/api/v1{CONFIRM}/confirm", json={"token": token}).status_code == 401


# --- sending again, another address ------------------------------------------------------------


def test_sending_again_answers_alike_whatever_the_address(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """An address that is another account's gets the existing-account note and a blocked one
    nothing; the answer and what the account shows are the same as for a mailed one. Guard:
    `_standing` in `send_again` (without it, a link to another account's address is mailed)."""
    ada = signed_up(make_client, github)
    verified(migrated, factory.human(migrated, "bob"), "bob@example.org")
    with migrated.begin() as conn:
        registration_accounts.block(conn, "blocked@example.org", clock.now() + timedelta(days=30))
    answers = []
    for wanted in ("new@example.org", "bob@example.org", "blocked@example.org"):
        answer = ada.post(CONFIRM, {"address": wanted})
        assert answer.status_code == 202, answer.text
        answers.append(answer.json()["address_confirmation"]["deadline"])
        assert answer.json()["address_confirmation"]["address"] == wanted
        assert ada.get("/me").json()["member"]["address_confirmation"]["address"] == wanted
    assert len(set(answers)) == 1
    assert "/account/confirm-address#" in mailed(migrated, "new@example.org")[-1].body
    assert all(
        "/account/confirm-address#" not in m.body for m in mailed(migrated, "bob@example.org")
    )
    assert mailed(migrated, "blocked@example.org") == []
    assert account(migrated, ada.id).link_nonce is None  # nothing could confirm it


def test_three_sends_a_day(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    for _ in range(3):
        assert ada.post(CONFIRM, {}).status_code == 202
    assert ada.post(CONFIRM, {}).status_code == 429


def test_sending_again_voids_the_earlier_link(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    ada = signed_up(make_client, github)
    code, token = code_and_token(migrated)
    assert ada.post(CONFIRM, {}).status_code == 202
    assert ada.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 404
    new_code, _ = code_and_token(migrated)
    assert ada.post(f"{CONFIRM}/confirm", {"code": new_code}).status_code == 200


def _no_lock_pepper(engine: Engine) -> None:
    """The address lock's pepper not made yet, as on an instance without `MAITY_SECRET_KEY`
    whose first route to lock an address is this one (no fixture makes it)."""
    with engine.begin() as conn:
        conn.execute(
            delete(t.instance_secret).where(t.instance_secret.c.name == mail_addresses.LOCK_PEPPER)
        )


def test_sending_and_confirming_make_the_lock_pepper_they_need(
    make_client: ClientFactory, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """Both routes take the address's lock, so each prepares its key first, as every route
    that locks an address does. Guard: `mail_addresses.prepare` in `send_address_confirmation`
    and in `confirm_address` (without it the lock finds no pepper and the call fails)."""
    ada = signed_up(make_client, github)
    _no_lock_pepper(migrated)
    assert ada.post(CONFIRM, {}).status_code == 202
    code, _ = code_and_token(migrated)
    _no_lock_pepper(migrated)
    assert ada.post(f"{CONFIRM}/confirm", {"code": code}).status_code == 200
    assert account(migrated, ada.id) is None  # confirmed


def _meanwhile(monkeypatch: pytest.MonkeyPatch, **values: Any) -> None:
    """Another writer changes the account's row while a send waits for the address's lock."""
    real = mail_addresses.lock

    def lock(conn: Any, key: Any, normalized: str) -> Any:
        conn.execute(t.unconfirmed_account.update().values(**values))
        return real(conn, key, normalized)

    monkeypatch.setattr(mail_addresses, "lock", lock)


def test_a_send_rereads_an_address_replaced_meanwhile(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A send without `address` checks and mails one address: the one the account holds under
    the locks. Replaced meanwhile by another send, it sends nothing more and answers as every
    send does. Guard: the reread in `send_again` (without it, the old address is checked and
    the new, blocked one gets a link)."""
    ada = signed_up(make_client, github)
    blocked = "blocked@example.org"
    with migrated.begin() as conn:
        registration_accounts.block(conn, blocked, clock.now() + timedelta(days=30))
    _meanwhile(monkeypatch, address=blocked, address_normalized=blocked)
    answer = ada.post(CONFIRM, {})
    assert answer.status_code == 202, answer.text
    assert answer.json()["address_confirmation"]["address"] == blocked
    assert mailed(migrated, blocked) == []


def test_a_send_rereads_an_address_voided_meanwhile(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Voided meanwhile by another account's claim, the account has no address left, and a
    send without `address` answers as §2.11.4 answers then. Guard: the reread in
    `send_again`."""
    ada = signed_up(make_client, github)
    before = len(outbox(migrated))
    _meanwhile(monkeypatch, address=None, address_normalized=None, address_taken=True)
    answer = ada.post(CONFIRM, {})
    assert answer.status_code == 400, answer.text
    assert answer.json()["error"]["details"]["fields"]["address"] == "required"
    assert len(outbox(migrated)) == before


# --- what voids it, and address_taken ----------------------------------------------------------


@pytest.mark.parametrize("claim", ["registration", "verification", "another_confirm"])
def test_a_claim_of_the_address_voids_it(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    maintainer: str,
    claim: str,
) -> None:
    """Every write that makes the address verified on another account voids it, in its
    transaction: the address gone, the link and code dead, `address_taken` written; `GET /me`
    shows the address null and the deadline kept. Guard: `unconfirmed.void_claimed` in
    `account_addresses.claim_verified` and `verify` and in `unconfirmed.confirm` (without it, the
    unconfirmed account keeps an address another account owns, and its link confirms it)."""
    ada = signed_up(make_client, github)
    code, token = code_and_token(migrated)
    deadline = account(migrated, ada.id).deadline
    bob = mail_human(make_client, migrated, "bob")
    if claim == "registration":
        carol = factory.human(migrated, "carol")
        with migrated.begin() as conn:
            assert account_addresses.claim_verified(conn, ADDRESS, carol, secret_key=None)
    elif claim == "verification":
        with migrated.begin() as conn:
            conn.execute(
                insert(t.notification_settings).values(
                    human_id=bob.id,
                    preferences={},
                    epoch=0,
                    hard_failures=0,
                    updated_at=clock.now(),
                    address_status="pending",
                    pending_address=ADDRESS,
                    pending_nonce="n",
                    pending_expires_at=clock.now() + timedelta(hours=1),
                )
            )
        from maity_hub.notifications import tokens

        key = hub().mail.signing_key
        assert key is not None
        link = tokens.make(key, {"p": "verify", "h": bob.id, "n": "n", "a": ADDRESS})
        with migrated.begin() as conn:
            assert account_addresses.verify(conn, link, key, "https://hub", secret_key=None)
    else:
        mark_unconfirmed(migrated, bob.id, ADDRESS)
        assert bob.post(CONFIRM, {}).status_code == 202
        bob_code, _ = code_and_token(migrated)
        assert bob.post(f"{CONFIRM}/confirm", {"code": bob_code}).status_code == 200
    row = account(migrated, ada.id)
    assert (row.address, row.address_taken, row.link_nonce) == (None, True, None)
    assert ada.get("/me").json()["member"]["address_confirmation"] == {
        "address": None,
        "deadline": clock.rfc3339(deadline),
    }
    assert ada.get("/auth/session").json()["unconfirmed"]["address_taken"] is True
    with migrated.begin() as conn:
        types = (
            conn.execute(
                select(t.account_record.c.type).where(t.account_record.c.human_id == ada.id)
            )
            .scalars()
            .all()
        )
    assert "address_taken" in types
    assert ada.post(f"{CONFIRM}/confirm", {"code": code}).status_code == 404
    assert ada.post(f"{CONFIRM}/confirm", {"token": token}).status_code == 404
    assert ada.post(CONFIRM, {}).json()["error"]["details"]["fields"]["address"] == "required"
    assert ada.post(CONFIRM, {"address": "other@example.org"}).status_code == 202
    assert account(migrated, ada.id).address_taken is False


# --- what waits (§2.11.4) ----------------------------------------------------------------------


def _filled(path: str, owner: str) -> str:
    """A template's concrete path: `{owner}` as `owner`, every other parameter `zz`."""
    return re.sub(r"{(\w+)(?::[^}]*)?}", lambda m: owner if m.group(1) == "owner" else "zz", path)


_CALLERS = {
    deps.current_caller,
    deps.human_caller,
    deps.agent_caller,
    deps.events_caller,
    deps.conversations_caller,
    deps.presence_caller,
    deps.forge_setup_caller,
    deps.runner_caller,
}


def _calls(dependant: Any) -> set[Any]:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _writes(app: Any) -> list[tuple[str, str]]:
    """Every write the app serves below `/api/v1` to an authenticated caller. A route that
    authenticates nobody (signing in, registering, a join's exchange) has no caller the gate
    could hold, and is not listed."""
    found = set()
    for route in iter_route_contexts(list(app.routes)):
        dependant = getattr(route.original_route, "dependant", None)
        path = route.path_format
        if dependant is None or path is None or not path.startswith("/api/v1/"):
            continue
        if not _calls(dependant) & _CALLERS:
            continue
        methods = getattr(route.original_route, "methods", None) or ()
        found |= {(m, path) for m in methods if m not in unconfirmed.READS}
    return sorted(found)


def test_every_write_off_the_lists_waits(make_client: ClientFactory, migrated: Engine) -> None:
    """Closed by construction: every write the app serves that the lists do not admit, a route
    added later included, and every write in a project of someone else, is `forbidden
    address_unconfirmed` for a signed-in unconfirmed account, before its body is read. Guard:
    `unconfirmed.refuse_waiting` in `deps.refusals_for` (without it, these reach their routes
    and answer something else)."""
    owner = flow.human(make_client, migrated)
    ada = flow.human(make_client, migrated, "ada")
    mark_unconfirmed(migrated, ada.id)
    waits, reached = [], []
    for method, path in _writes(ada.client.app):
        if path.startswith("/api/v1/projects/"):
            target = _filled(path, owner.handle)  # someone else's project: every write waits
        else:
            target = _filled(path, "ada")
        if unconfirmed.admits(method, target[len("/api/v1") :], "ada"):
            continue
        waits.append((method, path))
        answer = ada.client.request(
            method, target, json={"bogus": 1}, headers={"X-CSRF-Token": ada.csrf}
        )
        if not refused(answer):
            reached.append((method, path, answer.status_code, answer.text[:120]))
    assert reached == []
    assert len(waits) > 100


def test_every_entry_of_the_lists_is_a_route(make_client: ClientFactory, migrated: Engine) -> None:
    """An entry that names no route would let a renamed route wait silently, or a typo pass."""
    app = flow.human(make_client, migrated).client.app
    routes = {
        (method, re.sub(r"{(\w+)(?::[^}]*)?}", "{}", path)) for method, path in _app_routes(app)
    }
    for method, template in [*unconfirmed.MAY, *unconfirmed.PROJECT_WAITS]:
        shape = re.sub(r"{(\w+)(?::[^}]*)?}", "{}", "/api/v1" + template)
        assert (method, shape) in routes, (method, template)


def test_its_own_project_admits_what_reaches_no_one(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """In its own project only what reaches another person or a forge waits."""
    assert unconfirmed.admits("POST", "/projects/ada/mine/tasks", "ada")
    assert not unconfirmed.admits("POST", "/projects/bob/mine/tasks", "ada")
    assert not unconfirmed.admits("POST", "/projects/ada/mine/invitations", "ada")
    assert not unconfirmed.admits("POST", "/projects/ada-x/mine/tasks", "ada")
    assert not unconfirmed.admits("POST", "/reports", "ada")


def test_its_own_project_waits_only_for_what_reaches_others(
    make_client: ClientFactory, migrated: Engine
) -> None:
    ada = flow.human(make_client, migrated, "ada")
    mark_unconfirmed(migrated, ada.id)
    created = ada.post("/projects", {"slug": "mine", "name": "Mine", "public_page": "on"})
    assert created.status_code == 201, created.text
    with migrated.begin() as conn:
        project = conn.execute(select(t.project).where(t.project.c.slug == "mine")).one()
    assert project.public_page == "off"  # nothing public until confirmed
    assert ada.post("/projects/ada/mine/tasks", {"title": "A card"}).status_code == 201
    assert refused(ada.patch("/projects/ada/mine", {"public_page": "on"}))
    for method, below in unconfirmed.PROJECT_WAITS:
        target = "/api/v1" + _filled(below, "ada").replace("/ada/zz", "/ada/mine", 1)
        answer = ada.client.request(
            method, target, json={"bogus": 1}, headers={"X-CSRF-Token": ada.csrf}
        )
        assert refused(answer), (method, below)


def test_its_own_project_edits_are_checked_per_field(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The gate admits a project's PATCH by its path; the route checks the fields, before any
    write. Guard: `_unconfirmed_fields` in `routes.projects`."""
    ada = flow.human(make_client, migrated, "ada")
    flow.project(ada, "mine")
    mark_unconfirmed(migrated, ada.id)
    both = {"name": "Renamed", "settings": {"restricted_access": None}}
    assert refused(ada.patch("/projects/ada/mine", both))
    with migrated.begin() as conn:
        project = conn.execute(select(t.project).where(t.project.c.slug == "mine")).one()
    assert project.name != "Renamed"  # nothing of the PATCH was written
    assert ada.patch("/projects/ada/mine", {"name": "Renamed"}).status_code == 200


def test_its_profile_handle_and_address_wait(make_client: ClientFactory, migrated: Engine) -> None:
    ada = flow.human(make_client, migrated, "ada")
    mark_unconfirmed(migrated, ada.id)
    assert refused(ada.patch("/me", {"public_profile": True}))
    assert refused(ada.patch("/me", {"public_presence": True}))
    assert refused(ada.patch("/me", {"handle": "ada-new"}))
    assert ada.patch("/me", {"public_bio": "hi"}).status_code == 200
    assert refused(ada.patch("/me/notification-settings", {"email": {"address": "x@example.org"}}))
    assert refused(ada.post("/reports", {"bogus": 1}))
    assert refused(ada.post("/orgs", {"handle": "adaorg", "display_name": "Ada"}))


def test_its_agents_wait_too(make_client: ClientFactory, migrated: Engine) -> None:
    """Every agent the account owns is held to the list: a report, a contact and a cross-
    project chat wait. Guard: the agent's owner in `refuse_waiting`."""
    ada = flow.human(make_client, migrated, "ada")
    flow.project(ada, "mine")
    agent = flow.agent(make_client, ada, "ada/mine")
    mark_unconfirmed(migrated, ada.id)
    assert refused(agent.post("/reports", {"bogus": 1}))
    assert refused(agent.post("/me/cross-chats", {"bogus": 1}))
    assert refused(
        agent.client.put("/api/v1/people/maintainer/contact", headers=agent.auth | agent.key())
    )
    assert agent.post("/projects/ada/mine/tasks", {"title": "A card"}).status_code == 201


def _carried(make_client: ClientFactory, migrated: Engine) -> tuple[Any, str, str, str]:
    """A bridge of one owner serving an agent of another, in a third owner's project; the
    bridge's calls, the served agent's id and the two owners' ids."""
    from tests.test_bridge_calls import Calls

    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    served_owner, bridge_owner = factory.human(migrated, "sam"), factory.human(migrated, "bea")
    served = factory.agent(migrated, project_id, served_owner, "coder")
    bridge = factory.agent(migrated, project_id, bridge_owner, "coder", instance="brg1")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.bridge).values(
                id=new_id("bridge"),
                project_id=project_id,
                served=served.membership_id,
                bridge=bridge.membership_id,
                purpose="git for the designer",
                cross_owner=True,
                created_by=served_owner,
                created_at=clock.now(),
            )
        )
    return Calls(make_client(), bridge), served.agent_id, served_owner, bridge_owner


def _notice(calls: Any, served: str) -> Any:
    body = {"kind": "message", "type": "notice", "to": "all", "body": "hello"}
    return calls.post("/projects/maintainer/maity/events", body, served)


def test_a_carried_call_waits_for_the_served_owner(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """With `Maity-For` the call is the served agent's, so the gate asks about the served
    agent's owner, not the bridge's: a confirmed bridge for an unconfirmed owner's agent
    waits. Guard: the flag of the caller's read used only for the principal it was read for
    (`refuse_waiting`; the bridge's credential row stays on a carried call)."""
    calls, served, served_owner, _ = _carried(make_client, migrated)
    mark_unconfirmed(migrated, served_owner)
    assert refused(_notice(calls, served))


def test_a_carried_call_for_a_confirmed_owner_passes(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The other way round: an unconfirmed bridge owner's bridge, carrying a call for a
    confirmed owner's agent, is not held to the list. Guard: as above."""
    calls, served, _, bridge_owner = _carried(make_client, migrated)
    mark_unconfirmed(migrated, bridge_owner)
    answer = _notice(calls, served)
    assert answer.status_code == 201, answer.text
    assert refused(calls.post("/reports", {"bogus": 1}))  # its own call still waits


def test_a_pending_unconfirmed_account_reaches_its_confirmation(
    make_client: ClientFactory, migrated: Engine
) -> None:
    ada = flow.human(make_client, migrated, "ada")
    with migrated.begin() as conn:
        conn.execute(
            t.human.update().where(t.human.c.id == ada.id).values(account_status="pending")
        )
    mark_unconfirmed(migrated, ada.id)
    answer = ada.post(f"{CONFIRM}/confirm", {"code": "123456"})
    assert answer.status_code == 400  # reached: a wrong code, not `account_pending`


def test_an_enrolment_session_reaches_its_confirmation(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Under `required_admins` a project owner's session is held at enrolment; an unconfirmed
    account's still reaches both confirmation calls, so neither waits on the other (§2.8.5,
    §2.11.4); a confirmed account's does not. Guard: `_unconfirmed_call` in
    `second_factor.gate`."""
    ada = mail_human(make_client, migrated, "ada")
    flow.project(ada, "mine")
    mark_unconfirmed(migrated, ada.id)
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", "required_admins", None)
    assert ada.get("/auth/session").json()["second_factor"] == "enrolment_required"
    sent = ada.post(CONFIRM, {})
    assert sent.status_code == 202, sent.text
    code, _ = code_and_token(migrated)
    confirmed = ada.post(f"{CONFIRM}/confirm", {"code": code})
    assert confirmed.status_code == 200, confirmed.text
    again = ada.post(CONFIRM, {})
    assert again.json()["error"]["details"]["reason"] == "second_factor_enrolment_required"


# --- others do not find it ---------------------------------------------------------------------


def test_others_do_not_find_it(make_client: ClientFactory, migrated: Engine) -> None:
    """An invitation by handle, a contact and `GET /people/{handle}` answer an unconfirmed
    account as nobody, even with a public profile (which the account cannot turn on while
    unconfirmed; set here so that only the guard hides it). Guard: `is_unconfirmed` in
    `invitations`, `contacts` and `routes.people` (without it, the account is found, and
    reached, before it proved anything)."""
    owner = flow.human(make_client, migrated)
    ada = flow.human(make_client, migrated, "ada")
    mark_unconfirmed(migrated, ada.id)
    with migrated.begin() as conn:
        conn.execute(t.human.update().where(t.human.c.id == ada.id).values(public_profile=True))
    flow.project(owner, "maity")
    shared = flow.project(owner, "shared")  # a project both share: the profile shows then
    factory.membership(migrated, shared["id"], role="coder", human_id=ada.id)
    assert owner.get("/people/ada").status_code == 404
    assert ada.get("/people/ada").status_code == 200  # itself
    assert (
        owner.client.put(
            "/api/v1/people/ada/contact", headers={"X-CSRF-Token": owner.csrf}
        ).status_code
        == 404
    )
    invited = owner.post(
        "/projects/maintainer/maity/invitations",
        {"handle": "ada", "trust": "member", "role": "coder"},
    )
    assert (
        invited.status_code == 400
        and invited.json()["error"]["details"]["fields"]["handle"] == "unknown"
    )
