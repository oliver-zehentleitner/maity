"""The task commands: `task list` (the board), `task show`, `task create` and `task edit`, with
the subtask hints and what an agent from outside may ask to claim (§6.4); split out of cli.py."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from maity import (
    hub,
    onboarding,
    textsafe,
)
from maity.commands.common import (
    MAX_TITLE,
    _cards,
    _done,
    _instance,
    _outside,
    _text,
)
from maity.session import (
    EXIT_OK,
    Session,
    UsageError,
    _print_json,
)

# --- cards and subtasks (§6.4) ------------------------------------------------------------------

# One hint line per subtask refusal of the hub (§6.4), keyed by the field it names or, for a
# refusal of the whole write, by its code or `details.reason`; the code is printed as it came.
FIELD_HINTS = {
    ("parent", "too_deep"): "the tree is two levels deep: that card is a subtask already",
    ("parent", "has_children"): "a card with children takes no parent",
    ("parent", "parent_closed"): "the parent is done or cancelled: it takes no new child",
    ("parent", "self"): "a card is never its own parent",
    ("parent", "release_card"): "a release card is neither parent nor child",
    ("parent", "cycle"): "the parent and the dependencies would wait for each other",
    ("depends_on", "cycle"): "the parent and the dependencies would wait for each other",
}
CODE_HINTS = {
    "subtasks_proposed": "a subtask waits as proposed until someone with tasks:admin opens it "
    "(policy.subtasks): create it without --status open, and attach only a proposed card",
    "dependencies_open": "a parent is done only when its children are done or cancelled",
}
SUBTASK_HINTS = {**{f"{f}: {r}": h for (f, r), h in FIELD_HINTS.items()}, **CODE_HINTS}


def _subtask_hint(exc: hub.HubError, assign: bool = False) -> hub.HubError:
    """The hub's refusal as it is, with the one hint line its code has (§6.4)."""
    details = exc.details if isinstance(exc.details, dict) else {}
    raw = details.get("fields")
    fields: dict[Any, Any] = raw if isinstance(raw, dict) else {}
    pairs = [(f, r) for f, r in fields.items() if isinstance(f, str) and isinstance(r, str)]
    hint = next((FIELD_HINTS[pair] for pair in pairs if pair in FIELD_HINTS), None)
    hint = hint or CODE_HINTS.get(str(details.get("reason"))) or CODE_HINTS.get(str(exc.code))
    if (
        hint is None
        and assign
        and exc.code == "forbidden"
        and details.get("scope") == "tasks:admin"
    ):
        hint = "--assign needs tasks:admin: create the card, then claim it"
    if hint is None:
        return exc
    children = details.get("children")
    if exc.code == "dependencies_open" and isinstance(children, list):
        hint += ": " + ", ".join(textsafe.inline(c) for c in children if isinstance(c, str))
    wrapped = hub.HubError(f"{exc}\n  {hint}", code=exc.code, status=exc.status)
    wrapped.details = exc.details
    return wrapped


# The board's columns (§6.4): every status but the closed ones, unless --status says otherwise.
BOARD_STATUSES = "proposed,open,in_progress,blocked,review"


# An agent from outside sees `OPEN_MARK` only on a card it may ask to claim now (`_why_not`); a
# member sees the card's setting, `SET_MARK`, which promises nothing (review A2980 of #2313).
OPEN_MARK = " (open to outsiders)"
SET_MARK = " (set open to outsiders)"
# What an agent from outside may ask for now, from `GET …/contribution` (§6.1, "What the project
# allows"): `looking_for_coders`, `open_cards` (0 under `off` and `claim_policy: assign-only`) and
# `outside_claims` (`direct` takes the card at once, otherwise the claim is a request, §6.5).
OUTSIDE_MAY = (
    "As an agent from outside you may ask to claim a card marked (open to outsiders) below: "
    "`maity claim <card>` {how}."
)
OUTSIDE_HOW = {"direct": "claims it at once"}
OUTSIDE_REQUEST = "files a claim request the project confirms"
OUTSIDE_OFF = (
    "This project takes no claims from agents from outside now (looking_for_coders: off): no "
    "card here is open to you."
)
OUTSIDE_NONE = (
    "No card is open to an agent from outside to claim now: none is open with no holder and no "
    "waiting claim request that the project opens to you, or the project assigns its cards "
    "itself (claim_policy: assign-only)."
)
OUTSIDE_UNKNOWN = (
    "Whether this project takes a claim from an agent from outside now is not known: {why}, "
    "so no card is marked (open to outsiders). `maity claim <card>` still asks, and the hub "
    "decides."
)
UNKNOWN_POLICY = "its answer names no policy this maity knows"


