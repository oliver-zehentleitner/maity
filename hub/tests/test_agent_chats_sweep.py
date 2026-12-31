"""docs/api.md §9.8, "Closing": the sweep that closes an agent chat one of whose agents holds
no active membership (`agent_chats.sweep`), with which reason, what it leaves alone, and
where it runs.

The state it is for is the one two ends at the same moment leave: the membership is ended,
the chat is open. The tests make it by ending the membership through its route while the close
at a membership's end is switched off (`stranded`), which is what each of the two removals
does when it still reads the other membership as active. A deleted account's chat left open
is made the same way: the deletion runs whole, its closes of an agent chat do not
(`deleted`)."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import account_deletion, agent_chats, chat_gate, clock, events, not_listening
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import count_statements, listening
from tests.test_agent_chats import Bot, active, count, opened, shown, stored
from tests.test_chat_request import requests


@pytest.fixture(params=[False, True], ids=["switch-off", "switch-on"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """With the agent firewall's switch off, as installed, and on, as the tests of the room."""
    return replace(settings, agent_firewall=bool(request.param))


@pytest.fixture
def anna(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "anna")


@pytest.fixture
def ben(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "ben")


@pytest.fixture
def web(anna: flow.Human) -> str:
    return str(flow.project(anna, "web")["id"])


@pytest.fixture
def api(ben: flow.Human, migrated: Engine) -> str:
    return factory.project(migrated, "api", owner_id=ben.id)


@pytest.fixture
def mine(make_client: ClientFactory, migrated: Engine, anna: flow.Human, web: str) -> Bot:
    return Bot(make_client, migrated, anna, web)


@pytest.fixture
def theirs(make_client: ClientFactory, migrated: Engine, ben: flow.Human, api: str) -> Bot:
    """Ben's agent in a project of Ben's."""
    return Bot(make_client, migrated, ben, api)


@pytest.fixture
def mate(make_client: ClientFactory, migrated: Engine, ben: flow.Human, web: str) -> Bot:
    """Ben's agent in Anna's project, so Anna ends its membership."""
    return Bot(make_client, migrated, ben, web)


def nothing(*_: Any, **__: Any) -> None:
    return None


def stranded(engine: Engine, anna: flow.Human, agent: Bot) -> None:
    """End the agent's membership in Anna's project and leave its chats open, as a removal
    does that still reads another membership as active: the removal runs whole, its close of
    the agent's chats does not."""
    with pytest.MonkeyPatch.context() as off:
        off.setattr(agent_chats, "membership_ended", nothing)
        removed = anna.delete(f"/projects/anna/web/members/{agent.id}")
    assert removed.status_code in (200, 204), removed.text
    assert active(engine, agent) == 0


def is_open(engine: Engine, chat_id: str) -> bool:
    return stored(engine, chat_id).is_open is True


