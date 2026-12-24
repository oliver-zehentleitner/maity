from __future__ import annotations

import dataclasses
import json
import os
import shlex
import shutil
import stat
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from maity_runner import asuser, capabilities, config, join, operate, supervisor, targets, tmux
from maity_runner import cli as runner_cli
from maity_runner.asuser import AsUser, Ssh


def skip_unless_maity_is_installed() -> None:
    """Skip a test whose agents' side runs `python -I` with maity: `-I` ignores PYTHONPATH, so a
    run from the source tree without an installed maity cannot pass it (cd cli && make dev)."""
    import sys

    isolated = subprocess.run([sys.executable, "-I", "-c", "import maity"], check=False,
                              capture_output=True)  # fmt: skip
    if isolated.returncode != 0:
        pytest.skip(f"maity is not installed for {sys.executable}; -I ignores PYTHONPATH "
                    "(cd cli && make dev)")  # fmt: skip


CONFIG = """\
[hub]
url = "https://hub.example"
state_dir = "{root}/st"

[limits]
projects = ["oliver/maity"]
repositories = ["github.com/oliver-zehentleitner/*"]

[backend.local]
workspaces = "{root}/ws"
layout = "agent_user"
agent_user = "maity-agent"
tmux_socket = "{root}/agent-home/.maity-runner/tmux.sock"

[harness.stub]
"""


@pytest.fixture
def fake_sudo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A sudo that records its arguments and runs the command after `--` as ourselves."""
    bin_dir = tmp_path / "sbin"
    bin_dir.mkdir()
    log = tmp_path / "sudo.log"
    script = bin_dir / "sudo"
    script.write_text(
        f'#!/bin/sh\necho "$*" >> {log}\nwhile [ "$1" != "--" ]; do shift; done\nshift\n'
        'exec "$@"\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    return log


def load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> config.Config:
    monkeypatch.setattr(config, "home_of", lambda user: tmp_path / "agent-home")
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(root=tmp_path))
    (tmp_path / "st").mkdir(mode=0o700, exist_ok=True)
    return config.load(path)


def test_the_agents_side_lives_in_the_agent_users_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load(tmp_path, monkeypatch)
    assert cfg.local is not None
    assert cfg.local.agent_files == tmp_path / "agent-home" / ".maity-runner"
    assert config.unsupported(cfg) == []


def test_commands_go_through_sudo_with_only_the_environment_they_need() -> None:
    as_user = AsUser("maity-agent")
    assert as_user.argv(["maity", "join"], {"MAITY_STATE_DIR": "/c/.git/maity"}) == [
        "sudo", "-n", "-u", "maity-agent", "--", "env", "MAITY_STATE_DIR=/c/.git/maity",
        "maity", "join",
    ]  # fmt: skip
    assert AsUser().argv(["true"]) == ["true"]


def test_tmux_runs_as_the_agents_user(tmp_path: Path, fake_sudo: Path) -> None:
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    home = tmp_path / "agent-home" / ".maity-runner"
    backend = tmux.Tmux(home / "tmux.sock", home / "tmux.conf", str(tmp_path / "agent-home"),
                        "/usr/bin:/bin", home / "logs", run=run,
                        as_user=AsUser("maity-agent"))  # fmt: skip
    backend.start("maity_maity_agent-3", tmp_path, ["stub"], {}, "plc-0003", 1)
    # The sessions' shell is probed as the agents' user first (A2352), then the server starts.
    assert calls[0][:7] == ["sudo", "-n", "-u", "maity-agent", "--", "sh", "-c"]
    new = next(call for call in calls if "new-session" in call)
    assert new[:7] == ["sudo", "-n", "-u", "maity-agent", "--", "env", "-i"]
    assert all(call[:5] == ["sudo", "-n", "-u", "maity-agent", "--"] for call in calls)
    assert (home / "tmux.conf").read_text().startswith("set -g update-environment")
    assert "maity-agent -- sh -c mkdir -p" in fake_sudo.read_text()


def test_a_file_for_the_agents_side_is_written_without_gnu_install(
    tmp_path: Path, fake_sudo: Path
) -> None:
    """A host whose `install` refuses `-D` and whose `chmod` reads no options after the mode,
    as on one macOS host, still gets the file: 0600, in a new 0700 directory, replacing a link
    planted at the path (to a file or a directory) instead of writing through it, and refusing
    a directory at the path."""
    bsd = fake_sudo.parent / "sbin" / "install"  # first on the fixture's PATH
    bsd.write_text('#!/bin/sh\ncase " $* " in *" -D "*) echo "install: illegal option -- D" >&2;'
                   ' exit 64;; esac\nexec /usr/bin/install "$@"\n')  # fmt: skip
    bsd.chmod(0o755)
    # BSD `chmod` reads options only up to the mode; a `--` after the mode is a file to it.
    bsd_chmod = fake_sudo.parent / "sbin" / "chmod"
    bsd_chmod.write_text(
        "#!/bin/sh\n"
        "check() { while [ $# -gt 0 ]; do case $1 in --) shift; break;; -?*) shift;;"
        ' *) break;; esac; done; shift; for f; do [ "$f" = -- ] && return 1; done; return 0; }\n'
        'check "$@" || { echo "chmod: --: No such file or directory" >&2; exit 1; }\n'
        f'exec {shutil.which("chmod")} "$@"\n'
    )
    bsd_chmod.chmod(0o755)
    as_user = AsUser("maity-agent")
    target = tmp_path / "agent" / "new" / "file"
    assert as_user.write(target, "one\n") == target
    assert target.read_text() == "one\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("keep\n")
    target.unlink()
    target.symlink_to(elsewhere)
    as_user.write(target, "two\n")
    assert not target.is_symlink() and target.read_text() == "two\n"
    assert elsewhere.read_text() == "keep\n"
    assert [p.name for p in target.parent.iterdir()] == ["file"]  # no temporary file left
    linked_dir = tmp_path / "linked-dir"
    linked_dir.mkdir()
    target.unlink()
    target.symlink_to(linked_dir)
    as_user.write(target, "three\n")
    assert not target.is_symlink() and target.read_text() == "three\n"
    assert list(linked_dir.iterdir()) == []
    target.unlink()
    target.mkdir()
    with pytest.raises(OSError, match="is a directory"):
        as_user.write(target, "four\n")
    assert target.is_dir() and list(target.iterdir()) == []
    assert [p.name for p in target.parent.iterdir()] == ["file"]


def test_the_runner_files_stay_the_runners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """The agent files go to the agent's home; the credential and state stay in state_dir."""
    from test_supervisor import FakeTmux, placement

    cfg = load(tmp_path, monkeypatch)
    sup = supervisor.Supervisor(cfg, FakeTmux(), None, print, {})  # type: ignore[arg-type]
    assert sup.targets["local"].as_user.user == "maity-agent"
    ctx = sup._context(placement(), cfg.harnesses["stub"], workspace_for(cfg))
    assert ctx.agent_dir == tmp_path / "agent-home" / ".maity-runner" / "agents" / "plc-0003"
    assert ctx.agent_dir.is_dir() and ctx.as_user.user == "maity-agent"


