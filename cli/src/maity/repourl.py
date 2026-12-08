"""One reading of a repository URL or a Git remote for the CLI and the runner.

Three forms name a repository, and `parse` reads each of them the same way everywhere:

- a URL, `scheme://[user@]host[:port]/path` (https, ssh, or any other scheme);
- git's scp form, `[user@]host:path`, where a `:` comes before any `/`;
- a bare `host[:port]/path`, the form the runner's configuration and the dashboard write.

What comes out is a `Repo`: the host with ASCII letters lowercased, the port or None, and the
path without a leading or trailing `/` and without one `.git` that ends its last segment
(not a segment that is only `.git` or `*.git`). The user is dropped, the
port is kept: `host:2222/o/n` and `host/o/n` are two repositories (cli/context/runner.md). The
path keeps its case and anything else in it, so a malformed path stays malformed and is refused
by `problem` or by the caller's own check, never cleaned into another repository.

Two cases where the forms meet:

- `[user@]host:2222/o/n` is the port form when what follows the digits has two path segments
  or more, as the runner has always read its config entries; git itself would read the scp
  form's `2222/o/n` as the path. `git@host:1234/name` (one segment after the digits) is the
  scp form, owner `1234`.
- On Windows a drive path (`C:\\x`, `C:/x`) is a local path, as git reads it there; elsewhere
  git reads `C:/x` as host `C`, and so does `parse`.

`parse` decides only the reading; whether a URL may be cloned stays with the runner's own gate
(`maity_runner.config.repository_url_ok`). Standard library only, no network.
"""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass

# A URL form starts with an RFC 3986 scheme and `://`; a `://` anywhere else (a local path
# `/srv/git/x://github.com/o/n`, an scp path, git's `ext::` helper) does not start a URL.
_SCHEME_URL = re.compile(r"\A[A-Za-z][A-Za-z0-9+.-]*://")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_PORT = re.compile(r"\A[0-9]{1,5}\Z")
# A config entry's host (after lowercasing): labels of letters and digits, hyphens only
# inside. So `.`, `..`, an empty label (`a..b`) and a label that starts or ends with `-` are no
# host name.
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(rf"\A{_LABEL}(?:\.{_LABEL})*\Z")
# One segment of `owner/name`, the hub's own (hub/src/maity_hub/forge.py `SEGMENT`, §6.1).
_SEGMENT = re.compile(r"\A[A-Za-z0-9._-]{1,255}\Z")
# What a URL parser and git could read differently, and what no repository path holds.
_NOISE = re.compile(r"[\s#?\\%]")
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
    """`path` without leading and trailing `/` and without one `.git` that ends its last
    segment. A last segment that is only `.git` (`o/n/.git`) or `*.git` (`o/*.git`) stays:
    dropping it would clean a malformed path into `o/n` or `o/*`, another repository."""
    path = path.strip("/")
    last = path.rpartition("/")[2]
    if len(last) > len(".git") and last.endswith(".git") and last != "*.git":
        path = path[: -len(".git")]
    return path


class _BadPort(ValueError):
    """A port that is not 1 to 65535."""


def _port(text: str) -> int | None:
    """The port of `text`, None for none (empty); `_BadPort` for one that is not 1 to 65535."""
    if not text:
        return None
    if not _PORT.match(text) or not 0 < int(text) < 65536:
        raise _BadPort(text)
    return int(text)


_AUTHORITY_ENDS = "/?#\\"


def _url(value: str) -> Repo | None:
    """The repository a URL `scheme://[user@]host[:port][/path]` names, read by
    `urllib.parse.urlsplit`: the authority ends at `/`, `?` or `#`, as for git and RFC 3986
    (`https://evil.com?@github.com/o/n` is host `evil.com`, with an empty path and the query
    `@github.com/o/n`). A backslash ends the authority too, where urlsplit lets it run on
    (`https://evil.com\\@github.com/o/n` would be host `github.com`): the authority is cut there
    and read on its own, and what follows the backslash is path. A query or fragment stays in
    the path, so it is not cleaned away. None when urlsplit refuses the URL (a bad port, an
    invalid IPv6 host), when it names no host or port 0, or when tab, CR or LF stand in it
    (urlsplit would delete them, and `https://host:22\\n/o/n` would be port 22)."""
    if any(c in value for c in "\t\r\n"):
        return None
    scheme_end = value.index("://") + 3
    rest = value[scheme_end:]
    ends = [i for i in (rest.find(d) for d in _AUTHORITY_ENDS) if i != -1]
    end = min(ends) if ends else len(rest)
    authority, remainder = rest[:end], rest[end:]
    try:
        parts = urllib.parse.urlsplit(value[: scheme_end + end] + "/")
        port = parts.port
    except ValueError:
        return None
    hostname = parts.hostname
    if not hostname or port == 0:
        return None
    # An IPv6 literal keeps its brackets in the key, as the runner's entries have always had.
    host = f"[{hostname}]" if authority.rpartition("@")[2].startswith("[") else hostname
    # The path, with a query, a fragment or a backslash and what follows it kept in it.
    return Repo(_lower(host), port, _strip(remainder))


