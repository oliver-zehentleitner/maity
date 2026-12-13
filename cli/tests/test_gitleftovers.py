"""What a killed git leaves in a placement's `.git`, removed on placement start
(gitleftovers, tsk-t21af5gdhsnz): gc.pid and empty locks of the listed names only, the way to
`.git` anchored at the workspaces root."""

from __future__ import annotations

import errno
import os
import secrets
import subprocess
from pathlib import Path
from typing import Any

import pytest

from maity.runner import gitleftovers

pytestmark = pytest.mark.skipif(not gitleftovers.supported(), reason="POSIX dir_fd ops")

NOTHING: dict[str, Any] = {"removed": [], "kept": [], "skipped": None}


def kept_only(path: str, why: str) -> dict[str, Any]:
    return {**NOTHING, "kept": [{"path": path, "why": why, "size": None}]}


def clone(under: Path, *path: str) -> Path:
    repo = under.joinpath(*(path or ("proj", "clone")))
    repo.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_gc_pid_and_each_empty_lock_are_removed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "gc.pid").write_text("12 agents03")  # a pid from the sandbox's namespace
    for name in gitleftovers.EMPTY_LOCKS:
        (git / name).write_bytes(b"")
    os.utime(git / "gc.pid", (1_700_000_000, 1_700_000_000))
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    removed = {item["path"]: item for item in answer["removed"]}
    assert set(removed) == {f".git/{name}" for name in gitleftovers.NAMES}
    assert removed[".git/gc.pid"] == {"path": ".git/gc.pid", "size": 11, "mtime": 1_700_000_000}
    assert all(removed[f".git/{n}"]["size"] == 0 for n in gitleftovers.EMPTY_LOCKS)
    assert answer["kept"] == [] and answer["skipped"] is None
    for name in gitleftovers.NAMES:
        assert not (git / name).exists()
    assert not list(git.glob("*.maity-*"))  # nothing left under a private name
    assert (git / "HEAD").is_file() and (git / "config").is_file()  # the clone itself is intact


def test_a_lock_with_content_a_link_and_config_lock_are_kept(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "HEAD.lock").write_text("ref: refs/heads/main\n")  # a lock a git is writing
    target = tmp_path / "elsewhere"
    target.write_bytes(b"")
    (git / "index.lock").symlink_to(target)  # a link, even to an empty file
    (git / "packed-refs.lock").mkdir()  # not a regular file
    (git / "config.lock").write_bytes(b"")  # the sandbox's own placeholder: never touched
    (git / "gc.log").write_text("x")  # not a listed name
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer["removed"] == []
    kept = {item["path"]: (item["why"], item["size"]) for item in answer["kept"]}
    assert kept == {
        ".git/HEAD.lock": ("not_empty", 21),
        ".git/index.lock": ("symlink", None),
        ".git/packed-refs.lock": ("not_regular", None),
    }
    assert (git / "HEAD.lock").read_text() == "ref: refs/heads/main\n"
    assert (git / "index.lock").is_symlink() and target.exists()  # the link's target untouched
    assert (git / "packed-refs.lock").is_dir()
    assert (git / "config.lock").exists() and (git / "gc.log").exists()


