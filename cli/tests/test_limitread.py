"""Files on the agents' side, read from a place the runner knows (limitread, runner design
§15.7): a regular file below the anchor, reached without a link on the way, cut at the limit.
The anchor itself is the runner's own path and is opened as it stands, a link included."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import posix

from maity.runner import limitread

pytestmark = posix


def _tree(tmp_path: Path) -> Path:
    """`<tmp>/under/dir/f.txt` holding ten digits."""
    under = tmp_path / "under"
    (under / "dir").mkdir(parents=True)
    (under / "dir" / "f.txt").write_bytes(b"0123456789")
    return under


def test_a_regular_file_below_the_anchor_is_read(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    path = str(under / "dir" / "f.txt")
    assert limitread.take(path, under=str(under)) == b"0123456789"
    assert limitread.read(path, under=str(under)) == "0123456789"


def test_the_read_starts_at_the_offset_and_is_cut_at_the_limit(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    path = str(under / "dir" / "f.txt")
    assert limitread.take(path, limit=4, under=str(under)) == b"0123"
    assert limitread.take(path, 6, 100, under=str(under)) == b"6789"
    assert limitread.take(path, 10, 4, under=str(under)) == b""  # at the end: nothing, no error
    with pytest.raises(limitread.Behind):
        limitread.take(path, 11, 4, under=str(under))
    big = under / "big"
    big.write_bytes(b"x" * (200 * 1024))  # more than one chunk
    assert limitread.take(str(big), limit=150_000, under=str(under)) == b"x" * 150_000
    assert limitread.read(str(big), under=str(under)) == "x" * limitread.LIMIT_BYTES


def test_a_link_on_the_way_or_as_the_last_name_is_refused(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    (under / "via").symlink_to(under / "dir", target_is_directory=True)
    (under / "leaf").symlink_to(under / "dir" / "f.txt")
    for given in (under / "via" / "f.txt", under / "leaf"):
        with pytest.raises(OSError) as refused:
            limitread.take(str(given), under=str(under))
        assert not isinstance(refused.value, limitread.Behind)
        assert limitread.read(str(given), under=str(under)) is None


def test_a_fifo_or_a_directory_is_no_file(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    os.mkfifo(under / "pipe")
    for given in (under / "pipe", under / "dir"):  # the FIFO returns at once
        with pytest.raises(OSError, match="is not a regular file"):
            limitread.take(str(given), under=str(under))
        assert limitread.read(str(given), under=str(under)) is None


def test_a_missing_name_or_a_file_on_the_way_is_an_error(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    for given in (under / "none", under / "nodir" / "f.txt", under / "dir" / "f.txt" / "x"):
        with pytest.raises(OSError) as failed:
            limitread.take(str(given), under=str(under))
        assert type(failed.value) in (FileNotFoundError, NotADirectoryError), given
        assert limitread.read(str(given), under=str(under)) is None


@pytest.mark.parametrize("way", ["missing", "file", "link"])
def test_a_directory_on_the_way_fails_with_the_opens_own_error(tmp_path: Path, way: str) -> None:
    """A directory between the anchor and the file that is missing, a file or a link raises
    exactly what the open of that directory raised (a caller may catch FileNotFoundError),
    as the last name does: the class Python gives the open's errno, nothing wrapped. A link
    opened as a directory without following it is ENOTDIR on Linux, ELOOP elsewhere."""
    under = _tree(tmp_path)
    if way == "file":
        (under / "step").write_text("x")
    elif way == "link":
        (under / "step").symlink_to(under / "dir", target_is_directory=True)
    with pytest.raises(OSError) as failed:
        limitread.take(str(under / "step" / "f.txt"), under=str(under))
    found = failed.value
    expected = {"missing": (errno.ENOENT,), "file": (errno.ENOTDIR,)}
    assert found.errno in expected.get(way, (errno.ENOTDIR, errno.ELOOP, errno.EMLINK))
    assert type(found) is type(OSError(found.errno, "")), type(found)
    if way == "missing":
        assert type(found) is FileNotFoundError


def test_only_a_path_below_the_anchor_is_taken(tmp_path: Path) -> None:
    under = _tree(tmp_path)
    (tmp_path / "outside.txt").write_bytes(b"not below")
    for given in (f"{under}/../outside.txt", str(tmp_path / "outside.txt"), str(under)):
        with pytest.raises(OSError, match="is not inside"):
            limitread.take(given, under=str(under))
    # A `.` segment is folded away when the path is parsed: the same file is read.
    assert limitread.take(f"{under}/./dir/f.txt", under=str(under)) == b"0123456789"


def test_the_anchor_is_opened_as_it_stands_a_link_included(tmp_path: Path) -> None:
    """The anchor is the runner's own path (configured, or a clone it located): a link there
    is followed, while everything below it is the agents' and is not."""
    under = _tree(tmp_path)
    anchor = tmp_path / "anchor"
    anchor.symlink_to(under, target_is_directory=True)
    assert limitread.take(str(anchor / "dir" / "f.txt"), under=str(anchor)) == b"0123456789"


def test_without_dir_fd_each_step_is_looked_at_before_the_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where `open` takes no directory descriptor (Windows), each name on the way is looked
    at with lstat first, read at call time: a link, a FIFO or a directory is still refused."""
    under = _tree(tmp_path)
    (under / "via").symlink_to(under / "dir", target_is_directory=True)
    (under / "leaf").symlink_to(under / "dir" / "f.txt")
    os.mkfifo(under / "pipe")
    monkeypatch.setattr(os, "supports_dir_fd", set())
    assert limitread.take(str(under / "dir" / "f.txt"), limit=4, under=str(under)) == b"0123"
    for given, said in (
        (under / "via" / "f.txt", "is not a plain directory"),
        (under / "leaf", "is not a plain file"),
        (under / "pipe", "is not a plain file"),
        (under / "dir", "is not a plain file"),
    ):
        with pytest.raises(OSError, match=said):
            limitread.take(str(given), under=str(under))


def test_the_module_imports_only_the_standard_library_and_maity() -> None:
    """It runs with `-I` on the agents' side (`python -I -m maity.runner.limitread`): followed
    through, no module from anywhere but the standard library and maity is loaded, as
    test_scratchop checks for the scratch operations."""
    probe = (
        "import maity.runner.limitread; "
        "print('\\n'.join(sorted(m for m in set(sys.modules) "
        "if m.split('.')[0] not in sys.stdlib_module_names "
        "and m.split('.')[0] not in ('maity', '__main__'))))"
    )
    src = str(Path(limitread.__file__).resolve().parents[2])
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", f"import sys; sys.path.insert(0, {src!r}); {probe}"],
        capture_output=True, text=True, check=True, timeout=60,
    )  # fmt: skip
    assert done.stdout.strip() == ""
