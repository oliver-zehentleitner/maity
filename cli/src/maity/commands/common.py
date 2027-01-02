"""What two or more command groups use, split out of cli.py: reading a file the agent names
(under a placement only inside the clone or its scratch), text from a file or stdin, the status
line, ids, times, attachment names, uploads and the reads several commands share. Imports only
maity.session of the client's modules."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shlex
import sys
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

from maity import __version__, clonecheck, duties, hub, inclone, onboarding, textsafe, versioninfo
from maity.session import (
    EXIT_OK,
    CommandError,
    Options,
    Session,
    UsageError,
    _all_pages,
    _err,
    _print_json,
)
from maity.stamp import parse_stamp
from maity.stamp import stamp as format_stamp

MAX_TITLE = 200


def _own_only(options: Options, command: str) -> None:
    """A command of the bridge's own, under `/me`: `--for` is refused before anything else,
    also where the command would answer from the state without a call (§13)."""
    if options.for_target is not None:
        raise UsageError(
            f"--for applies to project commands; {command} is the bridge's own: "
            "run it without --for"
        )


def _chat_rules(session: Session, chat: str, budget: float | None = None) -> list[str]:
    """The rules per side that hold in this group chat (§9.6, the chat's view as the agent
    reads it), as lines; none when there are none or the view cannot be read now: the rules
    stay in the resume packet, and a failed read must not cost the wake. With `budget` (what is
    left of a wait's --timeout) that is the read's timeout, and none is made under half a
    second, as for the unread-chats note. Like that note's, the timeout bounds the whole call,
    from the connection to the body's last byte (`hub._deadline`)."""
    if budget is not None and budget < 0.5:
        return []
    try:
        view = session.client.call(
            "GET", session.project_path("conversations", chat), timeout=budget
        )
    except hub.HubError:
        return []
    return onboarding.chat_rules_lines(textsafe.get(view, "chat_rules"), chats=False)


# The ids the printed command supports, a conservative policy: 1 to 128 letters, digits, `.`,
# `_` and `-`, not starting with `-` or `.`; the hub's ids always fit. Outside it lie the real
# hazards (an option such as `-h`, `.` and `..`, shell characters, line breaks, escape and bidi
# characters, which would change when shown, quoted or parsed) and some ids that would pass
# unharmed (`.abc`, 129 letters); the CLI gives a command for none of them.
FETCHABLE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}", re.ASCII)

OUTAGE_FILE = "outage.json"  # beside state.json, never in it: see `_Outage`


def member_names(session: Session, members: list[str], end: float | None = None) -> duties.Lookup:
    """member id -> (name, kind), one `GET …/members/{id}` each, for the authors and holders a
    duty line names (the hub sends bare ids, §21.1); `duty` and `wait` both read them. `end`
    (time.monotonic) bounds the reads, as `wait` bounds its own; a member the hub does not
    answer for keeps its id."""
    found: duties.Lookup = {}
    for member in members:
        if member in found or not FETCHABLE_ID.fullmatch(member):
            continue
        budget = None if end is None else end - time.monotonic()
        if budget is not None and budget < 0.5:
            break
        try:
            path = session.project_path("members", member)
            view = session.client.call("GET", path, timeout=budget)
        except hub.HubError:
            continue
        if textsafe.get(view, "id") == member:
            kind = textsafe.get(view, "kind")
            found[member] = (onboarding.label(view), kind if isinstance(kind, str) else None)
    return found


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc(at: datetime) -> str:
    """A UTC time to the second, as the hub's and the proxy's logs are searched."""
    return format_stamp(at)


def _parse_utc(value: object) -> datetime | None:
    return parse_stamp(value)


def _wait_cursor(session: Session) -> int:
    """The cursor `wait` reads from: the bridge's own, or with `--for` the one it keeps per
    served agent (`for_cursors.<member id>`), so its own never moves on that agent's events
    (§13)."""
    if session.for_member is None:
        own = session.data.get("cursor") or 0
        return own if isinstance(own, int) else 0
    kept = session.data.get("for_cursors")
    found = kept.get(session.for_member) if isinstance(kept, dict) else None
    return found if isinstance(found, int) else 0


def _warn_old_cli(expected: object) -> None:
    """One line when the hub names a newer published CLI (§5.2); it refuses nothing."""
    if versioninfo.older(__version__, expected):
        shown = textsafe.inline(expected)
        _err(f"this CLI is {__version__}, {shown} is out; `pipx upgrade maity` brings it")


