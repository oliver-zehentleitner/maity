"""The one descriptor walk, bounded read and capability check (fdwalk): each way a step fails
has its kind, nothing the walk opened is left open, and only the standard library loads."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import posix

from maity import fdwalk

pytestmark = [
    posix,
    pytest.mark.skipif(not fdwalk.supported(), reason="no descriptor walk on this system"),
]


def _open_fds() -> set[str]:
    return set(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else set()


@pytest.fixture
def top(tmp_path: Path) -> Iterator[int]:
    """`tmp_path` opened, with `a/b/c` below it, a file, a link to `a` and a FIFO."""
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    (tmp_path / "a" / "f.txt").write_bytes(b"0123456789")
    (tmp_path / "link").symlink_to(tmp_path / "a", target_is_directory=True)
    os.mkfifo(tmp_path / "pipe")
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


def test_supported_reads_the_system_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fdwalk.supported()
    assert fdwalk.supported((os.rmdir, os.unlink))
    monkeypatch.setattr(os, "supports_dir_fd", {os.open})
    assert fdwalk.supported() and not fdwalk.supported((os.rmdir,))
    monkeypatch.setattr(os, "supports_dir_fd", set())
    assert not fdwalk.supported()
    monkeypatch.undo()
    monkeypatch.delattr(os, "O_NOFOLLOW")
    assert not fdwalk.supported()


def test_descend_opens_each_level_and_leaves_the_callers_descriptor(
    tmp_path: Path, top: int
) -> None:
    before = _open_fds()
    fd = fdwalk.descend(top, ["a", "b", "c"])
    try:
        assert os.path.samestat(os.fstat(fd), (tmp_path / "a" / "b" / "c").stat())
    finally:
        os.close(fd)
    same = fdwalk.descend(top, [])  # no names: a duplicate of the caller's own
    try:
        assert same != top and os.path.samestat(os.fstat(same), os.fstat(top))
    finally:
        os.close(same)
    os.fstat(top)  # still open
    assert _open_fds() == before


def test_descend_reads_its_names_once(tmp_path: Path, top: int) -> None:
    """A one-shot iterable, passed against the annotation, still gets the whole walk: the
    names are read once, for the check and the walk alike, not a duplicate of `top`."""
    names = (name for name in ["a", "b", "c"])
    fd = fdwalk.descend(top, names)  # type: ignore[arg-type]
    try:
        assert os.path.samestat(os.fstat(fd), (tmp_path / "a" / "b" / "c").stat())
    finally:
        os.close(fd)


@pytest.mark.parametrize(
    "names, kind, name",
    [
        (["link", "b"], "link", "link"),
        (["a", "f.txt"], "not_dir", "f.txt"),
        (["a", "none", "c"], "missing", "none"),
        (["pipe"], "not_dir", "pipe"),
    ],
)
def test_each_way_a_step_fails_has_its_kind_and_leaks_nothing(
    top: int, names: list[str], kind: str, name: str
) -> None:
    before = _open_fds()
    with pytest.raises(fdwalk.StepError) as failed:
        fdwalk.descend(top, names)
    assert (failed.value.kind, failed.value.name) == (kind, name)
    assert isinstance(failed.value.original, OSError)
    assert failed.value.errno == failed.value.original.errno and failed.value.errno is not None
    assert _open_fds() == before


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root opens any mode")
def test_a_step_that_may_not_be_opened_is_other(tmp_path: Path, top: int) -> None:
    (tmp_path / "a" / "b").chmod(0)
    try:
        with pytest.raises(fdwalk.StepError) as failed:
            fdwalk.descend(top, ["a", "b", "c"])
    finally:
        (tmp_path / "a" / "b").chmod(0o700)
    assert failed.value.kind == "other" and isinstance(failed.value.original, PermissionError)


def test_descend_makes_the_levels_it_is_asked_to(tmp_path: Path, top: int) -> None:
    old = os.umask(0)
    try:
        os.close(fdwalk.descend(top, ["m1", "m2"], make=0o750))
        os.close(fdwalk.descend(top, ["a", "n1", "n2"], make=lambda i, n: 0o700 if i else None))
        with pytest.raises(fdwalk.StepError):  # level 0 not made: `x` is missing
            fdwalk.descend(top, ["x", "y"], make=lambda i, n: 0o700 if i else None)
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "m1").stat().st_mode) == 0o750
    assert stat.S_IMODE((tmp_path / "m1" / "m2").stat().st_mode) == 0o750
    assert stat.S_IMODE((tmp_path / "a" / "n1" / "n2").stat().st_mode) == 0o700
    assert not (tmp_path / "x").exists()
    with pytest.raises(fdwalk.StepError) as failed:  # a link at a made name stays a link
        fdwalk.descend(top, ["link"], make=0o700)
    assert failed.value.kind == "link"


def test_a_check_that_refuses_a_level_closes_it(top: int) -> None:
    before = _open_fds()

    def refuse(fd: int, name: str) -> None:
        if name == "b":
            raise ValueError("not this one")

    with pytest.raises(ValueError, match="not this one"):
        fdwalk.descend(top, ["a", "b", "c"], check=refuse)
    assert _open_fds() == before


class _FailingClose:
    """`os.close` that really closes and then raises EIO on its `fail_on`-th call, as a close
    may report an error after releasing the number; it notes any number closed again without
    an open or dup handing it out in between (a second close of one descriptor)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fail_on: int) -> None:
        self.calls = 0
        self.again: list[int] = []
        self.gone: set[int] = set()
        real_close, real_open, real_dup = os.close, os.open, os.dup

        def close(fd: int) -> None:
            self.calls += 1
            if fd in self.gone:
                self.again.append(fd)
            real_close(fd)
            self.gone.add(fd)
            if self.calls == fail_on:
                raise OSError(errno.EIO, "Input/output error")

        def opened(*args: Any, **kwargs: Any) -> int:
            fd = real_open(*args, **kwargs)
            self.gone.discard(fd)
            return fd

        def dup(fd: int) -> int:
            new = real_dup(fd)
            self.gone.discard(new)
            return new

        monkeypatch.setattr(os, "close", close)
        monkeypatch.setattr(os, "open", opened)
        monkeypatch.setattr(os, "dup", dup)
        monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {opened})


