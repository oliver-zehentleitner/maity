"""One reading of a repository URL or a Git remote for the CLI and the runner.

Two readers share one grammar:

- `parse` reads a repository entry of the runner's configuration (`limits.repositories`, the
  keys of `[repositories.*]`) or a project's repository URL: a URL `scheme://[user@]host
  [:port]/path`, git's scp form `[user@]host:path` or a bare `host[:port]/path`, the form the
  dashboard writes. There `host:2222/o/n` and `git@host:2222/o/n` carry port 2222 when two
  path segments or more follow the digits, as the runner has always read its entries.
- `remote` reads a Git remote (a clone's origin, the join's remotes, the remote `maity report`
  asks gh about) as git reads it, by its transport: a URL, or the scp form, whose path is what
  follows the colon, digits and all (`git@host:2222/o/n` is path `2222/o/n` on the default
  port). A bare `host/o/n` is a local path to git and names no host.

What comes out is a `Repo`: the host with ASCII letters lowercased, the port or None, and the
path with one trailing `/` dropped and one `.git` that ends its last segment (not a segment
that is only `.git` or `*.git`). The user is dropped, the port is kept: `host:2222/o/n` and
`host/o/n` are two repositories (cli/context/runner.md). Segment boundaries stay: no other `/`
is removed, so an empty segment stays empty and is refused by `problem` or compares unequal.

Both readers check the syntax before they normalise and fail closed: a value that two readers
could take for two repositories names no repository (None). `parse` drops whitespace around a
configuration entry first; `remote` reads the remote raw. Then it is a value with whitespace, a
control character, `?`, `#`, `\\` or `%` anywhere; a `://` that does not start a URL of a known
transport (http, https, ssh, git, git+ssh, ssh+git); git's `transport::address` helper form,
wherever it would be read (before an IPv6 host too); a user with a character outside RFC 3986's
user info or more than one `@`, and an `@` in the path of the scp or bare form or a `:` in the
user of the scp form; a host that is not a name of ASCII letters, digits, `.`, `_` and `-` or a
valid bracketed IPv6 address; a port that is not 1 to 65535 in ASCII digits.
A URL is read by `urllib.parse.urlsplit` as well, and a host or port it reads differently
names no repository either.

On Windows a drive path (`C:\\x`, `C:/x`) is a local path, as git reads a remote there;
elsewhere git reads `C:/x` as host `C`, and so does `remote`. A configuration entry in that
shape is refused everywhere: it is a local path on the host the file may move to.

Neither reader decides what may be cloned; that stays with the runner's own gate
(`maity_runner.config.repository_url_ok`). Standard library only, no network.
"""

from __future__ import annotations

import ipaddress
import os
import re
import urllib.parse
from dataclasses import dataclass

# What no repository holds and what a URL parser and git could read differently: whitespace
# and control characters (urlsplit deletes tab, CR and LF), `?`, `#`, a backslash, `%`.
# `\ud800-\udfff`: a byte that was not UTF-8, as `surrogateescape` carries it, so that the value
# names no repository (it is never replaced by another character).
_AMBIGUOUS = re.compile(r"[\s\x00-\x1f\x7f?#\\%\ud800-\udfff]")
_SCHEME_URL = re.compile(r"\A([A-Za-z][A-Za-z0-9+.-]*)://")
# git's `helper::address` form (transport.c: a run of scheme characters, maybe none, then
# `::`): a remote helper, never a host, whatever follows.
_HELPER = re.compile(r"\A[A-Za-z0-9+.-]*::")
_TRANSPORTS = frozenset({"http", "https", "ssh", "git", "git+ssh", "ssh+git"})
_DRIVE = re.compile(r"\A[A-Za-z]:[\\/]")
_PORT = re.compile(r"[0-9]{1,5}")
# RFC 3986 user info (unreserved, sub-delims and `:`), without percent escapes.
_USERINFO = re.compile(r"[A-Za-z0-9._~!$&'()*+,;=:-]+")
# A host as a remote may name it: a DNS name or an ssh alias.
_NAME = re.compile(r"[A-Za-z0-9._-]+")
# A config entry's host (after lowercasing): labels of letters and digits, hyphens only
# inside. So `.`, `..`, an empty label (`a..b`) and a label that starts or ends with `-` are no
# host name.
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
# One segment of a repository's path, the hub's own (hub/src/maity_hub/forge.py `_SEGMENT`, §6.1).
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,255}")
# Hosts whose repository is always exactly `owner/name`, the hub's own
# (hub/src/maity_hub/forge.py `TWO_SEGMENTS`, §6.1): a longer path there is one of its pages.
TWO_SEGMENTS = frozenset({"github.com", "bitbucket.org"})
# How many segments a repository's path has on every other host: a group, any subgroups and the
# project, the hub's own (hub/src/maity_hub/gitlab.py `PATH_SEGMENTS`, §6.1, §17.4.1).
PATH_SEGMENTS = (2, 22)
# The longest repository URL the hub stores, `https://<host>/<path>` (hub/src/maity_hub/forge.py
# `STORED_URL_MAX`, §6.1). `problem` measures a value in that form, so a repository the hub
# stores is never refused here and one it cannot store is never taken (cli/context/runner.md).
STORED_URL_MAX = 2048
# A repository as the runner records it for maity (`recorded`): a lowercase host without a port
# and 2 to 22 path segments, no scheme, no user.
_RECORDED = re.compile(r"[a-z0-9.-]+(?:/[A-Za-z0-9_.-]+){2,22}")
_UPPER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


