"""The one transport to GitHub (`forge.request`, §11.1, §11.4): every call of the API counts
against the budget of its source, the App's calls included, and the OAuth code exchange
against its client's own; the public reads built on it (`Forge.read_repository`,
`Forge.visibility`).
"""

from __future__ import annotations

import hashlib
import http.client
import logging
import time
import urllib.error
from collections import OrderedDict
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
import sqlalchemy
import sqlalchemy.exc
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import Engine

from maity_hub import forge, forge_access, github_app, shared_budget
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
    assert APP.source != forge.source_of("\\0maity-app-jwt\\0123")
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


OAUTH = forge.oauth_source_of(APP.client_id)


def test_the_oauth_exchange_counts_against_the_clients_own_budget(
    opener: FakeOpener, taken: list[str]
) -> None:
    """The code exchange on github.com is a call of the App's client: it counts against a
    budget of its own, which no held API budget (the anonymous one, the App's JWT one)
    stops; the user token's reads after it count against that token."""
    _hold(forge.source_of(None))
    _hold(APP.source)
    found = APP.user_of_code("the-code", "acme")
    assert found["login"] == "anna"
    assert [r.full_url for r in opener.requests] == [
        EXCHANGE,
        f"{API}/user",
        f"{API}/user/memberships/orgs/acme",
    ]
    assert taken == [OAUTH, forge.source_of(USER), forge.source_of(USER)]
    assert opener.requests[0].get_header("Authorization") is None
    assert opener.requests[0].get_header("X-github-api-version") is None


def test_the_oauth_source_is_its_own() -> None:
    assert len(OAUTH) == 64 and OAUTH not in (APP.source, forge.source_of(None))
    assert OAUTH not in (forge.source_of(APP.client_id), forge.app_source_of(APP.client_id))
    assert forge.source_of("oauth:" + APP.client_id) != OAUTH


def test_a_refused_oauth_exchange_holds_its_budget_and_sends_nothing_more(
    opener: FakeOpener,
) -> None:
    opener.answers[EXCHANGE] = (429, {"Retry-After": "900"})
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        APP.user_of_code("the-code")
    assert raised.value.rate_limited and raised.value.retry_at is not None
    assert forge._budgets[OAUTH].until >= time.time() + 800
    assert set(forge._budgets) == {OAUTH}, "no API budget learns from the exchange"
    sent = len(opener.requests)
    with pytest.raises(forge.ForgeUnavailableError) as again:
        APP.user_of_code("another-code")
    assert len(opener.requests) == sent and again.value.rate_limited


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
        raise sqlalchemy.exc.OperationalError(
            "INSERT INTO forge_budget password=hunter2", None, OSError("connection refused")
        )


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
    assert "OperationalError" in caplog.text