def parse(value: str, bare: bool = True) -> Repo | None:
    """The repository `value` names, or None when it names no host: a local path, a drive
    path on Windows, a URL without a host or with a port that is not 1 to 65535. With
    `bare=False` a `host/path` without a scheme is a local path too, as git reads a remote."""
    repo = _parse(value, bare)
    if repo is None or not _is_host(repo.host):
        return None
    return repo


def _is_host(host: str) -> bool:
    """Whether `host` (lowercased) can be a host. A relative local path `./o/n` or `../o/n`
    reads `.` or `..` before the `/`, and neither is a host."""
    return host not in (".", "..")


def _parse(value: str, bare: bool) -> Repo | None:
    value = value.strip()
    if not value:
        return None
    if _SCHEME_URL.match(value):
        return _url(value)
    if os.name == "nt" and _DRIVE.match(value):
        return None
    colon, slash = value.find(":"), value.find("/")
    if colon != -1 and (slash == -1 or colon < slash):
        host = value[:colon].rpartition("@")[2]
        path = value[colon + 1 :]
        if not host:
            return None
        digits, _, after = path.partition("/")
        # A tab, CR or LF where a port could stand (`git@host:22\n/o/n`) is no port and no
        # repository: not read as the scp path `22\n/o/n` either.
        if any(c in digits for c in "\t\r\n"):
            return None
        if _PORT.fullmatch(digits) and len(_strip(after).split("/")) >= 2:
            try:
                return Repo(_lower(host), _port(digits), _strip(after))
            except _BadPort:
                return None
        return Repo(_lower(host), None, _strip(path))
    if not bare:
        return None
    authority, _, path = value.partition("/")
    host = authority.rpartition("@")[2]
    if not host:
        return None
    return Repo(_lower(host), None, _strip(path))


def key(repo: Repo) -> str:
    """`host[:port]/path`, the form two repositories are compared in (`host[:port]` alone
    when there is no path)."""
    where = repo.host if repo.port is None else f"{repo.host}:{repo.port}"
    return f"{where}/{repo.path}" if repo.path else where


def normalise(value: str) -> str | None:
    """`key(parse(value))`, or None when `value` names no host."""
    repo = parse(value)
    return key(repo) if repo is not None else None


def host(url: str) -> str | None:
    """The host of a Git remote (a URL or the scp form), lowercased; None for a local path, a
    bare `host/path` (git reads that as a path) and a URL without a host."""
    repo = parse(url, bare=False)
    return (repo.host.strip("[]") or None) if repo is not None else None


def problem(value: str, wildcard: bool = False) -> str | None:
    """Why `value` is not a repository entry of the runner's configuration, `host/owner/name`
    in any form `parse` reads (`host/owner/*` too with `wildcard`), or None. Owner and name
    are no wider than the hub takes them (§6.1): one segment each of letters, digits, `.`, `_`
    and `-`, never `.` or `..`, not ending in `.git` or `.atom`."""
    if not value.strip():
        return "empty"
    if _NOISE.search(value.strip()):
        return "a space, `#`, `?`, `\\` or `%` is no part of a repository"
    repo = parse(value)
    if repo is None:
        return "no host (a local path, or a port that is not 1 to 65535)"
    if not _HOST.match(repo.host):
        return f"the host {repo.host!r} is not a host name (letters, digits, `.` and `-`)"
    segments = repo.path.split("/") if repo.path else []
    if len(segments) != 2:
        return f"expected owner/name after the host, found {len(segments)} path segment(s)"
    owner, name = segments
    if wildcard and name == "*":
        segments = [owner]
    elif "*" in repo.path:
        if wildcard:
            return "`*` stands only for the whole name, as host/owner/*"
        return "no wildcard here"
    for segment in segments:
        if segment in (".", ".."):
            return f"{segment!r} is no owner or name"
        if not _SEGMENT.match(segment):
            return (
                f"{segment!r}: owner and name take letters, digits, `.`, `_` and `-` only "
                "(1 to 255)"
            )
        if segment.lower().endswith((".git", ".atom")):
            return f"{segment!r}: owner and name do not end in `.git` or `.atom`"
    return None
