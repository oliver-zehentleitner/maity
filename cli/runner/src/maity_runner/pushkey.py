"""A repository's push key on the runner: where it comes from, and the ssh agent that holds it
for one placement (cli/context/runner.md).

A push to a GitLab repository uses an ssh key that may write that one repository. The key is
the operator's file, read by the runner's user (`push_key_for`, the key source). For a
placement the runner starts a stock `ssh-agent` on the agents' side and hands it the key on
standard input: the session can then have a signature made, and never reads the key. The key's
text exists in `KeyMaterial`, between the source and the one `load_key` call, and nowhere else:
no record, no log line, no exception, no argument, no file on the agents' side.

Who gets an agent is `excluded`'s to say, with the reason for everyone who does not. For the
one who does, `offer` starts the agent and then, last, writes the `push_ssh` record through
which `maity git push` finds the agent's socket (`gitpush.ssh_record`); `withdraw` empties the
record first and then ends the agent. What the runner writes it has read back with maity's own
reader before any agent starts (`record`).
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from maity import ghpr, gitpush, proc, repourl

from . import adapters, config
from .asuser import AsUser

KEY_MAX = 16 * 1024  # bytes of a private key file; an RSA key of 8192 bits is under 7 KiB
KNOWN_HOSTS_MAX = 1024 * 1024
HOST_KEYS_MAX = 16  # lines for one host, as many as the cli's record holds
SSH_PORT = 22
DIRECTORY = "push"  # in the placement's own directory of the agents' files
SOCKET, PID = "agent.sock", "pid"
RECORDS = "git"  # the placement's records for maity, beside `push` (adapters.launch)
TIMEOUT = 20.0  # seconds for each call on the agents' side
# A path maity hands to ssh: letters, digits, `.`, `_`, `-` and `/`, no `.` or `..` segment
# (the cli's own rule for the record's paths, gitpush.SSH_PATH).
RECORD_PATH = gitpush.SSH_PATH
_KEY_TYPE = re.compile(r"[a-z0-9][a-z0-9@.-]{0,63}")
_KEY_BLOB = re.compile(r"[A-Za-z0-9+/]{16,8192}={0,2}")
_AGENT_PID = re.compile(r"\bSSH_AGENT_PID=([0-9]{1,10});")
_FINGERPRINT = re.compile(r"\b(SHA256:[A-Za-z0-9+/]{43})(?:\s|$)")


class Unavailable(Exception):
    """No push key is offered; the text says why. It never holds a key's text."""


@dataclass(frozen=True)
class KeyMaterial:
    """What a key source hands over for one repository: the private key's text, the port of
    the host's ssh, and the host's keys as lines `<host> <key type> <base64 key>`. Whoever
    fills it, a file of the operator's today, the rest of the runner takes only this."""

    key: str
    port: int
    host_keys: tuple[str, ...]

    def __repr__(self) -> str:  # never the key, wherever a value is printed
        return f"KeyMaterial(key=<{len(self.key)} characters>, port={self.port}, host_keys=…)"


# --- the key source --------------------------------------------------------------------------


def push_key_for(cfg: config.Config, repository: str) -> KeyMaterial | None:
    """The push key for `repository` (any form `config.normalise_repository` reads), or None
    when its grant names none. Unavailable, with the reason, when the grant names one that
    cannot be used: a file that fails the checks, or no key of the host in `known_hosts`.
    The one place that knows where a key comes from."""
    name = config.normalise_repository(repository)
    grant = cfg.repositories.get(name)
    if grant is None or grant.push_key is None:
        return None
    repo = repourl.parse(name)
    reached = cfg.forge_ssh.get(repo.host) if repo is not None else None
    if repo is None or reached is None:  # the configuration refuses this before a start
        raise Unavailable(f"no [forge_ssh] table for the host of {name}")
    keys = host_keys(reached.known_hosts, repo.host, reached.port)
    return KeyMaterial(read_key(grant.push_key), reached.port, keys)


