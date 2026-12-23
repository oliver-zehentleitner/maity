"""`maity git push` to a repository the runner records as GitLab's: over ssh, with what the
runner's `push_ssh` record names and nothing else.

The pinned git is the real one. The ssh the record names is a stand-in that writes down how it
was started and then serves the remote command from a bare repository on this machine, so a
whole push runs: no network, no real key, no real ssh. One more test hands the same argument
list to the real `ssh -G`, which prints the configuration it parsed and connects nowhere; it
is skipped where no ssh is installed.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from maity import cli, clonecheck, gitpush
from maity import session as session_module

HOST = "gitlab.example"
REPOSITORY = f"{HOST}/g/sub/name"
BRANCH = "agent-g/the-change"
KEY = "AAAAC3NzaC1lZDI1NTE5AAAAIA" + "b" * 42  # the shape of a public host key, no real one
HOST_KEY = f"{HOST} ssh-ed25519 {KEY}"
# What the push must not get from the session.
DROPPED = (
    "SSH_AUTH_SOCK", "GIT_SSH_COMMAND", "GIT_SSH", "GIT_SSH_VARIANT", "GIT_CONFIG_PARAMETERS",
)  # fmt: skip
SEEN = (*DROPPED, "GIT_ALLOW_PROTOCOL", "SSH_ASKPASS", "HOME")
# What git itself may put between maity's options and the host (git-config(1), `ssh.variant`:
# `[-p port] [-4] [-6] [-o option]`).
GITS_OWN = {"-o", "SendEnv=GIT_PROTOCOL", "-p", "2222", "-4", "-6"}
CHECK_AGENT = gitpush.check_agent  # the function itself, where the fixture stands in for it
pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="the stand-in for ssh is a shebang script; placements are POSIX only"
)


def git(*args: str) -> str:
    """The test's own git, without what a test put into the session's environment."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          check=True, capture_output=True, text=True, env=env)  # fmt: skip
    return done.stdout.strip()


def options(agent: Path, hosts_file: str) -> list[str]:
    """ssh's options as `maity git push` passes them, written out: a change of the list is a
    change of this test."""
    listed = [
        "BatchMode=yes", "StrictHostKeyChecking=yes", f"UserKnownHostsFile={hosts_file}",
        "GlobalKnownHostsFile=/dev/null", "UpdateHostKeys=no", "CheckHostIP=no",
        "VerifyHostKeyDNS=no", f"IdentityAgent={agent}", "IdentityFile=none",
        "PKCS11Provider=none", "PreferredAuthentications=publickey",
        "PasswordAuthentication=no", "KbdInteractiveAuthentication=no", "ProxyCommand=none",
        "ProxyJump=none", "ControlMaster=no", "ControlPath=none", "ForwardAgent=no",
        "ForwardX11=no", "ClearAllForwardings=yes", "PermitLocalCommand=no", "RequestTTY=no",
        "ConnectTimeout=20",
    ]  # fmt: skip
    return ["-F", "none", *(word for option in listed for word in ("-o", option))]


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A directory with a short path: a Unix socket's path holds about 100 bytes."""
    made = Path(tempfile.mkdtemp(prefix="s"))
    yield made
    shutil.rmtree(made, ignore_errors=True)


def listening(path: Path) -> socket.socket | None:
    """A listening Unix socket at `path`, or None where this process may open none (a sandbox
    that blocks them)."""
    try:
        made = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError:
        return None
    try:
        made.bind(str(path))
        made.listen(64)
    except OSError:
        made.close()
        return None
    return made


