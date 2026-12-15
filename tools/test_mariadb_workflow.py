"""The MariaDB run's checkouts: the suites run a commit of main, never free text.

.github/workflows/hub-mariadb.yml runs on main's clock and on a start from ci, in the default
branch's context, and its suites run on the self-hosted runner when HUB_RUNNER_LABEL is set. The
code they run is safe there only because they check out a commit of main (context/process.md, the
entry on the MariaDB run's checkouts). Two kinds of checkout hold that:

- `decide`, on a hosted runner, checks out the candidate first: the event's own commit, or for a
  hand start the sha input. Its script then refuses a hand start's commit that is not an ancestor
  of origin/main, and only then outputs the commit as `sha`.
- Every other job checks out that validated `sha` output, and needs decide.

This test holds both. The workflow is parsed (a strict reader of the YAML the workflow uses, checked
against PyYAML where that is installed), so every `actions/checkout` step of every job is found
whatever the order of its keys. Decide's script is run with bash against stand-ins for git and gh,
on a commit of main and on one outside it, and on each of its automatic paths: the outside commit
must end in a nonzero status with no `sha` output, a commit of main in exactly one `sha` output,
the checked one.

It also holds the report job's ci-red issue: the close decision reads only the body and comments the
workflow's own token wrote, by the REST user id and type of github-actions[bot] (its jq filters run on
samples where jq is installed, the close run against stand-ins for gh and git), and a red run locks
the issue it opened or commented on (the script run against a stand-in for gh).

What it does not cover: a checkout made another way than an `actions/checkout` step (a `git
clone` or `git fetch` in a run script, another action that fetches code). Those are for review.

Standard library only, PyYAML optional:
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "hub-mariadb.yml"

# A hand start: a dispatch that is not ci's own start on main. The same expression decides the
# checkout of `decide` and the HAND variable its script reads, so the two cannot disagree.
HAND = "github.event_name == 'workflow_dispatch' && !(inputs.trigger == 'ci' && github.ref == 'refs/heads/main')"
# The event's own commit, or the sha input outside ci's start on main. On a schedule and on ci's
# start inputs.sha is not used, so the ref is github.sha, the head of main.
DECIDE_REF = "${{ (!(inputs.trigger == 'ci' && github.ref == 'refs/heads/main') && inputs.sha) || github.sha }}"
DECIDED_SHA = "${{ needs.decide.outputs.sha }}"
SUITES = ("hub-mariadb", "hub-mariadb-11-8")


class YamlError(ValueError):
    pass


_KEY = re.compile(r"([A-Za-z0-9_.-]+):(?:[ \t]+(.*))?$")


class Yaml:
    """A strict reader of the YAML subset GitHub workflows here are written in: block mappings and
    sequences, plain, quoted and flow-sequence scalars, `|`, `|-`, `>` and `>-` block scalars.
    Anything else (anchors, tags, flow mappings, a duplicate key, a line it cannot place) raises
    instead of being skipped, so a step cannot hide from the checks by its form."""

    def __init__(self, text: str) -> None:
        self.lines = text.splitlines()
        self.i = 0

    def error(self, what: str) -> YamlError:
        return YamlError("%s, line %d" % (what, self.i + 1))

    def parse(self) -> Any:
        p = self.peek()
        node = None if p is None else self.block(p[0])
        if self.peek() is not None:
            raise self.error("unexpected line")
        return node

    def peek(self) -> tuple[int, str] | None:
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if "\t" in line[: len(line) - len(line.lstrip())]:
                raise self.error("tab in indentation")
            s = line.strip()
            if s and not s.startswith("#"):
                return len(line) - len(line.lstrip(" ")), s
            self.i += 1
        return None

    @staticmethod
    def is_item(s: str) -> bool:
        return s == "-" or s.startswith("- ")

    def block(self, ind: int) -> Any:
        p = self.peek()
        assert p is not None and p[0] == ind
        return self.sequence(ind) if self.is_item(p[1]) else self.mapping(ind)

    def mapping(self, ind: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while (p := self.peek()) is not None and p[0] >= ind:
            if p[0] > ind or self.is_item(p[1]):
                raise self.error("unexpected indentation")
            m = _KEY.match(p[1])
            if not m:
                raise self.error("not a key")
            key = m.group(1)
            if key in out:
                raise self.error("duplicate key %r" % key)
            self.i += 1
            out[key] = self.value(m.group(2) or "", ind)
        return out

    def sequence(self, ind: int) -> list[Any]:
        out: list[Any] = []
        while (p := self.peek()) is not None and p[0] == ind and self.is_item(p[1]):
            if p[1] == "-":
                self.i += 1
                out.append(self.value("", ind))
                continue
            rest = p[1][2:]
            col = ind + 2 + len(rest) - len(rest.lstrip(" "))
            rest = rest.lstrip(" ")
            if _KEY.match(rest):
                # the item is a mapping whose first key sits right after the dash
                self.lines[self.i] = " " * col + rest
                out.append(self.mapping(col))
            elif rest[0] in "|>":
                self.i += 1
                out.append(self.block_scalar(rest, ind))
            else:
                self.i += 1
                out.append(self.inline(rest))
        if p is not None and p[0] > ind:
            raise self.error("unexpected indentation")
        return out

    def value(self, val: str, ind: int) -> Any:
        val = val.strip()
        if not val or val.startswith("#"):
            p = self.peek()
            if p is not None and (p[0] > ind or (p[0] == ind and self.is_item(p[1]))):
                return self.block(p[0])
            return None
        if val[0] in "|>":
            return self.block_scalar(val, ind)
        return self.inline(val)

    def block_scalar(self, header: str, ind: int) -> str:
        m = re.fullmatch(r"([|>])(-?)(?:\s+#.*)?", header)
        if not m:
            raise self.error("unsupported block scalar header %r" % header)
        raw: list[str] = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.strip() and len(line) - len(line.lstrip(" ")) <= ind:
                break
            raw.append(line if line.strip() else "")
            self.i += 1
        while raw and not raw[-1]:
            raw.pop()
        if not raw:
            return ""
        at = len(raw[0]) - len(raw[0].lstrip(" "))
        body = []
        for line in raw:
            if line and len(line) - len(line.lstrip(" ")) < at:
                raise self.error("block scalar line less indented than its first")
            body.append(line[at:])
        if m.group(1) == "|":
            text = "\n".join(body)
        else:
            text = ""
            for line in body:
                if line.startswith((" ", "\t")):
                    raise self.error("more-indented line in a folded scalar")
                if not line:
                    text += "\n"
                else:
                    text += (" " if text and not text.endswith("\n") else "") + line
        return text if m.group(2) == "-" else text + "\n"

    def inline(self, val: str) -> Any:
        node, rest = self.scalar(val)
        rest = rest.strip()
        if rest and not rest.startswith("#"):
            raise self.error("text after a value: %r" % rest)
        return node

    def scalar(self, val: str, flow: bool = False) -> tuple[Any, str]:
        c = val[0]
        if c == '"':
            j = 1
            while j < len(val) and val[j] != '"':
                j += 2 if val[j] == "\\" else 1
            if j >= len(val):
                raise self.error("unterminated string")
            return json.loads(val[: j + 1]), val[j + 1 :]
        if c == "'":
            j = 1
            while True:
                k = val.find("'", j)
                if k < 0:
                    raise self.error("unterminated string")
                if val[k + 1 : k + 2] == "'":
                    j = k + 2
                    continue
                return val[1:k].replace("''", "'"), val[k + 1 :]
        if c == "[" and not flow:
            items: list[Any] = []
            rest = val[1:].lstrip()
            if rest.startswith("]"):
                return items, rest[1:]
            while True:
                item, rest = self.scalar(rest.lstrip(), flow=True)
                items.append(item)
                rest = rest.lstrip()
                if rest.startswith(","):
                    rest = rest[1:]
                elif rest.startswith("]"):
                    return items, rest[1:]
                else:
                    raise self.error("unterminated flow sequence")
        if c in "[]{}&*!%@`|>," or (c in "?:-" and val[1:2] in ("", " ")):
            raise self.error("unsupported value %r" % val)
        m = re.search(r"\s#" + (r"|[,\]]" if flow else ""), val)
        end = m.start() if m else len(val)
        return self.plain(val[:end].strip()), val[end:]

    @staticmethod
    def plain(s: str) -> Any:
        if s in ("true", "True", "TRUE"):
            return True
        if s in ("false", "False", "FALSE"):
            return False
        if s in ("", "~", "null", "Null", "NULL"):
            return None
        if re.fullmatch(r"[-+]?[0-9]+", s):
            return int(s)
        if re.fullmatch(r"(?i)yes|no|on|off|y|n|[-+]?([0-9]*\.[0-9]+|[0-9]+\.)", s):
            raise YamlError("ambiguous plain scalar %r: quote it" % s)
        return s


def checkout_problems(workflow: Any) -> list[str]:
    """Every way the workflow's `actions/checkout` steps leave the rule; [] when they keep it."""
    problems: list[str] = []
    jobs = workflow.get("jobs") if isinstance(workflow, dict) else None
    if not isinstance(jobs, dict) or "decide" not in jobs:
        return ["no jobs, or no job decide"]
    found: dict[str, list[dict[str, Any]]] = {}
    for name, job in jobs.items():
        if not isinstance(job, dict):
            problems.append("%s: not a mapping" % name)
            continue
        if "uses" in job:
            problems.append("%s: a reusable workflow, whose checkouts this test cannot see" % name)
        steps = job.get("steps")
        if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
            problems.append("%s: steps are not a list of mappings" % name)
            continue
        found[name] = []
        for n, step in enumerate(steps):
            uses = step.get("uses")
            if not isinstance(uses, str) or not re.match(r"actions/checkout(@|$)", uses.strip().lower()):
                continue
            opts = step.get("with")
            if not isinstance(opts, dict):
                problems.append("%s step %d: a checkout without `with` (and so without ref)" % (name, n))
                continue
            if "repository" in opts:
                problems.append("%s step %d: a checkout of another repository" % (name, n))
            found[name].append(opts)
    decide = [o.get("ref") for o in found.get("decide", [])]
    if decide != [DECIDE_REF]:
        problems.append("decide: checkouts %r, not the one of %r" % (decide, DECIDE_REF))
    for name, checkouts in found.items():
        if name == "decide":
            continue
        for opts in checkouts:
            if opts.get("ref") != DECIDED_SHA:
                problems.append("%s: checks out %r, not decide's sha" % (name, opts.get("ref")))
        needs = jobs[name].get("needs")
        needs = [needs] if isinstance(needs, str) else needs
        if checkouts and (not isinstance(needs, list) or "decide" not in needs):
            problems.append("%s: checks out decide's sha without needing decide" % name)
    for name in SUITES:
        if len(found.get(name, [])) != 1:
            problems.append("%s: %d checkouts, not one" % (name, len(found.get(name, []))))
    return problems


