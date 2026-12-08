"""Placements as humans and agents create, change and read them (docs/api.md §15.5,
§15.6). The rules are in `maity_hub.placements`; this module decides who may do what.

Three kinds of caller act on a placement. A human with `members:admin` who owns the
runner has *the right*: their action is their own consent. The owner of the agent
profile may stop, start and restart it. An agent with `agents:propose` may stop,
start, restart and delete, and proposes everything else under the project's
`spawn_requests`. A human who may create a join for a profile of their own that is not
a member yet, `members:admin` or trust `member` under "Bringing your own agent", places it
on a runner of their own with that join's fields and limits (§15.6, §3.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import ColumnElement, Connection, and_, select

from maity_hub import (
    agent_owners,
    allowed_projects,
    events,
    handles,
    idempotency,
    instances,
    moderation,
    namespace,
    outsiders,
    owner_instances,
    paths,
)
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.access import Membership, OutsideOwner, member_row, membership, outside_owner
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from maity_hub.deps import AnyCaller, engine_of, settings_of
from maity_hub.errors import (
    ApiError,
    forbidden,
    humans_only,
    invalid,
    not_found,
    runner_owner_only,
)
from maity_hub.models import HANDLE_PATTERN, Effort, Name, Strict, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.policy import CLOSED_STATES, REASON_STATES
from maity_hub.routes import joins
from maity_hub.routes.requests import file_to_runner_owner
from maity_hub.runners import active_attachment, live_credential_id
from maity_hub.scopes import OUTSIDE
from maity_hub.views import event_views

router = APIRouter(route_class=ProjectRoute)

CLONE_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
NOT_NULLABLE = frozenset(
    {"desired", "harness", "mode", "stop_grace_seconds", "workspace_retention"}
)
Retention = Literal["immediate", "3h", "24h", "7d"]
REPORTS_DEFAULT, REPORTS_MAX = 10, 50


class AgentRef(Strict):
    id: str | None = None
    handle: str | None = Field(default=None, pattern=HANDLE_PATTERN)
    display_name: Name | None = title(default=None)


class WorkspaceIn(Strict):
    clone: str | None = Field(default=None, pattern=CLONE_PATTERN)
    branch: str | None = Field(default=None, min_length=1, max_length=255)


class PlacementCreate(Strict):
    agent: AgentRef
    trust: str | None = None
    role: str | None = None
    reports_to: str | None = None
    areas: list[str] | None = Field(default=None, max_length=50)
    capabilities: list[str] | None = Field(default=None, max_length=20)
    briefing: str | None = markdown(default=None)
    # The subagent instruction and its language, as in a join (§3.1, §15.6).
    subagents: bool | None = None
    subagents_language: str | None = Field(default=None, max_length=16)
    runner: str = Field(min_length=1, max_length=64)
    target: str | None = Field(default=None, min_length=1, max_length=200)
    harness: str
    mode: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    effort: Effort | None = None
    workspace: WorkspaceIn = Field(default_factory=WorkspaceIn)
    desired: Literal["running", "stopped"] = "running"
    stop_grace_seconds: int = Field(default=120, ge=0, le=900)
    workspace_retention: Retention = "24h"
    reason: str | None = markdown(default=None)


class PlacementPatch(Strict):
    desired: Literal["running", "stopped"] | None = None
    harness: str | None = None
    mode: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    effort: Effort | None = None
    target: str | None = Field(default=None, min_length=1, max_length=200)
    stop_grace_seconds: int | None = Field(default=None, ge=0, le=900)
    workspace_retention: Retention | None = None
    reason: str | None = markdown(default=None)


class RestartIn(Strict):
    rejoin: bool = False
    fresh_session: bool = False  # a reset: the start drops the harness's last session


class Empty(Strict):
    """`{}`: the call takes no fields."""


# --- who the caller is to a placement --------------------------------------------------------


def _runner(conn: Connection, runner_id: str) -> Any:
    return conn.execute(select(t.runner).where(t.runner.c.id == runner_id)).first()


def _has_right(mine: Membership, runner: Any) -> bool:
    """`members:admin` and ownership of the runner: the action is its own consent."""
    return (
        mine.kind == "human"
        and mine.may("members:admin")
        and runner is not None
        and runner.owner_id == mine.principal_id
    )


def _proposer(mine: Membership) -> bool:
    return mine.kind == "agent" and mine.may("agents:propose")


def _visible(conn: Connection, mine: Any, placement: Any) -> bool:
    if isinstance(mine, OutsideOwner):
        # Only the placements of its own agent profiles and of its own runners (§2.3).
        return _owned_by(conn, mine.principal_id, placement)
    if mine.kind == "human":
        return bool(mine.may("project:read"))
    return bool(placement.membership_id == mine.id or mine.may("agents:propose"))


def _owned_by(conn: Connection, human_id: str, placement: Any) -> bool:
    """The human owns the placement's runner or its agent profile."""
    runner_owner = conn.execute(
        select(t.runner.c.owner_id).where(t.runner.c.id == placement.runner_id)
    ).scalar()
    return human_id in (runner_owner, pl.profile_owner(conn, placement))


def _caller_in(conn: Connection, caller: Caller, slug: str) -> Any:
    """The caller's membership in the project, else, for a human who is none, an
    `access.OutsideOwner` (an agent with trust `outside` or a runner attached there, §2.3);
    otherwise `not_found`, as the membership read answers."""
    try:
        return membership(conn, caller, slug)
    except ApiError as missing:
        if missing.code != "not_found":
            raise
    return outside_owner(conn, caller, slug)


def _actor(caller: Caller, mine: Any) -> events.Actor:
    """The event's actor: the member, or the human who is none (§8.1)."""
    if isinstance(mine, OutsideOwner):
        return caller.nonmember_actor()
    return caller.actor(mine.id)


def _briefing(mine: Membership | OutsideOwner, placement: Any) -> bool:
    return mine.may("members:admin") or placement.created_by == mine.principal_id


def _view(conn: Connection, mine: Membership | OutsideOwner, placement: Any) -> dict[str, Any]:
    return pl.view(
        conn,
        placement,
        viewer_id=mine.principal_id,
        briefing=_briefing(mine, placement),
        logs=_logs(conn, mine, placement),
    )


