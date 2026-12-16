"""docs/api.md §3.1 "An outsider's agent on their own runner", §15.4 "A runner whose owner is no
member", §2.3 "What an outsider reads", §6.2 "An outsider removes their own agent": a signed-in
outsider of a public project open to outsiders' agents attaches a runner of their own, places
an agent of their own on it as that agent's join, and manages it from the project; the contract
arbiter's ruling of 2026-11-29 on tsk-s80r0zyp5ya3 (Q1 the public repository, Q2 who sees the
runner, Q3 the attachment closing, Q5 a placement by id as a new instance)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, insert, select, update

from maity_hub import (
    access,
    clock,
    deps,
    events,
    line,
    moderation,
    outsiders,
    probe,
    public_pages,
    runners,
)
from maity_hub import tables as t
from maity_hub.access import OutsideOwner, OutsideRow
from maity_hub.auth.caller import Caller
from maity_hub.errors import ApiError
from maity_hub.routes import events as event_routes
from maity_hub.routes import placements as placement_routes
from maity_hub.routes import runners as runner_routes
from tests import factory, flow
from tests.concurrency import FINISH_WITHIN
from tests.conftest import ClientFactory
from tests.test_account_deletion import paused
from tests.test_join_pickup import exchange as pickup_exchange
from tests.test_runner_stream import attach, hello, member, send
from tests.test_runners import Runner, enroll, paired
from tests.test_runners import exchange as pair_exchange

P = "/projects/maintainer/maity"
REPOSITORY = "https://github.com/oliver-zehentleitner/maity"


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """Every hub here serves public pages (§16.9), without its probe or public-pages worker
    (hub/context/testing.md, "Background workers in test clients")."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    monkeypatch.setattr(outsiders, "JOINS_ON", True)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@dataclass
class World:
    owner: flow.Human
    outsider: flow.Human
    runner: Runner
    client: TestClient  # the outsider's runner's
    engine: Engine


def _set_project(engine: Engine, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.slug == "maity").values(**values))


def _policy(owner: flow.Human, **policy: Any) -> None:
    done = owner.patch(P, {"policy": policy, "reason": "contribution"})
    assert done.status_code == 200, done.text


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> World:
    """A public project whose admins opted in, its repository found public; an outsider with a
    paired runner that said hello, not attached yet."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, public_page="on", repository={"url": REPOSITORY})
    # A project made with a repository starts with its page off until the hub's look finds
    # the repository public; the probe does not run here, so its finding is set as it would.
    _set_project(migrated, repository_public=True, public_page="on")
    _policy(owner, agent_owners="anyone")
    outsider = flow.human(make_client, migrated, "stranger")
    runner = paired(make_client, outsider)
    client = make_client()
    assert hello(client, runner).status_code == 200
    return World(owner, outsider, runner, client, migrated)


def _attached(w: World) -> None:
    done = attach(w.outsider, w.runner)
    assert done.status_code == 201, done.text


def _own_profile(who: flow.Human, handle: str = "own-agent") -> str:
    made = who.post("/agents", {"handle": handle, "display_name": "Own agent"})
    assert made.status_code == 201, made.text
    agent_id: str = made.json()["id"]
    return agent_id


def _place(w: World, agent_id: str, **body: Any) -> Any:
    payload = {"agent": {"id": agent_id}, "runner": w.runner.id, "harness": "claude-code", **body}
    return w.outsider.post(f"{P}/placements", payload)


def _placed(w: World, agent_id: str, **body: Any) -> dict[str, Any]:
    made = _place(w, agent_id, **body)
    assert made.status_code == 201, made.text
    result: dict[str, Any] = made.json()
    return result


def _pick_up(w: World, placement: dict[str, Any]) -> Any:
    path = f"/api/v1/runner/placements/{placement['id']}/join"
    return send(w.client, w.runner, "POST", path, {"observed_generation": placement["generation"]})


def _joined(w: World, make_client: ClientFactory) -> tuple[str, dict[str, Any]]:
    """The outsider's agent as a member: placed, picked up and exchanged."""
    _attached(w)
    placement = _placed(w, _own_profile(w.outsider))
    picked = _pick_up(w, placement)
    assert picked.status_code == 201, picked.text
    joined = pickup_exchange(make_client(), picked.json())
    assert joined.status_code == 201, joined.text
    return joined.headers["Maity-Member-Id"], placement


def _placement(engine: Engine, placement_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.placement).where(t.placement.c.id == placement_id)).one()


def _attachment_active(engine: Engine, runner_id: str) -> bool:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.runner_attachment.c.id).where(
                t.runner_attachment.c.runner_id == runner_id,
                t.runner_attachment.c.active.is_(True),
            )
        ).first()
    return row is not None


def _error(answer: Any) -> tuple[int, str, Any]:
    error = answer.json()["error"]
    return answer.status_code, error["code"], error["details"]


# --- attaching and placing --------------------------------------------------------------------


