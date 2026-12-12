"""Device codes and the login page's methods (docs/api.md §2.6.1, §2.6.2, §2.6.4).

`/auth/device-codes/*` belong to the session that made the code: every other caller,
another session of the same human included, gets `not_found`. `/auth/device-login/*`
belong to the browser holding the pending cookie. No agent or runner credential makes,
redeems, approves or completes a code.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    API_VERSION,
    clock,
    longpoll,
    maintenance,
    moderation,
    paths,
    registration,
    shared_counts,
    wakeups,
)
from maity_hub.auth import anonymous, device_codes, second_factor, sessions, sign_in_settings
from maity_hub.auth.caller import SESSION_COOKIE, Caller, require_secure_transport
from maity_hub.deps import AnyCaller, engine_of, origin_of, settings_of, wait_of
from maity_hub.errors import ApiError, forbidden, humans_only, not_found, rate_limited
from maity_hub.ratelimit import Limiter
from maity_hub.routes.auth import end_presented, member_of, pending_answer, set_session_cookies

router = APIRouter(prefix="/auth")

PENDING_COOKIE = "maity_pending"
PENDING_PATH = f"/api/{API_VERSION}/auth"
POLL = 0.25  # seconds between looks while a long-poll holds

# §2.6.4
CODES_BY_HUMAN = Limiter(5, 600, name="routes.device_codes.CODES_BY_HUMAN")
REDEEM_BY_ADDRESS = Limiter(10, 60, name="routes.device_codes.REDEEM_BY_ADDRESS")
# Wrong codes across the instance; past 60 a minute every redemption is refused for a
# minute. A known denial of service, accepted so that a distributed guess cannot run;
# not to be "fixed" into a per-source limit (§2.6.4).
WRONG_CODES = Limiter(60, 60, name="routes.device_codes.WRONG_CODES")
BREAKER_SECONDS = 60
_breaker = {"until": 0.0}  # monotonic time until which every redemption is refused


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Pick(Strict):
    number: int = Field(ge=10, le=99)


class Redeem(Strict):
    code: str = Field(min_length=1, max_length=32)
    next: str | None = None  # an unsafe value, of any length, becomes `/` (§2.6.5)


def _creator(caller: Caller) -> str:
    """The cookie session of a human: the only kind of caller that makes a code."""
    if caller.kind != "human":
        raise humans_only("device codes are for humans")
    if caller.human_session is None:
        raise forbidden(message="device codes need a dashboard session")
    return caller.human_session


def _require_enabled(request: Request) -> None:
    with engine_of(request).begin() as conn:
        if not sign_in_settings.device_code_enabled(conn, settings_of(request)):
            raise ApiError(
                403, "forbidden", "device codes are switched off", {"reason": "method_disabled"}
            )


async def _hold(
    engine: Engine, read: Callable[[], dict[str, Any]], wait: int, key: str
) -> dict[str, Any]:
    """Answer at once, or with `wait` hold until the status changes (§8.3)."""
    first = await run_in_threadpool(read)
    if wait == 0 or first["status"] in ("used", "denied", "expired"):
        return first
    # One long-poll per session or pending cookie: a newer one supersedes it (`wakeups.held`).
    # The code's writers ring the key (`ring_code`); expiry, which nothing writes, is the
    # fallback's to see.
    deadline = time.monotonic() + wait
    hold = await wakeups.held(engine, "device", wait_key=key, ring_key=key, poll=POLL)
    current = first
    try:
        # A stopping hub answers with what it has; the client simply waits again (§8.3).
        while time.monotonic() < deadline and not longpoll.stopping.is_set():
            # Before every pause: a wait that was superseded is not woken to end a pause, and a
            # superseded wait does not sleep (the fallback, 2 s on PostgreSQL, or the poll).
            if hold.superseded:
                break
            await hold.pause(deadline - time.monotonic())
            # Right after the pause, before the read: a displaced pending wait whose sign-in
            # completed meanwhile no longer finds its row (the pending hash is cleared), and the
            # read would answer 404 before the decision below.
            if hold.superseded:
                break
            current = await run_in_threadpool(read)
            if current["status"] != first["status"]:
                break
        # The one place a held wait answers superseded, however the loop ended: after the
        # registration (which can use up the budget, so the loop does not run), after a pause,
        # after the read (a replacement can register during it), at the deadline, when the hub
        # stops. A superseded wait answers superseded even when its read found the status
        # changed: the wait that took over owns what came in (§8.3), as the events waits do.
        if hold.superseded:
            return {**current, "superseded": True}
        return current
    finally:
        hold.close()


# --- the signed-in device (A) --------------------------------------------------------


@router.post("/device-codes")
def create_code(request: Request, caller: AnyCaller) -> JSONResponse:
    session_hash = _creator(caller)
    _require_enabled(request)
    wait = CODES_BY_HUMAN.hit(caller.principal_id)
    if wait:
        raise rate_limited(wait)
    with engine_of(request).begin() as conn:
        row, code = device_codes.create(conn, caller.principal_id, session_hash)
    public = settings_of(request).public_url
    return JSONResponse(
        {
            "id": row.id,
            "code": "-".join(code[i : i + 4] for i in range(0, len(code), 4)),
            # In the fragment, which no request carries: no log, proxy or Referer sees it.
            "url": f"{public}/sign-in/code#c={code}",
            "expires_at": clock.rfc3339(row.expires_at),
        },
        status_code=201,
    )


@router.get("/device-codes/{code_id}")
async def get_code(code_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    session_hash = _creator(caller)
    # Off the event loop (hub/context/persistence.md, tests/test_no_sync_db_on_loop.py), in the
    # same place, so the checks keep their order.
    await run_in_threadpool(_require_enabled, request)
    wait = wait_of(request)
    engine = engine_of(request)

    def read() -> dict[str, Any]:
        with engine.begin() as conn:
            row = device_codes.of_creator(conn, code_id, session_hash)
            if row is None:
                raise not_found()
            return device_codes.creator_view(row, clock.now())

    return JSONResponse(await _hold(engine, read, wait, f"code:{session_hash}"))


@router.post("/device-codes/{code_id}/approve")
def approve_code(code_id: str, body: Pick, request: Request, caller: AnyCaller) -> JSONResponse:
    session_hash = _creator(caller)
    _require_enabled(request)
    with engine_of(request).begin() as conn:
        row = device_codes.of_creator(conn, code_id, session_hash, lock=True)
        if row is None:
            raise not_found()
        if device_codes.status(row, clock.now()) != "redeemed":
            raise ApiError(409, "conflict", "the code is not waiting for an approval")
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        right = device_codes.approve(conn, row, body.number)
    if not right:
        raise device_codes.code_invalid()  # the wrong pick denied it (number matching)
    return _creator_answer(request, code_id, session_hash)


@router.post("/device-codes/{code_id}/deny")
def deny_code(code_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _deny(request, caller, code_id)


@router.delete("/device-codes/{code_id}")
def cancel_code(code_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _deny(request, caller, code_id)


def _deny(request: Request, caller: Caller, code_id: str) -> JSONResponse:
    session_hash = _creator(caller)
    _require_enabled(request)
    with engine_of(request).begin() as conn:
        row = device_codes.of_creator(conn, code_id, session_hash, lock=True)
        if row is None:
            raise not_found()
        if device_codes.status(row, clock.now()) in ("waiting", "redeemed"):
            device_codes.deny(conn, row)
    return _creator_answer(request, code_id, session_hash)


def _creator_answer(request: Request, code_id: str, session_hash: str) -> JSONResponse:
    with engine_of(request).begin() as conn:
        row = device_codes.of_creator(conn, code_id, session_hash)
        return JSONResponse(device_codes.creator_view(row, clock.now()))


# --- the new device (B) --------------------------------------------------------------


def _breaker_shut_for() -> float:
    """Seconds the instance-wide breaker still refuses every redemption; across replicas on
    PostgreSQL, where a trip on one shuts all of them (replicas.md 2bd65fec)."""
    if shared_counts.active():
        return shared_counts.until("routes.device_codes.breaker", "instance") - time.time()
    return _breaker["until"] - time.monotonic()


def _trip_breaker() -> None:
    if shared_counts.active():
        shared_counts.set_until(
            "routes.device_codes.breaker", "instance", time.time() + BREAKER_SECONDS
        )
        return
    _breaker["until"] = time.monotonic() + BREAKER_SECONDS


@router.post("/device-login")
def redeem_code(body: Redeem, request: Request) -> JSONResponse:
    anonymous.entry(request)
    _require_enabled(request)
    origin = origin_of(request)
    tripped = _breaker_shut_for()
    if tripped > 0:
        raise rate_limited(max(1, int(tripped + 0.999)))
    wait = REDEEM_BY_ADDRESS.hit(origin.limit_key)
    if wait:
        raise rate_limited(wait)
    with engine_of(request).begin() as conn:
        redeemed = device_codes.redeem(
            conn,
            body.code,
            address=origin.address,
            user_agent=request.headers.get("user-agent"),
            device_cookie=request.cookies.get(sessions.DEVICE_COOKIE),
            next_route=paths.safe_next(body.next),
        )
    if redeemed is None:
        WRONG_CODES.hit("instance")
        if WRONG_CODES.blocked("instance"):
            # 60 wrong codes within a minute: every redemption is refused for a minute.
            _trip_breaker()
        raise device_codes.code_invalid()
    row, pending = redeemed
    response = JSONResponse(
        {
            "status": "redeemed",
            "expires_at": clock.rfc3339(row.expires_at),
            "match_number": row.match_number,
        }
    )
    response.set_cookie(
        PENDING_COOKIE,
        pending,
        max_age=int(device_codes.LIFETIME.total_seconds()),
        path=PENDING_PATH,
        secure=origin.tls,
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/device-login")
async def watch_redemption(request: Request) -> JSONResponse:
    anonymous.entry(request)
    await run_in_threadpool(_require_enabled, request)  # off the event loop, as in get_code
    wait = wait_of(request)
    pending = request.cookies.get(PENDING_COOKIE)
    engine = engine_of(request)

    def read() -> dict[str, Any]:
        with engine.begin() as conn:
            row = device_codes.of_pending(conn, pending)
            if row is None:
                raise not_found()
            return device_codes.pending_view(conn, row, clock.now())

    key = f"pending:{device_codes.digest(pending or secrets.token_hex(8))}"
    return JSONResponse(await _hold(engine, read, wait, key))


@router.post("/device-login/complete")
def complete_redemption(request: Request) -> JSONResponse:
    anonymous.entry(request)
    _require_enabled(request)
    origin = origin_of(request)
    pending = request.cookies.get(PENDING_COOKIE)
    with engine_of(request).begin() as conn:
        # A suspended account first (§16.8), before the state, and before the code's row
        # lock: the suspension holds the account lock when it denies the open codes.
        seen = device_codes.of_pending(conn, pending)
        if seen is not None:
            moderation.refuse_suspended(conn, seen.human_id)
        row = device_codes.of_pending(conn, pending, lock=True)
        if row is None:
            raise not_found()
        if device_codes.status(row, clock.now()) != "approved":
            raise ApiError(409, "conflict", "the code is not approved")
        end_presented(conn, request.cookies.get(SESSION_COOKIE))
        user_agent = request.headers.get("user-agent")
        session_id, csrf, _, state = device_codes.complete(
            conn, row, address=origin.address, user_agent=user_agent, hub=settings_of(request)
        )
        device = None
        if state == "full":
            device = sessions.remember_device(
                conn, row.human_id, request.cookies.get(sessions.DEVICE_COOKIE)
            )
            answer: dict[str, Any] = {
                "member": member_of(conn, row.human_id),
                "next": row.next or "/",
            }
        else:
            # the second step is owed (§2.8.2)
            answer = pending_answer(
                state, second_factor.via(conn, settings_of(request), row.human_id)
            )
    response = JSONResponse(answer)
    set_session_cookies(response, request, session_id, csrf, device)
    response.delete_cookie(
        PENDING_COOKIE, path=PENDING_PATH, secure=origin.tls, httponly=True, samesite="strict"
    )
    return response


# --- the login page --------------------------------------------------------------------


@router.get("/methods")
def methods(request: Request) -> JSONResponse:
    """What the login page may show (§2.6.1); nothing about any account. `registration`
    is the mode in effect (§2.7: `allowlist` with an entry or `open`, with complete, enabled
    mail, which `effective_mode` already folds in), never the entries of the lists; `terms` the
    instance's or `null`. Over TLS, as every endpoint of §2.6 (§2.5)."""
    hub = settings_of(request)
    require_secure_transport(origin_of(request), hub.allow_plain_http)
    with engine_of(request).begin() as conn:
        device_code = sign_in_settings.device_code_enabled(conn, hub)
        offered = sign_in_settings.view(conn, hub)
        email_link = offered["email_link_available"]
        password_reset = offered["password_reset_available"]
        providers = sign_in_settings.offered_providers(conn, hub)  # §2.11.1
        env = hub.registration or registration.RegistrationEnvironment()
        resolved = registration.resolve(
            conn, env, registration.mail_ready(conn, hub), hub.public_url
        )
    terms = resolved.value("terms")
    return JSONResponse(
        {
            "password": True,
            "device_code": device_code,
            "email_link": email_link,
            # Whether "Forgot password?" is shown (§2.10); never whether an account could use it.
            "password_reset": password_reset,
            # An allowlist with both lists empty admits nobody: no way in is shown (§2.7);
            # nor while a maintenance window runs, which refuses registration (§16.12).
            "registration": resolved.effective_mode in ("allowlist", "open")
            and "allowlist" not in resolved.missing
            and not maintenance.running_now(engine_of(request)),
            "terms": terms if isinstance(terms, dict) else None,
            # The sign-in providers on offer, in the order of §2.11.1; nothing about any account.
            "providers": providers,
        }
    )