def _opened(path: Path, what: str, limit: int) -> tuple[os.stat_result, bytes]:
    """`path` read once through one descriptor: a regular file, the name itself no link,
    never waited on (a FIFO), of at most `limit` bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        handle = os.open(path, flags)
    except OSError as exc:
        raise Unavailable(f"{what} {path} cannot be opened ({exc.strerror})") from None
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode):
            raise Unavailable(f"{what} {path} is not a regular file")
        if info.st_size > limit:
            raise Unavailable(f"{what} {path} is larger than {limit} bytes")
        data = os.read(handle, limit + 1)
    finally:
        os.close(handle)
    if len(data) > limit:
        raise Unavailable(f"{what} {path} is larger than {limit} bytes")
    return info, data


def read_key(path: Path) -> str:
    """The private key in the operator's file: the runner user's own, readable and writable
    by nobody else, an unencrypted-looking PEM text. What it says is never part of a refusal."""
    info, data = _opened(path, "push_key", KEY_MAX)
    if info.st_uid != os.getuid():
        raise Unavailable(f"push_key {path} does not belong to the runner's user")
    if info.st_mode & 0o077:
        raise Unavailable(
            f"push_key {path} can be read or written by group or others; run `chmod 600 {path}`"
        )
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        text = ""
    if "-----BEGIN " not in text or "PRIVATE KEY-----" not in text or "\0" in text:
        raise Unavailable(f"push_key {path} holds no private key in ssh's text form")
    return text if text.endswith("\n") else text + "\n"


def host_keys(path: Path, host: str, port: int) -> tuple[str, ...]:
    """The keys of `host` in the operator's `known_hosts` file, each as one line
    `<name> <key type> <base64 key>`, where `<name>` is the host, or `[<host>]:<port>` for a
    port other than 22: the lines whose host field lists exactly that name, their comment
    dropped, at most HOST_KEYS_MAX. The file is the runner user's or root's and nobody else
    writes it. A line that would make ssh take or refuse a key for that name by another rule
    (a marker such as `@cert-authority` or `@revoked`, a pattern) is refused, not skipped; a
    hashed name cannot be read and counts for nothing."""
    info, data = _opened(path, "known_hosts", KNOWN_HOSTS_MAX)
    if info.st_uid not in (os.getuid(), 0):
        raise Unavailable(f"known_hosts {path} belongs to another user")
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Unavailable(
            f"known_hosts {path} is writable by group or others; run `chmod go-w {path}`"
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unavailable(f"known_hosts {path} is not text") from None
    named = host if port == SSH_PORT else f"[{host}]:{port}"
    found: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        fields = raw.split()
        if not fields or fields[0].startswith("#"):
            continue
        marker = fields[0] if fields[0].startswith("@") else None
        rest = fields[1:] if marker else fields
        names = rest[0].split(",") if rest else []
        plain = named in names
        by_pattern = any(
            any(c in entry for c in "*?!") and fnmatch.fnmatchcase(named, entry.lstrip("!"))
            for entry in names
        )
        if not plain and not by_pattern:
            continue
        if marker or by_pattern:
            raise Unavailable(
                f"known_hosts {path}, line {number}: a marker or a pattern covers {named}; "
                f"write only plain lines for it, `{named} <key type> <key>`"
            )
        if len(rest) < 3 or not _KEY_TYPE.fullmatch(rest[1]) or not _KEY_BLOB.fullmatch(rest[2]):
            raise Unavailable(f"known_hosts {path}, line {number}: no host key line for {named}")
        line = f"{named} {rest[1]} {rest[2]}"
        if line not in found:
            found.append(line)
    if not found:
        raise Unavailable(
            f"known_hosts {path} holds no key for {named} (a hashed name is not read: write "
            "the host's name)"
        )
    if len(found) > HOST_KEYS_MAX:
        raise Unavailable(f"known_hosts {path} holds more than {HOST_KEYS_MAX} keys for {named}")
    return tuple(found)


# --- where the agent's socket lies ------------------------------------------------------------


def directory(agent_dir: Path) -> Path:
    """The agent's own directory for a placement: `push/` in the placement's directory of the
    agents' files (`agents/<placement>/push`), 0700 of the agents' user. Every sandbox that
    hides the agents' files hides it."""
    return agent_dir / DIRECTORY


def path_problem(socket: Path) -> str | None:
    """Why no agent can listen at `socket` for maity to use, or None: the path must fit a
    Unix socket (`adapters.SOCKET_PATH_MAX`) and hold only what maity hands to ssh
    (RECORD_PATH). Such a path is refused, never moved elsewhere: the socket stays in the
    placement's own directory."""
    text = str(socket)
    if not RECORD_PATH.fullmatch(text) or any(part in (".", "..") for part in text.split("/")):
        return (
            f"the agents' files directory gives the socket the path {text}, which holds a "
            "character maity does not hand to ssh (letters, digits, `.`, `_`, `-` and `/` only)"
        )
    if len(os.fsencode(text)) > adapters.SOCKET_PATH_MAX:
        return (
            f"the agents' files directory gives the socket the path {text}, "
            f"{len(os.fsencode(text))} bytes, longer than a Unix socket's path "
            f"({adapters.SOCKET_PATH_MAX})"
        )
    return None


# --- who gets an agent ------------------------------------------------------------------------


