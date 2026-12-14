"""Card links, the edit history and notes (docs/api.md §6.13, §6.15, §6.16).

A link added or removed is a change to the card (`task_updated`, a history entry); a
note never is. Both are refused in a closed project when they add, never when they
remove.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import Connection, and_, insert, or_, select, update

from maity_hub import (
    access,
    cards,
    clock,
    errors,
    events,
    forge,
    idempotency,
    mentions,
    namespace,
    paging,
)
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.auth import credentials, leaks
from maity_hub.auth.caller import Caller
from maity_hub.auth.leaks import revoke_leaked
from maity_hub.board import history, importing, links, notes
from maity_hub.cards import CLOSED
from maity_hub.db import read_transaction
from maity_hub.deps import AnyCaller, engine_of, reader_of, settings_of
from maity_hub.errors import (
    ApiError,
    humans_only,
    invalid,
    not_found,
    probe_not_configured,
    rate_limited,
    require_open,
)
from maity_hub.events import emit, on_rollback, transaction
from maity_hub.ids import new_id
from maity_hub.models import Strict, Written, markdown
from maity_hub.namespace import ProjectRoute
from maity_hub.routes.tasks import (
    TaskCreate,
    audience,
    create_card,
    locked_membership,
    of_read_card,
    project_card,
)
from maity_hub.views import shape_deleted

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200
REDACTION_AUDIENCE = ["trust:owner", "trust:admin"]  # every redaction's notice (§8.5)


class NoteIn(Written):
    body: str = markdown(min_length=1)


class NoteEditIn(Written):
    body: str = markdown(min_length=1)
    reason: str | None = Field(default=None, max_length=notes.REASON_MAX)
    # Required, refused as `"required"` after the caller's right to the note (§6.16).
    base_version: int | None = Field(default=None, ge=0)


class ResolveIn(Strict):
    state: str
    reason: str | None = markdown(default=None)


class RedactIn(Strict):
    reason: str = markdown(min_length=1)


class NoteRedactIn(RedactIn):
    base_version: int | None = Field(default=None, ge=0)


# --- shared --------------------------------------------------------------------------------


def _refuse_closed(mine: Membership) -> None:
    """A closed project refuses what adds to it, never what removes (§6.13, §6.16)."""
    require_open(mine.project.state)


def changed(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    card: Any,
    values: dict[str, Any],
    entry_ids: list[str],
) -> int:
    """A member's change to a card that is not a PATCH: `updated_at`, `task_updated`
    with `fields`, the new values and the history entries, the entries tied to it."""
    conn.execute(
        update(t.card)
        .where(t.card.c.id == card.id)
        .values(
            updated_at=clock.now(),
            changed_by_credential=caller.credential_id,
            changed_via=caller.via,
        )
    )
    seq = emit(
        conn,
        mine.project.id,
        "task_updated",
        audience(conn, card),
        {
            "id": card.id,
            "fields": sorted(values),
            **values,
            "history": entry_ids,
            "project_state": mine.project.state,
        },
        actor=caller.actor(mine.id),
        subject=("task", card.id),
    )
    history.stamp(conn, entry_ids, seq)
    return seq


# --- links (§6.13) -------------------------------------------------------------------------


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/links")
def post_link(
    slug: str, card_id: str, body: links.LinkIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    hosts = settings_of(request).forge_hosts  # a GitLab project's links (§17.4.1)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = locked_membership(conn, membership(conn, caller, slug))
        mine.require("tasks:write")  # on the row read under the project lock
        card = project_card(conn, mine, card_id)
        _refuse_closed(mine)
        shown = links.add(conn, card, body, mine.project.repository_url, mine.id, hosts)
        entry = history.record(
            conn, card, {}, caller.actor(mine.id), extra=[("links", None, shown)]
        )
        changed(conn, mine, caller, card, {"links": {"added": shown}}, entry)
        return idempotency.Outcome(201, "link", shown["id"], shown)

    response = idempotency.run(engine_of(request), request, caller, action)
    observe_soon(request, slug, response)
    return response


def observe_soon(request: Request, slug: str, response: JSONResponse) -> None:
    """A new forge link is read after the commit, by the probe's worker, never here:
    a job for the project's links (§6.13)."""
    worker = request.app.state.probe
    if worker is None or response.status_code != 201:
        return
    with engine_of(request).connect() as conn:
        project = namespace.resolve(conn, slug)
    if project is not None:
        worker.links_added(project.id)


