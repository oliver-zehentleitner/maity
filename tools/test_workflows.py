"""Every job of every workflow in .github/workflows/ has a timeout, and every checkout leaves no token.

- A job without `timeout-minutes` runs to GitHub's limit of six hours when it hangs
  (context/process.md, the entry on job timeouts). A job that calls a reusable workflow
  (`uses:`) takes no timeout of its own: the called workflow's job carries it.
- A checkout without `persist-credentials: false` leaves the job's token in .git/config for
  every later step, the pull request's code and third-party actions included. No job here
  pushes or fetches with it: the one that pushes (ktw-vendor.yml) names the token on its push.
  The local composite actions in .github/actions/ are read for checkouts too: a checkout inside one
  would otherwise escape this check. They have no jobs and so no timeout of their own; the calling
  job's timeout covers their steps.
- Every local action a workflow names (`uses: ./.github/actions/<name>`) exists, so a renamed or
  removed action fails here and not first in the job.
- ci.yml's database jobs ask for the runners they were decided for: hub-postgresql's `runs-on` is pinned
  (a push, and a pull request from this repository when HUB_RUNNER_TYPES names pg, no default on that side),
  hub-sqlite's stays push-only.
- ci.yml's `changes` job decides the parts a pull request starts as the entry on the hub's context files
  says (context/process.md): its script is taken out of the workflow and run under bash against a stand-in
  for git, on a table of changed files. A Markdown file under hub/context/ starts hub-dist alone of the
  hub's jobs, the hub's two README files start every hub job but hub-postgresql (the part `pg`), any other
  file under hub/ starts them all, and `pg` never runs without `hub`.

Read line by line, standard library only, on the files' own layout: jobs at two spaces under
`jobs:`, their keys at four, a step's keys on its `- ` line and below it, in any order.
"""

from __future__ import annotations

import fnmatch
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mariadb_workflow import run_bash  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted({*(ROOT / ".github/workflows").glob("*.yml"), *(ROOT / ".github/workflows").glob("*.yaml")})
ACTIONS = sorted({*(ROOT / ".github/actions").glob("*/action.yml"), *(ROOT / ".github/actions").glob("*/action.yaml")})
LOCAL_ACTION = re.compile(r"""(?m)^[ -]*uses:\s*["']?\./\.github/actions/([^\s"'#]+?)["']?\s*(?:#.*)?$""")

JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*(#.*)?$")
ITEM = re.compile(r"^(\s*)- (\S.*)$")
CHECKOUT = re.compile(r"""^uses:\s*["']?actions/checkout@""")


def jobs(text: str) -> dict[str, list[str]]:
    """Each job's lines, by its id, from the `jobs:` block to the end of the file."""
    lines = text.splitlines()
    start = lines.index("jobs:") + 1
    found: dict[str, list[str]] = {}
    current = None
    for line in lines[start:]:
        if line and not line.startswith(" ") and not line.startswith("#"):
            break  # a top-level key after jobs:
        match = JOB.match(line)
        if match:
            current = match.group(1)
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return found


def checkout_steps(text: str) -> list[tuple[int, list[str]]]:
    """Each checkout step's line number and its lines: the `- ` line's key and the body below it.

    A step is any list item; it is a checkout when one of its own keys, in whatever order (a
    `name:` before it, say), is `uses: actions/checkout@...`. Its own keys are the one on the `- `
    line and those at the column that key starts in; a deeper `uses:` (in `with:`) is not one.
    """
    lines = text.splitlines()
    steps = []
    for number, line in enumerate(lines):
        match = ITEM.match(line)
        if not match:
            continue
        indent = len(match.group(1))
        key_column = indent + 2
        body = [" " * key_column + match.group(2)]
        for following in lines[number + 1 :]:
            stripped = following.strip()
            if stripped and len(following) - len(following.lstrip()) <= indent:
                break
            body.append(following)
        own_keys = [entry for entry in body if len(entry) - len(entry.lstrip()) == key_column]
        if any(CHECKOUT.match(entry.strip()) for entry in own_keys):
            steps.append((number + 1, body))
    return steps


def timeout_problems(name: str, text: str) -> list[str]:
    problems = []
    for job, body in jobs(text).items():
        keys = [line[4:].split(":", 1)[0] for line in body if re.match(r"^    [A-Za-z]", line)]
        if "uses" in keys:
            continue
        if "timeout-minutes" not in keys:
            problems.append(f"{name}: job {job} has no timeout-minutes")
    return problems


def checkout_problems(name: str, text: str) -> list[str]:
    problems = []
    for number, body in checkout_steps(text):
        values = [line.split("#", 1)[0].strip() for line in body]
        if "persist-credentials: false" not in values:
            problems.append(f"{name}:{number}: a checkout without persist-credentials: false")
    return problems


class Workflows(unittest.TestCase):
    def test_the_workflows_are_found(self):
        names = {path.name for path in WORKFLOWS}
        self.assertTrue({"ci.yml", "release-gate.yml", "audit.yml"} <= names, names)

    def test_every_job_has_a_timeout(self):
        problems = []
        for path in WORKFLOWS:
            problems += timeout_problems(path.name, path.read_text(encoding="utf-8"))
        self.assertEqual(problems, [])

    def test_every_checkout_leaves_no_token(self):
        problems = []
        for path in WORKFLOWS + ACTIONS:
            problems += checkout_problems(path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8"))
        self.assertEqual(problems, [])

    def test_the_composite_actions_are_found(self):
        names = {path.parent.name for path in ACTIONS}
        self.assertTrue({"install-cli-isolated", "install-hub-locked"} <= names, names)

    def test_every_local_action_a_workflow_names_exists(self):
        named = set()
        for path in WORKFLOWS + ACTIONS:
            named |= {(path.name, name) for name in LOCAL_ACTION.findall(path.read_text(encoding="utf-8"))}
        # Counter-check: the reader finds both actions ci.yml calls (four calls of two actions when this was written).
        self.assertGreaterEqual(len([1 for file, _ in named if file == "ci.yml"]), 2)
        missing = sorted(
            f"{file}: ./.github/actions/{name}"
            for file, name in named
            if not any((ROOT / ".github/actions" / name / action).is_file() for action in ("action.yml", "action.yaml"))
        )
        self.assertEqual(missing, [])

    def test_a_checkout_in_a_composite_action_is_found(self):
        action = (
            "runs:\n  using: composite\n  steps:\n"
            "    - uses: actions/checkout@abc\n      with:\n        ref: main\n"
            "    - shell: bash\n      run: make\n"
        )
        self.assertEqual(checkout_problems("action.yml", action), ["action.yml:4: a checkout without persist-credentials: false"])

    def test_the_readers_see_every_job_and_checkout(self):
        # Counter-check: the readers must find what they check, or an empty result passes.
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("ci-ok", jobs(text))
        self.assertIn("join-windows", jobs(text))
        self.assertGreaterEqual(len(checkout_steps(text)), 15)
        gate = (ROOT / ".github/workflows/release-gate.yml").read_text(encoding="utf-8")
        self.assertEqual(list(jobs(gate)), ["gate"])
        # Every `uses: actions/checkout@` in the tree, whatever key comes first in its step, is a
        # step the reader finds (33 when this was written).
        mentioned = found = 0
        for path in WORKFLOWS + ACTIONS:
            text = path.read_text(encoding="utf-8")
            mentioned += len(re.findall(r"""(?m)^[ -]*uses:\s*["']?actions/checkout@""", text))
            found += len(checkout_steps(text))
        self.assertEqual(found, mentioned)
        self.assertGreaterEqual(found, 33)

    def test_a_job_without_a_timeout_is_found(self):
        text = "on: push\njobs:\n  a:\n    runs-on: x\n    timeout-minutes: 5\n  b:\n    runs-on: x\n    steps: []\n"
        self.assertEqual(timeout_problems("w.yml", text), ["w.yml: job b has no timeout-minutes"])
        called = "jobs:\n  c:\n    uses: ./.github/workflows/x.yml\n    with:\n      timeout-minutes: 5\n"
        self.assertEqual(timeout_problems("w.yml", called), [])
        # A timeout deeper than the job's own keys (a step's, an input's) does not count.
        nested = "jobs:\n  d:\n    runs-on: x\n    steps:\n      - run: a\n        timeout-minutes: 5\n"
        self.assertEqual(timeout_problems("w.yml", nested), ["w.yml: job d has no timeout-minutes"])

    def test_a_checkout_that_keeps_the_token_is_found(self):
        bare = "    steps:\n      - uses: actions/checkout@abc # v1\n      - run: make\n"
        self.assertEqual(checkout_problems("w.yml", bare), ["w.yml:2: a checkout without persist-credentials: false"])
        kept = "      - uses: actions/checkout@abc\n        with:\n          persist-credentials: true\n"
        self.assertEqual(len(checkout_problems("w.yml", kept)), 1)
        # The next step's setting is not this step's.
        next_step = (
            "      - uses: actions/checkout@abc\n"
            "      - uses: actions/checkout@abc\n        with:\n          persist-credentials: false\n"
        )
        self.assertEqual(checkout_problems("w.yml", next_step), ["w.yml:1: a checkout without persist-credentials: false"])
        dropped = (
            "      - uses: actions/checkout@abc\n        with:\n"
            "          fetch-depth: 0\n          persist-credentials: false  # the token is given to the push only\n"
        )
        self.assertEqual(checkout_problems("w.yml", dropped), [])

    def test_a_named_checkout_is_read_whatever_its_key_order(self):
        named = "    steps:\n      - name: Check out\n        uses: actions/checkout@abc # v1\n      - run: make\n"
        self.assertEqual(checkout_problems("w.yml", named), ["w.yml:2: a checkout without persist-credentials: false"])
        with_first = (
            "      - with:\n          fetch-depth: 0\n        name: Check out\n"
            "        uses: 'actions/checkout@abc'\n      - run: make\n"
        )
        self.assertEqual(checkout_problems("w.yml", with_first), ["w.yml:1: a checkout without persist-credentials: false"])
        dropped = (
            "      - name: Check out\n        uses: actions/checkout@abc\n"
            "        with:\n          persist-credentials: false\n      - run: make\n"
        )
        self.assertEqual(checkout_problems("w.yml", dropped), [])
        self.assertEqual(len(checkout_steps(dropped)), 1)
        # Not a checkout: another action, or the name only mentioning one.
        other = "      - name: uses actions/checkout@abc\n        uses: actions/setup-python@abc\n"
        self.assertEqual(checkout_steps(other), [])


def runs_on(text: str, job: str) -> list[str]:
    """The values of a job's own `runs-on:` lines (four spaces in), as written."""
    return [line[len("    runs-on:") :].strip() for line in jobs(text).get(job, []) if line.startswith("    runs-on:")]


# hub-postgresql: a push as before (unset HUB_RUNNER_TYPES means all three), and a pull request from a branch of this
# repository only when HUB_RUNNER_TYPES names pg, with no default for it; a fork stays hosted (context/process.md,
# the entry on same-repo pull requests; owner decision req-ezw80kc5807v, option A).
HUB_POSTGRESQL_RUNS_ON = (
    "${{ (vars.HUB_RUNNER_LABEL != '' && ((github.event_name == 'push' && contains(format(' {0} ', vars.HUB_RUNNER_TYPES"
    " || 'sqlite pg maria'), ' pg ')) || (github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name"
    " == github.repository && contains(format(' {0} ', vars.HUB_RUNNER_TYPES), ' pg ')))) && fromJSON(format("
    "'[\"self-hosted\",\"{0}-pg\"]', vars.HUB_RUNNER_LABEL)) || 'ubuntu-latest' }}"
)
# hub-sqlite: a push only, every pull request hosted (context/process.md 2f1a3417, still active for it).
HUB_SQLITE_RUNS_ON = (
    "${{ (vars.HUB_RUNNER_LABEL != '' && contains(format(' {0} ', vars.HUB_RUNNER_TYPES || 'sqlite pg maria'), ' sqlite ')"
    " && github.event_name == 'push') && fromJSON(format('[\"self-hosted\",\"{0}-sqlite\"]', vars.HUB_RUNNER_LABEL))"
    " || 'ubuntu-latest' }}"
)


class DatabaseRunners(unittest.TestCase):
    def setUp(self):
        self.ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    def test_the_reader_finds_both_database_jobs(self):
        # Counter-check: an empty list would make the pins below compare nothing.
        self.assertEqual(len(runs_on(self.ci, "hub-postgresql")), 1)
        self.assertEqual(len(runs_on(self.ci, "hub-sqlite")), 1)

    def test_hub_postgresql_runs_on_is_pinned(self):
        self.assertEqual(runs_on(self.ci, "hub-postgresql"), [HUB_POSTGRESQL_RUNS_ON])

    def test_hub_sqlite_stays_push_only(self):
        self.assertEqual(runs_on(self.ci, "hub-sqlite"), [HUB_SQLITE_RUNS_ON])
        self.assertNotIn("pull_request", HUB_SQLITE_RUNS_ON)

    def test_the_pull_request_term_has_the_fork_guard_and_no_types_default(self):
        (value,) = runs_on(self.ci, "hub-postgresql")
        push, pr = value.split("github.event_name == 'pull_request'", 1)
        self.assertIn("github.event_name == 'push'", push)
        self.assertIn("'sqlite pg maria'", push)  # the push side keeps its default
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", pr)
        self.assertIn("contains(format(' {0} ', vars.HUB_RUNNER_TYPES), ' pg ')", pr)
        self.assertNotIn("'sqlite pg maria'", pr)  # unset or empty keeps pull requests hosted
        self.assertEqual(value.count("'sqlite pg maria'"), 1)


# --- the parts a pull request starts (ci.yml, the `changes` job; context/process.md 16d04e7e) ----------------

PARTS = ("hub", "image", "join", "web", "e2e", "cli", "helm", "contract", "vendor", "dist", "pg")
# The one git call of the script, word for word: --no-renames lists a moved file under both paths, and
# core.quotePath=false lists a name outside ASCII as it is.
DIFF = ["-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", "HEAD^1", "HEAD"]
# A stand-in for git: it answers that one call from FAKE_CHANGED (bytes, as git writes them) and fails (97) on
# any other, so a changed call changes the verdict instead of passing unseen. FAKE_FAIL makes it fail as git
# does outside a repository. Every call goes to FAKE_LOG.
FAKE_DIFF_GIT = """\
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("git " + " ".join(args) + "\\n")
if os.environ.get("FAKE_FAIL"):
    sys.stderr.write("fatal: not a git repository\\n"); sys.exit(128)
if args == %r:
    sys.stdout.buffer.write(os.environb.get(b"FAKE_CHANGED", b"") + b"\\n"); sys.exit(0)
sys.exit(97)
""" % (DIFF,)

# The arm that takes the hub's context files out of a part: its one pattern, and each part it names with what
# that part's jobs read instead. `dist` is not here: hatchling's sdist carries every file under hub/.
CONTEXT_EXEMPT = {"hub/context/*.md": "the reasons behind the hub's code; no hub code, test or script opens them"}
CONTEXT_EXEMPT_PARTS = {
    "hub": "hub-sqlite, hub-wheel, hub-lock: hub/src, hub/tests, hub/requirements, hub/pyproject.toml",
    "image": "hub-image: deploy/Dockerfile.dockerignore keeps hub/context/ out of the build context",
    "join": "join-smoke, join-windows: the installed hub and hub/scripts",
    "e2e": "web-e2e: the installed hub, the CLI and web/",
    "contract": "hub-contract: the test files that read docs/api.md",
    "pg": "hub-postgresql: the suite hub-sqlite runs, on PostgreSQL",
}
# The arm that keeps two files out of `pg` alone; they still start every other hub job.
PG_EXEMPT = {
    "hub/README.md": "the package readme: tests/test_settings_overview.py reads it without a database server (hub-sqlite)",
    "hub/loadtest/README.md": "how to run the k6 load test: no test reads it",
}
CODE = ("hub/src/", "hub/tests/", "hub/scripts/")

HUB_JOBS = frozenset({"hub", "image", "join", "e2e", "contract", "dist", "pg"})  # what hub/* starts
NO_PG = HUB_JOBS - {"pg"}
CONTEXT_ONLY = frozenset({"dist"})
# The changed files of a pull request and the parts they start; every other part must come out false.
TABLE: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...] = (
    ("the contract, a context file and a fragment", ("docs/api.md", "hub/context/instances.md", "changelog.d/x.md"), frozenset({"web", "contract", "dist"})),
    ("the contract and a fragment", ("docs/api.md", "changelog.d/x.md"), frozenset({"web", "contract"})),
    ("one context file", ("hub/context/instances.md",), CONTEXT_ONLY),
    ("the context index and a file deeper down", ("hub/context/index.md", "hub/context/sub/deep.md"), CONTEXT_ONLY),
    ("the context directory's own README and guard", ("hub/context/README.md", "hub/context/AGENTS.md"), CONTEXT_ONLY),
    ("the hub's README", ("hub/README.md",), NO_PG),
    ("the load test's README", ("hub/loadtest/README.md",), NO_PG),
    ("the hub's README and a context file", ("hub/README.md", "hub/context/instances.md"), NO_PG),
    ("a context file and a source file", ("hub/context/instances.md", "hub/src/maity_hub/app.py"), HUB_JOBS),
    ("a README and a source file", ("hub/README.md", "hub/src/maity_hub/app.py"), HUB_JOBS),
    ("Markdown the app reads", ("hub/src/maity_hub/help.md",), HUB_JOBS),
    ("the join page, which ships in the wheel", ("docs/join-page.md",), HUB_JOBS - {"contract"}),
    ("a context file that is not Markdown", ("hub/context/notes.txt",), HUB_JOBS),
    ("other Markdown in hub/", ("hub/NOTES.md",), HUB_JOBS),
    ("a README elsewhere in hub/", ("hub/requirements/README.md",), HUB_JOBS),
    ("the hub's Keep the Why settings", ("hub/.keep-the-why",), HUB_JOBS),
    ("the hub's pyproject", ("hub/pyproject.toml",), HUB_JOBS),
    ("a load test script", ("hub/loadtest/run.js",), HUB_JOBS),
    ("a context file and this workflow", ("hub/context/instances.md", ".github/workflows/ci.yml"), frozenset(PARTS)),
    ("a dashboard script", ("web/js/app.js",), frozenset({"web", "e2e", "dist"})),
    ("nothing", (), frozenset()),
    # --no-renames: git lists the old path of a moved file too; here as git then prints them
    ("a file moved out of hub/", ("docs/x.md", "hub/src/x.py"), HUB_JOBS),
    ("a context file moved into the source", ("hub/context/old.md", "hub/src/maity_hub/new.md"), HUB_JOBS),
    # core.quotePath=false: the name as it is
    ("a name outside ASCII", ("hub/src/maity_hub/wörter.py",), HUB_JOBS),
    ("a name with a space", ("hub/src/maity_hub/two words.py",), HUB_JOBS),
    ("a context file with a space", ("hub/context/two words.md",), CONTEXT_ONLY),
)

ARM = re.compile(r"^\s*([a-z0-9*]+:[^|)\s]+(?:\|[a-z0-9*]+:[^|)\s]+)*)\)\s*(hit=true\s*)?;;\s*$")


def step_script(text: str, job: str, step_id: str) -> str:
    """The `run: |` script of the job's step with that id, its indentation taken off."""
    body = jobs(text).get(job, [])
    start = body.index("      - id: %s" % step_id)
    run = next(n for n in range(start + 1, len(body)) if body[n] == "        run: |")
    assert not any(ITEM.match(line) for line in body[start + 1 : run]), "the run of another step"
    lines = []
    for line in body[run + 1 :]:
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines).rstrip("\n") + "\n"


