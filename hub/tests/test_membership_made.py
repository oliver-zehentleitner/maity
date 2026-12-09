"""`start_tabs.membership_made` (docs/api.md §5.1 "Start tabs", "Stars"): every place that makes
a human's membership (an accepted invitation, an organisation's owner in its project, a new
project) locks the human's row for its two lists of tabs once and writes them at most once.

What is counted: the statements of the one call that makes the membership, by their clause, so
the count is the same on SQLite (which renders no `FOR UPDATE`) as on the servers. It shows
how many statements ask for the row lock and how many write the lists, not that a second
transaction waits: no test here runs two connections."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine, Select, Update, select

from maity_hub import start_tabs
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import listening
from tests.test_invitations import accept, issue, token_of
from tests.test_orgs import team

LISTS = {"start_tabs", "starred"}


@pytest.fixture
def make_client(make_client: ClientFactory) -> ClientFactory:
    """Every hub here serves public pages: while it serves none, nothing can be starred."""
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin, whose public projects others star and join."""
    return flow.human(make_client, migrated)


@pytest.fixture
def reader(make_client: ClientFactory, migrated: Engine, owner: flow.Human) -> flow.Human:
    return flow.human(make_client, migrated, "reader")


def _public(human: flow.Human, slug: str) -> str:
    return str(flow.project(human, slug, public_page="on")["id"])


def _set(human: flow.Human, tabs: list[str] | None, stars: list[str]) -> None:
    done = human.patch("/me", {"start_tabs": tabs, "starred": stars})
    assert done.status_code == 200, done.text


def _stored(engine: Engine, human_id: str) -> tuple[Any, Any]:
    """`(start_tabs, starred)` as the human's row holds them."""
    with engine.connect() as conn:
        row = conn.execute(
            select(t.human.c.start_tabs, t.human.c.starred).where(t.human.c.id == human_id)
        ).one()
    return row.start_tabs, row.starred


def _on_the_lists(engine: Engine, call: Callable[[], Any]) -> tuple[list[Any], list[Any]]:
    """What `call` sends for the two lists: the columns of each `SELECT … FOR UPDATE` on `human`
    that reads one of them, and the lists each `UPDATE` of `human` sets. Every other lock or
    write of the row (the call's other steps) is left out."""
    locks: list[Any] = []
    writes: list[Any] = []

    def heard(conn: Any, cursor: Any, sql: Any, parameters: Any, context: Any, many: Any) -> None:
        compiled = getattr(context, "compiled", None)
        clause = getattr(compiled, "statement", None)
        if isinstance(clause, Select) and clause._for_update_arg is not None:
            if t.human in clause.get_final_froms():
                read = {column.name for column in clause.selected_columns} & LISTS
                if read:
                    locks.append(sorted(read))
        elif isinstance(clause, Update) and clause.table is t.human:
            assert compiled is not None
            written = set(compiled.params) & LISTS
            if written:
                writes.append(sorted(written))

    with listening(engine, heard):
        call()
    return locks, writes


BOTH = [["starred", "start_tabs"]]


def test_an_accepted_invitation_locks_the_row_once_and_writes_both_lists_once(
    migrated: Engine, owner: flow.Human, reader: flow.Human
) -> None:
    maity = _public(owner, "maity")  # the project of the invitation helpers
    other = _public(owner, "other")
    mine = _public(reader, "mine")
    _set(reader, [mine], [other, maity])
    token = token_of(issue(owner))

    def join() -> None:
        joined = accept(reader, token)
        assert joined.status_code in (200, 201), joined.text

    sent = _on_the_lists(migrated, join)
    assert _stored(migrated, reader.id) == ([mine, maity], [other])  # as before the one hook
    assert sent == (BOTH, BOTH)


