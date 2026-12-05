"""Code fences indented under a list item, for the docs site's renderer (`tools/site_docs.py`).

The docs are read on GitHub and on the site. On GitHub a fence indented under a list item
is a code block inside that item. The site renders with Python-Markdown, whose `fenced_code`
reads a fence only at the start of a line: an indented one became inline code that starts
with its language, and got no Copy button, which `docs.js` gives to a `pre` only.
`dedent_fences` moves such a block to the start of the line before the page is rendered: the
opening fence, the code and the closing fence lose the opening fence's indentation and nothing
else changes. Standard library only, so its rules are tested without Markdown installed.

The rules, in the order they are applied to each line that is not inside a block:

- An opening fence is three or more backticks or tildes after spaces or tabs, then what
  `fenced_code` takes after a fence: nothing, a language, `{ … }` attributes, `hl_lines`.
  Any other line is copied.
- A fence at the start of the line closes as `fenced_code` closes it: on the first later line
  that starts with the same fence and has only spaces after it. The block is copied as it is,
  so a fence-like line inside it is code and is never read as a fence.
- An indented fence closes as CommonMark closes it: on the first later line with a run of the
  same character at least as long, only spaces after it, indented by at least one column and
  at most three more than the opening fence. A fence at the start of the line never closes
  it, so an indented fence left open does not take the next block's fence for its own.
- A fence with no closing line is not a fence, here as for `fenced_code`: the line is copied
  and the next line is read.
- An indented block is moved when its fence is indented by one to three columns (a fence
  anywhere in CommonMark), or by four or more under a list item. Four or more columns under
  no list item are an indented code block that shows a fence: copied as it is.
- Moving takes from each line of the block the leading spaces and tabs it shares with the
  opening fence's indentation, at most that many and never another character: code indented
  further keeps the rest, a line indented less loses only what it has. The closing fence is
  written as the opening one, because `fenced_code` closes only on the same fence.

A fence in a block quote (`> ```sh`) is not read: its line starts with `>`.
"""

from __future__ import annotations

import re

# The opening line as markdown 3.11.2's FENCED_BLOCK_RE reads it, with indentation in front.
# Tabs count as the spaces Markdown's own whitespace pass makes of them, and a CR may end the
# line, since that pass runs after this one.
_OPEN = re.compile(
    r"^(?P<indent>[ \t]*)(?P<fence>~{3,}|`{3,})[ \t]*"
    r"(?:\{[^\n]*\}|(?:\.?[\w#.+-]*[ \t]*)?(?:hl_lines=(?P<quote>\"|').*?(?P=quote)[ \t]*)?)"
    r"\r?$"
)
_CLOSE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>~{3,}|`{3,})(?P<tail>[ \t]*\r?)$")
_ITEM = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]|\r?$)")
TAB = 4  # Markdown's tab_length


def _width(indent: str) -> int:
    return len(indent.expandtabs(TAB))


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _closing(lines: list[str], start: int, indent: str, fence: str) -> int | None:
    """The index of the line that closes the fence opened on line `start`, or None."""
    for j in range(start + 1, len(lines)):
        m = _CLOSE.match(lines[j])
        if not m:
            continue
        if not indent:
            if not m["indent"] and m["fence"] == fence:
                return j
        elif (
            m["indent"]
            and m["fence"][0] == fence[0]
            and len(m["fence"]) >= len(fence)
            and _width(m["indent"]) <= _width(indent) + 3
        ):
            return j
    return None


def _in_list_item(lines: list[str], start: int, width: int) -> bool:
    """Whether line `start`, indented by `width` columns, stands under a list item: going up
    over the lines indented less each time, a list marker comes before a line at column 0
    that has none."""
    for line in reversed(lines[:start]):
        if not line.strip():
            continue
        w = _width(_indent(line))
        if w >= width:
            continue
        if _ITEM.match(line):
            return True
        if w == 0:
            return False
        width = w
    return False


def _strip(line: str, indent: str) -> str:
    k = 0
    while k < len(indent) and k < len(line) and line[k] == indent[k]:
        k += 1
    return line[k:]


def dedent_fences(text: str) -> str:
    """`text` with every indented fenced code block moved to the start of the line; the
    module's docstring has the rules. Text without such a block is returned unchanged."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = _OPEN.match(lines[i])
        end = _closing(lines, i, m["indent"], m["fence"]) if m else None
        if m is None or end is None:
            out.append(lines[i])
            i += 1
            continue
        indent = m["indent"]
        width = _width(indent)
        if not indent or (width >= TAB and not _in_list_item(lines, i, width)):
            out.extend(lines[i : end + 1])
        else:
            out.extend(_strip(line, indent) for line in lines[i:end])
            out.append(m["fence"] + _CLOSE.match(lines[end])["tail"])
        i = end + 1
    return "\n".join(out)
