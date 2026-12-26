"""`maity git push`: a placed agent's branch to its project's repository, nothing else.

Like `maity gh` (ghpr), this runs outside the harness's sandbox like every `maity` call and
takes one fixed shape: a branch of the clone to the same name on the repository the runner
recorded at the placement's start, never one the command line, the clone's configuration or
the environment names. git is maity's own under the runner (`clonecheck.placement_git`): its
pinned program, configuration and environment, https only, no redirect, no hook. The login
is gh's (`gh auth git-credential`), the gh the runner's PATH holds (`ghpr.find_gh`): gh's
login only, no other credential helper.

A repository the runner records as GitLab's has no gh login. Its push goes over ssh, and only
where the runner also wrote a `push_ssh` record (PUSH_SSH): the ssh program, the socket of an
ssh agent that holds the repository's push key, the port and the host's keys. maity reads
nothing else about the key, so whoever fills the agent (a key file of the runner's today) can
change without a change here. ssh gets a fixed argument list (`ssh_command`): no configuration
file, no identity file, no other agent, the record's host keys only, no forwarding, no prompt.

Codex's `maity` runs inside its sandbox, which has no network and no way to the ssh agent's
socket, and its records lie in the clone. There `maity git push` pushes nothing itself: where
the runner marks that it serves push requests for the placement (PUSH_REQUESTS), it makes
the same local checks, writes the branch into a push request in the clone's `.git/maity`
(REQUEST) and waits for the runner's answer (ANSWER), which the runner writes after it ran
this very command outside the sandbox, from its own records. Without that mark it refuses
as it always did.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import os
import re
import secrets
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from maity import clonecheck, fdwalk, ghpr, gitfacts, inclone, proc, repourl, textsafe
from maity.redact import without_userinfo

# What the runner writes for a Claude Code placement with a repository: the repository
# (`host/<path>`, `plain_repository`) and the runner's PATH, where gh is looked up at each
# call, one per line (adapters.push_record). Empty or missing: no push through maity here. A
# record of the runner's, in its directory for the agent (`clonecheck.runner_record`), never in
# the clone.
PUSH = "push"
RECORD_MAX = ghpr.RECORD_MAX
REMOTE = "origin"  # the one remote name taken; it stands for the recorded repository
TIMEOUT = 600.0  # seconds for the push itself; a large first push takes a while
ALLOWED = (
    "maity git push [origin] [<branch>] [--force-with-lease <sha>]: the branch (the current"
    " one if left out) to the same name on this clone's repository, as the runner recorded it;"
    " never a URL, another remote, `src:dst`, `+`, a delete, a tag or the default branch; the"
    " only force is --force-with-lease with the full sha of the remote head you read"
)


# What the runner writes beside PUSH where it offers a push key for a GitLab repository
# (cli/context/runner.md, docs/runners.md "GitLab repositories"); empty or missing: none here.
# ASCII, every line ended by one LF, no other control character:
#   line 1   the form, exactly SSH_FORM
#   line 2   the ssh program, an absolute path (SSH_PATH)
#   line 3   the ssh agent's socket, an absolute path (SSH_PATH)
#   line 4   the port of the host's ssh, 1 to 65535 without a leading zero
#   line 5…  the host's keys, 1 to SSH_HOST_KEYS_MAX lines as a known_hosts file holds them,
#            `<host> <key type> <base64 key>` with single spaces and nothing after: `<host>` is
#            the PUSH record's host, or `[<host>]:<port>` for a port other than 22
# It names no key and holds none: no line of a private key fits any of these lines. A later
# form gets another first line, which this maity refuses by name.
PUSH_SSH = "push_ssh"
SSH_FORM = "v1"
SSH_RECORD_MAX = 16 * 1024
SSH_HOST_KEYS_MAX = 16
SSH_PORT_DEFAULT = 22
# A path of the record as it goes into ssh's options: ssh expands `%`, `~` and `${…}` in a
# file option and splits a list of files at spaces (ssh_config(5), TOKENS and ENVIRONMENT
# VARIABLES), and git hands the whole command to a shell. So only these characters, an
# allowlist, and no `.` or `..` segment.
SSH_PATH = re.compile(r"(?:/[A-Za-z0-9._-]+)+")
_SSH_FORM_ANY = re.compile(r"v[1-9][0-9]{0,3}")
_SSH_PORT = re.compile(r"[1-9][0-9]{0,4}")
_KEY_TYPE = re.compile(r"[a-z0-9][a-z0-9@.-]{0,63}")
_KEY_BLOB = re.compile(r"[A-Za-z0-9+/]{16,8192}={0,2}")
SSH_USER = "git"  # the one account a forge's ssh takes git for; the key says who pushes
SSH_CONNECT_TIMEOUT = 20  # seconds; below proc.TIMEOUT, so ssh says why before git is ended
AGENT_TIMEOUT = 5.0  # seconds for the look at the agent's socket before git starts

# The push request of a Codex placement (cli/context/runner.md, docs/runners.md "The push
# request of a Codex placement"). All three files lie in the clone's `.git/maity`, which the
# session can write: none of them is trusted for what is pushed where. The runner pushes from
# its own records, outside the sandbox, by running this command there; the request only names
# the branch, which the runner's run checks again as any `maity git push` does.
#
# PUSH_REQUESTS, the runner's mark that it serves the channel for this placement: empty or
# missing, it does not, and `maity git push` refuses as before (NOT_HERE). Else exactly the
# line `v1` and a LF; a later form is refused by its name.
PUSH_REQUESTS = "push_requests"
# The request, written by this maity to a file of the request's own, `push-request-<id>`
# (`request_name`), and taken by the runner (renamed to a name of its own, then read): one
# line, UTF-8, at most REQUEST_MAX bytes, `v1 <id> <branch>` and a LF, single spaces. `<id>` is
# 16 lowercase hex characters this call drew (REQUEST_ID), the same as in the name; `<branch>`
# a branch `check_branch` takes, which holds no ASCII space or control character. Written to a
# temporary file beside it and linked into place, so it is read whole or not at all. Each call
# names and removes only its own request: taking it back is one unlink of its own name, which
# a pickup by the runner, or any other call, cannot turn against another request. One request
# at a time is the rule (a call is refused while another request lies there); two calls that
# look at the same moment both go in, and the runner serves them one after another.
REQUEST = "push-request"
REQUEST_SLOT = re.compile(r"push-request-[0-9a-f]{16}")
REQUEST_FORM = "v1"
REQUEST_MAX = 1024
REQUEST_ID = re.compile(r"[0-9a-f]{16}")
# The answer, written by the runner (renamed into place) to a slot of the request's own,
# `push-answer-<id>` (`answer_name`), read and removed by the call that drew the id: a first
# line `v1 <id> <code>` and a LF, `<id>` the request's, `<code>` the exit code of the runner's
# run, 0 to 255 without a leading zero; then what that run printed, UTF-8, to the end. At most
# ANSWER_MAX bytes in all (`answer_bytes` keeps the end of a longer output). No call touches
# another request's slot, save a slot older than STALE_FACTOR waits, whose call ended long ago; an
# answer in the slot with another id is dropped. The code is the runner's word, relayed through
# a file the session can write: it is no proof that the branch reached the remote, which the
# remote itself (`git ls-remote`, the hub's probe that `maity report` asks) says.
ANSWER = "push-answer"
ANSWER_SLOT = re.compile(r"push-answer-[0-9a-f]{16}")
ANSWER_MAX = 64 * 1024
_ANSWER_CODE = re.compile(r"0|[1-9][0-9]{0,2}")
# How long this maity waits for the answer: the push's own time and one tick of the runner's
# supervisor (`maity_runner.supervisor.TICK`, which a test holds equal), which looks for a
# request once per tick. Below Codex's `background_terminal_max_timeout` (660 s, the runner's
# `codex_config`), so one poll of the agent's terminal covers the wait; a test holds that too.
RUNNER_TICK = 5.0
WAIT = TIMEOUT + RUNNER_TICK
POLL = 0.5  # seconds between two looks for the answer
# An answer slot this much older than now belongs to a call whose wait ended (a slot is written
# after its request, and its call waits WAIT from the request): removed by the next request.
STALE_FACTOR = 2
NOT_HERE = (
    "maity git push runs only where the runner keeps its records outside the clone"
    " (not under Codex); push with git itself there"
)


class Refused(Exception):
    """The call is not one `maity git push` makes; the text says what it takes."""


class Ssh(NamedTuple):
    """A `push_ssh` record as `ssh_record` checked it: how a GitLab repository is pushed to."""

    program: str
    agent: str
    port: int
    host_keys: tuple[str, ...]


# maity's own `git` subcommand and its `push`, by name: what the runner starts to push for a
# Codex placement (`maity.runner.pushserve.run_push`) is this maity command, never git itself.
COMMAND = "git"
COMMAND_PUSH = "push"


def parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    """The `git` command's own parser, strict: no abbreviations and only these options, so
    `--force`, `--tags`, `--delete`, `--mirror`, `--repo` or `-o` is refused by argparse
    before anything runs."""
    git: argparse.ArgumentParser = sub.add_parser(
        COMMAND,
        help="push this clone's branch to its repository (a runner placement)",
        description="git through the runner, pinned to this clone's repository. " + ALLOWED,
        allow_abbrev=False,
    )
    git_sub = git.add_subparsers(dest="git_command", required=True)
    push = git_sub.add_parser(
        COMMAND_PUSH,
        help="push a branch to the same name on this clone's repository",
        description=ALLOWED,
        allow_abbrev=False,
    )
    push.add_argument(
        "words",
        nargs="*",
        metavar="word",
        help="[origin] [<branch>]: origin alone or none, then the branch (the current one if"
        " left out)",
    )
    push.add_argument(
        "--force-with-lease",
        dest="lease",
        metavar="sha",
        help="replace the remote branch only while its head is this full sha (40 or 64"
        " lowercase hex characters), the one you read",
    )
    return git


def granted(root: Path, dot_git: int | None = None) -> tuple[str, str]:
    """The repository and gh the runner recorded for the clone at `root`; Refused when the
    runner wrote no push record for this placement or one it does not write. Never read from
    the clone (Codex, whose records lie there): its maity runs inside its own sandbox, and
    only from this placement's own directory of the runner's (`ghpr.placement_layout`). The
    reader of the gh route: a GitLab record is refused here, whatever else the runner wrote
    (`route` takes it first)."""
    return _gh_route(_push_lines(root, dot_git), root, dot_git)


def _push_lines(root: Path, dot_git: int | None) -> list[str]:
    """The lines of the runner's PUSH record for the clone at `root`, read where `granted`
    says; Refused when there is none."""
    where = clonecheck.runner_dir(root)
    if where is None:
        raise Refused(NOT_HERE)
    try:
        ghpr.placement_layout(where)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None
    try:
        lines = clonecheck.runner_record(root, dot_git, PUSH, RECORD_MAX)
        text = lines.decode("utf-8").splitlines()
    except FileNotFoundError:
        text = []
    except (OSError, UnicodeDecodeError):
        raise Refused(f"the runner's record {PUSH} is not readable") from None
    if not text:
        raise Refused(
            "the runner recorded no repository to push to for this placement (a Claude Code"
            " placement with a repository gets one at its start)"
        )
    return text


def _gh_route(text: list[str], root: Path, dot_git: int | None) -> tuple[str, str]:
    """The repository and gh of a PUSH record's lines, as `granted` returns them."""
    # Two lines are GitHub's; three with the first `gitlab` are GitLab's, from the runner's own
    # `[forges]` list (`ghpr.record_kind`). The login is gh's, so GitLab's is refused here.
    try:
        text = ghpr.github_only(text, "maity git push", PUSH)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None
    if len(text) != 2 or not plain_repository(text[0]):
        raise Refused(f"the runner's record {PUSH} is not one it writes")
    try:
        return text[0], ghpr.find_gh(text[1], root, dot_git)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None


