"""The restricted-text commands: `task restricted show`, `set` and `clear` read and write a
card's restricted text, which never stands on the command line (§6.4, §13); split out of cli.py."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from maity import (
    hub,
    textsafe,
)
from maity.commands.common import (
    _BOM,
    _placed_text,
    _stdin_text,
)
from maity.session import (
    EXIT_OK,
    EXIT_USAGE,
    CommandError,
    Handler,
    Session,
    UsageError,
    _print_json,
)

# A card's restricted text (§6.4 "Restricted text", §13). The text is read only from a file or
# stdin, never from the command line, which the machine's process list and the shell's
# history show; it stays in memory, never in a file, a log or another process's arguments.
_RESTRICTED_ARGV_HINT = (
    "a restricted text is never an argument: give it with --file FILE, or --file - for stdin"
)


def _quiet_errors(parser: argparse.ArgumentParser) -> None:
    """argparse's errors name what was typed (`unrecognized arguments: …`, `invalid choice: …`,
    `ignored explicit argument …`): under `task restricted` that may be the restricted text
    itself, so its parsers say a fixed sentence instead, with the usage, and exit 2."""

    def error(message: str) -> NoReturn:
        parser.print_usage(sys.stderr)
        parser.exit(EXIT_USAGE, f"{parser.prog}: error: {_RESTRICTED_ARGV_HINT}\n")

    parser.error = error  # type: ignore[method-assign]


def _restricted_argv(argv: Sequence[str]) -> bool:
    """`task` and, after it, `restricted`: the command line may hold a restricted text."""
    words = list(argv)
    return "task" in words and "restricted" in words[words.index("task") + 1 :]


def _quiet_ancestors(parser: argparse.ArgumentParser) -> None:
    """The root and `task` parsers fail before `restricted`'s own parser runs
    (`--version=…`, `--help=…`): for a restricted command line they say the fixed sentence too."""
    _quiet_errors(parser)
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            task = action.choices.get("task")
            if task is not None:
                _quiet_errors(task)


def _restricted_card(card: str) -> str:
    """Text where the card id belongs is refused without repeating it."""
    if any(ch.isspace() for ch in card):
        raise UsageError("the card id has white space in it; " + _RESTRICTED_ARGV_HINT)
    return card


def _restricted_path(session: Session, card: str) -> str:
    return session.project_path("tasks", _restricted_card(card), "restricted")


def _restricted_who(value: Any) -> str:
    who = textsafe.obj(value)
    handle = who.get("handle")
    return "@" + textsafe.inline(handle) if handle else "a deleted account"


def _restricted_state(state: dict[str, Any]) -> str:
    """`version N, changed by @x at T`, or the version alone before the first write."""
    line = f"version {textsafe.inline(state.get('version'))}"
    if state.get("updated_by") or state.get("updated_at"):
        line += (f", changed by {_restricted_who(state.get('updated_by'))}"
                 f" at {textsafe.inline(state.get('updated_at'))}")  # fmt: skip
    return line


def cmd_task_restricted_show(args: argparse.Namespace) -> int:
    """`GET …/tasks/{id}/restricted`; the text quoted as data, its escapes as `maity wait`'s."""
    session = Session(args.options)
    state = textsafe.obj(session.client.call("GET", _restricted_path(session, args.card)))
    if args.json:
        _print_json(state)
        return EXIT_OK
    text = state.get("text")
    print(f"{textsafe.inline(args.card)} restricted text, {_restricted_state(state)}")
    if isinstance(text, str):
        print("\n".join("  " + line for line in textsafe.quote(text)))
    else:
        print("  no restricted text")
    history = [h for h in state.get("history") or [] if isinstance(h, dict)]
    if history:
        print("  changes:")
        for item in history:
            action = "set" if item.get("action") == "set" else "cleared"
            by, at = _restricted_who(item.get("by")), textsafe.inline(item.get("at"))
            print(f"    version {textsafe.inline(item.get('version'))} {action} by {by} at {at}")
    return EXIT_OK


def _restricted_text(source: str) -> str:
    """The text from a file or, with `-`, from stdin, less one final line ending (a file and a
    here-document end with one); the rest is sent as it is and checked by the hub."""
    if source == "-":
        text = _stdin_text()
    else:
        # The path is not repeated in a refusal: a text given there by mistake stays unsaid.
        try:
            placed = _placed_text(source, "--file", quiet=True)
            text = placed if placed is not None else Path(source).read_text(encoding="utf-8")
            text = text.removeprefix(_BOM)
        except UnicodeDecodeError:
            raise UsageError("--file: the file is not UTF-8; save it as UTF-8") from None
        except OSError as exc:
            raise UsageError(
                f"--file: the file cannot be read ({exc.strerror or 'error'})"
            ) from None
    for ending in ("\r\n", "\n"):
        if text.endswith(ending):
            return text[: -len(ending)]
    return text


def _restricted_write(args: argparse.Namespace, method: str, text: str | None) -> int:
    """Read the version, then `PUT` or `DELETE` with it. A `conflict` is never retried: the
    current version and who changed it are read again and said, never the text."""
    session = Session(args.options)
    path = _restricted_path(session, args.card)
    version = textsafe.obj(session.client.call("GET", path)).get("version")
    if not isinstance(version, int):
        raise CommandError("the hub sent no version for the restricted text")
    try:
        if method == "PUT":
            state = session.client.call("PUT", path, body={"text": text, "base_version": version})
        else:
            state = session.client.call("DELETE", path, query=[("base_version", str(version))])
    except hub.HubError as exc:
        if exc.code == "rate_limited" and exc.retry_after is not None:
            # The cap's wait (§1.7), said; the write is not tried again.
            raise CommandError(
                f"{exc}\n  retry after: {exc.retry_after:.0f} s (nothing was written)"
            ) from None
        if exc.code != "conflict":
            raise
        now = textsafe.obj(session.client.call("GET", path))
        raise CommandError(
            f"not written: the restricted text of {textsafe.inline(args.card)} changed after "
            f"it was read; it is now {_restricted_state(now)}. Read it with `maity task "
            "restricted show` and write again if it should still change"
        ) from None
    state = textsafe.obj(state)
    if args.json:
        _print_json(state)
        return EXIT_OK
    done = "set" if method == "PUT" else "cleared"
    print(f"{done} the restricted text of {textsafe.inline(args.card)}: {_restricted_state(state)}")
    return EXIT_OK


def cmd_task_restricted_set(args: argparse.Namespace) -> int:
    """`PUT …/restricted` with `{text, base_version}`, the text from `--file` alone."""
    if args.file is None:
        raise UsageError(_RESTRICTED_ARGV_HINT)
    _restricted_card(args.card)  # before the file or stdin is read
    return _restricted_write(args, "PUT", _restricted_text(args.file))


def cmd_task_restricted_clear(args: argparse.Namespace) -> int:
    """`DELETE …/restricted?base_version=` with the version just read."""
    return _restricted_write(args, "DELETE", None)


# Every command whose leftover words are refused without repeating them (see `main`).
_RESTRICTED_HANDLERS: tuple[Handler, ...] = (
    cmd_task_restricted_show,
    cmd_task_restricted_set,
    cmd_task_restricted_clear,
)
