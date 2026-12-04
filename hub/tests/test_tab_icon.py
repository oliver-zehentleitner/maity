"""The tab's icon of the pages the hub draws itself is Maity's own mark, never a project's logo
(tsk-zm9q07tmsrc5): the dashboard's `brand/favicon.svg`, served under `/assets/landing/`."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import frame, join_host, landing_files, maintenance, render
from tests import flow
from tests.conftest import ClientFactory
from tests.test_join_host import create, join_client, token_of
from tests.test_site_chrome import IMPRINT, LEGAL, publish

WEB_ICON = Path(__file__).resolve().parents[2] / "web" / "brand" / "favicon.svg"
ICON = re.compile(r'<link rel="icon" href="([^"]+)" type="image/svg\+xml">')


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)  # the first human: the instance admin


def icons(page: str) -> list[str]:
    """The hrefs of every `rel="icon"` link of the page, after checking there is no other."""
    assert len(re.findall(r'rel="[^"]*icon[^"]*"', page)) == len(ICON.findall(page)), page
    return ICON.findall(page)


def test_the_icon_is_the_dashboards_mark_served_by_the_hub(make_client: ClientFactory) -> None:
    address = landing_files.url("brand/favicon.svg")
    assert address is not None and address.startswith("/assets/landing/brand/favicon.svg?v=")
    answer = make_client().get(address)
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("image/svg+xml")
    if WEB_ICON.is_file():  # the dashboard's copy, where the checkout has it: the same bytes
        assert answer.content == WEB_ICON.read_bytes()


def test_the_landing_and_the_legal_pages_link_maitys_icon(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    publish(owner)
    owner.patch(LEGAL, {"imprint": IMPRINT})
    client = make_client()
    expected = [landing_files.url("brand/favicon.svg")]
    for path in ("/", "/impressum"):
        answer = client.get(path)
        assert answer.status_code == 200, path
        assert icons(answer.text) == expected, path


def test_a_stored_page_holds_no_icon_and_the_frame_puts_maitys_around_it(
    migrated: Engine,
) -> None:
    # The stored bytes stay as `FORMAT` has them; the icon is the frame's, put there when served.
    stored = render.page_document(
        lang="en", title="A project", canonical="https://hub.example/o/p", content="<p>Hi</p>"
    )
    assert icons(stored) == []
    with migrated.begin() as conn:
        inputs = frame.frame_inputs(conn)
    served = render.stored_in_frame(stored, inputs=inputs, lang=None, accept_language=None)
    assert served is not None
    assert icons(served) == [landing_files.url("brand/favicon.svg")]


def test_the_join_hosts_live_and_dead_pages_link_maitys_icon_and_it_answers_there(
    make_client: ClientFactory, migrated: Engine
) -> None:
    # The join host's own small page (§1.1) links the same versioned address, and the join host
    # answers that one path itself, from the package's bytes, as the public host does.
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    created = create(owner)
    address = landing_files.url("brand/favicon.svg")
    assert address is not None
    client = join_client(make_client)
    live = client.get(f"/{token_of(created)}", headers={"Accept": "text/html"})
    assert live.status_code == 200 and icons(live.text) == [address]
    owner.delete(f"/projects/{owner.handle}/maity/joins/{created['id']}")
    dead = client.get(f"/{token_of(created)}", headers={"Accept": "text/html"})
    assert dead.status_code == 404 and icons(dead.text) == [address]
    assert live.headers["Referrer-Policy"] == dead.headers["Referrer-Policy"] == "no-referrer"
    icon = client.get(address)
    assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
    assert icon.headers["cache-control"] == landing_files.IMMUTABLE
    assert icon.content == make_client().get(address).content
    assert "set-cookie" not in icon.headers
    stale = client.get(join_host.ICON_PATH)  # no version: the file with no-cache
    assert stale.status_code == 200 and stale.headers["cache-control"] == "no-cache"
    assert client.head(address).status_code == 200
    # Nothing else under the landing files is served there: the start-page redirect as before.
    other = client.get(landing_files.url("landing.css") or "/x", follow_redirects=False)
    assert other.status_code == 302


DIGEST = (landing_files.url("brand/favicon.svg") or "?v=").split("?v=")[1]
ETAG = f'"{DIGEST}"'


@pytest.mark.parametrize(
    ("query", "if_none_match"),
    [
        (f"v={DIGEST}&v=old", []),
        (f"v={DIGEST}&v=", []),
        (f"v=old&v={DIGEST}", []),
        (f"v=&v={DIGEST}", []),
        (f"v={DIGEST}", [ETAG, '"other"']),
        (f"v={DIGEST}", ['"other"', ETAG]),
        ("", [ETAG, '"other"']),
        ("", ['"other"', ETAG]),
    ],
)
def test_the_join_host_answers_the_icon_request_as_the_public_host_does(
    make_client: ClientFactory, query: str, if_none_match: list[str]
) -> None:
    # Repeated `v` values and repeated `If-None-Match` fields are read in one place for both
    # hosts (`landing_files.answer_for`): whichever wins, it wins on both.
    path = join_host.ICON_PATH + (f"?{query}" if query else "")
    headers = [("if-none-match", value) for value in if_none_match]
    answers = [
        client.get(path, headers=headers, follow_redirects=False)
        for client in (make_client(join_url="https://join.example"), join_client(make_client))
    ]
    public, joined = answers
    assert public.status_code in (200, 304)
    assert (joined.status_code, joined.content) == (public.status_code, public.content)
    for name in ("cache-control", "etag", "content-type"):
        assert joined.headers.get(name) == public.headers.get(name), name


def test_both_maintenance_pages_link_maitys_icon(migrated: Engine) -> None:
    found: dict[str, Any] = {"until": "2026-11-03T12:00:00Z", "text": "Upgrade"}
    expected = [landing_files.url("brand/favicon.svg")]
    small = maintenance.refusal_page(found)
    framed = maintenance.refusal_page(found, maintenance.frame_of(migrated), "en")
    for response in (small, framed):
        assert icons(bytes(response.body).decode()) == expected
