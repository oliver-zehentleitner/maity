"""Tests for release_notes.py: made-up trees in memory, and the repository's own files for
0.1.5 compared with the published release (fixtures/release_notes/v0.1.5.md). No network, no git."""

from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from pathlib import Path

import release_notes as rn

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "release_notes" / "v0.1.5.md"
BLOB = "https://github.com/oliver-zehentleitner/maity/blob"


class Fake:
    """Files per ref and a tag list, as release_notes.Git answers them."""

    def __init__(self, trees: dict[str, dict[str, str]]):
        self.trees = trees

    def read(self, ref, path):
        return self.trees.get(ref, {}).get(path)

    def names(self, ref, folder):
        prefix = folder + "/"
        return [p[len(prefix) :] for p in self.trees.get(ref, {}) if p.startswith(prefix)]

    def tags(self, prefix):
        return [ref for ref in self.trees if ref.startswith(prefix)]


class WorkTree:
    """The checkout's own files for every ref; the tags are the ones given."""

    def __init__(self, tags=()):
        self._tags = list(tags)

    def read(self, ref, path):
        file = ROOT / path
        return file.read_text(encoding="utf-8") if file.is_file() else None

    def names(self, ref, folder):
        return sorted(p.name for p in (ROOT / folder).iterdir() if p.is_file())

    def tags(self, prefix):
        return [t for t in self._tags if t.startswith(prefix)]


def run(argv, source):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = rn.main(argv, source=source)
    return code, out.getvalue()


def headings(text):
    return [line for line in text.splitlines() if line.startswith("## ")]


def links(text):
    return re.findall(r"\]\((https://[^)\s]+)\)", text)


def section(text, heading):
    """The lines under a `## ` heading, up to the next one."""
    lines = text.splitlines()
    start = lines.index(heading) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start:end]


def bold_points(lines):
    return [re.match(r"- \*\*(.+?)\*\*", x).group(1).rstrip(".:") for x in lines if x.startswith("- **")]


CHANGELOG = """# Changelog

## [Unreleased]

## [0.1.2] - 2026-12-01

### Added

- cli: the second change,
  over two lines.
- hub: a hub change.

## [0.1.1] - 2026-11-20

### Fixed

- runner: the first change.
- web: a page change.
"""

UPGRADE = """# Upgrading to 0.1.2

From 0.1.1. 0.1.2 brings everything merged since 0.1.1: 7 pull requests. It
has 2 migrations. The chart goes to 0.2.9 with `appVersion` 0.1.2. The hub
names CLI 0.1.1 as the newest CLI.

Two points change a running hub without a setting. Read them first:

- **A first point.** More text
  on a second line.
- **A second point** (#1).

Runners are a separate package.

## Before you upgrade

- **Not a point of the list above.**
"""

WHATS_NEW = json.dumps({"releases": {"0.1.2": {"en": ["One thing.", "Another thing."]}}})


def hub_tree(**extra):
    files = {
        "CHANGELOG.md": CHANGELOG,
        "docs/upgrade/0.1.2.md": UPGRADE,
        "web/whats-new.json": WHATS_NEW,
    }
    files.update(extra)
    return Fake({"v0.1.2": files})


class Verbatim(unittest.TestCase):
    def test_a_release_body_at_the_tag_is_printed_unchanged(self):
        body = "maity hub 0.1.2\n\nWritten by hand, *as is*.\n\n## Anything\n"
        code, out = run(["hub", "0.1.2"], hub_tree(**{"docs/upgrade/0.1.2.release.md": body}))
        self.assertEqual(code, 0)
        self.assertEqual(out, body)

    def test_the_body_is_read_at_the_tag_not_elsewhere(self):
        tree = hub_tree()
        tree.trees["HEAD"] = {"docs/upgrade/0.1.2.release.md": "not this\n"}
        _, out = run(["hub", "0.1.2"], tree)
        self.assertNotIn("not this", out)
        self.assertEqual(headings(out)[0], "## What's new")


