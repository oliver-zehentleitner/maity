"""Human login, logout, password change, the session and the session list (docs/api.md §2.1,
§2.6.5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, select, update
from starlette.concurrency import run_in_threadpool

from maity_hub import account_deletion, avatars, clock, paths, unconfirmed, write_guard
from maity_hub import tables as t
from maity_hub.auth import (
    anonymous,
    device_codes,
    email_links,
    mail_factor,
    oauth_signups,
    password_limits,
    password_resets,
    passwords,
    second_factor,
    sessions,
)
from maity_hub.auth.caller import (
    CSRF_COOKIE,
    SESSION_ABSOLUTE,
    SESSION_COOKIE,
    Caller,
    account_status_of,
    live_session_clause,
    presented_hash,
    session_expires_at,
)
from maity_hub.config import Settings
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, origin_of, settings_of
from maity_hub.errors import (
    ApiError,
    forbidden,
    humans_only,
    invalid,
    not_found,
    rate_limited,
    unauthenticated,
)
from maity_hub.mail import address as addresses
from maity_hub.member_views import human_member
from maity_hub.notifications import records
from maity_hub.notifications.address import void_pending_address
from maity_hub.ratelimit import Attempt, Limiter

router = APIRouter(prefix="/auth")

# Every attempt per source address; the one limit of the login that answers `429` (§2.1).
LOGIN_BY_ADDRESS = Limiter(10, 60, name="routes.auth.LOGIN_BY_ADDRESS")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Strict):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    # Where the dashboard goes afterwards; an unsafe value, of any length, becomes `/`
    # silently (§2.6.5).
    next: str | None = None


class PasswordChange(Strict):
    current: str = Field(min_length=1, max_length=1024)
    new: str = Field(min_length=1, max_length=1024)


def _set_cookies(response: Response, request: Request, session_id: str, csrf: str) -> None:
    # Secure follows the scheme the request actually arrived with (§2.5).
    secure = origin_of(request).tls
    max_age = int(SESSION_ABSOLUTE.total_seconds())
    response.set_cookie(
        SESSION_COOKIE,
        session_id,
        max_age=max_age,
        path="/",
        secure=secure,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=max_age, path="/", secure=secure, httponly=False, samesite="lax"
    )


def _clear_cookies(response: JSONResponse, request: Request) -> None:
    secure = origin_of(request).tls
    for name, httponly in ((SESSION_COOKIE, True), (CSRF_COOKIE, False)):
        response.delete_cookie(name, path="/", secure=secure, httponly=httponly, samesite="lax")


def member_of(conn: Connection, human_id: str) -> dict[str, Any]:
    row = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    own = {"interface_language": row.interface_language}  # the person's own, not the member view's
    return own | human_member(row, avatar_url=avatars.urls(conn, [row.id])[row.id])


@router.post("/login")
async def login(body: Login, request: Request) -> JSONResponse:
    anonymous.entry(request)
    origin = origin_of(request)
    wait = await run_in_threadpool(LOGIN_BY_ADDRESS.hit, origin.limit_key)  # off the loop
    if wait:
        raise rate_limited(wait)
    engine = engine_of(request)
    presented = request.cookies.get(SESSION_COOKIE)
    device = request.cookies.get(sessions.DEVICE_COOKIE)
    user_agent = request.headers.get("user-agent")

    hub = settings_of(request)
    next_route = paths.safe_next(body.next)

    def run() -> tuple[dict[str, Any], str, str, str | None]:
        # The known sources' key without an instance key, before the login's transaction (§2.1).
        addresses.prepare(engine, hub.secret_key)
        with engine.begin() as conn:
            row = account_of(conn, body.email)
            account = password_limits.account_key(
                conn, row.id if row is not None else None, addresses.normalized(body.email)
            )
            with password_limits.LoginAttempt(
                conn, hub, account, row.id if row is not None else None, origin.address
            ) as attempt:
                stored = row.password_hash if row is not None else None
                right = passwords.verify_password(body.password, stored or passwords.DUMMY_HASH)
                if not right or row is None or stored is None:
                    attempt.wrong()
                    raise unauthenticated("address or password is wrong")
            if row.deleted_at is not None:  # a deleted account never signs in (§2.9)
                raise unauthenticated("address or password is wrong")
            if row.suspended_at is not None:  # nor a suspended one, told nothing more (§16.8)
                raise unauthenticated("address or password is wrong")
            # The account's lock, shared, before any row of it: a sign-in has no session yet
            # to take it (`write_guard`), and a deletion of the account takes it exclusively
            # before anything else, so the two run one after the other; after the deletion
            # `sessions.create` finds the account gone.
            write_guard.share(conn, row.id)
            # The presented session first: it takes its human's account lock before any
            # row of theirs, and the addresses' pass may lock an expired session of theirs.
            end_presented(conn, presented)
            sessions.forget_expired_addresses(conn)
            session_id, csrf, _, state = second_factor.begin(
                conn,
                hub,
                row.id,
                method="password",
                address=origin.address,
                user_agent=user_agent,
                next_route=next_route,
            )
            if state != "full":
                # The sign-in is not complete: no member, no device cookie yet (§2.8.2).
                return (
                    pending_answer(state, second_factor.via(conn, hub, row.id)),
                    session_id,
                    csrf,
                    None,
                )
            return (
                {
                    "member": human_member(row, avatar_url=avatars.urls(conn, [row.id])[row.id]),
                    "next": next_route,
                },
                session_id,
                csrf,
                sessions.remember_device(conn, row.id, device),
            )

    answer, session_id, csrf, device_value = await run_in_threadpool(run)
    response = JSONResponse(answer)
    set_session_cookies(response, request, session_id, csrf, device_value)
    return response


def account_of(conn: Connection, given: str) -> Any:
    """The human whose address is `given`, verified or `disabled` after delivery failures, so a
    bounce never takes the password away (§2.1); compared as §2.6.3 compares."""
    return conn.execute(
        select(t.human)
        .join(t.notification_settings, t.notification_settings.c.human_id == t.human.c.id)
        .where(
            t.notification_settings.c.address_normalized == addresses.normalized(given),
            t.notification_settings.c.address_status.in_(("verified", "disabled")),
        )
    ).first()


def pending_answer(state: str, via: str = "totp") -> dict[str, Any]:
    """What a first factor answers when a step is still owed (§2.8.2, §2.8.5, §2.8.8)."""
    if state == "second_factor":
        life = mail_factor.LIFETIME if via == "email" else second_factor.SECOND_STEP
        return {
            "second_factor": "required",
            "via": via,
            "expires_in": int(life.total_seconds()),
        }
    return {"second_factor": "enrolment_required"}


def end_presented(conn: Connection, presented: str | None) -> None:
    """A browser that holds a session, of any human, has it ended before a new one is
    made; the new one never takes over a presented id (§2.6.5, session fixation).

    Ending it writes the record of the session's human (`records.session_ended`), who need
    not be the one signing in: that human's account lock is taken shared first, as every
    change of an account without its session takes it (`write_guard.share`). A deletion of
    that account then runs before or after this, never across it; after it, the session is
    ended already and nothing is written."""
    id_hash = presented_hash(presented)
    if id_hash is None:  # absent, empty or non-ASCII: names no session
        return
    which = t.human_session.c.id_hash == id_hash
    owner = conn.execute(
        select(t.human_session.c.human_id).where(which, t.human_session.c.ended_at.is_(None))
    ).scalar()
    if owner is None:
        return
    write_guard.share(conn, owner)
    sessions.end_where(conn, which, "logout")


def set_session_cookies(
    response: Response, request: Request, session_id: str, csrf: str, device: str | None
) -> None:
    """The cookies of a completed sign-in: the session's, and the device cookie when this
    browser held no value of the human yet (§2.6.5)."""
    _set_cookies(response, request, session_id, csrf)
    if device is not None:
        response.set_cookie(
            sessions.DEVICE_COOKIE,
            device,
            max_age=int(sessions.DEVICE_LIFETIME.total_seconds()),
            path="/",
            secure=origin_of(request).tls,
            httponly=True,
            samesite="lax",
        )


@router.post("/logout")
def logout(request: Request, caller: HumanCaller) -> JSONResponse:
    _require_cookie(caller)
    with engine_of(request).begin() as conn:
        complete = conn.execute(
            select(t.human_session.c.sign_in_complete).where(
                t.human_session.c.id_hash == caller.human_session
            )
        ).scalar_one()
        sessions.end_where(conn, t.human_session.c.id_hash == caller.human_session, "logout")
        # No member before the sign-in counts (§2.8.2).
        answer = {"member": member_of(conn, caller.principal_id)} if complete else {}
    response = JSONResponse(answer)
    _clear_cookies(response, request)
    # The browser's provider sign-up draft goes with its session: the cookie, on its own path,
    # so the draft can no longer be used and is deleted at its expiry (§2.1, §2.11.3).
    response.delete_cookie(
        oauth_signups.COOKIE,
        path=oauth_signups.COOKIE_PATH,
        secure=origin_of(request).tls,
        httponly=True,
        samesite="strict",
    )
    return response


@router.post("/password")
def change_password(body: PasswordChange, request: Request, caller: HumanCaller) -> JSONResponse:
    _require_cookie(caller)
    if len(body.new) < passwords.MIN_LENGTH:
        raise invalid({"new": "too_short"}, "a password has at least 12 characters")
    browser, system = sessions.describe(request.headers.get("user-agent"))
    with engine_of(request).begin() as conn:
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        row = conn.execute(select(t.human).where(t.human.c.id == caller.principal_id)).one()
        # A wrong current password counts in this call's own bucket (§2.1).
        with Attempt(password_limits.CHANGE, row.id) as attempt:
            if not passwords.verify_password(body.current, row.password_hash):
                attempt.wrong()
                raise invalid({"current": "mismatch"}, "the current password is wrong")
        conn.execute(
            update(t.human)
            .where(t.human.c.id == row.id)
            .values(password_hash=passwords.hash_password(body.new))
        )
        account_deletion.withdraw(conn, row.id, "password")  # §2.9
        sessions.end_where(
            conn,
            (t.human_session.c.human_id == row.id)
            & (t.human_session.c.id_hash != caller.human_session),
            "password_change",
        )
        # Every open device code of the human, the calling session's own included (§2.6.5,
        # §2.10): ending the other sessions voids only theirs.
        device_codes.void_open(conn, t.device_code.c.human_id == row.id)
        email_links.void_human(conn, row.id)
        # The reset links of the old password die with it, and so does an unconfirmed new
        # address (§2.10).
        password_resets.password_changed(conn, row.id)
        void_pending_address(conn, row.id)
        # A security notice with its mail at once, as a reset's (§2.1, §18.1).
        records.write(
            conn,
            row.id,
            "password_changed",
            {"ip": origin_of(request).address, "browser": browser, "os": system},
        )
        url = avatars.urls(conn, [row.id])[row.id]
        return JSONResponse({"member": human_member(row, avatar_url=url)})


@router.get("/session")
def session(request: Request, caller: HumanCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        return JSONResponse(session_body(conn, settings_of(request), caller))


def session_body(conn: Connection, settings: Settings, caller: Caller) -> dict[str, Any]:
    """`GET /auth/session`'s answer for a caller (§2.1), also the `session` part of
    `GET /bootstrap` (§5.4)."""
    if caller.kind != "human":
        raise forbidden(message="this endpoint is for humans")  # as `HumanCaller`
    _require_cookie(caller)
    row = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == caller.human_session)
    ).one()
    # An unconfirmed account's deadline and whether an `address_taken` left it without an
    # address (§2.11.4); the key only for such an account.
    waiting = unconfirmed.session_view(conn, row.human_id)
    extra: dict[str, Any] = {"unconfirmed": waiting} if waiting is not None else {}
    owed = second_factor.session_view(conn, settings, row)
    if owed is not None:
        if owed.get("via") == "email":
            extra = {"unconfirmed": waiting}  # `null` for a confirmed account (§2.8.2)
        return {**owed, **extra}  # no member before the step is done (§2.8.2)
    return {
        "member": member_of(conn, caller.principal_id),
        "csrf_token": row.csrf_token,
        "expires_at": clock.rfc3339(session_expires_at(row)),
        "session_id": row.public_id,
        # The dashboard offers "join link via <join host>" only when one is set.
        "join_url": settings.join_url,
        **extra,
    }


@router.get("/sessions")
def list_sessions(
    request: Request, caller: AnyCaller, ended: bool = Query(default=False)
) -> JSONResponse:
    current = _session_caller(caller)
    with engine_of(request).begin() as conn:
        return JSONResponse(_listing(conn, caller, current, with_ended=ended))


@router.delete("/sessions/{public_id}")
def end_session(public_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """Ends one of the caller's sessions, with every session it approved by device code;
    the current one is a logout. Idempotent: an ended session answers as it is."""
    current = _session_caller(caller)
    now = clock.now()
    with engine_of(request).begin() as conn:
        mine = _session(conn, current)
        status = account_status_of(conn, caller)  # a pending account's standing (§2.7.5)
        target = conn.execute(
            select(t.human_session).where(
                t.human_session.c.public_id == public_id,
                t.human_session.c.human_id == caller.principal_id,
            )
        ).first()
        if target is None:
            raise not_found()  # another human's session is not found either
        skipped: list[str] = []
        if sessions.ended(target, now) is None:
            reason = sessions.refusal(mine, target, now, account_status=status)
            if reason is not None:
                raise sessions.forbidden_to_end(reason)
            by = "logout" if target.id_hash == current else "revoked"
            chain = sessions.approved_by_chain(conn, caller.principal_id, target.public_id)
            live = [s for s in chain if sessions.ended(s, now) is None]
            # The same refusal per session of the chain: what the caller may not end is
            # skipped and named, never ended (§2.6.5).
            allowed = [
                s for s in live if sessions.refusal(mine, s, now, account_status=status) is None
            ]
            skipped = [s.public_id for s in live if s not in allowed]
            sessions.end(conn, [target], by)
            sessions.end(conn, allowed, "revoked")
        row = _session(conn, target.id_hash)
        sign_ins = records.sign_in_records(conn, caller.principal_id)
        answer = {
            **sessions.view(row, current, clock.now(), sign_ins, account_status=status),
            "skipped": skipped,
        }
    response = JSONResponse(answer)
    if target.id_hash == current:
        _clear_cookies(response, request)
    return response


@router.post("/sessions/{public_id}/confirm")
def confirm_session(public_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """ "This was me" (§2.6.5): confirms the sign-in of one of the caller's own sessions. It
    marks nothing read: a new sign-in is no bell item."""
    current = _session_caller(caller)
    with engine_of(request).begin() as conn:
        status = account_status_of(conn, caller)
        row = confirm(conn, caller.principal_id, current, public_id, account_status=status)
        sign_ins = records.sign_in_records(conn, caller.principal_id)
        return JSONResponse(
            sessions.view(row, current, clock.now(), sign_ins, account_status=status)
        )


def confirm(
    conn: Connection, human_id: str, current: str, public_id: str, *, account_status: str
) -> Any:
    """Confirm `public_id` from the session `current` in `conn`'s transaction and return
    the target as it now stands. Checked in the contract's order: an ended session or
    another human's is `not_found`, then `not_earlier`, then `not_in_good_standing`.

    The target is then held: one not yet in good standing by the conditional update that
    confirms it, every target by a locking read after it. An end that committed first
    leaves the read to find the session ended, and the call is `not_found` with nothing
    confirmed; an end that comes later waits for this transaction and ends a
    confirmed session. A target already in good standing keeps its standing as it is."""
    now = clock.now()
    mine = _session(conn, current)
    c = t.human_session.c
    target = conn.execute(
        select(t.human_session).where(
            c.public_id == public_id, c.human_id == human_id, c.sign_in_complete.is_(True)
        )
    ).first()
    if target is None or sessions.ended(target, now) is not None:
        raise not_found()
    if target.id_hash == mine.id_hash or not mine.created_at < target.created_at:
        raise sessions.forbidden_to_confirm("not_earlier")
    if not sessions.good_standing(mine, account_status=account_status):
        raise sessions.forbidden_to_confirm("not_in_good_standing")
    if not sessions.good_standing(target, account_status=account_status):
        conn.execute(
            update(t.human_session)
            .where(c.id_hash == target.id_hash, c.ended_at.is_(None), c.confirmed_at.is_(None))
            .values(confirmed_at=now, confirmed_by=mine.public_id)
        )
    held = conn.execute(
        select(t.human_session).where(c.id_hash == target.id_hash).with_for_update()
    ).one()
    if sessions.ended(held, clock.now()) is not None:
        raise not_found()  # ended meanwhile
    return held


@router.post("/sessions/end-others")
def end_others(request: Request, caller: AnyCaller) -> JSONResponse:
    """Every live session of the caller but the current one; from a session not in good
    standing only the others that are not in good standing either (§2.6.5). A session that
    still owes the second step or the enrolment (§2.8.2, §2.8.5) is in no list and is one of
    them all the same: whoever holds it holds a first factor of the account."""
    current = _session_caller(caller)
    with engine_of(request).begin() as conn:
        end_other_sessions(
            conn, caller.principal_id, current, account_status=account_status_of(conn, caller)
        )
        return JSONResponse(_listing(conn, caller, current, with_ended=False))


def end_other_sessions(
    conn: Connection, human_id: str, current: str, *, account_status: str
) -> None:
    """End the human's live sessions but `current`, as far as `current` may end them, in
    `conn`'s transaction. `account_status` is the human's: while the account waits for
    approval none of its sessions is in good standing (§2.7.5).

    The others are read once, finished sign-ins and unfinished ones in the same statement,
    and each row is held from that read on (`FOR UPDATE`). A second step that completes
    meanwhile (`sessions.complete_sign_in`, which gives the session a new cookie hash)
    either committed first, and the read waits for it and takes the session as it then
    stands, or comes later, waits for this transaction and finds the session ended. Who may
    end which is decided on the rows as held. They are ended by their public id, which a
    completion never changes, not by the cookie hash that was read.

    Only sessions live by `live_session_clause` are read: one that expired, by its age or by
    its idle time, ended at its expiry and keeps that end."""
    now = clock.now()
    mine = _session(conn, current)
    c = t.human_session.c
    others = conn.execute(
        select(t.human_session)
        .where(c.human_id == human_id, c.public_id != mine.public_id, live_session_clause(now))
        .order_by(c.public_id)  # one order for two such calls of one human
        .with_for_update()
    ).all()
    allowed = [
        row.public_id
        for row in others
        if sessions.refusal(mine, row, now, account_status=account_status) is None
    ]
    sessions.end_where(conn, c.public_id.in_(allowed), "end_others")


def _session_caller(caller: Caller) -> str:
    """The session list is a human's alone: no agent or runner credential lists or ends
    a session, whatever it holds (§2.6.5)."""
    if caller.kind != "human":
        raise humans_only("the session list is for humans")
    return _require_cookie(caller)


def _session(conn: Connection, id_hash: str) -> Any:
    return conn.execute(select(t.human_session).where(t.human_session.c.id_hash == id_hash)).one()


def _listing(conn: Connection, caller: Caller, current: str, *, with_ended: bool) -> dict[str, Any]:
    now = clock.now()
    human_id = caller.principal_id
    rows = sessions.listing(conn, human_id, current, with_ended=with_ended)
    sign_ins = records.sign_in_records(conn, human_id)
    status = account_status_of(conn, caller)
    return {
        "items": [sessions.view(row, current, now, sign_ins, account_status=status) for row in rows]
    }


def _require_cookie(caller: Caller) -> str:
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    return caller.human_session


class Reauthenticate(Strict):
    password: str = Field(min_length=1, max_length=1024)


@router.post("/reauthenticate")
def reauthenticate(body: Reauthenticate, request: Request, caller: HumanCaller) -> JSONResponse:
    """The password given again on this session: the proof of §2.8.1 for ten minutes.
    A wrong one counts in this call's own bucket (§2.1)."""
    _require_cookie(caller)
    with (
        engine_of(request).begin() as conn,
        Attempt(password_limits.REAUTHENTICATE, caller.principal_id) as attempt,
    ):
        try:
            until = second_factor.reauthenticate(conn, caller, body.password)
        except ApiError:
            attempt.wrong()
            raise
    return JSONResponse({"valid_until": clock.rfc3339(until)})
