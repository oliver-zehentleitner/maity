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

import os
import re
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from maity import ghpr, gitpush, proc, repourl

from . import adapters, capabilities, config
from .asuser import AsUser

KEY_MAX = 16 * 1024  # bytes of a private key file; an RSA key of 8192 bits is under 7 KiB
KNOWN_HOSTS_MAX = 1024 * 1024
HOST_KEYS_MAX = 16  # lines for one host, as many as the cli's record holds
SSH_PORT = 22
DIRECTORY = "push"  # in the placement's own directory of the agents' files
SOCKET, PID = "agent.sock", "pid"
RECORDS = "git"  # the placement's records for maity, beside `push` (adapters.launch)
RECORD = gitpush.PUSH_SSH  # the record's file there: agents/<placement>/git/push_ssh
TIMEOUT = 20.0  # seconds for each call on the agents' side
# An agent's end (`_end`): looked at every POLL seconds, TERM_WAIT seconds after its TERM and
# KILL_WAIT seconds after its KILL at most. An ssh-agent goes on its TERM at once; the waits
# bound what one end can cost the supervisor's tick.
TERM_WAIT, KILL_WAIT, POLL = 2.0, 2.0, 0.1
# A path maity hands to ssh: letters, digits, `.`, `_`, `-` and `/`, no `.` or `..` segment
# (the cli's own rule for the record's paths, gitpush.SSH_PATH).
RECORD_PATH = gitpush.SSH_PATH
_KEY_TYPE = re.compile(r"[a-z0-9][a-z0-9@.-]{0,63}")
_KEY_BLOB = re.compile(r"[A-Za-z0-9+/]{16,8192}={0,2}")
_AGENT_PID = re.compile(r"\bSSH_AGENT_PID=([0-9]{1,10});")
_FINGERPRINT = re.compile(r"\b(SHA256:[A-Za-z0-9+/]{43})(?:\s|$)")


class Unavailable(Exception):
    """No push key is offered; the text says why. It never holds a key's text."""


class RecordUnknown(Exception):
    """Whether the placement's `push_ssh` record is empty could not be made sure: the look for
    it got no answer, or the write that empties it failed or did not end. Never taken for
    "empty": a start does not go on past it, and an end is not counted as done."""


