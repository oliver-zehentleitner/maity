"""The workflow part of the merge queue on main (context/process.md, the entry on the merge queue).

- ci.yml, and only the workflows meant for the queue, runs on `merge_group`: a check the queue
  requires must report there, and audit.yml (pip-audit, action-advisories) and ktw-lint.yml are
  not in the queue.
- ci.yml's concurrency group is, for a push and a pull request, what it was before the queue,
  and for a queue entry one of its own that is never cancelled: evaluated with a small evaluator of
  GitHub's expression syntax (the operators the expression uses), not only read as text.
- The database jobs go to the self-hosted runners for a push only, never for a queue entry.
- The `changes` job's script, run in bash with a stand-in git: a queue entry diffs against
  merge_group.base_sha, and runs everything when there is no base or the fetch or the diff fails.

Standard library only; the script runs need bash (skipped without it).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_workflows as workflows  # noqa: E402  (a module, so its test class is not collected twice)

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github/workflows/ci.yml"
NOT_IN_QUEUE = ("audit.yml", "ktw-lint.yml")
PARTS = ("hub", "image", "join", "web", "e2e", "cli", "helm", "contract", "vendor", "dist")
# ci.yml's group before the queue: the reference the new expression must keep for push and pull_request.
OLD_GROUP = "${{ github.workflow }}-${{ github.event.pull_request.number || 'main' }}"
BASE = "0123456789abcdef0123456789abcdef01234567"


def triggers(text: str) -> dict[str, list[str]]:
    """The keys of the top-level `on:` block, each with its lines."""
    lines = text.splitlines()
    start = lines.index("on:") + 1
    found: dict[str, list[str]] = {}
    current = None
    for line in lines[start:]:
        if line and not line.startswith((" ", "#")):
            break
        match = re.match(r"^  ([a-z_]+):", line)
        if match:
            current = match.group(1)
            found[current] = [line]
        elif current is not None:
            found[current].append(line)
    return found


def top_level(text: str, key: str) -> dict[str, str]:
    """A top-level mapping's scalar entries (`concurrency:`), by key."""
    lines = text.splitlines()
    start = lines.index(f"{key}:") + 1
    found = {}
    for line in lines[start:]:
        if line and not line.startswith((" ", "#")):
            break
        match = re.match(r"^  ([a-z-]+):\s*(.*)$", line)
        if match:
            found[match.group(1)] = match.group(2)
    return found


# --- a small evaluator of GitHub's expression syntax: literals, dotted names, ==, !=, &&, ||, () ---

TOKEN = re.compile(r"\s*(?:('(?:[^']|'')*')|(==|!=|&&|\|\||\(|\))|([A-Za-z_][A-Za-z0-9_.-]*))")


def tokens(expr: str) -> list[tuple[str, str]]:
    out, at = [], 0
    while at < len(expr.rstrip()):
        match = TOKEN.match(expr, at)
        if not match or match.end() == at:
            raise ValueError(f"cannot read {expr[at:]!r}")
        string, op, name = match.groups()
        out.append(("str", string[1:-1].replace("''", "'")) if string else ("op", op) if op else ("name", name))
        at = match.end()
    return out


def truthy(value: Any) -> bool:
    return value not in (None, False, 0, "")


def evaluate(expr: str, context: dict[str, Any]) -> Any:
    """`||` and `&&` return an operand, as GitHub's do; `==` compares strings without case."""
    toks = tokens(expr)
    pos = 0

    def peek() -> tuple[str, str] | None:
        return toks[pos] if pos < len(toks) else None

    def take() -> tuple[str, str]:
        nonlocal pos
        if pos >= len(toks):
            raise ValueError(f"{expr!r} ends early")
        pos += 1
        return toks[pos - 1]

    def primary() -> Any:
        kind, value = take()
        if kind == "str":
            return value
        if (kind, value) == ("op", "("):
            inner = either()
            if take() != ("op", ")"):
                raise ValueError("no closing parenthesis")
            return inner
        if kind == "name":
            if value in ("true", "false", "null"):
                return {"true": True, "false": False, "null": None}[value]
            current: Any = context
            for part in value.split("."):
                current = current.get(part) if isinstance(current, dict) else None
            return current
        raise ValueError(f"unexpected {value!r}")

    def comparison() -> Any:
        left = primary()
        while peek() in (("op", "=="), ("op", "!=")):
            op = take()[1]
            right = primary()
            same = (left.lower() == right.lower()) if isinstance(left, str) and isinstance(right, str) else left == right
            left = same if op == "==" else not same
        return left

    def both() -> Any:
        left = comparison()
        while peek() == ("op", "&&"):
            take()
            right = comparison()
            left = right if truthy(left) else left
        return left

    def either() -> Any:
        left = both()
        while peek() == ("op", "||"):
            take()
            right = both()
            left = left if truthy(left) else right
        return left

    result = either()
    if pos != len(toks):
        raise ValueError(f"left over in {expr!r}")
    return result


