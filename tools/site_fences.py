"""Code fences indented under a list item, for the docs site's renderer (`tools/site_docs.py`).

The docs are read on GitHub and on the site. On GitHub a fence indented under a list item
is a code block inside that item. The site renders with Python-Markdown, whose `fenced_code`
reads a fence only at the start of a line: an indented one became inline code that starts
with its language, and got no Copy button, which `docs.js` gives to a `pre` only.
`dedent_fences` moves such a block to the start of the line before the page is rendered: the
opening fence, the code and the closing fence lose the opening fence's indentation. Standard
library only, so its rules are tested without Markdown installed.

The page is read once, from the top. The rules, in the order they are applied to each line
that is not inside a block:

- An opening fence is three or more backticks or tildes after spaces or tabs, then what
  `fenced_code` takes after a fence: nothing, a language, `{ … }` attributes, `hl_lines`.
  Any other line is copied.
- A fence at the start of the line closes as `fenced_code` closes it: on the first later line
  that starts with the same fence and has only spaces after it. The block is copied as it is,
  so a fence-like line inside it is code and is never read as a fence.
- The list items a line stands in are the list-marker lines above it, each indented less
  than what it holds and with its content (the column after the marker and its spaces)
  starting at or before it. The lines between count only by their indentation, and the lines
  inside a block that was moved or copied whole do not count at all. A line at column 0 that
  is no such marker ends the way up, and a thematic break (`- - -`, `* * *`) is no marker.
- An indented fence is one in a list item up to three columns right of the innermost item's
  content, or in no list item at one to three columns. Four or more columns beyond that are
  an indented code block that shows a fence: such a line is no fence, opens no search for a
  closing line and is read like any other line, so a fence after the code sample in the same
  item is read as one. A list marker that far in is a line of code too and opens no item.
- An indented fence closes as CommonMark closes it: on the first later line with a run of the
  same character at least as long, only spaces after it, indented by at least one column and
  at most three more than the opening fence. A fence at the start of the line never closes
  it. A fence in a list item ends with the item: the first line that is not blank and is
  indented less than the item's content stops the search, so a fence left open in one step
  never takes the next step's fence for its own. A fence in no list item is searched up to
  the next fence at the start of a line, which `fenced_code` would take first.
- A fence with no closing line is not a fence, here as for `fenced_code`: the line is copied
  and the next line is read.
- A block is not moved, but copied as it is, while a fence at the start of a line above it
  has the same fence and no closing line: `fenced_code` would take the moved block's fence
  for that one's closing line and read the page otherwise than this pass did.
- Moving takes from each line of the block the leading spaces and tabs it shares with the
  opening fence's indentation, at most that many and never another character: code indented
  further keeps the rest, a line indented less loses only what it has. The closing fence is
  written as the opening one, because `fenced_code` closes only on the same fence.
- After a moved block whose fence was indented by four or more columns, the rest of its list
  items is moved with it. `fenced_code` sets the block apart with a blank line on each side,
  also where the page has none, so the item's text after it starts anew at four or more
  columns, which Python-Markdown reads as an indented code block. Until a line that is not
  blank stands left of the outermost item's content (or the text ends), each line that is
  not blank loses the columns of the content of the innermost of those items that still
  holds it, at most that many and only spaces and tabs: the item's own text lands at the
  start of the line as a paragraph, a later item of the same list lands where its list
  starts, and code indented four columns beyond the item's content stays code. Where a line
  leaves one of those items right after a line of text, one blank line is written between
  them, since Python-Markdown would read the two as one paragraph. A fence among those lines
  is read by the rules above, from the page as written; a line that starts with a fence and
  is not moved as a block keeps its indentation, so that no fence arrives at the start of a
  line except a moved block's own two (a line of an indented code block that shows a fence
  loses its item's columns like the code around it and stays four or more in). After a block at one to three columns nothing more is
  moved: text indented that far is a paragraph anyway.

A fence in a block quote (`> ```sh`) is not read: its line starts with `>`.

What stays different from GitHub: a moved block is a block of the page, not of its list
item. Python-Markdown ends the list there and starts a new one at the next item, which keeps
its number (`<ol start="N">`); the block and the item's text after it stand between the two
lists, for a screen reader too.

Cost: every line is read once. The search for a closing fence reads only the lines that
could close one, up to the end of the fence's list item, and is not repeated where an
earlier search to the same end found none.
"""

