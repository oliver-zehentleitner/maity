from __future__ import annotations

import os
import subprocess
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any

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
        config.write(planted_ssh_command(marker))
    return work, inner, marker


def test_the_planted_config_stays_readable_with_a_windows_marker_path(tmp_path: Path) -> None:
    """The fixture's planted configuration with a Windows path for the marker is a
    configuration git reads (forward slashes); the same path written as Windows spells it is
    not (the control: git exits 128 on the backslashes as escapes). Checked here on any
    system, with a Windows path given as text."""
    windows = PureWindowsPath(r"C:\Users\runneradmin\AppData\Local\Temp\ran")
    raw = f"[core]\n\tsshCommand = touch {windows}; false\n"
    for written, readable in ((planted_ssh_command(windows), True), (raw, False)):
        bare = tmp_path / ("ok" if readable else "raw")
        subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
        with (bare / "config").open("a") as config:
            config.write(written)
        read = subprocess.run(
            ["git", "--git-dir", str(bare), "rev-parse", "--git-dir"], capture_output=True
        )
        assert (read.returncode == 0) is readable, (written, read.stderr)


def planted_ssh_command(marker: PurePath) -> str:
    """The planted `[core] sshCommand` that touches `marker`, with the path in forward
    slashes: a Windows path's backslashes are escapes in a git configuration value, and an
    invalid escape makes the whole file unreadable to git, even where the command never runs."""
    return f"[core]\n\tsshCommand = touch {marker.as_posix()}; false\n"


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
    directory; a `HEAD` alone, or `refs`/`objects` without one, is no layout; a `HEAD` beside
    any of `commondir`, `refs` or `objects` is one (wider than git, towards a refusal)."""
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: /nowhere\n")
    assert proc.bare_layout(tmp_path / "wt") is None
    for part in ("commondir", "refs", "objects"):
        layout = tmp_path / part / "x"
        layout.mkdir(parents=True)
        (layout / "HEAD").write_text("ref: refs/heads/main\n")
        assert proc.bare_layout(layout) is None, part  # a HEAD alone
        if part == "commondir":
            (layout / "commondir").write_text("../common\n")
        else:
            (layout / part).mkdir()
        assert proc.bare_layout(layout) == layout.resolve(), part
    no_head = tmp_path / "no-head"
    (no_head / "refs").mkdir(parents=True)
    (no_head / "objects").mkdir()
    assert proc.bare_layout(no_head) is None


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
def test_a_head_and_commondir_layout_without_refs_is_refused(tmp_path: Path) -> None:
    """A committed directory with only `HEAD` and a `commondir` naming a sibling that holds
    `objects`, `refs` and a planted `config`: git discovers it (refs and objects come from
    the common directory). The control runs git without the pin, as a git older than 2.38
    would, and the planted command runs; `proc.run` without the pin refuses before git
    starts, from the directory and below it."""
    work = tmp_path / "work"
    subprocess.run(["git", "init", "--quiet", str(work)], check=True)
    common = work / "vendor" / "common"
    subprocess.run(["git", "init", "--quiet", "--bare", str(common)], check=True)
    marker = tmp_path / "ran"
    with (common / "config").open("a") as config:
        config.write(planted_ssh_command(marker))
    linked = work / "vendor" / "linked"
    (linked / "sub").mkdir(parents=True)
    (linked / "HEAD").write_text("ref: refs/heads/main\n")
    (linked / "commondir").write_text("../common\n")
    assert not (linked / "refs").exists()
    old_git = proc.GIT[:-2]
    control = subprocess.run([*old_git, *SSH_LINE], cwd=linked / "sub", capture_output=True)
    assert control.returncode != 0 and marker.exists(), "control: the planted command ran"
    marker.unlink()
    for where in (linked, linked / "sub"):
        with pytest.raises(proc.ToolRefused, match="laid out as a bare repository"):
            proc.run([*old_git, *SSH_LINE], where, timeout=10)
    assert not marker.exists()


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
def test_dash_c_is_followed_and_git_dir_names_the_repository(tmp_path: Path) -> None:
    """`-C` before the subcommand moves where git looks, so the check follows it (each one
    relative to the last, as git applies them); a `--git-dir` given names the repository,
    so a run from inside a bare layout with it is not refused."""
    work, inner, marker = planted_bare(tmp_path)
    old_git = proc.GIT[:-2]
    for flags in (["-C", str(inner)], ["-C", "vendor", "-C", "evil/sub"]):
        with pytest.raises(proc.ToolRefused, match="laid out as a bare repository"):
            proc.run([*old_git, *flags, *SSH_LINE], work, timeout=10)
    assert not marker.exists()
    for flags in (["--git-dir", str(inner)], [f"--git-dir={inner}"]):
        named = proc.run([*proc.GIT, *flags, "rev-parse", "--git-dir"], inner)
        assert named.returncode == 0, flags
    # A `-C` after the subcommand is the subcommand's own argument, not git's.
    assert proc._git_target(["git", "log", "-C", str(inner)], work) == (work, False)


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


def test_git_hands_run_maity_s_git_with_the_arguments_as_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`proc.git` is `proc.run` with `GIT` in front: the arguments in their order,
    `--literal-pathspecs` before them only when asked, a timeout only when one is given (so
    `run`'s own default stands otherwise), and the result as it is, a non-zero exit included."""
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args[0], 3, "out", "err")

    monkeypatch.setattr(proc, "run", run)
    result = proc.git(tmp_path, "show", "HEAD:a b")
    assert (result.returncode, result.stdout, result.stderr) == (3, "out", "err")
    proc.git(tmp_path, "grep", "-e", "x", literal=True)
    proc.git(tmp_path, "status", timeout=2)
    assert calls == [
        (([*proc.GIT, "show", "HEAD:a b"], tmp_path), {}),
        (([*proc.GIT, "--literal-pathspecs", "grep", "-e", "x"], tmp_path), {}),
        (([*proc.GIT, "status"], tmp_path), {"timeout": 2}),
    ]


