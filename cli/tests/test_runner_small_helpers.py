"""The runner's small shared answers: who the agents run as, a state file that is not there,
the pairing code, the TOML the runner writes for ordinary values, and the file lock."""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import io
import json
import stat
import sys
import threading
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from maity_runner import (
    asuser,
    capabilities,
    commands,
    config,
    filelock,
    install,
    operate,
    supervisor,
    targets,
    workspace,
)

from maity import state

RAW: dict[str, Any] = {
    "hub": {"url": "https://hub.example"},
    "limits": {"projects": ["oliver/maity"], "repositories": ["github.com/o/*"]},
    "backend": {"local": {"workspaces": "/srv/ws"}},
    "harness": {"stub": {}},
}


def _cfg(tmp_path: Path, layout: str = "single", agent_user: str | None = None) -> config.Config:
    """A local configuration whose backend has `layout` and `agent_user` exactly as given, also
    a pair `config.parse` refuses (agent_user layout without a user)."""
    cfg = config.parse(json.loads(json.dumps(RAW)), tmp_path / "runner.toml")
    assert cfg.local is not None
    local = dataclasses.replace(cfg.local, layout=layout, agent_user=agent_user)
    return dataclasses.replace(cfg, local=local, harnesses={}, state_dir=tmp_path / "st")


# --- who the agents run as -------------------------------------------------------------------


def _target_user(cfg: config.Config) -> str | None:
    backend: Any = object()  # no tmux server: only who the target runs as is read
    return targets.local(cfg, {}, backend=backend).as_user.user


def _local_user(cfg: config.Config) -> str | None:
    assert cfg.local is not None
    return cfg.local.as_user().user


# Each reader of the agents' user: the user its AsUser names. Local.as_user is the one rule;
# Config.as_user (the supervisor, serve, check, the operator's commands) and the local target
# take it from there.
READERS: dict[str, Callable[[config.Config], str | None]] = {
    "local": _local_user,
    "config": lambda cfg: cfg.as_user().user,
    "targets": _target_user,
}

LAYOUTS: list[tuple[str, str | None, str | None]] = [
    ("single", None, None),
    ("single", "maity-agent", None),  # a user named, but not this layout's
    ("agent_user", "maity-agent", "maity-agent"),
    ("agent_user", None, None),
]


@pytest.mark.parametrize(("layout", "agent_user", "expected"), LAYOUTS)
@pytest.mark.parametrize("reader", sorted(READERS))
def test_every_reader_names_the_agents_user_of_the_layout(
    tmp_path: Path, reader: str, layout: str, agent_user: str | None, expected: str | None
) -> None:
    assert READERS[reader](_cfg(tmp_path, layout, agent_user)) == expected


# The agent_user layout with an empty user, which config.parse refuses, so only a Local built
# in code has it: the runner's own user, as `check` read it before, where the supervisor and
# the operator's commands named an empty user (AsUser(""), which ran directly all the same).
@pytest.mark.parametrize("reader", sorted(READERS))
def test_the_agent_user_layout_with_an_empty_user(tmp_path: Path, reader: str) -> None:
    answer = READERS[reader](_cfg(tmp_path, "agent_user", ""))
    assert answer is None
    assert asuser.AsUser(answer).direct


def test_a_configuration_file_cannot_name_the_agent_user_layout_without_a_user(
    tmp_path: Path,
) -> None:
    for agent_user in ("", None):
        raw = json.loads(json.dumps(RAW))
        raw["backend"]["local"]["layout"] = "agent_user"
        if agent_user is not None:
            raw["backend"]["local"]["agent_user"] = agent_user
        with pytest.raises(config.ConfigError) as caught:
            config.parse(raw, tmp_path / "runner.toml")
        said = 'backend.local.agent_user: required with layout = "agent_user"'
        assert said in caught.value.problems


def test_the_ssh_backend_runs_the_agents_commands_as_the_runners_own_user(
    tmp_path: Path,
) -> None:
    cfg = dataclasses.replace(_cfg(tmp_path), local=None)
    assert cfg.as_user() == asuser.AsUser()


