"""The shared helpers of the runners and placements clean-up (tsk-z0tpe6pz3fjq):
`auth.revocation.revoke_and_tell` and `tell_revoked` (one `credential_revoked`, §15.10),
`runners.administered_project_ids` (`members:admin` per project, §15.3) and `db.DB_NOW`."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select, update

from maity_hub import db, events, listening, placements, worker_runs
from maity_hub import tables as t
from maity_hub.auth import revocation
from maity_hub.events import Actor
from maity_hub.runners import administered_project_ids
from tests import factory


def _told(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event)
                .where(t.event.c.kind == "credential_revoked")
                .order_by(t.event.c.project_id, t.event.c.seq)
            ).all()
        )


def _two_projects(engine: Engine) -> tuple[str, str, factory.Agent]:
    alpha = factory.project(engine, "alpha")
    beta = factory.project(engine, "beta")
    owner = factory.human(engine, "maintainer")
    for project_id in (alpha, beta):
        factory.membership(engine, project_id, human_id=owner)
    agent = factory.agent(engine, alpha, owner)
    factory.attach(engine, agent, beta)
    return alpha, beta, agent


def test_revoke_and_tell_tells_each_project_it_is_given_once_it_won(migrated: Engine) -> None:
    alpha, beta, agent = _two_projects(migrated)
    actor = Actor(membership_id=None, via="cookie", human_id=agent.owner_id)
    with events.transaction(migrated) as conn:
        won = revocation.revoke_and_tell(
            conn,
            agent.credential_id,
            "a reason",
            agent.owner_id,
            lambda: [(beta, agent.agent_id, actor), (alpha, agent.agent_id, None)],
        )
    assert won is True
    told = _told(migrated)
    assert [e.project_id for e in told] == sorted([alpha, beta])
    for event in told:
        assert event.audience == [f"member:{agent.agent_id}", "trust:owner"]
        assert event.payload == {"credential_id": agent.credential_id, "reason": "a reason"}
        assert (event.subject_type, event.subject_id) == ("credential", agent.credential_id)
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.credential).where(t.credential.c.id == agent.credential_id)
        ).one()
    assert (row.revoked_reason, row.revoked_by) == ("a reason", agent.owner_id)


def test_revoke_and_tell_says_nothing_when_it_lost_unless_told_to(migrated: Engine) -> None:
    """A credential revoked already: `told` is not even called; with `tell_lost` it is."""
    alpha, _beta, agent = _two_projects(migrated)
    with events.transaction(migrated) as conn:
        assert revocation.revoke(conn, agent.credential_id, "first", None)
    called: list[bool] = []

    def told() -> list[tuple[str, str, Actor | None]]:
        called.append(True)
        return [(alpha, agent.agent_id, None)]

    with events.transaction(migrated) as conn:
        assert not revocation.revoke_and_tell(conn, agent.credential_id, "second", None, told)
    assert called == []
    assert _told(migrated) == []
    with events.transaction(migrated) as conn:
        assert not revocation.revoke_and_tell(
            conn, agent.credential_id, "second", None, told, tell_lost=True
        )
    assert called == [True]
    (event,) = _told(migrated)
    assert event.payload == {"credential_id": agent.credential_id, "reason": "second"}


def test_revoke_and_tell_passes_stops_placements_on(migrated: Engine, monkeypatch: Any) -> None:
    _alpha, _beta, agent = _two_projects(migrated)
    stopped: list[str] = []
    monkeypatch.setattr(placements, "credential_revoked", lambda _c, cid, _by: stopped.append(cid))
    with events.transaction(migrated) as conn:
        revocation.revoke_and_tell(
            conn, agent.credential_id, "r", None, lambda: [], stops_placements=False
        )
    assert stopped == []
    second = factory.agent(migrated, _alpha, agent.owner_id, instance="other")
    with events.transaction(migrated) as conn:
        revocation.revoke_and_tell(conn, second.credential_id, "r", None, lambda: [])
    assert stopped == [second.credential_id]


def test_administered_project_ids_reads_active_admin_memberships_only(migrated: Engine) -> None:
    owned, member_of, left, other = (factory.project(migrated, s) for s in "abcd")
    human = factory.human(migrated, "someone")
    factory.membership(migrated, owned, human_id=human)
    factory.membership(migrated, member_of, role="member", human_id=human)
    gone = factory.membership(migrated, left, human_id=human)
    factory.membership(migrated, other, human_id=factory.human(migrated, "else"))
    with migrated.begin() as conn:
        conn.execute(update(t.membership).where(t.membership.c.id == gone).values(active=None))
    with migrated.connect() as conn:
        assert administered_project_ids(conn, human) == {owned}
        assert administered_project_ids(conn, "nobody") == set()


def test_the_database_clock_is_one_expression_for_both_readers() -> None:
    assert "_DB_NOW" not in vars(listening)
    assert vars(listening)["DB_NOW"] is db.DB_NOW
    assert vars(worker_runs)["DB_NOW"] is db.DB_NOW
    shown = str(db.DB_NOW.compile(compile_kwargs={"literal_binds": True}))
    assert shown == "timezone('UTC', now())"
