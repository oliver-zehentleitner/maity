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
        ('{"a": [1, 2]}', {"a": [1, 2]}),  # SQLite and MariaDB hand the text
        ({"a": [1, 2]}, {"a": [1, 2]}),  # PostgreSQL the decoded value
        ([1, "x"], [1, "x"]),
        (None, None),
        ("null", None),
    ],
)
def test_json_value_reads_a_json_column_the_same_on_every_engine(stored: Any, read: Any) -> None:
    assert helpers.json_value(stored) == read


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
