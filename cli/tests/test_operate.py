from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from maity_runner import cli as runner_cli
from maity_runner import config, operate, scratch, serve, supervisor, targets, tmux, workspace

from maity import hub, state
from maity import session as session_module

CONFIG = """\
[hub]
url = "https://hub.example"
state_dir = "{root}/st"

[limits]
projects = ["oliver/maity"]
repositories = ["github.com/oliver-zehentleitner/*"]
require_local_approval = {approval}

[backend.local]
workspaces = "{root}/ws"

[harness.stub]
"""


def setup(tmp_path: Path, approval: bool = False) -> Path:
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(root=tmp_path, approval=str(approval).lower()))
    (tmp_path / "st").mkdir(mode=0o700)
    state.save_state(
        tmp_path / "st",
        {
            "pid": 1,
            "placements": [
                {
                    "id": "plc-0003",
                    "project": "oliver/maity",
                    "project_id": "maity",
                    "agent": "agent-f",
                }
            ],
        },
        name=serve.STATUS_FILE,
    )
    return path


def test_logs_by_agent_handle(tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    path = setup(tmp_path)
    logs = tmp_path / "st" / targets.LOGS
    logs.mkdir()
    (logs / "plc-0003.log").write_bytes(b"maity stub: exit 0\n")
    assert runner_cli.main(["logs", "agent-f", "--config", str(path)]) == 0
    assert capsysbinary.readouterr().out == b"maity stub: exit 0\n"


def test_logs_of_an_unknown_placement_is_refused(tmp_path: Path) -> None:
    path = setup(tmp_path)
    assert runner_cli.main(["logs", "agent-z", "--config", str(path)]) == session_module.EXIT_USAGE


def test_approve_needs_the_setting(tmp_path: Path) -> None:
    path = setup(tmp_path)
    assert (
        runner_cli.main(["approve", "plc-0003", "--config", str(path)]) == session_module.EXIT_USAGE
    )


def test_a_held_placement_starts_after_approve(tmp_path: Path) -> None:
    path = setup(tmp_path, approval=True)
    cfg = config.load(path)
    from test_supervisor import FakeTmux, placement, recorded

    backend = FakeTmux()
    sup = supervisor.Supervisor(cfg, backend, None, print, {})  # type: ignore[arg-type]
    recorded(cfg)
    sup.update([placement()])
    sup.tick()
    assert (sup.records["plc-0003"].state, sup.records["plc-0003"].reason) == (
        "pending", "awaiting_operator"
    )  # fmt: skip
    assert runner_cli.main(["approve", "agent-f", "--config", str(path)]) == 0
    sup.tick()
    for task in list(sup.tasks.values()):
        task.join(5)
    assert len(backend.started) == 1


def test_stop_all_is_refused_while_the_service_runs(tmp_path: Path) -> None:
    path = setup(tmp_path)
    with serve.one_service(tmp_path / "st"):
        assert runner_cli.main(["stop-all", "--config", str(path)]) == session_module.EXIT_USAGE


@contextmanager
def held_elsewhere(path: Path) -> Iterator[None]:
    """`path` locked as another process holds it: its own open file, so flock contends."""
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def test_stop_all_and_gc_yes_say_why_while_the_service_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = setup(tmp_path)
    reached: list[str] = []

    def targets_reached(cfg: config.Config) -> list[Any]:
        reached.append("targets")
        return []

    monkeypatch.setattr(operate, "_targets", targets_reached)
    with held_elsewhere(tmp_path / "st" / serve.LOCK_FILE):
        assert runner_cli.main(["stop-all", "--config", str(path)]) == session_module.EXIT_USAGE
        assert capsys.readouterr().err == (
            "maity-runner: the runner service is running and would start the agents again; "
            "stop it first (systemctl stop maity-runner, or end `maity-runner serve`)\n"
        )
        code = runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)])
        assert code == session_module.EXIT_USAGE
        assert capsys.readouterr().err == (
            "maity-runner: the runner service is running; stop it before removing workspaces, "
            "or run gc without --yes to list them\n"
        )
    assert reached == []  # no target was reached before the refusal