def plain_repository(value: str) -> bool:
    """Whether `value` is a repository the push record holds, for its writer
    (`adapters.push_record`) and its reader alike: the records' one rule, `repourl.recorded`
    (`host/<path>` without a port, a path the hub stores on that host), which `maity gh`'s
    reader applies as well."""
    return repourl.recorded(value)


def route(root: Path, dot_git: int | None = None) -> tuple[str, str | Ssh]:
    """The repository the runner recorded and how it is pushed to: gh, whose login a GitHub
    repository's push uses (`granted`, unchanged), or the `push_ssh` record of a repository
    the runner records as GitLab's. A GitLab record without a `push_ssh` record, from a runner
    that writes none or for a placement it offers no push key, is refused in words."""
    text = _push_lines(root, dot_git)
    kind, rest = ghpr.record_kind(text)
    if kind != ghpr.GITLAB:
        return _gh_route(text, root, dot_git)
    if not plain_repository(rest[0]):
        raise Refused(f"the runner's record {PUSH} is not one it writes")
    ssh = ssh_record(root, dot_git, rest[0])
    if ssh is None:
        raise Refused(
            f"the runner offers no push key for this clone's repository ({rest[0]}, which it"
            f" records as {kind}): it wrote no {PUSH_SSH} record for this placement, and gh's"
            " login is GitHub's. maity git push pushes to it only with a key the runner offers"
        )
    return rest[0], ssh