def workspace_for(cfg: config.Config) -> Any:
    from maity_runner import workspace

    assert cfg.local is not None
    return workspace.locate(cfg.local.workspaces, "maity", "agent-3")


def test_the_join_runs_as_the_agents_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["argv"], seen["env"], seen["cwd"] = command, kwargs["env"], kwargs["cwd"]
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("maity_runner.join.subprocess.run", fake_run)
    from maity_runner import workspace

    place = workspace.Workspace(tmp_path / "c", "maity", "c")
    assert join.run_join(place, "https://h/join/T", "C", tmp_path, AsUser("maity-agent")) == (
        True, None
    )  # fmt: skip
    argv = seen["argv"]
    assert argv[:5] == ["sudo", "-n", "-u", "maity-agent", "--"]
    assert argv[5:7] == ["env", f"MAITY_STATE_DIR={place.credential.parent}"]
    assert seen["env"] is None and seen["cwd"] == Path("/")  # sudo resets the environment


def test_capabilities_say_the_runner_is_separate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load(tmp_path, monkeypatch)
    isolation = capabilities.build(cfg, {"stub": capabilities.Probe(None, None, None)})["targets"][
        0
    ]["isolation"]
    assert isolation == {"kind": "shared_user", "user": "maity-agent", "runner_separate": True}


def test_check_reports_a_missing_sudoers_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    load(tmp_path, monkeypatch)
    (fake_sudo.parent / "sbin" / "sudo").write_text("#!/bin/sh\nexit 1\n")
    code = runner_cli.main(["check", "--offline", "--config", str(tmp_path / "runner.toml")])
    assert code == 1
    assert "needs a sudoers rule" in capsys.readouterr().out


def test_check_passes_the_agent_user_prerequisites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    # `maity-runner check` asks the agents' side for `python -I -c "import maity"`.
    skip_unless_maity_is_installed()
    load(tmp_path, monkeypatch)
    (tmp_path / "ws").mkdir()
    (tmp_path / "agent-home").mkdir()
    runner_cli.main(["check", "--offline", "--config", str(tmp_path / "runner.toml")])
    out = capsys.readouterr().out
    assert "ok     sudo to maity-agent" in out
    assert "ok     maity-agent can run maity" in out
    assert f"ok     workspaces {tmp_path / 'ws'} (as maity-agent)" in out


def test_logs_are_read_as_the_agents_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:  # fmt: skip
    from maity_runner import serve

    from maity import state

    cfg = load(tmp_path, monkeypatch)
    assert cfg.local is not None
    logs = cfg.local.agent_files / targets.LOGS
    logs.mkdir(parents=True)
    (logs / "plc-0003.log").write_bytes(b"hello\n")
    state.save_state(cfg.state_dir, {"placements": [{"id": "plc-0003", "agent": "agent-3"}]},
                     name=serve.STATUS_FILE)  # fmt: skip
    assert (
        operate.cmd_logs(cfg, type("A", (), {"which": "agent-3", "follow": False, "raw": True})())
        == 0
    )
    assert capsysbinary.readouterr().out == b"hello\n"
    assert "-m maity.runner.limitread --under" in fake_sudo.read_text()  # never `tail`


def test_a_log_is_read_from_where_the_last_read_stopped(tmp_path: Path, fake_sudo: Path) -> None:
    from maity.runner import limitread

    skip_unless_maity_is_installed()  # through sudo, `python -I -m maity.runner.limitread`
    log = tmp_path / "plc.log"
    log.write_bytes(b"one\ntwo\n")
    for as_user in (AsUser(), AsUser("maity-agent")):
        assert as_user.read(log, 4, limit=100, under=tmp_path) == b"two\n"
        assert as_user.read(log, 8, limit=100, under=tmp_path) == b""
        assert as_user.read(log, 0, limit=3, under=tmp_path) == b"one"  # at most the limit
        with pytest.raises(limitread.Behind):  # the log was cut since: the reader starts over
            as_user.read(log, 9, limit=100, under=tmp_path)


@pytest.mark.parametrize("kind", ["fifo", "endless", "sparse"])
def test_a_clone_file_is_read_safely_through_sudo(
    tmp_path: Path, fake_sudo: Path, kind: str
) -> None:
    """On the agents' side, by the runner's own module: no link followed, no wait on a FIFO,
    a regular file only, never more than the limit."""
    from maity_runner import workspace
    from test_supervisor import plant, within

    skip_unless_maity_is_installed()
    (tmp_path / ".git").mkdir()
    plant(tmp_path / ".git" / "config", kind)
    as_user = AsUser("maity-agent")
    assert within(30, workspace.origin, tmp_path, as_user) is None
    with pytest.raises(OSError):
        within(30, lambda: as_user.read_whole(tmp_path / ".git" / "config", 1024, under=tmp_path))
    assert "-m maity.runner.limitread --under" in fake_sudo.read_text()


