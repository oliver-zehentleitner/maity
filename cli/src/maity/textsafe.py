"""Text from elsewhere made safe to print, and the dict access every reader of hub JSON needs.

Nearly every string the CLI prints was written by someone else: the hub's answers, cards,
messages, forge and git output. Before any of it reaches the terminal it goes through here:

- `clean`: terminal escapes, other control characters and bidi overrides are shown as visible
  escapes, so nothing can move the cursor, erase a line or reorder what the reader sees;
- `quote`: text that may span lines, every line behind `> `;
- `inline`: a field printed inside a line, collapsed onto that line.

`get` and `obj` read a JSON value without trusting its shape.

A leaf module: it imports nothing from maity, so every other module can import it at the top
(clonecheck, which proc and state import, among them). Not `show`: the command modules (once
`cli.py`) have local names `show` that would hide a module of that name.
"""

from __future__ import annotations

from typing import Any

# Characters a terminal acts on rather than shows, plus the Unicode line and paragraph
# separators, which some readers break lines on. Kept: newline (handled by quote/inline) and
# tab (it can only move right).
_BIDI = {0x061C, 0x200E, 0x200F, 0x2028, 0x2029, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}


def _visible(ch: str) -> str:
    code = ord(ch)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def dangerous(ch: str) -> bool:
    """A control, C1 or bidi character, a Unicode tag or a lone surrogate: tags spell ASCII no
    reader sees, and a surrogate can't be encoded for output, so printing it would crash."""
    code = ord(ch)
    return (
        (code < 0x20 and ch not in "\n\t")
        or code == 0x7F
        or 0x80 <= code <= 0x9F
        or code in _BIDI
        or 0xD800 <= code <= 0xDFFF
        or 0xE0000 <= code <= 0xE007F
    )


def clean(text: Any) -> str:
    """`text` as a string with every character `dangerous` names shown as an escape."""
    return "".join(_visible(ch) if dangerous(ch) else ch for ch in str(text))


def inline(text: Any) -> str:
    """A field printed inside a line: cleaned, its line breaks shown as `\\n`."""
    return clean(text).replace("\n", "\\n")


def quote(text: Any) -> list[str]:
    """Every line of `text`, cleaned, behind `> `, so nothing in it reads as a line of output."""
    lines = clean(text).rstrip("\n").split("\n")
    return [f"> {line}".rstrip() for line in lines]


def get(data: Any, *keys: str) -> Any:
    """`data[k1][k2]…`, or None where a level is missing or not a dict."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def obj(data: Any) -> dict[str, Any]:
    """`data` when it is a dict, else an empty one."""
    return data if isinstance(data, dict) else {}
