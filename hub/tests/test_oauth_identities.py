"""docs/api.md §2.11.5 & §2.11.6: linking and unlinking GitHub or GitLab identities,
the callback's session-bound link flow, security notifications and immediate mail, and
identities in the export.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import Engine, delete, event, insert, select, update

from maity_hub import (
    account_deletion,
    clock,
    export,
    forge,
    ids,
    maintenance,
    outbound,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import oauth_flows, passwords, sessions, sign_in_settings
from maity_hub.auth import oauth_providers as providers
from maity_hub.notifications import mailer
from tests import factory
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows, same_for_3_and_30
from tests.test_oauth_sign_in import (
    CODE,
    GITHUB_CLIENT,
    NAVIGATE,
    ON,
    GitHub,
    GitLab,
)
from tests.test_two_factor import code_now

SECRET_KEY = b"0" * 32
HUB_ON = {
    **ON,
    "public_url": "https://hub.example",
    "allow_plain_http": False,
    "secret_key": SECRET_KEY,
}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    fake = GitHub()
    monkeypatch.setattr(forge, "request", fake)
    return fake


@pytest.fixture
def gitlab(monkeypatch: pytest.MonkeyPatch) -> Iterator[GitLab]:
    fake = GitLab()
    monkeypatch.setattr(outbound, "read", fake)
    providers.forget_keys()
    yield fake
    providers.forget_keys()


def _csrf(client: Any) -> dict[str, str]:
    token = client.cookies.get("maity_csrf") or ""
    return {"X-CSRF-Token": token, "Sec-Fetch-Site": "same-origin"}


def _login_human(client: Any, engine: Engine, handle: str = "ada") -> str:
    human_id = factory.human(engine, handle)
    r = factory.login(client, human_id, engine=engine)
    assert r.status_code == 200, r.text
    return human_id


def _start_and_link_github(
    client: Any, gh: GitHub, *, headers: dict[str, str] | None = None
) -> tuple[Any, Any, str]:
    started = client.post(
        "/api/v1/me/identities/github/start",
        headers={**_csrf(client), **(headers or {})},
    )
    assert started.status_code == 200, started.text
    url = started.json()["authorize_url"]
    qs = parse_qs(urlsplit(url).query)
    gh.challenge = qs["code_challenge"][0]
    state = qs["state"][0]
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={state}",
        headers={**NAVIGATE, "User-Agent": "Mozilla/5.0 Firefox/120.0 Linux"},
        follow_redirects=False,
    )
    return started, cb, state


@flat_rows("/me/identities")
def test_the_identities_cost_the_same_for_3_and_for_30(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A human holds at most one identity per provider, so the rows beyond the two providers
    are written directly, with provider names the routes never create."""
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    # The labels know the extra provider names for this test only.
    monkeypatch.setattr(
        sign_in_settings,
        "LABELS",
        {**sign_in_settings.LABELS, **{f"p{n}": f"P{n}" for n in range(30)}},
    )
    count = iter(range(1000))

    def grow(n: int) -> None:
        now = clock.now()
        with migrated.begin() as conn:
            for _ in range(n):
                i = next(count)
                conn.execute(
                    insert(t.sign_in_identity).values(
                        id=ids.new_id("sign_in_identity"),
                        human_id=human_id,
                        provider=f"p{i}",
                        provider_user_id=str(i),
                        login=f"login-{i}",
                        linked_at=now,
                    )
                )

    same_for_3_and_30(migrated, "/me/identities", lambda: client.get("/api/v1/me/identities"), grow)


