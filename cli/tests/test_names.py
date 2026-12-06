"""The shapes in `maity.names`, and that each place that checks one takes what it took before
the patterns moved there (tsk-egaycsbdwmeq)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from maity_runner import config, workspace

from maity import cli, hub, names, onboarding
from maity.runner import scratchop

REPO = Path(names.__file__).resolve().parents[3]
LONG, TOO_LONG = "a" * 63, "a" * 64

NOT_A_NAME = ["", "-a", "A", "a_b", "a.b", "a b", "a/b", "ä", TOO_LONG]


@pytest.mark.parametrize("value", ["a", "0", "ab", "a-", "a-b", "0-9", LONG])
def test_a_name_is_one_to_63_characters(value: str) -> None:
    assert names.NAME.fullmatch(value)


@pytest.mark.parametrize("value", NOT_A_NAME)
def test_what_is_no_name(value: str) -> None:
    assert not names.NAME.fullmatch(value)
    assert not names.SLUG.fullmatch(value)


def test_a_slug_is_a_name_of_two_characters_at_least() -> None:
    assert not names.SLUG.fullmatch("a")
    assert names.SLUG.fullmatch("ab") and names.SLUG.fullmatch("a-") and names.SLUG.fullmatch(LONG)


def test_the_slug_is_the_hubs() -> None:
    models = (REPO / "hub" / "src" / "maity_hub" / "models.py").read_text(encoding="utf-8")
    found = re.findall(r'^SLUG_PATTERN = r"(.+)"$', models, re.MULTILINE)
    assert found == [names.SLUG.pattern]


@pytest.mark.parametrize("value", ["a/b", "ab/cd", f"{LONG}/{LONG}", "0/0", "a-/b-"])
def test_a_full_name_is_two_names_and_a_slash(value: str) -> None:
    assert names.FULL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["", "a", "a/", "/b", "a/b/c", "a//b", "A/b", "a/B", "-a/b", "a/-b", "a /b", "a/b#1",
     f"{TOO_LONG}/b", f"a/{TOO_LONG}"],
)  # fmt: skip
def test_what_is_no_full_name(value: str) -> None:
    assert not names.FULL_NAME.fullmatch(value)
    assert not names.SLUG_FULL_NAME.fullmatch(value)


def test_the_runner_s_configured_full_name_needs_two_characters_on_each_side() -> None:
    for value in ("a/b", "ab/c", "a/bc"):
        assert names.FULL_NAME.fullmatch(value) and not names.SLUG_FULL_NAME.fullmatch(value)
    assert names.SLUG_FULL_NAME.fullmatch("ab/cd")
    assert names.SLUG_FULL_NAME.fullmatch(f"{LONG}/{LONG}")


def test_match_takes_one_trailing_newline_and_fullmatch_none() -> None:
    """The places that have always used `match` keep that; the others take the whole string."""
    for pattern, value in ((names.NAME, "a\n"), (names.FULL_NAME, "a/b\n")):
        assert pattern.match(value) and not pattern.fullmatch(value)
        assert not pattern.match(value + "\n") and not pattern.match("\n" + value)


def test_every_place_checks_with_the_shared_pattern_of_its_own_bound() -> None:
    assert onboarding._GLOBAL_NAME is names.FULL_NAME
    assert workspace.FULL_NAME is names.FULL_NAME
    assert scratchop.TOKEN is names.NAME and workspace.TOKEN is names.NAME
    assert config.SLUG is names.SLUG
    assert config.FULL_NAME is names.SLUG_FULL_NAME


def test_an_ambiguous_mention_shows_names_of_one_to_63_characters() -> None:
    shown = hub._ambiguous(
        {"a": ["o/n", f"{LONG}/{LONG}", f"{TOO_LONG}/n", "o/n#1"], LONG: ["x/y"], TOO_LONG: ["x/y"]}
    )
    assert shown.splitlines()[1:3] == [
        f"  @a could mean: @o/n, @{LONG}/{LONG}",
        f"  @{LONG} could mean: @x/y",
    ]
    assert TOO_LONG not in shown and "#1" not in shown


@pytest.mark.parametrize("value", ["a", LONG, "a/b", f"{LONG}/{LONG}"])
def test_a_project_header_is_a_name_or_a_full_name(value: str) -> None:
    assert hub.HEADER_PROJECT.fullmatch(value)


@pytest.mark.parametrize("value", ["", "a/", "a/b/c", "a\n", TOO_LONG, f"a/{TOO_LONG}", "A"])
def test_what_is_no_project_header(value: str) -> None:
    assert not hub.HEADER_PROJECT.fullmatch(value)


@pytest.mark.parametrize(
    "handle, found",
    [("ab", True), (LONG, True), ("a", False), (TOO_LONG, False), ("Ab", False), ("-ab", False)],
)
def test_the_join_page_s_handle_row_takes_two_to_63_characters(handle: str, found: bool) -> None:
    page = f"| Field | Value |\n| Your handle | `{handle}` |\n| Project | `x` |\n"
    match = cli._PAGE_HANDLE.search(page)
    assert (match is not None) is found
    if match:
        assert match.group(1) == handle
