"""The duty commands of the agent calendar (docs/api.md §21.5, §13): `duty list`, `done`,
`skip`, `snooze` and `take`, and the keeper's `add`, `edit` and `rm` (§21.1). Their lines
print no text of the duty's author, only ids, versions and times; `list` quotes it under each
item (`maity.duties`)."""

from __future__ import annotations

import argparse
import re
from typing import Any

from maity import duties, hub, textsafe
from maity.commands.common import (
    _DURATION,
    MAX_TITLE,
    _done,
    _text,
    _whole,
    cli_time,
    member_names,
)
from maity.session import (
    EXIT_OK,
    EXIT_PENDING,
    CommandError,
    Session,
    UsageError,
    _all_pages,
    _members,
    _print_json,
    resolve_member,
)

SNOOZE_MIN, SNOOZE_MAX = 15, 1440  # minutes (§21.3); `remind_minutes` has the same range
BODY_BYTES = 4096  # §21.1: a duty's body, at most 4 KiB
AT_MAX = 366 * 86400  # §21.1: a one-off `at`, at most 366 days ahead
TIMES_MAX = 24  # §21.1: `times`, 1 to 24 distinct values
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ORDINALS = (1, 2, 3, 4, -1)
_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]", re.ASCII)
_MONTH_DAY = re.compile(r"[1-9]|[12][0-9]|3[01]", re.ASCII)
_MONTH_WEEKDAY = re.compile(r"(-1|[1-4]):([a-z]{3})", re.ASCII)
# The flags that write a schedule: any of them on `edit` replaces the schedule, so it needs
# the whole of one (cli/context/commands.md, "a schedule is replaced whole").
SCHEDULE_FLAGS = (
    ("at", "--at"),
    ("daily", "--daily"),
    ("weekly", "--weekly"),
    ("monthly", "--monthly"),
    ("every", "--every"),
    ("times", "--times"),
    ("timezone", "--timezone"),
)
_every = _whole(1, 8, "_every")  # a weekly `interval` (§20.1)
_escalate_after = _whole(1, 10, "_escalate_after")  # §21.1
_max_snoozes = _whole(0, 10, "_max_snoozes")  # §21.1
_base_version = _whole(1, None, "_base_version")  # §21.1, "Writes"
WHOLE_SCHEDULE = (
    "a schedule is set whole: --at TIME, or one of --daily, --weekly DAYS [--every N] and "
    "--monthly ON with --times HH:MM[,…] and --timezone Z"
)


def duration_minutes(value: str, flag: str) -> int:
    """A duration as for `maity limit` (`90m`, `1h30m`), as whole minutes from 15 to 1440: the
    `--for` of `duty snooze` (§21.3) and the `--remind` of `duty add` and `edit`
    (`remind_minutes`, §21.1). Anything else is a usage error, never rounded."""
    match = _DURATION.fullmatch(value)
    if not value or not match or not any(match.groups()):
        raise UsageError(f"{flag} {value!r}: a duration such as 30m, 1h or 1h30m")
    if any(g is not None and int(g) == 0 for g in match.groups()):
        raise UsageError(f"{flag} {value!r}: each part of a duration is a positive number")
    d, h, m, s = (int(g or 0) for g in match.groups())
    seconds = ((d * 24 + h) * 60 + m) * 60 + s
    if seconds % 60:
        raise UsageError(f"{flag} {value!r}: whole minutes only")
    minutes = seconds // 60
    if not SNOOZE_MIN <= minutes <= SNOOZE_MAX:
        raise UsageError(f"{flag} {value!r}: {SNOOZE_MIN} minutes to 24 hours")
    return minutes


def snooze_minutes(value: str) -> int:
    """`--for` of `duty snooze`, sent as whole minutes (`duration_minutes`)."""
    return duration_minutes(value, "--for")


