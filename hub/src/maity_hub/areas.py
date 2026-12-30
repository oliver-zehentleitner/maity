"""A repository path as a card's `area`, a member's `areas` and an expert's `expert_sources`
take it (docs/api.md §6.2, §6.4): one check for all three, `invalid_path` where it fails."""

from __future__ import annotations

import re

# A repository path; nothing that could leave a code span in the join page.
AREA = re.compile(r"[A-Za-z0-9._/-]{1,255}")


def area_ok(path: str) -> bool:
    """`path` is made of `AREA`'s characters and no segment of it starts with `..`: `..`,
    `..x` and `a/..x` are refused alike, `a..b` and `a/b..` are taken (the owner,
    tsk-12ar0qkfg95p). Checked when a path is written; a stored one is read as it is."""
    return AREA.fullmatch(path) is not None and not any(
        segment.startswith("..") for segment in path.split("/")
    )
