"""The one transport to GitHub (`forge.request`, §11.1, §11.4): every call of the API counts
against the budget of its source, the App's calls included, and the OAuth code exchange
against none; the public reads built on it (`Forge.read_repository`, `Forge.visibility`)."""

from __future__ import annotations

import http.client
import logging
import time
import urllib.error
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from maity_hub import forge, github_app, shared_budget
from tests.forge_fakes import FakeOpener, install

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
APP = github_app.GitHubApp("123", "maity-test", PEM.strip(), "Iv1.client", "client-secret")
INSTALLATION = "ghs_installation_token_never_printed"
USER = "gho_user_token_never_printed"
OWNER = "github_pat_owner_token_never_printed"
API = f"https://{forge.API_HOST}"
EXCHANGE = "https://github.com/login/oauth/access_token"
MEMBERSHIP = {
    "state": "active",
    "role": "admin",
    "organization": {"id": 9, "login": "acme"},
    "user": {"id": 42},
}
INSTALLED = {"id": 7, "account": {"id": 9, "login": "acme", "type": "Organization"}}


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> FakeOpener:
    fake = install(monkeypatch)
    monkeypatch.setattr(github_app, "_tokens", {})
    fake.answers.update(
        {
            f"{API}/app/installations/7": INSTALLED,
            f"{API}/repos/acme/widget/installation": {"id": 7},
            f"{API}/app/installations/7/access_tokens": {
                "token": INSTALLATION,
                "expires_at": "2099-01-01T00:00:00Z",
            },
            f"{API}/installation/repositories": {"repositories": [{"full_name": "acme/widget"}]},
            f"{API}/user/42": {"id": 42, "login": "anna"},
            f"{API}/orgs/acme/memberships/anna": MEMBERSHIP,
            f"{API}/user": {"id": 42, "login": "anna"},
            f"{API}/user/memberships/orgs/acme": MEMBERSHIP,
            EXCHANGE: {"access_token": USER},
        }
    )
    return fake


@pytest.fixture
def taken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The budget sources `forge._take` was asked for, in order (it still counts each)."""
    sources: list[str] = []
    take = forge._take

    def recording(source: str) -> Any:
        sources.append(source)
        return take(source)

    monkeypatch.setattr(forge, "_take", recording)
    return sources


def _hold(source: str) -> None:
    """The source's budget is spent for the next ten minutes."""
    forge._budgets[source] = forge._Budget(until=time.time() + 600)


# Each of the App's calls, and the budget source it must count against (§11.4): the App's own
# for a JWT call, the installation token's own (the probe's reads with it use the same one),
# a user's or owner's token's own.
APP_CALLS: list[tuple[str, Callable[[], Any], str]] = [
    ("installation", lambda: APP.installation(7), APP.source),
    ("installation_of", lambda: APP.installation_of("acme/widget"), APP.source),
    ("mint", lambda: APP.token(7, keep=False), APP.source),
    ("user_login", lambda: APP.user_login(INSTALLATION, 42), forge.source_of(INSTALLATION)),
    (
        "org_membership",
        lambda: APP.org_membership(INSTALLATION, "acme", "anna"),
        forge.source_of(INSTALLATION),
    ),
    ("owner_token_user", lambda: github_app.GitHubApp.user(OWNER), forge.source_of(OWNER)),
]


@pytest.mark.parametrize(("name", "call", "source"), APP_CALLS, ids=[c[0] for c in APP_CALLS])
def test_each_app_call_counts_against_its_source(
    opener: FakeOpener, taken: list[str], name: str, call: Callable[[], Any], source: str
) -> None:
    call()
    assert taken == [source]
    assert len(opener.requests) == 1


@pytest.mark.parametrize(("name", "call", "source"), APP_CALLS, ids=[c[0] for c in APP_CALLS])
def test_a_spent_source_sends_no_app_call_and_says_until_when(
    opener: FakeOpener, name: str, call: Callable[[], Any], source: str
) -> None:
    _hold(source)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        call()
    assert opener.requests == [], "nothing goes out while the source is spent"
    assert raised.value.rate_limited and raised.value.retry_at is not None


