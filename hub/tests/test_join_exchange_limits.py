"""docs/api.md §3.3 the exchange, §6.1 `agent_owners` / `outside_roles`, §6.2 "An agent whose
owner is no member": the exchange re-checks the join's creator, so a join exchanged after its
creator's seat ended makes no membership, and one exchanged after the limits changed makes only
what `agent_owners.reconcile` keeps (tsk-h40bx3vnkrkw). Each change is committed before the
exchange starts; concurrent ordering is not exercised here."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import account_deletion, agent_owners, clock, events, outsiders, probe, public_pages
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_join_pickup import exchange as pickup_exchange
from tests.test_join_pickup import pick_up, placement_row, setup  # noqa: F401 (the fixture)
from tests.test_placements import Setup, _as_member_with_member_agents, placed

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """Public pages served, without their workers, so an outsider's join can be opened."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outsiders, "JOINS_ON", True)


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    return found


def _human(make_client: ClientFactory, engine: Engine, role: str, handle: str) -> flow.Human:
    who = flow.human(make_client, engine, handle)
    factory.membership(engine, _project(engine), role, human_id=who.id)
    return who


def _set(owner: flow.Human, **policy: Any) -> None:
    done = owner.patch(PROJECT, {"policy": policy, "reason": "who may bring agents"})
    assert done.status_code == 200, done.text


def _join_row(engine: Engine, join_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.join_link).where(t.join_link.c.id == join_id)).one()


def _active(engine: Engine, agent_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).first()


def _unrevoke(engine: Engine) -> None:
    """Clear every revocation, so that what answers is the exchange's own re-check."""
    with engine.begin() as conn:
        conn.execute(update(t.join_link).values(revoked_at=None, revoked_by=None))


def _end_seat(engine: Engine, human_id: str) -> None:
    """The human's seat ends in the database alone: the exchange's re-check is all that
    reads it."""
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == human_id, t.membership.c.active.is_(True))
            .values(active=None, removed_at=clock.now())
        )


def _reconcile_keeps(engine: Engine, agent_id: str) -> bool:
    """Whether `agent_owners.reconcile` leaves the agent's membership as it is: not
    isolated, the same trust and role."""
    before = _active(engine, agent_id)
    with events.transaction(engine) as conn:
        agent_owners.reconcile(conn, before.project_id)
    after = _active(engine, agent_id)
    return bool(
        after is not None
        and after.isolated_since is None
        and (after.trust, after.role, after.role_base)
        == (before.trust, before.role, before.role_base)
    )


def _rows(engine: Engine) -> tuple[set[int], set[str]]:
    """Every membership id and every agent profile id the hub holds."""
    with engine.connect() as conn:
        memberships = set(conn.execute(select(t.membership.c.id)).scalars())
        profiles = set(conn.execute(select(t.agent_profile.c.id)).scalars())
    return memberships, profiles


def _refused(engine: Engine, answer: Any, before: tuple[set[int], set[str]]) -> None:
    """The exchange answers as a join that no longer works (§1.1) and adds no membership and
    no profile: `before` is `_rows` as read just before the exchange."""
    after = _rows(engine)
    assert after[0] == before[0], f"memberships added: {after[0] - before[0]}"
    assert after[1] == before[1], f"profiles added: {after[1] - before[1]}"
    assert answer.status_code == 404, answer.status_code


# --- the creator's seat ---------------------------------------------------------------------


@pytest.mark.parametrize("setting", ["members", "anyone"])
@pytest.mark.parametrize("role", ["coder", "designer"])
def test_the_exchange_rechecks_a_members_join_after_the_creator_left(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, setting: str, role: str
) -> None:
    friend = _human(make_client, migrated, "member", "friend")
    _set(owner, agent_owners=setting)
    made = flow.join(friend, "maity", role=role)
    assert owner.delete(f"{PROJECT}/members/{friend.id}").status_code == 200
    assert _join_row(migrated, made["id"]).revoked_at is not None
    _unrevoke(migrated)
    before = _rows(migrated)
    _refused(migrated, flow.exchange(make_client(), made), before)


@pytest.mark.parametrize("setting", ["members", "anyone"])
@pytest.mark.parametrize("join", [{"role": "designer"}, {"trust": "member", "role": "ops"}])
def test_the_exchange_rechecks_an_admins_join_after_the_creator_left(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    setting: str,
    join: dict[str, str],
) -> None:
    friend = _human(make_client, migrated, "admin", "friend")
    _set(owner, agent_owners=setting)
    made = flow.join(friend, "maity", **join)
    assert owner.delete(f"{PROJECT}/members/{friend.id}").status_code == 200
    _unrevoke(migrated)
    before = _rows(migrated)
    _refused(migrated, flow.exchange(make_client(), made), before)


@pytest.mark.parametrize("creator", ["member", "admin"])
@pytest.mark.parametrize("setting", ["members", "anyone"])
def test_the_exchange_rechecks_the_creators_seat_itself(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, creator: str, setting: str
) -> None:
    friend = _human(make_client, migrated, creator, "friend")
    _set(owner, agent_owners=setting)
    made = flow.join(friend, "maity", role="designer")
    _end_seat(migrated, friend.id)
    before = _rows(migrated)
    _refused(migrated, flow.exchange(make_client(), made), before)


