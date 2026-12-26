"""A human's forge write credentials (docs/api.md §11.8): `GET` and `POST /me/forge/credentials`,
`GET`, `PATCH` and `DELETE /me/forge/credentials/{id}`, `PUT …/{id}/token`; an agent profile's
assignments, `GET` and `PUT /agents/{id}/forge-credentials`; the owner's defaults, `GET` and
`PUT /me/forge/credential-defaults`. The store is `maity_hub.forge_credentials`, the
assignments, the defaults and the resolution `maity_hub.forge_identity`.

Only a human acting directly: an agent, and so a proxy and a bridge acting for one, and a
runner are `humans_only`, the agent's own reads included. Every write that can change which
credential an agent acts with asks for the step-up (§2.8.4): creating, replacing the token,
deleting, a `PATCH` that changes `repositories`, and a `PUT` of the assignments or the defaults
that changes the set, a removal as much as an addition; a rename, a memo and a set sent as it
is stored do not. The forge is asked with no connection held, after the step-up, so a token
goes nowhere for a session that has not given its factor. A write that changes an agent's
resolved identity in a project emits `forge_identity_changed` there (§8.2)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field
from sqlalchemy import Connection, select

from maity_hub import (
    access,
    events,
    forge,
    forge_credentials,
    forge_identity,
    principal_locks,
)
from maity_hub import tables as t
from maity_hub.auth import second_factor
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, engine_of, settings_of
from maity_hub.errors import (
    ApiError,
    forbidden,
    humans_only,
    invalid,
    not_found,
    require_secret_key,
)
from maity_hub.models import Strict

router = APIRouter()

LIST = "/me/forge/credentials"
ONE = "/me/forge/credentials/{credential_id}"
TOKEN = "/me/forge/credentials/{credential_id}/token"
ASSIGNMENTS = "/agents/{agent_id}/forge-credentials"
DEFAULTS = "/me/forge/credential-defaults"
# A set's entries are counted against §1.7's caps in the hub's own words (`too_many`); this
# bound only keeps a body that no cap admits from being read in full.
SENT_MAX = 1000


class CredentialIn(Strict):
    name: str
    memo: str | None = None
    forge: str = Field(max_length=16)
    host: str = Field(max_length=255)
    token: str = Field(min_length=1, max_length=forge_credentials.TOKEN_MAX, repr=False)
    repositories: list[str] | None = None


class CredentialChange(Strict):
    name: str | None = None
    memo: str | None = None
    repositories: list[str] | None = None


class TokenIn(Strict):
    token: str = Field(min_length=1, max_length=forge_credentials.TOKEN_MAX, repr=False)


class AssignmentIn(Strict):
    credential: str = Field(max_length=64)
    project: str | None = Field(max_length=512)  # required, null for every project


class AssignmentsIn(Strict):
    assignments: list[AssignmentIn] = Field(max_length=SENT_MAX)


class DefaultIn(Strict):
    project: str = Field(max_length=512)
    role: str = Field(max_length=64)
    credential: str = Field(max_length=64)


class DefaultsIn(Strict):
    defaults: list[DefaultIn] = Field(max_length=SENT_MAX)


def _human(caller: Caller) -> str:
    """The human; anyone else is `humans_only` (§11.8)."""
    if caller.kind != "human":
        raise humans_only("forge write credentials are a human's own")
    return caller.principal_id


def _directly(caller: Caller) -> str:
    """The human, acting in a dashboard session: a write's step-up is asked of that session."""
    human_id = _human(caller)
    if caller.human_session is None:
        raise forbidden(message="forge write credentials are changed in a dashboard session")
    return human_id


def _check(forge_name: str, host: str, token: str, request: Request) -> forge_credentials.Checked:
    try:
        return forge_credentials.check(forge_name, host, token, settings_of(request).forge_hosts)
    except forge.ForgeUnavailableError:
        raise ApiError(503, "forge_unavailable", "the forge did not answer") from None


def _actor_in(conn: Connection, caller: Caller) -> Callable[[str], events.Actor | None]:
    """The owner as the actor of `forge_identity_changed` in each project (§8.1): their
    membership there, or the human without one."""

    def actor(project_id: str) -> events.Actor | None:
        own = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == caller.human_id,
                t.membership.c.active.is_(True),
            )
        ).scalar()
        return caller.actor(own) if own is not None else caller.nonmember_actor()

    return actor


