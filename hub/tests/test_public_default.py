"""docs/api.md §6.1, §16.9: a new project is public by default for its namespace owner, and a
repository the hub does not see public keeps or turns the page off (tsk-es3adbcyvy4v)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import forge, public_pages
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_orgs import make_org, team
from tests.test_probe import REPO, FakeGitHub, github, settings  # noqa: F401  (fixtures)

PROJECT = "/projects/maintainer/maity"
OTHER = {"url": "https://github.com/acme/other", "default_branch": "main"}
PUBLIC = {"full_name": "acme/maity", "private": False}


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


def create(who: flow.Human, slug: str = "maity", **body: Any) -> Any:
    return who.post("/projects", {"slug": slug, "name": slug.title(), **body})


def stored(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project.c.public_page, t.project.c.repository_public)).one()


# --- creating -----------------------------------------------------------------------------------


def test_a_project_is_public_by_default_for_its_namespace_owner(
    owner: flow.Human, migrated: Engine
) -> None:
    made = create(owner)
    assert made.status_code == 201, made.text
    assert made.json()["public_page"] == "on"
    assert tuple(stored(migrated)) == ("on", None)  # no repository: nothing to look at


def test_off_is_taken_from_anyone(owner: flow.Human) -> None:
    made = create(owner, public_page="off")
    assert made.status_code == 201 and made.json()["public_page"] == "off"
    on = create(owner, "second", public_page="on")
    assert on.status_code == 201 and on.json()["public_page"] == "on"
    assert create(owner, "third", public_page="maybe").status_code == 400


def test_in_an_organisation_the_page_is_an_owners_to_give(
    make_client: ClientFactory, migrated: Engine, owner: flow.Human
) -> None:
    _, people = team(make_client, migrated, owner)
    admin, member = people["admin"], people["member"]
    by_owner = create(owner, "by-owner", owner="oz-team")
    assert by_owner.status_code == 201 and by_owner.json()["public_page"] == "on"
    by_admin = create(admin, "by-admin", owner="oz-team")  # an admin is no owner
    assert by_admin.status_code == 201 and by_admin.json()["public_page"] == "off"
    ignored = create(admin, "asks-on", owner="oz-team", public_page="on")
    assert ignored.status_code == 201 and ignored.json()["public_page"] == "off"  # ignored (§6.1)
    asked_off = create(admin, "asks-off", owner="oz-team", public_page="off")
    assert asked_off.status_code == 201 and asked_off.json()["public_page"] == "off"
    owner.patch("/orgs/oz-team", {"members_create_projects": True})
    by_member = create(member, "by-member", owner="oz-team")
    assert by_member.status_code == 201 and by_member.json()["public_page"] == "off"


def test_a_repository_the_hub_sees_public_keeps_the_page_on(
    owner: flow.Human, migrated: Engine, github: FakeGitHub  # noqa: F811
) -> None:
    github.answers["/repos/acme/maity"] = PUBLIC
    made = create(owner, repository=REPO)
    assert made.status_code == 201, made.text
    assert made.json()["public_page"] == "on"
    assert tuple(stored(migrated)) == ("on", True)  # the first look is kept for the page


@pytest.mark.parametrize(
    "answer",
    [
        {"full_name": "acme/maity", "private": True},
        {"full_name": "acme/maity"},  # says nothing: counts as private
        forge.ForgeUnavailableError("down"),
        forge.NotCoveredError("no_grant"),
    ],
)
def test_a_private_or_unreadable_repository_creates_the_project_off(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,  # noqa: F811
    answer: Any,
) -> None:
    github.answers["/repos/acme/maity"] = answer
    made = create(owner, repository=REPO)
    assert made.status_code == 201, made.text
    assert made.json()["public_page"] == "off"  # the 201 carries the value set
    assert tuple(stored(migrated)) == ("off", None)
    still = create(owner, "asked", repository=REPO, public_page="on")  # whatever was sent
    assert still.json()["public_page"] == "off"


def test_a_page_asked_off_needs_no_look_at_the_forge(
    owner: flow.Human, github: FakeGitHub  # noqa: F811
) -> None:
    made = create(owner, repository=REPO, public_page="off")
    assert made.status_code == 201 and made.json()["public_page"] == "off"
    assert github.calls == []


# --- the repository later -----------------------------------------------------------------------


def _agent_of_a_stranger(engine: Engine) -> str:
    with engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    return factory.agent(engine, project_id, factory.human(engine, "stranger")).agent_id


def _isolated(engine: Engine, agent_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership.c.isolated_since, t.membership.c.isolated_by).where(
                t.membership.c.agent_id == agent_id
            )
        ).one()


def test_a_repository_the_hub_finds_private_turns_the_page_off_and_isolates_outsiders(
    owner: flow.Human, migrated: Engine, github: FakeGitHub  # noqa: F811
) -> None:
    assert create(owner).json()["public_page"] == "on"
    lent = _agent_of_a_stranger(migrated)
    assert _isolated(migrated, lent).isolated_since is None  # `anyone` while the page is on
    github.answers["/repos/acme/other"] = {"private": True}
    moved = owner.patch(PROJECT, {"repository": OTHER})
    assert moved.status_code == 200, moved.text
    assert moved.json()["public_page"] == "off"
    with migrated.connect() as conn:
        fields = [
            e.payload["fields"]
            for e in conn.execute(select(t.event).where(t.event.c.kind == "project_updated"))
        ]
    assert {"public_page": "off"} in fields  # project_updated, as for any change of the page
    again = _isolated(migrated, lent)
    assert again.isolated_since is not None and again.isolated_by == "hub"
    # the namespace owner turns it on again if they want
    assert owner.patch(PROJECT, {"public_page": "on"}).json()["public_page"] == "on"


def test_a_public_repository_leaves_the_page_as_it_is(
    owner: flow.Human, github: FakeGitHub  # noqa: F811
) -> None:
    assert create(owner).json()["public_page"] == "on"
    github.answers["/repos/acme/other"] = {"private": False}
    assert owner.patch(PROJECT, {"repository": OTHER}).json()["public_page"] == "on"


def test_a_page_that_is_off_stays_off_whatever_the_repository_is(
    owner: flow.Human, github: FakeGitHub  # noqa: F811
) -> None:
    assert create(owner, public_page="off").json()["public_page"] == "off"
    github.answers["/repos/acme/other"] = {"private": False}
    assert owner.patch(PROJECT, {"repository": OTHER}).json()["public_page"] == "off"


def test_the_same_call_that_turns_the_page_on_cannot_keep_a_private_repository_public(
    owner: flow.Human, github: FakeGitHub  # noqa: F811
) -> None:
    create(owner, public_page="off")
    github.answers["/repos/acme/other"] = {"private": True}
    both = owner.patch(PROJECT, {"public_page": "on", "repository": OTHER})
    assert both.status_code == 200 and both.json()["public_page"] == "off"


# --- every way the page stops being served -------------------------------------------------------


def test_archiving_isolates_the_agents_of_outsiders_and_restoring_lifts_nothing(
    owner: flow.Human, migrated: Engine
) -> None:
    assert create(owner).json()["public_page"] == "on"
    lent = _agent_of_a_stranger(migrated)
    assert _isolated(migrated, lent).isolated_since is None
    archived = owner.patch(PROJECT, {"state": "archived", "reason": "done here"})
    assert archived.status_code == 200, archived.text
    assert _isolated(migrated, lent).isolated_by == "hub"
    restored = owner.patch(PROJECT, {"state": "build", "reason": "back"})
    assert restored.status_code == 200, restored.text
    assert _isolated(migrated, lent).isolated_since is not None  # an admin lifts each one


# --- the stored page of a project created with its page on (tsk-hew5r530ygxr) --------------------


RENDERS = ["on_change", "interval"]  # MAITY_PUBLIC_PAGES_RENDER (§16.9)


def _pages(make_client: ClientFactory, render: str = "on_change") -> ClientFactory:
    """Clients of a hub that serves public pages. Each client's start configures the process-wide
    settings `public_pages.touch` reads and renders every page again, so these tests make every
    client with the switch on and the visitor's before the project exists: a page they find was
    stored by the call under test, not by a later start."""
    return lambda **kw: make_client(public_pages=True, public_pages_render=render, **kw)


def _stored_page(engine: Engine, path: str) -> Any:
    with engine.connect() as conn:
        return public_pages.get(conn, path)


def _shown(visitor: Any, path: str) -> str | None:
    """The page a logged-out visitor gets at `path`, None when it is the app shell."""
    got = visitor.get(path)
    assert got.status_code == 200, got.text
    return None if "<title>dashboard</title>" in got.text else str(got.text)


@pytest.mark.parametrize("render", RENDERS)
@pytest.mark.parametrize("asked", [{}, {"public_page": "on"}], ids=["default", "asked-on"])
def test_a_project_created_with_its_page_on_has_a_stored_page_served_logged_out(
    make_client: ClientFactory, migrated: Engine, asked: dict[str, str], render: str
) -> None:
    """Under `interval` the creator's `member_joined` renders nothing, so there the page is the
    creation's own `public_pages.touch`."""
    client = _pages(make_client, render)
    creator, visitor = flow.human(client, migrated), client()
    made = create(creator, **asked)
    assert made.status_code == 201 and made.json()["public_page"] == "on", made.text
    row = _stored_page(migrated, "/maintainer/maity")
    assert row is not None and (row.kind, row.target_id) == ("project", made.json()["id"])
    text = _shown(visitor, "/maintainer/maity")
    assert text is not None and "<h1>Maity</h1>" in text and "maintainer/maity" in text
    data = visitor.get("/api/v1/public/pages/maintainer/maity")
    assert data.status_code == 200 and data.json()["data"]["full_name"] == "maintainer/maity"