def test_a_serve_started_under_stop_all_is_refused_before_it_builds_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """stop-all holds the service's lock to its end: a `serve` started meanwhile (a unit's
    restart) ends with 78 before it probes a harness or builds the service."""
    path = setup(tmp_path)
    built: list[str] = []
    answered: list[int] = []

    def open_service(*args: Any, **kwargs: Any) -> Any:
        built.append("open_service")

    # Paired as far as serve's own checks go: what is under test is what comes after them.
    monkeypatch.setattr(serve, "paired_key", lambda cfg, runner_state: None)
    monkeypatch.setattr(serve, "open_service", open_service)

    def stop_all(cfg: config.Config, args: Any) -> int:
        answered.append(runner_cli.main(["serve", "--config", str(path)]))
        return 0

    monkeypatch.setattr(operate, "_stop_all", stop_all)
    assert runner_cli.main(["stop-all", "--config", str(path)]) == 0
    assert answered == [serve.EXIT_CONFIG] and built == []
    assert "cannot start: another `maity-runner serve` already runs on" in capsys.readouterr().err


def test_stop_all_ends_every_agent_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_supervisor import FakeTmux

    path = setup(tmp_path)
    backend = FakeTmux()
    backend.live["maity_maity_agent-f"] = tmux.Session("maity_maity_agent-f", False, None, 9,
                                                       "plc-0003", 1)  # fmt: skip
    backend.live["maity_other"] = tmux.Session("maity_other", False, None, 8, None, None)
    monkeypatch.setattr(supervisor, "local_backend", lambda cfg: backend)

    def terminated(session: tmux.Session) -> None:
        backend.terminated.append(session.name)
        backend.exit(session.name, 143)

    monkeypatch.setattr(backend, "terminate", terminated)
    assert runner_cli.main(["stop-all", "--grace", "2", "--config", str(path)]) == 0
    assert backend.terminated == ["maity_maity_agent-f"]  # an unlabelled session is not ours
    assert backend.killed == ["maity_maity_agent-f"]
    assert "ended maity_maity_agent-f" in capsys.readouterr().out


def test_gc_lists_and_only_removes_with_yes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-g")
    place.path.mkdir(parents=True)
    git(place.path, "init", "-q")
    (place.path / "draft.txt").write_text("unsaved")
    workspace.record(cfg.state_dir, place, "agt-g", "plc-0007")  # no placement any more
    monkeypatch.setattr(operate, "credential_revoked", lambda place, as_user: True)
    monkeypatch.setattr(operate, "_active_with_skills", lambda cfg: (set(), set(), set(), set()))
    assert runner_cli.main(["gc", "--revoked", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "agent agt-g  credential revoked" in out and "?? draft.txt" in out
    assert place.path.exists()
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    assert not place.path.exists()
    assert str(place.path) not in workspace.records(cfg.state_dir)


def test_gc_runs_no_hook_of_the_clone(tmp_path: Path) -> None:
    clone = tmp_path / "c"
    clone.mkdir()
    git(clone, "init", "-q")
    marker = tmp_path / "ran"
    with (clone / ".git" / "config").open("a") as fh:
        fh.write(f"[core]\n\tfsmonitor = touch {marker}\n\tpager = touch {marker}\n")
    operate.unsaved_work(clone)
    assert not marker.exists()


def test_gc_needs_revoked_or_scratch(tmp_path: Path) -> None:
    path = setup(tmp_path)
    assert runner_cli.main(["gc", "--config", str(path)]) == session_module.EXIT_USAGE


def test_workspace_claim(tmp_path: Path) -> None:
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    clone = cfg.local.workspaces / "maity" / "agent-h"
    clone.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    code = runner_cli.main(
        ["workspace", "claim", "maity/agent-h", "--agent", "agt-h", "--config", str(path)]
    )
    assert code == 0
    assert workspace.records(cfg.state_dir)[str(clone.resolve())]["agent"] == "agt-h"
    again = ["workspace", "claim", "maity/agent-h", "--agent", "agt-x",
             "--config", str(path)]  # fmt: skip
    assert runner_cli.main(again) == session_module.EXIT_USAGE
    assert runner_cli.main([*again, "--force"]) == 0


def test_workspace_claim_refuses_a_path_outside(tmp_path: Path) -> None:
    path = setup(tmp_path)
    code = runner_cli.main(
        ["workspace", "claim", "../x", "--agent", "agt-h", "--config", str(path)]
    )
    assert code == session_module.EXIT_USAGE


# --- review round: gc never runs the clone's code, never removes what it could not read ----


def revoked_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "agent-g") -> Any:
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    place = workspace.locate(cfg.local.workspaces, "maity", name)
    place.path.mkdir(parents=True)
    git(place.path, "init", "-q")
    (place.path / "draft.txt").write_text("unsaved")
    workspace.record(cfg.state_dir, place, "agt-g", "plc-0007")
    monkeypatch.setattr(operate, "credential_revoked", lambda place, as_user: True)
    monkeypatch.setattr(operate, "_active_with_skills", lambda cfg: (set(), set(), set(), set()))
    return path, place


@pytest.mark.parametrize(
    "plant",
    [
        "attributes",  # a filter driver, run by `git status`
        "gpg",  # gpg.program with log.showSignature, run by `git log`
        "alias",
        "include",
        "commondir",  # config and info/attributes read from wherever commondir points
        "config.worktree",
    ],
)
def test_a_clone_with_configuration_that_runs_code_is_not_inspected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    plant: str,
) -> None:  # fmt: skip
    path, place = revoked_clone(tmp_path, monkeypatch)
    marker = tmp_path / "ran"
    config_file = place.path / ".git" / "config"
    with config_file.open("a") as fh:
        if plant == "attributes":
            (place.path / ".git" / "info").mkdir(exist_ok=True)
            (place.path / ".git" / "info" / "attributes").write_text("* filter=x\n")
            fh.write(f'[filter "x"]\n\tclean = touch {marker}\n')
        elif plant == "gpg":
            fh.write(f"[log]\n\tshowSignature = true\n[gpg]\n\tprogram = touch {marker}\n")
        elif plant in ("commondir", "config.worktree"):
            other = tmp_path / "elsewhere"
            # Lock files come and go with git's background maintenance: never copied.
            shutil.copytree(place.path / ".git", other, ignore=shutil.ignore_patterns("*.lock"))
            (other / "info" / "attributes").write_text("* filter=x\n")
            with (other / "config").open("a") as other_fh:
                other_fh.write(f'[filter "x"]\n\tclean = touch {marker}\n')
            (place.path / ".git" / plant).write_text(f"{other}\n")
        elif plant == "alias":
            fh.write(f"[alias]\n\tstatus = !touch {marker}\n")
        else:
            fh.write(f"[include]\n\tpath = {tmp_path}/evil\n")
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "not inspected" in out and "not removed" in out
    assert place.path.exists() and not marker.exists()


