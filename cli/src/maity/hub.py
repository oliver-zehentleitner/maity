"""HTTP to the hub, standard library only (docs/api.md)."""

from __future__ import annotations

import codecs
import contextlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from email.message import Message
from typing import Any

from maity import __version__, sign, textsafe
from maity.names import GLOBAL_NAME, OWNER, OWNER_TEXT, SLUG_TEXT
from maity.stamp import parse_stamp
from maity.state import Secret

API = "/api/v1"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
CLIENT = f"maity-cli/{__version__}"
# §1.5: exempt from Idempotency-Key, because a repeat is harmless or opens a fresh session.
NO_IDEMPOTENCY = ("/me/resume", "/join/", "/runner/hello", "/runner/placements/")


class ForRefused(Exception):
    """`--for` on a command that calls `/me/*`: a usage error, refused before any call (§13)."""


class HubError(Exception):
    """The hub could not be reached or answered with an error."""

    def __init__(self, message: str, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details: dict[str, Any] = {}
        self.retry_after: float | None = None  # seconds, from a 429's or 503's Retry-After
        self.unreached = False  # no answer came through: set by `unreached` alone


# `MAITY_ERROR_LINE=<nonce>`: a command that fails and handles it itself ends its stderr with
# one line a program reads, `maity-error <nonce>: <code>[ <reason>]`, or `-` when there is no
# code. The nonce comes from the caller and is in nothing the hub or a library writes, so no
# message text can forge the line; its content is built from the error's code fields alone
# (the runner's `join_failed` detail, §15.7).
ERROR_LINE_ENV = "MAITY_ERROR_LINE"
ERROR_LINE_NONCE = re.compile(r"[0-9a-f]{32}")
ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")  # fullmatch only: `$` would take a final LF


def error_code(exc: HubError) -> str | None:
    """What a machine line says for a refusal: the hub's code and, for `forbidden`, its
    `details.reason`; `network` when no answer came through (`unreached`: the hub not
    reached, or its answer broken off); None when neither holds. A `code` that is no string
    (a proxy's `{"error": {"code": 409}}`) holds no code either."""
    if exc.code is None:
        return "network" if exc.unreached else None
    if not isinstance(exc.code, str) or not ERROR_CODE.fullmatch(exc.code):
        return None
    reason = exc.details.get("reason")
    if exc.code == "forbidden" and isinstance(reason, str) and ERROR_CODE.fullmatch(reason):
        return f"forbidden {reason}"
    return exc.code


# A maintenance window (§16.12): `wait` and `runner serve` sleep `Retry-After` plus up to this
# many random seconds, so the agents of a hub do not all come back in the same second.
MAINTENANCE_JITTER = 60.0
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2})?Z$")


def maintenance_until(err: HubError) -> str | None:
    """`2026-11-02 13:30` from a `503 maintenance` refusal's `details.until`, else None (not a
    window, or an end that is no timestamp: nothing the hub sent is echoed unchecked)."""
    if err.code != "maintenance":
        return None
    found = _STAMP.match(str(err.details.get("until") or ""))
    return f"{found.group(1)} {found.group(2)}" if found else "its end"


def maintenance_sleep(err: HubError, rand: Callable[[], float]) -> float:
    """How long `wait` and `runner serve` sleep on a window: `Retry-After` (60 s when the
    answer names none) plus a random 0–60 seconds."""
    base = err.retry_after if err.retry_after is not None else 60.0
    return base + rand() * MAINTENANCE_JITTER


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The hub never redirects an API call. Following one would carry `Authorization` (and the
    signed headers) to another host or down to plain HTTP, so every redirect is an error."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise HubError(
            f"refusing to follow a redirect ({code}) to {safe_url(newurl)}; check the hub URL",
            status=code,
        )


