"""The release commands: `release list`, `release show` and `release tick` read the project's
release cards and tick an item of a release checklist; split out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    textsafe,
)
from maity.commands.common import (
    _cards,
    _done,
)
from maity.session import (
    EXIT_OK,
    CommandError,
    Session,
    _print_json,
)

CLOSED = ("done", "cancelled")


def _releases(session: Session) -> list[dict[str, Any]]:
    """Every release card of the project, following the pages."""
    return _cards(session, [("kind", "release"), ("status", "all")])


def _release_card(session: Session, card: str | None) -> dict[str, Any]:
    if card:
        task = session.client.call("GET", session.project_path("tasks", card))
        if textsafe.get(task, "kind") != "release":
            raise CommandError(f"{card} is not a release card")
        return dict(task)
    current = [r for r in _releases(session) if r.get("status") not in CLOSED]
    if not current:
        raise CommandError("no release is in flight; name one, see `maity release list`")
    return current[0]


def _release_summary(card: dict[str, Any]) -> list[str]:
    release = card.get("release") or {}
    readiness = release.get("readiness") or {}
    # Every field is the hub's, one line each; a checklist item's text is free text, so it
    # stands quoted under its item and no line of it reads as a line of this output.
    one = textsafe.inline
    lines = [
        f"{one(card.get('id'))}  {one(release.get('version'))}  {one(card.get('status'))}  "
        f"ready: {'yes' if readiness.get('ready') else 'no'}"
    ]
    for block in readiness.get("blocking") or []:
        detail = {k: v for k, v in block.items() if k != "reason"}
        extra = " ".join(f"{one(k)}={one(v)}" for k, v in detail.items())
        lines.append(f"  blocking: {one(block.get('reason'))} {extra}".rstrip())
    for item in release.get("checklist") or []:
        mark = "x" if item.get("done") else " "
        lines.append(f"  [{mark}] {one(item.get('id'))}")
        if item.get("text"):
            lines.extend(f"    {line}" for line in textsafe.quote(item.get("text")))
    return lines


def cmd_release_list(args: argparse.Namespace) -> int:
    releases = _releases(Session(args.options))
    if args.json:
        _print_json(releases)
        return EXIT_OK
    if not releases:
        print("no releases")
    for card in releases:
        print(_release_summary(card)[0])
    return EXIT_OK


def cmd_release_show(args: argparse.Namespace) -> int:
    card = _release_card(Session(args.options), args.card)
    return _done(args, card, _release_summary(card))


def cmd_release_tick(args: argparse.Namespace) -> int:
    session = Session(args.options)
    card = args.release or _release_card(session, None).get("id")
    if not isinstance(card, str):
        raise CommandError("the release card has no id")
    path = session.project_path("tasks", card, "checklist", args.item)
    task = session.client.call("POST", path, body={"done": not args.undo})
    action = "unticked" if args.undo else "ticked"
    return _done(args, task, f"{action} {args.item} on {card}")
