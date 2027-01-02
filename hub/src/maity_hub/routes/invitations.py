"""Invitations for humans (docs/api.md §3.4): issue, list and revoke them in a project,
the public page behind the link, and accepting it.

A join link brings an agent; an invitation brings a person. The token is 128 bits,
shown once in the `url` and stored as its hash. An unknown, used, expired or revoked
token is one uniform `not_found`, on the page and on accept alike.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, and_, insert, or_, select
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    clock,
    events,
    idempotency,
    invitation_mail,
    invitations,
    namespace,
    paging,
    project_roles,
    registration,
    restricted,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.access import membership
from maity_hub.codes import digest, new_token
from maity_hub.db import retrying
from maity_hub.deps import HumanCaller, engine_of, origin_of, settings_of
from maity_hub.errors import ApiError, invalid, not_found, project_closed, rate_limited
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.mail import address
from maity_hub.models import Strict
from maity_hub.namespace import ProjectRoute
from maity_hub.plain_text import plain
from maity_hub.policy import CLOSED_STATES
from maity_hub.routes.joins import EXCHANGE_BY_ADDRESS
from maity_hub.scopes import OUTSIDE, PROXY_IS_FOR_AGENTS

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200


class InvitationIn(Strict):
    # `outside` is read only to be refused by name (§2.3 "Outside", `_check`).
    trust: Literal["owner", "admin", "member", "guest", "outside"] = "member"
    role: str = "coder"  # a built-in role or one of the project's (§2.3)
    address: str | None = None
    handle: str | None = None  # a person's handle or live alias, instead of `address` (§3.4)
    ttl_seconds: int = invitations.TTL_DEFAULT
    note: str | None = None
    via: Literal["join", "public"] | None = None


def _check(body: InvitationIn) -> None:
    errors: dict[str, str] = {}
    if body.trust == OUTSIDE:  # only an outsider's join gives it (§2.3 "Outside")
        errors["trust"] = OUTSIDE
    if body.handle is not None and body.address is not None:
        errors["handle"] = "with_address"
    if body.address is not None and not address.valid(body.address.strip()):
        errors["address"] = "invalid"
    if not invitations.TTL_MIN <= body.ttl_seconds <= invitations.TTL_MAX:
        errors["ttl_seconds"] = "out_of_range"
    # The character check first: a lone surrogate (Cs) cannot be encoded for the size.
    if body.note is not None and not plain(body.note, keep="\n\t"):
        errors["note"] = "control_character"  # several lines, plain text (§1.7.1)
    elif body.note is not None and len(body.note.encode()) > invitations.NOTE_MAX:
        errors["note"] = "invalid"
    if errors:
        raise invalid(errors)


def _via(request: Request, body: InvitationIn) -> str:
    """The host of the link: the join host when one is configured and `via` does not say
    otherwise (§3.4); `join` without one is `invalid`."""
    settings = settings_of(request)
    via = body.via or ("join" if settings.join_url else "public")
    if via == "join" and settings.join_url is None:
        raise invalid({"via": "no_join_host"}, "this hub has no join host")
    return via


def _url(request: Request, via: str, token: str) -> str:
    """`https://<join host>/i/<token>`, a redirect to the page (§1.1), or the page's own."""
    settings = settings_of(request)
    if via == "join" and settings.join_url is not None:
        return f"{settings.join_url}/i/{token}"
    return f"{settings.public_url}/invite/{token}"


def _load(conn: Connection, invitation_id: str) -> dict[str, Any]:
    """The invitation as created, for a replay and a revocation's answer: an invitation by
    handle with its `invitee` as the person is now."""
    row = conn.execute(select(t.invitation).where(t.invitation.c.id == invitation_id)).one()
    slug = namespace.name_of(conn, row.project_id)
    found = invitations.view(row, str(slug))
    if row.invitee_id is not None:
        found["invitee"] = _invitee_view(conn, row.invitee_id)
    return found


def _invitee_view(conn: Connection, human_id: str) -> dict[str, Any]:
    person = conn.execute(
        select(t.human.c.handle, t.human.c.display_name).where(t.human.c.id == human_id)
    ).one()
    return {"handle": person.handle, "display_name": person.display_name}


