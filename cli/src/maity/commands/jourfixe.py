"""The jour fixe commands: `jourfixe` shows the series and rounds, and its subcommands answer,
read answers, withdraw, post the statement, posts, further steps and the report, start a
round and set moderators and the caller's own choices; split out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    hub,
    textsafe,
)
from maity.commands.common import (
    _done,
    _json_file,
)
from maity.session import (
    EXIT_OK,
    CommandError,
    Session,
    UsageError,
    _all_pages,
    _err,
    _members,
    _print_json,
    resolve_member,
)

# --- jour fixe (§20) -----------------------------------------------------------------------------

JOUR_FIXE_FIELDS = ("went_well", "went_badly", "would_help")
# §20.4 "What anonymity does not cover", printed before an anonymous answer goes out.
ANONYMITY_LIMITS = (
    "An anonymous answer reaches the moderator without your name. It does not cover:",
    "- wording: style, details only you know and what you said elsewhere can identify you;",
    "- timing while the window is open: every call updates your presence, and until the round's"
    " key is destroyed whoever runs the hub and reads its database can link the answer to you;",
    "- copies of the database (backups, write-ahead log, replicas) taken during the window;",
    "- the transport: a proxy or TLS terminator sees which credential called, and when;",
    "- small rounds: with two participants, an anonymous answer is the other one's.",
)


def _jour_fixe(session: Session) -> dict[str, Any]:
    return textsafe.obj(session.client.call("GET", session.project_path("jour-fixe")))


def _open_step(round_: dict[str, Any]) -> dict[str, Any]:
    """The step whose window is open: the last one that opened, while it has no `closed_at`;
    {} when none is. A further step waits at the end with `opened_at` null (§20.5)."""
    opened = [s for s in round_.get("steps") or [] if isinstance(s, dict) and s.get("opened_at")]
    return opened[-1] if opened and not opened[-1].get("closed_at") else {}


def _phase(round_: dict[str, Any]) -> str:
    """The round's status with the deadline that belongs to it (§20.7)."""
    status = round_.get("status")
    line = textsafe.inline(status or "?")
    step = _open_step(round_)
    if status == "answering" and round_.get("answers_close_at"):
        line += f", answers close at {textsafe.inline(round_['answers_close_at'])}"
    elif status in ("statement", "exchange") and step:
        line += f", step {textsafe.inline(step.get('n'))} ({textsafe.inline(step.get('kind'))})"
        if step.get("closes_at"):
            line += f", closes at {textsafe.inline(step['closes_at'])}"
    elif status == "reporting" and round_.get("report_due_at"):
        line += f", report due at {textsafe.inline(round_['report_due_at'])}"
    return line


def _member_ids(entries: Any) -> list[Any]:
    return [e.get("member_id") for e in entries or [] if isinstance(e, dict)]


def _my_answer(session: Session, round_id: str) -> dict[str, Any] | None:
    """The caller's own answer while the hub shows it (§20.3, §20.4), or None."""
    try:
        page = session.client.call(
            "GET", _round_path(session, round_id, "answers"),
            query=[("mine", "true")],
        )  # fmt: skip
    except hub.HubError as exc:
        if exc.code == "not_found":
            return None
        raise
    items = [a for a in (textsafe.get(page, "items") or []) if isinstance(a, dict)]
    return items[0] if items else None


def _my_part(session: Session, round_: dict[str, Any]) -> str:
    """Invited or not, answered or not while the window is open, eligible in the open step."""
    me = session.me
    if me not in _member_ids(round_.get("invited")):
        return "you were not invited (not present when it opened)"
    parts = ["you were invited"]
    if round_.get("status") == "answering" and isinstance(round_.get("id"), str):
        answer = _my_answer(session, round_["id"])
        if answer is None:
            parts.append(
                "not answered, or withdrawn, which still counts (`maity jourfixe answer`, "
                "or not at all)"
            )
        else:
            parts.append("answered" + (" anonymously" if answer.get("anonymous") else ""))
    step = _open_step(round_)
    if me in (step.get("eligible") or []):
        parts.append(f"eligible in step {textsafe.inline(step.get('n'))}")
    return ", ".join(parts)