def decide_step(workflow: dict[str, Any]) -> dict[str, Any]:
    steps = [s for s in workflow["jobs"]["decide"]["steps"] if s.get("id") == "d"]
    assert len(steps) == 1, "decide has %d steps with id d" % len(steps)
    return steps[0]


# Stand-ins for git and gh: they answer only the calls decide's script makes and fail (97) on any
# other, so a new call changes the verdict instead of passing unseen. git answers
# `merge-base --is-ancestor <sha> origin/main` from FAKE_MAIN (the commits of main), and only after
# `git fetch -q origin main`. Every call goes to FAKE_LOG.
FAKE_GIT = """\
import os, sys
args = sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write("git " + " ".join(args) + "\\n")
env = os.environ.get
if args == ["rev-parse", "HEAD"]:
    print(env("FAKE_HEAD")); sys.exit(0)
if args == ["fetch", "-q", "origin", "main"]:
    sys.exit(0)
if len(args) == 4 and args[:2] == ["merge-base", "--is-ancestor"] and args[3] == "origin/main":
    if "git fetch -q origin main" not in open(log).read().splitlines():
        sys.exit(97)
    sys.exit(0 if args[2] in env("FAKE_MAIN").split() else 1)
if len(args) == 3 and args[:2] == ["cat-file", "-e"]:
    sys.exit(0 if env("FAKE_BASE") and args[2] == env("FAKE_BASE") + "^{commit}" else 1)
if args[:2] == ["diff", "--name-only"] and args[2:4] == [env("FAKE_BASE"), env("FAKE_HEAD")]:
    print(env("FAKE_CHANGED", "")); sys.exit(0)
sys.exit(97)
"""
FAKE_GH = """\
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("gh " + " ".join(args) + "\\n")
env = os.environ.get
if args[:2] == ["run", "list"] and "--status" in args:
    status = args[args.index("--status") + 1]
    if status == "success":
        print(env("FAKE_BASE", "")); sys.exit(0)
    if status == "completed":
        print(env("FAKE_LAST", "none")); sys.exit(0)
if args[:2] == ["issue", "list"]:
    print(env("FAKE_ISSUES", "0")); sys.exit(0)
sys.exit(97)
"""

