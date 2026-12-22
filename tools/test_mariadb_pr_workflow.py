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
  HERE_ONLY, MAIN_ONLY and MAIN_CHECKOUT_ONLY name, and the same top-level defaults and env;
- the one named exception, SHARDED: the 11.4 suite runs here in shards (`strategy` and the
  `MAITY_TEST_SHARD` variable, nothing else), and hub/tests/shard.py, the function conftest.py
  selects by, puts every test file the full suite runs in exactly one of the matrix's legs and
  leaves no leg empty.

hub-mariadb.yml's own rule (its checkouts are commits of main) is tools/test_mariadb_workflow.py's;
this workflow is a file of its own and leaves that one untouched. The rules for the path list:

- locks: every .py file under hub/src/maity_hub/ (the migrations aside, listed as a whole) that
  calls `.with_for_update(`, `xact_lock(` or `ensure_row(` (the insert-then-lock helper, which
  takes the row lock for its callers), also as `db.ensure_row(` and not as a name that ends in
  `_ensure_row` (`second_factor._ensure_row`, which does not lock), or that calls
  `principal_locks.lock_principal(`, `.lock_human(` or `.lock_row(` (the human, agent profile and
  organisation row lock, which those modules wrote inline with `.with_for_update(` before; the
  call is counted by its module's name, so a module that locks only through it stays in the run,
  and a caller of a module's own wrapper, as `records.lock_human(`, is not counted, as before);
- the spelling that rule reads: the rule is a search of the source text, so it sees a helper of
  `principal_locks` only where the call is written `principal_locks.<helper>(`. spelling_problems
  holds hub source to that spelling (what it refuses and what it cannot see is on the function),
  so a module cannot lock through the helpers and stay out of the list by importing one directly
  or by naming the module otherwise;
- race tests: hub/tests/concurrency.py, every hub/tests/test_*.py that imports it, and every one
  whose name holds race, concurren, lock or deadlock;
- FIXED below, one reason each.

Standard library only, PyYAML optional:
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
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
    "hub/src/maity_hub/isolation.py": "the claim release, whose UPDATE reads columns it sets: MariaDB runs SET left to right (A3105)",
    "hub/tests/test_isolation.py": "the claim release of a blocked card, on MariaDB's SET order (A3105)",
    "hub/tests/test_merged_closes.py": "a blocked card released back to review, on MariaDB's SET order (A3105)",
    ".github/workflows/hub-mariadb-pr.yml": "this run itself",
    ".github/workflows/hub-mariadb.yml": "the suites it mirrors: a change there must be followed here",
}

SRC = "hub/src/maity_hub"
LOCK_MODULE = "principal_locks"
LOCK_HELPERS = ("lock_principal", "lock_human", "lock_row")
LOCK_CALL = re.compile(
    r"\.with_for_update\(|\bxact_lock\(|(?<!\w)(?:db\.)?ensure_row\("
    r"|\bprincipal_locks\.lock_(?:principal|human|row)\("
)
RACE_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+tests\.concurrency[ \t]+import\b|from[ \t]+tests[ \t]+import[ \t][^\n]*\bconcurrency\b|import[ \t]+tests\.concurrency\b)",
    re.M,
)
RACE_NAME = re.compile(r"^test_[A-Za-z0-9_]*(?:race|concurren|lock|deadlock)[A-Za-z0-9_]*\.py$")
HOSTED = re.compile(r"ubuntu-[0-9a-z.]+")