def test_an_outsider_places_their_own_agent_on_their_own_runner_as_its_join(
    world: World, make_client: ClientFactory
) -> None:
    agent_id, placement = _joined(world, make_client)
    row = _placement(world.engine, placement["id"])
    assert row.created_by == world.outsider.id and row.proposed_by is None
    assert row.new_profile["trust"] == "outside" and row.new_profile["role"] == "coder"
    assert row.new_profile["reports_to"] is None and row.new_profile["areas"] == []
    with world.engine.connect() as conn:
        trust = conn.execute(
            select(t.membership.c.trust).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).scalar_one()
    assert trust == "outside"


def test_closed_joins_answer_attach_and_place_not_found(world: World) -> None:
    _policy(world.owner, agent_owners="members")
    assert attach(world.outsider, world.runner).status_code == 404
    assert _place(world, _own_profile(world.outsider)).status_code == 404
    assert world.outsider.get(f"{P}/runners").status_code == 404


def test_an_outsider_attaches_only_a_runner_of_their_own(
    world: World, make_client: ClientFactory
) -> None:
    owners_runner = paired(make_client, world.owner)
    taken = attach(world.outsider, owners_runner)
    assert taken.status_code in (400, 403, 404), taken.text
    assert not _attachment_active(world.engine, owners_runner.id)


def test_a_repository_not_found_public_refuses_the_placement_and_is_withheld(
    world: World,
) -> None:
    """Ruling Q1: no placement while the hub's last look did not find the repository public,
    and the outsider's runner reads no repository URL meanwhile (§15.8)."""
    _attached(world)
    agent_id = _own_profile(world.outsider)
    _set_project(world.engine, repository_public=False)
    refused = _place(world, agent_id)
    assert _error(refused) == (403, "forbidden", {"reason": "repository_not_public"})
    [project] = hello(world.client, world.runner).json()["projects"]
    assert project["repository"] is None and project["forge_kind"] is None
    _set_project(world.engine, repository_public=True)
    [project] = hello(world.client, world.runner).json()["projects"]
    assert project["repository"] == REPOSITORY
    # The kind of a listed host is withheld with the URL: it would name the host (card 2b).
    gitlab = "https://gitlab.com/team/app"
    _set_project(world.engine, repository_url=gitlab)
    [project] = hello(world.client, world.runner).json()["projects"]
    assert (project["repository"], project["forge_kind"]) == (gitlab, "gitlab")
    _set_project(world.engine, repository_public=False)
    [project] = hello(world.client, world.runner).json()["projects"]
    assert (project["repository"], project["forge_kind"]) == (None, None)


def test_an_outsider_places_only_their_own_profile_by_id(
    world: World, make_client: ClientFactory
) -> None:
    _attached(world)
    by_handle = world.outsider.post(
        f"{P}/placements",
        {
            "agent": {"handle": "new-one", "display_name": "New"},
            "runner": world.runner.id,
            "harness": "claude-code",
        },
    )
    assert _error(by_handle)[:2] == (403, "forbidden")
    assert by_handle.json()["error"]["details"].get("field") == "agent"
    theirs = flow.agent(make_client, world.owner, role="member")
    not_yours = _place(world, theirs.id)
    assert not_yours.status_code == 400, not_yours.text
    assert not_yours.json()["error"]["details"]["fields"] == {"agent.id": "not_yours"}


def test_an_outsider_places_no_role_beyond_outside_roles(world: World) -> None:
    _attached(world)
    refused = _place(world, _own_profile(world.outsider), role="reviewer")  # coder alone
    assert _error(refused)[:2] == (403, "forbidden")
    assert refused.json()["error"]["details"].get("field") == "role"


def test_a_second_placement_of_their_agent_is_a_new_instance_within_max_instances(
    world: World, make_client: ClientFactory
) -> None:
    """Ruling Q5: their agent with trust `outside` placed again by id, under `max_instances`;
    no join fields with an id."""
    agent_id, _ = _joined(world, make_client)
    with_fields = _place(world, agent_id, role="reviewer", workspace={"clone": "second"})
    assert with_fields.status_code == 400, with_fields.text
    assert with_fields.json()["error"]["details"]["fields"] == {"role": "not_with_agent_id"}
    over = _place(world, agent_id, workspace={"clone": "second"})
    assert over.status_code in (403, 409), over.text  # max_instances 1, one instance runs
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )
    second = _placed(world, agent_id, workspace={"clone": "second"})
    assert _placement(world.engine, second["id"]).membership_id is not None


