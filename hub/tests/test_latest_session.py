"""A credential's latest session, read in one place (`instances.latest_sessions_select`) by the
instance view and by the not-listening digest (docs/api.md §5.3, §6.17)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import instances, not_listening_digest
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_statements


@pytest.fixture
def agent(make_client: ClientFactory, migrated: Engine) -> flow.Agent:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    assert agent.resume(harness="first", model="m-first").status_code == 200
    return agent


def _end_session(engine: Engine, agent: flow.Agent) -> Any:
    """End the agent's live session, as a revocation does, and return it."""
    with engine.begin() as conn:
        session = conn.execute(
            select(t.agent_session).where(
                t.agent_session.c.credential_id == agent.credential_id,
                t.agent_session.c.live.is_(True),
            )
        ).one()
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.id == session.id)
            .values(live=None, ended_at=session.last_seen_at)
        )
    return session


def _view(conn: Connection, agent: flow.Agent) -> dict[str, Any]:
    """The agent's one instance view (§6.17), read as the member routes read it."""
    membership_id = conn.execute(
        select(t.instance_attachment.c.membership_id).where(
            t.instance_attachment.c.credential_id == agent.credential_id
        )
    ).scalar_one()
    member = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    [view] = instances.views(conn, [member], {member.agent_id: "an-agent"})[member.id]
    return view


def _digest_pick(conn: Connection, agent: flow.Agent) -> str:
    [row], _ = not_listening_digest._latest_sessions_and_episodes(
        conn, {agent.credential_id}, set()
    )
    return str(row.id)


@pytest.mark.parametrize("later_id", ["ses-000000000000", "ses-zzzzzzzzzzzz"])
def test_two_sessions_started_in_one_microsecond_both_readers_pick_the_later_seen(
    agent: flow.Agent, migrated: Engine, later_id: str
) -> None:
    """Two ended sessions of one credential with the same `started_at`: the instance view and
    the digest both take the one seen later, whichever way the random ids sort (before, the
    instance view took the higher id)."""
    first = _end_session(migrated, agent)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.agent_session).values(
                {
                    **dict(first._mapping),
                    "id": later_id,
                    "harness": "later-seen",
                    "model": "m-later-seen",
                    "live": None,
                    "last_seen_at": first.last_seen_at + timedelta(minutes=30),
                    "ended_at": first.last_seen_at + timedelta(minutes=30),
                }
            )
        )
    with migrated.connect() as conn:
        view = _view(conn, agent)
        assert (view["harness"], view["model"], view["session"]) == (
            "later-seen",
            "m-later-seen",
            None,
        )
        assert _digest_pick(conn, agent) == later_id


def test_on_an_equal_start_and_last_seen_the_higher_id_is_the_latest(
    agent: flow.Agent, migrated: Engine
) -> None:
    """The last tie-break, for both readers: the id."""
    first = _end_session(migrated, agent)
    higher = "ses-zzzzzzzzzzzz"
    with migrated.begin() as conn:
        conn.execute(
            insert(t.agent_session).values(
                {**dict(first._mapping), "id": higher, "harness": "higher", "live": None}
            )
        )
    with migrated.connect() as conn:
        assert _view(conn, agent)["harness"] == "higher"
        assert _digest_pick(conn, agent) == higher


def _add_ended(engine: Engine, latest: Any, count: int, offset: int) -> None:
    """`count` ended sessions of the credential, each started before `latest`."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_session),
            [
                {
                    **{k: v for k, v in latest._mapping.items() if k != "id"},
                    "id": f"ses-old{offset + n:05d}",
                    "harness": "old",
                    "live": None,
                    "started_at": latest.started_at - timedelta(days=1, minutes=offset + n),
                    "ended_at": latest.started_at - timedelta(days=1),
                }
                for n in range(count)
            ],
        )


def test_the_instance_view_costs_the_same_for_1_and_20_ended_sessions(
    agent: flow.Agent, migrated: Engine
) -> None:
    """The instance view of an instance without an open session reads its latest session in
    one statement, whether 1 or 20 ended sessions came before."""
    latest = _end_session(migrated, agent)
    _add_ended(migrated, latest, 1, 0)
    with migrated.connect() as conn:
        assert _view(conn, agent)["harness"] == "first"
        few = count_statements(migrated, lambda: _view(conn, agent))
    _add_ended(migrated, latest, 19, 1)
    with migrated.connect() as conn:
        assert _view(conn, agent)["harness"] == "first"
        many = count_statements(migrated, lambda: _view(conn, agent))
        rows = conn.execute(instances.latest_sessions_select([agent.credential_id])).all()
    assert few == many, (few, many)
    assert [r.id for r in rows] == [latest.id]  # one row read, not 21