@pytest.mark.parametrize(
    ("layout", "agent_user", "user", "separate"),
    [
        ("single", None, None, False),
        ("single", "maity-agent", None, False),
        ("agent_user", "maity-agent", "maity-agent", True),
        ("agent_user", None, None, False),
    ],
)
def test_the_advertised_isolation_names_the_agents_user(
    tmp_path: Path, layout: str, agent_user: str | None, user: str | None, separate: bool
) -> None:
    found = capabilities.build(_cfg(tmp_path, layout, agent_user), {})
    isolation = found["targets"][0]["isolation"]
    assert isolation == {
        "kind": "shared_user",
        "user": user or getpass.getuser(),
        "runner_separate": separate,
    }


def test_the_advertised_isolation_with_an_empty_agents_user(tmp_path: Path) -> None:
    found = capabilities.build(_cfg(tmp_path, "agent_user", ""), {})
    isolation = found["targets"][0]["isolation"]
    assert isolation["user"] == getpass.getuser()
    assert isolation["runner_separate"] is False  # was True, with no user to be separate as


# --- a state file that is not there ----------------------------------------------------------


def test_load_state_reads_a_missing_file_or_directory_as_empty(tmp_path: Path) -> None:
    there = tmp_path / "st"
    there.mkdir(mode=0o700)
    assert state.load_state(there, name="approved.json") == {}  # the directory, no file
    assert state.load_state(tmp_path / "gone") == {}  # no directory
    assert state.load_state(tmp_path / "gone", name="status.json") == {}
    assert state.load_state(tmp_path / "gone" / "deeper", name="status.json") == {}
    (tmp_path / "plain").write_text("not a directory")
    assert state.load_state(tmp_path / "plain", name="status.json") == {}


def test_the_state_readers_answer_empty_without_a_state_directory(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    assert not cfg.state_dir.exists()
    assert supervisor.approved(cfg.state_dir) == {}
    assert workspace.records(cfg.state_dir) == {}
    assert operate._status(cfg) == {}


def test_a_state_directory_that_is_a_dangling_link_is_refused(tmp_path: Path) -> None:
    """Read as no state directory before; load_state refuses a link at the state directory,
    dangling or not, as it does for one that leads somewhere."""
    cfg = _cfg(tmp_path)
    cfg.state_dir.symlink_to(tmp_path / "nowhere")
    with pytest.raises(state.StateError):
        supervisor.approved(cfg.state_dir)
    with pytest.raises(state.StateError):
        workspace.records(cfg.state_dir)
    with pytest.raises(state.StateError):
        operate._status(cfg)


def test_status_without_a_state_directory_is_not_paired_and_not_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "runner.toml"
    path.write_text(
        '[hub]\nurl = "https://hub.example"\n'
        f"state_dir = {install.toml_str(str(tmp_path / 'st'))}\n"
        '[limits]\nprojects = ["oliver/maity"]\nrepositories = ["github.com/o/*"]\n'
        f"[backend.local]\nworkspaces = {install.toml_str(str(tmp_path / 'ws'))}\n"
        "[harness.stub]\n"
    )
    args = argparse.Namespace(config=str(path), json=True, removed=True)
    assert commands.cmd_status(args) == 0
    view = json.loads(capsys.readouterr().out)
    assert view["hub"] is None and view["runner_id"] is None
    assert view["service"] == "not running" and view["connected"] is False
    assert view["placements"] == [] and view["removed"] == []


# --- the pairing code ------------------------------------------------------------------------


def _args(code: str | None = None, code_file: str | None = None) -> argparse.Namespace:
    return argparse.Namespace(code=code, code_file=code_file)


@pytest.mark.parametrize("read", [install._code, commands._code], ids=["install", "pair"])
def test_the_pairing_code_from_each_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: Callable[[argparse.Namespace], str]
) -> None:
    assert read(_args(code="  abc-123\n")) == "abc-123"
    given = tmp_path / "code"
    given.write_text("\nfile-code \n", encoding="utf-8")
    assert read(_args(code_file=str(given))) == "file-code"
    monkeypatch.setattr(sys, "stdin", io.StringIO("stdin-code\n"))
    assert read(_args(code_file="-")) == "stdin-code"