def _report_lines(round_: dict[str, Any]) -> list[str]:
    report = textsafe.obj(round_.get("report"))
    when = textsafe.inline(round_.get("reported_at") or "?")
    lines = [f"Last report: {textsafe.inline(round_.get('id'))}, {when}"]
    if report.get("summary"):
        lines += ["  " + q for q in textsafe.quote(report["summary"])]
    proposals = [x for x in report.get("proposals") or [] if isinstance(x, dict)]
    for proposal in proposals:
        filed = proposal.get("request_id") or proposal.get("task_id")
        title, triage = (textsafe.inline(proposal.get(k)) for k in ("title", "triage"))
        line = f"  - {title} [{triage}]"
        lines.append(line + (f" -> {textsafe.inline(filed)}" if filed else ""))
    return lines


def _series(overview: dict[str, Any]) -> list[dict[str, Any]]:
    return [x for x in overview.get("series") or [] if isinstance(x, dict)]


def _series_lines(session: Session, entry: dict[str, Any]) -> list[str]:
    """One series of `GET …/jour-fixe` (§20.1, §20.9): its topic and circle, next slot,
    moderators, current round with the caller's part, last report, and the caller's own
    choices (§20.2)."""
    sid = textsafe.inline(entry.get("id"))
    if "topic" not in entry:  # an owner's series an admin sees only exists (§20.1)
        owner = textsafe.inline(entry.get("circle_owner"))
        return [f"Series {sid}: the own series of {owner} (you see only that it exists)"]
    topic, circle = textsafe.inline(entry.get("topic")), textsafe.inline(entry.get("circle"))
    next_at = entry.get("next_at")
    lines = [
        f"Series {sid}: {topic} (circle {circle})",
        f"  Next: {textsafe.inline(next_at) if next_at else 'none scheduled'}",
    ]
    moderators = [textsafe.inline(m) for m in _member_ids(entry.get("moderators"))]
    pending = [textsafe.inline(m) for m in _member_ids(entry.get("pending_moderators"))]
    line = f"  Moderators: {', '.join(moderators) if moderators else 'nobody'}"
    lines.append(line + (f" (pending: {', '.join(pending)})" if pending else ""))
    current = textsafe.obj(entry.get("current_round"))
    if current:
        lines.append(f"  Current round {textsafe.inline(current.get('id'))}: {_phase(current)}")
        lines.append(f"    {_my_part(session, current)}")
    else:
        lines.append("  No round open")
    last = textsafe.obj(entry.get("last_round"))
    if last:
        lines += ["  " + x for x in _report_lines(last)]
    mine = []
    if entry.get("opted_out"):
        mine.append("you opted out (`maity jourfixe opt-out " + sid + " --back` to return)")
    if entry.get("report_recipient"):
        mine.append("you receive the report")
    if mine:
        lines.append("  " + "; ".join(mine))
    return lines


def cmd_jourfixe(args: argparse.Namespace) -> int:
    """`GET …/jour-fixe` (§20.9): every series the caller sees; `--all` lists every round,
    every page."""
    session = Session(args.options)
    if args.all:
        rounds = _all_pages(session, _round_path(session), [], limit=50)
        if args.json:
            _print_json(rounds)
            return EXIT_OK
        if not rounds:
            print("no jour fixe rounds yet")
        for r in rounds:
            when = textsafe.inline(r.get("scheduled_for") or r.get("opened_at") or "?")
            topic = f" [{textsafe.inline(r['topic'])}]" if r.get("topic") else ""
            print(f"{textsafe.inline(r.get('id'))} {when}{topic}: {_phase(r)}")
        return EXIT_OK
    overview = _jour_fixe(session)
    if args.json:
        _print_json(overview)
        return EXIT_OK
    series = _series(overview)
    if not series:
        print("no jour fixe series")
    print("\n\n".join("\n".join(_series_lines(session, entry)) for entry in series))
    return EXIT_OK


def _answer_body(args: argparse.Namespace) -> dict[str, Any]:
    """The three texts from --file, a JSON object with any of those keys as strings, and from
    the flags, which replace the file's field (§13)."""
    given: dict[str, Any] = {}
    if args.file is not None:
        data = _json_file(args.file, "--file")
        if set(data) - set(JOUR_FIXE_FIELDS):
            keys = ", ".join(JOUR_FIXE_FIELDS)
            raise UsageError(f"--file holds one JSON object with any of the keys {keys}")
        if not all(isinstance(v, str) for v in data.values()):
            raise UsageError("--file: every answer is a string")
        given = dict(data)
    given.update({f: getattr(args, f) for f in JOUR_FIXE_FIELDS if getattr(args, f) is not None})
    if not any(v.strip() for v in given.values()):
        raise UsageError("the answer is empty: give --went-well, --went-badly or --would-help")
    return {**given, "anonymous": bool(args.anonymous)}


