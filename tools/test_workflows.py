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

Read line by line, standard library only, on the files' own layout: jobs at two spaces under
`jobs:`, their keys at four, a step's keys on its `- ` line and below it, in any order.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