class _CallDeadline:
    """One call's deadline over its whole exchange: each connect attempt, the TLS handshake,
    the status line and the headers (inside `urllib`'s `open`), and the body. The call's one
    timer shuts the connection at the deadline, and `expired` is the one state every part of
    the call asks: a read that the shutdown ended as if the answer were complete is no answer
    (`_deadline`, `read_body`, `_answered`). Besides, each read and write on a held socket
    gets only what is left (`_keep_to`), so the call ends at its deadline however the system
    wakes a read on a socket shut under it.

    The deadline holds the socket objects the call may block on (`hold`), each made by the
    call's own connect code (`_HeldSocket`, `_HeldSSLSocket`), and every real close of one
    lets go of it first (`release`, from `_real_close`), under the lock the timer shuts
    under: whoever closes it (a failed attempt, `http.client` at the answer's end under
    `Connection: close`, the answer's close), the timer never shuts a socket being closed or
    closed. Socket objects only, no descriptor number and no copy of one, which Windows
    shuts as POSIX does."""

    def __init__(self, end: float) -> None:
        self.end = end
        self.expired = False
        self._lock = threading.Lock()
        self._socks: list[Any] = []
        self._ended = False
        self._closing: list[Any] = []
        self._timer = threading.Timer(max(end - time.monotonic(), 0.0), self.expire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def left(self) -> float:
        return self.end - time.monotonic()

    def hold(self, sock: Any) -> None:
        with self._lock:
            if self._ended:
                return
            if not any(held is sock for held in self._socks):
                self._socks.append(sock)
            if self.expired:
                _shut(sock)

    def release(self, sock: Any) -> None:
        """`sock` is about to be closed or handed over: the timer no longer shuts it."""
        with self._lock:
            self._socks = [held for held in self._socks if held is not sock]

    def closing(self, response: Any) -> Any:
        """`response`, closed when the call ends, after the deadline is over (`_deadline`)."""
        self._closing.append(response)
        return response

    def expire(self) -> None:
        with self._lock:
            if self._ended:
                return
            self.expired = True
            for sock in self._socks:
                _shut(sock)

    def end_call(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._ended = True
            self._socks = []


def _shut(sock: Any) -> None:
    """Shut the connection under `sock` both ways; never close it. A TLS socket is shut
    through the plain socket's shutdown, as the hub's `outbound._shut` does:
    `SSLSocket.shutdown` drops the TLS object the reading thread is using, whose next read
    then raises ValueError."""
    with contextlib.suppress(OSError):
        if isinstance(sock, socket.socket):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        else:
            sock.shutdown(socket.SHUT_RDWR)


def _let_go(sock: Any) -> None:
    """Before `sock` is really closed: its deadline lets go of it (`release`, under the lock
    the timer shuts under)."""
    watch = sock._held_by
    if watch is not None:
        watch.release(sock)


_GRACE = 0.25  # a read's timeout once the clock is at the deadline and the timer not yet


def _keep_to(sock: Any) -> None:
    """Before a read or a write on `sock` during its call: the socket's timeout is what is
    left of the call, and past the deadline (`expired`, the timer's state, the one every part
    of the call asks) a TimeoutError. Between the clock reaching the deadline and the timer
    firing, a read gets `_GRACE`, not a refusal of its own: an answer whose head comes then
    is still the deadline's to cut, as everywhere else."""
    watch = sock._held_by
    if watch is None or watch._ended:
        return
    if watch.expired:
        raise TimeoutError("the answer did not arrive in time")
    left = watch.left()
    sock.settimeout(left if left > 0 else _GRACE)


class _HeldSocket(socket.socket):
    """A socket the call's own connect code makes (`_held_connection`): its real close
    (`socket.close` once no `makefile` reader is left, so also the one `http.client` makes
    at an answer's end) lets go of the deadline first, and each read and write keeps to it."""

    _held_by: _CallDeadline | None = None

    def _real_close(self, *args: Any) -> None:
        _let_go(self)
        super()._real_close(*args)  # type: ignore[misc]

    def recv_into(self, *args: Any, **kwargs: Any) -> int:
        _keep_to(self)
        return super().recv_into(*args, **kwargs)

    def sendall(self, *args: Any, **kwargs: Any) -> None:
        _keep_to(self)
        super().sendall(*args, **kwargs)


class _HeldSSLSocket(ssl.SSLSocket):
    """The TLS socket over a `_HeldSocket` (the connection's own context makes it,
    `_HeldHTTPS.connect`), the same in its real close, its reads and its writes."""

    _held_by: _CallDeadline | None = None

    def _real_close(self) -> None:
        _let_go(self)
        super()._real_close()  # type: ignore[misc]

    def recv_into(self, *args: Any, **kwargs: Any) -> int:
        _keep_to(self)
        return super().recv_into(*args, **kwargs)

    def sendall(self, *args: Any, **kwargs: Any) -> None:
        _keep_to(self)
        super().sendall(*args, **kwargs)


_calling = threading.local()  # the `_CallDeadline` of the call this thread is making


def _watch() -> _CallDeadline | None:
    return getattr(_calling, "watch", None)


def _call_expired() -> bool:
    """Whether the deadline of the call this thread is making has fired."""
    watch = _watch()
    return watch is not None and watch.expired


@contextlib.contextmanager
def _deadline(end: float) -> Any:
    """The call inside it ends at `end` (time.monotonic), its connection shut then; what that
    breaks off surfaces as a TimeoutError, an OSError like a socket's own timeout, so it
    counts as no answer (`unreached`), whether the read raised or returned: a read the
    shutdown ended (a trailer loop or a body at its EOF) returns as if the answer were whole,
    and a body cut short is no JSON (`ValueError`). Expiry is asked after the body was read,
    before the deadline ends; the answers given to `closing` are closed after that. A
    refusal whose head came whole (`_answered`) is turned into a HubError inside, so it
    passes as an answer."""
    watch = _CallDeadline(end)
    outer = getattr(_calling, "watch", None)
    _calling.watch = watch
    watch.start()
    try:
        yield watch
        if watch.expired:
            raise TimeoutError("the answer did not arrive in time")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if watch.expired and not isinstance(exc, TimeoutError):
            raise TimeoutError("the answer did not arrive in time") from exc
        raise
    finally:
        watch.end_call()
        _calling.watch = outer
        for response in watch._closing:
            with contextlib.suppress(OSError):
                response.close()


def _held_connection(
    address: tuple[str, int], timeout: Any = None, source: Any = None
) -> socket.socket:
    """`socket.create_connection` with the call's deadline: the name resolved once, then each
    address tried in turn with only what is left of the call, its socket made inside the
    attempt (a family this host cannot open, such as IPv6 where it is off, moves on to the
    next address, as the hub's `smtp._connect` does) and held by the deadline before it
    connects; at the deadline, or with no time left, no further one is tried, and otherwise
    the last attempt's error is raised."""
    watch = _watch()
    if watch is None:
        return socket.create_connection(address, timeout, source)
    host, port = address
    failed: OSError | None = None
    for family, kind, proto, _, target in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        left = watch.left()
        if left <= 0 or watch.expired:
            raise TimeoutError("the answer did not arrive in time")
        if isinstance(timeout, (int, float)):
            left = min(left, timeout)
        try:
            sock = _HeldSocket(family, kind, proto)
        except OSError as error:
            failed = error
            continue
        sock._held_by = watch
        watch.hold(sock)
        try:
            sock.settimeout(left)
            if source:
                sock.bind(source)
            sock.connect(target)
        except OSError as error:
            failed = error
            sock.close()  # its real close lets go of it first
            continue
        return sock
    if watch.expired or watch.left() <= 0:
        raise TimeoutError("the answer did not arrive in time")
    raise failed or OSError(f"no address for {host}")


def _answered(response: http.client.HTTPResponse) -> http.client.HTTPResponse:
    """`getresponse`'s answer when its head came whole before the deadline: `http.client`
    takes an EOF for the end of the headers, so a head the deadline cut would pass as an
    answer (a refusal's status included). Past the deadline it is none: a TimeoutError."""
    if _call_expired():
        response.close()
        raise TimeoutError("the answer did not arrive in time")
    return response


class _HeldHTTP(http.client.HTTPConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _held_connection

    def getresponse(self) -> http.client.HTTPResponse:
        return _answered(super().getresponse())


class _HeldHTTPS(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _held_connection

    def connect(self) -> None:
        """`HTTPSConnection.connect` with the handshake deferred until the TLS socket is
        held, as the hub's `outbound._connect` does: wrapping hands the connection over to
        the TLS socket (the plain one is detached, not closed), so only the TLS object can
        shut it from then on."""
        watch = _watch()
        if watch is None:
            super().connect()
            return
        http.client.HTTPConnection.connect(self)  # the plain connection, held
        plain = self.sock
        name = self._tunnel_host or self.host  # type: ignore[attr-defined]
        # The connection's own context, made for it alone (`_HTTPSHandler` passes none): its
        # TLS socket is a `_HeldSSLSocket`, and TLS 1.2 is its floor, stated here rather than
        # left to the default (a configuration's higher floor is kept).
        context: ssl.SSLContext = self._context  # type: ignore[attr-defined]
        context.sslsocket_class = _HeldSSLSocket
        if context.minimum_version < ssl.TLSVersion.TLSv1_2:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        watch.release(plain)  # handed over to the TLS socket
        try:
            tls = context.wrap_socket(plain, server_hostname=name, do_handshake_on_connect=False)
        except BaseException:
            plain.close()
            self.sock = None
            raise
        tls._held_by = watch  # type: ignore[attr-defined]
        self.sock = tls
        watch.hold(tls)
        _keep_to(tls)  # the handshake, as a whole, within what is left
        tls.do_handshake()

    def getresponse(self) -> http.client.HTTPResponse:
        return _answered(super().getresponse())


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HeldHTTP, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HeldHTTPS, req)


def opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect, _HTTPHandler, _HTTPSHandler)


# The most the CLI reads of one answer's body. The hub's largest JSON answers (a contract of
# up to 4 MiB, escaped, inside a card or a page of events) stay well below it; a body past it
# is refused, not held. A download keeps its own limit (`Client.download`), an error envelope
# its own smaller one.
MAX_BODY = 32 * 1024 * 1024
MAX_ERROR_BODY = 64 * 1024
CHUNK = 64 * 1024


class TooLarge(Exception):
    """An answer's body is longer than the CLI reads (`MAX_BODY`)."""


def _socket(response: Any) -> Any:
    """The socket under an `http.client` answer as urllib hands it over (an `HTTPResponse`,
    or an `HTTPError` around one): its buffered reader's `SocketIO`. None for any other object
    and once the body was read to its end (`fp` is then None)."""
    layer = response
    for _ in range(4):  # HTTPError → HTTPResponse → BufferedReader → SocketIO
        if layer is None:
            return None
        sock = getattr(layer, "_sock", None)
        if sock is not None:
            return sock
        layer = getattr(layer, "raw", None) or getattr(layer, "fp", None)
    return None


def read_body(response: Any, end: float, cap: int, size: int = -1) -> bytes:
    """The body of `response`, at most `size` bytes (all of it for -1), within a total deadline
    and a byte cap, as the hub's own reads (`outbound._body`). A socket's timeout bounds one
    read only, so a hub or proxy that sends a byte now and then could hold a read for ever;
    here each read gets only what is left until `end` (time.monotonic), and a body past `cap`
    bytes raises TooLarge at the first byte beyond it. Past `end`: TimeoutError, an OSError
    like a socket's own timeout, so it counts as no answer (`unreached`).

    A chunked answer's framing is read inside `http.client`, in loops of its own between two
    of these reads: a chunk-size line with its extensions, and the trailer lines after the
    last chunk, which it reads without a count and discards. Every call to the hub reads its
    body inside its deadline (`_deadline`), whose one timer and held sockets bound those
    loops too; this function starts no timer of its own. A read the deadline ended, raised
    or returned as if whole (a trailer loop or a body at its EOF), is the TimeoutError. The
    trailers are discarded, so they hold no memory; the deadline is what bounds them."""
    try:
        data = _read_steps(response, end, cap, size)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # ValueError: `http.client` raises it for a chunk-size line cut short.
        if _call_expired() or time.monotonic() >= end:
            raise TimeoutError("the answer did not arrive in time") from exc
        raise
    if _call_expired():
        raise TimeoutError("the answer did not arrive in time")
    return data


def _read_steps(response: Any, end: float, cap: int, size: int) -> bytes:
    """`read_body`'s loop: one read at a time, each with what is left until `end`."""
    out = bytearray()
    step = getattr(response, "read1", None) or response.read
    while size < 0 or len(out) < size:
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("the answer did not arrive in time")
        sock = _socket(response)
        if sock is not None:
            sock.settimeout(left)
        want = CHUNK if size < 0 else min(CHUNK, size - len(out))
        chunk = step(min(want, cap + 1 - len(out)))
        if not chunk:
            # `read1` ends a body cut short before its Content-Length with no bytes, not with
            # the IncompleteRead `read()` raises: the answer broke off all the same.
            expected = getattr(response, "length", None)
            if isinstance(expected, int) and expected > 0:
                raise http.client.IncompleteRead(bytes(out), expected)
            break
        out += chunk
        if len(out) > cap:
            raise TooLarge(f"larger than {cap} bytes")
    return bytes(out)


class _Bounded:
    """An answer whose `read` keeps to a deadline and a cap (`read_body`); its status and
    headers are the answer's own."""

    def __init__(self, response: Any, end: float, cap: int) -> None:
        self._response = response
        self._end = end
        self._cap = cap
        self._taken = 0
        self.status = response.status
        self.headers = response.headers

    def read(self, size: int = -1) -> bytes:
        room = self._cap - self._taken
        data = read_body(self._response, self._end, room, size)
        self._taken += len(data)
        return data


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
    """A URL fit for a message: scheme, host, port and path; never userinfo or query, and
    never a link's token, which reads as `<token>`: the message may be pasted into a chat or
    a card, and the link works for whoever reads it. A path of one segment is masked as
    well, as a join host's link is the token alone (`https://join.example/<token>`), unless
    it is a route's word (`ROUTE_WORD`)."""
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


def hub_base(url: str) -> str:
    """Reduce a join or hub URL to the hub's base URL; refuse anything but HTTPS off loopback.

    Credentials travel over TLS only; plain HTTP is accepted for a hub on this machine.
    """
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port  # raises ValueError on a port that is not a number in range
    except ValueError:
        raise HubError(f"not a hub URL: {safe_url(url)}") from None
    if port == 0:
        raise HubError(f"not a hub URL: {safe_url(url)}")
    # Compared with None: an empty user or password (`https://@hub`, `https://:@hub`) is a
    # userinfo part all the same, and the stored URL never carries one.
    if parts.username is not None or parts.password is not None:
        raise HubError("refusing a URL with credentials in it")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise HubError(f"not a hub URL: {safe_url(url)}")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK_HOSTS:
        raise HubError(f"refusing plain HTTP to {parts.hostname}; the hub must be served over TLS")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", "")).rstrip("/")


DEFAULT_PORTS = {"https": 443, "http": 80}


def origin(url: str) -> tuple[str, str, int]:
    """The origin of a hub URL as `hub_base` accepts it: scheme, host and port, the port filled
    in with the scheme's default, so `https://Hub.example:443/x` and `https://hub.example` are
    one origin. The path is not part of it, as `hub_base` drops it. The host is an IP literal
    in its one canonical spelling (`[2001:0DB8::0:1]` is `2001:db8::1`), or a name as `_host`
    compares it (lowercase, IDNA, one trailing dot dropped). A name with a trailing dot that
    reads as an address after the dot is dropped (`127.0.0.1.`) keeps its dot: a name, never
    that address. Only the comparison uses this form; a stored URL stays as it was given."""
    base = hub_base(url)
    parts = urllib.parse.urlsplit(base)
    port = parts.port or DEFAULT_PORTS[parts.scheme]
    raw = parts.hostname or ""
    if _is_ip(raw):  # checked before `_host` drops a trailing dot
        return parts.scheme, str(ipaddress.ip_address(raw)), port
    host = _host(base)
    if host is None:
        raise HubError(f"not a hub URL: {safe_url(url)}")
    return parts.scheme, f"{host}." if _is_ip(host) else host, port


def _is_ip(host: str) -> bool:
    """An IP literal as `ipaddress` reads it, nothing a resolver would make of a name."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def same_origin(a: str, b: str) -> bool:
    """Whether two hub URLs name the same origin (`origin`)."""
    return origin(a) == origin(b)


def shown_origin(url: str) -> str:
    """A hub URL's origin as one prints it: `scheme://host`, an IPv6 host in brackets, the
    port only when it is not the scheme's default. The same form for every URL it is given,
    so two origins side by side differ only where they differ."""
    scheme, host, port = origin(url)
    shown = f"[{host}]" if ":" in host else host
    suffix = "" if port == DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{shown}{suffix}"


def join_target(url: str) -> str:
    """Where `maity join` sends the exchange, from the URL's shape (docs/api.md §13): a
    `/join/<token>` or `/api/v1/join/<token>` URL → `POST /api/v1/join/<token>` on that host; a
    URL whose path is one segment (a join host, §1.1) → `POST` to that same URL. The old
    `/j/<token>` shape is refused here: no hub has served it since the legacy routes went."""
    base = hub_base(url)
    path = urllib.parse.urlsplit(url.strip()).path.rstrip("/")
    for prefix in ("/join/", f"{API}/join/"):
        token = path[len(prefix) :]
        if path.startswith(prefix) and token and "/" not in token:
            return f"{base}{API}/join/{segment(urllib.parse.unquote(token))}"
    token = path[1:]
    if token and "/" not in token and token not in ("j", "join", "r", "api"):  # a truncated hub URL
        return f"{base}/{segment(urllib.parse.unquote(token))}"
    raise HubError(
        f"not a join URL (expected https://<hub>/join/<token> or https://<join host>/<token>): "
        f"{safe_url(url)}"
    )


def accept_hub(given: str, header: str | None) -> str:
    """The hub's base URL after an exchange: the `Maity-Hub` header (the URL the command was
    given when it is missing), only under the transport rule and only on the host of the
    given URL or that host's parent domain (§13). Anything else is refused before the
    command keeps anything."""
    base = hub_base(given)
    if not header:
        return base
    try:
        claimed = hub_base(header)
    except HubError as exc:
        raise HubError(
            f"the exchange named a hub URL the CLI refuses ({exc}); nothing was stored. The "
            "code is used: ask for a new one"
        ) from None
    host, other = _host(base), _host(claimed)
    if (
        other is None
        or host is None
        or not (other == host or (not _is_address(other) and other == _parent(host)))
    ):
        raise HubError(
            f"the exchange on {host} named {safe_url(claimed)} as the hub, which is neither "
            "that host nor its parent domain; nothing was stored. The code is used: ask for a "
            "new one"
        )
    # Stored the way it is compared: lowercase, IDNA-encoded, no trailing dot.
    parts = urllib.parse.urlsplit(claimed)
    shown = f"[{other}]" if ":" in other else other
    return f"{parts.scheme}://{shown}" + (f":{parts.port}" if parts.port else "")


def _host(url: str) -> str | None:
    """The URL's host for comparison: lowercased, one trailing dot dropped, IDNA-encoded (so
    `。` and the other full stops split labels the way DNS does). None when it cannot be."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if host.endswith("."):
        host = host[:-1]
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        encoded = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    return encoded if encoded and ".." not in encoded and not encoded.endswith(".") else None


