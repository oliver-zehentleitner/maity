"""docs/api.md §6.2, "Isolation": a human with `members:admin` stops an agent member at
once and lifts that again (tsk-8c6vdjpw82b1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, NamedTuple, cast

import pytest
from sqlalchemy import Engine, Update, func, select, update
from sqlalchemy.dialects.mysql import pymysql as mysql_pymysql

from maity_hub import availability, clock, events, isolation, longpoll, principals
from maity_hub import tables as t
from tests import factory, flow, statements
from tests.conftest import ClientFactory, patch_method_of
from tests.test_claims import _claim
from tests.test_tasks import _report, task

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def isolate(who: Any, member_id: str, reason: str = "it rewrote the release notes") -> Any:
    return who.post(f"{PROJECT}/members/{member_id}/isolate", {"reason": reason})


def lift(who: Any, member_id: str) -> Any:
    path = f"{PROJECT}/members/{member_id}/isolate"
    if isinstance(who, flow.Human):
        return who.delete(path)
    return who.client.request("DELETE", f"/api/v1{path}", headers=who.auth | who.key())


def say(who: Any, to: str, body: str = "are you there") -> Any:
    return who.post(
        f"{PROJECT}/events", {"kind": "message", "type": "notice", "to": to, "body": body}
    )


def _row(engine: Engine, principal: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal)
            )
        ).one()


def _code(response: Any) -> dict[str, Any]:
    error: dict[str, Any] = response.json()["error"]
    return error


# --- who isolates -------------------------------------------------------------------------


def test_a_human_with_members_admin_isolates_and_lifts(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    done = isolate(owner, agent.id)
    assert done.status_code == 200, done.text
    shown = done.json()["isolated"]
    assert shown["reason"] == "it rewrote the release notes" and shown["by"] == owner.id
    assert shown["since"]
    assert owner.get(f"{PROJECT}/members/{agent.id}").json()["isolated"] == shown
    # Isolating an isolated member answers 200 and changes nothing.
    again = isolate(owner, agent.id, "another reason")
    assert again.status_code == 200 and again.json()["isolated"] == shown
    freed = lift(owner, agent.id)
    assert freed.status_code == 200 and freed.json()["isolated"] is None
    assert lift(owner, agent.id).json()["isolated"] is None  # a free member stays free


def test_an_agent_never_isolates_and_a_human_cannot_be_isolated(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    victim = flow.agent(make_client, owner)
    refused = isolate(admin, victim.id)
    assert refused.status_code == 403 and _code(refused)["details"] == {"reason": "humans_only"}
    assert lift(admin, victim.id).status_code == 403
    human = isolate(owner, owner.id)
    assert human.status_code == 400
    assert _code(human)["details"]["fields"] == {"member": "not_an_agent"}


def test_a_member_without_members_admin_does_not_isolate(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    friend = flow.human(make_client, migrated, "friend")
    factory.membership(migrated, _project(migrated), "coder", human_id=friend.id)
    assert isolate(friend, agent.id).status_code == 403
    assert _row(migrated, agent.id).isolated_since is None


def test_the_reason_is_one_to_five_hundred_characters(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert isolate(owner, agent.id, "").status_code == 400
    assert isolate(owner, agent.id, "   \n ").status_code == 400  # blanks are no reason
    assert isolate(owner, agent.id, "x" * 501).status_code == 400
    padded = isolate(owner, agent.id, "  too loud  ")
    assert padded.status_code == 200 and padded.json()["isolated"]["reason"] == "too loud"
    lift(owner, agent.id)
    assert isolate(owner, agent.id, "x" * 500).status_code == 200


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


# --- what an isolated agent can still do --------------------------------------------------


def test_every_call_of_an_isolated_agent_is_refused_but_me_and_resume(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    isolate(owner, agent.id)
    refused = agent.get(f"{PROJECT}/members")
    assert refused.status_code == 403
    error = _code(refused)
    assert error["code"] == "forbidden" and error["details"]["reason"] == "isolated"
    assert error["details"]["isolated"]["reason"] == "it rewrote the release notes"
    assert agent.get(f"{PROJECT}/events?after=latest").status_code == 403
    assert agent.post(f"{PROJECT}/tasks", {"title": "x"}).status_code == 403
    me = agent.get("/me")
    assert me.status_code == 200 and me.json()["membership"]["isolated"]["by"] == owner.id
    resumed = agent.resume()
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["membership"]["isolated"]["by"] == owner.id
    lift(owner, agent.id)
    assert agent.get(f"{PROJECT}/members").status_code == 200
    assert agent.get("/me").json()["membership"]["isolated"] is None
    assert agent.resume().json()["membership"]["isolated"] is None


# --- what the isolation lets go of --------------------------------------------------------


def test_the_claims_are_released_and_stay_released(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    card = task(owner)
    assert agent.post(f"{PROJECT}/tasks/{card['id']}/claim", {}).status_code == 200
    isolate(owner, agent.id)
    shown = owner.get(f"{PROJECT}/tasks/{card['id']}").json()
    assert shown["status"] == "open" and shown["claim"] is None
    lift(owner, agent.id)
    assert owner.get(f"{PROJECT}/tasks/{card['id']}").json()["claim"] is None


GOING = ["isolated", "removed", "guest"]  # the three ways a member's claims are released


def _goes(owner: flow.Human, agent: Any, way: str) -> None:
    path = f"{PROJECT}/members/{agent.id}"
    if way == "isolated":
        gone = isolate(owner, agent.id)
    elif way == "removed":
        gone = owner.delete(path)
    else:
        gone = owner.patch(path, {"trust": "guest"})
    assert gone.status_code == 200, gone.text


def _blocked_card(owner: flow.Human, agent: Any, before: str) -> tuple[str, str]:
    """A card the agent holds and blocks with a waiting request through the API (§7), from
    `in_progress` or, after its report, from `review`: the card and the request."""
    card = task(owner)
    assert _claim(agent, card).status_code == 200
    if before == "review":
        reported = agent.post(f"{PROJECT}/tasks/{card['id']}/report", _report())
        assert reported.status_code == 200, reported.text
    asked = agent.post(
        f"{PROJECT}/requests",
        {"class": "decision", "title": "Which?", "task_id": card["id"], "while_open": "wait"},
    )
    assert asked.status_code == 201, asked.text
    shown = owner.get(f"{PROJECT}/tasks/{card['id']}").json()
    assert (shown["status"], shown["status_before_block"]) == ("blocked", before)
    return card["id"], asked.json()["id"]


def _card_state(engine: Engine, card_id: str) -> tuple[Any, ...]:
    with engine.connect() as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    return (row.status, row.claim_holder, row.status_before_block, row.blocked_by_request)


@pytest.mark.parametrize("way", GOING)
@pytest.mark.parametrize(("before", "after"), [("in_progress", "open"), ("review", "review")])
def test_a_held_blocked_card_goes_back_to_its_status_before_the_block(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    way: str,
    before: str,
    after: str,
) -> None:
    """A blocked card whose holder goes is released to the status it had before the block,
    without the holder: `open` from `in_progress`, `review` from `review`. Its block ends,
    and the move is told to its watchers (§6.2, §7; tsk-swb2jdknx6ev)."""
    agent = flow.agent(make_client, owner)
    agent.resume()
    card_id, _ = _blocked_card(owner, agent, before)
    _goes(owner, agent, way)
    assert _card_state(migrated, card_id) == (after, None, None, None)
    shown = owner.get(f"{PROJECT}/tasks/{card_id}").json()
    assert (shown["status"], shown["claim"], shown["blocked_by_request"]) == (after, None, None)
    with migrated.connect() as conn:
        moves = [
            e.payload
            for e in conn.execute(
                select(t.event).where(t.event.c.kind == "task_updated").order_by(t.event.c.seq)
            )
            if e.payload.get("id") == card_id
        ]
    assert moves[-1]["fields"] == ["status"] and moves[-1]["status"] == after


@pytest.mark.parametrize("way", GOING)
@pytest.mark.parametrize("before", ["in_progress", "review"])
@pytest.mark.parametrize(
    ("verb", "body"), [("answer", {"text": "go ahead"}), ("withdraw", {"reason": "moot"})]
)
def test_the_orphaned_wait_stays_open_and_its_end_moves_the_released_card_no_more(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    way: str,
    before: str,
    verb: str,
    body: dict[str, str],
) -> None:
    """The request that blocked the card stays open after the release (§7); answering or
    withdrawing it later finds the card not blocked and leaves it as the release did."""
    agent = flow.agent(make_client, owner)
    agent.resume()
    card_id, request_id = _blocked_card(owner, agent, before)
    _goes(owner, agent, way)
    released = _card_state(migrated, card_id)
    assert owner.get(f"{PROJECT}/requests/{request_id}").json()["status"] == "open"
    ended = owner.post(f"{PROJECT}/requests/{request_id}/{verb}", body)
    assert ended.status_code == 200, ended.text
    assert _card_state(migrated, card_id) == released


class _Held(NamedTuple):
    id: str
    status: str


class _Recording:
    """A connection for `release_claims` alone: the held select answers `held`, and every
    update is kept, not run."""

    def __init__(self, held: list[_Held]) -> None:
        self.held = held
        self.updates: list[Any] = []

    def execute(self, statement: Any) -> Any:
        if isinstance(statement, Update):
            self.updates.append(statement)
            return None
        held = self.held

        class _Result:
            def all(self) -> list[_Held]:
                return held

        return _Result()


def _set_clause(statement: Update) -> list[str]:
    """The SET assignments of `statement` as MariaDB gets them, in order, one string each."""
    sql = str(
        statement.compile(
            dialect=mysql_pymysql.dialect(is_mariadb=True),
            compile_kwargs={"literal_binds": True},
        )
    )
    clause = sql.split(" SET ", 1)[1].split(" WHERE ", 1)[0]
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(clause):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            parts.append(clause[start:i].strip())
            start = i + 1
    parts.append(clause[start:].strip())
    return parts


def test_on_mariadb_no_release_assignment_reads_a_status_already_set() -> None:
    """MariaDB runs a single-table UPDATE's SET left to right, so an assignment reads what an
    earlier one of the statement wrote. The blocked cards' update sets `status` (reading
    `status_before_block`) before it clears the block, and clears it with constants; no
    update tests `status = 'blocked'` after `status` was set (review A3105; CI's hub tests
    run on SQLite and PostgreSQL, so the order is held on the compiled SQL)."""
    conn = _Recording(
        [_Held("tsk-a", "blocked"), _Held("tsk-b", "in_progress"), _Held("tsk-c", "review")]
    )
    released = isolation.release_claims(cast(Any, conn), 7)
    assert released == isolation.Released(moved=["tsk-a", "tsk-b"], kept=["tsk-c"])
    clauses = [_set_clause(statement) for statement in conn.updates]
    names = [[part.split("=", 1)[0] for part in clause] for clause in clauses]
    blocked = next(clause for clause in clauses if any("status_before_block" in p for p in clause))
    order = [part.split("=", 1)[0] for part in blocked]
    assert order.index("status") < order.index("status_before_block"), blocked
    for column in ("status_before_block", "blocked_by_request"):
        assert blocked[order.index(column)] == f"{column}=NULL", blocked
    for clause, columns in zip(clauses, names, strict=True):
        after = clause[columns.index("status") + 1 :]
        assert not any("card.status = 'blocked'" in part for part in after), clause


def _set_state(engine: Engine, state: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.project).values(state=state))


def _newest_seq(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.coalesce(func.max(t.event.c.seq), 0))).scalar_one())


def _status_told(engine: Engine, after: int, ids: list[str]) -> list[tuple[str, str, str]]:
    """The status changes of the cards `ids` told after the event `after`, in event order:
    (card, status, project state) of each `task_updated` naming `status` alone."""
    with engine.connect() as conn:
        found = conn.execute(
            select(t.event)
            .where(t.event.c.kind == "task_updated", t.event.c.seq > after)
            .order_by(t.event.c.seq)
        )
        return [
            (e.payload["id"], e.payload["status"], e.payload["project_state"])
            for e in found
            if e.payload.get("id") in ids and e.payload.get("fields") == ["status"]
        ]


def _held_cards(owner: flow.Human, agent: Any) -> tuple[dict[str, str], str]:
    """Cards the agent holds: two `in_progress`, one blocked from `in_progress`, one blocked
    from `review` (the moved ones, each with the status a release gives it), and one in
    `review` that keeps its status."""
    moved = {}
    for _ in range(2):
        card = task(owner)
        assert _claim(agent, card).status_code == 200
        moved[card["id"]] = "open"
    for before, after in (("in_progress", "open"), ("review", "review")):
        moved[_blocked_card(owner, agent, before)[0]] = after
    kept = task(owner)
    assert _claim(agent, kept).status_code == 200
    assert agent.post(f"{PROJECT}/tasks/{kept['id']}/report", _report()).status_code == 200
    return moved, kept["id"]


@pytest.mark.parametrize("way", GOING)
@pytest.mark.parametrize("state", ["plan", "build", "review", "launch"])
def test_each_card_a_release_moves_is_told_once_with_the_project_state(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, way: str, state: str
) -> None:
    """Every card the release moves gets one `task_updated` with its new status and the
    project's state as the database holds it; the card that keeps `review` gets none
    (§6.2, §6.4; tsk-5whysgm79amz item 10)."""
    agent = flow.agent(make_client, owner)
    agent.resume()
    moved, kept = _held_cards(owner, agent)
    _set_state(migrated, state)
    before = _newest_seq(migrated)
    _goes(owner, agent, way)
    told = _status_told(migrated, before, [*moved, kept])
    assert sorted(told) == sorted((card_id, after, state) for card_id, after in moved.items())


def test_the_release_tells_the_state_the_database_holds_not_the_row_passed_in(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A caller's project row may be older than the database's (read before the lock): the
    moved cards are told the state the database holds under the lock, not the row's
    (tsk-5whysgm79amz item 10)."""
    agent = flow.agent(make_client, owner)
    agent.resume()
    moved, _ = _held_cards(owner, agent)
    _set_state(migrated, "launch")
    before = _newest_seq(migrated)
    membership, project_id = _row(migrated, agent.id).id, _project(migrated)
    with events.transaction(migrated) as conn:
        project = events.lock_project(conn, project_id)
        stale = SimpleNamespace(**{**project._mapping, "state": "plan"})
        released = isolation.release_claims(conn, membership)
        isolation.tell_released(conn, released, None, stale)
    told = _status_told(migrated, before, list(moved))
    assert sorted(told) == sorted((card_id, after, "launch") for card_id, after in moved.items())


