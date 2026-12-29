"""`maity-runner pair`, `check` and the other operator commands (runner design §11)."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from maity import ghpr, hub, proc, repourl, state, textsafe
from maity.redact import safe_url
from maity.runner import worktree

from . import (
    adapters,
    capabilities,
    config,
    install,
    installers,
    keeper,
    operate,
    pushkey,
    scratch,
    serve,
    skills,
    supervisor,
    targets,
    tmux,
    tokenlook,
    tools,
    workspace,
)
from .asuser import RUNNER, AsUser

STATE_FILE = serve.RUNNER_FILE
UNIT = "maity-runner.service"
REVOKE = serve.REVOKE
HEALTH_TIMEOUT = 10.0
REMOVED_SHOWN = 20  # `status --removed`: the newest removals shown
# The agents' user's Claude Code settings, read by `check`: larger is not looked at.
SETTINGS_MAX = 1024 * 1024


class Refused(Exception):
    """The command is refused before anything is sent; exits 2 like a usage error."""


# --- pair ------------------------------------------------------------------------------------


def _code(args: argparse.Namespace) -> str:
    try:
        return install.pairing_code(args, "the pairing code is empty")
    except install.Refused as exc:
        raise Refused(str(exc)) from None


def _hub_table(path: Path) -> tuple[str, Path]:
    """`hub.url` and `hub.state_dir` of an existing configuration; nothing else is read, so a
    configuration still missing its limits can be paired again after a revocation."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise config.ConfigError([f"{path}: not valid TOML ({exc})"]) from None
    table = raw.get("hub")
    url = table.get("url") if isinstance(table, dict) else None
    if not isinstance(url, str) or not url:
        raise config.ConfigError([f"{path}: hub.url: required"])
    state_dir = table.get("state_dir", config.DEFAULT_STATE_DIR) if isinstance(table, dict) else ""
    if not isinstance(state_dir, str) or not state_dir:
        raise config.ConfigError([f"{path}: hub.state_dir: expected a string"])
    return url, Path(state_dir).expanduser()


def starter_config(base: str) -> str:
    """What `pair` writes when no configuration exists: the hub, and nothing it could guess."""
    return (
        "# Written by `maity-runner pair`. Add [limits] and at least one [harness.<id>],\n"
        "# then run `maity-runner check` (what is required, and the defaults it lists:\n"
        "# `maity-runner check --explain`).\n"
        "[hub]\n"
        f"url = {install.toml_str(base)}\n"
        f"state_dir = {install.toml_str(config.DEFAULT_STATE_DIR)}\n"
    )


def cmd_pair(args: argparse.Namespace) -> int:
    base = hub.hub_base(args.url)
    token = hub.pair_token(args.url)
    code = _code(args)
    path = config.path_of(args.config)
    created = False
    if path.exists():
        configured, state_dir = _hub_table(path)
        if hub.hub_base(configured) != base:
            raise Refused(
                f"{path} is the configuration of the runner for {safe_url(configured)}; "
                "name a new one with --config to pair with another hub"
            )
    else:
        state_dir = Path(config.DEFAULT_STATE_DIR).expanduser()
        created = True
    _preflight(state_dir, path if created else None)
    result = hub.pair_exchange(base, token, code)
    hub_url = hub.accept_hub(args.url, result.hub)  # before anything is kept
    # The credential first: once the exchange is done, the enrollment is spent, and the
    # credential is the one thing that cannot be had again.
    stored = state.write_credential(state_dir, result.credential)
    state.save_state(
        state_dir,
        {
            "hub": hub_url,
            "runner_id": result.runner_id,
            "credential_id": result.credential_id,
        },
        name=STATE_FILE,
    )
    attached = ", ".join(textsafe.inline(name) for name in result.attached) or "none yet"
    print(
        f"paired as runner {textsafe.inline(result.runner_id)}; attached to: {attached}; "
        f"credential {textsafe.inline(result.credential_id)} stored in {stored} "
        "(mode 0600, not printed)",
        file=sys.stderr,
    )
    if created:
        try:
            state.write_file(path, starter_config(hub_url))
        except OSError as exc:
            print(
                f"could not write {path} ({exc.strerror}); the credential is stored. Write the "
                f"configuration by hand, starting with:\n{starter_config(hub_url)}",
                file=sys.stderr,
            )
            return 1
        print(f"wrote {path}; add [limits] and a [harness.<id>] to it", file=sys.stderr)
    print("next: `maity-runner check`", file=sys.stderr)
    return 0


def _writable(path: Path) -> bool:
    """Whether `path` can be written, or created below its nearest existing parent."""
    existing = path if path.exists() else _existing_parent(path)
    return existing.is_dir() and os.access(existing, os.W_OK | os.X_OK)


def _preflight(state_dir: Path, new_config: Path | None) -> None:
    """Everything that would make storing the result fail, checked before the code is
    spent: the exchange is single use, and its credential exists nowhere else."""
    try:
        held = state.has_credential(state_dir)
    except state.StateError as exc:  # a link in place of the state or credential
        raise Refused(str(exc)) from None
    if held:
        raise Refused(
            f"{state_dir} already holds a runner credential. To pair again, move that file "
            "away first (a re-pair revokes it at the exchange); to replace the runner, "
            f"{REVOKE}"
        )
    if state_dir.exists():
        try:
            state.check_private(state_dir, REVOKE)
        except state.StateError as exc:
            raise Refused(str(exc)) from None
    if not _writable(state_dir):
        raise Refused(f"state_dir {state_dir} cannot be created or written by this user")
    if new_config is not None and not _writable(new_config.parent):
        raise Refused(f"{new_config.parent} cannot be created or written by this user")


# --- check -----------------------------------------------------------------------------------


@dataclass
class Report:
    lines: list[tuple[str, str]] = field(default_factory=list)

    def ok(self, text: str) -> None:
        self.lines.append(("ok", text))

    def warn(self, text: str) -> None:
        self.lines.append(("warn", text))

    def note(self, text: str) -> None:
        """Worth knowing, nothing to fix: the operator's own choice (`track = "newest"`)."""
        self.lines.append(("note", text))

    def error(self, text: str) -> None:
        self.lines.append(("error", text))

    @property
    def failed(self) -> bool:
        return any(level == "error" for level, _ in self.lines)

    def print(self) -> None:
        for level, text in self.lines:
            print(f"{level:5}  {textsafe.clean(text)}")


DEFAULTS = (
    ("hub.state_dir", config.DEFAULT_STATE_DIR),
    ("limits.max_agents", "4"),
    ("limits.stop_grace_max", "120 (seconds; caps a placement's stop_grace_seconds)"),
    ("limits.restart", "at most 5 exits in 1800 s; backoff from 10 s, factor 2, cap 300 s; "
                       "an exit within 60 s counts as a crash"),  # fmt: skip
    ("limits.log_keep_bytes", "10 MiB per placement; a full log drops its older half"),
    ("limits.require_local_approval", "false"),
    (
        "limits.watch.not_listening_grace_minutes",
        "15 (1-1440; how long the hub must report the session not listening)",
    ),
    ("limits.watch.join_within_minutes", "10 (1-120; how long after a start the agent may join)"),
    ("limits.watch.auto_restarts", "1 (0-3; the watch's restarts within the window)"),
    ("limits.watch.retry_window_minutes", "120 (10-1440; the window those restarts count in)"),
    ("limits.watch.diagnose", "true (a quiet spell's first finding carries the diagnostic)"),
    ("limits.watch.diagnose_agents", "[] (every agent; else only the agents' handles named)"),
    ("backend.kind", "local"),
    ("backend.local.workspaces", config.DEFAULT_WORKSPACES),
    ("backend.local.tmux_socket", "<state_dir>/tmux.sock; agent_user: ~<user>/.maity-runner/"),
    ("backend.local.layout", "single"),
    ("backend.local.agent_path", "the service's own PATH at start"),
    ("backend.local.memory_max, cpu_quota", "unset (no limit)"),
    ("backend.ssh.known_hosts", "required; the only known_hosts file used"),
    ("backend.ssh.identity", '"agent" (the operator\'s SSH_AUTH_SOCK)'),
    ("backend.ssh.hosts[].port", "22"),
    ("backend.ssh.hosts[].max_agents", "4"),
    ("backend.ssh.hosts[].agent_path", "/usr/local/bin:/usr/bin:/bin"),
    ("backend.ssh.hosts[].isolation", "shared_user (own_user: not yet)"),
    ("harness.<id>.modes", '["supervised"]; default_mode: the first'),
    ("harness.<id>.binary", "the harness's usual command, resolved on agent_path"),
    (
        "harness.<id>.require_sandbox",
        "unset: claude-code with bwrap and socat refused below version 2.1.295 or unknown,"
        " other harnesses start without their sandbox; false: never refused for the sandbox",
    ),
    ("harness.<id>.env_file", "unset"),
    (
        "harness.claude-code.track",
        '"checked": the update installs at most the sandbox-checked version; "newest": the'
        " vendor's newest, which check notes as unchecked",
    ),
    (
        "git.name, git.email",
        f"{config.DEFAULT_GIT_NAME} <{config.DEFAULT_GIT_EMAIL}> "
        "(author and committer of every agent's commits)",
    ),
    (
        "forges",
        'gitlab.com = "gitlab" built in; "<host>" = "gitlab" adds one (a host no entry lists '
        "is GitHub's)",
    ),
    (
        "repositories.<name>.push_key",
        "unset (no push key); the file of an ssh key that may write this one GitLab "
        'repository, with [forge_ssh."<host>"] for its host; a sandboxed Claude Code '
        "placement then pushes with it through maity git push",
    ),
    (
        "repositories.<name>.forge_token_file",
        "unset (no token source); the absolute path, on the agents' side, of a file whose one "
        "line is a token for this GitLab repository's API; with pull_requests and lead, "
        "maity glab mr merge reads it at each merge (every process of the agents' user "
        "outside a sandbox can read it too)",
    ),
    ("forge_ssh.<host>.known_hosts", "required; the file of that GitLab host's ssh keys"),
    ("forge_ssh.<host>.port", "22"),
)

EXPLAIN = (
    "Required: hub.url, limits.projects, limits.repositories, one [harness.<id>].\n"
    'limits.repositories: "host/owner/name" or "host/owner/*", also as an https or ssh URL or\n'
    "git@host:owner/name; scheme, user, a trailing / and .git are dropped, the host lowercased\n"
    "and a port kept (host:2222/owner/name), the same as for the project's repository. Off\n"
    "github.com and bitbucket.org a path takes 2 to 22 segments (host/group/sub/name, or\n"
    "host/group/sub/* for the projects directly in group/sub). A local path, an empty path\n"
    "segment and a value with a space, ?, #, \\ or % are refused.\n"
    "Unknown keys are refused. Defaults:\n"
)


def explain() -> str:
    width = max(len(key) for key, _ in DEFAULTS)
    return EXPLAIN + "".join(f"  {key:<{width}}  {value}\n" for key, value in DEFAULTS)


def _private(report: Report, path: Path, what: str) -> None:
    try:
        state.check_private(path, REVOKE)
    except state.StateError as exc:
        report.error(str(exc))
    else:
        report.ok(f"{what} {path} is private")


def _check_config_file(report: Report, path: Path) -> None:
    """The configuration decides what agents may touch: nobody else may change it."""
    st = path.stat()
    if st.st_uid not in (os.getuid(), 0):
        report.warn(f"{path} belongs to another user, who can change what this runner may do")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        report.warn(
            f"{path} is writable by group or others, who can change what this runner may do; "
            f"run `chmod go-w {path}`"
        )


