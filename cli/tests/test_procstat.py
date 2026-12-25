"""The two readers of `/proc/<pid>/stat` on the agents' side (card tsk-86z6tacfrvvt): Codex's
updater check (`codexd._is_updater`: the state and the start ticks) and the loop's reap
(`loop._group_alive`: the state and the process group). Each reads the fields after the last
`)`, since `comm` may hold spaces and `)`. What each says for a file of each shape is pinned
here, so the two keep their results when they share one parse."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

import pytest

from maity.runner import codexd, loop, procstat

PID, PGRP, TICKS, BOOT = 123, 777, 5555, "boot-1"


def stat_line(comm: str, state: str = "S", pgrp: int = PGRP, ticks: int = TICKS) -> str:
    """A stat line as the kernel writes it: pid, (comm), then field 3 on, the start ticks
    being field 22."""
    tail = [state, "1", str(pgrp), str(pgrp), "0", "-1", "4194560", *["0"] * 8, "20", "0",
            "1", "0", str(ticks), "1000", "200"]  # fmt: skip
    return f"{PID} ({comm}) {' '.join(tail)}\n"


NORMAL = stat_line("codex")
SPACES = stat_line("my co dex")
# A `comm` that reads like the fields after it: only the last `)` ends it.
PAREN_ZOMBIE = stat_line("x) Z 1 777")
PAREN_GROUP = stat_line("a) S 1 777", pgrp=888)
PAREN_ONLY = stat_line(") R 1 2")
ZOMBIE = stat_line("codex", state="Z")
OTHER_GROUP = stat_line("codex", pgrp=888)
OTHER_TICKS = stat_line("codex", ticks=TICKS + 1)
THREE = f"{PID} (codex) S 1 {PGRP}\n"  # up to the process group, no start ticks
TWO = f"{PID} (codex) S 1\n"
STATE_ONLY_ZOMBIE = f"{PID} (codex) Z\n"
NAME_ONLY = f"{PID} (codex)\n"
CUT_IN_NAME = f"{PID} (cod"
EMPTY = ""
MISSING = None


def fake_proc(root: Path, stat: str | bytes | None, home: Path) -> Path:
    """A /proc with this boot and one process, PID, whose status, cmdline and environ make it
    Codex's loop for `home`; its stat file is `stat` (none when None)."""
    (root / "sys" / "kernel" / "random").mkdir(parents=True)
    (root / "sys" / "kernel" / "random" / "boot_id").write_text(BOOT + "\n")
    base = root / str(PID)
    base.mkdir()
    if isinstance(stat, str):
        (base / "stat").write_text(stat)
    elif isinstance(stat, bytes):
        (base / "stat").write_bytes(stat)
    uid = os.getuid()
    (base / "status").write_text(f"Name:\tcodex\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    (base / "cmdline").write_bytes(b"codex\0app-server\0daemon\0pid-update-loop\0")
    (base / "environ").write_bytes(f"CODEX_HOME={home}\0".encode())
    return root


# codexd: True, "gone", False, or the exception it raises (end_updater says `unreadable` for
# an OSError, ValueError or IndexError).
CODEXD: list[tuple[str, str | bytes | None, object]] = [
    ("normal", NORMAL, True),
    ("spaces in comm", SPACES, True),
    ("comm holding ') Z'", PAREN_ZOMBIE, True),
    ("comm holding ') S 1 777'", PAREN_GROUP, True),
    ("comm holding ') R 1 2'", PAREN_ONLY, True),
    ("zombie", ZOMBIE, "gone"),
    ("other start ticks", OTHER_TICKS, False),
    ("three fields", THREE, IndexError),
    ("two fields", TWO, IndexError),
    ("state only, a zombie", STATE_ONLY_ZOMBIE, "gone"),
    ("name only", NAME_ONLY, IndexError),
    ("cut inside the name", CUT_IN_NAME, ValueError),
    ("empty", EMPTY, ValueError),
    ("missing", MISSING, FileNotFoundError),
    ("comm not UTF-8", NORMAL.replace("codex", "co\udcffdex").encode("utf-8", "surrogateescape"),
     UnicodeDecodeError),
]  # fmt: skip


@pytest.mark.parametrize("case, stat, expected", CODEXD, ids=[c[0] for c in CODEXD])
def test_the_updater_check_reads_state_and_start_ticks_after_the_last_paren(
    tmp_path: Path, case: str, stat: str | bytes | None, expected: object
) -> None:
    home = tmp_path / "h"
    proc = fake_proc(tmp_path / "proc", stat, home)
    if isinstance(expected, type) and issubclass(expected, BaseException):
        with pytest.raises(expected) as raised:
            codexd._is_updater(PID, home, BOOT, TICKS, proc)
        assert type(raised.value) is expected
    else:
        assert codexd._is_updater(PID, home, BOOT, TICKS, proc) == expected


# loop: whether process group PGRP still has a live member, with PID the only process.
LOOP: list[tuple[str, str | bytes | None, bool]] = [
    ("normal", NORMAL, True),
    ("spaces in comm", SPACES, True),
    ("comm holding ') Z'", PAREN_ZOMBIE, True),
    ("comm holding ') S 1 777'", PAREN_GROUP, False),
    ("comm holding ') R 1 2'", PAREN_ONLY, True),
    ("zombie", ZOMBIE, False),
    ("other group", OTHER_GROUP, False),
    ("three fields", THREE, True),
    ("two fields", TWO, False),
    ("state only, a zombie", STATE_ONLY_ZOMBIE, False),
    ("name only", NAME_ONLY, False),
    ("cut inside the name", CUT_IN_NAME, False),
    ("empty", EMPTY, False),
    ("missing", MISSING, False),
    ("comm not UTF-8", NORMAL.replace("codex", "co\udcffdex").encode("utf-8", "surrogateescape"),
     True),
]  # fmt: skip


@pytest.mark.parametrize("case, stat, expected", LOOP, ids=[c[0] for c in LOOP])
def test_the_reap_reads_state_and_group_after_the_last_paren(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, stat: str | bytes | None,
    expected: bool,
) -> None:  # fmt: skip
    proc = fake_proc(tmp_path / "proc", stat, tmp_path / "h")
    real_listdir: Callable[[str], list[str]] = os.listdir
    real_open: Callable[..., IO[Any]] = open

    def listdir(path: str) -> list[str]:
        return ["self", "sys", str(PID)] if path == "/proc" else real_listdir(path)

    def opened(path: str, *args: Any, **kwargs: Any) -> IO[Any]:
        if path.startswith("/proc/"):
            path = str(proc / path[len("/proc/") :])
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "listdir", listdir)
    monkeypatch.setattr(loop, "open", opened, raising=False)
    assert loop._group_alive(PGRP) is expected


@pytest.mark.parametrize(
    "text, expected",
    [
        (NORMAL, NORMAL.split()[2:]),
        (PAREN_ONLY, NORMAL.split()[2:]),
        (THREE, ["S", "1", str(PGRP)]),
        (NAME_ONLY, []),
        (CUT_IN_NAME, None),
        (EMPTY, None),
        # Shapes the kernel never writes: everything after the last `)`, from its first
        # character, and nothing without one.
        (f"{PID} (codex)S 1 {PGRP}\n", ["S", "1", str(PGRP)]),
        (f"{PID} codex S 1 {PGRP}\n", None),
    ],
)
def test_the_shared_parse_gives_the_fields_from_the_state_on(
    text: str, expected: list[str] | None
) -> None:
    assert procstat.stat_fields(text) == expected
