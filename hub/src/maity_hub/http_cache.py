"""The one `If-None-Match` rule every route that answers `304` itself uses (RFC 9110 §13.1.2).

A leaf module: it imports nothing of the hub, so a route, a page module and the landing
helpers can all use it without an import cycle. The dashboard's files under `/assets/` keep
Starlette's own check (`shell.AssetFiles`).
"""

from __future__ import annotations

from starlette.requests import Request


def entity_tags(header: str) -> list[str]:
    """The entity-tags of an `If-None-Match` list (RFC 9110 §8.8.3), each as its quoted
    value without a `W/` prefix. Commas split the list only outside double quotes: a comma or
    a `*` inside a tag is part of it. A member that is no entity-tag (no quotes, an unclosed
    quote, `w/` in lower case, text after the closing quote) is left out, so it never
    matches."""
    tags: list[str] = []
    i, n = 0, len(header)
    while i < n:
        while i < n and header[i] in " \t,":
            i += 1
        if i >= n:
            break
        start = i + 2 if header.startswith("W/", i) else i
        close = header.find('"', start + 1) if start < n and header[start] == '"' else -1
        if close >= 0:
            after = close + 1
            while after < n and header[after] in " \t":
                after += 1
            if after >= n or header[after] == ",":
                tags.append(header[start : close + 1])
                i = after
                continue
            i = after  # text after the closing quote: the member is malformed
        elif start < n and header[start] == '"':
            break  # an unclosed quote runs to the end of the field: nothing more to read
        comma = header.find(",", i)
        if comma < 0:
            break
        i = comma
    return tags


def names(header: str | None, etag: str) -> bool:
    """Whether an `If-None-Match` value names `etag`: the whole field is `*`, or one of its
    entity-tags equals it, a weak tag (`W/"…"`) compared by its value (the weak comparison).
    A `*` inside a list or inside a quoted tag is no wildcard."""
    if not header:
        return False
    if header.strip(" \t") == "*":
        return True
    return etag in entity_tags(header)


def not_modified(request: Request, etag: str) -> bool:
    """Whether the request's `If-None-Match` names `etag`, so the answer is `304`."""
    return names(request.headers.get("if-none-match"), etag)