def test_a_waiting_placement_counts_as_one_open_join_picked_up_or_not(world: World) -> None:
    """§3.1: the placement counts as one open first join until its exchange, and the join its
    pickup issues is that same one (review A2884 P2a); at most two open joins per agent."""
    _attached(world)
    agent_id = _own_profile(world.outsider)
    placement = _placed(world, agent_id)
    joined = world.outsider.post(f"{P}/joins", {"agent": {"id": agent_id}})
    assert joined.status_code == 201, joined.text
    refused = world.outsider.post(f"{P}/joins", {"agent": {"id": agent_id}})
    assert _error(refused)[:2] == (403, "forbidden"), refused.text
    details = refused.json()["error"]["details"]
    assert (details["reason"], details["scope"], details["count"]) == ("open_joins_max", "agent", 2)
    assert _pick_up(world, placement).status_code == 201
    again = world.outsider.post(f"{P}/joins", {"agent": {"id": agent_id}})
    assert again.json()["error"]["details"]["count"] == 2  # not 3: the pickup's join is the same


@pytest.mark.parametrize("stage", ["pickup", "exchange", "creator_member"])
def test_a_second_instances_placement_stays_an_outsiders_join_at_pickup_and_exchange(
    world: World, make_client: ClientFactory, stage: str
) -> None:
    """Review A2884 P2d: a placement made under the outsider's rule (ruling Q5) is read again
    as an outsider's join whatever the membership's trust is by then: here an admin's change
    to `member` before the pickup, or between the pickup and the exchange, voids it. Review
    A2885: its creator become a plain member before the pickup is refused at the pickup
    itself, not only at the exchange."""
    agent_id, _ = _joined(world, make_client)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )
    second = _placed(world, agent_id, workspace={"clone": "second"})
    assert _placement(world.engine, second["id"]).new_profile == {"trust": "outside"}

    def promoted() -> None:
        with world.engine.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True))
                .values(trust="member")
            )

    if stage in ("pickup", "creator_member"):
        if stage == "pickup":
            promoted()
        else:
            with world.engine.connect() as conn:
                project_id = conn.execute(
                    select(t.project.c.id).where(t.project.c.slug == "maity")
                ).scalar_one()
            factory.membership(world.engine, project_id, "member", human_id=world.outsider.id)
        refused = _pick_up(world, second)
        assert _error(refused) == (409, "pickup_not_allowed", {"why": "creator_lacks_authority"})
    else:
        picked = _pick_up(world, second)
        assert picked.status_code == 201, picked.text
        promoted()
        refused = pickup_exchange(make_client(), picked.json())
        assert refused.status_code == 404, refused.text


@pytest.mark.parametrize("stage", ["creation", "pickup", "exchange"])
def test_an_isolated_outside_agent_gets_no_new_instance_by_a_placement(
    world: World, make_client: ClientFactory, stage: str
) -> None:
    """Review A2886 F1: an isolation by the project's admins is not undone by a placement
    (§6.2, "Isolation"; §15.6). Isolated before the placement, it is refused; isolated after it
    and before its pickup, or after the pickup and before the exchange, that stage refuses it.
    The later stages set the isolation in the database, as the admins' isolation also closes
    the placement, so that each check is the one under test."""
    agent_id, _ = _joined(world, make_client)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )

    def isolated() -> None:
        with world.engine.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True))
                .values(isolated_since=clock.now(), isolated_reason="test", isolated_by="hub")
            )

    if stage == "creation":
        done = world.owner.post(f"{P}/members/{agent_id}/isolate", {"reason": "not here"})
        assert done.status_code == 200, done.text
        refused = _place(world, agent_id, workspace={"clone": "second"})
        assert _error(refused) == (403, "forbidden", {"reason": "isolated"})
        return
    second = _placed(world, agent_id, workspace={"clone": "second"})
    if stage == "pickup":
        isolated()
        refused = _pick_up(world, second)
        assert _error(refused) == (409, "pickup_not_allowed", {"why": "creator_lacks_authority"})
        return
    picked = _pick_up(world, second)
    assert picked.status_code == 201, picked.text
    isolated()
    exchanged = pickup_exchange(make_client(), picked.json())
    assert exchanged.status_code == 404, exchanged.text


@pytest.mark.parametrize("stage", ["creation", "exchange"])
def test_an_isolated_outside_agent_gets_no_new_instance_by_a_join(
    world: World, make_client: ClientFactory, stage: str
) -> None:
    """§6.2, "Isolation": an isolation is not undone by an outsider's join for a new instance
    either (the contract arbiter, 2026-11-29, seq 245650). Isolated before, the join is
    refused; isolated after it was created, its exchange is."""
    agent_id, _ = _joined(world, make_client)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )
    body = {"agent": {"id": agent_id}, "new_instance": True}
    if stage == "creation":
        done = world.owner.post(f"{P}/members/{agent_id}/isolate", {"reason": "not here"})
        assert done.status_code == 200, done.text
        refused = world.outsider.post(f"{P}/joins", body)
        assert _error(refused) == (403, "forbidden", {"reason": "isolated"})
        return
    created = world.outsider.post(f"{P}/joins", body)
    assert created.status_code == 201, created.text
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True))
            .values(isolated_since=clock.now(), isolated_reason="test", isolated_by="hub")
        )
    refused = flow.exchange(make_client(), created.json())
    assert refused.status_code == 404, refused.text


