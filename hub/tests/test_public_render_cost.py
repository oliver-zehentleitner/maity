"""A public project's page, rendered again by `public_snapshot.Worker` every
`public_pages_snapshot_minutes`, and a person's page with their agents cost the same statements
for 3 members, agents and ticker items as for 12: the holds, the owners' standing, the
agents' harnesses, the ticker's cards and who is online are read for all of them at once, not
per item (tsk-8bckx5n50193). The pages they render are the bytes the per-item reads rendered:
the digests below were taken from the per-item form (main at 046a4d3b) on the same world.
A change of what the pages show changes them on purpose; a change of how they are read must
not."""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, ids, public_pages, public_people, public_projects, swarm
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import factory
from tests.statements import count_statements

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

# sha256 of the project's page (body, inputs, data) and of the owner's person page, for the
# world of `_world` grown to 3 and then to 12, as the per-item reads rendered them.
PROJECT_PAGE = "6a212a3e7a9d6362349111df64ad506e79c03846175b89ef0af11f8e387abc25"
PERSON_PAGE = "adfbb9ae98ded781c9bb26f92a03b260f0dfbb2320210a0c33e692676357d1dc"
TICKER = 8


_counter = itertools.count(1)


def _new_id(entity: str) -> str:
    """The next id of the test, in order: `factory`'s ids while a test of this module runs."""
    return f"{ids.PREFIXES[entity]}-{next(_counter):0{ids.RANDOM_LENGTH}d}"


@pytest.fixture(autouse=True)
def _fixed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fixed clock and ids made in order, so that the page's bytes can be pinned."""
    global _counter
    _counter = itertools.count(1)
    monkeypatch.setattr(factory, "new_id", _new_id)
    swarm.CACHE.clear()
    clock.set_source(lambda: NOW)
    yield
    clock.reset()
    swarm.CACHE.clear()


@pytest.fixture
def hub(settings: Settings) -> Settings:
    public = replace(settings, public_pages=True)
    public_pages.configure(public)
    return public


def _hold(engine: Engine, target_type: str, target_id: str, reporter: str) -> None:
    report_id = f"rpt-{target_id[-12:]}"
    with engine.begin() as conn:
        conn.execute(
            insert(t.abuse_report).values(
                id=report_id, reporter=reporter, account_id=reporter, target_type=target_type,
                target_id=target_id, reason="spam", status="resolved", action="hide",
                created_at=clock.now(),
            )
        )  # fmt: skip
        conn.execute(
            insert(t.moderation_hold).values(
                report_id=report_id,
                target_type=target_type,
                target_id=target_id,
                action="hide",
                at=clock.now(),
            )
        )


def _ticker(engine: Engine, project_id: str, payload: dict[str, Any], minutes: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(t.event).values(
                project_id=project_id,
                kind="ticker",
                at=clock.now() - timedelta(minutes=minutes),
                audience=["all"],
                payload={"text": "", "url": None, **payload},
                redacted=False,
            )
        )


def _session(engine: Engine, membership_id: int, harness: str, minutes: int) -> None:
    """A later session of the agent in another of its projects, with another harness."""
    session_id = _new_id("session")
    with engine.begin() as conn:
        credential = conn.execute(select(t.credential.c.id).limit(1)).scalar_one()
        conn.execute(
            insert(t.agent_session).values(
                id=session_id,
                credential_id=credential,
                harness=harness,
                model="later-model",
                started_at=clock.now() + timedelta(minutes=minutes),
                last_seen_at=clock.now(),
                live=None,  # ended: True or null
            )
        )
        conn.execute(
            insert(t.agent_session_project).values(
                session_id=session_id, membership_id=membership_id, acknowledged_seq=0
            )
        )


