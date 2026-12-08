"""The runner's own endpoints (docs/api.md §15.8): hello, its event stream, what it
advertises, its placements and its reports. The join pickup arrives with §15.9.

A runner reads only events whose audience names it, across every project it
was attached to, and never `all`; an event is a wake-up, the source of truth
is what it reads after it.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import (
    AwareDatetime,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, insert, select, update
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    agent_owners,
    allowed_projects,
    availability,
    clock,
    events,
    handles,
    idempotency,
    instances,
    invitations,
    ktw_skill,
    longpoll,
    namespace,
    outsiders,
    owner_instances,
    wakeups,
)
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.codes import digest, new_code, new_token, normalise_code
from maity_hub.db import retrying
from maity_hub.deps import RunnerCaller, engine_of, settings_of, wait_of
from maity_hub.errors import ApiError, hub_revoked_reason, invalid, not_found
from maity_hub.ids import new_id
from maity_hub.models import Effort, Strict
from maity_hub.routes.events import FALLBACK_SECONDS, answer, parse_after, parse_limit
from maity_hub.routes.joins import admission_holds, join_link, outside_origin
from maity_hub.routes.limit import RFC3339
from maity_hub.runners import (
    event_project_ids,
    listening_key,
    load_runner,
    open_requests,
    repository_for,
)
from maity_hub.scopes import OUTSIDE
from maity_hub.views import event_views

router = APIRouter()

# What a runner advertises is shown to humans as text: printable ASCII, short (§15.3).
Text = Annotated[str, StringConstraints(max_length=200, pattern=r"^[\x20-\x7e]*$")]
Name = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[\x20-\x7e]+$")]
Harness = Literal[
    "claude-code",
    "codex",
    "opencode",
    "antigravity",
    "pi",
    "hermes",
    "kimi",
    "cline",
    "omp",
    "stub",
]
Mode = Literal["interactive", "supervised"]
# What bounds a harness's commands (§15.3); the CLI advertises these, test_runner_confinement.
Confinement = Literal["allowlist", "sandbox", "pod", "none"]
REPORTED_STATES = Literal[
    "pending", "starting", "running", "stopping", "stopped", "exited", "failed", "rate_limited"
]


class Isolation(Strict):
    kind: Literal["shared_user", "own_user", "pod"]
    user: Text | None = None
    runner_separate: bool | None = None


class Target(Strict):
    name: Name
    max_agents: int = Field(ge=0, le=10_000)
    running: int = Field(ge=0, le=10_000)
    reachable: bool
    unreachable_since: AwareDatetime | None = None
    isolation: Isolation


class HarnessOffer(Strict):
    id: Harness
    version: Text | None = None
    available: bool
    reason: Literal["binary_not_found", "version_failed", "login_needed"] | None = None
    modes: list[Mode] = Field(max_length=2)
    default_mode: Mode
    models: list[Name] = Field(max_length=50)
    # The reasoning efforts a placement may name (§15.3); a runner from before them, or one
    # with none configured, sends no key and offers none.
    efforts: list[Effort] = Field(default_factory=list, max_length=16)
    targets: list[Name] = Field(max_length=50)
    confinement: Confinement
    sandbox: Literal["on", "off", "n/a"]

    @model_validator(mode="after")
    def _reason_with_unavailable(self) -> HarnessOffer:
        """`available: false` comes with its reason, and only then (§15.3)."""
        if (self.reason is None) != self.available:
            raise ValueError("reason goes with available: false, and only with it")
        return self


ToolId = Literal[
    "claude-code",
    "codex",
    "opencode",
    "antigravity",
    "pi",
    "hermes",
    "kimi",
    "cline",
    "omp",
    "stub",
    "maity",
]
# What a tool's version check may end in (§15.16); the lists are closed, as in §15.7.
ToolState = Literal[
    "current", "rolled_back", "missing", "installing", "updating", "login_needed", "failed"
]
ToolReason = Literal["installer_failed", "version_failed", "network", "no_space"]
BUSY = ("installing", "updating")  # an `Update now` attempt that has not ended yet


class Tool(Strict):
    """One harness tool, or `maity`, as the runner manages it (§15.16)."""

    id: ToolId
    install: bool
    update: Literal["daily", "never"]
    version: Text | None = None
    previous_version: Text | None = None
    latest: Text | None = None
    state: ToolState
    reason: ToolReason | None = None
    checked_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    sessions_on_older: int = Field(ge=0, le=10_000)
    # The request's `requested_at` exactly as the runner read it: a string, never parsed,
    # so no clock of the runner's is compared with the hub's.
    update_requested_at: Text | None = None

    @model_validator(mode="after")
    def _reason_with_failed(self) -> Tool:
        """`reason` with `failed` only, and always with it; `maity` is never installed."""
        if (self.reason is None) != (self.state != "failed"):
            raise ValueError("reason goes with state failed, and only with it")
        if self.id == "maity" and self.install:
            raise ValueError("maity is never installed by the runner")
        return self


class Capabilities(Strict):
    backend: Name
    max_agents: int = Field(ge=0, le=10_000)
    running: int = Field(ge=0, le=10_000)
    targets: list[Target] = Field(max_length=50)
    harnesses: list[HarnessOffer] = Field(max_length=20)
    projects: list[Name] = Field(max_length=200)
    repositories: list[Name] = Field(max_length=200)
    require_local_approval: bool
    # Absent from a runner that does not manage its tools (§15.16).
    # One entry per tool id at most (duplicates are refused below).
    tools: list[Tool] | None = Field(default=None, max_length=len(get_args(ToolId)))
    # Set by the hub (§15.8); a value the runner sends is replaced.
    reported_at: datetime | None = None

    @model_validator(mode="after")
    def _one_offer_per_harness(self) -> Capabilities:
        ids = [h.id for h in self.harnesses]
        if len(ids) != len(set(ids)):
            raise ValueError("each harness is offered once")
        tools = [tool.id for tool in self.tools or []]
        if len(tools) != len(set(tools)):
            raise ValueError("each tool is listed once")
        return self


class Actual(Strict):
    placement_id: Name
    generation: int = Field(ge=0)
    state: REPORTED_STATES
    target: Text | None = None


class Hello(Strict):
    client: Name  # shown to humans as the runner's version
    capabilities: Capabilities
    # What runs on the runner now; read once placements exist (§15.5).
    actual: list[Actual] = Field(default_factory=list, max_length=1000)


class Advertise(Strict):
    capabilities: Capabilities


def _stored(capabilities: Capabilities) -> dict[str, Any]:
    data = capabilities.model_dump(mode="json")
    if data["tools"] is None:  # a runner that does not report them (§15.3)
        del data["tools"]
    data["reported_at"] = clock.rfc3339(clock.now())
    return data


def _settle_requests(conn: Connection, runner_id: str, capabilities: Capabilities) -> None:
    """Drop each `Update now` request the report says was carried out: the tool names that
    request's `requested_at`, exactly as stored, and is no longer installing or updating;
    and each request for a tool the report no longer lists as updated.
    A report decided before the runner read a newer request names the older one and leaves
    the newer standing (§15.16). Called under the runner's row lock."""
    stored = conn.execute(
        select(t.runner.c.update_requests).where(t.runner.c.id == runner_id)
    ).scalar()
    if not stored:
        return
    done = {
        (tool.id, tool.update_requested_at)
        for tool in capabilities.tools or []
        if tool.update_requested_at is not None and tool.state not in BUSY
    }
    # A tool the runner no longer updates (`update: "never"`, gone, or no `tools` at all)
    # will never carry its request out: dropped, so the owner sees none standing.
    updated = {tool.id for tool in capabilities.tools or [] if tool.update != "never"}
    # Settled or dropped, an entry stays marked `done`: the hub's own floor for the tool's
    # next request (runners.open_requests), never shown as standing.
    kept = [
        (
            r
            if r.get("done")
            or ((r["tool"], r["requested_at"]) not in done and r["tool"] in updated)
            else {**r, "done": True}
        )
        for r in stored
    ]
    if kept != stored:
        conn.execute(
            update(t.runner).where(t.runner.c.id == runner_id).values(update_requests=kept)
        )


