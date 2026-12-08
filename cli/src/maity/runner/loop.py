"""The supervised loop (runner design §6.2): `python -m maity.runner.loop --spec FILE`.

Runs the harness headless with the start prompt, then waits for the agent's next event with
`maity wait --keep-cursor` (the agent's own credential; no model tokens while idle), lets a
burst settle, and runs the harness again, whose `maity resume` lists the event as unread.

Exit codes the runner maps (§15.7): 20 the agent's credential is revoked
(`agent_credential_revoked`), 21 runs keep ending without progress (`crash_loop`,
`hot_loop`), 22 the harness stopped for its provider's limit (`rate_limited`, with the
harness's own exit code in the spec's `limit.file`), 23 the same after at least one run of
this loop had ended cleanly, which starts the runner's backoff row over, 24 and 25 the
workspace folder in the spec (agy's, §15.5) refused before a run (`workspace_in_use` with
`workspace_not_bare`, `workspace_in_repository`). Which exits mean a
limit is the adapter's `limit` in the spec, and only a signal verified on a real run of that
harness goes there; without one, a limit is an ordinary non-zero exit. A run that ends
within `quick_exit` without the event having been acknowledged counts toward `crash_cap`
within `crash_window`, with the runner's backoff between runs.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import random
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import restart
from .folder import Refused as FolderRefused
from .folder import check_folder as folder_check

WAIT_TIMEOUT = 600
SETTLE = 15.0
# After a reaped turn ends, how long the turn's own process group gets to exit on SIGTERM
# before SIGKILL, and how often it is checked.
REAP_GRACE = 5.0
REAP_POLL = 0.1
# The hard bound on one reaped turn: a harness that keeps running while it reports idle or
# waits on a background task never reaches cleanup on its own, so the loop stops and reaps it
# after this long. A turn that runs past it is ended and reaped (EXIT_TURN), not run again,
# and the loop waits for the next event. The spec may lower it with `turn_timeout`.
TURN_TIMEOUT = 3600.0
EXIT_REVOKED = 20
EXIT_HOT_LOOP = 21
EXIT_RATE_LIMITED = 22
EXIT_RATE_LIMITED_AFTER_CLEAN = 23
# The workspace folder refused before a run (folder.check_folder), by its detail.
EXIT_FOLDER = {"workspace_not_bare": 24, "workspace_in_repository": 25}
# A reaped turn that ran past its bound and was ended (TURN_TIMEOUT). `Loop.turn` neither
# runs it again nor counts it: a turn that long is past `quick_exit`, so a counted retry would
# reset the crash count and never reach the cap. The loop waits for the next event instead.
EXIT_TURN = 26
ACTIVITY_EVERY = 10.0  # output alone rewrites the activity file at most this often
POLL = 1.0  # how often a running turn is checked against its bound
CHUNK = 65536  # the most of the harness's output passed on to the pane at once
PANE_HELD = 262144  # output held for a pane that takes none now; past it, output is dropped
PUMP_POLL = 0.2  # how often a pump waiting for output checks whether its turn has ended
JOIN = 1.0  # how long the end of a turn waits for the last output before the pump stops
# Whether the pump can wait on its pipe with a timeout (`select` takes pipes on POSIX only).
WAITS_ON_PIPES = sys.platform != "win32"


@dataclass
class Activity:
    """What the loop tells the runner about its runs (§15.14), in the spec's `activity` file:
    `run` (`open` while a run is, `waiting` while the loop waits for an event), the time of the
    latest output or loop call, and `waits`, how many times a run ended and the loop went to
    wait, so a break the runner did not see between two reads is still counted. The output's
    content is never read: any of it is activity."""

    path: str | None = None
    now: Callable[[], float] = time.time
    run: str = "open"
    last: float | None = None
    waits: int = 0
    written: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @classmethod
    def of(cls, spec: dict[str, Any]) -> Activity:
        path = spec.get("activity")
        return cls(path if isinstance(path, str) and path else None)

    def write(self, force: bool = False) -> None:
        """The file, replaced whole: written to a new temporary file in the same folder
        (created exclusively, never through a link) and renamed over it, so the runner reads
        the last complete one and no planted name redirects the write. The caller holds the
        lock."""
        now = self.now()
        if self.path is None or (not force and now - self.written < ACTIVITY_EVERY):
            return
        self.written = now
        data = {"run": self.run, "last_activity_at": self.last, "waits": self.waits}
        folder, name = os.path.split(self.path)
        try:
            fd, temp = tempfile.mkstemp(prefix=f".{name}.", suffix=".new", dir=folder or ".")
        except OSError:  # the runner then reads the last one, or none
            return
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(temp, self.path)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp)

    def state(self, run: str) -> None:
        with self.lock:
            if run == "waiting" and self.run != "waiting":
                self.waits += 1
            self.run, self.last = run, self.now()
            self.write(force=True)

    def seen(self) -> None:
        """Output came from the run."""
        with self.lock:
            self.last = self.now()
            self.write()


def check_folder(folder: str) -> None:
    """The supervisor's check before a start (folder.check_folder), here as the agents'
    user the loop runs as, through the same listing: agy loads what lies in the folder and
    above it, and a run of the agent may have put something there since the last check."""
    folder_check(Path(folder))


@dataclass
class Loop:
    spec: dict[str, Any]
    run: Callable[[list[str], dict[str, str]], int]
    wait: Callable[[], tuple[int, str, str]]  # (exit code, stdout, stderr)
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic
    rand: Callable[[], float] = random.random
    crashes: list[float] = field(default_factory=list)
    clean: bool = False  # a run of this loop ended cleanly: a later limit is not "in a row"
    log: Callable[[str], None] = lambda line: print(f"maity loop: {line}", flush=True)
    check: Callable[[str], None] = check_folder
    activity: Activity = field(default_factory=Activity)

    def policy(self) -> restart.Restart:
        return restart.Restart(**self.spec["restart"])

    def count(self, started: float, ended: float) -> int | None:
        """One run that made no progress: back off, or stop at the cap (EXIT_HOT_LOOP)."""
        decision = restart.on_exit(self.policy(), self.crashes, started, ended, self.rand)
        self.crashes = decision.crashes
        if decision.crash_loop:
            self.log(f"{len(self.crashes)} runs ended without progress; stopping")
            return EXIT_HOT_LOOP
        if decision.retry_at is not None:
            self.sleep(max(0.0, decision.retry_at - ended))
        return None

    def limited(self, code: int) -> bool:
        """Whether exit `code` is the harness's provider limit, by the adapter's verified
        signal; if so, the harness's own code goes to the spec's file for the runner (no
        reset time: none is read until a real run shows where a harness names it)."""
        limit = self.spec.get("limit") or {}
        if code not in (limit.get("exit_codes") or []):
            return False
        self.log("the harness stopped for its provider's limit")
        try:
            if limit.get("file"):
                with open(limit["file"], "w", encoding="utf-8") as fh:
                    json.dump({"exit_code": code}, fh)
        except OSError as exc:  # still a limit: the runner then reports no exit code
            self.log(f"cannot record the limit's exit code: {exc}")
        return True

    def refused(self) -> int | None:
        """Before every run: the spec's workspace folder as the supervisor checks it before a
        start; its EXIT_FOLDER code when it is refused, with the entries named in the log
        (names only, never what they hold), nothing deleted."""
        folder = self.spec.get("folder")
        if not isinstance(folder, str) or not folder:
            return None
        try:
            self.check(folder)
        except FolderRefused as refused:
            self.log(f"{refused.reason}/{refused.detail}: {refused.why or ''}; stopping")
            return EXIT_FOLDER.get(refused.detail or "", EXIT_FOLDER["workspace_not_bare"])
        return None

    def turn(self, argv: list[str]) -> int | None:
        """Headless runs until one ends cleanly, each after the folder check (`refused`). A
        non-zero exit counts against the cap and is run again after the backoff, without
        waiting for a new event: the work it was doing is still there. A turn ended at its time
        limit (EXIT_TURN) is the exception: it is not run again and not counted, and the loop
        goes back to waiting for the next event. A clean run does not count, however short: a
        quick answer to an event is progress."""
        while True:
            refused = self.refused()
            if refused is not None:
                return refused
            started = self.now()
            self.activity.state("open")
            code = self.run(argv, self.spec.get("env") or {})
            if code == 0:
                self.clean = True
                return None
            if code == EXIT_TURN:
                # Ended at its bound and reaped: no retry and no crash count, since a turn that
                # long is past `quick_exit` and would reset the count, so the retries would have
                # no cap. The loop waits for the next event instead.
                self.log("the turn hit its time limit and was ended; waiting for the next event")
                return None
            self.log(f"the run exited {code}")
            if self.limited(code):
                return EXIT_RATE_LIMITED_AFTER_CLEAN if self.clean else EXIT_RATE_LIMITED
            stop = self.count(started, self.now())
            if stop is not None:
                return stop
            argv = self.spec["again"]

    def main(self) -> int:
        stop = self.turn(self.spec["first"])
        if stop is not None:
            return stop
        handed: int | None = None  # the seq of the event the last run was started for
        failures = 0
        while True:
            self.activity.state("waiting")
            code, out, err = self.wait()
            if code == 3:
                continue
            if code == 0:
                failures = 0
                seq = _seq(out)
                if handed is not None and seq is not None and seq <= handed:
                    # The run ended without acknowledging its event: no progress (§6.2).
                    stop = self.count(self.now(), self.now())
                    if stop is not None:
                        return stop
                else:
                    self.sleep(SETTLE)  # a burst of events costs one run
                handed = seq if seq is not None else handed
                stop = self.turn(self.spec["again"])
                if stop is not None:
                    return stop
                continue
            if "credential_revoked" in err:
                self.log("the agent's credential was revoked; stopping")
                return EXIT_REVOKED
            # 6 (another wait of this clone), or the hub unreachable: back off, not counted.
            failures = min(failures + 1, 6)  # 2^6 > 60: the cap, without growing the power
            self.sleep(self.rand() * min(60.0, 2.0**failures))


def _seq(out: str) -> int | None:
    try:
        event = json.loads(out)
    except ValueError:
        return None
    seq = event.get("seq") if isinstance(event, dict) else None
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else None


def _pane() -> int | None:
    """The loop's stdout (the tmux pane) opened anew for writing without ever blocking: its
    terminal by name, or the same pipe through /proc. It is an open file of its own, so the
    loop's own lines to stdout still block as before. None where it cannot be opened so: the
    run's output is then not shown, and still noted as activity."""
    try:
        fd = sys.stdout.fileno()
        path = os.ttyname(fd) if os.isatty(fd) else f"/proc/self/fd/{fd}"
        flags = os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC
        return os.open(path, flags)  # O_APPEND: a file in its place is added to, not written over
    except (AttributeError, OSError, ValueError):
        return None


