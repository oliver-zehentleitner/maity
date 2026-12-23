"""`maity gh`: a placed agent's pull requests on its own clone's repository, nothing else.

The forge login on a runner's machine is the operator's and reaches every repository its
account may. No glob rule on a command line pins gh to one (`gh pr create -dR other/repo`,
a pull request's URL, `-F` with the login file), so under the harness's sandbox no placed
session runs gh at all. This
command runs outside the harness's sandbox like every `maity` call, takes only the shapes
below, and starts gh with the repository the runner recorded for the clone, never one the
command line or the environment names, in an empty directory of its own with the branch
and the body given by maity (cli/context/runner.md).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maity import clonecheck, gitfacts, inclone, proc, repourl, textsafe

# What the runner writes for a clone whose repository's grant has `pull_requests = true`:
# the repository (`host/<path>`, `repourl.recorded`) and the runner's PATH, where `maity gh` looks
# gh up at each call (an older runner wrote the gh it found), one per line. Empty: not granted.
# A record of the runner's, in its directory for the agent (`clonecheck.runner_record`); only
# for Codex, which is never granted pull requests, at `.git/maity/pull_requests` in the clone.
PULL_REQUESTS = "pull_requests"
# The record's size limit, the runner's PATH included: a long PATH (Nix, module systems) is
# cut to whole entries that fit when the runner writes it (adapters.pull_requests_record).
RECORD_MAX = 65536
BODY_MAX = 65536  # bytes; the forge's own limit for a pull request's body
JSON_FIELDS = re.compile(r"[A-Za-z]+(,[A-Za-z]+)*")
# A pull request named by its number or its head branch; never a URL or `owner:branch`.
SELECTOR = re.compile(r"[0-9]+|[A-Za-z0-9._][A-Za-z0-9._/-]{0,254}")
# What `pr view` without `--json` asks gh for. gh's own text view is never used: its query
# depends on gh's version, and older ones (2.46, a distribution's package) ask for a field
# the forge refuses today (`projectCards`), so every plain `gh pr view` fails there. These
# fields exist in every gh that has `--json`; maity prints them as text (`_readable`).
VIEW_FIELDS = (
    "number", "title", "state", "isDraft", "url", "headRefName", "baseRefName", "author",
    "body",
)  # fmt: skip
# What gh gets from maity's environment, nothing else: no variable that names another
# repository, host, configuration or login (GH_REPO, GH_HOST, GH_CONFIG_DIR, XDG_CONFIG_HOME,
# GH_TOKEN, GITHUB_TOKEN, the enterprise tokens) and none that starts a program (GH_PAGER,
# PAGER, GH_BROWSER, GH_EDITOR, GH_FORCE_TTY). gh then reads the login of the agents' user
# under HOME. The proxy and certificate settings stay: a network may need them, and they
# come from the session the runner started, which a command cannot change (an assignment in
# front of `maity` matches no allow rule).
ENV_PASSED = (
    "HOME", "LANG", "LC_ALL", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy",
)  # fmt: skip
ENV_SET = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}

ALLOWED = (
    "maity gh pr create --title <title> (--body <text> | --body-file <file in this clone or"
    " the scratch>) [--base <branch>] [--head <branch>] [--draft]; "
    "maity gh pr view [<number> | <branch>] [--json <fields>] [--comments]; "
    "maity gh pr list [--limit <n, at most 1000>] [--json]; "
    "maity gh pr edit <number> --body-file <file in this clone or the scratch> (the body only,"
    " of your own pull request: its head is your clone's branch on this repository); for a"
    " placed lead (a manager, with lead = true in the grant): "
    "maity gh pr merge <number> --match-head-commit <sha> --subject <text> (--body <text> |"
    " --body-file <file>); "
    "maity gh pr enqueue <number> --match-head-commit <sha> --subject <text> (--body <text> |"
    " --body-file <file>); "
    "maity gh pr dequeue <number>; "
    "maity gh pr edit [<number> | <branch>] [--title <text>] (--body <text> | --body-file"
    " <file>); "
    "maity gh pr ready [<number> | <branch>]; "
    "maity gh run list --commit <sha>; "
    "maity gh run view <run id> [--job <job id>] [--log-failed]"
)

# The lead commands (tsk-pvnj16k8d6m0): what a placed lead needs daily and no placed session
# can do with gh itself. Each needs the runner's LEAD record beside PULL_REQUESTS and the
# member's role `manager`, read from the hub at each call (cli/context/runner.md). `pr edit`
# is one with a narrower form for every placed agent (tsk-y2ydmwqnjrd0): without the lead's
# grant, `pr edit <number> --body-file <file>` sets the body of the agent's own pull request
# only (`_own_edit_command`).
LEAD = "gh_lead"
LEAD_COMMANDS = frozenset({("pr", "merge"), ("pr", "enqueue"), ("pr", "dequeue"), ("pr", "edit"),
                           ("pr", "ready"), ("run", "list"), ("run", "view")})  # fmt: skip
# The merge queue's two lead commands (cli/context/runner.md bdc874e6): each makes several gh
# calls of its own (`queue_call`) instead of the one call `command` builds.
QUEUE_COMMANDS = frozenset({"enqueue", "dequeue"})
LEAD_ROLE = "manager"
# The forge kinds, from the runner's own `[forges]` list, never the hub's word
# (cli/context/runner.md). Only GITLAB is ever written: as the first line of a GitLab
# repository's PULL_REQUESTS and `gitpush.PUSH` records, three lines then. A GitHub record has
# no kind line and stays the two lines every maity reads; `github` is never a first line.
GITHUB = "github"
GITLAB = "gitlab"
# The LEAD record's bytes as the runner's text write leaves them on this system, on every
# forge: it carries no kind, since PULL_REQUESTS, read before it, already says the forge.
LEAD_RECORD = ("lead" + os.linesep).encode("ascii")
SHA = re.compile(r"[0-9a-f]{40}")  # a full commit id: a merge names exactly the head it read
NUMBER = re.compile(r"[1-9][0-9]{0,9}")  # a pull request of this repository
# A CI run or job of this repository: ids are already 11 and 12 digits, and grow; 19 digits
# hold any positive 64-bit id.
RUN_ID = re.compile(r"[1-9][0-9]{0,18}")
# What `run list` asks gh for: one run per line of the head's workflows, the ids `run view` takes.
RUN_FIELDS = (
    "databaseId", "workflowName", "name", "event", "status", "conclusion", "headSha",
    "createdAt",
)  # fmt: skip
# What `run view` without `--log-failed` asks gh for: the run's jobs by name, so a required
# check (`ci-ok`) is read as a job of the head's own run (context/process.md, the CI watcher).
RUN_VIEW_FIELDS = ("databaseId", "name", "status", "conclusion", "headSha", "event", "jobs")
LOG_TAIL = 400  # lines of `run view --log-failed` maity prints, the last ones
# What `pr list` asks gh for and prints, nothing else (tsk-m7vpf3b3zfss): the open pull requests
# of the pinned repository, a line each as `<number> <headRefOid> <true|false> <headRefName>`,
# the line tools/overlap.sh builds and checks. `pr view <n> --json <fields>` already reads any
# one pull request; the list adds no field and no other state (cli/context/runner.md 9f43804d).
LIST_FIELDS = ("number", "headRefOid", "headRefName", "isCrossRepository")
LIST_DEFAULT = 200
LIST_MAX = 1000
LIMIT = re.compile(r"[1-9][0-9]{0,3}")
HEAD_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # a SHA-1 or a SHA-256 repository's commit
# A head branch `pr list` prints (`head_branch`), in UTF-8 bytes. git sets no length of its own;
# a bound well above any real branch (review A3183 of #2364: SELECTOR's 255 could refuse a real
# one), and a longer name refuses the list.
HEAD_BRANCH_MAX = 1024
HEAD_BRANCH_BANNED = frozenset(" ~^:?*[\\")  # check-ref-format's characters (`refs.c`), and space
# Whole lines a lead's merge or edit body loses: the attribution trailers and the generated-with
# footer a harness appends. Only a line that is wholly one of these; text inside a line stays.
FOOTER = (
    re.compile(r"\s*co-authored-by:.*", re.IGNORECASE),
    re.compile(r"\s*(?:\U0001f916\s*)?generated (?:with|by) \[[^\]]*\]\([^)]*\)\s*", re.IGNORECASE),
)
# A line a body that `pr create` or an agent's own `pr edit` sends must not have (pull requests
# here carry no attribution): tools/pr.sh's rule, the same pattern. At a line's start, after
# anything but ASCII letters and digits (spaces, emoji, symbols, `>`, emphasis, link markup),
# in any case, "Generated with", "Generated by", "Co-Authored-By:" or "Claude-Session:", or
# one of the last two as the text of an inline or a full or collapsed reference link. The same
# words mid-line are text. A refusal, not a filter: the lead's merge and edit drop FOOTER's
# lines instead, and keep doing so.
ATTRIBUTION = re.compile(
    r"[^A-Za-z0-9]*(?:generated[ \t\v\f]+(?:with|by)(?:[^A-Za-z0-9]|$)"
    r"|(?:co-authored-by|claude-session)[*_]*(?::|\][\[(]))",
    re.IGNORECASE | re.ASCII,
)


class Refused(Exception):
    """The call is not one `maity gh` makes; the text says what it takes."""


def parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:  # type: ignore[type-arg]
    """The `gh` command's own parser, strict: no abbreviations and only these options, so a
    bundle (`-dR`), another selector or an option gh would read a file with is refused by
    argparse before anything runs."""
    gh: argparse.ArgumentParser = sub.add_parser(
        "gh",
        help="open or read this clone's pull requests (a runner placement with pull requests)",
        description="Pull requests on this clone's repository only, under a runner placement "
        "whose repository's grant has pull_requests = true. " + ALLOWED,
        allow_abbrev=False,
    )
    gh_sub = gh.add_subparsers(dest="gh_group", required=True)
    pr = gh_sub.add_parser("pr", help="pull requests", allow_abbrev=False)
    pr_sub = pr.add_subparsers(dest="gh_command", required=True)
    create = pr_sub.add_parser("create", help="open a pull request", allow_abbrev=False)
    create.add_argument("--title", required=True, help="the pull request's title")
    body = create.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", help="the body as text")
    body.add_argument(
        "--body-file", help="a file in this clone or the scratch, read by maity, not by gh"
    )
    create.add_argument("--base", help="the branch to merge into (the default branch if left out)")
    create.add_argument("--head", help="the branch with the changes (the current one if left out)")
    create.add_argument("--draft", action="store_true", help="open it as a draft")
    view = pr_sub.add_parser("view", help="read a pull request", allow_abbrev=False)
    view.add_argument("selector", nargs="?", help="its number or head branch (the current one)")
    view.add_argument("--json", dest="json_fields", help="comma-separated fields, as gh's --json")
    view.add_argument("--comments", action="store_true", help="with its comments")
    listed = pr_sub.add_parser(
        "list",
        help="the open pull requests: number, head commit, fork or not, head branch",
        allow_abbrev=False,
    )
    listed.add_argument(
        "--limit",
        type=_limit,
        default=LIST_DEFAULT,
        help=f"at most this many (default {LIST_DEFAULT}, at most {LIST_MAX}); with more open, "
        "nothing is listed",
    )
    listed.add_argument("--json", dest="as_json", action="store_true",
                        help="the same four fields as a JSON array")  # fmt: skip
    lead = " (a placed lead: a manager, with lead = true in the grant)"
    merge = pr_sub.add_parser("merge", help="squash-merge a pull request" + lead,
                              allow_abbrev=False)  # fmt: skip
    merge.add_argument("selector", metavar="number", help="the pull request's number")
    merge.add_argument(
        "--match-head-commit",
        dest="head_commit",
        required=True,
        help="the full sha of the head you read; gh refuses if it moved",
    )
    merge.add_argument("--subject", required=True, help="the squash commit's subject, one line")
    _body_options(merge)
    enqueue = pr_sub.add_parser(
        "enqueue",
        help="put a pull request into the base branch's merge queue, as a squash" + lead,
        allow_abbrev=False,
    )
    enqueue.add_argument("selector", metavar="number", help="the pull request's number")
    enqueue.add_argument(
        "--match-head-commit",
        dest="head_commit",
        required=True,
        help="the full sha of the approved head; GitHub refuses if it moved",
    )
    enqueue.add_argument(
        "--subject",
        required=True,
        help="set as the pull request's title, which the queue's squash takes as its subject",
    )
    _body_options(enqueue)
    dequeue = pr_sub.add_parser(
        "dequeue", help="take a pull request out of the merge queue" + lead, allow_abbrev=False
    )
    dequeue.add_argument("selector", metavar="number", help="the pull request's number")
    edit = pr_sub.add_parser(
        "edit",
        help="set your own pull request's body from --body-file; a placed lead: any pull"
        " request's body and title",
        allow_abbrev=False,
    )
    edit.add_argument(
        "selector",
        nargs="?",
        help="its number; a placed lead may also give its head branch or leave it out (the"
        " current one)",
    )
    edit.add_argument("--title", help="a new title" + lead)
    _body_options(edit)
    ready = pr_sub.add_parser("ready", help="mark a draft ready for review" + lead,
                              allow_abbrev=False)  # fmt: skip
    ready.add_argument("selector", nargs="?", help="its number or head branch (the current one)")
    run = gh_sub.add_parser("run", help="CI runs" + lead, allow_abbrev=False)
    run_sub = run.add_subparsers(dest="gh_command", required=True)
    runs = run_sub.add_parser("list", help="the runs of a commit" + lead, allow_abbrev=False)
    runs.add_argument("--commit", required=True, help="the commit's full sha")
    shown = run_sub.add_parser("view", help="a run's jobs, or its failed lines" + lead,
                               allow_abbrev=False)  # fmt: skip
    shown.add_argument("selector", metavar="run_id", help="the run's id (digits)")
    shown.add_argument(
        "--job",
        help="one job, by its id (digits); gh then reads the run the job belongs to and does "
        "not use the run id given",
    )
    shown.add_argument("--log-failed", action="store_true",
                       help=f"the failed steps' log, its last {LOG_TAIL} lines")  # fmt: skip
    return gh


def _limit(value: str) -> int:
    """`pr list --limit`: digits only, 1 to LIST_MAX; argparse refuses anything else."""
    if not LIMIT.fullmatch(value) or int(value) > LIST_MAX:
        raise argparse.ArgumentTypeError(f"{value!r}: a whole number from 1 to {LIST_MAX}")
    return int(value)


def _body_options(command: argparse.ArgumentParser) -> None:
    """`--body` or `--body-file`, one of them required, as `pr create` takes them."""
    body = command.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", help="the body as text")
    body.add_argument(
        "--body-file", help="a file in this clone or the scratch, read by maity, not by gh"
    )


def is_lead(args: argparse.Namespace) -> bool:
    """Whether the call is one of the lead commands (LEAD_COMMANDS)."""
    return (args.gh_group, args.gh_command) in LEAD_COMMANDS


def is_edit(args: argparse.Namespace) -> bool:
    """Whether the call is `pr edit`, the lead command with an own-pull-request form."""
    return bool(args.gh_group == "pr" and args.gh_command == "edit")


def lead_or_why(
    role_of: RoleOf | None, root: Path, dot_git: int | None, opened: clonecheck.Opened | None
) -> str | None:
    """None when this placement holds the lead's grant (`lead_granted`, then `check_role`,
    the checks every lead command makes, in that order); otherwise why not, the refusal's
    text. `pr edit` then takes its own-pull-request form; no other command asks."""
    try:
        lead_granted(root, dot_git)
        check_role(role_of, root, opened)
    except (Refused, clonecheck.Refused) as exc:
        return str(exc)
    return None


def record_kind(lines: list[str]) -> tuple[str, list[str]]:
    """The forge kind of a runner's PULL_REQUESTS or PUSH record and its lines after the kind
    line: three lines with the first exactly GITLAB are GitLab's; every other record is GitHub's
    with every line, for the caller's two-line check to take (a GitHub record, today's and an
    older runner's alike) or refuse as "not one it writes" (anything else, a first line
    `github` included)."""
    if len(lines) == 3 and lines[0] == GITLAB:
        return GITLAB, lines[1:]
    return GITHUB, lines


def github_only(lines: list[str], command: str, record: str) -> list[str]:
    """A record's lines after its kind line (`record_kind`); Refused, naming the forge, when the
    runner recorded the clone's repository as another forge's than GitHub's: `command` takes gh's
    login and speaks gh's API, which a GitLab project has neither of."""
    kind, rest = record_kind(lines)
    if kind == GITHUB:
        return rest
    where = f" ({rest[0]})" if rest and repourl.recorded(rest[0]) else ""
    raise Refused(
        f"{command} works on GitHub only; the runner records this clone's repository{where} as "
        f"{kind} (its {record} record): maity has no {kind} commands yet, and neither gh nor "
        "glab runs here"
    )