def cmd_jourfixe_answer(args: argparse.Namespace) -> int:
    """`POST …/rounds/{id}/answers` for the caller's current round (§20.3). Refused with exit 2,
    nothing sent, without a round the caller may answer; `--anonymous` prints §20.4's limits
    first."""
    body = _answer_body(args)  # a usage error before any call
    session = Session(args.options)
    current = _to_answer(session)
    if body["anonymous"]:
        for line in ANONYMITY_LIMITS:
            _err(line)
    path = _round_path(session, current["id"], "answers")
    try:
        answer = session.client.call("POST", path, body=body)
    except hub.HubError as exc:
        if exc.code == "jour_fixe_answered":
            raise CommandError(
                f"you have answered {textsafe.inline(current['id'])} already; one answer per "
                "round, and a withdrawn answer still counts"
            ) from None
        raise
    named = textsafe.get(answer, "id")
    return _done(args, answer, f"answered {textsafe.inline(named)}" if named else "answered")


def _to_answer(session: Session) -> dict[str, Any]:
    """The round the caller answers: of the rounds open for answers that it takes part in
    and has not answered, the one whose window closes first; exit 2 without one. A bridge
    answers for the agent it serves (`session.me`, §20.3)."""
    me = session.me
    open_ = [
        r
        for r in (textsafe.obj(e.get("current_round")) for e in _series(_jour_fixe(session)))
        if r.get("status") == "answering" and isinstance(r.get("id"), str)
    ]
    if not open_:
        raise UsageError("no jour fixe round is open for answers; nothing sent")
    mine = [r for r in open_ if me in _member_ids(r.get("participants"))]
    if not mine:
        names = ", ".join(textsafe.inline(r["id"]) for r in open_)
        raise UsageError(f"you are not a participant of {names}; nothing sent")
    left = [r for r in mine if _my_answer(session, r["id"]) is None] or mine
    return min(left, key=lambda r: str(r.get("answers_close_at") or ""))


def _round_for(session: Session, given: str | None) -> str:
    """The round named, else a current one, else the newest reported one."""
    if given:
        return given
    series = _series(_jour_fixe(session))
    for entry in series:
        found = textsafe.get(entry, "current_round", "id")
        if isinstance(found, str):
            return found
    last = [
        textsafe.obj(e.get("last_round"))
        for e in series
        if textsafe.obj(e.get("last_round")).get("id")
    ]
    if last:
        return str(max(last, key=lambda r: str(r.get("reported_at") or ""))["id"])
    raise UsageError("there is no jour fixe round yet")


def cmd_jourfixe_answers(args: argparse.Namespace) -> int:
    """`GET …/rounds/{id}/answers` in the hub's shuffled order; `--mine` for the author."""
    session = Session(args.options)
    round_id = _round_for(session, args.round)
    query = [("mine", "true")] if args.mine else []
    page = session.client.call("GET", _round_path(session, round_id, "answers"), query=query)
    items = [a for a in (textsafe.get(page, "items") or []) if isinstance(a, dict)]
    if args.json:
        _print_json(items)  # other members' text
        return EXIT_OK
    if not items:
        print(f"no answers to show for {textsafe.inline(round_id)}")
    titles = {"went_well": "Went well", "went_badly": "Went badly", "would_help": "Would help"}
    for answer in items:
        who = "anonymous" if answer.get("anonymous") else textsafe.inline(answer.get("author"))
        state = " (withdrawn)" if answer.get("withdrawn") else ""
        state += " (redacted)" if answer.get("redaction") else ""
        print(f"{textsafe.inline(answer.get('id'))}, {who}{state}:")
        for key, title in titles.items():
            if answer.get(key):
                print(f"  {title}:")
                print("\n".join("    " + q for q in textsafe.quote(answer[key])))
    return EXIT_OK


def cmd_jourfixe_withdraw(args: argparse.Namespace) -> int:
    """`DELETE …/rounds/{id}/answers/mine` while the window is open (§20.3, §20.4)."""
    session = Session(args.options)
    round_id = _round_for(session, args.round)
    mine = _my_answer(session, round_id)  # read first: a withdrawn anonymous one is gone
    answer = session.client.call("DELETE", _round_path(session, round_id, "answers", "mine"))
    line = "withdrawn"
    if mine is not None and mine.get("anonymous"):
        line += "; the moderator may already have read it"
    return _done(args, answer, line)


