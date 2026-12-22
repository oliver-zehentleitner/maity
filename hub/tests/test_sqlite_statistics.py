"""On SQLite the planner has statistics after `migrate`, so a wider index on `event` does not take
the reads that `ix_event_subject` serves, and a read keeps the index it is written for
(hub/context/persistence.md).

Without statistics SQLite rates an index by its leading equality columns alone. The index
`ix_event_project_kind_subject_seq` (project, kind, subject type, seq, subject id) has more of
them than `ix_event_subject` (project, subject type, subject id, seq), so reads that name a kind
and a set of subjects went to it and walked every event of the kind. The reads here are the real
ones, run on a seeded log: their statements are taken from what they send. The log holds more
than a thousand messages without a subject, as a hub in use does: they sort first in
`ix_event_subject`, and an analysis that stopped at a thousand entries per project rated the
index by them alone."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from sqlalchemy import Engine, event, insert, select

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.db import collect_statistics, migrate
from maity_hub.export import _withdrawn_by
from maity_hub.jourfixe.redaction import _redaction_line
from maity_hub.own_approvals import _review_approvers
from maity_hub.probe import _recent_observed
from maity_hub.swarm import Window, _durations
from tests import flow
from tests.conftest import ClientFactory

NARROW = "ix_event_subject"
WIDE = "ix_event_project_kind_subject_seq"
BY_PR = "ix_event_review_pr"
LOGGED = 1500  # cards, and as many requests, that the log holds
ASKED = 30  # those a read names: the ones closed in a window, the ones just withdrawn
CHAT = 1500  # messages without a subject: past the thousand entries a sampled analysis reads
PR = 1  # the pull request the judged card reports; every distribution below has it
PRS = 20  # distinct pull requests that results name, in the log most tests read
# What the lookup by pull request meets: few distinct pull requests (their average rows per
# pull request then looks as large as a kind's), and many messages that have none.
DISTRIBUTIONS = [(PRS, CHAT), (7, CHAT), (2, CHAT + 10_000)]


@pytest.fixture
def seed(
    make_client: ClientFactory, migrated: Engine
) -> Callable[[int, int], tuple[Engine, str, int]]:
    """`build(prs, chat)`: a migrated SQLite database with the wide index beside the narrow one,
    and a log in which a kind is common and a subject is not: `LOGGED` cards and as many requests
    with several events each, `chat` messages without a subject, and the review results of a few
    cards and of pull requests alone, those over `prs` distinct pull requests. `build` returns the
    engine, the project and a membership."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only: the other engines keep their statistics themselves")
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")

    def build(prs: int, chat: int) -> tuple[Engine, str, int]:
        return _seed(migrated, prs, chat)

    return build


@pytest.fixture
def seeded(seed: Callable[[int, int], tuple[Engine, str, int]]) -> tuple[Engine, str, int]:
    return seed(PRS, CHAT)


def _seed(migrated: Engine, prs: int, chat: int) -> tuple[Engine, str, int]:
    with migrated.begin() as conn:
        project_id = str(conn.execute(select(t.project.c.id)).scalar_one())
        member = int(conn.execute(select(t.membership.c.id)).scalars().first() or 0)
        # What a later release adds to the table; the same statement whether or not this one has it.
        conn.exec_driver_sql(
            f"CREATE INDEX IF NOT EXISTS {WIDE} ON event "
            "(project_id, kind, subject_type, seq, subject_id)"
        )
        rows: list[dict[str, Any]] = [
            _row(project_id, "event_redacted", "event", str(n)) for n in range(1, 200)
        ]
        for n in range(LOGGED):
            for kind in ("task_created", "task_claimed") + ("task_reported",) * 6:
                rows.append(_row(project_id, kind, "task", f"tsk-{n:05d}"))
            for kind in ("probe_observed",) * 3:
                rows.append(_row(project_id, kind, "task", f"tsk-{n:05d}"))
            for kind in ("request_created", "request_claimed", "request_withdrawn"):
                rows.append(
                    _row(
                        project_id,
                        kind,
                        "request",
                        f"req-{n:05d}",
                        redacted=kind == "request_created",
                    )
                )
        rows += [_row(project_id, "message", None, None) for _ in range(chat)]
        # Review results: of a card, and of a pull request alone (no subject; `review_pr` set).
        rows += [_result(project_id, member, "task", f"tsk-{n:05d}", None) for n in range(40)]
        rows += [_result(project_id, member, None, None, 1 + n % prs) for n in range(PRS)]
        conn.execute(insert(t.event), rows)
    return migrated, project_id, member


def _row(
    project_id: str,
    kind: str,
    subject_type: str | None,
    subject_id: str | None,
    redacted: bool = False,
    **columns: Any,
) -> dict[str, Any]:
    return {
        "project_id": project_id, "kind": kind, "subject_type": subject_type,
        "subject_id": subject_id, "audience": ["role:coder"], "payload": {},
        "redacted": redacted, "at": clock.now(),
        "actor_membership": None, "review_signer": None, "review_pr": None,
    } | columns  # fmt: skip


