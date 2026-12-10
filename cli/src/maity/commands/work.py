"""The work commands: asking and answering requests, claims and watches on cards, and
checkpoints; split out of cli.py."""

from __future__ import annotations

import argparse
import json
import urllib.parse
from pathlib import Path
from typing import Any

from maity import (
    gitfacts,
    hub,
    sign,
    textsafe,
)
from maity.commands.common import (
    MAX_TITLE,
    _done,
    _instance,
    _read_bytes,
    _text,
)
from maity.session import (
    EXIT_ERROR,
    EXIT_PENDING,
    Session,
    UsageError,
    _address,
    _err,
    _member_id,
    _members,
    resolve_member,
)

MAX_OPTIONS = 8


def _ask_body(args: argparse.Namespace) -> dict[str, Any]:
    lines = args.question.strip().splitlines()
    if not lines:
        raise UsageError("the question is empty")
    title, summary = lines[0].strip(), "\n".join(lines[1:]).strip()
    if len(title) > MAX_TITLE:
        raise UsageError(f"the first line is the title and may be {MAX_TITLE} characters at most")
    if len(args.option) > MAX_OPTIONS:
        raise UsageError(f"at most {MAX_OPTIONS} --option values")
    if args.request_class in ("decision", "consent") and len(args.option) == 1:
        raise UsageError("give at least two --option values, or none for a free-text answer")
    body: dict[str, Any] = {"class": args.request_class, "title": title}
    if summary:
        body["summary"] = summary
    if args.tried:
        body["tried"] = args.tried
    if args.option:
        body["options"] = [{"id": f"o{i}", "label": o} for i, o in enumerate(args.option, 1)]
    if args.to != "human":
        body["to"] = args.to
    body["priority"] = args.priority
    if args.task:
        body["task_id"] = args.task
    if args.wait:
        body["while_open"] = "wait"  # absent, the hub takes the class's default (§7)
    if args.action is not None:
        body["action"] = _action(args.action, args.action_body)
    elif args.action_body is not None:
        raise UsageError("--action-body goes with --action")
    return body


ACTION_METHODS = ("POST", "PUT", "PATCH", "DELETE")
ACTION_BODY_MAX = 48 * 1024  # §7


def _action(spec: str, body_source: str | None) -> dict[str, Any]:
    """`action: {method, path, query, body}` for a proxy's request for the owner's go on one
    call (§2.3, §7). The query is put in the order `maity api` signs and sends it, and the
    body is the file's text exactly, so the later call matches by its bytes' SHA-256."""
    method, _, target = spec.strip().partition(" ")
    method, target = method.upper(), target.strip()
    if method not in ACTION_METHODS or not target.startswith("/") or " " in target:
        raise UsageError(
            f'--action is "METHOD PATH[?QUERY]", METHOD one of {", ".join(ACTION_METHODS)}, '
            f'PATH starting with /, e.g. "PATCH /projects/oliver/maity/members/agt-b"'
        )
    if "#" in target:
        raise UsageError("--action: a path has no fragment")
    path, _, query = target.partition("?")
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    body: str | None = None
    if body_source is not None:
        data = _read_bytes(body_source, "--action-body")
        if len(data) > ACTION_BODY_MAX:
            raise UsageError("--action-body is at most 48 KiB")
        try:
            body = data.decode("utf-8")
            json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise UsageError("--action-body is not JSON text in UTF-8") from None
        # The hub counts the text, the request's own cap counts it escaped (§1.7),
        # without the two quotes around it: a body with nothing to escape fits exactly.
        if len(json.dumps(body)) - 2 > ACTION_BODY_MAX:
            raise UsageError(
                "--action-body is at most 48 KiB also once escaped as a JSON string: "
                "quotes and non-ASCII characters take more bytes on the wire"
            )
    return {
        "method": method,
        "path": path.removeprefix(hub.API),
        "query": sign.canonical_query(pairs) or None,
        "body": body,
    }


