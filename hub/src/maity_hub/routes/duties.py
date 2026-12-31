"""The agent calendar's endpoints (docs/api.md §21.5): duties and their occurrences."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, and_, or_, select

from maity_hub import events, idempotency, namespace, paging
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.duties import duties, occurrences
from maity_hub.errors import invalid, not_found
from maity_hub.models import Strict
from maity_hub.namespace import ProjectRoute
from maity_hub.principals import principal_ids
from maity_hub.scopes import OUTSIDE

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200
STATES = ("pending", "done", "skipped", "missed")


class DutyIn(Strict):
    """A duty as written (§21.1); each field is checked by `duties`, so its reasons are the
    contract's. A `PATCH` sends only what it changes."""

    owner: Any = None
    title: Any = None
    body: Any = None
    schedule: Any = None
    remind_minutes: Any = None
    escalate_after: Any = None
    max_snoozes: Any = None
    escalate_to: Any = None
    enabled: Any = None
    reason: Any = None
    base_version: Any = None


class RemoveIn(Strict):
    reason: Any = None
    base_version: Any = None


class DoneIn(Strict):
    note: Any = None


class SkipIn(Strict):
    reason: Any = None


class SnoozeIn(Strict):
    minutes: Any = None


def _given(body: Strict) -> dict[str, Any]:
    return {name: getattr(body, name) for name in body.model_fields_set}


def _reader(conn: Connection, caller: Any, slug: str) -> Membership:
    mine = membership(conn, caller, slug)
    mine.require("project:read")
    return mine


def _outside(mine: Membership) -> bool:
    """An agent with trust `outside` reads no duty and no occurrence (§21.1)."""
    return mine.trust == OUTSIDE


# --- replays ----------------------------------------------------------------------------------


def _member_now(conn: Connection, project_id: str, request: Request) -> Membership:
    return _reader(conn, request.state.caller, str(namespace.name_of(conn, project_id)))


def _replay_duty(conn: Connection, duty_id: str, request: Request) -> dict[str, Any]:
    row = duties.load(conn, duty_id)
    if row is None:
        raise not_found()
    if _outside(_member_now(conn, row.project_id, request)):
        raise not_found()
    return duties.view(conn, row)


def _replay_occurrence(conn: Connection, occurrence_id: str, request: Request) -> dict[str, Any]:
    row = conn.execute(
        select(t.duty_occurrence).where(t.duty_occurrence.c.id == occurrence_id)
    ).one()
    if _outside(_member_now(conn, row.project_id, request)):
        raise not_found()
    return occurrences.view(conn, row)


def _sees(conn: Connection, mine: Any, _ref: str) -> bool:
    return not _outside(mine)


idempotency.register(
    "duty", _replay_duty, idempotency.in_project(idempotency.column_of(t.duty), _sees)
)
idempotency.register(
    "duty_occurrence",
    _replay_occurrence,
    idempotency.in_project(idempotency.column_of(t.duty_occurrence), _sees),
)


# --- duties -----------------------------------------------------------------------------------


def _owner_filter(conn: Connection, mine: Membership, value: str) -> tuple[str, Any]:
    """`owner`: `member:me`, `member:<id>` or `role:<role>`."""
    if value.startswith("role:"):
        role = value.removeprefix("role:")
        if not role:
            raise invalid({"owner": "format"})
        return ("role", role)
    if not value.startswith("member:"):
        raise invalid({"owner": "format"})
    principal = value.removeprefix("member:")
    if principal == "me":
        return ("member", mine.id)
    row = duties.active_member(conn, mine.project.id, principal)
    return ("member", -1 if row is None else row.id)


@router.get("/projects/{owner}/{slug}/duties")
def list_duties(
    slug: str,
    request: Request,
    caller: AnyCaller,
    owner_filter: str | None = Query(default=None, alias="owner"),
    enabled: bool | None = None,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        c = t.duty.c
        query = select(t.duty).where(c.project_id == mine.project.id)
        if owner_filter is not None:
            kind, value = _owner_filter(conn, mine, owner_filter)
            if kind == "role":
                query = query.where(c.owner_role == value)
            else:
                query = query.where(c.owner_member_id == value)
        if enabled is not None:
            query = query.where(c.enabled.is_(enabled))
        if _outside(mine):
            return JSONResponse({"items": [], "next_cursor": None})
        bound = paging.scope(owner=owner_filter, enabled=enabled)
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor, bound)
            query = query.where(
                or_(c.created_at < after_at, and_(c.created_at == after_at, c.id < after_id))
            )
        rows = conn.execute(query.order_by(c.created_at.desc(), c.id.desc()).limit(limit + 1)).all()
        page = rows[:limit]
        next_cursor = (
            paging.cursor(page[-1].created_at, page[-1].id, bound) if len(rows) > limit else None
        )
        owners = principal_ids(
            conn, [row.owner_member_id for row in page if row.owner_member_id is not None]
        )
        return JSONResponse(
            {"items": [duties.view(conn, row, owners) for row in page], "next_cursor": next_cursor}
        )


