"""TOML text the runner writes: the starter configurations (install, `pair`) and the coding
tool's `config.toml` (adapters.codex_config). Its own module, so the adapters need not import
the installer."""

from __future__ import annotations


def toml_str(text: str) -> str:
    """A TOML basic string, for a value or a quoted key. Not `json.dumps`: it writes a
    character outside the BMP as a surrogate pair, which TOML refuses, and then the whole file
    is unreadable. Every other character is written as itself, except the quote, the backslash
    and the control characters (DEL included), which TOML requires escaped."""
    out = []
    for ch in text:
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'