idempotency.register(
    "invitation",
    idempotency.plain(_load),
    # the invitations list is the member admins' (§3.2)
    idempotency.in_project(
        idempotency.column_of(t.invitation), lambda _conn, mine, _id: mine.may("members:admin")
    ),
)


@router.post("/projects/{owner}/{slug}/invitations", status_code=201)
def create_invitation(
    slug: str, body: InvitationIn, request: Request, caller: HumanCaller
) -> JSONResponse:
    _check(body)
    via = _via(request, body)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine.require("members:admin")
        # Counted before the handle is looked at, so that a refused handle costs an attempt
        # too, and probing handles is held to the same rate as issuing (§3.4); a body `_check`
        # refused never gets here and costs nothing.
        wait = invitations.PER_PROJECT.hit(mine.project.id)
        if wait:
            raise rate_limited(wait)
        person_id = None
        if body.handle is not None:
            # The person's account lock, shared, before the project's lock, in the order
            # `write_guard` gives every human transaction: a deletion of the account takes it
            # first, so the issue and the deletion go in turn (`invitations.invitee`).
            person_id = invitations.bound(conn, body.handle)
            write_guard.share(conn, person_id)
        # Under the lock `PUT …/roles` holds, so a role it removes is never invited to.
        project = events.lock_project(conn, mine.project.id)
        if project_roles.base_of(project, body.role) is None:
            raise invalid({"role": "unknown"}, "the project has no such role")
        if body.role == "proxy":  # an invitation is a person's, and a proxy is an agent (§2.3)
            raise invalid({"role": PROXY_IS_FOR_AGENTS}, "the role proxy is for agents only")
        if not invitations.may_issue(body.trust, body.role, mine.trust, mine.role_base):
            raise ApiError(
                403,
                "forbidden",
                "only an owner grants trust owner or admin",
                {"reason": "owner_only"},
            )
        person = (
            invitations.invitee(conn, person_id, mine.project.id) if person_id is not None else None
        )
        # "Once" and the ten, past both for a person who follows the inviter (§3.4); an
        # invitation by address meets neither.
        exempt = (
            invitations.person_limits(conn, caller.principal_id, person.id)
            if person is not None
            else False
        )
        token = new_token()  # an invitation by handle keeps one too, which nobody is given
        now = clock.now()
        invitation_id = new_id("invitation")
        given = body.address.strip() if body.address is not None else None
        name = namespace.full_name(conn, mine.project)
        request_id = (
            invitations.file_request(
                conn, mine, caller, invitation_id, person, name, body.trust, body.role, body.note
            )
            if person is not None
            else None
        )
        conn.execute(
            insert(t.invitation).values(
                id=invitation_id,
                project_id=mine.project.id,
                trust=body.trust,
                role=body.role,
                address=given,
                address_normalized=registration.normalized(given) if given else None,
                note=body.note or None,
                token_hash=digest(token),
                created_by=caller.principal_id,
                created_at=now,
                expires_at=now + timedelta(seconds=body.ttl_seconds),
                via=via,
                handle=person.handle if person is not None else None,
                invitee_id=person.id if person is not None else None,
                request_id=request_id,
                exempt=exempt,
            )
        )
        if person is not None:  # an exempt one counts for "once" too (§3.4)
            invitations.remember_once(conn, caller.principal_id, person.id, now)
        row = conn.execute(select(t.invitation).where(t.invitation.c.id == invitation_id)).one()
        invitations.announce(conn, "invitation_created", row, caller.actor(mine.id))
        if person is not None:  # answered in the person's inbox, never by link (§3.4)
            return idempotency.Outcome(201, "invitation", invitation_id, _load(conn, row.id))
        url = _url(request, via, token)
        if given is not None:
            invitation_mail.send(
                conn, invitation_id=invitation_id, to=given, url=url, hub=settings_of(request)
            )
        return idempotency.Outcome(
            201, "invitation", invitation_id, invitations.view(row, name, url)
        )

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/projects/{owner}/{slug}/invitations")
def list_invitations(
    slug: str,
    request: Request,
    caller: HumanCaller,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    """Open ones, and those used, revoked, voided or expired within the last 30 days,
    each by its own time (§3.4)."""
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("members:admin")
        c = t.invitation.c
        since = clock.now() - invitations.LISTED_FOR
        query = select(t.invitation).where(
            c.project_id == mine.project.id,
            or_(  # each ended one by the time it ended; an open one has not expired
                c.used_at >= since,
                c.revoked_at >= since,
                c.voided_at >= since,
                c.declined_at >= since,
                and_(
                    c.used_at.is_(None),
                    c.revoked_at.is_(None),
                    c.voided_at.is_(None),
                    c.declined_at.is_(None),
                    c.expires_at >= since,
                ),
            ),
        )
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor)
            query = query.where(
                or_(c.created_at < after_at, and_(c.created_at == after_at, c.id < after_id))
            )
        rows = conn.execute(query.order_by(c.created_at.desc(), c.id.desc()).limit(limit + 1)).all()
        page = rows[:limit]
        next_cursor = paging.cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
        name = namespace.full_name(conn, mine.project)
        current = invitations.handles_now(conn, page)
        items = [invitations.view(r, name, handle=current.get(r.id)) for r in page]
        return JSONResponse({"items": items, "next_cursor": next_cursor})