def test_a_failing_budget_read_logs_its_kind_alone(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(shared_budget, "_engine", [_DownEngine()])
    with caplog.at_level(logging.DEBUG):
        assert shared_budget.read("a-source") is None
        shared_budget.write("a-source", 5000, 10, None, 0.0)
    assert caplog.text.count("OperationalError") == 2
    assert "hunter2" not in caplog.text and all(r.exc_info is None for r in caplog.records)


@pytest.fixture
def down() -> Iterator[Engine]:
    """A PostgreSQL that is down: nothing listens on the discard port, so every connection is
    refused at once. The shared budget and the stored source are configured with it."""
    engine = sqlalchemy.create_engine(
        "postgresql+psycopg://maity@127.0.0.1:9/maity", connect_args={"connect_timeout": 2}
    )
    forge._budgets.clear()
    shared_budget.configure(engine)
    yield engine
    shared_budget.configure(None)
    forge._budgets.clear()
    engine.dispose()


def test_a_database_that_is_down_costs_the_sharing_never_a_forge_read(
    opener: FakeOpener,
    down: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The shared budget and the stored source catch what a database that does not answer
    raises, and nothing else (replicas.md 83da2bfa): the read answers, the process keeps its
    own budget, and both say once in the log that the sharing is down."""
    monkeypatch.setattr(forge_access, "_last_via", OrderedDict())
    with caplog.at_level(logging.WARNING):
        answer = APP.installation(7)
        assert answer is not None and answer["id"] == 7  # the forge's answer, read
        forge_access.ForgeAccess(down, None, None)._note_via("p-down", "app")
    assert len(opener.requests) == 1
    assert forge._budgets[APP.source] is not None  # the process still knows
    assert "the shared forge budget could not be read (OperationalError)" in caplog.text
    assert "the shared forge budget could not be written (OperationalError)" in caplog.text
    assert "the probe's source could not be stored" in caplog.text
    assert forge_access.probe_via("p-down", "https://github.com/acme/widget", None, True) == "app"


def test_a_fault_that_is_no_database_outage_is_raised_not_logged_as_one(
    down: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Only an outage is caught (`shared_budget.DOWN`): a fault of the code around the statement
    reaches the caller instead of a warning that the sharing is down."""
    fault = RuntimeError("a fault of the statement, not of the database")
    access = forge_access.ForgeAccess(down, None, None)
    with mock.patch.object(down, "begin", side_effect=fault), caplog.at_level(logging.WARNING):
        with pytest.raises(RuntimeError):
            shared_budget.read("a-source")
        with pytest.raises(RuntimeError):
            shared_budget.repair("a-source", 0.0, 0.0)
        with pytest.raises(RuntimeError):
            shared_budget.write("a-source", 5000, 10, None, 0.0)
        with pytest.raises(RuntimeError):
            access._note_via("p-fault", "app")
    assert "could not be" not in caplog.text


# --- the key domains of a token and of an App are disjoint ------------------------------------


def test_a_token_and_an_app_hash_texts_that_start_differently() -> None:
    """Each source is the digest of its own domain's text, so the two sets of keys never meet
    whatever string either input is: a token is no App, and an App id is no token."""
    assert forge.source_of("x") == hashlib.sha256(b"token:x").hexdigest()
    assert forge.app_source_of("x") == hashlib.sha256(b"app:x").hexdigest()
    assert forge.source_of(None) == ""
    inputs = ["", "x", "123", "app:123", "token:123", "token:", "app:", "\0app:\0", "a" * 70]
    tokens = {forge.source_of(text) for text in inputs}
    apps = {forge.app_source_of(text) for text in inputs}
    assert tokens.isdisjoint(apps) and len(tokens) == len(apps) == len(inputs)
    # the text a token of one domain would need to be in the other's is not one it can make
    assert forge.source_of("app:123") != forge.app_source_of("123")
    assert forge.app_source_of("token:123") != forge.source_of("123")
    # the digest of the bare token, as sources were keyed before, is no source any more
    assert forge.source_of("x") != hashlib.sha256(b"x").hexdigest()


# --- a count is what a 32-bit INTEGER column holds ---------------------------------------------


def test_the_largest_count_is_what_an_integer_column_holds() -> None:
    assert forge.COUNT_MAX == 2**31 - 1


@pytest.mark.parametrize("name", ["X-RateLimit-Limit", "X-RateLimit-Remaining"])
def test_both_count_headers_take_the_largest_integer_and_no_more(
    opener: FakeOpener, name: str
) -> None:
    assert forge._number({name: str(2**31 - 1)}, name) == 2**31 - 1
    assert forge._number({name: str(2**31)}, name) is None
    reset = str(int(time.time()) + 600)  # a count is kept only within a window
    _limited(opener, **{name: str(2**31 - 1), "Retry-After": "30", "X-RateLimit-Reset": reset})
    stored = forge._budgets[APP.source]
    assert (stored.limit if name.endswith("Limit") else stored.remaining) == 2**31 - 1
    forge._budgets.clear()
    _limited(opener, **{name: str(2**31), "Retry-After": "30"})
    stored = forge._budgets[APP.source]
    assert stored.limit is None and stored.remaining is None


# --- a stored value that is no time is healed, and a hold that is no time ends -------------------


@pytest.fixture
def later(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Move the clock the budget reads forward."""
    real = time.time

    def move(seconds: float) -> None:
        monkeypatch.setattr(time, "time", lambda: real() + seconds)

    return move


@pytest.mark.parametrize("stored", [1e18, float("inf"), 1e300])
def test_a_poisoned_hold_in_the_process_is_one_interval_and_then_none(
    stored: float, later: Callable[[float], None]
) -> None:
    forge._budgets[APP.source] = forge._Budget(until=stored)
    held = forge._take(APP.source)
    assert held is not None
    assert forge._budgets[APP.source].until < time.time() + forge.WAIT_UNKNOWN + 5
    assert forge._take(APP.source) is not None  # still inside that interval, not renewed
    until = forge._budgets[APP.source].until
    assert forge._take(APP.source) is not None and forge._budgets[APP.source].until == until
    later(forge.WAIT_UNKNOWN + 10)
    assert forge._take(APP.source) is None, "a retry is possible after one interval"
    assert forge.source_retry_at(APP.source) is None


@pytest.mark.parametrize("poison", [1e18, float("inf"), float("nan")])
def test_an_answer_noted_over_a_poisoned_budget_holds_by_what_it_says(poison: float) -> None:
    """The note is made apart from the take: it reads the budget as it is."""
    forge._budgets[APP.source] = forge._Budget(until=poison, reset=poison, in_flight=1)
    reset = int(time.time()) + 900
    budget = forge._note_here(
        APP.source,
        {"Retry-After": "30", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)},
        spent=True,
    )
    # a hold of the interval for a value that is no time, or the header's, not nan; not a day
    assert 25 <= budget.until - time.time() <= forge.WAIT_UNKNOWN + 5
    assert budget.reset == reset


def test_a_nan_hold_does_not_hide_a_real_hold(opener: FakeOpener) -> None:
    forge._budgets[APP.source] = forge._Budget(until=float("nan"))
    error = _limited(opener, **{"Retry-After": "300"})
    assert error.retry_at is not None
    assert 295 <= error.retry_at.timestamp() - time.time() <= 305
    held = forge._take(APP.source)
    assert held is not None and 295 <= held.timestamp() - time.time() <= 305


@pytest.mark.parametrize("stored", [1e18, float("inf"), float("nan"), -1.0])
def test_a_poisoned_window_end_does_not_make_every_answer_older(
    opener: FakeOpener, stored: float
) -> None:
    forge._budgets[APP.source] = forge._Budget(reset=stored, limit=5000)
    reset = int(time.time()) + 1200
    error = _limited(opener, **{"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
    assert error.retry_at is not None and int(error.retry_at.timestamp()) == reset
    assert forge._budgets[APP.source].reset == reset


@pytest.mark.parametrize("poison", [1e18, float("inf"), float("nan")])
def test_a_poisoned_shared_row_is_healed_for_everyone_once(
    monkeypatch: pytest.MonkeyPatch, poison: float, later: Callable[[float], None]
) -> None:
    """What another replica or an older version stored: this process reads it as one hold of
    the fallback interval (nan: none) and has the row rewritten to that, so no process renews
    it at each read."""
    row = {"value": SimpleNamespace(until=poison, limit=5000, remaining=7, reset=1e18)}
    repaired: list[tuple[str, float, float]] = []
    monkeypatch.setattr(shared_budget, "read", lambda source: row["value"])
    monkeypatch.setattr(
        shared_budget,
        "repair",
        lambda source, latest, until: repaired.append((source, latest, until)),
    )
    held = forge._take(APP.source)
    now = time.time()
    if poison != poison:
        assert held is None and repaired[0][2] == 0.0
    else:
        assert held is not None and abs(held.timestamp() - (now + forge.WAIT_UNKNOWN)) < 5
        assert abs(repaired[0][2] - (now + forge.WAIT_UNKNOWN)) < 5
    assert repaired[0][0] == APP.source and abs(repaired[0][1] - (now + forge.HOLD_MAX)) < 5
    budget = forge._budgets[APP.source]
    assert budget.reset is None and budget.remaining is None, "its window is no window"
    # the row as it is rewritten: a plain hold, read again and again as the same time
    row["value"] = SimpleNamespace(until=repaired[0][2], limit=5000, remaining=None, reset=None)
    repaired.clear()
    forge._budgets.clear()
    again = forge._take(APP.source)
    assert repaired == []
    if poison == poison:
        assert again is not None and again == held
    later(forge.WAIT_UNKNOWN + 10)
    forge._budgets.clear()
    assert forge._take(APP.source) is None


def test_a_shared_row_that_holds_nothing_poisoned_is_not_rewritten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = SimpleNamespace(
        until=time.time() + 30, limit=5000, remaining=4000, reset=time.time() + 600
    )
    monkeypatch.setattr(shared_budget, "read", lambda source: row)

    def fail(*args: Any) -> None:
        raise AssertionError("repaired a healthy row")

    monkeypatch.setattr(shared_budget, "repair", fail)
    assert forge._take(APP.source) is not None
    assert forge.source_retry_at(APP.source) is not None


def test_a_poisoned_shared_window_end_does_not_win_the_merge() -> None:
    budget = forge._Budget(remaining=7, reset=time.time() + 600, limit=5000)
    forge._merge(budget, SimpleNamespace(until=0.0, limit=None, remaining=1, reset=1e18))
    assert budget.remaining == 7  # the 1e18 window is no later window: what it says is not used


# --- Retry-After: 0 is a rate limit that names no time to wait ----------------------------------


def test_a_retry_after_of_zero_holds_for_the_fallback_interval(opener: FakeOpener) -> None:
    error = _limited(opener, **{"Retry-After": "0"})
    assert error.rate_limited and error.retry_at is not None
    assert (
        forge.WAIT_UNKNOWN - 5 <= error.retry_at.timestamp() - time.time() <= forge.WAIT_UNKNOWN + 5
    )


def test_a_rate_limited_visibility_check_is_unavailable_not_not_public(
    opener: FakeOpener,
) -> None:
    """ "Not public" is an answer about the repository; a spent budget is not."""
    opener.answers[f"{API}/repos/acme/widget"] = (429, {"Retry-After": "0"})
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        forge.Forge(None).visibility("acme/widget")
    assert raised.value.retry_at is not None


@pytest.mark.parametrize("poison", [1e18, float("inf")])
def test_a_poisoned_shared_row_that_cannot_be_rewritten_is_still_one_hold(
    monkeypatch: pytest.MonkeyPatch, poison: float, later: Callable[[float], None]
) -> None:
    """The database does not answer the rewrite: the process keeps the one hold the poisoned
    value became, so reading the row again does not make a new one."""
    row = SimpleNamespace(until=poison, limit=5000, remaining=None, reset=None)
    monkeypatch.setattr(shared_budget, "read", lambda source: row)
    monkeypatch.setattr(shared_budget, "repair", lambda source, latest, until: False)
    held = forge._take(APP.source)
    assert held is not None and abs(held.timestamp() - (time.time() + forge.WAIT_UNKNOWN)) < 5
    for step in (20, 40, 59):
        later(step)
        again = forge._take(APP.source)
        assert again is not None and abs(again.timestamp() - held.timestamp()) < 1
    later(forge.WAIT_UNKNOWN + 10)
    assert forge._take(APP.source) is None, "a retry is possible after one interval"
    later(forge.WAIT_UNKNOWN + 300)
    assert forge._take(APP.source) is None
    assert forge.source_retry_at(APP.source) is None


@pytest.mark.parametrize(
    ("answer", "unanswered", "status"),
    [
        (OSError("no route"), True, None),
        (http.client.IncompleteRead(b"x", 10), True, None),
        (502, False, 502),
        (403, False, 403),
    ],
)
def test_only_no_answer_at_all_is_marked_unanswered(
    opener: FakeOpener, answer: Any, unanswered: bool, status: int | None
) -> None:
    """The transport says when nothing came back (no connection, a cut answer); an answer
    with a status, a 5xx included, carries its status and is not 'unanswered'."""
    opener.answers[f"{API}/repos/acme/widget"] = answer
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        forge.Forge(INSTALLATION, granted="app", repository="acme/widget")._send(
            "/repos/acme/widget"
        )
    assert (raised.value.unanswered, raised.value.status) == (unanswered, status)


@pytest.mark.parametrize(
    ("errors", "limited"),
    [
        ([{"type": "FORBIDDEN"}], False),
        ([{"type": "INSUFFICIENT_SCOPES"}], False),
        ([{"type": "SOMETHING_NEW"}], False),
        (["not an object"], False),
        ([{"type": "RATE_LIMITED"}], True),
    ],
)
def test_a_graphql_error_is_a_refusal_of_the_read_or_a_rate_limit(
    opener: FakeOpener, errors: list[Any], limited: bool
) -> None:
    """A GraphQL answer with errors is the forge's answer about this read: a 403 refusal, a
    rate limit for RATE_LIMITED, never a forge that did not answer."""
    opener.answers[f"{API}/graphql"] = {"data": None, "errors": errors}
    opener.answers[f"{API}/repos/acme/widget"] = {"private": True, "full_name": "acme/widget"}
    reader = forge.Forge(INSTALLATION, granted="app", repository="acme/widget")
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        reader.items("acme/widget", [1])
    assert raised.value.status == 403 and not raised.value.unanswered
    assert raised.value.rate_limited is limited


def test_a_repository_the_grant_cannot_see_is_a_404_refusal(opener: FakeOpener) -> None:
    """A ref's 404, and the repository not there for the grant either: a 404 refusal of this
    read, never a forge that did not answer."""
    reader = forge.Forge(INSTALLATION, granted="app", repository="acme/widget")
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        reader.branch("acme/widget", "gone")  # both 404s: the fake answers None by default
    assert raised.value.status == 404 and not raised.value.unanswered


# --- a count without a window holds once, then says nothing (post-merge review of #2592) -------

SPENT_SOURCE = "w" * 64


@pytest.mark.parametrize("reset", [None, "x", "inf", "nan", "-5", "1e400"])
def test_a_low_remaining_without_a_usable_reset_holds_once_and_then_reads_again(
    later: Callable[[float], None], reset: str | None
) -> None:
    """A spent count whose answer names no usable window holds the source for WAIT_UNKNOWN,
    once: after it the source is read again, and its budget says nothing any more."""
    answer = {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "0"}
    if reset is not None:
        answer["X-RateLimit-Reset"] = reset
    forge._budgets.pop(SPENT_SOURCE, None)
    forge._note(SPENT_SOURCE, answer, spent=False)
    assert forge._take(SPENT_SOURCE) is not None
    later(forge.WAIT_UNKNOWN + 5)
    assert forge._take(SPENT_SOURCE) is None
    forge._note(SPENT_SOURCE, {}, spent=False)
    assert forge._says_nothing(forge._budgets[SPENT_SOURCE], time.time())
    forge._budgets.pop(SPENT_SOURCE, None)


def test_a_count_whose_poisoned_window_is_dropped_in_take_goes_with_it(
    later: Callable[[float], None],
) -> None:
    now = time.time()
    forge._budgets[SPENT_SOURCE] = forge._Budget(
        limit=5000, remaining=0, reset=float("inf"), until=now + 30
    )
    assert forge._take(SPENT_SOURCE) is not None  # the hold it had still holds
    later(forge.WAIT_UNKNOWN + 5)
    assert forge._take(SPENT_SOURCE) is None
    assert forge._budgets[SPENT_SOURCE].remaining is None
    forge._budgets.pop(SPENT_SOURCE, None)


def test_a_count_whose_poisoned_window_is_dropped_in_note_goes_with_it(
    later: Callable[[float], None],
) -> None:
    forge._budgets[SPENT_SOURCE] = forge._Budget(limit=5000, remaining=0, reset=float("inf"))
    forge._note_here(SPENT_SOURCE, {}, spent=False)
    assert forge._budgets[SPENT_SOURCE].remaining is None
    later(forge.WAIT_UNKNOWN + 5)
    assert forge._take(SPENT_SOURCE) is None
    forge._budgets.pop(SPENT_SOURCE, None)


@pytest.mark.parametrize("remaining", [None, "99999999999999999999"])
def test_a_new_window_without_a_usable_remaining_carries_no_count_of_the_old_one(
    later: Callable[[float], None], remaining: str | None
) -> None:
    """The old window's spent count holds to its own reset; a later reset whose answer has no
    usable count opens a window that count says nothing about."""
    now = time.time()
    forge._budgets.pop(SPENT_SOURCE, None)
    old = {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "0"}
    forge._note(SPENT_SOURCE, {**old, "X-RateLimit-Reset": str(int(now + 30))}, spent=False)
    new = {"X-RateLimit-Limit": "5000", "X-RateLimit-Reset": str(int(now + 3600))}
    if remaining is not None:
        new["X-RateLimit-Remaining"] = remaining
    forge._note(SPENT_SOURCE, new, spent=False)
    assert forge._budgets[SPENT_SOURCE].remaining is None
    later(forge.WAIT_UNKNOWN + 5)
    assert forge._take(SPENT_SOURCE) is None
    forge._budgets.pop(SPENT_SOURCE, None)
