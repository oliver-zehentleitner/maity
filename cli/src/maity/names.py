"""The shape of a handle, a slug, a full name and a path token, as the CLI and the runner check it.

Shape checks only: what is printed, stored or taken as a path segment must look like a name;
whether the name exists is the hub's to say. The CLI reads names the hub sends, so each bound
is what the hub may still hold of that kind, not only what it issues today:

- An agent's handle, and any handle the hub issues now, is 2 to 31 characters (`HANDLE_TEXT`,
  the hub's `HANDLE_PATTERN`): every writer of an agent's handle has checked that pattern.
- An owner's or a person's handle as read is 2 to 63 characters (`OWNER`): until hub commit
  cfeb2b8f (tsk-jwk25nq0e20v) the operator's `owner create` and `quickstart` took a person's
  handle of up to 63 characters and stored it, and no migration renamed such an account, so
  the hub can still name one as a project's owner, as an agent's owner or as a member.
- `SLUG`, 2 to 63 characters: a project's slug (the hub's `SLUG_PATTERN`).
- `FULL_NAME`, `<owner>/<slug>`: a project's full name (docs/api.md §6.25).
- `GLOBAL_NAME`, `<owner>/<agent's handle>`: an agent's name across owners (docs/api.md §6.3).
- `TOKEN`, 1 to 63 characters: no handle and no slug, but what the runner takes as a path
  segment: a clone's name (the hub's `CLONE_PATTERN`) and a project's id.

No name of any kind is one character. Every pattern is for `fullmatch`, the whole string and
nothing else. They are still anchored with `^` and `$`, as the hub writes them, and with `$`
a `match` would also take one trailing newline: never call `match` on these. No flag: the
classes are literal ASCII ranges, so `re.ASCII` changes nothing here.

Standard library only: `maity.runner.scratchop` imports this and runs with `-I`.
"""

from __future__ import annotations

import re

# Two to 31 characters: the hub's HANDLE_PATTERN, what a new handle and an agent's handle is.
HANDLE_TEXT = r"[a-z0-9][a-z0-9-]{1,30}"
# Two to 63 characters: an owner's or a person's handle as the hub may still hold it (the
# operator command's own pattern before hub commit cfeb2b8f).
OWNER_TEXT = r"[a-z0-9][a-z0-9-]{1,62}"
# Two to 63 characters: the hub's SLUG_PATTERN.
SLUG_TEXT = r"[a-z0-9][a-z0-9-]{1,62}"

OWNER = re.compile(rf"^{OWNER_TEXT}$")
SLUG = re.compile(rf"^{SLUG_TEXT}$")
# One to 63 characters: the hub's CLONE_PATTERN.
TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# `<owner>/<slug>` (docs/api.md §6.25): a project's full name. The owner is a person or an
# organisation, by the current handle or an alias.
FULL_NAME = re.compile(rf"^{OWNER_TEXT}/{SLUG_TEXT}$")
# `<owner>/<handle>` (docs/api.md §6.3): a team member's global name, an agent's. The owner is
# a person.
GLOBAL_NAME = re.compile(rf"^{OWNER_TEXT}/{HANDLE_TEXT}$")