def ssh_record(root: Path, dot_git: int | None, repository: str) -> Ssh | None:
    """The runner's PUSH_SSH record for the clone at `root`, checked line by line against the
    form above for `repository` (the PUSH record's); None when the runner wrote none or an
    empty one. Refused for anything else: a form this maity does not know, by its name, and a
    record the runner does not write. Not on Windows, where placements do not run."""
    if sys.platform == "win32":
        raise Refused("maity git push pushes over ssh on POSIX systems only")
    try:
        data = clonecheck.runner_record(root, dot_git, PUSH_SSH, SSH_RECORD_MAX)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refused(
            f"the runner's record {PUSH_SSH} is not one it writes (a plain file of at most"
            f" {SSH_RECORD_MAX} bytes)"
        ) from None
    if not data:
        return None
    program, agent, port, keys = ssh_record_fields(data, repository)
    return Ssh(_ssh_program(program, root, dot_git), agent, port, keys)


def ssh_record_fields(data: bytes, repository: str) -> tuple[str, str, int, tuple[str, ...]]:
    """The ssh program, the agent's socket, the port and the host's key lines of a PUSH_SSH
    record's bytes, checked against the form above for `repository`; Refused otherwise. The
    record's one reading rule, for `ssh_record` and for the runner, which reads back what it is
    about to write (pushkey.record) so the two cannot drift. Nothing is looked up on disk.
    The whole record's size is part of the rule (SSH_RECORD_MAX, which `ssh_record` reads the
    file with): bytes that would not be read as a file are not a record here either. No
    bytes at all are no record of this form either (`ssh_record` reads an empty file as "no
    key offered" before it comes here)."""
    bad = Refused(f"the runner's record {PUSH_SSH} is not one it writes")
    if not data:
        raise bad
    if len(data) > SSH_RECORD_MAX:
        raise Refused(
            f"the runner's record {PUSH_SSH} is not one it writes (a plain file of at most"
            f" {SSH_RECORD_MAX} bytes)"
        )
    # Bytes first: a CR, a NUL, a tab or anything outside printable ASCII is in no line of it.
    if any(byte != 0x0A and not 0x20 <= byte < 0x7F for byte in data) or data[-1] != 0x0A:
        raise bad
    lines = data.decode("ascii").split("\n")[:-1]
    if lines[0] != SSH_FORM:
        if _SSH_FORM_ANY.fullmatch(lines[0]):
            raise Refused(
                f"the runner's record {PUSH_SSH} has the form {lines[0]}, which this maity does"
                f" not know (it reads {SSH_FORM}): update maity"
            )
        raise bad
    if not 5 <= len(lines) <= 4 + SSH_HOST_KEYS_MAX:
        raise bad
    program, agent, port = lines[1:4]
    if not (_record_path(program) and _record_path(agent) and _SSH_PORT.fullmatch(port)):
        raise bad
    if int(port) > 65535:
        raise bad
    host = repository.partition("/")[0]
    named = host if int(port) == SSH_PORT_DEFAULT else f"[{host}]:{port}"
    for line in lines[4:]:
        fields = line.split(" ")
        # Exactly this host, one key per line: no marker (`@cert-authority`), no pattern, no
        # hashed name, no second host, no comment. The record's keys count for its host only.
        if (
            len(fields) != 3
            or fields[0] != named
            or not _KEY_TYPE.fullmatch(fields[1])
            or not _KEY_BLOB.fullmatch(fields[2])
        ):
            raise bad
    return program, agent, int(port), tuple(lines[4:])


