"""docs/api.md §6.31 and §16.5.1: the instance admin's limits for one project or one account,
the ceilings they set, and the quota details of a refusal."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, event, insert, select, update

from maity_hub import chunks, clock, limit_overrides
from maity_hub import tables as t
from maity_hub.ids import new_id
from maity_hub.views import ts
from tests import factory, flow
from tests.concurrency import finished, race, waiting
from tests.conftest import ClientFactory
from tests.statements import listening

PROJECT = "/projects/maintainer/maity"
ADMIN_PROJECT = "/admin/projects/maintainer/maity/limits"


@pytest.fixture
def admin(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin, owner of `maintainer/maity`."""
    who = flow.human(make_client, migrated)
    flow.project(who, "maity")
    return who


def error(response: Any) -> tuple[int, str, dict[str, Any]]:
    body = response.json()["error"]
    return response.status_code, body["code"], body["details"]


def policy(who: flow.Human, **change: Any) -> Any:
    return who.patch(PROJECT, {"policy": change, "reason": "test"})


def test_without_an_override_every_ceiling_is_its_default(admin: flow.Human) -> None:
    view = admin.get(ADMIN_PROJECT).json()
    empty = {"override": None, "updated_by": None, "updated_at": None}
    assert view["max_placements"] == {**empty, "value": 1000, "source": "default"}
    assert view["member_agents_max"] == {**empty, "value": 20, "source": "default"}
    assert view["max_open_claims"] == {**empty, "value": 1000, "source": "default"}
    assert view["max_instances"] == {**empty, "value": 16, "source": "default"}
    storage = view["max_attachment_storage_per_project"]
    assert (storage["override"], storage["value"], storage["source"]) == (
        None,
        1024**3,
        "default",
    )
    account = admin.get(f"/admin/users/{admin.id}/limits").json()
    assert account["member_agents_max"]["value"] == 20
    assert account["max_agents_per_human"] == {**empty, "value": 100, "source": "default"}


def test_a_project_override_sets_the_ceiling_and_unlimited_is_the_bound(
    admin: flow.Human,
) -> None:
    set_ = admin.patch(ADMIN_PROJECT, {"member_agents_max": 50})
    assert set_.status_code == 200, set_.text
    row = set_.json()["member_agents_max"]
    assert (row["override"], row["value"], row["source"]) == (50, 50, "project_override")
    assert row["updated_by"] == {"kind": "human", "id": admin.id, "handle": "maintainer"}
    assert policy(admin, member_agents_max=50).status_code == 200
    above = policy(admin, member_agents_max=51)
    assert error(above) == (
        400,
        "invalid",
        {"fields": {"policy.member_agents_max": "above_ceiling"}, "ceiling": 50},
    )
    # The same refusal as a rulebook's `max_instances` above its ceiling (§6.31).
    assert above.json()["error"]["message"] == "the value is above its ceiling"
    lifted = admin.patch(ADMIN_PROJECT, {"member_agents_max": "unlimited"}).json()
    assert (lifted["member_agents_max"]["override"], lifted["member_agents_max"]["value"]) == (
        "unlimited",
        1000,
    )
    assert policy(admin, member_agents_max=1000).status_code == 200
    gone = admin.patch(ADMIN_PROJECT, {"member_agents_max": None}).json()
    assert (gone["member_agents_max"]["override"], gone["member_agents_max"]["value"]) == (
        None,
        20,
    )


def test_a_lowered_ceiling_holds_the_value_and_names_the_operator(admin: flow.Human) -> None:
    assert admin.patch(ADMIN_PROJECT, {"max_placements": 0}).status_code == 200
    # The stored value stays 8; the ceiling of 0 is the value in effect.
    assert admin.get(PROJECT).json()["policy"]["max_placements"] == 8


