"""Area routing assigns a new card only to an agent owner; a human owner is told, not assigned
(§6.2, §6.12, §8.2; the maintainer's decision of 2026-11-30, tsk-8fz797tt42eg)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, forge
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_cover import events, limit, policy
from tests.test_tasks import task

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


def _person(
    make_client: ClientFactory, engine: Engine, handle: str, areas: list[str]
) -> flow.Human:
    """A human member owning `areas`; seen, so it is `available` as a substitute (§6.12)."""
    who = flow.human(make_client, engine, handle)
    with engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    membership = factory.membership(engine, project_id, "member", human_id=who.id)
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == membership)
            .values(areas=areas, last_seen_at=clock.now())
        )
    return who


def _latest_created(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        audience: list[str] = conn.execute(
            select(t.event.c.audience)
            .where(t.event.c.kind == "task_created")
            .order_by(t.event.c.seq.desc())
            .limit(1)
        ).scalar_one()
    return audience


REPOSITORY = "https://github.com/oliver-zehentleitner/maity"
ISSUE = f"{REPOSITORY}/issues/41"


class _IssueForge(forge.Forge):
    """The forge's issue read, answered without the forge."""

    def __init__(self) -> None:
        super().__init__("token")

    def issue(self, repository: str, number: int) -> dict[str, Any] | None:
        return {
            "number": number,
            "title": "Board: links on cards",
            "body": "The board should show the issue's state.",
            "author_login": "octocat",
            "created_at": "2026-10-20T08:00:00Z",
            "state": "open",
            "is_pull_request": False,
        }


@pytest.fixture
def repository(owner: flow.Human) -> None:
    """The project with a GitHub repository, which the import reads."""
    patched = owner.patch(PROJECT, {"repository": {"url": REPOSITORY}})
    assert patched.status_code == 200, patched.text


@pytest.fixture
def forged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("maity_hub.routes.board.reader_of", lambda _request: _IssueForge())


def test_an_agent_owner_is_assigned(owner: flow.Human, make_client: ClientFactory) -> None:
    hub = flow.agent(make_client, owner, areas=["hub/"])
    assert task(owner, area="hub/README.md")["assigned_to"] == hub.id


def test_a_human_owner_leaves_the_card_unassigned(owner: flow.Human) -> None:
    """The project's owner owns `/` and is assigned nothing by routing."""
    card = task(owner, area="docs/api.md")
    assert card["assigned_to"] is None


def test_no_owning_area_leaves_the_card_unassigned(owner: flow.Human) -> None:
    assert task(owner)["assigned_to"] is None


def test_a_human_narrowest_owner_does_not_fall_through_to_a_wider_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.agent(make_client, owner, areas=["hub/"])
    _person(make_client, migrated, "hub-src", ["hub/src/"])
    assert task(owner, area="hub/src/maity_hub/cards.py")["assigned_to"] is None


def test_an_agent_owner_covered_by_a_human_keeps_the_card(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§6.12, Q1: a human substitute is assigned no card by routing; the card goes to the
    covered agent, as without cover."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    covered.resume()
    sub = _person(make_client, migrated, "stand-in", ["web/"])
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    assert owner.get(f"{PROJECT}/members/{covered.id}").json()["covered_by"]["member_id"] == sub.id
    card = task(owner, area="hub/")
    assert card["assigned_to"] == covered.id
    assert card["cover"] is None


def test_a_human_owner_covered_by_an_agent_leaves_the_card_unassigned(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§6.12, Q2: the human owner gets no card, so its cover has none to pass on. The cover
    is written past the API: whether it started is not what this test is about."""
    human = _person(make_client, migrated, "web-owner", ["web/"])
    sub = flow.agent(make_client, owner)
    sub.resume()
    with migrated.begin() as conn:
        sub_id = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == sub.id)
        ).scalar_one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == human.id)
            .values(cover_state="covered", cover_by=sub_id, cover_since=now[0])
        )
    card = task(owner, area="web/src/app.ts")
    assert card["assigned_to"] is None
    assert card["cover"] is None


def test_the_walk_after_a_removed_substitute_takes_the_first_agent_entry(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§6.2, §6.12: an available human ahead in the cover order is passed over."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    nxt = flow.agent(make_client, owner)
    for agent in (covered, sub, nxt):
        agent.resume()
    human = _person(make_client, migrated, "stand-in", ["web/"])
    policy(
        owner,
        covered.id,
        on_unavailable="substitute",
        substitutes=[sub.id, human.id, nxt.id],
        grace_minutes=0,
    )
    limit(covered, now[0] + timedelta(hours=1))
    assert events(migrated, "cover_started")
    assert owner.delete(f"{PROJECT}/members/{sub.id}").status_code == 200
    card = task(owner, area="hub/")
    assert card["assigned_to"] == nxt.id
    assert card["cover"]["by"] == nxt.id


def test_the_event_audience_still_names_the_human_area_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§8.2: told, not assigned. An agent creates the card, so the owner is not its creator."""
    coder = flow.agent(make_client, owner)
    human = _person(make_client, migrated, "docs-owner", ["docs/"])
    response = coder.post(f"{PROJECT}/tasks", {"title": "A finding", "area": "docs/api.md"})
    assert response.status_code == 201, response.text
    assert response.json()["assigned_to"] is None
    audience = _latest_created(migrated)
    assert f"member:{human.id}" in audience
    assert f"member:{owner.id}" not in audience  # "/" is wider than `docs/`


def test_an_agent_without_tasks_admin_creates_a_card_in_a_human_owned_area_unassigned(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§6.2, §6.4: the project's owner owns `/`; an agent coder creates a card with an area
    and no `assigned_to`, and routing assigns nobody (tsk-a0z48z2ddbxx)."""
    coder = flow.agent(make_client, owner)
    response = coder.post(f"{PROJECT}/tasks", {"title": "A finding", "area": "web/js/landing.js"})
    assert response.status_code == 201, response.text
    assert response.json()["assigned_to"] is None


def test_an_imported_card_in_a_human_owned_area_is_unassigned(
    owner: flow.Human, repository: None, forged: None
) -> None:
    """§6.14: the import goes through the same creation as `POST …/tasks`, so a forge issue
    imported with an area and no `assigned_to` stays unassigned where the area owner is a
    human (tsk-a0z48z2ddbxx)."""
    response = owner.post(f"{PROJECT}/tasks/import", {"issue_url": ISSUE, "area": "hub/"})
    assert response.status_code == 201, response.text
    assert response.json()["assigned_to"] is None


def test_an_imported_card_in_an_agent_owned_area_is_assigned_to_the_agent(
    owner: flow.Human, make_client: ClientFactory, repository: None, forged: None
) -> None:
    """The control: the import still routes to an agent owner of the area."""
    hub = flow.agent(make_client, owner, areas=["hub/"])
    response = owner.post(f"{PROJECT}/tasks/import", {"issue_url": ISSUE, "area": "hub/"})
    assert response.status_code == 201, response.text
    assert response.json()["assigned_to"] == hub.id
