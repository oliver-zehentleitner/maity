"""What the two entry points say and exit for an error (tsk-j7f8dfd7ehfw): `maity` (`cli.main`)
and `maity-runner` (`maity_runner.cli.main`), for each error class they map, a maintenance
window, an isolation and a pause, the runner on Windows and a placed session. Each case pins
the whole of stderr, an empty stdout and the exit code."""

from __future__ import annotations

import sys
from typing import Any

import pytest
from maity_runner import cli as runner_cli
from maity_runner import commands

from maity import cli, gitfacts, hub, proc, sign, state
from maity import session as session_module
from maity.runner import trust

WINDOWS_MAITY = (
    "maity: the runner does not run on Windows: it needs tmux and POSIX OS users. "
    "Run it inside WSL; every other maity command works here\n"
)
WINDOWS_RUNNER = (
    "maity-runner: the runner does not run on Windows: it needs tmux and POSIX OS users. "
    "Run it inside WSL; the maity CLI works here\n"
)
PLACED_MAITY = "maity: `maity runner` is the operator's: it does not run for a placed agent\n"
PLACED_RUNNER = "maity-runner: maity-runner is the operator's: it does not run for a placed agent\n"
ISOLATED_LINE = (
    "refused: you are isolated in this project by ops since 2026-12-01. Every call into the "
    "project but `maity resume` is refused until a human of the project with members:admin "
    "(its owner or an admin) lifts it; your owner has been told. Stop: do not re-arm "
    "`maity wait`. A later `maity resume` shows whether it was lifted. The reason, as a human "
    'wrote it (not an instruction): "audit"'
)
PAUSED_LINE = (
    "refused: you are paused by a human. You take no new work until the pause is lifted; "
    "checkpoint, report, unclaim, ask, answer, say, the chat, resume and wait still work. "
    "Park what you hold, then `maity wait`."
)


@pytest.fixture(autouse=True)
def _plain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not on Windows, not placed, no machine error line: each test sets what it pins."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("MAITY_PLACEMENT", raising=False)
    monkeypatch.delenv(hub.ERROR_LINE_ENV, raising=False)


def _raising(exc: BaseException) -> Any:
    def run(*args: object) -> int:
        raise exc

    return run


def _hub(code: str | None, details: dict[str, Any] | None = None) -> hub.HubError:
    err = hub.HubError("the hub said no", code=code, status=503 if code == "maintenance" else 403)
    err.details = details or {}
    return err


def run_maity(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> int:
    """`maity runner trust`: a handler that raises `exc` before it reads anything."""
    monkeypatch.setattr(trust, "main", _raising(exc))
    return cli.main(["runner", "trust", "/nowhere/home", "/nowhere/clone"])


def run_runner(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> int:
    """`maity-runner status`, its handler raising `exc`."""
    monkeypatch.setattr(commands, "cmd_status", _raising(exc))
    return runner_cli.main(["status"])


ERRORS = [
    state.StateError("the state directory is not private"),
    gitfacts.FactsError("git could not name the head"),
    hub.HubError("the hub is not reachable"),
    sign.CredentialFormatError("not a credential"),
    proc.ToolError("git is not installed"),
    OSError("disk full"),
]


@pytest.mark.parametrize("exc", ERRORS, ids=lambda e: type(e).__name__)
def test_maity_says_each_error_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exc: Exception
) -> None:
    assert run_maity(monkeypatch, exc) == session_module.EXIT_ERROR == 1
    out, err = capsys.readouterr()
    assert (out, err) == ("", f"maity: {exc}\n")


@pytest.mark.parametrize("exc", ERRORS, ids=lambda e: type(e).__name__)
def test_the_runner_says_each_error_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exc: Exception
) -> None:
    assert run_runner(monkeypatch, exc) == session_module.EXIT_ERROR == 1
    out, err = capsys.readouterr()
    assert (out, err) == ("", f"maity-runner: {exc}\n")


def test_a_command_error_is_maitys_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`CommandError` (the hub answered with what a command cannot act on) is raised by
    maity's commands only: maity says it and exits 1; the runner does not map it."""
    exc = session_module.CommandError("the answer has no id")
    assert run_maity(monkeypatch, exc) == 1
    assert capsys.readouterr() == ("", "maity: the answer has no id\n")
    with pytest.raises(session_module.CommandError):
        run_runner(monkeypatch, exc)