def _check_repositories(report: Report, cfg: config.Config) -> None:
    """A gh rule in a grant's `allow` is not applied: agents open their pull requests with
    `maity gh`, which `pull_requests = true` switches on (cli/context/runner.md). With
    antigravity configured, a command grant is not applied to agy (adapters.agy_grants): it is
    named as left out and runs in agy's sandbox like an unlisted command. With codex
    configured, the grant parts a Codex placement starts without (adapters.codex_left_out).
    Said, never an error, so a restart before the table is edited keeps every placement running."""
    for name, grant in cfg.repositories.items():
        if grant.refused:
            listed = ", ".join(repr(rule) for rule in grant.refused)
            # The remedy by the host's forge (config.forge_of, the runner's own `[forges]`):
            # maity's one GitLab command is the lead's merge, so a GitLab grant is pointed at
            # no command of an agent's own.
            if config.forge_of(cfg.forges, name) == ghpr.GITLAB and grant.push_key is not None:
                remedy = (
                    "remove it; merge requests on this GitLab repository go through the lead, "
                    "and a placement the runner offers the push key pushes with `maity git "
                    f"push` ({GITLAB_ONE_COMMAND})"
                )
            elif config.forge_of(cfg.forges, name) == ghpr.GITLAB:
                remedy = (
                    "remove it; merge requests on this GitLab repository go through the lead, "
                    f"and a session pushes with its own `git push` ({GITLAB_ONE_COMMAND})"
                )
            else:
                remedy = (
                    "remove it and set pull_requests = true to let agents open pull requests "
                    "with `maity gh pr create`"
                )
            report.warn(
                f"repositories.{name}: allow {listed} is not applied: no session runs gh or "
                f"glab; {remedy}"
            )
        if "antigravity" in cfg.harnesses:
            # agy reads the command past a leading assignment/wrapper; no command grant is
            # applied to it, exact or prefix, so each is left out and runs sandboxed.
            plain = [rule for rule in grant.allow if config.plain_command(rule)]
            for rule, why in adapters.agy_grants(plain).left_out:
                report.warn(
                    f"repositories.{name}: allow {rule!r} is left out for antigravity and runs "
                    f"in agy's sandbox like an unlisted command: {why}"
                )
        if "codex" in cfg.harnesses:
            # Codex starts without what it cannot enforce, said here and at each start.
            for part in adapters.codex_left_out(grant):
                report.warn(f"repositories.{name}: {part}")
        if grant.lead and not grant.pull_requests:
            # Whether the placed member is a manager is the hub's to say at each call; the
            # check reads no member, so it does not warn about that.
            report.warn(
                f"repositories.{name}: lead = true gives nothing without pull_requests = true"
            )
        if grant.pull_requests and "api.github.com" in grant.network:
            report.warn(
                f"repositories.{name}: network api.github.com is not needed for pull requests "
                "(`maity gh` runs outside the sandbox) and lets repository code reach the API"
            )


# What a set-aside glab rule's remedy says maity has for GitLab (_check_repositories).
GITLAB_ONE_COMMAND = (
    "maity's one GitLab merge request command is the lead's `maity glab mr merge`, with "
    "forge_token_file in the grant"
)
TOKEN_LOOK_TIMEOUT = 20.0  # seconds for one look at a token file as the agents' user
TOKEN_PROBLEM_MAX = 400  # characters of a finding that came back from the agents' side


