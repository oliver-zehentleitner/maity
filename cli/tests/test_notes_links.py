"""`maity note` and `maity link` (§6.16, §6.13) against the fake hub."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli
from maity import session as session_module
from maity.commands import notes as notes_module

BASE = "/api/v1/projects/oliver/maity/tasks/tsk-0004"
NOTE: dict[str, Any] = {"id": "nte-0031", "task_id": "tsk-0004", "body": "the CLI needs it too",
        "author": {"member_id": "agt-c", "handle": "agent-c", "kind": "agent"},
        "mentions": [], "state": "open", "resolution": None,
        "created_at": "2026-10-22T14:30:00Z"}  # fmt: skip


def test_note_add_posts_the_body(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", f"{BASE}/notes")] = lambda s: (201, NOTE)
    assert cli.main(["note", "add", "tsk-0004", "the CLI needs it too"]) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"body": "the CLI needs it too"}
    assert "note nte-0031 on tsk-0004" in capsys.readouterr().out


def test_note_list_asks_for_open_notes_by_default_and_shows_them_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    hostile = {**NOTE, "body": "line one\n\x1b]52;c;aGk=\x07line two"}
    fake.routes[("GET", f"{BASE}/notes")] = lambda s: (200, {"items": [hostile]})
    assert cli.main(["note", "list", "tsk-0004"]) == session_module.EXIT_OK
    assert fake.signed()[-1].query == "limit=200&state=open"
    out = capsys.readouterr().out
    assert "nte-0031  open  agent-c" in out and "    line one" in out
    assert "\x1b" not in out  # a note's text is shown, never executed by the terminal


def test_a_command_that_prints_others_text_says_once_what_it_is(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """tsk-ax5wn8f3mjfs item 3: the data note on stderr, once, after the command succeeded;
    a command that prints no one else's text (note add) says nothing of it."""
    fake.routes[("GET", f"{BASE}/notes")] = lambda s: (200, {"items": [NOTE]})
    assert cli.main(["note", "list", "tsk-0004"]) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert err.count(cli.OTHERS_TEXT_NOTE) == 1
    fake.routes[("POST", f"{BASE}/notes")] = lambda s: (201, NOTE)
    assert cli.main(["note", "add", "tsk-0004", "x"]) == session_module.EXIT_OK
    assert cli.OTHERS_TEXT_NOTE not in capsys.readouterr().err
    fake.routes[("GET", f"{BASE}/notes")] = lambda s: (404, {"error": {"code": "not_found"}})
    assert cli.main(["note", "list", "tsk-0004"]) != session_module.EXIT_OK
    assert cli.OTHERS_TEXT_NOTE not in capsys.readouterr().err


def test_note_list_all(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("GET", f"{BASE}/notes")] = lambda s: (200, {"items": []})
    assert cli.main(["note", "list", "tsk-0004", "--all"]) == session_module.EXIT_OK
    assert "state=all" in fake.signed()[-1].query


def test_note_list_follows_every_page(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    second = {**NOTE, "id": "nte-0032"}

    def page(seen: fakehub.Seen) -> tuple[Any, ...]:
        if "cursor=c2" in seen.query:
            return 200, {"items": [second], "next_cursor": None}
        return 200, {"items": [NOTE], "next_cursor": "c2"}

    fake.routes[("GET", f"{BASE}/notes")] = page
    assert cli.main(["note", "list", "tsk-0004", "--json"]) == session_module.EXIT_OK
    assert [n["id"] for n in json.loads(capsys.readouterr().out)] == ["nte-0031", "nte-0032"]
    assert "limit=200" in fake.signed()[-1].query


def test_state_and_all_cannot_be_given_together(joined: Path) -> None:
    with pytest.raises(SystemExit) as exited:
        cli.main(["note", "list", "tsk-0004", "--all", "--state", "dismissed"])
    assert exited.value.code == session_module.EXIT_USAGE


@pytest.mark.parametrize("flag, state", [("--incorporated", "incorporated"),
                                          ("--dismissed", "dismissed")])  # fmt: skip
def test_note_resolve(joined: Path, fake: fakehub.FakeHub, flag: str, state: str) -> None:
    fake.routes[("POST", f"{BASE}/notes/nte-0031/resolve")] = lambda s: (200, NOTE)
    args = ["note", "resolve", "tsk-0004", "nte-0031", flag, "--reason", "in the body now"]
    assert cli.main(args) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"state": state, "reason": "in the body now"}


