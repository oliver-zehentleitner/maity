"""A placement's clone (runner design §5.3).

The path is `<workspaces>/<project_id>/<clone>` (§15.5): keyed on the project's fixed id, so a
renamed or transferred project (§6.25) finds its clone again. The path is built from validated
tokens and checked to stay inside `<workspaces>`. Which agent a clone belongs to is the runner's
record in `<state_dir>/workspaces.json`, never a file in the clone, which the agent can write.

For a harness in FOLDER_HARNESSES (`antigravity`) that path is the placement's workspace folder
and the clone is `repo` in it (§15.5): the harness starts in the folder, never in the clone,
whose own harness configuration it would load (cli/context/runner.md). The record names the
layout, and no clone moves between the two.

No git in an existing clone: the agent can write `.git/config` and `.git/hooks`, so any git
command run there by the runner would run the agent's code as the runner. `origin` is read by
parsing `.git/config`, a stale `index.lock` is a stat. The only git the runner runs is
`git clone` into a directory that does not exist yet.

Nothing in a clone is read while the supervisor holds its lock: `owned` reads the runner's own
record only, and `prepare`, in the start task, reads the clone after `clonecheck` found it
plain, the way `AsUser.read` reads every file on the agents' side (limitread).
"""

from __future__ import annotations

import configparser
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import clonecheck, proc, redact, state
from . import config
from .asuser import RUNNER, AsUser
from .scratchop import SCRATCH as SCRATCH  # defined there: it runs with `-I`
from .scratchop import SCRATCH_ID as SCRATCH_ID
from .scratchop import TMP_LEAF as TMP_LEAF
from .scratchop import TOKEN as TOKEN

# A project as the hub names it since the namespace (§6.25): `<owner>/<slug>`.
FULL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}/[a-z0-9][a-z0-9-]{0,62}$")
RECORDS = "workspaces.json"
CLONE_TIMEOUT = 600.0
STALE_LOCK = 600.0
PROTOCOLS = ("https", "ssh")
# The harnesses that start in a workspace folder holding the clone as REPO (§15.5).
FOLDER_HARNESSES = ("antigravity",)
REPO = "repo"
FOLDER, CLONE = "folder", "clone"  # the layouts, as the record names them
# The harnesses whose session is told its scratch and whose sandbox the runner opens for it
# (adapters). opencode keeps its file tools inside the clone, so it gets none.
SCRATCH_HARNESSES = ("stub", "claude-code", "codex", "antigravity")
# agy's sandbox makes the workspace (and the beside-clone `.scratch`) read-only, so its scratch
# cannot sit beside the clone as the others' do; it goes under `/tmp`, the host-shared writable
# location, in a per-user parent `maity-scratch-<uid>` owned 0700 by the user agy runs as, with
# a per-placement leaf inside it (scratchop.tmp_make, cli/context/runner.md).
TMP_SCRATCH_HARNESSES = ("antigravity",)
# The harnesses whose sandbox is told to hide the agy per-user `/tmp` scratch parent from a
# placement that does not own it (claude-code's denyRead/denyWrite, codex's `none`), so one
# placement of a user cannot reach another placement's scratch under that parent (adapters). Only
# these placements are given the parent and have the runner pre-create it (supervisor): agy owns
# it and makes its own, while opencode and stub open no such rule and are given nothing to hide.
TMP_SCRATCH_PARENT_HIDERS = ("claude-code", "codex")
# The hiders that get a short TMPDIR of their own, `tmp` in a leaf under that hidden parent,
# where the scratch's `tmp` leaves no room for a socket (supervisor._tmpdir), the leaf's `tmp`
# re-opened in their sandbox for them alone (adapters). Codex since tsk-0zb9mgzmbwn4 (Codex
# 0.171.0 writes it, live 2026-11-20). Claude Code since tsk-k7svzz2p4v7y: its sandbox writes the
# re-opened `tmp` once the parent is denied for reading only, and a sibling leaf stays out of
# reach under the empty mount of that read deny (Claude Code 2.1.329, live 2026-11-21, probe P4);
# Claude Code's own temp files and socket go in the leaf itself, beside the re-opened `tmp`
# (adapters.own_tmp_env).
OWN_TMPDIR_HARNESSES = ("codex", "claude-code")
# Deliberate: the host-shared writable location is where agy can write. The hijack risk `/tmp`
# carries against other host users is met in scratchop.tmp_make (a per-user parent owned 0700,
# owner-checked, no-follow); it is not met against other placements of the same host user, a
# residual the owner accepts until per-placement agent_user separation (cli/context/runner.md).
TMP_SCRATCH_ROOT = Path("/tmp")  # noqa: S108
_lock = threading.Lock()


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