def _record_path(value: str) -> bool:
    """Whether `value` is a path the PUSH_SSH record may hold (SSH_PATH, no `.` or `..`)."""
    return SSH_PATH.fullmatch(value) is not None and not any(
        part in (".", "..") for part in value.split("/")
    )


def _ssh_program(recorded: str, root: Path, dot_git: int | None) -> str:
    """The ssh the record names, as the file it resolves to; Refused when it is no program
    here, or when the way to it passes through the clone or the placement's scratch, which
    the session can write (`ghpr.visited`, as `ghpr.find_gh` checks gh)."""
    if not (os.path.isfile(recorded) and os.access(recorded, os.X_OK)):
        raise Refused(f"the ssh the runner recorded ({recorded}) is not a program here")
    try:
        scratch = inclone.recorded_scratch(root, dot_git)
        given = [Path(os.path.abspath(p)) for p in (root, scratch) if p]
        places = [*given, *(p.resolve(strict=True) for p in given)]
        passed, real = ghpr.visited(recorded)
    except (OSError, RuntimeError):
        raise Refused(f"the ssh the runner recorded ({recorded}) cannot be resolved") from None
    for step in passed:
        for place in places:
            if Path(step).is_relative_to(place):
                raise Refused(
                    f"the ssh the runner recorded ({recorded}) passes through {step}, in"
                    f" {place}, which this session can write"
                )
    return real


def check_agent(agent: str) -> None:
    """Refused, in words, unless the agent's socket is there and takes a connection from
    where this maity runs: a maity inside a sandbox that blocks Unix sockets, or an agent that
    has ended, would otherwise show as ssh's own "Permission denied (publickey)". Only a
    connection opened and closed: nothing is asked of the agent."""
    if sys.platform == "win32":
        raise Refused("maity git push pushes over ssh on POSIX systems only")
    way_on = "restart the placement, or ask your lead to push the branch"
    try:
        info = os.stat(agent)
    except OSError:
        raise Refused(
            f"the push key's agent socket ({agent}) is not there, or cannot be seen from where"
            f" this maity runs: the runner offers it at the placement's start; {way_on}"
        ) from None
    if not stat.S_ISSOCK(info.st_mode):
        raise Refused(f"the push key's agent socket ({agent}) is not a socket; {way_on}")
    probe: socket.socket | None = None
    try:  # the socket itself too: a sandbox that blocks Unix sockets refuses to make one
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(AGENT_TIMEOUT)
        probe.connect(agent)
    except OSError as exc:
        why = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
        raise Refused(
            f"the push key's agent socket ({agent}) cannot be reached from where this maity"
            f" runs ({why}): Unix sockets are blocked here (inside a sandbox), or the runner's"
            f" agent has ended; {way_on}"
        ) from None
    finally:
        if probe is not None:
            probe.close()


@contextlib.contextmanager
def known_hosts(root: Path, ssh: Ssh) -> Iterator[str]:
    """A file of the record's host keys for one run, in the runner's directory for the agent
    (`clonecheck.runner_dir`, which the sandbox hides), removed afterwards: ssh reads its host
    keys from a file, and this one holds exactly the lines `ssh_record` checked."""
    where = clonecheck.runner_dir(root)
    if where is None or not _record_path(str(where)):
        raise Refused(
            f"the runner's directory for this placement ({where}) is no path maity hands to"
            " ssh (letters, digits, `.`, `_`, `-` and `/` only)"
        )
    try:
        handle, path = tempfile.mkstemp(prefix="known-hosts-", dir=where)
    except OSError as exc:
        raise Refused(f"the host keys' file for this push cannot be made ({exc})") from None
    try:
        with os.fdopen(handle, "w", encoding="ascii", newline="\n") as file:
            file.write("".join(f"{line}\n" for line in ssh.host_keys))
        if not _record_path(path):  # the name mkstemp chose
            raise Refused(f"the host keys' file for this push ({path}) is no path for ssh")
        yield path
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def ssh_command(ssh: Ssh, hosts_file: str) -> list[str]:
    """ssh's whole argument list before what git adds (the port, the user and host, the
    remote command), each option from ssh(1) and ssh_config(5):
    - `-F none`: no configuration file is read, the user's `~/.ssh/config` and the system's;
    - the host's keys are the record's only, checked strictly, never added to or looked up
      elsewhere (`StrictHostKeyChecking`, `UserKnownHostsFile`, `GlobalKnownHostsFile`,
      `UpdateHostKeys`, `CheckHostIP`, `VerifyHostKeyDNS`);
    - the key is the one the record's agent offers: that socket (`IdentityAgent`, which
      overrides `SSH_AUTH_SOCK`), no identity file (`IdentityFile=none`), no token provider,
      public key authentication only. Not `IdentitiesOnly`: it would leave the agent's key
      out, since no identity file names it;
    - no prompt (`BatchMode`), no proxy or jump host, no shared connection, no forwarding of
      the agent, X11 or a port, no local command, no terminal."""
    options = [
        "BatchMode=yes",
        "StrictHostKeyChecking=yes",
        f"UserKnownHostsFile={hosts_file}",
        f"GlobalKnownHostsFile={os.devnull}",
        "UpdateHostKeys=no",
        "CheckHostIP=no",
        "VerifyHostKeyDNS=no",
        f"IdentityAgent={ssh.agent}",
        "IdentityFile=none",
        "PKCS11Provider=none",
        "PreferredAuthentications=publickey",
        "PasswordAuthentication=no",
        "KbdInteractiveAuthentication=no",
        "ProxyCommand=none",
        "ProxyJump=none",
        "ControlMaster=no",
        "ControlPath=none",
        "ForwardAgent=no",
        "ForwardX11=no",
        "ClearAllForwardings=yes",
        "PermitLocalCommand=no",
        "RequestTTY=no",
        f"ConnectTimeout={SSH_CONNECT_TIMEOUT}",
    ]
    return [ssh.program, "-F", "none", *(word for option in options for word in ("-o", option))]


