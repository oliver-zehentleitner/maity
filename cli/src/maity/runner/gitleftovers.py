"""Clearing what a killed git leaves in a placement's `.git` (tsk-t21af5gdhsnz).

A commit or merge in a placed session can end with a background `git gc --auto`. When the
session's command, and the sandbox around it, ends, that gc is killed mid-run and leaves
`.git/gc.pid` and sometimes an empty `.git/HEAD.lock` (or another lock) behind. The agent
cannot remove them (its session denies `rm`), the clone check then refuses every git-reading
maity call, and a `HEAD.lock` also stops the session's own `git commit` and `git checkout`.

`clear` is the step the supervisor runs on a placement start, before the session is spawned,
so no git of that placement's session can hold one of these files. It runs no git and decides by
the file's name, type and size alone, never by a pid: the pid in `gc.pid` is one from the
sandbox's own pid namespace, which says nothing about the host's processes. It removes only:

- `.git/gc.pid`, a regular file of any size (its content is a pid and a host name);
- `.git/HEAD.lock`, `.git/index.lock`, `.git/packed-refs.lock` and `.git/ORIG_HEAD.lock`, each
  only when it is a regular file of size 0.

Never `config.lock` (the empty lock Claude Code's sandbox holds on purpose, clonecheck), never a
lock with content, a link, a directory or any other name. The clone and its `.git` are opened
without following a link; each entry is read with lstat through `.git`'s descriptor and unlinked
by name through it, so a link is never followed. What was removed comes back with its size and
modification time, for the runner's log; what matched a name but was not removed is named too.
"""

from __future__ import annotations

import os
import stat
from typing import Any

_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR_NOFOLLOW = os.O_RDONLY | _DIRECTORY | _NOFOLLOW | _CLOEXEC

GC_PID = "gc.pid"
# Locks git creates and renames into place; a killed git leaves one empty. Not `config.lock`.
EMPTY_LOCKS = ("HEAD.lock", "index.lock", "packed-refs.lock", "ORIG_HEAD.lock")
NAMES = (GC_PID, *EMPTY_LOCKS)


def supported() -> bool:
    """Whether this system opens and unlinks relative to a directory descriptor without
    following a link (not Windows); the runner is POSIX-only, but the op fails closed."""
    return bool(_NOFOLLOW) and os.open in os.supports_dir_fd and os.unlink in os.supports_dir_fd


def clear(repo: str) -> dict[str, Any]:
    """Remove the leftovers NAMES allows from `repo`/.git: `{"removed": [{"path", "size",
    "mtime"}], "kept": [{"path", "why"}]}`, paths relative to the clone. A clone or `.git` that
    is a link, missing, or not a directory gives an empty answer: nothing is touched."""
    answer: dict[str, Any] = {"removed": [], "kept": []}
    if not supported():
        return answer
    try:
        root = os.open(repo, _OPEN_DIR_NOFOLLOW)
    except OSError:
        return answer
    try:
        try:
            git = os.open(".git", _OPEN_DIR_NOFOLLOW, dir_fd=root)
        except OSError:
            return answer
        try:
            for name in NAMES:
                _one(git, name, answer)
        finally:
            os.close(git)
    finally:
        os.close(root)
    return answer


def _one(git: int, name: str, answer: dict[str, Any]) -> None:
    where = f".git/{name}"
    try:
        info = os.lstat(name, dir_fd=git)
    except FileNotFoundError:
        return
    except OSError as exc:
        answer["kept"].append({"path": where, "why": f"unreadable: {exc.strerror or exc}"})
        return
    if not stat.S_ISREG(info.st_mode):
        why = "a symlink" if stat.S_ISLNK(info.st_mode) else "not a regular file"
        answer["kept"].append({"path": where, "why": why})
        return
    if name != GC_PID and info.st_size != 0:
        answer["kept"].append({"path": where, "why": f"not empty ({info.st_size} bytes)"})
        return
    try:
        os.unlink(name, dir_fd=git)
    except FileNotFoundError:
        return
    except OSError as exc:
        answer["kept"].append({"path": where, "why": f"not removed: {exc.strerror or exc}"})
        return
    answer["removed"].append({"path": where, "size": info.st_size, "mtime": int(info.st_mtime)})
