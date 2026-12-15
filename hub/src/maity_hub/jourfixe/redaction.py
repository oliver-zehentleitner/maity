"""Redaction in a round (docs/api.md §20.8): one rule for every copy.

Redacting a text tombstones it everywhere the hub derived it from that text, in the same
transaction. The statement and the posts are messages and are redacted through them
(`exchange.redact_copy`); an answer, the report's summary, a finding and a report
proposal through `POST …/rounds/{id}/redact`. A report proposal's text travels further:
into its decision request and that request's events, into the card an adoption opened
and the events that carry its title, and into `jour_fixe_reported`. A text a person
rephrased by hand is not a derived copy; it is a target of its own.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from sqlalchemy import Connection, Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.board import history
from maity_hub.chunks import chunks
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.events import Actor, emit, lock_project, transaction
from maity_hub.jourfixe import answers, circle
from maity_hub.jourfixe.answers import refused
from maity_hub.views import member_id
from maity_hub.worker_runs import Stopping

log = logging.getLogger(__name__)

REDACTED_TITLE = "[redacted jour fixe proposal]"
REDACTED_TEXT = "[redacted]"


def mark(reason: str, by: str) -> dict[str, Any]:
    """A round copy's `redaction`."""
    return {"at": clock.rfc3339(clock.now()), "by": by, "reason": reason}


def _reload(conn: Connection, round_id: str) -> Any:
    return conn.execute(select(t.jour_fixe_round).where(t.jour_fixe_round.c.id == round_id)).one()


# --- events -----------------------------------------------------------------------------------


def _tombstone_event(conn: Connection, seq: int, redaction: dict[str, Any], actor: Any) -> None:
    """Replace one event's payload with §8.5's tombstone and announce it to the event's
    own audience; an event already redacted is left as it is."""
    row = conn.execute(select(t.event).where(t.event.c.seq == seq)).first()
    if row is None or row.redacted:
        return
    tombstone = {"redacted": True, **redaction}
    won = conn.execute(
        update(t.event)
        .where(t.event.c.seq == seq, t.event.c.redacted.is_(False))
        .values(payload=tombstone, redacted=True)
    ).rowcount
    if won == 1:
        emit(
            conn,
            row.project_id,
            "event_redacted",
            list(row.audience or []),
            {"seq": seq, "reason": redaction["reason"]},
            actor=actor,
            subject=("event", str(seq)),
            conversation_id=row.conversation_id,
        )


def _events_of(conn: Connection, subject: tuple[str, str], kinds: tuple[str, ...]) -> list[Any]:
    return list(
        conn.execute(
            select(t.event).where(
                t.event.c.subject_type == subject[0],
                t.event.c.subject_id == subject[1],
                t.event.c.kind.in_(kinds),
            )
        )
    )


# --- a report proposal and everything copied from it -------------------------------------------


def _card_of(conn: Connection, round_id: str, proposal_id: str) -> Any:
    """The card an adoption of the proposal opened, by its `jour_fixe` mark."""
    rows = conn.execute(select(t.card).where(t.card.c.jour_fixe.isnot(None))).all()
    return next(
        (
            r
            for r in rows
            if r.jour_fixe.get("round_id") == round_id
            and r.jour_fixe.get("proposal_id") == proposal_id
        ),
        None,
    )


def _redact_request(
    conn: Connection, project_id: str, request_id: str, redaction: dict[str, Any], actor: Any
) -> None:
    """The decision request: title the placeholder, summary gone; every event about it
    tombstoned, whatever its kind. Created, forwarded, claimed, answered and withdrawn each
    carry the request as `GET` shows it, title and summary (the proposal's reason) included,
    so the events are chosen by their subject, not from a list of kinds. The one exception
    is the ticker's `decision` item: its text names the request id and nothing of the
    request, whose title is added per reader from the request as it is now (§17.2, §17.5)."""
    conn.execute(
        update(t.request)
        .where(t.request.c.id == request_id)
        .values(title=REDACTED_TITLE, summary=None)
    )
    seqs = (
        conn.execute(
            select(t.event.c.seq)
            .where(
                # Every event of a request is written to the request's project: with it first,
                # the read walks `ix_event_subject`, not the whole log.
                t.event.c.project_id == project_id,
                t.event.c.subject_type == "request",
                t.event.c.subject_id == request_id,
                t.event.c.kind != "ticker",
                t.event.c.redacted.is_(False),
            )
            .order_by(t.event.c.seq)
        )
        .scalars()
        .all()
    )
    for seq in seqs:
        _tombstone_event(conn, seq, redaction, actor)


