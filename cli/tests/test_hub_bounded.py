"""The CLI's own reads from the hub keep to a total deadline and a byte cap (tsk-km8q7rznrtrr
point 3): a socket's timeout bounds one read only, so a hub or a proxy that sends a byte now
and then held a call for as long as it liked, and one that sent without end was read to its
end into memory.

Each timing test has its own control: what the same server does to a read without the bound
(the plain `response.read()` the CLI made before), so a test that passes proves the bound,
not a server that happened to be fast or short. The tests of one call's deadline
(tsk-fz0e01t64dqp) end it from the peer at a chosen point (`deadlines`, `then_expire`), so no
socket timeout races its timer."""

from __future__ import annotations

import contextlib
import errno
import http.client
import io
import socket
import socketserver
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email.message import Message
from typing import Any

import pytest

from maity import hub, sign

KEY = sign.SigningKey("crd-test", b"k" * 32)
Serve = Callable[[socket.socket], None]


@pytest.fixture
def deadlines(monkeypatch: pytest.MonkeyPatch) -> list[hub._CallDeadline]:
    """Every call's deadline as it is made, so a test's peer can end it at a point of its
    choosing (`expire`) instead of at a time that races the reads."""
    made: list[hub._CallDeadline] = []

    class Recorded(hub._CallDeadline):
        def __init__(self, end: float) -> None:
            super().__init__(end)
            made.append(self)

    monkeypatch.setattr(hub, "_CallDeadline", Recorded)
    return made


def then_expire(part: bytes, made: list[hub._CallDeadline]) -> Serve:
    """Send `part`, give the client time to read it and block on the next read, then end the
    call's deadline: the timer's own shutdown, with a deadline far off, so no socket timeout
    of the client's can end the read first."""

    def serve(conn: socket.socket) -> None:
        conn.sendall(part)
        time.sleep(0.3)
        made[-1].expire()
        time.sleep(0.5)

    return serve


@contextmanager
def server(serve: Serve) -> Iterator[str]:
    """A loopback HTTP server whose every connection `serve` answers by hand; yields its base."""

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            conn: socket.socket = self.request
            conn.settimeout(10)
            data = b""
            while b"\r\n\r\n" not in data:  # the request's head; none of these calls sends a body
                more = conn.recv(4096)
                if not more:
                    return
                data += more
            try:
                serve(conn)
            except OSError:
                pass  # the client gave up: what the bound is for

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    with Server(("127.0.0.1", 0), Handler) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{srv.server_address[1]}"
        finally:
            srv.shutdown()


def trickle(status: str, total: int, every: float) -> Serve:
    """`total` bytes of body announced, then sent one byte every `every` seconds."""

    def serve(conn: socket.socket) -> None:
        head = f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        conn.sendall(f"{head}Content-Length: {total}\r\nConnection: close\r\n\r\n".encode())
        for _ in range(total):
            conn.sendall(b" ")
            time.sleep(every)

    return serve


def flood(status: str, total: int) -> Serve:
    """`total` bytes of body, sent as fast as the client takes them."""

    def serve(conn: socket.socket) -> None:
        head = f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        conn.sendall(f"{head}Content-Length: {total}\r\nConnection: close\r\n\r\n".encode())
        block = b" " * 65536
        sent = 0
        while sent < total:
            part = block[: total - sent]
            conn.sendall(part)
            sent += len(part)

    return serve


def plain_read(url: str, timeout: float) -> tuple[bytes, float]:
    """The control: the read as the CLI made it before, a socket timeout and `read()`."""
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            body: bytes = response.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()
    return body, time.monotonic() - started


