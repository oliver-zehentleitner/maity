#!/usr/bin/env python3
"""Fail on invisible Unicode in the files a pull request changes.

    python3 tools/invisible_unicode.py --diff <rev>   # files changed since <rev> (CI: HEAD^1)
    python3 tools/invisible_unicode.py --all          # every tracked file (CI on main)
    python3 tools/invisible_unicode.py <path>...      # these files

Agents read pull request diffs and repository files as raw text, through git and
GitHub. A character that renders as nothing can carry text a human reviewer does not
see but a model reads (context/process.md, the entry on invisible Unicode). The hub
refuses such characters in names and short texts (docs/api.md §1.7.1,
hub/src/maity_hub/plain_text.py); this check covers files and file names.

What it flags, by class (`CLASSES` below, then every other format character, Cf):

- tag characters U+E0000–U+E007F ("ASCII smuggling");
- bidi controls U+202A–U+202E, U+2066–U+2069, U+200E, U+200F, U+061C (Trojan Source);
- zero-width characters U+200B–U+200D, U+2060, U+180E and U+FEFF;
- variation selectors U+FE00–U+FE0F, U+E0100–U+E01EF and the Mongolian ones;
- control characters (Cc) other than tab, line feed and carriage return;
- the Unicode line and paragraph separators U+2028, U+2029;
- characters that draw nothing but are letters or marks: the Hangul fillers U+115F,
  U+1160, U+3164, U+FFA0, the blank braille pattern U+2800, U+034F, U+17B4, U+17B5;
- any other format character (Cf), such as the soft hyphen U+00AD.

What it allows:

- U+FEFF as the first character of a file (a byte order mark);
- an emoji tag sequence: U+1F3F4, a subdivision id in tag characters (two tag letters
  or three tag digits, then one to four tag letters or digits, as UTS #51 and CLDR
  write it: `gbeng`, `gbsct`, `gbwls`), then U+E007F;
- U+200D between two emoji and U+FE0F after a character with an emoji form or in a
  keycap, by plain_text.py's own rule for names (`is_emoji`, `takes_vs16`), which this
  tool loads from the hub's file so the two never differ;
- the code points `ALLOWED` names for one file, for the files that hold such characters
  on purpose (tests of the hub's and the CLI's escaping, the contract's examples).

A file with a NUL byte in its first 8 KiB is skipped as binary and named on stderr (git
calls it binary by the same probe); any other file is read, a byte that is not UTF-8 as
U+FFFD, which shows. A symbolic link is never followed: its target, which git stores and
a diff shows as text, is checked like a file name. File names and link targets get none
of the exemptions above for a leading U+FEFF or for tab and line ends, and no `ALLOWED`.
Given paths must be regular files or links; anything else exits 2. A path is printed with
every flagged or unprintable character escaped (`display`), so a finding is one line, and
only files read count as checked: binary and absent entries are counted apart, their names
checked. Standard library only; this file
holds none of the characters it flags, each is written as a number. Prints every finding as
`file:line:column: U+XXXX NAME (class)`, the column counted in characters from 1, and
exits 1; exits 2 when git or the arguments fail.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
PLAIN_TEXT = ROOT / "hub" / "src" / "maity_hub" / "plain_text.py"


def _load_plain_text() -> ModuleType:
    """The hub's plain-text module by its file, without the hub package (standard library)."""
    spec = importlib.util.spec_from_file_location("_maity_plain_text", PLAIN_TEXT)
    if spec is None or spec.loader is None:
        raise SystemExit(f"{PLAIN_TEXT}: cannot load")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plain_text = _load_plain_text()

TAG = "tag character"
BIDI = "bidi control"
ZERO_WIDTH = "zero-width"
SELECTOR = "variation selector"
CONTROL = "control character"
SEPARATOR = "line separator"
FILLER = "invisible filler"
FORMAT = "format character"