def _hinted(exc: hub.HubError, session: Session, duty: str | None = None) -> hub.HubError:
    """The hub's refusal as it is, with one hint line for those a duty command meets first:
    `not_found` (no such occurrence or duty, or a hub without duties), a take of an occurrence
    that is not offered (`details.fields.occurrence: not_offered`), a take another member won
    (`conflict`, `occurrence_taken`: the line names `details.holder`, by handle where a member
    read finds it, else by its id), and for a duty write a caller who keeps no such duty
    (`not_duty_keeper`), another owner's agent (`cross_owner`), a role owner
    (`role_not_built`), the bounds (`too_many`, `too_close`, `too_many_due_times`) and a stale
    `base_version` (`conflict` with `details.current_version`)."""
    details = textsafe.obj(exc.details)
    fields = textsafe.obj(details.get("fields"))
    reason = details.get("reason")
    if exc.code == "invalid" and fields.get("occurrence") == "not_offered":
        hint = duties.NOT_OFFERED_HINT
    elif exc.code == "not_found":
        hint = duties.NOT_FOUND_HINT
    elif exc.code == "conflict" and reason == "occurrence_taken":
        holder = details.get("holder")
        lookup = member_names(session, duties.unknown_ids([details], ("holder",), {}))
        hint = duties.taken_hint(holder, lookup)
    elif exc.code == "conflict" and "current_version" in details:
        hint = duties.conflict_hint(details.get("current_version"), session.project, duty)
    elif exc.code == "forbidden" and reason == "not_duty_keeper":
        hint = duties.NOT_KEEPER_HINT
    elif exc.code == "forbidden" and reason == "cross_owner":
        hint = duties.CROSS_OWNER_HINT
    elif exc.code == "invalid" and fields.get("owner") == "role_not_built":
        hint = duties.ROLE_NOT_BUILT_HINT
    elif exc.code == "invalid" and fields.get("owner") == "too_many":
        hint = duties.TOO_MANY_HINT
    elif exc.code == "invalid" and fields.get("schedule") in duties.SCHEDULE_HINTS:
        hint = duties.SCHEDULE_HINTS[str(fields.get("schedule"))]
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
        raise _hinted(exc, session) from None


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
        raise _hinted(exc, session) from None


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


# --- add, edit, rm (§21.1) -------------------------------------------------------------------
#
# Every check below runs before the first call, so a usage error (exit 2) sends nothing. The
# lines name ids, versions and times only, never the duty's title or body: those are the
# author's text (§21.1, "Whose text"), and `--json` prints the hub's answer as sent.


def _title(value: str) -> str:
    if not value.strip():
        raise UsageError("--title is empty")
    if len(value) > MAX_TITLE:
        raise UsageError(f"--title has {len(value)} characters, at most {MAX_TITLE}")
    return value


def _body(value: str) -> str:
    size = len(value.encode("utf-8", "surrogatepass"))
    if size > BODY_BYTES:
        raise UsageError(f"--body has {size} bytes in UTF-8, at most {BODY_BYTES} (4 KiB)")
    return value


def _weekdays(value: str) -> list[str]:
    days = [d.strip().lower() for d in value.split(",")]
    if not value.strip() or any(d not in WEEKDAYS for d in days):
        raise UsageError(f"--weekly {value!r}: a comma list of {', '.join(WEEKDAYS)}")
    if len(set(days)) != len(days):
        raise UsageError(f"--weekly {value!r}: each weekday once")
    return days


def _monthly(value: str) -> dict[str, Any]:
    """`--monthly ON`: a `month_day` (1 to 31) or `<ordinal>:<weekday>` for `month_weekday`,
    the ordinal 1 to 4 or -1 for the last (§20.1). `-1:fri` starts with a dash, so it is given
    as `--monthly=-1:fri`."""
    if _MONTH_DAY.fullmatch(value):
        return {"month_day": int(value)}
    match = _MONTH_WEEKDAY.fullmatch(value.lower())
    if match and match[2] in WEEKDAYS and int(match[1]) in ORDINALS:
        return {"month_weekday": {"ordinal": int(match[1]), "weekday": match[2]}}
    raise UsageError(
        f"--monthly {value!r}: a day of the month (1 to 31) or <ordinal>:<weekday>, the "
        "ordinal 1 to 4 or -1 for the last (2:tue, --monthly=-1:fri)"
    )


def _times(value: str) -> list[str]:
    times = [t.strip() for t in value.split(",")]
    if any(not _HHMM.fullmatch(t) for t in times):
        raise UsageError(f"--times {value!r}: a comma list of HH:MM (07:30,13:00)")
    if len(set(times)) != len(times):
        raise UsageError(f"--times {value!r}: each time once")
    if len(times) > TIMES_MAX:
        raise UsageError(f"--times {value!r}: at most {TIMES_MAX} times")
    return times


