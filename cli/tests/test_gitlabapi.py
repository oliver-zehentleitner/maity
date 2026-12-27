"""The GitLab client (gitlabapi, tsk-4tsssng2mzkt): what it sends, to which address, and that
the token is in nothing it shows or raises. No test reaches a network: the client is given an
opener, and the real opener's director is replaced by one that answers or fails as told.
"""

from __future__ import annotations

import http.client
import io
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from maity import gitlabapi
from maity.forgetoken import Token
from maity.gitlabapi import Call, GitLab, Reply, Unreached

HOST = "gitlab.example.org"
TOKEN = "made-up-firstvalueforthesetests-0001"  # in no forge's token shape: a token is opaque
NEEDLE = "firstvalueforthesetests"
SHA = "4a59187965ed2fca8c6ecb874d053823ba14ce91"


def leaked(*texts: str) -> bool:
    """Whether the token is in any of `texts`. A bool, so a failing assertion shows no text."""
    return any(NEEDLE in text for text in texts)


class Seen:
    """An opener that writes down each call and answers `reply`."""

    def __init__(self, reply: Reply | Exception = Reply(200, b"{}")) -> None:  # noqa: B008
        self.reply = reply
        self.calls: list[tuple[Call, float]] = []

    def __call__(self, call: Call, timeout: float) -> Reply:
        self.calls.append((call, timeout))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def client(path: str = "group/project", seen: Seen | None = None, within: float = 60) -> GitLab:
    return GitLab(HOST, path, Token(TOKEN), time.monotonic() + within, seen or Seen())


# --- what is sent -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "encoded"),
    [
        ("group/project", "group%2Fproject"),
        ("group/sub/deeper/project", "group%2Fsub%2Fdeeper%2Fproject"),
        ("g.r-o_u.p/p.r-o_j", "g.r-o_u.p%2Fp.r-o_j"),
    ],
)
def test_the_three_calls_go_to_the_one_project_by_its_encoded_path(path: str, encoded: str) -> None:
    seen = Seen()
    api = client(path, seen)
    api.project()
    api.merge_request(7)
    api.merge(7, SHA, "subject\n\nbody")
    base = f"https://{HOST}/api/v4/projects/{encoded}"
    assert [(call.method, call.url) for call, _ in seen.calls] == [
        ("GET", base),
        ("GET", f"{base}/merge_requests/7"),
        ("PUT", f"{base}/merge_requests/7/merge"),
    ]
    assert [call.body for call, _ in seen.calls[:2]] == [None, None]
    assert all(0 < timeout <= gitlabapi.CALL_TIMEOUT for _, timeout in seen.calls)


def test_the_merge_call_carries_the_sha_the_squash_and_the_message_and_nothing_else() -> None:
    seen = Seen()
    client(seen=seen).merge(2045, SHA, "the subject\n\nthe body, with a ü\n")
    call, _ = seen.calls[0]
    assert call.body is not None
    assert json.loads(call.body) == {
        "sha": SHA,
        "squash": True,
        "squash_commit_message": "the subject\n\nthe body, with a ü\n",
    }
    assert call.headers == {"Accept": "application/json", "Content-Type": "application/json"}
    text = call.body.decode()
    assert not any(name in text for name in gitlabapi.NEVER_SENT)
    assert gitlabapi.NEVER_CALLED not in call.url


def test_the_names_gitlab_takes_and_gives_are_each_one_constant() -> None:
    """The names the build relies on, pinned: a change to one is made on purpose, here too,
    and each is on the pull request's list for the test bed."""
    assert (gitlabapi.API, gitlabapi.TOKEN_HEADER) == ("/api/v4", "PRIVATE-TOKEN")
    assert (gitlabapi.MERGE_SHA, gitlabapi.MERGE_SQUASH, gitlabapi.MERGE_MESSAGE) == (
        "sha", "squash", "squash_commit_message",
    )  # fmt: skip
    assert (gitlabapi.PROJECT_ID, gitlabapi.PROJECT_PATH) == ("id", "path_with_namespace")
    assert (gitlabapi.MERGE_METHOD, gitlabapi.MERGE_METHOD_FF) == ("merge_method", "ff")
    assert gitlabapi.SQUASH_OPTION == "squash_option"
    assert gitlabapi.SQUASH_ALLOWED == ("always", "default_on", "default_off")
    assert gitlabapi.MERGE_TRAINS == "merge_trains_enabled"
    assert (gitlabapi.MR_IID, gitlabapi.MR_PROJECT, gitlabapi.MR_TARGET_PROJECT) == (
        "iid", "project_id", "target_project_id",
    )  # fmt: skip
    assert (gitlabapi.MR_STATE, gitlabapi.MR_OPENED, gitlabapi.MR_MERGED) == (
        "state", "opened", "merged",
    )  # fmt: skip
    assert (gitlabapi.MR_DRAFT, gitlabapi.MR_SHA) == ("draft", "sha")
    assert (gitlabapi.MR_STATUS, gitlabapi.STATUS_MERGEABLE) == (
        "detailed_merge_status", "mergeable",
    )  # fmt: skip
    assert (gitlabapi.STATUS_NEED_REBASE, gitlabapi.STATUS_CI, gitlabapi.STATUS_DISCUSSIONS) == (
        "need_rebase", "ci_must_pass", "discussions_not_resolved",
    )  # fmt: skip
    assert gitlabapi.MR_SQUASH_COMMIT == "squash_commit_sha"
    assert gitlabapi.STATUS_STALE_SHA == 409
    assert gitlabapi.STATUS_NOT_MERGEABLE == (405, 406, 422)