def _pump(stream: Any, activity: Activity, stop: threading.Event) -> None:
    """The harness's output, stdout and stderr together, passed on to the pane as each chunk
    comes (a line not yet ended included), each chunk noted as activity. Its content is never
    read. It never blocks: it waits only in `select`, at most PUMP_POLL, and writes to the
    pane without blocking (`_pane`). What the pane does not take at once is held, at most
    PANE_HELD bytes, and the rest dropped. Ends at the end of the output once what is held
    went out, or as soon as `stop` is set: the turn is over, and nothing held, and nothing a
    leftover of the turn writes later, reaches the pane or the activity."""
    if not WAITS_ON_PIPES:
        _pump_plain(stream, activity, stop)
        return
    fd, pane = stream.fileno(), _pane()
    held, reading = bytearray(), True

    def forward() -> None:
        nonlocal pane
        if pane is None or not held:
            return
        try:
            del held[: os.write(pane, held)]
        except BlockingIOError:  # the pane takes nothing now: held, up to PANE_HELD
            pass
        except OSError:  # the pane is gone: the run is still read
            os.close(pane)
            pane = None
            held.clear()

    try:
        while not stop.is_set() and (reading or (held and pane is not None)):
            try:
                ready, writable, _ = select.select(
                    [fd] if reading else [], [pane] if held and pane is not None else [], [],
                    PUMP_POLL,
                )  # fmt: skip
            except (OSError, ValueError):  # closed under it: the turn is over
                return
            if stop.is_set():
                return
            if writable:
                forward()
            if not ready:
                continue
            try:
                chunk = os.read(fd, CHUNK)
            except OSError:
                return
            if not chunk:
                reading = False
                continue
            activity.seen()
            if pane is not None:
                held += chunk[: max(0, PANE_HELD - len(held))]
                forward()
    finally:
        if pane is not None:
            os.close(pane)