def _is_address(host: str) -> bool:
    """An IP literal, or a name the resolver would read as one (`0.0.1`, `0x7f.1`): no
    top-level domain is numeric."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        last = host.rsplit(".", 1)[-1]
        return last.isdigit() or last.startswith("0x")


def _parent(host: str) -> str | None:
    """The direct parent domain while it still has two labels; None for an address."""
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    parent = host.split(".", 1)[1] if "." in host else ""
    return parent if "." in parent else None


# One path segment, percent-encoded the way the canonical string expects it: the one encoder
# the query's canonical form uses too.
segment = sign.encode


def _error_from(exc: urllib.error.HTTPError, what: str, end: float | None = None) -> HubError:
    """`end`: the call's deadline (time.monotonic); the error envelope is read within it, at
    most MAX_ERROR_BODY bytes (`read_body`). A longer or slower body leaves the status to
    speak for itself. `exc` is closed once read, however the read ended."""
    code = exc.headers.get("Maity-Error") if exc.headers else None
    message = f"{exc.code} {exc.reason}"
    details: dict[str, Any] = {}
    if end is None:
        end = time.monotonic() + 30.0
    try:
        envelope = json.loads(read_body(exc, end, MAX_ERROR_BODY) or b"{}")
        error = envelope.get("error") if isinstance(envelope, dict) else None
        error = error if isinstance(error, dict) else {}  # a proxy's `"error": "text"` too
        code = error.get("code", code)
        message = error.get("message", message)
        details = error.get("details") or {}
    except (ValueError, OSError, http.client.HTTPException, TooLarge):
        pass  # a body cut short (IncompleteRead) leaves the status to speak for itself
    finally:
        if exc.fp is not None:
            with contextlib.suppress(OSError):
                exc.close()
    details = details if isinstance(details, dict) else {}
    # The hub's words reach a terminal: one line each, every escape shown, never acted on.
    if isinstance(code, str):
        code = textsafe.inline(code)
    text = f"{what}: {textsafe.inline(code or 'error')}: {textsafe.inline(message)}"
    if code == "invalid":
        text += _field_reasons(details.get("fields"))
        text += _ambiguous(details.get("mentions"))
    for key, label in (("reason", "reason"), ("scope", "needs")):
        value = details.get(key)  # a code, never a value echoed back (`_field_reasons`)
        if isinstance(value, str) and _TOKEN.fullmatch(value):
            text += f"\n  {label}: {value}"
    # The one place a hub answer becomes a HubError: a `code` that is no string (a proxy's
    # `409`, `[]`, `{}`) is shown in the text but kept as no code, so every reader of
    # `HubError.code` (comparisons, dict lookups, `fullmatch`) gets a string or None.
    err = HubError(text, code=code if isinstance(code, str) else None, status=exc.code)
    err.details = details
    retry_after = exc.headers.get("Retry-After") if exc.headers else None
    if retry_after and retry_after.strip().isdigit():
        err.retry_after = float(retry_after.strip())
    return err


# A code of the hub's (a reason, a scope) or a field's name; the whole string (`fullmatch`):
# with `match`, the `$` also took one that ends in a newline.
_TOKEN = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


def _ambiguous(mentions: Any) -> str:
    """`details.mentions` of an `ambiguous_mention` refusal (§8.6), the name as written → the
    members it could mean, as one line each, in the hub's order, and the way out. The name as
    written is a short handle or, for a long form that found several, `owner/handle`; a
    member it could mean is an agent's current global name or a person's current handle, who
    has no long form. Only strings of these two shapes are printed, like `_field_reasons`;
    never an instance's `…#id` (§8.6), although a mention itself may carry one. The whole
    string each time (`fullmatch`): one that ends in a newline is not printed."""
    if not isinstance(mentions, dict):
        return ""
    lines = []
    person = False
    for written, names in mentions.items():
        if not (isinstance(written, str) and _member_name(written) and isinstance(names, list)):
            continue
        shown = [n for n in names if isinstance(n, str) and _member_name(n)]
        if shown:
            person = person or any("/" not in n for n in shown)
            lines.append(f"\n  @{written} could mean: {', '.join(f'@{n}' for n in shown)}")
    if person:
        lines.append(
            "\n  write the long form @owner/handle for an agent, the handle shown here for a person"
        )
    elif lines:
        lines.append("\n  write the long form @owner/handle for the member you mean")
    return "".join(lines)


def _member_name(value: str) -> bool:
    """A bare handle or an agent's global name `owner/handle`, the whole string. A bare handle
    may be a person's, so it takes a person's bound as read (`OWNER`, 2 to 63 characters); in
    a global name the owner part has that bound and the agent's handle the hub's 2 to 31.
    The same check for a key and for a value: this is display only, and the hub cannot send
    the other combinations (a person under a long form)."""
    return bool(OWNER.fullmatch(value) or GLOBAL_NAME.fullmatch(value))


def _field_reasons(fields: Any) -> str:
    """`details.fields` of an `invalid` answer as `field: reason` lines.

    Only field names and reason codes are printed. The hub's reasons are codes such as
    `not_a_member`; anything that is not shaped like one could be a value echoed back and is
    replaced, so no value reaches the agent's context through an error message.
    """
    if not isinstance(fields, dict):
        return ""
    lines = []
    for name, reason in fields.items():
        name = name if _TOKEN.fullmatch(str(name)) else "(field)"
        if not (isinstance(reason, str) and _TOKEN.fullmatch(reason)):
            reason = "(reason not shown)"
        lines.append(f"\n  {name}: {reason}")
    return "".join(lines)


def _json_strings(body: bytes) -> list[str]:
    """The keys and string values of `body` read as JSON; none when it is no JSON.

    Decoded as the hub's parser decodes a body (`json.loads` on bytes: a UTF-8 BOM, UTF-16
    and UTF-32 in either byte order), so no body the hub reads as JSON skips this check."""
    try:
        text = body.decode(json.detect_encoding(body))
    except (UnicodeDecodeError, LookupError):
        return []
    if text.lstrip()[:1] not in ("{", "[", '"'):
        return []
    try:
        stack: list[Any] = [json.loads(text)]
    except (ValueError, RecursionError):
        return []
    strings: list[str] = []
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            strings.append(value)
        elif isinstance(value, dict):
            stack.extend(value.keys())
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return strings


def _guard_payload(body: bytes, query: str, path: str = "") -> None:
    """Refuse locally what the hub would refuse and, for a real credential, revoke it for.

    The path counts too: an id typed by the agent lands there, and the hub logs it and echoes
    it back in its errors.
    """
    text = body.decode("utf-8", errors="replace")
    # The strings a JSON body decodes to as well, as the hub reads them: no escape hides one.
    parts = (text, *_json_strings(body), urllib.parse.unquote(query))
    if any(sign.contains_credential(p) for p in (*parts, urllib.parse.unquote(path))):
        raise HubError(
            "refusing to send: the request contains a string in the credential format "
            "(mty1.<id>.<secret>); remove it — the hub would revoke a real one"
        )


def get_text(url: str, timeout: float = 30.0) -> str:
    """GET `url`, which callers build from `hub_base()`, so its scheme is http(s) only."""
    headers = {"Accept": "text/markdown, text/plain", "User-Agent": CLIENT}
    request = urllib.request.Request(url, headers=headers)  # noqa: S310
    end = time.monotonic() + timeout
    try:
        # The deadline is asked after the body was read and ends before the answer is closed
        # (`closing`): a body the deadline cut at an EOF is no text. A refusal's envelope is
        # read within the same deadline.
        with _deadline(end) as watch:
            try:
                response = watch.closing(opener().open(request, timeout=timeout))
            except urllib.error.HTTPError as exc:
                raise _error_from(exc, safe_url(url), end) from exc
            body = read_body(response, end, MAX_BODY)
        return _decode(body, response.headers, safe_url(url))
    except TooLarge as exc:
        raise too_large(safe_url(url)) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise unreached(safe_url(url), exc) from exc


def too_large(where: str) -> HubError:
    """An answer whose body is past MAX_BODY: refused, not read to its end."""
    return HubError(f"the answer from {where} is larger than {MAX_BODY} bytes; not read")


def _charset(headers: Message, where: str) -> str:
    """The text encoding an answer's Content-Type names, utf-8 when it names none. One Python
    does not know is refused with an error, not a LookupError out of `decode`
    (tsk-ax5wn8f3mjfs), and so is a codec Python knows that is no text encoding (base64,
    rot13, zlib: `bytes.decode` refuses those with a LookupError too)."""
    charset = headers.get_content_charset() or "utf-8"
    try:
        known = getattr(codecs.lookup(charset), "_is_text_encoding", True)
    except LookupError:
        known = False
    if not known:
        raise _unknown_charset(where, charset)
    return charset


def _unknown_charset(where: str, charset: str) -> HubError:
    return HubError(
        f"the answer from {where} names an unknown charset ({textsafe.inline(charset)})"
    )


def _decode(body: bytes, headers: Message, where: str) -> str:
    """A text answer's body as text, in the charset it names (`_charset`). A text encoding
    whose decode still fails is refused the same way: idna refuses `errors="replace"` and
    undefined refuses any decode, both with a UnicodeError (tsk-ax5wn8f3mjfs)."""
    charset = _charset(headers, where)
    try:
        return body.decode(charset, errors="replace")
    except (LookupError, UnicodeError) as exc:
        raise _unknown_charset(where, charset) from exc


def unreached(where: str, exc: OSError | http.client.HTTPException) -> HubError:
    """No answer came through, at each of the three places a connection is opened
    (`get_text`, `_exchange`, `Client._send`; an `HTTPError` is an answer and never comes
    here). An `OSError` (`URLError`, a timeout, a refused or reset connection, an SSL EOF,
    and `RemoteDisconnected`, which is both) is "cannot reach"; any other `HTTPException` is
    an answer that broke off (a status line, headers or a body cut short: BadStatusLine,
    IncompleteRead), a lost connection like any other. Either has no status and no code, so
    `wait` retries it and every other command fails once with this line, and `unreached` is
    set, so the machine line says `network` for both (`error_code`)."""
    if isinstance(exc, OSError):
        err = HubError(f"cannot reach {where}: {getattr(exc, 'reason', exc)}")
    else:
        err = HubError(f"{where} broke off its answer ({textsafe.inline(type(exc).__name__)})")
    err.unreached = True
    return err


@dataclass(frozen=True)
class JoinResult:
    credential: Secret
    credential_id: str | None
    member_id: str | None
    project: str | None
    hub: str | None
    instance: str  # `Maity-Instance` (§6.17)


def _exchange(
    url: str, code: str, what: str, timeout: float, client: str = CLIENT
) -> tuple[Secret, Message]:
    """POST a single-use code to an exchange whose answer body is a credential and nothing
    else (§3.3, §15.2). The body is checked for the credential format and handed back as a
    `Secret`; it is never decoded into anything that could be printed, and an error body is
    never mistaken for it."""
    body = json.dumps({"code": code, "client": client}).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": CLIENT}
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)  # noqa: S310
    end = time.monotonic() + timeout
    try:
        with _deadline(end) as watch:  # ended before the answer is closed (`closing`)
            try:
                response = watch.closing(opener().open(request, timeout=timeout))
            except urllib.error.HTTPError as exc:
                raise _error_from(exc, what, end) from exc
            # A credential is a short line: the error envelope's cap is ample for it.
            raw = read_body(response, end, MAX_ERROR_BODY)
            facts: Message = response.headers
    except TooLarge as exc:
        raise HubError(
            f"the {what} exchange answered with something that is not a credential"
        ) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise unreached(safe_url(url), exc) from exc
    value = raw.decode("utf-8", errors="replace").strip()
    if not sign.is_credential(value):
        raise HubError(f"the {what} exchange answered with something that is not a credential")
    return Secret(value), facts


# What an id or a project's name in an exchange's headers may look like (§3.3, §15.2). The CLI
# stores and prints them and never parses them (§1.1), so the shape is a bounded token, not an
# id's exact form: a value of any other shape is dropped (None), never an error, since the
# single-use code is spent by then and the credential must be kept (tsk-ax5wn8f3mjfs).
HEADER_ID = re.compile(r"[a-z]{2,8}-[0-9a-z][0-9a-z-]{0,63}", re.ASCII)
# A project's full name `<owner>/<slug>` (§6.25), which the hub sends, or a slug alone.
HEADER_PROJECT = re.compile(rf"(?:{OWNER_TEXT}/)?{SLUG_TEXT}", re.ASCII)


def _header_id(facts: Message, name: str) -> str | None:
    value = facts.get(name)
    return value if isinstance(value, str) and HEADER_ID.fullmatch(value) else None


def _header_project(facts: Message, name: str) -> str | None:
    value = facts.get(name)
    return value if isinstance(value, str) and HEADER_PROJECT.fullmatch(value) else None


def exchange(url: str, code: str, timeout: float = 30.0, client: str = CLIENT) -> JoinResult:
    """The join exchange (§3.3) at `url`, from `join_target()`."""
    credential, facts = _exchange(url, code, "join", timeout, client)
    return JoinResult(
        credential=credential,
        credential_id=_header_id(facts, "Maity-Credential-Id"),
        member_id=_header_id(facts, "Maity-Member-Id"),
        project=_header_project(facts, "Maity-Project"),
        hub=facts.get("Maity-Hub"),
        # Never a HubError here: the code is spent, so a missing header reaches the caller as
        # "" and `_instance_dir` refuses it with the credential rescued.
        instance=facts.get("Maity-Instance", ""),
    )


def pair_token(url: str) -> str:
    """The token from `https://<hub>/r/<token>` or `https://<hub>/api/v1/runners/pair/<token>`."""
    path = urllib.parse.urlsplit(url.strip()).path.rstrip("/")
    for prefix in ("/r/", f"{API}/runners/pair/"):
        if path.startswith(prefix) and "/" not in path[len(prefix) :] and path[len(prefix) :]:
            return urllib.parse.unquote(path[len(prefix) :])
    raise HubError(f"not a pairing URL (expected /r/<token>): {safe_url(url)}")


@dataclass(frozen=True)
class PairResult:
    credential: Secret
    credential_id: str | None
    runner_id: str | None
    attached: list[str]
    hub: str | None


def pair_exchange(base: str, token: str, code: str, timeout: float = 30.0) -> PairResult:
    """POST /runners/pair/{token} (§15.2): the runner's credential, and the projects attached."""
    url = f"{base}{API}/runners/pair/{segment(token)}"
    credential, facts = _exchange(url, code, "pairing", timeout)
    named = (s.strip() for s in (facts.get("Maity-Attached") or "").split(","))
    attached = [name for name in named if HEADER_PROJECT.fullmatch(name)]
    return PairResult(
        credential=credential,
        credential_id=_header_id(facts, "Maity-Credential-Id"),
        runner_id=_header_id(facts, "Maity-Runner-Id"),
        attached=attached,
        hub=facts.get("Maity-Hub"),
    )