def _reader(conn: Connection, card_id: str, request: Request) -> Membership:
    """Resolve a replay against the card the caller can read now (§1.5, §2.3)."""
    project_id = _card_project(conn, card_id)
    if project_id is None:
        raise not_found()
    reader = membership(conn, request.state.caller, namespace.name_of(conn, project_id))
    project_card(conn, reader, card_id)
    return reader


def load_link(conn: Connection, link_id: str, request: Request) -> dict[str, Any]:
    """A replayed add: the link as it is, or once removed as its add entry holds it."""
    row = conn.execute(select(t.card_link).where(t.card_link.c.id == link_id)).first()
    if row is not None:
        _reader(conn, row.card_id, request)
        return links.link_view(conn, row)
    entry = conn.execute(
        select(t.card_history).where(
            t.card_history.c.link_id == link_id, t.card_history.c.link_change == "added"
        )
    ).first()
    if entry is None:
        raise not_found()
    return history.link_shown(entry, _reader(conn, entry.card_id, request))


def load_removed_link(conn: Connection, entry_id: str, request: Request) -> dict[str, Any]:
    row = conn.execute(select(t.card_history).where(t.card_history.c.id == entry_id)).one()
    return history.link_shown(row, _reader(conn, row.card_id, request))


def _card_project(conn: Connection, card_id: str | None) -> str | None:
    if card_id is None:
        return None
    found: str | None = conn.execute(
        select(t.card.c.project_id).where(t.card.c.id == card_id)
    ).scalar()
    return found


def _link_project(conn: Connection, link_id: str) -> str | None:
    """A link's project through its card, once removed through its add entry."""
    card_id = conn.execute(
        select(t.card_link.c.card_id).where(t.card_link.c.id == link_id)
    ).scalar()
    if card_id is None:
        card_id = conn.execute(
            select(t.card_history.c.card_id).where(
                t.card_history.c.link_id == link_id, t.card_history.c.link_change == "added"
            )
        ).scalar()
    return _card_project(conn, card_id)


def _entry_project(conn: Connection, entry_id: str) -> str | None:
    """A history entry's project, through its card."""
    return _card_project(
        conn,
        conn.execute(
            select(t.card_history.c.card_id).where(t.card_history.c.id == entry_id)
        ).scalar(),
    )


def _note_project(conn: Connection, note_id: str) -> str | None:
    return _card_project(
        conn,
        conn.execute(select(t.card_note.c.card_id).where(t.card_note.c.id == note_id)).scalar(),
    )


idempotency.register("link", load_link, idempotency.in_project(_link_project))
idempotency.register("removed_link", load_removed_link, idempotency.in_project(_entry_project))


