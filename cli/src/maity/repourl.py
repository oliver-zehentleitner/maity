"""One reading of a repository URL or a Git remote for the CLI and the runner.

Three forms name a repository, and `parse` reads each of them the same way everywhere:

- a URL, `scheme://[user@]host[:port]/path` (https, ssh, or any other scheme);
- git's scp form, `[user@]host:path`, where a `:` comes before any `/`;
- a bare `host[:port]/path`, the form the runner's configuration and the dashboard write.

What comes out is a `Repo`: the host with ASCII letters lowercased, the port or None, and the
path without a leading or trailing `/` and without one trailing `.git`. The user is dropped, the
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
from dataclasses import dataclass

_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_PORT = re.compile(r"^[0-9]{1,5}$")
# A config entry's host, as the runner's REPOSITORY pattern has always taken it (after
# lowercasing): letters, digits, `.` and `-`.
_HOST = re.compile(r"^[a-z0-9.-]+$")
# One segment of `owner/name`, the hub's own (hub/src/maity_hub/forge.py `SEGMENT`, §6.1).
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,255}$")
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
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].rstrip("/")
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


def _hostport(authority: str) -> tuple[str, int | None] | None:
    """`host[:port]` (an IPv6 host in brackets) of a URL's authority without the user."""
    if authority.startswith("["):
        end = authority.find("]")
        if end == -1:
            return None
        host, rest = authority[: end + 1], authority[end + 1 :]
        if rest and not rest.startswith(":"):
            return None
        port = _port(rest[1:])
    else:
        host, _, text = authority.partition(":")
        port = _port(text)
    if not host:
        return None
    return _lower(host), port


def parse(value: str, bare: bool = True) -> Repo | None:
    """The repository `value` names, or None when it names no host: a local path, a drive
    path on Windows, a URL without a host or with a port that is not 1 to 65535. With
    `bare=False` a `host/path` without a scheme is a local path too, as git reads a remote."""
    value = value.strip()
    if not value:
        return None
    scheme = value.find("://")
    if scheme != -1:
        rest = value[scheme + 3 :]
        authority, _, path = rest.partition("/")
        try:
            found = _hostport(authority.rpartition("@")[2])
        except _BadPort:
            return None
        if found is None:
            return None
        return Repo(found[0], found[1], _strip(path))
    if os.name == "nt" and _DRIVE.match(value):
        return None
    colon, slash = value.find(":"), value.find("/")
    if colon != -1 and (slash == -1 or colon < slash):
        host = value[:colon].rpartition("@")[2]
        path = value[colon + 1 :]
        if not host:
            return None
        digits, _, after = path.partition("/")
        if _PORT.match(digits) and len(_strip(after).split("/")) >= 2:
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
