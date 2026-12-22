"""A second `maity wait` on the same credential warns before it starts, and starts anyway
(tsk-7xmh5117ntb5): the hub lets one long-poll per credential run, so the second ends the first
with exit 6. The running wait leaves `wait.json` beside its credential (`maity.waitmark`); a
warning only, no lock. "Another process" here is a child the test starts and ends itself, or
one that has already ended; no real `maity wait` and no hub but the fake one."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fakehub
import pytest

from maity import cli, state, waitmark
from maity import session as session_module
from maity.commands import wait as wait_module

EVENTS = "/api/v1/projects/oliver/maity/events"
EVENT = {"seq": 5, "kind": "task_claimed"}
Child = subprocess.Popen[bytes]


class Clock:
    """The wait's own clock, so a timeout costs no real seconds (as in test_wait_retry.py)."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(wait_module, "time", clock)
    monkeypatch.setattr(session_module, "time", clock)
    return clock


@pytest.fixture
def child() -> Iterator[Child]:
    """A process of this user that runs until the test ends: it reads a pipe nobody writes."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    )
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait()
        if proc.stdin is not None:
            proc.stdin.close()


def _ended() -> int:
    """The PID of a process that has run and is gone, reaped."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _warning(pid: int) -> str:
    return (
        f"maity: a wait is already running for this credential, PID {pid}: the hub lets only "
        "one wait per credential run, so starting this one ends that one with exit 6"
    )


def _mark(joined: Path, pid: int, **changed: Any) -> dict[str, Any]:
    """The marker a wait of this credential running as `pid` would have left."""
    data = {
        "pid": pid,
        "start": waitmark.process(pid)[1],
        "until": int(time.time()) + 600,
        "credential": state.credential_fingerprint(joined),
        "token": "another-wait",
        **changed,
    }
    state.save_state(joined, data, waitmark.WAIT_FILE)
    return data


def _read(joined: Path) -> dict[str, Any]:
    return state.load_state(joined, waitmark.WAIT_FILE)


def test_the_warning_names_the_pid_and_what_starting_does() -> None:
    line = wait_module.ALREADY_WAITING.format(pid=4711)
    assert line.startswith("a wait is already running for this credential, PID 4711")
    assert "ends that one with exit 6" in line