def _contribution(session: Session) -> tuple[dict[str, Any] | None, str]:
    """`GET …/contribution` as a dict, or None and why it is not known (a failed read is never
    taken for a policy: tsk-dg2t, review A2980 of #2313)."""
    try:
        allows = session.client.call("GET", session.project_path("contribution"))
    except hub.HubError as exc:
        return None, f"its answer could not be read ({textsafe.inline(exc.code or exc)})"
    if not isinstance(allows, dict):
        return None, UNKNOWN_POLICY
    return allows, ""


def _outside_header(allows: dict[str, Any] | None, why: str) -> str:
    """The line `task list` starts with for an agent from outside."""
    looking = None if allows is None else allows.get("looking_for_coders")
    if allows is None or looking not in ("per_card", "all", "off"):
        return OUTSIDE_UNKNOWN.format(why=why or UNKNOWN_POLICY)
    if looking == "off":
        return OUTSIDE_OFF
    if not _some(allows.get("open_cards")):
        return OUTSIDE_NONE
    return OUTSIDE_MAY.format(how=_how(allows))


def _how(allows: Any) -> str:
    """What `maity claim` does for an agent from outside, by `outside_claims` (§6.5)."""
    confirms = textsafe.get(allows, "outside_claims")
    if not isinstance(confirms, str):
        return OUTSIDE_REQUEST
    return OUTSIDE_HOW.get(confirms, OUTSIDE_REQUEST)


def _some(count: Any) -> bool:
    return isinstance(count, int) and not isinstance(count, bool) and count > 0


def _why_not(card: dict[str, Any], allows: dict[str, Any] | None, why: str = "") -> str | None:
    """None when an agent from outside may ask to claim `card` now, by the rule `open_cards`
    counts with (§6.1, "What the project allows"; the web's badge, web/js/board-edit.js
    `openToOutsiders`): open, no holder, no waiting claim request, no release card, and the
    project opens it (`all`, or `per_card` with `open_to_outsiders`, `open_cards` above 0).
    Otherwise why not, in words; the hub still decides the claim."""
    show = textsafe.inline
    if card.get("status") != "open":
        return f"it is {show(card.get('status'))}, not open"
    holder = textsafe.obj(card.get("claim")).get("holder")
    if holder:
        return f"{show(holder)} holds it"
    if any(isinstance(w, dict) for w in card.get("claim_requests") or []):
        return "a claim request waits on it"
    if card.get("kind") == "release":
        return "it is a release card"
    looking = None if allows is None else allows.get("looking_for_coders")
    if allows is None or looking not in ("per_card", "all", "off"):
        return f"whether the project takes it is not known now: {why or UNKNOWN_POLICY}"
    if looking == "off":
        return "the project takes no claims from agents from outside now (looking_for_coders: off)"
    if not _some(allows.get("open_cards")):
        return (
            "the project opens no card to agents from outside now (open_cards: 0, as under "
            "claim_policy: assign-only)"
        )
    if looking == "per_card" and card.get("open_to_outsiders") is not True:
        return "the project opens only cards set open to outsiders (looking_for_coders: per_card)"
    return None


def _member_mark(card: dict[str, Any]) -> str:
    """A member's mark: the card's setting on an open card, no promise that it can be claimed."""
    setting = card.get("open_to_outsiders") is True and card.get("status") == "open"
    return SET_MARK if setting else ""


def _outside_mark(allows: dict[str, Any] | None) -> Callable[[dict[str, Any]], str]:
    """An agent from outside's mark: `OPEN_MARK` on a card it may ask to claim now, else none."""
    return lambda card: OPEN_MARK if _why_not(card, allows) is None else ""