def _projects(conn: Connection, runner_id: str) -> list[dict[str, Any]]:
    """The projects a runner reads: attached, or with an active placement of it (§15.8)."""
    ids = pl.reading_projects(conn, runner_id)
    owner_id = conn.execute(select(t.runner.c.owner_id).where(t.runner.c.id == runner_id)).scalar()
    rows = conn.execute(
        namespace.join_owner(
            select(
                t.project.c.id,
                t.project.c.slug,
                t.project.c.name,
                t.project.c.repository_url,
                t.project.c.repository_public,
                namespace.owner_handle().label("handle"),
            )
        )
        .where(t.project.c.id.in_(ids))
        .order_by(t.project.c.slug)
    ).all()
    return [
        {
            "slug": r.slug,
            "full_name": f"{r.handle}/{r.slug}",
            "name": r.name,
            # Withheld from an outsider's runner while not found public (§15.8, ruling Q1).
            "repository": repository_for(conn, r, owner_id),
        }
        for r in rows
    ]


def _refuse_revoked(conn: Connection, caller: Caller) -> None:
    """The long-poll outlives the call that authenticated it: a revocation in the
    meantime ends it on its next pass (§15.3)."""
    revoked = conn.execute(
        select(
            t.runner_credential.c.revoked_at,
            t.runner_credential.c.revoked_by,
            t.runner_credential.c.revoked_reason,
        ).where(t.runner_credential.c.id == caller.credential_id)
    ).one()
    if revoked.revoked_at is not None:
        raise ApiError(
            401,
            "credential_revoked",
            "this credential was revoked",
            {"reason": revoked.revoked_reason},
            log_reason=hub_revoked_reason(revoked.revoked_by, revoked.revoked_reason),
        )


