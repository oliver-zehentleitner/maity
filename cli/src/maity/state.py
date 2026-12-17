"""Per-clone state: where the session credential and the local state live.

Layout (see cli/context/credentials.md for why):

    <git common dir>/maity/          mode 0700
        credential                   mode 0600, the session credential and nothing else
        state.json                   mode 0600, hub URL, project, identity, event cursor

`MAITY_STATE_DIR` overrides the directory. The other places it can be:

- under a runner placement, the runner's clone's `.git/maity` (`resolve_state_dir`);
- joined outside a clone, `$XDG_STATE_HOME/maity/<hub host>/<handle>[#<instance>]`,
  `~/.local/state` by default (`identity_dir`, `commands.join._instance_dir`);
- a credential its directory refused after the exchange, `<state home>/maity/rescued-*`,
  else `maity-rescued-*` in the system's temporary directory (`rescue_credential`).

Nothing in this module prints, logs or puts the credential into an exception message.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import shlex
import stat
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, SupportsIndex

from maity import clonecheck, proc, winacl

STATE_DIR_ENV = "MAITY_STATE_DIR"
CREDENTIAL_FILE = "credential"
STATE_FILE = "state.json"
# Windows refuses to replace a file another process holds open for that moment: a second maity
# reading state.json, a virus scanner. POSIX has no such moment, and its refusal is meant.
REPLACE_TRIES = 20 if sys.platform == "win32" else 1
REPLACE_PAUSE = 0.05


class StateError(Exception):
    """The state directory or a file in it cannot be used as it is."""


class NotInClone(StateError):
    """`resolve_state_dir` found no clone: git failed, and no `.git` lies in the directory or
    above it up to a ceiling (`_inside_a_clone`). Every other reason it cannot name the state
    directory (git missing, a runner's clone it cannot place, git failing in a clone) stays a
    plain `StateError`, so a caller that acts only outside a clone catches this one alone."""


class NoGit(StateError):
    """`resolve_state_dir` could not run git (missing, or no answer in time), so whether the
    directory is in a clone is not known. Apart from `NotInClone` and from a runner's clone it
    cannot place (a plain `StateError`), so a caller decides on each."""


class Secret:
    """A value that refuses to be printed.

    `str()`, `repr()` and f-strings show a placeholder; the value is reachable only through
    `reveal()`, which is called where a request is built and nowhere else.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __reduce_ex__(self, protocol: SupportsIndex) -> tuple[Any, ...]:
        raise TypeError("a Secret cannot be pickled or copied")


def resolve_state_dir(cwd: Path | None = None) -> Path:
    """Return the state directory for the clone `cwd` belongs to.

    `MAITY_STATE_DIR` wins. Under the runner, the runner's clone's `.git/maity`. Otherwise
    the Git common directory of the clone (shared by its worktrees) plus `maity/`. Outside a
    Git clone, refuse: a home-level fallback would merge every agent profile on a shared
    home into one identity.
    """
    override = os.environ.get(STATE_DIR_ENV)
    if override:  # the last part stays as named: a link there is refused, never followed
        named = Path(override).expanduser()
        return named.resolve() if named.name in ("", "..") else named.parent.resolve() / named.name
    try:
        placed = clonecheck.placement_root(cwd)
    except clonecheck.Refused as exc:
        raise StateError(f"the runner's clone is unknown: {exc}") from None
    if placed is not None:  # without git: the check may refuse the clone, and git under the
        return placed / ".git" / "maity"  # runner reads a repository of maity's own
    base = cwd or Path.cwd()
    try:
        result = proc.git(base, "rev-parse", "--git-common-dir")
    except proc.ToolRefused as exc:  # a clone the runner's checks refuse: not a missing git
        raise StateError(f"{exc}; set {STATE_DIR_ENV} to a directory") from exc
    except proc.ToolError as exc:
        raise NoGit(f"{exc}; set {STATE_DIR_ENV} to a directory") from exc
    if result.returncode != 0:
        if _inside_a_clone(base):  # git failed to read a clone: its state may name a hub
            raise StateError(
                f"git cannot read the clone {base} is in (git rev-parse exit "
                f"{result.returncode}); set {STATE_DIR_ENV} to a directory"
            )
        raise NotInClone(not_in_clone(base))
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = base / common
    return common.resolve() / "maity"


def _inside_a_clone(start: Path) -> bool:
    """Whether `start` is in a clone, decided without git: after git failed there, its exit
    code alone does not tell a directory outside every clone from a clone git cannot read,
    and its message is in the user's language. `GIT_DIR` or `GIT_COMMON_DIR` set names a
    repository wherever `start` is. Otherwise a `.git` entry of any kind (directory, a
    worktree's file, a link, not followed) in `start` or a directory above it, looking as git
    does: not up into a `GIT_CEILING_DIRECTORIES` entry that lies above `start`, and up to the
    root at most. It looks across file systems, where git stops: a `.git` found there counts."""
    if "GIT_DIR" in os.environ or "GIT_COMMON_DIR" in os.environ:
        return True
    current = os.path.realpath(start)
    ceilings: set[str] = set()
    resolve = True  # git: an empty entry means the entries after it are used unresolved
    for entry in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep):
        if not entry:
            resolve = False
        elif os.path.isabs(entry):
            path = os.path.realpath(entry) if resolve else os.path.normpath(entry)
            ceilings.add(os.path.normcase(path))
    while True:
        try:
            os.lstat(os.path.join(current, ".git"))
            return True
        except FileNotFoundError:
            pass
        except OSError:  # there but not readable, or a part of the path that is no directory
            return True
        parent = os.path.dirname(current)
        if parent == current or os.path.normcase(parent) in ceilings:
            return False
        current = parent


