"""docs/api.md §2.11: sign-in with GitHub or GitLab, part 1 (the flow, its checks, the sign-in of
a linked identity). The providers are fakes in place of the two transports (`forge.request` for
GitHub, `outbound.read` for gitlab.com): no test reaches the network.

Each attack test names its guard; the counter-check (CONTRIBUTING.md, "Evidence") is the same
test run with that guard removed, which fails for the reason the test states."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import Engine, insert, select, update

from maity_hub import b64url, clock, forge, ids, maintenance, outbound
from maity_hub import tables as t
from maity_hub.auth import caller as caller_module
from maity_hub.auth import oauth_flows
from maity_hub.auth import oauth_providers as providers
from maity_hub.config import ConfigError, ProviderClient, Settings
from tests import factory, flow
from tests.conftest import ClientFactory

GITHUB_CLIENT = ProviderClient("gh-client", "gh-secret-x9q")
GITLAB_CLIENT = ProviderClient("gl-client", "gl-secret-x9q")
CODE = "the-code-x9q"
TOKEN = "gho_TOKEN_x9q"
NAVIGATE = {
    "Sec-Fetch-Site": "cross-site",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
}
NAVIGATE_LOWER = {name.lower(): value for name, value in NAVIGATE.items()}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEYS_URI = "https://gitlab.com/oauth/discovery/keys"
TOKEN_URI = "https://gitlab.com/oauth/token"


def _jwk(key: Any, kid: str) -> dict[str, Any]:
    numbers = key.public_key().public_numbers()

    def raw(value: int) -> str:
        return b64url.encode(value.to_bytes((value.bit_length() + 7) // 8, "big"))

    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": raw(numbers.n),
        "e": raw(numbers.e),
    }


def jwt(
    claims: dict[str, Any],
    header: dict[str, Any] | None = None,
    key: Any = KEY,
    raw_claims: bytes | None = None,
) -> str:
    """A compact JWS of `claims` (or of the bytes `raw_claims`), signed RS256 with `key`."""
    head = {"alg": "RS256", "kid": "k1", "typ": "JWT", **(header or {})}
    payload = raw_claims if raw_claims is not None else json.dumps(claims).encode()
    parts = [b64url.encode(json.dumps(head).encode()), b64url.encode(payload)]
    signed = ".".join(parts).encode()
    return ".".join([*parts, b64url.encode(key.sign(signed, padding.PKCS1v15(), hashes.SHA256()))])


# `forge.request` itself, before a test's fake stands in for it.
REAL_FORGE_REQUEST = forge.request


class _Answered:
    """What `forge._opener.open` hands back: a status and a JSON body, read as urllib's."""

    def __init__(self, status: int, body: bytes) -> None:
        self.status, self._body, self.length = status, body, len(body)
        self.headers: dict[str, str] = {}

    def read1(self, size: int) -> bytes:
        chunk, self._body = self._body[:size], self._body[size:]
        self.length -= len(chunk)
        return chunk

    def __enter__(self) -> _Answered:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def through_the_transport(status: int, answer: Any, path: str, kw: dict[str, Any]) -> Any:
    """The token exchange through the real `forge.request`, GitHub answering `status`."""
    opener = forge._opener
    saved = opener.open
    opener.open = lambda *_a, **_k: _Answered(status, json.dumps(answer).encode())  # type: ignore[method-assign]
    try:
        return REAL_FORGE_REQUEST(path, **kw)
    finally:
        opener.open = saved  # type: ignore[method-assign]


class GitHub:
    """GitHub as `forge.request` would reach it: the token endpoint checks PKCE as GitHub does."""

    def __init__(self) -> None:
        self.token_answer: Any = {"access_token": TOKEN, "token_type": "bearer"}
        self.user: Any = {"id": 4242, "login": "ada-gh"}
        self.emails: Any = [{"email": "ada@example.org", "primary": True, "verified": True}]
        self.calls: list[dict[str, Any]] = []
        self.challenge: str | None = None
        self.during_exchange: Callable[[], None] | None = None
        self.fail = False
        # Set: the token exchange goes through the real `forge.request`, answered so.
        self.token_status: int | None = None

    def __call__(self, path: str, **kw: Any) -> Any:
        self.calls.append({"path": path, **kw})
        if self.fail:
            raise forge.ForgeUnavailableError("no network in tests")
        if path == "/login/oauth/access_token":
            assert kw["host"] == "github.com" and kw["method"] == "POST"
            assert kw["accept"] == "application/json" and kw["source"] is None
            form = parse_qs(kw["data"].decode())
            assert form["client_id"] == ["gh-client"] and form["client_secret"] == ["gh-secret-x9q"]
            assert form["redirect_uri"] == ["https://hub.example/api/v1/auth/oauth/github/callback"]
            if self.during_exchange is not None:
                hook, self.during_exchange = self.during_exchange, None
                hook()
            if form["code"] != [CODE] or oauth_flows.challenge(form["code_verifier"][0]) != (
                self.challenge
            ):
                return {"error": "bad_verification_code", "error_description": "GH-TEXT-x9q"}
            if self.token_status is not None:
                return through_the_transport(self.token_status, self.token_answer, path, kw)
            return self.token_answer
        assert kw["authorization"] == f"Bearer {TOKEN}" and kw["source"] is None
        return {"/user": self.user, "/user/emails": self.emails}[path]

    @property
    def exchanges(self) -> int:
        return sum(1 for call in self.calls if call["path"] == "/login/oauth/access_token")


class GitLab:
    """gitlab.com as `outbound.read` would reach it."""

    def __init__(self) -> None:
        self.discovery: Any = {
            "issuer": "https://gitlab.com",
            "authorization_endpoint": "https://gitlab.com/oauth/authorize",
            "token_endpoint": TOKEN_URI,
            "jwks_uri": KEYS_URI,
        }
        self.keys: Any = {"keys": [_jwk(KEY, "k1")]}
        self.claims: dict[str, Any] = {}  # over the valid ones; None drops a claim
        self.header: dict[str, Any] = {}
        self.key: Any = KEY
        self.nonce: str | None = None
        self.challenge: str | None = None
        self.reads: list[str] = []
        self.token_status = 200  # the token endpoint's status
        self.raw_claims: bytes | None = None  # set: the token's payload, as these bytes
        self.discovery_status = 200  # the discovery document's status
        self.twice: tuple[str, Any] | None = None  # set: this claim named twice, first so

    def token(self) -> str:
        now = int(clock.now().timestamp())
        claims: dict[str, Any] = {
            "iss": "https://gitlab.com",
            "aud": "gl-client",
            "sub": "77",
            "nickname": "ada-gl",
            "email": "ada@example.org",
            "email_verified": True,
            "nonce": self.nonce,
            "iat": now,
            "exp": now + 120,
        }
        claims.update(self.claims)
        kept = {k: v for k, v in claims.items() if v is not None}
        raw = self.raw_claims
        if self.twice is not None:  # a claim named twice, the valid value last
            name, value = self.twice
            raw = f"{{{json.dumps(name)}: {json.dumps(value)}, {json.dumps(kept)[1:]}".encode()
        return jwt(kept, self.header, self.key, raw)

    def __call__(self, url: str, **kw: Any) -> outbound.Answer:
        assert kw["host"] == "gitlab.com" and kw["redirects"] == 0
        assert not kw.get("operator_host")
        self.reads.append(url)
        if url == providers.GITLAB_DISCOVERY:
            if self.discovery_status != 200:
                return outbound.Answer(self.discovery_status, {}, b"{}")
            body: Any = self.discovery
        elif url == KEYS_URI:
            body = self.keys
        elif url == TOKEN_URI and kw["method"] == "POST":
            form = parse_qs(kw["body"].decode())
            assert form["client_secret"] == ["gl-secret-x9q"]
            if form["code"] != [CODE] or oauth_flows.challenge(form["code_verifier"][0]) != (
                self.challenge
            ):
                return outbound.Answer(400, {}, b'{"error": "invalid_grant"}')
            body = {"access_token": "gl-token", "id_token": self.token()}
            # A refusal whose body still carries a valid ID token: only the status refuses it.
            return outbound.Answer(self.token_status, {}, json.dumps(body).encode())
        else:
            raise AssertionError(url)
        return outbound.Answer(200, {}, json.dumps(body).encode())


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


