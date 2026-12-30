"""Responses gzipped where the client asks for it (hub/src/maity_hub/compression.py)."""

from __future__ import annotations

import asyncio
import gzip
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import Request
from fastapi.responses import PlainTextResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from starlette.types import Message, Receive, Scope, Send

from maity_hub.app import create_app
from maity_hub.compression import MINIMUM_SIZE, Compression
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory

GZIP = {"Accept-Encoding": "gzip"}


def test_a_large_read_is_gzipped_with_vary(client: TestClient) -> None:
    done = client.get("/api/v1/openapi.json", headers=GZIP)
    assert done.status_code == 200
    assert done.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in done.headers["vary"].lower()
    assert done.json()["openapi"]


def test_the_dashboard_files_are_gzipped(client: TestClient, web_dir: Path) -> None:
    (web_dir / "js").mkdir()
    (web_dir / "js" / "app.js").write_text("// the dashboard\n" * 400)
    done = client.get("/assets/js/app.js", headers=GZIP)
    assert done.status_code == 200 and done.headers["content-encoding"] == "gzip"
    assert done.text == "// the dashboard\n" * 400


def test_a_join_document_carrying_its_token_is_never_gzipped(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    token = flow.join(owner, "maity")["join_url"].rsplit("/", 1)[1]
    for accept in ("text/markdown", "text/html"):
        page = make_client().get(f"/api/v1/join/{token}", headers={"Accept": accept, **GZIP})
        assert page.status_code == 200 and token in page.text, accept
        assert len(page.content) >= MINIMUM_SIZE, accept  # large enough to be gzipped otherwise
        assert "content-encoding" not in page.headers, accept


def test_without_accept_encoding_nothing_is_gzipped(client: TestClient) -> None:
    done = client.get("/api/v1/openapi.json", headers={"Accept-Encoding": "identity"})
    assert done.status_code == 200 and "content-encoding" not in done.headers


async def _answer(scope: Scope, receive: Receive, send: Send) -> None:
    body = b"x" * (MINIMUM_SIZE * 4)
    kinds = {".png": b"image/png", ".zip": b"application/zip"}
    kind = next((v for k, v in kinds.items() if scope["path"].endswith(k)), b"application/json")
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", kind),
                            (b"content-length", str(len(body)).encode())]})  # fmt: skip
    await send({"type": "http.response.body", "body": body})


async def _encoding(method: str, path: str) -> str | None:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": method, "path": path,
                    "headers": [(b"accept-encoding", b"gzip")]}  # fmt: skip
    await Compression(_answer)(scope, receive, send)
    headers = dict(sent[0]["headers"])
    encoding = headers.get(b"content-encoding")
    if encoding == b"gzip":
        assert gzip.decompress(b"".join(m.get("body", b"") for m in sent[1:])) == b"x" * (
            MINIMUM_SIZE * 4
        )
    return encoding.decode() if encoding else None


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/api/v1/projects/o/p/tasks", "gzip"),
        # The dashboard's own files are gzipped by `shell.AssetFiles`, with an ETag per form
        # (test_app.py); the middleware leaves them alone. The landing page's files it gzips.
        ("GET", "/assets/js/app.js", None),
        ("GET", "/assets/landing/landing.js", "gzip"),
        ("HEAD", "/api/v1/projects/o/p/tasks", "gzip"),
        ("POST", "/api/v1/projects/o/p/tasks", None),
        ("PATCH", "/api/v1/me", None),
        ("GET", "/api/v1/auth/session", None),
        ("GET", "/api/v1/auth/sessions", None),
        ("GET", "/api/v1/join/abcdefghijklmnopqrstuv", None),
        ("GET", "/api/v1/invitations/abcdefghijklmnopqrstuv", None),
        ("GET", "/api/v1/projects/o/p/invitations", "gzip"),
        ("GET", "/join/abc", None),
        ("GET", "/r/abc", None),
        ("GET", "/mail/abc", None),
        ("GET", "/api/v1/projects/o/p/attachments/att-1/content", None),
        ("GET", "/api/v1/projects/o/p/attachments/att-1", "gzip"),
        ("GET", "/api/v1/avatars/agt-1/picture.png", None),
        ("GET", "/assets/brand/mark.png", None),
        ("GET", "/api/v1/me/export/archive.zip", None),
        ("GET", "/", None),
        ("GET", "/oliver/maity/board", None),
        ("GET", "/abcdefghijklmnopqrstuv", None),
    ],
)
def test_only_reads_of_the_api_and_the_files_are_gzipped_never_auth(
    method: str, path: str, expected: str | None
) -> None:
    assert asyncio.run(_encoding(method, path)) == expected


IMMUTABLE = "public, max-age=31536000, immutable"
PROBE_BODY = "x" * (MINIMUM_SIZE * 4)


def _probe(request: Request) -> PlainTextResponse:
    """Every path answered alike: a body large enough to gzip, with the `Cache-Control` the
    request names, so that what comes out is the two middlewares' choice alone."""
    chosen = request.headers.get("x-probe-cache")
    headers = {"Cache-Control": chosen} if chosen else {}
    return PlainTextResponse(PROBE_BODY, headers=headers)


@pytest.fixture
def probed(settings: Settings, migrated: Engine) -> Iterator[TestClient]:
    app = create_app(settings, migrated)
    # Ahead of every route and of the dashboard's mount: no route of the hub decides here.
    app.router.routes.insert(
        0,
        APIRoute("/{rest:path}", _probe, methods=["GET", "HEAD", "POST"], include_in_schema=False),
    )
    with TestClient(app) as client:
        yield client


