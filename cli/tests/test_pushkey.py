"""A repository's push key on the runner (pushkey.py): the configuration keys, the key source
and its file checks, the path rules, who gets an agent, and the agent's start and end.

The agent's tools are stand-ins here (`ssh-agent`, `ssh-add`, `ps`, `kill` first on PATH):
each writes down its arguments, its whole environment and how many bytes came on standard
input, never the bytes. One test at the end runs the real tools with a throwaway key; it is
skipped where a tool is missing or no Unix socket can be opened, and fails where the tools are
there and `ssh-add` does not take the key on standard input.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, commands, config, pushkey, supervisor
from maity_runner.asuser import AsUser, Ssh
from test_adapters import PLACEMENT, context

from maity import ghpr, gitpush

HOST = "gitlab.example.org"
REPOSITORY = f"{HOST}/g/sub/name"
PLACED = {**PLACEMENT, "workspace": {"repository": f"https://{REPOSITORY}.git"}}
BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIA" + "b" * 42  # the shape of a public host key, no real one
BODY = "b3BlbnNzaC1rZXktdjEAAAAAThrowAwayNotAKey0123456789abcdefghij"
KEY = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{BODY}\n-----END OPENSSH PRIVATE KEY-----\n"
FINGERPRINT = "SHA256:" + "f" * 43
LISTED = f"256 {FINGERPRINT} throwaway (ED25519)\n"
BASE = """\
[hub]
url = "https://hub.example"
state_dir = "{state}"

[limits]
projects = ["oliver/maity"]
repositories = ["{repository}"]

