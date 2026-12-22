"""A repository's push key on the runner (pushkey.py): the configuration keys, the key source
and its file checks, the path rules, who gets an agent, and the agent's start and end.

The agent's tools are stand-ins here (`ssh-agent`, `ssh-add`, `ps`, `kill` first on PATH):
each writes down its arguments, its whole environment and how many bytes came on standard
input, never the bytes. One test at the end runs the real tools with a throwaway key; it is
skipped where a tool is missing or no Unix socket can be opened, and fails where the tools are
there and `ssh-add` does not take the key on standard input.
"""

from __future__ import annotations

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

from maity import ghpr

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


def test_this_version_starts_no_agent_and_says_so(tmp_path: Path, roomy: None) -> None:
    assert pushkey.RECORD_WRITTEN is False
    assert pushkey.excluded(placed(tmp_path)) == pushkey.NOT_BUILT
    assert "starts no agent yet" in pushkey.NOT_BUILT and "push_ssh" in pushkey.NOT_BUILT


def test_a_sandboxed_claude_code_placement_on_gitlab_with_a_key_is_the_one_case(
    tmp_path: Path, roomy: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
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
    tmp_path: Path, roomy: None, monkeypatch: pytest.MonkeyPatch, harness_id: str,
    overrides: dict[str, Any], said: str,
) -> None:  # fmt: skip
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)  # none of these is the gate's doing
    why = pushkey.excluded(placed(tmp_path, harness_id, **overrides))
    assert why is not None and said in why


def test_a_path_the_record_does_not_take_keeps_the_placement_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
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
    for name in ("ssh-agent", "ssh-add", "ps", "kill"):
        tool = bin_dir / name
        tool.write_text(STAND_IN.format(python=sys.executable, room=str(room), listed=LISTED))
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.defpath}")
    under = tmp_path / "files"
    where = under / "agents" / "plc-0003" / "push"
    where.parent.mkdir(parents=True, mode=0o700)
    return {"room": room, "under": under, "where": where, "socket": where / "agent.sock"}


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


def started(sup: Any, target: Any, tools: dict[str, Any], **overrides: Any) -> adapters.Context:
    """One placement's start as the supervisor's `_push_key` sees it, with the configuration's
    own grant unless a test gives another."""
    overrides.setdefault("grant", sup.cfg.repositories.get(REPOSITORY, config.RepositoryGrant()))
    fresh = Path(tempfile.mkdtemp(dir=tools["room"].parent))
    ctx = placed(fresh, agent_dir=tools["where"].parent, **overrides)
    supervisor.Supervisor._push_key(sup, {**PLACED, "id": "plc-0003"}, ctx, target)
    return ctx


def test_with_a_push_key_set_a_start_says_that_no_agent_is_started_yet(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    assert logged == [f"plc-0003: push key: none ({pushkey.NOT_BUILT})"]
    assert calls(tools) == [] and not tools["where"].exists()


def test_once_the_record_is_written_a_start_offers_the_key_and_logs_its_fingerprint(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    sup.push_ended.add(("plc-0003", "local"))  # the session before this start ended
    started(sup, target, tools)
    assert logged == [f"plc-0003: push key: offered ({FINGERPRINT})"]
    assert sup.push_ended == set()  # this start's agent is not that session's
    assert list(procs(tools)) == ["4242"]
    # A session's end: the agent ended in the tick, its directory gone, said once.
    sup.push_ended.add(("plc-0003", "local"))
    supervisor.Supervisor._end_push_agents(sup)
    assert logged[1:] == ["plc-0003: push key: the agent on local is ended"]
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_ended == set()
    supervisor.Supervisor._end_push_agents(sup)  # nothing to end, nothing said
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is True
    assert len(logged) == 2


def test_a_placement_that_gets_no_agent_has_a_former_one_ended_and_the_reason_logged(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    grant = sup.cfg.repositories[REPOSITORY]
    started(sup, target, tools, sandbox=False, grant=grant)
    assert "push key: none (Claude Code runs without its sandbox here" in logged[1]
    assert procs(tools) == {} and not tools["where"].exists()


def test_a_key_that_cannot_be_used_is_logged_with_its_reason_and_the_start_goes_on(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    files["key"].chmod(0o640)
    started(sup, target, tools)
    assert len(logged) == 1 and "push key: none (push_key" in logged[0]
    assert "group or others" in logged[0] and calls(tools) == []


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
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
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
    monkeypatch.setattr(pushkey, "RECORD_WRITTEN", True)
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
            pushkey.start(AsUser(), tools["where"], tools["under"], material)
        except pushkey.Unavailable as exc:
            said += [str(exc), repr(exc), repr(exc.__context__), repr(exc.__cause__)]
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


def test_check_reads_the_key_as_a_start_would_and_says_what_is_not_built(
    files: dict[str, Path], tmp_path: Path
) -> None:
    cfg = configured(files, tmp_path)
    report = commands.Report()
    commands._check_push_keys(report, cfg)
    passes = f"push_key {files['key']} and 1 host key(s) pass the checks"
    assert report.lines == [
        ("ok", f"repositories.{REPOSITORY}: {passes}"),
        ("warn", f"repositories.{REPOSITORY}: push_key: {pushkey.NOT_BUILT}"),
    ]
    files["known"].write_text(f"other.example ssh-ed25519 {BLOB}\n")
    report = commands.Report()
    commands._check_push_keys(report, cfg)
    ((level, text),) = report.lines
    assert level == "error" and f"holds no key for {HOST}" in text
    report = commands.Report()
    commands._check_push_keys(report, parse(base()))
    assert report.lines == []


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