ON_MAIN = "a" * 40
OFF_MAIN = "b" * 40
BASE = "c" * 40
# The automatic paths through the script after the sha output: each must output the head once.
AUTOMATIC = {
    "last run red": {"FAKE_LAST": "failure"},
    "ci-red issue open": {"FAKE_ISSUES": "1"},
    "no green run": {"FAKE_BASE": ""},
    "changed since green": {"FAKE_BASE": BASE, "FAKE_CHANGED": "hub/x.py"},
    "nothing changed": {"FAKE_BASE": BASE},
}


def outputs(path: Path) -> list[tuple[str, str]]:
    """Every (name, value) written to a GITHUB_OUTPUT file, in order, both of GitHub's forms."""
    out: list[tuple[str, str]] = []
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    i = 0
    while i < len(lines):
        line = lines[i]
        if "<<" in line and ("=" not in line or line.index("<<") < line.index("=")):
            name, delim = line.split("<<", 1)
            end = lines.index(delim, i + 1)
            out.append((name, "\n".join(lines[i + 1 : end])))
            i = end + 1
            continue
        name, _, value = line.partition("=")
        out.append((name, value))
        i += 1
    return out


def run_decide(script: str, hand: bool, head: str, extra: dict[str, str] | None = None) -> tuple[int, list[tuple[str, str]], str]:
    """Run the script as GitHub's `shell: bash` does; (status, outputs, call log)."""
    env = {"FAKE_HEAD": head, "FAKE_MAIN": "%s %s" % (ON_MAIN, BASE), **(extra or {})}
    return run_bash(script, hand, (("git", FAKE_GIT), ("gh", FAKE_GH)), env)


