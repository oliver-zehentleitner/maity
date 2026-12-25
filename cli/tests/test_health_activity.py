"""Placement health, runner part 1a (docs/api.md §15.14, tsk-z23zf1bb41qy): a supervised run's
activity read from its output, and `run` and `last_activity_at` for a hub whose placements
carry `health`."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, supervisor
from test_supervisor import Clock, placement, recorded, settle, states, world  # noqa: F401

from maity import hub
from maity.runner import loop

NAME, PID = "maity_maity_agent-3", "plc-0003"
HEALTH = {"flapping": False, "settings": {}}
RESTART = {"initial": 1, "factor": 2, "max": 4, "crash_window": 60, "crash_cap": 3,
           "quick_exit": 10}  # fmt: skip


class Pane:
    """The loop's stdout as a pipe, as the tmux pane is a terminal: what reached it, and when.
    `paused`: nothing reads it until `take`, so a write to it blocks once the pipe is full."""

    def __init__(self, paused: bool = False) -> None:
        self.read_end, self.write_end = os.pipe()
        self.buffer = os.fdopen(self.write_end, "wb", closefd=False)  # buffered, as stdout's
        self.got: list[tuple[float, bytes]] = []
        self.reader: threading.Thread | None = None
        if not paused:
            self.resume()

    def resume(self) -> None:
        """Someone reads the pane (again)."""
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    def fileno(self) -> int:
        return self.write_end

    def write(self, text: str) -> int:
        written = self.buffer.write(text.encode())
        self.buffer.flush()
        return written

    def flush(self) -> None:
        self.buffer.flush()

    def _drain(self) -> None:
        while chunk := os.read(self.read_end, 65536):
            self.got.append((time.monotonic(), chunk))

    def text(self) -> bytes:
        time.sleep(0.2)  # the drain thread catches up
        return b"".join(chunk for _, chunk in self.got)

    def close(self) -> None:
        self.buffer.close()
        os.close(self.write_end)
        if self.reader is not None:
            self.reader.join(5)
        os.close(self.read_end)


@pytest.fixture
def pane() -> Any:
    """A drained pane; the test puts it in place of `sys.stdout` itself, since pytest's own
    capture puts its stream back there once the fixtures are set up."""
    made = Pane()
    yield made
    made.close()


def _in_thread(call: Any, within: float) -> Any:
    """`call()`'s result, or a failure when it has not returned `within` seconds."""
    result: list[Any] = []
    worker = threading.Thread(target=lambda: result.append(call()), daemon=True)
    worker.start()
    worker.join(within)
    assert result, f"did not return within {within} s"
    return result[0]


# --- the loop --------------------------------------------------------------------------------