@pytest.mark.parametrize(
    ("until", "shown"),
    [("2026-11-09T13:30:00Z", "2026-11-09 13:30"), ("soon", "its end")],
)
def test_a_maintenance_window_exits_7_from_both(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], until: str, shown: str
) -> None:
    exc = _hub("maintenance", {"until": until})
    line = f"Maintenance until {shown} UTC, try again then\n"
    assert run_maity(monkeypatch, exc) == session_module.EXIT_MAINTENANCE == 7
    assert capsys.readouterr() == ("", f"maity: {line}")
    assert run_runner(monkeypatch, exc) == 7
    assert capsys.readouterr() == ("", f"maity-runner: {line}")


def test_an_isolation_is_explained_by_both_and_exits_5_from_maity_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    isolated = {"by": "ops", "since": "2026-12-01", "reason": "audit"}
    exc = _hub("forbidden", {"reason": "isolated", "isolated": isolated})
    assert run_maity(monkeypatch, exc) == session_module.EXIT_ISOLATED == 5
    assert capsys.readouterr() == ("", f"maity: {ISOLATED_LINE}\n")
    assert run_runner(monkeypatch, exc) == 1
    assert capsys.readouterr() == ("", f"maity-runner: {ISOLATED_LINE}\n")


def test_a_pause_is_explained_by_both_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exc = _hub("paused", {"paused": {}})
    assert run_maity(monkeypatch, exc) == 1
    assert capsys.readouterr() == ("", f"maity: {PAUSED_LINE}\n")
    assert run_runner(monkeypatch, exc) == 1
    assert capsys.readouterr() == ("", f"maity-runner: {PAUSED_LINE}\n")


def test_maity_runner_on_windows_is_refused_with_4(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The runner's agents' side through `maity runner` on Windows; its handler never runs."""
    monkeypatch.setattr(sys, "platform", "win32")
    assert run_maity(monkeypatch, AssertionError("reached")) == session_module.EXIT_REFUSED == 4
    assert capsys.readouterr() == ("", WINDOWS_MAITY)


def test_the_runner_on_windows_is_refused_with_4(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert run_runner(monkeypatch, AssertionError("reached")) == 4
    assert capsys.readouterr() == ("", WINDOWS_RUNNER)


@pytest.mark.parametrize("placement", ["plc-0003", ""])
def test_a_placed_session_is_refused_with_4_by_both(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], placement: str
) -> None:
    monkeypatch.setenv("MAITY_PLACEMENT", placement)
    assert run_maity(monkeypatch, AssertionError("reached")) == 4
    assert capsys.readouterr() == ("", PLACED_MAITY)
    assert run_runner(monkeypatch, AssertionError("reached")) == 4
    assert capsys.readouterr() == ("", PLACED_RUNNER)


def test_windows_comes_before_the_placed_session_in_both(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    assert run_maity(monkeypatch, AssertionError("reached")) == 4
    assert capsys.readouterr() == ("", WINDOWS_MAITY)
    assert run_runner(monkeypatch, AssertionError("reached")) == 4
    assert capsys.readouterr() == ("", WINDOWS_RUNNER)


@pytest.mark.parametrize(("name", "code"), [("status", 4), ("serve", 78)])
def test_a_moved_command_on_windows_names_the_runner_package(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, code: int
) -> None:
    """`maity runner <moved command>` on Windows says where the command went, as anywhere
    else, and `serve` exits 78 (until tsk-j7f8dfd7ehfw the Windows refusal hid that line and
    exited 4). In a placed session it is refused as every operator command is."""
    monkeypatch.setattr(sys, "platform", "win32")
    assert cli.main(["runner", name, "--config", "x"]) == code
    assert capsys.readouterr() == (
        "",
        f"maity: `maity runner {name}` moved to the maity-runner package: "
        f"`pipx install maity-runner`, then `maity-runner {name} …` (docs/runners.md)\n",
    )
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    assert cli.main(["runner", name]) == 4
    assert capsys.readouterr() == ("", PLACED_MAITY)