[harness.claude-code]
"""


def parse(text: str) -> config.Config:
    return config.parse(tomllib.loads(text), Path("runner.toml"))


def problems(text: str) -> list[str]:
    with pytest.raises(config.ConfigError) as info:
        parse(text)
    return info.value.problems


def base(state: str = "/srv/state", repository: str = REPOSITORY) -> str:
    return BASE.format(state=state, repository=repository)


def keyed(key: str = "/etc/runner/key", known: str = "/etc/runner/known_hosts",
          port: str = "", forges: bool = True, state: str = "/srv/state") -> str:  # fmt: skip
    listed = f'[forges]\n"{HOST}" = "gitlab"\n' if forges else ""
    return (
        base(state) + listed + f'[repositories."{REPOSITORY}"]\npush_key = "{key}"\n'
        f'[forge_ssh."{HOST}"]\nknown_hosts = "{known}"\n{port}'
    )


# --- the configuration ------------------------------------------------------------------------


def test_a_configuration_without_a_push_key_has_none() -> None:
    cfg = parse(base() + f'[repositories."{REPOSITORY}"]\npull_requests = true\n')
    assert cfg.forge_ssh == {}
    assert cfg.repositories[REPOSITORY].push_key is None
    assert config.RepositoryGrant().push_key is None


def test_a_push_key_and_its_hosts_table_are_read() -> None:
    cfg = parse(keyed(key="~/keys/name", port="port = 2222\n"))
    assert cfg.repositories[REPOSITORY].push_key == Path("~/keys/name").expanduser()
    assert cfg.forge_ssh == {HOST: config.ForgeSsh(Path("/etc/runner/known_hosts"), 2222)}
    assert parse(keyed()).forge_ssh[HOST].port == 22


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (keyed(forges=False), f"forge_ssh.{HOST}: not a host [forges] lists as GitLab"),
        (keyed(forges=False), f"repositories.{REPOSITORY}.push_key: {HOST} is not a host"),
        (keyed(key="keys/name"), "push_key: expected an absolute path to a file"),
        (keyed(known="known_hosts"), "known_hosts: expected an absolute path to a file"),
        (keyed(port="port = 0\n"), f"forge_ssh.{HOST}.port: 1 to 65535"),
        (keyed(port="port = 70000\n"), f"forge_ssh.{HOST}.port: 1 to 65535"),
        (keyed(port='port = "22"\n'), f"forge_ssh.{HOST}.port: expected an integer"),
        (keyed(port="identity = 1\n"), f"forge_ssh.{HOST}.identity: unknown key"),
        (
            base() + f'[forges]\n"{HOST}" = "gitlab"\n[repositories."{REPOSITORY}"]\n'
            'push_key = "/k"\n',
            f'push_key: needs [forge_ssh."{HOST}"] with known_hosts',
        ),
        (
            base() + f'[forges]\n"{HOST}" = "gitlab"\n[repositories."{REPOSITORY}"]\n'
            f'push_key = "/k"\n[forge_ssh."{HOST}"]\nport = 22\n',
            f"forge_ssh.{HOST}.known_hosts: required",
        ),
        (
            base(repository="github.com/o/n") + '[repositories."github.com/o/n"]\n'
            'push_key = "/k"\n',
            "repositories.github.com/o/n.push_key: github.com is not a host [forges] lists",
        ),
        (
            base(repository=f"{HOST}:2222/g/n") + f'[forges]\n"{HOST}" = "gitlab"\n'
            f'[repositories."{HOST}:2222/g/n"]\npush_key = "/k"\n'
            f'[forge_ssh."{HOST}"]\nknown_hosts = "/kh"\n',
            "push_key: the repository entry has a port",
        ),
    ],
)
def test_a_push_key_the_configuration_cannot_use_is_refused(text: str, said: str) -> None:
    assert any(said in line for line in problems(text)), problems(text)


def test_check_explain_names_the_new_keys() -> None:
    told = commands.explain()
    for key in ("repositories.<name>.push_key", "forge_ssh.<host>.known_hosts",
                "forge_ssh.<host>.port"):  # fmt: skip
        assert key in told


# --- the key source: the files -----------------------------------------------------------------


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    key, known = tmp_path / "etc" / "key", tmp_path / "etc" / "known_hosts"
    key.parent.mkdir()
    key.write_text(KEY)
    key.chmod(0o600)
    known.write_text(f"# the forge\n{HOST} ssh-ed25519 {BLOB} a comment\n")
    known.chmod(0o644)
    return {"key": key, "known": known}


def test_the_key_file_is_read_when_it_is_the_runners_own_and_private(
    files: dict[str, Path],
) -> None:
    assert pushkey.read_key(files["key"]) == KEY
    files["key"].write_text(KEY.rstrip("\n"))
    assert pushkey.read_key(files["key"]) == KEY  # ssh-add gets a last line end


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o660, 0o644])
def test_a_key_file_others_can_read_or_write_is_refused(files: dict[str, Path], mode: int) -> None:
    files["key"].chmod(mode)
    with pytest.raises(pushkey.Unavailable, match="can be read or written by group or others"):
        pushkey.read_key(files["key"])


def test_a_key_file_that_is_not_the_runners_plain_file_is_refused(
    files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = files["key"]
    link = tmp_path / "link"
    link.symlink_to(key)
    with pytest.raises(pushkey.Unavailable, match="cannot be opened"):
        pushkey.read_key(link)
    with pytest.raises(pushkey.Unavailable, match="cannot be opened"):
        pushkey.read_key(tmp_path / "missing")
    with pytest.raises(pushkey.Unavailable, match="is not a regular file"):
        pushkey.read_key(key.parent)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo, 0o600)
    with pytest.raises(pushkey.Unavailable, match="is not a regular file"):
        pushkey.read_key(fifo)  # opened without waiting for a writer
    monkeypatch.setattr(os, "getuid", lambda: os.stat(key).st_uid + 1)
    with pytest.raises(pushkey.Unavailable, match="does not belong to the runner's user"):
        pushkey.read_key(key)


@pytest.mark.parametrize(
    "content",
    [b"", b"ssh-ed25519 AAAA public\n", KEY.encode() + b"\xff", KEY.encode().replace(b"b3", b"\0"),
     b"-----BEGIN OPENSSH PRIVATE KEY-----\n" + b"A" * pushkey.KEY_MAX],
    ids=["empty", "a-public-key", "not-ascii", "a-nul", "too-large"],
)  # fmt: skip
def test_a_key_file_that_holds_no_key_is_refused_without_its_content(
    files: dict[str, Path], content: bytes
) -> None:
    files["key"].write_bytes(content)
    with pytest.raises(pushkey.Unavailable) as info:
        pushkey.read_key(files["key"])
    said = str(info.value)
    assert "holds no private key" in said or "is larger than" in said
    assert "AAAA" not in said and BODY not in said


def known_hosts(files: dict[str, Path], text: str) -> Path:
    files["known"].write_text(text)
    return files["known"]


def test_the_hosts_keys_are_its_plain_lines_without_their_comments(files: dict[str, Path]) -> None:
    other = "AAAAB3NzaC1yc2EAAAADAQABAAAB" + "c" * 40 + "=="
    path = known_hosts(
        files,
        f"# a comment\n\nother.example ssh-ed25519 {BLOB}\n"
        f"{HOST} ssh-ed25519 {BLOB} first\n"
        f"{HOST},10.0.0.7 ssh-rsa {other}\n"
        f"{HOST} ssh-ed25519 {BLOB} again\n"  # the same key twice counts once
        f"[{HOST}]:2222 ssh-ed25519 {BLOB}\n"
        f"|1|c2FsdA==|aGFzaA== ssh-ed25519 {BLOB}\n"  # a hashed name: not read
        f"@cert-authority *.elsewhere.example ssh-ed25519 {BLOB}\n",
    )
    assert pushkey.host_keys(path, HOST, 22) == (
        f"{HOST} ssh-ed25519 {BLOB}",
        f"{HOST} ssh-rsa {other}",
    )
    assert pushkey.host_keys(path, HOST, 2222) == (f"[{HOST}]:2222 ssh-ed25519 {BLOB}",)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (f"other.example ssh-ed25519 {BLOB}\n", f"holds no key for {HOST}"),
        (f"[{HOST}]:2222 ssh-ed25519 {BLOB}\n", f"holds no key for {HOST}"),
        (f"|1|c2FsdA==|aGFzaA== ssh-ed25519 {BLOB}\n", "a hashed name is not read"),
        (f"@cert-authority {HOST} ssh-ed25519 {BLOB}\n", "a marker or a pattern covers"),
        (f"@revoked {HOST} ssh-ed25519 {BLOB}\n", "a marker or a pattern covers"),
        (f"*.example.org ssh-ed25519 {BLOB}\n", "a marker or a pattern covers"),
        (f"gitlab.example.or? ssh-ed25519 {BLOB}\n", "a marker or a pattern covers"),
        (f"@cert-authority *.example.org ssh-ed25519 {BLOB}\n", "a marker or a pattern covers"),
        (f"{HOST} ssh-ed25519\n", "no host key line"),
        (f"{HOST} ssh-ed25519 not/base64!\n", "no host key line"),
        (f"{HOST} SSH-ED25519 {BLOB}\n", "no host key line"),
        ("".join(f"{HOST} ssh-ed25519 {BLOB[:-2]}{i:02d}\n" for i in range(17)), "more than 16"),
    ],
)
def test_a_known_hosts_file_without_plain_keys_for_the_host_is_refused(
    files: dict[str, Path], text: str, said: str
) -> None:
    with pytest.raises(pushkey.Unavailable, match=said):
        pushkey.host_keys(known_hosts(files, text), HOST, 22)


def test_sixteen_keys_are_the_most(files: dict[str, Path]) -> None:
    text = "".join(f"{HOST} ssh-ed25519 {BLOB[:-2]}{i:02d}\n" for i in range(16))
    assert len(pushkey.host_keys(known_hosts(files, text), HOST, 22)) == 16


def test_a_known_hosts_file_someone_else_can_change_is_refused(
    files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = files["known"]
    for mode in (0o664, 0o646):
        known.chmod(mode)
        with pytest.raises(pushkey.Unavailable, match="writable by group or others"):
            pushkey.host_keys(known, HOST, 22)
    known.chmod(0o644)
    link = tmp_path / "link"
    link.symlink_to(known)
    with pytest.raises(pushkey.Unavailable, match="cannot be opened"):
        pushkey.host_keys(link, HOST, 22)
    known.write_bytes(b"\xff\xfe")
    with pytest.raises(pushkey.Unavailable, match="is not text"):
        pushkey.host_keys(known, HOST, 22)
    known.write_text(f"{HOST} ssh-ed25519 {BLOB}\n")
    owner = os.stat(known).st_uid
    monkeypatch.setattr(os, "getuid", lambda: owner + 1)
    if owner != 0:  # root's file counts as the operator's
        with pytest.raises(pushkey.Unavailable, match="belongs to another user"):
            pushkey.host_keys(known, HOST, 22)


def configured(files: dict[str, Path], tmp_path: Path, port: str = "") -> config.Config:
    return parse(keyed(str(files["key"]), str(files["known"]), port, state=str(tmp_path / "st")))


def test_the_key_source_hands_over_the_key_the_port_and_the_hosts_keys(
    files: dict[str, Path], tmp_path: Path
) -> None:
    cfg = configured(files, tmp_path)
    for spelling in (REPOSITORY, f"https://{REPOSITORY}.git", f"git@{HOST}:g/sub/name.git"):
        found = pushkey.push_key_for(cfg, spelling)
        assert found == pushkey.KeyMaterial(KEY, 22, (f"{HOST} ssh-ed25519 {BLOB}",))
    assert BODY not in repr(found) and BODY not in str(found)
    assert pushkey.push_key_for(cfg, f"{HOST}/g/sub/other") is None
    assert pushkey.push_key_for(cfg, "") is None
    files["key"].chmod(0o644)
    with pytest.raises(pushkey.Unavailable, match="group or others"):
        pushkey.push_key_for(cfg, REPOSITORY)


# --- the path rules ---------------------------------------------------------------------------


def test_a_socket_path_maity_can_hand_to_ssh_passes() -> None:
    usual = Path("/var/lib/r/.maity-runner/agents/plc-0003/push/agent.sock")
    assert pushkey.path_problem(usual) is None
    assert pushkey.directory(Path("/a/agents/plc-1")) == Path("/a/agents/plc-1/push")


@pytest.mark.parametrize(
    "path",
    ["/srv/my state/agents/p/push/agent.sock", "/srv/100%/agents/p/push/agent.sock",
     "/srv/~x/agents/p/push/agent.sock", "/srv/$HOME/agents/p/push/agent.sock",
     "/srv/a;b/agents/p/push/agent.sock", "/srv/Bücher/agents/p/push/agent.sock",
     "/srv/../agents/p/push/agent.sock", "relative/agent.sock"],
)  # fmt: skip
def test_a_socket_path_with_another_character_is_refused(path: str) -> None:
    said = pushkey.path_problem(Path(path))
    assert said is not None and "a character maity does not hand to ssh" in said


def test_a_socket_path_too_long_for_a_unix_socket_is_refused() -> None:
    fits = "/" + "a" * (adapters.SOCKET_PATH_MAX - 1)
    assert pushkey.path_problem(Path(fits)) is None
    said = pushkey.path_problem(Path(fits + "a"))
    assert said is not None and "longer than a Unix socket's path" in said
    assert str(adapters.SOCKET_PATH_MAX) in said


# --- who gets an agent -------------------------------------------------------------------------


def placed(tmp_path: Path, harness_id: str = "claude-code", **overrides: Any) -> adapters.Context:
    given: dict[str, Any] = {
        "sandbox": True, "placement": PLACED, "forge": ghpr.GITLAB,
        "grant": config.RepositoryGrant(push_key=Path("/etc/runner/key")),
    }  # fmt: skip
    given.update(overrides)
    return context(tmp_path, harness_id, **given)


@pytest.fixture
def roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    """pytest's temporary paths are longer than a Unix socket's: the length rule has its own
    test, and the stand-in socket is a plain file."""
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 4096)


def test_a_sandboxed_claude_code_placement_on_gitlab_with_a_key_is_the_one_case(
    tmp_path: Path, roomy: None
) -> None:
    assert pushkey.excluded(placed(tmp_path)) is None


@pytest.mark.parametrize(
    ("harness_id", "overrides", "said"),
    [
        ("claude-code", {"grant": config.RepositoryGrant()}, "names no push_key"),
        ("claude-code", {"forge": ghpr.GITHUB}, "not on a host [forges] lists as GitLab"),
        ("codex", {}, "Codex: its maity runs inside its sandbox"),
        ("opencode", {}, "opencode: a push key is offered to sandboxed Claude Code"),
        ("antigravity", {}, "antigravity: a push key is offered to sandboxed Claude Code"),
        ("claude-code", {"sandbox": False}, "Claude Code runs without its sandbox here"),
        ("claude-code", {"as_user": Ssh(name="h", address="h", login="u")}, "an ssh host"),
        (
            "claude-code",
            {"placement": {**PLACEMENT, "workspace": {"repository": f"https://{HOST}:8443/g/n"}}},
            "none the push record takes",
        ),
    ],
)
def test_every_other_placement_gets_no_agent_with_its_reason(
    tmp_path: Path, roomy: None, harness_id: str, overrides: dict[str, Any], said: str
) -> None:
    why = pushkey.excluded(placed(tmp_path, harness_id, **overrides))
    assert why is not None and said in why


def test_a_path_the_record_does_not_take_keeps_the_placement_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spaced = tmp_path / "my state"
    spaced.mkdir()
    why = pushkey.excluded(placed(spaced))
    assert why is not None and "a character maity does not hand to ssh" in why
    monkeypatch.setattr(adapters, "SOCKET_PATH_MAX", 20)
    why = pushkey.excluded(placed(tmp_path))
    assert why is not None and "longer than a Unix socket's path" in why


# --- the agent, with stand-ins -----------------------------------------------------------------

STAND_IN = """\
#!{python}
import hashlib, json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
room = {room!r}
data = sys.stdin.buffer.read() if name == "ssh-add" and args[-1:] == ["-"] else b""
entry = dict(name=name, argv=args, env=dict(os.environ), stdin=len(data),
             sha=hashlib.sha256(data).hexdigest())
