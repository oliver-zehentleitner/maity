"""docs/api.md §16.5 "What `max_instances_per_human` gates", §6.31 "The owner's instances" and
§16.5.1: the live instances of all the agent profiles one human owns, across every project,
bounded by one instance setting (tsk-a75h06dtnsfr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, owner_instances
from maity_hub import tables as t
from maity_hub.config import ConfigError, Settings
from maity_hub.errors import ApiError
from maity_hub.ids import new_id
from tests import factory, flow
from tests.concurrency import finished, race, waiting
from tests.conftest import ClientFactory
from tests.test_join_pickup import exchange as exchange_pickup
from tests.test_join_pickup import pick_up
from tests.test_placements import REPOSITORY, Setup, allow_instances, place, placed
from tests.test_runner_stream import attach, hello
from tests.test_runners import paired

PATH = "/admin/settings/limits"
PROJECT = "/projects/maintainer/maity"
JOINS = f"{PROJECT}/joins"
NAME = "max_instances_per_human"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin, the earliest account, who owns the project and its agents."""
    who = flow.human(make_client, migrated)
    flow.project(who)
    return who


@pytest.fixture
def setup(make_client: ClientFactory, migrated: Engine) -> Setup:
    """A project with an attached runner and an agent joined by hand that may run 5 instances:
    the membership's own value never refuses here unless a test lowers it."""
    who = flow.human(make_client, migrated)
    flow.project(who, repository={"url": REPOSITORY})
    runner = paired(make_client, who)
    attach(who, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, who, role="member")
    allow_instances(migrated, agent.id, 5)
    return Setup(who, runner, client, agent, migrated)


def limit(admin: flow.Human, value: Any) -> None:
    got = admin.patch(PATH, {NAME: value})
    assert got.status_code == 200, got.text


def count(engine: Engine, owner_id: str) -> int:
    with engine.connect() as conn:
        return owner_instances.count(conn, owner_id)


def human_quota(response: Any) -> dict[str, Any]:
    """The refusal of §6.31 "The owner's instances", its details."""
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "instance_quota"
    assert error["details"]["scope"] == "human"
    details: dict[str, Any] = error["details"]
    return details


def at_instance_value(held: int, value: int) -> dict[str, Any]:
    """The details the instance's value gives: no `ceiling`, `member` or `project`."""
    return {
        "name": NAME,
        "limit": value,
        "count": held,
        "max": value,
        "scope": "human",
        "source": "instance",
        "raise": {
            "right": "instance:admin",
            "path": "/api/v1/admin/settings/limits",
            "field": NAME,
        },
    }


def new_join(owner: flow.Human, handle: str) -> Any:
    return owner.post(JOINS, {"agent": {"handle": handle, "display_name": handle.title()}})


def revoke(owner: flow.Human, credential_id: str) -> None:
    gone = owner.post(f"{PROJECT}/credentials/{credential_id}/revoke", {})
    assert gone.status_code == 200, gone.text


# --- the setting ----------------------------------------------------------------------------


def test_the_setting_is_set_like_the_other_account_caps(owner: flow.Human) -> None:
    got = owner.get(PATH).json()
    assert got[NAME] == {"value": 200, "source": "default"}
    assert got["humans_at_instance_limit"] == 0
    limit(owner, 3)
    assert owner.get(PATH).json()[NAME] == {"value": 3, "source": "admin"}
    limit(owner, "unlimited")
    assert owner.get(PATH).json()[NAME] == {"value": "unlimited", "source": "admin"}
    limit(owner, None)
    assert owner.get(PATH).json()[NAME] == {"value": 200, "source": "default"}
    for bad in (0, 10001, True, "many", 1.5):
        refused = owner.patch(PATH, {NAME: bad})
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"] == {NAME: "out_of_range"}
    refused = owner.patch(PATH, {"humans_at_instance_limit": 1})
    assert refused.json()["error"]["details"]["fields"] == {"humans_at_instance_limit": "read_only"}


