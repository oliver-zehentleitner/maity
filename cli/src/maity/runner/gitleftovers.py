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

The guard never removes an entry it did not judge (tsk-r5gcf0bfn7ye). Comparing two lstats by
name cannot promise that: on ext4 a lock unlinked and recreated by a live git gets the freed
inode number again, and its size (0), mtime and ctime come from the same coarse clock tick, so
every field matches; and an unlink by name removes whatever is there at that moment. So,
through `.git`'s descriptor, each entry is:

1. looked up with lstat, a pre-filter only: a missing entry is not opened;
2. pinned: opened with O_PATH|O_NOFOLLOW, which reads nothing (a FIFO or a device is not
   opened for data) and opens a link itself, then read with fstat. That fstat is the first
   and only judgement: a link, a non-regular file, a lock with content or an entry with more
   than one link is kept. While the descriptor is open the kernel cannot give its inode's
   number to another file, so from here on the judged inode is known;
3. renamed, in one atomic step, into a private directory `<name>.maity-aside-<16 hex>` that
   was just made in `.git` with mkdir (which fails when the name exists, so nothing is ever
   replaced), mode 0700, opened with O_DIRECTORY|O_NOFOLLOW and checked by fstat to be an
   empty directory of this user with no group or other rights;
4. checked there, relative to that directory's descriptor, by fstat once more. Only when it
   is the pinned inode, still regular, still allowed by its size and with one link, it is
   unlinked there and the directory removed. If the pinned descriptor still counts a link
   after that, what was unlinked was another file: kept as `swapped`, for the runner's log;
5. otherwise put back with link (which never replaces a file, unlike rename), unlinked in
   the private directory and the directory removed: kept as `changed`. When it cannot be put
   back (git has made a new lock meanwhile, or link fails), the private directory stays with
   the entry in it: kept as `moved_aside`. A private directory left from an earlier run is
   reported as `moved_aside` too, and the clone check refuses the clone while one exists.

When a step of that protection is not possible (no O_PATH, mkdir or the directory check
fails), the entry is kept. A private directory that could not be opened and checked is never
removed: its name is left and reported as `moved_aside`. The teardown removes a checked
private directory by its name with rmdir, which removes only an empty directory: a writer who
can rename entries in `.git` can at most have an empty directory of its own removed. A live
git whose lock is moved aside for that moment finds it gone: a commit then fails with ENOENT
and changes nothing, and the lock is never unlinked.

Boundary: a process with the same rights in `.git` as the guard (the agents' user) can still
act inside the private directory between the check and the unlink; it could change `.git`
directly anyway, and the step runs when the runner has no session for this placement. Without
O_PATH (macOS, BSD) `supported` is false and every leftover stays. What was removed comes back
with its size and mtime, for the runner's log; what matched a name but was kept is named with
the reason.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import stat
from typing import Any

_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_OPEN_DIR = os.O_RDONLY | _DIRECTORY | _CLOEXEC
_OPEN_DIR_NOFOLLOW = _OPEN_DIR | _NOFOLLOW
# An entry is opened only to pin its inode, with O_PATH: it reads nothing, needs no permission
# to, and opens no FIFO or device for data. Without it, supported() is false.
_PATH = getattr(os, "O_PATH", 0)
_PRIVATE_MODE = 0o700

GC_PID = "gc.pid"
# Locks git creates and renames into place; a killed git leaves one empty. Not `config.lock`.
EMPTY_LOCKS = ("HEAD.lock", "index.lock", "packed-refs.lock", "ORIG_HEAD.lock")
NAMES = (GC_PID, *EMPTY_LOCKS)
PATHS = tuple(f".git/{name}" for name in NAMES)
# Why an entry was kept, or the cleanup skipped: fixed codes, never text from the file system,
# so the runner logs only words it knows (the answer may come from the agents' side).
CHANGED = "changed"
# A private directory `<name>.maity-aside-<16 hex>` stays in `.git`, with the entry in it.
MOVED_ASIDE = "moved_aside"
# What was unlinked in the private directory was not the pinned inode.
SWAPPED = "swapped"
KEPT = (
    CHANGED,
    MOVED_ASIDE,
    SWAPPED,
    "not_empty",
    "symlink",
    "not_regular",
    "unreadable",
    "not_removed",
)
SKIPPED = ("unsupported", "outside_root", "link_on_the_way", "missing", "unopenable")
# The one name an entry has in its private directory.
ENTRY = "entry"
_ASIDE = re.compile(r"(?P<name>.+)\.maity-aside-[0-9a-f]{16}")


def _lstat(name: str, *, dir_fd: int) -> os.stat_result:
    """lstat relative to a directory descriptor, spelled as the call supported() checks."""
    return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)