def arms(script: str) -> list[tuple[list[tuple[str, str]], bool]]:
    """Each arm of the script's case, in order: its (part, pattern) alternatives, and whether it starts the part."""
    found = []
    for line in script.splitlines():
        match = ARM.match(line)
        if match:
            pairs = [tuple(alternative.split(":", 1)) for alternative in match.group(1).split("|")]
            found.append(([(part, pattern) for part, pattern in pairs], bool(match.group(2))))
    return found


def job_keys(text: str, job: str, key: str) -> list[str]:
    """The values of a job's own `key:` lines (four spaces in), as written."""
    prefix = "    %s:" % key
    return [line[len(prefix) :].strip() for line in jobs(text).get(job, []) if line.startswith(prefix)]


def run_paths(script: str, event: str, changed: tuple[str, ...] = (), fail: bool = False) -> tuple[int, dict[str, str], str]:
    """Run the script as the step does; (status, the outputs, git's calls). An output written twice fails."""
    extra = {"EVENT": event, "FAKE_CHANGED": "\n".join(changed)}
    if fail:
        extra["FAKE_FAIL"] = "1"
    status, out, log = run_bash(script, False, (("git", FAKE_DIFF_GIT),), extra)
    assert len({name for name, _ in out}) == len(out), out
    return status, dict(out), log


