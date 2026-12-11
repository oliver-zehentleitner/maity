"""docs/api.md §11: the forge reads themselves — `forge._get` against a fake opener,
the redirect guard, check runs and commit statuses, a repository the token cannot see."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import pytest

from maity_hub import forge
from tests.forge_fakes import FakeOpener, install

TOKEN = "ghp_test_token_value_never_printed"
SHA = "d91e294c" + "0" * 32


READER = forge.Forge(TOKEN)


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> FakeOpener:
    """The reads below are about `a/b`, which the forge reported public a moment ago: the
    visibility check itself has its own tests (`seen`)."""
    fake = install(monkeypatch)
    monkeypatch.setattr(forge, "_seen", {(_digest(TOKEN), "a/b"): (time.monotonic(), forge.PUBLIC)})
    return fake


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> FakeOpener:
    """A fake forge with no visibility known yet."""
    fake = install(monkeypatch)
    monkeypatch.setattr(forge, "_seen", {})
    return fake


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _paths(opener: FakeOpener) -> list[str]:
    return [r.full_url.removeprefix(f"https://{forge.API_HOST}") for r in opener.requests]


# --- _get ----------------------------------------------------------------------------------


def test_a_read_goes_to_the_api_host_with_the_token_and_the_api_headers(
    opener: FakeOpener,
) -> None:
    opener.answers["/repos/a/b"] = {"full_name": "a/b"}
    assert READER._get("/repos/a/b") == {"full_name": "a/b"}
    [request] = opener.requests
    assert request.full_url == "https://api.github.com/repos/a/b"
    headers = {k.lower(): v for k, v in request.header_items()}
    assert headers["authorization"] == f"Bearer {TOKEN}"
    assert headers["accept"] == "application/vnd.github+json"
    assert headers["x-github-api-version"] == "2022-11-28"


def test_a_404_is_none(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b/pulls/9"] = None
    assert READER._get("/repos/a/b/pulls/9") is None


@pytest.mark.parametrize("status", [401, 403, 429, 500, 502])
def test_any_other_status_is_unavailable_and_never_names_the_token(
    opener: FakeOpener, status: int
) -> None:
    opener.answers["/repos/a/b"] = status
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        READER._get("/repos/a/b")
    assert raised.value.status == status
    assert TOKEN not in str(raised.value)


@pytest.mark.parametrize(
    "failure",
    [
        http.client.IncompleteRead(b"partial"),
        http.client.BadStatusLine("garbage"),
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
    ],
)
def test_a_protocol_or_network_failure_is_unavailable(
    opener: FakeOpener, failure: BaseException
) -> None:
    opener.answers["/repos/a/b"] = failure
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        READER._get("/repos/a/b")
    assert TOKEN not in str(raised.value)


def test_without_a_token_nothing_is_sent(opener: FakeOpener) -> None:
    with pytest.raises(forge.ForgeUnavailableError):
        forge.Forge(None)._get("/repos/a/b")
    assert opener.requests == []


# --- the redirect guard ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/x",
        "http://api.github.com/repos/a/b",  # plain HTTP would carry the header in clear
        "https://api.github.com:8443/repos/a/b",
        "https://api.github.com:bad/repos/a/b",
        "https://api.github.com.evil.example/repos/a/b",
    ],
)
def test_a_redirect_leaves_https_api_github_com_only_by_refusal(target: str) -> None:
    handler = forge._SameHostOnly()
    request = urllib.request.Request("https://api.github.com/repos/a/b")
    with pytest.raises(forge.ForgeUnavailableError):
        handler.redirect_request(request, None, 301, "Moved", {}, target)


@pytest.mark.parametrize(
    "target", ["https://api.github.com/repositories/1", "https://api.github.com:443/repositories/1"]
)
def test_a_redirect_within_the_api_host_is_a_moved_repository_not_followed(target: str) -> None:
    """§11.4: a renamed or moved repository stops reads until its new URL is set."""
    handler = forge._SameHostOnly()
    request = urllib.request.Request("https://api.github.com/repos/a/b")
    with pytest.raises(forge.NotCoveredError) as raised:
        handler.redirect_request(request, None, 301, "Moved", {}, target)
    assert raised.value.reason == "repository_moved"


# --- a repository the token cannot see -----------------------------------------------------


def test_a_missing_ref_in_a_visible_repository_is_an_answer(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b"] = {"full_name": "a/b", "private": False}
    opener.answers["/repos/a/b/pulls/9"] = None
    opener.answers["/repos/a/b/branches/gone"] = None
    assert READER.pull_request("a/b", 9) == {"number": 9, "found": False}
    assert READER.branch("a/b", "gone")["found"] is False
    visibility = [r for r in opener.requests if r.full_url.endswith("/repos/a/b")]
    assert len(visibility) == 2  # public (§11.4) and visible, asked once, then remembered


def test_a_repository_the_token_cannot_see_is_unavailable_not_missing(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b"] = None
    opener.answers["/repos/a/b/pulls/9"] = None
    with pytest.raises(forge.NotCoveredError) as raised:
        READER.pull_request("a/b", 9)
    assert raised.value.reason == "no_grant"


# --- the operator's token reads public repositories only (§11.4) ---------------------------


def test_a_public_repository_is_read_after_one_visibility_check(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"full_name": "a/b", "private": False}
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    assert READER.branch("a/b", "main")["head_sha"] == SHA
    assert READER.branch("a/b", "main")["head_sha"] == SHA
    assert _paths(seen) == ["/repos/a/b", "/repos/a/b/branches/main", "/repos/a/b/branches/main"]


@pytest.mark.parametrize(
    ("answer", "reason"), [({"private": True}, "private_without_grant"), (None, "no_grant")]
)
def test_a_private_or_invisible_repository_is_never_read_with_the_token(
    seen: FakeOpener, answer: Any, reason: str
) -> None:
    seen.answers["/repos/a/b"] = answer
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    for _ in range(2):
        with pytest.raises(forge.NotCoveredError) as raised:
            READER.branch("a/b", "main")
        assert raised.value.reason == reason
    assert _paths(seen) == ["/repos/a/b"]  # the answer is remembered, the read never made


def test_every_kind_of_read_is_checked_graphql_included(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.items("a/b", [1])
    with pytest.raises(forge.NotCoveredError):
        READER.social_preview("a/b")
    with pytest.raises(forge.NotCoveredError):
        READER.file("a/b", "README.md", 1000)
    with pytest.raises(forge.NotCoveredError):
        READER.owner_avatar("a/b")
    assert _paths(seen) == ["/repos/a/b"]


def test_the_check_is_per_repository_whatever_the_case(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/A/B/branches/main"] = {"commit": {"sha": SHA}}
    READER.branch("A/B", "main")
    assert _paths(seen) == ["/repos/a/b", "/repos/A/B/branches/main"]


def test_a_visibility_the_forge_does_not_give_is_asked_again(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"full_name": "a/b"}  # no `private`
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        READER.branch("a/b", "main")
    assert not isinstance(raised.value, forge.NotCoveredError)
    seen.answers["/repos/a/b"] = 502
    with pytest.raises(forge.ForgeUnavailableError):
        READER.branch("a/b", "main")
    assert _paths(seen) == ["/repos/a/b", "/repos/a/b"]


def test_a_repository_turned_private_stops_at_the_next_check(
    seen: FakeOpener, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr("maity_hub.forge.time.monotonic", lambda: now[0])
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    READER.branch("a/b", "main")
    seen.answers["/repos/a/b"] = {"private": True}
    now[0] += forge.PUBLIC_SECONDS - 1
    READER.branch("a/b", "main")  # within the 10 minutes: not asked again
    now[0] += 1
    with pytest.raises(forge.NotCoveredError):
        READER.branch("a/b", "main")
    assert _paths(seen).count("/repos/a/b") == 2


def test_a_moved_repository_is_refused_and_remembered(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = forge.NotCoveredError("repository_moved")  # the 301
    for _ in range(2):
        with pytest.raises(forge.NotCoveredError) as raised:
            READER.branch("a/b", "main")
        assert raised.value.reason == "repository_moved"
    assert _paths(seen) == ["/repos/a/b"]


def test_a_read_redirected_after_the_check_asks_again_next_time(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/branches/main"] = forge.NotCoveredError("repository_moved")
    with pytest.raises(forge.NotCoveredError):
        READER.branch("a/b", "main")
    seen.answers["/repos/a/b"] = forge.NotCoveredError("repository_moved")
    with pytest.raises(forge.NotCoveredError) as raised:
        READER.branch("a/b", "main")
    assert raised.value.reason == "repository_moved"
    assert _paths(seen) == ["/repos/a/b", "/repos/a/b/branches/main", "/repos/a/b"]


@pytest.mark.parametrize(
    "target", ["https://api.github.com/repositories/1/branches/main", "https://evil.example/x"]
)
def test_a_refused_redirect_leaves_no_read_in_flight(target: str, opener: FakeOpener) -> None:
    """The redirect guard raises from inside the opener: the read it ends is no longer
    counted against the budget (§11.4), or the reserve would stay held for good."""

    def redirected(request: urllib.request.Request, timeout: float) -> Any:
        forge._SameHostOnly().redirect_request(request, None, 301, "Moved", {}, target)

    opener.open = redirected  # type: ignore[method-assign]
    with pytest.raises(forge.ForgeUnavailableError):
        READER._get("/repos/a/b/branches/main")
    assert forge._budgets[forge.source_of(TOKEN)].in_flight == 0


@pytest.mark.parametrize("refusal", [401, 403, None])  # None: a 404
def test_a_refused_read_asks_again_whether_it_is_public(
    seen: FakeOpener, refusal: int | None
) -> None:
    """§11.4: at once after a refusal, not only after 10 minutes."""
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    READER.branch("a/b", "main")
    seen.answers["/repos/a/b"] = {"private": True}
    seen.answers["/repos/a/b/pulls/9"] = refusal
    with pytest.raises(forge.ForgeUnavailableError):
        READER.pull_request("a/b", 9)
    with pytest.raises(forge.NotCoveredError) as raised:
        READER.branch("a/b", "main")
    assert raised.value.reason == "private_without_grant"
    assert _paths(seen).count("/repos/a/b/branches/main") == 1


def test_a_404_of_any_read_asks_again_whether_it_is_public(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/contents/README.md"] = None
    assert READER.file("a/b", "README.md", 1000) is None
    seen.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.file("a/b", "README.md", 1000)
    assert _paths(seen) == ["/repos/a/b", "/repos/a/b/contents/README.md", "/repos/a/b"]


@pytest.mark.parametrize("error", ["FORBIDDEN", "NOT_FOUND", None])
def test_a_graphql_error_asks_again_before_the_next_read(
    seen: FakeOpener, error: str | None
) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/graphql"] = {
        "data": {"repository": None},
        "errors": [{"type": error}] if error else [],
    }
    with contextlib.suppress(forge.ForgeUnavailableError):  # FORBIDDEN fails the read
        READER.items("a/b", [1])
    seen.answers["/repos/a/b"] = {"private": True}
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    with pytest.raises(forge.NotCoveredError):
        READER.branch("a/b", "main")
    assert _paths(seen) == ["/repos/a/b", "/graphql", "/repos/a/b"]


def test_a_missing_ref_after_a_recent_visibility_still_asks_again(seen: FakeOpener) -> None:
    """A 404 drops the kept "public", so the question whether the 404 is an answer asks the
    forge again: a repository that turned private in between is refused there, not taken as
    a ref that is not there, and the reads after it are refused too."""
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/branches/gone"] = None
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    assert READER.branch("a/b", "gone")["found"] is False
    seen.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError) as refused:
        READER.branch("a/b", "gone")
    assert refused.value.reason == "private_without_grant"
    with pytest.raises(forge.NotCoveredError):
        READER.branch("a/b", "main")
    assert "/repos/a/b/branches/main" not in _paths(seen)


@pytest.mark.parametrize(
    ("read", "path"),
    [
        (lambda: READER.branch("a/b", "gone"), "/repos/a/b/branches/gone"),
        (lambda: READER.tag("a/b", "v9"), "/repos/a/b/git/ref/tags/v9"),
        (lambda: READER.pull_request("a/b", 9), "/repos/a/b/pulls/9"),
    ],
)
def test_a_missing_ref_asks_once_whether_it_is_public(
    seen: FakeOpener, read: Callable[[], Any], path: str
) -> None:
    """A cold cache: the check before the read, the 404, then one more question whether the
    404 is an answer (the 404 dropped the kept answer), not two (the check and a second read
    of the repository for `_missing`)."""
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers[path] = None
    with contextlib.suppress(forge.ForgeUnavailableError):  # a pull request that is not there
        read()
    assert _paths(seen) == ["/repos/a/b", path, "/repos/a/b"]


def test_the_two_ages_of_one_kept_answer(seen: FakeOpener) -> None:
    """One answer: the check before a read takes it up to PUBLIC_SECONDS old, the question
    whether a 404 is an answer up to VISIBILITY_SECONDS; past that it asks again."""
    seen.answers["/repos/a/b"] = {"private": False}
    key = (_digest(TOKEN), "a/b")
    forge._seen[key] = (time.monotonic() - forge.VISIBILITY_SECONDS / 2, forge.PUBLIC)
    READER.require_covered("a/b")
    READER._missing("a/b")
    assert _paths(seen) == []  # young enough for both
    forge._seen[key] = (time.monotonic() - (forge.VISIBILITY_SECONDS + 60), forge.PUBLIC)
    READER.require_covered("a/b")
    assert _paths(seen) == []  # the check still takes it
    READER._missing("a/b")
    assert _paths(seen) == ["/repos/a/b"]  # the 404 question asks again, and keeps the answer
    assert forge._seen[key][1] == forge.PUBLIC
    assert time.monotonic() - forge._seen[key][0] < forge.VISIBILITY_SECONDS
    forge._seen[key] = (time.monotonic() - (forge.PUBLIC_SECONDS + 1), forge.PUBLIC)
    READER.require_covered("a/b")
    assert _paths(seen) == ["/repos/a/b", "/repos/a/b"]


def test_a_kept_private_answer_refuses_both_questions(seen: FakeOpener) -> None:
    """The operator's token: an answer that says private refuses the check and the 404
    question alike, without a read, as long as it is young enough."""
    forge._seen[(_digest(TOKEN), "a/b")] = (time.monotonic(), forge.PRIVATE)
    for ask in (READER.require_covered, READER._missing):
        with pytest.raises(forge.NotCoveredError) as refused:
            ask("a/b")
        assert refused.value.reason == "private_without_grant"
    assert _paths(seen) == []


def test_one_entry_whatever_the_spelling_of_the_repository(seen: FakeOpener) -> None:
    seen.answers["/repos/A/B"] = {"private": False}
    READER.require_covered("A/B")
    assert list(forge._seen) == [(_digest(TOKEN), "a/b")]
    READER.require_covered("a/b")
    READER._missing("A/b")
    assert _paths(seen) == ["/repos/A/B"]
    READER.forget_visibility("a/B")
    assert forge._seen == {}


def test_a_grant_counts_a_private_answer_as_visible(seen: FakeOpener) -> None:
    """A grant reads its private repository: `_missing` takes any answer that names it, kept
    under the grant's token, and asks again past VISIBILITY_SECONDS."""
    granted = forge.Forge(TOKEN, granted="app", repository="a/b")
    seen.answers["/repos/a/b"] = {"private": True}
    granted._missing("a/b")
    granted._missing("a/b")
    assert _paths(seen) == ["/repos/a/b"]
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PRIVATE
    seen.answers["/repos/a/b"] = None
    forge._seen[(_digest(TOKEN), "a/b")] = (
        time.monotonic() - forge.VISIBILITY_SECONDS - 1,
        forge.PRIVATE,
    )
    with pytest.raises(forge.ForgeUnavailableError, match="not visible"):
        granted._missing("a/b")


