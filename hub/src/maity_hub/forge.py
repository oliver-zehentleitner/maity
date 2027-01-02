"""The forge the probe reads (docs/api.md §11): which host, whether a token is held, the reads.

A repository URL may name any DNS host (§6.1, `stored_repository_url`). The hub
stores that URL and links it. Only the exact host `github.com` is read, and the
read goes to `api.github.com`, never to the host of `repository.url`.

The token comes from the operator's environment only (`Settings`) and lives in
one `Forge` object, which the app hands to whoever reads: the probe route, the
worker, readiness. It is not a process global and never in a `repr`. Nothing a
project member sets can change where it is sent. Requests go to the fixed API
host of the forge kind, and no redirect is followed, so the token never
leaves for a host the operator did not choose.

The operator's token reads only public repositories (§11.4): it may see the
operator's own private ones, which no project should see through the probe, so
every read with it first asks the forge whether the repository is public.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import itertools
import json
import math
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from maity_hub import clock, shared_budget

# Hosts the probe reads, and the GitHub-shaped forge links of §6.13. A repository
# URL's kind is `kind_of`; only `github.com` is read, and not from this map.
HOSTS = {"github.com": "github"}  # host -> forge kind the probe reads
API_HOST = "api.github.com"
GITHUB_JSON = "application/vnd.github+json"
GITHUB_RAW = "application/vnd.github.raw"  # a file's bytes (`Forge.file_at`)
TIMEOUT = 10.0
# The bounds on a request to the forge, as `outbound` keeps them for the hooks: from the
# connection to the body's last byte it ends at READ_SECONDS however slowly the bytes come
# (`bounded`), and a JSON answer past ANSWER_CAP is refused unread. One page of 100 check
# runs, each with the forge's longest summary, stays under it.
READ_SECONDS = 10.0  # §11.1: "10 seconds per read, connect to last byte"
ANSWER_CAP = 16 * 1024 * 1024
CHUNK = 64 * 1024

# docs/api.md §6.1. The stored URL is at most 2048 characters. A request may also
# carry one trailing slash and a lower-case `.git`, which the check removes.
# An empty or longer value fails here as `not_a_repository_url`; the request
# body cap is the outer bound, not a field length.
STORED_URL_MAX = 2048
# A DNS name (`dns_name`), here and for a person's website and network hosts (person_links,
# §16.9): the pattern as text, which person_links' name forms embed, and compiled.
_HOST_MAX = 253
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS_NAME = rf"{_LABEL}(?:\.{_LABEL})+"
_DNS_HOST = re.compile(DNS_NAME)
# One segment of a repository's path (§6.1): letters, digits, `.`, `_` and `-` (`valid_segment`).
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,255}")


class RepositoryURLError(Exception):
    """`url` is not a repository URL of the shape in docs/api.md §6.1. `hint` says what to
    send instead, for the two refusals a person most often meets: `ssh_address` (the clone
    address over SSH, send the https one) and `page_address` (a page under a repository, send
    the repository's own address); None for any other."""

    def __init__(self, hint: str | None = None) -> None:
        super().__init__(HINTS.get(hint or "", "not a repository URL"))
        self.hint = hint


# The error's `message` for each hint (§6.1); `details.hint` names the key.
HINTS = {
    "ssh_address": "this is an SSH address; send the repository's https address",
    "page_address": "this is a page under a repository; send the repository's own address",
}
# The longest value read at all: the stored maximum plus the `.git/` steps 2 and 3 drop. A
# longer one could never be stored, so it is refused before any pattern runs.
INPUT_URL_MAX = STORED_URL_MAX + len(".git/")
# `ssh://…`, `git+ssh://…` and `ssh+git://…`, the scheme in any case.
_SSH_SCHEMES = ("ssh://", "git+ssh://", "ssh+git://")
# Hosts whose repository is always exactly `owner/name` (§6.1): a longer path is a page.
TWO_SEGMENTS = frozenset({"github.com", "bitbucket.org"})
# The kinds a host may be given, by the project's setting or the operator's read list.
SET_KINDS = ("gitlab", "gitea", "bitbucket")
# `details.reason` of a host that is GitLab by its name or the project's setting, but that the
# operator's read list does not name with kind `gitlab` (§17.4.1).
HOST_NOT_LISTED = "host_not_listed"


def dns_host(host: str) -> bool:
    """A host as §6.1 takes it, already in lower case: a DNS name of two labels or more,
    not `localhost` or under it, not an address literal."""
    return dns_name(host) and host != "localhost" and not host.endswith(".localhost")


def dns_name(host: str) -> bool:
    """A DNS name: at least two labels, ASCII, the last label not all digits (so no IPv4
    literal). Also the host check of a person's links (person_links, §16.9)."""
    return (
        len(host) <= _HOST_MAX
        and _DNS_HOST.fullmatch(host) is not None
        and not host.rsplit(".", 1)[1].isdigit()
    )


def valid_segment(segment: str) -> bool:
    """One segment of a repository's path (§6.1): `_SEGMENT`'s shape, never `.` or `..`, and
    not ending in `.git` or `.atom` in any case. `stored_repository_url` checks each segment
    of a URL with it, `valid_repository` each of `owner/name`."""
    return (
        _SEGMENT.fullmatch(segment) is not None
        and segment not in (".", "..")
        and not segment.lower().endswith((".git", ".atom"))
    )


def _scp_part(part: str) -> bool:
    """A user or host in `user@host:path`: not empty, no whitespace, `/`, `@` or `:`."""
    return bool(part) and not any(char.isspace() or char in "/@:" for char in part)


def _ssh_address(url: str) -> bool:
    """What a clone over SSH is given: `ssh://…` (also `git+ssh://`, `ssh+git://`) or
    `user@host:path`. Plain string tests, linear in the length."""
    if "\n" in url:
        return False
    if url.lower().startswith(_SSH_SCHEMES):
        return True
    user, at, rest = url.partition("@")
    host, colon, _ = rest.partition(":")
    return bool(at) and bool(colon) and _scp_part(user) and _scp_part(host)


def stored_repository_url(url: str) -> str:
    """The repository URL as stored (§6.1), or `RepositoryURLError`.

    Five steps, in order: lower-case the scheme and the host, drop one trailing
    slash, drop a lower-case `.git` from the last segment, check what remains,
    and store `https://` plus the lower-case host plus that path. The path's own
    case is kept. Nothing here looks up a name or connects to the host.
    """
    if not isinstance(url, str) or len(url) > INPUT_URL_MAX:
        raise RepositoryURLError()
    if _ssh_address(url):
        raise RepositoryURLError("ssh_address")
    if (
        not url
        or "%" in url
        or any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url)
    ):
        raise RepositoryURLError()
    scheme, separator, rest = url.partition("://")
    if separator != "://" or scheme.lower() != "https" or not rest:
        raise RepositoryURLError()
    if "?" in rest or "#" in rest:
        raise RepositoryURLError()
    host_raw, slash, path = rest.partition("/")
    if not slash or "@" in host_raw or ":" in host_raw or "[" in host_raw or "]" in host_raw:
        raise RepositoryURLError()
    # Before case-folding. `str.lower` maps U+212A (KELVIN SIGN) to ASCII "k",
    # which would store a different host. A Unicode host is refused; an IDN is
    # accepted only already written in its `xn--` form (§6.1).
    if not host_raw.isascii():
        raise RepositoryURLError()
    host = host_raw.lower()
    if not dns_host(host):
        raise RepositoryURLError()
    # One trailing slash only: a second slash is an empty segment and fails below.
    if path.endswith("/") and not path.endswith("//"):
        path = path[:-1]
    if not path:
        raise RepositoryURLError()
    segments = path.split("/")
    if any(segment == "" for segment in segments):
        raise RepositoryURLError()
    if segments[-1].endswith(".git"):
        segments[-1] = segments[-1][:-4]
        if not segments[-1]:
            raise RepositoryURLError()
    if not all(valid_segment(segment) for segment in segments):
        raise RepositoryURLError()
    if "-" in segments:
        # GitLab puts every page of a project under `/-/` (`…/proj/-/tree/main`); no forge
        # names a group or repository `-`, so the address is a page, not the project.
        raise RepositoryURLError("page_address")
    if host in TWO_SEGMENTS:
        # The repository is always `owner/name`; a longer path is one of its pages
        # (`…/tree/main`, `…/src/main`, `…/pull-requests/3`).
        if len(segments) > 2:
            raise RepositoryURLError("page_address")
        if len(segments) != 2:
            raise RepositoryURLError()
    elif not 2 <= len(segments) <= 22:
        raise RepositoryURLError()
    stored = "https://" + host + "/" + "/".join(segments)
    if len(stored) > STORED_URL_MAX:
        raise RepositoryURLError()
    return stored


def _kind(host: str) -> str:
    """`forge` from a lower-case host (§6.1). No lookup and no connection."""
    if host == "github.com":
        return "github"
    if host == "codeberg.org":
        return "gitea"
    label = host.split(".", 1)[0]
    if label == "gitlab":
        return "gitlab"
    if label == "bitbucket":
        return "bitbucket"
    if label in ("gitea", "forgejo"):
        return "gitea"
    return "other"


def kind_of(url: str | None) -> str | None:
    """The forge kind of a repository URL, from its host alone (§6.1).

    `github` only for the exact host `github.com`. A leftmost label of `gitlab`,
    `bitbucket`, `gitea` or `forgejo`, and the host `codeberg.org`, name that kind
    (`gitea` for Codeberg, Gitea and Forgejo). Every other host is `other`. None
    when `url` names no host. A label `github` does not select `github`.
    """
    if not url:
        return None
    host = url.split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
    if not host or ":" in host:
        return None
    return _kind(host.lower())


def _host(url: str) -> str:
    """The lower-case host of a stored repository URL (§6.1), "" when it names none."""
    host = url.split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
    return "" if ":" in host else host.lower()


def listed_kind(url: str | None, hosts: Iterable[tuple[str, str]]) -> str | None:
    """The kind the operator's read list `MAITY_FORGE_HOSTS` gives the URL's host (§16.14),
    None when the list does not name it. Only the operator's list: a project's own setting
    never makes the hub read a host (§6.1)."""
    if not url:
        return None
    host = _host(url)
    return next((kind for listed, kind in hosts if listed == host), None) if host else None


def gitlab_project(url: str | None, hosts: Iterable[tuple[str, str]]) -> bool:
    """Whether the project of this repository URL is read as GitLab (§17.4.1): its host is on
    the operator's read list with kind `gitlab`. No lookup and no connection."""
    return listed_kind(url, hosts) == "gitlab"


