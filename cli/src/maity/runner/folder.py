"""A workspace folder's check (§15.3, §15.5), the part the supervised loop runs on the agents'
side before each run. The runner (`maity_runner.workspace`) runs the same check before a start,
through the agents' user it reaches; both read the folder through the one `_FOLDER` listing.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

REPO = "repo"
TIMEOUT = 60.0  # as the runner's own commands on the agents' side (maity_runner.asuser)

# How the listing is run: an argv in, its completed process (text) out.
Run = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


class Refused(Exception):
    """The workspace cannot be used: `reason` and `detail` as reported (§15.7). `why` is
    for the runner's own log only, never for the hub: the report carries codes, and a
    tool's message is no code."""

    def __init__(
        self,
        reason: str,
        detail: str | None = None,
        exit_code: int | None = None,
        why: str | None = None,
    ):
        super().__init__(f"{reason}/{detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.exit_code = exit_code
        self.why = why


# One listing of a workspace folder on the agents' side ($1, absolute): its physical path, its
# entries (names only, hidden ones included), what REPO is, and each directory from its parent
# up to `/` that has an entry `.git`, a dangling link included. NUL-separated records.
_FOLDER = (
    'cd -P -- "$1" || exit 3; printf "real\\t%s\\0" "$(pwd -P)"; '
    'for e in "$1"/* "$1"/.[!.]* "$1"/..?*; do '
    'if [ -e "$e" ] || [ -L "$e" ]; then printf "entry\\t%s\\0" "${e##*/}"; fi; done; '
    'if [ -L "$1/repo" ]; then printf "repo\\tlink\\0"; '
    'elif [ -d "$1/repo" ]; then printf "repo\\tdir\\0"; fi; '
    'p=$(dirname -- "$1"); while :; do '
    'if [ -e "$p/.git" ] || [ -L "$p/.git" ]; then printf "git\\t%s\\0" "$p"; fi; '
    '[ "$p" = / ] && break; p=$(dirname -- "$p"); done'
)


@dataclass(frozen=True)
class Folder:
    """A workspace folder as found: its real path, its entries, whether REPO is a directory
    of its own (not a link), and the directories above it that have a `.git`."""

    real: str
    names: tuple[str, ...]
    repo_dir: bool
    in_repository: tuple[str, ...]


def _here(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """The listing as this process's own user, as the runner's own side runs a command."""
    return subprocess.run(  # noqa: S603 - a fixed template
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        check=False,
    )


def read_folder(path: Path, run: Run | None = None) -> Folder:
    """`path` as the agents' user sees it, through the one `_FOLDER` listing, whoever runs
    it: the supervisor before a start, the loop before each run (`check_folder`). OSError
    when it cannot be read."""
    try:
        done = (run or _here)(["sh", "-c", _FOLDER, "sh", str(path)])
    except subprocess.TimeoutExpired:
        raise OSError(f"listing {path} on the agents' side did not end in time") from None
    if done.returncode != 0:
        raise OSError(f"cannot list {path} on the agents' side")
    real, repo_dir = "", False
    names: list[str] = []
    gits: list[str] = []
    for item in filter(None, done.stdout.split("\0")):
        kind, _, value = item.partition("\t")
        if kind == "real":
            real = value
        elif kind == "entry":
            names.append(value)
        elif kind == "repo":
            repo_dir = value == "dir"
        elif kind == "git":
            gits.append(value)
    return Folder(real, tuple(sorted(names)), repo_dir, tuple(gits))


def check_folder(path: Path, run: Run | None = None) -> None:
    """Before every start in a workspace folder (§15.3, §15.5), by the supervisor, and before
    every run of the supervised loop, as the agents' user: its path is its real path, no
    directory above it up to `/` has an entry `.git`, and it holds nothing but the clone,
    a directory REPO. agy would load what is there or above. `Refused` otherwise, with the
    entries or the directory named for the runner's log only; nothing is deleted."""
    try:
        found = read_folder(path, run)
    except OSError as exc:
        raise Refused("workspace_in_use", "workspace_not_bare", why=str(exc)) from None
    if found.real != str(path):
        why = f"{path} is not its real path ({_printable(found.real)})"
        raise Refused("workspace_in_use", "workspace_in_repository", why=why)
    if found.in_repository:
        where = ", ".join(_printable(d) for d in found.in_repository)
        why = f"{path} lies inside a git work tree: {where} has an entry .git"
        raise Refused("workspace_in_use", "workspace_in_repository", why=why)
    extra = [n for n in found.names if n != REPO or not found.repo_dir]
    if extra or REPO not in found.names:
        why = named(extra) if extra else f"{path} holds no clone {REPO}"
        raise Refused("workspace_in_use", "workspace_not_bare", why=why)


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def listed(names: list[str], limit: int = 20) -> str:
    """Names for one log line: printable, each cut to 100 characters, at most `limit` of them
    and a count of the rest."""
    shown = [_printable(n)[:100] for n in names[:limit]]
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(shown) + more


def named(names: list[str], limit: int = 20) -> str:
    """The entries for the log: names only, printable, at most `limit` of them."""
    return "the workspace folder holds " + listed(names, limit) + f" besides {REPO}"
