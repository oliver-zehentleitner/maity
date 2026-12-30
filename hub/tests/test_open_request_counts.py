"""The open requests addressed to a human in each project (`GET /me` `projects[].open_requests`,
`GET /bootstrap`'s `me`, the bell's `by_project.inbox`) cost the same statements for 1 project
as for 5 (tsk-m49x61yesmb6, PR B): the open requests of all the human's projects are read in one
statement for every `chunks.CHUNK` memberships and decided per membership in Python, by
`inbox.addressed_to` as before, on the membership row that same statement reads. Each count
stays what `GET …/requests?to=me` lists, also when a demotion commits while `/me` is read.

Measured on SQLite before the change, for 1 and 5 projects: `GET /me` 16 and 28 statements,
`GET /bootstrap` 26 and 38, the bell's own reads of the open requests 3 and 15. After it: 14,
24 and 1, each the same for both. (The bell's derivation still reads each project's events:
the bell as a whole is not measured here.)"""

from __future__ import annotations

import traceback
from importlib import import_module
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, select, update

from maity_hub import chunks, clock, inbox, namespace
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import owner as owner  # noqa: F401  (the fixture)
from tests.list_rows import project_of
from tests.statements import counts, counts_for, in_lists, listening
from tests.test_me import _request
from tests.test_personal_requests import _file

PROJECT = "/projects/maintainer/maity"


def _membership_id(engine: Engine, project_id: str, human_id: str) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == human_id,
                t.membership.c.active.is_(True),
            )
        ).scalar_one()
    return found


def _asked(engine: Engine, project_id: str, asker: int) -> None:
    """One open request to the owner, one to the admins (not the owner's), one answered."""
    _request(engine, project_id, asker, to_kind="owner")
    _request(engine, project_id, asker, to_kind="role", to_role="trust:admin")
    _request(engine, project_id, asker, to_kind="owner", status="answered")


def _projects(engine: Engine, human_id: str) -> Any:
    def grow(n: int) -> None:
        for _ in range(n):
            project_id = factory.project(engine, f"p-{new_id('project')[4:]}".lower())
            _asked(engine, project_id, factory.membership(engine, project_id, human_id=human_id))

    return grow


def _inbox_reads(engine: Engine, call: Any) -> int:
    """The statements `call` sends from `inbox`'s count of open requests."""
    seen = [0]

    def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        stack = traceback.extract_stack()
        if counts(statement) and any(
            f.filename.endswith("inbox.py") and f.name.startswith("open_requests") for f in stack
        ):
            seen[0] += 1

    with listening(engine, count, async_engines=False):
        answer = call()
    assert answer.status_code == 200, answer.text
    return seen[0]


# --- the statements -----------------------------------------------------------------------


def test_me_costs_the_same_for_1_and_5_projects(owner: flow.Human, migrated: Engine) -> None:
    project_id = project_of(migrated)
    _asked(migrated, project_id, _membership_id(migrated, project_id, owner.id))
    one, five = counts_for(
        migrated, lambda: owner.get("/me"), _projects(migrated, owner.id), have=1
    )
    assert one == five, (one, five)
    assert [p["open_requests"] for p in owner.get("/me").json()["projects"]] == [1] * 5


def test_bootstrap_costs_the_same_for_1_and_5_projects(owner: flow.Human, migrated: Engine) -> None:
    project_id = project_of(migrated)
    _asked(migrated, project_id, _membership_id(migrated, project_id, owner.id))
    one, five = counts_for(
        migrated, lambda: owner.get("/bootstrap"), _projects(migrated, owner.id), have=1
    )
    assert one == five, (one, five)
    me = owner.get("/bootstrap").json()["me"]["body"]
    assert [p["open_requests"] for p in me["projects"]] == [1] * 5


def test_the_bell_reads_the_open_requests_the_same_for_1_and_5_projects(
    owner: flow.Human, migrated: Engine
) -> None:
    """The bell's derivation reads each project's events; its count of the open requests
    reads them for all projects at once."""
    project_id = project_of(migrated)
    _asked(migrated, project_id, _membership_id(migrated, project_id, owner.id))
    grow = _projects(migrated, owner.id)

    def call() -> Any:
        return owner.get("/me/notifications", params={"limit": 1})

    found = []
    for more in (0, 4):
        grow(more)
        found.append(_inbox_reads(migrated, call))
    assert found[0] == found[1], found
    by_project = call().json()["by_project"]
    assert [entry["inbox"] for entry in by_project.values()] == [1] * 5


# --- the count is the listing's --------------------------------------------------------------


def _listed_to_me(who: Any, project: str) -> int:
    answer = who.get(f"/projects/{project}/requests", params={"limit": 200})
    assert answer.status_code == 200, answer.text
    return len(answer.json()["items"])


def _plain(engine: Engine, membership_id: int) -> Membership:
    with engine.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
        project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    return Membership(project, row, "agent" if row.agent_id else "human")


