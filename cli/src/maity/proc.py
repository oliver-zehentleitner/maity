"""Running git and gh without ever waiting for a person.

An agent's harness may hand the command a terminal. A remote that answers 401 would then make
git or gh prompt for a username and hang until the harness kills it, so prompts are switched off,
stdin is closed, and every call has a timeout.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Literal, overload

# clonecheck imports this module too; neither uses the other at load time, so the two load in
# either order.
from maity import clonecheck, textsafe

TIMEOUT = 30.0
NO_PROMPT = {
    "GIT_TERMINAL_PROMPT": "0",  # git: no username/password prompt
    "GCM_INTERACTIVE": "never",  # Git Credential Manager: no dialog
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "GH_PROMPT_DISABLED": "1",  # gh: no interactive prompt
}


# Every git maity runs itself. A clone holds what an agent wrote: a nested repository it
# registered as a submodule carries its own configuration, which git reads for a plain
# `status` even when the clone's own is pinned. maity runs nothing from either.
# `os.devnull`: `/dev/null` on Windows is a path any user can create under the drive root.
# A directory laid out as a bare repository (HEAD, objects/, refs/, config) can be committed
# inside a work tree; git run in it would take it for the repository and read its `config`
# (`core.sshCommand` and the like). `safe.bareRepository=explicit` makes git refuse a bare
# repository it finds by itself and use one only where `--git-dir`/`GIT_DIR` names it, as the
# runner's placement does (clonecheck.placement_git). Command-line configuration counts as
# protected, so no file in a clone can turn it off. A git older than 2.38 ignores the key, so
# `run` also refuses by itself to start git where its discovery would reach such a directory
# (`bare_layout`), whatever the git.
GIT = (
    "git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
    "-c", "diff.ignoreSubmodules=all", "-c", "safe.bareRepository=explicit",
)  # fmt: skip
# Transports git may use: the ones a forge remote uses, no remote helpers (`ext::`). An
# environment variable, not `-c protocol.allow`: a clone's own
# `protocol.<name>.allow` outranks that, and the variable outranks every configuration.
# A second line: what maity passes to git is checked first (gitfacts).
TRANSPORTS = "https:http:ssh:git:file"


class ToolError(Exception):
    """git or gh is missing, or did not answer in time."""


class ToolRefused(ToolError):
    """Under a runner placement maity refuses to run git here (clonecheck.Refused): not a
    missing tool but a clone or a session the runner's checks do not accept."""


def allowed(transports: str) -> str:
    """`transports`, less any the environment's own `GIT_ALLOW_PROTOCOL` leaves out."""
    given = os.environ.get("GIT_ALLOW_PROTOCOL")
    if given is None:
        return transports
    theirs = set(given.split(":"))
    return ":".join(t for t in transports.split(":") if t in theirs)


def program(name: str, path: str | None = None) -> str | None:
    """The absolute path of `name` on PATH (or on `path`, a search path in PATH's form), or
    None. Only absolute entries count, and never the current directory: Windows would
    otherwise start a `git.exe` lying in the directory maity runs in before the installed
    one. A name with a directory in it is a path the caller chose, used as given: on POSIX
    relative to the command's cwd, on Windows to maity's own current directory (how the OS
    resolves it)."""
    if os.path.isabs(name) or os.path.dirname(name):
        return name
    suffixes = [""]
    if os.name == "nt":
        listed = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep)
        given = os.path.splitext(name)[1].lower()
        suffixes = ([""] if given else []) + [e for e in listed if e and not given]
    searched = os.environ.get("PATH", "") if path is None else path
    for entry in searched.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        for suffix in suffixes:
            candidate = os.path.join(entry, name + suffix)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def search_path() -> str:
    """This process's PATH with only its absolute entries, the ones `program` searches."""
    entries = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(e for e in entries if e and os.path.isabs(e))


def _git_dir_layout(path: Path) -> bool:
    """Whether git might take `path` for a repository directory: a `HEAD` entry beside a
    `commondir` entry, a `refs` directory or an `objects` directory. Wider than git's own test
    on purpose, so it errs towards a refusal: with `commondir` git finds refs and objects in
    the directory that file names, not in `path` (a `HEAD` and a `commondir` are enough), and
    HEAD's content and the kind of each entry are left unread."""
    try:
        return os.path.lexists(path / "HEAD") and (
            os.path.lexists(path / "commondir")
            or (path / "refs").is_dir()
            or (path / "objects").is_dir()
        )
    except OSError:
        return True


def _git_target(cmd: list[str], cwd: Path) -> tuple[Path, bool]:
    """Where git will look for its repository for `cmd` started in `cwd`: the directory after
    every `-C` before the subcommand (each relative to the one before, as git applies them),
    and whether `--git-dir` names the repository there."""
    target, named = cwd, False
    args = iter(cmd[1:])
    for arg in args:
        if arg in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            value = next(args, None)
            if value is None:
                break
            if arg == "-C" and value:
                target = target / value
            named = named or arg == "--git-dir"
        elif arg.startswith("--git-dir="):
            named = True
        elif not arg.startswith("-"):
            break  # the subcommand: what follows is its own
    return target, named


def bare_layout(cwd: Path) -> Path | None:
    """The directory at or above `cwd` that git's discovery would take for a bare repository
    before it reaches a `.git`, or None. Git looks in each directory, from `cwd` upwards, first
    for a `.git` entry and then whether the directory itself is a repository: a directory laid
    out as one and committed inside a work tree is found first when git runs in it or below
    it. A directory named `.git` is a clone's own (a commit cannot carry that name), and
    discovery stops at it as at a `.git` entry."""
    try:
        here = cwd.resolve()
    except (OSError, RuntimeError):
        return None
    for directory in (here, *here.parents):
        if directory.name == ".git" or os.path.lexists(directory / ".git"):
            return None
        if _git_dir_layout(directory):
            return directory
    return None