class _World:
    """A public project with a public repository; `grow(n)` adds n of each: a human member
    (every third under a hold on their profile, the others online), an agent of an owner of
    its own (every third owner held, every third agent held; every other agent with a later
    session in a second public project, every third with one in a held project), and a merge
    of two cards (every third card held, every fifth of a held project) and a decision."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.maintainer = factory.human(engine, "maintainer")
        self.project = factory.project(
            engine,
            "maity",
            public_page="on",
            repository_url="https://github.com/o/r",
            repository_public=True,
        )
        self.side = factory.project(engine, "side", public_page="on")
        self.held = factory.project(engine, "held", public_page="on")
        _hold(engine, "project", self.held, self.maintainer)
        self.creator = factory.membership(engine, self.project, "owner", human_id=self.maintainer)
        self.owner = factory.human(engine, "owner")  # the person page's: an agent of each kind
        self.made = 0

    def grow(self, n: int) -> None:
        engine = self.engine
        for _ in range(n):
            self.made += 1
            k = self.made
            human = factory.human(engine, f"person{k:02d}")
            member = factory.membership(engine, self.project, "member", human_id=human)
            if k % 3 == 0:
                _hold(engine, "profile", human, self.maintainer)
            else:
                with engine.begin() as conn:
                    conn.execute(
                        update(t.membership)
                        .where(t.membership.c.id == member)
                        .values(last_seen_at=clock.now())
                    )
            owner = self.owner if k % 4 == 0 else factory.human(engine, f"owner{k:02d}")
            agent = factory.agent(engine, self.project, owner, "coder", picture=False)
            if k % 3 == 1 and owner != self.owner:
                _hold(engine, "profile", owner, self.maintainer)
            if k % 3 == 2:
                _hold(engine, "profile", agent.agent_id, self.maintainer)
            if k % 2 == 0:
                side = factory.membership(engine, self.side, "reviewer", agent_id=agent.agent_id)
                _session(engine, side, f"Side {k}", k)
            if k % 3 == 0:
                held = factory.membership(engine, self.held, "coder", agent_id=agent.agent_id)
                _session(engine, held, f"Held {k}", 100 + k)
            cards = []
            for j in (1, 2):
                where = self.held if (2 * k + j) % 5 == 0 else self.project
                card = factory.card(engine, where, self.creator, title=f"Card {k}.{j}")
                if (2 * k + j) % 3 == 0:
                    _hold(engine, "card", card, self.maintainer)
                cards.append(card)
            merge = {
                "type": "merge",
                "text": f"#{k} merged",
                "url": f"https://github.com/o/r/pull/{k}",
                "merge": {"public": True, "pr": k, "title": f"PR {k}", "author": "dev"},
                "tasks": cards,
                "areas": ["hub"],
            }
            _ticker(engine, self.project, merge, 2 * k)
            decision = {
                "type": "decision",
                "text": f"Decided: {cards[0]}",
                "request": {"id": f"req-{k}", "class": "decision", "task_id": cards[0]},
                "tasks": [cards[0]],
            }
            _ticker(engine, self.project, decision, 2 * k + 1)


def _digest(page: public_pages.Page) -> str:
    whole = json.dumps(
        [page.path, page.body, page.inputs, page.view, page.data, page.indexed],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(whole.encode()).hexdigest()


def _flat(engine: Engine, read: Any, grow: Any) -> tuple[int, int, Any]:
    """The statements of `read` after `grow(3)` and after `grow(9)` more, and its last answer."""
    grow(3)
    read()  # a first read of its own: the swarm's window is cached for an hour
    answers: list[Any] = []
    few = count_statements(engine, lambda: answers.append(read()), async_engines=False)
    grow(9)
    many = count_statements(engine, lambda: answers.append(read()), async_engines=False)
    return few, many, answers[-1]


def test_a_project_page_s_render_costs_the_same_for_3_members_and_for_12(
    migrated: Engine, hub: Settings
) -> None:
    world = _World(migrated)

    def read() -> public_pages.Page:
        with migrated.connect() as conn:
            (page,) = public_projects.render_project(conn, hub, world.project)
        return page

    few, many, page = _flat(migrated, read, world.grow)
    data = page.data
    # What the world shows, so that the count is of a page that names and leaves out each kind.
    assert len(data["people"]) == 1 + 8 and data["members"] == 1 + 12 + 12
    assert [a["harness"] for a in data["agents"]] == [
        "Claude Code", "Side 4", "Side 6", "Claude Code", "Side 12"
    ]  # fmt: skip
    assert len(data["ticker"]) == TICKER, data["ticker"]
    assert data["online"]["humans"] == 8
    assert _digest(page) == PROJECT_PAGE, _digest(page)
    # On SQLite at 046a4d3b: 59 statements for 3 of each, 136 for 12; batched, 41 for both.
    assert (few, many) == (few, few), f"{few} statements for 3 of each, {many} for 12"


def test_a_person_page_with_agents_costs_the_same_for_3_agents_and_for_12(
    migrated: Engine, hub: Settings
) -> None:
    """nte-k1v350v9mj61: the person page asked `public_agents.served` and the latest session
    per agent; it shares the agent helpers of the project page."""
    world = _World(migrated)
    owner = world.owner
    private = factory.project(migrated, "private")
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == owner).values(public_agents="all"))

    def grow(n: int) -> None:
        world.grow(4 * n)  # every fourth agent is the owner's
        for _ in range(n):  # and one in a project without a page: listed, without a page
            factory.agent(migrated, private, owner, "coder", picture=False)

    def read() -> public_pages.Page:
        with migrated.connect() as conn:
            (page,) = public_people.render_person(conn, hub, owner)
        return page

    few, many, page = _flat(migrated, read, grow)
    agents = page.data["agents"]
    # The owner's 12 of the world's 48 agents, 4 of them held, and 12 in a private project.
    assert len(agents) == 8 + 12
    assert sum(1 for a in agents if a["page"] is None) == 12
    assert _digest(page) == PERSON_PAGE, _digest(page)
    # The owner's 3 and 12 agents in the public project, and 3 and 12 in the private one. On
    # SQLite at 046a4d3b: 37 statements for the first, 118 for the second; batched, 15 for both.
    assert (few, many) == (few, few), f"{few} statements for 3 agents, {many} for 12"
