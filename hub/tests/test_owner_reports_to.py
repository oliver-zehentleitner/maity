"""docs/api.md §2.3: a human may always set the `reports_to` of an agent they own to null or to
a member they own, whatever their trust and role and whether or not they are a member of the
project (tsk-fw3x5c13vq9g)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, func, select, update

from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_outsider_runners import CREDENTIAL, SESSION, _stamp_human_callers

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _row(engine: Engine, principal: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal),
                t.membership.c.active.is_(True),
            )
        ).one()


def _boss_of(engine: Engine, principal: str) -> str | None:
    boss = _row(engine, principal).reports_to
    if boss is None:
        return None
    with engine.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.id == boss)).one()
    return str(row.agent_id or row.human_id)


def move(who: Any, member_id: str, **body: Any) -> Any:
    return who.patch(f"{PROJECT}/members/{member_id}", body)


def fields(answer: Any) -> dict[str, str]:
    assert answer.status_code == 400, answer.text
    found: dict[str, str] = answer.json()["error"]["details"]["fields"]
    return found


def _agents(engine: Engine, human: str, count: int = 2) -> list[str]:
    return [factory.agent(engine, _project(engine), human).agent_id for _ in range(count)]


def _events(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event).where(t.event.c.kind == "member_updated").order_by(t.event.c.seq)
            )
        )


def test_an_owner_outside_the_project_moves_its_agent_to_nobody_or_to_another_of_theirs(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent, other = _agents(migrated, friend.id)
    migrated_events = len(_events(migrated))
    moved = move(friend, lent, reports_to=other)
    assert moved.status_code == 204, moved.text  # nothing of the project to show (§1.3)
    assert _boss_of(migrated, lent) == other
    assert len(_events(migrated)) == migrated_events + 1  # member_updated, as an admin's
    assert move(friend, lent, reports_to=None).status_code == 204
    assert _boss_of(migrated, lent) is None


def test_the_line_consent_for_the_old_edge_ends_with_the_move(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent, other = _agents(migrated, friend.id)
    boss = flow.agent(make_client, owner, role="manager", reports_to=owner.id)
    lent_id, boss_id = _row(migrated, lent).id, _row(migrated, boss.id).id
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == lent_id)
            .values(reports_to=boss_id, line_consent=True)
        )
    assert move(friend, lent, reports_to=other).status_code == 204
    assert _row(migrated, lent).line_consent is False


def test_an_owner_who_is_a_member_without_admin_may_name_themselves(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    factory.membership(migrated, _project(migrated), "member", human_id=friend.id)
    [lent] = _agents(migrated, friend.id, 1)
    moved = move(friend, lent, reports_to=friend.id)
    assert moved.status_code == 200, moved.text
    assert moved.json()["reports_to"] == friend.id
    assert _boss_of(migrated, lent) == friend.id


def test_the_owner_outside_the_project_may_not_name_themselves(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    [lent] = _agents(migrated, friend.id, 1)
    assert fields(move(friend, lent, reports_to=friend.id)) == {"reports_to": "not_a_member"}


def test_a_guest_is_never_the_target(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    factory.membership(migrated, _project(migrated), "guest", human_id=friend.id)
    [lent] = _agents(migrated, friend.id, 1)
    assert fields(move(friend, lent, reports_to=friend.id)) == {"reports_to": "guest"}


def test_a_cycle_is_refused(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent, other = _agents(migrated, friend.id)
    assert move(friend, other, reports_to=lent).status_code == 204
    assert fields(move(friend, lent, reports_to=other)) == {"reports_to": "cycle"}
    assert _boss_of(migrated, lent) is None


def test_another_owners_member_is_a_cross_owner_edge_that_asks_the_boss_side(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 and §6.2 "Own consent": the owner's action is their consent, the boss's side is
    asked; nothing changes until its go. Where this lives: `tests/test_cross_owner.py`."""
    friend = flow.human(make_client, migrated, "friend")
    [lent] = _agents(migrated, friend.id, 1)
    theirs = flow.agent(make_client, owner)
    asked = move(friend, lent, reports_to=theirs.id)
    assert asked.status_code == 202, asked.text
    assert _boss_of(migrated, lent) is None
    assert asked.json()["to"] == f"human:{owner.id}"
    assert move(friend, lent, reports_to="agt-nobody").status_code == 400  # not a member


