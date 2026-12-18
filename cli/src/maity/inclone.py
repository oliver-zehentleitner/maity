"""Files maity reads or writes for an agent under a runner placement: only inside the clone,
outside its `.git` (an attachment saved without `-o`: in `.git/maity-files/`), or, for a
read, in the placement's scratch when it has one; never through a link.

Under a placement maity runs outside the harness's sandbox (cli/context/runner.md), except
under Codex, whose `maity` runs inside it with the agent's own rights; so a path the agent
names must not take maity where the sandbox keeps the agent out. Every name
is looked up once, through descriptors: the walk starts at the clone's root as
`clonecheck.opened_clone` opened and checked it together with `.git`, opens each directory
on the way from the one before without following a link, refuses the clone's `.git` (by
device and inode of that checked `.git`), and opens the last name in the directory that
holds it. A name looked up twice could point elsewhere the second time. A new file is
written without a name where the system allows it (`O_TMPFILE`), else beside its name, and
the descriptor maity wrote and checked is what gets the name, never whatever a name points
to by then; linking fails on an existing name, so maity never replaces a file there.
"""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import stat
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

from maity import clonecheck, fdwalk

# Whether this system can open a name in a directory's descriptor without following a link
# (fdwalk.supported). Windows cannot; there maity reads and writes no such file.
WALKS = fdwalk.supported()
FOLDER = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
# A directory on the way to the placement's scratch, opened only to be passed through: with
# O_PATH (Linux) that needs the right to search it, not to read it. A harness's sandbox may
# hide the scratch's parents from reading and still let a path pass through them (Codex's
# profile hides the workspaces root and opens the scratch again), and the agent's own shell
# reaches the scratch the same way. Without O_PATH (macOS) such a directory is opened as
# FOLDER, as before.
PASS = (getattr(os, "O_PATH", 0) or os.O_RDONLY) | getattr(os, "O_DIRECTORY", 0)
# File systems without hard links (vfat, some SMB and FUSE mounts): a new file is then made
# with an exclusive create in the same directory and filled from maity's own descriptor.
NO_HARD_LINKS = (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS)
# Linux names an open file under /proc/self/fd: linking that with AT_SYMLINK_FOLLOW gives the
# open file itself a name, whatever its own name points to meanwhile.
PROC_FD = "/proc/self/fd"
CHUNK = 1024 * 1024


class Refused(Exception):
    """The path is not one maity reads or writes under the placement; the text says why."""


def recorded_scratch(root: Path, dot_git: int | None) -> Path | None:
    """The placement's scratch the runner recorded (`clonecheck.SCRATCH_RECORD`), or None:
    no record (a runner from before it), an empty one (no scratch for this harness), or one
    that is not an absolute path outside the clone."""
    try:
        text = clonecheck.runner_record(root, dot_git, clonecheck.SCRATCH_RECORD, 4096)
        line = text.decode("utf-8").strip()
    except (OSError, UnicodeDecodeError, clonecheck.Refused):
        return None
    if not line or "\n" in line or not os.path.isabs(line):
        return None
    where = Path(os.path.normpath(line))
    try:
        where.relative_to(root)
    except ValueError:
        return where
    return None


def names(root: Path, given: str, what: str) -> list[str]:
    """The names from the clone's root down to the file `given` names (relative to the
    current directory, as the agent wrote it), worked out on the text alone: no name is
    looked up here, so none can be swapped. Refused when it leads out of the clone."""
    absolute = os.path.normpath(os.path.join(os.getcwd(), given))
    for base in dict.fromkeys((str(root), os.path.realpath(root))):
        relative = os.path.relpath(absolute, base)
        if relative != os.curdir and relative.split(os.sep)[0] != os.pardir:
            return relative.split(os.sep)
    raise Refused(f"{what} {given}: not a file in this clone ({root})")