@pytest.mark.parametrize(
    "plant",
    [
        "config-symlink",  # the checked file is a link to one that sets a filter
        "info-symlink",  # info/ points at a directory with attributes
        "objects-symlink",  # an allowed name, but a link
        "hooks-file",  # an allowed name with the wrong type
        "alternates",  # another object store
        "huge-config",
    ],
)
def test_a_git_directory_not_laid_out_like_a_clone_is_not_inspected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    plant: str,
) -> None:  # fmt: skip
    path, place = revoked_clone(tmp_path, monkeypatch)
    dot_git = place.path / ".git"
    marker = tmp_path / "ran"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if plant == "config-symlink":
        evil = elsewhere / "config"
        evil.write_text(
            (dot_git / "config").read_text() + f'[filter "x"]\n\tclean = touch {marker}\n'
        )
        (dot_git / "config").unlink()
        (dot_git / "config").symlink_to(evil)
    elif plant == "info-symlink":
        (elsewhere / "attributes").write_text("* filter=x\n")
        shutil.rmtree(dot_git / "info")
        (dot_git / "info").symlink_to(elsewhere)
    elif plant == "objects-symlink":
        shutil.move(str(dot_git / "objects"), str(elsewhere / "objects"))
        (dot_git / "objects").symlink_to(elsewhere / "objects")
    elif plant == "hooks-file":
        shutil.rmtree(dot_git / "hooks")
        (dot_git / "hooks").write_text("")
    elif plant == "alternates":
        (dot_git / "objects" / "info").mkdir(exist_ok=True)
        (dot_git / "objects" / "info" / "alternates").write_text(f"{elsewhere}\n")
    else:
        with (dot_git / "config").open("a") as fh:
            fh.write("# padding\n" * 8000)
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "not inspected" in out and "not removed" in out
    assert place.path.exists() and not marker.exists()


def test_the_operators_git_environment_does_not_hide_a_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path, place = revoked_clone(tmp_path, monkeypatch)
    for key, value in {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "status.showUntrackedFiles",
                       "GIT_CONFIG_VALUE_0": "no"}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    assert runner_cli.main(["gc", "--revoked", "--config", str(path)]) == 0
    assert "?? draft.txt" in capsys.readouterr().out