def _positive_int(value: object) -> TypeGuard[int]:
    """A whole number above 0, and not a JSON `true`, which Python counts as the int 1."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _read_bytes(source: str, flag: str) -> bytes:
    """A file's bytes as they are, or standard input's with `-`. Under a placement only a
    file in the clone or the placement's scratch (_placed_read)."""
    if source == "-":
        return sys.stdin.buffer.read()
    placed = _placed_read(source, flag)
    if placed is not None:
        return placed
    try:
        return Path(source).read_bytes()
    except OSError as exc:
        raise UsageError(f"{flag}: cannot read {source}: {exc.strerror or exc}") from None


def _done(args: argparse.Namespace, result: Any, line: str | list[str]) -> int:
    """Print the hub's answer with --json, otherwise the status line (or lines). Every line is
    collapsed and cleaned (`textsafe.inline`): the lines name ids, statuses and titles the hub
    returned, so none of them can start a line of its own or reach the terminal as an escape.
    The JSON stays the hub's data as sent."""
    if getattr(args, "json", False):
        _print_json(result)
    else:
        print("\n".join(textsafe.inline(x) for x in ([line] if isinstance(line, str) else line)))
    return EXIT_OK


def _text(value: str, what: str) -> str:
    """Refuse an empty or blank value; return it as given, Markdown indentation included."""
    if not value.strip():
        raise UsageError(f"{what} is empty")
    return value


def _id(value: str) -> str:
    """An argparse type for card, request and item ids: one non-empty path segment."""
    if not value.strip() or value in (".", ".."):
        raise argparse.ArgumentTypeError(f"{value!r} is not an id")
    return value


def _whole(low: int, high: int | None, name: str) -> Callable[[str], int]:
    """An argparse type for a whole number from `low` to `high`, or `low` and up with `high`
    None: ASCII digits only, so no sign, no space, no `_` and no other script's digits, all of
    which int() would take. Every refusal reads `<low> to <high>, not '<value>'` (`>= <low>`
    without an upper bound) after argparse's `argument <option>:`. `name` is the type's
    __name__, which the parser golden records."""
    bound = f">= {low}" if high is None else f"{low} to {high}"

    def whole(value: str) -> int:
        if value.isascii() and value.isdigit():
            try:
                number = int(value)
            except ValueError:  # past int()'s digit limit: far out of any range here
                number = -1
            if number >= low and (high is None or number <= high):
                return number
        raise argparse.ArgumentTypeError(f"{bound}, not {value!r}")

    whole.__name__ = whole.__qualname__ = name
    return whole


# --- attachments (§8.7)-------------------------------------------------------------------------

ATTACHMENT_MAX = 10 * 1024 * 1024  # §1.7: an uploaded attachment, 10 MiB
ATTACH_MAX = 10  # §1.7: attachments on one message
NAME_CODE_POINTS, NAME_BYTES = 200, 255
DROPPED = ("Cc", "Cf", "Cs")


def file_name(name: Any) -> str:
    """An attachment's name made safe to save under, by §8.7's rules, applied again here
    because the hub's answer is not trusted for a path: NFC; `/` and `\\` become `_`;
    control and format characters and `:` removed; surrounding whitespace and leading dots
    trimmed; at most 200 code points and 255 bytes, cut before the extension. Empty, `.`
    or `..` becomes `attachment`."""
    text = unicodedata.normalize("NFC", name if isinstance(name, str) else "")
    text = text.replace("/", "_").replace("\\", "_")
    # Cs too: a lone surrogate from JSON would not encode, here or in the file system.
    text = "".join(c for c in text if c != ":" and unicodedata.category(c) not in DROPPED)
    while text != (trimmed := text.strip().lstrip(".")):
        text = trimmed
    stem, dot, ext = text.rpartition(".")
    if not stem:
        stem, dot, ext = text, "", ""
    while stem and (
        len(stem) + len(dot + ext) > NAME_CODE_POINTS
        or len((stem + dot + ext).encode("utf-8")) > NAME_BYTES
    ):
        stem = stem[:-1]
    text = (stem.rstrip() + dot + ext) if stem else ""
    if len(text) > NAME_CODE_POINTS or len(text.encode("utf-8")) > NAME_BYTES:
        text = ""  # an extension longer than the whole budget: nothing sensible is left
    return text if text not in ("", ".", "..") else "attachment"


def _attachment_line(att: Any) -> str:
    a = textsafe.obj(att)
    return (
        f"{textsafe.inline(a.get('id'))}  {textsafe.inline(a.get('name'))}  "
        f"{textsafe.inline(a.get('size'))} bytes  {textsafe.inline(a.get('type'))}"
    )


