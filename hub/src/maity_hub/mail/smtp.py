"""One SMTP conversation per mail, with the settings in effect (docs/api.md §16.2, §16.3).

It connects only to the configured host and port. Under `starttls` the server must offer
STARTTLS: without it the send fails at stage `tls` and nothing is sent in clear, unless
the operator set the insecure `MAITY_SMTP_ALLOW_PLAINTEXT`. `AUTH` is never sent without
TLS. Certificates are always verified, against the system store or `MAITY_SMTP_CA_FILE`.

The outcome names the stage where it stopped and the server's reply, never a stack
trace; the username and the password, and their base64 forms, never appear in it.
"""

from __future__ import annotations

import base64
import contextlib
import logging
import re
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import Any, cast

from maity_hub import clock
from maity_hub.mail import headers
from maity_hub.mail.settings import Resolved, tls_refusal
from maity_hub.views import ts

log = logging.getLogger(__name__)

TIMEOUT = 20.0  # seconds for the whole conversation (§16.3)
MAX_DETAIL = 200
_REPLY = re.compile(r"^[2-5][0-9][0-9][ -]")


class _Stop(Exception):  # noqa: N818  a control-flow signal, not an error
    def __init__(self, stage: str, code: int | None = None, reply: bytes | str | None = None):
        super().__init__(stage)
        self.stage, self.code, self.reply = stage, code, reply


@dataclass(frozen=True)
class Outcome:
    ok: bool
    stage: str | None
    smtp_code: int | None
    detail: str | None
    at: datetime

    def view(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stage": self.stage,
            "smtp_code": self.smtp_code,
            "detail": self.detail,
            "at": ts(self.at),
        }


def send(resolved: Resolved, mail: EmailMessage, *, timeout: float = TIMEOUT) -> Outcome:
    """Hand `mail` to the configured server: one sender, one recipient, both from the
    message's checked addresses. The caller checked that the settings are complete.

    The whole conversation ends at `timeout` from the connection on, the name's resolution
    before it (§16.3): a timer shuts the connection then, whatever step it is in
    (`_Deadline`), so a server that answers a byte at a time cannot hold it."""
    sender = resolved.sender
    assert sender is not None and resolved.value("host")
    recipient = str(mail["To"].addresses[0].addr_spec)
    secrets = _secrets(resolved)
    watch = _Deadline(timeout)
    _current.watch = watch
    try:
        code, reply = _converse(resolved, sender.address, recipient, mail, watch)
    except _Stop as stop:
        # Past the deadline whatever ended the step: the timer's shutdown, or a step's own
        # socket timeout that came a moment before the timer ran.
        if watch.expired or watch.left() <= 0:
            return _outcome(False, "timeout", None, None, secrets)
        return _outcome(False, stop.stage, stop.code, stop.reply, secrets)
    finally:
        watch.end()
        _current.watch = None
        _current.addresses = []
    return _outcome(True, None, code, reply, secrets)


class _Deadline:
    """The deadline of one conversation, kept by a timer thread from `start` on, as
    `outbound._Watch` keeps a read's. The conversation holds every socket object it may block
    on (`hold`): each connect attempt's socket before it connects, the TLS socket before its
    handshake (`_HeldContext`). At the deadline every held socket is shut down both ways, which
    wakes whatever connect, read or handshake is blocked on it. Only the conversation closes
    its sockets, and it lets go of each (`release`, in `_SMTP.close` and on a failed attempt)
    before it closes it: holding, letting go, the deadline and the end take one lock, so the
    timer never shuts a socket that is being closed, and never a number the system gave to
    another connection. No descriptor number and no `os` call: socket objects only, which
    every platform shuts alike."""

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout
        self.deadline = float("inf")  # from `start`, after the name's resolution
        self.expired = False
        self._lock = threading.Lock()
        self._socks: list[Any] = []
        self._ended = False
        self._timer: threading.Timer | None = None

    def start(self) -> None:
        self.deadline = time.monotonic() + self.timeout
        with self._lock:
            if self._ended:
                return
            self._timer = threading.Timer(self.timeout, self.expire)
            self._timer.daemon = True
            self._timer.start()

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def hold(self, sock: Any) -> None:
        with self._lock:
            if self._ended:
                return
            if not any(held is sock for held in self._socks):
                self._socks.append(sock)
            if self.expired:
                _shut(sock)

    def release(self, sock: Any) -> None:
        """The conversation is about to close or hand over `sock`: no longer shut it."""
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
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._ended = True
            self._socks = []


def _shut(sock: Any) -> None:
    """Shut the connection under `sock` both ways; never close it. A TLS socket is shut
    through the plain socket's shutdown, as `outbound._shut` does: `SSLSocket.shutdown` drops
    the TLS object the conversation's thread is using."""
    with contextlib.suppress(OSError):
        if isinstance(sock, socket.socket):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        else:  # a test's fake socket
            sock.shutdown(socket.SHUT_RDWR)