def cmd_ask(args: argparse.Namespace) -> int:
    body = _ask_body(args)
    session = Session(args.options)
    if "to" in body:
        body["to"] = _address(session, body["to"])
    request = session.client.call("POST", session.project_path("requests"), body=body)
    rid, rclass, rstatus = (textsafe.get(request, k) for k in ("id", "class", "status"))
    return _done(args, request, f"asked {rid} ({rclass}, {rstatus})")


def cmd_request_withdraw(args: argparse.Namespace) -> int:
    body = {} if args.reason is None else {"reason": _text(args.reason, "--reason")}
    session = Session(args.options)
    path = session.project_path("requests", args.request, "withdraw")
    request = session.client.call("POST", path, body=body)
    return _done(args, request, f"withdrawn {textsafe.inline(args.request)}")


def cmd_request_forward(args: argparse.Namespace) -> int:
    body = {} if args.reason is None else {"reason": _text(args.reason, "--reason")}
    session = Session(args.options)
    if args.on_behalf_of is None:
        body["to"] = _address(session, args.to)
    else:
        # A proxy forwards for its owner (§2.3, §7); the hub refuses it from anyone else.
        # One read of the member list resolves both names.
        members = _members(session)
        body["to"] = _address(session, args.to, members)
        body["on_behalf_of"] = resolve_member(members, args.on_behalf_of)
    path = session.project_path("requests", args.request, "forward")
    request = session.client.call("POST", path, body=body)
    return _done(args, request, f"forwarded {textsafe.inline(args.request)}")


def cmd_request_claim(args: argparse.Namespace) -> int:
    session = Session(args.options)
    path = session.project_path("requests", args.request, "claim")
    request = session.client.call("POST", path, body={})
    return _done(args, request, f"claimed {textsafe.inline(args.request)}")


