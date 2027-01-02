#!/usr/bin/env python3
"""The hub's release list with its notes for agents, from CHANGELOG.md (docs/api.md §5.2,
`whats_new`, "The release list and the notes").

The hub ships, inside its package, the list of its releases in the order of CHANGELOG.md, each
with its version and date as the headings `## [<version>] - <date>` write them, the address of
its section (`changes`, the anchor the dashboard's "All changes" opens, web/tools/whats_new.py)
and its notes: the bullets of the section that begin `- agents: `, in the section's order, the
text after that prefix with its wrapped lines joined by one space. Every release is listed, also
one without a note, since the hub compares an instance's mark by its place in this list.

    python3 tools/agent_notes.py write    write hub/src/maity_hub/agent_notes.json
    python3 tools/agent_notes.py check    exit 1 while that file is not the current build

`check` runs in CI's changelog job on every pull request, so a release that folds the changelog
without `write` stays red. A note that is empty or longer than 300 characters fails both: the
hub never cuts inside a note. A version with two release headings fails both too: the hub finds
a mark by its version, so the list holds each version once. Lines in fenced code (``` or ~~~,
also indented under a list item) are code: no heading, bullet or note is read there, and a fence
ends the note before it. Python 3.11+, standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
TARGET = ROOT / "hub" / "src" / "maity_hub" / "agent_notes.json"
CHANGES = "https://github.com/oliver-zehentleitner/maity/blob/main/CHANGELOG.md#"
HEADING = re.compile(r"^## \[([^\]]+)\] - (\d{4}-\d{2}-\d{2})\s*$")
# tools/changelog.py VERSION_RE, the release tool's pattern.
VERSION = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+|[-+][0-9A-Za-z.+-]+)?$")
# A fence line, also indented under a list item: its run of ``` or ~~~ and what follows it.
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
PREFIX = "- agents: "
NOTE_MAX = 300  # characters of one note (docs/api.md §1.7)
GENERATED = "tools/agent_notes.py from CHANGELOG.md; do not edit"


def anchor(version: str, date: str) -> str:
    """GitHub's anchor of `## [<version>] - <date>`, as web/tools/whats_new.py makes it."""
    return re.sub(r"[^\w\- ]", "", f"[{version}] - {date}".lower()).replace(" ", "-")


def build(changelog: str) -> tuple[dict[str, object], list[str]]:
    """(the file's content, the problems). The releases come newest first, as CHANGELOG.md
    lists them; what stands under `## [Unreleased]` belongs to no release yet."""
    releases: list[dict[str, object]] = []
    problems: list[str] = []
    notes: list[str] | None = None
    note: list[str] | None = None
    note_line = 0
    fence: str | None = None  # the opening run of the open fence
    seen: dict[str, int] = {}  # version -> the line of its first release heading

    def close() -> None:
        nonlocal note
        if note is not None and notes is not None:
            text = " ".join(part.strip() for part in note).strip()
            if not text:
                problems.append(f"CHANGELOG.md:{note_line}: an `- agents: ` bullet without text")
            elif len(text) > NOTE_MAX:
                problems.append(
                    f"CHANGELOG.md:{note_line}: an `- agents: ` note of {len(text)} characters, "
                    f"at most {NOTE_MAX}"
                )
            else:
                notes.append(text)
        note = None

    for number, line in enumerate(changelog.splitlines(), start=1):
        if fence is not None:
            closing = FENCE.match(line)
            if (
                closing
                and closing.group(1)[0] == fence[0]
                and len(closing.group(1)) >= len(fence)
                and not closing.group(2).strip()
            ):
                fence = None
            continue  # code: no heading, bullet or note
        if not line.strip():
            continue  # a separator, as tools/changelog.py reads one
        opening = FENCE.match(line)
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            close()
            fence = opening.group(1)
            continue
        if line.startswith("#"):
            close()
            heading = HEADING.match(line)
            if heading and VERSION.match(heading.group(1)):
                version, date = heading.group(1), heading.group(2)
                if version in seen:
                    problems.append(
                        f"CHANGELOG.md:{number}: release {version} has a heading already at "
                        f"line {seen[version]}; a version is listed once"
                    )
                seen.setdefault(version, number)
                notes = []
                releases.append(
                    {
                        "version": version,
                        "date": date,
                        "changes": CHANGES + anchor(version, date),
                        "notes": notes,
                    }
                )
            elif line.startswith("## "):
                notes = None  # `[Unreleased]`, or a heading that is no release
            continue
        if line.startswith("- "):
            close()
            if notes is not None and (line.startswith(PREFIX) or line.rstrip() == PREFIX.rstrip()):
                note, note_line = [line[len(PREFIX) - 1 :]], number
            continue
        if note is not None and line[:1] in (" ", "\t"):
            note.append(line)
            continue
        close()
    close()
    if not releases:
        problems.append("CHANGELOG.md has no release heading `## [<version>] - <date>`")
    return {"generated_by": GENERATED, "releases": releases}, problems


def render(content: dict[str, object]) -> str:
    return json.dumps(content, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("write", "check"):
        print(__doc__, file=sys.stderr)
        return 2
    content, problems = build(CHANGELOG.read_text(encoding="utf-8"))
    for problem in problems:
        print(f"agent_notes: {problem}", file=sys.stderr)
    if problems:
        return 1
    text = render(content)
    if argv[0] == "write":
        TARGET.write_text(text, encoding="utf-8")
        print(f"agent_notes: wrote {TARGET.relative_to(ROOT)}")
        return 0
    current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else None
    if current != text:
        print(
            f"agent_notes: {TARGET.relative_to(ROOT)} is not the current build of CHANGELOG.md; "
            "run `python3 tools/agent_notes.py write`",
            file=sys.stderr,
        )
        return 1
    print(f"agent_notes: {TARGET.relative_to(ROOT)} is current")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