@dataclass(frozen=True)
class Repo:
    host: str
    port: int | None
    path: str


def _lower(host: str) -> str:
    """ASCII letters only: `str.lower` would map U+212A (KELVIN SIGN) to `k`, another host."""
    return host.translate(_UPPER)


def _strip(path: str) -> str:
    """`path` without one trailing `/` and without one `.git` that ends its last segment, as
    the hub stores a URL (§6.1). A last segment that is only `.git` (`o/n/.git`) or `*.git`
    stays, and no other `/` is dropped: removing either would merge segments into another
    repository (`o/n/.git` into `o/n`, `o/n//` into `o/n`)."""
    if path.endswith("/"):
        path = path[:-1]
    last = path.rpartition("/")[2]
    if len(last) > len(".git") and last.endswith(".git") and last != "*.git":
        path = path[: -len(".git")]
    return path


def _port(text: str) -> int | None:
    """The port `text` names, 1 to 65535 in ASCII digits only (a whole-field match, so no
    trailing newline either); None for anything else, the empty text included."""
    if not _PORT.fullmatch(text) or not 0 < int(text) < 65536:
        return None
    return int(text)


def _host(text: str) -> str | None:
    """`text` as a host, lowercased: a name or a bracketed IPv6 address; None otherwise."""
    if text.startswith("["):
        if not text.endswith("]"):
            return None
        try:
            ipaddress.IPv6Address(text[1:-1])
        except ValueError:
            return None
        return _lower(text)
    if not _NAME.fullmatch(text) or text in (".", ".."):
        return None
    return _lower(text)


def _user(text: str) -> tuple[str, str] | None:
    """`(user, rest)` of `[user@]rest`, `user` empty for none; None for more than one `@` or a
    user outside RFC 3986's user info."""
    if text.count("@") > 1:
        return None
    user, at, rest = text.rpartition("@")
    if at and not _USERINFO.fullmatch(user):
        return None
    return user, rest


def _authority(text: str) -> tuple[str, int | None] | None:
    """`(host, port)` of a URL's authority `[user@]host[:port]`, checked whole before the user
    is dropped; None when any part of it is not well formed."""
    split = _user(text)
    if split is None:
        return None
    hostport = split[1]
    if hostport.startswith("["):
        end = hostport.find("]")
        if end == -1:
            return None
        name, after = hostport[: end + 1], hostport[end + 1 :]
    else:
        name, colon, digits = hostport.partition(":")
        after = colon + digits
    host = _host(name)
    if host is None:
        return None
    if not after:
        return host, None
    port = _port(after[1:]) if after.startswith(":") else None
    if port is None:
        return None
    return host, port


def _url(value: str) -> Repo | None:
    """The repository a URL of a known transport names, or None. The authority ends at the
    first `/` (`?`, `#` and a backslash never reach here) and is checked whole; then
    `urllib.parse.urlsplit` reads the same URL, and a host or port it reads differently names
    no repository."""
    match = _SCHEME_URL.match(value)
    if match is None or match.group(1).lower() not in _TRANSPORTS:
        return None
    authority, slash, path = value[match.end() :].partition("/")
    found = _authority(authority)
    if found is None:
        return None
    host, port = found
    try:
        parts = urllib.parse.urlsplit(value)
        their_port = parts.port
    except ValueError:
        return None
    if parts.hostname != host.strip("[]") or their_port != port:
        return None
    return Repo(host, port, _strip(path))