def test_a_moved_repository_is_kept_and_refused_as_moved(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = forge.NotCoveredError("repository_moved")  # the 301
    for _ in range(2):
        with pytest.raises(forge.NotCoveredError) as refused:
            READER.require_covered("a/b")
        assert refused.value.reason == "repository_moved"
    assert _paths(seen) == ["/repos/a/b"]
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.MOVED


def test_a_rate_limit_is_no_refusal(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/repos/a/b/branches/main"] = (403, {"X-RateLimit-Remaining": "0"})
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        READER.branch("a/b", "main")
    assert raised.value.rate_limited
    forge._budgets.clear()  # the rate limit's reset passed: the source is read again
    seen.answers["/repos/a/b/branches/main"] = {"commit": {"sha": SHA}}
    READER.branch("a/b", "main")
    assert _paths(seen).count("/repos/a/b") == 1


def test_a_graphql_refusal_asks_again_whether_it_is_public(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b"] = {"private": False}
    seen.answers["/graphql"] = {"data": {"repository": None}, "errors": [{"type": "NOT_FOUND"}]}
    assert READER.items("a/b", [1]) == ({1: None}, False)
    seen.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.items("a/b", [1])
    assert _paths(seen) == ["/repos/a/b", "/graphql", "/repos/a/b"]


def test_a_read_naming_no_repository_is_not_made_with_the_token(seen: FakeOpener) -> None:
    with pytest.raises(forge.ForgeUnavailableError):
        READER._call("/user")
    with pytest.raises(forge.ForgeUnavailableError):
        READER._call("/graphql", {"query": "{ viewer { login } }"})
    assert seen.requests == []


def test_without_a_token_no_visibility_is_asked(seen: FakeOpener) -> None:
    seen.answers["/repos/a/b/contents/README.md"] = None
    assert forge.Forge(None).file("a/b", "README.md", 1000) is None
    assert _paths(seen) == ["/repos/a/b/contents/README.md"]


# --- checks ----------------------------------------------------------------------------------


def _runs(*conclusions: str | None, total: int | None = None) -> dict[str, Any]:
    return {
        "total_count": total if total is not None else len(conclusions),
        "check_runs": [{"name": f"run {i}", "conclusion": c} for i, c in enumerate(conclusions)],
    }


def _checks_path(page: int) -> str:
    return f"/repos/a/b/commits/{SHA}/check-runs?per_page=100&page={page}"


def test_commit_statuses_count_like_check_runs(opener: FakeOpener) -> None:
    opener.answers[_checks_path(1)] = _runs()
    opener.answers[f"/repos/a/b/commits/{SHA}/status"] = {
        "state": "failure",
        "statuses": [{"context": "ci/jenkins", "state": "failure"}],
    }
    summary, detail = READER.checks("a/b", SHA)
    assert summary == "failure"
    assert detail == [{"name": "ci/jenkins", "status": "failure"}]


def test_a_failure_on_the_second_page_is_a_failure(opener: FakeOpener) -> None:
    opener.answers[_checks_path(1)] = _runs(*["success"] * 100, total=101)
    opener.answers[_checks_path(2)] = _runs("failure", total=101)
    opener.answers[f"/repos/a/b/commits/{SHA}/status"] = {"statuses": []}
    summary, detail = READER.checks("a/b", SHA)
    assert (summary, len(detail)) == ("failure", 101)


def test_more_runs_than_the_cap_are_unknown(opener: FakeOpener) -> None:
    for page in range(1, forge.MAX_PAGES + 1):
        opener.answers[_checks_path(page)] = _runs(*["success"] * 100, total=5000)
    opener.answers[f"/repos/a/b/commits/{SHA}/status"] = {"statuses": []}
    assert READER.checks("a/b", SHA)[0] == "unknown"


def test_no_permission_for_checks_is_unknown_not_a_failed_read(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b/pulls/3"] = {
        "state": "open",
        "head": {"sha": SHA},
        "base": {"ref": "main"},
        "merged_at": None,
    }
    opener.answers[_checks_path(1)] = 403
    pr = READER.pull_request("a/b", 3)
    assert (pr["found"], pr["state"], pr["head_sha"], pr["checks"]) == (
        True,
        "open",
        SHA,
        "unknown",
    )


def test_stale_runs_are_pending(opener: FakeOpener) -> None:
    opener.answers[_checks_path(1)] = _runs("success", "stale")
    opener.answers[f"/repos/a/b/commits/{SHA}/status"] = {"statuses": []}
    assert READER.checks("a/b", SHA)[0] == "pending"


def test_the_token_is_never_in_a_repr() -> None:
    assert TOKEN not in repr(READER) and TOKEN not in str(READER)


@pytest.mark.parametrize("headers", [{"X-RateLimit-Remaining": "0"}, {"Retry-After": "60"}])
def test_a_rate_limit_on_checks_is_no_answer_not_a_missing_permission(
    opener: FakeOpener, headers: dict[str, str]
) -> None:
    opener.answers[_checks_path(1)] = (403, headers)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        READER.checks("a/b", SHA)
    assert raised.value.rate_limited is True


def test_repository_visibility_is_remembered_per_token(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b"] = {"full_name": "a/b", "private": False}
    opener.answers["/repos/a/b/pulls/9"] = None
    READER.pull_request("a/b", 9)
    other = forge.Forge("another-token")
    other.pull_request("a/b", 9)
    visibility = [r for r in opener.requests if r.full_url.endswith("/repos/a/b")]
    # each token asked for itself, once after the 404 (the one kept answer is both whether it
    # is public and whether it is visible, §11.4), the other token also before its first read
    assert len(visibility) == 3
    assert all(TOKEN not in str(key) for key in forge._seen)


# --- the logo (§11.2) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        ({"type": "Organization", "avatar_url": "https://avatars.githubusercontent.com/u/1"},
         "https://avatars.githubusercontent.com/u/1"),
        ({"type": "User", "avatar_url": "https://avatars.githubusercontent.com/u/2"}, None),
        ({"avatar_url": "https://avatars.githubusercontent.com/u/3"}, None),
    ],
)  # fmt: skip
def test_the_owners_avatar_is_a_logo_only_for_an_organization(
    opener: FakeOpener, owner: dict[str, Any], expected: str | None
) -> None:
    opener.answers["/repos/a/b"] = {"full_name": "a/b", "owner": owner}
    assert READER.owner_avatar("a/b") == expected


# --- the rate limit budget per source (§11.4) ------------------------------------------------


class Answered(io.BytesIO):
    """A 200 with the forge's rate limit headers."""

    def __init__(self, body: Any, headers: dict[str, str]) -> None:
        super().__init__(json.dumps(body).encode())
        self.headers = headers


def _limits(remaining: int, reset: float, limit: int = 5000) -> dict[str, str]:
    return {"X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(int(reset))}  # fmt: skip


def test_a_spent_budget_stops_reads_until_the_reset_and_says_when(opener: FakeOpener) -> None:
    import time

    reset = time.time() + 600
    opener.answers["/repos/acme/maity"] = (403, _limits(0, reset))
    with pytest.raises(forge.ForgeUnavailableError) as first:
        READER._get("/repos/acme/maity")
    assert first.value.rate_limited and first.value.retry_at is not None
    assert abs(first.value.retry_at.timestamp() - int(reset)) < 1
    sent = len(opener.requests)
    with pytest.raises(forge.ForgeUnavailableError) as second:
        READER._get("/repos/acme/other")
    assert second.value.retry_at == first.value.retry_at
    assert len(opener.requests) == sent  # nothing went out while the budget is spent
    assert READER.retry_at() == first.value.retry_at


def test_a_budget_under_five_percent_is_kept_for_the_reset(
    opener: FakeOpener, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    reset = time.time() + 900
    answers = iter(
        [Answered({"ok": 1}, _limits(249, reset)), Answered({"ok": 2}, _limits(240, reset))]
    )
    monkeypatch.setattr(
        forge, "_opener", type("O", (), {"open": lambda _s, r, timeout: next(answers)})()
    )
    assert READER._get("/repos/a/b") == {"ok": 1}  # 249 of 5000 is under 5 %
    with pytest.raises(forge.ForgeUnavailableError) as held:
        READER._get("/repos/a/b")
    assert held.value.rate_limited and held.value.status is None


def test_a_budget_above_five_percent_reads_on(
    opener: FakeOpener, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    answers = iter([Answered({"ok": 1}, _limits(251, time.time() + 900)), Answered({"ok": 2}, {})])
    monkeypatch.setattr(
        forge, "_opener", type("O", (), {"open": lambda _s, r, timeout: next(answers)})()
    )
    assert READER._get("/repos/a/b") == {"ok": 1}
    assert READER._get("/repos/a/b") == {"ok": 2}
    assert READER.retry_at() is None


def test_a_retry_after_holds_that_long(opener: FakeOpener) -> None:
    import time

    opener.answers["/repos/a/b"] = (429, {"Retry-After": "120"})
    with pytest.raises(forge.ForgeUnavailableError) as error:
        READER._get("/repos/a/b")
    assert error.value.rate_limited and error.value.retry_at is not None
    assert 110 < error.value.retry_at.timestamp() - time.time() <= 121


def test_the_budget_is_per_token(opener: FakeOpener) -> None:
    import time

    opener.answers["/repos/a/b"] = (403, _limits(0, time.time() + 600))
    with pytest.raises(forge.ForgeUnavailableError):
        READER._get("/repos/a/b")
    other = forge.Forge("ghp_another_owners_token")
    opener.answers["/repos/a/b"] = {"name": "maity", "private": False}  # its own visibility check
    assert other._get("/repos/a/b") == {"name": "maity", "private": False}
    assert other.retry_at() is None and READER.retry_at() is not None


def test_after_the_reset_the_source_is_read_again(
    opener: FakeOpener, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    import types

    now = time.time()
    opener.answers["/repos/a/b"] = (403, _limits(0, now + 60))
    with pytest.raises(forge.ForgeUnavailableError):
        READER._get("/repos/a/b")
    monkeypatch.setattr(
        forge, "time", types.SimpleNamespace(time=lambda: now + 61, monotonic=time.monotonic)
    )
    opener.answers["/repos/a/b"] = {"name": "maity"}
    assert READER._get("/repos/a/b") == {"name": "maity"}


def test_a_plain_403_is_no_spent_budget(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b"] = (403, {"X-RateLimit-Remaining": "4000"})
    with pytest.raises(forge.ForgeUnavailableError) as error:
        READER._get("/repos/a/b")
    assert not error.value.rate_limited and error.value.retry_at is None
    assert READER.retry_at() is None


def test_parallel_reads_never_spend_more_than_was_left() -> None:
    """Reads are counted before they are sent: with 6 of 100 left, one more fits above
    the 5 % kept; the others wait for the reset instead of going out together."""
    import time

    source = forge.source_of(TOKEN)
    forge._note(source, _limits(6, time.time() + 600, limit=100), spent=False)
    sent = [forge._take(source) is None for _ in range(8)]
    assert sent.count(True) == 1
    assert READER.retry_at() is not None


def test_a_late_answer_does_not_raise_what_is_left() -> None:
    """Answers arrive in any order: within one window the lowest count stands; a later
    reset starts a new window."""
    import time

    source = forge.source_of(TOKEN)
    reset = time.time() + 600
    forge._note(source, _limits(2000, reset), spent=False)
    forge._note(source, _limits(3000, reset), spent=False)  # sent earlier, answered later
    assert forge._budgets[source].remaining == 2000
    forge._note(source, _limits(4999, reset + 3600), spent=False)
    assert forge._budgets[source].remaining == 4999


def test_a_read_without_an_answer_is_no_longer_counted(opener: FakeOpener) -> None:
    source = forge.source_of(TOKEN)
    opener.answers["/repos/acme/maity"] = TimeoutError()
    with pytest.raises(forge.ForgeUnavailableError):
        READER._get("/repos/acme/maity")
    assert forge._budgets[source].in_flight == 0


def test_a_late_answer_from_an_earlier_window_leaves_the_new_one_alone() -> None:
    """Across the reset: a 403 with Remaining 0 from the hour that ended, answered
    after the new hour's first answer, neither lowers the new budget nor holds it."""
    import time

    source = forge.source_of(TOKEN)
    now = time.time()
    forge._note(source, _limits(4999, now + 3600), spent=False)
    forge._note(source, _limits(0, now - 1), spent=True)
    assert forge._budgets[source].remaining == 4999
    assert forge._budgets[source].reset == int(now + 3600)
    assert READER.retry_at() is None
    assert forge._take(source) is None  # the new hour is read


def test_a_retry_after_from_an_earlier_window_still_holds() -> None:
    import time

    source = forge.source_of(TOKEN)
    now = time.time()
    forge._note(source, _limits(4999, now + 3600), spent=False)
    late = {**_limits(0, now - 1), "Retry-After": "30"}
    forge._note(source, late, spent=True)
    held = READER.retry_at()
    assert held is not None and 20 < held.timestamp() - time.time() <= 31
    assert forge._budgets[source].remaining == 4999


# --- what the process keeps stays bounded --------------------------------------------------


def test_budgets_that_say_nothing_go_beyond_the_kept_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Installation tokens are minted every hour: the budgets of the old ones, their
    window over and nothing in flight, go once more than BUDGETS_KEPT are known, and so
    does one whose count has no window; one still in flight, held, or with a count that
    still counts stays."""
    monkeypatch.setattr(forge, "BUDGETS_KEPT", 8)
    now = time.time()
    for n in range(20):  # spent hours of tokens no longer minted
        forge._budgets[f"old-{n}"] = forge._Budget(limit=5000, remaining=10, reset=now - 1)
    forge._budgets["flying"] = forge._Budget(in_flight=1)
    forge._budgets["held"] = forge._Budget(until=now + 600)
    forge._budgets["counting"] = forge._Budget(limit=5000, remaining=4000, reset=now + 600)
    forge._budgets["no-reset"] = forge._Budget(limit=5000, remaining=10)
    assert forge._take("new") is None
    # a count without a window says nothing once its one hold is over
    assert set(forge._budgets) == {"flying", "held", "counting", "new"}


def test_a_dropped_budget_answers_as_the_kept_one_would(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dropping changes no answer: a budget whose window is over reads on at once."""
    monkeypatch.setattr(forge, "BUDGETS_KEPT", 0)
    now = time.time()
    forge._budgets["source"] = forge._Budget(limit=100, remaining=0, reset=now - 1)
    assert forge._take("other") is None
    assert "source" not in forge._budgets
    assert forge._take("source") is None


def test_a_visibility_cache_drops_stale_entries_and_keeps_at_most_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(forge, "CACHE_KEPT", 10)
    cache: dict[Any, Any] = {}
    monkeypatch.setattr(forge, "_seen", cache)
    seconds = forge.PUBLIC_SECONDS
    now = time.monotonic()
    for n in range(5):  # tokens rotated away, their entries past their time
        cache[(f"old-{n}", "a/b")] = (now - seconds - 1, forge.PUBLIC)
    for n in range(5):
        cache[(f"live-{n}", "a/b")] = (now, forge.PUBLIC)
    forge._keep(cache, ("new", "a/b"), (now, forge.PUBLIC), seconds)
    assert len(cache) == 6 and not any(token.startswith("old") for token, _ in cache)
    for n in range(30):  # all fresh: the oldest written go
        forge._keep(cache, (f"more-{n}", "a/b"), (now, forge.PRIVATE), seconds)
    assert len(cache) == 10
    assert set(cache) == {(f"more-{n}", "a/b") for n in range(20, 30)}


class _Gated(FakeOpener):
    """The first request for `/repos/a/b` stops on `gate` until the test lets it go, and is
    answered `first`; every later one is answered at once from `answers`."""

    def __init__(self, first: Any) -> None:
        super().__init__()
        self.first = first
        self.gate = threading.Event()
        self.asked = threading.Event()
        self._taken = False

    def open(self, request: Any, timeout: float) -> Any:
        if request.full_url.endswith("/repos/a/b") and not self._taken:
            self._taken = True
            self.asked.set()
            assert self.gate.wait(10)
            self.requests.append(request)
            return io.BytesIO(json.dumps(self.first).encode())
        return super().open(request, timeout)


def _in_flight(monkeypatch: pytest.MonkeyPatch) -> tuple[_Gated, list[Any], threading.Thread]:
    """A visibility check asking the forge, which answers "public" only when the test says."""
    gated = _Gated({"private": False})
    monkeypatch.setattr(forge, "_opener", gated)
    monkeypatch.setattr(forge, "_seen", {})
    outcome: list[Any] = []

    def check() -> None:
        try:
            READER.require_covered("a/b")
            outcome.append("covered")
        except Exception as error:  # noqa: BLE001 - the test reads what the check raised
            outcome.append(error)

    thread = threading.Thread(target=check)
    thread.start()
    assert gated.asked.wait(10)
    return gated, outcome, thread


def test_an_older_public_answer_does_not_supersede_a_newer_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check asked before the repository was seen private (the operator's check, the same
    token) and answered after it: its "public" is obsolete, kept nowhere, and no read goes
    out on it. §11.4: a private repository never reads through the operator's token."""
    gated, outcome, thread = _in_flight(monkeypatch)
    gated.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")  # a later check: the forge says private
    gated.gate.set()
    thread.join(10)
    assert isinstance(outcome[0], forge.ForgeUnavailableError)
    assert not isinstance(outcome[0], forge.NotCoveredError)
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PRIVATE
    with pytest.raises(forge.NotCoveredError):  # still refused, without a request
        READER.require_covered("a/b")
    assert len(gated.requests) == 2


def test_an_older_public_answer_does_not_supersede_an_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused read drops the kept answer (`forget_visibility`): a check asked before it
    keeps nothing, so the next read asks again."""
    gated, outcome, thread = _in_flight(monkeypatch)
    READER.forget_visibility("A/b")  # whichever spelling
    gated.gate.set()
    thread.join(10)
    assert isinstance(outcome[0], forge.ForgeUnavailableError)
    assert forge._seen == {}
    gated.answers["/repos/a/b"] = {"private": False}
    READER.require_covered("a/b")  # asked again, and kept
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PUBLIC


def test_an_evicted_mark_still_makes_an_older_public_answer_obsolete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_marks` is one map for every token and repository, bounded by CACHE_KEPT: marks of
    other keys can drop a refusal's mark. The floor of the dropped marks still makes the
    older "public" obsolete, and `_marks` stays within the bound."""
    monkeypatch.setattr(forge, "CACHE_KEPT", 4)
    monkeypatch.setattr(forge, "_marks", {})
    monkeypatch.setattr(forge, "_marks_floor", 0)
    gated, outcome, thread = _in_flight(monkeypatch)
    gated.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")  # a later check: the forge says private, and marks it
    for n in range(4):  # other repositories' invalidations drop that mark for the bound
        READER.forget_visibility(f"other/{n}")
    assert (_digest(TOKEN), "a/b") not in forge._marks
    assert len(forge._marks) == 4
    gated.gate.set()
    thread.join(10)
    assert isinstance(outcome[0], forge.ForgeUnavailableError)
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PRIVATE
    for n in range(20):
        READER.forget_visibility(f"more/{n}")
    assert len(forge._marks) == 4


def test_a_mark_dropped_for_its_age_still_makes_an_older_public_answer_obsolete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mark is also dropped when it is past PUBLIC_SECONDS and the map is full. That
    removal raises the floor too, so the older "public" stays obsolete."""
    now = [1000.0]
    monkeypatch.setattr("maity_hub.forge.time.monotonic", lambda: now[0])
    monkeypatch.setattr(forge, "CACHE_KEPT", 2)
    monkeypatch.setattr(forge, "_marks", {})
    monkeypatch.setattr(forge, "_marks_floor", 0)
    gated, outcome, thread = _in_flight(monkeypatch)
    gated.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")  # private, and marks it
    READER.forget_visibility("other/0")  # the map of marks is full
    assert len(forge._marks) == 2
    now[0] += forge.PUBLIC_SECONDS + 1  # both marks are past their age
    READER.forget_visibility("other/1")  # drops them for their age
    assert (_digest(TOKEN), "a/b") not in forge._marks
    gated.gate.set()
    thread.join(10)
    assert isinstance(outcome[0], forge.ForgeUnavailableError)
    assert forge._seen.get((_digest(TOKEN), "a/b"), (0, None))[1] != forge.PUBLIC


class _GatedGet(FakeOpener):
    """The first `GET /repos/a/b` through `_get` stops on `gate`; answered `first` when let go."""

    def __init__(self, first: Any) -> None:
        super().__init__()
        self.first = first
        self.gate = threading.Event()
        self.asked = threading.Event()
        self._taken = False

    def open(self, request: Any, timeout: float) -> Any:
        if request.full_url.endswith("/repos/a/b") and not self._taken:
            self._taken = True
            self.asked.set()
            assert self.gate.wait(10)
            self.requests.append(request)
            return io.BytesIO(json.dumps(self.first).encode())
        return super().open(request, timeout)


def test_an_older_grant_public_answer_does_not_supersede_a_newer_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cross path: a grant's question whether a 404 is an answer (`_missing`), with the
    same token as the operator, is asked while the repository is public and answered after the
    operator's check recorded it private. Its "public" is obsolete and kept nowhere."""
    gated = _GatedGet({"private": False})
    monkeypatch.setattr(forge, "_opener", gated)
    monkeypatch.setattr(forge, "_seen", {})
    monkeypatch.setattr(forge, "_marks", {})
    monkeypatch.setattr(forge, "_marks_floor", 0)
    granted = forge.Forge(TOKEN, granted="owner_token", repository="a/b")
    outcome: list[Any] = []

    def ask() -> None:
        try:
            granted._missing("a/b")
            outcome.append("answered")
        except Exception as error:  # noqa: BLE001 - the test reads what was raised
            outcome.append(error)

    thread = threading.Thread(target=ask)
    thread.start()
    assert gated.asked.wait(10)
    gated.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")  # the operator's check: private
    gated.gate.set()
    thread.join(10)
    assert outcome == ["answered"]  # the grant's own 404 stays an answer
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PRIVATE
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")


def test_a_reader_without_a_token_writes_no_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tokenless sweep and `repository_public` drop the kept answer through
    `forget_visibility`; without a token that leaves no mark in `_marks`."""
    monkeypatch.setattr(forge, "_marks", {})
    forge.Forge(None).forget_visibility("a/b")
    forge.Forge(None).repository_public("c/d")
    assert forge._marks == {}
    READER.forget_visibility("a/b")
    assert list(forge._marks) == [(_digest(TOKEN), "a/b")]


def test_a_public_answer_asked_after_a_refusal_is_kept(seen: FakeOpener) -> None:
    """Only a request asked before the refusal or the invalidation is obsolete."""
    seen.answers["/repos/a/b"] = {"private": True}
    with pytest.raises(forge.NotCoveredError):
        READER.require_covered("a/b")
    READER.forget_visibility("a/b")
    seen.answers["/repos/a/b"] = {"private": False}
    READER.require_covered("a/b")
    assert forge._seen[(_digest(TOKEN), "a/b")][1] == forge.PUBLIC


def test_a_refusal_found_late_is_kept_over_a_newer_public_answer(seen: FakeOpener) -> None:
    """A refusal wins, whichever request it came from: it is never obsolete."""
    key = (_digest(TOKEN), "a/b")
    older, newer = forge._ticket(), forge._ticket()
    assert forge._observed(key, forge.PUBLIC, newer)
    assert forge._observed(key, forge.PRIVATE, older)
    assert forge._seen[key][1] == forge.PRIVATE
    assert not forge._observed(key, forge.PUBLIC, older)
    assert forge._seen[key][1] == forge.PRIVATE


# --- a raw read takes the same route as every read (§6.8, §11.4) ---------------------------

BIG = b"## 1 Big\n" + b"x" * 2000
CONTENTS = f"/repos/a/b/contents/docs/api.md?ref={SHA}"


def _without_content(size: int) -> dict[str, Any]:
    return {"type": "file", "size": size, "encoding": "none", "content": ""}


def test_a_file_the_api_answers_without_content_is_read_raw_up_to_the_cap(
    opener: FakeOpener,
) -> None:
    opener.answers[CONTENTS] = _without_content(len(BIG))
    opener.raw[CONTENTS] = BIG
    assert READER.file_at("a/b", "docs/api.md", SHA, len(BIG)) == BIG
    raw = opener.requests[-1]
    assert raw.get_header("Accept") == "application/vnd.github.raw"
    assert raw.get_header("Authorization") == f"Bearer {TOKEN}"
    opener.raw[CONTENTS] = BIG + b"more"  # the forge sends more than its `size` said
    with pytest.raises(ValueError, match="too large"):
        READER.file_at("a/b", "docs/api.md", SHA, len(BIG))


def test_a_raw_read_of_a_private_repository_is_never_made_with_the_token(
    seen: FakeOpener,
) -> None:
    seen.answers["/repos/a/b"] = {"private": True}
    seen.raw[CONTENTS] = BIG
    with pytest.raises(forge.NotCoveredError) as raised:
        READER._get(CONTENTS, raw_cap=len(BIG))
    assert raised.value.reason == "private_without_grant"
    assert _paths(seen) == ["/repos/a/b"]  # the visibility check, never the file


def test_a_raw_read_under_a_grant_reads_another_repository_without_the_token(
    seen: FakeOpener,
) -> None:
    granted = forge.Forge(TOKEN, granted="app", repository="a/b")
    other = f"/repos/c/d/contents/docs/api.md?ref={SHA}"
    seen.answers[other] = _without_content(len(BIG))
    seen.raw[other] = BIG
    assert granted.file_at("c/d", "docs/api.md", SHA, len(BIG)) == BIG
    assert [r.get_header("Accept") for r in seen.requests] == [
        "application/vnd.github+json",
        "application/vnd.github.raw",
    ]
    assert all(r.get_header("Authorization") is None for r in seen.requests)


def test_an_answer_over_the_cap_is_refused_unread(
    opener: FakeOpener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(forge, "ANSWER_CAP", 64)
    opener.answers["/repos/a/b/commits/x"] = {"sha": "a" * 40}  # 51 bytes
    assert READER._get("/repos/a/b/commits/x") == {"sha": "a" * 40}
    opener.answers["/repos/a/b/commits/x"] = {"sha": "a" * 60}
    with pytest.raises(forge.ForgeUnavailableError, match="over the size"):
        READER._get("/repos/a/b/commits/x")


class _PlainRegistering(forge._Registering, http.client.HTTPConnection):
    """The forge's connection over plain HTTP, for a server on this machine."""


class _PlainHandler(urllib.request.HTTPHandler):
    def http_open(self, req: Any) -> Any:
        return self.do_open(_PlainRegistering, req)


HEADS = {
    "headers": b"HTTP/1.1 200 OK\r\n",  # then the headers, a byte at a time
    "length": b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n",
    "chunked": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
    "raw": b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n",
}
DRIPS = {"headers": b"X", "length": b" ", "chunked": b"1\r\n \r\n", "raw": b"x"}


@contextlib.contextmanager
def _trickling(mode: str) -> Any:
    """A server on this machine that answers with `HEADS[mode]` and then sends `DRIPS[mode]`
    every 50 ms, never finishing: each recv of the client gets something long before any
    per-recv timeout, so only a deadline on the whole request ends it."""
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def serve() -> None:
        with contextlib.suppress(OSError):
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(HEADS[mode])
                while not stop.is_set():
                    conn.sendall(DRIPS[mode])
                    time.sleep(0.05)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=2)


@pytest.mark.parametrize("mode", sorted(HEADS))
def test_a_trickling_forge_is_cut_off_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    # The deadline covers the whole request: the headers, a body with a length, a chunked
    # body and a file's raw bytes. 50 ms between bytes never trips the per-recv TIMEOUT.
    monkeypatch.setattr(forge, "READ_SECONDS", 0.5)
    opener = urllib.request.build_opener(_PlainHandler)
    with _trickling(mode) as port:
        started = time.monotonic()
        with (
            pytest.raises(forge.ForgeUnavailableError, match="did not answer: timeout"),
            forge.bounded(),
            opener.open(f"http://127.0.0.1:{port}/repos/a/b", timeout=forge.TIMEOUT) as response,
        ):
            if mode == "raw":
                forge.read_bounded(response, 1_000_000)
            else:
                forge.json_answer(response)
        assert time.monotonic() - started < 2.0


def test_a_stalled_tls_handshake_is_cut_off_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The forge's own opener over TLS: the server takes the connection and never answers the
    # handshake. The socket is held from the TCP connection on, so the deadline ends the
    # handshake, not the per-recv TIMEOUT.
    monkeypatch.setattr(forge, "READ_SECONDS", 0.5)
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    held: list[socket.socket] = []
    threading.Thread(target=lambda: held.append(listener.accept()[0]), daemon=True).start()
    opener = urllib.request.build_opener(forge._SameHostOnly, forge._BoundedHTTPS)  # no stub
    try:
        started = time.monotonic()
        with (
            pytest.raises(forge.ForgeUnavailableError, match="did not answer: timeout"),
            forge.bounded(),
        ):
            opener.open(f"https://127.0.0.1:{port}/repos/a/b", timeout=5.0)
        assert time.monotonic() - started < 2.0
    finally:
        listener.close()
        for conn in held:
            conn.close()


def test_a_socket_held_after_the_deadline_is_shut_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A connection whose handshake ends after the deadline gives its socket to a read whose
    # timer has already fired: the socket is shut as it is held, and the read after it ends
    # at once instead of trickling on unbounded.
    monkeypatch.setattr(forge, "READ_SECONDS", 0.1)
    ours, theirs = socket.socketpair()
    try:
        with (
            pytest.raises(forge.ForgeUnavailableError, match="did not answer: timeout"),
            forge.bounded(),
        ):
            time.sleep(0.3)
            forge._hold(ours)
            ours.settimeout(5.0)
            started = time.monotonic()
            assert ours.recv(1) == b""
            assert time.monotonic() - started < 1.0
    finally:
        ours.close()
        theirs.close()


class _SlowSocket:
    """A socket whose connect waits out its own timeout and fails, as a black hole does."""

    waits: list[float] = []

    def __init__(self, *_args: Any) -> None:
        self.wait: float | None = None

    def settimeout(self, wait: float | None) -> None:
        self.wait = wait

    def connect(self, _peer: Any) -> None:
        assert self.wait is not None
        _SlowSocket.waits.append(self.wait)
        time.sleep(self.wait)
        raise TimeoutError("timed out")

    def close(self) -> None:
        pass


def test_the_connection_attempts_end_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    # Three addresses that never answer, each attempt with the per-recv TIMEOUT of 10 s:
    # without the deadline the connect alone would take 30 s. Each attempt gets the time left.
    monkeypatch.setattr(forge, "READ_SECONDS", 0.3)
    peers = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (f"192.0.2.{n}", 443)) for n in (1, 2, 3)]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: peers)
    monkeypatch.setattr(socket, "socket", _SlowSocket)
    _SlowSocket.waits = []
    started = time.monotonic()
    with (
        pytest.raises(forge.ForgeUnavailableError, match="did not answer: timeout"),
        forge.bounded(),
    ):
        forge._connect(("api.example", 443), forge.TIMEOUT)
    assert time.monotonic() - started < 1.0
    assert _SlowSocket.waits and all(w <= 0.3 for w in _SlowSocket.waits)


@pytest.mark.parametrize(
    "repository", ["acme/..", "acme/name%2Fother", "acme/n?x=1", "../evil", "acme/w.git"]
)
def test_a_stored_repository_path_is_checked_before_the_forge_is_asked(
    opener: FakeOpener, repository: str
) -> None:
    # §6.1: a URL stored before the write checked it names no other path at the forge; the
    # read is refused and nothing is sent.
    with pytest.raises(forge.ForgeUnavailableError, match="names no valid repository"):
        READER._send(f"/repos/{repository}/commits/x")
    assert opener.requests == []


@pytest.mark.parametrize("read", ["social_preview", "items"])
def test_a_graphql_read_on_a_grant_checks_the_repository_too(opener: FakeOpener, read: str) -> None:
    # A GraphQL read names its repository in the variables, not the path: a grant bound to
    # a stored invalid `owner/name` asks the forge nothing either (§6.1).
    granted = forge.Forge(TOKEN, granted="owner_token", repository="acme/..")
    with pytest.raises(forge.ForgeUnavailableError, match="names no valid repository"):
        if read == "social_preview":
            granted.social_preview("acme/..")
        else:
            granted.items("acme/..", [1])
    assert opener.requests == []


def test_a_graphql_read_that_names_no_repository_is_refused(opener: FakeOpener) -> None:
    # Every GraphQL read of the hub names its repository in `owner` and `name`; one without
    # them is refused, never sent unchecked (§6.1).
    with pytest.raises(forge.InvalidRepositoryError, match="names no valid repository"):
        READER._send("/graphql", {"query": "{ viewer { login } }", "variables": {}})
    assert opener.requests == []


@pytest.mark.parametrize(
    ("url", "repository"),
    [("https://github.com/acme/", "acme/"), ("https://github.com/", "/"), ("github.com", "/")],
)
def test_a_stored_url_short_of_two_segments_is_no_repository(
    opener: FakeOpener, url: str, repository: str
) -> None:
    # Fewer than two path segments give no `owner/name`, never a ValueError: the read is
    # refused as for any invalid repository (§6.1), with the error the probe keeps to that
    # project (`test_probe`).
    assert forge.repository_of(url) == repository
    with pytest.raises(forge.InvalidRepositoryError, match="names no valid repository"):
        READER._send(f"/repos/{forge.repository_of(url)}/commits/x")
    assert opener.requests == []


@pytest.mark.parametrize("url", ["https://github.com/acme/", "https://github.com/acme/.."])
def test_a_token_read_of_an_invalid_repository_is_refused_as_one(
    opener: FakeOpener, url: str
) -> None:
    # On the token's path, too, before it looks for the repository in the path: an empty
    # segment is not the plain refusal of a read that names none, which ends a probe round.
    path = f"/repos/{forge.repository_of(url)}/releases?per_page=1"
    with pytest.raises(forge.InvalidRepositoryError):
        READER._get(path)
    with pytest.raises(forge.InvalidRepositoryError):
        READER._call(path)
    assert opener.requests == []


def test_a_refused_read_holds_none_of_the_budget(opener: FakeOpener) -> None:
    source = forge.source_of(TOKEN)
    before = forge._budgets[source].in_flight if source in forge._budgets else 0
    for _ in range(3):
        with pytest.raises(forge.InvalidRepositoryError):
            READER._send("/repos/acme//commits/x")
        with pytest.raises(forge.InvalidRepositoryError):
            forge.Forge(None)._send("/repos/acme//commits/x")
    assert (forge._budgets[source].in_flight if source in forge._budgets else 0) == before
    assert (forge._budgets[""].in_flight if "" in forge._budgets else 0) == 0
    assert opener.requests == []


def test_a_valid_repository_path_is_asked(opener: FakeOpener) -> None:
    opener.answers["/repos/a/b.c_d-e/commits/x"] = {"sha": "a" * 40}
    assert READER._send("/repos/a/b.c_d-e/commits/x") == {"sha": "a" * 40}


@contextlib.contextmanager
def _short(head: bytes, body: bytes) -> Any:
    """A server that sends `head`, then `body`, and closes: less than it declared."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        with contextlib.suppress(OSError):
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(head + body)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    ("head", "body"),
    [
        (b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n", b'{"a": 1}'),
        (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", b'8\r\n{"a": 1}\r\n'),
    ],
    ids=["length", "chunked"],
)
def test_an_answer_cut_short_is_no_answer(head: bytes, body: bytes) -> None:
    # A body that ends before its declared length, or a chunked one without its last chunk,
    # parses as JSON here: it must still not count as the forge's answer.
    opener = urllib.request.build_opener(_PlainHandler)
    with (
        _short(head, body) as port,
        pytest.raises(forge.ForgeUnavailableError, match="did not answer"),
        forge.bounded(),
        opener.open(f"http://127.0.0.1:{port}/repos/a/b", timeout=forge.TIMEOUT) as response,
    ):
        try:
            forge.json_answer(response)
        except http.client.HTTPException:  # as `forge.request` maps it
            raise forge.ForgeUnavailableError("the forge did not answer") from None


class _ToLocal:
    """The forge's opener, sent to a server on this machine over plain HTTP: the request
    keeps its path and headers, so `forge.request` runs as it is."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.opener = urllib.request.build_opener(forge._SameHostOnly, _PlainHandler)

    def open(self, request: urllib.request.Request, timeout: float) -> Any:
        path = request.full_url.removeprefix(f"https://{forge.API_HOST}")
        local = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", headers=dict(request.header_items())
        )
        return self.opener.open(local, timeout=timeout)


@pytest.mark.parametrize("reader", ["send_json", "send_raw", "github_app"])
@pytest.mark.parametrize("mode", ["headers", "length", "chunked"])
def test_every_forge_reader_is_cut_off_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch, reader: str, mode: str
) -> None:
    # Each way the hub reads the forge, the probe's JSON and raw reads and the GitHub App's,
    # ends at READ_SECONDS against a forge that sends a byte every 50 ms.
    from maity_hub import github_app

    monkeypatch.setattr(forge, "READ_SECONDS", 0.5)
    monkeypatch.setattr(forge, "_seen", {(_digest(TOKEN), "a/b"): (time.monotonic(), forge.PUBLIC)})
    with _trickling(mode) as port:
        monkeypatch.setattr(forge, "_opener", _ToLocal(port))
        started = time.monotonic()
        with pytest.raises(forge.ForgeUnavailableError, match="did not answer"):
            if reader == "send_json":
                READER._send("/repos/a/b/commits/x")
            elif reader == "send_raw":
                READER._send("/repos/a/b/contents/x", raw_cap=1_000_000)
            else:
                github_app._call("/app/installations", "x", forge.source_of("x"))
        assert time.monotonic() - started < 2.0


