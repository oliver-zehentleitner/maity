"""FastAPI dependencies: the engine, the origin, and the authenticated caller."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Connection, Engine, select
from sqlalchemy.ext.asyncio import AsyncEngine

from maity_hub import access, events, namespace, runner_revoke, write_guard
from maity_hub import tables as t
from maity_hub.auth import second_factor, sessions
from maity_hub.auth.caller import (
    Caller,
    RequestFacts,
    attachment_in,
    authenticate,
    count_agent_read,
    in_attachment,
    keep_nonces_spent,
    refuse_if_isolated,
    refuse_isolated,
    settle_in_project,
    settle_project_less,
)
from maity_hub.auth.permitted import Calls
from maity_hub.config import Settings
from maity_hub.db import retrying_async
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found, unauthenticated
from maity_hub.forge import Forge
from maity_hub.net import Origin

log = logging.getLogger(__name__)


def engine_of(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


def async_engine_of(request: Request) -> AsyncEngine:
    async_engine: AsyncEngine = request.app.state.async_engine
    return async_engine


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def reader_of(request: Request) -> Forge:
    """The forge reader with the operator's token; the token lives in the settings only.
    `for_project` on it chooses a project's source (§11.4)."""
    return Forge(settings_of(request).forge_github_token, access=request.app.state.forge_access)


def origin_of(request: Request) -> Origin:
    origin: Origin = request.scope["state"]["origin"]
    return origin


def facts_of(request: Request) -> RequestFacts:
    """The request's facts (`RequestFacts.from_scope`) with the body the middleware read."""
    return RequestFacts.from_scope(
        request.scope, settings_of(request), body=request.scope["state"].get("body", b"")
    )


async def _resolve(
    request: Request, renew_leases: bool, seen: bool = True, counted: bool = True
) -> Caller:
    """The caller, authenticated on the async engine (tsk-v874y63b4z8p, PR 2): the transaction's
    sync code runs through `run_sync` on the event loop, so no call waits for a thread of the
    pool for it. What it runs there is the database's work and a few hashes
    (`auth.caller`); nothing in it blocks otherwise (the audit in `hub/context/persistence.md`)."""
    facts = facts_of(request)
    slug = request.path_params.get("slug")
    path = request.url.path
    settings = settings_of(request)
    arrival = Arrival(facts, renew_leases, request.path_params.get("conversation_id"))

    def confine(conn: Connection, caller: Caller) -> Caller:
        return refusals_for(
            conn, settings, caller, request.method, path, slug, facts.route, arrival
        )

    return await authenticated(request, renew_leases, confine, seen=seen, counted=counted)


@dataclass(frozen=True)
class Arrival:
    """The request a caller was just authenticated on, for `refusals_for`: its facts (the
    read's count, a `Maity-For`), whether it renews leases, and the route's
    `conversation_id`. With it the call's effects (§2.4) are settled where its refusals are
    decided."""

    facts: RequestFacts
    renew_leases: bool
    conversation_id: str | None = None


def refusals_for(
    conn: Connection,
    settings: Settings,
    caller: Caller,
    method: str,
    path: str,
    project: str | None,
    route: str = "-",
    arrival: Arrival | None = None,
) -> Caller:
    """The refusals `caller` gets for `method` `path` before any route runs, in their one
    order, raised; else the caller as the route gets it. `project` is the name in a project
    route's path (None outside any project), `route` the template of the route that answers.

    The order: the second factor, a runner's confinement, an agent's attachment in the
    route's project (`not_found` without one, then its isolation) or, outside any project,
    its isolation everywhere, then a bridge's `Maity-For`, an agent with trust `outside`, and
    a pending account.

    With `arrival`, the request the caller was authenticated on (`_resolve`), the agent's
    effects are settled on the way, in the authentication's transaction: the read's count,
    presence and leases (`settle_in_project`, `settle_project_less`). Without it the caller
    was authenticated on another path and the refusals are read as of now, with no effect:
    each caller part of `GET /bootstrap`, whose effects were the bundle's once (§5.4)."""
    # A session that owes the second factor or an enrolment reaches only its
    # few calls (§2.8.2, §2.8.5), decided before any route runs.
    second_factor.gate(conn, settings, caller, method, path)
    if caller.kind == "runner":
        confine_runner(path)
    if caller.kind == "agent":
        caller = _agent_refusals(conn, caller, method, path, project, arrival)
    if arrival is not None and "maity-for" in arrival.facts.headers:
        from maity_hub import bridges  # a bridge calling for an agent (§2.3)

        caller = bridges.carry(
            conn, caller, arrival.facts.headers["maity-for"], path, project, arrival.renew_leases
        )
    if caller.kind == "agent" and project is not None:
        # An agent with trust `outside` calls the project's routes `access.
        # OUTSIDE_AGENT_READS` and `OUTSIDE_AGENT_WRITES` name and no other (§2.3
        # "Outside"), refused as an outsider is, here where its membership is resolved,
        # before the body is read; through a bridge, either side's trust.
        bridge = caller.bridge.membership_id if caller.bridge is not None else None
        access.refuse_outside_call(
            conn,
            method,
            route,
            (caller.membership_id, bridge),
            arrival.conversation_id if arrival is not None else None,
        )
    if caller.kind == "human":
        _confine_pending(conn, caller, method, path)
    # An unconfirmed account and its agents: what waits for the confirmed address (§2.11.4).
    from maity_hub import unconfirmed

    unconfirmed.refuse_waiting(conn, caller, method, path)
    return caller