def _record(root: Path, dot_git: int | None) -> bytes:
    """The runner's pull-request record (`clonecheck.runner_record`): in the runner's
    directory for the agent, never a file in the clone, which the agent can write."""
    return clonecheck.runner_record(root, dot_git, PULL_REQUESTS, RECORD_MAX)


def granted(root: Path, dot_git: int | None = None) -> tuple[str, str]:
    """The repository and gh the runner recorded for the clone at `root` (`_record`);
    Refused when its grant has no pull requests or the record is not one the runner
    writes."""
    try:
        lines = _record(root, dot_git).decode("utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    except (OSError, UnicodeDecodeError, clonecheck.Refused):
        raise Refused(f"the runner's record {PULL_REQUESTS} is not readable") from None
    if not lines:
        raise Refused(
            "this clone's repository grants no pull requests: the runner's operator sets "
            "pull_requests = true in its repositories table"
        )
    lines = github_only(lines, "maity gh", PULL_REQUESTS)
    # One rule for the repository line of both records (`repourl.recorded`, with
    # `gitpush.granted`): a path the hub stores, which may be longer than gh's owner/name.
    if len(lines) != 2 or not repourl.recorded(lines[0]):
        raise Refused(f"the runner's record {PULL_REQUESTS} is not one it writes")
    owner_name(lines[0])
    return lines[0], find_gh(lines[1], root, dot_git)


def owner_name(repository: str) -> tuple[str, str, str]:
    """The host, owner and name of the pinned repository (`repourl.recorded`), for gh's
    `--repo`, its REST paths and its GraphQL variables, which take `owner/name` only. A longer
    path (a GitLab project in a subgroup, which the runner may clone) is refused in words,
    never split."""
    host, _, path = repository.partition("/")
    owner, _, name = path.partition("/")
    if not owner or not name or "/" in name:
        raise Refused(
            f"maity gh works on a repository of owner/name only; {repository} has "
            f"{len(path.split('/'))} path segments (a project in a group's subgroup)"
        )
    return host, owner, name


def find_gh(recorded: str, root: Path, dot_git: int | None = None) -> str:
    """gh, looked up at this call on the PATH the runner recorded (`adapters.
    pull_requests_record`), never on the session's own PATH, so a gh installed after the
    session started is found without a restart (tsk-2k0jcaxfd0ja, point 15). The checks stay
    those of a gh recorded at the start: only absolute entries are searched (`proc.program`),
    the record is the runner's and not writable by the session, and a gh found inside the
    clone or the placement's scratch, which the session can write, is refused (as written and
    resolved, below). A record of an older runner names gh itself: that path is taken under
    the same checks."""
    if os.path.isabs(recorded) and os.path.isfile(recorded):
        program: str | None = recorded if os.access(recorded, os.X_OK) else None
        if program is None:
            raise Refused(f"the gh the runner recorded ({recorded}) is not a program here")
    else:
        program = proc.program("gh", recorded)
        if program is None:
            raise Refused(
                f"gh is not installed on the runner's PATH ({recorded}); once the runner's "
                "operator installs it, `maity gh` finds it at its next call"
            )
    # Every path the system passes through to reach gh is checked against the clone and the
    # scratch (reviews A2159, A2167, A2168 of #2125): `visited` resolves the path as the kernel
    # does, one component and one link at a time, `..` against the real directory reached so
    # far, and lists each directory, link and link target on the way, the final file's own
    # link chain included. Any of them inside a place the session can write refuses: a link
    # in the clone pointing out, a directory or ancestor link through it, `..` through it,
    # or a link outside bouncing through it. What runs is the real directory reached with
    # gh's own name: gh_env puts that directory first on gh's PATH, so no link the session
    # could swap later stays on the way, and a link that dispatches on its own name (a snap's
    # /snap/bin/gh, which resolves to /usr/bin/snap) still starts gh.
    try:
        scratch = inclone.recorded_scratch(root, dot_git)
        given = [Path(os.path.abspath(p)) for p in (root, scratch) if p]
        places = [*given, *(p.resolve(strict=True) for p in given)]
        absolute = os.path.join(os.getcwd(), program)
        passed, _ = visited(absolute)
        _, folder = visited(os.path.dirname(absolute))
    except (OSError, RuntimeError):
        raise Refused(f"the gh found ({program}) cannot be resolved") from None
    for step in passed:
        for place in places:
            if Path(step).is_relative_to(place):
                raise Refused(
                    f"the gh found ({program}) passes through {step}, in {place}, which this "
                    "session can write"
                )
    return os.path.join(folder, os.path.basename(absolute))


LINK_HOPS = 40  # as the kernel's own limit for symbolic links on one lookup


def visited(path: str) -> tuple[list[str], str]:
    """The paths an absolute `path` passes through, resolved as the kernel resolves it, and
    the real path it ends in. A link's target is taken component by component too, so every
    directory and link on the way is listed, never only the end. RuntimeError on a loop."""
    pending = list(Path(path).parts)
    current = _anchor(pending.pop(0), "")  # the root
    passed: list[str] = []
    hops = 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            current = os.path.dirname(current)  # `current` holds no link: this is physical
            passed.append(current)
            continue
        candidate = os.path.join(current, part)
        passed.append(candidate)
        if os.path.islink(candidate):
            hops += 1
            if hops > LINK_HOPS:
                raise RuntimeError(f"{path}: too many links")
            target = list(Path(os.readlink(candidate)).parts)
            if target and os.path.isabs(target[0]):
                current = _anchor(target.pop(0), current)
            pending = target + pending
        else:
            current = candidate
    if not os.path.exists(current):
        raise FileNotFoundError(current)
    return passed, current


def _anchor(root: str, current: str) -> str:
    """A path's root as the kernel reads it (review A2174 of #2125): pathlib keeps a POSIX
    leading `//` as a root of its own, which the kernel reads as `/`, so `//<clone>/gh` would
    not count as inside the clone. On Windows a root without a drive (`\\ws\\clone\\gh`) keeps
    the drive of the path it was reached from."""
    if os.sep == "/":
        return "/" if root == "//" else root
    if not os.path.splitdrive(root)[0]:
        return os.path.splitdrive(current)[0] + root
    return root


def lead_granted(root: Path, dot_git: int | None = None) -> None:
    """Refused unless the runner wrote its LEAD record for this clone (`lead = true` beside
    `pull_requests = true`): `lead` and a newline, in the runner's directory for the agent.
    Never one in the clone (Codex's IN_CLONE), which the session could write itself, and only
    from this placement's own directory in the runner's layout, `…/agents/<placement id>/git`
    (review A1721 of #2054): GIT_PRIVATE_ENV is taken as the runner set it, so a value naming
    another placement's directory is refused here."""
    where = clonecheck.runner_dir(root)
    if where is None:
        raise Refused("the lead commands need the runner's own record, which this placement lacks")
    placement_layout(where)
    try:
        content = clonecheck.runner_record(root, dot_git, LEAD, 64)
    except FileNotFoundError:
        content = b""
    except (OSError, clonecheck.Refused):
        raise Refused(f"the runner's record {LEAD} is not readable") from None
    if content == b"":
        raise Refused(
            "this clone's repository grants no lead commands: the runner's operator sets "
            "lead = true (with pull_requests = true) in its repositories table"
        )
    # Exactly what the runner writes (`adapters.lead_record` through `state.write_file`, a text
    # file, so its line end is this system's: `\r\n` on Windows, lotse#ajwe's run of #2054).
    if content != LEAD_RECORD:
        raise Refused(f"the runner's record {LEAD} is not one it writes")


def placement_layout(where: Path) -> None:
    """Refused unless `where`, the runner's directory for the agent (GIT_PRIVATE_ENV), is this
    placement's own in the runner's layout, `…/agents/<placement id>/git`, reached as
    `owned_layout` takes it: for the lead record and for `maity git push`'s push record."""
    placement = clonecheck.placement_id()
    if (placement is None or where.name != "git" or where.parent.name != placement
            or where.parent.parent.name != "agents"):  # fmt: skip
        raise Refused(
            f"{clonecheck.GIT_PRIVATE_ENV} is not this placement's directory of the runner's"
            " (agents/<placement id>/git)"
        )
    owned_layout(where)


def owned_layout(where: Path) -> None:
    """Refused unless `…/agents/<placement>/git` is reached with no link anywhere on the way
    (its resolved path is the path as given) and `agents/`, `<placement>/` and `git/` are each
    a real directory of this user's that group and others cannot write (the security leg's P3
    on #2054, tightened by the lead). In every layout the runner makes all three as the
    agents' user, the uid this session runs as: under `single` and on an ssh host that user
    is the runner's own, under `agent_user` it is the agent user, in whose own `~/.maity-runner`
    they lie (`config.agent_files`, `supervisor` and `adapters.launch` through `as_user`); the
    runner keeps `agents/` 0700 (`AsUser.tighten`). A placed maity has nothing else that names
    where the runner keeps them; this narrows, but does not close, the case of an agent that
    controls its own environment (agy, opencode)."""
    if os.path.realpath(where) != str(where):
        raise Refused(f"{clonecheck.GIT_PRIVATE_ENV} is reached through a link ({where})")
    if os.name == "nt":  # the lead commands refuse on Windows later (no descriptor read)
        return
    for step in (where.parent.parent, where.parent, where):
        try:
            info = os.lstat(step)
        except OSError:
            raise Refused(f"the runner's directory {step} cannot be read") from None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise Refused(f"the runner's directory {step} is not a directory of this user's")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise Refused(f"the runner's directory {step} is writable by group or others")


def strip_footer(text: str) -> tuple[str, int]:
    """`text` without the whole lines FOOTER names, and how many it dropped. Text inside a
    line is never rewritten; the remaining lines keep their order and line ends."""
    kept: list[str] = []
    dropped = 0
    for line in text.splitlines(keepends=True):
        if any(pattern.fullmatch(line.rstrip("\r\n")) for pattern in FOOTER):
            dropped += 1
        else:
            kept.append(line)
    return "".join(kept), dropped


def body_file(root: Path, given: str, opened: clonecheck.Opened | None = None) -> bytes:
    """The file's content, read through descriptors only (`inclone.read`): maity runs
    outside the sandbox, and any name it looked up twice could point elsewhere the second
    time. A regular file in the clone whose root and `.git` `clonecheck.opened_clone`
    checked (`opened`), outside that `.git`, or in the placement's scratch (783e476c), with
    no other hard link, of at most BODY_MAX bytes (cli/context/runner.md 9f43804d)."""
    scratch = inclone.recorded_scratch(root, opened.git if opened else None)
    try:  # a path out of the clone and its scratch says so everywhere, with both named
        inclone.located(root, given, "--body-file", scratch)
    except inclone.Refused as exc:
        raise Refused(str(exc)) from None
    if not inclone.WALKS:  # Windows: the walk below (fdwalk.supported, as inclone took it)
        raise Refused(
            f"--body-file {given}: this system cannot open a file without following links;"
            " give the text with --body"
        )
    try:
        return inclone.read(root, given, "--body-file", BODY_MAX, opened, scratch)
    except inclone.Refused as exc:
        raise Refused(str(exc)) from None


def current_branch(root: Path) -> str:
    """The branch the clone is on, read with maity's own pinned git (never gh's): gh runs
    outside the clone, so it is given the branch instead of reading it there."""
    try:
        branch = gitfacts.current_branch(root)
    except gitfacts.FactsError as exc:
        raise Refused(str(exc)) from None
    if branch is None:
        raise Refused("the clone is on no branch (a detached HEAD); check out your branch first")
    return branch


def command(
    args: argparse.Namespace,
    root: Path,
    repository: str,
    gh: str,
    opened: clonecheck.Opened | None = None,
    *,
    not_lead: str | None,
) -> tuple[list[str], bytes | None, str | None]:
    """gh's argument list, built here option by option (`--name=value`, so no value is read
    as an option), with the recorded repository, what goes to its standard input, and for an
    edit the number of the pull request it changes (None otherwise). The head branch and the
    pull request to view are always named: gh reads nothing from git. `not_lead`: for `pr
    edit`, why this placement is no placed lead (`lead_or_why`), which makes it the agent's
    own edit; None, the lead's."""
    argv = [gh, args.gh_group, args.gh_command, f"--repo={repository}"]
    if args.gh_group == "run":
        return _run_command(args, argv), None, None
    if args.gh_command == "merge":
        if not NUMBER.fullmatch(args.selector):
            raise Refused(f"{args.selector!r}: a merge names the pull request by its number")
        if not SHA.fullmatch(args.head_commit):
            raise Refused(
                f"--match-head-commit {args.head_commit!r}: the head's full sha, "
                "40 lowercase hex characters"
            )
        if not args.subject.strip() or not args.subject.isprintable():
            raise Refused("--subject: one line of text")
        argv += ["--squash", f"--match-head-commit={args.head_commit}",
                 f"--subject={args.subject}", "--body-file=-", "--", args.selector]  # fmt: skip
        return argv, _lead_body(args, root, opened).encode("utf-8"), None
    if args.gh_command == "edit":
        if not_lead is not None:
            return _own_edit_command(args, root, repository, gh, opened, not_lead)
        return _edit_command(args, root, repository, gh, opened)
    if args.gh_command == "ready":
        return [*argv, "--", _selector(args, root)], None, None
    if args.gh_command == "list":  # one more than the limit: more open than that refuses
        return [*argv, "--state=open", f"--limit={args.limit + 1}",
                f"--json={','.join(LIST_FIELDS)}"], None, None  # fmt: skip
    if args.gh_command == "create":
        argv.append(f"--title={args.title}")
        stdin = checked_body(args, root, opened)
        argv.append("--body-file=-")  # gh reads the body from maity, never a path
        head = args.head if args.head is not None else current_branch(root)
        for name, value in (("base", args.base), ("head", head)):
            if value is not None:
                if not SELECTOR.fullmatch(value):
                    raise Refused(f"--{name} {value!r}: not a branch name. Allowed: {ALLOWED}")
                argv.append(f"--{name}={value}")
        if args.draft:
            argv.append("--draft")
        return argv, stdin, None
    if args.json_fields is not None:
        if not JSON_FIELDS.fullmatch(args.json_fields):
            raise Refused(f"--json {args.json_fields!r}: field names and commas only")
        argv.append(f"--json={args.json_fields}")
        if args.comments:
            argv.append("--comments")
    else:  # never gh's text view (VIEW_FIELDS): the fields maity prints as text
        fields = [*VIEW_FIELDS, *(["comments"] if args.comments else [])]
        argv.append(f"--json={','.join(fields)}")
    argv += ["--", _selector(args, root)]
    return argv, None, None


def _edit_command(
    args: argparse.Namespace,
    root: Path,
    repository: str,
    gh: str,
    opened: clonecheck.Opened | None,
) -> tuple[list[str], bytes, str]:
    """`pr edit` as one REST call through gh (tsk-bmknv06ps0c6): `PATCH
    repos/<owner>/<name>/pulls/<number>` with a JSON object on stdin that holds the body and,
    when given, the title, and nothing else. Not `gh pr edit`: older gh versions ask the forge
    for `projectCards` (Projects classic) there, which the forge refuses, so the edit failed and
    set nothing. The host, owner and name come only from the pinned repository; a branch is
    turned into its pull request's number first (`pr_number`), and only the number is used;
    it is returned with the call, for the line `run` prints."""
    fields: dict[str, str] = {}
    if args.title is not None:
        if not args.title.strip() or not args.title.isprintable():
            raise Refused("--title: one line of text")
        fields["title"] = args.title
    fields["body"] = _lead_body(args, root, opened)
    selector = _selector(args, root)
    number = selector if NUMBER.fullmatch(selector) else pr_number(gh, repository, selector)
    host, owner, name = owner_name(repository)
    argv = [gh, "api", f"--hostname={host}", "--method=PATCH",
            f"repos/{owner}/{name}/pulls/{number}", "--input=-"]  # fmt: skip
    return argv, json.dumps(fields).encode("utf-8"), number


def _own_edit_command(
    args: argparse.Namespace,
    root: Path,
    repository: str,
    gh: str,
    opened: clonecheck.Opened | None,
    not_lead: str,
) -> tuple[list[str], bytes, str]:
    """`pr edit <number> --body-file <file>` for an agent that is no placed lead
    (tsk-y2ydmwqnjrd0): the body of its own pull request, nothing else. The body passes every
    check `pr create` makes on one (`checked_body`). The pull request is read first (`gh api
    repos/<owner>/<name>/pulls/<number>` on the pinned repository, `own_pull_request`) and must
    be this repository's with its head on this repository, not a fork, at the clone's current
    branch. The PATCH then is the lead's (`_edit_command`) with the body alone in its JSON. A
    head branch cannot change once the pull request is open, so the read and the PATCH name the
    same one."""
    lead_only = f" (the lead's edit takes more; as a placed lead: {not_lead})"
    if args.title is not None:
        raise Refused("--title: your own pull request's edit sets the body only" + lead_only)
    if args.body is not None:
        raise Refused(
            "--body: your own pull request's edit takes the body from --body-file <file in this"
            " clone or the scratch>" + lead_only
        )
    if args.selector is None or not NUMBER.fullmatch(args.selector):
        raise Refused(
            f"{'no pull request' if args.selector is None else repr(args.selector)}: your own"
            " pull request's edit names it by its number" + lead_only
        )
    body = checked_body(args, root, opened)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("the body is not UTF-8 text") from None
    number = args.selector
    own_pull_request(gh, repository, number, current_branch(root), lead_only)
    host, owner, name = owner_name(repository)
    argv = [gh, "api", f"--hostname={host}", "--method=PATCH",
            f"repos/{owner}/{name}/pulls/{number}", "--input=-"]  # fmt: skip
    return argv, json.dumps({"body": text}).encode("utf-8"), number


def own_pull_request(gh: str, repository: str, number: str, branch: str, lead_only: str) -> None:
    """Refused unless pull request `number` of the pinned repository, as gh reads it there now,
    is that number, has the pinned repository as its base and as its head's repository (a fork's
    pull request, or one whose fork is gone, has another or none) and has `branch` as its head
    branch. Owner and name compare without ASCII case, as the forge's do; the branch exactly. A
    failed read or an answer of another shape refuses (fail closed)."""
    host, owner, name = owner_name(repository)
    argv = [gh, "api", f"--hostname={host}", f"repos/{owner}/{name}/pulls/{number}"]
    with tempfile.TemporaryDirectory(prefix="maity-gh-") as empty:
        answer = _gh_json(gh, argv, empty)

    def at(*keys: str) -> Any:
        value: Any = answer
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        return value

    if not isinstance(answer, dict) or type(answer.get("number")) is not int:
        raise Refused(
            f"pull request #{number} of {repository} could not be read (or gh could not say)"
        )
    if str(answer["number"]) != number:
        raise Refused(f"gh answered for another pull request than #{number}; nothing edited")
    pinned = f"{owner}/{name}".lower()
    base, head_repo, head_ref = (at("base", "repo", "full_name"), at("head", "repo", "full_name"),
                                 at("head", "ref"))  # fmt: skip
    if not isinstance(base, str) or base.lower() != pinned:
        shown = textsafe.inline(base) if isinstance(base, str) else "another repository"
        raise Refused(f"pull request #{number} is {shown}'s, not {owner}/{name}'s" + lead_only)
    if not isinstance(head_repo, str) or head_repo.lower() != pinned:
        shown = textsafe.inline(head_repo) if isinstance(head_repo, str) else "a deleted fork"
        raise Refused(
            f"pull request #{number}'s head is on {shown}, not on {owner}/{name}: a fork's pull"
            " request is not yours to edit" + lead_only
        )
    if head_ref != branch:
        shown = textsafe.inline(head_ref) if isinstance(head_ref, str) else "unknown"
        raise Refused(
            f"pull request #{number}'s head is {shown}, not your branch {textsafe.inline(branch)}:"
            " edit only your own pull request" + lead_only
        )


def _gh_json(gh: str, argv: list[str], cwd: str) -> Any:
    """gh's answer to `argv`, run in `cwd` with `gh_env`, as JSON; None when gh failed or
    answered no JSON."""
    done = subprocess.run(  # noqa: S603 - the recorded gh, arguments built by the caller
        argv, cwd=cwd, env=gh_env(os.environ, gh), check=False, capture_output=True
    )
    try:
        return json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError:
        return None


def pr_number(gh: str, repository: str, branch: str) -> str:
    """The number of the pull request of this repository whose head is `branch`, read with
    `gh pr view --repo=<pinned> --json=number`, the read `view` already makes. Refused unless
    gh answers with a whole number a pull request can have."""
    argv = [gh, "pr", "view", f"--repo={repository}", "--json=number", "--", branch]
    with tempfile.TemporaryDirectory(prefix="maity-gh-") as empty:
        answer = _gh_json(gh, argv, empty)
    number = answer.get("number") if isinstance(answer, dict) else None
    if type(number) is not int or not NUMBER.fullmatch(str(number)):
        raise Refused(
            f"no pull request of this repository has the head {branch!r} (or gh could not say)"
        )
    return str(number)


def _edited(answer: bytes, number: str) -> str:
    """One line for a PATCH gh reported as done: the pull request's number and address,
    each inline-cleaned (`textsafe.inline`: a line break in a field shows as `\\n`), so the
    line stays one. gh prints the whole pull request; the lead needs only which one changed.
    An answer of another shape is never echoed (it could hold the body and the title): a
    fixed line says the edit was sent and may have taken effect (review A1841 of #2081)."""
    try:
        pr = json.loads(answer)
    except ValueError:
        pr = None
    # Success only for the pull request the PATCH named (review A1851 of #2081): an answer
    # naming another number, zero or a negative one gets the fixed line for the requested one.
    if not isinstance(pr, dict) or type(pr.get("number")) is not int or str(pr["number"]) != number:
        return (
            f"sent the edit of pull request #{number}; gh's answer was not the pull request, "
            "so it may have taken effect: read it with maity gh pr view\n"
        )
    url = pr.get("html_url")
    where = f" {textsafe.inline(url)}" if isinstance(url, str) else ""
    return f"edited pull request #{pr['number']}{where}\n"


def _selector(args: argparse.Namespace, root: Path) -> str:
    """The pull request a `view`, `edit` or `ready` names: a number or a branch of this
    repository (the current branch when left out), never a URL or another repository's."""
    selector = args.selector if args.selector is not None else current_branch(root)
    if not SELECTOR.fullmatch(selector):
        raise Refused(
            f"{selector!r}: a pull request of this repository by number or branch, "
            f"not a URL or another repository's. Allowed: {ALLOWED}"
        )
    return selector


def _body(args: argparse.Namespace, root: Path, opened: clonecheck.Opened | None) -> bytes:
    """`--body` or `--body-file` (read by maity, `body_file`), at most BODY_MAX bytes."""
    if args.body_file is not None:
        return body_file(root, args.body_file, opened)
    body: bytes = str(args.body).encode("utf-8")
    if len(body) > BODY_MAX:
        raise Refused(f"--body: over {BODY_MAX} bytes")
    return body


def checked_body(args: argparse.Namespace, root: Path, opened: clonecheck.Opened | None) -> bytes:
    """The body as `pr create` sends it, with every check `pr create` makes on one: where the
    file may be and how it is read, the size (`_body`), and no attribution line
    (`check_attribution`). An agent's own `pr edit` takes its body only through here, so the two
    cannot drift apart (tsk-y2ydmwqnjrd0)."""
    body = _body(args, root, opened)
    check_attribution(body)
    return body


def check_attribution(body: bytes) -> None:
    """Refused when a line of `body` is an attribution line (ATTRIBUTION). Lines are split as
    Markdown splits them, at `\\r\\n`, a lone `\\r` and `\\n`; bytes that are not UTF-8 are read
    as replacement characters, which count as the symbols before a line's text."""
    text = body.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    for number, line in enumerate(text.split("\n"), start=1):
        if ATTRIBUTION.match(line):
            raise Refused(
                f"the body has an attribution line (line {number}: Generated with, Generated by,"
                " Co-Authored-By: or Claude-Session: at its start, or one of the last two as a"
                " link); pull requests here carry none"
            )


def _lead_body(args: argparse.Namespace, root: Path, opened: clonecheck.Opened | None) -> str:
    """A merge's or an edit's body (`_body`) as text, without its footer lines
    (`strip_footer`); how many went is said on stderr, so the lead sees it."""
    try:
        text = _body(args, root, opened).decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("the body is not UTF-8 text") from None
    kept, dropped = strip_footer(text)
    if dropped:
        sys.stderr.write(f"maity: left out {dropped} footer line(s) of the body\n")
    return kept


def _run_command(args: argparse.Namespace, argv: list[str]) -> list[str]:
    """`run list --commit <sha>` and `run view <id> [--job <id>] [--log-failed]`, read only."""
    if args.gh_command == "list":
        if not SHA.fullmatch(args.commit):
            raise Refused(
                f"--commit {args.commit!r}: the commit's full sha, 40 lowercase hex characters"
            )
        return [*argv, f"--commit={args.commit}", f"--json={','.join(RUN_FIELDS)}",
                "--limit=50"]  # fmt: skip
    if not RUN_ID.fullmatch(args.selector):
        raise Refused(f"{args.selector!r}: a run of this repository by its id (digits)")
    if args.job is not None:
        if not RUN_ID.fullmatch(args.job):
            raise Refused(f"--job {args.job!r}: a job by its id (digits)")
        argv.append(f"--job={args.job}")
    if args.log_failed:
        argv.append("--log-failed")
    else:
        argv.append(f"--json={','.join(RUN_VIEW_FIELDS)}")
    return [*argv, "--", args.selector]


def as_text(args: argparse.Namespace) -> bool:
    """Whether maity prints gh's answer as text: a `pr view` without `--json`."""
    return bool(args.gh_group == "pr" and args.gh_command == "view" and args.json_fields is None)


def as_log(args: argparse.Namespace) -> bool:
    """Whether gh's answer is a job log that maity cleans and cuts (`_tail`)."""
    return bool(args.gh_group == "run" and args.gh_command == "view" and args.log_failed)


def _tail(answer: bytes) -> str:
    """A `run view --log-failed` answer cut to its last LOG_TAIL lines, with a line that says
    so, and only those cleaned (`textsafe`: the log is the repository's code's output), so a
    log of megabytes is not scanned whole (review A1719 of #2054)."""
    lines = answer.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    cut = len(lines) > LOG_TAIL
    head = f"maity: cut to the last {LOG_TAIL} of {len(lines)} lines\n" if cut else ""
    return head + "".join(textsafe.clean(line) + "\n" for line in lines[-LOG_TAIL:])


# Reads the caller's role base from the hub for the clone at a root, its `.git` as checked.
RoleOf = Callable[[Path, "clonecheck.Opened | None"], "str | None"]


def check_role(role_of: RoleOf | None, root: Path, opened: clonecheck.Opened | None = None) -> None:
    """Refused unless the hub names this member's role, by its base, `manager` now: a project
    role built on manager counts, one built on any other role does not (context/trust.md: a
    project role grants no more than its base). `role_of` reads the base with the session's
    credential at each call, that session read through `opened`, the clone's checked `.git`;
    None, or a read that fails, refuses (fail closed)."""
    if role_of is None:
        raise Refused("the lead commands need this member's role from the hub")
    role = role_of(root, opened)
    if role != LEAD_ROLE:
        raise Refused(
            f"the lead commands are for a member whose role is {LEAD_ROLE} or built on it; "
            f"the hub names this one's base {role or 'no role'}"
        )


def _readable(answer: bytes) -> str:
    """A `pr view` answer (VIEW_FIELDS, comments with `--comments`) as text; what is not
    the JSON gh gives is printed as it came. Either way the text is someone's: every field is
    cleaned (`textsafe`), one-line fields kept on their line, so no escape reaches the
    terminal and no title or name starts a line of its own."""
    one = textsafe.inline
    try:
        pr = json.loads(answer)
        author = (pr.get("author") or {}).get("login") or "?"
        state = pr["state"] + (" (draft)" if pr.get("isDraft") else "")
        lines = [
            f"#{one(pr['number'])} {one(pr['title'])}",
            f"{one(state)}  {one(pr['headRefName'])} -> {one(pr['baseRefName'])}  by {one(author)}",
            one(pr["url"]),
            "",
            textsafe.clean((pr.get("body") or "").rstrip()) or "(no description)",
        ]
        for comment in pr.get("comments") or []:
            who = one((comment.get("author") or {}).get("login") or "?")
            when = one(comment.get("createdAt", ""))
            lines += ["", f"--- {who}, {when}", textsafe.clean(comment["body"].rstrip())]
    except (ValueError, KeyError, TypeError, AttributeError):
        return textsafe.clean(answer.decode("utf-8", "replace"))
    return "\n".join(lines) + "\n"


def gh_env(environ: Mapping[str, str], gh: str) -> dict[str, str]:
    """gh's environment: ENV_PASSED from maity's, ENV_SET, and a PATH of gh's own directory
    and the system's, so a program gh starts by name is not one placed on the session's
    PATH; on Windows also what a program needs to start there."""
    env = {name: environ[name] for name in ENV_PASSED if name in environ}
    env.update(clonecheck.kept_env(environ, proxy=False))  # gh's proxy names are ENV_PASSED's
    env.update(clonecheck.git_path_env(gh))
    env.update(ENV_SET)
    return env


def run(args: argparse.Namespace, role_of: RoleOf | None = None) -> int:
    """The call, under the runner's placement only (`clonecheck.placement_root`): gh's exit
    code. gh runs in an empty directory of its own, never in the clone, whose .git the
    session can shape: the repository, the branch and the body all come from maity. A lead
    command also needs the LEAD record and the role `manager` from the hub (`role_of`), both
    checked before its body is read or gh starts; `pr edit` without them is the agent's own
    edit (`_own_edit_command`), never a refusal for the missing grant alone."""
    try:
        root = clonecheck.placement_root()
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if root is None:
        raise Refused("maity gh runs only in a session a runner placed; " + ALLOWED)
    try:
        with clonecheck.opened_clone(root) as opened:
            dot_git = None if opened is None else opened.git
            repository, gh = granted(root, dot_git)
            not_lead: str | None = None
            if is_edit(args):  # the lead's edit, else the agent's own (`_own_edit_command`)
                not_lead = lead_or_why(role_of, root, dot_git, opened)
            elif is_lead(args):
                lead_granted(root, dot_git)
                check_role(role_of, root, opened)
            if args.gh_group == "pr" and args.gh_command in QUEUE_COMMANDS:
                request = queue_request(args, root, opened)
            else:
                argv, stdin, edited = command(args, root, repository, gh, opened, not_lead=not_lead)
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if args.gh_group == "pr" and args.gh_command in QUEUE_COMMANDS:
        with tempfile.TemporaryDirectory(prefix="maity-gh-") as empty:
            return queue_call(gh, repository, request, empty)
    text, log = as_text(args), as_log(args)
    with tempfile.TemporaryDirectory(prefix="maity-gh-") as empty:
        if args.gh_group == "pr" and args.gh_command == "merge":
            direct_merge_only(gh, repository, args.selector, args.head_commit, empty)
        done = subprocess.run(  # noqa: S603 - the recorded gh, arguments built above
            argv,
            input=stdin,
            cwd=empty,
            env=gh_env(os.environ, gh),
            check=False,
            capture_output=True,
        )
    if args.gh_group == "pr" and args.gh_command == "list":
        return _listed(done, args.limit, args.as_json)
    # Every answer of gh is printed cleaned (review A1721 of #2054): a confirmation can echo a
    # title or a branch someone else wrote, on either stream.
    if edited is not None and done.returncode == 0:  # one line, also when gh printed nothing
        sys.stdout.write(_edited(done.stdout, edited))
        sys.stdout.flush()
    elif done.stdout:
        out = _readable(done.stdout) if text else _tail(done.stdout) if log else _clean(done.stdout)
        sys.stdout.write(out)
        sys.stdout.flush()
    if done.stderr:
        sys.stderr.write(_clean(done.stderr))
        sys.stderr.flush()
    return done.returncode


def _listed(done: subprocess.CompletedProcess[bytes], limit: int, as_json: bool) -> int:
    """`pr list`'s output from gh's answer, all or nothing: a failed gh, an answer that is not
    the list `open_prs` takes, or more than `limit` pull requests (gh was asked for one more)
    print nothing on stdout. The fields are checked, so they print as they came."""
    if done.stderr:
        sys.stderr.write(_clean(done.stderr))
    if done.returncode != 0:
        sys.stderr.write("maity: gh could not list the open pull requests; nothing listed\n")
        return done.returncode
    prs = open_prs(done.stdout)
    if len(prs) > limit:
        sys.stderr.write(
            f"maity: more than {limit} open pull requests; nothing listed "
            f"(--limit, at most {LIST_MAX})\n"
        )
        return 1
    if as_json:
        out = json.dumps(prs) + "\n"
    else:
        out = "".join(
            f"{pr['number']} {pr['headRefOid']} {'true' if pr['isCrossRepository'] else 'false'}"
            f" {pr['headRefName']}\n"
            for pr in prs
        )
    sys.stdout.write(out)
    sys.stdout.flush()
    return 0


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object whose keys are each named once; a repeated key is not gh's answer."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("a key named twice")
    return obj


def head_branch(name: object) -> bool:
    """Whether `name` is a head branch `pr list` prints (review A3182 of #2364): a name
    `git check-ref-format --branch` takes, and one token tools/overlap.sh's row check takes (no
    ASCII space or control byte, its NOT_IN_NAME, in every locale since #2396). Not SELECTOR,
    the grammar for what an agent types: that one refused `release+notes`, which git takes,
    and passed `version.` and `a..b`, which it does not. git's rules, from `refs.c`: no `..`,
    no `@{`, none of HEAD_BRANCH_BANNED and no ASCII control character, no empty component
    (so no leading or trailing `/` and no `//`), no component that starts with `.` or ends in
    `.lock`, no trailing `.`, and, for a branch, no leading `-`, which `--branch` refuses and
    which would read as an option where a tool passes the name on a command line, and not
    exactly `HEAD` (`strbuf_check_branch_ref`; `head` and `x/HEAD` are branches; review of
    #2364 at 38fa3c07). So `@` inside a name
    (`dependabot/npm_and_yarn/@scope/pkg-1.2.3`), `+` and `=` pass. On top, not `@` alone,
    which git reads as HEAD (check-ref-format takes it as `refs/heads/@`), at most
    HEAD_BRANCH_MAX bytes, and every character printable (`str.isprintable`): a
    non-ASCII letter, mark, digit, symbol or punctuation passes, as git and overlap.sh take
    them; a Unicode space, line or paragraph separator, format character (a direction
    override, a zero-width space), surrogate, private-use or unassigned code point does not,
    though git and overlap.sh take them: they print as something other than what they are (a
    space, a line break, nothing, reversed text). Such a name, like
    any other this refuses, refuses the whole list, never only its row: a list with a row left
    out would read as all the open pull requests. The forge keeps branches as git refs, so a
    name git refuses is not a real branch's, and refusing it costs no list of real ones."""
    if not isinstance(name, str) or name in ("", "@", "HEAD") or not name.isprintable():
        return False
    if len(name.encode("utf-8")) > HEAD_BRANCH_MAX or name.startswith("-"):
        return False
    if any(c in HEAD_BRANCH_BANNED for c in name) or ".." in name or "@{" in name:
        return False
    if name.endswith("."):
        return False
    return all(
        part and not part.startswith(".") and not part.endswith(".lock") for part in name.split("/")
    )


def open_prs(answer: bytes) -> list[dict[str, Any]]:
    """gh's `pr list --json=<LIST_FIELDS>` answer, checked whole: a JSON list of objects with
    exactly LIST_FIELDS, the number a pull request's (NUMBER) and none twice, the head commit
    40 or 64 lowercase hex characters, the fork flag a real bool and the head branch a branch
    name git takes (`head_branch`). Refused otherwise (fail closed); the objects come back in
    gh's order, their fields in LIST_FIELDS'."""

    def refuse(why: str) -> Refused:
        return Refused(f"gh's list of open pull requests {why}; nothing listed")

    try:
        prs = json.loads(answer, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise refuse("is not JSON gh gives") from None
    if not isinstance(prs, list):
        raise refuse("is not a list")
    checked: list[dict[str, Any]] = []
    seen: set[int] = set()
    for pr in prs:
        if not isinstance(pr, dict) or set(pr) != set(LIST_FIELDS):
            raise refuse(f"holds an entry without exactly the fields {', '.join(LIST_FIELDS)}")
        number, oid, name, fork = (pr[field] for field in LIST_FIELDS)
        if type(number) is not int or not NUMBER.fullmatch(str(number)):
            raise refuse("holds a number that is not a pull request's")
        if not isinstance(oid, str) or not HEAD_OID.fullmatch(oid):
            raise refuse(f"holds a head commit of pull request {number} that is not a full sha")
        if type(fork) is not bool:
            raise refuse(f"holds a fork flag of pull request {number} that is not true or false")
        if not head_branch(name):
            raise refuse(f"holds a head branch of pull request {number} that is not a branch name")
        if number in seen:
            raise refuse(f"names pull request {number} twice")
        seen.add(number)
        checked.append({field: pr[field] for field in LIST_FIELDS})
    return checked


# What the merge reads first (the lead's ruling on review A1804 of #2054): GitHub's own
# merge-queue state for the pull request, through one fixed GraphQL query. It answers for a
# queue whatever configured it, a ruleset or a classic branch protection rule, and for every
# reader; the owner, the name and the number go as variables, never into the query's text.
MERGE_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) {"
    " baseRefName headRefOid isMergeQueueEnabled isInMergeQueue } } }"
)
QUEUE_FIELDS = ("isMergeQueueEnabled", "isInMergeQueue")


def direct_merge_only(gh: str, repository: str, number: str, head: str, cwd: str) -> None:
    """Refused unless the pull request merges directly, as a squash of `head` (review A1804
    of #2054). On a base branch with a merge queue `gh pr merge` hands the method and the
    moment to the queue, so `--squash` and `--match-head-commit` would be flags, not the
    outcome. So maity asks GitHub first (`gh api graphql`, MERGE_QUERY, the pinned host,
    owner and name, the checked number as an integer) and goes on only when both
    `isMergeQueueEnabled` and `isInMergeQueue` are literally false and `headRefOid` is
    `head`. A failed read, no JSON, an `errors` member, a missing pull request or a field
    that is missing or of another type refuses (fail closed)."""
    host, owner, name = owner_name(repository)
    argv = [gh, "api", "graphql", f"--hostname={host}", "-f", f"query={MERGE_QUERY}",
            "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}"]  # fmt: skip
    answer = _gh_json(gh, argv, cwd)
    pr: Any = None
    if isinstance(answer, dict) and "errors" not in answer:
        data = answer.get("data")
        repo = data.get("repository") if isinstance(data, dict) else None
        pr = repo.get("pullRequest") if isinstance(repo, dict) else None
    if not isinstance(pr, dict) or any(pr.get(f) is not False for f in QUEUE_FIELDS):
        raise Refused(
            f"pull request {number} does not merge directly (a merge queue, or GitHub could "
            "not say): maity gh pr merge merges only by a direct squash of the head named; on a "
            "base branch with a merge queue, put it into the queue with maity gh pr enqueue"
        )
    if pr.get("headRefOid") != head:
        raise Refused(
            f"pull request {number}'s head is not {head} (it moved, or GitHub could not say): "
            "read it again before merging"
        )


# --- the merge queue (cli/context/runner.md bdc874e6) -----------------------------------------
#
# `pr enqueue` puts a pull request whose head is the approved one into the base branch's merge
# queue, as a squash; `pr dequeue` takes it out. Each is a few fixed GraphQL documents and, for
# the enqueue, the one REST PATCH `pr edit` makes: the owner, the name, the number, the base,
# the node id and the head always go as variables, never into a document's text.

# The pull request and its repository, read before the enqueue and again after its PATCH: the
# queue state, the head, the title the PATCH set, the node id the mutation takes, the author
# the squash is credited to, and which merge methods the repository allows.
QUEUE_STATE_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) {"
    " squashMergeAllowed mergeCommitAllowed rebaseMergeAllowed"
    " pullRequest(number: $number) {"
    " id number title baseRefName headRefOid isMergeQueueEnabled isInMergeQueue"
    " author { __typename login ... on User { name email databaseId } ... on Bot { databaseId } }"
    " } } }"
)
# The base branch's queue and the merge method it is configured with. A read of its own, so a
# GitHub that does not answer it (no such field, no right to read the configuration) leaves the
# state read above intact; then the repository's allowed methods decide (`queue_method`).
QUEUE_METHOD_QUERY = (
    "query($owner: String!, $name: String!, $branch: String!) {"
    " repository(owner: $owner, name: $name) {"
    " mergeQueue(branch: $branch) { configuration { mergeMethod } } } }"
)
ENQUEUE_MUTATION = (
    "mutation($id: ID!, $head: GitObjectID!) {"
    " enqueuePullRequest(input: {pullRequestId: $id, expectedHeadOid: $head}) {"
    " mergeQueueEntry { position state } } }"
)
DEQUEUE_MUTATION = (
    "mutation($id: ID!) { dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { state } } }"
)
SQUASH = "SQUASH"
NOREPLY = "users.noreply.github.com"


