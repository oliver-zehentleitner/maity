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
import os
import re
import smtplib
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import Any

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

    The whole conversation ends at `timeout`: a timer shuts the connection then, whatever
    step it is in (`_Deadline`), so a server that answers a byte at a time cannot hold it."""
    sender = resolved.sender
    assert sender is not None and resolved.value("host")
    recipient = str(mail["To"].addresses[0].addr_spec)
    secrets = _secrets(resolved)
    deadline = time.monotonic() + timeout
    watch = _Deadline(deadline)
    watch.start()
    _current.watch = watch
    try:
        code, reply = _converse(resolved, sender.address, recipient, mail, deadline, watch)
    except _Stop as stop:
        if watch.expired:
            return _outcome(False, "timeout", None, None, secrets)
        return _outcome(False, stop.stage, stop.code, stop.reply, secrets)
    finally:
        watch.end()
        _current.watch = None
    return _outcome(True, None, code, reply, secrets)


class _Deadline:
    """The deadline of one conversation, kept by a timer thread. The conversation holds its
    connection's descriptor as soon as the TCP connection stands (`_get_socket`), before a TLS
    handshake: the descriptor stays the same through the TLS wrap and STARTTLS, so the one
    shutdown at the deadline wakes whatever read or handshake is blocked on it. Holding, the
    deadline and the end take one lock; nothing is shut once the conversation has ended
    (`end`, before it closes), and a descriptor is shut only while it is still the socket
    that was held (its inode), never one the system has given to another connection."""

    def __init__(self, deadline: float) -> None:
        self.expired = False
        self._lock = threading.Lock()
        self._held: list[tuple[int, int]] = []
        self._ended = False
        self._timer = threading.Timer(max(deadline - time.monotonic(), 0.0), self.expire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def hold(self, sock: socket.socket) -> None:
        with contextlib.suppress(OSError):
            held = (sock.fileno(), os.fstat(sock.fileno()).st_ino)
            with self._lock:
                if self._ended:
                    return
                self._held.append(held)
                if self.expired:
                    _shut(*held)

    def expire(self) -> None:
        with self._lock:
            if self._ended:
                return
            self.expired = True
            for held in self._held:
                _shut(*held)

    def end(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._ended = True
            self._held = []


def _shut(fd: int, inode: int) -> None:
    """Shut the connection on `fd` in both directions, never closing it: the conversation's
    own thread closes its sockets."""
    with contextlib.suppress(OSError):
        if os.fstat(fd).st_ino != inode:
            return
        sock = socket.socket(fileno=fd)
        try:
            sock.shutdown(socket.SHUT_RDWR)
        finally:
            sock.detach()  # the descriptor stays the conversation's


# The `_Deadline` of the conversation the current thread holds, for `_get_socket`.
_current = threading.local()


def _held(sock: socket.socket) -> socket.socket:
    watch: _Deadline | None = getattr(_current, "watch", None)
    if watch is not None:
        watch.hold(sock)
    return sock


# `_get_socket` is the one place smtplib opens its connection (and, for SMTP_SSL, wraps it);
# typeshed does not declare it, hence the ignores.


class _SMTP(smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _held(super()._get_socket(host, port, timeout))  # type: ignore[misc]


class _SMTPS(smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        # The plain connection is held before the handshake; the TLS socket keeps its
        # descriptor.
        plain = _held(smtplib.SMTP._get_socket(self, host, port, timeout))  # type: ignore[attr-defined]
        name = self._host  # type: ignore[attr-defined]  # the name the constructor was given
        wrapped: socket.socket = self.context.wrap_socket(plain, server_hostname=name)
        return wrapped


def _converse(
    resolved: Resolved,
    sender: str,
    recipient: str,
    mail: EmailMessage,
    deadline: float,
    watch: _Deadline,
) -> tuple[int, bytes]:
    host, port, tls = resolved.value("host"), resolved.value("port"), resolved.value("tls")
    context = ssl.create_default_context(
        cafile=str(resolved.env.ca_file) if resolved.env.ca_file else None
    )

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise _Stop("timeout")
        return left

    if tls_refusal(resolved):
        raise _Stop("tls")  # never in clear to a host that is not loopback (§16.2)
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise _Stop("resolve") from None
    stage = "connect"
    client: smtplib.SMTP
    try:
        # The host goes into the constructor: smtplib verifies the certificate against
        # the name it connected to.
        if tls == "implicit":
            client = _SMTPS(host, port, timeout=remaining(), context=context)
        else:
            client = _SMTP(host, port, timeout=remaining())
    except smtplib.SMTPConnectError as error:
        raise _Stop(stage, error.smtp_code, error.smtp_error) from None
    except ssl.SSLError:
        raise _Stop("tls") from None
    except TimeoutError:
        raise _Stop("timeout") from None
    except (smtplib.SMTPException, OSError):
        raise _Stop(stage) from None
    try:
        _step(client, remaining)
        code, reply = client.ehlo()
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
            except smtplib.SMTPAuthenticationError as error:
                raise _Stop(stage, error.smtp_code, error.smtp_error) from None
            except (smtplib.SMTPException, UnicodeError):
                # Never the exception's text: an encoding error quotes the password.
                raise _Stop(stage) from None
        stage = "mail_from"
        _step(client, remaining)
        code, reply = client.mail(sender)
        if code != 250:
            raise _Stop(stage, code, reply)
        stage = "rcpt_to"
        _step(client, remaining)
        code, reply = client.rcpt(recipient)
        if code not in (250, 251):
            raise _Stop(stage, code, reply)
        stage = "data"
        _step(client, remaining)
        code, reply = client.data(mail.as_bytes())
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
        watch.end()  # before the close: the timer never touches a closed descriptor
        with contextlib.suppress(OSError):
            client.close()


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
