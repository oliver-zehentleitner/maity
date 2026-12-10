"""On SQLite the planner has statistics after `migrate`, so a wider index on `event` does not take
the reads that `ix_event_subject` serves (hub/context/persistence.md).

Without statistics SQLite rates an index by its leading equality columns alone. The index
`ix_event_project_kind_subject_seq` (project, kind, subject type, seq, subject id) has more of
them than `ix_event_subject` (project, subject type, subject id, seq), so three reads that name
a kind and a set of subjects went to it and walked every event of the kind. The reads are the
real ones, run on a seeded log: their statements are taken from what they send."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, select

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.db import collect_statistics, migrate
from maity_hub.export import _withdrawn_by
from maity_hub.jourfixe.redaction import _redaction_line
from maity_hub.swarm import Window, _durations
from tests import flow
from tests.conftest import ClientFactory

NARROW = "ix_event_subject"
WIDE = "ix_event_project_kind_subject_seq"
LOGGED = 1500  # cards, and as many requests, that the log holds
ASKED = 30  # those a read names: the ones closed in a window, the ones just withdrawn


@pytest.fixture
def seeded(make_client: ClientFactory, migrated: Engine) -> tuple[Engine, str]:
    """A migrated SQLite database with the wide index beside the narrow one and a log in which a
    kind is common and a subject is not: `LOGGED` cards and as many requests, with several events
    each."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("SQLite only: the other engines keep their statistics themselves")
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    with migrated.begin() as conn:
        project_id = str(conn.execute(select(t.project.c.id)).scalar_one())
        # What a later release adds to the table; the same statement whether or not this one has it.
        conn.exec_driver_sql(
            f"CREATE INDEX IF NOT EXISTS {WIDE} ON event "
            "(project_id, kind, subject_type, seq, subject_id)"
        )
        rows: list[dict[str, Any]] = []
        for n in range(LOGGED):
            for kind in ("task_created", "task_claimed") + ("task_reported",) * 6:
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
        conn.execute(insert(t.event), rows)
        conn.execute(
            insert(t.event),
            [_row(project_id, "event_redacted", "event", str(n)) for n in range(1, 50)],
        )
    return migrated, project_id


def _row(
    project_id: str, kind: str, subject_type: str, subject_id: str, redacted: bool = False
) -> dict[str, Any]:
    return {
        "project_id": project_id, "kind": kind, "subject_type": subject_type,
        "subject_id": subject_id, "audience": ["role:coder"], "payload": {},
        "redacted": redacted, "at": clock.now(),
    }  # fmt: skip


def _statements(engine: Engine, project_id: str) -> list[tuple[str, Any]]:
    """The statements that read `event` by its subject, as the three reads send them."""
    sent: list[tuple[str, Any]] = []

    def note(_c: Any, _cur: Any, statement: str, parameters: Any, *_: Any) -> None:
        if statement.lstrip().upper().startswith("SELECT") and "FROM event" in statement:
            sent.append((statement, parameters))

    ids = [f"tsk-{n:05d}" for n in range(ASKED)]
    cards = [SimpleNamespace(id=i, closed_at=clock.now()) for i in ids]
    requests = [SimpleNamespace(project_id=project_id, id=f"req-{n:05d}") for n in range(ASKED)]
    event.listen(engine, "before_cursor_execute", note)
    try:
        with engine.begin() as conn:
            window = Window(as_of=clock.now() + timedelta(days=1), reviews_since=None)
            _durations(conn, project_id, cards, dict.fromkeys(ids), window)
            _withdrawn_by(conn, requests, {1})
            # The first event of a request is a tombstone, so the read goes on to the notice.
            _redaction_line(conn, project_id, "req-00001")
    finally:
        event.remove(engine, "before_cursor_execute", note)
    return sent


def _indexes(engine: Engine, statements: list[tuple[str, Any]]) -> list[str]:
    """The index each statement's plan names."""
    chosen = []
    with engine.connect() as conn:
        for statement, parameters in statements:
            plan = conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters).all()
            using = [row[3] for row in plan if " event " in f" {row[3]} "]
            assert using, plan
            chosen.append(using[0])
    return chosen


def test_the_three_reads_by_subject_run_on_the_subject_index_after_migrate(
    seeded: tuple[Engine, str],
) -> None:
    engine, project_id = seeded
    migrate(engine)  # a release's `maity-hub migrate`, on a database that holds a log by now
    statements = _statements(engine, project_id)
    assert len(statements) >= 3
    for plan in _indexes(engine, statements):
        assert f"USING INDEX {NARROW} " in plan or f"USING COVERING INDEX {NARROW} " in plan, plan
        assert WIDE not in plan


def test_without_statistics_the_wide_index_takes_those_reads(seeded: tuple[Engine, str]) -> None:
    """The premise of the test above: on a database never analysed, the planner takes the wide
    index. When a SQLite release rates the two alike without statistics, this skips and the
    hub has nothing to correct."""
    engine, project_id = seeded
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE IF EXISTS sqlite_stat1")
    plans = _indexes(engine, _statements(engine, project_id))
    if not any(WIDE in plan for plan in plans):
        pytest.skip("this SQLite picks the subject index without statistics")
    collect_statistics(engine)
    assert not any(WIDE in plan for plan in _indexes(engine, _statements(engine, project_id)))


def test_another_engine_is_left_alone() -> None:
    from unittest import mock

    engine = mock.Mock()
    engine.dialect.name = "postgresql"
    collect_statistics(engine)
    engine.begin.assert_not_called()
