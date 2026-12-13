"""The optional join host (docs/api.md §1.1): the same hub under a second hostname,
answering the agent join, the redirect of a person's invitation and nothing else.

`GET /{token}` is the join page and `POST /{token}` the exchange; both are routed to
the public routes by rewriting the path, never by a redirect, so the CLI and the
curl recipe work without following one. A token-shaped path is always the join. An
invitation's link, `GET /i/{token}`, is a `302` to the public `/invite/{token}` without a
lookup: the invitation is accepted signed in, and this host has no session. Maity's tab icon
(`ICON_PATH`), which the join page links, is answered from the package's bytes. A project's
address, `/<owner>/<slug>…`, is a `302` to the same path on the public host. Any other
`GET` or `HEAD` is a `302` to the public start page (`HEAD` with no body). A token
path still answers only `GET` and `POST`, an invitation only `GET`, and any other
method `not_found`. The
host carries no session: cookies and an `Authorization` header are dropped before a
route sees them.
"""

from __future__ import annotations

import re
from typing import Any

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.types import Scope

from maity_hub import landing_files, paths
from maity_hub.config import Settings
from maity_hub.errors import error_response

# One segment in the join token's alphabet and length (`secrets.token_urlsafe(16)`, §3.1).
PLAIN_PATH = re.compile(r"[/A-Za-z0-9._~-]+")
TOKEN_PATH = re.compile(r"^/([A-Za-z0-9_-]{22})\Z")
# The same shape after `/i/`: a person's invitation (§3.4), whose token looks like a join's.
INVITE_PATH = re.compile(r"^/i/([A-Za-z0-9_-]{22})\Z")
_DROPPED = {b"cookie", b"authorization"}


# The crawlers' two files belong to the public host: the join host does not have them.
SEO_FILES = re.compile(r"/robots\.txt|/sitemap\.xml|/sitemap-\d+\.xml")

# The one file the join host serves besides the join: Maity's tab icon, which its page links by
# the same versioned address as every page of the hub (`render.icon_link`, tsk-zm9q07tmsrc5).
# Answered here from the package's bytes, as the public host answers it: no route, no lookup.
ICON_NAME = "brand/favicon.svg"
ICON_PATH = landing_files.PREFIX + ICON_NAME


def hostname(host: str) -> str:
    """The name in a `Host` header: lower case, without the port and trailing dots."""
    host = host.strip().lower()
    if host.startswith("["):
        name = host[: host.find("]") + 1] if "]" in host else host
    else:
        name = host.partition(":")[0]
    return name.rstrip(".")


def requested_host(scope: Scope) -> str:
    """The hostname the first `Host` header names; `X-Forwarded-Host` is not read. Only the
    name as the ASGI server passes it, `host` in lower case, is read: not `net.header_values`,
    which matches a name in any case, so a case-preserving server cannot change which line
    chooses the join host."""
    for name, value in scope.get("headers", []):
        if name == b"host":
            return hostname(value.decode("latin-1"))
    return ""


def is_join_host(scope: Scope, settings: Settings) -> bool:
    """Matched on the hostname alone, so `join.example.`, `:80` or `:0443` are the
    join host too: a variant never reaches the public app (fails closed). The public
    URL names another hostname (`parse_join_url`)."""
    return settings.join_host is not None and requested_host(scope) == settings.join_host


def route(scope: Scope, settings: Settings) -> Response | None:
    """Rewrite `scope` to the public route of the join, or the answer for anything
    else on the join host."""
    match = TOKEN_PATH.match(scope.get("path", ""))
    method = scope.get("method")
    if match and method in ("GET", "POST"):
        token = match.group(1)
        path = f"/join/{token}" if method == "GET" else f"/api/v1/join/{token}"
        scope["path"] = path
        scope["raw_path"] = path.encode("ascii")
        scope["headers"] = [(k, v) for k, v in scope.get("headers", []) if k not in _DROPPED]
        state: dict[str, Any] = scope.setdefault("state", {})
        state["join_host"] = True
        return None
    if match:
        return error_response(404, "not_found", "no such resource")
    invited = INVITE_PATH.match(scope.get("path", ""))
    if invited and method == "GET":
        return RedirectResponse(f"{settings.public_url}/invite/{invited.group(1)}", status_code=302)
    if invited:
        return error_response(404, "not_found", "no such resource")
    if method in ("GET", "HEAD") and scope.get("path") == ICON_PATH:
        # Read as the public host's route reads it (`landing_files.answer_for`): a `Request` over
        # the scope only parses the query and the headers on access; no body is read.
        icon = landing_files.answer_for(ICON_NAME, Request(scope))
        if icon is not None:
            return icon
    if method in ("GET", "HEAD") and SEO_FILES.fullmatch(scope.get("path", "")):
        return error_response(404, "not_found", "no such resource")  # §16.7
    if method in ("GET", "HEAD"):
        # `/<owner>/<slug>…` cannot be a token: it goes on to the same address on the public host.
        parts = scope.get("path", "").strip("/").split("/")
        if (
            len(parts) >= 2
            and parts[0].lower() not in paths.RESERVED_FIRST | {"i", "r"}
            and PLAIN_PATH.fullmatch(scope.get("path", ""))
        ):
            return RedirectResponse(f"{settings.public_url}{scope['path']}", status_code=302)
        return RedirectResponse(f"{settings.public_url}/", status_code=302)
    return error_response(404, "not_found", "no such resource")
