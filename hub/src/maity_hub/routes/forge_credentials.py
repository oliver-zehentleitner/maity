"""A human's forge write credentials (docs/api.md §11.8): `GET` and `POST /me/forge/credentials`,
`GET`, `PATCH` and `DELETE /me/forge/credentials/{id}`, `PUT …/{id}/token`. The store is
`maity_hub.forge_credentials`.

Only a human acting directly: an agent, and so a proxy and a bridge acting for one, and a
runner are `humans_only`, the agent's own reads included. Every write that can change which
credential an agent acts with asks for the step-up (§2.8.4): creating, replacing the token,
deleting, and a `PATCH` that changes `repositories`; a rename or a memo does not. The forge is
asked with no connection held, after the step-up, so a token goes nowhere for a session that
has not given its factor."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from maity_hub import forge, forge_credentials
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
from maity_hub.principal_locks import lock_human

router = APIRouter()

LIST = "/me/forge/credentials"
ONE = "/me/forge/credentials/{credential_id}"
TOKEN = "/me/forge/credentials/{credential_id}/token"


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


@router.get(LIST)
def list_credentials(request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        return JSONResponse({"credentials": forge_credentials.views(conn, human_id)})


@router.post(LIST)
def create_credential(body: CredentialIn, request: Request, caller: AnyCaller) -> JSONResponse:
    """Check the token with the forge, then store it (§11.8). Nothing is stored on any
    refusal, and the token is never answered."""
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
    return JSONResponse(forge_credentials.view(row))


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
    with engine_of(request).begin() as conn:
        lock_human(conn, human_id)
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
        return JSONResponse(forge_credentials.view(forge_credentials.change(conn, row, changed)))


@router.put(TOKEN)
def replace_token(
    credential_id: str, body: TokenIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """Check the new token on the credential's own forge and host, then store it in place of
    the old one (§11.8): a new `set_at`, the status from the check."""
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
    with engine.begin() as conn:
        replaced = forge_credentials.replace_token(
            conn, key, human_id, credential_id, body.token, found
        )
        if replaced is None:  # deleted while the forge was asked
            raise not_found()
        after, login_before = replaced
        return JSONResponse(forge_credentials.view(after, login_before=login_before))


@router.delete(ONE)
def delete_credential(credential_id: str, request: Request, caller: AnyCaller) -> Response:
    """Delete the credential with its token: `204`, and `204` again for one already deleted
    (§11.8). An id that is none of the caller's answers the same, so nothing is learnt of
    another human's credentials."""
    human_id = _directly(caller)
    with engine_of(request).begin() as conn:
        second_factor.require_step_up(conn, settings_of(request), caller)  # §2.8.4
        forge_credentials.remove(conn, human_id, credential_id)
    return Response(status_code=204)
