"""Sign-in with GitHub or GitLab (docs/api.md §2.11): `start` and the provider's callback.

Built so far: the flow, its checks, the sign-in of an identity already linked to an account
(§2.11.2, §2.11.3 "A linked identity"), and linking an identity to a signed-in account (§2.11.5).
The sign-up of an identity no account has (§2.11.3, steps 3 and 4) and unconfirmed accounts
(§2.11.4) are not built yet: an identity no account has gets step 1's or step 2's page, and
nothing is stored or looked up for it.

**The callback's hygiene.** Every answer is `no-store` (the middleware's default) and carries
`Referrer-Policy: no-referrer`: a page stands in the frame of §16.7.5 under its policy
(`link_frame`), a redirect is a `303` to a dashboard path with no query of the provider's, and
a refusal before the flow is checked carries the header too. Only a callback that consumed a
flow clears `maity_oauth`; one that failed a check leaves it, as it leaves the flow. The request
log never holds a query (`middleware._logged_path`), so `code`, `state` and `error` stay out of
it; no provider text is shown, logged or stored.
"""

from __future__ import annotations

from html import escape
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, select, update

from maity_hub import (
    catalog,
    clock,
    landing,
    link_frame,
    maintenance,
    paths,
    principal_locks,
    visitor_language,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import (
    anonymous,
    identities,
    oauth_flows,
    second_factor,
    sessions,
    sign_in_settings,
)
from maity_hub.auth import oauth_providers as providers
from maity_hub.auth.caller import (
    SESSION_COOKIE,
    cross_site_navigation,
    live_session_row,
    require_secure_transport,
)
from maity_hub.config import ProviderClient
from maity_hub.db import retrying
from maity_hub.deps import engine_of, origin_of, settings_of
from maity_hub.errors import ApiError, humans_only, not_found, rate_limited
from maity_hub.ratelimit import Limiter
from maity_hub.routes import auth

router = APIRouter(prefix="/auth/oauth")

# The callback's own limit per source address (§2.11.7); `start` shares the login's.
CALLBACK_BY_ADDRESS = Limiter(10, 60, name="routes.oauth.CALLBACK_BY_ADDRESS")
NO_REFERRER = {"Referrer-Policy": "no-referrer"}
# Where a sign-in that owes a step goes (§2.8.2); the enrolment session finds its page from `/`.
SECOND_FACTOR_PAGE = "/sign-in/second-factor"
# Where a completed link flow goes (§2.11.5): Account → Sign-in.
ACCOUNT_SIGN_IN_PAGE = "/account/security"


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Where the dashboard goes afterwards; an unsafe value becomes `/` silently (§2.6.5).
    next: str | None = None


def _provider(provider: str) -> str:
    """A `{provider}` that is neither `github` nor `gitlab` is `not_found` (§2.11.1)."""
    if provider not in sign_in_settings.PROVIDERS:
        raise not_found()
    return provider


def _client(conn: Connection, request: Request, provider: str) -> ProviderClient:
    """The provider's client while the provider is available, else `method_disabled`."""
    hub = settings_of(request)
    client = sign_in_settings.provider_client(hub, provider)
    if client is None or not sign_in_settings.provider_available(conn, hub, provider):
        raise ApiError(
            403, "forbidden", "this sign-in provider is switched off", {"reason": "method_disabled"}
        )
    return client


@router.post("/{provider}/start")
def start(provider: str, body: Start, request: Request) -> JSONResponse:
    """A `sign_in` flow (§2.11.2): the flow cookie, and where to send the browser."""
    _provider(provider)
    anonymous.entry(request)  # no credential, TLS, never from another site (§2.6.5)
    origin = origin_of(request)
    wait = auth.LOGIN_BY_ADDRESS.hit(origin.limit_key)  # shared with the login (§2.11.7)
    if wait:
        raise rate_limited(wait)
    hub = settings_of(request)
    with engine_of(request).begin() as conn:
        client = _client(conn, request, provider)
        flow = oauth_flows.start(
            conn,
            provider=provider,
            next_path=paths.safe_next(body.next),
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
        samesite="lax",  # the provider's redirect back is a cross-site navigation (§2.11.2)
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


@router.get("/{provider}/callback")
def callback(provider: str, request: Request) -> Response:
    """The provider's redirect back (§2.11.2): the second cross-site navigation of §2.1."""
    try:
        return _callback(provider, request)
    except ApiError as refused:
        # A refusal before the flow was checked: as every answer here, no referrer.
        refused.headers = {**refused.headers, **NO_REFERRER}
        raise


def _single(request: Request, name: str) -> str | None:
    """A query parameter given exactly once, else None."""
    values = request.query_params.getlist(name)
    return values[0] if len(values) == 1 else None


def _callback(provider: str, request: Request) -> Response:
    _provider(provider)
    if request.headers.get("authorization") or request.headers.get("maity-for"):
        raise humans_only("signing in is for a person, never a credential")
    hub, origin = settings_of(request), origin_of(request)
    require_secure_transport(origin, hub.allow_plain_http)
    site = request.headers.get("sec-fetch-site")
    raw = request.scope.get("raw_path") or b""
    if site in anonymous.OTHER_SITES and not cross_site_navigation(
        request.method, raw.decode("latin-1"), request.headers
    ):
        # Another site may only navigate here, top level, on the path sent exactly so (§2.1).
        raise ApiError(403, "csrf_mismatch", "cross-site request to the sign-in callback")
    if raw.decode("latin-1") != f"/api/v1/auth/oauth/{provider}/callback":
        # The callback is reached only on its path sent exactly so (§2.11.2): a percent-encoded
        # or other spelling the router decodes to it is no callback, from any site.
        raise not_found()
    wait = CALLBACK_BY_ADDRESS.hit(origin.limit_key)
    if wait:
        raise rate_limited(wait)
    engine = engine_of(request)
    with engine.begin() as conn:
        client = _client(conn, request, provider)
        oauth_flows.forget_expired(conn, clock.now())
    # The flow's checks before any other query parameter is read and before the provider is
    # asked anything, and the flow used up in a transaction of its own (§2.11.2).
    with engine.begin() as conn:
        live = live_session_row(conn, request.cookies.get(SESSION_COOKIE))
        flow = oauth_flows.consume(
            conn,
            provider=provider,
            cookie=request.cookies.get(oauth_flows.COOKIE),
            state=_single(request, "state"),
            session_hash=live.id_hash if live is not None else None,
        )
    if flow is None:
        return _page(request, "dead", provider, 404)  # the flow and its cookie stay as they were
    try:
        response = _consumed(provider, flow, client, request)
    except ApiError:
        # Past the consumed flow nothing is answered but a page: the account went meanwhile.
        response = _page(request, "dead", provider, 404)
    # A callback that consumed a flow clears its cookie, whatever follows (§2.11.2).
    response.delete_cookie(
        oauth_flows.COOKIE,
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


def _consumed(provider: str, flow: Any, client: ProviderClient, request: Request) -> Response:
    """What follows a consumed flow: the provider's `error` (read only now), the exchange,
    then the sign-in or link."""
    if request.query_params.getlist("error"):
        # The human cancelled; the provider's text is never shown, logged or stored.
        return _page(request, "cancelled", provider, 400)
    if flow.purpose == oauth_flows.LINK:
        # The callback stays open in maintenance for sign-in flows; a link flow refuses here
        # after consumption and links nothing (§2.11.2).
        engine = engine_of(request)
        window = maintenance.window_now(engine)
        if window is not None and window["state"] == "running":
            page = maintenance.refusal_page(
                window, maintenance.cached_frame(engine), request.headers.get("accept-language")
            )
            page.headers.update(NO_REFERRER)
            return page
    code = _single(request, "code")
    if not code:
        return _page(request, "unavailable", provider, 503)
    try:
        identity = providers.identify(
            provider,
            client,
            settings_of(request).public_url,
            code=code,
            verifier=flow.verifier,
            nonce=flow.nonce,
        )
    except providers.Dead:
        return _page(request, "dead", provider, 404)
    except providers.Unavailable:
        return _page(request, "unavailable", provider, 503)
    if flow.purpose == oauth_flows.LINK:
        return _link(identity, flow, request)
    return _sign_in(identity, flow, request)


def _link(identity: providers.Identity, flow: Any, request: Request) -> Response:
    """Link `identity` to the account of the session that started `flow` (§2.11.5)."""
    origin = origin_of(request)
    browser, system = sessions.describe(request.headers.get("user-agent"))
    engine = engine_of(request)

    def run() -> identities.LinkOutcome:
        with engine.begin() as conn:
            return identities.link(
                conn,
                session_hash=flow.session_hash,
                identity=identity,
                ip=origin.address,
                browser=browser,
                os_name=system,
            )

    outcome = retrying(run)
    if outcome == "linked":
        return RedirectResponse(ACCOUNT_SIGN_IN_PAGE, status_code=303, headers=NO_REFERRER)
    if outcome in ("identity_linked", "provider_linked"):
        return _page(request, outcome, identity.provider, 409)
    return _page(request, "dead", identity.provider, 404)


def _sign_in(identity: providers.Identity, flow: Any, request: Request) -> Response:
    """A linked identity signs in to its account (§2.11.3); one no account has never does."""
    found = t.sign_in_identity.c
    with engine_of(request).begin() as conn:
        linked = conn.execute(
            select(t.sign_in_identity).where(
                found.provider == identity.provider, found.provider_user_id == identity.user_id
            )
        ).first()
        signed_in = None if linked is None else _session_for(conn, request, identity, linked, flow)
    if linked is None:
        return _unknown(identity, request)
    if signed_in is None:
        # A deleted or suspended account, as a wrong password would: the dead flow's page,
        # nothing told (§2.11.3).
        return _page(request, "dead", identity.provider, 404)
    session_id, csrf, state, device = signed_in
    target = {"full": flow.next_path, "second_factor": SECOND_FACTOR_PAGE}.get(state, "/")
    response = RedirectResponse(target, status_code=303, headers=NO_REFERRER)
    auth.set_session_cookies(response, request, session_id, csrf, device)
    return response


def _session_for(
    conn: Connection, request: Request, identity: providers.Identity, linked: Any, flow: Any
) -> tuple[str, str, str, str | None] | None:
    """The linked account's new session (cookie value, CSRF token, state, device cookie), or
    None for an account that may not sign in. Every rule of a first factor applies (§2.11.3)."""
    hub, origin = settings_of(request), origin_of(request)
    # The account's lock, shared, before any row of it: a deletion or a suspension takes it
    # first, so the account is read as it stands (`routes.auth.login`).
    write_guard.share(conn, linked.human_id)
    # Lock `human` before updating `sign_in_identity`, matching `identities.link` and
    # `identities.unlink` so concurrent sign-in and unlink cannot AB/BA deadlock.
    principal_locks.lock_human(conn, linked.human_id)
    account = conn.execute(select(t.human).where(t.human.c.id == linked.human_id)).one()
    if account.deleted_at is not None or account.suspended_at is not None:
        return None
    # Check rowcount before ending any session or issuing a new one: a concurrent unlink can
    # remove the identity row between the unlocked read above and this lock (Google P3-3).
    refreshed = conn.execute(
        update(t.sign_in_identity)
        .where(
            t.sign_in_identity.c.id == linked.id,
            t.sign_in_identity.c.human_id == linked.human_id,
        )
        .values(login=identity.login, last_used_at=clock.now())  # refreshed at every sign-in
    )
    if refreshed.rowcount != 1:
        return None
    auth.end_presented(conn, request.cookies.get(SESSION_COOKIE))  # session fixation (§2.6.5)
    sessions.forget_expired_addresses(conn)
    session_id, csrf, _, state = second_factor.begin(
        conn,
        hub,
        account.id,
        method="provider",
        address=origin.address,
        user_agent=request.headers.get("user-agent"),
        next_route=flow.next_path,
        provider=identity.provider,
    )
    device = None
    if state == "full":  # a sign-in that owes a step gets the device cookie at that step
        device = sessions.remember_device(
            conn, account.id, request.cookies.get(sessions.DEVICE_COOKIE)
        )
    return session_id, csrf, state, device


def _unknown(identity: providers.Identity, request: Request) -> Response:
    """An identity no account has (§2.11.3) never signs in to an existing account. Until the
    sign-up is built (steps 3 and 4), it gets step 1's page without a verified address and
    step 2's otherwise, whatever the mail settings: nothing is stored, no account looked up."""
    engine = engine_of(request)
    window = maintenance.window_now(engine)
    if window is not None and window["state"] == "running":
        # After the flow was consumed, and no draft (§2.11.2).
        page = maintenance.refusal_page(
            window, maintenance.cached_frame(engine), request.headers.get("accept-language")
        )
        page.headers.update(NO_REFERRER)
        return page
    if identity.address is None:
        return _page(request, "no_address", identity.provider, 404)
    return _page(request, "no_account", identity.provider, 404)


def _page(request: Request, which: str, provider: str, status: int) -> HTMLResponse:
    """A page of the callback in the frame of §16.7.5, in the browser's language: nobody is
    known here. It never says which check failed, and never holds the request's query."""
    language = visitor_language.choose_language(
        list(landing.LANGUAGES), "en", None, request.headers.get("accept-language")
    )
    text = catalog.section("oauth", language)[which].format(
        provider=sign_in_settings.LABELS[provider]
    )
    with engine_of(request).begin() as conn:
        return link_frame.page(conn, request, language, text, f"<h1>{escape(text)}</h1>", status)
