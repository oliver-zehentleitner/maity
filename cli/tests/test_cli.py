from __future__ import annotations

import argparse
import http.client
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import fakehub
import pytest
from conftest import assert_private, fake_gh, fake_maity, git, posix

from maity import cli, clonecheck, hub, pointer, proc, redact, state
from maity import parser as parser_module
from maity import session as session_module
from maity.commands import join as join_module
from maity.commands import work as work_module

COMMANDS = ("join", "resume", "wait", "report", "ask", "api", "help")


def parse(*argv: str) -> argparse.Namespace:
    return parser_module.build_parser().parse_args(list(argv))


def output(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


# --- parsing and help ---------------------------------------------------------------------


def test_every_command_has_help(capsys: pytest.CaptureFixture[str]) -> None:
    for command in COMMANDS:
        with pytest.raises(SystemExit) as exit_info:
            cli.main([command, "--help"])
        assert exit_info.value.code == 0
        assert command in capsys.readouterr().out


def test_help_states_the_output_discipline(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "never a credential" in out
    assert "6 wait superseded" in out


def test_join_requires_a_code() -> None:
    assert cli.main(["join", "https://hub.example/join/abc"]) == session_module.EXIT_USAGE


def test_wait_timeout_defaults_to_the_hint() -> None:
    assert parse("wait", "--timeout", "30").timeout == 30
    assert parse("wait").timeout is None


def test_ask_collects_options_and_tried() -> None:
    args = parse(
        "ask", "Tag 0.1.0?", "--to", "human", "--class", "consent", "--option", "yes",
        "--option", "no", "--tried", "checked the release list",
    )  # fmt: skip
    assert args.option == ["yes", "no"]
    assert args.request_class == "consent"
    assert args.priority == "normal"
    assert args.tried == "checked the release list"


def test_ask_waits_only_when_told() -> None:
    """Jour fixe 2026-11-02 (r4): `ask --task` leaves the card as it is; `--wait` blocks it."""
    base = ("ask", "Which?", "--to", "human", "--class", "decision", "--task", "tsk-0004")
    told = work_module._ask_body(parse(*base, "--wait"))
    assert (told["task_id"], told["while_open"]) == ("tsk-0004", "wait")
    assert "while_open" not in work_module._ask_body(
        parse(*base)
    )  # the hub's default for the class


def test_ask_rejects_unknown_class() -> None:
    with pytest.raises(SystemExit):
        parse("ask", "x", "--to", "human", "--class", "order")


def test_api_uppercases_the_method() -> None:
    assert parse("api", "post", "/projects/oliver/maity/tasks").method == "POST"


@pytest.mark.parametrize(
    ("url", "base"),
    [
        ("https://maity.team/join/abc?x=1", "https://maity.team"),
        ("https://hub.example:8443/", "https://hub.example:8443"),
        ("http://localhost:8000/join/abc", "http://localhost:8000"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
    ],
)
def test_hub_base(url: str, base: str) -> None:
    assert hub.hub_base(url) == base


@pytest.mark.parametrize(
    "url",
    [
        "http://hub.example", "ftp://hub.example", "hub.example", "https://u:p@hub.example",
        "https://[x", "https://hub.example:abc", "https://hub.example:99999",
    ],
)  # fmt: skip
def test_hub_base_refuses(url: str) -> None:
    with pytest.raises(hub.HubError):
        hub.hub_base(url)


@pytest.mark.parametrize(
    ("url", "target"),
    [
        ("https://h/join/9fK2", "https://h/api/v1/join/9fK2"),
        ("https://h/api/v1/join/9fK2/", "https://h/api/v1/join/9fK2"),
        ("https://join.h.example/9fK2", "https://join.h.example/9fK2"),
        ("https://join.h.example/9fK2/?x=1#y", "https://join.h.example/9fK2"),
    ],
)
def test_join_target(url: str, target: str) -> None:
    assert hub.join_target(url) == target


@pytest.mark.parametrize(
    "url",
    [
        "https://h/",
        "https://h",
        "https://h/j/",
        "https://h/join/",
        "https://h/j/9fK2",  # the old alias, gone from the hub with the legacy routes (#613)
        "https://h/j/a/b",
        "https://h/x/a",
    ],
)
def test_join_target_refuses(url: str) -> None:
    with pytest.raises(hub.HubError):
        hub.join_target(url)


@pytest.mark.parametrize(
    ("given", "header", "kept"),
    [
        ("https://join.maity.team/t", "https://maity.team", "https://maity.team"),
        ("https://maity.team/join/t", "https://maity.team/", "https://maity.team"),
        ("https://maity.team/join/t", None, "https://maity.team"),
        ("https://join.maity.team/t", "https://join.maity.team", "https://join.maity.team"),
        ("http://127.0.0.1:8/join/t", "http://127.0.0.1:9", "http://127.0.0.1:9"),
        ("https://maity.team./join/t", "https://maity.team", "https://maity.team"),
        (
            "https://join.bücher.example/t",
            "https://xn--bcher-kva.example",
            "https://xn--bcher-kva.example",
        ),
    ],
)
def test_accept_hub(given: str, header: str | None, kept: str) -> None:
    assert hub.accept_hub(given, header) == kept


@pytest.mark.parametrize(
    ("given", "header"),
    [
        ("https://join.maity.team/t", "https://evil.example"),
        ("https://join.maity.team/t", "http://maity.team"),  # plain HTTP off loopback
        ("https://join.maity.team/t", "https://u:p@maity.team"),
        ("https://join.maity.team/t", "https://team"),  # a parent without a dot
        ("https://a.join.maity.team/t", "https://maity.team"),  # grandparent
        ("https://maity.team/join/t", "https://join.maity.team"),  # a child, not a parent
        ("https://maity.team/join/t", "https://maity.team.evil.example"),
        ("https://maity.team/join/t", "not a url"),
        ("http://127.0.0.1:8/join/t", "https://0.0.1"),  # an address has no parent
        ("https://10.0.0.200/join/t", "https://0.0.200"),
        ("https://maity.team/join/t", "https://[x"),
        ("https://maity.team/join/t", "https://maity.team:abc"),
        ("https://maity.team/join/t", "https://maity.team.."),
        ("https://x\u3002join.maity.team/t", "https://maity.team"),  # 。 splits labels too
    ],
)
def test_accept_hub_refuses(given: str, header: str) -> None:
    with pytest.raises(hub.HubError, match="nothing was stored"):
        hub.accept_hub(given, header)


# --- join ---------------------------------------------------------------------------------


def test_join_stores_the_credential_and_never_prints_it(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--model", "m-1",
         "--pointer"]
    )  # fmt: skip
    out = output(capsys)
    assert code == session_module.EXIT_OK, out
    assert fakehub.SECRET not in out
    assert fakehub.CODE not in out
    directory = state.resolve_state_dir()
    assert state.credential_path(directory).read_bytes() == fakehub.CREDENTIAL.encode()
    data = state.load_state(directory)
    assert data["project"] == "maity" and data["member_id"] == "agt-b"
    assert data["session_id"] == "ses-b-0004" and data["cursor"] == 4231
    assert data["wait_timeout"] == 120 and data["model"] == "m-1"
    resume = fake.signed()[0]
    assert resume.path == "/api/v1/me/resume"
    assert resume.json()["model"] == "m-1"
    assert "idempotency-key" not in resume.headers
    assert pointer.BEGIN in (clone / "AGENTS.md").read_text()


def test_join_on_a_join_host_posts_to_the_same_url(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["join", f"{fake.url}/{fakehub.TOKEN}", "--code", fakehub.CODE])
    assert code == session_module.EXIT_OK, output(capsys)
    assert [s.path for s in fake.seen if s.method == "POST"][0] == f"/{fakehub.TOKEN}"
    assert state.load_state(state.resolve_state_dir())["hub"] == fake.url


@pytest.mark.parametrize(
    "header", ["https://evil.example", "http://127.0.0.1.evil.example", "ftp://127.0.0.1"]
)
def test_join_refuses_a_hub_url_off_the_join_host_and_keeps_nothing(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], header: str
) -> None:
    fake.hub_header = header
    code = cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE])
    assert code == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "nothing was stored" in err and fakehub.SECRET not in err
    directory = state.resolve_state_dir()
    assert not state.has_credential(directory)
    assert state.load_state(directory) == {}
    assert (
        not (clone / "AGENTS.md").exists() or pointer.BEGIN not in (clone / "AGENTS.md").read_text()
    )
    assert fake.signed() == []