def gate_reason(url: str | None, hosts: Iterable[tuple[str, str]], setting: Any) -> str | None:
    """Why the hub does not read the repository at `url` at all, before any grant is asked
    (§17.4.1, "Which projects are read as GitLab"): None for github.com, for a GitLab project
    and for no URL; `host_not_listed` for a host that is `gitlab` only by its name or by the
    project's `settings.repository_forge` (§6.1); `forge_not_github` for every other host,
    `gitea`, `bitbucket` and `other`, and for a host the list gives another kind."""
    hosts = tuple(hosts)
    if url is None or kind_of(url) == "github" or gitlab_project(url, hosts):
        return None
    if listed_kind(url, hosts) is None and link_kind(url, setting) == "gitlab":
        return HOST_NOT_LISTED
    return "forge_not_github"


def github_only_reason(url: str | None, hosts: Iterable[tuple[str, str]], setting: Any) -> str:
    """The reason a read that stays GitHub's (the contract text, the import, the Keep the Why
    reads) gives a project off github.com (§17.4.1, "What stays GitHub's"):
    `host_not_listed` for a GitLab host the operator does not list, else `forge_not_github`,
    a GitLab project included."""
    if gate_reason(url, hosts, setting) == HOST_NOT_LISTED:
        return HOST_NOT_LISTED
    return "forge_not_github"


def link_kind(url: str | None, setting: Any) -> str | None:
    """`repository.forge` (§6.1): the project's `settings.repository_forge` when it names the
    URL's own host, else `kind_of`. `github.com` is never remapped. Only the dashboard's links
    follow this; every read still asks `kind_of`, so the setting never aims a request."""
    kind = kind_of(url)
    if kind is None or kind == "github" or not isinstance(setting, dict):
        return kind
    host = url.split("://", 1)[-1].split("/", 1)[0].lower() if url else ""
    if setting.get("host") == host and setting.get("kind") in SET_KINDS:
        return str(setting["kind"])
    return kind