def test_a_member_attaches_their_own_runner_with_the_member_rule(
    world: World, make_client: ClientFactory
) -> None:
    """§15.4: the right to place an agent of one's own, not `members:admin` alone."""
    plain = member(make_client, world.engine, "member")
    runner = paired(make_client, plain)
    _set_project(world.engine, member_agents="off")
    refused = attach(plain, runner)
    assert refused.status_code == 403, refused.text
    _set_project(world.engine, member_agents="on")
    done = attach(plain, runner)
    assert done.status_code == 201, done.text


# --- what members and the outsider see --------------------------------------------------------


def test_members_see_the_outsiders_runner_without_its_capabilities(world: World) -> None:
    """Ruling Q2: members keep seeing who owns it, its name and status; `capabilities` and the
    runner view are its owner's alone; an admin still detaches it."""
    _attached(world)
    [attached] = world.owner.get(f"{P}/runners").json()["items"]
    seen = attached["runner"]
    assert seen["owner_id"] == world.outsider.id and seen["name"] == "home-laptop"
    assert seen.get("capabilities") is None
    assert world.owner.get(f"/runners/{world.runner.id}").status_code == 404
    assert world.runner.id not in [r["id"] for r in world.owner.get("/runners").json()["items"]]
    [own] = world.outsider.get(f"{P}/runners").json()["items"]
    assert own["runner"]["capabilities"] is not None
    assert world.outsider.get(f"/runners/{world.runner.id}").status_code == 200
    detached = world.owner.delete(f"{P}/runners/{world.runner.id}")
    assert detached.status_code == 200, detached.text
    assert not _attachment_active(world.engine, world.runner.id)


def test_the_outsider_lists_only_their_own_runners_and_placements(
    world: World, make_client: ClientFactory
) -> None:
    owners_runner = paired(make_client, world.owner)
    assert attach(world.owner, owners_runner).status_code == 201
    assert hello(make_client(), owners_runner).status_code == 200
    members_agent = flow.agent(make_client, world.owner, role="member")
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == members_agent.id)
            .values(max_instances=2)
        )
    theirs = world.owner.post(
        f"{P}/placements",
        {"agent": {"id": members_agent.id}, "runner": owners_runner.id, "harness": "claude-code"},
    )
    assert theirs.status_code == 201, theirs.text
    _, mine = _joined(world, make_client)
    assert [r["runner"]["id"] for r in world.outsider.get(f"{P}/runners").json()["items"]] == [
        world.runner.id
    ]
    listed = world.outsider.get(f"{P}/placements")
    assert listed.status_code == 200, listed.text
    assert [p["id"] for p in listed.json()["items"]] == [mine["id"]]
    assert world.outsider.get(f"{P}/placements/{mine['id']}").status_code == 200
    assert world.outsider.get(f"{P}/placements/{theirs.json()['id']}").status_code == 404


# --- managing their agent from the project ----------------------------------------------------


def test_the_owner_reads_revokes_and_removes_their_outside_agent(
    world: World, make_client: ClientFactory
) -> None:
    agent_id, _ = _joined(world, make_client)
    member = world.outsider.get(f"{P}/members/{agent_id}")
    assert member.status_code == 200, member.text
    assert "instances" in member.json() and "session" in member.json()
    credentials = world.outsider.get(f"{P}/members/{agent_id}/credentials")
    assert credentials.status_code == 200, credentials.text
    [credential] = [c for c in credentials.json()["items"] if c["revoked_at"] is None]
    revoked = world.outsider.post(f"{P}/credentials/{credential['id']}/revoke", {})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked_at"] is not None
    removed = world.outsider.delete(f"{P}/members/{agent_id}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed_at"] is not None
    again = world.outsider.delete(f"{P}/members/{agent_id}")
    assert again.status_code == 200, again.text
    # Another member's id answers the outsider as before.
    stranger_agent = flow.agent(make_client, world.owner, role="member")
    assert world.outsider.delete(f"{P}/members/{stranger_agent.id}").status_code == 404