@dataclass(frozen=True)
class QueueRequest:
    """What `pr enqueue` or `pr dequeue` was given, checked: the command, the pull request's
    number, and for the enqueue the approved head, the subject and the body (footer dropped)."""

    command: str
    number: str
    head: str = ""
    subject: str = ""
    body: str = ""


@dataclass(frozen=True)
class QueueState:
    """`QUEUE_STATE_QUERY`'s answer, every field checked for its type (`queue_state`)."""

    node_id: str
    title: str
    base: str
    head: str
    queue_on: bool
    queued: bool
    squash_only: bool
    author_kind: str
    author_login: str
    author_name: str
    author_email: str
    author_id: int | None


def queue_request(
    args: argparse.Namespace, root: Path, opened: clonecheck.Opened | None
) -> QueueRequest:
    """The enqueue's or dequeue's arguments, checked as the merge checks its own: the number,
    the head's full sha, a one-line subject, and the body as the merge sends it (`_lead_body`:
    `--body` or a `--body-file` in the clone or the scratch, UTF-8, at most BODY_MAX bytes, the
    footer lines dropped)."""
    if not NUMBER.fullmatch(args.selector):
        raise Refused(f"{args.selector!r}: the merge queue takes a pull request by its number")
    if args.gh_command == "dequeue":
        return QueueRequest("dequeue", args.selector)
    if not SHA.fullmatch(args.head_commit):
        raise Refused(
            f"--match-head-commit {args.head_commit!r}: the head's full sha, "
            "40 lowercase hex characters"
        )
    if not args.subject.strip() or not args.subject.isprintable():
        raise Refused("--subject: one line of text")
    body = _lead_body(args, root, opened)
    return QueueRequest("enqueue", args.selector, args.head_commit, args.subject, body)