def _result(
    project_id: str, member: int, subject_type: str | None, subject_id: str | None, pr: int | None
) -> dict[str, Any]:
    return _row(
        project_id, "message", subject_type, subject_id,
        actor_membership=member, review_signer=True, review_pr=pr,
    )  # fmt: skip


def _reads(engine: Engine, project_id: str) -> dict[str, list[tuple[str, Any]]]:
    """For each read, the statements on `event` that it sends, with their parameters."""
    ids = [f"tsk-{n:05d}" for n in range(ASKED)]
    cards = [SimpleNamespace(id=i, closed_at=clock.now()) for i in ids]
    requests = [SimpleNamespace(project_id=project_id, id=f"req-{n:05d}") for n in range(ASKED)]
    judged = SimpleNamespace(
        id=ids[3], project_id=project_id, report={"pr": {"number": PR}}
    )  # the card whose pull request is named alone by some results
    window = Window(as_of=clock.now() + timedelta(days=1), reviews_since=None)
    calls: dict[str, Callable[[Any], object]] = {
        "durations": lambda c: _durations(c, project_id, cards, dict.fromkeys(ids), window),
        "withdrawn": lambda c: _withdrawn_by(c, requests, {1}),
        # The first event of a request is a tombstone, so the read goes on to the notice.
        "redaction": lambda c: _redaction_line(c, project_id, "req-00001"),
        "approvals": lambda c: _review_approvers(c, judged, SimpleNamespace(id=project_id), "x"),
        "observed": lambda c: _recent_observed(c, project_id, ids[5]),
    }
    found: dict[str, list[tuple[str, Any]]] = {}
    for name, call in calls.items():
        sent: list[tuple[str, Any]] = []

        def note(
            _c: Any, _cur: Any, statement: str, parameters: Any, *_: Any, to: Any = sent
        ) -> None:
            if statement.lstrip().upper().startswith("SELECT") and "FROM event" in statement:
                to.append((statement, parameters))

        event.listen(engine, "before_cursor_execute", note)
        try:
            with engine.begin() as conn:
                call(conn)
        finally:
            event.remove(engine, "before_cursor_execute", note)
        found[name] = sent
    return found


def _plans(engine: Engine, reads: dict[str, list[tuple[str, Any]]]) -> dict[str, list[str]]:
    """The plan line on `event` of each statement of each read."""
    plans: dict[str, list[str]] = {}
    with engine.connect() as conn:
        for name, statements in reads.items():
            plans[name] = []
            for statement, parameters in statements:
                plan = conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters).all()
                using = [row[3] for row in plan if " event " in f" {row[3]} "]
                assert using, plan
                plans[name].append(using[0])
    return plans


def _uses(plan: str, index: str) -> bool:
    return f"USING INDEX {index} " in plan or f"USING COVERING INDEX {index} " in plan


@pytest.mark.parametrize(("prs", "chat"), DISTRIBUTIONS)
def test_the_reads_by_subject_keep_their_index_after_migrate(
    seed: Callable[[int, int], tuple[Engine, str, int]], prs: int, chat: int
) -> None:
    engine, project_id, _ = seed(prs, chat)
    migrate(engine)  # a release's `maity-hub migrate`, on a database that holds a log by now
    engine.dispose()  # the next statements run on connections that read the statistics anew
    reads = _reads(engine, project_id)
    assert {name: len(sent) for name, sent in reads.items()} == {
        "durations": 1,
        "withdrawn": 1,
        "redaction": 2,  # the request's creation, then the notice of its redaction
        "approvals": 2,  # tied to the card, and named by its pull request alone
        "observed": 1,
    }
    plans = _plans(engine, reads)
    for name in ("durations", "withdrawn", "redaction", "observed"):
        for plan in plans[name]:
            assert _uses(plan, NARROW), (name, plan)
    tied, by_pr = plans["approvals"]
    assert _uses(tied, NARROW), tied
    # Not a skip-scan of `ix_event_subject`, nor the project's messages by kind: the pull
    # request's own index, whose rows are the few that name one, whatever their distribution.
    assert _uses(by_pr, BY_PR) and "ANY(" not in by_pr, by_pr


def test_without_statistics_the_wide_index_takes_the_reads(seeded: tuple[Engine, str, int]) -> None:
    """The premise of the test above: on a database never analysed, the planner takes the wide
    index. When a SQLite release rates the two alike without statistics, this skips and the
    hub has nothing to correct."""
    engine, project_id, _ = seeded
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS sqlite_stat1")
    engine.dispose()
    plans = _plans(engine, _reads(engine, project_id))
    if not any(_uses(plan, WIDE) for plan in plans["durations"] + plans["withdrawn"]):
        pytest.skip("this SQLite picks the subject index without statistics")
    collect_statistics(engine)
    engine.dispose()
    after = _plans(engine, _reads(engine, project_id))
    assert not any(_uses(plan, WIDE) for plans_of in after.values() for plan in plans_of)