def test_a_gc_pid_that_is_a_link_is_kept(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    target = tmp_path / "pid"
    target.write_text("1 host")
    (repo / ".git" / "gc.pid").symlink_to(target)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == {**NOTHING, "kept": [{"path": ".git/gc.pid", "why": "symlink", "size": None}]}
    assert target.exists()


@pytest.mark.parametrize(
    ("layout", "why"),
    [
        ("git_link", "link_on_the_way"),
        ("repo_link", "link_on_the_way"),
        ("project_link", "link_on_the_way"),
        ("no_git", "missing"),
        ("missing", "missing"),
    ],
)
def test_a_link_or_gap_anywhere_on_the_way_skips_the_cleanup(
    tmp_path: Path, layout: str, why: str
) -> None:
    """Each directory from the workspaces root down to `.git` is opened through its parent
    without following a link: a link at any level (the project, the clone, `.git`) or a gap
    skips the cleanup with the reason, and nothing is touched there or behind the link."""
    under = tmp_path / "ws"
    real = clone(tmp_path / "real", "repo")
    (real / ".git" / "gc.pid").write_text("1 host")
    under.mkdir()
    if layout == "git_link":
        (under / "proj" / "clone").mkdir(parents=True)
        (under / "proj" / "clone" / ".git").symlink_to(real / ".git")
    elif layout == "repo_link":
        (under / "proj").mkdir()
        (under / "proj" / "clone").symlink_to(real)
    elif layout == "project_link":
        (tmp_path / "otherproj").mkdir()
        (tmp_path / "otherproj" / "clone").symlink_to(real)
        (under / "proj").symlink_to(tmp_path / "otherproj")
    elif layout == "no_git":
        (under / "proj" / "clone").mkdir(parents=True)
    answer = gitleftovers.clear(str(under), str(under / "proj" / "clone"))
    assert answer == {**NOTHING, "skipped": why}
    assert (real / ".git" / "gc.pid").exists()


@pytest.mark.parametrize(
    "repo",
    [
        "/elsewhere/clone",
        "{under}",
        "{under}/../ws/proj/clone",
        "{under}/./proj/clone",  # a single dot, which PurePosixPath would drop
        "{under}/proj/./clone",
        "{under}/proj//clone",
        "{under}/proj/clone/",
        "{under}2/proj/clone",  # a sibling whose name only starts like the root
    ],
)
def test_a_path_outside_the_root_or_with_dots_is_skipped(tmp_path: Path, repo: str) -> None:
    under = tmp_path / "ws"
    clone(under)
    answer = gitleftovers.clear(str(under), repo.format(under=under))
    assert answer == {**NOTHING, "skipped": "outside_root"}


def test_a_trailing_slash_does_not_follow_a_link(tmp_path: Path) -> None:
    """A trailing slash would make the kernel resolve a final link before O_NOFOLLOW applies;
    the path is split as spelled, so its empty last component skips the cleanup."""
    under = tmp_path / "ws"
    real = clone(tmp_path / "real", "repo")
    (real / ".git" / "gc.pid").write_text("1 host")
    (under / "proj").mkdir(parents=True)
    (under / "proj" / "clone").symlink_to(real)
    answer = gitleftovers.clear(str(under), str(under / "proj" / "clone") + "/")
    assert answer["skipped"] == "outside_root"
    assert (real / ".git" / "gc.pid").exists()


def test_an_empty_lock_that_gains_content_before_the_pin_is_judged_by_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty lock that a git writes to after the lstat and before the pin is judged by the
    pin's fstat: kept as `not_empty`, with the size the pin saw."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "HEAD.lock").write_bytes(b"")
    real = gitleftovers._lstat

    def writing(name: str, *, dir_fd: int) -> Any:
        first = real(name, dir_fd=dir_fd)
        if name == "HEAD.lock":
            (git / "HEAD.lock").write_text("written meanwhile")  # same file, new content
        return first

    monkeypatch.setattr(gitleftovers, "_lstat", writing)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer["kept"] == [{"path": ".git/HEAD.lock", "why": "not_empty", "size": 17}]
    assert answer["removed"] == []
    assert (git / "HEAD.lock").read_text() == "written meanwhile"


def test_a_swap_right_after_the_pin_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live git deletes and recreates its empty `index.lock` right after the guard pinned and
    so judged the old one. On ext4 an unpinned old inode would give the new file its number
    (tsk-r5gcf0bfn7ye); the guard's own descriptor prevents that on every file system, and the
    test holds nothing open: the new lock is kept as `changed`, never unlinked."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._open
    new: list[int] = []

    def swapping(name: str, flags: int, *, dir_fd: int) -> int:
        fd = real(name, flags, dir_fd=dir_fd)
        if name == "index.lock" and not new:
            (git / "index.lock").unlink()
            (git / "index.lock").write_bytes(b"")  # the live git's new, empty lock
            new.append((git / "index.lock").stat().st_ino)
        return fd

    monkeypatch.setattr(gitleftovers, "_open", swapping)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "changed")
    assert (git / "index.lock").stat().st_ino == new[0]
    assert aside(git) == []


def aside(git: Path) -> list[str]:
    """The private directories (`<name>.maity-aside-<16 hex>`) still in `.git`."""
    return sorted(path.name for path in git.glob("*.maity-aside-*"))


