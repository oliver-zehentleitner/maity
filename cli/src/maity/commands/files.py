"""The files commands: `files put` uploads an attachment, `files get` fetches one into a file
or to standard output and checks its digest; split out of cli.py."""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import IO

from maity import (
    clonecheck,
    inclone,
    state,
    textsafe,
)
from maity.commands.common import (
    _attachment_line,
    _placement_clone,
    _read_upload,
    _text,
    _upload,
    file_name,
)
from maity.session import (
    EXIT_ERROR,
    EXIT_OK,
    EXIT_REFUSED,
    CommandError,
    Session,
    UsageError,
    _err,
)

# The largest file the CLI fetches: a re-encoded image may exceed the 10 MiB upload (8192 x
# 8192 RGBA is 256 MiB raw), so not that; but never what a broken hub claims.
FETCH_MAX = 256 * 1024 * 1024


def cmd_files_put(args: argparse.Namespace) -> int:
    data = _read_upload(args.file)
    if data is None:
        return EXIT_REFUSED
    session = Session(args.options)
    name = args.name if args.name is not None else os.path.basename(args.file)
    attachment = _upload(session, _text(name, "--name"), data)
    print(
        f"pending {_attachment_line(attachment)}; name it in a message within 24 hours "
        "(`attachments` in the body of `maity api POST …`)"
    )
    return EXIT_OK


_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)