class PullRequestParts(unittest.TestCase):
    """Which jobs a pull request starts, from the files it changes (ci.yml's `changes` job)."""

    def setUp(self) -> None:
        self.ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.script = step_script(self.ci, "changes", "paths")

    def started(self, changed: tuple[str, ...]) -> frozenset[str]:
        status, out, log = run_paths(self.script, "pull_request", changed)
        self.assertEqual(status, 0, log)
        self.assertEqual(sorted(out), sorted(PARTS))
        self.assertTrue(set(out.values()) <= {"true", "false"}, out)
        self.assertEqual(log, "git %s\n" % " ".join(DIFF))
        return frozenset(part for part, value in out.items() if value == "true")

    def test_the_script_and_the_pg_part_are_found(self) -> None:
        # Counter-check: an empty script or a missing part would make the runs below compare nothing.
        self.assertIn('parts="%s"\n' % " ".join(PARTS), self.script)
        self.assertIn('changed="$(git %s)"\n' % " ".join(DIFF), self.script)
        self.assertEqual(self.script.count("$("), 1)  # the one command the script runs
        self.assertGreaterEqual(len(arms(self.script)), 12)
        outputs = [line.strip() for line in jobs(self.ci)["changes"] if line.startswith("      ") and "steps.paths.outputs." in line]
        self.assertEqual(outputs, ["%s: ${{ steps.paths.outputs.%s }}" % (part, part) for part in PARTS])
        self.assertIn("        shell: bash", jobs(self.ci)["changes"])  # bash -eo pipefail: a failing git fails the step

    def test_the_jobs_are_gated_on_their_parts(self) -> None:
        gates = {
            "hub-postgresql": "pg",
            "hub-sqlite": "hub",
            "hub-wheel": "hub",
            "hub-lock": "hub",
            "hub-contract": "contract",
            "hub-dist": "dist",
            "hub-image": "image",
            "join-smoke": "join",
            "join-windows": "join",
            "web-e2e": "e2e",
        }
        for job, part in gates.items():
            with self.subTest(job=job):
                self.assertEqual(job_keys(self.ci, job, "needs"), ["changes"])
                self.assertEqual(job_keys(self.ci, job, "if"), ["needs.changes.outputs.%s == 'true'" % part])
        # no other job reads `pg`
        self.assertEqual(self.ci.count("needs.changes.outputs.pg"), 1)

    def test_ci_ok_counts_a_skipped_job_and_nothing_else(self) -> None:
        self.assertEqual(job_keys(self.ci, "ci-ok", "if"), ["always()"])
        (needs,) = job_keys(self.ci, "ci-ok", "needs")
        needed = [name.strip() for name in needs.strip("[]").split(",")]
        self.assertIn("changes", needed)
        self.assertIn("hub-postgresql", needed)
        gated = {job for job in jobs(self.ci) if any("needs.changes.outputs." in line for line in jobs(self.ci)[job])}
        self.assertEqual(gated - set(needed), set())  # every job the parts gate is in ci-ok
        body = "\n".join(jobs(self.ci)["ci-ok"])
        accepted = re.findall(r"^\s*([a-z|*]+)\) (.*);;$", body, re.M)
        self.assertEqual(accepted, [("success|skipped", ""), ("*", "exit 1 ")])

    def test_the_exempt_arms_are_the_expected_ones(self) -> None:
        exempt = [pairs for pairs, hits in arms(self.script) if not hits]
        self.assertEqual(len(exempt), 2, exempt)
        context, pg = exempt
        self.assertEqual({pattern for _, pattern in context}, set(CONTEXT_EXEMPT))
        self.assertEqual(sorted(part for part, _ in context), sorted(CONTEXT_EXEMPT_PARTS))
        self.assertEqual({part for part, _ in pg}, {"pg"})
        self.assertEqual(sorted(pattern for _, pattern in pg), sorted(PG_EXEMPT))
        # `dist` and the parts the hub never started are not exempt, and no arm exempts a file for every part
        self.assertNotIn("dist", CONTEXT_EXEMPT_PARTS)
        self.assertFalse(any(part == "*" for pairs in exempt for part, _ in pairs))
        # the whole workflow is the one file that starts every part
        self.assertEqual([pairs for pairs, _ in arms(self.script) if any(part == "*" for part, _ in pairs)], [[("*", ".github/workflows/ci.yml")]])
        # what `pg` starts for is what `hub` starts for
        starts = {part: {pattern for pairs, hits in arms(self.script) if hits for p, pattern in pairs if p == part} for part in ("hub", "pg")}
        self.assertEqual(starts["pg"], starts["hub"])
        self.assertEqual(starts["hub"], {"hub/*", "docs/join-page.md"})

    def test_an_exempt_pattern_matches_only_markdown_outside_the_code(self) -> None:
        tree = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "hub").rglob("*") if path.is_file())
        self.assertIn("hub/src/maity_hub/app.py", tree)  # counter-check: the tree is read
        for pattern in {**CONTEXT_EXEMPT, **PG_EXEMPT}:
            with self.subTest(pattern=pattern):
                matched = [path for path in tree if fnmatch.fnmatchcase(path, pattern)]  # `*` crosses `/`, as in a shell case
                self.assertTrue(matched, "no file matches: an entry nobody needs")
                self.assertEqual([path for path in matched if not path.endswith(".md")], [])
                self.assertEqual([path for path in matched if path.startswith(CODE)], [])
        (context,) = CONTEXT_EXEMPT
        self.assertGreater(len([path for path in tree if fnmatch.fnmatchcase(path, context)]), 50)
        for path in PG_EXEMPT:
            self.assertFalse(fnmatch.fnmatchcase(path, context), path)
        self.assertTrue(fnmatch.fnmatchcase("hub/context/sub/deep.md", context))
        self.assertFalse(fnmatch.fnmatchcase("hub/context/notes.txt", context))

    def test_the_parts_a_pull_request_starts(self) -> None:
        for what, changed, want in TABLE:
            with self.subTest(pull_request=what):
                got = self.started(changed)
                self.assertEqual(sorted(got), sorted(want))
                if "pg" in got:
                    self.assertIn("hub", got)  # PostgreSQL never runs without the SQLite suite and the lint

    def test_postgresql_never_starts_without_the_hub_part(self) -> None:
        # every file of the table alone, and every pair with the two exempt kinds
        files = sorted({path for _, changed, _ in TABLE for path in changed})
        self.assertGreater(len(files), 20)
        runs = [(path,) for path in files] + [(path, other) for path in files for other in ("hub/context/index.md", "hub/README.md")]
        with_pg = 0
        for changed in runs:
            with self.subTest(changed=changed):
                got = self.started(changed)
                if "pg" in got:
                    with_pg += 1
                    self.assertIn("hub", got)
        self.assertGreater(with_pg, 20)

    def test_a_deleted_or_added_file_counts_like_a_changed_one(self) -> None:
        # --name-only lists a path whatever happened to it; the script sees the name alone
        self.assertNotIn("--diff-filter", self.script)
        self.assertEqual(self.started(("hub/src/maity_hub/gone.py",)), HUB_JOBS)

    def test_every_other_event_starts_every_part_without_git(self) -> None:
        for event in ("push", "merge_group", "workflow_dispatch", "schedule", "pull_request_target", ""):
            with self.subTest(event=event):
                status, out, log = run_paths(self.script, event, ("hub/context/index.md",))
                self.assertEqual(status, 0)
                self.assertEqual(out, {part: "true" for part in PARTS})
                self.assertEqual(log, "")

    def test_a_failing_git_fails_the_step_and_writes_no_output(self) -> None:
        status, out, log = run_paths(self.script, "pull_request", ("hub/src/maity_hub/app.py",), fail=True)
        self.assertNotEqual(status, 0)
        self.assertEqual(out, {})
        self.assertEqual(log, "git %s\n" % " ".join(DIFF))

    def test_another_git_call_fails_the_step(self) -> None:
        # Counter-check of the stand-in: the call without one of the two flags is not answered.
        for flag in ("--no-renames ", "-c core.quotePath=false "):
            with self.subTest(without=flag):
                self.assertIn(flag, self.script)
                status, out, _ = run_paths(self.script.replace(flag, ""), "pull_request", ("hub/README.md",))
                self.assertEqual((status, out), (97, {}))


if __name__ == "__main__":
    unittest.main()
