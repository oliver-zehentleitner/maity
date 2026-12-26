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
import functools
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
import test_supervisor as stubbed
from maity_runner import adapters, capabilities, commands, config, pushkey, supervisor, tmux
from maity_runner.asuser import AsUser, Ssh
from test_adapters import PLACEMENT, context
from test_supervisor import key_after_look, recorded, settle
from test_supervisor import placement as stub_placement

from maity import clonecheck, ghpr, gitpush, state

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


PORTED = f"[{HOST}]:2222"
LINE = f"ssh-ed25519 {BLOB}"
COVERS = "a marker or a pattern covers"
UNREAD = "a marker on a line whose host cannot be read"


@pytest.mark.parametrize(
    ("text", "port", "said"),
    [
        # A plain line for the name beside each: without the other line the key would be taken.
        (f"{PORTED} {LINE}\n@revoked [*.example.org]:2222 {LINE}\n", 2222, COVERS),
        (f"{PORTED} {LINE}\n@cert-authority [*.example.org]:2222 {LINE}\n", 2222, COVERS),
        (f"{PORTED} {LINE}\n@revoked [gitlab.example.org]:222? {LINE}\n", 2222, COVERS),
        (f"{PORTED} {LINE}\n@revoked * {LINE}\n", 2222, COVERS),
        (f"{PORTED},!{PORTED} {LINE}\n", 2222, COVERS),
        (f"{PORTED} {LINE}\n!{PORTED},[*.example.org]:2222 {LINE}\n", 2222, COVERS),
        (f"{HOST} {LINE}\n@revoked GITLAB.EXAMPLE.ORG {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\n@Cert-Authority *.EXAMPLE.org {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\n@revoked gitlab.example.or? {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\nGitLab.Example.* {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\n!{HOST},*.example.org {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\n@a-marker-of-later {HOST} {LINE}\n", 22, COVERS),
        (f"{HOST} {LINE}\n@revoked |1|c2FsdA==|aGFzaA== {LINE}\n", 22, UNREAD),
        (f"{HOST} {LINE}\n@cert-authority other.example,|1|c2FsdA==|aGFzaA== {LINE}\n", 22, UNREAD),
        (f"{HOST} {LINE}\n@revoked\n", 22, UNREAD),
    ],
)
def test_a_line_that_speaks_about_the_host_by_another_rule_is_refused_not_skipped(
    files: dict[str, Path], text: str, port: int, said: str
) -> None:
    """Review round 1 of #2819: a marker, a pattern or a negation that matches the name the
    way ssh matches it (`*`, `?`, brackets as themselves, any case) is never passed over."""
    with pytest.raises(pushkey.Unavailable, match=said):
        pushkey.host_keys(known_hosts(files, text), HOST, port)


def test_a_line_that_does_not_speak_about_the_host_is_passed_over(files: dict[str, Path]) -> None:
    path = known_hosts(
        files,
        f"@revoked *.elsewhere.example {LINE}\n"
        f"@revoked [*.example.org]:2222 {LINE}\n"  # another port's name
        f"@cert-authority gitlab.example.or {LINE}\n"  # no part of a name matches
        f"git?ab.example.net,!other.example {LINE}\n"
        f"|1|c2FsdA==|aGFzaA== {LINE}\n"  # a hashed name without a marker
        f"!other.example,GitLab.Example.ORG {LINE} the name in another case\n",
    )
    assert pushkey.host_keys(path, HOST, 22) == (f"{HOST} {LINE}",)
    with pytest.raises(pushkey.Unavailable, match=COVERS):
        pushkey.host_keys(path, HOST, 2222)


@pytest.mark.parametrize(
    ("pattern", "name", "matches"),
    [
        ("*", "[h.example]:2222", True), ("h.example", "h.example", True),
        ("H.Example", "h.example", True), ("h.exampl?", "h.example", True),
        ("h.example?", "h.example", False), ("*.example", "h.example", True),
        ("*.example", "h.example.org", False), ("h.example", "h.example.org", False),
        ("[*.example]:2222", "[h.example]:2222", True), ("[*.example]:2222", "h.example", False),
        ("[h.example]:2222", "h", False), ("[a-z].example", "h.example", False),
        ("h.example", "hxexample", False), ("", "h.example", False),
    ],
)  # fmt: skip
def test_a_host_pattern_matches_as_the_manual_says(pattern: str, name: str, matches: bool) -> None:
    assert pushkey._matches(pattern, name) is matches