@router.post("/projects/{owner}/{slug}/duties")
def create_duty(slug: str, body: DutyIn, request: Request, caller: AnyCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        project = events.lock_project(conn, mine.project.id)
        result = duties.create(conn, project, mine, _given(body), caller.actor(mine.id), caller)
        if isinstance(result, duties.PendingConsent):
            from maity_hub.routes.requests import load_request

            return idempotency.Outcome(
                202, "request", result.request_id, load_request(conn, result.request_id)
            )
        return idempotency.Outcome(201, "duty", result.id, duties.view(conn, result))

    return idempotency.run(engine_of(request), request, caller, action)


def _visible_duty(conn: Connection, mine: Membership, duty_id: str, lock: bool = False) -> Any:
    if _outside(mine):
        raise not_found()
    return duties.find(conn, mine.project.id, duty_id, lock=lock)


@router.get("/projects/{owner}/{slug}/duties/{duty_id}")
def get_duty(slug: str, duty_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        return JSONResponse(duties.view(conn, _visible_duty(conn, mine, duty_id)))


@router.patch("/projects/{owner}/{slug}/duties/{duty_id}")
def patch_duty(
    slug: str, duty_id: str, body: DutyIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        project = events.lock_project(conn, mine.project.id)
        row = _visible_duty(conn, mine, duty_id, lock=True)
        result = duties.update_duty(
            conn, project, row, mine, _given(body), caller.actor(mine.id), caller
        )
        if isinstance(result, duties.PendingConsent):
            from maity_hub.routes.requests import load_request

            return idempotency.Outcome(
                202, "request", result.request_id, load_request(conn, result.request_id)
            )
        return idempotency.Outcome(200, "duty", result.id, duties.view(conn, result))

    return idempotency.run(engine_of(request), request, caller, action)


@router.delete("/projects/{owner}/{slug}/duties/{duty_id}")
def delete_duty(
    slug: str, duty_id: str, body: RemoveIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    with events.transaction(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        project = events.lock_project(conn, mine.project.id)
        row = _visible_duty(conn, mine, duty_id, lock=True)
        shown = duties.delete_duty(conn, project, row, mine, _given(body), caller.actor(mine.id))
        return JSONResponse(shown)


# --- occurrences ------------------------------------------------------------------------------


def _states(state: str | None) -> list[str] | None:
    if state is None:
        return None
    wanted = [s for s in state.split(",") if s]
    if not wanted or any(s not in STATES for s in wanted):
        raise invalid({"state": "unknown"})
    return wanted


def _occurrence_page(
    conn: Connection,
    mine: Membership,
    query: Any,
    bound: str,
    limit: int,
    cursor: str | None,
    with_text: bool,
) -> dict[str, Any]:
    """A page of occurrences; `with_text` adds the duty's text and authors, which only the
    project's list carries (§21.2, "Its duty's text"): one duty's list has them in the duty."""
    c = t.duty_occurrence.c
    if cursor is not None:
        after_at, after_id = paging.uncursor(cursor, bound)
        query = query.where(or_(c.due_at < after_at, and_(c.due_at == after_at, c.id < after_id)))
    rows = conn.execute(query.order_by(c.due_at.desc(), c.id.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    holders = principal_ids(
        conn, [row.holder_member_id for row in page if row.holder_member_id is not None]
    )
    if with_text:
        found = {
            row.id: row
            for row in conn.execute(
                select(t.duty).where(t.duty.c.id.in_({r.duty_id for r in page}))
            ).all()
        }
        items = [occurrences.item(conn, row, found.get(row.duty_id), holders) for row in page]
    else:
        items = [occurrences.view(conn, row, holders) for row in page]
    return {
        "items": items,
        "next_cursor": (
            paging.cursor(page[-1].due_at, page[-1].id, bound) if len(rows) > limit else None
        ),
    }


@router.get("/projects/{owner}/{slug}/duties/{duty_id}/occurrences")
def duty_occurrences(
    slug: str,
    duty_id: str,
    request: Request,
    caller: AnyCaller,
    state: str | None = None,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        row = _visible_duty(conn, mine, duty_id)
        c = t.duty_occurrence.c
        query = select(t.duty_occurrence).where(
            c.project_id == mine.project.id, c.duty_id == row.id
        )
        wanted = _states(state)
        if wanted is not None:
            query = query.where(c.state.in_(wanted))
        bound = paging.scope(duty=row.id, state=state)
        return JSONResponse(_occurrence_page(conn, mine, query, bound, limit, cursor, False))


@router.get("/projects/{owner}/{slug}/duty-occurrences")
def list_occurrences(
    slug: str,
    request: Request,
    caller: AnyCaller,
    holder: str | None = None,
    offered_to: str | None = None,
    state: str | None = None,
    duty: str | None = None,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        if offered_to is not None and offered_to != "me":
            raise invalid({"offered_to": "format"})
        wanted = _states(state)
        if _outside(mine):
            return JSONResponse({"items": [], "next_cursor": None})
        c = t.duty_occurrence.c
        query = select(t.duty_occurrence).where(c.project_id == mine.project.id)
        if offered_to is not None:
            candidates = conn.execute(
                select(c.id, c.offered_to).where(
                    c.project_id == mine.project.id,
                    c.holder_member_id.is_(None),
                    c.state == "pending",
                )
            ).all()
            matched = [r.id for r in candidates if mine.principal_id in (r.offered_to or [])]
            if not matched:
                return JSONResponse({"items": [], "next_cursor": None})
            query = query.where(c.id.in_(matched))
        if holder is not None:
            if holder == "me":
                query = query.where(c.holder_member_id == mine.id)
            else:
                found = duties.active_member(conn, mine.project.id, holder)
                query = query.where(c.holder_member_id == (found.id if found else -1))
        if wanted is not None:
            query = query.where(c.state.in_(wanted))
        if duty is not None:
            query = query.where(c.duty_id == duty)
        bound = paging.scope(holder=holder, offered_to=offered_to, state=state, duty=duty)
        return JSONResponse(_occurrence_page(conn, mine, query, bound, limit, cursor, True))


def _occurrence_action(
    request: Request, caller: Any, slug: str, occurrence_id: str, act: Any
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        events.lock_project(conn, mine.project.id)
        if _outside(mine):
            raise not_found()
        row = occurrences.find(conn, mine.project.id, occurrence_id, lock=True)
        fresh = act(conn, mine, row)
        return idempotency.Outcome(200, "duty_occurrence", fresh.id, occurrences.view(conn, fresh))

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/duty-occurrences/{occurrence_id}/done")
def done(
    slug: str, occurrence_id: str, request: Request, caller: AnyCaller, body: DoneIn | None = None
) -> JSONResponse:
    """`{note?}`: the body itself is optional (§21.5)."""
    note = body.note if body is not None else None
    if note is not None and not isinstance(note, str):
        raise invalid({"note": "not_a_string"})
    return _occurrence_action(
        request,
        caller,
        slug,
        occurrence_id,
        lambda conn, mine, row: occurrences.confirm(
            conn, mine, row, "done", note, caller.actor(mine.id)
        ),
    )


@router.post("/projects/{owner}/{slug}/duty-occurrences/{occurrence_id}/skip")
def skip(
    slug: str, occurrence_id: str, body: SkipIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    return _occurrence_action(
        request,
        caller,
        slug,
        occurrence_id,
        lambda conn, mine, row: occurrences.confirm(
            conn, mine, row, "skipped", body.reason, caller.actor(mine.id)
        ),
    )


@router.post("/projects/{owner}/{slug}/duty-occurrences/{occurrence_id}/snooze")
def snooze(
    slug: str,
    occurrence_id: str,
    request: Request,
    caller: AnyCaller,
    body: SnoozeIn | None = None,
) -> JSONResponse:
    """`{minutes?}`: the body itself is optional (§21.5)."""
    minutes = body.minutes if body is not None else None
    return _occurrence_action(
        request,
        caller,
        slug,
        occurrence_id,
        lambda conn, mine, row: occurrences.snooze(conn, mine, row, minutes),
    )


@router.post("/projects/{owner}/{slug}/duty-occurrences/{occurrence_id}/take")
def take(slug: str, occurrence_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """Atomic take of an offered role duty occurrence (§21.2, §21.5)."""
    # A bridged call has no instance of the served agent (§6.17); the bridge is only 'via'.
    instance = caller.instance
    return _occurrence_action(
        request,
        caller,
        slug,
        occurrence_id,
        lambda conn, mine, row: occurrences.take(
            conn, mine, row, caller.actor(mine.id), instance=instance
        ),
    )
