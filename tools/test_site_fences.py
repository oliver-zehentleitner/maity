"""Tests for tools/site_fences.py: the docs site's indented code fences. Standard library only.

python3 -m unittest discover -s tools -p 'test_site_fences.py'
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from site_fences import dedent_fences

REPO = Path(__file__).resolve().parent.parent
F = "```"  # a fence, kept out of this file's own lines
INDENTED_FENCE = re.compile(r"^[ \t]+(?:`{3,}|~{3,})", re.M)


class DedentFencesTest(unittest.TestCase):
    def moved(self, source: str, expected: str) -> None:
        self.assertNotEqual(source, expected, "the case moves nothing")
        self.assertEqual(dedent_fences(source), expected)
        self.assertEqual(dedent_fences(expected), expected)  # and a second pass changes nothing

    def kept(self, source: str) -> None:
        self.assertEqual(dedent_fences(source), source)

    def test_a_fence_under_a_numbered_step_moves_to_the_line_start_with_its_language(self):
        self.moved(
            f"1. Install:\n\n   {F}sh\n   sudo apt install pipx\n   {F}\n\n   Then go on.\n2. Next\n",
            f"1. Install:\n\n{F}sh\nsudo apt install pipx\n{F}\n\n   Then go on.\n2. Next\n",
        )

    def test_a_fence_under_a_bullet_moves_and_one_without_a_language_too(self):
        self.moved(
            f"- Item:\n\n  {F}\n  abi <abi/4.0>,\n\n  profile agy {{\n    userns,\n  }}\n  {F}\n\n  After.\n",
            f"- Item:\n\n{F}\nabi <abi/4.0>,\n\nprofile agy {{\n  userns,\n}}\n{F}\n\n  After.\n",
        )

    def test_a_fence_right_under_its_items_text_moves_without_a_blank_line(self):
        self.moved(f"1. Run:\n   {F}sh\n   cmd\n   {F}\n2. Next\n", f"1. Run:\n{F}sh\ncmd\n{F}\n2. Next\n")

    def test_a_fence_nested_deeper_moves_and_keeps_the_codes_own_indentation(self):
        self.moved(
            f"- Restore:\n  1. Scale down.\n  2. Run the block:\n     {F}sh\n     sh -eu -c '\n       ctx=$1\n"
            f"         deep\n     ' restore\n     {F}\n     Then check.\n  3. Next\n",
            f"- Restore:\n  1. Scale down.\n  2. Run the block:\n{F}sh\nsh -eu -c '\n  ctx=$1\n"
            f"    deep\n' restore\n{F}\n     Then check.\n  3. Next\n",
        )
        self.moved(
            f"- Top\n    - Sub:\n\n      {F}yaml\n      a:\n        b: 1\n      {F}\n",
            f"- Top\n    - Sub:\n\n{F}yaml\na:\n  b: 1\n{F}\n",
        )

    def test_a_here_document_and_blank_lines_keep_their_shape(self):
        self.moved(
            f"3. Write it:\n\n   {F}sh\n   cat > f <<'EOF'\n   [limits]\n\n     key = 1\n   \n   EOF\n   {F}\n",
            f"3. Write it:\n\n{F}sh\ncat > f <<'EOF'\n[limits]\n\n  key = 1\n\nEOF\n{F}\n",
        )

    def test_a_line_indented_less_than_its_fence_loses_only_the_spaces_it_has(self):
        self.moved(
            f"1. Step\n\n   {F}sh\n less\nnone\n   same\n     more\n   {F}\n",
            f"1. Step\n\n{F}sh\nless\nnone\nsame\n  more\n{F}\n",
        )

    def test_tilde_fences_and_long_fences(self):
        self.moved(f"- Item\n\n  ~~~sh\n  a\n  {F}\n  ~~~\n", f"- Item\n\n~~~sh\na\n{F}\n~~~\n")
        # A shorter run of the same character is code; the fence closes on one as long.
        self.moved(
            f"1. Step\n\n   `{F}markdown\n   {F}sh\n   cmd\n   {F}\n   `{F}\n",
            f"1. Step\n\n`{F}markdown\n{F}sh\ncmd\n{F}\n`{F}\n",
        )

    def test_a_longer_closing_fence_closes_and_is_written_as_the_opening_one(self):
        # CommonMark closes on a run at least as long; fenced_code only on the same fence.
        self.moved(f"1. Step\n\n   {F}sh\n   cmd\n   {F}``\n\n   After.\n", f"1. Step\n\n{F}sh\ncmd\n{F}\n\n   After.\n")

    def test_a_closing_fence_may_stand_up_to_three_columns_off(self):
        self.moved(f"1. Step\n\n   {F}sh\n   cmd\n     {F}\n", f"1. Step\n\n{F}sh\ncmd\n{F}\n")
        self.moved(f"1. Step\n\n   {F}sh\n   cmd\n  {F}\n", f"1. Step\n\n{F}sh\ncmd\n{F}\n")
        # Four columns more is code, not the closing fence.
        self.moved(f"1. Step\n\n   {F}\n       {F}\n   {F}\n", f"1. Step\n\n{F}\n    {F}\n{F}\n")

    def test_what_fenced_code_takes_after_a_fence_is_kept(self):
        for info in ("sh", "toml", " sh ", ".python", "c++", "{ .sh }", '{ .python hl_lines="1 2" }', 'python hl_lines="1 2"'):
            with self.subTest(info=info):
                self.moved(f"1. Step\n\n   {F}{info}\n   x\n   {F}\n", f"1. Step\n\n{F}{info}\nx\n{F}\n")

    def test_what_fenced_code_does_not_take_as_a_fence_is_left(self):
        self.kept(f"1. Step\n\n   {F}sh title here\n   cmd\n   {F}\n")
        self.kept(f"1. Step\n\n   {F}code{F} in a sentence\n   and {F}more{F}.\n")
        self.kept("1. Step\n\n   `` two `` and ~~struck~~\n")

    def test_fences_at_the_line_start_are_unchanged_byte_for_byte(self):
        self.kept(f"# T\n\n{F}sh\ncmd\n   indented\n{F}\n\ntext\n\n~~~\n{F}\n~~~\n\n`{F}md\n{F}sh\nx\n{F}\n`{F}\n")
        self.kept(f"{F}sh\ncmd\n{F}  \nno newline at the end")
        self.kept("")
        self.kept("no fence\n\n1. a list\n   with text\n")

    def test_a_fence_shown_inside_a_block_is_code(self):
        # A Markdown example in a longer fence, and one in a fence of the same length:
        # fenced_code closes that only at the line start, so the indented lines are its code.
        self.kept(f"`{F}markdown\n1. Step\n\n   {F}sh\n   cmd\n   {F}\n`{F}\n")
        self.kept(f"{F}markdown\n- item\n\n  {F}sh\n  cmd\n  {F}\n{F}\n")
        # Inside a moved block too: the inner lines lose the outer indentation, nothing more.
        self.moved(
            f"- Item\n\n  `{F}markdown\n  1. Step\n\n     {F}sh\n     cmd\n     {F}\n  `{F}\n",
            f"- Item\n\n`{F}markdown\n1. Step\n\n   {F}sh\n   cmd\n   {F}\n`{F}\n",
        )

    def test_an_indented_fence_that_never_closes_is_left_and_takes_no_later_fence(self):
        self.kept(f"1. Step\n\n   {F}sh\n   cmd\n\n2. Next\n")
        self.kept(f"1. Step\n\n   {F}sh\n   cmd\n\n2. Next\n\n{F}sh\nx\n{F}\n\n{F}\ny\n{F}\n")
        # The block after it is still read.
        self.moved(
            f"1. Step\n\n   {F}sh title\n   cmd\n\n2. Next\n\n   {F}sh\n   x\n   {F}\n",
            f"1. Step\n\n   {F}sh title\n   cmd\n\n2. Next\n\n{F}sh\nx\n{F}\n",
        )

    def test_four_columns_under_no_list_item_are_an_indented_code_block(self):
        self.kept(f"An example:\n\n    {F}sh\n    cmd\n    {F}\n\nText.\n")
        self.kept(f"- item\n\nParagraph.\n\n    {F}sh\n    cmd\n    {F}\n")
        self.kept(f"    {F}sh\n    cmd\n    {F}\n")

    def test_four_columns_under_a_list_item_move(self):
        self.moved(f"1.  Step\n\n    {F}sh\n    cmd\n    {F}\n", f"1.  Step\n\n{F}sh\ncmd\n{F}\n")
        self.moved(f"* Step\n  more text\n\n    {F}sh\n    cmd\n    {F}\n", f"* Step\n  more text\n\n{F}sh\ncmd\n{F}\n")
        self.moved(f"7) Step\n\n      {F}sh\n      cmd\n      {F}\n", f"7) Step\n\n{F}sh\ncmd\n{F}\n")

    def test_one_to_three_columns_move_under_no_list_item_too(self):
        for indent in (" ", "  ", "   "):
            with self.subTest(indent=indent):
                self.moved(f"Text:\n\n{indent}{F}sh\n{indent}cmd\n{indent}{F}\n", f"Text:\n\n{F}sh\ncmd\n{F}\n")

    def test_tabs_as_indentation(self):
        self.moved(f"- Item\n\n\t{F}sh\n\tcmd\n\t\tdeep\n\t{F}\n", f"- Item\n\n{F}sh\ncmd\n\tdeep\n{F}\n")
        self.kept(f"Text\n\n\t{F}sh\n\tcmd\n\t{F}\n")  # a tab is four columns: a code block under no list
        # A line that does not start with the fence's own indentation keeps what differs.
        self.moved(f"- Item\n\n\t{F}sh\n    spaces\n\t{F}\n", f"- Item\n\n{F}sh\n    spaces\n{F}\n")

    def test_crlf_line_ends_are_kept(self):
        self.moved(
            f"1. Step\r\n\r\n   {F}sh\r\n   cmd\r\n   {F}\r\n\r\n   After.\r\n",
            f"1. Step\r\n\r\n{F}sh\r\ncmd\r\n{F}\r\n\r\n   After.\r\n",
        )
        self.kept(f"{F}sh\r\ncmd\r\n{F}\r\n")

    def test_a_fence_in_a_block_quote_is_not_read(self):
        self.kept(f"> {F}sh\n> cmd\n> {F}\n")
        self.kept(f">   {F}sh\n>   cmd\n>   {F}\n")
        self.kept(f"- item\n\n  > {F}sh\n  > cmd\n  > {F}\n")

    def test_several_blocks_and_the_lines_around_them(self):
        self.moved(
            f"1. One:\n\n   {F}sh\n   a\n   {F}\n\n   {F}sh\n   b\n   {F}\n\n   Text `code` stays.\n\n{F}toml\nc\n{F}\n"
            f"2. Two\n   - sub\n\n     {F}\n     d\n     {F}\n",
            f"1. One:\n\n{F}sh\na\n{F}\n\n{F}sh\nb\n{F}\n\n   Text `code` stays.\n\n{F}toml\nc\n{F}\n"
            f"2. Two\n   - sub\n\n{F}\nd\n{F}\n",
        )


class TheDocsTest(unittest.TestCase):
    """The pages the site renders (docs/nav.yml), read as they are in the repository."""

    def pages(self) -> list[str]:
        return re.findall(r"\bsrc: ([\w./-]+\.md)", (REPO / "docs/nav.yml").read_text(encoding="utf-8"))

    def test_the_runner_guide_has_fences_under_its_steps_and_none_is_left_indented(self):
        source = (REPO / "docs/runners.md").read_text(encoding="utf-8")
        # The guide is written for GitHub: its steps' fences are indented, these among them.
        for block in (
            f"   {F}sh\n   sudo systemctl restart maity-runner\n   {F}\n",
            f"   {F}sh\n   systemctl status maity-runner\n   {F}\n",
            f"   {F}sh\n   journalctl -u maity-runner\n   {F}\n",
            f"   {F}sh\n   sudo journalctl -u maity-runner --no-pager\n   {F}\n",
            f"   {F}sh\n   pipx install maity-runner && pipx install maity\n   {F}\n",
            f"   {F}sh\n   maity-runner check\n   {F}\n",
            f"   {F}sh\n   maity-runner serve\n   {F}\n",
            f"   {F}sh\n   caffeinate -i maity-runner serve\n   {F}\n",
        ):
            self.assertIn("\n" + block, source)
            self.assertIn("\n" + block.replace("   ", ""), dedent_fences(source))
        moved = dedent_fences(source)
        self.assertGreater(len(INDENTED_FENCE.findall(source)), 40)
        self.assertEqual(INDENTED_FENCE.findall(moved), [])
        # Code indented inside a block keeps it: the AppArmor profile's line.
        self.assertIn(f"\n{F}\nabi <abi/4.0>,\ninclude <tunables/global>\n\nprofile agy /real/path/to/agy flags=(unconfined) {{\n  userns,\n}}\n{F}\n", moved)
        self.assertEqual(len(source.split("\n")), len(moved.split("\n")))
        # Every fence line of the guide is then one end of a block at the line start, as
        # fenced_code reads one (test_site_docs.py renders them).
        written = re.findall(rf"^({F})(\w*)\n(.*?)^\1$", moved, flags=re.M | re.S)
        self.assertEqual(len(re.findall(rf"^[ ]*{F}", source, flags=re.M)), 2 * len(written))
        self.assertIn((F, "sh", "sudo systemctl restart maity-runner\n"), written)
        self.assertIn((F, "toml", '[repositories."github.com/you/demo"]\npull_requests = true\nallow = ["make *"]         # placeholder: the commands of your checks\nnetwork = ["pypi.org"]     # placeholder: hosts those commands need\n'), written)

    def test_every_page_keeps_its_lines_and_loses_only_indentation(self):
        pages = self.pages()
        self.assertIn("docs/runners.md", pages)
        self.assertIn("cli/README.md", pages)
        changed = []
        for src in pages:
            source = (REPO / src).read_text(encoding="utf-8")
            moved = dedent_fences(source)
            before, after = source.split("\n"), moved.split("\n")
            self.assertEqual(len(before), len(after), src)
            for a, b in zip(before, after):
                if a != b:
                    # A changed line is the same line without leading spaces (a closing fence
                    # as long as its opening one, which every page's are).
                    self.assertEqual(a.lstrip(" \t"), b.lstrip(" \t"), src)
                    self.assertTrue(a.endswith(b), src)
            self.assertEqual(dedent_fences(moved), moved, src)
            if moved != source:
                changed.append(src)
        # The pages with a fence under a list item when this was written; a page may join.
        for src in ("docs/getting-started.md", "docs/install/quickstart.md", "docs/install/README.md", "docs/runners.md", "docs/api.md"):
            self.assertIn(src, changed)

    def test_the_other_pages_blocks_under_list_items(self):
        for src, lines in (
            ("docs/getting-started.md", f"{F}sh\npython3 -m venv ~/.local/share/maity-venv && "),
            ("docs/install/quickstart.md", f"{F}sh\npython3 -m venv ~/.local/share/maity-venv && "),
            ("docs/install/README.md", f"{F}sh\nMAITY_DATABASE_URL=sqlite:////srv/maity/maity-hub.db\n"),
            ("docs/install/README.md", f"{F}sh\nsh -eu -c '\n  ctx=$1\n  k() {{ kubectl --context \"$ctx\" -n maity \"$@\"; }}\n"),
            ("docs/api.md", f"{F}markdown\nImported from https://github.com/oliver-zehentleitner/maity/issues/41\n"),
        ):
            with self.subTest(src=src):
                source = (REPO / src).read_text(encoding="utf-8")
                self.assertNotIn("\n" + lines, source)
                self.assertIn("\n" + lines, dedent_fences(source))


if __name__ == "__main__":
    unittest.main()
