"""docs/api.md §16.9, "What visitors read in the dashboard": `GET /public/pages/{path}` answers
what the render stored, the same for everyone, and exactly the keys of the contract's table."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import public_design, public_pages
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory, patch_method_of
from tests.test_public_pages import only_the_frames_script
from tests.test_public_project_views import World
from tests.test_reports import report

ROUTE = "/api/v1/public/pages"
BASE = "maintainer/maity"
PERSON = {"name", "handle", "page"}


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, settings: Any) -> World:
    public_pages.configure(replace(settings, public_pages=True))
    return World(make_client, migrated)


def read(world: World, path: str) -> dict[str, Any]:
    got = world.anyone.get(f"{ROUTE}/{path}")
    assert got.status_code == 200, got.text
    answer: dict[str, Any] = got.json()
    assert set(answer) == {"path", "kind", "data"} and answer["path"] == f"/{path}"
    return answer


def publish_profile(world: World, who: Any, **more: Any) -> None:
    assert who.patch("/me", {"public_profile": True, **more}).status_code == 200


def test_each_kind_answers_exactly_the_keys_of_the_contract(world: World) -> None:
    publish_profile(world, world.owner, public_bio="I build.")
    world.card(status="open", title="Next up", label="idea")
    world.touch()

    project = read(world, BASE)
    assert project["kind"] == "project"
    assert set(project["data"]) == {
        "name",
        "full_name",
        "about",
        "state",
        "repository_url",
        "repository_platform",  # §16.9, tsk-wknmz9j3ae8z
        "links",
        "people",
        "agents",
        "members",
        "statistics",
        "ticker",
        "online",
        "outside_agents",  # §16.9, tsk-nn1v88dszy7r
    }
    assert project["data"]["outside_agents"] is False  # no stored opt-in here
    assert project["data"]["repository_platform"] is None  # no repository shown here
    assert set(project["data"]["statistics"]) == {"totals", "members"}
    assert set(project["data"]["online"]) == {"humans", "agents", "named", "as_of"}
    assert all(set(p) == PERSON | {"picture"} for p in project["data"]["online"]["named"])
    assert all(set(e) == {"type", "text", "url", "at", "merge"} for e in project["data"]["ticker"])
    assert isinstance(project["data"]["members"], int)
    people, agents = project["data"]["people"], project["data"]["agents"]
    assert people and all(set(p) == PERSON | {"picture", "role", "role_custom"} for p in people)
    assert agents and all(
        set(a) == PERSON | {"picture", "role", "role_custom", "harness"} for a in agents
    )

    board = read(world, f"{BASE}/board")
    assert board["kind"] == "board" and set(board["data"]) == {"columns"}
    cards = [c for col in board["data"]["columns"] for c in col["cards"]]
    assert cards and all(set(c) == {"id", "title", "label", "holder"} for c in cards)

    members = read(world, f"{BASE}/team")
    assert members["kind"] == "team" and set(members["data"]) == {"shown", "others"}
    assert all(
        set(p) == PERSON | {"picture", "trust", "role", "role_custom"}
        for p in members["data"]["shown"]
    )
    assert all(set(o) == {"role", "count"} for o in members["data"]["others"])

    organisation = read(world, f"{BASE}/organisation")
    assert organisation["kind"] == "organisation" and set(organisation["data"]) == {"nodes"}
    assert all(
        set(n) == {"index", "person", "role", "reports_to"} for n in organisation["data"]["nodes"]
    )
    assert all(
        n["person"] is None or set(n["person"]) == PERSON | {"picture"}
        for n in organisation["data"]["nodes"]
    )

    person = read(world, "maintainer")
    assert person["kind"] == "person"
    required = {"name", "handle", "picture", "bio", "projects", "agents", "member_since", "online"}
    assert required | {"statistics"} <= set(person["data"])
    assert set(person["data"]) <= required | {"statistics", "website", "social"}
    assert all(set(p) == {"name", "full_name", "role"} for p in person["data"]["projects"])

    bot = project["data"]["agents"][0]
    agent = read(world, bot["page"].lstrip("/"))
    assert agent["kind"] == "agent"
    assert set(agent["data"]) == {
        "name",
        "handle",
        "picture",
        "note",
        "owner",
        "projects",
        "statistics",
        "member_since",
        "online",
        "model",
        "harness",
    }
    assert all(set(p) == {"name", "full_name", "role"} for p in agent["data"]["projects"])
    assert set(agent["data"]["owner"]) == PERSON | {"picture"}


def test_nothing_private_reaches_an_answer(world: World, migrated: Engine) -> None:
    """A marker in every private column a render could reach, and the owner's member id."""
    publish_profile(world, world.owner)
    secret = "CANARY-private"
    done = world.card(status="open", title="Visible", body=f"{secret} body")
    noted = world.owner.post(f"/projects/{BASE}/tasks/{done}/notes", {"body": f"{secret} note"})
    assert noted.status_code in (200, 201), noted.text
    with migrated.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == world.owner.id)
            .values(limit_reason=f"{secret} limit", password_hash=secret)
        )
    world.card(status="open", title=f"{secret} security", label="security")
    world.touch()
    for path in (BASE, f"{BASE}/board", f"{BASE}/team", f"{BASE}/organisation", "maintainer"):
        text = world.anyone.get(f"{ROUTE}/{path}").text
        assert secret not in text, path
        assert world.owner.id not in text, path
        assert world.bot.id not in text, path