def schedule_of(args: argparse.Namespace) -> dict[str, Any] | None:
    """The `schedule` the flags write, whole (§21.1), or None when no schedule flag is given.
    A one-off `--at` takes no other schedule flag; a recurrence (`--daily`, `--weekly`,
    `--monthly`) needs `--times` and `--timezone`, and `--every` is for `--weekly` alone.
    Anything else, a part of a schedule on `edit` included, is a usage error: a schedule is
    replaced whole, never merged with the stored one."""
    given = [f for attr, f in SCHEDULE_FLAGS if getattr(args, attr, None) not in (None, False)]
    if not given:
        return None
    forms = [f for f in given if f in ("--at", "--daily", "--weekly", "--monthly")]
    if len(forms) != 1:
        named = ", ".join(forms) if forms else ", ".join(given) + " alone"
        raise UsageError(f"{WHOLE_SCHEDULE} ({named} is not)")
    if args.at is not None:
        extra = [f for f in given if f != "--at"]
        if extra:
            raise UsageError(f"--at is a one-off and takes no {', '.join(extra)}")
        return {"at": cli_time("--at", args.at, 1, limit=AT_MAX)}
    missing = [f for f, v in (("--times", args.times), ("--timezone", args.timezone)) if v is None]
    if missing:
        raise UsageError(f"{forms[0]} needs {' and '.join(missing)}: {WHOLE_SCHEDULE}")
    if args.every is not None and args.weekly is None:
        raise UsageError("--every counts weeks: it is for --weekly only")
    if not args.timezone.strip():
        raise UsageError("--timezone is empty: an IANA zone such as Europe/Vienna or UTC")
    rule: dict[str, Any]
    if args.daily:
        rule = {"freq": "daily"}
    elif args.weekly is not None:
        rule = {"freq": "weekly", "weekdays": _weekdays(args.weekly)}
        if args.every is not None:
            rule["interval"] = args.every
    else:
        rule = {"freq": "monthly", **_monthly(args.monthly)}
    return {"recurrence": rule, "times": _times(args.times), "timezone": args.timezone}


def _settings(args: argparse.Namespace) -> dict[str, Any]:
    """`remind_minutes`, `escalate_after` and `max_snoozes`, for the flags given."""
    body: dict[str, Any] = {}
    if args.remind is not None:
        body["remind_minutes"] = duration_minutes(args.remind, "--remind")
    if args.escalate_after is not None:
        body["escalate_after"] = args.escalate_after
    if args.max_snoozes is not None:
        body["max_snoozes"] = args.max_snoozes
    return body