def ssh_options(ssh: Ssh, hosts_file: str) -> list[str]:
    """git's options for the network over ssh: the helper list emptied, ssh as `ssh_command`
    builds it (a shell command to git, so every word quoted), and its argument form fixed to
    OpenSSH's, so git asks the program nothing to find it out (git-config(1), `ssh.variant`).
    `GIT_SSH_COMMAND`, which would win over this, is not among what maity's git gets from the
    session (`clonecheck.kept_env`)."""
    return [
        "-c", "credential.helper=",
        "-c", f"core.sshCommand={shlex.join(ssh_command(ssh, hosts_file))}",
        "-c", "ssh.variant=ssh",
    ]  # fmt: skip


def ssh_url_of(repository: str, port: int) -> str:
    """The ssh URL of a recorded `host/<path>`: the account SSH_USER, the port only when it is
    not ssh's own, so the host's keys are looked up under the name `ssh_record` checked."""
    host, _, path = repository.partition("/")
    at = host if port == SSH_PORT_DEFAULT else f"{host}:{port}"
    return f"ssh://{SSH_USER}@{at}/{path}.git"


def branch_of(words: list[str], root: Path) -> str:
    """The branch the words name: none or `origin` alone, the current branch; `<branch>` or
    `origin <branch>`, that one. Any other remote, a URL, a path or a refspec is refused."""
    if len(words) > 2 or (len(words) == 2 and words[0] != REMOTE):
        shown = " ".join(_shown(w) for w in words)
        raise Refused(f"{shown!r}: pushes go to origin only, this clone's repository. {ALLOWED}")
    named: str | None = words[-1] if len(words) == 2 else None
    if len(words) == 1 and words[0] != REMOTE:
        named = words[0]
    if named is None:
        try:
            named = ghpr.current_branch(root)
        except ghpr.Refused as exc:
            raise Refused(str(exc)) from None
    check_branch(named)
    return named


def check_branch(name: str) -> None:
    """Refused unless `name` is a plain branch name git takes (`ghpr.head_branch`: no `:`,
    `*`, `..`, `@{`, leading `-`, or `HEAD`), and neither starts with `+` (a forced refspec)
    nor names a full ref (`refs/...`, a tag's too)."""
    if not ghpr.head_branch(name) or name.startswith(("+", "refs/")):
        raise Refused(
            f"{_shown(name)!r}: not a branch name (a URL, a remote, `src:dst`, `+`, a delete, a"
            f" tag or a pattern). {ALLOWED}"
        )


def _shown(word: str) -> str:
    """A word as a refusal prints it: on one line, without a URL's credentials."""
    return textsafe.inline(without_userinfo(word))


def check_lease(lease: str | None) -> None:
    """`--force-with-lease`: a full commit id only (`ghpr.HEAD_OID`), never a ref or empty."""
    if lease is not None and not ghpr.HEAD_OID.fullmatch(lease):
        raise Refused(
            f"--force-with-lease {_shown(lease)!r}: the remote head's full sha, 40 or"
            " 64 lowercase hex characters"
        )


def url_of(repository: str) -> str:
    """The https URL of a recorded `host/<path>` (`plain_repository`, every segment of the
    path kept): no user, no port, no other transport."""
    host, _, path = repository.partition("/")
    return f"https://{host}/{path}.git"


def helper(gh: str) -> list[str]:
    """git's options for the network: the helper list emptied, then gh's login as the only
    credential helper, and no redirect to another place."""
    return [
        "-c", "credential.helper=",
        "-c", f"credential.helper=!{shlex.quote(gh)} auth git-credential",
        "-c", "http.followRedirects=false",
    ]  # fmt: skip


def _git(
    root: Path, args: list[str], timeout: float, transport: str = "https"
) -> subprocess.CompletedProcess[bytes]:
    """maity's pinned git under the placement (`proc.run`), one transport only: https, or ssh
    for a push over ssh."""
    try:
        return proc.run([*proc.GIT, *args], root, timeout, transport, raw=True)
    except proc.ToolError as exc:
        raise Refused(str(exc)) from None


def check_origin(root: Path, repository: str) -> None:
    """Refused unless every URL of the clone's origin names the recorded repository (host
    lowercased, a trailing `.git` dropped, owner and name compared without ASCII case):
    `origin` then means that repository, and a clone pointed elsewhere is said so, not pushed
    past. The key read from the URL must first be the record's own ASCII grammar
    (`repourl.recorded`): Unicode case folding would take the Kelvin sign U+212A for `k` or
    the long s U+017F for `s`, so a non-ASCII origin is never compared, only refused (review
    of #2598)."""
    done = _git(root, ["config", "-z", "--get-all", f"remote.{REMOTE}.url"], proc.TIMEOUT)
    urls = done.stdout.split(b"\0")[:-1] if done.returncode == 0 else []
    if not urls:
        raise Refused(f"this clone has no remote {REMOTE}; its repository is {repository}")
    for raw in urls:
        url = raw.decode("utf-8", errors="surrogateescape")
        key = repourl.remote_key(url)
        if (
            key is None
            or not key.isascii()
            or not repourl.recorded(key)
            or key.lower() != repository.lower()
        ):
            shown = _shown(url)
            raise Refused(
                f"this clone's {REMOTE} ({shown}) is not its repository {repository};"
                " maity git push pushes only there"
            )


