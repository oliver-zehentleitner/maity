"""docs/api.md §7 "An outside asker" (tsk-dd1epavb0306): the one SQL copy of the outside ask,
`request_sql.outside_ask` (the events, `events._outside_requests`) and `outside_ask_shape`
(the owner's count, `notifications.listing._open_personal`), decides every edge case as
`inbox.outside_ask` and `inbox.outside_ask_shape` do, on the engine the suite runs on
(SQLite here; PostgreSQL and MariaDB in CI).

The rows sit in a probe table with the request's own column types and no constraints, so
every column of the rule can be set alone, a placement, organisation or takeover included,
without the rows those keys point to. The same rows are read back for the Python rule."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Column, Engine, MetaData, Table, insert, select

from maity_hub import inbox, request_sql
from maity_hub import tables as t
from maity_hub.access import Membership

AGENT = "agt-asker"
OTHER_AGENT = "agt-other"
OWNER = "hum-owner"
MINE = 7  # the asking membership's id
OTHER = 8

COLUMNS = ("id", "personal", "to_kind", "to_profile", "asked_by", *inbox.OUTSIDE_ASK_EMPTY)

# The ask `create_request` files for the outside agent AGENT, member MINE.
ASK: dict[str, Any] = {
    "personal": True,
    "to_kind": "profile_owner",
    "to_profile": AGENT,
    "asked_by": MINE,
    **dict.fromkeys(inbox.OUTSIDE_ASK_EMPTY),
}

# Each edge case: what differs from ASK.
CASES: dict[str, dict[str, Any]] = {
    "the_ask": {},
    "not_personal": {"personal": False},
    "personal_null": {"personal": None},
    "to_a_human": {"to_kind": "human"},
    "to_owner": {"personal": False, "to_kind": "owner"},
    "to_another_profile": {"to_profile": OTHER_AGENT},
    "to_no_profile": {"to_profile": None},
    "asked_by_another": {"asked_by": OTHER},
    "asked_by_nobody": {"asked_by": None},
    "filed_by_hub": {"filed_by": "hub"},
    "on_behalf_of": {"on_behalf_of": MINE},
    "proposal": {"proposal": {"kind": "soul"}},
    "placement": {"placement_id": "plc-probe"},
    "org": {"org_id": "org-probe"},
    "takeover": {"takeover_id": "tko-probe"},
    "claim_notice": {"claim_notice": {"reason": "lapsed"}},
    "claim_request": {"claim_request_id": "clr-probe"},
}

# The readers: the asker, another outsider, the asker's id with another trust, a human row.
READERS: dict[str, SimpleNamespace] = {
    "asker": SimpleNamespace(id=MINE, trust="outside", agent_id=AGENT, human_id=None),
    "another_outsider": SimpleNamespace(
        id=OTHER, trust="outside", agent_id=OTHER_AGENT, human_id=None
    ),
    "asker_as_member": SimpleNamespace(id=MINE, trust="member", agent_id=AGENT, human_id=None),
    "outside_human": SimpleNamespace(id=MINE, trust="outside", agent_id=None, human_id=OWNER),
}

# What the readers' own asks are, by the contract: the asker's ask alone, nobody else's.
EXPECTED = {
    "asker": {"the_ask"},
    "another_outsider": set(),
    "asker_as_member": set(),
    "outside_human": set(),
}

# The shape alone, whoever asked: what the owner's count reads before its own side.
SHAPED = {"the_ask", "to_another_profile", "to_no_profile", "asked_by_another", "asked_by_nobody"}


@pytest.fixture
def probe(migrated: Engine) -> Iterator[tuple[Table, list[Any]]]:
    """The probe table with every case in it, and its rows as read back; dropped after."""
    meta = MetaData()
    table = Table(
        "outside_ask_probe",
        meta,
        *(Column(name, t.request.c[name].type, primary_key=name == "id") for name in COLUMNS),
    )
    meta.create_all(migrated)
    try:
        with migrated.begin() as conn:
            conn.execute(
                insert(table), [{**ASK, **over, "id": case} for case, over in CASES.items()]
            )
        with migrated.connect() as conn:
            rows = list(conn.execute(select(table)).all())
        yield table, rows
    finally:
        meta.drop_all(migrated)


def _sql(engine: Engine, table: Table, where: Any) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(select(table.c.id).where(where)).scalars())


@pytest.mark.parametrize("reader", READERS)
def test_the_sql_and_the_python_rule_agree_on_every_case(
    migrated: Engine, probe: tuple[Table, list[Any]], reader: str
) -> None:
    table, rows = probe
    row = READERS[reader]
    mine = Membership(project=None, row=row, kind="agent" if row.agent_id else "human")
    python = {r.id for r in rows if inbox.outside_ask(r, mine)}
    sql = _sql(migrated, table, request_sql.outside_ask(row, table.c))
    assert python == sql == EXPECTED[reader]


def test_the_shape_in_sql_and_in_python_agree_on_every_case(
    migrated: Engine, probe: tuple[Table, list[Any]]
) -> None:
    table, rows = probe
    python = {r.id for r in rows if inbox.outside_ask_shape(r)}
    sql = _sql(migrated, table, request_sql.outside_ask_shape(table.c))
    assert python == sql == SHAPED


def test_every_column_the_shape_leaves_empty_has_its_case() -> None:
    """A column added to `OUTSIDE_ASK_EMPTY` gets its case here, or this fails."""
    set_alone = {name for over in CASES.values() if len(over) == 1 for name in over}
    assert set(inbox.OUTSIDE_ASK_EMPTY) <= set_alone