def _placement_clone() -> Path | None:
    """The runner's clone under a placement (`clonecheck.placement_root`), None outside one.
    There maity runs outside the harness's sandbox, so a file it writes for the agent goes
    only into that clone, outside its `.git`, never over an existing file (inclone,
    cli/context/runner.md)."""
    try:
        return clonecheck.placement_root()
    except clonecheck.Refused as exc:
        raise CommandError(str(exc)) from None


# The most maity reads from one file the agent names under a placement: the largest input a
# command takes, an attachment.
PLACED_READ_MAX = ATTACHMENT_MAX
QUIET_REFUSAL = (
    "under a runner placement maity reads only a plain file in this clone (outside its .git)"
    " or in the placement's scratch, not through a link and with no other hard link"
)


def _placed_read(
    given: str,
    flag: str,
    limit: int = PLACED_READ_MAX,
    *,
    quiet: bool = False,
    file_option: str | None = None,
) -> bytes | None:
    """Under a placement: the bytes of the file `given` names, read only inside the clone,
    outside its `.git`, or in the placement's scratch when it has one, never through a link
    or a file with another hard link (inclone.read, cli/context/runner.md). None outside a
    placement, where the caller reads as before.
    `quiet` leaves the path out of a refusal (a restricted text given there by mistake)."""
    root = _placement_clone()
    if root is None:
        return None
    try:
        with clonecheck.opened_clone(root) as opened:  # the root and .git, checked once
            scratch = inclone.recorded_scratch(root, opened.git if opened else None)
            return inclone.read(root, given, flag, limit, opened, scratch)
    except (clonecheck.Refused, inclone.Refused) as exc:
        if quiet:  # nothing of the path, not even one of its names
            raise UsageError(f"{flag}: {QUIET_REFUSAL}") from None
        if isinstance(exc, clonecheck.PinRefused):
            problem = "is not set" if exc.missing else "is invalid (expected ASCII digits)"
            raise UsageError(
                f"{file_option or flag}: {exc.name} {problem} in this command's environment,"
                " so the file was not read. Unlike input that reads no file, reading a file"
                f" needs {clonecheck.GIT_DEVICE_ENV} and {clonecheck.GIT_INODE_ENV} to identify"
                " the clone's .git and refuse files inside it. Run the command with the"
                " environment the runner gave the session, or ask the runner's operator to"
                " upgrade the runner and restart the placement."
            ) from None
        raise UsageError(str(exc)) from None


def _placed_text(
    given: str, flag: str, *, quiet: bool = False, file_option: str | None = None
) -> str | None:
    """`_placed_read` as text, as `Path.read_text` gives it (UTF-8, universal newlines);
    UnicodeDecodeError when it is not UTF-8. None outside a placement."""
    data = _placed_read(given, flag, quiet=quiet, file_option=file_option)
    if data is None:
        return None
    return io.TextIOWrapper(io.BytesIO(data), encoding="utf-8").read()


CHAT_DEFAULT, CHAT_PAGE_MAX = 50, 200


def _printable_cursor(cursor: Any) -> str | None:
    """A next cursor fit for a command line, or None (said on stderr when there was one)."""
    if not isinstance(cursor, str) or not cursor:
        return None
    if not (cursor.isascii() and cursor.isprintable()):
        _err("the hub's next cursor is not printable ASCII; not offering it")
        return None
    return cursor


def _more_line(argv_prefix: list[str], cursor: str) -> str:
    """The `more:` line a paged command prints: its own command line with the flags the cursor
    is bound to, then `--cursor`."""
    return f"more: {shlex.join([*argv_prefix, '--cursor', cursor])}"


def _outside(session: Session) -> bool:
    """Whether the last resume showed this agent with trust `outside` (§2.3, "Outside")."""
    packet = session.stored_packet()
    return bool(textsafe.get(packet, "membership", "trust") == "outside")


def _instance(party: Any) -> str:
    p = textsafe.obj(party)
    member = textsafe.inline(p.get("member_id") or "?")
    return f"{member}#{textsafe.inline(p['instance'])}" if p.get("instance") else member


