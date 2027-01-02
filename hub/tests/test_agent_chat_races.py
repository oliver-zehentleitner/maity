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
import re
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
# runs on to Ben's sync. On MariaDB the close's update takes the chat's row and then waits for
# Anna's row shared while her opening holds it (seen in a review run on MariaDB 11.4.9: inside
# the UPDATE of agent_chat, an S lock on `human`'s PRIMARY row). The reading, inferred: InnoDB
# checks the foreign key of every index entry the update rewrites, and `is_open` is in
# `ix_agent_chat_created_by`, so the update checks `created_by`. An opening that comes after
# the close's update waits on Anna's row for the close's commit.


def _postgres(engine: Engine) -> bool:
    return engine.dialect.name == "postgresql"


# Where the close waits on MariaDB, asked of the server ----------------------------------------
#
# `waiting` only says a step has not returned after `BLOCKED_FOR`: on a busy host the close may
# still be on its way to its update when the opening is let go, no cycle forms and the rerun the
# test asserts never comes (seen twice in CI on MariaDB 11.4). So on MariaDB the test asks the
# server whether the close's own connection waits for Anna's row shared, through the admin URL
# (root in CI, which has PROCESS). hub/context/chat-access.md, "The close race waits for the
# close's real lock wait on MariaDB".
#
# Only `SHOW ENGINE INNODB STATUS` shows that wait. A review run on MariaDB 11.4.9 and 11.8.10
# found `INNODB_LOCK_WAITS` and `INNODB_LOCKS` empty while the close waited, and `INNODB_TRX`
# listing the close as `trx_id 0`, `RUNNING` (a quirk of those views); the status output showed
# its thread in LOCK WAIT, in its UPDATE of agent_chat, for an S record lock on `human`'s
# PRIMARY index, on Anna's row.

POLL_EVERY = 0.05  # seconds between two looks at the server's InnoDB status
_REFUSED = {1227}  # ER_SPECIFIC_ACCESS_DENIED_ERROR: no PROCESS privilege
_NO_INNODB = {1286, 1289}  # ER_UNKNOWN_STORAGE_ENGINE, ER_FEATURE_DISABLED
_EXCERPT_LINES = 40
_SECTION_RULE = re.compile(r"^-{3,}$")
_SECTION_NAME = re.compile(r"^[A-Z][A-Z0-9 /_-]*$")
_FOOTER_RULE = re.compile(r"^={3,}$")  # the rule under END OF INNODB MONITOR OUTPUT
_RECORD_LOCK = re.compile(r"\bRECORD LOCKS\b.*?\bindex (\S+) of table (\S+)")
_SHARED = re.compile(r"\block mode S\b")
_END_OF_STATUS = "END OF INNODB MONITOR OUTPUT"
_TRUNCATED = "... truncated..."  # the server's mark where it cut the list of transactions


@dataclass
class LockWaits:
    """The admin engine, which may run `SHOW ENGINE INNODB STATUS`. A server that refuses it
    or has no InnoDB status skips the test (`lock_waits`)."""

    engine: Engine


def _innodb_status(engine: Engine) -> str:
    """The Status column of `SHOW ENGINE INNODB STATUS`'s one row (Type, Name, Status)."""
    with engine.connect() as conn:
        row = conn.execute(text("SHOW ENGINE INNODB STATUS")).first()
    return "" if row is None else str(row[2] or "")


@pytest.fixture(scope="session")
def lock_waits(_server_database_url: str | None) -> Iterator[LockWaits | None]:
    """MariaDB only (None elsewhere): the source and the server are named in a warning, so the
    run's warnings summary says where the wait was read."""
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
            " close's lock wait from SHOW ENGINE INNODB STATUS, which needs the admin user"
        )
    engine = create_engine(
        make_url(normalize_database_url(admin_url)), isolation_level="AUTOCOMMIT"
    )
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT VERSION()")).scalar_one()
        try:
            status = _innodb_status(engine)
        except DBAPIError as error:
            if driver_number(error) in _REFUSED:
                pytest.skip(
                    f"SHOW ENGINE INNODB STATUS is refused on server {version} (no PROCESS"
                    " privilege): nothing else shows whether the close waits on the row"
                )
            if driver_number(error) in _NO_INNODB:
                pytest.skip(f"InnoDB status is unavailable on server {version}")
            raise
        if "TRANSACTIONS" not in status:
            pytest.skip(f"InnoDB status is unavailable on server {version}: no TRANSACTIONS")
        warnings.warn(f"lock-wait source: innodb_status, server {version}", stacklevel=1)
        yield LockWaits(engine)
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
    """A name as the InnoDB status gives it, each dotted part without its backticks
    (`` `maity`.`human` `` is `maity.human`, `` `PRIMARY` `` is `PRIMARY`); None is ""."""
    if name is None:
        return ""
    return ".".join(part.strip("`") for part in str(name).split("."))