def _graphql(gh: str, repository: str, document: str, variables: list[str], cwd: str) -> Any:
    """gh's JSON answer to one fixed GraphQL document with `variables` (`-f name=value`, or
    `-F` for an integer), on the pinned host; None when gh failed or answered no JSON."""
    host, _, _ = owner_name(repository)
    argv = [gh, "api", "graphql", f"--hostname={host}", "-f", f"query={document}", *variables]
    return _gh_json(gh, argv, cwd)


def _at(value: Any, *keys: str) -> Any:
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def queue_state(gh: str, repository: str, number: str, cwd: str) -> QueueState:
    """The pull request as `QUEUE_STATE_QUERY` reads it. Refused (fail closed) on a failed
    read, an `errors` member, another pull request's answer, or any field missing or of
    another type; a name or email the author left empty reads as an empty string."""
    _, owner, name = owner_name(repository)
    answer = _graphql(gh, repository, QUEUE_STATE_QUERY,
                      ["-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}"],
                      cwd)  # fmt: skip
    cannot = Refused(f"GitHub's state of pull request {number} could not be read: nothing queued")
    if not isinstance(answer, dict) or "errors" in answer:
        raise cannot
    repo = _at(answer, "data", "repository")
    pr = _at(repo, "pullRequest")
    if not isinstance(pr, dict) or type(pr.get("number")) is not int or pr["number"] != int(number):
        raise cannot
    strings: list[Any] = [pr.get(f) for f in ("id", "title", "baseRefName", "headRefOid")]
    flags: list[Any] = [pr.get(f) for f in ("isMergeQueueEnabled", "isInMergeQueue")]
    methods = [_at(repo, f) for f in ("squashMergeAllowed", "mergeCommitAllowed",
                                      "rebaseMergeAllowed")]  # fmt: skip
    author = pr.get("author")
    if (not all(isinstance(s, str) and s for s in strings)
            or not all(type(f) is bool for f in (*flags, *methods))
            or not isinstance(author, dict)):  # fmt: skip
        raise cannot
    kind, login = author.get("__typename"), author.get("login")
    name_, email, ident = author.get("name"), author.get("email"), author.get("databaseId")
    if (not isinstance(kind, str) or not isinstance(login, str) or not login
            or not isinstance(name_ or "", str) or not isinstance(email or "", str)
            or (ident is not None and type(ident) is not int)):  # fmt: skip
        raise Refused(
            f"the author of pull request {number}, whom the squash is credited to, could not be "
            "read: nothing queued"
        )
    squash, merge_commit, rebase = methods
    return QueueState(
        node_id=strings[0], title=strings[1], base=strings[2], head=strings[3],
        queue_on=flags[0], queued=flags[1],
        squash_only=bool(squash and not merge_commit and not rebase),
        author_kind=kind, author_login=login, author_name=name_ or "", author_email=email or "",
        author_id=ident,
    )  # fmt: skip


