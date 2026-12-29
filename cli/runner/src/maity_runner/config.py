"""The runner's configuration (runner design §5.1; docs/api.md §15).

TOML, read with `tomllib`. Unknown
keys are refused, like unknown fields in the API, so a typo fails at `check` instead of
silently meaning a default. Keys left out take the defaults below; `~` is expanded in paths.
What a runner may do at all — projects, repositories, harnesses, how many agents — is this
file, and the hub cannot widen it. `maity-runner check --explain` lists what is required and
the defaults of the keys it names; of a grant's keys it names `push_key` and
`forge_token_file` only (not `allow`, `network`, `pull_requests`, `lead` or `python_tools`),
and a tool's `models` is not among them.
"""

from __future__ import annotations

import os
import re
import tomllib
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from maity import clonecheck, forgetoken, forgeurl, ghpr, repourl, textsafe
from maity.hub import HubError, hub_base

# A project as the hub names it (§6.25): the namespace owner's handle and the slug.
from maity.names import FULL_NAME as FULL_NAME
from maity.names import HANDLE_TEXT
from maity.names import SLUG as SLUG
from maity.runner.restart import Restart as Restart

from .asuser import REMOTE_PATH as REMOTE_PATH
from .asuser import AsUser

DEFAULT_PATH = Path("~/.config/maity-runner/runner.toml")
# The configuration `maity-runner install` writes (install.CONFIG): named when the default is
# missing, never read in its place.
SERVICE_PATH = Path("/etc/maity-runner/runner.toml")
DEFAULT_STATE_DIR = "~/.local/state/maity-runner"
DEFAULT_WORKSPACES = "~/maity-workspaces"
DEFAULT_TOOLS_DIR = "~/.local/share/maity-runner/tools"
DEFAULT_SKILLS_DIR = "~/.local/share/maity-runner/skills"
DEFAULT_VENVS_DIR = "~/.local/share/maity-runner/venvs"
# A subpackage of the clone `clone_venvs` names: one plain directory name at the clone's root.
VENV_SUBPACKAGE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
# A directory of the clone whose scripts `python_tools` lets a Claude Code session run with
# python3 (plaincall.python_tool): relative to the clone's root, up to four plain names joined
# by `/`. No `.` anywhere, so no `..`, no hidden directory and no leading or trailing `/`.
_TOOLS_PART = r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}"
PYTHON_TOOLS_DIR = re.compile(rf"{_TOOLS_PART}(?:/{_TOOLS_PART}){{0,3}}")
# Who the agents commit as when `[git]` names nobody: a generic identity whose `.invalid`
# domain (RFC 2606) can be nobody's real address. Never the agents' user's own git
# configuration, which in the `single` layout is the operator's (cli/context/runner.md).
DEFAULT_GIT_NAME = "Maity agent"
DEFAULT_GIT_EMAIL = "maity-agent@invalid"
# Which forge a repository's host is (`[forges]`, cli/context/runner.md): the runner's own list
# decides, never a kind the hub or a member names. gitlab.com is GitLab built in; every host the
# list does not name is GitHub's, as `maity gh` has always taken it (GitHub Enterprise included).
# A GitLab repository's records for maity get the first line `gitlab` (adapters._with_path).
FORGE_KINDS = (ghpr.GITLAB,)
BUILTIN_FORGES = (("gitlab.com", ghpr.GITLAB),)
# The kinds the hub's read list `MAITY_FORGE_HOSTS` takes, which it names as `forge_kind` beside a
# repository (§15.8, `forge_disagreement`). Only compared and logged: `[forges]` decides.
HUB_FORGE_KINDS = ("gitlab", "gitea", "bitbucket")
# What of the hub's values reaches that log line: a string kind cut to this many characters
# before it is cleaned, any other unknown value named by its type only, a project by a full name
# that `FULL_NAME` takes (127 characters at most) or a fixed label, and a repository read only up
# to this length, its host from the runner's own parse.
SHOWN_KIND_MAX = 40
FORGE_CHECK_URL_MAX = repourl.STORED_URL_MAX  # the hub's stored maximum, one number
UNNAMED_PROJECT = "a project without a valid name"
UNNAMED_PLACEMENT = "a placement without a valid id"
# The forges' own command-line tools, which no session runs (adapters.GH_DENIED, GLAB_DENIED): a
# grant's `allow` entry for one is left out and named by `check`.
FORGE_CLIS = ("gh", "glab")

HARNESSES = (
    "claude-code", "codex", "opencode", "antigravity", "pi", "hermes", "kimi", "cline", "omp",
    "stub",
)  # fmt: skip
# No command allowlist in their own configuration (runner design §6.3): refused unless they
# run in a pod and the operator says so for each.
NOT_UNATTENDED = ("pi", "hermes", "kimi", "cline", "omp")
# Built but not offered yet: a harness named here is refused until the maintainer offers it.
# Empty now -- both earlier entries were offered. Antigravity was held back while its one
# command grant was unconfined; the owner accepted that residual risk (req-9spwe33neh1z) and it
# is offered again, with OS-level confinement of command(maity) added incrementally
# (tsk-zjv2xyhyggnm). OpenCode (Grok) is likewise offered now (req-g4d2cskx6zxv): it has no OS
# sandbox the runner switches on, so its command rules are not a security boundary and an
# opencode agent must be treated as able to run any command as the agents' OS user (give it a
# separate OS user). The owner accepted that residual risk (req-kezp8rppfhn5, "ship now, harden
# next"), with an OS-level sandbox the planned hardening (tsk-nynpvag9zvhh).
NOT_OFFERED_YET: tuple[str, ...] = ()
# Why a not-offered harness is held back, where there is a specific reason to name.
NOT_OFFERED_WHY: dict[str, str] = {}
BINARIES = {"claude-code": "claude", "codex": "codex", "opencode": "opencode",
            "antigravity": "agy", "pi": "pi", "hermes": "hermes", "kimi": "kimi", "cline": "cline",
            "omp": "omp"}  # fmt: skip
MODES = ("interactive", "supervised")
# The harnesses whose launch passes a placement's effort (adapters.py): Codex's
# model_reasoning_effort, agy's --effort. Claude Code and opencode take none yet.
EFFORT_HARNESSES = ("codex", "antigravity")
# The hub's shape for an effort (§15.5), the whole string: `\Z`, not `$`, which also matches
# before a trailing newline the hub refuses (A1994).
EFFORT_PATTERN = re.compile(r"\A[a-z]{1,16}\Z")
EFFORTS_MAX = 16  # the hub's bound on a harness's advertised efforts (HarnessOffer.efforts)