class CloneRefused(Refused):
    def __init__(self, finding: clonecheck.Finding):
        super().__init__("workspace_in_use", "not_a_plain_clone", why=finding.reason)
        self.finding = finding


def said(text: str) -> str | None:
    """The last line a tool wrote, for the runner's log: printable, at most 300 characters,
    with the userinfo taken out of every URL in it. An https repository URL carries none,
    an ssh one at most a user name, but a redirect or a helper's message could carry more."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    line = "".join(ch if ch.isprintable() else "?" for ch in lines[-1])
    return redact.without_userinfo(line)[:300]


@dataclass(frozen=True)
class Workspace:
    path: Path  # the clone, or for a folder layout the workspace folder that holds it
    project: str
    clone: str
    host: str = ""  # the ssh target; "" on this machine
    folder: bool = False  # `path` is a workspace folder with the clone as REPO in it

    @property
    def key(self) -> str:
        """The record's key: the path, prefixed with the host for a clone on an ssh host."""
        return f"{self.host}:{self.path}" if self.host else str(self.path)

    @property
    def repo(self) -> Path:
        """The clone itself: `path`, or REPO in the workspace folder."""
        return self.path / REPO if self.folder else self.path

    @property
    def layout(self) -> str:
        return FOLDER if self.folder else CLONE

    @property
    def credential(self) -> Path:
        """Where the agent-side CLI keeps the clone's credential (its Git directory)."""
        return self.repo / ".git" / "maity" / state.CREDENTIAL_FILE


def _no_rule_glob(path: Path) -> None:
    """Refuse fail-closed when the resolved `path` carries a character Claude Code's Bash
    permission matcher treats as a wildcard. This path (the clone, or the placement's scratch)
    is embedded literally in the placement's permission rules — the `git -C <clone>` allow and
    its mirrored denies, the Read/Edit/Write roots, the sandbox deny lists (adapters) — so a
    wildcard in it would widen a rule past the clone to other repositories. The configured
    root's raw string is already checked at config parse (config._no_glob), but a root that is a
    symlink to a wildcard path, or a relative or `~` root, carries no wildcard in its raw form
    and only reveals one once resolved; this is the last point before the resolved path reaches
    a rule. The ssh host's path is confined by REMOTE_PATH and never resolved, so it skips this.
    The offending path goes to the runner's log only (`why`), never to the hub (§15.7)."""
    bad = config.rule_glob_chars(str(path))
    if bad:
        raise Refused(
            "workspace_in_use",
            "workspace_unrecorded",
            why=f"the resolved path {path} carries the character(s) {bad} that Claude Code's "
            "permission matcher treats as a wildcard; refusing so no rule widens past the clone",
        )


def scratch_of(
    root: Path, project: str, placement_id: str, host: str = "", former: bool = False
) -> Path:
    """The placement's scratch under `root` (§15.5), built from validated tokens and kept
    inside `root` as a clone's path is (locate): `<root>/.scratch/<project>/<placement id>`,
    under the one holder every Claude Code sandbox denies (scratch_holder_of,
    tsk-c7zzd440x8pn). `former`: the shape before it, `<root>/<project>/.scratch/<placement id>`,
    which a host whose `maity` has no holder op keeps, and which is still measured and removed
    where a placement made it. Not resolved: what is there is the agents' to write, and the
    runner reaches it only from the root down (scratchop)."""
    if not (TOKEN.fullmatch(project) and SCRATCH_ID.fullmatch(placement_id)):
        raise Refused("workspace_in_use", "workspace_unrecorded")
    base = root if host else root.resolve()
    if former:
        path = base / project / SCRATCH / placement_id
    else:
        path = base / SCRATCH / project / placement_id
    if not host:
        _no_rule_glob(path)  # the resolved root feeds the scratch's Read/Edit/Write rules
    return path


def scratch_holder_of(root: Path, host: str = "") -> Path:
    """The holder of every scratch under `root`, `<root>/.scratch` (scratch_of)."""
    return (root if host else root.resolve()) / SCRATCH


def uses_folder(harness_id: str) -> bool:
    """Whether a placement of the harness gets a workspace folder with the clone in it."""
    return harness_id in FOLDER_HARNESSES


def scratch_in_tmp(harness_id: str) -> bool:
    """Whether a placement's scratch sits under `/tmp` (agy), not beside the clone: its sandbox
    makes the beside-clone `.scratch` read-only, so the scratch goes to `/tmp` instead."""
    return harness_id in TMP_SCRATCH_HARNESSES