# How many joined directories the refusal outside a clone names before `… <n> more`.
LISTED_IDENTITIES = 5


def not_in_clone(base: Path) -> str:
    """The refusal outside a clone, naming a directory that exists (cli/context/credentials.md,
    "Outside a clone the refusal names the joined directory"): the one a join outside a clone
    used when there is exactly one, else the ones there are, else where a join puts it. Never
    used on its own: one home may hold several agents, and the one that asks may be another."""
    lead = f"{base} is not inside a Git clone, and maity keeps an agent's credential in its clone. "
    found = joined_identities()
    if len(found) == 1:
        return (
            f"{lead}One agent joined outside a clone on this machine, and its identity is in "
            f"{found[0]}. If that is this agent, set it for every maity command: "
            f"{state_dir_use(found[0])}"
        )
    if found:
        shown = ", ".join(str(path) for path in found[:LISTED_IDENTITIES])
        more = len(found) - LISTED_IDENTITIES
        return (
            f"{lead}Agents joined outside a clone on this machine keep their identity in a "
            f"directory each: {shown}{f', … {more} more' if more > 0 else ''}. Set this agent's "
            f"own for every maity command, e.g. {state_dir_use(found[0])}"
        )
    layout = ("<hub host>", "<agent-handle>")
    return (
        f"{lead}Run maity from the clone the agent works in. Without one, `maity join` keeps "
        f"the identity in {_state_home().joinpath('maity', *layout)} and "
        "prints the line that sets it for every later command; no agent has joined outside a "
        f"clone on this machine yet. A directory of your choosing is set the same way, e.g. "
        f"`{state_dir_example(*layout)}` (one directory per agent identity, never shared)"
    )


# Every character PowerShell reads as a single quote: the ASCII one and U+2018, U+2019,
# U+201A, U+201B. Each ends a single-quoted string, and doubled stands for itself.
POWERSHELL_SINGLE_QUOTES = "'‘’‚‛"


def state_dir_line(directory: Path) -> str:
    """The line that sets `directory` as the state directory, in the shell of this system."""
    if sys.platform == "win32":
        quoted = "".join(ch * 2 if ch in POWERSHELL_SINGLE_QUOTES else ch for ch in str(directory))
        return f"$env:{STATE_DIR_ENV} = '{quoted}'"
    return f"export {STATE_DIR_ENV}={shlex.quote(str(directory))}"


def state_dir_use(directory: Path) -> str:
    """`state_dir_line` in backticks, and on POSIX the per-command form for a harness whose
    shell forgets an export between two tool calls."""
    line = f"`{state_dir_line(directory)}`"
    if sys.platform == "win32":
        return line
    return (
        f"{line}, or where each command runs in a new shell, start every maity command with "
        "it, e.g. "
        f"`{STATE_DIR_ENV}={shlex.quote(str(directory))} maity resume`"
    )


def joined_identities() -> list[Path]:
    """The directories under the state home that hold a credential: `<host>/<handle>` and
    `<host>/<handle>#<instance>` as a join outside a clone makes them, one directly below (a
    rescued credential, or one named by hand). A link is no joined identity here; only a hint
    hangs on this, so a directory it cannot read is left out, not an error."""
    root = _state_home() / "maity"
    found: list[Path] = []
    for entry in _subdirs(root):
        if _holds_credential(entry):
            found.append(entry)
        else:
            found += [inner for inner in _subdirs(entry) if _holds_credential(inner)]
    return found


