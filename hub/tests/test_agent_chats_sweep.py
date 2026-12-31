"""docs/api.md §9.8, "Closing": the sweep that closes an agent chat one of whose agents holds
no active membership (`agent_chats.sweep`), with which reason, what it leaves alone, and
where it runs; and the removal of a chat both of whose owners' accounts are deleted, as the
second deletion does (§2.9): an open one by that sweep, a closed one by the pass of its own
that the worker asks for once an hour (`agent_chats.remove_of_two_deleted`).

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
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, text

from maity_hub import account_deletion, agent_chats, chat_gate, clock, events, not_listening
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.ids import new_id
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
    """The writes of `call`, but for the row of a worker's claim, which only PostgreSQL
    writes (`worker_runs`)."""
    written = statements(engine, call, "INSERT", "UPDATE", "DELETE")
    return [s for s in written if "worker_run" not in s]


REMOVAL = "agent-chats-removal"  # the claim of the hourly pass


def swept(engine: Engine) -> int:
    """One pass with the hourly removal due: the sweep, then the removal under its claim with
    no interval to wait for, the two the worker's tick runs. How many chats both closed or
    removed."""
    closed = agent_chats.sweep(engine)
    removed = agent_chats.remove_of_two_deleted(engine, 0.0)
    assert removed is not None  # no other pod holds the pass
    return closed + removed


class Passes:
    """The worker's passes by a clock the test sets: the worker reads the time of its hourly
    removal from `time.monotonic`, which is `now` here, and `later` lets that time go by, on
    the database's clock too where the claim compares it (PostgreSQL). `tick` runs one pass
    and returns the reads for two deleted accounts it made."""

    def __init__(self, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
        self.engine, self.now = engine, 1000.0
        self._reads: list[list[str]] = []
        monkeypatch.setattr(not_listening, "time", SimpleNamespace(monotonic=lambda: self.now))
        real = agent_chats._of_two_deleted

        def finding(conn: Any, after: str, limit: int) -> list[str]:
            ids = real(conn, after, limit)
            self._reads.append(ids)
            return ids

        monkeypatch.setattr(agent_chats, "_of_two_deleted", finding)
        self.worker = not_listening.Worker(engine, interval=0)

    def tick(self) -> list[list[str]]:
        self._reads.clear()
        assert self.worker.tick() is True
        return list(self._reads)

    def later(self, seconds: float) -> None:
        self.now += seconds
        if self.engine.dialect.name == "postgresql":
            with self.engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE worker_run"
                        " SET started_at = started_at - make_interval(secs => :s)"
                        " WHERE name = :n"
                    ),
                    {"s": seconds, "n": REMOVAL},
                )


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


# Two deleted accounts: the chat is removed -----------------------------------------------------

CHAT_TABLES = (t.agent_chat_message, t.agent_chat_read, t.agent_chat_participant, t.agent_chat)


def rows_of(engine: Engine, chat_id: str) -> list[int]:
    """How many rows each of the agent chats' tables keeps for the chat, its own last."""
    keys = [table.c["id" if table is t.agent_chat else "conversation_id"] for table in CHAT_TABLES]
    return [count(engine, key.table, key == chat_id) for key in keys]


def written_in(engine: Engine, chat_id: str, author: Bot, recipient: Bot) -> None:
    """A delivered message and the recipient's read mark, as rows: no route posts yet."""
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_chat_message).values(
                id=new_id("agent_message"), conversation_id=chat_id, seq=1, author_id=author.id,
                recipient_id=recipient.id, body="x", sent_at=now, state="delivered",
                delivery_at=now, delivered_at=now,
            )  # fmt: skip
        )
        conn.execute(
            insert(t.agent_chat_read).values(
                agent_id=recipient.id, conversation_id=chat_id, last_seq=1
            )
        )


def closed_by_one_deletion_only(engine: Engine, first: flow.Human, second: flow.Human) -> None:
    """Both accounts deleted, their chats closed by the first deletion and not removed by the
    second: what two deletions at the same moment leave, each of which closes the chat while
    it still reads the other account as it was (the two at once:
    `test_two_deletions_at_the_same_moment_leave_a_closed_chat_and_the_sweep_removes_it`)."""
    deleted(engine, first, closing=True)
    deleted(engine, second)


