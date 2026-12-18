"""`maity files get` under a runner placement: without `-o` into the clone's `.git/maity-files/`,
with `-o` only into the clone outside its `.git`; never through a link and never over an
existing file (inclone, cli/context/runner.md). Outside a
placement it behaves as before (test_chats_files.py)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import fakehub
import pytest
from conftest import posix

from maity import cli, clonecheck, inclone
from maity import session as session_module

P = "/api/v1/projects/oliver/maity"
walks = pytest.mark.skipif(not inclone.WALKS, reason="no dir_fd or O_NOFOLLOW: refused here")


def attachment(**extra: Any) -> dict[str, Any]:
    return {"id": "att-0042", "name": "build-log.txt", "size": 5, "type": "text/plain",
            "kind": "file", "sha256": hashlib.sha256(b"hello").hexdigest(), "width": None,
            "height": None, "uploaded_by": "agt-b", "message_seq": None, "deleted_at": None,
            **extra}  # fmt: skip


@pytest.fixture
def served(fake: fakehub.FakeHub) -> fakehub.FakeHub:
    fake.routes[("GET", f"{P}/attachments/att-0042")] = lambda s: (200, attachment())
    fake.routes[("GET", f"{P}/attachments/att-0042/content")] = lambda s: (200, b"hello")
    return fake


@pytest.fixture
def placed(
    joined: Path, served: fakehub.FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """The joined clone (the working directory) under a placement, with the variables the
    runner sets for a session."""
    clone = Path.cwd()
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    private = tmp_path / "agent" / "git"
    private.mkdir(parents=True)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    return clone


def write_x(fh: IO[bytes]) -> None:
    fh.write(b"x")


def get(*extra: str) -> int:
    return cli.main(["files", "get", "att-0042", *extra])


def parts(directory: Path) -> list[Path]:
    return [p for p in directory.rglob("*") if p.name.endswith(".part")]


@posix
@walks
def test_the_default_lands_in_the_clones_git_maity_files(
    placed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = os.umask(0o022)
    try:
        assert get() == session_module.EXIT_OK
    finally:
        os.umask(old)
    saved = placed / ".git" / "maity-files" / "build-log.txt"
    assert saved.read_bytes() == b"hello"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o644
    assert stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    assert str(saved) in capsys.readouterr().out
    assert parts(placed) == []
    # The clone still passes the check, so the next maity call under the placement works.
    with clonecheck.opened_clone(placed):
        pass
    assert get() == session_module.EXIT_ERROR  # never over the one saved before


@posix
@walks
def test_a_collected_file_stays_out_of_the_work_tree(placed: Path, served: fakehub.FakeHub) -> None:
    served.routes[("GET", f"{P}/attachments/att-0042")] = lambda s: (
        200, attachment(name="conftest.py"))  # fmt: skip
    assert get() == session_module.EXIT_OK
    assert (placed / ".git" / "maity-files" / "conftest.py").read_bytes() == b"hello"
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--ignored"],
        cwd=placed, capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert status.stdout == ""
    assert not [p for p in placed.rglob("conftest.py") if ".git" not in p.parts]


@walks
def test_a_path_inside_the_clone_is_written(placed: Path) -> None:
    (placed / "docs").mkdir()
    assert get("-o", "docs/log.txt") == session_module.EXIT_OK
    assert (placed / "docs" / "log.txt").read_bytes() == b"hello"
    os.chdir(placed / "docs")  # relative to the working directory, as the agent wrote it
    assert get("-o", "../again.txt") == session_module.EXIT_OK
    assert (placed / "again.txt").read_bytes() == b"hello"


@walks
@pytest.mark.parametrize(
    "target", [".git/maity/git", ".git/maity/pull_requests", ".git/config", ".git/new", ".git"]
)
@pytest.mark.parametrize("force", [[], ["--force"]])
def test_a_path_into_git_is_refused(
    placed: Path, target: str, force: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    before = {p: p.read_bytes() for p in (placed / ".git").rglob("*") if p.is_file()}
    assert get("-o", target, *force) == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert ".git" in err and "saved" not in err
    after = {p: p.read_bytes() for p in (placed / ".git").rglob("*") if p.is_file()}
    assert after == before


@walks
def test_a_case_variant_of_git_is_refused_where_the_volume_folds_case(placed: Path) -> None:
    if not (placed / ".GIT").exists():
        pytest.skip("a case-sensitive file system: .GIT is another directory")
    assert get("-o", ".GIT/new") == session_module.EXIT_ERROR
    assert not (placed / ".git" / "new").exists()


@walks
def test_a_path_outside_the_clone_is_refused(
    placed: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    runners = tmp_path / "agent" / "git" / "git"
    for target in (str(home / ".profile"), "../outside.txt", str(runners)):
        assert get("-o", target, "--force") == session_module.EXIT_ERROR
        assert "not a file in this clone" in capsys.readouterr().err
    assert not (home / ".profile").exists() and not (placed.parent / "outside.txt").exists()
    assert not runners.exists()


@posix
@walks
def test_a_link_on_the_way_or_at_the_name_is_refused(
    placed: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (placed / "g").symlink_to(".git", target_is_directory=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (placed / "out").symlink_to(elsewhere, target_is_directory=True)
    victim = tmp_path / "victim"
    victim.write_bytes(b"keep")
    (placed / "leaf.txt").symlink_to(victim)
    for target in ("g/maity/git", "g/config", "out/x.txt"):
        assert get("-o", target, "--force") == session_module.EXIT_ERROR
        assert "a link; name the file itself" in capsys.readouterr().err
    assert get("-o", "leaf.txt", "--force") == session_module.EXIT_ERROR
    assert "exists" in capsys.readouterr().err
    assert not (placed / ".git" / "maity" / "git").exists()
    assert list(elsewhere.iterdir()) == [] and victim.read_bytes() == b"keep"


@posix
@walks
def test_maity_files_as_a_link_is_refused(placed: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (placed / ".git" / "maity-files").symlink_to(elsewhere, target_is_directory=True)
    assert get() == session_module.EXIT_ERROR
    assert list(elsewhere.iterdir()) == []


@posix
@walks
def test_the_folder_is_opened_without_following_a_link(tmp_path: Path) -> None:
    """Past the clone check (a link put there after it): the folder is not followed."""
    git = tmp_path / "git"
    git.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (git / "maity-files").symlink_to(elsewhere, target_is_directory=True)
    top = os.open(tmp_path, os.O_RDONLY)
    fd = os.open(git, os.O_RDONLY)
    opened = clonecheck.Opened(top, fd)
    try:
        with pytest.raises(inclone.Refused, match="a link"):
            inclone.create_in_git("maity-files", "x.txt", "files get", write_x, opened)
        with pytest.raises(inclone.Refused, match="not a name"):
            inclone.create_in_git("maity-files", "../x", "files get", write_x, opened)
    finally:
        os.close(fd)
        os.close(top)
    assert list(elsewhere.iterdir()) == []


@walks
def test_an_existing_file_is_never_replaced_force_or_not(
    placed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = placed / "out.txt"
    target.write_bytes(b"mine")
    for force in ([], ["--force"]):
        assert get("-o", "out.txt", *force) == session_module.EXIT_ERROR
        assert "never replaces a file (--force included)" in capsys.readouterr().err
    assert target.read_bytes() == b"mine"
    assert parts(placed) == []


@walks
def test_a_name_taken_during_the_download_is_kept(
    placed: Path, served: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    def racing(s: Any) -> tuple[int, bytes]:
        (placed / "late.txt").write_bytes(b"theirs")
        return 200, b"hello"

    served.routes[("GET", f"{P}/attachments/att-0042/content")] = racing
    assert get("-o", "late.txt", "--force") == session_module.EXIT_ERROR
    assert (placed / "late.txt").read_bytes() == b"theirs"
    assert parts(placed) == []


@walks
def test_a_mismatch_keeps_nothing(placed: Path, served: fakehub.FakeHub) -> None:
    served.routes[("GET", f"{P}/attachments/att-0042/content")] = lambda s: (200, b"HELLO")
    assert get("-o", "o.txt") == session_module.EXIT_ERROR
    assert not (placed / "o.txt").exists() and parts(placed) == []


def test_without_descriptors_maity_writes_no_file(
    placed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(inclone, "WALKS", False)
    assert get("-o", "o.txt") == session_module.EXIT_ERROR
    assert "cannot open a file without following links" in capsys.readouterr().err
    assert not (placed / "o.txt").exists()


def test_standard_output_is_refused_before_any_call(
    placed: Path, served: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    served.seen.clear()
    assert get("-o", "-") == session_module.EXIT_USAGE
    captured = capsys.readouterr()
    assert "-o -: under a runner placement" in captured.err and captured.out == ""
    assert served.seen == []  # refused before the metadata is fetched


def test_outside_a_placement_standard_output_still_works(
    joined: Path, served: fakehub.FakeHub, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    assert get("-o", "-") == session_module.EXIT_OK
    assert capsysbinary.readouterr().out == b"hello"


def test_a_session_without_the_runners_git_inode_writes_nothing(
    placed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(clonecheck.GIT_INODE_ENV)
    assert get("-o", "o.txt") == session_module.EXIT_ERROR
    assert not (placed / "o.txt").exists()


def test_outside_a_placement_force_still_replaces_and_any_path_is_taken(
    joined: Path, served: fakehub.FakeHub, tmp_path: Path
) -> None:
    target = tmp_path / "out.txt"
    target.write_bytes(b"mine")
    assert get("-o", str(target), "--force") == session_module.EXIT_OK
    assert target.read_bytes() == b"hello"
    assert (
        get("-o", ".git/fetched") == session_module.EXIT_OK
    )  # unchanged: no placement, no confinement
    assert (Path.cwd() / ".git" / "fetched").read_bytes() == b"hello"


@walks
def test_a_root_exchanged_after_the_check_is_not_written_to(
    placed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The walk starts at the root `opened_clone` checked with `.git`, by its descriptor: a
    directory put at the clone's path after the check gets nothing."""
    checked = clonecheck.opened_clone
    moved = placed.parent / "moved"

    @contextlib.contextmanager
    def then_exchanged(root: Path) -> Iterator[clonecheck.Opened | None]:
        with checked(root) as opened:
            os.rename(placed, moved)
            placed.mkdir()
            yield opened

    monkeypatch.setattr(clonecheck, "opened_clone", then_exchanged)
    assert get("-o", str(placed / "out.txt")) == session_module.EXIT_OK
    assert (moved / "out.txt").read_bytes() == b"hello"
    assert not (placed / "out.txt").exists()