@pytest.mark.parametrize("iid", [0, -1, True, "7", 7.0, None])
def test_an_iid_that_is_none_is_the_callers_mistake(iid: Any) -> None:
    seen = Seen()
    with pytest.raises(ValueError, match="an integer from 1 up"):
        client(seen=seen).merge_request(iid)
    with pytest.raises(ValueError, match="an integer from 1 up"):
        client(seen=seen).merge(iid, SHA, "m")
    assert seen.calls == []


# --- the token ----------------------------------------------------------------------------------


def test_a_call_carries_the_token_as_a_token_and_shows_none() -> None:
    seen = Seen()
    client(seen=seen).merge(7, SHA, "m")
    call, _ = seen.calls[0]
    assert call.token.reveal() == TOKEN
    assert not leaked(repr(call), str(call), repr(call.headers), repr(call.body), call.url)
    assert gitlabapi.TOKEN_HEADER not in call.headers


@pytest.mark.parametrize("status", [200, 401, 500])
def test_an_answer_that_repeats_the_token_is_handed_on_without_it(status: int) -> None:
    body = json.dumps({"message": f"token {TOKEN} was refused", "state": TOKEN}).encode()
    reply = client(seen=Seen(Reply(status, body))).project()
    assert reply.status == status and not leaked(reply.body.decode(), repr(reply))
    assert reply.object() == {
        "message": "token <forge token> was refused", "state": "<forge token>",
    }  # fmt: skip


# JSON spells one string in many ways, and a body can come in three encodings. Each way below
# gives the JSON string literal for `text`; `json.loads` reads every one of them as `text`.
def _escape(ch: str, upper: bool = False) -> str:
    code = f"{ord(ch):04X}" if upper else f"{ord(ch):04x}"
    return "\\u" + code


def _plain(ch: str) -> str:
    return json.dumps(ch)[1:-1]


SPELLINGS = {
    "as json.dumps writes it": lambda text: json.dumps(text),
    "every character an escape": lambda text: '"' + "".join(map(_escape, text)) + '"',
    "escapes with capital hex digits": lambda text: (
        '"' + "".join(_escape(ch, upper=True) for ch in text) + '"'
    ),
    "every second character an escape": lambda text: (
        '"' + "".join(_escape(c) if n % 2 else _plain(c) for n, c in enumerate(text)) + '"'
    ),
    "one escape in the middle": lambda text: (
        '"' + "".join(_escape(c) if n == len(text) // 2 else _plain(c)
                      for n, c in enumerate(text)) + '"'
    ),
    "the slash escaped": lambda text: json.dumps(text).replace("/", "\\/"),
}  # fmt: skip
# Tokens the grammar takes (printable ASCII without a space), each made up and in no forge's
# token shape; the needle is what `spelled_leak` looks for.
ODD_TOKENS = [
    TOKEN,
    'made-up"quoted-value-0003',
    "made-up\\backslashed-value-0004",
    "made-up/slashed-value-0005",
    "made-up\\u0041looks-escaped-0006",
    "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567",  # the shape of a commit id
]
ENCODINGS = ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-32"]


def answered(token: str, body: bytes) -> dict[str, Any] | None:
    """What a client with `token` reads as the object of a 200 answer with `body`."""
    api = GitLab(HOST, "g/p", Token(token), time.monotonic() + 60, Seen(Reply(200, body)))
    return api.project().object()


