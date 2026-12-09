"""`maity wait` ends with a line that says to start it again (docs/api.md §13, tsk-dakxd0tnj9hr):
an outside agent's wait returned its first event, the agent did not start it again and missed
two messages. The line is the last one on stderr on exit 0 and on exit 3, never on stdout,
and a runner's wait (`MAITY_SUPERVISOR`, `--keep-cursor`) leaves it out."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli
from maity import session as session_module
from maity.commands import wait as wait_module

EVENTS = "/api/v1/projects/oliver/maity/events"
CHATS = "/api/v1/projects/oliver/maity/conversations"
AGAIN = f"maity: {wait_module.WAIT_AGAIN}"
AGAIN_TIMEOUT = f"maity: {wait_module.WAIT_AGAIN_TIMEOUT}"


def _message(seq: int) -> dict[str, Any]:
    return {
        "seq": seq,
        "kind": "message",
        "actor": {"kind": "member", "member_id": "agt-a", "trust": "admin"},
        "payload": {"type": "notice", "to": "agt-b", "body": "hello", "attachments": []},
    }


def _lines(err: str) -> list[str]:
    return err.rstrip("\n").split("\n")


def test_the_lines_say_to_start_it_again_and_not_to_poll() -> None:
    for line in (wait_module.WAIT_AGAIN, wait_module.WAIT_AGAIN_TIMEOUT):
        assert "start maity wait again the way you started this one" in line
        assert "do not poll on a timer instead" in line.lower()
    assert "It ends after every wake" in wait_module.WAIT_AGAIN


def test_after_events_the_line_comes_last_and_stdout_is_the_json_alone(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.events = [_message(5), {"seq": 9, "kind": "task_claimed"}]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert [e["seq"] for e in json.loads(out)] == [5, 9]
    lines = _lines(err)
    assert lines[-1] == AGAIN  # after the data note of the message
    assert lines[-2] == f"maity: {wait_module.DATA_NOTE}"
    assert lines.count(AGAIN) == 1 and AGAIN_TIMEOUT not in err
    assert "this wait has ended" not in out


def test_with_one_the_line_comes_last_too(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.events = [{"seq": 5, "kind": "task_claimed"}, {"seq": 9, "kind": "task_claimed"}]
    assert cli.main(["wait", "--timeout", "5", "--one"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out)["seq"] == 5
    assert _lines(err)[-1] == AGAIN


def test_on_a_timeout_the_line_comes_after_the_unread_chats_note(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    items = [{"id": "cnv-1", "kind": "group", "title": None, "unread": 2, "mentions_unread": 0}]
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": items, "next_cursor": None})
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    out, err = capsys.readouterr()
    assert out == ""
    lines = _lines(err)
    assert lines[-1] == AGAIN_TIMEOUT
    assert lines[-2] == "maity: unread chats: 2 in 1 chats (0 mentions): maity chats"
    assert AGAIN not in err


def test_a_quiet_timeout_prints_the_line_alone(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": [], "next_cursor": None})
    assert cli.main(["wait", "--timeout", "4"]) == session_module.EXIT_TIMEOUT
    assert capsys.readouterr().err == AGAIN_TIMEOUT + "\n"


@pytest.mark.parametrize("events", [True, False], ids=["events", "timeout"])
def test_under_a_runner_there_is_no_line(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    events: bool,
) -> None:
    """The runner starts the next run itself (§15.11)."""
    monkeypatch.setenv("MAITY_SUPERVISOR", "maity-runner/0.1.0")
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": [], "next_cursor": None})
    if events:
        fake.events = [_message(5)]
    expected = session_module.EXIT_OK if events else session_module.EXIT_TIMEOUT
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert "this wait has ended" not in capsys.readouterr().err


@pytest.mark.parametrize("events", [True, False], ids=["events", "timeout"])
def test_with_keep_cursor_there_is_no_line(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], events: bool
) -> None:
    """`--keep-cursor` is the runner's own wait between runs; no agent reads its stderr."""
    fake.routes[("GET", CHATS)] = lambda seen: (200, {"items": [], "next_cursor": None})
    if events:
        fake.events = [_message(5)]
    expected = session_module.EXIT_OK if events else session_module.EXIT_TIMEOUT
    assert cli.main(["wait", "--timeout", "4", "--keep-cursor", "--one"]) == expected
    assert "this wait has ended" not in capsys.readouterr().err


def test_an_error_prints_no_line(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 1: the error is resolved before the wait is started again."""
    fake.routes[("GET", EVENTS)] = lambda seen: (
        403,
        {"error": {"code": "denied", "message": "denied"}},
    )
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_ERROR
    assert "this wait has ended" not in capsys.readouterr().err


def test_a_superseded_wait_prints_no_line(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 6: another wait runs; a second one must not be started."""
    fake.routes[("GET", EVENTS)] = lambda seen: (
        200,
        {"items": [], "cursor": 0, "superseded": True},
    )
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_SUPERSEDED
    err = capsys.readouterr().err
    assert "took over" in err and "this wait has ended" not in err