def _same(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _refused(exc: fdwalk.StepError, given: str, what: str) -> Refused:
    """What maity says for a name that could not be opened, by how its open failed (the name
    itself is looked at when it fails, so a link is named as one)."""
    if exc.kind == "link":
        return Refused(f"{what} {given}: a link; name the file itself ({exc.name} is one)")
    if exc.kind == "missing":
        return Refused(f"{what} {given}: no such file")
    if exc.kind == "not_dir":
        return Refused(f"{what} {given}: {exc.name} is not a directory")
    return Refused(f"{what} {given}: cannot be read ({exc.strerror})")


def _open_at(directory: int, name: str, flags: int, given: str, what: str) -> int:
    """`name` opened in the directory `directory` without following a link."""
    try:
        return fdwalk.open_at(directory, name, flags)
    except fdwalk.StepError as exc:
        raise _refused(exc, given, what) from None


@contextlib.contextmanager
def _walk(
    root: Path,
    path: list[str],
    opened: clonecheck.Opened | None,
    given: str,
    what: str,
    make: str | None,
    from_top: bool = False,
) -> Iterator[int]:
    """The descriptor of the directory `path` names below the clone's root, each step opened
    from the one before without following a link and refused when it is the clone's `.git`.
    The walk starts at `opened.top`, the root `clonecheck.opened_clone` checked with `.git`;
    without it (a caller that holds no check) the root is opened here, without following a
    link, and `.git` is read from it. With `from_top` (the placement's scratch, which no
    checked clone holds) the root itself is reached from `/`, every directory on the way
    opened from the one before without following a link, only to be passed through (PASS),
    so a parent the session's sandbox hides from reading does not stop it. A missing last
    directory named `make` is created 0700 first."""
    if not WALKS:  # Windows
        raise Refused(
            f"{what} {given}: this system cannot open a file without following links,"
            " so under a runner placement maity takes no such path here"
        )
    git: os.stat_result | None
    if opened is not None:
        fd = os.dup(opened.top)
        git = os.fstat(opened.git)
        if _same(os.fstat(fd), git):  # never true for a checked clone; kept as a second guard
            os.close(fd)
            raise Refused(f"{what} {given}: the clone's root is its .git; maity writes no file")
    elif from_top:
        # Each directory down to the scratch is opened from the one before without following
        # a link, as below, but only to pass through (PASS): it is checked to be a directory,
        # and nothing is read from it. A link on the way is refused all the same: with
        # O_DIRECTORY and O_NOFOLLOW, Linux refuses it (ENOTDIR); the S_ISDIR check below
        # catches anything else that is no directory. Either way the refusal names the way to
        # the scratch as a whole ("not plain directories"), not which step was a link.
        fd = os.open(os.sep, PASS)
        try:
            for name in root.parts[1:]:
                # The new level is held before the one above it is let go (fdwalk.release).
                previous, fd = fd, _open_at(fd, name, PASS, given, what)
                fdwalk.release(previous)
                if not stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise Refused(f"{what} {given}: {name} is not a directory")
        except (Refused, OSError):
            fdwalk.release(fd)
            raise Refused(
                f"{what} {given}: the way to the placement's scratch ({root}) is not plain"
                " directories; maity takes no path through it"
            ) from None
        git = None
    else:
        try:
            fd = os.open(root, FOLDER | os.O_NOFOLLOW)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR) and os.path.islink(root):
                raise Refused(
                    f"{what} {given}: {root} is a link; maity takes no path through it"
                ) from None
            raise Refused(f"{what} {given}: {root} cannot be opened ({exc.strerror})") from None
        try:
            git = os.stat(".git", dir_fd=fd, follow_symlinks=False)
        except OSError:
            git = None
    last = len(path) - 1

    def made(index: int, name: str) -> int | None:
        return 0o700 if make is not None and name == make and index == last else None

    def not_git(step: int, name: str) -> None:
        if git is not None and _same(os.fstat(step), git):
            raise Refused(
                f"{what} {given}: a path under the clone's .git; under a runner placement"
                " maity reads and writes no file there"
            )

    try:
        inner = fdwalk.descend(fd, path, made, not_git)
    except fdwalk.StepError as exc:
        raise _refused(exc, given, what) from None
    finally:  # `inner` is held by now: a failing close of the root cannot leave it unowned
        fdwalk.release(fd)
    try:
        yield inner
    finally:  # nor one of the directory a descriptor the caller opened in it meanwhile
        fdwalk.release(inner)


def located(root: Path, given: str, what: str, scratch: Path | None) -> tuple[list[str], bool]:
    """The names down to the file `given` names, and whether they start at the placement's
    `scratch` (recorded_scratch) rather than the clone's root: on the text alone, as
    `names`. Refused, naming both, when the path leads out of the clone and the scratch."""
    try:
        return names(root, given, what), False
    except Refused:
        if scratch is None:
            raise
    try:
        return names(scratch, given, what), True
    except Refused:
        raise Refused(
            f"{what} {given}: not a file in this clone ({root}) or in the placement's"
            f" scratch ({scratch})"
        ) from None


