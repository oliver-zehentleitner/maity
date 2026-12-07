"""What a killed git leaves in a placement's `.git`, removed on placement start
(gitleftovers, tsk-t21af5gdhsnz): gc.pid and empty locks of the listed names only."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from maity.runner import gitleftovers

pytestmark = pytest.mark.skipif(not gitleftovers.supported(), reason="POSIX dir_fd ops")


def clone(tmp_path: Path) -> Path:
    repo = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_gc_pid_and_each_empty_lock_are_removed(tmp_path: Path) -> None:
    repo = clone(tmp_path)
    git = repo / ".git"
    (git / "gc.pid").write_text("12 agents03")  # a pid from the sandbox's namespace
    for name in gitleftovers.EMPTY_LOCKS:
        (git / name).write_bytes(b"")
    os.utime(git / "gc.pid", (1_700_000_000, 1_700_000_000))
    answer = gitleftovers.clear(str(repo))
    removed = {item["path"]: item for item in answer["removed"]}
    assert set(removed) == {f".git/{name}" for name in gitleftovers.NAMES}
    assert removed[".git/gc.pid"] == {"path": ".git/gc.pid", "size": 11, "mtime": 1_700_000_000}
    assert all(removed[f".git/{n}"]["size"] == 0 for n in gitleftovers.EMPTY_LOCKS)
    assert answer["kept"] == []
    for name in gitleftovers.NAMES:
        assert not (git / name).exists()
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
    answer = gitleftovers.clear(str(repo))
    assert answer["removed"] == []
    kept = {item["path"]: item["why"] for item in answer["kept"]}
    assert kept == {
        ".git/HEAD.lock": "not empty (21 bytes)",
        ".git/index.lock": "a symlink",
        ".git/packed-refs.lock": "not a regular file",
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
    answer = gitleftovers.clear(str(repo))
    assert answer == {"removed": [], "kept": [{"path": ".git/gc.pid", "why": "a symlink"}]}
    assert target.exists()


@pytest.mark.parametrize("layout", ["git_link", "repo_link", "missing", "no_git"])
def test_a_clone_or_git_dir_that_is_no_plain_directory_is_left_alone(
    tmp_path: Path, layout: str
) -> None:
    """A `.git` (or clone) that is a link is never entered, so a planted link cannot point the
    removal at another repository's locks; a missing one is no error."""
    real = clone(tmp_path / "real")
    (real / ".git" / "gc.pid").write_text("1 host")
    repo = tmp_path / "clone"
    if layout == "git_link":
        repo.mkdir()
        (repo / ".git").symlink_to(real / ".git")
    elif layout == "repo_link":
        repo.symlink_to(real)
    elif layout == "no_git":
        repo.mkdir()
    answer = gitleftovers.clear(str(repo))
    assert answer == {"removed": [], "kept": []}
    assert (real / ".git" / "gc.pid").exists()


def test_a_clean_clone_answers_nothing(tmp_path: Path) -> None:
    assert gitleftovers.clear(str(clone(tmp_path))) == {"removed": [], "kept": []}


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
    code = cli.main(["runner", "git-leftovers", "--repo", str(repo)])
    assert code == session_module.EXIT_REFUSED
    assert "does not run for a placed agent" in capsys.readouterr().err
    assert (repo / ".git" / "gc.pid").exists()


def test_the_cli_op_prints_its_answer_and_needs_a_repo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import argparse
    import json

    from maity import clonecheck
    from maity.runner import internal

    monkeypatch.delenv(clonecheck.PLACEMENT_ENV, raising=False)
    with pytest.raises(internal.Refused):
        internal.cmd_git_leftovers(argparse.Namespace(repo=None))
    repo = clone(tmp_path)
    (repo / ".git" / "HEAD.lock").write_bytes(b"")
    assert internal.cmd_git_leftovers(argparse.Namespace(repo=str(repo))) == 0
    answer = json.loads(capsys.readouterr().out)
    assert [item["path"] for item in answer["removed"]] == [".git/HEAD.lock"]
