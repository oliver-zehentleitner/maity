"""One way to measure an element's rendered lines and height in the e2e suite (web/context/stack.md).

Every e2e check that counts the lines of an element ("the label stays on one line", "at most two
lines on a phone") or states a text's height measures through this module, so a pull request, its
reviewers and CI count with the same method. A measurement says how it was taken:

    {"lines": 2, "height": 40.0, "method": "Range.getClientRects",
     "viewport": {"width": 390, "height": 844, "dpr": 1}}

`lines` counts the line boxes the element's text takes part in: a Range over each text node inside
the element gives one client rect per line fragment (Range.getClientRects); rects without width or
height are dropped, and rects whose vertical middles fall inside each other's extents are one line,
so a nested inline element, a smaller font or a wrapped inline element's fragments on the same line
count once. `height` is the element's getBoundingClientRect().height in CSS px, border and padding
included: the robust number, since it needs no grouping. `viewport` is the window's CSS px size and
its devicePixelRatio, which a PR text names with the measurement.

Limits of the method:
- Only text counts. A line holding nothing but an image, an SVG or an empty inline-block is not a
  line here, and the text of a textarea or an input is no DOM text at all (0 lines).
- Text inside an inline-block or a flex or grid item that wraps inside it counts its own lines,
  although the outer line is one.
- Text that is laid out but not seen still counts: visibility hidden, clipped by an overflow, or a
  visually hidden (clip) label; display none has no rects and counts nothing.
- vertical-align super or sub far enough off the line can make a line of its own.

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
  rects.sort((a, b) => a.top - b.top);
  const lines = [];
  for (const r of rects) {
    const last = lines[lines.length - 1], mid = (r.top + r.bottom) / 2;
    if (last && ((mid >= last.top && mid <= last.bottom) || ((last.top + last.bottom) / 2 >= r.top && (last.top + last.bottom) / 2 <= r.bottom))) {
      last.top = Math.min(last.top, r.top); last.bottom = Math.max(last.bottom, r.bottom);
    } else lines.push({ top: r.top, bottom: r.bottom });
  }
  return { lines: lines.length, height: el.getBoundingClientRect().height, method: "Range.getClientRects",
    viewport: { width: window.innerWidth, height: window.innerHeight, dpr: window.devicePixelRatio } };
}"""


def with_measure(fn: str) -> str:
    """The page function `fn` with the measuring function bound as `measure` inside it; `fn` takes one argument."""
    return "(arg) => { const measure = " + LINES_JS + "; return (" + fn + ")(arg); }"


def measure(locator) -> dict:
    """The lines, height, method and viewport of the one element `locator` names."""
    return locator.evaluate(LINES_JS)


def measure_all(page, selector: str) -> list[dict]:
    """The measurement of every element `selector` matches, in document order."""
    return page.evaluate(with_measure("(sel) => Array.from(document.querySelectorAll(sel)).map((el) => measure(el))"), selector)