def render(template: str, context: dict[str, Any]) -> str:
    def one(match: re.Match[str]) -> str:
        value = evaluate(match.group(1), context)
        return "" if value is None else str(value).lower() if isinstance(value, bool) else str(value)

    return re.sub(r"\$\{\{(.*?)\}\}", one, template)


def event(name: str, **extra: Any) -> dict[str, Any]:
    ref = extra.pop("ref", "refs/heads/main")
    return {"github": {"workflow": "ci", "event_name": name, "ref": ref, "event": extra}}


PUSH = event("push")
PULL = event("pull_request", ref="refs/pull/2824/merge", pull_request={"number": 2824})
ENTRY_A = event("merge_group", ref=f"refs/heads/gh-readonly-queue/main/pr-2824-{BASE}",
                merge_group={"base_sha": BASE})
ENTRY_B = event("merge_group", ref=f"refs/heads/gh-readonly-queue/main/pr-2825-{BASE}",
                merge_group={"base_sha": BASE})


# --- the changes job's script ---

def paths_script(text: str) -> str:
    """The `run: |` block of the changes job's `paths` step, dedented."""
    lines = text.splitlines()
    step = next(i for i, line in enumerate(lines) if line.strip() == "- id: paths")
    run = next(i for i in range(step, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run]) - len(lines[run].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    width = min(len(line) - len(line.lstrip()) for line in body if line.strip())
    return "\n".join(line[width:] for line in body) + "\n"


FAKE_GIT = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_LOG"
case "$1" in
  fetch) exit "${FAKE_FETCH:-0}" ;;
  diff) printf '%s' "$FAKE_FILES"; exit "${FAKE_DIFF:-0}" ;;