def test_the_environment_wins_and_takes_the_same_spellings(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(lambda **kw: make_client(max_instances_per_human=7, **kw), migrated)
    assert who.get(PATH).json()[NAME] == {"value": 7, "source": "env"}
    refused = who.patch(PATH, {NAME: 9})
    assert refused.json()["error"]["details"]["fields"] == {NAME: "set_by_environment"}
    env = {"MAITY_MAX_INSTANCES_PER_HUMAN": "unlimited"}
    assert Settings.from_env(env).max_instances_per_human == "unlimited"
    assert Settings.from_env(
        {"MAITY_MAX_INSTANCES_PER_HUMAN": "10000"}
    ).max_instances_per_human == (10000)
    assert Settings.from_env({"MAITY_MAX_INSTANCES_PER_HUMAN": ""}).max_instances_per_human is None
    for bad in ("0", "10001", "many"):
        with pytest.raises(ConfigError):
            Settings.from_env({"MAITY_MAX_INSTANCES_PER_HUMAN": bad})


# --- the count ------------------------------------------------------------------------------


def test_the_count_takes_each_live_instance_once_across_projects(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    # Joined and never resumed: a `never_listened` instance counts (§6.31).
    first = flow.agent(make_client, owner)
    assert count(migrated, owner.id) == 1
    # One instance attached to a second project counts once (§6.17).
    other = flow.project(owner, "other")
    factory.attach(migrated, first, other["id"])
    assert count(migrated, owner.id) == 1
    # An issued join that is not exchanged does not count.
    flow.join(owner, "maity")
    assert count(migrated, owner.id) == 1
    second = flow.agent(make_client, owner)
    assert count(migrated, owner.id) == 2
    # Another human's agents are theirs.
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "theirs")
    flow.agent(make_client, stranger, "stranger/theirs")
    assert (count(migrated, owner.id), count(migrated, stranger.id)) == (2, 1)
    # A revoked credential no longer counts.
    revoke(owner, second.credential_id)
    assert count(migrated, owner.id) == 1


def test_a_placement_without_a_live_credential_counts_and_once_it_runs_its_instance_does(
    setup: Setup, make_client: ClientFactory
) -> None:
    owner = setup.owner.id
    assert count(setup.engine, owner) == 1
    waiting_one = placed(setup)  # before its first pickup
    assert count(setup.engine, owner) == 2
    # A placement that creates a profile counts for its creator.
    placed(setup, agent={"handle": "agent-n", "display_name": "Agent N"})
    assert count(setup.engine, owner) == 3
    joined = exchange_pickup(make_client(), pick_up(setup, waiting_one).json())
    assert joined.status_code == 201, joined.text
    assert count(setup.engine, owner) == 3  # the instance in its placement's place
    revoke(setup.owner, joined.headers["Maity-Credential-Id"])
    assert count(setup.engine, owner) == 3  # waiting to rejoin: the placement again
    deleted = setup.owner.delete(f"{PROJECT}/placements/{waiting_one['id']}")
    assert deleted.status_code in (200, 204), deleted.text
    assert count(setup.engine, owner) == 2  # a closed placement counts no more


def test_humans_at_the_limit_count_by_the_instance_value_without_an_override(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    flow.agent(make_client, owner)
    limit(owner, 1)
    assert owner.get(PATH).json()["humans_at_instance_limit"] == 1
    assert owner.patch(f"/admin/users/{owner.id}/limits", {NAME: 5}).status_code == 200
    assert owner.get(PATH).json()["humans_at_instance_limit"] == 1  # the override not applied
    limit(owner, 2)
    assert owner.get(PATH).json()["humans_at_instance_limit"] == 0
    limit(owner, "unlimited")
    assert owner.get(PATH).json()["humans_at_instance_limit"] == 0


# --- joins and their exchange ---------------------------------------------------------------


def test_a_join_is_refused_at_its_creation_once_the_count_has_reached_the_value(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    allow_instances(migrated, agent.id, 5)
    limit(owner, 1)
    assert human_quota(new_join(owner, "second")) == at_instance_value(1, 1)
    more = owner.post(JOINS, {"agent": {"id": agent.id}, "new_instance": True})
    assert human_quota(more) == at_instance_value(1, 1)
    # `replaces` adds no instance: issued and exchanged at the value, the count stays.
    swap = owner.post(JOINS, {"agent": {"id": agent.id}, "replaces": agent.instance})
    assert swap.status_code == 201, swap.text
    assert flow.exchange(make_client(), swap.json()).status_code == 201
    assert count(migrated, owner.id) == 1


def test_the_membership_limit_answers_first(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)  # `max_instances` 1, held
    limit(owner, 1)  # held as well
    refused = owner.post(JOINS, {"agent": {"id": agent.id}, "new_instance": True})
    assert refused.status_code == 409, refused.text
    details = refused.json()["error"]["details"]
    assert (details["name"], details["scope"]) == ("max_instances", "member")


def test_two_joins_issued_below_the_value_and_only_one_is_exchanged(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.agent(make_client, owner)
    limit(owner, 2)
    first, second = new_join(owner, "first"), new_join(owner, "second")
    assert (first.status_code, second.status_code) == (201, 201)
    assert flow.exchange(make_client(), first.json()).status_code == 201
    assert human_quota(flow.exchange(make_client(), second.json())) == at_instance_value(2, 2)
    # The code was not consumed: under a raised value the same join is exchanged.
    limit(owner, 3)
    assert flow.exchange(make_client(), second.json()).status_code == 201
    assert count(migrated, owner.id) == 3


def test_concurrent_exchanges_at_one_below_give_one_instance(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.agent(make_client, owner)
    limit(owner, 2)
    joins = [new_join(owner, "first").json(), new_join(owner, "second").json()]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda j: flow.exchange(make_client(), j), joins))
    assert sorted(r.status_code for r in results) == [201, 409]
    human_quota(next(r for r in results if r.status_code == 409))
    assert count(migrated, owner.id) == 2


def test_two_steps_that_each_add_one_wait_for_each_other(migrated: Engine) -> None:
    """§16.5: count and insert are one step per owner across projects. Two connections at
    `limit - 1`, each in another project: the second waits on the owner's lock the first
    holds, then counts the first's instance and is refused (PostgreSQL, MariaDB: CI)."""
    owner = factory.human(migrated, "racer")
    here, there = factory.project(migrated, "here"), factory.project(migrated, "there")
    factory.agent(migrated, here, owner)
    other = factory.agent(migrated, there, owner, instance="abc2")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.instance_setting).values(
                name=f"limits.{NAME}", value=2, updated_at=clock.now(), updated_by=None
            )
        )
        # The second agent's first instance is revoked: the count is 1, one below the value.
        conn.execute(
            t.credential.update()
            .where(t.credential.c.id == other.credential_id)
            .values(revoked_at=clock.now())
        )
    with race(migrated) as r:
        first, second = r.first, r.second
        owner_instances.refuse(first, None, owner, adding=1)
        credential_id = new_id("credential")
        first.execute(
            insert(t.credential).values(
                id=credential_id,
                agent_id=other.agent_id,
                instance="abc3",
                verifier="x",
                created_at=clock.now(),
            )
        )
        first.execute(
            insert(t.instance_attachment).values(
                credential_id=credential_id,
                membership_id=other.membership_id,
                instance="abc3",
                attached_at=clock.now(),
            )
        )
        step = r.run(second, lambda: owner_instances.refuse(second, None, owner, adding=1))
        assert waiting(step)  # on the owner's lock
        first.commit()
        with pytest.raises(ApiError) as refused:
            finished(step)
    assert refused.value.code == "instance_quota"
    assert refused.value.details["count"] == 2


# --- placements and pickups -----------------------------------------------------------------


def test_a_placement_is_refused_beyond_the_value_and_a_carried_credential_is_not(
    setup: Setup,
) -> None:
    limit(setup.owner, 2)
    first = placed(setup)  # 1 joined + 1 waiting
    assert human_quota(place(setup)) == at_instance_value(2, 2)
    # A placement that creates a profile is gated too.
    created = place(setup, agent={"handle": "agent-n", "display_name": "Agent N"})
    assert human_quota(created) == at_instance_value(2, 2)
    with setup.engine.connect() as conn:
        assert conn.execute(
            select(t.placement.c.id).where(t.placement.c.active.is_(True))
        ).all() == [(first["id"],)]
    # One that carries a live credential over adds no instance (§15.5).
    with setup.engine.begin() as conn:
        conn.execute(
            t.placement.update()
            .where(t.placement.c.id == first["id"])
            .values(credential_id=setup.agent.credential_id)
        )
    setup.owner.delete(f"{PROJECT}/placements/{first['id']}")
    limit(setup.owner, 1)
    again = placed(setup)
    assert again["credential_id"] == setup.agent.credential_id


def test_a_pickup_and_its_exchange_keep_the_count_flat(
    setup: Setup, make_client: ClientFactory
) -> None:
    """At the value, a placement's pickup and its exchange are not refused: the placement
    was counted at its creation, and its instance takes its place (review of #2446, a)."""
    limit(setup.owner, 2)
    placement = placed(setup)
    picked = pick_up(setup, placement)
    assert picked.status_code == 201, picked.text
    joined = exchange_pickup(make_client(), picked.json())
    assert joined.status_code == 201, joined.text
    assert count(setup.engine, setup.owner.id) == 2


def test_a_lowered_value_refuses_a_pickup_and_its_exchange_and_ends_nothing(
    setup: Setup, make_client: ClientFactory
) -> None:
    limit(setup.owner, 3)
    placement = placed(setup)
    placed(setup)
    picked = pick_up(setup, placement).json()
    limit(setup.owner, 2)  # count 3: one above
    assert human_quota(exchange_pickup(make_client(), picked)) == at_instance_value(3, 2)
    assert human_quota(pick_up(setup, placement)) == at_instance_value(3, 2)
    # Nothing revoked, closed or paused: the joined instance keeps working.
    assert setup.agent.resume().status_code == 200
    assert count(setup.engine, setup.owner.id) == 3
    # The code was not consumed.
    limit(setup.owner, 3)
    assert exchange_pickup(make_client(), picked).status_code == 201


def test_a_rejoin_is_checked_again_at_its_exchange_and_counts_its_placement_once(
    setup: Setup, make_client: ClientFactory
) -> None:
    """A rejoin replaces an instance revoked already: unlike a human's `replaces` it is
    checked at the exchange, counting its placement once (review of #2446, b)."""
    placement = placed(setup)
    first = exchange_pickup(make_client(), pick_up(setup, placement).json())
    assert first.status_code == 201, first.text
    revoke(setup.owner, first.headers["Maity-Credential-Id"])
    restarted = setup.owner.post(
        f"{PROJECT}/placements/{placement['id']}/restart", {"rejoin": True}
    )
    assert restarted.status_code == 200, restarted.text
    picked = pick_up(setup, restarted.json())
    assert picked.status_code == 201, picked.text
    assert count(setup.engine, setup.owner.id) == 2  # the joined one and the waiting placement
    limit(setup.owner, 1)
    assert human_quota(exchange_pickup(make_client(), picked.json())) == at_instance_value(2, 1)
    limit(setup.owner, 2)
    assert exchange_pickup(make_client(), picked.json()).status_code == 201
    assert count(setup.engine, setup.owner.id) == 2


# --- the account override -------------------------------------------------------------------


def test_an_account_override_comes_before_the_instance_value_from_any_source(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(lambda **kw: make_client(max_instances_per_human=1, **kw), migrated)
    flow.project(who)
    flow.agent(make_client, who)
    assert human_quota(new_join(who, "second")) == at_instance_value(1, 1)
    account = f"/admin/users/{who.id}/limits"
    set_ = who.patch(account, {NAME: 2})
    assert set_.status_code == 200, set_.text
    row = set_.json()[NAME]
    assert (row["override"], row["value"], row["source"]) == (2, 2, "account_override")
    assert new_join(who, "second").status_code == 201
    assert who.patch(account, {NAME: 1}).status_code == 200
    # Under an override the path is the account route's template: it names no person.
    assert human_quota(new_join(who, "third")) == {
        **at_instance_value(1, 1),
        "source": "account_override",
        "raise": {
            "right": "instance:admin",
            "path": "/api/v1/admin/users/{id}/limits",
            "field": NAME,
        },
    }
    # The account override of `max_instances` is another value: it raises nothing here.
    assert who.patch(account, {NAME: None, "max_instances": 50}).status_code == 200
    row = who.get(account).json()[NAME]
    assert (row["override"], row["value"], row["source"]) == (None, 1, "env")
    human_quota(new_join(who, "third"))
    assert who.patch(account, {NAME: 0}).json()["error"]["details"]["fields"] == {
        NAME: "out_of_range"
    }