def test_a_directory_swapped_for_a_link_is_never_read_through(
    tmp_path: Path, fake_sudo: Path
) -> None:
    """Both readers, here and through sudo, walk down from the clone without following a
    link: a `.git` swapped for a link to a directory outside it is refused, not read."""
    from maity_runner import workspace

    skip_unless_maity_is_installed()
    clone, outside = tmp_path / "clone", tmp_path / "outside"
    (clone / ".git").mkdir(parents=True)
    (clone / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = https://example.invalid/in\n'
    )
    outside.mkdir()
    (outside / "config").write_text('[remote "origin"]\n\turl = https://example.invalid/out\n')
    for as_user in (AsUser(), AsUser("maity-agent")):
        assert workspace.origin(clone, as_user) == "https://example.invalid/in"
    (clone / ".git").rename(tmp_path / "moved")
    (clone / ".git").symlink_to(outside)
    for as_user in (AsUser(), AsUser("maity-agent")):
        assert workspace.origin(clone, as_user) is None
        with pytest.raises(OSError):
            as_user.read_whole(clone / ".git" / "config", 1024, under=clone)
    assert "-m maity.runner.limitread --under" in fake_sudo.read_text()


def test_a_read_through_sudo_that_does_not_end_is_cut_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """Whatever holds the read on the agents' side, it ends within READ_TIMEOUT as an
    OSError, which every caller handles, never as an exception that escapes them."""
    from maity_runner import asuser, workspace

    (fake_sudo.parent / "sbin" / "sudo").write_text("#!/bin/sh\nexec sleep 30\n")
    monkeypatch.setattr(asuser, "READ_TIMEOUT", 0.5)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text('[remote "origin"]\n\turl = x\n')
    with pytest.raises(OSError, match="did not end in time"):
        AsUser("maity-agent").read(tmp_path / ".git" / "config", limit=100, under=tmp_path)
    assert workspace.origin(tmp_path, AsUser("maity-agent")) is None


def test_the_agents_commands_never_read_the_runners_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr("maity_runner.asuser.subprocess.run", fake_run)
    AsUser("maity-agent").run(["true"])
    assert seen["stdin"] == subprocess.DEVNULL


def test_the_clone_as_the_agents_user_never_prompts_for_a_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_runner import workspace

    from maity import proc

    calls: list[tuple[list[str], dict[str, str] | None]] = []

    class Recorder(AsUser):
        def run(self, argv: Any, env: Any = None, **kwargs: Any) -> Any:  # type: ignore[override]
            calls.append((list(argv), env))
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        def exists(self, path: Path, kind: str = "-e") -> bool:
            return False

        def mkdir(self, path: Path) -> None:
            pass

    cfg = load(tmp_path, monkeypatch)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    with pytest.raises(workspace.Refused):  # the recorder clones nothing: no plain clone
        workspace.prepare(cfg, place, "https://github.com/oliver-zehentleitner/maity", "agt-3",
                          "plc-0003", None, Recorder("maity-agent"))  # fmt: skip
    clone = next(env for argv, env in calls if "clone" in argv)
    assert clone is not None and all(clone.get(k) == v for k, v in proc.NO_PROMPT.items())


def local_attach_hint(socket: Path, name: str, as_user: AsUser) -> str:
    """The attach line the local target gives for session `name` on `socket`."""
    backend = tmux.Tmux(socket, socket.parent / "tmux.conf", "/h", "/bin", socket.parent / "logs",
                        as_user=as_user)  # fmt: skip
    target = targets.Target("local", as_user, Path("/ws"), "/bin", 1, backend=backend)
    return target.attach_hint(name)


def test_the_attach_hint_goes_through_sudo() -> None:
    socket = Path("/home/maity-agent/.maity-runner/tmux.sock")
    assert local_attach_hint(socket, "maity_maity_agent-3", AsUser("maity-agent")) == (
        "sudo -u maity-agent tmux -S /home/maity-agent/.maity-runner/tmux.sock attach -t "
        "'=maity_maity_agent-3'"
    )
    assert local_attach_hint(socket, "maity_x_y", AsUser()).startswith("tmux -S ")


def test_the_attach_hint_quotes_the_exact_target_for_zsh() -> None:
    # zsh expands a bare word that starts with `=` (`=maity_x_y` to the path of a command
    # `maity_x_y`), which `shlex.quote` leaves bare.
    socket = Path("/srv/runner/tmux.sock")
    hint = local_attach_hint(socket, "maity_x_y", AsUser())
    assert hint.endswith(" -t '=maity_x_y'")
    assert shlex.split(hint) == tmux.attach_words(socket, "maity_x_y", AsUser())


def test_harnesses_are_probed_as_the_agents_user(tmp_path: Path, fake_sudo: Path) -> None:
    agent_bin = tmp_path / "agent-bin"
    agent_bin.mkdir()
    tool = agent_bin / "claude"
    tool.write_text("#!/bin/sh\necho '2.1.308 (Claude Code)'\n")
    tool.chmod(0o755)
    harness = config.Harness("claude-code", ("interactive",), "interactive", binary="claude")
    found = capabilities.probe(harness, f"{agent_bin}:/usr/bin:/bin", AsUser("maity-agent"))
    assert found.path == str(tool) and found.version == "2.1.308"
    assert "command -v" in fake_sudo.read_text()  # looked up as maity-agent, not the runner


def test_the_deny_lists_come_from_the_agents_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """In this layout the secrets to hide are the agents' user's, its own files hold every
    agent's socket and log, and only that user can list the clones it owns."""
    from test_supervisor import FakeTmux, placement

    cfg = load(tmp_path, monkeypatch)
    assert cfg.local is not None
    sibling = workspace_for(cfg).path.parent / "agent-4" / ".git" / "maity"
    sibling.mkdir(parents=True)
    sup = supervisor.Supervisor(cfg, FakeTmux(), None, print, {})  # type: ignore[arg-type]
    ctx = sup._context(placement(), cfg.harnesses["stub"], workspace_for(cfg))
    agent_home = tmp_path / "agent-home"
    assert agent_home / ".claude" in ctx.private and agent_home / ".ssh" in ctx.private
    assert cfg.local.agent_files.resolve() in ctx.private
    assert sibling.resolve() in ctx.private
    assert "-mindepth 2 -maxdepth 2 -print0" in fake_sudo.read_text()  # listed as maity-agent