def test_the_installations_repositories_count_against_the_installation_token(
    opener: FakeOpener, taken: list[str]
) -> None:
    assert APP.repositories(7) == ["acme/widget"]
    assert taken == [APP.source, forge.source_of(INSTALLATION)]  # the mint, then the listing


def test_the_jwt_budget_is_one_per_app_and_no_tokens() -> None:
    assert APP.source == forge.app_source_of("123") and len(APP.source) == 64
    # domain separation: no credential's source, `app:123` itself included, is the App's
    assert APP.source != forge.source_of("app:123")
    assert APP.source != forge.source_of("maity-app-jwt:123")
    assert APP.source != forge.source_of("123") and APP.source != forge.source_of("")
    assert APP.source == github_app.GitHubApp("123", "other-slug", PEM.strip()).source
    assert APP.source != github_app.GitHubApp("124", "maity-test", PEM.strip()).source
    assert APP.source not in (forge.source_of(INSTALLATION), forge.source_of(None))
    assert APP.jwt() != APP.jwt(time.time() + 1), "a JWT is new each call: no budget by it"


def test_an_installation_token_shares_one_budget_with_the_probe(opener: FakeOpener) -> None:
    """The probe's reads through an App grant and the App's owner check with the same token
    are one budget: what the forge said is spent for one holds the other."""
    reader = forge.Forge(INSTALLATION, granted="app", repository="acme/widget")
    opener.answers[f"{API}/repos/acme/widget/branches/main"] = (
        403,
        {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 600)},
    )
    with pytest.raises(forge.ForgeUnavailableError):
        reader._send("/repos/acme/widget/branches/main")
    sent = len(opener.requests)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.user_login(INSTALLATION, 42)
    assert len(opener.requests) == sent and raised.value.retry_at is not None


def test_a_spent_jwt_budget_holds_no_probe_read(opener: FakeOpener) -> None:
    """The App's JWT calls cannot starve the probe: their budget is not an installation's."""
    _hold(APP.source)
    opener.answers[f"{API}/repos/acme/widget"] = {"private": True}
    reader = forge.Forge(INSTALLATION, granted="app", repository="acme/widget")
    assert reader._send("/repos/acme/widget") == {"private": True}
    with pytest.raises(forge.ForgeUnavailableError):
        APP.installation(7)


def test_a_rate_limited_app_answer_carries_retry_at(opener: FakeOpener) -> None:
    reset = int(time.time()) + 900
    opener.answers[f"{API}/app/installations/7"] = (
        429,
        {"Retry-After": "900", "X-RateLimit-Reset": str(reset)},
    )
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.installation(7)
    assert raised.value.rate_limited and raised.value.retry_at is not None
    assert forge._budgets[APP.source].until >= time.time() + 800


def test_the_oauth_exchange_counts_against_no_budget(opener: FakeOpener, taken: list[str]) -> None:
    """The code exchange on github.com is no read of the API: no budget is asked, and no
    held budget, the anonymous one included, stops it; the user token's read after it counts
    against that token."""
    _hold(forge.source_of(None))
    _hold(APP.source)
    found = APP.user_of_code("the-code", "acme")
    assert found["login"] == "anna"
    assert [r.full_url for r in opener.requests] == [
        EXCHANGE,
        f"{API}/user",
        f"{API}/user/memberships/orgs/acme",
    ]
    assert taken == [forge.source_of(USER), forge.source_of(USER)]
    assert opener.requests[0].get_header("Authorization") is None
    assert opener.requests[0].get_header("X-github-api-version") is None


def test_the_oauth_exchange_notes_nothing_in_any_budget(opener: FakeOpener) -> None:
    opener.answers[EXCHANGE] = (429, {"Retry-After": "900"})
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.user_of_code("the-code")
    assert raised.value.retry_at is None
    assert forge._budgets == {}