def test_a_partial_line_reaches_the_pane_before_the_run_exits(
    tmp_path: Path, pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdout", pane)
    act = loop.Activity(str(tmp_path / "activity.json"))
    script = "printf 'progress 1/2'; sleep 1.5; printf ' done'"
    assert _in_thread(lambda: loop._run(["sh", "-c", script], {}, activity=act), 15) == 0
    ended = time.monotonic()
    assert pane.text() == b"progress 1/2 done" and act.last is not None
    first = next(at for at, chunk in pane.got if b"progress 1/2" in chunk)
    assert ended - first >= 1.0  # passed on as it came, not at the exit


def test_output_is_never_parsed_so_a_deeply_nested_line_cannot_stop_the_pump(
    tmp_path: Path, pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewers' probe: a line of 20,000 brackets, then more than a pipe holds. A pump
    that died on it would leave the pipe full and the run blocked for ever."""
    monkeypatch.setattr(sys, "stdout", pane)
    act = loop.Activity(str(tmp_path / "activity.json"))
    script = ("python3 -c \"import sys; sys.stdout.write('[' * 20000 + ']' * 20000 + '\\n'"
              " + 'x' * 131072); sys.stdout.flush()\"")  # fmt: skip
    assert _in_thread(lambda: loop._run(["sh", "-c", script], {}, activity=act), 20) == 0
    assert len(pane.text()) == 40001 + 131072


def test_no_pump_of_a_turn_outlasts_it(
    tmp_path: Path, pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover of the turn holds the pipe and writes after the harness exited: nothing of
    it reaches the pane or the activity once the turn is over."""
    monkeypatch.setattr(sys, "stdout", pane)
    act = loop.Activity(str(tmp_path / "activity.json"))
    script = "(sleep 2; echo late) & echo early"
    assert _in_thread(lambda: loop._run(["sh", "-c", script], {}, activity=act), 15) == 0
    last = act.last
    time.sleep(2.5)
    assert pane.text() == b"early\n" and act.last == last


SEQ = b"".join(b"%d\n" % i for i in range(1, 200001))  # `seq 1 200000`: 1.3 MB, in order


def _pumps() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith("maity-pump") and t.is_alive()]


@pytest.mark.parametrize("reaped", [False, True])
def test_a_paused_pane_holds_the_turn_and_then_gets_every_byte_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reaped: bool
) -> None:
    """Nobody reads the pane: a write to it blocks. The turn does not return while it is
    paused, as when the harness wrote to the pane itself. Once it is read again, every byte
    arrives in order, the turn returns, and no thread of it is left."""
    pane = Pane(paused=True)
    monkeypatch.setattr(sys, "stdout", pane)
    act = loop.Activity(str(tmp_path / "activity.json"))
    argv = ["seq", "1", "200000"]
    result: list[int] = []

    def run() -> int:
        if reaped:
            return loop._run_reaped(argv, {}, activity=act)
        return loop._run(argv, {}, activity=act)

    worker = threading.Thread(target=lambda: result.append(run()), daemon=True)
    try:
        worker.start()
        worker.join(2.0)
        assert worker.is_alive() and not result  # held by the paused pane
        pane.resume()
        worker.join(15)
        assert result == [0]
        assert not _pumps()
        assert pane.text() == SEQ
    finally:
        monkeypatch.undo()
        pane.close()