CLASSES: list[tuple[str, frozenset[int]]] = [
    (TAG, frozenset(range(0xE0000, 0xE0080))),
    (BIDI, frozenset([*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C])),
    (ZERO_WIDTH, frozenset([0x200B, 0x200C, 0x200D, 0x2060, 0x180E, 0xFEFF])),
    (
        SELECTOR,
        frozenset([*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0), 0x180B, 0x180C, 0x180D, 0x180F]),
    ),
    (SEPARATOR, frozenset([0x2028, 0x2029])),
    (FILLER, frozenset([0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, 0x034F, 0x17B4, 0x17B5])),
]
KEPT_CONTROLS = frozenset("\t\n\r")

BOM = chr(0xFEFF)
ZWJ = chr(0x200D)
VS16 = chr(0xFE0F)
# An emoji tag sequence (UTS #51 ED-14a) whose tag spec is a subdivision id
# (unicode_region_subtag, then unicode_subdivision_suffix): at most seven hidden
# characters, all lower-case letters or digits, each sequence drawn as a flag.
_LETTER = f"{chr(0xE0061)}-{chr(0xE007A)}"
_DIGIT = f"{chr(0xE0030)}-{chr(0xE0039)}"
FLAG = re.compile(
    f"{chr(0x1F3F4)}(?:[{_LETTER}]{{2}}|[{_DIGIT}]{{3}})[{_LETTER}{_DIGIT}]{{1,4}}{chr(0xE007F)}"
)

# Files that hold such characters on purpose, each with exactly the code points it may
# hold, so a tag character planted in one of them still fails. A file is added with its
# reason, never a directory; a file that writes its characters as escapes instead leaves
# this list (a test fails while an entry names a code point its file no longer holds).
# The tree held these when the check was added (`--all` at c66ab3d5), no tag character.
ALLOWED: dict[str, frozenset[int]] = {
    # The rule itself: the joiner and selector the name rule lets through, as literals.
    "hub/src/maity_hub/plain_text.py": frozenset({0x200D, 0xFE0F}),
    # The forge import neutralises every `@` with U+200B; the code, its test, the contract's
    # example and the dashboard's smoke test hold it as written.
    "hub/src/maity_hub/board/importing.py": frozenset({0x200B}),
    "hub/tests/test_overview.py": frozenset({0x200B}),
    "docs/api.md": frozenset({0x200B}),
    "web/tools/smoke.js": frozenset({0x200B}),
    # The line breaks a review's text is split on.
    "hub/src/maity_hub/reviews.py": frozenset({0x2028, 0x2029}),
    # Tests that the hub, the CLI and the dashboard refuse, escape or strip these characters.
    "hub/tests/test_plain_text.py": frozenset({0x202E, 0x200B, 0x2066, 0xFEFF, 0x2028, 0x2029}),
    "hub/tests/test_public_people.py": frozenset({0x202E, 0x2066}),
    "hub/tests/test_attachments.py": frozenset({0x202E}),
    "hub/tests/test_auth_pages.py": frozenset({0x2028}),
    "hub/tests/test_heading_bounds.py": frozenset({0x200B, 0x2028}),
    "hub/tests/test_image_context.py": frozenset({0xFEFF}),
    "hub/tests/test_keep_the_why.py": frozenset(
        {0x202E, 0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x061C, 0xFEFF}
    ),
    "hub/tests/test_keep_the_why_views.py": frozenset({0x2028}),
    "hub/tests/test_mail_robustness.py": frozenset({0x2028, 0x2029, 0x200D, 0x00AD}),
    "hub/tests/test_mail_settings.py": frozenset({0x2028}),
    "hub/tests/test_notification_mail.py": frozenset({0x2028}),
    "cli/tests/test_chats_files.py": frozenset({0x202E, 0x200B, 0x2066}),
    "cli/tests/test_python_tools.py": frozenset({0xFEFF, 0x200B, 0x2028, 0x202E}),
    "cli/tests/test_serve.py": frozenset({0x202E}),
    "cli/tests/test_takeover_memory_messages.py": frozenset({0x202E}),
    "cli/tests/test_wait_chat_line.py": frozenset({0x202E}),
    # The dashboard's fixture of the contract text: every line break its reader splits on.
    # (fixtures.js also: the calendar fixture's duty text holds a right-to-left override, to
    # show that the Calendar tab escapes it, tsk-sx4vcn1184r9; its JSON source writes \u202e.)
    "web/fixtures/fixtures.js": frozenset({0x2028, 0x0085, 0x2029, 0x202E}),
    "web/fixtures/maity/contract.json": frozenset({0x2028, 0x0085, 0x2029}),
}