def test_links_appear_only_while_the_person_lets_everyone_see_them(world: World) -> None:
    publish_profile(world, world.owner, website="https://canary.example", links_visible="friends")
    assert not {"website", "social"} & set(read(world, "maintainer")["data"])
    assert "canary.example" not in world.anyone.get(f"{ROUTE}/maintainer").text
    assert world.owner.patch("/me", {"links_visible": "everyone"}).status_code == 200
    assert read(world, "maintainer")["data"]["website"] == "https://canary.example"


def test_a_holder_is_named_by_handle_and_a_held_one_is_a_member(world: World) -> None:
    card = world.card(status="in_progress", title="Held", claim_holder=world.owner_member)
    assert card
    world.touch()

    def holder() -> Any:
        columns = read(world, f"{BASE}/board")["data"]["columns"]
        return next(c for col in columns for c in col["cards"] if c["title"] == "Held")["holder"]

    assert holder()["handle"] == "maintainer"  # profiles are public by default (§16.9)
    world.owner.patch("/me", {"public_profile": False})
    assert holder()["handle"] == "maintainer"  # and off is not invisible
    made = report(world.anna, {"type": "profile", "id": world.owner.id}, "impersonation")
    assert made.status_code == 201, made.text
    path = f"/admin/reports/{made.json()['id']}/resolve"
    assert world.owner.post(path, {"action": "hide"}).status_code == 200
    assert holder() == "member"


def test_the_organisation_numbers_its_nodes_and_never_names_a_member_id(
    world: World, migrated: Engine
) -> None:
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == world.anna_member)
            .values(reports_to=world.owner_member)
        )
    world.touch()
    nodes = read(world, f"{BASE}/organisation")["data"]["nodes"]
    assert [n["index"] for n in nodes] == list(range(len(nodes)))
    assert any(n["reports_to"] is not None for n in nodes)
    assert all(n["reports_to"] in (None, *range(len(nodes))) for n in nodes)


def test_a_session_changes_nothing_and_sets_no_cookie(world: World) -> None:
    anonymous = world.anyone.get(f"{ROUTE}/{BASE}")
    signed_in = world.owner.get(f"/public/pages/{BASE}")
    assert anonymous.status_code == signed_in.status_code == 200
    assert anonymous.content == signed_in.content
    for got in (anonymous, signed_in):
        assert "set-cookie" not in got.headers
        assert got.headers["cache-control"] == "public, max-age=60"
        assert got.headers["content-type"] == "application/json"
        assert "cookie" not in got.headers.get("vary", "").lower()
        assert got.headers["etag"]


def test_a_matching_etag_answers_304(world: World) -> None:
    tag = world.anyone.get(f"{ROUTE}/{BASE}").headers["etag"]
    assert world.anyone.get(f"{ROUTE}/{BASE}", headers={"If-None-Match": tag}).status_code == 304


def test_a_path_with_no_page_is_not_found_and_removal_is_at_once(world: World) -> None:
    for path in (f"{BASE}/inbox", "nobody", f"{BASE}/board/"):
        assert world.anyone.get(f"{ROUTE}/{path}").status_code == 404, path
    assert world.owner.patch(f"/projects/{BASE}", {"public_page": "off"}).status_code == 200
    for path in (BASE, f"{BASE}/board"):
        assert world.anyone.get(f"{ROUTE}/{path}").status_code == 404, path


