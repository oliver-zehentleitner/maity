"""The app shell is composed once per state of the dashboard's files, not once per answer
(`shell.composed_shell`, hub/context/serving.md fa790965): the same body and headers as
before, composed again when `index.html` or a file under `/assets/` changes, shared by the
shell's answer and a stored page's, and never composed on the event loop."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from maity_hub import shell
from tests.conftest import ClientFactory
from tests.test_web_version import META, version_of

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
    real = shell._versioned

    def counting(*given: Any) -> tuple[bytes, str | None]:
        calls.append(threading.get_ident())
        return real(*given)

    monkeypatch.setattr(shell, "_versioned", counting)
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


def test_an_older_reading_written_while_composing_is_not_what_the_kept_shell_carries(
    make_client: ClientFactory, dashboard: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An API answer in another thread that read the files before a deploy and writes its
    reading after the shell wrote the new one (review of #2777): the kept shell must carry the
    version in its own body, or every later kept answer puts the old one back for the API."""
    monkeypatch.setattr(shell, "WEB_VERSION_TTL", 60.0)
    client = make_client()
    found = META.search(client.get("/").text)
    assert found is not None
    old = found[1]
    assert version_of(client) == old
    (dashboard / "js" / "app.js").write_text("// deployed, longer\n", encoding="utf-8")
    real = shell.web_version
    late: list[str | None] = []

    def then_the_older_reading(
        web_dir: Path | None, versions: Any = None, *index: Any
    ) -> str | None:
        version = real(web_dir, versions, *index)
        if versions is not None:  # the shell's own reading, right after it was written
            shell._WEB_VERSIONS[str(web_dir)] = (time.monotonic(), old)
            late.append(version)
        return version

    monkeypatch.setattr(shell, "web_version", then_the_older_reading)
    composed_again = META.search(client.get("/").text)
    monkeypatch.setattr(shell, "web_version", real)
    assert composed_again is not None and late == [composed_again[1]] != [old]
    assert shell.kept_web_version(dashboard) == old  # the late write did land
    # Later kept answers: the header of an API answer is the version the shell's body names.
    for _ in range(2):
        again = META.search(client.get("/").text)
        assert again is not None and again[1] == composed_again[1]
        assert version_of(client) == again[1]
        assert shell.kept_web_version(dashboard) == again[1]
    assert late == [composed_again[1]]  # no composition since: those were kept answers
    kept = [entry for key, entry in shell._SHELLS.items() if key[0] == str(dashboard)]
    assert [entry.web_version for entry in kept] == [composed_again[1]]


DEPLOYED = "<!-- deployed -->"


@pytest.fixture
def replaced_while_composing(dashboard: Path, monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """A deploy that replaces `index.html`, and nothing else, right after `composed_shell`
    read it for the document and before the dashboard's version is taken: once, in the next
    composition. The list gets the bytes that composition had read."""
    seen: list[bytes] = []
    real = shell.shell_document

    def then_the_deploy(page: bytes, public_url: str) -> bytes:
        if not seen:
            seen.append(page)
            index = dashboard / "index.html"
            index.write_text(index.read_text(encoding="utf-8") + DEPLOYED, encoding="utf-8")
        return real(page, public_url)

    monkeypatch.setattr(shell, "shell_document", then_the_deploy)
    return seen


def test_an_index_replaced_while_composing_does_not_give_its_version_to_the_older_document(
    make_client: ClientFactory,
    dashboard: Path,
    replaced_while_composing: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review of #2777, round 2: the document was made from one reading of `index.html` and
    the version from a second one, so the old document went out as the new dashboard, and the
    API's header agreed with it: an open page was never told of the update."""
    monkeypatch.setattr(shell, "WEB_VERSION_TTL", 60.0)
    client = make_client()
    old = version_of(client)  # from the files before the deploy
    answer = client.get("/")
    assert len(replaced_while_composing) == 1  # this answer composed, and the deploy landed
    assert DEPLOYED.encode() not in replaced_while_composing[0]
    assert DEPLOYED in (dashboard / "index.html").read_text(encoding="utf-8")
    new = shell._web_version_of(dashboard)  # from the files after it, nothing kept
    assert new is not None and new != old
    found = META.search(answer.text)
    assert found is not None and found[1] in (old, new)
    # The document and its label belong together: the old one under the old version.
    assert (DEPLOYED in answer.text) == (found[1] == new)
    assert DEPLOYED not in answer.text and found[1] == old
    # And the API says what the body says, by its header and by the kept value.
    assert shell.kept_web_version(dashboard) == found[1]
    assert version_of(client) == found[1]


def test_a_shell_composed_across_a_deploy_is_not_kept_for_the_next_answer(
    make_client: ClientFactory,
    dashboard: Path,
    replaced_while_composing: list[bytes],
    composed: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The entry is stored under the signature taken before the files were read, so the answer
    after a deploy that landed while composing finds another signature and composes again:
    the new document under the new version, and that one is kept."""
    monkeypatch.setattr(shell, "WEB_VERSION_TTL", 60.0)
    client = make_client()
    across = client.get("/")
    assert len(replaced_while_composing) == 1 and len(composed) == 1
    assert DEPLOYED not in across.text
    new = shell._web_version_of(dashboard)
    for _ in range(2):
        answer = client.get("/")
        found = META.search(answer.text)
        assert DEPLOYED in answer.text
        assert found is not None and found[1] == new
        assert version_of(client) == new and shell.kept_web_version(dashboard) == new
    assert len(composed) == 2  # once more for the deploy, then kept
    kept = [entry for key, entry in shell._SHELLS.items() if key[0] == str(dashboard)]
    assert [entry.web_version for entry in kept] == [new]
    assert [DEPLOYED.encode() in entry.document for entry in kept] == [True]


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
