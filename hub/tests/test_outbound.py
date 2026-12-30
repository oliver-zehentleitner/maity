"""docs/api.md §11.1: the transport rule for every read the hub makes on its own.

The rules are tested against fake sockets: `outbound.resolver` answers with chosen
addresses, `outbound.connector` hands out a socket that replays a canned HTTP answer.
"""

from __future__ import annotations

import contextlib
import gzip
import http.client
import io
import ipaddress
import socket
import ssl
import threading
import time
import warnings
from typing import Any

import pytest

from maity_hub import outbound

PUBLIC = ipaddress.ip_address("93.184.215.14")


class FakeSocket:
    """What http.client needs from a socket: sendall, makefile, settimeout, close."""

    def __init__(self, answer: bytes) -> None:
        self.answer = answer
        self.sent = b""

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BufferedReader:
        return io.BufferedReader(io.BytesIO(self.answer))

    def settimeout(self, value: float | None) -> None:
        pass

    def shutdown(self, how: int) -> None:
        pass

    def close(self) -> None:
        pass


def response(
    status: int = 200, body: bytes = b"hello", headers: dict[str, str] | None = None
) -> bytes:
    head = [f"HTTP/1.1 {status} X"]
    given = {"Content-Length": str(len(body)), **(headers or {})}
    head += [f"{k}: {v}" for k, v in given.items()]
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body