def test_a_file_is_read_to_its_end_when_one_read_returns_less(
    files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.read
    monkeypatch.setattr(os, "read", lambda handle, size: real(handle, min(size, 7)))
    assert pushkey.read_key(files["key"]) == KEY
    lines = "".join(f"{HOST} ssh-ed25519 {BLOB[:-2]}{i:02d}\n" for i in range(16))
    assert len(pushkey.host_keys(known_hosts(files, lines), HOST, 22)) == 16
    files["known"].write_text("x" * (pushkey.KNOWN_HOSTS_MAX + 1))
    monkeypatch.setattr(os, "read", lambda handle, size: real(handle, min(size, 1 << 16)))
    monkeypatch.setattr(os, "fstat", lambda handle: os.stat(files["key"]))  # the size not known
    with pytest.raises(pushkey.Unavailable, match="is larger than"):
        pushkey.host_keys(files["known"], HOST, 22)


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


@pytest.mark.parametrize("harness_id", ["claude-code", "codex"])
def test_a_sandboxed_claude_code_or_codex_placement_on_gitlab_with_a_key_gets_one(
    tmp_path: Path, roomy: None, harness_id: str
) -> None:
    """Codex since tsk-jwjs3hsnjjsp: the runner pushes for it from outside its sandbox."""
    assert pushkey.excluded(placed(tmp_path, harness_id)) is None


@pytest.mark.parametrize(
    ("harness_id", "overrides", "said"),
    [
        ("claude-code", {"grant": config.RepositoryGrant()}, "names no push_key"),
        ("claude-code", {"forge": ghpr.GITHUB}, "not on a host [forges] lists as GitLab"),
        ("codex", {"forge": ghpr.GITHUB}, "not on a host [forges] lists as GitLab"),
        ("opencode", {}, "opencode: a push key is offered to sandboxed Claude Code and Codex"),
        ("antigravity", {}, "antigravity: a push key is offered to sandboxed Claude Code and"),
        ("claude-code", {"sandbox": False}, "Claude Code runs without its sandbox here"),
        ("codex", {"sandbox": False}, "Codex runs without its sandbox here"),
        ("claude-code", {"as_user": Ssh(name="h", address="h", login="u")}, "an ssh host"),
        ("codex", {"as_user": Ssh(name="h", address="h", login="u")}, "an ssh host"),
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
             sha=hashlib.sha256(data).hexdigest(), leads=os.getsid(0) == os.getpid())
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
    if flag("ps-fails"):
        sys.exit("ps: cannot read the process table")
    if args[-1] not in procs:
        sys.exit(1)
    print(procs[args[-1]])
elif name == "kill":
    if not flag("ignores" + args[0]):  # `ignores-TERM`, `ignores-KILL`: the agent stays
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
    # The loader leads a session of its own (no terminal to ask on); the others do not.
    assert (agent["leads"], load["leads"], listing["leads"]) == (False, True, False)
    where: Path = tools["where"]
    assert oct(where.stat().st_mode & 0o777) == "0o700"
    assert (where / "pid").read_text() == "4242\n"
    assert oct((where / "pid").stat().st_mode & 0o777) == "0o600"
    assert procs(tools) == {"4242": f"ssh-agent -s -a {sock}"}


def test_the_next_start_ends_the_former_agent_first(tools: dict[str, Any]) -> None:
    begin(tools)
    begin(tools)
    names = [(c["name"], c["argv"][-1]) for c in calls(tools)[3:]]
    assert names[:4] == [("ps", "4242"), ("kill", "4242"), ("ps", "4242"),
                         ("ssh-agent", str(tools["socket"]))]  # fmt: skip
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
def test_a_pid_file_that_holds_no_pid_keeps_the_directory_and_says_what_to_do(
    tools: dict[str, Any], recorded: str
) -> None:
    """Review round 2 of #2819: a pid file that is there and names no process (a start that
    died while writing it) is not "no agent". Nothing is signalled, nothing removed, no second
    agent begun; the refusal tells an operator what to do, and stays until that is done."""
    begin(tools)
    (tools["where"] / "pid").write_text(recorded)
    before = len(calls(tools))
    for act in (lambda: pushkey.stop(AsUser(), tools["where"], tools["under"]),
                lambda: begin(tools)):  # fmt: skip
        with pytest.raises(pushkey.Unavailable, match="holds no pid") as info:
            act()
        assert "by hand" in str(info.value) and str(tools["socket"]) in str(info.value)
    assert calls(tools)[before:] == [] and list(procs(tools)) == ["4242"]
    assert (tools["where"] / "pid").read_text() == recorded
    # An operator's two steps, and the next stop finds nothing recorded.
    (tools["room"] / "procs").write_text("{}")
    (tools["where"] / "pid").unlink()
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert not tools["where"].exists()


def test_a_directory_without_a_pid_file_records_no_agent(tools: dict[str, Any]) -> None:
    tools["where"].mkdir()
    (tools["where"] / "agent.sock").write_text("")
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert calls(tools) == [] and not tools["where"].exists()


@pytest.mark.parametrize("broken", ["read", "listing", "too large", "a link", "a directory"])
def test_a_pid_file_that_cannot_be_read_is_not_an_empty_one(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    """Review round 2 of #2819: an error reading the pid file is "not known", never "no
    agent recorded". The directory and the agent stay, no second agent is begun, and once
    the file reads again the same stop ends the agent."""
    begin(tools)
    pid_file: Path = tools["where"] / "pid"
    failing = [True]  # the error passes: the same file reads again later
    read_whole, entries = AsUser.read_whole, AsUser.entries

    def unread(self: AsUser, path: Path, limit: int, *, under: Path) -> bytes:
        if failing[0] and broken == "read":
            raise OSError(5, "Input/output error")
        return read_whole(self, path, limit, under=under)

    def unlisted(self: AsUser, path: Path, depth: int) -> list[tuple[str, str]]:
        if failing[0] and broken == "listing":
            raise OSError(13, "Permission denied")
        return entries(self, path, depth)

    monkeypatch.setattr(AsUser, "read_whole", unread)
    monkeypatch.setattr(AsUser, "entries", unlisted)
    if broken in ("too large", "a link", "a directory"):
        pid_file.unlink()
        if broken == "too large":
            pid_file.write_text("4242" + " " * 40 + "\n")
        elif broken == "a link":
            (tools["room"] / "elsewhere").write_text("4242\n")
            pid_file.symlink_to(tools["room"] / "elsewhere")
        else:
            pid_file.mkdir()

    def mend() -> None:
        failing[0] = False
        if pid_file.is_symlink() or pid_file.is_file():
            pid_file.unlink()
        elif pid_file.is_dir():
            pid_file.rmdir()
        pid_file.write_text("4242\n")

    before = len(calls(tools))
    said = "could not be listed" if broken == "listing" else "could not be read"
    for act in (lambda: pushkey.stop(AsUser(), tools["where"], tools["under"]),
                lambda: begin(tools)):  # fmt: skip
        with pytest.raises(pushkey.Unavailable, match=said):
            act()
    assert calls(tools)[before:] == [] and list(procs(tools)) == ["4242"]
    assert tools["where"].is_dir()
    mend()
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert procs(tools) == {} and not tools["where"].exists()


class Sudo(AsUser):
    """The agents' side of the `agent_user` layout with its calls answered from a table: what
    `sudo -n -u agents -- <tool> …` would exit with and print, by the tool's name. A tool
    that is not in the table fails as sudo itself fails: exit 1, nothing printed."""

    answers: dict[str, tuple[int, str]] = {}

    def run(self, argv: Any, env: Any = None, input: Any = None, cwd: Any = None,
            timeout: float = 0.0) -> subprocess.CompletedProcess[str]:  # fmt: skip
        code, out = self.answers.get(argv[0], (1, ""))
        return subprocess.CompletedProcess(list(argv), code, out, "")


def test_a_call_on_the_agents_side_that_fails_is_not_known_never_nothing_there(
    tmp_path: Path, roomy: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The `agent_user` layout, where every look goes through sudo: a failed call is neither
    "no directory" nor "no pid file"."""
    under, where = tmp_path / "files", tmp_path / "files" / "agents" / "plc-0003" / "push"
    agents = Sudo(user="agents")
    removed: list[Path] = []
    monkeypatch.setattr(Sudo, "remove_tree", lambda self, path: removed.append(path))
    # sudo answers nothing, the probe exits 0 without a word, or says it cannot tell: not
    # known, for a stop and for a start. Never "no directory".
    for answers in ({}, {"sh": (0, "")}, {"sh": (0, "unknown\n")}, {"sh": (1, "no\n")}):
        monkeypatch.setattr(Sudo, "answers", answers)
        with pytest.raises(OSError, match="gave no answer"):
            pushkey.stop(agents, where, under)
        with pytest.raises(pushkey.Unavailable, match="could not be removed"):
            pushkey.start(agents, where, under, MATERIAL)
    # The probe says no: really not there.
    monkeypatch.setattr(Sudo, "answers", {"sh": (0, "no\n")})
    assert pushkey.stop(agents, where, under) is False
    # The directory is there and the listing fails.
    monkeypatch.setattr(Sudo, "answers", {"sh": (0, "yes\n")})
    with pytest.raises(pushkey.Unavailable, match="could not be listed"):
        pushkey.stop(agents, where, under)
    # Listed, with a pid file, and the read of it fails (the reader's call does not end).
    monkeypatch.setattr(Sudo, "answers", {"sh": (0, "yes\n"), "find": (0, f"f 1 {where}/pid\0")})

    def no_answer(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired("sudo", 1)

    monkeypatch.setattr(subprocess, "run", no_answer)
    with pytest.raises(pushkey.Unavailable, match="could not be read"):
        pushkey.stop(agents, where, under)
    assert removed == []
    # Listed, and no pid file in it: no agent recorded.
    listed = {"sh": (0, "yes\n"), "find": (0, f"f 0 {where}/agent.sock\0")}
    monkeypatch.setattr(Sudo, "answers", listed)
    assert pushkey.stop(agents, where, under) is True and removed == [where]


def test_a_stop_ends_the_agent_and_removes_its_directory(tools: dict[str, Any]) -> None:
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is False  # nothing there
    assert calls(tools) == []
    begin(tools)
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    ended = [(c["name"], c["argv"][0]) for c in calls(tools)[3:]]
    assert ended == [("ps", "-ww"), ("kill", "-TERM"), ("ps", "-ww")]  # seen gone, no KILL
    assert procs(tools) == {} and not tools["where"].exists()


@pytest.fixture
def brief(monkeypatch: pytest.MonkeyPatch) -> None:
    """The waits of an agent's end, short: the stand-in agent answers at once or never."""
    monkeypatch.setattr(pushkey, "TERM_WAIT", 0.3)
    monkeypatch.setattr(pushkey, "KILL_WAIT", 0.3)
    monkeypatch.setattr(pushkey, "POLL", 0.05)


def test_the_waits_of_an_end_are_the_stated_ones() -> None:
    assert (pushkey.TERM_WAIT, pushkey.KILL_WAIT, pushkey.POLL) == (2.0, 2.0, 0.1)


def test_an_agent_that_does_not_go_on_its_term_is_killed_and_only_then_forgotten(
    tools: dict[str, Any], brief: None
) -> None:
    begin(tools)
    (tools["room"] / "ignores-TERM").write_text("")
    before = len(calls(tools))
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    said = [(c["name"], c["argv"][0]) for c in calls(tools)[before:]]
    assert said[:2] == [("ps", "-ww"), ("kill", "-TERM")]
    kill = said.index(("kill", "-KILL"))
    assert kill >= 4 and set(said[2:kill]) == {("ps", "-ww")}  # looked at, more than once
    assert said[kill - 1] == ("ps", "-ww") and said[kill + 1 :] == [("ps", "-ww")]
    assert procs(tools) == {} and not tools["where"].exists()


def test_an_agent_that_cannot_be_seen_to_end_keeps_its_directory_and_pid_file(
    tools: dict[str, Any], brief: None
) -> None:
    begin(tools)
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).write_text("")
    with pytest.raises(pushkey.Unavailable, match="could not be seen to end") as info:
        pushkey.stop(AsUser(), tools["where"], tools["under"])
    assert "4242" in str(info.value) and BODY not in str(info.value)
    assert (tools["where"] / "pid").read_text() == "4242\n" and list(procs(tools)) == ["4242"]
    # No second agent beside it: a start is refused while it stays, and starts nothing.
    before = len(calls(tools))
    with pytest.raises(pushkey.Unavailable, match="could not be seen to end"):
        begin(tools)
    assert "ssh-agent" not in [c["name"] for c in calls(tools)[before:]]
    assert (tools["where"] / "pid").read_text() == "4242\n" and list(procs(tools)) == ["4242"]
    # Once it goes, the next stop finds it by the pid file that stayed.
    (tools["room"] / "ignores-KILL").unlink()
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    assert procs(tools) == {} and not tools["where"].exists()


def test_an_agent_whose_process_cannot_be_read_gets_no_signal_and_is_not_forgotten(
    tools: dict[str, Any], brief: None
) -> None:
    begin(tools)
    (tools["room"] / "ps-fails").write_text("")
    with pytest.raises(pushkey.Unavailable, match="could not be seen to end"):
        pushkey.stop(AsUser(), tools["where"], tools["under"])
    assert "kill" not in [c["name"] for c in calls(tools)]
    assert (tools["where"] / "pid").exists() and list(procs(tools)) == ["4242"]


def test_a_start_that_fails_with_an_agent_that_stays_leaves_its_pid_for_a_later_stop(
    tools: dict[str, Any], brief: None
) -> None:
    for flag in ("load-fails", "ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).write_text("")
    with pytest.raises(pushkey.Unavailable, match="ssh-add did not load the key"):
        begin(tools)
    assert (tools["where"] / "pid").read_text() == "4242\n" and list(procs(tools)) == ["4242"]


def test_the_real_ps_says_nothing_for_a_pid_that_is_no_process(tmp_path: Path) -> None:
    """`_is_agent` reads "no such process" from a failed `ps` that printed nothing, and
    "unknown" from one that printed something: the first is what the real one does."""
    if shutil.which("ps") is None:
        pytest.skip("ps is not installed here")
    child = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603 - this interpreter
    child.wait(60)
    assert pushkey._is_agent(AsUser(), child.pid, tmp_path / "agent.sock") is False
    assert pushkey._is_agent(AsUser(), os.getpid(), tmp_path / "agent.sock") is False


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
    with pytest.raises(pushkey.Unavailable, match="`ssh-agent` is not on agent_path"):
        begin(tools)
    assert not tools["where"].exists()  # said before anything was made


def test_the_agents_tools_are_found_on_agent_path_as_check_finds_them(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 1 of #2822: `check` looks `ssh-agent` and `ssh-add` up on `agent_path`; a
    start must run those very files. They are found with the same lookup, run by their
    absolute paths, and given that PATH, so a tool that is on `agent_path` alone works, and
    one that is missing is said in `check`'s words before anything is made."""
    own = tmp_path / "agents-bin"  # on agent_path only, not on the service's PATH
    own.mkdir()
    stand_ins(own, tools["room"], ("ssh-agent", "ssh-add"))
    service = tmp_path / "service-bin"
    service.mkdir()
    stand_ins(service, tools["room"], ("ps", "kill", "ssh"))
    monkeypatch.setenv("PATH", str(service))  # (no system directory: it may hold the real ones)
    agent_path = f"{own}{os.pathsep}{service}"
    with pytest.raises(pushkey.Unavailable, match="`ssh-agent` is not on agent_path"):
        begin(tools)  # the service's own PATH does not have them
    assert calls(tools) == [] and not tools["where"].exists()
    found = pushkey.start(AsUser(), tools["where"], tools["under"], MATERIAL, path=agent_path)
    assert found == FINGERPRINT
    agent, load, listing = calls(tools)
    assert [c["env"]["PATH"] for c in (agent, load, listing)] == [agent_path] * 3
    assert pushkey.tools(AsUser(), agent_path) == (
        str(own / "ssh-agent"), str(own / "ssh-add"), agent_path,
    )  # fmt: skip
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True
    # The supervisor hands a start its target's agent_path.
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    target.agent_path = agent_path
    assert started(sup, target, tools) is True
    target.agent_path = str(service)  # and without the tools there: check's sentence, no agent
    before = len(calls(tools))
    assert started(sup, target, tools) is False
    said = pushkey.missing_tool("ssh-agent", str(service))
    assert logged[-1] == f"plc-0003: push key: none ({said})"
    assert "ssh-agent" not in [c["name"] for c in calls(tools)[before:]]
    assert tools["record"].read_text() == "" and procs(tools) == {}  # the former start's: gone


def test_check_and_a_start_say_a_missing_tool_in_the_same_words(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    stand_ins(bare, tools["room"], ("ssh", "ssh-add"))
    monkeypatch.setenv("PATH", str(bare))
    errors = [line for level, line in checked(configured(files, tmp_path)) if level == "error"]
    assert errors == [f"push_key: {pushkey.missing_tool('ssh-agent', str(bare))}"]
    with pytest.raises(pushkey.Unavailable) as info:
        begin(tools)
    assert str(info.value) == pushkey.missing_tool("ssh-agent", str(bare))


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
    clock = [1_800_000_000.0]
    target = types.SimpleNamespace(
        as_user=AsUser(), agent_files=under, name="local", remote=False, agent_path=None
    )
    sup: Any = types.SimpleNamespace(
        log=logged.append, cfg=cfg, lock=threading.RLock(), push_ending=set(), push_fresh=set(),
        push_held={}, push_reading=0, push_read=set(), push_retry={},
        targets={"local": target}, clock=clock, now=lambda: clock[0],
    )  # fmt: skip
    for name in ("_has_push_keys", "_stop_push_agent", "_read_push_agents", "_push_claim"):
        setattr(sup, name, functools.partial(getattr(supervisor.Supervisor, name), sup))
    return sup, target, logged


HELD = ("plc-0003", "local")


def session(placement_id: str = "plc-0003", dead: bool = False) -> tmux.Session:
    return tmux.Session("maity_maity_agent-3", dead, 1 if dead else None, 4000, placement_id, 1)


def tick_end(sup: Any, *live: tmux.Session, reached: bool = True, during: Any = None) -> None:
    """One tick as the push key's agents see it, in the tick's own order: the reading gets its
    number, the sessions on `local` are read (`live`), `during` happens while the tick acts on
    its placements and talks to the hub, and then the tick looks at the agents."""
    sup.push_reading += 1
    reading = sup.push_reading
    snapshots = {"local": {s.name: s for s in live}} if reached else {}
    if during is not None:
        during()
    supervisor.Supervisor._end_push_agents(sup, snapshots, reading, sup.now())


def settled(sup: Any, target: Any) -> None:
    """The start of the stand-in placement is over (`_start`'s last word on the agent)."""
    supervisor.Supervisor._push_settled(sup, "plc-0003", target)


def started(sup: Any, target: Any, tools: dict[str, Any], over: bool = True,
            **overrides: Any) -> bool:  # fmt: skip
    """One placement's start as the supervisor's `_push_key` sees it, with the configuration's
    own grant unless a test gives another: whether the key was offered. `over`: the start
    has finished too."""
    overrides.setdefault("grant", sup.cfg.repositories.get(REPOSITORY, config.RepositoryGrant()))
    fresh = Path(tempfile.mkdtemp(dir=tools["room"].parent))
    ctx = placed(fresh, agent_dir=tools["agent_dir"], **overrides)
    placement = {**ctx.placement, "id": "plc-0003"}
    offered = supervisor.Supervisor._push_key(sup, placement, ctx, target)
    if over:
        settled(sup, target)
    return offered


def written(tools: dict[str, Any]) -> str:
    """The record `maity git push` would read for the stand-in placement."""
    return f"v1\n{tools['ssh']}\n{tools['socket']}\n22\n{HOST} ssh-ed25519 {BLOB}\n"


def test_a_start_offers_the_key_writes_the_record_last_and_logs_the_fingerprint(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    assert started(sup, target, tools) is True
    assert logged == [f"plc-0003: push key: offered ({FINGERPRINT})"]
    assert set(sup.push_held) == {HELD} and list(procs(tools)) == ["4242"]
    record: Path = tools["record"]
    assert record.read_text() == written(tools)
    assert oct(record.stat().st_mode & 0o777) == "0o600"
    # maity's own reader takes what the runner wrote.
    assert gitpush.ssh_record_fields(record.read_bytes(), REPOSITORY) == (
        str(tools["ssh"]), str(tools["socket"]), 22, (f"{HOST} ssh-ed25519 {BLOB}",),
    )  # fmt: skip
    # While its session runs, the tick leaves record and agent alone and asks nothing.
    before = len(calls(tools))
    tick_end(sup, session())
    assert len(calls(tools)) == before and list(procs(tools)) == ["4242"]
    assert record.read_text() == written(tools)
    # The session gone: the record emptied, the agent ended in the tick, said once.
    tick_end(sup)
    assert logged[1:] == ["plc-0003: push key: the agent on local is ended"]
    assert record.read_text() == ""
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_held == {}
    before = len(calls(tools))
    tick_end(sup)  # nothing to end, nothing asked, nothing said
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is True
    assert len(logged) == 2 and len(calls(tools)) == before


@pytest.mark.parametrize(
    ("live", "over", "reached", "ended"),
    [
        ((), True, True, True),  # no session of the placement: whatever ended it
        ((session(dead=True),), True, True, True),  # a dead pane is no live session
        ((session("plc-0009"),), True, True, True),  # another placement's session
        ((session(),), True, True, False),
        ((), False, True, False),  # its start is under way
        ((), True, False, False),  # the target did not answer: unknown means kept
    ],
)
def test_each_tick_a_placement_without_a_live_session_has_no_agent(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    live: tuple[tmux.Session, ...], over: bool, reached: bool, ended: bool,
) -> None:  # fmt: skip
    sup, target, _ = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools, over=over)
    tick_end(sup, *live, reached=reached)
    assert (procs(tools) == {}) is ended and tools["where"].exists() is not ended
    assert (sup.push_held == {}) is ended
    assert tools["record"].read_text() == ("" if ended else written(tools))


def test_a_start_that_finishes_while_a_tick_runs_is_not_judged_by_that_ticks_reading(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 2 of #2819: the tick reads the sessions, then launches a start, then talks
    to the hub, then looks at the agents. A start that begins its agent and its session in
    that time is in no session the tick read. Its agent stays; the next reading judges it."""
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    tick_end(sup, during=lambda: started(sup, target, tools))  # read before the start: no session
    assert list(procs(tools)) == ["4242"] and (tools["where"] / "pid").exists()
    assert logged == [f"plc-0003: push key: offered ({FINGERPRINT})"]
    assert tools["record"].read_text() == written(tools)  # the new record is not emptied either
    tick_end(sup, session())  # the tick after, its session live
    assert list(procs(tools)) == ["4242"] and len(logged) == 1
    assert tools["record"].read_text() == written(tools)
    tick_end(sup, session(dead=True))  # and the one that sees it dead
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_held == {}
    assert tools["record"].read_text() == ""


def test_a_start_that_spans_two_ticks_is_judged_by_neither(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The neighbouring window: launched in one tick, still running when the next reads the
    sessions, finished before that tick looks at the agents."""
    sup, target, _ = stand_in(configured(files, tmp_path), tools["under"])
    tick_end(sup, during=lambda: started(sup, target, tools, over=False))
    assert list(procs(tools)) == ["4242"]  # under way: no reading judges it
    tick_end(sup)
    assert list(procs(tools)) == ["4242"]
    tick_end(sup, during=lambda: settled(sup, target))  # finished after this tick's reading
    assert list(procs(tools)) == ["4242"]
    tick_end(sup)  # a reading taken after the start finished, and no session in it
    assert procs(tools) == {} and not tools["where"].exists()


def test_a_start_on_an_ssh_host_holds_nothing_and_asks_nothing(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 2 of #2819: no agent is ever begun on an ssh host, so a start there, the
    tick and the close make no call for one. The reason is logged once per start, and only
    where the repository has a `push_key`."""

    class Untouched:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"the ssh host was asked for {name}")

    host = Ssh(name="h", address="h", login="u")
    for cfg, said in ((configured(files, tmp_path), 1), (parse(base(str(tmp_path / "st"))), 0)):
        sup, target, logged = stand_in(cfg, tools["under"])
        target.remote, target.as_user = True, Untouched()
        started(sup, target, tools, as_user=host)
        assert len(logged) == said and sup.push_held == {} and sup.push_retry == {}
        if said:
            assert logged[0].startswith("plc-0003: push key: none (an ssh host")
        tick_end(sup)
        tick_end(sup, session())
        assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is True
        assert len(logged) == said and sup.push_held == {} and sup.push_read == {"local"}
    assert calls(tools) == [] and not tools["where"].exists()


def test_an_excluded_placement_whose_former_agent_is_gone_is_looked_at_no_more(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, brief: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    started(sup, target, tools, sandbox=False)  # no key for this start: the former agent ended
    assert procs(tools) == {} and sup.push_held == {}
    before = len(calls(tools))
    tick_end(sup)  # its session gone later: nothing held, nothing asked
    assert len(calls(tools)) == before and len(logged) == 2
    # A former agent that cannot be ended stays held, and the tick tries it again.
    started(sup, target, tools)
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).write_text("")
    started(sup, target, tools, sandbox=False)
    assert set(sup.push_held) == {HELD} and "could not be seen to end" in logged[-1]
    tick_end(sup, session())  # the session of that start lives: left alone
    assert len(logged) == 4
    tick_end(sup)
    assert "was not ended" in logged[-1] and set(sup.push_held) == {HELD}
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).unlink()
    sup.clock[0] += supervisor.PUSH_RETRY
    tick_end(sup)
    assert procs(tools) == {} and sup.push_held == {} and not tools["where"].exists()


def test_a_pid_file_the_tick_cannot_read_is_said_and_tried_again(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    failing, read_whole = [True], AsUser.read_whole

    def unread(self: AsUser, path: Path, limit: int, *, under: Path) -> bytes:
        if failing[0]:
            raise OSError(5, "Input/output error")
        return read_whole(self, path, limit, under=under)

    monkeypatch.setattr(AsUser, "read_whole", unread)
    tick_end(sup)
    assert "was not ended: the pid file of the agent's directory" in logged[1]
    assert "could not be read (OSError)" in logged[1] and set(sup.push_held) == {HELD}
    assert list(procs(tools)) == ["4242"] and (tools["where"] / "pid").exists()
    assert tools["record"].read_text() == ""  # emptied first, whatever the pid file does
    started(sup, target, tools)  # a start meanwhile begins no second agent
    assert "push key: none (the pid file" in logged[2] and list(procs(tools)) == ["4242"]
    failing[0] = False
    tick_end(sup)
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_held == {}


def test_the_agents_of_an_earlier_run_are_read_once_and_ended_like_this_runs_own(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runner that was restarted: the agent of a session that ended meanwhile goes at the
    first tick, the agent of a session that still runs stays until that session ends. Whether
    or not the configuration still names a `push_key`."""
    sup, target, _ = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    other = tools["under"] / "agents" / "plc-0007"
    (other / "push").mkdir(parents=True)  # a directory with no agent left in it
    (other / "git").mkdir()  # and what is no push key's directory
    (tools["under"] / "agents" / "plc-0008").mkdir()
    for cfg in (configured(files, tmp_path), parse(base(str(tmp_path / "st")))):
        again, _, logged = stand_in(cfg, tools["under"])
        tick_end(again, session())
        assert logged == ["plc-0007: push key: the agent on local is ended"]
        assert set(again.push_held) == {HELD} and not (other / "push").exists()
        assert again.push_read == {"local"} and list(procs(tools)) == ["4242"]
        assert tools["record"].read_text() == written(tools)
        (other / "push").mkdir()
    tick_end(again)  # read once: what appeared since is none of this run's
    assert procs(tools) == {} and not tools["where"].exists() and again.push_held == {}
    assert tools["record"].read_text() == ""
    assert logged[1:] == ["plc-0003: push key: the agent on local is ended"]
    assert (other / "git").is_dir() and (other / "push").is_dir()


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
        ("codex", {"sandbox": False}, "Codex runs without its sandbox"),
        ("codex", {"forge": ghpr.GITHUB}, "not on a host [forges] lists as GitLab"),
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
    bare = tools["room"].parent / "bare"  # no ssh for the record to name; an end is still seen
    bare.mkdir()
    stand_ins(bare, tools["room"], ("ps", "kill"))
    monkeypatch.setenv("PATH", str(bare))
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


class Counted(AsUser):
    """The runner's own side with every call on it written down: what a start costs."""

    asked: list[tuple[str, str]] = []

    def __getattribute__(self, name: str) -> Any:
        found = object.__getattribute__(self, name)
        if name.startswith("_") or name in ("direct", "here", "user") or not callable(found):
            return found

        def counted(*args: Any, **kwargs: Any) -> Any:
            Counted.asked.append((name, str(args[0]) if args else ""))
            return found(*args, **kwargs)

        return counted


@pytest.mark.parametrize("forge", [ghpr.GITLAB, ghpr.GITHUB])
def test_a_start_that_never_had_a_push_key_costs_one_look_at_its_record(
    tools: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forge: str
) -> None:
    """Review round 1 of #2822: whether a session may start beside what an earlier run left is
    read from the disk at every start on a local target, whatever the configuration names and
    whatever forge the repository is on. For a placement that never had a key that is one
    look at its record, which is not there: no other call, no log line, no state kept."""
    monkeypatch.setattr(Counted, "asked", [])
    sup, target, logged = stand_in(parse(base(str(tmp_path / "st"))), tools["under"])
    tick_end(sup)  # the one look of a run for what an earlier one left: nothing
    assert sup.push_read == {"local"} and sup.push_held == {}
    target.as_user = Counted()
    supervisor.Supervisor._push_claim(sup, "plc-0003", target)  # the tick decides the start
    assert started(sup, target, tools, forge=forge) is False
    assert Counted.asked == [("there", str(tools["record"]))]
    assert logged == [] and sup.push_held == {} and sup.push_fresh == set()
    assert calls(tools) == [] and not tools["record"].exists()
    # A start that never gets as far as that look began no session: back to "absent".
    supervisor.Supervisor._push_claim(sup, "plc-0003", target)
    settled(sup, target)
    assert sup.push_held == {} and len(Counted.asked) == 1
    # Before the run has read the target's directories, the agent's directory is looked at too.
    fresh, target, _ = stand_in(parse(base(str(tmp_path / "st"))), tools["under"])
    target.as_user = Counted()
    monkeypatch.setattr(Counted, "asked", [])
    supervisor.Supervisor._push_claim(fresh, "plc-0003", target)
    assert started(fresh, target, tools, forge=forge) is False
    assert Counted.asked == [("there", str(tools["record"])), ("there", str(tools["where"]))]
    assert fresh.push_held == {}


def test_a_start_without_a_push_key_ends_the_agent_an_earlier_configuration_left(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, target, _ = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    again, target, logged = stand_in(parse(base(str(tmp_path / "st"))), tools["under"])
    tick_end(again, session())  # the session an earlier run started still runs
    assert set(again.push_held) == {HELD} and list(procs(tools)) == ["4242"]
    started(again, target, tools)  # its next start, with no key to offer
    assert procs(tools) == {} and not tools["where"].exists() and logged == []


def test_an_agent_that_cannot_be_ended_is_tried_again(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)

    real, broken = pushkey.stop, [True]

    def fails(*args: Any) -> bool:
        if broken[0]:
            raise OSError("the agents' side does not answer")
        return real(*args)

    monkeypatch.setattr(pushkey, "stop", fails)
    tick_end(sup)
    assert set(sup.push_held) == {HELD}
    assert logged[1:] == ["plc-0003: push key: the agent on local was not ended: OSError"]
    tick_end(sup)  # not at the next tick: an agent that does not go holds up one tick, not all
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is False
    assert len(logged) == 2
    sup.clock[0] += supervisor.PUSH_RETRY
    tick_end(sup)
    assert len(logged) == 3 and list(procs(tools)) == ["4242"]
    broken[0] = False
    sup.clock[0] += supervisor.PUSH_RETRY
    tick_end(sup)
    assert logged[3:] == ["plc-0003: push key: the agent on local is ended"]
    assert procs(tools) == {} and sup.push_held == {} and sup.push_retry == {}


def test_an_agent_that_stays_is_said_with_its_pid_and_blocks_the_next_start(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, brief: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).write_text("")
    tick_end(sup)
    assert "was not ended: the ssh-agent 4242 of" in logged[1]
    assert "could not be seen to end" in logged[1] and set(sup.push_held) == {HELD}
    assert tools["record"].read_text() == ""  # emptied first, whatever the agent does
    started(sup, target, tools)  # the next start: no second agent, and the reason said
    assert "push key: none (the ssh-agent 4242 of" in logged[2]
    assert list(procs(tools)) == ["4242"] and (tools["where"] / "pid").read_text() == "4242\n"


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


# --- a whole supervisor: every way a session ends ---------------------------------------------

SESSION = "maity_maity_agent-3"


@pytest.fixture
def living(
    tmp_path: Path, tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """A whole supervisor (as test_supervisor's `world`, with its tmux stand-in) whose stub
    placement gets a push key's agent from the stand-in tools: who gets one and where the key
    comes from have their own tests above, so both are given here."""
    clock, backend, logs = stubbed.Clock(), stubbed.FakeTmux(), list[str]()
    sup = supervisor.Supervisor(
        stubbed.load(tmp_path), backend, stubbed.Reports(), logs.append,  # type: ignore[arg-type]
        {"stub": capabilities.Probe(None, None, None)}, now=clock, rand=lambda: 0.5,
    )  # fmt: skip
    monkeypatch.setattr(pushkey, "excluded", lambda ctx: None)
    monkeypatch.setattr(pushkey, "push_key_for", lambda cfg, repository: MATERIAL)
    # The record's form has its own tests; a stub placement has no GitLab repository to
    # build one for, so a text that names the socket stands in for it.
    monkeypatch.setattr(pushkey, "record", lambda ssh, sock, material, repository: RECORDED)
    monkeypatch.setattr(supervisor.Supervisor, "_has_push_keys", lambda self: True)
    recorded(sup.cfg)
    return {**tools, "sup": sup, "backend": backend, "clock": clock, "logs": logs}


RECORDED = "v1\nthe record of a start that offered the key\n"


def where_of(living: dict[str, Any]) -> Path:
    (target,) = living["sup"].targets.values()
    return pushkey.directory(target.agent_files / "agents" / "plc-0003")


def record_of(living: dict[str, Any]) -> Path:
    (target,) = living["sup"].targets.values()
    return Path(target.agent_files) / "agents" / "plc-0003" / "git" / "push_ssh"


def begun(living: dict[str, Any]) -> Path:
    """The placement started, its session live and its agent holding the key."""
    living["sup"].update([stub_placement()])
    settle(living["sup"])
    where = where_of(living)
    assert SESSION in living["backend"].live and list(procs(living)) == ["4242"]
    assert (where / "pid").read_text() == "4242\n"
    assert f"plc-0003: push key: offered ({FINGERPRINT})" in living["logs"]
    assert record_of(living).read_text() == RECORDED
    return where


def later(living: dict[str, Any], ticks: int = 8) -> None:
    for _ in range(ticks):
        living["clock"].now += 1000.0
        settle(living["sup"])


def signals(living: dict[str, Any]) -> list[str]:
    return [c["argv"][0] for c in calls(living) if c["name"] == "kill"]


def agents_begun(living: dict[str, Any]) -> int:
    return [c["name"] for c in calls(living)].count("ssh-agent")


def test_a_session_that_exits_has_its_agent_ended_in_the_tick_that_sees_it(
    living: dict[str, Any],
) -> None:
    where = begun(living)
    living["sup"].tick()
    assert list(procs(living)) == ["4242"]  # a live session keeps its agent and its record
    assert record_of(living).read_text() == RECORDED
    living["backend"].exit(SESSION, 1)
    living["sup"].tick()
    assert procs(living) == {} and not where.exists() and signals(living) == ["-TERM"]
    assert record_of(living).read_text() == ""


def test_a_start_that_is_done_before_its_own_tick_looks_keeps_its_agent(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 2 of #2819, in a whole tick: the start launched by a tick begins its agent
    and its session and ends while that tick reports to the hub. The tick read the sessions
    before; it must not take the placement for one without a session."""
    sup, backend = living["sup"], living["backend"]
    report = sup._report

    def slow(desired: Any) -> Any:
        for task in list(sup.tasks.values()):  # the hub answers slowly: the start gets done
            task.join(5)
        return report(desired)

    monkeypatch.setattr(sup, "_report", slow)
    sup.update([stub_placement()])
    sup.tick()
    where = where_of(living)
    assert SESSION in backend.live and not any(t.is_alive() for t in sup.tasks.values())
    assert list(procs(living)) == ["4242"] and (where / "pid").exists()
    assert signals(living) == [] and record_of(living).read_text() == RECORDED
    sup.tick()  # the tick after, the session live
    assert list(procs(living)) == ["4242"] and record_of(living).read_text() == RECORDED
    backend.exit(SESSION, 1)
    sup.tick()  # and the one that reads it dead
    assert procs(living) == {} and not where.exists() and signals(living) == ["-TERM"]
    assert record_of(living).read_text() == ""


def test_a_stop_from_the_hub_ends_the_agent_once_the_session_is_gone(
    living: dict[str, Any],
) -> None:
    where = begun(living)
    living["sup"].update([stub_placement(desired="stopped")])
    living["sup"].tick()
    assert SESSION in living["backend"].live and list(procs(living)) == ["4242"]  # stopping
    later(living)
    assert SESSION not in living["backend"].live and living["backend"].killed == [SESSION]
    assert procs(living) == {} and not where.exists() and agents_begun(living) == 1
    assert record_of(living).read_text() == ""


def test_a_session_killed_under_a_stopped_placement_ends_the_agent(living: dict[str, Any]) -> None:
    """The kills that read no exit (the watch's, the own check's, a person's `tmux
    kill-session`): the session is gone from the next reading, and with it the agent."""
    where = begun(living)
    living["sup"].update([stub_placement(desired="stopped")])
    living["backend"].kill(SESSION)
    living["sup"].tick()
    assert procs(living) == {} and not where.exists()
    assert record_of(living).read_text() == ""


def test_a_placement_that_is_gone_has_its_orphaned_session_and_then_its_agent_ended(
    living: dict[str, Any],
) -> None:
    where = begun(living)
    living["sup"].update([])
    living["sup"].tick()
    assert list(procs(living)) == ["4242"]  # the orphan still runs
    later(living)
    assert living["backend"].live == {} and procs(living) == {} and not where.exists()
    assert record_of(living).read_text() == ""


def test_a_session_that_is_started_again_gets_a_new_agent_and_the_former_one_is_ended(
    living: dict[str, Any],
) -> None:
    """A kill followed by a start in the same tick (the watch's restart, a session that
    vanished), and a new generation: the start ends the former agent before its own."""
    begun(living)
    living["backend"].kill(SESSION)
    settle(living["sup"])
    assert SESSION in living["backend"].live and list(procs(living)) == ["4242"]
    assert agents_begun(living) == 2 and signals(living) == ["-TERM"]
    living["sup"].update([stub_placement(generation=2)])
    later(living)
    assert living["backend"].live[SESSION].generation == 2 and list(procs(living)) == ["4242"]
    assert agents_begun(living) == 3 and signals(living) == ["-TERM", "-TERM"]


def test_a_start_whose_session_does_not_begin_leaves_no_agent(living: dict[str, Any]) -> None:
    def fails(*args: Any) -> None:
        raise RuntimeError("tmux: no server")

    living["backend"].start = fails
    living["sup"].update([stub_placement()])
    living["sup"].tick()
    for task in list(living["sup"].tasks.values()):
        task.join(5)
    # Ended by the start itself, before any tick looks.
    assert agents_begun(living) == 1 and signals(living) == ["-TERM"]
    assert procs(living) == {} and not where_of(living).exists()
    assert record_of(living).read_text() == ""
    assert any("start failed: RuntimeError" in line for line in living["logs"])


def test_the_key_is_offered_after_every_refusal_and_before_the_settings_are_built(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings and the prompt are built from whether the key was offered, so the offer
    comes before them; a start refused before that has begun no agent."""
    order: list[str] = []
    backend = living["backend"]
    real = {"key": supervisor.Supervisor._push_key, "launch": adapters.launch,
            "start": backend.start}  # fmt: skip

    def noted(name: str) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            order.append(name)
            return real[name](*args, **kwargs)

        return call

    monkeypatch.setattr(supervisor.Supervisor, "_push_key", noted("key"))
    monkeypatch.setattr(adapters, "launch", noted("launch"))
    backend.start = noted("start")
    begun(living)
    assert order == ["key", "launch", "start"]


def test_a_start_that_is_refused_begins_no_agent(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapters, "root_refusal", lambda ctx: "no")
    living["sup"].update([stub_placement()])
    living["sup"].tick()
    for task in list(living["sup"].tasks.values()):
        task.join(5)
    assert calls(living) == [] and not where_of(living).exists()
    assert living["backend"].started == []


@pytest.mark.parametrize("step", ["launch", "limit file"])
def test_a_start_that_fails_after_the_offer_withdraws_it(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def fails(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("no")

    if step == "launch":
        monkeypatch.setattr(adapters, "launch", fails)
    else:
        monkeypatch.setattr(supervisor.Supervisor, "_clear_limit_file", fails)
    living["sup"].update([stub_placement()])
    living["sup"].tick()
    for task in list(living["sup"].tasks.values()):
        task.join(5)
    assert agents_begun(living) == 1 and signals(living) == ["-TERM"]
    assert procs(living) == {} and not where_of(living).exists()
    assert record_of(living).read_text() == ""
    assert living["backend"].started == []


# --- the push state: who may touch a placement's agent, and when (review round 3) --------------


def held_back(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> tuple[Any, Any]:
    """`owner.name` made to wait: (an event set when a call reached it, an event that lets the
    call go on). How the tests below hold a start thread at one exact place."""
    reached, go, real = threading.Event(), threading.Event(), getattr(owner, name)

    def waits(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        assert go.wait(20), f"{name} was never let go"
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, waits)
    return reached, go


def joined(living: dict[str, Any]) -> None:
    for task in list(living["sup"].tasks.values()):
        task.join(20)
        assert not task.is_alive()


def test_a_start_is_starting_from_the_moment_it_is_decided_until_its_thread_ends(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state is set by the tick when it decides the start (`_launch`), not when the thread
    gets to the key: held at its first step, long before `_push_key`, it is "starting"."""
    sup = living["sup"]
    reached, go = held_back(monkeypatch, supervisor.Supervisor, "_start")
    sup.update([stub_placement()])
    sup.tick()
    assert reached.wait(20)
    assert sup.push_held == {HELD: None} and calls(living) == []
    go.set()
    joined(living)
    assert sup.push_held == {HELD: sup.push_reading} and list(procs(living)) == ["4242"]


def rename_under_the_look(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The order of tsk-p5d5nza8vkt3, step by step and without a pause: the tick's first look
    at the agents' files waits until the start's thread stands at the rename of a temporary
    file there; the listing reads that name; the rename happens; only then does the listing
    look at the name. What came by, in its order."""
    seen: list[str] = []
    written, read, renamed = threading.Event(), threading.Event(), threading.Event()
    replace, there, entries, stat_ = state._replace, AsUser.there, AsUser.entries, os.stat

    def below(path: Path) -> int:  # how deep under `agents`, 0 when not there
        return len(path.parts) - path.parts.index("agents") - 1 if "agents" in path.parts else 0

    def held_rename(tmp: Path, path: Path) -> None:
        if below(tmp) in (2, 3) and not written.is_set():
            seen.append(f"the start stands at the rename of {tmp.parent.name}/{path.name}")
            written.set()
            assert read.wait(20), "the listing never read the temporary name"
            replace(tmp, path)
            seen.append("renamed")
            renamed.set()
            return
        replace(tmp, path)

    def late_there(self: AsUser, path: Path, name_only: bool = False) -> bool | None:
        if path.name == "agents" and not read.is_set():
            assert written.wait(20), "the start never wrote"
        return there(self, path, name_only)

    def late_entries(self: AsUser, path: Path, depth: int) -> list[tuple[str, str]]:
        if path.name == "agents" and not read.is_set():
            assert written.wait(20), "the start never wrote"
        return entries(self, path, depth)

    def late_stat(path: Any, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> Any:
        # The listing's look at a name it read: relative to its directory's handle, or by its
        # path where the listing walks by path names. While the start stands at its rename.
        temporary = isinstance(path, (str, Path)) and str(path).endswith(".tmp")
        if (temporary and written.is_set() and not read.is_set() and not follow_symlinks
                and (dir_fd is not None or below(Path(path)) > 0)):  # fmt: skip
            seen.append("the listing read the temporary name")
            read.set()
            assert renamed.wait(20), "the rename never came"
        return stat_(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(state, "_replace", held_rename)
    monkeypatch.setattr(AsUser, "there", late_there)
    monkeypatch.setattr(AsUser, "entries", late_entries)
    monkeypatch.setattr(os, "stat", late_stat)
    return seen


def test_the_first_look_at_the_agents_files_beside_a_starts_rename_reads_the_target(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """tsk-p5d5nza8vkt3, the root of both failures of tsk-h4fjmkhd0ghs: the run's one listing
    of the agents' files met a temporary file of the start beside it as the start renamed it
    over its path, failed whole, and the target stayed unread for PUSH_RETRY: every close
    there waited that long, and the look for a former run's agents with it. The name that
    went is not there, and the listing goes on: the target is read."""
    sup, logs = living["sup"], living["logs"]
    seen = rename_under_the_look(monkeypatch)
    begun(living)
    assert seen[0].startswith("the start stands at the rename of ")
    assert seen[1:] == ["the listing read the temporary name", "renamed"]
    assert sup.push_read == {"local"} and sup.push_retry == {}
    assert not any("could not be listed" in line for line in logs)
    assert sup.push_held == {HELD: 1}  # the start's own entry, not one read from the disk


@pytest.mark.parametrize("at", ["before the key", "at the key"])
@pytest.mark.parametrize("fails", [False, True])
def test_a_close_while_a_start_is_in_flight_waits_and_no_agent_is_left(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch, at: str, fails: bool
) -> None:
    """Review round 3 of #2819, 1A: the hub closes the placement while its start runs. The
    close does not take the placement for one with nothing to end: it is put off, the start
    goes on, and what the start began is ended, by the start itself when it fails, else by
    the tick once the closed placement's session is gone. Then the close completes."""
    sup, backend = living["sup"], living["backend"]
    if at == "before the key":  # the last step before the offer here
        reached, go = held_back(monkeypatch, adapters, "root_refusal")
    else:
        reached, go = held_back(monkeypatch, pushkey, "start")

    def no_session(*args: Any) -> None:
        raise RuntimeError("tmux: no server")

    if fails:
        backend.start = no_session
    sup.update([stub_placement()])
    sup.tick()
    assert reached.wait(20) and sup.push_held == {HELD: None}
    sup.update([])
    sup.closed([stubbed.CLOSED])
    target = sup.targets["local"]
    assert supervisor.Supervisor._stop_push_agent(sup, "plc-0003", target) is False
    sup._clear_scratch(set(), set(sup.targets))
    assert "plc-0003" not in sup.scratch_cleared and sup.push_held == {HELD: None}
    assert calls(living) == []  # nothing was asked of the agents' side for it
    go.set()
    joined(living)
    assert agents_begun(living) == 1
    if fails:  # ended by the start itself; the entry dropped by the stop that saw it gone
        assert procs(living) == {} and signals(living) == ["-TERM"] and sup.push_held == {}
        assert record_of(living).read_text() == ""
    else:  # a live agent of a closed placement: held, so it is not forgotten
        assert list(procs(living)) == ["4242"] and set(sup.push_held) == {HELD}
        assert record_of(living).read_text() == RECORDED
    later(living)
    assert backend.live == {} and procs(living) == {} and not where_of(living).exists()
    assert record_of(living).read_text() == ""
    assert sup.push_held == {} and "plc-0003" in sup.scratch_cleared
    assert signals(living) == ["-TERM"] and agents_begun(living) == 1


@pytest.mark.parametrize("target", ["read", "unread"])
def test_a_start_decided_in_a_tick_keeps_that_tick_from_ending_the_placements_former_agent(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Review round 3 of #2819, 1B: a placement with a settled entry (its session read dead)
    gets a new generation, and the same tick decides its start. That tick's look at the agents
    comes before the start's thread reaches the key. It must not end the former agent then,
    nor drop the entry: the start does both, in its own thread, and begins its own.

    Both states the run's one look for a former run's agents can leave: the target read, and
    the target unread with a time to try again (no answer here, as a call on the agents' side
    that failed; until tsk-p5d5nza8vkt3 also a listing beside a start's writes). The second
    failed this test once when it asked for an empty `push_retry` and left the two threads'
    order open (tsk-h4fjmkhd0ghs)."""
    sup, backend = living["sup"], living["backend"]
    unread = ("", "local")
    if target == "unread":  # the look at `agents` itself is the one that gets no answer
        unanswered(monkeypatch, {"record": where_of(living).parents[1]})
    key_after_look(sup)
    where = begun(living)
    sup.tick()
    backend.exit(SESSION, 1)
    sup.push_retry[HELD] = living["clock"].now + 5.0  # and an end that failed a moment ago
    reached, go = held_back(monkeypatch, supervisor.Supervisor, "_start")
    sup.update([stub_placement(generation=2)])
    sup.tick()  # reads the session dead, decides the start, looks at the agents
    assert reached.wait(20)
    assert sup.push_held == {HELD: None}  # and the claim took the failed end's time with it
    if target == "read":
        assert sup.push_retry == {} and sup.push_read == {"local"}
    else:
        assert sup.push_retry == {unread: living["clock"].now + supervisor.PUSH_RETRY}
        assert sup.push_read == set()
    assert signals(living) == [] and list(procs(living)) == ["4242"] and where.is_dir()
    assert record_of(living).read_text() == RECORDED  # nor emptied by that tick
    go.set()
    joined(living)
    assert signals(living) == ["-TERM"] and agents_begun(living) == 2  # the start's own doing
    assert record_of(living).read_text() == RECORDED  # the new start's own record
    assert list(procs(living)) == ["4242"] and (where / "pid").exists()
    assert backend.live[SESSION].generation == 2
    sup.tick()
    sup.tick()
    assert list(procs(living)) == ["4242"] and signals(living) == ["-TERM"]


def test_the_agent_of_a_former_run_is_not_ended_by_the_tick_that_decides_its_placements_start(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1B with an entry read from a former run (settled at 0): the tick that reads it and
    decides the placement's start in one go leaves it to that start."""
    cfg = configured(files, tmp_path)
    sup, target, _ = stand_in(cfg, tools["under"])
    started(sup, target, tools)
    again, target, logged = stand_in(cfg, tools["under"])  # the runner restarted
    claim = functools.partial(supervisor.Supervisor._push_claim, again, "plc-0003", target)
    tick_end(again, during=claim)  # no session read, and its start decided in this tick
    assert again.push_held == {HELD: None} and list(procs(tools)) == ["4242"] and logged == []
    # Both outcomes the review saw are shut: the tick's end neither stops nor forgets it.
    before = len(calls(tools))
    assert supervisor.Supervisor._stop_push_agent(again, "plc-0003", target) is False
    tick_end(again)
    assert again.push_held == {HELD: None} and len(calls(tools)) == before
    assert tools["record"].read_text() == written(tools)  # and the record stands
    started(again, target, tools)  # the start: the former agent ended, its own begun
    assert [c["argv"][0] for c in calls(tools)[before:] if c["name"] == "kill"] == ["-TERM"]
    assert list(procs(tools)) == ["4242"] and again.push_held == {HELD: again.push_reading}


def test_an_end_under_way_and_a_start_of_the_same_placement_never_meet(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other direction: while the tick's end holds the entry ("ending"), nothing claims it
    for a start, and a `_push_key` that came by anyway touches nothing."""
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    seen: list[Any] = []
    stop = pushkey.stop

    def meanwhile(*args: Any) -> bool:
        seen.append(set(sup.push_ending))
        supervisor.Supervisor._push_claim(sup, "plc-0003", target)
        seen.append(dict(sup.push_held))
        before = len(calls(tools))
        with pytest.raises(pushkey.RecordUnknown, match="the tick is withdrawing"):
            started(sup, target, tools, over=False)  # no session beside an end under way
        seen.append(calls(tools)[before:])
        return stop(*args)

    monkeypatch.setattr(pushkey, "stop", meanwhile)
    tick_end(sup)
    assert seen == [{HELD}, {HELD: 0}, []]
    assert logged[1:] == ["plc-0003: push key: the agent on local is ended"]
    assert procs(tools) == {} and sup.push_held == {} and sup.push_ending == set()


def test_a_start_that_fails_ends_the_agent_it_began_whatever_the_state_says(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, brief: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    rollback = functools.partial(supervisor.Supervisor._push_rollback, sup, "plc-0003", target)
    started(sup, target, tools, over=False)
    del sup.push_held[HELD]  # nothing in the runner does this; the start does not rely on it
    assert tools["record"].read_text() == written(tools)
    rollback(True)
    assert procs(tools) == {} and not tools["where"].exists() and sup.push_held == {}
    assert tools["record"].read_text() == ""  # the offer withdrawn whole, record first
    assert logged[-1] == "plc-0003: push key: the agent on local is ended"
    # An agent that does not go is not forgotten: held again, for the tick to try.
    started(sup, target, tools, over=False)
    del sup.push_held[HELD]
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).write_text("")
    rollback(True)
    assert "was not ended" in logged[-1] and sup.push_held == {HELD: None}
    settled(sup, target)
    for flag in ("ignores-TERM", "ignores-KILL"):
        (tools["room"] / flag).unlink()
    tick_end(sup)  # not before its time
    assert list(procs(tools)) == ["4242"]
    sup.clock[0] += supervisor.PUSH_RETRY
    tick_end(sup)
    assert procs(tools) == {} and sup.push_held == {} and sup.push_retry == {}
    # A start that began nothing and holds nothing asks nothing.
    before = len(calls(tools))
    rollback(False)
    assert len(calls(tools)) == before


def test_one_placements_slow_end_does_not_hold_up_another_placements_start(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No lock is held across a call on the agents' side: while the tick's end of one
    placement's agent is stuck there, another placement's start gets its key."""
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    started(sup, target, tools)
    stuck, go, stop = threading.Event(), threading.Event(), pushkey.stop

    def slow(as_user: AsUser, where: Path, under: Path) -> bool:
        if where == tools["where"]:
            stuck.set()
            assert go.wait(20)
        return stop(as_user, where, under)

    monkeypatch.setattr(pushkey, "stop", slow)
    ending = threading.Thread(target=tick_end, args=(sup,))
    ending.start()
    assert stuck.wait(20)
    other = tools["under"] / "agents" / "plc-0009"
    other.mkdir(mode=0o700)
    fresh = Path(tempfile.mkdtemp(dir=tmp_path))
    ctx = placed(fresh, agent_dir=other, grant=sup.cfg.repositories[REPOSITORY])
    assert supervisor.Supervisor._push_key(sup, {**ctx.placement, "id": "plc-0009"}, ctx, target)
    assert logged[-1] == f"plc-0009: push key: offered ({FINGERPRINT})" and ending.is_alive()
    assert sup.push_ending == {HELD} and sup.push_held[("plc-0009", "local")] is None
    go.set()
    ending.join(20)
    assert set(sup.push_held) == {("plc-0009", "local")} and len(procs(tools)) == 1


def no_new_threads(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """A start thread cannot be started while the answer's one flag is true (the system has
    no more threads); every other thread starts as ever."""
    refusing, start = [True], threading.Thread.start

    def refused(self: threading.Thread) -> None:
        if refusing[0] and self.name.startswith("maity-start-"):
            raise RuntimeError("can't start new thread")
        start(self)

    monkeypatch.setattr(threading.Thread, "start", refused)
    return refusing


def test_a_start_whose_thread_cannot_be_started_does_not_stay_starting(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 4 of #2819, as it was reproduced: a placement with a former agent, its
    session read dead, a new generation, no thread for the start, and the placement removed.
    The state is settled where the start failed, so the next reading ends the former agent,
    and the close completes."""
    sup, backend, logs = living["sup"], living["backend"], living["logs"]
    where = begun(living)
    backend.exit(SESSION, 1)
    no_new_threads(monkeypatch)
    sup.update([stub_placement(generation=2)])
    sup.tick()
    assert any("plc-0003: RuntimeError: can't start new thread" in line for line in logs)
    assert sup.push_held == {HELD: sup.push_reading} and "plc-0003" not in sup.tasks
    assert list(procs(living)) == ["4242"] and where.is_dir()  # this reading does not judge it
    assert record_of(living).read_text() == RECORDED  # nor its record
    sup.update([])  # the placement goes away
    sup.closed([stubbed.CLOSED])
    for _ in range(3):
        living["clock"].now += 1000.0
        sup.tick()
    assert procs(living) == {} and not where.exists() and sup.push_held == {}
    assert record_of(living).read_text() == ""  # emptied with the former agent's end
    assert "plc-0003" in sup.scratch_cleared
    assert signals(living) == ["-TERM"] and agents_begun(living) == 1


def test_a_placement_whose_thread_could_not_be_started_starts_at_a_later_tick(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, backend = living["sup"], living["backend"]
    refusing = no_new_threads(monkeypatch)
    sup.update([stub_placement()])
    sup.tick()
    assert sup.tasks == {} and sup.push_held == {HELD: sup.push_reading}
    assert calls(living) == [] and backend.started == []
    refusing[0] = False
    settle(sup)
    settle(sup)
    assert SESSION in backend.live and list(procs(living)) == ["4242"]
    assert set(sup.push_held) == {HELD}


# --- a close beside a start in flight (tsk-h4fjmkhd0ghs) ---------------------------------------


def passes(sup: Any) -> list[str]:
    """One entry per pass of a close over everything but its push part (the step before it)."""
    seen: list[str] = []
    step = sup._remove_tmpdir

    def counted(p: dict[str, Any], target: Any) -> bool:
        seen.append(p["id"])
        return bool(step(p, target))

    sup._remove_tmpdir = counted
    return seen


def test_a_close_beside_a_start_in_flight_comes_again_whole_until_the_start_is_over(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the push part of a close waits, the whole close comes again at each tick. That
    repetition is what removes what a start in flight makes late: here the start is held just
    before it makes its scratch, two passes of the close find nothing, the start makes the
    scratch and stops, and the pass after it removes the scratch. A close that remembered
    its first pass as done would leave it (tried on #2833 and taken back: its review found
    ways to complete a close beside a running start). How the close should wait for a start
    is tsk-g5rthx7se29f."""
    sup = living["sup"]
    seen = passes(sup)
    reached, go = held_back(monkeypatch, supervisor.Supervisor, "_scratch")
    sup.update([stub_placement()])
    sup.tick()
    assert reached.wait(20) and sup.push_held == {HELD: None}
    sup.update([])
    sup.closed([stubbed.CLOSED])
    sup.tick()
    sup.tick()
    assert seen == ["plc-0003"] * 2 and sup.scratch_cleared == set()
    room = stubbed.scratch_of(sup)
    assert not room.exists()
    go.set()
    joined(living)
    assert room.is_dir() and living["backend"].started == []  # made after two passes
    sup.tick()
    sup.tick()
    assert not room.exists() and sup.scratch_cleared == {"plc-0003"} and sup.push_held == {}
    assert len(seen) <= 4 and calls(living) == []


# --- the probe: yes, no, or no answer ----------------------------------------------------------


class Agents(AsUser):
    """The agents' user's side run here: every look goes through the shell calls the
    `agent_user` layout makes through sudo (as test_antigravity's stand-in of that side)."""

    @property
    def direct(self) -> bool:
        return False

    def run(self, argv: Any, env: Any = None, input: Any = None, cwd: Any = None,
            timeout: float = 60) -> subprocess.CompletedProcess[str]:  # fmt: skip
        return subprocess.run(list(argv), capture_output=True, text=True, input=input,
                              timeout=timeout, check=False)  # fmt: skip


@pytest.mark.parametrize("side", ["single", "agent_user"])
def test_whether_an_agents_directory_is_there_is_yes_no_or_no_answer(
    tmp_path: Path, side: str
) -> None:
    """Review round 3 of #2819, 2A: one look that says yes, no, or nothing. A directory on the
    way that cannot be searched is no answer, on either side; it was a "no" through sudo."""
    as_user = AsUser() if side == "single" else Agents("a")
    under = tmp_path / "files"
    where = under / "agents" / "plc-0003" / "push"
    where.mkdir(parents=True)
    assert pushkey._directory_there(as_user, where) is True
    assert pushkey._directory_there(as_user, where.parent / "none") is False
    assert pushkey._directory_there(as_user, under / "agents" / "plc-0009" / "push") is False
    (where.parent / "a-file").write_text("")
    assert pushkey._directory_there(as_user, where.parent / "a-file") is False
    where.parent.chmod(0o000)
    try:
        if os.access(where.parent, os.X_OK):  # root searches a 0000 directory anyway
            pytest.skip("running as a user that searches a 0000 directory")
        with pytest.raises(OSError, match="gave no answer"):
            pushkey._directory_there(as_user, where)
        with pytest.raises(OSError, match="gave no answer"):
            pushkey.stop(as_user, where, under)
        with pytest.raises(OSError, match="gave no answer"):
            pushkey._directory_there(as_user, where.parent / "none")
    finally:
        where.parent.chmod(0o700)


def test_a_target_whose_agents_files_give_no_answer_is_not_taken_for_read(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3 of #2819, 2B: the one look for a former run's agents. A sudo call that
    fails is no "nothing there": the target stays unread, said once, and is read later."""
    cfg = configured(files, tmp_path)
    sup, target, _ = stand_in(cfg, tools["under"])
    started(sup, target, tools)
    again, target, logged = stand_in(cfg, tools["under"])  # the runner restarted
    target.as_user = Sudo(user="agents")
    line = ("push key: the agents' files on local could not be listed for agents of an "
            "earlier run: OSError")  # fmt: skip
    for said, answers in enumerate(({}, {"sh": (0, "unknown\n")}, {"sh": (0, "")}), 1):
        monkeypatch.setattr(Sudo, "answers", answers)  # sudo fails; cannot tell; says nothing
        tick_end(again)
        tick_end(again)  # the same minute: not asked again, not said again
        assert again.push_read == set() and again.push_held == {}
        assert supervisor.Supervisor._stop_push_agent(again, "plc-0003", target) is False
        assert logged == [line] * said
        again.clock[0] += supervisor.PUSH_RETRY
    target.as_user = AsUser()
    tick_end(again, session())
    assert again.push_read == {"local"} and again.push_held == {HELD: 0}
    tick_end(again)
    assert procs(tools) == {} and again.push_held == {}


@pytest.mark.parametrize("side", ["single", "agent_user"])
def test_only_a_name_of_a_placements_shape_is_read_as_a_former_runs(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, side: str
) -> None:
    """The one look for a former run's agents takes a directory under `agents` for a
    placement's only when its name has a placement id's shape (tsk-1n85bfjsd5bs): the tick
    acts under `agents/<name>` for what it holds. Another name there, with a `push`
    directory or a record file in it, is not held, and nothing of it is asked or touched."""
    cfg = configured(files, tmp_path)
    sup, target, _ = stand_in(cfg, tools["under"])
    started(sup, target, tools)
    agents = tools["under"] / "agents"
    for name in ("notes", "PLC-0003", "plc-", "plc-0003.old"):
        (agents / name / "push").mkdir(parents=True)
        (agents / name / "push" / "pid").write_text("4242\n")
        (agents / name / "git").mkdir()
        (agents / name / "git" / "push_ssh").write_text("v1\nkept\n")
    again, target, logged = stand_in(cfg, tools["under"])  # the runner restarted
    if side == "agent_user":
        target.as_user = Agents("agents")
    before = len(calls(tools))
    tick_end(again, session())
    assert again.push_read == {"local"} and again.push_held == {HELD: 0} and logged == []
    target.as_user = AsUser()
    tick_end(again)  # the former run's own agent is ended; the other names are not looked at
    assert again.push_held == {} and procs(tools) == {}
    assert [c["name"] for c in calls(tools)[before:]].count("kill") == 1
    for name in ("notes", "PLC-0003", "plc-", "plc-0003.old"):
        assert (agents / name / "push" / "pid").read_text() == "4242\n"
        assert (agents / name / "git" / "push_ssh").read_text() == "v1\nkept\n"


def test_a_listing_through_sudo_that_fails_once_still_reads_the_target(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    """tsk-p5d5nza8vkt3, the agents' user's side: `find` exits non-zero when a name goes while
    it reads (a start beside it renaming a file), and that listing is made once more. The one
    look for a former run's agents then reads the target: no time to wait, no line, and what
    the former run left is found."""
    cfg = configured(files, tmp_path)
    sup, target, _ = stand_in(cfg, tools["under"])
    started(sup, target, tools)
    again, target, logged = stand_in(cfg, tools["under"])  # the runner restarted
    finds: list[int] = []

    class Once(Agents):
        def run(self, argv: Any, env: Any = None, input: Any = None, cwd: Any = None,
                timeout: float = 60) -> subprocess.CompletedProcess[str]:  # fmt: skip
            done = super().run(argv, env, input, cwd, timeout)
            if argv[0] == "find":
                finds.append(done.returncode)
                if len(finds) == 1:  # as if a name had gone under this one
                    return subprocess.CompletedProcess(list(argv), 1, done.stdout, "gone\n")
            return done

    target.as_user = Once("agents")
    tick_end(again, session())
    assert finds == [0, 0, 0]  # the first answered as failed, made again; then the records
    assert again.push_read == {"local"} and again.push_retry == {} and logged == []
    assert again.push_held == {HELD: 0}


def test_a_call_that_does_not_end_while_the_agent_is_set_up_ends_the_agent_again(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3 of #2819: a call through sudo that does not end in time is no OSError
    (subprocess.TimeoutExpired). After the agent began, it must not skip the agent's end."""
    write = AsUser.write

    def no_answer(self: AsUser, path: Path, text: str) -> Path:
        if path.name == "pid":
            raise subprocess.TimeoutExpired(["sudo", "-n", "-u", "agents", "--", "sh"], 60)
        return write(self, path, text)

    monkeypatch.setattr(AsUser, "write", no_answer)
    with pytest.raises(pushkey.Unavailable, match="could not be set up \\(TimeoutExpired\\)"):
        begin(tools)
    assert [c["name"] for c in calls(tools)] == ["ssh-agent", "ps", "kill", "ps"]
    assert procs(tools) == {} and not tools["where"].exists()

    def hangs(self: AsUser, path: Path) -> None:
        raise subprocess.TimeoutExpired(["sudo", "-n", "-u", "agents", "--", "rm"], 60)

    tools["where"].mkdir()
    monkeypatch.setattr(AsUser, "remove_tree", hangs)
    with pytest.raises(pushkey.Unavailable, match="could not be removed \\(TimeoutExpired\\)"):
        begin(tools)


def test_a_record_is_not_left_standing_because_a_call_gave_no_answer(
    tools: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record follows the agent's rule (review round 3 of #2819): whether there is one to
    empty is asked with the probe; no answer is not "no record", and nothing after it runs."""
    agents = Sudo(user="agents")
    removed: list[Path] = []
    monkeypatch.setattr(Sudo, "remove_tree", lambda self, path: removed.append(path))
    for answers in ({}, {"sh": (0, "unknown\n")}, {"sh": (0, "")}):
        monkeypatch.setattr(Sudo, "answers", answers)
        with pytest.raises(pushkey.RecordUnknown, match="gave no answer about .*push_ssh"):
            pushkey.withdraw(agents, tools["agent_dir"], tools["under"])
    monkeypatch.setattr(Sudo, "answers", {"sh": (0, "no\n")})
    assert pushkey.withdraw(agents, tools["agent_dir"], tools["under"]) is False
    assert removed == []
    # And the runner's own side, where the record is a file: emptied, then the agent ended.
    assert offered(tools) == FINGERPRINT
    assert pushkey.withdraw(AsUser(), tools["agent_dir"], tools["under"]) is True
    assert tools["record"].read_text() == "" and procs(tools) == {}


def test_a_record_write_that_does_not_end_withdraws_the_offer(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    write = AsUser.write

    def no_answer(self: AsUser, path: Path, text: str) -> Path:
        if path == tools["record"] and text:
            write(self, path, text)  # it landed, and the call never came back
            raise subprocess.TimeoutExpired(["sudo", "-n", "-u", "agents", "--", "sh"], 60)
        return write(self, path, text)

    monkeypatch.setattr(AsUser, "write", no_answer)
    with pytest.raises(pushkey.Unavailable, match="could not be written \\(TimeoutExpired\\)"):
        offered(tools)
    assert tools["record"].read_text() == "" and procs(tools) == {}
    assert not tools["where"].exists()


def unanswered(monkeypatch: pytest.MonkeyPatch, tools: dict[str, Any]) -> list[bool]:
    """The look for the placement's record gets no answer while the answer's one flag is
    true; every other look is as ever."""
    silent, there = [True], AsUser.there

    def asked(self: AsUser, path: Path, name_only: bool = False) -> bool | None:
        if silent[0] and path == tools["record"]:
            return None
        return there(self, path, name_only)

    monkeypatch.setattr(AsUser, "there", asked)
    return silent


def test_a_record_that_cannot_be_made_sure_of_is_never_taken_for_empty(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start that gets no key must find no record of a former start. Where the look for it
    gets no answer, the start does not go on (RecordUnknown leaves `_push_key`); the former
    agent is ended all the same, so the record that stands names a socket nobody serves, and
    maity's own look at that socket refuses. The tick's end is not done either, and is tried
    again until the record is seen empty."""
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    assert started(sup, target, tools) is True
    silent = unanswered(monkeypatch, tools)
    with pytest.raises(pushkey.RecordUnknown, match="gave no answer about the record"):
        started(sup, target, tools, sandbox=False)
    assert tools["record"].read_text() == written(tools)  # it stands
    assert procs(tools) == {} and not tools["socket"].exists()  # its agent does not
    with pytest.raises(gitpush.Refused):
        gitpush.check_agent(str(tools["socket"]))
    assert sup.push_held == {HELD: None}  # held: never taken for done
    with pytest.raises(pushkey.RecordUnknown):  # a start that would offer the key: the same
        started(sup, target, tools)
    assert "ssh-agent" not in [c["name"] for c in calls(tools)[3:]]
    settled(sup, target)
    tick_end(sup)
    assert "was not ended: the agents' side gave no answer about the record" in logged[-1]
    assert set(sup.push_held) == {HELD} and tools["record"].read_text() == written(tools)
    silent[0] = False
    sup.clock[0] += supervisor.PUSH_RETRY
    tick_end(sup)
    assert tools["record"].read_text() == "" and sup.push_held == {}


def test_no_session_starts_beside_a_record_that_could_not_be_made_sure_of(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same in a whole start: the start fails as any start that fails, no session is
    begun, and the start is tried again; once the look answers, it offers the key anew."""
    sup, backend, logs = living["sup"], living["backend"], living["logs"]
    begun(living)
    backend.exit(SESSION, 1)
    silent = unanswered(monkeypatch, {"record": record_of(living)})
    sup.update([stub_placement(generation=2)])
    sup.tick()
    joined(living)
    assert len(backend.started) == 1 and SESSION not in backend.live  # no second session
    assert any("start failed: RecordUnknown" in line for line in logs)
    assert procs(living) == {} and set(sup.push_held) == {HELD}
    silent[0] = False
    later(living)
    assert backend.live[SESSION].generation == 2 and list(procs(living)) == ["4242"]
    assert record_of(living).read_text() == RECORDED


def test_a_start_whose_key_fails_its_checks_withdraws_what_a_former_start_left(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    """No key for this start, whatever the reason: the former start's record and agent go
    before the session starts, so its prompt (no key) and its record (none) agree."""
    sup, target, logged = stand_in(configured(files, tmp_path), tools["under"])
    assert started(sup, target, tools) is True
    files["key"].chmod(0o640)  # the operator's file no longer passes
    assert started(sup, target, tools) is False
    assert "push key: none (push_key" in logged[-1] and "group or others" in logged[-1]
    assert tools["record"].read_text() == "" and procs(tools) == {}
    assert not tools["where"].exists() and sup.push_held == {}


def test_an_offer_whose_record_cannot_be_written_nor_emptied_ends_its_agent_and_says_so(
    tools: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    write = AsUser.write

    def fails(self: AsUser, path: Path, text: str) -> Path:
        if path == tools["record"]:
            if text:
                write(self, path, text)  # it landed, and the call failed all the same
            raise OSError(5, "Input/output error")
        return write(self, path, text)

    tools["record"].parent.mkdir()
    monkeypatch.setattr(AsUser, "write", fails)
    with pytest.raises(pushkey.RecordUnknown, match="could not be emptied"):
        offered(tools)
    assert procs(tools) == {} and not tools["where"].exists()  # the agent is ended all the same


def test_a_host_written_in_capitals_gives_a_record_maity_reads(
    files: dict[str, Path], tmp_path: Path
) -> None:
    """Case, end to end: the operator's `known_hosts` and the project's repository URL may
    write the host in any case; the runner's name for it is lower-case on both sides (the key
    lines it hands on, the repository of the push record), and maity's reader, which wants
    the first field of a key line to be exactly its own name for the host, takes the record."""
    placement = {"workspace": {"repository": "https://GitLab.Example.ORG/g/sub/name.git"}}
    repository = adapters.pushed_repository("claude-code", placement)
    assert repository == REPOSITORY
    for port, name in ((22, HOST), (2222, f"[{HOST}]:2222")):
        shown = "GitLab.Example.ORG" if port == 22 else "[GITLAB.example.org]:2222"
        files["known"].write_text(f"{shown} ssh-ed25519 {BLOB} as the operator wrote it\n")
        other = "" if port == 22 else f"port = {port}"
        cfg = parse(keyed(str(files["key"]), str(files["known"]), other, state=str(tmp_path)))
        material = pushkey.push_key_for(cfg, repository)
        assert material is not None and material.host_keys == (f"{name} ssh-ed25519 {BLOB}",)
        text = pushkey.record("/usr/bin/ssh", tmp_path / "agent.sock", material, repository)
        assert gitpush.ssh_record_fields(text.encode(), repository) == (
            "/usr/bin/ssh", str(tmp_path / "agent.sock"), port, material.host_keys,
        )  # fmt: skip


# --- from the disk alone: a runner that was restarted (review round 1 of #2822) ----------------


def restarted(living: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A new run of the runner over the same files, with nothing in memory and a configuration
    that names no `push_key` any more: no placement is offered one."""
    said = "the repository's grant names no push_key"
    monkeypatch.setattr(pushkey, "excluded", lambda ctx: said)
    monkeypatch.setattr(supervisor.Supervisor, "_has_push_keys", lambda self: False)
    logs: list[str] = []
    sup = supervisor.Supervisor(
        stubbed.load(living["room"].parent), living["backend"], stubbed.Reports(),  # type: ignore[arg-type]
        logs.append, {"stub": capabilities.Probe(None, None, None)}, now=living["clock"],
        rand=lambda: 0.5,
    )  # fmt: skip
    return {**living, "sup": sup, "logs": logs}


def at_the_sessions_start(again: dict[str, Any]) -> list[Any]:
    """What is on disk at the moment the session is begun, and whether the run had read the
    target's directories when the start was decided."""
    seen: list[Any] = []
    sup, backend = again["sup"], again["backend"]
    start, claim = backend.start, supervisor.Supervisor._push_claim

    def decided(self: Any, pid: str, target: Any) -> None:
        seen.append(set(self.push_read))
        claim(self, pid, target)

    def begins(*args: Any) -> None:
        seen.append((record_of(again).read_text(), dict(procs(again)), where_of(again).exists()))
        start(*args)

    sup._push_claim = functools.partial(decided, sup)
    backend.start = begins
    return seen


@pytest.mark.parametrize("left", ["record and agent", "record alone"])
def test_a_restarted_runner_without_a_push_key_empties_a_former_runs_record_before_the_session(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch, left: str
) -> None:
    """The first tick of a new run decides a start before it has read what the former run
    left, and the configuration names no key any more. The start reads its placement's record
    from the disk all the same: emptied, and the agent ended, before the session begins. A
    record whose agent's directory is gone (a withdrawal that got only that far) as well."""
    where = begun(living)
    living["backend"].kill(SESSION)  # the session is gone; nothing of this run remembers it
    if left == "record alone":
        assert pushkey.stop(AsUser(), where, where.parent.parent.parent) is True
    assert record_of(living).read_text() == RECORDED
    again = restarted(living, monkeypatch)
    seen = at_the_sessions_start(again)
    again["sup"].update([stub_placement()])
    settle(again["sup"])
    assert seen == [set(), ("", {}, False)]  # decided unread; begun beside nothing
    assert SESSION in again["backend"].live
    assert not any("start failed" in line for line in again["logs"])
    assert not any("push key" in line and "offered" in line for line in again["logs"])
    assert again["sup"].push_held == {}


@pytest.mark.parametrize("ends", ["before the tick reports", "after the tick's look"])
def test_a_restarted_runner_start_and_the_first_ticks_look_in_either_order(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    """The second review's sequence on #2822, step by step: a former run left agent and
    record, the configuration names no key any more, and the first tick launches the start
    before it reports, advertises and only then reads what the former run left. With the whole
    start run between the launch and the report, and with the start held until the tick's
    look is over: the session begins beside an empty record and no agent both times."""
    begun(living)
    living["backend"].kill(SESSION)
    again = restarted(living, monkeypatch)
    sup = again["sup"]
    seen = at_the_sessions_start(again)
    order: list[str] = []
    report, look, key = sup._report, sup._end_push_agents, sup._push_key
    go = threading.Event()

    def reports(*args: Any) -> None:
        if ends == "before the tick reports":
            joined(again)  # the whole start, session and all, before the tick goes on
        order.append(f"report, read {sorted(sup.push_read)}")
        report(*args)

    def looks(*args: Any) -> None:
        look(*args)
        order.append(f"look, read {sorted(sup.push_read)}")
        go.set()

    def keyed_start(*args: Any) -> bool:
        if ends == "after the tick's look":
            assert go.wait(20), "the tick never got to its look"
        order.append("start")
        return bool(key(*args))

    sup._report, sup._end_push_agents, sup._push_key = reports, looks, keyed_start
    sup.update([stub_placement()])
    sup.tick()
    joined(again)
    (target,) = sup.targets
    if ends == "before the tick reports":
        assert order == ["start", "report, read []", f"look, read ['{target}']"]
    else:
        assert order == ["report, read []", f"look, read ['{target}']", "start"]
    assert seen == [set(), ("", {}, False)]  # decided unread; begun beside nothing
    assert SESSION in again["backend"].live and procs(again) == {}
    assert record_of(again).read_text() == ""
    later(again)
    assert sup.push_held == {} and SESSION in again["backend"].live
    assert not any("start failed" in line for line in again["logs"])


def test_no_end_is_under_way_for_a_placement_whose_start_is_in_flight(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every start on a local target is claimed when it is decided, also on a runner without
    any push key and on a target not read yet, so the tick's end never takes a placement
    whose start is under way: it is "starting", which no end claims. (And a start that found
    an end under way all the same would stop: `test_an_end_under_way_and_a_start...`.)"""
    begun(living)
    living["backend"].kill(SESSION)
    again = restarted(living, monkeypatch)
    sup = again["sup"]
    reached, go = held_back(monkeypatch, supervisor.Supervisor, "_start")
    ended: list[Any] = []

    def withdrawn(*args: Any) -> bool:
        ended.append(args)
        return True

    monkeypatch.setattr(pushkey, "withdraw", withdrawn)
    sup.update([stub_placement()])
    sup.tick()  # decides the start; its own look for former agents runs in this very tick
    assert reached.wait(20)
    (target,) = sup.targets.values()
    held = ("plc-0003", target.name)
    assert sup.push_held == {held: None} and target.name in sup.push_read
    for _ in range(3):
        again["clock"].now += 1000.0
        sup.tick()
        assert sup._stop_push_agent("plc-0003", target) is False
    assert ended == [] and sup.push_ending == set() and sup.push_held == {held: None}
    go.set()
    joined(again)


def test_a_restarted_runner_starts_no_session_beside_a_record_it_cannot_read(
    living: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    begun(living)
    living["backend"].kill(SESSION)
    again = restarted(living, monkeypatch)
    seen = at_the_sessions_start(again)
    silent = unanswered(monkeypatch, {"record": record_of(living)})
    again["sup"].update([stub_placement()])
    settle(again["sup"])
    assert seen == [set()] and SESSION not in again["backend"].live  # decided, never begun
    assert any("start failed: RecordUnknown" in line for line in again["logs"])
    assert procs(again) == {}  # the former agent is ended all the same
    silent[0] = False
    later(again)
    assert SESSION in again["backend"].live and seen[-1] == ("", {}, False)
    assert record_of(again).read_text() == "" and again["sup"].push_held == {}


def test_a_restarted_runner_finds_a_record_without_an_agents_directory(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    """The one look of a run for what an earlier one left takes a record file as it takes an
    agent's directory, so a placement that never starts again has its record emptied too."""
    sup, target, _ = stand_in(configured(files, tmp_path), tools["under"])
    assert started(sup, target, tools) is True
    assert pushkey.stop(AsUser(), tools["where"], tools["under"]) is True  # only that far
    assert tools["record"].read_text() == written(tools)
    again, _, logged = stand_in(parse(base(str(tmp_path / "st"))), tools["under"])
    tick_end(again, session())  # a session of it runs: held, and left alone
    assert again.push_held == {HELD: 0} and tools["record"].read_text() == written(tools)
    tick_end(again)
    assert tools["record"].read_text() == "" and again.push_held == {} and logged == []


@pytest.mark.parametrize("what", ["a link", "a directory"])
def test_a_former_runs_record_that_is_no_plain_file_is_found_and_never_taken_for_empty(
    tools: dict[str, Any], tmp_path: Path, what: str
) -> None:
    """What lies at a record's path is taken by its name, whatever it is. A link is replaced
    by an empty record, not followed; a directory cannot be emptied, so the withdrawal is not
    done: said, kept, tried again, and no start of the placement goes on past it."""
    record: Path = tools["record"]
    record.parent.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("not the runner's to change\n")
    if what == "a link":
        record.symlink_to(elsewhere)
    else:
        record.mkdir()
    sup, target, logged = stand_in(parse(base(str(tmp_path / "st"))), tools["under"])
    tick_end(sup, session())
    assert sup.push_held == {HELD: 0}  # found by the one look of the run
    tick_end(sup)
    if what == "a link":
        assert record.is_file() and not record.is_symlink() and record.read_text() == ""
        assert elsewhere.read_text() == "not the runner's to change\n"
        assert sup.push_held == {} and logged == []
        return
    assert "was not ended: the record" in logged[-1] and "could not be emptied" in logged[-1]
    assert sup.push_held == {HELD: 0} and HELD in sup.push_retry
    with pytest.raises(pushkey.RecordUnknown, match="could not be emptied"):
        started(sup, target, tools)


def test_no_bytes_are_no_record_for_the_shared_reader_and_no_key_for_the_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The shared reading rule refuses empty bytes in its own words (it indexed past them
    before); the cli still reads an empty record file as "no key offered", before the rule."""
    with pytest.raises(gitpush.Refused, match="is not one it writes$"):
        gitpush.ssh_record_fields(b"", REPOSITORY)
    monkeypatch.setattr(clonecheck, "runner_record", lambda *args: b"")
    assert gitpush.ssh_record(tmp_path, None, REPOSITORY) is None


# --- the record's bounds, on both sides --------------------------------------------------------


def sized(tools: dict[str, Any], size: int) -> pushkey.KeyMaterial:
    """Key material whose record for the stand-in placement has exactly `size` bytes: two
    host key lines, the second as long as it takes."""
    first = f"{HOST} ssh-rsa {'A' * 8000}"
    fixed = f"v1\n{tools['ssh']}\n{tools['socket']}\n22\n{first}\n{HOST} ssh-rsa \n"
    return pushkey.KeyMaterial(KEY, 22, (first, f"{HOST} ssh-rsa {'A' * (size - len(fixed))}"))


def test_a_record_of_exactly_the_readers_limit_is_written_and_read(tools: dict[str, Any]) -> None:
    material = sized(tools, gitpush.SSH_RECORD_MAX)
    text = pushkey.record(str(tools["ssh"]), tools["socket"], material, REPOSITORY)
    assert len(text.encode()) == gitpush.SSH_RECORD_MAX
    assert gitpush.ssh_record_fields(text.encode(), REPOSITORY)[3] == material.host_keys
    assert pushkey.offer(AsUser(), tools["agent_dir"], tools["under"], material, REPOSITORY)
    assert tools["record"].read_bytes() == text.encode()


def test_a_record_one_byte_over_the_readers_limit_is_refused_before_any_agent(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    """Review round 1 of #2822: host key lines that are each valid can make a record the cli
    does not read as a file. The same limit, on the bytes to be written, before any agent."""
    material = sized(tools, gitpush.SSH_RECORD_MAX + 1)
    said = f"record of {gitpush.SSH_RECORD_MAX + 1} bytes, over the limit of 16384"
    with pytest.raises(pushkey.Unavailable, match=said):
        pushkey.record(str(tools["ssh"]), tools["socket"], material, REPOSITORY)
    with pytest.raises(gitpush.Refused, match="at most 16384 bytes"):  # the reader's own word
        text = "".join(f"{line}\n" for line in ("v1", tools["ssh"], tools["socket"], "22",
                                                *material.host_keys))  # fmt: skip
        gitpush.ssh_record_fields(text.encode(), REPOSITORY)
    with pytest.raises(pushkey.Unavailable, match=said):
        pushkey.offer(AsUser(), tools["agent_dir"], tools["under"], material, REPOSITORY)
    assert calls(tools) == [] and not tools["where"].exists()  # no agent was asked for
    # With what an earlier start left: withdrawn, the record first, and the reason logged.
    assert offered(tools) == FINGERPRINT
    with pytest.raises(pushkey.Unavailable, match=said):
        pushkey.offer(AsUser(), tools["agent_dir"], tools["under"], material, REPOSITORY)
    assert tools["record"].read_text() == "" and procs(tools) == {}
    assert "ssh-agent" not in [c["name"] for c in calls(tools)[3:]]


def test_host_keys_that_make_the_record_too_long_are_an_error_of_check_and_no_key_at_a_start(
    tools: dict[str, Any], files: dict[str, Path], tmp_path: Path
) -> None:
    blob = "A" * 1400
    files["known"].write_text("".join(f"{HOST} ssh-rsa {blob}{i:02d}\n" for i in range(12)))
    cfg = configured(files, tmp_path)
    assert len(pushkey.host_keys(files["known"], HOST, 22)) == 12  # each line is a valid one
    errors = [line for level, line in checked(cfg) if level == "error"]
    (error,) = errors
    assert f"repositories.{REPOSITORY}: push_key: the host keys of {HOST} make a" in error
    assert "push_ssh record of" in error and "over the limit of 16384" in error
    sup, target, logged = stand_in(cfg, tools["under"])
    assert started(sup, target, tools) is False
    assert "push key: none (the host keys of gitlab.example.org make a push_ssh record" in logged[0]
    assert calls(tools) == [] and not tools["record"].exists()


def test_the_writers_bounds_are_the_readers() -> None:
    """One rule on each side, kept the same: what the runner takes from the operator's files
    is what maity's reader takes from the record."""
    assert pushkey.HOST_KEYS_MAX == gitpush.SSH_HOST_KEYS_MAX
    assert pushkey.SSH_PORT == gitpush.SSH_PORT_DEFAULT
    assert pushkey.RECORD_PATH is gitpush.SSH_PATH
    assert pushkey._KEY_TYPE.pattern == gitpush._KEY_TYPE.pattern
    assert pushkey._KEY_BLOB.pattern == gitpush._KEY_BLOB.pattern


@pytest.mark.parametrize(
    ("ssh", "port", "lines", "taken"),
    [
        ("/usr/bin/ssh", 22, 1, True), ("/usr/bin/ssh", 22, 16, True),
        ("/usr/bin/ssh", 65535, 1, True), ("/usr/bin/ssh", 1, 1, True),
        ("/usr/bin/ssh", 22, 17, False), ("/usr/bin/ssh", 22, 0, False),
        ("/usr/bin/ssh", 65536, 1, False), ("/usr/bin/ssh", 0, 1, False),
        ("/opt/my tools/ssh", 22, 1, False), ("/opt/tools+/ssh", 22, 1, False),
        ("/opt/töols/ssh", 22, 1, False), ("ssh", 22, 1, False),
        ("/usr/bin/../bin/ssh", 22, 1, False), ("/usr/bin/ssh\r", 22, 1, False),
    ],
)  # fmt: skip
def test_what_the_reader_would_refuse_the_writer_does_not_hand_out(
    tmp_path: Path, ssh: str, port: int, lines: int, taken: bool
) -> None:
    """Each bound of the record, tried through the writer: a record comes out only where
    maity's reader takes it (the read-back in `pushkey.record`), with one line feed after
    every line and nothing else between them."""
    name = HOST if port == 22 else f"[{HOST}]:{port}"
    keys = tuple(f"{name} ssh-ed25519 {BLOB[:-2]}{i:02d}" for i in range(lines))
    material = pushkey.KeyMaterial(KEY, port, keys)
    socket_path = Path("/srv/state/agents/plc-0003/push/agent.sock")
    if not taken:
        with pytest.raises(pushkey.Unavailable, match="would not be one maity reads"):
            pushkey.record(ssh, socket_path, material, REPOSITORY)
        return
    text = pushkey.record(ssh, socket_path, material, REPOSITORY)
    assert text.endswith("\n") and "\r" not in text and text.count("\n") == 4 + lines
    assert gitpush.ssh_record_fields(text.encode(), REPOSITORY) == (
        ssh, str(socket_path), port, keys,
    )  # fmt: skip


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
        "and Codex placements only so far; other harnesses follow in a later step",
        "push_key: no push key for opencode: a push key is offered to sandboxed Claude Code "
        "and Codex placements only so far; other harnesses follow in a later step",
    ]
    assert not any("can ask the agent to sign" in line for _, line in checked(cfg))
    offered_line = "push_key: offered to Claude Code placements that start with their sandbox"
    codex_line = "push_key: offered to Codex placements that start with their sandbox"
    oks = [line for level, line in checked(cfg) if level == "ok"]
    assert sum(line.startswith(offered_line) for line in oks) == 1
    (codex,) = [line for line in oks if line.startswith(codex_line)]
    assert "hands the push to the runner through a push request" in codex
    assert "a Codex placement that starts without its sandbox gets none" in codex
    # Without a local backend there is no machine to keep that promise on: it is not made.
    remote_only = dataclasses.replace(cfg, local=None)
    for line in (offered_line, codex_line):
        assert not any(text.startswith(line) for _, text in checked(remote_only))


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


def test_the_real_ssh_add_fails_at_once_on_a_key_with_a_passphrase(
    short_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 1 of #2819: the loader has no terminal and no asking program, so a key
    with a passphrase is a load that fails, well inside the call's time limit, and leaves no
    agent. Skipped as the test above. What a terminal would show is not looked at: the test
    has none to give."""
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
    made = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "a throwaway passphrase", "-C",
            "throwaway", "-f", str(key)]  # fmt: skip
    subprocess.run(made, check=True, capture_output=True, timeout=60)  # noqa: S603
    material = pushkey.KeyMaterial(pushkey.read_key(key), 22, (f"{HOST} ssh-ed25519 {BLOB}",))
    began = time.monotonic()
    with pytest.raises(pushkey.Unavailable, match="ssh-add did not load the key \\(exit"):
        pushkey.start(AsUser(), where, short_dir, material)
    assert time.monotonic() - began < pushkey.TIMEOUT / 2
    assert not where.exists()