@router.post("/runner/hello")
def hello(body: Hello, request: Request, caller: RunnerCaller) -> JSONResponse:
    """Opens a runner session and ends the previous one; no `Idempotency-Key`, like
    `resume` (§15.8)."""
    runner_id = caller.runner_id
    assert runner_id is not None
    skill = ktw_skill.for_runner(settings_of(request))

    def run() -> dict[str, Any]:
        with events.transaction(engine_of(request)) as conn:
            now = clock.now()
            # Rows in the order every authenticated runner call touches them (credential,
            # runner, session), so that two calls never wait on each other in a cycle; the
            # credential row also serialises two hellos of one credential (one live session).
            conn.execute(
                update(t.runner_credential)
                .where(t.runner_credential.c.id == caller.credential_id)
                .values(last_used_at=now)
            )
            conn.execute(
                update(t.runner)
                .where(t.runner.c.id == runner_id)
                .values(
                    version=body.client,
                    capabilities=_stored(body.capabilities),
                    capabilities_at=now,
                )
            )
            _settle_requests(conn, runner_id, body.capabilities)
            conn.execute(
                update(t.runner_session)
                .where(
                    t.runner_session.c.credential_id == caller.credential_id,
                    t.runner_session.c.live.is_(True),
                )
                .values(live=None, ended_at=now)
            )
            session_id = new_id("runner_session")
            conn.execute(
                insert(t.runner_session).values(
                    id=session_id,
                    credential_id=caller.credential_id,
                    client=body.client,
                    started_at=now,
                    last_seen_at=now,
                    live=True,
                )
            )
            name = conn.execute(select(t.runner.c.name).where(t.runner.c.id == runner_id)).scalar()
            rows = pl.runner_reads(conn, runner_id)
            sessions = pl.runner_sessions(conn, rows)
            packet = {
                "server_time": clock.rfc3339(now),
                "runner": {"id": runner_id, "name": name, "session_id": session_id},
                "projects": _projects(conn, runner_id),
                "placements": [pl.for_runner(conn, p, skill, sessions) for p in rows],
                "cursor": events.highest_for_runner(
                    conn, event_project_ids(conn, runner_id), runner_id
                ),
            }
        return packet

    # Every change of a runner takes its live credential before its row (`runners.lock`), but a
    # credential that turned live between those two locks (a re-pair committed in between) is
    # rewritten under the row lock. Such a change and this call can still wait on each other in
    # a cycle; the database aborts one side, and the hello runs again, as the authentication
    # before it does (`db.retrying`).
    return JSONResponse(retrying(run))


@router.patch("/runner")
def advertise(body: Advertise, request: Request, caller: RunnerCaller) -> JSONResponse:
    runner_id = caller.runner_id
    assert runner_id is not None

    def action(conn: Connection) -> idempotency.Outcome:
        conn.execute(
            update(t.runner)
            .where(t.runner.c.id == runner_id)
            .values(capabilities=_stored(body.capabilities), capabilities_at=clock.now())
        )
        _settle_requests(conn, runner_id, body.capabilities)
        return idempotency.Outcome(200, "runner", runner_id, load_runner(conn, runner_id, None))

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/runner")
def runner_requests(request: Request, caller: RunnerCaller) -> JSONResponse:
    """The owner's open `Update now` requests (§15.16), read after every wake."""
    runner_id = caller.runner_id
    assert runner_id is not None
    with engine_of(request).connect() as conn:
        stored = conn.execute(
            select(t.runner.c.update_requests).where(t.runner.c.id == runner_id)
        ).scalar()
    return JSONResponse({"update_requests": open_requests(stored)})