class Net:
    """Resolves every host to the given addresses and answers with the queued responses."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.addresses: dict[str, list[Any]] = {}
        self.answers: list[bytes] = []
        self.resolved: list[str] = []
        self.connected: list[tuple[str, Any]] = []
        self.sockets: list[FakeSocket] = []
        monkeypatch.setattr(outbound, "resolver", self.resolve)
        monkeypatch.setattr(outbound, "connector", self.connect)

    def resolve(self, host: str) -> list[Any]:
        self.resolved.append(host)
        return self.addresses.get(host, [PUBLIC])

    def connect(self, host: str, address: Any, timeout: float) -> FakeSocket:
        self.connected.append((host, address))
        sock = FakeSocket(self.answers.pop(0))
        self.sockets.append(sock)
        return sock


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> Net:
    return Net(monkeypatch)


# --- which addresses may be read ------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "0.0.0.0",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",
        "169.254.169.254",
        "224.0.0.1",
        "239.255.255.250",
        "192.0.2.1",
        "198.51.100.7",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12:3456::1",
        "ff02::1",
        "2001:db8::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "2002:7f00:1::",
        "2002:a00:1::",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b:1::a00:1",
        "fec0::1",
        "::a00:1",
        "::7f00:1",
        "::ffff:0:a00:1",
        "::ffff:0:7f00:1",
    ],
)
def test_addresses_that_are_not_globally_routable_are_refused(address: str) -> None:
    assert not outbound.routable(ipaddress.ip_address(address))


@pytest.mark.parametrize("address", ["93.184.215.14", "8.8.8.8", "2606:4700::1111"])
def test_public_addresses_may_be_read(address: str) -> None:
    assert outbound.routable(ipaddress.ip_address(address))


@pytest.mark.parametrize(
    "address",
    ["10.1.2.3", "172.31.255.254", "192.168.1.1", "100.64.0.1", "100.127.255.254",
     "fc00::1", "fd12:3456::1", "::ffff:192.168.1.1", "93.184.215.14", "2606:4700::1111"],
)  # fmt: skip
def test_an_operator_named_host_may_also_be_on_a_private_shared_or_unique_local_address(
    address: str,
) -> None:
    assert outbound.operator_reachable(ipaddress.ip_address(address))


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "0.0.0.0", "169.254.169.254", "224.0.0.1", "255.255.255.255", "192.0.2.1",
     "198.18.0.1", "240.0.0.1", "0.1.2.3", "::1", "::", "fe80::1", "ff02::1", "fec0::1",
     "2001:db8::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "2002:a00:1::",
     "2002:7f00:1::", "64:ff9b::a00:1", "::a00:1", "::ffff:0:a00:1",
     "2001:0:4136:e378:8000:63bf:f5ff:fdfc"],
)  # fmt: skip
def test_loopback_unspecified_link_local_multicast_and_relays_stay_refused_for_it(
    address: str,
) -> None:
    assert not outbound.operator_reachable(ipaddress.ip_address(address))


def test_a_private_address_is_read_only_for_a_host_the_caller_names_as_the_operators(
    net: Net,
) -> None:
    net.addresses["git.internal.example"] = [ipaddress.ip_address("10.0.0.5")]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://git.internal.example/x", cap=100)
    assert refused.value.reason == "address_refused"
    net.answers.append(response())
    outbound.read("https://git.internal.example/x", cap=100, operator_host=True)
    assert net.connected == [("git.internal.example", ipaddress.ip_address("10.0.0.5"))]


def test_one_loopback_address_beside_a_private_one_refuses_an_operator_host(net: Net) -> None:
    net.addresses["git.internal.example"] = [
        ipaddress.ip_address("10.0.0.5"),
        ipaddress.ip_address("127.0.0.1"),
    ]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://git.internal.example/x", cap=100, operator_host=True)
    assert refused.value.reason == "address_refused"
    assert net.connected == []


def test_one_private_address_among_several_refuses_the_read(net: Net) -> None:
    net.addresses["mixed.example"] = [PUBLIC, ipaddress.ip_address("10.0.0.5")]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://mixed.example/x", cap=100)
    assert refused.value.reason == "address_refused"
    assert net.connected == []


def test_the_read_connects_to_the_address_it_checked_and_resolves_once(net: Net) -> None:
    net.answers.append(response())
    answer = outbound.read("https://example.org/state.json", cap=100)
    assert (answer.status, answer.body) == (200, b"hello")
    assert net.resolved == ["example.org"]
    assert net.connected == [("example.org", PUBLIC)]


# --- the URL ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/x",
        "https://example.org:8443/x",
        "https://user:pw@example.org/x",
        "ftp://example.org/x",
        "https:///x",
        "https://example.org:notaport/x",
    ],
)
def test_only_https_on_port_443_without_user_info(net: Net, url: str) -> None:
    with pytest.raises(outbound.Refused) as refused:
        outbound.read(url, cap=100)
    assert refused.value.reason == "url_invalid"
    assert net.resolved == []


def test_the_request_carries_the_user_agent_and_only_the_given_headers(net: Net) -> None:
    net.answers.append(response())
    outbound.read("https://example.org/a?b=c", cap=100, headers={"Accept": "application/json"})
    sent = net.sockets[0].sent.decode()
    assert sent.startswith("GET /a?b=c HTTP/1.1\r\n")
    assert "User-Agent: maity-hub\r\n" in sent
    assert "Accept: application/json\r\n" in sent
    assert "Authorization" not in sent and "Cookie" not in sent


# --- redirects -------------------------------------------------------------------------------


def test_with_no_redirects_allowed_even_one_on_the_same_host_is_refused(net: Net) -> None:
    net.answers += [response(301, b"", {"Location": "/moved"}), response(body=b"there")]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/old", cap=100, redirects=0)
    assert refused.value.reason == "redirect_refused"
    assert refused.value.same_host
    assert len(net.sockets) == 1


def test_a_body_refused_after_the_head_still_names_the_head(net: Net) -> None:
    net.answers.append(response(429, b"x", {"Content-Length": "1000", "Retry-After": "30"}))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "too_large"
    assert refused.value.answered is not None
    status, headers = refused.value.answered
    assert status == 429 and headers["retry-after"] == "30"


def test_a_read_refused_before_any_head_names_none(net: Net) -> None:
    net.addresses["example.org"] = [ipaddress.ip_address("127.0.0.1")]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.answered is None


def test_tls_is_1_2_at_least_with_the_certificate_and_host_name_checked() -> None:
    context = outbound.tls_context()
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


class StartingAt:
    """A stand-in for the context `ssl.create_default_context` makes, starting at a given
    minimum: the floor's arithmetic is tested without a real context ever set to an old
    version."""

    def __init__(self, minimum: ssl.TLSVersion) -> None:
        self.minimum_version = minimum
        self.options = 0


def starting_at(monkeypatch: pytest.MonkeyPatch, minimum: ssl.TLSVersion) -> None:
    monkeypatch.setattr(ssl, "create_default_context", lambda: StartingAt(minimum))


@pytest.mark.parametrize(
    "system",
    [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3, ssl.TLSVersion.MAXIMUM_SUPPORTED],
    ids=lambda version: version.name,
)
def test_the_tls_floor_never_lowers_a_stricter_minimum(
    monkeypatch: pytest.MonkeyPatch, system: ssl.TLSVersion
) -> None:
    """A system policy (or a Python) that already starts at or above TLS 1.2 keeps its
    minimum, `MAXIMUM_SUPPORTED` (a sentinel below every real version) included: the floor
    only raises it."""
    starting_at(monkeypatch, system)
    assert outbound.tls_context().minimum_version == system


# TLS 1.0 and 1.1 by their protocol numbers.
@pytest.mark.parametrize(
    "system",
    [ssl.TLSVersion.MINIMUM_SUPPORTED, ssl.TLSVersion(0x0301), ssl.TLSVersion(0x0302)],
    ids=["MINIMUM_SUPPORTED", "0x0301", "0x0302"],
)
def test_the_tls_floor_raises_a_lower_minimum_to_1_2(
    monkeypatch: pytest.MonkeyPatch, system: ssl.TLSVersion
) -> None:
    starting_at(monkeypatch, system)
    assert outbound.tls_context().minimum_version == ssl.TLSVersion.TLSv1_2


class Recording(StartingAt):
    """Records every assignment of the minimum."""

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "minimum_version":
            self.__dict__.setdefault("assigned", []).append(value)
        super().__setattr__(name, value)


@pytest.mark.parametrize(
    "system",
    [ssl.TLSVersion.MINIMUM_SUPPORTED, ssl.TLSVersion.TLSv1_3, ssl.TLSVersion.MAXIMUM_SUPPORTED],
    ids=lambda version: version.name,
)
def test_the_minimum_is_assigned_on_every_path(
    monkeypatch: pytest.MonkeyPatch, system: ssl.TLSVersion
) -> None:
    """Whether it raises the minimum or keeps it, `tls_context` assigns it: the static
    analysis that checks the hub's TLS sees a set minimum on every path."""
    made = Recording(system)
    made.__dict__["assigned"] = []
    monkeypatch.setattr(ssl, "create_default_context", lambda: made)
    outbound.tls_context()
    assert len(made.__dict__["assigned"]) == 1


