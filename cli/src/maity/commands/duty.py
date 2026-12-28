"""The duty commands of the agent calendar (docs/api.md §21.5, §13): `duty list`, `done`,
`skip`, `snooze` and `take`. Their lines print no text of the duty's author; `list` quotes it
under each item (`maity.duties`)."""

from __future__ import annotations

import argparse
import time
from typing import Any

from maity import duties, hub, onboarding, textsafe
from maity.commands.common import (
    _DURATION,
    FETCHABLE_ID,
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

SNOOZE_MIN, SNOOZE_MAX = 15, 1440  # minutes (§21.3)


def snooze_minutes(value: str) -> int:
    """`--for` of `duty snooze`: a duration as for `maity limit` (`90m`, `1h30m`), sent as whole
    minutes from 15 to 1440 (§21.3); anything else is a usage error, never rounded."""
    match = _DURATION.fullmatch(value)
    if not value or not match or not any(match.groups()):
        raise UsageError(f"--for {value!r}: a duration such as 30m, 1h or 1h30m")
    if any(g is not None and int(g) == 0 for g in match.groups()):
        raise UsageError(f"--for {value!r}: each part of a duration is a positive number")
    d, h, m, s = (int(g or 0) for g in match.groups())
    seconds = ((d * 24 + h) * 60 + m) * 60 + s
    if seconds % 60:
        raise UsageError(f"--for {value!r}: whole minutes only")
    minutes = seconds // 60
    if not SNOOZE_MIN <= minutes <= SNOOZE_MAX:
        raise UsageError(f"--for {value!r}: {SNOOZE_MIN} minutes to 24 hours")
    return minutes


def member_names(session: Session, members: list[str], end: float | None = None) -> duties.Lookup:
    """member id -> (name, kind), one `GET …/members/{id}` each, for the authors and holders a
    duty line names (the hub sends bare ids, §21.1). `end` (time.monotonic) bounds the reads, as
    `wait` bounds its own; a member the hub does not answer for keeps its id."""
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


def _hinted(exc: hub.HubError) -> hub.HubError:
    """The hub's refusal as it is, with one hint line for the two a duty command meets first:
    `not_found` (no such occurrence, or a hub without duties) and a take of an occurrence that
    is not offered (`details.fields.occurrence: not_offered`)."""
    fields = textsafe.obj(textsafe.get(exc.details, "fields"))
    if exc.code == "invalid" and fields.get("occurrence") == "not_offered":
        hint = duties.NOT_OFFERED_HINT
    elif exc.code == "not_found":
        hint = duties.NOT_FOUND_HINT
    else:
        return exc
    wrapped = hub.HubError(f"{exc}\n  {hint}", code=exc.code, status=exc.status)
    wrapped.details = exc.details
    return wrapped


def _post(session: Session, occurrence: str, action: str, body: dict[str, Any]) -> Any:
    path = session.project_path("duty-occurrences", occurrence, action)
    try:
        return session.client.call("POST", path, body=body)
    except hub.HubError as exc:
        raise _hinted(exc) from None


def _occ(answer: Any, given: str) -> str:
    found = textsafe.get(answer, "id")
    return found if isinstance(found, str) and found else given


def cmd_duty_done(args: argparse.Namespace) -> int:
    session = Session(args.options)
    body = {"note": _text(args.note, "-m")} if args.note is not None else {}
    answer = _post(session, args.occurrence, "done", body)
    return _done(args, answer, f"done {_occ(answer, args.occurrence)}")


def cmd_duty_skip(args: argparse.Namespace) -> int:
    session = Session(args.options)
    answer = _post(session, args.occurrence, "skip", {"reason": _text(args.reason, "--reason")})
    return _done(args, answer, f"skipped {_occ(answer, args.occurrence)}")


def cmd_duty_snooze(args: argparse.Namespace) -> int:
    body = {"minutes": snooze_minutes(args.duration)} if args.duration is not None else {}
    session = Session(args.options)
    answer = _post(session, args.occurrence, "snooze", body)
    until = textsafe.get(answer, "next_remind_at") or "?"
    return _done(args, answer, f"snoozed {_occ(answer, args.occurrence)} until {until}")


def cmd_duty_take(args: argparse.Namespace) -> int:
    session = Session(args.options)
    answer = _post(session, args.occurrence, "take", {})
    return _done(args, answer, f"took {_occ(answer, args.occurrence)}")


def _pages(session: Session, path: str, query: list[tuple[str, str]]) -> list[dict[str, Any]]:
    try:
        return _all_pages(session, path, query)
    except hub.HubError as exc:
        raise _hinted(exc) from None


def cmd_duty_list(args: argparse.Namespace) -> int:
    """The caller's pending occurrences and those offered to it, then its duties (`--all`: the
    project's) with their next due time (§13); every page of each read."""
    session = Session(args.options)
    query = [] if args.all else [("owner", "member:me")]
    listed = _pages(session, session.project_path("duties"), query)
    occurrences = session.project_path("duty-occurrences")
    due = _pages(session, occurrences, [("holder", "me"), ("state", "pending")])
    offered = _pages(session, occurrences, [("offered_to", "me"), ("state", "pending")])
    if args.json:
        _print_json({"due": due, "offered": offered, "duties": listed})
        return EXIT_OK
    lookup = member_names(
        session, duties.unknown_ids([*due, *offered, *listed], duties.PARTY_KEYS, {})
    )
    slug = textsafe.inline(session.project)
    out: list[str] = []
    for title, lines in (
        ("Duties due:", [ln for item in due for ln in _due(item, slug, lookup)]),
        (
            "Duties offered to your role:",
            [ln for item in offered for ln in _offered(item, slug, lookup)],
        ),
        (
            "Duties of the project:" if args.all else "Your duties:",
            [ln for item in listed for ln in _duty(item, slug, lookup)],
        ),
    ):
        if lines:
            out += [*([""] if out else []), title, *lines]
    if not out:
        out = ["no duties of the project" if args.all else "no duties and no open occurrences"]
    print(textsafe.clean("\n".join(out)))
    return EXIT_OK


def _due(item: dict[str, Any], slug: str, lookup: duties.Lookup) -> list[str]:
    packet = {"duties": {"due": [item]}}
    return duties.due_lines(packet, slug, lookup)


def _offered(item: dict[str, Any], slug: str, lookup: duties.Lookup) -> list[str]:
    packet = {"duties": {"offered": [item]}}
    return duties.offered_lines(packet, slug, lookup)


def _duty(item: dict[str, Any], slug: str, lookup: duties.Lookup) -> list[str]:
    """One duty: `<dty> (<owner>), next due <time>`, `, disabled` when it is off, its text
    quoted under it."""
    line = f"  {textsafe.inline(item.get('id'))} ({textsafe.inline(item.get('owner') or '?')})"
    if item.get("enabled") is False:
        line += ", disabled"
    nxt = item.get("next_due_at")
    line += f", next due {textsafe.inline(nxt)}" if nxt else ", no due time ahead"
    with_id = {**item, "duty_id": item.get("id")}
    return [line, *duties.text_lines(with_id, slug, lookup, indent="    ")]