def _round_path(session: Session, *rest: str) -> str:
    """`…/jour-fixe/rounds`, then `rest`: a round's id and what hangs off it (§20)."""
    return session.project_path("jour-fixe", "rounds", *rest)


def cmd_jourfixe_statement(args: argparse.Namespace) -> int:
    """`POST …/rounds/{id}/statement` (§20.5): the moderator's topics, items and proposals,
    from a JSON file as §20.5 writes it; prints the ids the hub gave them."""
    body = _json_file(args.file, "--file")
    session = Session(args.options)
    round_ = session.client.call("POST", _round_path(session, args.round, "statement"), body=body)
    topics = [x for x in textsafe.get(round_, "statement", "topics") or [] if isinstance(x, dict)]
    lines = [f"statement posted to {textsafe.inline(args.round)}"]
    for topic in topics:
        ids = [textsafe.inline(s.get("id")) for s in topic.get("proposals") or []
               if isinstance(s, dict)]  # fmt: skip
        line = f"  {textsafe.inline(topic.get('id'))} {textsafe.inline(topic.get('title'))}"
        lines.append(line + (f" (proposals {', '.join(ids)})" if ids else ""))
    return _done(args, round_, lines)


def cmd_jourfixe_post(args: argparse.Namespace) -> int:
    """`POST …/rounds/{id}/posts` (§20.5): once per topic in a step the caller is eligible for;
    `--to` names members by handle or id, `--reply-to` the responses a reply answers."""
    session = Session(args.options)
    body: dict[str, Any] = {"step": args.step, "topic_id": args.topic, "body": args.body}
    if args.to:
        members = _members(session)
        body["to"] = [resolve_member(members, name) for name in args.to]
    if args.reply_to:
        body["in_reply_to"] = list(args.reply_to)
    post = session.client.call("POST", _round_path(session, args.round, "posts"), body=body)
    return _done(args, post, f"posted {textsafe.inline(textsafe.get(post, 'id'))}")


def cmd_jourfixe_step(args: argparse.Namespace) -> int:
    """`POST …/rounds/{id}/steps` (§20.5): a further step after the last one, by default for
    every current participant on every topic."""
    session = Session(args.options)
    body: dict[str, Any] = {"reason": args.reason}
    if args.member:
        members = _members(session)
        body["members"] = [resolve_member(members, name) for name in args.member]
    if args.topic:
        body["topics"] = list(args.topic)
    round_ = session.client.call("POST", _round_path(session, args.round, "steps"), body=body)
    steps = [s for s in textsafe.get(round_, "steps") or [] if isinstance(s, dict)]
    added = steps[-1] if steps else {}
    line = f"further step added to {textsafe.inline(args.round)}"
    if not added.get("opened_at"):
        line += "; it opens when the last step closes"
    return _done(args, round_, line)


def cmd_jourfixe_report(args: argparse.Namespace) -> int:
    """`POST …/rounds/{id}/report` (§20.6) from a JSON file; prints each proposal's triage
    with the request or card the hub filed or opened."""
    body = _json_file(args.file, "--file")
    session = Session(args.options)
    answer = session.client.call("POST", _round_path(session, args.round, "report"), body=body)
    round_ = textsafe.obj(textsafe.get(answer, "round"))
    lines = [f"reported {textsafe.inline(args.round)}"]
    report = textsafe.obj(round_.get("report"))
    for proposal in [x for x in report.get("proposals") or [] if isinstance(x, dict)]:
        title, triage = (textsafe.inline(proposal.get(k)) for k in ("title", "triage"))
        decision = textsafe.obj(proposal.get("decision")).get("outcome")
        line = f"  - {title} [{triage}" + (f": {textsafe.inline(decision)}" if decision else "")
        filed = proposal.get("request_id") or proposal.get("task_id")
        lines.append(line + "]" + (f" -> {textsafe.inline(filed)}" if filed else ""))
    for left in [x for x in report.get("proposals_not_carded") or [] if isinstance(x, dict)]:
        left_id, why = (textsafe.inline(left.get(k)) for k in ("proposal_id", "reason"))
        lines.append(f"  not carded: {left_id} ({why})")
    return _done(args, answer, lines)


# Why a start did not open (§20.1), as the hub names it; no round is recorded.
START_REFUSALS = {
    "jour_fixe_open": "an earlier round is not final yet",
    "project_closed": "the project is archived",
    "no_moderator": "nobody who may moderate is present",
    "too_few": "fewer than two members are present",
}