def queue_method(gh: str, repository: str, state: QueueState, cwd: str) -> str:
    """How the squash is assured, in words for the lead; Refused when it is not. The queue's
    own configuration (`QUEUE_METHOD_QUERY`) decides when GitHub gives it: SQUASH or a refusal
    naming the method. When GitHub gives none (a failed read, an `errors` member, no
    configuration), the repository must allow squash merging only, so no queue on it can merge
    another way."""
    _, owner, name = owner_name(repository)
    answer = _graphql(gh, repository, QUEUE_METHOD_QUERY,
                      ["-f", f"owner={owner}", "-f", f"name={name}", "-f", f"branch={state.base}"],
                      cwd)  # fmt: skip
    method = None
    if isinstance(answer, dict) and "errors" not in answer:
        method = _at(answer, "data", "repository", "mergeQueue", "configuration", "mergeMethod")
    if isinstance(method, str):
        if method != SQUASH:
            raise Refused(
                f"the merge queue of {textsafe.inline(state.base)} merges by "
                f"{textsafe.inline(method)}, not by squash: nothing queued"
            )
        return "squash: the merge queue's configuration says SQUASH"
    if not state.squash_only:
        raise Refused(
            "GitHub did not say the merge queue's method, and the repository allows other merge "
            "methods than squash: nothing queued"
        )
    return (
        "squash: GitHub did not say the merge queue's method; the repository allows squash "
        "merging only"
    )