ON = {
    "sign_in_github": True,
    "sign_in_github_client": GITHUB_CLIENT,
    "sign_in_gitlab": True,
    "sign_in_gitlab_client": GITLAB_CLIENT,
}


@pytest.fixture
def browser(make_client: ClientFactory) -> Any:
    """A browser with no session, on an instance with both providers on."""
    return make_client(**ON)


def link(engine: Engine, human_id: str, provider: str, user_id: str, login: str = "old") -> str:
    identity = ids.new_id("sign_in_identity")
    with engine.begin() as conn:
        conn.execute(
            insert(t.sign_in_identity).values(
                id=identity,
                human_id=human_id,
                provider=provider,
                provider_user_id=user_id,
                login=login,
                linked_at=clock.now(),
            )
        )
    return identity


@pytest.fixture
def ada(migrated: Engine) -> str:
    human = factory.human(migrated, "ada")
    link(migrated, human, "github", "4242")
    link(migrated, human, "gitlab", "77")
    return human


def start(client: Any, provider: str, fake: Any = None, **body: Any) -> dict[str, str]:
    """`POST …/start`; the authorize URL's query, its challenge (and nonce) told to the fake."""
    answer = client.post(f"/api/v1/auth/oauth/{provider}/start", json=body)
    assert answer.status_code == 200, answer.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(answer.json()["authorize_url"]).query).items()}
    if fake is not None:
        fake.challenge = query["code_challenge"]
        if provider == "gitlab":
            fake.nonce = query["nonce"]
    return query


def callback(
    client: Any, provider: str, headers: dict[str, str] | None = None, **query: str
) -> Any:
    return client.get(
        f"/api/v1/auth/oauth/{provider}/callback",
        params=query,
        headers=NAVIGATE if headers is None else headers,
        follow_redirects=False,
    )


def cleared(answer: Any) -> bool:
    """Whether the answer clears the flow cookie."""
    return any(
        c.startswith("maity_oauth=") and "Max-Age=0" in c
        for c in answer.headers.get_list("set-cookie")
    )


def flows(engine: Engine) -> list[Any]:
    with engine.begin() as conn:
        return list(conn.execute(select(t.oauth_flow)).all())


def sessions_of(engine: Engine, human_id: str) -> list[Any]:
    with engine.begin() as conn:
        return list(
            conn.execute(
                select(t.human_session).where(t.human_session.c.human_id == human_id)
            ).all()
        )


# --- settings ------------------------------------------------------------------------------


def test_a_switch_set_to_1_without_its_client_stops_the_hub() -> None:
    """§2.11.1: the hub refuses to start with a switch `1` while that provider's client is
    incomplete. Guard: `config.parse_provider_switch`."""
    with pytest.raises(ConfigError, match="MAITY_SIGN_IN_GITHUB_CLIENT_SECRET"):
        Settings.from_env({"MAITY_SIGN_IN_GITHUB": "1", "MAITY_SIGN_IN_GITHUB_CLIENT_ID": "x"})
    loaded = Settings.from_env(
        {
            "MAITY_SIGN_IN_GITLAB": "1",
            "MAITY_SIGN_IN_GITLAB_CLIENT_ID": " gl-id-x9q ",
            "MAITY_SIGN_IN_GITLAB_CLIENT_SECRET": "gl-secret-x9q",
        }
    )
    assert loaded.sign_in_gitlab is True and loaded.sign_in_github is None
    assert loaded.sign_in_gitlab_client == ProviderClient("gl-id-x9q", "gl-secret-x9q")
    for shown in (repr(loaded), repr(loaded.sign_in_gitlab_client)):
        assert "gl-id-x9q" not in shown and "gl-secret-x9q" not in shown