@router.delete("/projects/{owner}/{slug}/invitations/{invitation_id}")
def revoke_invitation(
    slug: str, invitation_id: str, request: Request, caller: HumanCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine.require("members:admin")
        # Under the project's lock, as accept takes it: an accept and a revocation go in
        # turn, and of two revocations only the first writes and tells (§3.4).
        events.lock_project(conn, mine.project.id)
        row = conn.execute(
            select(t.invitation).where(
                t.invitation.c.id == invitation_id, t.invitation.c.project_id == mine.project.id
            )
        ).first()
        if row is None:
            raise not_found()
        found = invitations.state(row)
        if found not in ("open", "revoked"):
            raise ApiError(
                409,
                "invalid_transition",
                f"a {found} invitation cannot be revoked",
                {"from": found, "to": "revoked"},
            )
        if found == "open":
            invitations.revoke(conn, row, caller.actor(mine.id))
        return idempotency.Outcome(200, "invitation", row.id, _load(conn, row.id))

    return idempotency.run(engine_of(request), request, caller, action)


def _open(conn: Connection, token: str) -> Any:
    """The open invitation behind a token, or the uniform `not_found`. An invitation by
    handle has a token that nobody was given, and is answered in the person's inbox only."""
    row = conn.execute(
        select(t.invitation).where(t.invitation.c.token_hash == digest(token))
    ).first()
    if row is None or row.invitee_id is not None or invitations.state(row) != "open":
        raise not_found()
    return row


def _logo_url(conn: Connection, request: Request, project: Any) -> str | None:
    from maity_hub import images

    shown = images.views(conn, [project.id]).get(project.id, {})
    if not shown.get("logo", {}).get("available"):
        return None
    name = namespace.full_name(conn, project)
    return f"{settings_of(request).public_url}/api/v1/projects/{name}/logo"


@router.get("/invitations/{token}")
async def invitation_page(token: str, request: Request) -> JSONResponse:
    """What the dashboard's `/invite/<token>` shows (§3.4), the same for every reader."""
    wait = await run_in_threadpool(EXCHANGE_BY_ADDRESS.hit, origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    engine = engine_of(request)
    hub = settings_of(request)

    def run() -> dict[str, Any]:
        with engine.begin() as conn:
            row = _open(conn, token)
            project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
            inviter = conn.execute(
                select(t.human.c.display_name, t.human.c.handle).where(
                    t.human.c.id == row.created_by
                )
            ).first()
            env = hub.registration or registration.RegistrationEnvironment()
            resolved = registration.resolve(
                conn, env, registration.mail_ready(conn, hub), hub.public_url
            )
            return {
                "project": {
                    "slug": project.slug,
                    "full_name": namespace.full_name(conn, project),
                    "name": project.name,
                    "logo_url": _logo_url(conn, request, project),
                },
                "trust": row.trust,
                "role": row.role,
                # The handle beside the display name: a name alone can imitate someone (§3.4).
                "invited_by": {
                    "display_name": inviter.display_name if inviter is not None else None,
                    "handle": inviter.handle if inviter is not None else None,
                },
                "note": row.note,
                "expires_at": clock.rfc3339(row.expires_at),
                "address_bound": row.address is not None,
                "registration": _registration(conn, row, project, resolved),
                # From the project and the invitation alone, as `registration` (§3.4).
                "restricted_texts": restricted.invitation_enters(project, row.trust),
            }

    return JSONResponse(await run_in_threadpool(run))


def _registration(conn: Connection, row: Any, project: Any, resolved: Any) -> str:
    """From the instance and the invitation alone, never from who reads (§3.4)."""
    if not resolved.mail_ready:
        return "sign_in_only"  # no registration without mail, whatever the mode
    if resolved.effective_mode == "open":
        return "sign_in_or_register"
    if row.address is not None and invitations.admits(conn, row, project):
        return "sign_in_or_register"
    return "sign_in_only"


@router.post("/invitations/{token}/accept", status_code=201)
async def accept_invitation(token: str, request: Request, caller: HumanCaller) -> JSONResponse:
    """§3.4: one transaction, under the project's lock. A refusal that changes the
    invitation (used up, voided) is committed before it is answered."""
    wait = await run_in_threadpool(EXCHANGE_BY_ADDRESS.hit, origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    engine = engine_of(request)

    def run() -> tuple[ApiError | None, dict[str, Any] | None]:
        with events.transaction(engine) as conn:
            # Before any side effect (§2.7.5): a pending account learns nothing of the token.
            status = conn.execute(
                select(t.human.c.account_status).where(t.human.c.id == caller.human_id)
            ).scalar_one()
            if status != "active":
                return _refused("account_pending", "the account waits for approval")
            # §2.6.5: only a session in good standing accepts. Checked before the token is
            # looked up, as the pending account above: such a session learns nothing of the
            # token, and no refusal below (used up, voided) changes the invitation for it.
            unstanding = invitations.standing_refusal(conn, caller)
            if unstanding is not None:
                return unstanding, None
            row = _open(conn, token)
            project = events.lock_project(conn, row.project_id)
            row = _open(conn, token)  # as it is under the lock: a second accept loses
            return _accept(conn, row, project, caller)

    refusal, member = await run_in_threadpool(retrying, run)
    if refusal is not None:
        raise refusal
    return JSONResponse(member, status_code=201)


def _accept(
    conn: Connection, row: Any, project: Any, caller: Any
) -> tuple[ApiError | None, dict[str, Any] | None]:
    if project.state in CLOSED_STATES:
        return project_closed(project.state), None
    if row.address_normalized is not None and (
        invitations.account_address(conn, caller.human_id) != row.address_normalized
    ):
        return _refused("invitation_address_mismatch", "this invitation is for another address")
    outsider = Actor(None, via=caller.via, human_id=caller.human_id)
    already = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == caller.human_id,
            t.membership.c.active.is_(True),
        )
    ).scalar()
    if already is not None:
        if row.address_normalized is not None:  # for this person alone: used up
            invitations.use(conn, row, caller.human_id, caller.actor(already))
        return invalid({"token": "already_member"}, "you are a member already"), None
    refusal = invitations.proxy_refusal(row)
    # Issued before the rule; it stays as it is (§2.3, §3.4). After `already_member` on
    # purpose: a member gets the answer of any invitation (1d1db73e).
    if refusal is not None:
        return refusal, None
    if not invitations.issuer_holds(conn, row):
        invitations.void(conn, row, outsider)
        return _refused("invitation_void", "the inviter can no longer grant this invitation")
    view = invitations.admit(conn, row, caller.human_id, caller.via, caller.actor)
    return None, view


def _refused(reason: str, message: str) -> tuple[ApiError, None]:
    return ApiError(403, "forbidden", message, {"reason": reason}), None