def test_an_open_chat_of_two_deleted_accounts_is_removed_as_the_second_deletion_removes_it(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Two pairs of accounts, each with a chat the first owner opened, so the second is
    asked: one pair deleted with the deletion's own closes, the second deletion removing the
    chat (§2.9), the other pair's chat left open by both deletions and removed by the sweep.
    The same is left: no row of the chat in any table, and the request to the second owner
    withdrawn. The one difference is not the sweep's, and it was accepted (the lead's ruling
    of 2026-12-31): the request was withdrawn by the deletion in both cases, with the chat's
    close in the first and with the account's other personal requests in the second, and so
    with another text. A second run writes nothing."""
    cara, dora = (flow.human(make_client, migrated, name) for name in ("cara", "dora"))
    hers = Bot(make_client, migrated, cara, factory.project(migrated, "ops", owner_id=cara.id))
    its = Bot(make_client, migrated, dora, factory.project(migrated, "lab", owner_id=dora.id))

    def asked(owner: flow.Human, side: flow.Human) -> list[tuple[Any, ...]]:
        rows = [r for r in requests(migrated, owner.id, None) if r.proposal["side"] == side.id]
        return [(r.status, r.withdraw_reason, r.answer, r.withdrawn_at is not None) for r in rows]

    def left(chat_id: str, first: flow.Human, second: flow.Human) -> tuple[Any, ...]:
        return (rows_of(migrated, chat_id), asked(first, second),
                [(r[0], *r[2:]) for r in asked(second, first)])  # fmt: skip

    by_deletion = opened(cara, hers, its)["id"]
    deleted(migrated, cara, closing=True)
    assert stored(migrated, by_deletion).closed_reason == "account_deleted"  # closed and kept
    written_in(migrated, by_deletion, hers, its)
    assert rows_of(migrated, by_deletion) == [1, 1, 2, 1]
    deleted(migrated, dora, closing=True)
    expected = left(by_deletion, cara, dora)
    assert expected == ([0, 0, 0, 0], [], [("withdrawn", None, True)])

    by_sweep = opened(anna, mine, theirs)["id"]
    deleted(migrated, anna)
    deleted(migrated, ben)
    assert is_open(migrated, by_sweep)  # neither deletion closed or removed it
    written_in(migrated, by_sweep, mine, theirs)
    assert rows_of(migrated, by_sweep) == [1, 1, 2, 1]
    assert agent_chats.sweep(migrated) == 1  # the sweep alone: no hourly removal ran
    assert left(by_sweep, anna, ben) == expected
    assert [r[1] for r in asked(dora, cara)] == ["withdrawn"]
    assert [r[1] for r in asked(ben, anna)] == ["the account was deleted"]
    assert all(count(migrated, table) == 0 for table in CHAT_TABLES)
    assert writes(migrated, lambda: agent_chats.sweep(migrated)) == []
    assert agent_chats.sweep(migrated) == 0


def test_a_closed_chat_of_two_deleted_accounts_is_removed_and_no_other_closed_chat_is_touched(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """The chat two deletions at the same moment leave: closed with `account_deleted`, both
    accounts deleted, kept. The sweep leaves it, and the hourly removal removes it with its
    messages and read marks; a closed chat one of whose owners is deleted and one of two live
    owners stay as they are. A second run writes nothing."""
    cara, dora = (flow.human(make_client, migrated, name) for name in ("cara", "dora"))
    hers = Bot(make_client, migrated, cara, factory.project(migrated, "ops", owner_id=cara.id))
    its = Bot(make_client, migrated, dora, factory.project(migrated, "lab", owner_id=dora.id))
    of_live_owners, of_one_deleted = opened(cara, hers, its)["id"], opened(cara, hers, mine)["id"]
    assert dora.delete(f"/me/agent-chats/{of_live_owners}").status_code == 200
    chat = opened(anna, mine, theirs)["id"]
    closed_by_one_deletion_only(migrated, anna, ben)
    row = stored(migrated, chat)
    assert row.is_open is None and row.closed_reason == "account_deleted"  # closed, and kept
    written_in(migrated, chat, mine, theirs)
    assert rows_of(migrated, chat) == [1, 1, 2, 1]
    kept = [tuple(stored(migrated, chat_id)) for chat_id in (of_live_owners, of_one_deleted)]
    assert [r[5] for r in kept] == [None, None]  # both closed
    with migrated.connect() as conn:  # the sweep's read finds the one chat and no other
        assert agent_chats._of_two_deleted(conn, "", 100) == [chat]

    assert agent_chats.sweep(migrated) == 0 and rows_of(migrated, chat) == [1, 1, 2, 1]
    assert swept(migrated) == 1
    assert rows_of(migrated, chat) == [0, 0, 0, 0]
    for chat_id, before in zip((of_live_owners, of_one_deleted), kept, strict=True):
        assert tuple(stored(migrated, chat_id)) == before
        assert rows_of(migrated, chat_id) == [0, 0, 2, 1]
    assert writes(migrated, lambda: swept(migrated)) == []
    assert swept(migrated) == 0


@pytest.mark.parametrize("closed_by", ["the-deletion", "an-owner-before-it"])
def test_a_closed_chat_one_of_whose_owners_is_deleted_is_left_as_it_is(
    closed_by: str, anna: flow.Human, ben: flow.Human, mine: Bot, theirs: Bot, migrated: Engine
) -> None:
    """§2.9: the chat is kept for the other owner, who still reads it."""
    chat = opened(anna, mine, theirs)["id"]
    if closed_by == "an-owner-before-it":
        assert anna.delete(f"/me/agent-chats/{chat}").status_code == 200
    deleted(migrated, ben, closing=True)
    row = stored(migrated, chat)
    reason = "account_deleted" if closed_by == "the-deletion" else "closed_by_owner"
    assert row.is_open is None and row.closed_reason == reason
    asked = [tuple(r) for r in requests(migrated, ben.id, None)]
    assert writes(migrated, lambda: swept(migrated)) == []
    assert swept(migrated) == 0
    assert tuple(stored(migrated, chat)) == tuple(row)
    assert rows_of(migrated, chat) == [0, 0, 2, 1]
    assert [tuple(r) for r in requests(migrated, ben.id, None)] == asked
    assert shown(anna, chat)["closed_reason"] == reason
    with migrated.connect() as conn:  # and the sweep's read does not find it at all
        assert agent_chats._of_two_deleted(conn, "", 100) == []


def test_a_chat_removed_before_the_sweep_reaches_it_is_left_without_an_error(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Found among the chats of two deleted accounts, gone when its transaction reads it."""
    chat = opened(anna, mine, theirs)["id"]
    closed_by_one_deletion_only(migrated, anna, ben)
    real = agent_chats._of_two_deleted
    found: list[list[str]] = []

    def finding(conn: Any, after: str, limit: int) -> list[str]:
        ids = real(conn, after, limit)
        found.append(ids)
        with events.transaction(migrated) as other:
            agent_chats._remove(other, ids)
        return ids

    monkeypatch.setattr(agent_chats, "_of_two_deleted", finding)
    with caplog.at_level(logging.ERROR, "maity_hub.agent_chats"):
        assert swept(migrated) == 0
    assert found == [[chat]] and rows_of(migrated, chat) == [0, 0, 0, 0]
    assert [r for r in caplog.records if r.name == "maity_hub.agent_chats"] == []


