"""tools/split_check.py, the proof that the cli.py split moves code unchanged: it cuts source
into lines as Python does, and lets nothing hide in the package initializer."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "split_check.py"


@pytest.fixture(scope="module")
def split_check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("split_check", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["split_check"] = module  # its dataclass looks its module up
    spec.loader.exec_module(module)
    return module


def _texts(split_check: ModuleType, source: str) -> dict[str, str]:
    found, problems = split_check.segments(source, "t.py")
    assert problems == []
    return {",".join(s.names): s.text for s in found}


@pytest.mark.parametrize("separator", [0x2028, 0x2029, 0x85, 0x0B, 0x0C, 0x1C])
def test_a_line_separator_inside_a_line_does_not_shift_the_comparison(
    split_check: ModuleType, separator: int
) -> None:
    """Python ends a line only at \\n, \\r\\n or \\r; str.splitlines also at these, which kept
    a later change out of the slice (review of #2481): `return 1` and `return 2` compared
    equal after a docstring holding U+2028."""
    doc = f'    """a{chr(separator)}b"""\n'
    one = f"def f():\n{doc}    return 1\n\n\ndef g():\n    return 3\n"
    two = one.replace("return 1", "return 2")
    before, after = _texts(split_check, one), _texts(split_check, two)
    assert before["f"] != after["f"]
    assert before["f"].endswith("return 1\n") and after["f"].endswith("return 2\n")
    assert before["g"] == after["g"] == "def g():\n    return 3\n"


def test_line_endings_are_compared_as_they_are(split_check: ModuleType) -> None:
    unix = "def f():\n    return 1\n"
    assert _texts(split_check, unix)["f"] != _texts(split_check, unix.replace("\n", "\r\n"))["f"]
    assert split_check.physical_lines("a\r\nb\rc\nd") == ["a\r\n", "b\r", "c\n", "d"]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("", False),
        ('"""The commands."""\n', False),
        ('"""The commands."""\n\ndef f() -> None:\n    pass\n', True),
        ('"""The commands."""\nprint("loaded")\n', True),
        ("X = 1\n", True),
        ("import os\n", True),
    ],
)
def test_the_package_initializer_holds_a_docstring_at_most(
    split_check: ModuleType, tmp_path: Path, text: str, found: bool
) -> None:
    initializer = tmp_path / "__init__.py"
    initializer.write_text(text, encoding="utf-8")
    assert bool(split_check.initializer_findings(initializer)) is found