def test_install_refuses_an_empty_pairing_code(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.write_text(" \n")
    for args in (_args(), _args(code=""), _args(code_file=str(empty))):
        with pytest.raises(install.Refused) as caught:
            install._code(args)
        assert str(caught.value) == (
            "the pairing code is empty (--code or --code-file; none is needed once paired)"
        )


def test_pair_refuses_an_empty_pairing_code(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.write_text(" \n")
    for args in (_args(), _args(code=""), _args(code_file=str(empty))):
        with pytest.raises(commands.Refused) as caught:
            commands._code(args)
        assert str(caught.value) == "the pairing code is empty"


def test_install_refuses_a_code_file_it_cannot_read(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(install.Refused) as caught:
        install._code(_args(code_file=str(missing)))
    assert str(caught.value).startswith(f"--code-file {missing}: cannot be read (")
    undecodable = tmp_path / "latin1"
    undecodable.write_bytes(b"caf\xe9\n")
    with pytest.raises(install.Refused) as caught:
        install._code(_args(code_file=str(undecodable)))
    assert str(caught.value).startswith(f"--code-file {undecodable}: cannot be read (")
    with pytest.raises(install.Refused) as caught:
        install._code(_args(code_file=str(tmp_path)))  # a directory
    assert str(caught.value).startswith(f"--code-file {tmp_path}: cannot be read (")


def test_pair_refuses_a_code_file_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As `install` does: a refusal (exit 2), where a missing file was an error (exit 1) and an
    undecodable one a traceback."""
    undecodable = tmp_path / "latin1"
    undecodable.write_bytes(b"caf\xe9\n")
    for given in (tmp_path / "missing", undecodable, tmp_path):
        with pytest.raises(commands.Refused) as caught:
            commands._code(_args(code_file=str(given)))
        assert str(caught.value).startswith(f"--code-file {given}: cannot be read (")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"\xff\n"), encoding="utf-8"))
    with pytest.raises(commands.Refused) as caught:
        commands._code(_args(code_file="-"))
    assert str(caught.value).startswith("--code-file -: cannot be read (")


# --- TOML for ordinary values ----------------------------------------------------------------

ORDINARY = ["https://hub.example", "https://hub.example:8443/x", "~/.local/state/maity-runner",
            "/var/lib/maity-runner/state", "github.com", "a-b_c.d:443"]  # fmt: skip


@pytest.mark.parametrize("value", ORDINARY)
def test_an_ordinary_value_is_one_plain_toml_string(value: str) -> None:
    assert install.toml_str(value) == '"' + value + '"' == json.dumps(value)
    assert tomllib.loads(f"k = {install.toml_str(value)}\n") == {"k": value}


def test_the_starter_configurations_read_back_as_written() -> None:
    pair = tomllib.loads(commands.starter_config("https://hub.example"))
    assert pair == {"hub": {"url": "https://hub.example", "state_dir": config.DEFAULT_STATE_DIR}}
    installed = tomllib.loads(install.starter_config("https://hub.example"))
    assert installed == {
        "hub": {"url": "https://hub.example", "state_dir": str(install.STATE_DIR)},
        "backend": {"local": {"workspaces": str(install.WORKSPACES)}},
    }


# --- the remote path -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "plain"),
    [("/home/agent", True), ("/", True), ("/a.b/c_d-e", True), ("relative", False),
     ("/with space", False), ("/x+y", False), ("/x\n", False), ("", False)],
)  # fmt: skip
def test_an_ssh_workspaces_path_and_a_remote_home_are_held_to_one_shape(
    path: str, plain: bool
) -> None:
    assert bool(config.REMOTE_PATH.fullmatch(path)) is plain
    assert config.REMOTE_PATH is asuser.REMOTE_PATH


# --- the file lock ---------------------------------------------------------------------------


def test_the_file_lock_is_exclusive_private_and_let_go_on_exit(tmp_path: Path) -> None:
    """A second open of the same path is refused without waiting while the first holds it,
    even in one process; the file is made 0600; leaving the `with` lets it go."""
    path = tmp_path / "some.lock"
    with filelock.exclusive(path, wait=False):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        with pytest.raises(filelock.Held):
            with filelock.exclusive(path, wait=False):
                pass
    with filelock.exclusive(path, wait=True):  # free again: taken at once
        pass


def test_the_file_lock_waits_for_its_holder(tmp_path: Path) -> None:
    path = tmp_path / "some.lock"
    inside = threading.Event()

    def waiter() -> None:
        with filelock.exclusive(path, wait=True):
            inside.set()

    with filelock.exclusive(path, wait=False):
        thread = threading.Thread(target=waiter, daemon=True)
        thread.start()
        assert not inside.wait(0.3)
    assert inside.wait(10)
    thread.join(10)


def test_the_file_lock_leaves_other_errors_to_its_caller(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        with filelock.exclusive(tmp_path / "missing" / "some.lock", wait=False):
            pass
