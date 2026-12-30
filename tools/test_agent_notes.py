"""Tests for tools/agent_notes.py, the hub's release list with its notes for agents.

Standard library only, so CI runs them without installing anything:
    python3 -m unittest discover -s tools -p 'test_*.py'
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_notes  # noqa: E402

CHANGELOG = """# Changelog

## [Unreleased]

- agents: not released yet, so in no release.

## [0.1.7] - 2027-01-12

### Added

- hub: something for the hub.
- agents: A resume after a hub update lists what changed
  for agents.

### Fixed

- cli: a fix.

- agents: The merge command merges only the approved head.

## [0.1.6] - 2026-12-30

### Changed

- web: nothing for agents.
- agents:without a space is no note.

## [0.1.0a13] - 2026-11-29

### Added

- agents: A pre-release is a release like any other.
"""


class BuildTest(unittest.TestCase):
    def test_every_release_newest_first_with_its_notes_in_the_sections_order(self) -> None:
        content, problems = agent_notes.build(CHANGELOG)
        self.assertEqual(problems, [])
        releases = content["releases"]
        assert isinstance(releases, list)
        self.assertEqual([r["version"] for r in releases], ["0.1.7", "0.1.6", "0.1.0a13"])
        self.assertEqual(
            releases[0]["notes"],
            [
                "A resume after a hub update lists what changed for agents.",
                "The merge command merges only the approved head.",
            ],
        )
        self.assertEqual(releases[1]["notes"], [])  # listed, though it has no note
        self.assertEqual(releases[2]["notes"], ["A pre-release is a release like any other."])
        self.assertEqual(releases[0]["date"], "2027-01-12")
        self.assertEqual(
            releases[0]["changes"],
            "https://github.com/oliver-zehentleitner/maity/blob/main/CHANGELOG.md"
            "#017---2027-01-12",
        )

    def test_a_note_longer_than_300_characters_or_empty_is_a_problem(self) -> None:
        long = "x" * 301
        text = f"## [0.1.0] - 2026-12-01\n\n### Added\n\n- agents: {long}\n- agents: \n"
        content, problems = agent_notes.build(text)
        self.assertEqual(len(problems), 2)
        self.assertIn("301 characters", problems[0])
        self.assertIn("without text", problems[1])
        self.assertEqual(
            agent_notes.build(f"## [0.1.0] - 2026-12-01\n\n- agents: {'x' * 300}\n")[1], []
        )

    def test_a_changelog_without_a_release_is_a_problem(self) -> None:
        self.assertTrue(agent_notes.build("# Changelog\n\n## [Unreleased]\n")[1])

    def test_a_version_with_two_release_headings_is_a_problem(self) -> None:
        text = (
            "## [0.1.1] - 2026-12-02\n\n- agents: newer.\n\n"
            "## [0.1.0] - 2026-12-01\n\n- agents: one.\n\n"
            "## [0.1.0] - 2026-11-30\n\n- agents: two.\n"
        )
        problems = agent_notes.build(text)[1]
        self.assertEqual(len(problems), 1)
        self.assertIn("CHANGELOG.md:9:", problems[0])
        self.assertIn("release 0.1.0", problems[0])
        self.assertIn("line 5", problems[0])

    def test_a_duplicate_version_fails_check_and_write(self) -> None:
        text = "## [0.1.0] - 2026-12-01\n\n## [0.1.0] - 2026-12-01\n"
        original = agent_notes.CHANGELOG
        written = agent_notes.TARGET.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            changelog = Path(directory) / "CHANGELOG.md"
            changelog.write_text(text, encoding="utf-8")
            agent_notes.CHANGELOG = changelog
            try:
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(agent_notes.main(["check"]), 1)
                    self.assertEqual(agent_notes.main(["write"]), 1)
            finally:
                agent_notes.CHANGELOG = original
        self.assertIn("release 0.1.0", err.getvalue())
        self.assertEqual(agent_notes.TARGET.read_bytes(), written)

    def test_lines_in_fenced_code_are_no_heading_and_no_note(self) -> None:
        text = (
            "## [0.1.1] - 2026-12-02\n\n"
            "- agents: before the fence\n"
            "  ```markdown\n"
            "  - agents: in a fence under the bullet.\n"
            "  ```\n"
            "- hub: an example.\n\n"
            "```\n"
            "## [0.1.0] - 2026-12-01\n"
            "- agents: in a backtick fence.\n"
            "~~~\n"
            "```\n\n"
            "~~~~\n"
            "## [0.0.9] - 2026-11-01\n"
            "~~~\n"
            "- agents: a shorter run does not close a tilde fence.\n"
            "~~~~\n\n"
            "- agents: after the fences.\n\n"
            "## [0.1.0] - 2026-12-01\n\n"
            "- agents: the real one.\n"
        )
        content, problems = agent_notes.build(text)
        self.assertEqual(problems, [])
        releases = content["releases"]
        assert isinstance(releases, list)
        self.assertEqual([r["version"] for r in releases], ["0.1.1", "0.1.0"])
        self.assertEqual(releases[0]["notes"], ["before the fence", "after the fences."])
        self.assertEqual(releases[1]["notes"], ["the real one."])

    def test_inline_code_that_starts_a_line_opens_no_fence(self) -> None:
        text = "## [0.1.0] - 2026-12-01\n\n```inline``` text\n\n- agents: still read.\n"
        content, problems = agent_notes.build(text)
        self.assertEqual(problems, [])
        releases = content["releases"]
        assert isinstance(releases, list)
        self.assertEqual(releases[0]["notes"], ["still read."])


class CurrentTest(unittest.TestCase):
    def test_the_hubs_file_is_the_current_build_of_the_changelog(self) -> None:
        content, problems = agent_notes.build(agent_notes.CHANGELOG.read_text(encoding="utf-8"))
        self.assertEqual(problems, [])
        self.assertEqual(
            agent_notes.TARGET.read_text(encoding="utf-8"),
            agent_notes.render(content),
            "run `python3 tools/agent_notes.py write`",
        )


if __name__ == "__main__":
    unittest.main()
