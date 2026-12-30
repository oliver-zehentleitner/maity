"""A human's seen release (docs/api.md §5.1 "Seen release"): the newest release the person has
seen in the dashboard's "What's new", so that another device or a later sign-in marks only
what came after it.

The hub keeps the version and judges nothing: it does not compare it with its own version or
with any list. The dashboard compares by the order of its own release list. One string on the
human's row (`human.seen_release`), NULL until the person marks a release seen."""

from __future__ import annotations

import re
from typing import Any

from maity_hub.errors import invalid

# A release version as CHANGELOG.md's headings and `tools/changelog.py` write it: `0.1.3`,
# `0.1.0a13`, `1.2.0rc1`, `1.0.0-beta.2`. The same pattern as `tools/changelog.py` VERSION_RE.
VERSION = re.compile(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+|[-+][0-9A-Za-z.+-]+)?", re.ASCII)
MAX = 64  # the column's width


def checked(given: Any) -> str | None:
    """`PATCH /me`'s `seen_release`: a version replaces the stored one, `null` clears it."""
    if given is None:
        return None
    if not isinstance(given, str):
        raise invalid({"seen_release": "string_type"})
    if len(given) > MAX:
        raise invalid({"seen_release": "too_long"})
    if VERSION.fullmatch(given) is None:
        raise invalid({"seen_release": "format"})
    return given
