"""`maity runner <op>`: the runner's agents' side, which stays in `maity`.

The runner itself is its own package, `maity-runner` (`maity_runner`). What it starts as the
agents' user stays here, because an ssh host runs it through that host's own `maity`
(`maity runner loop`, `maity runner scratchop`, …) and a running session's hook and loop
name these modules (`-m maity.runner.plaincall`): the supervised loop, the stub, the pane's
log cap, the plain-call hook, and the file operations on the agents' side. None of them is
listed in `maity --help`. The operator's commands (`pair`, `serve`, `install`, …) moved: here
they only say where (`MOVED`), and `serve` exits 78 so a systemd unit from before the split
stops instead of restarting (cli/context/runner.md).
"""

from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path
from typing import Any

from .. import clonecheck
from . import (
    codexd,
    gitleftovers,
    limitread,
    logcap,
    loop,
    plaincall,
    scratchop,
    skillop,
    stub,
    trust,
    worktree,
)

# The agents' files on an ssh host, under the remote user's home (maity_runner.targets).
AGENT_FILES = ".maity-runner"
LOGS = "logs"

# The `maity runner` subcommands that run inside a placed session, started there by the
# runner's own launch (the loop on an ssh host, the stub, Claude Code's hook, the pane's log):
# the only ones that run with `MAITY_PLACEMENT` set. Every other one is the runner's own, and
# an agent's call of it is refused (cli.main).
# Not `pgenv`: it reads a placement's password and starts any command outside the sandbox, so it
# is no `maity runner` subcommand at all; the runner starts it as a module (adapters.pg_launch).
IN_SESSION = frozenset({"loop", "stub", "plaincall", "logcap"})
# Of those, the ones that act on a file the call names: the loop's spec (what it runs) and the
# pane's log (what it cuts). An agent's `maity` runs outside its sandbox, so such a file must
# be the one the runner wrote for it, never one an agent chose (runner_own_file).
IN_SESSION_FILE = {"loop": "spec", "logcap": "log"}

# The operator's commands, now `maity-runner <command>` (the maity-runner package).
MOVED = (
    "pair", "check", "serve", "status", "tools", "unit", "install", "uninstall",
    "logs", "approve", "stop-all", "gc", "workspace",
)  # fmt: skip
# `serve` refused with 78: the exit the runner's systemd unit does not restart
# (RestartPreventExitStatus=78), so a unit from before the split stops with this line in its
# journal instead of starting again every ten seconds.
EXIT_MOVED_SERVE = 78
EXIT_MOVED = 4  # refused locally, nothing sent


class Refused(Exception):
    """The command is refused before anything is sent; exits 2 like a usage error."""


class Moved(Exception):
    """An operator command that moved to `maity-runner`; `code` is the exit."""

    def __init__(self, command: str):
        super().__init__(
            f"`maity runner {command}` moved to the maity-runner package: "
            f"`pipx install maity-runner`, then `maity-runner {command} …` (docs/runners.md)"
        )
        self.code = EXIT_MOVED_SERVE if command == "serve" else EXIT_MOVED


def _own_home() -> Path | None:
    """This OS user's home from the user database, not from `HOME`, which a caller sets."""
    try:
        import pwd  # noqa: PLC0415 - POSIX only; the runner's agents' side is POSIX
    except ImportError:
        return None
    try:
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        return None