@pytest.fixture
def placed(
    tmp_path: Path, short_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[dict[str, Any]]:
    """A runner's clone of a GitLab repository with a `push` and a `push_ssh` record, the real
    git, a stand-in for ssh that serves a bare repository, and the agent's socket."""
    real = shutil.which("git")
    assert real is not None
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote))
    clone = tmp_path / "ws" / "name" / "agent-3"
    clone.mkdir(parents=True)
    git("init", "-q", "-b", "main", str(clone))
    git("-C", str(clone), "commit", "-q", "--allow-empty", "-m", "base")
    git("-C", str(clone), "push", "-q", str(remote), "main")
    git("-C", str(clone), "switch", "-q", "-c", BRANCH)
    git("-C", str(clone), "commit", "-q", "--allow-empty", "-m", "work")
    git("-C", str(clone), "tag", "v1")
    git("-C", str(clone), "remote", "add", "origin", f"https://{REPOSITORY}.git")
    (clone / ".git" / "maity").mkdir()
    log = tmp_path / "ssh.log"
    ssh = tmp_path / "bin" / "ssh"
    ssh.parent.mkdir()
    ssh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, shlex, sys\n"
        "args = sys.argv[1:]\n"
        "hosts = [a.split('=', 1)[1] for a in args if a.startswith('UserKnownHostsFile=')]\n"
        "held = open(hosts[0]).read() if hosts and os.path.exists(hosts[0]) else None\n"
        "plain = '-F' in args and args[args.index('-F') + 1] == 'none'\n"
        "config = os.path.join(os.environ.get('HOME', ''), '.ssh', 'config')\n"
        "read = (not plain) and os.path.exists(config)\n"
        f"seen = {{k: os.environ.get(k) for k in {list(SEEN)!r}}}\n"
        "entry = {'argv': args, 'env': seen, 'hosts': held, 'read_config': read}\n"
        f"open({str(log)!r}, 'a').write(json.dumps(entry) + '\\n')\n"
        "program, path = shlex.split(args[-1])\n"
        "if path != '/g/sub/name.git':\n"
        "    sys.stderr.write('no such project\\n'); sys.exit(1)\n"
        "env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}\n"
        f"os.execve({real!r}, [{real!r}, program.removeprefix('git-'), {str(remote)!r}], env)\n"
    )
    ssh.chmod(0o755)
    agent = short_dir / "agent.sock"
    held = listening(agent)
    if held is None:
        # No Unix socket may be opened here: the look at the agent is tested on its own
        # (below), and these tests run the rest of the push without it.
        agent.write_text("")
        monkeypatch.setattr(gitpush, "check_agent", lambda agent: None)
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    private = tmp_path.resolve() / "st" / "agents" / "plc-0003" / "git"
    private.parent.parent.parent.mkdir()
    for step in (private.parent.parent, private.parent, private):
        step.mkdir(mode=0o700)
        step.chmod(0o700)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    (private / clonecheck.GIT_PATH.name).write_text(f"{real}\n")
    (private / gitpush.PUSH).write_text(f"gitlab\n{REPOSITORY}\n/usr/bin\n")
    record = private / gitpush.PUSH_SSH
    record.write_text(f"v1\n{ssh}\n{agent}\n22\n{HOST_KEY}\n")
    monkeypatch.chdir(clone)
    yield {"clone": clone, "remote": remote, "log": log, "ssh": ssh, "agent": agent,
           "record": record, "private": private, "socket": held}  # fmt: skip
    if held is not None:
        held.close()


def calls(placed: dict[str, Any]) -> list[dict[str, Any]]:
    log: Path = placed["log"]
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def remote_refs(placed: dict[str, Any]) -> dict[str, str]:
    listed = git("-C", str(placed["remote"]), "for-each-ref", "--format=%(refname) %(objectname)")
    return dict(line.split(" ") for line in listed.splitlines())


def head_of(placed: dict[str, Any], ref: str) -> str:
    return git("-C", str(placed["clone"]), "rev-parse", ref)


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    code: int | str | None
    try:
        code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    assert code in (session_module.EXIT_USAGE, session_module.EXIT_REFUSED), code
    return capsys.readouterr().err


