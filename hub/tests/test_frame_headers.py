"""The headers of every page the hub renders itself in the landing page's frame (§16.7, §16.7.1,
§16.7.5, §16.9, §16.12), each written out once: which policy, which referrer rule and which
caching a page answers with. A change to one of them is a change to this table
(tsk-tnetc5fgr7pm, which moved the frame's reads and the pages' header sets into one place)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import clock, maintenance, public_pages, render
from maity_hub.routes.pages import LANDING_CSP, LEGAL_CSP
from tests import factory
from tests.conftest import ClientFactory
from tests.test_email_sign_in import ask, mail, setup
from tests.test_join_host import create, token_of
from tests.test_landing import GOOD, HERO, text
from tests.test_mail_links import link, mail_hub, stored
from tests.test_maintenance import Clock, put, running
from tests.test_public_project_views import World
from tests.test_register_page import answer, hub, start
from tests.test_registration import _fresh as _limits  # noqa: F401  (autouse: fresh limiters)

NAMES = ("content-security-policy", "referrer-policy", "cache-control", "vary", "x-robots-tag")
PUBLIC = "public, max-age=60"
BOTH = "Cookie, Accept-Language"
# The pages with a token in their address, and the maintenance page that also answers them.
DOOR = {"content-security-policy": render.DOOR_CSP, "referrer-policy": "no-referrer"}
NO_STORE = {**DOOR, "cache-control": "no-store", "vary": None, "x-robots-tag": None}

LANDING = {
    "enabled": True,
    "default_language": "en",
    "pages": {
        "en": {"title": "Maity", "description": "A hub", "sections": [HERO, text(GOOD)]},
        "de": {"title": "Maity", "description": "Ein Hub", "sections": [HERO, text(GOOD)]},
    },
    "footer": {"operator": "Op", "social": [{"label": "Mastodon", "href": "https://m.example/@x"}]},
}
IMPRINT = {"en": {"title": "Imprint", "markdown": "# Operator\n\nMaity. [Contact](/login)"}}
PRIVACY = {"en": {"title": "Privacy", "markdown": "We keep little."}}


def headers_of(response: Any) -> tuple[int, dict[str, str | None]]:
    return response.status_code, {name: response.headers.get(name) for name in NAMES}


def framed(csp: str, cache: str = PUBLIC, vary: str = BOTH) -> dict[str, str | None]:
    return {
        "content-security-policy": csp,
        "referrer-policy": None,
        "cache-control": cache,
        "vary": vary,
        "x-robots-tag": None,
    }


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, settings: Any) -> World:
    """A project with its public page, the landing page and two legal pages set."""
    start_at = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    ticks = count()
    # One second per read while the accounts are made: the first one stays the instance admin.
    clock.set_source(lambda: start_at + timedelta(seconds=next(ticks)))
    public_pages.configure(replace(settings, public_pages=True))
    made = World(make_client, migrated)
    later = start_at + timedelta(hours=1)
    clock.set_source(lambda: later)
    assert made.owner.patch("/admin/settings/landing", LANDING).status_code == 200
    for key, value in (("imprint", IMPRINT), ("privacy", PRIVACY)):
        assert made.owner.patch("/admin/settings/legal", {key: value}).status_code == 200
    made.touch()
    return made


def test_each_framed_page_answers_its_own_header_set(world: World) -> None:
    owner, anyone = world.owner, world.anyone
    version = owner.get("/admin/settings/legal").json()["pages"]["privacy"]["version"]
    expected: dict[str, tuple[int, dict[str, str | None]]] = {
        "/": (200, framed(LANDING_CSP)),
        "/?lang=de": (200, framed(LANDING_CSP)),
        "/impressum": (200, framed(LEGAL_CSP)),
        "/privacy": (200, framed(LEGAL_CSP)),
        f"/privacy/{version}": (200, framed(LEGAL_CSP)),
        "/explore": (200, framed(public_pages.FRAMED_CSP)),
        "/maintainer/maity?as=public": (200, framed(public_pages.FRAMED_CSP)),
        "/maintainer/maity/board?as=public": (200, framed(public_pages.FRAMED_CSP)),
        "/maintainer?as=public": (200, framed(public_pages.FRAMED_CSP)),
        # The tests' app shell cannot carry a page (`shell.page_in_shell`): the page in its frame.
        "/maintainer/maity": (200, framed(public_pages.FRAMED_CSP)),
        "/badge/maintainer/maity.svg": (200, {**dict.fromkeys(NAMES), "cache-control": PUBLIC}),
    }
    assert (
        owner.patch(
            "/projects/maintainer/maity", {"policy": {"badge": "members"}, "reason": "README"}
        ).status_code
        == 200
    )
    got = {path: headers_of(anyone.get(path)) for path in expected}
    assert got == expected
    as_public = owner.client.get("/explore", params={"as": "public"})
    assert headers_of(as_public) == (200, framed(public_pages.FRAMED_CSP))


def test_the_previews_answer_no_store_and_noindex(world: World) -> None:
    owner = world.owner
    made = owner.post("/admin/settings/landing/preview", {"pages": LANDING["pages"]})
    landing = owner.client.get(made.json()["url"])
    made = owner.post("/admin/settings/legal/preview?page=terms", PRIVACY)
    legal = owner.client.get(made.json()["url"])
    preview = {"referrer-policy": None, "cache-control": "no-store", "x-robots-tag": "noindex"}
    # `Vary` is the compression's alone here (the answer is the admin's own).
    assert headers_of(landing) == (
        200,
        {**preview, "content-security-policy": LANDING_CSP, "vary": "Accept-Encoding"},
    )
    assert headers_of(legal) == (
        200,
        {**preview, "content-security-policy": LEGAL_CSP, "vary": "Accept-Encoding"},
    )


def test_the_join_page_and_the_maintenance_page_answer_the_doors_headers(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, anyone = world.owner, world.anyone
    token = token_of(create(owner))
    html = {"Accept": "text/html"}
    assert headers_of(anyone.get(f"/join/{token}", headers=html)) == (200, NO_STORE)
    assert headers_of(anyone.get("/join/garbage", headers=html)) == (404, NO_STORE)
    found = Clock()
    clock.set_source(lambda: found.at)
    maintenance.forget()
    maintenance.forget_frame()
    monkeypatch.setattr(maintenance, "_in_background", lambda read, engine: read(engine))
    try:
        assert put(owner).status_code in (200, 201)
        running(found)
        anyone.get("/explore")  # the frame is read and kept
        for path in ("/explore", "/", "/maintainer/maity?as=public", "/for/x", "/mail/x"):
            got = anyone.get(path)
            assert headers_of(got) == (503, NO_STORE), path
            assert got.headers["retry-after"] and 'class="door-page"' in got.text, path
    finally:
        maintenance.forget()
        maintenance.forget_frame()


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/mail/verify/garbage"),
        ("post", "/mail/verify/garbage"),
        ("get", "/mail/unsubscribe/garbage"),
        ("post", "/mail/unsubscribe/garbage"),
        ("get", "/mail/second-factor-reset/garbage"),
        ("get", "/mail/account-deletion/garbage"),
        ("get", "/mail/sign-in/garbage"),
        ("get", "/mail/register/garbage"),
    ],
)
def test_every_link_page_answers_the_doors_headers(
    make_client: ClientFactory, method: str, path: str
) -> None:
    client = make_client(mail=mail_hub().mail)
    assert headers_of(getattr(client, method)(path)) == (404, NO_STORE)


def test_a_live_link_page_answers_the_doors_headers(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client, _ = setup(make_client, migrated)
    ask(client)
    url, _ = mail(migrated)
    assert headers_of(client.get(url)) == (200, NO_STORE)
    human_id = factory.human(migrated, "other")
    stored(migrated, human_id, {"email": {"language": "de"}})
    mail_client = make_client(mail=mail_hub().mail)
    assert headers_of(mail_client.get(f"/mail/unsubscribe/{link(human_id)}")) == (200, NO_STORE)
    assert headers_of(mail_client.post(f"/mail/unsubscribe/{link(human_id)}")) == (200, NO_STORE)


def test_the_registration_link_page_answers_the_doors_headers(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client, address = start(make_client, migrated, hub())
    page = client.get(address)
    assert headers_of(page) == (200, NO_STORE)
    wrong = answer(client, address, page, password="wrong-password-1")
    assert headers_of(wrong)[1] == NO_STORE