# The `_Deadline` and the resolved addresses of the conversation the current thread holds,
# for `_get_socket` and `_HeldContext`.
_current = threading.local()


def _connect(port: int) -> socket.socket:
    """A connection to one of the addresses resolved before the deadline started, tried in
    turn, each attempt given only what is left of the conversation and held by its deadline
    before it connects; at the deadline no further one is tried."""
    watch: _Deadline = _current.watch
    addresses: list[Any] = _current.addresses
    failed: OSError | None = None
    for family, kind, proto, _, address in addresses:
        left = watch.left()
        if left <= 0 or watch.expired:
            raise TimeoutError("the conversation's time is up")
        try:
            # Inside the attempt: a family this host cannot open (no IPv6) moves on to the
            # next address, as `socket.create_connection` does.
            sock = socket.socket(family, kind, proto)
        except OSError as error:
            failed = error
            continue
        watch.hold(sock)
        try:
            sock.settimeout(left)
            sock.connect(address)
        except OSError as error:
            failed = error
            watch.release(sock)
            sock.close()
            continue
        return sock
    if watch.expired or watch.left() <= 0:
        raise TimeoutError("the conversation's time is up")
    raise failed or OSError(f"no address to connect to on port {port}")


class _HeldContext:
    """The TLS context as smtplib uses it (`wrap_socket`, for SMTP_SSL and for STARTTLS),
    wrapping with the handshake deferred until the TLS socket is held by the deadline, as
    `outbound._connect` does: wrapping takes the plain socket's descriptor, so the plain
    object can no longer be shut once wrapped."""

    def __init__(self, context: ssl.SSLContext) -> None:
        self.context = context

    def wrap_socket(self, sock: socket.socket, server_hostname: str) -> ssl.SSLSocket:
        watch: _Deadline = _current.watch
        watch.release(sock)  # wrapping hands its descriptor to the TLS socket
        try:
            tls = self.context.wrap_socket(
                sock, server_hostname=server_hostname, do_handshake_on_connect=False
            )
        except BaseException:
            sock.close()
            raise
        watch.hold(tls)
        try:
            left = watch.left()
            if left <= 0 or watch.expired:
                raise TimeoutError("the conversation's time is up")
            tls.settimeout(left)
            tls.do_handshake()
        except BaseException:
            watch.release(tls)
            tls.close()
            raise
        return tls


# `_get_socket` is the one place smtplib opens its connection (and, for SMTP_SSL, wraps it);
# `close` the one place it closes it. typeshed does not declare `_get_socket`, hence the
# ignores.


class _Released:
    """smtplib's own close, after letting go of the socket (`_Deadline.release`)."""

    sock: Any

    def close(self) -> None:
        watch: _Deadline | None = getattr(_current, "watch", None)
        if watch is not None and self.sock is not None:
            watch.release(self.sock)
        super().close()  # type: ignore[misc]