class ForgeUnavailableError(Exception):
    """The forge did not answer a read (network, timeout, 5xx, rate limit, bad token,
    a repository the token cannot see, an answer of an unexpected shape)."""

    def __init__(
        self,
        message: str,
        status: int | None = None,
        rate_limited: bool = False,
        retry_at: datetime | None = None,
        unanswered: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status  # the forge's HTTP status, when it answered with one
        self.rate_limited = rate_limited  # a 403/429 that says "later", not "never"
        self.retry_at = retry_at  # when the source's budget is there again (§11.4)
        # Set by a transport only: no answer came at all (no connection, a timeout, an answer
        # cut short), the forge itself and not one grant or read. The probe's rounds read a
        # provider as down only on this or a 5xx.
        self.unanswered = unanswered
        # Set by `Forge._call_granted`: the owner's grant was refused by the forge (401, or a
        # 403 that is not a rate limit).
        self.grant_refused = False


class NotCoveredError(ForgeUnavailableError):
    """No source the hub holds may read the repository (§11.4): `reason` is
    `private_without_grant` (the forge reports it private), `no_grant` (the token
    cannot see it at all) or `repository_moved` (the forge redirects the read). A
    read that is refused, not a forge that failed."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"no source covers the repository ({reason})")
        self.reason = reason


def unread_reason(reader: Forge, url: str | None, *, github_only: bool = False) -> str:
    """Why `reader` does not read the repository at `url` (§11.4 `details.reason`). On
    github.com the grant's own refusal or `no_grant`. Off it the refusal the project's choice
    gave (`ForgeAccess`, §17.4.1): `host_not_listed` for a GitLab host the operator does not
    list, for a GitLab project its grant's refusal (`no_grant`), else `forge_not_github`.
    A read that stays GitHub's (`github_only`) answers a GitLab project `forge_not_github`."""
    if url is not None and kind_of(url) != "github":
        if reader.refused == HOST_NOT_LISTED:
            return HOST_NOT_LISTED
        if github_only:
            return "forge_not_github"
        return reader.refused or "forge_not_github"
    return reader.refused or "no_grant"


class InvalidRepositoryError(ForgeUnavailableError):
    """The project's stored repository URL names no valid repository (§6.1): a fault of
    that one project, not of the forge, so a round of the probe goes on with the others."""


def valid_repository(repository: str) -> bool:
    """Whether `repository` is an `owner/name` of two segments, each a `valid_segment`
    (§6.1). Checked when a URL is stored and again before a stored one names the repository
    in a request (`repository_checked`)."""
    segments = repository.split("/")
    return len(segments) == 2 and all(valid_segment(s) for s in segments)


def repository_checked(path: str, query: dict[str, Any] | None = None) -> None:
    """Refuses a request whose `/repos/{owner}/{name}`, or a GraphQL read's `owner` and
    `name` variables, name no valid repository (§6.1): a URL stored before the check names
    nothing else, and the forge is not asked."""
    if query is not None:
        # Every GraphQL read of the hub names its repository in these two variables; one
        # that names it another way is refused too, so it never skips the check.
        variables = query.get("variables") or {}
        owner, name = variables.get("owner"), variables.get("name")
        named = f"{owner}/{name}" if isinstance(owner, str) and isinstance(name, str) else ""
    elif path.startswith("/repos/"):
        owner, _, rest = path.removeprefix("/repos/").partition("/")
        named = f"{owner}/{rest.split('/', 1)[0]}"
    else:
        return
    if not valid_repository(named):
        raise InvalidRepositoryError("the project's repository URL names no valid repository")


def repository_of(url: str, hosts: Iterable[tuple[str, str]] = ()) -> str:
    """`owner/name` of a repository URL on github.com; with the operator's read list
    `hosts`, the full path of a GitLab project's repository (§17.4.1, 2 to 22 segments as
    §6.1 stores it). Any other host has no name the hub reads by: whatever reaches here with
    one is refused as not covered, so no read and no token go out for it by a path that missed
    its own check (§11). A stored URL with fewer segments gives them empty (`acme/`): no
    valid repository, which a request refuses (`repository_checked`) instead of the caller
    failing here."""
    if gitlab_project(url, hosts):
        return url.split("://", 1)[-1].partition("/")[2].strip("/")
    if kind_of(url) != "github":
        raise NotCoveredError("forge_not_github")
    path = url.split("://", 1)[-1].partition("/")[2]
    owner, _, rest = path.strip("/").partition("/")
    name = rest.split("/", 1)[0]
    return f"{owner}/{name.removesuffix('.git')}"


class _Deadline:
    """The sockets one `bounded` read has opened, and whether its time is up. Holding a
    socket and the deadline take one lock, so a socket comes either before the deadline,
    which then shuts it, or after it, and is shut as it is held."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.socks: list[Any] = []
        self.expired = False
        self.ends = time.monotonic() + READ_SECONDS

    def left(self) -> float:
        return self.ends - time.monotonic()

    def hold(self, sock: Any) -> None:
        with self.lock:
            self.socks.append(sock)
            if self.expired:
                _shut(sock)

    def expire(self) -> None:
        with self.lock:
            self.expired = True
            socks = list(self.socks)
        for sock in socks:
            _shut(sock)


def _shut(sock: Any) -> None:
    """Shuts the connection under `sock` for both directions. The plain socket's shutdown
    also for a TLS socket: its own drops the TLS object a read in the other thread is
    using, which then fails with an AttributeError instead of an OSError."""
    with suppress(OSError):
        socket.socket.shutdown(sock, socket.SHUT_RDWR)


_held = threading.local()  # the `_Deadline` of the current thread's `bounded` read


def _connect(address: tuple[str, int], timeout: Any = None, source: Any = None) -> Any:
    """`socket.create_connection` within the running `bounded` read's time: each address
    gets at most the time left, so the attempts together end at the deadline. The name's
    resolution (`getaddrinfo`) comes before any socket and is not bounded by it."""
    deadline = getattr(_held, "deadline", None)
    host, port = address
    error: OSError | None = None
    for family, kind, proto, _, peer in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        wait = timeout if isinstance(timeout, (int, float)) else None
        if deadline is not None:
            left = deadline.left()
            if left <= 0:
                raise TimeoutError("timed out")
            wait = left if wait is None else min(wait, left)
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(wait)
            if source:
                sock.bind(source)
            sock.connect(peer)
        except OSError as failed:
            sock.close()
            error = failed
            continue
        sock.settimeout(timeout if isinstance(timeout, (int, float)) else None)
        return _hold(sock)
    raise error or OSError(f"no address for {host}")


def _hold(sock: Any) -> Any:
    """Gives `sock` to the running `bounded` read, so its deadline can shut it."""
    deadline = getattr(_held, "deadline", None)
    if deadline is not None:
        deadline.hold(sock)
    return sock


class _Registering:
    """A connection that tells the running `bounded` read its socket as soon as the TCP
    connection stands, so the deadline can end a read blocked anywhere: in the TLS
    handshake, the headers or the body."""

    sock: Any
    _create_connection: Any

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _RegisteringHTTPS(_Registering, http.client.HTTPSConnection):
    """`HTTPSConnection.connect` with the handshake after the TLS socket is held: wrapping
    takes the descriptor from the TCP socket, which a shutdown then no longer reaches.
    """

    _context: Any
    _tunnel_host: Any

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(
            self.sock,
            server_hostname=self._tunnel_host or self.host,
            do_handshake_on_connect=False,
        )
        _hold(self.sock)
        self.sock.do_handshake()


class _BoundedHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req: Any) -> Any:
        return self.do_open(_RegisteringHTTPS, req, context=self._context)  # type: ignore[attr-defined]


@contextmanager
def bounded() -> Iterator[None]:
    """One request to the forge, from the connection to the last byte of the body, within
    READ_SECONDS. A timer shuts the sockets the request opened (`_Registering`) at the
    deadline, which ends a recv however slowly the bytes come: a per-recv timeout cannot,
    since a forge sending a byte before each one runs out never trips it. What the shut
    socket raises, or a body it cut short, is `ForgeUnavailableError` (timeout)."""
    deadline = _Deadline()
    timer = threading.Timer(READ_SECONDS, deadline.expire)
    timer.daemon = True
    _held.deadline = deadline
    timer.start()
    try:
        yield
    except (OSError, ValueError, http.client.HTTPException, ForgeUnavailableError):
        if (
            deadline.expired or deadline.left() <= 0
        ):  # whatever the read made of it, it was the deadline
            raise ForgeUnavailableError(
                "the forge did not answer: timeout", unanswered=True
            ) from None
        raise
    finally:
        timer.cancel()
        _held.deadline = None
    if deadline.expired:  # the body ended where the timer cut it
        raise ForgeUnavailableError("the forge did not answer: timeout", unanswered=True)


def read_bounded(response: Any, limit: int) -> bytes:
    """At most `limit` bytes of the answer's body, one recv at a time (`read1`), so a body
    past `limit` is never taken in whole; the time is `bounded`'s."""
    read = getattr(response, "read1", None) or response.read
    out = bytearray()
    while len(out) < limit:
        chunk = read(min(CHUNK, limit - len(out)))
        if not chunk:
            # A read with a byte count returns nothing at the end of the stream, also
            # before the declared length: that is no answer, not a short one.
            if getattr(response, "length", None):
                raise ForgeUnavailableError(
                    "the forge did not answer: IncompleteRead", unanswered=True
                )
            break
        out += chunk
    return bytes(out)


def json_answer(response: Any) -> Any:
    """The answer's body as JSON, refused when it is over ANSWER_CAP: at once when its
    declared length says so, else at the first byte past it (`read_bounded`)."""
    declared = getattr(response, "length", None)
    if isinstance(declared, int) and declared > ANSWER_CAP:
        raise ForgeUnavailableError("the forge's answer is over the size the hub reads")
    body = read_bounded(response, ANSWER_CAP + 1)
    if len(body) > ANSWER_CAP:
        raise ForgeUnavailableError("the forge's answer is over the size the hub reads")
    return json.loads(body)


class _SameHostOnly(urllib.request.HTTPRedirectHandler):
    """Follows no redirect (§11.4). Within https://api.github.com it is a renamed or
    moved repository: reads stop until a project admin sets the new URL, which the
    namespace owner then confirms again. Anywhere else it is refused like any failure:
    the Authorization header would go with it."""

    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        target = urllib.parse.urlsplit(newurl)
        try:
            port = target.port
        except ValueError:
            port = -1
        if target.scheme != "https" or target.hostname != API_HOST or port not in (None, 443):
            raise ForgeUnavailableError(f"the forge redirected elsewhere ({code})")
        raise NotCoveredError("repository_moved")


_opener = urllib.request.build_opener(_SameHostOnly, _BoundedHTTPS)


def _quote(ref: str) -> str:
    return urllib.parse.quote(ref, safe="")


# --- the rate limit budget per source (§11.4) ------------------------------------------------
#
# Every answer of the forge says how much of the source's hourly budget is left
# (X-RateLimit-Remaining of X-RateLimit-Limit) and when it is whole again
# (X-RateLimit-Reset). A spent budget (403/429 with Remaining 0 or a Retry-After)
# or one under LOW of its limit stops every read with that source until the reset:
# a read then fails at once, with that time as `retry_at`, and nothing goes out.
# One budget per token, by its digest (never the token), and one for reads without.
# On PostgreSQL every replica reads and merges the same budget (`shared_budget`); what it
# has in flight stays its own.

LOW = 0.05  # below this share of the limit left, the rest is kept for the reset
WAIT_UNKNOWN = 60  # seconds to hold off when a spent budget names no reset


@dataclass
class _Budget:
    limit: int | None = None
    # as the forge last said, never raised within a window; none without one (a count no
    # window bounds holds once, as `until`, and then says nothing)
    remaining: int | None = None
    reset: float | None = None  # epoch seconds the forge names for the window's end
    in_flight: int = 0  # reads sent and not answered yet, each counted against `remaining`
    until: float = 0.0  # epoch seconds before which this source is not read
    # a poisoned shared until seen while its row could not be rewritten: the one hold of
    # WAIT_UNKNOWN it became, here, so that no read of the row makes it a new one
    healed: float | None = None


_budgets: dict[str, _Budget] = {}
_budgets_lock = threading.Lock()
# Past this many sources, a read drops those that say nothing any more. Installation
# tokens are minted anew every hour, so their digests would otherwise pile up.
BUDGETS_KEPT = 256


def _says_nothing(budget: _Budget, now: float) -> bool:
    """A budget that a new `_Budget()` would answer exactly as: nothing in flight, no
    hold, and no `remaining` that still counts (none, none in a window, or its window
    over: `_take` drops each); nor while it remembers the hold a poisoned shared row
    became (`healed`)."""
    return (
        budget.in_flight == 0
        and budget.healed is None
        and budget.until <= now
        and (budget.remaining is None or budget.reset is None or budget.reset <= now)
    )


def source_of(token: str | None) -> str:
    """The budget source of a credential (§11.4): its digest inside the text `token:`, never
    the token; "" for reads without one. Every read with the same token counts against one
    budget, whichever module sends it: the probe's, the App's owner check with an
    installation token, an owner token's check before it is stored. It hashes a text that
    starts `token:`, `app_source_of` one that starts `app:`: no credential, whatever it
    holds, is the source of an App."""
    return hashlib.sha256(b"token:" + token.encode()).hexdigest() if token is not None else ""


HOLD_MAX = 86400.0  # no answer of the forge holds a source longer than a day
COUNT_MAX = 2**31 - 1  # a limit or a count of reads left: the largest a 32-bit INTEGER holds


def app_source_of(app_id: str) -> str:
    """The budget source of a GitHub App's own calls with its JWT (§11.4): the digest of the
    App's id inside the text `app:`. A token's source (`source_of`) hashes a text that starts
    `token:`, so the two never meet, whatever either input holds. Still 64 hex characters,
    as `forge_budget.source` holds."""
    return hashlib.sha256(b"app:" + app_id.encode()).hexdigest()


def oauth_source_of(client_id: str) -> str:
    """The budget source of an OAuth client's code exchanges on `github.com`: the digest of
    the client's id inside the text `oauth:`, apart from every token's and App's source. The
    exchange carries no rate limit headers of the API's, so only a refusal that names a wait
    (a 403 or 429 with `Retry-After`) holds it; nothing a read of the API spends touches it."""
    return hashlib.sha256(b"oauth:" + client_id.encode()).hexdigest()


def _number(headers: Any, name: str, high: float = COUNT_MAX) -> float | None:
    """A rate limit header as a finite number from 0 to `high`, else None: the forge's
    answer is no authority over what the hub stores, so a value that is not a number, not
    finite (`inf`, `nan`), negative or beyond `high` is treated as if the header were
    not there, and a hold then falls back to `WAIT_UNKNOWN`."""
    try:
        value = headers.get(name) if headers is not None else None
        number = float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
    if number is None or not math.isfinite(number) or not 0 <= number <= high:
        return None
    return number


def _poisoned(value: float | None, now: float) -> bool:
    """A stored time no answer of the forge could have made: not a number, or beyond
    `HOLD_MAX` from now (infinity included)."""
    return value is not None and (value != value or value > now + HOLD_MAX)


def _sane_until(value: float, now: float) -> float:
    """A stored hold as the hub may keep it. A nan, or one not after 0, is no hold. One beyond
    `HOLD_MAX` (infinity included) is a hold of `WAIT_UNKNOWN` from now, once: what is kept is
    then a time like any other, and lapses (`_shared` rewrites the shared row to it, so
    no read renews it). `max` with a nan would keep the nan, and a hold of 1e18 would never
    lapse."""
    if value != value or value <= 0:
        return 0.0
    return now + WAIT_UNKNOWN if value > now + HOLD_MAX else value


def _sane_reset(value: float | None, now: float) -> float | None:
    """A stored window end as the hub may keep it: None when it is poisoned or negative, so a
    window that never ends cannot make every later answer an "older window" to be ignored.
    A reset in the past is a window that is over, and stays."""
    return None if value is None or _poisoned(value, now) or value < 0 else value


def _shared(source: str, now: float) -> Any | None:
    """The shared row of `source`, as the hub may keep it. A poisoned `until` or `reset` (what
    an older version or a replica stored) is rewritten in the row to what `_sane_until` and
    `_sane_reset` make of it, and read so: a hold of `WAIT_UNKNOWN` from now, stored once,
    which every process then reads as the same time and lets lapse, and no window."""
    shared = shared_budget.read(source)
    if shared is None:
        return None
    until_bad = _poisoned(shared.until, now)
    reset_gone = _poisoned(shared.reset, now)
    if not until_bad and not reset_gone:
        with _budgets_lock:
            known = _budgets.get(source)
            if known is not None:
                known.healed = None  # the row is a time again
        return shared
    until = _sane_until(shared.until, now)
    if until_bad:
        # The one hold it becomes is kept here first: if the row cannot be rewritten (the
        # database does not answer), the next read of the same poisoned row finds it and
        # reads the same time, which lapses, instead of a new WAIT_UNKNOWN from now.
        with _budgets_lock:
            known = _budgets.setdefault(source, _Budget())
            if known.healed is None:
                known.healed = until
            until = known.healed
    if shared_budget.repair(source, now + HOLD_MAX, until):
        with _budgets_lock:
            known = _budgets.get(source)
            if known is not None:
                known.healed = None
    return SimpleNamespace(
        until=until,
        limit=shared.limit,
        remaining=None if reset_gone else shared.remaining,
        reset=None if reset_gone else shared.reset,
    )


def _moment_of(epoch: float, now: float) -> datetime:
    """`epoch` as a time; a value no datetime holds (or not finite) is `now + WAIT_UNKNOWN`,
    so no stored value can make a read fail later."""
    try:
        return datetime.fromtimestamp(epoch, UTC)
    except (OverflowError, OSError, ValueError):
        return datetime.fromtimestamp(now + WAIT_UNKNOWN, UTC)


def _hold_until(budget: _Budget, now: float) -> float:
    """Until when a budget at its floor is kept: its window's end, else a while."""
    return budget.reset if budget.reset is not None and budget.reset > now else now + WAIT_UNKNOWN


def _merge(budget: _Budget, shared: Any, now: float | None = None) -> None:
    """What the other replicas learned, by the rules of `_note`; their `until` and `reset` are
    read as `_sane_until` and `_sane_reset` say. Call with the lock held."""
    now = time.time() if now is None else now
    budget.until = max(_sane_until(budget.until, now), _sane_until(shared.until, now))
    shared_reset = _sane_reset(shared.reset, now)
    # a shared count without a window (none was stored, or it was no window) says nothing
    shared_remaining = None if shared_reset is None else shared.remaining
    if shared_reset is not None and budget.reset is not None and shared_reset < budget.reset:
        return
    if shared.limit is not None:
        budget.limit = shared.limit
    newer = shared_reset is not None and (budget.reset is None or shared_reset > budget.reset)
    if newer:
        budget.reset = shared_reset
        budget.remaining = shared_remaining  # a new window: what the old one left says nothing
    elif shared_remaining is not None:
        budget.remaining = (
            shared_remaining
            if budget.remaining is None
            else min(budget.remaining, shared_remaining)
        )


def _take(source: str) -> datetime | None:
    """Count one read against the source before it is sent, atomically with the check:
    readers in parallel may not spend together what the last answer said was left.
    Returns when the source may be read again, or None with the read counted."""
    now = time.time()
    shared = _shared(source, now)  # outside the lock: it waits for a database
    with _budgets_lock:
        if len(_budgets) > BUDGETS_KEPT:
            for idle in [s for s, b in _budgets.items() if s != source and _says_nothing(b, now)]:
                del _budgets[idle]
        budget = _budgets.setdefault(source, _Budget())
        budget.until = _sane_until(budget.until, now)
        budget.reset = _sane_reset(budget.reset, now)
        if shared is not None:
            _merge(budget, shared, now)
        if budget.reset is None or budget.reset <= now:
            # The window is over, or there is none (none was named, or a poisoned one was
            # dropped, as `_shared` and `_merge` drop it with its count): what was left says
            # nothing. A spent count without a window held once, and that hold is `until`;
            # counted again here, it would renew it on every read, and no read would be
            # sent to learn anything new.
            budget.remaining, budget.reset = None, None
        if budget.until <= now and budget.remaining is not None and budget.limit:
            left = budget.remaining - budget.in_flight
            if left - 1 < budget.limit * LOW:
                budget.until = _hold_until(budget, now)
        if budget.until > now:
            return _moment_of(budget.until, now)
        budget.in_flight += 1
        return None


def _note(source: str, headers: Any, spent: bool) -> None:
    """`_note_here`, then the same for every other replica."""
    budget = _note_here(source, headers, spent)
    shared_budget.write(source, budget.limit, budget.remaining, budget.reset, budget.until)


def _note_here(source: str, headers: Any, spent: bool) -> _Budget:
    """What an answer's headers say about the source's budget; the read it answers is
    no longer in flight. Answers arrive in any order: within one window (one reset)
    the lowest `remaining` counts; a later reset is a new window and replaces it; an
    answer from an earlier window changes nothing of the newer one, except that a
    Retry-After it carries still holds the source that long. Returns a copy of the budget."""
    limit, remaining = (
        _number(headers, "X-RateLimit-Limit"),
        _number(headers, "X-RateLimit-Remaining"),
    )
    now = time.time()
    # A reset is an epoch second within a day of now (an old one is a stale answer, kept as
    # an older window); a Retry-After is seconds up to a day. Anything else counts as absent.
    reset = _number(headers, "X-RateLimit-Reset", now + HOLD_MAX)
    after = _number(headers, "Retry-After", HOLD_MAX)
    if after is not None and after <= 0:
        after = None  # "now" says nothing to wait for: the hold is the usual interval
    with _budgets_lock:
        budget = _budgets.setdefault(source, _Budget())
        budget.until = _sane_until(budget.until, now)
        if budget.reset is not None and _sane_reset(budget.reset, now) is None:
            budget.remaining, budget.reset = None, None  # its count goes with the window
        budget.in_flight = max(0, budget.in_flight - 1)
        if spent and after is not None:
            budget.until = max(budget.until, now + after)
        older = reset is not None and budget.reset is not None and reset < budget.reset
        if older:
            return replace(budget)
        new_window = reset is not None and (budget.reset is None or reset > budget.reset)
        if limit is not None:
            budget.limit = int(limit)
        if new_window:
            # a new window: what the old one left says nothing, whether or not this
            # answer names a count of its own (as `_merge` and the shared row take it)
            budget.reset, budget.remaining = reset, None
        if remaining is not None:
            budget.remaining = (
                int(remaining)
                if new_window or budget.remaining is None
                else min(budget.remaining, int(remaining))
            )
        low = (
            budget.remaining is not None and budget.limit and budget.remaining < budget.limit * LOW
        )
        if (spent and after is None) or low:
            budget.until = max(budget.until, _hold_until(budget, now))
        if budget.reset is None:
            # No window bounds the count: its hold, if it is low, is the one WAIT_UNKNOWN
            # just set, and nothing of it is kept (nor shared) to hold again after that.
            budget.remaining = None
        return replace(budget)


def _settled(source: str) -> None:
    """A read that got no answer with headers (no connection, a timeout): no longer in
    flight, and nothing learned about the budget."""
    with _budgets_lock:
        budget = _budgets.get(source)
        if budget is not None:
            budget.in_flight = max(0, budget.in_flight - 1)


def retry_at(token: str | None) -> datetime | None:
    """When the source of `token` may be read again; None while it may now."""
    return source_retry_at(source_of(token))


def source_retry_at(source: str) -> datetime | None:
    """When `source` may be read again; None while it may now."""
    now = time.time()
    shared = _shared(source, now)
    with _budgets_lock:
        budget = _budgets.get(source)
        until = max(
            _sane_until(budget.until, now) if budget is not None else 0.0,
            _sane_until(shared.until, now) if shared is not None else 0.0,
        )
    return _moment_of(until, now) if until > now else None


def budget_take(source: str) -> datetime | None:
    """For a forge read sent by another transport (gitlab.py): count one read against
    `source` before it is sent, as `request` does; when the source may be read again, or None
    with the read counted."""
    return _take(source)


def budget_note(
    source: str,
    *,
    limit: str | None,
    remaining: str | None,
    reset: str | None,
    retry_after: str | None,
    spent: bool,
) -> None:
    """What an answer of another forge said about `source`'s budget, in the header values
    GitHub names `X-RateLimit-*` and `Retry-After`; judged by the same rules as GitHub's
    (`_note_here`), shared with the other replicas the same way."""
    named = {
        "X-RateLimit-Limit": limit,
        "X-RateLimit-Remaining": remaining,
        "X-RateLimit-Reset": reset,
        "Retry-After": retry_after,
    }
    _note(source, {k: v for k, v in named.items() if v is not None}, spent)


def budget_settled(source: str) -> None:
    """A read of another transport that got no answer with headers: no longer in flight."""
    _settled(source)


# --- the one transport (§11.1, §11.4) --------------------------------------------------------


def request(
    path: str,
    *,
    authorization: str | None,
    source: str | None,
    data: bytes | None = None,
    content_type: str | None = None,
    accept: str = GITHUB_JSON,
    host: str = API_HOST,
    method: str | None = None,
    raw_cap: int | None = None,
    status: int | None = None,
    headers_into: dict[str, str] | None = None,
) -> Any | None:
    """Every request the hub sends to GitHub: the probe's reads (`Forge._send`), the App's
    calls and the OAuth code exchange (`github_app`). JSON, or with `raw_cap` a file's raw
    bytes (at most `raw_cap + 1` read); None for a 404; anything else that is no answer is
    `ForgeUnavailableError`, a rate limit with `rate_limited` and `retry_at`, never the
    forge's error text. Within `bounded`, through `_opener`, which follows no redirect.

    `source` is the budget the request counts against (§11.4, `source_of`): while it is
    spent nothing is sent. The App's OAuth code exchange counts against its client's source
    (`oauth_source_of`). None counts against no budget: the sign-in's calls
    (`auth/oauth_providers`), whose one-time token leaves no digest behind.

    `status`, when given, is the one success status the caller takes: any other 2xx is
    `ForgeUnavailableError` too, its body unread (the sign-in's code exchange, which §2.11.2
    holds to exactly `200`). Unset, every 2xx is an answer, as for every other caller.

    `headers_into`, when given, gets a successful answer's headers, their names in lower case:
    the check of a forge write credential reads the token's scopes and expiry from them
    (§11.8). Nothing is put there for an answer that is no success."""
    if source is not None:
        held = _take(source)
        if held is not None:
            raise ForgeUnavailableError(
                "the forge's rate limit is spent until " + held.isoformat(),
                rate_limited=True,
                retry_at=held,
            )
    outgoing = urllib.request.Request(f"https://{host}{path}", data=data, method=method)
    outgoing.add_header("Accept", accept)
    if host == API_HOST:
        outgoing.add_header("X-GitHub-Api-Version", "2022-11-28")
    if authorization is not None:
        outgoing.add_header("Authorization", authorization)
    if content_type is not None:
        outgoing.add_header("Content-Type", content_type)
    outgoing.add_header("User-Agent", "maity-hub")
    noted = False  # whether the read's answer already took it out of flight
    try:
        with bounded(), _opener.open(outgoing, timeout=TIMEOUT) as response:
            if source is not None:
                _note(source, getattr(response, "headers", None), spent=False)
            noted = True
            answered = getattr(response, "status", None)
            if status is not None and answered != status:
                raise ForgeUnavailableError(f"the forge answered {answered}", answered)
            said = getattr(response, "headers", None)
            if headers_into is not None and said is not None:
                for name in said:
                    headers_into[str(name).lower()] = str(said.get(name))
            if raw_cap is not None:
                return read_bounded(response, raw_cap + 1)
            return json_answer(response)
    except urllib.error.HTTPError as error:
        headers: Any = error.headers or {}
        if error.code == 404:
            if source is not None:
                _note(source, headers, spent=False)
            return None
        limited = error.code in (403, 429) and (
            headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in headers
        )
        if source is not None:
            _note(source, headers, spent=limited)
        raise ForgeUnavailableError(
            f"the forge answered {error.code}" + (" (rate limit)" if limited else ""),
            error.code,
            rate_limited=limited,
            retry_at=source_retry_at(source) if limited and source is not None else None,
        ) from None
    except ForgeUnavailableError:
        # The redirect guard refuses a redirect (`NotCoveredError` within the API
        # host): the read is no longer in flight, and it carried no budget headers.
        if not noted and source is not None:
            _settled(source)
        raise
    except (OSError, ValueError, http.client.HTTPException) as error:
        # A protocol error (IncompleteRead, BadStatusLine, …) is a forge that did not
        # answer, like a timeout; never the error text, which may quote the request and
        # the request may carry a secret.
        if not noted and source is not None:
            _settled(source)
        raise ForgeUnavailableError(
            f"the forge did not answer: {type(error).__name__}", unanswered=True
        ) from None


# --- how check runs and commit statuses count ------------------------------------------------

# A project's required check (§6.6): how each result counts, and the worst of several.
REQUIRED_SUCCESS = {"success"}
REQUIRED_PENDING = {"pending", "stale", "queued", "in_progress"}
REQUIRED_ORDER = ("failure", "pending", "cancelled", "success")  # worst first

FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "error"}
PENDING = {"pending", "stale"}  # stale: GitHub marked it outdated; it decides nothing yet
PAGE = 100
MAX_PAGES = 10  # 1000 check runs; past that the sum is `unknown`

