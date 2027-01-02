"""`GET /me` (docs/api.md §5.1) and `GET /me/export` (§2.9)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import Connection, select

from maity_hub import (
    account_deletion,
    avatars,
    clock,
    db,
    events,
    export,
    first_steps,
    forge_identity,
    handles,
    images,
    inbox,
    instances,
    maintenance,
    moderation,
    namespace,
    stars,
    start_tabs,
    unconfirmed,
    unconfirmed_purge,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.admin import is_instance_admin
from maity_hub.auth import password_limits, passwords, second_factor
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, engine_of, origin_of, settings_of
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
from maity_hub.member_views import (
    agent_member,
    human_member,
    isolated,
    meat_proxy_member,
    paused,
)
from maity_hub.models import Strict
from maity_hub.notifications import preferences
from maity_hub.principals import handles_of
from maity_hub.ratelimit import Attempt, Limiter

router = APIRouter()

# One export per account in 10 minutes (§2.9): the document reads every project the
# human was ever in, so a loop of it is a load on the hub, not a convenience.
EXPORTS = Limiter(1, 600, name="routes.me.EXPORTS")
# `POST /me/address-confirmation/confirm`: 10 per minute per source address (§2.11.7), every
# attempt, token or code, in a bucket of its own; beside the 5 wrong codes per link.
CONFIRMS_BY_ADDRESS = Limiter(10, 60, name="routes.me.CONFIRMS_BY_ADDRESS")


@router.get("/me")
def me(request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        body = me_body(conn, caller)
    body["server_time"] = clock.rfc3339(clock.now())
    return JSONResponse(body)


def me_body(conn: Connection, caller: Caller) -> dict[str, Any]:
    """`GET /me`'s answer without `server_time` (§5.1), also the `me` part of
    `GET /bootstrap` (§5.4), which adds it as this route does."""
    if caller.kind == "human":
        assert caller.human_id is not None
        body = human_body(conn, caller.human_id)
    else:
        agent = conn.execute(
            select(t.agent_profile).where(t.agent_profile.c.id == caller.agent_id)
        ).one()
        projects, members = _agent_projects(conn, caller)
        body = {
            "member": {
                **agent_member(
                    agent,
                    avatar_url=None,
                    owner_handle=handles_of(conn, [agent.owner_id])[agent.owner_id],
                ),
                # The calling instance's own id (§5.1, §6.17): one credential, one instance.
                "instance": caller.instance,
                "aliases": handles.aliases(conn, [agent.id])[agent.id],
                **avatars.state(conn, agent.id),
                "avatar_motif": agent.avatar_motif,
            },
            "projects": projects,
            # An isolated agent's way to learn why its calls are refused (§6.2): the one
            # membership's, for an instance in one project as before; with several, no
            # membership is the instance's, and each entry of `projects` carries its own.
            "membership": {"isolated": isolated(members[0])} if len(members) == 1 else None,
        }
    # The hub's maintenance window, for every caller whatever its owner chose (§16.12).
    body["maintenance"] = maintenance.view(maintenance.current(conn))
    return body


def human_body(conn: Connection, human_id: str) -> dict[str, Any]:
    """A human's `/me` without `server_time`; also the answer of `POST /me/limit`."""
    human = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    # A pending account is a member of nothing (§2.7.5).
    projects = _human_projects(conn, human.id) if human.account_status == "active" else []
    return {
        "member": {
            **human_member(human, avatar_url=None),
            "aliases": handles.aliases(conn, [human.id])[human.id],
            **avatars.state(conn, human.id),
            "instance_admin": is_instance_admin(conn, human.id),
            **meat_proxy_member(human.meat_proxy_lead, human.meat_proxy_hands),
            # The person's own page, whatever it shows to others (§16.9).
            "public_profile": human.public_profile,
            "public_presence": human.public_presence,
            "public_stats": human.public_stats,
            "public_agents": human.public_agents,
            "public_bio": human.public_bio,
            "website": human.website,
            "social": human.social or {},
            "links_visible": human.links_visible,
            "account_status": human.account_status,
            "interface_language": human.interface_language,
            # The account's time zone, the one value of §18.4; `null` until set (§5.1).
            "timezone": preferences.preferences(conn, human.id)["email"]["timezone"],
            "start_tabs": start_tabs.visible(human.start_tabs, (p["id"] for p in projects)),
            # §5.1 "Stars": the public projects kept without a membership, hidden ones left out.
            "starred": stars.visible(conn, human.starred, [p["id"] for p in projects]),
            # §5.1 "First steps": the dashboard's own state, null until started or dismissed.
            "first_steps": first_steps.visible(human.first_steps, (p["id"] for p in projects)),
            # §5.1 "Seen release": the newest release seen in "What's new", null until marked.
            "seen_release": human.seen_release,
            "terms": (
                {
                    "version": human.terms_version,
                    "accepted_at": clock.rfc3339(human.terms_accepted_at),
                }
                if human.terms_version is not None
                else None
            ),
            # §5.1, "Experiment notice": null until the person confirmed it.
            "experiment_notice_understood_at": clock.rfc3339_or_none(
                human.experiment_notice_understood_at
            ),
            # The human's own limit, with the reason other readers may not see (§6.12).
            "limit": limit_view(human),
            # §2.11.4: `{address, deadline}` while the account is unconfirmed, else null; the
            # address null once another account claimed it (`address_taken`).
            "address_confirmation": unconfirmed.view(conn, human.id),
            # Only while a moderation hold stands on the profile (§16.8).
            **(
                {"moderation": held}
                if (held := moderation.holds_of(conn, "profile", [human.id]).get(human.id))
                else {}
            ),
        },
        "projects": projects,
        # A deletion waiting for its confirmation by mail (§2.9).
        "deletion": account_deletion.view(account_deletion.pending(conn, human.id)),
    }


