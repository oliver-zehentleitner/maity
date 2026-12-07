"""The takeover command: `takeover` opens a takeover of a card, or accepts, objects to,
withdraws, escalates or lists takeovers (§6.19); split out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    hub,
    state,
    textsafe,
)
from maity.commands.common import (
    _id,
    _instance,
    _text,
)
from maity.session import (
    EXIT_OK,
    CommandError,
    LocalRefusal,
    Session,
    UsageError,
    _address,
    _all_pages,
    _print_json,
)

# --- takeover (§6.19) ---------------------------------------------------------------------------

TAKEOVER_ACTIONS = ("accept", "object", "withdraw", "escalate", "list")


def _takeover_lines(t: dict[str, Any]) -> list[str]:
    show = textsafe.inline
    status = str(t.get("status"))
    line = (
        f"{show(t.get('id'))}  {show(t.get('task_id'))}  {show(status)}  "
        f"{_instance(t.get('from'))} -> {_instance(t.get('to'))}"
    )
    if status == "open":
        line += f"  window until {show(t.get('window_ends_at'))}"
    outcome = textsafe.obj(t.get("outcome"))
    if outcome:
        line += f"  ({show(outcome.get('how'))})"
    out = [line, "  reason:", *("  " + q for q in textsafe.quote(t.get("reason") or ""))]
    objection = textsafe.obj(t.get("objection"))
    if objection:
        by = textsafe.obj(objection.get("by"))
        who = f"{show(by.get('kind'))} {show(by.get('member_id') or by.get('id'))}"
        out += [
            f"  objected by {who}:",
            *("  " + q for q in textsafe.quote(objection.get("reasons") or "")),
        ]
    return out


def _takeover_call(session: Session, method: str, path: str, body: Any = None) -> Any:
    try:
        return session.client.call(method, path, body=body)
    except hub.HubError as exc:
        if (
            exc.code == "forbidden"
            and path.endswith("/respond")
            and not textsafe.get(exc.details, "reason")
        ):
            raise CommandError(
                f"{exc}\nmost likely another instance of your team holds the card: only the "
                "holding instance accepts or objects (§6.19)"
            ) from None
        raise


def cmd_takeover(args: argparse.Namespace) -> int:
    """`maity takeover <card> --reason R [--to ADDR]`, or one of TAKEOVER_ACTIONS."""
    session = Session(args.options)
    if args.what in TAKEOVER_ACTIONS:
        return _takeover_action(session, args)
    if args.takeover is not None or args.reasons is not None or args.status or args.card:
        raise UsageError("opening a takeover takes a card, --reason and optionally --to")
    if not args.reason:
        raise UsageError("--reason is required: the holder and its owner read it")
    card_id = _id_or_usage(args.what)
    body: dict[str, Any] = {"reason": _text(args.reason, "--reason")}
    if args.to:
        body["to"] = _address(session, args.to)
    path = session.project_path("tasks", card_id, "takeover")
    takeover = _takeover_call(session, "POST", path, body)
    if args.json:
        _print_json(takeover)
    else:
        print("\n".join(_takeover_lines(textsafe.obj(takeover))))
    return EXIT_OK


def _check_holder(session: Session, tid: str, takeover: dict[str, Any]) -> None:
    """Only the holding instance answers for the card (§6.19). Checked before sending, so an
    agent learns the rule, not a bare `forbidden`. The instance is the hub's to check: this clone
    does not know its own."""
    me = session.me  # a bridge answers for the card its served agent holds (§6.19)
    if not isinstance(me, str):
        raise state.StateError("this agent's member id is not known yet; run `maity resume`")
    holder = textsafe.obj(takeover.get("from"))
    mine = session.my_instance
    other_instance = isinstance(mine, str) and holder.get("instance") not in (None, mine)
    if holder.get("member_id") != me or other_instance:
        raise LocalRefusal(
            f"{tid}: only the holder ({_instance(holder)}) or its owner accepts or objects; "
            "the requester may withdraw or escalate"
        )


def _id_or_usage(value: str) -> str:
    try:
        return _id(value)
    except argparse.ArgumentTypeError as exc:
        raise UsageError(str(exc)) from None


def _takeover_action(session: Session, args: argparse.Namespace) -> int:
    action = args.what
    if args.to is not None:
        raise UsageError("--to only goes with opening a takeover")
    if action == "list":
        if args.takeover is not None or args.reason or args.reasons:
            raise UsageError("`takeover list` takes --status all and --card only")
        query = [("status", "all")] if args.status == "all" else []
        query += [("task_id", args.card)] if args.card else []
        items = _all_pages(session, session.project_path("takeovers"), query)
        if args.json:
            _print_json(items)
            return EXIT_OK
        if not items:
            print("no open takeovers" if args.status != "all" else "no takeovers")
        for t in items:
            print("\n".join(_takeover_lines(t)))
        return EXIT_OK
    if args.status or args.card:
        raise UsageError("--status and --card go with `takeover list`")
    if args.takeover is None:
        raise UsageError(f"`takeover {action}` needs the takeover id, e.g. tko-0003")
    tid = _id_or_usage(args.takeover)
    path = session.project_path("takeovers", tid)
    if action in ("accept", "object"):
        if args.reason:
            raise UsageError(f"`takeover {action}` takes --reasons, not --reason")
        if action == "accept":
            if args.reasons is not None:
                raise UsageError("accept takes no --reasons")
            body: dict[str, Any] = {"accept": True}
        else:
            body = {"object": {"reasons": _text(args.reasons or "", "--reasons")}}
        _check_holder(session, tid, textsafe.obj(session.client.call("GET", path)))
        answer = _takeover_call(session, "POST", f"{path}/respond", body)
    else:
        if args.reasons is not None:
            raise UsageError(f"`takeover {action}` takes --reason, not --reasons")
        body = {"reason": _text(args.reason, "--reason")} if args.reason else {}
        answer = _takeover_call(session, "POST", f"{path}/{action}", body)
    if args.json:
        _print_json(answer)
    else:
        print("\n".join(_takeover_lines(textsafe.obj(answer))))
    return EXIT_OK