def test_a_swap_after_the_entry_is_pinned_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live git deletes and recreates its empty lock after the guard has pinned the old one
    and before the rename: what is renamed aside is not the pinned inode (the pin keeps its
    number from being reused), so it is put back under its name, kept as `changed`."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._rename
    new: list[int] = []

    def swapping(src: str, dst: str, **fds: int) -> None:
        if src == "index.lock":
            (git / "index.lock").unlink()
            (git / "index.lock").write_bytes(b"")  # the live git's new, empty lock
            new.append((git / "index.lock").stat().st_ino)
        real(src, dst, **fds)

    monkeypatch.setattr(gitleftovers, "_rename", swapping)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "changed")
    assert (git / "index.lock").stat().st_ino == new[0]  # the new lock, back under its name
    assert aside(git) == []


def test_a_lock_made_while_the_entry_is_aside_keeps_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a git makes a new lock while the swapped one is aside, the put-back link fails
    rather than replace it: both stay, kept as `moved_aside`, which the runner logs."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._rename

    def swapping(src: str, dst: str, **fds: int) -> None:
        if src == "index.lock":
            (git / "index.lock").unlink()
            (git / "index.lock").write_text("the first git's lock")
        real(src, dst, **fds)
        if src == "index.lock":
            (git / "index.lock").write_text("a second git's lock")

    monkeypatch.setattr(gitleftovers, "_rename", swapping)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "moved_aside")
    assert (git / "index.lock").read_text() == "a second git's lock"
    [moved] = aside(git)
    prefix = "index.lock.maity-aside-"
    assert moved.startswith(prefix) and len(moved) == len(prefix) + 16
    assert (git / moved / "entry").read_text() == "the first git's lock"
    assert "moved_aside" in gitleftovers.KEPT
    # The next start reports the directory left aside, and leaves it as it is.
    again = gitleftovers.clear(str(tmp_path), str(repo))
    assert again["kept"][0] == {"path": ".git/index.lock", "why": "moved_aside", "size": None}
    assert (git / moved / "entry").read_text() == "the first git's lock"


def test_a_lock_that_gains_content_after_it_is_pinned_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same inode, written to between the pin and the rename: no longer empty, so it is
    put back with its content, kept as `changed`."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "HEAD.lock").write_bytes(b"")
    real = gitleftovers._rename

    def writing(src: str, dst: str, **fds: int) -> None:
        if src == "HEAD.lock":
            (git / "HEAD.lock").write_text("ref: refs/heads/main\n")
        real(src, dst, **fds)

    monkeypatch.setattr(gitleftovers, "_rename", writing)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/HEAD.lock", "changed")
    assert (git / "HEAD.lock").read_text() == "ref: refs/heads/main\n"
    assert aside(git) == []


def test_an_entry_that_cannot_be_put_back_stays_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A put-back link that fails for another reason (EPERM here) unlinks nothing: the
    swapped file stays under its private name, kept as `moved_aside`."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._rename

    def swapping(src: str, dst: str, **fds: int) -> None:
        if src == "index.lock":
            (git / "index.lock").unlink()
            (git / "index.lock").write_text("a live git's lock")
        real(src, dst, **fds)

    def refusing(*args: Any, **kwargs: Any) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(gitleftovers, "_rename", swapping)
    monkeypatch.setattr(gitleftovers, "_link", refusing)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "moved_aside")
    assert not (git / "index.lock").exists()
    [moved] = aside(git)
    assert (git / moved / "entry").read_text() == "a live git's lock"


