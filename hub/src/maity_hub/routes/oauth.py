"""Sign-in with GitHub or GitLab (docs/api.md §2.11): `start`, the provider's callback, and the
sign-up of an identity no account has (`GET` and `POST /auth/oauth/signup`).

Built: the flow, its checks, the sign-in of an identity already linked to an account
(§2.11.2, §2.11.3 "A linked identity"), and linking an identity to a signed-in account (§2.11.5);
for an identity no account has, the callback's steps 1 to
4 and the sign-up draft, the `allowlist` and `closed` path of the `POST` (part 2a), and the `open`
path, which makes the account at once and unconfirmed (§2.11.4, part 2b). `open` is the
operator's choice: registration is `closed` and every provider off on a fresh instance.

**The callback's hygiene.** Every answer is `no-store` (the middleware's default) and carries
`Referrer-Policy: no-referrer`: a page stands in the frame of §16.7.5 under its policy
(`link_frame`), a redirect is a `303` to a dashboard path with no query of the provider's, and
a refusal before the flow is checked carries the header too. Only a callback that consumed a
flow clears `maity_oauth`; one that failed a check leaves it, as it leaves the flow. The request
log never holds a query (`middleware._logged_path`), so `code`, `state` and `error` stay out of
it; no provider text is shown, logged or stored.
"""

from __future__ import annotations

import json
from html import escape
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, insert, select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    catalog,
    clock,
    handle_register,
    handles,
    landing,
    languages,
    link_frame,
    maintenance,
    paths,
    principal_locks,
    registration,
    registration_accounts,
    unconfirmed,
    visitor_language,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import (
    anonymous,
    identities,
    mail_factor,
    oauth_flows,
    oauth_signups,
    passwords,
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
from maity_hub.errors import ApiError, humans_only, invalid, not_found, rate_limited
from maity_hub.ids import new_id
from maity_hub.mail import address as mail_address
from maity_hub.notifications import address as account_addresses
from maity_hub.notifications import preferences
from maity_hub.plain_text import display_name_ok
from maity_hub.ratelimit import Limiter
from maity_hub.routes import auth
from maity_hub.routes import registration as registration_routes

router = APIRouter(prefix="/auth/oauth")

# The callback's own limit per source address (§2.11.7); `start` shares the login's.
CALLBACK_BY_ADDRESS = Limiter(10, 60, name="routes.oauth.CALLBACK_BY_ADDRESS")
# `GET /auth/oauth/signup`'s own bucket, as the callback's: loading the page again is no sign-in
# attempt, so not the login's (§2.11.7). Its `POST` shares the login's.
SIGNUP_PAGE_BY_ADDRESS = Limiter(10, 60, name="routes.oauth.SIGNUP_PAGE_BY_ADDRESS")
# The dashboard's sign-up page the callback sends a new identity to (§2.11.3, §16.11).
SIGNUP_PAGE = "/register/provider"
NO_REFERRER = {"Referrer-Policy": "no-referrer"}
# Where a sign-in that owes a step goes (§2.8.2); the enrolment session finds its page from `/`.
SECOND_FACTOR_PAGE = "/sign-in/second-factor"
# Where a completed link flow goes (§2.11.5): Your account → Security → Sign-in.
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
        # A new start voids this browser's sign-up draft, and its cookie goes (§2.11.2).
        oauth_signups.forget_expired(conn, clock.now())
        oauth_signups.void_presented(conn, request.cookies.get(oauth_signups.COOKIE))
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
    if oauth_signups.COOKIE in request.cookies:
        _clear_signup_cookie(response, request)
    return response


def _clear_signup_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        oauth_signups.COOKIE,
        path=oauth_signups.COOKIE_PATH,
        secure=origin_of(request).tls,
        httponly=True,
        samesite="strict",
    )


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
        with engine_of(request).begin() as conn:
            on = _still_on(conn, request, flow)
        # A provider turned off while it failed to answer is the dead flow's page too, as
        # every answer after such a switch-off is (§2.11.1).
        return (
            _page(request, "unavailable", provider, 503)
            if on
            else _page(request, "dead", provider, 404)
        )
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
            # The flow first, locked: a provider turned off while it answered, perhaps on again
            # since, deleted the consumed flow, and the link is made no more than a session or a
            # draft would be (§2.11.1).
            if not _still_on(conn, request, flow):
                return "dead"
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
        return _unknown(identity, flow, request)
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
    if not _still_on(conn, request, flow):
        return None  # turned off while the provider answered: the dead flow's page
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


