"""The runner's side and maity's side of a push to a GitLab repository, together: the runner
offers a push key (`pushkey.offer`: the agent, then the `push_ssh` record), and `maity git
push` reads that record and pushes through the ssh it names.

The clone, the bare repository and the stand-in for ssh are test_gitpush_ssh.py's. In the
first test the agent's tools are test_pushkey.py's stand-ins, so the socket is a plain file and
maity's look at it is stood in for. The second runs the real `ssh-agent`, `ssh-add` and
`ssh-keygen` with a throwaway key and maity's real look at the socket; it is skipped where a
tool is missing or no Unix socket can be opened.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, pushkey
from maity_runner.asuser import AsUser
from test_gitpush_ssh import (  # noqa: F401 - `placed` and `short_dir` are fixtures
    BRANCH,
    HOST,
    HOST_KEY,
    REPOSITORY,
    calls,
    head_of,
    placed,
    refused,
    remote_refs,
    short_dir,
)
from test_pushkey import FINGERPRINT, KEY, stand_ins

from maity import cli, clonecheck, gitpush


def test_the_record_the_runner_writes_is_the_one_maity_pushes_with(
    placed: dict[str, Any],  # noqa: F811 - the fixture
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    room = tmp_path / "room"
    room.mkdir()
    tools: Path = placed["ssh"].parent  # the stand-in ssh is there already
    stand_ins(tools, room, ("ssh-agent", "ssh-add", "ps", "kill"))
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ.get('PATH', os.defpath)}")
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 4096)  # pytest's paths; a plain file
    monkeypatch.setattr(gitpush, "check_agent", lambda agent: None)
    agent_dir: Path = placed["private"].parent
    under = agent_dir.parent.parent
    placed["record"].write_text("")  # nothing written by hand: the record is the runner's
    material = pushkey.KeyMaterial(KEY, 22, (HOST_KEY,))
    assert pushkey.offer(AsUser(), agent_dir, under, material, REPOSITORY) == FINGERPRINT
    sock = agent_dir / "push" / "agent.sock"
    assert placed["record"].read_text() == f"v1\n{placed['ssh']}\n{sock}\n22\n{HOST_KEY}\n"
    assert cli.main(["git", "push"]) == 0
    assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out
    assert remote_refs(placed)[f"refs/heads/{BRANCH}"] == head_of(placed, BRANCH)
    asked, pushed = calls(placed)
    for call in (asked, pushed):
        assert f"IdentityAgent={sock}" in call["argv"]
        assert call["hosts"] == f"{HOST_KEY}\n" and call["argv"][-2] == f"git@{HOST}"
    # The key withdrawn: the record is empty, and maity refuses in words before any ssh.
    assert pushkey.withdraw(AsUser(), agent_dir, under) is True
    assert "the runner offers no push key" in refused(["git", "push"], capsys)
    assert len(calls(placed)) == 2


def test_the_same_with_a_real_agent_and_maitys_own_look_at_its_socket(
    placed: dict[str, Any],  # noqa: F811 - the fixture
    short_dir: Path,  # noqa: F811 - the fixture
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for tool in ("ssh-agent", "ssh-add", "ssh-keygen"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed here")
    if placed["socket"] is None:  # the fixture could open no socket either
        pytest.skip("this process may open no Unix socket (a sandbox that blocks them)")
    # The runner's layout again, under a path short enough for a real socket.
    records = Path(os.path.realpath(short_dir)) / "st" / "agents" / "plc-0003" / "git"
    records.parent.parent.parent.mkdir()
    for step in (records.parent.parent, records.parent, records):
        step.mkdir(mode=0o700)
        step.chmod(0o700)
    for name in (clonecheck.GIT_PATH.name, gitpush.PUSH):
        (records / name).write_bytes((placed["private"] / name).read_bytes())
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(records))
    agent_dir, under = records.parent, records.parent.parent.parent
    sock = agent_dir / "push" / "agent.sock"
    if pushkey.path_problem(sock) is not None:
        pytest.skip(f"no temporary directory short enough for a Unix socket ({short_dir})")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    # The stand-in ssh first, so the record names it; the agent's tools are the real ones.
    tools: Path = placed["ssh"].parent
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ.get('PATH', os.defpath)}")
    key = tmp_path / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "throwaway", "-f",
                    str(key)], check=True, capture_output=True, timeout=60)  # fmt: skip
    material = pushkey.KeyMaterial(pushkey.read_key(key), 22, (HOST_KEY,))
    try:
        shown = pushkey.offer(AsUser(), agent_dir, under, material, REPOSITORY)
    except pushkey.Unavailable as exc:
        if "ssh-add did not load the key" in str(exc):
            pytest.fail(f"ssh-add did not take the key on stdin (Q4 of tsk-qdcg3ecg11kw): {exc}")
        raise
    try:
        assert shown.startswith("SHA256:")
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.connect(str(sock))  # somebody listens: the real agent
        probe.close()
        assert cli.main(["git", "push"]) == 0  # maity's own look at the socket passed
        assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out
        assert remote_refs(placed)[f"refs/heads/{BRANCH}"] == head_of(placed, BRANCH)
        assert all(f"IdentityAgent={sock}" in call["argv"] for call in calls(placed))
    finally:
        assert pushkey.withdraw(AsUser(), agent_dir, under) is True
    assert (records / gitpush.PUSH_SSH).read_text() == ""
    assert "the runner offers no push key" in refused(["git", "push"], capsys)