def test_the_tls_context_warns_of_nothing() -> None:
    """No deprecated option is set: a read would warn every time."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        outbound.tls_context()


def test_the_watch_shuts_a_tls_socket_without_dropping_its_tls_object() -> None:
    """`SSLSocket.shutdown` sets `_sslobj` to None under the reading thread, whose next
    recv then reads the raw TLS records as plain bytes. The watch shuts the plain socket
    under it and leaves the TLS object in place. The socket is the reads' own TLS, never
    shaken hands: nothing is verified, so nothing needs switching off."""
    ours, theirs = socket.socketpair()
    try:
        tls = outbound.tls_context().wrap_socket(
            ours, server_hostname="example.org", do_handshake_on_connect=False
        )
        try:
            outbound._shut(tls)
            assert tls._sslobj is not None  # type: ignore[attr-defined]
            assert theirs.recv(1) == b""  # the connection is shut both ways
        finally:
            tls.close()
    finally:
        theirs.close()


class Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def shutdown(self, how: int) -> None:
        self.calls.append("shutdown")

    def close(self) -> None:
        self.calls.append("close")


def test_the_watch_shuts_what_it_holds_at_the_deadline_and_never_closes_it() -> None:
    watch = outbound._Watch(time.monotonic() + 60)
    sock = Recorder()
    watch.hold(sock)
    watch.expire()
    assert sock.calls == ["shutdown"]
    assert watch.expired


def test_a_socket_held_after_the_deadline_is_shut_as_it_is_held() -> None:
    """The gap between the handshake and the connection taking its socket: a deadline that
    passed there is not lost, the socket is shut the moment it is held."""
    watch = outbound._Watch(time.monotonic() + 60)
    watch.expire()
    sock = Recorder()
    watch.hold(sock)
    assert sock.calls == ["shutdown"]


def test_nothing_is_shut_once_the_request_has_ended_or_released_it() -> None:
    """The reading thread ends the watch (or releases a socket) before it closes: a timer
    firing after that never reaches a descriptor that may already belong to another
    connection."""
    watch = outbound._Watch(time.monotonic() + 60)
    released, ended = Recorder(), Recorder()
    watch.hold(released)
    watch.hold(ended)
    watch.release(released)
    watch.end()
    watch.expire()
    watch.hold(Recorder())
    assert released.calls == [] and ended.calls == []
    assert not watch.expired


def test_the_watch_cuts_a_handshake_dripped_past_the_deadline() -> None:
    """End to end through `_connect`: a server that starts a TLS record and then drips."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    stop = threading.Event()

    def drip() -> None:
        conn, _ = listener.accept()
        with contextlib.suppress(OSError):
            conn.sendall(b"\x16\x03\x03\x40\x00")
            while not stop.wait(0.05):
                conn.sendall(b"\x00")
        conn.close()

    threading.Thread(target=drip, daemon=True).start()
    watch = outbound._Watch(time.monotonic() + 0.5)
    outbound._current.watch = watch
    watch.start()
    start = time.monotonic()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(outbound, "PORT", listener.getsockname()[1])
            with pytest.raises((OSError, ssl.SSLError)):
                outbound._connect("example.org", ipaddress.ip_address("127.0.0.1"), 5.0)
    finally:
        watch.end()
        outbound._current.watch = None
        stop.set()
        listener.close()
    assert time.monotonic() - start < 2.0
    assert watch.expired


