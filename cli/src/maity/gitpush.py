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

Under Codex maity runs inside the harness's sandbox, and the runner's records lie in the
clone, which the session writes: `maity git push` does not run there, with one exception. Where
the runner names a directory of its own with the two records (`codex_records`), a GitLab
repository is pushed to over ssh as above, by the same checks and the same argument list. None
of that is a boundary there: every command in that sandbox reaches what maity reaches. What
bounds the push is the sandbox, which holds the key's agent and never the key, and the forge,
which decides what the key may write.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import os
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from maity import clonecheck, ghpr, gitfacts, inclone, proc, repourl, textsafe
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


class Refused(Exception):
    """The call is not one `maity git push` makes; the text says what it takes."""


# Under Codex the runner's records lie in the clone, which the session writes: no push record
# is read from there, for any forge. The one case that runs is `codex_records`.
NOT_UNDER_CODEX = (
    "maity git push runs only where the runner keeps its records outside the clone"
    " (not under Codex); push with git itself there"
)


class Ssh(NamedTuple):
    """A `push_ssh` record as `ssh_record` checked it: how a GitLab repository is pushed to."""

    program: str
    agent: str
    port: int
    host_keys: tuple[str, ...]


def parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    """The `git` command's own parser, strict: no abbreviations and only these options, so
    `--force`, `--tags`, `--delete`, `--mirror`, `--repo` or `-o` is refused by argparse
    before anything runs."""
    git: argparse.ArgumentParser = sub.add_parser(
        "git",
        help="push this clone's branch to its repository (a runner placement)",
        description="git through the runner, pinned to this clone's repository. " + ALLOWED,
        allow_abbrev=False,
    )
    git_sub = git.add_subparsers(dest="git_command", required=True)
    push = git_sub.add_parser(
        "push",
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
        raise Refused(NOT_UNDER_CODEX)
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
    that writes none or for a placement it offers no push key, is refused in words.

    Under Codex (`clonecheck.IN_CLONE`) only the second, and only from the directory the
    runner names (`codex_records`): a GitHub repository's push stays git's own there."""
    where = None
    if clonecheck.runner_dir(root) is None:
        where = codex_records(root, dot_git)
        try:
            text = clonecheck.record_in(where, PUSH, RECORD_MAX).decode("utf-8").splitlines()
        except FileNotFoundError:
            text = []
        except (OSError, UnicodeDecodeError):
            raise Refused(f"the runner's record {PUSH} is not readable") from None
        if not text:
            raise Refused(
                f"the runner recorded no repository to push to for this placement in {where}"
                " (it writes one there where it offers a Codex placement a push key)"
            )
    else:
        text = _push_lines(root, dot_git)
    kind, rest = ghpr.record_kind(text)
    if kind != ghpr.GITLAB:
        if where is not None:  # no gh route under Codex, whatever the record says
            raise Refused(NOT_UNDER_CODEX)
        return _gh_route(text, root, dot_git)
    if not plain_repository(rest[0]):
        raise Refused(f"the runner's record {PUSH} is not one it writes")
    ssh = ssh_record(root, dot_git, rest[0], where)
    if ssh is None:
        raise Refused(
            f"the runner offers no push key for this clone's repository ({rest[0]}, which it"
            f" records as {kind}): it wrote no {PUSH_SSH} record for this placement, and gh's"
            " login is GitHub's. maity git push pushes to it only with a key the runner offers"
        )
    return rest[0], ssh


def codex_records(root: Path, dot_git: int | None) -> Path:
    """Under Codex: the directory `clonecheck.PUSH_RECORDS_ENV` names, where the runner keeps
    the PUSH and PUSH_SSH records of a placement it offers a push key. Refused with
    NOT_UNDER_CODEX, as before there was such a directory, when the variable is not set.

    maity runs inside Codex's sandbox there, as the session's own user, and the variable is
    the session's to set: nothing read from this directory is a boundary. What a command in
    that sandbox can push is bounded by the sandbox (it reaches the key's agent, never the
    key) and by what the forge lets the key do. The checks below keep a well-behaved session
    on the runner's record and refuse what the runner never writes; where one of them cannot
    be made from inside the sandbox, the push is refused with the check's own sentence:
    - the value is an absolute path of the characters maity hands to ssh (SSH_PATH), ending
      in `agents/<this placement's id>/git`, the runner's layout;
    - it is reached through no link, and lies neither in the clone nor in the placement's
      scratch, which the session writes;
    - `agents/`, `<placement>/` and `git/` are each a directory of this user's that group and
      others cannot write (`ghpr.owned_layout`, the rule for the runner's own layout)."""
    name = clonecheck.PUSH_RECORDS_ENV
    value = os.environ.get(name, "")
    if not value:
        raise Refused(NOT_UNDER_CODEX)
    if sys.platform == "win32":
        raise Refused("maity git push pushes over ssh on POSIX systems only")
    where = Path(value)
    placement = clonecheck.placement_id()
    if (not _record_path(value) or placement is None or where.name != "git"
            or where.parent.name != placement or where.parent.parent.name != "agents"):  # fmt: skip
        raise Refused(
            f"{name} names no directory of the runner's for this placement: an absolute path"
            " of letters, digits, `.`, `_`, `-` and `/` that ends in agents/<placement id>/git"
        )
    if os.path.realpath(where) != value:
        raise Refused(f"{name} is reached through a link ({where})")
    try:
        scratch = inclone.recorded_scratch(root, dot_git)
        given = [Path(os.path.abspath(p)) for p in (root, scratch) if p]
        places = [*given, *(p.resolve(strict=True) for p in given)]
    except (OSError, RuntimeError):
        raise Refused(f"{name}: the clone and its scratch cannot be resolved") from None
    for place in places:
        if where.is_relative_to(place):
            raise Refused(f"{name} names a directory in {place}, which this session can write")
    try:
        ghpr.owned_layout(where)
    except ghpr.Refused as exc:
        raise Refused(
            f"{exc}: {name} is taken only where this can be seen from where this maity runs"
        ) from None
    return where


def ssh_record(
    root: Path, dot_git: int | None, repository: str, where: Path | None = None
) -> Ssh | None:
    """The runner's PUSH_SSH record for the clone at `root`, checked line by line against the
    form above for `repository` (the PUSH record's); None when the runner wrote none or an
    empty one. Refused for anything else: a form this maity does not know, by its name, and a
    record the runner does not write. Not on Windows, where placements do not run. `where`:
    the directory it lies in under Codex (`codex_records`), else the runner's for the agent."""
    if sys.platform == "win32":
        raise Refused("maity git push pushes over ssh on POSIX systems only")
    try:
        if where is not None:
            data = clonecheck.record_in(where, PUSH_SSH, SSH_RECORD_MAX)
        else:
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
    keys from a file, and this one holds exactly the lines `ssh_record` checked. Under Codex,
    whose maity cannot write the runner's directory, in the clone's `.git/maity`, where maity
    keeps what it makes there (`clonecheck._private_dir`)."""
    where = clonecheck.runner_dir(root)
    if where is None:
        where = root / ".git" / "maity"
        if where.is_symlink() or not where.is_dir():
            raise Refused(f"the clone {root} has no .git/maity directory of maity's own")
        if not _record_path(str(where)):
            raise Refused(
                f"the clone's directory of maity's own ({where}) is no path maity hands to ssh"
                " (letters, digits, `.`, `_`, `-` and `/` only)"
            )
    if not _record_path(str(where)):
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
            repository, how = route(root, None if opened is None else opened.git)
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