def test_list_link_unlink_and_idempotency(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")

    # Initially empty, Cache-Control: no-store.
    listed = client.get("/api/v1/me/identities")
    assert listed.status_code == 200
    assert listed.headers.get("cache-control") == "no-store"
    assert listed.json() == {"items": []}

    # Start and complete GitHub link (even without a verified address: §2.11.2).
    github.emails = [
        {"email": "4242+ada@users.noreply.github.com", "primary": True, "verified": True}
    ]
    started, cb, _ = _start_and_link_github(client, github)
    assert started.headers.get("cache-control") == "no-store"
    assert cb.status_code == 303
    assert cb.headers["location"] == "/account/security"
    assert cb.headers.get("referrer-policy") == "no-referrer"
    assert "Max-Age=0" in (cb.headers.get("set-cookie") or "") or 'maity_oauth=""' in (
        cb.headers.get("set-cookie") or ""
    )

    listed = client.get("/api/v1/me/identities")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["id"].startswith("idn-")
    assert item["provider"] == "github"
    assert item["label"] == "GitHub"
    assert item["login"] == "ada-gh"
    assert item["linked_at"] is not None
    assert item["last_used_at"] is None

    # Starting again for already-linked provider -> 409 provider_linked and no flow created.
    with migrated.begin() as conn:
        flows_before = conn.execute(select(t.oauth_flow)).all()
    again = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert again.status_code == 409
    assert again.json()["error"]["details"]["reason"] == "provider_linked"
    with migrated.begin() as conn:
        flows_after = conn.execute(select(t.oauth_flow)).all()
    assert len(flows_after) == len(flows_before)

    # Unlink -> 204, ends no session, records identity_unlinked.
    identity_id = item["id"]
    removed = client.delete(f"/api/v1/me/identities/{identity_id}", headers=_csrf(client))
    assert removed.status_code == 204
    assert client.get("/api/v1/me/identities").json() == {"items": []}

    # Repeated DELETE of caller's own unlinked id -> 204 (idempotent), no second record.
    with migrated.begin() as conn:
        unlinked_before = conn.execute(
            select(t.account_record).where(
                t.account_record.c.human_id == human_id,
                t.account_record.c.type == "identity_unlinked",
            )
        ).all()
    assert len(unlinked_before) == 1
    repeat = client.delete(f"/api/v1/me/identities/{identity_id}", headers=_csrf(client))
    assert repeat.status_code == 204
    with migrated.begin() as conn:
        unlinked_after = conn.execute(
            select(t.account_record).where(
                t.account_record.c.human_id == human_id,
                t.account_record.c.type == "identity_unlinked",
            )
        ).all()
    assert len(unlinked_after) == 1

    # Unknown id -> 404 not_found.
    missing = client.delete("/api/v1/me/identities/idn-000000000000", headers=_csrf(client))
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_gitlab_link_without_email_and_export(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    client = make_client(**HUB_ON)
    gitlab.claims = {"email": None, "email_verified": None}
    grace_id = _login_human(client, migrated, "grace")

    started = client.post("/api/v1/me/identities/gitlab/start", headers=_csrf(client))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    gitlab.challenge = qs["code_challenge"][0]
    gitlab.nonce = qs["nonce"][0]
    cb = client.get(
        f"/api/v1/auth/oauth/gitlab/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 303
    assert cb.headers["location"] == "/account/security"

    # Export carries identities and identity_linked record (§2.11.6).
    exp = client.get("/api/v1/me/export")
    assert exp.status_code == 200, exp.text
    body = exp.json()
    assert len(body["identities"]) == 1
    assert body["identities"][0]["provider"] == "gitlab"
    assert body["identities"][0]["provider_user_id"] == "77"
    assert body["identities"][0]["login"] == "ada-gl"
    assert body["identities"][0]["linked_at"] is not None
    assert body["identities"][0]["last_used_at"] is None
    linked_recs = [r for r in body["account_records"] if r["type"] == "identity_linked"]
    assert len(linked_recs) == 1
    assert linked_recs[0]["data"]["provider"] == "gitlab"
    assert linked_recs[0]["data"]["login"] == "ada-gl"
    assert "ip" in linked_recs[0]["data"]

    # Unlink -> identity_unlinked also appears in export.
    ident_id = client.get("/api/v1/me/identities").json()["items"][0]["id"]
    deleted = client.delete(f"/api/v1/me/identities/{ident_id}", headers=_csrf(client))
    assert deleted.status_code == 204
    with migrated.begin() as conn:
        exp2 = export.build(conn, grace_id, clock.now())
    assert exp2["identities"] == []
    unlinked_recs = [r for r in exp2["account_records"] if r["type"] == "identity_unlinked"]
    assert len(unlinked_recs) == 1
    assert unlinked_recs[0]["data"]["provider"] == "gitlab"
    assert unlinked_recs[0]["data"]["login"] == "ada-gl"


def test_proof_order_good_standing_reauth_step_up(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")

    # Enrol TOTP so step-up is required.
    started_totp = client.post("/api/v1/auth/second-factor/totp", headers=_csrf(client))
    assert started_totp.status_code == 200
    secret = base64.b32decode(started_totp.json()["secret"])
    code = code_now(secret, clock.now())
    confirm = client.post(
        "/api/v1/auth/second-factor/totp/confirm",
        json={"code": code},
        headers=_csrf(client),
    )
    assert confirm.status_code == 200

    # Make the session NOT in good standing, stale password_at, stale second_factor_at.
    old = clock.now() - timedelta(minutes=20)
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.human_id == human_id)
            .values(
                method="email",
                confirmed_at=None,
                second_factor=None,
                password_at=old,
                second_factor_at=old,
            )
        )

    # 1. Good standing checked first.
    r1 = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert r1.status_code == 403
    assert r1.json()["error"]["details"]["reason"] == "not_in_good_standing"

    # Also on DELETE.
    r1d = client.delete("/api/v1/me/identities/idn-000000000000", headers=_csrf(client))
    assert r1d.status_code == 403
    assert r1d.json()["error"]["details"]["reason"] == "not_in_good_standing"

    # Restore good standing, keep password_at and second_factor_at stale.
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.human_id == human_id)
            .values(method="password")
        )

    # 2. Reauthentication checked second on start.
    r2 = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert r2.status_code == 403
    assert r2.json()["error"]["details"]["reason"] == "reauthentication_required"

    # On DELETE, password_at is NOT required — goes straight to step_up_required!
    r2d = client.delete("/api/v1/me/identities/idn-000000000000", headers=_csrf(client))
    assert r2d.status_code == 403
    assert r2d.json()["error"]["details"]["reason"] == "step_up_required"

    # Reauthenticate password, keep second_factor_at stale.
    reauth = client.post(
        "/api/v1/auth/reauthenticate",
        json={"password": factory.PASSWORD},
        headers=_csrf(client),
    )
    assert reauth.status_code == 200

    # 3. Step-up checked third on start.
    r3 = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert r3.status_code == 403
    assert r3.json()["error"]["details"]["reason"] == "step_up_required"

    # Complete step-up -> start succeeds!
    su = client.post(
        "/api/v1/auth/second-factor/verify",
        json={"code": code_now(secret, clock.now() + timedelta(seconds=30))},
        headers=_csrf(client),
    )
    assert su.status_code == 200
    r4 = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert r4.status_code == 200