def named_identity_dir() -> Path | None:
    """The directory `MAITY_STATE_DIR` names, as `resolve_state_dir` gives it, when it has the
    shape a join outside a clone derives (`identity_dir`): exactly one level below a host
    directory of the state home's `maity/`. None for anything else: no variable, a clone's
    directory, a path elsewhere, or a link at the host level, at `maity/` or at the directory
    itself (resolved above the state home, as `_state_home` is, never below it)."""
    override = os.environ.get(STATE_DIR_ENV)
    if not override:
        return None
    raw = Path(override).expanduser().absolute()
    if raw.name in ("", ".", "..") or ".." in raw.parts:
        return None
    try:
        if raw.is_symlink() or raw.parent.is_symlink() or raw.parent.parent.is_symlink():
            return None
    except OSError:
        return None
    current = raw.parent.resolve() / raw.name
    if current.parent.parent != _state_home() / "maity":
        return None
    return current


def newer_identity() -> Path | None:
    """After the hub answered `credential_revoked`: a directory beside the one
    `MAITY_STATE_DIR` names, of the same hub and handle as a join outside a clone derives them
    (`<host>/<handle>` and `<host>/<handle>#<instance>`), whose credential is newer than this
    one's; the newest of them, or None. Only for a derived directory (one level below a host
    directory of the state home); a clone's directory, or one the user named elsewhere, has
    no siblings of this kind. Read from modification times alone, no call: only a hint hangs
    on it, so what it cannot read counts as no newer identity (cli/context/credentials.md,
    "A join outside a clone takes over a derived directory whose credential is revoked")."""
    current = named_identity_dir()
    if current is None:
        return None
    handle = current.name.split("#", 1)[0]
    if not handle or not _holds_credential(current):  # a link in its place is no identity
        return None
    try:
        own = os.lstat(credential_path(current)).st_mtime_ns
    except OSError:
        return None
    newest: tuple[int, Path] | None = None
    for entry in _subdirs(current.parent):
        if entry.name == current.name or entry.name.split("#", 1)[0] != handle:
            continue
        if not _holds_credential(entry):
            continue
        try:
            made = os.lstat(credential_path(entry)).st_mtime_ns
        except OSError:
            continue
        if made > own and (newest is None or made > newest[0]):
            newest = (made, entry)
    return newest[1] if newest else None


def _subdirs(directory: Path) -> list[Path]:
    """The directories in `directory`, sorted, no link among them; none when it can't be read."""
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return []
    return [e for e in entries if not e.is_symlink() and e.is_dir()]


def state_dir_example(*names: str) -> str:
    """The line that sets a state directory of an agent's own below the state home's `maity`,
    by `state_dir_line`: one root and one quoting rule for every directory a message names."""
    return state_dir_line(_state_home().joinpath("maity", *names))


def identity_dir(hub_host: str, handle: str) -> Path:
    """The state directory `maity join` gives an agent outside a Git clone (context/join.md):
    one per identity, `$XDG_STATE_HOME/maity/<hub host>/<handle>`, `~/.local/state` by
    default. Both parts come checked: `hub_host` from a parsed URL, `handle` by its pattern."""
    return _state_home() / "maity" / host_dir(hub_host) / handle


def host_dir(hub_host: str) -> str:
    """A hub's host as a directory name. A port's colon is no part of a Windows file name."""
    return hub_host.replace(":", "_") if sys.platform == "win32" else hub_host


def other_hub_hosts(hub_host: str) -> list[str]:
    """The hosts other than `hub_host` that hold a joined identity under the state home: in
    `<host>/<handle>`, as a join derives it, or directly below as `join` recommends, where its
    `state.json` names the hub. An identity elsewhere isn't seen from here."""
    root = _state_home() / "maity"
    hosts: set[str] = set()
    for entry in _subdirs(root):
        if _holds_credential(entry):
            hosts.add(host_dir(_hub_host_of(entry)))
        elif any(_holds_credential(identity) for identity in _subdirs(entry)):
            hosts.add(entry.name)
    return sorted(hosts - {host_dir(hub_host), ""})


def _holds_credential(state_dir: Path) -> bool:
    """`has_credential` for a hint: a linked identity is no joined one here, and one it may not
    read is left out, not an error (review A2980 of #2313)."""
    try:
        return has_credential(state_dir)
    except (StateError, OSError):
        return False