def cmd_claim(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if args.reason is not None:
        body["reason"] = _text(args.reason, "--reason")
    session = Session(args.options)
    path = session.project_path("tasks", args.card)
    note, status = "", 200
    try:
        status, task = session.client.call("POST", f"{path}/claim", body=body, with_status=True)
    except hub.HubError as exc:
        refused = _claim_request_refused(exc)
        if refused is not None:
            raise refused from None
        # A repeated claim after a dropped connection: the first one went through.
        mine = session.me
        if exc.code != "already_claimed" or not mine or exc.details.get("holder") != mine:
            raise
        holding = exc.details.get("instance")
        if holding != session.my_instance:
            # A card is held by one instance (§6.17): the sibling's claim stays the sibling's.
            held = (
                f"{_instance({'member_id': mine, 'instance': holding})}, another"
                if holding
                else "another"
            )
            _err(
                f"{args.card} is held by {held} instance of this agent; "
                f"`maity takeover {args.card} --reason R` asks for it (already_claimed)"
            )
            return EXIT_ERROR
        task, note = session.client.call("GET", path), " (it was already yours)"
    waiting = task.get("claim_request") if isinstance(task, dict) else None
    lease = textsafe.get(task, "claim", "lease_until")
    if status == 202 and isinstance(waiting, dict):
        # An outsider's claim (`202`, docs/api.md §6.5): a request is filed, no card is taken.
        # Exit 8 with the text and with --json alike: a script must not read it as a lease.
        _done(
            args,
            task,
            f"claim request {textsafe.inline(waiting.get('id'))} filed for {args.card};"
            " it waits for a confirmation, and the card is not yours yet: a person of the"
            " project confirms or declines it (an agent confirmer too, where the project allows"
            " that); `maity wait` tells you which",
        )
        return EXIT_PENDING
    if status == 202 or not isinstance(lease, str) or not lease:
        # The card is yours only where the answer says so: a lease (§6.5). A `202` without a
        # claim request, or a success without a lease, takes nothing as far as the CLI can
        # tell, and never prints `claimed`: a script on the exit code would start work on it.
        what = "no claim request" if status == 202 else "no lease"
        _err(
            f"the hub answered the claim of {args.card} with {status} and {what}: the card is "
            f"not reported as yours; check it with `maity task show {args.card}`"
        )
        return EXIT_ERROR
    return _done(args, task, f"claimed {args.card}{note}; lease until {lease}")


def _claim_request_refused(exc: hub.HubError) -> hub.HubError | None:
    """The two refusals of an outsider's new claim request (docs/api.md §6.5) in words, as
    the same error (its code and details kept, so the machine line still says
    `forbidden declined_on_card` or `forbidden outside_claim_requests_open_max`); None for
    every other error."""
    reason = exc.details.get("reason")
    if exc.code == "forbidden" and reason == "declined_on_card":
        text = (
            "your claim request for this card was declined; you can ask again once the card "
            "is reopened or reassigned (declined_on_card)"
        )
    elif exc.code == "forbidden" and reason == "outside_claim_requests_open_max":
        cap = exc.details.get("max")
        # The cap, never a count: after an admin lowers it, more than `max` may wait.
        has = (
            f"this project allows {cap} waiting claim requests per agent and this agent has "
            "that many or more"
            if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0
            else "this agent is at or over this project's limit of waiting claim requests"
        )
        text = f"{has}; ask again once fewer wait (outside_claim_requests_open_max)"
    else:
        return None
    said = hub.HubError(text, code=exc.code, status=exc.status)
    said.details, said.retry_after = exc.details, exc.retry_after
    return said


def cmd_unclaim(args: argparse.Namespace) -> int:
    session = Session(args.options)
    task = session.client.call("POST", session.project_path("tasks", args.card, "release"), body={})
    return _done(args, task, f"gave {args.card} back; it is {textsafe.get(task, 'status')} again")


def cmd_watch(args: argparse.Namespace) -> int:
    session = Session(args.options)
    task = session.client.call("PUT", session.project_path("tasks", args.card, "watch"))
    return _done(args, task, f"watching {args.card}")


def cmd_unwatch(args: argparse.Namespace) -> int:
    session = Session(args.options)
    task = session.client.call("DELETE", session.project_path("tasks", args.card, "watch"))
    return _done(args, task, f"no longer watching {args.card}")


def cmd_checkpoint(args: argparse.Namespace) -> int:
    body: dict[str, Any] = {
        "last_step": _text(args.message, "-m"),
        "next_step": _text(args.next, "--next"),
    }
    session = Session(args.options)
    path = session.project_path("tasks", args.card, "checkpoint")
    if args.no_code:
        task = session.client.call("POST", path, body=body)
        return _done(args, task, f"checkpoint on {args.card} (no code)")
    head, branch = gitfacts.position(Path.cwd())
    body["head"] = head
    if branch is None:
        _err(
            "warning: HEAD is detached, so this checkpoint names no branch; run it from the "
            "checkout the work is on (a worktree works), or use --no-code for a card that "
            "is not code"
        )
    else:
        body["branch"] = branch
        try:  # only for the warning: a card this call cannot read still gets its checkpoint
            before = session.client.call("GET", session.project_path("tasks", args.card))
        except hub.HubError:
            before = None
        earlier = textsafe.get(before, "checkpoint", "branch")
        if isinstance(earlier, str) and earlier != branch:
            _err(
                f"warning: the card's last checkpoint was on {textsafe.inline(earlier)}, "
                f"this one is on {textsafe.inline(branch)}; check you are in the right "
                "checkout"
            )
    task = session.client.call("POST", path, body=body)
    where = f"at {head[:12]} on {branch or 'a detached HEAD'}"
    return _done(args, task, f"checkpoint on {args.card} {where}")


def cmd_answer(args: argparse.Namespace) -> int:
    if args.reply is None and args.text is None:
        raise UsageError("give --reply, --text, or both")
    body: dict[str, Any] = {}
    if args.reply is not None:
        body["reply_id"] = _text(args.reply, "--reply")
    if args.text is not None:
        body["text"] = _text(args.text, "--text")
    session = Session(args.options)
    if args.on_behalf_of is not None:
        # A proxy records its owner's answer (§2.3); the hub refuses it from anyone else.
        body["on_behalf_of"] = _member_id(session, args.on_behalf_of)
    path = session.project_path("requests", args.request, "answer")
    request = session.client.call("POST", path, body=body)
    return _done(args, request, f"answered {args.request}; it is {textsafe.get(request, 'status')}")