def lock_sources(root: Path) -> list[tuple[str, str]]:
    """Every hub source file outside the migrations (listed as a whole), as its path and its text."""
    found = []
    for path in sorted((root / SRC).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if not rel.startswith(SRC + "/migrations/"):
            found.append((rel, path.read_text(encoding="utf-8")))
    return found


def lock_files(root: Path) -> set[str]:
    """Every hub source file outside the migrations that takes a row or advisory lock."""
    return {rel for rel, text in lock_sources(root) if LOCK_CALL.search(text)}


def source_spelling_problems(source: str, where: str = "<source>") -> list[str]:
    """Where a module reaches `principal_locks` in a way LOCK_CALL cannot read.

    LOCK_CALL searches the text for `principal_locks.<helper>(`. This reads the syntax tree and refuses every
    other way to the module or a helper that can be seen there:

    - `from …principal_locks import …` (a helper, `table_of`, `*`, with or without `as`; absolute or relative);
    - the module bound to another name: `import maity_hub.principal_locks as pl`,
      `from maity_hub import principal_locks as pl`, also from a module that re-exports it;
    - the name `principal_locks`, or `….principal_locks`, used as anything but the left side of a dot: assigned
      (`pl = principal_locks`), assigned to, passed on, returned, `getattr(principal_locks, "lock_human")`;
    - a helper taken without being called: `f = principal_locks.lock_human`, `partial(principal_locks.lock_row, …)`;
    - the module named by a string constant that is `principal_locks` or ends in `.principal_locks`
      (`importlib.import_module("maity_hub.principal_locks")`, `getattr(maity_hub, "principal_locks")`, `sys.modules[…]`);
    - a call the tree reads as `principal_locks.<helper>(…)` whose text LOCK_CALL does not match (a line break or a
      comment between the name and the bracket).

    Not seen, and not claimed: a name put together at run time (`"principal_" + "locks"`, `exec`, a lookup in
    `globals()` or a module's `__dict__` by a computed key); a module's own wrapper under any name, whose callers
    are not counted (the wrapper's module is listed, as `records.lock_human`'s is); and any file outside
    hub/src/maity_hub/ or inside its migrations.
    """
    tree = ast.parse(source)
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    problems = []

    def problem(node: ast.AST, what: str) -> None:
        problems.append("%s:%d: %s" % (where, getattr(node, "lineno", 0), what))

    def is_module(node: ast.AST) -> bool:
        return (isinstance(node, ast.Name) and node.id == LOCK_MODULE) or (
            isinstance(node, ast.Attribute) and node.attr == LOCK_MODULE
        )

    def dotted_from(node: ast.AST) -> bool:
        above = parent.get(node)
        return isinstance(above, ast.Attribute) and above.value is node

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").rsplit(".", 1)[-1] == LOCK_MODULE:
            problem(node, "imports from %s: write %s.<name>(" % (LOCK_MODULE, LOCK_MODULE))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name.rsplit(".", 1)[-1] == LOCK_MODULE and alias.asname not in (None, LOCK_MODULE):
                    problem(node, "binds %s as %s" % (LOCK_MODULE, alias.asname))
        elif is_module(node) and not dotted_from(node):
            problem(node, "%s used other than as %s.<name>" % (LOCK_MODULE, LOCK_MODULE))
        elif isinstance(node, ast.Attribute) and node.attr in LOCK_HELPERS and is_module(node.value):
            above = parent.get(node)
            if not (isinstance(above, ast.Call) and above.func is node):
                problem(node, "%s.%s taken without being called" % (LOCK_MODULE, node.attr))
            elif not LOCK_CALL.search(ast.get_source_segment(source, above) or ""):
                problem(node, "a call to %s.%s that the lock rule's pattern does not match" % (LOCK_MODULE, node.attr))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value == LOCK_MODULE or node.value.endswith("." + LOCK_MODULE):
                problem(node, "names %s by a string" % LOCK_MODULE)
    return problems


def spelling_problems(root: Path) -> list[str]:
    """source_spelling_problems over the files lock_files reads, but for the module itself (its own helpers call
    one another by their bare names, and its `.with_for_update(` lists it)."""
    return [
        found
        for rel, text in lock_sources(root)
        if rel != "%s/%s.py" % (SRC, LOCK_MODULE)
        for found in source_spelling_problems(text, rel)
    ]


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
# - SHARDED, the one named exception beyond those three (lotse's decision of 2026-12-01, context/process.md, the
#   entry on this run): the 11.4 suite in one hosted job was cancelled at main's 90 minutes (run 46733946835), so here
#   it runs in shards like hub-postgresql, each leg with main's limit on its own (150 since 2026-12-09). Only the test selection differs: the job's
#   `strategy` (the matrix of legs) and its `MAITY_TEST_SHARD` variable, which conftest.py reads; the steps, the other
#   variables, the services and the timeout stay main's. shard_problems holds that the legs cover the suite.
SHARDED = "hub-mariadb"
SHARD_VAR = "MAITY_TEST_SHARD"
SHARD_VALUE = re.compile(r"\$\{\{ matrix\.shard \}\}/([0-9]{1,4})")
HUB = ROOT / "hub"
SHARD_MODULE = HUB / "tests" / "shard.py"


def load_shard_index() -> Callable[[str, int], int]:
    """hub/tests/shard.py's shard_index, the function conftest.py selects a shard's files by (standard library only,
    so it loads without the hub's dependencies)."""
    spec = importlib.util.spec_from_file_location("hub_tests_shard", SHARD_MODULE)
    assert spec is not None and spec.loader is not None, SHARD_MODULE
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.shard_index  # type: ignore[no-any-return]


def suite_files(hub: Path) -> list[str]:
    """Every test file the full suite collects, as its node id names it: hub/pyproject.toml's testpaths `tests`,
    pytest's default file names (no `python_files` there; test_the_suite_is_what_the_guard_counts holds both)."""
    tests = hub / "tests"
    found = set(tests.rglob("test_*.py")) | set(tests.rglob("*_test.py"))
    return sorted(p.relative_to(hub).as_posix() for p in found if "__pycache__" not in p.parts)


def shard_problems(workflow: dict[str, Any], files: list[str], shard_index: Callable[[str, int], int]) -> list[str]:
    """The sharded job's legs run every file of the suite exactly once, and each leg runs at least one."""
    job = (workflow.get("jobs") or {}).get(SHARDED)
    if not isinstance(job, dict):
        return ["%s: missing" % SHARDED]
    problems = []
    strategy = job.get("strategy")
    legs = strategy.get("matrix", {}).get("shard") if isinstance(strategy, dict) and isinstance(strategy.get("matrix"), dict) else None
    if not isinstance(strategy, dict) or sorted(strategy) != ["fail-fast", "matrix"] or strategy["fail-fast"] is not False:
        # fail-fast would cancel the other legs at the first red one, and their files would not run
        problems.append("%s: strategy %r, not fail-fast: false and a matrix alone" % (SHARDED, strategy))
    if not isinstance(strategy, dict) or not isinstance(strategy.get("matrix"), dict) or list(strategy["matrix"]) != ["shard"]:
        problems.append("%s: matrix %r, not a shard list alone (no include, exclude or other axis)" % (SHARDED, strategy and strategy.get("matrix")))
    if not isinstance(legs, list) or not legs or not all(isinstance(k, int) and not isinstance(k, bool) for k in legs):
        return problems + ["%s: shard legs %r, not a list of numbers" % (SHARDED, legs)]
    value = (job.get("env") or {}).get(SHARD_VAR)
    match = SHARD_VALUE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return problems + ["%s: %s %r, not ${{ matrix.shard }}/<n>" % (SHARDED, SHARD_VAR, value)]
    n = int(match[1])
    for k in legs:
        if not 1 <= k <= n:
            problems.append("%s: leg %d is outside 1..%d (conftest.py refuses it)" % (SHARDED, k, n))
    if not files:
        problems.append("%s: no test files found" % SHARDED)
    by_leg: dict[int, list[str]] = {k: [] for k in legs}
    for path in files:
        runs_in = [k for k in legs if shard_index(path, n) == k - 1]
        if len(runs_in) != 1:
            problems.append("%s: %s runs in %d legs (%r), not exactly one" % (SHARDED, path, len(runs_in), runs_in))
        for k in runs_in:
            by_leg[k].append(path)
    for k, mine in by_leg.items():
        if not mine:
            problems.append("%s: leg %d of %d runs no test file" % (SHARDED, k, n))
    return problems


def without_intended(job: dict[str, Any], main_side: bool, name: str = "") -> tuple[dict[str, Any], list[str]]:
    """The job with the intended differences taken out, and what on main's side no longer matches them."""
    job = copy.deepcopy(job)
    problems = []
    for key in HERE_ONLY:
        job.pop(key, None)
    if not main_side:
        if name == SHARDED:
            # the shards, held by shard_problems; main's side keeps both, so a strategy or shard there is red
            job.pop("strategy", None)
            if isinstance(job.get("env"), dict):
                job["env"].pop(SHARD_VAR, None)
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
        ours, _ = without_intended(ours, main_side=False, name=name)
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


def all_problems(
    workflow: dict[str, Any],
    main: dict[str, Any],
    want: set[str],
    files: list[str],
    shard_index: Callable[[str, int], int],
) -> list[str]:
    return (
        trigger_problems(workflow, want)
        + runner_problems(workflow)
        + mirror_problems(workflow, main)
        + shard_problems(workflow, files, shard_index)
    )


class MariadbOnPullRequests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.workflow = Yaml(self.text).parse()
        self.main = Yaml(MAIN_WORKFLOW.read_text(encoding="utf-8")).parse()
        self.want = expected_paths(ROOT)
        self.files = suite_files(HUB)
        self.shard_index = load_shard_index()

    def test_the_workflow_keeps_every_rule(self) -> None:
        self.assertEqual(all_problems(self.workflow, self.main, self.want, self.files, self.shard_index), [])

    def test_the_fixed_entries_exist(self) -> None:
        for path in FIXED:
            with self.subTest(path=path):
                probe = path[: -len("/**")] if path.endswith("/**") else path
                self.assertTrue((ROOT / probe).exists(), path)

    def test_the_rules_find_the_known_files(self) -> None:
        # one file each way, so a rule that stopped matching is seen
        self.assertIn("hub/src/maity_hub/events.py", lock_files(ROOT))  # lock_project
        self.assertIn("hub/src/maity_hub/db.py", lock_files(ROOT))  # xact_lock
        self.assertIn("hub/src/maity_hub/principal_locks.py", lock_files(ROOT))  # the statement itself
        self.assertIn("hub/src/maity_hub/preferences.py", lock_files(ROOT))  # locks only through principal_locks
        self.assertIn("hub/src/maity_hub/moderation.py", lock_files(ROOT))  # the same, for a profile's hold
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
            ("from maity_hub.db import ensure_row\n\nrow = ensure_row(conn, table, key)\n", True),
            ("second_factor._ensure_row(conn, human_id)\n", False),
            ("principal_locks.lock_principal(conn, owner_id)\n", True),
            ("    principal_locks.lock_human(conn, human_id, must_exist=True)\n", True),
            ("principal_locks.lock_row(conn, t.agent_profile, agent.id)\n", True),
            ("records.lock_human(conn, human_id)\n", False),  # a module's own wrapper: its module is listed
            ("from maity_hub import principal_locks\n", False),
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

    def test_hub_source_reaches_the_lock_helpers_by_the_spelling_the_rule_reads(self) -> None:
        self.assertEqual(spelling_problems(ROOT), [])

    def test_the_spelling_guard_on_stand_in_sources(self) -> None:
        call = "\n\ndef f(conn, i):\n    "
        for source, want in (
            # the one spelling, which LOCK_CALL reads
            ("from maity_hub import principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 0),
            ("from maity_hub import clock, principal_locks" + call + "principal_locks.lock_row(conn, t.org, i)\n", 0),
            ("import maity_hub.principal_locks" + call + "maity_hub.principal_locks.lock_principal(conn, i)\n", 0),
            ("from maity_hub import principal_locks" + call + "return principal_locks.table_of(i)\n", 0),
            # a module's own wrapper and its callers, as before
            ("from maity_hub.notifications import records" + call + "records.lock_human(conn, i)\n", 0),
            ("from maity_hub.notifications.records import lock_human" + call + "lock_human(conn, i)\n", 0),
            ("from maity_hub import principal_locks\n\n\ndef lock_human(conn, i):\n    principal_locks.lock_human(conn, i)\n", 0),
            ('"""Locks through `principal_locks`, see maity_hub.principal_locks for the statement."""\n', 0),
            # a direct import of a helper
            ("from maity_hub.principal_locks import lock_human" + call + "lock_human(conn, i)\n", 1),
            ("from maity_hub.principal_locks import lock_row as lock" + call + "lock(conn, t.org, i)\n", 1),
            ("from .principal_locks import lock_principal" + call + "lock_principal(conn, i)\n", 1),
            ("from maity_hub.principal_locks import *" + call + "lock_human(conn, i)\n", 1),
            ("def f(conn, i):\n    from maity_hub.principal_locks import lock_human\n\n    lock_human(conn, i)\n", 1),
            # the module under another name
            ("from maity_hub import principal_locks as pl" + call + "pl.lock_human(conn, i)\n", 1),
            ("import maity_hub.principal_locks as pl" + call + "pl.lock_human(conn, i)\n", 1),
            ("from . import principal_locks as pl" + call + "pl.lock_row(conn, t.org, i)\n", 1),
            ("from maity_hub.avatars import principal_locks as pl" + call + "pl.lock_principal(conn, i)\n", 1),
            ("from maity_hub import principal_locks\n\npl = principal_locks" + call + "pl.lock_human(conn, i)\n", 1),
            ("import maity_hub\n\npl = maity_hub.principal_locks" + call + "pl.lock_human(conn, i)\n", 1),
            # a helper taken without a call, or by its name as a string
            ("from maity_hub import principal_locks\n\nlock = principal_locks.lock_human" + call + "lock(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + call + 'getattr(principal_locks, "lock_human")(conn, i)\n', 1),
            ("import importlib" + call + 'importlib.import_module("maity_hub.principal_locks").lock_human(conn, i)\n', 1),
            ("import maity_hub" + call + 'getattr(maity_hub, "principal_locks").lock_human(conn, i)\n', 1),
            # the tree reads a call that the pattern does not
            ("from maity_hub import principal_locks" + call + "principal_locks.lock_human  (conn, i)\n", 1),
        ):
            with self.subTest(source=source):
                self.assertEqual(len(source_spelling_problems(source)), want, source_spelling_problems(source))

    def test_a_tree_with_a_direct_or_an_aliased_import_is_red(self) -> None:
        # the two ways past LOCK_CALL, each in a tree of its own: lock_files does not find the module, the guard does
        literal = "from maity_hub import principal_locks\n\n\ndef f(conn, i):\n    principal_locks.lock_human(conn, i)\n"
        wrapped = "from maity_hub.notifications import records\n\n\ndef f(conn, i):\n    records.lock_human(conn, i)\n"
        module = "def lock_human(conn, i):\n    lock_row(conn, t.human, i)\n\n\ndef lock_row(conn, table, i):\n    select(table.c.id).with_for_update()\n"
        ways = {
            "a direct import": "from maity_hub.principal_locks import lock_human\n\n\ndef f(conn, i):\n    lock_human(conn, i)\n",
            "an aliased module": "from maity_hub import principal_locks as pl\n\n\ndef f(conn, i):\n    pl.lock_human(conn, i)\n",
            "an aliased import": "import maity_hub.principal_locks as pl\n\n\ndef f(conn, i):\n    pl.lock_human(conn, i)\n",
        }

        def tree(tmp: str, files: dict[str, str]) -> Path:
            for name, text in files.items():
                path = Path(tmp) / SRC / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            return Path(tmp)

        base = {"principal_locks.py": module, "literal.py": literal, "wrapped.py": wrapped}
        listed = {SRC + "/principal_locks.py", SRC + "/literal.py"}
        with tempfile.TemporaryDirectory() as tmp:
            root = tree(tmp, base)
            self.assertEqual(lock_files(root), listed)  # the wrapper's caller is not counted, as before
            self.assertEqual(spelling_problems(root), [])
        for what, text in ways.items():
            with self.subTest(way=what), tempfile.TemporaryDirectory() as tmp:
                root = tree(tmp, {**base, "routes/hidden.py": text})
                self.assertEqual(lock_files(root), listed)  # the gap: the path rule alone stays green
                found = spelling_problems(root)
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith(SRC + "/routes/hidden.py:1: "), found)
        # the same call in the migrations is not this guard's (they are listed as a whole)
        with tempfile.TemporaryDirectory() as tmp:
            root = tree(tmp, {**base, "migrations/versions/m.py": ways["a direct import"]})
            self.assertEqual(spelling_problems(root), [])

    def test_known_mutants_are_red(self) -> None:
        def mutant(change: Any) -> list[str]:
            workflow = copy.deepcopy(self.workflow)
            change(workflow)
            return all_problems(workflow, self.main, self.want, self.files, self.shard_index)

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
            # the shard exception is the 11.4 job's alone, and only its strategy and shard variable
            "a matrix on 11.8": lambda w: w["jobs"]["hub-mariadb-11-8"].update({"strategy": {"matrix": {"shard": [1, 2]}}}),
            "a shard variable on 11.8": lambda w: w["jobs"]["hub-mariadb-11-8"]["env"].update({"MAITY_TEST_SHARD": "1/2"}),
            "the shard variable on the test step": lambda w: steps(w)[-1].update({"env": {"MAITY_TEST_SHARD": "${{ matrix.shard }}/4"}}),
            "another variable beside the shard": lambda w: job(w)["env"].update({"PYTEST_ADDOPTS": "-k nothing"}),
            "a selection in the test command": lambda w: steps(w)[-1].update({"run": "make test PYTEST_ARGS='-n auto tests/test_app.py'"}),
            "main's database URL changed here": lambda w: job(w)["env"].update({"MAITY_TEST_DATABASE_URL": "mariadb://maity:ci-only@127.0.0.1:3306/other"}),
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
            # main sharding its own job is a change this run must look at again, not one it absorbs silently
            "main gained a strategy": lambda m: m["jobs"]["hub-mariadb"].update({"strategy": {"fail-fast": False, "matrix": {"shard": [1, 2, 3, 4]}}}),
            "main gained a shard variable": lambda m: m["jobs"]["hub-mariadb"]["env"].update({"MAITY_TEST_SHARD": "${{ matrix.shard }}/4"}),
        }
        for what, change in main_red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(change, side="main"), [])
        # the intended difference alone stays green: another hosted label
        self.assertEqual(mutant(lambda w: job(w).update({"runs-on": "ubuntu-24.04"})), [])

    def test_the_legs_run_every_test_file_once_and_none_is_empty(self) -> None:
        # shard_problems alone, over the tree with conftest.py's own function
        self.assertEqual(shard_problems(self.workflow, self.files, self.shard_index), [])
        legs = self.workflow["jobs"][SHARDED]["strategy"]["matrix"]["shard"]
        n = int(SHARD_VALUE.fullmatch(self.workflow["jobs"][SHARDED]["env"][SHARD_VAR])[1])  # type: ignore[index]
        self.assertEqual(legs, list(range(1, n + 1)))
        counted = [sum(1 for f in self.files if self.shard_index(f, n) == k - 1) for k in legs]
        self.assertEqual(sum(counted), len(self.files))
        self.assertNotIn(0, counted)

        def mutant(change: Any, files: list[str] | None = None, index: Callable[[str, int], int] | None = None) -> list[str]:
            workflow = copy.deepcopy(self.workflow)
            change(workflow)
            return shard_problems(workflow, self.files if files is None else files, index or self.shard_index)

        job = lambda w: w["jobs"][SHARDED]  # noqa: E731
        matrix = lambda w: job(w)["strategy"]["matrix"]  # noqa: E731
        first = self.files[0]
        red = {
            # a file dropped: a leg missing, the count above the legs, a leg outside the count, a selection losing one
            "a leg dropped": lambda w: matrix(w).update({"shard": [1, 2, 3]}),
            "one more shard than legs": lambda w: job(w)["env"].update({SHARD_VAR: "${{ matrix.shard }}/5"}),
            "a leg outside the count": lambda w: matrix(w).update({"shard": [1, 2, 3, 5]}),
            # a file in two legs
            "a leg twice": lambda w: matrix(w).update({"shard": [1, 2, 3, 4, 4]}),
            # a leg the count leaves empty (the empty shard of a selection is below)
            "fewer shards than legs": lambda w: job(w)["env"].update({SHARD_VAR: "${{ matrix.shard }}/3"}),
            # the matrix and the variable in any other form
            "no strategy": lambda w: job(w).pop("strategy"),
            "fail-fast": lambda w: job(w)["strategy"].update({"fail-fast": True}),
            "fail-fast left at its default": lambda w: job(w)["strategy"].pop("fail-fast"),
            "one leg at a time": lambda w: job(w)["strategy"].update({"max-parallel": 1}),
            "an include": lambda w: matrix(w).update({"include": [{"shard": 1, "extra": True}]}),
            "an exclude": lambda w: matrix(w).update({"exclude": [{"shard": 2}]}),
            "a second axis": lambda w: matrix(w).update({"db": ["a", "b"]}),
            "legs as strings": lambda w: matrix(w).update({"shard": ["1", "2", "3", "4"]}),
            "no legs": lambda w: matrix(w).update({"shard": []}),
            "no shard variable": lambda w: job(w)["env"].pop(SHARD_VAR),
            "a fixed shard": lambda w: job(w)["env"].update({SHARD_VAR: "1/4"}),
            "the job removed": lambda w: w["jobs"].pop(SHARDED),
        }
        for what, change in red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(change), [])
        unchanged = lambda w: None  # noqa: E731
        selection_red = {
            "a selection that drops a file": (None, lambda path, n: n if path == first else self.shard_index(path, n)),
            "a selection with an empty shard": (None, lambda path, n: 0),
            "no test files": ([], None),
        }
        for what, (files, index) in selection_red.items():
            with self.subTest(mutant=what):
                self.assertNotEqual(mutant(unchanged, files=files, index=index), [])
        # a new test file lands in one leg, whichever hash it has
        self.assertEqual(mutant(unchanged, files=self.files + ["tests/test_new_thing.py"]), [])

    def test_the_selection_is_the_one_conftest_uses(self) -> None:
        conftest = (HUB / "tests" / "conftest.py").read_text(encoding="utf-8")
        self.assertIn("from tests.shard import shard_index", conftest)
        self.assertIn("shard_index(path, n) == k - 1", conftest)
        self.assertNotIn("crc32", conftest)  # no second copy of the selection beside shard.py

    def test_the_suite_is_what_the_guard_counts(self) -> None:
        # suite_files reads pytest's defaults: hub/pyproject.toml must not move the suite or rename its files
        pyproject = (HUB / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('testpaths = ["tests"]', pyproject)
        for key in ("python_files", "rootdir", "--ignore", "--deselect", "collect_ignore"):
            with self.subTest(key=key):
                self.assertNotIn(key, pyproject)
        self.assertIn("tests/test_app.py", self.files)
        self.assertIn("tests/test_test_shard.py", self.files)
        self.assertNotIn("tests/shard.py", self.files)
        self.assertNotIn("tests/concurrency.py", self.files)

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
