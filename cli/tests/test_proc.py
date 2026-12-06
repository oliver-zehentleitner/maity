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


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
def test_git_reads_no_config_of_a_bare_repository_laid_out_in_a_work_tree(tmp_path: Path) -> None:
    """A directory laid out as a bare repository inside a work tree (as a commit can carry
    it): maity's git run in it does not take it for the repository, so its `core.sshCommand`
    never runs. The same call without the `safe.bareRepository` pin runs it (the control)."""
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--quiet", str(work)], check=True)
    inner = work / "vendor" / "evil"
    subprocess.run(["git", "init", "--quiet", "--bare", str(inner)], check=True)
    marker = tmp_path / "ran"
    with (inner / "config").open("a") as config:
        config.write(f"[core]\n\tsshCommand = touch {marker}; false\n")
    line = ["ls-remote", "ssh://example.invalid/x"]
    pin = ("-c", "safe.bareRepository=explicit")
    assert proc.GIT[-2:] == pin
    unpinned = proc.run([*proc.GIT[:-2], *line], inner, timeout=10)
    assert unpinned.returncode != 0 and marker.exists(), "control: the planted command ran"
    marker.unlink()
    pinned = proc.run([*proc.GIT, *line], inner, timeout=10)
    assert pinned.returncode != 0
    assert not marker.exists()
    # A command that needs a repository is refused there, not served from the inner one.
    found = proc.run([*proc.GIT, "config", "--get", "core.sshCommand"], inner)
    assert str(marker) not in found.stdout
    assert proc.run([*proc.GIT[:-2], "config", "--get", "core.sshCommand"], inner).stdout
    # The work tree itself and a bare repository named explicitly still work.
    assert proc.run([*proc.GIT, "rev-parse", "--git-dir"], work).returncode == 0
    named = proc.run([*proc.GIT, "--git-dir", str(inner), "rev-parse", "--git-dir"], work)
    assert named.returncode == 0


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