class _Names:
    """The member list, read once and only when a flag names a member."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.members: list[dict[str, Any]] | None = None

    def member(self, which: str, flag: str) -> str:
        if not which.strip():
            raise UsageError(f"{flag} is empty")
        if self.members is None:
            self.members = _members(self.session)
        return resolve_member(self.members, which.removeprefix("member:"))


def _names_one(given: str | None, flag: str) -> None:
    """`--for` and `--escalate-to` checked before the Session, so nothing is read or sent: a
    blank value, or `member:` or `role:` with nothing after it, names no one (exit 2). Without
    this, `member:` would strip to "" and fail only after `GET /members`, with exit 1."""
    if given is None:
        return
    value = given.strip()
    for prefix in ("member:", "role:"):
        if value.startswith(prefix):
            value = value.removeprefix(prefix).strip()
            break
    if not value:
        raise UsageError(f"{flag} {given!r} names no one: a member's handle or id")


def _owner(session: Session, names: _Names, given: str | None) -> str:
    """`owner`: the caller itself without `--for`; `role:<role>` as given (the hub refuses it
    with `role_not_built` until C3); else the member a handle or id names."""
    if given is None:
        me = session.me
        if not me:
            raise CommandError("this clone's state names no member id: run maity resume first")
        return f"member:{me}"
    if given.startswith("role:"):
        return given
    return f"member:{names.member(given, '--for')}"


def _escalate_to(names: _Names, given: str) -> str:
    return "reports_to" if given == "reports_to" else names.member(given, "--escalate-to")


def _consent_request(answer: Any) -> str | None:
    """The request a `202` filed (§21.1). The contract does not give the body's shape: the
    answer itself when it is the request (`id` a `req-` id), else its `request.id`."""
    found = textsafe.get(answer, "id")
    if isinstance(found, str) and found.startswith("req-"):
        return found
    nested = textsafe.get(answer, "request", "id")
    return nested if isinstance(nested, str) and nested else None


def _write(
    session: Session, method: str, path: str, body: dict[str, Any], duty: str | None
) -> tuple[int, Any]:
    try:
        status, answer = session.client.call(method, path, body=body, with_status=True)
    except hub.HubError as exc:
        raise _hinted(exc, session, duty) from None
    return status, answer


def _next(answer: Any) -> str:
    nxt = textsafe.get(answer, "next_due_at")
    return f"next due {nxt}" if isinstance(nxt, str) and nxt else "no due time ahead"


def _answered(args: argparse.Namespace, status: int, answer: Any, line: str) -> int:
    """The line, or with a `202` the consent it waits for and exit 8, `--json` as well: the
    duty is not set yet, and a script must not read it as set."""
    if status == 202:
        request = _consent_request(answer)
        waits = "waits for the owner's consent"
        _done(args, answer, f"{waits}: {request}" if request else waits)
        return EXIT_PENDING
    return _done(args, answer, line)


def cmd_duty_add(args: argparse.Namespace) -> int:
    """`POST …/duties` (§21.1): a duty for the caller, or with `--for` for a member it keeps
    duties of."""
    title = _title(args.title)
    reason = _text(args.reason, "--reason")
    schedule = schedule_of(args)
    if schedule is None:
        raise UsageError(f"duty add needs a schedule: {WHOLE_SCHEDULE}")
    settings = _settings(args)
    body_text = _body(args.body) if args.body else None
    _names_one(args.owner_for, "--for")
    _names_one(args.escalate_to, "--escalate-to")
    session = Session(args.options)
    names = _Names(session)
    body: dict[str, Any] = {"owner": _owner(session, names, args.owner_for), "title": title}
    if body_text is not None:
        body["body"] = body_text
    body["schedule"] = schedule
    body.update(settings)
    if args.escalate_to is not None:
        body["escalate_to"] = _escalate_to(names, args.escalate_to)
    if args.disable:
        body["enabled"] = False
    body["reason"] = reason
    status, answer = _write(session, "POST", session.project_path("duties"), body, None)
    duty = textsafe.get(answer, "id") or "?"
    return _answered(args, status, answer, f"added {duty}, {_next(answer)}")


def cmd_duty_edit(args: argparse.Namespace) -> int:
    """`PATCH …/duties/{dty}` (§21.1) with the fields the flags name. The title and the body go
    together (`text_whole`), and a schedule is replaced whole."""
    reason = _text(args.reason, "--reason")
    if (args.title is None) != (args.body is None):
        raise UsageError(
            "--title and --body go together: a change of the text makes you its author "
            '(docs/api.md §21.1); give the one you keep as it stands, --body "" for none'
        )
    changes: dict[str, Any] = {}
    if args.title is not None:
        changes["title"] = _title(args.title)
        changes["body"] = _body(args.body) if args.body else None
    schedule = schedule_of(args)
    if schedule is not None:
        changes["schedule"] = schedule
    changes.update(_settings(args))
    if args.enable or args.disable:
        changes["enabled"] = bool(args.enable)
    if not changes and args.escalate_to is None:
        raise UsageError(
            "duty edit names what it changes: --title with --body, a whole schedule, --remind, "
            "--escalate-after, --max-snoozes, --escalate-to, --enable or --disable"
        )
    _names_one(args.escalate_to, "--escalate-to")
    session = Session(args.options)
    if args.escalate_to is not None:
        changes["escalate_to"] = _escalate_to(_Names(session), args.escalate_to)
    body = {**changes, "reason": reason}
    if args.base_version is not None:
        body["base_version"] = args.base_version
    path = session.project_path("duties", args.duty)
    status, answer = _write(session, "PATCH", path, body, args.duty)
    duty = textsafe.get(answer, "id") or args.duty
    version = textsafe.get(answer, "version")
    shown = f" (version {version})" if version is not None else ""
    return _answered(args, status, answer, f"changed {duty}{shown}, {_next(answer)}")


def cmd_duty_rm(args: argparse.Namespace) -> int:
    """`DELETE …/duties/{dty}` (§21.1) with `{reason, base_version?}`; the hub answers the duty
    as it was, and ends its pending occurrence `skipped`."""
    body: dict[str, Any] = {"reason": _text(args.reason, "--reason")}
    if args.base_version is not None:
        body["base_version"] = args.base_version
    session = Session(args.options)
    path = session.project_path("duties", args.duty)
    _, answer = _write(session, "DELETE", path, body, args.duty)  # takes effect on the call
    duty = textsafe.get(answer, "id") or args.duty
    return _done(args, answer, f"removed {duty}")