def _scp(value: str) -> tuple[str, str] | None:
    """`(host, path)` of git's scp form `[user@]host:path` (an IPv6 host in brackets), or None
    when `value` is not that form: no `:` before the first `/`, git's `transport::address`
    helper form (refused before any branch, so before an IPv6 host too), a `:` in the user, or
    a malformed user or host. The host part ends at the first `:` (after the `]` of an IPv6
    host); the path is everything after it."""
    if _HELPER.match(value):
        return None  # `transport::address`, a remote helper, not a host
    bracket = value.find("[")
    if bracket != -1 and (bracket == 0 or value[bracket - 1] == "@"):
        if ":" in value[:bracket]:
            return None  # a `:` before the host: as in the name form, no user takes one
        end = value.find("]", bracket)
        if end == -1 or value[end + 1 : end + 2] != ":":
            return None
        left, path = value[: end + 1], value[end + 2 :]
    else:
        colon, slash = value.find(":"), value.find("/")
        if colon == -1 or (slash != -1 and slash < colon):
            return None
        left, path = value[:colon], value[colon + 1 :]
        if path.startswith(":"):
            return None  # `transport::address`, a remote helper, not a host
    if "/" in left or "@" in path:
        return None  # an `@` after the colon could be read as a user of another host
    split = _user(left)
    if split is None:
        return None
    host = _host(split[1])
    return (host, path) if host is not None else None


def _checked(value: str) -> str | None:
    """`value`, or None when it is empty or ambiguous before any form is read: a character in
    `_AMBIGUOUS` (whitespace at either end too), a `://` that does not start a URL, or git's
    `helper::address` form."""
    if not value or _AMBIGUOUS.search(value):
        return None
    if "://" in value and not _SCHEME_URL.match(value):
        return None
    if _HELPER.match(value):
        return None
    return value


def parse(value: str) -> Repo | None:
    """The repository a runner configuration entry or a project's repository URL names, or
    None (a local path, a malformed or ambiguous value). Reads a URL, the scp form, with
    `host:2222/o/n` as port 2222 when two path segments or more follow the digits, and the
    bare `[user@]host[:port]/path`. Whitespace around an entry is dropped first, as the
    runner has always taken its entries (a TOML string may carry it); inside it is refused."""
    text = _checked(value.strip())
    if text is None:
        return None
    if _SCHEME_URL.match(text):
        return _url(text)
    if _DRIVE.match(text):
        return None  # a local path where the file is read on Windows
    scp = _scp(text)
    if scp is not None:
        host, path = scp
        digits, _, after = path.partition("/")
        if _PORT.fullmatch(digits) and len(_strip(after).split("/")) >= 2:
            port = _port(digits)
            return Repo(host, port, _strip(after)) if port is not None else None
        return Repo(host, None, _strip(path))
    if ":" in text.partition("/")[0]:
        return None  # an scp form with a malformed user or host
    authority, _, path = text.partition("/")
    if "@" in path:
        return None  # could be read as a user of another host
    found = _authority(authority)
    if found is None:
        return None
    return Repo(found[0], found[1], _strip(path))


def remote(value: str) -> Repo | None:
    """The repository a Git remote names, read by its transport as git reads it, or None (a
    local path, a bare `host/path`, a transport helper, a malformed or ambiguous value). In
    the scp form the path is everything after the colon: `git@host:2222/o/n` is path
    `2222/o/n` on the default port. The remote is read raw, as git holds it: whitespace or a
    newline around it is no part of a repository, so such a remote names none."""
    text = _checked(value)
    if text is None:
        return None
    if _SCHEME_URL.match(text):
        return _url(text)
    if os.name == "nt" and _DRIVE.match(text):
        return None
    scp = _scp(text)
    if scp is None:
        return None
    host, path = scp
    return Repo(host, None, _strip(path))


def key(repo: Repo) -> str:
    """`host[:port]/path`, the form two repositories are compared in (`host[:port]` alone
    when there is no path)."""
    where = repo.host if repo.port is None else f"{repo.host}:{repo.port}"
    return f"{where}/{repo.path}" if repo.path else where


def normalise(value: str) -> str | None:
    """`key(parse(value))`, or None when `value` names no repository."""
    repo = parse(value)
    return key(repo) if repo is not None else None