@pytest.mark.parametrize("kind", ["file", "pipe"])
def test_redirected_stdout_without_procfs_gets_every_byte_and_the_loops_lines_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The loop's stdout is a regular file or a pipe, and there is no /proc: the harness's
    output still goes there whole and in order, and the loop's own next line follows it
    rather than writing over it."""
    real_open = os.open

    def no_proc(path: Any, *args: Any, **kwargs: Any) -> int:
        if str(path).startswith("/proc"):
            raise FileNotFoundError(path)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", no_proc)
    act = loop.Activity(str(tmp_path / "activity.json"))
    file = tmp_path / "pane.txt"
    out: Any = open(file, "w", encoding="utf-8") if kind == "file" else Pane()  # noqa: SIM115
    monkeypatch.setattr(sys, "stdout", out)
    try:
        code = _in_thread(lambda: loop._run(["seq", "1", "200000"], {}, activity=act), 15)
        print("maity loop: next", flush=True)
    finally:
        monkeypatch.undo()
        if kind == "file":
            out.close()
    want = SEQ + b"maity loop: next\n"
    try:
        assert code == 0
        assert (file.read_bytes() if kind == "file" else out.text()) == want
    finally:
        if kind == "pipe":
            out.close()


def test_an_ordinary_exit_27_is_run_again_as_any_exit(tmp_path: Path) -> None:
    codes = [27, 0]
    ran: list[list[str]] = []

    def run(argv: list[str], env: dict[str, str]) -> int:
        ran.append(argv)
        return codes.pop(0)

    the_loop = loop.Loop({"first": ["first"], "again": ["again"], "restart": RESTART}, run,
                         lambda: (0, "", ""), sleep=lambda s: None, log=lambda _: None,
                         activity=loop.Activity(str(tmp_path / "activity.json")))  # fmt: skip
    assert the_loop.turn(["first"]) is None
    assert ran == [["first"], ["again"]] and len(the_loop.crashes) == 1


def test_the_loop_counts_each_break_between_runs(tmp_path: Path) -> None:
    file = tmp_path / "activity.json"
    spec = {"first": ["first"], "again": ["again"], "restart": RESTART}
    ran: list[dict[str, Any]] = []
    seen: list[dict[str, Any]] = []

    def run(argv: list[str], env: dict[str, str]) -> int:
        ran.append(json.loads(file.read_text()))
        return 0

    def wait() -> tuple[int, str, str]:
        seen.append(json.loads(file.read_text()))
        if len(seen) == 3:
            raise SystemExit  # enough
        return (3, "", "") if len(seen) == 2 else (0, f'{{"seq": {len(seen)}}}', "")

    the_loop = loop.Loop(spec, run, wait, sleep=lambda s: None, log=lambda _: None,
                         activity=loop.Activity(str(file)))  # fmt: skip
    with pytest.raises(SystemExit):
        the_loop.main()
    assert [(r["run"], r["waits"]) for r in ran] == [("open", 0), ("open", 1)]
    # A wait that timed out and starts again is the same break, not a new one.
    assert [(s["run"], s["waits"]) for s in seen] == [("waiting", 1), ("waiting", 2),
                                                      ("waiting", 2)]  # fmt: skip
    assert set(ran[0]) == {"run", "last_activity_at", "waits"}


def test_the_activity_file_is_written_through_no_planted_link(tmp_path: Path) -> None:
    tmp_path = tmp_path / "agent"
    tmp_path.mkdir()
    file = tmp_path / "activity.json"
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (tmp_path / "activity.json.new").symlink_to(victim)  # the name the first version used
    act = loop.Activity(str(file))
    act.state("open")
    assert victim.read_text() == "keep" and json.loads(file.read_text())["run"] == "open"
    file.unlink()
    file.symlink_to(victim)  # a link in the file's own place is replaced, never followed
    act.state("waiting")
    assert victim.read_text() == "keep" and not file.is_symlink()
    assert json.loads(file.read_text())["run"] == "waiting"
    assert sorted(os.listdir(tmp_path)) == ["activity.json", "activity.json.new", "victim.txt"]


# --- the supervisor --------------------------------------------------------------------------


def _running(sup: Any, clock: Clock, *ps: dict[str, Any]) -> None:
    for p in ps:
        recorded(sup.cfg, int(p["id"][-1]))
    sup.update(list(ps))
    settle(sup)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    assert all(sup.records[p["id"]].state == "running" for p in ps)


def _activity(sup: Any, pid: str, text: str) -> None:
    files = sup.targets["local"].agent_files / "agents" / pid
    files.mkdir(parents=True, exist_ok=True)
    (files / adapters.ACTIVITY_FILE).write_text(text)


def _file(run: str, at: float | None, waits: int = 0) -> str:
    return json.dumps({"run": run, "last_activity_at": at, "waits": waits})


def _of(reports: Any, pid: str) -> list[dict[str, Any]]:
    return [b for p, b in reports.sent if p == pid]


def test_run_and_activity_go_only_to_a_hub_whose_placements_carry_health(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, _, reports, clock, logs = world
    _running(sup, clock, placement())
    assert all("run" not in b and "last_activity_at" not in b for _, b in reports.sent)
    _activity(sup, PID, _file("open", clock.now - 5))
    sup.update([placement(health=HEALTH)])
    sup.tick()
    body = reports.sent[-1][1]
    assert body["run"] == "open" and body["last_activity_at"] == supervisor.stamp(clock.now - 5)
    noted = len(logs)
    # Activity alone: read at most every ACTIVITY_READ, reported at most once a minute.
    _activity(sup, PID, _file("open", clock.now + 20))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    assert reports.sent[-1][1] is body
    _activity(sup, PID, _file("waiting", clock.now, 1))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    assert reports.sent[-1][1]["run"] == "waiting" and len(logs) == noted  # no log line for it


def test_a_short_wait_between_two_reads_is_reported_and_the_next_run_follows(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    """The reviewers' probe: the loop waited and opened the next run between two reads. The
    hub still gets `waiting`, then `open`, so it opens a new run."""
    sup, _, reports, clock, _ = world
    _running(sup, clock, placement(health=HEALTH))
    _activity(sup, PID, _file("open", clock.now))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    _activity(sup, PID, _file("open", clock.now, 1))  # one break since, not seen as such
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    sup.tick()
    runs = [b["run"] for b in _of(reports, PID) if "run" in b]
    assert runs == ["open", "waiting", "open"]


def test_a_held_waiting_goes_before_the_next_open_until_the_hub_takes_it(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, _, reports, clock, _ = world
    _running(sup, clock, placement(health=HEALTH))
    _activity(sup, PID, _file("open", clock.now))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    reports.fail = [hub.HubError("down", status=None) for _ in range(3)]  # no answer, 3 times
    _activity(sup, PID, _file("open", clock.now, 1))
    for _ in range(3):
        clock.now += supervisor.ACTIVITY_READ
        sup.tick()
    assert sup.records[PID].run == "waiting" and sup.records[PID].run_next == "open"
    assert not reports.fail
    sup.tick()
    sup.tick()
    runs = [b["run"] for b in _of(reports, PID) if "run" in b]
    assert runs[-2:] == ["waiting", "open"]


def test_a_waiting_report_that_failed_still_goes_before_the_next_open(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    """The loop waited, and the report of it met no answer; by the next read the next run has
    opened. The hub still gets `waiting` first, then `open`, so it opens a new run."""
    sup, _, reports, clock, _ = world
    _running(sup, clock, placement(health=HEALTH))
    _activity(sup, PID, _file("open", clock.now))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    _activity(sup, PID, _file("waiting", clock.now, 1))
    reports.fail = [hub.HubError("down", status=None)]
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()  # `waiting` read, its report not taken
    assert not reports.fail
    _activity(sup, PID, _file("open", clock.now, 1))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    sup.tick()
    runs = [b["run"] for b in _of(reports, PID) if "run" in b]
    assert runs == ["open", "waiting", "open"]


def test_the_open_queued_behind_a_failed_waiting_report_keeps_its_own_time(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    """The `open` read while a `waiting` is held goes to the hub with the time the loop gave
    it, not the waiting's."""
    sup, _, reports, clock, _ = world
    _running(sup, clock, placement(health=HEALTH))
    _activity(sup, PID, _file("open", clock.now))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    waited = clock.now
    _activity(sup, PID, _file("waiting", waited, 1))
    reports.fail = [hub.HubError("down", status=None)]
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()  # `waiting` read, its report not taken
    opened = clock.now
    _activity(sup, PID, _file("open", opened, 1))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    sup.tick()
    sent = [(b["run"], b["last_activity_at"]) for b in _of(reports, PID) if "run" in b]
    assert sent[-2:] == [("waiting", supervisor.stamp(waited)), ("open", supervisor.stamp(opened))]