class Generated(unittest.TestCase):
    def notes(self, tree=None):
        code, out = run(["hub", "0.1.2"], tree or hub_tree())
        self.assertEqual(code, 0)
        return out

    def test_the_frame(self):
        out = self.notes()
        self.assertEqual(out.splitlines()[0], "maity hub 0.1.2: everything merged since 0.1.1, 7 pull requests.")
        self.assertEqual(headings(out), ["## What's new", "## Before you upgrade", "## Get it"])
        self.assertEqual(
            links(out),
            [
                f"{BLOB}/v0.1.2/docs/upgrade/0.1.2.md",
                f"{BLOB}/v0.1.2/CHANGELOG.md#012---2026-12-01",
            ],
        )

    def test_whats_new_is_the_json_lines(self):
        self.assertEqual(section(self.notes(), "## What's new"), ["", "- One thing.", "- Another thing.", ""])

    def test_the_points_and_the_counts_come_from_the_upgrade_page(self):
        lines = section(self.notes(), "## Before you upgrade")
        self.assertIn("Two points change a running hub without a setting:", lines)
        self.assertEqual(bold_points(lines), ["A first point", "A second point"])
        self.assertIn(
            "The release has 2 migrations. The chart goes to 0.2.9. The hub names CLI 0.1.1 as the newest CLI.",
            lines,
        )

    def test_get_it_names_pypi_and_the_image_of_the_same_tag(self):
        lines = section(self.notes(), "## Get it")
        self.assertIn("`pip install maity-hub==0.1.2`", lines[1])
        self.assertIn("https://pypi.org/project/maity-hub/0.1.2/", lines[1])
        self.assertIn("`ghcr.io/oliver-zehentleitner/maity-hub:0.1.2`, built from the same tag", lines[2])

    def test_a_page_without_counts_or_points_keeps_the_link_alone(self):
        page = "# Upgrading to 0.1.2\n\nA patch release.\n\n## Before you upgrade\n\n- **Dump.**\n"
        out = self.notes(hub_tree(**{"docs/upgrade/0.1.2.md": page}))
        self.assertEqual(out.splitlines()[0], "maity hub 0.1.2, released 2026-12-01.")
        lines = [x for x in section(out, "## Before you upgrade") if x]
        self.assertEqual(
            lines,
            [f"**Read the upgrade guide first:** [docs/upgrade/0.1.2.md]({BLOB}/v0.1.2/docs/upgrade/0.1.2.md)"],
        )

    def test_no_migration_is_said_so(self):
        page = UPGRADE.replace("It\nhas 2 migrations.", "No migration.")
        out = self.notes(hub_tree(**{"docs/upgrade/0.1.2.md": page}))
        self.assertIn("The release has no migration.", out)

    def test_a_missing_source_leaves_its_part_out(self):
        tree = hub_tree()
        del tree.trees["v0.1.2"]["docs/upgrade/0.1.2.md"]
        del tree.trees["v0.1.2"]["web/whats-new.json"]
        out = self.notes(tree)
        self.assertEqual(headings(out), ["## Get it"])
        self.assertEqual(links(out), [f"{BLOB}/v0.1.2/CHANGELOG.md#012---2026-12-01"])

    def test_whats_new_falls_back_to_the_checkout(self):
        tree = hub_tree()
        del tree.trees["v0.1.2"]["web/whats-new.json"]
        tree.trees["HEAD"] = {"web/whats-new.json": WHATS_NEW}
        self.assertIn("- One thing.", self.notes(tree))

    def test_the_repo_option_changes_the_links(self):
        _, out = run(["hub", "0.1.2", "--repo", "someone/fork"], hub_tree())
        self.assertTrue(all(x.startswith("https://github.com/someone/fork/blob/v0.1.2/") for x in links(out)))

    def test_a_tag_that_is_not_fetched_is_an_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = run(["hub", "0.1.9"], hub_tree())
        self.assertEqual((code, out), (1, ""))
        self.assertIn("v0.1.9", err.getvalue())