def _hub_host_of(state_dir: Path) -> str:
    """The host of the hub `state_dir` joined, empty when it can't be read: only a hint hangs on
    it, so a broken identity here must not stop a join elsewhere."""
    try:
        hub = load_state(state_dir).get("hub")
    except (StateError, OSError):
        return ""
    return urllib.parse.urlsplit(hub).netloc.lower() if isinstance(hub, str) else ""


def _state_home() -> Path:
    """`$XDG_STATE_HOME`, else `~/.local/state`; `%LOCALAPPDATA%` on Windows, where that is the
    place for it and sits inside the user's own profile."""
    root = os.environ.get("XDG_STATE_HOME")
    if not root and sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA")
    root = root or str(Path.home() / ".local" / "state")
    return Path(root).expanduser().resolve()


def make_private(directory: Path) -> None:
    """Only this user from now on: 0700 exactly, whatever the umask; the private access list
    on Windows (`winacl`), which what is created in it inherits."""
    if sys.platform == "win32":
        winacl.protect(directory)
    else:
        os.chmod(directory, 0o700)


def _ensure_dir(path: Path) -> None:
    """Create the state directory 0700, or accept an existing one only if it is private already.

    A directory the user named (`MAITY_STATE_DIR`) is theirs: it is checked, never chmodded.
    """
    if path.is_symlink() or path.is_dir():  # a link, even a dangling one, is refused there
        check_private(path)
        return
    _make_parents(path)
    path.mkdir(mode=0o700)
    make_private(path)  # mkdir's mode is masked by the umask; this is not


def _make_parents(path: Path) -> None:
    """Create the missing directories above `path`: 0700 on the state home's chain (the state
    home, what is below it and what is above it), else 0755; no umask makes either writable by
    group or others. `mkdir(parents=True)` creates them 0777 minus the umask: under umask 000
    writable by anyone, a parent `check_private` then refuses. Under umask 022 a 0755
    `<state home>/maity` is refused by `secret_once` for the home's environment secret, so a
    join outside a clone warned of a directory it had made itself (cli/context/credentials.md,
    "The directories a join makes on the state home's chain are 0700"). Existing directories
    are left as they are, never chmodded."""
    missing: list[Path] = []
    parent = path.parent
    while parent != parent.parent and not os.path.lexists(parent):
        missing.append(parent)
        parent = parent.parent
    home = _state_home()
    for directory in reversed(missing):
        chain = directory.is_relative_to(home) or home.is_relative_to(directory)
        try:
            directory.mkdir(mode=0o700 if chain else 0o755)  # the umask only takes bits away
        except FileExistsError:  # another process made it in the meantime
            pass


def _atomic_write(path: Path, data: str, private_dir: bool = True) -> None:
    """Write `data` to `path` with mode 0600, never leaving a partly written file behind.

    `private_dir=False` accepts an existing directory as it is (a file without a secret in
    a directory the operator made); a missing one is still created 0700."""
    if private_dir or not path.parent.is_dir():
        _ensure_dir(path.parent)
    _write_temp(path, data, lambda tmp: _replace(tmp, path))


