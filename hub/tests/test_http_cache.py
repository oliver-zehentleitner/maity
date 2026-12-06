"""`http_cache`: the one `If-None-Match` rule the hub's own `304` answers use (RFC 9110
§13.1.2, the weak comparison)."""

from __future__ import annotations

import pytest

from maity_hub import http_cache

TAG = '"abc"'


@pytest.mark.parametrize(
    "header",
    [
        '"abc"',
        'W/"abc"',
        "*",
        " * ",
        '"x", "abc"',
        '"x",W/"abc"',
        ' "abc" ,"y"',
        '"a,b", "abc"',  # a comma inside the first tag does not hide the second
        'bad, "abc"',  # a malformed member is left out, the rest still read
        '"abc"x, "abc"',
        ',,"abc",',
    ],
)
def test_a_header_that_names_the_tag_or_is_a_star_matches(header: str) -> None:
    assert http_cache.names(header, TAG)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        '"abd"',
        "abc",
        'W/"abd"',
        "W/*",
        '"x", "y"',
        'w/"abc"',
        '"abc"x',
        '"alpha,*,omega"',  # one opaque tag holding a comma and a star (review of #2442)
        '"x,abc,y"',
        '"x, "abc"',  # the quote never closes the way a list needs
        '"x", *',  # a star is a wildcard only as the whole field
        '*, "x"',
        '"abc',
        "W/",
    ],
)
def test_any_other_header_does_not(header: str | None) -> None:
    assert not http_cache.names(header, TAG)


@pytest.mark.parametrize(
    ("header", "tags"),
    [
        ('"a", W/"b" ,"c,d"', ['"a"', '"b"', '"c,d"']),
        ('"alpha,*,omega"', ['"alpha,*,omega"']),
        ('x, "a"x, "b"', ['"b"']),
        ('"a", "b', ['"a"']),
        ("", []),
    ],
)
def test_the_list_splits_only_outside_quotes(header: str, tags: list[str]) -> None:
    assert http_cache.entity_tags(header) == tags