@pytest.mark.parametrize(
    "error", [http.client.IncompleteRead(b"x", 10), http.client.BadStatusLine("x")]
)
def test_a_protocol_error_minting_a_token_is_a_forge_that_did_not_answer(
    opener: FakeOpener, error: Exception
) -> None:
    opener.answers[f"{API}/app/installations/7/access_tokens"] = error
    with pytest.raises(forge.ForgeUnavailableError, match="did not answer"):
        APP.token(7)
    assert forge._budgets[APP.source].in_flight == 0, "the read is no longer in flight"


# --- the one visibility check (Forge.visibility) ------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"private": False}, None),
        ({"private": True}, "not_public"),
        ({}, "not_public"),
        (None, "not_public"),  # 404
        (403, "not_public"),
        (500, "not_public"),
        (forge.NotCoveredError("repository_moved"), "repository_moved"),
    ],
)
def test_visibility_asks_the_forge_itself(
    opener: FakeOpener, answer: Any, expected: str | None
) -> None:
    opener.answers["/repos/acme/widget"] = answer
    reader = forge.Forge("ghp_instance_token")
    assert reader.visibility("acme/widget") == expected
    assert [r.full_url for r in opener.requests] == [f"{API}/repos/acme/widget"]


def test_visibility_passes_a_spent_budget_on(opener: FakeOpener) -> None:
    _hold(forge.source_of("ghp_instance_token"))
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        forge.Forge("ghp_instance_token").visibility("acme/widget")
    assert raised.value.retry_at is not None and opener.requests == []
    assert forge.Forge("ghp_instance_token").repository_public("acme/widget") is False


def test_visibility_without_a_token_asks_anonymously(opener: FakeOpener) -> None:
    opener.answers["/repos/acme/widget"] = {"private": False}
    assert forge.Forge(None).visibility("acme/widget") is None
    assert opener.requests[0].get_header("Authorization") is None


def test_repository_public_without_a_token_asks_nothing(opener: FakeOpener) -> None:
    opener.answers["/repos/acme/widget"] = {"private": False}
    assert forge.Forge(None).repository_public("acme/widget") is False
    assert opener.requests == []


def test_a_refused_reader_reads_no_repository(opener: FakeOpener) -> None:
    reader = forge.Forge(None, refused="no_grant")
    with pytest.raises(forge.NotCoveredError):
        reader.read_repository("acme/widget")
    assert reader.visibility("acme/widget") == "not_public"
    assert opener.requests == []


# --- a rate limit header is no authority over what the hub stores -----------------------------


def _limited(opener: FakeOpener, **headers: str) -> forge.ForgeUnavailableError:
    opener.answers[f"{API}/app/installations/7"] = (429, headers)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.installation(7)
    return raised.value


BAD = ["inf", "-inf", "nan", "-5", "1e400", "1e300", "99999999999999999999", "x", ""]


@pytest.mark.parametrize("bad", BAD)
def test_an_unusable_retry_after_holds_for_the_fallback_interval(
    opener: FakeOpener, bad: str
) -> None:
    error = _limited(opener, **{"Retry-After": bad})
    assert error.rate_limited and error.retry_at is not None
    left = error.retry_at.timestamp() - time.time()
    assert forge.WAIT_UNKNOWN - 5 <= left <= forge.WAIT_UNKNOWN + 5
    assert forge.source_retry_at(APP.source) is not None  # and it can be read back, again
    with pytest.raises(forge.ForgeUnavailableError) as again:
        APP.installation(7)
    assert again.value.retry_at is not None and len(opener.requests) == 1


@pytest.mark.parametrize("bad", BAD)
def test_an_unusable_reset_is_taken_as_none(opener: FakeOpener, bad: str) -> None:
    error = _limited(opener, **{"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": bad})
    assert error.retry_at is not None
    left = error.retry_at.timestamp() - time.time()
    assert forge.WAIT_UNKNOWN - 5 <= left <= forge.WAIT_UNKNOWN + 5
    assert forge._budgets[APP.source].reset is None