def held(value: Any, text: str) -> bool:
    """Whether any string of the decoded `value`, keys included, holds `text`."""
    if isinstance(value, str):
        return text in value
    if isinstance(value, list):
        return any(held(item, text) for item in value)
    if isinstance(value, dict):
        return any(held(key, text) or held(item, text) for key, item in value.items())
    return False


@pytest.mark.parametrize("encoding", ENCODINGS)
@pytest.mark.parametrize("how", sorted(SPELLINGS))
@pytest.mark.parametrize("token", ODD_TOKENS)
def test_no_string_of_the_decoded_answer_holds_the_token_however_it_is_spelled(
    token: str, how: str, encoding: str
) -> None:
    """The token as a value, inside a longer string, as a key, in a list and nested: after
    decoding, none of the strings holds it, and each has the fixed word in its place."""
    lit = SPELLINGS[how](token)
    inside = lit[:-1] + ' was refused"'
    text = f'{{"state": {lit}, "message": {inside}, {lit}: [{lit}, {{"deep": [[{lit}]]}}, 7]}}'
    assert json.loads(text)["state"] == token  # the spelling is one of this token
    answer = answered(token, text.encode(encoding))
    assert answer is not None and not held(answer, token)
    word = "<forge token>"
    assert answer == {
        "state": word, "message": f"{word} was refused", word: [word, {"deep": [[word]]}, 7],
    }  # fmt: skip


def test_only_the_tokens_exact_text_is_taken_out() -> None:
    """Another case, a part of the token, or the token with something between is not the
    token; a number is left a number."""
    near = {
        "upper": TOKEN.upper(), "part": TOKEN[:-1], "spaced": TOKEN[:5] + " " + TOKEN[5:],
        "number": 1234567, "flag": True, "none": None, "float": 1.5,
    }  # fmt: skip
    reply = client(seen=Seen(Reply(200, json.dumps(near).encode()))).project()
    assert reply.object() == near
    digits = answered("1234567", b'{"id": 7654321, "text": "123\\u0034567"}')
    assert digits == {"id": 7654321, "text": "<forge token>"}
    # A number written with the token's very digits is replaced in the bytes, which leaves no
    # JSON: no answer at all, rather than one read around the token.
    assert answered("1234567", b'{"id": 1234567, "text": "1234567"}') is None


@pytest.mark.parametrize(
    ("token", "value"),
    [
        (">x", ">>xx"),  # what is left around the word spells the token again
        ("o", "so"),  # the word itself holds the token
        ("<forge", "<forge token>"),
    ],
)
def test_a_string_that_would_hold_the_token_again_is_the_word_alone(token: str, value: str) -> None:
    """Spelled in escapes, so that the bytes hold no token and the decoded string is what is
    looked at."""
    body = b'{"state": ' + SPELLINGS["every character an escape"](value).encode() + b"}"
    assert json.loads(body) == {"state": value}
    assert answered(token, body) == {"state": "<forge token>"}


@pytest.mark.parametrize(
    "body",
    [
        b'{"state": "' + TOKEN.encode() + b'"',  # cut off
        b"<html>" + TOKEN.encode() + b"</html>",
        b'["' + TOKEN.encode() + b'"]',
        b'"' + TOKEN.encode() + b'"',
    ],
)
def test_a_body_that_is_no_json_object_gives_nothing_and_its_bytes_are_without_the_token(
    body: bytes,
) -> None:
    reply = client(seen=Seen(Reply(500, body))).project()
    assert reply.object() is None
    assert TOKEN.encode() not in reply.body and not leaked(repr(reply), str(reply))


def test_a_lone_surrogate_beside_the_token_is_decoded_and_the_token_taken_out() -> None:
    body = b'{"state": "\\ud800' + TOKEN.encode() + b'\\udfff"}'
    answer = client(seen=Seen(Reply(200, body))).project().object()
    assert answer == {"state": "\ud800<forge token>\udfff"}


def test_an_answer_too_deep_to_walk_is_no_object() -> None:
    """Deeper than Python decodes or walks: None, never an error that shows the body."""
    body = b'{"a":' * 50000 + b'"' + TOKEN.encode() + b'"' + b"}" * 50000
    assert client(seen=Seen(Reply(200, body))).project().object() is None