def test_note_resolve_needs_a_state(joined: Path) -> None:
    with pytest.raises(SystemExit) as exited:  # argparse: one of the two is required
        cli.main(["note", "resolve", "tsk-0004", "nte-0031"])
    assert exited.value.code == session_module.EXIT_USAGE


@pytest.mark.parametrize(
    "url, kind",
    [
        ("https://github.com/o/r/issues/41", "issue"),
        ("https://github.com/o/r/pull/7/", "pr"),
        ("https://github.com/o/r/commit/" + "a" * 40, "url"),  # a commit is a plain link
        ("https://github.com/o/r/issues/41?x=1", "url"),  # not the forge's shape: plain
        ("https://github.com/o/r/issues/\u0664\u0661", "url"),  # ASCII digits only
        ("https://github.com/o/r/issues/41\n", "url"),
        ("https://keepthewhy.com/linting/", "url"),
    ],
)
def test_link_kind_follows_the_forge_shapes(url: str, kind: str) -> None:
    assert notes_module.link_kind(url) == kind


GITLAB = "https://gitlab.example"
MR = "-/merge_requests/9"


@pytest.mark.parametrize(
    "url",
    [
        f"{GITLAB}/group/proj/{MR}",  # 2 segments: a namespace and the project
        f"{GITLAB}/group/sub/proj/{MR}",  # 3
        f"{GITLAB}/{'/'.join(f's{n}' for n in range(21))}/proj/{MR}",  # 22: GitLab's limit
        f"{GITLAB}/group/proj/{MR}/",  # one trailing slash
        f"{GITLAB}/Group/Sub-Group/My.Proj_2/{MR}",  # the path's case and characters
        f"https://GitLab.Example/group/proj/{MR}",  # a host in upper case
        f"https://git.corp.example/group/proj/{MR}",  # any host: the hub decides which is GitLab
        f"{GITLAB}/group/proj.gitlab/{MR}",  # `.git` only at a segment's end counts
    ],
)
def test_a_gitlab_merge_request_url_is_a_pr_link(url: str) -> None:
    assert notes_module.link_kind(url) == "pr"


@pytest.mark.parametrize(
    "url",
    [
        f"{GITLAB}/proj/{MR}",  # 1 segment: no namespace
        f"{GITLAB}/{'/'.join(f's{n}' for n in range(22))}/proj/{MR}",  # 23 segments
        f"{GITLAB}/group/proj/-/merge_requests/nine",  # an iid is a number
        f"{GITLAB}/group/proj/-/merge_requests/0",  # 1 to 2147483647, as the hub takes it
        f"{GITLAB}/group/proj/-/merge_requests/09",
        f"{GITLAB}/group/proj/-/merge_requests/2147483648",
        f"{GITLAB}/group/proj/-/merge_requests/{'9' * 5000}",  # no ValueError from int()
        f"https://localhost/group/proj/{MR}",  # a host as §6.1 takes one
        f"https://10.0.0.1/group/proj/{MR}",
        f"https://.../group/proj/{MR}",
        f"{GITLAB}/group/proj/-/merge_requests/",
        f"{GITLAB}/group/proj/-/merge_requests/9//",  # one trailing slash only
        f"{GITLAB}/group/proj/-/merge_requests/\u0669",  # ASCII digits only
        f"{GITLAB}/group/proj/-/merge_requests/9?tab=diffs",
        f"{GITLAB}/group/proj/-/merge_requests/9#note_1",
        f"{GITLAB}/group/proj/-/merge_requests/9\n",
        f"{GITLAB}/group/proj/-/Merge_Requests/9",  # GitLab's route is lower case
        f"{GITLAB}/group/proj/merge_requests/9",  # without the `-` segment
        f"{GITLAB}/group/proj/-/merge_requests/9/diffs",  # a page of it
        f"{GITLAB}/group/proj.git/{MR}",  # the clone suffix: no stored path ends in it
        f"{GITLAB}/group/proj.GIT/{MR}",
        f"{GITLAB}/group/proj.atom/{MR}",
        f"{GITLAB}/group/-/proj/{MR}",  # a `-` segment inside the path
        f"{GITLAB}/group/../proj/{MR}",
        f"{GITLAB}/group//proj/{MR}",  # an empty segment
        f"{GITLAB}/gr%6Fup/proj/{MR}",  # percent-encoding
        f"{GITLAB}:8443/group/proj/{MR}",  # a port
        f"https://user@gitlab.example/group/proj/{MR}",  # user info
        f"http://gitlab.example/group/proj/{MR}",  # https only
        f"HTTPS://gitlab.example/group/proj/{MR}",  # the scheme as GitHub's shape takes it
        f"{GITLAB}/group/proj/-/issues/3",  # a GitLab issue: not_a_forge_url as `issue`
        f"{GITLAB}/group/proj/-/work_items/3",
        f"{GITLAB}/group/proj/-/commit/{'a' * 40}",  # a commit, as on GitHub: a plain link
        f"{GITLAB}/group/proj",
    ],
)
def test_other_gitlab_urls_are_plain_links(url: str) -> None:
    assert notes_module.link_kind(url) == "url"