def test_a_partial_clone_listing_refuses_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """find exits non-zero when a directory cannot be read, and what it did print may miss
    a credential: the sandbox must not start without that deny."""
    from maity_runner import workspace

    ws = tmp_path / "ws"
    (ws / "maity" / "agent-4" / ".git" / "maity").mkdir(parents=True)
    locked = ws / "other"
    locked.mkdir()
    locked.chmod(0)
    try:
        for as_user in (AsUser(), AsUser("maity-agent")):
            with pytest.raises(workspace.Refused) as refused:
                supervisor.other_credentials(ws, ws / "maity" / "agent-3", as_user)
            assert refused.value.reason == "harness_refused"
    finally:
        locked.chmod(0o700)


def test_the_sandbox_tools_are_found_as_the_agents_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """Claude Code's sandbox needs bubblewrap and socat on Linux, Seatbelt's sandbox-exec on
    macOS, each on the agents' PATH; elsewhere it is off whatever that PATH holds."""
    import sys

    agent_bin = tmp_path / "agent-home" / ".local" / "bin"
    agent_bin.mkdir(parents=True)
    for name in ("codex", "bwrap", "socat"):
        (agent_bin / name).write_text("#!/bin/sh\nexit 0\n")
        (agent_bin / name).chmod(0o755)
    path = f"{agent_bin}:/usr/bin:/bin"
    as_user = AsUser("maity-agent")
    assert capabilities.which("codex", path, as_user) == str(agent_bin / "codex")
    claude = config.Harness("claude-code", ("interactive",), "interactive", binary="claude")
    linux = sys.platform.startswith("linux")
    assert capabilities.sandbox_available(claude, path, as_user) is linux
    codex = config.Harness("codex", ("supervised",), "supervised", binary="codex")
    assert capabilities.sandbox_available(codex, path, as_user)  # `codex sandbox -- true`
    assert "command -v" in fake_sudo.read_text()
    monkeypatch.setattr(sys, "platform", "darwin")  # macOS: Seatbelt, not bwrap and socat
    assert not capabilities.sandbox_available(claude, path, as_user)
    (agent_bin / "sandbox-exec").write_text("#!/bin/sh\nexit 0\n")
    (agent_bin / "sandbox-exec").chmod(0o755)
    assert capabilities.sandbox_available(claude, path, as_user)
    monkeypatch.setattr(sys, "platform", "win32")  # no OS sandbox for Claude Code
    assert not capabilities.sandbox_available(claude, path, as_user)


def bsd_dd(bin_dir: Path) -> None:
    """A `dd` first on PATH that refuses every `iflag`, as macOS's does (`dd: unknown iflag
    nofollow`, exit 1, nothing on stdout)."""
    script = bin_dir / "dd"
    script.write_text(
        '#!/bin/sh\ncase " $* " in *" iflag="*) echo "dd: unknown iflag ${*##*iflag=}" >&2;'
        f' exit 1;; esac\nexec {shutil.which("dd")} "$@"\n'
    )  # fmt: skip
    script.chmod(0o755)


def test_a_limit_file_is_read_from_the_agents_side_as_their_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """Read as the agents' user by the runner's own module, so a host whose `dd` has no
    `iflag` (macOS) still gives the exit code; never through a link, never from a FIFO."""
    import os

    from maity_runner import adapters
    from test_supervisor import FakeTmux

    skip_unless_maity_is_installed()  # the module runs as `python -I -m maity.runner.limitread`
    bsd_dd(fake_sudo.parent / "sbin")
    cfg = load(tmp_path, monkeypatch)
    assert cfg.local is not None
    sup = supervisor.Supervisor(cfg, FakeTmux(), None, print, {})  # type: ignore[arg-type]
    path = cfg.local.agent_files / "agents" / "plc-0003" / adapters.LIMIT_FILE
    path.parent.mkdir(parents=True)
    path.write_text('{"exit_code": 75}')
    assert sup._limit_exit_code("plc-0003", sup.targets["local"]) == 75
    assert "-m maity.runner.limitread" in fake_sudo.read_text()
    path.unlink()
    path.symlink_to("/dev/zero")
    assert (
        sup._limit_exit_code("plc-0003", sup.targets["local"]) is None
    )  # a link is never followed
    path.unlink()
    os.mkfifo(path)
    assert sup._limit_exit_code("plc-0003", sup.targets["local"]) is None  # nor a FIFO


def test_the_agents_user_records_it_through_sudo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_sudo: Path
) -> None:
    """As the agents' user, by the runner's own module (`python -I -m maity.runner.trust`),
    in their home."""
    from maity_runner import adapters
    from test_adapters import context
    from test_trust import KEY

    skip_unless_maity_is_installed()
    home = tmp_path / "agent-home"
    home.mkdir()
    monkeypatch.setattr(AsUser, "home", lambda self: home)
    ctx = dataclasses.replace(context(tmp_path), as_user=AsUser("maity-agent"))
    ctx.clone.mkdir(parents=True)
    adapters.trust_clone(ctx)
    assert "-u maity-agent -- " in fake_sudo.read_text()
    assert "-I -m maity.runner.trust" in fake_sudo.read_text()
    assert json.loads((home / ".claude.json").read_text())["projects"] == {
        str(ctx.clone.resolve()): {KEY: True}
    }
    assert not (Path.home() / ".claude.json").exists()  # never the runner's own