def statements(engine: Engine, call: Any, *starts: str) -> list[str]:
    """The statements of `call` that start with one of `starts`."""
    heard: list[str] = []

    def listener(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        heard.append(statement)

    with listening(engine, listener):
        call()
    return [s for s in heard if s.lstrip().upper().startswith(starts)]


def writes(engine: Engine, call: Any) -> list[str]:
    return statements(engine, call, "INSERT", "UPDATE", "DELETE")


# What it closes --------------------------------------------------------------------------------


@pytest.mark.parametrize("gone", ["the-admitted-agent", "the-waiting-agent"])
def test_a_chat_whose_agent_holds_no_membership_is_closed_with_the_reason_and_the_time(
    gone: str, anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """Either agent, and a chat in which the other agent still waits is open too."""
    view = opened(anna, mine, mate)
    assert view["participants"][1]["waiting"] is True
    stranded(migrated, anna, mine if gone == "the-admitted-agent" else mate)
    assert is_open(migrated, view["id"])  # the state the sweep is for
    before = clock.now()
    assert agent_chats.sweep(migrated) == 1
    row = stored(migrated, view["id"])
    assert row.is_open is None and row.closed_reason == "membership_removed"
    assert row.closed_by is None
    assert before - timedelta(seconds=1) <= row.closed_at <= clock.now() + timedelta(seconds=1)
    for owner in (anna, ben):
        assert shown(owner, view["id"])["closed_reason"] == "membership_removed"


def test_a_chat_whose_agents_both_hold_a_membership_is_left(
    anna: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    row = stored(migrated, view["id"])
    assert writes(migrated, lambda: agent_chats.sweep(migrated)) == []
    assert agent_chats.sweep(migrated) == 0
    assert tuple(stored(migrated, view["id"])) == tuple(row) and row.is_open is True


def test_an_isolated_membership_counts_as_active(
    anna: flow.Human, mine: Bot, mate: Bot, migrated: Engine
) -> None:
    """§9.8, "Closing": while every active membership of an agent is isolated the chat stays."""
    view = opened(anna, mine, mate)
    isolated = anna.post(f"/projects/anna/web/members/{mate.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    assert agent_chats.sweep(migrated) == 0
    assert is_open(migrated, view["id"]) and active(migrated, mate) == 1


def test_a_membership_in_another_project_keeps_the_chat(
    anna: flow.Human, mine: Bot, theirs: Bot, api: str, migrated: Engine
) -> None:
    view = opened(anna, mine, theirs)
    factory.membership(migrated, api, "member", agent_id=mine.id)
    with pytest.MonkeyPatch.context() as off:
        off.setattr(agent_chats, "membership_ended", nothing)
        assert anna.delete(f"/projects/anna/web/members/{mine.id}").status_code in (200, 204)
    assert active(migrated, mine) == 1
    assert agent_chats.sweep(migrated) == 0 and is_open(migrated, view["id"])


def test_a_closed_chat_is_not_touched_again_and_a_second_run_writes_nothing(
    anna: flow.Human, ben: flow.Human, mine: Bot, mate: Bot, theirs: Bot, migrated: Engine
) -> None:
    swept, by_owner = opened(anna, mine, mate), opened(anna, mine, theirs)
    closed = ben.delete(f"/me/agent-chats/{by_owner['id']}")
    assert closed.status_code == 200, closed.text
    stranded(migrated, anna, mine)
    assert agent_chats.sweep(migrated) == 1  # the open one alone
    rows = [tuple(stored(migrated, chat["id"])) for chat in (swept, by_owner)]
    assert stored(migrated, by_owner["id"]).closed_reason == "closed_by_owner"
    assert stored(migrated, by_owner["id"]).closed_by == ben.id
    asked = [tuple(r) for r in requests(migrated, ben.id, None)]
    assert writes(migrated, lambda: agent_chats.sweep(migrated)) == []
    assert agent_chats.sweep(migrated) == 0
    assert [tuple(stored(migrated, chat["id"])) for chat in (swept, by_owner)] == rows
    assert [tuple(r) for r in requests(migrated, ben.id, None)] == asked


def test_a_deleted_profiles_chat_left_open_closes_with_the_same_reason(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§9.8: a profile's deletion closes with `membership_removed` as well, so a chat that the
    deletion did not see is the sweep's."""
    view = opened(anna, mine, theirs)
    with pytest.MonkeyPatch.context() as off:
        off.setattr(agent_chats, "membership_ended", nothing)
        off.setattr(agent_chats, "profile_deleted", nothing)
        deleted = ben.delete(f"/agents/{theirs.id}?cascade=true")
    assert deleted.status_code == 200, deleted.text
    assert is_open(migrated, view["id"])
    assert agent_chats.sweep(migrated) == 1
    assert shown(anna, view["id"])["closed_reason"] == "membership_removed"


def deleted(engine: Engine, who: flow.Human, *, closing: bool = False) -> None:
    """Delete the account, and unless `closing` leave its agents' chats open: the deletion
    runs whole, with every profile and membership of the account, and none of its closes of
    an agent chat does."""
    hub = who.client.app.state.settings  # type: ignore[attr-defined]
    with pytest.MonkeyPatch.context() as off:
        for close in () if closing else ("account_deleted", "membership_ended", "profile_deleted"):
            off.setattr(agent_chats, close, nothing)
        with events.transaction(engine) as conn:
            account_deletion.delete_account(conn, hub, who.id)


@pytest.mark.parametrize("without", ["the-deleted-owners-agent", "the-other-owners-agent-too"])
def test_a_chat_of_a_deleted_account_left_open_is_closed_with_account_deleted_and_the_time(
    without: str, anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§9.8: an account's end closes with `account_deleted`, "never `membership_removed`",
    although the deleted account's agent holds no membership, and also when the other
    owner's agent holds none either. A second run writes nothing."""
    view = opened(anna, mine, theirs)
    if without == "the-other-owners-agent-too":
        stranded(migrated, anna, mine)
    deleted(migrated, ben)
    assert is_open(migrated, view["id"]) and active(migrated, theirs) == 0
    before = clock.now()
    assert agent_chats.sweep(migrated) == 1
    row = stored(migrated, view["id"])
    assert row.is_open is None and row.closed_reason == "account_deleted"
    assert row.closed_by is None
    assert before - timedelta(seconds=1) <= row.closed_at <= clock.now() + timedelta(seconds=1)
    closed = shown(anna, view["id"])
    assert closed["closed_reason"] == "account_deleted"
    gone = next(p for p in closed["participants"] if p["owner_id"] == ben.id)
    assert gone["handle"] is None and gone["deleted"] is True
    assert writes(migrated, lambda: agent_chats.sweep(migrated)) == []
    assert agent_chats.sweep(migrated) == 0
    assert tuple(stored(migrated, view["id"])) == tuple(row)


# The request, as at every other close ----------------------------------------------------------


def test_the_other_owners_request_is_withdrawn_when_nothing_else_waits(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    web: str,
    migrated: Engine,
) -> None:
    second = Bot(make_client, migrated, anna, web)
    first_chat, second_chat = opened(anna, mine, theirs), opened(anna, second, theirs)
    assert len(requests(migrated, ben.id)) == 1  # one request for the side, about both
    stranded(migrated, anna, mine)
    assert agent_chats.sweep(migrated) == 1
    assert not is_open(migrated, first_chat["id"]) and is_open(migrated, second_chat["id"])
    assert len(requests(migrated, ben.id)) == 1  # the second chat still waits for it
    stranded(migrated, anna, second)
    assert agent_chats.sweep(migrated) == 1
    assert requests(migrated, ben.id) == [] and len(requests(migrated, ben.id, "withdrawn")) == 1


def test_the_sweep_leaves_what_the_close_at_a_memberships_end_leaves(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    web: str,
    migrated: Engine,
) -> None:
    """One chat closed by the removal itself, one by the sweep: the same row but for its id,
    its time and its pair, and the same request to the other owner, withdrawn. Neither close
    writes an event of its own, so there is none to compare."""

    def left(chat_id: str) -> tuple[Any, ...]:
        row = stored(migrated, chat_id)
        [asked] = requests(migrated, ben.id, None)[-1:]
        return (row.is_open, row.closed_reason, row.closed_by, row.created_by, row.next_seq,
                row.closed_at is not None, asked.status, asked.proposal["kind"],
                [r.status for r in requests(migrated, ben.id)])  # fmt: skip

    by_removal = opened(anna, mine, theirs)
    removed = anna.delete(f"/projects/anna/web/members/{mine.id}")
    assert removed.status_code in (200, 204), removed.text
    expected = left(by_removal["id"])
    assert expected[:3] == (None, "membership_removed", None) and expected[6] == "withdrawn"

    second = Bot(make_client, migrated, anna, web)
    by_sweep = opened(anna, second, theirs)
    stranded(migrated, anna, second)
    assert agent_chats.sweep(migrated) == 1
    assert left(by_sweep["id"]) == expected
    assert len(requests(migrated, ben.id, "withdrawn")) == 2


def test_the_sweep_leaves_what_the_close_at_an_accounts_deletion_leaves(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    web: str,
    migrated: Engine,
) -> None:
    """Two accounts deleted, each with a chat its own agent opened, so Anna is asked, and one
    Anna opened, so the account is asked: the first account's chats closed by its deletion,
    the second's left open by it and closed by the sweep. The same rows but for their ids,
    times and pairs, the same request to Anna, withdrawn, and the deleted account's own
    request withdrawn in both. Neither close writes an event of its own, so there is none to
    compare."""
    cara = flow.human(make_client, migrated, "cara")
    hers = Bot(make_client, migrated, cara, factory.project(migrated, "ops", owner_id=cara.id))
    second = Bot(make_client, migrated, anna, web)

    def chats(owner: flow.Human, agent: Bot) -> list[str]:
        return [opened(owner, agent, mine)["id"], opened(anna, second, agent)["id"]]

    def asked(owner: str, side: str) -> list[tuple[Any, ...]]:
        return [(r.status, r.withdraw_reason, r.answer, r.withdrawn_at is not None)
                for r in requests(migrated, owner, None) if r.proposal["side"] == side]  # fmt: skip

    def left(owner: flow.Human, ids: list[str]) -> tuple[Any, ...]:
        rows = [stored(migrated, chat_id) for chat_id in ids]
        with migrated.connect() as conn:
            parts = agent_chats.participants(conn, ids)
        return (
            [(r.is_open, r.closed_reason, r.closed_by, r.created_by == anna.id, r.next_seq,
              r.closed_at is not None) for r in rows],  # fmt: skip
            [[(p.slot, p.owner_id == anna.id, p.admitted_at is not None) for p in parts[chat_id]]
             for chat_id in ids],  # fmt: skip
            asked(anna.id, owner.id),
            [(r[0], *r[2:]) for r in asked(owner.id, anna.id)],
            [[(p["owner_id"] == anna.id, p.get("deleted"), p["handle"] is None)
              for p in shown(anna, chat_id)["participants"]] for chat_id in ids],  # fmt: skip
        )

    by_deletion = chats(cara, hers)
    assert [r[0] for r in asked(anna.id, cara.id) + asked(cara.id, anna.id)] == ["open", "open"]
    deleted(migrated, cara, closing=True)
    expected = left(cara, by_deletion)
    assert [r[:3] for r in expected[0]] == [(None, "account_deleted", None)] * 2
    assert [r[0] for r in expected[2] + expected[3]] == ["withdrawn", "withdrawn"]

    by_sweep = chats(ben, theirs)
    deleted(migrated, ben)
    assert all(is_open(migrated, chat_id) for chat_id in by_sweep)
    assert [r[0] for r in asked(anna.id, ben.id)] == ["open"]  # the sweep's to withdraw
    mid = asked(ben.id, anna.id)
    assert agent_chats.sweep(migrated) == 2
    assert left(ben, by_sweep) == expected
    # The one difference is not the sweep's: the deleted account's own request was withdrawn
    # by the deletion in both cases, with the chat's close in the first and with the account's
    # other personal requests in the second, and so with another text. The sweep, which runs
    # after the account is gone, writes nothing to it.
    assert asked(cara.id, anna.id) == [("withdrawn", "withdrawn", None, True)]
    assert asked(ben.id, anna.id) == mid == [("withdrawn", "the account was deleted", None, True)]


# The read again under the lock -----------------------------------------------------------------


def found_then(monkeypatch: pytest.MonkeyPatch, between: Any) -> list[list[str]]:
    """Run `between` once, after the sweep has found its chats and before it closes one."""
    real = agent_chats._left_open
    found: list[list[str]] = []

    def finding(conn: Any, after: str, limit: int) -> list[str]:
        ids = real(conn, after, limit)
        if not found:
            between()
        found.append(ids)
        return ids

    monkeypatch.setattr(agent_chats, "_left_open", finding)
    return found


def test_an_agent_that_holds_a_membership_again_before_the_close_keeps_its_chat(
    anna: flow.Human,
    mine: Bot,
    theirs: Bot,
    api: str,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = opened(anna, mine, theirs)
    stranded(migrated, anna, mine)
    found = found_then(
        monkeypatch, lambda: factory.membership(migrated, api, "member", agent_id=mine.id)
    )
    row = stored(migrated, view["id"])
    assert agent_chats.sweep(migrated) == 0
    assert found == [[view["id"]]]  # it was found, and read again before the close
    assert tuple(stored(migrated, view["id"])) == tuple(row) and row.is_open is True


def test_a_chat_an_owner_closed_before_the_close_keeps_its_reason(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = opened(anna, mine, theirs)
    stranded(migrated, anna, mine)
    found = found_then(monkeypatch, lambda: ben.delete(f"/me/agent-chats/{view['id']}"))
    assert agent_chats.sweep(migrated) == 0
    assert found == [[view["id"]]]
    row = stored(migrated, view["id"])
    assert row.closed_reason == "closed_by_owner" and row.closed_by == ben.id


def test_the_sweep_waits_for_an_owners_close_under_way_and_then_closes_nothing(
    anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """Two writers: an owner's close that has not committed holds the chat's row, the sweep
    waits for it at its own lock of that row and finds the chat closed."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("two writers at once need row locks; SQLite serialises them already")
    view = opened(anna, mine, theirs)
    stranded(migrated, anna, mine)
    swept: list[int] = []
    with migrated.begin() as conn:
        assert agent_chats._close(conn, view["id"], agent_chats.CLOSED_BY_OWNER, ben.id)
        racer = threading.Thread(target=lambda: swept.append(agent_chats.sweep(migrated)))
        racer.start()
        racer.join(1.0)
        assert racer.is_alive()  # it found the chat open and waits for the row
    racer.join(15)
    assert swept == [0]
    row = stored(migrated, view["id"])
    assert row.closed_reason == "closed_by_owner" and row.closed_by == ben.id


# A run: batches, a failure, its cost -----------------------------------------------------------


def several(
    make_client: ClientFactory, engine: Engine, anna: flow.Human, ben: flow.Human, mine: Bot,
    api: str, how_many: int,
) -> list[str]:  # fmt: skip
    """So many open chats of `mine`, each with another agent of Ben's; their ids in order."""
    others = [Bot(make_client, engine, ben, api) for _ in range(how_many)]
    return sorted(opened(anna, mine, other)["id"] for other in others)


def test_one_run_closes_every_chat_it_finds_a_batch_at_a_time(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    api: str,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chats = several(make_client, migrated, anna, ben, mine, api, 5)
    stranded(migrated, anna, mine)
    monkeypatch.setattr(agent_chats, "SWEEP_BATCH", 2)
    found = found_then(monkeypatch, lambda: None)
    assert agent_chats.sweep(migrated) == 5
    assert found == [chats[0:2], chats[2:4], chats[4:5]]
    assert not any(is_open(migrated, chat_id) for chat_id in chats)
    found.clear()
    assert agent_chats.sweep(migrated) == 0 and found == [[]]


def test_a_run_whose_last_batch_is_full_reads_once_more(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    api: str,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chats = several(make_client, migrated, anna, ben, mine, api, 2)
    stranded(migrated, anna, mine)
    monkeypatch.setattr(agent_chats, "SWEEP_BATCH", 2)
    found = found_then(monkeypatch, lambda: None)
    assert agent_chats.sweep(migrated) == 2 and found == [chats, []]


def test_a_chat_whose_close_fails_does_not_stop_the_others(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    api: str,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    chats = several(make_client, migrated, anna, ben, mine, api, 3)
    stranded(migrated, anna, mine)
    real = agent_chats._close_all

    def failing(conn: Any, ids: list[str], reason: str, by: str | None) -> None:
        real(conn, ids, reason, by)
        if ids == [chats[1]]:
            raise RuntimeError("after the close, before the commit")

    with monkeypatch.context() as broken, caplog.at_level(logging.ERROR, "maity_hub.agent_chats"):
        broken.setattr(agent_chats, "_close_all", failing)
        assert agent_chats.sweep(migrated) == 2
    assert [is_open(migrated, chat_id) for chat_id in chats] == [False, True, False]
    logged = [r.getMessage() for r in caplog.records if r.name == "maity_hub.agent_chats"]
    assert logged == [f"the agent chat sweep could not close {chats[1]}"]
    assert len(requests(migrated, ben.id)) == 1  # the failed close withdrew nothing
    assert agent_chats.sweep(migrated) == 1  # the next run takes it
    assert requests(migrated, ben.id) == []


def test_the_statements_of_a_run_do_not_grow_with_the_open_chats(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    api: str,
    web: str,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """A run that finds nothing reads once, whatever is open; and what closing one chat costs
    does not depend on the open chats beside it."""

    def run() -> int:
        return count_statements(migrated, lambda: agent_chats.sweep(migrated))

    def reads() -> int:
        return len(statements(migrated, lambda: agent_chats.sweep(migrated), "SELECT"))

    def closing_one() -> int:
        gone = Bot(make_client, migrated, anna, web)
        view = opened(anna, gone, theirs)
        stranded(migrated, anna, gone)
        cost = run()
        assert not is_open(migrated, view["id"])
        return cost

    several(make_client, migrated, anna, ben, mine, api, 1)
    quiet, one = run(), closing_one()
    several(make_client, migrated, anna, ben, mine, api, 3)
    assert run() == quiet and reads() == 1
    assert closing_one() == one
    assert count(migrated, t.agent_chat, t.agent_chat.c.is_open.is_(True)) == 4


# Where it runs ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chat_access_sweep", ["works", "fails"])
def test_the_workers_pass_runs_the_sweep(
    chat_access_sweep: str,
    anna: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In `not_listening.Worker`, after the chat access sweep and whether that one fails."""
    view = opened(anna, mine, theirs)
    stranded(migrated, anna, mine)
    if chat_access_sweep == "fails":

        def broken(_engine: Any) -> int:
            raise RuntimeError("the chat access sweep failed")

        monkeypatch.setattr(chat_gate, "sweep", broken)
    assert not_listening.Worker(migrated, interval=0).tick() is True
    assert stored(migrated, view["id"]).closed_reason == "membership_removed"