def test_every_judgement_comes_from_the_pinned_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path lstat is only a pre-filter: even when it claims an empty regular file, the
    type and size come from fstat of the pinned descriptor (review round 1, point 1)."""
    repo = clone(tmp_path)
    git = repo / ".git"
    target = tmp_path / "elsewhere"
    target.write_bytes(b"")
    (git / "index.lock").symlink_to(target)
    (git / "HEAD.lock").write_text("ref: refs/heads/main\n")
    decoy = tmp_path / "decoy"
    decoy.write_bytes(b"")
    claimed = os.lstat(decoy)  # what a reused inode would show: regular and empty
    real = gitleftovers._lstat

    def claiming(name: str, *, dir_fd: int) -> Any:
        return claimed if name in ("index.lock", "HEAD.lock") else real(name, dir_fd=dir_fd)

    monkeypatch.setattr(gitleftovers, "_lstat", claiming)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    kept = {item["path"]: (item["why"], item["size"]) for item in answer["kept"]}
    assert kept == {".git/HEAD.lock": ("not_empty", 21), ".git/index.lock": ("symlink", None)}
    assert answer["removed"] == []
    assert (git / "index.lock").is_symlink() and target.exists()


def test_an_existing_file_at_a_private_name_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever already sits in `.git` under a name the guard could pick for its private
    place stays as it is (review round 1, point 2)."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    (git / "index.lock.maity-0123456789abcdef").write_text("someone's file")
    monkeypatch.setattr(secrets, "token_hex", lambda size: "0123456789abcdef")
    gitleftovers.clear(str(tmp_path), str(repo))
    assert (git / "index.lock.maity-0123456789abcdef").read_text() == "someone's file"


def test_an_existing_private_directory_name_keeps_the_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mkdir fails when the private name exists: nothing is moved or replaced, the entry is
    kept as `not_removed`, and what is there is reported as left aside (`moved_aside`)."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    (git / "index.lock.maity-aside-0123456789abcdef").write_text("someone's file")
    monkeypatch.setattr(secrets, "token_hex", lambda size: "0123456789abcdef")
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer["removed"] == []
    assert [(item["path"], item["why"]) for item in answer["kept"]] == [
        (".git/index.lock", "moved_aside"),
        (".git/index.lock", "not_removed"),
    ]
    assert (git / "index.lock").exists()
    assert (git / "index.lock.maity-aside-0123456789abcdef").read_text() == "someone's file"


def test_a_private_directory_that_cannot_be_opened_is_left_and_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the private directory just made cannot be opened and checked, the guard does not
    know what holds that name now: it removes nothing there, moves nothing, and reports the
    name as left aside (`moved_aside`) beside the kept entry (review round 2)."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._open

    def refusing(name: str, flags: int, *, dir_fd: int) -> int:
        if ".maity-aside-" in name:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(name, flags, dir_fd=dir_fd)

    monkeypatch.setattr(gitleftovers, "_open", refusing)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer["removed"] == []
    assert [(item["path"], item["why"]) for item in answer["kept"]] == [
        (".git/index.lock", "moved_aside"),
        (".git/index.lock", "not_removed"),
    ]
    assert (git / "index.lock").exists()
    [left] = aside(git)
    assert (git / left).is_dir() and not any((git / left).iterdir())


def test_a_private_directory_open_to_others_keeps_the_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A private directory that is not this user's alone (here: group and others may enter
    it) fails the check: it is removed, nothing is moved, the entry is kept."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._mkdir

    def opening(name: str, mode: int, *, dir_fd: int) -> None:
        real(name, mode, dir_fd=dir_fd)
        os.chmod(name, 0o750, dir_fd=dir_fd)  # noqa: S103 - group may enter: not private

    monkeypatch.setattr(gitleftovers, "_mkdir", opening)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "not_removed")
    assert (git / "index.lock").exists()
    assert aside(git) == []


def test_a_lock_with_a_second_link_is_kept(tmp_path: Path) -> None:
    """A git's own lock has one link; an empty lock that another name also holds is kept."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    os.link(git / "index.lock", tmp_path / "other-name")
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "changed")
    assert (git / "index.lock").exists() and (tmp_path / "other-name").exists()


def test_an_unlink_that_reaches_another_file_is_reported_as_swapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A writer with the guard's own rights swaps the entry in the private directory between
    the check and the unlink (the boundary the guard does not close): the pinned descriptor
    still counts a link afterwards, so the answer says `swapped`, not removed."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "index.lock").write_bytes(b"")
    real = gitleftovers._unlink
    done: list[bool] = []

    def swapping(path: str, *, dir_fd: int) -> None:
        if path == gitleftovers.ENTRY and not done:
            done.append(True)
            os.link(path, str(git / "judged-copy"), src_dir_fd=dir_fd)
            real(path, dir_fd=dir_fd)
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=dir_fd))
        real(path, dir_fd=dir_fd)

    monkeypatch.setattr(gitleftovers, "_unlink", swapping)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "swapped")
    assert (git / "judged-copy").exists()
    assert aside(git) == []


