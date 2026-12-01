"""docs/api.md §3.1 "The outsiders of a project": the project's admins remove every agent of an
outsider and block them (`DELETE …/outsiders/{handle}`), and lift the block (`DELETE
…/outsiders/{handle}/block`); §15.4 "A runner whose owner is no member": the block closes the
attachments of the outsider's runners, their placements ending `detached`. The lead's rulings
of 2026-11-30 on tsk-7npvfxs9fmgn: the agents are removed (the maintainer's Q14), the declined
claim requests say `gone`, `outsider_blocked` and `outsider_unblocked` reach `members:admin`
and the confirmers, and the blocked person is told nothing beyond `…/contribution`."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import account_deletion, clock, events, outsiders, probe, public_pages
from maity_hub import tables as t
from maity_hub.errors import ApiError
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_join_pickup import exchange as pickup_exchange
from tests.test_outsider_join import _exchange
from tests.test_outsider_runners import (
    REPOSITORY,
    World,
    _attached,
    _attachment_active,
    _error,
    _joined,
    _own_profile,
    _pick_up,
    _place,
    _placed,
    _placement,
    _policy,
    _set_project,
)
from tests.test_runner_stream import attach, hello, send
from tests.test_runners import paired

P = "/projects/maintainer/maity"
TASKS = f"{P}/tasks"
BLOCK = f"{P}/outsiders/stranger"


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """As in test_outsider_runners: public pages served, no probe or public-pages worker, the
    outsiders' join switched on."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    monkeypatch.setattr(outsiders, "JOINS_ON", True)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> World:
    """As in test_outsider_runners: a public project whose admins opted in, its repository
    found public; an outsider (`stranger`) with a paired runner that said hello, not attached."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, public_page="on", repository={"url": REPOSITORY})
    _set_project(migrated, repository_public=True, public_page="on")
    _policy(owner, agent_owners="anyone")
    outsider = flow.human(make_client, migrated, "stranger")
    runner = paired(make_client, outsider)
    client = make_client()
    assert hello(client, runner).status_code == 200
    return World(owner, outsider, runner, client, migrated)


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    return found


def _join(who: flow.Human, handle: str = "own-joined") -> Any:
    return who.post(f"{P}/joins", {"agent": {"handle": handle, "display_name": "Mine"}})


def _joined_agent(w: World, make_client: ClientFactory, handle: str = "own-joined") -> flow.Agent:
    created = _join(w.outsider, handle)
    assert created.status_code == 201, created.text
    return _exchange(make_client, created.json())


def _card(owner: flow.Human, title: str) -> str:
    made = owner.post(TASKS, {"title": title, "open_to_outsiders": True})
    assert made.status_code == 201, made.text
    card_id: str = made.json()["id"]
    return card_id


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def _active(engine: Engine, agent_id: str) -> bool:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).first()
    return row is not None


def _item(owner: flow.Human, handle: str = "stranger") -> dict[str, Any] | None:
    shown = owner.get(f"{P}/outsiders")
    assert shown.status_code == 200, shown.text
    found = [i for i in shown.json()["items"] if i["person"]["handle"] == handle]
    return found[0] if found else None


def _contribution(who: flow.Human) -> dict[str, Any]:
    read = who.get(f"{P}/contribution")
    assert read.status_code == 200, read.text
    result: dict[str, Any] = read.json()
    return result


def _human(make_client: ClientFactory, engine: Engine, handle: str, trust: str) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, _project_id(engine), "coder", trust=trust, human_id=human.id)
    return human


def _set_block(w: World) -> None:
    """The block's row alone, written by hand: what the hub asks later, without what
    `DELETE …/outsiders/{handle}` closes with it, so that each later check is seen on its own."""
    project_id = _project_id(w.engine)
    with w.engine.begin() as conn:
        conn.execute(
            t.outsider_setting.insert().values(
                project_id=project_id,
                human_id=w.outsider.id,
                blocked_at=clock.now(),
                blocked_by=w.owner.id,
            )
        )


def _blocked(w: World) -> None:
    done = w.owner.delete(BLOCK)
    assert done.status_code == 204, done.text


# --- the removal and the block ------------------------------------------------------------------


def test_the_block_removes_the_agents_revokes_the_joins_and_declines_the_requests(
    world: World, make_client: ClientFactory
) -> None:
    agent = _joined_agent(world, make_client)
    held, waiting = _card(world.owner, "Held"), _card(world.owner, "Waiting")
    assert world.owner.post(f"{TASKS}/{held}/claim", {"holder": agent.id}).status_code == 200
    filed = agent.post(f"{TASKS}/{waiting}/claim", {})
    assert filed.status_code == 202, filed.text
    request_id = filed.json()["claim_request"]["id"]
    still_open = _join(world.outsider, "own-waiting")
    assert still_open.status_code == 201, still_open.text

    _blocked(world)

    assert not _active(world.engine, agent.id)
    with world.engine.connect() as conn:
        request = conn.execute(
            select(t.claim_request).where(t.claim_request.c.id == request_id)
        ).one()
        join = conn.execute(
            select(t.join_link).where(t.join_link.c.id == still_open.json()["id"])
        ).one()
        card = conn.execute(select(t.card).where(t.card.c.id == held)).one()
    assert (request.status, request.reason, request.pending) == ("declined", "gone", None)
    assert join.revoked_at is not None and join.revoked_by == world.owner.id
    assert card.claim_holder is None
    item = _item(world.owner)
    assert item is not None
    assert (item["agents"], item["open_joins"], item["claims"]) == ([], [], [])
    assert item["blocked"]["by"] == world.owner.id and item["blocked"]["since"]
    assert item["agents_max"] is None


def test_the_block_is_announced_once_to_the_admins_and_the_confirmers(
    world: World, make_client: ClientFactory
) -> None:
    _joined_agent(world, make_client)
    plain = _human(make_client, world.engine, "plain", "member")
    _blocked(world)
    again = world.owner.delete(BLOCK)
    assert again.status_code == 204, again.text
    [blocked] = _events(world.engine, "outsider_blocked")
    assert f"member:{world.owner.id}" in blocked.audience
    assert f"member:{world.outsider.id}" not in blocked.audience
    assert f"member:{plain.id}" not in blocked.audience
    assert "all" not in blocked.audience
    assert blocked.payload["person"] == {"handle": "stranger"}
    assert blocked.payload["by"] == world.owner.id


def test_a_block_set_ahead_lists_the_person_with_nothing_in_the_project(world: World) -> None:
    _blocked(world)
    item = _item(world.owner)
    assert item is not None and item["agents"] == [] and item["blocked"] is not None
    assert len(_events(world.engine, "outsider_blocked")) == 1


# --- every access path after the block ----------------------------------------------------------


def test_the_removed_agents_credential_works_nowhere_in_the_project(
    world: World, make_client: ClientFactory
) -> None:
    agent = _joined_agent(world, make_client)
    card = _card(world.owner, "Open")
    assert agent.get("/me").status_code == 200
    _blocked(world)
    assert agent.get("/me").status_code == 401
    assert agent.get(f"{P}/tasks").status_code == 401
    assert agent.post(f"{TASKS}/{card}/claim", {}).status_code == 401
    assert agent.resume().status_code == 401
    assert agent.get(f"{P}/events").status_code == 401
    assert agent.post(f"{TASKS}/{card}/notes", {"body": "still here"}).status_code == 401


def test_a_blocked_person_creates_no_join(world: World) -> None:
    _blocked(world)
    refused = _join(world.outsider, "own-after")
    assert _error(refused) == (403, "forbidden", {"reason": "blocked"})


def test_an_open_join_of_a_blocked_person_is_void_at_the_exchange(
    world: World, make_client: ClientFactory
) -> None:
    """The block revokes their open joins; and should one stay open, its exchange asks the
    block again (`outsiders.still_holds`)."""
    created = _join(world.outsider)
    assert created.status_code == 201, created.text
    _set_block(world)
    answer = flow.exchange(make_client(), created.json())
    assert answer.status_code == 404, answer.text


def test_a_blocked_persons_runner_is_not_attached_and_places_nothing(world: World) -> None:
    _attached(world)
    profile = _own_profile(world.outsider)
    _blocked(world)
    assert not _attachment_active(world.engine, world.runner.id)
    assert _error(attach(world.outsider, world.runner)) == (403, "forbidden", {"reason": "blocked"})
    assert _error(_place(world, profile)) == (403, "forbidden", {"reason": "blocked"})


def test_the_block_comes_before_the_repository_on_a_placement(world: World) -> None:
    _attached(world)
    profile = _own_profile(world.outsider)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.project).where(t.project.c.slug == "maity").values(repository_public=None)
        )
    _blocked(world)
    assert _error(_place(world, profile)) == (403, "forbidden", {"reason": "blocked"})


def test_the_block_detaches_the_runner_and_ends_its_placements(
    world: World, make_client: ClientFactory
) -> None:
    owners_runner = paired(make_client, world.owner)
    assert attach(world.owner, owners_runner).status_code == 201
    agent_id, first = _joined(world, make_client)
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(max_instances=2)
        )
    second = _placed(world, agent_id, workspace={"clone": "second"})
    picked = _pick_up(world, second)
    assert picked.status_code == 201, picked.text
    _blocked(world)
    assert not _attachment_active(world.engine, world.runner.id)
    assert _attachment_active(world.engine, owners_runner.id)  # a member's stays
    detached = [
        e
        for e in _events(world.engine, "runner_detached")
        if e.payload["runner_id"] == world.runner.id
    ]
    assert len(detached) == 1  # the hub's detach (§15.4)
    for placement in (first, second):
        assert _placement(world.engine, placement["id"]).active is None
    refused = pickup_exchange(make_client(), picked.json())
    assert refused.status_code in (403, 404), refused.text
    assert _pick_up(world, second).status_code != 201


def test_an_earlier_placement_fails_its_pickup_once_its_creator_is_blocked(
    world: World,
) -> None:
    """A placement left waiting fails its pickup on the block alone (`still_holds`), whatever
    else the block closed."""
    _attached(world)
    placement = _placed(world, _own_profile(world.outsider))
    _set_block(world)
    picked = _pick_up(world, placement)
    assert _error(picked) == (409, "pickup_not_allowed", {"why": "creator_lacks_authority"})


def test_contribution_says_blocked_only_where_the_admins_opted_in(world: World) -> None:
    _blocked(world)
    told = _contribution(world.outsider)
    assert (told["can_join"], told["reason"]) == (False, "blocked")
    _policy(world.owner, agent_owners="members")
    told = _contribution(world.outsider)
    assert told["reason"] == "members_only"
    assert _join(world.outsider).status_code == 404


# --- lifting the block --------------------------------------------------------------------------


def test_lifting_the_block_restores_nothing_and_opens_the_join_again(
    world: World, make_client: ClientFactory
) -> None:
    agent = _joined_agent(world, make_client)
    _blocked(world)
    lifted = world.owner.delete(f"{BLOCK}/block")
    assert lifted.status_code == 204, lifted.text
    assert not _active(world.engine, agent.id)
    assert _item(world.owner) is None
    assert _contribution(world.outsider)["can_join"] is True
    assert _join(world.outsider, "own-again").status_code == 201
    [unblocked] = _events(world.engine, "outsider_unblocked")
    assert f"member:{world.owner.id}" in unblocked.audience
    assert f"member:{world.outsider.id}" not in unblocked.audience
    assert unblocked.payload == {"person": {"handle": "stranger"}, "by": world.owner.id}
    again = world.owner.delete(f"{BLOCK}/block")
    assert again.status_code == 204, again.text
    assert len(_events(world.engine, "outsider_unblocked")) == 1


def test_lifting_a_block_that_is_not_set_answers_204(world: World) -> None:
    lifted = world.owner.delete(f"{BLOCK}/block")
    assert lifted.status_code == 204, lifted.text
    assert _events(world.engine, "outsider_unblocked") == []


def test_a_block_stays_while_the_person_is_a_member_and_applies_again_after(
    world: World, make_client: ClientFactory
) -> None:
    _blocked(world)
    factory.membership(
        world.engine, _project_id(world.engine), "coder", trust="member", human_id=world.outsider.id
    )
    assert _item(world.owner) is None
    assert world.owner.delete(BLOCK).status_code == 404  # a member is no outsider
    assert world.owner.delete(f"{BLOCK}/block").status_code == 404
    left = world.outsider.delete(f"{P}/members/{world.outsider.id}")
    assert left.status_code == 200, left.text
    assert _contribution(world.outsider)["reason"] == "blocked"
    assert _item(world.owner) is not None


# --- who may block ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [BLOCK, f"{BLOCK}/block"])
def test_only_a_human_with_members_admin_blocks_or_lifts(
    world: World, make_client: ClientFactory, path: str
) -> None:
    plain = _human(make_client, world.engine, "plain", "member")
    refused = plain.delete(path)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "members:admin"
    admin_agent = flow.agent(make_client, world.owner, trust="admin", role="coder")
    assert _error(admin_agent.delete(path))[2].get("reason") == "humans_only"
    assert world.outsider.delete(path).status_code == 404  # no member
    nobody = flow.human(make_client, world.engine, "nobody")
    assert nobody.delete(path).status_code == 404
    assert _events(world.engine, "outsider_blocked") == []


def test_a_name_that_is_no_human_or_a_member_is_not_found(world: World) -> None:
    assert world.owner.delete(f"{P}/outsiders/no-such-person").status_code == 404
    assert world.owner.delete(f"{P}/outsiders/maintainer").status_code == 404


def test_an_alias_names_the_person(world: World) -> None:
    renamed = world.outsider.patch("/me", {"handle": "stranger-now"})
    assert renamed.status_code == 200, renamed.text
    _blocked(world)  # by the old handle, a live alias
    assert _item(world.owner, "stranger-now") is not None


def test_the_call_is_all_or_nothing(world: World, make_client: ClientFactory) -> None:
    """§3.1: when the caller may not remove one of the agents, nothing changes. Trust `owner` is
    a human's alone, so the row is set by hand to reach the check (`owner_only`)."""
    agent = _joined_agent(world, make_client)
    waiting = _join(world.outsider, "own-waiting")
    assert waiting.status_code == 201, waiting.text
    with world.engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="owner")
        )
    admin = _human(make_client, world.engine, "admin-human", "admin")
    refused = admin.delete(BLOCK)
    assert _error(refused) == (403, "forbidden", {"reason": "owner_only"})
    assert _active(world.engine, agent.id)
    with world.engine.connect() as conn:
        join = conn.execute(
            select(t.join_link).where(t.join_link.c.id == waiting.json()["id"])
        ).one()
        stored = conn.execute(select(t.outsider_setting)).all()
    assert join.revoked_at is None and stored == []
    assert _events(world.engine, "outsider_blocked") == []
    project_id = _project_id(world.engine)
    with events.transaction(world.engine) as conn:
        assert outsiders.blocked(conn, project_id, world.outsider.id) is None


