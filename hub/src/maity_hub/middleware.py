"""Every request passes through here before routing (docs/api.md §1, §2.2, §2.5).

- the client address and scheme, from forwarded headers of trusted proxies only;
- the body cap (64 KiB) and the credential filter over body and query string;
- the headers every response carries: `Maity-Server-Time`, `Cache-Control:
  no-store`, `X-Content-Type-Options: nosniff`, HSTS over TLS, and on HTML a CSP and the
  framing, opener, referrer and permissions headers.
  An API answer also carries the dashboard's version, `Maity-Web-Version`.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import unquote_to_bytes

from sqlalchemy import Engine
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from maity_hub import body as body_reader
from maity_hub import (
    clock,
    events,
    forge_webhook,
    image_tools,
    join_host,
    maintenance,
    net,
    paths,
    request_stats,
    route_limits,
    shell,
)
from maity_hub.auth import caller, credentials
from maity_hub.auth.leaks import revoke_leaked
from maity_hub.config import Settings
from maity_hub.db import retrying
from maity_hub.errors import ApiError, database_unavailable, error_response, rate_limited

log = logging.getLogger(__name__)
# The hub's own request log; the server's access log is off (§1.1).
access = logging.getLogger("maity_hub.access")

BODY_CAP = 64 * 1024
# An uploaded logo, banner or avatar may be up to 1 MiB (docs/api.md §1.7, §11.2,
# §6.10); past it the answer is `invalid` with `fields.body: too_large`, not 413.
IMAGE_CAP = image_tools.CAP
_IMAGE_UPLOAD = re.compile(
    r"^/api/v1/(projects/[^/]+/[^/]+/(logo|banner)|me/avatar|agents/[^/]+/avatar|orgs/[^/]+/avatar)$"
)
# The landing page and the legal pages may hold 256 KiB and 64 KiB-per-text of Markdown
# (§16.7, §16.7.1); JSON escaping can grow it on the wire, so their PATCH alone takes a
# larger body, 512 KiB.
LANDING_CAP = 512 * 1024
# An attachment upload is one raw file of up to 10 MiB (§8.7); the body cap of §1.7 does not
# apply to it, the file cap does.
ATTACHMENT_CAP = 10 * 1024 * 1024
_ATTACHMENT_UPLOAD = re.compile(r"^/api/v1/projects/[^/]+/[^/]+/attachments$")
_AUTH_PAGES = "/api/v1/admin/settings/auth-pages"  # §16.7.4
_LANDING_SETTINGS = ("/api/v1/admin/settings/landing", "/api/v1/admin/settings/legal", _AUTH_PAGES)
# The drafts a preview takes are as large as the setting they preview (§16.7, §16.7.1).
_LANDING_PREVIEWS = (
    "/api/v1/admin/settings/landing/preview",
    "/api/v1/admin/settings/legal/preview",
    f"{_AUTH_PAGES}/check",
)
# The policy of every HTML document that brings none of its own: the app shell at every path
# (§1.1, §16.11). `base-uri` is `'self'`, not `'none'`: the shell's own `<base href="/assets/">`
# (shell.BASE) must keep working.
CSP = (
    "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)
# What every HTML document carries unless its route set the header itself (§1.1): no page of the
# hub is ever framed, opens a window that keeps a handle on it, or needs these devices.
HTML_HEADERS = (
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
)
# With the default policy goes the dashboard's referrer rule; a page with a policy of its own
# chooses its own (the landing and legal pages, the pages with a token in their path).
DEFAULT_REFERRER = (b"referrer-policy", b"same-origin")
# The private Cache-Control a route may set instead of no-store: the project images
# (image_tools.HEADERS) and the avatars and attachments, revalidated on every use
# (image_tools.NO_CACHE_HEADERS); and a reader's
# own answer that names it so, as `GET /people/{handle}` (§6.27).
ROUTE_CACHE = frozenset(
    {
        b"private, max-age=21600",
        b"private, max-age=60",  # the landing page and its variants while campaigns count (§16.7.2)
        b"private, no-cache",
        b"no-cache",
        b"private, no-store",
    }
)
# The answers a visitor without a session may cache: the badge, the instance's landing page
# (§16.7) and the sign-in pages. What the dashboard reads of a public page and the list of its
# Explore (§16.9) are the same for every caller, signed in or not, and cacheable publicly for all.
PUBLIC_PATHS = re.compile(
    r"/badge/(?:[^/]+/)?[^/]+\.svg|/api/v1/landing|/api/v1/legal|/api/v1/auth/pages/[^/]+"
    r"|/api/v1/site/chrome"
    r"|/api/v1/public/pages/.+|/api/v1/public/explore"
    r"|/|/(?:impressum|privacy|terms)(?:/[^/]+)?"
)
# A picture a public page shows (§6.10): its address changes with the picture, so a browser
# keeps it a day; a shared cache no longer than a public page, so it goes within a minute
# once the picture stops being public.
PUBLIC_AVATARS = re.compile(r"/api/v1/avatars/public/[^/]+")
PUBLIC_AVATARS_CACHE = b"public, max-age=86400, s-maxage=60"
# A member's picture asked for under its current digest (§6.10): that address never names
# another picture, so the reader's browser keeps it for good; `private`, because the route
# answers only a caller who may read it. Any other request keeps `private, no-cache`.
AVATARS = re.compile(r"/api/v1/avatars/[^/]+")
AVATARS_CACHE = b"private, max-age=31536000, immutable"
# The two plain files a crawler asks for (§16.7), cached for an hour.
SEO_PATHS = re.compile(r"/robots\.txt|/sitemap\.xml|/sitemap-\d+\.xml")
# The landing page's own files (§16.7): a file asked for under its digest may be cached for good;
# one asked for under another answers `no-cache` (in ROUTE_CACHE), so a stale link repairs itself.
LANDING_FILES = re.compile(r"/assets/landing/.+")
LANDING_FILES_CACHE = b"public, max-age=31536000, immutable"
# The dashboard's files (§16.11) the same way: one asked for under its version may be cached for
# good, any other answers `no-cache` (shell.AssetFiles decides, hub/context/serving.md).
DASHBOARD_FILES = re.compile(r"/assets/(?:brand|css|js|vendor)/.+")


# Not refused during a maintenance window (§16.12): health, the window's own routes, the
# sign-in a signed-out admin needs to end it early, and `GET /bootstrap`, whose project parts
# carry the refusal themselves (§5.4). Registration is refused like the rest.
MAINTENANCE_OPEN = re.compile(
    r"/api/v1/(health|maintenance|bootstrap|admin/maintenance(/end|/changes)?"
    r"|auth/(login|logout|session|methods|pages/sign_in|email-link|email-code|second-factor/(verify|email)))"
    r"|/mail/sign-in/[^/]+"
)
# Read only: the web learns from `GET /me` who signed in, so the instance admin finds the
# full page's End button (§16.12).
MAINTENANCE_READ = re.compile(r"/api/v1/me")
# The hub's own server-rendered pages that every caller gets, which answer a small 503 page
# during a window. `/`, `/explore` and a stored public page are the landing or public page for
# a visitor only and the app shell for a signed-in reader, so their routes decide
# (`refusal_page`); every other address outside the API is the app shell or a static file, and
# the app shows the full page itself.
MAINTENANCE_PAGES = re.compile(r"/for/[^/]+|/join/[^/]+|/r/[^/]+|/mail/.+")


class HubMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings, engine: Engine) -> None:
        self.app = app
        self.settings = settings
        self.engine = engine

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        origin = net.resolve(scope, self.settings.trusted_proxies)
        scope.setdefault("state", {})["origin"] = origin
        scope["state"]["began"] = time.monotonic()
        # Decided before anything is logged: the log masks every path there (§1.1).
        on_join_host = join_host.is_join_host(scope, self.settings)
        scope["state"]["on_join_host"] = on_join_host
        path = scope.get("path", "")
        public: bytes | None = None
        if on_join_host and scope.get("method") in ("GET", "HEAD") and path == join_host.ICON_PATH:
            public = LANDING_FILES_CACHE  # the one file the join host answers (tsk-zm9q07tmsrc5)
        elif not on_join_host and scope.get("method") in ("GET", "HEAD"):
            if PUBLIC_PATHS.fullmatch(path):
                public = b"public, max-age=60"
            elif PUBLIC_AVATARS.fullmatch(path):
                public = PUBLIC_AVATARS_CACHE
            elif AVATARS.fullmatch(path):
                public = AVATARS_CACHE  # only `routes.avatars.get_avatar` chooses it
            elif SEO_PATHS.fullmatch(path):
                public = b"public, max-age=3600"  # robots.txt and sitemap.xml (§16.7)
            elif LANDING_FILES.fullmatch(path) or DASHBOARD_FILES.fullmatch(path):
                public = LANDING_FILES_CACHE
            elif self.settings.public_pages and not paths.is_hub_path(path):
                # A public page may be cached; only the stored page's answer asks for it, the
                # app shell of the same address stays `no-cache` (§16.9).
                public = b"public, max-age=60"
        # HSTS only on an answer that went out over TLS (§2.5): a plain-HTTP hub at home never
        # tells a browser to insist on a TLS it does not have.
        hsts = (
            f"max-age={self.settings.hsts_max_age}".encode()
            if origin.tls and self.settings.hsts_max_age
            else None
        )
        # Every API answer (§1.1); on the join host only the exchange, which answers as
        # `POST /api/v1/join/{token}` does, never the redirects and `404`s there.
        if (
            join_host.TOKEN_PATH.match(path) is not None and scope.get("method") == "POST"
            if on_join_host
            else path.startswith("/api/v1/")
        ):
            kept = shell.kept_web_version(self.settings.web_dir)
            # The walk over the files reads the disk: off the event loop.
            web = (
                await run_in_threadpool(shell.web_version, self.settings.web_dir)
                if kept is shell.STALE
                else kept if isinstance(kept, str) else None
            )
        else:
            web = None
        send = _noting_refusal(
            _with_headers(send, public=public, hsts=hsts, web=web), scope["state"]
        )

        raw_query: bytes = scope.get("query_string", b"")
        # The query is matched raw and percent-decoded (§2.2): `mty1%2E…` too. It needs no
        # body, so it answers before every other answer here (a maintenance window, a route
        # limit, the forge webhook, an unknown path, a body over its cap): a credential leaked
        # in the query is revoked whoever sends it, wherever to. The body is not read.
        in_query = credentials.find_all(raw_query) + credentials.find_all(
            unquote_to_bytes(raw_query)
        )
        if in_query:
            await self._leaked(in_query, scope, receive, send)
            return

        if await self._maintenance_refused(scope, receive, send, path):
            return

        table = getattr(getattr(scope.get("app"), "state", None), "route_limits", None)
        if table:
            # The operator's limit on single routes (MAITY_ROUTE_LIMITS, §1.7), after the
            # query's credential filter and before any other work: no body is read, no
            # caller looked up.
            wait = route_limits.wait(scope, table, origin.limit_key)
            if wait:
                refused = rate_limited(wait)
                await error_response(
                    refused.status, refused.code, refused.message, None, refused.headers
                )(scope, receive, send)
                _access(scope, 429)
                return

        if not on_join_host and forge_webhook.matches(scope):
            # Signed, not authenticated, and limited before its body is read (§17.4).
            status = 500
            try:
                status = await forge_webhook.handle(
                    scope, receive, send, self.engine, self.settings.secret_key
                )
            except PoolTimeout:
                # A used-up pool is load: the retryable 503 of any other call (§1.3).
                log.error("database unavailable: no pooled connection was free in time")
                status = 503
                await database_unavailable()(scope, receive, send)
            except Exception:
                # In the envelope like any other route (§1.3); the body is not logged.
                log.exception("unhandled error on %s %s", scope.get("method"), _logged_path(scope))
                await error_response(500, "internal", "an unexpected failure")(scope, receive, send)
            finally:
                _access(scope, status)
            return

        if not on_join_host and _unrouted(scope):
            # Nothing here would read it: 404 before the cap, and the body is never read.
            await _not_found(scope, receive, send)
            return
        # Only the join is served on the join host, and it takes no large body: there every
        # body is held to the default cap, so none is read past it for a caller never checked.
        cap, refuse = (BODY_CAP, _too_large) if on_join_host else _body_cap(scope)
        declared = _content_length(scope)
        if declared is not None and declared > cap:
            await refuse(scope, receive, send)
            return
        if cap > BODY_CAP:
            # A body above the default cap (an attachment, an image, the landing, legal and
            # sign-in pages' settings and their previews) is read only for a caller the
            # headers may authenticate (§1.7, §8.7). Every one of these routes takes a caller.
            # The query was checked above, before this pre-check (§2.2).
            refusal = await self._precheck(scope)
            if refusal is not None:
                await refusal(scope, receive, send)
                _access(scope, refusal.status_code)
                return
        read = await body_reader.read(receive, cap)
        if not isinstance(read, bytes):
            if read is body_reader.TIMED_OUT:
                await body_reader.timed_out()(scope, receive, send)
                _access(scope, 408)
            elif read is body_reader.TOO_LARGE:
                await refuse(scope, receive, send)
            return  # or the client went away
        body = read

        found = credentials.find_all(body)
        if found:
            await self._leaked(found, scope, receive, send)
            return

        scope["state"]["body"] = body
        # A `+` in a query is a literal plus in this API (§2.2), but the query
        # parser underneath reads it as a space; encoding it keeps both the
        # parameters and the canonical query the same as the client meant.
        scope["state"]["raw_query"] = raw_query
        scope["query_string"] = raw_query.replace(b"+", b"%2B")
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        started = False

        status = 500

        async def tracking(message: Message) -> None:
            nonlocal started, status
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
            await send(message)

        if on_join_host:
            answer = join_host.route(scope, self.settings)
            if answer is not None:  # not the join: nothing else is served there (§1.1)
                await answer(scope, replay, tracking)
                _access(scope, status)
                return
        try:
            await self.app(scope, replay, tracking)
        except Exception:
            # Anything unexpected still answers in the envelope with every header
            # of §1.1; the message names no internals (§1.3).
            log.exception("unhandled error on %s %s", scope.get("method"), _logged_path(scope))
            if started:
                raise
            response = error_response(500, "internal", "an unexpected failure")
            await response(scope, receive, send)
        finally:
            _access(scope, status)

    async def _precheck(self, scope: Scope) -> Response | None:
        """The refusal for a caller whom no body could authenticate (`caller.precheck`), or
        None. When the database cannot answer, None: the call fails as any other does."""
        request = Request(scope)
        facts = caller.RequestFacts(
            method=scope.get("method", ""),
            raw_path=scope.get("raw_path") or scope.get("path", "").encode(),
            path=scope.get("path", ""),
            raw_query=scope.get("query_string", b""),
            headers={k.lower(): v for k, v in request.headers.items()},
            cookies=dict(request.cookies),
            body=b"",
            origin=scope["state"]["origin"],
            allow_plain_http=self.settings.allow_plain_http,
            cli_install=self.settings.cli_install,
        )

        def run() -> None:
            with self.engine.begin() as conn:
                caller.precheck(conn, facts)

        try:
            await run_in_threadpool(retrying, run)
        except ApiError as error:
            return error_response(
                error.status, error.code, error.message, error.details, error.headers
            )
        except (OperationalError, InterfaceError):
            return None
        except PoolTimeout:
            # Not handed on to the route: it would wait the pool's timeout a second time.
            log.error("database unavailable: no pooled connection was free in time")
            return database_unavailable()
        return None

    async def _maintenance_refused(
        self, scope: Scope, receive: Receive, send: Send, path: str
    ) -> bool:
        """`503 maintenance` with `Retry-After` while a window runs (§16.12); True when sent."""
        if MAINTENANCE_OPEN.fullmatch(path):
            return False
        if scope.get("method") in ("GET", "HEAD") and MAINTENANCE_READ.fullmatch(path):
            return False
        api = path.startswith("/api/")
        badge = path.startswith("/badge/")
        if not (api or badge or MAINTENANCE_PAGES.fullmatch(path)):
            return False  # the app shell and its files: the app shows the full page
        try:
            found = await run_in_threadpool(maintenance.window_now, self.engine)
        except (OperationalError, InterfaceError):
            return False  # the database's own answer follows on the route
        except PoolTimeout:
            # Answered here: the route would wait the pool's timeout a second time (§1.3).
            log.error("database unavailable: no pooled connection was free in time")
            await database_unavailable()(scope, receive, send)
            _access(scope, 503)
            return True
        if found is None or found["state"] != "running":
            return False
        headers = {"Retry-After": str(maintenance.retry_after(found))}
        if api:
            details = {k: found[k] for k in ("from", "until", "text")}
            response: Any = error_response(
                503, "maintenance", "the hub is in a maintenance window", details, headers
            )
        elif badge:
            from starlette.responses import Response

            response = Response(status_code=503, headers=headers)
        else:
            # The frame as last read, never read in this request: the 503 must not wait for the
            # database (§16.12). The small page while none is kept, and on the join host, which
            # serves none of the frame's stylesheets (§1.1).
            frame = (
                None
                if scope["state"].get("on_join_host")
                else maintenance.cached_frame(self.engine)
            )
            accept = Request(scope).headers.get("accept-language")
            response = maintenance.refusal_page(found, frame, accept)
        await response(scope, receive, send)
        _access(scope, 503)
        return True

    async def _leaked(
        self, found: list[credentials.Presented], scope: Scope, receive: Receive, send: Send
    ) -> None:
        # Refused all the same when the database is down; a verified leak is
        # revoked on its next sighting.
        with contextlib.suppress(OperationalError, InterfaceError, PoolTimeout):
            await run_in_threadpool(self._revoke, found)
        response = error_response(
            400,
            "credential_in_payload",
            "the request contains a string in the hub's credential format",
        )
        await response(scope, receive, send)
        _access(scope, 400)

    def _revoke(self, found: list[credentials.Presented]) -> None:
        with events.transaction(self.engine) as conn:
            revoke_leaked(conn, found)


_TOKEN_PATHS = (
    re.compile(r"^(/join/)[^/]+"),
    re.compile(r"^(/invite/)[^/]+"),  # an invitation (§3.4, §16.11)
    re.compile(r"^(/api/v1/join/)[^/]+"),
    re.compile(r"^(/r/)[^/]+"),
    re.compile(r"^(/api/v1/runners/pair/)[^/]+"),
    re.compile(r"^(/api/v1/invitations/)[^/]+"),  # the invitation's token (§3.4)
    re.compile(
        r"^(/mail/(?:verify|unsubscribe|register|second-factor-reset|second-factor-unlock"
        r"|account-deletion|sign-in)/)[^/]+"
    ),  # §18.6
)


_FIRST_SEGMENT = re.compile(r"^(/)[^/]+")
# An invitation's link on the join host, `/i/{token}` (§1.1): the second segment is the token.
_JOIN_INVITE = re.compile(r"^(/i/)[^/]+")


def _access(scope: Scope, status: int) -> None:
    """The request log (§1.1): method, path and status, and how long the hub took (`ms=`,
    from the middleware's first line to here) and the route's pattern (`route=`)."""
    began = scope.get("state", {}).get("began")
    ms = round((time.monotonic() - began) * 1000) if began is not None else 0
    route = request_stats.route_of(scope)
    held = scope.get("state", {}).get("held", False)  # set by `deps.wait_of`
    refusal = _refusal_of(scope, status)
    request_stats.WINDOW.record(
        status, ms, str(scope.get("method")), "" if held else route, refusal
    )
    access.info(
        "%s %s %s ms=%d route=%s%s",
        scope.get("method"),
        _logged_path(scope),
        status,
        ms,
        route,
        _refusal_text(refusal),
    )


# What a refusal adds to its request log line (§1.1): its code, and its `details.reason` or
# `details.scope`, so a refused call can be told apart in the log. Only a reason the hub
# itself emits is written in `reason=`; anything else (a human-written revocation reason
# among them) is `?`, so free text never reaches the log or the stats lines. `error=` and
# `scope=` stay short code tokens, else `?`.
_LOG_TOKEN = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")
# The hub's own `details.reason` codes. A human writes a credential's revocation reason
# freely; that text is returned in the 401 and is not in this set, so both `credential_revoked`
# paths (the caller and the runner long-poll) log `reason=?` and count as one stats key.
_TRUSTED_REASONS = frozenset(
    {
        "account_deleted",
        "account_pending",
        "action_needs_owner",
        "admin_team_only",
        "agent_owner",
        "agents_only",
        "already_redacted",
        "ambiguous_handle",
        "blocked",
        "bridge_no_governance",
        "bridge_no_restricted",
        "bridge_observer",
        "chat_denied",
        "checklist_open",
        "circle_owner_gone",
        "client_too_old",
        "cover",
        "cross_owner",
        "daily_limit",
        "declined_on_card",
        "deleted",
        "email_link",
        "forge_app_missing",
        "group_incomplete",
        "held_by_gate",
        "holds_cards",
        "humans_only",
        "implied",
        "installation_linked",
        "invalid",
        "invitation_address_mismatch",
        "invitation_stale",
        "invitation_void",
        "isolated",
        "join_rule",
        "leaked_in_payload",
        "may_not_decide",
        "may_not_propose",
        "member_join_limit",
        "member_removed",
        "membership_isolated",
        "method_disabled",
        "moderation_hold",
        "no_account",
        "no_org",
        "not_a_confirmer",
        "not_a_message",
        "not_a_participant",
        "not_a_party",
        "not_a_person",
        "not_admin",
        "not_earlier",
        "not_eligible",
        "not_in_good_standing",
        "not_in_line",
        "not_moderator",
        "not_open_to_outsiders",
        "not_own",
        "not_participant",
        "not_request_holder",
        "not_series_keeper",
        "not_your_bridge",
        "not_your_note",
        "objection_open",
        "observer",
        "open_joins_max",
        "org_role",
        "outside_claim_requests_open_max",
        "outside_claims_max",
        "outside_trust",
        "own_account",
        "own_approvals",
        "owner_only",
        "owner_sets_wake",
        "party_to_takeover",
        "password_paused",
        "password_reset",
        "pending_consent",
        "pr_mismatch",
        "pr_not_found",
        "pr_open",
        "pr_unverified",
        "project_closed",
        "project_moved",
        "project_not_allowed",
        "proposer_lost",
        "proxy_needs_decision",
        "proxy_relays_only",
        "reauthentication_required",
        "redacted",
        "registration_closed",
        "repaired",
        "replaced",
        "repository_changed",
        "repository_not_public",
        "required",
        "restricted",
        "revoked",
        "role_in_use",
        "role_mismatch",
        "round_thread",
        "runner_owner_only",
        "runner_removed",
        "runner_revoked",
        "same_agent_review",
        "same_team_review",
        "second_factor_enrolment_required",
        "second_factor_required",
        "self",
        "session_too_new",
        "settings.role_rules",
        "step_up_required",
        "subtasks_proposed",
        "suspended",
        "task_open",
        "too_many_entries",
        "transfer_stale",
        "unknown",
        "updates_off",
        "vendor_mismatch",
        "waiting",
        "workspace_not_held",
        "workspace_removed",
    }
)
# An error envelope is small; a larger body is not read for the log.
_REFUSAL_BODY_MAX = 16 * 1024


def _refusal_of(scope: Scope, status: int) -> tuple[str, str, str] | None:
    """The code, reason and scope of a refused call as log tokens (`""` for a reason or scope
    the answer does not name), or None for an answer that adds nothing to its log line: a 401,
    403 or 429 always names its code (`?` when no code was seen), any other 4xx only when it
    names a reason or a scope, and no other status anything."""
    if not 400 <= status < 500:
        return None
    refusal = scope.get("state", {}).get("refusal")
    always = status in request_stats.REFUSED
    if not refusal:
        return ("?", "", "") if always else None
    reason = _log_reason(refusal["reason"]) if "reason" in refusal else ""
    scoped = _log_token(refusal["scope"]) if "scope" in refusal else ""
    if not always and not (reason or scoped):
        return None
    return _log_token(refusal["code"]), reason, scoped


def _refusal_tail(scope: Scope, status: int) -> str:
    """The tail of a refused call's request log line (`_refusal_of`, `_refusal_text`)."""
    return _refusal_text(_refusal_of(scope, status))


def _refusal_text(refusal: tuple[str, str, str] | None) -> str:
    """` error=<code>` with ` reason=<r>` and ` scope=<s>` where the answer names them; "" for
    no refusal."""
    if refusal is None:
        return ""
    code, reason, scope = refusal
    return (
        f" error={code}"
        + (f" reason={reason}" if reason else "")
        + (f" scope={scope}" if scope else "")
    )


def _log_token(value: object) -> str:
    return value if isinstance(value, str) and _LOG_TOKEN.fullmatch(value) else "?"


def _log_reason(value: object) -> str:
    """A reason the hub itself emits, else `?` (a human-written revocation reason among them)."""
    token = _log_token(value)
    return token if token in _TRUSTED_REASONS else "?"


def _noting_refusal(send: Send, state: dict[str, Any]) -> Send:
    """Notes a 4xx answer's code (its `Maity-Error` header) and its `details.reason` and
    `details.scope` in `state["refusal"]` for the request log; every message passes on as it
    came, and nothing else of the body is kept."""
    body: bytearray | None = None

    async def wrapped(message: MutableMapping[str, Any]) -> None:
        nonlocal body
        if message["type"] == "http.response.start":
            body = None
            headers = {k.lower(): v for k, v in message.get("headers", [])}
            code = headers.get(b"maity-error")
            if 400 <= message["status"] < 500 and code is not None:
                state["refusal"] = {"code": code.decode("latin-1")}
                if b"content-encoding" not in headers:
                    body = bytearray()
        elif message["type"] == "http.response.body" and body is not None:
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > _REFUSAL_BODY_MAX:
                body = None  # never copied past the cap: the body is not read for the log
            else:
                body += chunk
                if not message.get("more_body", False):
                    state["refusal"].update(_named(bytes(body)))
                    body = None
        await send(message)

    return wrapped


def _named(body: bytes) -> dict[str, object]:
    """`reason` and `scope` from an error envelope's details, where it has them."""
    try:
        details = json.loads(body)["error"]["details"]
    except (ValueError, KeyError, TypeError):
        return {}
    if not isinstance(details, dict):
        return {}
    return {key: details[key] for key in ("reason", "scope") if details.get(key) is not None}


def _logged_path(scope: Scope) -> str:
    """The path for the log: never a query string, join and pairing tokens as `…` (§1.1).
    On the join host any path not rewritten to the join may still carry its token
    (`HEAD /{token}`, `/{token}/`): its first segment is masked as well, and the segment
    after `/i/`, an invitation's."""
    path = str(scope.get("path", ""))
    masked = path
    for pattern in _TOKEN_PATHS:
        masked = pattern.sub(r"\1…", masked)
    if masked == path and scope.get("state", {}).get("on_join_host"):
        masked = _JOIN_INVITE.sub(r"\1…", path)
        if masked == path:
            masked = _FIRST_SEGMENT.sub(r"\1…", path)
    return masked


def _content_length(scope: Scope) -> int | None:
    for key, value in scope.get("headers", []):
        if key.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _unrouted(scope: Scope) -> bool:
    """An API path no route of this hub serves, whatever the method (a route with the
    path but not the method is routed: it answers 405). The dashboard's files, mounted
    at `/`, never answer for `/api/`."""
    path = str(scope.get("path", ""))
    router = getattr(scope.get("app"), "router", None)
    if not path.startswith("/api/") or router is None:
        return False
    # Where the router redirects a path that differs by its trailing slashes (307), as
    # Starlette does it (all of them stripped, or one added), that path is routed too.
    candidates = [path]
    if getattr(router, "redirect_slashes", False) and path != "/":
        candidates.append(path.rstrip("/") if path.endswith("/") else path + "/")
    for candidate in candidates:
        probe = {**scope, "path": candidate}
        for route in router.routes:
            if getattr(route, "name", None) != "web" and route.matches(probe)[0] != Match.NONE:
                return False
    return True


async def _not_found(scope: Scope, receive: Receive, send: Send) -> None:
    response = error_response(404, "not_found", "no such resource")
    await response(scope, receive, send)
    _access(scope, 404)


def _is_attachment_upload(scope: Scope) -> bool:
    return scope.get("method") == "POST" and bool(_ATTACHMENT_UPLOAD.match(scope.get("path", "")))


def _body_cap(scope: Scope) -> tuple[int, Callable[[Scope, Receive, Send], Awaitable[None]]]:
    """The largest body this request may send, and how a larger one is refused."""
    method, path = scope.get("method"), scope.get("path", "")
    if method == "PUT" and _IMAGE_UPLOAD.match(path):
        return IMAGE_CAP, _image_too_large
    if _is_attachment_upload(scope):
        return ATTACHMENT_CAP, functools.partial(_too_large, cap=ATTACHMENT_CAP)
    if (method == "PATCH" and path in _LANDING_SETTINGS) or (
        method == "POST" and path in _LANDING_PREVIEWS
    ):
        return LANDING_CAP, functools.partial(_too_large, cap=LANDING_CAP)
    return BODY_CAP, _too_large


async def _too_large(scope: Scope, receive: Receive, send: Send, cap: int = BODY_CAP) -> None:
    size = f"{cap // 1024 // 1024} MiB" if cap >= 1024 * 1024 else f"{cap // 1024} KiB"
    response = error_response(413, "payload_too_large", f"the body is over {size}")
    await response(scope, receive, send)
    _access(scope, 413)


async def _image_too_large(scope: Scope, receive: Receive, send: Send) -> None:
    response = error_response(
        400, "invalid", "the image is over 1 MiB", {"fields": {"body": "too_large"}}
    )
    await response(scope, receive, send)
    _access(scope, 400)


def _with_headers(
    send: Send, *, public: bytes | None = None, hsts: bytes | None = None, web: str | None = None
) -> Send:
    """`public` is the one caching a successful answer of this path may choose; `hsts` the
    `Strict-Transport-Security` value of a request that arrived over TLS (§2.5), or None;
    `web` the dashboard's version an API answer carries as `Maity-Web-Version` (§1.1)."""

    async def wrapped(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            given = message.get("headers", [])
            headers = [(k, v) for k, v in given if k.lower() not in _SET]
            content_type = next((v for k, v in given if k.lower() == b"content-type"), b"")
            # Every answer is no-store, except the caching a route may choose from
            # ROUTE_CACHE: the logo, banner and avatars, revalidated by ETag (§1.1, §11.2,
            # §6.10). Only a successful GET of the public badge or landing page may choose
            # public caching (§6.20, §16.7).
            chosen = next((v for k, v in given if k.lower() == b"cache-control"), None)
            public_cache = (
                public is not None and message["status"] in (200, 304) and chosen == public
            )
            cache = chosen if chosen in ROUTE_CACHE or public_cache else b"no-store"
            headers += [
                (b"maity-server-time", clock.rfc3339(clock.now(), millis=True).encode()),
                (b"cache-control", cache),
                (b"x-content-type-options", b"nosniff"),
            ]
            if hsts is not None:
                headers.append((b"strict-transport-security", hsts))
            if web is not None:
                headers.append((b"maity-web-version", web.encode()))
            if content_type.startswith(b"text/html"):
                named = {k.lower() for k, _ in headers}
                extra = [h for h in HTML_HEADERS if h[0] not in named]
                if b"content-security-policy" not in named:
                    # the landing and legal pages bring a stricter one of their own (§16.7)
                    extra.append((b"content-security-policy", CSP.encode()))
                    if b"referrer-policy" not in named:
                        extra.append(DEFAULT_REFERRER)
                headers += extra
            message["headers"] = headers
        await send(message)

    return wrapped


_SET = {
    b"maity-server-time",
    b"cache-control",
    b"x-content-type-options",
    b"strict-transport-security",
    b"maity-web-version",
}