def _transactions(status: str) -> list[str] | None:
    """The lines of the status output's TRANSACTIONS section, between its heading (a rule,
    `TRANSACTIONS`, a rule) and the next heading or the footer. The footer is structure: a
    rule of `-`, `END OF INNODB MONITOR OUTPUT` on a line of its own, a rule of `=`, as the
    server prints it last; the last such footer counts. Statement text (arbitrary SQL, which
    may quote the footer's words) is never a boundary. None when the output was cut short
    (no footer), has no such section, or was truncated: the server then cuts the list of
    transactions and writes its mark `... truncated...` on a line of its own there, inside
    the section, and keeps the footer. The mark is only that line: a statement's
    `paths_truncated` is no cut."""
    lines = [line.rstrip() for line in status.splitlines()]

    def heading(
        i: int, name: re.Pattern[str] | str, below: re.Pattern[str] = _SECTION_RULE
    ) -> bool:
        if not 0 < i < len(lines) - 1:
            return False
        middle = lines[i].strip()
        named = middle == name if isinstance(name, str) else name.match(middle) is not None
        return (
            named
            and _SECTION_RULE.match(lines[i - 1].strip()) is not None
            and below.match(lines[i + 1].strip()) is not None
        )

    footers = [i - 1 for i in range(len(lines)) if heading(i, _END_OF_STATUS, _FOOTER_RULE)]
    if not footers:
        return None
    footer = footers[-1]
    start = next((i + 2 for i in range(footer) if heading(i, "TRANSACTIONS")), None)
    if start is None:
        return None
    end = next((i for i in range(start, footer) if heading(i + 1, _SECTION_NAME)), footer)
    section = lines[start:end]
    if any(line.strip() == _TRUNCATED for line in section):
        return None
    return section


def _close_block(status: str, thread_id: int) -> tuple[list[str] | None, str]:
    """The block of the transaction on connection `thread_id`: from its `---TRANSACTION `
    line to the next one or the section's end. None with the reason when there is none."""
    lines = _transactions(status)
    if lines is None:
        return None, "the status output is truncated, cut short or has no TRANSACTIONS"
    blocks: list[list[str]] = []
    for line in lines:
        if line.startswith("---TRANSACTION "):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    # The comma ends the id: thread 42 is not thread 420.
    thread = re.compile(rf"\b(?:MariaDB|MySQL) thread id {thread_id},")
    for block in blocks:
        if any(thread.search(line) for line in block):
            return block, ""
    return None, f"no block for thread {thread_id}"


def _status_waits_on_row(status: str, thread_id: int, table: str, row_id: str) -> bool:
    """Whether the InnoDB status output shows connection `thread_id`'s transaction in LOCK
    WAIT for a shared record lock on `table`'s PRIMARY index, on the row `row_id`: the block's
    header lines (before `TRX HAS BEEN WAITING`) say `LOCK WAIT`, and the waited-for lock's
    section, up to the next rule, has the `RECORD LOCKS ... index PRIMARY of table ...` line
    (the table with or without its schema, quoted or not) with `lock mode S`, and a record
    whose field 0 is the id (`asc <id>;` or `hex <id in lowercase hex>;`)."""
    block, _ = _close_block(status, thread_id)
    if block is None:
        return False
    start = next((i for i, line in enumerate(block) if "TRX HAS BEEN WAITING" in line), None)
    if start is None or not any("LOCK WAIT" in line for line in block[:start]):
        return False
    waited: list[str] = []
    for line in block[start + 1 :]:
        if _SECTION_RULE.match(line.strip()):
            break
        waited.append(line)
    lock = next((m for m in map(_RECORD_LOCK.search, waited) if m is not None), None)
    if lock is None:
        return False
    name = _unquoted(lock.group(2))
    if not (
        (name == table or name.endswith(f".{table}"))
        and _unquoted(lock.group(1)) == "PRIMARY"
        and _SHARED.search(lock.string) is not None
    ):
        return False
    forms = (f"asc {row_id};", f"hex {row_id.encode().hex()};")
    field_0 = re.compile(r"^\s*0: len \d+;")
    return any(field_0.match(line) and any(f in line for f in forms) for line in waited)