def test_the_device_and_inode_of_a_path_read_the_same_through_sudo(
    tmp_path: Path, fake_sudo: Path
) -> None:
    """The runner records `.git`'s device and inode at a start (adapters.launch); the agents'
    side may be closed to the runner, so they are read there with `stat`, a link not
    followed."""
    real = tmp_path / "dot-git"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    for path in (real, link):
        found = os.lstat(path)
        expected = (found.st_dev, found.st_ino)
        assert AsUser("maity-agent").dev_inode(path) == AsUser().dev_inode(path) == expected
    assert "stat -c %d %i --" in fake_sudo.read_text()
    with pytest.raises(OSError, match="device and inode"):
        AsUser("maity-agent").dev_inode(tmp_path / "missing")


# A `find` that answers GNU's own options as BSD, macOS and busybox do: refused. `-mindepth`
# and `-maxdepth` only where a test allows them (`entries`; every one of those finds has them).
STRICT_FIND = (
    "#!/bin/sh\n"
    'for a; do case "$a" in -printf|-fprintf{depth}) '
    'echo "find: unknown predicate $a" >&2; exit 1;; esac; done\n'
    'exec {find} "$@"\n'
)


def _userland(bin_dir: Path, userland: str, *, depth: bool) -> None:
    """`find` (and for busybox `printf`) in `bin_dir`, ahead of the system's on PATH."""
    if userland == "busybox":
        busybox = shutil.which("busybox")
        if busybox is None:
            pytest.skip("no busybox on this host")
        for tool in ("find", "printf"):
            (bin_dir / tool).write_text(f'#!/bin/sh\nexec {busybox} {tool} "$@"\n')
            (bin_dir / tool).chmod(0o755)
        return
    find = shutil.which("find", path="/usr/bin:/bin")
    assert find is not None
    refused = "" if depth else "|-mindepth|-maxdepth"
    (bin_dir / "find").write_text(STRICT_FIND.format(find=find, depth=refused))
    (bin_dir / "find").chmod(0o755)


def _odd_tree(root: Path) -> None:
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "full").write_text("x" * 100)
    (root / "a" / "empty").write_bytes(b"")
    (root / "with space").write_text("y")
    (root / "new\nline").write_text("z")
    (root / "100% %s").write_bytes(b"")  # printf formats nothing from an operand
    (root / "back\\0slash").write_text("w")
    (root / "link").symlink_to(root / "missing")
    (root / "linked-dir").symlink_to(root / "a", target_is_directory=True)
    os.mkfifo(root / "fifo")


@pytest.mark.parametrize("userland", ["refuses-gnu-options", "busybox"])
def test_the_agents_side_lists_a_tree_with_posix_find_options_only(
    tmp_path: Path, fake_sudo: Path, userland: str
) -> None:
    """tsk-1xv8fjfzbh93: the listing through sudo (and over ssh, the same argv) used GNU's
    `find -printf`, which BSD, macOS and busybox refuse, so every start there failed as no
    plain clone. With a `find` that refuses `-printf` and `-mindepth`, and with busybox's,
    it lists what the runner's own walk lists: kinds alike, a link never followed, and a
    file's size known as empty or not."""
    _userland(fake_sudo.parent / "sbin", userland, depth=False)
    root = tmp_path / "tree"
    root.mkdir()
    _odd_tree(root)
    here = sorted((where, kind, min(size, 1) if kind == "f" else 0)
                  for where, kind, size in AsUser().tree(root))  # fmt: skip
    there = sorted(AsUser("maity-agent").tree(root))
    assert there == here
    assert ("a/b/full", "f", 1) in there and ("a/empty", "f", 0) in there
    assert ("linked-dir", "l", 0) in there and ("fifo", "?", 0) in there
    assert not any(where.startswith("linked-dir/") for where, _, _ in there)


@pytest.mark.parametrize("userland", ["refuses-gnu-options", "busybox"])
def test_the_agents_side_lists_one_level_without_gnu_printf(
    tmp_path: Path, fake_sudo: Path, userland: str
) -> None:
    """`entries` (gc's scratch listing) used `-printf` too; it keeps `-mindepth` and
    `-maxdepth`, which GNU, BSD, macOS and busybox all have."""
    _userland(fake_sudo.parent / "sbin", userland, depth=True)
    root = tmp_path / "tree"
    root.mkdir()
    _odd_tree(root)
    for depth in (1, 2):
        assert sorted(AsUser("maity-agent").entries(root, depth)) == sorted(
            AsUser().entries(root, depth)
        )


# --- a name that goes while the listing reads (tsk-p5d5nza8vkt3) -------------------------------


def _tree_in_motion(root: Path) -> None:
    """Three levels with a temporary name of a write at each, as `state.write_file` leaves
    them for a moment (`.<name>.<random>.tmp`), between names that stay."""
    (root / "a" / "b").mkdir(parents=True)
    (root / "z").mkdir()
    for where in (root, root / "a", root / "a" / "b"):
        (where / "kept").write_text("x")
        (where / ".pid.k3j2.tmp").write_text("x")
        (where / "last").write_text("x")
    (root / "z" / "kept").write_text("x")