# One answer of the forge to `GET /repos/{r}`, kept per token and repository, read at two
# ages: the visibility check before a read with the operator's token (`_require_public`)
# trusts it PUBLIC_SECONDS, the question whether a ref's 404 is an answer (`_missing`)
# VISIBILITY_SECONDS. Two ages of one answer, so a repository that turned private is seen
# by both from the same read (hub/context/probe.md, 9b7a590b).
VISIBILITY_SECONDS = 300
PUBLIC_SECONDS = 600  # §11.4: the visibility is read again at most every 10 minutes
PUBLIC = "public"
PRIVATE = "private"
NOT_FOUND = "not_found"
MOVED = "moved"
# (token digest, lower-case repository) -> (when it was read, monotonic; PUBLIC | PRIVATE |
# NOT_FOUND | MOVED); the digest, never the token
_seen: dict[tuple[str, str], tuple[float, str]] = {}
# (token digest, lower-case repository) -> (when, ticket) of the latest refusal recorded or
# kept answer dropped on it. A request for the repository takes a ticket before it is sent;
# an answer "public" of a request whose ticket is older than the entry here is obsolete: the
# refusal or the invalidation came after it was asked, and it may not supersede them.
_marks: dict[tuple[str, str], tuple[float, int]] = {}
_tickets = itertools.count(1)
# The highest ticket of a mark that was dropped from `_marks` for its bound or its age. A
# "public" whose ticket is at or below it may have lost its mark, so it is obsolete.
_marks_floor = 0

