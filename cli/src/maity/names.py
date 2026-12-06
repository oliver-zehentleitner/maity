"""The shape of a handle, a slug and a project's full name, as the CLI and the runner check it.

Shape checks only: what is printed, stored or taken as a path segment must look like a name;
whether the name exists is the hub's to say. One place for the pattern, with the bound each
place has had: `NAME` takes one character and more than the hub issues (its
`HANDLE_PATTERN` is `{1,30}`, its `SLUG_PATTERN` `{1,62}`, hub `models.py`), `SLUG` is the
hub's slug.

Every compiled pattern is anchored with `^` and `$`. A caller that takes the whole string and
nothing else uses `fullmatch`; `match` also takes one trailing newline (`$` matches before
it), which the places that have always used `match` keep. No flag: the classes are literal
ASCII ranges, so `re.ASCII` changes nothing here.

Standard library only: `maity.runner.scratchop` imports this and runs with `-I`.
"""

from __future__ import annotations

import re

# One to 63 characters.
NAME_TEXT = r"[a-z0-9][a-z0-9-]{0,62}"
# Two to 63 characters: the hub's SLUG_PATTERN.
SLUG_TEXT = r"[a-z0-9][a-z0-9-]{1,62}"

NAME = re.compile(rf"^{NAME_TEXT}$")
SLUG = re.compile(rf"^{SLUG_TEXT}$")
# `<owner>/<name>` (docs/api.md §6.25, §6.3): a project's full name, a team member's global name.
FULL_NAME = re.compile(rf"^{NAME_TEXT}/{NAME_TEXT}$")
# The same with both parts two characters at least: what the runner's configuration takes.
SLUG_FULL_NAME = re.compile(rf"^{SLUG_TEXT}/{SLUG_TEXT}$")
