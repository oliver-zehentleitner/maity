"""Which joins are open (docs/api.md §3.1): `member_agents.open_joins`, the one clause, on its
edges through every caller that counts, lists or checks open joins (tsk-tmqxrvj8aj8q)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, outsiders, project_roles
from maity_hub import tables as t
from maity_hub.codes import digest, new_code, new_token
from maity_hub.errors import ApiError
from maity_hub.ids import new_id
from maity_hub.member_agents import agents_held
from maity_hub.routes import joins
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_outsider_join import JOINS, _join, _opt_in
from tests.test_outsider_join import make_client as make_client  # noqa: F401  (fixtures)
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401

# The smallest step the three engines store (`types.TIMESTAMP_IMPL`): the edge is exact.
MOMENT = timedelta(microseconds=1)
LATER = timedelta(minutes=15)

# What a join's row holds, as offsets from now, and whether it is open then.
STATES: dict[str, tuple[dict[str, timedelta], bool]] = {
    "expires a moment ahead": ({"expires_at": MOMENT}, True),
    "expires exactly now": ({"expires_at": timedelta(0)}, False),
    "expired a moment ago": ({"expires_at": -MOMENT}, False),
    "revoked": ({"expires_at": LATER, "revoked_at": -MOMENT}, False),
    "used": ({"expires_at": LATER, "used_at": -MOMENT}, False),
    "burned": ({"expires_at": LATER, "burned_at": -MOMENT}, False),
}
EACH = pytest.mark.parametrize("state", list(STATES))


@pytest.fixture
def now() -> datetime:
    """The hub's clock, standing still at a moment with microseconds of its own, so a
    comparison that dropped them would move the edge."""
    moment = clock.now().replace(microsecond=123456)
    clock.set_source(lambda: moment)
    return moment


def _values(state: str, now: datetime) -> dict[str, datetime]:
    return {column: now + offset for column, offset in STATES[state][0].items()}


class World:
    """A project, a human who is no member of it, and a profile of theirs."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.project_id = factory.project(engine)
        self.human_id = factory.human(engine)
        self.agent_id = new_id("agent")
        with engine.begin() as conn:
            conn.execute(
                insert(t.agent_profile).values(
                    id=self.agent_id,
                    owner_id=self.human_id,
                    handle=self.agent_id,
                    display_name="An agent",
                    created_at=clock.now(),
                )
            )

    def join(self, state: str, now: datetime, role: str = "coder") -> str:
        join_id = new_id("join")
        with self.engine.begin() as conn:
            conn.execute(
                insert(t.join_link).values(
                    id=join_id,
                    project_id=self.project_id,
                    token_hash=digest(new_token()),
                    code_hash=digest(new_code()),
                    agent_id=self.agent_id,
                    trust="member",
                    role=role,
                    areas=[],
                    capabilities=[],
                    created_by=self.human_id,
                    created_at=now - LATER,
                    failed_attempts=0,
                    member_rule=True,
                    **_values(state, now),
                )
            )
        return join_id

    def project(self, conn: Any) -> Any:
        return conn.execute(select(t.project).where(t.project.c.id == self.project_id)).one()


@pytest.fixture
def world(migrated: Engine, now: datetime) -> World:
    return World(migrated)


@EACH
def test_the_owners_agents_count_a_first_join_only_while_it_is_open(
    world: World, now: datetime, state: str
) -> None:
    """`agents_held`, what `member_agents_max` is counted against."""
    world.join(state, now)
    with world.engine.connect() as conn:
        held = agents_held(conn, world.project_id, world.human_id)
    assert held == ({world.agent_id} if STATES[state][1] else set())


@EACH
def test_an_outsiders_cap_counts_a_join_only_while_it_is_open(
    world: World, now: datetime, state: str
) -> None:
    """`_refuse_open_joins`: two open joins for one agent are as many as it may have."""
    world.join("expires a moment ahead", now)
    world.join(state, now)
    with world.engine.connect() as conn:
        project = world.project(conn)
        if not STATES[state][1]:
            joins._refuse_open_joins(conn, project, world.human_id, world.agent_id)
            return
        with pytest.raises(ApiError) as refused:
            joins._refuse_open_joins(conn, project, world.human_id, world.agent_id)
    details = refused.value.details
    assert (details["reason"], details["scope"], details["count"]) == ("open_joins_max", "agent", 2)


@EACH
def test_the_outsiders_of_a_project_list_a_join_only_while_it_is_open(
    world: World, now: datetime, state: str
) -> None:
    """`outsiders.listing`, `GET …/outsiders`: the person is there for their open join alone."""
    join_id = world.join(state, now)
    with world.engine.connect() as conn:
        listed = outsiders.listing(conn, world.project(conn))
    assert [item["open_joins"] for item in listed] == ([[join_id]] if STATES[state][1] else [])


@EACH
def test_a_project_role_is_in_use_by_a_join_only_while_it_is_open(
    world: World, now: datetime, state: str
) -> None:
    """`project_roles.uses`, the `role_in_use` of a `PUT …/roles`."""
    world.join(state, now, role="legal")
    with world.engine.connect() as conn:
        uses = project_roles.uses(conn, world.project(conn), "legal")
    assert uses == (["join"] if STATES[state][1] else [])


def _set(engine: Engine, join_id: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.join_link).where(t.join_link.c.id == join_id).values(**values))


@EACH
def test_an_outsiders_join_list_holds_a_join_as_open_only_while_it_is(
    on: None,  # noqa: F811
    owner: flow.Human,  # noqa: F811
    outsider: flow.Human,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    """An outsider's `GET …/joins`: every open join, and of the others the newest few, here
    none of them."""
    monkeypatch.setattr(joins, "OUTSIDER_JOINS_LISTED", 0)
    _opt_in(owner)
    made = _join(outsider)
    assert made.status_code == 201, made.text
    join_id = made.json()["id"]
    moment = clock.now().replace(microsecond=123456)
    clock.set_source(lambda: moment)
    _set(migrated, join_id, **_values(state, moment))
    listed = [item["id"] for item in outsider.get(JOINS).json()["items"]]
    assert listed == ([join_id] if STATES[state][1] else [])


@pytest.mark.parametrize("state", ["expires a moment ahead", "expires exactly now"])
def test_the_exchanges_attempt_slot_is_taken_only_while_the_join_is_open(
    owner: flow.Human,  # noqa: F811
    make_client: ClientFactory,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    """The slot's own check of the expiry. The read before it (`_usable`) refuses an expired
    join first; here it lets the join through, as when the join expires between the two."""
    created = flow.join(owner, "maity")
    moment = clock.now().replace(microsecond=123456)
    clock.set_source(lambda: moment)
    _set(migrated, created["id"], **_values(state, moment))
    monkeypatch.setattr(joins, "_spent", lambda row: None)
    answer = flow.exchange(make_client(), created)
    assert answer.status_code == (201 if STATES[state][1] else 404), answer.text