needs_proc = pytest.mark.skipif(
    not os.path.isdir("/proc/self/fd"), reason="counts open descriptors in /proc/self/fd"
)


@needs_proc
@pytest.mark.parametrize("fail_on", [1, 2])
def test_a_close_that_fails_after_releasing_leaks_nothing_and_closes_nothing_twice(
    tmp_path: Path, top: int, monkeypatch: pytest.MonkeyPatch, fail_on: int
) -> None:
    """descend lets a level go only once the one below it is held: a close that releases the
    number and then reports an error neither leaves the new level unowned nor closes a
    number a second time (by then perhaps another opener's). The walk still answers."""
    before = len(_open_fds())
    closes = _FailingClose(monkeypatch, fail_on)
    fd = fdwalk.descend(top, ["a", "b", "c"])
    monkeypatch.undo()
    try:
        assert os.path.samestat(os.fstat(fd), (tmp_path / "a" / "b" / "c").stat())
    finally:
        os.close(fd)
    assert closes.calls >= fail_on and closes.again == []
    assert len(_open_fds()) == before


def _walked(tmp_path: Path) -> dict[str, Callable[[], object]]:
    """Each caller's walk over a small tree, as the next test drives it."""
    from maity import inclone
    from maity.runner import limitread, scratchop, worktree

    (tmp_path / "ws" / "a" / "b").mkdir(parents=True)
    (tmp_path / "ws" / "a" / "b" / "f.txt").write_bytes(b"x")
    clone = tmp_path / "clone"
    (clone / ".claude" / "worktrees" / "agent-x").mkdir(parents=True)
    (clone / ".git" / "worktrees" / "agent-x").mkdir(parents=True)
    gitdir = f"{clone / '.claude' / 'worktrees' / 'agent-x' / '.git'}\n"
    (clone / ".git" / "worktrees" / "agent-x" / "gitdir").write_text(gitdir)
    ws = tmp_path / "ws"

    def opened() -> None:
        with scratchop._opened(str(ws), ["a", "b"], make=False):
            pass

    return {
        "scratchop": opened,
        "limitread": lambda: limitread.take(str(ws / "a" / "b" / "f.txt"), under=str(ws)),
        "inclone": lambda: inclone.read(ws, str(ws / "a" / "b" / "f.txt"), "--body-file", 9),
        "worktree": lambda: worktree.registrations(str(clone)),
    }


@needs_proc
@pytest.mark.parametrize("caller", ["scratchop", "limitread", "inclone", "worktree"])
@pytest.mark.parametrize("fail_on", [1, 2, 3, 4, 5])
def test_each_caller_hands_descriptors_over_without_a_leak_or_a_second_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller: str, fail_on: int
) -> None:
    """The root a caller opened, and each descriptor it holds, is let go only once what
    replaces it is held: whichever close fails after releasing, nothing stays open and no
    number is closed twice. The call itself may fail on that close."""
    from maity import inclone

    run = _walked(tmp_path)[caller]
    before = len(_open_fds())
    closes = _FailingClose(monkeypatch, fail_on)
    with contextlib.suppress(OSError, inclone.Refused):
        run()
    monkeypatch.undo()
    assert closes.again == []
    assert len(_open_fds()) == before


NOT_ONE_NAME = ["", ".", "..", "a/f.txt", "a/", "/etc", "a\0b"]


