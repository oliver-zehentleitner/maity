"""The app shell is composed once per state of the dashboard's files, not once per answer
(`shell.composed_shell`, hub/context/serving.md fa790965): the same body and headers as
before, composed again when `index.html` or a file under `/assets/` changes, shared by the
shell's answer and a stored page's, and never composed on the event loop."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from maity_hub import shell
from tests.conftest import ClientFactory
from tests.test_web_version import META

URL = "https://hub.example"


@pytest.fixture
def dashboard(web_dir: Path) -> Path:
    (web_dir / "js").mkdir()
    (web_dir / "js" / "app.js").write_text("// one\n", encoding="utf-8")
    return web_dir


@pytest.fixture
def composed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry per composition of a shell: the thread it ran in."""
    calls: list[int] = []
    real = shell.versioned

    def counting(page: bytes, web_dir: Path) -> bytes:
        calls.append(threading.get_ident())
        return real(page, web_dir)

    monkeypatch.setattr(shell, "versioned", counting)
    return calls


def test_many_answers_are_one_composition_with_the_body_and_headers_as_before(
    make_client: ClientFactory, dashboard: Path, composed: list[int]
) -> None:
    client = make_client()
    page = shell.shell_document((dashboard / "index.html").read_bytes(), URL)
    expected = shell.versioned(page, dashboard)  # composed by hand, as every answer was
    assert b'src="js/app.js?v=' in expected and META.search(expected.decode()) is not None
    composed.clear()
    # The shell's route, the root (`routes/pages.py`) and an address that is never a page.
    answers = [client.get(path) for path in ("/admin", "/", "/admin/users", "/components", "/")]
    assert [answer.status_code for answer in answers] == [200, 200, 200, 404, 200]
    for answer in answers:
        assert answer.content == expected
        assert answer.headers["content-type"].startswith("text/html")
        for name, value in shell.SHELL_HEADERS.items():
            assert answer.headers[name] == value
    assert len(composed) == 1


def test_a_changed_file_composes_it_again_and_an_unchanged_one_does_not(
    dashboard: Path, composed: list[int]
) -> None:
    def body() -> bytes:
        return bytes(shell.shell_response(dashboard, URL).body)

    first = body()
    assert body() == first and len(composed) == 1
    # A file under /assets/ (another size, so the test does not rest on the clock's grain).
    (dashboard / "js" / "app.js").write_text("// two, longer\n", encoding="utf-8")
    second = body()
    assert second != first and len(composed) == 2
    assert body() == second and len(composed) == 2
    # index.html itself.
    index = dashboard / "index.html"
    index.write_text(index.read_text(encoding="utf-8") + "<!-- more -->", encoding="utf-8")
    third = body()
    assert third.endswith(b"<!-- more -->") and len(composed) == 3
    # A new file in an asset directory: the dashboard's version in the shell moves with it.
    (dashboard / "css").mkdir()
    (dashboard / "css" / "app.css").write_text("body{}", encoding="utf-8")
    fourth = body()
    assert fourth != third and len(composed) == 4
    # A file that is gone again.
    (dashboard / "css" / "app.css").unlink()
    assert body() == third and len(composed) == 5
    # What the dashboard does not serve leaves the kept shell alone.
    (dashboard / "README.md").write_text("notes", encoding="utf-8")
    (dashboard / "js" / ".hidden").write_text("x", encoding="utf-8")
    assert body() == third and len(composed) == 5


def test_the_public_url_is_part_of_what_is_kept(dashboard: Path, composed: list[int]) -> None:
    (dashboard / "index.html").write_text(
        '<html><head><meta property="og:image" content="brand/a.png"></head></html>',
        encoding="utf-8",
    )
    one = bytes(shell.shell_response(dashboard, "https://one.example").body)
    two = bytes(shell.shell_response(dashboard, "https://two.example").body)
    assert b"https://one.example/assets/brand/a.png" in one
    assert b"https://two.example/assets/brand/a.png" in two
    assert bytes(shell.shell_response(dashboard, "https://one.example").body) == one
    assert len(composed) == 2


def test_a_stored_page_is_put_into_the_same_kept_shell(
    dashboard: Path, composed: list[int]
) -> None:
    route = shell.ShellRoute(dashboard, URL)
    shell.shell_response(dashboard, URL)
    # Not a stored page's document: the bare page is served, and the shell was still read.
    assert route._inside_shell("not a stored page") is None
    assert route._inside_shell("not a stored page") is None
    assert len(composed) == 1


def test_a_kept_shell_still_refreshes_the_api_s_kept_version(
    dashboard: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As composing it does (test_web_version: "the shell's reading is kept for the API too").
    monkeypatch.setattr(shell, "WEB_VERSION_TTL", 60.0)
    found = META.search(bytes(shell.shell_response(dashboard, URL).body).decode())
    assert found is not None
    shell._WEB_VERSIONS.clear()
    assert shell.kept_web_version(dashboard) is shell.STALE
    shell.shell_response(dashboard, URL)  # the kept document
    assert shell.kept_web_version(dashboard) == found[1]


def test_the_shell_s_route_composes_it_in_a_worker_thread(
    dashboard: Path, composed: list[int]
) -> None:
    route = shell.ShellRoute(dashboard, URL)
    sent: list[dict[str, Any]] = []
    loop_thread: list[int] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        sent.append(dict(message))

    async def answer() -> None:
        loop_thread.append(threading.get_ident())
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/components",  # never a page: no stored page is looked up
            "raw_path": b"/components",
            "query_string": b"",
            "headers": [],
        }
        await route.handle(scope, receive, send)

    asyncio.run(answer())
    assert sent[0]["status"] == 404 and sent[1]["body"]
    assert len(composed) == 1 and composed[0] != loop_thread[0]