def _still_on(conn: Connection, request: Request, flow: Any) -> bool:
    """Whether what the provider answered may still act, read in the transaction that acts on
    it: the provider is available now, and its consumed flow still stands, locked. A switch-off
    since the flow was consumed deleted the flow, and turning the provider on again does not
    bring it back (`oauth_flows.standing`), so an off and on during the exchange acts on
    nothing either."""
    return oauth_flows.standing(conn, flow.cookie_hash) and sign_in_settings.provider_available(
        conn, settings_of(request), flow.provider
    )


def _unknown(identity: providers.Identity, flow: Any, request: Request) -> Response:
    """An identity no account has (§2.11.3) never signs in to an existing account, whatever
    address the provider reports. The steps in their order:

    1. no verified address at the provider: step 1's page, nothing stored;
    2. mail incomplete or disabled: step 2's page, before any account is looked up, so an
       instance without mail discloses nothing;
    3. the address is an account's verified address: "sign in and link", `409`, nothing made;
    4. otherwise the sign-up draft, its cookie, and a `303` to the sign-up page, under every
       mode."""
    engine = engine_of(request)
    window = maintenance.window_now(engine)
    if window is not None and window["state"] == "running":
        # After the flow was consumed, and no draft (§2.11.2).
        page = maintenance.refusal_page(
            window, maintenance.cached_frame(engine), request.headers.get("accept-language")
        )
        page.headers.update(NO_REFERRER)
        return page
    cookie: str | None = None
    with engine.begin() as conn:
        # The flow first, locked until the decision commits: a provider turned off while it
        # answered, perhaps on again since, gives the dead flow's page whatever the identity
        # is, so no answer that depends on the identity follows a switch-off (§2.11.1).
        if not _still_on(conn, request, flow):
            refused: tuple[str, int] | None = ("dead", 404)
        elif identity.address is None:
            refused = ("no_address", 404)
        else:
            refused = _before_the_draft(conn, request, identity.address)
        if refused is None:
            assert identity.address is not None
            cookie = oauth_signups.make(
                conn,
                provider=identity.provider,
                user_id=identity.user_id,
                login=identity.login,
                address=identity.address,
                next_path=flow.next_path,
                presented=request.cookies.get(oauth_signups.COOKIE),
            )
    if refused is not None or cookie is None:
        which, status = refused or ("dead", 404)
        return _page(request, which, identity.provider, status)
    response = RedirectResponse(SIGNUP_PAGE, status_code=303, headers=NO_REFERRER)
    response.set_cookie(
        oauth_signups.COOKIE,
        cookie,
        max_age=int(oauth_signups.LIFETIME.total_seconds()),
        path=oauth_signups.COOKIE_PATH,
        secure=origin_of(request).tls,
        httponly=True,
        samesite="strict",  # read only by the dashboard's own calls (§2.11.3)
    )
    return response


def _before_the_draft(conn: Connection, request: Request, address: str) -> tuple[str, int] | None:
    """Steps 2 and 3: the page and status that answer instead of a draft, or None when step 4
    follows. Read in the transaction that holds the flow's lock (`_unknown`)."""
    resolved = registration_routes._resolved(conn, settings_of(request))
    if not resolved.mail_ready:
        # Step 2, the check §2.7.1's step 1 makes, before any account is looked up.
        return "no_account", 404
    if account_addresses.has_verified_address(conn, address):
        # Step 3: an account of any status. Never linked or signed in through its address.
        return "address_has_account", 409
    return None


# --- the sign-up of an identity no account has (§2.11.3) ----------------------------------------


class SignupIn(BaseModel):
    """`POST /auth/oauth/signup`'s body: what the sign-up page asks (§2.11.3)."""

    model_config = ConfigDict(extra="forbid")

    handle: str = Field(max_length=64)
    display_name: str = Field(max_length=200)
    password: str = Field(min_length=registration_routes.PASSWORD_MIN, max_length=1024)
    terms_version: str | None = Field(default=None, max_length=64)
    interface_language: str | None = None
    language: str | None = None

    @field_validator("interface_language", mode="before")
    @classmethod
    def of_the_interface(cls, value: Any) -> Any:
        if value is not None and value not in languages.INTERFACE:
            raise PydanticCustomError("unknown_language", "not a language of the portal")
        return value

    @field_validator("language", mode="before")
    @classmethod
    def known_language(cls, value: Any) -> Any:
        if value is not None and not languages.known(value):
            raise PydanticCustomError("unknown_language", "not in GET /languages")
        return value


