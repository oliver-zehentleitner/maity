"""docs/api.md §16.9, "A report link": the pages of a project and its views, a card, an agent and a
person carry in their hero, after the page's text, a report row: a "Sign in to report" link styled
as a button, titled with what it reports, to the sign-in, whose way back is the same address with
`?report`. An organisation's page carries none (§16.9)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import quote

import pytest
from sqlalchemy import Engine, select

from maity_hub import public_pages
from maity_hub import tables as t
from tests.conftest import ClientFactory
from tests.test_public_project_views import BASE, TASKS, World


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, settings: Any) -> World:
    public_pages.configure(replace(settings, public_pages=True))
    return World(make_client, migrated)


def row(path: str, what: str = "project") -> str:
    """The same link in a page of the dashboard's design (§16.9): where the dashboard has its report
    row, in its words, with the form's empty slot after it."""
    back = quote(f"{path}?report", safe="")
    href = f"/login?next={back}&amp;lang=en"
    return (
        f'<p class="report-row"><a class="button small report-open" href="{href}" rel="nofollow"'
        f' title="Report this {what} to the instance&#x27;s admins">Sign in to report</a></p>'
        '<div class="report-slot"></div>'
    )


def page(world: World, path: str) -> str:
    got = world.anyone.get(path)
    assert got.status_code == 200, got.text
    assert "<title>dashboard</title>" not in got.text, f"{path} is not served"
    return str(got.text)


def test_the_project_page_and_each_public_view_carry_the_report_row_in_the_hero(
    world: World,
) -> None:
    for path in (BASE, f"{BASE}/board", f"{BASE}/team", f"{BASE}/organisation", f"{BASE}/why"):
        text = page(world, path)
        assert row(path) in text, path
        assert text.index("</h1>") < text.index(row(path)), path
    assert row(BASE).startswith(
        '<p class="report-row"><a class="button small report-open"'
        ' href="/login?next=%2Fmaintainer%2Fmaity%3Freport&amp;lang=en" rel="nofollow"'
    )


def test_a_card_page_carries_the_link_to_its_own_address(world: World) -> None:
    made = world.owner.post(TASKS, {"title": "Fix the pager"})
    assert made.status_code == 201, made.text
    path = f"{BASE}/tasks/{made.json()['id']}"
    assert row(path, "card") in page(world, path)


def test_a_person_and_an_agent_carry_it(world: World) -> None:
    # In the dashboard's design since PR 4 of tsk-zhyqdtt5v59c: the report row in the hero, after
    # the name, in the words for a person and an agent.
    text = page(world, "/maintainer")
    assert row("/maintainer", "person") in text
    assert text.index("</h1>") < text.index(row("/maintainer", "person"))
    with world.migrated.connect() as conn:
        handle = conn.execute(select(t.agent_profile.c.handle)).scalar_one()
    path = f"/maintainer/agents/{handle}"
    assert row(path, "agent") in page(world, path)


def test_an_organisation_page_carries_none_while_its_owner_page_does(world: World) -> None:
    """An organisation is no report target yet (§16.9, "A report link"; §16.8): its served page
    has no report row, no link to the sign-in that comes back with `?report`, in any form."""
    made = world.owner.post("/orgs", {"handle": "acme-inc", "display_name": "Acme Inc"})
    assert made.status_code == 201, made.text
    assert world.owner.patch("/orgs/acme-inc", {"public_page": "on"}).status_code == 200
    data = world.anyone.get("/api/v1/public/pages/acme-inc")
    assert data.status_code == 200, data.text
    assert data.json()["kind"] == "organisation_page"
    text = page(world, "/acme-inc")
    assert '<p class="eyebrow">acme-inc</p><h1>Acme Inc</h1>' in text  # the organisation's page
    assert row("/acme-inc", "organisation") not in text
    for marker in ("report-row", "report-open", "report-slot", "Sign in to report", "%3Freport"):
        assert marker not in text, marker
    # The same reader on the same hub finds it on the page of the person who owns the
    # organisation (pinned with its place in test_a_person_and_an_agent_carry_it).
    assert row("/maintainer", "person") in page(world, "/maintainer")


def test_the_link_is_no_part_of_the_page_description(world: World) -> None:
    """A search snippet shows the page, not its controls (§16.9; review of #1682)."""
    for path in (BASE, f"{BASE}/board", "/maintainer"):
        text = page(world, path)
        start = text.index('<meta name="description" content="') + len(
            '<meta name="description" content="'
        )
        description = text[start : text.index('"', start)]
        assert "sign in to report" not in description.lower(), (path, description)
        assert description, path