class ConfigError(Exception):
    """The configuration cannot be used; `problems` lists every reason, one per key."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Watch:
    """The runner's watch (`[limits.watch]`, docs/api.md §15.14, docs/runners.md): when it
    looks at a quiet or never-joined placement, and how often it restarts one by itself."""

    not_listening_grace_minutes: int = 15  # 1 to 1440
    join_within_minutes: int = 10  # 1 to 120
    auto_restarts: int = 1  # 0 to 3
    retry_window_minutes: int = 120  # 10 to 1440
    # A diagnostic in the finding's log of a quiet interactive session: its process tree (base
    # names and 2 words each), the last lines of its pane, both scrubbed whole before any cut,
    # its activity and the watch's counts, once per quiet spell (cli/context/runner.md). The
    # session text is the owner's accepted exception (req-q97vg25agedr): an opaque secret no
    # scrub recognizes can still show. Off: none. `diagnose_agents` names the agents' handles it
    # is for; empty: every placement of this runner.
    diagnose: bool = True
    diagnose_agents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Limits:
    projects: tuple[str, ...]
    repositories: tuple[str, ...]
    max_agents: int = 4
    stop_grace_max: int = 120
    restart: Restart = field(default_factory=Restart)
    log_keep_bytes: int = 10 * 1024 * 1024
    require_local_approval: bool = False
    watch: Watch = field(default_factory=Watch)


@dataclass(frozen=True)
class Local:
    workspaces: Path
    tmux_socket: Path  # tmux -S; default <agent_files>/tmux.sock
    agent_files: Path = Path()  # tmux.conf, logs, harness files: the agents' side
    layout: str = "single"
    agent_user: str | None = None
    agent_path: str | None = None  # None: the service's own PATH at start
    memory_max: str | None = None
    cpu_quota: str | None = None
    # The subpackages of a Claude Code placement's clone the runner builds a dev venv for, from
    # each one's hash-locked requirements/dev.txt (venvs.py; cli/context/runner.md).
    clone_venvs: tuple[str, ...] = ()

    def as_user(self) -> AsUser:
        """Who runs the agents' commands: their own user in the agent_user layout, else (and
        for an empty user, which `parse` refuses) the runner's own user."""
        return AsUser(self.agent_user if self.layout == "agent_user" and self.agent_user else None)


@dataclass(frozen=True)
class SshHost:
    name: str  # the target name placements use
    address: str
    user: str
    workspaces: Path  # absolute, on the host
    port: int = 22
    max_agents: int = 4
    agent_path: str = "/usr/local/bin:/usr/bin:/bin"  # PATH of the agents and of maity there
    isolation: str = "shared_user"


@dataclass(frozen=True)
class Ssh:
    known_hosts: Path  # the only known_hosts file; StrictHostKeyChecking=yes
    hosts: tuple[SshHost, ...]
    identity: str = "agent"  # "agent": the operator's SSH_AUTH_SOCK; otherwise a key file


@dataclass(frozen=True)
class Harness:
    id: str
    modes: tuple[str, ...]
    default_mode: str
    models: tuple[str, ...] = ()
    default_model: str | None = None
    # The reasoning efforts a placement may name (§15.3); only for EFFORT_HARNESSES.
    efforts: tuple[str, ...] = ()
    binary: str | None = None
    # True: no start without the harness's sandbox. None (unset): Claude Code is refused when
    # its sandbox tools are there but its version keeps the sandbox off. False: never refused
    # for the sandbox (capabilities.sandbox_refused).
    require_sandbox: bool | None = None
    env_file: Path | None = None
    stub_exit_code: int = 0
    stub_run_seconds: int = 30
    # §15.16: whether the runner installs a missing tool, and looks for a newer one daily.
    install: bool = False
    update: str = "never"
    # Which version the runner's update takes, for a harness with a sandbox-checked version
    # (capabilities.CHECKED): "checked" at most that one, "newest" the vendor's newest. It also
    # decides whether `check` warns about a newer version or only notes it (docs/runners.md).
    track: str = "checked"


@dataclass(frozen=True)
class RepositoryGrant:
    allow: tuple[str, ...] = ()
    network: tuple[str, ...] = ()
    # Agents open and read their pull requests, and read the repository's CI runs and failed
    # logs, through `maity gh` (cli/context/runner.md).
    pull_requests: bool = False
    # A placed lead (role `manager`, read from the hub per call) also merges, edits and readies
    # through `maity gh`; only together with `pull_requests` (cli/context/runner.md).
    lead: bool = False
    # `allow` entries for gh or glab (FORGE_CLIS), which no session runs: left out of `allow`,
    # named by `maity-runner check`, never a reason to stop the runner or its other placements.
    refused: tuple[str, ...] = ()
    # Directories of the clone (PYTHON_TOOLS_DIR) whose `<name>.py` scripts a sandboxed Claude
    # Code session may run as `python3 <dir>/<name>.py …` from the clone's root, held to that
    # form by the runner's hook (plaincall.python_tool, cli/context/runner.md). Empty: none.
    python_tools: tuple[str, ...] = ()
    # The file of the repository's push key (an ssh key that may write this one repository),
    # the runner user's own: only for a repository `[forges]` lists as GitLab, with a
    # `[forge_ssh."<host>"]` table for its host (pushkey.py, cli/context/runner.md). None: no
    # push key.
    push_key: Path | None = None
    # The file that holds the repository's forge API token, one line, where the agents run and
    # readable by their user: `maity glab mr merge` reads it itself at each call, from the
    # `forge_token` record the runner writes beside the lead record (adapters.forge_token_record,
    # maity's forgetoken.py). Only for a repository `[forges]` lists as GitLab. The path as the
    # configuration spells it, the text the record carries: never expanded or resolved here,
    # since on an ssh host it names a file of that host. None: no token source.
    forge_token_file: str | None = None


@dataclass(frozen=True)
class ForgeSsh:
    """How a forge host's ssh is reached and known (`[forge_ssh."<host>"]`): the operator's
    file of the host's keys, and the port."""

    known_hosts: Path
    port: int = 22


@dataclass(frozen=True)
class GitIdentity:
    """The author and committer of every placed session's commits (`[git]`)."""

    name: str = DEFAULT_GIT_NAME
    email: str = DEFAULT_GIT_EMAIL
    configured: bool = False  # `[git]` named one; else the default, which `check` warns about


