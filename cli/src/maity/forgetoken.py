"""Where a placement's forge API token is read from: the runner's `forge_token` record, and
the read of the source it names (tsk-4tsssng2mzkt).

A command that calls a forge's API itself (`maity glab mr merge`) needs a token. Which token,
of which kind, and where it is kept is the choice of the agent's admin, made per repository in
the runner's configuration; maity limits none of it. What reaches maity is one record of the
runner's, RECORD, beside the lead record in the placement's own directory
(`…/agents/<placement id>/git/forge_token`). The record names the source, never the token: no
line of it holds the token's text. It is the seam: a later source kind (a helper of the
runner's that holds the token, the hub's store) is another second line of the same record, with
no change to the command that asks for the token.

The record, as the runner writes it and this module reads it. UTF-8, exactly two lines, each
ended by one LF, no other control character, at most RECORD_MAX bytes in all:

    line 1   the form, exactly FORM (`v1`)
    line 2   the source, a kind, one space and its value:
               `file <absolute path>`   the token is the one line of that file
               `env <NAME>`             the token is the value of that environment variable

- `<absolute path>` starts with `/`, has no empty segment (no `//`, no `/` at its end) and no
  `.` or `..` segment, and every character is printable (`str.isprintable`: a space inside is
  taken, a tab, a line end or another control or format character is not). At most PATH_MAX
  bytes.
- `<NAME>` is a variable's name: an ASCII letter or `_`, then ASCII letters, digits and `_`, at
  most 128 characters.
- An empty or missing record: the runner offers no token source here (`source` says so).
- Another form (`v2`, …) is refused by its name; anything else is "not one the runner writes".

Built here: the `file` source. An `env` record is this grammar's and is refused in words as a
source this maity does not read yet.

The file is read at each call, never kept: opened once, the name itself no link (O_NOFOLLOW),
never waited on (a FIFO), a regular file of at most TOKEN_FILE_MAX bytes. It holds exactly one
line: the token, optionally ended by one line end (LF or CR LF), and nothing else. The token is
1 to TOKEN_MAX printable ASCII characters without a space, so no CR, LF or NUL and nothing an
HTTP header would read as more than one value. Whose file it is and who else may read it is not
checked here: that is the admin's choice, which the runner's `check` warns about and does not
refuse.

The token never reaches a message. Every refusal here is fixed words and, at most, the path the
record names; no refusal quotes what the file holds, not its length either. What `read` returns
is a `Token`, whose text is given out only by `reveal()`: its `repr` and `str` are a fixed
word, so a traceback, a log line or a failed assertion that shows the object shows no token.
Text that came from elsewhere while the token was in use (a forge's answer) is tested with
`within` and shown as `blanked` gives it, with WORD where the token's text stood.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from maity import clonecheck, ghpr

RECORD = "forge_token"
FORM = "v1"
RECORD_MAX = 8192
PATH_MAX = 4096  # bytes of a `file` source's path
FILE = "file"
ENV = "env"
KINDS = (FILE, ENV)
TOKEN_FILE_MAX = 4096  # bytes of a token file, its line end included
TOKEN_MAX = 2048  # characters of a token
_FORM_ANY = re.compile(r"v[1-9][0-9]{0,3}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}", re.ASCII)
_TOKEN = re.compile(r"[\x21-\x7e]+")  # printable ASCII without a space
WORD = "<forge token>"  # what stands wherever a token would be shown


class Refused(Exception):
    """No token is to be had here; the text says why, and never holds a token."""


@dataclass(frozen=True)
class Source:
    """A `forge_token` record as `record_fields` checked it: the kind (KINDS) and its value,
    a path for FILE, a variable's name for ENV."""

    kind: str
    value: str


class Token:
    """A token as read from its source. Its text is given out by `reveal()` alone; shown any
    other way (`repr`, `str`, a format string) it is a fixed word."""

    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        self._text = text

    def reveal(self) -> str:
        """The token's text, for the one header it is sent in."""
        return self._text

    def within(self, text: str) -> bool:
        """Whether `text` holds the token's text, exactly as it is (no other case)."""
        return self._text in text

    def blanked(self, text: str) -> str:
        """`text` with WORD wherever the token's text stood. For a token that overlaps WORD or
        the text around a place it stood in, the result can hold the token again: the caller
        asks `within` once more before it shows it."""
        return text.replace(self._text, WORD)

    def __repr__(self) -> str:
        return WORD

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return format(repr(self), spec)

    def __reduce__(self) -> str:  # never pickled or copied with its text
        raise TypeError("a forge token is not serialised")


def _path_ok(value: str) -> bool:
    """Whether `value` is a path a FILE source may name (the grammar above)."""
    if not value.startswith("/") or len(value.encode("utf-8")) > PATH_MAX:
        return False
    if not value.isprintable():
        return False
    parts = value.split("/")[1:]
    return all(part not in ("", ".", "..") for part in parts)


