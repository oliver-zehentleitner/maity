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
why in `skipped`; there is no fallback to a plain path.

The file removed is always the very file that was judged (tsk-r5gcf0bfn7ye). Comparing two
lstats by name cannot promise that: on ext4 a lock unlinked and recreated by a live git gets
the freed inode number again, and its size (0), mtime and ctime come from the same coarse
clock tick, so every field matches; and an unlink by name removes whatever is there at that
moment. So, through `.git`'s descriptor, each entry is:

1. read with lstat, which sorts out a missing entry, a link, a non-regular file and a
   non-empty lock (nothing else is ever opened);
2. opened without following a link (O_PATH where the system has it, which needs no read
   permission; else read-only and non-blocking) and read with fstat. While that descriptor is
   open the kernel cannot reuse the inode's number, so the descriptor pins the judged file:
   it must be the inode the lstat saw, still regular and still allowed by its size;
3. renamed, in one atomic step, to a private name `<name>.maity-<16 hex>` in `.git`;
4. opened and read with fstat once more under the private name. Only when that is the pinned
   inode, still regular and still allowed by its size, the private name is unlinked;
5. otherwise put back with link (which never replaces a file, unlike rename) and its private
   name unlinked: kept as `changed`. When it cannot be put back (git has made a new lock
   meanwhile, or link fails), both files stay: kept as `moved_aside`, which the runner logs,
   and the clone check then names the private file until a person removes it.

Every decision uses only fstat of the open descriptors. A live git whose lock was swapped in
just before the rename sees it gone for that moment: a commit then fails with ENOENT and
changes nothing, and the lock is never unlinked. What was removed comes back with its size and
mtime, for the runner's log; what matched a name but was kept is named with the reason.
"""

from __future__ import annotations

import errno
import os
import secrets
import stat
from typing import Any

_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR = os.O_RDONLY | _DIRECTORY | _CLOEXEC
_OPEN_DIR_NOFOLLOW = _OPEN_DIR | _NOFOLLOW
# An entry is opened only to pin its inode: O_PATH reads nothing and needs no permission to;
# without it, read-only, non-blocking and never as a terminal. Never following a link.
_PATH = getattr(os, "O_PATH", 0)
_PIN_MODE = _PATH or (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
_OPEN_PIN = _PIN_MODE | _NOFOLLOW | _CLOEXEC

GC_PID = "gc.pid"
# Locks git creates and renames into place; a killed git leaves one empty. Not `config.lock`.
EMPTY_LOCKS = ("HEAD.lock", "index.lock", "packed-refs.lock", "ORIG_HEAD.lock")
NAMES = (GC_PID, *EMPTY_LOCKS)
PATHS = tuple(f".git/{name}" for name in NAMES)
# Why an entry was kept, or the cleanup skipped: fixed codes, never text from the file system,
# so the runner logs only words it knows (the answer may come from the agents' side).
CHANGED = "changed"
# Renamed aside and could not be put back: the private name `<name>.maity-<16 hex>` stays.
MOVED_ASIDE = "moved_aside"
KEPT = (CHANGED, MOVED_ASIDE, "not_empty", "symlink", "not_regular", "unreadable", "not_removed")
SKIPPED = ("unsupported", "outside_root", "link_on_the_way", "missing", "unopenable")

# The calls a test may stand between: the first read, the pinning open, the rename aside and
# the link that puts an entry back.
_lstat = os.lstat
_open = os.open
_rename = os.rename
_link = os.link


class Skipped(Exception):
    """The way from the workspaces root to the clone's `.git` cannot be made safely; its one
    argument is a code from SKIPPED."""


def supported() -> bool:
    """Whether this system opens, lstats, renames, links and unlinks relative to a directory
    descriptor without following a link (not Windows); the runner is POSIX-only, but the op
    fails closed."""
    calls = (os.open, os.stat, os.rename, os.link, os.unlink)
    return (
        bool(_NOFOLLOW)
        and bool(_DIRECTORY)
        and all(call in os.supports_dir_fd for call in calls)
        and os.link in os.supports_follow_symlinks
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


def _allowed(name: str, info: os.stat_result) -> bool:
    """What NAMES allows by type and size: a regular file, for a lock an empty one."""
    return stat.S_ISREG(info.st_mode) and (name == GC_PID or info.st_size == 0)


def _inode(info: os.stat_result) -> tuple[int, int]:
    return (info.st_dev, info.st_ino)


def _fstat_at(git: int, name: str) -> os.stat_result:
    """fstat of `name` in `.git`, opened as an entry is pinned (no link followed)."""
    fd = _open(name, _OPEN_PIN, dir_fd=git)
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


def _kept(answer: dict[str, Any], where: str, why: str, size: int | None = None) -> None:
    answer["kept"].append({"path": where, "why": why, "size": size})


def _put_back(
    git: int, name: str, aside: str, where: str, why: str, answer: dict[str, Any]
) -> None:
    """Back from its private name under `name`, kept as `why`: by link, which fails rather
    than replace a lock a git has made meanwhile; then both stay, kept as MOVED_ASIDE."""
    try:
        _link(aside, name, src_dir_fd=git, dst_dir_fd=git, follow_symlinks=False)
    except OSError:
        _kept(answer, where, MOVED_ASIDE)
        return
    try:
        os.unlink(aside, dir_fd=git)
    except OSError:
        _kept(answer, where, MOVED_ASIDE)
        return
    _kept(answer, where, why)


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
        pin = _open(name, _OPEN_PIN, dir_fd=git)
    except OSError:  # gone, or a link in its place, since the lstat
        _kept(answer, where, CHANGED)
        return
    try:
        _settle(git, name, where, info, pin, answer)
    finally:
        os.close(pin)


def _settle(
    git: int, name: str, where: str, info: os.stat_result, pin: int, answer: dict[str, Any]
) -> None:
    """Remove the entry `pin` holds open, and only that inode: renamed aside first, checked
    there, put back when it is not the judged one (module docstring, steps 2 to 5)."""
    judged = os.fstat(pin)
    if _inode(judged) != _inode(info) or not _allowed(name, judged):
        _kept(answer, where, CHANGED)
        return
    aside = f"{name}.maity-{secrets.token_hex(8)}"
    try:
        _rename(name, aside, src_dir_fd=git, dst_dir_fd=git)
    except FileNotFoundError:  # gone meanwhile; nothing was moved
        return
    except OSError:
        _kept(answer, where, "not_removed")
        return
    try:
        moved = _fstat_at(git, aside)
    except OSError:  # what was moved cannot be checked
        _put_back(git, name, aside, where, CHANGED, answer)
        return
    if _inode(moved) != _inode(judged) or not _allowed(name, moved):
        _put_back(git, name, aside, where, CHANGED, answer)
        return
    try:
        os.unlink(aside, dir_fd=git)
    except OSError:
        _put_back(git, name, aside, where, "not_removed", answer)
        return
    answer["removed"].append({"path": where, "size": moved.st_size, "mtime": int(moved.st_mtime)})