BINARY_PROBE = 8192


def classify(ch: str) -> str | None:
    """The class of an invisible character, or None for one that shows."""
    code = ord(ch)
    for name, codes in CLASSES:
        if code in codes:
            return name
    category = unicodedata.category(ch)
    if category == "Cc":
        return None if ch in KEPT_CONTROLS else CONTROL
    if category == "Cf":
        return FORMAT
    return None


def _emoji_join(text: str, at: int) -> bool:
    """plain_text.plain_name's rule for U+200D and U+FE0F at `text[at]`."""
    ch = text[at]
    before = text[at - 1] if at > 0 else ""
    after = text[at + 1] if at + 1 < len(text) else ""
    if ch == VS16:
        keycap = before in plain_text.KEYCAP_BASES and after == plain_text.KEYCAP
        return bool(before) and (plain_text.takes_vs16(before) or keycap)
    if ch == ZWJ:
        emoji_before = bool(before) and (
            plain_text.is_emoji(before)
            or (before == VS16 and at > 1 and plain_text.takes_vs16(text[at - 2]))
        )
        return emoji_before and bool(after) and plain_text.is_emoji(after)
    return False


def findings_in(
    text: str, allowed: frozenset[int] = frozenset(), *, name: bool = False
) -> list[tuple[int, int, str, str]]:
    """(line, column, character, class) of every invisible character `text` holds, but
    the code points `allowed` names. With `name` (a file name or a link target, one line),
    a leading U+FEFF, a tab and the line ends are findings too."""
    flags: set[int] = set()
    for match in FLAG.finditer(text):
        flags.update(range(match.start() + 1, match.end()))
    found: list[tuple[int, int, str, str]] = []
    line, column = 1, 0
    for at, ch in enumerate(text):
        if ch == "\n" and not name:
            line, column = line + 1, 0
            continue
        column += 1
        kind = classify(ch)
        if kind is None and name and ch in KEPT_CONTROLS:
            kind = CONTROL
        if kind is None or ord(ch) in allowed:
            continue
        if ch == BOM and at == 0 and not name:
            continue
        if kind == TAG and at in flags:
            continue
        if ch in (ZWJ, VS16) and _emoji_join(text, at):
            continue
        found.append((line, column, ch, kind))
    return found


def describe(ch: str, kind: str) -> str:
    name = unicodedata.name(ch, "")
    if not name:
        name = "TAG" if kind == TAG else f"<{unicodedata.category(ch)}>"
    return f"U+{ord(ch):04X} {name} ({kind})"


BACKSLASH = chr(0x5C)


def display(path: str) -> str:
    """`path` as one line of plain output: a backslash, a character this check flags, a tab,
    a line end and any other character Python calls unprintable as a backslash escape of
    its code point (`u` and four hex digits, `U` and eight above U+FFFF), so a finding is
    always one line and shows what the name holds."""
    out: list[str] = []
    for ch in path:
        code = ord(ch)
        if ch == BACKSLASH:
            out.append(BACKSLASH * 2)
        elif ch.isprintable() and classify(ch) is None:
            out.append(ch)
        elif code <= 0xFFFF:
            out.append(f"{BACKSLASH}u{code:04x}")
        else:
            out.append(f"{BACKSLASH}U{code:08x}")
    return "".join(out)


READ = "read"
BINARY = "binary"
ABSENT = "absent"