# The two whose text says, in words safe for a log, what could not be done.
SAID = (Unavailable, RecordUnknown)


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
        data = b""
        while len(data) <= limit:  # one read may return less than the file holds
            chunk = os.read(handle, limit + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError as exc:
        raise Unavailable(f"{what} {path} cannot be read ({exc.strerror})") from None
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


def _matches(pattern: str, name: str) -> bool:
    """Whether a host pattern of a `known_hosts` line matches `name`, as sshd(8) and
    ssh_config(5) describe a pattern: `*` stands for zero or more characters, `?` for exactly
    one, every other character for itself (`[` and `]` too: a name with a port is written in
    them), and the whole name must match. Letters are compared without their case: the
    manuals do not say how ssh compares them, and this reading lets no line through that the
    other would stop."""
    parts = (".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern.lower())
    return re.fullmatch("".join(parts), name.lower(), re.DOTALL) is not None


def host_keys(path: Path, host: str, port: int) -> tuple[str, ...]:
    """The keys of `host` in the operator's `known_hosts` file, each as one line
    `<name> <key type> <base64 key>`, where `<name>` is the host, or `[<host>]:<port>` for a
    port other than 22, their comment dropped, at most HOST_KEYS_MAX. The file is the runner
    user's or root's and nobody else writes it.

    One rule for every line (the file's form is sshd(8)'s, SSH_KNOWN_HOSTS FILE FORMAT): a
    line whose host field has an entry that matches the name (`_matches`), negated or not,
    speaks about the name. Such a line counts as a key only when it has no marker and every
    entry of it that matches is the name itself, written without `*`, `?` and `!`; any other
    line that speaks about the name is refused, never skipped: a marker (`@revoked`,
    `@cert-authority`, one this code does not know), a pattern, a negation. A line with a
    marker and a hashed name is refused too: whether it speaks about the name cannot be read.
    A line that does not speak about the name is passed over, a hashed name without a marker
    among them: it could only add a key for some name."""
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
        if marker and (not names or any(entry.startswith("|") for entry in names)):
            raise Unavailable(
                f"known_hosts {path}, line {number}: a marker on a line whose host cannot be "
                f"read (a hashed name, or none); write the host's name, or remove the line"
            )
        about = [entry for entry in names if _matches(entry.removeprefix("!"), named)]
        if not about:
            continue
        if marker or any(c in entry for entry in about for c in "*?!"):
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
        shown = "Codex" if ctx.harness.id == "codex" else "Claude Code"
        return (
            f"{shown} runs without its sandbox here: a push key is offered to sandboxed "
            "Claude Code and Codex placements only"
        )
    if not ctx.as_user.here:
        return SSH_HOST_EXCLUDED
    if not adapters.pushed_repository(ctx.harness.id, ctx.placement, ctx.forge):
        return "the placement's repository is none the push record takes (a port, or its path)"
    return path_problem(directory(ctx.agent_dir) / SOCKET)


# The harnesses a push key is offered to (`harness_excluded`). Claude Code's `maity git push`
# runs outside its sandbox and reaches the key's agent itself; Codex's hands the push to the
# runner through a push request, and the runner pushes from outside the sandbox
# (maity.runner.pushserve, tsk-jwjs3hsnjjsp).
KEYED_HARNESSES = ("claude-code", "codex")


def harness_excluded(harness_id: str) -> str | None:
    """Why no placement of this harness gets a push key yet, or None for Claude Code and
    Codex: the words `excluded` gives at a start and `maity-runner check` gives for each
    configured harness."""
    if harness_id in KEYED_HARNESSES:
        return None
    return (
        f"{harness_id}: a push key is offered to sandboxed Claude Code and Codex placements "
        "only so far; other harnesses follow in a later step"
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
    size = len(text.encode("utf-8", "replace"))
    if size > gitpush.SSH_RECORD_MAX:  # in words of its own: the operator's file decides it
        raise Unavailable(
            f"the host keys of {repository.partition('/')[0]} make a {gitpush.PUSH_SSH} record "
            f"of {size} bytes, over the limit of {gitpush.SSH_RECORD_MAX}: keep fewer or "
            "shorter host key lines for it in known_hosts"
        )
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
    refuses in words instead of looking for an agent. Whether there is one is asked with the
    probe that answers yes, no or nothing (`AsUser.there`). No answer, and a write that fails
    or does not end, are RecordUnknown, never "no record": a record is not left standing, and
    not taken for empty, because a call failed."""
    path = _record_file(agent_dir)
    there = as_user.there(path, name_only=True)
    if there is None:
        raise RecordUnknown(f"the agents' side gave no answer about the record {path}")
    if there:
        try:
            as_user.write(path, "")
        except (OSError, subprocess.SubprocessError) as exc:
            raise RecordUnknown(
                f"the record {path} could not be emptied ({type(exc).__name__})"
            ) from None


def offer(
    as_user: AsUser, agent_dir: Path, under: Path, material: KeyMaterial, repository: str,
    loader: Callable[[AsUser, Path, str], None] | None = None, path: str | None = None,
) -> str:  # fmt: skip
    """A push key offered to one placement: the former record emptied, the record built and
    read back, the agent started with the key loaded (`start`, with the agents' PATH `path`),
    and the record written last, so it never names a socket nobody listens on yet. The key's
    fingerprint.

    On a failure no agent is left and Unavailable says the step, never the key; the record is
    then empty for certain (it was emptied first, and after a last write that failed or did
    not end it is emptied again). Where that cannot be made sure, RecordUnknown: the caller
    must not go on as if no key were offered."""
    where = directory(agent_dir)
    clear_record(as_user, agent_dir)
    try:
        text = record(ssh_program(), where / SOCKET, material, repository)
        shown = start(as_user, where, under, material, loader or load_key, path)
    except Unavailable:
        _forget(as_user, where, under, None)
        raise
    try:
        as_user.write(_record_file(agent_dir), text)
    except (OSError, subprocess.SubprocessError) as exc:
        try:  # the write may have landed all the same: emptied first, as in a withdrawal
            clear_record(as_user, agent_dir)
        finally:  # and the agent ended whether or not the record could be made sure of
            _forget(as_user, where, under, None)
        raise Unavailable(
            f"the placement's records could not be written ({type(exc).__name__})"
        ) from None
    return shown


def withdraw(as_user: AsUser, agent_dir: Path, under: Path) -> bool:
    """The record emptied first, then the agent ended and its directory removed (`stop`);
    whether an agent's directory was there. RecordUnknown when the record could not be made
    sure of. The agent is ended all the same then, as far as it can be: a record that stands
    names a socket nobody serves, which `maity git push` looks at before it starts git and
    refuses in words. The withdrawal is still not done, and the caller tries it again."""
    try:
        clear_record(as_user, agent_dir)
    except RecordUnknown:
        try:
            stop(as_user, directory(agent_dir), under)
        except (Unavailable, OSError, subprocess.SubprocessError):
            pass
        raise
    return stop(as_user, directory(agent_dir), under)


# --- the agent --------------------------------------------------------------------------------


def _run(
    as_user: AsUser, argv: list[str], env: dict[str, str] | None = None,
    given: str | None = None, own_session: bool = False,
) -> subprocess.CompletedProcess[str] | None:  # fmt: skip
    """One call on the agents' side; None when it could not run or did not end in time. What
    it was given on standard input is in no exception that leaves here. `own_session`: the
    call leads a session of its own, with no terminal (`AsUser.run`'s call, and that)."""
    try:
        if not own_session:
            return as_user.run(argv, env=env, input=given, timeout=TIMEOUT)
        direct = as_user.direct
        return subprocess.run(  # noqa: S603 - argv lists from fixed templates
            as_user.argv(argv, None if direct else env),
            env={**os.environ, **env} if direct and env is not None else None,
            input=given,
            stdin=subprocess.DEVNULL if given is None else None,
            cwd=None if direct else "/",
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def missing_tool(tool: str, path: str) -> str:
    """What a start and `maity-runner check` both say when `tool` is not on the agents' PATH."""
    return (
        f"`{tool}` is not on agent_path ({path}); the runner starts it as the agents' user, so "
        "no push key is offered without it"
    )


def tools(as_user: AsUser, path: str | None) -> tuple[str, str, str]:
    """`ssh-agent` and `ssh-add` as the agents' user finds them on `path`, the agents' PATH
    (None: the PATH this process has), and that PATH: found by the lookup `maity-runner check`
    uses (`capabilities.which`) and then run by their absolute paths with that PATH, as the
    runner's other tools on the agents' side are, so a tool `check` finds is the tool a start
    runs. Unavailable, in `check`'s own words, when one is not there."""
    where = path if path is not None else os.environ.get("PATH", "")
    found: list[str] = []
    for tool in ("ssh-agent", "ssh-add"):
        try:
            at = capabilities.which(tool, where, as_user)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Unavailable(
                f"`{tool}` could not be looked for on agent_path ({type(exc).__name__})"
            ) from None
        if at is None:
            raise Unavailable(missing_tool(tool, where))
        found.append(at)
    return found[0], found[1], where


def load_key(
    as_user: AsUser, socket: Path, key: str, add: str = "ssh-add", path: str | None = None
) -> None:
    """The key handed to the agent at `socket`: on `ssh-add`'s standard input, the one way
    the key's text leaves the runner. Nothing of it is an argument or in the environment, and
    nothing the call prints is kept. The one function to replace if a key is ever handed over
    another way.

    `ssh-add` leads a session of its own, so it has no terminal to ask for a passphrase on,
    whatever terminal the runner was started from; with SSH_ASKPASS_REQUIRE=never it starts no
    asking program either. A key with a passphrase is then a load that fails. Nothing looks
    for a passphrase before the load: the manuals name no mark of an encrypted key to go by.
    `add`, `path`: the `ssh-add` a start found and the PATH it found it on (`tools`)."""
    env = {"SSH_AUTH_SOCK": str(socket), "SSH_ASKPASS_REQUIRE": "never"}
    if path is not None:
        env["PATH"] = path
    done = _run(as_user, [add, "-q", "-"], env, key, own_session=True)
    if done is None or done.returncode != 0:
        code = "no answer" if done is None else f"exit {done.returncode}"
        raise Unavailable(
            f"ssh-add did not load the key ({code}): a key with a passphrase, a file that is "
            "no private key, or an ssh-add that takes no key on standard input"
        )


def fingerprint(
    as_user: AsUser, socket: Path, add: str = "ssh-add", path: str | None = None
) -> str:
    """The fingerprint of the one key the agent at `socket` holds, as the agent itself lists
    it (`ssh-add -l`): public, so `serve` logs it for the operator to compare with the forge's.
    Unavailable unless the agent holds exactly one key."""
    env = {"SSH_AUTH_SOCK": str(socket)}
    if path is not None:
        env["PATH"] = path
    done = _run(as_user, [add, "-l"], env)
    lines = done.stdout.splitlines() if done is not None and done.returncode == 0 else []
    found = [m.group(1) for m in map(_FINGERPRINT.search, lines) if m is not None]
    if len(lines) != 1 or len(found) != 1:
        raise Unavailable("the agent does not hold exactly one key after the load")
    return found[0]


def _is_agent(as_user: AsUser, pid: int, socket: Path) -> bool | None:
    """Whether the process `pid` on the agents' side is an ssh-agent bound to `socket`, by
    its command line: a number alone may be another process by now. None when that could not
    be read (`ps` did not run, or failed and printed something: for a pid that is no process
    it prints nothing): then nothing is known, and the process counts neither as the agent
    nor as gone."""
    done = _run(as_user, ["ps", "-ww", "-o", "args=", "-p", str(pid)])
    if done is None or (done.returncode != 0 and (done.stdout.strip() or done.stderr.strip())):
        return None
    if done.returncode != 0:
        return False  # ps found no such process
    words = done.stdout.split()
    return (
        bool(words)
        and os.path.basename(words[0]) == "ssh-agent"
        and any(a == "-a" and b == str(socket) for a, b in zip(words, words[1:], strict=False))
    )


def _awaited(as_user: AsUser, pid: int, socket: Path, within: float) -> bool:
    """Whether `pid` stopped being the agent at `socket` within `within` seconds, looked at
    every POLL seconds. A look that reads nothing (`_is_agent` None) is no end."""
    deadline = time.monotonic() + within
    while True:
        if _is_agent(as_user, pid, socket) is False:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL)


def _end(as_user: AsUser, pid: int, socket: Path) -> bool:
    """End the agent `pid` bound to `socket`; whether it is gone for certain. A TERM, then
    TERM_WAIT seconds for it to go; if it is still that agent (its command line read again
    right before), a KILL and KILL_WAIT seconds more. No signal goes to a process that is not
    that agent, or whose command line cannot be read; the second is not gone for certain."""
    state = _is_agent(as_user, pid, socket)
    if state is not True:
        return state is False
    _run(as_user, ["kill", "-TERM", str(pid)])
    if _awaited(as_user, pid, socket, TERM_WAIT):
        return True
    if _is_agent(as_user, pid, socket) is True:
        _run(as_user, ["kill", "-KILL", str(pid)])
    return _awaited(as_user, pid, socket, KILL_WAIT)


def stop(as_user: AsUser, where: Path, under: Path) -> bool:
    """End the agent a start left in `where` (a placement's `directory`) and remove the
    directory with its socket; whether anything was there. The recorded pid is ended only
    while its command line is that agent's (`_end`), and the directory goes only once it is
    gone for certain: else Unavailable, and the directory stays with its pid file, so a later
    stop finds the agent again and no start puts a second one beside it. `under`: the agents'
    files, which the pid's file is read below without following a link.

    Only a directory that was listed and holds no pid file means "no agent recorded". A
    directory that cannot be listed, a pid file that cannot be read, and one that holds no
    pid are all "not known": Unavailable, and everything stays as it is."""
    if not _directory_there(as_user, where):
        return False
    pid = _recorded_pid(as_user, where, under)
    if pid is not None and not _end(as_user, pid, where / SOCKET):
        raise Unavailable(
            f"the ssh-agent {pid} of {where} could not be seen to end (a TERM, then a "
            "KILL); its directory stays until it is gone"
        )
    as_user.remove_tree(where)
    return True


def _directory_there(as_user: AsUser, where: Path) -> bool:
    """Whether the agent's directory `where` is there, by the one probe that answers yes, no
    or nothing (`AsUser.there`): a call on the agents' side that failed, and a directory on
    the way that cannot be searched, are no answer, never "not there". OSError then: not
    known."""
    there = as_user.there(where)
    if there is None:
        raise OSError(f"the agents' side gave no answer about {where}")
    return there


def _recorded_pid(as_user: AsUser, where: Path, under: Path) -> int | None:
    """The pid in the pid file of the agent's directory `where`; None when the directory,
    listed, holds no such file: no agent is recorded. Unavailable when that is not known: the
    directory cannot be listed, the file is no plain file, cannot be read (an error, a call on
    the agents' side that failed or did not end, more than 32 bytes) or holds no pid. The
    last cannot mend itself: its text says what an operator does."""
    try:
        names = dict(as_user.entries(where, 1))
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable(
            f"the agent's directory {where} could not be listed ({type(exc).__name__}); it "
            "stays as it is"
        ) from None
    if PID not in names:
        return None
    try:
        if names[PID] != "f":
            raise OSError("no plain file")
        data = as_user.read_whole(where / PID, 32, under=under)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable(
            f"the pid file of the agent's directory {where} could not be read "
            f"({type(exc).__name__}); the directory stays as it is"
        ) from None
    recorded = data.decode("ascii", "replace").strip()
    if not (recorded.isascii() and recorded.isdigit() and 1 < int(recorded) < 2**31):
        raise Unavailable(
            f"the pid file of the agent's directory {where} holds no pid ({len(data)} bytes), "
            "so the agent it stood for cannot be found: the directory stays. End an "
            f"`ssh-agent -a {where / SOCKET}` of the agents' user by hand if one runs, then "
            "remove the directory"
        )
    return int(recorded)


def start(
    as_user: AsUser, where: Path, under: Path, material: KeyMaterial,
    loader: Callable[[AsUser, Path, str], None] = load_key, path: str | None = None,
) -> str:  # fmt: skip
    """An agent for one placement in `where`, holding `material`'s key: the fingerprint of
    that key. A former start's agent is ended first; while one cannot be seen to end, no new
    one is started (`stop`'s Unavailable). On any failure the agent is ended, the directory
    removed and Unavailable raised with the step that failed, never the key. `path`: the
    agents' PATH (`agent_path`), on which `ssh-agent` and `ssh-add` are looked for before
    anything is made (`tools`)."""
    socket = where / SOCKET
    wrong = path_problem(socket)
    if wrong is not None:
        raise Unavailable(wrong)
    # What a call on the agents' side can raise: OSError, and subprocess's own errors (a
    # call through sudo that does not end in time is a TimeoutExpired, no OSError).
    try:
        stop(as_user, where, under)  # its own Unavailable leaves here: nothing new to forget
    except OSError as exc:
        raise Unavailable(f"a former agent's directory could not be removed ({exc})") from None
    except subprocess.SubprocessError as exc:
        raise Unavailable(
            f"a former agent's directory could not be removed ({type(exc).__name__})"
        ) from None
    agent, add, on = tools(as_user, path)  # Unavailable before anything is made
    pid: int | None = None
    try:
        as_user.mkdir(where)
        as_user.tighten(where)
        begun = _run(as_user, [agent, "-s", "-a", str(socket)], {"PATH": on})
        found = _AGENT_PID.search(begun.stdout) if begun is not None else None
        if begun is None or begun.returncode != 0 or found is None:
            code = "no answer" if begun is None else f"exit {begun.returncode}"
            raise Unavailable(f"ssh-agent did not start ({code})")
        pid = int(found.group(1))
        as_user.write(where / PID, f"{pid}\n")
        if loader is load_key:
            load_key(as_user, socket, material.key, add, on)
        else:
            loader(as_user, socket, material.key)
        return fingerprint(as_user, socket, add, on)
    except Unavailable:
        _forget(as_user, where, under, pid)
        raise
    except OSError as exc:
        _forget(as_user, where, under, pid)
        raise Unavailable(f"the agent's directory could not be set up ({exc})") from None
    except subprocess.SubprocessError as exc:
        _forget(as_user, where, under, pid)
        raise Unavailable(
            f"the agent's directory could not be set up ({type(exc).__name__})"
        ) from None


def _forget(as_user: AsUser, where: Path, under: Path, pid: int | None) -> None:
    """Nothing half-started stays: the agent this start began is ended by the pid it printed
    (its file may not be written yet), then the directory goes, unless that agent cannot be
    seen to end: then the directory stays, with the pid written if it can be, for a later
    stop. Best effort: the failure that led here is what is said."""
    try:
        if pid is not None and pid > 1 and not _end(as_user, pid, where / SOCKET):
            as_user.write(where / PID, f"{pid}\n")
            return
        stop(as_user, where, under)
    except (OSError, subprocess.SubprocessError, Unavailable):
        pass