def run_bash(script: str, hand: bool, shims: tuple[tuple[str, str], ...], extra: dict[str, str]) -> tuple[int, list[tuple[str, str]], str]:
    """Run a step's script as GitHub's `shell: bash` does, with the given stand-ins first on PATH."""
    tmp = Path(tempfile.mkdtemp())
    try:
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in shims:
            shim = bin_dir / name
            shim.write_text("#!%s\n%s" % (sys.executable, body), encoding="utf-8")
            shim.chmod(0o755)
        (tmp / "d.sh").write_text(script, encoding="utf-8")
        env = {
            "PATH": "%s%s%s" % (bin_dir, os.pathsep, os.environ.get("PATH", "/usr/bin:/bin")),
            "HOME": str(tmp),
            "LC_ALL": "C",
            "HAND": "true" if hand else "false",
            "GH_TOKEN": "not-a-token",
            "GITHUB_REPOSITORY": "example/repository",
            "GITHUB_OUTPUT": str(tmp / "output"),
            "FAKE_LOG": str(tmp / "calls"),
            **extra,
        }
        done = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(tmp / "d.sh")],
            cwd=tmp, env=env, capture_output=True, text=True, timeout=60,
        )
        log = (tmp / "calls").read_text(encoding="utf-8") if (tmp / "calls").exists() else ""
        return done.returncode, outputs(tmp / "output"), log
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def decision_problems(script: str) -> list[str]:
    """Every way decide's script leaves the rule; [] when it keeps it."""
    problems: list[str] = []
    status, out, log = run_decide(script, hand=True, head=OFF_MAIN)
    if status == 0:
        problems.append("a hand start of a commit outside main ends in status 0")
    if any(name in ("sha", "run") for name, _ in out):
        problems.append("a hand start of a commit outside main outputs %r" % out)
    if "git merge-base --is-ancestor %s origin/main" % OFF_MAIN not in log:
        problems.append("a hand start is not checked against origin/main")
    runs = [("hand start on main", True, {})] + [(k, False, v) for k, v in AUTOMATIC.items()]
    for what, hand, extra in runs:
        status, out, _ = run_decide(script, hand=hand, head=ON_MAIN, extra=extra)
        shas = [value for name, value in out if name == "sha"]
        if status != 0:
            problems.append("%s: status %d" % (what, status))
        if shas != [ON_MAIN]:
            problems.append("%s: sha outputs %r, not the checked commit once" % (what, shas))
    return problems


