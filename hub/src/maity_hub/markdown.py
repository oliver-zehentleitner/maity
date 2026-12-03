"""The Markdown of the pages the hub renders itself (docs/api.md §16.7, §16.9). Everything the
operator wrote is text: it is escaped, and the Markdown is turned into elements by this small
renderer, which knows exactly the constructs the validator allows (`landing.markdown_problem`):
headings, paragraphs, emphasis, lists, quotes, fenced code and links whose target passes
`landing.safe_target`. The landing and legal pages (`render`, `frame`) and the public pages
(`public_design`) draw their Markdown with it.
"""

# ruff: noqa: E501  (the markup is written as strings, one element per line)

from __future__ import annotations

import re
from html import escape

from maity_hub.landing import FENCE, safe_target

# In a link a failed try gives characters back only to runs that cannot take them: the title starts
# with a space or a tab, which the target cannot hold, and neither holds the closing `)`; the
# spaces before the target, which the title's own leading space could also take, are taken whole
# (`*+`). A link's target and title hold no `[`, stay on their line and are at most LINK_MAX
# characters each (§16.7), so what one `[` reads ends at the next `[`, and the work grows with the
# text's length.
LINK_MAX = 2048
_INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    rf"|\[(?P<text>[^\[\]\n]*)\]\([ \t]*+(?P<target>[^)\[\s]{{0,{LINK_MAX}}})(?:[ \t][^)\[\n]{{0,{LINK_MAX}}})?\)"
    r"|(?P<bare>https://[^\s<>()]+)"
    r"|\*\*(?P<strong>[^*\n]+)\*\*"
    r"|\*(?P<em>[^*\n]+)\*"
    r"|(?<![A-Za-z0-9])_(?P<em2>[^_\n]+)_(?![A-Za-z0-9])"
)
# A heading's marks; its text is found by string operations (`_heading`), not by a pattern.
_HEADING = re.compile(r" {0,3}(#{1,6})\s")
_QUOTE = re.compile(r"^ {0,3}>\s?(.*)$")
_BULLET = re.compile(r"^ {0,3}[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^ {0,3}\d{1,9}[.)]\s+(.*)$")


def _heading(line: str) -> tuple[int, str] | None:
    """The level and text of an ATX heading line: the marks, at least one space, the text, and
    any closing run of `#` and the spaces around it dropped."""
    found = _HEADING.match(line)
    if found is None:
        return None
    text = line[found.end(1) :].strip().rstrip("#").rstrip()
    return len(found.group(1)), text


# Quotes nest at most this deep, as in the dashboard (web/js/markdown.js): the lines of a ninth
# quote are a paragraph in the eighth, without their own `>`; any deeper `>` stays text.
QUOTE_DEPTH = 8


def _link(text: str, target: str, *, me: bool = False, ugc: bool = False) -> str:
    if not safe_target(target):  # the validator refused these; a stored page never has one
        return escape(text)
    # A public page's words are its owner's, not the operator's: no endorsement (§16.9).
    rel = "nofollow ugc" if ugc else "noopener me" if me else "noopener"
    return f'<a href="{escape(target, quote=True)}" rel="{rel}">{escape(text)}</a>'


def inline(text: str, *, ugc: bool = False) -> str:
    out: list[str] = []
    last = 0
    for found in _INLINE.finditer(text):
        out.append(escape(text[last : found.start()]))
        last = found.end()
        if found["code"] is not None:
            out.append(f"<code>{escape(found['code'])}</code>")
        elif found["target"] is not None:
            out.append(_link(found["text"] or found["target"], found["target"], ugc=ugc))
        elif found["bare"] is not None:
            url = found["bare"]
            trailing = ""
            while url and url[-1] in ".,;:!?'\"":
                trailing = url[-1] + trailing
                url = url[:-1]
            out.append(_link(url, url, ugc=ugc) + escape(trailing))
        elif found["strong"] is not None:
            out.append(f"<strong>{escape(found['strong'])}</strong>")
        else:
            out.append(f"<em>{escape(found['em'] or found['em2'])}</em>")
    out.append(escape(text[last:]))
    return "".join(out)


def markdown(source: str, *, ugc: bool = False, depth: int = 0) -> str:
    """The HTML of a Markdown text; fenced code is text, a block is one element. With `ugc`
    every link is `rel="nofollow ugc"`, as on the public pages (§16.9). `depth` is the number of
    quotes around the text."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    index = 0

    def flush() -> None:
        if paragraph:
            out.append("<p>" + inline("\n".join(paragraph), ugc=ugc).replace("\n", "<br>") + "</p>")
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        opened = FENCE.match(line)
        if opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            flush()
            mark = re.escape(opened.group(1)[0])
            close = re.compile(rf"^ {{0,3}}{mark}{{{len(opened.group(1))},}}\s*$")
            body: list[str] = []
            index += 1
            while index < len(lines) and not close.match(lines[index]):
                body.append(lines[index])
                index += 1
            index += 1  # past the closing fence (or the end: code to the end)
            out.append("<pre><code>" + escape("\n".join(body)) + "</code></pre>")
            continue
        if not line.strip():
            flush()
            index += 1
            continue
        heading = _heading(line)
        if heading:
            flush()
            level, text = heading
            out.append(f"<h{level}>{inline(text, ugc=ugc)}</h{level}>")
            index += 1
            continue
        if _QUOTE.match(line):
            flush()
            quoted: list[str] = []
            while index < len(lines) and (quote := _QUOTE.match(lines[index])):
                quoted.append(quote.group(1))
                index += 1
            if depth < QUOTE_DEPTH:
                inner = markdown("\n".join(quoted), ugc=ugc, depth=depth + 1)
                out.append("<blockquote>" + inner + "</blockquote>")
            else:
                written = "\n".join(part.strip() for part in quoted)
                out.append("<p>" + inline(written, ugc=ugc).replace("\n", "<br>") + "</p>")
            continue
        for pattern, tag in ((_BULLET, "ul"), (_NUMBER, "ol")):
            if pattern.match(line):
                flush()
                items: list[str] = []
                while index < len(lines) and (item := pattern.match(lines[index])):
                    items.append(f"<li>{inline(item.group(1), ugc=ugc)}</li>")
                    index += 1
                out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
                break
        else:
            paragraph.append(line.strip())
            index += 1
    flush()
    return "\n".join(out)