def excluded(ctx: adapters.Context) -> str | None:
    """Why the placement of `ctx` gets no push key, or None. In this order: no `push_key`;
    then the placements nothing is decided or built for yet, each kept out by its own line,
    so a later step lifts one line; then what the placement's own repository and paths
    refuse."""
    if ctx.grant.push_key is None:
        return "the repository's grant names no push_key"
    if ctx.forge != ghpr.GITLAB:
        return "the repository is not on a host [forges] lists as GitLab"
    kept_out = harness_excluded(ctx.harness.id)
    if kept_out is not None:
        return kept_out
    if not ctx.sandbox:
        return (
            "Claude Code runs without its sandbox here: a push key is offered to sandboxed "
            "Claude Code placements only so far"
        )
    if not ctx.as_user.here:
        return SSH_HOST_EXCLUDED
    if not adapters.pushed_repository(ctx.harness.id, ctx.placement):
        return "the placement's repository is none the push record takes (a port, or its path)"
    return path_problem(directory(ctx.agent_dir) / SOCKET)


def harness_excluded(harness_id: str) -> str | None:
    """Why no placement of this harness gets a push key yet, or None for Claude Code: the
    words `excluded` gives at a start and `maity-runner check` gives for each configured
    harness."""
    if harness_id == "claude-code":
        return None
    if harness_id == "codex":
        return (
            "Codex: its maity runs inside its sandbox and its records lie in the clone; how "
            "a Codex placement pushes is not decided"
        )
    return (
        f"{harness_id}: a push key is offered to sandboxed Claude Code placements only so "
        "far; other harnesses follow in a later step"
    )


SSH_HOST_EXCLUDED = (
    "an ssh host: whether a push key may be held on a target host is not decided, so none is "
    "offered there"
)


# --- the record maity reads -------------------------------------------------------------------


def ssh_program() -> str:
    """The ssh `maity git push` starts: the one on the runner's PATH, by its absolute path, as
    the runner records the git it found (adapters.launch)."""
    found = proc.program("ssh")
    if found is None:
        raise Unavailable("ssh is not installed on the runner's PATH")
    return found


def record(ssh: str, socket: Path, material: KeyMaterial, repository: str) -> str:
    """The `push_ssh` record for `repository` (a plain `host/<path>`): the form, the ssh
    program, the agent's socket, the port and the host's key lines, read back with maity's
    own reader (`gitpush.ssh_record_fields`) before it is returned, so the runner writes
    nothing maity refuses. It holds no key: the key's text is not among what it is built
    from."""
    lines = (gitpush.SSH_FORM, ssh, str(socket), str(material.port), *material.host_keys)
    text = "".join(f"{line}\n" for line in lines)
    try:
        gitpush.ssh_record_fields(text.encode("ascii"), repository)
    except (gitpush.Refused, UnicodeEncodeError):
        raise Unavailable(
            f"the {gitpush.PUSH_SSH} record for {repository} would not be one maity reads (the "
            f"ssh program {ssh}, the socket {socket}, port {material.port}, "
            f"{len(material.host_keys)} host key line(s))"
        ) from None
    return text


def _record_file(agent_dir: Path) -> Path:
    return agent_dir / RECORDS / gitpush.PUSH_SSH


def clear_record(as_user: AsUser, agent_dir: Path) -> None:
    """The placement's `push_ssh` record emptied where there is one: `maity git push` then
    refuses in words instead of looking for an agent."""
    path = _record_file(agent_dir)
    if as_user.exists(path, "-f"):
        as_user.write(path, "")


def offer(
    as_user: AsUser, agent_dir: Path, under: Path, material: KeyMaterial, repository: str,
    loader: Callable[[AsUser, Path, str], None] | None = None,
) -> str:  # fmt: skip
    """A push key offered to one placement: the record built and read back, the former record
    emptied, the agent started with the key loaded (`start`), and the record written last, so
    it never names a socket nobody listens on yet. The key's fingerprint. On any failure the
    record is empty, no agent is left, and Unavailable says the step, never the key."""
    where = directory(agent_dir)
    try:
        clear_record(as_user, agent_dir)
        text = record(ssh_program(), where / SOCKET, material, repository)
        shown = start(as_user, where, under, material, loader or load_key)
        as_user.write(_record_file(agent_dir), text)
    except Unavailable:
        _forget(as_user, where, under, None)
        raise
    except OSError as exc:
        _forget(as_user, where, under, None)
        raise Unavailable(f"the placement's records could not be written ({exc})") from None
    return shown


def withdraw(as_user: AsUser, agent_dir: Path, under: Path) -> bool:
    """The record emptied first, then the agent ended and its directory removed (`stop`);
    whether an agent's directory was there."""
    clear_record(as_user, agent_dir)
    return stop(as_user, directory(agent_dir), under)


# --- the agent --------------------------------------------------------------------------------