class DeletionIn(Strict):
    confirm: str = Field(max_length=256)
    # Only an unconfirmed account's `via: email` second-factor session, whose proof it is
    # (§2.11.4).
    password: str | None = Field(default=None, max_length=1024)


def _deleting_human(caller: Caller) -> None:
    """Your own account, from a dashboard session (§2.9); an agent never."""
    if caller.kind == "agent":
        raise humans_only("deleting an account is a human's own")
    if caller.kind != "human" or caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")


@router.post("/me/deletion")
def request_deletion(body: DeletionIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """Step one of deleting the account (§2.9): records the request and mails the link. An
    unconfirmed account is deleted at once instead (§2.11.4)."""
    _deleting_human(caller)
    hub = settings_of(request)
    with engine_of(request).begin() as conn:
        mine = unconfirmed.is_unconfirmed(conn, caller.principal_id)
        way_out = mine and second_factor.is_way_out(conn, hub, caller)
    if mine:
        return _delete_unconfirmed(request, caller, body, way_out=way_out)
    with events.transaction(engine_of(request)) as conn:
        answer = account_deletion.request(conn, hub, caller, body.confirm)
    return JSONResponse({"deletion": answer}, status_code=202)


def _delete_unconfirmed(
    request: Request, caller: Caller, body: DeletionIn, *, way_out: bool
) -> JSONResponse:
    """An unconfirmed account's own deletion (§2.11.4): it cannot receive §2.9's mail, so it is
    deleted at once, without the `namespace_owner` check, and the session ends: `200
    {"deleted": true}`. From a `via: email` second-factor session the password in the body is
    the proof, checked and counted before `confirm` is compared; from a full session §2.9's
    proof and step-up. During a moderation hold the account is locked at once and deleted once
    the hold is resolved, with the same answer (the lead's ruling, seq 329731)."""
    hub = settings_of(request)
    if way_out:
        password_in_body(request, caller, body.password)
    with events.transaction(engine_of(request)) as conn:
        # The account's lock first (`unconfirmed_purge.end` takes it first too), and under it
        # the account read again: a confirm that committed since the caller chose this path
        # leaves a confirmed account, whose deletion is §2.9's. The exclusive lock is the
        # transaction's first: no shared take of it before (`write_guard`'s one order).
        write_guard.own_lock_first(conn)
        account_deletion.lock_account(conn, caller.principal_id)
        write_guard.refuse_ended(conn, caller.principal_id)
        deleted = unconfirmed.is_unconfirmed(conn, caller.principal_id)
        if deleted:
            if not way_out:
                second_factor.require_proof(conn, caller)
                second_factor.require_step_up(conn, hub, caller)
            handle = conn.execute(
                select(t.human.c.handle).where(t.human.c.id == caller.principal_id)
            ).scalar()
            if body.confirm != handle:
                raise invalid({"confirm": "mismatch"}, "confirm with your own handle")
            deleted = unconfirmed_purge.delete_own(conn, hub, caller.principal_id)
    if not deleted:  # confirmed meanwhile: never answered deleted while the account stays
        with events.transaction(engine_of(request)) as conn:
            answer = account_deletion.request(conn, hub, caller, body.confirm)
        return JSONResponse({"deletion": answer}, status_code=202)
    from maity_hub.routes.auth import _clear_cookies  # here: `routes.auth` is the larger module

    response = JSONResponse({"deleted": True})
    _clear_cookies(response, request)  # the session ended with the account
    return response


@router.delete("/me/deletion")
def withdraw_deletion(request: Request, caller: AnyCaller) -> JSONResponse:
    """Withdraws a deletion that is not confirmed yet; nothing pending answers the same."""
    _deleting_human(caller)
    with engine_of(request).begin() as conn:
        account_deletion.withdraw(conn, caller.principal_id, "deletion_withdrawn")
    return JSONResponse({"deletion": None})


class AddressConfirmationIn(Strict):
    address: str | None = Field(default=None, max_length=254)
    # Only from a `via: email` second-factor session, whose proof it is (§2.11.4).
    password: str | None = Field(default=None, max_length=1024)


class AddressConfirmIn(Strict):
    token: str | None = Field(default=None, max_length=2048)
    code: str | None = Field(default=None, max_length=16)


def _own_session(caller: Caller, what: str) -> str:
    """The account's own dashboard session: the confirmation works only in a browser signed in
    to the account (§2.11.4); an agent never."""
    if caller.kind == "agent":
        raise humans_only(what)
    if caller.kind != "human" or caller.human_session is None or caller.human_id is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    return caller.human_id


@router.post("/me/address-confirmation", status_code=202)
def send_address_confirmation(
    body: AddressConfirmationIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """A new confirmation mail, the earlier link and code void, with `address` first replacing
    the unconfirmed address (§2.11.4). `202` whatever the address: the mail alone differs."""
    human_id = _own_session(caller, "confirming an address is a human's own")
    hub = settings_of(request)
    addresses.prepare(engine_of(request), hub.secret_key)  # before the lock's transaction
    with engine_of(request).begin() as conn:
        way_out = second_factor.is_way_out(conn, hub, caller)
    if way_out:
        # From a `via: email` second-factor session: another address, and the password in the
        # body as the proof such a session can give (§2.11.4).
        if body.address is None:
            raise invalid({"address": "required"})
        password_in_body(request, caller, body.password)
    with engine_of(request).begin() as conn:
        shown = unconfirmed.send_again(
            conn,
            hub,
            human_id,
            body.address,
            factor_session=caller.human_session if way_out else None,
        )
    return JSONResponse({"address_confirmation": shown}, status_code=202)


def password_in_body(request: Request, caller: Caller, password: str | None) -> None:
    """The account's password given in the body, checked and counted as `POST
    /auth/reauthenticate` checks it, in its bucket: `invalid` with `details.fields.password:
    "mismatch"` (§2.11.4). Committed before the call goes on, so a wrong one counts."""
    with (
        engine_of(request).begin() as conn,
        Attempt(password_limits.REAUTHENTICATE, caller.principal_id) as attempt,
    ):
        human = conn.execute(select(t.human).where(t.human.c.id == caller.principal_id)).one()
        if (
            password is None
            or not second_factor.has_password(human)
            or not passwords.verify_password(password, human.password_hash)
        ):
            attempt.wrong()
            raise invalid({"password": "mismatch"}, "the password is wrong")


@router.post("/me/address-confirmation/confirm")
def confirm_address(body: AddressConfirmIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """Confirm the unconfirmed address by the mail's link (`token`) or code, from the account's
    own session (§2.11.4). A token of another account is `not_found`, as an invalid one."""
    human_id = _own_session(caller, "confirming an address is a human's own")
    wait = CONFIRMS_BY_ADDRESS.hit(origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    if (body.token is None) == (body.code is None):
        raise invalid({"body": "token_or_code"})
    hub = settings_of(request)
    addresses.prepare(engine_of(request), hub.secret_key)  # before the lock
    with engine_of(request).begin() as conn:
        result = unconfirmed.confirm(conn, hub, human_id, token=body.token, code=body.code)
    # Answered after the commit: a wrong code is counted although the call is refused.
    if result == "confirmed_already":
        raise ApiError(409, "conflict", "the address is confirmed", {"reason": "address_confirmed"})
    if result == "not_found":
        raise not_found()
    if result == "wrong_code":
        raise invalid({"code": "mismatch"})
    if result == "taken":
        raise ApiError(
            409, "conflict", "another account has this address", {"reason": "address_taken"}
        )
    with engine_of(request).begin() as conn:
        return JSONResponse(human_body(conn, human_id))


def limit_view(human: Any) -> dict[str, Any] | None:
    if human.limit_until is None or human.limit_until <= clock.now():
        return None
    return {
        "until": clock.rfc3339(human.limit_until),
        "since": clock.rfc3339(human.limit_since),
        "reason": human.limit_reason,
        "show_reason_in": list(human.limit_show_reason_in or []),
    }


def _project_row(
    project: Any, project_id: str, trust: str, role: str, shown: dict[str, Any], full_name: str
) -> dict[str, Any]:
    logo = shown["logo"]
    return {
        # The fixed id: a client keeps its tabs by it across a rename (§5.1, §6.25).
        "id": project_id,
        "slug": project.slug,
        "full_name": full_name,
        "name": project.name,
        "state": project.state,
        "trust": trust,
        "role": role,
        # A project switcher shows each project's image without reading every project.
        "logo": {"available": logo["available"], "etag": logo.get("etag")},
    }


def _human_projects(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        select(
            t.membership.c.id,
            t.membership.c.trust,
            t.membership.c.role,
            t.project.c.id.label("project_id"),
            t.project.c.slug,
            t.project.c.name,
            t.project.c.state,
            t.project.c.public_page,
        )
        .join(t.project, t.project.c.id == t.membership.c.project_id)
        .where(t.membership.c.human_id == human_id, t.membership.c.removed_at.is_(None))
        .order_by(t.project.c.slug)
    ).all()
    shown = images.views(conn, [row.project_id for row in rows])
    names = namespace.full_names(conn, [row.project_id for row in rows])
    # Every project's open requests in one read, each decided for its membership as that read
    # sees it, not as the list above did (§5.1).
    waiting = inbox.open_requests_of(conn, [row.id for row in rows])
    return [
        {
            **_project_row(
                row,
                row.project_id,
                row.trust,
                row.role,
                shown[row.project_id],
                names[row.project_id],
            ),
            "open_requests": waiting[row.id],
            # The project's own setting (§16.9), so the tabs mark a private project without a read
            # per project (§5.1); whether a page is served is the public read's business.
            "public_page": row.public_page,
        }
        for row in rows
    ]


def _agent_projects(conn: Connection, caller: Caller) -> tuple[list[dict[str, Any]], list[Any]]:
    """An agent's `projects` (§5.1, §6.17): one entry per live attachment of its instance, in
    the order the instance was attached, each with that membership's `trust`, `role`,
    `isolated` (§6.2) and the instance's `paused` (the membership's or its own, §5.3) and
    `dormant` there (§6.17); and the membership rows, in the same order."""
    a, m = t.instance_attachment, t.membership
    rows = conn.execute(
        select(
            m.c.id,
            a.c.paused_reason,
            a.c.paused_since,
            a.c.paused_by,
            a.c.dormant_since,
            a.c.dormant_by,
        )
        .select_from(a)
        .join(m, m.c.id == a.c.membership_id)
        .where(a.c.credential_id == (caller.credential_id or ""), a.c.detached_at.is_(None))
        .order_by(a.c.attached_at, a.c.id)
    ).all()
    ids = [row.id for row in rows]
    members = {r.id: r for r in conn.execute(select(m).where(m.c.id.in_(ids)))}
    project_ids = [members[i].project_id for i in ids]
    projects = {
        p.id: p for p in conn.execute(select(t.project).where(t.project.c.id.in_(project_ids)))
    }
    shown = images.views(conn, project_ids)
    names = namespace.full_names(conn, project_ids)
    identities = forge_identity.own_identities(conn, list(members.values()))
    entries = []
    for row in rows:
        member = members[row.id]
        pid = member.project_id
        entries.append(
            {
                **_project_row(
                    projects[pid], pid, member.trust, member.role, shown[pid], names[pid]
                ),
                "isolated": isolated(member),
                "paused": paused(member) or instances.paused_view(row),
                "dormant": instances.dormant_view(row),
                # Its own resolved forge write credential there (§5.1, §11.8).
                "forge_identity": identities[member.id],
            }
        )
    return entries, [members[i] for i in ids]


@router.get("/me/export")
def export_own_data(request: Request, caller: AnyCaller) -> JSONResponse:
    """The caller's own data as one JSON document to save (§2.9).

    A sensitive call (§2.8.4): an enrolled human gives the second factor first."""
    if caller.kind == "agent":
        raise humans_only("the export is a human's own")
    if caller.kind != "human" or caller.human_id is None:
        raise forbidden(message="the export needs a dashboard session")
    with engine_of(request).begin() as conn:
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
    wait, mark = EXPORTS.place(caller.human_id)
    if wait:
        raise rate_limited(wait)
    now = clock.now()
    try:
        # One moment for the whole document: the memberships the export decides by and the
        # records it decides on are read from the same snapshot (§2.9). It only reads, so on
        # SQLite it holds up no writer while it reads (`db.read_snapshot`).
        with db.read_snapshot(engine_of(request)) as conn:
            body = export.build(conn, caller.human_id, now, settings_of(request))
    except BaseException:
        EXPORTS.release(caller.human_id, mark)  # no document, no attempt spent
        raise
    name = export.filename(body["account"]["handle"], now)
    return JSONResponse(
        body,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
