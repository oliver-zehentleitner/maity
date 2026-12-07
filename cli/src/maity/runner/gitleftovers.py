"""Clearing what a killed git leaves in a placement's `.git` (tsk-t21af5gdhsnz).

A commit or merge in a placed session could end with a background `git gc --auto`. When the
session's command, and the sandbox around it, ended, that gc was killed mid-run and left
`.git/gc.pid` and sometimes an empty `.git/HEAD.lock` (or another lock) behind. The agent
cannot remove them (its session denies `rm`), the clone check then refuses every git-reading
maity call, and a `HEAD.lock` also stops the session's own `git commit` and `git checkout`.

`clear` is the step the supervisor runs on a placement start, when the runner has no session
for this placement. It runs no git and decides by the file's name, type and size alone, never
by a pid: the pid in `gc.pid` is one from the sandbox's own pid namespace, which says nothing
about the host's processes. A git process on the host outside maity is not detected. It
removes only:

- `.git/gc.pid`, a regular file of any size (its content is a pid and a host name);
- `.git/HEAD.lock`, `.git/index.lock`, `.git/packed-refs.lock` and `.git/ORIG_HEAD.lock`, each
  only when it is a regular file of size 0.

Never `config.lock` (the empty lock Claude Code's sandbox holds on purpose, clonecheck), never a
lock with content, a link, a directory or any other name.

The way to `.git` is anchored at the workspaces root the runner was configured with: the clone's
path below that root, each component and then `.git`, is opened through its parent's
descriptor with O_NOFOLLOW|O_DIRECTORY. When that chain cannot be made (a link or a non-directory
on the way, a path outside the root or with `.`/`..`), nothing is touched and the answer says
why in `skipped`; there is no fallback to a plain path. Each entry is read with lstat through
`.git`'s descriptor, read once more just before it is unlinked by name through the same
descriptor, and kept as "changed, kept" when its device, inode, type, size or mtime differ
between the two reads. What was removed comes back with its size and mtime, for the runner's
log; what matched a name but was kept is named with the reason.
"""

from __future__ import annotations

import errno
import os
import stat
from typing import Any

_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR = os.O_RDONLY | _DIRECTORY | _CLOEXEC
_OPEN_DIR_NOFOLLOW = _OPEN_DIR | _NOFOLLOW

GC_PID = "gc.pid"
# Locks git creates and renames into place; a killed git leaves one empty. Not `config.lock`.
EMPTY_LOCKS = ("HEAD.lock", "index.lock", "packed-refs.lock", "ORIG_HEAD.lock")
NAMES = (GC_PID, *EMPTY_LOCKS)
PATHS = tuple(f".git/{name}" for name in NAMES)
# Why an entry was kept, or the cleanup skipped: fixed codes, never text from the file system,
# so the runner logs only words it knows (the answer may come from the agents' side).
CHANGED = "changed"
KEPT = (CHANGED, "not_empty", "symlink", "not_regular", "unreadable", "not_removed")
SKIPPED = ("unsupported", "outside_root", "link_on_the_way", "missing", "unopenable")

_lstat = os.lstat  # the one call a test may stand between the two reads of an entry


class Skipped(Exception):
    """The way from the workspaces root to the clone's `.git` cannot be made safely; its one
    argument is a code from SKIPPED."""


def supported() -> bool:
    """Whether this system opens, lstats and unlinks relative to a directory descriptor
    without following a link (not Windows); the runner is POSIX-only, but the op fails
    closed."""
    return (
        bool(_NOFOLLOW)
        and bool(_DIRECTORY)
        and all(call in os.supports_dir_fd for call in (os.open, os.stat, os.unlink))
    )


def clear(under: str, repo: str) -> dict[str, Any]:
    """Remove the leftovers NAMES allows from `repo`/.git, `repo` reached from `under` (the
    workspaces root the runner was configured with): `{"removed": [{"path", "size", "mtime"}],
    "kept": [{"path", "why", "size"}], "skipped": None | code}`, paths relative to the clone
    (one of PATHS), `why` a code from KEPT, `skipped` one from SKIPPED. When the way down
    cannot be made safely, or there is no `.git`, nothing is touched and `skipped` says why."""
    answer: dict[str, Any] = {"removed": [], "kept": [], "skipped": None}
    if not supported():
        answer["skipped"] = "unsupported"
        return answer
    try:
        git = _open_git(under, repo)
    except Skipped as exc:
        answer["skipped"] = str(exc)
        return answer
    try:
        for name in NAMES:
            _one(git, name, answer)
    finally:
        os.close(git)
    return answer


def _names(under: str, repo: str) -> list[str]:
    """The components from `under` down to `repo`, each a plain name, read from `repo` as it
    is spelled: PurePosixPath would drop a `.` component and a trailing slash before they
    could be seen, so the text below the root is split as it came, and an empty, `.` or `..`
    component skips the cleanup (`outside_root`)."""
    root = under.rstrip("/") or "/"
    prefix = root if root == "/" else f"{root}/"
    if not repo.startswith(prefix):
        raise Skipped("outside_root")
    parts = repo[len(prefix) :].split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise Skipped("outside_root")
    return parts


def _open_git(under: str, repo: str) -> int:
    """The descriptor of `repo`/.git, every directory below `under` opened through its
    parent's descriptor without following a link. Skipped when that is not possible."""
    names = [*_names(under, repo), ".git"]
    try:
        fd = os.open(under, _OPEN_DIR)  # the root the runner was configured with, trusted
    except OSError:
        raise Skipped("unopenable") from None
    try:
        for name in names:
            try:
                inner = os.open(name, _OPEN_DIR_NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    raise Skipped("link_on_the_way") from None
                if exc.errno == errno.ENOENT:
                    raise Skipped("missing") from None
                raise Skipped("unopenable") from None
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def _same(first: os.stat_result, second: os.stat_result) -> bool:
    return (
        first.st_dev == second.st_dev
        and first.st_ino == second.st_ino
        and stat.S_IFMT(first.st_mode) == stat.S_IFMT(second.st_mode)
        and first.st_size == second.st_size
        and first.st_mtime_ns == second.st_mtime_ns
    )


def _kept(answer: dict[str, Any], where: str, why: str, size: int | None = None) -> None:
    answer["kept"].append({"path": where, "why": why, "size": size})


def _one(git: int, name: str, answer: dict[str, Any]) -> None:
    where = f".git/{name}"
    try:
        info = _lstat(name, dir_fd=git)
    except FileNotFoundError:
        return
    except OSError:
        _kept(answer, where, "unreadable")
        return
    if not stat.S_ISREG(info.st_mode):
        _kept(answer, where, "symlink" if stat.S_ISLNK(info.st_mode) else "not_regular")
        return
    if name != GC_PID and info.st_size != 0:
        _kept(answer, where, "not_empty", info.st_size)
        return
    try:
        again = _lstat(name, dir_fd=git)
    except OSError:
        _kept(answer, where, CHANGED)
        return
    if not _same(info, again):
        _kept(answer, where, CHANGED)
        return
    try:
        os.unlink(name, dir_fd=git)
    except FileNotFoundError:
        return
    except OSError:
        _kept(answer, where, "not_removed")
        return
    answer["removed"].append({"path": where, "size": info.st_size, "mtime": int(info.st_mtime)})
