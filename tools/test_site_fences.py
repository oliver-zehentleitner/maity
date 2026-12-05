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
            f"    deep\n' restore\n{F}\nThen check.\n\n3. Next\n",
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
        # Still in the item (its content starts at column 3), left of the fence at column 5.
        self.moved(
            f"1. Step\n\n     {F}sh\n   less\n    more\n     same\n       deep\n     {F}\n",
            f"1. Step\n\n{F}sh\nless\nmore\nsame\n  deep\n{F}\n",
        )
        # In no list item the block has no end but its closing fence.
        self.moved(f"Text:\n\n  {F}sh\n less\nnone\n  same\n    more\n  {F}\n", f"Text:\n\n{F}sh\nless\nnone\nsame\n  more\n{F}\n")

    def test_a_line_left_of_the_items_content_ends_the_item_and_its_open_fence(self):
        # CommonMark ends a list item, and a fence open in it, at such a line: the fence has
        # no closing line then and is left. (Until review A3252 the search went on.)
        self.kept(f"1. Step\n\n   {F}sh\n less\n   same\n   {F}\n")
        self.kept(f"1. Step\n\n   {F}sh\n   cmd\nnone\n   {F}\n")
        self.kept(f"- Top\n  - Sub\n\n    {F}sh\n    cmd\n  back in Top\n    {F}\n")

    def test_a_fence_left_open_in_one_step_does_not_take_the_next_steps_fence(self):
        # Review A3252: step one's block held "2. Next", step two's opening fence and command.
        self.moved(
            f"1. One:\n\n   {F}sh\n   first\n\n2. Two:\n\n   {F}sh\n   second\n   {F}\n\n3. Three\n",
            f"1. One:\n\n   {F}sh\n   first\n\n2. Two:\n\n{F}sh\nsecond\n{F}\n\n3. Three\n",
        )
        self.moved(
            f"- One:\n\n     {F}sh\n     first\n\n- Two:\n\n     {F}sh\n     second\n     {F}\n",
            f"- One:\n\n     {F}sh\n     first\n\n- Two:\n\n{F}sh\nsecond\n{F}\n",
        )
        self.moved(
            f"- Top\n  1. One:\n     {F}sh\n     first\n  2. Two:\n     {F}sh\n     second\n     {F}\n",
            f"- Top\n  1. One:\n     {F}sh\n     first\n  2. Two:\n{F}sh\nsecond\n{F}\n",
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
        self.moved(f"1. Step\n\n     {F}sh\n     cmd\n   {F}\n", f"1. Step\n\n{F}sh\ncmd\n{F}\n")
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


class TheRestOfTheItemTest(unittest.TestCase):
    """After a block that stood four or more columns in, its list items' later lines move too:
    fenced_code makes the block a block of the page, and text that starts anew at four or more
    columns is an indented code block to Python-Markdown (review A3252)."""

    moved = DedentFencesTest.moved
    kept = DedentFencesTest.kept

    def paragraphs_are_not_code(self, text: str, *sentences: str) -> None:
        """Each sentence starts a line left of column 4, and so is no indented code block."""
        for sentence in sentences:
            self.assertRegex(text, rf"(?m)^[ ]{{0,3}}{re.escape(sentence)}", sentence)

    def test_the_shape_of_the_install_guides_restore_steps(self):
        source = (
            "- **Restore**, in this order:\n"
            "  so a shell restores nothing there:\n"
            "  1. Scale the hub to 0.\n"
            "  2. Decrypt the dump,\n"
            "     here must be 17 or later:\n"
            f"     {F}sh\n"
            "     sh -eu -c '\n"
            "       ctx=$1\n"
            "     ' restore\n"
            f"     {F}\n"
            "  3. Put the files back. The commands\n"
            "     are at the top of the file.\n"
            "  4. **Start the hub closed.** Run it\n"
            "     as one block:\n"
            f"     {F}sh\n"
            "     sh -eu -c '\n"
            "       closed=\"\n"
            "       import json\n"
            "           return True\n"
            "       \"\n"
            "     ' close\n"
            f"     {F}\n"
            "     `kubectl port-forward` is not pod traffic and arrives on loopback.\n"
            "     Check from outside that the public address no longer reaches the hub.\n"
            "  5. **Bring the access rules up to date**.\n"
            "  6. **Open the hub again:** as one block. It refuses a file that is\n"
            "     missing:\n"
            f"     {F}sh\n"
            "     rm \"$f\"\n"
            f"     {F}\n"
            "     Then check that the public address answers.\n"
            "- **Test a restore** once after setting up the key,\n"
            "  and after every new key.\n"
            "- **Upgrades** are a script.\n"
        )
        expected = (
            "- **Restore**, in this order:\n"
            "  so a shell restores nothing there:\n"
            "  1. Scale the hub to 0.\n"
            "  2. Decrypt the dump,\n"
            "     here must be 17 or later:\n"
            f"{F}sh\n"
            "sh -eu -c '\n"
            "  ctx=$1\n"
            "' restore\n"
            f"{F}\n"
            "3. Put the files back. The commands\n"
            "   are at the top of the file.\n"
            "4. **Start the hub closed.** Run it\n"
            "   as one block:\n"
            f"{F}sh\n"
            "sh -eu -c '\n"
            "  closed=\"\n"
            "  import json\n"
            "      return True\n"
            "  \"\n"
            "' close\n"
            f"{F}\n"
            "`kubectl port-forward` is not pod traffic and arrives on loopback.\n"
            "Check from outside that the public address no longer reaches the hub.\n"
            "\n"
            "5. **Bring the access rules up to date**.\n"
            "6. **Open the hub again:** as one block. It refuses a file that is\n"
            "   missing:\n"
            f"{F}sh\n"
            "rm \"$f\"\n"
            f"{F}\n"
            "Then check that the public address answers.\n"
            "\n"
            "- **Test a restore** once after setting up the key,\n"
            "  and after every new key.\n"
            "- **Upgrades** are a script.\n"
        )
        self.moved(source, expected)
        self.paragraphs_are_not_code(expected, "`kubectl port-forward` is not pod", "Check from outside", "Then check that")

    def test_text_after_a_blank_line_and_several_blocks_in_one_item(self):
        self.moved(
            f"1.  Step, before the block.\n\n    Still before.\n\n    {F}sh\n    one\n    {F}\n\n    Between the blocks.\n\n"
            f"    {F}sh\n    two\n    {F}\n    Right after, no blank line.\n\n    After a blank line.\n",
            f"1.  Step, before the block.\n\n    Still before.\n\n{F}sh\none\n{F}\n\nBetween the blocks.\n\n"
            f"{F}sh\ntwo\n{F}\nRight after, no blank line.\n\nAfter a blank line.\n",
        )

    def test_the_next_item_and_the_text_after_the_list(self):
        self.moved(
            f"- One\n\n    {F}sh\n    a\n    {F}\n\n    After one.\n- Two\n  two goes on\n\n    Text in two.\n\nAfter the list.\n\n    code after the list\n",
            f"- One\n\n{F}sh\na\n{F}\n\n  After one.\n\n- Two\n  two goes on\n\n    Text in two.\n\nAfter the list.\n\n    code after the list\n",
        )
        # The last item of a list, at the end of the text and without a line break.
        self.moved(f"7) Last\n\n      {F}\n      x\n      {F}\n      The end", f"7) Last\n\n{F}\nx\n{F}\n   The end")

    def test_two_levels_deep_each_line_loses_its_own_items_content_column(self):
        self.moved(
            f"- Top\n    - Sub:\n\n        {F}sh\n        cmd\n        {F}\n\n        After, in Sub.\n          - below Sub\n"
            f"    - Sub two\n      goes on\n\n  After, in Top.\n- Top two\n    - Sub of top two\n",
            f"- Top\n    - Sub:\n\n{F}sh\ncmd\n{F}\n\n  After, in Sub.\n    - below Sub\n"
            f"\n  - Sub two\n    goes on\n\nAfter, in Top.\n\n- Top two\n    - Sub of top two\n",
        )

    def test_code_indented_four_columns_beyond_the_item_stays_code(self):
        self.moved(
            f"- Item\n\n    {F}sh\n    a\n    {F}\n\n  Text.\n\n      shown as code\n",
            f"- Item\n\n{F}sh\na\n{F}\n\nText.\n\n    shown as code\n",
        )

    def test_a_fence_among_the_moved_lines_is_read_from_the_page_as_written(self):
        self.moved(
            f"- Item\n  1. One:\n     {F}sh\n     a\n     {F}\n     After a.\n  2. Two:\n     {F}sh\n     b\n       deep\n     {F}\n     After b.\n"
            f"  3. Three, open:\n     {F}sh\n     never closed\n- Next\n",
            f"- Item\n  1. One:\n{F}sh\na\n{F}\nAfter a.\n\n2. Two:\n{F}sh\nb\n  deep\n{F}\nAfter b.\n"
            f"\n3. Three, open:\n     {F}sh\n   never closed\n\n- Next\n",
        )
        # The open fence keeps its place: a fence reaches the line start only with its block.
        self.kept(f"{F}sh\nopen\n")

    def test_after_a_block_at_one_to_three_columns_nothing_more_moves(self):
        for indent in (" ", "  ", "   "):
            with self.subTest(indent=indent):
                rest = f"\n{indent}After.\n{indent}  - sub\n\n      deeper text\n2. Next\n   - sub\n\n     text\n"
                self.moved(f"1. Step\n\n{indent}{F}sh\n{indent}cmd\n{indent}{F}\n{rest}", f"1. Step\n\n{F}sh\ncmd\n{F}\n{rest}")

    def test_tabs_in_the_rest_of_the_item(self):
        self.moved(f"- Item\n\n\t{F}sh\n\tcmd\n\t{F}\n\n\tAfter.\n  Also after.\n", f"- Item\n\n{F}sh\ncmd\n{F}\n\n\tAfter.\nAlso after.\n")
        self.moved(f"1.  Item\n\n\t{F}sh\n\tcmd\n\t{F}\n\n\tAfter.\n", f"1.  Item\n\n{F}sh\ncmd\n{F}\n\nAfter.\n")

    def test_a_thematic_break_is_no_list_item(self):
        # Review A3253: `- - -` and `* * *` read as list markers, and the indented code block
        # after them was moved.
        for rule in ("- - -", "* * *", "-  -  -  -", " * * *", "***", "---", "___", "_ _ _"):
            with self.subTest(rule=rule):
                self.kept(f"Text.\n\n{rule}\n\n    {F}sh\n    cmd\n    {F}\n\n    more code\n")
        # A marker with text, or alone on its line, opens an item.
        for item in ("- - x", "-", "*", "1."):
            with self.subTest(item=item):
                self.moved(f"{item}\n\n    {F}sh\n    cmd\n    {F}\n", f"{item}\n\n{F}sh\ncmd\n{F}\n")

    def test_four_columns_beyond_the_items_content_are_a_code_block_in_the_item(self):
        # Review A3253: under a bullet's text at column 2, six columns are an indented code
        # block that shows a fence, not a fence.
        self.kept(f"- item\n\n  para\n\n      {F}sh\n      cmd\n      {F}\n")
        self.kept(f"1. item\n\n       {F}sh\n       cmd\n       {F}\n\n   text\n")
        self.kept(f"- Top\n  - Sub\n\n        {F}\n        x\n        {F}\n")
        # Up to three columns beyond it is a fence.
        self.moved(f"- item\n\n  para\n\n     {F}sh\n     cmd\n     {F}\n", f"- item\n\n  para\n\n{F}sh\ncmd\n{F}\n")

    def test_a_code_sample_that_shows_a_fence_takes_no_later_block(self):
        # Closure review of A3252: the sample's fence line, four columns beyond the item's
        # content, was searched for a closing line, found the next real block's, and all of
        # it was copied: the command stayed inline code. Such a line is a line like any other.
        self.moved(
            f"1. Step\n\n       {F}sh\n       literal text\n\n   prose\n\n   {F}sh\n   echo next\n   {F}\n",
            f"1. Step\n\n       {F}sh\n       literal text\n\n   prose\n\n{F}sh\necho next\n{F}\n",
        )
        # The sample with its own closing line, and no prose between.
        self.moved(
            f"1. Step\n\n       {F}sh\n       literal text\n       {F}\n\n   {F}sh\n   echo next\n   {F}\n\n   After.\n",
            f"1. Step\n\n       {F}sh\n       literal text\n       {F}\n\n{F}sh\necho next\n{F}\n\n   After.\n",
        )
        # Two blocks after the sample.
        self.moved(
            f"- Step\n\n      {F}\n      literal\n\n  {F}sh\n  one\n  {F}\n\n  {F}toml\n  two = 2\n  {F}\n- Next\n",
            f"- Step\n\n      {F}\n      literal\n\n{F}sh\none\n{F}\n\n{F}toml\ntwo = 2\n{F}\n- Next\n",
        )
        # In no list item, with a block under a list item after it; and a marker shown in
        # the sample is no list item for what follows.
        self.moved(
            f"An example:\n\n    {F}sh\n    literal\n\n- item\n\n  {F}sh\n  echo next\n  {F}\n",
            f"An example:\n\n    {F}sh\n    literal\n\n- item\n\n{F}sh\necho next\n{F}\n",
        )
        self.moved(
            f"Text\n\n    - shown\n\n      {F}sh\n      literal\n\n   {F}sh\n   echo next\n   {F}\n",
            f"Text\n\n    - shown\n\n      {F}sh\n      literal\n\n{F}sh\necho next\n{F}\n",
        )
        # After a moved block at four or more columns the sample moves with the rest of the
        # item, every line by the same columns, and stays four or more in; the block after
        # it moves to the line start.
        self.moved(
            f"1.  Step\n\n    {F}sh\n    first\n    {F}\n\n        {F}sh\n        literal\n\n    {F}sh\n    echo next\n    {F}\n",
            f"1.  Step\n\n{F}sh\nfirst\n{F}\n\n    {F}sh\n    literal\n\n{F}sh\necho next\n{F}\n",
        )

    def test_the_lines_inside_a_block_do_not_count_for_the_blocks_after_it(self):
        # Review A3253: the way up to the list item read the lines inside an earlier block.
        # A list line shown inside the first block is no item of the page: the second fence
        # stands six columns in under `- item` (content at 2), a code block; read as standing
        # in the shown `- x` (content at 6) it was moved.
        self.moved(
            f"- item\n\n    {F}markdown\n    - x\n    {F}\n\n      {F}sh\n      cmd\n      {F}\n",
            f"- item\n\n{F}markdown\n- x\n{F}\n\n    {F}sh\n    cmd\n    {F}\n",
        )  # the code sample loses the item's two columns with the rest of the item, all its lines alike
        # A line of the first block left of its fence, still in the item, does not hide the
        # item from the second block.
        self.moved(
            f"1. item\n\n     {F}sh\n   left\n     {F}\n\n       {F}sh\n       b\n       {F}\n",
            f"1. item\n\n{F}sh\nleft\n{F}\n\n    {F}sh\n    b\n    {F}\n",
        )
        self.moved(
            f"1.  item\n\n     {F}sh\n    left\n     {F}\n\n    {F}sh\n    b\n    {F}\n",
            f"1.  item\n\n{F}sh\nleft\n{F}\n\n{F}sh\nb\n{F}\n",
        )
        # The review's own shape, a line at column 0 inside the first fence: by CommonMark
        # (and the bound of A3252) that line ends the list item and its open fence, so
        # neither fence is one, and nothing moves.
        self.kept(f"- item\n\n    {F}sh\ncolumn 0\n    {F}\n\n    {F}sh\n    b\n    {F}\n")

    def test_a_long_run_of_spaces_after_a_fence_is_read_once(self):
        # Review A3253: the spaces after a fence could be the ones before or after an empty
        # language, and 20,000 of them before a character that fits nowhere took seconds.
        import time

        spaces = " " * 20000
        started = time.perf_counter()
        self.kept(f"1. Step\n\n   {F}{spaces}!\n   cmd\n")
        self.kept(f"{F}{spaces}!\ncmd\n{F}sh{spaces}!\n")
        self.kept(f"1. Step\n\n   {F}sh{spaces}!\n   cmd\n")
        # Spaces alone still follow a fence, with a language or without.
        self.moved(f"1. Step\n\n   {F}{spaces}\n   cmd\n   {F}\n", f"1. Step\n\n{F}{spaces}\ncmd\n{F}\n")
        self.moved(f"1. Step\n\n   {F}sh{spaces}\n   cmd\n   {F}{spaces}\n", f"1. Step\n\n{F}sh{spaces}\ncmd\n{F}{spaces}\n")
        self.moved(f"1. Step\n\n   {F}.\n   cmd\n   {F}\n", f"1. Step\n\n{F}.\ncmd\n{F}\n")
        self.assertLess(time.perf_counter() - started, 2)

    def test_no_block_is_moved_under_an_open_fence_it_would_close(self):
        # Review A3253: fenced_code pairs an open fence at the line start with the first
        # later line that is the same fence there. A moved block's fence was such a line: the
        # open fence closed on it, and the block's body left the code as raw HTML.
        poc = f"{F}sh\nleft open\n\n- item\n\n  {F}\n  <script>alert(1)</script>\n  {F}\n"
        self.kept(poc)
        self.kept(f"{F}\nleft open\n\n1. item\n\n   {F}sh\n   cmd\n   {F}\n\n     {F}sh\n     cmd\n     {F}\n     After.\n")
        # Between the open fence and the end no line starts with a fence that did not before.
        at_start = re.compile(rf"(?m)^(?:{F}|~~~).*$")
        self.assertEqual(at_start.findall(dedent_fences(poc)), at_start.findall(poc))
        # Another fence cannot close it (fenced_code wants the same one), so that block moves.
        self.moved(f"{F}sh\nleft open\n\n- item\n\n  ~~~\n  x\n  ~~~\n", f"{F}sh\nleft open\n\n- item\n\n~~~\nx\n~~~\n")
        self.moved(f"`{F}sh\nleft open\n\n- item\n\n  {F}\n  x\n  {F}\n", f"`{F}sh\nleft open\n\n- item\n\n{F}\nx\n{F}\n")
        # A fence in no list item ends at a fence at the line start, which fenced_code reads
        # first: the indented one is left open and nothing moves.
        self.kept(f"Text\n\n  {F}sh\n  a\n{F}\nb\n{F}\n  {F}\n")

    def test_many_fences_that_never_close_are_read_in_about_one_pass(self):
        # Each search for a closing line reads only lines that could close a fence, and not
        # again where an earlier search found none: 60,000 lines in a fraction of the time
        # the searches took line by line (minutes). The bound is generous on purpose.
        import time

        cases = (
            "".join(f"{F}sh\nline {n}\n\n" for n in range(20000)),
            "- item\n\n" + "".join(f"    {F}sh\n    line {n}\n\n" for n in range(20000)),
            "".join(f"   {F}sh\n   line {n}\n\n" for n in range(20000)),
            "".join(f"- item {n}\n\n      `{F}sh\n      {F}\n" for n in range(15000)),
        )
        for text in cases:
            started = time.perf_counter()
            self.assertEqual(dedent_fences(text), text)
            self.assertLess(time.perf_counter() - started, 10)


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
            # A page's text is the same lines, less leading spaces (every closing fence is as
            # long as its opening one). Only the install guide gets blank lines: two, where a
            # step's text after a block meets the next step and the next bullet.
            self.assertEqual([a.lstrip(" \t") for a in before if a.strip()], [b.lstrip(" \t") for b in after if b.strip()], src)
            self.assertEqual(len(after) - len(before), 2 if src == "docs/install/README.md" else 0, src)
            if len(after) == len(before):
                for a, b in zip(before, after):
                    self.assertTrue(a.endswith(b), src)
            self.assertEqual(dedent_fences(moved), moved, src)
            if moved != source:
                changed.append(src)
        # The pages with a fence under a list item when this was written; a page may join.
        for src in ("docs/getting-started.md", "docs/install/quickstart.md", "docs/install/README.md", "docs/runners.md", "docs/api.md"):
            self.assertIn(src, changed)

    def indented_blocks(self, text: str) -> list[str]:
        """The review's counting rule (A3253): every fenced block at the line start becomes
        the placeholder fenced_code leaves, set apart by a line break on each side; the text
        is split at blank lines; counted are the blocks that start with four or more spaces,
        which Python-Markdown reads as indented code. Returned: each one's first line."""
        root = re.compile(rf"^({F}+|~~~+)[^\n]*\n(?:.*?\n)??\1[ ]*$", flags=re.M | re.S)
        blocks = re.split(r"\n{2,}", root.sub("\n@@FENCE@@\n", text))
        return [block.split("\n")[0] for block in blocks if block.startswith("    ")]

    def test_no_page_gets_an_indented_code_block_it_did_not_have(self):
        for src in self.pages():
            with self.subTest(src=src):
                source = (REPO / src).read_text(encoding="utf-8")
                self.assertEqual(self.indented_blocks(dedent_fences(source)), self.indented_blocks(source))
        source = (REPO / "docs/install/README.md").read_text(encoding="utf-8")
        self.assertEqual(self.indented_blocks(source), [])

    def test_the_install_guides_text_after_its_restore_blocks_is_no_code_block(self):
        # Review A3252: the two passages after the blocks of restore steps 4 and 6 rendered
        # as code blocks of their own, backticks and all. They start anew after their block
        # (fenced_code sets it apart), so they must not stand four or more columns in.
        source = (REPO / "docs/install/README.md").read_text(encoding="utf-8")
        moved = dedent_fences(source)
        port_forward = "`kubectl port-forward` is not pod traffic and arrives on loopback"
        outside = "Check from outside that the public address no longer reaches the hub"
        answers = "Then check that the public address answers."
        for sentence in (port_forward, outside, answers):
            self.assertRegex(source, rf"(?m)^[ ]{{5}}{re.escape(sentence)}", sentence)
            self.assertRegex(moved, rf"(?m)^{re.escape(sentence)}", sentence)
            self.assertNotRegex(moved, rf"(?m)^[ \t]+{re.escape(sentence)}", sentence)
        # Each follows its block's closing fence, and the list goes on after a blank line.
        self.assertIn(f"\n' close <kube context>\nkubectl --context <kube context> -n maity port-forward deploy/maity-maity-hub 8080:8080   # then sign in at http://127.0.0.1:8080\n{F}\n{port_forward}", moved)
        self.assertRegex(moved, rf"(?m)^{re.escape(outside)}.*\n\n5\. \*\*Bring the access rules up to date\*\*")
        self.assertIn(f"\n' open <kube context>\n{F}\n{answers}", moved)
        self.assertRegex(moved, rf"(?m)^{re.escape(answers)}.*\n\n- \*\*Test a restore\*\* once")
        # The steps between the blocks stand where a list starts, their text under them.
        for step in ("3. Put the files of the same night back", "4. **Start the hub closed to everyone but you.**", "6. **Open the hub again:**"):
            self.assertRegex(moved, rf"(?m)^{re.escape(step)}", step)
        self.assertEqual(INDENTED_FENCE.findall(moved), [])
        # No line of the page that is not blank and not in a block starts four or more columns
        # in right after a block or a blank line following one.
        lines = moved.split("\n")
        for n, line in enumerate(lines):
            if line.startswith(F) and n + 2 < len(lines):
                after = lines[n + 1] or lines[n + 2]
                self.assertNotRegex(after, r"^(?: {4}|\t)\S", f"line {n + 2}")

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
