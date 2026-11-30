#!/usr/bin/env python3
"""The lock check of hub/, cli/, web/ and tools/: one recipe for the four Makefiles' `lock-check`.

    python3 ../tools/lock_check.py locks [--copy FILE...] --lock LOCK... -- COMMAND...
    python3 ../tools/lock_check.py pins NAME PYPROJECT IN_FILE [--extra EXTRA]

`locks`, run from a package's directory, copies every --copy and --lock file into a temporary
mirror of the repository (so a path such as ../hub/requirements/dev.txt, which the files name in
their comments and constraints, stays the same relative path), drops the hash lines of the --lock
copies, runs COMMAND in the mirror of the package's directory, and compares each --lock with its
recompiled copy (`diff -u`, in the order given; the first difference fails, exit 1). COMMAND is
the package's own `make lock` (or the hub's `_lock`), so the check compiles exactly what `make lock`
writes, with each Makefile's uv flags and Python version. The hashes are dropped because uv keeps
the ones it is given: a hash edited by hand would pass, this way every hash is fetched again.

`pins` holds a build backend to one exact version: PYPROJECT's [build-system] requires, IN_FILE
and, with --extra, the extra must each have exactly one entry for NAME (compared as PEP 503
names), an unconditional exact pin `NAME==VERSION` (no wildcard, marker, extras or second
specifier; in IN_FILE a trailing `# comment` is allowed), [build-system] requires may list
nothing else, and the pins must be the same, so a
build from the sdist uses the backend the release was built with. Exit 1 naming what is wrong.

Standard library only, Python 3.11 or newer (tomllib).
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HASH_LINE = re.compile(rb"^ *--hash=")
CONTINUATION = re.compile(rb" \\$")
REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
EXACT_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==[0-9][0-9A-Za-z.!+_-]*\Z")
COMMENT = re.compile(r"(?:^|\s)#.*")


def strip_hashes(data: bytes) -> bytes:
    """The lock without its hash lines and without the ` \\` that continued a line into them."""
    kept = [CONTINUATION.sub(b"", line) for line in data.split(b"\n") if not HASH_LINE.match(line)]
    return b"\n".join(kept)


def in_repository(path: Path) -> Path:
    """path relative to the repository root; a file outside it has no place in the mirror."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(ROOT)
    except ValueError:
        raise SystemExit(f"lock-check: {path} is outside the repository {ROOT}") from None


def locks(copies: list[str], lock_files: list[str], command: list[str]) -> int:
    here = Path.cwd()
    package = in_repository(here)
    with tempfile.TemporaryDirectory(prefix="lock-check.") as tmp:
        mirror = Path(tmp)
        (mirror / package).mkdir(parents=True, exist_ok=True)
        for name in [*copies, *lock_files]:
            source = here / name
            if not source.is_file():
                raise SystemExit(f"lock-check: no file {name}")
            target = mirror / in_repository(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            if name in lock_files:
                target.write_bytes(strip_hashes(source.read_bytes()))
            else:
                shutil.copyfile(source, target)
        done = subprocess.run(command, cwd=mirror / package)
        if done.returncode != 0:
            return done.returncode
        for name in lock_files:
            recompiled = mirror / in_repository(here / name)
            if subprocess.run(["diff", "-u", name, str(recompiled)]).returncode != 0:
                return 1
    return 0


def normalized(name: str) -> str:
    """A project name as PEP 503 compares it: case and runs of `-`, `_` and `.` do not count."""
    return re.sub(r"[-_.]+", "-", name).lower()


def entries(name: str, requirements: list[str]) -> list[str]:
    """The requirements that name the project `name`, stripped of surrounding blanks."""
    found = []
    for text in requirements:
        head = REQUIREMENT_NAME.match(text.strip())
        if head and normalized(head.group(0)) == normalized(name):
            found.append(text.strip())
    return found


def in_requirements(text: str) -> list[str]:
    """The requirement lines of a .in file, without blank lines and `#` comments; as in pip, a
    comment starts at a `#` at the start of the line or after a blank."""
    return [kept for line in text.splitlines() if (kept := COMMENT.sub("", line).strip())]


def pins(name: str, pyproject: str, in_file: str, extra: str | None) -> int:
    with open(pyproject, "rb") as handle:
        meta = tomllib.load(handle)
    with open(in_file, encoding="utf-8") as handle:
        in_text = handle.read()
    requires = meta["build-system"]["requires"]
    backend = entries(name, requires)
    pinned = entries(name, in_requirements(in_text))
    sources = [("[build-system] requires", backend), (in_file, pinned)]
    if extra is not None:
        listed = entries(name, meta["project"]["optional-dependencies"][extra])
        sources.append((f"the {extra} extra", listed))
    # [build-system] holds the backend alone: anything else there an isolated build from the
    # sdist would resolve freely, outside the pins of IN_FILE.
    wrong = []
    others = [r.strip() for r in requires if r.strip() not in backend]
    if others:
        wrong.append(
            f"lock-check: [build-system] requires lists {others} besides {name};"
            " it holds only the pinned backend"
        )
    # Each source names the backend once, as name==VERSION and nothing else: a wildcard, a marker,
    # extras or a second specifier would let an isolated build from the sdist pick another
    # backend than the hashed release build.
    for where, found in sources:
        if len(found) != 1:
            wrong.append(f"lock-check: {where} has {len(found)} entries for {name} {found}, not one")
        elif not EXACT_PIN.match(found[0]):
            wrong.append(
                f"lock-check: {where} has {found[0]!r}, not an exact pin {name}==VERSION"
                " (no wildcard, marker, extras or second specifier)"
            )
    if wrong:
        print("\n".join(wrong), file=sys.stderr)
        return 1
    if extra is None:
        if backend == pinned:
            return 0
        print(
            f"lock-check: [build-system] requires {backend}, {in_file} pins {pinned}",
            file=sys.stderr,
        )
        return 1
    if backend == pinned == listed:
        return 0
    print(
        f"lock-check: [build-system] requires {backend}, the {extra} extra {listed}, "
        f"{in_file} pins {pinned}",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["locks"]:
        if "--" not in argv:
            raise SystemExit("lock-check: locks needs `-- COMMAND...` after its files")
        split = argv.index("--")
        command = argv[split + 1 :]
        parser = argparse.ArgumentParser(prog="lock_check.py locks")
        parser.add_argument("--copy", nargs="+", default=[])
        parser.add_argument("--lock", nargs="+", required=True)
        args = parser.parse_args(argv[1:split])
        if not command:
            raise SystemExit("lock-check: locks needs a COMMAND after --")
        return locks(args.copy, args.lock, command)
    if argv[:1] == ["pins"]:
        parser = argparse.ArgumentParser(prog="lock_check.py pins")
        parser.add_argument("name")
        parser.add_argument("pyproject")
        parser.add_argument("in_file")
        parser.add_argument("--extra")
        args = parser.parse_args(argv[1:])
        return pins(args.name, args.pyproject, args.in_file, args.extra)
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