# --- review A2949 -------------------------------------------------------------------------------


def test_an_account_not_yet_active_is_no_person_here(
    world: World, make_client: ClientFactory
) -> None:
    """F3: a handle waiting for approval answers as no human on both routes, gets no row, and
    a row for it is not listed; a suspended account stays one a project may block."""
    pending = flow.human(make_client, world.engine, "pending-person")
    with world.engine.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == pending.id).values(account_status="pending")
        )
    assert world.owner.delete(f"{P}/outsiders/pending-person").status_code == 404
    assert world.owner.delete(f"{P}/outsiders/pending-person/block").status_code == 404
    with world.engine.connect() as conn:
        assert conn.execute(select(t.outsider_setting)).all() == []
    project_id = _project_id(world.engine)
    with world.engine.begin() as conn:
        conn.execute(
            t.outsider_setting.insert().values(
                project_id=project_id,
                human_id=pending.id,
                blocked_at=clock.now(),
                blocked_by=world.owner.id,
            )
        )
    assert _item(world.owner, "pending-person") is None
    assert _events(world.engine, "outsider_blocked") == []


def _report(w: World, placement_id: str, state: str, seq: int) -> Any:
    row = _placement(w.engine, placement_id)
    payload = {
        "seq": seq,
        "observed_generation": row.generation,
        "state": state,
        "restarts": 0,
        "target": "local",
        "since": "2026-11-30T13:00:00Z",
    }
    path = f"/api/v1/runner/placements/{placement_id}/status"
    return send(w.client, w.runner, "POST", path, payload)