def test_the_methods_and_the_admin_settings_name_the_providers(
    make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.6.1 and §2.6.6: off by default; offered only switched on with a complete client; a
    `PATCH` to `true` without a client is `client_missing`, one the environment sets
    `set_by_environment`; turning one off voids its open flows."""
    admin = flow.human(
        lambda **kw: make_client(sign_in_github_client=GITHUB_CLIENT, **kw), migrated
    )
    assert admin.get("/auth/methods").json()["providers"] == []
    shown = admin.get("/admin/settings/sign-in").json()["providers"]
    off = {"value": False, "source": "default", "available": False}
    assert shown == {
        "github": {**off, "label": "GitHub", "missing": ["switched_off"]},
        "gitlab": {**off, "label": "GitLab", "missing": ["client", "switched_off"]},
    }
    refused = admin.patch("/admin/settings/sign-in", {"providers": {"gitlab": True, "x": True}})
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {
        "providers.gitlab": "client_missing",
        "providers.x": "extra_forbidden",
    }
    on = admin.patch("/admin/settings/sign-in", {"providers": {"github": True}})
    assert on.status_code == 200, on.text
    assert on.json()["providers"]["github"]["available"] is True
    assert admin.get("/auth/methods").json()["providers"] == [
        {"id": "github", "kind": "github", "label": "GitHub"}
    ]
    start(admin.client, "github")
    assert len(flows(migrated)) == 1
    off = admin.patch("/admin/settings/sign-in", {"providers": {"github": False}})
    assert off.json()["providers"]["github"]["missing"] == ["switched_off"]
    assert flows(migrated) == []  # voided at once
    refused_start = admin.client.post("/api/v1/auth/oauth/github/start", json={})
    assert refused_start.status_code == 403
    assert refused_start.json()["error"]["details"]["reason"] == "method_disabled"
    on_env = make_client(**ON)  # the same admin on a hub whose environment sets both
    assert factory.login(on_env, admin.id).status_code == 200
    env = flow.Human(on_env, on_env.get("/api/v1/auth/session").json()["csrf_token"], admin.id)
    assert env.patch("/admin/settings/sign-in", {"providers": {"github": False}}).json()["error"][
        "details"
    ]["fields"] == {"providers.github": "set_by_environment"}
    assert [p["id"] for p in env.get("/auth/methods").json()["providers"]] == ["github", "gitlab"]


def test_on_the_default_settings_no_provider_is_reachable(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Part 1 ships with every provider off (§2.11.1): without `MAITY_SIGN_IN_*` and without a
    client, the login page offers none, `start` and the callback answer `method_disabled` for
    either provider whatever the query, no flow is written and nobody outside is asked. So the
    interim pages for an unknown identity cannot be reached (hub/context/auth.md d48bebe0).
    Guard: the default `False` of the switches and the client check in `routes.oauth._client`."""
    asked: list[str] = []
    monkeypatch.setattr(forge, "request", lambda path, **kw: asked.append(path))
    monkeypatch.setattr(outbound, "read", lambda url, **kw: asked.append(url))
    admin = flow.human(make_client, migrated)  # the hub's default settings, nothing added
    for provider in ("github", "gitlab"):
        shown = admin.get("/admin/settings/sign-in").json()["providers"][provider]
        assert (shown["value"], shown["source"], shown["available"]) == (False, "default", False)
    browser = make_client()
    assert browser.get("/api/v1/auth/methods").json()["providers"] == []
    queries: list[dict[str, str]] = [
        {},
        {"code": CODE, "state": "made-up"},
        {"error": "access_denied", "state": "made-up"},
    ]
    for provider in ("github", "gitlab"):
        answers = [browser.post(f"/api/v1/auth/oauth/{provider}/start", json={})]
        answers += [callback(browser, provider, None, **query) for query in queries]
        for answer in answers:
            assert answer.status_code == 403, answer.text
            assert answer.json()["error"]["details"] == {"reason": "method_disabled"}
    assert "maity_oauth" not in browser.cookies
    assert flows(migrated) == [] and asked == []


def test_a_provider_that_is_neither_github_nor_gitlab_is_not_found(browser: Any) -> None:
    assert browser.post("/api/v1/auth/oauth/bitbucket/start", json={}).status_code == 404
    assert callback(browser, "bitbucket", state="x").status_code == 404


# --- start ---------------------------------------------------------------------------------


def test_start_stores_the_flow_hashed_and_sets_the_lax_cookie(
    browser: Any, migrated: Engine
) -> None:
    query = start(browser, "gitlab", next="/maintainer/maity")
    assert set(query) == {
        "client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method",
        "response_type", "scope", "nonce",
    }  # fmt: skip
    assert query["code_challenge_method"] == "S256" and query["scope"] == "openid email profile"
    assert query["redirect_uri"] == "https://hub.example/api/v1/auth/oauth/gitlab/callback"
    [row] = flows(migrated)
    assert row.state_hash != query["state"] and query["state"] not in str(tuple(row))
    assert oauth_flows.challenge(row.verifier) == query["code_challenge"]
    assert row.nonce == query["nonce"] and row.purpose == "sign_in"
    assert row.next_path == "/maintainer/maity" and row.used_at is None
    assert row.expires_at - row.created_at == timedelta(minutes=10)
    cookie = browser.cookies.get("maity_oauth")
    assert cookie and row.cookie_hash != cookie
    again = browser.post("/api/v1/auth/oauth/github/start", json={})
    [header] = [
        c
        for c in again.headers.get_list("set-cookie")
        if c.startswith("maity_oauth=") and "Max-Age=0" not in c
    ]
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/api/v1", "Max-Age=600"):
        assert part in header, header
    # One flow per browser: the second start replaced the first.
    assert [r.provider for r in flows(migrated)] == ["github"]


def test_start_keeps_the_rules_of_an_anonymous_sign_in(browser: Any) -> None:
    """§2.6.5: no credential, never from another site; an unsafe `next` becomes `/`."""
    bearer = browser.post(
        "/api/v1/auth/oauth/github/start", json={}, headers={"Authorization": "Bearer x"}
    )
    assert (
        bearer.status_code == 403 and bearer.json()["error"]["details"]["reason"] == "humans_only"
    )
    for site in ("cross-site", "same-site"):
        other = browser.post(
            "/api/v1/auth/oauth/github/start", json={}, headers={"Sec-Fetch-Site": site}
        )
        assert other.status_code == 403
    assert start(browser, "github", next="//evil.example")["state"]


# --- the linked identity's sign-in -----------------------------------------------------------


def test_a_linked_github_identity_signs_in(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.11.3: a session with `method: provider`, never in good standing on its own, a `303`
    to `next` without the provider's query, the flow cookie cleared, the login refreshed."""
    query = start(browser, "github", github, next="/maintainer/maity")
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 303, answer.text
    assert answer.headers["location"] == "/maintainer/maity"
    assert answer.headers["referrer-policy"] == "no-referrer"
    assert answer.headers["cache-control"] == "no-store"
    assert cleared(answer)
    [session] = sessions_of(migrated, ada)
    assert (session.method, session.provider, session.state) == ("provider", "github", "full")
    assert session.password_at is None
    listed = browser.get("/api/v1/auth/sessions").json()["items"]
    assert [(s["method"], s["provider"], s["good_standing"]) for s in listed] == [
        ("provider", "github", False)
    ]
    with migrated.begin() as conn:
        record = conn.execute(
            select(t.account_record.c.data).where(t.account_record.c.type == "session_created")
        ).scalar_one()
        login = conn.execute(
            select(t.sign_in_identity.c.login, t.sign_in_identity.c.last_used_at).where(
                t.sign_in_identity.c.provider == "github"
            )
        ).one()
    assert record["method"] == "provider" and record["provider"] == "github"
    assert login.login == "ada-gh" and login.last_used_at is not None
    assert [call["path"] for call in github.calls] == [
        "/login/oauth/access_token", "/user", "/user/emails",
    ]  # fmt: skip
    assert flows(migrated)[0].used_at is not None


def test_a_linked_gitlab_identity_signs_in(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str
) -> None:
    query = start(browser, "gitlab", gitlab)
    answer = callback(browser, "gitlab", code=CODE, state=query["state"])
    assert answer.status_code == 303, answer.text
    assert answer.headers["location"] == "/"
    [session] = sessions_of(migrated, ada)
    assert (session.method, session.provider) == ("provider", "gitlab")
    assert gitlab.reads == [providers.GITLAB_DISCOVERY, KEYS_URI, TOKEN_URI]


def test_an_enrolled_human_owes_the_second_factor(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.8.2: a provider is a first factor; the second step follows, at its page."""
    with migrated.begin() as conn:
        conn.execute(
            insert(t.second_factor).values(
                human_id=ada, secret=b"x", enrolled_at=clock.now(), generation=1
            )
        )
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 303 and answer.headers["location"] == "/sign-in/second-factor"
    [session] = sessions_of(migrated, ada)
    assert session.state == "second_factor" and not session.sign_in_complete
    assert browser.get("/api/v1/auth/session").json()["second_factor"] == "required"
    assert browser.get("/api/v1/projects").status_code == 403


def test_a_suspended_account_sees_the_dead_flow_page_and_a_pending_one_is_held(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == ada).values(suspended_at=clock.now()))
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 404 and "can no longer be used" in answer.text
    assert cleared(answer) and sessions_of(migrated, ada) == []
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == ada)
            .values(suspended_at=None, account_status="pending")
        )
    query = start(browser, "github", github)
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 303
    refused = browser.get("/api/v1/projects")
    assert refused.json()["error"]["details"]["reason"] == "account_pending"


def test_a_session_the_browser_held_is_ended_first(
    make_client: ClientFactory, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.6.5's fixation rule: the browser's earlier session, of any human, ends."""
    other = flow.human(lambda **kw: make_client(**ON, **kw), migrated, "bob")
    query = start(other.client, "github", github)
    assert callback(other.client, "github", code=CODE, state=query["state"]).status_code == 303
    [bobs] = sessions_of(migrated, other.id)
    assert bobs.ended_at is not None and bobs.ended_by == "logout"


# --- the flow's checks --------------------------------------------------------------------


def test_a_forged_or_missing_state_changes_nothing(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.11.2: a made-up `state` neither uses nor ends the flow, keeps its cookie, and asks the
    provider nothing; the human's real callback still works. Guard: the `state_hash` condition
    of `oauth_flows.consume`."""
    query = start(browser, "github", github)
    for forged in ("made-up", None, query["state"] + "x"):
        given = {"code": CODE} if forged is None else {"code": CODE, "state": forged}
        answer = callback(browser, "github", None, **given)
        assert answer.status_code == 404 and "can no longer be used" in answer.text
        assert not cleared(answer)
    assert github.calls == [] and flows(migrated)[0].used_at is None
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 303


def test_a_callback_without_the_flow_cookie_is_refused(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub, ada: str
) -> None:
    """Another browser holding the right `state` but not the cookie gets nothing. Guard: the
    `cookie_hash` condition of `oauth_flows.consume`."""
    query = start(browser, "github", github)
    stranger = make_client(**ON)
    answer = callback(stranger, "github", code=CODE, state=query["state"])
    assert answer.status_code == 404 and github.calls == []
    assert flows(migrated)[0].used_at is None and sessions_of(migrated, ada) == []


def test_a_cookie_and_the_state_of_another_flow_do_not_match(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub, ada: str
) -> None:
    """A's cookie with B's `state` (a login CSRF that plants B's flow) uses neither flow.
    Guard: cookie and `state` checked against the same row in `oauth_flows.consume`."""
    start(browser, "github", github)
    other = make_client(**ON)
    theirs = start(other, "github", github)
    answer = callback(browser, "github", code=CODE, state=theirs["state"])
    assert answer.status_code == 404 and github.calls == []
    assert [row.used_at for row in flows(migrated)] == [None, None]


def test_a_flow_is_used_once_also_by_two_callbacks_at_once(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.11.2: of two callbacks with the same flow, one goes on and the other gets the dead
    flow's page, also while the first is still at the provider. Guard: `used_at IS NULL` in
    the conditional update of `oauth_flows.consume`."""
    query = start(browser, "github", github)
    cookie = browser.cookies.get("maity_oauth")
    second: list[Any] = []

    def again() -> None:  # the same callback, arriving while the first exchanges the code
        browser.cookies.set("maity_oauth", cookie, domain="hub.example", path="/api/v1")
        second.append(callback(browser, "github", code=CODE, state=query["state"]))

    github.during_exchange = again
    first = callback(browser, "github", code=CODE, state=query["state"])
    assert first.status_code == 303
    assert second[0].status_code == 404 and "can no longer be used" in second[0].text
    browser.cookies.set("maity_oauth", cookie, domain="hub.example", path="/api/v1")
    replay = callback(browser, "github", code=CODE, state=query["state"])
    assert replay.status_code == 404
    assert github.exchanges == 1 and len(sessions_of(migrated, ada)) == 1


def test_an_expired_flow_is_dead(
    browser: Any, migrated: Engine, github: GitHub, ada: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    query = start(browser, "github", github)
    later = clock.now() + timedelta(minutes=10, seconds=1)
    monkeypatch.setattr(clock, "now", lambda: later)
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 404
    assert github.calls == [] and flows(migrated) == []  # deleted once expired


def test_a_provider_error_is_read_only_after_the_checks(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """A provider `error` with a bogus `state` must not end the human's flow; with the right
    one it is "Sign-in was cancelled" (`400`), the provider's text nowhere. Guard: the error is
    read in `routes.oauth._consumed`, after `consume`."""
    query = start(browser, "github", github)
    bogus = callback(browser, "github", error="access_denied", state="made-up")
    assert bogus.status_code == 404 and not cleared(bogus)
    assert flows(migrated)[0].used_at is None
    cancelled = callback(
        browser,
        "github",
        error="access_denied",
        error_description="GH-TEXT-x9q",
        state=query["state"],
    )
    assert cancelled.status_code == 400 and "Sign-in was cancelled" in cancelled.text
    assert "GH-TEXT-x9q" not in cancelled.text and "access_denied" not in cancelled.text
    assert cleared(cancelled) and github.calls == [] and sessions_of(migrated, ada) == []


def test_a_wrong_pkce_verifier_signs_nobody_in(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """The exchange carries the flow's own verifier, which the provider holds to the S256
    challenge `start` sent: a flow whose verifier is not that one gets the dead flow's page."""
    query = start(browser, "github", github)
    with migrated.begin() as conn:
        conn.execute(update(t.oauth_flow).values(verifier="x" * 43))
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 404 and sessions_of(migrated, ada) == []
    assert github.exchanges == 1 and cleared(answer)


def test_a_cross_site_fetch_or_another_spelling_is_refused(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.1: from another site only the top-level navigation on the path sent exactly so."""
    query = start(browser, "github", github)
    fetch = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    answer = callback(browser, "github", headers=fetch, code=CODE, state=query["state"])
    assert answer.status_code == 403 and answer.json()["error"]["code"] == "csrf_mismatch"
    assert answer.headers["referrer-policy"] == "no-referrer"
    spelled = browser.get(
        "/api/v1/auth/oauth/github/%63allback",
        params={"code": CODE, "state": query["state"]},
        headers=NAVIGATE,
        follow_redirects=False,
    )
    assert spelled.status_code == 403
    assert github.calls == [] and flows(migrated)[0].used_at is None


@pytest.mark.parametrize("segment", ["%67ithub", "githu%62", "%67itlab", "git%68ub"])
@pytest.mark.parametrize("site", [NAVIGATE, {}])
def test_a_percent_encoded_provider_segment_is_no_callback(
    browser: Any, migrated: Engine, github: GitHub, ada: str, segment: str, site: dict[str, str]
) -> None:
    """§2.1, §2.11.2: the callback's path sent exactly so. A provider segment the router
    decodes to `github` passes the template's `[^/]+`, so cross-site it is `csrf_mismatch`, and
    from anywhere it is no callback (`not_found`): the flow and its cookie stay, the provider is
    not asked. Guard: the `%` refusal in `caller.cross_site_navigation` and the exact raw path in
    `routes.oauth._callback`."""
    query = start(browser, "github", github)
    answer = browser.get(
        f"/api/v1/auth/oauth/{segment}/callback",
        params={"code": CODE, "state": query["state"]},
        headers=site,
        follow_redirects=False,
    )
    assert answer.status_code == (403 if site else 404), answer.text
    assert not cleared(answer) and answer.headers["referrer-policy"] == "no-referrer"
    assert github.calls == [] and flows(migrated)[0].used_at is None
    assert not caller_module.cross_site_navigation(
        "GET", f"/api/v1/auth/oauth/{segment}/callback", NAVIGATE_LOWER
    )
    assert caller_module.cross_site_navigation(
        "GET", "/api/v1/auth/oauth/github/callback", NAVIGATE_LOWER
    )  # the control: the exact spelling is the navigation


def test_a_provider_off_at_start_voids_its_open_flows(
    browser: Any, make_client: ClientFactory, migrated: Engine, github: GitHub
) -> None:
    """§2.11.1: turning a provider off voids its open flows at once, also when the environment
    does it and the hub starts again. Guard: the `void_open` pass at start in `app.py`."""
    start(browser, "github", github)
    start(make_client(**ON), "gitlab")
    assert sorted(row.provider for row in flows(migrated)) == ["github", "gitlab"]
    make_client(sign_in_gitlab=True, sign_in_gitlab_client=GITLAB_CLIENT)  # GitHub now off
    assert [row.provider for row in flows(migrated)] == ["gitlab"]


def test_a_credential_on_the_callback_is_humans_only(browser: Any, github: GitHub) -> None:
    query = start(browser, "github", github)
    for header in ({"Authorization": "Bearer x"}, {"Maity-For": "agt-x"}):
        answer = callback(browser, "github", headers={**NAVIGATE, **header}, state=query["state"])
        assert answer.status_code == 403
        assert answer.json()["error"]["details"]["reason"] == "humans_only"
    assert github.calls == []


# --- GitHub's answers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"error": "bad_verification_code"}, 404),
        ({"error": "incorrect_client_credentials", "access_token": TOKEN}, 503),
        ({"access_token": 5}, 503),
        ({"access_token": ""}, 503),
        (["access_token"], 503),
    ],
)
def test_a_github_token_answer_with_an_error_or_no_token_is_a_refusal(
    browser: Any, migrated: Engine, github: GitHub, ada: str, answer: Any, status: int
) -> None:
    """§2.11.2: GitHub answers some refusals with `200` and an `error`; those count too.
    Guard: the `error` check in `oauth_providers._github`."""
    github.token_answer = answer
    query = start(browser, "github", github)
    refused = callback(browser, "github", code=CODE, state=query["state"])
    assert refused.status_code == status and cleared(refused)
    assert sessions_of(migrated, ada) == [] and [c["path"] for c in github.calls] == [
        "/login/oauth/access_token"
    ]


@pytest.mark.parametrize("status", [201, 202, 203])
def test_a_github_token_answer_that_is_not_exactly_200_is_a_refusal(
    browser: Any, migrated: Engine, github: GitHub, ada: str, status: int
) -> None:
    """§2.11.2: a token answer that is not `200` with an `access_token` is a refusal, a 2xx
    with a valid token body too. The exchange runs through the real `forge.request`, GitHub
    answering `status`. Guard: `status=200` on the exchange in `oauth_providers._github`."""
    github.token_status = status
    query = start(browser, "github", github)
    refused = callback(browser, "github", code=CODE, state=query["state"])
    assert refused.status_code == 503 and cleared(refused)
    assert flows(migrated)[0].used_at is not None and sessions_of(migrated, ada) == []
    assert [c["path"] for c in github.calls] == ["/login/oauth/access_token"]
    github.token_status = 200  # the same body with a 200, through the same transport, signs in
    query = start(browser, "github", github)
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 303


@pytest.mark.parametrize("user_id", ["4242", 4242.0, True, 0, -1, None, [4242], 2**63, 10**300])
def test_a_github_id_that_is_no_positive_json_integer_is_refused(
    browser: Any, migrated: Engine, github: GitHub, ada: str, user_id: Any
) -> None:
    """§2.11.2: `id` a JSON integer greater than 0; never a boolean, a string or a float.
    Guard: `type(user_id) is not int` in `oauth_providers._github`."""
    github.user = {"id": user_id, "login": "ada-gh"}
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 503 and "did not answer as expected" in answer.text
    assert sessions_of(migrated, ada) == []


@pytest.mark.parametrize("login", ["ada\x00", "ada ", "\tada", "\ud800"])
def test_a_github_login_no_column_takes_as_it_is_is_refused(
    browser: Any, migrated: Engine, github: GitHub, ada: str, login: str
) -> None:
    """A login with a control character, a space around it or a lone surrogate is no name:
    `503`, never a 500 at the write. Guard: `_name` in `oauth_providers`."""
    github.user = {"id": 4242, "login": login}
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 503 and cleared(answer) and sessions_of(migrated, ada) == []


def test_github_true_is_not_the_id_1(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """The case the boolean refusal guards: an account linked to user id 1."""
    link(migrated, factory.human(migrated, "one"), "github", "1")
    github.user = {"id": True, "login": "x"}
    query = start(browser, "github", github)
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 503


NO = "no verified address"


@pytest.mark.parametrize(
    ("emails", "page"),
    [
        ([{"email": "a@example.org", "primary": True, "verified": True}], "No Maity account"),
        ([{"email": "a@example.org", "primary": True, "verified": "true"}], "no verified address"),
        ([{"email": "a@example.org", "primary": 1, "verified": 1}], "no verified address"),
        ([{"email": "a@example.org", "primary": False, "verified": True}], "no verified address"),
        ([{"email": "1+a@users.noreply.github.com", "primary": True, "verified": True}], NO),
        ([{"email": "not an address", "primary": True, "verified": True}], "no verified address"),
        ([], "no verified address"),
    ],
)  # fmt: skip
def test_an_unknown_identity_never_gets_an_account(
    browser: Any, migrated: Engine, github: GitHub, emails: Any, page: str
) -> None:
    """Part 1 builds no sign-up: an identity no account has gets step 1's page without a
    verified primary address (both exactly JSON `true`, no `noreply`) and step 2's otherwise;
    nothing is stored. Guard: `is True` in `oauth_providers._github` and
    `oauth_providers.usable_address`."""
    github.emails = emails
    with migrated.begin() as conn:
        humans = len(conn.execute(select(t.human.c.id)).all())
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 404 and page in answer.text and "GitHub" in answer.text
    assert cleared(answer) and "maity_session" not in browser.cookies
    with migrated.begin() as conn:
        assert len(conn.execute(select(t.human.c.id)).all()) == humans
        assert conn.execute(select(t.sign_in_identity)).all() == []
        assert conn.execute(select(t.human_session)).all() == []


def test_an_address_never_matches_an_identity_to_an_account(
    browser: Any, migrated: Engine, github: GitHub
) -> None:
    """§2.11.1: the verified address of an existing account at the provider signs nobody in."""
    ada = factory.human(migrated, "ada")
    with factory.sign_in_address(migrated, ada) as address:
        github.emails = [{"email": address, "primary": True, "verified": True}]
        query = start(browser, "github", github)
        answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 404 and sessions_of(migrated, ada) == []


def test_a_provider_that_does_not_answer_is_provider_unavailable(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    github.fail = True
    query = start(browser, "github", github)
    answer = callback(browser, "github", code=CODE, state=query["state"])
    assert answer.status_code == 503 and cleared(answer) and sessions_of(migrated, ada) == []
    query = start(browser, "github", github)
    assert callback(browser, "github", state=query["state"]).status_code == 503  # no code


# --- GitLab's ID token ------------------------------------------------------------------------


def gitlab_answer(browser: Any, gitlab: GitLab) -> Any:
    query = start(browser, "gitlab", gitlab)
    return callback(browser, "gitlab", code=CODE, state=query["state"])


@pytest.fixture
def frozen_now() -> int:
    """The hub's clock held at a whole second for the test (conftest resets it after), as Unix
    seconds: the token's times and the hub's check read the same moment, so a case one second
    past a limit stays past it however long a slow runner takes between the two. Read from
    wall time once, they drifted apart, and a token `iat` 62 s ahead passed the 60 s check."""
    moment = clock.now().replace(microsecond=0)
    clock.set_source(lambda: moment)
    return int(moment.timestamp())


def at(claims: dict[str, Any], moments: dict[str, int]) -> dict[str, Any]:
    """`claims` with each time claim named by a moment's name (`{"iat": "future"}`) set to it."""
    return {
        k: moments[v] if k in ("iat", "nbf", "exp") and isinstance(v, str) else v
        for k, v in claims.items()
    }


@pytest.mark.parametrize(
    "claims",
    [
        {"nonce": "another"},
        {"nonce": None},
        {"iss": "https://gitlab.example"},
        {"iss": "https://gitlab.com/"},
        {"aud": "other-client"},
        {"aud": ["other-client"]},
        {"aud": ["gl-client", "other-client"]},
        {"aud": ["gl-client", "other-client"], "azp": "other-client"},
        {"azp": "other-client"},  # one audience, and an azp of another client
        {"aud": ["gl-client"], "azp": "other-client"},
        {"aud": None},
        {"exp": "now"},
        {"exp": None},
        {"exp": True},
        {"iat": "future"},
        {"iat": "old"},
        {"iat": None},
        {"nbf": "future"},
        {"sub": ""},
        {"sub": 77},
        {"sub": None},
    ],
)
def test_a_gitlab_id_token_failing_a_claim_check_signs_nobody_in(
    browser: Any,
    migrated: Engine,
    gitlab: GitLab,
    ada: str,
    frozen_now: int,
    claims: dict[str, Any],
) -> None:
    """§2.11.2's claim checks, each `provider_unavailable`. Guard: `_check_claims`. The times
    are one second past each limit on a held clock: 60 s ahead, 600 s old, `exp` reached."""
    now = frozen_now
    gitlab.claims = at(claims, {"future": now + 61, "old": now - 601, "now": now})
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503, answer.text
    assert sessions_of(migrated, ada) == []


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": ["gl-client"]},
        {"aud": ["gl-client", "other-client"], "azp": "gl-client"},
        {"azp": "gl-client"},
        {"iat": "skew"},
        {"nbf": "skew"},
        {"iat": "oldest"},
        {"exp": "soon"},
        {"email_verified": None, "email": None},
    ],
)
def test_a_gitlab_id_token_within_the_rules_signs_in(
    browser: Any,
    migrated: Engine,
    gitlab: GitLab,
    ada: str,
    frozen_now: int,
    claims: dict[str, Any],
) -> None:
    """The positive side of the checks above: a list audience, no address, and the times at
    each limit on a held clock: 60 s ahead, 600 s old, `exp` a second away."""
    now = frozen_now
    gitlab.claims = at(claims, {"skew": now + 60, "oldest": now - 600, "soon": now + 1})
    assert gitlab_answer(browser, gitlab).status_code == 303
    assert len(sessions_of(migrated, ada)) == 1


@pytest.mark.parametrize(
    "header",
    [
        {"alg": "none"},
        {"alg": "HS256"},
        {"alg": "RS512"},
        {"kid": "unknown"},
        {"kid": None},
        {"jku": "https://evil.example/keys"},
        {"jwk": _jwk(OTHER_KEY, "k1")},
        {"x5u": "https://evil.example/cert"},
        {"x5c": ["MIIB"]},
        {"crit": ["exp"]},
    ],
)
def test_a_gitlab_id_token_naming_another_key_or_algorithm_is_refused(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, header: dict[str, Any]
) -> None:
    """The header chooses only the key, and only among gitlab.com's: `RS256` exactly, a known
    `kid`, nothing that points at a key or extension. The token is still signed with the right
    key, so only the header check refuses it. Guard: the header checks of `verify_id_token`."""
    gitlab.header = header
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503 and sessions_of(migrated, ada) == []


def test_a_gitlab_id_token_with_a_bad_signature_is_refused_before_a_claim_is_read(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.11.2: the RS256 signature verifies with the selected key before any claim of the
    token is read. Guard: `public.verify` before `decode_claims` in `verify_id_token`."""
    read: list[str] = []
    real = providers.decode_claims

    def watched(text: str) -> dict[str, Any]:
        read.append(text)
        return real(text)

    monkeypatch.setattr(providers, "decode_claims", watched)
    gitlab.key = OTHER_KEY  # valid claims, the header's `kid`, signed by another key
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503 and sessions_of(migrated, ada) == []
    assert read == []  # no claim was decoded
    gitlab.key = KEY
    assert gitlab_answer(browser, gitlab).status_code == 303 and len(read) == 1


def test_a_tampered_payload_fails_the_signature(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signed token whose claims were swapped (another `sub`) does not verify."""
    signed = gitlab.token

    def swapped() -> str:
        head, _, signature = signed().split(".")
        other = json.loads(b64url.decode(signed().split(".")[1]))
        other["sub"] = "999"
        return ".".join([head, b64url.encode(json.dumps(other).encode()), signature])

    monkeypatch.setattr(gitlab, "token", swapped)
    link(migrated, factory.human(migrated, "mallory-target"), "gitlab", "999")
    assert gitlab_answer(browser, gitlab).status_code == 503
    with migrated.begin() as conn:
        assert conn.execute(select(t.human_session)).all() == []


@pytest.mark.parametrize(
    "discovery",
    [
        {"issuer": "https://gitlab.example"},
        {"token_endpoint": "https://evil.example/oauth/token"},
        {"token_endpoint": "http://gitlab.com/oauth/token"},
        {"token_endpoint": "https://gitlab.com:8443/oauth/token"},
        {"jwks_uri": "https://evil.example/keys"},
        {"jwks_uri": "https://user@gitlab.com/keys"},
    ],
)
def test_gitlab_discovery_is_pinned_to_gitlab_com(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, discovery: dict[str, str]
) -> None:
    """§2.11.2: the issuer exactly `https://gitlab.com`, both endpoints `https` on
    `gitlab.com`, port 443. Guard: `_on_gitlab` and the issuer check in `_read_keys`."""
    gitlab.discovery = {**gitlab.discovery, **discovery}
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503 and sessions_of(migrated, ada) == []
    assert gitlab.reads == [providers.GITLAB_DISCOVERY]  # nothing read past it


def test_the_keys_are_kept_an_hour_and_an_unknown_kid_reads_them_at_most_every_5_minutes(
    gitlab: GitLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    moment = [1000.0]
    monkeypatch.setattr(providers, "monotonic", lambda: moment[0])
    assert providers._key_for("k1") is not None
    assert gitlab.reads == [providers.GITLAB_DISCOVERY, KEYS_URI]
    assert providers._key_for("k2") is None  # not kept, but read less than 5 minutes ago
    assert len(gitlab.reads) == 2
    moment[0] += 301
    gitlab.keys = {"keys": [_jwk(KEY, "k1"), _jwk(OTHER_KEY, "k2")]}
    assert providers._key_for("k2") is not None  # read again
    assert len(gitlab.reads) == 4
    assert providers._key_for("k3") is None and len(gitlab.reads) == 4
    moment[0] += 3600
    assert providers._key_for("k1") is not None and len(gitlab.reads) == 6  # an hour: again


def _probably_prime(n: int) -> bool:
    """Miller-Rabin with the first 20 primes as bases."""
    bases = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71)
    if n < 2 or any(n % b == 0 for b in bases if b != n):
        return n in bases
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for base in bases:
        x = pow(base, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime_from(start: int) -> int:
    candidate = start | 1
    while not _probably_prime(candidate):
        candidate += 2
    return candidate


def _deliberately_weak_key() -> rsa.RSAPrivateKey:
    """A 1024-bit RSA key, deliberately weak and for tests only: the one case that a key below
    2048 bits is refused needs a valid signature from one, so that its counter-check (the size
    check removed) signs in. Built from two primes found from fixed starting points, the same
    key every run, never by `generate_private_key`; each prime is just under 2**512 times 3/4,
    so their product has exactly 1024 bits."""
    p = _prime_from(3 * 2**510)
    q = _prime_from(3 * 2**510 + 2**400)
    e = 65537
    d = pow(e, -1, (p - 1) * (q - 1))
    return rsa.RSAPrivateNumbers(
        p=p,
        q=q,
        d=d,
        dmp1=rsa.rsa_crt_dmp1(d, p),
        dmq1=rsa.rsa_crt_dmq1(d, q),
        iqmp=rsa.rsa_crt_iqmp(p, q),
        public_numbers=rsa.RSAPublicNumbers(e, p * q),
    ).private_key()


SMALL_KEY = _deliberately_weak_key()
assert SMALL_KEY.key_size == 1024


def _without(jwk: dict[str, Any], *names: str) -> dict[str, Any]:
    return {k: v for k, v in jwk.items() if k not in names}


@pytest.mark.parametrize(
    ("listed", "signer", "status"),
    [
        ([{**_jwk(KEY, "k1"), "alg": "RS512"}], KEY, 503),
        ([{**_jwk(KEY, "k1"), "alg": "RSA-OAEP"}], KEY, 503),
        ([_without(_jwk(KEY, "k1"), "use") | {"key_ops": ["encrypt"]}], KEY, 503),
        ([{**_jwk(KEY, "k1"), "key_ops": "verify"}], KEY, 503),
        ([{**_jwk(KEY, "k1"), "key_ops": None}], KEY, 503),  # there, and no list
        ([{**_jwk(KEY, "k1"), "use": "enc"}], KEY, 503),
        ([_jwk(SMALL_KEY, "k1")], SMALL_KEY, 503),
        ([_jwk(OTHER_KEY, "k1"), _jwk(KEY, "k1")], KEY, 503),  # named twice, the signer last
        ([{**_jwk(OTHER_KEY, "k1"), "kty": "EC"}, _jwk(KEY, "k1")], KEY, 503),
        ([{**_jwk(KEY, "k1"), "alg": "RS256", "key_ops": ["verify"]}], KEY, 303),
        ([_without(_jwk(KEY, "k1"), "use", "alg")], KEY, 303),
    ],
)  # fmt: skip
def test_only_a_key_meant_for_rs256_signatures_verifies(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, listed: Any, signer: Any, status: int
) -> None:
    """The `kid` names an RSA key meant to verify RS256 (§2.11.2): `use` `sig` or absent, and
    where the key says them, `alg` `RS256` and `key_ops` with `verify` (RFC 7517 §4.3, §4.4); a
    size of 2048 bits at least (RFC 7518 §3.3); a `kid` that two entries share names none. The
    last two cases are the controls. Guard: `_signing_keys` and the size check in `_rsa`."""
    gitlab.keys = {"keys": listed}
    gitlab.key = signer
    assert gitlab_answer(browser, gitlab).status_code == status
    assert len(sessions_of(migrated, ada)) == (1 if status == 303 else 0)


def test_an_empty_kid_names_no_key() -> None:
    assert providers._signing_keys([{**_jwk(KEY, ""), "kid": ""}, _jwk(KEY, "k1")]) == {
        "k1": _jwk(KEY, "k1")
    }


def test_a_failed_key_read_counts_as_the_attempt_of_its_5_minutes(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§2.11.2: a `kid` not kept reads the keys again at most once every 5 minutes, counted
    from the attempt, a failed one included. Two unknown-`kid` callbacks within 5 minutes of a
    failed read ask gitlab.com for no keys. Guard: `_attempted`, taken under the lock before the
    read, in `oauth_providers._refresh`."""
    moment = [1000.0]
    monkeypatch.setattr(providers, "monotonic", lambda: moment[0])
    assert gitlab_answer(browser, gitlab).status_code == 303  # the keys read at 1000
    gitlab.header = {"kid": "k9"}  # a key the kept set does not list
    gitlab.discovery_status = 500
    moment[0] += 301
    gitlab.reads.clear()
    assert gitlab_answer(browser, gitlab).status_code == 503
    assert gitlab.reads == [TOKEN_URI, providers.GITLAB_DISCOVERY]  # the one attempt, failed
    for _ in range(2):  # 60 and 120 s after it
        moment[0] += 60
        gitlab.reads.clear()
        assert gitlab_answer(browser, gitlab).status_code == 503
        assert gitlab.reads == [TOKEN_URI]  # no read of the keys
    moment[0] += 181  # 5 minutes after the failed attempt: read again, and now it works
    gitlab.discovery_status = 200
    gitlab.keys = {"keys": [_jwk(KEY, "k1"), _jwk(KEY, "k9")]}
    gitlab.reads.clear()
    assert gitlab_answer(browser, gitlab).status_code == 303
    assert gitlab.reads == [TOKEN_URI, providers.GITLAB_DISCOVERY, KEYS_URI]
    assert len(sessions_of(migrated, ada)) == 2  # the first sign-in and this one


def test_concurrent_lookups_of_an_unknown_kid_read_the_keys_once(
    gitlab: GitLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two lookups of a `kid` not kept, at once, make one read of gitlab.com; the second takes
    what the first brought. The first read is held until a second read comes, or 2 s. Guard:
    `_reading` and the attempt taken under `_lock` in `oauth_providers._refresh`."""
    moment = [1000.0]
    monkeypatch.setattr(providers, "monotonic", lambda: moment[0])
    assert providers._key_for("k1") is not None
    moment[0] += 301
    gitlab.keys = {"keys": [_jwk(KEY, "k1"), _jwk(OTHER_KEY, "k9")]}
    gitlab.reads.clear()
    another = threading.Event()

    def held(url: str, **kw: Any) -> outbound.Answer:
        found = gitlab(url, **kw)
        if url == providers.GITLAB_DISCOVERY:
            if gitlab.reads.count(url) == 1:
                another.wait(2.0)
            else:
                another.set()
        return found

    monkeypatch.setattr(outbound, "read", held)
    together = threading.Barrier(2)
    found: list[Any] = []

    def look() -> None:
        together.wait()
        found.append(providers._key_for("k9"))

    lookups = [threading.Thread(target=look) for _ in range(2)]
    for lookup in lookups:
        lookup.start()
    for lookup in lookups:
        lookup.join(10)
    assert len(found) == 2 and all(key is not None for key in found)
    assert gitlab.reads.count(providers.GITLAB_DISCOVERY) == 1


DEEP = b'{"a": ' + b"[" * 100000 + b"]" * 100000 + b"}"


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": 10**400},
        {"exp": -(10**400)},
        {"iat": 10**400},
        {"nbf": 10**400},
        {"nonce": "\ud800"},
        {"nonce": 5},
        {"nonce": ["x"]},
        {"nonce": {"x": 1}},
        {"sub": "\ud800"},
        {"nickname": "\ud800"},
        {"sub": "77\x00"},
        {"sub": "77 "},
        {"nickname": "ada\x00"},
        {"nickname": " ada"},
        {"nickname": "ada\nx"},
        "deep",
        "twice",
    ],
)
def test_a_signed_token_with_malformed_claims_is_provider_unavailable(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, claims: Any
) -> None:
    """A correctly signed ID token whose claims no check can read (a number past a float's
    range, a nonce or a name that is no UTF-8 string, JSON nested past the parser's depth) is
    `503 provider_unavailable`, the used flow's cookie cleared and no session; never a 500. So
    is a name with a control character or a space around it, and a claim named twice. Guard:
    `_number`, the nonce's and `_name`'s checks, `_unique` and `_readable` in
    `oauth_providers`."""
    if claims == "deep":
        gitlab.raw_claims = DEEP
    elif claims == "twice":
        gitlab.twice = ("sub", "999")  # `sub` named twice: no parser's choice decides who
    else:
        gitlab.claims = claims
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503, answer.text
    assert cleared(answer) and flows(migrated)[0].used_at is not None
    assert sessions_of(migrated, ada) == []


def test_a_gitlab_refusal_is_provider_unavailable(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str
) -> None:
    query = start(browser, "gitlab", gitlab)
    gitlab.challenge = "another"  # the exchange is refused (400 invalid_grant)
    answer = callback(browser, "gitlab", code=CODE, state=query["state"])
    assert answer.status_code == 503 and cleared(answer) and sessions_of(migrated, ada) == []


@pytest.mark.parametrize("status", [400, 401, 500, 503])
def test_a_gitlab_token_answer_that_is_not_200_is_refused_whatever_its_body(
    browser: Any, migrated: Engine, gitlab: GitLab, ada: str, status: int
) -> None:
    """§2.11.2: a refused exchange is `provider_unavailable`, also when its body carries a valid
    ID token for the linked identity. Guard: `answer.status != 200` in `_gitlab_json`."""
    gitlab.token_status = status
    answer = gitlab_answer(browser, gitlab)
    assert answer.status_code == 503 and cleared(answer) and sessions_of(migrated, ada) == []
    gitlab.token_status = 200  # the same body with a 200 signs in: only the status refused it
    assert gitlab_answer(browser, gitlab).status_code == 303


# --- hygiene ----------------------------------------------------------------------------------


def test_every_page_of_the_callback_is_no_store_no_referrer_never_framed(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.11.2, "What the callback's answers carry", on the dead flow's page, the cancelled
    page, `provider_unavailable` and the unknown identity's page; no page holds the query."""
    query = start(browser, "github", github)
    pages = [callback(browser, "github", code=CODE, state="made-up-x9q")]
    pages.append(callback(browser, "github", error="denied", state=query["state"]))
    github.fail = True
    query = start(browser, "github", github)
    pages.append(callback(browser, "github", code=CODE, state=query["state"]))
    github.fail = False
    github.user = {"id": 5, "login": "nobody"}
    query = start(browser, "github", github)
    pages.append(callback(browser, "github", code=CODE, state=query["state"]))
    assert [p.status_code for p in pages] == [404, 400, 503, 404]
    for page in pages:
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "no-store"
        assert page.headers["referrer-policy"] == "no-referrer"
        assert page.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert (
            CODE not in page.text and "made-up-x9q" not in page.text and "state=" not in page.text
        )


def test_the_request_log_holds_no_code_state_or_error(
    browser: Any, github: GitHub, ada: str, caplog: pytest.LogCaptureFixture
) -> None:
    """§2.11.2: the request log masks `code`, `state` and `error`; no token, secret, verifier
    or provider text is logged. Guard: `middleware._logged_path` never writes the query."""
    query = start(browser, "github", github)
    caplog.set_level(logging.DEBUG)
    callback(browser, "github", error="denied-x9q", state="made-up-x9q")
    callback(browser, "github", code=CODE, state=query["state"])
    # The hub's log; the test client's own (`httpx…`) logs the URL it sent, in the test only.
    lines = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    assert any("/auth/oauth/github/callback" in line for line in lines), lines  # it was logged
    with browser.app.state.engine.begin() as conn:
        verifier = conn.execute(select(t.oauth_flow.c.verifier)).scalar_one()
    secrets = (CODE, query["state"], "made-up-x9q", "denied-x9q", TOKEN, "gh-secret-x9q", verifier)
    for line in lines:
        for secret in secrets:
            assert secret not in line, line


def test_a_maintenance_window_keeps_the_linked_sign_in_and_refuses_an_unknown_identity(
    browser: Any, migrated: Engine, github: GitHub, ada: str
) -> None:
    """§2.11.2 and §16.12: `start` and the callback of a linked identity stay open; an identity
    no account has gets `503 maintenance` on its page after the flow is consumed. Guard: the
    window check in `routes.oauth._unknown` and `MAINTENANCE_OPEN`."""
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.maintenance_window).values(
                id="mnt-oauth",
                starts_at=now - timedelta(minutes=1),
                ends_at=now + timedelta(hours=1),
                text="DB",
                created_by=ada,
                created_at=now,
                updated_by=ada,
                updated_at=now,
            )
        )
    maintenance.forget()
    assert browser.post("/api/v1/auth/register", json={}).status_code == 503  # the window runs
    query = start(browser, "github", github)
    assert callback(browser, "github", code=CODE, state=query["state"]).status_code == 303
    github.user = {"id": 5, "login": "nobody"}
    query = start(browser, "github", github)
    refused = callback(browser, "github", code=CODE, state=query["state"])
    assert refused.status_code == 503 and "Maintenance" in refused.text
    assert refused.headers["referrer-policy"] == "no-referrer" and cleared(refused)
    with migrated.begin() as conn:
        assert len(conn.execute(select(t.sign_in_identity)).all()) == 2


def test_the_callback_is_limited_per_source_address(browser: Any, github: GitHub) -> None:
    start(browser, "github", github)
    answers = [callback(browser, "github", state="x").status_code for _ in range(11)]
    assert answers[:10] == [404] * 10 and answers[10] == 429