def test_callback_session_binding_inside_consuming_update(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """Guard: a link flow cannot be completed from another session or without its session;
    failed attempts neither consume the flow nor clear the cookie."""
    client_a = make_client(**HUB_ON)
    client_b = make_client(**HUB_ON)
    _login_human(client_a, migrated, "ada")
    _login_human(client_b, migrated, "bob")

    started = client_a.post("/api/v1/me/identities/github/start", headers=_csrf(client_a))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]
    state = qs["state"][0]
    oauth_cookie = client_a.cookies.get(oauth_flows.COOKIE)
    assert oauth_cookie

    # Another browser (bob's session) presenting ada's cookie -> 404 dead, flow untouched.
    client_b.cookies.set(oauth_flows.COOKIE, oauth_cookie, path=oauth_flows.COOKIE_PATH)
    cb_bob = client_b.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={state}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb_bob.status_code == 404
    assert github.exchanges == 0  # provider was never called
    assert "maity_oauth" not in (cb_bob.headers.get("set-cookie") or "")

    # Original browser (ada's session) STILL completes the untouched flow!
    cb_ada = client_a.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={state}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb_ada.status_code == 303
    assert cb_ada.headers["location"] == "/account/security"
    assert len(client_a.get("/api/v1/me/identities").json()["items"]) == 1
    assert len(client_b.get("/api/v1/me/identities").json()["items"]) == 0


