"""docs/api.md §9.8, "Opening", at the moment the other owner writes an entry that covers the
pair (tsk-yar2hteac9zp): no agent chat stays open under a deny entry that committed before the
opening did, and an allow entry written meanwhile admits the other agent at once. The opening
judges the other side again after the chat's insert, under that owner's row held shared
(`chat_access.hold_entries`); hub/context/chat-access.md, "An opening judges the other side
again under a shared lock on that owner's row".

Each interleaving is forced, on PostgreSQL and MariaDB (CI); SQLite serialises the writers and
skips them (`concurrency.race`). The writer uses the forms that take no lock on the opener's
row on either engine: a deny of the opener's agent (`agent_id`), and a `PATCH` of an allow whose
own agents come to name the other agent (its side, the opener, was named at its creation). The
forms that name the opener as a side are checked by their end state alone (the last test)."""

from __future__ import annotations

import logging
import os
import threading
import time
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from maity_hub import agent_chats, chat_access, chat_request
from maity_hub import tables as t
from maity_hub.config import Settings, normalize_database_url
from maity_hub.errors import driver_number
from maity_hub.notifications import records
from maity_hub.routes import agent_chats as agent_chat_routes
from tests import flow
from tests.concurrency import FINISH_WITHIN, finished, meet, race, waiting
from tests.conftest import ClientFactory
from tests.test_agent_chats import (  # noqa: F401  (the fixtures)
    Bot,
    anna,
    api,
    ben,
    count,
    error,
    mine,
    opened,
    opening,
    settings,
    shown,
    stored,
    theirs,
    web,
)
from tests.test_chat_access import allow, deny
from tests.test_chat_request import requests

DENY, ALLOW = "deny", "allow"


def _held(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str, when: Callable[..., bool]
) -> tuple[threading.Event, threading.Event]:
    """Stop the first call of `module.name` for which `when(*args)` holds, before it runs, until
    `go` is set; `reached` says it got there. Every other call runs straight through. A hold
    that is never let go fails the held call before the original runs, so it takes no lock the
    test did not let it take."""
    reached, go = threading.Event(), threading.Event()
    original = getattr(module, name)
    guard = threading.Lock()

    def held(*args: Any, **kwargs: Any) -> Any:
        with guard:
            first = not reached.is_set() and when(*args, **kwargs)
            if first:
                reached.set()
        if first and not go.wait(FINISH_WITHIN):
            raise AssertionError(f"{name} was held {FINISH_WITHIN} s and never let go")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, held)
    return reached, go


def _retries(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "database retry" in r.getMessage()]


class Writer:
    """Ben's write of the case, `deny` or `allow`, each in a form that takes no lock on Anna's
    row: the deny names Anna's agent; the allow names Anna as its side from its creation, before
    the race, and its `PATCH` makes it name Ben's agent of the pair too."""

    def __init__(
        self,
        kind: str,
        make_client: ClientFactory,
        engine: Engine,
        opener: flow.Human,
        owner: flow.Human,
        opener_agent: Bot,
        agent: Bot,
    ):
        self.kind, self.owner, self.opener_agent, self.agent = kind, owner, opener_agent, agent
        self.entry_id = ""
        if kind == ALLOW:
            # Another agent of Ben's: the entry covers that one and Anna's agents, not the pair.
            another = Bot(make_client, engine, owner, agent.project)
            made = allow(owner, agents=[another.id], owner_id=opener.id)
            assert made.status_code == 201, made.text
            self.entry_id = made.json()["id"]

    def write(self) -> Any:
        if self.kind == DENY:
            return deny(self.owner, agents=[self.agent.id], agent_id=self.opener_agent.id)
        return self.owner.patch(
            f"/me/chat-access/allow/{self.entry_id}", {"agents": [self.agent.id]}
        )

    @property
    def status(self) -> int:
        return 201 if self.kind == DENY else 200


@pytest.fixture
def writer(
    request: pytest.FixtureRequest,
    make_client: ClientFactory,
    migrated: Engine,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
) -> Writer:
    return Writer(request.param, make_client, migrated, anna, ben, mine, theirs)