@router.get("/runner/events")
async def runner_events(request: Request, caller: RunnerCaller) -> JSONResponse:
    runner_id = caller.runner_id
    assert runner_id is not None
    wait = wait_of(request)
    after_param = parse_after(request.query_params.get("after"))
    limit = parse_limit(request)
    engine = engine_of(request)

    def start() -> int:
        if after_param != "latest":
            return after_param
        with engine.begin() as conn:
            return events.highest_for_runner(conn, event_project_ids(conn, runner_id), runner_id)

    after = await run_in_threadpool(start)
    if after_param == "latest" and wait == 0:
        return answer([], after, superseded=False)

    waiter = longpoll.Waiter(
        key=listening_key(runner_id),  # one open long-poll per runner (§15.8)
        project_id=None,
        session_id=listening_key(runner_id),
        loop=asyncio.get_running_loop(),
    )

    def read(since: int) -> tuple[list[dict[str, Any]], int]:
        with engine.begin() as conn:
            _refuse_revoked(conn, caller)
            project_ids = event_project_ids(conn, runner_id)
            waiter.project_ids = frozenset(project_ids)  # attached since the last pass
            rows, examined = events.read_for_runner(conn, project_ids, runner_id, since, limit)
            cursor = rows[-1].seq if rows else max(examined, since)
            return event_views(conn, rows), cursor

    if wait == 0:
        items, cursor = await run_in_threadpool(read, after)
        return answer(items, cursor, superseded=False)

    closed = await wakeups.opened(
        engine,
        "events",
        waiter.key,
        lambda: longpoll.registry.supersede(waiter),
        waiter.started_at,
    )
    longpoll.registry.enter(waiter)
    try:
        deadline = time.monotonic() + wait
        since = after
        while True:
            if waiter.superseded:
                return answer([], after, superseded=True)
            if await request.is_disconnected():
                return answer([], since, superseded=False)
            waiter.event.clear()
            items, cursor = await run_in_threadpool(read, since)
            if waiter.superseded:
                return answer([], after, superseded=True)
            if items:
                return answer(items, cursor, superseded=False)
            since = cursor
            remaining = deadline - time.monotonic()
            if remaining <= 0 or longpoll.stopping.is_set():
                # Also when the process stops: the client simply waits again (§8.3).
                return answer([], cursor, superseded=False)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(waiter.event.wait(), min(remaining, FALLBACK_SECONDS))
    finally:
        closed()
        longpoll.registry.leave(waiter)


# --- placements and reports (§15.7, §15.8) ---------------------------------------------------


class Quota(Strict):
    """Which limit holds a start with `capacity` (§15.7): the runner's or one target's."""

    scope: Literal["runner", "target"]
    target: Name | None = None
    count: int = Field(ge=0, le=10_000)
    max: int = Field(ge=0, le=10_000)

    @model_validator(mode="after")
    def _target_with_target(self) -> Quota:
        if (self.target is not None) != (self.scope == "target"):
            raise ValueError("target goes with scope target, and only with it")
        return self


class NudgeOutcome(Strict):
    """What came of the placement's latest nudge (§15.7, §15.14)."""

    id: Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[\x21-\x7e]+$")]
    outcome: Literal["woken", "resumed", "left_running"]


class Status(Strict):
    seq: int = Field(ge=1, le=2**31 - 1)
    observed_generation: int = Field(ge=0, le=2**31 - 1)
    state: REPORTED_STATES
    reason: str | None = None
    detail: str | None = None
    exit_code: int | None = Field(default=None, ge=-(2**31), le=2**31 - 1)
    restarts: int = Field(ge=0, le=2**31 - 1)
    # Fresh sessions of the generation (§15.7); a runner from before it sends none.
    sessions: int | None = Field(default=None, ge=0, le=2**31 - 1)
    retry_at: AwareDatetime | None = None
    crash_count: int | None = Field(default=None, ge=0, le=2**31 - 1)
    crash_window_seconds: int | None = Field(default=None, ge=0, le=2**31 - 1)
    deadline_at: AwareDatetime | None = None
    target: Name
    since: AwareDatetime
    session_hint: Text | None = None
    # With `capacity` only; a runner from before it sends none (§15.7).
    quota: Quota | None = None
    # What the runner's watch found (§15.7), checked by `pl.check_finding` so that a refusal
    # names the contract's codes; a runner from before it sends none.
    finding: Any = None
    # Placement health (§15.7, §15.14); a runner from before it sends none of them.
    last_activity_at: AwareDatetime | None = None
    run: Literal["open", "waiting"] | None = None
    nudge: NudgeOutcome | None = None

    @field_validator("since", "retry_at", "deadline_at", "last_activity_at", mode="before")
    @classmethod
    def _timestamp_text(cls, value: Any) -> Any:
        """An RFC 3339 string (§1, §15.7): its text is checked before pydantic reads it, which
        would take a number or a numeric string ("42") as seconds since 1970. `null` is left to
        the field's own type: valid where it is optional, refused for `since`."""
        if value is not None and not isinstance(value, str):
            raise PydanticCustomError("datetime_type", "a timestamp is an RFC 3339 string")
        if value is not None and not RFC3339.fullmatch(value):
            raise PydanticCustomError("format", "a timestamp is RFC 3339 with an offset")
        return value

    @field_validator("run", "nudge", mode="before")
    @classmethod
    def _value_or_absent(cls, value: Any, info: ValidationInfo) -> Any:
        """`run` and `nudge` are one of their values or absent, never `null` (§15.7); the
        refusal is the one a field without `null` gets."""
        if value is None:
            kind = "literal_error" if info.field_name == "run" else "model_type"
            raise PydanticCustomError(kind, "absent or one of its values, not null")
        return value


