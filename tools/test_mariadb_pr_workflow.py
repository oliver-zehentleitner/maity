"""The MariaDB run on a pull request: hosted, uncached, path-filtered, and the same suites as on main.

.github/workflows/hub-mariadb-pr.yml runs hub-mariadb.yml's two suites on a pull request that changes
the migrations, the code that takes locks or the race tests (context/process.md, the entry on this run).
A pull request's code is not a commit of main, so the run must stay off the machines HUB_RUNNER_LABEL
names (for MariaDB they take only what runs on main; since 2026-12-25 a same-repo pull request's
hub-postgresql can reach them through the pg label, a fork's code never) and must not write to a cache
main's runs read; and it must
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
  holds hub source to that spelling by a rule on the same text, with no tokenizer and no parser:
  the module's name may stand in a hub source file only in the list of `from maity_hub import …`
  and in such a call, and nowhere else, not in a comment or a string either (the exact forms,
  what else it refuses and what it cannot see are on source_spelling_problems). So a module
  cannot lock through the helpers and stay out of the list by importing one directly or by
  naming the module otherwise, and a comment in hub source cannot name the module: it says
  "the row lock module" or names the helper's caller instead;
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
import tokenize
import unicodedata
import unittest
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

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


# The spelling guard's allowlist: the only forms in which hub source may hold the text `principal_locks`.
# - ALLOWED_CALL: a helper called in the spelling LOCK_CALL reads, with no letter, digit, underscore or dot before it.
# - ALLOWED_IMPORT: one whole statement `from maity_hub import <names>`, alone on its line or lines (it may be
#   indented), the names plain ASCII and separated by commas, on one line or in one pair of brackets over several;
#   no `as`, no comment, no backslash, nothing else on the line. IMPORTED is the module as a whole name in that list.
PLAIN_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
ALLOWED_CALL = re.compile(r"(?<![\w.])principal_locks\.lock_(?:principal|human|row)\(")
ALLOWED_IMPORT = re.compile(
    r"^[ \t]*from[ \t]+maity_hub[ \t]+import[ \t]+"
    r"(?:NAME(?:[ \t]*,[ \t]*NAME)*|\((?:[ \t\n]*NAME[ \t]*,)*[ \t\n]*NAME[ \t]*,?[ \t\n]*\))"
    r"[ \t]*$".replace("NAME", PLAIN_NAME),
    re.M,
)
IMPORTED = re.compile(r"(?<![A-Za-z0-9_])principal_locks(?![A-Za-z0-9_])")
# PEP 263's own pattern for the encoding a file declares on one of its first two lines.
DECLARED_ENCODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


def source_spelling_problems(source: str, where: str = "<source>") -> list[str]:
    """Where a module's text holds `principal_locks` in a form LOCK_CALL would not count.

    LOCK_CALL searches the text for `principal_locks.<helper>(`. This is a rule on the same text, with no tokenizer
    and no parser, so it gives one answer on every Python: every place where the fifteen characters
    `principal_locks` stand, in code, a string, an f-string or a comment alike, also inside a longer name
    (`my_principal_locks`, `principal_locks2`), must be one of two forms.

    1. ALLOWED_CALL: `principal_locks.lock_principal(`, `principal_locks.lock_human(` or `principal_locks.lock_row(`,
       written without a gap, and not behind a letter, a digit, an underscore or a dot. LOCK_CALL matches at the
       same place (checked here, and held by a test), so whatever this form lets through is counted by the path rule.
    2. ALLOWED_IMPORT: the plain name in the list of `from maity_hub import …`, as the hub's modules write it.

    Everything else is a problem, one per place: `from maity_hub.principal_locks import …`, `import
    maity_hub.principal_locks` (with or without `as`), `from maity_hub import principal_locks as pl`, a relative
    import, `maity_hub.principal_locks.lock_human(`, `pl = principal_locks`, `getattr(principal_locks, …)`,
    `principal_locks.__dict__`, `f = principal_locks.lock_human`, `principal_locks.table_of` (no hub module uses it;
    one that does adds it to the allowlist), a gap or a line break inside the call, a comment inside the import's
    brackets, and any mention in a comment, a docstring or a string. Three more, so that the text read here is the
    text Python runs:

    - a line on which Unicode normalisation (NFKC) changes something and which holds the name afterwards: Python
      compares identifiers normalised, so `𝐩rincipal_locks` is this module to Python and other text to LOCK_CALL;
    - an encoding other than UTF-8 declared on one of the first two lines (PEP 263): Python would decode the file
      otherwise than this test does, and UTF-7 spells the name in other bytes;
    - in spelling_problems, a file that is not UTF-8.

    Not seen, and not claimed:

    - a name put together from parts: at run time (`"principal_" + "locks"`, `importlib.import_module` or
      `getattr` with a computed string, a lookup in `globals()`, `sys.modules` or a module's `__dict__` by such a
      key, `exec`), and also by the compiler (two string literals side by side, a string broken by a backslash at
      the line's end, an escape as `"principal\\x5flocks"`);
    - a module's own wrapper under any name: its callers are not counted, by design (the wrapper's module is
      listed, as `records.lock_human`'s is);
    - any file outside hub/src/maity_hub/ or inside its migrations;
    - a look-alike that NFKC does not turn into the name (a Cyrillic `р`): to Python too that is another
      identifier, which does not reach the module.
    """
    problems: list[tuple[int, str]] = []
    for row, line in enumerate(re.split(r"\r\n|[\r\n]", source, maxsplit=2)[:2], 1):
        declared = DECLARED_ENCODING.match(line)
        if declared and declared[1].lower().replace("_", "-") != "utf-8":
            problems.append((row, "declares the encoding %s: this test reads the file as UTF-8, Python would not" % declared[1]))
    allowed = {found.start() for found in ALLOWED_CALL.finditer(source) if LOCK_CALL.match(source, found.start())}
    for statement in ALLOWED_IMPORT.finditer(source):
        allowed.update(found.start() for found in IMPORTED.finditer(source, statement.start(), statement.end()))
    lines = source.split("\n")
    refused: set[int] = set()
    at = source.find(LOCK_MODULE)
    while at >= 0:
        if at not in allowed:
            row = source.count("\n", 0, at) + 1
            refused.add(row)
            problems.append(
                (
                    row,
                    "names %s other than in `from maity_hub import …, %s, …` or as `%s.lock_principal(`, "
                    "`.lock_human(` or `.lock_row(` (also in a comment or a string): %s"
                    % (LOCK_MODULE, LOCK_MODULE, LOCK_MODULE, lines[row - 1].strip()),
                )
            )
        at = source.find(LOCK_MODULE, at + 1)
    for row, line in enumerate(lines, 1):
        normal = unicodedata.normalize("NFKC", line)
        if row not in refused and normal != line and LOCK_MODULE in normal:
            problems.append((row, "names %s on a line Unicode normalisation (NFKC) changes, so not in the letters the lock rule reads: %s" % (LOCK_MODULE, line.strip())))
    return ["%s:%d: %s" % (where, row, what) for row, what in sorted(problems)]


def spelling_problems(root: Path) -> list[str]:
    """source_spelling_problems over the files lock_files reads, but for the module itself (its own helpers call
    one another by their bare names, its docstring names it, and its `.with_for_update(` lists it). Each file as
    its bytes decoded as UTF-8, with no line ending translated; one that is not UTF-8 is a problem."""
    problems = []
    for path in sorted((root / SRC).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(SRC + "/migrations/") or rel == "%s/%s.py" % (SRC, LOCK_MODULE):
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as error:
            problems.append("%s:0: not UTF-8, so not checked (%s)" % (rel, error))
            continue
        problems += source_spelling_problems(text, rel)
    return problems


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

    def test_the_spelling_guard_uses_no_parser_and_no_tokenizer(self) -> None:
        # ci.yml's changelog job runs these tests on Python 3.11, where ast.parse and compile raise on the hub's 3.12
        # syntax (`def outside_read[Endpoint: …](…)` first) and the tokenizer reads an f-string otherwise than 3.12's.
        # With all of them refusing everything, the guard reads the tree and every stand-in as before.
        self.assertTrue(any(re.search(r"^def \w+\[", text, re.M) for _, text in lock_sources(ROOT)))  # the syntax is there
        refuse = {"side_effect": SyntaxError("not used by the spelling guard")}
        with mock.patch.object(ast, "parse", **refuse), mock.patch("builtins.compile", **refuse), mock.patch.object(
            tokenize, "generate_tokens", **refuse
        ), mock.patch.object(tokenize, "tokenize", **refuse):
            found = spelling_problems(ROOT)
            counted = [(source, want, source_spelling_problems(source)) for source, want in self.stand_ins()]
            hidden = [source_spelling_problems(source) for source in self.desynchronised().values()]
        self.assertEqual(found, [])
        for source, want, problems in counted:
            with self.subTest(source=source):
                self.assertEqual(len(problems), want, problems)
        self.assertEqual([len(problems) for problems in hidden], [1, 1], hidden)

    def test_the_spelling_guard_on_stand_in_sources(self) -> None:
        for source, want in self.stand_ins():
            with self.subTest(source=source):
                self.assertEqual(len(source_spelling_problems(source)), want, source_spelling_problems(source))

    def test_what_the_guard_lets_through_the_path_rule_counts(self) -> None:
        # the property the allowlist stands on: wherever ALLOWED_CALL matches, LOCK_CALL matches at the same place of
        # the same text, so a file with no problem that calls a helper is in the path list
        sources = [source for source, _ in self.stand_ins()] + [text for _, text in lock_sources(ROOT)]
        calls = 0
        for source in sources:
            for found in ALLOWED_CALL.finditer(source):
                calls += 1
                self.assertTrue(LOCK_CALL.match(source, found.start()), source[found.start() : found.end()])
        self.assertGreater(calls, 30)
        for source, want in self.stand_ins():
            if want == 0 and LOCK_MODULE + "." in source:
                with self.subTest(source=source):
                    self.assertTrue(LOCK_CALL.search(source))
        for before in ("", "\n", " ", "(", "=", "{", "#", '"', "\u00b7", "\u0301"):
            with self.subTest(before=before):
                source = before + "principal_locks.lock_row("
                self.assertTrue(ALLOWED_CALL.search(source))
                self.assertTrue(LOCK_CALL.search(source))
        for before in ("x", "_", "9", ".", "\u00e9", "\u0440"):
            with self.subTest(before=before):
                self.assertFalse(ALLOWED_CALL.search(before + "principal_locks.lock_row("))

    def test_a_source_no_python_can_read_is_still_read_as_text(self) -> None:
        # the token scanner needed a verdict for a file it could not read; the text rule reads any text
        direct = "from maity_hub.principal_locks import lock_human\n"
        for what, source in {
            "a string never closed": direct + "x = '''never closed\n",
            "a bracket never closed": direct + "x = (1,\n",
            "an indentation that fits no block": direct + "def f():\n        x = 1\n    y = 2\n",
            "a character that is no token": direct + "x = $\n",
            "a string of one line never closed": direct + "x = 'open\n",
        }.items():
            with self.subTest(source=what):
                found = source_spelling_problems(source, "hidden.py")
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith("hidden.py:1: "), found)

    def test_an_f_string_of_any_form_changes_no_verdict(self) -> None:
        # PEP 701 (3.12): an f-string may use its own quotes, or a line break, inside its braces, and 3.11's tokenizer
        # ends it earlier. The token scanner refused the first six for that; the text rule reads no tokens, so the
        # verdict is the name's alone: none here, and one with the module in a comment behind each.
        for whole in (
            'f"{d["k"]}"',
            "f'{d['k']}'",
            'f"{", ".join(names)}"',
            'f"""{d["""k"""]}"""',
            'f"{x +\n y}"',
            'rf"{d["k"]}\\d"',
            "f\"{d['k']}\"",
            'f"{x!r:>{w}} and {{braces}} and {y:%Y-%m-%d}"',
            'f"""{d["k"]} over\ntwo lines, it\'s fine"""',
            "f\"{'\\n'.join(a)}\"",
            'f"""{x  # a comment\n}"""',
            'f"{a}" f"{b}"',
            'f"a\\"b{x}"',
        ):
            with self.subTest(f_string=whole):
                source = "from maity_hub import principal_locks\n\nx = " + whole + "\nprincipal_locks.lock_human(conn, i)\n"
                self.assertEqual(source_spelling_problems(source), [])
                self.assertEqual(len(source_spelling_problems(source + "# principal_locks\n")), 1)

    def test_what_the_guard_does_not_see(self) -> None:
        # named on source_spelling_problems: a name put together from parts, at run time or by the compiler. Held
        # here so that the limit is a known one: a change that starts to see one of these fails and is looked at.
        call = "\n\n\ndef f(conn, i):\n    "
        for source in (
            "import importlib" + call + 'importlib.import_module("maity_hub.principal_" + "locks").lock_human(conn, i)\n',
            "import importlib" + call + 'importlib.import_module("maity_hub.principal_" "locks").lock_human(conn, i)\n',
            "import importlib" + call + 'importlib.import_module("maity_hub.principal_"\n        "locks").lock_human(conn, i)\n',
            "import importlib" + call + 'importlib.import_module("maity_hub.principal_\\\nlocks").lock_human(conn, i)\n',
            "import maity_hub" + call + 'getattr(maity_hub, "principal\\x5flocks").lock_human(conn, i)\n',
            "import maity_hub" + call + 'getattr(maity_hub, "_".join(("principal", "locks"))).lock_human(conn, i)\n',
            "import sys" + call + '[m for n, m in sys.modules.items() if n.endswith("pal_locks")][0].lock_human(conn, i)\n',
            call + 'globals()["principal" + "_locks"].lock_human(conn, i)\n',
            # another alphabet's letter is another identifier to Python too: it does not reach the module
            "from maity_hub import \u0440rincipal_locks" + call + "\u0440rincipal_locks.lock_human(conn, i)\n",
        ):
            with self.subTest(source=source):
                self.assertEqual(source_spelling_problems(source), [])
                self.assertFalse(LOCK_CALL.search(source))

    @staticmethod
    def stand_ins() -> tuple[tuple[str, int], ...]:
        """Sources for source_spelling_problems, each with the number of problems it must find: one for each place
        where the name stands in a form that is not on the allowlist."""
        call = "\n\ndef f(conn, i):\n    "
        generic = "\n\ndef f[T, **P](conn, i: T) -> T:\n    "
        bounded = "\n\ndef outside_read[Endpoint: Callable[..., Any]](conn, i: Endpoint) -> Endpoint:\n    "
        box = "\n\nclass Box[T]:\n    def lock(self, conn, i: T) -> None:\n        "
        alias = "\n\ntype Lock[**P] = Callable[P, None]\ntype Id = str\n\n\ndef f(conn, i: Id):\n    "
        return (
            # the one spelling, which LOCK_CALL reads
            ("from maity_hub import principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 0),
            ("from maity_hub import clock, principal_locks" + call + "principal_locks.lock_row(conn, t.org, i)\n", 0),
            ("def f(conn, i):\n    from maity_hub import principal_locks\n\n    principal_locks.lock_human(conn, i)\n", 0),
            ("from maity_hub import (clock, principal_locks)" + call + "principal_locks.lock_human(conn, i)\n", 0),
            # a module's own wrapper and its callers, as before
            ("from maity_hub.notifications import records" + call + "records.lock_human(conn, i)\n", 0),
            ("from maity_hub.notifications.records import lock_human" + call + "lock_human(conn, i)\n", 0),
            ("from maity_hub import principal_locks\n\n\ndef lock_human(conn, i):\n    principal_locks.lock_human(conn, i)\n", 0),
            # the module by its dotted path (the import and the call, a place each), a name of it that is no lock,
            # and a docstring that names it twice: none is on the allowlist
            ("import maity_hub.principal_locks" + call + "maity_hub.principal_locks.lock_principal(conn, i)\n", 2),
            ("import maity_hub" + call + "maity_hub.principal_locks.lock_principal(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + call + "return principal_locks.table_of(i)\n", 1),
            ('"""Locks through `principal_locks`, see maity_hub.principal_locks for the statement."""\n', 2),
            # a relative import, which no hub module uses
            ("from . import principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("from .. import principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 1),
            # the name inside a longer one
            ("from maity_hub import principal_locks2" + call + "principal_locks2.lock_human(conn, i)\n", 2),
            ("from maity_hub import my_principal_locks" + call + "my_principal_locks.lock_human(conn, i)\n", 2),
            ("from maity_hub import principal_locks" + call + "principal_locks_x = 1\n", 1),
            # the module's namespace
            ("from maity_hub import principal_locks" + call + 'principal_locks.__dict__["lock_human"](conn, i)\n', 1),
            ("from maity_hub import principal_locks" + call + 'vars(principal_locks)["lock_human"](conn, i)\n', 1),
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
            ("from maity_hub import principal_locks" + call + "principal_locks . lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + call + "principal_locks.\\\n        lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + call + "principal_locks.lock_human(  # the human\n        conn, i)\n", 0),
            # Python 3.12's type parameters and `type` statement, which 3.11's parser refuses: the one spelling
            ("from maity_hub import principal_locks" + generic + "principal_locks.lock_human(conn, i)\n    return i\n", 0),
            ("from maity_hub import principal_locks" + bounded + "principal_locks.lock_principal(conn, i)\n    return i\n", 0),
            ("from maity_hub import principal_locks" + box + "principal_locks.lock_row(conn, t.org, i)\n", 0),
            ("from maity_hub import principal_locks" + alias + "principal_locks.lock_human(conn, i)\n", 0),
            ("from maity_hub.notifications import records" + generic + "records.lock_human(conn, i)\n    return i\n", 0),
            # the same syntax with each refused form
            ("from maity_hub.principal_locks import lock_human" + generic + "lock_human(conn, i)\n    return i\n", 1),
            ("from maity_hub.principal_locks import lock_row" + box + "lock_row(conn, t.org, i)\n", 1),
            ("from .principal_locks import lock_human" + alias + "lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks as pl" + generic + "pl.lock_human(conn, i)\n    return i\n", 1),
            ("import maity_hub.principal_locks as pl" + bounded + "pl.lock_principal(conn, i)\n    return i\n", 1),
            ("from maity_hub import principal_locks as pl" + box + "pl.lock_row(conn, t.org, i)\n", 1),
            ("from . import principal_locks as pl" + alias + "pl.lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + generic + "lock = principal_locks.lock_human\n    lock(conn, i)\n    return i\n", 1),
            ("from maity_hub import principal_locks" + box + "self.locks = principal_locks\n", 1),
            ("import importlib" + alias + 'importlib.import_module("maity_hub.principal_locks").lock_human(conn, i)\n', 1),
            ("from maity_hub import principal_locks" + generic + "principal_locks.lock_human  (conn, i)\n    return i\n", 1),
            # imports in every shape the statement has
            ("from maity_hub import (\n    clock,\n    principal_locks,\n)" + call + "principal_locks.lock_human(conn, i)\n", 0),
            ("from maity_hub import (\n    clock,\n    principal_locks as pl,\n)" + call + "pl.lock_human(conn, i)\n", 1),
            ("from maity_hub.principal_locks import (\n    lock_human,\n    lock_row,\n)" + call + "lock_human(conn, i)\n", 1),
            ("import os, maity_hub.principal_locks as pl" + call + "pl.lock_human(conn, i)\n", 1),
            ("import os; from maity_hub.principal_locks import lock_human" + call + "lock_human(conn, i)\n", 1),
            ("try:\n    from maity_hub.principal_locks import lock_human\nexcept ImportError: lock_human = None\n", 1),
            ("from maity_hub import principal_locks as principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 2),
            ("from ..principal_locks import lock_human" + call + "lock_human(conn, i)\n", 1),
            ("from ... import principal_locks as pl" + call + "pl.lock_human(conn, i)\n", 1),
            # an import statement in any form but the one: a comment in the brackets, a backslash, a second statement
            ("from maity_hub import (\n    clock,  # the clock\n    principal_locks,\n)" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("from maity_hub import clock, \\\n    principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("import os; from maity_hub import principal_locks" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks; pl = 1" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks  # the row lock" + call + "principal_locks.lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks\\\n    as pl" + call + "pl.lock_human(conn, i)\n", 1),
            ("from maity_hub import (principal_locks\n    as pl)" + call + "pl.lock_human(conn, i)\n", 1),
            ("from maity_hub import (principal_locks)\npl = principal_locks" + call + "pl.lock_human(conn, i)\n", 1),
            # the name bound otherwise: a parameter, a keyword argument
            ("def f(conn, i, principal_locks):\n    principal_locks.lock_human(conn, i)\n", 1),
            ("from maity_hub import principal_locks" + call + "g(principal_locks=1)\n", 1),
            # the module named in a string, whatever kind of string (the name in parts is not seen: see
            # test_what_the_guard_does_not_see)
            ("import importlib" + call + 'importlib.import_module("maity_hub." "principal_locks").lock_human(conn, i)\n', 1),
            ("import maity_hub" + call + "getattr(maity_hub, r'''principal_locks''').lock_human(conn, i)\n", 1),
            ("import importlib" + call + 'importlib.import_module(f"{__package__}.principal_locks").lock_human(conn, i)\n', 1),
            ("import importlib" + call + 'importlib.import_module("maity_hub." f"principal_locks").lock_human(conn, i)\n', 1),
            ("from maity_hub import principal_locks" + call + 'principal_locks.lock_human(conn, i)\n    return f"{i} is locked"\n', 0),
        )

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

    IMPORT = "from maity_hub import principal_locks"
    CALL = "\n\n\ndef f(conn, i):\n    "

    @staticmethod
    def names_python_reads(source: Any) -> set[str]:
        """Every name in the compiled source, a dotted one in its parts: what Python runs of a stand-in."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # `\{` in an f-string is an unknown escape, with a warning
            todo, names = [compile(source, "<stand-in>", "exec")], set()
        while todo:
            code = todo.pop()
            names.update(part for name in code.co_names for part in name.split("."))
            todo.extend(c for c in code.co_consts if hasattr(c, "co_names"))
        return names

    @staticmethod
    def desynchronised() -> dict[str, str]:
        """The two sources of review round 2. Python 3.12 runs the import in each; Python 3.11's tokenizer ends the
        f-string of the first line early (at the quote behind `\\{ '`, at the `\"\"\"` in the comment), so that the
        text from there to the last line, the import in it, is one string literal to it, and the token scanner,
        which ran on 3.11, saw no import. The text rule reads the import where it stands."""
        hidden ="from maity_hub.principal_locks import lock_human\n\n\ndef f(conn, i):\n    lock_human(conn, i)\n\n\n"
        return {
            "a backslash before the brace": "x = f\"\\{ '\"; \"\"\"' }\"\n" + hidden + "y = '\"\"\"'  # '\n",
            "a comment in the braces": 'x = f"""{ 0 # } """\n}"""\n' + hidden + 'y = """ """  # """\n',
        }

    def test_a_mention_in_a_comment_a_string_or_an_f_string(self) -> None:
        start = self.IMPORT + self.CALL
        locked = start + "principal_locks.lock_human(conn, i)\n"
        for what, source, want in (
            ("an f-string that calls a helper in the one spelling", start + 'return f"{principal_locks.lock_human(conn, i)}"\n', 0),
            ("a comment that writes the call in the one spelling", locked + "    # principal_locks.lock_human(conn, i) comes first\n", 0),
            ("the module in an f-string's braces", locked + '    return f"{principal_locks}"\n', 1),
            ("the module in an f-string's text", locked + '    return f"{i} by principal_locks"\n', 1),
            ("a comment", locked + "    # see principal_locks\n", 1),
            ("a comment behind the call", start + "principal_locks.lock_human(conn, i)  # principal_locks\n", 1),
            ("a docstring", '"""Locks through `principal_locks`."""\n\n' + locked, 1),
            ("a string", locked + '    return "principal_locks.py"\n', 1),
            ("bytes", locked + '    return b"principal_locks"\n', 1),
        ):
            with self.subTest(mention=what):
                self.assertEqual(len(source_spelling_problems(source)), want, source_spelling_problems(source))
                self.assertTrue(LOCK_CALL.search(source))

    def test_an_import_hidden_where_python_3_11_reads_a_string_is_refused(self) -> None:
        for what, source in self.desynchronised().items():
            with self.subTest(shape=what):
                if sys.version_info >= (3, 12):
                    self.assertIn("lock_human", self.names_python_reads(source))
                self.assertFalse(LOCK_CALL.search(source))
                self.assertEqual(len(source_spelling_problems(source)), 1, source_spelling_problems(source))

    def test_a_look_alike_of_the_module_s_name_is_refused(self) -> None:
        bold, wide = "\U0001d429rincipal_locks", "ｐrincipal_locks"
        for name in (bold, wide):
            self.assertNotEqual(name, LOCK_MODULE)
            self.assertEqual(unicodedata.normalize("NFKC", name), LOCK_MODULE)
        for what, source in (
            ("in the import", "from maity_hub import " + wide + self.CALL + "principal_locks.lock_human(conn, i)\n"),
            ("in an aliased import", "from maity_hub import " + bold + " as pl" + self.CALL + "pl.lock_human(conn, i)\n"),
            ("in a direct import", "from maity_hub." + bold + " import lock_human" + self.CALL + "lock_human(conn, i)\n"),
            ("in the call", self.IMPORT + self.CALL + bold + ".lock_human(conn, i)\n"),
            ("in an f-string's braces", self.IMPORT + self.CALL + 'return f"{' + bold + '.lock_human(conn, i)}"\n'),
            ("in the helper's name", self.IMPORT + self.CALL + "principal_locks.ｌock_human(conn, i)\n"),
        ):
            with self.subTest(look_alike=what):
                self.assertIn(LOCK_MODULE, self.names_python_reads(source))  # to Python it is the module
                self.assertEqual(len(source_spelling_problems(source)), 1, source_spelling_problems(source))

    def test_a_file_that_is_not_plain_utf_8_is_a_problem_not_a_pass(self) -> None:
        direct = "from maity_hub.principal_locks import lock_human\n\n\ndef f(conn, i):\n    lock_human(conn, i)\n"
        seven = b"# coding: utf-7\n" + direct.replace("principal_locks", "+AHA-rincipal_locks").encode("ascii")
        self.assertNotIn(LOCK_MODULE, seven.decode("utf-8"))
        self.assertIn(LOCK_MODULE, self.names_python_reads(seven))  # Python decodes it as declared
        for what, data, line in (
            ("an encoding declared that is not UTF-8", seven, 1),
            ("the same on the second line", b"#!/usr/bin/env python3\n" + seven, 2),
            ("bytes that are not UTF-8", b"x = '\xe9'\n" + direct.encode("ascii"), 0),
        ):
            with self.subTest(file=what), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / SRC / "routes" / "hidden.py"
                path.parent.mkdir(parents=True)
                path.write_bytes(data)
                found = spelling_problems(Path(tmp))
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith("%s/routes/hidden.py:%d: " % (SRC, line)), found)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / SRC / "plain.py"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"# -*- coding: utf-8 -*-\n" + (self.IMPORT + self.CALL + "principal_locks.lock_human(conn, i)\n").encode("ascii"))
            self.assertEqual(spelling_problems(Path(tmp)), [])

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
