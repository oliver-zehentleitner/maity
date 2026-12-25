"""The cards whose current report names a pull request (`cards.naming_pr`, `cards.may_name_pr`)
and the cards a merge item links (`ticker.linked_cards`), read narrowed in SQL (tsk-es10trywfqs7).

`old_naming_pr` and `old_linked_cards` are the two reads as they stood before the narrowing:
every reported card, or every card, compared in Python. The tests hold the narrowed reads to
them row for row and in the same order on one world of cards, a float `7.0`, a string `"7"`
and numbers at and past the bound where the narrowing stops included, so that a stored form
the SQL condition would drop fails here on whichever engine the suite runs on."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Connection, Engine, select

from maity_hub import cards, ticker
from maity_hub import tables as t
from tests import factory
from tests.statements import listening

BOUND = cards.NARROWED_BELOW
NUMBERS = [1, 7, 70, 71, BOUND - 1, BOUND, 10**20]


def old_naming_pr(conn: Connection, project_id: str, number: int) -> list[Any]:
    rows = conn.execute(
        select(t.card).where(t.card.c.project_id == project_id, t.card.c.report.is_not(None))
    )
    return [row for row in rows if cards.pr_number(row) == number]


def old_linked_cards(conn: Connection, project_id: str, number: int, head: str | None) -> list[Any]:
    rows = conn.execute(
        select(t.card)
        .where(t.card.c.project_id == project_id)
        .order_by(t.card.c.created_at, t.card.c.id)
    ).all()
    found = []
    for card in rows:
        report_pr = cards.pr_number(card)
        branch = (card.checkpoint or {}).get("branch")
        typed = [p.get("number") for p in (card.release_data or {}).get("pull_requests_typed", [])]
        if report_pr == number or (head is not None and branch == head) or number in typed:
            found.append(card)
        if len(found) == ticker.LINKED_MAX:
            break
    return found


def selects(statements: list[str]) -> list[str]:
    """The reads among them: SQLite opens the transaction with a statement of its own."""
    return [s for s in statements if s.lstrip().upper().startswith("SELECT")]


def reported(number: Any) -> dict[str, Any]:
    return {"summary": "done", "pr": {"number": number, "url": "u", "head": "h"}}


@pytest.fixture
def world(migrated: Engine) -> tuple[str, str]:
    """A project with cards in every shape a report's `pr.number` can take, and a second
    project whose card names the same pull request."""
    project_id = factory.project(migrated, "naming")
    other_id = factory.project(migrated, "elsewhere")
    human = factory.human(migrated, "writer")
    member = factory.membership(migrated, project_id, human_id=human)
    elsewhere = factory.membership(migrated, other_id, human_id=human)
    for number in NUMBERS:
        factory.card(migrated, project_id, member, report=reported(number))
    for value in (7.0, "7", float(BOUND - 1), True):
        factory.card(migrated, project_id, member, report=reported(value))
    factory.card(migrated, project_id, member, report={"summary": "no pull request"})
    factory.card(migrated, project_id, member, report={"summary": "none", "pr": None})
    factory.card(migrated, project_id, member)  # no report at all
    factory.card(migrated, project_id, member, status="done", report=reported(7))
    factory.card(migrated, project_id, member, checkpoint={"branch": "coder/seven"})
    factory.card(migrated, project_id, member, checkpoint={"branch": 7})
    factory.card(
        migrated,
        project_id,
        member,
        kind="release",
        release_data={"pull_requests_typed": [{"number": 7}, {"number": 71}]},
    )
    factory.card(migrated, project_id, member, kind="release", release_data={})
    factory.card(migrated, other_id, elsewhere, report=reported(7))
    return project_id, other_id


@pytest.mark.parametrize("number", [*NUMBERS, 2, 8])
def test_naming_pr_finds_what_the_python_scan_found(
    migrated: Engine, world: tuple[str, str], number: int
) -> None:
    project_id, _ = world
    with migrated.connect() as conn:
        found = [row.id for row in cards.naming_pr(conn, project_id, number)]
        expected = [row.id for row in old_naming_pr(conn, project_id, number)]
    assert sorted(found) == sorted(expected)


def test_naming_pr_finds_by_number_and_ignores_the_rest(
    migrated: Engine, world: tuple[str, str]
) -> None:
    project_id, other_id = world
    with migrated.connect() as conn:
        found = cards.naming_pr(conn, project_id, 7)
        elsewhere = cards.naming_pr(conn, other_id, 7)
    # 7, the float 7.0 and the done card; not 70 or 71, not the string "7", not a report
    # without a pull request, not the other project's card.
    assert sorted(cards.pr_number(row) for row in found) == [7, 7, 7]
    assert {row.status for row in found} == {"open", "done"}
    assert len(elsewhere) == 1


def test_may_name_pr_narrows_the_read_in_sql(migrated: Engine, world: tuple[str, str]) -> None:
    project_id, _ = world
    with migrated.connect() as conn:
        read = conn.execute(
            select(t.card.c.report).where(t.card.c.project_id == project_id, cards.may_name_pr(7))
        ).all()
        everything = conn.execute(
            select(t.card.c.id).where(t.card.c.project_id == project_id, cards.may_name_pr(BOUND))
        ).all()
        total = conn.execute(select(t.card.c.id).where(t.card.c.project_id == project_id)).all()
    # The three cards that name 7, and the string "7" the Python comparison then drops.
    assert sorted(repr(row.report["pr"]["number"]) for row in read) == [
        "'7'", "7", "7", "7.0",
    ]  # fmt: skip
    assert len(everything) == len(total)  # from the bound on, nothing is narrowed


def test_naming_pr_reads_in_one_statement(migrated: Engine, world: tuple[str, str]) -> None:
    project_id, _ = world
    statements: list[str] = []
    with (
        migrated.connect() as conn,
        listening(migrated, lambda _c, _cur, statement, *_: statements.append(statement)),
    ):
        cards.naming_pr(conn, project_id, 7)
    assert len(selects(statements)) == 1


@pytest.mark.parametrize(
    ("number", "head"),
    [(7, None), (7, "coder/seven"), (71, None), (70, "7"), (2, "coder/seven"), (10**20, None)],
)
def test_linked_cards_finds_what_the_full_scan_found(
    migrated: Engine, world: tuple[str, str], number: int, head: str | None
) -> None:
    project_id, _ = world
    with migrated.connect() as conn:
        found = [row.id for row in ticker.linked_cards(conn, project_id, number, head)]
        expected = [row.id for row in old_linked_cards(conn, project_id, number, head)]
    assert found == expected
    assert found


def test_linked_cards_stops_at_its_cap_oldest_first(migrated: Engine) -> None:
    project_id = factory.project(migrated, "many")
    member = factory.membership(migrated, project_id, human_id=factory.human(migrated, "many"))
    for _ in range(ticker.LINKED_MAX + 3):
        factory.card(migrated, project_id, member, report=reported(9))
    with migrated.connect() as conn:
        found = [row.id for row in ticker.linked_cards(conn, project_id, 9, None)]
        expected = [row.id for row in old_linked_cards(conn, project_id, 9, None)]
    assert found == expected
    assert len(found) == ticker.LINKED_MAX


def test_linked_cards_reads_no_card_text(migrated: Engine, world: tuple[str, str]) -> None:
    project_id, _ = world
    statements: list[str] = []
    with (
        migrated.connect() as conn,
        listening(migrated, lambda _c, _cur, statement, *_: statements.append(statement)),
    ):
        ticker.linked_cards(conn, project_id, 7, "coder/seven")
    [read] = selects(statements)
    assert "title" not in read and "body" not in read