def hides_tmp_scratch_parent(harness_id: str) -> bool:
    """Whether this harness's sandbox hides the agy per-user `/tmp` scratch parent (the deny/none
    path, TMP_SCRATCH_PARENT_HIDERS). Only such a placement is given the parent to hide and has
    the runner pre-create it; a harness that opens no such rule is given and pre-creates nothing."""
    return harness_id in TMP_SCRATCH_PARENT_HIDERS


def tmp_scratch_of(uid: int, leaf: str) -> Path:
    """The placement's scratch under `/tmp` for a harness whose sandbox cannot write the
    beside-clone `.scratch` (agy): `<TMP_SCRATCH_ROOT resolved>/maity-scratch-<uid>/<leaf>`,
    owned by `uid`, the user the agents run as. `leaf` is a random name the runner chose for
    this placement (not the placement id), recorded so the session and the supervisor find the
    same scratch again; it keeps a user's own placements from colliding and is not a secret. The
    per-user parent, owned 0700 by `uid`, keeps the scratch from other host users; the leaf is
    made fresh per placement and checked owned by `uid` at every level (scratchop.tmp_make). The
    root is resolved — unlike the beside-clone root, which the runner only ever reaches from the
    root down, this path is also recorded for the session's own `--review-file` read, which walks
    it from `/` refusing any symlink on the way, so a `/tmp` that is itself a link (macOS) must be
    resolved before it is recorded."""
    if not TMP_LEAF.fullmatch(leaf):
        raise Refused("workspace_in_use", "workspace_unrecorded")
    return TMP_SCRATCH_ROOT.resolve() / f"maity-scratch-{uid}" / leaf


def locate(root: Path, project: str, clone: str, host: str = "", folder: bool = False) -> Workspace:
    """The clone's path under `root` (for `folder`, the workspace folder's). On an ssh host
    `root` is a remote path, validated by the configuration and never resolved here; the
    tokens cannot leave it either way."""
    if not (TOKEN.fullmatch(project) and TOKEN.fullmatch(clone)):
        raise Refused("workspace_in_use", "workspace_unrecorded")
    if host:
        return Workspace(root / project / clone, project, clone, host, folder)
    base = root.resolve()
    path = (base / project / clone).resolve()
    if path.parent.parent != base:
        raise Refused("workspace_in_use", "workspace_unrecorded")
    # The last check before this clone path reaches a permission rule (ws in adapters): the
    # mandatory per-placement choke point, so every harness's rule use of the resolved clone
    # path is covered here, and the resolved workspaces root it is built under is refused before
    # any rule is written (_no_rule_glob).
    _no_rule_glob(path)
    return Workspace(path, project, clone, folder=folder)


def origin(path: Path, as_user: AsUser = RUNNER) -> str | None:
    """`remote.origin.url` from `.git/config`, parsed, never through git."""
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        data = as_user.read_whole(path / ".git" / "config", clonecheck.CONFIG_MAX, under=path)
        parser.read_string(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, configparser.Error):
        return None
    try:
        return parser.get('remote "origin"', "url")
    except configparser.Error:
        return None


def stale_index_lock(path: Path, now: float | None = None, as_user: AsUser = RUNNER) -> bool:
    if not as_user.direct:
        return False  # a hint only, and the lock's mtime is the agents' user's to read
    lock = path / ".git" / "index.lock"
    try:
        return (now or time.time()) - lock.stat().st_mtime > STALE_LOCK
    except OSError:
        return False


def records(state_dir: Path) -> dict[str, Any]:
    if not state_dir.is_dir():
        return {}
    return state.load_state(state_dir, name=RECORDS)


def record(state_dir: Path, workspace: Workspace, agent: str, placement_id: str) -> None:
    with _lock:
        found = records(state_dir)
        entry: dict[str, Any] = {
            "project": workspace.project,
            "agent": agent,
            "placement_id": placement_id,
            "created_at": int(time.time()),
        }
        if workspace.folder:  # a record without it is a clone, as every record before it
            entry["layout"] = FOLDER
        found[workspace.key] = entry
        state.save_state(state_dir, found, name=RECORDS)