def _status_excerpt(status: str, thread_id: int) -> str:
    """The close's block, cut to `_EXCERPT_LINES`, or why there is none."""
    block, reason = _close_block(status, thread_id)
    if block is None:
        return reason
    return "\n".join(block[:_EXCERPT_LINES])


def _waits_on_row(waits: LockWaits, close_id: int, table: str, row_id: str) -> None:
    """Fail unless the close's connection comes to wait on that row within `FINISH_WITHIN`."""
    deadline = time.monotonic() + FINISH_WITHIN
    while True:
        status = _innodb_status(waits.engine)
        if _status_waits_on_row(status, close_id, table, row_id):
            return
        if time.monotonic() >= deadline:
            pytest.fail(
                f"the close never waited on the opener's {table} row (source=innodb_status,"
                f" last look:\n{_status_excerpt(status, close_id)})"
            )
        time.sleep(POLL_EVERY)


# The status parse, no database -----------------------------------------------------------------

# The close's block, captured on MariaDB 11.4.9 (11.4.9-MariaDB-deb12) in a review run while the
# close waited with the switch on, verbatim up to the record dump; the dump is trimmed to
# fields 0 to 4, 13 and 38 (field 5 holds a password hash's prefix and stays out).
_CAPTURED = """\
---TRANSACTION 334015, ACTIVE 0 sec updating or deleting
mysql tables in use 1, locked 1
LOCK WAIT 9 lock struct(s), heap size 1128, 5 row lock(s), undo log entries 1
MariaDB thread id 98, OS thread handle 140546973435584, query id 2389 127.0.0.1 root Updating
UPDATE agent_chat SET is_open=NULL, closed_at='2027-01-01 15:17:23.957746', \
closed_reason='closed_by_owner', closed_by='hum-wrb2pxk8cxsp' WHERE agent_chat.id = \
'ach-nmw9abk7v0ey' AND agent_chat.is_open IS true
------- TRX HAS BEEN WAITING 39611 us FOR THIS LOCK TO BE GRANTED:
RECORD LOCKS space id 42466 page no 3 n bits 320 index PRIMARY of table `qrtm2953`.`human` \
trx id 334015 lock mode S locks rec but not gap waiting
Record lock, heap no 2 PHYSICAL RECORD: n_fields 39; compact format; info bits 0
 0: len 16; hex 68756d2d747a65333735687276396535; asc hum-tze375hrv9e5;;
 1: len 6; hex 00000005186d; asc      m;;
 2: len 7; hex 2c0000002d015a; asc ,   - Z;;
 3: len 4; hex 616e6e61; asc anna;;
 4: len 10; hex 48756d616e20616e6e61; asc Human anna;;
 13: len 6; hex 616374697665; asc active;;
 38: SQL NULL;
"""


@dataclass(frozen=True)
class Capture:
    """One capture's close: its thread and the opener's id, and the block as captured."""

    thread: int
    opener: str
    block: str


_SWITCH_ON = Capture(98, "hum-tze375hrv9e5", _CAPTURED)
# The switch-off capture, of the same format: its own transaction line, thread, transaction id
# and opener's row; the other lines are the switch-on block's.
_SWITCH_OFF = Capture(
    478,
    "hum-brpyybth3e1k",
    _CAPTURED.replace("---TRANSACTION 334015, ACTIVE 0 sec", "---TRANSACTION 344594, ACTIVE 1 sec")
    .replace("trx id 334015", "trx id 344594")
    .replace("MariaDB thread id 98,", "MariaDB thread id 478,")
    .replace(
        "hex 68756d2d747a65333735687276396535; asc hum-tze375hrv9e5;;",
        "hex 68756d2d62727079796274683365316b; asc hum-brpyybth3e1k;;",
    ),
)
CAPTURES = pytest.mark.parametrize("capture", [_SWITCH_ON, _SWITCH_OFF], ids=["on", "off"])


