"""tsk-phjz93fq73zn: the full bytes of every page the hub serves in the landing page's frame
(§16.7.5, §16.9), pinned, so the way the frame is assembled can change without the served HTML
changing by one byte.

What is pinned: a stored public page inside the app shell (the frame's header and footer with the
`site-` ids, `data-served-path`, the footer's languages under this page's own path and Sign in
coming back with `?next=`), the same page with `?as=public` in the frame alone, both for a
visitor and for someone signed in, with the landing page set up and disabled, in the page's
language and in another one, with a query to keep and at an address that needs escaping; and the
other pages drawn in the same frame (the landing page, a legal page, `/explore`, a mail link's
door, the join page).

How the snapshots were made: each file under `data/public_frame/` (one per variant, named by
it) is the body as served by the code before the frame's assembly was cleaned up.

Regenerate only for a change of the served bytes that is meant, with the one command, from the
repository's root (`REGENERATE`):

    hub/.venv/bin/python -m pytest hub/tests/test_public_frame_bytes.py --update-public-frame

It rewrites the file of every variant whose bytes differ, writes a missing one, and leaves the
others untouched; review the diff of the files in the change. Without the option, a variant whose
bytes differ fails with its file name, a diff and that command, and so does a missing file:
nothing writes itself.

The inputs are fixed so the bytes do not depend on anything else: a hand-written app shell and
hand-written stored pages (not `render.page_document`), a landing page without counters, the legal
pages set at a fixed moment (their version is shown), and the
landing assets' addresses and pictures (`landing_files.url`, `landing_files.svg`) as fixed
strings, so an edit of a stylesheet or of the mark does not touch these files. Nothing is
normalised: the comparison is of the bytes as served.
"""

from __future__ import annotations

import difflib
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import clock, landing_files, public_pages, render
from maity_hub.frame import frame_inputs
from tests import flow
from tests.conftest import UPDATE_PUBLIC_FRAME, ClientFactory

SNAPSHOTS = Path(__file__).resolve().parent / "data" / "public_frame"
REGENERATE = (
    f"hub/.venv/bin/python -m pytest hub/tests/test_public_frame_bytes.py {UPDATE_PUBLIC_FRAME}"
)

# The app shell as a visitor's browser gets it, shaped as web/index.html is where the hub reads
# it (`shell.page_in_shell`): the title, description and og: lines, the app's bar and `<main>`.
SHELL = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Maity</title>'
    '<meta name="description" content="The dashboard">'
    '<meta property="og:title" content="Maity">'
    '<meta property="og:description" content="The dashboard">'
    '<link rel="stylesheet" href="css/app.css"></head>'
    '<body><header id="header" class="bar"><a href="./">maity</a></header>'
    '<main id="main"><p>Loading</p></main><script src="js/app.js"></script></body></html>'
)

# The mark with the `style` attributes `public_frame` takes off, and the hero's rings.
MARK = (
    '<svg class="mark" viewBox="0 0 10 10" aria-hidden="true">'
    '<circle cx="5" cy="5" r="4" style="fill:#3b5bdb"/>'
    '<circle cx="5" cy="5" r="2" style="fill:#fff" /></svg>'
)
RINGS = '<svg class="rings" role="img" aria-label="{label}"><text>{you}</text></svg>'


def _stored(title: str, canonical: str, main: str, *, robots: bool = False) -> str:
    """A stored page in the shape `render.page_document` writes, typed out."""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<title>{title}</title><meta name="description" content="We build things.">'
        f'<link rel="canonical" href="https://hub.example{canonical}">'
        + ('<meta name="robots" content="noindex">' if robots else "")
        + f'</head><body><main class="wrap">{main}</main></body></html>'
    )


PLAIN = "/oz-team"
DESIGNED = "/oz-team/maity"
PROFILE = "/zoe-k"
ODD = "/oz-team/café&co'x"  # escaped in an attribute, encoded in `?next=`

PAGES = {
    # Not in the dashboard's design, with the hero's empty call-to-action slot.
    PLAIN: _stored(
        "OZ Team &amp; friends",
        PLAIN,
        '<h1>OZ Team</h1><p>We build things.</p><span class="cta-slot"></span>',
    ),
    # In the dashboard's design, with the slot.
    DESIGNED: _stored(
        "Maity",
        DESIGNED,
        '<section class="view-visitor public-view" data-kind="project">'
        '<section class="phero hero dz"><div class="wrap"><h1>Maity</h1>'
        '<span class="cta-slot"></span></div></section></section>',
    ),
    # A person's page: the dashboard's design, no slot, kept out of search.
    PROFILE: _stored(
        "Zoë K",
        PROFILE,
        '<section class="view-visitor public-view profile-view" data-kind="person">'
        "<h1>Zoë K</h1></section>",
        robots=True,
    ),
    ODD: _stored("Café &amp; Co", "/oz-team/caf%C3%A9&amp;co&#x27;x", "<h1>Café</h1>"),
}