def _write_temp(path: Path, data: str, publish: Callable[[Path], object]) -> None:
    """A new file beside `path` (`.<name>.<random>.tmp`, 0600 as `mkstemp` creates it) holding
    `data`, written out and synced to disk, then handed to `publish`, which puts it in
    `path`'s place (a replace, a link); the directory must exist. One cleanup covers the
    write and `publish`: whatever ends either of them, an interruption included, the file is
    removed before the exception goes on, so nothing written stays beside `path` without
    having been published. Once `publish` has returned the file is its own: nothing is
    removed here."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        publish(tmp)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _replace(tmp: Path, path: Path) -> None:
    for tries_left in range(REPLACE_TRIES - 1, -1, -1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not tries_left:
                raise
            time.sleep(REPLACE_PAUSE)


REVOKE_SESSION = "revoke the session in the dashboard"
# The state directory of another user (after a `sudo maity join`, say) is no way on even once
# the session is revoked: this user needs a directory of its own and a new join.
REVOKE_SESSION_FOREIGN = (
    "revoke the session in the dashboard if others could read it, and give this agent a "
    "directory of its own (MAITY_STATE_DIR) with a new join"
)


def check_private(path: Path, revoke: str = REVOKE_SESSION) -> None:
    """Refuse a file or directory others could reach, the way ssh refuses a loose private key.
    `revoke` is the way out when the file is not yours; for the default, another user's file
    also needs a directory of this user's own (`REVOKE_SESSION_FOREIGN`)."""
    foreign = REVOKE_SESSION_FOREIGN if revoke == REVOKE_SESSION else revoke
    if sys.platform == "win32":
        reach = winacl.reach(path)
        if reach.foreign_owner:
            raise StateError(_foreign(path, reach.foreign_owner, reach.others, foreign))
        if reach.others:
            raise StateError(
                f"{path} is accessible by others ({', '.join(reach.others)}); run "
                f"`{winacl.fix_command(path, winacl.current_user(), reach.others)}` "
                f"if it is yours, or {revoke}"
            )
        return
    st = os.lstat(path)  # never through a link (tsk-ax5wn8f3mjfs)
    if stat.S_ISLNK(st.st_mode):
        raise StateError(_link(path, revoke))
    mode = stat.S_IMODE(st.st_mode)
    loose = st.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    if st.st_uid != os.getuid():
        others = (f"group or others (mode {mode:04o})",) if loose else ()
        raise StateError(_foreign(path, f"uid {st.st_uid}", others, foreign))
    if loose:
        fix = "700" if stat.S_ISDIR(st.st_mode) else "600"
        raise StateError(
            f"{path} is accessible by group or others (mode {mode:04o}); "
            f"run `chmod {fix} {path}` if it is yours, or {revoke}"
        )
    _check_parent(path, foreign)


def _link(path: Path, revoke: str) -> str:
    return f"{path} is a symbolic link; refusing to follow it; {revoke}"


def _check_parent(path: Path, foreign: str) -> None:
    """The directory `path` is in, as it is after any link above it is resolved, by the rule
    of tsk-ax5wn8f3mjfs: refused when anyone can write it and it has no sticky bit (with one,
    as the system's temp directory has, only an entry's owner can rename or remove it), and
    when its group can write it and another user owns it. A group-writable parent of this
    user's own (a clone under umask 002) is accepted, and so is any sticky one: the sticky bit
    keeps group members out as it keeps others out (`/tmp` is root's, mode 1777). POSIX only:
    on Windows `winacl` reads the access list of the path itself."""
    if sys.platform == "win32":
        return
    parent = os.path.realpath(path.parent)
    st = os.stat(parent)
    if st.st_mode & stat.S_ISVTX:
        return
    if st.st_mode & stat.S_IWOTH:
        raise StateError(
            f"{parent}, the directory {path.name} is in, can be written by anyone and has no "
            f"sticky bit (mode {stat.S_IMODE(st.st_mode):04o}); refusing to use {path}; {foreign}"
        )
    if st.st_mode & stat.S_IWGRP and st.st_uid != os.getuid():
        raise StateError(
            f"{parent}, the directory {path.name} is in, belongs to another user "
            f"(uid {st.st_uid}) and its group can write it; refusing to use {path}; {foreign}"
        )


def _foreign(path: Path, owner: str, others: tuple[str, ...], revoke: str) -> str:
    """Another user's file: no fix command, since only its owner or an administrator can
    change it, but the way out and whoever else the file lets in."""
    also = f" and is accessible by {', '.join(others)}" if others else ""
    return f"{path} belongs to another user ({owner}){also}; refusing to use it; {revoke}"


def prepare_for_join(path: Path) -> str | None:
    """Everything that could stop the credential from being written, checked before the
    join's single-use code is spent: the directory exists (created 0700 when missing), an
    empty one of this user's that is open to others is set to 0700 (`tighten_for_join`),
    it is private and ours (`check_private`), and writable. Returns what was tightened, as
    words, or None."""
    if path.is_symlink():  # never followed (tsk-ax5wn8f3mjfs), dangling or not
        raise StateError(_link(path, "give this agent a directory of its own"))
    if not path.exists():
        _make_parents(path)
        path.mkdir(mode=0o700)
        make_private(path)
    was = tighten_for_join(path)
    check_private(path, revoke="give this agent a directory of its own")
    if not os.access(path, os.W_OK | os.X_OK):
        raise StateError(f"{path} is not writable; give this agent a directory it can write")
    return was


def rescue_credential(value: Secret) -> Path:
    """Where a credential goes when its directory refused it after the exchange: a new
    private directory under the home, so a spent join is never lost (the code works once)."""
    try:
        root = _state_home() / "maity"
        _make_parents(root)
        root.mkdir(mode=0o700, exist_ok=True)
        rescue = Path(tempfile.mkdtemp(prefix="rescued-", dir=root))  # mkdtemp: 0700
    except OSError:  # the home itself may be what refused: the system's temp directory
        rescue = Path(tempfile.mkdtemp(prefix="maity-rescued-"))
    make_private(rescue)
    return write_credential(rescue, value)


