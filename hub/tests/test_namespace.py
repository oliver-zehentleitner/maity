"""docs/api.md §6.25: projects in their owner's namespace, `/projects/{owner}/{slug}/…`, the
answers for the paths from before it, and the words a slug or a handle may not be."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, namespace
from maity_hub import paths as hub_paths
from maity_hub import tables as t
from maity_hub.ids import new_id
from maity_hub.registration_accounts import check_names
from tests import factory, flow
from tests.conftest import ClientFactory


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


def test_a_project_lives_in_its_creators_namespace(owner: flow.Human) -> None:
    body = flow.project(owner, "maity")
    assert body["full_name"] == "maintainer/maity"
    assert body["owner"] == {"id": owner.id, "handle": "maintainer"}
    assert body["id"].startswith("prj-") and "legacy_slug" not in body
    assert owner.get("/projects/maintainer/maity").json()["id"] == body["id"]
    listed = owner.get("/projects").json()["items"]
    assert [p["full_name"] for p in listed] == ["maintainer/maity"]


def test_two_owners_each_have_their_own_slug(
    make_client: ClientFactory, migrated: Engine, owner: flow.Human
) -> None:
    anna = flow.human(make_client, migrated, "anna")
    mine = flow.project(owner, "shop")
    hers = flow.project(anna, "shop")
    assert mine["id"] != hers["id"]
    assert anna.get("/projects/anna/shop").json()["id"] == hers["id"]
    # Nobody else's namespace is reachable through a project of the same slug.
    assert anna.get("/projects/maintainer/shop").status_code == 404
    assert owner.get("/projects/anna/shop").status_code == 404


def test_a_slug_is_taken_once_per_owner(owner: flow.Human) -> None:
    flow.project(owner, "maity")
    again = owner.post("/projects", {"slug": "maity", "name": "Again"})
    assert again.status_code == 400
    assert again.json()["error"]["details"]["fields"] == {"slug": "taken"}


def test_an_alias_keeps_its_slug_taken_and_resolves(owner: flow.Human, migrated: Engine) -> None:
    project = flow.project(owner, "maity")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.project_alias).values(
                project_id=project["id"],
                **namespace.owner_values(owner.id),
                slug="old",
                created_at=clock.now(),
            )
        )
    assert owner.get("/projects/maintainer/old").json()["full_name"] == "maintainer/maity"
    taken = owner.post("/projects", {"slug": "old", "name": "Old"})
    assert taken.json()["error"]["details"]["fields"] == {"slug": "taken"}


@pytest.mark.parametrize("name", ["maintainer/maity", "maintainer/old"])
def test_a_full_name_with_a_trailing_newline_names_no_project(
    owner: flow.Human, migrated: Engine, name: str
) -> None:
    """The whole text is `<owner>/<slug>` (§6.25): `$` let `match` pass a trailing newline,
    so `namespace.resolve` found the project for "maintainer/maity\\n". The current name and
    an alias alike; `FULL_NAME` refuses it under `match` as well as `fullmatch`."""
    project = flow.project(owner, "maity")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.project_alias).values(
                project_id=project["id"],
                **namespace.owner_values(owner.id),
                slug="old",
                created_at=clock.now(),
            )
        )
    with migrated.connect() as conn:
        found = namespace.resolve(conn, name)
        assert found is not None and found.id == project["id"]
        assert namespace.resolve(conn, f"{name}\n") is None
    assert namespace.FULL_NAME.match(f"{name}\n") is None
    assert namespace.FULL_NAME.fullmatch(f"{name}\n") is None


def test_the_one_owner_join_names_projects_and_aliases_of_either_owner(migrated: Engine) -> None:
    """`name_of` and `aliases_of` are the batch readers with one id, over one owner join: a
    human's and an organisation's project by the owner's current handle, aliases oldest first,
    each under the owner it was taken in."""
    anna = factory.human(migrated, "anna")
    acme = new_id("org")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.org).values(
                id=acme, handle="acme", display_name="Acme", created_at=clock.now()
            )
        )
    mine = factory.project(migrated, "shop", owner_id=anna)
    theirs = factory.project(migrated, "shop", owner_id=acme)
    with migrated.begin() as conn:
        for slug, was in (("first", anna), ("second", acme)):
            conn.execute(
                insert(t.project_alias).values(
                    project_id=theirs,
                    **namespace.owner_values(was),
                    slug=slug,
                    created_at=clock.now(),
                )
            )
    with migrated.connect() as conn:
        assert namespace.full_names(conn, [mine, theirs]) == {
            mine: "anna/shop",
            theirs: "acme/shop",
        }
        assert [namespace.name_of(conn, p) for p in (mine, theirs)] == ["anna/shop", "acme/shop"]
        row = conn.execute(select(t.project).where(t.project.c.id == theirs)).one()
        assert namespace.owner_of(conn, row) == {"id": acme, "handle": "acme"}
        assert namespace.full_name(conn, row) == "acme/shop"
        assert namespace.aliases_of(conn, theirs) == ["anna/first", "acme/second"]
        assert namespace.aliases_of(conn, mine) == []
        assert namespace.aliases_by(conn, [mine, theirs]) == {
            mine: [],
            theirs: ["anna/first", "acme/second"],
        }


@pytest.mark.parametrize(
    "slug",
    [
        "tasks", "members", "team", "forge", "logo", "keep-the-why", "transfer", "me", "repository",
        "briefings",  # §6.28's project route
        "pulls",  # §11.7's project route
    ],  # fmt: skip
)
def test_a_slug_is_never_a_route_word(owner: flow.Human, slug: str) -> None:
    refused = owner.post("/projects", {"slug": slug, "name": "X"})
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"slug": "reserved"}


def test_the_floor_holds_every_route_word_of_the_running_hub(owner: flow.Human) -> None:
    """`reserved_holders` checks the floor at `migrate`, before any app runs: a word a
    route brings must be in it, or an existing slug that holds it would pass unseen."""
    from maity_hub import paths

    app: Any = owner.client.app  # the hub's FastAPI app behind the test client
    words = namespace.route_words(app.openapi().get("paths", {}))
    assert words, "the schema lists the project routes"
    assert words <= namespace.ROUTE_WORDS | paths.PROJECT_VIEWS, sorted(
        words - namespace.ROUTE_WORDS - paths.PROJECT_VIEWS
    )


def test_the_route_words_come_from_the_routes() -> None:
    paths = [
        "/api/v1/projects/{owner}/{slug}/tasks/{task_id}",
        "/api/v1/projects/{owner}/{slug}",
        "/api/v1/projects/{owner}/{slug}/{kind}",
        "/api/v1/me/preferences/projects/{owner}/{slug}",
    ]
    assert namespace.route_words(paths) == frozenset({"tasks"})


@pytest.mark.parametrize("slug", ["maity", "never-was"])
def test_an_old_path_is_not_found_and_says_nothing_about_the_project(
    owner: flow.Human, slug: str
) -> None:
    """The one-segment form from before the namespace is gone, not answered with an
    upgrade hint (§16.11, alpha): `not_found`, whether the slug ever existed or not."""
    flow.project(owner, "maity")
    for agent in ("maity-cli/0.1.0a1", "curl/8"):
        for path in (f"/api/v1/projects/{slug}", f"/api/v1/projects/{slug}/tasks"):
            old = owner.client.get(path, headers={"User-Agent": agent})
            assert old.status_code == 404, (agent, path)
            assert old.json()["error"]["code"] == "not_found"


def test_an_agent_reaches_its_own_project_only(
    make_client: ClientFactory, migrated: Engine, owner: flow.Human
) -> None:
    flow.project(owner, "maity")
    flow.project(owner, "other")
    agent = flow.agent(make_client, owner, "maity")
    assert agent.get("/projects/maintainer/maity").status_code == 200
    assert agent.get("/projects/maintainer/other").status_code == 404


def test_the_resume_names_the_project_by_its_full_name(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    flow.project(owner, "maity")
    agent = flow.agent(make_client, owner, "maity")
    packet = agent.resume().json()
    assert packet["project"]["full_name"] == "maintainer/maity"
    assert "GET /projects/maintainer/maity/tasks" in packet["operations"]


@pytest.mark.parametrize("handle", sorted(hub_paths.RESERVED_FIRST))
def test_a_reserved_first_segment_is_no_handle(migrated: Engine, handle: str) -> None:
    with migrated.connect() as conn:
        assert check_names(conn, handle, "Someone").get("handle") in ("reserved", "invalid")


@pytest.mark.parametrize("word", ["outsiders", "claim-requests"])
def test_a_project_renamed_away_from_a_reserved_word_passes_migrate_and_its_alias_still_resolves(
    owner: flow.Human,
    migrated: Engine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    word: str,
) -> None:
    """A project that held a word a later release reserved (§16.11) renames away from it; the
    rename keeps the old slug as an alias (§6.25, "Aliases"). An alias that holds a word that is
    a third segment only stops no migrate and still leads to its project: nothing answers
    `/projects/maintainer/<word>` or `/maintainer/<word>` in its place, and no project can take
    the word. (A word that owns the second segment, `agents`, is the next test.)"""
    from maity_hub import cli

    assert word in namespace.ROUTE_WORDS | hub_paths.PROJECT_VIEWS
    assert word not in hub_paths.SECOND_SEGMENT_WORDS
    project_id = factory.project(migrated, word)  # inserted as before the word was reserved
    factory.membership(migrated, project_id, "owner", human_id=owner.id)
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == [f"slug {word!r}"]
    renamed = owner.patch(f"/projects/maintainer/{word}", {"slug": "renamed"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["aliases"] == [f"maintainer/{word}"]

    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == []
    monkeypatch.setenv("MAITY_DATABASE_URL", database_url)
    assert cli.main(["migrate"]) == 0

    old = owner.get(f"/projects/maintainer/{word}")
    assert old.status_code == 200, old.text
    assert (old.json()["id"], old.json()["full_name"]) == (project_id, "maintainer/renamed")
    for route in ("outsiders", "claim-requests"):  # the word as the alias and as the route
        via_alias = owner.get(f"/projects/maintainer/{word}/{route}")
        current = owner.get(f"/projects/maintainer/renamed/{route}")
        assert via_alias.status_code == current.status_code == 200, via_alias.text
        assert via_alias.json() == current.json()

    page = owner.client.get(f"/maintainer/{word}", follow_redirects=False)
    assert page.status_code == 200 and "location" not in page.headers
    assert "<title>dashboard</title>" in page.text  # the shell, which leads on to the current name
    assert owner.client.get("/maintainer/renamed", follow_redirects=False).status_code == 200

    created = owner.post("/projects", {"slug": word, "name": "Again"})
    assert created.status_code == 400
    assert created.json()["error"]["details"]["fields"] == {"slug": "reserved"}
    back = owner.patch("/projects/maintainer/renamed", {"slug": word})
    assert back.status_code == 400
    assert back.json()["error"]["details"]["fields"] == {"slug": "reserved"}


def test_an_alias_that_holds_agents_still_stops_migrate_and_is_named_with_its_remedy(
    owner: flow.Human,
    migrated: Engine,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`agents` owns the second segment (§16.11, "When the list grows"): `/maintainer/agents`
    names nothing and `/maintainer/agents/<handle>` is an agent's page, so the old dashboard
    address of a project once named `agents` can never reach it. Its alias from a real rename
    is therefore a holder: `reserved_holders` names it and `maity-hub migrate` refuses, naming
    it and the hand delete, the one way to clear an alias."""
    from maity_hub import cli

    assert "agents" in hub_paths.SECOND_SEGMENT_WORDS
    project_id = factory.project(migrated, "agents")  # inserted as before the word was reserved
    factory.membership(migrated, project_id, "owner", human_id=owner.id)
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == ["slug 'agents'"]
    renamed = owner.patch("/projects/maintainer/agents", {"slug": "renamed"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["aliases"] == ["maintainer/agents"]

    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == ["project alias 'agents'"]
    monkeypatch.setenv("MAITY_DATABASE_URL", database_url)
    assert cli.main(["migrate"]) != 0
    err = capsys.readouterr().err
    assert "rename it first: project alias 'agents';" in err
    assert "a project alias cannot be renamed" in err and "delete it by hand" in err

    page = owner.client.get("/maintainer/agents", follow_redirects=False)
    assert page.status_code == 404 and "location" not in page.headers  # never the project

    with migrated.begin() as conn:  # the documented hand delete clears it
        conn.execute(t.project_alias.delete().where(t.project_alias.c.slug == "agents"))
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == []
    assert cli.main(["migrate"]) == 0


def test_factory_projects_default_to_the_maintainers_namespace(migrated: Engine) -> None:
    project_id = factory.project(migrated, "widget")
    with migrated.connect() as conn:
        row = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        assert namespace.full_name(conn, row) == "maintainer/widget"


def _public_badge(owner: flow.Human) -> None:
    response = owner.patch(
        "/projects/maintainer/maity", {"policy": {"badge": "members"}, "reason": "README"}
    )
    assert response.status_code == 200, response.text


def test_the_badge_lives_under_the_full_name_and_the_one_segment_address_is_gone(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    flow.project(owner, "maity")
    _public_badge(owner)
    public = make_client()
    assert public.get("/badge/maintainer/maity.svg").status_code == 200
    # The address from before the namespace is not kept, not even as a redirect (§16.11).
    assert public.get("/badge/maity.svg", follow_redirects=False).status_code == 404
    assert public.get("/badge/never-was.svg").status_code == 404
