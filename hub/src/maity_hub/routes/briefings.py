"""The briefing texts of an account and of a project (docs/api.md §6.28): their reads, their
`PATCH` and their versions.

A change of a text emits `briefing_changed` in every project it reaches and tells the owner of
each other owner's agent there of a layer it changes (`briefing_firewall`). A project's own
briefing is its `project` text: the onboarding setting refuses a `briefing` as `moved` (§6.1)
and keeps, until 0.1.6, an unread copy of it for a rollback (`briefing_texts.mirrored`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, select

from maity_hub import (
    briefing_firewall,
    briefing_texts,
    events,
    idempotency,
)
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.auth.caller import Caller
from maity_hub.briefing_texts import ACCOUNT, PROJECT, Text
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import forbidden, humans_only, invalid, not_found
from maity_hub.namespace import ProjectRoute
from maity_hub.scopes import in_admin_team

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200


def _human(caller: Caller) -> str:
    if caller.kind != "human":
        raise humans_only("a human's own briefing texts")
    return str(caller.human_id)


def load_account(conn: Connection, human_id: str) -> dict[str, Any]:
    return briefing_texts.view(ACCOUNT, briefing_texts.load_one(conn, ACCOUNT, human_id), conn)


def load_project(conn: Connection, project_id: str) -> dict[str, Any]:
    return briefing_texts.view(PROJECT, briefing_texts.load_one(conn, PROJECT, project_id), conn)


idempotency.register("account_briefings", idempotency.plain(load_account), idempotency.is_caller)
idempotency.register(
    "project_briefings",
    idempotency.plain(load_project),
    idempotency.in_project(idempotency.the_project),
)


def _page(cursor: str | None) -> int | None:
    if cursor is not None and not cursor.isdigit():
        raise invalid({"cursor": "invalid"})
    return int(cursor) if cursor is not None else None


def _member_actor(conn: Connection, caller: Caller) -> Callable[[str], Any]:
    """The human's membership in each project as the event's actor, or none outside it."""
    rows = conn.execute(
        select(t.membership.c.project_id, t.membership.c.id).where(
            t.membership.c.human_id == caller.human_id, t.membership.c.active.is_(True)
        )
    ).all()
    mine = {r.project_id: r.id for r in rows}
    return lambda project_id: caller.actor(mine[project_id]) if project_id in mine else None


def apply(
    conn: Connection,
    scope: str,
    scope_id: str,
    changes: dict[str, str | None],
    by: tuple[str, str | None],
    reach: list[str],
    actor_of: Callable[[str], Any],
) -> list[Text]:
    """Write each changed text, emit its event in the projects it reaches, and tell the owners
    of other owners' agents there of each layer that changed. The caller holds the locks of
    every project in `reach`, taken before the human's row (the project-before-account order
    of `account_deletion`), so no join, removal or other write of those projects falls between
    the comparison's two reads."""
    before = briefing_firewall.snapshot(conn, reach)
    changed = [
        text
        for path, markdown in sorted(changes.items())
        if (text := briefing_texts.write(conn, scope, scope_id, path, markdown, by)) is not None
    ]
    for text in changed:
        briefing_texts.announce(conn, text, reach, actor_of)
    if changed:
        briefing_firewall.after(conn, before)
    return changed


def _answer(body: dict[str, Any], changed: list[Text]) -> dict[str, Any]:
    warnings = briefing_texts.warnings_of(changed)
    return {**body, "warnings": warnings} if warnings else body


# --- the account ------------------------------------------------------------------------------


@router.get("/me/briefings")
def get_account(request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).begin() as conn:
        return JSONResponse(load_account(conn, human_id))