BOTH = pytest.mark.parametrize("writer", [DENY, ALLOW], indirect=True)


def _no_chat_under_the_deny(engine: Engine, opener: flow.Human, owner: flow.Human) -> None:
    """The deny's end of an opening that saw it: nothing of the opening written, no entry of
    the opener's, no chat, no request to the other owner."""
    assert count(engine, t.agent_chat) == 0
    assert count(engine, t.agent_chat_participant) == 0
    assert count(engine, t.chat_access, t.chat_access.c.human_id == opener.id) == 0
    assert requests(engine, owner.id, None) == []


def _admitted_at_once(
    engine: Engine, opened: Any, opener: flow.Human, owner: flow.Human, agent: Bot
) -> None:
    """The allow's end of an opening that saw it: the other agent admitted by the opening
    itself, and no request filed, not even one withdrawn since."""
    assert opened.status_code == 201, opened.text
    view = opened.json()
    assert [p["waiting"] for p in view["participants"]] == [False, False]
    assert requests(engine, owner.id, None) == []
    assert shown(agent, view["id"])["access"] == "participant"
    assert count(engine, t.chat_access, t.chat_access.c.human_id == opener.id) == 1


@BOTH
def test_an_entry_written_between_the_openings_read_and_its_insert_is_judged_again(
    writer: Writer,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Case 1: the opening has read Ben's entries and stands before its insert (step 8's
    count); Ben's write needs nothing the opening holds and commits. The opening's second
    judgement sees it. Without that judgement the deny's chat stays open, and the allow's agent
    waits for a request, on both engines."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    reached, go = _held(
        monkeypatch, agent_chats, "_room_for_one_more", lambda conn, me: me == anna.id
    )
    with race(migrated) as r:
        opening_step = r.run(r.first, lambda: opening(anna, mine, theirs))
        try:
            assert reached.wait(FINISH_WITHIN)  # the first read is made, the insert is not
            writing = r.run(r.second, writer.write)
            written = finished(writing)  # while the opening is held: it waited for nothing
            assert not opening_step.future.done()
        finally:
            go.set()
        opened = finished(opening_step)
    assert written.status_code == writer.status, written.text
    if writer.kind == DENY:
        assert error(opened, 404)["code"] == "not_found"
        _no_chat_under_the_deny(migrated, anna, ben)
    else:
        _admitted_at_once(migrated, opened, anna, ben, theirs)
    assert _retries(caplog) == []


