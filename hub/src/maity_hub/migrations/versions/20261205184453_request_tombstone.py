"""The events of the decision request of a jour fixe proposal redacted before this revision
(docs/api.md §20.8, §8.5). No schema change.

Redacting a report proposal replaces every event whose subject is its decision request with
the tombstone. A proposal redacted before this revision has that for its `request_created`
and `request_answered` events; this revision brings the request's other events to the state
a redaction gives them now. For every proposal of a round's report that carries a
`redaction` and a `request_id`, each event of the round's project whose subject is that
request, that is no ticker item and is not redacted yet, gets the tombstone
`{"redacted": true, **redaction}`: `at`, `by` and `reason` are the proposal's stored
redaction, as its `request_created` tombstone has them, never this run's time. One
`event_redacted` per rewritten event goes to the event's own audience, with the event's
`conversation_id`, the payload `{seq, reason}` and the subject `("event", seq)`, as a
redaction writes it. That notice is a new row: its `at` is this run's time, never before the
project's last event, and its actor is the membership of the proposal's redactor in that
project where one is found, without a session or a credential, since no call wrote it. It
has no `wakes`, and nothing is announced to a held wait: it is read at each reader's next
read.

An event written after the redaction is left as it is, as a redaction leaves a later event.
An event that shows the request (its payload has a `title`) is judged by what it shows: the
placeholder title and no summary. Any other, a personal request's, which shows only its id
and status, is judged by its place in the log: after the `event_redacted` written for the
request's `request_created` tombstone. While the created event is no tombstone or has no
such notice, the place is unknown and the event stays as it is.

One pass: the reports are read once; the events are found through `ix_event_subject`, one
statement per 500 requests; two more reads for each request with an event that does not
show it; then one update and one insert per rewritten event, under the project's row lock,
in the order of the project ids. Running it again finds no such event
and writes nothing. The rules are inlined here, so a later change of the redaction does not
change what this revision wrote. The downgrade does nothing: a tombstone is not undone, and
the code before this revision reads these rows as it reads any tombstone.

Revision ID: 20261205184453_request_tombstone
Revises: 20261202130000_key_ids
Create Date: 2026-12-05
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql, postgresql

revision: str = "20261205184453_request_tombstone"
down_revision: str | None = "20261202130000_key_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql", "mariadb")
BIG_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
JSON_VALUE = sa.JSON(none_as_null=True).with_variant(
    postgresql.JSONB(none_as_null=True), "postgresql"
)
CHUNK = 500  # request ids per statement
REDACTED_TITLE = "[redacted jour fixe proposal]"  # jourfixe.redaction, at this revision

event = sa.table(
    "event",
    sa.column("seq", BIG_ID),
    sa.column("project_id", sa.String(40)),
    sa.column("kind", sa.String(32)),
    sa.column("at", TIMESTAMP),
    sa.column("actor_membership", sa.Integer()),
    sa.column("subject_type", sa.String(32)),
    sa.column("subject_id", sa.String(255)),
    sa.column("audience", JSON_VALUE),
    sa.column("conversation_id", sa.String(40)),
    sa.column("payload", JSON_VALUE),
    sa.column("redacted", sa.Boolean()),
)
rounds = sa.table(
    "jour_fixe_round",
    sa.column("id", sa.String(40)),
    sa.column("project_id", sa.String(40)),
    sa.column("report", JSON_VALUE),
)
project = sa.table("project", sa.column("id", sa.String(40)))
membership = sa.table(
    "membership",
    sa.column("id", sa.Integer()),
    sa.column("project_id", sa.String(40)),
    sa.column("human_id", sa.String(40)),
    sa.column("agent_id", sa.String(40)),
)


def upgrade() -> None:
    repair(op.get_bind())


def downgrade() -> None:
    pass


def _json(value: Any) -> Any:
    """A JSON column as read: decoded on every engine."""
    return json.loads(value) if isinstance(value, str) else value


def redacted_requests(bind: sa.Connection) -> dict[tuple[str, str], dict[str, Any]]:
    """(project id, request id) → the stored `redaction` of the report proposal that filed
    the request, for every redacted proposal with a request."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    reports = bind.execute(
        sa.select(rounds.c.project_id, rounds.c.report).where(rounds.c.report.isnot(None))
    )
    for project_id, report in reports:
        report = _json(report)
        proposals = report.get("proposals") if isinstance(report, dict) else None
        for proposal in proposals or []:
            if not isinstance(proposal, dict):
                continue
            redaction, request_id = proposal.get("redaction"), proposal.get("request_id")
            if isinstance(redaction, dict) and isinstance(request_id, str):
                found[(project_id, request_id)] = redaction
    return found


def _shows_request(payload: Any) -> bool:
    payload = _json(payload)
    return isinstance(payload, dict) and "title" in payload


def _after_redaction(payload: Any, seq: int, line: int | None) -> bool:
    """Whether a request event was written after its proposal's redaction, which leaves it.
    One that shows the request: it shows the placeholder title and no summary. Any other:
    its `seq` is after `line` (`_line`), or the line is unknown."""
    payload = _json(payload)
    if _shows_request(payload):
        return bool(payload["title"] == REDACTED_TITLE and payload.get("summary") is None)
    return line is None or seq > line


