"""audit.yml's advisory check of the pinned actions: who may write, when, and what a pull request fails on.

- `action-advisories` reads only (`contents: read`), runs tools/action_advisories.py, and hands its exit
  code and report to the next job as outputs. Its script is run against a stand-in for python: a pull
  request fails on exit 1 alone and warns on 2 and 3; a push, or a start by hand off main, fails on
  anything but 0; on the clock or a start by hand on main it ends green whatever the exit code, since
  GitHub hands a failed job's outputs to no later job, and the report job turns the run red.
- `action-advisories-report` alone holds `issues: write`, runs only on the clock or a start by hand on
  main, one at a time (its concurrency group), finds the open issue through the REST API by the
  author's id and type (github-actions[bot], user 41898282 of type Bot), locks the issue on every
  write, and fails when the status is not 0. Its script is run against a stand-in for gh, and a whole
  reporting run is run with a failed job's outputs dropped.
- No run script in audit.yml has a `${{ }}` in it: every value comes in through env.

Standard library only (jq optional):
    python3 -m unittest discover -s tools -p 'test_action_advisories_workflow.py'
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mariadb_workflow import Yaml, outputs  # noqa: E402

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "audit.yml"
CHECK, REPORT = "action-advisories", "action-advisories-report"
REPORT_IF = "always() && (github.event_name == 'schedule' || (github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'))"
OURS = '.[] | select(.user.id == 41898282 and .user.type == "Bot") | select(.pull_request == null) | .number'
FIND = (
    'gh api --paginate "repos/$GITHUB_REPOSITORY/issues?labels=action-advisory&state=open&per_page=100" --jq \'%s\'' % OURS
)
LOCK = "gh api --method PUT repos/example/repository/issues/%s/lock --silent"

# Stand-ins: each logs its arguments as one JSON line to FAKE_LOG and answers only the calls the scripts make.
FAKE_PYTHON = """\
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["python"] + args) + "\\n")
if "--report" in args and os.environ.get("FAKE_WRITE", "1") == "1":
    open(args[args.index("--report") + 1], "w").write("## report\\n\\nexit %s\\n" % os.environ["FAKE_STATUS"])
sys.exit(int(os.environ["FAKE_STATUS"]))
"""
# The first line of a text the workflow's own token wrote, read as a run id (the report job's `first`).
FIRST = (
    r'select(.user.id == 41898282 and .user.type == "Bot") | ((.body // "") | split("\n") | .[0] // "") | rtrimstr("\r")'
    r' | capture("^<!-- action-advisory-run: (?<at>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) (?<id>[0-9]+) -->$")'
    r' | "\(.at) \(.id)"'
)
BOT = {"login": "github-actions[bot]", "id": 41898282, "type": "Bot"}

# A stateful stand-in for GitHub's issues, kept in the JSON file FAKE_STATE across calls and runs. Each
# read answers what its --jq filter would print, and only for the exact filter the report job uses
# (FAKE_LOOKUP, FAKE_FIRST): another filter fails (97) rather than pass unseen. Writes change the state.
FAKE_GH = """\
import json, os, re, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["gh"] + args) + "\\n")
path = os.environ["FAKE_STATE"]
with open(path) as f:
    state = json.load(f)
R = "repos/example/repository/"
LOOKUP, FIRST = os.environ["FAKE_LOOKUP"], os.environ["FAKE_FIRST"]
BOT = {"login": "github-actions[bot]", "id": 41898282, "type": "Bot"}
issues = state["issues"]

def save():
    with open(path, "w") as f:
        json.dump(state, f)

def bot(x):
    user = x.get("user") or {}
    return user.get("id") == 41898282 and user.get("type") == "Bot"

def marker(x):  # what FIRST prints for one text, if anything
    line = (x.get("body") or "").split("\\n")[0]
    line = line[:-1] if line.endswith("\\r") else line
    m = re.fullmatch(r"<!-- action-advisory-run: ([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) ([0-9]+) -->", line)
    return "%s %s" % m.groups() if m and bot(x) else None

# FAKE_FAIL names a read that answers like a 502: run, open, closed, body, comments, or comments-page2 (a
# failure after the first page, which here holds one comment, has been printed).
FAIL = os.environ.get("FAKE_FAIL", "")