def _pump_plain(stream: Any, activity: Activity, stop: threading.Event) -> None:
    """`_pump` where `select` takes no pipes (Windows): blocking reads and writes, and a
    pump blocked in either ends only when its pipe or the pane does."""
    fd = stream.fileno()
    pane = getattr(sys.stdout, "buffer", None)
    while not stop.is_set():
        try:
            chunk = os.read(fd, CHUNK)
        except OSError:
            return
        if not chunk or stop.is_set():
            return
        if pane is not None:
            try:
                pane.write(chunk)
                pane.flush()
            except (OSError, ValueError):  # the pane is gone: the run is still read
                pass
        activity.seen()


def _run(argv: list[str], env: dict[str, str], *, activity: Activity | None = None) -> int:
    """One turn in the loop's own process group. With `activity`, its output is read
    (`_pump`) on the way to the pane."""
    if activity is None:
        return subprocess.run(argv, env={**os.environ, **env}, check=False).returncode  # noqa: S603
    proc = subprocess.Popen(  # noqa: S603
        argv, env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    return _watched(proc, activity, None)


def _watched(proc: subprocess.Popen[bytes], activity: Activity, timeout: float | None) -> int:
    """Wait for the turn while `_pump` reads its output: its exit code, EXIT_TURN past
    `timeout`. Never ends the process. Once the harness has exited, the pump gets JOIN for
    the last output; then it is stopped, and on POSIX joined and its pipe closed before this
    returns. It never blocks (`_pump`), so the join ends within PUMP_POLL, and no thread of
    the turn writes to the pane or notes activity after it. Where `select` takes no pipes
    (Windows), a pump blocked in a read or a write ends only when its pipe or the pane does,
    and passes nothing on after it."""
    assert proc.stdout is not None  # noqa: S101 - started with a pipe
    stop = threading.Event()
    reader = threading.Thread(target=_pump, args=(proc.stdout, activity, stop),
                              name=f"maity-pump-{proc.pid}", daemon=True)  # fmt: skip
    reader.start()
    started = time.monotonic()
    try:
        while True:
            try:
                code = proc.wait(timeout=POLL)
                reader.join(timeout=JOIN)  # the last output, unless a leftover holds the pipe
                return code
            except subprocess.TimeoutExpired:
                pass
            if timeout is not None and time.monotonic() - started >= timeout:
                return EXIT_TURN
    finally:
        stop.set()
        if WAITS_ON_PIPES:
            reader.join()  # within PUMP_POLL: the pump never blocks
        if not reader.is_alive():
            proc.stdout.close()


def _run_reaped(
    argv: list[str], env: dict[str, str], *, timeout: float = TURN_TIMEOUT,
    activity: Activity | None = None,
) -> int:  # fmt: skip
    """Run one turn in a process group of its own and end that group when the turn ends, so no
    background process the turn started (a stray `maity wait`, say) outlives it (§6.2), and so a
    harness that never terminates is still bounded.

    `start_new_session` makes the child a session and process-group leader, so the group's id
    is the child's pid and the whole group is the turn's own descendants and nothing else. The
    loop waits at most `timeout` for the harness; a harness that keeps running while it reports
    idle or waits on a background task would otherwise never reach cleanup, so when the wait
    runs out the turn is ended and reaped and answers EXIT_TURN, which `Loop.turn` does not
    run again: the loop waits for the next event. When the turn
    ends `_reap` signals exactly that group id: it is created fresh for this one run, so it can
    never name another session's or placement's processes (the hard safety requirement in
    cli/context/runner.md). The loop itself runs in the tmux pane's own, separate group and is
    never touched."""
    out = subprocess.PIPE if activity is not None else None
    err = subprocess.STDOUT if activity is not None else None
    proc = subprocess.Popen(  # noqa: S603
        argv, env={**os.environ, **env}, start_new_session=True, stdout=out, stderr=err
    )
    bounded = False
    try:
        if activity is not None:
            code = _watched(proc, activity, timeout)
            bounded = code == EXIT_TURN and proc.poll() is None
        else:
            code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        bounded = True  # the harness ran past the bound: end and reap it below
        code = EXIT_TURN
    finally:
        _reap(proc.pid)  # pid == the new group's id (start_new_session)
    if bounded:  # the harness was in the reaped group; collect it so it leaves no zombie
        try:
            proc.wait(timeout=REAP_GRACE + 1.0)
        except subprocess.TimeoutExpired:  # pragma: no cover - SIGKILL already sent
            proc.kill()
            proc.wait()
    return code


def _group_alive(pgid: int) -> bool:
    """Whether process group `pgid` still has a member that is doing something. A zombie (a
    process that has already exited and is only waiting to be reaped) counts as gone: it holds
    a slot but runs nothing, so waiting on it would only burn the grace — in a PID namespace,
    where the leftover's reaper may be the loop itself, that is exactly what used to stall the
    reap. Reads /proc; a process that exits mid-read is treated as gone."""
    try:
        entries = os.listdir("/proc")
    except OSError:  # pragma: no cover - /proc is always present on the runner's Linux
        return False
    want = str(pgid)
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="utf-8", errors="replace") as fh:
                stat = fh.read()
        except OSError:
            continue  # gone between the listing and the read
        # `comm` (in parentheses) may itself hold spaces and ')': parse the fields after the
        # last ')', where they are state, ppid, pgrp, … so state is [0] and pgrp is [2].
        tail = stat[stat.rfind(")") + 1 :].split()
        if len(tail) >= 3 and tail[0] != "Z" and tail[2] == want:
            return True
    return False


