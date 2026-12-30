"""What a held bell costs in statements, read as the operators read it: the hub's timing line
of the request (`route=… sql=N`, `maity_hub.timing`), which counts the whole held request,
its sign-in included (docs/api.md §18.2; analysis tsk-xgtzhy14nz2b).

SQLite has no listener, so a held bell polls every `routes.POLL` there. The tests set the poll
longer than the wait: the wait then looks once, at its deadline, as a bell on PostgreSQL does
when its safety re-check is longer than the wait and nothing wakes it."""

from __future__ import annotations

import asyncio
import logging
import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, event, func, select, update
from starlette.concurrency import run_in_threadpool

from maity_hub import claim_requests, wakeups
from maity_hub import tables as t
from maity_hub.notifications import listing
from maity_hub.routes import notifications as routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_notifications import bell

PROJECT = "/projects/maintainer/maity"
LINE = re.compile(r"route=\S*me/notifications status=200 sql=(\d+)")


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


@pytest.fixture
def one_look(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "POLL", 30.0)


def _held(caplog: pytest.LogCaptureFixture, call: Any) -> int:
    """The statements of the one bell request `call` makes, from its timing line."""
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="maity_hub.timing"):
        call()
    found = [int(m.group(1)) for r in caplog.records if (m := LINE.search(r.getMessage()))]
    assert len(found) == 1, [r.getMessage() for r in caplog.records]
    return found[0]