# One row per path class: the method, the path, the `Cache-Control` the route chooses, whether
# the compression middleware gzips the answer, and the `Cache-Control` that goes out. The
# dashboard's four directories are gzipped by `shell.AssetFiles`, never by the middleware, and
# may choose `immutable` as the landing page's files may; nothing else under `/assets/` may.
PATH_CLASSES = [
    ("GET", "/assets/js/app.js", IMMUTABLE, False, IMMUTABLE),
    ("GET", "/assets/css/fonts/a.woff2", IMMUTABLE, False, IMMUTABLE),
    ("GET", "/assets/brand/mark.svg", IMMUTABLE, False, IMMUTABLE),
    ("GET", "/assets/vendor/keep-the-why/ktw-core.js", IMMUTABLE, False, IMMUTABLE),
    ("GET", "/assets/js/app.js", "no-cache", False, "no-cache"),
    ("HEAD", "/assets/js/app.js", IMMUTABLE, False, IMMUTABLE),
    ("POST", "/assets/js/app.js", IMMUTABLE, False, "no-store"),
    ("GET", "/assets/js/", IMMUTABLE, False, "no-store"),  # the directory: no file, not gzipped
    ("GET", "/assets/js", IMMUTABLE, True, "no-store"),  # without the slash: not the directory
    ("GET", "/assets/jsx/app.js", IMMUTABLE, True, "no-store"),  # the same letters, longer
    ("GET", "/assets/JS/app.js", IMMUTABLE, True, "no-store"),  # case counts
    ("GET", "/assets/landing/landing.css", IMMUTABLE, True, IMMUTABLE),
    ("GET", "/assets/landing/fonts/a.woff2", IMMUTABLE, True, IMMUTABLE),
    ("GET", "/assets/landing/landing.css", "no-cache", True, "no-cache"),
    ("HEAD", "/assets/landing/landing.css", IMMUTABLE, True, IMMUTABLE),
    ("POST", "/assets/landing/landing.css", IMMUTABLE, False, "no-store"),
    ("GET", "/assets/landing/", IMMUTABLE, True, "no-store"),
    ("GET", "/assets/landing", IMMUTABLE, True, "no-store"),
    ("GET", "/assets/landingx/landing.css", IMMUTABLE, True, "no-store"),
    ("GET", "/assets/LANDING/landing.css", IMMUTABLE, True, "no-store"),
    ("GET", "/assets/other/a.css", IMMUTABLE, True, "no-store"),  # another directory
    ("GET", "/assets/app.js", IMMUTABLE, True, "no-store"),  # a file at the top
    ("GET", "/assets/", IMMUTABLE, True, "no-store"),
    ("GET", "/assetsx/js/app.js", IMMUTABLE, False, "no-store"),
    ("GET", "/api/v1/projects/o/p/tasks", IMMUTABLE, True, "no-store"),
    ("GET", "/api/v1/projects/o/p/tasks", None, True, "no-store"),
    ("GET", "/api/v1/assets/js/app.js", IMMUTABLE, True, "no-store"),
    ("GET", "/api/v1/auth/session", None, False, "no-store"),
    ("GET", "/api/v1/bootstrap", None, False, "no-store"),
    ("GET", "/", "public, max-age=60", False, "public, max-age=60"),  # the landing page
    ("GET", "/", IMMUTABLE, False, "no-store"),
    ("GET", "/impressum", "public, max-age=60", False, "public, max-age=60"),
    ("GET", "/robots.txt", "public, max-age=3600", False, "public, max-age=3600"),
    ("GET", "/oliver/maity/board", "public, max-age=60", False, "no-store"),  # pages off
    ("GET", "/oliver/maity/board", "no-cache", False, "no-cache"),  # the shell
    ("GET", "/js/app.js", IMMUTABLE, False, "no-store"),  # outside `/assets/`
]


@pytest.mark.parametrize(("method", "path", "chosen", "gzipped", "cache"), PATH_CLASSES)
def test_each_path_class_keeps_its_compression_and_cache_header(
    probed: TestClient, method: str, path: str, chosen: str | None, gzipped: bool, cache: str
) -> None:
    headers = {**GZIP, **({"X-Probe-Cache": chosen} if chosen else {})}
    done = probed.request(method, quote(path), headers=headers)
    assert done.status_code == 200
    assert (done.headers.get("content-encoding") == "gzip") is gzipped
    assert done.headers["cache-control"] == cache
    if method != "HEAD":
        assert done.text == PROBE_BODY


def test_the_asset_patterns_come_from_one_list_each() -> None:
    """The directories and the landing prefix are named once (`asset_dirs`, `landing_files`);
    what is derived from them is what was written by hand before."""
    from maity_hub import compression, landing_files, middleware
    from maity_hub.routes import seo

    assert compression.OWN_ENCODING == (
        "/assets/brand/",
        "/assets/css/",
        "/assets/js/",
        "/assets/vendor/",
    )
    assert middleware.DASHBOARD_FILES.pattern == r"/assets/(?:brand|css|js|vendor)/.+"
    assert middleware.LANDING_FILES.pattern == r"/assets/landing/.+"
    assert seo.LANDING_FILES == landing_files.PREFIX == "/assets/landing/"