def _status(block: str, *, tail: str = "END OF INNODB MONITOR OUTPUT") -> str:
    """A minimal status output around `block`: written here, not captured, with one block of
    thread 980 that waits for nothing before it and one of thread 9 waiting on `agent_chat`
    after it."""
    before = """\
=====================================
2027-01-01 15:17:24 0x7fd3 INNODB MONITOR OUTPUT
=====================================
------------
TRANSACTIONS
------------
Trx id counter 334020
Purge done for trx's n:o < 334010 undo n:o < 0 state: running
History list length 12
LIST OF TRANSACTIONS FOR EACH SESSION:
---TRANSACTION 334012, ACTIVE 0 sec
4 lock struct(s), heap size 1128, 2 row lock(s), undo log entries 2
MariaDB thread id 980, OS thread handle 140546973435585, query id 2388 127.0.0.1 root
"""
    after = """\
---TRANSACTION 334016, ACTIVE 0 sec starting index read
mysql tables in use 1, locked 1
LOCK WAIT 2 lock struct(s), heap size 1128, 1 row lock(s)
MariaDB thread id 9, OS thread handle 140546973435586, query id 2390 127.0.0.1 root Updating
UPDATE agent_chat SET is_open=NULL WHERE agent_chat.id = 'ach-nmw9abk7v0ey'
------- TRX HAS BEEN WAITING 1200 us FOR THIS LOCK TO BE GRANTED:
RECORD LOCKS space id 42470 page no 3 n bits 72 index PRIMARY of table `qrtm2953`.`agent_chat` \
trx id 334016 lock mode X locks rec but not gap waiting
Record lock, heap no 2 PHYSICAL RECORD: n_fields 12; compact format; info bits 0
 0: len 16; hex 6163682d6e6d7739616262376b763065; asc ach-nmw9abk7v0ey;;
------------------
--------
FILE I/O
--------
I/O thread 0 state: waiting for completed aio requests (insert buffer thread)
----------------------------
"""
    return f"{before}{block}------------------\n{after}{tail}\n============================\n"


def _hex(opener: str) -> str:
    return opener.encode().hex()


@CAPTURES
def test_the_innodb_status_shows_the_close_waiting_on_the_row(capture: Capture) -> None:
    """No database: the close's block is found by its thread id and its wait read, the row
    named by field 0's text or by its hex, the table with or without schema and quotes."""
    found, opener = capture.thread, capture.opener
    assert _status_waits_on_row(_status(capture.block), found, "human", opener)
    asc_only = capture.block.replace(f"hex {_hex(opener)};", "hex 00;")
    hex_only = capture.block.replace(f"asc {opener};;", "asc ?;;")
    assert asc_only != capture.block != hex_only
    assert _status_waits_on_row(_status(asc_only), found, "human", opener)
    assert _status_waits_on_row(_status(hex_only), found, "human", opener)
    for table in ("qrtm2953.human", "`human`", "human"):
        block = capture.block.replace("`qrtm2953`.`human`", table)
        assert _status_waits_on_row(_status(block), found, "human", opener)
    mysql = capture.block.replace("MariaDB thread id", "MySQL thread id")
    assert _status_waits_on_row(_status(mysql), found, "human", opener)
    assert (_unquoted(None), _unquoted("`PRIMARY`")) == ("", "PRIMARY")


