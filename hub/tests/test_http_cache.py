"""`http_cache`: the one `If-None-Match` rule the hub's own `304` answers use (RFC 9110
§13.1.2, the weak comparison)."""

from __future__ import annotations

import pytest

from maity_hub import http_cache

TAG = '"abc"'


@pytest.mark.parametrize(
    "header",
    ['"abc"', 'W/"abc"', "*", " * ", '"x", "abc"', '"x",W/"abc"', ' "abc" ,"y"'],
)
def test_a_header_that_names_the_tag_or_is_a_star_matches(header: str) -> None:
    assert http_cache.names(header, TAG)


@pytest.mark.parametrize(
    "header",
    [None, "", '"abd"', "abc", 'W/"abd"', "W/*", '"x", "y"', 'w/"abc"', '"abc"x'],
)
def test_any_other_header_does_not(header: str | None) -> None:
    assert not http_cache.names(header, TAG)