def squash_author(state: QueueState) -> str:
    """The account the squash is credited to, as GitHub names the pull request's author: its
    login, its name and its public email as the account shows them, and the no-reply address
    GitHub gives an account whose email is private. Which address the commit gets is GitHub's
    (verified on first use)."""
    one = textsafe.inline
    login = state.author_login + ("[bot]" if state.author_kind == "Bot" else "")
    noreply = f"{state.author_id}+{login}@{NOREPLY}" if state.author_id is not None else "unknown"
    return (
        f"login {one(login)}, name {one(state.author_name) or '(none)'}, "
        f"email {one(state.author_email) or '(not public)'}, no-reply address {one(noreply)}"
    )


def queue_call(gh: str, repository: str, request: QueueRequest, cwd: str) -> int:
    """`pr enqueue` or `pr dequeue`, after the lead's gates; 0 when GitHub took the change."""
    if request.command == "dequeue":
        return dequeue(gh, repository, request, cwd)
    return enqueue(gh, repository, request, cwd)


def enqueue(gh: str, repository: str, request: QueueRequest, cwd: str) -> int:
    """Read the pull request; refuse unless its base has a merge queue, it is not in it yet,
    its head is the one named and the queue squashes (`queue_method`); set its title and body
    to the subject and the body (the one PATCH `pr edit` makes); read it again and refuse
    unless the head is still the one named and the title the subject; print the squash's
    author and subject; then enqueue it with the head named as the expected one, so GitHub
    refuses a head that moved in between."""
    number = request.number
    state = queue_state(gh, repository, number, cwd)
    if not state.queue_on:
        raise Refused(
            f"pull request {number}'s base branch {textsafe.inline(state.base)} has no merge "
            "queue: merge it with maity gh pr merge"
        )
    if state.queued:
        raise Refused(f"pull request {number} is in the merge queue already")
    if state.head != request.head:
        raise Refused(
            f"pull request {number}'s head is {textsafe.inline(state.head)}, not {request.head} "
            "(it moved): nothing queued"
        )
    method = queue_method(gh, repository, state, cwd)
    host, owner, name = owner_name(repository)
    patch = [gh, "api", f"--hostname={host}", "--method=PATCH",
             f"repos/{owner}/{name}/pulls/{number}", "--input=-"]  # fmt: skip
    fields = json.dumps({"title": request.subject, "body": request.body}).encode("utf-8")
    done = subprocess.run(  # noqa: S603 - the recorded gh, arguments built above
        patch, input=fields, cwd=cwd, env=gh_env(os.environ, gh), check=False,
        capture_output=True,
    )  # fmt: skip
    if done.returncode != 0:
        if done.stderr:
            sys.stderr.write(_clean(done.stderr))
        sys.stderr.write(f"maity: the title and body of #{number} were not set; nothing queued\n")
        return done.returncode
    after = queue_state(gh, repository, number, cwd)
    if after.head != request.head:
        raise Refused(
            f"pull request {number}'s head moved to {textsafe.inline(after.head)} while its "
            "title and body were set: nothing queued"
        )
    if after.title != request.subject or after.queued or not after.queue_on:
        raise Refused(
            f"pull request {number} is not as set (its title, or its queue state, changed): "
            "nothing queued"
        )
    one = textsafe.inline
    sys.stdout.write(
        f"maity: {method}\n"
        f"maity: the squash's author (verify on first use): {squash_author(after)}\n"
        f"maity: the squash's subject (verify on first use): {one(request.subject)} (#{number})\n"
    )
    sys.stdout.flush()
    answer = _graphql(gh, repository, ENQUEUE_MUTATION,
                      ["-f", f"id={after.node_id}", "-f", f"head={request.head}"], cwd)  # fmt: skip
    entry = _at(answer, "data", "enqueuePullRequest", "mergeQueueEntry")
    if not isinstance(answer, dict) or "errors" in answer or not isinstance(entry, dict):
        sys.stderr.write(
            f"maity: GitHub did not confirm #{number} in the merge queue: read it with maity gh pr"
            " view before trying again\n"
        )
        return 1
    position, status = entry.get("position"), entry.get("state")
    where = f"position {position}" if type(position) is int else "position unknown"
    said = one(status) if isinstance(status, str) else "state unknown"
    sys.stdout.write(
        f"enqueued pull request #{number} at {request.head} into the merge queue of "
        f"{one(after.base)}: {where}, {said}\n"
    )
    return 0


def dequeue(gh: str, repository: str, request: QueueRequest, cwd: str) -> int:
    """Take the pull request out of the merge queue; refused unless GitHub says it is in one."""
    number = request.number
    state = queue_state(gh, repository, number, cwd)
    if not state.queued:
        raise Refused(f"pull request {number} is not in a merge queue")
    answer = _graphql(gh, repository, DEQUEUE_MUTATION, ["-f", f"id={state.node_id}"], cwd)
    done = _at(answer, "data", "dequeuePullRequest")
    if not isinstance(answer, dict) or "errors" in answer or not isinstance(done, dict):
        sys.stderr.write(f"maity: GitHub did not confirm #{number} out of the merge queue\n")
        return 1
    sys.stdout.write(f"took pull request #{number} out of the merge queue\n")
    return 0


def _clean(answer: bytes) -> str:
    """gh's output as text with every character a terminal acts on shown as an escape
    (`textsafe.clean`); line feeds and tabs stay."""
    return textsafe.clean(answer.decode("utf-8", "replace"))
