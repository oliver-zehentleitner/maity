"""The one descriptor walk, bounded read and capability check (fdwalk): each way a step fails
has its kind, nothing the walk opened is left open, and only the standard library loads."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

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


def test_read_regular_reads_up_to_its_limit_and_only_a_regular_file(top: int) -> None:
    before = _open_fds()
    assert fdwalk.read_regular(top, "a/f.txt", 10) == b"0123456789"
    with pytest.raises(fdwalk.TooLarge, match="^a/f.txt is larger than 9 bytes$"):
        fdwalk.read_regular(top, "a/f.txt", 9)
    for name in ("a", "pipe"):  # the FIFO returns at once
        with pytest.raises(fdwalk.NotRegular, match=f"^{name} is not a regular file$"):
            fdwalk.read_regular(top, name, 100)
    with pytest.raises(FileNotFoundError):
        fdwalk.read_regular(top, "none", 100)
    with pytest.raises(OSError) as linked:
        fdwalk.read_regular(top, "link", 100)
    assert not isinstance(linked.value, (fdwalk.NotRegular, fdwalk.TooLarge))
    assert _open_fds() == before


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
