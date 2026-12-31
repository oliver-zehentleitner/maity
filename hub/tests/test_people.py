"""docs/api.md §6.27: `GET /people/{handle}`, a person or an organisation as the dashboard shows
them to a signed-in human, and every branch of what the caller may see."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import avatars, clock, moderation, public_pages
from maity_hub import tables as t
from maity_hub.routes import people as people_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_avatars import image, put_human
from tests.test_orgs import add_member, make_org

P = "/people"


def pages(make_client: ClientFactory) -> ClientFactory:
    """A client factory for a hub that serves public pages."""
    return lambda **kw: make_client(public_pages=True, **kw)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(pages(make_client), migrated)
    flow.project(human)
    return human


@pytest.fixture
def stranger(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(pages(make_client), migrated, "stranger")


def _project_id(engine: Engine, slug: str) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(select(t.project.c.id).where(t.project.c.slug == slug)).scalar_one()
        )


def _serve(engine: Engine, kind: str, target_id: str, path: str) -> None:
    """A page in the store, as the hub keeps it while it serves the page (§16.9)."""
    with engine.begin() as conn:
        public_pages.put(
            conn,
            path=path,
            kind=kind,
            target_id=target_id,
            body="<html></html>",
            inputs="x",
            lastmod=clock.now(),
            view="person",
            data={},
        )


def _set_human(engine: Engine, human_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == human_id).values(**values))


def _with_picture(human: flow.Human) -> None:
    assert put_human(human, "/me/avatar", image()).status_code == 200


def _reads(engine: Engine, human: flow.Human, owner_id: str) -> bool:
    """Whether the human may read the image of `owner_id` (§6.10)."""
    reader = SimpleNamespace(kind="human", human_id=human.id)
    with engine.connect() as conn:
        return avatars.may_read(conn, reader, owner_id)


def _not_found(response: Any) -> Any:
    assert response.status_code == 404, response.text
    return response.json()


# --- who may ask -----------------------------------------------------------------------------


def test_only_a_signed_in_human_reads_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    refused = agent.get(f"{P}/maintainer")
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"
    assert make_client().get(f"/api/v1{P}/maintainer").status_code == 401


# --- the caller's own handle -------------------------------------------------------------------


def test_the_callers_own_handle_shows_everything_of_its_own(
    owner: flow.Human, migrated: Engine
) -> None:
    flow.project(owner, "second")
    _with_picture(owner)
    owner.patch("/me", {"public_profile": False, "public_bio": "my own words"})  # still theirs
    got = owner.get(f"{P}/maintainer")
    assert got.status_code == 200, got.text
    assert got.headers["cache-control"] == "private, no-store"
    body = got.json()
    assert (body["kind"], body["handle"], body["page_served"]) == ("human", "maintainer", True)
    assert body["public_bio"] == "my own words"
    assert body["avatar_url"] is not None
    assert body["projects"] == [
        {"full_name": "maintainer/maity", "name": "Maity", "shared": True},
        {"full_name": "maintainer/second", "name": "Second", "shared": True},
    ]
    assert body["projects_total"] == 2
    assert "members" not in body and "website" not in body and "social" not in body  # none set


# --- one answer for everything the caller may not see ----------------------------------------


def test_every_hidden_case_is_the_same_not_found(
    owner: flow.Human, stranger: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent_handle = owner.get(f"/projects/maintainer/maity/members/{agent.id}").json()["handle"]
    nobody = _not_found(stranger.get(f"{P}/no-such-name"))
    assert _not_found(stranger.get(f"{P}/{agent_handle}")) == nobody  # an agent's handle
    owner.patch("/me", {"public_profile": False, "public_bio": "off words"})
    off = stranger.get(f"{P}/maintainer").json()  # off is not invisible: handle and name stay
    assert (off["handle"], off["page_served"], off["projects_total"]) == ("maintainer", True, 0)
    assert "public_bio" not in off
    for column, value in (
        ("deleted_at", clock.now()),
        ("suspended_at", clock.now()),
        ("account_status", "pending"),
    ):
        shared = factory.human(migrated, f"gone-{column.replace('_', '-')}")
        factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=shared)
        assert owner.get(f"{P}/gone-{column.replace('_', '-')}").status_code == 200
        _set_human(migrated, shared, **{column: value})
        assert _not_found(owner.get(f"{P}/gone-{column.replace('_', '-')}")) == nobody, column


# --- a person -------------------------------------------------------------------------------


def test_a_public_page_shows_a_stranger_the_bio_and_the_public_picture(
    owner: flow.Human, stranger: flow.Human
) -> None:
    _with_picture(owner)
    owner.patch("/me", {"public_profile": True, "public_bio": "I build agents."})
    body = stranger.get(f"{P}/maintainer").json()
    assert (body["page_served"], body["public_bio"]) == (True, "I build agents.")
    # A public picture, at the address that names no account (§6.10, §6.27).
    assert body["avatar_url"].startswith("/api/v1/avatars/public/")
    assert owner.id not in body["avatar_url"]
    assert stranger.client.get(body["avatar_url"]).status_code == 200
    owner.patch("/me", {"public_profile": False})
    assert stranger.get(f"{P}/maintainer").json()["avatar_url"] is None
    assert (body["projects"], body["projects_total"]) == ([], 0)


def test_with_the_profile_off_a_shared_project_shows_the_details(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    _with_picture(owner)
    owner.patch("/me", {"public_profile": False, "public_bio": "for colleagues"})
    assert "public_bio" not in stranger.get(f"{P}/maintainer").json()
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=stranger.id)
    body = stranger.get(f"{P}/maintainer").json()
    assert body["page_served"] is True and body["public_bio"] == "for colleagues"
    assert body["avatar_url"] is not None  # a shared project lets the caller see it
    assert body["projects"] == [{"full_name": "maintainer/maity", "name": "Maity", "shared": True}]


def test_a_served_project_page_lists_the_project_unshared_and_archived_ones_only_shared(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    flow.project(owner, "open-one")
    flow.project(owner, "old-one")
    _serve(migrated, "project", _project_id(migrated, "open-one"), "/maintainer/open-one")
    _serve(migrated, "project", _project_id(migrated, "old-one"), "/maintainer/old-one")
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).where(t.project.c.slug == "old-one").values(state="archived")
        )
    body = stranger.get(f"{P}/maintainer").json()
    assert body["projects"] == [
        {"full_name": "maintainer/open-one", "name": "Open-One", "shared": False}
    ]
    assert body["projects_total"] == 1
    factory.membership(migrated, _project_id(migrated, "old-one"), "coder", human_id=stranger.id)
    names = [p["full_name"] for p in stranger.get(f"{P}/maintainer").json()["projects"]]
    assert names == ["maintainer/old-one", "maintainer/open-one"]  # archived, shared: listed


def test_without_public_pages_nothing_counts_as_served(
    owner: flow.Human, stranger: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    owner.patch("/me", {"public_profile": True, "public_bio": "I build agents."})
    _serve(migrated, "project", _project_id(migrated, "maity"), "/maintainer/maity")
    off = flow.human(make_client, migrated, "reader")  # a hub with public pages off
    _not_found(off.get(f"{P}/maintainer"))


def test_a_hold_takes_the_page_and_the_bio_away(
    owner: flow.Human, stranger: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.patch("/me", {"public_profile": True, "public_bio": "I build agents."})
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=stranger.id)
    held = SimpleNamespace(action="hide", at=clock.now(), report_id="rep-1")
    real = moderation.hold
    monkeypatch.setattr(
        moderation,
        "hold",
        lambda conn, kind, target: held if target == owner.id else real(conn, kind, target),
    )
    body = stranger.get(f"{P}/maintainer").json()
    assert body["page_served"] is False and "public_bio" not in body
    assert body["projects_total"] == 1  # still a colleague


def test_a_held_profile_shows_a_stranger_nothing_and_a_colleague_the_shared_projects(
    owner: flow.Human,
    stranger: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§6.27, §16.8: the projects a caller does not share are those the person's public page
    shows, and a hold serves no page, whatever `public_profile` says. So a held person with a
    public profile and a public project is `not_found` to a stranger, a colleague sees the shared
    projects only, and the person sees everything of their own. Unheld, nothing changes."""
    colleague = flow.human(pages(make_client), migrated, "colleague")
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=colleague.id)
    owner.patch("/me", {"public_profile": True, "public_bio": "I build agents."})
    flow.project(owner, "open-one")
    _serve(migrated, "project", _project_id(migrated, "open-one"), "/maintainer/open-one")
    # Unheld: the stranger sees the public project, the colleague both.
    unheld = stranger.get(f"{P}/maintainer").json()
    assert [p["full_name"] for p in unheld["projects"]] == ["maintainer/open-one"], unheld
    assert unheld["page_served"] is True and unheld["public_bio"] == "I build agents."
    both = [p["full_name"] for p in colleague.get(f"{P}/maintainer").json()["projects"]]
    assert both == ["maintainer/maity", "maintainer/open-one"]
    held = SimpleNamespace(action="hide", at=clock.now(), report_id="rep-1")
    real = moderation.hold
    monkeypatch.setattr(
        moderation,
        "hold",
        lambda conn, kind, target: held if target == owner.id else real(conn, kind, target),
    )
    nobody = _not_found(stranger.get(f"{P}/no-such-name"))
    assert _not_found(stranger.get(f"{P}/maintainer")) == nobody  # the same answer
    seen = colleague.get(f"{P}/maintainer").json()
    assert seen["projects"] == [{"full_name": "maintainer/maity", "name": "Maity", "shared": True}]
    assert seen["projects_total"] == 1
    assert seen["page_served"] is False and "public_bio" not in seen
    mine = owner.get(f"{P}/maintainer").json()
    names = [p["full_name"] for p in mine["projects"]]
    assert names == ["maintainer/maity", "maintainer/open-one"]
    assert mine["public_bio"] == "I build agents."


