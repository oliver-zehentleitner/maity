from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from conftest import REAL_ANSWERS_ANONYMOUSLY
from maity_runner import (
    adapters,
    capabilities,
    config,
    join,
    scratch,
    serve,
    skills,
    supervisor,
    tmux,
    tools,
    workspace,
)
from maity_runner.asuser import RUNNER, AsUser, Ssh

from maity import __version__, clonecheck, hub, proc, state
from maity.runner import restart, scratchop

REPO = "https://github.com/oliver-zehentleitner/maity"
CONFIG = """\
[hub]
url = "https://hub.example"
state_dir = "{root}/st"

[limits]
projects = ["oliver/maity"]
repositories = ["github.com/oliver-zehentleitner/*"]
max_agents = {max_agents}

[backend.local]
workspaces = "{root}/ws"

[harness.stub]
modes = ["supervised", "interactive"]
exit_code = 1
run_seconds = 5

[harness.codex]
"""


def load(root: Path, max_agents: int = 2) -> config.Config:
    path = root / "runner.toml"
    path.write_text(CONFIG.format(root=root, max_agents=max_agents))
    (root / "st").mkdir(mode=0o700, exist_ok=True)
    return config.load(path)


def placement(n: int = 3, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": f"plc-000{n}", "project": "oliver/maity", "project_id": "maity",
        "generation": 1, "desired": "running",
        "agent": {"id": f"agt-{n}", "handle": f"agent-{n}", "member": True,
                  "credential_expected": True},
        "harness": "stub", "mode": "supervised", "model": None, "target": None,
        "workspace": {"clone": f"agent-{n}", "branch": None, "repository": REPO},
        "rejoin": False, "stop_grace_seconds": 120, "seq": 0,
    }  # fmt: skip
    data.update(overrides)
    return data


@dataclass
class FakeTmux:
    socket: Path = Path("/run/maity/tmux.sock")
    live: dict[str, tmux.Session] = field(default_factory=dict)
    started: list[tuple[str, list[str], dict[str, str]]] = field(default_factory=list)
    terminated: list[str] = field(default_factory=list)
    killed: list[str] = field(default_factory=list)
    # The idle check: what `ps`, `display-message` and `capture-pane` would say.
    below: str | None = tmux.IDLE
    attach: bool | None = False
    screen: str | None = "> "
    typed: list[tuple[str, str]] = field(default_factory=list)
    answer: str | None = None  # what the harness shows on Enter; None: it does not react
    submitted: int = 0
    # The directory each session was started in (`tmux new-session -c`), by session name.
    cwd: dict[str, Path] = field(default_factory=dict)

    def sessions(self) -> dict[str, tmux.Session]:
        return dict(self.live)

    def activity(self, session: tmux.Session) -> str | None:
        return self.below

    def attached(self, name: str) -> bool | None:
        return self.attach

    def pane_digest(self, name: str) -> str | None:
        return self.screen

    def pane_has(self, name: str, texts: Sequence[str]) -> frozenset[str] | None:
        return None if self.screen is None else frozenset(t for t in texts if t in self.screen)

    def pane_lines(self, name: str, lines: Sequence[str]) -> frozenset[str] | None:
        if self.screen is None:
            return None
        shown = {line.strip() for line in self.screen.splitlines()}
        return frozenset(line for line in lines if line.strip() in shown)

    def process_tree(
        self, session: tmux.Session, most: int, words: int, width: int
    ) -> list[str] | None:  # fmt: skip
        return None if self.below is None else ["stub", "  sleep 600"]

    def pane_tail(self, name: str, most: int) -> list[str] | None:
        return None if self.screen is None else self.screen.splitlines()[-most:]

    def type_text(self, name: str, text: str) -> None:
        self.typed.append((name, text))
        self.screen = f"{self.screen}{text}"  # the line shows in the pane

    def submit(self, name: str) -> None:
        self.submitted += 1
        if self.answer is not None:
            self.screen = f"{self.screen}{self.answer}"

    def start(self, name: str, cwd: Path, argv: Sequence[str], env: dict[str, str],
              placement: str, generation: int) -> None:  # fmt: skip
        self.started.append((name, list(argv), env))
        self.cwd[name] = cwd
        self.live[name] = tmux.Session(name, False, None, 4242, placement, generation)

    def terminate(self, session: tmux.Session) -> None:
        self.terminated.append(session.name)

    def kill(self, name: str) -> None:
        self.killed.append(name)
        self.live.pop(name, None)

    def exit(self, name: str, status: int) -> None:
        self.live[name] = replace(self.live[name], dead=True, exit_status=status)


class Reports:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.fail: list[Any] = []

    def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if self.fail:
            raise self.fail.pop(0)
        self.sent.append((path.split("/")[3], body))
        return {}


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def recorded(cfg: config.Config, n: int = 3, credential: bool = True) -> workspace.Workspace:
    """A clone the runner recorded, with `origin` set and (by default) a credential."""
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", f"agent-{n}")
    (place.path / ".git").mkdir(parents=True)
    (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {REPO}.git\n')
    if credential:
        (place.path / ".git" / "maity").mkdir(mode=0o700)
        (place.path / ".git" / "maity" / "credential").write_text("mty1.crd-x.y")
    workspace.record(cfg.state_dir, place, f"agt-{n}", f"plc-000{n}")
    return place


@pytest.fixture(autouse=True)
def _no_codex_daemon_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """No Codex start in this module runs the daemon stop: its probes name `/usr/bin/codex`,
    which no test may start (conftest's `codex_guard`). The stop's own behaviour is tested
    with a fake codex in test_codex_daemon.py, whose tests this fixture does not reach."""
    monkeypatch.setattr(supervisor.Supervisor, "_stop_codex_daemon", lambda *args, **kwargs: None)


@pytest.fixture
def world(tmp_path: Path) -> Any:
    cfg = load(tmp_path)
    clock, reports, backend = Clock(), Reports(), FakeTmux()
    logs: list[str] = []
    probes = {
        "stub": capabilities.Probe(None, None, None),
        "codex": capabilities.Probe("/usr/bin/codex", "0.40.0", None),
    }
    sup = supervisor.Supervisor(
        cfg, backend, reports, logs.append, probes, now=clock, rand=lambda: 0.5  # type: ignore[arg-type]
    )
    return sup, backend, reports, clock, logs


def settle(sup: supervisor.Supervisor) -> None:
    """Tick, then wait for start tasks, then tick again so their result is reported."""
    sup.tick()
    for task in list(sup.tasks.values()):
        task.join(5)
    sup.tick()


def key_after_look(sup: Any) -> None:
    """The tick's look at the agents is over before a start of that tick gets to its key. The
    run's first look lists the agents' files, where a start writes and renames from its key
    on (its records under `agents/<placement>/git/`, with a push key the agent's pid file
    too); before its key it only makes the directories. Until tsk-p5d5nza8vkt3 a listing that
    met a file as it was renamed left the target unread with a time to try again
    (`_read_push_agents`), and on an unread target a close waits and comes again. Since then
    the runner's own listing leaves out a name that went, so which thread is first no longer
    decides whether the target is read; a test that asserts on the whole state still does
    not leave the order open."""
    looked, look, key = threading.Event(), sup._end_push_agents, sup._push_key

    def looks(*args: Any) -> None:
        try:
            look(*args)
        finally:
            looked.set()

    def keyed(*args: Any) -> bool:
        assert looked.wait(20), "the tick never got to its look"
        return bool(key(*args))

    sup._end_push_agents, sup._push_key = looks, keyed


def states(reports: Reports) -> list[tuple[Any, ...]]:
    return [(b["state"], b["reason"], b["detail"]) for _, b in reports.sent]


# --- start, run, restart, crash loop ---------------------------------------------------------


def test_a_stub_placement_starts_and_runs(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    ((name, argv, env),) = backend.started
    assert sup.cfg.local is not None
    clone = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3").path
    scratch = sup.cfg.local.workspaces.resolve() / ".scratch" / "maity" / "plc-0003"
    assert name == "maity_maity_agent-3"
    assert env == {
        "MAITY_PLACEMENT": "plc-0003", "GIT_COMMON_DIR": str(clone / ".git"),
        clonecheck.GIT_DEVICE_ENV: str(os.lstat(clone / ".git").st_dev),
        clonecheck.GIT_INODE_ENV: str(os.lstat(clone / ".git").st_ino),
        clonecheck.GIT_PRIVATE_ENV: env[clonecheck.GIT_PRIVATE_ENV],
        "MAITY_SUPERVISOR": f"maity-runner/{__version__}",
        **adapters.SESSION_GIT_CONFIG,
        "GIT_AUTHOR_NAME": "Maity agent", "GIT_AUTHOR_EMAIL": "maity-agent@invalid",
        "GIT_COMMITTER_NAME": "Maity agent", "GIT_COMMITTER_EMAIL": "maity-agent@invalid",
        "MAITY_SCRATCH": str(scratch),
        # TMPDIR only where a socket fits under it (adapters.scratch_tmpdir): a deep test path
        # keeps the host's.
        **({"TMPDIR": str(t)} if (t := adapters.scratch_tmpdir(scratch)) is not None else {}),
        # The test slots in the scratch (tsk-w7qtcbzcshn9); no instance yet, so the handle alone.
        # The cluster's MAITY_PG_DIR and password are never here: pgenv sets them (below).
        "MAITY_RUN_SLOTS_DIR": str(scratch / "slots"),
        "MAITY_RUN_NAME": "agent-3",
    }  # fmt: skip
    # The cluster's password, drawn once for the placement in the holder outside every scratch.
    # The holder exists on every start; the file only where the cluster's socket fits (a deep
    # test path leaves no room for it, and then neither file nor pgenv).
    root = sup.cfg.local.workspaces.resolve()
    passfile = root / ".maity-pg" / "plc-0003"
    assert stat.S_IMODE(passfile.parent.stat().st_mode) == 0o700
    if (pg := adapters.pg_dir(scratch)) is None:
        assert not passfile.exists() and "maity_runner.pgenv" not in argv
    else:  # started through pgenv
        assert stat.S_IMODE(passfile.stat().st_mode) == 0o600
        assert re.fullmatch(r"[0-9a-f]{64}\n", passfile.read_text())
        assert passfile.read_text().strip() not in " ".join(argv)  # never on a command line
        assert argv[1:4] == ["-I", "-m", "maity_runner.pgenv"]
        assert argv[4:8] == [str(root), str(passfile), str(pg), "--"]
        argv = argv[8:]  # the stub's own argv, as without pgenv
    private = Path(env[clonecheck.GIT_PRIVATE_ENV])  # the runner's directory for the agent
    assert private.parts[-3:] == ("agents", "plc-0003", "git") and private.is_dir()
    assert clone not in private.parents
    # Its scratch (§15.5): beside the clones, made with `tmp`, and named in a runner record.
    assert (scratch / "tmp").is_dir() and clone not in scratch.parents
    assert (private / clonecheck.SCRATCH_RECORD).read_text() == f"{scratch}\n"
    assert argv[1:4] == ["-I", "-m", "maity.runner.stub"]  # -I: nothing from the clone loads
    assert argv[-3:] == ["1", "--run-seconds", "5"]
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    assert states(reports) == [("starting", None, None), ("running", None, None)]
    first, second = (b for _, b in reports.sent)
    assert (first["seq"], second["seq"]) == (1, 2)
    hint = "tmux -S /run/maity/tmux.sock attach -t '=maity_maity_agent-3'"
    assert second["session_hint"] == hint
    assert second["target"] == "local" and second["observed_generation"] == 1


def test_a_supervised_opencode_placement_starts_in_the_clone(tmp_path: Path) -> None:
    """`opencode run` has no `--dir`: its loop works in the directory the session starts in,
    which is the clone, since opencode uses no workspace folder (#2048, review A1728)."""
    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(root=tmp_path, max_agents=2)
        + '\n[harness.opencode]\nmodes = ["supervised"]\nmodels = ["xai/grok"]\n'
    )
    (tmp_path / "st").mkdir(mode=0o700)
    cfg = config.load(path)
    backend, reports = FakeTmux(), Reports()
    probes = {"opencode": capabilities.Probe("/usr/bin/opencode", "2.3.0", None)}
    sup = supervisor.Supervisor(
        cfg, backend, reports, lambda line: None, probes, now=Clock(), rand=lambda: 0.5  # type: ignore[arg-type]
    )
    place = recorded(cfg)
    sup.update([placement(harness="opencode", model="xai/grok")])
    settle(sup)
    ((name, argv, _),) = backend.started
    spec = json.loads(Path(argv[-1]).read_text())  # the loop's spec: what each run starts
    assert spec["first"][1] == "run" and "--dir" not in spec["first"] + spec["again"]
    assert spec["clone"] == str(place.repo) and "folder" not in spec
    assert backend.cwd[name] == place.path == place.repo  # the clone itself


def test_reports_only_on_change_and_seq_continues_from_the_hub(world: Any) -> None:
    sup, _, reports, _, _ = world
    recorded(sup.cfg)
    sup.update([placement(seq=41)])
    settle(sup)
    sup.tick()
    sup.tick()
    assert [b["seq"] for _, b in reports.sent] == [42]


def test_quick_exits_back_off_then_end_in_a_crash_loop(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    gaps = []
    for _ in range(sup.cfg.limits.restart.crash_cap):
        settle(sup)
        clock.now += 1
        backend.exit("maity_maity_agent-3", 1)
        sup.tick()
        rec = sup.records["plc-0003"]
        if rec.state == "exited":
            gaps.append(round(rec.retry_at - clock.now))
            clock.now = rec.retry_at
    assert gaps == [10, 20, 40, 80]  # initial 10 × 2^n, rand 0.5 = no jitter
    last = reports.sent[-1][1]
    assert (last["state"], last["reason"], last["crash_count"]) == ("failed", "crash_loop", 5)
    assert last["crash_window_seconds"] == 1800 and last["restarts"] == 4
    exited = [b for _, b in reports.sent if b["state"] == "exited"]
    assert exited[0]["exit_code"] == 1 and exited[0]["retry_at"] is not None
    started = len(backend.started)
    clock.now += 10_000
    settle(sup)
    assert len(backend.started) == started  # nothing until the generation moves
    sup.update([placement(generation=2)])
    settle(sup)
    assert len(backend.started) == started + 1
    assert reports.sent[-1][1]["restarts"] == 0


def test_restart_policy_resets_after_a_long_run() -> None:
    policy = config.Restart()
    decision = restart.on_exit(policy, [1.0, 2.0], started_at=0.0, exited_at=100.0,
                               rand=lambda: 0.5)  # fmt: skip
    assert decision.crashes == [] and decision.retry_at == 110.0
    capped = restart.delay(policy, 10, rand=lambda: 1.0)
    assert capped == policy.max * 1.2


# --- stop ------------------------------------------------------------------------------------


def test_stop_waits_the_grace_then_terminates_then_kills(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    sup.update([placement(desired="stopped", stop_grace_seconds=60)])
    sup.tick()
    stopping = reports.sent[-1][1]
    assert stopping["state"] == "stopping" and stopping["deadline_at"] is not None
    clock.now += 59
    sup.tick()
    assert backend.terminated == []
    clock.now += 1
    sup.tick()
    assert backend.terminated == ["maity_maity_agent-3"]
    clock.now += supervisor.KILL_AFTER
    sup.tick()
    sup.tick()
    assert "maity_maity_agent-3" in backend.killed
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)


def test_a_process_ending_within_the_grace_is_stopped_at_once(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    sup.update([placement(desired="stopped")])
    sup.tick()
    backend.exit("maity_maity_agent-3", 0)
    sup.tick()
    assert backend.terminated == []
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)


def test_stop_grace_is_capped_by_the_configuration(world: Any) -> None:
    sup, _, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    sup.update([placement(desired="stopped", stop_grace_seconds=900)])
    sup.tick()
    assert sup.records["plc-0003"].deadline_at == clock.now + sup.cfg.limits.stop_grace_max


def test_a_stopped_placement_without_a_session_is_reported_once(world: Any) -> None:
    sup, backend, reports, _, _ = world
    sup.update([placement(desired="stopped")])
    sup.tick()
    sup.tick()
    assert states(reports) == [("stopped", "stopped_by_hub", None)]
    assert backend.started == []


def test_a_new_generation_restarts_a_running_session(world: Any) -> None:
    sup, backend, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    sup.update([placement(generation=2, stop_grace_seconds=0)])
    sup.tick()
    sup.tick()
    assert backend.terminated == ["maity_maity_agent-3"]
    backend.exit("maity_maity_agent-3", 143)
    settle(sup)
    assert backend.started[-1][0] == "maity_maity_agent-3"
    assert backend.live["maity_maity_agent-3"].generation == 2


# --- refusals --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"project": "anna/other"}, ("project_refused", None)),
        ({"workspace": {"clone": "a", "repository": "https://github.com/x/y"}},
         ("repository_refused", None)),
        ({"harness": "claude-code"}, ("harness_refused", None)),
        ({"mode": "interactive", "harness": "codex"}, ("harness_refused", "mode_unsupported")),
        ({"model": "opus"}, ("harness_refused", "model_unsupported")),
        # An effort the harness does not offer (now): never started on its default instead.
        ({"effort": "medium"}, ("harness_refused", "effort_unsupported")),
    ],
)  # fmt: skip
def test_placements_outside_the_configuration_fail(
    world: Any, change: dict[str, Any], expected: tuple[str, str | None]
) -> None:
    sup, backend, reports, _, _ = world
    sup.update([placement(**change)])
    sup.tick()
    assert states(reports) == [("failed", *expected)]
    assert backend.started == []


@pytest.mark.parametrize(
    ("version", "refused"),
    [("2.1.294", True), ("2.1.295", False), ("2.1.325", False), (None, True), ("dev", True),
     ("2.1.295-rc.1", True), ("2.1.295-dev", True), ("2.1.295+build", False),
     ("2.1.296-rc.1", False)],
)  # fmt: skip
def test_claude_codes_sandbox_starts_only_where_its_hooks_refuse_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str | None, refused: bool
) -> None:
    """The runner's hook relies on `onFailure: "block"` (Claude Code 2.1.295): an older or
    unknown version gets no sandbox, and `require_sandbox` refuses the start."""
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(root=tmp_path, max_agents=2)
                    + "\n[harness.claude-code]\nrequire_sandbox = true\n")  # fmt: skip
    (tmp_path / "st").mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setattr(capabilities, "sandbox_available", lambda *a, **k: True)
    probes = {
        "stub": capabilities.Probe(None, None, None),
        "codex": capabilities.Probe("/usr/bin/codex", "0.40.0", None),
        "claude-code": capabilities.Probe("/usr/bin/claude", version, None),
    }
    sup = supervisor.Supervisor(
        config.load(path), FakeTmux(), Reports(), [].append, probes, now=Clock(),  # type: ignore[arg-type]
        rand=lambda: 0.5,
    )  # fmt: skip
    target = sup.targets["local"]
    assert target.sandbox["claude-code"] is not refused
    found = sup._refusal(placement(harness="claude-code"), target)
    assert (found == ("harness_refused", None)) is refused


def _claude_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str | None, extra: str, tools: bool
) -> supervisor.Supervisor:
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(root=tmp_path, max_agents=2)
                    + f"\n[harness.claude-code]\n{extra}")  # fmt: skip
    (tmp_path / "st").mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setattr(capabilities, "sandbox_available", lambda *a, **k: tools)
    probes = {
        "stub": capabilities.Probe(None, None, None),
        "codex": capabilities.Probe("/usr/bin/codex", "0.40.0", None),
        "claude-code": capabilities.Probe("/usr/bin/claude", version, None),
    }
    return supervisor.Supervisor(
        config.load(path), FakeTmux(), Reports(), [].append, probes, now=Clock(),  # type: ignore[arg-type]
        rand=lambda: 0.5,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("version", "extra", "tools", "refused"),
    [("2.1.294", "", True, True), (None, "", True, True), ("2.1.295+", "", True, True),
     ("2.1.295", "", True, False), ("2.1.294", "", False, False),
     ("2.1.294", "require_sandbox = false\n", True, False),
     (None, "require_sandbox = false\n", True, False)],
)  # fmt: skip
def test_an_old_or_unknown_claude_code_is_refused_by_default_where_its_sandbox_could_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str | None,
    extra: str,
    tools: bool,
    refused: bool,
) -> None:
    """With bwrap and socat there, only the version would keep the sandbox off: without
    `require_sandbox` that is a refusal, not an unsandboxed start; `require_sandbox = false`
    is the opt-out, and a host without the tools runs unsandboxed as before."""
    sup = _claude_world(tmp_path, monkeypatch, version, extra, tools)
    target = sup.targets["local"]
    assert ("claude-code" in target.held) is (tools and version != "2.1.295")
    found = sup._refusal(placement(harness="claude-code"), target)
    assert (found == ("harness_refused", None)) is refused


def test_the_launch_uses_the_binary_and_sandbox_the_gate_decided_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keeper may swap a tool (a rollback) between the start gate and the launch: the
    launch keeps the gate's binary and sandbox, never the new binary under the old answer."""
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    target = sup.targets["local"]
    p = placement(harness="claude-code")
    view = supervisor.GateView.of(target, "claude-code")
    assert view == supervisor.GateView(capabilities.Probe("/usr/bin/claude", "2.1.325", None),
                                       True, False)  # fmt: skip
    # the rollback, as Keeper.refresh writes it
    target.probes["claude-code"] = capabilities.Probe("/old/claude", "2.1.294", None)
    target.sandbox["claude-code"] = False
    target.held.add("claude-code")
    assert sup._refusal(p, target, view) is None  # the gate's view
    assert sup._refusal(p, target) == ("harness_refused", None)  # a new look refuses
    place = workspace.Workspace(tmp_path / "ws" / "c", "maity", "c")
    harness = sup.cfg.harnesses["claude-code"]
    ctx = sup._context(p, harness, place, target, view=view)
    assert (ctx.binary, ctx.sandbox) == ("/usr/bin/claude", True)
    later = sup._context(p, harness, place, target)
    assert (later.binary, later.sandbox) == ("/old/claude", False)


def test_the_sandbox_context_names_the_workspaces_root_resolved_as_scratch_of_does(
    world: Any, tmp_path: Path
) -> None:
    """The root the deny lists and rules name is the one scratch_of and locate build from: a
    local root that is a link is named by the directory it leads to (tsk-ev3tbfynctj9)."""
    sup, _, _, _, _ = world
    target = sup.targets["local"]
    link = tmp_path / "ws-link"
    link.symlink_to(target.workspaces, target_is_directory=True)
    target.workspaces = link
    place = workspace.locate(link, "maity", "agent-3")
    ctx = sup._context(placement(), sup.cfg.harnesses["stub"], place, target)
    root = workspace.scratch_holder_of(link, target.host).parent
    assert root == target.workspaces.resolve() != link
    assert ctx.workspaces == root and place.path.parent.parent == root
    assert workspace.scratch_of(link, "maity", "plc-0003").parent.parent.parent == root


@pytest.mark.parametrize("extra", ["", "require_sandbox = false\n"])
def test_a_sandboxed_start_is_refused_while_settings_switch_hooks_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: str
) -> None:
    """Read at the start: the runner's hook would not run, so nothing starts without it."""
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", extra, True)
    sup.log = logged.append
    target = sup.targets["local"]
    assert sup._refusal(placement(harness="claude-code"), target) is None
    managed = capabilities.CLAUDE_MANAGED["linux"]
    managed.parent.mkdir(parents=True)
    managed.write_text('{"allowManagedHooksOnly": true}')
    assert sup._refusal(placement(harness="claude-code"), target) == ("harness_refused", None)
    assert any("sets allowManagedHooksOnly" in line for line in logged)


SOCKET_FILES = [
    ('{"sandbox": {"network": {"allowAllUnixSockets": false}}}',
     "sets sandbox.network.allowAllUnixSockets"),
    ('{"sandbox": {"network": {"allowUnixSockets": ["/x"]}}}',
     "sets sandbox.network.allowUnixSockets"),
    ('{"sandbox": {"seccompConfig": {}}}', "sets sandbox.seccompConfig"),
    ('{"permissions": {}}', None),
    ("{not json", "cannot be read as JSON"),
]  # fmt: skip


@pytest.mark.parametrize(("text", "why"), SOCKET_FILES)
def test_a_sandboxed_start_is_refused_while_the_users_settings_carry_a_socket_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, why: str | None
) -> None:
    """The placement pins its Unix socket settings and refuses user settings that would change
    them, read at every start; an unreadable file refuses too. Other harnesses are not
    asked."""
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        capabilities, "claude_seccomp", lambda as_user: capabilities.ClaudeSeccomp("ok", "x64")
    )
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    sup.log = logged.append
    target = sup.targets["local"]
    user = Path.home() / ".claude" / "settings.json"
    user.parent.mkdir()
    user.write_text(text)
    found = sup._refusal(placement(harness="claude-code"), target)
    if why is None:
        assert found is None and logged == []
    else:
        assert found == ("harness_refused", None)
        assert len(logged) == 1 and why in logged[0] and str(user) in logged[0]
    assert sup._refusal(placement(harness="codex"), target) is None


@pytest.mark.parametrize(
    ("text", "why", "line"),
    [('{"sandbox": {"network": {"allowAllUnixSockets": true}}}',
      "sets sandbox.network.allowAllUnixSockets", "pins its Unix socket settings"),
     ('{"sandbox": {"seccompConfig": {}}}', "sets sandbox.seccompConfig",
      "pins its Unix socket settings"),
     # An unreadable managed file is already refused by the hook check, read first.
     ("{not json", "cannot be read as JSON", "the runner's hook would not run")],
)  # fmt: skip
def test_a_sandboxed_start_is_refused_while_the_managed_settings_carry_a_socket_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, why: str, line: str
) -> None:
    """The managed settings win over the placement's file: a socket key there refuses the
    start like one in the user's settings, and an unreadable file refuses it too."""
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        capabilities, "claude_seccomp", lambda as_user: capabilities.ClaudeSeccomp("ok", "x64")
    )
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    sup.log = logged.append
    target = sup.targets["local"]
    managed = capabilities.CLAUDE_MANAGED["linux"]
    managed.parent.mkdir(parents=True)
    managed.write_text(text)
    assert sup._refusal(placement(harness="claude-code"), target) == ("harness_refused", None)
    assert len(logged) == 1 and why in logged[0] and str(managed) in logged[0]
    assert line in logged[0]


@pytest.mark.parametrize(
    ("record", "installed", "warned"),
    [(None, "2.1.325", "has not passed on this target, installed 2.1.325"),
     ({"local": "2.1.324"}, "2.1.325", "last passed with 2.1.324, installed 2.1.325"),
     ({"local": "2.1.325"}, "2.1.325", None),
     ({"other": "2.1.325"}, "2.1.325", "has not passed on this target")],
)  # fmt: skip
def test_a_start_after_a_version_change_warns_to_run_check_and_still_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    record: dict[str, str] | None,
    installed: str,
    warned: str | None,
) -> None:
    """The version whose `check` probe passed is read from the state directory: a different
    one, or none, is logged at the start and refuses nothing."""
    import sys

    from maity import state

    monkeypatch.setattr(sys, "platform", "linux")
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, installed, "", True)
    sup.log = logged.append
    if record is not None:
        state.save_state(sup.cfg.state_dir, record, name=capabilities.PROBE_FILE)
    target = sup.targets["local"]
    view = supervisor.GateView.of(target, "claude-code")
    sup._probe_warning(target, view, "s")
    if warned is None:
        assert logged == []
    else:
        assert len(logged) == 1 and warned in logged[0], logged
        assert logged[0].endswith("run `maity-runner check`")
    logged.clear()
    sup._probe_warning(target, supervisor.GateView(view.found, False, False), "s")
    monkeypatch.setattr(sys, "platform", "darwin")
    sup._probe_warning(target, view, "s")
    assert logged == []  # unsandboxed, or Seatbelt: no probe to have passed


def test_the_version_warning_is_logged_once_per_target_and_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two launches with the same installed version warn once; a new version warns again,
    and so does the first version on another target."""
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    sup.log = logged.append
    target = sup.targets["local"]
    view = supervisor.GateView.of(target, "claude-code")
    sup._probe_warning(target, view, "a")
    sup._probe_warning(target, view, "b")
    assert len(logged) == 1 and "installed 2.1.325" in logged[0]
    newer = supervisor.GateView(capabilities.Probe("/usr/bin/claude", "2.1.330", None), True,
                                False)  # fmt: skip
    sup._probe_warning(target, newer, "c")
    sup._probe_warning(target, newer, "d")
    assert len(logged) == 2 and "installed 2.1.330" in logged[1]
    other = replace(target, name="build-9", probe_warned=set())
    sup._probe_warning(other, view, "e")
    assert len(logged) == 3 and "build-9" in logged[2]


SECCOMP_ANSWERS = {
    "ok": capabilities.ClaudeSeccomp("ok", "x64"),
    "unsupported_arch": capabilities.ClaudeSeccomp(
        "unsupported_arch", "riscv64", "machine riscv64"
    ),
    "no_seccomp": capabilities.ClaudeSeccomp("no_seccomp", "x64", "no Seccomp line"),
    "inconclusive": capabilities.ClaudeSeccomp("inconclusive", detail="could not be read"),
}


@pytest.mark.parametrize("outcome", sorted(SECCOMP_ANSWERS))
def test_a_sandboxed_claude_code_start_needs_the_seccomp_preflight_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """On Linux only `ok` starts a sandboxed Claude Code placement; an unsupported machine, a
    kernel without seccomp filtering and an answer that could not be read refuse it with the
    reason in the log. Other harnesses are not asked."""
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    asked: list[object] = []

    def preflight(as_user: object) -> capabilities.ClaudeSeccomp:
        asked.append(as_user)
        return SECCOMP_ANSWERS[outcome]

    monkeypatch.setattr(capabilities, "claude_seccomp", preflight)

    def probe(*args: object) -> object:
        raise AssertionError("the headless probe runs in `check` only, never at a start")

    monkeypatch.setattr(capabilities, "claude_socket_probe", probe)
    logged: list[str] = []
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    sup.log = logged.append
    target = sup.targets["local"]
    found = sup._refusal(placement(harness="claude-code"), target)
    if outcome == "ok":
        assert found is None and logged == []
    else:
        assert found == ("harness_refused", None)
        assert logged == [capabilities.claude_seccomp_line(SECCOMP_ANSWERS[outcome])]
        assert logged[0].endswith("its placements are not started")
    assert len(asked) == 1
    for other in ("stub", "codex"):
        assert sup._refusal(placement(harness=other), target) is None
    assert len(asked) == 1  # only claude-code asks


def test_an_ok_preflight_is_kept_and_any_other_answer_is_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    answers = [SECCOMP_ANSWERS["inconclusive"], SECCOMP_ANSWERS["ok"]]
    asked: list[str] = []

    def preflight(as_user: object) -> capabilities.ClaudeSeccomp:
        asked.append("asked")
        return answers.pop(0)

    monkeypatch.setattr(capabilities, "claude_seccomp", preflight)
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    target = sup.targets["local"]
    p = placement(harness="claude-code")
    assert sup._refusal(p, target) == ("harness_refused", None)
    assert sup._refusal(p, target) is None  # read again, now ok
    assert sup._refusal(p, target) is None  # kept: not read a third time
    assert asked == ["asked", "asked"]


def test_an_ssh_target_reads_its_preflight_again_after_it_was_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host behind an ssh target's name may be another machine or a new kernel when it
    comes back: its kept `ok` is forgotten while it is unreachable. A local target keeps it."""
    from maity_runner.asuser import Ssh

    answers = [SECCOMP_ANSWERS["ok"], SECCOMP_ANSWERS["no_seccomp"]]
    asked: list[object] = []

    def preflight(as_user: object) -> capabilities.ClaudeSeccomp:
        asked.append(as_user)
        return answers.pop(0)

    monkeypatch.setattr(capabilities, "claude_seccomp", preflight)
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", True)
    sup.log = lambda line: None
    local = sup.targets["local"]
    local.seccomp = SECCOMP_ANSWERS["ok"]
    sup._reachable(local, False, 1.0, "gone")
    assert local.seccomp == SECCOMP_ANSWERS["ok"]  # the local machine does not change
    host = replace(local, name="build-9", as_user=Ssh(name="build-9"), seccomp=None,
                   reachable=True, unreachable_since=None)  # fmt: skip
    assert sup._seccomp(host).outcome == "ok"
    assert sup._seccomp(host).outcome == "ok"  # kept while it stays reachable
    assert len(asked) == 1
    sup._reachable(host, False, 2.0, "connection refused")
    assert host.seccomp is None
    sup._reachable(host, True, 3.0)
    found = sup._seccomp(host)
    assert found.outcome == "no_seccomp" and len(asked) == 2  # read again: now refused
    assert host.seccomp is None  # and not kept


@pytest.mark.parametrize(("platform", "tools"), [("darwin", True), ("linux", False)])
def test_no_preflight_under_seatbelt_or_without_claude_codes_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, tools: bool
) -> None:
    """Seatbelt has no seccomp step; an unsandboxed Claude Code is reported as such already."""
    import sys

    monkeypatch.setattr(sys, "platform", platform)

    def preflight(as_user: object) -> capabilities.ClaudeSeccomp:
        raise AssertionError("not asked")

    monkeypatch.setattr(capabilities, "claude_seccomp", preflight)
    sup = _claude_world(tmp_path, monkeypatch, "2.1.325", "", tools)
    assert sup._refusal(placement(harness="claude-code"), sup.targets["local"]) is None


def test_a_missing_harness_binary(world: Any) -> None:
    sup, _, reports, _, _ = world
    sup.probes["codex"] = capabilities.Probe(None, None, "binary_not_found")
    sup.update([placement(harness="codex")])
    sup.tick()
    assert states(reports) == [("failed", "harness_missing", "binary_not_found")]


def test_an_unrecorded_directory_is_not_used(world: Any) -> None:
    sup, backend, reports, _, _ = world
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git" / "maity").mkdir(parents=True)
    (place.path / ".git" / "maity" / "credential").write_text("mty1.crd-x.y")
    sup.update([placement()])
    settle(sup)
    assert states(reports)[-1] == ("failed", "workspace_in_use", "workspace_unrecorded")
    assert backend.live == {}


def test_a_credential_that_should_be_there_and_is_not(world: Any) -> None:
    sup, _, reports, _, _ = world
    recorded(sup.cfg, credential=False)
    sup.update([placement()])
    sup.tick()
    assert states(reports) == [("failed", "join_failed", "credential_missing")]