def _agent_refusals(
    conn: Connection,
    caller: Caller,
    method: str,
    path: str,
    slug: str | None,
    arrival: Arrival | None,
) -> Caller:
    """An agent's part of `refusals_for`: the caller acting in the route's project, or as it
    is outside any project."""
    if slug is None:
        if arrival is None:
            refuse_isolated(conn, caller, method, path)
            return caller
        return settle_project_less(conn, caller, arrival.facts, arrival.renew_leases)
    # The route's project (§2.2, §6.17): a credential reaches the projects its instance is
    # attached to only, every other one is `not_found`, the read counted first, as a probe of
    # another project always was; then its isolation (no count), so that an isolation is not
    # told to a project's non-member; then the read's count and this membership's presence and
    # leases, in that order. Never another attachment in its place: an error of the lookup
    # refuses the call.
    found = namespace.resolve(conn, slug)
    attachment = None
    if found is not None:  # with its claims where this read settles the call
        attachment = attachment_in(conn, caller, found.id, claims=arrival is not None)
    if found is None or attachment is None:
        if arrival is not None:
            count_agent_read(conn, caller, arrival.facts)
        raise not_found()
    if arrival is None:
        return in_attachment(caller, refuse_if_isolated(attachment))
    caller = settle_in_project(conn, caller, attachment, arrival.facts, arrival.renew_leases)
    # The route is told which project this name resolved to, by its id alone
    # (`Caller.project_id_named`): it reads the row itself, in its own
    # transaction and with one statement instead of the name's two or more
    # (`namespace.resolve_known`), so no setting it decides on is older than
    # that transaction.
    return replace(caller, route_project_id=(slug, found.id))


async def authenticated(
    request: Request,
    renew_leases: bool,
    confine: Callable[[Connection, Caller], Caller],
    seen: bool = True,
    counted: bool = True,
) -> Caller:
    """Authenticate the request in one transaction and run `confine` on its caller in the
    same one, so that a refusal there undoes the call's presence and lease effects; then
    bind the caller to the request. `GET /bootstrap` confines differently (§5.4). With `seen`
    false the call writes no `last_seen_at` (`POST /me/presence`, §18.4); with `counted` false
    a cookie session's read is not counted (the forge's setup, §11.4)."""
    facts = facts_of(request)
    engine = async_engine_of(request)

    def run_in(conn: Connection) -> Caller:
        return confine(
            conn,
            authenticate(conn, facts, renew_leases=renew_leases, seen=seen, counted=counted),
        )

    async def run() -> Caller:
        try:
            async with engine.begin() as conn:
                return await conn.run_sync(run_in)
        except runner_revoke.RevocationDue as due:
            # Written in its own transaction: the refusal rolls the call's back (§15.3);
            # an event one, since a revocation announces.
            async with events.async_transaction(engine) as revoking:
                await revoking.run_sync(runner_revoke.revoke_due, due.credential_id, due.by)
            raise ApiError(
                401,
                "credential_revoked",
                "this credential was revoked",
                {"reason": runner_revoke.REASON},
                log_reason=runner_revoke.REASON,  # the hub's own word
            ) from None

    try:
        caller = await retrying_async(run)
    except second_factor.SessionEnded as ended:
        # The refusal rolled the authentication transaction back; the end has to
        # commit on its own (§2.8.5).
        async with engine.begin() as conn:
            await conn.run_sync(end_session, ended)
        raise unauthenticated("the sign-in has to start again") from None
    except Exception:
        # A refusal after the nonce was spent in the database rolled the spend back with the
        # rest; it is spent again, committed on its own, before the refusal is answered (§2.2).
        # Nothing is recorded where the process's window keeps the nonce, so nothing runs there.
        if facts.nonces_spent:
            try:
                await retrying_async(lambda: _keep_nonces_spent(engine, facts))
            except Exception as failed:
                # The refusal is still the answer, never a 500; the nonce stays unspent, as it
                # was before the claim again existed (hub/context/auth.md fbc8c3e0). The line
                # names the failure's type only: no nonce, credential or statement in it.
                log.warning(
                    "a refused request's nonce could not be claimed again (%s); it stays unspent",
                    type(failed).__name__,
                )
        raise
    request.state.caller = caller
    if caller.kind == "human" and caller.human_id is not None:
        write_guard.bind(caller.human_id)  # its writes commit only while it exists (§2.9)
    if caller.bridge is not None and caller.project_id is not None:
        # A bridge's writes for an agent commit only while the connection lives (§2.3).
        write_guard.bind_bridge(caller.project_id, caller.bridge.bridge_id)
    return caller