@router.delete("/projects/{owner}/{slug}/tasks/{card_id}/links/{link_id}")
def delete_link(
    slug: str, card_id: str, link_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        row = conn.execute(
            select(t.card_link).where(t.card_link.c.id == link_id, t.card_link.c.card_id == card.id)
        ).first()
        if row is None:
            return _removed_already(conn, mine, card, link_id)
        _may_remove(mine, card, row.added_by)
        shown = links.link_view(conn, row)
        conn.execute(t.card_link.delete().where(t.card_link.c.id == row.id))
        entry = history.record(
            conn, card, {}, caller.actor(mine.id), extra=[("links", shown, None)]
        )
        changed(conn, mine, caller, card, {"links": {"removed": shown}}, entry)
        # A replay answers with what was removed, from its history entry: the row is gone.
        return idempotency.Outcome(200, "removed_link", entry[0], shown)

    return idempotency.run(engine_of(request), request, caller, action)


def _may_remove(mine: Membership, card: Any, adder: int | None) -> None:
    """`tasks:admin`, or `tasks:write` and the link's adder, the card's holding instance
    (§6.4) or its creator (§6.13), on the membership read under the project lock. A caller
    with neither scope is refused `tasks:write`, as on any card write; a writer that is
    none of the three, `tasks:admin`."""
    if mine.may("tasks:write"):
        if not (adder == mine.id or cards.holds(mine, card) or card.created_by == mine.id):
            mine.require("tasks:admin")
    elif not mine.may("tasks:admin"):
        mine.require("tasks:write")


def _removed_already(
    conn: Connection, mine: Membership, card: Any, link_id: str
) -> idempotency.Outcome:
    """A DELETE is idempotent (§1.5): a link removed already answers with what was removed,
    from the removal's entry, to whom the removal rule lets remove it and whose history
    shows the entry (its isolation windows, §6.2, §6.15). Anyone else, and a link that
    never was, is not_found."""
    removal = history.link_entry(conn, card.id, link_id, removed=True)
    if removal is None:
        raise not_found()
    # The adder by the add entry, which a redaction keeps; a link the card was created
    # with has none and is its creator's (§6.4).
    added = history.link_entry(conn, card.id, link_id, removed=False)
    try:
        _may_remove(mine, card, card.created_by if added is None else added.actor_membership)
    except ApiError as refused:
        if refused.status != 403:
            raise
        raise not_found() from None
    visible = events.outside_window_times(conn, mine.project.id, mine.row, t.card_history.c.at)
    if visible is not None and (
        conn.execute(
            select(t.card_history.c.id).where(t.card_history.c.id == removal.id, visible)
        ).first()
        is None
    ):
        raise not_found()
    return idempotency.Outcome(200, "removed_link", removal.id, history.link_shown(removal, mine))


# --- history (§6.15) -----------------------------------------------------------------------


@router.get("/projects/{owner}/{slug}/tasks/{card_id}/history")
@access.outside_read
def get_history(
    slug: str,
    card_id: str,
    request: Request,
    caller: AnyCaller,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with read_transaction(engine_of(request)) as conn:
        mine = access.reader(conn, caller, slug)
        mine.require("project:read")
        card = project_card(conn, mine, card_id)
        c = t.card_history.c
        query = of_read_card(select(t.card_history).where(c.card_id == card.id), mine, c.card_id)
        # The entries of an isolation's hidden window, by their time (§6.2, §6.15).
        visible = events.outside_window_times(conn, mine.project.id, mine.row, c.at)
        if visible is not None:
            query = query.where(visible)
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor)
            query = query.where(or_(c.at < after_at, and_(c.at == after_at, c.id < after_id)))
        rows = conn.execute(query.order_by(c.at.desc(), c.id.desc()).limit(limit + 1)).all()
        page = rows[:limit]
        actors = history.members(conn, (r.actor_membership for r in page))
        next_cursor = paging.cursor(page[-1].at, page[-1].id) if len(rows) > limit else None
        return JSONResponse(
            {
                "items": _history_views(conn, card.id, page, actors, mine),
                "next_cursor": next_cursor,
            }
        )


def _history_views(
    conn: Connection,
    card_id: str,
    rows: Sequence[Any],
    actors: dict[int, dict[str, Any]],
    reader: Any,
) -> list[dict[str, Any]]:
    entries = [history.view(row, actors, reader) for row in rows]
    if access.reads_from_outside(reader):
        from maity_hub import public_cards

        # Project both sides together using the card view's last visibility check. A
        # redaction tombstone is already shaped by history.view for this reader.
        parts = []
        positions = []
        for entry in entries:
            if entry.get("redacted"):
                continue
            field = entry["field"]
            for side in ("before", "after"):
                value = entry[side]
                if field == "created" and isinstance(value, dict):
                    part = value
                elif field in (*public_cards.EDGE_FIELDS, "parent"):
                    part = {field: value}
                else:
                    continue
                positions.append((entry, side, field))
                parts.append({**part, "id": card_id})
        projected = public_cards.outside_views(conn, parts)
        if len(parts) != len(projected):
            raise not_found()
        for (entry, side, field), part in zip(positions, projected, strict=True):
            if field == "created":
                entry[side] = {key: part[key] for key in entry[side]}
            else:
                entry[side] = part[field]
    return shape_deleted(conn, entries)


def load_history(conn: Connection, entry_id: str, reader: Any = None) -> dict[str, Any]:
    row = conn.execute(select(t.card_history).where(t.card_history.c.id == entry_id)).one()
    return _history_views(
        conn, row.card_id, [row], history.members(conn, [row.actor_membership]), reader
    )[0]


def _load_history_for_caller(conn: Connection, entry_id: str, request: Request) -> dict[str, Any]:
    """A replay shows the entry as the caller sees it now (§8.5)."""
    row = conn.execute(select(t.card_history).where(t.card_history.c.id == entry_id)).one()
    return load_history(conn, entry_id, _reader(conn, row.card_id, request))


idempotency.register("history", _load_history_for_caller, idempotency.in_project(_entry_project))


def _redactor(mine: Membership, caller: Caller) -> None:
    """`events:admin`, human memberships only (§6.15, §6.16)."""
    if caller.kind != "human":
        raise humans_only("only a human redacts")
    mine.require("events:admin")


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/history/{history_id}/redact")
def redact_history(
    slug: str, card_id: str, history_id: str, body: RedactIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        _redactor(mine, caller)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        row = conn.execute(
            select(t.card_history).where(
                t.card_history.c.id == history_id, t.card_history.c.card_id == card.id
            )
        ).first()
        if row is None:
            raise not_found()
        if history.redact(conn, row, history.tombstone(body.reason, mine.principal_id)):
            emit(
                conn,
                mine.project.id,
                "event_redacted",
                REDACTION_AUDIENCE,
                {"history_id": row.id, "task_id": card.id, "reason": body.reason},
                actor=caller.actor(mine.id),
                subject=("task", card.id),
            )
        return idempotency.Outcome(200, "history", row.id, load_history(conn, row.id, mine))

    return idempotency.run(engine_of(request), request, caller, action)


# --- notes (§6.16) -------------------------------------------------------------------------


def _note_view(conn: Connection, row: Any, reader: Any = None) -> dict[str, Any]:
    note = notes.view(row, history.members(conn, notes.people([row])), reader)
    return dict(shape_deleted(conn, [note])[0])


def load_note(conn: Connection, note_id: str, reader: Any = None) -> dict[str, Any]:
    return _note_view(
        conn, conn.execute(select(t.card_note).where(t.card_note.c.id == note_id)).one(), reader
    )


def _load_note_for_caller(conn: Connection, note_id: str, request: Request) -> dict[str, Any]:
    """A replay shows the note as the caller sees it: a redaction's reason only to whom
    §8.5 gives it."""
    row = conn.execute(select(t.card_note).where(t.card_note.c.id == note_id)).one()
    return _note_view(conn, row, _reader(conn, row.card_id, request))


idempotency.register("note", _load_note_for_caller, idempotency.in_project(_note_project))


def _note(conn: Connection, card: Any, note_id: str) -> Any:
    row = conn.execute(
        select(t.card_note).where(t.card_note.c.id == note_id, t.card_note.c.card_id == card.id)
    ).first()
    if row is None:
        raise not_found()
    return row


def _precondition(conn: Connection, mine: Membership, row: Any, base_version: int | None) -> None:
    """An edit or a redaction names the note's `version` it was made on (§6.16): without one
    `invalid`, on another `conflict` with the note as the caller reads it now."""
    if base_version is None:
        raise invalid({"base_version": "required"}, "name the note's version you read")
    if base_version != row.version:
        raise _conflict(conn, mine, row, base_version)


def _conflict(conn: Connection, mine: Membership, row: Any, base_version: int) -> ApiError:
    """`conflict` with the note as `mine` reads it now (§6.16). Also what a write gets that
    passed the precondition and then lost the conditional UPDATE to another write on the
    same version: always an error, never a silent success."""
    return ApiError(
        409,
        "conflict",
        "the note changed since you read it; read it and decide again",
        {
            "current_version": row.version,
            "base_version": base_version,
            "note": load_note(conn, row.id, mine),
        },
    )


def _redacted_note() -> ApiError:
    """What an edit of a redacted note gets (§6.16), before the write or after losing the
    row to a redaction."""
    return ApiError(400, "invalid", "a redacted note is not edited", {"reason": "redacted"})


def _task_ref(card: Any) -> dict[str, Any]:
    return {"id": card.id, "title": card.title, "status": card.status}


def _members(conn: Connection, *membership_ids: int | None) -> list[str]:
    from maity_hub.views import principal_ids

    found = principal_ids(conn, membership_ids)
    return [f"member:{found[i]}" for i in membership_ids if i is not None]


@router.get("/projects/{owner}/{slug}/tasks/{card_id}/notes")
@access.outside_read
def list_notes(
    slug: str,
    card_id: str,
    request: Request,
    caller: AnyCaller,
    state: str = "open",
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with read_transaction(engine_of(request)) as conn:
        mine = access.reader(conn, caller, slug)
        mine.require("project:read")
        card = project_card(conn, mine, card_id)
        c = t.card_note.c
        query = of_read_card(select(t.card_note).where(c.card_id == card.id), mine, c.card_id)
        # A note written in one of the reader's hidden windows, as its history's entries
        # (§6.2, §6.16).
        visible = events.outside_window_times(conn, mine.project.id, mine.row, c.created_at)
        if visible is not None:
            query = query.where(visible)
        if state != "all":
            wanted = [s for s in state.split(",") if s]
            if not wanted or any(s not in notes.STATES for s in wanted):
                raise invalid({"state": "unknown"})
            query = query.where(c.state.in_(wanted))
        bound = paging.scope(state=state)
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor, bound)
            query = query.where(
                or_(c.created_at > after_at, and_(c.created_at == after_at, c.id > after_id))
            )
        rows = conn.execute(query.order_by(c.created_at, c.id).limit(limit + 1)).all()
        page = rows[:limit]
        authors = history.members(conn, notes.people(page))
        next_cursor = (
            paging.cursor(page[-1].created_at, page[-1].id, bound) if len(rows) > limit else None
        )
        return JSONResponse(
            {
                "items": shape_deleted(conn, [notes.view(r, authors, mine) for r in page]),
                "next_cursor": next_cursor,
            }
        )


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/notes")
def post_note(
    slug: str, card_id: str, body: NoteIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    if len(body.body.encode()) > notes.BODY_MAX:
        raise invalid({"body": "too_long"}, "a note is at most 4 KiB")

    def action(conn: Connection) -> idempotency.Outcome:
        mine = locked_membership(conn, membership(conn, caller, slug))
        if mine.trust != "guest":  # a guest comments with notes, whatever its role (§2.3)
            mine.require("tasks:write")  # on the row read under the project lock
        card = project_card(conn, mine, card_id)
        _refuse_closed(mine)
        open_count, total, by_agents = notes.counts(conn, card.id)
        if notes.over_cap(
            open_count=open_count,
            total=total,
            by_agents=by_agents,
            author_is_agent=mine.kind == "agent",
        ):
            raise invalid({"body": "note_cap"}, "the card holds no more notes")
        key = str(mine.id)
        wait, mark = notes.POSTED.place(key)
        if wait:
            raise rate_limited(wait)
        on_rollback(conn, lambda: notes.POSTED.release(key, mark))
        found = mentions.resolve(conn, mine.project.id, body.body, "body", reader=mine)
        note_id = new_id("note")
        conn.execute(
            insert(t.card_note).values(
                id=note_id,
                card_id=card.id,
                author=mine.id,
                author_kind=mine.kind,
                body=body.body,
                mentions=found,
                state="open",
                resolution=None,
                created_at=clock.now(),
                redacted=False,
            )
        )
        shown = load_note(conn, note_id)
        audience = _members(conn, card.claim_holder, card.created_by)
        audience += mentions.tokens(conn, mine.project.id, found, mentions.members(found))
        seq = emit(
            conn,
            mine.project.id,
            "note_added",
            list(dict.fromkeys(audience)),
            {"note": shown, "task": _task_ref(card)},
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        conn.execute(update(t.card_note).where(t.card_note.c.id == note_id).values(event_seq=seq))
        return idempotency.Outcome(201, "note", note_id, shown)

    return idempotency.run(engine_of(request), request, caller, action)


@router.patch("/projects/{owner}/{slug}/tasks/{card_id}/notes/{note_id}")
def edit_note(
    slug: str, card_id: str, note_id: str, body: NoteEditIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """The author edits their own note, a human with `events:admin` anyone's with a reason;
    the old text is rewritten out of every event that carried it (§6.16). The order of the
    checks is the contract's: the right to the note, a redaction, the version, then the
    rules of the body."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        row = _note(conn, card, note_id)
        if row.author != mine.id:
            if caller.kind != "human":
                raise ApiError(
                    403,
                    "forbidden",
                    "an agent edits only its own notes",
                    {"reason": "not_your_note"},
                )
            mine.require("events:admin")
            if not body.reason:
                raise invalid({"reason": "required"}, "say why you edit someone else's note")
        if row.redacted:
            raise _redacted_note()
        _precondition(conn, mine, row, body.base_version)
        if len(body.body.encode()) > notes.BODY_MAX:
            raise invalid({"body": "too_long"}, "a note is at most 4 KiB")
        _refuse_closed(mine)
        key = str(mine.id)
        wait, mark = notes.POSTED.place(key)
        if wait:
            raise rate_limited(wait)
        on_rollback(conn, lambda: notes.POSTED.release(key, mark))
        found = mentions.resolve(conn, mine.project.id, body.body, "body", reader=mine)
        edited = {"by": mine.id, "at": clock.rfc3339(clock.now()), "reason": body.reason or None}
        if not notes.edit(conn, row, body.body, found, edited):
            # Another write won the row after it was read: say what it was.
            now = _note(conn, card, note_id)
            if now.redacted:
                raise _redacted_note()
            raise _conflict(conn, mine, now, row.version)
        shown = load_note(conn, row.id)
        for event in notes.carriers(conn, mine.project.id, row):
            notes.rewrite(conn, event, shown)
        if card.status in CLOSED:
            # The author and the newly mentioned: nobody else is still at work on it.
            before = set(mentions.members(row.mentions or []))
            reached = [m for m in mentions.members(found) if m not in before]
            audience = _members(conn, row.author)
        else:
            reached = mentions.members(found)
            audience = _members(
                conn, row.author, card.claim_holder, card.created_by, *notes.authors(conn, card.id)
            )
        audience += mentions.tokens(conn, mine.project.id, found, reached)
        emit(
            conn,
            mine.project.id,
            "note_edited",
            list(dict.fromkeys(audience)),
            {"note": shown, "task": _task_ref(card)},
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        return idempotency.Outcome(200, "note", row.id, shown)

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/notes/{note_id}/resolve")
def resolve_note(
    slug: str, card_id: str, note_id: str, body: ResolveIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    if body.state not in notes.RESOLVED:
        raise invalid({"state": "unknown"})

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        # The card's creator, while it still holds tasks:write (a creator lowered to guest
        # resolves nothing on the strength of having created the card), or tasks:admin; never
        # its holder for being the holder.
        if card.created_by != mine.id or not mine.may("tasks:write"):
            mine.require("tasks:admin")
        row = _note(conn, card, note_id)
        resolution = {
            "by": mine.principal_id,
            "at": clock.rfc3339(clock.now()),
            "reason": body.reason,
        }
        won = conn.execute(
            update(t.card_note)
            .where(t.card_note.c.id == row.id, t.card_note.c.state == "open")
            .values(state=body.state, resolution=resolution)
        ).rowcount
        if won != 1:
            raise ApiError(
                409,
                "invalid_transition",
                "only an open note is resolved",
                {"from": _note(conn, card, note_id).state, "to": body.state},
            )
        emit(
            conn,
            mine.project.id,
            "note_resolved",
            list(dict.fromkeys(_members(conn, row.author, card.claim_holder, card.created_by))),
            {"note_id": row.id, "task_id": card.id, "state": body.state, "resolution": resolution},
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        return idempotency.Outcome(200, "note", row.id, load_note(conn, row.id, mine))

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/notes/{note_id}/redact")
def redact_note(
    slug: str, card_id: str, note_id: str, body: NoteRedactIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """A redaction names the version it was made on, so an admin never redacts a text it
    has not seen (§6.16); repeating one on the version it left changes nothing."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        _redactor(mine, caller)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        row = _note(conn, card, note_id)
        _precondition(conn, mine, row, body.base_version)
        if notes.redact(
            conn, mine.project.id, row, history.tombstone(body.reason, mine.principal_id)
        ):
            emit(
                conn,
                mine.project.id,
                "event_redacted",
                REDACTION_AUDIENCE,
                {"seq": row.event_seq, "note_id": row.id, "reason": body.reason},
                actor=caller.actor(mine.id),
                subject=("task", card.id),
            )
        elif not row.redacted:
            # Another write won the row after it was read, an edit or a redaction: of two
            # writes on one version one wins, the other gets `conflict` (§6.16).
            raise _conflict(conn, mine, _note(conn, card, note_id), row.version)
        return idempotency.Outcome(200, "note", row.id, load_note(conn, row.id, mine))

    return idempotency.run(engine_of(request), request, caller, action)


# --- the import (§6.14) --------------------------------------------------------------------


class ImportIn(Strict):
    issue_url: str = Field(max_length=links.URL_MAX)
    area: str | None = None
    label: str | None = None
    status: str = "open"
    assigned_to: str | None = None
    reason: str | None = markdown(default=None)


def _refuse_credentials(request: Request, issue: dict[str, Any]) -> None:
    """What the forge says passes the check every request body passes (§1.3): a string
    in the hub's credential format in the title, the body or the login is refused as
    `credential_in_payload` before anything is stored, and revoked as a leak."""
    text = "\n".join(str(issue.get(k) or "") for k in ("title", "body", "author_login"))
    found = credentials.find_all(text.encode())
    if not found:
        return
    if leaks.lookups(found):  # only an id the hub could have made is worth the database
        with transaction(engine_of(request)) as conn:
            revoke_leaked(conn, found)
    raise ApiError(
        400,
        "credential_in_payload",
        "the issue contains a string in the hub's credential format",
    )


@router.post("/projects/{owner}/{slug}/tasks/import")
def import_issue(slug: str, body: ImportIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """The one write that reads the forge before it answers: the card cannot exist
    without its title. The read runs before the transaction; nothing is stored when
    it fails."""
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("tasks:write")
    # Only then a repeat answers from the first call's result, without reading the forge
    # again (§1.5): a replay is never a way around membership or scope.
    replayed = idempotency.replay_first(engine_of(request), request, caller)
    if replayed is not None:
        return replayed
    project = mine.project
    # Off GitHub the import is a probe read that does not run (§6.14, §11). Checked
    # before the URL is parsed, so a non-GitHub repository is never fetched. It stays GitHub's
    # for a GitLab project too; a GitLab host the operator does not list says so (§17.4.1).
    admin = mine.may("project:admin")
    if project.repository_url is not None and forge.kind_of(project.repository_url) != "github":
        reason = forge.github_only_reason(
            project.repository_url,
            settings_of(request).forge_hosts,
            (project.settings or {}).get("repository_forge"),
        )
        raise probe_not_configured(reason if admin else None)
    # The project's own reader (§11.4): the owner's grant for its repository, or the
    # operator's token for a public one.
    fg = reader_of(request).for_project(project.id)
    try:
        ref = links.parse_forge(body.issue_url, "issue", project.repository_url)
    except links.LinkError as error:
        raise invalid({"issue_url": error.code}) from None
    if not links.is_own_repository(ref, project.repository_url):
        raise invalid({"issue_url": "foreign_repository"})  # the hub reads only its own
    if not fg.configured_for(project.repository_url):
        reason = forge.unread_reason(fg, project.repository_url)
        raise errors.forge_refusal_for(caller, mine, reason)
    at = clock.rfc3339(clock.now())
    try:
        assert ref.number is not None  # an issue's URL names its number
        issue = fg.issue(ref.repository, ref.number)
    except forge.NotCoveredError as error:
        raise errors.forge_refusal_for(caller, mine, error.reason) from None
    except forge.ForgeUnavailableError as error:
        # A spent budget says when the forge is read again (§11.4).
        raise errors.probe_unavailable(error.retry_at) from None
    if issue is None:
        raise invalid({"issue_url": "not_found_on_forge"})
    if issue["is_pull_request"]:
        raise invalid({"issue_url": "not_an_issue"})
    _refuse_credentials(request, issue)
    create = TaskCreate(
        title=importing.title(issue),
        body=importing.body(ref.url, issue),
        area=body.area,
        label=body.label,
        status=body.status,
        assigned_to=body.assigned_to,
        reason=body.reason,
        links=[links.LinkIn(kind="issue", forge_url=ref.url)],
    )
    imported_from = {
        "forge_url": ref.url,
        "number": ref.number,
        "author_login": issue["author_login"],
        "imported_at": at,
    }
    observed = links.observed("issue", {**issue, "type": "Issue", "merged": False}, at)

    def action(conn: Connection) -> idempotency.Outcome:
        return create_card(
            conn, caller, slug, create, fg, imported_from=imported_from, observed=observed
        )

    return idempotency.run(engine_of(request), request, caller, action)