@pytest.mark.parametrize("status", ["200 OK", "400 Bad Request"])
def test_a_trickled_answer_ends_at_the_call_s_timeout(status: str) -> None:
    """Forty bytes, one every 0.1 s: each read is well within a 1-second socket timeout, the
    whole body (4 s) is not. The call ends at its timeout as no answer (`network`); an error
    envelope sent the same way does not hold it either."""
    with server(trickle(status, 40, 0.1)) as base:
        body, took = plain_read(f"{base}/api/v1/me", timeout=1.0)
        assert len(body) == 40 and took > 3.0, "control: the plain read outlasted its timeout"
        client = hub.Client(base, KEY, timeout=1.0)
        started = time.monotonic()
        with pytest.raises(hub.HubError) as caught:
            client.call("GET", "/me")
        took = time.monotonic() - started
    assert took < 2.0, took
    if status.startswith("200"):
        assert caught.value.unreached and hub.error_code(caught.value) == "network"
    else:
        assert caught.value.status == 400  # the status speaks for itself, without the envelope


def test_get_text_keeps_to_its_timeout_too() -> None:
    with server(trickle("200 OK", 40, 0.1)) as base:
        started = time.monotonic()
        with pytest.raises(hub.HubError) as caught:
            hub.get_text(f"{base}/api/v1/help", timeout=1.0)
        took = time.monotonic() - started
    assert caught.value.unreached
    assert took < 2.0, took


def test_an_answer_past_the_cap_is_refused_not_read_to_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A body past the cap is refused at the first byte beyond it, with its own line; the
    control reads all of it."""
    monkeypatch.setattr(hub, "MAX_BODY", 256 * 1024)
    total = 4 * 1024 * 1024
    with server(flood("200 OK", total)) as base:
        body, _ = plain_read(f"{base}/api/v1/me", timeout=10.0)
        assert len(body) == total, "control: the plain read took the whole body"
        with pytest.raises(hub.HubError, match=r"GET /api/v1/me is larger than 262144 bytes"):
            hub.Client(base, KEY, timeout=10.0).call("GET", "/me")
        with pytest.raises(hub.HubError, match=r"is larger than 262144 bytes"):
            hub.get_text(f"{base}/api/v1/help", timeout=10.0)


def test_an_error_envelope_past_its_cap_leaves_the_status() -> None:
    total = 4 * 1024 * 1024
    with server(flood("409 Conflict", total)) as base:
        with pytest.raises(hub.HubError) as caught:
            hub.Client(base, KEY, timeout=10.0).call("GET", "/me")
    assert caught.value.status == 409 and caught.value.code is None
    assert "409 Conflict" in str(caught.value)


CHUNKED_HEAD = (
    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
    "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
)


def trickled_trailers(lines: int, every: float) -> Serve:
    """A chunked `{}` whose last chunk is followed by `lines` trailer lines, one every `every`
    seconds: `http.client` reads them in a loop of its own and discards them."""

    def serve(conn: socket.socket) -> None:
        conn.sendall(CHUNKED_HEAD.encode() + b"2\r\n{}\r\n0\r\n")
        for i in range(lines):
            conn.sendall(f"X-T{i}: v\r\n".encode())
            time.sleep(every)
        conn.sendall(b"\r\n")

    return serve


def trickled_extension(count: int, every: float) -> Serve:
    """A chunk-size line whose extension arrives one byte every `every` seconds."""

    def serve(conn: socket.socket) -> None:
        conn.sendall(CHUNKED_HEAD.encode() + b"2;")
        for _ in range(count):
            conn.sendall(b"x")
            time.sleep(every)
        conn.sendall(b"\r\n{}\r\n0\r\n\r\n")

    return serve


def endless_trailers(conn: socket.socket) -> None:
    """Trailer lines without end, as fast as the client takes them."""
    conn.sendall(CHUNKED_HEAD.encode() + b"2\r\n{}\r\n0\r\n")
    line = b"X-Flood: " + b"v" * 1000 + b"\r\n"
    while True:
        conn.sendall(line * 64)


def call_within(call: Callable[[], object], limit: float) -> tuple[BaseException, float]:
    """Run `call` in a thread of its own and wait for it at most `limit` seconds: a read that
    does not keep to its deadline fails this test by name instead of hanging the run. Returns
    what `call` raised (it must raise) and how long it took."""
    outcome: list[BaseException] = []

    def run() -> None:
        try:
            call()
        except BaseException as exc:  # noqa: BLE001 - handed back to the test
            outcome.append(exc)

    started = time.monotonic()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(limit)
    if thread.is_alive():
        pytest.fail(f"the read was still running after {limit} s: its deadline did not hold")
    if not outcome:
        pytest.fail("the read returned an answer instead of ending at its deadline")
    return outcome[0], time.monotonic() - started


@pytest.mark.parametrize(
    "serve", [trickled_trailers(25, 0.08), trickled_extension(25, 0.08)], ids=["trailers", "ext"]
)
def test_a_chunked_answer_s_framing_keeps_to_the_timeout(serve: Serve) -> None:
    """Chunk framing and trailers are read inside `http.client`, between the body's reads:
    the call's deadline ends them at its timeout, as no answer."""
    with server(serve) as base:
        body, took = plain_read(f"{base}/api/v1/me", timeout=0.5)
        assert body == b"{}" and took > 1.5, "control: the plain read outlasted its timeout"
        client = hub.Client(base, KEY, timeout=0.5)
        caught, _ = call_within(lambda: client.call("GET", "/me"), 1.2)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"