async def _keep_nonces_spent(engine: AsyncEngine, facts: RequestFacts) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(keep_nonces_spent, facts)


def end_session(conn: Connection, ended: second_factor.SessionEnded) -> None:
    """End the session a `second_factor.SessionEnded` names, in a transaction of its own: the
    refusal rolled back the one it was raised in (§2.8.5)."""
    sessions.end_where(conn, t.human_session.c.id_hash == ended.id_hash, ended.by)


# What an account that waits for approval may call (§2.7.5): its own account and
# sessions. `/auth/methods` needs no caller and is everyone's.
PENDING_MAY = Calls(
    ("GET", "/me"),
    ("GET", "/auth/session"),
    ("POST", "/auth/logout"),
    ("GET", "/auth/sessions"),
    ("POST", "/auth/sessions/end-others"),
    ("POST", "/auth/password"),
    # Finishing its second factor (§2.8.2): where the mail is the second factor every
    # sign-in owes that step, a pending account's too, and so does its password change
    # (§2.8.4). The verify makes the restricted session, nothing more.
    ("POST", "/auth/second-factor/verify"),
    ("POST", "/auth/second-factor/email"),
    # Its own session by id; `:path` keeps the check it has always been, anything below
    # `/auth/sessions/` (no other DELETE route is there).
    ("DELETE", "/auth/sessions/{public_id:path}"),
)


UNCONFIRMED_PENDING_MAY = Calls(
    ("POST", "/me/address-confirmation"),
    ("POST", "/me/address-confirmation/confirm"),
    ("POST", "/me/deletion"),
    ("POST", "/auth/reauthenticate"),
)


def _confine_pending(conn: Connection, caller: Caller, method: str, path: str) -> None:
    """A pending account holds no scope (§2.3, §2.7.5): everything outside `PENDING_MAY`
    is `account_pending`. Raised inside the transaction, before any route runs, so the
    call's presence side effects are undone with it."""
    status = caller.account_status  # read with the session (a cookie call)
    if status is None:
        status = conn.execute(
            select(t.human.c.account_status).where(t.human.c.id == caller.human_id)
        ).scalar()
    if status != "pending":
        return
    if PENDING_MAY.admits_api(method, path):
        return
    if UNCONFIRMED_PENDING_MAY.admits_api(method, path):
        from maity_hub import unconfirmed

        # An unconfirmed account that waits for approval also confirms its address, replaces
        # it, gives the deletion's proof and deletes itself (§2.11.4, "Approval").
        if unconfirmed.is_unconfirmed(conn, caller.human_id):
            return
    raise ApiError(
        403, "forbidden", "the account waits for approval", {"reason": "account_pending"}
    )


RUNNER_PATH = "/api/v1/runner"


def confine_runner(path: str) -> None:
    """A runner calls `/runner/*` and nothing else (§15.1). Decided here, once, so that
    no route ever sees a runner it was not written for: a project route answers as
    for a project the runner is not a member of, every other route `forbidden`."""
    if path == RUNNER_PATH or path.startswith(RUNNER_PATH + "/"):
        return
    if path.startswith("/api/v1/projects/"):
        raise not_found()
    raise forbidden(message="a runner credential calls /runner/* only")