# The ci-red issue. The close decision reads the `red at <sha>` lines of the issue, so it reads only the text the
# workflow's own token wrote, read from the REST API by the author's id and type: github-actions[bot] is user
# 41898282 of type Bot. A login alone does not count. A red run locks the issue it opened or commented on.
OURS = 'select(.user.id == 41898282 and .user.type == "Bot") | .body // ""'
ISSUE_FILTER = OURS
COMMENTS_FILTER = ".[] | " + OURS
READ_ISSUE = 'gh api "repos/$GITHUB_REPOSITORY/issues/$num" --jq \'%s\'' % ISSUE_FILTER
READ_COMMENTS = 'gh api --paginate "repos/$GITHUB_REPOSITORY/issues/$num/comments" --jq \'%s\'' % COMMENTS_FILTER
LOCK = "gh api --method PUT repos/example/repository/issues/%s/lock --silent"


def report_step(workflow: dict[str, Any]) -> dict[str, Any]:
    steps = [s for s in workflow["jobs"]["report"]["steps"] if "run" in s]
    assert len(steps) == 1, "report has %d run steps" % len(steps)
    return steps[0]


def sha(c: str) -> str:
    return c * 40


def red(c: str) -> str:
    return "hub-mariadb is red at %s (run)." % sha(c)


# The REST API's issue and a page of its comments: the workflow's body and comments, and beside them a person,
# a user whose login reads as the bot's, another bot, and a deleted account (user null).
BOT = {"login": "github-actions[bot]", "id": 41898282, "type": "Bot"}
ISSUE = {"number": 5, "user": BOT, "body": red("1")}
COMMENTS = [
    {"id": 1, "user": BOT, "body": red("2")},
    {"id": 2, "user": {"login": "someone", "id": 7, "type": "User"}, "body": red("3")},
    {"id": 3, "user": {"login": "github-actions", "id": 123, "type": "User"}, "body": red("4")},
    {"id": 4, "user": {"login": "github-actions[bot]", "id": 99, "type": "Bot"}, "body": red("6")},
    {"id": 5, "user": None, "body": red("7")},
    {"id": 6, "user": BOT, "body": red("5")},
]

# gh for the report's green path: the two reads answer what --jq would have printed, FAKE_BODY and FAKE_COMMENTS.
FAKE_GH_GREEN = """\
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("gh " + " ".join(args) + "\\n")
if args[:2] == ["issue", "list"]:
    print("5"); sys.exit(0)
if args[:2] == ["api", "repos/example/repository/issues/5"]:
    print(os.environ["FAKE_BODY"]); sys.exit(0)
if args[:3] == ["api", "--paginate", "repos/example/repository/issues/5/comments"]:
    print(os.environ["FAKE_COMMENTS"]); sys.exit(0)
if args[:3] == ["issue", "close", "5"]:
    sys.exit(0)
sys.exit(97)
"""
# git for the green path: every commit exists, FAKE_CONTAINED are the ones the green commit contains.
FAKE_GIT_GREEN = """\
import os, sys
args = sys.argv[1:]
if args[:2] == ["cat-file", "-e"]:
    sys.exit(0)
if args[:2] == ["merge-base", "--is-ancestor"]:
    sys.exit(0 if args[2] in os.environ["FAKE_CONTAINED"].split() else 1)
sys.exit(97)
"""


def green_closes(script: str, body: str, comments: str, contained: list[str]) -> bool:
    env = {
        "RESULT": "success", "SHA": sha("a"), "BASE": sha("c"), "RUN_URL": "https://example/run",
        "FAKE_BODY": body, "FAKE_COMMENTS": comments, "FAKE_CONTAINED": " ".join(contained),
    }
    status, _, log = run_bash(script, False, (("gh", FAKE_GH_GREEN), ("git", FAKE_GIT_GREEN)), env)
    assert status == 0, (status, log)
    return any(c.startswith("gh issue close 5") for c in log.splitlines())