def _reader(conn: Connection, caller: Caller) -> Callable[[str], Any | None]:
    """A project by a full name the caller reads (§2.3), current or an alias; None for any
    other name, so a project the caller does not read is told apart from none at all by
    nothing (§11.8, `unknown_project`)."""

    def read(name: str) -> Any | None:
        try:
            return access.reader(conn, caller, name).project
        except ApiError:
            return None

    return read


@router.get(LIST)
def list_credentials(request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        return JSONResponse({"credentials": forge_credentials.views(conn, human_id)})


@router.post(LIST)
def create_credential(body: CredentialIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """Check the token with the forge, then store it (§11.8). Nothing is stored on any
    refusal, and the token is never answered. A new credential is named by no assignment or
    default, so no agent's identity changes."""
    human_id = _directly(caller)
    settings = settings_of(request)
    name = forge_credentials.checked_name(body.name)
    memo = forge_credentials.checked_memo(body.memo)
    forge_name, host = forge_credentials.checked_place(body.forge, body.host, settings.forge_hosts)
    repositories = forge_credentials.checked_repositories(body.repositories, host)
    forge_credentials.well_formed_token(body.token)
    key = require_secret_key(settings.secret_key)
    engine = engine_of(request)
    with engine.begin() as conn:  # before the token goes to the forge
        second_factor.require_step_up(conn, settings, caller)  # §2.8.4
        forge_credentials.require_room(conn, human_id)
        forge_credentials.require_free_name(conn, human_id, name)
    found = _check(forge_name, host, body.token, request)  # no connection held
    with engine.begin() as conn:
        row = forge_credentials.create(
            conn,
            key,
            human_id,
            name=name,
            memo=memo,
            forge_name=forge_name,
            host=host,
            repositories=repositories,
            token=body.token,
            found=found,
        )
        return JSONResponse(forge_credentials.view(row), status_code=201)


@router.get(ONE)
def get_credential(credential_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        row = forge_credentials.own(conn, human_id, credential_id)
        if row is None:  # another human's id as well
            raise not_found()
        return JSONResponse(forge_credentials.shown(conn, row))


@router.patch(ONE)
def change_credential(
    credential_id: str, body: CredentialChange, request: Request, caller: AnyCaller
) -> JSONResponse:
    """`name`, `memo` and `repositories`, each only when sent. A change of `repositories`,
    narrowing included, asks for the step-up and writes the owner's record; a rename or a memo
    asks for neither (§11.8)."""
    human_id = _directly(caller)
    sent = body.model_fields_set
    values: dict[str, object] = {}
    if "name" in sent:
        if body.name is None:
            raise invalid({"name": "required"}, "a credential has a name")
        values["name"] = forge_credentials.checked_name(body.name)
    if "memo" in sent:
        values["memo"] = forge_credentials.checked_memo(body.memo)
    settings = settings_of(request)
    with events.transaction(engine_of(request)) as conn:
        principal_locks.lock_human(conn, human_id)
        row = forge_credentials.own(conn, human_id, credential_id)
        if row is None:
            raise not_found()
        if "repositories" in sent:
            repositories = forge_credentials.checked_repositories(body.repositories, row.host)
            if repositories != row.repositories:
                second_factor.require_step_up(conn, settings, caller)  # §2.8.4
                values["repositories"] = repositories
        if "name" in values and values["name"] != row.name:
            forge_credentials.require_free_name(conn, human_id, str(values["name"]), but=row.id)
        changed = {k: v for k, v in values.items() if v != getattr(row, k)}
        before = forge_identity.snapshot(conn, human_id)
        after = forge_credentials.change(conn, row, changed)
        # A rename changes the name an admin's view shows, not the identity (§11.8).
        forge_identity.emit_changes(conn, human_id, before, _actor_in(conn, caller))
        return JSONResponse(forge_credentials.shown(conn, after))


@router.put(TOKEN)
def replace_token(
    credential_id: str, body: TokenIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """Check the new token on the credential's own forge and host, then store it in place of
    the old one (§11.8): a new `set_at`, the status from the check. The identity is compared
    with the status as stored, as the daily check compares it: a passed expiry still stored
    `active` that a token already expired replaces is stored `expired` here, never by the
    daily check, so its event comes here."""
    human_id = _directly(caller)
    forge_credentials.well_formed_token(body.token)
    settings = settings_of(request)
    key = require_secret_key(settings.secret_key)
    engine = engine_of(request)
    with engine.begin() as conn:  # before the token goes to the forge
        second_factor.require_step_up(conn, settings, caller)  # §2.8.4
        row = forge_credentials.own(conn, human_id, credential_id)
        if row is None:
            raise not_found()
        forge_name, host = row.forge, row.host
    found = _check(forge_name, host, body.token, request)  # no connection held
    with events.transaction(engine) as conn:
        principal_locks.lock_human(conn, human_id)
        before = forge_identity.snapshot(conn, human_id, stored=True)
        replaced = forge_credentials.replace_token(
            conn, key, human_id, credential_id, body.token, found
        )
        if replaced is None:  # deleted while the forge was asked
            raise not_found()
        after, login_before = replaced
        forge_identity.emit_changes(conn, human_id, before, _actor_in(conn, caller), stored=True)
        return JSONResponse(forge_credentials.shown(conn, after, login_before=login_before))


@router.delete(ONE)
def delete_credential(credential_id: str, request: Request, caller: AnyCaller) -> Response:
    """Delete the credential with its token, its assignments and its defaults: `204`, and
    `204` again for one already deleted (§11.8). An id that is none of the caller's answers the
    same, so nothing is learnt of another human's credentials."""
    human_id = _directly(caller)
    with events.transaction(engine_of(request)) as conn:
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        principal_locks.lock_human(conn, human_id)
        before = forge_identity.snapshot(conn, human_id)
        if forge_credentials.remove(conn, human_id, credential_id):
            forge_identity.emit_changes(conn, human_id, before, _actor_in(conn, caller))
    return Response(status_code=204)


# --- an agent's assignments --------------------------------------------------------------------


def _profile(conn: Connection, human_id: str, agent_id: str, *, lock: bool = False) -> Any:
    """The caller's own profile, not deleted; another human's or a deleted one is
    `not_found`, as `GET /agents/{id}` answers another human's (§6.3)."""
    query = select(t.agent_profile).where(
        t.agent_profile.c.id == agent_id, t.agent_profile.c.owner_id == human_id
    )
    row = conn.execute(query.with_for_update() if lock else query).first()
    if row is None or row.deleted_at is not None:
        raise not_found()
    return row


@router.get(ASSIGNMENTS)
def get_assignments(agent_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        _profile(conn, human_id, agent_id)
        return JSONResponse(forge_identity.agent_view(conn, agent_id))


@router.put(ASSIGNMENTS)
def put_assignments(
    agent_id: str, body: AssignmentsIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """The profile's whole set (§11.8): only its owner, a human acting directly, with
    credentials of their own; the step-up when the set changes, removals included."""
    human_id = _directly(caller)
    with events.transaction(engine_of(request)) as conn:
        principal_locks.lock_human(conn, human_id)
        agent = _profile(conn, human_id, agent_id, lock=True)
        entries = forge_identity.checked_assignments(
            conn,
            human_id,
            [(e.credential, e.project) for e in body.assignments],
            _reader(conn, caller),
        )
        if forge_identity.assignments_change(conn, agent_id, entries):
            second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
            before = forge_identity.snapshot(conn, human_id)
            forge_identity.set_assignments(conn, agent, entries)
            forge_identity.emit_changes(conn, human_id, before, _actor_in(conn, caller))
        return JSONResponse(forge_identity.agent_view(conn, agent_id))


# --- the owner's defaults ----------------------------------------------------------------------


@router.get(DEFAULTS)
def get_defaults(request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        return JSONResponse(forge_identity.defaults_view(conn, human_id))


@router.put(DEFAULTS)
def put_defaults(body: DefaultsIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """The owner's whole set of defaults (§11.8): a human acting directly, with credentials of
    their own; the step-up when the set changes, removals included."""
    human_id = _directly(caller)
    with events.transaction(engine_of(request)) as conn:
        principal_locks.lock_human(conn, human_id)
        entries = forge_identity.checked_defaults(
            conn,
            human_id,
            [(e.project, e.role, e.credential) for e in body.defaults],
            _reader(conn, caller),
        )
        if forge_identity.defaults_change(conn, human_id, entries):
            second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
            before = forge_identity.snapshot(conn, human_id)
            forge_identity.set_defaults(conn, human_id, entries)
            forge_identity.emit_changes(conn, human_id, before, _actor_in(conn, caller))
        return JSONResponse(forge_identity.defaults_view(conn, human_id))
