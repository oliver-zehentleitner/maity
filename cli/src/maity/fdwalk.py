"""One descriptor walk that follows no link, one bounded read and one capability check.

The walks maity and the runner make below a directory someone else can write (a clone, the
workspaces root, the agents' files) share three steps: whether this system can open a name in
a directory's descriptor without following a link (`supported`), going down from an open
directory one name at a time, each opened from the one before without following a link
(`descend`), and reading a regular file there up to a limit without blocking on a FIFO
(`read_regular`). Each caller keeps the rest as its own: how it opens its root (as it stands,
or refusing a link), what it says for each way a step fails, and what it does where the walk
cannot run.

Only the standard library: the runner's scratch operations and `limitread` import this and run
with `-I` on the agents' side.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
from collections.abc import Callable, Iterable, Sequence

# A directory on the way: opened for reading, never through a link (NOFOLLOW is added).
DIRECTORY = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# A file read here: never through a link, and without waiting for a writer when it is a FIFO
# (the S_ISREG check on the descriptor then refuses it).
FILE = os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
# What a failed open was: the name is a link, it is missing, it is no directory, or anything
# else (a permission, a full table of descriptors).
KINDS = ("link", "missing", "not_dir", "other")
# What `descend` makes when a level is missing: one mode for every level, a callable given the
# level's index and name that answers its mode or None, or None to make nothing.
Make = int | Callable[[int, str], int | None] | None


def supported(extra: Iterable[Callable[..., object]] = ()) -> bool:
    """Whether this system opens a name in a directory's descriptor without following a link
    (not Windows), read at call time; `extra` names further calls that must take a directory
    descriptor too (`os.rmdir`, `os.unlink`, ...)."""
    return (
        os.name != "nt"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.open in os.supports_dir_fd
        and all(call in os.supports_dir_fd for call in extra)
    )


class StepError(OSError):
    """A name could not be opened in its directory: `kind` says how (KINDS), `name` which;
    errno and strerror are the open's own, and `original` is the open's exception."""

    def __init__(self, kind: str, name: str, original: OSError) -> None:
        super().__init__(original.errno, original.strerror, name)
        self.kind = kind
        self.name = name
        self.original = original


class NotRegular(OSError):
    """The file read is not a regular file (a directory, a FIFO, a device)."""


class TooLarge(OSError):
    """The file read holds more than the limit."""


def _one(name: str) -> None:
    """ValueError unless `name` is a single component of a path: not empty, not `.` or `..`,
    with no separator (`/`, or the system's other one) and no NUL, so not absolute either.
    O_NOFOLLOW covers only a path's last name, and a name opened in a directory's descriptor
    is only below that directory when it is one name. A ValueError, as `os.open` raises for a
    NUL: no caller passes such a name, so it is a mistake in the code, not a state of the file
    system that a caller would handle."""
    separators = {os.sep, os.altsep or os.sep, "/"}
    if name in ("", os.curdir, os.pardir) or "\0" in name or any(s in name for s in separators):
        raise ValueError(f"{name!r} is not a single name in a directory")


def _kind(dir_fd: int, name: str, exc: OSError) -> str:
    """How the open of `name` failed. A link is told apart by looking at the name itself in
    the directory, which is still open, since a link opened as a directory without following
    it gives ENOTDIR on some systems, ELOOP (EMLINK on FreeBSD) on others."""
    if exc.errno in (errno.ELOOP, errno.EMLINK):
        return "link"
    try:
        if stat.S_ISLNK(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode):
            return "link"
    except OSError:
        pass
    if exc.errno == errno.ENOENT:
        return "missing"
    if exc.errno == errno.ENOTDIR:
        return "not_dir"
    return "other"


def open_at(dir_fd: int, name: str, flags: int = DIRECTORY) -> int:
    """`name` opened in the open directory `dir_fd` without following a link (NOFOLLOW is
    added to `flags`); StepError when it cannot be. `name` must be one component (`_one`)."""
    _one(name)
    try:
        return os.open(name, flags | NOFOLLOW, dir_fd=dir_fd)
    except OSError as exc:
        raise StepError(_kind(dir_fd, name, exc), name, exc) from exc


def descend(
    fd: int,
    names: Sequence[str],
    make: Make = None,
    check: Callable[[int, str], None] | None = None,
) -> int:
    """The directory `names` lead to from the open directory `fd`, each opened from the one
    before without following a link (`open_at`), as a new descriptor the caller closes; with no
    names, a duplicate of `fd`. `fd` stays the caller's: this never opens the root and never
    closes `fd`, and every descriptor it opened itself is closed on every way out but the one
    it returns.

    `make` creates a missing level before it is opened: a mode for every level, or a callable
    given the level's index and name that answers its mode, or None to leave that level as it
    is. A name already there (a link too) is not made again and is then opened as it is. An
    error from making a directory is raised as it came. `check`, given each level's new
    descriptor and name, may raise to refuse that level. A level above is let go with
    `release` once the one below it is held, so no descriptor is closed twice or left open.
    Every name must be one component (`_one`); all are checked before anything is made or
    opened. `names` is read once, so a one-shot iterable walks as a sequence does."""
    names = tuple(names)
    for name in names:
        _one(name)
    current = fd
    try:
        for index, name in enumerate(names):
            mode = make(index, name) if callable(make) else make
            if mode is not None:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(name, mode, dir_fd=current)
            # The new level is owned (`current`) before the one above it is let go, so a
            # failing close of that one never leaves the new one unowned or closes it twice.
            previous, current = current, open_at(current, name)
            if previous != fd:
                release(previous)
            if check is not None:
                check(current, name)
    except BaseException:
        if current != fd:
            release(current)
        raise
    return current if current != fd else os.dup(fd)


def release(fd: int) -> None:
    """Close `fd` once, for good, when what it was opened for is done or another descriptor
    has taken its place: an error the close reports is dropped. Linux releases the number even
    then (POSIX leaves it open), and a directory opened only to look names up has nothing to
    flush, so raising would only leave the descriptor that took its place without an owner, or
    lead a caller to close the same number again (by then perhaps another opener's)."""
    with contextlib.suppress(OSError):
        os.close(fd)


def read_fd(fd: int, name: str, limit: int) -> bytes:
    """What the open file `fd` holds, when it is a regular file of at most `limit` bytes:
    NotRegular or TooLarge (both OSError) otherwise, naming the file `name`. At most `limit`
    plus one bytes are read, never more. `fd` stays the caller's. `name` must be one
    component (`_one`), as it is everywhere here."""
    _one(name)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise NotRegular(f"{name} is not a regular file")
    chunks: list[bytes] = []
    size = 0
    while size <= limit:
        chunk = os.read(fd, limit + 1 - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    if size > limit:
        raise TooLarge(f"{name} is larger than {limit} bytes")
    return b"".join(chunks)


def read_regular(dir_fd: int, name: str, limit: int) -> bytes:
    """The regular file `name` in the open directory `dir_fd`, at most `limit` bytes, opened
    without following a link and without blocking on a FIFO (FILE), checked on its own
    descriptor (`read_fd`). The open's own OSError (FileNotFoundError for a missing name, an
    ELOOP for a link) is raised as it came. When the file is refused (NotRegular, TooLarge),
    the refusal is what the caller sees: the descriptor is let go with `release`, so a close
    that then reports an error does not take its place. On any other way out, a read that
    succeeded included, an error the close reports is raised. `name` must be one component
    (`_one`)."""
    _one(name)
    fd = os.open(name, FILE, dir_fd=dir_fd)
    try:
        data = read_fd(fd, name, limit)
    except (NotRegular, TooLarge):
        release(fd)
        raise
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return data