def _ask(agent: flow.Agent) -> None:
    asked = agent.post(f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": "owner"})
    assert asked.status_code == 201, asked.text


def test_an_idle_held_bell_answers_its_deadline_from_its_last_look(
    make_client: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    one_look: None,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle, the deadline answer costs no derivation: the opening answer and one look. Woken by
    an item, the wait derives its answer at once, as before. The difference between the two is
    the full answer the idle deadline no longer builds."""
    agent = flow.agent(make_client, owner)
    start = bell(owner, limit=0)["next_after"]
    bell(owner, after=start, wait=1)  # the presence write of the sign-in is behind
    idle = _held(caplog, lambda: bell(owner, after=start, wait=1))

    # The item is asked once the held request has registered and the opening answer is read,
    # and the ask has committed before the wait's deadline starts: the wait's own step (`opened`,
    # which on PostgreSQL announces the wait) is where the request stops until the ask is done,
    # not a timer that guesses where in the wait one second the ask lands.
    real_opened = wakeups.opened
    asking: list[bool] = [False]

    async def opened_then_asked(*args: Any, **kwargs: Any) -> Any:
        closed = await real_opened(*args, **kwargs)
        if asking[0]:
            asking[0] = False
            await run_in_threadpool(_ask, agent)
        return closed

    monkeypatch.setattr(wakeups, "opened", opened_then_asked)
    answers: list[dict[str, Any]] = []
    asking[0] = True
    woken = _held(caplog, lambda: answers.append(bell(owner, after=start, wait=1)))
    assert asking == [False], "the held wait never reached its registration"
    assert [i["kind"] for i in answers[0]["items"]] == ["inbox"]
    print(f"\nbell sql: idle deadline={idle} woken={woken}")  # noqa: T201
    assert idle < woken
    if migrated.dialect.name == "sqlite":
        # Measured 44 and 93 (tsk-03bdryjrp9bt): a derivation more at the deadline, or a
        # look of more than one statement, breaks the first bound (review A3224). 42 and 89
        # since the counts read the open requests of all projects in one statement instead of
        # three per project (tsk-m49x61yesmb6): both bounds moved down with them, the same
        # margins kept.
        assert idle <= 44, idle
        assert 84 <= woken <= 94, woken


def _separately(conn: Connection, session_hash: str, human_id: str) -> tuple[Any, ...]:
    """What `listing.look` read before it was one statement: `_require_live`'s session row,
    `listing.stamp` (with `claim_requests.confirming_ids` inside), and the grouped positions."""
    session = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == session_hash)
    ).first()
    found = listing.stamp(conn, human_id)
    project_ids = [project_id for _, project_id in found[0]]
    tops = (
        sorted(
            conn.execute(
                select(t.event.c.project_id, func.max(t.event.c.seq))
                .where(t.event.c.project_id.in_(project_ids))
                .group_by(t.event.c.project_id)
            ).all()
        )
        if project_ids
        else []
    )
    confirming = claim_requests.confirming_ids(conn, human_id)
    live = None if session is None else (session.ended_at, session.expires_at, session.last_seen_at)
    return live, _plain((found, tuple(tops))), confirming


def _plain(value: Any) -> Any:
    """Rows and tuples alike, as tuples, so the comparison is of values."""
    if isinstance(value, tuple | list) or hasattr(value, "_mapping"):
        return tuple(_plain(part) for part in value)
    return value


def _in_one(conn: Connection, session_hash: str, human_id: str) -> tuple[Any, ...]:
    found = listing.look(conn, session_hash, human_id)
    row = found.session
    live = None if row is None else (row.ended_at, row.expires_at, row.last_seen_at)
    return live, _plain(found.stamp), found.confirming


def _session_hash(migrated: Engine, human_id: str) -> str:
    with migrated.connect() as conn:
        found = (
            conn.execute(
                select(t.human_session.c.id_hash)
                .where(t.human_session.c.human_id == human_id, t.human_session.c.ended_at.is_(None))
                .order_by(t.human_session.c.created_at.desc())
            )
            .scalars()
            .first()
        )
    assert isinstance(found, str), "the human has no live session"
    return found


def look_matches(engine: Engine, human_id: str) -> tuple[Any, ...]:
    """`listing.look` of the human's newest session reads what the separate statements read,
    field by field; returns what it read. The other tests that move a part of the stamp (an
    outside agent's chat, a claim request, who confirms) call it as well."""
    session_hash = _session_hash(engine, human_id)
    with engine.connect() as conn:
        separately = _separately(conn, session_hash, human_id)
        in_one = _in_one(conn, session_hash, human_id)
    assert in_one == separately
    return in_one


def test_the_one_statement_look_reads_what_the_separate_statements_read(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """`listing.look` against `_require_live`, `listing.stamp`, the positions and
    `confirming_ids` read one by one, field by field, through states that move the parts
    (tsk-03bdryjrp9bt): memberships, events of item and quiet kinds, a read mark, a chat mark.
    An outside agent's chat (`test_outside_owner_chat.py`) and the claim requests and who
    confirms them (`test_claim_requests.py`) are compared there."""

    def same() -> tuple[Any, ...]:
        return look_matches(migrated, owner.id)

    seen = [same()]
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)
    seen.append(same())
    _ask(one)  # an item kind, a request to the owner
    seen.append(same())
    two.post(f"{PROJECT}/tasks", {"title": "Quiet"})  # a quiet kind: the positions alone
    one.post(
        f"{PROJECT}/events",
        {"kind": "message", "type": "notice", "to": two.id, "body": "between us"},
    )
    seen.append(same())
    [item] = [i for i in bell(owner)["items"] if i["kind"] == "inbox"]
    assert owner.post("/me/notifications/read", {"ids": [item["id"]]}).status_code == 200
    seen.append(same())
    chat = f"{PROJECT}/conversations/{one.id}/messages"  # the owner's chat with an agent
    said = one.post(chat, {"body": "hi"})
    assert said.status_code in (200, 201), said.text
    seen.append(same())
    assert owner.get(chat).status_code == 200  # reading it moves the owner's chat mark
    seen.append(same())
    assert len({repr(state) for state in seen}) > 3  # the states differ: each part was read

    stranger = _session_hash(migrated, owner.id)[::-1]  # no such session
    with migrated.connect() as conn:
        assert _in_one(conn, stranger, owner.id)[0] is None
        assert _separately(conn, stranger, owner.id)[0] is None


def test_the_one_statement_look_without_a_membership(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A human with no project: the session's row alone, every aggregate empty."""
    human = flow.human(make_client, migrated)
    in_one = look_matches(migrated, human.id)
    assert in_one[0] is not None and in_one[2] == ()


def test_the_one_statement_look_over_several_projects_and_tenants(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """Several active memberships, an ended one, and another human's projects, agents and chat
    marks beside them: the look reads the owner's alone, as the separate statements do, and
    the owner's id with another human's session reads no session (review A3224)."""
    for slug in ("second", "third", "gone"):
        flow.project(owner, slug)
    agents = [flow.agent(make_client, owner, slug) for slug in ("maity", "second")]
    for agent, slug in zip(agents, ("maity", "second"), strict=True):
        chat = f"/projects/maintainer/{slug}/conversations/{agent.id}/messages"
        assert agent.post(chat, {"body": "hi"}).status_code in (200, 201)
        assert owner.get(chat).status_code == 200
    _ask(agents[0])
    with migrated.begin() as conn:
        gone = conn.execute(select(t.project.c.id).where(t.project.c.slug == "gone")).scalar_one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.project_id == gone, t.membership.c.human_id == owner.id)
            .values(active=None)
        )
    other = flow.human(make_client, migrated, "other")
    flow.project(other, "theirs")
    theirs = flow.agent(make_client, other, "other/theirs")
    their_chat = f"/projects/other/theirs/conversations/{theirs.id}/messages"
    assert theirs.post(their_chat, {"body": "hi"}).status_code in (200, 201)
    assert other.get(their_chat).status_code == 200
    asked = {"class": "decision", "title": "Theirs?", "to": "owner"}
    assert theirs.post("/projects/other/theirs/requests", asked).status_code == 201

    mine = look_matches(migrated, owner.id)
    members = mine[1][0][0]
    assert len(members) == 3  # maity, second, third; not gone
    look_matches(migrated, other.id)
    with migrated.connect() as conn:
        theirs_hash = _session_hash(migrated, other.id)
        assert listing.look(conn, theirs_hash, owner.id).session is None


def test_the_bell_sleeps_the_bell_safety(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bell hands `wakeups.BELL_SAFETY_SECONDS` to its hold; the events keep theirs."""
    given: list[dict[str, Any]] = []
    real = wakeups.held

    async def held(*args: Any, **kwargs: Any) -> wakeups.Held:
        given.append(kwargs)
        return await real(*args, **kwargs)

    monkeypatch.setattr(wakeups, "held", held)
    start = bell(owner, limit=0)["next_after"]
    bell(owner, after=start, wait=1)
    assert [k.get("safety") for k in given] == [wakeups.BELL_SAFETY_SECONDS]


def test_a_look_costs_one_statement(
    owner: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """More looks add the looks' statements alone: two each on SQLite, the look and its
    transaction's explicit `BEGIN` (`db._sqlite_begin_immediate`), one elsewhere (reviews
    A3223, A3224: the parity alone held for any cost).

    The held loop runs through the real route and database, but on a clock of the test's own:
    the route's `time.monotonic` reads it, and the hold's pause (`wakeups.Held.pause`, on every
    engine: the poll without a listener, the wake-up or fallback with one) moves it by a step
    instead of sleeping. A 1-second wait then looks exactly once at a step past the wait and
    exactly four times at a quarter, however long a look takes on the runner. With wall time a
    stall of most of a second left the short pause one look on PostgreSQL, and the long pause's
    look right after the registration made it two (`0 < (37 - 38)`, found on
    tsk-f5fw4f4y3pqj); a later form that counted the looks still needed the short pause to fit
    more of them (review of #2590). No sleep is left, so no time bound is asserted. The looks
    are counted (`listing.look`, the opening answer's included), not inferred."""

    now = [0.0]
    step = [30.0]

    async def pause(_hold: wakeups.Held, remaining: float) -> None:
        now[0] += max(0.0, min(step[0], remaining))
        await asyncio.sleep(0)

    monkeypatch.setattr(routes, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(wakeups.Held, "pause", pause)
    looks = [0]
    real_look = listing.look

    def look(*args: Any, **kwargs: Any) -> listing.Look:
        looks[0] += 1
        return real_look(*args, **kwargs)

    monkeypatch.setattr(listing, "look", look)

    def measured(seconds: float) -> tuple[int, int]:
        """The held request's statements and its looks, the opening answer's included."""
        step[0] = seconds
        looks[0] = 0
        answers: list[dict[str, Any]] = []
        sql = _held(caplog, lambda: answers.append(bell(owner, after=start, wait=1)))
        assert "superseded" not in answers[0], answers[0]
        return sql, looks[0]

    start = bell(owner, limit=0)["next_after"]
    bell(owner, after=start, wait=1)
    once, once_looks = measured(30.0)  # the opening look and one in the loop
    thrice, thrice_looks = measured(0.25)  # the opening look and four in the loop
    print(  # noqa: T201
        f"\nbell sql: {once} in {once_looks} looks, {thrice} in {thrice_looks} looks"
    )
    per_look = 2 if migrated.dialect.name == "sqlite" else 1
    assert (once_looks, thrice_looks) == (2, 5)
    assert thrice - once == per_look * (thrice_looks - once_looks), (
        once,
        thrice,
        once_looks,
        thrice_looks,
    )


def _statements(engine: Engine, human_id: str) -> list[tuple[str, Any]]:
    """The statements `listing.look` sends for the human's newest session, in a transaction
    open already, so its `BEGIN` is not among them."""
    session_hash = _session_hash(engine, human_id)
    sent: list[tuple[str, Any]] = []

    def count(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        sent.append((statement, parameters))

    with engine.begin() as conn:
        conn.execute(select(1))
        event.listen(engine, "before_cursor_execute", count)
        try:
            found = listing.look(conn, session_hash, human_id)
        finally:
            event.remove(engine, "before_cursor_execute", count)
    assert found.session is not None
    return sent


def _plan(engine: Engine, statement: str, parameters: Any) -> list[str]:
    """The query plan of a statement `look` sent, a line per step: SQLite's `EXPLAIN QUERY
    PLAN`; PostgreSQL's `EXPLAIN` with sequential scans priced out, since a test's few rows make
    any table cheaper to scan than to search, and what is asked is whether an index can serve
    each read; MariaDB's tabular `EXPLAIN`, a line per row of `table`, `type` and `key`, with
    `max_seeks_for_key` at 1, MariaDB's way to price a key's lookups below a full scan."""
    dialect = engine.dialect.name
    with engine.begin() as conn:
        if dialect == "sqlite":
            rows = conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters).all()
            return [str(row[-1]) for row in rows]
        if dialect == "postgresql":
            conn.exec_driver_sql("SET LOCAL enable_seqscan = off")
            found = conn.exec_driver_sql(f"EXPLAIN {statement}", parameters)
            return [str(row[0]) for row in found]
        assert dialect in ("mysql", "mariadb"), dialect
        conn.exec_driver_sql("SET SESSION max_seeks_for_key = 1")
        try:
            steps = conn.exec_driver_sql(f"EXPLAIN {statement}", parameters).mappings().all()
        finally:
            conn.exec_driver_sql("SET SESSION max_seeks_for_key = DEFAULT")
        return [f"table={row['table']} type={row['type']} key={row['key']}" for row in steps]


def look_searches_the_chat_marks(engine: Engine, human_id: str) -> None:
    """`listing.look` of the human's newest session, a human who is no coordinator substitute,
    sends exactly one statement, and its plan reads `conversation_read` by its key in each part:
    the human's own marks by `reader IN (…)`, those of their outside agents by an explicit join
    to `(reader, conversation_id)`. With the two under one OR, the second a correlated EXISTS,
    the table was scanned twice per look (review A3224). The outside chat calls it as well
    (`test_outside_owner_chat.py`)."""
    [(statement, parameters)] = _statements(engine, human_id)
    plan = _plan(engine, statement, parameters)
    print("\nlook plan:\n" + "\n".join(plan))  # noqa: T201
    marks = [line for line in plan if "conversation_read" in line]
    assert len(marks) >= 2, plan  # the two parts
    dialect = engine.dialect.name
    if dialect == "sqlite":
        assert all(line.startswith("SEARCH") for line in marks), marks
    elif dialect == "postgresql":
        assert not any("Seq Scan on conversation_read" in line for line in marks), marks
    else:  # MariaDB: an access by a chosen key, no full scan (`type` ALL)
        assert all(
            " type=ALL " not in line and not line.endswith(("key=None", "key=")) for line in marks
        ), marks


def test_a_look_is_one_statement_that_searches_the_chat_marks(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """`look_searches_the_chat_marks` for a member with two projects and the chat of an agent
    of theirs that is a member, read, beside another human's project and chat. The chat of an
    agent with trust `outside` is in `test_outside_owner_chat.py`."""
    flow.project(owner, "second")
    agent = flow.agent(make_client, owner)
    chat = f"{PROJECT}/conversations/{agent.id}/messages"
    assert agent.post(chat, {"body": "hi"}).status_code in (200, 201)
    assert owner.get(chat).status_code == 200
    other = flow.human(make_client, migrated, "other")
    flow.project(other, "theirs")
    theirs = flow.agent(make_client, other, "other/theirs")
    their_chat = f"/projects/other/theirs/conversations/{theirs.id}/messages"
    assert theirs.post(their_chat, {"body": "hi"}).status_code in (200, 201)
    assert other.get(their_chat).status_code == 200
    look_searches_the_chat_marks(migrated, owner.id)
