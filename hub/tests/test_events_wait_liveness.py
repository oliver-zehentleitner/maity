"""docs/api.md §8.3, §1.5: the one rule an events wait holds by (`caller.still_holds`), what it
leaves out (an expiry), what a held wait costs per full read, a bridge's own credential, the
replay of an `event` key, and `end_keys_after` on both kinds of transaction."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, select, update

from maity_hub import clock, events, longpoll, wakeups
from maity_hub import tables as t
from maity_hub.auth.caller import Caller, still_holds
from maity_hub.routes import events as events_route
from tests import flow, statements
from tests.conftest import ClientFactory
from tests.test_bridge_reads import API, PROJECT, _get, _pair, _tell
from tests.test_event_quiet_passes import _agent, _latest, _until_waiting

FAST = 0.05


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(max_workers=2) as running:
        yield running


def _session_hash(engine: Engine, human_id: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.human_session.c.id_hash).where(t.human_session.c.human_id == human_id)
        ).scalar_one()
    return found


def _holds(engine: Engine, caller: Caller) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(select(still_holds(caller))).scalar())


# --- the rule ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change, holds",
    [
        ("none", True),
        ("revoked", False),
        ("missing", False),  # the settled one: a missing row holds nothing (fail-closed)
        ("session ended", True),  # an agent's caller has no session to end
    ],
)
def test_an_agent_holds_by_its_credential_alone(
    change: str, holds: bool, owner: flow.Human, migrated: Engine
) -> None:
    agent = _agent(migrated, owner)
    caller = Caller(
        kind="agent", via="bearer", agent_id=agent.agent_id, credential_id=agent.credential_id
    )
    with migrated.begin() as conn:
        credential = t.credential.c
        if change == "revoked":
            conn.execute(
                update(t.credential)
                .where(credential.id == agent.credential_id)
                .values(revoked_at=clock.now(), revoked_reason="test")
            )
        elif change == "missing":
            caller = Caller(
                kind="agent", via="bearer", agent_id=agent.agent_id, credential_id="crd-none"
            )
        elif change == "session ended":
            conn.execute(update(t.human_session).values(ended_at=clock.now()))
    assert _holds(migrated, caller) is holds


@pytest.mark.parametrize(
    "change, holds",
    [
        ("none", True),
        ("ended", False),
        ("missing", False),
        ("expired", True),  # an expiry is no end: a held wait outlives it to its deadline
        ("credential revoked", True),  # a cookie caller has no credential to revoke
    ],
)
def test_a_cookie_caller_holds_by_its_session_alone(
    change: str, holds: bool, owner: flow.Human, migrated: Engine
) -> None:
    caller = Caller(
        kind="human",
        via="cookie",
        human_id=owner.id,
        human_session=_session_hash(migrated, owner.id),
    )
    session = t.human_session.c
    agent = _agent(migrated, owner)  # outside the transaction: SQLite has one writer
    with migrated.begin() as conn:
        if change == "ended":
            conn.execute(update(t.human_session).values(ended_at=clock.now()))
        elif change == "missing":
            conn.execute(delete(t.human_session).where(session.human_id == owner.id))
        elif change == "expired":
            long_ago = clock.now() - timedelta(days=400)
            conn.execute(update(t.human_session).values(expires_at=long_ago, last_seen_at=long_ago))
        elif change == "credential revoked":
            conn.execute(
                update(t.credential)
                .where(t.credential.c.id == agent.credential_id)
                .values(revoked_at=clock.now(), revoked_reason="test")
            )
    assert _holds(migrated, caller) is holds


# --- a bridge's own credential ------------------------------------------------------------


def test_a_bridges_own_revoked_credential_ends_its_wait_for_the_agent_at_the_next_pass(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Written in the database without a notice, as another replica would: the carried
    (`for=`) wait reads the bridge's credential, not the served agent's, at its next pass."""
    monkeypatch.setattr(events_route, "FALLBACK_SECONDS", FAST)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", FAST)
    served, bridge = _pair(migrated, owner)
    base = f"{PROJECT}/events?for={served.agent_id}&"
    after = _latest(make_client(), bridge, base)
    began = time.monotonic()
    waiting = pool.submit(_get, make_client(), bridge, f"{base}after={after}&wait=20")
    _until_waiting("|for:")
    with migrated.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == bridge.credential_id)
            .values(revoked_at=clock.now(), revoked_reason="elsewhere")
        )
    got = waiting.result(timeout=15)
    assert got.status_code == 200, got.text
    assert got.json()["items"] == [] and time.monotonic() - began < 8


# --- the cost of one full read -------------------------------------------------------------