def test_identity_linked_to_another_account_and_foreign_unlink_refused(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    client_a = make_client(**HUB_ON)
    client_b = make_client(**HUB_ON)
    _login_human(client_a, migrated, "ada")
    _login_human(client_b, migrated, "bob")

    # Ada links GitHub user 4242.
    _, cb_a, _ = _start_and_link_github(client_a, github)
    assert cb_a.status_code == 303
    ada_ident_id = client_a.get("/api/v1/me/identities").json()["items"][0]["id"]

    # Bob tries to link the SAME GitHub user 4242 -> 409 identity_linked page.
    _, cb_b, _ = _start_and_link_github(client_b, github)
    assert cb_b.status_code == 409
    assert "linked to another Maity account" in cb_b.text
    assert client_b.get("/api/v1/me/identities").json() == {"items": []}

    # Bob tries to unlink Ada's live identity -> 404 not_found, Ada keeps it.
    r_live = client_b.delete(f"/api/v1/me/identities/{ada_ident_id}", headers=_csrf(client_b))
    assert r_live.status_code == 404
    assert len(client_a.get("/api/v1/me/identities").json()["items"]) == 1

    # Ada unlinks it, then Bob tries to delete Ada's unlinked id -> STILL 404 not_found!
    del_a = client_a.delete(f"/api/v1/me/identities/{ada_ident_id}", headers=_csrf(client_a))
    assert del_a.status_code == 204
    r_unlinked = client_b.delete(f"/api/v1/me/identities/{ada_ident_id}", headers=_csrf(client_b))
    assert r_unlinked.status_code == 404


def test_last_sign_in_method_refused_without_password(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    now = clock.now()
    id_gh = ids.new_id("sign_in_identity")
    id_gl = ids.new_id("sign_in_identity")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == human_id)
            .values(password_hash=passwords.DUMMY_HASH)
        )
        conn.execute(
            insert(t.sign_in_identity).values(
                [
                    {
                        "id": id_gh,
                        "human_id": human_id,
                        "provider": "github",
                        "provider_user_id": "101",
                        "login": "ada-gh",
                        "linked_at": now,
                        "last_used_at": None,
                    },
                    {
                        "id": id_gl,
                        "human_id": human_id,
                        "provider": "gitlab",
                        "provider_user_id": "202",
                        "login": "ada-gl",
                        "linked_at": now,
                        "last_used_at": None,
                    },
                ]
            )
        )
    # With 2 identities and no password, unlinking one succeeds.
    assert client.delete(f"/api/v1/me/identities/{id_gh}", headers=_csrf(client)).status_code == 204
    # Unlinking the last identity is refused with last_sign_in_method!
    refused = client.delete(f"/api/v1/me/identities/{id_gl}", headers=_csrf(client))
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "last_sign_in_method"
    assert len(client.get("/api/v1/me/identities").json()["items"]) == 1


def test_maintenance_refuses_start_and_link_callback(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")

    # Start a link flow BEFORE maintenance begins.
    started = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]
    state = qs["state"][0]

    # Start a running maintenance window.
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.maintenance_window).values(
                id="mnt-identities",
                starts_at=now - timedelta(minutes=1),
                ends_at=now + timedelta(minutes=30),
                text="planned",
                created_by=human_id,
                created_at=now,
                updated_by=human_id,
                updated_at=now,
            )
        )
    maintenance.forget()

    # POST /me/identities/github/start is 503 maintenance (middleware).
    start_maint = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert start_maint.status_code == 503
    assert start_maint.json()["error"]["code"] == "maintenance"

    # Link callback during maintenance -> 503, clears cookie, links nothing, no provider call.
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={state}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 503
    assert cb.headers.get("referrer-policy") == "no-referrer"
    assert github.exchanges == 0
    with migrated.begin() as conn:
        assert conn.execute(select(t.sign_in_identity)).all() == []


def test_rate_limit_five_per_hour_per_human(make_client: ClientFactory, migrated: Engine) -> None:
    client = make_client(**HUB_ON)
    _login_human(client, migrated, "ada")
    for _ in range(5):
        r = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
        assert r.status_code == 200
    r6 = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert r6.status_code == 429
    assert r6.json()["error"]["code"] == "rate_limited"


