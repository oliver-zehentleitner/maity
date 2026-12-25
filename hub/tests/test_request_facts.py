"""One builder of `RequestFacts` (`RequestFacts.from_scope`) for the middleware's large-body
pre-check and every route's authentication (`deps.facts_of`), and a server that passes no raw
request path refused for every request (docs/api.md §2.2: the hub canonicalises over the raw
request target it received)."""

from __future__ import annotations

import asyncio
from dataclasses import fields
from typing import Any

import pytest
from sqlalchemy import Engine, select
from starlette.requests import Request

from maity_hub import deps, middleware
from maity_hub import tables as t
from maity_hub.auth import caller
from maity_hub.auth.caller import NO_RAW_PATH, RequestFacts
from maity_hub.config import Settings
from maity_hub.errors import ApiError
from maity_hub.net import Origin
from tests import flow
from tests.conftest import ClientFactory

# A string of the credential format that names no credential (tests/test_query_credential_first).
DUMMY = b"mty1.crd-dummy.abc_DEF-9"
# The fields that are per request object, not taken from the scope.
PER_OBJECT = {"request", "reads_paid", "nonces_spent"}
ORIGIN = Origin(address="203.0.113.7", scheme="https")

# (name, method, path as decoded, raw path as sent, query as sent, root_path)
SHAPES = [
    ("plain", "GET", "/api/v1/tasks", b"/api/v1/tasks", b"a=1", ""),
    ("encoded slash and space", "GET", "/api/v1/x/a/b c", b"/api/v1/x/a%2Fb%20c", b"", ""),
    ("plus, space, slash in query", "GET", "/api/v1/t", b"/api/v1/t", b"q=a+b&r=c%20d&s=e%2Ff", ""),
    ("non-ASCII encoded", "GET", "/api/v1/t/ä", b"/api/v1/t/%C3%A4", b"q=%C3%A4", ""),
    ("non-ASCII raw", "GET", "/api/v1/t/ä", "/api/v1/t/ä".encode(), "q=ä".encode(), ""),
    # ASGI gives `?` with nothing after it and no `?` the same empty query_string.
    ("empty query", "GET", "/api/v1/t", b"/api/v1/t", b"", ""),
    ("repeated keys out of order", "GET", "/api/v1/t", b"/api/v1/t", b"b=2&a=1&b=1&a=+", ""),
    ("HEAD", "HEAD", "/api/v1/t", b"/api/v1/t", b"x=1+1", ""),
    ("root_path", "GET", "/hub/api/v1/t", b"/hub/api/v1/t", b"a=%2B", "/hub"),
    ("non-UTF-8 query byte", "GET", "/api/v1/t", b"/api/v1/t", b"q=\xff+", ""),
]


def _scope(
    settings: Settings,
    method: str,
    path: str,
    raw_path: bytes | None,
    query: bytes,
    root_path: str = "",
) -> dict[str, Any]:
    scope: dict[str, Any] = {
        "type": "http", "http_version": "1.1", "method": method, "scheme": "https",
        "path": path, "root_path": root_path, "query_string": query,
        "server": ("hub.example", 443), "client": ("203.0.113.7", 1),
        "headers": [
            (b"host", b"hub.example"),
            (b"cookie", b"maity_session=s1; other=o"),
            (b"x-thing", b"one"),
        ],
        "state": {"origin": ORIGIN},
        "app": type("App", (), {"state": type("State", (), {"settings": settings})()})(),
    }  # fmt: skip
    if raw_path is not None:
        scope["raw_path"] = raw_path
    return scope


def _as_the_middleware_hands_on(scope: dict[str, Any], body: bytes) -> dict[str, Any]:
    """The scope after the body is read, as `HubMiddleware.__call__` hands it to the app: the
    query as sent kept in `state`, `+` encoded in `query_string` for the parser."""
    after = {**scope, "state": dict(scope["state"])}
    after["state"]["body"] = body
    after["state"]["raw_query"] = scope["query_string"]
    after["query_string"] = scope["query_string"].replace(b"+", b"%2B")
    return after