def test_join_with_a_wrong_code_writes_nothing(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", "WRONG"]) == 1
    err = capsys.readouterr().err
    assert "code_invalid" in err and "maity-error:" not in err  # a person reads no extra line


def test_the_error_line_comes_only_on_request_and_from_the_code_fields(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nonce = "ab" * 16
    monkeypatch.setenv("MAITY_ERROR_LINE", nonce)
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    fake.join_error = (403, "forbidden", {"reason": "member_join_limit", "field": "agent"})
    assert cli.main(["join", url, "--code", fakehub.CODE]) == 1
    last = capsys.readouterr().err.splitlines()[-1]
    assert last == f"maity-error {nonce}: forbidden member_join_limit"
    # A null code: the line still comes last, and says `-`; the forged one is message text.
    fake.join_error = (409, None, {}, f"x\nmaity-error {nonce}: dummysecret")
    assert cli.main(["join", url, "--code", fakehub.CODE]) == 1
    assert capsys.readouterr().err.splitlines()[-1] == f"maity-error {nonce}: -"
    # A code that is no string (a proxy's answer): the message and exit 1, no traceback.
    fake.join_error = (409, 409, {}, "m")
    assert cli.main(["join", url, "--code", fakehub.CODE]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert lines[-2:] == ["maity: join: 409: m", f"maity-error {nonce}: -"]
    unhashables: list[Any] = [[], {}]  # a dict lookup on such a code raised TypeError (4hv7)
    for unhashable in unhashables:
        fake.join_error = (409, unhashable, {}, "m")
        assert cli.main(["join", url, "--code", fakehub.CODE]) == 1
        assert capsys.readouterr().err.splitlines()[-1] == f"maity-error {nonce}: -"
    # A usage error exits through argparse: the line still comes last.
    with pytest.raises(SystemExit):
        cli.main(["join", url, "--no-such-option"])
    assert capsys.readouterr().err.splitlines()[-1] == f"maity-error {nonce}: -"
    # Not a nonce: no line at all, as for a person.
    monkeypatch.setenv("MAITY_ERROR_LINE", "1")
    fake.join_error = (409, "instance_quota", {})
    assert cli.main(["join", url, "--code", fakehub.CODE]) == 1
    assert "maity-error" not in capsys.readouterr().err.splitlines()[-1]
    err = hub.HubError("join: x: reason: dummysecret", code="Bad Code")
    assert hub.error_code(err) is None
    assert hub.error_code(hub.HubError("x", code="instance_quota\n", status=409)) is None
    # `network` is the `unreached` flag, for a hub not reached and an answer that broke off
    # alike; a message's wording decides nothing (tsk-b6083ktng3dw).
    assert hub.error_code(hub.unreached("https://h", ConnectionRefusedError("down"))) == "network"
    assert hub.error_code(hub.unreached("https://h", http.client.IncompleteRead(b"{"))) == "network"
    assert hub.error_code(hub.HubError("cannot reach https://h: down")) is None
    assert hub.error_code(hub.HubError("not a hub URL: x")) is None


@pytest.mark.parametrize(
    ("body", "code", "shown"),
    [
        (b'{"error": {"code": "conflict", "message": "m"}}', "conflict", "x: conflict: m"),
        (b'{"error": {"code": 409, "message": "m"}}', None, "x: 409: m"),
        (b'{"error": {"code": [], "message": "m"}}', None, "x: error: m"),
        (b'{"error": {"code": {"a": 1}, "message": "m"}}', None, "x: {'a': 1}: m"),
        (b'{"error": {"code": true, "message": "m"}}', None, "x: True: m"),
        (b'{"error": "a proxy\'s text"}', None, "x: error: 502 Bad Gateway"),
        (b'["not", "an", "envelope"]', None, "x: error: 502 Bad Gateway"),
    ],
)
def test_a_hub_answer_becomes_a_hub_error_with_a_string_code_or_none(
    body: bytes, code: str | None, shown: str
) -> None:
    """The one boundary (#1565 R1): whatever JSON a proxy sends, `HubError.code` is a string
    or None, so no reader (a comparison, a dict lookup, `fullmatch`) can raise."""
    import email.message
    import io
    import urllib.error

    headers = email.message.Message()
    raw = urllib.error.HTTPError("https://h/x", 502, "Bad Gateway", headers, io.BytesIO(body))
    err = hub._error_from(raw, "x")
    assert err.code == code and str(err) == shown and err.status == 502


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b'{"error": "a proxy\'s text"}', "conflict"),  # no error object: the header's code
        (b'{"error": {"code": [], "message": "m"}}', None),  # the body's code wins, is none
    ],
)
def test_a_maity_error_header_names_the_code_only_when_the_body_has_no_code_field(
    body: bytes, code: str | None
) -> None:
    """The header fallback (#1565 R2, 4hv7): an answer without an error object keeps the code
    the `Maity-Error` header names; a body `code` that is no string is still no code."""
    import email.message
    import io
    import urllib.error

    headers = email.message.Message()
    headers["Maity-Error"] = "conflict"
    raw = urllib.error.HTTPError("https://h/x", 409, "Conflict", headers, io.BytesIO(body))
    err = hub._error_from(raw, "x")
    assert err.code == code and hub.error_code(err) == code


def test_a_maintenance_refusal_ends_with_the_error_line(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nonce = "cd" * 16
    monkeypatch.setenv("MAITY_ERROR_LINE", nonce)
    fake.join_error = (503, "maintenance", {"until": "2026-11-09T13:30:00Z"})
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) != 0
    err = capsys.readouterr().err.splitlines()
    assert err[-2].startswith("maity: Maintenance until 2026-11-09 13:30")
    assert err[-1] == f"maity-error {nonce}: maintenance"


def test_join_refuses_when_already_joined(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", "C"])
        == session_module.EXIT_ERROR
    )
    out = output(capsys)
    assert "this clone (its worktrees share it) already holds" in out
    assert (
        fakehub.SECRET not in out
        and "MAITY_STATE_DIR" in out
        and "the join code still works" in out
    )
    assert "maity resume" not in out
    assert "<agent-handle>-<name>" in out and "after its session was revoked, delete" in out
    assert not fake.seen


def test_join_refusal_line_for_another_instance_doubles_every_single_quote_on_windows(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The line for another instance in a state home whose path holds a space, an ASCII
    apostrophe and each typographic single quote, built as on Windows: the join itself runs
    on this system, only the line is made with Windows' rule (tsk-hpk1yat6apze)."""
    name = "O'Brien ‘a’ ‚b‛"
    doubled = "O''Brien ‘‘a’’ ‚‚b‛‛"
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / name))
    real = state.state_dir_example

    def as_windows(*names: str) -> str:
        with monkeypatch.context() as patch:
            patch.setattr(sys, "platform", "win32")
            return real(*names)

    monkeypatch.setattr(state, "state_dir_example", as_windows)
    argv = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", "C"]
    assert cli.main(argv) == session_module.EXIT_ERROR
    line = tmp_path.resolve() / doubled / "maity" / "<agent-handle>-<name>"
    assert f"(`$env:MAITY_STATE_DIR = '{line}'`); " in output(capsys)
    assert not fake.seen


def test_join_refuses_plain_http(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        cli.main(["join", "http://hub.example/join/abc", "--code", "C"])
        == session_module.EXIT_ERROR
    )
    assert "TLS" in capsys.readouterr().err


def test_join_without_pointer(clone: Path, fake: fakehub.FakeHub) -> None:
    args = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-pointer"]
    assert cli.main(args) == session_module.EXIT_OK
    assert not (clone / "AGENTS.md").exists()


# --- resume, wait -------------------------------------------------------------------------