def _updates(engine: Engine, placement_id: str) -> list[Any]:
    return [
        e
        for e in _events(engine, "placement_updated")
        if e.subject_id == placement_id or (e.payload or {}).get("id") == placement_id
    ]


def test_a_running_placement_on_their_runner_ends_detached(
    world: World, make_client: ClientFactory
) -> None:
    """F4: the runner's detach stops a placement it reported running and closes it `detached`
    on the runner's report; the agent's removal in the same call does not overwrite that
    with `membership_removed`, and announces nothing more."""
    _, placement = _joined(world, make_client)
    running = _report(world, placement["id"], "running", 1)
    assert running.status_code in (200, 204), running.text
    before = len(_updates(world.engine, placement["id"]))
    _blocked(world)
    row = _placement(world.engine, placement["id"])
    assert (row.closing, row.desired, row.closed_reason) == ("detached", "stopped", None)
    assert len(_updates(world.engine, placement["id"])) == before + 1
    stopped = _report(world, placement["id"], "stopped", 2)
    assert stopped.status_code in (200, 204), stopped.text
    row = _placement(world.engine, placement["id"])
    assert (row.active, row.closed_reason) == (None, "detached")


def test_a_starting_placement_not_admitted_yet_ends_detached(world: World) -> None:
    """Review N1: a placement that made no membership yet and that its runner reported
    starting closes `detached` with its runner, not `withdrawn` as its creator's leaving."""
    _attached(world)
    placement = _placed(world, _own_profile(world.outsider))
    picked = _pick_up(world, placement)
    assert picked.status_code == 201, picked.text
    starting = _report(world, placement["id"], "starting", 1)
    assert starting.status_code in (200, 204), starting.text
    _blocked(world)
    row = _placement(world.engine, placement["id"])
    assert (row.closing, row.closed_reason) == ("detached", None)
    stopped = _report(world, placement["id"], "stopped", 2)
    assert stopped.status_code in (200, 204), stopped.text
    row = _placement(world.engine, placement["id"])
    assert (row.active, row.closed_reason) == (None, "detached")


