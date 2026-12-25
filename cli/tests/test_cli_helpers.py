"""The helpers the commands share (`maity.session`, `maity.commands.common`, `.report`): the
every-page read, the `more:` line, a card's linked pull requests, JSON input and project paths
(tsk-sgaz43qazfzx)."""

from __future__ import annotations

import io
import sys
from typing import Any

import pytest

from maity import gitfacts
from maity import session as session_module
from maity.commands import common as common_module
from maity.commands import report as report_module


class _Client:
    def __init__(self, pages: list[Any]) -> None:
        self.pages = pages
        self.queries: list[list[tuple[str, str]]] = []

    def call(self, method: str, path: str, *, query: list[tuple[str, str]]) -> Any:
        assert method == "GET" and path == "/p"
        self.queries.append(query)
        return self.pages[len(self.queries) - 1]


class _Session:
    def __init__(self, pages: list[Any]) -> None:
        self.client = _Client(pages)


def test_all_pages_follows_the_cursor_keeps_objects_and_adds_the_limit_last() -> None:
    session = _Session([{"items": [{"a": 1}, 7], "next_cursor": "c2"}, {"items": [{"a": 2}]}])
    items = session_module._all_pages(session, "/p", [("state", "open")], limit=200)  # type: ignore[arg-type]
    assert items == [{"a": 1}, {"a": 2}]
    assert session.client.queries == [
        [("state", "open"), ("limit", "200")],
        [("state", "open"), ("limit", "200"), ("cursor", "c2")],
    ]


def test_all_pages_without_a_limit_sends_none_and_a_bad_page_is_empty() -> None:
    session = _Session(["not an object"])
    assert session_module._all_pages(session, "/p", []) == []  # type: ignore[arg-type]
    assert session.client.queries == [[]]


def test_all_pages_stops_on_a_cursor_that_comes_back() -> None:
    session = _Session([{"next_cursor": "x"}, {"next_cursor": "x"}])
    with pytest.raises(session_module.CommandError, match="same page cursor twice"):
        session_module._all_pages(session, "/p", [])  # type: ignore[arg-type]


def test_more_line_quotes_the_command_and_ends_with_the_cursor() -> None:
    assert common_module._more_line(["maity", "ticker", "--area", "a b"], "c1") == (
        "more: maity ticker --area 'a b' --cursor c1"
    )


def test_linked_prs_keeps_pr_links_with_a_pull_request_url_only() -> None:
    card = {
        "links": [
            {"kind": "pr", "forge_url": "https://github.com/O/R/pull/7", "number": 7},
            {"kind": "pr", "forge_url": "https://github.com/o/r/pull/8"},
            {"kind": "pr", "forge_url": "https://github.com/o/r/issues/9"},
            {"kind": "issue", "forge_url": "https://github.com/o/r/pull/10"},
            "junk",
        ]
    }
    assert report_module._linked_prs(card) == {
        ("github", "github.com", "o/r", 7),
        ("github", "github.com", "o/r", 8),
    }
    assert (
        report_module._linked_prs({"links": None}) == set()
        and report_module._linked_prs(None) == set()
    )


def test_path_in_names_a_project_by_its_full_name() -> None:
    assert session_module.Session.path_in("o/p", "tasks", "t 1") == "/projects/o/p/tasks/t%201"


def test_json_file_checks_the_object_and_the_one_stdin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    review = tmp_path / "r.json"
    review.write_text("[1]", encoding="utf-8")
    with pytest.raises(session_module.UsageError, match="--file: the body is one JSON object"):
        common_module._json_file(str(review), "--file")
    assert common_module._json_file(str(review), "--file", object_only=False) == [1]
    review.write_text("{oops", encoding="utf-8")
    with pytest.raises(
        session_module.UsageError,
        match=(
            r"--file: not JSON: Expecting property name enclosed in double quotes: "
            r"line 1 column 2"
        ),
    ):
        common_module._json_file(str(review), "--file")
    monkeypatch.setattr("sys.stdin", io.StringIO('{"a": 1}'))
    assert common_module._json_file("-", "--file") == {"a": 1}
    with pytest.raises(session_module.UsageError, match="cannot both come from stdin"):
        common_module._json_file("-", "--review-file", stdin_used=True)


def test_json_file_maps_a_decoder_value_error_that_is_not_json_decode_error(
    tmp_path: Any,
) -> None:
    """json.loads raises a plain ValueError when a number exceeds the integer conversion
    limit, not JSONDecodeError; that must still become a usage error, as the review-file
    reader already did."""
    limit = sys.get_int_max_str_digits()
    if not limit:
        pytest.skip("this interpreter has no integer conversion limit")
    path = tmp_path / "r.json"
    path.write_text("1" * (limit + 100), encoding="utf-8")
    with pytest.raises(
        session_module.UsageError, match="--review-file: not JSON: Exceeds the limit"
    ):
        common_module._json_file(str(path), "--review-file", object_only=False)


def _facts(
    url: str, number: int = 1, title: str = "", body: str = "", branch: str = "work"
) -> gitfacts.Facts:
    head = "a" * 40
    return gitfacts.Facts(
        head=head,
        branch=branch,
        remote="origin",
        remote_branch=branch,
        remote_head=head,
        dirty=False,
        pr=gitfacts.PullRequest(
            number=number, head=head, state="open", url=url, title=title, body=body
        ),
    )


def test_belongs_falls_back_to_the_last_report_before_the_card_id() -> None:
    """A last report that names this pull request is enough, even when no link matches and
    the card id is not in the title, body or branch."""
    card = {
        "links": [{"kind": "pr", "forge_url": "https://github.com/o/r/issues/9", "number": 9}],
        "report": {"pr": {"url": "https://github.com/o/r/pull/7", "number": 7}},
    }
    facts = _facts(url="https://github.com/o/r/pull/7", number=7, title="unrelated", branch="other")
    assert report_module._belongs(card, facts, "tsk-0004") is True


def test_belongs_still_treats_two_unrecognised_report_urls_as_the_same() -> None:
    card = {"report": {"pr": {"url": "https://example.com/not-a-pr", "number": 1}}}
    facts = _facts(url="https://example.org/also-not", number=2, title="", branch="work")
    assert report_module._belongs(card, facts, "tsk-0004") is True


def test_belongs_does_not_treat_two_unrecognised_link_urls_as_the_same() -> None:
    card = {"links": [{"kind": "pr", "forge_url": "https://example.com/not-a-pr"}]}
    facts = _facts(url="https://example.org/also-not", number=1, title="", branch="work")
    assert report_module._belongs(card, facts, "tsk-0004") is False