@pytest.fixture(params=["by handle", "by path names"])
def form(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Both forms of the runner's own listing: by directory handle (tsk-1n85bfjsd5bs), and the
    walk by path names that a platform without such calls keeps."""
    by_handle = request.param == "by handle"
    if by_handle and not asuser._BY_HANDLE:
        pytest.skip("no listing by handle on this platform")
    monkeypatch.setattr(asuser, "_BY_HANDLE", by_handle)
    return str(request.param)


def _removed(victim: Path) -> None:
    if victim.is_dir() and not victim.is_symlink():
        shutil.rmtree(victim)
    else:
        victim.unlink()


def _denied() -> None:
    raise PermissionError(13, "Permission denied")


def _gone_when_looked_at(
    monkeypatch: pytest.MonkeyPatch, victim: Path, how: str = "look", then: Any = None,
    instead: Any = None,
) -> list[str]:  # fmt: skip
    """`victim` is there for the listing of its directory and changed at the listing's next
    call about it itself, with no pause: at its first look (`how` "look": the `lstat` of its
    name, by path or relative to its directory's handle; by handle a directory's first look
    is its opening) or at its opening as a directory (`how` "open": `scandir` of its path, or
    the open relative to its directory's handle). There it is removed and `then` is run (a
    file or a link put in its place), or `instead` is run alone (an error raised). The calls
    this was done at."""
    seen: list[str] = []
    stat_, lstat_, scandir_, open_ = os.stat, os.lstat, os.scandir, os.open
    held = stat_(victim.parent)

    def is_it(path: Any, dir_fd: int | None) -> bool:
        if seen:
            return False  # once; and what is done to it then looks at it as ever
        if dir_fd is None:
            return isinstance(path, (str, Path)) and Path(path) == victim
        there = os.fstat(dir_fd)
        return path == victim.name and (there.st_dev, there.st_ino) == (held.st_dev, held.st_ino)

    def now(call: str) -> None:
        seen.append(call)
        if instead is not None:
            instead()
            return
        _removed(victim)
        if then is not None:
            then()

    def late_stat(path: Any, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> Any:
        if how == "look" and not follow_symlinks and is_it(path, dir_fd):
            now("lstat")
        return stat_(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    def late_lstat(path: Any, *, dir_fd: int | None = None) -> Any:
        if how == "look" and is_it(path, dir_fd):
            now("lstat")
        return lstat_(path, dir_fd=dir_fd)

    def late_scandir(path: Any = ".") -> Any:
        if how == "open" and is_it(path, None):
            now("scandir")
        return scandir_(path)

    def late_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if dir_fd is not None and is_it(path, dir_fd):
            now("open")
        return open_(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "stat", late_stat)
    monkeypatch.setattr(os, "lstat", late_lstat)
    monkeypatch.setattr(os, "scandir", late_scandir)
    monkeypatch.setattr(os, "open", late_open)
    return seen


@pytest.mark.parametrize("depth", [1, 2, 3])
def test_a_listing_leaves_out_a_file_that_is_gone_when_it_is_looked_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, depth: int
) -> None:
    """A write on the agents' side renames a temporary file over its path. A listing that
    read the temporary name and looks at it after the rename met no failure: the name is not
    there, and every other name is listed as before, in the order it was."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    before = AsUser().entries(root, depth)
    under = [root, root / "a", root / "a" / "b"][depth - 1]
    inside = str((under / ".pid.k3j2.tmp").relative_to(root))
    assert (inside, "f") in before and len(before) >= 3
    seen = _gone_when_looked_at(monkeypatch, under / ".pid.k3j2.tmp")
    assert AsUser().entries(root, depth) == [entry for entry in before if entry[0] != inside]
    assert seen == ["lstat"]


@pytest.mark.parametrize("how", ["look", "open"])
def test_a_listing_leaves_out_a_directory_that_is_gone_before_it_is_gone_into(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, how: str
) -> None:
    root = tmp_path / "tree"
    _tree_in_motion(root)
    before = AsUser().entries(root, 2)
    seen = _gone_when_looked_at(monkeypatch, root / "a", how)
    assert AsUser().entries(root, 2) == [("z/kept", "f")]
    assert len(seen) == 1 and ("z/kept", "f") in before and ("a/b", "d") in before


def test_a_listing_leaves_out_a_directory_that_became_a_file_before_it_is_gone_into(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    """Seen as a directory, and a file by the time it is opened (ENOTDIR): no directory to go
    into any more, as a listing a moment later would say."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    seen = _gone_when_looked_at(
        monkeypatch, root / "a", "open", then=lambda: (root / "a").write_text("a file now")
    )
    assert AsUser().entries(root, 2) == [("z/kept", "f")]
    assert seen == ["open" if form == "by handle" else "scandir"] and (root / "a").is_file()


def test_a_listing_of_a_directory_that_is_not_there_fails_as_before(
    tmp_path: Path, form: str
) -> None:
    """Only names below the directory asked for may go: that directory itself not being
    there is no empty listing."""
    for depth in (1, 2):
        with pytest.raises(FileNotFoundError):
            AsUser().entries(tmp_path / "missing", depth)
    (tmp_path / "file").write_text("x")
    with pytest.raises(NotADirectoryError):
        AsUser().entries(tmp_path / "file", 1)
    os.mkfifo(tmp_path / "fifo")  # no directory either, and the listing does not wait on it
    with pytest.raises(NotADirectoryError):
        AsUser().entries(tmp_path / "fifo", 1)


@pytest.mark.parametrize("how", ["look", "open"])
def test_a_listing_that_may_not_look_at_an_entry_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, how: str
) -> None:
    """Any error but "not there" fails the whole listing: unlisted, a directory would look
    empty (here one whose look is denied, at the name and at its opening)."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    for depth in (1, 2) if how == "look" else (2,):
        with monkeypatch.context() as patch:
            seen = _gone_when_looked_at(patch, root / "a", how, instead=_denied)
            with pytest.raises(PermissionError):
                AsUser().entries(root, depth)
            assert len(seen) == 1


# --- the runner's own listing goes down by directory handle (tsk-1n85bfjsd5bs) -----------------


by_handle = pytest.mark.skipif(not asuser._BY_HANDLE, reason="no listing by handle here")


def test_the_listing_goes_by_handle_wherever_the_runner_runs() -> None:
    """The walk by path names is for a platform without the calls, and the runner runs on none
    (this file is not collected on Windows). Were the by-handle form ever not chosen here,
    the tests of it would be skipped and nothing would say so: this one does."""
    assert asuser._BY_HANDLE is True


def _outside(tmp_path: Path) -> Path:
    """A directory that is no part of the listed tree, three levels deep like it."""
    outside = tmp_path / "outside"
    (outside / "a" / "b").mkdir(parents=True)
    for where in (outside, outside / "a", outside / "a" / "b"):
        (where / "not-listed").write_text("x")
    return outside


@by_handle
@pytest.mark.parametrize("depth", [2, 3])
@pytest.mark.parametrize("to", ["outside", "inside"])
def test_a_directory_that_is_a_link_by_the_time_it_is_opened_is_not_gone_into(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, depth: int, to: str
) -> None:
    """What is listed lies below the directory that was opened. A name that was a directory
    when its own directory was read, and is a link to a directory when the listing opens it,
    is not gone into, wherever the link leads: nothing below it is listed, and every other
    name is listed as before."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    (root / "z" / "deep").mkdir()
    (root / "z" / "deep" / "kept").write_text("x")
    aim = _outside(tmp_path) if to == "outside" else root / "z"
    victim = root / "a" if depth == 2 else root / "a" / "b"
    name = str(victim.relative_to(root))
    before = AsUser().entries(root, depth)
    assert any(inside.startswith(f"{name}/") for inside, _ in before)
    seen = _gone_when_looked_at(
        monkeypatch, victim, "open",
        then=lambda: victim.symlink_to(aim, target_is_directory=True),
    )  # fmt: skip
    listed = AsUser().entries(root, depth)
    assert len(seen) == 1 and victim.is_symlink() and victim.resolve() == aim.resolve()
    assert not any("not-listed" in inside for inside, _ in listed)
    assert [inside for inside, _ in listed].count("z/kept" if depth == 2 else "z/deep/kept") == 1
    assert listed == [entry for entry in before if not entry[0].startswith(f"{name}/")]


def test_a_name_that_became_a_link_is_listed_as_the_link_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    """At the depth asked for, a name is listed with the kind it has when the listing looks
    at it, relative to its directory and never followed: a directory replaced by a link
    meanwhile is `l`."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    before = AsUser().entries(root, 1)
    seen = _gone_when_looked_at(
        monkeypatch, root / "a", "look",
        then=lambda: (root / "a").symlink_to(_outside(tmp_path), target_is_directory=True),
    )  # fmt: skip
    listed = AsUser().entries(root, 1)
    assert seen == ["lstat"] and ("a", "d") in before
    assert listed == [(name, "l" if name == "a" else kind) for name, kind in before]


def test_a_directory_asked_for_through_a_link_is_listed_as_before(
    tmp_path: Path, form: str
) -> None:
    """The directory asked for may itself be a link to a directory (a linked workspaces
    root): it is gone into, on every side. Below it no link is."""
    root = tmp_path / "tree"
    _tree_in_motion(root)
    (root / "linked").symlink_to(_outside(tmp_path), target_is_directory=True)
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    for depth in (1, 2, 3):
        assert AsUser().entries(link, depth) == AsUser().entries(root, depth)
    assert ("linked", "l") in AsUser().entries(link, 1)
    assert not any(inside.startswith("linked/") for inside, _ in AsUser().entries(link, 2))


def test_both_forms_list_a_quiet_tree_alike_and_in_the_same_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By handle and by path names: the same entries, the same kinds, the same order."""
    if not asuser._BY_HANDLE:
        pytest.skip("no listing by handle on this platform")
    root = tmp_path / "tree"
    _tree_in_motion(root)
    _odd_tree(root / "z")
    for depth in (1, 2, 3, 4):
        by_handle_ = AsUser().entries(root, depth)
        with monkeypatch.context() as patch:
            patch.setattr(asuser, "_BY_HANDLE", False)
            assert AsUser().entries(root, depth) == by_handle_
        assert by_handle_ or depth == 4
    assert ("z/linked-dir", "l") in AsUser().entries(root, 2)
    assert ("z/fifo", "?") in AsUser().entries(root, 2)
    assert not any(inside.startswith("z/linked-dir/") for inside, _ in AsUser().entries(root, 3))


@by_handle
@pytest.mark.parametrize("ends", ["listed", "a name gone", "a look denied", "an opening denied"])
def test_a_listing_by_handle_leaves_no_handle_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    """Every descriptor the listing opened is closed when it returns and when it fails."""
    handles = Path("/proc/self/fd")
    if not handles.is_dir():
        pytest.skip("no /proc/self/fd to count the open descriptors in")
    root = tmp_path / "tree"
    _tree_in_motion(root)
    before = len(os.listdir(handles))
    if ends == "a name gone":
        _gone_when_looked_at(monkeypatch, root / "a" / "b", "open")
    elif ends != "listed":
        how = "look" if ends == "a look denied" else "open"
        victim = root / "a" / "b" / "kept" if how == "look" else root / "a" / "b"
        _gone_when_looked_at(monkeypatch, victim, how, instead=_denied)
    if ends.endswith("denied"):
        with pytest.raises(PermissionError):
            AsUser().entries(root, 3)
    else:
        assert AsUser().entries(root, 3) or ends == "a name gone"
    assert len(os.listdir(handles)) == before


@pytest.mark.parametrize("depth", [0, -1])
def test_a_listing_of_no_depth_is_refused_on_every_side(
    tmp_path: Path, form: str, depth: int
) -> None:
    """A depth below 1 is no listing: said at once, before anything is asked or opened."""
    for path in (tmp_path, tmp_path / "missing"):
        with pytest.raises(ValueError, match="1 or more"):
            AsUser().entries(path, depth)
    for side in ("sudo", "ssh"):
        as_user, calls = _answered(side, (0, "", ""))
        with pytest.raises(ValueError, match="1 or more"):
            as_user.entries(tmp_path, depth)
        assert calls == []


def _answered(side: str, *answers: Any) -> tuple[AsUser, list[list[str]]]:
    """The agents' side through sudo or on an ssh host (one listing code, two ways to run
    it), its calls answered in turn from `answers`: (exit status, standard output, standard
    error), or an exception to raise. And the calls that were made."""
    calls: list[list[str]] = []
    left = list(answers)

    def run(self: Any, argv: Any, env: Any = None, input: Any = None, cwd: Any = None,
            timeout: float = 0.0) -> subprocess.CompletedProcess[str]:  # fmt: skip
        calls.append(list(argv))
        answer = left.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        return subprocess.CompletedProcess(list(argv), code, out, err)

    base = AsUser if side == "sudo" else Ssh
    made = type("Answered", (base,), {"run": run})
    if side == "sudo":
        return made("maity-agent"), calls
    return made(name="h", address="h.lan", login="u"), calls


def _found(root: Path, *names: str) -> str:
    return "".join(f"f 1 {root}/{name}\0" for name in names)


SIDES = pytest.mark.parametrize("side", ["sudo", "ssh"])


@SIDES
def test_a_find_listing_that_fails_is_made_once_more_and_the_second_one_counts(
    tmp_path: Path, side: str
) -> None:
    """Through sudo and over ssh the listing is `find`'s. It exits non-zero for a name that
    went while it read, as for a directory it may not read, having printed the names it
    could look at. Nothing of that answer is used: the listing is made again at once, and
    what the second one says is the listing."""
    root = tmp_path / "tree"
    went = f"find: '{root}/.pid.k3j2.tmp': No such file or directory\n"
    as_user, calls = _answered(
        side, (1, _found(root, "kept"), went), (0, _found(root, "kept", "pid", "last"), "")
    )
    assert as_user.entries(root, 1) == [("kept", "f"), ("pid", "f"), ("last", "f")]
    assert len(calls) == 2 and calls[0] == calls[1] and calls[0][0] == "find"


@SIDES
def test_a_find_listing_that_fails_twice_fails_as_before(tmp_path: Path, side: str) -> None:
    """A directory that cannot be read fails the second listing as the first: the failure it
    always was, after two calls and no more, and nothing either printed is a listing."""
    root = tmp_path / "tree"
    denied = f"find: '{root}/a': Permission denied\n"
    as_user, calls = _answered(
        side, (1, _found(root, "kept"), denied), (1, _found(root, "kept"), denied),
        (0, _found(root, "never asked"), ""),
    )  # fmt: skip
    with pytest.raises(OSError, match="cannot list .* on the agents' side"):
        as_user.entries(root, 1)
    assert len(calls) == 2


@SIDES
def test_a_find_listing_that_does_not_end_in_time_is_not_made_again(
    tmp_path: Path, side: str
) -> None:
    """A listing that hangs is no name that went, and a second one would wait as long."""
    root = tmp_path / "tree"
    as_user, calls = _answered(
        side, subprocess.TimeoutExpired("find", 60), (0, _found(root, "never asked"), "")
    )
    with pytest.raises(OSError, match="did not end in time"):
        as_user.entries(root, 1)
    assert len(calls) == 1


@SIDES
def test_a_find_listing_whose_call_itself_fails_is_not_made_again(
    tmp_path: Path, side: str
) -> None:
    """Only an answer that exits non-zero is asked again. A call that could not be made at
    all (no sudo, no ssh to start) raises what it raised before, after one call."""
    root = tmp_path / "tree"
    as_user, calls = _answered(
        side, FileNotFoundError(2, "No such file or directory", "sudo"),
        (0, _found(root, "never asked"), ""),
    )  # fmt: skip
    with pytest.raises(FileNotFoundError):
        as_user.entries(root, 1)
    assert len(calls) == 1


@SIDES
def test_a_find_listing_that_answers_is_made_once(tmp_path: Path, side: str) -> None:
    root = tmp_path / "tree"
    as_user, calls = _answered(side, (0, _found(root, "kept"), ""), (0, "", ""))
    assert as_user.entries(root, 1) == [("kept", "f")]
    assert len(calls) == 1


@SIDES
def test_a_find_listing_that_names_something_outside_is_refused_at_once(
    tmp_path: Path, side: str
) -> None:
    """Only a non-zero exit is asked again: an answer that exits 0 and names a path that is
    not below the directory asked for is refused as before, in one call."""
    root = tmp_path / "tree"
    as_user, calls = _answered(side, (0, "f 1 /elsewhere/x\0", ""), (0, "", ""))
    with pytest.raises(OSError, match="cannot list"):
        as_user.entries(root, 1)
    assert len(calls) == 1


def test_a_tree_through_sudo_stops_after_one_entry_more_than_the_cap(
    tmp_path: Path, fake_sudo: Path
) -> None:
    """The runner stops reading and ends the listing once one entry more than the cap has
    come: a walk that would go on (here one that never ends) is not waited for."""
    find = fake_sudo.parent / "sbin" / "find"
    find.write_text(
        "#!/bin/sh\n"
        'printf "d 0 %s\\0" "$1"\n'
        'i=0; while [ $i -lt 10 ]; do printf "f 0 %s/e$i\\0" "$1"; i=$((i+1)); done\n'
        "exec sleep 30\n"
    )
    find.chmod(0o755)
    found = AsUser("maity-agent").tree(tmp_path, limit=3)
    assert [where for where, _, _ in found] == ["e0", "e1", "e2", "e3"]


def test_a_tree_through_sudo_that_cannot_be_listed_is_an_error(
    tmp_path: Path, fake_sudo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unlisted, a directory would look empty: a failed walk raises, a stuck one too."""
    from maity_runner import asuser

    with pytest.raises(OSError, match="cannot list"):
        AsUser("maity-agent").tree(tmp_path / "missing")
    (fake_sudo.parent / "sbin" / "find").write_text("#!/bin/sh\nexec sleep 30\n")
    (fake_sudo.parent / "sbin" / "find").chmod(0o755)
    monkeypatch.setattr(asuser, "TIMEOUT", 0.5)
    with pytest.raises(OSError, match="did not end in time"):
        AsUser("maity-agent").tree(tmp_path)


def test_a_git_dir_with_too_many_entries_is_refused_through_sudo(
    tmp_path: Path, fake_sudo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """clonecheck's cap holds on the agents' side too: one entry more than TREE_MAX is all
    that is listed, and the clone is refused."""
    from maity import clonecheck

    monkeypatch.setattr(clonecheck, "TREE_MAX", 20)
    dot_git = tmp_path / "clone" / ".git"
    (dot_git / "objects" / "aa").mkdir(parents=True)
    for i in range(60):
        (dot_git / "objects" / "aa" / f"{i:038x}").write_bytes(b"")
    assert len(AsUser("maity-agent").tree(dot_git)) == 21
    assert "more than 20 entries" in str(
        clonecheck.not_inspectable(tmp_path / "clone", AsUser("maity-agent"))
    )