@walks
@pytest.mark.parametrize("how", ["as-is", "named", "named-no-proc", "no-hard-links"])
def test_the_checked_bytes_are_what_gets_the_name(
    placed: Path,
    served: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    how: str,
) -> None:
    """While the download runs, another file takes the name of maity's file (`.maity-*.part`
    beside the target). What gets the target's name is the file maity wrote and checked, or
    nothing: never the other one. The other file stays under the staging name, and maity
    says so. `as-is` is this system's way (a file without a name on Linux); the others force
    a named file, without /proc, and without hard links."""
    if how != "as-is":
        monkeypatch.delattr(os, "O_TMPFILE", raising=False)
    if how == "named-no-proc":
        monkeypatch.setattr(inclone, "PROC_FD", str(placed / "no-proc"))
    if how == "no-hard-links":
        real_link = os.link

        def no_link(*args: Any, **kwargs: Any) -> None:
            raise OSError(errno.EPERM, "no hard links here")

        monkeypatch.setattr(os, "link", no_link)
    taken = staging_taken(placed)

    def racing(s: Any) -> tuple[int, bytes]:
        taken()
        return 200, b"hello"

    served.routes[("GET", f"{P}/attachments/att-0042/content")] = racing
    code = get("-o", "out.txt")
    if how == "no-hard-links":
        monkeypatch.setattr(os, "link", real_link)
    target = placed / "out.txt"
    if how == "named-no-proc":
        assert code == session_module.EXIT_ERROR and not target.exists()
    else:
        assert code == session_module.EXIT_OK and target.read_bytes() == b"hello"
    others_stay(placed, taken.names, capsys.readouterr().err)