esac
exit 1
"""


class Triggers(unittest.TestCase):
    def test_ci_runs_on_the_merge_queue(self) -> None:
        on = triggers(CI.read_text(encoding="utf-8"))
        self.assertEqual(set(on), {"push", "pull_request", "merge_group"})
        self.assertIn("    types: [checks_requested]", on["merge_group"])

    def test_audit_and_ktw_lint_stay_out_of_the_queue(self) -> None:
        for name in NOT_IN_QUEUE:
            with self.subTest(name):
                text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
                self.assertNotIn("merge_group", triggers(text))
                self.assertNotIn("merge_group", text)

    def test_triggers_reads_the_on_block(self) -> None:
        text = "name: x\non:\n  push:\n    branches: [main]\n  merge_group:\n    types: [checks_requested]\njobs:\n"
        self.assertEqual(set(triggers(text)), {"push", "merge_group"})


class Concurrency(unittest.TestCase):
    def setUp(self) -> None:
        self.block = top_level(CI.read_text(encoding="utf-8"), "concurrency")

    def test_push_and_pull_request_keep_their_group(self) -> None:
        for context, want in ((PUSH, "ci-main"), (PULL, "ci-2824")):
            with self.subTest(context["github"]["event_name"]):
                self.assertEqual(render(OLD_GROUP, context), want)
                self.assertEqual(render(self.block["group"], context), want)

    def test_each_queue_entry_has_a_group_of_its_own(self) -> None:
        a, b = render(self.block["group"], ENTRY_A), render(self.block["group"], ENTRY_B)
        self.assertNotEqual(a, b)
        self.assertNotIn(a, {"ci-main", "ci-2824", "ci-"})
        self.assertEqual(a, f"ci-refs/heads/gh-readonly-queue/main/pr-2824-{BASE}")

    def test_only_a_pull_request_cancels_in_progress(self) -> None:
        cancel = self.block["cancel-in-progress"]
        for context, want in ((PUSH, "false"), (PULL, "true"), (ENTRY_A, "false")):
            with self.subTest(context["github"]["event_name"]):
                self.assertEqual(render(cancel, context), want)

    def test_the_evaluator(self) -> None:
        context = {"a": {"b": "x", "n": 3, "e": ""}}
        for expr, want in (
            ("a.b == 'X'", True),
            ("a.b != 'x'", False),
            ("a.e || 'd'", "d"),
            ("a.missing || a.n", 3),
            ("a.b == 'y' && 'p' || 'q'", "q"),
            ("a.b == 'x' && 'p' || 'q'", "p"),
            ("('it''s')", "it's"),
        ):
            with self.subTest(expr):
                self.assertEqual(evaluate(expr, context), want)
        with self.assertRaises(ValueError):
            evaluate("a.b ==", context)


class SelfHosted(unittest.TestCase):
    def test_the_database_jobs_go_to_the_machines_for_a_push_only(self) -> None:
        bodies = workflows.jobs(CI.read_text(encoding="utf-8"))
        for job in ("hub-sqlite", "hub-postgresql"):
            with self.subTest(job):
                runs_on = next(line for line in bodies[job] if line.startswith("    runs-on:"))
                self.assertIn("github.event_name == 'push')", runs_on)
                self.assertNotIn("merge_group", runs_on)
                self.assertIn("self-hosted", runs_on)
                for context, hosted in ((PUSH, False), (PULL, True), (ENTRY_A, True)):
                    got = render_runs_on(runs_on.split(":", 1)[1].strip(), context, "maity-hub", "")
                    self.assertEqual(got == "ubuntu-latest", hosted, (job, context["github"]["event_name"], got))


def render_runs_on(template: str, context: dict[str, Any], label: str, types: str) -> str:
    """The database jobs' runs-on for a runner label and HUB_RUNNER_TYPES. The functions in it
    (contains, format, fromJSON), which the evaluator does not read, are replaced by their values
    first; what is left, the event test included, is evaluated."""

    def reduce(match: re.Match[str]) -> str:
        expr = match.group(1)
        expr = re.sub(
            r"contains\(format\(' \{0\} ', vars\.HUB_RUNNER_TYPES \|\| '([a-z ]+)'\), ' ([a-z]+) '\)",
            lambda m: "true" if f" {m.group(2)} " in f" {types or m.group(1)} " else "false",
            expr,
        )
        expr = re.sub(r"fromJSON\(format\('\[\"self-hosted\",\"\{0\}-[a-z]+\"\]', vars\.HUB_RUNNER_LABEL\)\)",
                      "'self-hosted'", expr)
        expr = expr.replace("vars.HUB_RUNNER_LABEL != ''", "true" if label else "false")
        if "(" in expr.replace("(true", "").replace("(false", ""):
            raise ValueError(f"runs-on has a function this test does not reduce: {expr}")
        return "${{" + expr + "}}"

    return render(re.sub(r"\$\{\{(.*?)\}\}", reduce, template), context)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class ChangesScript(unittest.TestCase):
    def run_script(self, name: str, base: str = BASE, files: str = "", fetch: int = 0, diff: int = 0) -> tuple[int, dict[str, str], list[str]]:
        script = paths_script(CI.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp, "bin")
            bin_dir.mkdir()
            git = bin_dir / "git"
            git.write_text(FAKE_GIT, encoding="utf-8")
            git.chmod(0o755)
            (Path(tmp) / "paths.sh").write_text(script, encoding="utf-8")
            out, log = Path(tmp, "out"), Path(tmp, "log")
            out.touch()
            log.touch()
            env = {
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "EVENT": name, "BASE_SHA": base, "GITHUB_OUTPUT": str(out), "FAKE_LOG": str(log),
                "FAKE_FILES": files, "FAKE_FETCH": str(fetch), "FAKE_DIFF": str(diff),
            }
            # GitHub's `shell: bash`: bash --noprofile --norc -eo pipefail {0}
            done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(Path(tmp) / "paths.sh")],
                                  env=env, capture_output=True, text=True, check=False)
            outputs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
            return done.returncode, outputs, log.read_text(encoding="utf-8").splitlines()

    def everything(self, outputs: dict[str, str]) -> None:
        self.assertEqual(outputs, {part: "true" for part in PARTS})

    def test_a_queue_entry_diffs_the_group_against_its_base(self) -> None:
        code, outputs, calls = self.run_script("merge_group", files="docs/api.md\n")
        self.assertEqual(code, 0)
        self.assertEqual(calls, [f"fetch --quiet --no-tags --depth=1 origin {BASE}", f"diff --name-only {BASE} HEAD"])
        self.assertEqual({p for p, v in outputs.items() if v == "true"}, {"web", "contract"})
        self.assertEqual(set(outputs), set(PARTS))

    def test_a_failed_fetch_runs_everything(self) -> None:
        code, outputs, calls = self.run_script("merge_group", files="docs/api.md\n", fetch=128)
        self.assertEqual(code, 0)
        self.everything(outputs)
        self.assertEqual(len(calls), 1)

    def test_a_failed_diff_runs_everything(self) -> None:
        code, outputs, _ = self.run_script("merge_group", files="docs/api.md\n", diff=128)
        self.assertEqual(code, 0)
        self.everything(outputs)

    def test_no_base_runs_everything_without_git(self) -> None:
        for base in ("", "not-a-sha", BASE[:-1], BASE.upper()):
            with self.subTest(base=base):
                code, outputs, calls = self.run_script("merge_group", base=base, files="docs/api.md\n")
                self.assertEqual(code, 0)
                self.everything(outputs)
                self.assertEqual(calls, [])

    def test_a_pull_request_still_diffs_its_merge_commit(self) -> None:
        code, outputs, calls = self.run_script("pull_request", base="", files="cli/src/maity/ghpr.py\n")
        self.assertEqual(code, 0)
        self.assertEqual(calls, ["diff --name-only HEAD^1 HEAD"])
        self.assertEqual({p for p, v in outputs.items() if v == "true"}, {"join", "e2e", "cli"})

    def test_a_push_runs_everything(self) -> None:
        code, outputs, calls = self.run_script("push", base="")
        self.assertEqual(code, 0)
        self.everything(outputs)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