def test_an_organisations_new_owner_locks_the_row_once_and_writes_both_lists_once(
    make_client: ClientFactory, migrated: Engine, owner: flow.Human
) -> None:
    _, people = team(make_client, migrated, owner)
    admin = people["admin"]
    made = owner.post(
        "/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team", "public_page": "on"}
    )
    assert made.status_code in (200, 201), made.text
    shop = made.json()["id"]
    own = _public(admin, "own")
    _set(admin, [own], [shop])

    def raise_to_owner() -> None:
        done = owner.patch(f"/orgs/oz-team/members/{admin.id}", {"role": "owner"})
        assert done.status_code == 200, done.text

    sent = _on_the_lists(migrated, raise_to_owner)
    assert _stored(migrated, admin.id) == ([own, shop], [])  # as before the one hook
    assert sent == (BOTH, BOTH)


def test_a_new_project_locks_the_row_once_and_leaves_the_stars(
    migrated: Engine, owner: flow.Human, reader: flow.Human
) -> None:
    other = _public(owner, "other")
    mine = _public(reader, "mine")
    _set(reader, [mine], [other])
    made: dict[str, Any] = {}

    def create() -> None:
        made.update(flow.project(reader, "second"))

    sent = _on_the_lists(migrated, create)
    assert _stored(migrated, reader.id) == ([mine, made["id"]], [other])  # as before
    assert sent == (BOTH, [["start_tabs"]])


def test_with_no_list_set_and_no_star_the_row_is_locked_once_and_not_written(
    migrated: Engine, owner: flow.Human, reader: flow.Human
) -> None:
    _public(owner, "maity")
    token = token_of(issue(owner))

    def join() -> None:
        joined = accept(reader, token)
        assert joined.status_code in (200, 201), joined.text

    sent = _on_the_lists(migrated, join)
    assert _stored(migrated, reader.id) == (None, None)  # as before the one hook
    assert sent == (BOTH, [])


def test_who_left_is_no_member_for_either_list(
    migrated: Engine, owner: flow.Human, reader: flow.Human
) -> None:
    """`start_tabs.memberships`, the one reader behind both `PATCH /me` checks: a membership
    that ended is none, so the project is refused as a start tab and accepted as a star."""
    maity = _public(owner, "maity")
    joined = accept(reader, token_of(issue(owner)))
    assert joined.status_code in (200, 201), joined.text
    assert reader.patch("/me", {"start_tabs": [maity]}).status_code == 200
    as_star = reader.patch("/me", {"starred": [maity]})
    assert as_star.status_code == 400, as_star.text
    assert as_star.json()["error"]["details"]["fields"] == {"starred": "member"}
    left = reader.delete(f"/projects/maintainer/maity/members/{reader.id}")  # leaving (§6.2)
    assert left.status_code == 200, left.text
    as_tab = reader.patch("/me", {"start_tabs": [maity]})
    assert as_tab.status_code == 400, as_tab.text
    assert as_tab.json()["error"]["details"]["fields"] == {"start_tabs": "not_a_member"}
    assert reader.patch("/me", {"starred": [maity]}).status_code == 200
    with migrated.connect() as conn:
        ended = conn.execute(
            select(t.membership.c.active, t.membership.c.removed_at).where(
                t.membership.c.human_id == reader.id, t.membership.c.project_id == maity
            )
        ).one()
    assert ended.active is None and ended.removed_at is not None  # written together (§6.2)


def test_only_the_list_that_changes_is_written_and_the_last_star_leaves_an_empty_list(
    migrated: Engine, owner: flow.Human, reader: flow.Human
) -> None:
    """The hook itself, on rows as `PATCH /me` stores them: a star alone is dropped with
    `start_tabs` left `null`, and a set list is written again with the project at its end."""
    maity = _public(owner, "maity")
    mine = _public(reader, "mine")
    _set(reader, None, [maity])

    def made(project_id: str) -> Callable[[], None]:
        def call() -> None:
            with migrated.begin() as conn:
                start_tabs.membership_made(conn, reader.id, project_id)

        return call

    assert _on_the_lists(migrated, made(maity)) == (BOTH, [["starred"]])
    assert _stored(migrated, reader.id) == (None, [])
    _set(reader, [mine], [])
    assert _on_the_lists(migrated, made(mine)) == (BOTH, [["start_tabs"]])
    assert _stored(migrated, reader.id) == ([mine], [])
    with migrated.begin() as conn:
        start_tabs.membership_made(conn, "hum-nobody", mine)  # no such row: nothing to do