def _precheck_facts(
    settings: Settings, engine: Engine, scope: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> RequestFacts:
    """The facts the middleware's pre-check builds for `scope`."""
    seen: list[RequestFacts] = []
    monkeypatch.setattr(caller, "precheck", lambda _conn, facts: seen.append(facts))
    hub = middleware.HubMiddleware(lambda *_: None, settings=settings, engine=engine)  # type: ignore[arg-type]
    assert asyncio.run(hub._precheck(scope)) is None
    [facts] = seen
    return facts


def _fields(facts: RequestFacts) -> dict[str, Any]:
    return {f.name: getattr(facts, f.name) for f in fields(facts) if f.name not in PER_OBJECT}


@pytest.mark.parametrize(
    ("method", "path", "raw_path", "query", "root_path"),
    [shape[1:] for shape in SHAPES],
    ids=[shape[0] for shape in SHAPES],
)
def test_the_pre_check_and_the_route_build_the_same_facts(
    settings: Settings,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    raw_path: bytes,
    query: bytes,
    root_path: str,
) -> None:
    """Every field but the body is the same, whether built before the body is read (the
    pre-check) or after the middleware encoded `+` in `query_string` (the route): `raw_query`
    is the query as sent in both, `raw_path` the path as sent."""
    scope = _scope(settings, method, path, raw_path, query, root_path)
    before = _precheck_facts(settings, migrated, scope, monkeypatch)
    after = deps.facts_of(Request(_as_the_middleware_hands_on(scope, b'{"a":1}')))
    assert (before.raw_query, after.raw_query) == (query, query)
    assert (before.raw_path, after.raw_path) == (raw_path, raw_path)
    assert (before.body, after.body) == (b"", b'{"a":1}')
    assert {**_fields(before), "body": None} == {**_fields(after), "body": None}
    assert after.headers["x-thing"] == "one" and after.cookies["maity_session"] == "s1"
    assert after.max_reads_env == settings.max_reads_per_minute and after.route == "-"


def test_a_plus_in_the_query_is_the_bytes_sent_on_both_sides_of_the_rewrite(
    settings: Settings,
) -> None:
    """The middleware encodes `+` as `%2B` in `query_string` once the body is read; the facts
    keep the query as sent before and after it, so the on-request record a proxy's go compares
    byte for byte (`proxy_go`) is the same query whichever side builds it."""
    scope = _scope(settings, "POST", "/api/v1/t", b"/api/v1/t", b"q=a+b")
    after = _as_the_middleware_hands_on(scope, b"")
    assert after["query_string"] == b"q=a%2Bb"
    assert RequestFacts.from_scope(scope, settings).raw_query == b"q=a+b"
    assert RequestFacts.from_scope(after, settings).raw_query == b"q=a+b"


@pytest.mark.parametrize("raw_path", [None, b""], ids=["missing", "empty"])
def test_no_raw_path_is_refused_by_both_builders(
    settings: Settings, migrated: Engine, monkeypatch: pytest.MonkeyPatch, raw_path: bytes | None
) -> None:
    """No decoded fallback: without the path as sent, the pre-check answers the 500 naming the
    cause and the route's builder raises it, also for a query that is not UTF-8 (which made
    Starlette's URL raise `UnicodeDecodeError` in the old fallback)."""
    scope = _scope(settings, "PUT", "/api/v1/me/avatar", raw_path, b"q=\xff")
    monkeypatch.setattr(caller, "precheck", lambda *_: pytest.fail("built without raw_path"))
    hub = middleware.HubMiddleware(lambda *_: None, settings=settings, engine=migrated)  # type: ignore[arg-type]
    refusal = asyncio.run(hub._precheck(scope))
    assert refusal is not None and refusal.status_code == 500
    assert NO_RAW_PATH.encode() in refusal.body
    with pytest.raises(ApiError) as raised:
        deps.facts_of(Request(_as_the_middleware_hands_on(scope, b"")))
    assert (raised.value.status, raised.value.code, raised.value.message) == (
        500,
        "internal",
        NO_RAW_PATH,
    )


@pytest.mark.parametrize("raw_path", [None, b""], ids=["missing", "empty"])
@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/api/v1/me"), ("HEAD", "/api/v1/health"), ("PUT", "/api/v1/me/avatar"), ("GET", "/")],
)
def test_the_hub_refuses_every_request_without_a_raw_path(
    make_client: ClientFactory, method: str, path: str, raw_path: bytes | None
) -> None:
    """Driven at the hub itself: any request, signed or not, API or page, is answered `500
    internal` with the cause, and its body is never read."""
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, object]:
        raise AssertionError("the body was read")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope: dict[str, Any] = {
        "type": "http", "http_version": "1.1", "method": method, "scheme": "https",
        "path": path, "root_path": "", "query_string": b"",
        "server": ("hub.example", 443), "client": ("203.0.113.7", 1),
        "headers": [(b"host", b"hub.example"), (b"content-length", b"10")],
    }  # fmt: skip
    if raw_path is not None:
        scope["raw_path"] = raw_path
    flow.drive(make_client(), scope, receive, send)
    start = sent[0]
    assert start["status"] == 500
    headers = dict(start["headers"])
    assert headers[b"maity-error"] == b"internal"
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert method == "HEAD" or NO_RAW_PATH.encode() in body
    # The headers every answer carries (§1.1, §1.2, §2.5), none of which needs the path; no
    # `Maity-Web-Version`, since without the path as sent there is none to tell it by.
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert headers[b"strict-transport-security"].startswith(b"max-age=")
    assert b"maity-server-time" in headers
    assert b"maity-web-version" not in headers