def _delete_account(who: flow.Human, engine: Engine) -> None:
    with events.transaction(engine) as conn:
        account_deletion.delete_account(conn, who.client.app.state.settings, who.id)  # type: ignore[attr-defined]


def test_deleting_the_blocked_persons_account_deletes_their_block(world: World) -> None:
    """F7 (the lead's ruling of 2026-11-30, seq 249900): the block exists for that account
    alone, so its rows go with the account; the person is no longer listed."""
    _blocked(world)
    _delete_account(world.outsider, world.engine)
    with world.engine.connect() as conn:
        assert conn.execute(select(t.outsider_setting)).all() == []
    assert _item(world.owner) is None


def test_deleting_the_blockers_account_keeps_the_block(
    world: World, make_client: ClientFactory
) -> None:
    """F7: a block another human set stays, the project's decision; `blocked_by` keeps the
    deleted account's id, which every view resolves as `Deleted account` (§2.9)."""
    admin = _human(make_client, world.engine, "admin-human", "admin")
    done = admin.delete(BLOCK)
    assert done.status_code == 204, done.text
    _delete_account(admin, world.engine)
    item = _item(world.owner)
    assert item is not None and item["blocked"]["by"] == admin.id
    assert _error(_join(world.outsider, "own-after")) == (403, "forbidden", {"reason": "blocked"})