def failed(what):
    if FAIL == what:
        sys.stderr.write("HTTP 502: Bad Gateway\\n"); sys.exit(1)

def find(number):
    return [i for i in issues if str(i["number"]) == str(number)][0]

from urllib.parse import parse_qs, urlsplit
read =[a for a in args if a != "--paginate"]
if read[:1] == ["api"] and len(read) == 4 and read[2] == "--jq" and not read[1].startswith("-"):
    url = urlsplit(read[1]); where, query, flt = url.path, parse_qs(url.query), read[3]
    if re.fullmatch(re.escape(R) + "actions/runs/[0-9]+", where) and flt == ".run_started_at":
        failed("run"); print(state["runs"][where.rsplit("/", 1)[1]]); sys.exit(0)
    if where == R + "issues" and flt == LOOKUP and query.get("labels") == ["action-advisory"]:
        wanted = query["state"][0]
        failed(wanted)
        by = query.get("sort", ["created"])[0]
        key = (lambda i: -i["number"]) if by == "created" else (lambda i: -i["updated"])  # created: newest first
        for i in sorted(issues, key=key):
            if i["state"] == wanted and bot(i):
                print(i["number"])
        sys.exit(0)
    if re.fullmatch(re.escape(R) + "issues/[0-9]+", where) and flt == FIRST:
        failed("body")
        found = marker(find(where.rsplit("/", 1)[1]))
        if found:
            print(found)
        sys.exit(0)
    if re.fullmatch(re.escape(R) + "issues/[0-9]+/comments", where) and flt == ".[] | " + FIRST:
        failed("comments")
        for n, c in enumerate(find(where.split("/")[-2])["comments"]):
            if n >= 1:
                failed("comments-page2")
            if marker(c):
                print(marker(c))
        sys.exit(0)

def touch(issue):
    state["clock"] += 1
    issue["updated"] = state["clock"]

def value(flag):
    return args[args.index(flag) + 1]

if args[:2] == ["issue", "comment"]:
    issue = find(args[2]); issue["comments"].append({"user": BOT, "body": value("--body")}); touch(issue); save(); sys.exit(0)
if args[:2] == ["issue", "close"]:
    issue = find(args[2]); issue["state"] = "closed"; issue["comments"].append({"user": BOT, "body": value("--comment")})
    touch(issue); save(); sys.exit(0)
if args[:2] == ["issue", "create"]:
    state["next"] = max([state["next"]] + [i["number"] + 1 for i in issues])
    issue = {"number": state["next"], "state": "open", "user": BOT, "body": value("--body"), "comments": [], "locked": False, "updated": 0}
    state["next"] += 1; issues.append(issue); touch(issue); save()
    print("https://github.com/example/repository/issues/%d" % issue["number"]); sys.exit(0)
if args[:2] == ["label", "create"]:
    sys.exit(0)
if args[:3] == ["api", "--method", "PUT"] and re.fullmatch(re.escape(R) + "issues/[0-9]+/lock", args[3]):
    find(args[3].split("/")[-2])["locked"] = True; save(); sys.exit(0)
sys.exit(97)
"""


def issue(number: int, state: str = "open", body: str = "", comments: tuple[dict[str, Any], ...] = (), user: Any = BOT) -> dict[str, Any]:
    return {"number": number, "state": state, "user": user, "body": body, "comments": list(comments), "locked": True, "updated": number}


def started(run: int) -> str:
    """A run's run_started_at: runs start in the order of their ids, a minute apart."""
    return "2026-12-14T%02d:%02d:00Z" % divmod(run, 60)


def mark(run: int, text: str = "x") -> str:
    return "<!-- action-advisory-run: %s %d -->\n%s" % (started(run), run, text)