def test_an_account_override_reaches_the_projects_the_human_owns(admin: flow.Human) -> None:
    account = f"/admin/users/{admin.id}/limits"
    assert admin.patch(account, {"member_agents_max": 30}).status_code == 200
    assert policy(admin, member_agents_max=30).status_code == 200
    # The project's own override comes first.
    assert admin.patch(ADMIN_PROJECT, {"member_agents_max": 25}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()["member_agents_max"]
    assert (view["value"], view["source"]) == (25, "project_override")
    assert admin.patch(ADMIN_PROJECT, {"member_agents_max": None}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()["member_agents_max"]
    assert (view["value"], view["source"]) == (30, "account_override")


def test_the_admin_project_view_reads_its_overrides_once(
    admin: flow.Human, migrated: Engine
) -> None:
    """§16.5.1: the project view reads the project's and the owner's override rows once and
    their setters' handles together, so it sends as many statements for one override as for
    every value set."""

    def statements() -> int:
        seen = [0]

        def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
            if not statement.lstrip().upper().startswith("PRAGMA"):
                seen[0] += 1

        with listening(migrated, heard, async_engines=False):
            answer = admin.get(ADMIN_PROJECT)
        assert answer.status_code == 200, answer.text
        return seen[0]

    assert admin.patch(ADMIN_PROJECT, {"max_placements": 20}).status_code == 200
    admin.get(ADMIN_PROJECT)  # a first read's one-time writes are not counted
    one = statements()
    every = {"member_agents_max": 15, "max_open_claims": 30, "max_instances": 4}
    assert admin.patch(ADMIN_PROJECT, every).status_code == 200
    account = f"/admin/users/{admin.id}/limits"
    assert admin.patch(account, {"max_open_claims": 40}).status_code == 200
    view = admin.get(ADMIN_PROJECT).json()
    assert {name: view[name]["value"] for name in ("max_placements", *every)} == {
        "max_placements": 20,
        **every,
    }
    assert view["max_instances"]["updated_by"] == {
        "kind": "human",
        "id": admin.id,
        "handle": "maintainer",
    }
    assert statements() == one


def test_an_account_override_comes_before_the_instance_value(admin: flow.Human) -> None:
    assert admin.patch("/admin/settings/limits", {"max_agents_per_human": 1}).status_code == 200
    first = admin.post("/agents", {"handle": "one", "display_name": "One"})
    assert first.status_code == 201, first.text
    refused = admin.post("/agents", {"handle": "two", "display_name": "Two"})
    assert error(refused) == (
        409,
        "agent_limit",
        {"limit": 1, "count": 1, "source": "instance"},
    )
    account = f"/admin/users/{admin.id}/limits"
    view = admin.patch(account, {"max_agents_per_human": 2}).json()["max_agents_per_human"]
    assert (view["value"], view["source"]) == (2, "account_override")
    assert admin.post("/agents", {"handle": "two", "display_name": "Two"}).status_code == 201
    refused = admin.post("/agents", {"handle": "three", "display_name": "Three"})
    assert error(refused) == (
        409,
        "agent_limit",
        {"limit": 2, "count": 2, "source": "account_override"},
    )


def test_the_project_storage_override_comes_before_the_environment(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(
        lambda **kw: make_client(max_attachment_storage_per_project=2 * 1024**2, **kw), migrated
    )
    flow.project(who, "maity")
    storage = who.get(ADMIN_PROJECT).json()["max_attachment_storage_per_project"]
    assert (storage["value"], storage["source"]) == (2 * 1024**2, "env")
    set_ = who.patch(ADMIN_PROJECT, {"max_attachment_storage_per_project": 4 * 1024**2})
    storage = set_.json()["max_attachment_storage_per_project"]
    assert (storage["value"], storage["source"]) == (4 * 1024**2, "project_override")
    assert who.get(PROJECT).json()["attachments"]["quota"] == 4 * 1024**2


def test_a_value_out_of_range_or_unknown_changes_nothing(admin: flow.Human) -> None:
    refused = admin.patch(
        ADMIN_PROJECT,
        {
            "max_placements": 1001,
            "max_open_claims": 0,
            "max_agents_per_human": 5,
            "member_agents_max": 30,
        },
    )
    assert error(refused) == (
        400,
        "invalid",
        {
            "fields": {
                "max_placements": "out_of_range",
                "max_open_claims": "out_of_range",
                "max_agents_per_human": "extra_forbidden",
            }
        },
    )
    assert admin.get(ADMIN_PROJECT).json()["member_agents_max"]["override"] is None
    account = f"/admin/users/{admin.id}/limits"
    refused = admin.patch(account, {"max_attachment_storage_per_project": 1024**3})
    assert error(refused)[2] == {
        "fields": {"max_attachment_storage_per_project": "extra_forbidden"}
    }


def test_only_the_instance_admin_reads_or_sets_them(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, handle="someone")
    for path in (ADMIN_PROJECT, f"/admin/users/{other.id}/limits"):
        assert error(other.get(path))[:2] == (403, "forbidden")
        assert error(other.patch(path, {"max_placements": 5}))[:2] == (403, "forbidden")
    assert admin.get("/admin/projects/maintainer/nothing/limits").status_code == 404
    assert admin.get("/admin/users/hum-nobody/limits").status_code == 404


# --- the overview (§6.31) ------------------------------------------------------------------


def test_the_overview_shows_each_limit_with_its_source_and_who_raises_it(
    admin: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, admin)
    view = admin.get(f"{PROJECT}/limits").json()
    assert view["project"]["max_placements"] == {
        "limit": 8,
        "source": "default",
        "count": 0,
        "ceiling": {"value": 1000, "source": "default"},
        "editable": True,
        "raise": {
            "right": "project:admin",
            "path": "/api/v1/projects/maintainer/maity",
            "field": "policy.max_placements",
        },
    }
    assert view["project"]["member_agents_max"]["count"] == 1  # the owner's own agent
    [mine] = view["agents"]
    assert (mine["member"], mine["max_instances"]["limit"], mine["max_instances"]["count"]) == (
        agent.id,
        1,
        1,
    )
    assert mine["max_instances"]["editable"] is True
    assert view["runners"] == []
    # The agent reads its own row, and no ceiling's value: it sets nothing here.
    own = agent.get(f"{PROJECT}/limits").json()
    assert own["project"]["max_placements"]["ceiling"] == {"source": "default"}
    assert own["project"]["max_placements"]["editable"] is False
    assert [a["member"] for a in own["agents"]] == [agent.id]


def test_never_listened_is_an_instance_without_a_session(
    admin: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, admin)
    # A read with the credential sets `last_seen_at`; the instance still never listened.
    assert agent.get("/me").status_code == 200
    [row] = admin.get(f"{PROJECT}/limits").json()["agents"]
    [never] = row["never_listened"]
    assert (never["credential_id"], never["instance"]) == (agent.credential_id, agent.instance)
    assert set(never) == {"credential_id", "instance", "created_at"}


def _one_by_one(conn: Any, project: Any, full: str, rows: Any, reader: str) -> list[Any]:
    """The overview's agent rows as the route built them before it read them all at once
    (main at 679b8192): per agent its ceiling, its instances held and its never-listened
    credentials, each by a read of its own. The reference the set-based reads must equal."""
    from maity_hub import ceilings, instances

    def held(membership_id: int) -> int:
        live = (
            select(t.credential.c.id)
            .select_from(instances.credential_join())
            .where(t.instance_attachment.c.membership_id == membership_id, instances.attached_now())
        )
        waiting = conn.execute(
            select(sa.func.count())
            .select_from(t.placement)
            .where(
                t.placement.c.membership_id == membership_id,
                t.placement.c.active.is_(True),
                sa.or_(
                    t.placement.c.credential_id.is_(None),
                    t.placement.c.credential_id.not_in(live),
                ),
            )
        ).scalar_one()
        return instances.active_count(conn, membership_id) + int(waiting)

    def never(membership_id: int) -> list[dict[str, Any]]:
        c = t.credential.c
        found = conn.execute(
            select(c.id, c.instance, c.created_at)
            .select_from(instances.credential_join())
            .where(
                t.instance_attachment.c.membership_id == membership_id,
                instances.attached_now(),
                c.resumed_at.is_(None),
            )
            .order_by(c.created_at, c.id)
        ).all()
        return [
            {"credential_id": r.id, "instance": r.instance, "created_at": ts(r.created_at)}
            for r in found
        ]

    answer = []
    for row in rows:
        limit = ceilings.resolve(conn, "max_instances", project, row.max_instances, row.owner)
        editable = reader == row.owner
        answer.append(
            {
                "member": row.agent_id,
                "handle": row.handle,
                "max_instances": {
                    "limit": limit.limit,
                    "source": limit.source,
                    "count": held(row.id),
                    "ceiling": ceilings.ceiling_view(limit, editable),
                    "editable": editable,
                    "raise": ceilings.raise_of(limit, full, row.agent_id),
                },
                "never_listened": never(row.id),
            }
        )
    return answer


def test_the_overview_s_agents_read_at_once_answer_as_one_by_one(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.31: the agents of three owners, one with an account override above, one below a
    stored value, revoked and never-listened instances, and placements: one on a live
    credential (counted once, as the instance), one waiting with no credential, one waiting on
    a revoked credential; and one membership with three never-listened credentials, two of
    them made at the same moment (oldest first, then by id). The answer is key for key what
    the reads per agent gave, for the instance admin and for an owner who sees only their
    own."""
    project_id = conn_project_id(migrated)
    other = flow.human(make_client, migrated, handle="second-owner")
    factory.membership(migrated, project_id, "member", human_id=other.id)
    third = factory.human(migrated, "third-owner")
    agents = [
        factory.agent(migrated, project_id, owner, with_session=session)
        for owner in (admin.id, other.id, third)
        for session in (True, False)
    ]
    agents.append(factory.agent(migrated, project_id, other.id, instance="wle3"))
    with migrated.begin() as conn:
        # Stored values above, at and below their ceilings; one agent's credential revoked.
        for agent, value in zip(agents, (3, 1, 5, 2, 1, 4, 1), strict=True):
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == agent.membership_id)
                .values(max_instances=value)
            )
        # Those with a session listened once; the others never did.
        listened = [agent.credential_id for agent in agents if agent.session_id is not None]
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id.in_(listened))
            .values(resumed_at=clock.now())
        )
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agents[1].credential_id)
            .values(revoked_at=clock.now())
        )
        # Placements of the admin's agents: on agents[0]'s live credential, waiting with no
        # credential on agents[0], waiting on agents[1]'s revoked credential.
        runner_id = new_id("runner")
        now = clock.now()
        conn.execute(
            insert(t.runner).values(
                id=runner_id, owner_id=admin.id, name=runner_id, created_at=now, updated_at=now
            )
        )
        for clone, agent, credential_id in (
            ("live", agents[0], agents[0].credential_id),
            ("waiting", agents[0], None),
            ("revoked", agents[1], agents[1].credential_id),
        ):
            conn.execute(
                insert(t.placement).values(
                    id=new_id("placement"),
                    project_id=project_id,
                    membership_id=agent.membership_id,
                    runner_id=runner_id,
                    harness="claude-code",
                    mode="headless",
                    clone=clone,
                    desired="running",
                    generation=1,
                    rejoin=False,
                    stop_grace_seconds=30,
                    approval_status="approved",
                    credential_id=credential_id,
                    reported_seq=0,
                    created_by=admin.id,
                    created_at=now,
                    updated_at=now,
                )
            )
        # Two more never-listened instances of agents[3]'s membership, made at one moment
        # before its first: the order is (created_at, id).
        earlier = now - timedelta(minutes=5)
        for instance in ("wlf2", "wlf3"):
            credential_id = new_id("credential")
            conn.execute(
                insert(t.credential).values(
                    id=credential_id,
                    agent_id=agents[3].agent_id,
                    instance=instance,
                    verifier="x",
                    created_at=earlier,
                )
            )
            conn.execute(
                insert(t.instance_attachment).values(
                    credential_id=credential_id,
                    membership_id=agents[3].membership_id,
                    instance=instance,
                    attached_at=earlier,
                )
            )
    assert admin.patch(f"/admin/users/{other.id}/limits", {"max_instances": 2}).status_code == 200
    assert admin.patch(f"/admin/users/{third}/limits", {"max_instances": 8}).status_code == 200
    for reader in (admin, other):
        answer = reader.get(f"{PROJECT}/limits").json()["agents"]
        with migrated.connect() as conn:
            project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
            m, a = t.membership.c, t.agent_profile.c
            query = (
                select(m.id, m.agent_id, m.max_instances, a.handle, a.owner_id.label("owner"))
                .join(t.agent_profile, a.id == m.agent_id)
                .where(m.project_id == project_id, m.active.is_(True))
                .order_by(a.handle, m.agent_id)
            )
            if reader is other:
                query = query.where(a.owner_id == other.id)
            rows = conn.execute(query).all()
            expected = _one_by_one(conn, project, "maintainer/maity", rows, reader.id)
        assert len(answer) == len(rows) > 0
        assert answer == expected
        assert [list(r["max_instances"]) for r in answer] == [
            list(r["max_instances"]) for r in expected
        ]
        if reader is admin:  # the cases are there, not only equal
            by_member = {r["member"]: r for r in answer}
            # agents[0]: its live instance once, and the waiting placement: 2.
            assert by_member[agents[0].agent_id]["max_instances"]["count"] == 2
            # agents[1]: its instance revoked, the placement on it waits: 1.
            assert by_member[agents[1].agent_id]["max_instances"]["count"] == 1
            never = by_member[agents[3].agent_id]["never_listened"]
            assert len(never) == 3
            assert [n["instance"] for n in never][2] == "wle2"
            assert never[0]["credential_id"] < never[1]["credential_id"]


def _account_reads(engine: Engine, call: Any) -> tuple[Any, list[int]]:
    """`call()`'s answer and, per statement that reads accounts' overrides
    (`ceilings.account_overrides`), the number of owner ids it binds."""
    reads: list[int] = []

    def heard(conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        text = " ".join(statement.split())
        if "FROM limit_override" in text and "limit_override.human_id IN" in text:
            reads.append(len(parameters) - 1)  # the owners bound, beside the value's name

    with listening(engine, heard, async_engines=False):
        answer = call()
    return answer, reads


def test_the_owners_account_overrides_are_read_a_chunk_at_a_time(
    admin: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ceilings.account_overrides` binds at most `chunks.CHUNK` owner ids per statement, as
    every IN list of the hub does. This bounds the binds; it fixes no failure: 501 owners in one
    list ran on every backend the hub supports (SQLite's bind limit is far higher), it was only
    past the hub's own bound. Five owners, read with the batch at its default (one statement),
    at 4 (the second batch holds one owner, the boundary) and at 2 (three statements): the
    statements and their binds follow the batch, the answer stays the same. No owner sends no
    read, and a project override sends no account read at all."""
    project_id = conn_project_id(migrated)
    owners = [admin.id, *(factory.human(migrated, f"chunk-owner-{n}") for n in range(4))]
    for owner in owners:
        factory.agent(migrated, project_id, owner)
    caps = {owner: 10 + n for n, owner in enumerate(owners) if n % 2 == 0}
    for owner, cap in caps.items():
        assert (
            admin.patch(f"/admin/users/{owner}/limits", {"max_instances": cap}).status_code == 200
        )
    answers = []
    for per_query, statements in ((chunks.CHUNK, [5]), (4, [4, 1]), (2, [2, 2, 1])):
        monkeypatch.setattr(chunks, "CHUNK", per_query)
        answer, reads = _account_reads(migrated, lambda: admin.get(f"{PROJECT}/limits"))
        assert answer.status_code == 200, answer.text
        assert reads == statements, (per_query, reads)
        answers.append(answer.json())
    assert answers[0] == answers[1] == answers[2]
    with migrated.connect() as conn:
        profiles = conn.execute(select(t.agent_profile.c.id, t.agent_profile.c.owner_id)).all()
    owner_of = {profile.id: profile.owner_id for profile in profiles}
    for row in answers[0]["agents"]:
        ceiling = row["max_instances"]["ceiling"]
        owner = owner_of[row["member"]]
        assert ceiling["source"] == ("account_override" if owner in caps else "default")
        if owner == admin.id:  # the admin owns this agent and reads the ceiling's value
            assert ceiling["value"] == caps[admin.id]
    # No owner: no statement.
    from maity_hub import ceilings

    with migrated.connect() as conn:
        found, reads = _account_reads(
            migrated, lambda: ceilings.account_overrides(conn, set(), "max_instances")
        )
    assert (found, reads) == ({}, [])
    # The project's override wins for every agent: the accounts are not read.
    monkeypatch.setattr(chunks, "CHUNK", 2)
    assert admin.patch(ADMIN_PROJECT, {"max_instances": 6}).status_code == 200
    answer, reads = _account_reads(migrated, lambda: admin.get(f"{PROJECT}/limits"))
    assert answer.status_code == 200, answer.text
    assert reads == []
    assert {r["max_instances"]["ceiling"]["source"] for r in answer.json()["agents"]} == {
        "project_override"
    }


def test_the_overview_answers_many_owners_under_a_low_bound_parameter_limit(
    admin: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route itself, with the batch at 2 and SQLite's limit on bound parameters lowered to
    6 on every connection it gets: seven owners' agents answer as with the default batch and no
    limit, where one IN list of the seven owners (8 parameters) fails under that limit
    (persistence.md 63ffb6dc; the pattern of test_public_card_naming and
    test_public_lists_cost)."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("the bound-parameter limit is lowered on a SQLite connection")
    project_id = conn_project_id(migrated)
    owners = [admin.id, *(factory.human(migrated, f"bound-owner-{n}") for n in range(6))]
    for owner in owners:
        factory.agent(migrated, project_id, owner)
    for owner in owners[::2]:
        assert admin.patch(f"/admin/users/{owner}/limits", {"max_instances": 9}).status_code == 200
    whole = admin.get(f"{PROJECT}/limits")
    assert whole.status_code == 200, whole.text

    def low(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 6)

    monkeypatch.setattr(chunks, "CHUNK", 2)
    # New connections only: a pooled one keeps the plans of the statements it ran before.
    migrated.dispose()
    event.listen(migrated, "connect", low)
    try:
        batched = admin.get(f"{PROJECT}/limits")
        with migrated.connect() as conn:
            lo = t.limit_override.c
            with pytest.raises(Exception, match="too many SQL variables"):
                conn.execute(
                    select(t.limit_override).where(
                        lo.human_id.in_(owners), lo.name == "max_instances"
                    )
                ).all()
    finally:
        event.remove(migrated, "connect", low)
        migrated.dispose()
    assert batched.status_code == 200, batched.text
    assert batched.json() == whole.json()
    sources = [r["max_instances"]["ceiling"]["source"] for r in batched.json()["agents"]]
    assert sorted(sources).count("account_override") == 4 and len(sources) == 7


def conn_project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    return found


def test_the_override_clause_names_a_project_or_an_account() -> None:
    """`ceilings.on` refuses neither and both: either would read the wrong owner's rows."""
    from maity_hub import ceilings

    with pytest.raises(AssertionError):
        ceilings.on()
    with pytest.raises(AssertionError):
        ceilings.on(project_id="prj-x", human_id="hum-x")
    assert ceilings.on(project_id="prj-x") is not None
    assert ceilings.on(human_id="hum-x") is not None


@pytest.mark.parametrize("on", ["project", "account"])
def test_two_patches_of_one_field_both_land_the_second_wins(migrated: Engine, on: str) -> None:
    """Two `PATCH`es of the same field at once: the second waits for the first's lock on the
    project's or the human's row and then replaces its row; never the unique key's error
    (a 500). Skipped on SQLite, which serialises every write (`tests.concurrency`)."""
    by = factory.human(migrated)
    target: dict[str, str] = (
        {"project_id": factory.project(migrated)}
        if on == "project"
        else {"human_id": factory.human(migrated)}
    )
    with race(migrated) as r:
        limit_overrides.patch(r.first, {"max_placements": 5}, by, **target)

        def second() -> None:
            limit_overrides.patch(r.second, {"max_placements": 7}, by, **target)

        step = r.run(r.second, second)
        assert waiting(step)  # blocked on the row lock the first holds
        r.first.commit()
        finished(step)  # no IntegrityError on uq_limit_override_*
        r.second.commit()
    lo = t.limit_override.c
    column = lo.project_id if on == "project" else lo.human_id
    where = column == next(iter(target.values()))
    with migrated.connect() as conn:
        rows = conn.execute(select(lo.name, lo.value).where(where)).all()
    assert [(row.name, row.value) for row in rows] == [("max_placements", 7)]
