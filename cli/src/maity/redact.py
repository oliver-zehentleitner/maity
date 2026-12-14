"""Credentials out of what maity prints (§13: no command prints a credential).

A Git remote may carry a token in its URL (`https://x-access-token:<token>@github.com/…`), and
git and gh repeat that URL in their own errors. Whatever names a remote, an upstream or a line of
their output goes through `without_userinfo` before it reaches a message, an error, a log line or
the hub. A single URL maity names itself (the hub's, a link's) goes through `safe_url`.
"""

from __future__ import annotations

import re
import urllib.parse

# `scheme://userinfo@`: everything between `//` and the last `@` before the path or whitespace,
# so an `@` in a user or a password (`user:p@ss@host`) goes too. Anything else before that `@`
# is taken along, a `?`, `#`, quote, backtick or bracket included: an unencoded one may stand
# in a password, and better too much out than a rest of a password left in.
_USERINFO = re.compile(r"""(?i)\b([a-z][a-z0-9+.-]*://)[^/\s]*@""")


def without_userinfo(text: str) -> str:
    """`text` with the userinfo (`user:password@`) taken out of every URL in it."""
    return _USERINFO.sub(r"\1", text)


# The path segments whose next segment is a secret, compared case-folded and %-decoded:
# a join link's token (`/join/`; `/j/` too, which no hub serves any more but an old link pasted
# into a message still carries), a runner's pairing link (`/r/`, `…/runners/pair/`), an
# invitation's (`/i/`, `/invite/`, `/api/v1/invitations/`). Under `/mail/` every segment after
# the page's name is one (`/mail/verify/<token>`, `/mail/sign-in/<token>`, …).
TOKEN_PREFIXES = frozenset({"join", "j", "r", "i", "invite", "invitations", "pair"})
# A lone segment of lower-case letters and hyphens, as written, is a route (`/skill`, `/help`,
# `/join`), not a token: a token (22 characters of `[A-Za-z0-9_-]`, §3.1) is all of them
# almost never. Checked before case-folding, so a token with capitals stays masked.
ROUTE_WORD = re.compile(r"[a-z-]+")


def _decoded(segment: str) -> str:
    """A segment %-decoded until nothing changes (`%256Aoin` is `join` too), at most a few
    rounds."""
    for _ in range(5):
        once = urllib.parse.unquote(segment)
        if once == segment:
            break
        segment = once
    return segment


def safe_url(url: str) -> str:
    """One URL fit for a message, which may be pasted into a chat or a card where a link works
    for whoever reads it. Kept: scheme, host and port. Dropped: userinfo, the query and the
    fragment, whatever they hold. The path is kept except a link's token, which reads as
    `<token>`: the segment after one of `TOKEN_PREFIXES`, every segment after the page's name
    under `/mail/`, and a path's only segment (a join host's link is the token alone,
    `https://join.example/<token>`) unless it is a route's word (`ROUTE_WORD`). A text
    `urlsplit` refuses reads as `<not a URL>`, one that leaves nothing as `<empty>`."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
    except ValueError:
        return "<not a URL>"
    segments = parts.path.split("/")
    named = [i for i, raw in enumerate(segments) if raw]  # `//` is no segment
    words = {i: _decoded(segments[i]).casefold() for i in named}
    for k, i in enumerate(named):
        before = [words[j] for j in named[:k]]
        lone = len(named) == 1 and not ROUTE_WORD.fullmatch(urllib.parse.unquote(segments[i]))
        if lone or (before and before[-1] in TOKEN_PREFIXES):
            segments[i] = "<token>"
        elif len(before) >= 2 and "mail" in before[:-1]:
            segments[i] = "<token>"
    path = "/".join(segments)
    return urllib.parse.urlunsplit((parts.scheme, host, path, "", "")) or "<empty>"
