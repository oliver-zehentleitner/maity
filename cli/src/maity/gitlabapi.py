"""A small client for GitLab's REST API, for the calls maity makes itself (`maity glab`,
tsk-4tsssng2mzkt; docs/design/gitlab-agent-side.md, Q1 (A) and "The transport").

Standard library only. What is sent goes through an `Opener`, a function from one `Call` to one
`Reply`: the real one (`urllib_opener`) speaks https, and a test gives its own and sees every
request whole, so no test needs a network.

The transport's rules, which hold for every call:

- `https://<host>/api/v4/projects/<path>` of the one host and project the client was made
  for, port 443, no path prefix. The project's path goes into the URL percent-encoded as a
  whole, each `/` as `%2F`.
- The server's certificate is checked against the system's trust store only (`trust_context`):
  `SSL_CERT_FILE` and `SSL_CERT_DIR` of maity's environment are not read, since a trust root
  planted there would let another server take the token. The store is looked up when the
  first call is about to be sent, not before; without one nothing is sent. The proxy
  variables are used as they are set: through a proxy the server is still verified.
- No redirect is followed: a redirect is "no answer" (`Unreached`), so the token goes to the
  one host and nowhere else.
- One time limit per call and one for the client's whole life (`CALL_TIMEOUT`, the `end` it is
  given); an answer's body is read up to `ANSWER_MAX` bytes, a longer one is no answer. An
  answer counts only when its body was read to its end by the call's limit: the time is asked
  after each read of the body as well as before, and each read's socket timeout is what is
  left of the limit (`_read`). The limit decides what counts as an answer; it is not a bound
  on how long a call can take. Up to the answer's head each wait on the socket (each address
  tried, the handshake, each read of the head) has the call's timeout, not their sum, and
  inside a chunked body `http.client` reads its framing lines in loops of its own. An answer
  such a wait made late is refused once it returns.
- The token is a `forgetoken.Token`: it is put into its header only where the request is sent,
  and no `Call` or exception here carries its text. An `Unreached` names the kind of failure
  in fixed words, never the text of the exception it came from.
- An answer that repeats the token's text is handed on with REDACTED in its place, twice over.
  In the body as it came, for whatever reads the bytes (an error page, a body that is no
  JSON). And in what `Reply.object` gives: every string of the decoded value, keys included,
  at any depth, after JSON's decoding, since JSON can spell one string in many ways and only
  the decoded string says what a caller would show. The match is the token's exact text: the
  same letters in another case are not the token. A number is left as it is; no caller shows
  one of an answer's.

Every name GitLab gives or takes that maity relies on is a constant below, each in this one
place. They are from GitLab's documentation and the design file, and none was run against a
GitLab from here: the test bed confirms them (the pull request's text lists them).
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from email.message import Message
from typing import Any

from maity.forgetoken import WORD, Token

API = "/api/v4"
TOKEN_HEADER = "PRIVATE-TOKEN"  # noqa: S105 - a header's name, as the hub's client sends it
CALL_TIMEOUT = 20.0  # seconds for one call
ANSWER_MAX = 1024 * 1024  # bytes of one answer's body
REDACTED = WORD.encode("ascii")  # what stands in an answer where it repeated the token

# --- GitLab's names (documentation and the design file; the test bed confirms them) ---------
# A project (`GET /projects/<path>`).
PROJECT_ID = "id"
PROJECT_PATH = "path_with_namespace"
MERGE_METHOD = "merge_method"
MERGE_METHOD_FF = "ff"  # fast-forward; the others are `merge` and `rebase_merge`
SQUASH_OPTION = "squash_option"
SQUASH_ALLOWED = ("always", "default_on", "default_off")  # `never` and anything else refuse
MERGE_TRAINS = "merge_trains_enabled"  # absent or null on the free feature set
# A merge request (`GET /projects/<path>/merge_requests/<iid>`).
MR_IID = "iid"
MR_PROJECT = "project_id"
MR_TARGET_PROJECT = "target_project_id"
MR_STATE = "state"
MR_OPENED = "opened"
MR_MERGED = "merged"
MR_DRAFT = "draft"
MR_SHA = "sha"  # the head of the source branch
MR_STATUS = "detailed_merge_status"
STATUS_MERGEABLE = "mergeable"
STATUS_NEED_REBASE = "need_rebase"
STATUS_CI = "ci_must_pass"
STATUS_DISCUSSIONS = "discussions_not_resolved"
MR_SQUASH_COMMIT = "squash_commit_sha"  # in the merge call's answer
# The merge call (`PUT /projects/<path>/merge_requests/<iid>/merge`), its parameters as a JSON
# object.
MERGE_SHA = "sha"
MERGE_SQUASH = "squash"
MERGE_MESSAGE = "squash_commit_message"
# What the merge call answers for a head that is no longer the source branch's, and for a
# merge request it will not merge now.
STATUS_STALE_SHA = 409
STATUS_NOT_MERGEABLE = (405, 406, 422)
# Parameters and a path maity never sends, on any path: merging later, by GitLab's choice of
# the moment, and a server-side rebase, which makes a head nobody reviewed. Named here so that
# the tests can look for them in every request.
NEVER_SENT = ("merge_when_pipeline_succeeds", "auto_merge")
NEVER_CALLED = "/rebase"


class Unreached(Exception):
    """GitLab gave no answer maity takes: no connection, a timeout, a certificate it does not
    trust, a redirect, a body over the limit. The text is fixed words."""


@dataclass(frozen=True)
class Call:
    """One request. The token is not among `headers`: the opener adds it as TOKEN_HEADER when
    it sends, so showing a Call shows no token."""

    method: str
    url: str
    token: Token
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None


@dataclass(frozen=True)
class Reply:
    """One answer: the status and the body, at most ANSWER_MAX bytes. `token` is the token
    the call was sent with, when the client (`GitLab`) hands the answer on: `object` then
    gives no string that holds it."""

    status: int
    body: bytes = b""
    token: Token | None = field(default=None, repr=False, compare=False)

    def object(self) -> dict[str, Any] | None:
        """The body as a JSON object, or None when it is no JSON or not an object. Every
        string in it, keys included, has REDACTED where the decoded text held the token."""
        try:
            parsed = json.loads(self.body)
            if self.token is not None:
                parsed = _blanked(parsed, self.token)
        except (ValueError, RecursionError):
            return None
        return parsed if isinstance(parsed, dict) else None


def _blanked(value: Any, token: Token) -> Any:
    """A decoded JSON value with the token's text out of every string, keys included. A
    string that would hold the token again after the replacement (a token that overlaps the
    word put in its place) is the word alone."""
    if isinstance(value, str):
        if not token.within(value):
            return value
        shown = token.blanked(value)
        return WORD if token.within(shown) else shown
    if isinstance(value, list):
        return [_blanked(item, token) for item in value]
    if isinstance(value, dict):
        return {_blanked(key, token): _blanked(item, token) for key, item in value.items()}
    return value


Opener = Callable[[Call, float], Reply]


NO_TRUST_STORE = "this system has no trust store to check GitLab's certificate against"
WINDOWS_STORES = ("CA", "ROOT")  # the system stores Python's own default context reads there


def _for_servers(entries: Iterable[tuple[bytes, str, set[str] | bool]]) -> list[bytes]:
    """Of a Windows store's entries (`ssl.enum_certificates`), the certificates the system
    trusts for checking a server, each as DER: X.509 only, trusted for every purpose or for
    server authentication by name."""
    oid = ssl.Purpose.SERVER_AUTH.oid
    return [
        cert
        for cert, encoding, trust in entries
        if encoding == "x509_asn"
        and (trust is True or (not isinstance(trust, bool) and oid in trust))
    ]


def _windows_roots() -> list[bytes] | None:
    """What Windows' own certificate stores hold for checking a server, as DER; None on every
    other system. Windows has no OpenSSL file or directory of trust roots: Python reads these
    stores there (`SSLContext.load_default_certs`), and then OpenSSL's default paths as well,
    which `SSL_CERT_FILE` and `SSL_CERT_DIR` name. Only the stores are read here."""
    if sys.platform != "win32":
        return None
    found: list[bytes] = []
    for store in WINDOWS_STORES:
        try:
            found.extend(_for_servers(ssl.enum_certificates(store)))
        except OSError:  # a store this user may not list: the other one may still do
            continue
    return found


def trust_context() -> ssl.SSLContext:
    """A TLS context that verifies the server and its name against the system's trust store
    and no other: OpenSSL's file and directory as it was built to find them, or on Windows the
    system's certificate stores. Never what `SSL_CERT_FILE` or `SSL_CERT_DIR` name:
    `ssl.create_default_context` would read those two from maity's environment. A system
    without a trust store is an Unreached; there is no context that verifies less."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # verifies the chain and the host name
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    roots = _windows_roots()
    if roots is not None:
        loaded = 0
        for der in roots:
            try:
                context.load_verify_locations(cadata=der)
            except (ssl.SSLError, ValueError):  # one entry OpenSSL does not take
                continue
            loaded += 1
        if not loaded:
            raise Unreached(NO_TRUST_STORE)
        return context
    paths = ssl.get_default_verify_paths()
    cafile = paths.openssl_cafile if os.path.isfile(paths.openssl_cafile) else None
    capath = paths.openssl_capath if os.path.isdir(paths.openssl_capath) else None
    if cafile is None and capath is None:
        raise Unreached(NO_TRUST_STORE)
    try:
        context.load_verify_locations(cafile=cafile, capath=capath)
    except (OSError, ssl.SSLError):
        raise Unreached("this system's trust store could not be read") from None
    return context


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following a redirect would carry the token to wherever it points."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise Unreached(f"GitLab answered with a redirect (HTTP {code}), which is not followed")