from __future__ import annotations

import re
from bisect import bisect_right

# The opening line as markdown 3.11.2's FENCED_BLOCK_RE reads it, with indentation in front.
# Tabs count as the spaces Markdown's own whitespace pass makes of them, and a CR may end the
# line, since that pass runs after this one. The language takes at least one character, so the
# spaces before and after it are one run each and a long run of them is read once.
_OPEN = re.compile(
    r"^(?P<indent>[ \t]*)(?P<fence>~{3,}|`{3,})[ \t]*"
    r"(?:\{[^\n]*\}|(?:(?:\.[\w#.+-]*|[\w#+-][\w#.+-]*)[ \t]*)?(?:hl_lines=(?P<quote>\"|')[^\n]*?(?P=quote)[ \t]*)?)"
    r"\r?$"
)
_CLOSE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>~{3,}|`{3,})(?P<tail>[ \t]*\r?)$")
_FENCE = re.compile(r"^[ \t]*(?:`{3}|~{3})")
_ITEM = re.compile(r"^(?P<indent>[ \t]*)(?P<marker>[-*+]|\d{1,9}[.)])(?P<gap>[ \t]+|\r?$)")
_RULE = re.compile(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*\r?$")  # a thematic break
TAB = 4  # Markdown's tab_length
_BLANK = 1 << 30  # the indentation of a blank line: it is left of nothing


def _width(indent: str) -> int:
    return len(indent.expandtabs(TAB))


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _content(line: str) -> int | None:
    """The column where a list item's content starts, for a line that opens one."""
    m = _ITEM.match(line)
    if not m or _RULE.match(line):
        return None
    marker = _width(m["indent"]) + len(m["marker"])
    gap = _width(m["indent"] + m["marker"] + m["gap"].rstrip("\r")) - marker
    return marker + (gap if 1 <= gap <= TAB else 1)


def _strip(line: str, indent: str) -> str:
    k = 0
    while k < len(indent) and k < len(line) and line[k] == indent[k]:
        k += 1
    return line[k:]


def _strip_columns(line: str, columns: int, fence: bool = False) -> str:
    """`line` without its leading spaces and tabs, up to `columns` columns of them; a line
    that starts with a fence as it is, unless `fence` says it is a line of an indented code
    block, which stays four or more columns in."""
    if not fence and _FENCE.match(line):
        return line
    k = w = 0
    while k < len(line) and w < columns:
        if line[k] == " ":
            w += 1
        elif line[k] == "\t" and w + TAB - w % TAB <= columns:
            w += TAB - w % TAB
        else:
            break
        k += 1
    return line[k:]


class _Page:
    """The lines of a page with what the searches need, each made once."""

    def __init__(self, text: str) -> None:
        self.lines = lines = text.split("\n")
        self.width = [_width(_indent(line)) if line.strip() else _BLANK for line in lines]
        # For each line the next one indented less (a blank line: the next that is not blank).
        self.less = less = [len(lines)] * len(lines)
        stack: list[int] = []
        for j, w in enumerate(self.width):
            while stack and self.width[stack[-1]] > w:
                less[stack.pop()] = j
            stack.append(j)
        # The lines that can close a fence: at the line start by their text, indented ones in
        # the order of the page. And every line that starts with a fence at column 0.
        self.flush: dict[str, list[int]] = {}
        self.indented: list[tuple[int, str, int, int]] = []
        self.at: list[int] = []
        self.fences: list[int] = []
        for j, line in enumerate(lines):
            if line[:1] in "`~" and _FENCE.match(line):
                self.fences.append(j)
            m = _CLOSE.match(line)
            if not m:
                continue
            if m["indent"]:
                self.indented.append((j, m["fence"][0], len(m["fence"]), self.width[j]))
                self.at.append(j)
            else:
                self.flush.setdefault(m["fence"], []).append(j)
        self.failed: dict[tuple[str, int], list[tuple[int, int]]] = {}
        # The lines above the one being read that are each indented less than the next:
        # (indentation, content column if it opens a list item).
        self.above: list[tuple[int, int | None]] = []

    def read(self, j: int) -> None:
        """Line `j` is behind the reader and may hold what follows."""
        w = self.width[j]
        if w == _BLANK:
            return
        items = self.items(w)
        code = w - (items[0] if items else 0) >= TAB  # a line of an indented code block opens no item
        while self.above and self.above[-1][0] >= w:
            self.above.pop()
        self.above.append((w, None if code else _content(self.lines[j])))

    def items(self, width: int) -> list[int]:
        """The content columns of the list items that hold a line indented by `width` columns
        at the reader's place, the innermost first."""
        found: list[int] = []
        limit = width
        for w, content in reversed(self.above):
            if w >= limit:
                continue
            if content is not None and content <= limit:
                found.append(content)
            limit = w
            if w == 0:
                break
        return found

    def end(self, start: int, column: int) -> int:
        """The first line after `start` that is not blank and indented less than `column`."""
        j = start + 1
        while j < len(self.lines) and self.width[j] >= column:
            j = self.less[j]
        return j

    def closing(self, start: int, indent: str, fence: str, items: list[int]) -> int | None:
        """The index of the line that closes the fence opened on line `start`, or None."""
        if not indent:
            flush = self.flush.get(fence, [])
            k = bisect_right(flush, start)
            return flush[k] if k < len(flush) else None
        if items:
            stop = self.end(start, items[0])
        else:
            k = bisect_right(self.fences, start)
            stop = self.fences[k] if k < len(self.fences) else len(self.lines)
        width, char, run = self.width[start], fence[0], len(fence)
        # An earlier search to the same line that found nothing for a fence no longer and no
        # further left than this one has read every line that could close this one too.
        failed = self.failed.setdefault((char, stop), [])
        if any(run >= r and width <= w for r, w in failed):
            return None
        for k in range(bisect_right(self.at, start), len(self.indented)):
            j, c, r, w = self.indented[k]
            if j >= stop:
                break
            if c == char and r >= run and w <= width + 3:
                return j
        failed.append((run, width))
        return None


def dedent_fences(text: str) -> str:
    """`text` with every indented fenced code block moved to the start of the line, and after
    one that stood four or more columns in the rest of its list items with it; the module's
    docstring has the rules. Text without such a block is returned unchanged."""
    page = _Page(text)
    lines = page.lines
    out: list[str] = []
    lifted: list[int] = []  # content columns of the items being moved, the outermost first
    prose = False  # the last line written is text that a list line must not follow directly
    unclosed: set[str] = set()  # fences at the line start that fenced_code may still close
    i = 0
    while i < len(lines):
        line = lines[i]
        width = page.width[i]
        if lifted and width != _BLANK:
            left = False
            while lifted and width < lifted[-1]:
                lifted.pop()
                left = True
            if left and prose:
                out.append("")
        m = _OPEN.match(line)
        items = page.items(width) if m and m["indent"] else []
        code = bool(m and m["indent"]) and width - (items[0] if items else 0) >= TAB
        if code:
            m = None  # a line of an indented code block that shows a fence: a line like any other
        end = page.closing(i, m["indent"], m["fence"], items) if m else None
        if m is None or end is None:
            if m and not m["indent"]:
                unclosed.add(m["fence"])
            out.append(_strip_columns(line, lifted[-1], fence=code) if lifted else line)
            prose = width != _BLANK
            page.read(i)
            i += 1
            continue
        if not m["indent"]:
            out.extend(lines[i : end + 1])
            page.read(i)  # a line at column 0: no list item goes on behind this block
        elif m["fence"] in unclosed:
            out.extend(lines[i : end + 1])
        else:
            out.extend(_strip(inner, m["indent"]) for inner in lines[i:end])
            out.append(m["fence"] + _CLOSE.match(lines[end])["tail"])
            if width >= TAB:
                lifted = items[::-1]
        prose = False
        i = end + 1
    return "\n".join(out)