def test_a_fifo_is_kept_without_being_opened_for_data(tmp_path: Path) -> None:
    """The pin opens with O_PATH: a FIFO in a lock's place is judged by fstat and kept, and
    the open neither blocks nor reads it."""
    repo = clone(tmp_path)
    git = repo / ".git"
    os.mkfifo(git / "index.lock")
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer == kept_only(".git/index.lock", "not_regular")


def test_an_fstat_that_fails_keeps_the_entry_and_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An fstat of the pinned descriptor that fails (EIO on a network file system) keeps that
    entry as `unreadable`, and the next entries are still cleared."""
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "HEAD.lock").write_bytes(b"")
    (git / "index.lock").write_bytes(b"")
    real = os.fstat
    failed: list[bool] = []

    def failing(fd: int) -> os.stat_result:
        if not failed:
            failed.append(True)
            raise OSError(errno.EIO, "Input/output error")
        return real(fd)

    monkeypatch.setattr(os, "fstat", failing)
    answer = gitleftovers.clear(str(tmp_path), str(repo))
    assert answer["kept"] == [{"path": ".git/HEAD.lock", "why": "unreadable", "size": None}]
    assert [item["path"] for item in answer["removed"]] == [".git/index.lock"]
    assert (git / "HEAD.lock").exists() and not (git / "index.lock").exists()


def test_without_a_metadata_only_open_the_cleanup_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without O_PATH an open could read a FIFO or a device before its type is known, so the
    guard keeps everything (review round 1, point 3)."""
    repo = clone(tmp_path)
    (repo / ".git" / "index.lock").write_bytes(b"")
    monkeypatch.setattr(gitleftovers, "_PATH", 0)
    assert not gitleftovers.supported()
    assert gitleftovers.clear(str(tmp_path), str(repo)) == {**NOTHING, "skipped": "unsupported"}
    assert (repo / ".git" / "index.lock").exists()


def test_a_clean_clone_answers_nothing(tmp_path: Path) -> None:
    assert gitleftovers.clear(str(tmp_path), str(clone(tmp_path))) == NOTHING


# --- the supervisor's internal CLI surface (no agent-callable op) ------------------------------


@pytest.mark.parametrize("value", ["", "plc-0003", "../plc-0003"])
def test_the_cli_op_is_refused_for_a_placed_agent(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    value: str,
) -> None:
    """`maity runner git-leftovers` is the runner's placement-start step, not a placed agent's:
    cli.main refuses it for any MAITY_PLACEMENT (it is not in IN_SESSION), before it runs."""
    from maity import cli, clonecheck
    from maity import session as session_module
    from maity.runner import internal

    assert "git-leftovers" not in internal.IN_SESSION
    repo = clone(tmp_path)
    (repo / ".git" / "gc.pid").write_text("1 host")
    monkeypatch.setenv(clonecheck.PLACEMENT_ENV, value)
    code = cli.main(["runner", "git-leftovers", "--under", str(tmp_path), "--repo", str(repo)])
    assert code == session_module.EXIT_REFUSED
    assert "does not run for a placed agent" in capsys.readouterr().err
    assert (repo / ".git" / "gc.pid").exists()


def test_the_cli_op_prints_its_answer_and_needs_both_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import argparse
    import json

    from maity import clonecheck
    from maity.runner import internal

    monkeypatch.delenv(clonecheck.PLACEMENT_ENV, raising=False)
    repo = clone(tmp_path)
    for under, given in ((None, str(repo)), (str(tmp_path), None)):
        with pytest.raises(internal.Refused):
            internal.cmd_git_leftovers(argparse.Namespace(under=under, repo=given))
    (repo / ".git" / "HEAD.lock").write_bytes(b"")
    namespace = argparse.Namespace(under=str(tmp_path), repo=str(repo))
    assert internal.cmd_git_leftovers(namespace) == 0
    answer = json.loads(capsys.readouterr().out)
    assert [item["path"] for item in answer["removed"]] == [".git/HEAD.lock"]
