"""Every read the hub makes on its own, under one transport rule (docs/api.md §11.1).

- `https` on port 443, the TLS certificate verified against the host name;
- one fixed host per read: redirects are followed only to `https` on the same host and
  port, at most `MAX_REDIRECTS` times, and any other redirect ends the read;
- the host is resolved once, every resolved address must be globally routable, and the
  connection goes to the address that was checked, so a second resolution cannot point the
  read somewhere else;
- `TIMEOUT` seconds from connect to last byte, and the body capped at `cap` decoded bytes;
- a failure is a reason code (`Refused.reason`), never the upstream's body or error text.

A caller that holds a token passes it in `headers` and only for a host it chose; this
module adds nothing but `User-Agent: maity-hub`. The probe's reads (forge.py) go only to the
forge's fixed API host, which satisfies the rule as it is; this module is for the reads whose
host comes from data or from the forge's answers.
"""

from __future__ import annotations

import contextlib
import dataclasses
import http.client
import ipaddress
import math
import socket
import ssl
import threading
import time
import urllib.parse
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

PORT = 443
TIMEOUT = 10.0
MAX_REDIRECTS = 3
USER_AGENT = "maity-hub"
CHUNK = 64 * 1024

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
# The low 32 bits of these are an IPv4 address: IPv4-compatible (::/96, deprecated) and
# IPv4-translated (RFC 2765). `ipaddress` unwraps neither.
_WRAPPED_V4 = (ipaddress.ip_network("::/96"), ipaddress.ip_network("::ffff:0:0:0/96"))
_SITE_LOCAL = ipaddress.ip_network("fec0::/10")  # deprecated, still local, and `is_global`


class Refused(Exception):
    """The read did not produce an answer. `reason` is one of `address_refused`,
    `redirect_refused`, `timeout`, `http_status` (with `status`), `too_large`,
    `unavailable` (connect, TLS or protocol failure) or `url_invalid`. `same_host`: a
    `redirect_refused` for a redirect to `https` on the same host and port, refused only
    because no more redirects were allowed; one elsewhere, to another scheme or port, or
    without a `Location` has it False. `answered`: the status and headers (names in lower
    case) of an answer whose body was then refused (`too_large`, `timeout`, `unavailable`),
    so a caller still sees what the head said, a rate limit above all; None when no head
    came."""

    def __init__(
        self,
        reason: str,
        status: int | None = None,
        *,
        same_host: bool = False,
        answered: tuple[int, Mapping[str, str]] | None = None,
        undecodable: bool = False,
    ) -> None:
        super().__init__(reason if status is None else f"{reason} {status}")
        self.reason = reason
        self.status = status
        self.same_host = same_host
        self.answered = answered
        # An `unavailable` whose body came but cannot be read as asked (a content coding the
        # hub did not ask for, a compressed stream that does not decode): this answer's own
        # fault, never the transfer being cut or the server not answering.
        self.undecodable = undecodable


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str] = field(repr=False)
    body: bytes = field(repr=False)
    # The host resolved to an address only `operator_reachable` allows, so the read went
    # through only because the caller named the host as the operator's (`operator_host`).
    operator_network: bool = False


def _embedded(ip: IPAddress) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 address carries: mapped, 6to4, NAT64 or Teredo."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return None
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if any(ip in net for net in (*_NAT64, *_WRAPPED_V4)):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def routable(ip: IPAddress) -> bool:
    """Globally routable, and so is every IPv4 address it wraps. Python's `is_global`
    counts multicast and the NAT64 prefix as global; neither may be read from."""
    if not ip.is_global or ip.is_multicast or ip in _SITE_LOCAL:
        return False
    inner = _embedded(ip)
    return inner is None or routable(inner)


# §11.1, §17.4.1: where a host the operator names may be read beside a global address: the
# private ranges (RFC 1918), the shared address space (RFC 6598) and unique local IPv6
# (RFC 4193). Loopback, unspecified, link-local, multicast and every other special range are
# in none of them, so they stay refused.
OPERATOR_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)


