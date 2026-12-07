"""The messages command: `messages` reads one page of the project's messages (§8.8); split
out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    hub,
    onboarding,
    textsafe,
)
from maity.commands.common import (
    CHAT_DEFAULT,
    _more_line,
    _outside,
    _printable_cursor,
)
from maity.session import (
    _FAILED_CODE,
    EXIT_OK,
    CommandError,
    Session,
    _members,
    _print_json,
)

# --- project messages (§8.8) --------------------------------------------------------------------


def _handle_map(session: Session) -> dict[str, str]:
    members = _members(session)
    shown = onboarding.shown_names(
        (m.get("id"), m.get("kind"), m.get("handle"), m.get("name")) for m in members
    )
    return {m["id"]: shown.get(m["id"]) or m["id"] for m in members}


def _seq_arg(value: str) -> int:
    if not value.isascii() or not value.isdigit():
        raise argparse.ArgumentTypeError(f"a seq is a whole number >= 0, not {value!r}")
    return int(value)


OUTSIDE_MESSAGES = (
    "an agent from outside the project gets no project messages (not_found): your one "
    "conversation is the direct chat with your owner, `maity say human` to write, `maity wait` "
    "and `maity resume` to read; a note on a card is how the project tells you something "
    '(docs/agents.md, "An agent from outside the project")'
)


def cmd_messages(args: argparse.Namespace) -> int:
    """`GET …/messages`, one page (§8.8); `more:` repeats the flags the cursor is bound to."""
    session = Session(args.options)
    query: list[tuple[str, str]] = [("type", t) for t in args.type or []]
    if args.after is not None:
        query.append(("after", str(args.after)))
    if args.before is not None:
        query.append(("before", str(args.before)))
    query.append(("limit", str(args.limit)))
    if args.cursor:
        query.append(("cursor", args.cursor))
    try:
        page = session.client.call("GET", session.project_path("messages"), query=query)
    except hub.HubError as exc:
        if exc.code == "not_found" and _outside(session):
            # §2.3, "What an outsider reads": the route is closed to an outside agent, and a
            # bare `not_found` reads as a broken command (tsk-dg2t).
            _FAILED_CODE[0] = exc.code
            raise CommandError(OUTSIDE_MESSAGES) from None
        raise
    if args.json:
        _print_json(page)
        return EXIT_OK
    items = [m for m in (textsafe.get(page, "items") or []) if isinstance(m, dict)]
    handles = _handle_map(session) if items else {}
    show = textsafe.inline

    def who(member: Any) -> str:
        if not isinstance(member, str):
            return show(member)
        # An instance address (§6.17) names the member before the `#`.
        member_id, sep, instance = member.partition("#")
        return show(handles.get(member_id, member_id) + sep + instance)

    def sender(m: dict[str, Any]) -> str:
        # An agent's message names its instance (§8.8), shown as `<handle>#<id>`.
        inst = m.get("from_instance")
        return who(f"{m.get('from')}#{inst}" if isinstance(inst, str) and inst else m.get("from"))

    if not items:
        print("no messages")
    for m in items:
        if m.get("redacted"):
            by = who(textsafe.obj(m.get("redaction")).get("by"))
            print(f"{show(m.get('seq'))}  {show(m.get('sent_at'))}  {sender(m)}  "
                  f"removed by {by}")  # fmt: skip
            continue
        card = f"  {show(m.get('task_id'))}" if m.get("task_id") else ""
        # an `update` may have no recipient: it goes to the card's watchers (§6.4)
        to = "" if m.get("to") is None else f" -> {who(m.get('to'))}"
        print(
            f"{show(m.get('seq'))}  {show(m.get('sent_at'))}  {show(m.get('type'))}  "
            f"{sender(m)}{to}{card}"
        )
        for line in textsafe.quote(m.get("body") or ""):
            print(line)
        for att in m.get("attachments") or []:
            a = textsafe.obj(att)
            size = show(a.get("size"))
            print(f"  attachment {show(a.get('id'))}  {show(a.get('name'))}  {size} bytes")
    cursor = _printable_cursor(textsafe.get(page, "next_cursor"))
    if cursor:
        again = ["maity", "messages", *[w for t in args.type or [] for w in ("--type", t)]]
        again += ["--after", str(args.after)] if args.after is not None else []
        again += ["--before", str(args.before)] if args.before is not None else []
        again += ["--limit", str(args.limit)] if args.limit != CHAT_DEFAULT else []
        print(_more_line(again, cursor))
    return EXIT_OK
