"""`GET /projects/{owner}/{slug}/limits` (docs/api.md §6.31): every limit a project holds, in
one answer for the dashboard's "Limits" view.

Each value carries its quota details but `name`, `scope` and `max`, and `editable`: whether
the caller sets it. `ceiling.value` only to those who set the value. `max_open_claims` is not
here yet: the hub has no claim limit (tsk-ybc2ma72dzvq).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, select

from maity_hub import ceilings, instances, namespace
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.chunks import chunks
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.member_agents import agents_held
from maity_hub.namespace import ProjectRoute
from maity_hub.views import ts

router = APIRouter(route_class=ProjectRoute)


def _value(
    limit: ceilings.Limit,
    count: int,
    full: str,
    *,
    editable: bool,
    member_id: str | None = None,
) -> dict[str, Any]:
    """The quota details of `limit` (`ceilings.details`) but `name`, `max` and the scope, which
    the value's place in the answer says, and `editable`; the ceiling's value only when the
    caller sets the value."""
    quota = ceilings.details(limit, count, full, sees_ceiling=editable, member_id=member_id)
    return {
        **{key: quota[key] for key in ("limit", "source", "count", "ceiling")},
        "editable": editable,
        "raise": quota["raise"],
    }


def _owner_of_caller(conn: Connection, mine: Membership) -> str:
    """The human whose agents `member_agents_max` counts: the caller, or an agent's owner."""
    if mine.kind == "human":
        return mine.principal_id
    owner: str = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == mine.principal_id)
    ).scalar_one()
    return owner


def _agent_rows(conn: Connection, mine: Membership) -> list[Any]:
    """The agent memberships the caller reads: an agent its own; a human with
    `credentials:admin` every one; any other human those of the profiles they own."""
    m, a = t.membership.c, t.agent_profile.c
    query = (
        select(t.membership, a.handle, a.owner_id.label("profile_owner"))
        .join(t.agent_profile, a.id == m.agent_id)
        .where(m.project_id == mine.project.id, m.active.is_(True))
        .order_by(a.handle, m.agent_id)
    )
    if mine.kind == "agent":
        query = query.where(m.agent_id == mine.principal_id)
    elif not mine.may("credentials:admin"):
        query = query.where(a.owner_id == mine.principal_id)
    return list(conn.execute(query).all())


def _never_listened(conn: Connection, membership_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """By membership: active instances whose credential never opened a session (`resumed_at`
    null, §10), whatever `last_seen_at` says, oldest first."""
    a, c = t.instance_attachment.c, t.credential.c
    found: dict[int, list[dict[str, Any]]] = {}
    for ids in chunks(membership_ids):
        rows = conn.execute(
            select(a.membership_id, c.id, c.instance, c.created_at)
            .select_from(instances.credential_join())
            .where(a.membership_id.in_(ids), instances.attached_now(), c.resumed_at.is_(None))
            .order_by(c.created_at, c.id)
        ).all()
        for r in rows:
            found.setdefault(r.membership_id, []).append(
                {"credential_id": r.id, "instance": r.instance, "created_at": ts(r.created_at)}
            )
    return found


def _agents(conn: Connection, mine: Membership, full: str) -> list[dict[str, Any]]:
    """One row per agent membership the caller reads, in a fixed number of statements: the
    project's `max_instances` override and the profile owners' account overrides, the
    instances held and the never-listened credentials each read once for all rows."""
    rows = _agent_rows(conn, mine)
    if not rows:
        return []
    name = "max_instances"
    on_project = ceilings.overrides(conn, project_id=mine.project.id, name=name)
    on_accounts = (
        {}
        if name in on_project  # the project's override comes first for every agent
        else ceilings.account_overrides(conn, {row.profile_owner for row in rows}, name)
    )
    ids = [row.id for row in rows]
    held = pl.instances_held_by(conn, ids)
    never = _never_listened(conn, ids)
    found = []
    for row in rows:
        cap = ceilings.of_rows(name, on_project, on_accounts.get(row.profile_owner, {}))
        limit = ceilings.limit_of(name, cap, row.max_instances)
        owner = mine.kind == "human" and mine.principal_id == row.profile_owner
        found.append(
            {
                "member": row.agent_id,
                "handle": row.handle,
                "max_instances": _value(
                    limit, held.get(row.id, 0), full, editable=owner, member_id=row.agent_id
                ),
                "never_listened": never.get(row.id, []),
            }
        )
    return found


def _runners(conn: Connection, mine: Membership) -> list[dict[str, Any]]:
    """The attached runners, as `GET …/runners` shows them to the caller (§15.4): numbers
    and targets to those who see `capabilities` there and to the runner's owner."""
    sees = mine.may("members:admin") or mine.may("agents:propose")
    rows = conn.execute(
        select(t.runner)
        .join(t.runner_attachment, t.runner_attachment.c.runner_id == t.runner.c.id)
        .where(
            t.runner_attachment.c.project_id == mine.project.id,
            t.runner_attachment.c.active.is_(True),
        )
        .order_by(t.runner.c.name, t.runner.c.id)
    ).all()
    found = []
    for runner in rows:
        shown = sees or runner.owner_id == mine.principal_id
        capabilities = runner.capabilities if isinstance(runner.capabilities, dict) else None
        if not shown or capabilities is None:
            found.append(
                {
                    "id": runner.id,
                    "name": runner.name,
                    "max_agents": None,
                    "running": None,
                    "targets": [],
                }
            )
            continue
        found.append(
            {
                "id": runner.id,
                "name": runner.name,
                "max_agents": capabilities.get("max_agents"),
                "running": capabilities.get("running"),
                "targets": [
                    {
                        "name": target.get("name"),
                        "max_agents": target.get("max_agents"),
                        "running": target.get("running"),
                    }
                    for target in capabilities.get("targets") or []
                    if isinstance(target, dict)
                ],
            }
        )
    return found


@router.get("/projects/{owner}/{slug}/limits")
def project_limits(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        project = mine.project
        full = namespace.full_name(conn, project)
        setter = mine.kind == "human" and mine.may("project:admin")
        placements = ceilings.resolve(conn, "max_placements", project, project.max_placements)
        member_agents = ceilings.resolve(
            conn, "member_agents_max", project, project.member_agents_max
        )
        answer: dict[str, Any] = {
            "project": {
                "max_placements": _value(
                    placements, pl.active_count(conn, project.id), full, editable=setter
                ),
                "member_agents_max": _value(
                    member_agents,
                    len(agents_held(conn, project.id, _owner_of_caller(conn, mine))),
                    full,
                    editable=setter,
                ),
            },
            "agents": _agents(conn, mine, full),
        }
        if mine.kind == "human" or mine.may("agents:propose"):
            answer["runners"] = _runners(conn, mine)
        return JSONResponse(answer)