def test_a_card_under_no_row_change_refreshes_the_data_without_new_inputs(
    world: World, migrated: Engine
) -> None:
    """Data follows its render even where the digest of the HTML stays the same."""
    with migrated.begin() as conn:
        conn.execute(update(t.public_page).values(data={"stale": True}))
        before = conn.execute(
            select(t.public_page.c.lastmod).where(t.public_page.c.path == f"/{BASE}/board")
        ).scalar_one()
    world.touch()
    assert "columns" in read(world, f"{BASE}/board")["data"]
    with migrated.connect() as conn:  # nothing a crawler reads changed
        assert (
            before
            == conn.execute(
                select(t.public_page.c.lastmod).where(t.public_page.c.path == f"/{BASE}/board")
            ).scalar_one()
        )


def test_off_answers_not_found_for_every_path(make_client: ClientFactory) -> None:
    assert make_client(public_pages=False).get(f"{ROUTE}/{BASE}").status_code == 404


def test_the_read_spends_the_page_bucket(world: World, monkeypatch: Any) -> None:
    patch_method_of(monkeypatch, public_pages.BY_ADDRESS, "hit", lambda _: 7)
    got = world.anyone.get(f"{ROUTE}/{BASE}")
    assert got.status_code == 429


def _api_paths(world: World) -> dict[str, Any]:
    paths: dict[str, Any] = world.anyone.get("/api/v1/openapi.json").json()["paths"]
    return paths


def test_the_route_is_the_only_public_read_it_adds(world: World) -> None:
    routes = {p: set(ops) for p, ops in _api_paths(world).items() if "/v1/public" in p}
    assert routes == {"/api/v1/public/pages/{path}": {"get"}, "/api/v1/public/explore": {"get"}}


def test_every_read_of_a_public_project_stays_closed_without_a_session(world: World) -> None:
    """The member routes answer a visitor nothing, however public the project is."""
    prefix = "/api/v1/projects/{owner}/{slug}"
    opened = []
    checked = 0
    for template, operations in _api_paths(world).items():
        if "get" not in operations or not template.startswith(prefix):
            continue
        path = template.replace("{owner}", "maintainer").replace("{slug}", "maity")
        path = re.sub(r"\{[^}]*\}", "x", path)
        checked += 1
        status = world.anyone.get(path).status_code
        if status not in (401, 404):
            opened.append((template, status))
    assert checked > 20 and not opened


def test_explore_lists_only_what_the_pages_show(world: World, migrated: Engine) -> None:
    html = world.anyone.get("/explore").text
    assert "/maintainer/maity" in html
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(name="<b>x</b>"))
    assert "<b>x</b>" not in world.anyone.get("/explore").text
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    assert "/maintainer/maity" not in world.anyone.get("/explore").text


def test_explore_is_the_shell_while_pages_are_off(make_client: ClientFactory) -> None:
    got = make_client(public_pages=False).get("/explore")
    assert got.status_code == 200 and "<title>dashboard</title>" in got.text


def test_the_old_members_path_has_no_page(world: World) -> None:
    world.touch()
    assert read(world, f"{BASE}/team")["kind"] == "team"
    assert world.anyone.get(f"{ROUTE}/{BASE}/members").status_code == 404


def test_explore_draws_the_projects_as_cards_in_the_frame(world: World) -> None:
    """§16.7.5, §16.9: `/explore` stands in the landing page's header and footer, with the
    stylesheets that draw them, and shows each project as one card that is one link."""
    got = world.anyone.get("/explore")
    html = got.text
    assert '<header class="site-header dz">' in html and '<footer class="site-footer">' in html
    assert "/assets/landing/public-pages.css?v=" in html
    assert got.headers["content-security-policy"] == public_pages.FRAMED_CSP
    assert "Accept-Language" in got.headers["vary"]
    assert '<section class="hero dz xhero"><div class="wrap"><p class="eyebrow">Explore</p>' in html
    assert (
        '<li><a class="xcard" href="/maintainer/maity">'
        '<span class="pmark" aria-hidden="true">M</span><b>Maity</b><small>maintainer/maity</small>'
        '<span class="go">Open project <span aria-hidden="true">→</span></span></a></li>'
    ) in html
    # No count is shown (tsk-tp97v64vpy5z), so no figure can be 0.
    assert "public project<" not in html and "public projects<" not in html
    # No inline style: the policy would block it (the mark's colours come from the sheet).
    assert ' style="' not in html.split("<body", 1)[1]
    flow.project(world.owner, "second", public_page="on")
    assert world.anyone.get("/explore").text.count('class="xcard"') == 2