# --- a redaction whose request events were not all replaced ------------------------------------
#
# A proposal redacted by a hub before revision 20261205184453 has its request's created and
# answered events replaced and the request's other events as written. The revision completes
# those it finds; `complete_request` is the same step for the running hub: for a proposal whose
# redaction is repeated, and for the hourly pass (`jourfixe.worker`).


def _written_after(payload: Any, seq: int, line: int | None) -> bool:
    """Whether a request event was written after its proposal's redaction, which leaves it as
    it is. An event that shows the request (it has a `title`) is judged by what it shows: the
    placeholder title and no summary. Any other (a personal request's, which shows only its
    id and status, §7) by its place in the log: after `line`, the `seq` of the notice of the
    request's created tombstone. Without that notice the place is unknown, and the event is
    taken as written after."""
    if isinstance(payload, dict) and "title" in payload:
        return payload["title"] == REDACTED_TITLE and payload.get("summary") is None
    return line is None or seq > line


def _redaction_line(conn: Connection, project_id: str, request_id: str) -> int | None:
    """The `seq` of the `event_redacted` written for the request's created tombstone: what
    the request's events were written before or after. None while the created event is not a
    tombstone or has no such notice."""
    e = t.event.c
    created = conn.execute(
        select(e.seq, e.redacted)
        .where(
            e.project_id == project_id,
            e.subject_type == "request",
            e.subject_id == request_id,
            e.kind == "request_created",
        )
        .order_by(e.seq)
        .limit(1)
    ).first()
    if created is None or not created.redacted:
        return None
    line: int | None = conn.execute(
        select(e.seq)
        .where(
            e.project_id == project_id,
            e.subject_type == "event",
            e.subject_id == str(created.seq),
            e.kind == "event_redacted",
        )
        .order_by(e.seq)
        .limit(1)
    ).scalar()
    return line


def _redactor(conn: Connection, project_id: str, by: Any) -> Actor | None:
    """The proposal's redactor as the actor of a notice written for its redaction later: its
    newest membership in the project, with no session or credential, since no call of its
    writes the notice; None when it has none."""
    if not isinstance(by, str):
        return None
    m = t.membership.c
    found = conn.execute(
        select(m.id)
        .where(m.project_id == project_id, (m.human_id == by) | (m.agent_id == by))
        .order_by(m.id.desc())
        .limit(1)
    ).scalar()
    return Actor(membership_id=found) if found is not None else None


def complete_request(
    conn: Connection, project_id: str, request_id: str, redaction: dict[str, Any]
) -> int:
    """Replace, with the tombstone of the proposal's stored `redaction`, every event of its
    decision request that was written before the redaction and is not replaced yet, each
    announced as a redaction announces it (`_tombstone_event`); returns how many. The ticker's
    `decision` item and an event written after the redaction (`_written_after`) stay as they
    are, so a request that is complete costs one read and writes nothing."""
    e = t.event.c
    rows = conn.execute(
        select(e.seq, e.payload)
        .where(
            e.project_id == project_id,
            e.subject_type == "request",
            e.subject_id == request_id,
            e.kind != "ticker",
            e.redacted.is_(False),
        )
        .order_by(e.seq)
    ).all()
    if not rows:
        return 0
    placed = any(not (isinstance(r.payload, dict) and "title" in r.payload) for r in rows)
    line = _redaction_line(conn, project_id, request_id) if placed else None
    earlier = [r.seq for r in rows if not _written_after(r.payload, r.seq, line)]
    if not earlier:
        return 0
    actor = _redactor(conn, project_id, redaction.get("by"))
    for seq in earlier:
        _tombstone_event(conn, seq, redaction, actor)
    return len(earlier)


def redacted_requests(conn: Connection) -> dict[str, dict[str, dict[str, Any]]]:
    """project id → request id → the stored `redaction` of the report proposal that filed
    the request, for every redacted proposal with a request: one read of the reports."""
    found: dict[str, dict[str, dict[str, Any]]] = {}
    r = t.jour_fixe_round.c
    for project_id, report in conn.execute(
        select(r.project_id, r.report).where(r.report.isnot(None))
    ):
        for proposal in (report or {}).get("proposals") or []:
            mark, request_id = proposal.get("redaction"), proposal.get("request_id")
            if isinstance(mark, dict) and isinstance(request_id, str):
                found.setdefault(project_id, {})[request_id] = mark
    return found