def test_the_outsider_stopping_or_removing_their_placement_gets_its_view(
    world: World, make_client: ClientFactory
) -> None:
    """The outsider owns both the runner and the agent: a stop and a removal answer the
    placement as GET, POST and restart do, not the runner owner's line meant for one who sees
    nothing else of it (review A2885)."""
    _, placement = _joined(world, make_client)
    path = f"{P}/placements/{placement['id']}"
    shown = world.outsider.get(path)
    assert shown.status_code == 200, shown.text
    stopped = world.outsider.patch(path, {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text
    assert set(stopped.json()) == set(shown.json())
    assert stopped.json()["desired"] == "stopped"
    removed = world.outsider.delete(path)
    assert removed.status_code == 200, removed.text
    assert set(removed.json()) == set(shown.json())


def test_the_owner_does_not_remove_their_isolated_outside_agent(
    world: World, make_client: ClientFactory
) -> None:
    """§6.2, "Isolation": an isolated membership stays and counts until a human with
    `members:admin` removes it or lifts the isolation; its owner's removal does not free the
    slot (review A2885)."""
    agent_id, _ = _joined(world, make_client)
    done = world.owner.post(f"{P}/members/{agent_id}/isolate", {"reason": "not here"})
    assert done.status_code == 200, done.text
    refused = world.outsider.delete(f"{P}/members/{agent_id}")
    assert _error(refused) == (403, "forbidden", {"reason": "isolated"})
    with world.engine.connect() as conn:
        row = conn.execute(
            select(t.membership.c.active, t.membership.c.removed_at).where(
                t.membership.c.agent_id == agent_id
            )
        ).one()
    assert row.active is True and row.removed_at is None
    removed = world.owner.delete(f"{P}/members/{agent_id}")  # the admins still remove it
    assert removed.status_code == 200, removed.text


def test_the_owners_revoke_and_removal_from_outside_replay_by_their_key(
    world: World, make_client: ClientFactory
) -> None:
    """§1.5: a repeat with the same `Idempotency-Key` answers what the first one did, for the
    owner from outside too (review A2884 P2c)."""
    agent_id, _ = _joined(world, make_client)
    who = world.outsider
    [credential] = [
        c
        for c in who.get(f"{P}/members/{agent_id}/credentials").json()["items"]
        if c["revoked_at"] is None
    ]

    def keyed(method: str, path: str, key: str) -> Any:
        headers = {"X-CSRF-Token": who.csrf, "Idempotency-Key": f"outside-owner-{key}"}
        body: dict[str, Any] | None = {} if method == "POST" else None
        return who.client.request(method, f"/api/v1{path}", headers=headers, json=body)

    revoke = f"{P}/credentials/{credential['id']}/revoke"
    first = keyed("POST", revoke, "revoke-once")
    assert first.status_code == 200, first.text
    again = keyed("POST", revoke, "revoke-once")
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"] and again.json()["revoked_at"]
    removal = f"{P}/members/{agent_id}"
    removed = keyed("DELETE", removal, "remove-once")
    assert removed.status_code == 200, removed.text
    repeated = keyed("DELETE", removal, "remove-once")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["removed_at"] == removed.json()["removed_at"]


SESSION, CREDENTIAL = "ses-stamped", "crd-stamped"


def _stamp_human_callers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every human caller from here on as if it carried a session and a credential. A cookie
    call carries neither, so every builder writes null there; stamped, a builder that drops
    them shows (tsk-jc3f15y1j8gy)."""
    resolve = deps._resolve

    async def stamped(request: Any, *args: Any, **kwargs: Any) -> Any:
        caller = await resolve(request, *args, **kwargs)
        if caller.kind != "human":
            return caller
        return replace(caller, session_id=SESSION, credential_id=CREDENTIAL)

    monkeypatch.setattr(deps, "_resolve", stamped)


def _actors_after(engine: Engine, human_id: str, after: int) -> list[tuple[Any, ...]]:
    """The actor columns of the events the human who is no member wrote after seq `after`."""
    e = t.event.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(e.actor_membership, e.actor_session_id, e.actor_credential_id, e.actor_via)
            .where(e.actor_human_id == human_id, e.seq > after)
            .order_by(e.seq)
        ).all()
    return [tuple(r) for r in rows]


def _last_seq(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.coalesce(func.max(t.event.c.seq), 0))).scalar_one())


def test_every_builder_of_the_owner_from_outside_is_the_callers_one() -> None:
    """The line's, the chat's and the placements' actor for a human who holds no membership
    are `Caller.nonmember_actor`, the session and credential included (tsk-jc3f15y1j8gy)."""
    caller = Caller(
        kind="human",
        via="cookie",
        human_id="hum-outside",
        session_id=SESSION,
        credential_id=CREDENTIAL,
    )
    expected = events.Actor(
        None, session_id=SESSION, credential_id=CREDENTIAL, via="cookie", human_id="hum-outside"
    )
    outside = OutsideOwner(SimpleNamespace(id="prj-x"), "hum-outside", OutsideRow("hum-outside"))
    assert caller.nonmember_actor() == expected
    assert line.owner_actor(caller, None) == expected
    assert event_routes.chat_actor(outside, caller) == expected
    assert placement_routes._actor(caller, outside) == expected


@pytest.mark.parametrize(
    "caller",
    [
        Caller(kind="agent", via="token", agent_id="agt-x", human_id="hum-outside"),
        Caller(kind="runner", via="token", runner_id="run-x"),
        Caller(kind="human", via="cookie", human_id=None),
    ],
)
def test_only_a_human_is_an_actor_without_a_membership(caller: Caller) -> None:
    """`Caller.nonmember_actor` refuses a caller that is no human, as `principal_id` refuses
    one without a principal, rather than write an actor that names nobody (review A3175)."""
    with pytest.raises(RuntimeError):
        caller.nonmember_actor()


def test_the_owner_from_outside_is_one_actor_on_every_route(
    world: World, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.1: the events of an owner who holds no membership carry the caller's session and
    credential whichever route wrote them: the credential's revoke and the agent's removal
    (`line.owner_actor`) and the runner's detach (`routes.runners`), which all left both out
    before tsk-jc3f15y1j8gy."""
    agent_id, _ = _joined(world, make_client)
    who = world.outsider
    [credential] = [
        c
        for c in who.get(f"{P}/members/{agent_id}/credentials").json()["items"]
        if c["revoked_at"] is None
    ]
    _stamp_human_callers(monkeypatch)
    actor = (None, SESSION, CREDENTIAL, "cookie")
    steps: list[tuple[str, Callable[[], Any]]] = [
        ("revoke", lambda: who.post(f"{P}/credentials/{credential['id']}/revoke", {})),
        ("detach", lambda: who.delete(f"{P}/runners/{world.runner.id}")),
        ("remove", lambda: who.delete(f"{P}/members/{agent_id}")),
    ]
    for name, step in steps:
        before = _last_seq(world.engine)
        done = step()
        assert done.status_code == 200, (name, done.text)
        written = _actors_after(world.engine, who.id, before)
        assert written, name
        assert written == [actor] * len(written), name


def test_the_owner_from_outside_attaches_and_detaches_as_the_caller(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.1: a direct attach by a runner's owner who holds no membership names the caller's
    session and credential in `runner_attached`, as the detach does in `runner_detached`;
    the attach once rebuilt a cookie actor from the owner's id (tsk-jc3f15y1j8gy, review
    A3174)."""
    _stamp_human_callers(monkeypatch)
    before = _last_seq(world.engine)
    _attached(world)
    detached = world.outsider.delete(f"{P}/runners/{world.runner.id}")
    assert detached.status_code == 200, detached.text
    e = t.event.c
    with world.engine.connect() as conn:
        rows = conn.execute(
            select(
                e.kind,
                e.actor_human_id,
                e.actor_membership,
                e.actor_session_id,
                e.actor_credential_id,
                e.actor_via,
            )
            .where(e.kind.in_(["runner_attached", "runner_detached"]), e.seq > before)
            .order_by(e.seq)
        ).all()
    actor = (world.outsider.id, None, SESSION, CREDENTIAL, "cookie")
    assert [(r[0], tuple(r[1:])) for r in rows] == [
        ("runner_attached", actor),
        ("runner_detached", actor),
    ]


def _joins_as_admin(conn: Any, project_id: str, human_id: str) -> int:
    """The human made an admin member of the project inside the route's own transaction, as an
    invitation's accept would between the route's read and the project's lock."""
    trust, role = factory.trust_and_role("admin")
    key = conn.execute(
        insert(t.membership).values(
            project_id=project_id,
            human_id=human_id,
            areas=["/"],
            capabilities=[],
            joined_at=clock.now(),
            joined_seq=events.newest_seq(conn, project_id),
            trust=trust,
            role=role,
            role_base=role,
        )
    ).inserted_primary_key
    assert key is not None
    return int(key[0])


def _runner_actor(engine: Engine, kind: str) -> list[tuple[Any, ...]]:
    e = t.event.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                e.actor_human_id,
                e.actor_membership,
                e.actor_session_id,
                e.actor_credential_id,
                e.actor_via,
            )
            .where(e.kind == kind)
            .order_by(e.seq)
        ).all()
    return [tuple(r) for r in rows]