@pytest.mark.parametrize("command", [["resume"], ["wait"], ["api", "GET", "/me"]])
def test_commands_need_a_joined_clone(
    clone: Path, command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(command) == session_module.EXIT_ERROR
    assert "maity join" in capsys.readouterr().err


def test_resume_sends_the_cursor_and_prints_the_packet(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    data = state.load_state(joined)
    state.save_state(joined, {**data, "cursor": 17, "harness": "pi"})
    assert cli.main(["resume", "--json"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out)["session"]["id"] == "ses-b-0004"
    body = fake.signed()[-1].json()
    assert body["cursor"] == 17 and body["harness"] == "pi"
    assert body["client"].startswith("maity-cli/")


def test_wait_one_prints_the_first_event_and_advances_the_cursor(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.events = [{"seq": 5, "kind": "message"}, {"seq": 9, "kind": "task_claimed"}]
    assert cli.main(["wait", "--timeout", "5", "--one"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out)["seq"] == 5
    assert state.load_state(joined)["cursor"] == 5
    assert cli.main(["wait", "--timeout", "5", "--one"]) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out)["seq"] == 9
    query = fake.signed()[-1].query
    assert "after=5" in query and "wait=" in query


def test_wait_times_out_with_exit_3(joined: Path, fake: fakehub.FakeHub) -> None:
    assert cli.main(["wait", "--timeout", "1"]) == session_module.EXIT_TIMEOUT


def test_wait_ends_on_time_when_the_hub_stops_answering(
    joined: Path, fake: fakehub.FakeHub
) -> None:
    release = threading.Event()

    def hang(seen: fakehub.Seen) -> tuple[int, Any]:
        release.wait(30)
        return 200, {"items": [], "cursor": 0}

    fake.routes[("GET", "/api/v1/projects/oliver/maity/events")] = hang
    started = time.monotonic()
    try:
        assert cli.main(["wait", "--timeout", "3"]) == session_module.EXIT_TIMEOUT
    finally:
        release.set()
    assert time.monotonic() - started < 4


def test_wait_exits_6_when_superseded(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", "/api/v1/projects/oliver/maity/events")] = lambda s: (
        200,
        {"items": [], "cursor": 0, "superseded": True},
    )
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_SUPERSEDED
    assert "took over" in capsys.readouterr().err


def test_a_clock_skew_is_corrected_once(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.skew_once = True
    assert cli.main(["resume"]) == session_module.EXIT_OK
    first, second = fake.signed()
    assert int(second.headers["maity-timestamp"]) > int(first.headers["maity-timestamp"]) + 10**9


def test_a_clock_skew_is_not_retried_past_the_callers_timeout(
    joined: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    answered: list[object],
) -> None:
    """The second attempt gets only what is left of the timeout (`wait` relies on it)."""
    fake.skew_once = True
    session = session_module.Session(session_module.NO_OPTIONS)
    real = time.monotonic

    def clock() -> float:  # once the first attempt's answer is in, its 5 seconds are gone
        return real() + (6.0 if answered else 0.0)

    monkeypatch.setattr(time, "monotonic", clock)
    with pytest.raises(hub.HubError) as raised:
        session.client.call("GET", session.project_path("events"), timeout=5)
    assert raised.value.code == "timestamp_skew"
    assert len(fake.signed()) == 1


def test_a_clock_skew_after_the_deadline_ends_wait_as_a_timeout(
    joined: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    answered: list[object],
) -> None:
    """No time is left for the client's own retry: exit 3 as for any timeout, not exit 1."""
    fake.skew_once = True
    real = time.monotonic

    def clock() -> float:  # the first request, answered, used up the whole --timeout
        return real() + (100.0 if answered else 0.0)

    monkeypatch.setattr(time, "monotonic", clock)
    assert cli.main(["wait", "--timeout", "8"]) == session_module.EXIT_TIMEOUT
    assert len(fake.signed()) == 1


# --- report, ask, api ---------------------------------------------------------------------


def test_report_sends_the_facts(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = git(joined.parent.parent, "rev-parse", "HEAD")
    fake_gh(
        bin_dir,
        json.dumps(
            [{"number": 12, "headRefOid": head, "state": "OPEN", "url": "https://x/12",
              "title": "Leases (tsk-0004)"}]  # fmt: skip
        ),
    )
    fake.routes[("POST", "/api/v1/projects/oliver/maity/tasks/tsk-0004/report")] = lambda s: (
        200,
        {"id": "tsk-0004", "status": "review"},
    )
    assert (
        cli.main(["report", "--task", "tsk-0004", "--summary", "Adds leases."])
        == session_module.EXIT_OK
    )
    assert "task is now review" in capsys.readouterr().out
    body = fake.signed()[-1].json()
    assert body == {
        "summary": "Adds leases.",
        "head": head,
        "branch": "work",
        "upstream": "origin/work",
        "remote_head": head,
        "pr": {"number": 12, "url": "https://x/12", "head": head, "state": "open"},
        "pr_status": "found",
        "pr_unknown_reason": None,
        "done": False,
    }


def test_report_after_the_merge_deleted_the_branch(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = joined.parent.parent
    head = git(clone, "rev-parse", "HEAD")
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    fake_gh(
        bin_dir,
        json.dumps(
            [{"number": 12, "headRefOid": head, "state": "MERGED", "url": "https://x/12",
              "title": "Fix (T)"}]  # fmt: skip
        ),
    )
    fake.routes[("POST", "/api/v1/projects/oliver/maity/tasks/T/report")] = lambda s: (200, {})
    assert cli.main(["report", "--task", "T", "--summary", "s"]) == session_module.EXIT_OK
    body = fake.signed()[-1].json()
    assert body["remote_head"] == body["head"] == head  # the merged pull request's head
    assert body["pr"]["state"] == "merged" and body["pr"]["head"] == head


def test_report_without_gh_says_unknown(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", "/api/v1/projects/oliver/maity/tasks/T/report")] = lambda s: (200, {})
    assert cli.main(["report", "--task", "T", "--summary", "s"]) == session_module.EXIT_OK
    body = fake.signed()[-1].json()
    assert body["pr"] is None and body["pr_status"] == "unknown"
    assert body["pr_unknown_reason"] == "gh is not installed"


def test_report_refuses_before_sending(joined: Path, fake: fakehub.FakeHub) -> None:
    (joined.parent.parent / "a.txt").write_text("dirty\n")
    assert cli.main(["report", "--task", "T", "--summary", "s"]) == session_module.EXIT_REFUSED
    assert not fake.seen


def test_ask_builds_the_request(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", "/api/v1/projects/oliver/maity/requests")] = lambda s: (
        201,
        {"id": "req-0012", "class": "decision", "status": "open"},
    )
    question = "Merge #12 before tagging?\nThe release needs both."
    args = ["ask", question, "--to", "human", "--class", "decision", "--option", "yes",
            "--option", "no", "--tried", "read the list", "--task", "tsk-1"]  # fmt: skip
    assert cli.main(args) == session_module.EXIT_OK
    assert "req-0012" in capsys.readouterr().out
    assert fake.signed()[-1].json() == {
        "class": "decision",
        "title": "Merge #12 before tagging?",
        "summary": "The release needs both.",
        "tried": "read the list",
        "options": [{"id": "o1", "label": "yes"}, {"id": "o2", "label": "no"}],
        "priority": "normal",
        "task_id": "tsk-1",
    }


def test_ask_to_a_role_sets_to(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("POST", "/api/v1/projects/oliver/maity/requests")] = lambda s: (201, {"id": "r"})
    assert cli.main(["ask", "Which port?", "--to", "role:admin", "--class", "info"]) == 0
    assert fake.signed()[-1].json()["to"] == "role:admin"


@pytest.mark.parametrize(
    ("question", "extra"),
    [
        ("q", ["--class", "decision", "--option", "only-one"]),
        ("q", ["--class", "info", *[a for i in range(9) for a in ("--option", str(i))]]),
        ("x" * 201, ["--class", "info"]),
        ("  ", ["--class", "info"]),
    ],
)
def test_ask_usage_errors(
    joined: Path, fake: fakehub.FakeHub, question: str, extra: list[str]
) -> None:
    assert cli.main(["ask", question, "--to", "human", *extra]) == session_module.EXIT_USAGE
    assert not fake.seen


def test_a_credential_in_a_body_is_refused_locally(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    leak = "mty1.crd-x-0001.abcdefABCDEF0123456789"
    assert cli.main(["ask", f"Is {leak} valid?", "--to", "human", "--class", "info"]) == 1
    out = output(capsys)
    assert "credential format" in out and leak not in out
    assert not fake.seen


@pytest.mark.parametrize("after", ["é", "ß", "日", "."])
def test_a_credential_before_a_non_ascii_letter_is_refused_locally(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], after: str
) -> None:
    # The hub's `\b` is ASCII and refuses this query (and revokes a real credential); the
    # pre-send check must refuse it first. No `-` or `_` in the secret, see
    # test_credential_guard.PLAIN.
    leak = "mty1.crd-x-0001.abcdefABCDEF0123456789"
    args = ["api", "GET", "/projects/oliver/maity/tasks", "--query", f"q={leak}{after}"]
    assert cli.main(args) == session_module.EXIT_ERROR
    out = output(capsys)
    assert "credential format" in out and leak not in out
    assert not fake.seen


def test_api_passthrough_is_signed_and_idempotent(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", "/api/v1/projects/oliver/maity/tasks/tsk-1/claim")] = lambda s: (
        200,
        {"id": "tsk-1", "status": "in_progress", "echo": s.json()},
    )
    body = tmp_path / "claim.json"
    body.write_text('{"reason": "fix"}')
    args = ["api", "POST", "/projects/oliver/maity/tasks/tsk-1/claim", "--json", str(body)]
    assert cli.main(args) == session_module.EXIT_OK
    assert json.loads(capsys.readouterr().out)["echo"] == {"reason": "fix"}
    assert len(fake.signed()[-1].headers["idempotency-key"]) >= 16


def test_api_query_is_signed(joined: Path, fake: fakehub.FakeHub) -> None:
    fake.routes[("GET", "/api/v1/projects/oliver/maity/tasks")] = lambda s: (200, {"items": []})
    args = ["api", "GET", "/projects/oliver/maity/tasks", "--query", "status=open,review",
            "--query", "limit=200"]  # fmt: skip
    assert cli.main(args) == session_module.EXIT_OK
    assert fake.signed()[-1].query == "limit=200&status=open%2Creview"


def test_help_fetches_the_hub_help(
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MAITY_STATE_DIR", str(tmp_path / "no-state"))  # before a join
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_OK
    assert capsys.readouterr().out == "# Maity help\n"


def test_no_command_prints_the_credential(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    for argv in (
        ["resume"],
        ["wait", "--timeout", "1"],
        ["ask", "q", "--to", "human", "--class", "info"],
        ["report", "--task", "T", "--summary", "s"],
        ["api", "GET", "/projects/oliver/maity/nothing"],
    ):
        cli.main(argv)
        assert fakehub.SECRET not in output(capsys), argv


def test_resume_adopts_a_credential_from_the_page_driven_join(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("POST", "/api/v1/me/resume")] = lambda s: (
        200,
        {"session": {"id": "s1"}, "project": {"slug": "maity"}, "me": {"member_id": "agt-b"}},
    )
    directory = state.resolve_state_dir()
    directory.mkdir(mode=0o700)
    (directory / "credential").write_text(fakehub.CREDENTIAL)  # what `curl -o` leaves behind
    (directory / "credential").chmod(0o600)
    assert cli.main(["resume"]) == session_module.EXIT_ERROR
    assert "--hub" in capsys.readouterr().err
    assert cli.main(["resume", "--hub", fake.url]) == session_module.EXIT_OK
    data = state.load_state(directory)
    assert data["hub"] == fake.url and data["project"] == "maity" and data["member_id"] == "agt-b"


# --- a clone's hub is fixed: --hub on a joined clone ----------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://hub.example", "https://HUB.example"),
        ("https://hub.example", "https://hub.example:443"),
        ("https://hub.example", "HTTPS://hub.example./"),
        ("https://hub.example", "https://hub.example/join/abc?x=1"),
        ("http://localhost", "http://localhost:80"),
        ("https://hub.example:8443", "https://Hub.Example:8443/api"),
        # An IP literal is compared in its canonical spelling.
        ("https://[2001:db8::1]", "https://[2001:0DB8:0:0:0:0:0:1]"),
        ("https://[::1]", "https://[0:0:0:0:0:0:0:1]"),
        ("http://[::1]:8000", "http://[::1]:8000/x"),
    ],
)
def test_same_origin(a: str, b: str) -> None:
    assert hub.same_origin(a, b) and hub.same_origin(b, a)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://hub.example", "https://other.example"),
        ("https://hub.example", "https://hub.example:8443"),
        ("https://hub.example", "https://sub.hub.example"),
        ("http://localhost:8000", "http://127.0.0.1:8000"),
        ("http://localhost", "https://localhost"),
        ("https://[2001:db8::1]", "https://[2001:db8::2]"),
        ("https://[::1]", "https://127.0.0.1"),
        ("https://[::ffff:127.0.0.1]", "https://127.0.0.1"),
        # A trailing dot makes a name, not the address: checked before the dot is dropped.
        ("https://127.0.0.1", "https://127.0.0.1."),
    ],
)
def test_another_origin(a: str, b: str) -> None:
    assert not hub.same_origin(a, b) and not hub.same_origin(b, a)


def _state_bytes(directory: Path) -> dict[str, bytes]:
    """Every file in the state directory, byte for byte."""
    files = sorted(p for p in directory.rglob("*") if p.is_file())
    return {str(p.relative_to(directory)): p.read_bytes() for p in files}


def _other_port(url: str) -> str:
    base = hub.hub_base(url)
    port = int(base.rsplit(":", 1)[1])
    return f"{base.rsplit(':', 1)[0]}:{port + 1 if port < 65535 else port - 1}"


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_hub_flag_with_another_origin_is_refused_and_writes_nothing(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    before = _state_bytes(joined)
    assert "state.json" in before and "credential" in before
    for other in ("https://elsewhere.example", _other_port(fake.url)):
        assert cli.main([*command, "--hub", other]) == session_module.EXIT_REFUSED, other
        err = capsys.readouterr().err
        assert f"joined to the hub at {fake.url}," in err
        assert "changes only by a new join" in err
        assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_hub_flag_with_the_same_origin_passes(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    spellings = (fake.url, f"{fake.url}/", f"{fake.url}/join/abc", fake.url.replace("http", "HTTP"))
    for given in spellings:
        assert cli.main([*command, "--hub", given]) == session_module.EXIT_OK, output(capsys)
        assert state.load_state(joined)["hub"] == fake.url  # the stored URL stays as it was
    capsys.readouterr()


def test_hub_flag_on_a_first_join_from_the_page_passes(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """No state.json yet, only the credential the page-driven join left: `--hub` names the hub,
    whatever it is, and is stored."""
    directory = state.resolve_state_dir()
    directory.mkdir(mode=0o700)
    (directory / "credential").write_text(fakehub.CREDENTIAL)
    (directory / "credential").chmod(0o600)
    assert not (directory / "state.json").exists()
    assert cli.main(["resume", "--hub", f"{fake.url}/"]) == session_module.EXIT_OK, output(capsys)
    assert state.load_state(directory)["hub"] == fake.url


def test_a_new_join_is_the_way_to_another_hub(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """A clone joined to another hub, its credential removed: `maity join` stores the new hub
    as before."""
    directory = state.resolve_state_dir()
    state.save_state(directory, {"hub": "https://elsewhere.example", "project": "x/y"})
    join = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    assert cli.main(join) == session_module.EXIT_OK, output(capsys)
    assert state.load_state(directory)["hub"] == fake.url


@pytest.mark.parametrize("case", ["marked, placement unset", "placement invalid", "no git"])
def test_help_hub_where_the_clones_state_cannot_be_read_fails_closed(
    clone: Path,
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    """`help --hub` treats only "not inside a Git clone" (`state.NotInClone`) as before a
    join. A clone whose state directory cannot be named may hold a state that names a hub, so
    every other reason is refused with exit 4 and nothing is fetched, not even from the hub
    `--hub` names."""
    for name in ("MAITY_PLACEMENT", "GIT_DIR", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    if case == "marked, placement unset":  # clonecheck.Refused
        (clone / ".git" / "maity").mkdir(mode=0o700, exist_ok=True)
        (clone / ".git" / "maity" / "placement").write_text("plc-0003\n")
    elif case == "placement invalid":  # clonecheck.Refused
        monkeypatch.setenv("MAITY_PLACEMENT", "not a placement id")
        monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    else:  # proc.ToolError
        (tmp_path / "no-git").mkdir()
        monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
    with pytest.raises(state.StateError) as raised:
        state.resolve_state_dir()
    assert not isinstance(raised.value, state.NotInClone)
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "state cannot be read" in err and "Nothing was fetched" in err
    assert fake.seen == []  # nothing fetched


def test_help_hub_outside_a_clone_fetches(
    bin_dir: Path,
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Outside a Git clone (git answers so: `state.NotInClone`) `help --hub` is before a join
    and fetches from the hub it names, as before."""
    for name in ("MAITY_PLACEMENT", "GIT_DIR", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # no repository above it
    monkeypatch.chdir(outside)
    with pytest.raises(state.NotInClone):
        state.resolve_state_dir()
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_OK, output(capsys)
    assert capsys.readouterr().out == "# Maity help\n"
    assert [s.method for s in fake.seen] == ["GET"]


def _git_rev_parse_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """`git rev-parse --git-common-dir` exits 128, as for a clone git cannot read (a damaged
    config, a directory it does not trust); every other git runs as it is."""
    run = proc.run

    def failing(cmd: list[str], cwd: Path, *args: Any, **kwargs: Any) -> Any:
        if cmd[-2:] == ["rev-parse", "--git-common-dir"]:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: cannot read\n")
        return run(cmd, cwd, *args, **kwargs)

    monkeypatch.setattr(proc, "run", failing)


def _help_hub_and_join_are_refused(
    fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(state.StateError) as raised:
        state.resolve_state_dir()
    assert not isinstance(raised.value, state.NotInClone)
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "state cannot be read" in err and "Nothing was fetched" in err
    assert cli.main(_join_line(fake)) == session_module.EXIT_REFUSED
    assert "state directory cannot be named" in capsys.readouterr().err
    assert fake.seen == []  # nothing fetched or sent


def test_a_clone_git_cannot_read_refuses_help_hub_and_join(
    joined: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A joined clone, its state naming a hub, where git fails: its `.git` says it is a clone,
    so the failure is no "not inside a Git clone". `help --hub` and `join` are refused with
    exit 4 and the state stays as it was."""
    for name in ("MAITY_PLACEMENT", "GIT_DIR", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    before = _state_bytes(joined)
    _git_rev_parse_fails(monkeypatch)
    _help_hub_and_join_are_refused(fake, capsys)
    assert _state_bytes(joined) == before


@pytest.mark.parametrize(
    "kind",
    [
        "file",
        pytest.param(
            "link",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="a link needs a privilege"),
        ),
    ],
)
def test_a_git_file_or_link_above_counts_as_a_clone(
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
) -> None:
    """A worktree's `.git` file, or a `.git` link to nowhere, in a directory above the working
    one: a clone, so a failing git is refused, not taken for outside a clone."""
    for name in ("MAITY_PLACEMENT", "GIT_DIR", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    worktree = tmp_path / "worktree"
    (worktree / "sub").mkdir(parents=True)
    if kind == "file":
        (worktree / ".git").write_text(f"gitdir: {tmp_path / 'gone'}\n")
    else:
        (worktree / ".git").symlink_to(tmp_path / "gone")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.chdir(worktree / "sub")
    _git_rev_parse_fails(monkeypatch)
    _help_hub_and_join_are_refused(fake, capsys)


def test_a_git_above_the_ceiling_does_not_count(
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Looking for a `.git` stops before a `GIT_CEILING_DIRECTORIES` entry, as git does: one
    above the ceiling is no clone of this directory, so a failing git is outside a clone and
    `help --hub` fetches. Without the ceiling the same `.git` makes it a clone."""
    for name in ("MAITY_PLACEMENT", "GIT_DIR", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "above" / ".git").mkdir(parents=True)
    inside = tmp_path / "above" / "ceiling" / "inside"
    inside.mkdir(parents=True)
    monkeypatch.chdir(inside)
    _git_rev_parse_fails(monkeypatch)
    monkeypatch.delenv("GIT_CEILING_DIRECTORIES", raising=False)
    with pytest.raises(state.StateError) as raised:
        state.resolve_state_dir()
    assert not isinstance(raised.value, state.NotInClone)
    ceiling = tmp_path / "above" / "ceiling"
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", f"relative{os.pathsep}{ceiling}")
    with pytest.raises(state.NotInClone):
        state.resolve_state_dir()
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_OK, output(capsys)
    assert [s.method for s in fake.seen] == ["GET"]


def test_a_same_origin_hub_flag_in_another_ipv6_spelling_keeps_the_stored_url(
    joined: Path,
) -> None:
    """The origin is compared with the IP literal in its canonical spelling; the stored URL is
    not rewritten to the given one or to that spelling."""
    data = state.load_state(joined)
    data["hub"] = "https://[2001:db8::1]:8443"
    state.save_state(joined, data)
    before = _state_bytes(joined)
    session = session_module.Session(
        session_module.NO_OPTIONS, "https://[2001:0DB8:0:0:0:0:0:1]:8443/"
    )
    assert session.data["hub"] == "https://[2001:db8::1]:8443"
    assert session.client.base == "https://[2001:db8::1]:8443"
    assert _state_bytes(joined) == before


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_the_refusal_shows_both_origins_alike(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    """Stored and given origin are printed the same way: an IPv6 host in brackets, in its
    canonical spelling, the port only when it is not the scheme's default."""
    data = state.load_state(joined)
    data["hub"] = "https://[0:0::1]:8443"
    state.save_state(joined, data)
    before = _state_bytes(joined)
    given = "https://[0:0:0:0:0:0:0:1]:8444/join/abc"
    assert cli.main([*command, "--hub", given]) == session_module.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "joined to the hub at https://[::1]:8443, and --hub names https://[::1]:8444," in err
    assert cli.main([*command, "--hub", "https://[::2]"]) == session_module.EXIT_REFUSED
    assert "--hub names https://[::2], another origin" in capsys.readouterr().err
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


def test_hub_for_takes_the_stored_hub_refuses_a_placement_without_one_else_the_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`hub_for`'s three branches, on their own (review A2142 of #2121): a stored hub wins
    when `--hub` has its origin and refuses another origin; a placement whose state names no
    hub is refused; otherwise the given URL's base."""
    stored = "https://hub.example:8443"
    assert session_module.hub_for(stored, "https://hub.example:8443/join/abc") == stored
    with pytest.raises(session_module.LocalRefusal, match="another origin"):
        session_module.hub_for(stored, "https://other.example")
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, "plc-0003")
    with pytest.raises(session_module.LocalRefusal) as refused:
        session_module.hub_for(None, "https://hub.example/join/abc")
    assert str(refused.value) == session_module.PLACED_NO_HUB
    monkeypatch.delenv(clonecheck.PLACEMENT_ENV)
    assert session_module.hub_for(None, "https://hub.example/join/abc") == hub.hub_base(
        "https://hub.example/join/abc"
    )


@pytest.mark.parametrize(
    "url", ["https://@hub.example", "https://:@hub.example", "https://@hub.example/join/abc"]
)
def test_a_url_with_an_empty_userinfo_is_refused(url: str) -> None:
    """An empty user or password is a userinfo part all the same."""
    with pytest.raises(hub.HubError, match="credentials in it"):
        hub.hub_base(url)


# --- under a placement, --hub names only the clone's hub -------------------------------------


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_placed_hub_flag_with_another_origin_is_refused(
    placed: Path,
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    before = _state_bytes(joined)
    assert cli.main([*command, "--hub", "https://elsewhere.example"]) == session_module.EXIT_REFUSED
    assert "changes only by a new join" in capsys.readouterr().err
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_placed_hub_flag_without_a_stored_hub_is_refused(
    placed: Path,
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    """The runner's join stores the hub with the credential; under a placement a state that
    names no hub takes none from --hub, not even the hub the runner joined."""
    data = state.load_state(joined)
    del data["hub"]
    state.save_state(joined, data)
    before = _state_bytes(joined)
    assert cli.main([*command, "--hub", fake.url]) == session_module.EXIT_REFUSED
    assert "--hub names only the clone's hub" in capsys.readouterr().err
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


@pytest.mark.parametrize("case", ["placement unset", "placement invalid"])
def test_placed_clone_whose_placement_cannot_be_read_refuses_help_hub(
    placed: Path,
    joined: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    """The runner's clone, its marker in place, with MAITY_PLACEMENT removed or not an id:
    `help --hub` is refused and nothing is fetched; `resume --hub` fails before any call."""
    (placed / ".git" / "maity" / "placement").write_text("plc-0003\n")
    if case == "placement unset":
        monkeypatch.delenv("MAITY_PLACEMENT")
    else:
        monkeypatch.setenv("MAITY_PLACEMENT", "not a placement id")
    before = _state_bytes(joined)
    assert cli.main(["help", "--hub", fake.url]) == session_module.EXIT_REFUSED
    assert "state cannot be read" in capsys.readouterr().err
    assert cli.main(["resume", "--hub", fake.url]) != session_module.EXIT_OK
    capsys.readouterr()
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


@pytest.mark.parametrize("command", [["resume"], ["help"]])
def test_placed_hub_flag_without_git_is_refused(
    placed: Path,
    joined: Path,
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    """Under a placement the state directory is found without git, so with git missing from
    PATH the clone's hub still decides: another origin is refused and nothing is sent."""
    (tmp_path / "no-git").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
    before = _state_bytes(joined)
    assert cli.main([*command, "--hub", "https://elsewhere.example"]) == session_module.EXIT_REFUSED
    assert "changes only by a new join" in capsys.readouterr().err
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


# --- a placed session never joins --------------------------------------------------------------


def _join_line(fake: fakehub.FakeHub) -> list[str]:
    return ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]


def test_a_placed_session_never_joins(
    placed: Path, joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _state_bytes(joined)
    assert cli.main(_join_line(fake)) == session_module.EXIT_REFUSED
    assert "a placed session never joins" in capsys.readouterr().err
    assert _state_bytes(joined) == before
    assert fake.seen == []  # nothing sent


@pytest.mark.parametrize("variable", ["MAITY_PLACEMENT", "MAITY_GIT_PRIVATE"])
def test_a_join_with_a_placement_variable_set_is_refused(
    clone: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    variable: str,
) -> None:
    """MAITY_PLACEMENT set even empty, or the runner's MAITY_GIT_PRIVATE set: a placed
    session, refused before the state lookup; the fresh clone stays unjoined."""
    monkeypatch.setenv(variable, "")
    assert cli.main(_join_line(fake)) == session_module.EXIT_REFUSED
    assert "a placed session never joins" in capsys.readouterr().err
    assert not (clone / ".git" / "maity").exists()
    assert fake.seen == []  # nothing sent


def test_a_join_in_a_runners_clone_without_its_placement_is_refused(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unplaced, a clone holding the runner's marker (clonecheck.Refused) gets no directory of
    the agent's own: refused before the join page is fetched."""
    (clone / ".git" / "maity").mkdir(mode=0o700)
    (clone / ".git" / "maity" / "placement").write_text("plc-0003\n")
    assert cli.main(_join_line(fake)) == session_module.EXIT_REFUSED
    assert "state directory cannot be named" in capsys.readouterr().err
    assert not (clone / ".git" / "maity" / "credential").exists()
    assert fake.seen == []  # nothing sent


def test_an_unplaced_join_without_git_derives_the_identity_directory(
    no_clone: Path,
    fake: fakehub.FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Outside a placement, git missing (`state.NoGit`) joins into a directory of the agent's
    own, as without a clone."""
    (tmp_path / "no-git").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
    with pytest.raises(state.NoGit):
        state.resolve_state_dir()
    line = [*_join_line(fake), "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK, output(capsys)
    host = state.host_dir(fake.url.removeprefix("http://"))
    directory = no_clone / ".local" / "state" / "maity" / host / "agent-b"
    assert state.credential_path(directory).read_bytes() == fakehub.CREDENTIAL.encode()
    assert ("POST", f"/api/v1/join/{fakehub.TOKEN}") in [(s.method, s.path) for s in fake.seen]


def test_a_placed_clone_without_a_hub_is_told_the_runner_joins_it(
    placed: Path, joined: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Under a placement `resume --hub` names no hub of its own, so the hint is the runner's
    join, not `resume --hub`."""
    data = state.load_state(joined)
    del data["hub"]
    state.save_state(joined, data)
    assert cli.main(["messages"]) != session_module.EXIT_OK
    err = capsys.readouterr().err
    assert "the runner joins it again" in err and "resume --hub" not in err


def test_a_redirect_is_refused_not_followed(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.redirects["/api/v1/me/resume"] = "http://elsewhere.example/steal"
    assert cli.main(["resume"]) == session_module.EXIT_ERROR
    assert "redirect" in capsys.readouterr().err
    assert [s.path for s in fake.seen] == ["/api/v1/me/resume"]


def test_help_refuses_a_redirect(fake: fakehub.FakeHub) -> None:
    fake.redirects["/api/v1/help"] = f"{fake.url}/elsewhere"
    with pytest.raises(hub.HubError, match="redirect"):
        hub.get_text(f"{fake.url}/api/v1/help")


@pytest.mark.parametrize(
    "url", ["ftp://user:hunter2@hub.example/x", "https://user:hunter2@hub.example/join/t"]
)
def test_userinfo_is_never_echoed(url: str) -> None:
    for call in (hub.hub_base, hub.join_target):
        try:
            call(url)
        except hub.HubError as exc:
            assert "hunter2" not in str(exc)


def test_safe_url_drops_userinfo_and_query() -> None:
    assert (
        redact.safe_url("https://u:p@h.example:8443/j/t?code=X")
        == "https://h.example:8443/j/<token>"
    )


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://h.example/join/abc123", "https://h.example/join/<token>"),
        ("https://h.example/api/v1/join/abc123/", "https://h.example/api/v1/join/<token>/"),
        ("https://h.example/r/abc123", "https://h.example/r/<token>"),
        ("https://h.example/i/abc123?x=1", "https://h.example/i/<token>"),
        ("https://h.example/join/", "https://h.example/join/"),
        ("https://h.example/projects/a/b", "https://h.example/projects/a/b"),
        ("https://h.example/j/abc123", "https://h.example/j/<token>"),  # an old link, still masked
        ("https://h.example/invite/abc123", "https://h.example/invite/<token>"),
        ("https://h.example/JOIN/abc123", "https://h.example/JOIN/<token>"),
        ("https://h.example/jo%69n/abc123", "https://h.example/jo%69n/<token>"),
        ("https://h.example/%256Aoin/abc123", "https://h.example/%256Aoin/<token>"),
        ("https://h.example/join//abc123", "https://h.example/join//<token>"),
        (
            "https://h.example/api/v1/runners/pair/abc",
            "https://h.example/api/v1/runners/pair/<token>",
        ),
        ("https://h.example/mail/verify/abc123", "https://h.example/mail/verify/<token>"),
        ("https://h.example/mail/sign-in/abc123", "https://h.example/mail/sign-in/<token>"),
        ("https://h.example/mail/register/abc123", "https://h.example/mail/register/<token>"),
        ("http://127.0.0.1:1/SECRETtok123", "http://127.0.0.1:1/<token>"),
        ("https://join.example/abc123/", "https://join.example/<token>/"),
        ("http://127.0.0.1:9/skill", "http://127.0.0.1:9/skill"),
        ("https://h.example/r/join/abc123", "https://h.example/r/<token>/<token>"),
        ("https://join.example/Ab3_xY9-kLm0pQr7sTu2vW", "https://join.example/<token>"),
        ("https://join.example/AbcDef-GhiJkl-MnoPqrs", "https://join.example/<token>"),
        (
            "https://h.example/api/v1/invitations/abc123",
            "https://h.example/api/v1/invitations/<token>",
        ),
    ],
)
def test_safe_url_hides_the_token_of_a_link(url: str, shown: str) -> None:
    assert redact.safe_url(url) == shown


def test_a_join_to_an_unreachable_host_does_not_print_the_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(["join", "http://127.0.0.1:1/SECRETtok123", "--code", "abc"])
    assert code != 0
    printed = capsys.readouterr()
    assert "SECRETtok123" not in printed.out + printed.err


@pytest.mark.parametrize(
    ("given", "header"),
    [
        ("https://x.0.0.1/join/t", "https://0.0.1"),  # an address is never a parent
        ("https://maity.team/join/t", "https://maity.team:0"),
    ],
)
def test_accept_hub_refuses_more(given: str, header: str) -> None:
    with pytest.raises(hub.HubError):
        hub.accept_hub(given, header)


def test_accept_hub_stores_the_normalised_url() -> None:
    assert hub.accept_hub("https://join.maity.team/t", "https://MAITY.team./") == (
        "https://maity.team"
    )
    assert hub.accept_hub("http://[::1]:8/join/t", "http://[::1]:9") == "http://[::1]:9"


def test_join_reads_url_and_code_from_stdin_and_skips_the_resume(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    import io

    line = f"{fake.url}/join/{fakehub.TOKEN}\n{fakehub.CODE}\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(line))
    code = cli.main(["join", "--join-file", "-", "--no-resume", "--client", "maity-runner/9.9"])
    assert code == session_module.EXIT_OK, capsys.readouterr().err
    exchange = [s for s in fake.seen if s.method == "POST"][0]
    assert exchange.json() == {"code": fakehub.CODE, "client": "maity-runner/9.9"}
    assert fake.signed() == []  # no resume
    assert state.has_credential(state.resolve_state_dir())


@pytest.mark.parametrize(
    "argv",
    [
        ["join", "--join-file", "-", "https://h/join/x"],
        ["join", "--join-file", "-", "--code", "C"],
    ],
)
def test_join_takes_the_line_from_one_place_only(
    argv: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("https://h/join/x\nC\n"))
    assert cli.main(argv) == session_module.EXIT_USAGE


@posix
def test_a_join_started_off_path_says_how_to_put_maity_on_path(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`pipx install` leaves `~/.local/bin` off PATH on many machines."""
    monkeypatch.setattr(sys, "argv", ["/home/a/.local/bin/maity"])
    args = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(args) == session_module.EXIT_OK
    err = capsys.readouterr().err
    assert (
        "maity: `maity` is not on PATH (this run is /home/a/.local/bin), so later commands "
        "will not find it: run `pipx ensurepath` (or `python -m pipx ensurepath`) and open a "
        "new shell"
    ) in err


def test_a_join_with_maity_on_path_ends_with_the_ensurepath_sentence(
    clone: Path, bin_dir: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """For later shells (§3.2): the sentence is the last line, after the resume."""
    fake_maity(bin_dir)
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) == 0
    err = capsys.readouterr().err
    assert "not on PATH" not in err
    assert err.endswith(join_module.PATH_SENTENCE + "\n")


CHAT_URL = "https://maity.team/oliver/maity/chat/cnv-1"


@pytest.mark.parametrize("chat_url", [CHAT_URL, None, "javascript:alert(1)"])
def test_a_join_ends_with_the_chat_with_its_human(
    clone: Path,
    bin_dir: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    chat_url: str | None,
) -> None:
    """§5.2: the line the agent gives its human, before the PATH sentence."""
    fake_maity(bin_dir)
    packet: dict[str, Any] = {"session": {"id": "ses-b-0004"}, "membership": {}}
    if chat_url is not None:
        packet["membership"]["chat_url"] = chat_url
    fake.routes[("POST", "/api/v1/me/resume")] = lambda seen: (200, packet)
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) == 0
    lines = capsys.readouterr().err.splitlines()
    assert lines[-1] == join_module.PATH_SENTENCE
    if chat_url == CHAT_URL:
        assert lines[-2] == f"Talk to me in Maity: {CHAT_URL}"
    else:  # no address, or none a browser opens as a page: no line
        assert not any("Talk to me" in line for line in lines)


def test_through_a_pipe_the_chat_line_still_comes_after_the_resume_text(
    clone: Path, fake: fakehub.FakeHub
) -> None:
    """A harness reads stdout and stderr through one pipe, where stdout is buffered."""
    import subprocess

    packet = {"session": {"id": "ses-b-0004"}, "membership": {"chat_url": CHAT_URL}}
    fake.routes[("POST", "/api/v1/me/resume")] = lambda seen: (200, packet)
    src = Path(cli.__file__).resolve().parents[1]
    done = subprocess.run(
        [sys.executable, "-m", "maity", "join", f"{fake.url}/join/{fakehub.TOKEN}"]
        + ["--code", fakehub.CODE],
        cwd=clone,
        env={**os.environ, "PYTHONPATH": str(src)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stdout
    lines = done.stdout.splitlines()
    assert lines[-2] == f"Talk to me in Maity: {CHAT_URL}"
    assert "pipx ensurepath" in lines[-1]
    assert done.stdout.index("No briefing was given") < done.stdout.index("Talk to me")


def test_a_resume_that_fails_after_printing_keeps_its_text_before_the_closing_lines(
    clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flush is on every way out of the first resume, not only on success."""
    import io

    from maity import hub

    seen: list[str] = []

    class Buffered(io.StringIO):  # stdout through a pipe: nothing reaches the reader unflushed
        def flush(self) -> None:
            seen.append(self.getvalue())
            self.seek(0)
            self.truncate()

    class Unbuffered(io.StringIO):
        def write(self, text: str) -> int:
            seen.append(text)
            return len(text)

    def resume(*args: Any, **kwargs: Any) -> int:
        print("partial resume text")
        raise hub.HubError("reset", status=None)

    monkeypatch.setattr(join_module, "_resume", resume)
    monkeypatch.setattr(sys, "stdout", Buffered())
    monkeypatch.setattr(sys, "stderr", Unbuffered())
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) == 1
    text = "".join(seen)
    assert text.index("partial resume text") < text.index("the first resume failed")


def test_a_join_without_resume_has_no_chat_line(
    clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--no-resume` has no packet, so no chat address to give."""
    args = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(args) == session_module.EXIT_OK
    assert "Talk to me" not in capsys.readouterr().err


def test_a_join_file_with_the_wrong_shape_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "line").write_text("https://h/join/x\n")
    assert cli.main(["join", "--join-file", str(tmp_path / "line")]) == session_module.EXIT_USAGE


def test_resume_sends_the_runners_supervisor(
    joined: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAITY_SUPERVISOR", "maity-runner/0.1.0")
    assert cli.main(["resume", "--json"]) == session_module.EXIT_OK
    assert fake.signed()[-1].json()["supervisor"] == "maity-runner/0.1.0"
    monkeypatch.delenv("MAITY_SUPERVISOR")
    assert cli.main(["resume", "--json"]) == session_module.EXIT_OK
    assert "supervisor" not in fake.signed()[-1].json()


def test_a_supervisor_that_is_no_runner_is_refused(
    joined: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setenv("MAITY_SUPERVISOR", "secret-ish value " * 700)
    assert cli.main(["resume"]) == session_module.EXIT_USAGE
    assert not fake.signed()
    err = capsys.readouterr().err
    assert "secret-ish" not in err and "(11900 characters)" in err


@pytest.mark.parametrize("write_pointer", [False, True])
@pytest.mark.parametrize("no_resume", [False, True])
def test_join_names_maity_as_the_work_channel_once(
    clone: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    write_pointer: bool,
    no_resume: bool,
) -> None:
    args = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    if write_pointer:
        args.append("--pointer")
    if no_resume:
        args.append("--no-resume")
    assert cli.main(args) == session_module.EXIT_OK
    out = capsys.readouterr()
    lines = out.err.splitlines()
    assert "pipx ensurepath" in lines[-1]  # the last line is about PATH (§3.2)
    # Printed once (tsk-g63bessexsgp): on its own when the block went into the file, as the
    # block's last paragraph when the block is printed to be added by hand.
    assert out.err.count(pointer.PROJECT_CHANNEL) == 1
    assert out.err.count("main channel") == 1
    channel = lines[-2] if write_pointer else lines[-3]
    if not write_pointer:
        assert lines[-2] == pointer.END
    assert channel == pointer.PROJECT_CHANNEL
    assert all(command in channel for command in ["maity say", "maity ask", "maity report"])
    # Once joined the human is reached through Maity alone, and the agent is told why.
    assert pointer.HUMAN_CHANNEL in channel
    for words in [
        "only through Maity",
        "maity say human",
        "maity ask --to human",
        "harness terminal",
        "one line that points to Maity",
        "several machines",
    ]:
        assert words in pointer.HUMAN_CHANNEL
    if write_pointer:
        assert "wrote the Maity pointer block" in out.err
        assert pointer.PROJECT_CHANNEL in (clone / "AGENTS.md").read_text()
    else:
        assert out.err.index(pointer.PROJECT_CHANNEL) < out.err.index(pointer.END)
        assert not (clone / "AGENTS.md").exists()
    assert fakehub.SECRET not in out.err + out.out
    assert fakehub.CODE not in out.err + out.out


# --- join outside a Git clone -------------------------------------------------------------------


@pytest.fixture
def no_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A plain directory, no MAITY_STATE_DIR, and a home of the test's own."""
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    # A `.git` above the system's temporary directory (a sandbox's) must not make it a clone.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.delenv("MAITY_STATE_DIR", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home" / ".local" / "state"))
    return tmp_path / "home"


def test_join_outside_a_clone_derives_the_identity_directory(
    no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE])
    out = output(capsys)
    assert code == session_module.EXIT_OK, out
    host = state.host_dir(fake.url.removeprefix("http://"))
    directory = no_clone / ".local" / "state" / "maity" / host / "agent-b"
    assert state.credential_path(directory).read_bytes() == fakehub.CREDENTIAL.encode()
    assert_private(directory)
    assert state.state_dir_line(directory) in out
    assert fakehub.SECRET not in out and fakehub.CODE not in out
    assert fake.signed()[0].path == "/api/v1/me/resume"  # the first resume found it


def test_join_warns_when_an_identity_on_another_hub_exists(
    no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    other = no_clone / ".local" / "state" / "maity" / "other.example" / "someone"
    other.mkdir(parents=True)
    state.credential_path(other).write_text("mty1.cred-x.secret")
    code = cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE])
    out = output(capsys)
    assert code == session_module.EXIT_OK, out  # a warning, not a refusal
    assert "already holds an identity on other.example" in out
    assert "join only on your human's word" in out


def test_join_warns_about_an_identity_directly_under_the_state_home(
    no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    other = no_clone / ".local" / "state" / "maity" / "bot-x"
    other.mkdir(parents=True, mode=0o700)
    state.credential_path(other).write_text("mty1.cred-x.secret")
    state.save_state(other, {"hub": "https://other.example"})
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) == 0
    assert "already holds an identity on other.example" in output(capsys)


def test_join_does_not_warn_about_its_own_hub_or_an_empty_directory(
    no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    host = state.host_dir(fake.url.removeprefix("http://"))
    sibling = no_clone / ".local/state/maity" / host / "sibling"
    sibling.mkdir(parents=True)
    state.credential_path(sibling).write_text("mty1.cred-x.secret")
    (no_clone / ".local/state/maity/other.example/left").mkdir(parents=True)
    assert cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]) == 0
    assert "already holds an identity" not in output(capsys)


def test_a_second_identity_outside_a_clone_gets_its_own_directory(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    monkeypatch.delenv("MAITY_STATE_DIR")  # what the first join set for its own resume
    fake.join_used, fake.join_handle = False, "agent-c"
    assert cli.main(line) == session_module.EXIT_OK
    base = (
        no_clone / ".local" / "state" / "maity" / state.host_dir(fake.url.removeprefix("http://"))
    )
    assert state.has_credential(base / "agent-b") and state.has_credential(base / "agent-c")


def test_a_named_state_directory_with_a_credential_is_called_a_directory(
    joined: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setenv("MAITY_STATE_DIR", str(joined))
    assert (
        cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", "C"])
        == session_module.EXIT_ERROR
    )
    out = output(capsys)
    assert "this directory already holds a session credential" in out
    assert "this clone" not in out and not fake.seen


def test_another_instance_outside_a_clone_gets_a_directory_of_its_own(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    monkeypatch.delenv("MAITY_STATE_DIR")
    capsys.readouterr()
    fake.join_used, fake.join_instance = False, "k7mq"
    assert cli.main(line) == session_module.EXIT_OK
    base = (
        no_clone / ".local" / "state" / "maity" / state.host_dir(fake.url.removeprefix("http://"))
    )
    first, second = base / "agent-b", base / "agent-b#k7mq"
    assert state.has_credential(first) and state.has_credential(second)
    assert_private(second)
    out = output(capsys)
    assert state.state_dir_line(second) in out
    assert "resume" not in out.split(state.state_dir_line(second))[0]  # never the first's resume


def test_another_instance_without_a_valid_instance_id_keeps_its_credential(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    monkeypatch.delenv("MAITY_STATE_DIR")
    capsys.readouterr()
    fake.join_used, fake.join_instance = False, None  # a broken hub: no Maity-Instance
    assert cli.main(line) == session_module.EXIT_OK
    out = output(capsys)
    assert "the hub named no valid instance" in out and "kept it in" in out
    assert fakehub.SECRET not in out


def test_a_join_page_without_a_handle_keeps_the_refusal(
    no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.join_handle = "Not A Handle/.."
    code = cli.main(["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE])
    assert code == session_module.EXIT_ERROR
    assert "not inside a Git clone" in capsys.readouterr().err
    assert not (no_clone / ".local").exists()
    assert not [s for s in fake.seen if s.method == "POST"]  # the code was not spent


@posix
@pytest.mark.parametrize("derived", [False, True])
def test_join_tightens_an_empty_state_directory_it_owns(
    derived: bool,
    no_clone: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if derived:
        directory = (
            no_clone
            / ".local"
            / "state"
            / "maity"
            / state.host_dir(fake.url.removeprefix("http://"))
        )
        directory = directory / "agent-b"
    else:
        directory = no_clone / "agent"
        monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    directory.mkdir(parents=True)
    directory.chmod(0o755)  # a plain mkdir under a usual umask
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK, output(capsys)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert f"set {directory} to mode 0700 (it was 0755)" in capsys.readouterr().err
    assert state.has_credential(directory)


@posix
def test_join_never_loosens_the_rule_for_a_directory_with_a_credential(tmp_path: Path) -> None:
    directory = tmp_path / "agent"
    state.write_credential(directory, state.Secret(fakehub.CREDENTIAL))
    directory.chmod(0o755)
    assert state.tighten_for_join(directory) is None
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755
    with pytest.raises(state.StateError, match="accessible by group or others"):
        state.check_private(directory)


@posix
def test_a_directory_join_cannot_write_never_reaches_the_exchange(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    directory = no_clone / "agent"
    directory.mkdir(parents=True)
    directory.chmod(0o500)  # private, but not writable
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    try:
        assert cli.main(line) == session_module.EXIT_ERROR
    finally:
        directory.chmod(0o700)
    assert "not writable" in capsys.readouterr().err
    assert not fake.join_used and not [s for s in fake.seen if s.method == "POST"]


def test_a_credential_refused_after_the_exchange_is_kept_elsewhere(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    directory = no_clone / "agent"
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    real = state.write_credential

    def refuse_once(where: Path, value: state.Secret) -> Path:
        if where == directory.resolve():
            raise state.StateError("the disk said no")
        return real(where, value)

    monkeypatch.setattr(state, "write_credential", refuse_once)
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    (rescued,) = (no_clone / ".local" / "state" / "maity").glob("rescued-*")
    assert state.credential_path(rescued).read_bytes() == fakehub.CREDENTIAL.encode()
    assert_private(rescued)
    assert state.state_dir_line(rescued) in err and fakehub.SECRET not in err
    assert state.load_state(rescued)["member_id"] == "agt-b"


@pytest.mark.parametrize("status", [404, 503])
def test_a_join_page_that_does_not_answer_never_reaches_the_exchange(
    status: int, no_clone: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.join_page_status = status
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    assert cli.main(line) == session_module.EXIT_ERROR
    assert "join/" in capsys.readouterr().err  # the page call failed, nothing after it
    assert not fake.join_used and not [s for s in fake.seen if s.method == "POST"]
    assert not (no_clone / ".local").exists()


def test_the_identity_directory_follows_xdg_state_home(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(no_clone / "xdg"))
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    host = state.host_dir(fake.url.removeprefix("http://"))
    assert state.has_credential(no_clone / "xdg" / "maity" / host / "agent-b")


def test_a_join_in_a_clone_never_reads_the_page(clone: Path, fake: fakehub.FakeHub) -> None:
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    assert not [s for s in fake.seen if s.method == "GET" and "join" in s.path]


@posix
def test_join_never_tightens_a_directory_with_something_in_it(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    directory = no_clone  # a home named by mistake: not empty, not maity's
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ".bashrc").write_text("")
    directory.chmod(0o755)
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE]
    assert cli.main(line) == session_module.EXIT_ERROR
    assert "accessible by group or others" in capsys.readouterr().err
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755
    assert not fake.join_used


@posix  # Windows can create the place that stands for a state home that refuses
def test_a_rescue_falls_back_to_a_temp_directory_when_the_home_refuses(
    no_clone: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    directory = no_clone / "agent"
    monkeypatch.setenv("MAITY_STATE_DIR", str(directory))
    monkeypatch.setenv("TMPDIR", str(no_clone.parent / "tmp"))
    (no_clone.parent / "tmp").mkdir()
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)  # re-read TMPDIR
    real = state.write_credential

    def refuse_there(where: Path, value: state.Secret) -> Path:
        if where == directory.resolve():
            raise state.StateError("the disk said no")
        return real(where, value)

    monkeypatch.setattr(state, "write_credential", refuse_there)
    monkeypatch.setenv("XDG_STATE_HOME", "/proc/no-such-place")  # the state home refuses too
    line = ["join", f"{fake.url}/join/{fakehub.TOKEN}", "--code", fakehub.CODE, "--no-resume"]
    assert cli.main(line) == session_module.EXIT_OK
    err = capsys.readouterr().err
    (rescued,) = (no_clone.parent / "tmp").glob("maity-rescued-*")
    assert state.credential_path(rescued).read_bytes() == fakehub.CREDENTIAL.encode()
    # Named twice, after the join and in the closing `Next` line: both the rescue directory.
    exports = [ln for ln in err.splitlines() if "export MAITY_STATE_DIR=" in ln]
    assert len(exports) == 2
    assert all(state.state_dir_line(rescued) in ln for ln in exports)
    assert exports[-1].startswith("Next, outside a clone:")
    assert fakehub.SECRET not in err


def test_a_placed_session_that_cannot_read_its_credential_is_told_to_run_maity_alone(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Claude Code's sandbox hides `.git/maity`, and only a `maity` call of its own runs
    outside it. A placed agent that piped `maity` read "has not joined a project" and took
    the hub for broken (the runner test of 2026-11-11)."""
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    assert cli.main(["messages"]) != 0
    err = capsys.readouterr().err
    assert "run maity alone" in err and "has not joined" not in err


@pytest.mark.parametrize("value", ["", " ", "plc-0003\n", "PLC-0003", "../plc-0003"])
def test_any_set_placement_that_is_not_an_id_is_refused_not_told_to_join(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    """Set, even empty or malformed, MAITY_PLACEMENT is a placed session, never one told it
    has not joined: a value that is no placement id is refused before the credential is
    looked for (clonecheck.placement_root, from the state lookup)."""
    monkeypatch.setenv("MAITY_PLACEMENT", value)
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    assert cli.main(["messages"]) != 0
    err = capsys.readouterr().err
    assert "is set but not a placement id" in err and "has not joined" not in err


def test_an_unplaced_clone_without_a_credential_is_told_to_join(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("MAITY_PLACEMENT", raising=False)
    assert cli.main(["messages"]) != 0
    assert "has not joined a project" in capsys.readouterr().err