def cmd_files_get(args: argparse.Namespace) -> int:
    """`GET …/attachments/{id}`, then `…/content` into a file or to standard output (§13).
    Under a placement into a new file in the clone only, never to standard output."""
    root = _placement_clone()
    if root is not None and args.output == "-":
        raise UsageError(
            "-o -: under a runner placement maity writes an attachment only into a new file in"
            " this clone; name one with -o <file>, or leave -o out for .git/maity-files/"
        )
    session = Session(args.options)
    meta = session.client.call("GET", session.project_path("attachments", args.id))
    if not isinstance(meta, dict):
        raise CommandError("the hub answered with no attachment")
    if meta.get("deleted_at") is not None:
        why = textsafe.inline(meta.get("deleted_reason") or "deleted")
        raise CommandError(f"{args.id} was taken out ({why}); its bytes are gone")
    size, digest = meta.get("size"), meta.get("sha256")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise CommandError("the hub's metadata has no size")
    if size > FETCH_MAX:
        raise CommandError(f"the hub says {size} bytes; the CLI fetches at most {FETCH_MAX}")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest.lower()):
        raise CommandError("the hub's metadata has no SHA-256 digest")
    name = file_name(meta.get("name"))
    described = f"{textsafe.inline(name)}, {size} bytes, {textsafe.inline(meta.get('type'))}"
    content = session.project_path("attachments", args.id, "content")
    check = hashlib.sha256()
    if args.output == "-":
        out = sys.stdout.buffer

        def emit(chunk: bytes) -> None:
            check.update(chunk)
            out.write(chunk)

        got = session.client.download(content, emit, size)
        out.flush()
        print(f"{args.id}: {described}", file=sys.stderr)
        if got != size or check.hexdigest() != digest.lower():
            _err("SHA-256 mismatch: the bytes written are not the ones the metadata names")
            return EXIT_ERROR
        return EXIT_OK
    if root is not None:

        def fill(fh: IO[bytes]) -> None:
            def save(chunk: bytes) -> None:
                check.update(chunk)
                fh.write(chunk)

            got = session.client.download(content, save, size)
            if got != size or check.hexdigest() != digest.lower():
                raise CommandError("SHA-256 mismatch: the hub sent other bytes; nothing was saved")

        try:
            with clonecheck.opened_clone(root) as opened:  # the root and .git, checked once
                if args.output:
                    inclone.create(root, args.output, "-o", fill, opened)
                else:  # outside the work tree, where the agent can read it
                    inclone.create_in_git(FILES_DIR, name, "files get", fill, opened)
        except (clonecheck.Refused, inclone.Refused) as exc:
            raise CommandError(str(exc)) from None
        saved = args.output or str(root / ".git" / FILES_DIR / name)
        print(f"saved {textsafe.inline(saved)} ({described})")
        return EXIT_OK
    target = Path(args.output) if args.output else _files_dir() / name
    if target.is_symlink():
        raise CommandError(f"{target} is a symbolic link; not writing through it")
    if target.is_dir():
        raise CommandError(f"{target} is a directory; give -o a file path")
    if not target.parent.is_dir():
        raise CommandError(f"{target.parent} is not a directory")
    if target.exists() and not args.force:
        raise CommandError(f"{target} exists; --force replaces it")
    # Into a fresh file beside the target, renamed into place once its digest matched: a
    # mismatch never leaves a file behind, and neither step follows a link at the target.
    fd, part = tempfile.mkstemp(prefix=".maity-", suffix=".part", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as fh:

            def save(chunk: bytes) -> None:
                check.update(chunk)
                fh.write(chunk)

            got = session.client.download(content, save, size)
            _readable_by_all(fh)
        if got != size or check.hexdigest() != digest.lower():
            raise CommandError("SHA-256 mismatch: the hub sent other bytes; nothing was saved")
        if args.force:
            os.replace(part, target)
        else:
            _place(part, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
    print(f"saved {textsafe.inline(target)} ({described})")
    return EXIT_OK


# Under a placement, the folder in the clone's `.git` an attachment is saved into without
# `-o` (one of clonecheck.GIT_DIRS); `.git/maity` itself is kept from the agent.
FILES_DIR = "maity-files"


def _files_dir() -> Path:
    """`files/` in the state directory (`<git common dir>/maity/files/` by default), created
    0700 when missing (§13): a file a sender named never lands in the work tree, where a test
    runner collects `conftest.py` or `test_x.py`, a build picks up a `Makefile`, and `git add
    -A` commits it (cli/context/commands.md). A link in its place is not followed."""
    try:
        directory = state.resolve_state_dir() / "files"
    except state.StateError as exc:
        raise CommandError(str(exc)) from None
    if directory.is_symlink():
        raise CommandError(f"{directory} is a symbolic link; not writing through it")
    try:
        directory.mkdir(mode=0o700)
        state.make_private(directory)  # exactly, whatever the umask
    except FileExistsError:
        # On Windows a clone may inherit write access for every user: someone else may have made
        # this folder, or the access list of a new one may have failed. POSIX keeps a folder
        # as its owner set it, and its clones are rarely open to others.
        if sys.platform == "win32" and directory.is_dir():
            state.check_private(directory, revoke="delete it, and a private one is made")
    if not directory.is_dir() or directory.is_symlink():
        raise CommandError(f"{directory} is not a directory")
    return directory


def _place(part: str, target: Path) -> None:
    """Give the checked file `part` the name `target`, never over an existing file, a race
    included: a hard link fails on an existing name. Where the file system has no hard links
    (vfat, some SMB and FUSE mounts), an exclusive create that follows no link, and a copy."""
    try:
        os.link(part, target)
        return
    except FileExistsError:
        raise CommandError(f"{target} exists; --force replaces it") from None
    except OSError as exc:
        if exc.errno not in NO_HARD_LINKS:
            raise
    # Windows has no such flag; O_EXCL there refuses a link at the name as well.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o644)
    except FileExistsError:
        raise CommandError(f"{target} exists; --force replaces it") from None
    try:
        with os.fdopen(fd, "wb") as out, open(part, "rb") as src:
            shutil.copyfileobj(src, out)
            _readable_by_all(out)
    except BaseException:
        os.unlink(target)
        raise


def _readable_by_all(fh: IO[bytes]) -> None:
    """A saved file is an ordinary file (0644), not `mkstemp`'s 0600. Windows has no such bits:
    it takes the access list of the folder it lands in."""
    if sys.platform != "win32":
        os.fchmod(fh.fileno(), 0o644)


NO_HARD_LINKS = (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS)