def test_each_count_is_what_the_listing_lists_to_me(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An owner, an admin, a member, a human proxy and an agent, with requests addressed to
    each of them, to their roles, to others, forwarded, to the admins' pool, held, covered,
    answered and personal: each count is the listing's `to=me`, on `GET /me`, on the bell and
    from `inbox.open_requests`."""
    project_id = project_of(migrated)
    asker = factory.agent(migrated, project_id, owner.id)
    admin = flow.human(make_client, migrated, "anna")
    member = flow.human(make_client, migrated, "bert")
    proxy = flow.human(make_client, migrated, "pat")
    ids = {
        "owner": _membership_id(migrated, project_id, owner.id),
        "admin": factory.membership(migrated, project_id, "coder", "admin", human_id=admin.id),
        "member": factory.membership(migrated, project_id, "member", human_id=member.id),
        "proxy": factory.membership(migrated, project_id, "proxy", human_id=proxy.id),
    }
    stored = factory.agent(migrated, project_id, owner.id, "reviewer")
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    ids["agent"] = stored.membership_id
    by = asker.membership_id
    for who in ids.values():
        _request(migrated, project_id, by, to_kind="member", to_member=who)
        _request(migrated, project_id, by, to_kind="member", to_member=who, status="withdrawn")
    for role in ("trust:owner", "trust:admin", "role:coder", "role:proxy", "role:reviewer"):
        _request(migrated, project_id, by, to_kind="role", to_role=role)
    _request(migrated, project_id, by, to_kind="owner")  # the proxy relays it too
    _request(migrated, project_id, by, to_kind="owner", holder_member=ids["admin"])
    _request(migrated, project_id, by, to_kind="member", to_member=ids["owner"], holder_pool=True)
    _request(
        migrated, project_id, by, to_kind="member", to_member=ids["agent"], held=[stored.agent_id]
    )
    _request(
        migrated,
        project_id,
        by,
        to_kind="member",
        to_member=ids["member"],
        cover={"for": member.id, "by": admin.id, "since": "2026-12-01T00:00:00Z"},
    )
    _file(migrated, asker.agent_id)  # personal, to the owner: never a project's count
    readers: dict[str, Any] = {
        "owner": owner,
        "admin": admin,
        "member": member,
        "proxy": proxy,
        "agent": agent,
    }
    expected = {name: _listed_to_me(who, "maintainer/maity") for name, who in readers.items()}
    assert all(expected.values()), expected  # each reader has requests of its own
    plain = {name: _plain(migrated, membership_id) for name, membership_id in ids.items()}
    with migrated.connect() as conn:
        for name, mine in plain.items():
            assert inbox.open_requests(conn, mine) == expected[name], name
    for name in ("owner", "admin", "member", "proxy"):
        reader = readers[name]
        [listed] = reader.get("/me").json()["projects"]
        assert listed["open_requests"] == expected[name], name
        bell = reader.get("/me/notifications", params={"limit": 1}).json()["by_project"]
        # The bell adds the open personal requests of the project to its count: the owner's one.
        personal = 1 if name == "owner" else 0
        assert bell["maintainer/maity"]["inbox"] == expected[name] + personal, (name, bell)


# --- the membership the count reads -------------------------------------------------------


def _demote(engine: Engine, membership_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == membership_id)
            .values(trust="member", role="coder", role_base="coder")
        )


def _admin_with_requests(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> tuple[flow.Human, int, int, str]:
    """An admin of `maity` with one request to the admins and one to itself in person."""
    project_id = project_of(migrated)
    admin = flow.human(make_client, migrated, "anna")
    admin_id = factory.membership(migrated, project_id, "coder", "admin", human_id=admin.id)
    asker = factory.agent(migrated, project_id, owner.id).membership_id
    _request(migrated, project_id, asker, to_kind="role", to_role="trust:admin")
    _request(migrated, project_id, asker, to_kind="member", to_member=admin_id)
    return admin, admin_id, asker, project_id


def test_the_count_follows_the_membership_as_its_own_read_sees_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The count decides on the membership read with the requests: demoted, the admin no
    longer counts what goes to the admins, nor a request to them filed after; removed, the
    membership counts nothing."""
    admin, admin_id, asker, project_id = _admin_with_requests(owner, make_client, migrated)
    with migrated.connect() as conn:
        assert inbox.open_requests_of(conn, [admin_id]) == {admin_id: 2}
        # A membership named twice is counted once.
        assert inbox.open_requests_of(conn, [admin_id, admin_id]) == {admin_id: 2}
    _demote(migrated, admin_id)
    _request(migrated, project_id, asker, to_kind="role", to_role="trust:admin")
    listed = _listed_to_me(admin, "maintainer/maity")
    assert listed == 1  # the one to it in person
    with migrated.connect() as conn:
        assert inbox.open_requests_of(conn, [admin_id]) == {admin_id: listed}
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == admin_id)
            .values(active=None, removed_at=clock.now())
        )
    with migrated.connect() as conn:
        assert inbox.open_requests_of(conn, [admin_id]) == {admin_id: 0}