def operator_reachable(ip: IPAddress) -> bool:
    """Globally routable (`routable`), or in one of `OPERATOR_NETWORKS`: where a host the
    operator named may be read (§17.4.1). An IPv6 address that wraps an IPv4 one counts only
    as an IPv4-mapped address of such an IPv4 address; 6to4, Teredo and NAT64 send the read
    through a relay, so they count only when `routable` says so."""
    if routable(ip):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return operator_reachable(ip.ipv4_mapped)
    if _embedded(ip) is not None:
        return False
    return any(ip.version == net.version and ip in net for net in OPERATOR_NETWORKS)


def _resolve(host: str) -> list[IPAddress]:
    try:
        infos = socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise Refused("unavailable") from None
    found: list[IPAddress] = []
    for _family, _type, _proto, _name, sockaddr in infos:
        ip = ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0])
        if ip not in found:
            found.append(ip)
    if not found:
        raise Refused("unavailable")
    return found


# At most this many resolutions under a read's `timeout` run at once in a process. A lookup
# that hangs past its read's deadline keeps its slot until the system's resolver gives up, so
# hanging lookups cannot pile up threads without bound: a read that finds every slot taken
# waits for one within its own deadline and is a `timeout` after it.
RESOLVER_THREADS = 8
_resolving = threading.BoundedSemaphore(RESOLVER_THREADS)


def _resolve_by(host: str, deadline: float) -> list[IPAddress]:
    """`resolver(host)` in a daemon thread, waited for until `deadline` (`time.monotonic()`):
    its addresses, the error it raised, or `Refused("timeout")` when the time ran out first.
    A thread left behind ends with its lookup and only frees its slot."""
    left = deadline - time.monotonic()
    if left <= 0 or not _resolving.acquire(timeout=left):
        raise Refused("timeout")
    lookup = resolver
    done = threading.Event()
    found: list[list[IPAddress]] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            found.append(lookup(host))
        except BaseException as error:  # handed to the waiting read, or dropped with it
            failed.append(error)
        finally:
            _resolving.release()
            done.set()

    try:
        threading.Thread(target=run, name="outbound-resolve", daemon=True).start()
    except BaseException:
        _resolving.release()
        raise
    if not done.wait(max(deadline - time.monotonic(), 0.0)):
        raise Refused("timeout")
    if failed:
        raise failed[0]
    return found[0]


def _shut(sock: Any) -> None:
    """Shuts the connection under `sock` for both directions, which wakes a recv or a
    handshake blocked on it in the reading thread. A TLS socket is shut through the plain
    socket's shutdown: `SSLSocket.shutdown` drops the TLS object (`_sslobj = None`) that the
    reading thread is using, and a recv that then finds it gone reads the raw TLS records
    as if they were the answer. The descriptor is never closed here: only the reading
    thread closes its sockets, so a descriptor number the system has given to another
    connection meanwhile is never touched."""
    with contextlib.suppress(OSError):
        if isinstance(sock, socket.socket):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        else:  # a test's fake socket
            sock.shutdown(socket.SHUT_RDWR)