def _token_look(as_user: AsUser, path: str) -> dict[str, Any] | None:
    """`tokenlook.look` for `path` as the agents' user: in-process for the runner's own user,
    else the module started as that user with this interpreter (as `pgenv` is). None when the
    look itself got no answer the runner reads (sudo gone, a timeout, another shape): that is
    said as such, never as a finding about the file. The answer holds no token: maity's fixed
    words, the file's permission bits and whether the agents' user owns it (`own`: None when
    the look did not say)."""
    if as_user.direct:
        return tokenlook.look(path)
    argv = [sys.executable, "-I", "-m", "maity_runner.tokenlook", path]
    try:
        done = as_user.run(argv, timeout=TOKEN_LOOK_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        return None
    if not isinstance(answer, dict):
        return None
    problem, mode, own = answer.get("problem"), answer.get("mode"), answer.get("own")
    if problem is not None and not isinstance(problem, str):
        return None
    if mode is not None and (type(mode) is not int or not 0 <= mode <= 0o7777):
        return None
    if own is not None and type(own) is not bool:
        return None
    if problem is not None:
        problem = textsafe.inline(problem[:TOKEN_PROBLEM_MAX])
    return {"problem": problem, "mode": mode, "own": own}


# The bits of a token file `check` warns about: group's and others' read (they read the token)
# and write (they replace the token the lead merges with). An execute bit says nothing about a
# regular file's secrecy and is neither tested nor named.
TOKEN_REACH = 0o066
_REACH_WORDS = {4: "read", 2: "write", 6: "read and write"}


def _token_reach(mode: int) -> str:
    """Who beside the owner can read or write a file of `mode`, in words: `group can read`,
    `group can read and write, others can read`; empty when neither group nor others can."""
    parts = []
    for who, bits in (("group", (mode >> 3) & 6), ("others", mode & 6)):
        if bits:
            parts.append(f"{who} can {_REACH_WORDS[bits]}")
    return ", ".join(parts)


def _token_remedy(path: str, mode: int, own: bool | None) -> str:
    """What an admin does about a token file group or others can reach: owner-only where the
    agents' user owns the file; where another user owns it, the command gives the read to the
    file's group alone, and since the look knows the owner but not who is in that group, the
    line names the prerequisite before the command: the file's group is one whose only member is the
    agents' user, and without it the command takes that user's read away (when the group's
    read is all the mode gives, there is no command, only who is in the group). Both ways,
    each with its condition, when the look did not say who owns the file. The path in a
    command is quoted for a shell, so the line can be copied as it stands."""
    quoted = shlex.quote(path)
    mine = f"`chmod 600 {quoted}` keeps it to that user"
    theirs = (
        "first make the file's group one whose only member is the agents' user (without that "
        "group the next command takes the read of the agents' user away), then "
        f"`chmod 640 {quoted}` gives the read to that group alone"
    )
    if own is True:
        return f"the agents' user owns the file, so {mine}"
    if own is False and mode & TOKEN_REACH == 0o040:
        return (
            "another user owns the file, so every member of its group reads the token: keep "
            "that group to the agents' user alone"
        )
    if own is False:
        return f"another user owns the file: {theirs}"
    return f"if the agents' user owns the file, {mine}; if another user owns it, {theirs}"


def _check_forge_tokens(report: Report, cfg: config.Config) -> None:
    """Each repository whose grant names a `forge_token_file`: the file read as `maity glab mr
    merge` reads it, as the agents' user (tokenlook), and what that finds. Every finding is a
    warning, never an error: which token an admin keeps, where and readable by whom is the
    admin's choice, and a file that is not there yet stops no placement (the merge command
    refuses it at the call, in the same words). Then, once: who can read such a file, by
    layout and harness. The token is in no line: the look returns maity's fixed words, the
    file's permission bits and whether the agents' user owns it. One warning per file whose
    group or others can read or write it (TOKEN_REACH), with who can do what, the mode and the
    remedy that fits the owner (_token_remedy). Nothing is said for a configuration without a
    token file."""
    tokened = [
        (name, grant.forge_token_file, grant)
        for name, grant in sorted(cfg.repositories.items())
        if grant.forge_token_file is not None
    ]
    if not tokened:
        return
    local = cfg.local
    for name, path, grant in tokened:
        where = f"repositories.{name}: forge_token_file"
        if not (grant.pull_requests and grant.lead):
            report.warn(
                f"{where} gives nothing without pull_requests = true and lead = true: the "
                "token source is recorded only beside the lead record"
            )
        if not repourl.recorded(name):
            report.warn(
                f"{where}: the repository entry has a port; `maity glab mr merge` refuses a "
                "repository the runner records with one"
            )
        if local is None:
            continue
        found = _token_look(local.as_user(), path)
        if found is None:
            report.warn(f"{where} {path} could not be looked at as the agents' user")
            continue
        mode = found["mode"]
        loose = mode is not None and mode & TOKEN_REACH
        if found["problem"] is not None:
            report.warn(
                f"{where}: read as the agents' user, {found['problem']}; `maity glab mr merge` "
                "refuses until the file holds one line with the token"
            )
        if mode is not None and loose:
            report.warn(
                f"{where} {path}: {_token_reach(mode)} (mode {mode:04o}); "
                + _token_remedy(path, mode, found.get("own"))
            )
        if found["problem"] is None and not loose:
            report.ok(f"{where} {path} holds one token line the agents' user can read")
    report.warn(
        "forge_token_file: maity reads a token file as the agents' user, so every process of "
        "that user outside a sandbox can read it too; the runner keeps the file out of a "
        "sandbox's reach and does no more"
    )
    if local is not None and local.layout == "single":
        report.warn(
            "forge_token_file: in the `single` layout the agents run as the runner's own "
            "user, so a token file is one more of that user's files that every unsandboxed "
            "session on this runner reads"
        )
    for harness_id in sorted(cfg.harnesses):
        if harness_id == "codex":
            report.warn(
                "forge_token_file: no token source for codex, which gets no lead record (its "
                "`maity` runs inside its sandbox)"
            )
        elif harness_id == "claude-code":
            report.ok(
                "forge_token_file: kept from the commands of a Claude Code placement that "
                "starts with its sandbox, where only `maity glab mr merge`, outside the "
                "sandbox, reads it; a Claude Code placement that starts without its sandbox "
                "reads it with every command"
            )
        elif harness_id == "antigravity":
            report.warn(
                "forge_token_file: a token file counts as readable by every command of a "
                f"session on the harness {harness_id}: the runner names it among the paths "
                "that harness is denied, and whether that keeps a session's command from the "
                "file is not established"
            )
        else:
            report.warn(
                "forge_token_file: every command of a session on the harness "
                f"{harness_id} can read the token file: the runner keeps it out of no "
                "sandbox there"
            )
    if cfg.ssh is not None:
        report.warn(
            "forge_token_file: a token file on an ssh host is not looked at by check; the "
            "path is taken as that host's own, and `maity glab mr merge` says there what it "
            "finds"
        )


def _hub_kind_by_name(host: str) -> str | None:
    """The kind the hub gives a repository's host by its name alone when nothing else names it
    (hub/src/maity_hub/forge.py `kind_of`, §6.1): `gitlab` for a leftmost label `gitlab`, else
    None here. Only a hint for `check`: never what the runner records (config.forge_of)."""
    return ghpr.GITLAB if host.split(".", 1)[0] == "gitlab" else None


def _check_forges(report: Report, cfg: config.Config) -> None:
    """The forge each repository entry's host is by this runner's `[forges]` (config.forge_of),
    against the kind the hub gives that host by its name: a host the hub takes for GitLab and
    this runner does not list is recorded as GitHub's, so `maity gh` and `maity git push` try
    gh there. Said as a warning; the runner's list decides, and nothing is sent or changed
    (cli/context/runner.md)."""
    hosts: dict[str, str] = {}
    for entry in (*cfg.limits.repositories, *cfg.repositories):
        repo = repourl.parse(entry)
        if repo is not None:
            hosts.setdefault(repo.host, entry)
    for host, entry in sorted(hosts.items()):
        kind = config.forge_of(cfg.forges, entry)
        if kind == ghpr.GITHUB and _hub_kind_by_name(host) == ghpr.GITLAB:
            report.warn(
                f"repositories: {host} is GitLab by its name as the hub reads it, but [forges] "
                f"does not list it, so this runner records it as GitHub's; add "
                f'"{host}" = "gitlab" to [forges] if it is GitLab'
            )
        elif kind == ghpr.GITLAB:
            report.ok(f"repositories on {host} are recorded as GitLab's ([forges])")


def _check_push_keys(report: Report, cfg: config.Config) -> None:
    """Each repository whose grant names a `push_key`: its file and its host's keys read as a
    start would read them (pushkey.push_key_for), a failure an error with its reason. Then,
    once for the runner: the tools a start needs, the path the agent's socket gets, and who
    gets a push key and who does not yet, each harness and backend in plain words. The key's
    text is in no line. Nothing is said for a configuration without a `push_key`."""
    keyed = [(n, g) for n, g in sorted(cfg.repositories.items()) if g.push_key is not None]
    if not keyed:
        return
    # The record a start would write, built and read back with maity's own reader as a start
    # does (pushkey.record), with the socket's path of a placement id of the usual length:
    # what maity would refuse (its size among it) is an error here, not at the first push.
    ssh = proc.program("ssh")
    sample = None
    if cfg.local is not None:
        sample = pushkey.directory(cfg.local.agent_files / "agents" / PUSH_KEY_SAMPLE)
        sample = sample / pushkey.SOCKET
    for name, grant in keyed:
        try:
            material = pushkey.push_key_for(cfg, name)
            if (material is not None and ssh is not None and sample is not None
                    and pushkey.path_problem(sample) is None):  # fmt: skip
                pushkey.record(ssh, sample, material, name)
        except pushkey.Unavailable as exc:
            report.error(f"repositories.{name}: push_key: {exc}")
            continue
        count = len(material.host_keys) if material is not None else 0
        report.ok(
            f"repositories.{name}: push_key {grant.push_key} and {count} host key(s) pass "
            "the checks"
        )
    for harness_id in sorted(cfg.harnesses):
        kept_out = pushkey.harness_excluded(harness_id)
        if kept_out is not None:
            report.warn(f"push_key: no push key for {kept_out}")
        elif cfg.local is not None and harness_id == "codex":  # the same promise, for Codex
            report.ok(
                "push_key: offered to Codex placements that start with their sandbox on this "
                "machine: the session's `maity git push` hands the push to the runner through "
                "a push request in the clone's .git/maity, and the runner pushes from outside "
                "the sandbox, which reaches neither the key's agent nor the forge; a Codex "
                "placement that starts without its sandbox gets none"
            )
        elif cfg.local is not None:  # promised only where there is a local backend to keep it
            report.ok(
                "push_key: offered to Claude Code placements that start with their sandbox on "
                "this machine: there only `maity git push` reaches the key's agent, and the "
                "session's own `git push` is denied; a Claude Code placement that starts "
                "without its sandbox gets none"
            )
    if cfg.ssh is not None:
        report.warn(f"push_key: no push key on {pushkey.SSH_HOST_EXCLUDED}")
    local = cfg.local
    if local is None:
        return
    if ssh is None:
        report.error(
            "push_key: ssh is not on the runner's PATH; `maity git push` starts the ssh the "
            "runner found, so no push key is offered without it"
        )
    as_user = local.as_user()
    agent_path = capabilities.agent_path(cfg, os.environ.get("PATH", ""))
    for tool in ("ssh-agent", "ssh-add"):
        try:  # a look that fails (sudo gone, a timeout) says nothing
            where = capabilities.which(tool, agent_path, as_user)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if where is None:
            report.error(f"push_key: {pushkey.missing_tool(tool, agent_path)}")
    assert sample is not None  # noqa: S101 - set above where there is a local backend
    wrong = pushkey.path_problem(sample)
    if wrong is not None:
        report.error(f"push_key: no push key is offered: {wrong}")
    else:
        report.ok(f"push_key: the agent's socket gets a path like {sample}")


# A placement id of the usual length, for the socket's path `check` judges before any start.
PUSH_KEY_SAMPLE = "plc-" + "0" * 12


def _check_git(report: Report, cfg: config.Config) -> None:
    """Every placed session commits as `[git]`; without it as the generic default, which no
    forge links to anyone. Said as a warning: a runner that only runs the stub commits
    nothing, and a default is a working configuration (cli/context/runner.md)."""
    if cfg.git.configured:
        report.ok(f"agents commit as {cfg.git.name} <{cfg.git.email}>")
    elif any(harness.id != "stub" for harness in cfg.harnesses.values()):
        report.warn(
            f"agents commit as the default {cfg.git.name} <{cfg.git.email}>; set name and "
            "email in [git] to the identity your agents should commit as"
        )


def _check_skills(report: Report, cfg: config.Config) -> None:
    """The Keep the Why copies the runner holds (skills.copies), each named with its commit:
    ok when whole and the one it recorded; a warning otherwise, never an error, since a start
    fetches again or goes without the skill and says so (tsk-7casfxb7cn49). Nothing fetched;
    a link or no directory where the copies are kept is a warning too, as a start refuses it."""
    try:
        found = skills.copies(cfg.skills_dir, cfg.state_dir)
    except skills.Unavailable as exc:
        report.warn(f"Keep the Why skill: {exc}; a start goes without it")
        return
    if not found:
        report.ok(f"Keep the Why skill: no copy in {cfg.skills_dir} yet; a start fetches one")
        return
    for name, _source, commit, state_text in found:
        where = cfg.skills_dir / skills.NAME / name
        if state_text == "ok":
            report.ok(f"Keep the Why skill at {commit[:12]}: {where}, checked")
        elif state_text == "unrecorded":
            report.warn(f"Keep the Why skill at {commit[:12]}: {where} has no record in the "
                        "state directory; the next start fetches and compares")  # fmt: skip
        else:
            report.warn(f"Keep the Why skill: {where} {state_text}; it is not handed out, and "
                        "the next start fetches it again or starts without it")  # fmt: skip


def _check_state(report: Report, cfg: config.Config) -> None:
    directory = cfg.state_dir
    if not directory.is_dir():
        report.error(f"state_dir {directory} does not exist; run `maity-runner pair` first")
        return
    _private(report, directory, "state_dir")
    try:
        held = state.has_credential(directory)
    except state.StateError as exc:  # a link in place of the state or credential
        report.error(str(exc))
        return
    if held:
        _private(report, state.credential_path(directory), "credential")
    else:
        report.error(f"no runner credential in {directory}; run `maity-runner pair` first")


def _check_agent_path(report: Report, local: config.Local) -> None:
    """An `agent_path` entry that does not exist, said with the agents' home when it lies under
    another one (tsk-2k0jcaxfd0ja: a service's agent_path named /home/maity-runner/..., while
    `maity-runner install` gives that user /var/lib/maity-runner). A warning: an entry that is
    missing finds nothing, and the harness checks say what is then not found."""
    if not local.agent_path:
        return
    as_user = local.as_user()
    home = config.home_of(as_user.user) if as_user.user else Path(os.path.expanduser("~"))
    if not _reaches(as_user):
        return  # the sudo error is said by _check_agent_user
    for entry in local.agent_path.split(os.pathsep):
        seen = _seen(as_user, Path(entry)) if entry else True
        if seen is None:  # said as such, as the gh login is (review A2167 of #2125)
            report.warn(f"agent_path entry {entry} not checked: it cannot be looked at from here")
        if seen is not False:
            continue
        said = f"agent_path entry {entry} does not exist"
        parts = Path(entry).parts
        if (
            Path(entry).is_absolute()
            and len(parts) > 2
            and parts[1] == "home"
            and _seen(as_user, Path(*parts[:3])) is False
        ):
            said += f"; {Path(*parts[:3])} is no home here, the agents' home is {home}"
        report.warn(said)


def _reaches(as_user: AsUser) -> bool:
    """Whether the agents' side can be looked at: always on the runner's own side, through sudo
    only when sudo to the agents' user works. Where it does not, `_check_agent_user` reports
    that, and a failed look must not read as absent on top of it (review A2168 of #2125)."""
    if as_user.direct:
        return True
    try:
        return as_user.run(["true"], timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _seen(as_user: AsUser, path: Path, kind: str = "-e") -> bool | None:
    """Whether `path` exists as the agents' user sees it (review A2159/A2160 of #2125): through
    sudo in the agent_user layout, by stat on the runner's own side. None where this user
    cannot look (EACCES, which pathlib's predicates raise up to Python 3.13 and hide from 3.14
    on: cli/context/runner.md, 52b35dea): never taken for absent."""
    try:
        return as_user.exists(path, kind)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _check_grant_programs(report: Report, cfg: config.Config, agent_path: str) -> None:
    """What a grant lets the agents run, or open, that this host does not have (local
    backend; tsk-2k0jcaxfd0ja, a fresh host): a granted command whose program is not on
    agent_path, gh missing for `pull_requests = true`, and gh without a login stored where
    `maity gh` finds it (only HOME reaches gh: `~/.config/gh/hosts.yml` of the agents' user).
    The gh checks are for a grant on a GitHub host only (`config.forge_of`, the runner's own
    `[forges]`): `maity gh` refuses a GitLab repository, so gh is no part of it there.
    Warnings: the grant is not wrong, the host is not ready for it."""
    local = cfg.local
    if local is None:
        return
    as_user = local.as_user()
    agents_home = config.home_of(as_user.user) if as_user.user else Path(os.path.expanduser("~"))
    who = as_user.user or getpass.getuser()
    reaches = _reaches(as_user)  # without sudo, the agents' side is not looked at at all
    for name, grant in cfg.repositories.items():
        for rule in grant.allow:
            program = rule.split(" ")[0]
            if not reaches or not config.plain_command(rule) or "/" in program:
                continue
            # As the agents' user finds it: a program under that user's home counts. A look
            # that fails (sudo gone, a timeout) says nothing (review A2167 of #2125).
            try:
                where = capabilities.which(program, agent_path, as_user)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if where is None:
                report.warn(
                    f"repositories.{name}: allow {rule!r}: `{program}` is not on agent_path "
                    f"({agent_path}) for {who}; install it, or the command fails in every session"
                )
        if not grant.pull_requests or config.forge_of(cfg.forges, name) != ghpr.GITHUB:
            continue
        if proc.program("gh") is None:
            # `maity gh` looks gh up on the runner's PATH at each call (ghpr.find_gh): once
            # gh is installed, running sessions find it without a restart.
            report.warn(
                f"repositories.{name}: pull_requests = true, but gh is not on the runner's PATH, "
                "so `maity gh` refuses until it is installed; install gh (sessions find it at "
                "their next call)"
            )
            continue
        if not reaches:
            continue
        hosts = agents_home / ".config" / "gh" / "hosts.yml"
        seen = _seen(as_user, hosts, "-f")
        if seen is None:
            report.warn(
                f"repositories.{name}: gh's login for {who} not checked: {hosts} cannot be "
                "looked at from this user"
            )
        elif not seen:
            report.warn(
                f"repositories.{name}: pull_requests = true, but gh has no login for {who} "
                f"(no {hosts}); as that user: gh auth login, then "
                "gh auth setup-git (an agent's git push uses that login too: without it, "
                '"could not read Username")'
            )


# glab's login file under a home (glab's default config directory, `~/.config/glab-cli`).
GLAB_LOGIN = Path(".config") / "glab-cli" / "config.yml"


def _check_glab_login(report: Report, local: config.Local) -> None:
    """A glab login in the agents' home (GLAB_LOGIN): every sandbox the runner sets up hides it
    (private.HOME_SECRETS), but a session without one (opencode, a harness started unsandboxed)
    reads it as the agents' user, and on GitLab the API is on the host git reaches, so that
    login is an API credential in repository code's hands (cli/context/runner.md). No session
    runs glab and maity does not use it, so it is warned about on every runner, whatever its
    repositories. A file check only; nothing is read from it."""
    as_user = local.as_user()
    if not _reaches(as_user):
        return  # the sudo error is said by _check_agent_user
    agents_home = config.home_of(as_user.user) if as_user.user else Path(os.path.expanduser("~"))
    login = agents_home / GLAB_LOGIN
    seen = _seen(as_user, login, "-e")
    if seen is None:
        report.warn(f"glab's login {login} not checked: it cannot be looked at from this user")
    elif seen:
        report.warn(
            f"{login} holds a glab login: the runner hides it from a session's sandbox, but a "
            "session without one can read it, and on GitLab the API is on the same host as "
            "git, so repository code could use it: remove it (no session runs glab, and maity "
            "does not use it)"
        )


def _check_session_shell(report: Report, as_user: AsUser, where: str = "") -> None:
    """The SHELL every session gets, looked up as a start does (tmux.Tmux.session_shell). A
    harness runs its commands through it (OpenCode does), so one that is or links to nologin
    or false fails every command, as the service account's nologin did (tsk-fjq2k0sx1n3r)."""
    probe = tmux.probe_shell(as_user, lambda argv: as_user.run(argv))
    if probe.shell is None:
        who = "the host" if not as_user.here else f"sudo to {as_user.user}"
        report.warn(f"{where}the sessions' SHELL is not checked: {who} gave no answer")
    elif not probe.runs:
        report.error(
            f"{where}sessions would get SHELL={probe.shell}, which the agents' user cannot "
            "run: every command a harness runs through it fails; install bash or a POSIX sh "
            "there"
        )
    elif probe.resolved is None:
        report.warn(
            f"{where}sessions get SHELL={probe.shell}, not checked further: where it leads "
            "could not be read (`readlink -f` failed), so nologin or false is not ruled out"
        )
    elif os.path.basename(probe.resolved) in tmux.NOT_A_SHELL:
        report.error(
            f"{where}sessions would get SHELL={probe.shell} ({probe.resolved}), which runs no "
            "command: every command a harness runs through it fails; install bash or a POSIX "
            "sh there"
        )
    else:
        report.ok(f"{where}sessions get SHELL={probe.shell}, not the account's login shell")


def _check_local(report: Report, local: config.Local) -> None:
    _check_agent_path(report, local)
    if shutil.which("tmux") is None:
        report.error("tmux is not installed; the local backend runs every agent in tmux")
    else:
        report.ok("tmux found")
    as_user = local.as_user()
    _check_session_shell(report, as_user)
    if not as_user.direct:
        _check_agent_user(report, local)
        return
    workspaces = local.workspaces
    existing = workspaces if workspaces.exists() else _existing_parent(workspaces)
    if not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
        report.error(f"workspaces {workspaces} cannot be created or written by this user")
    else:
        report.ok(f"workspaces {workspaces}")


def _check_agent_user(report: Report, local: config.Local) -> None:
    """What the agent_user layout needs (§7.6): sudo to the agents' user without a password,
    `maity` importable as that user, and the workspaces and the agents' files writable by it."""
    user = local.agent_user or ""
    as_user = AsUser(user)
    try:
        sudo = as_user.run(["true"], timeout=10)
    except subprocess.TimeoutExpired:  # an installed sudo that did not answer (review A2175)
        report.error(f"`sudo -n -u {user} -- true` did not answer within 10 s")
        return
    except OSError:
        report.error("sudo is not installed; the agent_user layout runs every agent through it")
        return
    if sudo.returncode != 0:
        report.error(
            f"`sudo -n -u {user} -- true` fails; the agent_user layout needs a sudoers rule "
            f"like `{getpass.getuser()} ALL=({user}) NOPASSWD: ALL`"
        )
        return
    report.ok(f"sudo to {user}")
    importable = as_user.run([sys.executable, "-I", "-c", "import maity"], timeout=30)
    if importable.returncode != 0:
        report.error(
            f"{user} cannot run {sys.executable} with maity; install maity where both users "
            "can run it (pipx --global, or a system-wide virtual environment)"
        )
    else:
        report.ok(f"{user} can run maity")
    for what, path in (("workspaces", local.workspaces), ("agents' files", local.agent_files)):
        probe = path if as_user.exists(path) else _existing_parent(path)
        if as_user.run(["test", "-w", str(probe)]).returncode != 0:
            report.error(f"{what} {path} cannot be created or written by {user}")
        else:
            report.ok(f"{what} {path} (as {user})")


def _existing_parent(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def _check_version(
    report: Report, harness: config.Harness, version: str | None, tools_dir: Path | None
) -> None:
    """The installed version against the sandbox-checked one: a warning, or under
    `track = "newest"` a note for a newer one. Above it under `"checked"`, the way back too
    (capabilities.unchecked_warning)."""
    note = capabilities.unchecked_note(harness.id, version, harness.track)
    if note is not None:
        report.note(note)
    warning = capabilities.unchecked_warning(harness, version, tools_dir)
    if warning is not None:
        report.warn(warning)


def _check_harness(
    report: Report,
    harness: config.Harness,
    agent_path: str,
    as_user: AsUser = RUNNER,
    tools_dir: Path | None = None,
    layout: str | None = None,
    state_dir: Path | None = None,
) -> str | None:
    """The lines of `check` for one harness; the binary it found for it, or None."""
    if harness.id == "stub":
        report.ok("harness stub (test adapter)")
        return None
    found = capabilities.probe(harness, agent_path, as_user, tools_dir)
    if harness.id == "antigravity":  # before an install too: agy fails on such a CPU
        _check_agy_cpu(report, managed=tools_dir is not None and keeper.managed(harness))
    if found.reason == "binary_not_found" and tools_dir is not None and harness.install:
        report.ok(f"harness {harness.id}: not installed yet; `serve` installs it (§15.16)")
        if harness.id == "opencode":  # unsandboxed whether installed yet or not
            _check_opencode(report, harness, layout)
        return None
    if found.reason == "binary_not_found" and tools_dir is not None and harness.update != "never":
        report.error(
            f"harness {harness.id}: no version installed by the runner; set install = true"
        )
        return None
    if found.reason == "binary_not_found":
        report.error(f"harness {harness.id}: `{harness.binary}` not found on {agent_path}")
        return None
    if found.reason == "version_failed":
        report.error(f"harness {harness.id}: `{found.path} --version` failed")
        return found.path
    report.ok(f"harness {harness.id}: {found.path} ({found.version})")
    _check_managed_version(report, harness, found.version, tools_dir)
    _check_version(report, harness, found.version, tools_dir)
    if harness.env_file is not None:
        if harness.env_file.is_file():
            _private(report, harness.env_file, f"harness {harness.id} env_file")
        else:
            report.error(f"harness {harness.id}: env_file {harness.env_file} does not exist")
    if harness.id == "claude-code":
        _check_claude_code(
            report, harness, as_user, agent_path, found.version, found.path, state_dir
        )
        _check_user_skill(report, as_user)
    if harness.id == "antigravity":
        _check_antigravity(report, harness, as_user, binary=found.path)
    if harness.id == "opencode":
        _check_opencode(report, harness, layout)
        _check_opencode_flags(report, harness, found.path, agent_path, as_user)
    if harness.id == "codex":
        # The login of whoever runs the agents, as the adapter links it.
        own = None if as_user.user else os.environ.get("CODEX_HOME")
        home = config.home_of(as_user.user) if as_user.user else Path.home()
        login = Path(own or home / ".codex") / "auth.json"
        if not as_user.exists(login, "-f"):
            report.warn(f"harness codex: no login at {login}; agents would start without one")
    return found.path


def _check_agy_cpu(report: Report, managed: bool) -> None:
    """agy fails on a CPU without PCLMULQDQ (seen on a host), so `check` names that before
    anything starts: an error where /proc/cpuinfo shows it missing (Linux x86-64 only), and
    nothing where it cannot be told (installers.pclmul)."""
    found = installers.pclmul()
    if found is False:
        report.error(
            f"harness antigravity: {installers.AGY_CPU}, so no agy agent can start on this host"
            + ("; the runner's install and update refuse it here" if managed else "")
        )
    elif found:
        report.ok("harness antigravity: the CPU has PCLMULQDQ, which agy needs")


def _check_managed_version(
    report: Report, harness: config.Harness, version: str | None, tools_dir: Path | None
) -> None:  # fmt: skip
    """A managed binary whose own version answer is not the version the runner installed was
    changed outside the runner: agy updates itself in the background, and the runner has no
    switch for that (docs/runners.md, Keeping the harness tools current)."""
    if tools_dir is None or not keeper.managed(harness):
        return
    installed = tools.load(tools_dir, harness.id).version
    if installed is not None and version is not None and version != installed:
        report.warn(
            f"harness {harness.id}: the binary answers {version}, but the runner installed "
            f"{installed}; it was changed outside the runner, unchecked by it"
            + (" (agy updates itself)" if harness.id == "antigravity" else "")
        )


def _check_user_skill(report: Report, as_user: AsUser) -> None:
    """A Keep the Why skill the agents' user installed for Claude Code by hand: a placed
    session still sees it beside the one the runner delivers, as a plain `keep-the-why` that
    may be another version and whose files the session cannot read (skills.py, the review of
    #2056). The operator's content, so named, never refused or removed."""
    home = config.home_of(as_user.user) if as_user.user else Path.home()
    found = home / ".claude" / "skills" / skills.NAME
    if as_user.exists(found) or as_user.exists(found, "-L"):
        report.warn(
            f"harness claude-code: {found} is installed for the agents' user; placed sessions "
            f"also get the skill the runner delivers, as `keep-the-why:keep-the-why`, and see "
            "this copy beside it under the plain name"
        )


def _check_opencode(
    report: Report, harness: config.Harness, layout: str | None = None, where: str = "",
) -> None:  # fmt: skip
    """opencode has no OS sandbox the runner switches on, so the deny/allow rules it writes
    are model-steering, not a boundary: an opencode agent runs any command as the agents' OS
    user. Under layout = "single" that user is the runner's own, so the agent can read the
    runner's state, the other clones and logins. Every opencode placement is therefore
    unsandboxed, so `require_sandbox = true` refuses it — an error, the way claude-code and
    antigravity call `capabilities.sandbox_refused` when their sandbox is off; without it the
    residual risk is a warning as before. Both fire on either backend (local through
    `_check_harness`, each ssh host through `_check_host`) whenever the opencode check reaches
    it — a missing binary or a failed `--version` errors out before this, while one the runner
    is still to install is checked here all the same. Unlike agy's `sandbox
    reported off`, this is not a diagnostic the runner might later clear: opencode never has a
    runner-switched OS sandbox to report. An ssh host has no local layout, so it takes the
    generic wording (docs/runners.md#opencode-grok, tsk-nynpvag9zvhh)."""
    risk = (
        "under layout single an agent can run any command as the runner's own user, including "
        "reading the runner's state, the other clones and logins"
        if layout == "single"
        else "an agent can run any command as the agents' user"
    )
    line = f"{where}harness opencode: no OS sandbox; {risk}"
    cite = " (docs/runners.md#opencode-grok, tsk-nynpvag9zvhh)"
    if capabilities.sandbox_refused(harness, False, False):
        report.error(line + ", and require_sandbox = true refuses them" + cite)
    else:
        report.warn(line + cite)


def _check_managed_beside_unsandboxed(report: Report, cfg: config.Config) -> None:
    """In the `single` layout the runner's tools directory belongs to the agents' own user, and
    the runner checks a managed tool on its download only, not at each start. opencode runs
    without an OS sandbox, so its agents can replace the binary another tool's later sessions
    start (docs/runners.md, Keeping the harness tools current). That opencode is itself
    managed changes nothing; its own binary is left out of the list, as its agents can already
    run anything as that user."""
    if cfg.local is None or cfg.local.layout != "single" or "opencode" not in cfg.harnesses:
        return
    others = [
        h.id for h in cfg.harnesses.values()
        if h.id != "opencode" and (h.install or h.update != "never")
    ]  # fmt: skip
    if others:
        report.warn(
            f"harness opencode: no OS sandbox, so under layout single its agents can replace "
            f"the binaries of the tools the runner manages ({', '.join(others)}), which later "
            "sessions start; keep opencode on a runner of its own"
            " (docs/runners.md#keeping-the-harness-tools-current)"
        )


def _check_opencode_flags(
    report: Report, harness: config.Harness, binary: str | None, agent_path: str,
    as_user: AsUser = RUNNER, where: str = "",
) -> None:  # fmt: skip
    """Whether the installed opencode's commands name the flags the adapter passes, for each
    configured mode (capabilities.OPENCODE_FLAGS): OpenCode 2.3's TUI refused `--model` and
    every interactive start exited at once (tsk-daa6e0gfncg0). A flag its `--help` does not
    name is an error, as that start would fail; a help that cannot be read is a warning."""
    if binary is None:
        return
    found = capabilities.opencode_missing_flags(binary, agent_path, harness.modes, as_user)
    for mode, missing in found.items():
        command = " ".join(("opencode", *capabilities.OPENCODE_FLAGS[mode][0]))
        if missing is None:
            report.warn(
                f"{where}harness opencode: `{command} --help` could not be read; whether it "
                f"takes the flags the runner's {mode} start passes is not checked"
            )
        elif missing:
            report.error(
                f"{where}harness opencode: `{command} --help` does not name "
                f"{', '.join(missing)}; the runner's {mode} start passes it, so opencode would "
                "exit at once (tsk-daa6e0gfncg0)"
            )
        else:
            report.ok(f"{where}harness opencode: `{command}` takes the {mode} start's flags")


_AGY_UNTIL = (
    "Until then require_sandbox = true under [harness.antigravity] refuses agy's starts; unset "
    "or false, they go ahead unsandboxed and each says so in the log. Either way this stays an "
    "error"
)


def _check_antigravity(
    report: Report, harness: config.Harness, as_user: AsUser = RUNNER, where: str = "",
    binary: str | None = None,
) -> None:  # fmt: skip
    """agy's sandbox (reported off; whether it can start as a diagnostic, an error where it
    cannot, tsk-xjy2d5617sar), its sign-in, and what of the agents' user's own agy settings
    every agent inherits (§15.3)."""
    here = not where  # an ssh host is Linux
    state = None
    if here and not capabilities.agy_sandbox_platform():
        report.warn(f"{where}harness antigravity: no terminal sandbox on this platform")
    else:
        state = capabilities.agy_sandbox(as_user, binary)
    if state == capabilities.AGY_STARTS:
        report.ok(
            f"{where}harness antigravity: the namespaces agy's terminal sandbox needs start; "
            "agy's sandbox start not verified"
        )
    elif state == capabilities.AGY_PROFILE:
        report.warn(
            f"{where}harness antigravity: the namespaces agy's terminal sandbox needs are "
            "refused here, but an AppArmor profile named for agy is loaded, which may grant agy "
            "its own; not verified (what it attaches to and allows cannot be read unprivileged)"
        )
    elif state == capabilities.AGY_CANNOT:
        report.error(
            f"{where}harness antigravity: agy's terminal sandbox cannot start on this host: the "
            "user namespace's uid_map, gid_map or setgroups write is refused (AppArmor's "
            "restriction of unprivileged user namespaces) and no AppArmor profile lifts that, "
            "so agy runs commands unsandboxed. On Ubuntu an AppArmor profile for agy clears "
            "this: named `agy`, attached to agy's real path, allowing `userns`, loaded as root, "
            "then a restart of the runner (docs/runners.md#antigravity-agy). " + _AGY_UNTIL
        )
    elif state == capabilities.AGY_REFUSED:
        report.error(
            f"{where}harness antigravity: agy's terminal sandbox cannot start on this host: the "
            "kernel or a container refuses user namespaces to the agents' user (the unshare "
            "call itself is refused: a sysctl such as kernel.unprivileged_userns_clone, or a "
            "container's seccomp), so agy runs commands unsandboxed. An AppArmor profile for "
            "agy does not clear this; allowing unprivileged user namespaces there does, then a "
            "restart of the runner (docs/runners.md#antigravity-agy). " + _AGY_UNTIL
        )
    elif state == capabilities.AGY_UNKNOWN:
        report.warn(
            f"{where}harness antigravity: whether agy's terminal sandbox can start is not "
            "checked (no `unshare`, or the probe could not tell)"
        )
    line = (
        f"{where}harness antigravity: sandbox reported off: the runner has not seen agy's "
        "sandbox start; agents run as `sandbox_unavailable`"
    )
    refused = capabilities.sandbox_refused(harness, False, False)
    if refused:
        report.error(line + ", and require_sandbox = true refuses them")
    else:
        report.warn(line)
    try:
        login = capabilities.agy_login(as_user)
        signed_in = as_user.exists(login, "-f")
    except (OSError, KeyError):
        login, signed_in = None, False
    if not signed_in and harness.env_file is None:
        report.warn(
            f"{where}harness antigravity: no sign-in at {login or '~/.gemini'}; sign in "
            "once with `agy` as the agents' user, or agents start without one"
        )
    _check_agy_settings(report, as_user, where)


def _check_agy_settings(report: Report, as_user: AsUser, where: str) -> None:
    """The agents' user's own agy settings, which agy merges into every agent's session:
    their allow rules widen every grant, and global MCP servers run outside the sandbox."""
    try:
        home = as_user.home()
    except (OSError, KeyError):
        return
    try:
        path = home / ".gemini" / "antigravity-cli" / "settings.json"
        settings = _json_bytes(as_user.read_whole(path, SETTINGS_MAX, under=home))
    except OSError:
        settings = None
    permissions = settings.get("permissions") if settings else None
    allow = permissions.get("allow") if isinstance(permissions, dict) else None
    if isinstance(allow, list) and allow:
        report.warn(
            f"{where}harness antigravity: ~/.gemini/antigravity-cli/settings.json allows "
            f"{len(allow)} rule(s) of its own; every agent this runner starts inherits them"
        )
    try:
        path = home / ".gemini" / "config" / "mcp_config.json"
        servers = as_user.read_whole(path, SETTINGS_MAX, under=home).strip()
    except OSError:
        servers = b""
    if servers and servers not in (b"{}", b'{"mcpServers": {}}', b'{"mcpServers":{}}'):
        report.warn(
            f"{where}harness antigravity: ~/.gemini/config/mcp_config.json is not "
            "empty; agy starts its MCP servers for every agent, outside its sandbox"
        )


def _check_agy_workspaces(report: Report, root: Path, as_user: AsUser, where: str = "") -> None:
    """The runner refuses an antigravity start in a workspace folder inside a git work tree
    (§15.3): a `.git` in the workspaces root or above it refuses every one of them."""
    start = workspace.agents_root(root, not as_user.here)
    for directory in (start, *start.parents):
        git = directory / ".git"
        try:
            found = as_user.exists(git) or as_user.exists(git, "-L")
        except OSError:
            found = False
        if found:
            report.error(
                f"{where}harness antigravity: {directory} has an entry .git, so every workspace "
                f"folder under {root} lies inside a git work tree and every antigravity start "
                "is refused (workspace_in_repository); move the workspaces out of it"
            )
            return


def _check_codex_home(report: Report, cfg: config.Config, as_user: AsUser = RUNNER) -> None:
    """Codex's per-placement CODEX_HOME must lie under the workspaces root, which the codex
    sandbox re-opens for the placement, not under a path it hides (the state directory): under
    a hidden path Codex's own sandbox cannot create or run its per-command helper, so no
    command runs and `maity resume` never starts (card tsk-hv7jbgy75zjt). The home sits inside
    the placement scratch (adapters.codex_home), so codex must be a harness that gets one and
    the workspaces root must not be inside the state directory; `check` reports either from the
    local configuration before a placement starts, and does not confirm that the scratch is
    created when a placement actually runs (a runtime fall-back to no scratch is beyond it)."""
    if "codex" not in cfg.harnesses or cfg.local is None:
        return
    if "codex" not in workspace.SCRATCH_HARNESSES:  # a regression guard: no scratch, no home
        report.error(
            "harness codex: no scratch is carved for codex placements, so CODEX_HOME would fall "
            "under the hidden state directory and Codex could run no command"
        )
        return
    workspaces = workspace.agents_root(cfg.local.workspaces, not as_user.here)
    state_dir = cfg.state_dir.resolve() if as_user.here else cfg.state_dir
    if workspaces == state_dir or state_dir in workspaces.parents:
        report.error(
            f"harness codex: the workspaces root {workspaces} is inside the state directory "
            f"{state_dir}, which the codex sandbox hides; Codex's CODEX_HOME would be hidden and "
            "no command could run. Move the workspaces out of the state directory"
        )
    else:
        report.ok(
            f"harness codex: CODEX_HOME lies in each placement's scratch under {workspaces}, "
            "which the codex sandbox re-opens"
        )


def _check_claude_root(
    report: Report,
    cfg: config.Config,
    as_user: AsUser = RUNNER,
    agent_path: str = "",
    binary: str | None = None,
) -> None:
    """A sandboxed Claude Code placement starts only where its sandbox can hide the workspaces
    root (adapters.root_refusal): nothing its commands need may lie under that root. `check`
    reports it from the local configuration before a placement starts: the agents' home, the
    directories of agent_path, the Claude Code binary (`binary`, the one `check` found, else
    the configured one where that is a path), and the runner's directories for the harness
    tools, the skills and the dev venvs. Each as given and, on this machine, as resolved, as a
    start compares them: a link outside the root to a binary inside it is named here too. A
    start's clone is checked at that start."""
    if "claude-code" not in cfg.harnesses or cfg.local is None:
        return
    here = as_user.here
    root = workspace.agents_root(cfg.local.workspaces, not here)
    try:
        home: Path | None = config.home_of(as_user.user) if as_user.user else Path.home()
    except (OSError, KeyError):
        home = None
    needs = [("the agents' home", home)] if home is not None else []
    needs += _path_needs(agent_path)
    configured = cfg.harnesses["claude-code"].binary
    binary = binary or (configured if configured and configured.startswith("/") else None)
    if binary is not None:
        needs.append(("the harness binary", Path(binary)))
    needs += [("tools_dir", cfg.tools_dir), ("skills_dir", cfg.skills_dir),
              ("venvs_dir", cfg.venvs_dir)]  # fmt: skip
    if here:
        needs += [(what, path.resolve()) for what, path in list(needs)]
    _report_claude_root(report, root, needs)


def _path_needs(agent_path: str) -> list[tuple[str, Path]]:
    """The directories of an agent_path, as adapters.root_needs names them."""
    return [("the agent_path entry", Path(entry))
            for entry in agent_path.split(os.pathsep) if entry.startswith("/")]  # fmt: skip


def _report_claude_root(
    report: Report, root: Path, needs: Sequence[tuple[str, Path]], where: str = ""
) -> None:
    """The line of `check` for the workspaces root of a target (`where`: an ssh host's name):
    an error naming what lies under it (adapters.lying_under, compared by the paths' text),
    else that nothing does."""
    found = adapters.lying_under(root, needs)
    if found:
        report.error(
            f"{where}harness claude-code: {'; '.join(found)} lies under the workspaces root "
            f"{root}, which a Claude Code sandbox hides; a sandboxed Claude Code start that "
            "needs it is refused (harness_refused). Set a workspaces root that holds the "
            "clones and nothing the sessions need"
        )
    else:
        report.ok(
            f"{where}harness claude-code: nothing a session needs lies under the workspaces "
            f"root {root}, which is hidden from its commands"
        )


def _check_claude_root_remote(
    report: Report, target: targets.Target, home: Path, binary: str | None,
    configured: str | None = None,
) -> None:  # fmt: skip
    """The same for an ssh host, from what `check` has read there already: the remote home,
    the host's agent_path and the Claude Code binary found on it (else the `configured` one
    where that is a path, as on this machine), under the host's workspaces root. Every path is
    the host's and is compared by its text; nothing is resolved on this machine, and a link on
    the host is not followed."""
    needs = [("the agents' home", home), *_path_needs(target.agent_path)]
    binary = binary or (configured if configured and configured.startswith("/") else None)
    if binary is not None:
        needs.append(("the harness binary", Path(binary)))
    _report_claude_root(report, target.workspaces, needs, f"{target.name}: ")


def _check_claude_code(
    report: Report,
    harness: config.Harness,
    as_user: AsUser = RUNNER,
    agent_path: str = "",
    version: str | None = None,
    binary: str | None = None,
    state_dir: Path | None = None,
) -> None:
    # On the agents' PATH, as their user finds it: that is where the sandbox starts.
    tools = capabilities.claude_sandbox_tools()
    missing = [t for t in tools or () if not capabilities.which(t, agent_path, as_user)]
    line = None
    held = tools is not None and not missing
    if tools is None:
        line = f"harness claude-code: no OS sandbox on {sys.platform}; agents run unsandboxed"
    elif missing:
        line = f"harness claude-code: no OS sandbox ({', '.join(missing)} missing)"
    elif not capabilities.sandbox_version_ok(harness.id, version):
        line = capabilities.sandbox_version_line(version)
    if line is not None:
        refused = capabilities.sandbox_refused(harness, False, held)
        (report.error if refused else report.warn)(line)
    else:
        report.ok(f"harness claude-code: OS sandbox ({', '.join(tools or ())})")
        # The settings first: the headless probe runs, and its pass is kept, only under
        # settings a start accepts.
        clean = _check_claude_hooks(report, as_user, "")
        clean = _check_claude_socket_settings(report, as_user, "") and clean
        if tools == ("bwrap", "socat"):  # bubblewrap's nesting; Seatbelt has none
            _check_claude_nesting(report, agent_path, as_user)
            record = None if state_dir is None else ProbeRecord(state_dir, "local", version)
            _check_claude_seccomp(report, as_user, "", binary, agent_path, record, clean)
    _check_worktree_guard(report, as_user, "", version)
    _check_claude_settings(report, as_user, "")


def _check_claude_nesting(report: Report, agent_path: str, as_user: AsUser) -> None:
    """Only a refused mapping is an error: it is what makes every sandboxed command fail. A
    probe that could not tell says so, without blaming the host (cli/context/runner.md)."""
    found = capabilities.claude_nested_userns(agent_path, as_user)
    if found.outcome == "ok":
        report.ok("harness claude-code: a user namespace starts inside bubblewrap")
    elif found.outcome == "refused":
        report.error(
            "harness claude-code: a user namespace does not start inside bubblewrap "
            f"({found.detail}), so every sandboxed command fails (subagents included) while "
            "the session itself starts; on Ubuntu this is AppArmor's "
            'bwrap-userns-restrict profile: see docs/runners.md, "Ubuntu: nested user '
            'namespaces"'
        )
    elif found.outcome == "missing":
        report.warn(
            f"harness claude-code: not on agent_path: {found.detail}; whether a user "
            "namespace starts inside bubblewrap is not checked"
        )
    else:
        report.warn(
            "harness claude-code: could not tell whether a user namespace starts inside "
            f"bubblewrap ({found.detail})"
        )


# Configured, not seen working: the hook rests on Claude Code's documented behaviour, which no
# check here runs (cli/context/runner.md).
WORKTREES_OFF = (
    "harness claude-code: placements are set up without git worktrees (EnterWorktree and git "
    "worktree denied; a WorktreeCreate hook refuses worktree creation; not confirmed on this "
    "Claude Code version)"
)
# Claude Code's working trees: a leftover directory there alone does not stop maity's git.
CLAUDE_WORKTREES = Path(".claude", "worktrees")
# git's registration of a worktree: while it holds an entry maity runs no git in the clone.
GIT_WORKTREES = Path(".git", "worktrees")


def _check_worktree_guard(report: Report, as_user: AsUser, where: str, version: str | None) -> None:
    """The worktree guard as the runner's settings configure it, or a warning, sandbox or not,
    where the hook is not written (a version older than CLAUDE_WORKTREE_HOOK_MIN, or unknown)
    or would not run (capabilities.claude_hooks_off): then only the deny rules hold. It reports
    the configuration, it runs nothing. Under the sandbox `_check_claude_hooks` already reports
    the refused starts as an error; this line stays a warning, never an ok after it."""
    why: str | None
    if not capabilities.worktree_hook_version_ok(version):
        oldest = ".".join(str(part) for part in capabilities.CLAUDE_WORKTREE_HOOK_MIN)
        why = f"version {version or 'unknown'} is older than {oldest} or unknown"
        written = "the runner writes no WorktreeCreate hook"
    else:
        why = capabilities.claude_hooks_off(as_user)
        written = "the runner's WorktreeCreate hook does not run"
    if why is None:
        report.ok(f"{where}{WORKTREES_OFF}")
        return
    report.warn(
        f"{where}harness claude-code: {why}, so {written} and a subagent's worktree isolation "
        "is not refused; the EnterWorktree and git worktree denies remain"
    )


def _check_leftover_worktrees(
    report: Report, cfg: config.Config, as_user: AsUser, host: str = "", where: str = ""
) -> None:
    """A warning per clone the runner recorded on this target (`workspaces.json`; the clones
    it made, kept or not) that holds a registered worktree or a leftover directory under
    `.claude/worktrees/`. Read-only: the runner clears a `.claude/worktrees/` leftover only at
    the placement's next start (worktree.py)."""
    for key, entry in sorted(workspace.records(cfg.state_dir).items()):
        # `host:/path` for an ssh target, the bare path for the local one (Place.key); a
        # Windows drive letter is no host, as the remote path is always absolute POSIX.
        on_host, _, path = key.partition(":")
        if not path.startswith("/") or key.startswith("/"):
            on_host, path = "", key
        if on_host != host:
            continue
        repo = Path(path) / workspace.REPO if workspace.recorded_layout(entry) else Path(path)
        if _holds_entries(as_user, repo / GIT_WORKTREES):
            report.warn(f"{where}clone {repo} {_registered(repo, as_user)}")
        # Only a real directory there is what the start's prune removes (worktree._is_real_dir);
        # a file or a link there neither stops maity's git nor is removed, so it is not named.
        elif _holds_entries(as_user, repo / CLAUDE_WORKTREES, directories=True):
            report.warn(
                f"{where}clone {repo} holds a leftover directory under .claude/worktrees/ with "
                "no registration; it does not stop maity's git, and the runner clears it at the "
                "placement's next start"
            )


BLOCKS_GIT = "so maity runs no git there and `maity report` and `maity gh` fail"


def _registered(repo: Path, as_user: AsUser) -> str:
    """What a clone's worktree registration means, by the start prune's own rule
    (worktree.registrations): cleared at the next start, or left for a person. Read here as
    the runner's own user only; through sudo or ssh the kind is not told apart."""
    counts = worktree.registrations(str(repo)) if as_user.direct else None
    if counts is None or sum(counts) == 0:
        return (
            f"holds a git worktree registration (.git/worktrees), {BLOCKS_GIT}; the runner "
            "clears one whose working tree is under .claude/worktrees/ at the placement's next "
            "start, uncommitted work in it included, and leaves any other for a person"
        )
    if counts[1]:
        return (
            f"holds a git worktree registration (.git/worktrees) the runner's start does not "
            f"clear (its working tree is not under .claude/worktrees/), {BLOCKS_GIT}; a person "
            "removes it outside the session (`git worktree remove` or `git worktree prune`)"
        )
    return (
        f"holds a git worktree registration (.git/worktrees) of a working tree under "
        f".claude/worktrees/, {BLOCKS_GIT}; the runner clears it at the placement's next start, "
        "uncommitted work in it included"
    )


def _holds_entries(as_user: AsUser, path: Path, directories: bool = False) -> bool:
    """Whether the directory `path` has any entry (with `directories`, any real directory, a
    link to one not counted), as the agents' user sees it; a missing or unreadable one counts
    as none (check warns, it does not refuse). The directory and its parent (`.claude`,
    `.git`) are tested with `test -L`, and a link as either counts as none; the clone's path
    above them is the runner's own record and is not tested. Only a boolean reaches the
    operator."""
    try:
        if not as_user.exists(path, "-d") or any(
            as_user.exists(part, "-L") for part in (path.parent, path)
        ):
            return False
        if as_user.direct:
            with os.scandir(path) as listed:
                return any(not directories or e.is_dir(follow_symlinks=False) for e in listed)
        kind = ["-type", "d"] if directories else []  # find follows no link without -L
        done = as_user.run(["find", str(path), "-mindepth", "1", "-maxdepth", "1", *kind,
                            "-print", "-quit"])  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and bool(done.stdout.strip())


@dataclass(frozen=True)
class ProbeRecord:
    """Where `check` keeps the Claude Code version whose probe passed (capabilities.
    PROBE_FILE): the state directory, the target's name and the installed version."""

    state_dir: Path
    target: str
    version: str | None


def _check_claude_seccomp(
    report: Report,
    as_user: AsUser,
    where: str,
    binary: str | None,
    agent_path: str,
    record: ProbeRecord | None = None,
    settings_clean: bool = True,
) -> None:
    """Linux only: what Claude Code's seccomp step needs from the host (capabilities.
    claude_seccomp). Anything but `ok` is an error: the supervisor starts no sandboxed Claude
    Code placement on it, an unreadable answer included. On `ok`, the headless probe, only
    when the hook and socket settings are clean (`settings_clean`): otherwise it is not run
    and no pass is kept, as for a probe that did not pass."""
    found = capabilities.claude_seccomp(as_user)
    if found.outcome != "ok":
        report.error(f"{where}{capabilities.claude_seccomp_line(found)}")
        _probe_stale(report, where, record)
        return
    report.ok(
        f"{where}harness claude-code: seccomp for blocking Unix sockets: machine "
        f"{found.arch}, kernel seccomp filtering present"
    )
    if binary is None:
        return
    if not settings_clean:
        _keep_probe(report, where, record, False)
        report.warn(f"{where}harness claude-code: probe not run: the settings above refuse "
                    "every sandboxed start")  # fmt: skip
        _probe_stale(report, where, record)
        return
    _check_claude_socket_probe(report, as_user, where, binary, agent_path, record)


def _probe_stale(report: Report, where: str, record: ProbeRecord | None) -> None:
    """What a start on this target will warn about: the installed version is not the one
    whose probe last passed (capabilities.probe_stale_line). An error here, so the operator
    sees it; a start only logs it. Called only where the probe did not pass in this run,
    after its record was updated, so a fresh pass never reads as stale."""
    if record is None or not record.state_dir.is_dir():
        return
    passed = capabilities.probe_passed(record.state_dir, record.target)
    stale = capabilities.probe_stale_line(passed, record.version)
    if stale is not None:
        report.error(f"{where}{stale}")


def _keep_probe(report: Report, where: str, record: ProbeRecord | None, passed: bool) -> None:
    """Record the probed version as passed, or forget the target's record when it did not
    pass. The service reads it at each start (supervisor._probe_warning)."""
    if record is None or not record.state_dir.is_dir():  # `check` reports the directory
        return
    try:
        capabilities.record_probe(record.state_dir, record.target,
                                  record.version if passed else None)  # fmt: skip
    except (OSError, state.StateError) as exc:
        report.warn(f"{where}harness claude-code: the probe result is not kept "
                    f"({textsafe.inline(str(exc))[:160]})")  # fmt: skip


def _check_claude_socket_probe(
    report: Report,
    as_user: AsUser,
    where: str,
    binary: str,
    agent_path: str,
    record: ProbeRecord | None = None,
) -> None:
    """One headless run of Claude Code (capabilities.claude_socket_probe), here and never at a
    start; anything but the runtime's line that it applied the filter is an error. Its result
    is kept per target for the service's start warning."""
    probe = capabilities.claude_socket_probe(binary, agent_path, as_user)
    _keep_probe(report, where, record, probe.outcome == "ok")
    if probe.outcome != "ok":
        _probe_stale(report, where, record)
    if probe.outcome == "ok":
        report.ok(f"{where}harness claude-code: probe run: Unix socket blocking applied")
    elif probe.outcome == "off":
        report.error(
            f"{where}harness claude-code: probe run: Unix socket blocking is off "
            f"({probe.detail}); Claude Code placements must not run here"
        )
    else:
        report.error(
            f"{where}harness claude-code: probe run: Unix socket blocking not confirmed "
            f"({probe.detail}); treat Claude Code placements here as unprotected"
        )


def _check_claude_hooks(report: Report, as_user: AsUser, where: str) -> bool:
    """With the sandbox on, the runner's hook must run: settings that switch hooks off
    refuse every start of a sandboxed agent (supervisor), so `check` says so as an error.
    True when the settings are clean."""
    why = capabilities.claude_hooks_off(as_user)
    if why is None:
        report.ok(f"{where}harness claude-code: hooks are not switched off")
        return True
    report.error(f"{where}{capabilities.claude_hooks_line(why)}")
    return False


def _check_claude_socket_settings(report: Report, as_user: AsUser, where: str) -> bool:
    """With the sandbox on, the managed and the agents' user's settings must carry no Unix
    socket setting (capabilities.SOCKET_SETTINGS): such settings refuse every start of a
    sandboxed agent (supervisor), so `check` says so as an error. True when they are clean."""
    why = capabilities.claude_socket_settings(as_user)
    if why is None:
        report.ok(
            f"{where}harness claude-code: the managed and user settings carry no Unix socket "
            "setting"
        )
        return True
    report.error(f"{where}{capabilities.claude_socket_settings_line(why)}")
    return False


def _check_claude_settings(report: Report, as_user: AsUser, where: str) -> None:
    """The agents' user's own Claude Code settings (here, through sudo, or on a host):
    agents start with --setting-sources user, so they inherit its rules and hooks."""
    try:
        home = as_user.home()
        path = home / ".claude" / "settings.json"
        settings = _json_bytes(as_user.read_whole(path, SETTINGS_MAX, under=home))
    except (OSError, KeyError):
        settings = None
    if settings is None:
        return
    permissions = settings.get("permissions")
    allow = permissions.get("allow") if isinstance(permissions, dict) else None
    if isinstance(allow, list) and allow:
        report.warn(
            f"{where}harness claude-code: ~/.claude/settings.json allows {len(allow)} rule(s) "
            "of its own; every agent this runner starts inherits them"
        )
    if settings.get("hooks"):
        report.warn(f"{where}harness claude-code: ~/.claude/settings.json defines hooks; "
                    "agents run them")  # fmt: skip


def _check_ssh(report: Report, cfg: config.Config, only: str | None) -> None:
    """The runner's side of the ssh backend, then each host (§5.4): reached with the
    runner's own known_hosts only, so an unknown or changed host key fails here."""
    assert cfg.ssh is not None  # noqa: S101 - the caller checks it
    if shutil.which("ssh") is None:
        report.error("ssh is not installed; the ssh backend reaches every host through it")
        return
    known = cfg.ssh.known_hosts
    if not known.is_file():
        report.error(f"known_hosts {known} does not exist; add each host's key to it")
    else:
        _check_config_file(report, known)
        report.ok(f"known_hosts {known}")
    if cfg.ssh.identity == "agent":
        if not os.environ.get("SSH_AUTH_SOCK"):
            report.error('identity = "agent" needs an ssh agent (SSH_AUTH_SOCK is not set)')
    elif not Path(cfg.ssh.identity).expanduser().is_file():
        report.error(f"identity {cfg.ssh.identity} does not exist")
    else:
        _private(report, Path(cfg.ssh.identity).expanduser(), "identity")
    # ssh's %C is 40 hex characters, and ssh binds the master's socket first under a
    # temporary name: the path plus `.` and 16 random characters must fit as well, within
    # this host's limit (107 bytes on Linux, 103 on macOS and the BSDs: tsk-yep9ahkfe4j0).
    socket = cfg.state_dir / "ssh" / ("0" * 40)
    if len(os.fsencode(socket)) + targets.CONTROL_SUFFIX > adapters.SOCKET_PATH_MAX:
        report.error(
            f"state_dir {cfg.state_dir} is too long for ssh's connection sockets "
            f"(<state_dir>/ssh/<40 hex> plus ssh's {targets.CONTROL_SUFFIX}-byte temporary "
            f"suffix must stay within {adapters.SOCKET_PATH_MAX} bytes on this system); "
            "choose a shorter hub.state_dir"
        )
    hosts = [t for t in targets.ssh_hosts(cfg) if only is None or t.name == only]
    if not hosts:
        report.error(f"no host named {textsafe.inline(only or '')} in backend.ssh.hosts")
    for target in hosts:
        _check_host(report, cfg, target)


def _check_host(report: Report, cfg: config.Config, target: targets.Target) -> None:
    name, as_user = target.name, target.as_user
    try:
        home = as_user.home()
    except OSError as exc:
        report.error(f"{name}: {textsafe.inline(str(exc))[:200]}")
        return
    report.ok(f"{name}: reached, host key known")
    tools = ("tmux", "git", "maity")
    # A connection lost mid-lookup keeps the rows that arrived; the rest are named missing.
    paths = capabilities.which_paths(as_user, tools, target.agent_path, partial=True)
    for tool in tools:
        if paths.get(tool):
            report.ok(f"{name}: {tool} found on agent_path")
        else:
            report.error(f"{name}: `{tool}` is not on agent_path ({target.agent_path})")
    _check_session_shell(report, as_user, f"{name}: ")
    probes, sandbox, held = targets.probe_remote(as_user, cfg.harnesses, target.agent_path)
    for harness in cfg.harnesses.values():
        probe = probes[harness.id]
        if harness.id == "stub":
            report.ok(f"{name}: harness stub (test adapter)")
        elif probe.reason is not None:
            report.error(f"{name}: harness {harness.id}: {probe.reason.replace('_', ' ')}")
        else:
            report.ok(f"{name}: harness {harness.id}: {probe.path} ({probe.version})")
            # No tool is managed on an ssh host: the way back is to install it by hand.
            warning = capabilities.unchecked_warning(harness, probe.version, None)
            if warning is not None:
                report.warn(f"{name}: {warning}")
            note = capabilities.unchecked_note(harness.id, probe.version, harness.track)
            if note is not None:
                report.note(f"{name}: {note}")
            if harness.id == "claude-code" and not sandbox.get(harness.id):
                if capabilities.sandbox_version_ok(harness.id, probe.version):
                    line = f"{name}: harness claude-code: no OS sandbox (bwrap or socat missing)"
                else:
                    line = f"{name}: {capabilities.sandbox_version_line(probe.version)}"
                refused = capabilities.sandbox_refused(harness, False, harness.id in held)
                (report.error if refused else report.warn)(line)
            elif harness.id == "claude-code":
                record = ProbeRecord(cfg.state_dir, name, probe.version)
                where = f"{name}: "
                clean = _check_claude_hooks(report, as_user, where)
                clean = _check_claude_socket_settings(report, as_user, where) and clean
                _check_claude_seccomp(report, as_user, where, probe.path, target.agent_path,
                                      record, clean)  # fmt: skip
            if harness.id == "claude-code":
                _check_worktree_guard(report, as_user, f"{name}: ", probe.version)
            if harness.id == "antigravity":
                _check_antigravity(report, harness, as_user, f"{name}: ", probe.path)
            if harness.id == "opencode":
                _check_opencode(report, harness, where=f"{name}: ")
                _check_opencode_flags(
                    report, harness, probe.path, target.agent_path, as_user, f"{name}: "
                )
    root = target.workspaces
    probe_dir = root if as_user.exists(root, "-d") else root.parent
    if as_user.run(["test", "-w", str(probe_dir)]).returncode != 0:
        report.error(f"{name}: workspaces {root} cannot be created or written")
    else:
        report.ok(f"{name}: workspaces {root}")
    if "claude-code" in cfg.harnesses:
        _check_claude_root_remote(report, target, home, probes["claude-code"].path,
                                  cfg.harnesses["claude-code"].binary)  # fmt: skip
        _check_claude_settings(report, as_user, f"{name}: ")
        _check_leftover_worktrees(report, cfg, as_user, target.host, f"{name}: ")
    if "antigravity" in cfg.harnesses:
        _check_agy_workspaces(report, root, as_user, f"{name}: ")
    if as_user.run(["sudo", "-n", "true"]).returncode == 0:
        report.warn(f"{name}: the remote user has sudo without a password; agents have it too")


def _json_bytes(raw: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _check_hub(report: Report, cfg: config.Config) -> None:
    try:
        base = hub.hub_base(cfg.hub_url)
        hub.get_text(f"{base}{hub.API}/health", timeout=HEALTH_TIMEOUT)
    except hub.HubError as exc:
        report.error(f"hub: {exc}")
        return
    report.ok(f"hub {base} answers")
    paired = state.load_state(cfg.state_dir, name=STATE_FILE)
    if paired.get("hub") and paired["hub"] != base:
        report.error(
            f"the credential in {cfg.state_dir} was issued by {safe_url(paired['hub'])}, "
            f"not by {base}"
        )


def cmd_check(args: argparse.Namespace) -> int:
    if args.explain:
        print(explain(), end="")
        return 0
    path = config.path_of(args.config)
    report = Report()
    try:
        cfg = config.load(path)
    except config.ConfigError as exc:
        for problem in exc.problems:
            report.error(problem)
        report.print()
        return 1
    report.ok(f"configuration {path}")
    for problem in config.unsupported(cfg):
        report.error(problem)
    _check_config_file(report, path)
    _check_state(report, cfg)
    _check_repositories(report, cfg)
    _check_forges(report, cfg)
    _check_push_keys(report, cfg)
    _check_forge_tokens(report, cfg)
    _check_git(report, cfg)
    _check_skills(report, cfg)
    if cfg.ssh is not None:
        _check_ssh(report, cfg, getattr(args, "target", None))
    elif getattr(args, "target", None):
        report.error("--target is for the ssh backend")
    if cfg.local is not None:
        _check_local(report, cfg.local)
        agent_path = capabilities.agent_path(cfg, os.environ.get("PATH", ""))
        if shutil.which("maity", path=agent_path) is None:
            report.error(f"`maity` is not on agent_path ({agent_path}); every agent runs it")
        else:
            report.ok("maity found on agent_path")
        _check_grant_programs(report, cfg, agent_path)
        _check_glab_login(report, cfg.local)
        binaries = {}
        as_user = cfg.local.as_user()
        for harness in cfg.harnesses.values():
            binaries[harness.id] = _check_harness(
                report, harness, agent_path, as_user, cfg.tools_dir, cfg.local.layout,
                cfg.state_dir,
            )  # fmt: skip
        _check_managed_beside_unsandboxed(report, cfg)
        if "antigravity" in cfg.harnesses:
            _check_agy_workspaces(report, cfg.local.workspaces, as_user)
        if "codex" in cfg.harnesses:
            _check_codex_home(report, cfg, as_user)
        if "claude-code" in cfg.harnesses:
            _check_claude_root(report, cfg, as_user, agent_path, binaries.get("claude-code"))
            _check_leftover_worktrees(report, cfg, as_user)
    if not args.offline:
        _check_hub(report, cfg)
    report.print()
    return 1 if report.failed else 0


# --- serve and status ------------------------------------------------------------------------


def cmd_unit(args: argparse.Namespace) -> int:
    """The systemd unit shipped in the package, to stdout."""
    print(resources.files("maity_runner").joinpath(UNIT).read_text(encoding="utf-8"), end="")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    return serve.serve(config.path_of(args.config))


def _alive(pid: Any) -> bool:
    """Whether `pid` is a running `maity-runner serve`; a reused pid is not."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return True  # no /proc: the signal check is all there is
    # `maity-runner serve` (its script), `python -m maity_runner serve` (the unit install
    # writes), or `maity runner serve` from before the split.
    runner = any(
        word in (b"runner", b"maity_runner", b"maity-runner") or word.endswith(b"/maity-runner")
        for word in command
    )
    return runner and b"serve" in command


def cmd_tools(args: argparse.Namespace) -> int:
    """The tools this runner installs and updates (§15.16), from its tools directory only;
    `rollback` makes the kept version the one new sessions start with. Never contacts the
    hub: a running `serve` notices within a minute and tells the hub."""
    cfg = config.load(config.path_of(args.config))
    managed = {h.id: h for h in cfg.harnesses.values() if h.install or h.update != "never"}
    if getattr(args, "tools_action", None) == "rollback":
        if args.tool not in managed:
            print(f"{args.tool}: not a tool this runner installs or updates", file=sys.stderr)
            return 1
        try:
            done = tools.rollback(cfg.tools_dir, args.tool, cap=keeper.cap(managed[args.tool]))
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(
            f"{args.tool}: new sessions start with {done.version}; {done.previous_version} "
            "stays for a second rollback; running sessions keep the version they started with"
        )
        return 0
    rows = [
        tools.report(cfg.tools_dir, h.id, install=h.install, update=h.update,
                     sessions_on_older=0)  # fmt: skip
        for h in managed.values()
    ]
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no tool is installed or updated by this runner (harness install / update)")
    for row in rows:
        state_text = row["state"] + (f": {row['reason']}" if row["reason"] else "")
        # From the active `track`, not the last check's: a switch shows at once.
        target = tools.hold(row["latest"], keeper.cap(managed[row["id"]]))
        held = f" (held at {target}: track = checked)" if target else ""
        print(
            f"{row['id']}: {row['version'] or '-'} ({state_text}); kept "
            f"{row['previous_version'] or '-'}; latest {row['latest'] or '-'}{held}; "
            f"checked {row['checked_at'] or 'never'}"
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """The local view, from the state directory only; never contacts the hub."""
    cfg = config.load(config.path_of(args.config))
    paired = state.load_state(cfg.state_dir, name=STATE_FILE)
    current = state.load_state(cfg.state_dir, name=serve.STATUS_FILE)
    running = _alive(current.get("pid"))
    # The supervisor's own record of each placement: its state and, while one runs, the
    # line to attach to its session (the agents keep running without the service).
    actual = state.load_state(cfg.state_dir, name=supervisor.ACTUAL_FILE)
    placements = []
    for placement in current.get("placements") or []:
        if not isinstance(placement, dict):
            continue
        rec = actual.get(str(placement.get("id")))
        rec = rec if isinstance(rec, dict) else {}
        live = rec.get("state") in ("starting", "running")
        hint = rec.get("session_hint") if live else None
        sizes = {k: rec.get(k) if type(rec.get(k)) is int else None
                 for k in ("clone_bytes", "scratch_bytes")}  # fmt: skip
        placements.append({**placement, "state": rec.get("state"),
                           "attach": hint if isinstance(hint, str) else None,
                           **sizes})  # fmt: skip
    view: dict[str, Any] = {
        "hub": paired.get("hub"),
        "runner_id": paired.get("runner_id"),
        "service": "running" if running else "not running",
        "connected": bool(current.get("connected")) and running,
        **{k: current.get(k) for k in ("session_id", "error", "retry_at", "updated_at")},
        "placements": placements,
    }
    if getattr(args, "removed", False):
        # What the runner removed (§15.5), newest last; from the state directory only.
        view["removed"] = scratch.removals(cfg.state_dir, REMOVED_SHOWN) if cfg.state_dir.is_dir() \
            else []  # fmt: skip
    if args.json:
        print(json.dumps(view, indent=2))
        return 0
    show = textsafe.inline  # every string here came from the hub or a file it wrote
    print(f"runner   {show(view['runner_id'] or 'not paired')} on {show(view['hub'] or '-')}")
    connection = "connected" if view["connected"] else "not connected"
    print(f"service  {view['service']}, {connection} (as of {show(view['updated_at'] or '-')})")
    if view["error"]:
        retry = f"; next try {show(view['retry_at'])}" if view["retry_at"] and running else ""
        print(f"last     {show(view['error'])}{retry}")
    for placement in view["placements"]:
        print(
            f"placement {show(placement.get('id'))}  {show(placement.get('project'))}  "
            f"generation {show(placement.get('generation'))}  "
            f"desired {show(placement.get('desired'))}  "
            f"state {show(placement.get('state') or '-')}"
        )
        if placement["attach"]:
            print(f"  attach   {show(placement['attach'])}")
        if placement["clone_bytes"] is not None or placement["scratch_bytes"] is not None:
            print(f"  disk     clone {_bytes(placement['clone_bytes'])}, "
                  f"scratch {_bytes(placement['scratch_bytes'])}")  # fmt: skip
    for entry in view.get("removed") or []:
        print(f"removed  {show(entry.get('at'))}  {show(entry.get('placement'))}  "
              f"{_bytes(entry.get('size_bytes'))}  {show(entry.get('why'))}  "
              f"{show(entry.get('path'))}")  # fmt: skip
    return 0


def _bytes(value: Any) -> str:
    """A size for a person: `-` when unknown."""
    if type(value) is not int:
        return "-"
    if value < 1024:
        return f"{value} B"
    amount = float(value)
    for unit in ("KiB", "MiB", "GiB"):
        amount /= 1024
        if amount < 1024 or unit == "GiB":
            break
    return f"{amount:.1f} {unit}"


def _seconds(value: str) -> int:
    seconds = int(value)
    if seconds < 0:
        raise argparse.ArgumentTypeError("0 or more seconds")
    return seconds


def _operate(name: str) -> Any:
    """A handler for one of `operate`'s commands: the configuration first, its refusals as
    this module's (exit 2)."""

    def handler(args: argparse.Namespace) -> int:
        cfg = config.load(config.path_of(args.config))
        try:
            result: int = getattr(operate, name)(cfg, args)
        except operate.Refused as exc:
            raise Refused(str(exc)) from None
        return result

    return handler


def _installer(command: Any) -> Any:
    """install/uninstall, their refusals as this module's (exit 2)."""

    def handler(args: argparse.Namespace) -> int:
        try:
            result: int = command(args)
        except install.Refused as exc:
            raise Refused(str(exc)) from None
        return result

    return handler


# --- parser ----------------------------------------------------------------------------------


def add_parser(rsub: Any, fmt: type[argparse.HelpFormatter]) -> None:
    """The operator's commands, each a subcommand of `maity-runner` (maity_runner.cli). What
    the runner starts on the agents' side is `maity runner <op>` in `maity`
    (maity.runner.internal)."""
    r = rsub.add_parser(
        "pair",
        help="exchange a pairing code for the runner's credential",
        description="Exchange the single-use pairing code for the runner's credential and store "
        "it under state_dir (0600, never printed). Without a configuration, writes one with the "
        "hub and the default state_dir. A configuration for another hub is refused.",
        formatter_class=fmt,
    )
    r.add_argument("url", help="the pairing URL (https://<hub>/r/<token>)")
    code = r.add_mutually_exclusive_group(required=True)
    code.add_argument("--code", help="the single-use pairing code")
    code.add_argument("--code-file", help="read the code from this file, or stdin with -")
    r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    r.set_defaults(handler=cmd_pair)

    r = rsub.add_parser(
        "check",
        help="validate the configuration and this machine; exits 1 on any error",
        description="Validate the configuration, the state directory, tmux and the workspaces, "
        "each harness's binary and version, sandbox prerequisites and the harness settings "
        "agents would inherit, then GET /health on the hub. On the ssh backend each host is "
        "reached and checked for tmux, git, maity, the harnesses and its workspaces. Nothing "
        "else is sent.",
        formatter_class=fmt,
    )
    r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    r.add_argument(
        "--explain",
        action="store_true",
        help="print what is required and the defaults of the keys it lists, and stop",
    )
    r.add_argument("--offline", action="store_true", help="do not contact the hub")
    r.add_argument("--target", help="ssh backend: check only this host")
    r.set_defaults(handler=cmd_check)

    r = rsub.add_parser(
        "serve",
        help="the runner service: connect to the hub and follow its placements",
        description="Say hello to the hub, hold the runner's event stream and re-read the "
        "placements on every wake. Logs to standard error. Exits 0 on SIGTERM (agents keep "
        f"running) and {serve.EXIT_CONFIG} on a revoked credential or a configuration the hub "
        "refuses, which the systemd unit does not restart.",
        formatter_class=fmt,
    )
    r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    r.set_defaults(handler=cmd_serve)

    r = rsub.add_parser(
        "status",
        help="the local view: service, connection, placements; does not contact the hub",
        description="Print what the running service last wrote to the state directory.",
        formatter_class=fmt,
    )
    r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    r.add_argument("--json", action="store_true", help="print it as JSON")
    r.add_argument(
        "--removed", action="store_true",
        help=f"also the last {REMOVED_SHOWN} scratch directories the runner removed",
    )  # fmt: skip
    r.set_defaults(handler=cmd_status)

    r = rsub.add_parser(
        "tools",
        help="the tools this runner installs and updates; `rollback <tool>` goes back",
        description="List the harness tools this runner installs or updates (harness "
        "install / update): the version new sessions start with, the one kept, the latest "
        "found. `rollback <tool>` swaps the two for new sessions; a second rollback swaps "
        "back. Reads the tools directory only; a running serve picks the change up.",
        formatter_class=fmt,
    )
    r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    r.add_argument("--json", action="store_true", help="print it as JSON")
    r.set_defaults(handler=cmd_tools)
    tsub = r.add_subparsers(dest="tools_action")
    rb = tsub.add_parser(
        "rollback",
        help="new sessions start with the kept version",
        description="Make the kept version the one new sessions start with (§15.16).",
        formatter_class=fmt,
    )
    rb.add_argument("tool", help="a harness id, e.g. codex")
    rb.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
    rb.set_defaults(handler=cmd_tools, json=False)

    r = rsub.add_parser(
        "unit",
        help="print the systemd unit for running serve as a service",
        description="Print the systemd unit shipped with this package; its comments say how "
        "to install it by hand (`maity-runner unit > /etc/systemd/system/maity-runner.service`). "
        "`sudo maity-runner install` does those steps.",
        formatter_class=fmt,
    )
    r.set_defaults(handler=cmd_unit)

    r = rsub.add_parser(
        "install",
        help="as root: set this machine up to run the runner as a systemd service",
        description=f"Linux with systemd and tmux, as root. Creates the {install.USER} system "
        f"user and {install.HOME} (state, workspaces), writes {install.CONFIG} and "
        f"{install.UNIT_PATH} with the path of this maity-runner, pairs as {install.USER}, "
        "enables the service and runs `maity-runner check`. Existing files are left as they are "
        "unless --force; a unit install wrote before the runner was its own package (it starts "
        "`maity runner serve`) is updated, and one edited by hand is refused. While the "
        "configuration is not one serve would accept (no [limits] or [harness.<id>] yet), the "
        "service is enabled but not started, and what is missing is "
        "listed. Running it again is safe: it creates only what is missing and pairs only an "
        "unpaired runner; an already paired one needs no code. The paths are fixed; other paths "
        "are the manual steps of `maity-runner unit`. Anything on those paths that is not as "
        "install would have made it (a link, another owner, a directory or a file of root's "
        "others can write) stops it before any change; a mode that only differs from "
        "install's is set back. The workspaces a kept configuration names are not checked.",
        formatter_class=fmt,
    )
    r.add_argument("url", help="the pairing URL (https://<hub>/r/<token>)")
    code = r.add_mutually_exclusive_group()
    code.add_argument("--code", help="the single-use pairing code")
    code.add_argument("--code-file", help="read the code from this file, or stdin with -")
    r.add_argument("--force", action="store_true", help="rewrite the configuration and the unit")
    r.set_defaults(handler=_installer(install.cmd_install))

    r = rsub.add_parser(
        "uninstall",
        help="as root: stop and remove the runner's systemd service",
        description=f"Stops and disables the service, ends the agents it started (`stop-all`) "
        f"and removes {install.UNIT_PATH}; when stopping fails, nothing is removed unless "
        f"--force. With --purge also {install.HOME} (state, credential, workspaces with any "
        f"unpushed work), {install.CONFIG.parent} and the {install.USER} user, if install made "
        f"them ({install.RECORD} says so); otherwise --purge refuses before any change "
        f"while either directory exists. When it cannot tell that the agents stopped (no "
        "configuration, one that does not load), it removes nothing either, and those are "
        "checked before the service is disabled. --purge removes the account first, so a "
        "failed userdel leaves the account, its files and the configuration for the next "
        "--purge; the unit is already gone by then. "
        "The hub keeps listing the runner until it is removed in the dashboard.",
        formatter_class=fmt,
    )
    r.add_argument("--purge", action="store_true", help="also remove state, workspaces and user")
    r.add_argument(
        "--force", action="store_true", help="go on when stopping the service or its agents fails"
    )
    r.set_defaults(handler=_installer(install.cmd_uninstall))

    def runner_cmd(name: str, summary: str, description: str) -> argparse.ArgumentParser:
        r: argparse.ArgumentParser = rsub.add_parser(
            name, help=summary, description=description, formatter_class=fmt
        )
        r.add_argument("--config", help=f"configuration file (default {config.DEFAULT_PATH})")
        return r

    r = runner_cmd(
        "logs",
        "an agent's session output, from this host",
        "Print a placement's log (logs/<placement>.log in the agents' files directory: the "
        "state directory in the single layout, ~/.maity-runner of the agents' user in the "
        "agent_user layout and on an ssh host); the placement is named by its id or by the "
        "agent's handle. Logs stay on the runner; the hub never sees them.",
    )
    r.add_argument("which", help="the placement id, or the agent's handle")
    r.add_argument("--follow", action="store_true", help="keep printing what is appended")
    r.add_argument(
        "--raw", action="store_true", help="the bytes as written, escape sequences included"
    )
    r.set_defaults(handler=_operate("cmd_logs"))

    r = runner_cmd(
        "approve",
        "let a held placement start (require_local_approval)",
        "With limits.require_local_approval, new placements wait as pending/awaiting_operator "
        "until approved here, on the runner host.",
    )
    r.add_argument("which", help="the placement id, or the agent's handle")
    r.set_defaults(handler=_operate("cmd_approve"))

    r = runner_cmd(
        "stop-all",
        "end every agent on this runner, without the hub",
        "For emergencies and decommissioning: SIGTERM to every agent session, then kill-session "
        "after --grace seconds. Refused while the service runs, since it would start them again.",
    )
    r.add_argument("--grace", type=_seconds, default=operate.STOP_ALL_GRACE, metavar="N")
    r.set_defaults(handler=_operate("cmd_stop_all"))

    r = runner_cmd(
        "gc",
        "list, and with --yes remove, workspaces whose credential is revoked and old scratch",
        "--revoked: every recorded workspace without a placement whose credential the hub "
        "reports as revoked, with its uncommitted files and the commits on no remote (git run "
        "with hooks, fsmonitor and pagers off). --scratch: every placement's scratch the hub "
        "does not list as active. --skills: every Keep the Why copy that no active placement "
        "names and no running session started with. Removes only with --yes.",
    )
    r.add_argument("--revoked", action="store_true",
                   help="workspaces whose credential is revoked")  # fmt: skip
    r.add_argument("--scratch", action="store_true",
                   help="the scratch of placements that are not active (§15.5)")  # fmt: skip
    r.add_argument("--skills", action="store_true",
                   help="Keep the Why copies nothing names or runs with any more")  # fmt: skip
    r.add_argument("--yes", action="store_true", help="remove the workspaces listed")
    r.set_defaults(handler=_operate("cmd_gc"))

    r = runner_cmd(
        "workspace",
        "record an existing clone for an agent",
        "`maity-runner workspace claim <project id>/<clone> --agent <id>`: record a clone made by "
        "hand, or one left after a lost state directory, so the runner may use it.",
    )
    r.add_argument("action", choices=("claim",))
    r.add_argument("where", help="<project id>/<clone>, the project id as the hub names it (prj-…)")
    r.add_argument("--agent", required=True, help="the agent's member id")
    r.add_argument("--placement", help="the placement id, when one exists")
    r.add_argument("--force", action="store_true", help="record it again")
    r.set_defaults(handler=_operate("cmd_workspace_claim"))
