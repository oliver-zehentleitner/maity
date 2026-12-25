"""The one row lock on a human, an agent profile or an organisation (`principal_locks`,
hub/context/persistence.md): which table each entry point locks, that the statement is the
plain `SELECT id … FOR UPDATE` its callers wrote inline before, what a missing row does, that the
kept delegations still take the same lock, and that no module writes the statement itself."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import NoResultFound

import maity_hub
from maity_hub import (
    briefing_firewall,
    cross_chats,
    limits,
    memory,
    namespace,
    principal_locks,
)
from maity_hub import tables as t
from maity_hub.auth import single_use
from maity_hub.notifications import records
from tests import flow
from tests.conftest import ClientFactory

SRC = Path(maity_hub.__file__).resolve().parent


class Stop(Exception):
    """The caller under test went on past its lock: nothing after it is looked at."""


class Recorder:
    """A stand-in connection: keeps each statement and which fetch ended it. No row is found.
    With `only_first`, the second statement raises `Stop`, for a caller whose lock comes first."""

    def __init__(self, only_first: bool = False) -> None:
        self.statements: list[Any] = []
        self.fetched: list[str] = []
        self.only_first = only_first

    def execute(self, statement: Any) -> Recorder:
        if self.only_first and self.statements:
            raise Stop
        self.statements.append(statement)
        return self

    def first(self) -> None:
        self.fetched.append("first")

    def one(self) -> None:
        self.fetched.append("one")
        raise NoResultFound


def sql(statement: Any) -> tuple[str, dict[str, Any]]:
    """The statement in SQLAlchemy's default dialect, on one line, and its bound values."""
    compiled = statement.compile()
    return " ".join(str(compiled).split()), dict(compiled.params)


def lock_of(table: str) -> str:
    return f"SELECT {table}.id FROM {table} WHERE {table}.id = :id_1 FOR UPDATE"


@pytest.mark.parametrize(
    ("principal_id", "table"),
    [
        ("hum-0123456789ab", "human"),
        ("agt-0123456789ab", "agent_profile"),
        ("org-0123456789ab", "org"),
        ("lt-7", "human"),  # an unknown prefix is a human's
        ("", "human"),
    ],
)
def test_lock_principal_locks_the_row_of_the_ids_kind(principal_id: str, table: str) -> None:
    conn: Any = Recorder()
    principal_locks.lock_principal(conn, principal_id)
    assert [sql(s) for s in conn.statements] == [(lock_of(table), {"id_1": principal_id})]
    assert conn.fetched == ["first"]


@pytest.mark.parametrize("human_id", ["hum-0123456789ab", "agt-0123456789ab", "org-0123456789ab"])
def test_lock_human_locks_the_human_table_whatever_the_id_looks_like(human_id: str) -> None:
    conn: Any = Recorder()
    principal_locks.lock_human(conn, human_id)
    assert [sql(s) for s in conn.statements] == [(lock_of("human"), {"id_1": human_id})]
    assert conn.fetched == ["first"]


@pytest.mark.parametrize("missing", ["hum-000000000000", "agt-000000000000", "org-000000000000"])
def test_a_missing_row_is_ignored_unless_it_must_exist(migrated: Engine, missing: str) -> None:
    with migrated.begin() as conn:
        principal_locks.lock_principal(conn, missing)
        principal_locks.lock_human(conn, missing)
        with pytest.raises(NoResultFound):
            principal_locks.lock_principal(conn, missing, must_exist=True)
        with pytest.raises(NoResultFound):
            principal_locks.lock_human(conn, missing, must_exist=True)