@router.patch("/me/briefings")
def patch_account(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    human_id = _human(caller)
    changes = briefing_texts.parse(ACCOUNT, body)

    def action(conn: Connection) -> idempotency.Outcome:
        # The projects first, then the human: the established order, and the comparison and
        # the write under one set of locks (`apply`).
        reach = briefing_texts.namespace_projects(conn, human_id)
        events.lock_projects(conn, reach)
        # Then every human row the change locks, the caller's and each owner a notice or a
        # consent goes to, in the order of their ids.
        briefing_firewall.lock_humans(conn, [human_id, *briefing_firewall.owners_of(conn, reach)])
        changed = apply(
            conn,
            ACCOUNT,
            human_id,
            changes,
            ("human", human_id),
            reach,
            _member_actor(conn, caller),
        )
        shown = _answer(load_account(conn, human_id), changed)
        return idempotency.Outcome(200, "account_briefings", human_id, shown)

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/me/briefings/versions")
def get_account_versions(
    request: Request,
    caller: AnyCaller,
    text: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    human_id = _human(caller)
    before = _page(cursor)
    if not briefing_texts.known(ACCOUNT, text):
        raise invalid({"text": "unknown"})
    with engine_of(request).begin() as conn:
        return JSONResponse(briefing_texts.versions(conn, ACCOUNT, human_id, text, before, limit))


# --- a project --------------------------------------------------------------------------------


def _reader(conn: Connection, caller: Caller, slug: str) -> Membership:
    """A member with `project:read`; an outsider reading a public project is no member and gets
    `not_found` (§6.28: the texts stay with the members, the public reads them as each agent
    gets them)."""
    mine = membership(conn, caller, slug)
    if not mine.may("project:read"):
        raise not_found()
    return mine


def _authorise(mine: Membership, changes: dict[str, str | None]) -> None:
    """A human with `project:admin`; an admin agent its `project` text alone (§2.3 ʰ). `roles`
    and `guides` reach every member of a role or trust at once: humans only."""
    if mine.kind == "agent":
        if set(changes) - {"project"}:
            raise humans_only("a role's or a trust's texts are a human's")
        if not in_admin_team(mine.trust, mine.role):
            raise forbidden("project:admin")
        return
    mine.require("project:admin")


def write_project(
    conn: Connection,
    project: Any,
    changes: dict[str, str | None],
    by: tuple[str, str | None],
    actor: Any,
) -> list[Text]:
    """A project's texts, under its lock; a change of the `project` text also into the
    onboarding setting's rollback copy, which nothing reads (until 0.1.6, §6.1)."""
    changed = apply(conn, PROJECT, project.id, changes, by, [project.id], lambda _: actor)
    if any(text.path == "project" for text in changed):
        briefing_texts.mirror_onboarding(conn, project.id)
    return changed


@router.get("/projects/{owner}/{slug}/briefings")
def get_project(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        return JSONResponse(load_project(conn, mine.project.id))


@router.patch("/projects/{owner}/{slug}/briefings")
def patch_project(
    slug: str, request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        changes = briefing_texts.parse(PROJECT, body, mine.project)
        _authorise(mine, changes)
        project = events.lock_project(conn, mine.project.id)
        # The owners a notice or a consent goes to, in the order of their ids (`lock_humans`).
        briefing_firewall.lock_humans(conn, briefing_firewall.owners_of(conn, [project.id]))
        by = ("human", mine.row.human_id) if mine.kind == "human" else ("agent", mine.principal_id)
        changed = write_project(conn, project, changes, by, caller.actor(mine.id))
        shown = _answer(load_project(conn, project.id), changed)
        return idempotency.Outcome(200, "project_briefings", project.id, shown)

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/projects/{owner}/{slug}/briefings/versions")
def get_project_versions(
    slug: str,
    request: Request,
    caller: AnyCaller,
    text: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    before = _page(cursor)
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        if not briefing_texts.known(PROJECT, text, mine.project):
            raise invalid({"text": "unknown"})
        return JSONResponse(
            briefing_texts.versions(conn, PROJECT, mine.project.id, text, before, limit)
        )
