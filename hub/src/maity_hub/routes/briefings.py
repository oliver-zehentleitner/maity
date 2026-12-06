"""The briefing texts of an account and of a project (docs/api.md §6.28): their reads, their
`PATCH` and their versions.

A change of a text emits `briefing_changed` in every project it reaches and tells the owner of
each other owner's agent there of a layer it changes (`briefing_firewall`). A project's own
briefing is still the onboarding setting's `briefing` too (§6.1), which keeps taking it until
the transition of req-yg92aqzf1knw is decided: the two are kept equal, whichever is written.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, select, update

from maity_hub import (
    briefing_firewall,
    briefing_texts,
    clock,
    events,
    idempotency,
    namespace,
    onboarding,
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
    before: briefing_firewall.Snapshot | None = None,
) -> list[Text]:
    """Write each changed text, emit its event in the projects it reaches, and tell the owners
    of other owners' agents there of each layer that changed. The caller holds the locks of
    every project in `reach`, taken before the human's row (the project-before-account order
    of `account_deletion`), so no join, removal or other write of those projects falls between
    the comparison's two reads. `before`: a snapshot the caller took before it changed another
    store of the same text (the onboarding setting, `from_onboarding`)."""
    if before is None:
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
    actor_member: int | None,
    *,
    mirror: bool = True,
    before: briefing_firewall.Snapshot | None = None,
) -> list[Text]:
    """A project's texts, under its lock; the `project` text also into the onboarding setting
    (`mirror`), so that both say the same while the setting takes it."""
    changed = apply(conn, PROJECT, project.id, changes, by, [project.id], lambda _: actor, before)
    if mirror and any(text.path == "project" for text in changed):
        onboarding_briefing(conn, project.id, changes["project"], actor, actor_member)
    return changed


def onboarding_briefing(
    conn: Connection,
    project_id: str,
    markdown: str | None,
    actor: Any,
    actor_member: int | None,
) -> None:
    """The onboarding setting's `briefing` (§6.1) set to the `project` text, its `check_in_with`
    kept as it is, with the setting's own version and `project_updated`, as an onboarding
    `PATCH` writes it. Only the briefing changes, so `check_in_with` is not checked again: a
    target that became a guest since must not refuse a briefing."""
    project = events.lock_project(conn, project_id)
    current = onboarding.settings(project)
    if current.get("briefing") == markdown:
        return
    content = {k: v for k, v in current.items() if k == "check_in_with"}
    if markdown is not None:
        content["briefing"] = markdown
    writer = next(
        (row for row in onboarding.members(conn, project_id) if row.id == actor_member), None
    )
    version = project.onboarding_version + 1
    metadata = {
        "version": version,
        "by": onboarding.identity(writer) if writer is not None else onboarding.HUB_WRITER,
        "updated_at": clock.rfc3339(clock.now()),
    }
    conn.execute(
        update(t.project)
        .where(t.project.c.id == project_id)
        .values(
            onboarding_version=version,
            settings={**(project.settings or {}), "onboarding": {**content, **metadata}},
        )
    )
    announcement = {**metadata, "check_in_with": content.get("check_in_with")}
    events.emit(
        conn,
        project_id,
        "project_updated",
        ["all"],
        {"fields": {"settings.onboarding": announcement}},
        actor=actor,
        subject=("project", namespace.full_name(conn, project)),
    )


def before_onboarding(conn: Connection, project: Any) -> briefing_firewall.Snapshot:
    """What other owners' agents have before an onboarding `PATCH` writes the setting: taken
    while the setting still holds the old briefing, and with that briefing made a stored text
    first where none was (`seed_onboarding`), so the comparison and any hold see the text the
    agents had, or that they had none."""
    snapshot = briefing_firewall.snapshot(conn, [project.id])
    # The owners a notice or a consent goes to, in the order of their ids (`lock_humans`).
    briefing_firewall.lock_humans(conn, briefing_firewall.owners_of(conn, [project.id]))
    return snapshot


def from_onboarding(
    conn: Connection,
    project: Any,
    mine: Membership,
    caller: Caller,
    before: briefing_firewall.Snapshot | None = None,
) -> None:
    """An onboarding `PATCH` that changed the setting's `briefing`: the `project` text follows
    it, as its next version by the same writer (the other half of `write_project`'s mirror),
    compared against `before`, which the `PATCH` took before it wrote the setting."""
    fresh = conn.execute(select(t.project).where(t.project.c.id == project.id)).one()
    markdown = onboarding.settings(fresh).get("briefing")
    by = ("human", mine.row.human_id) if mine.kind == "human" else ("agent", mine.principal_id)
    write_project(
        conn,
        fresh,
        {"project": markdown or None},
        by,
        caller.actor(mine.id),
        mine.id,
        mirror=False,
        before=before,
    )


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
        changed = write_project(conn, project, changes, by, caller.actor(mine.id), mine.id)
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
