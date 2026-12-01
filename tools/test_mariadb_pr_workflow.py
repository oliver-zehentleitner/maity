"""The MariaDB run on a pull request: hosted, uncached, path-filtered, and the same suites as on main.

.github/workflows/hub-mariadb-pr.yml runs hub-mariadb.yml's two suites on a pull request that changes
the migrations, the code that takes locks or the race tests (context/process.md, the entry on this run).
A pull request's code is not a commit of main, so the run must stay off the machines HUB_RUNNER_LABEL
names (they take only what runs on main) and must not write to a cache main's runs read; and it must
start for exactly the paths the entry names. This test holds:

- the trigger: `pull_request` with `paths` only, no other event;
- the path list: equal to what the rules below find in the tree today, so a new file that takes a
  lock, or a new race test, fails here until it is listed, and a listed file that no longer
  qualifies fails too;
- every job: `runs-on` a literal `ubuntu-*` label, no `self-hosted` and no repository variable in
  any value, no cache (no actions/cache step, no `cache` input), the default checkout (the pull
  request's merge commit) without credentials and without another ref or repository;
- the jobs mirror hub-mariadb.yml: the same two jobs, each equal to main's as a whole (the ordered
  steps in full, services, variables, defaults, timeout, conditions) but for the differences
  HERE_ONLY, MAIN_ONLY and MAIN_CHECKOUT_ONLY name, and the same top-level defaults and env.

hub-mariadb.yml's own rule (its checkouts are commits of main) is tools/test_mariadb_workflow.py's;
this workflow is a file of its own and leaves that one untouched. The rules for the path list:

- locks: every .py file under hub/src/maity_hub/ (the migrations aside, listed as a whole) that
  calls `.with_for_update(` or `xact_lock(`;
- race tests: hub/tests/concurrency.py, every hub/tests/test_*.py that imports it, and every one
  whose name holds race, concurren, lock or deadlock;
- FIXED below, one reason each.

Standard library only, PyYAML optional:
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import copy
import re
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mariadb_workflow import Yaml  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "hub-mariadb-pr.yml"
MAIN_WORKFLOW = ROOT / ".github" / "workflows" / "hub-mariadb.yml"
SUITES = ("hub-mariadb", "hub-mariadb-11-8")

# The entries no rule finds, each with its reason.
FIXED = {
    "hub/src/maity_hub/migrations/**": "the migrations: MariaDB refused a migration that PostgreSQL took (2026-10-29, #2010)",
    "hub/src/maity_hub/tables.py": "the schema the migrations build, and the lock tables (account_lock, public_page_lock)",
    "hub/tests/test_migrations.py": "a fresh install through head and back, on 11.4 and 11.8",
    "hub/tests/test_schema.py": "the migrated schema against tables.py, on 11.4 and 11.8",
    "hub/tests/test_reserved_words.py": "the names MariaDB reserves (vector since 11.7), on 11.4 and 11.8",
    "hub/tests/test_retrying.py": "the deadlock retry (1213, 1305 behind 1213), InnoDB's answer to a lock cycle",
    ".github/workflows/hub-mariadb-pr.yml": "this run itself",
    ".github/workflows/hub-mariadb.yml": "the suites it mirrors: a change there must be followed here",
}

SRC = "hub/src/maity_hub"
LOCK_CALL = re.compile(r"\.with_for_update\(|\bxact_lock\(")
RACE_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+tests\.concurrency[ \t]+import\b|from[ \t]+tests[ \t]+import[ \t][^\n]*\bconcurrency\b|import[ \t]+tests\.concurrency\b)",
    re.M,
)
RACE_NAME = re.compile(r"^test_[A-Za-z0-9_]*(?:race|concurren|lock|deadlock)[A-Za-z0-9_]*\.py$")
HOSTED = re.compile(r"ubuntu-[0-9a-z.]+")


def lock_files(root: Path) -> set[str]:
    """Every hub source file outside the migrations that takes a row or advisory lock."""
    found = set()
    for path in sorted((root / SRC).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(SRC + "/migrations/"):
            continue
        if LOCK_CALL.search(path.read_text(encoding="utf-8")):
            found.add(rel)
    return found


def race_files(root: Path) -> set[str]:
    """The race helper, every test file that imports it, and those named for a race or a lock."""
    found = {"hub/tests/concurrency.py"}
    for path in sorted((root / "hub" / "tests").glob("test_*.py")):
        if RACE_NAME.match(path.name) or RACE_IMPORT.search(path.read_text(encoding="utf-8")):
            found.add(path.relative_to(root).as_posix())
    return found


def expected_paths(root: Path) -> set[str]:
    return set(FIXED) | lock_files(root) | race_files(root)


def strings(node: Any) -> list[str]:
    """Every string value (and key) in a parsed workflow."""
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in [str(k)] + strings(v)]
    if isinstance(node, list):
        return [s for v in node for s in strings(v)]
    return [node] if isinstance(node, str) else []


def trigger_problems(workflow: dict[str, Any], want: set[str]) -> list[str]:
    on = workflow.get("on")
    if not isinstance(on, dict) or list(on) != ["pull_request"]:
        return ["on: %r, not pull_request alone" % (list(on) if isinstance(on, dict) else on)]
    pr = on["pull_request"]
    if not isinstance(pr, dict) or list(pr) != ["paths"] or not isinstance(pr["paths"], list):
        return ["pull_request: %r, not a paths list alone" % pr]
    paths = pr["paths"]
    problems = []
    if len(paths) != len(set(paths)):
        problems.append("paths: a duplicate entry")
    for path in sorted(want - set(paths)):
        problems.append("paths: %s is missing" % path)
    for path in sorted(set(paths) - want):
        problems.append("paths: %s is listed but no rule or FIXED entry names it" % path)
    return problems


def runner_problems(workflow: dict[str, Any]) -> list[str]:
    problems = []
    for value in strings(workflow):
        if "self-hosted" in value or "vars." in value or "HUB_RUNNER" in value:
            problems.append("a value names a self-hosted runner or a repository variable: %r" % value)
    if workflow.get("permissions") != {"contents": "read"}:
        problems.append("permissions: %r, not contents: read" % workflow.get("permissions"))
    jobs = workflow.get("jobs") or {}
    for name, job in jobs.items():
        runs_on = job.get("runs-on")
        if not isinstance(runs_on, str) or not HOSTED.fullmatch(runs_on):
            problems.append("%s: runs-on %r, not a literal ubuntu-* label" % (name, runs_on))
        if "permissions" in job:
            problems.append("%s: permissions of its own" % name)
        if "uses" in job:
            problems.append("%s: a reusable workflow, which this test cannot see into" % name)
        for n, step in enumerate(job.get("steps") or []):
            uses = str(step.get("uses", "")).strip().lower()
            opts = step.get("with") or {}
            if uses.startswith("actions/cache"):
                problems.append("%s step %d: a cache" % (name, n))
            if any(str(k).startswith("cache") for k in opts):
                problems.append("%s step %d: a cache input %r" % (name, n, sorted(opts)))
            if uses.startswith("actions/checkout"):
                if set(opts) - {"persist-credentials"} or opts.get("persist-credentials") is not False:
                    problems.append("%s step %d: checkout %r, not the default ref without credentials" % (name, n, opts))
    return problems


# The only places a suite job here may differ from hub-mariadb.yml's job of the same name. Everything else is
# compared whole: the ordered steps (each step mapping in full: name, uses, with, run, if, env, shell,
# working-directory, ...), services, env, defaults, timeout, strategy, container, any condition; and the
# workflow's top-level defaults and env.
# - runs-on: a hosted label here, main's runner expression there; runner_problems holds this side.
HERE_ONLY = ("runs-on",)
# - needs, if: main's jobs wait for its decide job (run only when something changed since the last green run).
#   There is no decide job here: the path filter is the decision. Main's values are pinned, so a change there is
#   looked at again; here the keys must be absent, so a condition of its own that skips the suite is red.
MAIN_ONLY = {"needs": "decide", "if": "needs.decide.outputs.run == 'true'"}
# - the checkout's ref: main checks out the commit decide names; here the default ref, the pull request's merge
#   commit (runner_problems allows no ref and no input but persist-credentials: false here).
MAIN_CHECKOUT_ONLY = {"ref": "${{ needs.decide.outputs.sha }}"}


def without_intended(job: dict[str, Any], main_side: bool) -> tuple[dict[str, Any], list[str]]:
    """The job with the intended differences taken out, and what on main's side no longer matches them."""
    job = copy.deepcopy(job)
    problems = []
    for key in HERE_ONLY:
        job.pop(key, None)
    if not main_side:
        return job, problems
    for key, want in MAIN_ONLY.items():
        if job.get(key) != want:
            problems.append("hub-mariadb.yml's %s is %r, not %r: check whether this run must follow" % (key, job.get(key), want))
        job.pop(key, None)
    for step in job.get("steps") or []:
        if isinstance(step, dict) and str(step.get("uses", "")).startswith("actions/checkout"):
            opts = step.get("with") or {}
            for key, want in MAIN_CHECKOUT_ONLY.items():
                if opts.get(key) != want:
                    problems.append("hub-mariadb.yml's checkout %s is %r, not %r" % (key, opts.get(key), want))
                opts.pop(key, None)
    return job, problems