def test_agents_and_runners_get_humans_only(make_client: ClientFactory, migrated: Engine) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    proj = factory.project(migrated, "p1", owner_id=human_id)
    bot = factory.agent(migrated, proj, human_id)
    headers = {"Authorization": f"Bearer {bot.value}"}

    for method, path in [
        ("GET", "/api/v1/me/identities"),
        ("POST", "/api/v1/me/identities/github/start"),
        ("DELETE", "/api/v1/me/identities/idn-000000000000"),
    ]:
        r = client.request(method, path, headers=headers)
        assert r.status_code == 403, (method, path, r.text)
        assert r.json()["error"]["details"]["reason"] == "humans_only"


def test_concurrent_unlink_during_sign_in_rowcount_check(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Part-1 review (Google P3-3): if an identity is unlinked after `_sign_in`'s initial read
    and before `_session_for`'s update, the update's rowcount check stops the sign-in and
    answers the dead-flow page (not the unknown-identity page)."""
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    _, cb, _ = _start_and_link_github(client, github)
    assert cb.status_code == 303

    # Start a sign-in flow on a fresh unauthenticated client.
    anon = make_client(**HUB_ON)
    s = anon.post(
        "/api/v1/auth/oauth/github/start",
        json={"next": "/"},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert s.status_code == 200
    qs = parse_qs(urlsplit(s.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]

    # Hook `write_guard.share` inside `_session_for` (which runs after `_sign_in`'s initial
    # `select(t.sign_in_identity)` found `linked`) to remove the identity row before the update.
    real_share = write_guard.share
    hit = False

    def unlink_before_refresh(conn: Any, target_human_id: str) -> None:
        nonlocal hit
        real_share(conn, target_human_id)
        hit = True
        conn.execute(delete(t.sign_in_identity).where(t.sign_in_identity.c.human_id == human_id))

    monkeypatch.setattr(write_guard, "share", unlink_before_refresh)
    res = anon.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert hit, "_session_for was not entered"
    assert res.status_code == 404
    assert "can no longer be used" in res.text  # dead flow page, not _unknown
    assert "maity_session" not in (res.headers.get("set-cookie") or "")


def test_security_notifications_immediate_mail_and_account_deletion(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")

    # Give Ada a verified email with security mode = off (AT_ONCE still mails at once!).
    with migrated.begin() as conn:
        conn.execute(
            insert(t.notification_settings).values(
                human_id=human_id,
                address="ada@example.org",
                address_normalized="ada@example.org",
                address_status="verified",
                verified_at=clock.now(),
                preferences={"kinds": {"security": {"mode": "off"}}},
                epoch=0,
                hard_failures=0,
                updated_at=clock.now(),
            )
        )

    # Use a dotted provider login to verify §18.5 defanging in immediate security mail bodies.
    github.user = {"id": 4242, "login": "verify.evil.example"}
    _, cb, _ = _start_and_link_github(client, github)
    assert cb.status_code == 303
    ident_id = client.get("/api/v1/me/identities").json()["items"][0]["id"]
    del_resp = client.delete(f"/api/v1/me/identities/{ident_id}", headers=_csrf(client))
    assert del_resp.status_code == 204

    # Bell items include both security notifications.
    bell_resp = client.get("/api/v1/me/notifications")
    assert bell_resp.status_code == 200, bell_resp.text
    titles = [i["title"] for i in bell_resp.json()["items"] if i["kind"] == "security"]
    assert any("GitHub account linked (verify.evil.example)" in title for title in titles), titles
    assert any("GitHub account unlinked (verify.evil.example)" in title for title in titles), titles

    # Run mailer.for_human: both AT_ONCE records queue immediate security mails even with
    # security mode off, and both subjects and bodies defang the provider login (§18.5).
    with migrated.begin() as conn:
        queued = mailer.for_human(conn, human_id, SECRET_KEY, "https://hub.example")
        mails = conn.execute(
            select(t.mail_outbox)
            .where(t.mail_outbox.c.human_id == human_id, t.mail_outbox.c.kind == "security")
            .order_by(t.mail_outbox.c.id)
        ).all()
    assert queued == 2 and len(mails) == 2
    assert any("GitHub account linked" in m.subject for m in mails)
    assert any("GitHub account unlinked" in m.subject for m in mails)
    for m in mails:
        assert "verify[.]evil[.]example" in m.subject
        assert "verify[.]evil[.]example" in m.body
        assert "verify.evil.example" not in m.subject
        assert "verify.evil.example" not in m.body

    # Account deletion removes sign_in_identity_unlinked too.
    with migrated.begin() as conn:
        assert conn.execute(
            select(t.sign_in_identity_unlinked).where(
                t.sign_in_identity_unlinked.c.human_id == human_id
            )
        ).all()
        account_deletion._end_access(
            conn,
            client.app.state.settings,  # type: ignore[attr-defined]
            human_id,
        )
        assert (
            conn.execute(
                select(t.sign_in_identity_unlinked).where(
                    t.sign_in_identity_unlinked.c.human_id == human_id
                )
            ).all()
            == []
        )


def test_provider_linked_race_on_callback(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """If the account links the same provider while a link flow is in flight, the callback
    answers the 409 provider_linked page and links nothing."""
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    started = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]

    # Meanwhile, another flow linked a GitHub identity to Ada's account.
    with migrated.begin() as conn:
        conn.execute(
            insert(t.sign_in_identity).values(
                id=ids.new_id("sign_in_identity"),
                human_id=human_id,
                provider="github",
                provider_user_id="9999",
                login="other-gh",
                linked_at=clock.now(),
                last_used_at=None,
            )
        )

    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 409
    assert "already linked to your Maity account" in cb.text
    items = client.get("/api/v1/me/identities").json()["items"]
    assert len(items) == 1 and items[0]["login"] == "other-gh"


def test_flow_cookie_path_and_replacement_across_both_flow_types(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.2: one flow per browser across both `sign_in` and `link` flows. The flow cookie's
    path `/api/v1` reaches both start routes so a new start retires the previous flow."""
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")

    # 1. link -> link: cookie carries Path=/api/v1 and second link start retires the first.
    first = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert first.status_code == 200, first.text
    [header] = [
        c
        for c in first.headers.get_list("set-cookie")
        if c.startswith("maity_oauth=") and "Max-Age=0" not in c
    ]
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/api/v1", "Max-Age=600"):
        assert part in header, header
    first_state = parse_qs(urlsplit(first.json()["authorize_url"]).query)["state"][0]

    second = client.post("/api/v1/me/identities/gitlab/start", headers=_csrf(client))
    assert second.status_code == 200, second.text
    with migrated.begin() as conn:
        rows = conn.execute(select(t.oauth_flow)).all()
    assert [(r.purpose, r.provider) for r in rows] == [("link", "gitlab")]
    # The retired first flow's state no longer passes.
    dead = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={first_state}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert dead.status_code == 404

    # 2. link -> sign_in: starting a sign-in flow on the same browser retires the link flow.
    client.post("/api/v1/auth/logout", headers=_csrf(client))
    sign_in_start = client.post("/api/v1/auth/oauth/github/start", json={})
    assert sign_in_start.status_code == 200, sign_in_start.text
    with migrated.begin() as conn:
        rows = conn.execute(select(t.oauth_flow)).all()
    assert [(r.purpose, r.provider) for r in rows] == [("sign_in", "github")]

    # 3. sign_in -> link: logging in and starting a link flow retires the sign-in flow.
    r = factory.login(client, human_id, engine=migrated)
    assert r.status_code == 200, r.text
    third = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert third.status_code == 200, third.text
    with migrated.begin() as conn:
        rows = conn.execute(select(t.oauth_flow)).all()
    assert [(r.purpose, r.provider) for r in rows] == [("link", "github")]
    qs = parse_qs(urlsplit(third.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 303


LEGACY_PATH = "/api/v1/auth/oauth"


def _oauth_cookies(client: Any) -> dict[str, str]:
    """The browser's `maity_oauth` cookies by path."""
    return {c.path: c.value for c in client.cookies.jar if c.name == oauth_flows.COOKIE}


def _flow_cookie_headers(answer: Any) -> list[str]:
    return [c for c in answer.headers.get_list("set-cookie") if c.startswith("maity_oauth=")]


def _is_expiry_on(header: str, path: str) -> bool:
    return "Max-Age=0" in header and f"Path={path}" in header.split("; ")


def _upgraded_browser_with_old_sign_in(client: Any) -> tuple[str, str]:
    """A sign-in flow whose cookie the browser holds on the old narrow path, as a browser
    that started it before the path was widened to `/api/v1`. Returns (cookie, state)."""
    started = client.post("/api/v1/auth/oauth/github/start", json={})
    assert started.status_code == 200, started.text
    state = parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]
    value = _oauth_cookies(client)[oauth_flows.COOKIE_PATH]
    client.cookies.delete(oauth_flows.COOKIE, path=oauth_flows.COOKIE_PATH)
    client.cookies.set(oauth_flows.COOKIE, value, domain="hub.example", path=LEGACY_PATH)
    assert _oauth_cookies(client) == {LEGACY_PATH: value}
    return value, state


def test_browser_with_old_path_cookie_loses_it_on_link_start_and_completion(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """A browser upgrading with a sign-in in flight keeps `maity_oauth` on
    `/api/v1/auth/oauth`. Link start never receives that cookie, so its answer expires the
    old path; completing the new flow expires it too, and the old sign-in is unusable."""
    client = make_client(**HUB_ON)
    old_cookie, old_state = _upgraded_browser_with_old_sign_in(client)
    _login_human(client, migrated, "ada")

    link = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert link.status_code == 200, link.text
    headers = _flow_cookie_headers(link)
    assert any("Max-Age=600" in h and "Path=/api/v1" in h.split("; ") for h in headers), headers
    assert any(_is_expiry_on(h, LEGACY_PATH) for h in headers), headers
    cookies = _oauth_cookies(client)
    assert LEGACY_PATH not in cookies, cookies
    assert oauth_flows.COOKIE_PATH in cookies and cookies[oauth_flows.COOKIE_PATH] != old_cookie

    # Put the old-path cookie back, as if the link had been started before this expiry
    # existed: completing the link flow still expires it.
    client.cookies.set(oauth_flows.COOKIE, old_cookie, domain="hub.example", path=LEGACY_PATH)
    qs = parse_qs(urlsplit(link.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 303, cb.text
    headers = _flow_cookie_headers(cb)
    assert any(_is_expiry_on(h, oauth_flows.COOKIE_PATH) for h in headers), headers
    assert any(_is_expiry_on(h, LEGACY_PATH) for h in headers), headers
    assert LEGACY_PATH not in _oauth_cookies(client)

    # The browser no longer holds the old sign-in's cookie, so it cannot complete it.
    old = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={old_state}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert old.status_code == 404


def test_browser_with_old_path_cookie_loses_it_on_sign_in_start(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A new sign-in start expires a `maity_oauth` left on `/api/v1/auth/oauth`."""
    client = make_client(**HUB_ON)
    old_cookie, _ = _upgraded_browser_with_old_sign_in(client)
    again = client.post("/api/v1/auth/oauth/gitlab/start", json={})
    assert again.status_code == 200, again.text
    headers = _flow_cookie_headers(again)
    assert any(_is_expiry_on(h, LEGACY_PATH) for h in headers), headers
    cookies = _oauth_cookies(client)
    assert LEGACY_PATH not in cookies, cookies
    assert cookies.get(oauth_flows.COOKIE_PATH) not in (None, old_cookie)
    with migrated.begin() as conn:
        rows = conn.execute(select(t.oauth_flow)).all()
    assert [(r.purpose, r.provider) for r in rows] == [("sign_in", "gitlab")]


def test_callback_that_consumed_nothing_keeps_the_old_path_cookie(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A callback that fails before consuming leaves the old-path cookie as it leaves the
    flow (§2.11.2)."""
    client = make_client(**HUB_ON)
    old_cookie, _ = _upgraded_browser_with_old_sign_in(client)
    dead = client.get(
        "/api/v1/auth/oauth/github/callback?code=x&state=made-up",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert dead.status_code == 404
    assert _flow_cookie_headers(dead) == []
    assert _oauth_cookies(client) == {LEGACY_PATH: old_cookie}


def test_link_callback_refuses_session_revoked_during_provider_exchange(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """If the starting session ends after `consume` while the provider exchange is in flight,
    the callback answers the 404 dead-flow page and links nothing."""
    client = make_client(**HUB_ON)
    human_id = _login_human(client, migrated, "ada")
    started = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]

    def revoke_in_flight() -> None:
        with migrated.begin() as conn:
            sessions.end_where(conn, t.human_session.c.human_id == human_id, "revoked")

    github.during_exchange = revoke_in_flight
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 404
    with migrated.begin() as conn:
        assert conn.execute(select(t.sign_in_identity)).all() == []
        linked_records = conn.execute(
            select(t.account_record).where(t.account_record.c.type == "identity_linked")
        ).all()
        assert linked_records == []


@pytest.mark.parametrize("on_again", [False, True], ids=["off", "off_and_on_again"])
def test_link_callback_makes_nothing_when_the_provider_is_turned_off_during_the_exchange(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    on_again: bool,
) -> None:
    """§2.11.1: a callback that consumed its flow before the provider was turned off and is
    still waiting for the provider makes nothing and shows the dead flow's page, also when the
    provider is on again by then. For a link flow that means no identity and no
    identity_linked record. Guard: oauth._link reads the consumed flow under lock first
    (without it, the identity is linked, 303)."""
    from tests.test_oauth_signup import SWITCH, _admin_and_visitor

    admin, _ = _admin_and_visitor(make_client, migrated)
    client = make_client(sign_in_github_client=GITHUB_CLIENT)
    _login_human(client, migrated, "ada")
    started = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert started.status_code == 200, started.text
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]

    def switch_off_in_flight() -> None:
        assert admin.patch(SWITCH, {"providers": {"github": False}}).status_code == 200
        if on_again:
            assert admin.patch(SWITCH, {"providers": {"github": True}}).status_code == 200

    github.during_exchange = switch_off_in_flight
    cb = client.get(
        f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert cb.status_code == 404, cb.text
    with migrated.begin() as conn:
        assert conn.execute(select(t.sign_in_identity)).all() == []
        linked_records = conn.execute(
            select(t.account_record).where(t.account_record.c.type == "identity_linked")
        ).all()
        assert linked_records == []


def test_link_rechecks_session_under_lock_and_uses_for_update(
    make_client: ClientFactory,
    migrated: Engine,
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard for #2854 P2 security: `identities.link` acquires `account_lock` and locks
    `human_session` with `FOR UPDATE` before checking liveness, so a session revoked while
    waiting on locks cannot commit a link."""
    client = make_client(**HUB_ON)
    _login_human(client, migrated, "ada")
    started = client.post("/api/v1/me/identities/github/start", headers=_csrf(client))
    assert started.status_code == 200
    qs = parse_qs(urlsplit(started.json()["authorize_url"]).query)
    github.challenge = qs["code_challenge"][0]

    for_update_seen: list[bool] = []
    real_share = write_guard.share

    def revoke_while_waiting_for_lock(conn: Any, target_human_id: str) -> None:
        real_share(conn, target_human_id)
        # Simulate session revocation landing right as we take the account lock: a pre-lock
        # snapshot would miss this update, while re-reading under FOR UPDATE observes it.
        sessions.end_where(conn, t.human_session.c.human_id == target_human_id, "revoked")

    def inspect_execute(
        conn: Any, clauseelement: Any, multiparams: Any, params: Any, execution_options: Any
    ) -> None:
        if getattr(clauseelement, "_for_update_arg", None) is not None:
            froms = getattr(clauseelement, "get_final_froms", lambda: ())()
            if any(getattr(f, "name", None) == "human_session" for f in froms):
                for_update_seen.append(True)

    monkeypatch.setattr(write_guard, "share", revoke_while_waiting_for_lock)
    event.listen(migrated, "before_execute", inspect_execute)
    try:
        cb = client.get(
            f"/api/v1/auth/oauth/github/callback?code={CODE}&state={qs['state'][0]}",
            headers=NAVIGATE,
            follow_redirects=False,
        )
    finally:
        event.remove(migrated, "before_execute", inspect_execute)

    assert cb.status_code == 404
    assert for_update_seen, "identities.link must lock human_session with FOR UPDATE"
    with migrated.begin() as conn:
        assert conn.execute(select(t.sign_in_identity)).all() == []
        linked_records = conn.execute(
            select(t.account_record).where(t.account_record.c.type == "identity_linked")
        ).all()
        assert linked_records == []