open(os.path.join(room, "log"), "a").write(json.dumps(entry) + "\\n")
table = os.path.join(room, "procs")
procs = json.load(open(table)) if os.path.exists(table) else {{}}
flag = lambda word: os.path.exists(os.path.join(room, word))
if name == "ssh-agent":
    if flag("agent-fails"):
        sys.exit(1)
    sock = args[args.index("-a") + 1]
    open(sock, "w").close()
    pid = str(4242 + len(procs))
    procs[pid] = "ssh-agent " + " ".join(args)
    json.dump(procs, open(table, "w"))
    print("SSH_AUTH_SOCK=%s; export SSH_AUTH_SOCK;" % sock)
    print("SSH_AGENT_PID=%s; export SSH_AGENT_PID;" % pid)
    print("echo Agent pid %s;" % pid)
elif name == "ssh-add" and args == ["-l"]:
    listed = os.path.join(room, "listed")
    sys.stdout.write(open(listed).read() if os.path.exists(listed) else {listed!r})
elif name == "ssh-add":
    sys.stderr.write("Could not add identity\\n" if flag("load-fails") else "")
    sys.exit(1 if flag("load-fails") else 0)
elif name == "ps":
    if args[-1] not in procs:
        sys.exit(1)
    print(procs[args[-1]])
