"""Linked GitHub or GitLab identities on the human's account (docs/api.md §2.11.5).

- `GET /me/identities`: list the human's linked identities.
- `POST /me/identities/{provider}/start`: start a `link` flow bound to this session.
- `DELETE /me/identities/{id}`: unlink an identity (idempotent for own ids, `not_found`
  otherwise; never removes the last way in).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from maity_hub.auth import identities, oauth_flows, sessions, sign_in_settings
from maity_hub.auth import oauth_providers as providers
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, engine_of, origin_of, settings_of
from maity_hub.errors import ApiError, humans_only, not_found, rate_limited
from maity_hub.ratelimit import Limiter

router = APIRouter(prefix="/me/identities")

# §2.11.7: 5 per hour per human.
LINK_START_BY_HUMAN = Limiter(5, 3600, name="routes.identities.LINK_START_BY_HUMAN")
ACCOUNT_SIGN_IN_PAGE = "/account/security"


def _require_human(caller: Caller) -> None:
    if caller.kind != "human":
        raise humans_only("sign-in identities belong to a human")


def _provider(provider: str) -> str:
    if provider not in sign_in_settings.PROVIDERS:
        raise not_found()
    return provider


@router.get("")
def list_identities(request: Request, caller: AnyCaller) -> JSONResponse:
    _require_human(caller)
    with engine_of(request).begin() as conn:
        items = identities.list_for(conn, caller.principal_id)
    return JSONResponse({"items": items})


@router.post("/{provider}/start")
def start_link(provider: str, request: Request, caller: AnyCaller) -> JSONResponse:
    _provider(provider)
    _require_human(caller)
    hub, origin = settings_of(request), origin_of(request)
    with engine_of(request).begin() as conn:
        identities.require_link_proof(conn, hub, caller)
        client = sign_in_settings.provider_client(hub, provider)
        if client is None or not sign_in_settings.provider_available(conn, hub, provider):
            raise ApiError(
                403,
                "forbidden",
                "this sign-in provider is switched off",
                {"reason": "method_disabled"},
            )
        if identities.has_provider(conn, caller.principal_id, provider):
            raise ApiError(
                409,
                "conflict",
                "this sign-in provider is already linked",
                {"reason": "provider_linked"},
            )
        wait = LINK_START_BY_HUMAN.hit(caller.principal_id)
        if wait:
            raise rate_limited(wait)
        flow = oauth_flows.start(
            conn,
            provider=provider,
            purpose=oauth_flows.LINK,
            session_hash=caller.human_session,
            next_path=ACCOUNT_SIGN_IN_PAGE,
            presented=request.cookies.get(oauth_flows.COOKIE),
        )
    response = JSONResponse(
        {"authorize_url": providers.authorize_url(provider, client, hub.public_url, flow)}
    )
    response.set_cookie(
        oauth_flows.COOKIE,
        flow.cookie,
        max_age=int(oauth_flows.LIFETIME.total_seconds()),
        path=oauth_flows.COOKIE_PATH,
        secure=origin.tls,
        httponly=True,
        samesite="lax",
    )
    # A browser from before the path was widened may still hold the cookie on
    # the old path, which the broad-path cookie above neither replaces nor clears.
    response.delete_cookie(
        oauth_flows.COOKIE,
        path=oauth_flows.LEGACY_COOKIE_PATH,
        secure=origin.tls,
        httponly=True,
        samesite="lax",
    )
    return response


@router.delete("/{identity_id}", status_code=204)
def unlink_identity(identity_id: str, request: Request, caller: AnyCaller) -> Response:
    _require_human(caller)
    hub, origin = settings_of(request), origin_of(request)
    browser, system = sessions.describe(request.headers.get("user-agent"))
    with engine_of(request).begin() as conn:
        identities.require_unlink_proof(conn, hub, caller)
        identities.unlink(
            conn,
            human_id=caller.principal_id,
            identity_id=identity_id,
            ip=origin.address,
            browser=browser,
            os_name=system,
        )
    return Response(status_code=204)