def owned(
    cfg: config.Config, workspace: Workspace, agent: str, placement_id: str | None = None
) -> dict[str, Any]:
    """The runner's record of an existing clone, when it is `agent`'s (or was made for this
    placement, which covers the time between a join and the hub naming the new member) and
    of the workspace's layout; `Refused` otherwise. A path recorded in the other layout is
    not this one: no clone moves between a plain clone and a workspace folder (§15.5).
    Reads the runner's own record only, nothing in the clone."""
    found = records(cfg.state_dir).get(workspace.key)
    if not isinstance(found, dict):
        raise Refused("workspace_in_use", "workspace_unrecorded")
    if found.get("agent") != agent and (
        placement_id is None or found.get("placement_id") != placement_id
    ):
        raise Refused("workspace_in_use", "other_agent")
    if found.get("layout", CLONE) != workspace.layout:
        layout = found.get("layout", CLONE)
        why = f"{workspace.path} is recorded as a {layout}, not a {workspace.layout}"
        raise Refused("workspace_in_use", "workspace_unrecorded", why=why)
    return found


def recorded_layout(record: Any) -> bool:
    """Whether a record names the folder layout."""
    return isinstance(record, dict) and record.get("layout") == FOLDER


def inspect(
    cfg: config.Config,
    workspace: Workspace,
    repository: str,
    agent: str,
    placement_id: str | None = None,
    as_user: AsUser = RUNNER,
) -> dict[str, Any]:
    """`owned`, and then whether the clone is plain (`clonecheck`) and its origin is
    `repository`; `Refused` otherwise. Reads the record, the clone's `.git` listing and its
    `.git/config`: never under the supervisor's lock."""
    found = owned(cfg, workspace, agent, placement_id)
    plain(workspace, as_user)
    url = origin(workspace.repo, as_user)
    if url is None or config.normalise_repository(url) != config.normalise_repository(repository):
        raise Refused("workspace_in_use", "origin_mismatch")
    return found


def plain(workspace: Workspace, as_user: AsUser = RUNNER) -> None:
    """`Refused` when the clone's `.git` is not a plain clone's (clonecheck): an earlier
    session of the agent may have planted what git follows elsewhere (a `commondir`,
    `worktrees/`), so nothing starts in such a clone, and neither the agent nor a person's
    later git in it lands where the plant points (§15.7)."""
    finding = clonecheck.inspection_finding(workspace.repo, as_user)
    if finding is not None:
        raise CloneRefused(finding)


def prepare(
    cfg: config.Config,
    workspace: Workspace,
    repository: str,
    agent: str,
    placement_id: str,
    branch: str | None = None,
    as_user: AsUser = RUNNER,
) -> None:
    """Make sure the clone exists, is plain and belongs to `agent`; clone it when it is
    missing. `Refused` otherwise. `agent` is the agent's id, or its handle before the first
    join. Runs in the start task, never under the supervisor's lock (`inspect`)."""
    if as_user.exists(workspace.repo):
        existing = inspect(cfg, workspace, repository, agent, placement_id, as_user)
        if existing.get("placement_id") != placement_id:
            record(cfg.state_dir, workspace, agent, placement_id)
        return
    if workspace.folder and as_user.exists(workspace.path):
        # A folder without its clone: one an earlier start made before its clone failed, a
        # person's, or the other layout's. Only an empty one of this agent's (or nobody's)
        # takes the clone; nothing in it is deleted.
        if workspace.key in records(cfg.state_dir):
            owned(cfg, workspace, agent, placement_id)
        found = entries(workspace.path, as_user)
        if found:
            raise Refused("workspace_in_use", "workspace_not_bare", why=_named(found))
    as_user.mkdir(workspace.path if workspace.folder else workspace.path.parent)
    if not config.repository_url_ok(repository):
        raise Refused("repository_refused")
    # Only these transports, whatever the URL or a submodule says (no file://, no ext::).
    command = ["git", "-c", "protocol.allow=never"]
    for protocol in PROTOCOLS:
        command += ["-c", f"protocol.{protocol}.allow=always"]
    command += ["clone", "--quiet"]
    if branch:
        command += ["--branch", branch]
    command += ["--", repository, str(workspace.repo)]
    try:
        if not as_user.direct:
            # The clone is the agents'; no prompt for a login, as proc.run says for ours.
            done = as_user.run(command, env=dict(proc.NO_PROMPT), timeout=CLONE_TIMEOUT)
        else:
            done = proc.run(
                command, cwd=workspace.repo.parent, timeout=CLONE_TIMEOUT,
                transports=":".join(PROTOCOLS),
            )  # fmt: skip
    except proc.ToolError as exc:
        raise Refused("clone_failed", why=said(str(exc))) from None
    except subprocess.TimeoutExpired:
        why = f"git clone did not end within {CLONE_TIMEOUT:.0f} s"
        raise Refused("clone_failed", why=why) from None
    if done.returncode != 0:
        why = said(done.stderr or "") or f"git clone exited {done.returncode}"
        raise Refused("clone_failed", exit_code=done.returncode, why=why)
    record(cfg.state_dir, workspace, agent, placement_id)
    plain(workspace, as_user)