@pytest.mark.parametrize("name", NOT_ONE_NAME)
def test_each_name_must_be_a_single_component(tmp_path: Path, top: int, name: str) -> None:
    """open_at, descend, read_regular and read_fd take only a name of one component: not
    empty, not `.` or `..`, no `/` (or the system's other separator), no NUL, not absolute.
    Anything else is refused before anything is made or opened: a missing earlier level
    (`new`, with `make` set) is not made either."""
    before = _open_fds()
    there = (sorted(os.listdir(tmp_path)), sorted(os.listdir(tmp_path / "a")))
    with pytest.raises(ValueError, match="not a single name"):
        fdwalk.open_at(top, name)
    for names in ([name], ["a", name], [name, "b"], ["new", name], ["new", "b", name]):
        with pytest.raises(ValueError, match="not a single name"):
            fdwalk.descend(top, names, make=0o700)
    with pytest.raises(ValueError, match="not a single name"):
        fdwalk.read_regular(top, name, 100)
    with pytest.raises(ValueError, match="not a single name"):
        fdwalk.read_fd(top, name, 100)
    assert _open_fds() == before
    assert (sorted(os.listdir(tmp_path)), sorted(os.listdir(tmp_path / "a"))) == there


def test_read_regular_reads_up_to_its_limit_and_only_a_regular_file(top: int) -> None:
    before = _open_fds()
    a = fdwalk.descend(top, ["a"])  # down to the file's directory first: one name per open
    try:
        assert fdwalk.read_regular(a, "f.txt", 10) == b"0123456789"
        with pytest.raises(fdwalk.TooLarge, match="^f.txt is larger than 9 bytes$"):
            fdwalk.read_regular(a, "f.txt", 9)
    finally:
        os.close(a)
    for name in ("a", "pipe"):  # the FIFO returns at once
        with pytest.raises(fdwalk.NotRegular, match=f"^{name} is not a regular file$"):
            fdwalk.read_regular(top, name, 100)
    with pytest.raises(FileNotFoundError):
        fdwalk.read_regular(top, "none", 100)
    with pytest.raises(OSError) as linked:
        fdwalk.read_regular(top, "link", 100)
    assert not isinstance(linked.value, (fdwalk.NotRegular, fdwalk.TooLarge))
    assert _open_fds() == before


@needs_proc
@pytest.mark.parametrize(
    "name, limit, raised",
    [("f.txt", 9, fdwalk.TooLarge), ("b", 100, fdwalk.NotRegular), ("f.txt", 10, None)],
)
def test_a_close_that_fails_after_a_refusal_leaves_the_refusal(
    top: int,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    limit: int,
    raised: type[OSError] | None,
) -> None:
    """When read_regular refuses the file (TooLarge, NotRegular) and the close of its
    descriptor then reports an error after releasing it, the caller still sees the refusal.
    A read that succeeded and whose close fails raises the close's error, as before. Either
    way the descriptor is closed once and nothing stays open."""
    a = fdwalk.descend(top, ["a"])
    try:
        before = len(_open_fds())
        closes = _FailingClose(monkeypatch, fail_on=1)
        with pytest.raises(OSError) as failed:
            fdwalk.read_regular(a, name, limit)
        monkeypatch.undo()
        if raised is None:
            assert type(failed.value) is OSError and failed.value.errno == errno.EIO
        else:
            assert type(failed.value) is raised
        assert closes.calls == 1 and closes.again == []
        assert len(_open_fds()) == before
    finally:
        monkeypatch.undo()
        os.close(a)


def test_read_fd_reads_past_one_chunk(tmp_path: Path) -> None:
    big = tmp_path / "big"
    big.write_bytes(b"x" * (3 * 1024 * 1024))
    fd = os.open(big, os.O_RDONLY)
    try:
        assert len(fdwalk.read_fd(fd, "big", 3 * 1024 * 1024)) == 3 * 1024 * 1024
        os.lseek(fd, 0, os.SEEK_SET)
        with pytest.raises(fdwalk.TooLarge):
            fdwalk.read_fd(fd, "big", 3 * 1024 * 1024 - 1)
    finally:
        os.close(fd)


def test_the_module_imports_only_the_standard_library() -> None:
    """The scratch operations and limitread import it and run with `-I` on the agents' side:
    followed through, it loads nothing but the standard library (test_scratchop's check)."""
    probe = (
        "import maity.fdwalk; "
        "print('\\n'.join(sorted(m for m in set(sys.modules) "
        "if m.split('.')[0] not in sys.stdlib_module_names "
        "and m.split('.')[0] not in ('maity', '__main__'))))"
    )
    src = str(Path(fdwalk.__file__).resolve().parents[1])
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", f"import sys; sys.path.insert(0, {src!r}); {probe}"],
        capture_output=True, text=True, check=True, timeout=60,
    )  # fmt: skip
    assert done.stdout.strip() == ""