def test_a_clone_without_head_is_not_read_as_its_parent_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path, place = revoked_clone(tmp_path, monkeypatch)
    parent = place.path.parent.parent
    git(parent, "init", "-q")
    (parent / ".gitignore").write_text("*\n")  # the parent sees nothing to keep
    (place.path / ".git" / "HEAD").unlink()
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    assert "git failed" in capsys.readouterr().out and place.path.exists()


def test_a_git_failure_keeps_the_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path, place = revoked_clone(tmp_path, monkeypatch)
    (place.path / ".git" / "HEAD").write_text("garbage\n")  # git exits 128
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    assert "git failed" in capsys.readouterr().out and place.path.exists()


def test_a_record_pointing_outside_the_workspaces_is_never_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, _place = revoked_clone(tmp_path, monkeypatch)
    cfg = config.load(path)
    important = tmp_path / "operator-home" / "important"
    important.mkdir(parents=True)
    records = workspace.records(cfg.state_dir)
    records[str(important)] = {
        "project": "oliver/maity",
        "project_id": "maity",
        "agent": "agt-z",
        "placement_id": "plc-9",
    }
    state.save_state(cfg.state_dir, records, name=workspace.RECORDS)
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    assert important.exists()


def test_a_clone_an_active_placement_continues_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, place = revoked_clone(tmp_path, monkeypatch)
    monkeypatch.setattr(
        operate, "_active_with_skills", lambda cfg: ({("maity", "agent-g")}, set(), set(), set())
    )
    assert runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)]) == 0
    assert place.path.exists()


def test_gc_yes_is_refused_while_the_service_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, place = revoked_clone(tmp_path, monkeypatch)
    with serve.one_service(tmp_path / "st"):
        code = runner_cli.main(["gc", "--revoked", "--yes", "--config", str(path)])
    assert code == session_module.EXIT_USAGE and place.path.exists()