def test_me_counts_on_the_membership_as_its_count_reads_it(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review of #2745, on every engine: between `/me`'s read of the list of projects and
    its count, the admin is demoted and a request to the admins is filed, in `/me`'s own
    transaction (a hook on the read in between, `namespace.full_names`), so SQLite sees it too.
    The count decides on the membership as the count's own statement reads it: the demoted
    member's, which no request to the admins reaches, not the admin's of the list."""
    admin, admin_id, asker, project_id = _admin_with_requests(owner, make_client, migrated)
    real = namespace.full_names
    fired: list[bool] = []

    def full_names(conn: Any, project_ids: Any) -> Any:
        if not fired and any(f.name == "_human_projects" for f in traceback.extract_stack()):
            fired.append(True)
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == admin_id)
                .values(trust="member", role="coder", role_base="coder")
            )
            conn.execute(
                insert(t.request).values(
                    id=new_id("request"),
                    project_id=project_id,
                    **{"class": "decision"},
                    title="?",
                    options=[],
                    priority="normal",
                    asked_by=asker,
                    while_open="wait",
                    status="open",
                    created_at=clock.now(),
                    to_kind="role",
                    to_role="trust:admin",
                )
            )
        return real(conn, project_ids)

    monkeypatch.setattr(namespace, "full_names", full_names)
    answered = admin.get("/me")
    monkeypatch.undo()
    assert fired, "the hook between the list and the count did not run"
    assert answered.status_code == 200, answered.text
    [listed] = answered.json()["projects"]
    assert listed["trust"] == "admin"  # the list as it was read, before the demotion
    # Only the request to it in person: neither of the two to the admins.
    assert listed["open_requests"] == _listed_to_me(admin, "maintainer/maity") == 1


def test_a_demotion_while_me_is_read_counts_as_the_demoted_member(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The review of #2745: the admin is demoted, and a request to the admins filed, after
    `/me` read the list of projects and before it counts their requests. The count is what the
    demoted member's own `to=me` lists, not the admin's. Under READ COMMITTED alone: SQLite
    reads the whole call from one snapshot, and a second writer between two of its statements
    is what the test needs (as in `test_project_read_statements`)."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("a commit between two statements of a call needs a second writer")
    admin, admin_id, asker, project_id = _admin_with_requests(owner, make_client, migrated)
    fired: list[str] = []

    def demote(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        # Another session demotes the admin right after `/me` read its list of projects.
        if fired or not any(f.name == "_human_projects" for f in traceback.extract_stack()):
            return
        if "project_id" in statement and "slug" in statement:
            fired.append(statement)
            _demote(migrated, admin_id)
            _request(migrated, project_id, asker, to_kind="role", to_role="trust:admin")

    event.listen(migrated, "after_cursor_execute", demote)
    try:
        answered = admin.get("/me")
    finally:
        event.remove(migrated, "after_cursor_execute", demote)
    assert fired, "the list of projects was not read"
    assert answered.status_code == 200, answered.text
    [listed] = answered.json()["projects"]
    assert listed["trust"] == "admin"  # the list as it was read, before the demotion
    assert listed["open_requests"] == _listed_to_me(admin, "maintainer/maity") == 1


# --- the IN lists in chunks ---------------------------------------------------------------


def test_many_projects_are_counted_in_chunks_alike(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = project_of(migrated)
    _asked(migrated, project_id, _membership_id(migrated, project_id, owner.id))
    _projects(migrated, owner.id)(4)
    by_default = owner.get("/me").json()["projects"]
    monkeypatch.setattr(chunks, "CHUNK", 2)
    widths: list[int] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        stack = traceback.extract_stack()
        if any(f.filename.endswith("inbox.py") and f.name == "open_requests_of" for f in stack):
            widths.append(max(in_lists(statement), default=0))

    with listening(migrated, heard, async_engines=False):
        in_twos = owner.get("/me").json()["projects"]
    assert in_twos == by_default
    assert [p["open_requests"] for p in in_twos] == [1] * 5
    assert widths == [2, 2, 1], widths  # 5 projects in chunks of 2


def test_an_in_list_is_measured_with_every_kind_of_placeholder() -> None:
    """`statements.in_lists` counts a qmark list and a list of named placeholders alike."""
    statement = select(t.request.c.id).where(
        t.request.c.project_id.in_(["a", "b", "c"]), t.request.c.status == "open"
    )
    for name in ("sqlite", "postgresql", "mysql"):
        dialect = import_module(f"sqlalchemy.dialects.{name}").dialect()
        text = str(statement.compile(dialect=dialect, compile_kwargs={"render_postcompile": True}))
        assert in_lists(text) == [3], text