def runner_own_file(command: str, given: str) -> bool:
    """Whether `given` is the file the runner hands `maity runner <command>`. The runner calls
    these through `maity` only on an ssh host, where its files lie in the agents' user's
    `~/.maity-runner` (AGENT_FILES): the loop's spec at `agents/<placement>/loop.json`,
    the pane's log at `logs/<placement>.log`. An allow list, checked on every call, with or
    without `MAITY_PLACEMENT`. The path must be written as exactly that one (absolute, the home
    from the user database, not from `HOME`; no `..`, no doubled or trailing slash), and no
    step from `~/.maity-runner` down may be a link: each directory is this user's and others
    may not write it, and the file is an existing regular file of this user with one link
    that neither group nor others may write. Under a placement it must be that placement's own file.
    """
    home = _own_home()
    if home is None or "\0" in given or not os.path.isabs(given):
        return False
    if os.path.normpath(given) != given or given.startswith("//"):
        return False
    root = home / AGENT_FILES
    try:
        rel = Path(given).relative_to(root).parts
    except ValueError:
        return False
    if command == "loop":
        shaped = len(rel) == 3 and rel[0] == "agents" and rel[2] == "loop.json"
        placement = rel[1] if shaped else ""
    elif command == "logcap":
        shaped = len(rel) == 2 and rel[0] == LOGS and rel[1].endswith(".log")
        placement = rel[1].removesuffix(".log") if shaped else ""
    else:
        return False
    if not shaped or not clonecheck.PLACEMENT_ID.fullmatch(placement):
        return False
    # Under a placement only its own file; set but not a placement id (empty included) is a
    # placed session of unknown identity, which owns no file.
    if clonecheck.placed() and clonecheck.placement_id() != placement:
        return False
    uid = os.getuid()
    step = root
    for part in ("", *rel):
        step = step / part if part else step
        try:
            info = os.lstat(step)
        except OSError:
            return False
        last = step == root.joinpath(*rel)
        kind = stat.S_ISREG(info.st_mode) if last else stat.S_ISDIR(info.st_mode)
        # The file is written 0600; its directories may carry the user's group-write bit (an
        # umask of 002 makes the parents), never the others'.
        barred = stat.S_IWGRP | stat.S_IWOTH if last else stat.S_IWOTH
        if not kind or info.st_uid != uid or info.st_mode & barred:
            return False
        if last and info.st_nlink != 1:  # not a hard link to another file of this user
            return False
    return True


def cmd_worktree_prune(args: argparse.Namespace) -> int:
    """The supervisor's git-free prune of a Claude Code subagent's leftover worktree under a
    clone's `.claude/worktrees/`, run on the agents' side on placement start
    (worktree.prune_orphans, AsUser.worktree_prune). Internal, the supervisor's own: refused for a
    placed agent, which cannot redirect it at another path, and needs `--repo` to name the clone.
    There is no in-session remover; a placed agent's leftover is cleared when the placement next
    starts. The refusal for a placed session is cli.main's, before this runs: worktree-prune
    is not in IN_SESSION."""
    if not args.repo:
        raise Refused("`maity runner worktree-prune` needs --repo to name the clone to prune")
    print(json.dumps(worktree.prune_orphans(args.repo)))
    return 0


def cmd_git_leftovers(args: argparse.Namespace) -> int:
    """The supervisor's removal of what a killed git left in a clone's `.git` (gc.pid, an
    empty HEAD/index/packed-refs/ORIG_HEAD lock), run on the agents' side on placement start
    before the session is spawned (gitleftovers.clear, AsUser.git_leftovers). Internal, the
    supervisor's own: refused for a placed agent (not in IN_SESSION), and needs `--under`
    (the workspaces root, where the way to the clone is anchored) and `--repo`."""
    if not args.under or not args.repo:
        raise Refused("`maity runner git-leftovers` needs --under and --repo")
    print(json.dumps(gitleftovers.clear(args.under, args.repo)))
    return 0


def _moved(args: argparse.Namespace) -> int:
    raise Moved(args.runner_command)