def _line(bind: sa.Connection, project_id: str, request_id: str) -> int | None:
    """The `seq` of the `event_redacted` written for the request's created tombstone; None
    while the created event is no tombstone or has no such notice."""
    created = bind.execute(
        sa.select(event.c.seq, event.c.redacted)
        .where(
            event.c.project_id == project_id,
            event.c.subject_type == "request",
            event.c.subject_id == request_id,
            event.c.kind == "request_created",
        )
        .order_by(event.c.seq)
        .limit(1)
    ).first()
    if created is None or not created.redacted:
        return None
    line: int | None = bind.execute(
        sa.select(event.c.seq)
        .where(
            event.c.project_id == project_id,
            event.c.subject_type == "event",
            event.c.subject_id == str(created.seq),
            event.c.kind == "event_redacted",
        )
        .order_by(event.c.seq)
        .limit(1)
    ).scalar()
    return line


def _candidates(bind: sa.Connection, wanted: Sequence[tuple[str, str]]) -> list[Any]:
    """The events to rewrite among those of `wanted`'s requests, by project and `seq`. The
    lines are read here, before anything is written."""
    rows: list[Any] = []
    for start in range(0, len(wanted), CHUNK):
        chunk = wanted[start : start + CHUNK]
        found = bind.execute(
            sa.select(
                event.c.seq,
                event.c.project_id,
                event.c.subject_id,
                event.c.audience,
                event.c.conversation_id,
                event.c.payload,
            ).where(
                # The project first: the read walks `ix_event_subject`, not the whole log.
                event.c.project_id.in_(sorted({project_id for project_id, _ in chunk})),
                event.c.subject_type == "request",
                event.c.subject_id.in_([request_id for _, request_id in chunk]),
                event.c.kind != "ticker",
                event.c.redacted.is_(False),
            )
        ).all()
        pairs = set(chunk)
        rows += [row for row in found if (row.project_id, row.subject_id) in pairs]
    lines = {
        pair: _line(bind, *pair)
        for pair in sorted(
            {(r.project_id, r.subject_id) for r in rows if not _shows_request(r.payload)}
        )
    }
    rows = [
        row
        for row in rows
        if not _after_redaction(row.payload, row.seq, lines.get((row.project_id, row.subject_id)))
    ]
    return sorted(rows, key=lambda row: (row.project_id, row.seq))


def _notice_at(bind: sa.Connection, project_id: str, now: datetime) -> datetime:
    """This run's time, never before the project's last event (as `events.emit` floors it)."""
    last = bind.execute(
        sa.select(event.c.at)
        .where(event.c.project_id == project_id)
        .order_by(event.c.seq.desc())
        .limit(1)
    ).scalar()
    if isinstance(last, str):
        last = datetime.fromisoformat(last)
    if last is not None and last.tzinfo is not None:
        last = last.astimezone(UTC).replace(tzinfo=None)
    return max(now, last) if last is not None else now


def _redactor(bind: sa.Connection, project_id: str, by: Any) -> int | None:
    """The newest membership of the proposal's redactor in the project, or None."""
    if not isinstance(by, str):
        return None
    found: int | None = bind.execute(
        sa.select(membership.c.id)
        .where(
            membership.c.project_id == project_id,
            sa.or_(membership.c.human_id == by, membership.c.agent_id == by),
        )
        .order_by(membership.c.id.desc())
        .limit(1)
    ).scalar()
    return found


def repair(bind: sa.Connection) -> int:
    """Rewrite and announce the events the module docstring names; returns how many."""
    redactions = redacted_requests(bind)
    rows = _candidates(bind, sorted(redactions))
    now = datetime.now(UTC).replace(tzinfo=None)
    at: dict[str, datetime] = {}
    actors: dict[tuple[str, Any], int | None] = {}
    written = 0
    for row in rows:
        redaction = redactions[(row.project_id, row.subject_id)]
        if row.project_id not in at:
            # The lock `events.emit` takes: the notices follow the project's commit order.
            bind.execute(
                sa.select(project.c.id).where(project.c.id == row.project_id).with_for_update()
            )
            at[row.project_id] = _notice_at(bind, row.project_id, now)
        won = bind.execute(
            event.update()
            .where(event.c.seq == row.seq, event.c.redacted.is_(False))
            .values(payload={"redacted": True, **redaction}, redacted=True)
        ).rowcount
        if won != 1:
            continue  # redacted since it was read: its redaction announced it
        by = redaction.get("by")
        actor = (row.project_id, by if isinstance(by, str) else None)
        if actor not in actors:
            actors[actor] = _redactor(bind, row.project_id, by)
        bind.execute(
            event.insert().values(
                project_id=row.project_id,
                kind="event_redacted",
                at=at[row.project_id],
                actor_membership=actors[actor],
                subject_type="event",
                subject_id=str(row.seq),
                audience=list(_json(row.audience) or []),
                conversation_id=row.conversation_id,
                payload={"seq": row.seq, "reason": redaction.get("reason")},
                redacted=False,
            )
        )
        written += 1
    return written