def test_the_list_is_cut_at_its_limit_and_says_how_many(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for slug in ("b-one", "c-one"):
        flow.project(owner, slug)
    monkeypatch.setattr(people_routes, "PROJECTS_SHOWN", 2)
    body = owner.get(f"{P}/maintainer").json()
    assert [p["full_name"] for p in body["projects"]] == ["maintainer/b-one", "maintainer/c-one"]
    assert body["projects_total"] == 3


def _links(who: flow.Human, visible: str) -> None:
    done = who.patch(
        "/me",
        {"website": "https://example.org", "social": {"github": "oz"}, "links_visible": visible},
    )
    assert done.status_code == 200, done.text


def test_links_show_exactly_where_links_visible_admits_the_caller(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    _links(owner, "colleagues")
    mine = owner.get(f"{P}/maintainer").json()  # one's own, always
    assert mine["website"] == "https://example.org" and mine["social"]["github"]
    assert "website" not in stranger.get(f"{P}/maintainer").json()  # a link not admitted
    _links(owner, "everyone")
    body = stranger.get(f"{P}/maintainer").json()
    assert (body["website"], body["projects_total"], body["page_served"]) == (
        "https://example.org",
        0,
        True,
    )
    owner.patch("/me", {"public_profile": False})  # off: links for shared projects only
    assert "website" not in stranger.get(f"{P}/maintainer").json()
    owner.patch("/me", {"public_profile": True})
    _links(owner, "colleagues")
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=stranger.id)
    assert stranger.get(f"{P}/maintainer").json()["website"] == "https://example.org"
    _links(owner, "private")
    assert "website" not in stranger.get(f"{P}/maintainer").json()


def test_a_hold_makes_everyone_count_as_colleagues(
    owner: flow.Human, stranger: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _links(owner, "everyone")
    assert stranger.get(f"{P}/maintainer").status_code == 200
    held = SimpleNamespace(action="hide", at=clock.now(), report_id="rep-1")
    real = moderation.hold
    monkeypatch.setattr(
        moderation,
        "hold",
        lambda conn, kind, target: held if target == owner.id else real(conn, kind, target),
    )
    _not_found(stranger.get(f"{P}/maintainer"))  # a stranger is no colleague
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=stranger.id)
    assert stranger.get(f"{P}/maintainer").json()["website"] == "https://example.org"


def _follow(who: flow.Human, handle: str) -> None:
    done = who.client.put(f"/api/v1{P}/{handle}/contact", headers={"X-CSRF-Token": who.csrf})
    assert done.status_code == 204, done.text


def _unfollow(who: flow.Human, handle: str) -> None:
    done = who.delete(f"{P}/{handle}/contact")
    assert done.status_code == 204, done.text


def test_friends_show_the_links_to_whom_the_person_follows_without_a_shared_project(
    owner: flow.Human, stranger: flow.Human
) -> None:
    """§6.27: a contact whom `friends` admits reads the links without a shared project or a
    public profile; the person's followers do not, and the bio stays where it was."""
    owner.patch("/me", {"public_profile": False, "public_bio": "for colleagues"})
    _links(owner, "friends")
    assert "website" not in stranger.get(f"{P}/maintainer").json()
    _follow(stranger, "maintainer")  # the stranger follows the owner: not the direction
    assert "website" not in stranger.get(f"{P}/maintainer").json()
    _follow(owner, "stranger")  # the owner follows the stranger
    body = stranger.get(f"{P}/maintainer").json()
    assert body["website"] == "https://example.org"
    assert body["social"] == {"github": "https://github.com/oz"}
    assert "public_bio" not in body and body["projects_total"] == 0
    _links(owner, "friends_and_colleagues")
    assert stranger.get(f"{P}/maintainer").json()["website"] == "https://example.org"
    for value in ("colleagues", "private"):
        _links(owner, value)
        assert "website" not in stranger.get(f"{P}/maintainer").json(), value
    _links(owner, "friends")
    _unfollow(owner, "stranger")
    assert "website" not in stranger.get(f"{P}/maintainer").json()


def test_a_contact_whom_only_the_links_show_the_person_is_not_found_without_them(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """On a hub without public pages the person shows a stranger nothing (`not_found`); once
    the person follows them, `friends` shows the links, and the person is found (§6.27)."""
    person = flow.human(make_client, migrated)  # maintainer
    reader = flow.human(make_client, migrated, "reader")
    _links(person, "friends")
    nobody = _not_found(reader.get(f"{P}/no-such-name"))
    assert _not_found(reader.get(f"{P}/maintainer")) == nobody
    _follow(reader, "maintainer")  # following the person shows nothing
    assert _not_found(reader.get(f"{P}/maintainer")) == nobody
    _follow(person, "reader")
    body = reader.get(f"{P}/maintainer").json()
    assert (body["website"], body["page_served"], body["projects_total"]) == (
        "https://example.org",
        False,
        0,
    )
    _unfollow(person, "reader")
    assert _not_found(reader.get(f"{P}/maintainer")) == nobody


def test_a_hold_lets_friends_reach_only_contacts_who_are_colleagues(
    owner: flow.Human,
    stranger: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§6.27: under a hold `friends` admits only those of the person's contacts who share an
    active project, `friends_and_colleagues` acts as `colleagues`; a contact the links alone
    showed the person to gets `not_found`."""
    colleague = flow.human(pages(make_client), migrated, "colleague")
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=colleague.id)
    _links(owner, "friends")
    _follow(owner, "stranger")
    assert stranger.get(f"{P}/maintainer").json()["website"] == "https://example.org"
    held = SimpleNamespace(action="hide", at=clock.now(), report_id="rep-1")
    real = moderation.hold
    monkeypatch.setattr(
        moderation,
        "hold",
        lambda conn, kind, target: held if target == owner.id else real(conn, kind, target),
    )
    _not_found(stranger.get(f"{P}/maintainer"))  # a contact, no colleague
    assert "website" not in colleague.get(f"{P}/maintainer").json()  # a colleague, no contact
    _follow(owner, "colleague")
    assert colleague.get(f"{P}/maintainer").json()["website"] == "https://example.org"
    _links(owner, "friends_and_colleagues")
    _unfollow(owner, "colleague")
    assert colleague.get(f"{P}/maintainer").json()["website"] == "https://example.org"
    _not_found(stranger.get(f"{P}/maintainer"))  # still a contact, still no colleague


# --- an organisation ---------------------------------------------------------------------------


def test_a_member_of_the_organisation_sees_its_members_and_projects(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    org = make_org(owner)
    add_member(migrated, org["id"], stranger.id, "member")
    made = owner.post(
        "/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team", "public_page": "off"}
    )
    assert made.status_code == 201, made.text
    _with_picture(owner)
    body = stranger.get(f"{P}/oz-team").json()
    assert (body["kind"], body["handle"], body["page_served"]) == ("organisation", "oz-team", False)
    assert _reads(migrated, stranger, org["id"])  # its members read its picture (§6.10)
    # Its projects only where their page is served or the caller is in them (§6.27).
    assert (body["projects"], body["projects_total"]) == ([], 0)
    roles = {m["handle"]: m["role"] for m in body["members"]}
    assert roles == {"maintainer": "owner", "stranger": "member"}
    assert "public_bio" not in body and "website" not in body
    pictures = {m["handle"]: m["avatar_url"] for m in body["members"]}
    # A fellow member of the organisation reads its picture, not each other's (§6.10): the
    # owner's shows only as the public picture of a person with a page.
    assert pictures["maintainer"].startswith("/api/v1/avatars/public/")
    factory.membership(migrated, _project_id(migrated, "maity"), "coder", human_id=stranger.id)
    pictures = {
        m["handle"]: m["avatar_url"] for m in stranger.get(f"{P}/oz-team").json()["members"]
    }
    assert pictures["maintainer"] is not None  # now they share a project
    assert stranger.client.get(pictures["maintainer"]).status_code == 200


def test_an_outsider_sees_an_organisation_only_through_what_it_serves(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    org = make_org(owner)
    owner.post(
        "/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team", "public_page": "off"}
    )
    _not_found(stranger.get(f"{P}/oz-team"))
    _serve(migrated, "project", _project_id(migrated, "shop"), "/oz-team/shop")
    body = stranger.get(f"{P}/oz-team").json()
    assert body["projects"] == [{"full_name": "oz-team/shop", "name": "Shop", "shared": False}]
    assert "members" not in body and body["avatar_url"] is None
    assert not _reads(migrated, stranger, org["id"])
    _serve(migrated, "organisation", org["id"], "/oz-team")
    assert stranger.get(f"{P}/oz-team").json()["page_served"] is True


def test_a_deleted_organisation_is_not_found(owner: flow.Human, migrated: Engine) -> None:
    org = make_org(owner)
    with migrated.begin() as conn:
        conn.execute(update(t.org).where(t.org.c.id == org["id"]).values(deleted_at=clock.now()))
    _not_found(owner.get(f"{P}/oz-team"))


def test_a_member_of_one_of_its_projects_reads_the_organisations_picture(
    owner: flow.Human, stranger: flow.Human, migrated: Engine
) -> None:
    org = make_org(owner)
    owner.post("/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team"})
    factory.membership(migrated, _project_id(migrated, "shop"), "coder", human_id=stranger.id)
    body = stranger.get(f"{P}/oz-team").json()
    assert "members" not in body
    assert body["projects"] == [{"full_name": "oz-team/shop", "name": "Shop", "shared": True}]
    assert _reads(migrated, stranger, org["id"])  # a member of one of its projects (§6.10)


def test_a_project_page_the_owner_turns_on_and_off_is_what_the_view_lists(
    owner: flow.Human, stranger: flow.Human
) -> None:
    flow.project(owner, "open-one")
    assert owner.patch("/projects/maintainer/open-one", {"public_page": "on"}).status_code == 200
    body = stranger.get(f"{P}/maintainer").json()
    assert body["projects"] == [
        {"full_name": "maintainer/open-one", "name": "Open-One", "shared": False}
    ]
    assert owner.patch("/projects/maintainer/open-one", {"public_page": "off"}).status_code == 200
    assert stranger.get(f"{P}/maintainer").json()["projects"] == []  # handle and name stay