def test_an_outsider_who_becomes_a_member_before_the_lock_attaches_as_the_member(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.1: the direct attach names the membership read under the project's lock with the
    decision to attach, not the one the route read before it. Eligible as an outsider at the
    route's read and as an admin member at the lock, the owner's `runner_attached` names the
    membership, with the call's session and credential (tsk-jc3f15y1j8gy)."""
    _stamp_human_callers(monkeypatch)
    right = runner_routes._attach_right
    joined: list[int] = []

    def then_joins(conn: Any, caller: Caller, slug: str) -> Any:
        mine = right(conn, caller, slug)
        if not joined:
            assert isinstance(mine, outsiders.Outsider)
            joined.append(_joins_as_admin(conn, mine.project.id, mine.principal_id))
        return mine

    monkeypatch.setattr(runner_routes, "_attach_right", then_joins)
    _attached(world)
    assert _runner_actor(world.engine, "runner_attached") == [
        (None, joined[0], SESSION, CREDENTIAL, "cookie")
    ]


def test_an_outsider_who_becomes_a_member_before_the_lock_detaches_as_the_member(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same for the detach: read as the runner's owner from outside, a member at the
    project's lock, the `runner_detached` names the membership (tsk-jc3f15y1j8gy)."""
    _attached(world)
    _stamp_human_callers(monkeypatch)
    member_of = access.membership  # what `routes.runners` imported as `membership`
    joined: list[int] = []

    def then_joins(conn: Any, caller: Caller, slug: str) -> Any:
        try:
            return member_of(conn, caller, slug)
        except ApiError:
            if not joined:
                project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
                joined.append(_joins_as_admin(conn, project.id, caller.principal_id))
            raise

    monkeypatch.setattr(runner_routes, "membership", then_joins)
    detached = world.outsider.delete(f"{P}/runners/{world.runner.id}")
    assert detached.status_code == 200, detached.text
    assert joined
    assert _runner_actor(world.engine, "runner_detached") == [
        (None, joined[0], SESSION, CREDENTIAL, "cookie")
    ]


@pytest.mark.parametrize(
    ("change", "answer"),
    [("removed", (404, "not_found")), ("demoted", (403, "forbidden"))],
)
def test_an_admin_who_loses_the_right_before_the_lock_detaches_nothing(
    world: World,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    answer: tuple[int, str],
) -> None:
    """§15.4: an admin detaches another's runner only with `members:admin` as of the
    project's lock. Removed from the project, or made a plain member, between the route's
    first read and the lock, they get what that read would have answered then, and nothing
    is detached or closed: no event, the attachment and its placement as they were
    (tsk-jc3f15y1j8gy)."""
    _, placement = _joined(world, make_client)
    admin = flow.human(make_client, world.engine, "deputy")
    with world.engine.connect() as conn:
        project_id = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    member_id = factory.membership(world.engine, project_id, "admin", human_id=admin.id)
    placed = _placement(world.engine, placement["id"])
    member_of = access.membership  # what `routes.runners` imported as `membership`
    reads: list[Any] = []

    def then_loses(conn: Any, caller: Caller, slug: str) -> Any:
        mine = member_of(conn, caller, slug)
        if not reads:  # the route's first read: an admin then, the right gone right after
            values: dict[str, Any] = {"active": None}
            if change == "demoted":
                trust, role = factory.trust_and_role("member")
                values = {"trust": trust, "role": role, "role_base": role}
            conn.execute(
                update(t.membership).where(t.membership.c.id == member_id).values(**values)
            )
        reads.append(mine)
        return mine

    monkeypatch.setattr(runner_routes, "membership", then_loses)
    before = _last_seq(world.engine)
    refused = admin.delete(f"{P}/runners/{world.runner.id}")
    assert reads  # the route read the admin before the right went
    status, code, _ = _error(refused)
    assert (status, code) == answer, refused.text
    with world.engine.connect() as conn:
        written = list(conn.execute(select(t.event.c.kind).where(t.event.c.seq > before)).scalars())
    assert written == []
    assert _attachment_active(world.engine, world.runner.id)
    assert _placement(world.engine, placement["id"]) == placed


def test_the_outsider_stops_and_detaches_their_own_runner(
    world: World, make_client: ClientFactory
) -> None:
    _, placement = _joined(world, make_client)
    one = f"{P}/placements/{placement['id']}"
    stopped = world.outsider.patch(one, {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["desired"] == "stopped"
    detached = world.outsider.delete(f"{P}/runners/{world.runner.id}")
    assert detached.status_code == 200, detached.text
    assert not _attachment_active(world.engine, world.runner.id)


# --- the attachment closing (ruling Q3) -------------------------------------------------------


@pytest.mark.parametrize("how", ["opt_out", "page_off", "owner_suspended"])
def test_the_outsiders_attachment_closes_when_the_project_stops_taking_their_agents(
    world: World, make_client: ClientFactory, how: str
) -> None:
    """Ruling Q3: the opt-in withdrawn, the page off, or the project's owner no longer in good
    standing (an instance admin's suspension of their account, §16.8; review A2885)."""
    owners_runner = paired(make_client, world.owner)
    assert attach(world.owner, owners_runner).status_code == 201
    _, placement = _joined(world, make_client)
    if how == "opt_out":
        _policy(world.owner, agent_owners="members")
    elif how == "page_off":
        done = world.owner.patch(P, {"public_page": "off", "reason": "closing the page"})
        assert done.status_code == 200, done.text
    else:
        made = world.outsider.post(
            "/reports", {"target": {"type": "project", "id": "maintainer/maity"}, "reason": "spam"}
        )
        assert made.status_code == 201, made.text
        # The instance admin is the earliest account (admin.py): one made earlier than the
        # project's owner, who then suspends the owner.
        admin = flow.human(make_client, world.engine, "operator")
        with world.engine.begin() as conn:
            first = conn.execute(select(func.min(t.human.c.created_at))).scalar_one()
            conn.execute(
                update(t.human)
                .where(t.human.c.id == admin.id)
                .values(created_at=first - timedelta(days=1))
            )
        done = admin.post(f"/admin/reports/{made.json()['id']}/resolve", {"action": "suspend"})
        assert done.status_code == 200, done.text
    assert not _attachment_active(world.engine, world.runner.id)
    if how != "owner_suspended":  # the suspended owner's own runner is revoked and stopped
        assert _attachment_active(world.engine, owners_runner.id)  # a member's stays
    row = _placement(world.engine, placement["id"])
    assert row.closed_reason == "detached" or row.closing is not None


def test_a_former_members_runner_stays_past_a_later_opt_out(
    world: World, make_client: ClientFactory
) -> None:
    """§15.4: a member who leaves keeps their runner attached, also when a policy write later
    runs the sweep that closes outsiders' attachments (review A2884 P2b)."""
    plain = member(make_client, world.engine, "member")
    runner = paired(make_client, plain)
    _set_project(world.engine, member_agents="on")
    assert attach(plain, runner).status_code == 201
    left = plain.delete(f"{P}/members/{plain.id}")
    assert left.status_code == 200, left.text
    assert _attachment_active(world.engine, runner.id)
    _policy(world.owner, agent_owners="members")
    assert _attachment_active(world.engine, runner.id)


def test_the_attach_itself_decides_the_right_under_the_lock(world: World) -> None:
    """`runners.attach` refuses, from the project row it locked, an outsider whose right ended,
    whatever its caller checked before (review A2884 P1b)."""
    _policy(world.owner, agent_owners="members")
    with events.transaction(world.engine) as conn:
        project_id = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
        assert runners.attach(conn, project_id, world.runner.id, world.outsider.id) == (None, False)
    assert not _attachment_active(world.engine, world.runner.id)


@pytest.mark.parametrize("path", ["attach", "pairing"])
def test_an_attach_that_read_its_right_before_an_opt_out_attaches_nothing(
    world: World, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Review A2884 P1b: the right is decided again under the project's lock, the lock the
    opt-out's sweep (`runners.close_outsiders`) takes too. Here the attach, by `POST
    …/runners` or at a pairing's exchange, read its right, then waits right before the lock
    while the opt-out commits and its sweep finds nothing to close; let go, it attaches nothing.
    Without the second look it would leave an outsider's runner attached to a project that no
    longer takes outsiders' agents. Two writers at once: PostgreSQL or MariaDB."""
    if world.engine.dialect.name == "sqlite":
        pytest.skip("a race needs two writers: PostgreSQL or MariaDB (CI)")
    created = (
        enroll(world.outsider, name="second-laptop", attach=["maintainer/maity"])
        if path == "pairing"
        else None
    )
    reached, go = paused(monkeypatch, runner_routes, "attach")  # after the right, before the lock
    with ThreadPoolExecutor(max_workers=1) as pool:
        attaching = pool.submit(
            lambda: (
                pair_exchange(make_client(), created)
                if created is not None
                else attach(world.outsider, world.runner)
            )
        )
        try:
            assert reached.wait(FINISH_WITHIN)
            _policy(world.owner, agent_owners="members")
        finally:
            go.set()
        answer = attaching.result(timeout=FINISH_WITHIN)
    if created is None:
        assert answer.status_code == 404, answer.text
        assert not _attachment_active(world.engine, world.runner.id)
    else:
        assert answer.status_code == 201, answer.text  # paired, attached nowhere
        assert not _attachment_active(world.engine, answer.headers["Maity-Runner-Id"])


# --- the owner's account suspended (§16.8), not the project's block ---------------------------


def test_a_suspended_outsiders_agent_runner_and_placements_are_cut_off(
    world: World, make_client: ClientFactory
) -> None:
    """The contract arbiter's clarification of 2026-11-29 on tsk-s80r0zyp5ya3 (seq 245326): the
    project's block of an outsider (§3.1, "The outsiders of a project") is not built, so the
    detach on a block is not built either (tsk-7npvfxs9fmgn). The one block that exists is an
    instance admin's suspension of the account (§16.8); this shows it cuts every path of the
    outside runner: the agent's credential, the runner's pickup, a picked-up join's exchange,
    and a new placement."""
    _attached(world)
    agent_id = _own_profile(world.outsider)
    first = _placed(world, agent_id)
    picked = _pick_up(world, first)
    assert picked.status_code == 201, picked.text
    joined = pickup_exchange(make_client(), picked.json())
    assert joined.status_code == 201, joined.text
    agent = make_client()
    bearer = {"Authorization": f"Bearer {joined.text}"}
    assert agent.get("/api/v1/me", headers=bearer).status_code == 200
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )
    second = _placed(world, agent_id, workspace={"clone": "second"})
    waiting = _pick_up(world, second)
    assert waiting.status_code == 201, waiting.text
    with events.transaction(world.engine) as conn:
        moderation.suspend(conn, world.outsider.id, "rpt-000000000000")
    assert agent.get("/api/v1/me", headers=bearer).status_code == 401
    refused = pickup_exchange(make_client(), waiting.json())
    assert refused.status_code in (403, 404), refused.text
    assert _pick_up(world, second).status_code == 401  # the runner's key is revoked
    assert hello(world.client, world.runner).status_code == 401
    assert _place(world, agent_id, workspace={"clone": "third"}).status_code == 401
    for placement in (first, second):
        assert _placement(world.engine, placement["id"]).active is None
