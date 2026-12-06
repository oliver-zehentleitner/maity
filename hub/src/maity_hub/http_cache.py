"""The one `If-None-Match` rule every route that answers `304` itself uses (RFC 9110 §13.1.2).

A leaf module: it imports nothing of the hub, so a route, a page module and the landing
helpers can all use it without an import cycle. The dashboard's files under `/assets/` keep
Starlette's own check (`shell.AssetFiles`).
"""

from __future__ import annotations

from starlette.requests import Request


def names(header: str | None, etag: str) -> bool:
    """Whether an `If-None-Match` value names `etag`: `*`, or one of its comma-separated
    tags equal to it, a weak tag (`W/"…"`) compared by its value (the weak comparison)."""
    if not header:
        return False
    tags = [tag.strip() for tag in header.split(",")]
    return "*" in tags or any(tag.removeprefix("W/") == etag for tag in tags)


def not_modified(request: Request, etag: str) -> bool:
    """Whether the request's `If-None-Match` names `etag`, so the answer is `304`."""
    return names(request.headers.get("if-none-match"), etag)