class Issues:
    """The stand-in's issue store for one test: a temporary JSON file, seeded with `issues`."""

    def __init__(self, *issues: dict[str, Any]) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "state.json"
        runs = {str(n): started(n) for n in range(90, 130)}
        self.path.write_text(json.dumps({"issues": list(issues), "clock": 1000, "next": 7, "runs": runs}), encoding="utf-8")

    def state(self) -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def env(self) -> dict[str, str]:
        return {"FAKE_STATE": str(self.path), "FAKE_LOOKUP": OURS, "FAKE_FIRST": FIRST}

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def report_run(script: str, store: Issues, status: str, run_id: int, report: str = "## report",
               fail: str = "") -> tuple[int, list[list[str]], str]:
    """One report job against the store: (exit code, gh calls, stdout); `fail` names a read that fails."""
    env = {"STATUS": status, "REPORT": report, "SHA": "a" * 40, "RUN_ID": str(run_id),
           "RUN_URL": "https://example/run/%d" % run_id, "FAKE_FAIL": fail, **store.env()}
    code, _, calls, stdout = run_script(script, {"gh": FAKE_GH}, env)
    return code, calls, stdout


WRITES = (["gh", "issue", "comment"], ["gh", "issue", "close"], ["gh", "issue", "create"])


def writes(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[:3] in WRITES or c[:4] == ["gh", "api", "--method", "PUT"]]


def run_script(script: str, shims: dict[str, str], env: dict[str, str]) -> tuple[int, list[tuple[str, str]], list[list[str]], str]:
    """Run a step's script as GitHub's `shell: bash` does; (status, outputs, calls, stdout)."""
    tmp = Path(tempfile.mkdtemp())
    try:
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in shims.items():
            (bin_dir / name).write_text("#!%s\n%s" % (sys.executable, body), encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        (tmp / "s.sh").write_text(script, encoding="utf-8")
        full = {
            "PATH": "%s%s%s" % (bin_dir, os.pathsep, os.environ.get("PATH", "/usr/bin:/bin")),
            "HOME": str(tmp), "LC_ALL": "C", "GH_TOKEN": "not-a-token",
            "GITHUB_REPOSITORY": "example/repository", "GITHUB_OUTPUT": str(tmp / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp / "summary"), "RUNNER_TEMP": str(tmp), "FAKE_LOG": str(tmp / "calls"),
            **env,
        }
        done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(tmp / "s.sh")],
                              cwd=tmp, env=full, capture_output=True, text=True, timeout=60)
        log = (tmp / "calls").read_text(encoding="utf-8").splitlines() if (tmp / "calls").exists() else []
        return done.returncode, outputs(tmp / "output"), [json.loads(line) for line in log], done.stdout + done.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in job["steps"] if "run" in s]


class Shape(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = Yaml(WORKFLOW.read_text(encoding="utf-8")).parse()
        self.jobs = self.workflow["jobs"]

    def test_the_jobs_exist_with_the_checks_triggers(self) -> None:
        self.assertIn(CHECK, self.jobs)
        self.assertIn(REPORT, self.jobs)
        self.assertEqual(set(self.workflow["on"]), {"push", "pull_request", "schedule", "workflow_dispatch"})

    def test_the_check_reads_only(self) -> None:
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs[CHECK]["permissions"], {"contents": "read"})
        self.assertNotIn("if", self.jobs[CHECK])
        checkout = [s for s in self.jobs[CHECK]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]
        self.assertEqual(len(checkout), 1)
        self.assertEqual(checkout[0]["with"], {"fetch-depth": 2, "persist-credentials": False})

    def test_only_the_report_job_writes_issues_and_only_on_the_clock_or_by_hand_on_main(self) -> None:
        for name, job in self.jobs.items():
            if name != REPORT:
                self.assertNotIn("issues", job.get("permissions") or {}, name)
        report = self.jobs[REPORT]
        # actions: read for this run's run_started_at alone
        self.assertEqual(report["permissions"], {"issues": "write", "actions": "read"})
        self.assertEqual(report["if"], REPORT_IF)
        self.assertEqual(report["needs"], CHECK)
        # it runs none of the repository's code: no checkout, no action at all
        self.assertTrue(all("uses" not in s for s in report["steps"]))

    def test_one_issue_writer_at_a_time_queued_not_cancelled(self) -> None:
        self.assertEqual(self.jobs[REPORT]["concurrency"], {"group": "action-advisory-issue", "cancel-in-progress": False})
        self.assertNotIn("concurrency", self.workflow)  # the pip audit and the check itself stay parallel
        # the issue is read in the same script, inside the group, before any write
        script = run_steps(self.jobs[REPORT])[0]["run"]
        first_write = min(script.find(w) for w in ("gh issue close", "gh issue comment", "gh issue create"))
        self.assertLess(script.find("gh api --paginate"), first_write)
        self.assertGreater(script.find("gh api --paginate"), -1)

    def test_no_expression_inside_a_run_script(self) -> None:
        scripts = [s["run"] for job in self.jobs.values() for s in run_steps(job)]
        self.assertGreaterEqual(len(scripts), 4)
        for script in scripts:
            self.assertNotIn("${{", script)

    def test_the_outputs_carry_the_check_steps_status_and_report(self) -> None:
        self.assertEqual(self.jobs[CHECK]["outputs"], {"status": "${{ steps.check.outputs.status }}", "report": "${{ steps.check.outputs.report }}"})
        env = run_steps(self.jobs[REPORT])[0]["env"]
        self.assertEqual(env["STATUS"], "${{ needs.action-advisories.outputs.status }}")
        self.assertEqual(env["REPORT"], "${{ needs.action-advisories.outputs.report }}")