@pytest.mark.parametrize("render", RENDERS)
def test_a_project_created_on_with_a_repository_the_hub_sees_public_has_its_page_and_link(
    make_client: ClientFactory, migrated: Engine, github: FakeGitHub, render: str  # noqa: F811
) -> None:
    github.answers["/repos/acme/maity"] = PUBLIC
    client = _pages(make_client, render)
    creator, visitor = flow.human(client, migrated), client()
    made = create(creator, repository=REPO)
    assert made.status_code == 201 and made.json()["public_page"] == "on", made.text
    assert _stored_page(migrated, "/maintainer/maity") is not None
    text = _shown(visitor, "/maintainer/maity")
    assert text is not None and "<h1>Maity</h1>" in text and REPO["url"] in text


@pytest.mark.parametrize("render", RENDERS)
def test_an_organisation_s_project_created_by_an_owner_has_a_stored_page_served_logged_out(
    make_client: ClientFactory, migrated: Engine, render: str
) -> None:
    client = _pages(make_client, render)
    creator, visitor = flow.human(client, migrated), client()
    make_org(creator)
    made = create(creator, "shop", owner="oz-team")
    assert made.status_code == 201 and made.json()["public_page"] == "on", made.text
    assert _stored_page(migrated, "/oz-team/shop") is not None
    text = _shown(visitor, "/oz-team/shop")
    assert text is not None and "<h1>Shop</h1>" in text


