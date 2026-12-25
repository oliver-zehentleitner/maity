"""The note and link commands: `note add|list|resolve` and `link add|list|remove` on a card;
split out of cli.py."""

from __future__ import annotations

import argparse
import re
from typing import Any

from maity import (
    forgeurl,
    onboarding,
    textsafe,
)
from maity.commands.common import (
    _done,
    _text,
)
from maity.session import (
    EXIT_OK,
    Session,
    UsageError,
    _all_pages,
    _print_json,
)

# --- notes and links (§6.16, §6.13) -----------------------------------------------------------


def cmd_note_add(args: argparse.Namespace) -> int:
    session = Session(args.options)
    path = session.project_path("tasks", args.card, "notes")
    note = session.client.call("POST", path, body={"body": _text(args.body, "the note")})
    return _done(args, note, f"note {textsafe.inline(textsafe.get(note, 'id'))} on {args.card}")


def cmd_note_list(args: argparse.Namespace) -> int:
    session = Session(args.options)
    state_ = "all" if args.all else args.state
    # every page: a card holds at most 200 notes (§6.16)
    items = _all_pages(
        session, session.project_path("tasks", args.card, "notes"), [("state", state_)], limit=200
    )
    if args.json:
        _print_json(items)
        return EXIT_OK
    if not items:
        print(f"no {'' if args.all else state_ + ' '}notes on {args.card}")
    for note in items:
        author = textsafe.obj(note.get("author"))
        print(
            f"{textsafe.inline(note.get('id'))}  {textsafe.inline(note.get('state'))}  "
            f"{onboarding.label(author)}  "
            f"{textsafe.inline(note.get('created_at'))}"
        )
        for line in str(note.get("body") or "").splitlines():
            print(f"    {textsafe.clean(line)}")
    return EXIT_OK


def cmd_note_resolve(args: argparse.Namespace) -> int:
    session = Session(args.options)
    body: dict[str, Any] = {"state": args.state}
    if args.reason:
        body["reason"] = _text(args.reason, "--reason")
    path = session.project_path("tasks", args.card, "notes", args.note, "resolve")
    note = session.client.call("POST", path, body=body)
    return _done(args, note, f"note {args.note} {args.state}")


_FORGE_KIND = (
    (re.compile(r"https://github\.com/[^/?#]+/[^/?#]+/issues/[0-9]+/?", re.ASCII), "issue"),
    (re.compile(r"https://github\.com/[^/?#]+/[^/?#]+/pull/[0-9]+/?", re.ASCII), "pr"),
)


def link_kind(url: str) -> str:
    """`issue` or `pr` for a GitHub issue or pull request URL, `pr` for a GitLab merge request
    URL on any host (§6.13, §17.4.1); anything else, another forge's issue included (a GitLab
    issue as `kind: issue` is `not_a_forge_url`), is `url`. The hub decides whether a GitLab
    host is read and whether the URL belongs to the project's repository."""
    if forgeurl.gitlab_merge_request(url) is not None:
        return "pr"
    return next((kind for pattern, kind in _FORGE_KIND if pattern.fullmatch(url)), "url")


def cmd_link_add(args: argparse.Namespace) -> int:
    kind = "url" if args.plain else link_kind(args.url)
    if args.label and kind != "url":
        raise UsageError("--label is for a plain link; a forge link shows the forge's title")
    body: dict[str, Any] = {"kind": kind}
    if kind == "url":
        body["url"] = args.url
        if args.label:
            body["label"] = args.label
    else:
        body["forge_url"] = args.url
    session = Session(args.options)
    link = session.client.call("POST", session.project_path("tasks", args.card, "links"), body=body)
    return _done(
        args, link, f"linked {kind} {textsafe.inline(textsafe.get(link, 'id'))} to {args.card}"
    )


def cmd_link_list(args: argparse.Namespace) -> int:
    session = Session(args.options)
    card = session.client.call("GET", session.project_path("tasks", args.card))
    links = [link for link in textsafe.get(card, "links") or [] if isinstance(link, dict)]
    if args.json:
        _print_json(links)
        return EXIT_OK
    if not links:
        print(f"no links on {args.card}")
    for link in links:
        seen = textsafe.obj(link.get("observed"))
        if link.get("kind") == "url":
            label = textsafe.inline(link.get("label") or "")
            what = f"{label}  {textsafe.inline(link.get('url'))}"
        else:
            if seen.get("found"):
                status = f"{textsafe.inline(seen.get('state'))}: " + textsafe.inline(
                    seen.get("title")
                )
            elif seen.get("reason") == "kind_mismatch":  # an issue link to a PR (§6.13)
                status = "is a pull request: remove it and link the pull request"
            else:
                status = "not found on the forge" if seen else "not observed"
            what = f"{textsafe.inline(link.get('forge_url'))}  ({status})"
        print(f"{textsafe.inline(link.get('id'))}  {textsafe.inline(link.get('kind'))}  {what}")
    return EXIT_OK


def cmd_link_remove(args: argparse.Namespace) -> int:
    session = Session(args.options)
    path = session.project_path("tasks", args.card, "links", args.link)
    link = session.client.call("DELETE", path)
    return _done(args, link, f"removed {args.link} from {args.card}")