def test_link_add_sends_a_gitlab_merge_request_as_a_pr_link(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (201, {"id": "lnk-0011"})
    url = f"{GITLAB}/group/sub/proj/{MR}"
    assert cli.main(["link", "add", "tsk-0004", url]) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"kind": "pr", "forge_url": url}  # as typed: the hub parses
    assert "linked pr lnk-0011 to tsk-0004" in capsys.readouterr().out


def test_link_add_sends_a_gitlab_issue_as_a_plain_link(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (201, {"id": "lnk-0012"})
    url = f"{GITLAB}/group/proj/-/issues/3"
    assert cli.main(["link", "add", "tsk-0004", url]) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"kind": "url", "url": url}


def test_a_merge_request_the_hub_refuses_names_the_field_and_plain_still_links_it(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """A GitLab host the hub does not take as the project's forge: its refusal is said, and
    `--plain` links the URL as it did before."""
    refusal = {"code": "invalid", "message": "invalid request",
               "details": {"fields": {"forge_url": "not_a_forge_url"}}}  # fmt: skip
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (400, {"error": refusal})
    url = f"{GITLAB}/group/proj/{MR}"
    assert cli.main(["link", "add", "tsk-0004", url]) != session_module.EXIT_OK
    err = capsys.readouterr().err
    assert "forge_url" in err and "not_a_forge_url" in err
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (201, {"id": "lnk-0013"})
    assert cli.main(["link", "add", "tsk-0004", url, "--plain"]) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"kind": "url", "url": url}