@BOTH
def test_an_opening_waits_for_an_entry_write_that_holds_the_other_owner(
    writer: Writer,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Case 2: Ben's write holds his row and has written the entry, uncommitted, and stands
    before its `recheck`, which will find no chat. The opening reads the entries as committed,
    inserts its chat, and waits on Ben's row (`hold_entries`); once the write has committed it
    judges again and sees the entry. With a plain second read instead of the shared lock, on
    PostgreSQL the opening does not wait, reads the entry uncommitted as absent, and both
    commit."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    reached, go = _held(monkeypatch, agent_chats, "recheck", lambda conn, owner: owner == ben.id)
    with race(migrated) as r:
        writing = r.run(r.first, writer.write)
        try:
            assert reached.wait(FINISH_WITHIN)  # the entry is written and Ben's row held
            opening_step = r.run(r.second, lambda: opening(anna, mine, theirs))
            assert waiting(opening_step)  # on Ben's row, after its insert
        finally:
            go.set()
        written = finished(writing)
        opened = finished(opening_step)
    assert written.status_code == writer.status, written.text
    if writer.kind == DENY:
        assert error(opened, 404)["code"] == "not_found"
        _no_chat_under_the_deny(migrated, anna, ben)
    else:
        _admitted_at_once(migrated, opened, anna, ben, theirs)
    assert _retries(caplog) == []


@BOTH
def test_an_entry_write_waits_for_an_opening_that_holds_the_other_owner_and_settles_its_chat(
    writer: Writer,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Case 3: the opening has judged Ben's side again under his row held shared, found
    neither entry, and stands at the opener's yes. Ben's write waits for his own row; once the
    opening has committed, its `recheck` finds the chat: the deny closes it with `declined` and
    withdraws the request to Ben, the allow admits Ben's agent and withdraws it too. This is
    the writer's side of the lock."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    reached, go = _held(monkeypatch, agent_chats, "_opener_yes", lambda conn, me, *_: me == anna.id)
    with race(migrated) as r:
        opening_step = r.run(r.first, lambda: opening(anna, mine, theirs))
        try:
            assert reached.wait(FINISH_WITHIN)  # judged twice, the chat and its two written
            writing = r.run(r.second, writer.write)
            assert waiting(writing)  # on Ben's row, which the opening holds shared
        finally:
            go.set()
        opened = finished(opening_step)
        written = finished(writing)
    assert opened.status_code == 201, opened.text
    assert written.status_code == writer.status, written.text
    chat_id = opened.json()["id"]
    assert [p["waiting"] for p in opened.json()["participants"]] == [False, True]
    assert requests(migrated, ben.id) == []  # nothing is open for Ben any more
    [withdrawn] = requests(migrated, ben.id, "withdrawn")
    assert withdrawn.proposal["side"] == anna.id
    if writer.kind == DENY:
        chat = stored(migrated, chat_id)
        assert (chat.is_open, chat.closed_reason, chat.closed_by) == (None, "declined", ben.id)
    else:
        after = shown(ben, chat_id)
        assert after["closed_at"] is None
        assert [p["waiting"] for p in after["participants"]] == [False, False]
        assert shown(theirs, chat_id)["access"] == "participant"
    assert _retries(caplog) == []


# The cycles that remain, each run again (`idempotency.run`) -------------------------------------


def test_a_writer_of_the_other_owner_that_reaches_for_the_opener_is_run_again(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ben's deny holds his row and then reaches for Anna's, as a writer does that appends a
    record for her (`records.lock_human`, forced here before his `recheck`), while Anna's
    opening holds her row and reaches for his (`hold_entries`). The database ends one of the
    two; it is run again, and either way no chat stays open under the deny: the opening that
    is run again answers `not_found`, the deny run again closes the chat it then finds."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    meeting = meet(
        monkeypatch, chat_access, "_lock", key=lambda conn, me: me, engine=migrated
    )  # each holds its own row
    recheck = agent_chats.recheck

    def reaching(conn: Any, owner: str) -> None:
        if owner == ben.id:
            records.lock_human(conn, anna.id)
        recheck(conn, owner)

    monkeypatch.setattr(agent_chats, "recheck", reaching)
    with race(migrated) as r:
        opening_step = r.run(r.first, lambda: opening(anna, mine, theirs))
        writing = r.run(r.second, lambda: deny(ben, agents=[theirs.id], agent_id=mine.id))
        opened = finished(opening_step)
        written = finished(writing)
    meeting.check()
    assert _retries(caplog), "the cycle was not reached"
    assert written.status_code == 201, written.text
    assert opened.status_code in (201, 404), opened.text
    open_chats = count(migrated, t.agent_chat, t.agent_chat.c.is_open.is_(True))
    assert open_chats == 0
    if opened.status_code == 201:  # the deny ran again and found the chat
        assert stored(migrated, opened.json()["id"]).closed_reason == "declined"
    assert requests(migrated, ben.id) == []


def test_two_owners_opening_towards_each_other_at_once_are_run_again(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Anna opens towards Ben and Ben, for two other agents, towards Anna: each holds their own
    row and reaches for the other's shared. The database ends one; it is run again and both
    open."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    hers = Bot(make_client, migrated, anna, mine.project)
    his = Bot(make_client, migrated, ben, theirs.project)
    meeting = meet(
        monkeypatch,
        chat_access,
        "hold_entries",
        before=True,
        key=lambda conn, owner: owner,
        engine=migrated,
    )  # each holds its own row and has inserted its chat
    with race(migrated) as r:
        first = r.run(r.first, lambda: opening(anna, mine, theirs))
        second = r.run(r.second, lambda: opening(ben, his, hers))
        answers = [finished(first), finished(second)]
    meeting.check()
    assert _retries(caplog), "the cycle was not reached"
    assert [a.status_code for a in answers] == [201, 201], [a.text for a in answers]
    assert count(migrated, t.agent_chat, t.agent_chat.c.is_open.is_(True)) == 2


# The owner's close beside an opening of the same two owners -----------------------------------
#
# The close (`close_by_owner`, which the sweep's closes share as `_close_all`) updates the chat's
# row, then syncs both owners; Ben's sync withdraws the request his waiting agent had filed, and
# that takes his row for update (`records.lock_human`). The opening holds Anna's row, inserts its
# chat and takes Ben's row shared (`hold_entries`); with no allow of Anna's for its pair yet, its
# `recheck` then takes Anna's open chats for update, the closing one among them. An opening of
# the very agents of the closing chat never gets that far: it reads that chat as open, as
# committed, and answers it (the last case); the crossing needs another agent of Anna's.
#
# The engines differ in where the close first meets the opening, so the first and the last case
# force a schedule per engine and check the same end on both. On PostgreSQL the close's update
# of the chat checks only the foreign key it changes (`closed_by`, Ben's row key-shared), and it
# runs on to Ben's sync. On MariaDB InnoDB checks the foreign key of every index entry the
# update rewrites: `is_open` is in `ix_agent_chat_created_by`, so the close takes the chat's row
# and then waits for Anna's row shared (`created_by`) while her opening holds it, and an
# opening that comes after the close's update waits on Anna's row for the close's commit.


def _postgres(engine: Engine) -> bool:
    return engine.dialect.name == "postgresql"


# Where the close waits on MariaDB, asked of the server ----------------------------------------
#
# `waiting` only says a step has not returned after `BLOCKED_FOR`: on a busy host the close may
# still be on its way to its update when the opening is let go, no cycle forms and the rerun the
# test asserts never comes (seen twice in CI on MariaDB 11.4). So on MariaDB the test asks the
# server whether the close's own connection waits for Anna's row shared, through the admin URL
# (root in CI, which may read every transaction's locks). hub/context/chat-access.md, "The close
# race waits for the close's real lock wait on MariaDB".

POLL_EVERY = 0.05  # seconds between two looks at the server's lock waits
_UNKNOWN_TABLE = {1109, 1146}  # ER_UNKNOWN_TABLE (information_schema), ER_NO_SUCH_TABLE

_LOCK_WAIT = text(
    "SELECT l.lock_table, l.lock_index, l.lock_mode, l.lock_data"
    " FROM information_schema.INNODB_LOCK_WAITS w"
    " JOIN information_schema.INNODB_TRX r ON r.trx_id = w.requesting_trx_id"
    " JOIN information_schema.INNODB_LOCKS l ON l.lock_id = w.requested_lock_id"
    " WHERE r.trx_mysql_thread_id = :close_id"
)
_STATEMENT = text("SELECT INFO FROM information_schema.PROCESSLIST WHERE ID = :close_id")
_TRX_STATE = text(
    "SELECT trx_state FROM information_schema.INNODB_TRX WHERE trx_mysql_thread_id = :close_id"
)


@dataclass
class LockWaits:
    """The admin engine, and which views tell a transaction's lock wait on this server: the
    lock itself (`INNODB_LOCK_WAITS`), or the statement (`PROCESSLIST`) with `INNODB_TRX`'s
    state. A server without `INNODB_TRX` skips the test (`lock_waits`)."""

    engine: Engine
    source: str


def _has_view(engine: Engine, view: str) -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text(f"SELECT 1 FROM information_schema.{view} LIMIT 0"))
    except DBAPIError as error:
        if driver_number(error) in _UNKNOWN_TABLE:
            return False
        raise
    return True


@pytest.fixture(scope="session")
def lock_waits(_server_database_url: str | None) -> Iterator[LockWaits | None]:
    """MariaDB only (None elsewhere): the source is chosen once per session and named in a
    warning, so the run's warnings summary says which views the server has."""
    if _server_database_url is None or make_url(_server_database_url).get_backend_name() not in (
        "mariadb",
        "mysql",
    ):
        yield None
        return
    admin_url = os.environ.get("MAITY_TEST_ADMIN_DATABASE_URL")
    if not admin_url:
        pytest.skip(
            "MAITY_TEST_ADMIN_DATABASE_URL is not set: on MariaDB the close race reads the"
            " close's lock wait from information_schema, which needs the admin user"
        )
    engine = create_engine(
        make_url(normalize_database_url(admin_url)), isolation_level="AUTOCOMMIT"
    )
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT VERSION()")).scalar_one()
        if all(_has_view(engine, v) for v in ("INNODB_LOCKS", "INNODB_LOCK_WAITS", "INNODB_TRX")):
            source = "innodb_lock_waits"
        elif _has_view(engine, "INNODB_TRX"):
            source = "processlist+innodb_trx"
        else:
            # PROCESSLIST alone names the close's statement, not whether it waits: passing on
            # that would let the opening go early again.
            pytest.skip(
                f"information_schema.INNODB_TRX is missing on server {version}: no view here"
                " tells whether the close waits for a lock"
            )
        warnings.warn(f"lock-wait source: {source}, server {version}", stacklevel=1)
        yield LockWaits(engine, source)
    finally:
        engine.dispose()


def _close_connection(
    monkeypatch: pytest.MonkeyPatch, chat_id: str, by: str
) -> tuple[threading.Event, list[int]]:
    """The server's id of the connection that closes `chat_id` for `by`: `_close` gets the
    close's own transaction and runs its update itself, so the id is read on that connection
    first, before the update can block. The first such call only: a rerun is not asked about."""
    seen, ids = threading.Event(), []
    original = agent_chats._close

    def recorded(conn: Connection, chat: str, reason: str, closer: str | None) -> bool:
        if chat == chat_id and closer == by and not seen.is_set():
            ids.append(int(conn.execute(text("SELECT CONNECTION_ID()")).scalar_one()))
            seen.set()
        return original(conn, chat, reason, closer)

    monkeypatch.setattr(agent_chats, "_close", recorded)
    return seen, ids


def _unquoted(name: Any) -> str:
    """A name as `INNODB_LOCKS` gives it, each dotted part without its backticks
    (`` `maity`.`human` `` is `maity.human`, `` `PRIMARY` `` is `PRIMARY`); None, a table
    lock's index, is ""."""
    if name is None:
        return ""
    return ".".join(part.strip("`") for part in str(name).split("."))


def _waits_shared(rows: list[Any], table: str, row_id: str) -> bool:
    """Whether one of `_LOCK_WAIT`'s rows is a wait for `table`'s row `row_id` shared, by its
    primary key; the table with or without its schema."""
    for lock_table, index, mode, data in rows:
        name = _unquoted(lock_table)
        if (
            (name == table or name.endswith(f".{table}"))
            and _unquoted(index) == "PRIMARY"
            and str(mode).startswith("S")
            and row_id in str(data or "")
        ):
            return True
    return False


def _looked(waits: LockWaits, close_id: int, table: str, row_id: str) -> tuple[bool, list[Any]]:
    """One look: whether the close waits on `table`'s row `row_id` shared, and what was read.
    Through `PROCESSLIST` only that the close's update waits for some lock."""
    with waits.engine.connect() as conn:
        if waits.source == "innodb_lock_waits":
            rows = [tuple(r) for r in conn.execute(_LOCK_WAIT, {"close_id": close_id})]
            return _waits_shared(rows, table, row_id), rows
        info = conn.execute(_STATEMENT, {"close_id": close_id}).scalar_one_or_none()
        state = conn.execute(_TRX_STATE, {"close_id": close_id}).scalar_one_or_none()
        found = str(info or "").startswith("UPDATE agent_chat SET") and state == "LOCK WAIT"
        return found, [(info, state)]


def test_a_lock_wait_row_is_read_with_or_without_backticks() -> None:
    """No database: `INNODB_LOCKS` may quote the table and the index, or not."""
    wait = ("S", "'h1'")
    for lock_table in ("`maity`.`human`", "maity.human", "`human`", "human"):
        for index in ("`PRIMARY`", "PRIMARY"):
            assert _waits_shared([(lock_table, index, *wait)], "human", "h1")
    assert not _waits_shared([("`maity`.`human`", "`ix_human_handle`", *wait)], "human", "h1")
    assert not _waits_shared([("`maity`.`human`", None, *wait)], "human", "h1")
    assert not _waits_shared([("`maity`.`human`", "PRIMARY", "X", "'h1'")], "human", "h1")
    assert not _waits_shared([("`maity`.`human`", "PRIMARY", "S", "'h2'")], "human", "h1")
    assert not _waits_shared([("`maity`.`superhuman`", "PRIMARY", *wait)], "human", "h1")
    assert not _waits_shared([], "human", "h1")
    assert (_unquoted(None), _unquoted("`PRIMARY`")) == ("", "PRIMARY")


def _waits_on_row(waits: LockWaits, close_id: int, table: str, row_id: str) -> None:
    """Fail unless the close's connection comes to wait on that row within `FINISH_WITHIN`."""
    deadline = time.monotonic() + FINISH_WITHIN
    while True:
        found, last = _looked(waits, close_id, table, row_id)
        if found:
            return
        if time.monotonic() >= deadline:
            pytest.fail(
                f"the close never waited on the opener's {table} row"
                f" (source={waits.source}, last rows={last})"
            )
        time.sleep(POLL_EVERY)


def _nothing_held(engine: Engine, humans: list[str], chats: list[str]) -> None:
    """No lock outlived the race: the owners' rows and the chats' are taken for update at once
    (`NOWAIT`), as a further write of each takes them."""
    with engine.begin() as conn:
        for table, ids in ((t.human, humans), (t.agent_chat, chats)):
            query = select(table.c.id).where(table.c.id.in_(ids)).with_for_update(nowait=True)
            assert len(conn.execute(query).all()) == len(ids)


def _closed_beside_the_opening(
    engine: Engine,
    closed: Any,
    opened_now: Any,
    chat_id: str,
    opener: flow.Human,
    owner: flow.Human,
) -> None:
    """The end of both, whichever committed first: the old chat closed by the other owner, the
    new one open with its two participants and their agent waiting, and one request open to
    them for it."""
    assert closed.status_code == 200, closed.text
    assert opened_now.status_code == 201, opened_now.text
    chat = stored(engine, chat_id)
    assert (chat.is_open, chat.closed_reason, chat.closed_by) == (None, "closed_by_owner", owner.id)
    new_id = opened_now.json()["id"]
    assert new_id != chat_id and stored(engine, new_id).is_open is True
    p = t.agent_chat_participant.c
    assert count(engine, t.agent_chat_participant, p.conversation_id == new_id) == 2
    assert [x["waiting"] for x in shown(opener, new_id)["participants"]] == [False, True]
    assert count(engine, t.agent_chat, t.agent_chat.c.is_open.is_(True)) == 1
    [request] = requests(engine, owner.id)
    assert request.proposal["side"] == opener.id
    assert requests(engine, opener.id) == []
    _nothing_held(engine, [opener.id, owner.id], [chat_id, new_id])


def test_an_owner_close_that_reaches_for_the_other_owner_beside_an_opening_is_run_again(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    lock_waits: LockWaits | None,
) -> None:
    """Anna's opening of another agent of hers towards Ben's has judged his side under his row
    held shared and stands at her yes; Ben's close of the pair's waiting chat has closed it and
    stands before his sync. Let go, the close reaches for Ben's row and the opening's `recheck`
    for the closing chat: the database ends one, it is run again, and both end as they would
    one after the other. Before the shared lock the participant's foreign key on Ben's row
    (key-shared on PostgreSQL, shared on MariaDB) made the same cycle; only its start moved.

    On MariaDB the close never gets to its sync while the opening stands: its update holds the
    old chat's row and waits for Anna's (the `created_by` check, above). Let go, the opening's
    `recheck` reaches for that chat, and the cycle is the same two transactions, the close on
    Anna's row instead of Ben's; the sync is not held there. The opening is let go only once
    the server shows the close's connection waiting for Anna's row (`_waits_on_row`)."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    postgres = _postgres(migrated)
    chat_id = opened(anna, mine, theirs)["id"]
    assert len(requests(migrated, ben.id)) == 1  # Ben's agent waits
    hers = Bot(make_client, migrated, anna, mine.project)
    close_seen, close_ids = (
        _close_connection(monkeypatch, chat_id, ben.id)
        if lock_waits is not None  # MariaDB only: PostgreSQL's schedule stays as it was
        else (threading.Event(), [])
    )
    yes_reached, yes_go = _held(
        monkeypatch, agent_chats, "_opener_yes", lambda conn, me, *_: me == anna.id
    )
    sync_reached, sync_go = _held(
        monkeypatch, chat_request, "sync", lambda conn, owner: postgres and owner == ben.id
    )
    with race(migrated) as r:
        opening_step = r.run(r.first, lambda: opening(anna, hers, theirs))
        try:
            assert yes_reached.wait(FINISH_WITHIN)  # Anna's row, the chat, Ben's row shared
            closing = r.run(r.second, lambda: ben.delete(f"/me/agent-chats/{chat_id}"))
            if postgres:
                assert sync_reached.wait(FINISH_WITHIN)  # the old chat's row updated
            else:
                assert lock_waits is not None  # MariaDB: SQLite skipped at `race`
                assert close_seen.wait(
                    FINISH_WITHIN
                )  # in the close's transaction, before its update
                # the old chat's row taken, on Anna's row
                _waits_on_row(lock_waits, close_ids[0], t.human.name, anna.id)
        finally:
            yes_go.set()
            sync_go.set()
        opened_now = finished(opening_step)
        closed = finished(closing)
    assert _retries(caplog), "the cycle was not reached"
    _closed_beside_the_opening(migrated, closed, opened_now, chat_id, anna, ben)


def test_an_opening_waits_for_an_owner_close_that_holds_the_other_owner(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    make_client: ClientFactory,
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ben's close has closed the pair's chat and withdrawn his request, his row held for
    update, and stands before its answer. Anna's opening of another agent of hers towards his
    inserts its chat and waits on his row (`hold_entries`); once the close has committed it
    finds the old chat closed, leaves it, and files Ben's request again. No cycle: the wait
    the participant's foreign key had made later comes at the shared lock."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    chat_id = opened(anna, mine, theirs)["id"]
    hers = Bot(make_client, migrated, anna, mine.project)
    reached, go = _held(
        monkeypatch,
        agent_chat_routes,
        "_shown",
        lambda conn, chat, reader, **_: reader == ben.id,
    )
    with race(migrated) as r:
        closing = r.run(r.first, lambda: ben.delete(f"/me/agent-chats/{chat_id}"))
        try:
            assert reached.wait(FINISH_WITHIN)  # closed, withdrawn, Ben's row held
            opening_step = r.run(r.second, lambda: opening(anna, hers, theirs))
            assert waiting(opening_step)  # on Ben's row, after its insert
        finally:
            go.set()
        closed = finished(closing)
        opened_now = finished(opening_step)
    assert _retries(caplog) == []
    _closed_beside_the_opening(migrated, closed, opened_now, chat_id, anna, ben)
    [withdrawn] = requests(migrated, ben.id, "withdrawn")
    assert withdrawn.proposal["side"] == anna.id


def test_an_opening_of_the_closing_chats_own_agents_answers_that_chat(
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    settings: Settings,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ben's close stands as above; Anna opens the same two agents again. She reads the chat
    as open, as committed, and answers it (`200`, step 7) without waiting for Ben's row; the
    close then commits, and the pair has no open chat until the next opening.

    On MariaDB an opening after the close's update waits on Anna's own row for the close's
    commit, and then finds the chat closed. There the opening goes first and holds Anna's row;
    the close takes the chat's row and waits on Anna's (the `created_by` check, above). Let go,
    the opening reads the chat as open, as committed, while the close's update stands, and
    answers it; the close then commits. The same end on both engines, and no cycle."""
    caplog.set_level(logging.WARNING, logger="maity_hub.db")
    postgres = _postgres(migrated)
    chat_id = opened(anna, mine, theirs)["id"]
    close_reached, close_go = _held(
        monkeypatch,
        agent_chat_routes,
        "_shown",
        lambda conn, chat, reader, **_: postgres and reader == ben.id,
    )
    open_reached, open_go = _held(
        monkeypatch,
        agent_chats,
        "_own_side",
        lambda conn, me, *_: not postgres and me == anna.id,
    )
    with race(migrated) as r:
        if postgres:
            closing = r.run(r.first, lambda: ben.delete(f"/me/agent-chats/{chat_id}"))
            try:
                assert close_reached.wait(FINISH_WITHIN)  # closed, withdrawn, Ben's row held
                opening_step = r.run(r.second, lambda: opening(anna, mine, theirs))
                again = finished(opening_step)  # while the close is held: it waited for nothing
            finally:
                close_go.set()
            closed = finished(closing)
        else:
            opening_step = r.run(r.first, lambda: opening(anna, mine, theirs))
            try:
                assert open_reached.wait(FINISH_WITHIN)  # Anna's row held, nothing read yet
                closing = r.run(r.second, lambda: ben.delete(f"/me/agent-chats/{chat_id}"))
                assert waiting(closing)  # the chat's row taken, on Anna's row
            finally:
                open_go.set()
            again = finished(opening_step)  # the close cannot go on before this commits
            closed = finished(closing)
    assert closed.status_code == 200, closed.text
    assert again.status_code == 200, again.text
    assert again.json()["id"] == chat_id
    chat = stored(migrated, chat_id)
    assert (chat.is_open, chat.closed_reason, chat.closed_by) == (None, "closed_by_owner", ben.id)
    assert count(migrated, t.agent_chat) == 1
    assert requests(migrated, ben.id) == []
    assert _retries(caplog) == []
    _nothing_held(migrated, [anna.id, ben.id], [chat_id])


# The forms that name the opener as a side: the end state only -------------------------------


@pytest.mark.parametrize("kind", [DENY, ALLOW])
def test_an_entry_naming_the_opener_as_a_side_ends_as_the_guarantee_says(
    kind: str,
    anna: flow.Human,  # noqa: F811
    ben: flow.Human,  # noqa: F811
    mine: Bot,  # noqa: F811
    theirs: Bot,  # noqa: F811
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deny of Anna as a side and a `POST` of an allow of her side take her row through
    their foreign key (shared on MariaDB, key-shared on PostgreSQL) and her `account_lock`
    shared, so the interleaving differs by engine, and a cycle that is run again may come. Only
    the end is checked: under the deny no chat is open, under the allow Ben's agent is
    admitted and nothing waits for Ben."""
    meeting = meet(
        monkeypatch, chat_access, "_lock", key=lambda conn, me: me, engine=migrated
    )  # each holds its own row
    with race(migrated) as r:
        opening_step = r.run(r.first, lambda: opening(anna, mine, theirs))
        if kind == DENY:
            writing = r.run(r.second, lambda: deny(ben, agents=[theirs.id], owner_id=anna.id))
        else:
            writing = r.run(r.second, lambda: allow(ben, agents=[theirs.id], owner_id=anna.id))
        opened = finished(opening_step)
        written = finished(writing)
    meeting.check()
    assert written.status_code == 201, written.text
    assert opened.status_code in (201, 404), opened.text
    if kind == DENY:
        assert count(migrated, t.agent_chat, t.agent_chat.c.is_open.is_(True)) == 0
    else:
        assert opened.status_code == 201, opened.text
        after = shown(ben, opened.json()["id"])
        assert after["closed_at"] is None
        assert [p["waiting"] for p in after["participants"]] == [False, False]
    assert requests(migrated, ben.id) == []
