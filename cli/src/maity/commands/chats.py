"""The chat commands: `chats` lists the conversations, `chat` reads one, `say` writes to a chat,
a member or the project's watchers; split out of cli.py."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from maity import (
    citecheck,
    state,
    textcheck,
    textsafe,
)
from maity.commands.common import (
    ATTACH_MAX,
    CHAT_DEFAULT,
    CHAT_PAGE_MAX,
    FETCHABLE_ID,
    _attachment_line,
    _chat_rules,
    _done,
    _id,
    _placement_clone,
    _post_with,
    _wait_cursor,
)
from maity.session import (
    EXIT_ERROR,
    EXIT_OK,
    CommandError,
    Session,
    UsageError,
    _address,
    _conversations,
    _err,
    _handles,
    _print_json,
)


def cmd_chats(args: argparse.Namespace) -> int:
    items = _conversations(Session(args.options))
    if args.json:
        _print_json(items)
        return EXIT_OK
    if not items:
        print("no conversations")
    for c in items:
        title = textsafe.inline(c.get("title")) if c.get("title") else "-"
        people = ", ".join(textsafe.inline(h) for h in _handles(c).values()) or "-"
        if c.get("unread") is None:
            unread = "reading along"
        else:
            unread = (
                f"unread {textsafe.inline(c.get('unread'))}, "
                f"mentions {textsafe.inline(c.get('mentions_unread') or 0)}"
            )
        closed = "  closed" if c.get("closed_at") else ""
        print(
            f"{textsafe.inline(c.get('id'))}  "
            f"{textsafe.inline(c.get('kind'))}  {title}  {people}  {unread}{closed}"
        )
    return EXIT_OK


def _seq(message: Any) -> int | None:
    seq = textsafe.get(message, "seq")
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else None


def _messages(
    session: Session, conversation: str, query: list[tuple[str, str]]
) -> tuple[list[dict[str, Any]], Any]:
    page = session.client.call(
        "GET", session.project_path("conversations", conversation, "messages"), query=query
    )
    items = [m for m in (textsafe.get(page, "items") or []) if isinstance(m, dict) and _seq(m)]
    return items, page


def _back(
    session: Session, conversation: str, before: int, limit: int
) -> tuple[list[dict[str, Any]], Any]:
    """A `before` read (§9.1, §9.2). A hub that ignores the parameter answers from the
    start of the chat without `earlier`; that is refused rather than shown as history."""
    query = [("before", str(before)), ("limit", str(limit))]
    items, page = _messages(session, conversation, query)
    if "earlier" not in textsafe.obj(page) or any((_seq(m) or 0) >= before for m in items):
        raise CommandError(
            f"the hub does not page back in {conversation} yet (`before`, §9.1); "
            f"read it with --after"
        )
    return items, page


def _read_on(session: Session, conversation: str, after: int) -> list[dict[str, Any]]:
    """Every message after `after`, to the end of the chat. In a group chat this is the read
    that marks them read: the hub keeps the highest `seq` `…/messages` returned (§9.2)."""
    out: list[dict[str, Any]] = []
    while True:
        query = [("after", str(after)), ("limit", str(CHAT_PAGE_MAX))]
        items, _ = _messages(session, conversation, query)
        out.extend(items)
        last = max((_seq(m) or 0 for m in items), default=after)
        if len(items) < CHAT_PAGE_MAX:
            return out
        if last <= after:
            raise CommandError("the hub sent the same page of the chat twice; stopping")
        after = last


def _chat_limit(value: str) -> int:
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= CHAT_PAGE_MAX:
        raise argparse.ArgumentTypeError(f"--limit is 1 to {CHAT_PAGE_MAX}, not {value!r}")
    return int(value)


def _unread_direct(
    session: Session, conversation: str, limit: int
) -> tuple[list[dict[str, Any]], list[str]]:
    """The agent's direct conversation (§9.1): its read position is the event cursor, which
    `wait` and `resume` move and reading here does not. Everything after the cursor, the
    last `limit` of it shown."""
    start = _wait_cursor(session)  # under --for the one kept for the served agent (§13)
    after = _read_on(session, conversation, start)
    items = after[-limit:]
    notes = []
    if len(after) > len(items):
        notes.append(
            f"{len(after) - len(items)} earlier messages after your event cursor not shown: "
            f"maity chat {conversation} --after {start}"
        )
    if items:
        notes.append(
            "these count as read when `maity wait` or `maity resume` moves your event cursor "
            "past them (§9.1)"
        )
    else:
        notes.append("no messages after your event cursor")
    return items, notes


def _unread_group(
    session: Session, conversation: str, listed: dict[str, Any], limit: int
) -> tuple[list[dict[str, Any]], list[str]]:
    """A group chat (§9.2). §9 names no read position, so it is found from the list:
    whoever posts has read up to there, so the `unread` messages are the chat's last ones.
    A `before` read finds the first of them and marks nothing; the `after` read from there
    is the one that marks them read, and it also returns what arrived in between."""
    newest = _seq(listed.get("last_message"))
    unread = listed.get("unread")
    if newest is None:
        return [], ["no messages yet"]
    if not isinstance(unread, int) or isinstance(unread, bool) or unread <= 0:
        return [], [f"no unread messages; earlier: maity chat {conversation} --before {newest + 1}"]
    tail, _ = _back(session, conversation, newest + 1, min(unread, limit))
    if not tail:
        return [], [f"no unread messages; earlier: maity chat {conversation} --before {newest + 1}"]
    first = min(_seq(m) or 0 for m in tail)
    items = _read_on(session, conversation, first - 1)
    back = f"maity chat {conversation} --before {first}"
    if unread > len(tail):
        return items, [f"{unread - len(tail)} earlier unread messages, marked read unshown: {back}"]
    return items, [f"before these: {back}"]


def cmd_chat(args: argparse.Namespace) -> int:
    session = Session(args.options)
    conversation = args.conversation
    listed = next((c for c in _conversations(session) if c.get("id") == conversation), None)
    handles = _handles(listed) if listed else {}
    limit = args.limit or CHAT_DEFAULT
    notes: list[str] = []
    # Read before the messages: what holds in this chat comes first (§9.6, "Rules per side").
    group = conversation.startswith("cnv-") and FETCHABLE_ID.fullmatch(conversation)
    rules = _chat_rules(session, conversation) if group and not args.json else []
    if args.before is not None:
        items, page = _back(session, conversation, args.before, limit)
        earlier = textsafe.get(page, "earlier")
        if isinstance(earlier, int):
            notes.append(f"earlier: maity chat {conversation} --before {earlier}")
    elif args.after is not None:
        query = [("after", str(args.after)), ("limit", str(limit))]
        items, _ = _messages(session, conversation, query)
    elif listed is None:
        raise CommandError(f"{conversation} is not in your conversations (`maity chats`)")
    elif listed.get("kind") == "direct":
        items, notes = _unread_direct(session, conversation, limit)
    else:
        items, notes = _unread_group(session, conversation, listed, limit)
    if args.json:
        _print_json(items)
        return EXIT_OK
    for line in rules:  # above the messages (§9.6)
        print(line)
    for m in items:
        sender = m.get("from")
        who = handles.get(sender, sender) if isinstance(sender, str) else sender
        print(
            f"{textsafe.inline(m.get('seq'))}  {textsafe.inline(who)}  "
            f"{textsafe.inline(m.get('sent_at'))}"
        )
        body = m.get("body")
        for line in textsafe.quote(body if isinstance(body, str) else "(redacted)"):
            print(line)
        for att in m.get("attachments") or []:
            print(f"  attachment {_attachment_line(att)}")
    for note in notes:
        print(note)
    return EXIT_OK


SAY_TYPES = (
    "interface_change",
    "blocker",
    "go_request",
    "review_result",
    "handover",
    "notice",
    "update",
)


def cmd_say(args: argparse.Namespace) -> int:
    attach = args.attach or []
    if len(attach) > ATTACH_MAX:
        raise UsageError(f"at most {ATTACH_MAX} --attach on one message")
    review = getattr(args, "review", None)  # read with the texts (`_load_texts`)
    if review is not None and args.type != "review_result":
        raise UsageError("--review-file goes with --type review_result only")
    if args.type == "review_result" and review is None:
        raise UsageError(
            "--type review_result needs --review-file: the review object as JSON (§8.4)"
        )
    if args.in_reply_to is not None and args.type != "review_result":
        raise UsageError("--in-reply-to goes with --type review_result only")
    if args.chat is not None:
        if args.body is not None:
            raise UsageError("with --chat give only the message: the chat is the recipient")
        if args.type is not None or args.task is not None:
            raise UsageError("a chat message takes neither --type nor --task")
        text = _say_body(args.to, attach)
        session = Session(args.options)
        path = session.project_path("conversations", args.chat, "messages")
        message = _post_with(session, attach, lambda ids: _chat_post(session, path, text, ids))
        return _done(args, message, f"said in {args.chat} (seq {textsafe.get(message, 'seq')})")
    if args.type == "update" and args.task is None:
        raise UsageError("--type update needs --task: the card whose watchers it reaches (§6.4)")
    if args.type == "update" and args.to is None:
        text = _say_body(args.body, attach)
        session = Session(args.options)
        return _say_event(
            args,
            session,
            {"kind": "message", "type": "update", "body": text, "task_id": args.task},
            attach,
            f"sent update to the watchers of {args.task}",
        )
    if args.to is None:
        raise UsageError(
            "say to whom: 'all', 'role:<role>', 'trust:admin', a member id, 'human', or --chat"
        )
    try:
        to = _id(args.to)
    except argparse.ArgumentTypeError as exc:
        raise UsageError(str(exc)) from None
    text = _say_body(args.body, attach)
    # The review is checked in the clone before any request, the recipient's lookup included:
    # a refused review asks nothing of the hub.
    if review is not None:
        cites = citecheck.check(_review_clone(), review)
        if cites.refused:
            # Under a placement the clone is the runner's: one its checks refuse is not "no
            # clone here", and a review checked nowhere is not sent (cli/context/commands.md).
            _err(f"not sent: the review's cites cannot be checked: {cites.unchecked}")
            return EXIT_ERROR
        names = (
            textcheck.check(cites.top, review["head"], text).bad if cites.top is not None else []
        )
        if cites.bad or names:
            if cites.bad:
                # One cite may have two lines (too long, and not on its line): count the cites.
                cited = len({line.split(" ", 1)[0] for line in cites.bad})
                _err(
                    f"not sent: {cited} cite(s) do not stand at the review's head "
                    "or are longer than the hub takes (§8.4)"
                )
            if names:
                _err(
                    f"not sent: {len(names)} name(s) in the text are not there (§8.4); "
                    "write a missing or proposed name without backticks, a command or a removed "
                    "id under `## Ran` or in a fenced block, and a proposed wording, an output, "
                    "a mutation or a removed text next to its line in backticks, not in quotes"
                )
            for line in [*cites.bad, *names]:
                _err(line)
            return EXIT_ERROR
        if cites.unchecked and cites.top is None:
            _err(f"cites and text not checked: {cites.unchecked}")
        elif cites.unchecked:
            _err(f"cites not checked: {cites.unchecked}")
    session = Session(args.options)
    if to != "human" and (args.type is not None or session.data.get("owner_id") != to):
        to = _address(session, to, chat_hint=True)  # handles and aliases (§6.24)
    to_owner = to == "human"
    if not to_owner and args.type is None:
        # A reply to your own human is the chat of your conversation (§8.4, §9); to anyone
        # else a message needs a type. Ids are opaque (§1.1): compared, never parsed.
        to_owner = session.data.get("owner_id") == to
    if to_owner:
        if args.type is not None or args.task is not None:
            raise UsageError("a chat with your human takes neither --type nor --task")
        member_id = session.me  # under --for the served agent's conversation (§2.3)
        if not isinstance(member_id, str):
            raise state.StateError("this agent's member id is not known yet; run `maity resume`")
        path = session.project_path("conversations", member_id, "messages")
        message = _post_with(session, attach, lambda ids: _chat_post(session, path, text, ids))
        return _done(args, message, f"said to your human (seq {textsafe.get(message, 'seq')})")
    if args.type is None:
        raise UsageError(
            f"--type is required when writing to {to}: {', '.join(SAY_TYPES)} "
            "(no --type only for your own human: `maity say human` or their member id)"
        )
    body: dict[str, Any] = {"kind": "message", "type": args.type, "to": to, "body": text}
    if args.task is not None:
        body["task_id"] = args.task
    if review is not None:
        body["review"] = review  # as given: the hub checks it and names each bad path
    if args.in_reply_to is not None:
        body["in_reply_to"] = args.in_reply_to  # the hub checks it (§8.4)
    return _say_event(args, session, body, attach, f"sent {args.type} to {to}")


def _say_event(
    args: argparse.Namespace,
    session: Session,
    body: dict[str, Any],
    attach: list[str],
    said: str,
) -> int:
    def post(ids: list[str]) -> Any:
        sent = {**body, "attachments": ids} if ids else body
        return session.client.call("POST", session.project_path("events"), body=sent)

    event = _post_with(session, attach, post)
    return _done(args, event, f"{said} (seq {textsafe.get(event, 'seq')})")


def _review_clone() -> Path:
    """Where a review's cites are checked: under a runner placement the runner's clone,
    whatever directory the agent works in (for agy the workspace folder that holds it as
    `repo`, §15.5); else the current directory. A placement whose clone cannot be named is
    refused before anything is sent (CommandError): maity never falls back to the current
    directory there (cli/context/runner.md b4a8030d)."""
    root = _placement_clone()
    return root if root is not None else Path.cwd()


def _say_body(value: str | None, attach: list[str]) -> str:
    """The message; empty only when files go with it (§8.7)."""
    if value is None or not value.strip():
        if attach:
            return value or ""
        raise UsageError("the message is empty")
    return value


def _chat_post(session: Session, path: str, text: str, ids: list[str]) -> Any:
    body: dict[str, Any] = {"body": text}
    if ids:
        body["attachments"] = ids
    return session.client.call("POST", path, body=body)