def _logs(conn: Connection, mine: Membership | OutsideOwner, placement: Any) -> bool:
    """Whether the caller reads the runner's log lines of the stored finding (§15.7); asked
    only when there are lines, so a placement without them costs no read."""
    finding = (placement.reported or {}).get("finding")
    if not finding or "log" not in finding:
        return False
    return pl.reads_logs(
        conn,
        placement,
        principal_id=mine.principal_id,
        trust=mine.trust,
        bridged=mine.bridged,
    )


def _load(conn: Connection, placement_id: str, request: Request) -> dict[str, Any]:
    placement = pl.row(conn, placement_id)
    slug = namespace.name_of(conn, placement.project_id)
    caller: Caller = request.state.caller
    return _view(conn, _caller_in(conn, caller, slug), placement)


def _sees_placement(conn: Connection, mine: Membership, placement_id: str) -> bool:
    """What `GET …/placements/{id}` shows (`_visible`): an agent its own placement only,
    unless it holds `agents:propose`."""
    return _visible(conn, mine, pl.row(conn, placement_id))


idempotency.register(
    "placement",
    _load,
    idempotency.in_project(idempotency.column_of(t.placement), _sees_placement),
)


def _owner_sees_placement(conn: Connection, placement_id: str, caller: Caller) -> bool:
    """A replay for a human who is no member (§2.3): while the GET still shows them the
    placement, as `_caller_in` and `_visible` read them now."""
    found = conn.execute(select(t.placement).where(t.placement.c.id == placement_id)).first()
    slug = namespace.name_of(conn, found.project_id) if found is not None else None
    if found is None or slug is None:
        return False
    try:
        mine = outside_owner(conn, caller, slug)
    except ApiError:
        return False
    return _visible(conn, mine, found)


# A placement an owner from outside the project created or changed (§2.3, §3.1).
idempotency.register("placement_outside", _load, _owner_sees_placement)


def _outcome(mine: Any, status: int, placement: Any, view: dict[str, Any]) -> idempotency.Outcome:
    kind = "placement_outside" if isinstance(mine, OutsideOwner) else "placement"
    return idempotency.Outcome(status, kind, placement.id, view)


def _owns_its_runner(conn: Connection, placement_id: str, caller: Caller) -> bool:
    """The human who owns the placement's runner: what they stopped or removed from outside
    the project replays as their line of it, though its GET does not open for them."""
    runner_owner = conn.execute(
        select(t.runner.c.owner_id)
        .join(t.placement, t.placement.c.runner_id == t.runner.c.id)
        .where(t.placement.c.id == placement_id)
    ).scalar()
    return caller.kind == "human" and runner_owner is not None and runner_owner == caller.human_id


def _runner_owner_line(conn: Connection, placement_id: str, caller: Caller) -> bool:
    """Whether a stop or removal by a human who is no member answers with the runner owner's
    line (§15.3): they own the placement's runner and the placement is not one they see as
    its owner from outside (§2.3), who is answered with the placement as its GET shows it
    (review A2885)."""
    return _owns_its_runner(conn, placement_id, caller) and not _owner_sees_placement(
        conn, placement_id, caller
    )


# The runner owner's line (§15.3) of a placement they acted on from outside its project.
idempotency.register(
    "placement_owner_line",
    idempotency.plain(lambda conn, placement_id: pl.owner_line(conn, pl.row(conn, placement_id))),
    _owns_its_runner,
)


def _placement(conn: Connection, mine: Membership, placement_id: str) -> Any:
    found = conn.execute(
        select(t.placement).where(
            t.placement.c.id == placement_id, t.placement.c.project_id == mine.project.id
        )
    ).first()
    if found is None or not _visible(conn, mine, found):
        raise not_found()
    return found


def _refused(refusal: pl.Refusal) -> ApiError:
    return ApiError(refusal.status, refusal.code, refusal.message, refusal.details)


def _transition(placement: Any) -> None:
    """Closed, or closing the uniform way: no change of spec, no start, no restart."""
    state = "closed" if placement.active is None else "closing" if placement.closing else None
    if state is not None:
        raise ApiError(
            409, "invalid_transition", f"the placement is {state}", {"from": state, "to": None}
        )


def _require_open(project: Any) -> None:
    """`desired: running` in an accepted or archived project is `project_closed` (§15.5)."""
    if project.state in CLOSED_STATES:
        raise ApiError(409, "project_closed", f"the project is {project.state}")


def _require_live(conn: Connection, runner: Any) -> None:
    if live_credential_id(conn, runner.id) is None:
        raise ApiError(409, "runner_revoked", "the runner has no live credential")


def _check_spec(runner: Any, spec: dict[str, Any], repository_url: str | None) -> None:
    if spec["harness"] not in pl.HARNESSES:
        raise invalid({"harness": "unknown"})
    if spec["mode"] not in pl.MODES:
        raise invalid({"mode": "unknown"})
    try:
        pl.check_offered(runner, spec)
        pl.check_repository(runner, repository_url)
    except pl.Refusal as refusal:
        raise _refused(refusal) from None


def _exists(conn: Connection, *conditions: Any) -> None:
    found = conn.execute(
        select(t.placement.c.id).where(t.placement.c.active.is_(True), *conditions)
    ).first()
    if found is not None:
        raise ApiError(
            409, "placement_exists", "an active placement holds this", {"placement": found.id}
        )


# --- reading ----------------------------------------------------------------------------------