def _reap(pgid: int, *, grace: float = REAP_GRACE, poll: float = REAP_POLL) -> None:
    """End process group `pgid`: SIGTERM, a short grace, then SIGKILL to whatever is left.
    `pgid` must be a group the caller made for one run (its leader's pid); nothing else is
    signalled. A group already empty, or left with only zombies (the common case: the turn left
    nothing behind, or the leader has exited), ends the grace at once — `_group_alive` treats a
    zombie as gone, so the reap does not wait out the full grace on an already-dead group."""
    if pgid <= 1:  # never a real, reapable group id; refuse to broaden the signal
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return  # nothing left in the group, or not ours to signal
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if not _group_alive(pgid):  # only zombies or nothing left: done, no need to wait
            return
        time.sleep(poll)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _wait(cwd: str | None = None) -> tuple[int, str, str]:
    """`maity wait` in the clone (`cwd`): the harness may start elsewhere, as agy does in the
    workspace folder that holds the clone (§15.5); None, the loop's own directory."""
    done = subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
        [
            sys.executable,
            "-I",
            "-m",
            "maity",
            "wait",
            "--timeout",
            str(WAIT_TIMEOUT),
            "--keep-cursor",
            "--one",  # the event a run is started for, as one object (`_seq`)
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    return done.returncode, done.stdout, done.stderr


def main(args: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="maity-loop")
    parser.add_argument("--spec", required=True)
    options = parser.parse_args(args)
    with open(options.spec, encoding="utf-8") as fh:
        spec = json.load(fh)
    clone = spec.get("clone")
    # agy leaves no setting to disable background tasks past a turn, so its spec asks the loop
    # to end each turn's own process group instead and bound the turn (adapters._supervised,
    # reap). A spec may lower the turn's bound with `turn_timeout`; without one the default
    # TURN_TIMEOUT applies, so the plain `_run_reaped` is used.
    # With an `activity` file in the spec, the turn's output is read for it (Activity).
    activity = Activity.of(spec)
    watched = activity if activity.path else None
    run: Callable[[list[str], dict[str, str]], int]
    if not spec.get("reap_process_group"):
        run = functools.partial(_run, activity=watched)
    elif bound := spec.get("turn_timeout"):
        run = functools.partial(_run_reaped, timeout=float(bound), activity=watched)
    else:
        run = functools.partial(_run_reaped, activity=watched)
    waits = lambda: _wait(clone if isinstance(clone, str) else None)  # noqa: E731
    return Loop(spec, run, waits, activity=activity).main()


if __name__ == "__main__":
    sys.exit(main())