def _run(
    as_user: AsUser, argv: list[str], env: dict[str, str] | None = None, given: str | None = None
) -> subprocess.CompletedProcess[str] | None:
    """One call on the agents' side; None when it could not run or did not end in time. What
    it was given on standard input is in no exception that leaves here."""
    try:
        return as_user.run(argv, env=env, input=given, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None


def load_key(as_user: AsUser, socket: Path, key: str) -> None:
    """The key handed to the agent at `socket`: on `ssh-add`'s standard input, the one way
    the key's text leaves the runner. Nothing of it is an argument or in the environment, and
    nothing the call prints is kept. The one function to replace if a key is ever handed over
    another way."""
    env = {"SSH_AUTH_SOCK": str(socket), "SSH_ASKPASS_REQUIRE": "never"}
    done = _run(as_user, ["ssh-add", "-q", "-"], env, key)
    if done is None or done.returncode != 0:
        code = "no answer" if done is None else f"exit {done.returncode}"
        raise Unavailable(
            f"ssh-add did not load the key ({code}): a key with a passphrase, a file that is "
            "no private key, or an ssh-add that takes no key on standard input"
        )


def fingerprint(as_user: AsUser, socket: Path) -> str:
    """The fingerprint of the one key the agent at `socket` holds, as the agent itself lists
    it (`ssh-add -l`): public, so `serve` logs it for the operator to compare with the forge's.
    Unavailable unless the agent holds exactly one key."""
    done = _run(as_user, ["ssh-add", "-l"], {"SSH_AUTH_SOCK": str(socket)})
    lines = done.stdout.splitlines() if done is not None and done.returncode == 0 else []
    found = [m.group(1) for m in map(_FINGERPRINT.search, lines) if m is not None]
    if len(lines) != 1 or len(found) != 1:
        raise Unavailable("the agent does not hold exactly one key after the load")
    return found[0]


def _is_agent(as_user: AsUser, pid: int, socket: Path) -> bool:
    """Whether the process `pid` on the agents' side is an ssh-agent bound to `socket`, by
    its command line: a number alone may be another process by now."""
    done = _run(as_user, ["ps", "-ww", "-o", "args=", "-p", str(pid)])
    if done is None or done.returncode != 0:
        return False
    words = done.stdout.split()
    return (
        bool(words)
        and os.path.basename(words[0]) == "ssh-agent"
        and any(a == "-a" and b == str(socket) for a, b in zip(words, words[1:], strict=False))
    )


def stop(as_user: AsUser, where: Path, under: Path) -> bool:
    """End the agent a start left in `where` (a placement's `directory`) and remove the
    directory with its socket; whether anything was there. The recorded pid gets a TERM only
    while its command line is that agent's (`_is_agent`). `under`: the agents' files, which
    the pid's file is read below without following a link."""
    if not as_user.exists(where, "-d"):
        return False
    try:
        recorded = as_user.read_whole(where / PID, 32, under=under).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        recorded = ""
    if recorded.isascii() and recorded.isdigit() and 1 < int(recorded) < 2**31:
        pid = int(recorded)
        if _is_agent(as_user, pid, where / SOCKET):
            _run(as_user, ["kill", "-TERM", str(pid)])
    as_user.remove_tree(where)
    return True


def start(
    as_user: AsUser, where: Path, under: Path, material: KeyMaterial,
    loader: Callable[[AsUser, Path, str], None] = load_key,
) -> str:  # fmt: skip
    """An agent for one placement in `where`, holding `material`'s key: the fingerprint of
    that key. A former start's agent is ended first. On any failure the agent is ended, the
    directory removed and Unavailable raised with the step that failed, never the key."""
    socket = where / SOCKET
    wrong = path_problem(socket)
    if wrong is not None:
        raise Unavailable(wrong)
    pid: int | None = None
    try:
        stop(as_user, where, under)
        as_user.mkdir(where)
        as_user.tighten(where)
        begun = _run(as_user, ["ssh-agent", "-s", "-a", str(socket)])
        found = _AGENT_PID.search(begun.stdout) if begun is not None else None
        if begun is None or begun.returncode != 0 or found is None:
            code = "no answer" if begun is None else f"exit {begun.returncode}"
            raise Unavailable(f"ssh-agent did not start ({code})")
        pid = int(found.group(1))
        as_user.write(where / PID, f"{pid}\n")
        loader(as_user, socket, material.key)
        return fingerprint(as_user, socket)
    except Unavailable:
        _forget(as_user, where, under, pid)
        raise
    except OSError as exc:
        _forget(as_user, where, under, pid)
        raise Unavailable(f"the agent's directory could not be set up ({exc})") from None


def _forget(as_user: AsUser, where: Path, under: Path, pid: int | None) -> None:
    """Nothing half-started stays: the agent this start began is ended by the pid it printed
    (its file may not be written yet), then the directory goes. Best effort: the failure that
    led here is what is said."""
    try:
        if pid is not None and pid > 1 and _is_agent(as_user, pid, where / SOCKET):
            _run(as_user, ["kill", "-TERM", str(pid)])
        stop(as_user, where, under)
    except OSError:
        pass