def mirror_problems(workflow: dict[str, Any], main: dict[str, Any]) -> list[str]:
    jobs = workflow.get("jobs") or {}
    problems = []
    for key in ("defaults", "env"):
        if workflow.get(key) != main.get(key):
            problems.append("top-level %s %r differs from hub-mariadb.yml's %r" % (key, workflow.get(key), main.get(key)))
    if sorted(jobs) != sorted(SUITES):
        problems.append("jobs %r, not %r" % (sorted(jobs), sorted(SUITES)))
    for name in SUITES:
        ours, theirs = jobs.get(name), main["jobs"].get(name)
        if not isinstance(ours, dict) or not isinstance(theirs, dict):
            problems.append("%s: missing here or in hub-mariadb.yml" % name)
            continue
        ours, _ = without_intended(ours, main_side=False)
        theirs, drift = without_intended(theirs, main_side=True)
        problems += ["%s: %s" % (name, p) for p in drift]
        for key in sorted(set(ours) | set(theirs), key=str):
            if key == "steps" or ours.get(key) == theirs.get(key):
                continue
            problems.append("%s: %s %r differs from hub-mariadb.yml's %r" % (name, key, ours.get(key), theirs.get(key)))
        mine, main_steps = ours.get("steps") or [], theirs.get("steps") or []
        if len(mine) != len(main_steps):
            problems.append("%s: %d steps, hub-mariadb.yml has %d" % (name, len(mine), len(main_steps)))
        for n, (a, b) in enumerate(zip(mine, main_steps)):
            if a != b:
                problems.append("%s step %d: %r differs from hub-mariadb.yml's %r" % (name, n, a, b))
    return problems


