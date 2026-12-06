from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from maity import proc


def test_prompts_are_off_and_stdin_is_closed(tmp_path: Path) -> None:
    script = 'printf "%s %s " "$GIT_TERMINAL_PROMPT" "$GCM_INTERACTIVE"; cat; echo end'
    result = proc.run(["sh", "-c", script], tmp_path)
    assert result.stdout == "0 never end\n"


def test_a_hanging_command_times_out(tmp_path: Path) -> None:
    with pytest.raises(proc.ToolError, match="did not answer"):
        proc.run(["sleep", "5"], tmp_path, timeout=0.2)


def test_a_missing_tool_is_named(tmp_path: Path) -> None:
    with pytest.raises(proc.ToolError, match="not installed"):
        proc.run(["maity-no-such-tool"], tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for the tool")
def test_a_relative_path_entry_is_never_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planted = tmp_path / "maity-test-tool"
    planted.write_text("#!/bin/sh\necho planted\n")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", "bin"]))
    assert proc.program("maity-test-tool") is None
    with pytest.raises(proc.ToolError, match="not installed"):
        proc.run(["maity-test-tool"], tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert proc.program("maity-test-tool") == str(planted)
    assert proc.run(["maity-test-tool"], tmp_path).stdout == "planted\n"


def test_git_refuses_a_remote_helper_the_clone_allows(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "protocol.ext.allow", "always"], check=True
    )
    result = proc.run([*proc.GIT, "ls-remote", f"ext::sh -c touch% {marker}"], tmp_path, timeout=10)
    assert result.returncode != 0
    assert not marker.exists()


def planted_bare(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A work tree holding `vendor/evil`, laid out as a bare repository whose
    `core.sshCommand` touches a marker: (work tree, bare directory, marker)."""
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--quiet", str(work)], check=True)
    inner = work / "vendor" / "evil"
    subprocess.run(["git", "init", "--quiet", "--bare", str(inner)], check=True)
    (inner / "sub").mkdir()
    marker = tmp_path / "ran"
    with (inner / "config").open("a") as config:
        config.write(f"[core]\n\tsshCommand = touch {marker}; false\n")
    return work, inner, marker


SSH_LINE = ["ls-remote", "ssh://example.invalid/x"]


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
def test_git_with_maity_s_pins_reads_no_config_of_a_discovered_bare_repository(
    tmp_path: Path,
) -> None:
    """git itself, given maity's `-c` list (`safe.bareRepository=explicit`), does not take the
    planted directory for the repository; the same git without that pin does (the control).
    Run directly, past `proc.run`'s own refusal, to show the pin on its own."""
    _, inner, marker = planted_bare(tmp_path)
    pin = ("-c", "safe.bareRepository=explicit")
    assert proc.GIT[-2:] == pin
    unpinned = subprocess.run([*proc.GIT[:-2], *SSH_LINE], cwd=inner, capture_output=True)
    assert unpinned.returncode != 0 and marker.exists(), "control: the planted command ran"
    marker.unlink()
    pinned = subprocess.run([*proc.GIT, *SSH_LINE], cwd=inner, capture_output=True)
    assert pinned.returncode != 0
    assert not marker.exists()


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
@pytest.mark.parametrize("where", [".", "sub"])
@pytest.mark.parametrize("pinned", [True, False], ids=["pinned", "as-older-git"])
def test_maity_starts_no_git_where_discovery_reaches_a_bare_layout(
    tmp_path: Path, where: str, pinned: bool
) -> None:
    """`proc.run` refuses on its own, before git starts, in the planted directory and below
    it, whatever the git: also with the `safe.bareRepository` pin left out, as a git older
    than 2.38 ignores it. Nothing runs, no configuration is read."""
    _, inner, marker = planted_bare(tmp_path)
    git = proc.GIT if pinned else proc.GIT[:-2]
    with pytest.raises(proc.ToolRefused, match="laid out as a bare repository"):
        proc.run([*git, *SSH_LINE], inner / where, timeout=10)
    assert not marker.exists()
    assert proc.bare_layout(inner / where) == inner.resolve()


def test_maity_still_runs_git_in_the_work_tree_its_git_dir_and_with_git_dir_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, inner, _ = planted_bare(tmp_path)
    (work / "src").mkdir()
    for cwd in (work, work / "src", work / "vendor", work / ".git", work / ".git" / "refs"):
        assert proc.bare_layout(cwd) is None, cwd
        assert proc.run([*proc.GIT, "rev-parse", "--git-dir"], cwd).returncode == 0, cwd
    named = proc.run([*proc.GIT, "--git-dir", str(inner), "rev-parse", "--git-dir"], work)
    assert named.returncode == 0
    monkeypatch.setenv("GIT_DIR", str(inner))  # the caller names the repository itself
    assert proc.run([*proc.GIT, "rev-parse", "--git-dir"], inner).returncode == 0


def test_a_linked_worktree_and_a_plain_directory_are_no_bare_layout(tmp_path: Path) -> None:
    """A `.git` file (a linked worktree, a submodule) stops discovery like a `.git`
    directory; a directory with only some of the layout is none."""
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: /nowhere\n")
    assert proc.bare_layout(tmp_path / "wt") is None
    half = tmp_path / "half"
    (half / "refs").mkdir(parents=True)
    (half / "HEAD").write_text("ref: refs/heads/main\n")
    assert proc.bare_layout(half) is None  # no objects, no commondir
    (half / "commondir").write_text("..\n")
    assert proc.bare_layout(half) == half.resolve()


def test_an_operators_transport_list_narrows_never_widens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL", raising=False)
    assert proc.allowed("https:ssh") == "https:ssh"
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")
    assert proc.allowed(proc.TRANSPORTS) == "https"
    assert proc.allowed("https:ssh") == "https"
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ext:file")
    assert proc.allowed("https:ssh") == ""


def test_git_keeps_an_operators_narrower_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "r.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")
    assert proc.run([*proc.GIT, "ls-remote", bare.as_uri()], tmp_path).returncode != 0
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    assert proc.run([*proc.GIT, "ls-remote", bare.as_uri()], tmp_path).returncode == 0


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for the tool")
def test_a_name_with_a_directory_is_a_path_the_caller_chose(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    tool = tmp_path / "sub" / "tool"
    tool.write_text("#!/bin/sh\necho hi\n")
    tool.chmod(0o755)
    assert proc.run(["sub/tool"], tmp_path).stdout == "hi\n"