def _driven(
    client: Any, path: str, raw_path: bytes | None, query: bytes
) -> tuple[int, dict[bytes, bytes]]:
    """A GET driven at the hub itself, its body never read when the query is refused: the
    status and the headers."""
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, object]:
        assert not query, "the body was read"
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope: dict[str, Any] = {
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": "https",
        "path": path, "root_path": "", "query_string": query,
        "server": ("hub.example", 443), "client": ("203.0.113.7", 1),
        "headers": [(b"host", b"hub.example")],
    }  # fmt: skip
    if raw_path is not None:
        scope["raw_path"] = raw_path
    flow.drive(client, scope, receive, send)
    return sent[0]["status"], dict(sent[0]["headers"])


@pytest.mark.parametrize("raw_path", [None, b""], ids=["missing", "empty"])
def test_a_credential_in_the_query_is_answered_and_revoked_before_a_missing_raw_path(
    make_client: ClientFactory, migrated: Engine, raw_path: bytes | None
) -> None:
    """The query check answers first (docs/api.md §2.2), raw path or not: the `400
    credential_in_payload` and the revocation, not the `500`."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    agent = flow.agent(make_client, owner)
    status, headers = _driven(
        make_client(), "/api/v1/me", raw_path, f"x={agent.credential}".encode()
    )
    assert (status, headers[b"maity-error"]) == (400, b"credential_in_payload")
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert b"maity-web-version" not in headers  # no path as sent to tell it by (§1.1)
    with migrated.connect() as conn:
        reason = conn.execute(
            select(t.credential.c.revoked_reason).where(t.credential.c.id == agent.credential_id)
        ).scalar_one()
    assert reason == "leaked_in_payload"


@pytest.mark.parametrize(
    ("raw_path", "path"),
    [
        (b"/api/v1/health", "/api/v1/health"),
        # An encoded unreserved letter in the prefix: the server decodes it to `/api/v1/…`.
        (b"/%61pi/v1/health", "/api/v1/health"),
        (b"/api/%761/health", "/api/v1/health"),
        (b"/api%2Fv1/health", "/api/v1/health"),
        (b"/landing", "/landing"),
        (b"/%6Canding", "/landing"),
    ],
)
def test_a_refusal_before_the_path_is_read_carries_the_web_version_an_ordinary_answer_does(
    make_client: ClientFactory, raw_path: bytes, path: str
) -> None:
    """`Maity-Web-Version` is on every answer under `/api/v1/` (§1.1): the query's refusal,
    answered before the decoded path is read, decides it on the raw path decoded as the server
    decodes it into `path`, so it carries the header exactly when an ordinary answer to the same
    request does, whatever the spelling."""
    client = make_client()
    _, ordinary = _driven(client, path, raw_path, b"")
    status, refused = _driven(client, path, raw_path, b"x=" + DUMMY)
    assert (status, refused[b"maity-error"]) == (400, b"credential_in_payload")
    assert refused.get(b"maity-web-version") == ordinary.get(b"maity-web-version")
    assert (b"maity-web-version" in refused) == path.startswith("/api/v1/")


@pytest.mark.parametrize("raw_path", [b"/api/v1/\xff\xfe", b"/api/v1/%FF%C3", b"/\xc3\xa4/x"])
def test_a_raw_path_that_is_not_ascii_or_not_utf_8_does_not_break_the_early_refusal(
    make_client: ClientFactory, raw_path: bytes
) -> None:
    """A byte outside ASCII or an escape that is no UTF-8 in the raw path: the query's refusal
    still answers, and chooses the header without failing."""
    status, headers = _driven(make_client(), "/api/v1/x", raw_path, b"x=" + DUMMY)
    assert (status, headers[b"maity-error"]) == (400, b"credential_in_payload")
    assert (b"maity-web-version" in headers) == raw_path.startswith(b"/api/v1/")