def add_parser(sub: Any, fmt: type[argparse.HelpFormatter]) -> None:
    p = sub.add_parser(
        "runner",
        description="The runner's agents' side, started by the runner itself. The runner is "
        "its own package: `pipx install maity-runner`, then `maity-runner --help`.",
        formatter_class=fmt,
    )
    rsub = p.add_subparsers(dest="runner_command", metavar="<action>", required=True)

    # What an agent's tmux pane runs on an ssh host, whose interpreter is not the runner's.
    r = rsub.add_parser("loop")
    r.add_argument("--spec", required=True)
    r.set_defaults(handler=lambda a: loop.main(["--spec", a.spec]))
    # A file on the agents' side (the loop's limit file, a clone's, a log), read there without
    # following a link or waiting on a FIFO (limitread).
    r = rsub.add_parser("limitread")
    r.add_argument("--under", required=True)
    r.add_argument("--bytes", type=int)
    r.add_argument("--offset", type=int)
    r.add_argument("path")
    r.set_defaults(handler=lambda a: limitread.main(
        ["--under", a.under, *(["--bytes", str(a.bytes)] if a.bytes is not None else []),
         *(["--offset", str(a.offset)] if a.offset is not None else []), a.path]
    ))  # fmt: skip
    # A placement's scratch made, measured or removed on the agents' side, and Codex's
    # launch-time writes inside its per-placement home (codex), every directory from the
    # workspaces root opened without following a link (scratchop). An ssh host runs these
    # through its own `maity`, so the CLI reaches the same ops the module path does; `codex`
    # takes the config.toml text on stdin, and `--auth` is only its auth.json link target.
    r = rsub.add_parser("scratchop")
    # `pgmake` and `pgremove`: the test clusters' password holder and a placement's file in it.
    r.add_argument("op", choices=(*scratchop.OPS, "codex", "pgmake", "pgremove"))
    r.add_argument("--under", required=True)
    r.add_argument("--auth")  # codex only: the auth.json link target; left out for the others
    r.add_argument("path")
    r.set_defaults(handler=lambda a: scratchop.main(
        ["codex", "--under", a.under, *(["--auth", a.auth] if a.auth else []), a.path]
        if a.op == "codex" else [a.op, "--under", a.under, a.path]
    ))  # fmt: skip
    # The delivered Keep the Why skill's copy put below the agents' home and checked there
    # (skillop), for an ssh host, whose own `maity` runs it; the arguments go to skillop as
    # they are, which answers a usage error (2) as an older host's `maity` does.
    r = rsub.add_parser("skillop")
    r.add_argument("args", nargs=argparse.REMAINDER)
    r.set_defaults(handler=lambda a: skillop.main(a.args))
    # The supervisor's own git-free prune of a Claude Code subagent's leftover worktree under
    # the clone's `.claude/worktrees/` on placement start, so the clone reads as plain again
    # (worktree). The runner runs no git in an existing clone, so this removes by file
    # operations only; it is refused for a placed agent, which cannot redirect it at another
    # path. An ssh host runs it through its own `maity`.
    r = rsub.add_parser("worktree-prune")
    r.add_argument("--repo", help=argparse.SUPPRESS)  # supervisor only: the clone to prune
    r.set_defaults(handler=cmd_worktree_prune)
    # The supervisor's removal of what a killed git left in the clone's `.git` on placement
    # start, before the session is spawned (gitleftovers): gc.pid and empty locks only, by
    # file operations. An ssh host runs it through its own `maity`; an older one answers 2.
    r = rsub.add_parser("git-leftovers")
    r.add_argument("--under", help=argparse.SUPPRESS)  # supervisor only: the workspaces root
    r.add_argument("--repo", help=argparse.SUPPRESS)  # supervisor only: the clone
    r.set_defaults(handler=cmd_git_leftovers)
    # What a pane's output goes through on an ssh host, holding its log to
    # limits.log_keep_bytes (logcap).
    r = rsub.add_parser("logcap")
    r.add_argument("log")
    r.add_argument("limit")
    r.set_defaults(handler=lambda a: logcap.main([a.log, a.limit]))
    # Claude Code's folder trust for a clone, recorded on the agents' side (trust).
    r = rsub.add_parser("trust")
    r.add_argument("home")
    r.add_argument("clone")
    r.set_defaults(handler=lambda a: trust.main([a.home, a.clone]))
    # The hook a placed Claude Code session runs before each tool call (plaincall), reading
    # its input on stdin.
    r = rsub.add_parser("plaincall")
    r.set_defaults(handler=lambda a: plaincall.main([]))
    # Ends a Codex placement's updater loop as the agents' user (codexd.end_updater), where the
    # runner is not that user (the agent_user layout, an ssh host).
    r = rsub.add_parser("codexd")
    r.add_argument("action", choices=["end-updater"])
    r.add_argument("root")
    r.add_argument("home")
    r.add_argument("wait", nargs="?", default=str(codexd.UPDATER_WAIT))
    r.set_defaults(handler=lambda a: codexd.main([a.action, a.root, a.home, a.wait]))
    r = rsub.add_parser("stub")
    r.add_argument("--exit-code", type=int, default=0)
    r.add_argument("--run-seconds", type=int, default=30)
    r.set_defaults(
        handler=lambda a: stub.main(
            ["--exit-code", str(a.exit_code), "--run-seconds", str(a.run_seconds)]
        )
    )
    # The operator's commands, moved to `maity-runner`: any arguments, so an old command line
    # gets the line that names the package, never a usage error.
    for name in MOVED:
        r = rsub.add_parser(name, add_help=False)
        r.add_argument("rest", nargs=argparse.REMAINDER)
        r.set_defaults(handler=_moved)