def has_branch(root: Path, branch: str) -> None:
    """Refused unless the clone has the local branch, as a commit."""
    done = _git(root, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"],
                proc.TIMEOUT)  # fmt: skip
    if done.returncode != 0:
        raise Refused(f"this clone has no branch {textsafe.inline(branch)!r}")


def default_branch(root: Path, options: list[str], url: str, transport: str = "https") -> str:
    """The repository's default branch as it answers now (`ls-remote --symref`, with the
    same network `options` as the push: gh's helper, or ssh's). Refused when it cannot be
    read, fail closed: nothing is pushed then. Read means exactly one symref line for HEAD,
    to `refs/heads/<name>` with a branch
    name git takes (`ghpr.head_branch`); none, an empty or malformed name or two such lines
    is no answer. So is an answer that is not UTF-8: decoded with replacement, an undecodable
    name would turn into U+FFFD, which `head_branch` takes as printable, and the comparison
    with the pushed branch would be against a name the remote never gave (review of #2598)."""
    done = _git(
        root, [*options, "ls-remote", "--symref", "--", url, "HEAD"], proc.TIMEOUT, transport
    )
    if done.returncode == 0:
        try:
            answer = done.stdout.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(
                "the repository's default branch could not be read, so nothing is pushed: git"
                " ls-remote answered in bytes that are not UTF-8"
            ) from None
        symrefs: list[str] = []
        for line in answer.splitlines():
            ref, _, name = line.partition("\t")
            if name == "HEAD" and ref.startswith("ref: "):
                symrefs.append(ref)
        if len(symrefs) == 1 and symrefs[0].startswith("ref: refs/heads/"):
            found = symrefs[0].removeprefix("ref: refs/heads/")
            if ghpr.head_branch(found):
                return found
        raise Refused(
            "the repository's default branch could not be read, so nothing is pushed: git"
            " ls-remote named no single branch for HEAD"
        )
    raise Refused(
        "the repository's default branch could not be read, so nothing is pushed: "
        + gitfacts._failure("git ls-remote", done.stderr.decode("utf-8", "replace"),
                            done.returncode)  # fmt: skip
    )


def command(options: list[str], url: str, branch: str, lease: str | None) -> list[str]:
    """git's arguments for the push: the network `options` (`helper`, `ssh_options`), then
    `refs/heads/<branch>` to the same name, never a tag."""
    ref = f"refs/heads/{branch}"
    forced = [f"--force-with-lease={ref}:{lease}"] if lease is not None else []
    return [*options, "push", "--no-follow-tags", "--no-recurse-submodules", *forced,
            "--", url, f"{ref}:{ref}"]  # fmt: skip


def run(args: argparse.Namespace) -> int:
    """The call, under the runner's placement only: git's exit code. Every check, the
    default branch read from the repository included, comes before the push starts."""
    try:
        root = clonecheck.placement_root()
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if root is None:
        raise Refused("maity git push runs only in a session a runner placed; " + ALLOWED)
    check_lease(args.lease)
    try:
        with clonecheck.opened_clone(root) as opened:
            dot_git = None if opened is None else opened.git
            if clonecheck.runner_dir(root) is None:
                # Codex: its records lie in the clone and its maity runs inside its sandbox.
                return through_runner(root, dot_git, args)
            repository, how = route(root, dot_git)
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    branch = branch_of(args.words, root)
    check_origin(root, repository)
    has_branch(root, branch)
    if isinstance(how, Ssh):
        # The same steps over ssh, after the same checks: the agent's socket looked at before
        # git starts, the record's host keys in a file for this run only.
        check_agent(how.agent)
        try:
            with known_hosts(root, how) as hosts_file:
                done = _push(
                    root, ssh_options(how, hosts_file), ssh_url_of(repository, how.port),
                    branch, args.lease, "ssh", "a merge request",
                )  # fmt: skip
        except clonecheck.Refused as exc:
            raise Refused(str(exc)) from None
    else:
        done = _push(
            root, helper(how), url_of(repository), branch, args.lease, "https",
            "a pull request (maity gh)",
        )  # fmt: skip
    _show(done)
    if done.returncode == 0:
        sys.stdout.write(f"pushed {textsafe.inline(branch)} to {repository}\n")
        sys.stdout.flush()
    return done.returncode


def _push(
    root: Path, options: list[str], url: str, branch: str, lease: str | None, transport: str,
    merges_by: str,
) -> subprocess.CompletedProcess[bytes]:  # fmt: skip
    """The default branch read and refused, then the push, both with the same `options` over
    the one `transport`."""
    default = default_branch(root, options, url, transport)
    # Unicode case folding here only refuses more: every exact match folds equal too.
    if branch.casefold() == default.casefold():
        raise Refused(
            f"{textsafe.inline(branch)!r} is the repository's default branch: it changes"
            f" through {merges_by}, never through a push"
        )
    return _git(root, command(options, url, branch, lease), TIMEOUT, transport)


def _show(done: subprocess.CompletedProcess[bytes]) -> None:
    """git's output, cleaned (`textsafe`: the remote's lines are someone else's text) and
    without a URL's userinfo; while a proxy with credentials is set, only the exit code and
    class (`gitfacts._failure`)."""
    stderr = done.stderr.decode("utf-8", "replace")
    if gitfacts._proxy_has_credentials():
        if done.returncode != 0:
            sys.stderr.write(gitfacts._failure("git push failed", stderr, done.returncode) + "\n")
        return
    stdout = done.stdout.decode("utf-8", "replace")
    for stream, data in ((sys.stdout, stdout), (sys.stderr, stderr)):
        if data:
            stream.write(textsafe.clean(without_userinfo(data)))
            stream.flush()