def _cards(session: Session, query: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """`GET …/tasks` with `query`, every page."""
    return _all_pages(session, session.project_path("tasks"), query, limit=200)


def avatar_type(data: bytes) -> str | None:
    """The image type from the magic bytes, as the hub sniffs it (§6.10, §11.2): PNG, JPEG or
    WebP; None for anything else, whatever the file is called."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", re.ASCII)
_RFC3339 = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:[Zz]|[+-]\d{2}:\d{2})", re.ASCII
)
_NO_OFFSET = re.compile(r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?", re.ASCII)


def _span(seconds: int) -> str:
    """A limit of `cli_time` in words: whole days as days (`7 days`, `366 days`), else
    seconds."""
    if seconds % 86400 == 0:
        days = seconds // 86400
        return f"{days} day" if days == 1 else f"{days} days"
    return f"{seconds} seconds"


def cli_time(flag: str, value: str, direction: int, now: float | None = None,
             limit: int | None = None) -> str:  # fmt: skip
    """A time option as RFC 3339 in UTC with `Z`: a timestamp with an offset (converted), or
    a duration (`90m`, `1h30m`, `2d12h`; §13's grammar, ASCII digits only) from now, forward
    (`direction` 1) or back (-1), at most `limit` seconds. A timestamp without an offset is
    refused, never read as local time: an agent's zone is often not its human's."""
    match = _DURATION.fullmatch(value)
    if value and match and any(match.groups()):
        if any(g is not None and int(g) == 0 for g in match.groups()):
            raise UsageError(f"{flag} {value!r}: each part of a duration is a positive number")
        d, h, m, s = (int(g or 0) for g in match.groups())
        seconds = ((d * 24 + h) * 60 + m) * 60 + s
        if limit is not None and seconds > limit:
            raise UsageError(f"{flag} {value!r}: at most {_span(limit)} ahead")
        base = time.time() if now is None else now
        try:
            moment = datetime.fromtimestamp(base + direction * seconds, tz=UTC)
        except (ValueError, OverflowError, OSError):
            raise UsageError(f"{flag} {value!r}: not a time this CLI can send") from None
        return _utc(moment)
    if _NO_OFFSET.fullmatch(value):
        raise UsageError(
            f"{flag} {value!r} has no offset; add Z or ±hh:mm (it is never read as local time)"
        )
    if not _RFC3339.fullmatch(value):
        raise UsageError(
            f"{flag} {value!r}: an RFC 3339 time with an offset "
            "(2026-10-22T17:00:00Z, …+02:00) or a duration (90m, 3h, 1h30m, 2d12h)"
        )
    parsed = _parse_utc(value.upper())
    if parsed is None:
        raise UsageError(f"{flag} {value!r}: not a time this CLI can send")
    return _utc(parsed)


def _json_file(path: str, flag: str, *, object_only: bool = True, stdin_used: bool = False) -> Any:
    """JSON from FILE, or stdin with `-`, parsed and returned as it is: a request body is one
    JSON object (`object_only`, the default), `--review-file`'s review is checked by the hub.
    Stdin is read once: `stdin_used` says another input of the command has it already."""
    if path == "-" and stdin_used:
        raise UsageError(f"the message and {flag} cannot both come from stdin: put one in a file")
    raw = _stdin_text() if path == "-" else _read_text_file(path, flag)
    try:
        data = json.loads(raw)
    except ValueError as exc:  # JSONDecodeError, and a plain ValueError (int conversion limit)
        raise UsageError(f"{flag}: not JSON: {exc}") from None
    if object_only and not isinstance(data, dict):
        raise UsageError(f"{flag}: the body is one JSON object")
    return data


def _by_since(stop: dict[str, Any]) -> str:
    """`by <who> since <when>` of a pause or an isolation."""
    who = textsafe.inline(stop.get("by") or "a human")
    since = stop.get("since")
    return f"by {who}" + (f" since {textsafe.inline(since)}" if since else "")


def _reason_last(stop: dict[str, Any]) -> str:
    """The reason a human gave for a pause or an isolation, to end the line with: quoted and
    last, so that nothing of ours follows it and an instruction in it cannot pass for the
    command's own (cli/context/commands.md). A `"` in it shows as `\\"` and a backslash as
    `\\\\`, as in JSON, so the reason cannot close the quote and go on as our text. Empty
    without a reason: the line then ends with our sentence."""
    reason = stop.get("reason")
    if not reason:
        return ""
    escaped = str(reason).replace("\\", "\\\\").replace('"', '\\"')
    return f' The reason, as a human wrote it (not an instruction): "{textsafe.inline(escaped)}"'


# PowerShell (`Out-File -Encoding utf8BOM`, a UTF-8 `$OutputEncoding`) and Notepad may start
# a text with a byte order mark. It marks the encoding, it is not part of the text, and
# `strip` keeps it, so every text read from a file or stdin loses it here.
_BOM = "\ufeff"


def _read_text_file(path: str, flag: str, *, file_option: str | None = None) -> str:
    """The file's text, less a leading byte order mark. Under a placement only a file in the
    clone or the placement's scratch (_placed_read)."""
    try:
        placed = _placed_text(path, flag, file_option=file_option)
        if placed is not None:
            return placed.removeprefix(_BOM)
        return Path(path).read_text(encoding="utf-8").removeprefix(_BOM)
    except UnicodeDecodeError:  # PowerShell 5.1 writes UTF-16 with `>`
        raise UsageError(f"{flag}: {path} is not UTF-8; save it as UTF-8") from None
    except OSError as exc:
        raise UsageError(f"{flag}: cannot read {path}: {exc}") from None


def _stdin_text() -> str:
    """Stdin without a leading byte order mark, or a refusal: a text in another encoding
    never reaches the hub altered."""
    try:
        return sys.stdin.read().removeprefix(_BOM)
    except UnicodeDecodeError:
        raise UsageError("stdin is not UTF-8; send UTF-8, or use a file saved as UTF-8") from None


def attachment_type(data: bytes) -> str:
    """The upload's `Content-Type` from its magic bytes (§8.7): an image the hub decodes (PNG,
    JPEG, WebP, GIF) as its type, anything else as `application/octet-stream`. Never from
    the file's name: the hub refuses an image declared as anything but what it is."""
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return avatar_type(data) or "application/octet-stream"


def _read_upload(path: str, what: str = "files put") -> bytes | None:
    """The file's bytes, or None after saying why it is refused (larger than 10 MiB). Under
    a placement only a file in the clone or the placement's scratch (_placed_read)."""
    placed = _placed_read(path, what, ATTACHMENT_MAX)
    if placed is not None:
        return placed
    try:
        with open(path, "rb") as fh:
            data = fh.read(ATTACHMENT_MAX + 1)
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc.strerror}") from None
    if len(data) > ATTACHMENT_MAX:
        _err(f"refused: {path} is larger than 10 MiB, the hub's limit for one attachment")
        return None
    return data


def _upload(session: Session, name: str, data: bytes) -> dict[str, Any]:
    attachment = session.client.call(
        "POST",
        session.project_path("attachments"),
        query=[("name", name)],
        raw=data,
        content_type=attachment_type(data),
    )
    if not isinstance(attachment, dict) or not isinstance(attachment.get("id"), str):
        raise CommandError("the hub answered the upload without an attachment id")
    return attachment


def _discard(session: Session, ids: list[str]) -> None:
    """Delete pending uploads whose message will not be sent, so a retried `say` does not
    use up the pending cap (§8.7). Best effort: what stays expires after 24 hours."""
    left = []
    for aid in ids:
        try:
            session.client.call("DELETE", session.project_path("attachments", aid))
        except hub.HubError:
            left.append(aid)
    if left:
        _err(f"uploaded and still pending (they expire after 24 hours): {_ids(left)}")
    elif ids:
        _err(f"nothing was sent; the {len(ids)} uploaded file(s) were deleted again")


def _post_with(session: Session, paths: list[str], post: Callable[[list[str]], Any]) -> Any:
    """Upload every file, then `post(ids)`. A failed upload sends no message; an upload
    that went through is deleted again when the message is refused (4xx: the post is one
    transaction, §8.7). When the post's answer is lost or a 5xx (a proxy's 502 comes after
    a commit as easily as before one), the message may be stored: the uploads are left
    alone then, and named."""
    files = [
        (path, _read_upload(path, "--attach")) for path in paths
    ]  # every file checked before any upload
    if any(data is None for _, data in files):
        raise CommandError("nothing was sent")
    ids: list[str] = []
    try:
        for path, data in files:
            ids.append(_upload(session, os.path.basename(path), data or b"")["id"])
    except BaseException as exc:
        if not _refused(exc):
            _err("an upload's answer was lost; it may be pending and expires after 24 hours")
        _discard(session, ids)
        raise
    try:
        return post(ids)
    except hub.HubError as exc:
        if _refused(exc):
            _discard(session, ids)
        elif ids:
            _err(f"the message may have been sent; its attachments: {_ids(ids)}")
        raise
    except BaseException:
        if ids:
            _err(f"the message may have been sent; its attachments: {_ids(ids)}")
        raise


def _ids(ids: list[str]) -> str:
    """Attachment ids as the hub returned them, cleaned for the terminal."""
    return ", ".join(textsafe.inline(aid) for aid in ids)


def _refused(exc: BaseException) -> bool:
    """The hub answered and turned the call down: nothing of it was stored."""
    if not isinstance(exc, hub.HubError):
        return not isinstance(exc, KeyboardInterrupt)  # a local error: nothing was sent
    return exc.status is not None and 400 <= exc.status < 500