def _open_requests(conn: Connection, project_id: str, request_ids: list[str]) -> list[str]:
    """Those of `request_ids` with an event that is not replaced, read by index in chunks."""
    e = t.event.c
    found: set[str] = set()
    for chunk in chunks(request_ids):
        found |= set(
            conn.execute(
                select(e.subject_id)
                .where(
                    e.project_id == project_id,
                    e.subject_type == "request",
                    e.subject_id.in_(chunk),
                    e.kind != "ticker",
                    e.redacted.is_(False),
                )
                .distinct()
            ).scalars()
        )
    return sorted(found)


def complete_all(engine: Engine, stop: Stopping | None = None) -> int:
    """The pass over every redacted proposal with a request (`jourfixe.worker`, hourly):
    `complete_request` for each request that still has an event not replaced, one
    transaction per project under its lock, the projects in the order of their ids. One
    project's failure does not stop the others, and what it wrote is undone with its
    transaction. Returns how many events it replaced in the projects that committed.

    `stop` is the worker's claim of the pass (`worker_runs.Claim`), asked before each
    project: asking renews its lease, so a long pass keeps the claim, and a pass whose claim
    another hub has, or whose worker is stopping, ends there; the next pass does the rest."""
    with engine.connect() as conn:
        found = redacted_requests(conn)
    written = 0
    for project_id in sorted(found):
        if stop is not None and stop.is_set():
            break
        try:
            with transaction(engine) as conn:
                lock_project(conn, project_id)
                marks = found[project_id]
                here = 0
                for request_id in _open_requests(conn, project_id, sorted(marks)):
                    here += complete_request(conn, project_id, request_id, marks[request_id])
            written += here  # committed
        except Exception:
            log.exception("completing the redactions of %s failed", project_id)
    return written


def _redact_card(
    conn: Connection,
    card: Any,
    texts: tuple[str, str | None, str, str],
    redaction: dict[str, Any],
    actor: Any,
) -> None:
    """While the card still carries the hub's text: its title the placeholder and the
    reason in its body `[redacted]`, as the hub's own edit (an event, no history entry);
    every history entry holding them
    redacted as §6.15 redacts one, and `task.title` in the card's mention and note events
    written under that title, each rewritten event announced.

    `texts` is (title, reason, the body the hub wrote, that body with the placeholder):
    a title or body that is no longer exactly the hub's was edited by a person since."""
    title, reason, hub_body, placeholder_body = texts
    changes: dict[str, Any] = {}
    # A field changes only where its new value differs from the stored one: a proposal may
    # carry the placeholder as its own title already (an adoption copies it as it is).
    if card.title == title and card.title != REDACTED_TITLE:
        changes["title"] = REDACTED_TITLE
    if reason and card.body == hub_body and card.body != placeholder_body:
        changes["body"] = placeholder_body
    # Nothing to change: no write and no `task_updated`; the history below is redacted all the
    # same.
    if changes:
        # The project's state under its lock, taken before the card's row as every card write
        # takes it; a no-op where the caller holds it already: the round's `redact`, a chat's
        # own redaction (`routes.events._redact_in_group`) and moderation's removal of a
        # message (`moderation._remove`).
        state = lock_project(conn, card.project_id).state
        conn.execute(
            update(t.card).where(t.card.c.id == card.id).values(**changes, updated_at=clock.now())
        )
        from maity_hub.card_events import emit_task_updated

        # The hub's own edit: an event only, no history entry (§6.15). As every `task_updated`
        # (§8.2): the new values of the changed fields but `body`, `history`, `project_state`.
        emit_task_updated(
            conn,
            card.project_id,
            card,
            {
                **({"title": changes["title"]} if "title" in changes else {}),
                "id": card.id,
                "fields": sorted(changes),
                "history": [],
                "project_state": state,
            },
            actor=None,
        )
    tombstone = {"redacted": True, **redaction}
    entries = conn.execute(
        select(t.card_history).where(
            t.card_history.c.card_id == card.id,
            t.card_history.c.field.in_(("created", "title", "body")),
            t.card_history.c.redacted.is_(False),
        )
    ).all()
    rewritten: set[int] = set()  # one write's event holds several entries: one notice
    for entry in entries:
        held = list(_strings((entry.before, entry.after)))
        holds = any(title in text or (reason and reason in text) for text in held)
        if holds and history.redact(conn, entry, tombstone) and entry.event_seq is not None:
            rewritten.add(entry.event_seq)
    for seq in sorted(rewritten):
        _announce(conn, seq, redaction, actor)
    for event in _events_of(conn, ("task", card.id), ("mentioned", "note_added", "note_edited")):
        task = (event.payload or {}).get("task") or {}
        if not event.redacted and task.get("title") == title:
            payload = {**event.payload, "task": {**task, "title": tombstone}}
            conn.execute(update(t.event).where(t.event.c.seq == event.seq).values(payload=payload))
            _announce(conn, event.seq, redaction, actor)