def check_step() -> dict[str, Any]:
    job = Yaml(WORKFLOW.read_text(encoding="utf-8")).parse()["jobs"][CHECK]
    return [s for s in job["steps"] if s.get("id") == "check"][0]


def report_script() -> str:
    steps = run_steps(Yaml(WORKFLOW.read_text(encoding="utf-8")).parse()["jobs"][REPORT])
    assert len(steps) == 1, "the report job has %d run steps" % len(steps)
    return steps[0]["run"]


# The events a run can have, with the value REPORTS takes: the report job's condition.
EVENTS = {
    "pull_request": "false", "push": "false", "schedule": "true",
    "dispatch on main": "true", "dispatch elsewhere": "false",
}


def run_check(script: str, event: str, status: int, write: bool = True) -> tuple[int, dict[str, str], list[list[str]], str]:
    name = "workflow_dispatch" if event.startswith("dispatch") else event
    env = {"EVENT": name, "REPORTS": EVENTS[event], "FAKE_STATUS": str(status), "FAKE_WRITE": "1" if write else "0"}
    code, out, calls, stdout = run_script(script, {"python": FAKE_PYTHON}, env)
    return code, dict(out), calls, stdout


class PullRequestMapping(unittest.TestCase):
    def setUp(self) -> None:
        step = check_step()
        self.assertEqual(step["env"]["EVENT"], "${{ github.event_name }}")
        self.script = step["run"]

    def run_check(self, event: str, status: int, write: bool = True) -> tuple[int, dict[str, str], list[list[str]], str]:
        return run_check(self.script, event, status, write)

    def test_reports_is_the_report_jobs_condition(self) -> None:
        prefix = "always() && "
        condition = REPORT_IF[len(prefix):]
        self.assertTrue(REPORT_IF.startswith(prefix) and condition.startswith("(") and condition.endswith(")"))
        self.assertEqual(check_step()["env"]["REPORTS"], "${{ %s }}" % condition[1:-1])

    def test_the_exit_codes_per_event(self) -> None:
        expected = {
            ("pull_request", 0): 0, ("pull_request", 1): 1, ("pull_request", 2): 0, ("pull_request", 3): 0, ("pull_request", 5): 1,
        }
        for event in ("push", "dispatch elsewhere"):
            expected.update({(event, 0): 0, (event, 1): 1, (event, 2): 1, (event, 3): 1})
        # a run that reports ends green here, so its outputs reach the report job, which fails the run
        for event in ("schedule", "dispatch on main"):
            expected.update({(event, 0): 0, (event, 1): 0, (event, 2): 0, (event, 3): 0})
        for (event, status), want in expected.items():
            with self.subTest(event=event, status=status):
                code, out, calls, stdout = self.run_check(event, status)
                self.assertEqual(code != 0, want != 0)
                self.assertEqual(out["status"], str(status))
                self.assertEqual(out["report"], "## report\n\nexit %d" % status)
                self.assertEqual(len(calls), 1)
                pr_args = ["python", "tools/action_advisories.py", "--changed-from", "HEAD^1", "--report"]
                daily_args = ["python", "tools/action_advisories.py", "--report"]
                self.assertEqual(calls[0][:-1], pr_args if event == "pull_request" else daily_args)
                if event == "pull_request" and status in (2, 3):
                    self.assertIn("::warning::", stdout)

    def test_a_missing_report_still_gives_both_outputs(self) -> None:
        for event, want in (("push", 1), ("schedule", 0)):
            with self.subTest(event=event):
                code, out, _, _ = self.run_check(event, 2, write=False)
                self.assertEqual(code, want)
                self.assertEqual(out, {"status": "2", "report": "The check wrote no report (exit 2)."})