def _socket(stream: Any) -> Any:
    """The socket under an answer as urllib hands it over (an `HTTPResponse`, or an
    `HTTPError` around one): its buffered reader's `SocketIO`, as the hub's client finds it
    (`hub._socket`). None for any other object (a test's stream) and once the body was read
    to its end. `http.client` has no public name for it; without it a read is bounded by the
    timeout the connection was opened with, and the check after the read still holds."""
    layer = stream
    for _ in range(4):  # HTTPError → HTTPResponse → BufferedReader → SocketIO
        if layer is None:
            return None
        sock = getattr(layer, "_sock", None)
        if sock is not None:
            return sock
        layer = getattr(layer, "raw", None) or getattr(layer, "fp", None)
    return None


def _read(stream: Any, end: float) -> bytes:
    """The body of an answer, at most ANSWER_MAX bytes, and only what came by `end`
    (time.monotonic).

    The time is asked before each read and after it. A read is begun only with time left, and
    its socket's timeout is set to that time, so the read waits no longer; where the stream
    has `read1` it is one read of the socket, not a wait for a full chunk. What a read gave
    after `end`, bytes or the body's end, is no answer: nothing of it is kept. A read that
    returned exactly at `end` counts.

    Not bounded by `end`: `http.client`'s own reading inside one such read of a chunked body
    (a chunk's size line, the trailer lines after the last chunk). Each wait on the socket in
    there is bounded by the timeout set before the read, their number is not, so a server that
    sends those lines a byte at a time can hold the read past `end`. What such a read returns
    is then late and refused like any other; the call's length is what is not held."""
    chunks: list[bytes] = []
    size = 0
    step = getattr(stream, "read1", None) or stream.read
    while size <= ANSWER_MAX:
        left = end - time.monotonic()
        if left <= 0:
            raise Unreached("GitLab did not finish its answer in time")
        sock = _socket(stream)
        if sock is not None:
            sock.settimeout(left)
        chunk = step(min(65536, ANSWER_MAX + 1 - size))
        if time.monotonic() > end:
            raise Unreached("GitLab did not finish its answer in time")
        if not chunk:
            # `read1` ends a body cut short before its Content-Length with no bytes, not
            # with the IncompleteRead `read` raises: the answer broke off all the same.
            expected = getattr(stream, "length", None)
            if type(expected) is int and expected > 0:
                raise http.client.IncompleteRead(b"", expected)
            break
        chunks.append(chunk)
        size += len(chunk)
    if size > ANSWER_MAX:
        raise Unreached(f"GitLab's answer is larger than {ANSWER_MAX} bytes; not read")
    return b"".join(chunks)