@dataclass(frozen=True)
class Config:
    path: Path
    hub_url: str
    state_dir: Path
    limits: Limits
    backend: str
    local: Local | None
    harnesses: dict[str, Harness]
    repositories: dict[str, RepositoryGrant]
    ssh: Ssh | None = None
    git: GitIdentity = GitIdentity()
    maity_update: str = "never"  # `[maity] update` (§15.16)
    # The versions the runner installs (§15.16): beside, not inside, state_dir, which no
    # sandboxed command may read, while a harness's sandbox runs the harness's own files.
    tools_dir: Path = Path(DEFAULT_TOOLS_DIR).expanduser()
    # The Keep the Why skill the runner delivers to its placements (§15.5, skills.py): beside
    # state_dir for the same reason, a session reads it and writes nothing there.
    skills_dir: Path = Path(DEFAULT_SKILLS_DIR).expanduser()
    # The dev venvs the runner builds for its coders' clones (`clone_venvs`, venvs.py): beside
    # state_dir too, a session reads its own and writes nothing there.
    venvs_dir: Path = Path(DEFAULT_VENVS_DIR).expanduser()
    # `[forges]` with the built-in entries, `(host, kind)` sorted by host (`forge_of`).
    forges: tuple[tuple[str, str], ...] = BUILTIN_FORGES
    # `[forge_ssh."<host>"]` by host: where a repository's `push_key` is used.
    forge_ssh: dict[str, ForgeSsh] = field(default_factory=dict)

    def as_user(self) -> AsUser:
        """Who runs the agents' commands on this machine (Local.as_user); the runner's own user
        without a local backend."""
        return self.local.as_user() if self.local is not None else AsUser()


# --- reading ---------------------------------------------------------------------------------


def path_of(given: str | None) -> Path:
    return Path(given or os.environ.get("MAITY_RUNNER_CONFIG") or DEFAULT_PATH).expanduser()