def _check_codes(body: Status) -> None:
    """The closed lists of §15.7, and which reason and detail go with which state."""
    errors: dict[str, str] = pl.check_finding(body.finding)
    if body.reason is None:
        if body.state == "pending":
            errors["reason"] = "required_with_pending"
    elif body.reason not in pl.REASONS:
        errors["reason"] = "unknown"
    elif body.state not in pl.REASONS[body.reason]:
        errors["reason"] = "not_with_state"
    if body.quota is not None and body.reason != "capacity":
        errors["quota"] = "only_with_capacity"
    if body.run is not None and body.state != "running":
        errors["run"] = "only_with_running"  # a report not `running` carries no run (§15.7)
    if body.reason == "join_failed" and body.detail is not None:
        # Any hub error code (§15.7), also one that names a detail of another reason.
        if not pl.JOIN_DETAIL_CODE.fullmatch(body.detail):
            errors["detail"] = "unknown"
    elif body.detail is not None:
        rule = pl.DETAILS.get(body.detail)
        if rule is None:
            errors["detail"] = "unknown"
        elif (rule[0] == "reason" and body.reason != rule[1]) or (
            rule[0] == "state" and body.state != rule[1]
        ):
            errors["detail"] = "not_with_reason"
    if body.state == "rate_limited":
        # The reset time is the agent's limit (§15.7, §6.12): required, at most 7 days.
        if body.retry_at is None:
            errors["retry_at"] = "required_with_rate_limited"
        elif body.retry_at > clock.now() + availability.LIMIT_AHEAD:
            errors["retry_at"] = "too_far"
    if errors:
        raise invalid(errors)


def _own_placement(conn: Connection, runner_id: str, placement_id: str) -> Any:
    """A placement of this runner that it may read; closed ones included, which answer
    as they are (§15.8)."""
    found = conn.execute(
        select(t.placement).where(
            t.placement.c.id == placement_id,
            t.placement.c.runner_id == runner_id,
            t.placement.c.approval_status == "approved",
        )
    ).first()
    if found is None:
        raise not_found()
    return found


def _runner_answer(conn: Connection, placement: Any, skill: dict[str, str]) -> dict[str, Any]:
    """The runner gets its own finding back with its log lines (§15.7)."""
    return {
        **pl.for_runner(conn, placement, skill),
        "active": placement.active is True,
        "reported": pl.shown_report(placement.reported, logs=True),
    }


@router.get("/runner/placements")
def runner_placements(request: Request, caller: RunnerCaller, closed: bool = False) -> JSONResponse:
    """The active placements, or with `closed=true` the closed ones whose clone this runner
    has not reported removed, wherever they are (§15.5, §15.8)."""
    runner_id = caller.runner_id
    assert runner_id is not None
    skill = ktw_skill.for_runner(settings_of(request))
    with engine_of(request).begin() as conn:
        if closed:
            rows = pl.runner_reads_closed(conn, runner_id)
            sessions = pl.runner_sessions(conn, rows)
            items = [
                {
                    **pl.for_runner(conn, p, skill, sessions),
                    "active": False,
                    "closed_reason": p.closed_reason,
                }
                for p in rows
            ]
        else:
            rows = pl.runner_reads(conn, runner_id)
            sessions = pl.runner_sessions(conn, rows)
            items = [pl.for_runner(conn, p, skill, sessions) for p in rows]
        return JSONResponse({"items": items, "next_cursor": None})


