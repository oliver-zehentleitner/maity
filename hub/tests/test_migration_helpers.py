"""The helpers new data migrations import (`maity_hub.migrations.helpers`)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from alembic import op

from maity_hub.migrations import helpers


@pytest.mark.parametrize(
    ("stored", "read"),
    [
        ('{"a": [1, 2]}', {"a": [1, 2]}),  # a raw read's text on SQLite and MariaDB
        ('[1, "x"]', [1, "x"]),
        ('{"a":1,"b":null}', {"a": 1, "b": None}),  # MySQL/MariaDB text, compact
        (" [1, 2]\n", [1, 2]),  # PostgreSQL `::text` or a hand-written row, with spaces
        (b'{"a": 1}', {"a": 1}),
        ({"a": [1, 2]}, {"a": [1, 2]}),  # a typed read's decoded value
        ([1, "x"], [1, "x"]),
        ({}, {}),
        (None, None),  # SQL NULL
    ],
)
def test_json_value_reads_an_object_or_array_column_the_same_on_every_engine(
    stored: Any, read: Any
) -> None:
    assert helpers.json_value(stored) == read


@pytest.mark.parametrize(
    "stored",
    [
        "region-eu",  # a decoded JSON string, not JSON text: it would not decode
        "null",  # a decoded string that is JSON text of a scalar: it would become None
        "123",  # ... or an integer
        '"quoted"',  # the text of a JSON string
        "",
        123,  # a decoded scalar from a typed read
        True,
    ],
)
def test_json_value_refuses_what_is_no_object_or_array_rather_than_changing_it(
    stored: Any,
) -> None:
    with pytest.raises(ValueError, match="JSON object or array"):
        helpers.json_value(stored)


def test_a_typed_sqlite_read_of_an_object_column_reads_back_as_written(tmp_path: Any) -> None:
    """Through the hub's JSON type on SQLite, typed and raw, as the revisions read it."""
    import sqlalchemy as sa

    from maity_hub.types import JSON_VALUE

    engine = sa.create_engine(f"sqlite:///{tmp_path}/j.db")
    table = sa.Table("t", sa.MetaData(), sa.Column("id", sa.Integer), sa.Column("v", JSON_VALUE))
    with engine.begin() as conn:
        table.create(conn)
        conn.execute(sa.insert(table), [{"id": 1, "v": {"control": True}}, {"id": 2, "v": [1]}])
        typed = conn.execute(sa.select(table.c.v).order_by(table.c.id)).scalars().all()
        raw = conn.execute(sa.text("SELECT v FROM t ORDER BY id")).scalars().all()
    assert [helpers.json_value(v) for v in typed] == [{"control": True}, [1]]
    assert [helpers.json_value(v) for v in raw] == [{"control": True}, [1]]


class _Context:
    def __init__(self, dialect: str) -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self.blocks: list[str] = []

    def autocommit_block(self) -> Any:
        context = self

        class Block:
            def __enter__(self) -> None:
                context.blocks.append("enter")

            def __exit__(self, *_: Any) -> None:
                context.blocks.append("exit")

        return Block()


@pytest.mark.parametrize(
    ("dialect", "commits_alone"),
    [("mariadb", True), ("mysql", True), ("postgresql", False), ("sqlite", False)],
)
def test_each_batch_commits_alone_on_mariadb_only(
    dialect: str, commits_alone: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _Context(dialect)
    monkeypatch.setattr(op, "get_context", lambda: context, raising=False)
    ran: list[str] = []
    with helpers.each_batch_commits():
        ran.append("batch")
        assert context.blocks == (["enter"] if commits_alone else [])
    assert ran == ["batch"]
    assert context.blocks == (["enter", "exit"] if commits_alone else [])