class _Watch:
    """The deadline of one request of a read (`_one`), kept by a timer thread. The reading
    thread holds every socket it may block on (`hold`): the TLS socket before its
    handshake, the connection's socket once it stands. Holding, the deadline and the end
    of the request take one lock, so a socket held after the deadline is shut as it is
    held, never missed between the handshake and the connection taking it, and nothing is
    shut once the reading thread has ended the request (`end`) and closes the sockets."""

    def __init__(self, deadline: float) -> None:
        self.deadline = deadline
        self.expired = False
        self._lock = threading.Lock()
        self._socks: list[Any] = []
        self._ended = False
        self._timer = threading.Timer(max(deadline - time.monotonic(), 0.0), self.expire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def hold(self, sock: Any) -> None:
        with self._lock:
            if self._ended:
                return
            if not any(held is sock for held in self._socks):
                self._socks.append(sock)
            if self.expired:
                _shut(sock)

    def release(self, sock: Any) -> None:
        """The reading thread is about to close `sock`: the timer may no longer shut it."""
        with self._lock:
            self._socks = [held for held in self._socks if held is not sock]

    def expire(self) -> None:
        with self._lock:
            if self._ended:
                return
            self.expired = True
            for sock in self._socks:
                _shut(sock)

    def end(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._ended = True
            self._socks = []


# The `_Watch` of the request the current thread is making, for `_connect`, which the
# connector seam calls with the host, the address and the time left only.
_current = threading.local()


def _held(sock: Any) -> Any:
    watch: _Watch | None = getattr(_current, "watch", None)
    if watch is not None:
        watch.hold(sock)
    return sock


def _released(sock: Any) -> Any:
    watch: _Watch | None = getattr(_current, "watch", None)
    if watch is not None:
        watch.release(sock)
    return sock


TLS_FLOOR = ssl.TLSVersion.TLSv1_2


def _at_least_floor(current: ssl.TLSVersion) -> bool:
    """Whether a context's minimum is TLS 1.2 or stricter. `MINIMUM_SUPPORTED` (-2) and
    `MAXIMUM_SUPPORTED` (-1) are sentinels below every real version: the first is the
    loosest minimum, the second the strictest, so neither is compared by number."""
    if current == ssl.TLSVersion.MAXIMUM_SUPPORTED:
        return True
    return current != ssl.TLSVersion.MINIMUM_SUPPORTED and current >= TLS_FLOOR


def tls_context() -> ssl.SSLContext:
    """The TLS of every read here: the system's trust store, the host name checked, and TLS
    1.2 at least. The floor only ever raises the minimum: a system policy or a Python that
    already starts at TLS 1.3 keeps it. The minimum is assigned on every path, from a
    computed value, so a static analysis sees it set wherever the context is used. Not the
    `OP_NO_TLSv1*` options: setting them warns as deprecated on every read, and the
    warnings filter that could silence it is process-wide, not safe across reading
    threads."""
    context = ssl.create_default_context()
    current = context.minimum_version
    context.minimum_version = current if _at_least_floor(current) else ssl.TLSVersion.TLSv1_2
    return context


def _connect(host: str, address: IPAddress, timeout: float) -> socket.socket:
    """A TLS socket to the checked address, with SNI and certificate verification against
    the host name. `timeout` is what is left of the read's deadline, for the connection, the
    trust store's setup and the handshake together: what is left of it is set on the TLS
    socket just before the handshake. The TLS socket is held by the request's watch
    (`_Watch`) before the handshake, since wrapping takes the descriptor from the plain
    socket."""
    deadline = time.monotonic() + timeout
    sock = socket.create_connection((str(address), PORT), timeout)
    try:
        context = tls_context()
        tls = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
    except BaseException:
        sock.close()
        raise
    _held(tls)
    try:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        tls.settimeout(left)
        tls.do_handshake()
        return tls
    except BaseException:
        _released(tls).close()
        raise


# The two seams tests replace: name resolution and the connection. Production code never
# changes them; conftest.py makes both refuse, so no test reaches the network.
resolver: Callable[[str], list[IPAddress]] = _resolve
connector: Callable[[str, IPAddress, float], Any] = _connect


class _Connection(http.client.HTTPConnection):
    """An HTTP connection over the TLS socket `connector` makes to a checked address, never
    a second resolution. Not an `HTTPSConnection`: that one builds a TLS context of its own
    that nothing here would use; the TLS is `_connect`'s (`tls_context`). `deadline` is the
    read's (`time.monotonic()`): the connection gets what is left of it when it connects."""

    default_port = PORT  # so the Host header names no port, as an https URL on 443 does

    def __init__(self, host: str, address: IPAddress, deadline: float) -> None:
        super().__init__(host, PORT, timeout=max(deadline - time.monotonic(), 0.0))
        self._address = address
        self._deadline = deadline

    def connect(self) -> None:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        self.sock = _held(connector(self.host, self._address, left))


def _target(url: str) -> tuple[str, str]:
    """(host, path with query) of an https URL on port 443; `url_invalid` otherwise."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise Refused("url_invalid") from None
    if parts.scheme != "https" or not parts.hostname or port not in (None, PORT):
        raise Refused("url_invalid")
    if parts.username is not None or parts.password is not None:
        raise Refused("url_invalid")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return parts.hostname.lower(), path


def _decoder(encoding: str) -> zlib._Decompress | None:
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return None
    if encoding in ("gzip", "x-gzip"):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    # a coding the hub did not ask for: it asks for gzip only
    raise Refused("unavailable", undecodable=True)


def _body(response: http.client.HTTPResponse, cap: int, deadline: float, sock: Any) -> bytes:
    """The body, decoded, refused at the first byte past `cap`. Decompression is bounded
    per step, so a small compressed answer cannot expand far past the cap in memory."""
    decoder = _decoder(response.getheader("Content-Encoding") or "")
    out = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Refused("timeout")
        if sock is not None:
            sock.settimeout(remaining)
        chunk = response.read1(CHUNK)
        if not chunk:
            # The end of the stream before the declared length is no body. The watch
            # shutting the socket at the deadline ends a read this way too, so `read1`
            # returning nothing is not proof that the server finished.
            if response.length:
                raise Refused("timeout" if time.monotonic() >= deadline else "unavailable")
            # A gzip answer must end where its stream ends: a truncated stream or a second
            # member after the first is not the body the server meant.
            if decoder is not None and (not decoder.eof or decoder.unused_data):
                if time.monotonic() >= deadline:
                    raise Refused("timeout")
                # The transfer ended where the server said it would: the stream itself is
                # no gzip as asked, this answer's own fault.
                raise Refused("unavailable", undecodable=True)
            return bytes(out)
        if decoder is None:
            out += chunk
        else:
            pending = chunk
            while pending and len(out) <= cap:
                out += decoder.decompress(pending, cap + 1 - len(out))
                pending = decoder.unconsumed_tail
        if len(out) > cap:
            raise Refused("too_large")


def read(
    url: str,
    *,
    cap: int,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    host: str | None = None,
    redirects: int = MAX_REDIRECTS,
    operator_host: bool = False,
    timeout: float | None = None,
) -> Answer:
    """One read under the transport rule. Any status the server answers with is returned,
    errors included; the caller decides what a 404 means. `host`, when given, is the only
    host the URL may name (`url_invalid` otherwise). `redirects`: how many same-host
    redirects are followed; with 0 any redirect is `redirect_refused` (a GitLab read,
    §17.4.1). `operator_host`: the host is one the operator named, so its addresses may also
    be in `OPERATOR_NETWORKS` (`operator_reachable`); the caller decides that, never data.
    `timeout`: seconds for the whole read, the name's resolution included, which then runs
    in a thread of its own (`_resolve_by`) so that a resolver that hangs cannot hold the
    read past it; a `timeout` refusal when it runs out. Without it the read has `TIMEOUT`
    seconds from the first connection on, and the resolution comes before them. A `timeout`
    that is not a finite number (NaN, an infinity) is a `timeout` refusal before anything
    starts: NaN would pass every `<= 0` test and infinity would disable the deadline, and
    either overflows the watch's timer."""
    if timeout is not None and not math.isfinite(timeout):
        raise Refused("timeout")
    expected = host
    host, path = _target(url)
    if expected is not None and host != expected.lower():
        raise Refused("url_invalid")
    if timeout is None:
        addresses = resolver(host)
    else:
        # The deadline covers the name's resolution too (a decision model's call, §11.9).
        deadline = time.monotonic() + timeout
        addresses = _resolve_by(host, deadline)
    allowed = operator_reachable if operator_host else routable
    if not all(allowed(ip) for ip in addresses):
        raise Refused("address_refused")
    operator_network = not all(routable(ip) for ip in addresses)
    if timeout is None:
        deadline = time.monotonic() + TIMEOUT
    sent = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})}
    for _hop in range(redirects + 1):
        answer, location = _one(host, addresses[0], method, path, sent, body, cap, deadline)
        if location is None:
            if operator_network:
                return dataclasses.replace(answer, operator_network=True)
            return answer
        next_host, path = _redirect(url, location, host)
        url = f"https://{next_host}{path}"
        if method == "POST" and answer.status in (301, 302, 303):
            method, body = "GET", None
    # The last redirect passed `_redirect`: it pointed to `https` on the same host.
    raise Refused("redirect_refused", same_host=True)