@pytest.mark.parametrize("bad", ["NaN", "-Infinity", "-1e20", "1e400", '"soon"', "true"])
def test_a_bad_time_in_one_placements_file_leaves_the_others_reports_intact(
    world: Any, bad: str  # noqa: F811 - test_supervisor's fixture
) -> None:
    """The reviewers' probe: the file is the agents', and one placement's must never stop the
    reports of another."""
    sup, _, reports, clock, _ = world
    good = placement(4, health=HEALTH)
    _running(sup, clock, placement(health=HEALTH), good)
    _activity(sup, PID, '{"run": "open", "last_activity_at": ' + bad + ', "waits": 0}')
    at = clock.now - 5
    _activity(sup, "plc-0004", _file("open", at))
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    assert _of(reports, "plc-0004")[-1]["run"] == "open"
    assert _of(reports, "plc-0004")[-1]["last_activity_at"] == supervisor.stamp(at)
    assert all(b.get("last_activity_at") is None for b in _of(reports, PID))
    assert sup.records[PID].activity_at is None


def test_a_record_whose_report_cannot_be_built_leaves_the_others_reports_intact(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    """However a bad time got onto a record (a saved record from before the strict read),
    building its report never stops the batch, and the time is dropped from the record."""
    sup, _, reports, clock, logs = world
    _running(sup, clock, placement(health=HEALTH), placement(4, health=HEALTH))
    sent = len(reports.sent)
    sup.records[PID].activity_at = float("nan")
    sup.records["plc-0004"].activity_at = clock.now - 5
    sup.tick()
    assert [p for p, _ in reports.sent[sent:]] == ["plc-0004"]
    assert any("report for plc-0003 not built" in line for line in logs)
    assert sup.records[PID].activity_at is None
    noted = len(logs)
    sup.tick()  # as it was last reported: nothing new to send, nothing logged again
    assert len(logs) == noted


def test_only_a_well_formed_activity_file_is_taken() -> None:
    now = 1_800_000_000.0
    read = supervisor._activity_read
    assert read({"run": "open", "last_activity_at": now - 1, "waits": 2}, now) == (
        "open", now - 1, 2)  # fmt: skip
    assert read({"run": "waiting", "last_activity_at": now + 99, "waits": 0}, now) == (
        "waiting", now, 0)  # fmt: skip
    assert read({"run": "open", "last_activity_at": None, "waits": 0}, now) == ("open", None, 0)
    bads: list[Any] = [
        None, [], {"run": "open", "last_activity_at": now, "waits": 0, "tool_since": None},
        {"run": "closed", "last_activity_at": now, "waits": 0},
        {"run": "open", "last_activity_at": now, "waits": -1},
        {"run": "open", "last_activity_at": now, "waits": True},
        {"run": "open", "last_activity_at": now, "waits": 2**31},
        {"run": "open", "last_activity_at": float("nan"), "waits": 0},
        {"run": "open", "last_activity_at": -1e20, "waits": 0},
        {"run": "open", "last_activity_at": 1.0, "waits": 0},
        {"run": "open", "last_activity_at": 10**400, "waits": 0},
    ]  # fmt: skip
    for bad in bads:
        assert read(bad, now) is None


def test_an_earlier_runs_activity_file_is_cleared_at_a_start(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, _, _, clock, _ = world
    _activity(sup, PID, _file("waiting", clock.now - 999, 7))
    file = sup.targets["local"].agent_files / "agents" / PID / adapters.ACTIVITY_FILE
    _running(sup, clock, placement(health=HEALTH))
    assert not file.exists()
    rec = sup.records[PID]
    assert rec.waits == 0 and rec.run is None  # nothing of the earlier run taken


def test_an_earlier_runs_activity_file_that_cannot_be_removed_is_not_trusted(
    world: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811 - test_supervisor's fixture
) -> None:
    """The removal at the start fails (on the agents' side, `rm` answers non-zero): what the
    file says belongs to an earlier run, so nothing of it is reported for this one."""
    sup, _, reports, clock, logs = world
    real = supervisor.Supervisor._clear_agent_file

    def refused(path: Path, target: Any) -> bool:
        if path.name == adapters.ACTIVITY_FILE:
            return False  # as `rm -f` answering non-zero: the file stays
        result: bool = real(path, target)
        return result

    monkeypatch.setattr(supervisor.Supervisor, "_clear_agent_file", staticmethod(refused))
    _activity(sup, PID, _file("waiting", clock.now - 30, 7))
    file = sup.targets["local"].agent_files / "agents" / PID / adapters.ACTIVITY_FILE
    _running(sup, clock, placement(health=HEALTH))
    assert file.exists()
    for _ in range(2):
        clock.now += supervisor.ACTIVITY_READ
        sup.tick()
    assert all(b.get("run") is None and b.get("last_activity_at") is None
               for b in _of(reports, PID))  # fmt: skip
    assert len([line for line in logs if "activity.json" in line]) == 1


def test_an_exit_27_of_a_supervised_session_is_an_ordinary_exit(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, backend, reports, clock, _ = world
    _running(sup, clock, placement())
    backend.exit(NAME, 27)
    sup.tick()
    assert states(reports)[-1] == ("exited", None, None)
    assert sup.records[PID].hung_exits == [] and not sup.records[PID].resume