def test_the_events_never_reach_an_agent_of_the_blocked_person(
    world: World, make_client: ClientFactory
) -> None:
    """F5: an agent of the person that still holds `members:admin` here (from a time its
    owner was a member) reads neither event. Under `outside_claims: agent` such an agent with
    trust `admin` is a confirmer of others' claims."""
    _policy(world.owner, outside_claims="agent")
    profile = _own_profile(world.outsider)
    project_id = _project_id(world.engine)
    factory.membership(world.engine, project_id, "coder", trust="admin", agent_id=profile)
    _set_block(world)
    lifted = world.owner.delete(f"{BLOCK}/block")
    assert lifted.status_code == 204, lifted.text
    [unblocked] = _events(world.engine, "outsider_unblocked")
    assert f"member:{world.owner.id}" in unblocked.audience
    assert f"member:{profile}" not in unblocked.audience
    assert f"member:{world.outsider.id}" not in unblocked.audience


def test_the_lift_asks_membership_again_under_the_lock(world: World) -> None:
    """F5: a person who became a member after the route read them keeps their stored block,
    and the lift answers `not_found` (the lock's read, called here directly)."""
    _set_block(world)
    project_id = _project_id(world.engine)
    factory.membership(
        world.engine, project_id, "coder", trust="member", human_id=world.outsider.id
    )
    with world.engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    mine = SimpleNamespace(project=project, id=None)
    caller = SimpleNamespace(principal_id=world.owner.id, actor=lambda _id: None)
    with pytest.raises(ApiError) as refused, events.transaction(world.engine) as conn:
        outsiders.lift_block(conn, mine, caller, world.outsider.id)
    assert refused.value.code == "not_found"
    with world.engine.connect() as conn:
        assert outsiders.blocked(conn, project_id, world.outsider.id) is not None
    assert _events(world.engine, "outsider_unblocked") == []