# Every statement on the route's engine (`statements.count_statements`, without the
# authentication's on the async engine) of a wait whose first pass reads one event and answers:
# the start, then one full read with the liveness check (`still_holds`). Measured on SQLite
# before the check became one statement of `still_holds`: 13 for an agent, 12 for a human; the
# same since.
FULL_READ = {"agent": 13, "human": 12}


@pytest.mark.parametrize("who", ["agent", "human"])
def test_one_full_read_of_a_wait_costs_an_exact_number_of_statements(
    who: str, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    if migrated.dialect.name != "sqlite":
        pytest.skip("pinned on SQLite; PostgreSQL adds the wait's announcement (`wakeups`)")
    if who == "agent":
        reader, client = _agent(migrated, owner), make_client()
        seq = _tell(owner, reader.agent_id)

        def call() -> Any:
            return _get(client, reader, f"{PROJECT}/events?after={seq - 1}&wait=5")

    else:
        agent = _agent(migrated, owner)
        said = make_client().post(
            f"{API}{PROJECT}/events",
            json={"kind": "message", "type": "notice", "to": owner.id, "body": "for you"},
            headers={"Authorization": f"Bearer {agent.value}", "Idempotency-Key": "h" * 24},
        )
        assert said.status_code == 201, said.text
        seq = said.json()["seq"]

        def call() -> Any:
            return owner.get(f"{PROJECT}/events?after={seq - 1}&wait=5")

    first = call()  # its one-time writes (the call for events, the delivery) out of the count
    assert [e["seq"] for e in first.json()["items"]] == [seq], first.text
    counted = []
    for _ in range(2):
        seen, got = statements.count_answer(migrated, call, async_engines=False)
        assert [e["seq"] for e in got.json()["items"]] == [seq], got.text
        counted.append(seen)
    assert counted == [FULL_READ[who]] * 2, counted


# --- the replay of an `event` key ----------------------------------------------------------


def test_an_event_replay_is_refused_to_a_member_who_may_not_read_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§1.5: an `event` replay passes the read `GET …/events/{seq}` would (`_reads_event`), not
    only the membership in the project. The stored key is pointed at a notice to another agent,
    which the caller, an active member, does not read."""
    reader, other = _agent(migrated, owner), _agent(migrated, owner)
    client, key = make_client(), "replay-unreadable-event"
    body = {"kind": "message", "type": "notice", "to": owner.id, "body": "mine"}
    headers = {"Authorization": f"Bearer {reader.value}", "Idempotency-Key": key}
    first = client.post(f"{API}{PROJECT}/events", json=body, headers=headers)
    assert first.status_code == 201, first.text
    again = client.post(f"{API}{PROJECT}/events", json=body, headers=headers)
    assert again.status_code == 201 and again.headers["Idempotent-Replayed"] == "true"
    secret = _tell(owner, other.agent_id, "not for the reader")
    unread = _get(client, reader, f"{PROJECT}/events/{secret}")
    assert unread.status_code == 404, unread.text  # what the GET says, the replay says
    with migrated.begin() as conn:
        conn.execute(
            update(t.idempotency_key)
            .where(
                t.idempotency_key.c.caller == reader.credential_id,
                t.idempotency_key.c.idem_key == key,
            )
            .values(resource_id=str(secret))
        )
    refused = client.post(f"{API}{PROJECT}/events", json=body, headers=headers)
    assert refused.status_code == 404, refused.text
    assert refused.json()["error"]["code"] == "not_found"


# --- `end_keys_after` on both kinds of transaction -----------------------------------------


@pytest.fixture
def waiter() -> Iterator[longpoll.Waiter]:
    loop = asyncio.new_event_loop()
    made = longpoll.Waiter(key="crd-liveness", project_id="prj-x", session_id=None, loop=loop)
    longpoll.registry.enter(made)
    try:
        yield made
    finally:
        longpoll.registry.leave(made)
        loop.close()


@pytest.mark.parametrize("how", ["events.transaction", "engine.begin"])
def test_end_keys_after_ends_the_wait_only_at_the_commit(
    how: str, waiter: longpoll.Waiter, migrated: Engine
) -> None:
    if how == "events.transaction":
        with events.transaction(migrated) as conn:
            longpoll.registry.end_keys_after(conn, {"crd-liveness"})
            assert not waiter.ended
    else:
        with migrated.begin() as conn:
            longpoll.registry.end_keys_after(conn, {"crd-liveness"})
            assert not waiter.ended
    assert waiter.ended


def test_end_keys_after_ends_nothing_when_the_transaction_rolls_back(
    waiter: longpoll.Waiter, migrated: Engine
) -> None:
    with pytest.raises(RuntimeError, match="roll back"), events.transaction(migrated) as conn:
        longpoll.registry.end_keys_after(conn, {"crd-liveness"})
        raise RuntimeError("roll back")
    assert not waiter.ended
