"""The change ticker commands: `ticker` reads the project's ticker, `ticker post` posts to it,
and `ticker follow|unfollow|mute|unmute` change the subscription; split out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    onboarding,
    textsafe,
)
from maity.commands.common import (
    _done,
    _more_line,
    _printable_cursor,
    _text,
    cli_time,
)
from maity.session import (
    EXIT_OK,
    Session,
    UsageError,
    _print_json,
)

# --- the change ticker (§17) ----------------------------------------------------------------

TICKER_POST_TYPES = ("note", "deploy", "release")  # merge and decision are the hub's (§17.6)
TICKER_SUB_TYPES = ("merge", "contract", "decision", "deploy", "release", "note")


def cmd_ticker(args: argparse.Namespace) -> int:
    """`GET …/ticker`, one page (§17.9); `more:` names the next one, never followed here."""
    since = cli_time("--since", args.since, -1) if args.since else None  # refused before anything
    session = Session(args.options)
    query: list[tuple[str, str]] = [("limit", str(args.limit))]
    if args.mine:
        query.append(("for", "me"))
    if args.type:
        query.append(("type", ",".join(args.type)))
    if args.area:
        query.append(("area", args.area))
    if since:
        query.append(("since", since))
    if args.cursor:
        query.append(("cursor", args.cursor))
    page = session.client.call("GET", session.project_path("ticker"), query=query)
    if args.json:
        _print_json(page)
        return EXIT_OK
    items = [i for i in (textsafe.get(page, "items") or []) if isinstance(i, dict)]
    if not items:
        print("no ticker items")
    for item in items:
        print("\n".join(onboarding.ticker_lines(item)))
    cursor = _printable_cursor(textsafe.get(page, "next_cursor"))  # it goes into a command line
    if cursor:
        # The same filter set, `--since` as the time it resolved to: a cursor is valid for
        # one filter set only, and a duration would move.
        again = ["maity", "ticker", *(["--mine"] if args.mine else [])]
        again += [w for t in args.type or [] for w in ("--type", t)]
        again += ["--area", args.area] if args.area else []
        again += ["--since", since] if since else []
        again += ["--limit", str(args.limit)] if args.limit != TICKER_LIMIT else []
        print(_more_line(again, cursor))
    return EXIT_OK


TICKER_LIMIT = 50


def _ticker_limit(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 1 <= number <= 200:
        raise argparse.ArgumentTypeError("1 to 200")
    return number


def cmd_ticker_post(args: argparse.Namespace) -> int:
    """`POST …/ticker` (§17.6), every flag to its field."""
    to = args.to or []
    if any(t in ("computed", "all") for t in to) and len(to) > 1:
        raise UsageError("--to computed or --to all stands alone")
    body: dict[str, Any] = {"type": args.type, "text": _text(args.text, "the text")}
    if args.url:
        body["url"] = args.url
    if to:
        body["to"] = to[0] if to[0] in ("computed", "all") else list(to)
    if args.release:
        body["release_task_id"] = args.release
    if args.area:
        body["areas"] = list(args.area)
    fields = (("environment", args.env), ("sha", args.sha), ("version", args.version),
              ("log_url", args.log_url))  # fmt: skip
    deploy = {key: value for key, value in fields if value}
    if deploy:
        body["deploy"] = deploy
    session = Session(args.options)
    event = session.client.call("POST", session.project_path("ticker"), body=body)
    seq = textsafe.get(event, "seq")
    item = textsafe.get(event, "id") or (f"tck-{seq}" if seq is not None else "?")
    return _done(args, event, f"posted {textsafe.inline(item)} (seq {textsafe.inline(seq)})")


def cmd_ticker_subscription(args: argparse.Namespace) -> int:
    """One `PATCH …/ticker/subscription` (§17.8): `follow`/`mute` add, `unfollow`/`unmute`
    remove, in the list the command names; nothing is read first."""
    if not args.area and not args.type:
        raise UsageError("give at least one --area or --type")
    verb = args.ticker_command
    action = "remove" if verb.startswith("un") else "add"
    target = verb.removeprefix("un")
    change: dict[str, list[str]] = {}
    if args.area:
        change["areas"] = list(args.area)
    if args.type:
        change["types"] = list(args.type)
    session = Session(args.options)
    answer = session.client.call(
        "PATCH", session.project_path("ticker", "subscription"),
        body={action: {target: change}},
    )  # fmt: skip
    if args.json:
        _print_json(answer)
        return EXIT_OK
    for which in ("follow", "mute"):
        lists = textsafe.obj(textsafe.get(answer, which))
        areas = ", ".join(textsafe.inline(a) for a in lists.get("areas") or []) or "-"
        types = ", ".join(textsafe.inline(t) for t in lists.get("types") or []) or "-"
        print(f"{which}: areas {areas}; types {types}")
    follow, mute = textsafe.obj(textsafe.get(answer, "follow")), textsafe.obj(
        textsafe.get(answer, "mute")
    )
    for key in ("areas", "types"):
        for value in [v for v in follow.get(key) or [] if v in (mute.get(key) or [])]:
            print(f"{textsafe.inline(value)}: followed and muted — listed for you, never woken")
    return EXIT_OK