class Pickups(Reports):
    """Reports, and the pickup: answers from a list (dict, or an exception to raise)."""

    def __init__(self, *answers: Any) -> None:
        super().__init__()
        self.answers = list(answers)
        self.pickups: list[dict[str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if path.endswith("/join"):
            self.pickups.append(body)
            answer = self.answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return super().call(method, path, body=body)


PICKUP = {"join_url": "https://hub.example/join/tok", "code": "AAAA-BBBB-CCCC", "pickup": 1}
NEW = {"id": None, "handle": "agent-3", "member": False, "credential_expected": False}


def joining(
    monkeypatch: pytest.MonkeyPatch, result: tuple[bool, str | None] = (True, None)
) -> list[Any]:
    """Replace the child `maity join`: on success it writes what the real one would."""
    calls: list[Any] = []

    def fake(
        place: workspace.Workspace, url: str, code: str, *rest: Any
    ) -> tuple[bool, str | None]:
        calls.append((place.path.name, url, code))
        if result[0]:
            state.write_credential(place.credential.parent, state.Secret("mty1.crd-x.y"))
            state.save_state(place.credential.parent, {"member_id": "agt-3"})
        return result

    monkeypatch.setattr(join, "run_join", fake)
    return calls


def new_clone(cfg: config.Config) -> workspace.Workspace:
    """A clone recorded under the handle, before the first join (no credential)."""
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git").mkdir(parents=True)
    (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {REPO}\n')
    workspace.record(cfg.state_dir, place, "agent-3", "plc-0003")
    return place


def test_a_new_agent_is_picked_up_joined_and_started(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    calls = joining(monkeypatch)
    place = new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.client.pickups == [{"observed_generation": 1}]
    assert calls == [("agent-3", PICKUP["join_url"], PICKUP["code"])]
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert workspace.records(sup.cfg.state_dir)[str(place.path)]["agent"] == "agt-3"


def test_a_lost_pickup_answer_is_retried(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sup, backend, _, clock, _ = world
    sup.client = Pickups(hub.HubError("reset", status=None), PICKUP)
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert backend.started == [] and sup.records["plc-0003"].state != "failed"
    clock.now += supervisor.PICKUP_RETRY
    settle(sup)
    assert len(sup.client.pickups) == 2 and len(backend.started) == 1


@pytest.mark.parametrize(
    ("pickup", "joined", "detail"),
    [
        (hub.HubError("used", code="pickup_used", status=409), (True, None), "pickup_used"),
        (hub.HubError("no", code="pickup_not_allowed", status=409), (True, None),
         "pickup_not_allowed"),
        (hub.HubError("quota", code="instance_quota", status=409), (True, None),
         "instance_quota"),
        (PICKUP, (False, "code_invalid"), "code_invalid"),
        (PICKUP, (False, None), None),
    ],
)  # fmt: skip
def test_a_join_that_fails_is_join_failed(
    world: Any, monkeypatch: pytest.MonkeyPatch, pickup: Any, joined: Any, detail: Any
) -> None:
    sup, backend, reports, _, _ = world
    sup.client = Pickups(pickup)
    joining(monkeypatch, joined)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert backend.started == []
    assert (sup.records["plc-0003"].state, sup.records["plc-0003"].reason) == (
        "failed", "join_failed"
    )  # fmt: skip
    assert sup.records["plc-0003"].detail == detail


def _forbidden(reason: str) -> hub.HubError:
    err = hub.HubError("join: forbidden: no", code="forbidden", status=403)
    err.details = {"reason": reason}
    return err


@pytest.mark.parametrize(
    ("pickup", "detail"),
    [
        (_forbidden("member_agents_max"), "member_agents_max"),
        (_forbidden("Not A Code"), "forbidden"),
        (_forbidden("member_agents_max\n"), "forbidden"),
        (hub.HubError("lf", code="instance_quota\n", status=409), None),
        (hub.HubError("odd", code="Some Text", status=409), None),
        (hub.HubError("int", code=cast(Any, 409), status=409), None),  # no string: not a crash
    ],
)
def test_a_refused_pickup_reports_the_hubs_code_in_code_form(
    world: Any, monkeypatch: pytest.MonkeyPatch, pickup: hub.HubError, detail: str | None
) -> None:
    sup, _, _, _, _ = world
    sup.client = Pickups(pickup)
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert (sup.records["plc-0003"].reason, sup.records["plc-0003"].detail) == (
        "join_failed", detail
    )  # fmt: skip


def test_serve_logs_each_new_state_of_a_placement_once(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, logs = world
    sup.client = Pickups(hub.HubError("quota", code="instance_quota", status=409))
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    settle(sup)
    # The refusal's warning comes from the start thread, so its place against `starting` is
    # not fixed; it always comes before `failed`, which is logged once the thread entered it.
    warning = "plc-0003: warning: join pickup refused: instance_quota (reason -, why -)"
    failed = "plc-0003: failed join_failed instance_quota (generation 1)"
    assert logs.count(warning) == 1
    assert logs.index(warning) < logs.index(failed)
    lines = [line for line in logs if line.startswith("plc-0003: ") and line != warning]
    assert lines == ["plc-0003: starting (generation 1)", failed]
    assert not any("AAAA-BBBB-CCCC" in line or "/join/tok" in line for line in logs)


def _not_allowed(why: str) -> hub.HubError:
    err = hub.HubError("join: pickup_not_allowed: no", code="pickup_not_allowed", status=409)
    err.details = {"why": why}
    return err


@pytest.mark.parametrize(
    "why",
    ["not_running", "stale_generation", "credential_issued", "project_not_allowed",
     "handle_taken", "creator_lacks_authority"],
)  # fmt: skip
def test_a_refused_pickup_logs_one_warning_with_its_code_and_why(
    world: Any, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    """tsk-fveaj86ec6e2: each `pickup_not_allowed` cause of §15.9 is named in one warning
    line, while the reported detail keeps the code alone."""
    sup, _, _, _, logs = world
    sup.client = pickups = Pickups(_not_allowed(why))
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    warnings = [line for line in logs if "warning:" in line]
    assert warnings == [
        f"plc-0003: warning: join pickup refused: pickup_not_allowed (reason -, why {why})"
    ]
    rec = sup.records["plc-0003"]  # the report keeps the code alone
    assert (rec.state, rec.reason, rec.detail) == ("failed", "join_failed", "pickup_not_allowed")
    # and that is what reached the hub: the Pickups client holds the reports on the wire
    assert states(pickups)[-1] == ("failed", "join_failed", "pickup_not_allowed")


@pytest.mark.parametrize(
    ("pickup", "line"),
    [
        (_forbidden("member_agents_max"),
         "join pickup refused: forbidden (reason member_agents_max, why -)"),
        (hub.HubError("404 Not Found", code="not_found", status=404),
         "join pickup refused: not_found (reason -, why -)"),
        (_not_allowed("Some Text mty1.crd-x.y"),
         "join pickup refused: pickup_not_allowed (reason -, why -)"),
        (hub.HubError("odd", code="Some Text", status=409),
         "join pickup refused: - (reason -, why -)"),
    ],
)  # fmt: skip
def test_a_pickup_refusal_logs_only_values_in_code_form(
    world: Any, monkeypatch: pytest.MonkeyPatch, pickup: hub.HubError, line: str
) -> None:
    sup, _, _, _, logs = world
    sup.client = Pickups(pickup)
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert [x for x in logs if "warning:" in x] == [f"plc-0003: warning: {line}"]
    assert not any("mty1." in x or "Some Text" in x for x in logs)


@pytest.mark.parametrize(
    ("joined", "line"),
    [
        ((False, "not_found"), "join exchange refused: not_found (reason -, why -)"),
        ((False, "code_invalid"), "join exchange refused: code_invalid (reason -, why -)"),
        ((False, None), "join exchange refused: - (reason -, why -)"),
    ],
)
def test_a_refused_exchange_logs_one_warning_with_its_code(
    world: Any, monkeypatch: pytest.MonkeyPatch, joined: tuple[bool, str | None], line: str
) -> None:
    sup, _, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch, joined)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert [x for x in logs if "warning:" in x] == [f"plc-0003: warning: {line}"]
    assert not any("AAAA-BBBB-CCCC" in x or "/join/tok" in x for x in logs)


def test_a_failed_clone_logs_why_and_reports_only_the_code(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, reports, _, logs = world

    def fails(*args: Any, **kwargs: Any) -> None:
        raise workspace.Refused("clone_failed", why="maity runs no git here: the clone is odd")

    monkeypatch.setattr(workspace, "prepare", fails)
    sup.update([placement(agent=NEW)])  # no clone yet: the start clones first
    settle(sup)
    lines = [line for line in logs if line.startswith("plc-0003: ")]
    assert "plc-0003: clone_failed: maity runs no git here: the clone is odd" in lines
    assert "plc-0003: failed clone_failed (generation 1)" in lines
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail, rec.exit_code) == (
        "failed", "clone_failed", None, None
    )  # fmt: skip
    assert "maity runs no git" not in json.dumps(reports.sent)


def test_a_workspaces_root_resolving_to_a_wildcard_path_logs_why(
    world: Any, tmp_path: Path
) -> None:
    """A workspaces root that is a symlink to a real path carrying a wildcard char is refused
    at the placement choke point (`workspace.locate`). The report keeps only the codes; the
    runner log carries the `why`, so the operator can see which character and where."""
    sup, backend, reports, _, logs = world
    assert sup.cfg.local is not None
    real = tmp_path / "ws-real*dir"
    real.mkdir()
    sup.cfg.local.workspaces.symlink_to(real)  # {root}/ws -> a real path carrying `*`
    sup.update([placement()])
    settle(sup)
    assert backend.started == []
    assert states(reports)[-1] == ("failed", "workspace_in_use", "workspace_unrecorded")
    lines = [line for line in logs if line.startswith("plc-0003: ")]
    why = next((line for line in lines if line.startswith("plc-0003: workspace_in_use: ")), None)
    assert why is not None, lines  # absent without the start-path handler's `why` logging
    assert "*" in why and "wildcard" in why and str(real) in why
    sent = json.dumps(reports.sent)
    assert "wildcard" not in sent and str(real) not in sent  # codes only


def test_a_layout_mismatch_on_an_owned_clone_logs_why(world: Any) -> None:
    """`workspace.owned` refuses with a `why` when the recorded layout is not the located one.
    The report keeps only the codes; the runner log carries the `why`, like the locate handler
    (the sibling start-path handler for the `owned` refusal logs it too)."""
    sup, backend, reports, _, logs = world
    assert sup.cfg.local is not None
    # Recorded as a workspace folder, but the stub placement locates a plain clone.
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3", folder=True)
    place.path.mkdir(parents=True)
    workspace.record(sup.cfg.state_dir, place, "agt-3", "plc-0003")
    sup.update([placement()])
    settle(sup)
    assert backend.started == []
    assert states(reports)[-1] == ("failed", "workspace_in_use", "workspace_unrecorded")
    lines = [line for line in logs if line.startswith("plc-0003: ")]
    why = next((line for line in lines if line.startswith("plc-0003: workspace_in_use: ")), None)
    assert why is not None, lines  # absent without the owned handler's `why` logging
    assert "recorded as a folder, not a clone" in why
    assert "recorded as a folder" not in json.dumps(reports.sent)  # codes only


# What a session of the agent could leave behind for the next one, or for a person's git: each
# points git at another repository. The sandbox keeps `config.worktree` from it, not the others.
PLANTED = {
    "commondir": ("commondir", "../../other/.git\n"),
    "worktrees": ("worktrees/elsewhere/gitdir", "/somewhere/else/.git\n"),
    "config.worktree": ("config.worktree", "[core]\n\thooksPath = /tmp/h\n"),
}


@pytest.mark.parametrize("planted", sorted(PLANTED))
def test_a_clone_with_a_planted_redirect_does_not_start(
    world: Any, monkeypatch: pytest.MonkeyPatch, planted: str
) -> None:
    """End to end: the start reads the existing clone as maity's own git and `gc` do, and
    refuses it before the join and the harness; the report carries the codes, the log why.
    Nothing tries again: the clone stays as it is until someone looks at it."""
    sup, backend, reports, _, logs = world
    reports = sup.client = Pickups(PICKUP)  # the reports go to the pickup client the start uses
    calls = joining(monkeypatch)
    place = new_clone(sup.cfg)
    entry, text = PLANTED[planted]
    (place.path / ".git" / entry).parent.mkdir(parents=True, exist_ok=True)
    (place.path / ".git" / entry).write_text(text)
    sup.update([placement(agent=NEW)])
    settle(sup)
    settle(sup)
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail, rec.retry_at) == (
        "failed", "workspace_in_use", "not_a_plain_clone", None
    )  # fmt: skip
    assert calls == [] and backend.started == []
    lines = [line for line in logs if line.startswith("plc-0003: ")]
    assert any(line.startswith("plc-0003: workspace_in_use: .git/") for line in lines), lines
    assert "plc-0003: failed workspace_in_use not_a_plain_clone (generation 1)" in lines
    assert ".git/" not in json.dumps(reports.sent)
    assert (place.path / ".git" / entry).read_text() == text  # the runner deletes nothing


@pytest.mark.parametrize(
    ("entry", "shown"),
    [("core.worktree", "core.worktree"), ("project.localname", "<key>")],
)
def test_refused_config_reaches_the_hub_without_its_private_data(
    world: Any, entry: str, shown: str
) -> None:
    sup, backend, _, _, _ = world
    reports = sup.client = Pickups(PICKUP)
    place = new_clone(sup.cfg)
    section, key = entry.split(".")
    with (place.path / ".git" / "config").open("a") as config_file:
        config_file.write(f"[{section}]\n {key} = private-workspace-value\n")
    sup.update([placement(agent=NEW, session=None)])
    settle(sup)
    report = reports.sent[-1][1]
    assert (
        report["state"],
        report["reason"],
        report["detail"],
        report["restarts"],
    ) == ("failed", "workspace_in_use", "not_a_plain_clone", 0)
    finding = report["finding"]
    assert (finding["cause"], finding["signals"]["process"]) == ("unknown", "gone")
    assert any(
        line["line"] == f"plc-0003: workspace_in_use: its .git/config sets {shown}"
        for line in finding["log"]
    )
    assert "private-workspace-value" not in json.dumps(report)
    assert "localname" not in json.dumps(report)
    assert not backend.started


def test_a_leftover_subagent_worktree_is_cleared_on_start(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Claude Code subagent's worktree left under `.claude/worktrees/` would read as
    unsupported and refuse the start; the supervisor clears it first, by file operations only,
    and the start proceeds."""
    sup, backend, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    admin = place.path / ".git" / "worktrees" / "agent-x"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{place.path / '.claude' / 'worktrees' / 'agent-x' / '.git'}\n")
    (place.path / ".claude" / "worktrees" / "agent-x").mkdir(parents=True)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert not admin.exists() and not (place.path / ".claude" / "worktrees" / "agent-x").exists()
    assert any("cleared leftover worktree" in line for line in logs)


def test_a_stale_worktree_registration_without_its_working_tree_is_cleared_on_start(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `.git/worktrees/<name>` left without its `.claude/worktrees/` working tree still reads
    as unsupported; the start-prune clears the dangling registration even though the working tree
    is gone, and the start proceeds."""
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    admin = place.path / ".git" / "worktrees" / "agent-x"
    admin.mkdir(parents=True)  # the registration, but no .claude/worktrees working tree
    (admin / "gitdir").write_text(f"{place.path / '.claude' / 'worktrees' / 'agent-x' / '.git'}\n")
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert not admin.exists()


def test_a_killed_gits_leftovers_are_removed_on_start_and_logged(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gc killed with the last session left `gc.pid` and an empty `HEAD.lock`: the start
    removes both before the clone check (which would refuse `HEAD.lock`), logs each with its
    size and mtime, keeps a lock with content and names it, and the session starts
    (gitleftovers, tsk-t21af5gdhsnz)."""
    sup, backend, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    git = place.repo / ".git"
    (git / "gc.pid").write_text("12 agents03")
    (git / "HEAD.lock").write_bytes(b"")
    (git / "index.lock").write_text("busy")  # content: kept (and a plain clone's file anyway)
    os.utime(git / "gc.pid", (1_700_000_000, 1_700_000_000))
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert not (git / "gc.pid").exists() and not (git / "HEAD.lock").exists()
    assert (git / "index.lock").read_text() == "busy"
    when = supervisor.stamp(1_700_000_000)
    assert f"plc-0003: removed .git/gc.pid left by a killed git (size 11, mtime {when})" in logs
    assert any(
        line.startswith("plc-0003: removed .git/HEAD.lock left by a killed git (size 0, mtime ")
        for line in logs
    )
    assert "plc-0003: kept .git/index.lock: not_empty (4 bytes)" in logs


def test_leftovers_are_not_touched_while_the_placement_has_a_live_session(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live session is adopted, never started: the start task does not run, so nothing in
    its `.git` is removed while its git may be holding a lock."""
    sup, backend, reports, _, _ = world
    place = recorded(sup.cfg)
    (place.repo / ".git" / "gc.pid").write_text("12 agents03")
    (place.repo / ".git" / "HEAD.lock").write_bytes(b"")
    called: list[Any] = []
    monkeypatch.setattr(AsUser, "git_leftovers", lambda self, under, repo: called.append(repo))
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.update([placement()])
    sup.tick()
    assert states(reports) == [("running", "adopted", None)]
    assert backend.started == [] and called == []
    assert (place.repo / ".git" / "gc.pid").exists()
    assert (place.repo / ".git" / "HEAD.lock").exists()


def test_a_failed_leftover_clearing_is_logged_and_the_start_goes_on_to_the_check(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ssh host's older `maity` has no `git-leftovers` op: the start logs it and goes on,
    and the clone check names what is left."""
    sup, backend, reports, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    (place.repo / ".git" / "HEAD.lock").write_bytes(b"")

    def fails(self: Any, under: Any, repo: Any) -> Any:
        raise OSError("git leftovers failed: invalid choice")

    monkeypatch.setattr(AsUser, "git_leftovers", fails)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert "plc-0003: git leftovers not cleared: git leftovers failed: invalid choice" in logs
    assert sup.records["plc-0003"].detail == "not_a_plain_clone"
    assert not backend.started


@pytest.mark.parametrize("given", ["link", "relative"])
def test_a_workspaces_root_through_a_link_or_relative_still_clears_the_leftovers(
    world: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, given: str
) -> None:
    """A local target's clone path is built from the resolved root (workspace.locate), so the
    root the cleanup is anchored at is resolved as well: a configured root through a link, or
    a relative one, still reaches the clone instead of reading it as outside the root."""
    sup, _, _, _, logs = world
    assert sup.cfg.local is not None
    real = sup.cfg.local.workspaces
    place = new_clone(sup.cfg)
    (place.repo / ".git" / "gc.pid").write_text("1 host")
    (place.repo / ".git" / "HEAD.lock").write_bytes(b"")
    if given == "link":
        root = tmp_path / "ws-link"
        root.symlink_to(real, target_is_directory=True)
    else:
        monkeypatch.chdir(real.parent)
        root = Path(real.name)
    target = SimpleNamespace(as_user=RUNNER, workspaces=root, host="")
    sup._clear_git_leftovers(placement(agent=NEW), place, "agent-3", target)
    assert not (place.repo / ".git" / "gc.pid").exists()
    assert not (place.repo / ".git" / "HEAD.lock").exists()
    assert not any("skipped" in line for line in logs), logs


def test_a_failing_existence_probe_is_logged_and_the_start_goes_on(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe for the clone's `.git` runs on the agents' side as well (sudo, ssh): when it
    raises, the cleanup logs one line and the start goes on to the workspace preparation."""
    sup, backend, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    real = AsUser.exists
    failed: list[Path] = []

    def exists(self: Any, path: Path, kind: str = "-e") -> bool:
        # The cleanup's probe is the first for `.git` as a directory; later steps of the
        # start ask again and get the real answer.
        if path == place.repo / ".git" and kind == "-d" and not failed:
            failed.append(path)
            raise OSError("probe failed\n\x1b[2Jforged")
        return real(self, path, kind)

    monkeypatch.setattr(AsUser, "exists", exists)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert "plc-0003: git leftovers not cleared: probe failed\\n\\x1b[2Jforged" in logs
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]


def test_a_forged_answer_cannot_flood_the_log(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """At most as many lines as there are allowed names, whatever length the list has."""
    sup, _, _, _, logs = world
    place = new_clone(sup.cfg)
    many = [{"path": ".git/gc.pid", "size": 1, "mtime": 1}] * 100
    monkeypatch.setattr(
        AsUser, "git_leftovers", lambda self, under, repo: {"removed": many, "kept": many}
    )
    assert sup.cfg.local is not None
    target = SimpleNamespace(as_user=RUNNER, workspaces=sup.cfg.local.workspaces, host="")
    sup._clear_git_leftovers(placement(agent=NEW), place, "agent-3", target)
    assert len([line for line in logs if "removed .git/gc.pid" in line]) == 5
    assert len([line for line in logs if "kept .git/gc.pid" in line]) == 5


@pytest.mark.parametrize(
    "answer",
    [
        {"removed": [{"path": ".git/gc.pid", "size": 3, "mtime": 300_000_000_000}], "kept": []},
        {"removed": [{"path": ".git/gc.pid", "size": 3, "mtime": -(10**18)}], "kept": []},
        {"removed": [{"path": ".git/gc.pid", "size": True, "mtime": True}], "kept": []},
        {"removed": 7, "kept": "x"},
        {"removed": [None, 3, "x"], "kept": [[1]]},
        {"removed": [{"path": ".git/gc.pid\n2026 plc-0004: forged", "size": 1, "mtime": 1}]},
        {"kept": [{"path": ".git/HEAD.lock", "why": "\x1b[31mred\nforged", "size": "9"}]},
        {"skipped": "link\nplc-0004: forged"},
        ["not", "a", "dict"],
        RuntimeError("boom\nplc-0004: forged \x1b[2J"),
    ],
    ids=["mtime-far", "mtime-negative", "bools", "not-lists", "not-dicts", "path-newline",
         "why-ansi", "skipped-newline", "not-a-dict", "raises"],
)  # fmt: skip
def test_an_untrusted_leftovers_answer_never_fails_the_start_or_forges_a_log_line(
    world: Any, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    """What the agents' side answers (an mtime the agent set, JSON from another user or an ssh
    host) is checked field by field: the start goes on, and only allowed paths, ints and the
    fixed codes reach the log; no newline or escape gets through."""
    sup, backend, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    new_clone(sup.cfg)

    def returns(self: Any, under: Any, repo: Any) -> Any:
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(AsUser, "git_leftovers", returns)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    for line in logs:
        assert "\n" not in line and "\x1b" not in line, line
        assert "forged" not in line or "\\n" in line, line  # only ever escaped
    mine = [line for line in logs if "git" in line and "plc-0003" in line]
    assert not any("plc-0004: forged" in line and "\\n" not in line for line in mine)


def test_a_foreign_workspace_with_a_leftover_is_refused_before_pruning(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clone another agent holds is refused (workspace_in_use) before anything is pruned: the
    start-prune only ever touches this agent's own clone, so a leftover in a foreign one is left
    exactly where it is."""
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git").mkdir(parents=True)
    (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {REPO}\n')
    workspace.record(sup.cfg.state_dir, place, "intruder", "other-plc")  # another agent's clone
    admin = place.path / ".git" / "worktrees" / "agent-x"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{place.path / '.claude' / 'worktrees' / 'agent-x' / '.git'}\n")
    (place.path / ".claude" / "worktrees" / "agent-x").mkdir(parents=True)
    sup.update([placement(agent=NEW)])
    settle(sup)
    settle(sup)
    assert sup.records["plc-0003"].reason == "workspace_in_use"
    assert backend.started == []
    assert admin.exists()  # not pruned: ownership is refused first
    assert (place.path / ".claude" / "worktrees" / "agent-x").exists()


def test_a_start_prune_that_times_out_is_logged_and_the_start_goes_on(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start-prune that times out (its op runs over sudo or on an ssh host) is caught and
    logged skipped, and the start still proceeds — the leftover simply waits for a later restart.
    Pins the `subprocess.TimeoutExpired` catch: without it the timeout would crash the start."""
    from maity_runner import asuser

    sup, backend, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    (place.path / ".git" / "worktrees").mkdir(parents=True)  # gates the prune block on

    def timeout(self: Any, repo: Path) -> dict[str, Any]:
        raise subprocess.TimeoutExpired(cmd="worktree-prune", timeout=1)

    monkeypatch.setattr(asuser.AsUser, "worktree_prune", timeout)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None  # the timeout did not fail the start
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert any("worktree prune skipped" in line for line in logs)


def test_a_leftover_the_start_prune_could_not_remove_is_named_in_the_log(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-9352edeh9r09: what the prune left (one it could not remove, or one not its own) is
    named in the runner's log beside what it removed, not only in the op's result."""
    from maity_runner import asuser

    sup, _, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    (place.path / ".git" / "worktrees").mkdir(parents=True)  # gates the prune block on

    def prune(self: Any, repo: Path) -> dict[str, Any]:
        return {
            "result": "pruned",
            "removed": [".claude/worktrees/agent-a"],
            "left": [".claude/worktrees/agent-b", ".git/worktrees/agent-b"],
        }

    monkeypatch.setattr(asuser.AsUser, "worktree_prune", prune)
    sup.update([placement(agent=NEW)])
    settle(sup)
    removed = "plc-0003: cleared leftover worktree(s): .claude/worktrees/agent-a"
    left = (
        "plc-0003: left worktree(s) the prune did not remove: "
        ".claude/worktrees/agent-b, .git/worktrees/agent-b"
    )
    assert any(removed in line for line in logs) and any(left in line for line in logs)


def test_the_prune_log_names_its_leftovers_printable_and_capped(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-h4jdwqvpa2cx: the names the prune reports come from the clone, so a name with a
    newline or an escape stays on its one log line, made printable, and a long list is cut to
    20 names and a count of the rest, for the removed and the left line alike."""
    from maity_runner import asuser

    sup, _, _, _, logs = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    (place.path / ".git" / "worktrees").mkdir(parents=True)  # gates the prune block on
    many = [f".claude/worktrees/agent-{i}" for i in range(25)]

    def prune(self: Any, repo: Path) -> dict[str, Any]:
        return {
            "result": "pruned",
            "removed": many,
            "left": [".claude/worktrees/evil\nplc-0003: forged line\x1b[2J", "x" * 300],
        }

    monkeypatch.setattr(asuser.AsUser, "worktree_prune", prune)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert not any("\n" in line or "\x1b" in line for line in logs)
    left = [line for line in logs if "the prune did not remove" in line]
    assert len(left) == 1
    assert ".claude/worktrees/evil?plc-0003: forged line?[2J, " + "x" * 100 in left[0]
    assert "x" * 101 not in left[0]
    removed = [line for line in logs if "cleared leftover worktree(s)" in line]
    assert len(removed) == 1
    assert removed[0].endswith(".claude/worktrees/agent-19 and 5 more")
    assert "agent-20" not in removed[0]


def test_start_refuses_a_foreign_clone_before_the_prune_touches_it(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Driving `_start` straight at a clone another agent holds (so it is not refused earlier in
    `_launch`): ownership is checked before the start-prune runs, so the foreign clone's leftover
    is left exactly where it is. This pins the order — were the prune to run first, it would clear
    a clone this agent does not hold."""
    from maity_runner import targets

    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    assert sup.cfg.local is not None
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git").mkdir(parents=True)
    (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {REPO}\n')
    workspace.record(sup.cfg.state_dir, place, "intruder", "other-plc")  # another agent's clone
    admin = place.path / ".git" / "worktrees" / "agent-x"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{place.path / '.claude' / 'worktrees' / 'agent-x' / '.git'}\n")
    (place.path / ".claude" / "worktrees" / "agent-x").mkdir(parents=True)

    p = placement(agent=NEW)
    sup.update([p])  # desired, so `_start` does not stop as unwanted
    target = targets.local(sup.cfg, sup.probes, backend)
    rec = supervisor.Record(generation=p["generation"], since=sup.now())
    harness = sup.cfg.harnesses[p["harness"]]
    name = tmux.session_name(p["project_id"], p["workspace"]["clone"])
    view = supervisor.GateView.of(target, harness.id)
    sup._start(p, rec, place, name, harness, p["agent"], target=target, view=view)

    assert rec.reason == "workspace_in_use"
    assert backend.started == []
    assert admin.exists()  # ownership refused before the prune: the foreign leftover is left
    assert (place.path / ".claude" / "worktrees" / "agent-x").exists()


def test_a_clone_with_only_the_sandboxs_empty_placeholders_starts(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What Claude Code's sandbox leaves in a clone it ran in (empty) is no plant."""
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    place = new_clone(sup.cfg)
    for entry in ("config.worktree", "objects/info/alternates"):
        (place.path / ".git" / entry).parent.mkdir(parents=True, exist_ok=True)
        (place.path / ".git" / entry).write_text("")
    for entry in ("glab-cli", "modules", "remotes", "worktrees", "NOTES_MERGE_WORKTREE",
                  "info/.claude-sandbox-noreplace",
                  "objects/info/.claude-sandbox-noreplace",
                  "objects/info/commit-graphs/.claude-sandbox-noreplace"):  # fmt: skip
        (place.path / ".git" / entry).mkdir(parents=True)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert sup.records["plc-0003"].reason is None
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]


def test_a_pickup_not_found_fails_the_join_without_a_detail(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    sup.client = Pickups(hub.HubError("404 Not Found", code="not_found", status=404))
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    assert backend.started == []
    assert (sup.records["plc-0003"].reason, sup.records["plc-0003"].detail) == (
        "join_failed", None
    )  # fmt: skip


def test_a_rejoin_removes_the_old_credential_first(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    place = recorded(sup.cfg)
    seen: list[bool] = []

    def fake(
        place_: workspace.Workspace, url: str, code: str, *rest: Any
    ) -> tuple[bool, str | None]:
        seen.append(place_.credential.exists())
        place_.credential.write_text("mty1.crd-new.y")
        return True, None

    monkeypatch.setattr(join, "run_join", fake)
    sup.update([placement(rejoin=True)])
    settle(sup)
    assert seen == [False] and place.credential.read_text() == "mty1.crd-new.y"
    assert len(backend.started) == 1


def test_run_join_keeps_url_and_code_off_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["argv"], seen["input"], seen["env"] = command, kwargs["input"], kwargs["env"]
        nonce = kwargs["env"]["MAITY_ERROR_LINE"]
        line = f"maity: join: code_invalid: wrong\nmaity-error {nonce}: code_invalid\n"
        return subprocess.CompletedProcess(command, 1, "", line)

    monkeypatch.setattr("maity_runner.join.subprocess.run", fake_run)
    monkeypatch.setenv("MAITY_STATE_DIR", "/elsewhere")
    place = workspace.Workspace(tmp_path / "c", "maity", "c")
    assert join.run_join(place, "https://h/join/SECRET-TOKEN", "CODE-1234", tmp_path) == (
        False, "code_invalid"
    )  # fmt: skip
    assert not any("SECRET-TOKEN" in a or "CODE-1234" in a for a in seen["argv"])
    assert seen["input"] == "https://h/join/SECRET-TOKEN\nCODE-1234\n"
    assert seen["env"]["MAITY_STATE_DIR"] == str(place.credential.parent)
    assert re.fullmatch(r"[0-9a-f]{32}", seen["env"]["MAITY_ERROR_LINE"])
    assert "--no-resume" in seen["argv"] and "--join-file" in seen["argv"]


FORGED = "0" * 32  # a nonce that is not the call's own


@pytest.mark.parametrize(
    ("stderr", "detail"),
    [
        ("maity: join: instance_quota: 2\nmaity-error {n}: instance_quota\n", "instance_quota"),
        ("maity: join: forbidden: no\n  reason: member_join_limit\n"
         "maity-error {n}: forbidden member_join_limit\n", "member_join_limit"),
        ("maity: join: forbidden: refused\nmaity-error {n}: forbidden\n", "forbidden"),
        ("maity: cannot reach https://h/join/SECRET-TOKEN: timed out\nmaity-error {n}: network\n",
         "network"),
        ("maity: join: odd: x\nmaity-error {n}: -\n", None),
        # Only the last line, only in its exact form, and only with this call's own nonce.
        ("Traceback (most recent call last):\n", None),
        ("Traceback (most recent call last):\nValueError: cannot reach https://h/join/join: "
         "dummysecret:\n", None),
        ("maity: join: forbidden: refused\n  reason: dummysecret\n", None),
        ("maity-error {n}: instance_quota\nTraceback (most recent call last):\n", None),
        ("maity: join: code_invalid: wrong\n", None),
        ("maity-error {n}: Not A Code\n", None),
        ("maity-error {n}: " + "a" * 65 + "\n", None),
        # 4hch: a message that ends in a forged marker, with a null or invalid code
        ("maity: join: error: x\nmaity-error: dummysecret\n", None),
        (f"maity: join: error: x\nmaity-error {FORGED}: dummysecret\n", None),
        ("maity: join: error: x\nmaity-error {n}: dummysecret\nmaity-error {n}: -\n", None),
    ],
)  # fmt: skip
def test_run_join_reports_the_hubs_code_from_the_error_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, detail: str | None
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonce = kwargs["env"]["MAITY_ERROR_LINE"]
        return subprocess.CompletedProcess(command, 1, "", stderr.replace("{n}", nonce))

    monkeypatch.setattr("maity_runner.join.subprocess.run", fake_run)
    place = workspace.Workspace(tmp_path / "c", "maity", "c")
    assert join.run_join(place, "https://h/join/SECRET-TOKEN", "CODE-1234", tmp_path) == (
        False, detail
    )  # fmt: skip


def test_run_join_against_a_hub(tmp_path: Path, fake: Any) -> None:
    import fakehub

    clone = tmp_path / "clone"
    (clone / ".git").mkdir(parents=True)
    place = workspace.Workspace(clone, "maity", "clone")
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    assert join.run_join(place, url, fakehub.CODE, tmp_path) == (True, None)
    assert place.credential.read_text() == fakehub.CREDENTIAL
    assert state.load_state(place.credential.parent)["member_id"] == "agt-b"
    exchange = [s for s in fake.seen if s.method == "POST"][0]
    assert exchange.json()["client"].startswith("maity-runner/")


def test_capacity(world: Any) -> None:
    sup, backend, reports, _, _ = world
    sup.cfg = replace(sup.cfg, limits=replace(sup.cfg.limits, max_agents=1))
    recorded(sup.cfg, 3)
    recorded(sup.cfg, 4)
    sup.update([placement(3), placement(4)])
    settle(sup)
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert sup.records["plc-0004"].state == "pending"
    assert sup.records["plc-0004"].reason == "capacity"


# --- adopt and orphan ------------------------------------------------------------------------


def test_after_a_runner_restart_a_live_session_is_adopted(world: Any) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.update([placement()])
    sup.tick()
    assert states(reports) == [("running", "adopted", None)]
    assert backend.started == []


def test_a_session_whose_placement_is_gone_ends_after_the_grace(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    orphan = tmux.Session("maity_maity_agent-9", False, None, 77, "plc-0009", 2)
    backend.live[orphan.name] = orphan
    sup.tick()
    assert backend.terminated == []  # nothing known yet: never touched before the first read
    sup.update([])
    sup.tick()
    clock.now += sup.cfg.limits.stop_grace_max
    sup.tick()
    assert backend.terminated == [orphan.name]
    clock.now += supervisor.KILL_AFTER
    sup.tick()
    assert orphan.name in backend.killed and reports.sent == []
    assert any("orphaned" in line for line in logs)


def test_unlabelled_sessions_are_never_touched(world: Any) -> None:
    sup, backend, _, clock, _ = world
    backend.live["maity_other"] = tmux.Session("maity_other", False, None, 5, None, None)
    sup.update([])
    clock.now += 10_000
    sup.tick()
    sup.tick()
    assert backend.terminated == [] and backend.killed == []


# --- reports and persistence -----------------------------------------------------------------


def test_a_report_the_hub_did_not_take_is_sent_again(world: Any) -> None:
    sup, _, reports, _, _ = world
    reports.fail = [hub.HubError("down", status=None)]
    sup.update([placement(desired="stopped")])
    sup.tick()
    assert reports.sent == []
    sup.tick()
    assert [b["seq"] for _, b in reports.sent] == [1]


def test_a_stale_generation_drops_the_report(world: Any) -> None:
    sup, _, reports, _, _ = world
    reports.fail = [hub.HubError("stale", code="stale_generation", status=409)]
    sup.update([placement(desired="stopped")])
    sup.tick()
    sup.tick()
    sup.tick()
    assert reports.sent == []  # settled: not resent with a new seq every tick
    sup.update([placement(desired="stopped", generation=2)])
    sup.tick()
    assert [b["seq"] for _, b in reports.sent] == [2]


def _invalid(fields: dict[str, str]) -> hub.HubError:
    """The hub's `400 invalid` for a report that does not validate (`_check_codes`)."""
    err = hub.HubError("invalid", code="invalid", status=400)
    err.details = {"fields": fields}
    return err


def _refused_start(sup: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `failed` / `harness_refused` / `codex_host_too_old` record: a report with a detail."""
    recorded(sup.cfg)
    sup.targets["local"].sandbox["codex"] = True

    def too_old(*a: Any, **k: Any) -> None:
        raise scratchop.Unsupported("host maity too old for codex placements: invalid choice")

    monkeypatch.setattr(scratch, "write_codex_home", too_old)
    sup.update([placement(harness="codex")])
    settle(sup)
    assert sup.records["plc-0003"].detail == "codex_host_too_old"


class Refusing(Reports):
    """A hub that refuses every report with `detail` set as `invalid` for the detail alone, the
    way a hub older than a detail code answers (§15.8); one with `detail: null` it takes."""

    def __init__(self) -> None:
        super().__init__()
        self.refused: list[dict[str, Any]] = []

    def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if body is not None and body.get("detail") is not None and not self.fail:
            self.refused.append(body)
            raise _invalid({"detail": "unknown"})
        return super().call(method, path, body, **kwargs)


def test_a_report_refused_for_its_detail_is_sent_once_without_it(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hub that does not know the detail refuses the report as `invalid` with
    `details.fields == {"detail": ...}`. The runner sends it once more with `detail: null` and
    the same `seq`, never the refused body again, and not on every tick."""
    sup, _, _, _, logs = world
    hub_ = Refusing()
    sup.client = hub_
    _refused_start(sup, monkeypatch)
    for _ in range(5):
        sup.tick()
    failed = [b for b in hub_.refused if b["state"] == "failed"]
    taken = [b for _, b in hub_.sent if b["state"] == "failed"]
    assert len(failed) == 1 and failed[0]["detail"] == "codex_host_too_old"
    assert len(taken) == 1  # sent once more, then settled: not on every tick
    assert taken[0] == {**failed[0], "detail": None}  # the same report, the same seq
    assert sup.records["plc-0003"].pending is None
    assert any("refused for its detail" in line for line in logs)


def test_a_detail_refusal_met_by_an_outage_is_resent_without_the_detail(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report without the detail stands in for the refused one: an outage on its way is
    sent again on the next tick, still without the detail and with the same seq."""
    sup, _, _, _, _ = world
    hub_ = Refusing()
    sup.client = hub_
    real = hub_.call
    down = {"once": False}

    def call(method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if body is not None and body.get("state") == "failed" and body.get("detail") is None:
            if not down["once"]:
                down["once"] = True
                raise hub.HubError("down", status=503)
        return real(method, path, body, **kwargs)

    hub_.call = call  # type: ignore[method-assign]
    _refused_start(sup, monkeypatch)
    sup.tick()
    sup.tick()
    failed = [b for b in hub_.refused if b["state"] == "failed"]
    taken = [b for _, b in hub_.sent if b["state"] == "failed"]
    assert down["once"] and len(failed) == 1
    assert taken == [{**failed[0], "detail": None}]


def _waits_for_its_login(sup: Any) -> None:
    """A tool the runner installed and that waits for its owner's login, as the keeper leaves
    it in the probes it shares with the start gate (`Keeper.refresh`; test_runner_keeper's
    `test_a_tool_without_a_login_is_not_offered`): its path and version, reason `login_needed`."""
    sup.probes["codex"] = capabilities.Probe("/srv/tools/codex/codex", "1.0.0", "login_needed")
    sup.update([placement(harness="codex")])


def test_a_tool_waiting_for_its_login_is_reported_as_harness_missing_with_login_needed(
    world: Any,
) -> None:
    """The start gate hands the probe's reason on as the report's detail, and for a tool that
    waits for its login that reason is `login_needed`: the code of the capacity report
    (`harnesses[].reason`, §15.3) and a detail of `harness_missing` in §15.7's table. Nothing
    between the gate and the POST maps or drops it, and the hub's rule takes the pair."""
    sup, _, reports, _, _ = world
    _waits_for_its_login(sup)
    assert sup._refusal(placement(harness="codex"), sup.targets["local"]) == (
        "harness_missing", "login_needed",
    )  # fmt: skip
    sup.tick()
    assert states(reports) == [("failed", "harness_missing", "login_needed")]
    ok = _hub_detail_rule()
    if ok is not None:  # the hub's real closed list, where its package can be imported
        assert ok("harness_missing", "login_needed")
        assert not ok("harness_refused", "login_needed")  # with `harness_missing` only


def test_a_hub_from_before_login_needed_stores_the_report_without_the_detail(
    world: Any,
) -> None:
    """A hub from before `login_needed` was a detail of `harness_missing` answers `invalid`
    for the detail alone, and the runner sends the report once more with `detail: null` and
    the same `seq` (`_send`). So the placement does not stall and nothing is retried every
    tick; each such start costs a refused call and a log line, and that hub stores `failed` /
    `harness_missing` with no detail, which its owner reads as a harness that is not
    installed. The hub here is a fake that refuses every detail, not the hub's rule."""
    sup, _, _, _, logs = world
    hub_ = Refusing()
    sup.client = hub_
    _waits_for_its_login(sup)
    for _ in range(5):
        sup.tick()
    assert [(b["reason"], b["detail"]) for b in hub_.refused] == [
        ("harness_missing", "login_needed")
    ]
    assert hub_.sent == [("plc-0003", {**hub_.refused[0], "detail": None})]  # once, the same seq
    assert sup.records["plc-0003"].pending is None
    assert sum("refused for its detail 'login_needed'" in line for line in logs) == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"reason": "unknown"},
        {"detail": "unknown", "retry_at": "too_far"},
        {},
    ],
)
def test_any_other_invalid_report_is_dropped_not_resent_every_tick(
    world: Any, fields: dict[str, str]
) -> None:
    """A refusal that names more than the detail (or not the detail) cannot be cured by leaving
    the detail out: the runner logs it once and drops it; the next change reports afresh."""
    sup, _, reports, _, logs = world
    reports.fail = [_invalid(fields)]
    sup.update([placement(desired="stopped")])
    for _ in range(4):
        sup.tick()
    assert reports.sent == []  # dropped: neither the same body nor a stripped one again
    assert sum("refused as invalid" in line for line in logs) == 1
    sup.update([placement(desired="stopped", generation=2)])
    sup.tick()
    assert [b["seq"] for _, b in reports.sent] == [2]  # the next change, afresh


def test_a_detail_refusal_of_a_report_without_a_detail_is_dropped(world: Any) -> None:
    """`fields == {"detail": ...}` on a body whose detail is already null has nothing left to
    take out: dropped like any other invalid, not resent."""
    sup, _, reports, _, _ = world
    reports.fail = [_invalid({"detail": "unknown"})]
    sup.update([placement(desired="stopped")])
    for _ in range(3):
        sup.tick()
    assert reports.sent == []


@pytest.mark.parametrize(
    "failure",
    [
        hub.HubError("down", status=None),
        hub.HubError("busy", code="rate_limited", status=429),
        hub.HubError("broken", code="internal", status=500),
        hub.HubError("maintenance", code="maintenance", status=503),
    ],
)
def test_a_failure_that_refuses_no_body_is_still_sent_again(
    world: Any, failure: hub.HubError
) -> None:
    sup, _, reports, _, _ = world
    reports.fail = [failure, failure]
    sup.update([placement(desired="stopped")])
    sup.tick()
    sup.tick()
    assert reports.sent == []
    sup.tick()
    assert [b["seq"] for _, b in reports.sent] == [1]  # the same report, sent again


class Crash(BaseException):
    """The service exits here: nothing after it in the tick runs, the end-of-tick save
    included."""


def _restarted(sup: Any, backend: Any, client: Any) -> Any:
    """A new supervisor over the old one's state directory, the way the service comes back."""
    again = supervisor.Supervisor(
        sup.cfg, backend, client, sup.log, sup.probes, now=sup.now, rand=lambda: 0.5
    )
    again.load()
    again.targets["local"].sandbox["codex"] = sup.targets["local"].sandbox.get("codex", False)
    return again


def _crash_after_the_report(sup: Any, monkeypatch: pytest.MonkeyPatch, when: Any) -> None:
    """Exit right after the tick's reports went out, before its end-of-tick save."""
    real = sup._advertise

    def advertise(*a: Any, **k: Any) -> None:
        if when():
            raise Crash
        real(*a, **k)

    monkeypatch.setattr(sup, "_advertise", advertise)


def _codex_too_old(sup: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    recorded(sup.cfg)
    sup.targets["local"].sandbox["codex"] = True

    def too_old(*a: Any, **k: Any) -> None:
        raise scratchop.Unsupported("host maity too old for codex placements: invalid choice")

    monkeypatch.setattr(scratch, "write_codex_home", too_old)


def test_a_restart_between_a_detail_refusal_and_its_resend_never_resends_the_detail(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report without the detail is on disk before it is sent: a service that exits after
    the refusal, before the stripped report went out, sends the stripped one after its
    restart, with the same seq, never the refused body again (§15.8)."""
    sup, backend, _, _, _ = world
    hub_ = Refusing()
    real = hub_.call

    def call(method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if body is not None and body.get("state") == "failed" and body.get("detail") is None:
            raise Crash  # the refusal came back; the service exits before the resend lands
        return real(method, path, body, **kwargs)

    hub_.call = call  # type: ignore[method-assign]
    sup.client = hub_
    _codex_too_old(sup, monkeypatch)
    sup.update([placement(harness="codex")])
    with pytest.raises(Crash):
        settle(sup)
    (refused,) = [b for b in hub_.refused if b["state"] == "failed"]
    assert refused["detail"] == "codex_host_too_old"

    after = Refusing()
    again = _restarted(sup, backend, after)
    again.update([placement(harness="codex")])
    for _ in range(3):
        again.tick()
    assert [b for b in after.refused if b["state"] == "failed"] == []  # never the detail again
    assert [b for _, b in after.sent if b["state"] == "failed"] == [{**refused, "detail": None}]


def test_a_restart_after_the_stripped_report_was_taken_never_resends_the_detail(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hub took the report without its detail, and the service exits before the
    end-of-tick save: after its restart it never sends the refused body with the detail."""
    sup, backend, _, _, _ = world
    hub_ = Refusing()
    sup.client = hub_
    _codex_too_old(sup, monkeypatch)
    _crash_after_the_report(
        sup, monkeypatch, lambda: any(b["state"] == "failed" for _, b in hub_.sent)
    )
    sup.update([placement(harness="codex")])
    with pytest.raises(Crash):
        settle(sup)
    (refused,) = [b for b in hub_.refused if b["state"] == "failed"]
    assert [b for _, b in hub_.sent if b["state"] == "failed"] == [{**refused, "detail": None}]

    after = Refusing()
    again = _restarted(sup, backend, after)
    again.update([placement(harness="codex")])
    for _ in range(3):
        again.tick()
    assert [b for b in after.refused if b["state"] == "failed"] == []  # never the detail again
    # At most the taken report once more, the same seq: what any report taken before an
    # unsaved exit gets.
    assert all(b == {**refused, "detail": None} for _, b in after.sent if b["state"] == "failed")


def test_a_restart_after_an_invalid_report_was_dropped_does_not_send_it_again(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drop is on disk at once: a service that exits after it, before the end-of-tick
    save, does not send the dropped report again after its restart."""
    sup, backend, reports, _, logs = world
    reports.fail = [_invalid({"reason": "unknown"})]
    _crash_after_the_report(sup, monkeypatch, lambda: not reports.fail)
    sup.update([placement(desired="stopped")])
    with pytest.raises(Crash):
        sup.tick()
    assert sum("refused as invalid" in line for line in logs) == 1

    after = Reports()
    again = _restarted(sup, backend, after)
    again.update([placement(desired="stopped")])
    for _ in range(3):
        again.tick()
    assert after.sent == []  # dropped stays dropped
    again.update([placement(desired="stopped", generation=2)])
    again.tick()
    assert [b["seq"] for _, b in after.sent] == [2]  # the next change, afresh


def test_records_survive_a_restart(world: Any) -> None:
    sup, backend, _, _, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    again = supervisor.Supervisor(sup.cfg, backend, None, print, sup.probes)
    again.load()
    assert again.records["plc-0003"].seq == sup.records["plc-0003"].seq
    assert again.actual() == [
        {"placement_id": "plc-0003", "generation": 1, "state": "starting", "target": "local"}
    ]


# --- the running count the hub shows (tsk-yfc9n6kmvs52) --------------------------------------


class FakeHub:
    """Keeps a runner's ``running`` the way the real hub does: the last of a ``hello`` or a
    ``PATCH /runner`` wins, since both store the whole capabilities. It records what each spoke
    carried. Optionally it holds a ``PATCH`` of a chosen total in flight on an event (so a test
    can land a reconnect during it) and stops serve's event poll (so ``Service.run`` runs one
    connect cycle and returns)."""

    def __init__(self, gate_total: int | None = None, stop_events: bool = False) -> None:
        self.running: int | None = None
        self.hello_running: list[int] = []
        self.patched: list[int] = []
        self.gate_total = gate_total
        self.patch_started = threading.Event()
        self.patch_release = threading.Event()
        self.stop_events = stop_events

    def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        if path == "/runner/hello":
            self.running = body["capabilities"]["running"]
            self.hello_running.append(self.running)
            return {"runner": {"id": "rnr-1", "name": "home", "session_id": "s"},
                    "cursor": 0, "placements": []}  # fmt: skip
        if path == "/runner/events" and self.stop_events:
            raise serve.Stop
        if method == "PATCH" and path == "/runner":
            total = body["capabilities"]["running"]
            if self.gate_total is not None and total == self.gate_total:
                self.patch_started.set()
                self.patch_release.wait(5)
            self.running = total
            self.patched.append(total)
        return {}


def connected(
    world: Any, fake: FakeHub | None = None
) -> tuple[Any, Any, Any, FakeHub, serve.Service]:
    """A supervisor and a real ``serve.Service`` over one ``FakeHub``, as serve wires them: the
    service holds the same capabilities dict the supervisor does, and both call the same hub."""
    sup, backend, _, clock, _ = world
    sup.capabilities = capabilities.build(sup.cfg, sup.probes)  # running = 0, as serve builds it
    fake = fake or FakeHub()
    sup.client = cast(Any, fake)
    svc = serve.Service(
        sup.cfg, cast(Any, fake), sup.capabilities,
        reconcile=lambda _p, read_at=None: None, actual=sup.actual, supervisor=sup,
        sleep=lambda _s: None, monotonic=clock, rand=lambda: 0.5,
    )  # fmt: skip
    return sup, backend, clock, fake, svc


def adopt(sup: supervisor.Supervisor, backend: Any, *ns: int) -> None:
    """Record a clone and a live, labelled session per agent, and desire them all running."""
    for n in ns:
        recorded(sup.cfg, n)
        backend.live[f"maity_maity_agent-{n}"] = tmux.Session(
            f"maity_maity_agent-{n}", False, None, 90 + n, f"plc-000{n}", 1
        )
    sup.update([placement(n) for n in ns])


def test_a_reconnect_keeps_the_hub_count_while_placements_run(world: Any) -> None:
    """tsk-yfc9n6kmvs52: a reconnect's ``hello`` must carry the live running count, not the 0 the
    capabilities were built with, or the hub reads 0/N while the placements keep running.

    Counter-check: with the fix reverted, ``hello`` re-sends ``running: 0`` and the throttled tick
    cannot correct it, so both asserts below fail (red)."""
    sup, backend, clock, fake, svc = connected(world)
    adopt(sup, backend, 3, 4)
    sup.tick()
    assert fake.running == 2  # the supervisor advertised the true count

    # A dropped connection: serve says `hello` again (same process, agents untouched).
    svc.hello()
    assert fake.hello_running[-1] == 2  # the reconnect carried the live count, not a stale 0

    # Still two placements, still inside the advertise throttle: the hub stays at 2.
    clock.now += 1
    sup.tick()
    assert fake.running == 2


def test_hello_around_an_advertise_never_sends_a_stale_count(world: Any) -> None:
    """The capabilities dict is shared between serve's hello thread and the supervisor's tick
    thread. A hello taken around an advertise must carry a whole, current count -- never the 0 the
    dict was built with, never a torn value. Exercises the lock that coordinates the two.

    Counter-check: with the fix reverted, every hello sends the build-time 0, so the final assert
    (all counts in {2, 3}) fails (red)."""
    sup, backend, clock, fake, svc = connected(world)
    sup.advertised_counts, sup.advertised_at = {}, 0.0
    sup._advertise({"local": 2}, clock(), force=True)  # a count is advertised before any hello

    stop = threading.Event()

    def toggle() -> None:
        n = 2
        while not stop.is_set():
            sup._advertise({"local": n}, clock(), force=True)
            n = 5 - n  # 2 <-> 3

    worker = threading.Thread(target=toggle)
    worker.start()
    try:
        for _ in range(150):
            svc.hello()
    finally:
        stop.set()
        worker.join(5)

    assert fake.hello_running, "hello ran"
    assert all(v in (2, 3) for v in fake.hello_running), sorted(set(fake.hello_running))


def test_a_reconnect_with_a_changing_count_ends_at_the_new_count(world: Any) -> None:
    """A placement ends between the reconnect and the next tick. The hub must end at the new
    count -- not 0, not the old count -- even within the advertise throttle, where only the
    reconnect's pending invalidation lets the next tick re-PATCH."""
    sup, backend, clock, fake, svc = connected(world)
    adopt(sup, backend, 3, 4)
    sup.tick()
    assert fake.running == 2

    # One agent exits (its session is gone) and the hub now desires only one; a reconnect lands
    # before the next tick.
    backend.live.pop("maity_maity_agent-4", None)
    sup.update([placement(3)])
    svc.hello()
    signal = getattr(svc.supervisor, "reconnected", None)
    if signal is not None:  # the serve run loop signals the supervisor after each hello
        signal()

    clock.now += 1  # still inside the advertise throttle
    sup.tick()
    assert fake.running == 1, fake.running


def test_a_reconnect_with_a_zero_count_reaches_the_hub(world: Any) -> None:
    """P2.1: a reconnect's invalidation must send even when the live count is 0. One placement,
    then its session and the placement are gone; the hub must be told 0, not left at 1.

    Counter-check (red on 9ca66dba): ``reconnected`` emptied the cache, and ``_advertise`` drops
    zero entries, so ``counts == advertised_counts == {}`` read as unchanged and nothing was sent
    -- the hub stayed at 1. Mutant killed: ``reconnected`` made a no-op, or the dirty bypass
    dropped from ``_advertise``."""
    sup, backend, clock, fake, svc = connected(world)
    adopt(sup, backend, 3)
    sup.tick()
    assert fake.running == 1

    backend.live.pop("maity_maity_agent-3", None)
    sup.update([])  # the placement is gone; the live count is now 0
    svc.hello()  # the reconnect's hello carries the last known count
    sup.reconnected()

    clock.now += 1  # inside the advertise throttle
    sup.tick()
    assert fake.running == 0, fake.running


def test_an_inflight_advertise_does_not_swallow_a_reconnect(world: Any) -> None:
    """P2.2: a reconnect that arrives while a PATCH is in flight must not be committed over. The
    stale (older) PATCH(2) must not write its counts into the committed advertisement; the next
    tick re-sends. The invalidation itself survives because the committed generation is the one
    captured at send-start (older than the reconnect), leaving ``dirty`` true -- the generation
    guard's job is to keep the stale PATCH's counts out of ``advertised_counts`` / the
    capabilities write-back.

    Counter-check (red on 9ca66dba): the in-flight PATCH's write-back committed unconditionally, so
    both the re-send and the running count go wrong. Mutant killed: drop the guard
    ``if self.invalidation_gen != gen: return`` -> the stale PATCH(2) commits a total of 2 in
    ``advertised_counts`` and the assert below fails."""
    sup, backend, clock, fake, svc = connected(world, FakeHub(gate_total=2))
    adopt(sup, backend, 3)
    sup.tick()  # PATCH(1), committed
    assert fake.patched == [1]

    backend.live["maity_maity_agent-4"] = tmux.Session(
        "maity_maity_agent-4", False, None, 94, "plc-0004", 1
    )
    sup.update([placement(3), placement(4)])
    clock.now += supervisor.ADVERTISE_EVERY + 1  # past the throttle, so the changed count sends

    # A tick on a worker thread starts PATCH(2), which the hub holds in flight.
    worker = threading.Thread(target=sup.tick)
    worker.start()
    assert fake.patch_started.wait(5), "PATCH(2) started"

    sup.reconnected()  # the reconnect's invalidation arrives during the in-flight PATCH
    fake.patch_release.set()
    worker.join(5)

    # The raced PATCH(2) must not have committed its counts over the live state.
    assert sum(sup.advertised_counts.values()) == 1, sup.advertised_counts

    before = len(fake.patched)
    clock.now += 1  # inside the throttle: only the pending invalidation can make this send
    sup.tick()
    assert len(fake.patched) > before, "the next tick re-sent after the in-flight PATCH"
    assert fake.running == 2, fake.running


def test_the_run_loop_signals_the_reconnect(world: Any) -> None:
    """The reconnect invalidation must be driven by ``Service.run``, not only by a direct call,
    so a zero count reaches the hub after a real reconnect cycle (the P2.1 path through ``run``).

    Counter-check (red on 9ca66dba): the zero is suppressed and the hub stays at 1. Mutant killed:
    removing ``self.supervisor.reconnected()`` from ``Service.run`` -- then no invalidation is
    raised and the throttled zero tick is suppressed."""
    sup, backend, clock, fake, svc = connected(world, FakeHub(stop_events=True))
    adopt(sup, backend, 3)
    sup.tick()
    assert fake.running == 1

    backend.live.pop("maity_maity_agent-3", None)
    sup.update([])
    with pytest.raises(serve.Stop):
        svc.run()  # one connect cycle: hello, the run loop's reconnect signal, then Stop

    clock.now += 1  # inside the advertise throttle
    sup.tick()
    assert fake.running == 0, fake.running


def test_a_forced_cached_advertise_keeps_the_reconnect_pending(world: Any) -> None:
    """P3: a forced *cached* advertise (``advertise_now`` for a keeper publish, or a reachability
    change) must not consume a pending reconnect. It sends the cached count and refreshes the
    throttle, but leaves the invalidation pending so the next live tick still re-sends.

    Counter-check (red without the fix): the forced cached send advanced the advertised generation,
    clearing the invalidation; the throttled live tick was then suppressed and the hub stayed at
    the cached 1. Mutant: dropping the ``running is not None`` guard on ``self.advertised_gen``."""
    sup, backend, clock, fake, svc = connected(world)
    adopt(sup, backend, 3)
    sup.tick()  # PATCH(1), committed; cached count is 1
    assert fake.running == 1

    backend.live.pop("maity_maity_agent-3", None)
    sup.update([])  # the live count is now 0
    sup.reconnected()  # a reconnect is pending
    sup.advertise_now()  # a forced CACHED send (running is None) re-sends the cached 1
    assert fake.running == 1

    clock.now += 1  # inside the throttle: only the still-pending invalidation can make this send
    sup.tick()
    assert fake.running == 0, fake.running
    # The live resend cleared the pending reconnect: the next tick inside the throttle sends
    # nothing (review A1290 of #1950; mutant: the live send leaving `advertised_gen` as it was).
    sent = len(fake.patched)
    clock.now += 1
    sup.tick()
    assert len(fake.patched) == sent


# --- workspaces: clone, records, no git in an existing clone ---------------------------------


@pytest.fixture
def origin_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A local repository; cloning it needs the file transport, which the runner refuses."""
    monkeypatch.setattr(workspace, "PROTOCOLS", ("https", "ssh", "file"))
    monkeypatch.setattr(config, "repository_url_ok", lambda url: True)
    git = shutil.which("git")
    assert git is not None
    repo = tmp_path / "origin"
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    subprocess.run([git, "init", "-q", "-b", "main", str(repo)], check=True, env=env)
    subprocess.run(
        [git, "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e.invalid",
         "commit", "-q", "--allow-empty", "-m", "init"],
        check=True, env=env,
    )  # fmt: skip
    return repo


def _pathlib_as_on_314(monkeypatch: pytest.MonkeyPatch) -> None:
    """pathlib's predicates as Python 3.14+ answer them: False below a directory that cannot
    be searched, where 3.13 raised PermissionError (tsk-0tje3vzzedtx)."""
    for name in ("is_dir", "is_file", "exists", "is_symlink"):
        original = getattr(Path, name)

        def quiet(self: Path, *args: Any, _original: Any = original, **kwargs: Any) -> bool:
            try:
                return bool(_original(self, *args, **kwargs))
            except PermissionError:
                return False

        monkeypatch.setattr(Path, name, quiet)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any directory")
@pytest.mark.parametrize("kind", ["-e", "-f", "-d", "-L"])
def test_the_runners_own_exists_raises_where_it_cannot_look(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """`AsUser.exists` on the runner's own side: absent is False, a path below a directory it
    cannot search raises, as pathlib did up to 3.13, also where pathlib now keeps quiet. The
    gate in front of `workspace.owned` and `prepare`'s existing-clone branch read it
    (tsk-0tje3vzzedtx, A1945)."""
    _pathlib_as_on_314(monkeypatch)
    assert AsUser().exists(tmp_path / "none", kind) is False
    locked = tmp_path / "locked"
    (locked / "agent-3").mkdir(parents=True)
    locked.chmod(0)
    try:
        with pytest.raises(PermissionError):
            AsUser().exists(locked / "agent-3", kind)
    finally:
        locked.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any directory")
def test_prepare_does_not_take_a_clone_it_cannot_look_at_for_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clone below a project directory the runner cannot search is not missing: `prepare`
    stops there instead of cloning into it (which would fail only by accident), also where
    pathlib keeps quiet (tsk-0tje3vzzedtx, A1945)."""
    _pathlib_as_on_314(monkeypatch)
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git").mkdir(parents=True)

    def no_clone(*args: Any, **kwargs: Any) -> None:
        pytest.fail("prepare took the clone for missing and went on to make one")

    monkeypatch.setattr(AsUser, "mkdir", no_clone)  # the first step of a new clone
    place.path.parent.chmod(0)
    try:
        with pytest.raises(PermissionError):
            workspace.prepare(cfg, place, "https://github.com/x/y", "agt-3", "plc-0003")
    finally:
        place.path.parent.chmod(0o700)


def test_prepare_clones_and_records(tmp_path: Path, origin_repo: Path) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    workspace.prepare(cfg, place, str(origin_repo), "agt-3", "plc-0003")
    assert workspace.origin(place.path) == str(origin_repo)
    assert workspace.records(cfg.state_dir)[str(place.path)]["agent"] == "agt-3"
    with pytest.raises(workspace.Refused) as other:
        workspace.prepare(cfg, place, str(origin_repo), "agt-4", "plc-0004")
    assert other.value.detail == "other_agent"
    with pytest.raises(workspace.Refused) as moved:
        workspace.prepare(cfg, place, "https://github.com/x/y", "agt-3", "plc-0003")
    assert moved.value.detail == "origin_mismatch"


def test_a_clone_over_a_transport_the_runner_does_not_use_is_refused(
    tmp_path: Path, origin_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace, "PROTOCOLS", ("https", "ssh"))
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    with pytest.raises(workspace.Refused) as failed:
        workspace.prepare(cfg, place, origin_repo.as_uri(), "agt-3", "plc-0003")
    assert failed.value.reason == "clone_failed"
    assert not place.path.exists()


def test_a_failed_clone(tmp_path: Path, origin_repo: Path) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    with pytest.raises(workspace.Refused) as failed:
        workspace.prepare(cfg, place, str(tmp_path / "missing"), "agt-3", "plc-0003")
    assert failed.value.reason == "clone_failed" and failed.value.exit_code
    # git's own last line, for the runner's log; the report keeps the codes.
    assert failed.value.why and "missing" in failed.value.why


def test_a_clone_without_git_says_why(
    tmp_path: Path, origin_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    monkeypatch.setattr(proc, "program", lambda name: None)
    with pytest.raises(workspace.Refused) as failed:
        workspace.prepare(cfg, place, str(origin_repo), "agt-3", "plc-0003")
    assert failed.value.reason == "clone_failed" and failed.value.exit_code is None
    assert failed.value.why == "git is not installed"


@pytest.mark.parametrize("source", ["stderr", "tool_error"])
@pytest.mark.parametrize(
    "url", ["https://user@mail:SECRET@host/o/r", "https://user:prefix@SECRET@host/o/r"]
)
def test_a_secret_in_what_the_clone_said_never_reaches_why(
    tmp_path: Path, origin_repo: Path, monkeypatch: pytest.MonkeyPatch, source: str, url: str
) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if source == "tool_error":
            raise proc.ToolError(f"cannot reach {url}")
        return subprocess.CompletedProcess(command, 128, "", f"fatal: {url} not found\n")

    monkeypatch.setattr(proc, "run", run)
    with pytest.raises(workspace.Refused) as failed:
        workspace.prepare(cfg, place, str(origin_repo), "agt-3", "plc-0003")
    why = failed.value.why or ""
    assert "SECRET" not in why and "https://host/o/r" in why


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("", None),
        ("Cloning...\nfatal: could not read Username\n\n", "fatal: could not read Username"),
        ("fatal: https://bob:s3cret@host/x/y not found", "fatal: https://host/x/y not found"),
        # Up to the last @: a password may hold one, as may a user name.
        ("fatal: https://user@mail:SECRET@host/o/r", "fatal: https://host/o/r"),
        ("fatal: https://user:prefix@SECRET@host/o/r", "fatal: https://host/o/r"),
        ("a\x1b[31mb", "a?[31mb"),
        ("x" * 400, "x" * 300),
    ],
)
def test_what_a_tool_said_is_one_masked_printable_line(text: str, line: str | None) -> None:
    assert workspace.said(text) == line


def test_hooks_and_fsmonitor_planted_in_a_clone_never_run(
    tmp_path: Path, origin_repo: Path
) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    workspace.prepare(cfg, place, str(origin_repo), "agt-3", "plc-0003")
    marker = tmp_path / "ran"
    hook = place.path / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    with (place.path / ".git" / "config").open("a") as fh:
        fh.write(f"[core]\n\tfsmonitor = touch {marker}\n\tpager = touch {marker}\n")
    with pytest.raises(workspace.Refused) as refused:  # read, never run, and then refused
        workspace.prepare(cfg, place, str(origin_repo), "agt-3", "plc-0005")
    assert refused.value.detail == "not_a_plain_clone"
    workspace.stale_index_lock(place.path)
    assert not marker.exists()


@pytest.mark.parametrize(("project", "clone"), [("../x", "a"), ("maity", ".."), ("Maity", "a")])
def test_workspace_paths_come_from_tokens_only(tmp_path: Path, project: str, clone: str) -> None:
    with pytest.raises(workspace.Refused):
        workspace.locate(tmp_path, project, clone)


# --- what the supervisor reads from a clone --------------------------------------------------

SPARSE = 100 * 1024**3  # 100 GiB, of which nothing is on the disk
UNSAFE = ("fifo", "endless", "sparse")


def plant(path: Path, kind: str) -> None:
    """Put at `path` what an agent could leave as a file the runner reads: a FIFO nobody
    writes, a link to an endless device, or a huge sparse file."""
    path.unlink(missing_ok=True)
    if kind == "fifo":
        os.mkfifo(path)
    elif kind == "endless":
        path.symlink_to("/dev/zero")
    else:
        with path.open("wb") as fh:
            fh.truncate(SPARSE)


def within(seconds: float, call: Any, *args: Any) -> Any:
    """`call(*args)` in a thread, failing the test when it has not returned in `seconds`:
    a read that blocks or never ends shows as a failure, not as a hung run."""
    import threading

    found: list[Any] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            found.append(call(*args))
        except BaseException as exc:  # noqa: BLE001 - raised again in the test's thread
            failed.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"{getattr(call, '__name__', call)} did not return"
    if failed:
        raise failed[0]
    return found[0] if found else None


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX: FIFOs and the runner")
@pytest.mark.parametrize("kind", UNSAFE)
def test_a_clones_git_config_is_read_safely_and_bounded(tmp_path: Path, kind: str) -> None:
    """Read as a regular file only, never through a link, never waiting on a FIFO, never
    more than clonecheck.CONFIG_MAX: whatever stands there, `origin` answers at once."""
    (tmp_path / ".git").mkdir()
    plant(tmp_path / ".git" / "config", kind)
    assert within(10, workspace.origin, tmp_path) is None
    with pytest.raises(OSError):
        within(10, lambda: RUNNER.read_whole(tmp_path / ".git" / "config", 1024, under=tmp_path))

    # What `gc` and maity under the runner read with: a plain file up to the limit only.
    def local() -> bytes:
        return clonecheck.LOCAL.read(tmp_path / ".git" / "config", limit=1024, under=tmp_path)

    if kind == "sparse":
        assert within(10, local) == b"\0" * 1024
    else:
        with pytest.raises(OSError):
            within(10, local)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX: FIFOs and the runner")
@pytest.mark.parametrize("kind", UNSAFE)
def test_a_planted_git_config_never_holds_the_supervisor(world: Any, kind: str) -> None:
    """The tick reads nothing in a clone under its lock; the start task reads the clone
    after the clone checks and refuses it. The supervisor goes on serving every agent."""
    sup, backend, _, _, logs = world
    place = recorded(sup.cfg)
    plant(place.path / ".git" / "config", kind)
    sup.update([placement(), placement(4)])
    within(10, sup.tick)
    for task in list(sup.tasks.values()):
        task.join(10)
        assert not task.is_alive(), "the start task did not end"
    within(10, sup.update, [placement()])  # the lock is free: the hub's changes get in
    within(10, sup.tick)
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail) == (
        "failed", "workspace_in_use", "not_a_plain_clone"
    )  # fmt: skip
    assert backend.started == []


def test_inspecting_an_existing_clone_happens_in_the_start_task(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the supervisor's lock only the runner's record is read; the clone's `.git`
    is read by the start task, after the clone checks, with the lock free."""
    import threading

    sup, backend, _, _, _ = world
    recorded(sup.cfg)
    seen: list[tuple[str, str]] = []
    checks, reads = clonecheck.inspection_finding, workspace.origin

    def checked(path: Path, files: Any = clonecheck.LOCAL) -> clonecheck.Finding | None:
        seen.append(("check", threading.current_thread().name))
        return checks(path, files)

    def read(path: Path, as_user: Any = RUNNER) -> str | None:
        seen.append(("origin", threading.current_thread().name))
        return reads(path, as_user)

    monkeypatch.setattr(clonecheck, "inspection_finding", checked)
    monkeypatch.setattr(workspace, "origin", read)
    sup.update([placement()])
    sup.tick()
    for task in list(sup.tasks.values()):
        task.join(5)
    # Read once each, by the start task, the clone check first; the tick read nothing.
    assert seen == [("check", "maity-start-plc-0003"), ("origin", "maity-start-plc-0003")]
    assert [name for name, _, _ in backend.started] == ["maity_maity_agent-3"]


# --- tmux commands ---------------------------------------------------------------------------


def test_tmux_starts_the_server_under_a_clean_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/0/agent.sock")
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    backend = tmux.Tmux(tmp_path / "s.sock", tmp_path / "tmux.conf", "/home/agent",
                        "/usr/bin:/bin", tmp_path / "logs", run=run)  # fmt: skip
    backend.start("maity_maity_agent-3", tmp_path, ["stub", "--x"], {"MAITY_PLACEMENT": "p"},
                  "plc-0003", 4)  # fmt: skip
    new = calls[0]
    assert new[:2] == ["env", "-i"] and "SSH_AUTH_SOCK" not in " ".join(new)
    assert new[new.index("tmux") : new.index("tmux") + 3] == [
        "tmux",
        "-S",
        str(tmp_path / "s.sock"),
    ]
    assert new[-3:] == ["--", "stub", "--x"] and "MAITY_PLACEMENT=p" in new
    assert ["@maity_generation", "4"] == calls[2][-2:]
    assert 'update-environment ""' in (tmp_path / "tmux.conf").read_text()
    log = tmp_path / "logs" / "plc-0003.log"
    assert oct(log.stat().st_mode & 0o777) == "0o600"
    pipe = calls[3]  # the pane's output goes through logcap, held to limits.log_keep_bytes
    assert pipe[3:7] == ["pipe-pane", "-o", "-t", "=maity_maity_agent-3:"]
    assert calls[1][3:5] == ["set-option", "-t"] and calls[1][5] == "=maity_maity_agent-3:"
    assert pipe[-1].endswith(f"-m maity.runner.logcap {log} {10 * 1024 * 1024}")


def test_every_session_gets_a_shell_not_the_accounts_nologin(tmp_path: Path) -> None:
    """tsk-fjq2k0sx1n3r: without SHELL in its environment tmux takes the account's passwd
    shell, nologin for the service account, as every pane's SHELL, and OpenCode's commands all
    failed with "This account is currently not available.". The server starts with SHELL, and
    the same call sets tmux's `default-shell` to it, which is what a pane's SHELL comes from."""
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    backend = tmux.Tmux(tmp_path / "s.sock", tmp_path / "tmux.conf", "/home/agent",
                        "/usr/bin:/bin", tmp_path / "logs", run=run)  # fmt: skip
    backend.start("maity_maity_agent-3", tmp_path, ["opencode"], {}, "plc-0003", 1)
    shell = tmux.BASH if os.access(tmux.BASH, os.X_OK) else tmux.SH
    new = calls[0]
    assert f"SHELL={shell}" in new[: new.index("tmux")]
    assert new[new.index("tmux") + 5 : new.index("new-session")] == [
        "set-option", "-g", "default-shell", shell, ";",
    ]  # fmt: skip
    assert "nologin" not in " ".join(new)


def _remote_side(probes: list[tuple[int, str]]) -> tuple[Any, Any, list[list[str]]]:
    """An agents' side that is not the runner's own user (sudo or ssh), whose shell probes
    answer `probes` in turn (exit code, stdout); every other command succeeds."""
    from maity_runner.asuser import AsUser as Direct

    asked: list[list[str]] = []
    answers = list(probes)

    class Remote(Direct):
        @property
        def direct(self) -> bool:
            return False

        @property
        def here(self) -> bool:
            return False

        def argv(self, argv: Sequence[str], env: dict[str, str] | None = None) -> list[str]:
            return list(argv)

        def exists(self, path: Path, kind: str = "-e") -> bool:
            return True

        def write(self, path: Path, text: str) -> Path:
            return path

        def mkdir(self, path: Path) -> None:
            return None

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        asked.append(list(argv))
        if tmux.SHELL_PROBE in argv:
            code, out = answers.pop(0)
            return subprocess.CompletedProcess(list(argv), code, out, "")
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    return Remote(), run, asked


@pytest.mark.parametrize(
    ("code", "out", "shell", "kept"),
    [
        (0, "shell\t/bin/bash\t/usr/bin/bash\n", "/bin/bash", True),
        (0, "shell\t/bin/sh\t/usr/bin/dash\n", "/bin/sh", True),
        (0, "none\n", "/bin/sh", True),
        (255, "", "/bin/sh", False),  # ssh's own failure: no answer
        (1, "", "/bin/sh", False),  # sudo refused: no answer either
    ],
)
def test_on_another_users_side_the_sessions_shell_is_looked_up_there(
    tmp_path: Path, code: int, out: str, shell: str, kept: bool
) -> None:
    """Over ssh, and through sudo in the agent_user layout, the shell is probed as the agents'
    user (A2352). An answer is kept; no answer gives `/bin/sh` for now and is asked again."""
    remote, run, asked = _remote_side([(code, out), (0, "shell\t/bin/bash\t/bin/bash\n")])
    backend = tmux.Tmux(tmp_path / "s.sock", tmp_path / "tmux.conf", "/home/agent",
                        "/usr/bin:/bin", tmp_path / "logs", run=run, as_user=remote)  # fmt: skip
    assert backend.session_shell() == shell
    assert asked == [["sh", "-c", tmux.SHELL_PROBE, "sh", "/bin/bash", "/bin/sh"]]
    assert backend.session_shell() == (shell if kept else "/bin/bash")
    assert len(asked) == (1 if kept else 2)


def test_one_start_gives_the_environment_and_default_shell_the_same_shell(
    tmp_path: Path,
) -> None:
    """A2352: a first probe that gets no answer and a second that does must not give the
    server's SHELL one value and `default-shell` another; the next start asks again."""
    remote, run, asked = _remote_side([(255, ""), (0, "shell\t/bin/bash\t/bin/bash\n")] * 2)
    backend = tmux.Tmux(tmp_path / "s.sock", tmp_path / "tmux.conf", "/home/agent",
                        "/usr/bin:/bin", tmp_path / "logs", run=run, as_user=remote)  # fmt: skip
    backend.start("maity_p_c", tmp_path, ["opencode"], {}, "plc-0003", 1)
    new = next(call for call in asked if "new-session" in call)
    default = new[new.index("default-shell") + 1]
    assert f"SHELL={default}" in new[: new.index("tmux")] and default == "/bin/sh"
    assert sum(tmux.SHELL_PROBE in call for call in asked) == 1
    backend.start("maity_p_d", tmp_path, ["opencode"], {}, "plc-0004", 1)
    new = [call for call in asked if "new-session" in call][-1]
    assert "SHELL=/bin/bash" in new and new[new.index("default-shell") + 1] == "/bin/bash"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_real_tmux_pane_gets_the_session_shell_on_a_server_started_without_it(
    tmp_path: Path,
) -> None:
    """A server an older runner started (here: with another SHELL, standing in for the
    account's nologin) still gives a session the runner starts now the runner's shell."""
    import tempfile
    import time

    # A socket path holds at most 107 bytes; pytest's tmp_path can be longer than that.
    socket = Path(tempfile.mkdtemp(prefix="t")) / "t.sock"
    other = tmux.SH if os.access(tmux.BASH, os.X_OK) else "/bin/false"
    backend = tmux.Tmux(socket, tmp_path / "tmux.conf", str(tmp_path), "/usr/bin:/bin",
                        tmp_path / "logs")  # fmt: skip
    seen = tmp_path / "shell"
    try:
        subprocess.run(
            ["env", "-i", f"HOME={tmp_path}", "PATH=/usr/bin:/bin", f"SHELL={other}",
             "tmux", "-S", str(socket), "-f", "/dev/null",
             "new-session", "-d", "-s", "older", "--", "sleep", "30"],
            check=True, timeout=15,
        )  # fmt: skip
        backend.start("maity_maity_agent-3", tmp_path,
                      ["sh", "-c", f'printf %s "$SHELL" > {seen}.tmp; mv {seen}.tmp {seen}; '
                       "sleep 30"], {}, "plc-0003", 1)  # fmt: skip
        deadline = time.monotonic() + 10
        while not seen.exists():
            assert time.monotonic() < deadline, "the pane did not run"
            time.sleep(0.05)
        assert seen.read_text() == backend.session_shell() != other
    finally:
        subprocess.run(["tmux", "-S", str(socket), "kill-server"], check=False)
        shutil.rmtree(socket.parent, ignore_errors=True)


@pytest.mark.parametrize("there", [False, True])
def test_on_an_ssh_host_the_pane_log_exists_before_logcap_starts(
    tmp_path: Path, there: bool
) -> None:
    """`maity runner logcap` takes only an existing runner file (commands.runner_own_file), so
    on an ssh host the log is made before pipe-pane, and one already there is kept."""
    from maity_runner.asuser import AsUser as Direct

    writes: list[tuple[Path, str]] = []

    class Remote(Direct):
        @property
        def direct(self) -> bool:
            return False

        def exists(self, path: Path, kind: str = "-e") -> bool:
            return there and kind == "-f"

        def write(self, path: Path, text: str) -> Path:
            writes.append((path, text))
            return path

        def mkdir(self, path: Path) -> None:
            return None

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    backend = tmux.Tmux(tmp_path / "s.sock", tmp_path / "tmux.conf", "/home/agent",
                        "/usr/bin:/bin", tmp_path / "logs", run=run, as_user=Remote())  # fmt: skip
    backend.start("maity_maity_agent-3", tmp_path, ["stub"], {}, "plc-0003", 1)
    log = tmp_path / "logs" / "plc-0003.log"
    assert ((log, "") in writes) is not there


def test_a_pane_log_is_held_to_its_limit_with_the_newest_output(tmp_path: Path) -> None:
    from maity.runner import logcap

    log = tmp_path / "plc-0003.log"
    log.write_bytes(b"o" * 900)  # from an earlier start of the placement
    read, write = os.pipe()
    chunks = [bytes([65 + n % 26]) * 300 for n in range(40)]
    with os.fdopen(write, "wb") as fh:
        for chunk in chunks:  # 12 000 bytes, a few at a time as a pane writes them
            fh.write(chunk)
            fh.flush()
    assert logcap.run(str(log), 1000, read) == 0
    os.close(read)
    kept = log.read_bytes()
    assert 0 < len(kept) <= 1000
    assert kept.endswith(chunks[-1])  # the newest output stays
    assert not (tmp_path / "plc-0003.log.cut").exists()


def _pane(log: Path, limit: int) -> tuple[int, Callable[[], int]]:
    """logcap writing `log` from a pipe in a thread: the pipe's write end, and a call that
    closes it and returns logcap's exit code."""
    import threading

    from maity.runner import logcap

    read, write = os.pipe()
    done: list[int] = []
    # A daemon: a failed test leaves it reading, and must not keep the test run from ending.
    thread = threading.Thread(
        target=lambda: done.append(logcap.run(str(log), limit, read)), daemon=True
    )
    thread.start()

    def end() -> int:
        os.close(write)
        thread.join(10)
        os.close(read)
        assert done, "logcap did not end"
        return done[0]

    return write, end


def _until(check: Callable[[], bool]) -> None:
    """Wait for logcap to have taken what was written: a condition, not a duration."""
    import time

    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline, "logcap did not take the write"
        time.sleep(0.005)


def test_a_pane_log_holds_its_limit_when_another_writer_appends(tmp_path: Path) -> None:
    """The log is on the agents' side: bytes another writer appends count at logcap's next
    write, from the file's real size, so the log stays within the limit."""
    log = tmp_path / "plc-0003.log"
    write, end = _pane(log, 100)
    os.write(write, b"a" * 10)
    _until(lambda: log.exists() and log.stat().st_size == 10)
    with log.open("ab") as other:  # another writer, between two of the pane's writes
        other.write(b"x" * 100)
    os.write(write, b"b" * 10)
    assert end() == 0
    kept = log.read_bytes()
    assert len(kept) <= 100 and kept.endswith(b"b" * 10)


def test_a_pane_log_appended_to_after_the_last_write_is_cut_when_the_pane_ends(
    tmp_path: Path,
) -> None:
    log = tmp_path / "plc-0003.log"
    write, end = _pane(log, 100)
    os.write(write, b"a" * 10)
    _until(lambda: log.exists() and log.stat().st_size == 10)
    with log.open("ab") as other:
        other.write(b"x" * 200)
    assert end() == 0
    assert len(log.read_bytes()) <= 100


def test_a_pane_log_put_back_by_another_file_is_the_one_written(tmp_path: Path) -> None:
    """A log renamed away and replaced is opened anew: the pane's output goes to the file at
    the log's path, held to the limit, never on into the file moved away."""
    log = tmp_path / "plc-0003.log"
    write, end = _pane(log, 100)
    os.write(write, b"a" * 10)
    _until(lambda: log.exists() and log.stat().st_size == 10)
    log.rename(tmp_path / "moved.log")
    log.write_bytes(b"x" * 95)
    os.write(write, b"b" * 10)
    assert end() == 0
    assert (tmp_path / "moved.log").read_bytes() == b"a" * 10
    kept = log.read_bytes()
    assert len(kept) <= 100 and kept.endswith(b"b" * 10)


def test_a_full_disk_drops_log_output_and_the_pane_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    from maity.runner import logcap

    log = tmp_path / "plc-0003.log"
    read, write = os.pipe()
    os.write(write, b"lost")
    real, calls = os.write, []

    def full(fd: int, data: bytes) -> int:
        calls.append(data)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(fd, data)

    monkeypatch.setattr(os, "write", full)  # what logcap writes with
    done: list[int] = []
    import threading

    reader = threading.Thread(target=lambda: done.append(logcap.run(str(log), 1000, read)))
    reader.start()
    while not calls:
        reader.join(0.01)
    real(write, b"kept")
    os.close(write)
    reader.join(10)
    monkeypatch.undo()
    os.close(read)
    assert done == [0] and log.read_bytes() == b"kept"


def test_tmux_without_a_server_has_no_sessions(tmp_path: Path) -> None:
    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 1, "", "no server running on /x\n")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path, run=run)
    assert backend.sessions() == {}


def test_tmux_parses_panes(tmp_path: Path) -> None:
    out = (
        "maity_maity_agent-3\t1\t2\t123\tplc-0003\t4\t0.0\n"
        "maity_maity_agent-3\t0\t\t999\tplc-0003\t4\t0.1\n"  # a pane added later masks nothing
        "other\t0\t\t5\t\t\t0.0\n"
    )

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 0, out, "")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path, run=run)
    assert backend.sessions() == {
        "maity_maity_agent-3": tmux.Session("maity_maity_agent-3", True, 2, 123, "plc-0003", 4)
    }


# --- against a real tmux, where there is one -------------------------------------------------


def session_environment(socket: Path, name: str) -> dict[str, str]:
    """The environment the processes of session `name` get: the server's, then the session's
    own over it."""
    found: dict[str, str] = {}
    for scope in (["-g"], ["-t", tmux.session_target(name)]):
        out = subprocess.run(["tmux", "-S", str(socket), "show-environment", *scope],
                             capture_output=True, text=True, check=True).stdout  # fmt: skip
        for line in out.splitlines():
            if "=" in line and not line.startswith("-"):
                key, _, value = line.partition("=")
                found[key] = value
    return found


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_real_tmux_session_has_no_runner_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/0/agent.sock")
    monkeypatch.setenv("MAITY_STATE_DIR", "/srv/agent-state")
    socket = tmp_path / "t.sock"
    backend = tmux.Tmux(socket, tmp_path / "tmux.conf", str(tmp_path), "/usr/bin:/bin",
                        tmp_path / "logs")  # fmt: skip
    try:
        backend.start("maity_maity_agent-3", tmp_path, ["sh", "-c", "env; sleep 30"],
                      {"MAITY_PLACEMENT": "plc-0003"}, "plc-0003", 2)  # fmt: skip
        found = backend.sessions()["maity_maity_agent-3"]
        assert (found.placement, found.generation, found.dead) == ("plc-0003", 2, False)
        env = session_environment(socket, "maity_maity_agent-3")
        assert "SSH_AUTH_SOCK" not in env and "MAITY_STATE_DIR" not in env
        assert env.get("MAITY_PLACEMENT") == "plc-0003" and env["PATH"] == "/usr/bin:/bin"
    finally:
        subprocess.run(["tmux", "-S", str(socket), "kill-server"], check=False)


# --- review round ----------------------------------------------------------------------------


def test_session_names_cannot_collide() -> None:
    assert tmux.session_name("ab", "cd-ef") != tmux.session_name("ab-cd", "ef")


def test_two_placements_whose_names_would_have_collided_both_run(world: Any) -> None:
    sup, backend, _, clock, logs = world
    projects = ("oliver/ab", "oliver/ab-cd")
    sup.cfg = replace(sup.cfg, limits=replace(sup.cfg.limits, projects=projects))
    first = placement(3, project="oliver/ab", project_id="ab",
                      workspace={"clone": "cd-ef", "repository": REPO})  # fmt: skip
    second = placement(4, project="oliver/ab-cd", project_id="ab-cd",
                       workspace={"clone": "ef", "repository": REPO})  # fmt: skip
    for p in (first, second):
        place = workspace.locate(sup.cfg.local.workspaces, p["project_id"], p["workspace"]["clone"])
        (place.path / ".git" / "maity").mkdir(parents=True)
        (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {REPO}\n')
        (place.path / ".git" / "maity" / "credential").write_text("mty1.crd-x.y")
        workspace.record(sup.cfg.state_dir, place, p["agent"]["id"], p["id"])
    sup.update([first, second])
    settle(sup)
    clock.now += 10_000
    for _ in range(5):
        sup.tick()
    assert len(backend.started) == 2 and backend.terminated == [] and backend.killed == []


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "../../escaped"},
        {"id": "plc-0003/x"},
        {"project": "../x"},
        {"generation": "4"},
        {"generation": True},
        {"workspace": {"clone": "a/b", "repository": REPO}},
        {"workspace": None},
        {"desired": "maybe"},
    ],
)
def test_a_malformed_placement_is_dropped_and_the_rest_runs(
    world: Any, bad: dict[str, Any]
) -> None:
    sup, backend, reports, _, logs = world
    recorded(sup.cfg, 4)
    sup.update([placement(3, **bad), placement(4)])
    settle(sup)
    assert [s[0] for s in backend.started] == ["maity_maity_agent-4"]
    assert {path for path, _ in reports.sent} == {"plc-0004"}
    assert any("malformed" in line for line in logs)


def test_a_placement_missing_a_key_does_not_stop_the_tick(world: Any) -> None:
    sup, backend, _, _, _ = world
    recorded(sup.cfg, 4)
    broken = placement(3)
    del broken["project"]
    sup.update([broken, placement(4)])
    settle(sup)
    assert [s[0] for s in backend.started] == ["maity_maity_agent-4"]


def test_adoption_waits_for_the_first_read_of_the_placements(world: Any) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.records["plc-0003"] = supervisor.Record(generation=1, state="running", since=1.0)
    sup.tick()  # serve has not said hello yet: nothing desired
    sup.update([placement()])
    sup.tick()
    assert states(reports) == [("running", "adopted", None)]
    assert backend.started == []


def test_a_live_session_without_a_record_is_adopted(world: Any) -> None:
    sup, backend, reports, _, _ = world
    sup.update([placement()])
    sup.tick()
    sup.first_tick = False
    del sup.records["plc-0003"]
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.tick()
    assert states(reports)[-1] == ("running", "adopted", None)


def test_an_adopted_session_that_exits_is_not_a_quick_crash(world: Any) -> None:
    sup, backend, _, clock, _ = world
    recorded(sup.cfg)
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.update([placement()])
    sup.tick()
    clock.now += 1
    backend.exit("maity_maity_agent-3", 1)
    sup.tick()
    assert sup.records["plc-0003"].crashes == []


def test_capacity_counts_starts_in_flight(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    sup, backend, _, _, _ = world
    sup.cfg = replace(sup.cfg, limits=replace(sup.cfg.limits, max_agents=1))
    recorded(sup.cfg, 3)
    recorded(sup.cfg, 4)
    gate = threading.Event()
    real = workspace.prepare

    def slow(*args: Any, **kwargs: Any) -> None:
        gate.wait(5)
        real(*args, **kwargs)

    monkeypatch.setattr(workspace, "prepare", slow)
    sup.update([placement(3), placement(4)])
    sup.tick()
    sup.tick()  # the first start is still in flight
    gate.set()
    for task in list(sup.tasks.values()):
        task.join(5)
    sup.tick()
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]
    assert sup.records["plc-0004"].reason == "capacity"


def test_a_stop_during_a_start_does_not_start(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    gate = threading.Event()
    real = workspace.prepare

    def slow(*args: Any, **kwargs: Any) -> None:
        gate.wait(5)
        real(*args, **kwargs)

    monkeypatch.setattr(workspace, "prepare", slow)
    sup.update([placement()])
    sup.tick()
    sup.update([placement(desired="stopped")])
    gate.set()
    for task in list(sup.tasks.values()):
        task.join(5)
    sup.tick()
    assert backend.started == []
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)


def test_a_session_that_cannot_be_labelled_is_killed(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        # The labels' set-option, not the default-shell one in the new-session call.
        failing = "set-option" in argv and "new-session" not in argv
        return subprocess.CompletedProcess(list(argv), 1 if failing else 0, "", "boom")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path / "logs", run=run)
    with pytest.raises(tmux.TmuxError):
        backend.start("maity_p_c", tmp_path, ["x"], {}, "plc-0003", 1)
    assert calls[-1][-3:] == ["kill-session", "-t", "=maity_p_c"]


def test_every_tmux_target_names_its_session_exactly(tmp_path: Path) -> None:
    """tmux takes a bare `-t maity_p_c` as the start of `maity_p_c-2` when no session is
    named `maity_p_c` exactly, so each target carries `=`: the session by its exact name,
    and with a `:` where tmux reads the target as a pane."""
    from maity_runner.asuser import AsUser as Direct

    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "0\n", "")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path / "logs", run=run)
    for name in ("maity_p_c", "maity_p_c-2"):
        calls.clear()
        backend.start(name, tmp_path, ["x"], {}, "plc-0003", 1)
        backend.attached(name)
        backend.pane_digest(name)
        backend.pane_has(name, ("x",))
        backend.type_text(name, "x")
        backend.submit(name)
        backend.kill(name)
        targets = [(argv[3], argv[argv.index("-t") + 1]) for argv in calls if "-t" in argv]
        pane, session = f"={name}:", f"={name}"
        assert targets == [
            ("set-option", pane),
            ("set-option", pane),
            ("pipe-pane", pane),
            ("display-message", pane),
            ("capture-pane", pane),
            ("capture-pane", pane),
            ("send-keys", pane),
            ("send-keys", pane),
            ("kill-session", session),
        ]
        attach = tmux.attach_words(tmp_path / "s", name, Direct())
        assert attach[-2:] == ["-t", session]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
def test_real_tmux_does_not_reach_a_session_whose_name_only_starts_with_the_target(
    tmp_path: Path,
) -> None:
    socket = tmp_path / "t.sock"
    backend = tmux.Tmux(socket, tmp_path / "tmux.conf", str(tmp_path), "/usr/bin:/bin",
                        tmp_path / "logs")  # fmt: skip
    try:
        backend.start("maity_p_c-2", tmp_path, ["sh"], {}, "plc-0004", 1)
        assert backend.attached("maity_p_c") is None  # no session of that exact name
        assert backend.pane_digest("maity_p_c") is None
        with pytest.raises(tmux.TmuxError):
            backend.submit("maity_p_c")
        backend.kill("maity_p_c")
        assert "maity_p_c-2" in backend.sessions()
    finally:
        subprocess.run(["tmux", "-S", str(socket), "kill-server"], check=False)


def test_a_tmux_failure_at_start_backs_off_instead_of_failing_for_good(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)

    def broken(*args: Any, **kwargs: Any) -> None:
        raise tmux.TmuxError("timed out")

    monkeypatch.setattr(backend, "start", broken)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    assert rec.state == "exited" and rec.retry_at is not None


def test_exit_code_does_not_outlive_its_generation(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    backend.exit("maity_maity_agent-3", 7)
    sup.tick()
    sup.update([placement(generation=2, harness="claude-code")])
    sup.tick()
    last = reports.sent[-1][1]
    assert last["reason"] == "harness_refused" and last["exit_code"] is None


def test_workspace_in_use_comes_before_credential_missing(world: Any) -> None:
    sup, _, reports, _, _ = world
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    place.path.mkdir(parents=True)
    sup.update([placement()])
    sup.tick()
    assert states(reports) == [("failed", "workspace_in_use", "workspace_unrecorded")]


def test_terminate_never_signals_the_runners_own_group(tmp_path: Path) -> None:
    import os

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path)
    backend.terminate(tmux.Session("x", False, None, os.getpgrp(), "plc-1", 1))
    backend.terminate(tmux.Session("x", False, None, os.getpid(), "plc-1", 1))  # not a leader
    backend.terminate(tmux.Session("x", False, None, 1, "plc-1", 1))


def test_running_is_advertised_when_it_changes(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    patches: list[dict[str, Any]] = []

    class Client(Reports):
        def call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
            if method == "PATCH":
                patches.append(body)
                return {}
            return super().call(method, path, body=body)

    sup.client = Client()
    sup.capabilities = {"running": 0, "targets": [{"name": "local", "running": 0}]}
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    assert patches[-1]["capabilities"]["running"] == 1
    assert patches[-1]["capabilities"]["targets"][0]["running"] == 1
    sup.tick()
    assert len(patches) == 1


def test_unsupported_settings_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(root=tmp_path, max_agents=2).replace(
            "[backend.local]\n",
            '[backend.local]\nlayout = "agent_user"\nagent_user = "a"\n' 'memory_max = "4G"\n',
        )
    )
    found = config.unsupported(config.load(path))
    assert not any("agent_user" in f for f in found)  # supported since R7a
    assert any("memory_max" in f for f in found)


def test_a_relative_tmux_socket_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(root=tmp_path, max_agents=2).replace(
            "[backend.local]\n", '[backend.local]\ntmux_socket = "maity"\n'
        )
    )
    with pytest.raises(config.ConfigError, match="absolute"):
        config.load(path)


def test_the_stub_does_not_spin_on_a_failing_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity.runner import stub

    (tmp_path / ".git" / "maity").mkdir(parents=True)
    (tmp_path / ".git" / "maity" / "credential").write_text("mty1.crd-x.y")
    monkeypatch.chdir(tmp_path)
    now = [0.0]
    calls: list[tuple[str, ...]] = []

    def fake_maity(*args: str, timeout: float) -> int:
        calls.append(args)
        return 2

    monkeypatch.setattr(stub, "_maity", fake_maity)
    monkeypatch.setattr("maity.runner.stub.time.monotonic", lambda: now[0])
    monkeypatch.setattr("maity.runner.stub.time.sleep", lambda s: now.__setitem__(0, now[0] + s))
    assert stub.main(["--exit-code", "3", "--run-seconds", "30"]) == 3
    assert len([c for c in calls if c[0] == "wait"]) <= 7  # one per 5 s, not millions


def test_serve_refuses_unsupported_settings_with_78(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from maity_runner import cli as runner_cli
    from maity_runner import serve

    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(root=tmp_path, max_agents=2).replace(
            "[backend.local]\n", '[backend.local]\ncpu_quota = "200%"\n'
        )
    )
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert "cpu_quota" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad",
    [{"seq": "41"}, {"seq": -1}, {"stop_grace_seconds": 901}, {"stop_grace_seconds": "x"},
     {"agent": "agt-3"}, {"agent": {"id": 5}}],
)  # fmt: skip
def test_more_malformed_placements_are_dropped(world: Any, bad: dict[str, Any]) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg, 4)
    sup.update([placement(3, **bad), placement(4)])
    settle(sup)
    assert {path for path, _ in reports.sent} == {"plc-0004"}


def test_a_start_that_ends_between_snapshot_and_step_is_not_doubled(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    sup.tick()
    task = sup.tasks["plc-0003"]
    task.join(5)
    stale = dict(backend.live)
    backend.live.clear()  # the snapshot of the next tick predates the new session

    def snapshot() -> dict[str, Any]:
        backend.live.update(stale)
        return {}

    monkeypatch.setattr(backend, "sessions", snapshot)
    sup.tick()
    assert len(backend.started) == 1


# --- #121 review round -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:18777#@github.com/oliver-zehentleitner/maity",
        "http://127.0.0.1:18777?@github.com/oliver-zehentleitner/maity",
        "https://127.0.0.1#@github.com/oliver-zehentleitner/maity",
        "file:///srv/github.com/oliver-zehentleitner/maity",
        "ext::sh -c touch% /tmp/x",
        "https://github.com/oliver-zehentleitner/maity%2F..",
        "https://user:pw@github.com/oliver-zehentleitner/maity",
        "https://user@github.com/oliver-zehentleitner/maity",
        "https://github.com/oliver-zehentleitner\\maity",
        "https://github.com/oliver-zehentleitner/maity extra",
        "https://github.com/oliver-zehentleitner/maity/tree",
    ],
)
def test_repository_urls_that_could_be_read_two_ways_are_refused(url: str) -> None:
    assert not config.repository_url_ok(url)
    assert not config.repository_allowed(url, ("github.com/oliver-zehentleitner/*",))


@pytest.mark.parametrize(
    "url",
    ["https://github.com/oliver-zehentleitner/maity.git",
     "ssh://git@github.com/oliver-zehentleitner/maity.git"],
)  # fmt: skip
def test_https_and_ssh_repository_urls_pass(url: str) -> None:
    assert config.repository_allowed(url, ("github.com/oliver-zehentleitner/*",))


@pytest.mark.parametrize(
    ("url", "ok"),
    [("https://gitlab.com/g/sub/n", True),
     ("ssh://git@gitlab.example/g/sub/sub2/n.git", True),
     ("https://gitlab.com/" + "/".join(f"g{i}" for i in range(1, 22)) + "/n", True),  # 22
     ("https://gitlab.com/" + "/".join(f"g{i}" for i in range(1, 23)) + "/n", False),  # 23
     ("https://gitlab.com/g", False),
     ("https://github.com/o/sub/n", False),
     ("https://GitHub.com/o/sub/n", False),
     ("https://bitbucket.org/o/sub/n", False),
     ("https://bitbucket.org/o/n", True)],
)  # fmt: skip
def test_the_clone_gate_takes_the_hubs_segment_count(url: str, ok: bool) -> None:
    """2 to 22 path segments, exactly 2 on github.com and bitbucket.org, as the hub stores a
    repository (repourl.segments_ok)."""
    assert config.repository_url_ok(url) is ok


# Paths the hub never stores: the clone gate checks each segment with
# `repourl.problem`, not only the count of the non-empty ones.
MALFORMED_PATHS = [
    "https://gitlab.com/g/n//",
    "https://gitlab.com/g//n",
    "https://gitlab.com//g/n",
    "https://github.com//o/n",
    "https://gitlab.com/g/./n",
    "https://gitlab.com/g/../n",
    "https://gitlab.com/g/n/..",
    "https://gitlab.com/g/-/n",
    "https://gitlab.com/g/n/-",
    "https://gitlab.com/g/.git/n",
    "https://gitlab.com/g/n/.git",
    "https://gitlab.com/g.git/n",
    "https://gitlab.com/g/*",
    "https://gitlab.com/g/*/n",
    "https://gitlab.com/g/n.atom",
    "https://gitlab.com/g.atom/n",
    "https://gitlab.com/g/n+x",
    "https://github.com./o/n/x",
    "https://bitbucket.org./o/n/x",
    "https://github.com./o/n",
    "ssh://git@github.com./o/n/x",
    "https://bitbucket.org./o/n",
    "https://gitlab.com/g/sub//",
    "ssh://git@gitlab.com/g/sub//",
    "https://gitlab.com/g/sub/.",
    "https://gitlab.com/g/sub/..",
    "https://gitlab.com/g/sub/deep/..",
    "ssh://git@gitlab.com/g/sub/deep/..",
    "https://gitlab.com/g/sub/deep/.",
    "https://gitlab.com/g/sub/*",
    "https://gitlab.com/g/sub/-",
    "https://github.com/o/-",
    "https://github.com/o/.git",
    "https://github.com/o/*",
    "https://github.com/o/n.atom",
    "https://github.com/o/n.GIT.git",
    "https://github.com/o/" + "n" * 256,
    "https://github.com/o/n@x",
    "https://github.com/o/n;x",
    "https://github.com/o/n" + chr(0xE9),
    "https://github.com/o/n" + chr(0),
    "https://github.com/o/n" + chr(1),
    "https://github.com/o/n" + chr(0x7F),
    "https://gitlab.com/g/sub/n" + chr(0x1F),
]


@pytest.mark.parametrize("url", MALFORMED_PATHS)
def test_the_clone_gate_refuses_malformed_path_segments(url: str) -> None:
    assert not config.repository_url_ok(url)
    allowed = (
        "gitlab.com/g/*", "gitlab.com/g/n/*", "gitlab.com/g/sub/*", "gitlab.com/g/sub/deep/*",
        "github.com/o/*", "bitbucket.org/o/*",
    )  # fmt: skip
    assert not config.repository_allowed(url, allowed)


@pytest.mark.parametrize(
    "url",
    ["https://github.com/o/n.git", "https://GitHub.com/o/n/", "https://gitlab.com/g/sub/n/",
     "ssh://git@gitlab.example:2222/g/sub/n.git", "https://gitlab.com/g/sub/n.git"],
)  # fmt: skip
def test_the_clone_gate_still_takes_a_well_formed_path(url: str) -> None:
    assert config.repository_url_ok(url)


def test_the_clone_gate_takes_the_hubs_longest_url_and_refuses_one_more() -> None:
    """A repository URL the hub stores (at most `repourl.STORED_URL_MAX`, 2048 characters) is
    cloned; one character more never comes from the hub and is refused (tsk-cqbk129nphbx)."""
    for n, ok in ((2048, True), (2049, False)):
        left, segments = n - len("https://gitlab.example/"), list[str]()
        while left > 0:
            left -= 1 if segments else 0
            segments.append("a" * min(200, left))
            left -= len(segments[-1])
        url = "https://gitlab.example/" + "/".join(segments)
        assert len(url) == n
        assert config.repository_url_ok(url) is ok
        assert config.repository_url_ok(url + ".git") is ok  # the `.git` the hub drops too
        # A wildcard entry for the group admits it only when the gate does.
        group = "gitlab.example/" + "/".join(segments[:-1]) + "/*"
        assert config.repository_allowed(url, (group,)) is ok


def test_a_malformed_path_is_refused_before_the_clone_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    for url in ("https://gitlab.example/g/../n", "https://github.com./o/n/x"):
        with pytest.raises(workspace.Refused) as refused:
            workspace.prepare(cfg, place, url, "agt-3", "plc-0003")
        assert refused.value.reason == "repository_refused"


def test_a_gitlab_subgroup_project_is_cloned_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test bed of tsk-7rerkwkedrzp: `https://gitlab.example/g/sub/name` passes the clone
    gate (not patched here), is cloned (git's `insteadOf` points it at a local repository),
    recorded, and the next start reuses the clone, its origin read as the same repository."""
    git = shutil.which("git")
    assert git is not None
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    origin = tmp_path / "origin"
    subprocess.run([git, "init", "-q", "-b", "main", str(origin)], check=True, env=env)
    subprocess.run(
        [git, "-C", str(origin), "-c", "user.name=t", "-c", "user.email=t@e.invalid",
         "commit", "-q", "--allow-empty", "-m", "init"],
        check=True, env=env,
    )  # fmt: skip
    url = "https://gitlab.example/g/sub/name"
    monkeypatch.setattr(workspace, "PROTOCOLS", ("https", "ssh", "file"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{origin}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", url)
    cfg = load(tmp_path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    workspace.prepare(cfg, place, url, "agt-3", "plc-0003")
    assert workspace.origin(place.path) == url
    assert workspace.records(cfg.state_dir)[str(place.path)]["agent"] == "agt-3"
    workspace.prepare(cfg, place, url + ".git", "agt-3", "plc-0003")  # the same repository
    with pytest.raises(workspace.Refused) as moved:
        workspace.prepare(cfg, place, "https://gitlab.example/g/other/name", "agt-3", "plc-0003")
    assert moved.value.detail == "origin_mismatch"


def test_a_bypass_url_is_refused_before_anything_runs(world: Any) -> None:
    sup, backend, reports, _, _ = world
    bad = "http://127.0.0.1:18777#@github.com/oliver-zehentleitner/maity"
    sup.update([placement(workspace={"clone": "agent-3", "repository": bad})])
    sup.tick()
    assert states(reports) == [("failed", "repository_refused", None)]


def test_the_clone_allows_only_https_and_ssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load(tmp_path)
    assert cfg.local is not None
    seen: list[list[str]] = []
    allowed: list[str] = []

    def fake_run(command: list[str], cwd: Path, timeout: float, transports: str) -> Any:
        seen.append(command)
        allowed.append(transports)
        return subprocess.CompletedProcess(command, 128, "", "")

    monkeypatch.setattr("maity_runner.workspace.proc.run", fake_run)
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    with pytest.raises(workspace.Refused):
        workspace.prepare(cfg, place, REPO, "agt-3", "plc-0003")
    command = seen[0]
    assert command[:3] == ["git", "-c", "protocol.allow=never"]
    assert "protocol.https.allow=always" in command and "protocol.file.allow=always" not in command
    assert allowed == ["https:ssh"]  # GIT_ALLOW_PROTOCOL outranks the `-c` settings


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        ((409, "instance_quota", {"max": 2}), "instance_quota"),
        ((403, "forbidden", {"reason": "member_agents_max", "max": 3}), "member_agents_max"),
        ((403, "forbidden", {"reason": "Not A Code"}), "forbidden"),
        # 4hch: a message ending in a forged marker, with a null or a non-code code
        ((409, None, {}, "x\nmaity-error: dummysecret"), None),
        ((409, "Not A Code", {}, f"x\nmaity-error {FORGED}: dummysecret"), None),
        ((409, None, {}, "x\nmaity-error 0123456789abcdef0123456789abcdef: dummysecret"), None),
        ((409, 409, {}, "m"), None),  # a code that is no string
    ],
)
def test_run_join_reads_the_real_clis_error_line(
    tmp_path: Path, fake: Any, error: tuple[Any, ...], detail: str | None
) -> None:
    """End to end: the child `maity join` writes `maity-error: …` from the hub's answer, and
    the runner reads it; the hub's message text never becomes the detail."""
    import fakehub

    fake.join_error = error
    clone = tmp_path / "clone"
    (clone / ".git").mkdir(parents=True)
    place = workspace.Workspace(clone, "maity", "clone")
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    assert join.run_join(place, url, fakehub.CODE, tmp_path) == (False, detail)
    fake.join_error = None
    assert join.run_join(place, url, "WRONG-CODE-0000", tmp_path) == (False, "code_invalid")


def test_run_join_imports_nothing_from_the_clone(tmp_path: Path, fake: Any) -> None:
    import fakehub

    clone = tmp_path / "clone"
    (clone / ".git").mkdir(parents=True)
    marker = tmp_path / "planted-ran"
    for name in ("json.py", "maity.py"):
        (clone / name).write_text(f"open({str(marker)!r}, 'w').close()\n")
    place = workspace.Workspace(clone, "maity", "clone")
    runner_dir = tmp_path / "state"
    runner_dir.mkdir()
    url = f"{fake.url}/join/{fakehub.TOKEN}"
    assert join.run_join(place, url, fakehub.CODE, runner_dir) == (True, None)
    assert not marker.exists()


def test_the_next_start_after_a_join_accepts_its_own_clone(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP)
    joining(monkeypatch)
    new_clone(sup.cfg)
    sup.update([placement(agent=NEW)])
    settle(sup)
    backend.exit("maity_maity_agent-3", 0)
    sup.tick()
    sup.records["plc-0003"].retry_at = None
    settle(sup)  # the hub has not named the new member yet: agent.id is still None
    assert len(backend.started) == 2
    assert sup.records["plc-0003"].reason != "workspace_in_use"


def test_a_rejoin_happens_once_per_generation(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sup, backend, _, _, _ = world
    sup.client = Pickups(PICKUP, PICKUP)
    calls = joining(monkeypatch)
    recorded(sup.cfg)
    sup.update([placement(rejoin=True, generation=2)])
    settle(sup)
    backend.exit("maity_maity_agent-3", 0)
    sup.tick()
    sup.records["plc-0003"].retry_at = None
    settle(sup)  # the hub has not cleared `rejoin` yet
    assert len(calls) == 1 and len(backend.started) == 2


@pytest.mark.parametrize(
    ("grant", "said"),
    [
        (config.RepositoryGrant(allow=("make test",)), ["'make test' is not applied to codex"]),
        (config.RepositoryGrant(pull_requests=True), ["pull_requests is not given to codex"]),
        (
            config.RepositoryGrant(allow=("make test",), pull_requests=True),
            ["'make test' is not applied to codex", "pull_requests is not given to codex"],
        ),
    ],
)
def test_codex_starts_without_the_grant_parts_it_cannot_enforce(
    world: Any, grant: config.RepositoryGrant, said: list[str]
) -> None:
    """Codex has no command allowlist, and its `maity` runs inside its sandbox, where
    `maity gh` is set up only outside it: with its sandbox on it starts without those parts, named
    at each start, instead of being refused (cli/context/runner.md)."""
    sup, _, reports, _, logs = world
    sup.cfg = replace(sup.cfg, repositories={"github.com/oliver-zehentleitner/maity": grant})
    sup.targets["local"].sandbox["codex"] = True
    assert sup._refusal(placement(harness="codex"), sup.targets["local"]) is None
    sup.update([placement(harness="codex")])
    sup.tick()
    assert ("failed", "harness_refused", None) not in states(reports)
    left = [
        line
        for line in logs
        if "codex:" in line and "github.com/oliver-zehentleitner/maity" in line
    ]
    assert len(left) == len(said) and all(any(s in line for line in left) for s in said), left


@pytest.mark.parametrize(
    "grant",
    [
        config.RepositoryGrant(allow=("make test",)),
        config.RepositoryGrant(pull_requests=True),
    ],
)
def test_codex_without_its_sandbox_is_refused_where_the_grant_has_parts_it_leaves_out(
    world: Any, grant: config.RepositoryGrant
) -> None:
    """The left-out parts are left to Codex's sandbox: with it off (`require_sandbox` unset,
    so the start is not refused for the sandbox alone), such a grant refuses the start."""
    sup, _, reports, _, _ = world
    sup.cfg = replace(sup.cfg, repositories={"github.com/oliver-zehentleitner/maity": grant})
    sup.targets["local"].sandbox["codex"] = False
    assert sup._refusal(placement(harness="codex"), sup.targets["local"]) == (
        "harness_refused", None,
    )  # fmt: skip
    network = config.RepositoryGrant(network=("pypi.org",))
    sup.cfg = replace(sup.cfg, repositories={"github.com/oliver-zehentleitner/maity": network})
    assert sup._refusal(placement(harness="codex"), sup.targets["local"]) is None


def test_a_codex_host_too_old_for_the_launch_write_op_refuses_rather_than_crash_loops(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ssh host whose `maity` has no codex op cannot anchor the home. The runner refuses the
    placement with a clear reason instead of crash-looping it: the no-scratch fall-back would
    return CODEX_HOME to the hidden state directory, the original incident. A generic failure
    in the same place is still a crash loop, so the two stay distinct."""
    sup, backend, reports, _, logs = world
    recorded(sup.cfg)
    sup.targets["local"].sandbox["codex"] = True

    def too_old(*a: Any, **k: Any) -> None:
        raise scratchop.Unsupported("host maity too old for codex placements: invalid choice")

    monkeypatch.setattr(scratch, "write_codex_home", too_old)
    sup.update([placement(harness="codex")])
    settle(sup)
    rec = sup.records["plc-0003"]
    # The report names the refusal with its §15.7 detail; the host's message stays in the log.
    assert (rec.state, rec.reason, rec.detail, rec.retry_at) == (
        "failed", "harness_refused", "codex_host_too_old", None
    )  # fmt: skip
    assert rec.reason != "crash_loop" and not rec.crashes and backend.started == []
    assert any("too old for the codex launch-write op" in line for line in logs)
    assert ("failed", "harness_refused", "codex_host_too_old") in states(reports)

    # A genuine failure in the same place is still counted and ends in a crash loop, so the
    # refusal is not swallowing ordinary errors.
    def broken(*a: Any, **k: Any) -> None:
        raise OSError("disk gone while writing the home")

    monkeypatch.setattr(scratch, "write_codex_home", broken)
    sup.update([placement(harness="codex", generation=2)])
    settle(sup)
    rec = sup.records["plc-0003"]
    assert rec.reason != "harness_refused" and (rec.state, rec.crashes) != ("failed", 0)


def _hub_detail_rule() -> Any:
    """The hub's REAL acceptance rule for a status report's `detail`, or None when the hub
    package cannot be imported from the cli test environment. The monorepo keeps `hub/` beside
    `cli/`, and `maity_hub` is not installed in the cli venv, so this puts `hub/src` on the path
    and imports the authoritative closed list (`placements.DETAILS`) rather than copying it. The
    returned predicate `ok(reason, detail)` applies §15.7: a `null` detail is always fine,
    `join_failed` takes any hub error code, and every other reason takes a detail only when
    `DETAILS` lists it for that reason -- the same check the hub's `_check_codes` runs."""
    import importlib
    import sys

    hub_src = str(Path(__file__).resolve().parents[2] / "hub" / "src")
    if hub_src not in sys.path:
        sys.path.insert(0, hub_src)
    try:
        pl = importlib.import_module("maity_hub.placements")
    except Exception:  # noqa: BLE001 - hub deps/metadata absent in the cli venv: use the fallback
        return None

    def ok(reason: str | None, detail: str | None) -> bool:
        if detail is None:
            return True
        if reason == "join_failed":
            return bool(pl.JOIN_DETAIL_CODE.fullmatch(detail))
        rule = pl.DETAILS.get(detail)
        return rule is not None and rule[0] == "reason" and rule[1] == reason

    return ok


def test_the_older_host_refusal_report_satisfies_the_hub_detail_contract(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The actual status body the supervisor POSTs for the too-old-host refusal must satisfy
    the hub's closed detail-code contract (docs/api.md §15.7). An out-of-contract detail would
    make the hub answer `invalid`, and the runner would then send the report once more without
    its detail (`_send`), so the hub would record the refusal with no detail -- so this guards
    that path, not a copied list. Where the hub package is importable, the body's `detail` is
    run through the hub's REAL closed list; where it is not, the body must carry the §15.7
    code or no detail at all."""
    sup, _, reports, _, _ = world
    recorded(sup.cfg)
    sup.targets["local"].sandbox["codex"] = True

    def too_old(*a: Any, **k: Any) -> None:
        raise scratchop.Unsupported("host maity too old for codex placements: invalid choice")

    monkeypatch.setattr(scratch, "write_codex_home", too_old)
    sup.update([placement(harness="codex")])
    settle(sup)
    body = next(b for _, b in reports.sent if b["reason"] == "harness_refused")

    ok = _hub_detail_rule()
    assert body["detail"] == "codex_host_too_old"
    if ok is not None:  # run the real body through the hub's real closed list
        assert ok(body["reason"], body["detail"])  # the hub takes the refusal with its detail
        assert not ok("harness_missing", body["detail"])  # and only with harness_refused


# The details of `harness_missing` in docs/api.md §15.7, for where the hub's own list cannot
# be imported (`_hub_detail_rule`): a copy, which the guard below holds the runner's code to.
HARNESS_MISSING_DETAILS = {"binary_not_found", "version_failed", "login_needed"}


def _probe_reasons() -> set[str]:
    """Every reason the runner's code gives a `capabilities.Probe`, read from the source of the
    whole `maity_runner` package: the third argument, or `reason=`, of each `Probe(...)` call.
    `None` is an available harness. A reason that is no literal fails here, since this reader
    could not tell its values; a reason set another way (`dataclasses.replace`) it does not
    see."""
    import ast

    found: set[str] = set()
    for path in sorted(Path(supervisor.__file__).parent.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name != "Probe":
                continue
            given = [k.value for k in node.keywords if k.arg == "reason"]
            reason = node.args[2] if len(node.args) > 2 else given[0] if given else None
            where = f"{path.name}:{node.lineno}"
            assert isinstance(reason, ast.Constant), f"{where}: a Probe without a literal reason"
            if reason.value is not None:
                assert isinstance(reason.value, str), where
                found.add(reason.value)
    return found


def test_every_reason_the_start_gate_hands_on_is_a_detail_the_hub_takes(world: Any) -> None:
    """The start gate reports a harness that is not available as `harness_missing` with the
    probe's reason as the detail, whatever that reason is (`_refusal`). So every reason the
    runner's code gives a probe has to be a detail the hub takes with `harness_missing`
    (docs/api.md §15.7): one it does not know is refused and stored without it, as
    `login_needed` was (tsk-2amevk951g7h). The reasons are read from the code, so a new one
    fails here until the hub's list has it: against the hub's real list where its package can
    be imported, against the copy above where it cannot."""
    sup, _, _, _, _ = world
    reasons = _probe_reasons()
    assert reasons >= {"binary_not_found", "login_needed"}  # the reader reads the code
    for reason in sorted(reasons):
        sup.probes["codex"] = capabilities.Probe(None, None, reason)
        gate = sup._refusal(placement(harness="codex"), sup.targets["local"])
        assert gate == ("harness_missing", reason)
    ok = _hub_detail_rule()
    if ok is None:
        assert reasons <= HARNESS_MISSING_DETAILS
    else:
        assert [r for r in sorted(reasons) if not ok("harness_missing", r)] == []


def test_claude_code_is_not_told_what_codex_starts_without(world: Any) -> None:
    sup, _, _, _, logs = world
    sup.cfg = replace(
        sup.cfg,
        repositories={"github.com/oliver-zehentleitner/maity": config.RepositoryGrant(
            allow=("make test",), pull_requests=True)},
    )  # fmt: skip
    sup.update([placement(harness="stub")])
    sup.tick()
    assert not [line for line in logs if "codex" in line]


# --- the project namespace (§6.25, §15.5) ------------------------------------------------------


def test_the_workspace_is_keyed_on_the_project_id_and_survives_a_rename(world: Any) -> None:
    sup, backend, _, _, _ = world
    recorded(sup.cfg)  # <workspaces>/maity/agent-3, maity being the project id here
    renamed = placement(project="oliver/maity-hub", project_aliases=["oliver/maity"])
    sup.update([renamed])
    settle(sup)
    assert [s[0] for s in backend.started] == ["maity_maity_agent-3"]


def test_a_configured_old_name_still_matches_through_the_aliases(world: Any) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)  # the configuration names oliver/maity
    sup.update([placement(project="oz/maity", project_aliases=["oliver/maity"])])
    settle(sup)
    assert len(backend.started) == 1
    sup.update([placement(n=4, project="oz/other", project_aliases=[])])
    settle(sup)
    assert ("failed", "project_refused", None) in states(reports)


def test_placements_of_an_owner_with_a_long_handle_stay_in_the_list(world: Any) -> None:
    """The hub's operator command once made accounts with a handle of up to 63 characters
    (until hub commit cfeb2b8f), and the hub names their projects, and a project's earlier
    names, by it: neither loses a placement (review round 1 of tsk-78pg4qz00d6t)."""
    sup, *_ = world
    owner = "o" * 40
    sup.update(
        [
            placement(n=3, project=f"{owner}/maity"),
            placement(n=4, project_aliases=[f"{owner}/maity"]),
            placement(n=5, project=f"{'o' * 64}/maity"),
        ]
    )
    assert [p["id"] for p in sup.desired] == ["plc-0003", "plc-0004"]


@pytest.mark.parametrize(
    "change",
    [
        {"project": "maity"},  # a slug from before the namespace
        {"project_id": None},
        {"project_id": "../x"},
        {"project_aliases": ["maity"]},
        {"project_aliases": "oliver/maity"},
    ],
)
def test_a_placement_without_a_namespaced_project_is_dropped(change: dict[str, Any]) -> None:
    assert not supervisor.valid(placement(**change))


@pytest.mark.parametrize(
    "change",
    [
        {"id": "plc-0003\n"},
        {"project": "oliver/maity\n"},
        {"project_id": "maity\n"},
        {"project_aliases": ["oliver/maity\n"]},
        {"workspace": {"clone": "agent-3\n", "branch": None, "repository": REPO}},
        {"harness": "stub\n"},
    ],
)
def test_a_placement_id_with_a_trailing_newline_is_dropped(change: dict[str, Any]) -> None:
    """Each id is matched in full: `$` alone also matches before a trailing newline."""
    assert supervisor.valid(placement(project_aliases=["oliver/maity"]))
    assert not supervisor.valid(placement(**change))


def test_a_closed_placement_with_a_trailing_newline_is_not_read(world: Any) -> None:
    sup, *_ = world
    sup.closed([CLOSED, {**CLOSED, "id": "plc-0004\n"},
                {**CLOSED, "id": "plc-0005", "project_id": "maity\n"}])  # fmt: skip
    assert [p["id"] for p in sup.closed_placements] == ["plc-0003"]


# --- the idle check of an interactive session (§15.14, tsk-cbz655mvt4ss) ---------------------

HEALTH = {"settings": {"hang_after_minutes": 30, "reply_within_minutes": 10}}
SESSION = "maity_maity_agent-3"


def interactive(world: Any, **overrides: Any) -> None:
    """An interactive placement, started and `running`, its idle check at its first look."""
    sup, _, reports, clock, _ = world
    recorded(sup.cfg)
    overrides.setdefault("health", HEALTH)
    sup.update([placement(mode="interactive", **overrides)])
    settle(sup)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    assert states(reports)[-1] == ("running", None, None)
    sup.tick()  # the first look: quiet from here


# Codex 0.169's folder prompt for a folder it is told not to trust, and the one that would trust it.
RESTRICTED = "Folder access\n  Do you trust …?\n› 1. Open restricted\n  2. Quit\n"
TRUSTING = "Folder access\n  Do you trust …?\n› 1. Trust and continue\n  2. Quit\n"


def started(world: Any, harness: str = "codex", mode: str = "interactive") -> None:
    """A placement of `harness` in `mode`, its session started (asserted, so a test that
    expects nothing to be pressed cannot pass on a refused start)."""
    sup, backend, _, _, _ = world
    harnesses = dict(sup.cfg.harnesses)
    if harness not in harnesses:
        harnesses[harness] = config.Harness(harness, ("interactive", "supervised"), mode, ())
    harnesses[harness] = replace(harnesses[harness], modes=("interactive", "supervised"))
    sup.cfg = replace(sup.cfg, harnesses=harnesses)
    recorded(sup.cfg)
    sup.update([placement(mode=mode, harness=harness, health=HEALTH)])
    settle(sup)
    assert SESSION in backend.live, sup.records


@pytest.mark.parametrize(
    ("track", "managed", "said"),
    [("checked", False, "; to go back, install 0.39.0 yourself; or set track"),
     ("checked", True, "; `maity-runner tools rollback codex` starts new sessions on the kept"
      " 0.39.0; or set track"),
     ("newest", False, 'track = "newest" takes it unchecked')],
)  # fmt: skip
def test_the_start_log_names_a_version_above_the_checked_one_as_check_does(
    world: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    track: str,
    managed: bool,
    said: str,
) -> None:
    """The start log's line about a version above the checked one has `check`'s text: the
    way back under `checked`, taken from the runner's tools where it manages the tool, and a
    note under `newest`."""
    sup, _, _, _, logs = world
    monkeypatch.setitem(capabilities.CHECKED, "codex", "0.39.0")
    update = "daily" if managed else "never"
    harness = replace(sup.cfg.harnesses["codex"], track=track, update=update)
    harnesses = {**sup.cfg.harnesses, "codex": harness}
    sup.cfg = replace(sup.cfg, harnesses=harnesses, tools_dir=tmp_path / "tools")
    tools.save(sup.cfg.tools_dir, "codex", tools.ToolState(version="0.40.0",
                                                         previous_version="0.39.0"))  # fmt: skip
    started(world)
    found = [line for line in logs if "0.39.0" in line and "0.40.0" in line]
    assert len(found) == 1 and said in found[0], logs


@pytest.mark.parametrize("remote", [False, True])
def test_the_start_log_on_an_ssh_target_names_no_local_rollback(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    """A Claude Code the runner manages here (`install`, `update = "daily"`) with a kept
    checked version: on an ssh target the start log names installing it by hand, as `check`
    does there, never the local rollback; on the local target the rollback."""
    sup, _, _, _, logs = world
    monkeypatch.setitem(capabilities.CHECKED, "codex", "0.39.0")
    harness = replace(sup.cfg.harnesses["codex"], install=True, update="daily")
    sup.cfg = replace(sup.cfg, tools_dir=tmp_path / "tools")
    tools.save(sup.cfg.tools_dir, "codex", tools.ToolState(version="0.40.0",
                                                         previous_version="0.39.0"))  # fmt: skip
    target = sup.targets["local"]
    if remote:
        target = replace(target, name="build-9", as_user=Ssh(name="build-9"),
                         agent_files=Path("/home/box/.maity-runner"))  # fmt: skip
    sup._say_if_unchecked("plc-0003", harness, target, None)
    found = [line for line in logs if "0.39.0" in line and "0.40.0" in line]
    assert len(found) == 1, logs
    line = found[0]
    if remote:
        assert "install 0.39.0 yourself" in line and "rollback" not in line, line
    else:
        assert "`maity-runner tools rollback codex` starts new sessions" in line, line


def test_codex_s_folder_prompt_is_answered_once_with_open_restricted(world: Any) -> None:
    """Interactive Codex stops on its folder prompt for the untrusted clone; "Open restricted"
    keeps it untrusted (it saves nothing), and nobody else would answer it."""
    sup, backend, reports, clock, logs = world
    backend.screen = RESTRICTED
    started(world)
    sup.tick()
    assert backend.submitted == 1
    assert any('answered Codex\'s folder prompt with "Open restricted"' in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    sup.tick()
    assert backend.submitted == 1  # once
    assert states(reports)[-1] == ("running", None, None)


def test_codex_s_folder_prompt_that_would_trust_the_folder_is_never_answered(world: Any) -> None:
    sup, backend, _, clock, logs = world
    backend.screen = TRUSTING
    started(world)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    assert backend.submitted == 0
    said = [line for line in logs if "waiting on a first-run prompt" in line]
    assert len(said) == 1 and "not answered" in said[0]


@pytest.mark.parametrize(
    ("harness", "mode", "attach"),
    [("codex", "interactive", True), ("codex", "interactive", None),
     ("stub", "interactive", False), ("codex", "supervised", False)],
)  # fmt: skip
def test_the_folder_prompt_is_left_alone_with_a_person_there_or_another_harness_or_mode(
    world: Any, harness: str, mode: str, attach: bool | None
) -> None:
    sup, backend, _, _, _ = world
    backend.screen, backend.attach = RESTRICTED, attach
    started(world, harness, mode)
    sup.tick()
    assert backend.submitted == 0


def test_a_folder_prompt_showing_both_choices_is_left_alone(world: Any) -> None:
    sup, backend, _, _, logs = world
    backend.screen = RESTRICTED + TRUSTING
    started(world)
    sup.tick()
    assert backend.submitted == 0
    said = [line for line in logs if "waiting on a first-run prompt" in line]
    assert len(said) == 1 and "without offering only to open it restricted" in said[0]


def test_a_new_start_looks_for_the_folder_prompt_again(world: Any) -> None:
    sup, backend, _, clock, _ = world
    backend.screen = RESTRICTED
    started(world)
    sup.tick()
    assert backend.submitted == 1
    backend.exit(SESSION, 0)
    sup.tick()
    clock.now += 600
    settle(sup)
    sup.tick()
    assert SESSION in backend.live and backend.submitted == 2


def test_a_folder_prompt_left_alone_gets_no_idle_nudge(world: Any) -> None:
    sup, backend, _, clock, _ = world
    backend.screen = TRUSTING
    started(world)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    for _ in range(45):
        clock.now += supervisor.IDLE_EVERY
        sup.tick()
    assert backend.typed == [] and backend.submitted == 0


def test_the_idle_check_resumes_once_a_left_prompt_is_answered(world: Any) -> None:
    sup, backend, _, clock, _ = world
    backend.screen = TRUSTING
    started(world)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    backend.screen = "> "  # a person attached, answered it and left
    sup.tick()
    for _ in range(31):
        clock.now += supervisor.IDLE_EVERY
        sup.tick()
    assert backend.typed == [(SESSION, supervisor.NUDGE_LINE)]


def test_no_idle_line_goes_into_a_prompt_one_look_missed(world: Any) -> None:
    """A look without the prompt's title (a redraw caught midway) does not open the session
    to the idle check for good: the prompt back, nothing is typed into it."""
    sup, backend, _, clock, _ = world
    backend.screen = TRUSTING
    started(world)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    backend.screen = "> "  # one look misses it
    sup.tick()
    backend.screen = TRUSTING
    for _ in range(61):
        clock.now += supervisor.IDLE_EVERY
        sup.tick()
    assert backend.typed == [] and backend.submitted == 0


def test_no_idle_line_goes_into_a_prompt_shown_late(world: Any) -> None:
    """A folder prompt that shows only after `FOLDER_PROMPT_WITHIN` is not answered, and the
    idle check types nothing into it."""
    sup, backend, _, clock, _ = world
    backend.screen = "> "
    started(world)
    clock.now += supervisor.FOLDER_PROMPT_WITHIN + 1
    sup.tick()
    backend.screen = TRUSTING
    for _ in range(61):
        clock.now += supervisor.IDLE_EVERY
        sup.tick()
    assert backend.typed == [] and backend.submitted == 0


def test_the_folder_prompt_is_looked_for_only_soon_after_the_start(world: Any) -> None:
    sup, backend, _, clock, _ = world
    backend.screen = "> "
    started(world)
    clock.now += supervisor.FOLDER_PROMPT_WITHIN + 1
    sup.tick()
    backend.screen = RESTRICTED  # whatever shows later is the agent's own
    sup.tick()
    assert backend.submitted == 0


def minutes(world: Any, n: int) -> None:
    """Let `n` minutes pass, one idle check a minute."""
    sup, _, _, clock, _ = world
    for _ in range(n):
        clock.now += supervisor.IDLE_EVERY
        sup.tick()


def test_an_agent_that_stopped_listening_is_nudged_then_resumed_as_hung(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    interactive(world)
    minutes(world, 29)
    assert backend.typed == []  # quiet, but not for `hang_after_minutes` yet
    minutes(world, 1)
    assert backend.typed == [(SESSION, supervisor.NUDGE_LINE)]
    assert any("nudged in its pane" in line for line in logs)
    minutes(world, 9)
    assert backend.terminated == []  # `reply_within_minutes` from the nudge
    minutes(world, 1)
    assert backend.terminated == [SESSION] and len(backend.typed) == 1
    backend.exit(SESSION, 143)
    sup.tick()
    assert states(reports)[-1] == ("exited", "hung", "idle")
    assert sup.records["plc-0003"].resume
    clock.now += 600
    settle(sup)
    assert len(backend.started) == 2 and reports.sent[-1][1]["restarts"] == 1
    assert not sup.records["plc-0003"].resume  # consumed by the start that resumed it


def test_a_session_that_outlives_the_term_is_killed_and_reported_hung(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    interactive(world)
    minutes(world, 30 + 10)
    assert backend.terminated == [SESSION]
    clock.now += supervisor.KILL_AFTER
    sup.tick()
    assert SESSION in backend.killed
    assert states(reports)[-1] == ("exited", "hung", "idle")


def test_an_attached_client_blocks_the_typing(world: Any) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    backend.attach = True  # a person may be at the pane
    minutes(world, 60)
    assert backend.typed == [] and backend.terminated == []


@pytest.mark.parametrize(
    "change",
    [
        {"below": tmux.WAITING},  # a `maity wait` runs below the harness: listening
        {"below": tmux.WORKING},  # a tool runs below it, however quiet (a long build)
        {"below": None},  # `ps` could not say: nothing is done on a guess
        {"attach": None},
        {"screen": None},
    ],
    ids=["waiting", "working", "ps-unknown", "attach-unknown", "screen-unknown"],
)
def test_a_listening_or_unreadable_session_is_left_alone(
    world: Any, change: dict[str, Any]
) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    for key, value in change.items():
        setattr(backend, key, value)
    minutes(world, 60)
    assert backend.typed == [] and backend.terminated == []


def test_a_changing_pane_starts_the_count_again(world: Any) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    minutes(world, 25)
    backend.screen = "> working"  # the agent is at work, no wait open
    minutes(world, 25)
    assert backend.typed == []
    minutes(world, 6)
    assert len(backend.typed) == 1


def test_an_agent_that_answers_the_nudge_is_not_ended(world: Any) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    minutes(world, 31)
    assert len(backend.typed) == 1
    backend.below = tmux.WAITING  # it read the line and runs its wait loop again
    minutes(world, 30)
    assert backend.terminated == [] and len(backend.typed) == 1


def test_the_owners_minutes_apply_and_bad_ones_fall_back(world: Any) -> None:
    sup, backend, _, _, _ = world
    health = {"settings": {"hang_after_minutes": 5, "reply_within_minutes": True}}
    interactive(world, health=health)
    minutes(world, 4)
    assert backend.typed == []
    minutes(world, 1)
    assert len(backend.typed) == 1  # 5 minutes, the owner's
    minutes(world, 9)
    assert backend.terminated == []  # `True` is no number of minutes: the default 10
    minutes(world, 1)
    assert backend.terminated == [SESSION]


def test_a_supervised_placement_has_no_idle_check(world: Any) -> None:
    sup, backend, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement(health=HEALTH)])
    settle(sup)
    minutes(world, 60)
    assert backend.typed == [] and backend.terminated == []


def test_a_stop_during_the_idle_end_is_a_stop(world: Any) -> None:
    sup, backend, reports, _, _ = world
    interactive(world)
    minutes(world, 30 + 10)
    assert backend.terminated == [SESSION]
    sup.update([placement(mode="interactive", health=HEALTH, desired="stopped")])
    sup.tick()
    backend.exit(SESSION, 143)
    sup.tick()
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)
    assert not sup.records["plc-0003"].resume


def test_ps_lines_find_a_wait_below_the_pane_only() -> None:
    listing = (
        "  100     1 /usr/bin/claude --settings x\n"
        "  200   100 /bin/bash -c maity wait --timeout 540\n"
        "  300   200 /home/a/.venv/bin/python /home/a/.venv/bin/maity wait --one\n"
        "  400     1 /usr/bin/python -m maity wait\n"  # another session's
        "  500   100 /usr/bin/grep maity-wait\n"
    )
    assert tmux.waits_below(listing, 100)
    assert not tmux.waits_below(listing, 500)
    assert tmux.below(listing, 100) == tmux.WAITING
    assert tmux.below("  100     1 claude\n  600   100 /bin/sh -c sleep 900\n", 100) == tmux.WORKING
    assert tmux.below("  100     1 claude\n  600     1 other\n", 100) == tmux.IDLE
    sock = "UNIX-LISTEN:/tmp/claude-http-0123456789abcdef.sock,fork,reuseaddr TCP:localhost:3128"
    bridge = f"  700   100 socat {sock}\n"
    assert tmux.below(f"  100     1 claude\n{bridge}", 100) == tmux.IDLE  # the sandbox's own
    assert tmux.below(f"  100     1 claude\n{bridge}  800   100 bwrap -- sh\n", 100) == tmux.WORKING
    assert not tmux.is_helper("socat TCP-LISTEN:8080 TCP:x:1") and not tmux.is_helper("")
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/app.sock,fork EXEC:./server")  # the agent's
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-project/app.sock,fork EXEC:cat")
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-myapp.sock,fork EXEC:cat")
    # a well-named listener that is no proxy bridge is a tool (v5vp's review)
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-app-prod.sock,fork EXEC:/bin/cat")
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-http-0123abcd.sock,fork EXEC:/bin/cat")
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-http-0123abcd.sock,fork TCP:db:5432")
    assert not tmux.is_helper(
        "socat UNIX-LISTEN:/tmp/claude-app-0123abcd.sock,fork TCP:localhost:80"
    )
    assert not tmux.is_helper("socat UNIX-LISTEN:/tmp/claude-http-xyz.sock,fork TCP:localhost:80")
    # the runtime's own argv: options follow the port on the target (fkyb's review)
    real = (
        "socat UNIX-LISTEN:/tmp/claude-{}-0123456789abcdef.sock,fork,reuseaddr"
        " TCP:localhost:{},keepalive,keepidle=10,keepintvl=5,keepcnt=3"
    )
    assert tmux.is_helper(real.format("http", 3128)) and tmux.is_helper(real.format("socks", 1080))
    assert (
        tmux.below(f"  100     1 claude\n  700   100 {real.format('http', 3128)}\n", 100) == "idle"
    )
    assert tmux.is_helper(
        "socat UNIX-LISTEN:/tmp/claude-socks-89abcdef01234567.sock,fork TCP:localhost:1080"
    )
    fork = f"  710   700 socat {sock}\n"
    assert tmux.below(f"  100     1 claude\n{bridge}{fork}", 100) == tmux.IDLE  # its own fork
    work = "  720   700 make -j2\n"
    assert tmux.below(f"  100     1 claude\n{bridge}{work}", 100) == tmux.WORKING  # below it
    assert tmux.waits_below(listing, 1) and not tmux.waits_below(listing, 999)
    assert tmux.is_wait("/usr/bin/python3 -m maity wait")
    assert not tmux.is_wait("maity waiting") and not tmux.is_wait("notmaity wait")
    assert not tmux.is_wait("vim maity.wait") and not tmux.is_wait("maity resume")
    assert tmux.is_wait("maity --for agent-b wait --one")
    assert tmux.is_wait("/v/bin/maity --for=agent-b wait")
    assert not tmux.is_wait("maity --for wait") and not tmux.is_wait("maity --for agent-b say")


def test_the_idle_reads_are_tmux_and_ps_calls(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    answers = {"display-message": "1\n", "capture-pane": "> hello\n",
               "ps": "  7     1 sh\n  8     7 maity wait\n"}  # fmt: skip

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        word = next((w for w in answers if w in argv), None)
        return subprocess.CompletedProcess(list(argv), 0, answers.get(word or "", ""), "")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path, run=run)
    session = tmux.Session(SESSION, False, None, 7, "plc-0003", 1)
    assert backend.attached(SESSION) is True
    assert backend.pane_digest(SESSION) == hashlib.sha256(b"> hello\n").hexdigest()
    assert backend.pane_has(SESSION, ("hello", "Open restricted")) == frozenset({"hello"})
    assert calls[-1][-4:] == ["capture-pane", "-p", "-t", f"={SESSION}:"]
    # A whole line only, the spaces around it ignored: "hello" is part of "> hello" here.
    assert backend.pane_lines(SESSION, ("hello", "> hello", "Open restricted")) == frozenset(
        {"> hello"}
    )
    assert calls[-1][-4:] == ["capture-pane", "-p", "-t", f"={SESSION}:"]
    assert backend.activity(session) == tmux.WAITING
    assert backend.activity(replace(session, pid=None)) is None
    backend.type_text(SESSION, "a line; with -t words")
    backend.submit(SESSION)
    assert calls[-2][-4:] == ["-t", f"={SESSION}:", "-l", "a line; with -t words"]
    assert calls[-1][-3:] == ["-t", f"={SESSION}:", "Enter"]


def type_line(backend: tmux.Tmux, line: str) -> None:
    """Type `line` into SESSION's pane and press Enter."""
    backend.type_text(SESSION, line)
    backend.submit(SESSION)


def settle_on(read: Any, want: str) -> Any:
    """`read()` until it gives `want`, for at most 5 s: a real shell takes a moment."""
    seen = read()
    for _ in range(50):
        if seen == want:
            break
        subprocess.run(["sleep", "0.1"], check=False)
        seen = read()
    return seen


@pytest.mark.skipif(shutil.which("tmux") is None or shutil.which("ps") is None,
                    reason="needs tmux and ps")  # fmt: skip
def test_real_tmux_idle_reads(tmp_path: Path) -> None:
    # A long path, so `maity wait` sits past the 80 columns ps cuts at without a terminal.
    fake = tmp_path / ("d" * 120) / "bin" / "maity"
    fake.parent.mkdir(parents=True)
    fake.write_text("#!/bin/sh\nsleep 600\n")
    fake.chmod(0o755)
    socket = tmp_path / "t.sock"
    backend = tmux.Tmux(socket, tmp_path / "tmux.conf", str(tmp_path), "/usr/bin:/bin",
                        tmp_path / "logs")  # fmt: skip
    try:
        backend.start(SESSION, tmp_path, ["sh"], {}, "plc-0003", 1)
        session = backend.sessions()[SESSION]
        assert backend.attached(SESSION) is False
        assert backend.activity(session) == tmux.IDLE  # a shell at its prompt
        before = backend.pane_digest(SESSION)
        type_line(backend, f"{fake} wait --one")
        seen = settle_on(lambda: backend.activity(session), tmux.WAITING)
        assert seen == tmux.WAITING
        assert backend.pane_digest(SESSION) != before
        subprocess.run(["tmux", "-S", str(socket), "send-keys", "-t", SESSION, "C-c"], check=False)
        type_line(backend, "sleep 600")  # a quiet tool: no output, no wait
        assert settle_on(lambda: backend.activity(session), tmux.WORKING) == tmux.WORKING
    finally:
        subprocess.run(["tmux", "-S", str(socket), "kill-server"], check=False)


def test_an_answer_right_after_the_nudge_starts_the_count_again(world: Any) -> None:
    """The pane is measured again once the nudge's line shows, so the agent's answer before
    the next look is a change, not the new baseline."""
    sup, backend, _, _, _ = world
    interactive(world)
    minutes(world, 30)
    assert len(backend.typed) == 1
    backend.screen = f"{backend.screen} ● on it"  # answered before the next look
    minutes(world, 10)
    assert backend.terminated == []  # the answer reset the count
    minutes(world, 21)
    assert len(backend.typed) == 2 and backend.terminated == []  # quiet again: a new nudge


def test_a_line_that_shows_late_is_not_taken_for_an_answer(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stalled screen echoes the nudge only after the short window: Enter waits for the
    next look, which measures the pane first; a session that then does not react is ended."""
    sup, backend, _, _, _ = world
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 30)
    assert len(backend.typed) == 1 and backend.submitted == 0  # Enter waits for the line
    backend.screen = f"{backend.screen}{supervisor.NUDGE_LINE}"  # the echo, a tick late
    minutes(world, 1)
    assert backend.submitted == 1
    minutes(world, 10)
    assert backend.terminated == [SESSION] and len(backend.typed) == 1


def test_a_held_back_line_dropped_by_an_attach_does_not_count(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person attaching before the held-back line's Enter drops it: no Enter is sent and
    it does not count toward `NUDGE_CAP` (fkyb's review: "answered 3 nudges" after zero
    Enters). What the input holds then is the person's: the next nudge types afresh and
    never presses Enter on a draft they left without its own line (fkyb's review)."""
    sup, backend, _, _, _ = world
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 30)
    assert len(backend.typed) == 1 and backend.submitted == 0
    backend.attach = True
    minutes(world, 1)
    backend.attach = False
    assert sup.records["plc-0003"].nudges == 0
    minutes(world, 31)
    assert len(backend.typed) == 2 and backend.terminated == []


def test_a_line_still_not_shown_gets_no_enter(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A line that has not shown by the next look keeps its Enter back, so its own late
    echo never counts as an answer; one that never shows within `reply_within_minutes`
    means the harness took nothing: the session is ended (fkyb's nit)."""
    sup, backend, _, _, _ = world
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 30)
    minutes(world, 5)
    assert backend.submitted == 0 and backend.terminated == []
    minutes(world, 6)
    assert backend.submitted == 0 and backend.terminated == [SESSION]


def test_a_stalled_line_that_shows_later_is_then_measured(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 33)
    assert backend.submitted == 0
    backend.screen = f"{backend.screen}{supervisor.NUDGE_LINE}"  # the echo, three looks late
    minutes(world, 1)
    assert backend.submitted == 1 and sup.records["plc-0003"].nudges == 0  # not answered yet
    minutes(world, 9)
    assert backend.terminated == []  # `reply_within_minutes` runs from its Enter
    minutes(world, 1)
    assert backend.terminated == [SESSION]


def test_a_dropped_line_is_sent_not_typed_twice(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A held-back line dropped by a look the runner cannot read, with nobody attached,
    still sits in the input: the next nudge sends it instead of typing a second copy
    behind it, and the one after that types again (v5vp's and fkyb's reviews)."""
    sup, backend, _, _, _ = world
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 30)
    screen, backend.screen = backend.screen, None  # one unreadable look
    minutes(world, 1)
    backend.screen = screen
    minutes(world, 31)
    assert len(backend.typed) == 1 and backend.submitted == 1  # sent, not typed again
    backend.screen = f"{backend.screen} ● on it"  # answered
    minutes(world, 1)
    minutes(world, 31)
    assert len(backend.typed) == 2  # the next nudge types its line again


@pytest.mark.parametrize("reset", [{"attach": True}, {"screen": None}])
def test_a_reset_after_an_unanswered_nudge_does_not_count(
    world: Any, reset: dict[str, Any]
) -> None:
    """A look the runner cannot use between a nudge's Enter and any reaction (a person
    attached, an unreadable pane) is no answer, and the nudge still waits for one: a
    harness that never reacts is ended `reply_within_minutes` after the Enter, never as
    "answered" (v5vp's review)."""
    sup, backend, _, _, logs = world
    interactive(world)
    minutes(world, 30)
    assert backend.submitted == 1
    saved = {key: getattr(backend, key) for key in reset}
    for key, value in reset.items():
        setattr(backend, key, value)
    minutes(world, 1)
    for key, value in saved.items():
        setattr(backend, key, value)
    minutes(world, 8)
    assert backend.terminated == []
    minutes(world, 1)
    assert backend.terminated == [SESSION] and sup.records["plc-0003"].nudges == 0
    assert any("still not listening" in line for line in logs)


def test_work_started_after_a_nudge_is_an_answer(world: Any) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    minutes(world, 30)
    backend.below = tmux.WORKING  # the agent ran a tool on the nudge
    minutes(world, 1)
    assert sup.records["plc-0003"].nudges == 1


def test_an_answer_after_a_late_line_counts(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The late line's baseline is taken before its Enter, so the answer to it is a change
    (fkyb's delta review: a genuine answer must never become the baseline)."""
    sup, backend, _, _, _ = world
    backend.answer = " ● on it"
    interactive(world)
    monkeypatch.setattr(backend, "type_text", lambda name, line: backend.typed.append((name, line)))
    minutes(world, 30)
    backend.screen = f"{backend.screen}{supervisor.NUDGE_LINE}"
    minutes(world, 11)
    assert backend.submitted == 1 and backend.terminated == []


def test_an_answer_shown_before_the_first_capture_after_enter_counts(world: Any) -> None:
    """The baseline is the pane with the line typed, before Enter: an answer the harness
    shows at once is a change, never part of the baseline (hcrb's delta review)."""
    sup, backend, _, _, _ = world
    backend.answer = " ● on it"
    interactive(world)
    minutes(world, 30)
    assert len(backend.typed) == 1
    minutes(world, 10)
    assert backend.terminated == [] and sup.records["plc-0003"].nudges == 1


def test_answered_nudges_without_a_wait_end_it_at_the_cap(world: Any) -> None:
    """An agent that answers every nudge but never goes back to its wait is not listening:
    after `NUDGE_CAP` answered nudges, its next quiet spell ends it as `hung`/`idle`."""
    sup, backend, reports, _, _ = world
    backend.answer = " ● on it"
    interactive(world)
    minutes(world, 30)
    for n in range(2, supervisor.NUDGE_CAP + 1):
        minutes(world, 31)
        assert len(backend.typed) == n and backend.terminated == [], n
    minutes(world, 31)
    assert backend.terminated == [SESSION] and len(backend.typed) == supervisor.NUDGE_CAP
    backend.exit(SESSION, 143)
    sup.tick()
    assert states(reports)[-1] == ("exited", "hung", "idle")


def test_a_wait_starts_the_answered_nudges_over(world: Any) -> None:
    sup, backend, _, _, _ = world
    backend.answer = " ● on it"
    interactive(world)
    minutes(world, 30)
    minutes(world, 31)
    minutes(world, 1)  # the second answer is seen
    assert sup.records["plc-0003"].nudges == 2
    backend.below = tmux.WAITING  # it went back to its wait loop
    minutes(world, 1)
    assert sup.records["plc-0003"].nudges == 0


def test_an_answer_after_the_first_look_starts_the_count_again(world: Any) -> None:
    sup, backend, _, _, _ = world
    interactive(world)
    minutes(world, 32)
    backend.screen = f"{backend.screen} ● on it"
    minutes(world, 10)
    assert backend.terminated == [] and len(backend.typed) == 1


def hung_round(world: Any) -> None:
    """One idle end with the default times: the nudge after 30 quiet minutes, the end 10
    later, the session's exit."""
    sup, backend, _, _, _ = world
    before = len(backend.terminated)
    minutes(world, 40)
    assert len(backend.terminated) == before + 1
    backend.exit(SESSION, 143)
    sup.tick()


def resumed(world: Any) -> None:
    sup, _, _, clock, _ = world
    clock.now += 60
    settle(sup)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    sup.tick()


def test_idle_ends_in_a_row_reach_their_own_cap(world: Any) -> None:
    """A hung session never ends quickly, and with the default times one idle end takes 40
    minutes, so no `crash_window` holds five of them: idle ends are counted in a row, and
    `crash_cap` of them hold the placement as `failed`, `hung`, `idle` (§15.7)."""
    sup, backend, reports, clock, _ = world
    interactive(world)
    cap = sup.cfg.limits.restart.crash_cap
    assert cap * 40 * 60 > sup.cfg.limits.restart.crash_window  # the case a window misses
    for n in range(1, cap + 1):
        hung_round(world)
        if n < cap:
            assert states(reports)[-1] == ("exited", "hung", "idle"), n
            resumed(world)
    assert states(reports)[-1] == ("failed", "hung", "idle")
    clock.now += 3600
    sup.tick()
    assert len(backend.started) == cap  # held: no start after the cap


def test_a_wait_between_idle_ends_starts_the_row_over(world: Any) -> None:
    sup, backend, reports, _, _ = world
    interactive(world)
    cap = sup.cfg.limits.restart.crash_cap
    for _ in range(cap - 1):
        hung_round(world)
        resumed(world)
    backend.below = tmux.WAITING  # the resumed agent listened for a while
    minutes(world, 5)
    backend.below = tmux.IDLE
    minutes(world, 1)  # quiet from this look on
    for _ in range(cap - 1):
        hung_round(world)
        assert states(reports)[-1] == ("exited", "hung", "idle")
        resumed(world)
    assert len(sup.records["plc-0003"].hung_exits) == cap - 1


def test_a_new_generation_does_not_resume_the_hung_session(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A generation move may change the harness, model or mode: a fresh session (§15.14)."""
    sup, backend, _, _, _ = world
    interactive(world)
    hung_round(world)
    assert sup.records["plc-0003"].resume
    seen: list[bool] = []
    context = sup._context

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(args[-1])
        return context(*args, **kwargs)

    monkeypatch.setattr(sup, "_context", spy)
    sup.update([placement(mode="interactive", health=HEALTH, generation=2)])
    settle(sup)
    assert len(backend.started) == 2 and seen == [False]
    assert sup.records["plc-0003"].hung_exits == []


def test_a_reset_starts_a_fresh_session_and_reports_it(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reset (§15.6): a new generation with `fresh_session`, started without the resume a
    hung end left, logged as a reset, and counted in `sessions` (§15.7)."""
    sup, backend, reports, clock, logs = world
    interactive(world, fresh_session=False)
    assert reports.sent[-1][1]["sessions"] == 1  # the first start of generation 1: fresh
    hung_round(world)
    assert sup.records["plc-0003"].resume
    seen: list[bool] = []
    context = sup._context

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(args[-1])
        return context(*args, **kwargs)

    monkeypatch.setattr(sup, "_context", spy)
    sup.update([placement(mode="interactive", health=HEALTH, generation=2, fresh_session=True)])
    settle(sup)
    assert len(backend.started) == 2 and seen == [False]
    assert any("reset: a fresh session, the last one not resumed" in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()  # `running`: the report after the start carries its count
    last = reports.sent[-1][1]
    assert (last["observed_generation"], last["state"], last["sessions"]) == (2, "running", 1)


def test_an_adopted_session_counts_as_the_resets_fresh_one(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runner restarted inside a reset's generation, before a save of `sessions` reached
    actual.json (or without one): the live session it adopts is the reset's fresh one, so a
    hung end later in that generation resumes it instead of starting fresh again."""
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    backend.live[SESSION] = tmux.Session(SESSION, False, None, 99, "plc-0003", 2)
    sup.update([placement(mode="interactive", health=HEALTH, generation=2, fresh_session=True)])
    sup.tick()
    assert states(reports)[-1] == ("running", "adopted", None)
    rec = sup.records["plc-0003"]
    assert rec.sessions == 1 and reports.sent[-1][1]["sessions"] == 1
    sup.tick()  # the idle check's first look
    hung_round(world)
    assert rec.resume
    seen: list[bool] = []
    context = sup._context

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(args[-1])
        return context(*args, **kwargs)

    monkeypatch.setattr(sup, "_context", spy)
    resumed(world)
    assert seen == [True]  # the adopted session continued, not a second reset


def test_an_unknown_target_reports_the_new_generations_sessions(world: Any) -> None:
    """A generation that names a target the runner lacks fails at once; its report carries
    that generation's count of fresh sessions, none, not the one before it."""
    sup, _, reports, clock, _ = world
    sup.records["plc-0003"] = supervisor.Record(
        generation=1, since=clock.now, sessions=1, reports_sessions=True
    )
    sup.update([placement(generation=2, target="nowhere", fresh_session=True)])
    sup.tick()
    last = reports.sent[-1][1]
    assert (last["state"], last["detail"], last["observed_generation"]) == (
        "failed", "target_unknown", 2
    )  # fmt: skip
    assert last["sessions"] == 0


def test_sessions_go_only_to_a_hub_that_carries_fresh_session(world: Any) -> None:
    """An older hub's placement has no `fresh_session`, and its Strict report model would
    refuse an unknown `sessions`: the runner leaves the field out there."""
    sup, _, reports, _, _ = world
    interactive(world)
    assert reports.sent and all("sessions" not in body for _, body in reports.sent)


# --- the scratch (§15.5) ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _restore_modes(tmp_path: Path) -> Any:
    """Some agy scratch tests leave restrictive directories behind by design; widen
    every directory at teardown so pytest's cleanup of its temporary directory can remove it."""
    yield
    for root, dirs, _files in os.walk(tmp_path, topdown=True):
        for name in dirs:  # top-down: widening a directory lets os.walk then descend into it
            with contextlib.suppress(OSError):
                os.chmod(os.path.join(root, name), 0o700)


def scratch_of(sup: supervisor.Supervisor, pid: str = "plc-0003", project: str = "maity") -> Path:
    assert sup.cfg.local is not None
    return sup.cfg.local.workspaces.resolve() / ".scratch" / project / pid


def former_scratch_of(sup: supervisor.Supervisor, pid: str = "plc-0003") -> Path:
    assert sup.cfg.local is not None
    return sup.cfg.local.workspaces.resolve() / "maity" / ".scratch" / pid


CLOSED = {"id": "plc-0003", "project_id": "maity", "active": False,
          "closed_reason": "deleted"}  # fmt: skip


def test_a_closed_placements_scratch_goes_once_its_session_is_gone(world: Any) -> None:
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    room = scratch_of(sup)
    (room / "venv").mkdir()
    (room / "venv" / "big").write_bytes(b"x" * 5000)
    sup.closed([CLOSED])
    sup.tick()
    assert room.is_dir()  # its session still runs: nothing is taken from under it
    backend.kill("maity_maity_agent-3")
    sup.update([])
    sup.tick()
    assert not room.exists()
    (entry,) = scratch.removals(sup.cfg.state_dir, 10)
    assert entry["placement"] == "plc-0003" and entry["why"] == "closed"
    assert entry["path"] == str(room) and entry["size_bytes"] >= 5000
    assert any("plc-0003: scratch removed on local" in line for line in logs)
    sup.tick()  # removed once, logged once
    assert len(scratch.removals(sup.cfg.state_dir, 10)) == 1


def test_a_target_whose_sessions_were_not_read_keeps_every_scratch(world: Any) -> None:
    sup, *_ = world
    room = scratch_of(sup)
    (room / "tmp").mkdir(parents=True)
    sup.closed([CLOSED])
    sup._clear_scratch(set(), set())  # no target's sessions read in this tick: unknown
    assert room.is_dir() and "plc-0003" not in sup.scratch_cleared
    assert scratch.removals(sup.cfg.state_dir, 10) == []
    sup._clear_scratch(set(), set(sup.targets))  # read, and no session of it: removed
    assert not room.exists() and "plc-0003" in sup.scratch_cleared


def test_a_local_tmux_that_cannot_be_read_keeps_every_scratch(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, *_ = world
    room = scratch_of(sup)
    (room / "tmp").mkdir(parents=True)
    sup.closed([CLOSED])

    def unreadable() -> dict[str, tmux.Session]:
        raise tmux.TmuxError("tmux list-panes failed: lost")

    monkeypatch.setattr(backend, "sessions", unreadable)
    sup.tick()
    assert room.is_dir() and "plc-0003" not in sup.scratch_cleared


def test_a_closed_placement_without_a_scratch_writes_no_removal(world: Any) -> None:
    sup, *_ = world
    sup.closed([CLOSED, {"id": "../x", "project_id": "maity", "active": False},
                {**CLOSED, "id": "plc-0009", "active": True}])  # fmt: skip
    sup.tick()
    assert scratch.removals(sup.cfg.state_dir, 10) == []
    assert sup.scratch_cleared == {"plc-0003"}  # the others are not read as closed ones


@pytest.mark.parametrize("linked", ["scratch", "holder"])
def test_a_scratch_that_is_a_link_is_neither_made_nor_removed(
    world: Any, tmp_path: Path, linked: str
) -> None:
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    room = scratch_of(sup)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "plc-0003").mkdir(parents=True)
    (elsewhere / "plc-0003" / "keep").write_text("not the agents' to lose")
    if linked == "holder":
        room.parent.parent.mkdir(parents=True, exist_ok=True)
        room.parent.symlink_to(elsewhere)
    else:
        room.parent.mkdir(parents=True)
        room.symlink_to(elsewhere / "plc-0003")
    # The start's records are written after the tick's first look at the agents' files, so the
    # target is read (tsk-h4fjmkhd0ghs: left open, the look met one of them being renamed
    # once in CI, the target stayed unread, the close waited and said its line at each tick;
    # the listing left no name out then, tsk-p5d5nza8vkt3).
    key_after_look(sup)
    sup.update([placement()])
    settle(sup)
    ((_, _, env),) = backend.started
    assert "MAITY_SCRATCH" not in env and "TMPDIR" not in env  # started without one
    assert any("no scratch" in line for line in logs)
    assert sup.push_read == {"local"} and sup.push_retry == {}
    backend.kill("maity_maity_agent-3")
    sup.update([])
    sup.closed([CLOSED])
    sup.tick()
    assert sup.scratch_cleared == {"plc-0003"}  # the close is complete in its first tick
    sup.tick()
    assert (elsewhere / "plc-0003" / "keep").exists()
    assert scratch.removals(sup.cfg.state_dir, 10) == []
    assert sum("scratch left on local" in line for line in logs) == 1  # said once


def test_a_close_whose_push_part_waits_comes_again_whole_each_tick_and_completes_after(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the runner does today, known and left as it is: on a target whose agents' files
    are not read (here the look at `agents` gets no answer, as a call on the agents' side
    that failed), the push part of a close waits for the next look, PUSH_RETRY later, and
    until then every tick does the whole close again: a scratch that is a link is said to be
    left at each tick. Nothing is removed twice and nothing behind the link is touched. The
    pass in which the look is answered completes the close, and then it is said no more. A
    close waits the same way for PUSH_RETRY after an end of the agent that failed.

    In CI (tsk-h4fjmkhd0ghs) the target was unread because the listing met a start's rename.
    That no longer leaves it unread: the runner's own listing leaves out a name that went,
    and the one through sudo is made once more (tsk-p5d5nza8vkt3). Doing the rest of the
    close once was tried on #2833 and taken back: its review found ways in which that
    completed a close beside a start still running. The repetition itself is
    tsk-g5rthx7se29f."""
    sup, backend, _, clock, logs = world
    recorded(sup.cfg)
    room = scratch_of(sup)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "plc-0003").mkdir(parents=True)
    (elsewhere / "plc-0003" / "keep").write_text("not the agents' to lose")
    room.parent.mkdir(parents=True)
    room.symlink_to(elsewhere / "plc-0003")
    (target,) = sup.targets.values()
    assert target.agent_files is not None
    silent, there = [True], AsUser.there

    def asked(self: AsUser, path: Path, name_only: bool = False) -> bool | None:
        if silent[0] and path == target.agent_files / "agents":
            return None
        return there(self, path, name_only)

    def said() -> int:
        return sum("scratch left on local" in line for line in logs)

    monkeypatch.setattr(AsUser, "there", asked)
    sup.update([placement()])
    settle(sup)
    assert sup.push_read == set() and sup.push_held == {}
    backend.kill("maity_maity_agent-3")
    sup.update([])
    sup.closed([CLOSED])
    for tick in (1, 2, 3):
        sup.tick()
        assert said() == tick and sup.scratch_cleared == set()  # the whole close, each tick
    silent[0] = False
    clock.now += supervisor.PUSH_RETRY
    sup.tick()  # the look is answered: this pass, the fourth, is the last
    assert said() == 4 and sup.scratch_cleared == {"plc-0003"}
    sup.tick()
    assert said() == 4
    assert (elsewhere / "plc-0003" / "keep").exists()
    assert scratch.removals(sup.cfg.state_dir, 10) == []
    assert sum("could not be listed" in line for line in logs) == 1  # the look: said once


def test_only_the_harnesses_the_runner_opens_it_for_get_a_scratch(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, *_ = world
    target = sup.targets["local"]
    opencode = config.Harness("opencode", ("supervised",), "supervised")
    assert sup._scratch(placement(), opencode, target) is None  # none the runner opens for it
    assert not scratch_of(sup).exists()
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)  # made with the clone, first
    made = sup._scratch(placement(), config.Harness("codex", ("supervised",), "supervised"), target)
    assert made == scratch_of(sup) and (made / "tmp").is_dir()  # codex: beside the clone
    # agy's scratch is under `/tmp` instead, its sandbox being unable to write beside the clone.
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()  # the host-shared writable location ('/tmp') exists already
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    room = sup._scratch(placement(harness="antigravity"), agy, target)
    # The leaf name is the random one the runner chose, recorded for this placement, not
    # the placement id.
    leaf = sup.scratch_names["plc-0003"]
    assert room == workspace.tmp_scratch_of(target.as_user.uid(), leaf)
    assert room is not None and room.name != "plc-0003"
    assert room.parent == (shared_tmp / f"maity-scratch-{target.as_user.uid()}").resolve()
    import stat as _stat

    assert room is not None and (room / "tmp").is_dir()
    assert _stat.S_IMODE(room.stat().st_mode) == 0o700  # the leaf is private
    assert _stat.S_IMODE(room.parent.stat().st_mode) == 0o700  # the parent is 0700, owned


def test_a_placement_without_room_under_its_scratch_gets_a_short_tmpdir_of_its_own(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-0zb9mgzmbwn4: a Claude Code or Codex placement whose scratch's `tmp` leaves no room
    for a socket gets `tmp` in a fresh 0700 leaf under the per-user `/tmp` parent, recorded,
    and removed when the placement closes; none where the scratch's own `tmp` fits, or where
    the leaf would not fit either. (The test's root is long, so the socket limit is raised to
    stand in for the short `/tmp`; the conftest keeps it out of the host's /tmp.)"""
    sup, *_ = world
    target = sup.targets["local"]
    p = placement(harness="codex")
    deep = Path("/") / ("w" * 500) / "maity" / ".scratch" / "plc-0003"
    assert adapters.scratch_tmpdir(deep) is None  # no room under the scratch itself
    assert sup._tmpdir(p, deep, target) is None  # nor under this test's long root, as it is
    # 400 bytes: room under the test's root (well below that), still none under `deep`.
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 400)
    assert adapters.scratch_tmpdir(deep) is None
    assert sup._tmpdir(p, Path("/srv/ws/maity/.scratch/plc-0003"), target) is None  # it fits
    tmpdir = sup._tmpdir(p, deep, target)
    assert tmpdir is not None and tmpdir.name == "tmp" and tmpdir.is_dir()
    leaf = tmpdir.parent
    parent = workspace.TMP_SCRATCH_ROOT.resolve() / f"maity-scratch-{target.as_user.uid()}"
    assert leaf.parent == parent and leaf.name == sup.scratch_names["plc-0003"]
    assert stat.S_IMODE(leaf.stat().st_mode) == 0o700
    # A restart whose old leaf cannot be removed (once) still gets a fresh leaf, and the old one
    # is kept on record, saved, and removed at the close (review A1769): nothing is orphaned.
    real_remove = scratch.tmp_remove

    def fails(path: Path, as_user: Any) -> int | None:
        raise OSError("busy")

    monkeypatch.setattr(scratch, "tmp_remove", fails)
    again = sup._tmpdir(p, deep, target)
    assert again is not None and again.parent != leaf and leaf.exists()
    assert sup.scratch_stale["plc-0003"] == [leaf.name]
    assert state.load_state(sup.cfg.state_dir, name=supervisor.TMP_STALE_FILE) == {
        "plc-0003": [leaf.name]
    }
    monkeypatch.setattr(scratch, "tmp_remove", real_remove)
    assert sup._remove_stale(p, target) and not leaf.exists()
    assert "plc-0003" not in sup.scratch_stale
    assert sup._remove_tmpdir(p, target) and not again.parent.exists()
    # agy's leaf is its scratch, removed with it, not here.
    agy = placement(harness="antigravity")
    assert sup._remove_tmpdir(agy, target)


def test_a_stop_between_the_two_record_writes_loses_no_leaf(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review A1769 delta: a restart that cannot remove the old leaf moves it to the stale
    record; the stale record is written before the names record, so a stop between the two
    writes still finds the old leaf at the next start (it is then in both records)."""
    sup, *_ = world
    target = sup.targets["local"]
    p = placement(harness="codex")
    deep = Path("/") / ("w" * 500) / "maity" / ".scratch" / "plc-0003"
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 400)
    first = sup._tmpdir(p, deep, target)
    assert first is not None
    old = first.parent
    real_remove, real_save = scratch.tmp_remove, state.save_state

    def fails(path: Path, as_user: Any) -> int | None:
        raise OSError("busy")

    class Stop(Exception):
        pass

    def stops_after_the_stale_record(state_dir: Path, data: Any, name: str) -> Any:
        written = real_save(state_dir, data, name)
        if name == supervisor.TMP_STALE_FILE:
            raise Stop  # the process ends between the two writes
        return written

    monkeypatch.setattr(scratch, "tmp_remove", fails)
    monkeypatch.setattr(state, "save_state", stops_after_the_stale_record)
    with pytest.raises(Stop):
        sup._tmpdir(p, deep, target)
    monkeypatch.setattr(state, "save_state", real_save)
    monkeypatch.setattr(scratch, "tmp_remove", real_remove)
    sup.scratch_names, sup.scratch_stale = {}, {}
    sup.load()  # the next start reads the records from disk
    known = [*sup.scratch_stale.get("plc-0003", []), sup.scratch_names.get("plc-0003")]
    assert old.name in known
    assert sup._remove_stale(p, target) and sup._remove_tmpdir(p, target)
    assert not old.exists()


def test_the_agy_scratch_is_made_fresh_at_each_start_and_removed_when_closed(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, logs = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    sup.cfg.harnesses["antigravity"] = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]
    agy = sup.cfg.harnesses["antigravity"]
    room = sup._scratch(placement(harness="antigravity"), agy, target)
    assert room is not None
    (room / "tmp" / "review.json").write_bytes(b"x" * 2000)  # a prior run's leftovers
    again = sup._scratch(placement(harness="antigravity"), agy, target)  # a restart
    # A restart removes the old leaf and makes one with a fresh, random name, so nothing
    # carries across and the old path is gone.
    assert again is not None and again != room and not room.exists()
    assert (again / "tmp").is_dir() and not (again / "tmp" / "review.json").exists()
    assert sup.scratch_names["plc-0003"] == again.name
    # The per-user parent is outside the workspaces root, so the closed-placement sweep removes
    # the `/tmp` scratch by the recorded leaf name, not beside the clone.
    sup.closed([{"id": "plc-0003", "project_id": "maity", "active": False,
                 "closed_reason": "deleted", "harness": "antigravity"}])  # fmt: skip
    sup._clear_scratch(set(), set(sup.targets))
    assert not again.exists() and "plc-0003" in sup.scratch_cleared
    assert "plc-0003" not in sup.scratch_names  # its recorded leaf is gone with it
    (entry,) = scratch.removals(sup.cfg.state_dir, 10)
    assert entry["path"] == str(again) and entry["why"] == "closed"


def test_two_agy_placements_get_different_random_leaf_names(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, *_ = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]
    first = sup._scratch(placement(n=3, harness="antigravity"), agy, target)
    second = sup._scratch(placement(n=4, harness="antigravity"), agy, target)
    assert first is not None and second is not None
    # Different placements of the same user get different names, neither a placement id.
    assert first.name != second.name
    assert first.name not in ("plc-0003", "plc-0004") and second.name != "plc-0004"
    assert sup.scratch_names == {"plc-0003": first.name, "plc-0004": second.name}
    # Each resolves to its own recorded scratch; the parent is shared.
    assert sup._scratch_location(placement(n=3, harness="antigravity"), target) == (first, True)
    assert first.parent == second.parent


def test_the_recorded_agy_leaf_name_survives_a_runner_restart(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, reports, clock, logs = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]
    room = sup._scratch(placement(harness="antigravity"), agy, target)
    assert room is not None
    sup.save()  # the leaf name is persisted
    # A fresh supervisor (the runner restarted) reads the recorded names back.
    other = supervisor.Supervisor(
        sup.cfg, backend, reports, logs.append, sup.probes, now=clock, rand=lambda: 0.5
    )
    other.targets = sup.targets
    other.load()
    assert other.scratch_names == {"plc-0003": room.name}
    p = placement(harness="antigravity")
    assert other._scratch_location(p, target) == (room, True)
    other.closed([{"id": "plc-0003", "project_id": "maity", "active": False,
                   "closed_reason": "deleted", "harness": "antigravity"}])  # fmt: skip
    other._clear_scratch(set(), set(other.targets))
    assert not room.exists() and "plc-0003" in other.scratch_cleared


def test_a_closed_agy_placement_is_swept_after_its_harness_leaves_config(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep decides from the placement's own recorded harness, not an active config entry,
    so a placement closed after antigravity was taken out of the configuration is still swept."""
    sup, *_ = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    sup.cfg.harnesses["antigravity"] = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]
    room = sup._scratch(placement(harness="antigravity"), sup.cfg.harnesses["antigravity"], target)
    assert room is not None and room.exists()
    del sup.cfg.harnesses["antigravity"]  # antigravity is taken out of the configuration
    sup.closed([{"id": "plc-0003", "project_id": "maity", "active": False,
                 "closed_reason": "deleted", "harness": "antigravity"}])  # fmt: skip
    sup._clear_scratch(set(), set(sup.targets))
    assert not room.exists() and "plc-0003" in sup.scratch_cleared


def test_the_agy_scratch_is_none_where_the_uid_is_unknown(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, logs = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)

    def no_uid(self: Any) -> int:
        raise OSError("a /tmp scratch is not made on an ssh host")

    monkeypatch.setattr(type(sup.targets["local"].as_user), "uid", no_uid)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    assert sup._scratch(placement(harness="antigravity"), agy, sup.targets["local"]) is None
    assert any("no scratch on local" in line for line in logs)


def test_a_scratch_that_cannot_be_made_or_only_through_a_link_is_none(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, logs = world
    target = sup.targets["local"]
    codex = config.Harness("codex", ("supervised",), "supervised")
    project = sup.cfg.local.workspaces.resolve() / ".scratch" / "maity"
    elsewhere = sup.cfg.local.workspaces.resolve().parent / "elsewhere"
    elsewhere.mkdir(parents=True)
    project.parent.mkdir(parents=True, exist_ok=True)
    project.symlink_to(elsewhere)  # the project's directory in the holder is a link
    assert sup._scratch(placement(), codex, target) is None
    assert not (elsewhere / "plc-0003").exists()
    assert any("no scratch: a directory on the way" in line for line in logs)
    project.unlink()

    def fails(path: Path, as_user: Any = None) -> None:
        raise OSError("usage: maity runner: invalid choice: 'scratchop'")

    monkeypatch.setattr(scratch, "make", fails)  # a host whose maity has no scratchop yet
    assert sup._scratch(placement(), codex, target) is None
    assert any("no scratch on local: usage" in line for line in logs)


def test_a_scratch_holder_that_is_not_the_agents_refuses_the_start(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-c7zzd440x8pn: the holder `<root>/.scratch` is checked at every start; a link (or a
    directory another user holds) refuses the start, since a sandbox denies it to keep the
    other scratches out, and nothing is made through it."""
    sup, *_ = world
    target = sup.targets["local"]
    codex = config.Harness("codex", ("supervised",), "supervised")
    root = sup.cfg.local.workspaces.resolve()
    root.mkdir(parents=True, exist_ok=True)
    (tmp_path / "elsewhere").mkdir()
    (root / ".scratch").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(workspace.Refused) as refused:
        sup._scratch(placement(), codex, target)
    assert refused.value.reason == "harness_refused" and refused.value.detail is None
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_a_holder_that_cannot_be_made_refuses_the_start(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The security leg's P3 (A2047): a holder that fails to be made for an ordinary reason
    (a full disk, a lost ssh connection, no answer) refuses the start as a link does, since
    a session started without the holder has no holder deny, so a scratch made later would
    stay readable from it. Only an ssh host without the op falls back (Unsupported)."""
    sup, *_ = world
    target = sup.targets["local"]
    codex = config.Harness("codex", ("supervised",), "supervised")
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []

    def full(root: Path, holder: Path, as_user: Any = None) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(scratch, "make_holder", full)
    monkeypatch.setattr(scratch, "make", lambda path, as_user=None: made.append(path))
    with pytest.raises(workspace.Refused) as refused:
        sup._scratch(placement(), codex, target)
    assert refused.value.reason == "harness_refused" and made == []
    assert "No space left" in (refused.value.why or "")

    def lost(root: Path, holder: Path, as_user: Any = None) -> None:
        raise subprocess.TimeoutExpired(["ssh"], 30)

    monkeypatch.setattr(scratch, "make_holder", lost)
    with pytest.raises(workspace.Refused):
        sup._scratch(placement(), codex, target)
    assert made == []


def test_a_host_without_the_holder_op_keeps_the_former_layout(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ssh host whose `maity` predates the holder op (scratchop.Unsupported) keeps the
    per-project layout and its per-project denies (the security leg's condition 4)."""
    sup, *_ = world
    target = sup.targets["local"]
    codex = config.Harness("codex", ("supervised",), "supervised")
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)

    def unsupported(root: Path, holder: Path, as_user: Any = None) -> None:
        raise scratchop.Unsupported("host maity has no holder op")

    asked: list[Path] = []  # the old host's own `make`, which takes the former shape

    monkeypatch.setattr(scratch, "make_holder", unsupported)
    monkeypatch.setattr(scratch, "make", lambda path, as_user=None: asked.append(path))
    made = sup._scratch(placement(), codex, target)
    assert made == former_scratch_of(sup) and asked == [made]
    assert adapters.scratch_holder(made) == made.parent  # its project's `.scratch` is denied


def test_a_former_scratch_is_measured_and_removed_with_its_placement(world: Any) -> None:
    """A placement that still runs on the former layout: its scratch is measured, and goes
    when the placement closes, beside any in the holder; the holder's project directory stays."""
    sup, backend, *_ = world
    recorded(sup.cfg)
    former = former_scratch_of(sup)
    (former / "tmp").mkdir(parents=True)
    (former / "tmp" / "evidence").write_bytes(b"f" * 2000)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    shutil.rmtree(scratch_of(sup))  # as if the placement still ran from before the holder
    rec.sized_at = rec.size_tried_at = None
    sup._measure([placement()], 1e9)
    assert rec.scratch_bytes is not None and rec.scratch_bytes >= 2000  # the former one counts
    only_former = rec.scratch_bytes
    # Restarted into the holder, the former one still there until the close: both count, as
    # gc keeps both (A2046).
    scratch_of(sup).mkdir()
    (scratch_of(sup) / "evidence").write_bytes(b"h" * 3000)
    rec.sized_at = rec.size_tried_at = None
    sup._measure([placement()], 1e9)
    assert rec.scratch_bytes is not None and rec.scratch_bytes >= only_former + 3000
    backend.kill("maity_maity_agent-3")
    sup.update([])
    sup.closed([CLOSED])
    sup.tick()
    assert not former.exists() and not scratch_of(sup).exists()
    assert scratch_of(sup).parent.is_dir()  # the project's directory in the holder stays
    paths = {e["path"] for e in scratch.removals(sup.cfg.state_dir, 10)}
    assert str(former) in paths


def test_a_host_on_the_former_layout_finishes_the_close_cleanup(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviews of #2112 (A2045, A2055): a host whose `maity` answers it has no holder op
    keeps the former layout, and its older `scratchop` cannot read a holder path, so the close
    asks it only for the former scratch and the placement counts as cleared, even with a
    holder left from a newer helper: the host's answer decides, not what exists."""
    sup, *_ = world
    former = former_scratch_of(sup)
    (former / "tmp").mkdir(parents=True)
    (sup.cfg.local.workspaces.resolve() / ".scratch").mkdir()  # a downgraded helper left it
    asked: list[Path] = []
    real = scratch.remove

    def no_op(root: Path, holder: Path, as_user: Any = None) -> None:
        raise scratchop.Unsupported("host maity has no holder op")

    def old_host(path: Path, as_user: Any = None) -> int | None:
        asked.append(path)
        if path.parent.parent.name == ".scratch":  # the holder shape: unknown to the old op
            raise OSError("usage: scratchop: not a placement's scratch")
        return real(path, as_user)

    monkeypatch.setattr(scratch, "make_holder", no_op)
    monkeypatch.setattr(scratch, "remove", old_host)
    sup.closed([CLOSED])
    sup._clear_scratch(set(), set(sup.targets))
    assert asked == [former] and not former.exists() and "plc-0003" in sup.scratch_cleared


def test_the_close_and_the_sizes_make_no_holder_and_clear_without_one(world: Any) -> None:
    """The review of #2112 (A2068): with no workspaces root yet, or a root without the holder,
    the host has answered that no scratch can be in a holder: the close clears the placement
    (no retry for ever), and neither the close nor the sizes make `.scratch` there."""
    sup, *_ = world
    target = sup.targets["local"]
    root = sup.cfg.local.workspaces.resolve()
    assert not root.exists()
    assert sup._host_layout(target) == "none"
    sup.closed([CLOSED])
    sup._clear_scratch(set(), set(sup.targets))
    assert "plc-0003" in sup.scratch_cleared and not root.exists()
    root.mkdir(parents=True)
    former = former_scratch_of(sup)
    (former / "tmp").mkdir(parents=True)
    (former / "tmp" / "evidence").write_bytes(b"f" * 1000)
    assert sup._host_layout(target) == "none"
    recorded(sup.cfg)
    sup.records["plc-0003"] = supervisor.Record(state="running", target="local")
    sup._measure([placement()], 1e9)
    assert sup.records["plc-0003"].scratch_bytes is not None  # the former one is measured
    assert not (root / ".scratch").exists()  # and no holder was made for it
    # A link at the holder's name is never followed and counts as there (A2073): the holder op
    # refuses it, so it is `holder` (a removal through it refuses itself), not `none` or
    # `unknown`, even where it points into a directory nobody can search.
    (root / ".scratch").symlink_to(root / "nowhere" / "below")
    assert sup._host_layout(target) == "holder"
    assert not (root / "nowhere").exists()


def test_a_host_that_does_not_answer_keeps_the_placement_uncleared(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review of #2112 (A2055): with no answer to the holder op (an ssh transport failure,
    exit 255) the layout is unknown, so the placement is not counted as cleared, and the next
    pass, with an answer, asks for the holder's scratch too and clears it."""
    sup, _, _, _, logs = world
    room, former = scratch_of(sup), former_scratch_of(sup)
    (room / "tmp").mkdir(parents=True)
    (former / "tmp").mkdir(parents=True)
    real_holder = scratch.make_holder

    def lost(root: Path, holder: Path, as_user: Any = None) -> None:
        raise OSError("ssh: connect to host h: exit 255")

    monkeypatch.setattr(scratch, "make_holder", lost)
    sup.closed([CLOSED])
    sup._clear_scratch(set(), set(sup.targets))
    assert "plc-0003" not in sup.scratch_cleared and room.is_dir()  # kept for an unknown
    sup._clear_scratch(set(), set(sup.targets))  # the cause is logged once (A2069)
    said = [line for line in logs if "scratch layout there cannot be told" in line]
    assert len(said) == 1 and "exit 255" in said[0]
    monkeypatch.setattr(scratch, "make_holder", real_holder)
    sup._clear_scratch(set(), set(sup.targets))
    assert "plc-0003" in sup.scratch_cleared and not room.exists() and not former.exists()


def test_a_start_in_the_holder_names_claude_placements_still_on_the_former_layout(
    world: Any,
) -> None:
    """The window the security leg bounds: a Claude Code placement started before the holder
    denies only the per-project `.scratch` it knew, so a scratch made in the holder stays
    readable from it until it is restarted. A start in the holder logs those placements by id,
    once per change, so an operator can check the window is closed (condition 1)."""
    sup, _, _, _, logs = world
    target = sup.targets["local"]
    codex = config.Harness("codex", ("supervised",), "supervised")
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    old = placement(harness="claude-code")
    (former_scratch_of(sup) / "tmp").mkdir(parents=True)
    # plc-0005: restarted after the upgrade, so in the holder, its former scratch still there
    # until its close; plc-0006: an adopted older session with no scratch at all (A2045).
    restarted, bare = placement(n=5, harness="claude-code"), placement(n=6, harness="claude-code")
    (former_scratch_of(sup, "plc-0005") / "tmp").mkdir(parents=True)
    sup.update([old, placement(n=4), restarted, bare])
    sup.records["plc-0003"] = supervisor.Record(state="running", target="local")
    sup.records["plc-0005"] = supervisor.Record(
        state="running", target="local", scratch_layout="holder"
    )
    sup.records["plc-0006"] = supervisor.Record(state="running", target="local")
    made = sup._scratch(placement(n=4), codex, target)
    assert made == scratch_of(sup, "plc-0004")
    lines = [line for line in logs if "still run on the former layout" in line]
    assert len(lines) == 1 and "plc-0003" in lines[0] and "plc-0006" in lines[0]
    assert "plc-0005" not in lines[0]
    sup._scratch(placement(n=4), codex, target)  # nothing changed: not logged again
    assert sum("still run on the former layout" in line for line in logs) == 1
    assert supervisor.scratch_layout(made) == "holder"
    assert supervisor.scratch_layout(former_scratch_of(sup)) == "former"
    assert supervisor.scratch_layout(None) is None


def test_a_scratch_too_deep_for_a_pg_socket_is_said_in_the_log(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 20)  # no scratch path fits under it
    sup.update([placement()])
    settle(sup)
    ((_, argv, env),) = backend.started
    assert "MAITY_PG_DIR" not in env and "MAITY_RUN_SLOTS_DIR" in env
    assert "maity_runner.pgenv" not in argv  # no cluster for it: started without pgenv
    assert sum("plc-0003: no MAITY_PG_DIR" in line for line in logs) == 1


def test_a_start_hides_every_other_placements_scratch_but_not_its_own(world: Any) -> None:
    """tsk-w7qtcbzcshn9 (security review of #2032): the other placements' scratch goes into
    the private paths, which become Claude Code's denyRead and denyWrite."""
    sup, *_ = world
    recorded(sup.cfg)
    target = sup.targets["local"]
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    codex = config.Harness("codex", ("supervised",), "supervised")
    own = sup._scratch(placement(), codex, target)
    other = sup._scratch(placement(n=4), codex, target)
    assert own is not None and other is not None
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    private = sup._private(target, place, own)
    assert other in private and own not in private and own.parent not in private
    # The test clusters' password holder: made before the settings, and private to every
    # session from its start, its own placement's included (the session never reads it).
    stub = config.Harness("stub", ("supervised",), "supervised")
    ctx = sup._context(placement(), stub, place, target, scratch=own)
    holder = sup.cfg.local.workspaces.resolve() / ".maity-pg"
    assert holder in ctx.private and other in ctx.private and own not in ctx.private
    assert _stat_mode(holder) == 0o700
    if adapters.pg_dir(own) is not None:
        assert ctx.pg_pass == holder / "plc-0003"
    claude = replace(ctx, sandbox=True, harness=config.Harness("claude-code", ("supervised",),
                                                               "supervised"))  # fmt: skip
    filesystem = adapters.claude_settings(claude)["sandbox"]["filesystem"]
    assert str(holder) in filesystem["denyRead"] and str(holder) in filesystem["denyWrite"]
    # tsk-07dwr3t80rg0, tsk-c7zzd440x8pn: the holder of every scratch, `<root>/.scratch`, is
    # denied for reading only, and only the own scratch is opened again. A scratch made after
    # this start lies under it: in the same project (plc-0005), and in a project that had no
    # scratch at all when this session started (`late`, plc-0006). Before the holder that last
    # one was in no deny of an earlier session.
    holder_dir = sup.cfg.local.workspaces.resolve() / ".scratch"
    assert own.parent.parent == holder_dir
    assert str(holder_dir) in filesystem["denyRead"]
    assert str(holder_dir) not in filesystem["denyWrite"]
    # tsk-667qbcp9ea4e: the clone is opened again too, under the root denied for reading.
    assert filesystem["allowRead"] == [str(place.repo), str(own)]
    assert filesystem["allowWrite"] == [str(own)]
    later = sup._scratch(placement(n=5), codex, target)
    assert later is not None and later.parent == own.parent and later not in ctx.private
    late = sup._scratch(placement(n=6, project_id="late"), codex, target)
    assert late is not None and late.is_relative_to(holder_dir) and late not in ctx.private
    assert not any(late.is_relative_to(p) for p in [own, *map(Path, filesystem["allowRead"])])
    toml = adapters.codex_config(replace(ctx, harness=codex, sandbox=True))
    assert ".maity-pg" not in toml  # under the hidden root, never opened again


def test_a_claude_code_placement_gets_no_password_file(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude Code's sandbox refuses the cluster's Unix socket (a probe on #2032): the runner
    draws no password file for it and logs no socket-length line, while the holder is still
    made and denied to it as to every session. Codex keeps its file where the socket fits."""
    sup, _, _, _, logs = world
    recorded(sup.cfg)
    target = sup.targets["local"]
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    claude = config.Harness("claude-code", ("supervised",), "supervised")
    codex = config.Harness("codex", ("supervised",), "supervised")
    own = sup._scratch(placement(), claude, target)
    assert own is not None
    monkeypatch.setattr(adapters, "pg_dir", lambda scratch: own / "pg")  # the socket fits
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    holder = sup.cfg.local.workspaces.resolve() / ".maity-pg"
    ctx = sup._context(placement(), claude, place, target, scratch=own)
    assert ctx.pg_pass is None and holder in ctx.private
    assert _stat_mode(holder) == 0o700 and not (holder / "plc-0003").exists()
    assert not any("no MAITY_PG_DIR" in line for line in logs)
    other = sup._scratch(placement(n=4), codex, target)
    ctx = sup._context(placement(n=4), codex, place, target, scratch=other)
    assert ctx.pg_pass is not None and ctx.pg_pass == holder / "plc-0004"
    assert ctx.pg_pass.is_file()


def test_a_codex_and_a_claude_code_placement_get_a_temp_leaf_of_their_own(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no room under the scratch, a Codex placement (tsk-0zb9mgzmbwn4) and a Claude Code
    one (tsk-k7svzz2p4v7y) each get their own 0700 leaf, whose `tmp` is their TMPDIR. A harness
    that hides nothing (stub) is given no parent, so no leaf."""
    sup, *_ = world
    recorded(sup.cfg)
    target = sup.targets["local"]
    sup.cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    deep = Path("/") / ("w" * 500) / "maity" / ".scratch" / "plc-0003"  # no room under it
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 400)  # room under the test's root
    claude = config.Harness("claude-code", ("supervised",), "supervised")
    codex = config.Harness("codex", ("supervised",), "supervised")
    stub = config.Harness("stub", ("supervised",), "supervised")
    ctx = sup._context(placement(), claude, place, target, scratch=deep)
    assert ctx.tmpdir is not None and ctx.tmpdir.is_dir()
    assert _stat_mode(ctx.tmpdir.parent) == 0o700
    ctx = sup._context(placement(n=4), codex, place, target, scratch=deep)
    assert ctx.tmpdir is not None and ctx.tmpdir.is_dir()
    assert sup._context(placement(n=5), stub, place, target, scratch=deep).tmpdir is None


def test_a_start_without_a_private_tmpdir_fails_closed(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-k7svzz2p4v7y: where adapters.private_tmpdir_refusal gives a reason, the start is
    refused, not launched: `harness_refused` with no detail (a closed contract list, §15.7),
    no crash count, and the reason in the runner's log. The rule itself is tested in
    test_adapters; here a stub placement stands in, the rule made to refuse it."""
    sup, backend, reports, _, logs = world
    recorded(sup.cfg)
    monkeypatch.setattr(adapters, "private_tmpdir_refusal", lambda ctx: "no private TMPDIR: x")
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", None)
    assert not rec.crashes and backend.started == []
    assert any("no private TMPDIR: x" in line for line in logs)
    assert all(b["detail"] is None for _, b in reports.sent)


def test_a_start_without_a_denied_scratch_holder_fails_closed(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review of #2112 (A2045): where adapters.scratch_refusal gives a reason (a sandboxed
    Claude Code placement whose scratch could not be made below a good holder), the start is
    refused like a missing private TMPDIR, so no session runs without the holder deny. The rule
    itself is tested in test_adapters; a stub placement stands in here."""
    sup, backend, reports, _, logs = world
    recorded(sup.cfg)
    monkeypatch.setattr(adapters, "scratch_refusal", lambda ctx: "no scratch could be made: x")
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", None)
    assert not rec.crashes and backend.started == []
    assert any("no scratch could be made: x" in line for line in logs)


def _claude_start(sup: supervisor.Supervisor, n: int = 3) -> adapters.Context:
    """The context of a sandboxed Claude Code start of placement `n`, as `_start` builds it."""
    target = sup.targets["local"]
    claude = config.Harness("claude-code", ("supervised",), "supervised")
    place = workspace.locate(sup.cfg.local.workspaces, "maity", f"agent-{n}")  # type: ignore[union-attr]
    own = sup._scratch(placement(n=n), claude, target)
    ctx = sup._context(placement(n=n), claude, place, target, scratch=own)
    return replace(ctx, sandbox=True, binary="/usr/bin/claude")


def test_a_claude_code_start_hides_the_workspaces_root_and_opens_its_own_directories(
    world: Any,
) -> None:
    """tsk-667qbcp9ea4e: the start's context names the workspaces root resolved and the
    agents' home, and its settings deny the root for reading, open the clone and the scratch
    again, and deny the clone's own state directory last. A clone made after the settings were
    built, in the same project or a new one, lies under a denied path and under none opened."""
    sup, *_ = world
    recorded(sup.cfg)
    recorded(sup.cfg, n=4)
    root = sup.cfg.local.workspaces.resolve()
    ctx = _claude_start(sup)
    assert ctx.workspaces == root and ctx.agents_home == sup.targets["local"].agents_home
    assert adapters.root_refusal(ctx) is None
    filesystem = adapters.claude_settings(ctx)["sandbox"]["filesystem"]
    deny = filesystem["denyRead"]
    own_state = str(ctx.clone / ".git" / "maity")
    other_state = str(root / "maity" / "agent-4" / ".git" / "maity")
    assert deny[0] == str(root) and deny[-1] == own_state and other_state in deny
    assert str(root) not in filesystem["denyWrite"] and own_state in filesystem["denyWrite"]
    assert filesystem["allowRead"] == [str(ctx.clone), str(ctx.scratch)]
    late = recorded(sup.cfg, n=5).path  # made after the settings were built
    new_project = root / "late" / "agent-1"
    assert str(late / ".git" / "maity") not in deny  # no entry by name: the root's covers it
    for path in (late, late / ".git" / "maity", new_project, new_project / ".git" / "maity"):
        assert any(path.is_relative_to(p) for p in deny), path
        opened = [*filesystem["allowRead"], *filesystem["allowWrite"]]
        assert not any(path.is_relative_to(p) for p in opened), path


def test_the_start_asks_about_the_login_for_github_and_never_for_gitlab(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start's own decision (`_context`), on one sandboxed Claude Code placement of one
    repository, which only the runner's `[forges]` makes GitLab's or leaves GitHub's. The
    anonymous check is the real one, counted at the `git ls-remote` it runs, which answers
    as told. GitLab: not asked at all, whatever the answer would be, its own state logged, gh's
    login directory denied for reading and writing; without the sandbox, nothing asked, logged
    or denied. GitHub: asked once; public, the state logged and the directory denied; private,
    the state logged and the directory in no deny list."""
    if shutil.which("git") is None:
        pytest.skip("no git")
    sup, _, _, _, logs = world
    recorded(sup.cfg)
    target = sup.targets["local"]
    claude = config.Harness("claude-code", ("supervised",), "supervised")
    view = supervisor.GateView(capabilities.Probe("/usr/bin/claude", "2.1.325", None), True, False)
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    p = placement(harness="claude-code")
    p["workspace"] = {**p["workspace"], "repository": "https://git.example.org/acme/widget"}
    own = sup._scratch(p, claude, target)
    login = Path.home() / ".config" / "gh"
    real_run = subprocess.run
    probes: list[list[str]] = []
    answer = {"code": 0}  # 0: it answers, public; 128: it does not, private

    def run(command: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(command, list) and "ls-remote" in command:
            probes.append(command)
            return subprocess.CompletedProcess(command, answer["code"], b"", b"")
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(adapters, "answers_anonymously", REAL_ANSWERS_ANONYMOUSLY)
    monkeypatch.setattr(subprocess, "run", run)
    gitlab = (("git.example.org", "gitlab"),)

    def start(
        forges: tuple[tuple[str, str], ...], code: int = 0, shown: supervisor.GateView = view
    ) -> tuple[adapters.Context, dict[str, Any]]:
        del probes[:], logs[:]
        answer["code"] = code
        sup.cfg = replace(sup.cfg, forges=forges)
        ctx = sup._context(p, claude, place, target, view=shown, scratch=own)
        assert adapters.pushed_repository("claude-code", ctx.placement)
        return ctx, adapters.claude_settings(ctx)

    def denied(settings: dict[str, Any]) -> bool:
        filesystem = settings["sandbox"]["filesystem"]
        found = [str(login) in filesystem[name] for name in ("denyRead", "denyWrite")]
        assert found[0] is found[1]
        if not found[0]:  # nor through a directory above it
            for name in ("denyRead", "denyWrite"):
                assert not any(login.is_relative_to(path) for path in filesystem[name])
        return found[0]

    def said() -> list[str]:
        return [line for line in logs if "forge login" in line]

    for code in (0, 128):  # GitLab: hidden whether the repository would answer or not
        ctx, settings = start(gitlab, code)
        assert ctx.sandbox and ctx.forge == "gitlab"
        assert probes == []
        assert said() == [f"plc-0003: forge login: {adapters.LOGIN_GITLAB}"]
        assert login in ctx.private and denied(settings)
        assert not adapters.pushes_through_maity(ctx)
        assert "Bash(git push *)" in settings["permissions"]["allow"]

    open_view = supervisor.GateView(view.found, False, False)  # GitLab without the sandbox
    ctx, settings = start(gitlab, shown=open_view)
    assert not ctx.sandbox and ctx.forge == "gitlab"
    assert probes == [] and said() == []
    assert login not in ctx.private and "sandbox" not in settings

    ctx, settings = start(())
    assert ctx.sandbox and ctx.forge == "github"
    assert len(probes) == 1
    assert probes[0][-2:] == ["https://git.example.org/acme/widget.git", "HEAD"]
    assert said() == [f"plc-0003: forge login: {adapters.LOGIN_PUBLIC}"]
    assert login in ctx.private and denied(settings)

    ctx, settings = start((), 128)  # a private GitHub repository: asked, unchanged
    assert ctx.forge == "github" and len(probes) == 1
    assert said() == [f"plc-0003: forge login: {adapters.LOGIN_PRIVATE}"]
    assert login not in ctx.private and not denied(settings)


def test_a_start_where_the_root_cannot_be_hidden_fails_closed(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-667qbcp9ea4e: where adapters.root_refusal gives a reason, the start is refused like
    the two refusals above: `harness_refused` with no detail, no crash count, the reason in the
    runner's log, and no read rules on its record. The rule itself is tested in test_adapters;
    a stub placement stands in here."""
    sup, backend, reports, _, logs = world
    recorded(sup.cfg)
    monkeypatch.setattr(adapters, "root_refusal", lambda ctx: "the root cannot be hidden: x")
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", None)
    assert not rec.crashes and backend.started == [] and rec.read_rules is None
    assert any("the root cannot be hidden: x" in line for line in logs)
    assert all(b["detail"] is None for _, b in reports.sent)


def test_the_rule_refuses_a_claude_code_start_whose_agents_home_lies_under_the_root(
    world: Any,
) -> None:
    """The refusal's condition on a real start's context: with the agents' home under the
    workspaces root the root cannot be hidden, and the reason names the home."""
    sup, *_ = world
    recorded(sup.cfg)
    root = sup.cfg.local.workspaces.resolve()
    sup.targets["local"].agents_home = root / "home"
    why = adapters.root_refusal(_claude_start(sup))
    assert why is not None and "the agents' home" in why and str(root) in why


def test_a_start_records_the_read_rules_it_was_given(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The placement's record names the read rules of its start (Record.read_rules), and
    keeps them across a save and a load; a start with no Claude Code sandbox has none."""
    sup, *_ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    assert sup.records["plc-0003"].read_rules is None  # a stub: no Claude Code sandbox
    assert adapters.read_rules(_claude_start(sup)) == adapters.ROOT_RULES == "root"
    recorded(sup.cfg, n=4)
    monkeypatch.setattr(adapters, "read_rules", lambda ctx: adapters.ROOT_RULES)
    sup.update([placement(), placement(n=4)])
    settle(sup)
    assert sup.records["plc-0004"].read_rules == "root"
    sup.save()
    again = supervisor.Supervisor(sup.cfg, sup.backend, sup.client, sup.log, sup.probes)
    again.load()
    assert again.records["plc-0004"].read_rules == "root"
    assert again.records["plc-0003"].read_rules is None


def test_the_log_names_claude_placements_still_running_with_earlier_read_rules(
    world: Any,
) -> None:
    """tsk-667qbcp9ea4e: a session runs with the read rules it was started with. The runner
    logs, once per change, the running Claude Code placements whose record names no read rules
    (a record written before the field existed), by id; not one restarted since, one known to run
    without its sandbox, one that is not running, or another harness's."""
    sup, backend, _, _, logs = world
    target = sup.targets["local"]
    mark = "run with the read rules they were started with"
    sup.update([placement(n=n, harness="claude-code") for n in (3, 4, 5, 6)]
               + [placement(n=7)])  # fmt: skip
    sup.records["plc-0003"] = supervisor.Record(state="running", target="local")
    sup.records["plc-0004"] = supervisor.Record(state="running", target="local",
                                                read_rules="root")  # fmt: skip
    sup.records["plc-0005"] = supervisor.Record(state="running", target="local", sandbox=False)
    sup.records["plc-0006"] = supervisor.Record(state="stopped", target="local")
    sup.records["plc-0007"] = supervisor.Record(state="running", target="local")
    sup._note_earlier_rules(target)
    lines = [line for line in logs if mark in line]
    assert len(lines) == 1 and lines[0].endswith(": plc-0003")
    assert "restart each to give it the current ones" in lines[0]
    sup._note_earlier_rules(target)  # nothing changed: not logged again
    assert sum(mark in line for line in logs) == 1
    sup.records["plc-0003"].read_rules = "root"  # restarted: none is left, and nothing is said
    sup._note_earlier_rules(target)
    assert sum(mark in line for line in logs) == 1 and sup.earlier_rules_noted["local"] == ()


def test_a_tick_names_an_adopted_claude_session_with_earlier_read_rules(world: Any) -> None:
    """After the runner's own restart an adopted Claude Code session is named in the log by
    the first tick that has read the placements, without any start."""
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    backend.live["maity_maity_agent-3"] = tmux.Session(
        "maity_maity_agent-3", False, None, 99, "plc-0003", 1
    )
    sup.update([placement(harness="claude-code")])
    sup.tick()
    said = [line for line in logs if "run with the read rules they were started with" in line]
    assert len(said) == 1 and "plc-0003" in said[0] and backend.started == []
    sup.tick()
    assert sum("read rules they were started with" in line for line in logs) == 1


def test_maitys_own_state_in_the_home_is_private_to_a_claude_code_start_only(
    world: Any,
) -> None:
    """`~/.local/state/maity` is among a Claude Code start's private paths, whose `maity` runs
    outside its sandbox, and not among a Codex, agy or stub start's."""
    sup, *_ = world
    place = recorded(sup.cfg)
    target = sup.targets["local"]
    kept = Path.home().resolve() / ".local" / "state" / "maity"
    assert kept in sup._private(target, place, None, "claude-code")
    for other in ("codex", "antigravity", "opencode", "stub", ""):
        assert kept not in sup._private(target, place, None, other), other
    assert sup._private(target, place) == sup._private(target, place, None, "codex")


def _stat_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


KTW = {
    "source": "https://github.com/oliver-zehentleitner/keep-the-why/tree/v0.20.3/skills/keep-the-why",
    "commit": "c" * 40,
}


def test_a_placement_naming_the_skill_starts_with_the_runners_copy(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-172s8y208whg: the commit the hub names, from the runner's skills directory; the
    session is told where it lies, and nothing is reported missing."""
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    asked: list[tuple[Path, Path, str, str, object]] = []
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"

    def ensure(skills_dir: Path, state_dir: Path, source: str, commit: str,
               in_use: object) -> Path:  # fmt: skip
        asked.append((skills_dir, state_dir, source, commit, in_use))
        return copy

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([placement(keep_the_why=KTW)])
    settle(sup)
    assert asked == [(sup.cfg.skills_dir, sup.cfg.state_dir, KTW["source"], KTW["commit"], set())]
    ((_, _, env),) = backend.started
    # Resolved on a local target, as the workspaces are (the review of #2147).
    assert env["MAITY_KTW_SKILL_DIR"] == str(copy.resolve() / "skills" / "keep-the-why")
    assert sup.records["plc-0003"].skill_missing is False
    assert not any("Keep the Why" in line for line in logs)


def test_the_copies_running_sessions_started_with_are_never_swapped_under_them(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-xn6m7cx4ft16: a session reads its copy by path while it runs, so `ensure` is told
    every copy a record names (another placement's, and this one's earlier start) and replaces
    none of them, also when `skills.json` was lost and they look unrecorded."""
    sup, _, _, _, _ = world
    other, earlier = skills.key(KTW["source"], "a" * 40), skills.key(KTW["source"], "b" * 40)
    sup.records["plc-0009"] = supervisor.Record(skill_key=other)
    sup.records["plc-0003"] = supervisor.Record(skill_key=earlier)
    sup.records["plc-0010"] = supervisor.Record(skill_key=None)
    asked: list[object] = []
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"

    def ensure(*args: Any) -> Path:
        asked.append(args[-1])
        return copy

    monkeypatch.setattr(skills, "ensure", ensure)
    assert sup._skill(placement(keep_the_why=KTW), sup.targets["local"]) is not None
    assert asked == [{other, earlier}]


@pytest.mark.parametrize(
    ("state_", "known", "expected"),
    [("running", False, None), ("stopping", False, None), ("running", True, set()),
     ("starting", False, set())],
)  # fmt: skip
def test_a_running_session_whose_copy_is_unknown_holds_every_copy(
    world: Any, monkeypatch: pytest.MonkeyPatch, state_: str, known: bool, expected: object
) -> None:
    """The review of #2669: a session adopted after the state directory was made anew runs
    with `skill_key` None and its copy unknown; while it runs `ensure` is passed None, so no
    copy is replaced, as `gc --skills` keeps every copy then. A record whose start set the field
    (`skill_known`) is known, and a `starting` one has no session yet."""
    sup, _, _, _, _ = world
    sup.records["plc-0009"] = supervisor.Record(state=state_, skill_known=known)
    asked: list[object] = []
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"

    def ensure(*args: Any) -> Path:
        asked.append(args[-1])
        return copy

    monkeypatch.setattr(skills, "ensure", ensure)
    sup._skill(placement(keep_the_why=KTW), sup.targets["local"])
    assert asked == [expected]


def test_a_session_in_its_orphan_grace_holds_every_copy(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-6y750whjf96m: a session whose placement is gone keeps running for the grace, and
    its record is dropped at once; its copy is then not known, so no copy is replaced until
    it has ended."""
    sup, backend, _, clock, _ = world
    orphan = tmux.Session("maity_maity_agent-9", False, None, 77, "plc-0009", 2)
    backend.live[orphan.name] = orphan
    asked: list[object] = []
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"

    def ensure(*args: Any) -> Path:
        asked.append(args[-1])
        return copy

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([])
    sup.tick()
    assert "plc-0009" not in sup.records
    sup._skill(placement(keep_the_why=KTW), sup.targets["local"])
    del backend.live[orphan.name]  # ended
    clock.now += 1
    sup.tick()
    sup._skill(placement(keep_the_why=KTW), sup.targets["local"])
    assert asked == [None, set()]


def test_an_adopted_session_is_unknown_and_a_started_one_known(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, _ = world
    recorded(sup.cfg)
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"
    monkeypatch.setattr(skills, "ensure", lambda *_: copy)
    sup.update([placement(keep_the_why=KTW)])
    settle(sup)
    assert sup.records["plc-0003"].skill_known is True
    assert supervisor.Record().skill_known is False  # a record from before, or adopted anew


def test_the_copy_a_session_starts_with_is_saved_before_it_starts(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review of #2093 (ukxh): `gc --skills` reads the started copy from the record, so it
    is on disk before the session runs; a service stopped right after the start leaves no
    earlier run's key there."""
    sup, backend, _, _, _ = world
    recorded(sup.cfg)
    copy: Path = sup.cfg.skills_dir / "keep-the-why" / KTW["commit"] / "plugin"
    monkeypatch.setattr(skills, "ensure", lambda *_: copy)
    on_disk: list[Any] = []
    start = backend.start

    def saved_then_start(*args: Any, **kwargs: Any) -> Any:
        on_disk.append(state.load_state(sup.cfg.state_dir, name=supervisor.ACTUAL_FILE))
        return start(*args, **kwargs)

    monkeypatch.setattr(backend, "start", saved_then_start)
    sup.update([placement(keep_the_why=KTW)])
    settle(sup)
    ((records,),) = [on_disk]
    assert records["plc-0003"]["skill_key"] == KTW["commit"]


def test_an_agent_user_or_ssh_target_gets_the_copy_below_its_agents_home(
    world: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """tsk-7casfxb7cn49: where the agents cannot read the runner's directory, the checked copy
    is put below their own home (skills.deliver): the agents' user's home here, the remote
    login's (read on connecting, where its agent_files lie) on an ssh host."""
    sup, _, _, _, logs = world
    local = sup.targets["local"]
    asked: list[tuple[AsUser, Path]] = []
    # Both homes lie behind a link on this machine (the review of #2147, A2268): the agents'
    # user's copy here comes back resolved, the ssh host's never, since its path names a
    # directory on that host, not this one.
    real = tmp_path / "homes-real"
    (real / "agents").mkdir(parents=True)
    (real / "box").mkdir()
    (tmp_path / "homes").symlink_to(real)
    homes = tmp_path / "homes"

    def deliver(as_user: AsUser, home: Path, skills_dir: Path, state_dir: Path, source: str,
                commit: str, in_use: object) -> Path:  # fmt: skip
        assert (skills_dir, state_dir, in_use) == (sup.cfg.skills_dir, sup.cfg.state_dir, set())
        assert (source, commit) == (KTW["source"], KTW["commit"])
        asked.append((as_user, home))
        return home / "copy" / "plugin"

    def ensure(*_: Any) -> Path:
        raise AssertionError("the runner's own copy handed to another user")

    monkeypatch.setattr(skills, "deliver", deliver)
    monkeypatch.setattr(skills, "ensure", ensure)
    monkeypatch.setattr(config, "home_of", lambda user: homes / user)
    agents = replace(local, as_user=AsUser("agents"))
    resolved = real.resolve() / "agents" / "copy" / "plugin"
    assert sup._skill(placement(keep_the_why=KTW), agents) == resolved
    remote = replace(local, name="build-9", as_user=Ssh(name="build-9"),
                     agent_files=homes / "box" / ".maity-runner")  # fmt: skip
    assert sup._skill(placement(keep_the_why=KTW), remote) == homes / "box" / "copy" / "plugin"
    assert asked == [(agents.as_user, homes / "agents"), (remote.as_user, homes / "box")]
    assert not any("Keep the Why" in line for line in logs)


def test_a_hub_that_names_no_skill_field_is_said_at_the_start(world: Any) -> None:
    """tsk-2k0jcaxfd0ja: a hub of 0.1.0a10 or older sends no `keep_the_why` on a placement, and
    the runner delivered nothing without a word, also for a project that uses Keep the Why.
    A hub that sends the field, null for a project without it, is not mentioned."""
    sup, _, _, _, logs = world
    local = sup.targets["local"]
    assert sup._skill(placement(), local) is None
    assert logs[-1] == f"plc-0003: {supervisor.NO_SKILL_FIELD}"
    said = len(logs)
    assert sup._skill(placement(keep_the_why=None), local) is None
    assert len(logs) == said


def test_a_host_maity_without_the_skill_ops_starts_without_the_skill(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An ssh host on an older maity answers the op with a usage error: no skill, no refusal.
    sup, _, _, _, logs = world

    def deliver(*_: Any) -> Path:
        raise scratchop.Unsupported("host maity has no skill ops: usage: scratchop make")

    monkeypatch.setattr(skills, "deliver", deliver)
    remote = replace(sup.targets["local"], name="build-9", as_user=Ssh(name="build-9"),
                     agent_files=Path("/home/box/.maity-runner"))  # fmt: skip
    assert sup._skill(placement(keep_the_why=KTW), remote) is None
    assert any("no Keep the Why skill: host maity has no skill ops" in line for line in logs)


@pytest.mark.parametrize(
    "error",
    [UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), ValueError("no answer")],
)
def test_a_skill_error_of_any_kind_starts_without_it_and_counts_no_crash(
    world: Any, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """The review of #2089 (A1893): an error that is not an OSError (a decoding error on an ssh
    answer) is caught too, so the session starts, no crash is counted, and the report says
    keep_the_why_unavailable."""
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)

    def ensure(*_: Any) -> Path:
        raise error

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([placement(keep_the_why=KTW)])
    settle(sup)
    assert len(backend.started) == 1
    rec = sup.records["plc-0003"]
    assert rec.crashes == [] and rec.skill_missing is True
    assert any("no Keep the Why skill:" in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER + 1
    sup.tick()
    assert states(reports)[-1] == ("running", None, "keep_the_why_unavailable")


def test_a_skill_that_cannot_be_had_starts_the_session_without_it_and_says_so(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """req-b3q6ttwgrp1v: the session starts anyway; the log says why, and the report with
    `running` names keep_the_why_unavailable."""
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)

    def ensure(*_: Any) -> Path:
        raise skills.Unavailable("git fetch exited 128: could not resolve host")

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([placement(keep_the_why=KTW)])
    settle(sup)
    ((_, _, env),) = backend.started
    assert "MAITY_KTW_SKILL_DIR" not in env
    assert sup.records["plc-0003"].skill_missing is True
    assert any("no Keep the Why skill: git fetch exited 128" in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER + 1
    sup.tick()
    assert states(reports)[-1] == ("running", None, "keep_the_why_unavailable")


def test_a_placement_without_the_skill_fetches_nothing_and_reports_nothing(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)

    def ensure(*_: Any) -> Path:
        raise AssertionError("fetched")

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([placement(keep_the_why=None)])
    settle(sup)
    ((_, _, env),) = backend.started
    assert "MAITY_KTW_SKILL_DIR" not in env and sup.records["plc-0003"].skill_missing is False
    clock.now += supervisor.RUNNING_AFTER + 1
    sup.tick()
    assert states(reports)[-1] == ("running", None, None)
    assert not any("Keep the Why" in line for line in logs)


def test_a_malformed_skill_is_reported_missing_too(world: Any) -> None:
    # The review of #2056: `{}` names a skill the runner cannot read, not no skill.
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)
    sup.update([placement(keep_the_why={})])
    settle(sup)
    assert sup.records["plc-0003"].skill_missing is True
    assert any("no Keep the Why skill: keep_the_why does not name" in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER + 1
    sup.tick()
    assert states(reports)[-1] == ("running", None, "keep_the_why_unavailable")


def test_a_source_that_is_no_url_starts_the_session_without_the_skill(world: Any) -> None:
    # The review of #2056 (A1799): urlsplit's ValueError is unavailable, not a start crash.
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)
    sup.update([placement(keep_the_why={**KTW, "source": "https://[::1/o/tree/v1/skills"})])
    settle(sup)
    assert len(backend.started) == 1
    assert sup.records["plc-0003"].skill_missing is True
    assert any("no Keep the Why skill: the skill's source is not a URL" in line for line in logs)
    assert not any("start failed" in line for line in logs)
    clock.now += supervisor.RUNNING_AFTER + 1
    sup.tick()
    assert states(reports)[-1] == ("running", None, "keep_the_why_unavailable")


def test_a_stop_while_the_skill_is_fetched_does_not_start(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The review of #2056 (A1799): a fetch may take minutes; the stop it outlasted holds.
    import threading

    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    gate, fetching = threading.Event(), threading.Event()

    def ensure(*_: Any) -> Path:
        fetching.set()
        gate.wait(5)
        return Path(sup.cfg.skills_dir) / "keep-the-why" / KTW["commit"] / "plugin"

    monkeypatch.setattr(skills, "ensure", ensure)
    sup.update([placement(keep_the_why=KTW)])
    sup.tick()
    assert fetching.wait(5)
    sup.update([placement(keep_the_why=KTW, desired="stopped")])
    gate.set()
    for task in list(sup.tasks.values()):
        task.join(5)
    sup.tick()
    assert backend.started == []
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)


def test_the_running_detail_names_a_missing_sandbox_before_a_missing_skill() -> None:
    assert supervisor.running_detail(True, True) == "sandbox_unavailable"
    assert supervisor.running_detail(False, True) == "keep_the_why_unavailable"
    assert supervisor.running_detail(False, False) is None


def test_a_closed_placements_password_file_goes_with_it(world: Any) -> None:
    sup, backend, _, _, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    holder = sup.cfg.local.workspaces.resolve() / ".maity-pg"
    if not (holder / "plc-0003").exists():  # a test path too deep for the socket: none made
        assert adapters.pg_dir(scratch_of(sup)) is None
        (holder / "plc-0003").write_text("a" * 64 + "\n")  # as a start where it fits leaves
        (holder / "plc-0003").chmod(0o600)
    assert (holder / "plc-0003").is_file()
    backend.kill("maity_maity_agent-3")
    sup.update([])
    sup.closed([CLOSED])
    sup.tick()
    sup.tick()
    assert not (holder / "plc-0003").exists() and holder.is_dir()


def test_the_clone_and_scratch_sizes_are_measured_for_the_status(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first measure is read once the start task is done, not after a join with a time limit.
    The start task writes in the clone while it runs, and `du` over a tree that changes under it
    can fail; the tick that starts the task also measures, so on a slow runner the first measure
    could fail, or land while the clone and scratch were still being made, and the record kept
    no size until `SIZE_EVERY` later (main CI run 45146363157)."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    real_size = scratch.size
    first: list[int] = []  # the start tasks still running when the first measure began

    def size_after_the_start(path: Path, as_user: AsUser = RUNNER) -> int | None:
        if not first:
            tasks = list(sup.tasks.values())
            for task in tasks:
                task.join(60)  # the start task's end is the event; a hung one fails below
            first.append(sum(task.is_alive() for task in tasks))
        return real_size(path, as_user)

    monkeypatch.setattr(scratch, "size", size_after_the_start)
    sup.update([placement()])
    settle(sup)
    assert first == [0]  # the first measure ran, with no start task left
    (scratch_of(sup) / "evidence.txt").write_bytes(b"y" * 3000)
    rec = sup.records["plc-0003"]
    assert rec.clone_bytes is not None
    clock.now += supervisor.SIZE_EVERY
    sup.tick()
    assert rec.scratch_bytes is not None and rec.scratch_bytes >= 3000
    saved = json.loads((sup.cfg.state_dir / supervisor.ACTUAL_FILE).read_text())
    assert saved["plc-0003"]["scratch_bytes"] == rec.scratch_bytes


def _stub_clone_size(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[], int | None]
) -> list[int]:
    """`scratch.size` (the clone's `du`) answers `answer()`; each call is one attempt, and the
    returned list has one entry per call. The scratch is measured for real."""
    attempts: list[int] = []

    def size_stub(path: Path, as_user: AsUser = RUNNER) -> int | None:
        attempts.append(1)
        return answer()

    monkeypatch.setattr(scratch, "size", size_stub)
    return attempts


def _count_clone_size(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """`scratch.size` as it is, counted: one entry per `du` of a clone."""
    real = scratch.size
    attempts: list[int] = []

    def counted(path: Path, as_user: AsUser = RUNNER) -> int | None:
        attempts.append(1)
        return real(path, as_user)

    monkeypatch.setattr(scratch, "size", counted)
    return attempts


def test_a_failed_size_measure_is_retried_and_then_succeeds(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed measure does not set sized_at. After SIZE_RETRY, not SIZE_EVERY, the
    next tick measures again and the record (and the status file) gets a size. A tick
    during the backoff does not retry. Red on 01a71c30, where a failed measure set
    sized_at and the next attempt waited ten minutes."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    rec.clone_bytes = rec.scratch_bytes = rec.sized_at = rec.size_tried_at = None

    answers: list[int | None] = [None]
    attempts = _stub_clone_size(monkeypatch, lambda: answers[0])

    started = clock.now
    sup._measure([placement()], started)
    assert rec.sized_at is None and rec.clone_bytes is None
    assert rec.size_tried_at == started and len(attempts) == 1

    # A tick during the backoff does not run du again.
    clock.now = started + supervisor.TICK
    sup._measure([placement()], clock.now)
    assert rec.sized_at is None and rec.clone_bytes is None and len(attempts) == 1

    answers[0] = 4096
    clock.now = started + supervisor.SIZE_RETRY
    sup._measure([placement()], clock.now)
    assert rec.sized_at == clock.now
    assert rec.clone_bytes == 4096 and rec.scratch_bytes is not None
    assert rec.size_tried_at == clock.now and len(attempts) == 2
    assert clock.now - started < supervisor.SIZE_EVERY
    sup.save()
    saved = json.loads((sup.cfg.state_dir / supervisor.ACTUAL_FILE).read_text())
    assert saved["plc-0003"]["clone_bytes"] == 4096
    assert saved["plc-0003"]["scratch_bytes"] == rec.scratch_bytes
    assert saved["plc-0003"]["sized_at"] == clock.now


def test_a_persistently_failing_size_measure_is_retried_only_on_the_backoff(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If du keeps failing, the supervisor retries after SIZE_RETRY, not on every tick
    and not only after SIZE_EVERY. Over two minutes (less than SIZE_EVERY, several
    backoffs) the number of attempts is bounded by the backoff. Red on 01a71c30,
    where a failed measure set sized_at and was not retried until ten minutes later."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    rec.clone_bytes = rec.scratch_bytes = rec.sized_at = rec.size_tried_at = None
    attempts = _stub_clone_size(monkeypatch, lambda: None)

    window = 120.0
    started = clock.now
    ticks = 0
    while clock.now <= started + window:
        sup._measure([placement()], clock.now)
        clock.now += supervisor.TICK
        ticks += 1
    # Attempts at t=0, 30, 60, 90, 120: not once per 5 s tick, and not only once.
    assert rec.sized_at is None
    assert len(attempts) == 1 + int(window / supervisor.SIZE_RETRY)
    assert len(attempts) < ticks
    assert started + window < started + supervisor.SIZE_EVERY


def test_a_slow_failed_size_measure_waits_its_backoff_from_when_it_ended(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `du` that runs into SIZE_TIMEOUT takes a minute, and the tick's `now` is from before
    it. The retry time is counted from the clock after the measure, so the next ticks do not
    run `du` again at once; and a success after a slow measure is stamped when it ended, so
    SIZE_EVERY counts from there. Red on 987c7340, which stamped the tick's own `now` and ran
    `du` again at t+65 s, t+130 s and on every tick after (review of #2525, b3wm and kqw8)."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    rec.clone_bytes = rec.scratch_bytes = rec.sized_at = rec.size_tried_at = None
    started: list[float] = []
    fails = [True]

    def slow_size(path: Path, as_user: AsUser = RUNNER) -> int | None:
        started.append(clock.now)
        clock.now += scratch.SIZE_TIMEOUT  # the `du` that was killed at its time limit
        return None if fails[0] else 4096

    monkeypatch.setattr(scratch, "size", slow_size)
    first = clock.now
    sup._measure([placement()], sup.now())  # what a tick passes: the clock at its start
    assert started == [first] and rec.size_tried_at == first + scratch.SIZE_TIMEOUT
    assert rec.sized_at is None

    for _ in range(3):  # the next ticks, 5 s apart, all inside the backoff
        clock.now += supervisor.TICK
        sup._measure([placement()], sup.now())
    assert len(started) == 1

    clock.now = rec.size_tried_at + supervisor.SIZE_RETRY
    fails[0] = False
    sup._measure([placement()], sup.now())
    assert len(started) == 2
    assert rec.clone_bytes == 4096 and rec.sized_at == clock.now  # stamped when it ended
    assert rec.sized_at is not None and rec.sized_at > started[1]


def test_a_good_size_survives_a_later_failed_remeasurement(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later failed remeasure does not clear the last good clone size and does not move
    sized_at; the scratch, which was measured, is updated. Red on 01a71c30, where `_measure`
    wrote None over the previous sizes and set sized_at."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    rec.sized_at = rec.size_tried_at = None
    sup._measure([placement()], clock.now)
    assert rec.clone_bytes is not None and rec.scratch_bytes is not None
    assert rec.sized_at is not None
    good_clone, good_scratch, good_at = rec.clone_bytes, rec.scratch_bytes, rec.sized_at

    (scratch_of(sup) / "more.txt").write_bytes(b"m" * 3000)
    clock.now = good_at + supervisor.SIZE_EVERY
    attempts = _stub_clone_size(monkeypatch, lambda: None)
    sup._measure([placement()], clock.now)
    assert rec.clone_bytes == good_clone  # the last good one kept
    assert rec.scratch_bytes is not None and rec.scratch_bytes >= good_scratch + 3000
    assert rec.sized_at == good_at  # a failure overall: the next try is SIZE_RETRY away
    assert rec.size_tried_at == clock.now and len(attempts) == 1


def test_a_scratch_that_cannot_be_read_keeps_the_last_total_and_is_retried(
    world: Any,
) -> None:
    """The scratch is the current and the former directory while both are there. One that
    is there and cannot be measured makes the measure a failed one: the last complete total
    stays and sized_at does not move, and a retry follows after SIZE_RETRY. It is not summed
    without it (700 B became 400 B and counted as a success for ten minutes). One that is
    gone is absent and adds nothing. Red on 987c7340, where a failed read was dropped before
    the sum (review of #2525, b3wm)."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    rec = sup.records["plc-0003"]
    room, former = scratch_of(sup), former_scratch_of(sup)
    (room / "a").write_bytes(b"h" * 4000)
    (former / "tmp").mkdir(parents=True)
    (former / "b").write_bytes(b"f" * 3000)
    rec.sized_at = rec.size_tried_at = None
    sup._measure([placement()], clock.now)
    assert rec.scratch_bytes is not None and rec.scratch_bytes >= 7000  # both count
    assert rec.sized_at is not None
    total, good_at = rec.scratch_bytes, rec.sized_at

    shutil.rmtree(former)
    former.symlink_to(sup.cfg.local.workspaces)  # there, but never measured through a link
    clock.now = good_at + supervisor.SIZE_EVERY
    sup._measure([placement()], clock.now)
    assert rec.scratch_bytes == total  # not the 4000 B and more of the one that read
    assert rec.sized_at == good_at and rec.size_tried_at == clock.now

    clock.now += supervisor.TICK  # inside the backoff: no new measure
    sup._measure([placement()], clock.now)
    assert rec.size_tried_at == clock.now - supervisor.TICK

    former.unlink()  # gone: absent, not a failure
    clock.now = rec.size_tried_at + supervisor.SIZE_RETRY
    sup._measure([placement()], clock.now)
    assert rec.sized_at == clock.now
    assert rec.scratch_bytes is not None and 4000 <= rec.scratch_bytes < total


def test_a_harness_with_no_scratch_is_sized_every_size_every(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """opencode is given no scratch (workspace.SCRATCH_HARNESSES), and its path has none to
    measure: that is no failure, so the clone is sized once and again after SIZE_EVERY, not
    every SIZE_RETRY for ever. Red on 987c7340, where a scratch that was not there counted as
    a failed measure (5 `du` in 120 s; review of #2525, kqw8)."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    assert "opencode" not in workspace.SCRATCH_HARNESSES
    sup.records["plc-0003"] = supervisor.Record(state="running", target="local")
    rec = sup.records["plc-0003"]
    attempts = _count_clone_size(monkeypatch)
    started = clock.now
    while clock.now <= started + 120.0:
        sup._measure([placement(harness="opencode")], clock.now)
        clock.now += supervisor.TICK
    assert len(attempts) == 1
    assert rec.clone_bytes is not None and rec.scratch_bytes is None
    assert rec.sized_at == started
    clock.now = started + supervisor.SIZE_EVERY
    sup._measure([placement(harness="opencode")], clock.now)
    assert len(attempts) == 2 and rec.sized_at == clock.now


def test_a_scratch_that_is_not_there_is_not_a_failed_measure(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same for a harness that has a scratch but has none yet or any more (a start before
    it is made, a host that could not make it): scratchop answers `missing`, which is a fact,
    not an error. Red on 987c7340, which read both as None."""
    sup, _, _, clock, _ = world
    recorded(sup.cfg)
    sup.records["plc-0003"] = supervisor.Record(state="running", target="local")
    rec = sup.records["plc-0003"]
    assert not scratch_of(sup).exists() and not former_scratch_of(sup).exists()
    attempts = _count_clone_size(monkeypatch)
    sup._measure([placement()], clock.now)
    sup._measure([placement()], clock.now + supervisor.SIZE_RETRY)
    assert len(attempts) == 1
    assert rec.clone_bytes is not None and rec.scratch_bytes is None
    assert rec.sized_at == clock.now


def test_the_agy_leaf_name_is_recorded_before_the_leaf_is_made(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chosen leaf name is persisted before tmp_make runs, so a crash or OnTheWay between
    the make and a later save cannot orphan a leaf the runner cannot find again. Red on
    dc826d9b, where the name was recorded and saved only after a successful make."""
    sup, *_ = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]
    seen: dict[str, Any] = {}
    real_make = scratch.tmp_make

    def traced(path: Path, as_user: Any) -> None:
        seen["recorded"] = dict(sup.scratch_names)  # already recorded when the make runs
        seen["on_file"] = state.load_state(sup.cfg.state_dir, name=supervisor.TMP_NAMES_FILE)
        return real_make(path, as_user)

    monkeypatch.setattr(scratch, "tmp_make", traced)
    room = sup._scratch(placement(harness="antigravity"), agy, target)
    assert room is not None
    assert seen["recorded"] == {"plc-0003": room.name}  # recorded before the make
    assert seen["on_file"] == {"plc-0003": room.name}  # and persisted before the make


def test_a_failed_agy_leaf_make_keeps_the_name_recorded_for_the_next_start(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When tmp_make fails the chosen name stays recorded, so the next start finds and replaces
    it rather than orphaning it."""
    sup, *_ = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    agy = config.Harness("antigravity", ("supervised",), "supervised")
    target = sup.targets["local"]

    def fails(path: Path, as_user: Any) -> None:
        raise scratchop.OnTheWay("a link where the leaf must be")

    monkeypatch.setattr(scratch, "tmp_make", fails)
    assert sup._scratch(placement(harness="antigravity"), agy, target) is None
    assert "plc-0003" in sup.scratch_names  # kept, so the next start removes or replaces it
    assert state.load_state(sup.cfg.state_dir, name=supervisor.TMP_NAMES_FILE) == sup.scratch_names


def test_the_shared_tmp_parent_is_created_before_a_hiding_placement_starts(
    world: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A placement whose sandbox hides the per-user parent (claude-code, codex) is given it and
    the runner creates it (0700) first, so the sandbox's deny path is a real directory, not a
    placeholder an agy placement would then see instead of its parent. A placement that hides
    nothing (opencode) is given no parent and the runner pre-creates none for it. Red on
    dc826d9b, where the parent was not made; and before round 3 every non-agy placement, opencode
    included, was given one it never hides."""
    import stat as _stat

    sup, *_ = world
    shared_tmp = tmp_path / "shared-tmp"
    shared_tmp.mkdir()
    monkeypatch.setattr(workspace, "TMP_SCRATCH_ROOT", shared_tmp)
    target = sup.targets["local"]
    claude = config.Harness("claude-code", ("supervised", "interactive"), "supervised")
    codex = config.Harness("codex", ("supervised",), "supervised")
    parent = sup._tmp_scratch_parent(target, claude)
    assert parent is not None and not parent.exists()
    # Codex hides the parent too, and names the same per-user parent as Claude Code (its path is
    # keyed on the user, not the harness).
    assert sup._tmp_scratch_parent(target, codex) == parent
    sup._make_tmp_parent(parent, target)
    assert parent.is_dir() and _stat.S_IMODE(parent.stat().st_mode) == 0o700
    sup._make_tmp_parent(parent, target)  # adopts an existing one without error
    assert parent.is_dir()
    opencode = config.Harness("opencode", ("supervised", "interactive"), "supervised")
    assert sup._tmp_scratch_parent(target, opencode) is None  # hides nothing, is given nothing


def test_scratch_name_saves_are_serialized(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_save_scratch_names` holds the names-file write under its own lock, so two concurrent
    saves never interleave their snapshot and write (a stale snapshot overwriting a fresh one).
    Red on dc826d9b, where the snapshot was taken under `self.lock` but the write was not, so
    two threads could both be inside the write at once."""
    sup, *_ = world
    events: list[str] = []
    gate = threading.Event()
    real_save = state.save_state

    def traced(state_dir: Path, data: Any, name: str) -> Any:
        if name == supervisor.TMP_NAMES_FILE:
            events.append("enter")
            gate.wait(1.0)  # held inside the write: a second save interleaves here without a lock
            events.append("exit")
        return real_save(state_dir, data, name)

    monkeypatch.setattr(state, "save_state", traced)
    first = threading.Thread(target=sup._save_scratch_names)
    second = threading.Thread(target=sup._save_scratch_names)
    first.start()
    while not events:  # wait until the first save is inside the write
        time.sleep(0.001)
    second.start()
    time.sleep(0.05)  # give the second a chance to enter the write if it is not serialized
    gate.set()
    first.join(2)
    second.join(2)
    # Serialized: each enter is followed by its own exit, never enter/enter/exit/exit.
    assert events == ["enter", "exit", "enter", "exit"]


def test_a_tmp_scratch_leaf_with_a_trailing_newline_is_refused(tmp_path: Path) -> None:
    """workspace.tmp_scratch_of validates the leaf with fullmatch (parity with scratchop), so a
    name with a trailing newline is refused rather than taken. Red on dc826d9b, which used
    `TMP_LEAF.match` and accepted the trailing newline."""
    good = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"
    assert workspace.tmp_scratch_of(1000, good).name == good
    with pytest.raises(workspace.Refused):
        workspace.tmp_scratch_of(1000, good + "\n")


@pytest.mark.parametrize(("project", "pid"), [("maity\n", "plc-0003"), ("maity", "plc-0003\n")])
def test_a_scratch_name_with_a_trailing_newline_is_refused(
    tmp_path: Path, project: str, pid: str
) -> None:
    assert workspace.scratch_of(tmp_path, "maity", "plc-0003").name == "plc-0003"
    with pytest.raises(workspace.Refused):
        workspace.scratch_of(tmp_path, project, pid)


@pytest.mark.parametrize(("project", "clone"), [("maity\n", "agent-3"), ("maity", "agent-3\n")])
def test_a_clone_name_with_a_trailing_newline_is_refused(
    tmp_path: Path, project: str, clone: str
) -> None:
    assert workspace.locate(tmp_path, "maity", "agent-3").clone == "agent-3"
    with pytest.raises(workspace.Refused):
        workspace.locate(tmp_path, project, clone)


# --- the state files written only when they change -------------------------------------------


def count_writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of the state files written from now on, in order."""
    written: list[str] = []
    real = state.save_state

    def counting(state_dir: Path, data: dict[str, Any], name: str = state.STATE_FILE) -> Path:
        written.append(name)
        return real(state_dir, data, name=name)

    monkeypatch.setattr(state, "save_state", counting)
    return written


SCRATCH_NAMES = [supervisor.TMP_STALE_FILE, supervisor.TMP_NAMES_FILE]  # every save, in order


def settled_actual(sup: supervisor.Supervisor) -> tuple[Path, bytes]:
    """A running placement settled; actual.json's path and the bytes it holds."""
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    path = sup.cfg.state_dir / supervisor.ACTUAL_FILE
    return path, path.read_bytes()


def same_length_edit(data: bytes) -> bytes:
    """`data` with one byte of the placement id changed: the same length, another text."""
    edited = data.replace(b"plc-0003", b"plc-0009", 1)
    assert edited != data and len(edited) == len(data)
    return edited


def test_idle_ticks_write_actual_json_once(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only actual.json is skipped at the end of an idle tick, while the file holds the text
    that would be written; the two scratch name files are written on every tick, in their
    order; a change writes actual.json at the next tick."""
    sup, _, reports, _, _ = world
    written = count_writes(monkeypatch)
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    assert written.count(supervisor.ACTUAL_FILE) >= 1
    sent = len(reports.sent)
    written.clear()
    sup.tick()
    sup.tick()
    assert written == SCRATCH_NAMES * 2
    assert len(reports.sent) == sent  # nothing to report either: the ticks were idle
    with sup.lock:
        sup.records["plc-0003"].binary = "/elsewhere/stub"  # in actual.json, not in a report
    written.clear()
    sup.tick()
    assert written == [supervisor.ACTUAL_FILE, *SCRATCH_NAMES]
    saved = json.loads((sup.cfg.state_dir / supervisor.ACTUAL_FILE).read_text())
    assert saved["plc-0003"]["binary"] == "/elsewhere/stub"


def test_a_state_file_removed_between_ticks_is_written_again(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, _, _, _ = world
    path, before = settled_actual(sup)
    written = count_writes(monkeypatch)
    path.unlink()
    sup.tick()
    assert written == [supervisor.ACTUAL_FILE, *SCRATCH_NAMES]
    assert path.read_bytes() == before


def test_an_in_place_edit_of_the_same_size_and_time_is_repaired(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit that keeps the inode, the size and the modification time is still seen: the
    bytes on disk are compared, not what the file looked like after the runner's write."""
    sup, _, _, _, _ = world
    path, before = settled_actual(sup)
    seen = path.stat()
    with path.open("r+b") as fh:  # the same inode
        fh.write(same_length_edit(before))
    os.utime(path, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    after = path.stat()
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == \
        (seen.st_ino, seen.st_size, seen.st_mtime_ns)  # fmt: skip
    written = count_writes(monkeypatch)
    sup.tick()
    assert written == [supervisor.ACTUAL_FILE, *SCRATCH_NAMES]
    assert path.read_bytes() == before


def test_a_file_replaced_right_after_the_runners_write_is_repaired(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replacement between the runner's write and anything it could look at afterwards is
    not taken for its own file: the next idle tick finds other bytes and writes again."""
    sup, _, _, _, _ = world
    path, _ = settled_actual(sup)
    real = state.save_state
    swap = [True]

    def replaced(state_dir: Path, data: dict[str, Any], name: str = state.STATE_FILE) -> Path:
        done = real(state_dir, data, name=name)
        if swap[0] and name == supervisor.ACTUAL_FILE:  # swapped in at once, atomically
            other = path.with_name("other.json")
            other.write_bytes(same_length_edit(path.read_bytes()))
            other.chmod(0o600)
            os.replace(other, path)
        return done

    monkeypatch.setattr(state, "save_state", replaced)
    with sup.lock:
        sup.records["plc-0003"].binary = "/elsewhere/stub"
    sup.tick()
    assert b"plc-0009" in path.read_bytes()
    swap[0] = False
    written = count_writes(monkeypatch)
    sup.tick()
    assert written == [supervisor.ACTUAL_FILE, *SCRATCH_NAMES]
    saved = json.loads(path.read_text())
    assert "plc-0003" in saved and saved["plc-0003"]["binary"] == "/elsewhere/stub"


def test_a_link_in_place_of_actual_json_is_replaced_by_a_file(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link is never followed to the right bytes: it is replaced by a regular file, so the
    file state.load_state reads is no link (it refuses one); the link's target is left as it
    was."""
    sup, _, _, _, _ = world
    path, before = settled_actual(sup)
    target = sup.cfg.state_dir / "elsewhere.json"
    target.write_bytes(before)
    target.chmod(0o600)
    path.unlink()
    path.symlink_to(target)
    written = count_writes(monkeypatch)
    sup.tick()
    assert written == [supervisor.ACTUAL_FILE, *SCRATCH_NAMES]
    assert not path.is_symlink() and path.is_file()
    assert path.read_bytes() == before and target.read_bytes() == before
    assert state.load_state(sup.cfg.state_dir, name=supervisor.ACTUAL_FILE) == json.loads(before)


def test_holds_state_text_doubts_lead_to_a_write(tmp_path: Path) -> None:
    """True only for a regular file of this user's alone that holds exactly the text."""
    text = state.state_text({"a": 1})
    assert state.holds_state_text(tmp_path, text, "s.json") is False  # missing
    state.save_state(tmp_path, {"a": 1}, name="s.json")
    path = tmp_path / "s.json"
    assert state.holds_state_text(tmp_path, text, "s.json") is True
    assert state.holds_state_text(tmp_path, state.state_text({"a": 2}), "s.json") is False
    path.write_text(text + " ")
    assert state.holds_state_text(tmp_path, text, "s.json") is False  # longer
    path.write_text(text)
    path.chmod(0o644)
    assert state.holds_state_text(tmp_path, text, "s.json") is False  # others can read it
    path.chmod(0o600)
    os.link(path, tmp_path / "hard.json")
    assert state.holds_state_text(tmp_path, text, "s.json") is False  # another hard link
    (tmp_path / "hard.json").unlink()
    assert state.holds_state_text(tmp_path, text, "s.json") is True
    os.mkfifo(tmp_path / "fifo.json")
    assert state.holds_state_text(tmp_path, text, "fifo.json") is False  # no wait, no file


def test_the_save_before_a_report_is_sent_always_writes(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report that was not taken is sent again on every tick, each time with actual.json
    written first, though its text has not changed since the last write."""
    sup, _, reports, _, _ = world
    written = count_writes(monkeypatch)
    reports.fail = [hub.HubError("down", status=None), hub.HubError("down", status=None)]
    sup.update([placement(desired="stopped")])
    sup.tick()  # the report: saved, then sent and not taken
    written.clear()
    sup.tick()  # sent again with the same seq, saved again first
    assert written.count(supervisor.ACTUAL_FILE) == 1 and written[0] == supervisor.ACTUAL_FILE
    assert reports.fail == [] and reports.sent == []
    written.clear()
    sup.tick()  # taken: the record settles, a change written at the end of the tick
    assert [b["seq"] for _, b in reports.sent] == [1]
    assert written.count(supervisor.ACTUAL_FILE) == 2
    written.clear()
    sup.save()  # every save but the end of a tick's writes
    assert written.count(supervisor.ACTUAL_FILE) == 1


@pytest.mark.parametrize(
    "content",
    [b"not json", b'{"exit_code": NaN}', b"\xff\xfe{}", b'{"exit_code": "1"}', b"[1, 2]", b""],
)
def test_a_malformed_limit_file_gives_no_exit_code(world: Any, content: bytes) -> None:
    sup, _, _, _, _ = world
    target = sup.targets["local"]
    path = sup._limit_file("plc-0003", target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    assert sup._limit_exit_code("plc-0003", target) is None
    path.write_bytes(b'{"exit_code": 75}')
    assert sup._limit_exit_code("plc-0003", target) == 75


def test_a_bug_reading_the_limit_file_is_not_taken_for_no_exit_code(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity.runner import limitread

    sup, _, _, _, _ = world
    target = sup.targets["local"]

    def broken(path: str, *, under: str) -> str | None:
        raise TypeError("a bug")

    monkeypatch.setattr(limitread, "read", broken)
    with pytest.raises(TypeError, match="a bug"):
        sup._limit_exit_code("plc-0003", target)


def test_the_context_takes_the_forge_kind_from_the_runners_own_list(world: Any) -> None:
    """tsk-hbe2rrx3h2ja: the kind the records carry is `[forges]`'s for the repository's host
    (gitlab.com built in), never anything the placement says."""
    sup, _, _, _, _ = world
    target = sup.targets["local"]
    place = workspace.locate(target.workspaces, "maity", "agent-3")
    stub = sup.cfg.harnesses["stub"]

    def kind(repository: str, **extra: Any) -> str:
        p = placement()
        p["workspace"] = {**p["workspace"], "repository": repository, **extra}
        return str(sup._context(p, stub, place, target).forge)

    assert kind("https://github.com/oliver-zehentleitner/maity") == "github"
    assert kind("https://gitlab.com/g/p") == "gitlab"
    assert kind("https://gitlab.example.org/g/p", forge="gitlab") == "github"  # not the hub's
    sup.cfg = replace(sup.cfg, forges=(("gitlab.com", "gitlab"), ("gitlab.example.org", "gitlab")))
    assert kind("https://gitlab.example.org/g/p") == "gitlab"


NO_KEY = object()  # a placement from a hub before card 2b, which carries no `forge_kind`


@pytest.mark.parametrize(
    ("hub_kind", "expected"),
    [
        (NO_KEY, None),  # an older hub: no key, no line
        (None, None),  # unlisted on the hub, github here
        ("gitlab", "placement plc-0003: the hub reads host github.com as gitlab"),
        (42, "placement plc-0003: the hub names an unknown forge kind of type int"),
        (
            {"k": "<<HUB-TEXT>>"},
            "placement plc-0003: the hub names an unknown forge kind of type dict",
        ),
        ("k" * 5000, "placement plc-0003: the hub names an unknown forge kind 'kkkk"),
    ],
)
def test_each_start_logs_where_the_hubs_forge_kind_differs(
    world: Any, hub_kind: Any, expected: str | None
) -> None:
    """Card 2b (tsk-7g73s1b8zc3t): the hub's `forge_kind` is compared with `[forges]` at each
    start and only logged; the placement starts as `[forges]` has it either way."""
    sup, backend, _, _, logs = world
    recorded(sup.cfg)
    p = placement()
    if hub_kind is not NO_KEY:
        p["workspace"] = {**p["workspace"], "forge_kind": hub_kind}
    sup.update([p])
    settle(sup)
    assert len(backend.started) == 1
    lines = [line for line in logs if "forge kind" in line or "the hub reads host" in line]
    if expected is None:
        assert lines == []
    else:
        assert len(lines) == 1 and lines[0].startswith(expected), lines
        assert lines[0].endswith("the runner's [forges] decides")
        assert "<<HUB-TEXT>>" not in lines[0] and len(lines[0]) < 200, lines