class Golden(unittest.TestCase):
    """The repository's 0.1.5 sources against the body published by hand: the structure, not the words."""

    @classmethod
    def setUpClass(cls):
        cls.golden = GOLDEN.read_text(encoding="utf-8")
        code, cls.made = run(["hub", "0.1.5", "--ref", "v0.1.5"], WorkTree())
        assert code == 0

    def test_the_headings_in_order(self):
        self.assertEqual(headings(self.made), headings(self.golden))

    def test_the_link_targets(self):
        self.assertEqual(links(self.made), links(self.golden))

    def test_the_title_line(self):
        self.assertEqual(self.made.splitlines()[0], self.golden.splitlines()[0])

    def test_whats_new_comes_from_the_json(self):
        data = json.loads((ROOT / "web" / "whats-new.json").read_text(encoding="utf-8"))
        expected = [f"- {x}" for x in data["releases"]["0.1.5"]["en"]]
        made = [x for x in section(self.made, "## What's new") if x.startswith("- ")]
        self.assertEqual(made, expected)

    def test_the_points_match_the_published_ones(self):
        made = bold_points(section(self.made, "## Before you upgrade"))
        golden = bold_points(section(self.golden, "## Before you upgrade"))
        self.assertEqual(len(made), len(golden))
        for mine, theirs in zip(made, golden):
            self.assertTrue(mine.startswith(theirs), (mine, theirs))

    def test_the_counts_match_the_published_ones(self):
        for fact in ("14 migrations", "The chart goes to 0.2.12.", "names CLI 0.1.3 as the newest CLI."):
            self.assertIn(fact, self.made)
            self.assertIn(fact, self.golden)

    def test_get_it_names_the_same_package_and_image(self):
        for line in section(self.golden, "## Get it"):
            for code in re.findall(r"`[^`]+`", line):
                self.assertIn(code, self.made)


def cli_tree():
    a2 = {"CHANGELOG.md": "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- cli: old.\n- hub: old.\n"}
    a4 = {
        "CHANGELOG.md": "# Changelog\n\n## [Unreleased]\n\n## [0.1.0a2] - 2026-10-10\n\n### Added\n\n"
        "- cli: old.\n- hub: old.\n- hub, cli: both,\n  wrapped.\n- CLI runner: the runner.\n",
        "changelog.d/x.md": "### Fixed\n\n- cli: from a fragment.\n- web: no.\n",
        "changelog.d/README.md": "- cli: not a fragment.\n",
        "cli/runner/pyproject.toml": "[project]\n",
    }
    return Fake({"cli-v0.1.0a2": a2, "cli-v0.1.0a4": a4, "cli-v0.1.0a20": a4})


class Cli(unittest.TestCase):
    def test_only_the_new_cli_bullets(self):
        code, out = run(["cli", "0.1.0a4"], cli_tree())
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0], "maity CLI 0.1.0a4: the changes since 0.1.0a2.")
        self.assertEqual(
            [x for x in section(out, "## What's new") if x.startswith("- ")],
            ["- hub, cli: both, wrapped.", "- CLI runner: the runner.", "- cli: from a fragment."],
        )

    def test_get_it_names_both_packages_and_the_changelog(self):
        _, out = run(["cli", "0.1.0a4"], cli_tree())
        get_it = "\n".join(section(out, "## Get it"))
        self.assertIn("`pip install maity==0.1.0a4`", get_it)
        self.assertIn("https://pypi.org/project/maity-runner/0.1.0a4/", get_it)
        self.assertEqual(links(out), [f"{BLOB}/cli-v0.1.0a4/CHANGELOG.md"])

    def test_without_the_runner_package_only_the_cli(self):
        _, out = run(["cli", "0.1.0a2"], cli_tree())
        self.assertNotIn("runner", out)
        self.assertEqual(out.splitlines()[0], "maity CLI 0.1.0a2.")
        self.assertIn("- cli: old.", out)

    def test_the_previous_tag_is_by_version_not_by_name(self):
        # a20 sorts before a4 by name; by version a4 is the one before a20.
        _, out = run(["cli", "0.1.0a20"], cli_tree())
        self.assertIn("since 0.1.0a4", out.splitlines()[0])
        self.assertIn("No change for the CLI or the runner in the changelog since 0.1.0a4.", out)