def tighten_for_join(path: Path) -> str | None:
    """Before a join: an empty state directory of this user that is open to group or
    others is made private, as it would have been created. Returns what was done, as words,
    or None when nothing changed. A directory with anything in it (a credential, or a home
    someone named by mistake), or another user's, is left to `check_private` and its
    refusal, and so is a link: nothing is changed through one."""
    if path.is_symlink() or not path.is_dir() or next(path.iterdir(), None) is not None:
        return None
    if sys.platform == "win32":
        reach = winacl.reach(path)
        if reach.foreign_owner or not reach.others:
            return None
        winacl.protect(path)
        return f"limited {path} to this user (it was open to {', '.join(reach.others)})"
    st = path.stat()
    if st.st_uid != os.getuid() or not st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        return None
    os.chmod(path, 0o700)
    return f"set {path} to mode 0700 (it was {stat.S_IMODE(st.st_mode):04o})"


def write_file(path: Path, text: str) -> Path:
    """Write a file 0600 that holds no secret (the runner's configuration); its directory
    is created 0700 when missing and taken as it is otherwise."""
    _atomic_write(path, text, private_dir=False)
    return path


def secret_once(path: Path) -> str:
    """A random secret kept in `path` (0600, its directory 0700): created on first use, by
    exactly one of two processes that race for it, and read back afterwards. Refused like a
    credential when others can reach it."""
    if not path.exists():
        _ensure_dir(path.parent)

        def link(tmp: Path) -> None:
            try:
                os.link(tmp, path)  # fails when another process was first: theirs stands
            except FileExistsError:
                pass
            tmp.unlink(missing_ok=True)  # always: `_write_temp` removes it on any other end

        _write_temp(path, secrets.token_hex(32) + "\n", link)
    check_private(path, "delete it, and a new one is made")
    value = path.read_text(encoding="utf-8").strip()
    if len(value) < 32:
        raise StateError(f"{path} does not hold a secret; delete it, and a new one is made")
    return value


def credential_path(state_dir: Path) -> Path:
    return state_dir / CREDENTIAL_FILE


def has_credential(state_dir: Path) -> bool:
    """Whether the clone holds a credential; a link in its place is refused (a StateError),
    not taken for absence, as `read_credential` refuses it (tsk-ax5wn8f3mjfs)."""
    path = credential_path(state_dir)
    _refuse_links(state_dir, path)
    return path.is_file()


def write_credential(state_dir: Path, value: Secret) -> Path:
    """Store the session credential, byte for byte, without a trailing newline.

    The same file the page-driven join writes with `curl -o` (docs/api.md §3.3), so a curl
    config built from it with `cat` stays valid. Returns the path, never the value.
    """
    path = credential_path(state_dir)
    _atomic_write(path, _stored_text(value))
    return path


def _stored_text(value: Secret) -> str:
    """The text `write_credential` puts in the credential file for `value`."""
    text = value.reveal().strip()
    if not text or any(ch.isspace() for ch in text):
        raise StateError("refusing to store an empty credential or one containing whitespace")
    return text


def written_fingerprint(value: Secret) -> str:
    """The fingerprint `credential_fingerprint` reads from the file `write_credential` writes
    for `value`, taken from `value` itself: a join marks its state.json with the credential it
    exchanged, never with whatever file a writer without the lock put there meanwhile
    (review A3031 of #2324). No value is returned, only the digest."""
    return _fingerprint(_stored_text(value).encode("utf-8"))


def _fingerprint(data: bytes) -> str:
    """The digest of a credential's bytes: one function for a file and for a given value."""
    return hashlib.sha256(data).hexdigest()


JOIN_LOCK_FILE = "join.lock"  # in the state directory; never removed, so never raced over