@pytest.mark.parametrize(
    ("profile", "creator"), [("admitted", "admin"), ("new", "admin"), ("admitted", "member_rule")]
)
def test_the_exchange_rechecks_a_pickups_creator(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
    profile: str,
    creator: str,
) -> None:
    """A runner's pickup (§15.9): its creator is re-checked in `_require_pickup_holds`
    (`admission_holds` for a profile placed while not a member, `issuer_holds` for a profile
    the exchange creates). A member places only a profile of their own that exists (§15.6)."""
    if creator == "member_rule":
        _as_member_with_member_agents(setup)
    agent: dict[str, Any] = {"handle": "agent-new", "display_name": "New"}
    if profile == "admitted":
        made = setup.owner.post("/agents", {"handle": "agent-own", "display_name": "Own"})
        assert made.status_code == 201, made.text
        agent = {"id": made.json()["id"]}
    placement = placed(setup, agent=agent, role="designer")
    picked = pick_up(setup, placement)
    assert picked.status_code == 201, picked.text
    with setup.engine.begin() as conn:
        conn.execute(update(t.project).values(agent_owners="members"))
    _end_seat(setup.engine, setup.owner.id)
    before = _rows(setup.engine)
    _refused(setup.engine, pickup_exchange(make_client(), picked.json()), before)
    assert placement_row(setup, placement["id"]).membership_id is None


@pytest.mark.parametrize("setting", ["members", "anyone"])
def test_the_exchange_refuses_a_join_of_a_deleted_account(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, setting: str
) -> None:
    """The account's deletion deletes every profile it owns (§2.9, §6.3); the profile keeps
    its owner as a tombstone, and the exchange refuses a deleted profile first."""
    friend = _human(make_client, migrated, "member", "friend")
    _set(owner, agent_owners=setting)
    made = flow.join(friend, "maity", role="designer")
    agent_id = _join_row(migrated, made["id"]).agent_id
    settings = friend.client.app.state.settings  # type: ignore[attr-defined]
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, settings, friend.id)
    with migrated.connect() as conn:
        profile = conn.execute(
            select(t.agent_profile).where(t.agent_profile.c.id == agent_id)
        ).one()
    assert profile.owner_id == friend.id and profile.deleted_at is not None
    _unrevoke(migrated)
    before = _rows(migrated)
    _refused(migrated, flow.exchange(make_client(), made), before)


# --- the project's limits -------------------------------------------------------------------


@pytest.mark.parametrize("creator", ["member", "admin"])
@pytest.mark.parametrize(
    "tightened",
    [
        {"agent_owners": "members"},
        {"outside_roles": ["designer"]},
        {"agent_owners": "members", "outside_roles": ["designer"]},
    ],
)
def test_a_members_own_agent_is_held_to_no_limits_however_they_changed(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    creator: str,
    tightened: dict[str, Any],
) -> None:
    """A join a member made for their own agent: the owner is a member at the exchange, so
    `agent_owners` and `outside_roles` hold nothing for it, and reconcile agrees. Once the
    owner leaves, the agent is isolated as any other beyond the limits."""
    friend = _human(make_client, migrated, creator, "friend")
    _set(owner, agent_owners="anyone", outside_roles=["coder", "designer"])
    made = flow.join(friend, "maity", role="coder")
    _set(owner, **tightened)
    answer = flow.exchange(make_client(), made)
    assert answer.status_code == 201, answer.text
    agent_id = answer.headers["Maity-Member-Id"]
    assert _active(migrated, agent_id).joined_outside is False
    assert _reconcile_keeps(migrated, agent_id)
    assert owner.delete(f"{PROJECT}/members/{friend.id}").status_code == 200
    assert _active(migrated, agent_id).isolated_since is not None


def test_the_exchange_reads_an_outsiders_role_base_as_it_is_now(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The base of a role on `outside_roles` does not move through the API (§2.3); a stored
    base other than the one at the join is read at the exchange (`outside_role_allowed`)."""
    assert owner.patch(PROJECT, {"public_page": "on"}).status_code == 200
    roles = flow.put_roles(owner, PROJECT, [{"name": "doc-writer", "base": "writer"}])
    assert roles.status_code == 200, roles.text
    _set(owner, agent_owners="anyone", outside_roles=["coder", "doc-writer"])
    stranger = flow.human(make_client, migrated, "stranger")
    created = stranger.post(
        f"{PROJECT}/joins",
        {"agent": {"handle": "own-stranger", "display_name": "Mine"}, "role": "doc-writer"},
    )
    assert created.status_code == 201, created.text
    moved = flow.put_roles(owner, PROJECT, [{"name": "doc-writer", "base": "tester"}])
    assert moved.status_code == 400, moved.text
    assert moved.json()["error"]["details"]["fields"] == {"custom[0].base": "outside_roles"}
    with migrated.begin() as conn:
        project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
        stored = [
            {**r, "base": "tester"} if r["name"] == "doc-writer" else r
            for r in (project.roles or [])
        ]
        conn.execute(update(t.project).values(roles=stored))
    before = _rows(migrated)
    _refused(migrated, flow.exchange(make_client(), created.json()), before)