class _SMTP(_Released, smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _connect(port)


class _SMTPS(_Released, smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        name = self._host  # type: ignore[attr-defined]  # the name the constructor was given
        wrapped: socket.socket = self.context.wrap_socket(_connect(port), server_hostname=name)
        return wrapped


def _local_hostname() -> str:
    """The name the hub gives in EHLO and HELO, as smtplib finds it when it is given none
    (`SMTP.__init__`): the fully qualified name, else a domain literal of the host's address.
    Found here, before the conversation's time starts, since a name lookup cannot be
    interrupted by the deadline's shutdown."""
    fqdn = socket.getfqdn()
    if "." in fqdn:
        return fqdn
    addr = "127.0.0.1"
    with contextlib.suppress(socket.gaierror):
        addr = socket.gethostbyname(socket.gethostname())
    return f"[{addr}]"


def _converse(
    resolved: Resolved,
    sender: str,
    recipient: str,
    mail: EmailMessage,
    watch: _Deadline,
) -> tuple[int, bytes]:
    host, port, tls = resolved.value("host"), resolved.value("port"), resolved.value("tls")
    # smtplib takes a context and calls its `wrap_socket` only (SMTP_SSL, STARTTLS).
    context = cast(
        ssl.SSLContext,
        _HeldContext(
            ssl.create_default_context(
                cafile=str(resolved.env.ca_file) if resolved.env.ca_file else None
            )
        ),
    )

    def remaining() -> float:
        left = watch.left()
        if left <= 0 or watch.expired:
            raise _Stop("timeout")
        return left

    def answered() -> None:
        """A reply the deadline cut is none: smtplib returns a reply line the shutdown ended
        early (`250` without its end) as if it were whole."""
        if watch.expired:
            raise _Stop("timeout")

    if tls_refusal(resolved):
        raise _Stop("tls")  # never in clear to a host that is not loopback (§16.2)
    try:
        # Resolved once, here: the connection goes to these addresses (`_connect`), and the
        # conversation's time starts after it (§16.3).
        _current.addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise _Stop("resolve") from None
    # The hub's own EHLO name, looked up before the time starts too: given to the
    # constructor, smtplib looks up nothing after the connection (its EHLO, HELO and the
    # EHLO after STARTTLS use it as given).
    local = _local_hostname()
    watch.start()
    stage = "connect"
    client: smtplib.SMTP
    try:
        # The host goes into the constructor: smtplib verifies the certificate against
        # the name it connected to.
        if tls == "implicit":
            client = _SMTPS(host, port, local_hostname=local, timeout=remaining(), context=context)
        else:
            client = _SMTP(host, port, local_hostname=local, timeout=remaining())
    except smtplib.SMTPConnectError as error:
        raise _Stop(stage, error.smtp_code, error.smtp_error) from None
    except ssl.SSLError:
        raise _Stop("tls") from None
    except TimeoutError:
        raise _Stop("timeout") from None
    except (smtplib.SMTPException, OSError):
        if watch.expired:
            raise _Stop("timeout") from None
        raise _Stop(stage) from None
    try:
        answered()  # the greeting
        _step(client, remaining)
        code, reply = client.ehlo()
        answered()
        if code != 250:
            raise _Stop(stage, code, reply)
        secure = tls == "implicit"
        if tls == "starttls":
            stage = "tls"
            if client.has_extn("starttls"):
                _step(client, remaining)
                try:
                    code, reply = client.starttls(context=context)
                except smtplib.SMTPResponseException as error:
                    raise _Stop(stage, error.smtp_code, error.smtp_error) from None
                except (ssl.SSLError, ssl.CertificateError):
                    raise _Stop(stage) from None
                secure = True
                _step(client, remaining)
                code, reply = client.ehlo()
                answered()
                if code != 250:
                    raise _Stop(stage, code, reply)
            elif resolved.env.allow_plaintext:
                log.warning(
                    "mail: %s offers no STARTTLS; sending in clear because "
                    "MAITY_SMTP_ALLOW_PLAINTEXT is set (insecure)",
                    host,
                )
            else:
                log.error("mail: %s offers no STARTTLS; nothing was sent", host)
                raise _Stop(stage)
        username = resolved.value("username")
        if username:
            stage = "auth"
            if not secure or resolved.password is None:
                raise _Stop(stage)
            _step(client, remaining)
            try:
                code, reply = client.login(username, resolved.password)
                answered()
            except smtplib.SMTPAuthenticationError as error:
                raise _Stop(stage, error.smtp_code, error.smtp_error) from None
            except (smtplib.SMTPException, UnicodeError):
                # Never the exception's text: an encoding error quotes the password.
                raise _Stop(stage) from None
        stage = "mail_from"
        _step(client, remaining)
        code, reply = client.mail(sender)
        answered()
        if code != 250:
            raise _Stop(stage, code, reply)
        stage = "rcpt_to"
        _step(client, remaining)
        code, reply = client.rcpt(recipient)
        answered()
        if code not in (250, 251):
            raise _Stop(stage, code, reply)
        stage = "data"
        _step(client, remaining)
        code, reply = client.data(mail.as_bytes())
        answered()  # never a cut `250` taken for the server's acceptance
        if code != 250:
            raise _Stop(stage, code, reply)
        with contextlib.suppress(smtplib.SMTPException, OSError):
            client.quit()  # the mail is accepted; a lost goodbye changes nothing
        return code, reply
    except TimeoutError:
        raise _Stop("timeout") from None
    except smtplib.SMTPResponseException as error:
        raise _Stop(stage, error.smtp_code, error.smtp_error) from None
    except (smtplib.SMTPException, OSError, UnicodeError):
        raise _Stop(stage) from None
    finally:
        with contextlib.suppress(OSError):
            client.close()  # lets go of its socket first (`_Released`)
        watch.end()


def _step(client: smtplib.SMTP, remaining: Any) -> None:
    """Give the next exchange only what is left of the whole conversation's time."""
    if client.sock is not None:
        client.sock.settimeout(remaining())


def _secrets(resolved: Resolved) -> list[str]:
    username, password = resolved.value("username"), resolved.password
    plain = [s for s in (username, password) if s]
    forms = list(plain)
    for value in plain:
        forms.append(base64.b64encode(value.encode()).decode())
    if username and password:
        forms.append(base64.b64encode(f"\0{username}\0{password}".encode()).decode())
    return sorted(forms, key=len, reverse=True)  # the longest first: no partial leftovers


def _outcome(
    ok: bool, stage: str | None, code: int | None, reply: bytes | str | None, secrets: list[str]
) -> Outcome:
    detail = None
    if code is not None and 200 <= code <= 599 and reply is not None:
        text = reply.decode("utf-8", "replace") if isinstance(reply, bytes) else reply
        line = f"{code} {text.splitlines()[0] if text else ''}"
        if _REPLY.match(line):
            detail = headers.clean(line[4:])
            for value in secrets:
                detail = detail.replace(value, "…")
            detail = detail[:MAX_DETAIL]
    elif code is not None and not 200 <= code <= 599:
        code = None
    return Outcome(ok, stage, code, detail, clock.now())