def _sections(works: str, source: str, faq: str) -> list[dict[str, Any]]:
    return [
        {
            "type": "hero",
            "enabled": True,
            "title": "Bring your agents.",
            "cta_primary": {"label": "Create your account", "href": "/register"},
        },
        {
            "type": "steps",
            "enabled": True,
            "title": works,
            "nav_label": works,
            "items": [{"title": "Join", "text": "Run it."}],
        },
        {
            "type": "opensource",
            "enabled": True,
            "title": source,
            "nav_label": source,
            "tiles": [{"title": "MIT", "text": "Read it."}],
            "links": [
                {"label": "GitHub", "href": "https://github.com/oliver-zehentleitner/maity"},
                {"label": "Keep the Why", "href": "https://keepthewhy.com/?a=1&b=2"},
            ],
        },
        {
            "type": "faq",
            "enabled": True,
            "title": faq,
            "nav_label": faq,
            "items": [{"q": "What is it?", "a": "A hub."}],
        },
    ]


LANDING = {
    "enabled": True,
    "default_language": "en",
    "pages": {
        "en": {
            "title": "Maity",
            "description": "A hub",
            "sections": _sections("How it works", "Open Source", "FAQ"),
        },
        "de": {
            "title": "Maity",
            "description": "Ein Hub",
            "sections": _sections("So geht's & mehr", "Open Source", "FAQ"),
        },
    },
    "footer": {
        "operator": "Oliver & Co",
        "social": [
            {"label": "X", "href": "https://x.com/maityteam"},
            {"label": "Mastodon", "href": "https://mastodon.social/@maityteam"},
            {"label": "GitHub", "href": "https://github.com/oliver-zehentleitner"},
        ],
    },
}


@pytest.fixture(autouse=True)
def _fixed_inputs(monkeypatch: pytest.MonkeyPatch, web_dir: Path) -> Iterator[None]:
    """The shell and the landing assets as fixed strings (see the module's docstring)."""
    (web_dir / "index.html").write_text(SHELL, encoding="utf-8")
    real_url, real_svg = landing_files.url, landing_files.svg

    def url(name: str) -> str | None:
        return f"{landing_files.PREFIX}{name}?v=0123456789abcdef" if real_url(name) else None

    def svg(name: str) -> str:
        return {"mark.svg": MARK, "hero-rings.svg": RINGS}.get(name) or real_svg(name)

    monkeypatch.setattr(landing_files, "url", url)
    monkeypatch.setattr(landing_files, "svg", svg)
    public_pages.BY_ADDRESS.reset()
    yield
    public_pages.BY_ADDRESS.reset()