class _Reader:
    """Walks one table, refusing unknown keys and collecting every problem."""

    def __init__(self, data: Any, where: str, problems: list[str]) -> None:
        self.where = where
        self.problems = problems
        self.data: dict[str, Any] = data if isinstance(data, dict) else {}
        self.used: set[str] = set()
        if not isinstance(data, dict):
            problems.append(f"{where}: expected a table")

    def _name(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def get(
        self,
        key: str,
        kind: type | tuple[type, ...],
        default: Any = None,
        required: bool = False,
        check: Callable[[Any], str | None] | None = None,
    ) -> Any:
        self.used.add(key)
        if key not in self.data:
            if required:
                self.problems.append(f"{self._name(key)}: required")
            return default
        value = self.data[key]
        if isinstance(value, bool) and kind is not bool and bool not in _tuple(kind):
            self.problems.append(f"{self._name(key)}: expected {_kind_name(kind)}")
            return default
        if not isinstance(value, kind):
            self.problems.append(f"{self._name(key)}: expected {_kind_name(kind)}")
            return default
        if check is not None:
            reason = check(value)
            if reason:
                self.problems.append(f"{self._name(key)}: {reason}")
                return default
        return value

    def table(self, key: str, required: bool = False) -> _Reader | None:
        self.used.add(key)
        if key not in self.data:
            if required:
                self.problems.append(f"{self._name(key)}: required")
            return None
        return _Reader(self.data[key], self._name(key), self.problems)

    def done(self) -> None:
        for key in sorted(set(self.data) - self.used):
            self.problems.append(f"{self._name(key)}: unknown key")


def _tuple(kind: type | tuple[type, ...]) -> tuple[type, ...]:
    return kind if isinstance(kind, tuple) else (kind,)


def _kind_name(kind: type | tuple[type, ...]) -> str:
    names = {str: "a string", int: "an integer", float: "a number", bool: "true or false",
             list: "a list", dict: "a table"}  # fmt: skip
    return " or ".join(names.get(k, k.__name__) for k in _tuple(kind))


def _positive(value: Any) -> str | None:
    return None if value > 0 else "must be greater than 0"


def _between(low: int, high: int) -> Callable[[Any], str | None]:
    """An integer from `low` to `high`, both included."""
    return lambda value: None if low <= value <= high else f"{low} to {high}"


_AGENT_HANDLE = re.compile(rf"{HANDLE_TEXT}")


def _agent_handles(value: list[Any]) -> str | None:
    """Agents' handles (`[limits.watch] diagnose_agents`), each once, as the hub writes them."""
    if not all(isinstance(v, str) and _AGENT_HANDLE.fullmatch(v) for v in value):
        return "each entry must be an agent's handle (2 to 31 of a-z, 0-9 and -)"
    if len(set(value)) != len(value):
        return "names a handle twice"
    return None


# A command allowed by a repository's grant: a program, then plain arguments, nothing else.
# The program is a name or a path, never an assignment (`NAME=…`, `NAME+=…`), quoted, `env`
# or maity (which runs outside the harness's sandbox and is granted on its own), whatever
# its path, case or Windows extension; no part of an argument names maity either. No quotes,
# variables, escapes or shell operators anywhere, and `*` only in an argument.
_PROGRAM = re.compile(r"[A-Za-z0-9_./+-]+")
_ARGUMENT = re.compile(r"[A-Za-z0-9_./=:@%+,*-]+")
_REFUSED_PROGRAMS = frozenset({"env", "maity"})
_WINDOWS_EXTENSIONS = (".exe", ".cmd", ".bat", ".com", ".ps1")


def _program_name(word: str) -> str:
    """`word` as the name a program is found by: its last path part, lowercased, without a
    Windows extension."""
    name = word.rsplit("/", 1)[-1].lower()
    for ext in _WINDOWS_EXTENSIONS:
        if name.endswith(ext):
            return name[: -len(ext)]
    return name


def plain_command(rule: str) -> bool:
    """Whether a grant's allow rule is a plain command: a program that is not `env` or maity,
    then arguments of plain characters, none of them maity."""
    words = rule.split(" ")
    if not words or not _PROGRAM.fullmatch(words[0]):
        return False
    if _program_name(words[0]) in _REFUSED_PROGRAMS:
        return False
    return all(_ARGUMENT.fullmatch(w) and not _names_maity(w) for w in words[1:])


# What can stand between the parts of an argument: path separators, a drive's or a rule's
# colon, an option's `=`, list separators.
_ARGUMENT_PARTS = re.compile(r"[/:=@%+,]")


def allowed_programs(grant: RepositoryGrant) -> tuple[str, ...]:
    """The programs the grant's allow rules name (`plain_command`), each once and in order, as
    a program is found by (`_program_name`)."""
    names = (_program_name(rule.split(" ")[0]) for rule in grant.allow if plain_command(rule))
    return tuple(dict.fromkeys(name for name in names if name))


def _names_maity(argument: str) -> bool:
    """Whether any part of `argument` is maity: `/tmp/a:b/maity`, `C:/bin/MAITY.EXE`,
    `C:maity`, `--exec=maity`."""
    return any(_program_name(part) == "maity" for part in _ARGUMENT_PARTS.split(argument))


# A name or an address git records as written: git drops `<` and `>` from a name and trims
# its ends, so those are refused here instead of committed changed. Only what
# `str.isprintable()` takes (the ASCII space included): no control character (C0, DEL, C1),
# whose NUL cannot be passed in the session's environment at all and the rest would land in
# every commit, and no format character, line or paragraph separator, other space, private
# or unassigned code point either. That also refuses U+200C, which some names use; an
# identity for agents does without it, and nothing invisible reaches a commit
# (cli/context/runner.md). At most 200 characters.
_GIT_NAME = re.compile(r"[^<>]{1,200}")
_GIT_EMAIL = re.compile(r"[^<>\s@]+@[^<>\s@]+")


def _git_name(value: Any) -> str | None:
    if not _GIT_NAME.fullmatch(value) or value != value.strip() or not value.isprintable():
        return ("a name of 1 to 200 printable characters (no control or format characters), "
                "no < or >, no space at either end")  # fmt: skip
    return None


def _git_email(value: Any) -> str | None:
    if len(value) > 200 or not _GIT_EMAIL.fullmatch(value) or not value.isprintable():
        return ("an address like team@example.org: printable characters (no control or format "
                "characters), one @, no spaces, < or >")  # fmt: skip
    return None


def _commands(values: Any) -> str | None:
    problem = _strings()(values)
    if problem is not None:
        return problem
    bad = [v for v in values if not plain_command(v)]
    if bad:
        # A run of spaces makes an empty word, which the grammar refuses: said, not collapsed.
        spaced = any("  " in v or v != v.strip(" ") for v in bad)
        return ("not a plain command (a program and plain arguments: no variable, `env`,"
                " quotes or shell operators, not maity"
                + ("; separate the words with single spaces" if spaced else "")
                + "): " + ", ".join(repr(v) for v in bad))  # fmt: skip
    return None


def _strings(pattern: re.Pattern[str] | None = None, what: str = "") -> Callable[[Any], str | None]:
    def check(values: Any) -> str | None:
        if not all(isinstance(v, str) and v for v in values):
            return "expected a list of non-empty strings"
        if pattern is not None:
            # The whole value: `match` with `$` also takes one ending in a newline (A1994).
            bad = [v for v in values if not pattern.fullmatch(v)]
            if bad:
                return f"not {what}: {', '.join(repr(v) for v in bad)}"
        return None

    return check


def _projects(values: Any) -> str | None:
    """Full names only: a slug is unique only within its owner's namespace (§6.25), so a
    bare `shop` would let every owner's `shop` run here."""
    if not all(isinstance(v, str) and v for v in values):
        return "expected a list of non-empty strings"
    slugs = [v for v in values if SLUG.fullmatch(v)]
    if slugs:
        return (
            f"a project is named <owner>/<slug> now: write {', '.join(repr(v) for v in slugs)} "
            "with its owner's handle, e.g. 'oliver/maity'"
        )
    bad = [v for v in values if not FULL_NAME.fullmatch(v)]
    return f"not a project full name: {', '.join(repr(v) for v in bad)}" if bad else None


def _one_of(*allowed: str) -> Callable[[Any], str | None]:
    return lambda v: None if v in allowed else f"one of {', '.join(allowed)}"


def _https_url(value: Any) -> str | None:
    """The rule `join` and `pair` apply: HTTPS, plain HTTP only on loopback, no user info."""
    try:
        hub_base(value)
    except HubError as exc:
        return str(exc)
    return None


def _missing(path: Path) -> str:
    """Why `path` is no configuration. Where it is the default and the service of `maity-runner
    install` has its own, the message names that one: the service's commands read it only when
    given, never in place of the default (cli/context/runner.md)."""
    said = f"{path}: no such file; write it first (runner design §5.1)"
    try:  # an /etc/maity-runner this user cannot search names nothing (review A2159 of #2125)
        service = SERVICE_PATH.is_file()
    except OSError:
        service = False
    if path == DEFAULT_PATH.expanduser() and service:
        said += (
            f"; the service of `maity-runner install` reads {SERVICE_PATH}: pass "
            f"--config {SERVICE_PATH}, as its user (sudo -u maity-runner -H)"
        )
    return said


def load(path: Path) -> Config:
    """The configuration at `path`; ConfigError listing every problem otherwise."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError([_missing(path)]) from None
    except OSError as exc:
        raise ConfigError([f"{path}: cannot be read ({exc.strerror})"]) from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError([f"{path}: not valid TOML ({exc})"]) from None
    return parse(raw, path)


def parse(raw: dict[str, Any], path: Path) -> Config:
    problems: list[str] = []
    root = _Reader(raw, "", problems)

    hub = root.table("hub", required=True) or _Reader({}, "hub", [])
    hub_url = hub.get("url", str, required=True, check=_https_url) or ""
    state_dir = Path(hub.get("state_dir", str, DEFAULT_STATE_DIR)).expanduser()
    hub.done()

    limits_in = root.table("limits", required=True) or _Reader({}, "limits", [])
    projects = limits_in.get("projects", list, [], required=True, check=_projects)
    repositories = limits_in.get("repositories", list, [], required=True, check=_repositories)
    restart = _RESTART
    restart_in = limits_in.table("restart")
    if restart_in is not None:
        restart = Restart(
            initial=restart_in.get("initial", int, _RESTART.initial, check=_positive),
            factor=float(restart_in.get("factor", (int, float), _RESTART.factor, check=_positive)),
            max=restart_in.get("max", int, _RESTART.max, check=_positive),
            crash_window=restart_in.get(
                "crash_window", int, _RESTART.crash_window, check=_positive
            ),
            crash_cap=restart_in.get("crash_cap", int, _RESTART.crash_cap, check=_positive),
            quick_exit=restart_in.get("quick_exit", int, _RESTART.quick_exit, check=_positive),
        )
        restart_in.done()
    watch = _WATCH
    watch_in = limits_in.table("watch")
    if watch_in is not None:
        watch = Watch(
            not_listening_grace_minutes=watch_in.get(
                "not_listening_grace_minutes", int, _WATCH.not_listening_grace_minutes,
                check=_between(1, 1440),
            ),
            join_within_minutes=watch_in.get(
                "join_within_minutes", int, _WATCH.join_within_minutes, check=_between(1, 120)
            ),
            auto_restarts=watch_in.get(
                "auto_restarts", int, _WATCH.auto_restarts, check=_between(0, 3)
            ),
            retry_window_minutes=watch_in.get(
                "retry_window_minutes", int, _WATCH.retry_window_minutes,
                check=_between(10, 1440),
            ),
            diagnose=watch_in.get("diagnose", bool, _WATCH.diagnose),
            diagnose_agents=tuple(
                watch_in.get("diagnose_agents", list, [], check=_agent_handles)
            ),
        )  # fmt: skip
        watch_in.done()
    limits = Limits(
        projects=tuple(projects),
        repositories=tuple(normalise_repository(r) for r in repositories),
        max_agents=limits_in.get("max_agents", int, _LIMITS.max_agents, check=_positive),
        stop_grace_max=limits_in.get("stop_grace_max", int, _LIMITS.stop_grace_max, check=_grace),
        restart=restart,
        log_keep_bytes=limits_in.get(
            "log_keep_bytes", int, _LIMITS.log_keep_bytes, check=_positive
        ),
        require_local_approval=limits_in.get("require_local_approval", bool, False),
        watch=watch,
    )
    limits_in.done()

    backend_in = root.table("backend") or _Reader({}, "backend", problems)
    kind = backend_in.get("kind", str, "local", check=_one_of("local", "ssh", "k8s"))
    local = None
    local_in = backend_in.table("local")
    if kind == "local":
        local_in = local_in or _Reader({}, "backend.local", problems)
        layout = local_in.get("layout", str, "single", check=_one_of("single", "agent_user"))
        agent_user = local_in.get("agent_user", str, None)
        if layout == "agent_user" and not agent_user:
            problems.append('backend.local.agent_user: required with layout = "agent_user"')
        # The agents' side lives where the agents' user can reach it: the runner's state
        # directory in the single layout, the agent user's home in the agent_user layout.
        agent_files = (
            home_of(agent_user) / ".maity-runner"
            if layout == "agent_user" and agent_user
            else state_dir
        )
        local = Local(
            workspaces=Path(
                local_in.get("workspaces", str, DEFAULT_WORKSPACES, check=_no_glob)
            ).expanduser(),
            tmux_socket=Path(
                local_in.get("tmux_socket", str, str(agent_files / "tmux.sock"), check=_absolute)
            ).expanduser(),
            agent_files=agent_files,
            layout=layout,
            agent_user=agent_user,
            agent_path=local_in.get("agent_path", str, None),
            memory_max=local_in.get("memory_max", str, None),
            cpu_quota=local_in.get("cpu_quota", str, None),
            clone_venvs=tuple(
                local_in.get(
                    "clone_venvs", list, [], check=_strings(VENV_SUBPACKAGE, "a subpackage name")
                )
            ),
        )
        local_in.done()
    # A table for another kind is not read, so its keys are not judged either.
    ssh = None
    ssh_in = backend_in.table("ssh")
    if kind == "ssh":
        ssh = _ssh(ssh_in or _Reader({}, "backend.ssh", problems), problems)
    k8s_in = backend_in.table("k8s")
    if k8s_in is not None or kind == "k8s":
        problems.append("backend.k8s: not supported by this version yet (phase 2)")
    backend_in.done()

    harnesses: dict[str, Harness] = {}
    harness_in = root.table("harness", required=True)
    if harness_in is not None:
        for name in list(harness_in.data):
            table = harness_in.table(name)
            if name not in HARNESSES:
                problems.append(f"harness.{name}: unknown harness (one of {', '.join(HARNESSES)})")
                continue
            if table is None:
                continue
            harnesses[name] = _harness(name, table, problems)
            table.done()
        if not harness_in.data:
            problems.append("harness: name at least one harness")

    grants: dict[str, RepositoryGrant] = {}
    repos_in = root.table("repositories")
    if repos_in is not None:
        for name in list(repos_in.data):
            table = repos_in.table(name)
            wrong = repourl.problem(name)
            if wrong:
                problems.append(f"repositories.{name}: expected host/<path>: {wrong}")
                continue
            if table is None:
                continue
            allow = tuple(table.get("allow", list, [], check=_commands))
            gh = tuple(rule for rule in allow if _program_name(rule.split(" ")[0]) in FORGE_CLIS)
            grants[normalise_repository(name)] = RepositoryGrant(
                allow=tuple(rule for rule in allow if rule not in gh),
                network=tuple(table.get("network", list, [], check=_strings())),
                pull_requests=table.get("pull_requests", bool, False),
                lead=table.get("lead", bool, False),
                refused=gh,
                python_tools=tuple(dict.fromkeys(table.get(
                    "python_tools", list, [],
                    check=_strings(PYTHON_TOOLS_DIR, "a directory of the clone like web/tools"),
                ))),
                push_key=_expanded(table.get("push_key", str, None, check=_file_path)),
                forge_token_file=table.get("forge_token_file", str, None, check=_token_file),
            )  # fmt: skip
            # The record's grammar knows a second source, a variable (forgetoken.ENV), which
            # neither this runner writes nor maity reads yet. Said in words, not as an unknown
            # key: whoever read of it should learn that the file is the one source built.
            if ENV_SOURCE_KEY in table.data:
                table.used.add(ENV_SOURCE_KEY)
                problems.append(
                    f"repositories.{name}.{ENV_SOURCE_KEY}: a token in a variable is not built "
                    "yet; name a token file with forge_token_file"
                )
            table.done()

    git = GitIdentity()
    git_in = root.table("git")
    if git_in is not None:
        git = GitIdentity(
            name=git_in.get("name", str, DEFAULT_GIT_NAME, required=True, check=_git_name),
            email=git_in.get("email", str, DEFAULT_GIT_EMAIL, required=True, check=_git_email),
            configured=True,
        )
        git_in.done()

    forges = _forges(root.table("forges"), problems)
    forge_ssh = _forge_ssh(root.table("forge_ssh"), forges, problems)
    for name, grant in grants.items():
        if grant.push_key is not None:
            wrong = _push_key_problem(name, forges, forge_ssh)
            if wrong:
                problems.append(f"repositories.{name}.push_key: {wrong}")
        if grant.forge_token_file is not None and forge_of(forges, name) != ghpr.GITLAB:
            repo = repourl.parse(name)
            problems.append(
                f"repositories.{name}.forge_token_file: {repo.host if repo else name} is not a "
                "host [forges] lists as GitLab; a token file is for a GitLab repository, where "
                "`maity glab mr merge` reads it (a GitHub repository's merge uses gh's login)"
            )

    maity_update = "never"
    maity_in = root.table("maity")
    if maity_in is not None:
        maity_update = maity_in.get("update", str, "never", check=_one_of("daily", "never"))
        maity_in.done()

    # §15.16 "Where": the runner manages tools on its local target only; on an ssh target it
    # reports what it finds. Managed versions live in the runner user's own tools_dir, which
    # the agents' own user in the agent_user layout cannot rely on (lotse 131453, not yet).
    for name, harness in harnesses.items():
        if not harness.install and harness.update == "never":
            continue
        if kind != "local":
            problems.append(f"harness.{name}: install and update work on the local backend only")
        elif local is not None and local.layout == "agent_user":
            problems.append(
                f"harness.{name}: install and update are not available in the agent_user "
                "layout yet"
            )

    root.done()
    if problems:
        raise ConfigError(problems)
    return Config(
        path,
        hub_url,
        state_dir,
        limits,
        kind,
        local,
        harnesses,
        grants,
        ssh,
        git,
        maity_update,
        forges=forges,
        forge_ssh=forge_ssh,
    )


def _file_path(value: str) -> str | None:
    """Why `value` names no file of the operator's: an absolute path after `~`, nothing else."""
    if not value or "\0" in value or not Path(value).expanduser().is_absolute():
        return "expected an absolute path to a file"
    return None


def _expanded(value: str | None) -> Path | None:
    return Path(value).expanduser() if value else None


# The key of a grant that is refused in words: the `env` source of the `forge_token` record.
ENV_SOURCE_KEY = "forge_token_env"


def _token_file(value: str) -> str | None:
    """Why `value` is no path a `forge_token` record can name, or None. Judged by the record's
    own writer (`forgetoken.record_text`, which reads its text back with maity's reader), so
    the configuration takes exactly the paths `maity glab mr merge` will read and no other: a
    path taken here and refused there would fail at the lead's first merge."""
    try:
        forgetoken.record_text(forgetoken.Source(forgetoken.FILE, value))
    except ValueError:
        return (
            "expected an absolute path to the token file as it is on the agents' side: it "
            "starts with /, has no empty, `.` or `..` segment and no `/` at its end, only "
            f"printable characters, and at most {forgetoken.PATH_MAX} bytes (`~` is not expanded)"
        )
    return None


def _forge_ssh(
    table: _Reader | None, forges: tuple[tuple[str, str], ...], problems: list[str]
) -> dict[str, ForgeSsh]:
    """`[forge_ssh."<host>"]`: `known_hosts` (required, the operator's file of that host's
    ssh keys) and `port` (22). Only for a host `[forges]` lists as GitLab: a push key is used
    nowhere else (cli/context/runner.md)."""
    found: dict[str, ForgeSsh] = {}
    if table is None:
        return found
    listed = {host for host, kind in forges if kind == ghpr.GITLAB}
    for host in list(table.data):
        entry = table.table(host)
        if entry is None:
            continue
        if host not in listed:
            problems.append(
                f"forge_ssh.{host}: not a host [forges] lists as GitLab (gitlab.com is built in)"
            )
            continue
        known = entry.get("known_hosts", str, None, required=True, check=_file_path)
        port = entry.get("port", int, 22, check=_port)
        entry.done()
        if known is not None:
            found[host] = ForgeSsh(Path(known).expanduser(), port)
    return found


def _push_key_problem(
    name: str, forges: tuple[tuple[str, str], ...], forge_ssh: dict[str, ForgeSsh]
) -> str | None:
    """Why the repository entry `name` (normalised) takes no `push_key`, or None: a push key
    is for a repository on a host `[forges]` lists as GitLab, written without a port (the
    port of the host's ssh is `[forge_ssh]`'s), whose host has a `[forge_ssh]` table."""
    repo = repourl.parse(name)
    host = repo.host if repo is not None else ""
    if forge_of(forges, name) != ghpr.GITLAB:
        return (
            f"{host or name} is not a host [forges] lists as GitLab; a push key is for a GitLab "
            "repository (a GitHub repository's push uses gh's login)"
        )
    if not repourl.recorded(name):
        return (
            "the repository entry has a port; write it without one and give the ssh port in "
            f'[forge_ssh."{host}"]'
        )
    if host not in forge_ssh:
        return f'needs [forge_ssh."{host}"] with known_hosts, the file of that host\'s ssh keys'
    return None


def _forges(table: _Reader | None, problems: list[str]) -> tuple[tuple[str, str], ...]:
    """`[forges]`: `"<host>" = "gitlab"` per host, a lower-case DNS name without a port, never
    github.com, beside the built-in gitlab.com, which no entry turns into another kind. Only
    `gitlab` is a kind: every unlisted host is GitHub's already, so a `github` entry would say
    nothing (cli/context/runner.md)."""
    found = dict(BUILTIN_FORGES)
    if table is None:
        return tuple(sorted(found.items()))
    for host in list(table.data):
        kind = table.get(host, str, check=_one_of(*FORGE_KINDS))
        if kind is None:
            continue
        if host != host.lower() or not forgeurl.dns_host(host):
            problems.append(
                f"forges.{host}: not a host name in lower case (DNS labels, no port or path)"
            )
        elif host == "github.com":
            problems.append("forges.github.com: github.com is GitHub's and is never listed")
        elif found.get(host, kind) != kind:
            problems.append(f"forges.{host}: {host} is {found[host]} built in")
        else:
            found[host] = kind
    table.done()
    return tuple(sorted(found.items()))


def forge_of(forges: tuple[tuple[str, str], ...], repository: str) -> str:
    """The kind of `repository`'s forge (any form `normalise_repository` reads) by the runner's
    own list (`Config.forges`): the listed kind for its host, port or not, else `github`. Never
    from the hub, the placement or the clone (cli/context/runner.md)."""
    repo = repourl.parse(repository)
    host = repo.host if repo is not None else ""
    return next((kind for listed, kind in forges if listed == host), ghpr.GITHUB)


def project_label(name: Any) -> str:
    """`project <owner>/<slug>` for a hub's full name that `FULL_NAME` takes, else a fixed label:
    never the hub's text as it came (`forge_disagreement`)."""
    if isinstance(name, str) and FULL_NAME.fullmatch(name):
        return f"project {name}"
    return UNNAMED_PROJECT


def placement_label(placement_id: Any) -> str:
    """`placement <id>` for an id `clonecheck.PLACEMENT_ID` takes, else a fixed label."""
    if isinstance(placement_id, str) and clonecheck.PLACEMENT_ID.fullmatch(placement_id):
        return f"placement {placement_id}"
    return UNNAMED_PLACEMENT


def _shown_kind(kind: Any) -> str:
    """An unknown `forge_kind` as the log shows it: a string cut to `SHOWN_KIND_MAX` before it is
    cleaned, anything else by its type alone, so no structure the hub sent is written out."""
    if isinstance(kind, str):
        cleaned = textsafe.inline(kind[:SHOWN_KIND_MAX])  # cut first, then cleaned
        shown = cleaned[:SHOWN_KIND_MAX]  # the escapes of `inline` lengthen it
        cut = len(kind) > SHOWN_KIND_MAX or len(cleaned) > SHOWN_KIND_MAX
        return f"'{shown}…'" if cut else f"'{shown}'"
    return f"of type {type(kind).__name__}"


def forge_disagreement(forges: tuple[tuple[str, str], ...], label: str, entry: Any) -> str | None:
    """The log line when the hub's `forge_kind` for a repository it hands over (a hello's
    `projects[]` entry or a placement's `workspace`) differs from this runner's `[forges]`
    (`forge_of`), else None. `label` is `project_label` or `placement_label`'s, never the hub's
    raw text. The hub's `null` (a host its list does not name) reads as `github`, the default
    `forge_of` takes; a value outside the hub's kinds is named as unknown (`_shown_kind`) and not
    compared. None too without the key (an older hub) or without a repository the runner reads
    (withheld, none, or longer than `FORGE_CHECK_URL_MAX`). The host shown is the runner's own
    parse of the URL, a DNS name or a fixed text. Only a warning: the runner's own list decides
    (cli/context/runner.md)."""
    if not isinstance(entry, dict) or "forge_kind" not in entry:
        return None
    repository = entry.get("repository")
    if not isinstance(repository, str) or len(repository) > FORGE_CHECK_URL_MAX:
        return None
    repo = repourl.parse(repository)
    if repo is None:
        return None
    host = repo.host if forgeurl.dns_host(repo.host) else "(not a DNS name)"
    decides = "the runner's [forges] decides"
    kind = entry["forge_kind"]
    if kind is not None and (not isinstance(kind, str) or kind not in HUB_FORGE_KINDS):
        return (
            f"{label}: the hub names an unknown forge kind {_shown_kind(kind)} for host {host}; "
            f"ignored, {decides}"
        )
    ours = forge_of(forges, repository)
    if (kind or ghpr.GITHUB) == ours:
        return None
    if kind is None:
        return (
            f"{label}: the hub does not list host {host} in MAITY_FORGE_HOSTS, this runner reads "
            f"it as {ours} ([forges]); {decides}"
        )
    return (
        f"{label}: the hub reads host {host} as {kind} (MAITY_FORGE_HOSTS), this runner as {ours} "
        f"([forges]); {decides}"
    )


_RESTART = Restart()
_WATCH = Watch()
_LIMITS = Limits(projects=(), repositories=())


def normalise_repository(value: str) -> str:
    """`host[:port]/<path>` for a repository URL or config entry, as `maity.repourl` reads
    it: https, ssh, the scp form `git@host:owner/name` or a bare `host/owner/name`; scheme and
    user dropped, the port kept, trailing `/` and `.git` stripped, host lowercased. Both the
    runner's `repositories` and the project's `repository.url` go through this, so
    `https://GitHub.com/o/n.git`, `git@github.com:o/n` and `github.com/o/n` are the same
    repository. A value naming no host comes back stripped, for the caller's check to refuse."""
    return repourl.normalise(value) or value.strip()


_URL_NOISE = re.compile(r"[\s#?\\%]")


def repository_url_ok(url: str) -> bool:
    """A repository URL the runner may clone: https, or ssh with at most a user name, a host,
    and a path the hub stores (`repourl.problem`: a host name, `owner/name` on github.com and
    bitbucket.org, 2 to 22 segments elsewhere for GitLab's subgroups, every segment checked:
    none empty, `.`, `..`, `-` or `*`, none ending in `.git` or `.atom` once one `.git` is
    dropped from the last, no character outside the segment grammar, no control character);
    nothing a URL parser and git could read differently (`#`, `?`, `\\`, percent escapes,
    whitespace) and no local or other transport (`file://`, `ext::`). The wildcard of a
    configuration entry is never a URL's: `repository_allowed` matches it only after this."""
    if not url or _URL_NOISE.search(url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return False
    if parts.scheme not in ("https", "ssh") or not parts.hostname or parts.password:
        return False
    if parts.username is not None and parts.scheme != "ssh":
        return False
    return repourl.problem(url) is None


def repository_allowed(url: str, allowed: tuple[str, ...]) -> bool:
    """Whether the project's repository is one of `allowed` (normalised entries); never for
    a URL `repository_url_ok` refuses."""
    if not repository_url_ok(url):
        return False
    repo = normalise_repository(url)
    owner = repo.rpartition("/")[0]
    return any(entry == repo or entry == f"{owner}/*" for entry in allowed)


def _repositories(values: Any) -> str | None:
    if not all(isinstance(v, str) and v for v in values):
        return "expected a list of non-empty strings"
    bad = [(v, repourl.problem(v, wildcard=True)) for v in values]
    wrong = [f"{v!r} ({why})" for v, why in bad if why]
    if wrong:
        return (
            "expected host/owner/name or host/owner/*, or host/group/.../name or host/group/.../*"
            " off github.com and bitbucket.org (no other wildcard): " + ", ".join(wrong)
        )
    return None


def _absolute(value: Any) -> str | None:
    return None if Path(value).expanduser().is_absolute() else "expected an absolute path"


# Characters Claude Code's permission matcher treats as wildcards (observed on 2.1.327; the set
# the project's rules use throughout). The clone path, built under the workspaces root, is
# embedded literally in a `Bash(git -C <clone> …)` allow rule (adapters.claude_settings); one of
# these in the root would make that rule match more than the clone. The raw root string is
# checked here as an early, friendly error, but the string that actually reaches a rule is the
# resolved path: a root that is a symlink to a wildcard path, or a relative or `~` root, carries
# no wildcard in its raw form yet resolves to one, so the resolved path is checked fail-closed at
# the placement choke point (workspace.locate, workspace.scratch_of) through `rule_glob_chars`.
# The ssh host's workspaces path is already confined by REMOTE_PATH, and the project and clone
# tokens by TOKEN.
_GLOB_CHARS = "*?[]"


def rule_glob_chars(value: str) -> str:
    """The characters of `value` that Claude Code's Bash permission matcher treats as
    wildcards (`*`, `?`, `[`, `]`), sorted and space-separated; "" when there are none. The
    raw workspaces-root check here and the resolved-path check at the placement choke point
    share this one set, so the early error and the final fail-closed refusal cannot diverge."""
    return " ".join(sorted({c for c in str(value) if c in _GLOB_CHARS}))


def _no_glob(value: Any) -> str | None:
    bad = rule_glob_chars(str(value))
    return f"must not contain the character(s) {bad}" if bad else None


def home_of(user: str) -> Path:
    """A user's home directory; `/home/<user>` when this host does not know the user (the
    check reports that separately)."""
    import pwd  # POSIX only: maity_runner.cli loads this module before its Windows refusal

    try:
        return Path(pwd.getpwnam(user).pw_dir)
    except KeyError:
        return Path("/home") / user


def unsupported(cfg: Config) -> list[str]:
    """What the configuration asks for that this version does not do yet. `check` reports
    each as an error and `serve` refuses to start, rather than running agents with less
    isolation or fewer limits than the operator wrote down."""
    found: list[str] = []
    if cfg.local is not None:
        if cfg.local.memory_max is not None:
            found.append("backend.local.memory_max is not enforced yet; remove it or wait for it")
        if cfg.local.cpu_quota is not None:
            found.append("backend.local.cpu_quota is not enforced yet; remove it or wait for it")
    for harness in cfg.harnesses.values():
        if harness.env_file is not None:
            found.append(f"harness.{harness.id}.env_file is not passed on yet (R5)")
    if cfg.maity_update != "never":
        found.append('maity.update is not carried out yet; remove it or set "never"')
    return found


HOST_ADDRESS = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$"
)  # a name or an address, never an option
REMOTE_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def _ssh(table: _Reader, problems: list[str]) -> Ssh:
    known_hosts = table.get("known_hosts", str, "", required=True, check=_absolute)
    identity = table.get("identity", str, "agent")
    if identity != "agent" and not Path(identity).expanduser().is_absolute():
        problems.append('backend.ssh.identity: "agent" or an absolute path to a key file')
    hosts: list[SshHost] = []
    raw = table.get("hosts", list, [], required=True)
    if "hosts" in table.data and not raw:
        problems.append("backend.ssh.hosts: name at least one host")
    for index, entry in enumerate(raw):
        host = _Reader(entry, f"backend.ssh.hosts[{index}]", problems)
        name = host.get("name", str, "", required=True, check=_pattern(SLUG, "a slug"))
        hosts.append(
            SshHost(
                name=name,
                address=host.get("address", str, "", required=True,
                                 check=_pattern(HOST_ADDRESS, "a host name or address")),
                user=host.get("user", str, "", required=True,
                              check=_pattern(REMOTE_USER, "a user name")),
                workspaces=Path(host.get("workspaces", str, "/", required=True,
                                         check=_pattern(REMOTE_PATH, "an absolute path"))),
                port=host.get("port", int, 22, check=_port),
                max_agents=host.get("max_agents", int, 4, check=_positive),
                agent_path=host.get("agent_path", str, SshHost.agent_path,
                                    check=_pattern(re.compile(r"^/[A-Za-z0-9._/:-]*$"), "a PATH")),
                isolation=host.get("isolation", str, "shared_user",
                                   check=_one_of("shared_user", "own_user")),
            )
        )  # fmt: skip
        if hosts[-1].isolation == "own_user":
            problems.append(
                f"{host.where}.isolation: own_user is not supported by this version yet"
            )
        host.done()
    names = [h.name for h in hosts]
    for name in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"backend.ssh.hosts: the name {name!r} is used twice")
    table.done()
    return Ssh(Path(known_hosts).expanduser(), tuple(hosts), identity)