@contextlib.contextmanager
def join_lock(state_dir: Path) -> Iterator[None]:
    """Hold the exclusive join lock of `state_dir` (prepared, so private and ours): every
    `maity join` takes it for the last check of the directory and the writes of the
    credential, `state.json` and the dropped packets, so no two joins interleave there
    (review 3zuk of #2324). The file is made 0600 inside the directory, never through a link,
    and must be a regular file. `flock` on POSIX, blocking; `msvcrt.locking` on Windows, which
    gives up after about ten seconds with an OSError. A writer that takes no lock (an older
    CLI, a hand-run `curl -o`) is not held off (cli/context/credentials.md)."""
    path = state_dir / JOIN_LOCK_FILE
    _refuse_links(state_dir, path)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StateError(f"{path} is no regular file; delete it and join again")
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextlib.contextmanager
def read_lock(state_dir: Path) -> Iterator[bool]:
    """Hold `state_dir`'s join lock for reading, so a command's start reads the credential and
    `state.json` of one join, never the credential of a join still writing beside the state of
    the one before (review 9bnr R4 of #2324). Opened read-only and never created, so a
    read-only state directory (0500, files 0400) starts as before: a shared `flock` on POSIX;
    on Windows `msvcrt.locking` on the same read-only descriptor, which locks exclusively, so
    two starts wait for each other for the moment of their reads; it gives up after about ten
    seconds, so it is tried once more before a StateError (a join holds the lock only while
    it writes, never across a call). Yields whether the lock is held: False when there is no
    lock file, which a lock-aware join makes before it writes and never removes, so the caller
    reads again under the lock if one appeared meanwhile (cli/context/credentials.md)."""
    path = state_dir / JOIN_LOCK_FILE
    _refuse_links(state_dir, path)
    # O_NONBLOCK: a FIFO there would hang the open; it opens and the S_ISREG check refuses it.
    # `flock` ignores O_NONBLOCK, so the shared lock below still waits for a join (9bnr R5).
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        yield False
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StateError(f"{path} is no regular file; delete it and join again")
        if sys.platform == "win32":
            import msvcrt

            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            except OSError:  # a join writes for a moment; ten seconds more, then refused
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                except OSError as exc:
                    raise StateError(
                        f"{state_dir} stayed locked by a join for twenty seconds ({exc}); "
                        "run the command again"
                    ) from None
            try:
                yield True
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_SH)
            try:
                yield True
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def has_join_lock(state_dir: Path) -> bool:
    """Whether `state_dir` holds the join lock file (`read_lock`)."""
    return os.path.lexists(state_dir / JOIN_LOCK_FILE)


CREDENTIAL_FINGERPRINT_MAX = 4096  # bytes of a credential file read for its fingerprint


