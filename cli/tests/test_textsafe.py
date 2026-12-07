"""The terminal-escape guard and the dict helpers in their leaf module, `maity.textsafe`.

The functions moved here from `onboarding` unchanged (tsk-kg27jk3305bn, item 4): every
expected value below is spelled out, so a change to what is escaped fails here. Characters
are written with `chr`, never literally, so the source holds nothing a reader cannot see.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from maity import onboarding, textsafe

ESC, BEL, CSI = chr(0x1B), chr(0x07), chr(0x9B)

# Every code point `dangerous` names, as inclusive ranges: C0 controls but tab and newline,
# DEL and the C1 controls, the bidi marks, overrides and isolates, the line and paragraph
# separators, the surrogates and the Unicode tags.
DANGEROUS = [
    (0x00, 0x08), (0x0B, 0x1F), (0x7F, 0x9F), (0x061C, 0x061C), (0x200E, 0x200F),
    (0x2028, 0x202E), (0x2066, 0x2069), (0xD800, 0xDFFF), (0xE0000, 0xE007F),
]  # fmt: skip


def test_the_module_imports_nothing_from_maity() -> None:
    """A leaf: every module can import it at the top, so no import cycle runs through it."""
    tree = ast.parse(Path(textsafe.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative import"
            imported.append(node.module or "")
    assert imported  # the walk saw the imports
    assert not [name for name in imported if name.split(".")[0] == "maity"]


def test_dangerous_names_exactly_the_listed_code_points() -> None:
    expected = {code for low, high in DANGEROUS for code in range(low, high + 1)}
    found = {code for code in range(0x110000) if textsafe.dangerous(chr(code))}
    assert found == expected


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("plain " + chr(0xE9), "plain " + chr(0xE9)),
        ("a\tb\nc", "a\tb\nc"),  # tab and newline stay
        (f"x{ESC}[2Jy", "x\\x1b[2Jy"),
        (f"{ESC}]52;c;aGk={BEL}", "\\x1b]52;c;aGk=\\x07"),  # OSC 52 with its BEL
        (chr(0x00) + "\r" + chr(0x7F), "\\x00\\x0d\\x7f"),
        (chr(0x80) + CSI + "31m" + chr(0x9F), "\\x80\\x9b31m\\x9f"),
        (chr(0xA0), chr(0xA0)),  # no-break space: printable
        (chr(0x061C) + chr(0x200E) + chr(0x200F), "\\u061c\\u200e\\u200f"),
        (chr(0x200B) + chr(0x200C) + chr(0x200D) + chr(0xFEFF),  # zero-width: kept
         chr(0x200B) + chr(0x200C) + chr(0x200D) + chr(0xFEFF)),
        ("a" + chr(0x2028) + "b" + chr(0x2029) + "c", "a\\u2028b\\u2029c"),
        (chr(0x202A) + chr(0x202E) + chr(0x202F), "\\u202a\\u202e" + chr(0x202F)),
        (chr(0x2066) + chr(0x2069) + chr(0x206A), "\\u2066\\u2069" + chr(0x206A)),
        (chr(0xD800) + chr(0xDFFF), "\\ud800\\udfff"),  # lone surrogates
        (chr(0xE0000) + chr(0xE0041) + chr(0xE007F) + chr(0xE0080),
         "\\ue0000\\ue0041\\ue007f" + chr(0xE0080)),  # tags; past them a printable one
        (12, "12"),
        (None, "None"),
    ],
)  # fmt: skip
def test_clean_shows_each_dangerous_character_as_an_escape(text: object, shown: str) -> None:
    assert textsafe.clean(text) == shown


def test_inline_and_quote() -> None:
    assert textsafe.inline(f"a\r\nb{ESC}") == "a\\x0d\\nb\\x1b"
    assert textsafe.inline(f"one{chr(0x2028)}two") == "one\\u2028two"
    assert textsafe.quote(f"one\n{ESC}[31mtwo\n\n") == ["> one", "> \\x1b[31mtwo"]
    assert textsafe.quote("a\n\nb ") == ["> a", ">", "> b"]
    assert textsafe.quote("") == [">"]


def test_get_and_obj() -> None:
    data = {"a": {"b": 1}, "l": [1]}
    assert textsafe.get(data, "a", "b") == 1
    assert textsafe.get(data, "a", "x") is None
    assert textsafe.get(data, "l", "x") is None
    assert textsafe.get(None, "a") is None
    assert textsafe.get(data) is data
    assert textsafe.obj(data) is data
    assert textsafe.obj([1]) == {} and textsafe.obj(None) == {}


def test_onboarding_renders_with_the_same_functions() -> None:
    """onboarding imports the cleaners it uses rather than keeping copies of them."""
    for name in ("clean", "inline", "quote", "get", "obj"):
        assert getattr(onboarding, name) is getattr(textsafe, name)