def test_the_chats_of_two_deleted_accounts_are_removed_a_batch_at_a_time_and_a_failure_is_logged(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    api: str,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    chats = several(make_client, migrated, anna, ben, mine, api, 5)
    closed_by_one_deletion_only(migrated, anna, ben)
    monkeypatch.setattr(agent_chats, "SWEEP_BATCH", 2)
    real = agent_chats._remove

    def failing(conn: Any, ids: list[str]) -> None:
        real(conn, ids)
        if ids == [chats[1]]:
            raise RuntimeError("after the removal, before the commit")

    with monkeypatch.context() as broken, caplog.at_level(logging.ERROR, "maity_hub.agent_chats"):
        broken.setattr(agent_chats, "_remove", failing)
        assert swept(migrated) == 4
    logged = [r.getMessage() for r in caplog.records if r.name == "maity_hub.agent_chats"]
    assert logged == [f"the agent chat sweep could not remove {chats[1]}"]
    assert [rows_of(migrated, chat_id)[3] for chat_id in chats] == [0, 1, 0, 0, 0]
    assert swept(migrated) == 1  # the next removal takes it
    assert count(migrated, t.agent_chat) == 0 and count(migrated, t.agent_chat_participant) == 0


def test_two_deletions_at_the_same_moment_leave_a_closed_chat_and_the_sweep_removes_it(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two writers, forced to meet: each deletion has read the other account as it was and
    stands before its closes (`_close_all`) when the other gets there. Then one closes the
    chat and commits, the other finds it closed and removes nothing, since it read the other
    owner as not deleted: the chat is closed with `account_deleted`, both accounts are
    deleted, and it is kept. The sweep's hourly removal removes it, made due here. Skipped on
    SQLite, which has one writer."""
    from tests.concurrency import FINISH_WITHIN, meet

    meeting = meet(monkeypatch, agent_chats, "_close_all", before=True, engine=migrated)
    chat = opened(anna, mine, theirs)["id"]
    hub = anna.client.app.state.settings  # type: ignore[attr-defined]
    failed: list[BaseException] = []

    def deleting(who: flow.Human) -> None:
        try:
            with events.transaction(migrated) as conn:
                account_deletion.delete_account(conn, hub, who.id)
        except BaseException as error:  # shown below, in the test's own thread
            failed.append(error)

    racers = [threading.Thread(target=deleting, args=(who,), daemon=True) for who in (anna, ben)]
    for racer in racers:
        racer.start()
    for racer in racers:
        racer.join(3 * FINISH_WITHIN)
    assert failed == [] and not any(racer.is_alive() for racer in racers)
    meeting.check()
    row = stored(migrated, chat)
    assert row.is_open is None and row.closed_reason == "account_deleted"  # closed, and kept
    assert rows_of(migrated, chat) == [0, 0, 2, 1]
    gone = (t.human.c.id.in_([anna.id, ben.id]), t.human.c.deleted_at.is_not(None))
    assert count(migrated, t.human, *gone) == 2

    assert agent_chats.sweep(migrated) == 0  # closed: not the minute's sweep's
    assert rows_of(migrated, chat) == [0, 0, 2, 1]
    assert agent_chats.remove_of_two_deleted(migrated, 0.0) == 1  # the hourly removal, due
    assert rows_of(migrated, chat) == [0, 0, 0, 0]
    assert writes(migrated, lambda: swept(migrated)) == []
    assert swept(migrated) == 0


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
    """A run that finds nothing reads once, the open chats, whatever is open and whatever has
    closed; with the hourly removal due it reads once more, the chats of two deleted
    accounts: two reads, beside the writes of the claim's own row on PostgreSQL. And what
    closing one chat costs does not depend on the chats beside it. The closed chats of live
    owners are not touched."""

    def run() -> int:
        return count_statements(migrated, lambda: agent_chats.sweep(migrated))

    def reads() -> int:
        return len(statements(migrated, lambda: agent_chats.sweep(migrated), "SELECT"))

    def due() -> int:
        """The reads of a pass with the removal due."""
        return len(statements(migrated, lambda: swept(migrated), "SELECT"))

    def closing_one() -> int:
        gone = Bot(make_client, migrated, anna, web)
        view = opened(anna, gone, theirs)
        stranded(migrated, anna, gone)
        cost = run()
        assert not is_open(migrated, view["id"])
        return cost

    def closed_ones(how_many: int) -> list[str]:
        chats = several(make_client, migrated, anna, ben, mine, api, how_many)
        assert all(ben.delete(f"/me/agent-chats/{c}").status_code == 200 for c in chats)
        return chats

    several(make_client, migrated, anna, ben, mine, api, 1)
    closed = closed_ones(1)
    quiet, one = run(), closing_one()
    assert reads() == 1 and due() == 2
    several(make_client, migrated, anna, ben, mine, api, 3)
    closed += closed_ones(4)
    rows = [tuple(stored(migrated, chat_id)) for chat_id in closed]
    assert run() == quiet and reads() == 1 and due() == 2
    assert closing_one() == one
    assert count(migrated, t.agent_chat, t.agent_chat.c.is_open.is_(True)) == 4
    assert [tuple(stored(migrated, chat_id)) for chat_id in closed] == rows


def test_the_read_of_the_open_chats_goes_through_their_index(migrated: Engine) -> None:
    """The plan, not only the rows: the open chats after an id come from `ix_agent_chat_open`,
    not from a read of `agent_chat` whole (SQLite's plan; the index is in the schema for every
    database). The read of the chats of two deleted accounts has no such test: on SQLite it
    was seen to walk the participants and leave `ix_human_deleted_at` aside
    (hub/context/chat-access.md, "Two indexes for the agent chat sweep's reads")."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("the plan check reads SQLite's EXPLAIN QUERY PLAN")
    heard: list[tuple[str, Any]] = []

    def listener(conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        heard.append((statement, parameters))

    with listening(migrated, listener), migrated.connect() as conn:
        assert agent_chats._left_open(conn, "", agent_chats.SWEEP_BATCH) == []
    [(statement, parameters)] = [h for h in heard if h[0].lstrip().upper().startswith("SELECT")]
    with migrated.connect() as conn:
        rows = conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters).all()
    plan = [str(row[-1]) for row in rows]
    [chats] = [line for line in plan if " agent_chat " in line]
    assert chats.startswith("SEARCH") and "ix_agent_chat_open (is_open=? AND id>?)" in chats, plan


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


# The hourly removal: when the worker asks for it ---------------------------------------------


def closed_of_two_deleted(make_client: ClientFactory, engine: Engine) -> str:
    """A closed chat of the agents of two more owners, both accounts deleted, kept: what two
    deletions at the same moment leave."""
    cara, dora = (flow.human(make_client, engine, name) for name in ("cara", "dora"))
    hers = Bot(make_client, engine, cara, factory.project(engine, "ops", owner_id=cara.id))
    its = Bot(make_client, engine, dora, factory.project(engine, "lab", owner_id=dora.id))
    chat = str(opened(cara, hers, its)["id"])
    closed_by_one_deletion_only(engine, cara, dora)
    assert stored(engine, chat).is_open is None and rows_of(engine, chat) == [0, 0, 2, 1]
    return chat


def test_a_pass_within_the_hour_skips_the_read_for_two_deleted_accounts(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker's first tick asks for the removal, and no tick asks again before the hour is
    over; then one does, and again none. A quiet pass with the removal sends one SELECT more
    than one without, the read for two deleted accounts. A closed chat of two deleted
    accounts is left by every pass within the hour and removed by the one after it."""
    passes = Passes(migrated, monkeypatch)
    assert passes.worker.removal_interval == agent_chats.REMOVAL_INTERVAL == 3600.0

    def selects(reads: list[list[str]]) -> int:
        sent = statements(migrated, lambda: reads.extend(passes.tick()), "SELECT")
        return len(sent)

    assert passes.tick() == [[]]  # the first tick: due
    chat = closed_of_two_deleted(make_client, migrated)
    within: list[list[str]] = []
    quiet = selects(within)
    passes.later(3599.0)
    assert selects(within) == quiet and within == []  # no read, a minute or an hour less one
    assert rows_of(migrated, chat) == [0, 0, 2, 1]  # and the chat is kept
    passes.later(1.0)
    assert passes.tick() == [[chat]] and rows_of(migrated, chat) == [0, 0, 0, 0]
    assert passes.tick() == []  # the hour starts again
    passes.later(3600.0)
    again: list[list[str]] = []
    assert selects(again) == quiet + 1 and again == [[]]  # a quiet pass with the read


def test_a_started_worker_asks_for_the_removal_a_few_minutes_after_its_start(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The thread sets the first removal `REMOVAL_FIRST` after its start, as the jour fixe's
    worker sets its redactions; the worker is stopped before its loop here, so the test's
    own ticks are its passes."""
    passes = Passes(migrated, monkeypatch)
    assert passes.worker.removal_first == agent_chats.REMOVAL_FIRST == 300.0
    passes.worker._stop.set()
    passes.worker._run()  # the thread's start, and no pass of its loop
    passes.worker._stop.clear()
    assert passes.tick() == []
    passes.later(299.0)
    assert passes.tick() == []
    passes.later(1.0)
    assert passes.tick() == [[]]
    assert passes.tick() == []


def test_an_open_chat_of_two_deleted_accounts_is_removed_by_a_pass_that_skips_the_hourly_read(
    anna: flow.Human,
    ben: flow.Human,
    mine: Bot,
    theirs: Bot,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither agent of two deleted accounts holds a membership, so the minute's read of the
    open chats finds the chat, and the decision under its lock removes it (`_settle`): only
    a closed chat of two deleted accounts waits for the hour."""
    passes = Passes(migrated, monkeypatch)
    assert passes.tick() == [[]]  # the hour's removal ran
    chat = opened(anna, mine, theirs)["id"]
    deleted(migrated, anna)
    deleted(migrated, ben)
    written_in(migrated, chat, mine, theirs)
    assert is_open(migrated, chat) and rows_of(migrated, chat) == [1, 1, 2, 1]
    assert passes.tick() == []  # no read for two deleted accounts
    assert rows_of(migrated, chat) == [0, 0, 0, 0]


def test_a_refused_claim_of_the_removal_is_asked_again_at_the_next_tick(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another pod has the removal or ran it within the hour: this worker asks at its next
    tick, and once the removal ran here, not again before the hour is over."""
    passes = Passes(migrated, monkeypatch)
    asked: list[float] = []

    def refused_once(_engine: Engine, interval: float, stop: Any = None) -> int | None:
        asked.append(interval)
        return None if len(asked) == 1 else 0

    monkeypatch.setattr(agent_chats, "remove_of_two_deleted", refused_once)
    for _ in range(4):
        passes.tick()
    assert asked == [3600.0, 3600.0]


@pytest.mark.parametrize("failing", ["the-removal", "the-sweep"])
def test_a_failure_of_the_removal_or_of_the_sweep_does_not_stop_the_other(
    failing: str,
    anna: flow.Human,
    mine: Bot,
    mate: Bot,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each is logged and the other still runs in the same tick. A removal that failed as a
    whole is not asked for again before the hour is over, as after one that ran."""
    left_open = opened(anna, mine, mate)["id"]
    stranded(migrated, anna, mate)
    chat = closed_of_two_deleted(make_client, migrated)
    passes = Passes(migrated, monkeypatch)

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the read failed")

    part = "_of_two_deleted" if failing == "the-removal" else "_left_open"
    with monkeypatch.context() as fails, caplog.at_level(logging.ERROR, "maity_hub"):
        fails.setattr(agent_chats, part, broken)
        passes.tick()
    logged = [r.getMessage() for r in caplog.records if r.name == "maity_hub.not_listening"]
    if failing == "the-sweep":
        assert logged == ["the agent chats' sweep failed"]
        assert is_open(migrated, left_open) and rows_of(migrated, chat) == [0, 0, 0, 0]
        return
    assert logged == ["the agent chats' removal failed"]
    assert not is_open(migrated, left_open) and rows_of(migrated, chat) == [0, 0, 2, 1]
    assert passes.tick() == []  # not at the next tick
    passes.later(3600.0)
    assert passes.tick() == [[chat]] and rows_of(migrated, chat) == [0, 0, 0, 0]


def test_one_pod_runs_the_removal_per_interval(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The removal has a claim of its own (`agent-chats-removal`): on PostgreSQL a second pod
    inside the interval is refused; every other database runs one hub and claims nothing."""
    chat = closed_of_two_deleted(make_client, migrated)
    assert agent_chats.remove_of_two_deleted(migrated, 3600.0, pod="a") == 1
    assert rows_of(migrated, chat) == [0, 0, 0, 0]
    second = agent_chats.remove_of_two_deleted(migrated, 3600.0, pod="b")
    with migrated.connect() as conn:
        claims = {r.name: r.pod for r in conn.execute(select(t.worker_run))}
    if migrated.dialect.name != "postgresql":
        assert second == 0 and REMOVAL not in claims
        return
    assert second is None and claims[REMOVAL] == "a"