def run_daily(event: str, status: int, check: str, report: str) -> tuple[bool, list[list[str]]]:
    """The two jobs of a reporting run as GitHub runs them: (the run is red, the report job's gh calls).

    GitHub passes a job's outputs on only when the job succeeded: a failed check job's are empty."""
    check_code, out, _, _ = run_check(check, event, status)
    if check_code != 0:
        out = {}
    store = Issues()
    try:
        report_code, calls, _ = report_run(report, store, out.get("status", ""), 100, out.get("report", ""))
    finally:
        store.close()
    return check_code != 0 or report_code != 0, calls


class ReportingRun(unittest.TestCase):
    def test_a_red_daily_run_puts_the_report_in_the_issue_and_stays_red(self) -> None:
        check, report = check_step()["run"], report_script()
        for event in ("schedule", "dispatch on main"):
            for status, words in ((1, "has findings"), (2, "could not run, so the pins are not known to be clean"), (3, "has findings")):
                with self.subTest(event=event, status=status):
                    red, calls = run_daily(event, status, check, report)
                    self.assertTrue(red)
                    created = [c for c in calls if c[:3] == ["gh", "issue", "create"]]
                    self.assertEqual(len(created), 1, calls)
                    body = created[0][created[0].index("--body") + 1]
                    self.assertIn(words, body)
                    self.assertIn("## report\n\nexit %d" % status, body)
            with self.subTest(event=event, status=0):
                red, calls = run_daily(event, 0, check, report)
                self.assertFalse(red)
                self.assertEqual(writes(calls), [])  # reads only: no issue open, nothing to close

    def test_the_model_drops_a_failed_jobs_outputs(self) -> None:
        # counter-check of run_daily: a check step that fails on findings loses the report
        check = check_step()["run"].replace('if [ "$status" != 0 ] && [ "$REPORTS" = true ]; then', "if false; then", 1)
        self.assertNotEqual(check, check_step()["run"])
        red, calls = run_daily("schedule", 1, check, report_script())
        self.assertTrue(red)
        body = [c for c in calls if c[:3] == ["gh", "issue", "create"]][0][-1]
        self.assertIn("ended without a result", body)
        self.assertNotIn("## report", body)