def _usable_draft(conn: Connection, request: Request) -> tuple[Any, registration.Resolved]:
    """The browser's live draft, or `not_found`: no cookie, an unknown, used or expired draft,
    or a provider turned off since (§2.11.1)."""
    hub = settings_of(request)
    oauth_signups.forget_expired(conn, clock.now())
    draft = oauth_signups.live(conn, request.cookies.get(oauth_signups.COOKIE))
    if draft is None or not sign_in_settings.provider_available(conn, hub, draft.provider):
        raise not_found()
    return draft, registration_routes._resolved(conn, hub)


def handle_suggestion(login: str) -> str | None:
    """The login name in lower case when it fits §2.7.4's syntax and none of its fixed
    reservations, else None. It looks at no account, organisation or alias (§2.11.3)."""
    suggested = login.lower()
    if not handles.FORMAT.fullmatch(suggested) or handles.fixed_reserved(suggested):
        return None
    return suggested


@router.get("/signup")
def signup_page(request: Request) -> JSONResponse:
    """What the sign-up page shows (§2.11.3): the identity, the address, a handle suggestion,
    and the terms when the instance has them."""
    anonymous.entry(request)  # no credential, TLS, never from another site (§2.6.5)
    wait = SIGNUP_PAGE_BY_ADDRESS.hit(origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    with engine_of(request).begin() as conn:
        draft, resolved = _usable_draft(conn, request)
    terms = resolved.value("terms")
    return JSONResponse(
        {
            "provider": draft.provider,
            "label": sign_in_settings.LABELS[draft.provider],
            "login": draft.login,
            "address": draft.address,
            "handle_suggestion": handle_suggestion(draft.login),
            "terms": {"url": terms["url"], "version": terms["version"]} if terms else None,
        }
    )


def _signup_body(raw: bytes) -> SignupIn:
    try:
        data = json.loads(raw or b"null")
    except ValueError:
        raise invalid({"body": "not_json"}) from None
    if not isinstance(data, dict):
        raise invalid({"body": "not_an_object"})
    try:
        return SignupIn.model_validate(data)
    except ValidationError as error:
        fields = {".".join(str(p) for p in e["loc"]) or "body": e["type"] for e in error.errors()}
        raise invalid(fields) from None


def _field_errors(body: SignupIn, terms: Any) -> dict[str, str]:
    """The checks of §2.7.1's completion that look at nothing stored. Under `allowlist` and
    `closed` the handle's syntax and its fixed reservations only: whether it is taken is the
    completion's answer (§2.11.3)."""
    errors: dict[str, str] = {}
    if not handles.FORMAT.fullmatch(body.handle):
        errors["handle"] = "invalid"
    elif handles.fixed_reserved(body.handle):
        errors["handle"] = "reserved"
    if not display_name_ok(body.display_name):
        errors["display_name"] = "invalid"
    if terms is not None:
        if body.terms_version is None:
            errors["terms_version"] = "required"
        elif body.terms_version != terms["version"]:
            errors["terms_version"] = "changed"  # no longer the instance's (§2.7.2)
    return errors


@router.post("/signup", status_code=202)
async def signup(request: Request, background: BackgroundTasks) -> JSONResponse:
    """The sign-up page's `POST` (§2.11.3). Under `allowlist` and `closed` no account exists
    before the address is proved: the draft is used, and `202 {"expires_in": 86400}` answers
    every case alike, as `POST /auth/register` does; §2.7.1's step 3 runs after the answer."""
    anonymous.entry(request)
    origin = origin_of(request)
    engine = engine_of(request)
    hub = settings_of(request)
    wait = await run_in_threadpool(auth.LOGIN_BY_ADDRESS.hit, origin.limit_key)  # §2.11.7
    if wait:
        raise rate_limited(wait)

    def read() -> registration.Resolved:
        with engine.begin() as conn:
            return _usable_draft(conn, request)[1]

    resolved = await run_in_threadpool(read)
    body = _signup_body(await request.body())
    body = body.model_copy(
        update={"handle": body.handle.strip(), "display_name": body.display_name.strip()}
    )
    errors = _field_errors(body, resolved.value("terms"))
    if errors:
        raise invalid(errors)  # the page's error; the draft stays as it is
    # The registration's per-source limit (§2.7.3, §2.11.7), then one scrypt for every
    # accepted request before it is answered, as `POST /auth/register` does.
    wait = await run_in_threadpool(registration_routes.LIMITS.take_source, origin.limit_key)
    if wait:
        raise rate_limited(wait)
    hashed = await run_in_threadpool(passwords.hash_password, body.password)
    if resolved.effective_mode == "open":
        return await run_in_threadpool(_open_signup, request, body, hashed)

    def use() -> Any:
        """The draft used, once, in the transaction that acts on it."""
        with engine.begin() as conn:
            draft, _ = _usable_draft(conn, request)
            if not oauth_signups.use(conn, request.cookies.get(oauth_signups.COOKIE)):
                raise not_found()  # another `POST` with this draft acted first
            return draft

    draft = await run_in_threadpool(use)
    background.add_task(  # a sync task: Starlette runs it in the threadpool
        registration_routes._store,
        engine,
        hub,
        draft.address,
        hashed,
        origin.address,
        request.headers.get("user-agent"),
        request.headers.get("accept-language"),
        draft.next_path,
        None,
        body.interface_language,
        body.language,
        {
            # The draft itself, read again under lock where the registration is inserted: a
            # provider turned off after this use leaves no identity to carry (`carried`).
            "draft": draft.cookie_hash,
            "provider": draft.provider,
            "provider_user_id": draft.provider_user_id,
            "provider_login": draft.login,
            "handle": body.handle,
            "display_name": body.display_name,
            "terms_version": body.terms_version if resolved.value("terms") else None,
        },
    )
    response = JSONResponse({"expires_in": int(registration.PENDING_FOR.total_seconds())}, 202)
    _clear_signup_cookie(response, request)
    return response


def _open_signup(request: Request, body: SignupIn, hashed: str) -> JSONResponse:
    """The `open` path of the `POST` (§2.11.3): the account at once, unconfirmed (§2.11.4).

    One transaction, in this order: the draft used once (locked first, the order of every
    writer), the address's lock, the handle and the display name (a field error rolls the use
    back: the draft stays), the hour's budget (`429`, likewise), then the two races that use the
    draft either way: the address verified on an account meanwhile (`409 address_has_account`)
    and the identity linked meanwhile (`404`). The address's lock is held throughout, so no
    claim of it comes between the check and the account."""
    hub = settings_of(request)
    mail_address.prepare(engine_of(request), hub.secret_key)  # the lock's key, before
    with engine_of(request).begin() as conn:
        draft, resolved = _usable_draft(conn, request)
        if resolved.effective_mode != "open":
            raise not_found()  # the mode changed since the page was read: start again
        # The draft used first, its row locked before the address's lock and the account, the
        # one order of every writer here (oauth_flow, oauth_signup, pending registration and
        # the per-address lock, then the account; context/sign-in.md 0863d7b3). A refusal
        # below rolls the use back with the rest: the draft stays as it was.
        if not oauth_signups.use(conn, request.cookies.get(oauth_signups.COOKIE)):
            raise not_found()  # another `POST` with this draft acted first
        normalized = registration.normalized(draft.address)
        registration_routes.lock_address(conn, hub.secret_key, normalized)
        now = clock.now()
        # The registration's own checks (§2.11.3, §2.7): a blocked address, or an instance
        # whose operator has no account yet, gets the `allowlist` page's answer, the draft
        # used and nothing made or sent, as a registration's completion makes nothing then.
        held = registration_accounts.held_back(conn, normalized, now)
        if not held:
            if handles.FORMAT.fullmatch(body.handle):
                handles.lock(conn, handles.HUMANS, body.handle)  # a rename to it waits (§6.24)
            errors = registration_accounts.check_names(conn, body.handle, body.display_name)
            if errors:
                raise invalid(errors)  # a taken handle too, under `open` (§2.11.3)
            if registration_accounts.over_budget(
                conn, hub.secret_key, resolved.value("max_new_accounts_per_hour"), now
            ):
                raise ApiError(
                    429,
                    "rate_limited",
                    "the instance takes no more new accounts this hour",
                    {"reason": "new_accounts_per_hour", "retry_after": 3600},
                    headers={"Retry-After": "3600"},
                )
            outcome = _made(conn, request, body, hashed, draft, resolved, normalized, now)
    if held:
        response = JSONResponse({"expires_in": int(registration.PENDING_FOR.total_seconds())}, 202)
        _clear_signup_cookie(response, request)
        return response
    if outcome == "address_has_account":
        raise ApiError(
            409, "conflict", "this address has an account", {"reason": "address_has_account"}
        )
    if outcome == "linked":
        raise not_found()  # the identity was linked meanwhile: the dead flow's page
    human_id, session_id, csrf, device, next_path, state = outcome
    if state == "second_factor":
        # Under `second_factor: email` the session owes the mail factor, which went to the
        # unconfirmed address; its verify confirms the address (§2.11.3). `next` stays on the
        # session.
        answer: dict[str, Any] = {
            "second_factor": "required",
            "via": mail_factor.VIA,
            "expires_in": int(mail_factor.LIFETIME.total_seconds()),
        }
    else:
        with engine_of(request).begin() as conn:
            answer = {"member": auth.member_of(conn, human_id), "next": next_path}
    response = JSONResponse(answer)
    auth.set_session_cookies(response, request, session_id, csrf, device)
    _clear_signup_cookie(response, request)
    return response


def _made(
    conn: Connection,
    request: Request,
    body: SignupIn,
    hashed: str,
    draft: Any,
    resolved: registration.Resolved,
    normalized: str,
    now: Any,
) -> Any:
    """The account of the `open` path, after the draft's use: a lost race returns its name
    and makes nothing; otherwise (human id, session id, CSRF token, device cookie, next)."""
    hub, origin = settings_of(request), origin_of(request)
    if account_addresses.has_verified_address(conn, normalized):
        return "address_has_account"
    found = t.sign_in_identity.c
    linked = conn.execute(
        select(found.id).where(
            found.provider == draft.provider, found.provider_user_id == draft.provider_user_id
        )
    ).first()
    if linked is not None:
        return "linked"
    terms = resolved.value("terms")
    status = "pending" if resolved.value("approval") == "operator" else "active"
    human_id = new_id("human")
    making = conn.begin_nested()
    try:
        conn.execute(
            insert(t.human).values(
                id=human_id,
                handle=body.handle,
                display_name=body.display_name,
                password_hash=hashed,
                created_at=now,
                last_login_at=now,
                last_seen_at=now,
                account_status=status,
                registered_at=now,
                interface_language=body.interface_language,
                terms_version=terms["version"] if terms is not None else None,
                terms_accepted_at=now if terms is not None else None,
                # Nothing public until the address is confirmed (§2.11.4); kept after it until
                # the human changes them.
                public_profile=False,
                public_presence=False,
            )
        )
        conn.execute(
            insert(t.sign_in_identity).values(
                id=new_id("sign_in_identity"),
                human_id=human_id,
                provider=draft.provider,
                provider_user_id=draft.provider_user_id,
                login=draft.login,
                linked_at=now,
            )
        )
    except IntegrityError:
        making.rollback()
        # The handle was locked and checked above, so the identity is what was taken.
        return "linked"
    making.commit()
    write_guard.make_row(conn, human_id)
    if not handle_register.claim(conn, body.handle, handle_register.HUMAN, human_id):
        raise invalid({"handle": "taken"})  # an organisation took it: nothing made, draft kept
    if body.language is not None:
        preferences.set_language(conn, human_id, body.language)
    registration_accounts.count_made(conn, now)
    unconfirmed.make(conn, hub, human_id, address=draft.address, provider=draft.provider, now=now)
    next_path = paths.safe_next(draft.next_path)
    if status == "pending":
        registration_accounts.wait_for_approval(
            conn, human_id, body.handle, draft.address, normalized, origin.address, now
        )
        next_path = registration_accounts.PENDING_PAGE
    auth.end_presented(conn, request.cookies.get(SESSION_COOKIE))  # session fixation (§2.6.5)
    sessions.forget_expired_addresses(conn)
    session_id, csrf, _, state = second_factor.begin(
        conn,
        hub,
        human_id,
        method="provider",
        address=origin.address,
        user_agent=request.headers.get("user-agent"),
        next_route=next_path,
        provider=draft.provider,
    )
    device = None
    if state == "full":
        device = sessions.remember_device(
            conn, human_id, request.cookies.get(sessions.DEVICE_COOKIE)
        )
    if state != "second_factor":
        # The confirmation mail (§2.11.4); a second-factor session got the mail factor's mail
        # instead, whose verify confirms, and no confirmation mail it could not use (§2.11.3).
        unconfirmed.first_mail(conn, hub, human_id)
    return human_id, session_id, csrf, device, next_path, state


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
