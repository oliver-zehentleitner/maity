"""`GET /bootstrap`: the dashboard's first reads in one call (§5.4).

Each part is the single route's answer, built by that route's own body function for the
same caller: `auth.session_body`, `me.me_body`, `events.head_body`, `projects.project_body`
and `members.members_body`. The request authenticates once, so it has the effects of one
authenticated call (§2.4); the refusals a single route gets before it runs (the maintenance
window, an isolated agent, the second factor, a pending account, an agent outside its
project) are decided per part, in the middleware's order and by `deps.refusals_for`, which
`deps._resolve` runs on the single route. The parts
are read concurrently, the head before the project and its members (context/performance.md
b77c193d).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from maity_hub import clock, maintenance
from maity_hub.access import API_PROJECT
from maity_hub.auth import second_factor
from maity_hub.auth.caller import Caller, settle_project_less
from maity_hub.deps import (
    authenticated,
    confine_runner,
    end_session,
    engine_of,
    facts_of,
    refusals_for,  # the single routes' own refusals, per part
    settings_of,
)
from maity_hub.errors import ApiError, envelope, invalid, unauthenticated
from maity_hub.routes.auth import session_body
from maity_hub.routes.events import head_body
from maity_hub.routes.me import me_body
from maity_hub.routes.members import members_body
from maity_hub.routes.projects import project_body

router = APIRouter()

PATH = "/api/v1/bootstrap"
# The refusals of authentication that answer the whole request: the route's own rule for a
# caller it would refuse (§5.4). Every other one is each caller part's answer, as on its
# single route.
# A read past the limit per credential answers the whole request too, with its `Retry-After`,
# which a part's refusal would drop: the bundle counts as one read (§1.7, §5.4).
WHOLE = {"csrf_mismatch", "insecure_transport", "rate_limited"}

Part = dict[str, Any]


def _part(status: int, body: dict[str, Any]) -> Part:
    return {"status": status, "body": body}


def _refusal(error: ApiError) -> Part:
    """The single route's error, without its headers (§1.3, §5.4)."""
    return _part(error.status, envelope(error.code, error.message, error.details))


@router.get("/bootstrap")
async def bootstrap(request: Request) -> JSONResponse:
    if "maity-for" in request.headers:
        # No project route: a bridge reads the served agent's project through the single
        # routes (§2.3).
        raise invalid({"Maity-For": "route"}, "Maity-For is not taken by this route")
    project = request.query_params.get("project")
    caller, refused = await _caller(request)
    engine = engine_of(request)
    settings = settings_of(request)

    def part(
        path: str, body: Callable[[Connection, Caller], dict[str, Any]], route: str | None = None
    ) -> Part:
        """One caller part, in its own transaction, refused as its single route would be.
        `route` is a project part's route template, as the single route's is matched."""
        found = maintenance.window_now(engine) if route is not None else None
        if found is not None and found["state"] == "running":
            return _part(503, maintenance.refusal_body(found))
        if refused is not None:
            return _refusal(refused)
        if caller is None:
            return _refusal(unauthenticated())
        try:
            with engine.begin() as conn:
                # As `deps._resolve` on the single route, by the same function; the effects
                # were the bundle's once.
                slug = project if route is not None else None
                here = refusals_for(conn, settings, caller, "GET", path, slug, route or "-")
                return _part(200, body(conn, here))
        except ApiError as error:
            return _refusal(error)
        except second_factor.SessionEnded as ended:
            # The second step expired or the policy turned off since authentication: the
            # session ends, as `deps.authenticated` ends it, and the part is the single
            # route's 401 (§2.8.5).
            with engine.begin() as conn:
                end_session(conn, ended)
            return _refusal(unauthenticated("the sign-in has to start again"))

    def read_maintenance() -> Part:
        return _part(200, {"window": maintenance.window_now(engine)})

    def read_session() -> Part:
        return part("/api/v1/auth/session", lambda conn, c: session_body(conn, settings, c))

    def read_me() -> Part:
        found = part("/api/v1/me", me_body)
        if found["status"] == 200:
            found["body"]["server_time"] = clock.rfc3339(clock.now())
        return found

    async def thread(fn: Callable[[], Part]) -> Part:
        return await run_in_threadpool(fn)

    async def project_chain() -> dict[str, Part]:
        assert project is not None
        base, route = f"/api/v1/projects/{project}", API_PROJECT
        head = await thread(
            lambda: part(f"{base}/events", lambda c, w: head_body(c, w, project), f"{route}/events")
        )
        # The head first: whatever changes while the project and its members are read comes
        # as an event past its cursor (§5.4).
        found, members = await asyncio.gather(
            thread(lambda: part(base, lambda c, w: project_body(c, request, w, project), route)),
            thread(
                lambda: part(
                    f"{base}/members", lambda c, w: members_body(c, w, project), f"{route}/members"
                )
            ),
        )
        return {"head": head, "project": found, "members": members}

    reads: list[Any] = [thread(read_maintenance), thread(read_session), thread(read_me)]
    if project is not None:
        reads.append(project_chain())
    answered = await asyncio.gather(*reads)
    answer: dict[str, Part] = {
        "maintenance": answered[0],
        "session": answered[1],
        "me": answered[2],
    }
    if project is not None:
        answer.update(answered[3])
    return JSONResponse(answer)


async def _caller(request: Request) -> tuple[Caller | None, ApiError | None]:
    """The caller once for all parts, with one call's effects (§2.4), or the refusal its
    caller parts answer. A request with no credential is no caller and touches nothing."""
    if "authorization" not in request.headers and not request.cookies:
        return None, None

    def confine(conn: Connection, caller: Caller) -> Caller:
        # Decided for the route; the parts' own refusals come per part.
        second_factor.gate(conn, settings_of(request), caller, "GET", PATH)
        if caller.kind == "runner":
            try:
                confine_runner(PATH)  # neither under /runner/ nor under /projects/ (§15.1)
            except ApiError as error:
                raise _Whole(error) from None
        if caller.kind == "agent":  # one call's effects, outside any project (§2.4, §5.4)
            caller = settle_project_less(conn, caller, facts_of(request), True)
        return caller

    try:
        return await authenticated(request, True, confine), None
    except _Whole as whole:
        raise whole.error from None
    except ApiError as error:
        if error.code in WHOLE:
            raise
        return None, error


class _Whole(Exception):
    """A refusal of the caller that answers the whole request, not its parts."""

    def __init__(self, error: ApiError) -> None:
        super().__init__(error.message)
        self.error = error
