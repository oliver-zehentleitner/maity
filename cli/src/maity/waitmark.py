"""The marker of a running `wait`, so a second one can warn before it starts (tsk-7xmh5117ntb5).

The hub lets one long-poll per credential run: a second `maity wait` ends the first with exit 6
(docs/api.md §8.3). A wait therefore writes `wait.json` beside its credential when it starts,
and the next one reads it first. A warning only (cli/context/commands.md): nothing here is a
lock, nothing waits, and a second wait starts as before and writes its own marker over it.

    <state directory>/wait.json      mode 0600, written as `state.json` is
        pid          the waiting process
        start        when that process started, as the system names it; null where it cannot
        until        the wall-clock second by which that wait has ended, its timeout included
        credential   the fingerprint of the credential it waits with (as `state.json` keeps it)

The marker is written once per wait and never removed, by any end of a wait: a wait that ended
is told by its process being gone. Removing "one's own" marker takes a look at it and then the
removal, and a wait that starts between the two would lose the marker it has just written; a
lock around both is what this is not. So the file of a wait that ended stays until the next
wait overwrites it, and `running` reads it as stale. Where the system names no start of a
process (macOS), that reading rests on the PID alone until `until`: a PID given to another
process before then is taken for the wait, after a normal end as after a kill.

Best effort throughout: a marker that cannot be read or written (a read-only directory, a
malformed file, a link) costs the wait nothing and says nothing. When this cannot tell whether
the marker's process is that wait, it is taken as not running: a missed warning leaves things
as they were, a wrong one teaches the reader to ignore the line.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
from pathlib import Path
from typing import Any, TypeGuard

from maity import state
from maity.runner.procstat import stat_fields

WAIT_FILE = "wait.json"
# Seconds past its timeout a wait may still be running: its start before the first poll, and the
# resolution of the hub's name, which the call's deadline counts but cannot cut.
UNTIL_SLACK = 60
PID_MAX = 2**31 - 1


def _pid(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= PID_MAX


if sys.platform == "win32":
    import ctypes
    from ctypes import byref, wintypes

    _QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259

    def process(pid: int) -> tuple[bool, str | None]:
        """Whether `pid` runs, and its start as Windows names it (the creation time, in 100 ns
        steps): `OpenProcess` with the right to query only. `os.kill(pid, 0)` is no test here:
        on Windows it ends the process. One this user may not open counts as not running: it
        is no wait of this user's state directory."""
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False, None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, byref(code)):
                return False, None
            if code.value != _STILL_ACTIVE:
                return False, None
            made, ended, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(
                handle, byref(made), byref(ended), byref(kernel), byref(user)
            ):
                return True, None
            return True, str((made.dwHighDateTime << 32) | made.dwLowDateTime)
        finally:
            kernel32.CloseHandle(handle)

else:

    def process(pid: int) -> tuple[bool, str | None]:
        """Whether `pid` runs, and its start as the system names it: on Linux field 22 of
        `/proc/<pid>/stat` (clock ticks since boot), a zombie counting as gone. Without that
        file (macOS, a system without /proc) signal 0 says only whether it runs, and the start
        stays None. A process of another user (`EPERM`) counts as not running: it is no wait of
        this user's state directory."""
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                fields = stat_fields(fh.read())
        except OSError:
            fields = None
        if fields is not None and len(fields) > 19:
            if fields[0] in ("Z", "X"):
                return False, None
            return True, fields[19]
        try:
            os.kill(pid, 0)
        except OSError:
            return False, None
        return True, None


class Mark:
    """One wait's side of the marker in `state_dir`: `running` before it starts, `claim` when
    it starts, and nothing when it ends (the module's text says why). `credential` is the
    fingerprint of the credential the wait reads (`Session.fingerprint`); without one no
    marker is read or written. No method raises for anything the marker or the system does;
    only an interruption passes through."""

    def __init__(self, state_dir: Path, credential: str | None) -> None:
        self.dir = state_dir
        self.credential = credential
        self.pid = os.getpid()

    def running(self) -> int | None:
        """The PID of another wait of this credential that is running now, as far as the
        marker and the system say; None for no marker, one of another credential or of this
        process, a process that is gone (every wait that ended leaves such a marker), and
        whenever it cannot be told.

        The process must run, and be the one the marker names: the same start where the
        system names one now and the marker recorded one (Linux, Windows), so a PID given to
        another process since is not taken for the wait. Where either start is missing
        (macOS), the marker counts only until its `until`: a wait cannot outlive its timeout,
        so a PID reused after that is not taken for it. One reused before that is: `until`
        is set when the wait starts, and a wait that ends early cannot move it without
        writing the file again at its end."""
        if self.credential is None:
            return None
        try:
            data = state.load_state(self.dir, WAIT_FILE)
            pid = data.get("pid")
            if not _pid(pid) or pid == self.pid or data.get("credential") != self.credential:
                return None
            alive, start = process(pid)
            if not alive:
                return None
            recorded = data.get("start")
            if isinstance(recorded, str) and start is not None:
                return pid if recorded == start else None
            until = data.get("until")
            if not isinstance(until, int) or isinstance(until, bool):
                return None
            return pid if time.time() <= until else None
        except Exception:  # the marker is a hint: never an error of the wait
            return None

    def claim(self, timeout: int) -> None:
        """Name this wait in the marker, over whatever it held: the hub ends the wait it
        named, if one ran, and this one is the credential's wait from now on. The one write
        of a wait to the marker: it stays as written here until the next wait's `claim`."""
        if self.credential is None:
            return
        with contextlib.suppress(Exception):  # e.g. a read-only directory: the wait runs as before
            data = {
                "pid": self.pid,
                "start": process(self.pid)[1],
                "until": int(time.time()) + timeout + UNTIL_SLACK,
                "credential": self.credential,
            }
            state.save_state(self.dir, data, WAIT_FILE)