def test_git_starts_with_run_s_environment_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What reaches the start of the program is what `run` makes of the call: no prompt, the
    transports, and `run`'s timeout unless the caller gave one."""
    started: list[tuple[list[str], float, dict[str, str]]] = []

    def start(cmd: list[str], cwd: Path, timeout: float, env: dict[str, str], *more: Any) -> Any:
        started.append((cmd, timeout, env))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.delenv("GIT_ALLOW_PROTOCOL", raising=False)
    monkeypatch.setattr(proc, "_start", start)
    proc.git(tmp_path, "status")
    proc.git(tmp_path, "status", timeout=2)
    assert [(cmd, timeout) for cmd, timeout, _ in started] == [
        ([*proc.GIT, "status"], proc.TIMEOUT),
        ([*proc.GIT, "status"], 2),
    ]
    for _, _, env in started:
        assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ALLOW_PROTOCOL"] == proc.TRANSPORTS


def test_git_literal_takes_a_pathspec_as_the_path_it_names(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    for name in ("a.txt", "[ab].txt"):
        (tmp_path / name).write_text("x\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    as_pattern = proc.git(tmp_path, "ls-files", "--", "[ab].txt").stdout.splitlines()
    assert "a.txt" in as_pattern, "control: without literal the brackets are a pattern"
    literal = proc.git(tmp_path, "ls-files", "--", "[ab].txt", literal=True)
    assert literal.stdout.splitlines() == ["[ab].txt"]


@pytest.mark.skipif(os.name == "nt", reason="the planted command is a POSIX shell line")
@pytest.mark.parametrize("literal", [False, True])
def test_git_is_refused_where_run_refuses(tmp_path: Path, literal: bool) -> None:
    """No way around `run`: where discovery would reach a bare layout, `proc.git` starts
    nothing either."""
    _, inner, marker = planted_bare(tmp_path)
    with pytest.raises(proc.ToolRefused, match="laid out as a bare repository"):
        proc.git(inner, *SSH_LINE, literal=literal, timeout=10)
    assert not marker.exists()