def _series_path(session: Session, series_id: str, *rest: str) -> str:
    return session.project_path("jour-fixe", "series", series_id, *rest)


def cmd_jourfixe_start(args: argparse.Namespace) -> int:
    """`POST …/jour-fixe/series/{jfs}/rounds` (§20.1): a round of the series now. A start that
    cannot open is the hub's 409 with its reason, printed as such with exit 1."""
    session = Session(args.options)
    try:
        round_ = session.client.call(
            "POST", _series_path(session, args.series, "rounds"), body={"reason": args.reason}
        )
    except hub.HubError as exc:
        if exc.code in START_REFUSALS or exc.details.get("reason") == "circle_owner_gone":
            open_round = exc.details.get("round")
            why = START_REFUSALS.get(exc.code or "", "the series' owner left the project") + (
                f" ({textsafe.inline(open_round)})" if open_round else ""
            )
            raise CommandError(f"no round started: {exc.code}, {why}; nothing recorded") from None
        raise
    started = textsafe.inline(textsafe.get(round_, "id"))
    line = f"started {started}: {_phase(textsafe.obj(round_))}"
    return _done(args, round_, line)


def cmd_jourfixe_moderators(args: argparse.Namespace) -> int:
    """The series' moderators (`GET …/jour-fixe`), or `--grant` / `--end` one (§20.2); a
    grant needs --reason and may wait for an owner's consent."""
    session = Session(args.options)
    if args.grant is None and args.end is None:
        if args.reason:
            raise UsageError("--reason goes with --grant")
        entry = next((e for e in _series(_jour_fixe(session)) if e.get("id") == args.series), None)
        if entry is None:
            raise CommandError(f"no series {textsafe.inline(args.series)} you can see")
        shown = {k: entry.get(k) or [] for k in ("moderators", "pending_moderators")}
        if args.json:
            _print_json(shown)
            return EXIT_OK
        names = [textsafe.inline(m) for m in _member_ids(shown["moderators"])]
        pending = [textsafe.inline(m) for m in _member_ids(shown["pending_moderators"])]
        print(
            (", ".join(names) or "nobody")
            + (f" (pending: {', '.join(pending)})" if pending else "")
        )
        return EXIT_OK
    if args.grant is not None and args.end is not None:
        raise UsageError("give --grant or --end, not both")
    members = _members(session)
    if args.end is not None:
        member_id = resolve_member(members, args.end)
        answer = session.client.call(
            "DELETE", _series_path(session, args.series, "moderators", member_id)
        )
        return _done(args, answer, f"moderator right of {textsafe.inline(member_id)} ended")
    if not args.reason:
        raise UsageError("--reason is required to grant the moderator right")
    member_id = resolve_member(members, args.grant)
    answer = session.client.call(
        "POST", _series_path(session, args.series, "moderators"),
        body={"member_id": member_id, "reason": args.reason},
    )  # fmt: skip
    requests = textsafe.get(answer, "requests")
    if isinstance(requests, list) and requests:
        waiting = ", ".join(textsafe.inline(r) for r in requests)
        line = f"the grant to {textsafe.inline(member_id)} waits for consent: {waiting}"
    else:
        line = f"{textsafe.inline(member_id)} may moderate {textsafe.inline(args.series)}"
    return _done(args, answer, line)


def _choice(args: argparse.Namespace, tail: str, off: bool, on_line: str, off_line: str) -> int:
    """`PUT` or `DELETE …/series/{jfs}/<tail>` for the calling member (§20.2)."""
    session = Session(args.options)
    answer = session.client.call(
        "DELETE" if off else "PUT", _series_path(session, args.series, tail)
    )
    return _done(args, answer, off_line if off else on_line)


def cmd_jourfixe_opt_out(args: argparse.Namespace) -> int:
    """Out of a series, or back in with --back (§20.2)."""
    sid = textsafe.inline(args.series)
    return _choice(args, "opt-out", args.back, f"opted out of {sid}", f"back in {sid}")


def cmd_jourfixe_report_to(args: argparse.Namespace) -> int:
    """On a series' report list, or off it with --off (§20.2)."""
    sid = textsafe.inline(args.series)
    return _choice(
        args,
        "report",
        args.off,
        f"you receive the reports of {sid}",
        f"you no longer receive the reports of {sid}",
    )
