"""`/me/notification-settings` and `/me/presence` (docs/api.md §18.4).

The settings are a human's own: an agent credential is `forbidden` with `humans_only`.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import Connection, select

from maity_hub import clock, events, unconfirmed
from maity_hub import tables as t
from maity_hub.auth import password_limits, second_factor
from maity_hub.auth.caller import Caller
from maity_hub.db import retrying
from maity_hub.deps import AnyCaller, engine_of, presence_caller, settings_of
from maity_hub.errors import forbidden, humans_only, invalid, not_found, rate_limited
from maity_hub.mail import address as addresses
from maity_hub.mail import settings as mail_settings
from maity_hub.member_views import member_view
from maity_hub.notifications import address, preferences, presence
from maity_hub.ratelimit import Attempt

router = APIRouter()


def _human(caller: Caller) -> str:
    """The session hash of the dashboard session that calls."""
    if caller.kind == "agent":
        raise humans_only("notification settings are a human's own")
    if caller.kind != "human" or caller.human_session is None:
        raise forbidden(message="notification settings need a dashboard session")
    return caller.human_session


def _context(conn: Connection, caller: Caller, session_hash: str) -> tuple[Any, Any]:
    human = conn.execute(select(t.human).where(t.human.c.id == caller.principal_id)).one()
    session = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == session_hash)
    ).one()
    return human, session


def _mail_ready(conn: Connection, request: Request) -> bool:
    hub = settings_of(request)
    # Not `mail_settings.ready`: `complete` alone, `enabled` not asked. Open (tsk-fr6hmpdabmgr).
    return mail_settings.resolve(conn, hub.mail, hub.secret_key).complete


@router.get("/me/notification-settings")
def get_settings(request: Request, caller: AnyCaller) -> JSONResponse:
    _human(caller)
    with engine_of(request).begin() as conn:
        return JSONResponse(preferences.view(conn, caller.principal_id, _mail_ready(conn, request)))


def _announce_language(conn: Connection, human_id: str) -> None:
    """§6.2: every project's agents see it at their next wake-up; it wakes nobody (§8.2)."""
    rows = conn.execute(
        select(t.membership)
        .where(t.membership.c.human_id == human_id, t.membership.c.active.is_(True))
        .order_by(t.membership.c.id)
    ).all()
    for row in rows:
        events.emit(
            conn,
            row.project_id,
            "member_updated",
            ["all"],
            {**member_view(conn, row), "changed": ["language"]},
            actor=events.Actor(None),
            subject=("member", human_id),
        )


@router.patch("/me/notification-settings")
def patch_settings(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    session_hash = _human(caller)
    hub = settings_of(request)
    # The key of the verification mail's counts (`known_sources.address_key`), before the
    # transaction that reads it.
    addresses.prepare(engine_of(request), hub.secret_key)

    def run() -> tuple[dict[str, Any], int]:
        with events.transaction(engine_of(request)) as conn:
            human, session = _context(conn, caller, session_hash)
            email = body.get("email")
            if (
                isinstance(email, dict)
                and "address" in email
                and unconfirmed.is_unconfirmed(conn, human.id)
            ):
                # Its address changes only through `POST /me/address-confirmation`, before any
                # side effect (§2.11.4).
                raise unconfirmed.refusal()

            def password_attempt() -> Attempt:
                # A current password counts in the address change's own bucket (§2.1).
                return Attempt(password_limits.ADDRESS_CHANGE, human.id)

            before = preferences.preferences(conn, human.id)["email"]["language"]
            status = preferences.patch(
                conn,
                human=human,
                session=session,
                body=body,
                signing_key=hub.mail.signing_key,
                public_url=hub.public_url,
                mail_ready=_mail_ready(conn, request),
                password_attempt=password_attempt,
                step_up=lambda: second_factor.require_step_up(conn, hub, caller),  # §2.8.4
                keeps_factor=lambda: second_factor.refuse_losing_the_address(conn, hub, human.id),
                step_up_if_asked=lambda: second_factor.step_up_if_asked(conn, hub, caller),
            )
            if preferences.preferences(conn, human.id)["email"]["language"] != before:
                _announce_language(conn, human.id)
            return preferences.view(conn, human.id, _mail_ready(conn, request)), status

    # Three first writes at once can end in a duplicate-key deadlock on MariaDB; the whole
    # transaction runs again (`db.retrying`), and a refusal (an error raised) is not retried.
    answer, status = retrying(run)
    return JSONResponse(answer, status_code=status)


@router.post("/me/notification-settings/email/verify")
def verify_from_dashboard(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    _human(caller)
    token = body.get("token")
    if set(body) != {"token"} or not isinstance(token, str):
        raise invalid({"token": "required"})
    hub = settings_of(request)
    addresses.prepare(engine_of(request), hub.secret_key)  # before the lock's transaction
    with engine_of(request).begin() as conn:
        # Another human's token is `not_found`, the same as an invalid one (§18.4).
        done = address.verify(
            conn,
            token,
            hub.mail.signing_key,
            hub.public_url,
            secret_key=hub.secret_key,
            human_id=caller.principal_id,
        )
        if not done:
            raise not_found()
        return JSONResponse(preferences.view(conn, caller.principal_id, True))


@router.post("/me/notification-settings/email/address-change/approve")
def approve_change(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    return _decide(request, caller, body, approve=True)


@router.post("/me/notification-settings/email/address-change/reject")
def reject_change(
    request: Request, caller: AnyCaller, body: Annotated[dict[str, Any], Body()]
) -> JSONResponse:
    return _decide(request, caller, body, approve=False)


def _decide(
    request: Request, caller: Caller, body: dict[str, Any], *, approve: bool
) -> JSONResponse:
    session_hash = _human(caller)
    if set(body) != {"id", "address"}:
        raise invalid({"body": "id_and_address"})
    hub = settings_of(request)
    addresses.prepare(engine_of(request), hub.secret_key)  # the key of the verification's counts
    with engine_of(request).begin() as conn:
        human, session = _context(conn, caller, session_hash)
        address.decide_held(
            conn,
            human=human,
            session=session,
            change_id=body["id"],
            address=body["address"],
            approve=approve,
            signing_key=hub.mail.signing_key,
            public_url=hub.public_url,
            step_up=lambda: second_factor.require_step_up(conn, hub, caller),  # §2.8.4
            keeps_factor=lambda: second_factor.refuse_losing_the_address(conn, hub, human.id),
        )
        return JSONResponse(preferences.view(conn, human.id, _mail_ready(conn, request)))


@router.post("/me/presence", status_code=204)
def post_presence(
    request: Request, caller: Annotated[Caller, Depends(presence_caller)]
) -> Response:
    """A dashboard tab says the human is present (§18.4): the mail hold's input only."""
    assert caller.human_session is not None  # presence_caller admits a cookie session only
    wait = presence.CALLS.hit(caller.human_session)
    if wait:
        raise rate_limited(wait)
    with engine_of(request).begin() as conn:
        presence.mark(conn, caller.human_session, clock.now())
    return Response(status_code=204)