# Keyed by a token's digest, and installation tokens are minted anew every hour: an entry
# past PUBLIC_SECONDS is dropped when one is written, and the oldest go beyond CACHE_KEPT. A
# dropped entry costs one more read of the repository, nothing else.
CACHE_KEPT = 4096
_caches_lock = threading.Lock()


def token_digest(token: str | None) -> str:
    """The digest a token is kept under in the hub's caches (none of them holds the token):
    SHA-256 of the token, of the empty text for none."""
    return hashlib.sha256((token or "").encode()).hexdigest()


def _cache_key(token: str | None, repository: str) -> tuple[str, str]:
    """The key of a repository's kept answer: the token's digest and the repository in lower
    case, so one repository never sits under two keys however its name was written, and a
    refusal drops what any spelling kept."""
    return token_digest(token), repository.lower()


def _keep(cache: dict[Any, Any], key: Any, value: tuple[float, Any], seconds: float) -> None:
    """`cache[key] = value`, read at `value[0]` (monotonic); the entries older than
    `seconds` go first, and beyond `CACHE_KEPT` the oldest written."""
    with _caches_lock:
        _put(cache, key, value, seconds)


def _put(cache: dict[Any, Any], key: Any, value: tuple[float, Any], seconds: float) -> None:
    """`_keep` with `_caches_lock` already held. A mark dropped from `_marks` raises
    `_marks_floor` to its ticket."""
    global _marks_floor
    at = value[0]
    cache.pop(key, None)  # written again: it moves to the end, the newest
    if len(cache) >= CACHE_KEPT:
        gone = [k for k, v in cache.items() if at - v[0] >= seconds]
        while len(cache) - len(gone) >= CACHE_KEPT:
            oldest = next(k for k in cache if k not in gone)
            gone.append(oldest)
        for old in gone:
            dropped = cache.pop(old)
            if cache is _marks:
                _marks_floor = max(_marks_floor, dropped[1])
    cache[key] = value


def _ticket() -> int:
    """The ticket a request for a repository's visibility takes before it is sent."""
    with _caches_lock:
        return next(_tickets)


def _observed(key: tuple[str, str], state: str, ticket: int) -> bool:
    """Keep what a request taken at `ticket` found; False when it is obsolete and kept
    nothing. A refusal (private, not found, moved) is always kept and marks the key, so an
    answer "public" of a request asked before it, still in flight, is dropped; the same for
    a kept answer dropped (`Forge.forget_visibility`) after the request was asked."""
    now = time.monotonic()
    with _caches_lock:
        if state == PUBLIC:
            mark = _marks.get(key)
            if ticket <= _marks_floor or (mark is not None and mark[1] > ticket):
                return False
        else:
            _put(_marks, key, (now, next(_tickets)), PUBLIC_SECONDS)
        _put(_seen, key, (now, state), PUBLIC_SECONDS)
    return True


def _fresh(key: tuple[str, str], seconds: float) -> str | None:
    """The kept state of `key` when it was read less than `seconds` ago, else None."""
    with _caches_lock:
        known = _seen.get(key)
    if known is None or time.monotonic() - known[0] >= seconds:
        return None
    return known[1]


def _state_of(found: Any) -> str | None:
    """What an answer to `GET /repos/{r}` says, as kept; None for one that does not say
    whether the repository is public (not kept)."""
    if isinstance(found, NotCoveredError):
        return MOVED if found.reason == "repository_moved" else None
    if found is None:
        return NOT_FOUND
    if isinstance(found, dict) and found.get("private") is False:
        return PUBLIC
    if isinstance(found, dict) and found.get("private") is True:
        return PRIVATE
    return None


# Why the operator's token may not read a repository, by its kept state (§11.4).
_REFUSED = {PRIVATE: "private_without_grant", NOT_FOUND: "no_grant", MOVED: "repository_moved"}


def graphql_refusal(errors: Any) -> ForgeUnavailableError:
    """A GraphQL answer (status 200) with `errors`, as the refusal it is: a rate limit
    (`RATE_LIMITED`) says later, and is held as one; any other (`FORBIDDEN`,
    `INSUFFICIENT_SCOPES`, a SAML enforcement, a type the hub does not know) refuses this
    grant or this read, a `403` for the reader, never the forge not answering."""
    listed = errors if isinstance(errors, list) else []
    types = {e.get("type") for e in listed if isinstance(e, dict)}
    if "RATE_LIMITED" in types:
        return ForgeUnavailableError("the forge's GraphQL rate limit", 403, rate_limited=True)
    return ForgeUnavailableError("the forge answered GraphQL with errors", 403)


def _graphql_refused(found: Any) -> bool:
    """A GraphQL answer (status 200) that may be a refusal: no repository, or an error
    that is not a rate limit."""
    if not isinstance(found, dict):
        return True
    errors = found.get("errors") or []
    if any(not isinstance(e, dict) or e.get("type") != "RATE_LIMITED" for e in errors):
        return True
    return not isinstance(found.get("data"), dict) or found["data"].get("repository") is None


def _repository_in(path: str, query: dict[str, Any] | None) -> str | None:
    """The `owner/name` a read is about: from a REST path `/repos/{owner}/{name}/…`
    or a GraphQL query's variables; None when the read names none."""
    if query is not None:
        variables = query.get("variables") or {}
        owner, name = variables.get("owner"), variables.get("name")
        if isinstance(owner, str) and isinstance(name, str):
            return f"{owner}/{name}".lower()
        return None
    parts = path.split("?", 1)[0].split("/")
    if len(parts) >= 4 and parts[0] == "" and parts[1] == "repos" and parts[2] and parts[3]:
        return f"{parts[2]}/{parts[3]}".lower()
    return None