elif name == "kill":
    procs.pop(args[-1], None)
    json.dump(procs, open(table, "w"))
"""


@pytest.fixture
def tools(tmp_path: Path, roomy: None, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The stand-ins first on PATH, and the agents' files of one placement."""
    room = tmp_path / "room"
    room.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stand_ins(bin_dir, room, ("ssh-agent", "ssh-add", "ps", "kill", "ssh"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.defpath}")
    under = tmp_path / "files"
    where = under / "agents" / "plc-0003" / "push"
    where.parent.mkdir(parents=True, mode=0o700)
    return {"room": room, "under": under, "where": where, "socket": where / "agent.sock",
            "agent_dir": where.parent, "ssh": bin_dir / "ssh",
            "record": where.parent / "git" / "push_ssh"}  # fmt: skip


def stand_ins(bin_dir: Path, room: Path, names: tuple[str, ...]) -> None:
    """The stand-in written under each of `names` in `bin_dir`, keeping its notes in `room`."""
    for name in names:
        tool = bin_dir / name
        tool.write_text(STAND_IN.format(python=sys.executable, room=str(room), listed=LISTED))
        tool.chmod(0o755)


def calls(tools: dict[str, Any]) -> list[dict[str, Any]]:
    log: Path = tools["room"] / "log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def procs(tools: dict[str, Any]) -> dict[str, str]:
    table: Path = tools["room"] / "procs"
    return dict(json.loads(table.read_text())) if table.exists() else {}


MATERIAL = pushkey.KeyMaterial(KEY, 22, (f"{HOST} ssh-ed25519 {BLOB}",))


def begin(tools: dict[str, Any]) -> str:
    return pushkey.start(AsUser(), tools["where"], tools["under"], MATERIAL)


def test_a_start_begins_the_agent_then_loads_the_key_on_stdin_then_lists_it(
    tools: dict[str, Any],
) -> None:
    assert begin(tools) == FINGERPRINT
    agent, load, listing = calls(tools)
    sock = str(tools["socket"])
    assert (agent["name"], agent["argv"]) == ("ssh-agent", ["-s", "-a", sock])
    assert (load["name"], load["argv"]) == ("ssh-add", ["-q", "-"])
    assert (listing["name"], listing["argv"]) == ("ssh-add", ["-l"])
    # The key: every byte of it on the loader's standard input, and on nobody else's.
    assert load["stdin"] == len(KEY) and load["sha"] == hashlib.sha256(KEY.encode()).hexdigest()
    assert agent["stdin"] == listing["stdin"] == 0
    for call in (load, listing):
        assert call["env"]["SSH_AUTH_SOCK"] == sock
    assert load["env"]["SSH_ASKPASS_REQUIRE"] == "never"
    where: Path = tools["where"]
    assert oct(where.stat().st_mode & 0o777) == "0o700"
    assert (where / "pid").read_text() == "4242\n"
    assert oct((where / "pid").stat().st_mode & 0o777) == "0o600"
    assert procs(tools) == {"4242": f"ssh-agent -s -a {sock}"}


def test_the_next_start_ends_the_former_agent_first(tools: dict[str, Any]) -> None:
    begin(tools)
    begin(tools)
    names = [(c["name"], c["argv"][-1]) for c in calls(tools)[3:]]
    assert names[:3] == [("ps", "4242"), ("kill", "4242"), ("ssh-agent", str(tools["socket"]))]
    assert list(procs(tools)) == ["4242"]  # the former one gone, the new one in its place
    assert (tools["where"] / "pid").read_text() == "4242\n"


def test_a_recorded_pid_that_is_another_process_now_gets_no_signal(tools: dict[str, Any]) -> None:
    begin(tools)
    table: Path = tools["room"] / "procs"
    for other in ("sleep 1000", f"ssh-agent -s -a {tools['socket']}.other", "ssh-agent -s",
                  f"vim -a {tools['socket']}"):  # fmt: skip
        table.write_text(json.dumps({"4242": other}))
        tools["where"].mkdir(exist_ok=True)
        (tools["where"] / "pid").write_text("4242\n")
        assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
        assert procs(tools) == {"4242": other}
        assert not tools["where"].exists()
    assert "kill" not in [c["name"] for c in calls(tools)]


@pytest.mark.parametrize(
    "recorded", ["", "abc\n", "1\n", "0\n", "-4242\n", "4242 4243\n", "9" * 12]
)
def test_a_pid_file_that_names_no_process_ends_nothing(
    tools: dict[str, Any], recorded: str
) -> None:
    begin(tools)
    (tools["where"] / "pid").write_text(recorded)
    before = len(calls(tools))
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert calls(tools)[before:] == [] and not tools["where"].exists()


def test_a_stop_ends_the_agent_and_removes_its_directory(tools: dict[str, Any]) -> None:
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is False  # nothing there
    assert calls(tools) == []
    begin(tools)
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert [c["name"] for c in calls(tools)[3:]] == ["ps", "kill"]
    assert procs(tools) == {} and not tools["where"].exists()


@pytest.mark.parametrize(
    ("flag", "said", "ended"),
    [("agent-fails", "ssh-agent did not start (exit 1)", False),
     ("load-fails", "ssh-add did not load the key (exit 1)", True),
     ("listed", "does not hold exactly one key", True)],
)  # fmt: skip
def test_a_failed_step_leaves_nothing_half_started(
    tools: dict[str, Any], flag: str, said: str, ended: bool
) -> None:
    (tools["room"] / flag).write_text(LISTED * 2 if flag == "listed" else "")
    with pytest.raises(pushkey.Unavailable) as info:
        begin(tools)
    assert said in str(info.value) and BODY not in str(info.value)
    assert "Could not add identity" not in str(info.value)  # nothing the loader printed
    assert not tools["where"].exists() and procs(tools) == {}
    assert ("kill" in [c["name"] for c in calls(tools)]) is ended


def test_a_tool_that_is_missing_is_a_reason_not_a_crash(
    tools: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(pushkey.Unavailable, match="ssh-agent did not start"):
        begin(tools)


def test_the_key_is_handed_over_by_one_function_that_can_be_replaced(
    tools: dict[str, Any],
) -> None:
    handed: list[tuple[Path, str]] = []

    def other_way(as_user: AsUser, sock: Path, key: str) -> None:
        handed.append((sock, key))

    found = pushkey.start(AsUser(), tools["where"], tools["under"], MATERIAL, other_way)
    assert found == FINGERPRINT and handed == [(tools["socket"], KEY)]
    assert [c["argv"] for c in calls(tools) if c["name"] == "ssh-add"] == [["-l"]]


# --- the supervisor's use of it ----------------------------------------------------------------


def stand_in(cfg: config.Config, under: Path) -> tuple[Any, Any, list[str]]:
    """A supervisor reduced to what the push key's methods use, its target and its log."""
    logged: list[str] = []
    target = types.SimpleNamespace(as_user=AsUser(), agent_files=under, name="local")
    sup: Any = types.SimpleNamespace(
        log=logged.append, cfg=cfg, lock=threading.RLock(), push_lock=threading.Lock(),
        push_ended=set(), targets={"local": target},
    )  # fmt: skip
    sup._has_push_keys = lambda: supervisor.Supervisor._has_push_keys(sup)
    sup._stop_push_agent = lambda pid, target, held=False: (
        supervisor.Supervisor._stop_push_agent(sup, pid, target, held)
    )
    return sup, target, logged


def started(sup: Any, target: Any, tools: dict[str, Any], **overrides: Any) -> bool:
    """One placement's start as the supervisor's `_push_key` sees it, with the configuration's
    own grant unless a test gives another: whether the key was offered."""
    overrides.setdefault("grant", sup.cfg.repositories.get(REPOSITORY, config.RepositoryGrant()))
    fresh = Path(tempfile.mkdtemp(dir=tools["room"].parent))
    ctx = placed(fresh, agent_dir=tools["agent_dir"], **overrides)
    placement = {**ctx.placement, "id": "plc-0003"}
    return supervisor.Supervisor._push_key(sup, placement, ctx, target)


def written(tools: dict[str, Any]) -> str:
    """The record `maity git push` would read for the stand-in placement."""
    return f"v1\n{tools['ssh']}\n{tools['socket']}\n22\n{HOST} ssh-ed25519 {BLOB}\n"


def test_a_start_offers_the_key_writes_the_record_last_and_logs_the_fingerprint(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    sup.push_ended.add(("plc-0003", "local"))  # the session before this start ended
    assert started(sup, target, tools) is True
    assert logged == [f"plc-0003: push key: offered ({FINGERPRINT})"]
    assert sup.push_ended == set()  # this start's agent is not that session's
    assert list(procs(tools)) == ["4242"]
    record: Path = tools["record"]
    assert record.read_text() == written(tools)
    assert oct(record.stat().st_mode & 0o777) == "0o600"
    # maity's own reader takes what the runner wrote.
    assert gitpush.ssh_record_fields(record.read_bytes(), REPOSITORY) == (
        str(tools["ssh"]), str(tools["socket"]), 22, (f"{HOST} ssh-ed25519 {BLOB}",),
    )  # fmt: skip
    # A session's end: the record emptied, the agent ended in the tick, said once.
    sup.push_ended.add(("plc-0003", "local"))
    supervisor.Supervisor._end_push_agents(sup)
    assert logged[1:] == ["plc-0003: push key: the agent on local is ended"]
    assert record.read_text() == ""
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_ended == set()
    supervisor.Supervisor._end_push_agents(sup)  # nothing to end, nothing said
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is True
    assert len(logged) == 2


def test_a_placement_that_gets_no_key_has_a_former_record_emptied_and_agent_ended(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    assert started(sup, target, tools) is True
    assert started(sup, target, tools, sandbox=False) is False
    assert "push key: none (Claude Code runs without its sandbox here" in logged[1]
    assert tools["record"].read_text() == ""
    assert procs(tools) == {} and not tools["where"].exists()


@pytest.mark.parametrize(
    ("harness_id", "overrides", "said"),
    [
        ("codex", {}, "Codex: its maity runs inside its sandbox"),
        ("opencode", {}, "opencode: a push key is offered to sandboxed Claude Code"),
        ("antigravity", {}, "antigravity: a push key is offered to sandboxed Claude Code"),
        ("claude-code", {"sandbox": False}, "without its sandbox"),
        ("claude-code", {"as_user": Ssh(name="h", address="h", login="u")}, "an ssh host"),
        ("claude-code", {"forge": ghpr.GITHUB}, "not on a host [forges] lists as GitLab"),
    ],
)
def test_an_excluded_placement_gets_no_agent_no_record_and_the_prompt_it_had(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, harness_id: str,
    overrides: dict[str, Any], said: str,
) -> None:  # fmt: skip
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    grant = sup.cfg.repositories[REPOSITORY]
    ctx = placed(tmp_path / "ctx", harness_id, agent_dir=tools["agent_dir"], grant=grant,
                 **overrides)  # fmt: skip
    offered = supervisor.Supervisor._push_key(sup, {**PLACED, "id": "plc-0003"}, ctx, target)
    assert offered is False and len(logged) == 1 and said in logged[0]
    assert calls(tools) == [] and not tools["where"].exists() and not tools["record"].exists()
    # Without the offer the context stays as built: the prompt and the rules of before.
    assert ctx.push_key is False
    if ctx.forge == ghpr.GITLAB:
        assert adapters.pushes_through_maity(ctx) is False
        assert "maity git push origin" not in adapters._sandbox_prompt(ctx)


def test_a_key_that_cannot_be_used_is_logged_with_its_reason_and_the_start_goes_on(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    files["key"].chmod(0o640)
    assert started(sup, target, tools) is False
    assert len(logged) == 1 and "push key: none (push_key" in logged[0]
    assert "group or others" in logged[0] and calls(tools) == []
    assert not tools["record"].exists()


# --- the record, written last and emptied first -------------------------------------------------


def offered(tools: dict[str, Any], **given: Any) -> str:
    return pushkey.offer(AsUser(), tools["agent_dir"], tools["under"], MATERIAL, REPOSITORY,
                         **given)  # fmt: skip


def test_the_record_is_what_maitys_reader_takes(tools: dict[str, Any]) -> None:
    text = pushkey.record(str(tools["ssh"]), tools["socket"], MATERIAL, REPOSITORY)
    assert text == written(tools) and BODY not in text
    moved = pushkey.KeyMaterial(KEY, 2222, (f"[{HOST}]:2222 ssh-ed25519 {BLOB}",))
    text = pushkey.record("/usr/bin/ssh", Path("/a/agent.sock"), moved, REPOSITORY)
    assert text == f"v1\n/usr/bin/ssh\n/a/agent.sock\n2222\n[{HOST}]:2222 ssh-ed25519 {BLOB}\n"


@pytest.mark.parametrize(
    ("ssh", "socket", "material"),
    [
        ("/usr/bin/ssh", "/my files/agent.sock", MATERIAL),
        ("/opt/my tools/ssh", "/a/agent.sock", MATERIAL),
        ("ssh", "/a/agent.sock", MATERIAL),
        ("/usr/bin/ssh", "/a/agent.sock",
         pushkey.KeyMaterial(KEY, 22, (f"other.example ssh-ed25519 {BLOB}",))),
        ("/usr/bin/ssh", "/a/agent.sock",
         pushkey.KeyMaterial(KEY, 2222, (f"{HOST} ssh-ed25519 {BLOB}",))),
        ("/usr/bin/ssh", "/a/agent.sock", pushkey.KeyMaterial(KEY, 22, ())),
        ("/usr/bin/ssh", "/a/agent.sock", pushkey.KeyMaterial(KEY, 0, MATERIAL.host_keys)),
        ("/usr/bin/ssh", "/a/agent.sock",
         pushkey.KeyMaterial(KEY, 22, (f"{HOST} ssh-ed25519 {BLOB} höst",))),
    ],
)  # fmt: skip
def test_a_record_maity_would_refuse_is_never_written(
    ssh: str, socket: str, material: pushkey.KeyMaterial
) -> None:
    with pytest.raises(pushkey.Unavailable) as info:
        pushkey.record(ssh, Path(socket), material, REPOSITORY)
    assert "would not be one maity reads" in str(info.value) and BODY not in str(info.value)


def test_an_offer_writes_the_record_after_the_agent_holds_the_key(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, bool]] = []
    real_start, real_write = pushkey.start, AsUser.write

    def start(*args: Any) -> str:
        seen.append(("agent", tools["record"].exists() and tools["record"].read_text() != ""))
        return real_start(*args)

    def write(self: AsUser, path: Path, text: str) -> Path:
        if path == tools["record"] and text:
            seen.append(("record", [c["argv"] for c in calls(tools)][-1] == ["-l"]))
        return real_write(self, path, text)

    monkeypatch.setattr(pushkey, "start", start)
    monkeypatch.setattr(AsUser, "write", write)
    tools["record"].parent.mkdir()
    tools["record"].write_text("v1\n/former\n")  # a former start's record
    assert offered(tools) == FINGERPRINT
    # No record while the agent starts; the record only once the agent has listed the key.
    assert seen == [("agent", False), ("record", True)]
    assert tools["record"].read_text() == written(tools)


@pytest.mark.parametrize("flag", ["agent-fails", "load-fails", "listed"])
def test_a_failed_offer_leaves_the_record_empty_and_no_agent(
    tools: dict[str, Any], flag: str
) -> None:
    assert offered(tools) == FINGERPRINT  # a former start's agent and record
    (tools["room"] / flag).write_text(LISTED * 2 if flag == "listed" else "")
    with pytest.raises(pushkey.Unavailable):
        offered(tools)
    assert tools["record"].read_text() == ""
    assert procs(tools) == {} and not tools["where"].exists()


def test_a_record_that_cannot_be_written_or_built_ends_the_agent(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert offered(tools) == FINGERPRINT
    real_write = AsUser.write

    def write(self: AsUser, path: Path, text: str) -> Path:
        if path == tools["record"] and text:
            raise OSError("no room")
        return real_write(self, path, text)

    monkeypatch.setattr(AsUser, "write", write)
    with pytest.raises(pushkey.Unavailable, match="records could not be written"):
        offered(tools)
    assert tools["record"].read_text() == ""
    assert procs(tools) == {} and not tools["where"].exists()
    monkeypatch.setattr(AsUser, "write", real_write)
    assert offered(tools) == FINGERPRINT
    monkeypatch.setenv("PATH", str(tools["room"]))  # no ssh for the record to name
    with pytest.raises(pushkey.Unavailable, match="ssh is not installed on the runner's PATH"):
        offered(tools)
    assert tools["record"].read_text() == ""
    assert not tools["where"].exists()  # the former agent's directory went with it


def test_a_withdrawal_empties_the_record_before_it_ends_the_agent(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert pushkey.withdraw(AsUser(), tools["agent_dir"], tools["under"]) is False
    assert not tools["record"].exists() and calls(tools) == []
    assert offered(tools) == FINGERPRINT
    real_stop = pushkey.stop
    seen: list[str] = []

    def stop(*args: Any) -> bool:
        seen.append(tools["record"].read_text())
        return real_stop(*args)

    monkeypatch.setattr(pushkey, "stop", stop)
    assert pushkey.withdraw(AsUser(), tools["agent_dir"], tools["under"]) is True
    assert seen == [""] and procs(tools) == {} and not tools["where"].exists()


# --- the session's side: the deny and the prompt ----------------------------------------------

PUSH_RULES = ("git push", "git push *")


def test_with_a_key_git_push_is_denied_and_the_prompt_names_maity_git_push(
    tmp_path: Path,
) -> None:
    grant = config.RepositoryGrant(push_key=Path("/etc/runner/key"))
    ctx = placed(tmp_path, grant=grant, push_key=True)
    assert adapters.pushes_through_maity(ctx) is True
    found = adapters.claude_settings(ctx)["permissions"]
    ws = str(ctx.clone)
    for rule in PUSH_RULES:
        assert f"Bash({rule})" in found["deny"]
        assert f"Bash(git -C {ws} {rule[len('git '):]})" in found["deny"]
    assert "Bash(git push *)" not in found["allow"]
    assert f"Bash(git -C {ws} push *)" not in found["allow"]
    prompt = adapters._sandbox_prompt(ctx)
    # The push does not hang on `pull_requests`: this grant has none.
    assert prompt.startswith(adapters.GITLAB_PUSH_PROMPT)
    assert "push it with `maity git push origin <branch>`" in prompt
    assert "`git push` itself is denied here" in prompt
    assert "the default branch and tags are refused" in prompt
    assert "merges go through a merge request" in prompt and "pull request" not in prompt
    assert adapters.GITLAB_PROMPT not in prompt and adapters.GITLAB_KEY_PROMPT not in prompt
    with_requests = placed(
        tmp_path / "r", push_key=True,
        grant=config.RepositoryGrant(push_key=Path("/etc/runner/key"), pull_requests=True),
    )  # fmt: skip
    prompt = adapters._sandbox_prompt(with_requests)
    assert prompt.startswith(adapters.GITLAB_PUSH_PROMPT)
    assert prompt.endswith(adapters.GITLAB_KEY_PROMPT)
    assert "Merge requests on this project go through your lead" in prompt
    assert "Push your branch yourself" not in prompt and "sets up no GitLab login" not in prompt


def test_without_a_key_a_gitlab_placement_keeps_its_push_and_its_prompt(tmp_path: Path) -> None:
    grant = config.RepositoryGrant(push_key=Path("/etc/runner/key"), pull_requests=True)
    ctx = placed(tmp_path, grant=grant)  # a key configured, none offered at this start
    assert ctx.push_key is False and adapters.pushes_through_maity(ctx) is False
    found = adapters.claude_settings(ctx)["permissions"]
    assert "Bash(git push *)" in found["allow"]
    assert not {f"Bash({rule})" for rule in PUSH_RULES} & set(found["deny"])
    prompt = adapters._sandbox_prompt(ctx)
    assert prompt.startswith(adapters.GIT_PROMPT) and prompt.endswith(adapters.GITLAB_PROMPT)


def test_a_github_placement_is_as_before_whatever_push_key_says(tmp_path: Path) -> None:
    hub = {**PLACEMENT, "workspace": {"repository": "https://github.com/acme/widget.git"}}
    grant = config.RepositoryGrant(pull_requests=True)
    plain = context(tmp_path / "a", sandbox=True, placement=hub, grant=grant)
    odd = context(tmp_path / "b", sandbox=True, placement=hub, grant=grant, push_key=True)
    assert adapters._sandbox_prompt(plain) == adapters._sandbox_prompt(odd)
    assert adapters._sandbox_prompt(plain).startswith(adapters.GIT_PUSH_PROMPT)
    assert adapters._sandbox_prompt(plain).endswith(adapters.PULL_REQUEST_PROMPT)
    assert "merges go through the pull request" in adapters.GIT_PUSH_PROMPT
    first = adapters.claude_settings(plain)["permissions"]
    second = adapters.claude_settings(odd)["permissions"]
    assert first["deny"] == [r.replace("/b/", "/a/") for r in second["deny"]]
    assert adapters.push_record(plain) == adapters.push_record(odd)


def test_the_key_files_are_among_what_no_sandbox_reads(
    files: dict[str, Path], tmp_path: Path
) -> None:
    cfg = configured(files, tmp_path)
    workspaces = tmp_path / "ws"
    clone = workspaces / "prj" / "agent-3"
    clone.mkdir(parents=True)
    under = tmp_path / "files"
    under.mkdir()
    target: Any = types.SimpleNamespace(as_user=AsUser(), agent_files=under, name="local",
                                        workspaces=workspaces, host="")  # fmt: skip
    place: Any = types.SimpleNamespace(repo=clone, path=clone)
    sup: Any = types.SimpleNamespace(cfg=cfg, log=lambda line: None)
    hidden = supervisor.Supervisor._private(sup, target, place, None, "claude-code")
    assert files["key"].resolve() in hidden
    settings = adapters.claude_settings(placed(tmp_path / "c", private=hidden))
    fs = settings["sandbox"]["filesystem"]
    assert str(files["key"].resolve()) in fs["denyRead"]
    assert str(files["key"].resolve()) in fs["denyWrite"]


def test_a_configuration_without_a_push_key_looks_at_nothing(tmp_path: Path) -> None:
    class Untouched:
        here = True

        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"the agents' side was asked for {name}")

    cfg = parse(base(str(tmp_path / "st")))
    sup, target, logged = stand_in(cfg, tmp_path / "files")
    target.as_user = Untouched()
    ctx = placed(tmp_path, grant=config.RepositoryGrant())
    supervisor.Supervisor._push_key(sup, {**PLACED, "id": "plc-0003"}, ctx, target)
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is True
    sup.push_ended.add(("plc-0003", "local"))
    assert logged == []


def test_an_agent_that_cannot_be_ended_is_tried_again(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)

    def fails(*args: Any) -> bool:
        raise OSError("the agents' side does not answer")

    monkeypatch.setattr(pushkey, "stop", fails)
    sup.push_ended.add(("plc-0003", "local"))
    supervisor.Supervisor._end_push_agents(sup)
    assert sup.push_ended == {("plc-0003", "local")}
    assert logged[-1] == "plc-0003: push key: the agent on local was not ended: OSError"


def test_the_keys_text_is_in_no_log_line_no_refusal_and_no_file(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start that offers the key, one whose loader fails, one whose agent holds two keys and
    one that never starts: every log line, every refusal's text and every file written, the
    stand-ins' records of their arguments and whole environments among them, searched for the
    key's body. Only the operator's own file holds it."""
    cfg = configured(files, tmp_path)
    sup, target, logged = stand_in(cfg, tools["under"])
    said: list[str] = []
    for flag in (None, "load-fails", "listed", "agent-fails"):
        if flag is not None:
            (tools["room"] / flag).write_text(LISTED * 2 if flag == "listed" else "")
        started(sup, target, tools)
        material = pushkey.push_key_for(cfg, REPOSITORY)
        assert material is not None
        try:
            pushkey.offer(AsUser(), tools["agent_dir"], tools["under"], material, REPOSITORY)
        except pushkey.Unavailable as exc:
            said += [str(exc), repr(exc), repr(exc.__context__), repr(exc.__cause__)]
        if flag is None:  # the record of the start that offered the key names no key
            assert tools["record"].read_text() == written(tools)
        if flag is not None:
            (tools["room"] / flag).unlink()
    report = commands.Report()
    commands._check_push_keys(report, cfg)
    said += [text for _, text in report.lines] + [repr(pushkey.push_key_for(cfg, REPOSITORY))]
    assert len(logged) >= 4 and len(said) >= 12
    loads = [c for c in calls(tools) if c["argv"] == ["-q", "-"]]
    assert loads and all(c["stdin"] == len(KEY) for c in loads)  # the key did go that one way
    needles = [BODY, BODY[:24], KEY.splitlines()[1]]
    for text in (*logged, *said):
        assert not any(needle in text for needle in needles), text
    holding = []
    for folder, _, names in os.walk(tmp_path):
        for name in names:
            path = Path(folder) / name
            if path.is_file() and not path.is_symlink() and BODY.encode() in path.read_bytes():
                holding.append(path)
    assert holding == [files["key"]]


# --- check -------------------------------------------------------------------------------------


def checked(cfg: config.Config) -> list[tuple[str, str]]:
    report = commands.Report()
    commands._check_push_keys(report, cfg)
    return report.lines


def test_check_reads_the_key_as_a_start_would_and_says_who_gets_it(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    cfg = configured(files, tmp_path)
    lines = checked(cfg)
    passes = f"push_key {files['key']} and 1 host key(s) pass the checks"
    assert lines[0] == ("ok", f"repositories.{REPOSITORY}: {passes}")
    (level, who), (_, where) = lines[1:]
    assert level == "ok"
    assert "offered to Claude Code placements that start with their sandbox" in who
    assert "only `maity git push` reaches the key's agent" in who
    assert "a Claude Code placement that starts without its sandbox gets none" in who
    sample = cfg.state_dir / "agents" / "plc-000000000000" / "push" / "agent.sock"
    assert where == f"push_key: the agent's socket gets a path like {sample}"
    files["known"].write_text(f"other.example ssh-ed25519 {BLOB}\n")
    level, text = checked(cfg)[0]
    assert level == "error" and f"holds no key for {HOST}" in text
    assert checked(parse(base())) == []


def test_check_says_in_plain_words_who_gets_no_push_key_yet(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    text = keyed(str(files["key"]), str(files["known"]), state=str(tmp_path / "st"))
    cfg = parse(text + "[harness.codex]\n[harness.opencode]\n[harness.antigravity]\n")
    warned = [line for level, line in checked(cfg) if level == "warn"]
    assert warned == [
        "push_key: no push key for antigravity: a push key is offered to sandboxed Claude Code "
        "placements only so far; other harnesses follow in a later step",
        "push_key: no push key for Codex: its maity runs inside its sandbox and its records "
        "lie in the clone; how a Codex placement pushes is not decided",
        "push_key: no push key for opencode: a push key is offered to sandboxed Claude Code "
        "placements only so far; other harnesses follow in a later step",
    ]
    assert not any("can ask the agent to sign" in line for _, line in checked(cfg))


def test_checks_remedy_for_a_glab_rule_follows_the_push_key(
    files: dict[str, Path], tmp_path: Path
) -> None:
    cfg = configured(files, tmp_path)
    for push_key, said in ((files["key"], "pushes with `maity git push`"),
                           (None, "pushes with its own `git push`")):  # fmt: skip
        grant = config.RepositoryGrant(refused=("glab mr list",), push_key=push_key)
        report = commands.Report()
        commands._check_repositories(
            report, dataclasses.replace(cfg, repositories={REPOSITORY: grant})
        )
        ((level, text),) = report.lines
        assert level == "warn" and said in text and "go through the lead" in text


def test_check_names_a_missing_tool_and_a_path_the_record_does_not_take(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spaced = tmp_path / "my state"
    cfg = parse(keyed(str(files["key"]), str(files["known"]), state=str(spaced)))
    errors = [line for level, line in checked(cfg) if level == "error"]
    assert len(errors) == 1 and "push_key: no push key is offered:" in errors[0]
    assert "a character maity does not hand to ssh" in errors[0]
    monkeypatch.setenv("PATH", str(tools["room"]))  # none of the tools there
    errors = [line for level, line in checked(configured(files, tmp_path)) if level == "error"]
    assert [line.split(";")[0] for line in errors] == [
        "push_key: ssh is not on the runner's PATH",
        f"push_key: `ssh-agent` is not on agent_path ({tools['room']})",
        f"push_key: `ssh-add` is not on agent_path ({tools['room']})",
    ]


# --- the real tools ----------------------------------------------------------------------------


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A directory with a short path, for a real Unix socket."""
    try:
        made = Path(tempfile.mkdtemp(prefix="s", dir="/tmp"))  # noqa: S108 - a short path
    except OSError:
        made = Path(tempfile.mkdtemp(prefix="s"))
    yield made
    shutil.rmtree(made, ignore_errors=True)


def test_the_real_ssh_add_takes_the_key_on_standard_input(
    short_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q4 of tsk-qdcg3ecg11kw: ssh-add(1) names `-` only for `-d`. A throwaway key from
    `ssh-keygen`, a real `ssh-agent` in a short directory, the key loaded through
    `pushkey.start`: the agent then lists that key, and a stop ends it."""
    for tool in ("ssh-agent", "ssh-add", "ssh-keygen"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed here")
    try:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.bind(str(short_dir / "probe.sock"))
        probe.close()
    except OSError as exc:
        pytest.skip(f"this process may open no Unix socket ({type(exc).__name__}: a sandbox)")
    where = short_dir / "agents" / "plc-0003" / "push"
    where.parent.mkdir(parents=True, mode=0o700)
    if pushkey.path_problem(where / "agent.sock") is not None:
        pytest.skip(f"no temporary directory short enough for a Unix socket ({short_dir})")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))  # nothing of a real ~/.ssh is near
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    key = tmp_path / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "throwaway", "-f",
                    str(key)], check=True, capture_output=True, timeout=60)  # fmt: skip
    material = pushkey.KeyMaterial(pushkey.read_key(key), 22, (f"{HOST} ssh-ed25519 {BLOB}",))
    try:
        found = pushkey.start(AsUser(), where, short_dir, material)
    except pushkey.Unavailable as exc:
        if "ssh-add did not load the key" in str(exc):
            pytest.fail(f"ssh-add did not take the key on stdin (Q4 of tsk-qdcg3ecg11kw): {exc}")
        raise
    try:
        public = (tmp_path / "key.pub").read_text().split()[:2]
        printed = subprocess.run(["ssh-keygen", "-l", "-f", str(key) + ".pub"], check=True,
                                 capture_output=True, text=True, timeout=60).stdout  # fmt: skip
        assert found == printed.split()[1] and found.startswith("SHA256:")
        env = {**os.environ, "SSH_AUTH_SOCK": str(where / "agent.sock")}
        held = subprocess.run(["ssh-add", "-L"], env=env, check=True, capture_output=True,
                              text=True, timeout=60).stdout  # fmt: skip
        assert [line.split()[:2] for line in held.splitlines()] == [public]
        pid = int((where / "pid").read_text())
        assert pushkey._is_agent(AsUser(), pid, where / "agent.sock")
    finally:
        assert pushkey.stop(AsUser(), where, short_dir) is True
    assert not where.exists()
    for _ in range(50):  # the agent goes on its TERM
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail(f"the agent {pid} still runs after the stop")
