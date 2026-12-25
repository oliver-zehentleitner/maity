"""The harness probe on the local target and on an ssh host: where each finds a binary, what it
reads from `--version`, and when it switches a harness's OS sandbox on. Both host kinds are
held to the same answers here; where they differ (timeouts, the environment, what a failure
does), each test says so."""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from maity_runner import asuser, capabilities, commands, config, serve, targets
from maity_runner.asuser import AsUser, Ssh, Unreachable
from test_ssh import CONFIG as SSH_CONFIG
from test_ssh import fake_ssh, load  # noqa: F401 - the fixture, used by name

from maity import proc


@dataclasses.dataclass
class Call:
    argv: list[str]
    env: dict[str, str] | None
    cwd: Path | None
    timeout: float


@dataclasses.dataclass
class Host:
    """The agents' side as a fake runner: runs each command here, on the PATH the command is
    given (the runner's own without one), and records it. `unreachable` answers like ssh
    whose host does not answer (255); a command whose program is named in `hang` times out."""

    unreachable: bool = False
    hang: tuple[str, ...] = ()
    calls: list[Call] = dataclasses.field(default_factory=list)
    here: bool = False  # as an ssh host

    def run(
        self,
        argv: Sequence[str],
        env: dict[str, str] | None = None,
        input: str | None = None,  # noqa: A002 - AsUser.run's name
        cwd: Path | None = None,
        timeout: float = asuser.TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        argv = list(argv)
        self.calls.append(Call(argv, env, cwd, timeout))
        if self.unreachable:
            return subprocess.CompletedProcess(argv, 255, "", "ssh: connect: No route to host\n")
        if Path(argv[0]).name in self.hang:
            raise subprocess.TimeoutExpired(argv, timeout)
        path = (env or {}).get("PATH", os.environ.get("PATH", ""))
        return subprocess.run(  # noqa: S603 - the test's own fake tools
            argv, env={"PATH": path}, capture_output=True, text=True, timeout=30, check=False
        )

    def of(self, name: str) -> list[Call]:
        return [c for c in self.calls if Path(c.argv[0]).name == name]


def tool(bin_dir: Path, name: str, body: str) -> Path:
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def bin_dir(tmp_path: Path) -> Path:
    """A PATH of its own: the fake tools and `sh`, nothing of the test host's."""
    found = tmp_path / "bin"
    found.mkdir()
    (found / "sh").symlink_to("/bin/sh")
    return found


@pytest.fixture(autouse=True)
def _fresh_codex_trial() -> Iterator[None]:
    capabilities._codex_sandbox_starts.cache_clear()
    yield
    capabilities._codex_sandbox_starts.cache_clear()


def remote(
    host: Host, harnesses: dict[str, config.Harness], path: str
) -> tuple[dict[str, capabilities.Probe], dict[str, bool], set[str]]:
    """targets.probe_remote with the fake host in place of an Ssh."""
    return targets.probe_remote(cast(AsUser, host), harnesses, path)


LINUX = ("bwrap", "socat")
MACOS = ("sandbox-exec",)


def harness(hid: str, binary: str | None = None) -> config.Harness:
    return config.Harness(hid, ("supervised",), "supervised", binary=binary or hid)


# Each version answer, the Probe both host kinds make of it.
ANSWERS = [
    ("echo 'claude 2.1.300 (Claude Code)'", ("2.1.300", None)),
    ("echo 'v1.5.7'", ("1.5.7", None)),
    ("echo 'codex-cli 0.156.1-alpha.2+b.7'", ("0.156.1-alpha.2+b.7", None)),
    ("echo 'no version here'", ("no version here", None)),  # the whole line
    ("echo '2.1.295+ (Claude Code)'", ("2.1.295+ (Claude Code)", None)),  # no token: the line
    ("printf '3.0.0 first\\n9.9.9 second\\n'", ("3.0.0", None)),  # the first line only
    ("printf '\\n\\n  4.1.0 after blanks\\n'", ("4.1.0", None)),  # stripped, then the first
    ("echo 'oops'; echo '7.7.7' >&2", ("oops", None)),  # stdout wins over stderr
    ("echo '2.0.1 (stderr)' >&2", ("2.0.1", None)),  # stderr only
    (f"echo '{'x' * 100}'", ("x" * 80, None)),  # cut at 80
    ("printf 'tool\\t5.5.5\\n'", ("5.5.5", None)),  # a tab is a blank
    ("printf '\\033[1m5.5.5\\n'", ("[1m5.5.5", None)),  # no token: the line, unprintable dropped
    ("echo '6.0.0'; exit 3", (None, "version_failed")),  # a non-zero exit
    ("exit 0", (None, "version_failed")),  # nothing printed
    ("printf '\\n  \\n'", (None, "version_failed")),  # only blanks
]


def _expect(path: Path, want: tuple[str | None, str | None]) -> capabilities.Probe:
    return capabilities.Probe(str(path), *want)


# --- the version answer, on each host kind -----------------------------------------------------


@pytest.mark.parametrize(("body", "want"), ANSWERS)
def test_the_local_probe_reads_the_version_answer(
    bin_dir: Path, body: str, want: tuple[str | None, str | None]
) -> None:
    path = tool(bin_dir, "tool-a", body)
    assert capabilities.probe(harness("tool-a"), str(bin_dir)) == _expect(path, want)


@pytest.mark.parametrize(("body", "want"), ANSWERS)
def test_the_agents_user_probe_reads_the_version_answer(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch, body: str, want: tuple[str | None, str | None]
) -> None:
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    path = tool(bin_dir, "tool-a", body)
    found = capabilities.probe(harness("tool-a"), str(bin_dir), AsUser("agents"))
    assert found == _expect(path, want)


@pytest.mark.parametrize(("body", "want"), ANSWERS)
def test_the_ssh_probe_reads_the_version_answer(
    bin_dir: Path, body: str, want: tuple[str | None, str | None]
) -> None:
    path = tool(bin_dir, "tool-a", body)
    probes, sandbox, held = remote(Host(), {"tool-a": harness("tool-a")}, str(bin_dir))
    assert probes == {"tool-a": _expect(path, want)}
    assert sandbox == {"tool-a": False} and held == set()


def test_a_missing_binary_is_not_found_on_either_host_kind(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = capabilities.Probe(None, None, "binary_not_found")
    assert capabilities.probe(harness("tool-a"), str(bin_dir)) == missing
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    assert capabilities.probe(harness("tool-a"), str(bin_dir), AsUser("agents")) == missing
    assert not host.of("tool-a")  # no version asked
    far = Host()
    probes, _, _ = remote(far, {"tool-a": harness("tool-a")}, str(bin_dir))
    assert probes == {"tool-a": missing} and not far.of("tool-a")


def test_the_stub_is_never_looked_up(bin_dir: Path) -> None:
    tool(bin_dir, "stub", "echo 1.0.0")
    assert capabilities.probe(harness("stub"), str(bin_dir)) == capabilities.Probe(None, None, None)
    host = Host()
    probes, sandbox, _ = remote(host, {"stub": harness("stub")}, str(bin_dir))
    assert probes == {"stub": capabilities.Probe(None, None, None)} and sandbox == {"stub": False}
    assert not host.of("stub")


def test_a_harness_without_a_binary_is_not_found_on_either_host_kind(bin_dir: Path) -> None:
    bare = config.Harness("tool-a", ("supervised",), "supervised")
    missing = capabilities.Probe(None, None, "binary_not_found")
    assert capabilities.probe(bare, str(bin_dir)) == missing
    probes, _, _ = remote(Host(), {"tool-a": bare}, str(bin_dir))
    assert probes == {"tool-a": missing}


# --- how each host kind runs `--version` --------------------------------------------------------


def test_the_local_probe_runs_the_version_from_the_runners_home(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As the runner itself: through proc.run, from the runner's home, with the runner's
    environment (no PATH given), at VERSION_TIMEOUT."""
    seen: list[dict[str, Any]] = []
    real = proc.run

    def run(cmd: list[str], cwd: Path, timeout: float = proc.TIMEOUT, **kw: Any) -> Any:
        seen.append({"cmd": cmd, "cwd": cwd, "timeout": timeout, **kw})
        return real(cmd, cwd, timeout, **kw)

    monkeypatch.setattr(proc, "run", run)
    path = tool(bin_dir, "tool-a", 'echo "1.2.3 $PWD"')
    found = capabilities.probe(harness("tool-a"), str(bin_dir))
    assert found == capabilities.Probe(str(path), "1.2.3", None)
    assert seen == [{"cmd": [str(path), "--version"], "cwd": Path.home(),
                     "timeout": capabilities.VERSION_TIMEOUT}]  # fmt: skip
    assert capabilities.VERSION_TIMEOUT == 10.0


def test_the_agents_user_probe_runs_the_version_on_the_agents_path(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    path = tool(bin_dir, "tool-a", "echo 1.2.3")
    capabilities.probe(harness("tool-a"), str(bin_dir), AsUser("agents"))
    (call,) = host.of("tool-a")
    assert call == Call([str(path), "--version"], {"PATH": str(bin_dir)}, None, 10.0)


def test_the_ssh_probe_runs_the_version_on_the_hosts_path(bin_dir: Path) -> None:
    """15 s on an ssh host, against 10 s here: the connection's own time is on top."""
    host = Host()
    path = tool(bin_dir, "tool-a", "echo 1.2.3")
    remote(host, {"tool-a": harness("tool-a")}, str(bin_dir))
    (call,) = host.of("tool-a")
    assert call == Call([str(path), "--version"], {"PATH": str(bin_dir)}, None, 15)


def test_a_local_version_that_times_out_failed(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capabilities, "VERSION_TIMEOUT", 0.5)
    path = tool(bin_dir, "tool-a", "sleep 5; echo 1.0.0")
    assert capabilities.probe(harness("tool-a"), str(bin_dir)) == capabilities.Probe(
        str(path), None, "version_failed"
    )


def test_an_agents_user_version_that_times_out_failed(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host(hang=("tool-a",))
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    path = tool(bin_dir, "tool-a", "echo 1.0.0")
    found = capabilities.probe(harness("tool-a"), str(bin_dir), AsUser("agents"))
    assert found == capabilities.Probe(str(path), None, "version_failed")


def test_an_ssh_version_that_times_out_failed(bin_dir: Path) -> None:
    """As here: the version failed, so the harness is advertised unavailable; the timeout no
    longer leaves `connect` past its callers' `except OSError`."""
    path = tool(bin_dir, "tool-a", "echo 1.0.0")
    probes, _, _ = remote(Host(hang=("tool-a",)), {"tool-a": harness("tool-a")}, str(bin_dir))
    assert probes == {"tool-a": capabilities.Probe(str(path), None, "version_failed")}


@pytest.mark.usefixtures("fake_ssh")
def test_serve_logs_a_hosts_harness_whose_version_timed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host stays reachable, the harness is advertised unavailable and logged with its
    reason as the local target's is; a host that does not answer is logged unreachable."""
    monkeypatch.setattr(capabilities, "REMOTE_VERSION_TIMEOUT", 0.5)
    path = tmp_path / "runner.toml"
    path.write_text(SSH_CONFIG.format(root=tmp_path) + '\n[harness.opencode]\nbinary = "slow"\n')
    (tmp_path / "st").mkdir(mode=0o700)
    tool(tmp_path / "remote" / "bin", "slow", "sleep 2; echo 1.0.0")
    (tmp_path / "down-b1.lan").touch()
    cfg = config.load(path)
    hosts = targets.ssh_hosts(cfg)
    said: list[str] = []
    serve.connect_hosts(cfg, hosts, said.append)
    assert [t.reachable for t in hosts] == [False, True]
    assert hosts[1].probes["opencode"].reason == "version_failed"
    assert said[0].startswith("target build-1: unreachable (")
    assert said[1:] == [
        "target build-2: harness opencode is advertised as unavailable (version_failed)"
    ]


def test_an_ssh_host_that_does_not_answer_is_unreachable(bin_dir: Path) -> None:
    host = Host(unreachable=True)
    with pytest.raises(Unreachable, match="No route to host"):
        remote(host, {"tool-a": harness("tool-a")}, str(bin_dir))


# --- finding the binaries -----------------------------------------------------------------------


def test_the_ssh_probe_looks_every_binary_up_in_one_call(bin_dir: Path) -> None:
    host = Host()
    tool(bin_dir, "tool-a", "echo 1.0.0")
    harnesses = {"tool-a": harness("tool-a"), "tool-b": harness("tool-b", "bee")}
    remote(host, harnesses, str(bin_dir))
    lookup = [c for c in host.calls if c.argv[:2] == ["sh", "-c"]]
    names = ["bee", "bwrap", "socat", "tool-a"]
    assert lookup == [Call(["sh", "-c", capabilities.WHICH, "sh", *names],
                           {"PATH": str(bin_dir)}, None, asuser.TIMEOUT)]  # fmt: skip


def test_which_here_and_as_the_agents_user(bin_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tool(bin_dir, "tool-a", "true")
    (bin_dir / "plain").write_text("not executable")
    assert capabilities.which("tool-a", str(bin_dir)) == str(path)
    assert capabilities.which("tool-b", str(bin_dir)) is None
    assert capabilities.which("plain", str(bin_dir)) is None
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    agents = AsUser("agents")
    assert capabilities.which("tool-a", str(bin_dir), agents) == str(path)
    assert capabilities.which("tool-b", str(bin_dir), agents) is None
    assert capabilities.which("plain", str(bin_dir), agents) is None
    assert all(c.env == {"PATH": str(bin_dir)} and c.timeout == 10.0 for c in host.calls)


def test_which_as_the_agents_user_that_sudo_refuses_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refused = subprocess.CompletedProcess([], 1, "", "sudo: a password is required\n")
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: refused)
    assert capabilities.which("tool-a", "/usr/bin", AsUser("agents")) is None


FAILED_ROWS = subprocess.CompletedProcess([], 1, "tool-a\t/opt/bin/tool-a\n", "sh: broken\n")


def test_a_lookup_that_exits_non_zero_finds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lookup that exits non-zero (not ssh's 255) failed: the rows it printed are not read,
    as the agents' user and on an ssh host."""
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: FAILED_ROWS)
    monkeypatch.setattr(Ssh, "run", lambda self, *a, **kw: FAILED_ROWS)
    agents, host = AsUser("agents"), Ssh(name="h")
    assert capabilities.which_paths(agents, ["tool-a"], "/usr/bin") == {}
    assert capabilities.which_paths(host, ["tool-a"], "/usr/bin") == {}
    assert capabilities.which_paths(host, ["tool-a"], "/usr/bin", partial=True) == {}
    assert capabilities.which("tool-a", "/usr/bin", agents) is None
    probes, _, _ = remote(cast(Host, host), {"tool-a": harness("tool-a")}, "/usr/bin")
    assert probes["tool-a"] == capabilities.Probe(None, None, "binary_not_found")


def test_which_with_an_ssh_host_looks_on_the_host(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked on the host, through ssh, never on the runner's machine; a host that does not
    answer finds nothing."""
    found = tool(bin_dir, "tool-a", "true")
    host = Host()
    monkeypatch.setattr(Ssh, "run", lambda self, *a, **kw: host.run(*a, **kw))
    monkeypatch.setattr(shutil, "which", lambda *a, **kw: "/runner/tool-a")
    ssh = Ssh(name="h")
    assert capabilities.which("tool-a", str(bin_dir), ssh) == str(found)
    assert capabilities.which("tool-b", str(bin_dir), ssh) is None
    assert [c.argv[:3] for c in host.calls] == 2 * [["sh", "-c", capabilities.WHICH]]
    unreachable = Host(unreachable=True)
    monkeypatch.setattr(Ssh, "run", lambda self, *a, **kw: unreachable.run(*a, **kw))
    assert capabilities.which("tool-a", str(bin_dir), ssh) is None


def _ssh(monkeypatch: pytest.MonkeyPatch, host: Host) -> Ssh:
    monkeypatch.setattr(Ssh, "run", lambda self, *a, **kw: host.run(*a, **kw))
    return Ssh(name="h", address="h.lan", login="maity")


def test_pin_maity_takes_the_hosts_maity_by_its_path(
    tmp_path: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tool(bin_dir, "maity", "true")
    pinned = targets.pin_maity(_ssh(monkeypatch, Host()), str(bin_dir))
    assert isinstance(pinned, Ssh) and pinned.maity_path == str(path)
    shell = tmp_path / "shell"  # sh alone, no maity
    shell.mkdir()
    (shell / "sh").symlink_to("/bin/sh")
    with pytest.raises(OSError, match="not on agent_path"):
        targets.pin_maity(_ssh(monkeypatch, Host()), str(shell))
    with pytest.raises(Unreachable, match="No route to host"):
        targets.pin_maity(_ssh(monkeypatch, Host(unreachable=True)), str(bin_dir))
    assert targets.pin_maity(RUNNER_SIDE, str(bin_dir)) is RUNNER_SIDE


RUNNER_SIDE = AsUser("agents")


@pytest.mark.usefixtures("fake_ssh")
def test_check_names_the_hosts_tools_from_one_lookup(tmp_path: Path) -> None:
    cfg = load(tmp_path)
    shell = tmp_path / "remote" / "shell"
    shell.mkdir()
    (shell / "sh").symlink_to("/bin/sh")
    tool(tmp_path / "remote" / "bin", "git", "true")
    (tmp_path / "remote" / "ws").mkdir()
    target = targets.ssh_hosts(cfg)[1]
    only = f"{tmp_path / 'remote' / 'bin'}:{shell}"
    report = commands.Report()
    commands._check_host(report, cfg, dataclasses.replace(target, agent_path=only))
    lines = [(level, text) for level, text in report.lines if "agent_path" in text]
    assert ("ok", "build-2: git found on agent_path") in lines
    assert ("ok", "build-2: maity found on agent_path") in lines
    assert ("error", f"build-2: `tmux` is not on agent_path ({only})") in lines


def test_check_keeps_the_rows_that_arrived_before_the_connection_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ssh fails (255) after the `tmux` row: tmux is found, git and maity are named missing,
    the lines the check gave before the lookups were shared."""
    cfg = load(tmp_path)
    target = targets.ssh_hosts(cfg)[1]

    def run(self: Ssh, argv: Sequence[str], *a: Any, **kw: Any) -> Any:
        argv = list(argv)
        if argv == ["printenv", "HOME"]:
            return subprocess.CompletedProcess(argv, 0, "/home/maity\n", "")
        if argv[:5] == ["sh", "-c", capabilities.WHICH, "sh", "tmux"]:
            return subprocess.CompletedProcess(argv, 255, "tmux\t/usr/bin/tmux\n", "lost\n")
        return subprocess.CompletedProcess(argv, 255, "", "ssh: connection lost\n")

    monkeypatch.setattr(Ssh, "run", run)
    report = commands.Report()
    with pytest.raises(Unreachable):  # the harness probe after it still raises
        commands._check_host(report, cfg, target)
    path = target.agent_path
    lines = [(level, text) for level, text in report.lines if "on agent_path" in text]
    assert lines == [
        ("ok", "build-2: tmux found on agent_path"),
        ("error", f"build-2: `git` is not on agent_path ({path})"),
        ("error", f"build-2: `maity` is not on agent_path ({path})"),
    ]
    with pytest.raises(Unreachable, match="lost"):  # the probe's lookup raises, rows or not
        capabilities.which_paths(target.as_user, ["tmux", "git"], path)
    assert capabilities.which_paths(target.as_user, ["tmux", "git"], path, partial=True) == {
        "tmux": "/usr/bin/tmux"
    }


def _answers(monkeypatch: pytest.MonkeyPatch, answer: Any) -> Ssh:
    monkeypatch.setattr(Ssh, "run", lambda self, argv, *a, **kw: answer(list(argv), kw))
    return Ssh(name="h", address="h.lan", login="maity")


def test_a_lookup_cut_short_keeps_only_its_complete_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With `partial`, a last line without its newline may hold half a path: it is left out,
    after ssh's 255 and after a host that stops answering alike. A timeout carries what
    arrived as bytes (CPython does so even with text=True), maybe cut inside a character."""
    rows = "tmux\t/usr/bin/tmux\ngit\t/usr/bi"
    cut = "tmux\t/usr/bin/tmux\ngit\t/opt/café".encode()[:-1]  # half of the é

    def lost(argv: list[str], kw: Any) -> Any:
        return subprocess.CompletedProcess(argv, 255, rows, "lost\n")

    def slow(output: bytes | str | None) -> Any:
        def answer(argv: list[str], kw: Any) -> Any:
            raise subprocess.TimeoutExpired(argv, kw["timeout"], output=output)

        return answer

    for answer in (lost, slow(rows.encode()), slow(cut), slow(rows)):
        host = _answers(monkeypatch, answer)
        found = capabilities.which_paths(host, ["tmux", "git"], "/usr/bin", partial=True)
        assert found == {"tmux": "/usr/bin/tmux"}
    host = _answers(monkeypatch, slow(None))
    assert capabilities.which_paths(host, ["tmux"], "/usr/bin", partial=True) == {}


def test_a_real_lookup_that_times_out_keeps_the_row_it_wrote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real process writes a complete row, then hangs past the timeout: the row is kept."""

    def run(self: Ssh, argv: Sequence[str], *a: Any, **kw: Any) -> Any:
        script = 'printf "tmux\\t/usr/bin/tmux\\ngit\\t/usr/b"; exec sleep 5'
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True,
                               timeout=0.3, check=False)  # fmt: skip

    monkeypatch.setattr(Ssh, "run", run)
    host = Ssh(name="h", address="h.lan", login="maity")
    found = capabilities.which_paths(host, ["tmux", "git"], "/usr/bin", partial=True)
    assert found == {"tmux": "/usr/bin/tmux"}


def test_which_with_a_slow_host_finds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given more time than ssh's own ConnectTimeout (15 s), then nothing found; never the
    timeout itself."""
    seen: list[float] = []

    def slow(argv: list[str], kw: Any) -> Any:
        seen.append(kw["timeout"])
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    host = _answers(monkeypatch, slow)
    assert capabilities.which("unshare", capabilities.SYSTEM_PATH, host) is None
    assert seen == [asuser.TIMEOUT] and seen[0] > 15
    with pytest.raises(Unreachable, match="no answer within the timeout"):
        capabilities.which_paths(host, ["unshare"], capabilities.SYSTEM_PATH)


def test_a_timeout_here_through_sudo_is_raised_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    """The local agents' user: the callers that handle a sudo timeout still see it."""

    def slow(self: AsUser, argv: Sequence[str], *a: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(list(argv), kw.get("timeout", 0))

    monkeypatch.setattr(AsUser, "run", slow)
    with pytest.raises(subprocess.TimeoutExpired):
        capabilities.which("tool-a", "/usr/bin", AsUser("agents"))


CONNECT_STEPS = ["home", "maity", "lookup", "version", "trial"]


@pytest.mark.parametrize("step", CONNECT_STEPS)
def test_a_timeout_on_any_ssh_call_of_connect_never_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The home, the `maity` lookup and the probe's lookup: the host is unreachable; the
    version: `version_failed`; the trial: the sandbox off. Never TimeoutExpired."""
    path = tmp_path / "runner.toml"
    codex = '\n[harness.codex]\nmodes = ["supervised"]\n'
    path.write_text(SSH_CONFIG.format(root=tmp_path) + codex)
    (tmp_path / "st").mkdir(mode=0o700)
    cfg = config.load(path)

    def kind(argv: list[str]) -> str:
        if argv == ["printenv", "HOME"]:
            return "home"
        if argv[:3] == ["sh", "-c", capabilities.WHICH]:
            return "maity" if argv[4:] == ["maity"] else "lookup"
        return "version" if argv[-1] == "--version" else "trial"

    def answer(argv: list[str], kw: Any) -> Any:
        if kind(argv) == step:
            raise subprocess.TimeoutExpired(argv, kw.get("timeout", asuser.TIMEOUT))
        out = {
            "home": "/home/maity\n",
            "maity": "maity\t/usr/bin/maity\n",
            "lookup": "".join(f"{n}\t/usr/bin/{n}\n" for n in argv[4:]),
            "version": "codex-cli 0.156.1\n",
            "trial": "",
        }[kind(argv)]
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(Ssh, "run", lambda self, argv, *a, **kw: answer(list(argv), kw))
    host = targets.ssh_hosts(cfg)[1]
    said: list[str] = []
    serve.connect_hosts(cfg, [host], said.append)
    if step in ("home", "maity", "lookup"):
        assert not host.reachable
        assert said == [
            (
                "target build-2: unreachable (cannot reach build-2: no answer within the timeout)"
                if step == "home"
                else "target build-2: unreachable (no answer within the timeout)"
            )
        ]
    elif step == "version":
        assert host.reachable and host.probes["codex"].reason == "version_failed"
        assert said == ["target build-2: harness codex is advertised as unavailable "
                        "(version_failed)"]  # fmt: skip
    else:
        assert host.reachable and host.probes["codex"].available
        assert host.sandbox["codex"] is False and said == []


# --- the Codex sandbox trial --------------------------------------------------------------------


CODEX = (
    'if [ "$1" = sandbox ]; then [ "$3" = true ] && exit {code}; exit 9; fi; '
    'echo "codex-cli 0.156.1"'
)


@pytest.mark.parametrize(("code", "on"), [(0, True), (1, False)])
def test_codexs_sandbox_is_tried_here(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch, code: int, on: bool
) -> None:
    seen: list[dict[str, Any]] = []
    real = proc.run

    def run(cmd: list[str], cwd: Path, timeout: float = proc.TIMEOUT, **kw: Any) -> Any:
        seen.append({"cmd": cmd, "cwd": cwd, "timeout": timeout})
        return real(cmd, cwd, timeout, **kw)

    monkeypatch.setattr(proc, "run", run)
    path = tool(bin_dir, "codex", CODEX.format(code=code))
    assert capabilities.sandbox_available(harness("codex"), str(bin_dir)) is on
    assert seen == [{"cmd": [str(path), "sandbox", "--", "true"], "cwd": Path.home(),
                     "timeout": 30}]  # fmt: skip
    assert capabilities.sandbox_available(harness("codex"), str(bin_dir)) is on
    assert len(seen) == 1  # once per binary


@pytest.mark.parametrize(("code", "on"), [(0, True), (1, False)])
def test_codexs_sandbox_is_tried_as_the_agents_user(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch, code: int, on: bool
) -> None:
    """As the agents' user, without the agents' PATH (the binary is absolute)."""
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    path = tool(bin_dir, "codex", CODEX.format(code=code))
    assert capabilities.sandbox_available(harness("codex"), str(bin_dir), AsUser("agents")) is on
    trials = [c for c in host.of("codex") if c.argv[1:2] == ["sandbox"]]
    assert trials == [Call([str(path), "sandbox", "--", "true"], None, None, 30)]


@pytest.mark.parametrize(("code", "on"), [(0, True), (1, False)])
def test_codexs_sandbox_is_tried_on_the_host(bin_dir: Path, code: int, on: bool) -> None:
    """On the host's PATH, every time the host is probed (no cache)."""
    host = Host()
    path = tool(bin_dir, "codex", CODEX.format(code=code))
    harnesses = {"codex": harness("codex")}
    for _ in range(2):
        probes, sandbox, held = remote(host, harnesses, str(bin_dir))
        assert probes["codex"] == capabilities.Probe(str(path), "0.156.1", None)
        assert sandbox == {"codex": on} and held == set()
    trials = [c for c in host.of("codex") if c.argv[1:2] == ["sandbox"]]
    trial = Call([str(path), "sandbox", "--", "true"], {"PATH": str(bin_dir)}, None, 30)
    assert trials == [trial, trial]


def test_codexs_sandbox_is_tried_even_where_its_version_failed(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = 'if [ "$1" = sandbox ]; then exit 0; fi; exit 2'
    tool(bin_dir, "codex", body)
    assert capabilities.sandbox_available(harness("codex"), str(bin_dir))
    probes, sandbox, _ = remote(Host(), {"codex": harness("codex")}, str(bin_dir))
    assert probes["codex"].reason == "version_failed" and sandbox == {"codex": True}


def test_a_missing_codex_has_no_sandbox_on_either_host_kind(bin_dir: Path) -> None:
    assert not capabilities.sandbox_available(harness("codex"), str(bin_dir))
    host = Host()
    _, sandbox, _ = remote(host, {"codex": harness("codex")}, str(bin_dir))
    assert sandbox == {"codex": False} and not host.of("codex")


def test_a_codex_trial_that_times_out_is_off_here_and_on_a_host(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool(bin_dir, "codex", CODEX.format(code=0))
    host = Host()

    def hang(self: AsUser, argv: Sequence[str], *a: Any, **kw: Any) -> Any:
        if list(argv)[1:2] == ["sandbox"]:
            raise subprocess.TimeoutExpired(list(argv), 30)
        return host.run(argv, *a, **kw)

    monkeypatch.setattr(AsUser, "run", hang)
    assert not capabilities.sandbox_available(harness("codex"), str(bin_dir), AsUser("agents"))

    class Hangs(Host):
        def run(self, argv: Sequence[str], *a: Any, **kw: Any) -> Any:
            return hang(RUNNER_SIDE, argv, *a, **kw)

    probes, sandbox, _ = remote(Hangs(), {"codex": harness("codex")}, str(bin_dir))
    assert probes["codex"].available and sandbox == {"codex": False}


# --- the Claude Code sandbox tools --------------------------------------------------------------


CLAUDE_TOOLS = [
    # (the tools on the PATH, the version, sandbox on, held back for its version alone)
    (("bwrap", "socat"), "2.1.300", True, False),
    (("bwrap", "socat"), "2.1.294", False, True),
    (("bwrap", "socat"), "2.1.295-rc.1", False, True),
    (("bwrap",), "2.1.300", False, False),
    (("socat",), "2.1.300", False, False),
    ((), "2.1.300", False, False),
]


@pytest.mark.parametrize(("present", "version", "on", "held"), CLAUDE_TOOLS)
def test_claude_codes_sandbox_tools_here(
    bin_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    present: tuple[str, ...],
    version: str,
    on: bool,
    held: bool,
) -> None:
    monkeypatch.setattr(capabilities, "claude_sandbox_tools", lambda platform=None: LINUX)
    for name in present:
        tool(bin_dir, name, "true")
    tool(bin_dir, "claude", f"echo '{version} (Claude Code)'")
    claude = harness("claude-code", "claude")
    found = capabilities.probe(claude, str(bin_dir))
    tools_ok = capabilities.sandbox_available(claude, str(bin_dir))
    assert found.version == version
    assert (tools_ok and capabilities.sandbox_version_ok(claude.id, found.version)) is on
    assert capabilities.sandbox_held(claude.id, tools_ok, found.version) is held
    host = Host()
    monkeypatch.setattr(AsUser, "run", lambda self, *a, **kw: host.run(*a, **kw))
    assert capabilities.sandbox_available(claude, str(bin_dir), AsUser("agents")) is tools_ok


@pytest.mark.parametrize(("present", "version", "on", "held"), CLAUDE_TOOLS)
def test_claude_codes_sandbox_tools_on_a_host(
    bin_dir: Path, present: tuple[str, ...], version: str, on: bool, held: bool
) -> None:
    for name in present:
        tool(bin_dir, name, "true")
    tool(bin_dir, "claude", f"echo '{version} (Claude Code)'")
    harnesses = {"claude-code": harness("claude-code", "claude")}
    probes, sandbox, found = remote(Host(), harnesses, str(bin_dir))
    assert probes["claude-code"].version == version
    assert sandbox == {"claude-code": on} and ("claude-code" in found) is held


def test_an_ssh_host_needs_bwrap_and_socat_whatever_the_runners_platform(
    bin_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ssh host is Linux: its tools are bubblewrap and socat, never this machine's."""
    monkeypatch.setattr(capabilities, "claude_sandbox_tools", lambda platform=None: MACOS)
    tool(bin_dir, "sandbox-exec", "true")
    tool(bin_dir, "claude", "echo '2.1.300 (Claude Code)'")
    harnesses = {"claude-code": harness("claude-code", "claude")}
    _, sandbox, _ = remote(Host(), harnesses, str(bin_dir))
    assert sandbox == {"claude-code": False}


def test_agy_and_other_harnesses_have_no_sandbox_on_either_host_kind(bin_dir: Path) -> None:
    for name in ("agy", "opencode", "bwrap", "socat"):
        tool(bin_dir, name, "echo 1.0.0")
    for hid, binary in (("antigravity", "agy"), ("opencode", "opencode")):
        assert not capabilities.sandbox_available(harness(hid, binary), str(bin_dir))
        _, sandbox, held = remote(Host(), {hid: harness(hid, binary)}, str(bin_dir))
        assert sandbox == {hid: False} and held == set()