@pytest.mark.parametrize("render", RENDERS)
def test_a_project_created_off_gets_its_stored_page_when_the_page_is_turned_on(
    make_client: ClientFactory, migrated: Engine, render: str
) -> None:
    """The control: the path through the `PATCH`, which calls the same `public_pages.touch`."""
    client = _pages(make_client, render)
    creator, visitor = flow.human(client, migrated), client()
    assert create(creator, public_page="off").json()["public_page"] == "off"
    assert _stored_page(migrated, "/maintainer/maity") is None
    assert _shown(visitor, "/maintainer/maity") is None
    assert creator.patch(PROJECT, {"public_page": "on"}).status_code == 200
    assert _stored_page(migrated, "/maintainer/maity") is not None
    text = _shown(visitor, "/maintainer/maity")
    assert text is not None and "<h1>Maity</h1>" in text


def test_an_on_asked_with_a_repository_the_hub_does_not_look_at_is_stored_off_until_turned_on(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """What reads as "created on, no page until switched again": the hub looks at no repository
    off GitHub, so the creation stores `off` whatever was sent (§6.1), and the 201 says so. The
    namespace owner's `PATCH` then turns the page on, with no look at the unchanged repository."""
    client = _pages(make_client)
    creator, visitor = flow.human(client, migrated), client()
    elsewhere = {"url": "https://git.example.org/acme/maity", "default_branch": "main"}
    made = create(creator, repository=elsewhere, public_page="on")
    assert made.status_code == 201 and made.json()["public_page"] == "off", made.text
    assert _stored_page(migrated, "/maintainer/maity") is None
    assert _shown(visitor, "/maintainer/maity") is None
    assert creator.patch(PROJECT, {"public_page": "on"}).json()["public_page"] == "on"
    assert _stored_page(migrated, "/maintainer/maity") is not None
    assert _shown(visitor, "/maintainer/maity") is not None


def test_a_project_created_on_while_no_pages_are_served_gets_its_page_at_the_next_start(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A hub with `MAITY_PUBLIC_PAGES` off renders nothing at a creation; the project's `on`
    is stored, and the start of a hub that serves pages renders every target (§16.9). In a
    test the same happens when the newest client was made without the switch."""
    creator = flow.human(make_client, migrated)  # this process serves no public pages
    assert create(creator).json()["public_page"] == "on"
    assert _stored_page(migrated, "/maintainer/maity") is None
    text = _shown(_pages(make_client)(), "/maintainer/maity")  # a start with the pages on
    assert text is not None and "<h1>Maity</h1>" in text
    assert _stored_page(migrated, "/maintainer/maity") is not None