class Helpers(unittest.TestCase):
    def test_versions_sort_as_pep_440(self):
        order = ["0.1.0a2", "0.1.0a4", "0.1.0a20", "0.1.0b1", "0.1.0rc1", "0.1.0", "0.1.1", "0.2.0"]
        self.assertEqual(sorted(reversed(order), key=rn.version_key), order)

    def test_github_anchor(self):
        self.assertEqual(rn.github_anchor("[0.1.5] - 2026-12-29"), "015---2026-12-29")
        self.assertEqual(rn.github_anchor("[0.1.0a4] - 2026-10-01"), "010a4---2026-10-01")

    def test_flags(self):
        cases = {
            ("hub", "0.1.5", False): "--latest",
            ("hub", "0.1.6a1", False): "--prerelease --latest=false",
            ("cli", "0.1.3", False): "--latest=false",
            ("cli", "0.1.0a4", False): "--prerelease --latest=false",
            ("hub", "0.1.5", True): "--latest=false",
        }
        for (kind, version, backfill), expected in cases.items():
            argv = [kind, version, "--part", "flags"] + (["--backfill"] if backfill else [])
            self.assertEqual(run(argv, None), (0, expected + "\n"), argv)

    def test_only_a_higher_final_hub_release_takes_the_latest_mark(self):
        cases = {
            "v0.1.5": "--latest=false",  # lower: a late or repeated run of 0.1.4
            "v0.1.4": "--latest=false",  # equal
            "v0.1.3": "--latest",  # higher
            "v0.1.10": "--latest=false",  # by version, not by string: 0.1.10 is higher
            "v0.1.4a1": "--latest",  # 0.1.4 is higher than its pre-release
            "": "--latest",  # no release yet
            "cli-v0.1.9": "--latest",  # not a hub tag
            "v0.1.x": "--latest=false",  # unreadable: fails closed
            "warning: something": "--latest=false",
        }
        for now, expected in cases.items():
            argv = ["hub", "0.1.4", "--part", "flags", "--latest-now", now]
            self.assertEqual(run(argv, None), (0, expected + "\n"), now)

    def test_a_version_it_cannot_read_is_never_higher(self):
        self.assertTrue(rn.not_higher("0.1", ""))
        self.assertTrue(rn.not_higher("0.1", "v0.1.4"))
        self.assertEqual(rn.flags("hub", "0.1", False, ""), ["--latest=false"])

    def test_links_in_code_spans_and_from_the_root_stay(self):
        text = "cli: [a](a.md), `[x](y.md)`, ``[z](`w`.md)``, [r](/docs/x.md) and [h](//host/x)."
        self.assertEqual(
            rn.absolute_links(text, "o/r", "cli-v1.0.0"),
            "cli: [a](https://github.com/o/r/blob/cli-v1.0.0/a.md), `[x](y.md)`,"
            " ``[z](`w`.md)``, [r](/docs/x.md) and [h](//host/x).",
        )

    def test_relative_links_in_cli_bullets_become_absolute_at_the_tag(self):
        tree = cli_tree()
        tree.trees["cli-v0.1.0a4"]["changelog.d/y.md"] = (
            "### Added\n\n- cli: see [the runner page](docs/runners.md#upgrading),"
            " [here](./cli/README.md), [a site](https://example.org/x) and [above](#top).\n"
        )
        _, out = run(["cli", "0.1.0a4"], tree)
        (line,) = [x for x in out.splitlines() if "the runner page" in x]
        self.assertEqual(
            line,
            f"- cli: see [the runner page]({BLOB}/cli-v0.1.0a4/docs/runners.md#upgrading),"
            f" [here]({BLOB}/cli-v0.1.0a4/cli/README.md), [a site](https://example.org/x)"
            " and [above](#top).",
        )

    def test_title(self):
        self.assertEqual(run(["hub", "0.1.5", "--part", "title"], None), (0, "maity hub 0.1.5\n"))
        self.assertEqual(run(["cli", "0.1.3", "--part", "title"], None), (0, "maity CLI 0.1.3\n"))

    def test_a_version_of_another_shape_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run(["hub", "v0.1.5", "--part", "title"], None)[0], 2)

    def test_the_git_listing_of_a_folder(self):
        class Listing(rn.Git):
            def _run(self, *args):
                return "tree v1:changelog.d/\n\nREADME.md\na.md\nsub/\n"

        self.assertEqual(Listing().names("v1", "changelog.d"), ["README.md", "a.md"])


if __name__ == "__main__":
    unittest.main()