def record_fields(data: bytes) -> Source:
    """The source a `forge_token` record's bytes name, checked against the grammar above;
    Refused otherwise. The record's one reading rule, for `source` and for the runner, which
    reads back what it is about to write, so the two cannot drift. Nothing is looked up on
    disk or in the environment. No bytes at all are no record of this form (`source` reads an
    empty file as "no token source offered" before it comes here)."""
    bad = Refused(f"the runner's record {RECORD} is not one it writes")
    if not data or len(data) > RECORD_MAX or data[-1] != 0x0A:
        raise bad
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise bad from None
    lines = text.split("\n")[:-1]
    if not lines:
        raise bad
    if lines[0] != FORM:
        if _FORM_ANY.fullmatch(lines[0]):
            raise Refused(
                f"the runner's record {RECORD} has the form {lines[0]}, which this maity does"
                f" not know (it reads {FORM}): update maity"
            )
        raise bad
    if len(lines) != 2:
        raise bad
    kind, space, value = lines[1].partition(" ")
    if not space or kind not in KINDS:
        raise bad
    if kind == FILE and not _path_ok(value):
        raise bad
    if kind == ENV and not _ENV_NAME.fullmatch(value):
        raise bad
    return Source(kind, value)


def record_text(source: Source) -> str:
    """The record's text for `source`, as the runner writes it; ValueError when `source` is
    not one the grammar takes (the writer's mistake, never written)."""
    text = f"{FORM}\n{source.kind} {source.value}\n"
    try:
        same = record_fields(text.encode("utf-8")) == source
    except (Refused, UnicodeEncodeError):
        same = False
    if not same:
        raise ValueError("not a source the forge_token record takes")
    return text


def source(root: Path, dot_git: int | None = None) -> Source:
    """The token source the runner recorded for the clone at `root`; Refused when it wrote
    none, or a record it does not write. Read only from this placement's own directory of the
    runner's (`ghpr.placement_layout`), never from the clone (Codex, whose records lie there
    and whose maity runs inside its sandbox)."""
    try:
        where = clonecheck.runner_dir(root)
    except clonecheck.Refused as exc:
        raise Refused(str(exc)) from None
    if where is None:
        raise Refused(
            f"the token source is read from the runner's own record {RECORD}, which this"
            " placement lacks"
        )
    try:
        ghpr.placement_layout(where)
    except ghpr.Refused as exc:
        raise Refused(str(exc)) from None
    try:
        data = clonecheck.runner_record(root, dot_git, RECORD, RECORD_MAX)
    except FileNotFoundError:
        data = b""
    except (OSError, clonecheck.Refused):
        raise Refused(
            f"the runner's record {RECORD} is not one it writes (a plain file of at most"
            f" {RECORD_MAX} bytes)"
        ) from None
    if not data:
        raise Refused(
            f"the runner names no token source for this clone's repository (it wrote no"
            f" {RECORD} record for this placement): the agent's admin configures one per"
            " repository on the runner"
        )
    return record_fields(data)


def read(named: Source) -> Token:
    """The token `named` leads to, read now; Refused, in fixed words, when the source is not
    one this maity reads or does not hold exactly one token."""
    if named.kind == ENV:
        raise Refused(
            f"the runner's record {RECORD} names an environment variable as the token's"
            f" source, which this maity does not read yet (it reads a `{FILE}` source)"
        )
    if named.kind != FILE:
        raise Refused(f"the runner's record {RECORD} is not one it writes")
    return Token(_one_line(_opened(named.value), named.value))


def _opened(path: str) -> bytes:
    """What the token file at `path` holds, read once through one descriptor: the name itself
    no link, never waited on, a regular file of at most TOKEN_FILE_MAX bytes. The open's and
    the read's own error text is not passed on: only what kind of failure it was."""
    if sys.platform == "win32" or not hasattr(os, "O_NOFOLLOW"):
        raise Refused("a token file is read on POSIX systems only")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        handle = os.open(path, flags)
    except FileNotFoundError:
        raise Refused(f"the token file {path} is not there") from None
    except PermissionError:
        raise Refused(f"the token file {path} is not readable by this user") from None
    except (OSError, ValueError):
        raise Refused(
            f"the token file {path} cannot be opened (a link in its place, or no file)"
        ) from None
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise Refused(f"the token file {path} is not a regular file")
        data = b""
        while len(data) <= TOKEN_FILE_MAX:  # one read may return less than the file holds
            chunk = os.read(handle, TOKEN_FILE_MAX + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError:
        raise Refused(f"the token file {path} cannot be read") from None
    finally:
        os.close(handle)
    if len(data) > TOKEN_FILE_MAX:
        raise Refused(f"the token file {path} is larger than {TOKEN_FILE_MAX} bytes")
    return data


def _one_line(data: bytes, path: str) -> str:
    """The token in a token file's bytes: one line, optionally ended by LF or CR LF, of 1 to
    TOKEN_MAX printable ASCII characters without a space. The refusal says only that the file
    does not hold that, never what it holds."""
    wrong = Refused(
        f"the token file {path} does not hold exactly one line with a token (printable ASCII"
        f" without a space, at most {TOKEN_MAX} characters)"
    )
    if data.endswith(b"\r\n"):
        data = data[:-2]
    elif data.endswith(b"\n"):
        data = data[:-1]
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise wrong from None
    if len(text) > TOKEN_MAX or not _TOKEN.fullmatch(text):
        raise wrong
    return text