class Hub:
    """A hub that serves public pages, its admin signed in, a visitor's client, the pages of
    `PAGES` stored. Every client is made before the pages are stored: an app renders every page
    again when it starts (§16.9)."""

    def __init__(self, make_client: ClientFactory, migrated: Engine, *, landing: bool) -> None:
        self.migrated = migrated
        self.anyone = make_client(public_pages=True)
        self.owner = flow.human(lambda **kw: make_client(public_pages=True, **kw), migrated)
        if landing:
            done = self.owner.patch("/admin/settings/landing", LANDING)
            assert done.status_code == 200, done.text
            # A legal page's version is the moment it was set, shown on the page: a fixed one.
            clock.set_source(lambda: datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
            try:
                for key, en, de in (
                    ("imprint", "Imprint", "Impressum"),
                    ("privacy", "Privacy", ""),
                ):
                    pages = {"en": {"title": en, "markdown": "Maity & *Co*."}}
                    if de:
                        pages["de"] = {"title": de, "markdown": "Maity & *Co*."}
                    done = self.owner.patch("/admin/settings/legal", {key: pages})
                    assert done.status_code == 200, done.text
            finally:
                clock.reset()
        with migrated.begin() as conn:
            for path, body in PAGES.items():
                public_pages.put(
                    conn,
                    path=path,
                    kind="organisation",
                    target_id=f"pin-{path}",
                    body=body,
                    inputs="pinned",
                    lastmod=clock.now(),
                    view="organisation_page",
                    data={},
                )

    def get(self, url: str, *, signed_in: bool = False, reader: str | None = None) -> bytes:
        """The body served at `url`; `reader` is the `Accept-Language` sent."""
        public_pages.BY_ADDRESS.reset()
        client = self.owner.client if signed_in else self.anyone
        got = client.get(url, headers={"Accept-Language": reader} if reader else {})
        assert got.status_code == 200, (url, got.status_code)
        return got.content

    def inputs(self) -> Any:
        with self.migrated.begin() as conn:
            return frame_inputs(conn)


def _readable(page: bytes) -> list[str]:
    return page.decode("utf-8", "replace").replace("><", ">\n<").splitlines(keepends=True)


@pytest.fixture
def update(request: pytest.FixtureRequest) -> bool:
    """Whether this run rewrites the snapshots (`--update-public-frame`, tests/conftest.py)."""
    return bool(request.config.getoption(UPDATE_PUBLIC_FRAME))


def _compare(served: dict[str, bytes], update: bool) -> None:
    """Each body against its variant's file. With `update`, a file that differs or is missing
    is written and the others are left as they are; without, each such variant fails, named by
    its file, with the command that regenerates the snapshots."""
    differs = []
    for name, body in served.items():
        file = SNAPSHOTS / f"{name}.html"
        pinned = file.read_bytes() if file.exists() else None
        if pinned == body:
            continue
        if update:
            SNAPSHOTS.mkdir(parents=True, exist_ok=True)
            file.write_bytes(body)
            continue
        where = f"tests/data/public_frame/{name}.html"
        if pinned is None:
            differs.append(f"{name}: no snapshot ({where})")
            continue
        diff = "".join(
            difflib.unified_diff(
                _readable(pinned), _readable(body), f"pinned/{name}", f"served/{name}", n=2
            )
        )
        differs.append(f"{name}: the served bytes differ from {where}\n{diff}")
    assert not differs, (
        "\n".join(differs) + "\nIf this change of the served bytes is meant, regenerate the "
        f"snapshots from the repository's root and review their diff:\n    {REGENERATE}"
    )


Variant = Callable[["Hub"], bytes]

# With the landing page set up: header links, the hero's call to action, the footer's columns
# and its language switch.
LANDING_VARIANTS: dict[str, Variant] = {
    # The app shell, a visitor: the page's own path as the base of the footer's languages.
    "shell-plain": lambda hub: hub.get(PLAIN),
    "shell-plain-lang-de": lambda hub: hub.get(f"{PLAIN}?lang=de"),
    "shell-plain-accept-de": lambda hub: hub.get(PLAIN, reader="de"),
    "shell-plain-query": lambda hub: hub.get(
        f"{PLAIN}?report=1&tag=a&tag=b&q=caf%C3%A9&x=a%26b%3D%22"
    ),
    "shell-plain-query-lang-de": lambda hub: hub.get(f"{PLAIN}?report=1&lang=de&lang=fr"),
    "shell-designed": lambda hub: hub.get(DESIGNED),
    "shell-designed-lang-de": lambda hub: hub.get(f"{DESIGNED}?lang=de"),
    "shell-profile": lambda hub: hub.get(PROFILE),
    "shell-odd-path": lambda hub: hub.get("/oz-team/caf%C3%A9&co'x"),
    "shell-odd-path-query-de": lambda hub: hub.get("/oz-team/caf%C3%A9&co'x?a=%26&lang=de"),
    # `?as=public`: the frame alone, no base path, no `next`, no ids.
    "public-plain": lambda hub: hub.get(f"{PLAIN}?as=public"),
    "public-plain-lang-de": lambda hub: hub.get(f"{PLAIN}?as=public&lang=de"),
    "public-plain-query": lambda hub: hub.get(f"{PLAIN}?report=1&as=public&q=caf%C3%A9&x=a%26b"),
    "public-designed": lambda hub: hub.get(f"{DESIGNED}?as=public"),
    "public-profile-accept-de": lambda hub: hub.get(f"{PROFILE}?as=public", reader="de"),
    "public-odd-path": lambda hub: hub.get("/oz-team/caf%C3%A9&co'x?as=public"),
    # Signed in: the dashboard's shell without the page, and with `?as=public` the frame.
    "signed-in-shell": lambda hub: hub.get(PLAIN, signed_in=True),
    "signed-in-public": lambda hub: hub.get(f"{PLAIN}?as=public", signed_in=True),
    "signed-in-public-lang-de": lambda hub: hub.get(
        f"{DESIGNED}?as=public&lang=de", signed_in=True
    ),
    # The other pages in the same frame.
    "landing": lambda hub: hub.get("/"),
    "landing-lang-de": lambda hub: hub.get("/?lang=de"),
    "legal": lambda hub: hub.get("/impressum"),
    "legal-lang-de": lambda hub: hub.get("/impressum?lang=de"),
    "legal-one-language": lambda hub: hub.get("/privacy?lang=de"),
    "explore": lambda hub: hub.get("/explore"),
    "explore-lang-de-query": lambda hub: hub.get("/explore?x=1&lang=de"),
    "door": lambda hub: render.door_document(
        lang="en",
        title="Sign in",
        content="<p>Open it.</p>",
        inputs=hub.inputs(),
        accept_language=None,
    ).encode(),
    "door-de": lambda hub: render.door_document(
        lang="de",
        title="Anmelden",
        content="<p>Öffnen.</p>",
        inputs=hub.inputs(),
        accept_language="de",
    ).encode(),
    "join": lambda hub: render.join_document(
        title="Join",
        content="<h1>Join</h1>",
        note="Run it.",
        inputs=hub.inputs(),
        accept_language="de",
    ).encode(),
}

# With the landing page disabled (the instance's default): no header links, no call to action,
# no language switch, Sign in and Register still there.
DISABLED_VARIANTS: dict[str, Variant] = {
    "disabled-shell-plain": lambda hub: hub.get(PLAIN),
    "disabled-shell-plain-lang-de": lambda hub: hub.get(f"{PLAIN}?lang=de"),
    "disabled-shell-designed-query": lambda hub: hub.get(f"{DESIGNED}?report=1"),
    "disabled-shell-odd-path": lambda hub: hub.get("/oz-team/caf%C3%A9&co'x"),
    "disabled-public-plain": lambda hub: hub.get(f"{PLAIN}?as=public"),
    "disabled-public-plain-accept-de": lambda hub: hub.get(f"{PLAIN}?as=public", reader="de"),
    "disabled-signed-in-public": lambda hub: hub.get(f"{DESIGNED}?as=public", signed_in=True),
    "disabled-explore": lambda hub: hub.get("/explore"),
    "disabled-door": lambda hub: render.door_document(
        lang="en",
        title="Sign in",
        content="<p>Open it.</p>",
        inputs=hub.inputs(),
        accept_language=None,
    ).encode(),
}


def test_the_frame_of_every_page_with_the_landing_page_is_pinned(
    make_client: ClientFactory, migrated: Engine, update: bool
) -> None:
    hub = Hub(make_client, migrated, landing=True)
    _compare({name: variant(hub) for name, variant in LANDING_VARIANTS.items()}, update)


def test_the_frame_of_every_page_without_the_landing_page_is_pinned(
    make_client: ClientFactory, migrated: Engine, update: bool
) -> None:
    hub = Hub(make_client, migrated, landing=False)
    _compare({name: variant(hub) for name, variant in DISABLED_VARIANTS.items()}, update)


def test_the_frame_without_the_landing_assets_is_pinned(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch, update: bool
) -> None:
    """A hub built without the landing assets: the frame's inline style in their place, and no
    script for the theme switch."""
    hub = Hub(make_client, migrated, landing=True)
    monkeypatch.setattr(landing_files, "url", lambda name: None)
    _compare(
        {
            "no-assets-shell-plain": hub.get(PLAIN),
            "no-assets-shell-designed": hub.get(DESIGNED),
            "no-assets-public-plain": hub.get(f"{PLAIN}?as=public"),
        },
        update,
    )


def test_a_changed_or_missing_snapshot_fails_naming_its_variant_and_the_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nothing writes itself without the option: a variant whose bytes differ and one without a
    file both fail, each named, with the one command that regenerates them; with the option,
    only those two files are written."""
    tmp_path = tmp_path / "snapshots"  # beside the autouse fixture's web directory
    tmp_path.mkdir()
    monkeypatch.setattr(sys.modules[__name__], "SNAPSHOTS", tmp_path)
    (tmp_path / "same.html").write_bytes(b"<p>same</p>")
    (tmp_path / "changed.html").write_bytes(b"<p>before</p>")
    served = {"same": b"<p>same</p>", "changed": b"<p>after</p>", "new": b"<p>new</p>"}
    with pytest.raises(AssertionError) as failed:
        _compare(served, update=False)
    message = str(failed.value)
    assert "changed: the served bytes differ from tests/data/public_frame/changed.html" in message
    assert "-<p>before</p>" in message and "+<p>after</p>" in message
    assert "new: no snapshot (tests/data/public_frame/new.html)" in message
    assert not any(line.startswith("same") for line in message.splitlines())
    assert REGENERATE in message
    assert not (tmp_path / "new.html").exists()
    assert (tmp_path / "changed.html").read_bytes() == b"<p>before</p>"
    untouched = (tmp_path / "same.html").stat().st_mtime_ns
    _compare(served, update=True)
    assert {f.name: f.read_bytes() for f in tmp_path.iterdir()} == {
        f"{name}.html": body for name, body in served.items()
    }
    assert (tmp_path / "same.html").stat().st_mtime_ns == untouched
    _compare(served, update=False)  # and the next run compares clean