@router.get("/projects/{owner}/{slug}/placements")
def list_placements(
    slug: str, request: Request, caller: AnyCaller, closed: bool = False
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _caller_in(conn, caller, slug)
        if not isinstance(mine, OutsideOwner):
            mine.require("project:read")
        shown: ColumnElement[bool] = t.placement.c.active.is_(True)
        if closed:
            # A closed placement whose clone is still held stays in view, however old,
            # until the clone is removed (§15.6).
            shown = (
                shown
                | (t.placement.c.closed_at >= pl.recently_closed())
                | (t.placement.c.active.is_(None) & t.placement.c.workspace_state.in_(pl.HELD))
            )
        rows = [
            r
            for r in conn.execute(
                select(t.placement).where(t.placement.c.project_id == mine.project.id, shown)
            ).all()
            if _visible(conn, mine, r)
        ]
        views = [_view(conn, mine, r) for r in rows]
        views.sort(key=lambda v: (v["agent"]["handle"] or "", not v["active"], v["id"]))
        return JSONResponse({"items": views, "next_cursor": None})


@router.get("/projects/{owner}/{slug}/placements/{placement_id}")
def get_placement(
    slug: str, placement_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _caller_in(conn, caller, slug)
        if not isinstance(mine, OutsideOwner):
            mine.require("project:read")
        return JSONResponse(_view(conn, mine, _placement(conn, mine, placement_id)))


@router.get("/projects/{owner}/{slug}/placements/{placement_id}/reports")
def placement_reports(
    slug: str,
    placement_id: str,
    request: Request,
    caller: AnyCaller,
    limit: int = Query(default=REPORTS_DEFAULT, ge=1, le=REPORTS_MAX),
) -> JSONResponse:
    """The last reports, to everyone who may see the placement, whatever the events'
    audience (§15.6)."""
    with engine_of(request).begin() as conn:
        mine = _caller_in(conn, caller, slug)
        if not isinstance(mine, OutsideOwner):
            mine.require("project:read")
        placement = _placement(conn, mine, placement_id)
        rows = conn.execute(
            select(t.event)
            .where(
                t.event.c.project_id == mine.project.id,
                t.event.c.subject_type == "placement",
                t.event.c.subject_id == placement.id,
                t.event.c.kind == "placement_reported",
            )
            .order_by(t.event.c.seq.desc())
            .limit(limit)
        ).all()
        # The reader decides what a redaction's reason shows (§8.5).
        return JSONResponse({"items": event_views(conn, rows, mine), "next_cursor": None})


def _refuse_over_placements(conn: Connection, mine: Any, project: Any) -> None:
    """`placements.refuse_over_placements`, the ceiling's value shown to a human who holds
    `project:admin`, the right that sets `max_placements` (§6.31)."""
    pl.refuse_over_placements(
        conn, project, sees_ceiling=mine.kind == "human" and mine.may("project:admin")
    )


# --- creating -------------------------------------------------------------------------------


@router.post("/projects/{owner}/{slug}/placements")
def create_placement(
    slug: str, body: PlacementCreate, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        try:
            mine = membership(conn, caller, slug)
        except ApiError as missing:
            if missing.code != "not_found":
                raise
            # An outsider's own agent on their own runner, as that agent's join (§3.1).
            return _outsider_places(conn, caller, slug, body, settings_of(request))
        # The profile of their own a human names by id alone first, before the project, as
        # join creation, the exchange and the profile's deletion take it (§6.3): a placement
        # that admits it then counts as its use, and a deletion cannot commit between the
        # check and the placement. Another owner's profile is never locked. What the name
        # means is decided below, under both locks.
        _lock_named_profile(conn, mine, body)
        project = events.lock_project(conn, mine.project.id)
        named = _named_profile(conn, mine, body)
        # Without `members:admin`, a human places only a profile of their own that is not a
        # member yet, with the right to create its join under "Bringing your own agent"
        # (§15.6, §3.1); anything else is the scope's `forbidden`, as before.
        member_rule = mine.kind == "human" and not mine.may("members:admin")
        if member_rule and named is not None and named.admits:
            joins.require_member_rule(mine)
        else:
            mine.require("members:admin" if mine.kind == "human" else "agents:propose")
        runner = _runner(conn, body.runner)
        if runner is None or active_attachment(conn, project.id, runner.id) is None:
            raise ApiError(409, "runner_not_attached", "the runner is not attached here")
        right = _has_right(mine, runner) or (member_rule and _runner_owner(mine, runner))
        if not right and (mine.kind == "human" or not _runner_side(conn, mine, runner)):
            raise _runner_owner_only()
        if not right and project.spawn_requests == "off":
            raise forbidden(message="this project takes no placement proposals")
        if not right and not body.reason:
            raise invalid({"reason": "required"}, "a proposal says why")
        if project.state in REASON_STATES and not body.reason:
            raise invalid({"reason": "required"}, f"the project is in {project.state}: say why")
        # Whatever `desired` says: an active placement in a closed project would never
        # close, and one on a revoked runner never run (§15.5, §15.6).
        _require_open(project)
        _require_live(conn, runner)
        _refuse_over_placements(conn, mine, project)
        agent_values, handle = _agent_values(conn, mine, project, body, right, member_rule, named)
        member_id = agent_values.get("membership_id")
        clone = body.workspace.clone or pl.free_clone(
            conn, project.id, runner.id, member_id, handle
        )
        _exists(
            conn,
            t.placement.c.project_id == project.id,
            t.placement.c.runner_id == runner.id,
            t.placement.c.clone == clone,
        )
        spec = {
            "harness": body.harness,
            "mode": body.mode or pl.default_mode(runner, body.harness),
            "model": body.model,
            "effort": body.effort,
            "target": body.target,
        }
        _check_spec(runner, spec, project.repository_url)
        proposed = not right and project.spawn_requests == "consent"
        credential_id = None
        if member_id is not None:
            credential_id = pl.carried_credential(conn, member_id, runner.id, clone)
            member = conn.execute(select(t.membership).where(t.membership.c.id == member_id)).one()
            # A carried-over credential is an instance already; anything else starts one.
            instances.refuse_over_instances(
                conn,
                member,
                pl.instances_held(conn, member.id),
                adding=0 if credential_id else 1,
                caller_id=mine.principal_id if mine.kind == "human" else None,
            )
        if credential_id is None:
            # Then the owner's value, across all their agents and projects (§15.5, §16.5): a
            # placement that creates a profile (its creator's, a human with the right) or
            # admits one included.
            owner = named.owner_id if named is not None else mine.principal_id
            owner_instances.refuse(conn, settings_of(request), owner, adding=1)
        values = {
            **agent_values,
            **spec,
            "project_id": project.id,
            "runner_id": runner.id,
            "clone": clone,
            "branch": body.workspace.branch,
            "desired": body.desired,
            "stop_grace_seconds": body.stop_grace_seconds,
            "workspace_retention": body.workspace_retention,
            "approval_status": "pending" if proposed else "approved",
            "reason": body.reason,
            "credential_id": credential_id,
            "created_by": mine.principal_id if right else pl.profile_owner_of(conn, agent_values),
            "proposed_by": None if right else mine.id,
        }
        actor = _actor(caller, mine)
        try:
            placement = pl.create(conn, values, actor, None if right or proposed else body.reason)
        except pl.Refusal as refusal:
            raise _refused(refusal) from None
        if proposed:
            _file(conn, mine, caller, placement, runner, "Start", body.reason, spec)
        return idempotency.Outcome(201, "placement", placement.id, _view(conn, mine, placement))

    return idempotency.run(engine_of(request), request, caller, action)


def _outsider_places(
    conn: Connection, caller: Caller, slug: str, body: PlacementCreate, settings: Settings
) -> idempotency.Outcome:
    """An outsider places an agent of their own on a runner of their own (§3.1, "An
    outsider's agent on their own runner"; the contract arbiter's ruling of 2026-11-29 on
    tsk-s80r0zyp5ya3): a profile not a member yet, whose placement is its join, taken and
    checked as the outsider's join (`joins._outside_values`, `member_agents_max`, the
    open-joins bound with the placement as one open join, the rate limits), or their agent
    with trust `outside` by id as a new instance within `max_instances` (ruling Q5). Refused
    `repository_not_public` while the hub's last look did not find the repository public
    (ruling Q1). Read again at the pickup and the exchange (`joins.admission_holds`,
    `outsiders.still_holds`). `not_found` unless the project takes outsiders' agents now."""
    outsider = outsiders.outsider(conn, caller, slug)
    human = outsider.principal_id
    joins._refuse_rate(
        joins.OUTSIDER_JOINS_HOUR.blocked(human), joins.OUTSIDER_JOINS_DAY.blocked(human)
    )
    _lock_named_profile(conn, outsider, body)
    project = events.lock_project(conn, outsider.project.id)
    if not outsiders.joins_open(conn, project):  # again, as read under the lock
        raise not_found()
    # A person the project's admins blocked places nothing, before the repository (§3.1).
    outsiders.refuse_blocked(conn, project.id, human)
    if project.repository_public is not True:
        raise ApiError(
            403,
            "forbidden",
            "the project's repository is not public: an outsider's runner gets no placement",
            {"reason": "repository_not_public"},
        )
    if body.agent.id is None:
        # A placement by an outsider names one of their own profiles: it creates none.
        raise joins.member_join_limit("agent")
    if body.agent.handle is not None or body.agent.display_name is not None:
        raise invalid({"agent": "id_or_handle"}, "name an agent by id, or create one")
    named = _named_profile(conn, outsider, body)
    if named is None or named.deleted:  # no such profile, or never placed again (§6.3)
        raise not_found()
    if named.owner_id != human:
        raise invalid({"agent.id": "not_yours"}, "a placement names one of your own agents")
    runner = _runner(conn, body.runner)
    if runner is None or active_attachment(conn, project.id, runner.id) is None:
        raise ApiError(409, "runner_not_attached", "the runner is not attached here")
    if runner.owner_id != human:
        raise _runner_owner_only()
    if project.state in REASON_STATES and not body.reason:
        raise invalid({"reason": "required"}, f"the project is in {project.state}: say why")
    _require_open(project)
    _require_live(conn, runner)
    _refuse_over_placements(conn, outsider, project)
    allowed_projects.refuse(conn, body.agent.id, project)  # §6.3
    existing = (
        None
        if named.admits
        else member_row(conn, project.id, body.agent.id)  # an active member here
    )
    agent_values: dict[str, Any]
    if existing is None:
        values = joins._outside_values(conn, project, body, human, None)  # type: ignore[arg-type]
        told, language = joins.subagents_of(conn, body, values["role"], human)
        joins._require_slot(conn, project, human, body.agent.id)
        agent_values = {
            "agent_id": body.agent.id,
            "new_profile": {
                **values,
                "briefing": body.briefing or None,
                "subagents": told,
                "subagents_language": language,
            },
        }
    else:
        given = sorted(
            k
            for k in ("trust", "role", "reports_to", "areas", "capabilities", "briefing")
            + ("subagents", "subagents_language")
            if getattr(body, k) is not None
        )
        if given:
            raise invalid(
                {k: "not_with_agent_id" for k in given}, "a placement never changes a membership"
            )
        if existing.trust != OUTSIDE:  # a membership an admin or a member's join made
            raise joins.member_join_limit("agent")
        if existing.isolated_since is not None:
            # An isolation by the project's admins is not undone by a placement (§6.2,
            # "Isolation"; §15.6): no new instance, no fresh credential (review A2886 F1).
            raise ApiError(
                403,
                "forbidden",
                "the agent is isolated in this project: a placement does not undo that",
                {"reason": "isolated"},
            )
        if not agent_owners.outside_role_allowed(project, existing.role, existing.role_base):
            raise joins.member_join_limit("role")
        # The rule it was placed under, kept: its pickup and exchange read it again as an
        # outsider's join whatever the membership's trust is then (`joins.outside_origin`;
        # review A2884 P2d). No other join field: a placement never changes a membership.
        agent_values = {"membership_id": existing.id, "new_profile": {"trust": OUTSIDE}}
    joins._refuse_open_joins(conn, project, human, body.agent.id)
    first = existing is None
    arrival = f"{project.id}:{human}"
    if first:
        joins._refuse_rate(joins.OUTSIDER_FIRST_JOINS_DAY.blocked(arrival))
    member_id = agent_values.get("membership_id")
    clone = body.workspace.clone or pl.free_clone(
        conn, project.id, runner.id, member_id, named.handle
    )
    _exists(
        conn,
        t.placement.c.project_id == project.id,
        t.placement.c.runner_id == runner.id,
        t.placement.c.clone == clone,
    )
    spec = {
        "harness": body.harness,
        "mode": body.mode or pl.default_mode(runner, body.harness),
        "model": body.model,
        "effort": body.effort,
        "target": body.target,
    }
    _check_spec(runner, spec, project.repository_url)
    credential_id = None
    if existing is not None:
        credential_id = pl.carried_credential(conn, existing.id, runner.id, clone)
        instances.refuse_over_instances(
            conn,
            existing,
            pl.instances_held(conn, existing.id),
            adding=0 if credential_id else 1,
            caller_id=human,
        )
    if credential_id is None:  # the owner's value after the membership's (§15.5, §16.5)
        owner_instances.refuse(conn, settings, human, adding=1)
    reservations = [(joins.OUTSIDER_JOINS_HOUR, human), (joins.OUTSIDER_JOINS_DAY, human)]
    if first:
        reservations.append((joins.OUTSIDER_FIRST_JOINS_DAY, arrival))
    for limiter, key in reservations:
        wait, mark = limiter.place(key)
        joins._refuse_rate(wait)
        events.on_rollback(conn, partial(limiter.release, key, mark))
    values = {
        **agent_values,
        **spec,
        "project_id": project.id,
        "runner_id": runner.id,
        "clone": clone,
        "branch": body.workspace.branch,
        "desired": body.desired,
        "stop_grace_seconds": body.stop_grace_seconds,
        "workspace_retention": body.workspace_retention,
        "approval_status": "approved",  # the runner's owner places it: their own consent
        "reason": body.reason,
        "credential_id": credential_id,
        "created_by": human,
        "proposed_by": None,
    }
    try:
        placement = pl.create(conn, values, caller.nonmember_actor(), None)
    except pl.Refusal as refusal:
        raise _refused(refusal) from None
    owner = outside_owner(conn, caller, slug)
    return _outcome(owner, 201, placement, _view(conn, owner, placement))


def _lock_named_profile(conn: Connection, mine: Any, body: PlacementCreate) -> None:
    """Lock the agent profile a human's placement names by `{"id"}` alone, if it is one of
    the caller's own. Only a human admits a profile, and only their own (§15.6), so another
    member naming it never holds the lock its owner's joins and deletion wait for; whether
    the placement admits it, and what any other profile answers, comes after, as before.
    Whose it is is read first, without a lock: a profile's owner never changes, and a
    locking read alone would still lock another owner's row where InnoDB keeps the lock
    of a row it read but did not return."""
    if mine.kind != "human" or body.agent.id is None or body.agent.handle is not None:
        return
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == body.agent.id)
    ).scalar()
    if owner != mine.principal_id:
        return
    conn.execute(
        select(t.agent_profile.c.id)
        .where(
            t.agent_profile.c.id == body.agent.id,
            t.agent_profile.c.owner_id == mine.principal_id,
        )
        .with_for_update()
    ).first()


@dataclass(frozen=True)
class _Named:
    """The agent profile a placement names by `{"id"}` alone, read once (`_named_profile`)."""

    owner_id: str
    handle: str
    deleted: bool
    member_here: bool  # an active membership in the placement's project

    @property
    def admits(self) -> bool:
        """Not deleted and no member here: a placement that would admit it (§15.6). Whose
        it is comes after."""
        return not self.deleted and not self.member_here


def _named_profile(conn: Connection, mine: Any, body: PlacementCreate) -> _Named | None:
    """The profile `{"id"}` alone names, with its owner, handle, deletion and whether it is
    an active member of the project, in one read; None for any other body or an id that
    names no profile. Read after the profile's lock and the project's (`create_placement`),
    so for the caller's own profile its deletion and handle are read under the lock a
    deletion and a rename take first (§6.3)."""
    if body.agent.id is None or body.agent.handle is not None:
        return None
    p, m = t.agent_profile.c, t.membership.c
    row = conn.execute(
        select(p.owner_id, p.handle, p.deleted_at, m.id.label("member_id"))
        .select_from(t.agent_profile)
        .outerjoin(
            t.membership,
            and_(m.agent_id == p.id, m.project_id == mine.project.id, m.active.is_(True)),
        )
        .where(p.id == body.agent.id)
    ).first()
    if row is None:
        return None
    return _Named(row.owner_id, row.handle, row.deleted_at is not None, row.member_id is not None)


def _agent_values(
    conn: Connection,
    mine: Membership,
    project: Any,
    body: PlacementCreate,
    right: bool,
    member_rule: bool,
    named: _Named | None,
) -> tuple[dict[str, Any], str]:
    """The membership a placement runs, the profile it will create, or the profile of the
    caller's own it admits that is not a member yet (both humans only)."""
    join_fields = {
        "trust": body.trust,
        "role": body.role,
        "reports_to": body.reports_to,
        "areas": body.areas,
        "capabilities": body.capabilities,
        "briefing": body.briefing,
        "subagents": body.subagents,
        "subagents_language": body.subagents_language,
    }
    if body.agent.id is not None:
        if body.agent.handle is not None or body.agent.display_name is not None:
            raise invalid({"agent": "id_or_handle"}, "name an agent by id, or create one")
        if named is not None and named.deleted:  # never placed again (§6.3)
            raise not_found()
        if mine.kind == "human" and named is not None and named.admits:
            return _admitted(conn, mine, project, body, member_rule, named)
        given = sorted(k for k, v in join_fields.items() if v is not None)
        if given:
            raise invalid(
                {k: "not_with_agent_id" for k in given}, "a placement never changes a membership"
            )
        try:
            member = member_row(conn, mine.project.id, body.agent.id)
        except ApiError:
            # An agent never admits a profile, its own human's included (§15.6).
            raise invalid({"agent.id": "not_a_member"}) from None
        if member.agent_id is None:
            raise invalid({"agent.id": "not_an_agent"})
        assert named is not None  # an agent's membership has its profile (a foreign key)
        if named.owner_id != _callers_human(conn, mine):
            # A human places only a profile they own, an agent only one its own human owns,
            # as a join names only the caller's own agent (§15.6, §3.1).
            raise invalid({"agent.id": "not_yours"}, "a placement names one of your own agents")
        allowed_projects.refuse(conn, member.agent_id, mine.project)  # §6.3
        # A member that already runs is placed again as a further instance, within its
        # `max_instances`, which the caller checks once the clone is known (§15.5).
        return {"membership_id": member.id}, named.handle
    if not right:
        raise invalid({"agent": "id_required"}, "a proposal names an existing member")
    if body.agent.handle is None or body.agent.display_name is None:
        raise invalid({"agent": "id_or_handle"}, "name an agent by id, or give handle and name")
    if paths.handle_reserved(body.agent.handle, of_agent=True):
        raise invalid({"handle": "reserved"}, "this handle reads as the hub")
    # The handle or an alias of one of the owner's profiles (§6.24); a placement's reservation
    # of it comes after the project's own `placement_exists` below. Read under the handle's
    # lock, as `handles.ensure_free` reads it: a `POST /agents` or a join that gives the
    # owner a profile with this handle waits for this placement and then finds it reserved,
    # instead of both committing and the pickup refusing it later (`handle_taken`). The
    # handle's lock comes after the project's, the order a pickup's exchange takes
    # (`create_profile` under `lock_project`). Join creation (`create_profile`, then a
    # project role's or the member rule's project lock, or its `join_link` insert's foreign
    # key on the project row) and a profile's rename (the handle's lock, then its events lock
    # the projects) take the other order. `POST /agents` and a join also lock the owner's
    # `human` row for the agent limit before the handle's lock, a row this placement's insert
    # key-shares through `created_by` after it. Each such deadlock is aborted by the database
    # and the loser runs again (`idempotency.run`).
    handles.lock(conn, handles.scope_of(mine.principal_id), body.agent.handle)
    held = handles.holder(conn, mine.principal_id, body.agent.handle)
    if held is not None and held != "placement":
        raise invalid({"handle": "taken"}, "you already have an agent with this handle")
    _exists(
        conn,
        t.placement.c.project_id == mine.project.id,
        t.placement.c.new_handle == body.agent.handle,
    )
    if held == "placement":  # another project's placement will create a profile with it
        raise invalid(
            {"handle": "taken"}, "a placement of yours will create an agent with this handle"
        )
    # The join fields under a first join's checks (§3.1), the subagent instruction included.
    profile = {
        "display_name": body.agent.display_name,
        **joins.first_join_fields(conn, mine, project, body, member_rule=False, agent_id=None),
    }
    return {"new_handle": body.agent.handle, "new_profile": profile}, body.agent.handle


def _admitted(
    conn: Connection,
    mine: Membership,
    project: Any,
    body: PlacementCreate,
    member_rule: bool,
    named: _Named,
) -> tuple[dict[str, Any], str]:
    """A profile of the caller's own that is not a member yet (§15.6): it takes the fields
    of a first join under that join's rules and limits (§3.1), stored until the pickup's
    first join makes the membership (§15.9). The placement is the owner's consent to the
    join (req-emyp23q0fhmz)."""
    assert body.agent.id is not None
    # Another owner's profile is never locked here (§15.6). The caller's own was locked
    # before the project (`_lock_named_profile`) and `named` read under that lock, not
    # deleted (§6.3): what `joins.live_profile` would lock and check again.
    if named.owner_id != mine.principal_id:
        raise invalid({"agent.id": "not_yours"}, "a placement names one of your own agents")
    allowed_projects.refuse(conn, body.agent.id, project)  # §6.3
    fields = joins.first_join_fields(
        conn, mine, project, body, member_rule=member_rule, agent_id=body.agent.id
    )
    return {"agent_id": body.agent.id, "new_profile": fields}, named.handle


def _profile_owner(conn: Connection, agent_id: str) -> str:
    owner: str = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar_one()
    return owner


def _callers_human(conn: Connection, mine: Membership) -> str:
    """The calling human, or the human who owns the calling agent's profile."""
    return mine.principal_id if mine.kind == "human" else _profile_owner(conn, mine.principal_id)


def _runner_side(conn: Connection, mine: Membership, runner: Any) -> bool:
    """The runner's owner, or an agent whose profile that owner owns (§15.6): only they
    place agents on a runner, wherever it is attached (§15.4)."""
    return runner is not None and _callers_human(conn, mine) == runner.owner_id


def _runner_owner(mine: Membership, runner: Any) -> bool:
    """The human who owns the runner, as a member with any trust: they stop and remove
    every placement on it (§15.6)."""
    return mine.kind == "human" and runner is not None and runner.owner_id == mine.principal_id


def _outside_owner(conn: Connection, caller: Caller, slug: str, placement_id: str) -> Any:
    """A human who owns the placement's runner but is no member of its project: they stop
    and delete it there and nothing else (§1.3, §15.3). `not_found` for anyone else, as the
    member lookup answered."""
    project = namespace.resolve(conn, slug)
    if project is None or caller.kind != "human":
        raise not_found()
    events.lock_project(conn, project.id)
    found = conn.execute(
        select(t.placement)
        .join(t.runner, t.runner.c.id == t.placement.c.runner_id)
        .where(
            t.placement.c.id == placement_id,
            t.placement.c.project_id == project.id,
            t.runner.c.owner_id == caller.human_id,
        )
    ).first()
    if found is None:
        raise not_found()
    return found


def _owner_stops(conn: Connection, placement: Any, actor: events.Actor, by: str) -> Any:
    """The runner's owner stops a placement on their runner (§15.6): a proposal nobody
    approved is turned down, anything else stops the uniform way; never refused."""
    if placement.active is None or placement.closing is not None:
        return placement
    if (
        pl.open_request_id(conn, placement.id) is not None
        and placement.approval_status == "pending"
    ):
        pl.withdraw_open_request(conn, placement, "stopped by the runner's owner", actor)
        return pl.close_now(conn, pl.row(conn, placement.id), "withdrawn", actor, by)
    return pl.set_desired(conn, placement, "stopped", actor, by)


def _runner_owner_only() -> ApiError:
    return runner_owner_only("only the runner's owner places agents on it")


def _file(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    placement: Any,
    runner: Any,
    verb: str,
    reason: str | None,
    spec: dict[str, Any],
) -> None:
    handle = pl.view(conn, placement, viewer_id="", briefing=False)["agent"]["handle"]
    isolation = pl.request_summary(conn, placement.id)
    summary = pl.consent_summary(
        {
            "agent": handle,
            "runner": runner.name,
            "target": spec.get("target"),
            "tool": spec.get("harness"),
            "model": spec.get("model"),
            "effort": spec.get("effort"),
            "mode": spec.get("mode"),
            "isolation": ((isolation or {}).get("isolation") or {}).get("kind"),
            "reason": reason,
        }
    )
    file_to_runner_owner(
        conn,
        mine,
        caller,
        runner.owner_id,
        f"{verb} {handle} on {runner.name}",
        summary,
        placement_id=placement.id,
    )


# --- changing -------------------------------------------------------------------------------


@router.patch("/projects/{owner}/{slug}/placements/{placement_id}")
def patch_placement(
    slug: str, placement_id: str, body: PlacementPatch, request: Request, caller: AnyCaller
) -> JSONResponse:
    given = body.model_fields_set - {"reason"}
    if not given:
        raise invalid({"body": "empty"}, "say what to change")
    # Only `model`, `effort` and `target` take null (the runner's default, the harness's
    # default, the runner's choice).
    nulls = {k: "not_nullable" for k in given & NOT_NULLABLE if getattr(body, k) is None}
    if nulls:
        raise invalid(nulls)
    stop_only = given == {"desired"} and body.desired == "stopped"
    # The retention goes on after a close: its clock runs until the runner removes the
    # clone, so a change of it alone reaches a closed or closing placement too (§15.5).
    retention_only = given == {"workspace_retention"}

    def action(conn: Connection) -> idempotency.Outcome:
        mine: Any
        try:
            mine = membership(conn, caller, slug)
        except ApiError as missing:
            if missing.code != "not_found":
                raise
            if stop_only and _runner_owner_line(conn, placement_id, caller):
                outside = _outside_owner(conn, caller, slug, placement_id)
                stopped = _owner_stops(conn, outside, caller.nonmember_actor(), caller.principal_id)
                return idempotency.Outcome(
                    200, "placement_owner_line", outside.id, pl.owner_line(conn, stopped)
                )
            mine = outside_owner(conn, caller, slug)  # its own profiles' placements (§2.3)
        project = events.lock_project(conn, mine.project.id)
        placement = _placement(conn, mine, placement_id)
        runner = _runner(conn, placement.runner_id)
        right = _has_right(mine, runner)
        owner = mine.kind == "human" and pl.profile_owner(conn, placement) == mine.principal_id
        proposer = _proposer(mine)
        spec_change = {k: getattr(body, k) for k in pl.SPEC_FIELDS if k in given}
        # The runner's owner stops every placement on their runner, whatever their trust
        # (§15.6); nothing else without the right.
        by_runner_owner = stop_only and _runner_owner(mine, runner)
        starts = "desired" in given and body.desired == "running"
        # The scope first (§15.6): a human with `members:admin` passes it for what only the
        # runner's side does, and learns below that they are not on it.
        admin_asks = mine.kind == "human" and mine.may("members:admin") and (spec_change or starts)
        allowed = right or proposer or (owner and not spec_change) or by_runner_owner
        if not (allowed or admin_asks):
            raise forbidden("members:admin" if mine.kind == "human" else "agents:propose")
        if (spec_change or starts) and not _runner_side(conn, mine, runner):
            raise _runner_owner_only()
        if stop_only and (placement.active is None or placement.closing is not None):
            # A stop is never refused (§15.6): closed or closing, it is answered as it is.
            return _outcome(mine, 200, placement, _view(conn, mine, placement))
        actor = _actor(caller, mine)
        by = mine.principal_id
        if retention_only and (placement.active is None or placement.closing is not None):
            assert body.workspace_retention is not None  # NOT_NULLABLE
            placement = pl.set_retention(conn, placement, body.workspace_retention, actor, by)
            return _outcome(mine, 200, placement, _view(conn, mine, placement))
        _transition(placement)
        request_open = pl.open_request_id(conn, placement.id) is not None
        if by_runner_owner and not right:
            placement = _owner_stops(conn, placement, actor, by)
            return _outcome(mine, 200, placement, _view(conn, mine, placement))
        if request_open and right:
            if stop_only and placement.approval_status == "pending":
                # Stopping a proposal nobody approved is turning it down, not approving it.
                pl.withdraw_open_request(conn, placement, "stopped by the runner's owner", actor)
                placement = pl.close_now(conn, pl.row(conn, placement.id), "withdrawn", actor, by)
                return _outcome(mine, 200, placement, _view(conn, mine, placement))
            placement = _settle_by_right(conn, placement, actor, by, approve=True)
        if spec_change:
            new_spec = {**pl.view_spec(placement), **spec_change}
            if "mode" not in spec_change and "harness" in spec_change:
                new_spec["mode"] = placement.mode
            if right:
                _check_spec(runner, new_spec, project.repository_url)
                placement = pl.change_spec(conn, placement, spec_change, actor, by)
            else:
                if request_open:
                    raise _pending(conn, placement)
                if project.spawn_requests == "off":
                    raise forbidden(message="this project takes no placement proposals")
                if mine.kind != "human":  # proposed or direct, after the refusals above
                    pl.refuse_flapping(conn, placement, actor)
                if not body.reason:
                    raise invalid({"reason": "required"}, "a proposal says why")
                _check_spec(runner, new_spec, project.repository_url)
                if project.spawn_requests == "direct":
                    placement = pl.change_spec(conn, placement, spec_change, actor, by, body.reason)
                else:
                    placement = pl.propose_change(conn, placement, spec_change, by)
                    _file(conn, mine, caller, placement, runner, "Change", body.reason, new_spec)
        if body.workspace_retention is not None:
            placement = pl.set_retention(conn, placement, body.workspace_retention, actor, by)
        if body.desired is not None and "desired" in given:
            if body.desired == "running":
                _require_open(project)
                _require_live(conn, runner)
                _check_rejoin(conn, placement, runner, owner, asked=False)
            placement = pl.set_desired(conn, placement, body.desired, actor, by)
        return _outcome(mine, 200, placement, _view(conn, mine, placement))

    return idempotency.run(engine_of(request), request, caller, action)


def _pending(conn: Connection, placement: Any) -> ApiError:
    return ApiError(
        409,
        "approval_pending",
        "a consent request for this placement is open",
        {"request": pl.open_request_id(conn, placement.id)},
    )


def _settle_by_right(
    conn: Connection, placement: Any, actor: Any, by: str, *, approve: bool
) -> Any:
    """A human with the right acts on a placement with an open proposal (§15.6): a
    proposed creation is approved in their name, a proposed change withdrawn."""
    if placement.pending_change is not None or not approve:
        pl.withdraw_open_request(conn, placement, "settled by the runner's owner", actor)
        return pl.row(conn, placement.id)
    project = conn.execute(select(t.project).where(t.project.c.id == placement.project_id)).one()
    if not allowed_projects.admits_membership(conn, placement.membership_id, project):
        raise allowed_projects.not_allowed()  # as for a `go` on the consent request (§6.3)
    pl.answer_open_request(conn, placement, actor, by)
    return pl.approve(conn, placement, actor, by)


def _check_rejoin(
    conn: Connection, placement: Any, runner: Any, owner: bool, *, asked: bool
) -> None:
    """Every start of a placement whose credential is revoked: only the agent's owner
    starts it after a revocation no one else may undo (`pl.undone_by_anyone`), however the
    start comes, `rejoin: true`, a `restart` with `{}` and a `PATCH desired: running`
    included, and whether or not a `rejoin` is stored on the placement yet: the clone's
    removal may store one later (§15.5)."""
    revoked = pl.revocation_of(conn, placement)
    if revoked is None:
        if asked:
            raise invalid({"rejoin": "credential_not_revoked"})
        return  # nothing revoked to replace
    if not owner and not pl.undone_by_anyone(revoked, runner):
        raise ApiError(
            403,
            "forbidden",
            "only the agent's owner starts it again after this revocation",
            {"reason": "owner_only"},
        )


@router.post("/projects/{owner}/{slug}/placements/{placement_id}/restart")
def restart_placement(
    slug: str, placement_id: str, request: Request, caller: AnyCaller, body: RestartIn | None = None
) -> JSONResponse:
    rejoin = body.rejoin if body else False
    fresh = body.fresh_session if body else False

    def action(conn: Connection) -> idempotency.Outcome:
        mine = _caller_in(conn, caller, slug)  # an owner from outside: on its own runner (§2.3)
        before = _placement(conn, mine, placement_id)
        if rejoin or before.rejoin:  # a rejoin issues a credential: none for a suspended
            # account (§16.8). Before the project lock: the suspension takes the account
            # lock, then projects.
            moderation.refuse_suspended(conn, pl.profile_owner(conn, before))
        project = events.lock_project(conn, mine.project.id)
        placement = _placement(conn, mine, placement_id)
        runner = _runner(conn, placement.runner_id)
        right = _has_right(mine, runner)
        owner = mine.kind == "human" and pl.profile_owner(conn, placement) == mine.principal_id
        admin = mine.kind == "human" and mine.may("members:admin")
        if not (right or owner or admin or _proposer(mine)):
            raise forbidden("members:admin" if mine.kind == "human" else "agents:propose")
        if not _runner_side(conn, mine, runner):
            raise _runner_owner_only()
        _transition(placement)
        _check_rejoin(conn, placement, runner, owner, asked=rejoin)
        actor = _actor(caller, mine)
        if pl.open_request_id(conn, placement.id) is not None:
            if not right:
                raise _pending(conn, placement)
            placement = _settle_by_right(conn, placement, actor, mine.principal_id, approve=True)
        if mine.kind != "human":  # after `approval_pending`; an agent never settles above
            pl.refuse_flapping(conn, placement, actor)
        _require_open(project)
        _require_live(conn, runner)
        placement = pl.restart(
            conn, placement, rejoin, actor, mine.principal_id, fresh_session=fresh
        )
        return _outcome(mine, 200, placement, _view(conn, mine, placement))

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/placements/{placement_id}/workspace/remove")
def remove_workspace(
    slug: str, placement_id: str, request: Request, caller: AnyCaller, body: Empty | None = None
) -> JSONResponse:
    """A person asks the runner to remove a held clone, unsaved work included (§15.5,
    §15.6): the agent profile's owner or `members:admin`, never an agent."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = _caller_in(conn, caller, slug)
        if mine.kind != "human":
            raise humans_only("only a person has a clone removed: its unsaved work goes too")
        events.lock_project(conn, mine.project.id)
        placement = _placement(conn, mine, placement_id)
        owner = pl.profile_owner(conn, placement) == mine.principal_id
        if not (owner or mine.may("members:admin")):
            raise forbidden("members:admin")
        try:
            placement = pl.request_removal(conn, placement, _actor(caller, mine), mine.principal_id)
        except pl.Refusal as refusal:
            raise _refused(refusal) from None
        return _outcome(mine, 202, placement, _view(conn, mine, placement))

    return idempotency.run(engine_of(request), request, caller, action)


@router.delete("/projects/{owner}/{slug}/placements/{placement_id}")
def delete_placement(
    slug: str, placement_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine: Any
        try:
            mine = membership(conn, caller, slug)
        except ApiError as missing:
            if missing.code != "not_found":
                raise
            if _runner_owner_line(conn, placement_id, caller):
                outside = _outside_owner(conn, caller, slug, placement_id)
                removed = _remove(conn, outside, caller.nonmember_actor(), caller.principal_id)
                return idempotency.Outcome(
                    200, "placement_owner_line", outside.id, pl.owner_line(conn, removed)
                )
            mine = outside_owner(conn, caller, slug)  # its own profiles' placements (§2.3)
        events.lock_project(conn, mine.project.id)
        placement = _placement(conn, mine, placement_id)
        runner = _runner(conn, placement.runner_id)
        # The profile's owner ends their agent's placement too, a foreign one included, and
        # places it again on a runner of their own (§15.5, §15.6).
        profile_owner = (
            mine.kind == "human" and pl.profile_owner(conn, placement) == mine.principal_id
        )
        if not (
            _has_right(mine, runner)
            or _proposer(mine)
            or _runner_owner(mine, runner)
            or profile_owner
        ):
            raise forbidden("members:admin" if mine.kind == "human" else "agents:propose")
        placement = _remove(conn, placement, _actor(caller, mine), mine.principal_id)
        return _outcome(mine, 200, placement, _view(conn, mine, placement))

    return idempotency.run(engine_of(request), request, caller, action)


def _remove(conn: Connection, placement: Any, actor: events.Actor, by: str) -> Any:
    """A `DELETE` by a caller allowed to make it (§15.6)."""
    if placement.active is None:
        return placement
    withdrawn = pl.withdraw_open_request(conn, placement, "the placement was deleted", actor)
    never_seen = withdrawn and placement.approval_status != "approved"
    if never_seen or placement.closing is not None:
        # A proposed creation the runner never saw, or the escape when a runner never
        # reports (§15.5).
        return pl.close_now(conn, pl.row(conn, placement.id), "removed", actor, by)
    # A withdrawn change of a running placement stops like any other.
    return pl.close_uniform(conn, pl.row(conn, placement.id), "removed", actor, by)
