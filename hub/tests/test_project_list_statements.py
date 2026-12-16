"""`GET /projects` and an agent profile's allowed projects cost the same statements for 1 row as
for 5 (tsk-m49x61yesmb6): the list reads the caller's memberships and the storage figures once
for every listed project, and `allowed_projects` reads the handles of every owner a project's
names go back to at once, and resolves `allowed_in` once for every profile. Each list answers as
before: an entry equals the project's own read by the same caller, for an owner, a member, a
proxy and an agent attached to several projects; an attached membership that is no longer
active stays listed, without a membership.

Measured on SQLite before the change, for 1 and 5 rows: the list cost an owner 16 and 60
statements, a member 13 and 45, an agent instance 16 and 56; a project's names with 1 and 5
aliases 7 and 15; `allowed_in` 7 and 35. After it: 9, 6 and 7, 5, 5, each the same for both.
A project with the restricted setting still reads its set per row (`restricted.served`): these
lists are measured without one."""

from __future__ import annotations

import traceback
from typing import Any

from sqlalchemy import Engine, insert, select, update

from maity_hub import allowed_projects, clock
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import owner as owner  # noqa: F401  (the fixture)
from tests.list_rows import project_of
from tests.statements import counts_for, listening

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
            # Every second alias under an earlier owner: its handles are read too.
            earlier = owner.id if made[0] % 2 else factory.human(migrated, f"earlier-{made[0]}")
            _alias_owner(migrated, project_id, earlier, f"old-{made[0]}")

    one, five = counts_for(migrated, lambda: _names(migrated, project_id), grow)
    assert one == five, (one, five)
    assert _names(migrated, project_id) == {
        "maintainer/maity",
        "maintainer/old-1",
        "earlier-2/old-2",
        "maintainer/old-3",
        "earlier-4/old-4",
        "maintainer/old-5",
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
    _same_as_single_reads(owner)
    _same_as_single_reads(member)
    _same_as_single_reads(proxy, agent=True)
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
