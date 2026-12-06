"""One way to measure an element's rendered lines and height in the e2e suite (web/context/stack.md).

Every e2e check that counts the lines of an element ("the label stays on one line", "at most two
lines on a phone") or states a text's height measures through this module, so a pull request, its
reviewers and CI count with the same method. A measurement says how it was taken:

    {"lines": 2, "height": 40.0, "method": "Range.getClientRects",
     "viewport": {"width": 390, "height": 844, "dpr": 1}}

`lines` counts the line boxes the element's text takes part in: a Range over each text node inside
the element gives its client rects line by line (Range.getClientRects); rects without width or
height are dropped. The rects are read in flow order, the text nodes in tree order, and each is held
against the one before it: it begins a new line when it starts left of where that one ended and
lower (the line wrapped back to its start), or lies wholly below it. A nested inline element or a
smaller font further along the same line counts once; a wrapped inline element counts each line it
takes. Vertical overlap never joins two rects into one line: with a line-height under the font's
size, the rects of successive lines overlap (review of #2447). Text-node identity alone is not the
rule, since one text node may give more than one rect on a line where its text runs in different
fonts (inferred from how Chromium lays out text runs, not observed). `height` is the element's getBoundingClientRect().height in CSS px, border and padding
included: the robust number, since it needs no grouping. `viewport` is the window's CSS px size and
its devicePixelRatio, which a PR text names with the measurement.

Limits of the method:
- Only text counts. A line holding nothing but an image, an SVG or an empty inline-block is not a
  line here, and the text of a textarea or an input is no DOM text at all (0 lines).
- Text inside an inline-block or a flex or grid item that wraps inside it counts its own lines,
  although the outer line is one.
- Text that is laid out but not seen still counts: visibility hidden, clipped by an overflow, or a
  visually hidden (clip) label; display none has no rects and counts nothing.
- vertical-align super or sub far enough off the line to lie wholly below the text before it makes
  a line of its own.
- Left-to-right text only: right-to-left and bidi text, where a line's fragments run leftwards, are
  out of scope.
- A wrapped line that starts with something other than text (an image, an inline-block) and whose
  text then starts right of where the line before ended, and still overlaps that line's last text
  vertically (a line-height under the font's size), is not seen as a new line.

Rejected for counting: height over line-height (padding, a `normal` line-height and mixed font
sizes make the division wrong), getBoundingClientRect alone (one box, no lines), scrollHeight (the
content's height, the same division). Python standard library only; the browser test is
`measure_lines_round` in e2e.py, a guard in test_e2e_harness.py.
"""

from __future__ import annotations

METHOD = "Range.getClientRects"

# The measuring function as page script: (element) => measurement. The one source of the method;
# with_measure() puts it into another page function as `measure`.
LINES_JS = """(el) => {
  const rects = [], range = document.createRange();
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    range.selectNodeContents(node);
    for (const r of range.getClientRects()) if (r.width > 0 && r.height > 0) rects.push(r);
  }
  // In flow order (text nodes in tree order, each node's rects line by line), each fragment against the
  // one before it: it begins a new line when it starts left of where that one ended and lower (the
  // line wrapped back), or lies wholly below it. Overlapping vertical extents never join two lines:
  // with a line-height under the font's size, successive lines' rects overlap.
  let lines = rects.length ? 1 : 0;
  for (let i = 1; i < rects.length; i++) {
    const prev = rects[i - 1], r = rects[i];
    if ((r.left < prev.right - 0.5 && r.top > prev.top + 0.5) || r.top >= prev.bottom - 0.5) lines++;
  }
  return { lines, height: el.getBoundingClientRect().height, method: "Range.getClientRects",
    viewport: { width: window.innerWidth, height: window.innerHeight, dpr: window.devicePixelRatio } };
}"""


def with_measure(fn: str) -> str:
    """The page function `fn` with the measuring function bound as `measure` inside it; `fn` takes one argument."""
    return "(arg) => { const measure = " + LINES_JS + "; return (" + fn + ")(arg); }"


def measured_text(m: dict) -> str:
    """A measurement as a report states it: the count, the height, the method and the whole viewport."""
    v = m["viewport"]
    return (f"{m['lines']} line(s), {m['height']:.1f} px high, by {m['method']} "
            f"at {v['width']}x{v['height']} CSS px, devicePixelRatio {v['dpr']}")


def measure(locator) -> dict:
    """The lines, height, method and viewport of the one element `locator` names."""
    return locator.evaluate(LINES_JS)


def measure_all(page, selector: str) -> list[dict]:
    """The measurement of every element `selector` matches, in document order."""
    return page.evaluate(with_measure("(sel) => Array.from(document.querySelectorAll(sel)).map((el) => measure(el))"), selector)