def rebind(state_dir: Path, workspace: Workspace, old: str, new: str) -> None:
    """After the first join the record moves from the handle to the agent's id."""
    with _lock:
        found = records(state_dir)
        entry = found.get(workspace.key)
        if entry and entry.get("agent") == old:
            entry["agent"] = new
            state.save_state(state_dir, found, name=RECORDS)


# --- the workspace folder (§15.3, §15.5) ------------------------------------------------------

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


def read_folder(path: Path, as_user: AsUser = RUNNER) -> Folder:
    """`path` as the agents' user sees it, through the one `_FOLDER` listing, whoever runs
    it: the supervisor before a start, the loop before each run (`check_folder`). OSError
    when it cannot be read."""
    try:
        done = as_user.run(["sh", "-c", _FOLDER, "sh", str(path)])
    except subprocess.TimeoutExpired:
        raise OSError(f"listing {path} on the agents' side did not end in time") from None
    if done.returncode != 0:
        raise OSError(f"cannot list {path} on the agents' side")
    real, repo_dir = "", False
    listed: list[str] = []
    gits: list[str] = []
    for item in filter(None, done.stdout.split("\0")):
        kind, _, value = item.partition("\t")
        if kind == "real":
            real = value
        elif kind == "entry":
            listed.append(value)
        elif kind == "repo":
            repo_dir = value == "dir"
        elif kind == "git":
            gits.append(value)
    return Folder(real, tuple(sorted(listed)), repo_dir, tuple(gits))


def entries(path: Path, as_user: AsUser = RUNNER) -> list[str]:
    """Every entry in a workspace folder; an unreadable folder is refused as not bare, since
    it may hold anything."""
    try:
        return list(read_folder(path, as_user).names)
    except OSError as exc:
        raise Refused("workspace_in_use", "workspace_not_bare", why=str(exc)) from None


def beside(place: Workspace, as_user: AsUser = RUNNER) -> list[str] | None:
    """The entries of a workspace folder besides its clone, which git in the clone cannot see
    and which count as unsaved work before a removal (§15.5); a REPO that is a link or no
    directory counts too. None when the folder cannot be read; [] for a plain clone."""
    if not place.folder:
        return []
    try:
        found = read_folder(place.path, as_user)
    except OSError:
        return None
    return [n for n in found.names if n != REPO or not found.repo_dir]


def check_folder(place: Workspace, as_user: AsUser = RUNNER) -> None:
    """Before every start in a workspace folder (§15.3, §15.5), by the supervisor, and before
    every run of the supervised loop, as the agents' user: its path is its real path, no
    directory above it up to `/` has an entry `.git`, and it holds nothing but the clone,
    a directory REPO. agy would load what is there or above. `Refused` otherwise, with the
    entries or the directory named for the runner's log only; nothing is deleted."""
    if not place.folder:
        return
    try:
        found = read_folder(place.path, as_user)
    except OSError as exc:
        raise Refused("workspace_in_use", "workspace_not_bare", why=str(exc)) from None
    if found.real != str(place.path):
        why = f"{place.path} is not its real path ({_printable(found.real)})"
        raise Refused("workspace_in_use", "workspace_in_repository", why=why)
    if found.in_repository:
        where = ", ".join(_printable(d) for d in found.in_repository)
        why = f"{place.path} lies inside a git work tree: {where} has an entry .git"
        raise Refused("workspace_in_use", "workspace_in_repository", why=why)
    extra = [n for n in found.names if n != REPO or not found.repo_dir]
    if extra or REPO not in found.names:
        why = _named(extra) if extra else f"{place.path} holds no clone {REPO}"
        raise Refused("workspace_in_use", "workspace_not_bare", why=why)


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def listed(names: list[str], limit: int = 20) -> str:
    """Names for one log line: printable, each cut to 100 characters, at most `limit` of them
    and a count of the rest."""
    shown = [_printable(n)[:100] for n in names[:limit]]
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(shown) + more


def _named(names: list[str], limit: int = 20) -> str:
    """The entries for the log: names only, printable, at most `limit` of them."""
    return "the workspace folder holds " + listed(names, limit) + f" besides {REPO}"