def test_a_row_that_exists_is_locked_without_an_error_under_must_exist(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    org_id = owner.post("/orgs", {"handle": "oz-team", "display_name": "OZ Team"}).json()["id"]
    with migrated.begin() as conn:
        principal_locks.lock_principal(conn, owner.id, must_exist=True)
        principal_locks.lock_human(conn, owner.id, must_exist=True)
        principal_locks.lock_principal(conn, org_id, must_exist=True)
        with pytest.raises(NoResultFound):  # an organisation's id names no human
            principal_locks.lock_human(conn, org_id, must_exist=True)


@pytest.mark.parametrize(
    ("table", "row_id"),
    [("human", "agt-0123456789ab"), ("agent_profile", "hum-0123456789ab"), ("org", "x")],
)
def test_lock_row_locks_the_table_it_is_given_whatever_the_id_looks_like(
    table: str, row_id: str
) -> None:
    conn: Any = Recorder()
    principal_locks.lock_row(conn, getattr(t, table), row_id)
    assert [sql(s) for s in conn.statements] == [(lock_of(table), {"id_1": row_id})]
    assert conn.fetched == ["first"]
    with pytest.raises(NoResultFound):
        principal_locks.lock_row(conn, getattr(t, table), row_id, must_exist=True)
    assert conn.fetched == ["first", "one"]
    with pytest.raises(AssertionError):  # the three principal tables, no other
        principal_locks.lock_row(conn, t.project, "prj-0123456789ab")


@pytest.mark.parametrize(
    ("owner_id", "table"),
    [
        ("hum-0123456789ab", "human"),
        ("org-0123456789ab", "org"),
        ("agt-0123456789ab", "org"),  # a cap's owner: a human by `hum-`, anything else an
        ("lt-7", "org"),  # organisation, not `lock_principal`'s mapping
        ("", "org"),
    ],
)
def test_a_caps_owner_lock_keeps_its_own_choice_of_table(owner_id: str, table: str) -> None:
    conn: Any = Recorder()
    limits.lock_owner(conn, owner_id)
    assert [sql(s) for s in conn.statements] == [(lock_of(table), {"id_1": owner_id})]
    assert conn.fetched == ["first"]


@pytest.mark.parametrize(
    ("owner_id", "table"),
    [
        ("hum-0123456789ab", "human"),
        ("org-0123456789ab", "org"),
        ("agt-0123456789ab", "human"),  # a namespace's owner: an organisation by `org-`,
        ("lt-7", "human"),  # anything else a human, not `lock_principal`'s mapping
    ],
)
def test_a_namespaces_lock_keeps_its_own_choice_of_table(owner_id: str, table: str) -> None:
    conn: Any = Recorder(only_first=True)
    with pytest.raises(Stop):
        namespace.taken(conn, owner_id, "slug")
    assert [sql(s) for s in conn.statements] == [(lock_of(table), {"id_1": owner_id})]
    assert conn.fetched == ["first"]


@pytest.mark.parametrize("agent_id", ["agt-0123456789ab", "hum-0123456789ab", "lt-7"])
def test_a_soul_write_locks_the_agent_profile_whatever_the_id_looks_like(agent_id: str) -> None:
    conn: Any = Recorder(only_first=True)
    by = memory.SoulAuthor("human", "hum-0123456789ab")
    with pytest.raises(Stop):
        memory.write_soul(conn, SimpleNamespace(id=agent_id), "text", by, None, None)
    assert [sql(s) for s in conn.statements] == [(lock_of("agent_profile"), {"id_1": agent_id})]
    assert conn.fetched == ["first"]


def test_the_kept_names_take_the_same_lock_as_before() -> None:
    """`limits.lock_owner`, `records.lock_human` and `lock_humans`, `single_use.lock_human` and
    `briefing_firewall.lock_humans` stay, as one-line callers: the table, the statement and
    whether a missing row raises are what each had inline."""
    conn: Any = Recorder()
    limits.lock_owner(conn, "hum-a")
    limits.lock_owner(conn, "org-a")
    records.lock_human(conn, "hum-b")
    records.lock_humans(conn, ["hum-d", "hum-c", "hum-d"])
    assert briefing_firewall.lock_humans(conn, ["hum-f", "hum-e", "hum-f"]) == ["hum-e", "hum-f"]
    assert [sql(s) for s in conn.statements] == [
        (lock_of("human"), {"id_1": "hum-a"}),
        (lock_of("org"), {"id_1": "org-a"}),
        (lock_of("human"), {"id_1": "hum-b"}),
        (lock_of("human"), {"id_1": "hum-c"}),
        (lock_of("human"), {"id_1": "hum-d"}),
        (lock_of("human"), {"id_1": "hum-e"}),
        (lock_of("human"), {"id_1": "hum-f"}),
    ]
    assert set(conn.fetched) == {"first"}  # none of them asks for the row to exist


def test_a_single_use_link_and_a_cross_chat_still_refuse_a_human_that_is_gone() -> None:
    """The two callers that ended in `.one()`: a missing human raises, on the `human` table."""
    for lock in (
        lambda conn: single_use.lock_human(conn, "hum-gone"),
        lambda conn: cross_chats.create(conn, "hum-gone", None, []),
    ):
        conn: Any = Recorder()
        with pytest.raises(NoResultFound):
            lock(conn)
        assert [sql(s) for s in conn.statements] == [(lock_of("human"), {"id_1": "hum-gone"})]
        assert conn.fetched == ["one"]


# A select of nothing but the id of a human, an agent profile or an organisation (or of a table
# picked into `table`), by that id alone, with a plain `with_for_update()`: the statement
# `principal_locks` holds. A lock with an argument (`key_share=True` in `chat_access`,
# `read=True`), a select of the row or of another column, and a second condition are other locks.
_TABLE = r"(?:t\.(?:human|agent_profile|org)|table)"
INLINE = re.compile(
    r"select\(\s*" + _TABLE + r"\.c\.id\s*\)\s*"
    r"\.where\(\s*" + _TABLE + r"\.c\.id\s*==\s*[\w.\[\]\"']+\s*\)\s*"
    r"\.with_for_update\(\s*\)"
)


def inline_locks(text: str) -> list[str]:
    return [" ".join(found.split()) for found in INLINE.findall(text)]


def test_the_guard_finds_the_statement_however_it_is_wrapped() -> None:
    for source, want in (
        ("conn.execute(select(t.human.c.id).where(t.human.c.id == human_id).with_for_update())", 1),
        ("select(t.org.c.id).where(t.org.c.id == owner_id).with_for_update()).first()", 1),
        (
            "conn.execute(\n        select(t.agent_profile.c.id)"
            ".where(t.agent_profile.c.id == agent.id).with_for_update()\n    )",
            1,
        ),
        ("conn.execute(select(table.c.id).where(table.c.id == owner_id).with_for_update())", 1),
        ("select(t.human.c.id)\n    .where(t.human.c.id == me)\n    .with_for_update()", 1),
        # other locks: a lock mode, the row itself, another column, a second condition, a table
        ("select(t.human.c.id).where(t.human.c.id == me).with_for_update(key_share=True)", 0),
        ("select(t.human.c.id).where(t.human.c.id == me).with_for_update(read=True)", 0),
        ("select(t.human).where(t.human.c.id == me).with_for_update()", 0),
        ("select(t.human.c.starred).where(t.human.c.id == human_id).with_for_update()", 0),
        (
            "select(t.org.c.id).where(t.org.c.id == i, t.org.c.deleted_at.is_(None))"
            ".with_for_update()",
            0,
        ),
        ("select(t.project.c.id).where(t.project.c.id == project_id).with_for_update()", 0),
    ):
        assert len(inline_locks(source)) == want, source


def test_no_module_but_principal_locks_writes_the_principal_row_lock() -> None:
    """Every caller goes through `principal_locks` (`lock_principal`, `lock_human`,
    `lock_row`); the one statement lives there. `chat_access`'s lock on the human row is
    another lock (`FOR NO KEY UPDATE`) and passes by its argument."""
    found = {
        path.relative_to(SRC).as_posix(): inline_locks(path.read_text(encoding="utf-8"))
        for path in sorted(SRC.rglob("*.py"))
    }
    found = {name: locks for name, locks in found.items() if locks}
    assert list(found) == ["principal_locks.py"], found
    assert len(found["principal_locks.py"]) == 1
    chat_access = (SRC / "chat_access.py").read_text(encoding="utf-8")
    assert ".with_for_update(key_share=True)" in chat_access
    assert "principal_locks" not in chat_access