def test_a_declared_length_over_the_cap_is_refused_before_the_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(forge, "ANSWER_CAP", 64)
    opener = urllib.request.build_opener(_PlainHandler)
    head = b"HTTP/1.1 200 OK\r\nContent-Length: 65\r\n\r\n"
    with (
        _short(head, b"") as port,
        pytest.raises(forge.ForgeUnavailableError, match="over the size"),
        forge.bounded(),
        opener.open(f"http://127.0.0.1:{port}/repos/a/b", timeout=forge.TIMEOUT) as response,
    ):
        forge.json_answer(response)


def test_the_forge_opener_registers_its_connections() -> None:
    # `bounded` can only shut what `_opener` tells it of: its HTTPS connections register.
    every: list[Any] = getattr(forge._opener, "handlers", [])
    handlers = [h for h in every if isinstance(h, urllib.request.HTTPSHandler)]
    assert [type(h) for h in handlers] == [forge._BoundedHTTPS]


def test_the_app_reads_are_bounded_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from maity_hub import github_app

    monkeypatch.setattr(forge, "ANSWER_CAP", 64)
    monkeypatch.setattr(
        forge,
        "_opener",
        type("O", (), {"open": lambda _s, r, timeout: io.BytesIO(b'"' + b"x" * 100 + b'"')})(),
    )
    with pytest.raises(forge.ForgeUnavailableError, match="over the size"):
        github_app._call("/app", "x", forge.source_of("x"))