def remote_key(value: str) -> str | None:
    """`key(remote(value))`, or None when the remote names no repository."""
    repo = remote(value)
    return key(repo) if repo is not None else None


def host(url: str) -> str | None:
    """The host of a Git remote (a URL or the scp form), lowercased, an IPv6 address without
    its brackets; None when `remote` reads no repository from it."""
    repo = remote(url)
    return repo.host.strip("[]") if repo is not None else None


def segments_ok(host: str, count: int) -> bool:
    """Whether a repository on `host` (lowercased, without a port) may have a path of `count`
    segments, as the hub stores it (§6.1): exactly two on `TWO_SEGMENTS`, `PATH_SEGMENTS`
    (2 to 22) on every other host."""
    if host in TWO_SEGMENTS:
        return count == 2
    low, high = PATH_SEGMENTS
    return low <= count <= high


def _count_problem(host: str, count: int) -> str | None:
    """What `segments_ok` refuses, in words; None when it accepts."""
    if segments_ok(host, count):
        return None
    if host in TWO_SEGMENTS:
        return f"expected owner/name after the host, found {count} path segment(s)"
    low, high = PATH_SEGMENTS
    return (
        f"expected {low} to {high} path segments after the host (owner/name, or a group, its "
        f"subgroups and the name), found {count}"
    )


def problem(value: str, wildcard: bool = False) -> str | None:
    """Why `value` is not a repository entry of the runner's configuration, `host/<path>` in
    any form `parse` reads (`host/<group path>/*` too with `wildcard`), or None. The path is
    no wider than the hub takes it (§6.1, `segments_ok`): exactly `owner/name` on github.com
    and bitbucket.org, 2 to 22 segments on every other host; each segment letters, digits,
    `.`, `_` and `-`, never `.`, `..` or a bare `-` (GitLab's `/-/` begins a page), not ending
    in `.git` or `.atom`. `*` stands only for the whole last segment and counts as one. The
    whole is no longer than the hub stores: `https://<host>/<path>` at most `STORED_URL_MAX`
    characters, measured without scheme, user, port and the `.git` `parse` drops."""
    if not value.strip():
        return "empty"
    if _AMBIGUOUS.search(value.strip()):
        return "a space, a control character, `#`, `?`, `\\` or `%` is no part of a repository"
    repo = parse(value)
    if repo is None:
        return (
            "no host (a local path, a malformed or ambiguous user, host or port, or a port "
            "that is not 1 to 65535)"
        )
    if not _HOST.fullmatch(repo.host):
        return f"the host {repo.host!r} is not a host name (letters, digits, `.` and `-`)"
    stored = len(f"https://{repo.host}/{repo.path}")
    if stored > STORED_URL_MAX:
        return (
            f"longer than the hub stores: https://<host>/<path> is {stored} characters, at "
            f"most {STORED_URL_MAX}"
        )
    segments = repo.path.split("/") if repo.path else []
    wrong = _count_problem(repo.host, len(segments))
    if wrong:
        return wrong
    if wildcard and segments[-1] == "*":
        segments = segments[:-1]
    elif "*" in repo.path:
        if wildcard:
            return "`*` stands only for the whole name, as host/owner/* or host/group/sub/*"
        return "no wildcard here"
    for segment in segments:
        if segment in (".", ".."):
            return f"{segment!r} is no owner, group or name"
        if segment == "":
            return "an empty path segment"
        if segment == "-":
            return "'-' is no owner, group or name (it begins a page under a GitLab project)"
        if not _SEGMENT.fullmatch(segment):
            return (
                f"{segment!r}: a path segment takes letters, digits, `.`, `_` and `-` only "
                "(1 to 255)"
            )
        if segment.lower().endswith((".git", ".atom")):
            return f"{segment!r}: a path segment does not end in `.git` or `.atom`"
    return None


def recorded(value: str) -> bool:
    """Whether `value` is a repository line of the runner's records for maity (the
    `pull_requests` record of `maity gh`, the `push` record of `maity git push`), for their
    writer (`adapters.push_record`) and both readers alike: `host/<path>` with a lowercase
    host, no port, scheme or user, that is also a repository entry (`problem`: a host name, as
    many segments as the hub stores on that host, each one the hub's, the hub's length). As
    `parse` reads it, one `.git` that ends the whole value is dropped before the check."""
    return _RECORDED.fullmatch(value) is not None and problem(value) is None
