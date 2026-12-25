"""docs/api.md §2.11.3, part 2a of the sign-up with GitHub or GitLab: the callback's steps 2 to 4
for an identity no account has, the sign-up draft, `GET` and `POST /auth/oauth/signup` under
`allowlist` and `closed`, and the pending registration that carries the identity to its
completion. The `open` path (part 2b) stays unreachable. GitHub is the fake of
`test_oauth_sign_in`; no test reaches the network.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, forge, maintenance
from maity_hub import tables as t
from maity_hub.auth import oauth_providers, passwords
from maity_hub.config import Settings
from maity_hub.notifications import address as account_addresses
from maity_hub.routes import oauth
from maity_hub.routes import registration as registration_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_oauth_sign_in import (
    CODE,
    GITHUB_CLIENT,
    GITLAB_CLIENT,
    ON,
    GitHub,
    callback,
    cleared,
    link,
    start,
)
from tests.test_registration import MAIL, PASSWORD, SIGNING
from tests.test_registration import _fresh as _limits  # noqa: F401  (autouse: fresh limiters)

SIGNUP = "/api/v1/auth/oauth/signup"
SAME = {"sec-fetch-site": "same-origin"}
BODY = {"handle": "adalove", "display_name": "Ada", "password": PASSWORD}
TERMS = {"MAITY_TERMS_URL": "https://example.com/terms", "MAITY_TERMS_VERSION": "2026-10"}


def hub(mode: str = "allowlist", **env: str) -> Settings:
    return Settings.from_env(
        {
            "MAITY_DATABASE_URL": "sqlite://",
            "MAITY_MAIL_SIGNING_KEY": SIGNING,
            "MAITY_REGISTRATION": mode,
            "MAITY_REGISTRATION_DOMAINS": "@example.org",
            "MAITY_REGISTRATION_APPROVAL": "automatic",
            **MAIL,
            **env,
        }
    )


def browser_of(make_client: ClientFactory, settings: Settings, **more: Any) -> Any:
    """A browser with no session on an instance with both providers on and this registration."""
    return make_client(**ON, mail=settings.mail, registration=settings.registration, **more)


@pytest.fixture
def maintainer(migrated: Engine) -> str:
    return factory.human(migrated, "maintainer")  # the instance admin: completions need one


@pytest.fixture
def browser(make_client: ClientFactory, maintainer: str) -> Any:
    return browser_of(make_client, hub())


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    """`test_oauth_sign_in`'s fake GitHub, as its fixture of that name sets it up."""
    fake = GitHub()
    monkeypatch.setattr(forge, "request", fake)
    return fake


def arrive(client: Any, github: GitHub, **body: Any) -> Any:
    """`start` and the callback of an identity no account has, as the browser goes through them."""
    query = start(client, "github", github, **body)
    return callback(client, "github", code=CODE, state=query["state"])