def check_file(path: Path, shown: str, key: str | None = None) -> tuple[list[str], str]:
    """The findings in one file and in its name, and what was examined: READ (the content,
    or a link's target), BINARY (skipped) or ABSENT (nothing on disk, the name only). `key`
    is the file's path from the repository root, for `ALLOWED` (default: `shown`)."""
    where = display(shown)
    findings = [
        f"{where}: the file name holds {describe(ch, kind)}"
        for _, _, ch, kind in findings_in(shown, name=True)
    ]
    if path.is_symlink():
        # Never followed: the target may be outside the tree or missing. Git stores the
        # target as the link's content and a diff shows it as text, so it is checked; a
        # checkout writes exactly that stored text as the link, so os.readlink reads it.
        target = os.readlink(path)
        findings.extend(
            f"{where}: the link target holds {describe(ch, kind)}"
            for _, _, ch, kind in findings_in(target, name=True)
        )
        return findings, READ
    if not path.is_file():
        return findings, ABSENT
    data = path.read_bytes()
    if b"\0" in data[:BINARY_PROBE]:
        return findings, BINARY
    # Git shows a file without a NUL as text, valid UTF-8 or not: read it all, a stray
    # byte as U+FFFD (category So, not flagged), so it cannot hide the rest of the file.
    text = data.decode("utf-8", errors="replace")
    allowed = ALLOWED.get(shown if key is None else key, frozenset())
    for line, column, ch, kind in findings_in(text, allowed):
        findings.append(f"{where}:{line}:{column}: {describe(ch, kind)}")
    return findings, READ


def _git_paths(root: Path, args: list[str]) -> list[str]:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True)
    if done.returncode != 0:
        message = done.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"git {' '.join(args)}: {message}")
    raw = done.stdout.split(b"\0")
    return [os.fsdecode(name) for name in raw if name]


def changed(root: Path, rev: str) -> list[str]:
    """The files that differ between `rev` and the work tree, deleted ones left out."""
    return _git_paths(
        root, ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=d", rev, "--"]
    )


def tracked(root: Path) -> list[str]:
    return _git_paths(root, ["ls-files", "-z"])


def repository_key(path: Path, root: Path) -> str:
    """A given path as the repository-relative POSIX path `ALLOWED` is keyed on; a path
    outside `root` keeps its own spelling."""
    try:
        return (path.parent.resolve() / path.name).relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def main(argv: list[str], root: Path = ROOT) -> int:
    usage = "usage: python3 tools/invisible_unicode.py --diff <rev> | --all | <path>..."
    keys: dict[str, str] = {}
    try:
        if argv[:1] == ["--diff"] and len(argv) == 2 and not argv[1].startswith("-"):
            names, base = changed(root, argv[1]), root
        elif argv == ["--all"]:
            names, base = tracked(root), root
        elif argv and not any(arg.startswith("-") for arg in argv):
            names, base = argv, Path.cwd()
            for name in names:
                path = base / name
                if not (path.is_symlink() or path.is_file()):
                    print(
                        f"{display(name)}: no such file (or not a regular file)", file=sys.stderr
                    )
                    return 2
                keys[name] = repository_key(path, root)
        else:
            print(usage, file=sys.stderr)
            return 2
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 2
    findings: list[str] = []
    states: dict[str, list[str]] = {READ: [], BINARY: [], ABSENT: []}
    for name in names:
        found, state = check_file(base / name, name, keys.get(name))
        findings.extend(found)
        states[state].append(name)
    for name in states[BINARY]:
        print(
            f"{display(name)}: skipped, binary (a NUL byte in its first 8 KiB); name checked",
            file=sys.stderr,
        )
    for name in states[ABSENT]:
        # A tracked path the work tree lacks, or a submodule: only its name was examined.
        print(f"{display(name)}: not a file in the work tree; name checked", file=sys.stderr)
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"{len(findings)} invisible character(s); remove them, write them by code point,"
            " or, for a file that holds them on purpose, add it to ALLOWED in"
            " tools/invisible_unicode.py with exactly its code points and its reason",
            file=sys.stderr,
        )
        return 1
    # Only what was read counts as checked; skipped and absent entries are counted apart.
    summary = f"invisible Unicode: {len(states[READ])} file(s) checked, none found"
    apart = [
        f"{len(states[state])} {label}"
        for state, label in ((BINARY, "skipped as binary"), (ABSENT, "not in the work tree"))
        if states[state]
    ]
    print(summary + (f" ({', '.join(apart)}: names only)" if apart else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
