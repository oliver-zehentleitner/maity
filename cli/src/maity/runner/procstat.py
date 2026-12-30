"""One parse of `/proc/<pid>/stat` for the agents' side: Codex's updater check (codexd.py, the
state and the start ticks) and the loop's reap (loop.py, the state and the process group).

Each caller reads the file its own way and decides what a file without the fields it needs
means; only the split is shared. Here, not in either caller, so neither module imports the
other: both run on their own (`python -I -m maity.runner.loop`, `maity runner codexd`).
Only the standard library, like every module the agents' side runs.
"""

from __future__ import annotations


def stat_fields(text: str) -> list[str] | None:
    """The fields of a stat file's `text` from field 3 (the state) on, so field N is at index
    N - 3: what follows the last `)`, which ends `comm`, a name that may itself hold spaces
    and `)`. None when there is no `)`. A file cut short gives fewer fields, maybe none."""
    end = text.rfind(")")
    return None if end < 0 else text[end + 1 :].split()
