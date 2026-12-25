"""The whole-number options share one argparse type (`commands.common._whole`): ASCII digits
only, and one message per refusal, `<low> to <high>, not '<value>'` or `>= <low>, not
'<value>'`. Pinned per option on its bounds, through the real parser."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from maity.commands.api import UUID_MAX
from maity.commands.common import CHAT_PAGE_MAX
from maity.parser import build_parser

ARABIC_12 = chr(0x0661) + chr(0x0662)  # Arabic-Indic one, two: isdigit(), int() reads 12
FULLWIDTH_5 = chr(0xFF15)

# option, the command line around the value, its prefix in the error, dest, low, high
BOUNDED: list[tuple[str, Callable[[str], list[str]], str, str, int, int]] = [
    ("chat --limit", lambda v: ["chat", "cnv-1", "--limit", v],
     "maity chat: error: argument --limit", "limit", 1, CHAT_PAGE_MAX),
    ("messages --limit", lambda v: ["messages", "--limit", v],
     "maity messages: error: argument --limit", "limit", 1, 200),
    ("ticker --limit", lambda v: ["ticker", "--limit", v],
     "maity ticker: error: argument --limit", "limit", 1, 200),
    ("placement stop --grace", lambda v: ["placement", "stop", "agent-f", "--grace", v],
     "maity placement stop: error: argument --grace", "grace", 0, 900),
    ("uuid -n", lambda v: ["uuid", "-n", v],
     "maity uuid: error: argument -n", "count", 1, UUID_MAX),
]  # fmt: skip

SEQ: list[tuple[str, Callable[[str], list[str]], str, str]] = [
    ("messages --after", lambda v: ["messages", "--after", v],
     "maity messages: error: argument --after", "after"),
    ("messages --before", lambda v: ["messages", "--before", v],
     "maity messages: error: argument --before", "before"),
    ("chat --after", lambda v: ["chat", "cnv-1", "--after", v],
     "maity chat: error: argument --after", "after"),
    ("chat --before", lambda v: ["chat", "cnv-1", "--before", v],
     "maity chat: error: argument --before", "before"),
    ("say --in-reply-to", lambda v: ["say", "agent-f", "hi", "--in-reply-to", v],
     "maity say: error: argument --in-reply-to", "in_reply_to"),
]  # fmt: skip

REFUSED = ["abc", "+5", " 5 ", "1_0", ARABIC_12, FULLWIDTH_5, "0x10", "1.0", ""]


def _parsed(argv: list[str], dest: str) -> int:
    value = getattr(build_parser().parse_args(argv), dest)
    assert isinstance(value, int)
    return value


def _refusal(capsys: pytest.CaptureFixture[str], argv: list[str]) -> str:
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(argv)
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert out == ""
    return err.rstrip("\n").splitlines()[-1]


@pytest.mark.parametrize(("name", "argv", "prefix", "dest", "low", "high"), BOUNDED)
def test_bounded_accepts_its_bounds(
    name: str, argv: Callable[[str], list[str]], prefix: str, dest: str, low: int, high: int
) -> None:
    assert _parsed(argv(str(low)), dest) == low
    assert _parsed(argv(str(high)), dest) == high
    assert _parsed(argv("0" + str(high)), dest) == high  # a leading zero is still ASCII digits


@pytest.mark.parametrize(("name", "argv", "prefix", "dest", "low", "high"), BOUNDED)
def test_bounded_refuses_past_its_bounds(
    capsys: pytest.CaptureFixture[str],
    name: str,
    argv: Callable[[str], list[str]],
    prefix: str,
    dest: str,
    low: int,
    high: int,
) -> None:
    for value in (str(low - 1), str(high + 1), "9" * 5000):
        assert _refusal(capsys, argv(value)) == f"{prefix}: {low} to {high}, not {value!r}"


@pytest.mark.parametrize("value", REFUSED)
@pytest.mark.parametrize(("name", "argv", "prefix", "dest", "low", "high"), BOUNDED)
def test_bounded_refuses_what_is_not_ascii_digits(
    capsys: pytest.CaptureFixture[str],
    name: str,
    argv: Callable[[str], list[str]],
    prefix: str,
    dest: str,
    low: int,
    high: int,
    value: str,
) -> None:
    assert _refusal(capsys, argv(value)) == f"{prefix}: {low} to {high}, not {value!r}"


@pytest.mark.parametrize(("name", "argv", "prefix", "dest"), SEQ)
def test_seq_accepts_zero_and_up(
    name: str, argv: Callable[[str], list[str]], prefix: str, dest: str
) -> None:
    assert _parsed(argv("0"), dest) == 0
    assert _parsed(argv("1"), dest) == 1
    assert _parsed(argv("9" * 30), dest) == int("9" * 30)  # no upper bound


@pytest.mark.parametrize("value", ["-1", *REFUSED])
@pytest.mark.parametrize(("name", "argv", "prefix", "dest"), SEQ)
def test_seq_refuses_a_negative_and_what_is_not_ascii_digits(
    capsys: pytest.CaptureFixture[str],
    name: str,
    argv: Callable[[str], list[str]],
    prefix: str,
    dest: str,
    value: str,
) -> None:
    assert _refusal(capsys, argv(value)) == f"{prefix}: >= 0, not {value!r}"