@CAPTURES
def test_the_innodb_status_shows_no_wait_of_the_close_on_the_row(capture: Capture) -> None:
    """No database: another thread (980 is not 98), no wait, an exclusive lock, another table,
    index or row, and an output truncated or cut short are no wait of the close on the row."""
    found, opener, block = capture.thread, capture.opener, capture.block
    status = _status(block)
    for thread in (980, 9, 8, found * 10, found // 10):
        assert not _status_waits_on_row(status, thread, "human", opener)

    def changed(old: str, new: str) -> str:
        assert old in block
        return _status(block.replace(old, new))

    no_wait = changed("LOCK WAIT 9 lock", "9 lock")
    assert not _status_waits_on_row(no_wait, found, "human", opener)
    exclusive = changed("lock mode S", "lock mode X")
    assert not _status_waits_on_row(exclusive, found, "human", opener)
    for table in ("`qrtm2953`.`human_alias`", "`qrtm2953`.`agent_chat`", "`x`.`superhuman`"):
        other_table = changed("`qrtm2953`.`human`", table)
        assert not _status_waits_on_row(other_table, found, "human", opener)
    other_index = changed("index PRIMARY", "index ix_human_handle")
    assert not _status_waits_on_row(other_index, found, "human", opener)
    for row in (opener[:-1], opener[:-1] + "x", "hum-wrb2pxk8cxsp"):
        assert not _status_waits_on_row(status, found, "human", row)
    truncated = status.replace("LIST OF TRANSACTIONS", "... truncated...\nLIST OF TRANSACTIONS")
    assert truncated != status
    assert not _status_waits_on_row(truncated, found, "human", opener)
    assert _status_excerpt(truncated, found).startswith("the status output is truncated")
    assert not _status_waits_on_row(_status(block, tail=""), found, "human", opener)  # cut short
    assert _status_excerpt(status, 8) == "no block for thread 8"
    assert _status_excerpt(status, found).startswith(block.splitlines()[0])


@CAPTURES
def test_the_word_truncated_in_a_statement_is_no_truncation_of_the_status(
    capture: Capture,
) -> None:
    """No database: only the server's mark line `... truncated...` in TRANSACTIONS is a cut.
    Another thread's statement naming `paths_truncated`, and the word in another section,
    leave the close's wait found."""
    thread_980 = (
        "MariaDB thread id 980, OS thread handle 140546973435585, query id 2388 127.0.0.1 root\n"
    )
    file_io = "I/O thread 0 state: waiting for completed aio requests (insert buffer thread)\n"
    status = _status(capture.block)
    assert thread_980 in status and file_io in status
    worded = status.replace(
        thread_980, f"{thread_980}UPDATE card SET paths_truncated = 1 WHERE card.id = 'crd-1'\n"
    ).replace(file_io, f"{file_io}Pending normal aio reads: 0, truncated: 0\n")
    assert worded.count("truncated") == 2
    assert _status_waits_on_row(worded, capture.thread, "human", capture.opener)


_FOOTER = (
    "----------------------------\nEND OF INNODB MONITOR OUTPUT\n============================\n"
)
# Another transaction after the close's, in TRANSACTIONS, whose statement quotes the footer's
# text: on the statement's line, and on a line of its own (a statement may span lines).
_QUOTING_THE_FOOTER = [
    "SELECT 'END OF INNODB MONITOR OUTPUT'\n",
    "SELECT 'x', '\nEND OF INNODB MONITOR OUTPUT\n'\n",
]


def _quoting(status: str, statement: str, then: str = "") -> str:
    """`status` with thread 12's transaction, running `statement`, last in TRANSACTIONS, then
    the lines `then`."""
    anchor = "------------------\n--------\nFILE I/O\n"
    assert status.count(anchor) == 1
    other = (
        "---TRANSACTION 334017, ACTIVE 0 sec\n"
        "MariaDB thread id 12, OS thread handle 140546973435587, query id 2391 127.0.0.1 root\n"
        f"{statement}"
    )
    return status.replace(anchor, f"------------------\n{other}{then}--------\nFILE I/O\n")


@CAPTURES
@pytest.mark.parametrize("statement", _QUOTING_THE_FOOTER, ids=["inline", "own-line"])
def test_a_statement_quoting_the_footer_hides_no_truncation(
    capture: Capture, statement: str
) -> None:
    """No database: the footer's text in another transaction's statement ends nothing, so the
    server's mark `... truncated...` after it, inside TRANSACTIONS, is a cut."""
    status = _status(capture.block)
    assert status.endswith(_FOOTER)
    quoted = _quoting(status, statement)
    assert _status_waits_on_row(quoted, capture.thread, "human", capture.opener)
    truncated = _quoting(status, statement, "... truncated...\n")
    assert not _status_waits_on_row(truncated, capture.thread, "human", capture.opener)
    assert _status_excerpt(truncated, capture.thread).startswith("the status output is truncated")


@CAPTURES
@pytest.mark.parametrize("statement", _QUOTING_THE_FOOTER, ids=["inline", "own-line"])
def test_a_statement_quoting_the_footer_is_no_end_of_the_status(
    capture: Capture, statement: str
) -> None:
    """No database: an output cut before its footer is cut short, even with the footer's text
    in a statement."""
    status = _quoting(_status(capture.block), statement)
    cut = status.removesuffix(_FOOTER)
    assert cut != status and _END_OF_STATUS in cut
    assert not _status_waits_on_row(cut, capture.thread, "human", capture.opener)
    assert _status_excerpt(cut, capture.thread).startswith("the status output is truncated")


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
    `recheck` reaches for that chat, and the cycle is the same two transactions, the
    close on Anna's row instead of Ben's; the sync is not held there. The opening is let go
    only once the server's InnoDB status shows the close's connection waiting for Anna's row
    (`_waits_on_row`)."""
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
                # the old chat's row taken, on Anna's row, as the InnoDB status shows it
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