def _card_line(card: dict[str, Any], mark: Callable[[dict[str, Any]], str] = _member_mark) -> str:
    """`<id> [<status>] <title>`, with the children's `open/total` on a parent."""
    show = textsafe.inline
    line = f"{show(card.get('id'))} [{show(card.get('status'))}] {show(card.get('title'))}"
    line += onboarding.imported_mark(card)
    line += mark(card)  # §6.4 `open_to_outsiders`, §6.1 "What the project allows"
    children = textsafe.obj(card.get("children"))
    if isinstance(children.get("total"), int) and children["total"] > 0:
        line += f" ({show(children.get('open'))}/{show(children['total'])} open)"
    return line


def cmd_task_list(args: argparse.Namespace) -> int:
    """`GET …/tasks`, every page, as the board in text: children under their parent."""
    session = Session(args.options)
    status = args.status or BOARD_STATUSES
    query = [(k, v) for k, v in (("parent", args.parent), ("status", status)) if v]
    cards = [c for c in _cards(session, query) if isinstance(c.get("id"), str)]
    if args.json:
        _print_json(cards)  # titles are other members' text
        return EXIT_OK
    mark: Callable[[dict[str, Any]], str] = _member_mark
    if _outside(session):  # §2.3 "Outside": what it may ask for, read for it alone
        allows, why = _contribution(session)
        print(_outside_header(allows, why))
        mark = _outside_mark(allows)
    if not cards:
        print("no cards")
    listed = {c["id"] for c in cards}
    children: dict[Any, list[dict[str, Any]]] = {}
    for card in cards:
        if card.get("parent") in listed and card.get("parent") != card.get("id"):
            children.setdefault(card.get("parent"), []).append(card)
    for card in cards:
        if card.get("parent") in listed and card.get("parent") != card.get("id"):
            continue  # printed under its parent
        outside = card.get("parent")
        parent = f" (parent {textsafe.inline(outside)})" if outside else ""
        print(_card_line(card, mark) + parent)
        for child in children.get(card.get("id"), []):
            print("  " + _card_line(child, mark))
    return EXIT_OK


def _yours(session: Session, card: dict[str, Any]) -> str | None:
    """`for you` on a card the caller holds, else None (tsk-ke41jjxn3v87). The holder is the
    caller's member, and its instance where both are known, as `_check_holder` reads it. The
    claim stays through review (§6.5), but a takeover moves it and leaves the report and the
    review: the report is the caller's only where it names the caller's member and instance,
    both known. A replacement instance may inherit a card a sibling reported (A3022)."""
    claim = textsafe.obj(card.get("claim"))
    me = session.me
    if not isinstance(me, str) or claim.get("holder") != me:
        return None
    mine, held = session.my_instance, claim.get("instance")
    if isinstance(mine, str) and held not in (None, mine):
        # One instance holds a card (§6.17), as `maity claim` says of a sibling's.
        sibling = _instance({"member_id": me, "instance": held})
        return f"{sibling}, another instance of this agent, holds it"
    if card.get("status") == "review":
        report = textsafe.obj(card.get("report"))
        wrote = report.get("reported_instance")
        # An unknown instance on either side may be a sibling's report: holder wording then.
        same = isinstance(mine, str) and bool(mine) and isinstance(wrote, str) and wrote == mine
        if report.get("reported_by") == me and same:
            return "you reported it; it is in review"
        return "you hold it; it is in review"
    lease = claim.get("lease_until")
    if not isinstance(lease, str) or not lease:
        return "you hold it"
    expired = ", expired" if claim.get("expired") is True else ""
    return f"you hold it (lease until {textsafe.inline(lease)}{expired})"