def test_a_running_wait_is_warned_about_and_this_one_starts_anyway(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    _mark(joined, child.pid)
    during: list[dict[str, Any]] = []

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        during.append(_read(joined))
        return 200, {"items": [EVENT], "cursor": 5}

    fake.routes[("GET", EVENTS)] = events
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert err.splitlines()[0] == _warning(child.pid)  # before it starts: the first line
    assert err.count("already running") == 1
    assert [e["seq"] for e in json.loads(out)] == [5]  # and it started all the same
    # While it polls the marker names this wait, no longer the one it warned about.
    assert len(during) == 1 and during[0]["pid"] == os.getpid()
    assert during[0]["token"] != "another-wait"
    assert not (joined / waitmark.WAIT_FILE).exists()


def test_stdout_is_the_same_bytes_with_and_without_a_marker(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    fake.events = [EVENT, {"seq": 9, "kind": "message", "payload": {"type": "notice"}}]
    assert cli.main(["wait", "--timeout", "5", "--keep-cursor"]) == session_module.EXIT_OK
    plain = capsys.readouterr()
    _mark(joined, child.pid)
    assert cli.main(["wait", "--timeout", "5", "--keep-cursor"]) == session_module.EXIT_OK
    warned = capsys.readouterr()
    assert plain.out and warned.out == plain.out
    assert "already running" not in plain.err
    assert warned.err == _warning(child.pid) + "\n" + plain.err  # one line more, nothing else


def test_the_first_wait_runs_on_until_the_hub_takes_it_over_and_leaves_the_seconds_marker(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    """Two waits of one credential against a hub that ends the first when the second polls
    (§8.3). Both run in this process, so the first one's marker is rewritten to name the
    child, as it would name the first wait's own process."""
    first_polling, second_polling, first_ended = (threading.Event() for _ in range(3))
    polls: list[str] = []
    seen_by_second: list[dict[str, Any]] = []
    codes: list[int] = []

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        polls.append(seen.query)
        if len(polls) == 1:  # the first wait: held until another poll of the credential
            first_polling.set()
            second_polling.wait(20)
            return 200, {"items": [], "cursor": 0, "superseded": True}
        second_polling.set()
        first_ended.wait(20)
        seen_by_second.append(_read(joined))  # after the first has ended
        return 200, {"items": [EVENT], "cursor": 5}

    fake.routes[("GET", EVENTS)] = events

    def first() -> None:
        codes.append(cli.main(["wait", "--timeout", "30"]))
        first_ended.set()

    thread = threading.Thread(target=first, daemon=True)
    thread.start()
    assert first_polling.wait(20)
    own = _read(joined)
    assert own["pid"] == os.getpid()
    _mark(joined, child.pid, token=own["token"])  # the first wait, as another process
    assert not first_ended.is_set()  # it runs on: nothing but the hub ends it
    assert cli.main(["wait", "--timeout", "30"]) == session_module.EXIT_OK
    thread.join(20)
    out, err = capsys.readouterr()
    assert codes == [session_module.EXIT_SUPERSEDED]  # as before: the hub took it over
    assert _warning(child.pid) in err.splitlines()
    assert "maity: another `maity wait` of this credential took over; this one stops" in err
    assert [e["seq"] for e in json.loads(out)] == [5]
    # The first wait ended with exit 6 and left the marker alone: it named the second by then.
    assert len(seen_by_second) == 1 and seen_by_second[0]["pid"] == os.getpid()
    assert seen_by_second[0]["token"] != own["token"]
    assert not (joined / waitmark.WAIT_FILE).exists()  # the second removed its own at its end


def test_a_wait_taken_over_does_not_remove_the_marker_of_the_wait_that_took_over(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        _mark(joined, child.pid)  # a second wait starts while this one polls
        return 200, {"items": [], "cursor": 0, "superseded": True}

    fake.routes[("GET", EVENTS)] = events
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_SUPERSEDED
    assert "already running" not in capsys.readouterr().err
    assert _read(joined)["pid"] == child.pid and _read(joined)["token"] == "another-wait"


@pytest.mark.parametrize("end", ["events", "timeout", "error", "taken-over", "interrupted"])
def test_without_a_marker_nothing_is_warned_and_the_wait_leaves_one_only_while_it_runs(
    joined: Path,
    fake: fakehub.FakeHub,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    end: str,
) -> None:
    during: list[tuple[dict[str, Any], int, list[str]]] = []

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        path = joined / waitmark.WAIT_FILE
        if not during:
            names = sorted(p.name for p in joined.iterdir())
            mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else 0
            during.append((_read(joined), mode, names))
        if end == "events":
            return 200, {"items": [EVENT], "cursor": 5}
        if end == "error":
            return 403, {"error": {"code": "denied", "message": "denied"}}
        return 200, {"items": [], "cursor": 0, "superseded": end == "taken-over"}

    fake.routes[("GET", EVENTS)] = events
    if end == "interrupted":

        def interrupt(seconds: float) -> None:
            raise KeyboardInterrupt

        clock.sleep = interrupt  # type: ignore[method-assign]
    expected = {
        "events": session_module.EXIT_OK,
        "timeout": session_module.EXIT_TIMEOUT,
        "error": session_module.EXIT_ERROR,
        "taken-over": session_module.EXIT_SUPERSEDED,
        "interrupted": session_module.EXIT_INTERRUPTED,
    }[end]
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert "already running" not in capsys.readouterr().err
    assert during, "the hub was not asked"
    marker, mode, names = during[0]
    assert marker.get("pid") == os.getpid()  # there while the wait polls
    assert marker["start"] == waitmark.process(os.getpid())[1]
    assert marker["credential"] == state.credential_fingerprint(joined)
    assert isinstance(marker["until"], int) and marker["until"] >= int(time.time()) + 4
    assert sorted(marker) == ["credential", "pid", "start", "token", "until"]
    if sys.platform != "win32":
        assert mode == 0o600  # as state.json
    assert not [n for n in names if n.endswith(".tmp")]  # written whole, nothing left beside it
    assert not (joined / waitmark.WAIT_FILE).exists()  # removed at its end, whichever end


def test_a_wait_refused_for_its_arguments_neither_warns_nor_takes_the_marker(
    joined: Path, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    before = _mark(joined, child.pid)
    assert cli.main(["wait", "--timeout", "0"]) == session_module.EXIT_USAGE
    assert "already running" not in capsys.readouterr().err
    assert _read(joined) == before


def _stale(joined: Path, case: str, child: Child) -> None:
    if case == "process-gone":
        _mark(joined, _ended(), start=waitmark.process(os.getpid())[1])
    elif case == "pid-of-another-process-since":  # the PID runs, started at another time
        if waitmark.process(child.pid)[1] is None:
            pytest.skip("this system names no start of a process")
        _mark(joined, child.pid, start="1")
    elif case == "no-start-and-past-its-end":  # where no start is named (macOS): by the time
        _mark(joined, child.pid, start=None, until=int(time.time()) - 1)
    elif case == "no-start-and-no-end":
        _mark(joined, child.pid, start=None, until=None)
    elif case == "another-credential":
        _mark(joined, child.pid, credential="0" * 64)
    elif case == "this-process":
        _mark(joined, os.getpid())
    elif case == "no-pid":
        _mark(joined, 0)
    elif case == "pid-not-a-number":
        named = {**_mark(joined, child.pid), "pid": str(child.pid)}
        state.save_state(joined, named, waitmark.WAIT_FILE)
    elif case == "not-json":
        (joined / waitmark.WAIT_FILE).write_text("{", encoding="utf-8")
        (joined / waitmark.WAIT_FILE).chmod(0o600)
    elif case == "open-to-others":  # state the CLI refuses to read, as it refuses state.json
        if sys.platform == "win32":
            pytest.skip("POSIX modes")
        _mark(joined, child.pid)
        (joined / waitmark.WAIT_FILE).chmod(0o644)
    elif case == "a-link":
        if sys.platform == "win32":
            pytest.skip("links need rights on Windows")
        _mark(joined, child.pid)
        os.replace(joined / waitmark.WAIT_FILE, joined / "elsewhere.json")
        (joined / waitmark.WAIT_FILE).symlink_to(joined / "elsewhere.json")
    else:
        raise AssertionError(case)


@pytest.mark.parametrize(
    "case",
    [
        "process-gone",
        "pid-of-another-process-since",
        "no-start-and-past-its-end",
        "no-start-and-no-end",
        "another-credential",
        "this-process",
        "no-pid",
        "pid-not-a-number",
        "not-json",
        "open-to-others",
        "a-link",
    ],
)
def test_a_stale_or_unreadable_marker_warns_nothing_and_the_wait_runs(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    child: Child,
    case: str,
) -> None:
    _stale(joined, case, child)
    fake.events = [EVENT]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert [e["seq"] for e in json.loads(out)] == [5]
    assert "already running" not in err
    assert err == f"maity: #5 task_claimed\nmaity: {wait_module.WAIT_AGAIN}\n"  # as without one


def test_a_marker_without_a_start_counts_until_its_wait_must_have_ended(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    """Where the system names no start of a process (macOS), a running PID is taken for the
    wait only until the marker's `until`: the other half is the stale case above."""
    _mark(joined, child.pid, start=None, until=int(time.time()) + 600)
    fake.events = [EVENT]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    assert capsys.readouterr().err.splitlines()[0] == _warning(child.pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_a_state_directory_that_takes_no_marker_does_not_break_the_wait(
    joined: Path, fake: fakehub.FakeHub, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    """A read-only state directory (0500, files 0400): no marker can be written, and the wait
    runs to its timeout as before, with no warning and no error."""
    if os.geteuid() == 0:
        pytest.skip("root writes a read-only directory")
    files = [p for p in joined.iterdir() if p.is_file()]
    for path in files:
        path.chmod(0o400)
    joined.chmod(0o500)
    try:
        code = cli.main(["wait", "--timeout", "4"])
        names = sorted(p.name for p in joined.iterdir())
    finally:
        joined.chmod(0o700)
        for path in files:
            path.chmod(0o600)
    out, err = capsys.readouterr()
    assert code == session_module.EXIT_TIMEOUT and out == ""
    assert err == f"maity: {wait_module.WAIT_AGAIN_TIMEOUT}\n"
    assert names == sorted(p.name for p in files)  # nothing written, nothing left


def test_a_marker_that_cannot_be_replaced_does_not_break_the_wait(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    (joined / waitmark.WAIT_FILE).mkdir()  # nothing a wait wrote: neither read nor replaced
    fake.events = [EVENT]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    out, err = capsys.readouterr()
    assert [e["seq"] for e in json.loads(out)] == [5]
    assert err == f"maity: #5 task_claimed\nmaity: {wait_module.WAIT_AGAIN}\n"
    assert (joined / waitmark.WAIT_FILE).is_dir()
    assert not [p for p in joined.iterdir() if p.name.endswith(".tmp")]


def test_a_failing_look_at_the_process_warns_nothing(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    child: Child,
) -> None:
    """Whatever the system's answer about the process raises, the wait runs without a word."""
    _mark(joined, child.pid)

    def broken(pid: int) -> tuple[bool, str | None]:
        raise RuntimeError("no such call on this system")

    monkeypatch.setattr(waitmark, "process", broken)
    fake.events = [EVENT]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    assert capsys.readouterr().err == f"maity: #5 task_claimed\nmaity: {wait_module.WAIT_AGAIN}\n"


def test_process_tells_a_running_process_from_one_that_is_gone(child: Child) -> None:
    alive, start = waitmark.process(child.pid)
    assert alive
    assert waitmark.process(child.pid) == (alive, start)  # the same start every time it is read
    assert waitmark.process(os.getpid())[0]
    assert waitmark.process(_ended()) == (False, None)
    if sys.platform == "linux":
        assert start is not None and start.isdigit()


@pytest.mark.skipif(sys.platform != "linux", reason="/proc/<pid>/stat")
def test_process_reads_the_start_past_a_name_with_spaces_and_brackets_and_calls_a_zombie_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lines = {
        "4711": "4711 (a) b) c) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 987654 20\n",
        "4712": "4712 (maity) Z 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 987654 20\n",
    }
    real_open = open

    def fake_open(path: Any, *args: Any, **kwargs: Any) -> Any:
        name = str(path)
        if name.startswith("/proc/") and name.endswith("/stat"):
            source = tmp_path / "stat"
            source.write_text(lines[name.split("/")[2]], encoding="utf-8")
            return real_open(source, *args, **kwargs)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    assert waitmark.process(4711) == (True, "987654")
    assert waitmark.process(4712) == (False, None)