# The calls a test may stand between: the pre-filter, the pinning open, the private
# directory's mkdir, the rename aside, the unlink there and the link that puts an entry back.
_open = os.open
_mkdir = os.mkdir
_rename = os.rename
_unlink = os.unlink
_link = os.link


class Skipped(Exception):
    """The way from the workspaces root to the clone's `.git` cannot be made safely; its one
    argument is a code from SKIPPED."""


def supported() -> bool:
    """Whether this system pins an entry with a metadata-only open (O_PATH: Linux), and opens,
    stats, makes and removes directories, renames, links and unlinks relative to a directory
    descriptor without following a link. Elsewhere (macOS, BSD, Windows) the op keeps every
    leftover."""
    calls = (os.open, os.stat, os.mkdir, os.rmdir, os.rename, os.link, os.unlink)
    return (
        bool(_PATH)
        and bool(_NOFOLLOW)
        and bool(_DIRECTORY)
        and all(call in os.supports_dir_fd for call in calls)
        and os.listdir in os.supports_fd
        and all(call in os.supports_follow_symlinks for call in (os.stat, os.link))
        and hasattr(os, "geteuid")
    )


def _open_pin() -> int:
    return _PATH | _NOFOLLOW | _CLOEXEC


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
        _left_aside(git, answer)
        for name in NAMES:
            _one(git, name, answer)
    finally:
        os.close(git)
    return answer


def _left_aside(git: int, answer: dict[str, Any]) -> None:
    """A private directory an earlier run left (it could not put an entry back, or ended
    midway) is reported as `moved_aside`, once per name, and left as it is."""
    try:
        present = os.listdir(git)
    except OSError:
        return
    seen = set()
    for entry in sorted(present):
        found = _ASIDE.fullmatch(entry)
        if found and found["name"] in NAMES and found["name"] not in seen:
            seen.add(found["name"])
            _kept(answer, f".git/{found['name']}", MOVED_ASIDE)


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


def _judge(name: str, info: os.stat_result) -> tuple[str, int | None] | None:
    """Why NAMES does not allow this entry (a code from KEPT and the size it names), or None:
    allowed is a regular file with one link, for a lock an empty one."""
    if stat.S_ISLNK(info.st_mode):
        return ("symlink", None)
    if not stat.S_ISREG(info.st_mode):
        return ("not_regular", None)
    if name != GC_PID and info.st_size != 0:
        return ("not_empty", info.st_size)
    if info.st_nlink != 1:  # another name holds it too: not a lock a git left alone
        return (CHANGED, None)
    return None


def _inode(info: os.stat_result) -> tuple[int, int]:
    return (info.st_dev, info.st_ino)


def _fstat_at(where: int, name: str) -> os.stat_result:
    """fstat of `name` relative to the descriptor `where`, opened as an entry is pinned."""
    fd = _open(name, _open_pin(), dir_fd=where)
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


def _kept(answer: dict[str, Any], where: str, why: str, size: int | None = None) -> None:
    answer["kept"].append({"path": where, "why": why, "size": size})


def _rmdir(git: int, private: str) -> bool:
    """Remove the private directory by its name in `.git`: only ever called for one that was
    opened and checked. rmdir removes only an empty directory, so a writer that renamed
    another in its place can at most have an empty directory of its own removed."""
    try:
        os.rmdir(private, dir_fd=git)
    except OSError:
        return False
    return True


def _private(git: int, name: str, where: str, answer: dict[str, Any]) -> tuple[str, int] | None:
    """A new private directory in `.git` and its descriptor, or None: made with mkdir, which
    fails when the name exists, and checked by fstat to be an empty directory of this user
    with no group or other rights. Only a directory that passed that check is ever removed
    again: when the open or the check fails, what holds the name is not known, so the name is
    left as it is and reported as MOVED_ASIDE."""
    private = f"{name}.maity-aside-{secrets.token_hex(8)}"
    try:
        _mkdir(private, _PRIVATE_MODE, dir_fd=git)
    except OSError:
        return None
    try:
        fd = _open(private, _OPEN_DIR_NOFOLLOW, dir_fd=git)
    except OSError:
        _kept(answer, where, MOVED_ASIDE)
        return None
    try:
        info = os.fstat(fd)
        empty = not os.listdir(fd)
    except OSError:
        empty = False
    if not (
        empty
        and stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and not info.st_mode & 0o077
    ):
        os.close(fd)
        _kept(answer, where, MOVED_ASIDE)
        return None
    return private, fd