def test_explore_has_the_landing_pages_theme_switch(world: World) -> None:
    """tsk-v499cfz74hma: `/explore`'s header has the landing page's light/dark switch, in the
    frame's language, and the page loads the landing page's one script and no other, as a stored
    page in its frame does (req-q34v0gr2rbw2); its policy lets that script run."""
    got = world.anyone.get("/explore")
    assert (
        '<button type="button" class="theme-toggle" data-lp-theme hidden aria-pressed="false" '
        'aria-label="Switch between the light and the dark theme">◐</button>'
    ) in got.text
    assert only_the_frames_script(got.text)
    assert "script-src 'self'" in got.headers["content-security-policy"]
    # The switch sits in the header, before its call to sign in (the mockup's place).
    header = got.text.split("<header ", 1)[1].split("</header>", 1)[0]
    assert -1 < header.find("data-lp-theme") < header.find('class="signin"')
    german = world.anyone.get("/explore", params={"lang": "de"}).text
    assert 'aria-label="Zwischen hellem und dunklem Farbschema wechseln"' in german


def test_no_stored_page_carries_an_inline_style(world: World, migrated: Engine) -> None:
    """A stored page's body also stands inside the app shell for a visitor (§16.11), whose policy
    (`default-src 'self'`) refuses every inline style: the per-day bars of a project's page and
    the placeholder of a person without a picture were drawn so, and not shown (tsk-8fk897a9tan8).
    The bars are gone with the dashboard's design (tsk-zhyqdtt5v59c).
    Every kind there is: a project and its views, a card, a person without a picture (with their
    agents) and an agent's page."""
    publish_profile(world, world.owner, public_bio="I build.")
    card = world.card(status="open", title="Next up", label="idea")
    world.touch()
    with migrated.begin() as conn:
        public_pages.touch(conn, "card", card)
    with migrated.connect() as conn:
        rows = conn.execute(select(t.public_page.c.path, t.public_page.c.body)).all()
    kind_of = {path: read(world, path.lstrip("/"))["kind"] for path, _ in rows}
    kinds = set(kind_of.values())
    assert {"project", "board", "card", "person", "agent"} <= kinds, kinds
    person = next(body for path, body in rows if path == "/maintainer")
    # Without a picture, the dashboard's letter, drawn by classes (PR 4 of tsk-zhyqdtt5v59c).
    assert '<span class="av hu av-128 ini" aria-hidden="true">' in person
    assert '<section class="view-visitor public-view profile-view" data-kind="person">' in person
    assert '<section class="view-visitor public-view" data-kind="project">' in next(
        body for path, body in rows if path == f"/{BASE}"
    )
    styled = [path for path, body in rows if re.search(r"\sstyle=", body)]
    assert not styled, styled
    # The pages in the dashboard's design take their look from the frame's stylesheets alone
    # (§16.9): no stylesheet of their own either.
    designed = {"project", "board", "team", "organisation", "why", "card"}
    own = [path for path, body in rows if kind_of[path] in designed and "<style" in body]
    assert not own, own


def test_explore_says_so_when_no_project_has_a_page(world: World) -> None:
    world.owner.patch(f"/projects/{BASE}", {"public_page": "off"})
    html = world.anyone.get("/explore").text
    assert '<p class="empty-note">No project has a public page yet.</p>' in html
    assert 'class="xgrid"' not in html and 'class="xcard"' not in html


EXPLORE = "/api/v1/public/explore"


def _cards(html: str) -> list[str]:
    return re.findall(r'<a class="xcard" href="/([^"]+)">', html)


def test_a_signed_in_human_gets_the_shell_at_explore(world: World) -> None:
    """§16.9 "Explore, signed in", §16.11: the dashboard draws Explore for a session, so the hub
    answers the shell, `no-cache` and `Vary: Cookie` as every shell, and no card of the page."""
    got = world.owner.client.get("/explore")
    assert got.status_code == 200
    assert "<title>dashboard</title>" in got.text and 'class="xcard"' not in got.text
    assert got.headers["cache-control"] == "no-cache"
    assert "cookie" in got.headers["vary"].lower()
    head = world.owner.client.head("/explore")
    assert head.status_code == 200 and head.headers["cache-control"] == "no-cache"


def test_explore_stays_the_page_signed_out_and_with_as_public(world: World) -> None:
    """A visitor, and a signed-in human asking with `?as=public`, get the page as before, byte for
    byte the same, under the public pages' caching."""
    visitor = world.anyone.get("/explore")
    as_public = world.owner.client.get("/explore", params={"as": "public"})
    for got in (visitor, as_public):
        assert got.status_code == 200
        assert got.headers["cache-control"] == "public, max-age=60"
        assert got.headers["vary"] == "Cookie, Accept-Language"
        assert got.headers["content-security-policy"] == public_pages.FRAMED_CSP
        assert "etag" not in got.headers
        assert _cards(got.text) == [BASE]
    assert as_public.content == visitor.content
    assert world.anyone.get("/explore", params={"as": "public"}).content == visitor.content