def test_a_reply_shows_no_token_and_one_from_an_opener_is_read_as_it_is() -> None:
    """The client's Reply carries the token it was sent with, as a Token; an opener's own
    Reply carries none, and nothing is taken out of it."""
    body = json.dumps({"state": TOKEN}).encode()
    assert Reply(200, body).object() == {"state": TOKEN}
    reply = client(seen=Seen(Reply(200, b"{}"))).project()
    assert reply.token is not None and reply.token.reveal() == TOKEN
    assert not leaked(repr(reply), str(reply), f"{reply}", f"{reply.token}")
    assert reply == Reply(200, b"{}")


# --- the limits ---------------------------------------------------------------------------------


def test_a_client_out_of_time_sends_nothing() -> None:
    seen = Seen()
    with pytest.raises(Unreached, match="within the command's time"):
        client(seen=seen, within=-1).project()
    assert seen.calls == []


def test_a_call_gets_what_is_left_of_the_commands_time() -> None:
    seen = Seen()
    client(seen=seen, within=3).project()
    assert 0 < seen.calls[0][1] <= 3


def test_an_answer_over_the_limit_is_no_answer() -> None:
    big = Reply(200, b"x" * (gitlabapi.ANSWER_MAX + 1))
    with pytest.raises(Unreached, match="larger than"):
        client(seen=Seen(big)).project()


@pytest.mark.parametrize("body", [b"", b"not json", b"[1]", b'"text"', b"null", b"[" * 100000])
def test_a_body_that_is_no_json_object_is_none(body: bytes) -> None:
    assert Reply(200, body).object() is None


# --- the real opener, without a network ---------------------------------------------------------


class Director:
    """In place of urllib's director: writes down each request and answers or raises."""

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> Any:
        self.requests.append((request, timeout))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class Answer(io.BytesIO):
    def __init__(self, status: int, body: bytes) -> None:
        super().__init__(body)
        self.status = status


@pytest.fixture
def director(monkeypatch: pytest.MonkeyPatch) -> Director:
    held = Director(Answer(200, b'{"id": 1}'))
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: held)
    return held


def call(url: str = f"https://{HOST}/api/v4/projects/g%2Fp", body: bytes | None = None) -> Call:
    return Call("PUT" if body else "GET", url, Token(TOKEN), {"Accept": "application/json"}, body)


def test_the_opener_adds_the_token_as_its_header_only_when_it_sends(director: Director) -> None:
    reply = gitlabapi.urllib_opener()(call(body=b"{}"), 5.0)
    assert reply == Reply(200, b'{"id": 1}')
    ((request, timeout),) = director.requests
    assert timeout == 5.0 and request.get_method() == "PUT" and request.data == b"{}"
    assert request.full_url == f"https://{HOST}/api/v4/projects/g%2Fp"
    sent = {name.lower(): value for name, value in request.header_items()}
    assert sent == {"accept": "application/json", "private-token": TOKEN}