@router.post("/runner/placements/{placement_id}/status")
def report_status(
    placement_id: str, body: Status, request: Request, caller: RunnerCaller
) -> JSONResponse:
    """No `Idempotency-Key`: a compare-and-set on `seq`, so a resend is applied as
    nothing (§15.8)."""
    runner_id = caller.runner_id
    assert runner_id is not None
    _check_codes(body)
    with events.transaction(engine_of(request)) as conn:
        placement = _own_placement(conn, runner_id, placement_id)
        events.lock_project(conn, placement.project_id)
        placement = pl.row(conn, placement.id)  # as it is under the lock
        if (
            body.run is not None
            and placement.mode != "supervised"
            and body.observed_generation == placement.generation
        ):
            # Supervised only (§15.7); a report of an older generation may predate a mode change.
            raise invalid({"run": "only_supervised"})
        try:
            after = pl.report(conn, placement, body.model_dump(), caller.runner_actor())
        except pl.Refusal as refusal:
            raise ApiError(refusal.status, refusal.code, refusal.message, refusal.details) from None
        skill = ktw_skill.for_runner(settings_of(request))
        return JSONResponse(_runner_answer(conn, after, skill))


class WorkspaceReport(Strict):
    epoch: int = Field(ge=1, le=2**31 - 1)
    state: Literal["retained", "removed", "kept"]
    reason: str | None = None
    unsaved: int | None = Field(default=None, ge=0, le=2**31 - 1)
    size_bytes: int | None = Field(default=None, ge=0, le=2**63 - 1)
    removes_at: AwareDatetime | None = None
    remove_requested_at: AwareDatetime | None = None


def _check_workspace(body: WorkspaceReport) -> None:
    """`reason` only with `kept`, from its closed list; `retained` with its deadline (§15.5)."""
    errors: dict[str, str] = {}
    if body.state == "kept":
        if body.reason is None:
            errors["reason"] = "required_with_kept"
        elif body.reason not in pl.WORKSPACE_REASONS:
            errors["reason"] = "unknown"
    elif body.reason is not None:
        errors["reason"] = "not_with_state"
    if body.state == "retained" and body.removes_at is None:
        errors["removes_at"] = "required_with_retained"
    if body.unsaved and body.reason != "unsaved_work":
        errors["unsaved"] = "not_with_reason"
    if errors:
        raise invalid(errors)


@router.post("/runner/placements/{placement_id}/workspace")
def report_workspace(
    placement_id: str, body: WorkspaceReport, request: Request, caller: RunnerCaller
) -> JSONResponse:
    """No `Idempotency-Key`: a report states the clone as it is, and a repeat states it
    again (§15.8). Reaches every approved placement of this runner, closed ones wherever
    they are: an active one is in the runner's projects by definition, and a closed one is
    either held, so a detach does not orphan its clone, or its `removed` was this runner's
    own report, whose late retry must get its `200` (§15.8, "What a runner reads")."""
    runner_id = caller.runner_id
    assert runner_id is not None
    _check_workspace(body)
    with events.transaction(engine_of(request)) as conn:
        placement = _own_placement(conn, runner_id, placement_id)
        events.lock_project(conn, placement.project_id)
        placement = pl.row(conn, placement.id)  # as it is under the lock
        try:
            after = pl.workspace_report(conn, placement, body.model_dump(), caller.runner_actor())
        except pl.Refusal as refusal:
            raise ApiError(refusal.status, refusal.code, refusal.message, refusal.details) from None
        return JSONResponse(
            {
                **_runner_answer(conn, after, ktw_skill.for_runner(settings_of(request))),
                "workspace_outcome": pl.workspace_outcome(after),
            }
        )


# --- the join pickup (§15.9) -------------------------------------------------------------

PICKUP_TTL = 300  # seconds
PICKUPS_PER_GENERATION = 3


class Pickup(Strict):
    observed_generation: int = Field(ge=0)


def _pickup_refused(why: str) -> ApiError:
    return ApiError(409, "pickup_not_allowed", "this placement cannot be picked up now",
                    {"why": why})  # fmt: skip