def _announce(conn: Connection, seq: int, redaction: dict[str, Any], actor: Any) -> None:
    """`event_redacted` for an event whose values a redaction rewrote, to the event's own
    audience (§8.5, §20.8)."""
    row = conn.execute(select(t.event).where(t.event.c.seq == seq)).one()
    emit(
        conn,
        row.project_id,
        "event_redacted",
        list(row.audience or []),
        {"seq": seq, "reason": redaction["reason"]},
        actor=actor,
        subject=("event", str(seq)),
        conversation_id=row.conversation_id,
    )


def _strings(value: Any) -> Iterator[str]:
    """Every string a stored value holds, however deep, as it is stored."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def redact_proposal(
    conn: Connection, round_row: Any, proposal_id: str, redaction: dict[str, Any], actor: Any
) -> bool:
    """A report proposal and every copy of it; False when it was redacted already. A
    proposal redacted already keeps its stored redaction, and its request's events are
    completed with it (`complete_request`)."""
    report = round_row.report
    proposal = next((p for p in report["proposals"] if p["id"] == proposal_id), None)
    if proposal is None:
        return False
    if proposal["redaction"] is not None:
        if proposal.get("request_id"):
            complete_request(
                conn, round_row.project_id, proposal["request_id"], proposal["redaction"]
            )
        return False
    title, reason = proposal["title"], proposal.get("reason")
    report = {
        **report,
        "proposals": [
            (
                {**p, "title": None, "reason": None, "redaction": redaction}
                if p["id"] == proposal_id
                else p
            )
            for p in report["proposals"]
        ],
    }
    conn.execute(
        update(t.jour_fixe_round)
        .where(t.jour_fixe_round.c.id == round_row.id)
        .values(report=report)
    )
    if proposal.get("request_id"):
        _redact_request(conn, round_row.project_id, proposal["request_id"], redaction, actor)
    card = _card_of(conn, round_row.id, proposal_id)
    if card is not None:
        from maity_hub.jourfixe.triage import card_body

        texts = (
            title,
            reason,
            card_body(round_row, proposal),
            card_body(round_row, {"reason": REDACTED_TEXT}),
        )
        _redact_card(conn, card, texts, redaction, actor)
    for event in _events_of(conn, ("jour_fixe", round_row.id), ("jour_fixe_reported",)):
        _tombstone_event(conn, event.seq, redaction, actor)
    return True


# --- the statement's derived copies (§20.8) -----------------------------------------------------


def statement_redacted(
    conn: Connection,
    round_id: str,
    topic_ids: list[str],
    proposal_ids: list[str],
    redaction: dict[str, Any],
    actor: Any,
) -> None:
    """After the statement's message was redacted: the hub-built findings derived from its
    topics, and the report proposals drawn from its proposals, with all they reach."""
    round_row = _reload(conn, round_id)
    if round_row.report is None:
        return
    derived = {f"topic:{topic_id}" for topic_id in topic_ids}
    findings = [
        {**f, "text": None, "redaction": redaction} if f.get("derived_from") in derived else f
        for f in round_row.report["findings"]
    ]
    conn.execute(
        update(t.jour_fixe_round)
        .where(t.jour_fixe_round.c.id == round_id)
        .values(report={**round_row.report, "findings": findings})
    )
    for proposal in _reload(conn, round_id).report["proposals"]:
        if proposal.get("statement_proposal_id") in proposal_ids:
            redact_proposal(conn, _reload(conn, round_id), proposal["id"], redaction, actor)


# --- POST …/rounds/{id}/redact ------------------------------------------------------------------


def _answer_readers(conn: Connection, round_row: Any, row: Any) -> list[str]:
    """§20.3's readers by `member:`: the moderator while it holds the series' right (§20.2), the
    humans of the admin team (no proxy), or an owner's series' `circle_owner`, and a named
    answer's author; never the author of an anonymous one. The project admin-team selection
    follows `scopes.in_admin_team`: owner/admin trust, no proxy."""
    from maity_hub import access

    owner = circle.owner_of(round_row)
    readers = [f"member:{owner}"] if owner else access.admin_humans(conn, round_row.project_id)
    moderator = circle.moderator_now(conn, round_row)
    tokens = [*([f"member:{moderator}"] if moderator else []), *readers]
    if not row.anonymous and row.author is not None:
        author = conn.execute(select(t.membership).where(t.membership.c.id == row.author)).one()
        tokens.append(f"member:{member_id(author)}")
    return list(dict.fromkeys(tokens))


def _invited(round_row: Any, mine: Any) -> bool:
    return any(i["member_id"] == mine.principal_id for i in round_row.invited)


def _redact_answer(
    conn: Connection, round_row: Any, mine: Any, answer_id: str, reason: str, actor: Actor
) -> None:
    row = conn.execute(
        select(t.jour_fixe_answer).where(
            t.jour_fixe_answer.c.id == answer_id, t.jour_fixe_answer.c.round_id == round_row.id
        )
    ).first()
    own = row is not None and not row.anonymous and row.author == mine.id
    if row is None or not (answers.readers_see_all(conn, round_row, mine) or own):
        raise not_found()  # what the caller cannot read does not exist for it (§8.5)
    moderator = circle.moderates(conn, round_row, mine)
    human = mine.kind == "human"
    if row.anonymous:
        allowed = (
            moderator
            or (human and mine.may("events:admin"))
            or (answers.answer_reader(round_row, mine) and not answers.window_open(round_row))
        )
    else:
        allowed = moderator or (human and (own or mine.may("events:admin")))
    if not allowed:
        if not human:
            raise refused("humans_only", "an agent redacts only as the round's moderator")
        raise ApiError(
            403, "forbidden", "you may not redact this answer", {"scope": "events:admin"}
        )
    if row.redaction is not None:
        return
    redaction = mark(reason, mine.principal_id)
    won = conn.execute(
        update(t.jour_fixe_answer)
        .where(t.jour_fixe_answer.c.id == row.id, t.jour_fixe_answer.c.redaction.is_(None))
        .values(went_well=None, went_badly=None, would_help=None, redaction=redaction)
    ).rowcount
    if won == 1:
        emit(
            conn,
            round_row.project_id,
            "event_redacted",
            _answer_readers(conn, round_row, row),
            {"round_id": round_row.id, "target": f"answer:{row.id}", "reason": reason},
            actor=actor,
            subject=("jour_fixe", round_row.id),
        )


def redact(
    conn: Connection, round_row: Any, mine: Any, target: str, reason: str, actor: Actor
) -> None:
    lock_project(conn, round_row.project_id)
    round_row = _reload(conn, round_row.id)
    kind, _, ident = target.partition(":")
    if kind in ("statement", "post"):
        raise invalid(
            {"target": "redact_the_message"}, "redact the message of the statement or post"
        )
    if kind == "answer" and ident:
        _redact_answer(conn, round_row, mine, ident, reason, actor)
        return
    if kind not in ("summary", "finding", "proposal") or (kind == "summary") == bool(ident):
        raise invalid({"target": "unknown"})
    report = round_row.report
    if report is None:
        raise not_found()
    if mine.kind != "human":
        raise refused("humans_only", "an agent never redacts the report")
    if not (mine.may("events:admin") or _invited(round_row, mine)):
        raise ApiError(
            403, "forbidden", "you may not redact this report", {"scope": "events:admin"}
        )
    redaction = mark(reason, mine.principal_id)
    if kind == "proposal":
        if not any(p["id"] == ident for p in report["proposals"]):
            raise not_found()
        changed = redact_proposal(conn, round_row, ident, redaction, actor)
    elif kind == "finding":
        finding = next((f for f in report["findings"] if f["id"] == ident), None)
        if finding is None:
            raise not_found()
        changed = finding["redaction"] is None
        findings = [
            {**f, "text": None, "redaction": redaction} if f["id"] == ident else f
            for f in report["findings"]
        ]
        report = {**report, "findings": findings}
    else:
        changed = report.get("summary_redaction") is None
        report = {**report, "summary": None, "summary_redaction": redaction}
    if not changed:
        return  # redacted already: the round as it is
    if kind != "proposal":
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == round_row.id)
            .values(report=report)
        )
    emit(
        conn,
        round_row.project_id,
        "event_redacted",
        circle.audience(conn, round_row, ["all"]),
        {"round_id": round_row.id, "target": target, "reason": reason},
        actor=actor,
        subject=("jour_fixe", round_row.id),
    )