@pytest.mark.parametrize("bad", ["inf", "nan", "-1", "1e400", "99999999999999999999"])
def test_an_unusable_limit_or_remaining_stores_nothing_and_raises_nothing(
    opener: FakeOpener, bad: str
) -> None:
    error = _limited(
        opener, **{"X-RateLimit-Limit": bad, "X-RateLimit-Remaining": bad, "Retry-After": "30"}
    )
    assert error.retry_at is not None
    budget = forge._budgets[APP.source]
    assert budget.limit is None and budget.remaining is None


def test_a_usable_reset_and_retry_after_are_kept(opener: FakeOpener) -> None:
    reset = int(time.time()) + 1200
    error = _limited(opener, **{"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
    assert error.retry_at is not None and int(error.retry_at.timestamp()) == reset
    forge._budgets.clear()
    error = _limited(opener, **{"Retry-After": "300"})
    assert error.retry_at is not None
    assert 295 <= error.retry_at.timestamp() - time.time() <= 305


@pytest.mark.parametrize("stored", [1e18, float("inf"), 1e300])
def test_a_stored_hold_no_datetime_holds_never_fails_a_read(stored: float) -> None:
    """What another replica stored, or an older version: still no read fails for it, and the
    source is held for the fallback interval."""
    forge._budgets[APP.source] = forge._Budget(until=stored)
    held = forge._take(APP.source)
    assert held is not None
    assert forge.WAIT_UNKNOWN - 5 <= held.timestamp() - time.time() <= forge.WAIT_UNKNOWN + 5
    assert forge.source_retry_at(APP.source) is not None


def test_a_stored_hold_that_is_nan_holds_nothing_and_fails_nothing() -> None:
    forge._budgets[APP.source] = forge._Budget(until=float("nan"))
    assert forge._take(APP.source) is None
    assert forge.source_retry_at(APP.source) is None


def test_a_hold_beyond_a_datetime_is_the_fallback_interval() -> None:
    forge._budgets[APP.source] = forge._Budget(until=1e18)
    held = forge._take(APP.source)
    assert held is not None
    assert forge.WAIT_UNKNOWN - 5 <= held.timestamp() - time.time() <= forge.WAIT_UNKNOWN + 5
    retry = forge.source_retry_at(APP.source)
    assert retry is not None and retry.timestamp() - time.time() >= forge.WAIT_UNKNOWN - 5


# --- a budget write that fails logs no upstream text -------------------------------------------

REASON = "UPSTREAM-REASON-TEXT-q7"


class _DownEngine:
    """A shared budget database that is down; its own message quotes a statement."""

    def begin(self) -> Any:
        raise RuntimeError("could not run INSERT INTO forge_budget password=hunter2")


@pytest.mark.parametrize("status", [429, 403, 500])
def test_a_failing_budget_write_logs_no_reason_of_the_forge(
    opener: FakeOpener,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    monkeypatch.setattr(shared_budget, "_engine", [_DownEngine()])
    opener.answers[f"{API}/app/installations/7"] = urllib.error.HTTPError(
        f"{API}/app/installations/7", status, REASON, {"Retry-After": "30"}, None  # type: ignore[arg-type]
    )
    with caplog.at_level(logging.DEBUG), pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.installation(7)
    assert REASON not in str(raised.value)
    assert caplog.records, "the failure is still logged"
    for record in caplog.records:
        assert record.exc_info is None and record.exc_text is None
    assert REASON not in caplog.text and "hunter2" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_a_failing_budget_read_logs_its_kind_alone(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(shared_budget, "_engine", [_DownEngine()])
    with caplog.at_level(logging.DEBUG):
        assert shared_budget.read("a-source") is None
        shared_budget.write("a-source", 5000, 10, None, 0.0)
    assert caplog.text.count("RuntimeError") == 2
    assert "hunter2" not in caplog.text and all(r.exc_info is None for r in caplog.records)
