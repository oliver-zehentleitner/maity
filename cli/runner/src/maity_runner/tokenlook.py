"""What `maity-runner check` finds at a forge token file, looked at as the agents' user
(tsk-4tsssng2mzkt).

`python -I -m maity_runner.tokenlook <absolute path>` prints one JSON line and nothing else:

    {"problem": null | "<why maity would refuse the file>", "mode": null | <permission bits>,
     "own": null | true | false}

- `problem`: the file is read exactly as `maity glab mr merge` reads it at a merge
  (`forgetoken.read`: opened once, the name itself no link, a regular file, at most
  `forgetoken.TOKEN_FILE_MAX` bytes, one line with a token), and what that read refuses is the
  finding, in maity's own fixed words, which name the path and nothing the file holds. So
  `check` and the command cannot disagree about a file.
- `mode`: the permission bits of what is at the path itself (never of what a link there names),
  when it is a regular file; else null. `check` warns when group or others can read or write
  it.
- `own`: whether the user this runs as, the agents' user, owns that regular file; null with
  no mode, or where the platform has no user id to compare. `check` picks its remedy by it: a
  file of another user's that the agents' user reads through its group must keep that read.

The token is read into this process, as it is into the merge command's, and goes nowhere: it is
in no line this prints, in no exception and in no exit code. The runner's own user runs `look`
in-process in the `single` layout; where the agents have a user of their own, `check` starts
this module as that user with the runner's interpreter, as it starts `pgenv`. It is no `maity`
subcommand, so a file on an ssh host is not looked at (`check` says so).
"""

from __future__ import annotations

import json
import os
import stat
import sys
from collections.abc import Sequence
from typing import Any

from maity import forgetoken


def look(path: str) -> dict[str, Any]:
    """The findings for the token file at `path` (the module's docstring): `problem`, `mode`
    and `own`. A path the `forge_token` record could not name is a problem too, and is not
    opened."""
    named = forgetoken.Source(forgetoken.FILE, path)
    try:
        forgetoken.record_text(named)
    except ValueError:
        return {"problem": "not a path the forge_token record takes", "mode": None, "own": None}
    problem = None
    try:
        forgetoken.read(named)  # the token itself is dropped here
    except forgetoken.Refused as exc:
        problem = str(exc)
    mode, own = None, None
    try:
        info = os.lstat(path)
    except OSError:
        info = None
    if info is not None and stat.S_ISREG(info.st_mode):
        mode = stat.S_IMODE(info.st_mode)
        geteuid = getattr(os, "geteuid", None)  # POSIX only
        own = info.st_uid == geteuid() if geteuid is not None else None
    return {"problem": problem, "mode": mode, "own": own}


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: tokenlook <absolute path>", file=sys.stderr)
        return 2
    print(json.dumps(look(args[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
