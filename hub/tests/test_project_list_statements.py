"""`GET /projects` and an agent profile's allowed projects cost the same statements for 1 row as
for 5 (tsk-m49x61yesmb6): the list reads the caller's memberships and the storage figures once
for every listed project, and `allowed_projects` reads the handles of every owner a project's
names go back to at once, and resolves `allowed_in` once for every profile. Each list answers as
before: an entry equals the project's own read by the same caller, for an owner, a member, a
proxy and an agent attached to several projects; an attached membership that is no longer
active stays listed, without a membership.

Measured on SQLite before the change, for 1 and 5 rows: the list cost an owner 16 and 60
statements, a member 13 and 45, an agent instance 16 and 56; a project's names with 1 and 5
aliases 7 and 15; `allowed_in` 7 and 35. After it: 9, 6 and 7, 5, 5, each the same for both
(the names 6 since their aliases include an organisation's from the first on: one read of the
organisations' current handles more, at both sizes).
A project with the restricted setting still reads its set per row (`restricted.served`): these
lists are measured without one.

Every new IN list goes through `chunks.chunks` (a transfer history, a namespace's projects and
an instance's attachments have no bound): with `chunks.CHUNK` lowered to 2 the reads take more
statements and answer the same."""

from __future__ import annotations

import traceback
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import allowed_projects, attachments, chunks, clock, handles, limits, namespace
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import owner as owner  # noqa: F401  (the fixture)
from tests.list_rows import project_of
from tests.statements import count_answer, counts, counts_for, in_lists, listening

PROJECT = "/projects/maintainer/maity"
NOBODY_BUT = {"mode": "nobody_except", "members": []}


def _new_project(engine: Engine) -> str:
    project_id: str = factory.project(engine, f"p-{new_id('project')[4:]}".lower())
    return project_id


def _projects(engine: Engine, human_id: str, role: str) -> Any:
    def grow(n: int) -> None:
        for _ in range(n):
            factory.membership(engine, _new_project(engine), role, human_id=human_id)

    return grow


def _listed(who: Any) -> list[dict[str, Any]]:
    answer = who.get("/projects")
    assert answer.status_code == 200, answer.text
    items: list[dict[str, Any]] = answer.json()["items"]
    return items


def _same_as_single_reads(who: Any, agent: bool = False) -> None:
    """Every entry is the project's own `GET` by the same caller (an agent's with `isolated`)."""
    for item in _listed(who):
        single = who.get(f"/projects/{item['full_name']}")
        assert single.status_code == 200, single.text
        assert item == ({**single.json(), "isolated": False} if agent else single.json())


# --- the statements -----------------------------------------------------------------------


def test_the_list_costs_an_owner_the_same_for_1_and_5_projects(
    owner: flow.Human, migrated: Engine
) -> None:
    # The owner has `project:admin`: the storage figures are read for every row.
    one, five = counts_for(
        migrated, lambda: owner.get("/projects"), _projects(migrated, owner.id, "owner"), have=1
    )
    assert one == five, (one, five)
    assert len(_listed(owner)) == 5
    assert all(item["attachments"] is not None for item in _listed(owner))