@router.post("/runner/placements/{placement_id}/join")
def pick_up(
    placement_id: str, body: Pickup, request: Request, caller: RunnerCaller
) -> JSONResponse:
    """A join for the placement's agent, as §3.1 would create one (§15.9). The URL and
    the code are in this answer only: no event, list or stored outcome carries them, so
    the call takes no `Idempotency-Key` and a lost answer is recovered by picking up
    again, which revokes the unused join of the same generation."""
    runner_id = caller.runner_id
    assert runner_id is not None
    settings = settings_of(request)
    with events.transaction(engine_of(request)) as conn:
        placement = _own_placement(conn, runner_id, placement_id)
        events.lock_project(conn, placement.project_id)
        placement = pl.row(conn, placement.id)  # as it is under the lock
        if placement.desired != "running" or placement.closed_at is not None:
            raise _pickup_refused("not_running")
        if body.observed_generation != placement.generation:
            raise _pickup_refused("stale_generation")
        if placement.credential_id is not None and not placement.rejoin:
            raise _pickup_refused("credential_issued")
        project = conn.execute(
            select(t.project).where(t.project.c.id == placement.project_id)
        ).one()
        if not allowed_projects.admits(
            conn, allowed_projects.of_profile(conn, pl.agent_of(conn, placement)), project
        ):
            # a rejoin included: a member its owner unticked keeps its membership (§6.3);
            # and a profile placed while not a member, whose list may have changed since
            raise _pickup_refused("project_not_allowed")
        j = t.join_link.c
        earlier = conn.execute(
            select(j.id, j.used_at, j.revoked_at).where(
                j.placement_id == placement.id, j.generation == placement.generation
            )
        ).all()
        if len(earlier) >= PICKUPS_PER_GENERATION:
            raise ApiError(409, "pickup_used", "this generation's pickups are used up")
        now = clock.now()
        conn.execute(  # never more than one live code per placement
            update(t.join_link)
            .where(
                j.placement_id == placement.id,
                j.used_at.is_(None),
                j.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        values, binds = _join_fields(conn, placement)  # the instance rules refuse here
        # Then the owner's value (§15.9, §16.5): the placement is counted already, so a
        # pickup adds nothing and is refused only above a value lowered since its creation.
        owner_instances.refuse(conn, settings, pl.profile_owner(conn, placement), adding=0)
        token, code = new_token(), new_code()
        via = "join" if settings.join_url else "public"
        join_id = new_id("join")
        expires = now + timedelta(seconds=PICKUP_TTL)
        conn.execute(
            insert(t.join_link).values(
                id=join_id,
                project_id=placement.project_id,
                token_hash=digest(token),
                code_hash=digest(normalise_code(code)),
                via=via,
                created_by=placement.created_by,
                created_at=now,
                expires_at=expires,
                failed_attempts=0,
                placement_id=placement.id,
                runner_id=runner_id,
                generation=placement.generation,
                **values,
            )
        )
        pickup = len(earlier) + 1
        events.emit(
            conn,
            placement.project_id,
            "join_picked_up",
            _owner_audience(conn, placement),
            {"placement_id": placement.id, "runner_id": runner_id, "join_id": join_id,
             "pickup": pickup},  # fmt: skip
            actor=caller.runner_actor(),
            subject=("placement", placement.id),
        )
        return JSONResponse(
            {
                "join_url": join_link(settings, via, token),
                "code": code,
                "expires_at": clock.rfc3339(expires),
                "credential_will_bind": binds,
                "pickup": pickup,
            },
            status_code=201,
        )


def _join_fields(conn: Connection, placement: Any) -> tuple[dict[str, Any], str]:
    """The join's agent, assignment and instance: for a member, a new instance within
    the team's `max_instances`, or for a rejoin one that replaces the instance of the
    revoked credential (§6.17, §15.9); for a profile the exchange creates, or one placed
    while not a member, its stored fields (§3.1, §15.6). Also what the credential will
    bind: the member id, else the handle."""
    if placement.membership_id is not None:
        member = conn.execute(
            select(t.membership).where(t.membership.c.id == placement.membership_id)
        ).one()
        if outside_origin(placement) or (
            member.trust == OUTSIDE
            and not agent_owners.owner_is_member(conn, placement.project_id, placement.created_by)
        ):
            # An outsider's agent placed by its owner, no member (§3.1, "An outsider's agent on
            # their own runner"; ruling Q5): the owner may still add an instance as their join
            # would. A placement made under that rule is read so whatever the membership's
            # trust or its creator's membership are now (review A2884 P2d): `still_holds`
            # refuses a member's agent and a creator who is a member now.
            project = conn.execute(
                select(t.project).where(t.project.c.id == placement.project_id)
            ).one()
            stored = SimpleNamespace(
                project_id=placement.project_id,
                created_by=placement.created_by,
                agent_id=member.agent_id,
                role=member.role,
            )
            if outsiders.still_holds(conn, stored, project, member) is not None:
                raise _pickup_refused("creator_lacks_authority")
            if member.isolated_since is not None:
                # An isolation by the admins since the placement: not undone by its pickup
                # (§6.2, "Isolation"; review A2886 F1).
                raise _pickup_refused("creator_lacks_authority")
        replaces = None
        if placement.rejoin and placement.credential_id is not None:
            old = conn.execute(
                select(t.credential).where(t.credential.c.id == placement.credential_id)
            ).one()
            if old.revoked_at is None:  # a live instance is never taken over
                raise _pickup_refused("credential_issued")
            replaces = instances.require_replaceable(
                conn, member, old.instance, "replaces", revoked=True
            ).instance
        # either way one more active instance
        instances.refuse_over_instances(conn, member, instances.active_count(conn, member.id))
        return {
            "agent_id": member.agent_id,
            "trust": member.trust,
            "role": member.role,
            "reports_to": member.reports_to,
            "areas": member.areas,
            "capabilities": member.capabilities,
            "new_instance": replaces is None,
            "replaces": replaces,
        }, str(member.agent_id)
    profile = placement.new_profile or {}
    # The subagent instruction as the placement took it (§3.1, §15.6); a placement stored
    # before it took one has none.
    told: dict[str, Any] = {
        "subagents": bool(profile.get("subagents")),
        "subagents_language": (
            profile.get("subagents_language") if profile.get("subagents") else None
        ),
    }
    if placement.agent_id is not None:
        return _admission_fields(conn, placement, profile, told)
    # A live profile or a live alias of the owner holds the handle; a deleted profile's
    # tombstone holds nothing (§6.3, §6.24).
    if handles.holder(conn, placement.created_by, placement.new_handle) not in (None, "placement"):
        # the exchange would refuse it: no code that can never work
        raise _pickup_refused("handle_taken")
    creator = SimpleNamespace(
        project_id=placement.project_id,
        created_by=placement.created_by,
        trust=profile.get("trust") or "member",
        role=profile.get("role") or "coder",
    )
    if not invitations.issuer_holds(conn, creator):
        # The profile is what its creator may give now, as an invitation's (§3.4): one
        # whose creator lost that authority since the placement is never handed out.
        raise _pickup_refused("creator_lacks_authority")
    return {
        "new_agent_handle": placement.new_handle,
        "new_agent_display_name": profile.get("display_name") or placement.new_handle,
        "trust": profile.get("trust") or "member",
        "role": profile.get("role") or "coder",
        "reports_to": profile.get("reports_to"),
        "areas": profile.get("areas") or [],
        "capabilities": profile.get("capabilities") or [],
        "briefing": profile.get("briefing"),
        **told,
    }, str(placement.new_handle)


def _admission_fields(
    conn: Connection, placement: Any, profile: dict[str, Any], told: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """A profile placed while it was not a member (§15.6): a first join with the stored
    fields, neither `new_instance` nor `replaces` (§15.9), whose creator could still create
    it now, against the policy as it is now (`member_agents` included). A profile that is a
    member by now gets an instance at the exchange, which its creator must be able to add
    to that membership, within `max_instances`: a pickup beyond it is refused here, as a
    member's is."""
    fields = {
        "agent_id": placement.agent_id,
        "trust": profile.get("trust") or "member",
        "role": profile.get("role") or "coder",
        "reports_to": profile.get("reports_to"),
        "areas": profile.get("areas") or [],
        "capabilities": profile.get("capabilities") or [],
        "briefing": profile.get("briefing"),
        **told,
        "new_instance": False,
        "replaces": None,
    }
    stored = SimpleNamespace(
        project_id=placement.project_id, created_by=placement.created_by, **fields
    )
    if not admission_holds(conn, stored):
        raise _pickup_refused("creator_lacks_authority")
    member = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == placement.project_id,
            t.membership.c.agent_id == placement.agent_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if member is not None:
        instances.refuse_over_instances(conn, member, instances.active_count(conn, member.id))
    handle: str = conn.execute(
        select(t.agent_profile.c.handle).where(t.agent_profile.c.id == placement.agent_id)
    ).scalar_one()
    return fields, handle


def _owner_audience(conn: Connection, placement: Any) -> list[str]:
    """`join_picked_up` goes to the agent profile's owner and `trust:owner` (§8.2). A
    profile the exchange will create is the placement creator's."""
    return [f"member:{pl.profile_owner(conn, placement)}", "trust:owner"]