def test_link_add_sends_a_forge_link_as_forge_url_only(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (201, {"id": "lnk-0007"})
    url = "https://github.com/oliver-zehentleitner/maity/issues/41"
    assert cli.main(["link", "add", "tsk-0004", url]) == session_module.EXIT_OK
    assert fake.signed()[-1].json() == {"kind": "issue", "forge_url": url}


def test_link_add_plain_with_a_label(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", f"{BASE}/links")] = lambda s: (201, {"id": "lnk-0008"})
    url = "https://github.com/o/r/issues/41"
    assert cli.main(["link", "add", "tsk-0004", url, "--plain", "--label", "upstream"]) == 0
    assert fake.signed()[-1].json() == {"kind": "url", "url": url, "label": "upstream"}


def test_a_label_on_a_forge_link_is_a_usage_error(joined: Path, fake: fakehub.FakeHub) -> None:
    before = len(fake.seen)
    args = ["link", "add", "tsk-0004", "https://github.com/o/r/pull/7", "--label", "x"]
    assert cli.main(args) == session_module.EXIT_USAGE and len(fake.seen) == before


def test_link_list_shows_what_the_hub_observed(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    links = [
        {"id": "lnk-0007", "kind": "issue", "forge_url": "https://github.com/o/r/issues/41",
         "observed": {"found": True, "title": "Board: links", "state": "open"}},
        {"id": "lnk-0009", "kind": "pr", "forge_url": "https://github.com/o/r/pull/7",
         "observed": None},
        {"id": "lnk-0008", "kind": "url", "url": "https://keepthewhy.com/", "label": "docs"},
        {"id": "lnk-0010", "kind": "issue", "forge_url": "https://github.com/o/r/issues/7",
         "observed": {"found": False, "reason": "kind_mismatch"}},
    ]  # fmt: skip
    fake.routes[("GET", BASE)] = lambda s: (200, {"id": "tsk-0004", "links": links})
    assert cli.main(["link", "list", "tsk-0004"]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert "lnk-0007  issue  https://github.com/o/r/issues/41  (open: Board: links)" in out
    assert "lnk-0009  pr  https://github.com/o/r/pull/7  (not observed)" in out
    assert "lnk-0008  url  docs  https://keepthewhy.com/" in out
    assert "lnk-0010  issue  https://github.com/o/r/issues/7  (is a pull request:" in out
    assert cli.main(["link", "list", "tsk-0004", "--json"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out) == links


def test_link_list_shows_the_hubs_text_cleaned(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    # Every field of a link is the hub's or a forge's text: an escape in any of them is shown,
    # never sent to the terminal, and a line break cannot start a line of its own.
    esc = chr(0x1B)
    links = [
        {"id": f"lnk-1{esc}[2J", "kind": "issue", "forge_url": f"https://f/{esc}]0;t",
         "observed": {"found": True, "title": f"a\nNext: {esc}[31m", "state": "open"}},
        {"id": "lnk-2", "kind": "url", "url": f"https://u/{esc}c", "label": f"l{esc}[1m"},
    ]  # fmt: skip
    fake.routes[("GET", BASE)] = lambda s: (200, {"id": "tsk-0004", "links": links})
    assert cli.main(["link", "list", "tsk-0004"]) == session_module.EXIT_OK
    out = capsys.readouterr().out
    assert esc not in out
    assert "lnk-1\\x1b[2J  issue  https://f/\\x1b]0;t  (open: a\\nNext: \\x1b[31m)" in out
    assert "lnk-2  url  l\\x1b[1m  https://u/\\x1bc" in out


def test_link_remove(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("DELETE", f"{BASE}/links/lnk-0007")] = lambda s: (200, {"id": "lnk-0007"})
    assert cli.main(["link", "remove", "tsk-0004", "lnk-0007"]) == session_module.EXIT_OK
    assert fake.signed()[-1].method == "DELETE"


def test_a_cursor_that_comes_back_stops_the_paging(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []

    def page(seen: fakehub.Seen) -> tuple[Any, ...]:
        calls.append(seen)
        return 200, {"items": [NOTE], "next_cursor": "same"}

    fake.routes[("GET", f"{BASE}/notes")] = page
    assert cli.main(["note", "list", "tsk-0004"]) not in (session_module.EXIT_OK,)
    assert len(calls) == 2  # the first page, then the cursor once; never a third round
    assert "same page cursor twice" in capsys.readouterr().err


def test_release_list_stops_on_a_cursor_that_comes_back(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []

    def page(seen: fakehub.Seen) -> tuple[Any, ...]:
        calls.append(seen)
        return 200, {"items": [], "next_cursor": "loop"}

    fake.routes[("GET", "/api/v1/projects/oliver/maity/tasks")] = page
    assert cli.main(["release", "list"]) != session_module.EXIT_OK
    assert len(calls) == 2 and "same page cursor twice" in capsys.readouterr().err


NOT_FOUND = (404, {"error": {"code": "not_found", "message": "no such card", "details": {}}})


def test_a_404_is_the_hubs_not_found(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", f"{BASE}/notes")] = lambda s: NOT_FOUND
    assert cli.main(["note", "add", "tsk-0004", "x"]) == session_module.EXIT_ERROR
    assert "not_found: no such card" in capsys.readouterr().err
    assert not [s for s in fake.seen if "openapi" in s.path]  # never asked what the hub has