def read(
    root: Path,
    given: str,
    what: str,
    limit: int,
    opened: clonecheck.Opened | None = None,
    scratch: Path | None = None,
) -> bytes:
    """The content of the file `given` names: a regular file in the clone, outside `.git`,
    with no other hard link, opened without following a link or blocking (a FIFO), at most
    `limit` bytes. `opened` is the clone as `clonecheck.opened_clone` checked it. With
    `scratch` (recorded_scratch) a file under the placement's scratch is read the same way,
    the walk starting at `/`: no directory on the way to the scratch or below it is a
    link."""
    path, in_scratch = located(root, given, what, scratch)
    if in_scratch and scratch is not None:
        root, opened = scratch, None
    with _walk(root, path[:-1], opened, given, what, None, in_scratch) as directory:
        fd = _open_at(directory, path[-1], os.O_RDONLY | os.O_NONBLOCK, given, what)
    try:
        found = os.fstat(fd)
        if opened is not None and _same(found, os.fstat(opened.git)):
            raise Refused(f"{what} {given}: the clone's .git is not a file")
        if not stat.S_ISREG(found.st_mode):
            raise Refused(f"{what} {given}: not a plain file")
        if found.st_nlink != 1:
            raise Refused(f"{what} {given}: the file has other hard links")
        chunks: list[bytes] = []
        size = 0
        while size <= limit:
            chunk = os.read(fd, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    if size > limit:
        raise Refused(f"{what} {given}: over {limit} bytes")
    return b"".join(chunks)


def create(
    root: Path,
    given: str,
    what: str,
    fill: Callable[[IO[bytes]], None],
    opened: clonecheck.Opened | None = None,
    *,
    make: str | None = None,
    mode: int = 0o644,
    kept: Callable[[str], None] | None = None,
) -> None:
    """A new file at `given`, in the clone and outside `.git`, with what `fill` writes.
    `opened` is the clone as `clonecheck.opened_clone` checked it. An existing name is
    refused before `fill` runs and again when the file gets its name, so a race leaves it
    untouched: maity never replaces a file under a placement. The bytes go to a file of
    maity's own first (without a name where the system allows it); an exception from `fill`
    (a digest that does not match) gives no file the target's name. The descriptor `fill`
    wrote to is what gets the name (`_publish`). A named staging file is removed afterwards
    only while its name still holds it (`_drop_staging`); a name that holds another file is
    left and handed to `kept` (by default a line on standard error). `make` names a last
    directory created when missing."""
    path = names(root, given, what)
    exists = Refused(
        f"{what} {given}: exists; under a runner placement maity never replaces a file"
        " (--force included): remove it first or name another file"
    )
    with _walk(root, path[:-1], opened, given, what, make) as directory:
        shown = os.path.dirname(given)
        _new_file(directory, path[-1], fill, mode, exists, f"{what} {given}", shown, kept)


def create_in_git(
    folder: str,
    leaf: str,
    what: str,
    fill: Callable[[IO[bytes]], None],
    opened: clonecheck.Opened | None,
    *,
    mode: int = 0o644,
    kept: Callable[[str], None] | None = None,
) -> None:
    """A new file `leaf` in `.git/<folder>/` of the clone `opened` holds, with what `fill`
    writes: outside the work tree, where no test runner collects it and `git add -A` does not
    take it, and outside `.git/maity`, which the harness keeps the agent from reading. The
    folder is created 0700 when missing and opened from the checked `.git` without following
    a link; the file is made as `create` makes one, never over an existing name. `folder` is
    one of clonecheck.GIT_DIRS, so the clone check still passes afterwards."""
    said = f"{what} .git/{folder}/{leaf}"
    if not WALKS or opened is None:  # Windows
        raise Refused(
            f"{said}: this system cannot open a file without following links,"
            " so under a runner placement maity saves no such file here"
        )
    if folder not in clonecheck.GIT_DIRS or leaf in ("", os.curdir, os.pardir) or "/" in leaf:
        raise Refused(f"{said}: not a name maity saves a file under")
    exists = Refused(
        f"{said}: exists; under a runner placement maity never replaces a file"
        " (--force included): remove it first or name another file with -o"
    )
    with contextlib.suppress(FileExistsError):
        os.mkdir(folder, 0o700, dir_fd=opened.git)
    directory = _open_at(opened.git, folder, FOLDER, f".git/{folder}/{leaf}", what)
    try:
        _new_file(directory, leaf, fill, mode, exists, said, f".git/{folder}", kept)
    finally:
        os.close(directory)


def _new_file(
    directory: int,
    leaf: str,
    fill: Callable[[IO[bytes]], None],
    mode: int,
    exists: Refused,
    said: str,
    shown: str,
    kept: Callable[[str], None] | None,
) -> None:
    """The file `leaf` in `directory`, new, with what `fill` writes (`create`); `shown` is
    the directory as a refusal or a kept staging name names it."""
    try:
        os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        raise exists
    except FileNotFoundError:
        pass
    fd, part = _fresh(directory)
    try:
        with os.fdopen(os.dup(fd), "wb") as fh:
            fill(fh)
        os.fchmod(fd, mode)
        _publish(directory, fd, part, leaf, mode, exists, said)
    finally:
        try:
            if part is not None:  # while `fd` is open, so its inode is not reused
                staged = os.path.join(shown, part)
                _drop_staging(directory, part, os.fstat(fd), staged, kept or _say_kept)
        finally:
            os.close(fd)


def _drop_staging(
    directory: int, part: str, staged: os.stat_result, shown: str, kept: Callable[[str], None]
) -> None:
    """Remove maity's staging name `part` only while it holds the file maity staged (device
    and inode); a name that holds another file by then is left and handed to `kept`. POSIX
    has no removal of a name only while it holds a given file, so between this check and the
    removal a file put there by code that can write this directory can still be removed;
    such code can remove that file itself (cli/context/runner.md 818828af)."""
    try:
        there = os.stat(part, dir_fd=directory, follow_symlinks=False)
    except OSError:  # no name left, or none that can be checked: nothing is removed
        return
    if not _same(there, staged):
        kept(shown)
        return
    with contextlib.suppress(FileNotFoundError):
        os.unlink(part, dir_fd=directory)


def _say_kept(shown: str) -> None:
    print(
        f"maity: left {shown} in place: it no longer holds the file maity staged; check it and"
        " delete it yourself",
        file=sys.stderr,
    )


def _fresh(directory: int) -> tuple[int, str | None]:
    """A new, empty, readable and writable file of maity's own in `directory`: without a
    name (`O_TMPFILE`, Linux) where the file system has that, so no one can open it by a
    name meanwhile; else under a random name, created exclusively without following a link."""
    tmpfile = getattr(os, "O_TMPFILE", 0)
    if tmpfile:
        try:
            return os.open(".", tmpfile | os.O_RDWR, 0o600, dir_fd=directory), None
        except OSError as exc:
            if exc.errno not in (errno.EOPNOTSUPP, errno.EISDIR, errno.EINVAL, errno.ENOENT):
                raise
    part = f".maity-{secrets.token_hex(8)}.part"
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    return os.open(part, flags, 0o600, dir_fd=directory), part


def _publish(
    directory: int, fd: int, part: str | None, leaf: str, mode: int, exists: Refused, said: str
) -> None:
    """Give the file open as `fd` the name `leaf` in `directory`, never over an existing
    name, and never another file than this one: through `/proc/self/fd` where there is one
    (the open file itself is linked); else by its own name `part`, compared by device and
    inode with `fd` before and after the link. Where the file system has no hard links, a
    new file under `leaf` is filled from `fd`, not from a name."""
    own = os.fstat(fd)
    replaced = Refused(f"{said}: the file maity checked was replaced before it got its name;"
                       " nothing was saved")  # fmt: skip
    via_proc = os.path.isdir(PROC_FD)
    try:
        if via_proc:
            os.link(f"{PROC_FD}/{fd}", leaf, dst_dir_fd=directory, follow_symlinks=True)
        elif part is not None:
            if not _same(os.stat(part, dir_fd=directory, follow_symlinks=False), own):
                raise replaced
            os.link(part, leaf, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        else:  # a file without a name and no /proc to name it by: copied below
            raise OSError(errno.ENOSYS, "no name to link")
    except FileExistsError:
        raise exists from None
    except OSError as exc:
        # ENOENT through /proc: the open file has no name left (its name was taken by
        # another file, which then went away with it), and Linux links no such file.
        if exc.errno not in NO_HARD_LINKS and not (via_proc and exc.errno == errno.ENOENT):
            raise
        _copy(directory, fd, leaf, mode, exists, replaced, said)
        return
    # As in `_copy`: a name that holds another file now is refused and left alone; it is
    # not maity's file, and removing it could take someone else's.
    linked = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
    if not _same(linked, own):
        raise replaced


def _copy(
    directory: int, fd: int, leaf: str, mode: int, exists: Refused, replaced: Refused, said: str
) -> None:
    """A new file `leaf` in `directory`, created exclusively without following a link, with
    the bytes of `fd` from its start: maity's own descriptor, never a name reopened. It
    counts as saved, as the link does, when `leaf` names the file written here (device and
    inode) at the moment of that check; otherwise it is refused and the name is left alone,
    since what it names then is not maity's file. A failed write is not cleaned up by name
    either: POSIX has no removal of a name only while it names a given file, and a file put
    there in between would be the one removed. The refusal names the partial file instead."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        out = os.open(leaf, flags, mode, dir_fd=directory)
    except FileExistsError:
        raise exists from None
    try:
        written = os.fstat(out)
        offset = 0
        while chunk := os.pread(fd, CHUNK, offset):
            offset += len(chunk)
            view = memoryview(chunk)
            while view:
                view = view[os.write(out, view) :]
        os.fchmod(out, mode)
        try:
            named = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        except OSError:
            named = None
        if named is None or not _same(named, written):
            raise replaced
    except OSError as exc:
        raise Refused(
            f"{said}: writing the file failed ({exc.strerror or exc}); a partial file may be"
            " left under that name: delete it, then fetch the file again"
        ) from None
    finally:
        os.close(out)