def test_the_connection_builds_no_tls_context_of_its_own() -> None:
    """The TLS is `_connect`'s; an `HTTPSConnection` would build a default context beside
    it that nothing uses."""
    connection = outbound._Connection("example.org", PUBLIC, time.monotonic() + 1.0)
    assert not isinstance(connection, http.client.HTTPSConnection)
    assert not hasattr(connection, "_context")


def test_the_connection_gets_what_is_left_of_the_reads_deadline_when_it_connects(
    net: Net, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline is the read's, not one restarted from when the connection was made."""
    given: list[float] = []
    net.answers.append(response())

    def connect(host: str, address: Any, timeout: float) -> FakeSocket:
        given.append(timeout)
        return net.connect(host, address, timeout)

    monkeypatch.setattr(outbound, "connector", connect)
    connection = outbound._Connection("example.org", PUBLIC, time.monotonic() + 1.0)
    time.sleep(0.3)
    connection.connect()
    assert given and given[0] <= 0.75


def test_a_connection_whose_deadline_passed_never_connects(net: Net) -> None:
    connection = outbound._Connection("example.org", PUBLIC, time.monotonic() - 0.1)
    with pytest.raises(TimeoutError):
        connection.connect()
    assert net.connected == []


def test_the_host_header_names_no_port(net: Net) -> None:
    net.answers.append(response())
    outbound.read("https://example.org/x", cap=100)
    assert b"\r\nHost: example.org\r\n" in net.sockets[0].sent


def test_a_body_to_the_end_of_its_stream_cut_by_the_deadline_is_no_answer(
    net: Net, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no declared length the body ends where the stream ends; when the watch shut
    the stream, that is the deadline, not the server finishing."""
    net.answers.append(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\npart")
    real = outbound._body

    def cut(*args: Any) -> bytes:
        data = real(*args)
        outbound._current.watch.expire()
        return data

    monkeypatch.setattr(outbound, "_body", cut)
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "timeout"


def cut_gzip() -> bytes:
    whole = gzip.compress(b"x" * 1000)
    return (
        b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nConnection: close\r\n\r\n"
        + whole[: len(whole) // 2]
    )


def test_a_gzip_body_to_the_end_of_its_stream_cut_by_the_deadline_is_a_timeout(
    net: Net, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gzip answer with no declared length whose stream the watch shut ends without its
    gzip end: the deadline cut it, so `timeout`, not `unavailable`."""
    net.answers.append(cut_gzip())
    real = outbound._body

    def cut(*args: Any) -> bytes:
        outbound._current.watch.expire()
        return real(*args)

    monkeypatch.setattr(outbound, "_body", cut)
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=10_000)
    assert refused.value.reason == "timeout"
    assert refused.value.answered is not None and refused.value.answered[0] == 200


def test_a_gzip_body_cut_short_before_the_deadline_is_unavailable(net: Net) -> None:
    net.answers.append(cut_gzip())
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=10_000)
    assert refused.value.reason == "unavailable"