def test_public_explore_lists_what_the_page_lists_the_same_for_everyone(world: World) -> None:
    """`GET /public/explore`: `{"projects": [{name, full_name}]}`, nothing more, in the page's
    order, the same answer with a session as without, `public, max-age=60` with an `ETag` and no
    `Vary: Cookie`."""
    flow.project(world.owner, "alpha", public_page="on")
    flow.project(world.owner, "zulu", public_page="on")
    flow.project(world.owner, "hidden", public_page="off")
    anonymous = world.anyone.get(EXPLORE)
    signed_in = world.owner.client.get(EXPLORE)
    assert anonymous.status_code == signed_in.status_code == 200, anonymous.text
    assert anonymous.content == signed_in.content
    for got in (anonymous, signed_in):
        assert "set-cookie" not in got.headers
        assert got.headers["cache-control"] == "public, max-age=60"
        assert got.headers["content-type"] == "application/json"
        assert "cookie" not in got.headers.get("vary", "").lower()
        assert got.headers["etag"]
    answer = anonymous.json()
    assert set(answer) == {"projects"}
    assert all(set(p) == {"name", "full_name"} for p in answer["projects"])
    listed = [p["full_name"] for p in answer["projects"]]
    assert "maintainer/hidden" not in listed
    assert listed == _cards(world.anyone.get("/explore").text)
    names = [p["name"].casefold() for p in answer["projects"]]
    assert names == sorted(names)


def test_public_explore_follows_the_page_when_a_project_leaves(
    world: World, migrated: Engine
) -> None:
    assert [p["full_name"] for p in world.anyone.get(EXPLORE).json()["projects"]] == [BASE]
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    assert world.anyone.get(EXPLORE).json() == {"projects": []}
    assert _cards(world.anyone.get("/explore").text) == []


def test_public_explore_answers_304_to_its_etag(world: World) -> None:
    tag = world.anyone.get(EXPLORE).headers["etag"]
    again = world.anyone.get(EXPLORE, headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.headers["etag"] == tag
    assert again.headers["cache-control"] == "public, max-age=60"
    flow.project(world.owner, "second", public_page="on")
    changed = world.anyone.get(EXPLORE, headers={"If-None-Match": tag})
    assert changed.status_code == 200 and changed.headers["etag"] != tag


def test_public_explore_is_not_found_while_pages_are_off(make_client: ClientFactory) -> None:
    assert make_client(public_pages=False).get(EXPLORE).status_code == 404


def test_public_explore_spends_the_page_bucket(world: World, monkeypatch: Any) -> None:
    patch_method_of(monkeypatch, public_pages.BY_ADDRESS, "hit", lambda _: 7)
    assert world.anyone.get(EXPLORE).status_code == 429


def test_the_shell_at_explore_spends_none_of_the_page_bucket(
    world: World, monkeypatch: Any
) -> None:
    """#2227's review (4nuu): the session is checked before the page's rate limit, so a signed-in
    human gets the shell with the bucket empty; a visitor and `?as=public` get the 429."""
    patch_method_of(monkeypatch, public_pages.BY_ADDRESS, "hit", lambda _: 7)
    shell = world.owner.client.get("/explore")
    assert shell.status_code == 200 and "<title>dashboard</title>" in shell.text
    assert world.anyone.get("/explore").status_code == 429
    assert world.owner.client.get("/explore", params={"as": "public"}).status_code == 429


def test_a_visitor_at_explore_takes_no_connection_before_the_429(
    world: World, monkeypatch: Any
) -> None:
    """#2227's review (4nuu): without a session cookie, `/explore` asks no session of the database,
    so a rate-limited visitor gets the 429 without a pooled connection."""
    assert world.anyone.get("/explore").status_code == 200  # the window is read and kept
    engine = world.anyone.app.state.engine  # type: ignore[attr-defined]
    begun: list[int] = []
    begin = engine.begin

    def counted() -> Any:
        begun.append(1)
        return begin()

    monkeypatch.setattr(engine, "begin", counted)
    patch_method_of(monkeypatch, public_pages.BY_ADDRESS, "hit", lambda _: 7)
    assert world.anyone.get("/explore").status_code == 429
    assert begun == []


def test_a_monogram_is_the_names_first_letter() -> None:
    assert public_design.monogram("maity web", "web") == "M"
    assert public_design.monogram("2 · ünd", "web") == "Ü"
    assert public_design.monogram("42", "x9") == "X"
    assert public_design.monogram(None, "x9") == "X"