def all_problems(workflow: dict[str, Any], main: dict[str, Any], want: set[str]) -> list[str]:
    return trigger_problems(workflow, want) + runner_problems(workflow) + mirror_problems(workflow, main)


class MariadbOnPullRequests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.workflow = Yaml(self.text).parse()
        self.main = Yaml(MAIN_WORKFLOW.read_text(encoding="utf-8")).parse()
        self.want = expected_paths(ROOT)

    def test_the_workflow_keeps_every_rule(self) -> None:
        self.assertEqual(all_problems(self.workflow, self.main, self.want), [])

    def test_the_fixed_entries_exist(self) -> None:
        for path in FIXED:
            with self.subTest(path=path):
                probe = path[: -len("/**")] if path.endswith("/**") else path
                self.assertTrue((ROOT / probe).exists(), path)

    def test_the_rules_find_the_known_files(self) -> None:
        # one file each way, so a rule that stopped matching is seen
        self.assertIn("hub/src/maity_hub/events.py", lock_files(ROOT))  # lock_project
        self.assertIn("hub/src/maity_hub/db.py", lock_files(ROOT))  # xact_lock
        races = race_files(ROOT)
        self.assertIn("hub/tests/test_placement_races.py", races)  # imports the helper at the top
        self.assertIn("hub/tests/test_runner_revoke.py", races)  # imports it inside a test
        self.assertIn("hub/tests/test_address_lock.py", races)  # by its name
        self.assertNotIn("hub/tests/test_app.py", races)

    def test_the_patterns_on_stand_in_sources(self) -> None:
        for source, want in (
            ("q = select(t).with_for_update()\n", True),
            ("q = select(t).with_for_update(read=True)\n", True),
            ("db.xact_lock(conn, name)\n", True),
            ("def xact_lock(conn, name):\n", True),
            ("# with_for_update is not used here\n", False),
        ):
            with self.subTest(source=source):
                self.assertEqual(bool(LOCK_CALL.search(source)), want)
        for source, want in (
            ("from tests.concurrency import race\n", True),
            ("    from tests.concurrency import finished, race, waiting\n", True),
            ("from tests import concurrency, factory, flow\n", True),
            ("import tests.concurrency\n", True),
            ('"""Skipped on SQLite (`tests.concurrency`)."""\n', False),
            ("from starlette.concurrency import run_in_threadpool\n", False),
        ):
            with self.subTest(source=source):
                self.assertEqual(bool(RACE_IMPORT.search(source)), want)

    def test_known_mutants_are_red(self) -> None:
        def mutant(change: Any) -> list[str]:
            workflow = copy.deepcopy(self.workflow)
            change(workflow)
            return all_problems(workflow, self.main, self.want)

        jobs = lambda w: w["jobs"]  # noqa: E731
        paths = lambda w: w["on"]["pull_request"]["paths"]  # noqa: E731
        main_expr = self.main["jobs"]["hub-mariadb"]["runs-on"]
        red = {
            "a self-hosted label": lambda w: jobs(w)["hub-mariadb"].update({"runs-on": ["self-hosted", "maity-hub-maria"]}),
            "main's runner expression": lambda w: jobs(w)["hub-mariadb"].update({"runs-on": main_expr}),
            "a self-hosted string": lambda w: jobs(w)["hub-mariadb-11-8"].update({"runs-on": "self-hosted"}),
            "the path filter removed": lambda w: w["on"].update({"pull_request": None}),
            "paths-ignore instead": lambda w: w["on"].update({"pull_request": {"paths-ignore": ["docs/**"]}}),
            "a push trigger beside it": lambda w: w["on"].update({"push": {"branches": ["main"]}}),
            "the migrations dropped": lambda w: paths(w).remove("hub/src/maity_hub/migrations/**"),
            "a lock file dropped": lambda w: paths(w).remove("hub/src/maity_hub/events.py"),
            "a race test dropped": lambda w: paths(w).remove("hub/tests/test_limit_race.py"),
            "an extra entry": lambda w: paths(w).append("hub/**"),
            "a pip cache": lambda w: jobs(w)["hub-mariadb"]["steps"][2]["with"].update({"cache": "pip"}),
            "an actions/cache step": lambda w: jobs(w)["hub-mariadb"]["steps"].insert(1, {"uses": "actions/cache@v4", "with": {"path": "~/.cache/pip", "key": "k"}}),
            "a checkout of another ref": lambda w: jobs(w)["hub-mariadb"]["steps"][1]["with"].update({"ref": "${{ github.event.pull_request.head.sha }}"}),
            "credentials kept": lambda w: jobs(w)["hub-mariadb"]["steps"][1].update({"with": {}}),
            "write permissions": lambda w: w.update({"permissions": {"contents": "write"}}),
            "another image": lambda w: jobs(w)["hub-mariadb"]["services"]["mariadb"].update({"image": "mariadb:10.11"}),
            "another command": lambda w: jobs(w)["hub-mariadb-11-8"]["steps"][-1].update({"run": "make test"}),
            "a job of its own": lambda w: jobs(w).update({"extra": {"runs-on": "ubuntu-latest", "steps": []}}),
        }
        for what, change in red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(change), [])
        # a newer hosted label still passes
        self.assertEqual(mutant(lambda w: jobs(w)["hub-mariadb"].update({"runs-on": "ubuntu-24.04"})), [])

    def test_the_mirror_catches_what_github_would_run_differently(self) -> None:
        # mirror_problems alone, so no other check hides a gap in it
        self.assertEqual(mirror_problems(self.workflow, self.main), [])

        def mutant(change: Any, side: str = "pr") -> list[str]:
            workflow, main = copy.deepcopy(self.workflow), copy.deepcopy(self.main)
            change(workflow if side == "pr" else main)
            return mirror_problems(workflow, main)

        job = lambda w: w["jobs"]["hub-mariadb"]  # noqa: E731
        steps = lambda w: job(w)["steps"]  # noqa: E731

        def test_before_setup(w: dict[str, Any]) -> None:
            steps(w).insert(2, steps(w).pop())

        red = {
            "the test step skipped": lambda w: steps(w)[-1].update({"if": False}),
            "the test step skipped on 11.8": lambda w: w["jobs"]["hub-mariadb-11-8"]["steps"][-1].update({"if": "false"}),
            "another interpreter": lambda w: steps(w)[2]["with"].update({"python-version": "3.13"}),
            "another top-level working directory": lambda w: w["defaults"]["run"].update({"working-directory": "."}),
            "a job working directory": lambda w: job(w).update({"defaults": {"run": {"working-directory": "."}}}),
            "another step working directory": lambda w: steps(w)[0].update({"working-directory": "hub"}),
            "the test before the setup": test_before_setup,
            "install and test swapped": lambda w: steps(w).__setitem__(slice(3, 5), [steps(w)[4], steps(w)[3]]),
            "a step env": lambda w: steps(w)[-1].update({"env": {"PYTEST_ADDOPTS": "-k nothing"}}),
            "a top-level env": lambda w: w.update({"env": {"PYTEST_ADDOPTS": "-k nothing"}}),
            "a job condition of its own": lambda w: job(w).update({"if": "github.event.pull_request.draft == false"}),
            "a needs of its own": lambda w: job(w).update({"needs": "hub-mariadb-11-8"}),
            "a step shell": lambda w: steps(w)[-1].update({"shell": "sh"}),
            "a step allowed to fail": lambda w: steps(w)[-1].update({"continue-on-error": True}),
            "a job allowed to fail": lambda w: job(w).update({"continue-on-error": True}),
            "a matrix": lambda w: job(w).update({"strategy": {"matrix": {"py": ["3.12"]}}}),
            "a container": lambda w: job(w).update({"container": "python:3.12"}),
            "a step dropped": lambda w: steps(w).pop(3),
            "a step added": lambda w: steps(w).append({"run": "true"}),
            "a ref on the checkout": lambda w: steps(w)[1]["with"].update({"ref": "${{ needs.decide.outputs.sha }}"}),
        }
        for what, change in red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(change), [])
        # main moved away from the intended differences: the pinned values say so
        main_red = {
            "main's condition changed": lambda m: m["jobs"]["hub-mariadb"].update({"if": "always()"}),
            "main's checkout ref changed": lambda m: m["jobs"]["hub-mariadb-11-8"]["steps"][1]["with"].update({"ref": "main"}),
            "main's test step gained a condition": lambda m: m["jobs"]["hub-mariadb"]["steps"][-1].update({"if": "success()"}),
        }
        for what, change in main_red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(change, side="main"), [])
        # the intended difference alone stays green: another hosted label
        self.assertEqual(mutant(lambda w: job(w).update({"runs-on": "ubuntu-24.04"})), [])

    def test_a_new_locking_file_needs_its_entry(self) -> None:
        self.assertNotEqual(trigger_problems(self.workflow, self.want | {"hub/src/maity_hub/new_locks.py"}), [])

    def test_the_reader_agrees_with_pyyaml(self) -> None:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            self.skipTest("PyYAML is not installed (ci installs it from tools/requirements/site.txt)")
        theirs = yaml.safe_load(self.text)
        theirs["on"] = theirs.pop(True)  # YAML 1.1 reads the key `on` as true
        self.assertEqual(self.workflow, theirs)


if __name__ == "__main__":
    unittest.main()