def test_a_failure_after_the_watch_fired_is_a_timeout(
    net: Net, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a shut socket raises is the deadline's doing, whether or not the clock has
    passed the deadline by the time the reading thread looks."""

    def connect(host: str, address: Any, timeout: float) -> FakeSocket:
        outbound._current.watch.expire()
        raise ConnectionResetError("shut")

    monkeypatch.setattr(outbound, "connector", connect)
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "timeout"


@pytest.mark.parametrize(
    "headers",
    [
        {"Location": "https://elsewhere.example/x"},
        {"Location": "http://example.org/x"},
        {"Location": "https://example.org:8443/x"},
        {},
    ],
)
def test_a_redirect_refused_elsewhere_is_not_marked_same_host(
    net: Net, headers: dict[str, str]
) -> None:
    net.answers.append(response(302, b"", headers))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/old", cap=100, redirects=0)
    assert refused.value.reason == "redirect_refused"
    assert not refused.value.same_host


def test_a_redirect_on_the_same_host_is_followed(net: Net) -> None:
    net.answers += [response(301, b"", {"Location": "/moved"}), response(body=b"there")]
    answer = outbound.read("https://example.org/old", cap=100)
    assert answer.body == b"there"
    assert net.sockets[1].sent.startswith(b"GET /moved HTTP/1.1")
    assert net.resolved == ["example.org"]  # not resolved again


def test_more_than_three_redirects_are_refused(net: Net) -> None:
    net.answers += [response(302, b"", {"Location": f"/{n}"}) for n in range(4)]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/0", cap=100)
    assert refused.value.reason == "redirect_refused"
    assert len(net.connected) == 4


@pytest.mark.parametrize(
    "location",
    [
        "https://elsewhere.example/x",
        "http://example.org/x",
        "https://example.org:8443/x",
        "https://user@example.org/x",
    ],
)
def test_a_redirect_anywhere_else_is_refused(net: Net, location: str) -> None:
    net.answers.append(response(307, b"", {"Location": location}))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "redirect_refused"
    assert len(net.connected) == 1


# --- size, encoding, failures ----------------------------------------------------------------


def test_a_body_over_the_cap_is_refused(net: Net) -> None:
    net.answers.append(response(body=b"x" * 101))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "too_large"


def test_a_body_at_the_cap_is_read(net: Net) -> None:
    net.answers.append(response(body=b"x" * 100))
    assert outbound.read("https://example.org/x", cap=100).body == b"x" * 100


def test_the_cap_counts_decoded_bytes(net: Net) -> None:
    bomb = gzip.compress(b"\0" * 10_000_000)
    assert len(bomb) < 20_000
    net.answers.append(response(body=bomb, headers={"Content-Encoding": "gzip"}))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=1024 * 1024)
    assert refused.value.reason == "too_large"


def test_a_gzip_answer_is_decoded(net: Net) -> None:
    net.answers.append(response(body=gzip.compress(b"{}"), headers={"Content-Encoding": "gzip"}))
    assert outbound.read("https://example.org/x", cap=100).body == b"{}"


@pytest.mark.parametrize("coding", ["br", "deflate"])
def test_an_encoding_the_hub_did_not_ask_for_is_refused(net: Net, coding: str) -> None:
    net.answers.append(response(body=b"x", headers={"Content-Encoding": coding}))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "unavailable"


def test_a_chunked_answer_is_read(net: Net) -> None:
    raw = b"HTTP/1.1 200 X\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"
    net.answers.append(raw)
    assert outbound.read("https://example.org/x", cap=100).body == b"abcde"


def test_an_error_status_is_an_answer_for_the_caller(net: Net) -> None:
    net.answers.append(response(404, b"not here"))
    assert outbound.read("https://example.org/x", cap=100).status == 404


@pytest.mark.parametrize(
    ("error", "reason"),
    [(TimeoutError(), "timeout"), (ConnectionRefusedError(), "unavailable")],
)
def test_a_failed_connection_is_a_reason_code(
    monkeypatch: pytest.MonkeyPatch, net: Net, error: Exception, reason: str
) -> None:
    def fail(host: str, address: Any, timeout: float) -> None:
        raise error

    monkeypatch.setattr(outbound, "connector", fail)
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == reason


def test_a_garbled_answer_is_unavailable_and_quotes_nothing(net: Net) -> None:
    net.answers.append(b"SECRET-UPSTREAM-TEXT\r\n\r\n")
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "unavailable"
    assert "SECRET" not in str(refused.value)


def test_tests_never_reach_the_network() -> None:
    with pytest.raises(outbound.Refused):
        outbound.read("https://example.org/x", cap=100)


class DrippingSocket(FakeSocket):
    """A server that sends its status line, then one header byte at a time, forever; a
    close from another thread ends the read like a closed socket does."""

    def __init__(self) -> None:
        super().__init__(b"")
        self.closed = threading.Event()

    def makefile(self, mode: str, *args: Any, **kwargs: Any) -> Any:
        sock = self

        class Drip(io.RawIOBase):
            status = list(b"HTTP/1.1 200 X\r\n")

            def readable(self) -> bool:
                return True

            def readinto(self, buffer: Any) -> int:
                if self.status:
                    buffer[0] = self.status.pop(0)
                    return 1
                if sock.closed.wait(0.05):
                    raise OSError("closed")
                buffer[0] = ord("X")
                return 1

        return io.BufferedReader(Drip(), buffer_size=1)

    def shutdown(self, how: int) -> None:
        self.closed.set()

    def close(self) -> None:
        self.closed.set()


def test_a_server_that_drips_its_headers_meets_the_total_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(outbound, "TIMEOUT", 0.5)
    monkeypatch.setattr(outbound, "resolver", lambda host: [PUBLIC])
    monkeypatch.setattr(outbound, "connector", lambda host, address, timeout: DrippingSocket())
    started = time.monotonic()
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100)
    assert refused.value.reason == "timeout"
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    "body",
    [gzip.compress(b"{}" * 100)[:-12], gzip.compress(b"{}") + gzip.compress(b"[]")],
    ids=["truncated", "two-members"],
)
def test_a_gzip_stream_must_end_where_the_body_ends(net: Net, body: bytes) -> None:
    net.answers.append(response(body=body, headers={"Content-Encoding": "gzip"}))
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=1000)
    assert refused.value.reason == "unavailable"


def test_the_expected_host_is_the_only_one_the_url_may_name(net: Net) -> None:
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://evil.example/x", cap=100, host="example.org")
    assert refused.value.reason == "url_invalid"
    assert net.resolved == []
    net.answers.append(response())
    assert outbound.read("https://Example.ORG/x", cap=100, host="example.org").status == 200


async def _headers_of(route_headers: list[tuple[bytes, bytes]]) -> dict[bytes, bytes]:
    from maity_hub.middleware import _with_headers

    sent: list[Any] = []

    async def send(message: Any) -> None:
        sent.append(message)

    await _with_headers(send)(
        {"type": "http.response.start", "status": 200, "headers": route_headers}
    )
    return dict(sent[0]["headers"])


@pytest.mark.parametrize(
    ("chosen", "result"),
    [
        (b"private, max-age=21600", b"private, max-age=21600"),
        (b"public, max-age=31536000", b"no-store"),
        (b"max-age=60", b"no-store"),
        (None, b"no-store"),
    ],
)
def test_a_route_may_choose_only_the_image_caching(chosen: bytes | None, result: bytes) -> None:
    import asyncio

    given = [(b"content-type", b"image/png")]
    if chosen is not None:
        given.append((b"cache-control", chosen))
    assert asyncio.run(_headers_of(given))[b"cache-control"] == result


# --- a read with a deadline of its own (`timeout`, the decision model's call, §11.9) ---------


def test_without_a_timeout_a_read_resolves_first_in_its_own_thread_as_it_always_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The old path, unchanged for every read that passes no `timeout`: the name is resolved
    in the calling thread before the deadline starts, so a resolution longer than `TIMEOUT`
    does not cut the read, and the answer is the one `_one` made."""
    monkeypatch.setattr(outbound, "TIMEOUT", 0.3)
    threads: list[threading.Thread] = []

    def resolve(host: str) -> list[Any]:
        threads.append(threading.current_thread())
        time.sleep(0.5)
        return [PUBLIC]

    sockets: list[FakeSocket] = []

    def connect(host: str, address: Any, timeout: float) -> FakeSocket:
        assert timeout > 0.2  # the deadline started after the resolution
        sockets.append(FakeSocket(response()))
        return sockets[-1]

    monkeypatch.setattr(outbound, "resolver", resolve)
    monkeypatch.setattr(outbound, "connector", connect)
    answer = outbound.read("https://example.org/x", cap=100)
    assert answer == outbound.Answer(200, answer.headers, b"hello")
    assert answer.operator_network is False
    assert threads == [threading.current_thread()]


def test_with_a_timeout_the_deadline_covers_the_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    threads: list[threading.Thread] = []

    def resolve(host: str) -> list[Any]:
        threads.append(threading.current_thread())
        release.wait(5)
        return [PUBLIC]

    monkeypatch.setattr(outbound, "resolver", resolve)
    started = time.monotonic()
    try:
        with pytest.raises(outbound.Refused) as refused:
            outbound.read("https://example.org/x", cap=100, timeout=0.2)
    finally:
        release.set()
    assert refused.value.reason == "timeout"
    assert time.monotonic() - started < 2
    assert threads and threads[0] is not threading.current_thread()


def test_with_a_timeout_a_read_gets_what_the_resolution_left(net: Net) -> None:
    net.answers.append(response())
    assert outbound.read("https://example.org/x", cap=100, timeout=5).body == b"hello"
    assert net.resolved == ["example.org"]
    net.addresses["example.org"] = [ipaddress.ip_address("127.0.0.1")]
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100, timeout=5)
    assert refused.value.reason == "address_refused"


def test_a_resolution_error_under_a_timeout_is_the_resolvers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(host: str) -> list[Any]:
        raise outbound.Refused("unavailable")

    monkeypatch.setattr(outbound, "resolver", resolve)
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100, timeout=5)
    assert refused.value.reason == "unavailable"


def test_the_answer_says_when_it_needed_the_operators_list(net: Net) -> None:
    net.addresses["git.internal.example"] = [ipaddress.ip_address("10.0.0.5")]
    net.answers += [response(), response()]
    private = outbound.read("https://git.internal.example/x", cap=100, operator_host=True)
    assert (private.status, private.body, private.operator_network) == (200, b"hello", True)
    public = outbound.read("https://example.org/x", cap=100, operator_host=True)
    assert public.operator_network is False


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf")])
def test_a_timeout_that_is_not_finite_is_refused_before_anything_starts(
    monkeypatch: pytest.MonkeyPatch, net: Net, timeout: float
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(threading, "Thread", lambda *a, **kw: started.append(kw))
    net.answers.append(response())
    with pytest.raises(outbound.Refused) as refused:
        outbound.read("https://example.org/x", cap=100, timeout=timeout)
    assert refused.value.reason == "timeout"
    assert started == []
    assert net.resolved == [] and net.connected == []