def credential_fingerprint(state_dir: Path) -> str | None:
    """The SHA-256 of the bytes in `state_dir`'s credential file, opened without following a
    link (where the system can) and checked as a regular file through that descriptor; None
    when it is missing, a link, no regular file, too long, or cannot be read. A join that
    proved this credential revoked compares it again right before replacing the file, so a
    live credential a concurrent join wrote meanwhile is never overwritten (tsk-1cqakrbqsg61,
    cli/context/credentials.md). No value is returned, only the digest."""
    path = credential_path(state_dir)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    try:
        if path.is_symlink() or state_dir.is_symlink():
            return None
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > CREDENTIAL_FINGERPRINT_MAX:
            return None
        data = os.read(fd, CREDENTIAL_FINGERPRINT_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > CREDENTIAL_FINGERPRINT_MAX:
        return None
    return _fingerprint(data)


def _refuse_links(*paths: Path) -> None:
    """Refuse each of `paths` that is a link, dangling or not, before a missing file is taken
    for absence: `is_file()` follows a link, and calls a dangling one missing
    (tsk-ax5wn8f3mjfs)."""
    for path in paths:
        if path.is_symlink():
            raise StateError(_link(path, REVOKE_SESSION))


def read_credential(state_dir: Path) -> Secret:
    path = credential_path(state_dir)
    _refuse_links(state_dir, path)
    if not path.is_file():
        raise StateError(f"no session credential in {state_dir}; run `maity join` first")
    check_private(state_dir)
    check_private(path)
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise StateError(f"{path} is empty; run `maity join` again")
    return Secret(value)


PLACED_STATE_MAX = 1024 * 1024  # bytes of state.json read through a descriptor
PLACED_CREDENTIAL_MAX = 4096


def read_placed(top: int) -> tuple[dict[str, Any], Secret]:
    """The state and the session credential of a runner's clone, read through `top`, the
    clone's `.git` as `clonecheck.opened_clone` checked it (review A1738 of #2054): `maity/`
    opened from that descriptor and each file from `maity/`'s, none through a link; each a
    regular file of this user's with no other hard link, of a bounded size; the directory and
    both files reachable by nobody else. No name is looked up twice, so nothing swapped in
    after the check is read. POSIX only: StateError where descriptors cannot be walked."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if sys.platform == "win32" or not nofollow or os.open not in os.supports_dir_fd:
        raise StateError("this system cannot read a placement's state through its descriptor")
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | nofollow | getattr(os, "O_CLOEXEC", 0)
        folder = os.open("maity", flags, dir_fd=top)
    except OSError as exc:
        raise StateError(f"the placement's .git/maity cannot be opened ({exc})") from None
    try:
        _private_fd(folder, "the placement's .git/maity", directory=True)
        state_bytes = _read_placed_file(folder, STATE_FILE, PLACED_STATE_MAX)
        credential = _read_placed_file(folder, CREDENTIAL_FILE, PLACED_CREDENTIAL_MAX)
    finally:
        os.close(folder)
    try:
        data = json.loads(state_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise StateError(f"the placement's {STATE_FILE} is not valid JSON") from None
    if not isinstance(data, dict):
        raise StateError(f"the placement's {STATE_FILE} does not hold a JSON object")
    value = credential.decode("utf-8", "replace").strip()
    if not value:
        raise StateError("the placement's credential is empty; run `maity join` again")
    return data, Secret(value)


def _read_placed_file(folder: int, name: str, limit: int) -> bytes:
    """`name` in the directory `folder`, opened without following a link and without waiting
    (a FIFO with no writer would block an open forever, review A1758 of #2054), read through
    that descriptor alone after `_private_fd` passed it as a regular file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(name, flags, dir_fd=folder)
    except OSError as exc:
        raise StateError(f"the placement's {name} cannot be opened ({exc})") from None
    try:
        size = _private_fd(fd, f"the placement's {name}", directory=False)
        if size > limit:
            raise StateError(f"the placement's {name} is over {limit} bytes")
        chunks: list[bytes] = []
        while chunk := os.read(fd, limit + 1 - sum(map(len, chunks))):
            chunks.append(chunk)
            if sum(map(len, chunks)) > limit:
                raise StateError(f"the placement's {name} is over {limit} bytes")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _private_fd(fd: int, what: str, directory: bool) -> int:
    """Refused unless the open `fd` is a directory (or a regular file with one link) of this
    user's that group and others cannot reach, as check_private asks of a path; its size."""
    if sys.platform == "win32":  # read_placed refuses there first; no POSIX owner to compare
        raise StateError(f"{what} cannot be checked on this system")
    st = os.fstat(fd)
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
    if not kind:
        raise StateError(f"{what} is not a {'directory' if directory else 'regular file'}")
    if st.st_uid != os.getuid():
        raise StateError(f"{what} belongs to another user (uid {st.st_uid}); refusing to use it")
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise StateError(f"{what} is accessible by group or others")
    if not directory and st.st_nlink != 1:
        raise StateError(f"{what} has other hard links")
    return st.st_size


def load_state(state_dir: Path, name: str = STATE_FILE) -> dict[str, Any]:
    path = state_dir / name
    _refuse_links(state_dir, path)
    if not path.is_file():
        return {}
    check_private(state_dir)
    check_private(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StateError(f"{path} is not valid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise StateError(f"{path} does not hold a JSON object")
    return data


def state_text(data: dict[str, Any]) -> str:
    """The exact text `save_state` writes for `data`."""
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def holds_state_text(state_dir: Path, text: str, name: str = STATE_FILE) -> bool:
    """Whether the state file `name` holds exactly `text` now, byte for byte, as `save_state`
    writes it. Opened without following a link (where the system can) and without waiting,
    then checked through that descriptor, as `credential_fingerprint` does: a regular file with
    one link, of this user's, that group and others cannot reach (what `load_state` asks of
    it). False on any doubt (missing, a link, no regular file, another size, a failed read), so
    a caller that skips a write on True writes in every other case."""
    path = state_dir / name
    want = text.encode("utf-8")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    try:
        if path.is_symlink():
            return False
        fd = os.open(path, flags)
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(want):
            return False
        if sys.platform != "win32" and (
            info.st_uid != os.getuid() or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
        ):
            return False
        chunks: list[bytes] = []
        while chunk := os.read(fd, len(want) + 1 - sum(map(len, chunks))):
            chunks.append(chunk)
            if sum(map(len, chunks)) > len(want):
                return False
    except OSError:
        return False
    finally:
        os.close(fd)
    return b"".join(chunks) == want


def save_state(state_dir: Path, data: dict[str, Any], name: str = STATE_FILE) -> Path:
    path = state_dir / name
    _atomic_write(path, state_text(data))
    return path