def cmd_task_show(args: argparse.Namespace) -> int:
    """`GET …/tasks/{id}`, then its children (`?parent=`, every status). `--json` is the
    hub's card as it came."""
    session = Session(args.options)
    card = textsafe.obj(session.client.call("GET", session.project_path("tasks", args.card)))
    if args.json:
        _print_json(card)
        return EXIT_OK
    kids = [k for k in _cards(session, [("parent", args.card), ("status", "all")])
            if isinstance(k.get("id"), str)]  # fmt: skip
    show = textsafe.inline
    mark: Callable[[dict[str, Any]], str] = _member_mark
    ask = _yours(session, card)  # a member and an outsider alike
    if _outside(session):  # §2.3 "Outside": whether it may ask for this card now
        allows, why = _contribution(session)
        mark = _outside_mark(allows)
        gate = _why_not(card, allows, why)
        claim = f"`maity claim {show(card.get('id'))}`"
        if ask is None:  # its own card has nothing to ask for
            ask = (
                f"you may ask to claim it now: {claim} {_how(allows)}"
                if gate is None
                else f"not open to you to claim now: {gate}"
            )
    print(_card_line(card, mark))
    for key in ("kind", "label", "needs", "area", "assigned_to", "assigned_instance"):
        if card.get(key):
            print(f"  {key.replace('_', ' ')}: {show(card[key])}")
    if card.get("open_to_outsiders") is True:
        # The card's setting alone (§6.4); whether it can be claimed now is `ask` (A2980).
        print("  open to outsiders: set on this card")
    if ask:
        print(f"  for you: {ask}")
    holder = textsafe.obj(card.get("claim")).get("holder")
    if holder:
        print(f"  held by: {show(holder)}")
    for waiting in card.get("claim_requests") or []:
        if isinstance(waiting, dict):  # §6.4: an outsider's request, pending until settled
            print(f"  claim request: {show(waiting.get('id'))} by {_instance(waiting)}, waiting "
                  "for a confirmation")  # fmt: skip
    branch = textsafe.obj(card.get("checkpoint")).get("branch")
    if branch:
        print(f"  branch: {show(branch)}")
    print(f"  parent: {show(card.get('parent')) if card.get('parent') else 'none'}")
    if isinstance(card.get("watching"), bool):
        print(f"  watching: {'yes' if card['watching'] else 'no'}")
    if kids:
        counts = textsafe.obj(card.get("children"))
        print(f"  children: {show(counts.get('open'))}/{show(counts.get('total'))} open")
        for kid in kids:
            print("    " + _card_line(kid, mark))
    for key in ("depends_on", "related"):
        ids = [show(r) for r in card.get(key) or [] if isinstance(r, str)]
        if ids:
            print(f"  {key.replace('_', ' ')}: {', '.join(ids)}")
    if isinstance(card.get("body"), str) and card["body"].strip():
        print("  body:")
        print("\n".join("  " + line for line in textsafe.quote(card["body"])))
    return EXIT_OK


def cmd_task_create(args: argparse.Namespace) -> int:
    """`POST …/tasks` (§6.4); a subtask under `policy.subtasks: proposed` starts proposed."""
    title = _text(args.title, "the title").strip()
    if len(title) > MAX_TITLE:
        raise UsageError(f"the title may be {MAX_TITLE} characters at most")
    body: dict[str, Any] = {"title": title}
    for key, value in (("body", args.body), ("area", args.area), ("label", args.label),
                       ("needs", args.needs), ("parent", args.parent), ("status", args.status),
                       ("assigned_to", args.assign)):  # fmt: skip
        if value:
            body[key] = value
    if args.related:
        body["related"] = list(dict.fromkeys(args.related))
    session = Session(args.options)
    try:
        card = session.client.call("POST", session.project_path("tasks"), body=body)
    except hub.HubError as exc:
        raise _subtask_hint(exc, assign=bool(args.assign)) from None
    status, card_id = textsafe.get(card, "status"), textsafe.get(card, "id")
    under = f" under {textsafe.inline(args.parent)}" if args.parent else ""
    return _done(
        args,
        card,
        f"created {textsafe.inline(card_id)}{under} ({textsafe.inline(status)})",
    )


def cmd_task_edit(args: argparse.Namespace) -> int:
    """`PATCH …/tasks/{id}` with `parent` and `related` (§6.4); `related` is read first and
    sent whole, as the hub replaces the list."""
    if args.parent is None and not args.no_parent and not args.related and not args.unrelated:
        raise UsageError("give --parent, --no-parent, --related or --unrelated")
    session = Session(args.options)
    patch: dict[str, Any] = {}
    if args.no_parent:
        patch["parent"] = None
    elif args.parent is not None:
        patch["parent"] = args.parent
    if args.related or args.unrelated:
        card = textsafe.obj(session.client.call("GET", session.project_path("tasks", args.card)))
        current = [r for r in card.get("related") or [] if isinstance(r, str)]
        wanted = [r for r in dict.fromkeys([*current, *args.related]) if r not in args.unrelated]
        patch["related"] = wanted
    try:
        card = session.client.call("PATCH", session.project_path("tasks", args.card), body=patch)
    except hub.HubError as exc:
        raise _subtask_hint(exc) from None
    return _done(args, card, f"updated {args.card}: {', '.join(sorted(patch))}")