def _port(value: Any) -> str | None:
    return None if 0 < value < 65536 else "1 to 65535"


def _pattern(pattern: re.Pattern[str], what: str) -> Callable[[Any], str | None]:
    """The whole value must match: `match` with `$` also takes one ending in a newline, which
    the hub's hello or an ssh command line then meets (tsk-3jzeck5m208a)."""
    return lambda v: None if pattern.fullmatch(v) and ".." not in v.split("/") else f"not {what}"


def _grace(value: Any) -> str | None:
    return None if 0 <= value <= 900 else "0 to 900 (the hub's stop_grace_seconds range)"


def _harness(name: str, table: _Reader, problems: list[str]) -> Harness:
    where = f"harness.{name}"
    if name in NOT_UNATTENDED:
        problems.append(
            f"{where}: has no command allowlist of its own and cannot run unattended here "
            "(runner design §6.3)"
        )
    elif name in NOT_OFFERED_YET:
        why = NOT_OFFERED_WHY.get(name)
        reason = f": {why}" if why else ""
        problems.append(f"{where}: not offered yet{reason}")
    modes = tuple(
        table.get(
            "modes",
            list,
            ["supervised"],
            check=_strings(re.compile("^(interactive|supervised)$"), "a mode"),
        )
    )
    default_mode = table.get("default_mode", str, modes[0] if modes else "supervised")
    if modes and default_mode not in modes:
        problems.append(f"{where}.default_mode: must be one of its modes")
    models = tuple(table.get("models", list, [], check=_strings()))
    if not modes and "modes" in table.data:
        problems.append(f"{where}.modes: name at least one mode")
    default_model = table.get("default_model", str, models[0] if models else None)
    if default_model is not None and default_model not in models:
        problems.append(f"{where}.default_model: must be one of its models")
    efforts = tuple(
        table.get("efforts", list, [], check=_strings(EFFORT_PATTERN, "an effort ([a-z]{1,16})"))
    )
    if efforts and name not in EFFORT_HARNESSES:
        # Never advertise what the launch cannot pass: the hub would accept a placement the
        # harness then runs on its default (tsk-0fr0xzy2ce95).
        problems.append(f"{where}.efforts: the runner passes no effort to this harness")
    if len(set(efforts)) != len(efforts):
        problems.append(f"{where}.efforts: an effort is named twice")
    if len(efforts) > EFFORTS_MAX:
        # A hello the hub refuses stops the whole runner (serve exits 78), so the check refuses
        # what the hub would (A1994).
        problems.append(f"{where}.efforts: at most {EFFORTS_MAX}, the hub's bound")
    env_file = table.get("env_file", str, None)
    install = table.get("install", bool, False)
    update = table.get("update", str, "never", check=_one_of("daily", "never"))
    from maity_runner.capabilities import CHECKED

    if name in CHECKED and not isinstance(table.data.get("track", ""), str):
        # A Boolean, number, list or table names the choices too, not only "expected a string".
        track = "checked"
        table.used.add("track")
        problems.append(f"{where}.track: expected a string, one of checked, newest")
    elif name in CHECKED:
        track = table.get("track", str, "checked", check=_one_of("checked", "newest"))
    else:  # one problem for any value: the key itself does not belong here
        track = "checked"
        table.used.add("track")
        if "track" in table.data:
            problems.append(f"{where}.track: only a harness with a sandbox-checked version has one")
    if install or update != "never":
        from maity_runner import installers  # noqa: F401  (fills tools.INSTALLERS)
        from maity_runner.tools import INSTALLERS

        if name not in INSTALLERS:
            problems.append(
                f"{where}: the runner has no installer for this harness; " "drop install and update"
            )
        if "binary" in table.data:
            problems.append(f"{where}.binary: a tool the runner installs or updates is its own")
    harness = Harness(
        id=name,
        modes=modes,
        default_mode=default_mode,
        models=models,
        default_model=default_model,
        efforts=efforts,
        binary=None if name == "stub" else table.get("binary", str, BINARIES.get(name)),
        require_sandbox=table.get("require_sandbox", bool, None),
        env_file=Path(env_file).expanduser() if env_file else None,
        install=install,
        update=update,
        track=track,
    )
    if name == "stub":
        return Harness(
            **{**harness.__dict__,
               "stub_exit_code": table.get("exit_code", int, 0),
               "stub_run_seconds": table.get("run_seconds", int, 30, check=_positive)}
        )  # fmt: skip
    return harness