@pytest.mark.parametrize("run", range(10))
def test_endless_chunked_trailers_end_at_the_timeout(run: int) -> None:
    """Trailers sent without end at full speed: without the deadline the read never ends (the
    control is this test's own bound: a read past it fails by name); with it the call ends
    at its timeout as no answer, however the call's one timer and the reads meet. Ten runs:
    two timers on one socket once made this pass or fail by scheduling."""
    with server(endless_trailers) as base:
        client = hub.Client(base, KEY, timeout=0.5)
        caught, _ = call_within(lambda: client.call("GET", "/me"), 1.5)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"


TO_EOF_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"

CUT: dict[str, Callable[[str], object]] = {
    "call": lambda base: hub.Client(base, KEY, timeout=10.0).call("GET", "/me"),
    "get_text": lambda base: hub.get_text(f"{base}/api/v1/help", timeout=10.0),
    "exchange": lambda base: hub.exchange(f"{base}/join/abc", "code", timeout=10.0),
}


@pytest.mark.parametrize("name", ["call", "get_text"])
def test_a_body_the_call_s_deadline_cut_at_its_eof_is_no_answer(
    name: str, deadlines: list[hub._CallDeadline]
) -> None:
    """A body without a length, read to its EOF: the deadline shuts the connection after a
    part of it, so the read returns that part as if it were all. It is no answer, a timeout
    (`network`): never the cut text as a success, never "invalid JSON" as if the hub had
    answered (which `wait` would not retry)."""
    with server(then_expire(TO_EOF_HEAD + b'{"a": ', deadlines)) as base:
        caught, took = call_within(lambda: CUT[name](base), 4.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network", caught
    assert took < 2.0, took


def test_a_trailer_loop_the_deadline_ended_at_its_eof_is_no_answer(
    deadlines: list[hub._CallDeadline],
) -> None:
    """The whole chunked body, then trailer lines, then the deadline: `http.client`'s trailer
    loop ends at the EOF and returns the body as whole. It is no answer."""
    part = CHUNKED_HEAD.encode() + b"2\r\n{}\r\n0\r\nX-T: v\r\n"
    with server(then_expire(part, deadlines)) as base:
        caught, _ = call_within(lambda: CUT["call"](base), 4.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network", caught


@pytest.mark.parametrize("name", sorted(CUT))
def test_a_refusal_s_head_the_deadline_cut_is_no_answer(
    name: str, deadlines: list[hub._CallDeadline]
) -> None:
    """A `400` whose headers the deadline cut after a whole line: `http.client` takes the EOF
    for the headers' end and reads nothing more, so the status would pass as the hub's
    refusal. A status counts only when its head came whole before the deadline; this one is
    a timeout (`network`), with no status."""
    part = b"HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\n"
    with server(then_expire(part, deadlines)) as base:
        caught, _ = call_within(lambda: CUT[name](base), 4.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.status is None, caught.status
    assert caught.unreached and hub.error_code(caught) == "network", caught


def handshake_one_byte_at_a_time(conn: socket.socket) -> None:
    """The answer to a TLS ClientHello: a handshake record announced at its largest, holding
    a ServerHello announced as long as the record, then its bytes one every 0.05 s, each
    well within a socket's timeout, the message never whole."""
    conn.settimeout(10)
    conn.recv(4096)  # the ClientHello
    conn.sendall(b"\x16\x03\x03\x40\x00" + b"\x02\x00\x3f\xfc")
    for _ in range(200):
        conn.sendall(b"\x00")
        time.sleep(0.05)


@contextmanager
def tls_peer(serve: Callable[[socket.socket], None]) -> Iterator[str]:
    """A loopback peer whose connections `serve` answers from the first byte: no HTTP."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(10)

    def answer(conn: socket.socket) -> None:
        with conn, contextlib.suppress(OSError):
            serve(conn)

    def accept() -> None:
        with contextlib.suppress(OSError):
            while True:
                conn, _ = listener.accept()
                threading.Thread(target=answer, args=(conn,), daemon=True).start()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        listener.close()


def test_an_https_call_whose_handshake_never_ends_ends_at_the_timeout() -> None:
    """The HTTPS path of the deadline (`_HeldHTTPS.connect`: the TLS socket wrapped with its
    handshake deferred, held, then the handshake): a peer that never finishes it ends the
    call at its timeout as no answer. Python already bounds a handshake as a whole by the
    socket's timeout, which this path sets to what is left of the call; the test runs the
    path, it does not single out the hold."""
    with tls_peer(handshake_one_byte_at_a_time) as base:
        client = hub.Client(base, KEY, timeout=1.0)
        caught, took = call_within(lambda: client.call("GET", "/me"), 4.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"
    assert took < 2.0, took


BLACK_HOLE = "192.0.2.1"  # TEST-NET-1: these tests' connects to it never complete


class Addresses:
    """The hub's name resolved to `holes` addresses that never answer (a connect to one waits
    out its whole timeout, as a host that drops every packet does, or is refused at once with
    `refused`), then the live one; an IPv6 address first, where the host has no IPv6, with
    `no_ipv6`. The resolution takes `slow` seconds. Counts the resolutions and the sockets
    made."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        base: str,
        holes: int,
        refused: bool = False,
        slow: float = 0.0,
    ) -> None:
        self.resolved = 0
        self.made: list[int] = []
        self.no_ipv6 = False
        port = int(base.rsplit(":", 1)[1])
        live = socket.getaddrinfo("127.0.0.1", port, 0, socket.SOCK_STREAM)
        hole = (socket.AF_INET, socket.SOCK_STREAM, 6, "", (BLACK_HOLE, port))
        self.v6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", port, 0, 0))
        self.list: list[Any] = [hole] * holes + live
        addresses = self

        def resolve(*_a: object, **_k: object) -> list[Any]:
            addresses.resolved += 1
            time.sleep(slow)
            return addresses.list

        class Held(hub._HeldSocket):
            def __init__(self, family: int = -1, *args: Any) -> None:
                addresses.made.append(family)
                if family == socket.AF_INET6 and addresses.no_ipv6:
                    raise OSError(errno.EAFNOSUPPORT, "Address family not supported")
                super().__init__(family, *args)

            def connect(self, address: Any) -> None:
                if address[0] == BLACK_HOLE:
                    if refused:
                        raise ConnectionRefusedError(errno.ECONNREFUSED, "refused")
                    time.sleep(self.gettimeout() or 0.0)
                    raise TimeoutError("timed out")
                super().connect(address)

        monkeypatch.setattr(socket, "getaddrinfo", resolve)
        monkeypatch.setattr(hub, "_HeldSocket", Held)


def test_addresses_that_never_answer_share_the_call_s_one_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hub's name resolves, in half a second of the call's one, to two addresses that
    never answer, then the hub's own: the name is resolved once and each connect attempt
    gets only what is left of the call, so the first takes the rest of it, no further
    attempt is made with nothing left, and the call ends at its timeout, not after one
    timeout per address."""
    with server(trickle("200 OK", 2, 0.0)) as base:
        addresses = Addresses(monkeypatch, base, holes=2, slow=0.5)
        client = hub.Client(base, KEY, timeout=1.0)
        caught, took = call_within(lambda: client.call("GET", "/me"), 4.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"
    assert took < 1.3, took
    assert addresses.resolved == 1
    assert len(addresses.made) == 1, addresses.made  # no attempt with no time left


def ok_answer(conn: socket.socket) -> None:
    """`{"ok": true}` with its length, then the connection closed (`Connection: close`)."""
    body = b'{"ok": true}'
    head = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
    conn.sendall(f"{head}Content-Length: {len(body)}\r\n\r\n".encode() + body)


def test_addresses_that_refuse_move_on_to_the_live_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two addresses that refuse at once, then the hub's own: the call goes on to it and
    answers, the name resolved once."""
    with server(ok_answer) as base:
        addresses = Addresses(monkeypatch, base, holes=2, refused=True)
        assert hub.Client(base, KEY, timeout=5.0).call("GET", "/me") == {"ok": True}
    assert addresses.resolved == 1 and len(addresses.made) == 3


def test_an_ipv6_address_without_ipv6_moves_on_to_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    """The name resolves to an IPv6 address first, on a host that cannot open an IPv6 socket
    (EAFNOSUPPORT), then the hub's IPv4 one: the socket is made inside the attempt, so the
    call goes on to IPv4 and answers. With the IPv6 address alone, that error is the one the
    call reports."""
    with server(ok_answer) as base:
        addresses = Addresses(monkeypatch, base, holes=0)
        addresses.no_ipv6 = True
        live = list(addresses.list)
        addresses.list[:] = [addresses.v6, *live]
        assert hub.Client(base, KEY, timeout=5.0).call("GET", "/me") == {"ok": True}
        assert addresses.made == [socket.AF_INET6, socket.AF_INET]
        addresses.list[:] = [addresses.v6]
        with pytest.raises(hub.HubError) as caught:
            hub.Client(base, KEY, timeout=5.0).call("GET", "/me")
    assert caught.value.unreached
    reason = getattr(caught.value.__cause__, "reason", None)
    assert isinstance(reason, OSError) and reason.errno == errno.EAFNOSUPPORT, reason


def test_the_deadline_holds_socket_objects_and_shuts_only_those() -> None:
    """No descriptor number, no `fstat`, nothing POSIX-only: the deadline holds the socket
    object, shuts the connection under it at the deadline, and never one it let go of (as the
    call does before it closes a socket), whatever number that one's successor got."""
    held, held_peer = socket.socketpair()
    gone, gone_peer = socket.socketpair()
    watch = hub._CallDeadline(time.monotonic() + 60)
    try:
        watch.hold(held)
        watch.hold(gone)
        watch.release(gone)  # the call lets go of it, then closes it
        gone.close()
        other, other_peer = socket.socketpair()  # may get the closed one's number
        try:
            assert watch._socks == [held] and watch._socks[0] is held
            watch.expire()
            other.sendall(b"still open")
            assert other_peer.recv(16) == b"still open"
            held_peer.settimeout(2)
            assert held_peer.recv(16) == b"", "the held connection was shut down"
        finally:
            other.close()
            other_peer.close()
    finally:
        watch.end_call()
        for sock in (held, held_peer, gone_peer):
            sock.close()


def test_the_deadline_code_uses_no_descriptor_numbers() -> None:
    """The deadline path asks the operating system nothing POSIX-only: Windows hands out
    socket handles, not C runtime descriptors, and `os.fstat` on one fails (which, suppressed,
    left the deadline doing nothing there)."""
    import inspect

    for part in (
        hub._CallDeadline,
        hub._shut,
        hub._let_go,
        hub._keep_to,
        hub._HeldSocket,
        hub._HeldSSLSocket,
        hub._deadline,
        hub._held_connection,
        hub._answered,
        hub._HeldHTTP,
        hub._HeldHTTPS,
        hub._socket,
        hub.read_body,
        hub._read_steps,
    ):
        source = inspect.getsource(part)
        for word in ("fstat", "fileno", "os.", "st_ino", "dup("):
            assert word not in source, (part, word)


def test_a_socket_is_let_go_of_before_its_real_close_and_a_late_timer_shuts_nothing(
    monkeypatch: pytest.MonkeyPatch, deadlines: list[hub._CallDeadline]
) -> None:
    """Under `Connection: close` the answer's reader holds the socket, and `http.client`
    really closes it at the body's last byte, inside the call. At that close the deadline no
    longer holds it, and a timer that fires right after it shuts nothing."""
    at_close: list[bool] = []
    shut: list[object] = []
    real_shut = hub._shut

    def watched_shut(sock: object) -> None:
        shut.append(sock)
        real_shut(sock)

    class Closer:
        @staticmethod
        def close(sock: socket.socket) -> None:
            """The descriptor's own close, as `socket._real_close` makes it."""
            watch = deadlines[-1]
            at_close.append(any(held is sock for held in watch._socks))
            super(socket.socket, sock).close()
            watch.expire()  # the timer, firing late

    class Watched(hub._HeldSocket):
        def _real_close(self, *args: Any) -> None:
            super()._real_close(Closer)

    monkeypatch.setattr(hub, "_HeldSocket", Watched)
    monkeypatch.setattr(hub, "_shut", watched_shut)
    with server(ok_answer) as base:
        with pytest.raises(hub.HubError) as caught:
            hub.Client(base, KEY, timeout=10.0).call("GET", "/me")
    assert at_close == [False], at_close
    assert shut == [], shut
    assert caught.value.unreached  # the timer fired before the call ended: a timeout


def test_one_timer_per_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    """A call answered in one exchange, its body read, starts one timer, its deadline's: no
    second one of the body read's on the same socket. (A retry is an exchange of its own,
    with its own timer against the same deadline.)"""
    made: list[object] = []
    real = threading.Timer

    class Counted(real):  # type: ignore[valid-type,misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            made.append(self)
            super().__init__(*args, **kwargs)

    with server(ok_answer) as base:
        monkeypatch.setattr(threading, "Timer", Counted)
        assert hub.Client(base, KEY, timeout=10.0).call("GET", "/me") == {"ok": True}
    assert len(made) == 1, made


def tls_pair() -> tuple[hub._HeldSSLSocket, socket.socket]:
    """A `_HeldSSLSocket` over one end of a socket pair, as `_HeldHTTPS.connect` makes it
    (the handshake deferred), and the other end."""
    near, far = socket.socketpair()
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.sslsocket_class = hub._HeldSSLSocket
    tls = context.wrap_socket(near, server_hostname="hub.example", do_handshake_on_connect=False)
    assert isinstance(tls, hub._HeldSSLSocket)
    return tls, far


def test_a_tls_socket_the_deadline_shut_raises_no_value_error() -> None:
    """The deadline shuts a TLS socket through the plain socket's shutdown: the TLS object
    stays with the reading thread, whose read then fails as a lost connection (an OSError),
    never with the ValueError `SSLSocket.shutdown` leaves behind. Its real close lets go of
    the deadline first, as a plain one's does."""
    tls, far = tls_pair()
    watch = hub._CallDeadline(time.monotonic() + 60)
    try:
        tls._held_by = watch
        watch.hold(tls)
        watch.expire()
        try:
            got = ssl.SSLSocket.read(tls, 16)  # the TLS object's own read, past `_keep_to`
        except ValueError as exc:
            pytest.fail(f"the read raised ValueError: {exc}")
        except OSError:
            got = b""
        assert got == b""
        tls.close()
        assert watch._socks == []
    finally:
        watch.end_call()
        tls.close()
        far.close()


def test_every_read_and_write_of_a_held_socket_keeps_to_the_deadline() -> None:
    """Plain and TLS alike, each way to read or write a held socket refuses past the
    deadline before it waits: `recv`, `recv_into`, `send`, `sendall`, and TLS `read` and
    `write`."""
    tls, far = tls_pair()
    plain = hub._HeldSocket(socket.AF_INET, socket.SOCK_STREAM)
    watch = hub._CallDeadline(time.monotonic() + 60)
    held: list[Any] = [plain, tls]
    try:
        for sock in held:
            sock._held_by = watch
        watch.expire()
        ways = (("recv", 1), ("recv_into", bytearray(1)), ("send", b"x"), ("sendall", b"x"))
        cases = [(sock, name, arg) for sock in held for name, arg in ways]
        cases += [(tls, "read", 1), (tls, "write", b"x")]
        for sock, name, arg in cases:
            with pytest.raises(TimeoutError, match="did not arrive in time"):
                getattr(sock, name)(arg)
    finally:
        watch.end_call()
        for sock in (*held, far):
            sock.close()


def test_the_deadline_holds_even_where_a_shut_wakes_no_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each read and write on a held socket gets only what is left of the call, so a head
    sent a byte at a time ends at the deadline even where the system does not wake a read
    on a socket shut under it (here: a shutdown that does nothing)."""
    monkeypatch.setattr(hub, "_shut", lambda _sock: None)
    with server(head_one_byte_at_a_time(0.05)) as base:
        caught, took = call_within(lambda: CALLS["call"](base), 6.0)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"
    assert took < 2.0, took


def test_a_refusal_s_envelope_is_closed_however_its_read_ends() -> None:
    """An error envelope past its cap leaves the status to speak, and the answer is closed
    all the same, not left to the garbage collector."""
    body = io.BytesIO(b" " * (hub.MAX_ERROR_BODY + 10))
    headers = Message()
    exc = urllib.error.HTTPError("https://hub.example/x", 409, "Conflict", headers, body)
    err = hub._error_from(exc, "x", time.monotonic() + 10)
    assert err.status == 409 and err.code is None
    assert body.closed


def chunked_answer(rest: bytes) -> tuple[http.client.HTTPResponse, socket.socket]:
    """A complete chunked answer, already sent and closed by its sender, read through a real
    `HTTPResponse` on a socket pair: no server, no timing, so the deadline is the only clock."""
    sender, receiver = socket.socketpair()
    sender.sendall(CHUNKED_HEAD.encode() + rest)
    sender.close()
    response = http.client.HTTPResponse(receiver)
    response.begin()
    return response, receiver


VALID_CHUNKED = b'5\r\n{"a":\r\n2\r\n1}\r\n0\r\nX-Trailer: v\r\n\r\n'


def test_a_valid_chunked_answer_reads_whole_within_its_deadline() -> None:
    """Two chunks and a trailer, all there: read in full, each read given what is left."""
    response, sock = chunked_answer(VALID_CHUNKED)
    try:
        assert hub._socket(response) is not None  # the socket each read's timeout is set on
        assert hub.read_body(response, time.monotonic() + 60, 1024) == b'{"a":1}'
    finally:
        sock.close()


def test_a_valid_chunked_answer_past_its_deadline_is_a_timeout() -> None:
    """The same complete answer with its deadline already passed: TimeoutError, whatever the
    socket holds, so the deadline does not depend on how fast the bytes came."""
    response, sock = chunked_answer(VALID_CHUNKED)
    try:
        with pytest.raises(TimeoutError):
            hub.read_body(response, time.monotonic() - 1, 1024)
    finally:
        sock.close()


def test_a_valid_chunked_answer_past_its_cap_is_too_large() -> None:
    response, sock = chunked_answer(VALID_CHUNKED)
    try:
        with pytest.raises(hub.TooLarge):
            hub.read_body(response, time.monotonic() + 60, 3)
    finally:
        sock.close()


def test_an_answer_within_the_cap_and_time_reads_as_before() -> None:
    def serve(conn: socket.socket) -> None:
        body = b'{"ok": true}'
        head = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        conn.sendall(f"{head}Content-Length: {len(body)}\r\n\r\n".encode() + body)

    with server(serve) as base:
        assert hub.Client(base, KEY).call("GET", "/me") == {"ok": True}


def test_read_body_keeps_to_size_and_cap() -> None:
    class Answer:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def read(self, n: int) -> bytes:
            out, self.data = self.data[:n], self.data[n:]
            return out

    far = time.monotonic() + 60
    assert hub.read_body(Answer(b"abcdef"), far, 6) == b"abcdef"
    assert hub.read_body(Answer(b"abcdef"), far, 100, size=4) == b"abcd"
    with pytest.raises(hub.TooLarge):
        hub.read_body(Answer(b"abcdefg"), far, 6)
    with pytest.raises(TimeoutError):
        hub.read_body(Answer(b"abc"), time.monotonic() - 1, 6)


def head_one_byte_at_a_time(every: float) -> Serve:
    """A status line and eight header lines (about 100 bytes), sent one byte every `every`
    seconds: each byte well within a socket's timeout, the whole head not within the call's."""

    def serve(conn: socket.socket) -> None:
        head = "HTTP/1.1 200 OK\r\n" + "".join(f"X-P-{i}: a\r\n" for i in range(8))
        for byte in head.encode():
            conn.sendall(bytes([byte]))
            time.sleep(every)

    return serve


CALLS: dict[str, Callable[[str], object]] = {
    "call": lambda base: hub.Client(base, KEY, timeout=1.0).call("GET", "/me"),
    "get_text": lambda base: hub.get_text(f"{base}/api/v1/help", timeout=1.0),
    "exchange": lambda base: hub.exchange(f"{base}/join/abc", "code", timeout=1.0),
}


@pytest.mark.parametrize("name", sorted(CALLS))
def test_a_peer_that_sends_its_head_one_byte_at_a_time_ends_at_the_timeout(name: str) -> None:
    """The status line and the headers come inside `urllib`'s open, before any body read: the
    call's one deadline covers them too, and the call ends at its timeout as no answer."""
    with server(head_one_byte_at_a_time(0.05)) as base:
        started = time.monotonic()
        try:
            with urllib.request.urlopen(f"{base}/api/v1/me", timeout=1.0) as plain:  # noqa: S310
                plain.read()
        except (OSError, http.client.HTTPException):
            pass
        assert time.monotonic() - started > 3.0, "control: the plain open outlasted its timeout"
        started = time.monotonic()
        with pytest.raises(hub.HubError) as caught:
            CALLS[name](base)
        took = time.monotonic() - started
    assert took < 2.0, took
    assert caught.value.unreached and hub.error_code(caught.value) == "network"


def test_an_exchange_answer_past_its_cap_is_refused_not_read_to_its_end() -> None:
    """A join exchange's answer is a credential, a short line: one past MAX_ERROR_BODY is
    refused with the exchange's own line, not read to its end."""
    total = 4 * 1024 * 1024
    with server(flood("200 OK", total)) as base:
        with pytest.raises(hub.HubError, match="not a credential"):
            hub.exchange(f"{base}/join/abc", "code", timeout=10.0)
