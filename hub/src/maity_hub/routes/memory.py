"""Memory endpoints: the soul, team, role and community stores (docs/api.md §19).

The domain — views, writes, caps, events, the resume block — is `maity_hub.memory`.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictInt, StringConstraints
from sqlalchemy import Connection, and_, or_, select

from maity_hub import access, attached, idempotency, memory, namespace, paging, project_roles
from maity_hub import tables as t
from maity_hub.access import Membership, member_row_or_removed, membership
from maity_hub.auth.caller import Caller, in_attachment
from maity_hub.deps import AgentCaller, AnyCaller, HumanCaller, engine_of
from maity_hub.errors import forbidden, humans_only, invalid, not_found
from maity_hub.models import Strict, markdown
from maity_hub.namespace import ProjectRoute
from maity_hub.routes.agents import owned
from maity_hub.routes.requests import file_consent, file_personal, request_view
from maity_hub.routes.requests import may_see as may_see_request

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200

Tag = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,32}$")]


class SoulIn(Strict):
    markdown: str = Field(max_length=memory.SOUL_MAX)


# A JSON integer only, as `routes/roles.py` takes its `base_version`: lax pydantic would read
# `false`, `"0"` or `0.0` as version 0, and a rollback to 0 empties the soul.


class OwnerSoulIn(SoulIn):
    # Optional for the owner during the transition (§19.1, §1.6): absent, no check, as before.
    base_version: StrictInt | None = Field(default=None, ge=0)


class MySoulIn(SoulIn):
    base_version: StrictInt = Field(ge=0)


class RollbackIn(Strict):
    version: StrictInt = Field(ge=0)


class SoulProposalIn(SoulIn):
    reason: str = markdown(min_length=1)
    # The project the consent request is filed in; an instance in several projects names it.
    project: str | None = Field(default=None, max_length=attached.PROJECT_MAX)


class EntryIn(Strict):
    store: Literal["team", "role", "community"]
    text: str = Field(min_length=1, max_length=memory.ENTRY_MAX)
    tags: list[Tag] = Field(default_factory=list, max_length=5)
    role: str | None = Field(default=None, max_length=24)


class DeleteIn(Strict):
    reason: str | None = markdown(default=None)


# --- the soul (§19.1) ---------------------------------------------------------------------------


@router.get("/agents/{agent_id}/soul")
def get_soul(agent_id: str, request: Request, caller: HumanCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        owned(conn, agent_id, caller.principal_id)
        return JSONResponse(memory.soul_view(conn, agent_id))


@router.put("/agents/{agent_id}/soul")
def put_soul(
    agent_id: str, body: OwnerSoulIn, request: Request, caller: HumanCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        agent = owned(conn, agent_id, caller.principal_id)
        by = memory.SoulAuthor("human", str(caller.principal_id))
        view = memory.write_soul(
            conn, agent, body.markdown, by, None, caller, base_version=body.base_version
        )
        return idempotency.Outcome(200, "soul", f"{agent_id}@{view['version']}", view)

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/agents/{agent_id}/soul/rollback")
def rollback_soul(
    agent_id: str, body: RollbackIn, request: Request, caller: HumanCaller
) -> JSONResponse:
    """A new version with an earlier version's text and `rollback_of`; 0 empties the soul.
    The owner's: it files no notice (§19.1)."""

    def action(conn: Connection) -> idempotency.Outcome:
        agent = owned(conn, agent_id, caller.principal_id)
        text = memory.rollback_text(conn, agent_id, body.version)
        by = memory.SoulAuthor("human", str(caller.principal_id))
        view = memory.write_soul(conn, agent, text, by, None, caller, rollback_of=body.version)
        return idempotency.Outcome(200, "soul", f"{agent_id}@{view['version']}", view)

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/agents/{agent_id}/soul/versions")
def soul_versions(
    agent_id: str,
    request: Request,
    caller: HumanCaller,
    # Without `limit` every version, as before paging (§1.6); paging is opt-in.
    limit: int | None = Query(default=None, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        owned(conn, agent_id, caller.principal_id)
        return JSONResponse(memory.soul_versions(conn, agent_id, limit, cursor))


@router.get("/me/soul")
def my_soul(request: Request, caller: AgentCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        return JSONResponse(memory.soul_view(conn, str(caller.agent_id)))


@router.get("/me/soul/versions")
def my_soul_versions(
    request: Request,
    caller: AgentCaller,
    limit: int | None = Query(default=None, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        return JSONResponse(memory.soul_versions(conn, str(caller.agent_id), limit, cursor))


@router.put("/me/soul")
def put_my_soul(body: MySoulIn, request: Request, caller: AgentCaller) -> JSONResponse:
    """The agent writes its own soul on the version it read (§19.1), from any instance and
    any membership, a guest's included; refused `isolated` only while every attachment is
    (the project-less check, `auth.caller.refuse_isolated_everywhere`). The owner's notice is
    filed in the project of the first attachment that is not isolated; `by.project` names it
    for an instance with one attachment and is null for one in several."""

    def action(conn: Connection) -> idempotency.Outcome:
        agent_id = str(caller.agent_id)
        targets, single = attached.every(conn, caller, None)
        here = targets[0]
        agent = conn.execute(select(t.agent_profile).where(t.agent_profile.c.id == agent_id)).one()
        by = memory.SoulAuthor(
            "agent",
            agent_id,
            instance=caller.instance,
            project_id=str(here.project_id) if single else None,
            session_id=caller.session_id,
        )
        view = memory.write_soul(
            conn,
            agent,
            body.markdown,
            by,
            None,
            caller,
            base_version=body.base_version,
            notice=memory.NoticeFrom(str(here.project_id), here.membership_id),
        )
        return idempotency.Outcome(200, "soul", f"{agent_id}@{view['version']}", view)

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/me/soul/proposals")
def propose_soul(body: SoulProposalIn, request: Request, caller: AgentCaller) -> JSONResponse:
    """Superseded by `PUT /me/soul`; served unchanged until v2 (§19.1, §1.6). A NUL or a lone
    surrogate, which answered 500, is refused as the soul's writes refuse it."""
    memory.check_soul_text(body.markdown)
    if memory.size(body.markdown) > memory.SOUL_MAX:
        raise invalid({"markdown": "too_long"}, "a soul is at most 8 KiB")

    def action(conn: Connection) -> idempotency.Outcome:
        # The soul is the profile's, but its consent request is filed in one project: the one
        # named, or the instance's only one; with several, `project: required` (§6.17).
        here = in_attachment(caller, attached.one(conn, caller, body.project))
        mine = membership(conn, here, namespace.name_of(conn, str(here.project_id)))
        agent_id = str(caller.agent_id)
        request_id = file_personal(
            conn,
            mine,
            here,
            agent_id,
            "consent",
            "May my soul read like this?",
            body.reason,
            proposal=memory.propose_soul(conn, agent_id, body.markdown),
        )
        return idempotency.Outcome(
            202, "proposal_request", request_id, _load_proposal(conn, request_id)
        )

    return idempotency.run(engine_of(request), request, caller, action)


# --- team, role and community memory (§19.2) -----------------------------------------------------


def _team(conn: Connection, mine: Membership, member_id: str) -> Any:
    team = member_row_or_removed(conn, mine.project.id, member_id)
    if team.agent_id is None:
        raise invalid({"member_id": "not_an_agent"}, "team memory belongs to an agent's membership")
    if not memory.reads_team(conn, mine, team):  # a team the caller cannot read: none (§1.3)
        raise not_found()
    return team


def _matches(row: Any, q: str) -> bool:
    needle = q.casefold()
    return needle in (row.text or "").casefold() or any(needle in tag for tag in row.tags or [])


def _role(mine: Membership, name: str) -> str:
    if not memory.reads_role(mine, name):
        raise not_found()
    return name


@router.get("/projects/{owner}/{slug}/memory")
def list_memory(
    slug: str,
    request: Request,
    caller: AnyCaller,
    store: Literal["team", "role", "community"] | None = None,
    member_id: str | None = None,
    role: str | None = Query(default=None, max_length=24),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    deleted: bool = False,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        c = t.memory_entry.c
        query = select(t.memory_entry).where(c.project_id == mine.project.id)
        if role is not None and store != "role":
            raise invalid({"role": "role_only"}, "role names a role memory store")
        if member_id is not None:
            if store in ("role", "community"):
                raise invalid({"member_id": "team_only"}, "member_id names a team")
            query = query.where(c.team_membership == _team(conn, mine, member_id).id)
        elif store == "team":
            query = query.where(memory.readable_teams(mine))
        elif store == "community":
            query = query.where(c.store == "community")
        elif store == "role":
            query = query.where(c.store == "role", c.role == _role(mine, role or mine.role))
        else:
            query = query.where(
                or_(
                    c.store == "community", memory.readable_teams(mine), memory.readable_roles(mine)
                )
            )
        if not deleted:
            query = query.where(c.deleted_at.is_(None))
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor)
            query = query.where(
                or_(c.created_at < after_at, and_(c.created_at == after_at, c.id < after_id))
            )
        query = query.order_by(c.created_at.desc(), c.id.desc())
        if q is None:
            rows = conn.execute(query.limit(limit + 1)).all()
        else:
            # A substring of the text or a tag, matched here (context/memory.md): the live
            # text is capped at 64 KiB a store; with `deleted=true` the tombstones add rows.
            rows = [r for r in conn.execute(query).all() if _matches(r, q)][: limit + 1]
        page = rows[:limit]
        next_cursor = paging.cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
        items = memory.entry_views(conn, page)
        return JSONResponse({"items": items, "next_cursor": next_cursor})


@router.post("/projects/{owner}/{slug}/memory")
def post_memory(slug: str, body: EntryIn, request: Request, caller: AnyCaller) -> JSONResponse:
    if not body.text.strip():
        raise invalid({"text": "blank"}, "an entry needs text")
    if body.role is not None and body.store != "role":
        raise invalid({"role": "role_only"}, "role names a role memory store")

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        if mine.trust == "guest":  # writes no memory at all, its own team's included (§2.3)
            raise forbidden("tasks:write", "a guest writes no memory")
        memory.refuse_outside_write(mine)  # nor does an outsider's agent (§2.3 "Outside")
        if body.store == "team":
            if mine.kind != "agent":
                raise forbidden(message="team memory is written by the team's agents")
        elif body.store == "role":
            memory.refuse_role_change(mine)  # an outsider's agent writes none (§2.3 "Outside")
            if body.role is not None and not memory.role_admin(mine):
                raise forbidden(message="only an owner or admin may choose a role memory store")
            _role(mine, body.role or mine.role)
            if project_roles.base_of(mine.project, body.role or mine.role) is None:
                raise invalid({"role": "unknown"})
        elif mine.kind == "agent":
            return _propose_community(conn, mine, caller, body)
        else:
            mine.require("project:admin")
        entry_id = memory.add_entry(
            conn,
            mine.project.id,
            memory.Writer.of(mine, caller),
            caller.actor(mine.id),
            body.store,
            body.text,
            body.tags,
            role=(body.role or mine.role) if body.store == "role" else None,
        )
        return idempotency.Outcome(201, "memory", entry_id, memory.load_entry(conn, entry_id))

    return idempotency.run(engine_of(request), request, caller, action)


def _load_proposal(conn: Connection, request_id: str) -> dict[str, Any]:
    """A replayed proposal answers as the first time: the request with its proposal."""
    row = conn.execute(select(t.request).where(t.request.c.id == request_id)).one()
    return request_view(conn, row, with_proposal=True)


idempotency.register("proposal_request", idempotency.plain(_load_proposal), may_see_request)


def _propose_community(
    conn: Connection, mine: Membership, caller: Caller, body: EntryIn
) -> idempotency.Outcome:
    """An agent's community entry is a `consent` request to `owner` carrying the entry
    (§19.2); a human with `project:admin` confirms it and the go stores it."""
    if memory.size(body.text) > memory.ENTRY_MAX:  # refused now, not at the go
        raise invalid({"text": "too_long"}, "an entry is at most 2 KiB")
    request_id = file_consent(
        conn,
        mine,
        caller,
        "Add an entry to the community memory",
        "An agent proposes the entry in `memory_proposal` for the community memory. "
        "A project admin's go stores it with the agent as its author.",
        proposal=memory.proposal(body.text, body.tags),
    )
    # The asker's own answer, as its `GET …/requests/{id}` shows the request (§19.2).
    view = _load_proposal(conn, request_id)
    return idempotency.Outcome(202, "proposal_request", request_id, view)


@router.delete("/projects/{owner}/{slug}/memory/{entry_id}")
def delete_memory(
    slug: str,
    entry_id: str,
    request: Request,
    caller: AnyCaller,
    body: Annotated[DeleteIn | None, Body()] = None,
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        if access.reads_from_outside(mine):
            raise not_found()  # it reads no memory of the project, so no entry is there for it
        row = conn.execute(
            select(t.memory_entry).where(
                t.memory_entry.c.id == entry_id, t.memory_entry.c.project_id == mine.project.id
            )
        ).first()
        if row is None:
            raise not_found()
        if row.store == "team":
            # Readable first: refusing another team's agent with `humans_only` would tell
            # it that the entry exists (§1.3). An agent reads its own team only, so this
            # is also what keeps an admin agent from deleting another team's memory.
            if not memory.reads_team(conn, mine, memory.member(conn, row.team_membership)):
                raise not_found()
            if mine.trust == "guest":
                raise forbidden("tasks:write", "a guest writes no memory")
        elif row.store == "role":
            if not memory.reads_role(mine, row.role):
                raise not_found()
            memory.refuse_role_change(mine)  # a guest and an outsider's agent delete none
        elif mine.kind == "agent":
            raise humans_only("agents never delete community memory; propose a replacement")
        else:
            mine.require("project:admin")
        row = memory.delete_entry(conn, row, mine, caller, body.reason if body else None)
        return idempotency.Outcome(200, "memory", entry_id, memory.entry_view(conn, row))

    return idempotency.run(engine_of(request), request, caller, action)