def test_an_analysis_that_stops_at_a_thousand_entries_is_misled_by_messages_without_subject(
    seeded: tuple[Engine, str, int],
) -> None:
    """Why the analysis reads everything: with `analysis_limit` 1000, the first thousand entries of
    the project in `ix_event_subject` are the `CHAT` messages whose subject is null, and the
    reads by subject lose their index."""
    engine, project_id, _ = seeded
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA analysis_limit=1000")
        conn.exec_driver_sql("ANALYZE")
    engine.dispose()
    plans = _plans(engine, _reads(engine, project_id))
    kept = [_uses(plan, NARROW) for plan in plans["durations"] + plans["withdrawn"]]
    if all(kept):
        pytest.skip("this SQLite's sampled analysis is not misled by them")
    assert not all(kept)


def _preset_limit(engine: Engine, limit: int, authorizer: Any = None) -> None:
    """Every connection the engine opens from now on starts with `analysis_limit` at `limit`, as a
    connection that another part of the process set up would, and with `authorizer` if given."""

    @event.listens_for(engine, "connect")
    def preset(dbapi_connection: sqlite3.Connection, _record: Any) -> None:
        dbapi_connection.execute(f"PRAGMA analysis_limit={limit}")
        if authorizer is not None:
            dbapi_connection.set_authorizer(authorizer)

    engine.dispose()  # the connections that follow are the ones that were set up


def _limit(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.exec_driver_sql("PRAGMA analysis_limit").scalar_one())


def test_the_analysis_is_in_full_whatever_limit_the_connection_had_and_leaves_it_as_it_was(
    seeded: tuple[Engine, str, int],
) -> None:
    engine, _, _ = seeded
    _preset_limit(engine, 73)
    collect_statistics(engine)
    assert _limit(engine) == 73  # the pooled connection goes back as it came
    with engine.connect() as conn:
        taken = conn.exec_driver_sql("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY 1, 2").all()
    # What an analysis without a limit writes, taken by a connection of its own.
    with sqlite3.connect(str(engine.url.database)) as reference:
        reference.execute("PRAGMA analysis_limit=0")
        reference.execute("DELETE FROM sqlite_stat1")
        reference.execute("ANALYZE")
        full = reference.execute("SELECT tbl, idx, stat FROM sqlite_stat1 ORDER BY 1, 2").fetchall()
    assert [tuple(row) for row in taken] == full
    assert any(row[0] == "event" for row in full)


def test_a_failing_analysis_is_logged_and_the_migrate_goes_on(
    migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only")

    def refuse(action: int, *_: Any) -> int:
        # `ANALYZE` then fails with a `DatabaseError`, as a damaged index would make it.
        return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ANALYZE else sqlite3.SQLITE_OK

    _preset_limit(migrated, 73, refuse)
    with caplog.at_level(logging.WARNING, logger="maity_hub.db"):
        migrate(migrated)
        collect_statistics(migrated)
    assert [r.getMessage() for r in caplog.records if "analyze after migrate failed" in r.message]
    assert _limit(migrated) == 73  # restored after the failure too


def test_a_limit_that_cannot_be_put_back_drops_the_connection(
    migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only")

    def refuse(action: int, name: Any = None, value: Any = None, *_: Any) -> int:
        # Reading the limit and lifting it pass; putting the value back does not.
        denied = action == sqlite3.SQLITE_PRAGMA and name == "analysis_limit" and value == "73"
        return sqlite3.SQLITE_DENY if denied else sqlite3.SQLITE_OK

    _preset_limit(migrated, 73, refuse)
    with caplog.at_level(logging.WARNING, logger="maity_hub.db"):
        collect_statistics(migrated)
    assert [r.getMessage() for r in caplog.records if "not restored" in r.message]
    # The next checkout is a new connection, which starts at the limit every one of the engine does,
    # not at the 0 this analysis set.
    assert _limit(migrated) == 73


@pytest.mark.parametrize("dialect", ["postgresql", "mariadb", "mysql"])
def test_another_engine_is_left_alone(dialect: str) -> None:
    engine = mock.Mock()
    engine.dialect.name = dialect
    collect_statistics(engine)
    engine.begin.assert_not_called()
    engine.connect.assert_not_called()


def test_indexed_by_names_the_index_on_sqlite_only() -> None:
    from sqlalchemy.dialects import mysql, postgresql
    from sqlalchemy.dialects import sqlite as sqlite_dialect

    from maity_hub.db import indexed_by

    e = t.event.c
    plain = select(e.seq).where(e.project_id == "p", e.review_pr == 7)
    hinted = indexed_by(plain, t.event, BY_PR)
    built = str(hinted.compile(dialect=sqlite_dialect.dialect()))
    assert f"FROM event INDEXED BY {BY_PR} WHERE" in built.replace("\n", " ").replace("  ", " ")
    for dialect in (postgresql.dialect(), mysql.dialect()):  # type: ignore[no-untyped-call]
        assert str(hinted.compile(dialect=dialect)) == str(plain.compile(dialect=dialect))
    assert hinted.compile(dialect=sqlite_dialect.dialect()).params == {
        "project_id_1": "p",
        "review_pr_1": 7,
    }
