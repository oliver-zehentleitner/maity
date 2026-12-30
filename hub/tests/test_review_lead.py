"""docs/api.md §6.1 `review_lead`, §6.2 (tsk-640bgvqgd5qy, the seat): the policy names an
agent whose role counts as reviewer, unset by default; a preset keeps it; a removal, a
demotion or a new role base resets it; an isolated holder reads as unset."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import seats
from maity_hub import tables as t
from maity_hub.db import downgrade, migrate
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
REVISION = "20261211100759_review_lead"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def _set(who: Any, lead: str | None) -> Any:
    return who.patch(PROJECT, {"policy": {"review_lead": lead}, "reason": "test"})


def _lead(owner: flow.Human) -> Any:
    return owner.get(PROJECT).json()["policy"]["review_lead"]


def _project(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()


def _resets(engine: Engine, reason: str) -> list[Any]:
    with engine.connect() as conn:
        found = conn.execute(
            select(t.event).where(t.event.c.kind == "policy_changed").order_by(t.event.c.seq)
        ).all()
    return [e.payload["new"]["review_lead"] for e in found if e.payload.get("reason") == reason]


def test_the_seat_is_unset_by_default_and_set_and_cleared_with_a_reason(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _lead(owner) is None
    answer = _set(owner, reviewer.id)
    assert answer.status_code == 200, answer.text
    assert answer.json()["policy"]["review_lead"] == reviewer.id
    assert _lead(owner) == reviewer.id
    with migrated.connect() as conn:
        changed = conn.execute(
            select(t.event).where(t.event.c.kind == "policy_changed").order_by(t.event.c.seq)
        ).all()[-1]
    assert changed.payload["old"]["review_lead"] is None
    assert changed.payload["new"]["review_lead"] == reviewer.id
    # A reason is needed, as for every policy field but the badge (§6.1).
    bare = owner.patch(PROJECT, {"policy": {"review_lead": None}})
    assert bare.status_code == 400, bare.text
    assert bare.json()["error"]["details"]["fields"] == {"reason": "required"}
    cleared = _set(owner, None)
    assert cleared.status_code == 200, cleared.text
    assert _lead(owner) is None


@pytest.mark.parametrize("who", ["human", "guest", "coder", "unknown", "removed", "admin"])
def test_only_an_active_reviewing_agent_that_is_no_guest_holds_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, who: str
) -> None:
    named: str
    if who == "human":
        named = owner.id
    elif who == "guest":
        named = flow.agent(make_client, owner, trust="guest", role="reviewer").id
    elif who == "coder":
        named = flow.agent(make_client, owner).id
    elif who == "admin":  # an admin agent of another role reviews by trust, not by role
        named = flow.agent(make_client, owner, role="admin").id
    elif who == "removed":
        gone = flow.agent(make_client, owner, role="reviewer")
        assert owner.delete(f"{PROJECT}/members/{gone.id}").status_code == 200
        named = gone.id
    else:
        named = "agt-nobody"
    refused = _set(owner, named)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {
        "policy.review_lead": "not_a_reviewer_agent"
    }
    assert _lead(owner) is None


def test_the_roles_that_count_as_reviewer_may_hold_it() -> None:
    def row(**values: Any) -> Any:
        base = {"active": True, "agent_id": "agt-x", "trust": "member", "role_base": "reviewer"}
        return SimpleNamespace(**{**base, **values})

    assert seats.may_lead_review(row()) is True
    assert seats.may_lead_review(row(role_base="purple-team"))  # counts as reviewer (§2.3)
    assert seats.may_lead_review(row(trust="admin"))
    assert seats.may_lead_review(row(trust="owner"))
    assert not seats.may_lead_review(row(role_base="tester"))
    assert not seats.may_lead_review(row(role_base="red-team"))
    # A named allowlist of trusts, failing closed: `outside`, `guest` and any trust added
    # later stay out (restricted.SEATED_TRUSTS).
    assert seats.may_lead_review(row(trust="outside")) is False
    assert seats.may_lead_review(row(trust="guest")) is False
    assert seats.may_lead_review(row(trust="someday")) is False
    assert seats.may_lead_review(row(agent_id=None)) is False
    assert seats.may_lead_review(row(active=False)) is False
    # A removed row's `active` is NULL: a real False, never a None.
    assert seats.may_lead_review(row(active=None)) is False
    assert seats.may_lead_review(None) is False


@pytest.mark.parametrize("trust", ["outside", "guest"])
def test_an_outside_or_guest_reviewing_agent_is_refused_and_reads_as_unset(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, trust: str
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    held = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, held.id).status_code == 200
    with migrated.begin() as conn:  # trust `outside` comes only from a join (§2.3)
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id.in_([reviewer.id, held.id]))
            .values(trust=trust)
        )
    project = _project(migrated)
    assert project.review_lead == held.id  # stored while it qualified
    with migrated.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.agent_id == reviewer.id)).one()
        assert seats.may_lead_review(row) is False
        assert seats.review_lead_of(conn, project) is None  # the read takes it as unset
    refused = _set(owner, reviewer.id)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {
        "policy.review_lead": "not_a_reviewer_agent"
    }


def test_a_removed_row_may_not_lead_and_answers_a_bool(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    gone = flow.agent(make_client, owner, role="reviewer")
    assert owner.delete(f"{PROJECT}/members/{gone.id}").status_code == 200
    with migrated.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.agent_id == gone.id)).one()
    assert seats.may_lead_review(row) is False


def test_who_may_set_it_is_who_may_set_the_coordinator_substitute(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    project_id = _project(migrated).id
    member = flow.human(make_client, migrated, handle="second")
    factory.membership(migrated, project_id, role="member", human_id=member.id)
    admin = flow.human(make_client, migrated, handle="third")
    factory.membership(migrated, project_id, role="admin", human_id=admin.id)
    for refused in (member, reviewer):
        answer = _set(refused, reviewer.id)
        assert answer.status_code == 403, answer.text
        stand_in = refused.patch(
            PROJECT, {"policy": {"coordinator_substitute": None}, "reason": "test"}
        )
        assert stand_in.status_code == 403, stand_in.text
    assert _lead(owner) is None
    allowed = _set(admin, reviewer.id)
    assert allowed.status_code == 200, allowed.text
    assert _lead(owner) == reviewer.id


def test_a_preset_change_keeps_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, reviewer.id).status_code == 200
    kept = owner.patch(PROJECT, {"policy": {"preset": "solo"}, "reason": "test"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["policy"]["review_lead"] == reviewer.id


def test_a_removal_resets_it_with_the_other_seats(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, reviewer.id).status_code == 200
    assert owner.delete(f"{PROJECT}/members/{reviewer.id}").status_code == 200
    assert _lead(owner) is None
    assert _resets(migrated, "member_removed") == [None]


@pytest.mark.parametrize(
    ("change", "loses"),
    [
        ({"trust": "guest"}, True),
        ({"role": "coder"}, True),
        ({"role": "tester"}, True),
        ({"trust": "admin"}, False),  # still a reviewing agent
    ],
)
def test_a_trust_or_role_change_it_may_not_hold_resets_it(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    change: dict[str, str],
    loses: bool,
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, reviewer.id).status_code == 200
    changed = owner.patch(f"{PROJECT}/members/{reviewer.id}", change)
    assert changed.status_code == 200, changed.text
    assert _lead(owner) == (None if loses else reviewer.id)
    assert _resets(migrated, "member_demoted") == ([None] if loses else [])


def test_a_project_role_moved_off_the_reviewer_base_resets_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    legal = {"name": "legal", "base": "reviewer", "description": "Checks licences"}
    assert flow.put_roles(owner, PROJECT, [legal]).status_code == 200
    lawyer = flow.agent(make_client, owner)
    assigned = owner.patch(f"{PROJECT}/members/{lawyer.id}", {"trust": "member", "role": "legal"})
    assert assigned.status_code == 200, assigned.text
    assert _set(owner, lawyer.id).status_code == 200  # a project role on reviewer counts
    assert flow.put_roles(owner, PROJECT, [{**legal, "base": "writer"}]).status_code == 200
    assert _lead(owner) is None
    assert _resets(migrated, "member_demoted") == [None]


def test_an_isolated_holder_keeps_the_seat_and_reads_as_unset(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, reviewer.id).status_code == 200
    with migrated.connect() as conn:
        assert seats.review_lead_of(conn, _project(migrated)) == reviewer.id
    isolated = owner.post(f"{PROJECT}/members/{reviewer.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    assert _lead(owner) == reviewer.id  # the policy shows the seat as set (§6.2)
    with migrated.connect() as conn:
        assert seats.review_lead_of(conn, _project(migrated)) is None
    lifted = owner.delete(f"{PROJECT}/members/{reviewer.id}/isolate")
    assert lifted.status_code == 200, lifted.text
    with migrated.connect() as conn:
        assert seats.review_lead_of(conn, _project(migrated)) == reviewer.id


def test_a_holder_changed_behind_the_resets_back_reads_as_unset(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    assert _set(owner, reviewer.id).status_code == 200
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == reviewer.id)
            .values(role="coder", role_base="coder")
        )
    with migrated.connect() as conn:
        assert seats.review_lead_of(conn, _project(migrated)) is None
    with migrated.connect() as conn:
        unset = SimpleNamespace(id=_project(migrated).id, review_lead=None)
        assert seats.review_lead_of(conn, unset) is None


def _before(engine: Engine) -> str:
    from alembic.script import ScriptDirectory

    from maity_hub.db import alembic_config

    down = ScriptDirectory.from_config(alembic_config(engine)).get_revision(REVISION).down_revision
    assert isinstance(down, str)
    return down


def test_the_migration_adds_the_column_unset_and_goes_back_and_forth(engine: Engine) -> None:
    before = _before(engine)
    migrate(engine, before)
    project = factory.project(engine, "older")
    migrate(engine, REVISION)
    with engine.connect() as conn:
        stored = conn.execute(
            select(t.project.c.review_lead).where(t.project.c.id == project)
        ).scalar_one()
    assert stored is None  # a project that predates the field reads as unset
    downgrade(engine, before)
    migrate(engine)
    with engine.connect() as conn:
        assert (
            conn.execute(
                select(t.project.c.review_lead).where(t.project.c.id == project)
            ).scalar_one()
            is None
        )