def test_the_list_costs_a_member_the_same_for_1_and_5_projects(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.human(make_client, migrated, "someone")
    one, five = counts_for(
        migrated, lambda: member.get("/projects"), _projects(migrated, member.id, "member")
    )
    assert one == five, (one, five)
    assert [item["attachments"] for item in _listed(member)] == [None] * 5


def test_the_list_costs_an_agent_the_same_for_1_and_5_projects(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stored = factory.agent(migrated, project_of(migrated), owner.id)
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )

    def grow(n: int) -> None:
        for _ in range(n):
            factory.attach(migrated, stored, _new_project(migrated))

    one, five = counts_for(migrated, lambda: agent.get("/projects"), grow, have=1)
    assert one == five, (one, five)
    assert len(_listed(agent)) == 5


def _alias_owner(engine: Engine, project_id: str, owner_id: str, slug: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(t.project_alias).values(
                project_id=project_id,
                owner_id=owner_id,
                owner_human_id=owner_id if owner_id.startswith("hum-") else None,
                owner_org_id=owner_id if owner_id.startswith("org-") else None,
                slug=slug,
                created_at=clock.now(),
            )
        )


def _names(engine: Engine, project_id: str) -> set[str]:
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        return allowed_projects.names_of(conn, project)


def test_a_project_s_names_cost_the_same_for_1_and_5_aliases(
    owner: flow.Human, migrated: Engine
) -> None:
    project_id = project_of(migrated)
    made = [0]

    def grow(n: int) -> None:
        for _ in range(n):
            made[0] += 1
            # Earlier names under an organisation (a transfer), under another human and under
            # the owner, in turn: the handles of either kind of earlier owner are read too, and
            # the first alias already brings the organisation's kind.
            kind = made[0] % 3
            if kind == 1:
                earlier = _org(migrated, f"firm-{made[0]}")
            elif kind == 2:
                earlier = factory.human(migrated, f"earlier-{made[0]}")
            else:
                earlier = owner.id
            _alias_owner(migrated, project_id, earlier, f"old-{made[0]}")

    one, five = counts_for(migrated, lambda: _names(migrated, project_id), grow)
    assert one == five, (one, five)
    assert _names(migrated, project_id) == {
        "maintainer/maity",
        "firm-1/old-1",
        "earlier-2/old-2",
        "maintainer/old-3",
        "firm-4/old-4",
        "earlier-5/old-5",
    }


def _allowed_reads(engine: Engine, call: Any) -> int:
    """The statements `allowed_projects` sends in `call`, the name's resolution included."""
    seen = [0]

    def count(*_: Any) -> None:
        if any(f.filename.endswith("allowed_projects.py") for f in traceback.extract_stack()):
            seen[0] += 1

    with listening(engine, count, async_engines=False):
        answer = call()
    assert answer.status_code == 200, answer.text
    return seen[0]


def test_allowed_in_costs_the_same_for_1_and_5_profiles(
    owner: flow.Human, migrated: Engine
) -> None:
    _alias_owner(migrated, project_of(migrated), owner.id, "old-name")
    listed = [0]

    def call() -> Any:
        return owner.get("/agents", params={"allowed_in": "maintainer/maity"})

    found = []
    for size in (1, 5):
        while listed[0] < size:
            listed[0] += 1
            agent_id = factory.agent(migrated, project_of(migrated), owner.id).agent_id
            with migrated.begin() as conn:
                conn.execute(
                    update(t.agent_profile)
                    .where(t.agent_profile.c.id == agent_id)
                    .values(allowed_projects=["maintainer/old-name", "other/elsewhere"])
                )
        found.append(_allowed_reads(migrated, call))
        assert len(call().json()["items"]) == size
    assert found[0] == found[1], found


# --- the answers, unchanged ---------------------------------------------------------------


def test_each_entry_is_the_project_s_own_read_by_every_kind_of_member(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.project(owner, "second")
    second = project_of(migrated, "second")
    member = flow.human(make_client, migrated, "someone")
    for project_id in (project_of(migrated), second):
        factory.membership(migrated, project_id, "member", human_id=member.id)
    assert owner.patch(PROJECT, {"settings": {"restricted_access": NOBODY_BUT}}).status_code == 200
    # A proxy (trust admin, role proxy) has no `project:admin` without the owner's go.
    stored = factory.agent(migrated, project_of(migrated), owner.id, "proxy", instance="prx1")
    proxy = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    factory.attach(migrated, stored, second, "coder", trust="admin")
    # A human proxy: the human's memberships read for the list, each with its go (none here).
    stand_in = flow.human(make_client, migrated, "stand-in")
    for project_id in (project_of(migrated), second):
        factory.membership(migrated, project_id, "proxy", human_id=stand_in.id)
    _same_as_single_reads(owner)
    _same_as_single_reads(member)
    _same_as_single_reads(proxy, agent=True)
    _same_as_single_reads(stand_in)
    assert [p["attachments"] for p in _listed(stand_in)] == [None, None]
    # The admin reads the storage figures and the set's members; a member neither.
    [mine] = [p for p in _listed(owner) if p["slug"] == "maity"]
    assert mine["attachments"] is not None
    assert mine["settings"]["restricted_access"] == {
        **NOBODY_BUT,
        "included": False,
        "cards_with_text": 0,
    }
    [theirs] = [p for p in _listed(member) if p["slug"] == "maity"]
    assert theirs["attachments"] is None
    assert theirs["settings"]["restricted_access"] == {"mode": "nobody_except", "included": False}
    by_slug = {p["slug"]: p for p in _listed(proxy)}
    assert by_slug["maity"]["attachments"] is None  # a proxy: no go, no admin figures


def test_an_attached_membership_no_longer_active_is_listed_without_a_membership(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stored = factory.agent(migrated, project_of(migrated), owner.id)
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    in_set = {"mode": "nobody_except", "members": [stored.agent_id]}
    assert owner.patch(PROJECT, {"settings": {"restricted_access": in_set}}).status_code == 200
    [before] = _listed(agent)
    assert before["settings"]["restricted_access"]["included"] is True
    with migrated.begin() as conn:  # the attachment stays, the membership is not active
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == stored.membership_id)
            .values(active=None, removed_at=clock.now())
        )
    [after] = _listed(agent)
    assert after["slug"] == "maity" and after["isolated"] is False
    assert after["attachments"] is None
    assert after["settings"]["restricted_access"] == {"mode": "nobody_except", "included": False}


def test_a_removed_member_no_longer_lists_the_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.human(make_client, migrated, "someone")
    membership_id = factory.membership(migrated, project_of(migrated), "member", human_id=member.id)
    assert [p["slug"] for p in _listed(member)] == ["maity"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == membership_id)
            .values(active=None, removed_at=clock.now())
        )
    assert _listed(member) == []