def test_the_opener_is_built_without_following_redirects_and_with_the_systems_trust(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[Any] = []

    def build(*handlers: Any) -> Director:
        built.extend(handlers)
        return Director(0)

    monkeypatch.setattr(urllib.request, "build_opener", build)
    gitlabapi.urllib_opener()
    assert built[0] is gitlabapi._NoRedirect
    assert isinstance(built[1], urllib.request.HTTPSHandler) and len(built) == 2
    context = built[1]._context  # type: ignore[attr-defined]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_a_redirect_is_no_answer_and_names_no_address(code: int) -> None:
    request = urllib.request.Request(f"https://{HOST}/api/v4/projects/g%2Fp")  # noqa: S310
    with pytest.raises(Unreached) as refusal:
        gitlabapi._NoRedirect().redirect_request(
            request, None, code, "Moved", Message(), f"https://elsewhere.example/?t={TOKEN}"
        )
    assert f"HTTP {code}" in str(refusal.value) and "elsewhere" not in str(refusal.value)
    assert not leaked(str(refusal.value))


def test_an_address_that_is_not_https_is_never_opened(director: Director) -> None:
    with pytest.raises(Unreached, match="over https only"):
        gitlabapi.urllib_opener()(call(f"http://{HOST}/api/v4/projects/g%2Fp"), 5.0)
    assert director.requests == []


def http_error(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(f"https://{HOST}/x", code, f"said {TOKEN}", Message(),
                                  io.BytesIO(body))  # fmt: skip


@pytest.mark.parametrize("code", [400, 401, 403, 404, 405, 409, 422, 500, 503])
def test_an_error_status_is_a_reply_like_any_other(director: Director, code: int) -> None:
    director.outcome = http_error(code, b'{"message": "no"}')
    assert gitlabapi.urllib_opener()(call(), 5.0) == Reply(code, b'{"message": "no"}')


QUOTING = f"request with PRIVATE-TOKEN {TOKEN} failed"
FAILURES = [
    (urllib.error.URLError(QUOTING), "no connection"),
    (urllib.error.URLError(ConnectionRefusedError(111, QUOTING)), "no connection"),
    (urllib.error.URLError(TimeoutError(QUOTING)), "did not answer in time"),
    (urllib.error.URLError(ssl.SSLCertVerificationError(1, QUOTING)), "could not be secured"),
    (ssl.SSLError(1, QUOTING), "could not be secured"),
    (TimeoutError(QUOTING), "did not answer in time"),
    (ConnectionResetError(104, QUOTING), "the exchange broke off"),
    (OSError(QUOTING), "the exchange broke off"),
    (http.client.RemoteDisconnected(QUOTING), "the exchange broke off"),
    (http.client.IncompleteRead(QUOTING.encode()), "the exchange broke off"),
    (http.client.HTTPException(QUOTING), "the exchange broke off"),
    (ValueError(f"Invalid header value b'{TOKEN}'"), "the exchange broke off"),
]


@pytest.mark.parametrize(("raised", "said"), FAILURES)
def test_every_failure_of_the_exchange_is_said_by_its_kind_and_never_quotes_what_was_sent(
    director: Director, raised: BaseException, said: str
) -> None:
    """Each error is given the token in its own text, as a transport's could carry what it
    sent: the Unreached that comes out holds fixed words, and nothing of the error it came
    from rides along (no cause, no context that a traceback would print)."""
    director.outcome = raised
    with pytest.raises(Unreached) as refusal:
        gitlabapi.urllib_opener()(call(), 5.0)
    assert said in str(refusal.value)
    assert not leaked(str(refusal.value), repr(refusal.value))
    assert refusal.value.__cause__ is None and refusal.value.__suppress_context__


class Trickle:
    """An answer's body that never ends and is over the limit."""

    status = 200

    def read(self, size: int) -> bytes:
        return b"x" * size

    def __enter__(self) -> Trickle:
        return self

    def __exit__(self, *_: Any) -> None:
        return None


def test_a_body_over_the_limit_is_not_read_to_its_end(director: Director) -> None:
    director.outcome = Trickle()
    with pytest.raises(Unreached, match="larger than"):
        gitlabapi.urllib_opener()(call(), 5.0)


def test_a_body_that_does_not_end_in_time_is_no_answer(
    director: Director, monkeypatch: pytest.MonkeyPatch
) -> None:
    director.outcome = Trickle()
    ticks = iter(range(0, 1000, 10))
    monkeypatch.setattr(time, "monotonic", lambda: float(next(ticks)))
    with pytest.raises(Unreached, match="did not finish its answer in time"):
        gitlabapi.urllib_opener()(call(), 5.0)


# --- the trust store ----------------------------------------------------------------------------


def test_the_trust_context_verifies_the_chain_and_the_name() -> None:
    context = gitlabapi.trust_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_a_trust_root_named_by_the_environment_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`SSL_CERT_FILE` and `SSL_CERT_DIR` point at a planted (here: empty) store. Python's own
    default context takes its roots from there; the client's takes the system's, the same
    with and without the two variables."""
    paths = ssl.get_default_verify_paths()
    if not os.path.isfile(paths.openssl_cafile):
        pytest.skip("this system keeps its trust store as a directory only: nothing to count")
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)
    system = gitlabapi.trust_context().cert_store_stats()
    assert system["x509_ca"] > 0
    planted_file = tmp_path / "planted.pem"
    planted_file.write_text("")
    planted_dir = tmp_path / "planted"
    planted_dir.mkdir()
    monkeypatch.setenv("SSL_CERT_FILE", str(planted_file))
    monkeypatch.setenv("SSL_CERT_DIR", str(planted_dir))
    assert ssl.get_default_verify_paths().cafile == str(planted_file)  # Python would read it
    assert gitlabapi.trust_context().cert_store_stats() == system


def test_without_a_trust_store_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    nowhere = ssl.DefaultVerifyPaths("/nonexistent/cert.pem", "/nonexistent/certs", "SSL_CERT_FILE",
                                     "/nonexistent/cert.pem", "SSL_CERT_DIR",
                                     "/nonexistent/certs")  # fmt: skip
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: nowhere)
    with pytest.raises(Unreached, match="no trust store"):
        gitlabapi.trust_context()