async def current_caller(request: Request) -> Caller:
    return await _resolve(request, renew_leases=True)


WAIT_MAX = 55  # seconds; a larger `wait` is clamped (§1.7)


def wait_of(request: Request) -> int:
    raw = request.query_params.get("wait", "0")
    if not raw.isascii() or not raw.isdigit():
        raise invalid({"wait": "not_a_number"})
    wait = min(int(raw[:6]), WAIT_MAX)  # a larger value is clamped (§8.3)
    if wait:
        request.state.held = True  # its length says nothing about the route (`request_stats`)
    return wait


async def events_caller(request: Request) -> Caller:
    """The events read: a long-poll (`wait > 0`) is presence, not work, and renews no
    lease; a plain read (`wait=0`) renews like any call (§2.4). Authentication comes
    first; the endpoint validates `wait` (an invalid one counts as a read here)."""
    raw = request.query_params.get("wait", "0")
    waiting = raw.isascii() and raw.isdigit() and int(raw) > 0
    return await _resolve(request, renew_leases=not waiting)


async def conversations_caller(request: Request) -> Caller:
    """The conversation list (§9.3): with `renew=false` it is presence, not work, and
    renews no lease, so the unread-chats read `maity wait` makes on a timeout does not
    keep a holder's claims alive (§2.4). Presence is written as by any call. Authentication
    comes first, as for `events_caller`; the endpoint validates `renew` (an invalid one
    counts as an ordinary read here)."""
    return await _resolve(request, renew_leases=request.query_params.get("renew") != "false")


async def presence_caller(request: Request) -> Caller:
    """`POST /me/presence` (§18.4): a human's cookie session only, checked as any call but
    writing no `last_seen_at` and renewing no lease (§2.4). An `Authorization` header (an
    agent, a runner, a bridge) or `Maity-For` is refused before any credential is looked
    up, so no presence of theirs is written either."""
    headers = request.headers
    if "authorization" in headers or "maity-for" in headers:
        raise humans_only("this endpoint is for a human's dashboard session")
    caller = await _resolve(request, renew_leases=False, seen=False)
    if caller.kind != "human" or caller.via != "cookie":
        raise humans_only("this endpoint is for a human's dashboard session")
    return caller


async def forge_setup_caller(request: Request) -> Caller:
    """`GET /forge/github/setup` (§11.4): a human's cookie session only, checked as any call,
    but writing no presence, renewing no lease and counting no read. It is the one call
    another site may start with the cookie (§2.1): a navigation another site forces leaves
    no trace before its `state` refuses it, and the forge's redirect, the only way the route
    is reached, loses nothing by it (hub/context/auth.md e3a7c1d5). An `Authorization`
    header (an agent, a runner, a bridge) or `Maity-For` is refused before any credential
    is looked up, as for `presence_caller`, so no caller's presence, lease or read count is
    touched either."""
    headers = request.headers
    if "authorization" in headers or "maity-for" in headers:
        raise humans_only("forge access is a human's own")
    return await _resolve(request, renew_leases=False, seen=False, counted=False)


async def human_caller(request: Request) -> Caller:
    caller = await current_caller(request)
    if caller.kind != "human":
        raise forbidden(message="this endpoint is for humans")
    return caller


async def agent_caller(request: Request) -> Caller:
    caller = await current_caller(request)
    if caller.kind != "agent":
        raise forbidden(message="this endpoint is for agent credentials")
    return caller


async def runner_caller(request: Request) -> Caller:
    """`/runner/*` is the runner's alone (§15.1); the long-poll renews nothing either way."""
    caller = await current_caller(request)
    if caller.kind != "runner":
        raise forbidden(message="this endpoint is for runner credentials")
    return caller


# Annotated forms for route signatures.
AnyCaller = Annotated[Caller, Depends(current_caller)]
HumanCaller = Annotated[Caller, Depends(human_caller)]
AgentCaller = Annotated[Caller, Depends(agent_caller)]
EventsCaller = Annotated[Caller, Depends(events_caller)]
ConversationsCaller = Annotated[Caller, Depends(conversations_caller)]
ForgeSetupCaller = Annotated[Caller, Depends(forge_setup_caller)]
RunnerCaller = Annotated[Caller, Depends(runner_caller)]