def urllib_opener() -> Opener:
    """The opener that speaks to GitLab: https with `trust_context`, no redirect followed, the
    token added as TOKEN_HEADER here and nowhere else. An HTTP error status is a Reply like
    any other; everything that is no answer is an Unreached, said by its kind only.

    The trust store is looked up when the first call is about to be sent, once, and not when
    the opener is made: before the request exists and the token is put into it, so a system
    without a trust store refuses with nothing sent."""
    directors: list[urllib.request.OpenerDirector] = []

    def send(call: Call, timeout: float) -> Reply:
        if not call.url.startswith("https://"):
            raise Unreached("GitLab's API is called over https only")
        if not directors:
            directors.append(
                urllib.request.build_opener(
                    _NoRedirect, urllib.request.HTTPSHandler(context=trust_context())
                )
            )
        director = directors[0]
        end = time.monotonic() + timeout
        try:
            request = urllib.request.Request(  # noqa: S310 - https only, checked above
                call.url, data=call.body, method=call.method
            )
            for name, value in call.headers.items():
                request.add_header(name, value)
            request.add_header(TOKEN_HEADER, call.token.reveal())
            try:
                response = director.open(request, timeout=timeout)
            except urllib.error.HTTPError as exc:
                try:
                    return Reply(exc.code, _read(exc, end))
                finally:
                    exc.close()
            with response:
                return Reply(response.status, _read(response, end))
        except Unreached:
            raise
        except TimeoutError:
            raise Unreached("GitLab did not answer in time") from None
        except ssl.SSLError:
            raise Unreached(
                "the connection to GitLab could not be secured (its certificate is not one"
                " this system trusts, or TLS failed)"
            ) from None
        except urllib.error.URLError as exc:
            # The reason's class only: its text can quote what was sent.
            cause = exc.reason
            if isinstance(cause, ssl.SSLError):
                raise Unreached(
                    "the connection to GitLab could not be secured (its certificate is not"
                    " one this system trusts, or TLS failed)"
                ) from None
            if isinstance(cause, TimeoutError):
                raise Unreached("GitLab did not answer in time") from None
            raise Unreached("GitLab could not be reached (no connection)") from None
        except (OSError, http.client.HTTPException, ValueError):
            raise Unreached("GitLab could not be reached (the exchange broke off)") from None

    return send