# gh for the report's red path: the open ci-red issue from FAKE_OPEN (empty: none), a new issue is number 7.
FAKE_GH_REPORT = """\
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("gh " + " ".join(args) + "\\n")
if args[:2] == ["issue", "list"]:
    print(os.environ.get("FAKE_OPEN", "")); sys.exit(0)
if args[:2] == ["issue", "create"]:
    print("https://github.com/example/repository/issues/7"); sys.exit(0)
if args[:2] in (["issue", "comment"], ["label", "create"], ["api", "--method"]):
    sys.exit(0)
sys.exit(97)
"""


def red_calls(script: str, open_issue: str) -> tuple[int, list[str]]:
    env = {"RESULT": "failure", "SHA": sha("a"), "BASE": sha("c"), "RUN_URL": "https://example/run", "FAKE_OPEN": open_issue}
    status, _, log = run_bash(script, False, (("gh", FAKE_GH_REPORT),), env)
    return status, log.splitlines()


def lock_problems(script: str) -> list[str]:
    """Every way a red run leaves its issue unlocked; [] when it locks it."""
    problems: list[str] = []
    for open_issue, num, write in (("", "7", "gh issue create"), ("5", "5", "gh issue comment 5")):
        status, calls = red_calls(script, open_issue)
        wrote = [i for i, c in enumerate(calls) if c.startswith(write)]
        locked = [i for i, c in enumerate(calls) if c == LOCK % num]
        if status != 0:
            problems.append("open issue %r: status %d" % (open_issue, status))
        if len(wrote) != 1 or len(locked) != 1 or locked[0] < wrote[0]:
            problems.append("open issue %r: calls %r, not one %r then one lock of %s" % (open_issue, calls, write, num))
    return problems


class CiRedIssue(unittest.TestCase):
    def setUp(self) -> None:
        self.script = report_step(Yaml(WORKFLOW.read_text(encoding="utf-8")).parse())["run"]

    def test_the_close_reads_only_the_workflows_own_text_from_every_page(self) -> None:
        self.assertNotIn('gh issue view "', self.script)
        self.assertEqual(self.script.count(READ_ISSUE), 1)
        self.assertEqual(self.script.count(READ_COMMENTS), 1)

    def test_the_filters_keep_only_the_bot_by_id_and_type(self) -> None:
        jq = shutil.which("jq")
        if not jq:
            self.skipTest("jq is not installed (GitHub's hosted runners have it)")

        def run(flt: str, doc: Any) -> str:
            done = subprocess.run([jq, "-r", flt], input=json.dumps(doc), capture_output=True, text=True, check=True)
            return done.stdout.rstrip("\n")

        self.assertEqual(run(ISSUE_FILTER, ISSUE), red("1"))
        self.assertEqual(run(COMMENTS_FILTER, COMMENTS), "\n".join((red("2"), red("5"))))
        for user in ({"login": "github-actions", "id": 123, "type": "User"}, {"login": "x", "id": 99, "type": "Bot"}, None):
            with self.subTest(issue_user=user):
                self.assertEqual(run(ISSUE_FILTER, {**ISSUE, "user": user}), "")
        self.assertEqual(run(COMMENTS_FILTER, []), "")

    def test_the_close_needs_every_red_commit_of_the_body_and_the_comments(self) -> None:
        # only its opening body: its red line keeps the issue open until the green commit contains it
        self.assertFalse(green_closes(self.script, red("1"), "", []))
        self.assertTrue(green_closes(self.script, red("1"), "", [sha("1")]))
        # an issue someone else opened: no body, the workflow's comments decide
        both = "\n".join((red("2"), red("5")))
        self.assertFalse(green_closes(self.script, "", both, [sha("2")]))
        self.assertTrue(green_closes(self.script, "", both, [sha("2"), sha("5")]))
        # body and comments together
        self.assertFalse(green_closes(self.script, red("1"), red("2"), [sha("2")]))
        self.assertTrue(green_closes(self.script, red("1"), red("2"), [sha("1"), sha("2")]))

    def test_a_red_run_locks_the_issue_it_opened_or_commented_on(self) -> None:
        self.assertEqual(lock_problems(self.script), [])

    def test_the_lock_check_is_red_without_the_lock(self) -> None:
        line = 'gh api --method PUT "repos/$GITHUB_REPOSITORY/issues/$num/lock" --silent\n'
        self.assertIn(line, self.script)
        self.assertNotEqual(lock_problems(self.script.replace(line, ":\n")), [])
        # a lock only on a new issue, or only on one already open, is red too
        create_only = self.script.replace(line, "").replace('num="${num##*/}"', 'num="${num##*/}"; ' + line.strip(), 1)
        self.assertNotEqual(lock_problems(create_only), [])
        comment = 'gh issue comment "$num" --repo "$GITHUB_REPOSITORY" --body "$text"\n'
        self.assertIn(comment, self.script)
        comment_only = self.script.replace(line, "").replace(comment, comment + line, 1)
        self.assertNotEqual(lock_problems(comment_only), [])