def _put_back(
    git: int, name: str, private: str, aside: int, where: str, why: str, answer: dict[str, Any]
) -> None:
    """Back from the private directory under `name`, kept as `why`: by link, which fails
    rather than replace a lock a git has made meanwhile. When the entry cannot be put back,
    or the directory not removed, the directory stays: kept as MOVED_ASIDE."""
    try:
        _link(ENTRY, name, src_dir_fd=aside, dst_dir_fd=git, follow_symlinks=False)
    except OSError:
        _kept(answer, where, MOVED_ASIDE)
        return
    try:
        _unlink(ENTRY, dir_fd=aside)
    except OSError:
        _kept(answer, where, MOVED_ASIDE)
        return
    if not _rmdir(git, private):
        _kept(answer, where, MOVED_ASIDE)
        return
    _kept(answer, where, why)


def _one(git: int, name: str, answer: dict[str, Any]) -> None:
    where = f".git/{name}"
    try:
        _lstat(name, dir_fd=git)  # a pre-filter only: a missing entry is not opened
    except FileNotFoundError:
        return
    except OSError:
        _kept(answer, where, "unreadable")
        return
    try:
        pin = _open(name, _open_pin(), dir_fd=git)
    except FileNotFoundError:
        return
    except OSError:
        _kept(answer, where, "unreadable")
        return
    try:
        _settle(git, name, where, pin, answer)
    finally:
        os.close(pin)


def _settle(git: int, name: str, where: str, pin: int, answer: dict[str, Any]) -> None:
    """Judge the entry `pin` holds open by its fstat alone, and remove only that inode, in a
    private directory (module docstring, steps 2 to 5)."""
    try:
        judged = os.fstat(pin)
    except OSError:
        _kept(answer, where, "unreadable")
        return
    found = _judge(name, judged)
    if found is not None:
        _kept(answer, where, *found)
        return
    made = _private(git, name, where, answer)
    if made is None:
        _kept(answer, where, "not_removed")
        return
    private, aside = made
    try:
        _move(git, name, where, pin, judged, private, aside, answer)
    finally:
        os.close(aside)


def _move(
    git: int,
    name: str,
    where: str,
    pin: int,
    judged: os.stat_result,
    private: str,
    aside: int,
    answer: dict[str, Any],
) -> None:
    """Rename the entry into the private directory, check it there and unlink it, or put it
    back; every step after the rename is relative to the directory's descriptor."""
    try:
        _rename(name, ENTRY, src_dir_fd=git, dst_dir_fd=aside)
    except OSError as exc:  # nothing was moved
        if not _rmdir(git, private):
            _kept(answer, where, MOVED_ASIDE)
        elif not isinstance(exc, FileNotFoundError):  # gone meanwhile: nothing to report
            _kept(answer, where, "not_removed")
        return
    try:
        moved = _fstat_at(aside, ENTRY)
    except OSError:  # what was moved cannot be checked
        _put_back(git, name, private, aside, where, CHANGED, answer)
        return
    if _inode(moved) != _inode(judged) or _judge(name, moved) is not None:
        _put_back(git, name, private, aside, where, CHANGED, answer)
        return
    try:
        _unlink(ENTRY, dir_fd=aside)
    except OSError:
        _put_back(git, name, private, aside, where, "not_removed", answer)
        return
    try:
        links = os.fstat(pin).st_nlink
    except OSError:
        links = 0  # the unlink is done; it cannot be confirmed, and nothing is left to keep
    if links:  # the pinned inode still has a name: another file was unlinked
        _kept(answer, where, SWAPPED)
    else:
        answer["removed"].append(
            {"path": where, "size": moved.st_size, "mtime": int(moved.st_mtime)}
        )
    if not _rmdir(git, private):
        _kept(answer, where, MOVED_ASIDE)