def through_runner(root: Path, dot_git: int | None, args: argparse.Namespace) -> int:
    """`maity git push` where the runner keeps its records in the clone (Codex): the push
    handed to the runner through one push request, where the runner marks that it serves
    them (`served`), and NOT_HERE, as always, where it does not. The local checks of every
    push come first (the lease's form before this; the words, the branch's name, the local
    branch); the runner's own run makes all of them again with the rest. The answer's text is
    printed as the runner's run printed it, cleaned, and its exit code is this call's: the
    runner's word through a file the session can write, so no proof that the branch reached
    the remote (ANSWER)."""
    if dot_git is None:  # no directory descriptors (Windows); Codex placements are POSIX
        raise Refused(NOT_HERE)
    served(root, dot_git)
    if args.lease is not None:
        raise Refused(
            "--force-with-lease does not go through the runner's push request here (form"
            f" {REQUEST_FORM} carries a branch only); push without it, or ask your lead"
        )
    branch = branch_of(args.words, root)
    has_branch(root, branch)
    request_id = secrets.token_hex(8)
    try:
        folder = fdwalk.open_at(dot_git, "maity")
    except OSError:
        raise Refused(f"the clone {root} has no .git/maity directory of maity's own") from None
    try:
        _put_request(folder, request_id, branch)
        sys.stderr.write(
            f"push request for {textsafe.inline(branch)} handed to the runner; waiting up to"
            f" {int(WAIT)} s for its answer\n"
        )
        sys.stderr.flush()
        answered = False
        try:
            code, text = _await_answer(folder, request_id)
            answered = True
        finally:
            if not answered:  # a wait that ended without the answer takes its request back
                _withdraw(folder, request_id)
    finally:
        fdwalk.release(folder)
    if text:
        stream = sys.stdout if code == 0 else sys.stderr
        stream.write(textsafe.clean(without_userinfo(text)))
        stream.flush()
    # The code is the runner's word through a file the session can write, no proof of the push.
    sys.stderr.write(
        f"the runner's answer: exit code {code}; it came through .git/maity, so the remote's"
        " branch (git ls-remote, or the hub's probe in maity report) is what shows the push\n"
    )
    sys.stderr.flush()
    return code


def served(root: Path, dot_git: int) -> None:
    """Refused unless the runner's PUSH_REQUESTS mark in the clone says it serves push
    requests for this placement: NOT_HERE when it is empty or missing, by name a form this
    maity does not know. The mark lies where the session can write it, so it only says
    whether an answer is to be waited for; it opens nothing."""
    try:
        data = clonecheck.runner_record(root, dot_git, PUSH_REQUESTS, REQUEST_MAX)
    except FileNotFoundError:
        data = b""
    except OSError:
        raise Refused(f"the runner's record {PUSH_REQUESTS} is not one it writes") from None
    if not data:
        raise Refused(NOT_HERE)
    if data == f"{REQUEST_FORM}\n".encode():
        return
    form = data[:-1].decode("ascii", "replace") if data.endswith(b"\n") else ""
    if _SSH_FORM_ANY.fullmatch(form):
        raise Refused(
            f"the runner's record {PUSH_REQUESTS} has the form {form}, which this maity does not"
            f" know (it reads {REQUEST_FORM}): update maity"
        )
    raise Refused(f"the runner's record {PUSH_REQUESTS} is not one it writes")


def request_bytes(request_id: str, branch: str) -> bytes:
    """A push request's bytes (REQUEST), checked with `request_fields`, the one reading rule."""
    data = f"{REQUEST_FORM} {request_id} {branch}\n".encode("utf-8", "surrogatepass")
    if request_fields(data) != (request_id, branch):
        raise Refused(f"{_shown(branch)!r} does not fit a push request")
    return data


def request_fields(data: bytes) -> tuple[str, str]:
    """The id and the branch of a push request's bytes (REQUEST), checked against its form;
    Refused otherwise. The request's one reading rule, for this maity and for the runner,
    which reads what the session wrote with it."""
    bad = Refused(
        f"the push request is not one maity writes (one line `{REQUEST_FORM} <id> <branch>`,"
        f" at most {REQUEST_MAX} bytes)"
    )
    if not data or len(data) > REQUEST_MAX or data.count(b"\n") != 1 or data[-1:] != b"\n":
        raise bad
    try:
        fields = data[:-1].decode("utf-8").split(" ")
    except UnicodeDecodeError:
        raise bad from None
    if len(fields) != 3 or fields[0] != REQUEST_FORM or not REQUEST_ID.fullmatch(fields[1]):
        raise bad
    try:
        check_branch(fields[2])
    except Refused:
        raise bad from None
    return fields[1], fields[2]


def answer_bytes(request_id: str, code: int, output: str) -> bytes:
    """An answer's bytes (ANSWER) for the request `request_id`: the run's exit code and what it
    printed, the output's end kept where the whole would be longer than ANSWER_MAX. For the
    runner, which writes it; `answer_fields` reads it."""
    if not REQUEST_ID.fullmatch(request_id) or not 0 <= code <= 255:
        raise ValueError("an answer takes a request's id and an exit code from 0 to 255")
    head = f"{REQUEST_FORM} {request_id} {code}\n".encode("ascii")
    body = output.encode("utf-8", "replace")
    room = ANSWER_MAX - len(head)
    if len(body) > room:
        mark = b"[the start of the output is cut]\n"
        tail = body[len(body) - (room - len(mark)) :]
        body = mark + tail.decode("utf-8", "ignore").encode("utf-8")
    return head + body


