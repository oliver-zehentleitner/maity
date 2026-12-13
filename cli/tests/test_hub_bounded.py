"""The CLI's own reads from the hub keep to a total deadline and a byte cap (tsk-km8q7rznrtrr
point 3): a socket's timeout bounds one read only, so a hub or a proxy that sends a byte now
and then held a call for as long as it liked, and one that sent without end was read to its
end into memory.

Each test has its own control: what the same server does to a read without the bound (the
plain `response.read()` the CLI made before), so a test that passes proves the bound, not a
server that happened to be fast or short."""

from __future__ import annotations

import http.client
import socket
import socketserver
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest

from maity import hub, sign

KEY = sign.SigningKey("crd-test", b"k" * 32)
Serve = Callable[[socket.socket], None]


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
    """Chunk framing and trailers are read inside `http.client`, where a per-read timeout never
    gets a turn: the watchdog ends them at the call's timeout, as no answer."""
    with server(serve) as base:
        body, took = plain_read(f"{base}/api/v1/me", timeout=0.5)
        assert body == b"{}" and took > 1.5, "control: the plain read outlasted its timeout"
        client = hub.Client(base, KEY, timeout=0.5)
        caught, _ = call_within(lambda: client.call("GET", "/me"), 1.2)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached and hub.error_code(caught) == "network"


def test_endless_chunked_trailers_end_at_the_timeout() -> None:
    """Trailers sent without end at full speed: without the watchdog the read never ends (the
    control is this test's own bound: a read past it fails by name); with it the call ends
    at its timeout."""
    with server(endless_trailers) as base:
        client = hub.Client(base, KEY, timeout=0.5)
        caught, _ = call_within(lambda: client.call("GET", "/me"), 1.5)
    assert isinstance(caught, hub.HubError), caught
    assert caught.unreached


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
    """Two chunks and a trailer, all there: read in full, the watchdog armed and cancelled."""
    response, sock = chunked_answer(VALID_CHUNKED)
    try:
        assert hub._socket(response) is not None  # the watchdog's path, not the fallback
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