def test_the_cross_owner_ask_from_outside_is_one_actor_on_all_its_events(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§8.1: an owner from outside who asks another owner's member as their agent's boss, then
    asks again, writes the new `request_created` and the superseded request's end with one
    actor, `Caller.nonmember_actor`, the call's session and credential in both
    (tsk-jc3f15y1j8gy, review A3175)."""
    friend = flow.human(make_client, migrated, "friend")
    [lent] = _agents(migrated, friend.id, 1)
    theirs, other = flow.agent(make_client, owner), flow.agent(make_client, owner)
    _stamp_human_callers(monkeypatch)
    with migrated.connect() as conn:
        before = conn.execute(select(func.coalesce(func.max(t.event.c.seq), 0))).scalar_one()
    assert move(friend, lent, reports_to=theirs.id).status_code == 202
    assert move(friend, lent, reports_to=other.id).status_code == 202
    e = t.event.c
    with migrated.connect() as conn:
        written = conn.execute(
            select(
                e.kind, e.actor_membership, e.actor_session_id, e.actor_credential_id, e.actor_via
            )
            .where(e.actor_human_id == friend.id, e.seq > before)
            .order_by(e.seq)
        ).all()
    kinds = [r[0] for r in written]
    assert kinds.count("request_created") == 2, kinds
    assert len(set(kinds)) > 1, kinds  # the superseded request's end too
    assert {tuple(r[1:]) for r in written} == {(None, SESSION, CREDENTIAL, "cookie")}, written


def test_it_opens_nothing_else_of_the_membership(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent, other = _agents(migrated, friend.id)
    for body in ({"reports_to": other, "role": "manager"}, {"role": "reviewer"}, {"areas": ["x/"]}):
        refused = move(friend, lent, **body)
        assert refused.status_code in (403, 404), body
    assert _boss_of(migrated, lent) is None and _row(migrated, lent).role == "coder"


def test_only_the_agents_own_owner_and_only_a_human(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    stranger = flow.human(make_client, migrated, "stranger")
    lent, other = _agents(migrated, friend.id)
    assert move(stranger, lent, reports_to=other).status_code in (403, 404)
    agent = flow.agent(make_client, owner)
    assert move(agent, lent, reports_to=other).status_code in (403, 404)
    assert _boss_of(migrated, lent) is None


def test_a_replayed_key_answers_as_the_first_call_did(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent, other = _agents(migrated, friend.id)
    key = {"Idempotency-Key": "owner-reports-to-0001", "X-CSRF-Token": friend.csrf}
    path = f"/api/v1{PROJECT}/members/{lent}"
    first = friend.client.patch(path, json={"reports_to": other}, headers=key)
    again = friend.client.patch(path, json={"reports_to": other}, headers=key)
    assert (first.status_code, again.status_code) == (204, 204)
    assert again.headers["Idempotent-Replayed"] == "true"


def test_a_chain_that_would_pass_eight_is_too_deep_by_this_path_as_by_the_admins(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    chain = _agents(migrated, friend.id, 9)
    ids = [_row(migrated, a).id for a in chain]
    with migrated.begin() as conn:
        for below, above in zip(ids[1:8], ids[:7], strict=True):
            conn.execute(
                update(t.membership).where(t.membership.c.id == below).values(reports_to=above)
            )
    # chain[0] … chain[7] is a chain of eight; the ninth would sit at nine (§2.3 "Depth").
    assert fields(move(friend, chain[8], reports_to=chain[7])) == {"reports_to": "too_deep"}
    assert _boss_of(migrated, chain[8]) is None
    assert move(friend, chain[8], reports_to=chain[6]).status_code == 204
    assert _boss_of(migrated, chain[8]) == chain[6]