def _parse_server_time(value: object) -> float | None:
    at = parse_stamp(value)
    return None if at is None else at.timestamp()


@dataclass
class Client:
    """Signed requests to one hub with one credential (§2.2). Every POST and PATCH that is not
    exempt carries an `Idempotency-Key`, reused when the same call is retried. `on_request`
    goes as the signed `Maity-On-Request` header on every call that writes (§2.3): reads need
    no go, and a proxy's go names one write."""

    base: str
    key: sign.SigningKey
    on_request: str | None = None
    # A bridge acting for an agent it serves (`maity --for`, §2.3): `Maity-For` on every call.
    for_member: str | None = None
    # A handle given to `--for`, resolved as the bridge itself on the first call that needs it,
    # so a call under `/me` is refused before anything is sent, the lookup included (§13).
    for_resolve: Callable[[], str] | None = None
    # Set with `--for` whatever the resolution does, so the `/me` refusal never hangs on it.
    for_given: bool = False
    clock_offset: float = 0.0
    timeout: float = 30.0
    _opener: urllib.request.OpenerDirector = field(default_factory=opener, repr=False)

    def served(self) -> str | None:
        """The agent `Maity-For` names, resolving a handle first; None without `--for`."""
        if self.for_resolve is not None:
            resolve, self.for_resolve = self.for_resolve, None  # its own lookup goes plain
            try:
                self.for_member = resolve()
            except BaseException:
                # Kept for the next call: a lookup that failed never lets a later call of the
                # same process go out as the bridge itself (fails closed).
                self.for_resolve = resolve
                raise
        return self.for_member

    def call(
        self,
        method: str,
        path: str,
        query: Sequence[tuple[str, str]] = (),
        body: Any = None,
        timeout: float | None = None,
        raw: bytes | None = None,
        content_type: str | None = None,
        text: bool = False,
        with_status: bool = False,
    ) -> Any:
        """Send one request; return the decoded JSON body. `path` is relative to /api/v1.
        `raw` sends those bytes as the body, as `content_type` (an image upload), instead of
        `body` as JSON; they are signed the same way. `text` takes an answer that is not JSON
        (a route that answers Markdown) as a `Text` instead of refusing it. `with_status`
        returns `(status, body)` for a caller whose meaning depends on the success status (a
        claim's `202`, docs/api.md §6.5)."""
        method = method.upper()
        if not path.startswith("/"):
            raise HubError(f"path must start with '/': {path!r}")
        if "#" in path:
            raise HubError(f"a path has no fragment: {path!r}")
        path, _, inline_query = path.partition("?")
        if inline_query:
            # `/events?after=28` is signed with the pairs in the canonical query, as --query
            # would put them, not with the `?` inside the signed path (§2.2).
            query = [*urllib.parse.parse_qsl(inline_query, keep_blank_values=True), *query]
        full_path = path if path.startswith(f"{API}/") else f"{API}{path}"
        acting_for = self.for_given or self.for_member is not None
        if acting_for and (full_path == f"{API}/me" or full_path.startswith(f"{API}/me/")):
            # Before anything is sent: a bridge acts for an agent on project routes only (§13).
            raise ForRefused(
                "--for applies to project commands; this command calls /me, which is the "
                "bridge's own: run it without --for"
            )
        self.served()
        query_string = sign.canonical_query(query)
        if raw is not None:
            data = raw
        else:
            data = b"" if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        _guard_payload(data, query_string, path)
        headers = {"User-Agent": CLIENT, "Accept": "application/json"}
        if raw is not None:
            headers["Content-Type"] = content_type or "application/octet-stream"
        elif body is not None:
            headers["Content-Type"] = "application/json"
        # An upload's PUT carries one too (§6.10): a repeat with the same key replays.
        uploads = method == "PUT" and raw is not None
        if (method in ("POST", "PATCH") or uploads) and not any(p in path for p in NO_IDEMPOTENCY):
            headers["Idempotency-Key"] = uuid.uuid4().hex
        url = f"{self.base}{full_path}" + (f"?{query_string}" if query_string else "")
        send = data if body is not None or raw is not None else None
        read = _json_or_text if text else _json
        handle = (lambda response: (response.status, read(response))) if with_status else read
        try:
            return self._send(
                method,
                url,
                full_path,
                query_string,
                data,
                send,
                headers,
                timeout,
                handle,
            )
        except ValueError as exc:
            raise HubError(f"{method} {full_path}: the hub answered with invalid JSON") from exc

    def download(self, path: str, sink: Callable[[bytes], None], limit: int) -> int:
        """GET `path` and hand the body to `sink` in chunks, at most `limit` bytes and one more,
        so an answer longer than promised shows as longer without being read to its end.
        Returns the number of bytes handed over. Nothing of the body is decoded or kept."""
        if not path.startswith("/") or "?" in path or "#" in path:
            raise HubError(f"not a plain path: {path!r}")
        full_path = f"{API}{path}"
        _guard_payload(b"", "", path)
        headers = {"User-Agent": CLIENT, "Accept": "*/*"}

        def stream(response: Any) -> int:
            total = 0
            while total <= limit:
                chunk = response.read(min(CHUNK, limit + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                try:
                    sink(chunk)
                except OSError as exc:  # the local side failed, not the hub: never "cannot reach"
                    raise _SinkFailed(exc) from exc
            return total

        url = f"{self.base}{full_path}"
        try:
            # `stream` itself stops one byte past `limit`: the cap is never what ends it.
            return int(
                self._send("GET", url, full_path, "", b"", None, headers, None, stream, limit + 1)
            )
        except _SinkFailed as failed:
            raise failed.error from None

    def _send(
        self,
        method: str,
        url: str,
        full_path: str,
        query_string: str,
        data: bytes,
        send: bytes | None,
        headers: dict[str, str],
        timeout: float | None,
        handle: Callable[[Any], Any],
        cap: int | None = None,
    ) -> Any:
        """Sign and send one request, once more after a clock correction (§2.2), and a `GET`
        once more after `nonce_reused`; `handle` reads the successful response. A repeat gets
        only what is left of the timeout, so a caller's deadline holds across the attempts.
        The timeout is the whole call's: `handle` reads the body within it and at most `cap`
        bytes of it (`read_body`), so a hub that trickles its answer cannot hold the call past
        it, and one that sends more than `cap` is refused, not read to its end. An error
        envelope is read within it too, at most MAX_ERROR_BODY bytes.

        A 401 `nonce_reused` for a nonce made for this one attempt usually means the request
        reached the hub twice: something between (a proxy re-sending after its upstream broke)
        delivered a copy, and the hub refused the second (tsk-tsqzj6snvgpa). The hub refuses it
        while authenticating, before the route runs, and rolls that transaction back, so the
        refused attempt did nothing. A `GET` is then signed again with a new nonce and sent once
        more: it is one more read, as `maity wait` makes with the same cursor after a 5xx, and
        what the events read writes (the acknowledged cursor, which only moves forward, and a
        chat message's first delivery) comes out the same when it is read again. A write is
        never sent again on it: the delivery the hub accepted may have done it already. A real
        replay by someone else gets the same answer. Only status 401 with that code triggers
        this retry: no other response does (that code on another status, another 401). The
        separate `timestamp_skew` retry above is unchanged."""
        limit = timeout or self.timeout
        end = time.monotonic() + limit
        skew_retried = nonce_retried = False
        while True:
            stamp = int(time.time() + self.clock_offset)
            on_request = self.on_request if method != "GET" else None
            signed = sign.sign_headers(
                self.key, method, full_path, query_string, data, stamp, on_request, self.for_member
            )
            request = urllib.request.Request(url, data=send, method=method)  # noqa: S310
            for name, value in {**headers, **signed}.items():
                request.add_header(name, value)
            try:
                # One deadline over the connection, the status line, the headers and the body
                # (a refusal's envelope too), ended before the answer is closed (`closing`); a
                # body it cut is no answer, whether the read returned or the JSON broke off
                # (`_deadline`).
                with _deadline(end) as watch:
                    try:
                        response = watch.closing(self._opener.open(request, timeout=limit))
                    except urllib.error.HTTPError as exc:
                        raise _error_from(exc, f"{method} {full_path}", end) from exc
                    answer = handle(_Bounded(response, end, MAX_BODY if cap is None else cap))
                return answer
            except TooLarge as exc:
                raise too_large(f"{method} {full_path}") from exc
            except HubError as err:
                # A refusal (or a text answer `handle` refused): only the two codes below are
                # tried again, and neither is set on anything but the hub's envelope.
                server = _parse_server_time(err.details.get("server_time"))
                if err.code == "timestamp_skew" and not skew_retried and server is not None:
                    skew_retried = True
                    self.clock_offset = server - time.time()
                    limit = end - time.monotonic()
                    if limit > 0:
                        continue
                if (
                    err.status == 401
                    and err.code == "nonce_reused"
                    and method == "GET"
                    and not nonce_retried
                ):
                    nonce_retried = True
                    limit = end - time.monotonic()
                    if limit > 0:
                        continue
                raise
            except (OSError, http.client.HTTPException) as exc:
                raise unreached(self.base, exc) from exc


class _SinkFailed(Exception):
    def __init__(self, error: OSError) -> None:
        self.error = error


def _json(response: Any) -> Any:
    answer: bytes = response.read()
    return json.loads(answer) if answer else None


@dataclass(frozen=True)
class Text:
    """An answer the hub sent as text, not JSON (`call(..., text=True)`)."""

    body: str
    content_type: str


def _json_or_text(response: Any) -> Any:
    answer: bytes = response.read()
    if not answer:
        return None  # a 204 has no type; `get_content_type` would call it text/plain
    kind = response.headers.get_content_type()
    if kind == "application/json" or kind.endswith("+json"):
        return json.loads(answer)
    return Text(_decode(answer, response.headers, "the hub"), kind)