def test_logs_on_a_terminal_show_escapes_instead_of_running_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = setup(tmp_path)
    logs = tmp_path / "st" / targets.LOGS
    logs.mkdir()
    (logs / "plc-0003.log").write_bytes(b"ok\n\x1b]52;c;ZXZpbA==\x07\n")
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    assert runner_cli.main(["logs", "plc-0003", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\\x1b]52" in out


def test_an_exact_placement_id_wins_over_a_handle(tmp_path: Path) -> None:
    path = setup(tmp_path)
    state.save_state(
        tmp_path / "st",
        {"placements": [{"id": "plc-0003", "agent": "plc-0004"}, {"id": "plc-0004", "agent": "x"}]},
        name=serve.STATUS_FILE,
    )
    cfg = config.load(path)
    assert operate._placement_id(cfg, "plc-0004") == "plc-0004"


def test_a_placement_id_with_a_trailing_newline_is_not_taken(tmp_path: Path) -> None:
    path = setup(tmp_path)
    state.save_state(
        tmp_path / "st",
        {"placements": [{"id": "plc-0003\n", "agent": "agent-3"},
                        {"id": "plc-0004", "agent": "agent-4"}]},
        name=serve.STATUS_FILE,
    )  # fmt: skip
    cfg = config.load(path)
    assert operate._placement_id(cfg, "plc-0004") == "plc-0004"
    assert operate._placement_id(cfg, "agent-4") == "plc-0004"
    assert operate._placement_id(cfg, "plc-0005") == "plc-0005"  # not seen, but an id
    with pytest.raises(operate.Refused):  # the status entry with the newline is not read
        operate._placement_id(cfg, "agent-3")
    with pytest.raises(operate.Refused):
        operate._placement_id(cfg, "plc-0005\n")


def test_only_an_exact_credential_revoked_code_counts(monkeypatch: pytest.MonkeyPatch,
                                                       tmp_path: Path) -> None:  # fmt: skip
    place = workspace.Workspace(tmp_path, "maity", "c")
    (tmp_path / ".git" / "maity").mkdir(parents=True)
    (tmp_path / ".git" / "maity" / "credential").write_text("mty1.x.y")

    def answer(stderr: str) -> Any:
        return lambda *a, **k: subprocess.CompletedProcess([], 1, "", stderr)

    monkeypatch.setattr(
        "maity_runner.operate.subprocess.run",
        answer("maity: GET /api/v1/me: credential_revoked: revoked"),
    )
    assert operate.credential_revoked(place)
    monkeypatch.setattr(
        "maity_runner.operate.subprocess.run", answer("maity: hub says the credential_revoked flag")
    )
    assert not operate.credential_revoked(place)


def _no_sessions(monkeypatch: pytest.MonkeyPatch) -> Any:
    from test_supervisor import FakeTmux

    backend = FakeTmux()
    monkeypatch.setattr(supervisor, "local_backend", lambda cfg: backend)
    return backend


@pytest.mark.parametrize("layout", ["holder", "former"])
def test_gc_scratch_lists_then_removes_what_no_active_placement_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    layout: str,
) -> None:  # fmt: skip
    """In the holder `<root>/.scratch/<project>` and in a former per-project `.scratch` alike
    (tsk-c7zzd440x8pn): what no active placement names is listed, then removed."""
    _no_sessions(monkeypatch)
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    holder = (cfg.local.workspaces / workspace.SCRATCH / "maity" if layout == "holder"
              else cfg.local.workspaces / "maity" / workspace.SCRATCH)  # fmt: skip
    for name in ("plc-0001", "plc-0002"):
        (holder / name / "tmp").mkdir(parents=True)
        (holder / name / "tmp" / "venv.bin").write_bytes(b"z" * 2000)
    (holder / "not-a-placement").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("k")
    (holder / "plc-0009").symlink_to(elsewhere)
    monkeypatch.setattr(
        operate, "_active_with_skills", lambda cfg: (set(), set(), {"plc-0002"}, set())
    )
    assert runner_cli.main(["gc", "--scratch", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert f"{holder / 'plc-0001'}: removable" in out and "plc-0002" not in out
    assert "not-a-placement: not a placement's; left as it is" in out
    assert f"{holder / 'plc-0009'}: not a placement's; left as it is" in out  # a link
    assert (holder / "plc-0001").is_dir()  # listed only
    assert runner_cli.main(["gc", "--scratch", "--yes", "--config", str(path)]) == 0
    assert not (holder / "plc-0001").exists() and (holder / "plc-0002").is_dir()
    assert (elsewhere / "keep").exists() and (holder / "not-a-placement").is_dir()
    (entry,) = scratch.removals(cfg.state_dir, 10)
    assert entry["placement"] == "plc-0001" and entry["why"] == "gc"
    assert entry["size_bytes"] >= 2000


def test_gc_scratch_leaves_a_name_with_a_trailing_newline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _no_sessions(monkeypatch)
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    holder = cfg.local.workspaces / "maity" / workspace.SCRATCH
    (holder / "plc-0001" / "tmp").mkdir(parents=True)
    (holder / "plc-0002\n" / "tmp").mkdir(parents=True)
    other = cfg.local.workspaces / "maity\n" / workspace.SCRATCH / "plc-0003"
    (other / "tmp").mkdir(parents=True)
    monkeypatch.setattr(operate, "_active_with_skills", lambda cfg: (set(), set(), set(), set()))
    assert runner_cli.main(["gc", "--scratch", "--yes", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "plc-0002\\n: not a placement's; left as it is" in out
    assert not (holder / "plc-0001").exists()  # the plain id is still taken
    assert (holder / "plc-0002\n").is_dir() and other.is_dir()
    assert [e["placement"] for e in scratch.removals(cfg.state_dir, 10)] == ["plc-0001"]


def test_status_shows_the_sizes_and_the_removals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = setup(tmp_path)
    cfg = config.load(path)
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    state.save_state(cfg.state_dir, {"placements": [{"id": "plc-0003", "project": "o/m",
                                                     "generation": 1, "desired": "running"}]},
                     name=serve.STATUS_FILE)  # fmt: skip
    state.save_state(cfg.state_dir, {"plc-0003": {"state": "running", "clone_bytes": 3 * 1024**2,
                                                  "scratch_bytes": 512}},
                     name=supervisor.ACTUAL_FILE)  # fmt: skip
    scratch.log_removal(cfg.state_dir, "plc-0001", Path("/w/m/.scratch/plc-0001"), 2048, "closed")
    assert runner_cli.main(["status", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "disk     clone 3.0 MiB, scratch 512 B" in out and "removed" not in out
    assert runner_cli.main(["status", "--removed", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "plc-0001  2.0 KiB  closed  /w/m/.scratch/plc-0001" in out
    assert runner_cli.main(["status", "--removed", "--json", "--config", str(path)]) == 0
    view = json.loads(capsys.readouterr().out)
    assert view["placements"][0]["scratch_bytes"] == 512
    assert view["removed"][0]["placement"] == "plc-0001"


class _Answer:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _hub_answers(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    service = type("S", (), {"client": _Answer(answer)})()
    monkeypatch.setattr(serve, "open_service", lambda cfg, state_: service)


def test_gc_scratch_keeps_every_scratch_unless_the_hub_gave_a_whole_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _no_sessions(monkeypatch)
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    room = cfg.local.workspaces / "maity" / workspace.SCRATCH / "plc-0001"
    room.mkdir(parents=True)
    argv = ["gc", "--scratch", "--yes", "--config", str(path)]
    # A failed read is never "nothing active": gc refuses.
    _hub_answers(monkeypatch, hub.HubError("401 credential_revoked", code="credential_revoked",
                                           status=401))  # fmt: skip
    assert runner_cli.main(argv) == session_module.EXIT_USAGE
    assert "cannot ask the hub which placements are active" in capsys.readouterr().err
    # An answer that is not a list refuses too.
    _hub_answers(monkeypatch, {"items": None})
    assert runner_cli.main(argv) == session_module.EXIT_USAGE
    assert "did not answer with a list" in capsys.readouterr().err
    # One item it cannot read: every scratch is kept.
    _hub_answers(monkeypatch, {"items": [{"id": "not-a-placement"}]})
    assert runner_cli.main(argv) == 0
    assert "every scratch is kept" in capsys.readouterr().out
    assert room.is_dir()
    # A whole list without it: removed.
    _hub_answers(monkeypatch, {"items": []})
    assert runner_cli.main(argv) == 0
    assert not room.exists()


def test_gc_scratch_keeps_a_scratch_while_a_session_of_its_placement_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    backend = _no_sessions(monkeypatch)
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    room = cfg.local.workspaces / "maity" / workspace.SCRATCH / "plc-0001"
    room.mkdir(parents=True)
    argv = ["gc", "--scratch", "--yes", "--config", str(path)]
    _hub_answers(monkeypatch, {"items": []})  # the hub reads it as not active
    # A session the stopped service left, even a dead pane: kept.
    backend.live["maity_maity_agent-1"] = tmux.Session("maity_maity_agent-1", True, 0, 9,
                                                       "plc-0001", 1)  # fmt: skip
    assert runner_cli.main(argv) == 0
    assert "kept (a session of the placement is still there)" in capsys.readouterr().out
    assert room.is_dir()
    # Sessions that cannot be read: every scratch is kept.
    del backend.live["maity_maity_agent-1"]

    def unreadable() -> dict[str, tmux.Session]:
        raise tmux.TmuxError("tmux list-panes failed: boom")

    monkeypatch.setattr(backend, "sessions", unreadable)
    assert runner_cli.main(argv) == 0
    assert "sessions could not be read" in capsys.readouterr().out
    assert room.is_dir()


def test_gc_scratch_removes_nothing_through_a_linked_project_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _no_sessions(monkeypatch)
    path = setup(tmp_path)
    cfg = config.load(path)
    assert cfg.local is not None
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / workspace.SCRATCH / "plc-0001").mkdir(parents=True)
    (elsewhere / workspace.SCRATCH / "plc-0001" / "keep").write_text("k")
    cfg.local.workspaces.mkdir(parents=True, exist_ok=True)
    (cfg.local.workspaces / "maity").symlink_to(elsewhere)
    # In the holder layout too: a project's directory in `<root>/.scratch` that is a link.
    (elsewhere / "inner" / "plc-0002").mkdir(parents=True)
    (elsewhere / "inner" / "plc-0002" / "keep").write_text("k")
    (cfg.local.workspaces / workspace.SCRATCH).mkdir()
    (cfg.local.workspaces / workspace.SCRATCH / "other").symlink_to(elsewhere / "inner")
    _hub_answers(monkeypatch, {"items": []})
    assert runner_cli.main(["gc", "--scratch", "--yes", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    # A link on the way is named in one line and never gone into (the reviews of #2112,
    # A2055): nothing behind it is listed, let alone removed.
    ws = cfg.local.workspaces
    for link in (ws / "maity", ws / workspace.SCRATCH / "other"):
        assert f"scratch  {link}: a link, skipped (not gone into)" in out
    assert "plc-0001" not in out and "plc-0002" not in out
    assert (elsewhere / workspace.SCRATCH / "plc-0001" / "keep").read_text() == "k"
    assert (elsewhere / "inner" / "plc-0002" / "keep").read_text() == "k"