class GitLab:
    """The API of one project on one host, with one token, until `end` (time.monotonic)."""

    def __init__(
        self, host: str, path: str, token: Token, end: float, opener: Opener | None = None
    ) -> None:
        self._base = f"https://{host}{API}/projects/{urllib.parse.quote(path, safe='')}"
        self._token = token
        self._end = end
        self._opener = opener

    def _send(self, method: str, rest: str, payload: dict[str, Any] | None = None) -> Reply:
        left = self._end - time.monotonic()
        if left <= 0:
            raise Unreached("GitLab did not answer within the command's time")
        headers = {"Accept": "application/json"}
        body: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        if self._opener is None:
            self._opener = urllib_opener()
        call = Call(method, self._base + rest, self._token, headers, body)
        reply = self._opener(call, min(CALL_TIMEOUT, left))
        if len(reply.body) > ANSWER_MAX:
            raise Unreached(f"GitLab's answer is larger than {ANSWER_MAX} bytes; not read")
        # An answer that repeats the token (an echo of the request, an error page) is taken
        # without it. Here in the bytes, for a reader of the body as it came; and the Reply
        # carries the token, so that `object` takes it out of the decoded strings too, where
        # an escape or another encoding spelled it in other bytes than these.
        body = reply.body
        secret = self._token.reveal().encode("utf-8")
        if secret and secret in body:
            body = body.replace(secret, REDACTED)
        return Reply(reply.status, body, self._token)

    def project(self) -> Reply:
        """`GET /projects/<path>`."""
        return self._send("GET", "")

    def merge_request(self, iid: int) -> Reply:
        """`GET /projects/<path>/merge_requests/<iid>`."""
        return self._send("GET", f"/merge_requests/{_iid(iid)}")

    def merge(self, iid: int, sha: str, message: str) -> Reply:
        """`PUT /projects/<path>/merge_requests/<iid>/merge`: a squash merge of exactly the
        head `sha`, with `message` as the squash commit's. The three parameters and no other:
        GitLab refuses once the source branch's head is no longer `sha`, nothing is queued for
        later, and the source branch is left as it is."""
        payload = {MERGE_SHA: sha, MERGE_SQUASH: True, MERGE_MESSAGE: message}
        return self._send("PUT", f"/merge_requests/{_iid(iid)}/merge", payload)


def _iid(iid: int) -> str:
    """A merge request's iid for the path: an integer from 1 up, never a boolean. Anything
    else is the caller's mistake (a command checks what its user typed before it calls)."""
    if type(iid) is not int or iid < 1:
        raise ValueError(f"a merge request's iid is an integer from 1 up, not {iid!r}")
    return str(iid)