def _redirect(base: str, location: str, host: str) -> tuple[str, str]:
    try:
        target_host, path = _target(urllib.parse.urljoin(base, location))
    except Refused:
        raise Refused("redirect_refused") from None
    if target_host != host:
        raise Refused("redirect_refused")
    return target_host, path


def _one(
    host: str,
    address: IPAddress,
    method: str,
    path: str,
    headers: Mapping[str, str],
    body: bytes | None,
    cap: int,
    deadline: float,
) -> tuple[Answer, str | None]:
    if deadline - time.monotonic() <= 0:
        raise Refused("timeout")
    connection = _Connection(host, address, deadline)
    # A per-recv timeout is no total deadline: a server that drips its handshake or its
    # headers a byte at a time would keep the read open. The watch shuts every socket the
    # request holds at the deadline, the TLS socket of a handshake still under way included.
    watch = _Watch(deadline)
    _current.watch = watch
    watch.start()
    # The head of the answer once it came: a body refused after it still says what the head
    # said (`Refused.answered`), so a rate limit is not lost with the body.
    answered: tuple[int, Mapping[str, str]] | None = None
    try:
        connection.request(method, path, body=body, headers=dict(headers))
        if connection.sock is not None:
            connection.sock.settimeout(max(deadline - time.monotonic(), 0.001))
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            location = response.getheader("Location")
            if not location:
                raise Refused("redirect_refused")
            return Answer(response.status, {}, b""), location
        found = {k.lower(): v for k, v in response.getheaders()}
        answered = (response.status, found)
        if response.length is not None and response.length > cap:
            raise Refused("too_large")  # declared over the cap: refused before any byte of it
        data = _body(response, cap, deadline, connection.sock)
        if watch.expired:
            # The watch shut the socket: a body read to the end of its stream (no declared
            # length) ended where the deadline cut it, not where the server finished.
            raise Refused("timeout")
        return Answer(response.status, found, data), None
    except Refused as refused:
        if refused.reason == "unavailable" and watch.expired:
            # The watch shut the socket: whatever the cut stream looked like (a body short
            # of its length, a gzip stream without its end), the deadline ended it.
            raise Refused("timeout", answered=refused.answered or answered) from None
        if refused.answered is None and answered is not None:
            refused.answered = answered
        raise
    except TimeoutError:
        raise Refused("timeout", answered=answered) from None
    except zlib.error:
        if watch.expired or time.monotonic() >= deadline:
            raise Refused("timeout", answered=answered) from None
        raise Refused("unavailable", answered=answered, undecodable=True) from None
    except (OSError, ssl.SSLError, http.client.HTTPException, ValueError):
        if watch.expired or time.monotonic() >= deadline:
            raise Refused("timeout", answered=answered) from None
        raise Refused("unavailable", answered=answered) from None
    finally:
        # The watch ends before the sockets close, so it never shuts a closed descriptor.
        watch.end()
        _current.watch = None
        connection.close()
