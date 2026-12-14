"""audit.yml's advisory check of the pinned actions: who may write, when, and what a pull request fails on.

- `action-advisories` reads only (`contents: read`), runs tools/action_advisories.py, and hands its exit
  code and report to the next job as outputs. Its script is run against a stand-in for python: a pull
  request fails on exit 1 alone and warns on 2 and 3, every other run fails on anything but 0.
- `action-advisories-report` alone holds `issues: write`, runs only on the clock or a start by hand on
  main, finds the open issue through the REST API by the author's id and type (github-actions[bot],
  user 41898282 of type Bot), and locks the issue on every write. Its script is run against a stand-in
  for gh.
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
FAKE_GH = """\
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(["gh"] + args) + "\\n")
if args[:2] == ["api", "--paginate"] and args[2].startswith("repos/example/repository/issues?"):
    print(os.environ.get("FAKE_OPEN", "")); sys.exit(0)
if args[:2] == ["issue", "create"]:
    print("https://github.com/example/repository/issues/7"); sys.exit(0)
if args[:2] in (["issue", "comment"], ["issue", "close"], ["label", "create"]) or args[:3] == ["api", "--method", "PUT"]:
    sys.exit(0)
sys.exit(97)
"""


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
        return done.returncode, outputs(tmp / "output"), [json.loads(line) for line in log], done.stdout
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
        self.assertEqual(report["permissions"], {"issues": "write"})
        self.assertEqual(report["if"], REPORT_IF)
        self.assertEqual(report["needs"], CHECK)
        # it runs none of the repository's code: no checkout, no action at all
        self.assertTrue(all("uses" not in s for s in report["steps"]))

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


class PullRequestMapping(unittest.TestCase):
    def setUp(self) -> None:
        job = Yaml(WORKFLOW.read_text(encoding="utf-8")).parse()["jobs"][CHECK]
        step = [s for s in job["steps"] if s.get("id") == "check"][0]
        self.assertEqual(step["env"]["EVENT"], "${{ github.event_name }}")
        self.script = step["run"]

    def run_check(self, event: str, status: int, write: bool = True) -> tuple[int, dict[str, str], list[list[str]], str]:
        code, out, calls, stdout = run_script(self.script, {"python": FAKE_PYTHON},
                                              {"EVENT": event, "FAKE_STATUS": str(status), "FAKE_WRITE": "1" if write else "0"})
        return code, dict(out), calls, stdout

    def test_the_exit_codes_per_event(self) -> None:
        expected = {
            ("pull_request", 0): 0, ("pull_request", 1): 1, ("pull_request", 2): 0, ("pull_request", 3): 0, ("pull_request", 5): 1,
        }
        for event in ("push", "schedule", "workflow_dispatch"):
            expected.update({(event, 0): 0, (event, 1): 1, (event, 2): 1, (event, 3): 1})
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
        code, out, _, _ = self.run_check("schedule", 2, write=False)
        self.assertEqual(code, 1)
        self.assertEqual(out, {"status": "2", "report": "The check wrote no report (exit 2)."})


class IssueReport(unittest.TestCase):
    def setUp(self) -> None:
        job = Yaml(WORKFLOW.read_text(encoding="utf-8")).parse()["jobs"][REPORT]
        steps = run_steps(job)
        self.assertEqual(len(steps), 1)
        self.script = steps[0]["run"]

    def run_report(self, status: str, open_issue: str, script: str | None = None) -> tuple[int, list[list[str]]]:
        env = {"STATUS": status, "REPORT": "## report", "SHA": "a" * 40, "RUN_URL": "https://example/run", "FAKE_OPEN": open_issue}
        code, _, calls, _ = run_script(script or self.script, {"gh": FAKE_GH}, env)
        return code, calls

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
            for open_issue, num, write in (("", "7", ["gh", "issue", "create"]), ("5\n9", "5", ["gh", "issue", "comment", "5"])):
                with self.subTest(status=status, open_issue=open_issue):
                    code, calls = self.run_report(status, open_issue)
                    self.assertEqual(code, 0, calls)
                    writes = [i for i, c in enumerate(calls) if c[: len(write)] == write]
                    locks = [i for i, c in enumerate(calls) if " ".join(c) == LOCK % num]
                    self.assertEqual(len(writes), 1, calls)
                    self.assertEqual(len(locks), 1, calls)
                    self.assertLess(writes[0], locks[0])
                    body = calls[writes[0]][calls[writes[0]].index("--body") + 1]
                    self.assertIn(words, body)
                    self.assertIn("a" * 40, body)
                    self.assertEqual("## report" in body, status != "")

    def test_green_closes_with_a_comment_and_locks_and_writes_nothing_without_an_issue(self) -> None:
        code, calls = self.run_report("0", "5")
        self.assertEqual(code, 0)
        self.assertEqual([c[:3] for c in calls[1:]], [["gh", "issue", "close"], ["gh", "api", "--method"]])
        self.assertIn("--comment", calls[1])
        self.assertEqual(" ".join(calls[2]), LOCK % "5")
        code, calls = self.run_report("0", "")
        self.assertEqual((code, len(calls)), (0, 1))

    def test_the_lock_check_is_red_without_the_lock(self) -> None:
        line = 'gh api --method PUT "repos/$GITHUB_REPOSITORY/issues/$num/lock" --silent\n'
        self.assertEqual(self.script.count(line), 2)
        unlocked = self.script.replace(line, ":\n")
        _, calls = self.run_report("1", "5", unlocked)
        self.assertFalse(any(" ".join(c) == LOCK % "5" for c in calls))
        _, calls = self.run_report("0", "5", unlocked)
        self.assertFalse(any(" ".join(c) == LOCK % "5" for c in calls))


if __name__ == "__main__":
    unittest.main()
