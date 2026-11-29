"""The MariaDB run's checkouts: every job runs a commit of main, never free text.

.github/workflows/hub-mariadb.yml runs on main's clock and on a start from ci, in the default
branch's context, and on the self-hosted runner when HUB_RUNNER_LABEL is set. The code it runs is
safe there only because every checkout is a commit of main (context/process.md, the entry on the
MariaDB run's checkouts): `decide` checks out the event's own commit, or for a hand start the sha
input after refusing one that is not on main, and every other job checks out decide's `sha`
output. This test holds those four lines to that, so a change to them fails here first.

Standard library only (the workflow is read as text, no YAML parser):
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "hub-mariadb.yml"

# A hand start: a dispatch that is not ci's own start on main. The same expression decides the
# checkout of `decide` and the HAND variable its script reads, so the two cannot disagree.
HAND = "github.event_name == 'workflow_dispatch' && !(inputs.trigger == 'ci' && github.ref == 'refs/heads/main')"
# The event's own commit, or the sha input outside ci's start on main. On a schedule and on ci's
# start inputs.sha is not used, so the ref is github.sha, the head of main.
DECIDE_REF = "${{ (!(inputs.trigger == 'ci' && github.ref == 'refs/heads/main') && inputs.sha) || github.sha }}"
DECIDED_SHA = "${{ needs.decide.outputs.sha }}"


def jobs(text: str) -> dict[str, str]:
    """Each job's block under `jobs:`, by name (two-space indent, as the workflow is written)."""
    body = text.split("\njobs:\n", 1)[1]
    out: dict[str, str] = {}
    name = None
    for line in body.splitlines():
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            name = m.group(1)
            out[name] = ""
        elif name is not None:
            out[name] += line + "\n"
    return out


def checkout_refs(block: str) -> list[str | None]:
    """The `ref:` of each actions/checkout step in a job's block (None where it names none)."""
    refs: list[str | None] = []
    for step in re.split(r"\n\s*- ", "\n" + block)[1:]:
        if not step.startswith("uses: actions/checkout@"):
            continue
        m = re.search(r"^\s*ref:\s*(.+?)\s*$", step, re.M)
        refs.append(m.group(1) if m else None)
    return refs


def script_of(block: str, step_id: str) -> str:
    """The `run: |` script of the step with that id, its lines unindented."""
    m = re.search(r"- id: " + re.escape(step_id) + r"\n(.*?)\n\s*run: \|\n(.*?)(?=\n  [A-Za-z0-9_-]+:\s*\n|\Z)",
                  block, re.S)
    assert m, "no step %r with a run script" % step_id
    return "\n".join(line.strip() for line in m.group(2).splitlines())


class MariadbCheckouts(unittest.TestCase):
    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.jobs = jobs(self.text)

    def test_decide_checks_out_the_event_commit_or_the_sha_input(self) -> None:
        self.assertEqual(checkout_refs(self.jobs["decide"]), [DECIDE_REF])

    def test_decide_reads_hand_with_the_same_expression(self) -> None:
        self.assertIn("HAND: ${{ " + HAND + " }}", self.jobs["decide"])
        self.assertIn("inputs.trigger == 'ci' && github.ref == 'refs/heads/main'", DECIDE_REF)

    def test_a_hand_start_off_main_stops_before_the_sha_is_output(self) -> None:
        script = script_of(self.jobs["decide"], "d")
        lines = script.splitlines()
        first = lines.index('sha="$(git rev-parse HEAD)"')
        guard = lines.index('if [ "$HAND" = true ]; then')
        fetch = lines.index("git fetch -q origin main")
        check = lines.index('if ! git merge-base --is-ancestor "$sha" origin/main; then')
        refuse = next(i for i, line in enumerate(lines) if i > check and line.endswith("exit 1"))
        out = lines.index('echo "sha=$sha" >> "$GITHUB_OUTPUT"')
        self.assertLess(first, guard)
        self.assertTrue(guard < fetch < check < refuse < out, "the main check must stop a hand start before sha is output")
        # sha is written once, and nothing reassigns it between the check and the output
        self.assertEqual(sum(1 for line in lines if re.match(r"^sha=", line)), 1)
        self.assertEqual(script.count("sha=$sha"), 1)

    def test_decide_outputs_the_checked_sha(self) -> None:
        self.assertIn("sha: ${{ steps.d.outputs.sha }}", self.jobs["decide"])

    def test_every_other_job_checks_out_the_decided_sha(self) -> None:
        others = {name: checkout_refs(block) for name, block in self.jobs.items() if name != "decide"}
        self.assertTrue(others, "no jobs besides decide")
        for name, refs in others.items():
            with self.subTest(job=name):
                if refs:
                    self.assertEqual(set(refs), {DECIDED_SHA}, name)
                    self.assertIn("needs: decide", self.jobs[name].replace("needs: [decide,", "needs: decide"))
        # the two suites at least check something out
        self.assertEqual(others["hub-mariadb"], [DECIDED_SHA])
        self.assertEqual(others["hub-mariadb-11-8"], [DECIDED_SHA])


if __name__ == "__main__":
    unittest.main()