class IssueReport(unittest.TestCase):
    def setUp(self) -> None:
        self.script = report_script()

    def run_report(self, status: str, open_issue: str, script: str | None = None) -> tuple[int, list[list[str]]]:
        """One run (id 110) against an open issue 5 written by run 100, or none when open_issue is empty."""
        store = Issues(*([issue(5, body=mark(100))] if open_issue else []))
        try:
            code, calls, _ = report_run(script or self.script, store, status, 110)
            return code, calls
        finally:
            store.close()

    def test_the_issue_is_found_over_rest_by_the_bots_id_and_type(self) -> None:
        self.assertEqual(self.script.count(FIND), 1)
        self.assertNotIn("gh issue list", self.script)
        self.assertNotIn("gh issue view", self.script)

    def test_the_filter_keeps_only_the_bots_issues(self) -> None:
        jq = shutil.which("jq")
        if not jq:
            self.skipTest("jq is not installed (GitHub's hosted runners have it)")
        bot = {"login": "github-actions[bot]", "id": 41898282, "type": "Bot"}
        page = [
            {"number": 1, "user": {"login": "someone", "id": 7, "type": "User"}},
            {"number": 2, "user": {"login": "github-actions", "id": 123, "type": "User"}},
            {"number": 3, "user": {"login": "github-actions[bot]", "id": 99, "type": "Bot"}},
            {"number": 4, "user": bot, "pull_request": {"url": "x"}},
            {"number": 5, "user": None},
            {"number": 6, "user": bot},
            {"number": 8, "user": bot},
        ]
        done = subprocess.run([jq, "-r", OURS], input=json.dumps(page), capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.split(), ["6", "8"])

    def test_red_writes_and_locks_every_time_and_says_why(self) -> None:
        for status, words in (("1", "has findings"), ("2", "could not run"), ("", "ended without a result")):
            for open_issue, num, write in (("", "7", ["gh", "issue", "create"]), ("5", "5", ["gh", "issue", "comment", "5"])):
                with self.subTest(status=status, open_issue=open_issue):
                    code, calls = self.run_report(status, open_issue)
                    self.assertEqual(code, 1, calls)  # written, locked, and the run red
                    writes = [i for i, c in enumerate(calls) if c[: len(write)] == write]
                    locks = [i for i, c in enumerate(calls) if " ".join(c) == LOCK % num]
                    self.assertEqual(len(writes), 1, calls)
                    self.assertEqual(len(locks), 1, calls)
                    self.assertLess(writes[0], locks[0])
                    body = calls[writes[0]][calls[writes[0]].index("--body") + 1]
                    self.assertIn(words, body)
                    self.assertIn("a" * 40, body)
                    self.assertEqual("## report" in body, status != "")
                    self.assertTrue(body.startswith(mark(110, "")), body)  # the run's marker, first line

    def test_green_closes_with_a_comment_and_locks_and_writes_nothing_without_an_issue(self) -> None:
        code, calls = self.run_report("0", "5")
        self.assertEqual(code, 0)
        done = writes(calls)
        self.assertEqual([c[:3] for c in done], [["gh", "issue", "close"], ["gh", "api", "--method"]])
        self.assertTrue(done[0][done[0].index("--comment") + 1].startswith(mark(110, "")))
        self.assertEqual(" ".join(done[1]), LOCK % "5")
        code, calls = self.run_report("0", "")
        self.assertEqual((code, writes(calls)), (0, []))

    def test_the_lock_check_is_red_without_the_lock(self) -> None:
        line = 'gh api --method PUT "repos/$GITHUB_REPOSITORY/issues/$num/lock" --silent\n'
        self.assertEqual(self.script.count(line), 3)
        unlocked = self.script.replace(line, ":\n")
        _, calls = self.run_report("1", "5", unlocked)
        self.assertFalse(any(" ".join(c) == LOCK % "5" for c in calls))
        _, calls = self.run_report("0", "5", unlocked)
        self.assertFalse(any(" ".join(c) == LOCK % "5" for c in calls))