@dataclass(frozen=True)
class Forge:
    """The hub's access to its forge: the token, and the reads made with it.

    The app builds one with the operator's token, which reads public repositories only.
    `for_project` turns it into the reader of one project (§11.4): the namespace owner's
    grant when one covers the project's repository (`granted`, bound to that repository
    alone), the operator's token otherwise, or a reader that refuses every read with the
    reason (`refused`)."""

    token: str | None = field(default=None, repr=False)
    granted: str | None = None  # `app` or `owner_token`: the token is the owner's grant
    repository: str | None = None  # the one repository a grant reads, lower case
    refused: str | None = None  # the reason every read is refused with
    project_id: str | None = None
    # With the operator's token: the reason to give when the repository is not public,
    # when the owner's grants say more (`unconfirmed`, `token_rejected`, …).
    owner_reason: str | None = None
    # Which grant exactly: its owner and a digest of the sealed token, so a refusal marks
    # that token and no later one, nor another owner's after a transfer (§11.4).
    grant: tuple[str, str] | None = field(default=None, repr=False)
    # The App installation an `app` reader minted its token from, so a 401/403 drops that
    # installation's cached token here and on every replica.
    installation_id: int | None = None
    access: Any = field(default=None, repr=False, compare=False)
    # A grant that rests on a link on a forge organisation serves only until 10 minutes after
    # its last successful owner check (§11.4): what it read is answered no longer than that.
    serves_until: datetime | None = None
    # With such a grant: whether its link serves still, as stored now. Asked before what was
    # read through it is kept, so a link unlinked or replaced during the read keeps nothing
    # of it (review A2585 P2-1).
    still_serves: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    # The grants the choice considered hold a link on a forge organisation, whatever it chose:
    # what such a link read may sit in a cache, so a reader that does not rest on it answers
    # nothing from there (§11.3; review A2573 F2).
    org_grants: bool = False
    # A GitLab project with a usable project token (§17.4.1): its reads (`gitlab_probe.Reader`).
    # Such a reader refuses every GitHub read (`refused` is `forge_not_github`) and holds no
    # token: GitLab's is asked for again before each of its requests.
    gitlab: Any = field(default=None, repr=False, compare=False)
    # The choice of this project's source got no answer (`ForgeAccess.reader`): the reader
    # reads without a token for now, which says nothing about the project's grants.
    choice_unanswered: bool = False

    @property
    def via(self) -> str | None:
        """Which source reads (§11.4): `app`, `owner_token`, `instance`, or None. A GitLab
        project's own token is `owner_token` (§17.4.1)."""
        if self.gitlab is not None:
            return "owner_token"
        if self.refused is not None or self.token is None:
            return None
        return self.granted or "instance"

    def for_project(self, project_id: str, *, spend: Callable[[], None] | None = None) -> Forge:
        """The reader of this project; itself when the hub knows no grants (tests, or a
        reader already bound to a project). `spend` is called right before the choice first
        asks the forge or the App for anything (`ForgeAccess.reader`), never for a choice kept."""
        if self.access is None or self.project_id is not None:
            return self
        # `spend` is keyword-only and omitted when unused, so a 3-argument patch of
        # `ForgeAccess.reader` (tests of the choice itself) keeps working.
        reader: Forge = (
            self.access.reader(project_id, self, spend=spend)
            if spend is not None
            else self.access.reader(project_id, self)
        )
        return reader

    def kept_for(self, project_id: str) -> Forge | None:
        """The reader of this project only while a choice is kept for it (None otherwise):
        nothing is asked of the forge or the App. Itself when the hub knows no grants."""
        if self.access is None or self.project_id is not None:
            return self
        kept: Forge | None = self.access.kept_reader(project_id, self)
        return kept

    def still_chosen(self, project_id: str, reader: Forge) -> bool:
        """Whether `reader` is still the project's kept choice, everything it depends on read
        again from the database (the URL, the owner, the namespace, the grants, a grant's end)
        and nothing asked of the forge: a read that is one of many with one reader asks this
        before each, so a change applies to the next read (§11.4). A reader that knows no
        grants (tests) always is."""
        if self.access is None:
            return True
        current: Forge | None = self.access.kept_reader(project_id, self)
        return current is reader

    def configured_for(self, url: str | None) -> bool:
        """Whether the hub can observe this repository on GitHub: a source for it. The reads
        that stay GitHub's ask this (§17.4.1, "What stays GitHub's")."""
        return kind_of(url) == "github" and self.token is not None and self.refused is None

    def probes(self, url: str | None) -> bool:
        """Whether the probe's own reads (§11: a pull or merge request, a branch, a tag, a
        commit) run for this repository: on GitHub as `configured_for`, a GitLab project
        with its token (§17.4.1) too."""
        if self.gitlab is not None:
            return url is not None and url == self.gitlab.url
        return self.configured_for(url)

    def _get(self, path: str, *, uncached: bool = False, raw_cap: int | None = None) -> Any | None:
        """GET on the forge API; `None` for 404, `ForgeUnavailableError` for anything else.
        `uncached` asks the forge itself even with the hub's own token, skipping the cached
        visibility check that guards its reads. `raw_cap` asks for the raw bytes of a file
        instead of JSON, at most `raw_cap + 1` of them read (`_send`)."""
        if self.refused is not None:
            raise NotCoveredError(self.refused)
        if self.token is None:
            raise ForgeUnavailableError("no forge token")
        if uncached and self.granted is None:
            return self._send(path, raw_cap=raw_cap)
        return self._call(path, raw_cap=raw_cap)

    def retry_at(self) -> datetime | None:
        """When this reader's budget is there again, while it is spent (§11.4)."""
        return retry_at(self.token)

    def _call(
        self, path: str, query: dict[str, Any] | None = None, *, raw_cap: int | None = None
    ) -> Any | None:
        """A read on the forge API, with the token when the hub holds one and without it
        otherwise (a public repository). `query` makes it a GraphQL POST, which only reads.
        With the token, only of a repository the forge reports public (`NotCoveredError`
        otherwise); a read that names no repository is not made with it. An invalid
        repository is refused first (`InvalidRepositoryError`), before any branch reads the
        path: on the token's path an empty segment would otherwise end as a plain refusal."""
        repository_checked(path, query)
        if self.refused is not None:
            raise NotCoveredError(self.refused)
        if self.token is not None and self.granted is not None:
            return self._call_granted(path, query, raw_cap=raw_cap)
        if self.token is not None:
            repository = _repository_in(path, query)
            if repository is None:
                raise ForgeUnavailableError("a read with the forge token names no repository")
            self._check_public(repository)
            try:
                found = self._send(path, query, raw_cap=raw_cap)
            except ForgeUnavailableError as error:
                refused = error.status in (401, 403) and not error.rate_limited
                if refused or isinstance(error, NotCoveredError):
                    self.forget_visibility(repository)
                raise
            if found is None or (query is not None and _graphql_refused(found)):
                self.forget_visibility(
                    repository
                )  # a 404 may be a ref that is not there, or a refusal
            return found
        return self._send(path, query, raw_cap=raw_cap)

    def _call_granted(
        self, path: str, query: dict[str, Any] | None, *, raw_cap: int | None = None
    ) -> Any | None:
        """A read with the namespace owner's grant: only of the project's own repository.
        A refusal makes the project choose its source again on the next read."""
        if _repository_in(path, query) != self.repository:
            # Another repository (a Keep the Why family's member elsewhere): never with the
            # owner's grant; without a token, so only a public one answers.
            if query is not None:
                raise NotCoveredError("no_grant")
            return Forge(None)._send(path, query, raw_cap=raw_cap)
        try:
            found = self._send(path, query, raw_cap=raw_cap)
        except ForgeUnavailableError as error:
            refused = error.status in (401, 403) and not error.rate_limited
            if refused or isinstance(error, NotCoveredError):
                self._refused_grant(error)
            if refused:
                # The grant itself was refused (revoked on the forge): no source covers the
                # repository through it, which is not a forge that failed.
                error.grant_refused = True
            raise
        if query is not None and _graphql_refused(found):
            self._refused_grant(None)
        elif found is None and path.split("?")[0].lower() == f"/repos/{self.repository}":
            # Only the repository itself missing says the grant no longer reads it. A ref
            # that is not there (a branch, a pull request, a file) is an answer, and the
            # choice stays: `_missing` asks the repository when a ref read needs to know.
            self._refused_grant(None)
        return found

    def _refused_grant(self, error: ForgeUnavailableError | None) -> None:
        if self.access is not None and self.project_id is not None:
            self.access.refused(self, error)

    def forget_visibility(self, repository: str) -> None:
        """Drop the kept answer on the repository (`_seen`, which the visibility check and
        `_missing` read), so the next read asks again: after a refused read (§11.4), and before
        each Keep the Why family read from outside (`ktw_reads._before_outside_read`)."""
        key = _cache_key(self.token, repository)
        with _caches_lock:
            _seen.pop(key, None)
            if self.token is not None:
                # A reader without a token keeps no answer and has no request in flight that
                # could write one, so it leaves no mark: the tokenless sweep and
                # `repository_public` would otherwise fill `_marks` with marks of no use.
                _put(_marks, key, (time.monotonic(), next(_tickets)), PUBLIC_SECONDS)

    def require_covered(self, repository: str) -> None:
        """What `_call` checks before a read with the operator's token, for a caller that
        reads nothing itself (§11.5 asks on every call whether the project's source still
        covers its repository): `NotCoveredError` with the owner's reason where the owner's
        grants say more, the project told that the token does not cover it. A grant or a
        refused reader has nothing to check here (`for_project` chose it)."""
        if self.refused is not None:
            raise NotCoveredError(self.refused)
        if self.granted is not None or self.token is None:
            return
        self._check_public(repository)

    def _check_public(self, repository: str, *, seconds: float = PUBLIC_SECONDS) -> None:
        """The check before a read with the operator's token (`_call`, `require_covered`):
        `_require_public`, and when it refuses, the project told that the token does not
        cover it and the owner's reason given where the owner's grants say more (a move is
        said as it is)."""
        try:
            self._require_public(repository, seconds=seconds)
        except NotCoveredError as error:
            if self.access is not None and self.project_id is not None:
                self.access.not_covered(self.project_id)
            if self.owner_reason is not None and error.reason != "repository_moved":
                raise NotCoveredError(self.owner_reason) from None
            raise

    def _require_public(self, repository: str, *, seconds: float = PUBLIC_SECONDS) -> None:
        """Raises `NotCoveredError` unless the forge reported the repository public within
        `seconds`; a visibility the forge does not answer is `ForgeUnavailableError`
        and is asked again on the next read."""
        key = _cache_key(self.token, repository)
        state = _fresh(key, seconds)
        if state is None:
            ticket = _ticket()
            try:
                found = self._send(f"/repos/{repository}")
            except NotCoveredError as error:  # moved: kept like the other refusals
                if error.reason != "repository_moved":
                    raise
                found = error
            state = _state_of(found)
            if state is None:
                raise ForgeUnavailableError("the forge did not say whether it is public")
            if not _observed(key, state, ticket):
                # Asked before a refusal or a dropped answer, answered after: it says nothing
                # about now, and no read goes out on it. What the next check does depends on
                # what is kept: a retained refusal serves it from the cache, and a forgotten
                # answer needs a fresh check.
                raise ForgeUnavailableError("the visibility changed while it was asked")
        if state != PUBLIC:
            raise NotCoveredError(_REFUSED[state])

    def _send(
        self, path: str, query: dict[str, Any] | None = None, *, raw_cap: int | None = None
    ) -> Any | None:
        """The request itself, with no visibility check: only `_call` and the check use it.
        While the source's budget is spent nothing is sent (§11.4). With `raw_cap` the
        answer is a file's raw bytes, at most `raw_cap + 1` read, so a caller tells a file
        over its cap from one at it without the forge sending the rest."""
        repository_checked(path, query)  # before `_take`: a refused read holds no budget
        return request(
            path,
            authorization=None if self.token is None else f"Bearer {self.token}",
            source=source_of(self.token),
            data=None if query is None else json.dumps(query).encode(),
            content_type=None if query is None else "application/json",
            accept=GITHUB_JSON if raw_cap is None else GITHUB_RAW,
            raw_cap=raw_cap,
        )

    def _missing(self, repository: str) -> None:
        """A 404 for a ref is an answer only when the token can see the repository: GitHub
        answers 404 for a private repository the token has no access to, too. Asked of the
        answer kept for this token (`_seen`) when it is younger than VISIBILITY_SECONDS. With
        the operator's token that is its visibility check itself (a repository it may not read
        is refused as any read of it); with a grant any answer that names the repository."""
        key = _cache_key(self.token, repository)
        if self.token is not None and self.granted is None and self.refused is None:
            self._check_public(repository, seconds=VISIBILITY_SECONDS)
            return
        if _fresh(key, VISIBILITY_SECONDS) in (PUBLIC, PRIVATE):
            return
        ticket = _ticket()
        found = self._get(f"/repos/{repository}")
        if found is None:
            raise ForgeUnavailableError("the repository is not visible to the forge token", 404)
        state = _state_of(found)
        if state is not None:
            _observed(key, state, ticket)  # obsolete: this 404 is an answer, but none is kept

    def _check_runs(self, repository: str, sha: str) -> list[dict[str, str]] | None:
        """Every check run on the commit; None when there are more than MAX_PAGES pages."""
        runs: list[dict[str, str]] = []
        for page in range(1, MAX_PAGES + 1):
            found = self._get(
                f"/repos/{repository}/commits/{_quote(sha)}/check-runs?per_page={PAGE}&page={page}"
            )
            batch = (found or {}).get("check_runs", [])
            runs += [{"name": r["name"], "status": r.get("conclusion") or "pending"} for r in batch]
            if len(batch) < PAGE or len(runs) >= (found or {}).get("total_count", 0):
                return runs
        return None

    def _statuses(self, repository: str, sha: str) -> list[dict[str, str]]:
        """The commit statuses (the API before check runs), latest per context."""
        found = self._get(f"/repos/{repository}/commits/{_quote(sha)}/status?per_page={PAGE}")
        return [
            {"name": item["context"], "status": item["state"]}
            for item in (found or {}).get("statuses", [])
        ]

    def checks(self, repository: str, sha: str) -> tuple[str, list[dict[str, str]]]:
        """Check runs and commit statuses on a commit, summed up: success, failure,
        pending, none, or unknown when they cannot all be read."""
        try:
            runs = self._check_runs(repository, sha)
            statuses = self._statuses(repository, sha)
        except ForgeUnavailableError as error:
            if error.status == 403 and not error.rate_limited:  # no checks/statuses permission
                return "unknown", []
            raise
        if runs is None:
            return "unknown", statuses
        detail = runs + statuses
        if not detail:
            return "none", []
        states = {item["status"] for item in detail}
        if states & FAILED:
            return "failure", detail
        if states & PENDING:
            return "pending", detail
        return "success", detail

    def commit(self, repository: str, sha: str) -> dict[str, Any]:
        """One commit by its full sha and the checks on it (§6.13, §11 `?commit=`):
        `{sha, found, checks, checks_detail}`, `{sha, found: false}` when the forge does not
        have it. The git object read is small; the checks are those of `checks()`."""
        try:
            found = self._get(f"/repos/{repository}/git/commits/{_quote(sha)}")
        except ForgeUnavailableError as error:
            if error.status != 422 or error.rate_limited:
                raise
            found = None  # GitHub's "No commit found for SHA"
        if found is None:
            self._missing(repository)
            return {"sha": sha, "found": False}
        summary, detail = self.checks(repository, sha)
        return {"sha": sha, "found": True, "checks": summary, "checks_detail": detail}

    def pull_request(self, repository: str, number: int) -> dict[str, Any]:
        pr = self._get(f"/repos/{repository}/pulls/{number}")
        if pr is None:
            self._missing(repository)
            return {"number": number, "found": False}
        merged = pr.get("merged_at") is not None
        mergeable = {True: "mergeable", False: "conflicting"}.get(pr.get("mergeable"), "unknown")
        if pr.get("mergeable_state") == "dirty":
            mergeable = "conflicting"
        head_sha = pr["head"]["sha"]
        summary, detail = self.checks(repository, head_sha)
        head_repo = pr["head"].get("repo")
        return {
            "number": number,
            "found": True,
            "url": pr.get("html_url"),
            "title": pr.get("title"),
            "state": "merged" if merged else pr.get("state"),
            "draft": bool(pr.get("draft")),
            "head_sha": head_sha,
            # The head branch and its repository as the forge names them, and the card ids
            # the title and body name: what ties a merge to the one card it belongs to (§6.6).
            "head_ref": _text_or_none(pr["head"].get("ref")),
            "head_repo": (
                _text_or_none(head_repo.get("full_name")) if isinstance(head_repo, dict) else None
            ),
            "card_ids": card_ids(pr.get("title"), pr.get("body")),
            "base": pr["base"]["ref"],
            "mergeable": None if merged else mergeable,
            "checks": summary,
            "checks_detail": detail,
            "merged_at": pr.get("merged_at"),
            "merge_sha": pr.get("merge_commit_sha") if merged else None,
        }

    def branch(self, repository: str, name: str) -> dict[str, Any]:
        found = self._get(f"/repos/{repository}/branches/{_quote(name)}")
        if found is None:
            self._missing(repository)
            return {"name": name, "head_sha": None, "found": False}
        return {"name": name, "head_sha": found["commit"]["sha"], "found": True}

    def tag(self, repository: str, name: str) -> dict[str, Any]:
        ref = self._get(f"/repos/{repository}/git/ref/tags/{_quote(name)}")
        if ref is None or not isinstance(ref, dict):  # a list: no exact match, only prefixes
            if ref is None:
                self._missing(repository)
            return {"name": name, "sha": None, "found": False}
        target = ref["object"]
        sha = target["sha"]
        if target.get("type") == "tag":  # annotated: the commit it points at
            annotated = self._get(f"/repos/{repository}/git/tags/{sha}")
            sha = annotated["object"]["sha"] if annotated else sha
        return {"name": name, "sha": sha, "found": True}

    # --- merges for the change ticker (docs/api.md §17.4) ------------------------------------

    def merged_pulls(
        self,
        repository: str,
        base: str,
        since: datetime,
        start: int = 1,
        pages: int = 20,
        merged_after: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """The pull requests closed against `base`, updated after `since` and merged after
        `merged_after` (default `since`), read most recently updated first from page
        `start` until a page reaches back before `since` (a merge also updates its pull
        request, so nothing older can follow), at most `pages` pages of 50. The second
        value is the page to go on from when that bound cut the scan, else None.

        Admitting by the update, not the merge: a pull request merged before `since` but
        updated after it may have moved past a scan's pages while that scan was cut, and
        would otherwise never be read again. The caller's dedupe keeps it to one item.

        The forge's `updated_at` has whole seconds and `since` has microseconds: the bound
        is floored to its second and only what is older is left out, so an update in the
        bound's own second is read again rather than lost."""
        # Both to the forge's whole second: the switch-on second counts, and so does
        # the bound's.
        floor = (merged_after if merged_after is not None else since).replace(microsecond=0)
        bound = since.replace(microsecond=0)
        found: list[dict[str, Any]] = []
        for page in range(start, start + pages):
            batch = self._get(
                f"/repos/{repository}/pulls?state=closed&base={urllib.parse.quote(base)}"
                f"&sort=updated&direction=desc&per_page=50&page={page}"
            )
            if batch is None:
                self._missing(repository)
                return found, None
            if not isinstance(batch, list):
                raise ForgeUnavailableError("the forge answered a list with no list")
            reached = False
            for pr in batch:
                if not isinstance(pr, dict):
                    continue
                updated = clock.parse_rfc3339_or_none(pr.get("updated_at"))
                if updated is not None and updated < bound:
                    reached = True
                merged = clock.parse_rfc3339_or_none(pr.get("merged_at"))
                if merged is None or merged < floor or (updated is not None and updated < bound):
                    continue
                found.append(
                    {
                        "number": pr["number"],
                        "title": pr.get("title") or "",
                        "url": pr.get("html_url"),
                        "merge_sha": pr.get("merge_commit_sha"),
                        "base": (pr.get("base") or {}).get("ref"),
                        "base_sha": (pr.get("base") or {}).get("sha"),
                        "head": (pr.get("head") or {}).get("ref"),
                        "merged_at": pr["merged_at"],
                        "author": (pr.get("user") or {}).get("login"),
                        # Whether this read found the repository public (§11.4).
                        "public": ((pr.get("base") or {}).get("repo") or {}).get("private")
                        is False,
                    }
                )
            if len(batch) < 50 or reached:
                return found, None
        return found, start + pages

    def pull_files(
        self, repository: str, number: int, cap: int = 300
    ) -> tuple[list[dict[str, Any]], bool]:
        """The changed files of a pull request in the forge's order, at most `cap`: each
        `{path, previous, patch}` (`patch` null when the forge sent none). The second value
        is whether the list is incomplete (over the cap, cut short by the forge, or with an
        entry that names no file).

        Every entry the forge returns counts toward `cap`, a file or not, so the read asks for
        at most `cap / 100` pages (rounded up) whatever the forge answers: pages of entries
        that name no file can no longer keep it reading."""
        files: list[dict[str, Any]] = []
        seen = 0  # every entry the forge returned
        incomplete = False
        page = 1
        while seen < cap:
            batch = self._get(f"/repos/{repository}/pulls/{number}/files?per_page=100&page={page}")
            if batch is None:
                return files, True
            if not isinstance(batch, list):
                raise ForgeUnavailableError("the forge answered a list with no list")
            for f in batch:
                seen += 1
                if isinstance(f, dict) and isinstance(f.get("filename"), str) and f["filename"]:
                    files.append(
                        {
                            "path": f["filename"],
                            "previous": f.get("previous_filename"),
                            "patch": f.get("patch") if isinstance(f.get("patch"), str) else None,
                        }
                    )
                else:
                    incomplete = True
            if len(batch) < 100:
                return files[:cap], incomplete or seen > cap
            page += 1
        return files[:cap], True

    def file_at(self, repository: str, path: str, ref: str, cap: int) -> bytes | None:
        """A file at a commit through the contents API; None when it is not there. Over
        `cap` bytes, or an answer that is not a file, is `ValueError`. A file the API
        answers without its content (GitHub above 1 MB, `encoding: none`) is read again in
        its raw form, the cap counting the bytes read (docs/api.md §6.8, §11.1)."""
        quoted = urllib.parse.quote(ref)
        url = f"/repos/{repository}/contents/{urllib.parse.quote(path)}?ref={quoted}"
        found = self._get(url)
        if (
            isinstance(found, dict)
            and found.get("type") == "file"
            and found.get("encoding") == "none"
            and isinstance(found.get("size"), int)
            and found["size"] <= cap
        ):
            data = self._get(url, raw_cap=cap)
            if data is None:
                return None
            if not isinstance(data, bytes):
                raise ValueError("no content")
            if len(data) > cap:
                raise ValueError("too large")
            return data
        return _decoded(found, cap)

    def tree(self, repository: str, ref: str, directory: str) -> dict[str, Any] | None:
        """The non-recursive tree of `directory` (`""` for the root) at the commit `ref`:
        `{"entries": [{"path", "mode"}], "truncated"}`, or None when the forge has none
        there. Never the recursive tree, which GitHub cuts for a large repository (§6.8)."""
        spec = ref if directory == "" else f"{ref}:{directory}"
        found = self._get(f"/repos/{repository}/git/trees/{urllib.parse.quote(spec, safe='')}")
        if found is None:
            return None
        if not isinstance(found, dict) or not isinstance(found.get("tree"), list):
            raise ForgeUnavailableError("the forge answered a tree without entries")
        entries = [
            {"path": e["path"], "mode": e["mode"]}
            for e in found["tree"]
            if isinstance(e, dict)
            and isinstance(e.get("path"), str)
            and isinstance(e.get("mode"), str)
        ]
        return {"entries": entries, "truncated": found.get("truncated") is True}

    def deployment(self, repository: str, deployment_id: int) -> dict[str, Any] | None:
        """A deployment and its latest status, as the forge has them (§17.4): None when it
        is not there. The webhook's body only says where to look."""
        found = self._get(f"/repos/{repository}/deployments/{deployment_id}")
        if found is None:
            return None
        statuses = self._get(f"/repos/{repository}/deployments/{deployment_id}/statuses?per_page=1")
        latest = statuses[0] if isinstance(statuses, list) and statuses else {}
        return {
            "id": deployment_id,
            "environment": found.get("environment"),
            "sha": found.get("sha"),
            "ref": found.get("ref"),
            "state": latest.get("state"),
            "log_url": latest.get("log_url") or latest.get("target_url"),
        }

    # --- the repository's images (docs/api.md §11.2) ------------------------------------------

    def owner_avatar(self, repository: str) -> str | None:
        """The owner's avatar URL (GitHub has no repository avatar), read with the token
        where the hub holds one and without it for a public repository; only for an
        organization: a person's photo is not a project's logo. None when the owner is
        a user, or the repository or the avatar is not there."""
        found = self._call(f"/repos/{repository}")
        owner = (found or {}).get("owner") or {}
        if owner.get("type") != "Organization":
            return None
        url = owner.get("avatar_url")
        return url if isinstance(url, str) else None

    def social_preview(self, repository: str) -> str | None:
        """The repository's own social preview image, only when it set one (GitHub's generated
        card is not a banner). GraphQL needs a token: without one there is no banner."""
        if self.token is None:
            return None
        owner, name = repository.split("/", 1)
        found = self._call(
            "/graphql",
            {
                "query": "query($owner: String!, $name: String!) { repository(owner: $owner, "
                "name: $name) { openGraphImageUrl usesCustomOpenGraphImage } }",
                "variables": {"owner": owner, "name": name},
            },
        )
        if not isinstance(found, dict):
            raise ForgeUnavailableError("the forge answered GraphQL with no object")
        repo = (found.get("data") or {}).get("repository")
        if repo is None:
            errors = found.get("errors") or []
            if all(isinstance(e, dict) and e.get("type") == "NOT_FOUND" for e in errors):
                return None
            raise graphql_refusal(errors)
        if repo.get("usesCustomOpenGraphImage") is not True:
            return None
        url = repo.get("openGraphImageUrl")
        return url if isinstance(url, str) else None

    def issue(self, repository: str, number: int) -> dict[str, Any] | None:
        """One issue for an import (§6.14): `{number, title, body, author_login, created_at,
        is_pull_request, state}`, or None when the forge has no such item."""
        found = self._get(f"/repos/{repository}/issues/{number}")
        if found is None:
            self._missing(repository)
            return None
        title, body, created = found.get("title"), found.get("body"), found.get("created_at")
        login = (found.get("user") or {}).get("login")
        # A card needs a title: an empty one is an answer the hub cannot use.
        if not isinstance(title, str) or not title.strip() or not isinstance(created, str):
            raise ForgeUnavailableError("the forge answered in an unexpected shape")
        return {
            "number": number,
            "title": title,
            "body": body if isinstance(body, str) else "",
            "author_login": login if isinstance(login, str) else None,
            "created_at": created,
            "state": str(found.get("state", "")).lower(),
            # GitHub's issue endpoint answers for pull requests too, with this key.
            "is_pull_request": "pull_request" in found,
        }

    def read_repository(self, repository: str) -> Any | None:
        """`GET /repos/{repository}` asked of the forge itself, never of the hub's cache: with
        a grant through `_call` (its refusal makes the project choose again), with the
        hub's own token without the visibility check (this read is that check's own
        question), without a token anonymously. None for a `404`; a refused reader raises
        its `NotCoveredError`."""
        path = f"/repos/{repository}"
        if self.token is None and self.refused is None:
            return self._send(path)
        return self._get(path, uncached=True)

    def visibility(self, repository: str) -> str | None:
        """None when the forge reports the repository public, asked uncached (`read_repository`);
        else why it is not: `repository_moved` for a redirect (never followed, §11.4),
        `not_public` for a private repository, a refusal, or an answer that does not say
        `private: false`. A spent budget is no verdict: `ForgeUnavailableError` with
        `retry_at` goes to the caller."""
        try:
            found = self.read_repository(repository)
        except NotCoveredError as error:
            return "repository_moved" if error.reason == "repository_moved" else "not_public"
        except ForgeUnavailableError as error:
            if error.retry_at is not None:
                raise
            return "not_public"
        return None if isinstance(found, dict) and found.get("private") is False else "not_public"

    def repository_public(self, repository: str) -> bool:
        """Whether the forge reports the repository public, whatever grant reads it (§16.9).
        A repository it has not looked at, or whose answer it could not read, counts as
        private: anything but an answer that says `private: false` is False, a spent budget
        too. Asked of the forge itself (`visibility`), not of the ten-minute cache of the
        visibility check that guards the hub's own token's other reads (a second identical
        request, and an answer up to ten minutes old); an answer that is not public drops
        that cache entry. A reader without a token asks nothing and answers False."""
        try:
            public = self.token is not None and self.visibility(repository) is None
        except ForgeUnavailableError:  # a spent budget
            public = False
        if not public and self.granted is None:
            self.forget_visibility(repository)  # the next read asks again whether it is public
        return public

    def items(
        self, repository: str, numbers: list[int]
    ) -> tuple[dict[int, dict[str, Any] | None], bool]:
        """Issues and pull requests of one repository by number, in one GraphQL read (card
        links, §6.13): per number `{type, title, state, merged}`, or None when the forge
        has no such item or the token cannot read it. The second value is whether the same
        read reported the repository public (§11.4); False when it did not say."""
        if self.refused is not None:
            raise NotCoveredError(self.refused)
        if self.token is None:
            raise ForgeUnavailableError("no forge token")
        owner, name = repository.split("/", 1)
        fields = " ".join(
            f"n{n}: issueOrPullRequest(number: {n}) {{ __typename "
            "... on Issue { title state } ... on PullRequest { title state merged } }"
            for n in numbers
        )
        found = self._call(
            "/graphql",
            {
                "query": "query($owner: String!, $name: String!) { repository(owner: $owner, "
                f"name: $name) {{ isPrivate {fields} }} }}",
                "variables": {"owner": owner, "name": name},
            },
        )
        if not isinstance(found, dict):
            raise ForgeUnavailableError("the forge answered GraphQL with no object")
        errors = found.get("errors") or []
        if any(not isinstance(e, dict) or e.get("type") != "NOT_FOUND" for e in errors):
            raise graphql_refusal(errors)
        repo = (found.get("data") or {}).get("repository") or {}
        answer: dict[int, dict[str, Any] | None] = {}
        for n in numbers:
            item = repo.get(f"n{n}")
            if not isinstance(item, dict) or not isinstance(item.get("title"), str):
                answer[n] = None
                continue
            answer[n] = {
                "type": item.get("__typename"),
                "title": item["title"],
                "state": str(item.get("state", "")).lower(),
                "merged": item.get("merged") is True,
            }
        return answer, repo.get("isPrivate") is False

    # --- files on the default branch (docs/api.md §11.3) ------------------------------------

    def file(self, repository: str, path: str, cap: int) -> bytes | None:
        """A file on the default branch through the contents API, with the token where the
        hub holds one and without it for a public repository; None when it is not there.
        A file over `cap` bytes, or an answer that is not a file, is `ValueError`."""
        found = self._call(f"/repos/{repository}/contents/{urllib.parse.quote(path)}")
        return _decoded(found, cap)


def moment(value: Any) -> datetime | None:
    """A forge timestamp (`2026-10-22T15:02:11Z`) for the readers of a stored observation
    (`merged`): `clock.parse_rfc3339_or_none`, None also for a time without a zone: it cannot
    be compared with an aware one, so it counts as unknown."""
    found = clock.parse_rfc3339_or_none(value)
    return found if found is not None and found.utcoffset() is not None else None


# A card id as a pull request's title or body may name it (`tsk-…`, `rel-…`, `ctr-…`, the
# card prefixes of ids.PREFIXES), and how many a pull request keeps: past the cap a card
# counts as not named (§6.6).
_CARD_ID = re.compile(r"(?<![0-9a-z-])(?:tsk|rel|ctr)-[0-9a-z]{1,64}(?![0-9a-z-])", re.IGNORECASE)
CARD_IDS_MAX = 50


def card_ids(*texts: Any) -> list[str]:
    """The card ids the texts name, lowercased, each once, in order, at most CARD_IDS_MAX."""
    found: list[str] = []
    for text in texts:
        if not isinstance(text, str):
            continue
        for match in _CARD_ID.finditer(text):
            value = match.group(0).lower()
            if value not in found:
                found.append(value)
                if len(found) == CARD_IDS_MAX:
                    return found
    return found


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _decoded(found: Any, cap: int) -> bytes | None:
    """A contents-API answer as bytes; None for a 404, `ValueError` for anything that is
    not a file of at most `cap` bytes."""
    if found is None:
        return None
    if not isinstance(found, dict) or found.get("type") != "file":
        raise ValueError("not a file")
    size = found.get("size")
    if not isinstance(size, int) or size > cap:
        raise ValueError("too large")
    if found.get("encoding") != "base64" or not isinstance(found.get("content"), str):
        raise ValueError("no content")
    data = base64.b64decode(found["content"], validate=False)
    if len(data) > cap:
        raise ValueError("too large")
    return data


def _required_status(status: str) -> str:
    """One check result as §6.6 counts it for `required_check`: `cancelled` stays apart,
    and whatever did not pass (`neutral` and `skipped` too) is `failure`."""
    if status in REQUIRED_SUCCESS or status == "cancelled":
        return status
    if status in REQUIRED_PENDING:
        return "pending"
    return "failure"


def required_check(
    name: str | None, checks: str | None, detail: list[dict[str, str]] | None
) -> dict[str, str] | None:
    """The project's required check on a commit (§6.6), from the checks already read:
    `{name, status}`, or None when the project names none. `unknown` when the checks could
    not all be read (never `missing` from a partial read, §11.4); `missing` when they were
    and none carries the name; else the worst current result that carries it."""
    if name is None:
        return None
    if checks is None or checks == "unknown":
        return {"name": name, "status": "unknown"}
    found = {_required_status(item["status"]) for item in detail or [] if item["name"] == name}
    if not found:
        return {"name": name, "status": "missing"}
    return {"name": name, "status": next(s for s in REQUIRED_ORDER if s in found)}
