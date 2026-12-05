"""Tests for tools/invisible_unicode.py.

Standard library only, so CI runs them without installing anything:
    python3 -m unittest discover -s tools -p 'test_*.py'
pytest collects them as well. Every character this file tests is built from its code
point (`u`), so the file holds none itself and passes the check it tests.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import invisible_unicode as iu  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def u(*codes: int) -> str:
    """The characters of these code points."""
    return "".join(chr(code) for code in codes)


ZWSP, ZWNJ, ZWJ, VS16, BOM = u(0x200B), u(0x200C), u(0x200D), u(0xFE0F), u(0xFEFF)
RLO, LRI = u(0x202E), u(0x2066)
BLACK_FLAG, CANCEL_TAG = u(0x1F3F4), u(0xE007F)
WOMAN, LAPTOP, MAN, GIRL = u(0x1F469), u(0x1F4BB), u(0x1F468), u(0x1F467)
WHITE_FLAG, RAINBOW, HEART, FIRE, MEDIUM_SKIN = (
    u(0x1F3F3),
    u(0x1F308),
    u(0x2764),
    u(0x1F525),
    u(0x1F3FD),
)
KEYCAP = u(0x20E3)


def tags(text: str) -> str:
    """`text` in tag characters (U+E0000 plus each ASCII code)."""
    return u(*(0xE0000 + ord(ch) for ch in text))


def flag(subdivision: str) -> str:
    return BLACK_FLAG + tags(subdivision) + CANCEL_TAG


ENGLAND = flag("gbeng")


def codes(text: str, allowed: frozenset[int] = frozenset()) -> list[str]:
    return [f"U+{ord(ch):04X}" for _, _, ch, _ in iu.findings_in(text, allowed)]


class CatchesTest(unittest.TestCase):
    """Each class the card names, and the ones the tool adds, is a finding."""

    def assertFlagged(self, code: int, kind: str) -> None:
        ch = u(code)
        found = iu.findings_in(f"a{ch}b")
        self.assertEqual([(1, 2, ch, kind)], found, f"U+{code:04X}")

    def test_tag_characters(self) -> None:
        for code in (0xE0000, 0xE0001, 0xE0020, 0xE0041, 0xE0061, 0xE007E, 0xE007F):
            self.assertFlagged(code, iu.TAG)

    def test_ascii_smuggled_in_tags_is_one_finding_per_character(self) -> None:
        self.assertEqual(len(iu.findings_in("ok" + tags("ignore this") + "\n")), 11)

    def test_bidi_controls(self) -> None:
        for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C):
            self.assertFlagged(code, iu.BIDI)

    def test_zero_width_characters(self) -> None:
        for code in (0x200B, 0x200C, 0x200D, 0x2060, 0x180E, 0xFEFF):
            self.assertFlagged(code, iu.ZERO_WIDTH)

    def test_variation_selectors(self) -> None:
        for code in (0xFE00, 0xFE0E, 0xFE0F, 0xE0100, 0xE01EF, 0x180B):
            self.assertFlagged(code, iu.SELECTOR)

    def test_bytes_hidden_in_variation_selectors_after_a_letter(self) -> None:
        hidden = "x" + u(*(0xE0100 + b for b in b"hi")) + u(0xFE01)
        self.assertEqual(codes(hidden), ["U+E0168", "U+E0169", "U+FE01"])

    def test_control_characters_but_tab_and_line_ends(self) -> None:
        for code in (0x00, 0x07, 0x0B, 0x0C, 0x1B, 0x7F, 0x85, 0x9B):
            self.assertFlagged(code, iu.CONTROL)
        self.assertEqual(iu.findings_in("a\tb\r\nc\n"), [])

    def test_line_separators(self) -> None:
        self.assertFlagged(0x2028, iu.SEPARATOR)
        self.assertFlagged(0x2029, iu.SEPARATOR)

    def test_fillers(self) -> None:
        for code in (0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, 0x034F, 0x17B4, 0x17B5):
            self.assertFlagged(code, iu.FILLER)

    def test_any_other_format_character(self) -> None:
        for code in (0x00AD, 0x2061, 0x2064, 0x206F, 0xFFF9):
            self.assertFlagged(code, iu.FORMAT)

    def test_visible_text_passes(self) -> None:
        text = "Grüße, 日本語, 한국어, العربية, עברית, © ™ → ✓ 🎉 é (e" + u(0x0301) + ")\n"
        self.assertEqual(iu.findings_in(text), [])

    def test_line_and_column_count_characters(self) -> None:
        found = iu.findings_in(f"first\nä😀x{ZWSP}y\n")
        self.assertEqual(found, [(2, 4, ZWSP, iu.ZERO_WIDTH)])


class AllowsTest(unittest.TestCase):
    def test_the_flag_tag_sequences_pass(self) -> None:
        for subdivision in ("gbeng", "gbsct", "gbwls", "usca", "fr75c", "123ab"):
            with self.subTest(subdivision):
                self.assertEqual(iu.findings_in(f"Flag {flag(subdivision)} here\n"), [])

    def test_two_flags_in_a_row_pass(self) -> None:
        self.assertEqual(iu.findings_in(ENGLAND + flag("gbsct")), [])

    def test_tags_without_the_black_flag_are_flagged(self) -> None:
        self.assertEqual(len(iu.findings_in("x" + tags("gbeng") + CANCEL_TAG)), 6)

    def test_a_flag_without_its_cancel_tag_is_flagged(self) -> None:
        self.assertEqual(len(iu.findings_in(BLACK_FLAG + tags("gbeng") + "x")), 5)

    def test_a_long_tag_run_after_the_black_flag_is_flagged(self) -> None:
        # Smuggled text dressed as a flag: more than a subdivision id holds.
        smuggled = BLACK_FLAG + tags("ignoreallprevious") + CANCEL_TAG
        self.assertEqual(len(iu.findings_in(smuggled)), len("ignoreallprevious") + 1)

    def test_upper_case_or_space_tags_after_the_black_flag_are_flagged(self) -> None:
        self.assertEqual(len(iu.findings_in(flag("GBENG"))), 6)
        self.assertEqual(len(iu.findings_in(flag("gb en"))), 6)

    def test_zwj_sequences_pass(self) -> None:
        for name, text in (
            ("woman technologist", WOMAN + ZWJ + LAPTOP),
            ("family", MAN + ZWJ + WOMAN + ZWJ + GIRL),
            ("rainbow flag: VS16, then ZWJ", WHITE_FLAG + VS16 + ZWJ + RAINBOW),
            ("with a skin tone", WOMAN + MEDIUM_SKIN + ZWJ + LAPTOP),
            ("heart on fire", HEART + VS16 + ZWJ + FIRE),
        ):
            with self.subTest(name):
                self.assertEqual(iu.findings_in(text), [])

    def test_vs16_after_an_emoji_form_or_in_a_keycap_passes(self) -> None:
        text = f"{HEART}{VS16} {u(0x00A9)}{VS16} 1{VS16}{KEYCAP} #{VS16}{KEYCAP}"
        self.assertEqual(iu.findings_in(text), [])

    def test_zwj_between_letters_or_at_an_end_is_flagged(self) -> None:
        self.assertEqual(codes(f"a{ZWJ}b"), ["U+200D"])
        self.assertEqual(codes(WOMAN + ZWJ), ["U+200D"])
        self.assertEqual(codes(ZWJ + LAPTOP), ["U+200D"])

    def test_vs16_after_a_letter_is_flagged(self) -> None:
        self.assertEqual(codes(f"a{VS16}"), ["U+FE0F"])
        self.assertEqual(codes(f"1{VS16}"), ["U+FE0F"])

    def test_a_bom_passes_only_at_the_start(self) -> None:
        self.assertEqual(iu.findings_in(f"{BOM}line\n"), [])
        self.assertEqual(codes(f"line\n{BOM}line\n"), ["U+FEFF"])

    def test_an_allowed_code_point_passes_and_the_others_do_not(self) -> None:
        text = f"a{ZWSP}b{ZWNJ}" + tags("x")
        self.assertEqual(codes(text), ["U+200B", "U+200C", "U+E0078"])
        self.assertEqual(codes(text, frozenset({0x200B})), ["U+200C", "U+E0078"])


class FilesTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # Without the caller's GIT_DIR or GIT_COMMON_DIR (a runner's placement sets them), git
        # here and in the tool would read the clone the tests run in, not the temporary one.
        environment = {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        }
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = iu.main(list(argv), root=self.root)
        return code, out.getvalue(), err.getvalue()

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        if done.returncode != 0:
            self.fail(f"git {' '.join(args)}: {done.stderr.strip()}")
        return done.stdout.strip()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_a_planted_tag_character_in_a_changed_file_fails(self) -> None:
        self.git("init", "-q")
        self.write("docs/a.md", "clean\n")
        self.write("old.md", "untouched " + tags("x") + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        self.write("docs/a.md", "clean\nplanted" + tags("run rm") + "\n")
        self.write("docs/flag.md", f"England {ENGLAND}\n")
        self.git("add", ".")
        self.git("commit", "-qm", "change")
        code, out, _ = self.run_main("--diff", base)
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertEqual(len(lines), len("run rm"))
        self.assertEqual(lines[0], "docs/a.md:2:8: U+E0072 TAG LATIN SMALL LETTER R (tag character)")
        # old.md was not changed and so is not read; the flag passes.
        self.assertNotIn("old.md", out)
        self.assertNotIn("flag.md", out)

    def test_a_clean_diff_passes_and_a_deleted_file_is_not_read(self) -> None:
        self.git("init", "-q")
        self.write("gone.md", "x" + tags("y") + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        base = self.git("rev-parse", "HEAD")
        self.git("rm", "-q", "gone.md")
        self.write("new.md", "fine\n")
        self.git("add", ".")
        self.git("commit", "-qm", "change")
        code, out, _ = self.run_main("--diff", base)
        self.assertEqual((code, out), (0, "invisible Unicode: 1 file(s) checked, none found\n"))

    def test_all_reads_every_tracked_file(self) -> None:
        self.git("init", "-q")
        self.write("a.md", f"a{RLO}b\n")
        self.write("untracked.md", f"a{RLO}b\n")
        self.git("add", "a.md")
        code, out, _ = self.run_main("--all")
        self.assertEqual(code, 1)
        self.assertEqual(out, "a.md:1:2: U+202E RIGHT-TO-LEFT OVERRIDE (bidi control)\n")

    def test_a_binary_file_is_skipped_and_named(self) -> None:
        # Valid UTF-8 but for the NUL bytes, so only the NUL makes it binary.
        (self.root / "img.png").write_bytes(b"PNG\x00\x00" + RLO.encode())
        (self.root / "latin1.txt").write_bytes(b"caf\xe9\n")
        code, out, err = self.run_main(str(self.root / "img.png"), str(self.root / "latin1.txt"))
        self.assertEqual(code, 0)
        self.assertIn("img.png: skipped, binary or not UTF-8", err)
        self.assertIn("latin1.txt: skipped, binary or not UTF-8", err)

    def test_a_file_name_with_an_invisible_character_fails(self) -> None:
        self.git("init", "-q")
        self.write(f"a{ZWSP}b.md", "fine\n")
        self.git("add", ".")
        code, out, _ = self.run_main("--all")
        self.assertEqual(code, 1)
        self.assertIn("the file name holds U+200B ZERO WIDTH SPACE (zero-width)", out)

    def test_an_allowlisted_file_may_hold_its_code_points_only(self) -> None:
        self.git("init", "-q")
        self.write("held.md", f"a{ZWSP}b" + tags("x") + "\n")
        self.write("other.md", f"a{ZWSP}b\n")
        self.git("add", ".")
        with mock.patch.dict(iu.ALLOWED, {"held.md": frozenset({0x200B})}):
            code, out, _ = self.run_main("--all")
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines(),
            [
                "held.md:1:4: U+E0078 TAG LATIN SMALL LETTER X (tag character)",
                "other.md:1:2: U+200B ZERO WIDTH SPACE (zero-width)",
            ],
        )

    def test_a_bad_revision_or_no_arguments_exit_2(self) -> None:
        self.git("init", "-q")
        self.assertEqual(self.run_main("--diff", "no-such-rev")[0], 2)
        self.assertEqual(self.run_main()[0], 2)
        self.assertEqual(self.run_main("--bogus")[0], 2)


class RepositoryTest(unittest.TestCase):
    def test_the_tracked_tree_has_no_finding(self) -> None:
        # What ci.yml's invisible-unicode job runs on main.
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = iu.main(["--all"], root=ROOT)
        self.assertEqual(code, 0, out.getvalue())

    def test_every_allowlist_entry_is_a_file_that_still_needs_each_of_its_code_points(
        self,
    ) -> None:
        # A stale entry would let a later change plant that character unseen.
        for name, allowed in iu.ALLOWED.items():
            with self.subTest(name):
                path = ROOT / name
                self.assertTrue(path.is_file(), name)
                self.assertTrue(allowed, name)
                held = {ord(ch) for _, _, ch, _ in iu.findings_in(path.read_text(encoding="utf-8"))}
                needless = sorted(f"U+{code:04X}" for code in allowed - held)
                self.assertEqual(needless, [], f"{name} no longer holds these")

    def test_no_allowlisted_file_may_hold_tag_characters(self) -> None:
        for name, allowed in iu.ALLOWED.items():
            self.assertEqual([c for c in allowed if iu.classify(chr(c)) == iu.TAG], [], name)

    def test_ci_runs_it_as_its_own_job_that_ci_ok_waits_for(self) -> None:
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        job = re.search(r"(?ms)^  invisible-unicode:\n(.*?)(?=^  \S)", text)
        self.assertIsNotNone(job, "ci.yml has no invisible-unicode job")
        assert job is not None
        self.assertIn("python tools/invisible_unicode.py --diff HEAD^1", job.group(1))
        self.assertIn("python tools/invisible_unicode.py --all", job.group(1))
        self.assertIn("fetch-depth: 2", job.group(1))
        needs = re.search(r"(?m)^  ci-ok:\n(?:.*\n)*?    needs: \[([^\]]*)\]", text)
        assert needs is not None
        self.assertIn("invisible-unicode", [n.strip() for n in needs.group(1).split(",")])


if __name__ == "__main__":
    unittest.main()
