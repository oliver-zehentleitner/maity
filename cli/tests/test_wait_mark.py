"""A second `maity wait` on the same credential warns before it starts, and starts anyway
(tsk-7xmh5117ntb5): the hub lets one long-poll per credential run, so the second ends the first
with exit 6. A wait writes `wait.json` beside its credential when it starts (`maity.waitmark`)
and never touches it again: a wait that ended is told by its process being gone, and a wait
that removed "its own" marker at its end could remove the marker of one that started in
between. A warning only, no lock. "Another process" here is a child the test starts and ends
itself, or one that has already ended; no real `maity wait` and no hub but the fake one."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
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
        **changed,
    }
    state.save_state(joined, data, waitmark.WAIT_FILE)
    return data


def _read(joined: Path) -> dict[str, Any]:
    return state.load_state(joined, waitmark.WAIT_FILE)


def _bytes(joined: Path) -> bytes:
    return (joined / waitmark.WAIT_FILE).read_bytes()


ENDS = ["events", "timeout", "error", "taken-over", "interrupted"]
EXIT = {
    "events": session_module.EXIT_OK,
    "timeout": session_module.EXIT_TIMEOUT,
    "error": session_module.EXIT_ERROR,
    "taken-over": session_module.EXIT_SUPERSEDED,
    "interrupted": session_module.EXIT_INTERRUPTED,
}


def _end_as(fake: fakehub.FakeHub, clock: Clock, end: str, asked: Callable[[], None]) -> int:
    """Make a `wait --timeout 4` end as `end` names, `asked` called at each of its polls (so
    after it has written its marker); the exit code that end has."""

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        asked()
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
    return EXIT[end]


class Successor:
    """A wait of the same credential that starts after the one under test, as another process
    (the child): its marker, published once at the moment a test chooses."""

    def __init__(self, joined: Path, pid: int) -> None:
        self.joined = joined
        self.pid = pid
        self.publishing = False
        self.published: bytes | None = None

    def publish(self) -> None:
        if self.published is not None or self.publishing:
            return
        self.publishing = True
        try:
            _mark(self.joined, self.pid)
        finally:
            self.publishing = False
        self.published = _bytes(self.joined)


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
    assert _read(joined) == during[0]  # and it stays as written when the wait has ended


def test_a_marker_with_a_key_this_build_does_not_write_is_read_as_any_other(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    """The first build of the marker wrote a `token` beside the rest; a key more changes nothing."""
    _mark(joined, child.pid, token="a-word-of-that-wait")
    fake.events = [EVENT]
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_OK
    assert capsys.readouterr().err.splitlines()[0] == _warning(child.pid)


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
    assert _read(joined)["pid"] == os.getpid()
    _mark(joined, child.pid)  # the first wait, as another process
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
    assert _read(joined) == seen_by_second[0]  # and the second left its own as it wrote it


def test_a_wait_taken_over_does_not_remove_the_marker_of_the_wait_that_took_over(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str], child: Child
) -> None:
    published: list[bytes] = []

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        _mark(joined, child.pid)  # a second wait starts while this one polls
        published.append(_bytes(joined))
        return 200, {"items": [], "cursor": 0, "superseded": True}

    fake.routes[("GET", EVENTS)] = events
    assert cli.main(["wait", "--timeout", "5"]) == session_module.EXIT_SUPERSEDED
    assert "already running" not in capsys.readouterr().err
    assert _read(joined)["pid"] == child.pid and [_bytes(joined)] == published


@pytest.mark.parametrize("end", ENDS)
def test_a_wait_that_ends_leaves_the_marker_of_a_wait_that_started_as_it_looked_at_its_own(
    joined: Path,
    fake: fakehub.FakeHub,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    child: Child,
    end: str,
) -> None:
    """The ordering a check followed by a removal loses in: the next wait publishes its marker
    after the ending wait has read the marker (and found its own) and before it removes or
    rewrites the file. Whatever the ending wait does to the marker once it polls is given that
    ordering here: a read is followed by the publication, a removal or a replacement preceded
    by it. A wait that does nothing to the marker leaves no such moment, and the next one
    publishes as it returns. Either way the next wait's marker is there afterwards, byte for
    byte."""
    successor = Successor(joined, child.pid)
    path = joined / waitmark.WAIT_FILE
    polling: list[bool] = []
    real_load, real_unlink, real_replace = state.load_state, Path.unlink, os.replace

    def read(state_dir: Path, name: str = state.STATE_FILE) -> dict[str, Any]:
        data = real_load(state_dir, name)
        if polling and name == waitmark.WAIT_FILE:
            successor.publish()  # right after the ending wait's look at the marker
        return data

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if polling and self == path:
            successor.publish()  # right before the ending wait's removal
        real_unlink(self, missing_ok=missing_ok)

    def replace(src: Any, dst: Any, **kwargs: Any) -> None:
        if polling and Path(os.fsdecode(dst)) == path:
            successor.publish()  # right before the ending wait's rewrite
        real_replace(src, dst, **kwargs)

    monkeypatch.setattr(state, "load_state", read)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(os, "replace", replace)
    expected = _end_as(fake, clock, end, lambda: polling.append(True))
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert polling, "the hub was not asked"
    polling.clear()
    successor.publish()  # the wait made no move on the marker: the next one starts as it ends
    assert successor.published is not None
    assert path.exists(), "the ending wait removed the marker of the wait that started after it"
    assert _bytes(joined) == successor.published
    assert "already running" not in capsys.readouterr().err


@pytest.mark.parametrize("end", ENDS)
def test_after_its_last_poll_a_wait_does_nothing_to_the_marker(
    joined: Path,
    fake: fakehub.FakeHub,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    child: Child,
    end: str,
) -> None:
    """The latest moment another wait can start before this one returns is when its loop has
    ended, whichever way. The marker published then is the same file afterwards (its bytes, its
    inode, its time of writing), and the ending wait neither read, wrote nor removed it."""
    successor = Successor(joined, child.pid)
    path = joined / waitmark.WAIT_FILE
    ended: list[os.stat_result] = []
    touched: list[str] = []
    real_poll = wait_module._poll
    real_load, real_save = state.load_state, state.save_state
    real_unlink, real_replace = Path.unlink, os.replace

    def poll(*args: Any, **kwargs: Any) -> int:
        try:
            return real_poll(*args, **kwargs)
        finally:
            successor.publish()
            ended.append(path.stat())

    def read(state_dir: Path, name: str = state.STATE_FILE) -> dict[str, Any]:
        if ended and name == waitmark.WAIT_FILE:
            touched.append("read")
        return real_load(state_dir, name)

    def save(state_dir: Path, data: dict[str, Any], name: str = state.STATE_FILE) -> Path:
        if ended and name == waitmark.WAIT_FILE:
            touched.append("written")
        return real_save(state_dir, data, name)

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if ended and self == path:
            touched.append("removed")
        real_unlink(self, missing_ok=missing_ok)

    def replace(src: Any, dst: Any, **kwargs: Any) -> None:
        if ended and Path(os.fsdecode(dst)) == path:
            touched.append("replaced")
        real_replace(src, dst, **kwargs)

    monkeypatch.setattr(wait_module, "_poll", poll)
    monkeypatch.setattr(state, "load_state", read)
    monkeypatch.setattr(state, "save_state", save)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(os, "replace", replace)
    expected = _end_as(fake, clock, end, lambda: None)
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert len(ended) == 1 and successor.published is not None
    assert touched == [], f"the ending wait's moves on the marker after its last poll: {touched}"
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns, after.st_size) == (
        ended[0].st_ino,
        ended[0].st_mtime_ns,
        ended[0].st_size,
    )
    assert _bytes(joined) == successor.published


@pytest.mark.parametrize("end", ENDS)
def test_without_a_marker_nothing_is_warned_and_the_wait_leaves_its_own_as_it_wrote_it(
    joined: Path,
    fake: fakehub.FakeHub,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    end: str,
) -> None:
    during: list[tuple[dict[str, Any], int, list[str], bytes]] = []

    def asked() -> None:
        path = joined / waitmark.WAIT_FILE
        if not during:
            names = sorted(p.name for p in joined.iterdir())
            mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else 0
            during.append((_read(joined), mode, names, _bytes(joined)))

    expected = _end_as(fake, clock, end, asked)
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert "already running" not in capsys.readouterr().err
    assert during, "the hub was not asked"
    marker, mode, names, written = during[0]
    assert marker.get("pid") == os.getpid()  # there while the wait polls
    assert marker["start"] == waitmark.process(os.getpid())[1]
    assert marker["credential"] == state.credential_fingerprint(joined)
    assert isinstance(marker["until"], int) and marker["until"] >= int(time.time()) + 4
    assert sorted(marker) == ["credential", "pid", "start", "until"]
    if sys.platform != "win32":
        assert mode == 0o600  # as state.json
    assert not [n for n in names if n.endswith(".tmp")]  # written whole, nothing left beside it
    assert _bytes(joined) == written  # never removed or rewritten, whichever end


@pytest.mark.parametrize("end", ["events", "timeout"])
def test_the_marker_a_wait_left_at_its_end_warns_the_next_wait_of_nothing(
    joined: Path,
    fake: fakehub.FakeHub,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    end: str,
) -> None:
    """A wait that ended leaves its marker, and its process is gone: stale to the next one."""
    expected = _end_as(fake, clock, end, lambda: None)
    assert cli.main(["wait", "--timeout", "4"]) == expected
    left = _read(joined)
    assert left["pid"] == os.getpid()
    assert "already running" not in capsys.readouterr().err
    # The next wait of this very process: the marker names it, not another one.
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert "already running" not in capsys.readouterr().err
    # As in use, the next wait is another process and the one that left the marker is gone.
    _mark(joined, _ended(), start=left["start"], until=left["until"])
    assert cli.main(["wait", "--timeout", "4"]) == expected
    assert "already running" not in capsys.readouterr().err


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


def test_wait_processes_end_the_first_with_6_and_say_nothing_after_a_stale_marker(
    joined: Path, clone: Path, fake: fakehub.FakeHub
) -> None:
    """Separate processes against the fake hub (tsk-4cwexgtqwm40): every marker here is the one
    a wait wrote itself. A wait that ended leaves a stale marker that warns nothing; a second
    wait warns and starts, and the first ends with exit 6."""
    lock = threading.Lock()
    polls = 0
    first_polling, second_polling, first_done = (threading.Event() for _ in range(3))
    markers: list[dict[str, Any]] = []

    def events(seen: fakehub.Seen) -> tuple[int, Any]:
        nonlocal polls
        with lock:
            polls += 1
            number = polls
            markers.append(_read(joined))
        if number == 2:
            first_polling.set()
            second_polling.wait(30)
            return 200, {"items": [], "cursor": 0, "superseded": True}
        if number == 3:
            second_polling.set()
            first_done.wait(30)
        cursor = 5 + 5 * number
        return 200, {"items": [{"seq": cursor, "kind": "task_claimed"}], "cursor": cursor}

    fake.routes[("GET", EVENTS)] = events
    src = Path(cli.__file__).resolve().parents[1]
    runner = Path(__file__).resolve().parents[1] / "runner" / "src"
    # Only the test's own state, which belongs to the fake hub.
    env = {
        **os.environ,
        "MAITY_STATE_DIR": str(joined),
        "PYTHONPATH": os.pathsep.join([str(src), str(runner)]),
    }
    procs: list[subprocess.Popen[str]] = []

    def start() -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [sys.executable, "-m", "maity", "wait", "--timeout", "30"],
            cwd=clone,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        procs.append(proc)
        return proc

    try:
        previous = start()
        _, previous_err = previous.communicate(timeout=20)
        assert previous.returncode == 0, previous_err
        assert _read(joined)["pid"] == previous.pid

        first = start()
        assert first_polling.wait(20)
        second = start()
        first_out, first_err = first.communicate(timeout=20)
        first_done.set()
        second_out, second_err = second.communicate(timeout=20)

        assert first.returncode == 6, first_err
        assert first_out == ""
        assert "another `maity wait` of this credential took over; this one stops" in first_err
        assert "already running" not in first_err  # the previous wait's marker was stale
        assert second.returncode == 0, second_err
        assert second_err.splitlines()[0] == _warning(first.pid)
        assert second_err.count("already running") == 1
        assert [e["seq"] for e in json.loads(second_out)] == [20]
        assert _read(joined)["pid"] == second.pid

        again = start()
        again_out, again_err = again.communicate(timeout=20)
        assert again.returncode == 0, again_err
        assert "already running" not in again_err  # the second wait has ended: stale too
        assert [e["seq"] for e in json.loads(again_out)] == [25]
        assert [m["pid"] for m in markers] == [p.pid for p in procs]
    finally:
        second_polling.set()
        first_done.set()
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=20)