class _Taker:
    """Puts another file at each staging name maity has in the clone's root when called."""

    def __init__(self, placed: Path) -> None:
        self.placed = placed
        self.names: list[str] = []

    def __call__(self) -> None:
        other = self.placed.parent / "other"
        for part in self.placed.glob(".maity-*.part"):
            other.write_bytes(b"OTHER")
            os.replace(other, part)
            self.names.append(part.name)


def staging_taken(placed: Path) -> _Taker:
    return _Taker(placed)


def others_stay(placed: Path, names: list[str], err: str) -> None:
    """Each staging name another file took still holds that file, and maity named it; no
    staging file of maity's own is left."""
    for name in names:
        assert (placed / name).read_bytes() == b"OTHER"
        assert f"left {name} in place" in err
    assert sorted(p.name for p in parts(placed)) == sorted(names)


@posix
@walks
@pytest.mark.parametrize("target", ["hooks/post-checkout", "maity/git"])
def test_a_link_put_at_the_clones_path_after_the_check_gets_nothing(
    placed: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """After the check, the clone's path names a link into its own `.git`: the walk still
    starts at the root that was checked, so nothing lands under `.git`."""
    checked = clonecheck.opened_clone
    moved = placed.parent / "moved"

    @contextlib.contextmanager
    def then_linked(root: Path) -> Iterator[clonecheck.Opened | None]:
        with checked(root) as opened:
            os.rename(placed, moved)
            placed.symlink_to(moved / ".git", target_is_directory=True)
            yield opened

    monkeypatch.setattr(clonecheck, "opened_clone", then_linked)
    before = {p: p.read_bytes() for p in (placed / ".git").rglob("*") if p.is_file()}
    for given in (str(placed / target), target):
        assert get("-o", given, "--force") == session_module.EXIT_ERROR
    after = {p: p.read_bytes() for p in (moved / ".git").rglob("*") if p.is_file()}
    assert {p.relative_to(placed): b for p, b in before.items()} == {
        p.relative_to(moved): b for p, b in after.items()
    }


@walks
def test_a_copy_whose_name_was_taken_meanwhile_is_not_reported_saved(
    placed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without hard links the file is copied under its name; when another file takes that
    name during the copy, the copy is refused like the link, and the other file is left as
    it is."""
    monkeypatch.delattr(os, "O_TMPFILE", raising=False)

    def no_link(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    monkeypatch.setattr(os, "link", no_link)
    real_pread = os.pread
    target = placed / "out.txt"
    other = placed.parent / "other"

    def taken(fd: int, size: int, offset: int) -> bytes:
        if offset == 0 and target.exists():
            target.rename(placed.parent / "ours-moved")
            other.write_bytes(b"OTHER")
            os.replace(other, target)
        return real_pread(fd, size, offset)

    monkeypatch.setattr(os, "pread", taken)
    assert get("-o", "out.txt") == session_module.EXIT_ERROR
    assert "was replaced before it got its name" in capsys.readouterr().err
    assert target.read_bytes() == b"OTHER"
    assert parts(placed) == []


@walks
def test_a_link_whose_name_was_taken_meanwhile_is_refused_and_left_alone(
    placed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """As with the copy: another file at the target's name right after the link is refused,
    and that file is left as it is."""
    real_link = os.link
    target = placed / "out.txt"
    other = placed.parent / "other"

    def then_taken(*args: Any, **kwargs: Any) -> None:
        real_link(*args, **kwargs)
        target.rename(placed.parent / "ours-moved")
        other.write_bytes(b"OTHER")
        os.replace(other, target)

    monkeypatch.setattr(os, "link", then_taken)
    assert get("-o", "out.txt") == session_module.EXIT_ERROR
    assert "was replaced before it got its name" in capsys.readouterr().err
    assert target.read_bytes() == b"OTHER"
    assert parts(placed) == []


@walks
def test_a_failed_copy_leaves_its_file_and_removes_nothing_by_name(
    placed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without hard links, a copy that fails part way is not cleaned up by name: a file put
    under that name in between would be the one removed. The refusal names the partial
    file; nothing under the target's name is ever removed."""
    monkeypatch.delattr(os, "O_TMPFILE", raising=False)

    def no_link(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    def failing(fd: int, size: int, offset: int) -> bytes:
        raise OSError(errno.EIO, "input/output error")

    real_unlink = os.unlink
    target = placed / "out.txt"
    other = placed.parent / "other"

    def replaced_first(path: Any, *args: Any, **kwargs: Any) -> None:
        if str(path) == "out.txt":  # a file put under the name just before a removal
            target.rename(placed.parent / "ours-moved")
            other.write_bytes(b"OTHER")
            os.replace(other, target)
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(os, "pread", failing)
    monkeypatch.setattr(os, "unlink", replaced_first)
    assert get("-o", "out.txt") == session_module.EXIT_ERROR
    err = capsys.readouterr().err
    assert "a partial file may be left under that name" in err and "out.txt" in err
    assert target.exists()  # the partial file, left in place; no other file was removed
    assert not (placed.parent / "ours-moved").exists()
    assert parts(placed) == []


@walks
@pytest.mark.parametrize("result", ["saved", "digest refused"])
def test_a_staging_name_taken_by_another_file_is_left_alone(
    placed: Path,
    served: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    result: str,
) -> None:
    """With a named staging file (no `O_TMPFILE`), another file takes its name during the
    download: whether the file is then saved or refused over its digest, maity removes
    nothing under that name and says it left it."""
    monkeypatch.delattr(os, "O_TMPFILE", raising=False)
    taken = staging_taken(placed)
    body = b"hello" if result == "saved" else b"HELLO"

    def racing(s: Any) -> tuple[int, bytes]:
        taken()
        return 200, body

    served.routes[("GET", f"{P}/attachments/att-0042/content")] = racing
    code = get("-o", "out.txt")
    target = placed / "out.txt"
    if result == "saved":
        assert code == session_module.EXIT_OK and target.read_bytes() == b"hello"
    else:
        assert code == session_module.EXIT_ERROR and not target.exists()
    assert taken.names, "the download ran while maity's staging file had a name"
    others_stay(placed, taken.names, capsys.readouterr().err)


# --- the walk's own wording, without a checked clone -----------------------------------------


@posix
@walks
def test_each_way_a_step_fails_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A step that is missing, a file in place of a directory, or a link: each refusal says
    which, with the path as given; a plain file on a plain way is read."""
    root = tmp_path / "clone"
    (root / "d").mkdir(parents=True)
    (root / "d" / "f.txt").write_bytes(b"hello")
    (root / "afile").write_text("x")
    (root / "out").symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.chdir(root)
    assert inclone.read(root, "d/f.txt", "--body-file", 100) == b"hello"
    for given, said in (
        ("nodir/f.txt", "no such file"),
        ("none.txt", "no such file"),
        ("afile/f.txt", "afile is not a directory"),
        ("out/f.txt", "a link; name the file itself (out is one)"),
    ):
        with pytest.raises(inclone.Refused) as refused:
            inclone.read(root, given, "--body-file", 100)
        assert str(refused.value) == f"--body-file {given}: {said}"


@posix
@walks
def test_without_a_checked_clone_a_root_that_is_a_link_is_refused(tmp_path: Path) -> None:
    """The clone's root is the agent's to change: without `opened_clone`'s descriptors it is
    opened here without following a link."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "f.txt").write_bytes(b"x")
    root = tmp_path / "clone"
    root.symlink_to(real, target_is_directory=True)
    given = str(root / "f.txt")
    with pytest.raises(inclone.Refused) as refused:
        inclone.read(root, given, "--body-file", 100)
    assert str(refused.value) == (
        f"--body-file {given}: {root} is a link; maity takes no path through it"
    )


@posix
@walks
def test_only_a_missing_last_directory_named_make_is_made_0700(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "clone"
    root.mkdir()
    monkeypatch.chdir(root)
    old = os.umask(0)
    try:
        inclone.create(root, "drop/x.txt", "-o", write_x, make="drop")
        with pytest.raises(inclone.Refused, match="no such file"):  # not on the way
            inclone.create(root, "a/drop/x.txt", "-o", write_x, make="drop")
        with pytest.raises(inclone.Refused, match="no such file"):  # not another name
            inclone.create(root, "other/x.txt", "-o", write_x, make="drop")
    finally:
        os.umask(old)
    assert stat.S_IMODE((root / "drop").stat().st_mode) == 0o700
    assert (root / "drop" / "x.txt").read_bytes() == b"x"
    assert not (root / "a").exists() and not (root / "other").exists()