class StaleRuns(unittest.TestCase):
    """Report jobs queue in the order their checks finish, so an older run can report after a newer one.
    The script and the stand-in's store run whole sequences; the store answers each read as the report
    job's jq filter would, and only for that exact filter."""

    def setUp(self) -> None:
        self.script = report_script()
        self.store = Issues()

    def tearDown(self) -> None:
        self.store.close()

    def run_id(self, run: int, status: str) -> tuple[int, list[list[str]]]:
        code, calls, _ = report_run(self.script, self.store, status, run)
        return code, calls

    def issues(self) -> list[dict[str, Any]]:
        return self.store.state()["issues"]

    def test_an_older_green_does_not_close_a_newer_red(self) -> None:
        # the reproduction: run 102 red opens issue 7, then run 101 green reports
        self.assertEqual(self.run_id(102, "1")[0], 1)
        self.assertEqual([(i["number"], i["state"]) for i in self.issues()], [(7, "open")])
        code, calls = self.run_id(101, "0")
        self.assertEqual(code, 0)  # the run keeps its own result
        self.assertEqual([(i["number"], i["state"]) for i in self.issues()], [(7, "open")])
        self.assertFalse(any(c[:3] == ["gh", "issue", "close"] for c in calls))
        note = self.issues()[0]["comments"][-1]["body"]
        self.assertTrue(note.startswith(mark(101, "Superseded: run 101")), note)
        self.assertIn("after run 102 (started %s)" % started(102), note)
        self.assertEqual(" ".join(writes(calls)[-1]), LOCK % 7)

    def test_an_older_red_does_not_reopen_or_recreate_after_a_newer_green_closed(self) -> None:
        # the mirror: issue 7 open from run 100, run 102 green closes it, then run 101 red reports
        self.store.path.write_text(json.dumps({**self.store.state(), "issues": [issue(7, body=mark(100))]}), encoding="utf-8")
        self.assertEqual(self.run_id(102, "0")[0], 0)
        self.assertEqual(self.issues()[0]["state"], "closed")
        code, calls = self.run_id(101, "1")
        self.assertEqual(code, 1)  # its own red, still
        self.assertEqual([(i["number"], i["state"]) for i in self.issues()], [(7, "closed")])
        self.assertFalse(any(c[:3] == ["gh", "issue", "create"] for c in calls))
        self.assertTrue(self.issues()[0]["comments"][-1]["body"].startswith(mark(101, "Superseded:")))
        self.assertEqual(" ".join(writes(calls)[-1]), LOCK % 7)

    def test_an_older_red_does_not_report_on_an_issue_a_newer_run_wrote(self) -> None:
        self.assertEqual(self.run_id(103, "2")[0], 1)
        self.assertEqual(self.run_id(101, "1")[0], 1)
        comments = self.issues()[0]["comments"]
        self.assertEqual(len(comments), 1)
        self.assertNotIn("## report", comments[0]["body"])
        self.assertIn("Superseded", comments[0]["body"])

    def test_newer_results_write_as_before(self) -> None:
        self.assertEqual(self.run_id(101, "1")[0], 1)  # opens 7
        self.assertEqual(self.run_id(102, "1")[0], 1)  # comments
        self.assertEqual(self.run_id(103, "0")[0], 0)  # closes
        self.assertEqual(self.run_id(104, "1")[0], 1)  # a new issue: 7 holds 103's close only by itself
        states = [(i["number"], i["state"]) for i in self.issues()]
        self.assertEqual(states, [(7, "closed"), (8, "open")])
        first, second = self.issues()
        self.assertTrue(first["body"].startswith(mark(101, "The advisory check")))
        self.assertEqual([c["body"].split("\n")[0] for c in first["comments"]], [mark(102, "").rstrip("\n"), mark(103, "").rstrip("\n")])
        self.assertTrue(second["body"].startswith(mark(104, "The advisory check")))
        self.assertTrue(all("Superseded" not in c["body"] for c in first["comments"]))

    def test_markers_of_others_count_for_nothing(self) -> None:
        # issue 7 by run 100; a person, a user whose login reads as the bot's and another bot each write a
        # marker of a far newer run, and a bot comment carries one below its first line only
        fakes = [
            {"user": {"login": "someone", "id": 7, "type": "User"}, "body": mark(129)},
            {"user": {"login": "github-actions", "id": 123, "type": "User"}, "body": mark(129)},
            {"user": {"login": "github-actions[bot]", "id": 99, "type": "Bot"}, "body": mark(129)},
            {"user": None, "body": mark(129)},
            {"user": BOT, "body": "text first\n" + mark(129)},
        ]
        self.store.path.write_text(json.dumps({**self.store.state(), "issues": [issue(7, body=mark(100), comments=tuple(fakes))]}), encoding="utf-8")
        self.assertEqual(self.run_id(101, "0")[0], 0)
        self.assertEqual(self.issues()[0]["state"], "closed")
        self.assertTrue(self.issues()[0]["comments"][-1]["body"].startswith(mark(101, "Clean again")))
        # and a red run 102 after it: the fakes' run 129 does not stop it either
        self.assertEqual(self.run_id(102, "1")[0], 1)
        self.assertEqual([(i["number"], i["state"]) for i in self.issues()], [(7, "closed"), (8, "open")])
        self.assertTrue(self.issues()[1]["body"].startswith(mark(102, "The advisory check")))

    def seed(self, *issues: dict[str, Any]) -> None:
        self.store.path.write_text(json.dumps({**self.store.state(), "issues": list(issues)}), encoding="utf-8")

    def assert_nothing_written(self, run: int, status: str, fail: str, read: str) -> None:
        before = self.store.state()["issues"]
        code, calls, stdout = report_run(self.script, self.store, status, run, fail=fail)
        self.assertNotEqual(code, 0, stdout)
        self.assertEqual(writes(calls), [])
        self.assertEqual(self.store.state()["issues"], before)
        self.assertIn("::error::the advisory report wrote nothing: %s failed" % read, stdout)

    def test_a_failed_read_writes_nothing_on_the_open_issue_path(self) -> None:
        # issue 7, red from run 102, with two comments; the older green run 101 must not close it on a 502
        comments = (dict(user=BOT, body=mark(102, "red")), dict(user=BOT, body=mark(102, "red again")))
        for fail, read in (("run", "reading this run's run_started_at"), ("open", "reading the open action-advisory issues"),
                           ("body", "reading issue 7"), ("comments", "reading the comments of issue 7"),
                           ("comments-page2", "reading the comments of issue 7")):
            with self.subTest(fail=fail):
                self.seed(issue(7, body=mark(102), comments=comments))
                self.assert_nothing_written(101, "0", fail, read)

    def test_a_failed_read_writes_nothing_on_the_closed_issue_path(self) -> None:
        # issue 7 closed by the green run 102; the older red run 101 must neither note nor open on a 502
        comments = (dict(user=BOT, body=mark(100, "red")), dict(user=BOT, body=mark(102, "Clean again")))
        for fail, read in (("closed", "reading the closed action-advisory issues"), ("body", "reading issue 7"),
                           ("comments", "reading the comments of issue 7"), ("comments-page2", "reading the comments of issue 7")):
            with self.subTest(fail=fail):
                self.seed(issue(7, state="closed", body=mark(100), comments=comments))
                self.assert_nothing_written(101, "1", fail, read)

    def test_a_crlf_marker_counts_and_a_loose_one_does_not(self) -> None:
        # a web edit of the bot's text sends CRLF: the marker still holds
        self.seed(issue(7, body=mark(102).replace("\n", "\r\n")))
        code, _, out = report_run(self.script, self.store, "0", 101)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.issues()[0]["state"], "open")
        # a marker whose time is not a strict UTC time counts for nothing, nor does an empty bot text
        loose = "<!-- action-advisory-run: 2999 129 -->\nx"
        self.seed(issue(7, body=mark(100), comments=(dict(user=BOT, body=loose), dict(user=BOT, body=""), dict(user=BOT, body=None))))
        self.assertEqual(self.run_id(101, "0")[0], 0)
        self.assertEqual(self.issues()[0]["state"], "closed")

    def test_the_marker_filter_reads_only_the_bots_first_line(self) -> None:
        jq = shutil.which("jq")
        if not jq:
            self.skipTest("jq is not installed (GitHub's hosted runners have it)")
        comments = [
            {"user": BOT, "body": mark(101, "report")},
            {"user": {"login": "someone", "id": 7, "type": "User"}, "body": mark(129)},
            {"user": {"login": "github-actions[bot]", "id": 99, "type": "Bot"}, "body": mark(129)},
            {"user": None, "body": mark(129)},
            {"user": BOT, "body": "text first\n" + mark(129)},
            {"user": BOT, "body": None},  # jq: "" | split("\n") is [], so .[0] is null: capture must not see it
            {"user": BOT, "body": ""},
            {"user": BOT, "body": "<!-- action-advisory-run: 2999 129 -->"},  # not a strict UTC time
            {"user": BOT, "body": mark(102) + "\n" + mark(129)},
            {"user": BOT, "body": mark(103, "web edit").replace("\n", "\r\n")},  # CRLF from a web edit
        ]
        done = subprocess.run([jq, "-r", ".[] | " + FIRST], input=json.dumps(comments), capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.splitlines(), ["%s 101" % started(101), "%s 102" % started(102), "%s 103" % started(103)])
        # the issue lookup and an empty page
        for flt in (FIRST, ".[] | " + FIRST):
            empty = subprocess.run([jq, "-r", flt], input="[]" if flt.startswith(".[]") else json.dumps({"user": BOT, "body": None}),
                                   capture_output=True, text=True, check=True)
            self.assertEqual(empty.stdout, "")

    def test_the_script_reads_markers_with_that_filter(self) -> None:
        # the stand-in answers only this exact filter; this pins the script to it without jq
        self.assertEqual(self.script.count("first='%s'" % FIRST), 1)
        self.assertEqual(self.script.count('--jq "$first"'), 1)
        self.assertEqual(self.script.count('--jq ".[] | $first"'), 1)


if __name__ == "__main__":
    unittest.main()