def test_an_outside_agent_s_entry_is_the_outsider_s_view(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stranger = factory.human(migrated, "stranger")
    stored = factory.agent(migrated, project_of(migrated), stranger, "coder", trust="outside")
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    [entry] = _listed(agent)
    assert entry["isolated"] is False
    single = agent.get(PROJECT)
    assert single.status_code == 200, single.text
    assert entry == {**single.json(), "isolated": False}


# --- the IN lists in chunks ---------------------------------------------------------------


# The reads this change batched, by the function that sends them.
BATCHED = {"_handles_of", "_memberships", "used_by", "project_overrides"}


def _chunked(
    monkeypatch: pytest.MonkeyPatch, engine: Engine, call: Any, expect: set[str]
) -> tuple[Any, Any]:
    """`call`'s answer and statements at the default chunk size, then with chunks of 2. With
    chunks of 2, each read of `BATCHED` that `call` sends binds at most 2 values in any IN
    list, and every one of `expect` is sent more than once (it took several chunks)."""
    default = count_answer(engine, call, async_engines=False)
    monkeypatch.setattr(chunks, "CHUNK", 2)
    sent: dict[str, list[int]] = {}
    seen = [0]

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        seen[0] += counts(statement)
        names = {f.name for f in traceback.extract_stack()} & BATCHED
        for name in names:  # qmark on SQLite, named placeholders on PostgreSQL and MariaDB
            sent.setdefault(name, []).append(max(in_lists(statement), default=0))

    with listening(engine, heard, async_engines=False):
        answer = call()
    monkeypatch.undo()
    assert all(width <= 2 for widths in sent.values() for width in widths), sent
    assert all(len(sent.get(name, [])) > 1 for name in expect), sent
    return default, (seen[0], answer)


def _org(engine: Engine, handle: str) -> str:
    org_id = new_id("org")
    with engine.begin() as conn:
        conn.execute(
            insert(t.org).values(
                id=org_id, handle=handle, display_name=handle, created_at=clock.now()
            )
        )
    return org_id


def _old_handle(engine: Engine, owner_id: str, handle: str) -> None:
    column = "human_id" if owner_id.startswith("hum-") else "org_id"
    with engine.begin() as conn:
        conn.execute(
            insert(t.handle_alias).values(
                **{column: owner_id}, scope=handles.HUMANS, handle=handle, created_at=clock.now()
            )
        )


def test_a_long_owner_history_is_read_in_chunks_with_the_same_names(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Earlier names under three humans and three organisations (transfers), three of them
    with a handle given up since (handle aliases): more owners than one chunk of 2 of each
    kind."""
    project_id = project_of(migrated)
    earlier = [
        owner.id,
        factory.human(migrated, "earlier-a"),
        factory.human(migrated, "earlier-b"),
        _org(migrated, "acme"),
        _org(migrated, "globex"),
        _org(migrated, "initech"),
    ]
    with migrated.begin() as conn:
        for i, was in enumerate(earlier):
            conn.execute(
                insert(t.project_alias).values(
                    project_id=project_id,
                    **namespace.owner_values(was),
                    slug=f"old-{i}",
                    created_at=clock.now(),
                )
            )
    for was, handle in ((owner.id, "maint-old"), (earlier[1], "ea-old"), (earlier[3], "acme-old")):
        _old_handle(migrated, was, handle)
    expected = {
        "maintainer/maity",
        "maint-old/maity",
        "maintainer/old-0",
        "maint-old/old-0",
        "earlier-a/old-1",
        "ea-old/old-1",
        "earlier-b/old-2",
        "acme/old-3",
        "acme-old/old-3",
        "globex/old-4",
        "initech/old-5",
    }

    class Read:
        def __init__(self) -> None:
            self.names = _names(migrated, project_id)

    (few, by_default), (more, in_twos) = _chunked(monkeypatch, migrated, Read, {"_handles_of"})
    assert by_default.names == in_twos.names == expected
    assert more > few, (few, more)
    # `allowed_in` admits by an earlier owner's earlier handle, in chunks as well.
    agent_id = factory.agent(migrated, project_id, owner.id).agent_id
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == agent_id)
            .values(allowed_projects=["acme-old/old-3"])
        )

    def listed() -> Any:
        return owner.get("/agents", params={"allowed_in": "maintainer/maity"})

    (_, by_default), (_, in_twos) = _chunked(monkeypatch, migrated, listed, {"_handles_of"})
    assert [a["id"] for a in in_twos.json()["items"]] == [agent_id]
    assert in_twos.json() == by_default.json()


def _attachment(
    engine: Engine,
    project_id: str,
    size: int,
    deleted: bool = False,
    kind: str = "file",
    sent: bool = False,
) -> None:
    with engine.connect() as conn:
        member = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id, t.membership.c.agent_id.is_(None)
            )
        ).scalar_one()
    with engine.begin() as conn:
        conn.execute(
            insert(t.attachment).values(
                id=new_id("attachment"),
                project_id=project_id,
                uploaded_by=member,
                name="a.png" if kind == "image" else "a.txt",
                size=size,
                type="image/png" if kind == "image" else "text/plain",
                kind=kind,
                sha256="0" * 64,
                width=1 if kind == "image" else None,
                height=1 if kind == "image" else None,
                uploaded_at=clock.now(),
                message_seq=1 if sent else None,  # None: pending, no message names it
                deleted_at=clock.now() if deleted else None,
            )
        )


def test_the_bytes_of_many_projects_are_each_project_s_own_total(
    owner: flow.Human, migrated: Engine
) -> None:
    """`attachments.used_by` answers, for every project, what `attachments.used` answers for
    it alone, and the project's own read shows it: images and files, pending and sent ones,
    sizes past 4 GiB, deleted ones left out, a project without any at 0; in chunks too."""
    ids = [project_of(migrated)]
    for _ in range(3):
        ids.append(_new_project(migrated))
        factory.membership(migrated, ids[-1], "owner", human_id=owner.id)
    big = 5 * 1024**3  # past a 32-bit integer
    _attachment(migrated, ids[0], 100)
    _attachment(migrated, ids[0], 2048, kind="image", sent=True)
    _attachment(migrated, ids[0], big, sent=True)
    _attachment(migrated, ids[0], 7, deleted=True)
    _attachment(migrated, ids[1], big, kind="image")
    _attachment(migrated, ids[1], big, deleted=True, sent=True)
    _attachment(migrated, ids[2], 3, deleted=True)  # only deleted ones: 0
    with migrated.connect() as conn:
        each = {p: attachments.used(conn, p) for p in ids}
        assert each == {ids[0]: 100 + 2048 + big, ids[1]: big, ids[2]: 0, ids[3]: 0}
        assert attachments.used_by(conn, ids) == each
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chunks, "CHUNK", 1)
        with migrated.connect() as conn:
            assert attachments.used_by(conn, ids) == each
    listed = {p["id"]: p["attachments"]["used"] for p in _listed(owner)}
    assert listed == each
    for project_id in ids:
        with migrated.connect() as conn:
            name = namespace.name_of(conn, project_id)
        single = owner.get(f"/projects/{name}")
        assert single.status_code == 200, single.text
        assert single.json()["attachments"]["used"] == each[project_id]


def test_many_projects_read_their_memberships_and_figures_in_chunks_alike(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = factory.agent(migrated, project_of(migrated), owner.id)
    agent = flow.Agent(
        make_client(), stored.value, stored.credential_id, stored.agent_id, stored.instance
    )
    ids = [project_of(migrated)]
    for _ in range(4):
        ids.append(_new_project(migrated))
        factory.membership(migrated, ids[-1], "owner", human_id=owner.id)
        factory.attach(migrated, stored, ids[-1])
    _attachment(migrated, ids[0], 100)
    _attachment(migrated, ids[0], 50)
    _attachment(migrated, ids[0], 7, deleted=True)
    _attachment(migrated, ids[3], 2048)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.limit_override).values(
                project_id=ids[2], name=limits.PROJECT_STORAGE, value=12345, updated_at=clock.now()
            )
        )
    (few, by_default), (more, in_twos) = _chunked(
        monkeypatch, migrated, lambda: owner.get("/projects"), BATCHED - {"_handles_of"}
    )
    assert in_twos.json() == by_default.json()
    assert more > few, (few, more)
    figures = {p["id"]: p["attachments"] for p in in_twos.json()["items"]}
    assert figures[ids[0]]["used"] == 150 and figures[ids[3]]["used"] == 2048
    assert figures[ids[1]]["used"] == 0
    assert figures[ids[2]]["quota"] == 12345
    assert len({figures[i]["quota"] for i in ids if i != ids[2]}) == 1  # the instance's value
    (few, by_default), (more, in_twos) = _chunked(
        monkeypatch, migrated, lambda: agent.get("/projects"), {"_memberships"}
    )
    assert in_twos.json() == by_default.json()
    assert len(in_twos.json()["items"]) == 5
    assert more > few, (few, more)