class MariadbCheckouts(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.workflow = Yaml(self.text).parse()

    def test_every_checkout_is_the_candidate_in_decide_or_the_decided_sha(self) -> None:
        self.assertEqual(checkout_problems(self.workflow), [])

    def test_an_added_job_with_its_own_ref_is_refused_in_any_key_order(self) -> None:
        for step in (
            "- name: checkout\n        uses: actions/checkout@v4\n        with:\n          ref: ${{ inputs.sha }}",
            "- with:\n          ref: ${{ inputs.sha }}\n        uses: actions/checkout@v4",
            "- uses: actions/checkout@v4",
            "- uses: actions/checkout@v4\n        with:\n          repository: someone/fork\n          ref: " + DECIDED_SHA,
        ):
            with self.subTest(step=step):
                job = "\n  added-by-test:\n    needs: decide\n    runs-on: ubuntu-latest\n    steps:\n      %s\n" % step
                problems = checkout_problems(Yaml(self.text + job).parse())
                self.assertTrue(any(p.startswith("added-by-test") for p in problems), problems)
        unread = "\n  added-by-test:\n    steps:\n      - {uses: actions/checkout@v4, with: {ref: x}}\n"
        with self.assertRaises(YamlError):
            Yaml(self.text + unread).parse()

    def test_the_reader_agrees_with_pyyaml(self) -> None:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            self.skipTest("PyYAML is not installed (ci installs it from tools/requirements/site.txt)")
        theirs = yaml.safe_load(self.text)
        theirs["on"] = theirs.pop(True)  # YAML 1.1 reads the key `on` as true
        self.assertEqual(self.workflow, theirs)

    def test_decide_reads_hand_with_the_same_expression(self) -> None:
        step = decide_step(self.workflow)
        self.assertEqual(step["env"]["HAND"], "${{ " + HAND + " }}")
        self.assertEqual(step["shell"], "bash")
        self.assertIn("inputs.trigger == 'ci' && github.ref == 'refs/heads/main'", DECIDE_REF)

    def test_decide_outputs_the_checked_sha(self) -> None:
        self.assertEqual(self.workflow["jobs"]["decide"]["outputs"]["sha"], "${{ steps.d.outputs.sha }}")

    def test_the_script_refuses_a_commit_outside_main_and_outputs_a_commit_of_main_once(self) -> None:
        self.assertEqual(decision_problems(decide_step(self.workflow)["run"]), [])

    def test_the_script_checks_are_red_for_known_mutants(self) -> None:
        script = decide_step(self.workflow)["run"]
        refuse = re.search(r"; exit [1-9][0-9]*\n", script)
        assert refuse, "no `; exit <nonzero>` in decide's script to mutate"
        out = 'echo "sha=$sha" >> "$GITHUB_OUTPUT"\n'
        self.assertIn(out, script)
        red = {
            "refusal disabled": script[: refuse.start()] + "; : # exit 1\n" + script[refuse.end() :],
            "a second sha output": script.replace(out, out + out, 1),
            "an unchecked sha output after the checked one": script.replace(out, out + 'echo "sha=%s" >> "$GITHUB_OUTPUT"\n' % OFF_MAIN, 1),
        }
        for what, mutant in red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(decision_problems(mutant), [])
        # another nonzero status still refuses
        green = script[: refuse.start()] + "; exit 2\n" + script[refuse.end() :]
        self.assertEqual(decision_problems(green), [])


if __name__ == "__main__":
    unittest.main()