@overload
def run(
    cmd: list[str],
    cwd: Path,
    timeout: float = ...,
    transports: str = ...,
    *,
    raw: Literal[True],
) -> subprocess.CompletedProcess[bytes]: ...
@overload
def run(
    cmd: list[str],
    cwd: Path,
    timeout: float = ...,
    transports: str = ...,
    *,
    raw: Literal[False] = ...,
) -> subprocess.CompletedProcess[str]: ...
def run(
    cmd: list[str],
    cwd: Path,
    timeout: float = TIMEOUT,
    transports: str = TRANSPORTS,
    *,
    raw: bool = False,
) -> subprocess.CompletedProcess[Any]:
    """`raw`: stdout and stderr come back as the bytes the program wrote, not decoded and with
    no newline translation, for a caller that must see a value exactly as written (a CR or a
    CRLF in it included). `transports`: what git may use, colon-separated; it replaces every
    protocol setting, a caller's narrower `-c protocol.*` included, so such a caller passes its
    own list. A `GIT_ALLOW_PROTOCOL` the operator set narrows it further, never the other way
    round."""
    env = {**os.environ, **NO_PROMPT, "GIT_ALLOW_PROTOCOL": allowed(transports)}
    if cmd[0] != "git":
        return _go(cmd, cwd, timeout, env, None, raw)
    try:
        with clonecheck.placement_git(cwd) as pinned:
            if pinned is None:
                # A placement names its repository (GIT_DIR); here git discovers it, so a
                # bare repository's layout on the way is refused before git starts, also for
                # a git too old for `safe.bareRepository`, from where git will look (`-C`).
                # A GIT_DIR or `--git-dir` the caller gave names the repository itself.
                target, named = _git_target(cmd, cwd)
                found = None if named or "GIT_DIR" in os.environ else bare_layout(target)
                if found is not None:
                    raise ToolRefused(
                        f"maity runs no git here: {textsafe.inline(str(found))} is laid out"
                        " as a bare repository, and git would read its configuration; run"
                        " the command from the clone's root"
                    )
                return _go(cmd, cwd, timeout, env, None, raw)
            kept = {**clonecheck.kept_env(os.environ), **NO_PROMPT}
            placed = {**kept, "GIT_ALLOW_PROTOCOL": allowed(transports), **pinned.env}
            return _go(cmd, cwd, timeout, placed, pinned.git, raw)
    except clonecheck.Refused as exc:
        raise ToolRefused(f"maity runs no git here: {exc}") from None


@overload
def git(
    cwd: Path, *args: str, literal: bool = ..., timeout: float | None = ..., raw: Literal[True]
) -> subprocess.CompletedProcess[bytes]: ...
@overload
def git(
    cwd: Path,
    *args: str,
    literal: bool = ...,
    timeout: float | None = ...,
    raw: Literal[False] = ...,
) -> subprocess.CompletedProcess[str]: ...
def git(
    cwd: Path,
    *args: str,
    literal: bool = False,
    timeout: float | None = None,
    raw: bool = False,
) -> subprocess.CompletedProcess[Any]:
    """maity's own git (`GIT`) with `args`, started in `cwd` through `run`, so the clone check
    and the bare-repository refusal stand on this path as on every other. `literal`: git takes
    every pathspec as the path it names (`--literal-pathspecs`). `timeout`: seconds, else
    `run`'s own. The result comes back as it is, a non-zero exit included: what that means is
    each caller's to say (an answer, an error of its own)."""
    cmd = [*GIT, "--literal-pathspecs", *args] if literal else [*GIT, *args]
    if timeout is None:
        return run(cmd, cwd, raw=True) if raw else run(cmd, cwd)
    return run(cmd, cwd, timeout=timeout, raw=True) if raw else run(cmd, cwd, timeout=timeout)


def _go(
    cmd: list[str],
    cwd: Path,
    timeout: float,
    env: dict[str, str],
    path: str | None,
    raw: bool,
) -> subprocess.CompletedProcess[Any]:
    """`_start`, with `raw` passed on only when it is set, so every other call starts the
    program exactly as before."""
    if raw:
        return _start(cmd, cwd, timeout, env, path, raw=True)
    return _start(cmd, cwd, timeout, env) if path is None else _start(cmd, cwd, timeout, env, path)


def _start(
    cmd: list[str],
    cwd: Path,
    timeout: float,
    env: dict[str, str],
    path: str | None = None,
    *,
    raw: bool = False,
) -> subprocess.CompletedProcess[Any]:
    """`path`: the program to start for `cmd[0]`, when the caller fixed it; else PATH's.
    `raw`: no decoding and no newline translation (text mode turns CRLF and a lone CR into
    LF)."""
    text: dict[str, Any] = (
        {} if raw else {"encoding": "utf-8", "errors": "replace"}
    )  # utf-8: what a file holds is not this machine's locale
    if os.name == "nt":
        # git and gh start programs of their own (ssh, credential helpers): not from cwd either.
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    path = path or program(cmd[0])
    if path is None:
        raise ToolError(f"{cmd[0]} is not installed")
    try:
        return subprocess.run(
            [path, *cmd[1:]],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            **text,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ToolError(f"{cmd[0]} is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"`{' '.join(cmd[:3])}` did not answer within {timeout:.0f}s") from exc