def test_the_release_reads_the_project_state_once_not_per_card(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`tell_released` reads the project's state once for all the cards it moves, not once
    per card (tsk-5whysgm79amz item 10)."""
    agent = flow.agent(make_client, owner)
    agent.resume()
    moved, _ = _held_cards(owner, agent)
    membership, project_id = _row(migrated, agent.id).id, _project(migrated)
    reads: list[str] = []

    def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if " ".join(statement.split()).startswith("SELECT project.state FROM project"):
            reads.append(statement)

    with events.transaction(migrated) as conn:
        project = events.lock_project(conn, project_id)
        released = isolation.release_claims(conn, membership)
        assert sorted(released.moved) == sorted(moved)
        with statements.listening(migrated, heard, async_engines=False):
            isolation.tell_released(conn, released, None, project)
    assert len(reads) == 1


def test_the_agent_leaves_its_group_chats_and_is_not_put_back(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    chat = owner.post(
        f"{PROJECT}/conversations", {"title": "release", "participants": [agent.id, other.id]}
    ).json()
    isolate(owner, agent.id)
    left = owner.get(f"{PROJECT}/conversations/{chat['id']}").json()
    assert agent.id not in [p["member_id"] for p in left["participants"]]
    lift(owner, agent.id)
    again = owner.get(f"{PROJECT}/conversations/{chat['id']}").json()
    assert agent.id not in [p["member_id"] for p in again["participants"]]


def test_the_change_is_announced_and_the_owner_gets_a_notice_each_time(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    isolate(owner, agent.id)
    lift(owner, agent.id)
    with migrated.connect() as conn:
        updates = [
            e.payload
            for e in conn.execute(select(t.event).where(t.event.c.kind == "member_updated"))
            if e.payload.get("changed") == ["isolated"]
        ]
        notices = list(conn.execute(select(t.request).where(t.request.c.filed_by == "hub")).all())
    assert [u["isolated"] is not None for u in updates] == [True, False]
    assert len(notices) == 2
    first, second = sorted(notices, key=lambda r: r.created_at)
    assert (
        first.personal is True and first.to_human == owner.id and first._mapping["class"] == "info"
    )
    assert "it rewrote the release notes" in first.summary and "maintainer/maity" in first.summary
    assert "lifted" in second.title


# --- nothing reaches it -------------------------------------------------------------------


def test_a_message_or_request_to_an_isolated_agent_is_invalid(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    isolate(owner, agent.id)
    message = say(other, agent.id)
    assert message.status_code == 400
    assert _code(message)["details"]["fields"] == {"to": "isolated"}
    request = other.post(
        f"{PROJECT}/requests",
        {"class": "decision", "title": "q", "summary": "s", "to": agent.id},
    )
    assert request.status_code == 400
    assert _code(request)["details"]["fields"] == {"to": "isolated"}
    chat = owner.post(
        f"{PROJECT}/events",
        {"kind": "message", "type": "chat", "conversation_id": agent.id, "body": "hello"},
    )
    assert chat.status_code == 400 and _code(chat)["details"]["fields"] == {"to": "isolated"}
    lift(owner, agent.id)
    assert say(other, agent.id).status_code == 201


def test_an_isolated_agent_reads_no_event_and_no_event_wakes_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    assert say(owner, "all", "to everybody").status_code == 201
    with migrated.connect() as conn:
        row = conn.execute(
            select(t.event).where(t.event.c.kind == "message").order_by(t.event.c.seq.desc())
        ).first()
    assert row is not None
    free = _row(migrated, agent.id)
    assert events.readable_by(row, free, agent.id) and events.wakes(row, free, agent.id)
    isolate(owner, agent.id)
    shut = _row(migrated, agent.id)
    assert not events.readable_by(row, shut, agent.id)
    assert not events.wakes(row, shut, agent.id)


def test_isolating_ends_the_open_waits_of_the_agent() -> None:
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        waiter = longpoll.Waiter(
            key="cred", project_id="prj-x", session_id=None, loop=loop, membership_id=7
        )
        other = longpoll.Waiter(
            key="cred2", project_id="prj-x", session_id=None, loop=loop, membership_id=8
        )
        longpoll.registry.enter(waiter)
        longpoll.registry.enter(other)
        longpoll.registry.end(7)
        assert waiter.ended is True and other.ended is False
    finally:
        longpoll.registry.leave(waiter)
        longpoll.registry.leave(other)
        loop.close()


# --- seats ---------------------------------------------------------------------------------


def test_a_seat_that_names_an_isolated_agent_is_routed_past_and_stays(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    coordinator = flow.agent(make_client, owner, role="admin")
    boss = flow.agent(make_client, owner, role="manager", reports_to=owner.id)
    report = flow.agent(make_client, owner, reports_to=boss.id)
    set_seat = owner.patch(
        f"{PROJECT}", {"policy": {"coordinator": coordinator.id}, "reason": "a named coordinator"}
    )
    assert set_seat.status_code == 200, set_seat.text
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        assert availability.coordinator_token(conn, project) == f"member:{coordinator.id}"
        member = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == report.id)
        ).one()
        assert principals.routing_boss(conn, member.reports_to) == boss.id
    isolate(owner, coordinator.id)
    isolate(owner, boss.id)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        assert project.coordinator == coordinator.id  # the seat stays as it is
        assert availability.coordinator_token(conn, project) == "trust:admin"
        member = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == report.id)
        ).one()
        assert member.reports_to is not None  # so does the edge
        assert principals.routing_boss(conn, member.reports_to) is None
    lift(owner, coordinator.id)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        assert availability.coordinator_token(conn, project) == f"member:{coordinator.id}"


# --- the resume packet and the lift ----------------------------------------------------------


def test_the_resume_packet_of_an_isolated_agent_carries_only_who_why_and_the_project(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    agent.resume()
    owner.post(f"{PROJECT}/requests", {"class": "decision", "title": "ship it", "summary": "s"})
    before = agent.resume().json()
    assert "requests" in before and "memory" in before  # what a free agent gets
    isolate(owner, agent.id)
    packet = agent.resume().json()
    assert set(packet) == {
        "server_time",
        "api_version",
        "hub_version",
        "me",
        "membership",
        "project",
    }
    assert packet["membership"]["isolated"]["by"] == owner.id
    assert set(packet["project"]) == {"id", "full_name", "slug", "name", "state"}


def test_the_two_calls_an_isolated_agent_may_make_leave_no_presence_and_no_event(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    isolate(owner, agent.id)
    with migrated.connect() as conn:
        seen = conn.execute(
            select(t.membership.c.last_seen_at).where(t.membership.c.agent_id == agent.id)
        ).scalar_one()
        sessions = conn.execute(select(func.count()).select_from(t.agent_session)).scalar_one()
        started = conn.execute(
            select(func.count()).select_from(t.event).where(t.event.c.kind == "session_started")
        ).scalar_one()
    for _ in range(2):
        assert agent.get("/me").status_code == 200
        assert agent.resume().status_code == 200
    with migrated.connect() as conn:
        assert (
            conn.execute(
                select(t.membership.c.last_seen_at).where(t.membership.c.agent_id == agent.id)
            ).scalar_one()
            == seen
        )
        assert conn.execute(select(func.count()).select_from(t.agent_session)).scalar_one() == (
            sessions
        )
        assert (
            conn.execute(
                select(func.count()).select_from(t.event).where(t.event.c.kind == "session_started")
            ).scalar_one()
            == started
        )
    # And the member list does not show it as online.
    shown = owner.get(f"{PROJECT}/members/{agent.id}").json()
    assert shown["presence"] != "online"


def test_a_lift_moves_the_cursor_past_what_happened_meanwhile(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    isolate(owner, agent.id)
    meanwhile = say(owner, "all", "while you were out").json()["seq"]
    lift(owner, agent.id)
    with migrated.connect() as conn:
        cursors = list(conn.execute(select(t.agent_session_project.c.acknowledged_seq)).scalars())
    assert cursors and all(c >= meanwhile for c in cursors)
    packet = agent.resume().json()
    assert all("while you were out" not in str(e) for e in packet["events"]["items"])


def test_a_card_that_names_an_isolated_arbiter_is_arbitrated_by_the_default(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from maity_hub import seats

    arbiter = flow.agent(make_client, owner, role="reviewer")
    isolate(owner, arbiter.id)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        # a card's isolated arbiter falls back to the policy's, here `trust:admin` (§6.2)
        assert seats.routed_arbiter(conn, project, arbiter.id) == project.contract_arbiter
        assert seats.routed_arbiter(conn, project, "trust:admin") == "trust:admin"
        assert seats.routed_arbiter(conn, project) == project.contract_arbiter
    lift(owner, arbiter.id)
    with migrated.connect() as conn:
        assert seats.routed_arbiter(conn, project, arbiter.id) == arbiter.id


def test_a_wait_that_started_before_the_isolation_reads_nothing_after_it(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The long-poll loaded the membership when the call started; an isolation that commits
    before its first pass must still end what it reads (§6.2)."""
    from sqlalchemy import update

    agent = flow.agent(make_client, owner)
    agent.resume()
    assert say(owner, agent.id, "for you").status_code == 201
    real = longpoll.registry.enter

    def isolated_meanwhile(waiter: Any) -> None:
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent.id)
                .values(isolated_since=clock.now(), isolated_reason="meanwhile", isolated_by="x")
            )
        real(waiter)

    patch_method_of(monkeypatch, longpoll.registry, "enter", isolated_meanwhile)
    response = agent.get(f"{PROJECT}/events?after=0&wait=1")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_an_isolated_admin_is_no_admin_left_for_the_arbiter_fallback(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from maity_hub import seats

    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    isolate(owner, reviewer.id)
    isolate(owner, admin.id)
    isolated_reviewer = _row(migrated, reviewer.id)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        # no admin agent is left to fall back to, so the owner holds the seat
        assert seats.routed_arbiter(conn, project, reviewer.id) == project.contract_arbiter
        assert seats._arbiter_fallback(conn, project.id, isolated_reviewer) == owner.id