def drafts(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        return list(conn.execute(select(t.oauth_signup)).all())


def pending(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        return list(
            conn.execute(
                select(t.pending_registration).order_by(t.pending_registration.c.created_at)
            ).all()
        )


def outbox(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        return list(conn.execute(select(t.mail_outbox).order_by(t.mail_outbox.c.id)).all())


def signup_cookie(answer: Any) -> str | None:
    found = [c for c in answer.headers.get_list("set-cookie") if c.startswith("maity_signup=")]
    return found[0] if found else None


def signup_cleared(answer: Any) -> bool:
    cookie = signup_cookie(answer)
    return cookie is not None and "Max-Age=0" in cookie and "Path=/api/v1/auth/oauth" in cookie


def verified(engine: Engine, human_id: str, address: str) -> None:
    """`address` as the human's verified address (§18.4)."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.notification_settings).values(
                human_id=human_id,
                preferences={},
                epoch=0,
                hard_failures=0,
                updated_at=clock.now(),
                address=address,
                address_normalized=address,
                address_status="verified",
                verified_at=clock.now(),
            )
        )


# --- the callback: steps 2 to 4 ------------------------------------------------------------------


def test_without_mail_the_callback_looks_up_no_account(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Step 2 (§2.11.3, as §2.7.1's step 1): mail incomplete or disabled is step 2's page,
    `404`, before any account is looked up, so an instance without mail discloses nothing.
    Guard: the `mail_ready` check first in `oauth._before_the_draft`."""
    looked: list[str] = []

    def looking(conn: Any, address: str) -> bool:
        looked.append(address)
        return True

    monkeypatch.setattr(account_addresses, "has_verified_address", looking)
    browser = make_client(**ON)  # no mail configured
    answer = arrive(browser, github)
    assert answer.status_code == 404 and "No Maity account uses this GitHub account" in answer.text
    assert looked == [] and drafts(migrated) == [] and signup_cookie(answer) is None
    assert cleared(answer)


@pytest.mark.parametrize("status", ["active", "pending", "suspended"])
def test_an_address_that_has_an_account_is_sign_in_and_link(
    browser: Any, migrated: Engine, github: GitHub, status: str
) -> None:
    """Step 3: an account's verified address, of any status, is "sign in and link", `409
    conflict`; nothing is made, mailed, linked or signed in. No takeover through an address.
    Guard: `has_verified_address` in `oauth._before_the_draft`."""
    ada = factory.human(migrated, "ada")
    with migrated.begin() as conn:
        values: dict[str, Any] = {"account_status": "pending" if status == "pending" else "active"}
        if status == "suspended":
            values["suspended_at"] = clock.now()
        conn.execute(update(t.human).where(t.human.c.id == ada).values(**values))
    verified(migrated, ada, "ada@example.org")
    mails = len(outbox(migrated))
    answer = arrive(browser, github)
    assert answer.status_code == 409, answer.text
    assert "This address already has an account here" in answer.text and "GitHub" in answer.text
    assert answer.headers["referrer-policy"] == "no-referrer" and cleared(answer)
    assert signup_cookie(answer) is None and "maity_session" not in browser.cookies
    assert drafts(migrated) == [] and len(outbox(migrated)) == mails
    with migrated.begin() as conn:
        assert conn.execute(select(t.sign_in_identity)).all() == []
        assert (
            conn.execute(select(t.human_session).where(t.human_session.c.human_id == ada)).all()
            == []
        )


@pytest.mark.parametrize("mode", ["allowlist", "closed"])
def test_otherwise_the_callback_makes_the_draft_and_sends_the_browser_to_the_sign_up_page(
    make_client: ClientFactory, maintainer: str, migrated: Engine, github: GitHub, mode: str
) -> None:
    """Step 4, under `allowlist` and `closed` alike (the mode never shows): the draft with the
    identity, the address, the flow's `next` and 10 minutes; its `Strict` cookie in place of the
    flow cookie; a `303` to `/register/provider` without the provider's query."""
    browser = browser_of(make_client, hub(mode))
    answer = arrive(browser, github, next="/maintainer/maity")
    assert answer.status_code == 303, answer.text
    assert answer.headers["location"] == "/register/provider"
    assert answer.headers["referrer-policy"] == "no-referrer" and cleared(answer)
    cookie = signup_cookie(answer)
    assert cookie is not None
    for part in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/auth/oauth", "Max-Age=600"):
        assert part in cookie, cookie
    [draft] = drafts(migrated)
    value = browser.cookies.get("maity_signup")
    assert value and draft.cookie_hash != value and value not in str(tuple(draft))
    assert (draft.provider, draft.provider_user_id, draft.login, draft.address) == (
        "github", "4242", "ada-gh", "ada@example.org",
    )  # fmt: skip
    assert draft.next_path == "/maintainer/maity" and draft.used_at is None
    assert draft.expires_at - draft.created_at == timedelta(minutes=10)
    shown = browser.get(SIGNUP)
    assert shown.status_code == 200, shown.text
    assert shown.json() == {
        "provider": "github",
        "label": "GitHub",
        "login": "ada-gh",
        "address": "ada@example.org",
        "handle_suggestion": "ada-gh",
        "terms": None,
    }
    assert shown.headers["cache-control"] == "no-store"


def test_under_open_the_sign_up_stays_unreachable_until_part_2b(
    make_client: ClientFactory, maintainer: str, migrated: Engine, github: GitHub
) -> None:
    """§2.11, "Partly built": the `open` path stays unreachable. Under `open` the callback
    answers step 2's page where step 4 would make a draft, and a draft made before the mode
    became `open` is `not_found` to `GET` and `POST`: no account is made before its address is
    proved. Guard: the `effective_mode == "open"` checks in `oauth._before_the_draft` and
    `oauth._usable_draft`."""
    opened = browser_of(make_client, hub("open"))
    answer = arrive(opened, github)
    assert answer.status_code == 404 and "No Maity account" in answer.text
    assert drafts(migrated) == [] and signup_cookie(answer) is None
    listed = browser_of(make_client, hub())
    assert arrive(listed, github).status_code == 303
    cookie = listed.cookies.get("maity_signup")
    later = browser_of(make_client, hub("open"))  # the same database, the mode now `open`
    later.cookies.set("maity_signup", cookie, domain="hub.example", path="/api/v1/auth/oauth")
    assert later.get(SIGNUP).status_code == 404
    assert later.post(SIGNUP, json=BODY).status_code == 404
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).all() == []
    assert pending(migrated) == [] and drafts(migrated)[0].used_at is None


# --- GET /auth/oauth/signup ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("login", "suggested"),
    [
        ("Ada-GH", "ada-gh"),  # lower case only in the suggestion
        ("ada", None),  # five characters or fewer
        ("settings", None),  # a first segment of the dashboard (§16.11)
        ("ada_lovelace", None),  # not the syntax of §2.7.4
        ("-ada-love", None),
        ("a" * 32, None),
    ],
)
def test_the_handle_suggestion_follows_the_syntax_and_the_fixed_reservations(
    login: str, suggested: str | None
) -> None:
    assert oauth.handle_suggestion(login) == suggested


def test_the_handle_suggestion_looks_nothing_up(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    """§2.11.3: the suggestion looks at no account, organisation or alias, so a taken handle is
    still suggested; the `POST`'s completion decides. Guard: `handles.fixed_reserved` (no
    `holder` lookup) in `oauth.handle_suggestion`."""
    factory.human(migrated, "ada-gh")
    arrive(browser, github)
    assert browser.get(SIGNUP).json()["handle_suggestion"] == "ada-gh"


def test_the_sign_up_page_names_the_terms_when_the_instance_has_them(
    make_client: ClientFactory, maintainer: str, github: GitHub
) -> None:
    browser = browser_of(make_client, hub(**TERMS))
    arrive(browser, github)
    assert browser.get(SIGNUP).json()["terms"] == {
        "url": "https://example.com/terms",
        "version": "2026-10",
    }


def test_the_sign_up_needs_its_cookie_and_keeps_the_anonymous_rules(
    browser: Any, make_client: ClientFactory, github: GitHub
) -> None:
    """Both calls need `maity_signup` (`not_found` otherwise) and keep §2.6.5's rules: no
    credential (`humans_only`), never from another site."""
    stranger = browser_of(make_client, hub())
    assert stranger.get(SIGNUP).status_code == 404
    assert stranger.post(SIGNUP, json=BODY).status_code == 404
    arrive(browser, github)
    bearer = browser.get(SIGNUP, headers={"Authorization": "Bearer mty_x"})
    assert bearer.status_code == 403
    assert bearer.json()["error"]["details"] == {"reason": "humans_only"}
    for site in ("cross-site", "same-site"):
        assert browser.get(SIGNUP, headers={"Sec-Fetch-Site": site}).status_code == 403
        assert browser.post(SIGNUP, json=BODY, headers={"Sec-Fetch-Site": site}).status_code == 403
    assert browser.get(SIGNUP).status_code == 200  # the draft is untouched


def test_the_sign_up_page_has_a_limit_of_its_own(browser: Any, github: GitHub) -> None:
    """§2.11.7: 10 per minute per source address, in a bucket of its own: the login's spent
    does not stop it, and its own spent does not stop the login. Guard:
    `SIGNUP_PAGE_BY_ADDRESS` in `oauth.signup_page`."""
    arrive(browser, github)
    for _ in range(10):  # the login bucket, spent by wrong passwords
        browser.post("/api/v1/auth/login", json={"email": "x@example.org", "password": "wrong"})
    answers = [browser.get(SIGNUP).status_code for _ in range(11)]
    assert answers[:10] == [200] * 10 and answers[10] == 429


# --- the draft's life ----------------------------------------------------------------------------


def test_a_draft_lives_10_minutes(
    browser: Any,
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arrive(browser, github)
    later = clock.now() + timedelta(minutes=10, seconds=1)
    monkeypatch.setattr(clock, "now", lambda: later)
    assert browser.get(SIGNUP).status_code == 404
    assert browser.post(SIGNUP, json=BODY).status_code == 404
    assert len(drafts(migrated)) == 1
    start(make_client(**ON), "gitlab")  # any browser's next start deletes what has expired
    assert drafts(migrated) == []


def test_a_new_start_voids_the_browsers_draft(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    """§2.11.2: a new `start` voids the browser's draft and clears `maity_signup`; another
    browser's draft stays. Guard: `oauth_signups.void_presented` in `oauth.start`."""
    arrive(browser, github)
    cookie = browser.cookies.get("maity_signup")
    again = browser.post("/api/v1/auth/oauth/gitlab/start", json={})
    assert again.status_code == 200 and signup_cleared(again)
    assert drafts(migrated) == []
    browser.cookies.set("maity_signup", cookie, domain="hub.example", path="/api/v1/auth/oauth")
    assert browser.get(SIGNUP).status_code == 404


def test_turning_a_provider_off_voids_its_drafts(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.1: turning a provider off voids its drafts at once, by the instance admin's
    `PATCH` and by the environment at start; `GET` and `POST` then answer `not_found`. Guard:
    `oauth_signups.void_open` in `sign_in_settings._settled` and in `app.py`."""
    settings = hub()
    admin = flow.human(
        lambda **kw: make_client(
            sign_in_github_client=GITHUB_CLIENT,
            mail=settings.mail,
            registration=settings.registration,
            **kw,
        ),
        migrated,
    )
    assert (
        admin.patch("/admin/settings/sign-in", {"providers": {"github": True}}).status_code == 200
    )
    visitor = browser_of(make_client, settings)
    arrive(visitor, github)
    assert len(drafts(migrated)) == 1
    off = admin.patch("/admin/settings/sign-in", {"providers": {"github": False}})
    assert off.status_code == 200, off.text
    assert drafts(migrated) == []
    assert visitor.get(SIGNUP).status_code == 404
    # The environment: a hub that starts with GitHub off voids GitHub's drafts.
    again = browser_of(make_client, settings)
    arrive(again, github)
    assert len(drafts(migrated)) == 1
    make_client(sign_in_gitlab=True, sign_in_gitlab_client=GITLAB_CLIENT)
    assert drafts(migrated) == []


def test_logout_clears_the_draft_cookie(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.1, §2.11.3: `POST /auth/logout` clears `maity_signup`, on that cookie's path, so the
    draft can no longer be used. Guard: the `delete_cookie` in `routes.auth.logout`."""
    settings = hub()
    human = flow.human(lambda **kw: browser_of(make_client, settings, **kw), migrated)
    assert arrive(human.client, github).status_code == 303
    out = human.post("/auth/logout")
    assert out.status_code == 200 and signup_cleared(out)
    assert "maity_signup" not in human.client.cookies
    assert human.client.get(SIGNUP).status_code == 404


# --- POST /auth/oauth/signup ---------------------------------------------------------------------


def _refused(answer: Any) -> dict[str, str]:
    assert answer.status_code == 400, answer.text
    fields: dict[str, str] = answer.json()["error"]["details"]["fields"]
    return fields


def test_a_field_error_is_the_pages_and_leaves_the_draft(
    make_client: ClientFactory, maintainer: str, migrated: Engine, github: GitHub
) -> None:
    """The `POST` checks the fields as §2.7.1's completion does; a field error leaves the draft,
    so the human corrects it and sends again. Under `allowlist` a taken handle is no error here
    (the completion decides), a reserved one is."""
    browser = browser_of(make_client, hub(**TERMS))
    arrive(browser, github)
    factory.human(migrated, "adalove")  # taken: decided at completion, not here
    good = {**BODY, "terms_version": "2026-10"}
    assert _refused(browser.post(SIGNUP, json={**good, "handle": "Ada"})) == {"handle": "invalid"}
    assert _refused(browser.post(SIGNUP, json={**good, "handle": "admin"})) == {
        "handle": "reserved"
    }
    assert _refused(browser.post(SIGNUP, json={**good, "password": "short"})) == {
        "password": "string_too_short"
    }
    assert _refused(browser.post(SIGNUP, json={**good, "display_name": ""})) == {
        "display_name": "invalid"
    }
    assert _refused(browser.post(SIGNUP, json=BODY)) == {"terms_version": "required"}
    assert _refused(browser.post(SIGNUP, json={**good, "terms_version": "2025-01"})) == {
        "terms_version": "changed"
    }
    assert _refused(browser.post(SIGNUP, json={**good, "extra": 1})) == {"extra": "extra_forbidden"}
    assert drafts(migrated)[0].used_at is None and pending(migrated) == []
    done = browser.post(SIGNUP, json=good)
    assert done.status_code == 202, done.text


def _answer(make_client: ClientFactory, github: GitHub, settings: Settings) -> Any:
    browser = browser_of(make_client, settings)
    assert arrive(browser, github).status_code == 303
    return browser.post(SIGNUP, json=BODY)


def test_every_case_of_the_mail_path_answers_the_same_202(
    make_client: ClientFactory, maintainer: str, migrated: Engine, github: GitHub
) -> None:
    """§2.11.3 (decided 2026-12-25): under `allowlist` and `closed`, and for a blocked address,
    the answer is `202 {"expires_in": 86400}`, the same in every case; the draft is used and its
    cookie cleared. Only the listed address gets a pending registration and its link; nothing in
    the answer tells the cases apart (no enumeration)."""
    answers = {"listed": _answer(make_client, github, hub())}
    rows = pending(migrated)
    assert len(rows) == 1 and len(outbox(migrated)) == 1
    answers["unlisted"] = _answer(make_client, github, hub(MAITY_REGISTRATION_DOMAINS="@other.org"))
    answers["closed"] = _answer(make_client, github, hub("closed"))
    with migrated.begin() as conn:
        conn.execute(
            insert(t.registration_block).values(
                address_normalized="ada@example.org",
                until=clock.now() + timedelta(days=1),
                created_at=clock.now(),
            )
        )
    answers["blocked"] = _answer(make_client, github, hub())
    for case, answer in answers.items():
        assert answer.status_code == 202, (case, answer.text)
        assert answer.json() == {"expires_in": 86400}, case
        assert signup_cleared(answer), case
        assert "maity_session" not in str(answer.headers.get_list("set-cookie")), case
    shapes = {(a.status_code, a.content, tuple(sorted(a.headers.keys()))) for a in answers.values()}
    assert len(shapes) == 1, shapes
    assert all(d.used_at is not None for d in drafts(migrated))
    assert len(pending(migrated)) == 1 and len(outbox(migrated)) == 1  # nothing more was sent


def test_an_address_that_got_an_account_meanwhile_gets_the_owners_mail(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    """Between the callback and the `POST` the address became an account's: the same `202`, and
    in the background §2.7.1's step 3 mails the account's owner, with no link (§2.7.1)."""
    arrive(browser, github)
    verified(migrated, factory.human(migrated, "ada"), "ada@example.org")
    answer = browser.post(SIGNUP, json=BODY)
    assert answer.status_code == 202 and answer.json() == {"expires_in": 86400}
    assert pending(migrated) == []
    [mail] = outbox(migrated)
    assert mail.recipient == "ada@example.org" and "/mail/register/" not in mail.body


def test_the_pending_registration_carries_the_identity(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    arrive(browser, github, next="/maintainer/maity")
    assert browser.post(SIGNUP, json=BODY).status_code == 202
    [row] = pending(migrated)
    assert (row.provider, row.provider_user_id, row.provider_login) == ("github", "4242", "ada-gh")
    assert (row.handle, row.display_name, row.address) == ("adalove", "Ada", "ada@example.org")
    assert row.next == "/maintainer/maity" and row.terms_version is None
    assert passwords.verify_password(PASSWORD, row.password_hash)


def test_a_draft_is_used_once(browser: Any, migrated: Engine, github: GitHub) -> None:
    """Guard: `used_at IS NULL` in `oauth_signups.use`."""
    arrive(browser, github)
    cookie = browser.cookies.get("maity_signup")
    assert browser.post(SIGNUP, json=BODY).status_code == 202
    browser.cookies.set("maity_signup", cookie, domain="hub.example", path="/api/v1/auth/oauth")
    assert browser.post(SIGNUP, json=BODY).status_code == 404
    assert browser.get(SIGNUP).status_code == 404
    assert len(pending(migrated)) == 1


def test_of_two_posts_at_once_one_acts_and_the_other_is_not_found(
    browser: Any, migrated: Engine, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.11.3: of two `POST`s with one draft at once, one acts and the other is `not_found`;
    the second arrives while the first hashes its password, past every check but the use.
    Guard: the conditional update of `oauth_signups.use` (without it, both act: two pending
    registrations)."""
    arrive(browser, github)
    cookie = browser.cookies.get("maity_signup")
    real = passwords.hash_password
    second: list[Any] = []

    def hashing(password: str) -> str:
        if not second:
            second.append(None)  # the nested request hashes once, without coming back here
            browser.cookies.set(
                "maity_signup", cookie, domain="hub.example", path="/api/v1/auth/oauth"
            )
            second[0] = browser.post(SIGNUP, json=BODY)
        return real(password)

    monkeypatch.setattr(passwords, "hash_password", hashing)
    first = browser.post(SIGNUP, json=BODY)
    assert sorted([first.status_code, second[0].status_code]) == [202, 404]
    assert len(pending(migrated)) == 1


def test_a_maintenance_window_refuses_the_sign_up(
    browser: Any, migrated: Engine, github: GitHub, maintainer: str
) -> None:
    """§2.11.2: `GET` and `POST /auth/oauth/signup` are `503 maintenance`, like registration."""
    arrive(browser, github)
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.maintenance_window).values(
                id="mnt-signup",
                starts_at=now - timedelta(minutes=1),
                ends_at=now + timedelta(hours=1),
                text="DB",
                created_by=maintainer,
                created_at=now,
                updated_by=maintainer,
                updated_at=now,
            )
        )
    maintenance.forget()
    try:
        assert browser.get(SIGNUP).status_code == 503
        assert browser.post(SIGNUP, json=BODY).status_code == 503
        assert drafts(migrated)[0].used_at is None
    finally:
        with migrated.begin() as conn:
            conn.execute(t.maintenance_window.delete())
        maintenance.forget()


# --- completion ----------------------------------------------------------------------------------


def _link_of(engine: Engine) -> str:
    mail = outbox(engine)[-1]
    found = re.search(r"https://hub\.example(/mail/register/\S+)", mail.body)
    assert found, mail.body
    return found.group(1)


def _form_of(page: Any) -> dict[str, str]:
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page.text))


def _signed_up(browser: Any, migrated: Engine, github: GitHub, **body: Any) -> str:
    arrive(browser, github)
    answer = browser.post(SIGNUP, json={**BODY, **body})
    assert answer.status_code == 202, answer.text
    return _link_of(migrated)


def _identities(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        return list(conn.execute(select(t.sign_in_identity)).all())


def test_the_completion_asks_the_password_again_and_links_the_identity(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.3: the completion page is §2.7.1's and asks again for the password chosen on the
    sign-up page; it claims the address and links the identity in one transaction, and its
    session is `method: register`."""
    link_path = _signed_up(browser, migrated, github)
    mailbox = browser_of(make_client, hub())  # the link works on any device
    page = mailbox.get(link_path)
    assert page.status_code == 200 and 'name="password"' in page.text
    assert 'name="handle"' not in page.text and 'name="display_name"' not in page.text
    wrong = mailbox.post(
        link_path, data={"password": "not the one chosen", **_form_of(page)}, headers=SAME
    )
    assert wrong.status_code == 400 and _identities(migrated) == []
    done = mailbox.post(
        link_path,
        data={"password": PASSWORD, **_form_of(page)},
        headers=SAME,
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    with migrated.begin() as conn:
        made = conn.execute(select(t.human).where(t.human.c.handle == "adalove")).one()
        method = conn.execute(
            select(t.human_session.c.method).where(t.human_session.c.human_id == made.id)
        ).scalar_one()
        holder = account_addresses.holder_of(conn, "ada@example.org")
    assert made.display_name == "Ada" and method == "register" and holder == made.id
    [identity] = _identities(migrated)
    assert (identity.human_id, identity.provider, identity.provider_user_id, identity.login) == (
        made.id, "github", "4242", "ada-gh",
    )  # fmt: skip


def test_a_provider_turned_off_meanwhile_completes_without_the_link(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.1, §2.11.3: turning a provider off strips the identity from its pending
    registrations at once; they stay, and their completion makes the account without the link,
    also when the provider is on again by then. Guard: the `pending_registration` update in
    `oauth_signups.void_open`."""
    link_path = _signed_up(browser, migrated, github)
    settings = hub()
    make_client(mail=settings.mail, registration=settings.registration)  # a hub with none on
    [row] = pending(migrated)
    assert (row.provider, row.provider_user_id, row.voided_at) == (None, None, None)
    assert row.handle == "adalove"  # the rest of what the sign-up page took stays
    on_again = browser_of(make_client, settings)
    page = on_again.get(link_path)
    assert 'name="handle"' not in page.text
    done = on_again.post(
        link_path,
        data={"password": PASSWORD, **_form_of(page)},
        headers=SAME,
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).first()
    assert _identities(migrated) == []


SWITCH = "/admin/settings/sign-in"


def _admins_hub(make_client: ClientFactory) -> Any:
    """Clients of an instance whose admin switches GitHub (the client set, the switch not by the
    environment, so the admin's `PATCH` turns it off and on)."""
    settings = hub()

    def made(**kw: Any) -> Any:
        return make_client(
            sign_in_github_client=GITHUB_CLIENT,
            mail=settings.mail,
            registration=settings.registration,
            **kw,
        )

    return made


def _admin_and_visitor(make_client: ClientFactory, migrated: Engine) -> tuple[Any, Any]:
    """The instance admin, with GitHub switched on, and a browser without a session."""
    admins_hub = _admins_hub(make_client)
    admin = flow.human(admins_hub, migrated)  # the first account: the instance admin
    assert admin.patch(SWITCH, {"providers": {"github": True}}).status_code == 200
    return admin, admins_hub()


@pytest.mark.parametrize("on_again", [False, True], ids=["off", "off_and_on_again"])
def test_a_provider_turned_off_after_the_use_never_reaches_the_pending_registration(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    on_again: bool,
) -> None:
    """§2.11.1, §2.11.3: a switch-off strips the identity from every pending registration made
    from the provider, and none can come to carry it afterwards. The `POST` uses the draft and
    answers; §2.7.1's step 3 runs after the answer. Here the provider is turned off between the
    two (and, in the second case, on again before the insert): the insert carries no identity,
    the answer is the same `202`, and the completion makes the account without the link.
    Guard: `oauth_signups.carried` in `registration._store`, which reads the used draft under
    lock in the insert's transaction; the switch-off deletes it (without the guard, the identity
    copied at the use is inserted and the completion links it)."""
    admin, visitor = _admin_and_visitor(make_client, migrated)
    assert arrive(visitor, github).status_code == 303
    real = registration_routes._store

    def after_the_answer(*args: Any, **kwargs: Any) -> None:
        assert admin.patch(SWITCH, {"providers": {"github": False}}).status_code == 200
        if on_again:
            assert admin.patch(SWITCH, {"providers": {"github": True}}).status_code == 200
        real(*args, **kwargs)

    monkeypatch.setattr(registration_routes, "_store", after_the_answer)
    answer = visitor.post(SIGNUP, json=BODY)
    assert answer.status_code == 202 and answer.json() == {"expires_in": 86400}
    [row] = pending(migrated)
    assert (row.provider, row.provider_user_id, row.provider_login) == (None, None, None)
    assert row.handle == "adalove" and row.voided_at is None  # the registration goes ahead
    link_path = _link_of(migrated)
    mailbox = _admins_hub(make_client)()
    page = mailbox.get(link_path)
    done = mailbox.post(
        link_path,
        data={"password": PASSWORD, **_form_of(page)},
        headers=SAME,
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    assert _identities(migrated) == []


@pytest.mark.parametrize("on_again", [False, True], ids=["off", "off_and_on_again"])
@pytest.mark.parametrize(
    "who", ["new_identity", "linked_identity", "address_of_an_account", "provider_fails"]
)
def test_a_provider_turned_off_while_it_answers_makes_nothing(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    on_again: bool,
    who: str,
) -> None:
    """§2.11.1: the callback consumes the flow, then asks the provider. A provider turned off
    while it answers (and, in the second case, on again before the answer is acted on) makes
    neither a sign-up draft for an identity no account has nor a session for a linked one, and
    no answer that depends on the identity follows: not step 3's `409` for an address that is
    an account's, not the provider's outage. Every case is the dead flow's page, `404`. Guard:
    `oauth._still_on`, which reads the consumed flow under lock first in the transaction that
    decides; the switch-off deletes consumed flows too (without it, the draft is stored and
    usable once the provider is on again, and an address of an account answers `409`)."""
    admin, visitor = _admin_and_visitor(make_client, migrated)
    if who == "linked_identity":
        link(migrated, factory.human(migrated, "ada"), "github", "4242")
    if who == "address_of_an_account":
        verified(migrated, factory.human(migrated, "ada"), "ada@example.org")
    real = oauth_providers.identify

    def answering(*args: Any, **kwargs: Any) -> Any:
        assert admin.patch(SWITCH, {"providers": {"github": False}}).status_code == 200
        if on_again:
            assert admin.patch(SWITCH, {"providers": {"github": True}}).status_code == 200
        if who == "provider_fails":
            raise oauth_providers.Unavailable()
        return real(*args, **kwargs)

    monkeypatch.setattr(oauth_providers, "identify", answering)
    answer = arrive(visitor, github)
    assert answer.status_code == 404, answer.text
    assert "This sign-in can no longer be used" in answer.text
    assert drafts(migrated) == [] and signup_cookie(answer) is None
    assert "maity_session" not in str(answer.headers.get_list("set-cookie"))
    with migrated.begin() as conn:
        made = select(t.human_session).where(t.human_session.c.method == "provider")
        assert conn.execute(made).all() == []


def test_a_flow_consumed_in_its_last_second_still_makes_its_draft(
    browser: Any,
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard above reads the consumed flow after the provider answered; a flow consumed just
    before its expiry is not deleted as expired before that read, since a used flow is kept 10
    minutes past its use. Guard: the `used_at` clause of `oauth_flows.forget_expired` (without
    it, another browser's `start` while the provider answers deletes the flow, and the dead flow's
    page answers a sign-up that was in time)."""
    query = start(browser, "github", github)
    last_second = clock.now() + timedelta(minutes=9, seconds=59)
    monkeypatch.setattr(clock, "now", lambda: last_second)
    real = oauth_providers.identify

    def answering(*args: Any, **kwargs: Any) -> Any:
        past = last_second + timedelta(seconds=2)
        monkeypatch.setattr(clock, "now", lambda: past)
        start(make_client(**ON), "gitlab")  # any browser's start deletes what has expired
        return real(*args, **kwargs)

    monkeypatch.setattr(oauth_providers, "identify", answering)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 303, answer.text
    assert len(drafts(migrated)) == 1


def test_a_draft_used_in_its_last_second_still_carries_its_identity(
    browser: Any,
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard above reads the used draft after the answer; a draft used just before its
    expiry is not deleted as expired before that read, since a used draft is kept 10 minutes past
    its use. Guard: the `used_at` clause of `oauth_signups.forget_expired` (without it, another
    browser's `start` in between deletes the draft and the identity is lost)."""
    arrive(browser, github)
    last_second = clock.now() + timedelta(minutes=9, seconds=59)
    monkeypatch.setattr(clock, "now", lambda: last_second)
    real = registration_routes._store

    def after_the_answer(*args: Any, **kwargs: Any) -> None:
        past = last_second + timedelta(seconds=2)
        monkeypatch.setattr(clock, "now", lambda: past)
        start(make_client(**ON), "gitlab")  # any browser's start deletes what has expired
        real(*args, **kwargs)

    monkeypatch.setattr(registration_routes, "_store", after_the_answer)
    assert browser.post(SIGNUP, json=BODY).status_code == 202
    [row] = pending(migrated)
    assert (row.provider, row.provider_user_id) == ("github", "4242")


def test_an_identity_linked_elsewhere_meanwhile_makes_the_completion_the_loser(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.3: an identity linked to another account in the meantime makes the completion the
    loser of §2.7.1's claim: "This link can no longer be used", nothing made. Guard: the unique
    constraint on the provider's user id, caught in `registration_accounts._link`."""
    link_path = _signed_up(browser, migrated, github)
    link(migrated, factory.human(migrated, "other"), "github", "4242")
    mailbox = browser_of(make_client, hub())
    page = mailbox.get(link_path)
    done = mailbox.post(link_path, data={"password": PASSWORD, **_form_of(page)}, headers=SAME)
    assert done.status_code == 404 and "This link no longer works." in done.text
    with migrated.begin() as conn:
        assert conn.execute(select(t.human).where(t.human.c.handle == "adalove")).all() == []
        assert account_addresses.holder_of(conn, "ada@example.org") is None
    assert all(row.voided_at is not None for row in pending(migrated))


@pytest.mark.parametrize("taken", ["before", "after"])
def test_a_handle_taken_at_completion_is_asked_for_anew(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub, taken: str
) -> None:
    """§2.11.3: under `allowlist` whether the handle is taken is decided at completion, which
    asks for a new one whenever the chosen one is taken then, before or after the `POST`."""
    if taken == "before":
        factory.human(migrated, "adalove")
    link_path = _signed_up(browser, migrated, github)
    if taken == "after":
        factory.human(migrated, "adalove")
    mailbox = browser_of(make_client, hub())
    page = mailbox.get(link_path)
    refused = mailbox.post(link_path, data={"password": PASSWORD, **_form_of(page)}, headers=SAME)
    assert refused.status_code == 400 and 'name="handle"' in refused.text
    assert 'value="adalove"' in refused.text and 'name="display_name"' not in refused.text
    done = mailbox.post(
        link_path,
        data={"password": PASSWORD, "handle": "adalovelace", **_form_of(refused)},
        headers=SAME,
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    with migrated.begin() as conn:
        made = conn.execute(select(t.human).where(t.human.c.handle == "adalovelace")).one()
    assert made.display_name == "Ada" and _identities(migrated)[0].human_id == made.id


def test_the_terms_accepted_on_the_sign_up_page_count_until_they_change(
    make_client: ClientFactory, maintainer: str, migrated: Engine, github: GitHub
) -> None:
    """The terms version the sign-up page accepted is recorded at completion while it is the
    instance's; a changed version is asked again, unchecked (§2.7.2)."""
    browser = browser_of(make_client, hub(**TERMS))
    link_path = _signed_up(browser, migrated, github, terms_version="2026-10")
    newer = hub(MAITY_TERMS_URL="https://example.com/terms", MAITY_TERMS_VERSION="2026-12")
    mailbox = browser_of(make_client, newer)
    page = mailbox.get(link_path)
    assert 'name="terms_accepted"' in page.text and "2026-12" in page.text
    same = browser_of(make_client, hub(**TERMS))
    page = same.get(link_path)
    assert 'name="terms_accepted"' not in page.text
    done = same.post(
        link_path,
        data={"password": PASSWORD, **_form_of(page)},
        headers=SAME,
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    with migrated.begin() as conn:
        made = conn.execute(select(t.human).where(t.human.c.handle == "adalove")).one()
    assert made.terms_version == "2026-10" and made.terms_accepted_at is not None


def test_no_way_around_the_second_factor_or_into_an_existing_account(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    """A provider sign-up never yields a session: not at the callback, not at the `POST`; an
    enrolled human's address gets step 3's page and no session, so the second factor is never
    skipped. Guard: step 3 in `oauth._before_the_draft`; the `POST` sets no session cookie."""
    ada = factory.human(migrated, "ada")
    verified(migrated, ada, "ada@example.org")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.second_factor).values(
                human_id=ada, secret=b"x", enrolled_at=clock.now(), generation=1
            )
        )
    answer = arrive(browser, github)
    assert answer.status_code == 409 and "maity_session" not in browser.cookies
    github.emails = [{"email": "new@example.org", "primary": True, "verified": True}]
    arrive(browser, github)
    posted = browser.post(SIGNUP, json=BODY)
    assert posted.status_code == 202 and "maity_session" not in browser.cookies
    with migrated.begin() as conn:
        assert conn.execute(select(t.human_session)).all() == []