@pytest.mark.parametrize("words", [[], ["origin", BRANCH]])
def test_a_branch_is_pushed_over_ssh_with_the_fixed_argument_list(
    placed: dict[str, Any],
    words: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in DROPPED:
        monkeypatch.setenv(name, "set-by-the-session")
    assert cli.main(["git", "push", *words]) == 0
    assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out
    # The branch arrived, at the clone's commit, and nothing else did: no tag.
    main = head_of(placed, "main")
    assert remote_refs(placed) == {
        "refs/heads/main": main,
        f"refs/heads/{BRANCH}": head_of(placed, BRANCH),
    }
    asked, pushed = calls(placed)  # the default branch read, then the push
    for call, service in ((asked, "git-upload-pack"), (pushed, "git-receive-pack")):
        argv = call["argv"]
        (hosts_file,) = [a.split("=", 1)[1] for a in argv if a.startswith("UserKnownHostsFile=")]
        fixed = options(placed["agent"], hosts_file)
        assert argv[: len(fixed)] == fixed
        assert argv[-2:] == [f"git@{HOST}", f"{service} '/g/sub/name.git'"]
        assert set(argv[len(fixed) : -2]) <= GITS_OWN and "-p" not in argv
        # The host keys ssh was pointed at: the record's lines, in the runner's directory for
        # the agent, gone after the run.
        assert call["hosts"] == f"{HOST_KEY}\n"
        assert Path(hosts_file).parent == placed["private"] and not Path(hosts_file).exists()
        assert call["env"]["GIT_ALLOW_PROTOCOL"] == "ssh"
        assert {name: call["env"][name] for name in DROPPED} == dict.fromkeys(DROPPED)
        assert call["env"]["SSH_ASKPASS"] == ""


def test_another_port_goes_into_the_url_and_the_host_keys_name_it(placed: dict[str, Any]) -> None:
    placed["record"].write_text(
        f"v1\n{placed['ssh']}\n{placed['agent']}\n2222\n[{HOST}]:2222 ssh-ed25519 {KEY}\n"
    )
    assert cli.main(["git", "push"]) == 0
    for call in calls(placed):
        argv = call["argv"]
        assert argv[argv.index("-p") + 1] == "2222" and argv[-2] == f"git@{HOST}"
        assert call["hosts"] == f"[{HOST}]:2222 ssh-ed25519 {KEY}\n"
    assert gitpush.ssh_url_of(REPOSITORY, 2222) == f"ssh://git@{HOST}:2222/g/sub/name.git"
    assert gitpush.ssh_url_of(REPOSITORY, 22) == f"ssh://git@{HOST}/g/sub/name.git"


def test_the_sessions_ssh_configuration_is_not_read(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HOME whose `~/.ssh/config` names a proxy command and another key: ssh is started
    with `-F none` (the stand-in would say it read the file otherwise) and with the record's
    host keys, not HOME's `known_hosts`."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "config").write_text(
        f"Host *\n  ProxyCommand touch {tmp_path}/proxied\n  IdentityFile ~/.ssh/other\n"
    )
    (home / ".ssh" / "known_hosts").write_text(f"{HOST} ssh-ed25519 {KEY[:-1]}c\n")
    monkeypatch.setenv("HOME", str(home))
    assert cli.main(["git", "push"]) == 0
    seen = calls(placed)
    assert len(seen) == 2
    for call in seen:
        assert call["env"]["HOME"] == str(home)  # HOME reaches ssh; its files are not asked for
        assert call["read_config"] is False
        assert call["hosts"] == f"{HOST_KEY}\n"
        assert not any(".ssh" in word for word in call["argv"])
    assert not (tmp_path / "proxied").exists()


def test_the_default_branch_is_refused_over_ssh_too(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    git("-C", str(placed["clone"]), "commit", "-q", "--allow-empty", "-m", "more")
    git("-C", str(placed["clone"]), "branch", "-f", "main", BRANCH)
    before = remote_refs(placed)
    err = refused(["git", "push", "origin", "main"], capsys)
    assert "default branch" in err and "merge request" in err
    assert remote_refs(placed) == before
    (asked,) = calls(placed)  # read, never pushed
    assert asked["argv"][-1].startswith("git-upload-pack ")


@pytest.mark.parametrize(
    "words",
    [
        ["upstream", BRANCH], [f"ssh://git@{HOST}/g/sub/name.git"], [f"git@{HOST}:g/sub/name.git"],
        [f"https://{REPOSITORY}.git"], [f"{BRANCH}:main"], [f"+{BRANCH}"], [":main"],
        ["refs/tags/v1"], ["refs/heads/main"], ["v*"], ["--tags"], ["--force"],
        ["--delete", BRANCH], ["--force-with-lease", "main"],
    ],
)  # fmt: skip
def test_what_the_push_refuses_on_github_it_refuses_on_gitlab_before_ssh_runs(
    placed: dict[str, Any], words: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    before = remote_refs(placed)
    refused(["git", "push", *words], capsys)
    assert calls(placed) == [] and remote_refs(placed) == before


def test_a_lease_on_the_remote_head_is_the_only_force(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["git", "push"]) == 0
    first = head_of(placed, BRANCH)
    git("-C", str(placed["clone"]), "commit", "-q", "--amend", "--allow-empty", "-m", "again")
    second = head_of(placed, BRANCH)
    assert cli.main(["git", "push"]) != 0  # no fast-forward, no force
    assert remote_refs(placed)[f"refs/heads/{BRANCH}"] == first
    stale = head_of(placed, "main")
    assert cli.main(["git", "push", "--force-with-lease", stale]) != 0
    assert remote_refs(placed)[f"refs/heads/{BRANCH}"] == first
    capsys.readouterr()
    assert cli.main(["git", "push", "--force-with-lease", first]) == 0
    assert remote_refs(placed)[f"refs/heads/{BRANCH}"] == second


def test_an_origin_of_another_repository_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    git("-C", str(placed["clone"]), "remote", "set-url", "origin", f"git@{HOST}:g/sub/other.git")
    assert "is not its repository" in refused(["git", "push"], capsys)
    git("-C", str(placed["clone"]), "remote", "set-url", "origin", f"git@{HOST}:g/sub/name.git")
    assert cli.main(["git", "push"]) == 0  # the same repository in ssh's spelling
    assert len(calls(placed)) == 2


@pytest.mark.parametrize("content", [None, ""])
def test_without_a_push_ssh_record_a_gitlab_repository_is_refused_in_words(
    placed: dict[str, Any], content: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    """A runner that writes no such record (every runner before this one's next step), or one
    that offers this placement no key."""
    if content is None:
        placed["record"].unlink()
    else:
        placed["record"].write_text(content)
    before = remote_refs(placed)
    err = refused(["git", "push"], capsys)
    assert f"the runner offers no push key for this clone's repository ({REPOSITORY}" in err
    assert "push_ssh" in err
    assert calls(placed) == [] and remote_refs(placed) == before


def record_of(placed: dict[str, Any], **changed: str) -> str:
    lines = {"form": "v1", "ssh": str(placed["ssh"]), "agent": str(placed["agent"]),
             "port": "22", "keys": HOST_KEY} | changed  # fmt: skip
    return "".join(f"{lines[name]}\n" for name in ("form", "ssh", "agent", "port", "keys"))


@pytest.mark.parametrize(
    "changed",
    [
        {"form": "1"}, {"form": "V1"}, {"form": "v1 "}, {"form": "ssh"},
        {"ssh": "ssh"}, {"ssh": "bin/ssh"}, {"ssh": "/usr/bin/ssh -v"},
        {"ssh": "/usr/bin/../bin/ssh"}, {"ssh": "/usr/bin/ssh;x"}, {"ssh": "~/bin/ssh"},
        {"agent": "agent.sock"}, {"agent": "/run/a b.sock"}, {"agent": "/run/%d/a.sock"},
        {"agent": "/run/${HOME}/a.sock"}, {"agent": "none"}, {"agent": "SSH_AUTH_SOCK"},
        {"agent": "/run/./a.sock"}, {"agent": "/run/a.sock/"},
        {"port": "0"}, {"port": "022"}, {"port": "65536"}, {"port": "22 "}, {"port": "ssh"},
        {"port": "-1"}, {"port": ""},
        {"keys": ""}, {"keys": f"other.example ssh-ed25519 {KEY}"},
        {"keys": f"{HOST},other.example ssh-ed25519 {KEY}"}, {"keys": f"* ssh-ed25519 {KEY}"},
        {"keys": f"@cert-authority {HOST} ssh-ed25519 {KEY}"},
        {"keys": f"[{HOST}]:22 ssh-ed25519 {KEY}"}, {"keys": f"[{HOST}]:2222 ssh-ed25519 {KEY}"},
        {"keys": f"{HOST} ssh-ed25519 {KEY} a comment"}, {"keys": f"{HOST}  ssh-ed25519 {KEY}"},
        {"keys": f"{HOST} ssh-ed25519"}, {"keys": f"{HOST} ssh-ed25519 not/base64!"},
        {"keys": f"|1|abc=|def= ssh-ed25519 {KEY}"},
        {"keys": "-----BEGIN OPENSSH PRIVATE KEY-----"},
        {"keys": f"{HOST_KEY}\n-----BEGIN OPENSSH PRIVATE KEY-----"},
        {"keys": f"{HOST_KEY}\n"},  # an empty line
        {"keys": "\n".join([HOST_KEY] * 17)},  # more keys than a record holds
    ],
)  # fmt: skip
def test_a_push_ssh_record_the_runner_does_not_write_is_refused(
    placed: dict[str, Any], changed: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(record_of(placed, **changed))
    err = refused(["git", "push"], capsys)
    assert "the runner's record push_ssh is not one it writes" in err
    assert calls(placed) == []


@pytest.mark.parametrize(
    "content",
    [
        b"v1\r\n/usr/bin/ssh\r\n/run/a.sock\r\n22\r\n" + HOST_KEY.encode() + b"\r\n",
        b"v1\n/usr/bin/ssh\n/run/a.sock\n22\n" + HOST_KEY.encode(),  # no line end
        b"v1\n/usr/bin/ssh\n/run/a\0.sock\n22\n" + HOST_KEY.encode() + b"\n",
        b"v1\n/usr/bin/ssh\n/run/a.sock\n22\n" + HOST_KEY.encode() + b"\t\n",
        b"v1\n/usr/bin/ssh\n/run/\xc3\xa4.sock\n22\n" + HOST_KEY.encode() + b"\n",
        b"\n",
        b"v1\n",
        pytest.param(b"v1\n" + b"x" * gitpush.SSH_RECORD_MAX, id="over-the-limit"),
    ],
)
def test_a_push_ssh_record_with_other_bytes_or_too_long_is_refused(
    placed: dict[str, Any], content: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_bytes(content)
    err = refused(["git", "push"], capsys)
    assert "the runner's record push_ssh is not one it writes" in err
    assert calls(placed) == []


def test_a_later_form_of_the_record_is_refused_by_its_name(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(record_of(placed, form="v2"))
    err = refused(["git", "push"], capsys)
    assert "has the form v2, which this maity does not know" in err and "update maity" in err
    assert calls(placed) == []


def test_the_record_holds_the_most_keys_it_may(placed: dict[str, Any]) -> None:
    placed["record"].write_text(record_of(placed, keys="\n".join([HOST_KEY] * 16)))
    assert cli.main(["git", "push"]) == 0
    assert calls(placed)[0]["hosts"] == f"{HOST_KEY}\n" * 16


def test_an_ssh_that_is_no_program_or_lies_in_the_clone_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    placed["record"].write_text(record_of(placed, ssh=str(placed["ssh"].parent / "missing")))
    assert "is not a program here" in refused(["git", "push"], capsys)
    placed["ssh"].chmod(0o644)
    placed["record"].write_text(record_of(placed))
    assert "is not a program here" in refused(["git", "push"], capsys)
    placed["ssh"].chmod(0o755)
    inside = placed["clone"] / "ssh"
    shutil.copy(placed["ssh"], inside)
    placed["record"].write_text(record_of(placed, ssh=str(inside)))
    assert "which this session can write" in refused(["git", "push"], capsys)
    link = placed["ssh"].parent / "linked"
    link.symlink_to(inside)
    placed["record"].write_text(record_of(placed, ssh=str(link)))
    assert "which this session can write" in refused(["git", "push"], capsys)
    assert calls(placed) == []


def test_a_github_record_keeps_its_route_whatever_push_ssh_holds(placed: dict[str, Any]) -> None:
    """Two lines are GitHub's: gh's login, as before, also beside a `push_ssh` record."""
    gh = placed["ssh"].parent / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    (placed["private"] / gitpush.PUSH).write_text(f"github.com/o/n\n{gh.parent}\n")
    assert gitpush.route(placed["clone"]) == ("github.com/o/n", str(gh))
    assert gitpush.granted(placed["clone"]) == ("github.com/o/n", str(gh))
    (placed["private"] / gitpush.PUSH).write_text(f"gitlab\n{REPOSITORY}\n/usr/bin\n")
    repository, how = gitpush.route(placed["clone"])
    assert repository == REPOSITORY and isinstance(how, gitpush.Ssh)
    assert how == gitpush.Ssh(str(placed["ssh"]), str(placed["agent"]), 22, (HOST_KEY,))
    with pytest.raises(gitpush.Refused, match="works on GitHub only"):
        gitpush.granted(placed["clone"])  # the gh route's reader still refuses GitLab


def test_a_gitlab_record_whose_repository_is_none_is_refused(
    placed: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (placed["private"] / gitpush.PUSH).write_text(f"gitlab\n{HOST}:2222/g/n\n/usr/bin\n")
    assert "the runner's record push is not one it writes" in refused(["git", "push"], capsys)
    assert calls(placed) == []


def test_under_codex_and_on_windows_the_ssh_route_does_not_run(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Records in the clone (Codex) are the session's to write: no push through maity there,
    whatever the forge. And no ssh route where placements do not run."""
    with monkeypatch.context() as patched:
        patched.setattr(sys, "platform", "win32")
        with pytest.raises(gitpush.Refused, match="over ssh on POSIX systems only"):
            gitpush.ssh_record(placed["clone"], None, REPOSITORY)
        with pytest.raises(gitpush.Refused, match="over ssh on POSIX systems only"):
            CHECK_AGENT(str(placed["agent"]))
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    assert "not under Codex" in refused(["git", "push"], capsys)
    assert calls(placed) == []


# --- the look at the agent's socket ---------------------------------------------------------


def test_a_missing_agent_socket_is_said_in_words_before_ssh_runs(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The real look, also where the fixture had to stand in for it.
    monkeypatch.setattr(gitpush, "check_agent", CHECK_AGENT)
    gone = placed["agent"].parent / "gone.sock"
    placed["record"].write_text(record_of(placed, agent=str(gone)))
    err = refused(["git", "push"], capsys)
    assert f"the push key's agent socket ({gone}) is not there" in err
    assert "restart the placement" in err
    plain = placed["agent"].parent / "plain"
    plain.write_text("")
    placed["record"].write_text(record_of(placed, agent=str(plain)))
    assert f"({plain}) is not a socket" in refused(["git", "push"], capsys)
    assert calls(placed) == []


def test_a_socket_that_may_not_be_opened_here_is_said_in_words(
    short_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A maity inside a sandbox that blocks Unix sockets: the system refuses the socket
    itself. Said as that, not as ssh's "Permission denied (publickey)"."""
    path = short_dir / "agent.sock"
    path.write_text("")
    monkeypatch.setattr(stat, "S_ISSOCK", lambda mode: True)

    def blocked(*args: object) -> socket.socket:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(socket, "socket", blocked)
    with pytest.raises(gitpush.Refused) as exc:
        gitpush.check_agent(str(path))
    assert f"({path}) cannot be reached from where this maity runs (EPERM)" in str(exc.value)
    assert "Unix sockets are blocked here" in str(exc.value)


def test_a_listening_agent_passes_and_one_that_ended_is_said_in_words(short_dir: Path) -> None:
    path = short_dir / "agent.sock"
    held = listening(path)
    if held is None:
        pytest.skip("this process may open no Unix socket (a sandbox that blocks them)")
    try:
        gitpush.check_agent(str(path))
    finally:
        held.close()
    with pytest.raises(gitpush.Refused) as exc:  # the socket's file stays, nobody listens
        gitpush.check_agent(str(path))
    assert "cannot be reached from where this maity runs (ECONNREFUSED)" in str(exc.value)
    assert "the runner's agent has ended" in str(exc.value)


# --- the same argument list, read by the real ssh --------------------------------------------


def test_the_real_ssh_takes_every_option_and_reads_them_as_meant(tmp_path: Path) -> None:
    """`ssh -G` prints the configuration it would use and exits; it connects nowhere and
    reads no key. Every option of the list is one this ssh knows, and it reads them as
    `ssh_command` means them."""
    real = shutil.which("ssh")
    if real is None:
        pytest.skip("no ssh is installed here")
    hosts_file = tmp_path / "known-hosts"
    hosts_file.write_text(f"{HOST_KEY}\n")
    how = gitpush.Ssh(real, str(tmp_path / "agent.sock"), 22, (HOST_KEY,))
    argv = [*gitpush.ssh_command(how, str(hosts_file)), "-G", f"git@{HOST}"]
    env = {"PATH": os.defpath, "HOME": str(tmp_path), "SSH_AUTH_SOCK": str(tmp_path / "other")}
    done = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=30, check=False)  # fmt: skip
    assert done.returncode == 0, done.stderr
    read = dict(line.split(" ", 1) for line in done.stdout.splitlines() if " " in line)
    expected = {
        "user": "git", "hostname": HOST, "port": "22", "batchmode": "yes",
        "stricthostkeychecking": "true", "userknownhostsfile": str(hosts_file),
        "globalknownhostsfile": "/dev/null", "updatehostkeys": "false", "checkhostip": "no",
        "verifyhostkeydns": "false", "identityagent": str(tmp_path / "agent.sock"),
        "preferredauthentications": "publickey", "passwordauthentication": "no",
        "kbdinteractiveauthentication": "no", "controlmaster": "false", "forwardagent": "no",
        "forwardx11": "no", "clearallforwardings": "yes", "permitlocalcommand": "no",
        "requesttty": "false", "connecttimeout": "20",
    }  # fmt: skip
    assert {name: read.get(name) for name in expected} == expected
    for absent in ("identityfile", "proxycommand", "proxyjump", "controlpath", "pkcs11provider",
                   "localcommand", "certificatefile"):  # fmt: skip
        assert read.get(absent) in (None, "none"), (absent, read.get(absent))


# --- under Codex: the two records from the directory the runner names ------------------------

# Word for word what `maity git push` said under Codex before there was such a directory.
NOT_UNDER_CODEX = (
    "maity git push runs only where the runner keeps its records outside the clone (not under"
    " Codex); push with git itself there"
)


def codex(placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, named: bool = True) -> Path:
    """The fixture's placement as a Codex one: maity's own records in the clone's `.git/maity`
    (the git it starts), and, with `named`, the runner's directory with the two push records
    in PUSH_RECORDS_ENV. The clone's `.git/maity`."""
    own: Path = placed["clone"] / ".git" / "maity"
    shutil.copy(placed["private"] / clonecheck.GIT_PATH.name, own / clonecheck.GIT_PATH.name)
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    if named:
        monkeypatch.setenv(clonecheck.PUSH_RECORDS_ENV, str(placed["private"]))
    return own


def test_under_codex_the_branch_is_pushed_with_the_records_of_the_named_directory(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    own = codex(placed, monkeypatch)
    # Records in the clone, which the session writes, are not read: these name no program.
    (own / gitpush.PUSH).write_text(f"gitlab\n{HOST}/g/sub/other\n/usr/bin\n")
    (own / gitpush.PUSH_SSH).write_text(record_of(placed, ssh="/nowhere/ssh"))
    for name in DROPPED:
        monkeypatch.setenv(name, "set-by-the-session")
    assert cli.main(["git", "push"]) == 0
    assert f"pushed {BRANCH} to {REPOSITORY}" in capsys.readouterr().out
    assert remote_refs(placed) == {
        "refs/heads/main": head_of(placed, "main"),
        f"refs/heads/{BRANCH}": head_of(placed, BRANCH),
    }
    asked, pushed = calls(placed)
    for call, service in ((asked, "git-upload-pack"), (pushed, "git-receive-pack")):
        argv = call["argv"]
        (hosts_file,) = [a.split("=", 1)[1] for a in argv if a.startswith("UserKnownHostsFile=")]
        fixed = options(placed["agent"], hosts_file)
        assert argv[: len(fixed)] == fixed
        assert argv[-2:] == [f"git@{HOST}", f"{service} '/g/sub/name.git'"]
        assert set(argv[len(fixed) : -2]) <= GITS_OWN and "-p" not in argv
        # The host keys' file of the run: in the clone's `.git/maity`, gone afterwards; the
        # runner's directory is only read.
        assert call["hosts"] == f"{HOST_KEY}\n"
        assert Path(hosts_file).parent == own and not Path(hosts_file).exists()
        assert call["env"]["GIT_ALLOW_PROTOCOL"] == "ssh"
        assert {name: call["env"][name] for name in DROPPED} == dict.fromkeys(DROPPED)
    assert sorted(p.name for p in placed["private"].iterdir()) == ["git", "push", "push_ssh"]


def test_under_codex_without_the_variable_the_refusal_is_the_one_of_before(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codex(placed, monkeypatch, named=False)
    for value in (None, ""):
        if value is not None:
            monkeypatch.setenv(clonecheck.PUSH_RECORDS_ENV, value)
        with pytest.raises(gitpush.Refused) as exc:
            gitpush.route(placed["clone"])
        assert str(exc.value) == NOT_UNDER_CODEX
        assert NOT_UNDER_CODEX in refused(["git", "push"], capsys)
    with pytest.raises(gitpush.Refused) as exc:  # the gh route's reader, variable or not
        gitpush.granted(placed["clone"])
    assert str(exc.value) == NOT_UNDER_CODEX
    assert calls(placed) == []


def test_under_codex_a_github_record_is_pushed_by_git_itself_variable_or_not(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No gh route under Codex and no ssh route for a GitHub repository, whatever lies there."""
    codex(placed, monkeypatch)
    ran = placed["ssh"].parent / "gh-ran"
    gh = placed["ssh"].parent / "gh"
    gh.write_text(f"#!/bin/sh\ntouch {ran}\nexit 1\n")
    gh.chmod(0o755)
    (placed["private"] / gitpush.PUSH).write_text(f"github.com/o/n\n{gh.parent}\n")
    with pytest.raises(gitpush.Refused) as exc:
        gitpush.route(placed["clone"])
    assert str(exc.value) == NOT_UNDER_CODEX
    assert NOT_UNDER_CODEX in refused(["git", "push"], capsys)
    with pytest.raises(gitpush.Refused) as exc:
        gitpush.granted(placed["clone"])
    assert str(exc.value) == NOT_UNDER_CODEX
    assert calls(placed) == [] and not ran.exists()


@pytest.mark.parametrize(
    ("value", "said"),
    [
        ("st/agents/plc-0003/git", "names no directory of the runner's for this placement"),
        ("{private}/", "names no directory of the runner's for this placement"),
        ("{private}/../git", "names no directory of the runner's for this placement"),
        ("{base}/my files/agents/plc-0003/git", "names no directory of the runner's"),
        ("{base}/$HOME/agents/plc-0003/git", "names no directory of the runner's"),
        ("{base}/st/agents/plc-0004/git", "names no directory of the runner's"),
        ("{base}/st/agents/plc-0003/push", "names no directory of the runner's"),
        ("{base}/st/plc-0003/git", "names no directory of the runner's"),
        ("{clone}/.git/maity", "names no directory of the runner's"),
        ("clone", "names no directory of the runner's"),
        ("{base}/gone/agents/plc-0003/git", "cannot be read"),
        ("{base}/linked/agents/plc-0003/git", "is reached through a link"),
        ("{clone}/agents/plc-0003/git", "which this session can write"),
        ("{base}/scratch/agents/plc-0003/git", "which this session can write"),
        ("{base}/open/agents/plc-0003/git", "is writable by group or others"),
    ],
)
def test_under_codex_a_variable_that_names_no_directory_of_the_runners_is_refused(
    placed: dict[str, Any], tmp_path: Path, value: str, said: str,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    own = codex(placed, monkeypatch)
    base = tmp_path.resolve()
    (base / "linked").symlink_to(base / "st")
    (own / clonecheck.SCRATCH_RECORD).write_text(f"{base / 'scratch'}\n")
    for inside in (placed["clone"], base / "scratch", base / "open"):
        made = inside / "agents" / "plc-0003" / "git"
        made.mkdir(parents=True)
        for step in (made.parent.parent, made.parent, made):
            step.chmod(0o700)
        for record in (gitpush.PUSH, gitpush.PUSH_SSH):
            shutil.copy(placed["private"] / record, made / record)
    (base / "open" / "agents").chmod(0o770)
    named = value.format(private=placed["private"], base=base, clone=placed["clone"].resolve())
    monkeypatch.setenv(clonecheck.PUSH_RECORDS_ENV, named)
    err = refused(["git", "push"], capsys)
    assert said in err and clonecheck.PUSH_RECORDS_ENV in err
    assert calls(placed) == []


def test_under_codex_a_directory_that_cannot_be_looked_at_refuses_with_the_check(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Inside a sandbox that hides the directories above the named one, the look at them
    fails: the push is refused with that check's sentence, never taken without it."""
    codex(placed, monkeypatch)
    real, hidden = os.lstat, str(placed["private"].parent.parent)

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path) == hidden:
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    err = refused(["git", "push"], capsys)
    assert f"the runner's directory {hidden} cannot be read" in err
    assert f"{clonecheck.PUSH_RECORDS_ENV} is taken only where this can be seen" in err
    assert calls(placed) == []


@pytest.mark.parametrize(
    ("kept", "said"),
    [
        ((), "the runner recorded no repository to push to for this placement in"),
        (("push_ssh",), "the runner recorded no repository to push to for this placement in"),
        (("push",), "the runner offers no push key for this clone's repository"),
    ],
)
def test_under_codex_a_directory_without_both_records_is_refused_in_words(
    placed: dict[str, Any], kept: tuple[str, ...], said: str,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    codex(placed, monkeypatch)
    for record in (gitpush.PUSH, gitpush.PUSH_SSH):
        if record not in kept:
            (placed["private"] / record).unlink()
    assert said in refused(["git", "push"], capsys)
    for record in kept:  # an empty record reads as none
        (placed["private"] / record).write_text("")
    assert "push" in refused(["git", "push"], capsys)
    assert calls(placed) == []


def test_under_codex_the_default_branch_a_tag_and_a_refspec_are_refused_as_everywhere(
    placed: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codex(placed, monkeypatch)
    before = remote_refs(placed)
    for words in (["refs/tags/v1"], ["v1:v1"], [f"{BRANCH}:main"], [f"+{BRANCH}"], ["--tags"]):
        refused(["git", "push", *words], capsys)
        assert calls(placed) == []
    git("-C", str(placed["clone"]), "branch", "-f", "main", BRANCH)
    err = refused(["git", "push", "origin", "main"], capsys)
    assert "default branch" in err and "merge request" in err
    (asked,) = calls(placed)  # read, never pushed
    assert asked["argv"][-1].startswith("git-upload-pack ")
    assert remote_refs(placed) == before


def test_outside_codex_the_variable_is_not_read(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the runner keeps its records outside the clone (Claude Code), they are read from
    its directory for the agent as before, whatever the variable names."""
    other = tmp_path.resolve() / "other" / "agents" / "plc-0003" / "git"
    other.mkdir(parents=True)
    (other / gitpush.PUSH).write_text(f"gitlab\n{HOST}/g/sub/other\n/usr/bin\n")
    (other / gitpush.PUSH_SSH).write_text(record_of(placed, ssh="/nowhere/ssh"))
    for value in (str(other), "not a path", ""):
        monkeypatch.setenv(clonecheck.PUSH_RECORDS_ENV, value)
        repository, how = gitpush.route(placed["clone"])
        assert repository == REPOSITORY
        assert how == gitpush.Ssh(str(placed["ssh"]), str(placed["agent"]), 22, (HOST_KEY,))
    assert cli.main(["git", "push"]) == 0
    assert len(calls(placed)) == 2