def answer_fields(data: bytes) -> tuple[str, int, str]:
    """The request's id, the exit code and the text of an answer's bytes (ANSWER); Refused
    when they are not of its form. The text is the run's output, someone else's text to the
    reader: printed only cleaned."""
    bad = Refused("the runner's answer to the push request is not one it writes")
    head, newline, rest = data.partition(b"\n")
    if len(data) > ANSWER_MAX or not newline:
        raise bad
    try:
        fields = head.decode("ascii").split(" ")
    except UnicodeDecodeError:
        raise bad from None
    if (
        len(fields) != 3
        or fields[0] != REQUEST_FORM
        or not REQUEST_ID.fullmatch(fields[1])
        or not _ANSWER_CODE.fullmatch(fields[2])
        or int(fields[2]) > 255
    ):
        raise bad
    return fields[1], int(fields[2]), rest.decode("utf-8", "replace")


def answer_name(request_id: str) -> str:
    """The name of the answer slot of the request `request_id` in `.git/maity`, where the
    runner renames its answer into place."""
    if not REQUEST_ID.fullmatch(request_id):
        raise ValueError("an answer slot takes a request's id")
    return f"{ANSWER}-{request_id}"


def request_name(request_id: str) -> str:
    """The name of the request `request_id`'s own file in `.git/maity`."""
    if not REQUEST_ID.fullmatch(request_id):
        raise ValueError("a push request's file takes a request's id")
    return f"{REQUEST}-{request_id}"


def _put_request(folder: int, request_id: str, branch: str) -> None:
    """The request written into `.git/maity` (`folder`) under its own name (`request_name`):
    refused while another request lies there (one at a time); written to a temporary file and
    linked into place, never over another file. Answer slots of calls long ended are removed
    first."""
    data = request_bytes(request_id, branch)
    _sweep_answers(folder)
    if _requests_waiting(folder):
        raise Refused(
            f"a push request is waiting already (.git/maity/{REQUEST}-<id>): one goes at a"
            " time. Wait for its answer, then run maity git push again"
        )
    own = f".{REQUEST}-{request_id}"
    try:
        handle = os.open(own, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fdwalk.NOFOLLOW, 0o600,
                         dir_fd=folder)  # fmt: skip
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.link(own, request_name(request_id), src_dir_fd=folder, dst_dir_fd=folder,
                follow_symlinks=False)  # fmt: skip
    except OSError as exc:
        raise Refused(f"the push request cannot be written ({exc.strerror or exc})") from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(own, dir_fd=folder)


def _requests_waiting(folder: int) -> bool:
    """Whether a request lies in `.git/maity` that the runner has not taken yet."""
    try:
        with os.scandir(folder) as entries:
            return any(REQUEST_SLOT.fullmatch(entry.name) for entry in entries)
    except OSError as exc:
        raise Refused(f"the push request's place cannot be looked at ({exc.strerror})") from None


def _sweep_answers(folder: int) -> None:
    """Answer slots older than STALE_FACTOR waits removed: their calls ended (killed, or their
    wait over before the runner answered), and no later call reads them."""
    stale = time.time() - STALE_FACTOR * WAIT
    with contextlib.suppress(OSError), os.scandir(folder) as entries:
        for entry in entries:
            if not ANSWER_SLOT.fullmatch(entry.name):
                continue
            with contextlib.suppress(OSError):
                if entry.stat(follow_symlinks=False).st_mtime < stale:
                    os.unlink(entry.name, dir_fd=folder)


def _await_answer(folder: int, request_id: str) -> tuple[int, str]:
    """The exit code and the text of the runner's answer to `request_id`, looked for in its
    own slot (`answer_name`) every POLL seconds for WAIT seconds, the deadline checked on every
    look; Refused after that, or for an answer not of its form. An answer found is first renamed
    to a name of this call's own, so one the runner renames into place meanwhile is not removed
    unread; one with another id is dropped."""
    deadline = time.monotonic() + WAIT
    slot = answer_name(request_id)
    own = f".{slot}"
    while True:
        found = _take_answer(folder, slot, own)
        if found is not None and found[0] == request_id:
            return found[1], found[2]
        # Every look, an answer with another id included, ends here: none waits past WAIT.
        if time.monotonic() >= deadline:
            raise Refused(
                f"the runner gave no answer to the push request within {int(WAIT)} s. If it"
                " took the request, the push may still end: run maity git push again to"
                " see where it stands, or ask your lead"
            )
        time.sleep(POLL)


def _take_answer(folder: int, slot: str, own: str) -> tuple[str, int, str] | None:
    """The answer in `slot` (`answer_fields`), taken by a rename to `own` and removed; None
    while there is none."""
    try:
        os.rename(slot, own, src_dir_fd=folder, dst_dir_fd=folder)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Refused(f"the runner's answer cannot be taken ({exc.strerror})") from None
    try:
        data = fdwalk.read_regular(folder, own, ANSWER_MAX)
    except OSError:
        raise Refused(
            f"the runner's answer to the push request is not one it writes (a plain file of"
            f" at most {ANSWER_MAX} bytes)"
        ) from None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(own, dir_fd=folder)
    return answer_fields(data)


def _withdraw(folder: int, request_id: str) -> None:
    """This call's request taken back while it still lies there, so a request whose wait ended
    without an answer is not served later: one unlink of its own name, which touches no other
    request. Where the runner took it first, there is nothing left to unlink."""
    with contextlib.suppress(OSError):
        os.unlink(request_name(request_id), dir_fd=folder)
