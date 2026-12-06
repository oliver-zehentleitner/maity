"""The shape of a handle, a slug, a full name and a path token, as the CLI and the runner check it.

Shape checks only: what is printed, stored or taken as a path segment must look like a name;
whether the name exists is the hub's to say. One bound per kind, the hub's own (hub
`models.py`, `namespace.py`, `routes/placements.py`), so the CLI takes no name the hub never
issues:

- `HANDLE`, 2 to 31 characters: a person's, an organisation's or an agent's handle, their
  aliases included (the hub's `HANDLE_PATTERN`).
- `SLUG`, 2 to 63 characters: a project's slug (the hub's `SLUG_PATTERN`).
- `FULL_NAME`, `<owner's handle>/<slug>`: a project's full name (the hub's
  `namespace.FULL_NAME`).
- `GLOBAL_NAME`, `<owner's handle>/<handle>`: an agent's name across owners (docs/api.md §6.3).
- `TOKEN`, 1 to 63 characters: no handle and no slug, but what the runner takes as a path
  segment: a clone's name (the hub's `CLONE_PATTERN`) and a project's id.

Every pattern is for `fullmatch`, the whole string and nothing else. They are still anchored
with `^` and `$`, as the hub writes them, and with `$` a `match` would also take one trailing
newline: never call `match` on these. No flag: the classes are literal ASCII ranges, so
`re.ASCII` changes nothing here.

Standard library only: `maity.runner.scratchop` imports this and runs with `-I`.
"""

from __future__ import annotations

import re

# Two to 31 characters: the hub's HANDLE_PATTERN.
HANDLE_TEXT = r"[a-z0-9][a-z0-9-]{1,30}"
# Two to 63 characters: the hub's SLUG_PATTERN.
SLUG_TEXT = r"[a-z0-9][a-z0-9-]{1,62}"

HANDLE = re.compile(rf"^{HANDLE_TEXT}$")
SLUG = re.compile(rf"^{SLUG_TEXT}$")
# One to 63 characters: the hub's CLONE_PATTERN.
TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# `<owner>/<slug>` (docs/api.md §6.25): a project's full name. The owner is a person or an
# organisation, by the current handle or an alias.
FULL_NAME = re.compile(rf"^{HANDLE_TEXT}/{SLUG_TEXT}$")
# `<owner>/<handle>` (docs/api.md §6.3): a team member's global name, an agent's.
GLOBAL_NAME = re.compile(rf"^{HANDLE_TEXT}/{HANDLE_TEXT}$")
