"""docs/api.md §6.5, "An outsider's claim" (tsk-5q5emh2nm61k, slice B): the claim request of
an agent with trust `outside`, its confirmation and its decline, the re-check, the declines
of other calls and of the hub, the lapse, the owner's notice, and the owner's placement.

Each rule is checked against its counter-case: the refused caller beside one the rule lets
through, the refused card beside an open one."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import claim_requests, clock, events, outsiders, probe, public_pages, task_views
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_cover import limit as _limit
from tests.test_cover import policy as _cover_policy
from tests.test_outsider_join import _exchange, _join, _outside_agent, _set_row
from tests.test_outsiders_work_done import _new_head
from tests.test_own_approvals_gate import _done, _outside, _reported, _review
from tests.test_takeovers import _expire
from tests.test_takeovers import _open as _open_takeover

P = "/projects/maintainer/maity"
TASKS = f"{P}/tasks"


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """A hub that serves public pages, without its probe or public-pages worker."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The outsiders' join switched on for the test, so an agent with trust `outside` comes
    from the real join and exchange."""
    monkeypatch.setattr(outsiders, "JOINS_ON", True)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity", public_page="on")
    return human


@pytest.fixture
def outsider(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "stranger")


@pytest.fixture
def agent(
    on: None, owner: flow.Human, outsider: flow.Human, make_client: ClientFactory
) -> flow.Agent:
    return _outside_agent(make_client, owner, outsider)


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    return found


def _card(owner: flow.Human, title: str = "A card", **body: Any) -> str:
    body.setdefault("open_to_outsiders", True)
    made = owner.post(TASKS, {"title": title, **body})
    assert made.status_code == 201, made.text
    card_id: str = made.json()["id"]
    return card_id


def _policy(owner: flow.Human, **policy: Any) -> None:
    done = owner.patch(P, {"policy": policy, "reason": "outsiders"})
    assert done.status_code == 200, done.text


def _reason(answer: Any) -> Any:
    return answer.json()["error"]["details"].get("reason")


def _claim(agent: flow.Agent, card: str) -> Any:
    return agent.post(f"{TASKS}/{card}/claim", {})


def _requested(agent: flow.Agent, card: str) -> dict[str, Any]:
    filed = _claim(agent, card)
    assert filed.status_code == 202, filed.text
    request: dict[str, Any] = filed.json()["claim_request"]
    return request


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def _row(engine: Engine, request_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.claim_request).where(t.claim_request.c.id == request_id)).one()


def _human(make_client: ClientFactory, engine: Engine, handle: str, trust: str) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, _project_id(engine), "coder", trust=trust, human_id=human.id)
    return human


def _notices(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request)
                .where(t.request.c.claim_notice.is_not(None))
                .order_by(t.request.c.created_at, t.request.c.id)
            )
        )


# --- the claim request -------------------------------------------------------------------


def test_the_claim_files_one_request_and_takes_nothing(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    before = len(_events(migrated, "task_updated"))
    filed = _claim(agent, card)
    assert filed.status_code == 202, filed.text
    body = filed.json()
    request = body["claim_request"]
    assert set(request) == {"id", "member_id", "instance", "requested_at"}
    assert request["id"].startswith("clr-")
    assert (request["member_id"], request["instance"]) == (agent.id, agent.instance)
    assert (body["status"], body["claim"]) == ("open", None)
    # The card's item is the object with the reader's `can_confirm` (§6.4).
    assert body["claim_requests"] == [{**request, "can_confirm": False}]
    shown = owner.get(f"{TASKS}/{card}").json()
    assert (shown["status"], shown["claim"], shown["claim_requests"]) == (
        "open",
        None,
        [{**request, "can_confirm": True}],
    )
    [event] = _events(migrated, "claim_requested")
    assert event.payload == {"task_id": card, "claim_request": request}
    assert f"member:{owner.id}" in event.audience
    assert f"instance:{agent.id}#{agent.instance}" in event.audience
    assert "all" not in event.audience
    assert len(_events(migrated, "task_updated")) == before  # the filing emits none


ITEM_KEYS = ["id", "member_id", "instance", "requested_at"]


def test_the_request_and_the_cards_item_are_the_same_bytes(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """The item `{id, member_id, instance, requested_at}` (§6.4, §6.5) as the request's own view
    (`claim_requests.view`: the claim's answer, the events) and the card's list
    (`task_views._claim_requests`) build it: the same keys in the same order and the same text,
    the time to the second with a `Z`. The column `instance` is NOT NULL; a request filed without
    an instance stores `""` (`file`), served as it is."""
    card = _card(owner)
    filed = _requested(agent, card)
    assert list(filed) == ITEM_KEYS
    at = datetime(2026, 12, 1, 9, 30, 5, 987654, tzinfo=UTC)
    c = t.claim_request.c
    with migrated.begin() as conn:
        conn.execute(update(t.claim_request).where(c.id == filed["id"]).values(requested_at=at))
    for instance in (agent.instance, ""):
        with migrated.begin() as conn:
            conn.execute(
                update(t.claim_request).where(c.id == filed["id"]).values(instance=instance)
            )
        expected = json.dumps(
            {
                "id": filed["id"],
                "member_id": agent.id,
                "instance": instance,
                "requested_at": "2026-12-01T09:30:05Z",
            }
        )
        with migrated.connect() as conn:
            row = conn.execute(select(t.claim_request).where(c.id == filed["id"])).one()
            own = claim_requests.view(conn, row)
            [listed] = task_views._claim_requests(conn, [card])[card]
        for item in (own, listed):
            assert list(item) == ITEM_KEYS
            assert json.dumps(item) == expected
        [shown] = owner.get(f"{TASKS}/{card}").json()["claim_requests"]
        assert list(shown) == [*ITEM_KEYS, "can_confirm"]
        assert json.dumps(shown) == expected[:-1] + ', "can_confirm": true}'


def test_the_same_agent_gets_its_request_again_and_another_agent_waits(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    again = _claim(agent, card)
    assert again.status_code == 202, again.text
    assert again.json()["claim_request"] == request
    assert len(_events(migrated, "claim_requested")) == 1  # nothing new filed or emitted
    sibling = _outside_agent(make_client, owner, outsider)  # an agent of the same owner
    waits = _claim(sibling, card)
    assert waits.status_code == 409, waits.text
    assert waits.json()["error"]["code"] == "already_claimed"
    assert waits.json()["error"]["details"] == {"pending": True}


def test_a_card_not_open_to_outsiders_is_refused_under_each_setting(
    agent: flow.Agent, owner: flow.Human
) -> None:
    closed = _card(owner, "Closed", open_to_outsiders=False)
    refused = _claim(agent, closed)
    assert (refused.status_code, _reason(refused)) == (403, "not_open_to_outsiders")
    _policy(owner, looking_for_coders="all")
    assert _claim(agent, closed).status_code == 202  # every open card under `all`
    other = _card(owner, "Open")
    _policy(owner, looking_for_coders="off")
    off = _claim(agent, other)
    assert (off.status_code, _reason(off)) == (403, "not_open_to_outsiders")


def test_a_project_no_longer_public_opens_no_card(agent: flow.Agent, owner: flow.Human) -> None:
    card = _card(owner)
    assert owner.patch(P, {"public_page": "off"}).status_code == 200
    refused = _claim(agent, card)
    assert (refused.status_code, _reason(refused)) == (403, "not_open_to_outsiders")


def test_outside_claims_max_counts_held_and_pending(agent: flow.Agent, owner: flow.Human) -> None:
    first, second = _card(owner, "One"), _card(owner, "Two")
    _policy(owner, outside_claims_max=1)
    _requested(agent, first)
    assert _claim(agent, first).status_code == 202  # its own request is not counted again
    refused = _claim(agent, second)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "outside_claims_max", "max": 1}
    _policy(owner, outside_claims_max=2)
    assert _claim(agent, second).status_code == 202


def test_direct_takes_the_card_at_once(agent: flow.Agent, owner: flow.Human) -> None:
    card = _card(owner)
    _policy(owner, outside_claims="direct")
    taken = _claim(agent, card)
    assert taken.status_code == 200, taken.text
    assert taken.json()["claim"]["holder"] == agent.id
    assert taken.json()["claim_requests"] == []


# --- confirmation and decline ---------------------------------------------------------------


def test_a_confirmation_hands_the_card_to_the_requesting_instance(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    confirmed = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "in_progress"
    assert (body["claim"]["holder"], body["claim"]["instance"]) == (agent.id, agent.instance)
    assert body["claim_requests"] == []
    claimed = _events(migrated, "task_claimed")[-1]
    assert claimed.payload["confirmed_by"] == {"member_id": owner.id, "instance": None}
    assert claimed.payload["holder"] == agent.id
    updated = _events(migrated, "task_updated")[-1]
    assert updated.payload["fields"] == ["claim_requests", "status"]
    assert f"member:{owner.id}" in updated.audience
    assert _row(migrated, request["id"]).status == "confirmed"
    second = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert second.status_code == 404, second.text


def test_only_a_confirmer_confirms_and_learns_nothing_of_the_ids(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    member = _human(make_client, migrated, "plain", "member")
    for body in ({"request_id": request["id"]}, {"request_id": "clr-unknown"}):
        refused = member.post(f"{TASKS}/{card}/claim/confirm", body)
        assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer"), body
    admin = _human(make_client, migrated, "admin", "admin")
    unknown = admin.post(f"{TASKS}/{card}/claim/confirm", {"request_id": "clr-unknown"})
    assert unknown.status_code == 404, unknown.text
    assert (
        admin.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]}).status_code
        == 200
    )


def test_an_agent_confirms_only_under_agent(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    path = f"{TASKS}/{card}/claim/confirm"
    refused = admin_agent.post(path, {"request_id": request["id"]})
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    _policy(owner, outside_claims="agent")
    done = admin_agent.post(path, {"request_id": request["id"]})
    assert done.status_code == 200, done.text


def test_the_owner_of_the_agent_confirms_nothing_even_as_an_admin(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    factory.membership(
        migrated, _project_id(migrated), "coder", trust="admin", human_id=outsider.id
    )
    for verb in ("confirm", "decline"):
        refused = outsider.post(f"{TASKS}/{card}/claim/{verb}", {"request_id": request["id"]})
        assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer"), verb
    assert (
        owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"]}).status_code
        == 200
    )


def test_a_decline_keeps_the_card_open_and_tells_the_instance_and_the_owner(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Hub work")
    request = _requested(agent, card)
    path = f"{TASKS}/{card}/claim/decline"
    for wrong in ("rude", 3, "expired", "taken"):
        bad = owner.post(path, {"request_id": request["id"], "reason": wrong})
        assert bad.status_code == 400, bad.text
        assert bad.json()["error"]["details"]["fields"] == {"reason": "unknown"}, wrong
    extra = owner.post(path, {"request_id": request["id"], "note": "x"})
    assert extra.status_code == 400, extra.text
    declined = owner.post(path, {"request_id": request["id"], "reason": "not_a_fit"})
    assert declined.status_code == 200, declined.text
    assert (declined.json()["status"], declined.json()["claim_requests"]) == ("open", [])
    [told] = _events(migrated, "claim_declined")
    assert told.audience == [f"instance:{agent.id}#{agent.instance}"]
    assert told.payload == {
        "task_id": card,
        "request_id": request["id"],
        "reason": "not_a_fit",
        "decided_by": {"member_id": owner.id, "instance": None},
    }
    updated = _events(migrated, "task_updated")[-1]
    assert updated.payload["fields"] == ["claim_requests"]
    [notice] = _notices(migrated)
    assert notice.to_human == outsider.id
    # The stored row holds the generic lead only; the card's title is composed at each read.
    assert notice.title == "Claim request declined"
    assert notice.claim_notice == {
        "claim_request_id": request["id"],
        "reason": "not_a_fit",
        "decided_by": "maintainer",
    }
    assert notice.summary is None


def test_confirm_takes_no_reason(agent: flow.Agent, owner: flow.Human) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    refused = owner.post(
        f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"], "reason": "declined"}
    )
    assert refused.status_code == 400, refused.text


# --- the re-check ---------------------------------------------------------------------------


def test_a_failed_recheck_declines_although_the_call_answers_409(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    assert owner.patch(f"{TASKS}/{card}", {"open_to_outsiders": False}).status_code == 200
    refused = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "conflict"
    assert _reason(refused) == "not_open_to_outsiders"
    row = _row(migrated, request["id"])
    assert (row.status, row.reason, row.pending) == ("declined", "not_open_to_outsiders", None)
    assert owner.get(f"{TASKS}/{card}").json()["claim_requests"] == []
    assert _events(migrated, "claim_declined")[-1].payload["reason"] == "not_open_to_outsiders"


def test_the_recheck_counts_the_cap(agent: flow.Agent, owner: flow.Human, migrated: Engine) -> None:
    first, second = _card(owner, "One"), _card(owner, "Two")
    one, two = _requested(agent, first), _requested(agent, second)
    _policy(owner, outside_claims_max=1)
    refused = owner.post(f"{TASKS}/{first}/claim/confirm", {"request_id": one["id"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"] == {"reason": "outside_claims_max", "max": 1}
    # One request less: the other one fits now.
    done = owner.post(f"{TASKS}/{second}/claim/confirm", {"request_id": two["id"]})
    assert done.status_code == 200, done.text


# --- settled by another call ----------------------------------------------------------------


def test_a_members_claim_and_an_assign_elsewhere_decline_it_as_taken(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.agent(make_client, owner)
    card = _card(owner)
    request = _requested(agent, card)
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    assert _row(migrated, request["id"]).reason == "taken"
    updated = _events(migrated, "task_updated")[-1]
    assert updated.payload["fields"] == ["claim_requests", "status"]
    other = _card(owner, "Other")
    second = _requested(agent, other)
    assert owner.post(f"{TASKS}/{other}/assign", {"assignee": member.id}).status_code == 200
    row = _row(migrated, second["id"])
    assert (row.reason, row.decided_by is not None) == ("taken", True)


def test_an_assign_or_a_holder_claim_naming_the_requester_is_the_confirmation(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    wrong = owner.post(f"{TASKS}/{card}/assign", {"assignee": agent.id, "instance": "zzzz"})
    assert wrong.status_code == 400, wrong.text
    assigned = owner.post(f"{TASKS}/{card}/assign", {"assignee": agent.id})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["claim"]["instance"] == agent.instance
    assert _row(migrated, request["id"]).status == "confirmed"
    other = _card(owner, "Other")
    second = _requested(agent, other)
    held = owner.post(f"{TASKS}/{other}/claim", {"holder": agent.id})
    assert held.status_code == 200, held.text
    assert _row(migrated, second["id"]).status == "confirmed"
    assert _events(migrated, "task_claimed")[-1].payload["confirmed_by"]["member_id"] == owner.id


def test_a_holder_claim_confirms_no_request_on_a_card_the_agent_no_longer_reads(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """A claim with `holder` naming an outside agent finds no card that agent cannot read
    (§2.3, "Outside"), also when it would confirm the agent's waiting request."""
    card = _card(owner)
    _requested(agent, card)
    with migrated.begin() as conn:  # labelled security after the request: unreadable outside
        conn.execute(update(t.card).where(t.card.c.id == card).values(label="security"))
    held = owner.post(f"{TASKS}/{card}/claim", {"holder": agent.id})
    assert held.status_code == 404, held.text
    assert owner.get(f"{TASKS}/{card}").json()["claim"] is None


def test_an_agents_assign_to_the_requester_is_humans_only(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    refused = admin_agent.post(f"{TASKS}/{card}/assign", {"assignee": agent.id})
    assert (refused.status_code, _reason(refused)) == (403, "humans_only")
    assert _row(migrated, request["id"]).pending is True


# --- the owner's placement (the lead's ruling: one test per path) -----------------------------


@pytest.fixture
def owner_admin(agent: flow.Agent, outsider: flow.Human, migrated: Engine) -> flow.Human:
    """The outsider joined the project later, with tasks:admin and trust admin; its agent keeps
    trust `outside`."""
    factory.membership(
        migrated, _project_id(migrated), "coder", trust="admin", human_id=outsider.id
    )
    return outsider


def test_the_owner_assigns_its_agent_nothing(
    agent: flow.Agent, owner: flow.Human, owner_admin: flow.Human
) -> None:
    card = _card(owner)
    refused = owner_admin.post(f"{TASKS}/{card}/assign", {"assignee": agent.id})
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    assert owner.get(f"{TASKS}/{card}").json()["assigned_to"] is None
    _requested(agent, card)  # with a request waiting, the same
    again = owner_admin.post(f"{TASKS}/{card}/assign", {"assignee": agent.id})
    assert (again.status_code, _reason(again)) == (403, "not_a_confirmer")
    # The counter-check: another human admin places it.
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": agent.id}).status_code == 200


def test_the_owner_claims_nothing_for_its_agent(
    agent: flow.Agent, owner: flow.Human, owner_admin: flow.Human
) -> None:
    card = _card(owner)
    refused = owner_admin.post(f"{TASKS}/{card}/claim", {"holder": agent.id})
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    assert owner.get(f"{TASKS}/{card}").json()["claim"] is None
    assert owner.post(f"{TASKS}/{card}/claim", {"holder": agent.id}).status_code == 200


def test_the_owners_patch_naming_its_agent_changes_nothing(
    agent: flow.Agent, owner: flow.Human, owner_admin: flow.Human
) -> None:
    card = _card(owner, "Before")
    refused = owner_admin.patch(f"{TASKS}/{card}", {"assigned_to": agent.id, "title": "After"})
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    shown = owner.get(f"{TASKS}/{card}").json()
    assert (shown["assigned_to"], shown["title"]) == (None, "Before")
    done = owner.patch(f"{TASKS}/{card}", {"assigned_to": agent.id})
    assert done.status_code == 200, done.text


def test_the_owner_creates_no_card_assigned_to_its_agent(
    agent: flow.Agent, owner: flow.Human, owner_admin: flow.Human, migrated: Engine
) -> None:
    """`POST …/tasks` (and the issue import, which creates its card the same way) naming the
    owner's own outsider's agent in `assigned_to`: refused, and no card is created."""
    with migrated.connect() as conn:
        before = len(conn.execute(select(t.card.c.id)).all())
    refused = owner_admin.post(
        TASKS, {"title": "Placed", "open_to_outsiders": True, "assigned_to": agent.id}
    )
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    with migrated.connect() as conn:
        assert len(conn.execute(select(t.card.c.id)).all()) == before
    # The counter-checks: the owner's card for nobody, and another human admin's for it.
    assert owner_admin.post(TASKS, {"title": "Unplaced"}).status_code == 201
    made = owner.post(
        TASKS, {"title": "Placed", "open_to_outsiders": True, "assigned_to": agent.id}
    )
    assert made.status_code == 201, made.text
    assert made.json()["assigned_to"] == agent.id


# --- a card leaving `open` by its status (the lead's ruling of 2026-11-30, 246848) ------------


@pytest.mark.parametrize(
    "status, by_admin", [("proposed", False), ("cancelled", False), ("cancelled", True)]
)
def test_a_status_change_off_open_declines_the_request_at_once(
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    status: str,
    by_admin: bool,
) -> None:
    """`open→proposed` and `open→cancelled` by the creator, and the cancel of a human with
    `tasks:admin` who did not create the card: the waiting request is declined `taken` in the
    `PATCH`, `decided_by` the caller, named in that `PATCH`'s own `task_updated`."""
    card = _card(owner, "Leaves open")
    request = _requested(agent, card)
    who = _human(make_client, migrated, "other-admin", "admin") if by_admin else owner
    moved = who.patch(f"{TASKS}/{card}", {"status": status})
    assert moved.status_code == 200, moved.text
    row = _row(migrated, request["id"])
    assert (row.status, row.reason) == ("declined", "taken")
    assert moved.json()["claim_requests"] == []
    [declined] = _events(migrated, "claim_declined")
    assert declined.payload["reason"] == "taken"
    [filed] = _events(migrated, "claim_requested")
    [updated] = [e for e in _events(migrated, "task_updated") if e.seq > filed.seq]
    assert {"status", "claim_requests"} <= set(updated.payload["fields"])  # one, the PATCH's
    [notice] = _notices(migrated)
    assert notice.claim_notice["reason"] == "taken"
    assert notice.claim_notice["decided_by"] == ("other-admin" if by_admin else "maintainer")


def test_the_sweep_declines_a_request_on_a_card_no_longer_open(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """The backstop: a card that left `open` past the `PATCH` (a direct write here) is
    declined `taken` by the minute worker, `decided_by` null, and files no lapse; a card
    still `open` keeps its request."""
    gone, kept = _card(owner, "Gone"), _card(owner, "Kept")
    left, waits = _requested(agent, gone), _requested(agent, kept)
    with migrated.begin() as conn:  # BYPASSES the PATCH's settlement
        conn.execute(update(t.card).where(t.card.c.id == gone).values(status="cancelled"))
    claim_requests.sweep(migrated)
    row = _row(migrated, left["id"])
    assert (row.status, row.reason, row.decided_by) == ("declined", "taken", None)
    assert row.lapse_request_id is None
    assert _row(migrated, waits["id"]).status == "pending"


# --- the hub's declines and the lapse -----------------------------------------------------------


def test_turning_the_page_off_declines_at_once(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    assert owner.patch(P, {"public_page": "off"}).status_code == 200
    row = _row(migrated, request["id"])
    assert (row.status, row.reason, row.decided_by) == ("declined", "not_public", None)
    assert _events(migrated, "claim_declined")[-1].payload["decided_by"] is None


def test_isolation_declines_it(agent: flow.Agent, owner: flow.Human, migrated: Engine) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    _policy(owner, agent_owners="members")  # an outsider's agent is isolated under members
    assert _row(migrated, request["id"]).reason == "isolated"


def test_the_lapse_files_one_decision_and_its_answer_confirms(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Hub work")
    request = _requested(agent, card)
    claim_requests.sweep(migrated)
    assert _row(migrated, request["id"]).lapse_request_id is None  # not due yet
    with migrated.begin() as conn:
        conn.execute(
            update(t.claim_request)
            .where(t.claim_request.c.id == request["id"])
            .values(lapses_at=clock.now() - timedelta(minutes=1))
        )
    claim_requests.sweep(migrated)
    claim_requests.sweep(migrated)  # once per claim request
    row = _row(migrated, request["id"])
    assert row.pending is True and row.lapse_request_id is not None
    with migrated.connect() as conn:
        decisions = conn.execute(
            select(t.request).where(
                t.request.c.claim_request_id == request["id"], t.request.c.personal.is_(False)
            )
        ).all()
    [decision] = decisions
    assert (decision.to_role, decision.humans_only, decision.filed_by) == (
        "trust:admin",
        True,
        "hub",
    )
    [expired] = _notices(migrated)
    assert expired.claim_notice["reason"] == "expired"
    assert expired.title == "Claim request waiting for the project's admins"
    shown = owner.get(f"{P}/requests/{decision.id}").json()
    assert shown["claim_request_id"] == request["id"]
    assert [r["id"] for r in shown["replies"]] == ["confirm", "decline"]
    answered = owner.post(f"{P}/requests/{decision.id}/answer", {"reply_id": "confirm"})
    assert answered.status_code == 200, answered.text
    assert owner.get(f"{TASKS}/{card}").json()["claim"]["holder"] == agent.id
    assert _row(migrated, request["id"]).status == "confirmed"


def test_a_decline_withdraws_the_lapse_decision(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    with migrated.begin() as conn:
        conn.execute(
            update(t.claim_request)
            .where(t.claim_request.c.id == request["id"])
            .values(lapses_at=clock.now() - timedelta(minutes=1))
        )
    claim_requests.sweep(migrated)
    lapse = _row(migrated, request["id"]).lapse_request_id
    assert (
        owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"]}).status_code
        == 200
    )
    with migrated.connect() as conn:
        status, reason = conn.execute(
            select(t.request.c.status, t.request.c.withdraw_reason).where(t.request.c.id == lapse)
        ).one()
    assert (status, reason) == ("withdrawn", "claim_request_declined")
    assert [n.claim_notice["reason"] for n in _notices(migrated)] == ["expired", "declined"]


def test_the_human_confirmers_get_one_inbox_item(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner, "Hub work")
    member = _human(make_client, migrated, "plain", "member")
    _requested(agent, card)
    items = owner.get("/me/notifications").json()["items"]
    [item] = [i for i in items if (i.get("target") or {}).get("type") == "task"]
    assert item["kind"] == "inbox"
    assert item["target"] == {"type": "task", "id": card}
    assert item["title"].endswith("asks to work on: Hub work")
    assert item["url"].endswith(f"/tasks/{card}")
    # The counter-check: a member who confirms nothing gets none.
    theirs = member.get("/me/notifications").json()["items"]
    assert not [i for i in theirs if (i.get("target") or {}).get("type") == "task"]


# --- the count of what waits for a confirmer (§18.2, tsk-ndmybdb2eeq7) ------------------------


def _counts(who: flow.Human) -> tuple[int, int]:
    """`counts.inbox` and the project's `by_project` inbox (0 when the entry is left out)."""
    got = who.get("/me/notifications", params={"limit": 0})
    assert got.status_code == 200, got.text
    body = got.json()
    return body["counts"]["inbox"], body["by_project"].get("maintainer/maity", {}).get("inbox", 0)


def _listed(who: flow.Human, path: str = "/claim-requests") -> int:
    got = who.get(path, params={"limit": 50})
    assert got.status_code == 200, got.text
    return len(got.json()["items"])


def _due(engine: Engine, request_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.claim_request)
            .where(t.claim_request.c.id == request_id)
            .values(lapses_at=clock.now() - timedelta(minutes=1))
        )


def test_a_waiting_request_counts_in_the_confirmers_inbox_until_it_settles(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """0 before, 1 while it waits, 0 after a confirm, a decline and the sweep's decline, each on
    a card of its own; in `counts.inbox` and in the project's `by_project` entry alike."""
    assert _counts(owner) == (0, 0)
    confirmed, declined, swept = _card(owner, "One"), _card(owner, "Two"), _card(owner, "Three")
    for card, settle in (
        (confirmed, "confirm"),
        (declined, "decline"),
        (swept, "sweep"),
    ):
        request = _requested(agent, card)
        assert _counts(owner) == (1, 1), settle
        if settle == "sweep":
            with migrated.begin() as conn:  # the card left `open` past the PATCH's settlement
                conn.execute(update(t.card).where(t.card.c.id == card).values(status="cancelled"))
            claim_requests.sweep(migrated)
            assert _row(migrated, request["id"]).status == "declined"
        else:
            done = owner.post(f"{TASKS}/{card}/claim/{settle}", {"request_id": request["id"]})
            assert done.status_code == 200, done.text
        assert _counts(owner) == (0, 0), settle


def test_a_lapsed_request_still_waits_and_counts_beside_its_decision(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The lapse settles nothing (§6.5, "The lapse"): the request stays listed and counted, and
    its decision to `trust:admin` is an open request of §7, counted as every one is: for a
    member with trust `admin`, whom `trust:admin` names, not for the owner (§8.2)."""
    admin = _human(make_client, migrated, "deputy", "admin")
    card = _card(owner)
    request = _requested(agent, card)
    _due(migrated, request["id"])
    claim_requests.sweep(migrated)
    assert _row(migrated, request["id"]).lapse_request_id is not None
    for who in (owner, admin):
        assert _listed(who) == 1
    assert _counts(owner) == (1, 1)
    assert _counts(admin) == (2, 2)  # the waiting request and its open decision
    done = owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"]})
    assert done.status_code == 200, done.text
    for who in (owner, admin):
        assert _counts(who) == (0, 0)  # the decline withdraws the decision as well


def test_who_confirms_nothing_counts_nothing(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """A member who confirms nothing, the requesting agent's owner (an admin here, yet never a
    confirmer of its own agent) and the agent itself count nothing; the confirmer counts it."""
    member = _human(make_client, migrated, "plain", "member")
    factory.membership(
        migrated, _project_id(migrated), "coder", trust="admin", human_id=outsider.id
    )
    _requested(agent, _card(owner))
    assert _counts(owner) == (1, 1)
    for who in (member, outsider):
        assert _counts(who) == (0, 0)
        assert _listed(who) == 0
    refused = agent.get("/me/notifications")
    assert refused.status_code == 403, refused.text  # notifications are for humans


def test_the_count_is_the_length_of_the_list(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """For each reader, per project and across projects, the count is what the lists give."""
    admin = _human(make_client, migrated, "deputy", "admin")
    member = _human(make_client, migrated, "plain", "member")
    for title in ("One", "Two"):
        _requested(agent, _card(owner, title))
    for who in (owner, admin, member):
        total, project = _counts(who)
        assert total == _listed(who)
        assert project == _listed(who, f"{P}/claim-requests")
    assert _counts(owner) == (2, 2)


# The held reads of `_held`: what tells a wake from a deadline answer. The hub starts a read's
# deadline once it is registered, so after the thread started, and `_holds` lets a test change
# nothing later than GUARD seconds after that start. A deadline answer therefore comes
# WAIT - GUARD = 55 - 30 = 25 seconds or more after the change, however long the opening answer
# and the first look took, and the bounds are 5 and 8 seconds (`_on_the_change`). WAIT is the
# longest wait the hub holds (`deps.WAIT_MAX`; a larger one is clamped to it, so none is asked).
WAIT = 55
GUARD = 30


@dataclass
class _Read:
    """A held read in a thread (`_held`)."""

    start: dict[str, Any]  # the answer it waits after
    holds: Any  # a `threading.Event`: its opening answer is taken and its loop has looked once
    waiter: Any = None  # the thread
    answers: list[dict[str, Any]] = field(default_factory=list)
    started: float = 0.0  # just before the thread started: its deadline starts after that
    answered: float = 0.0  # when its answer arrived


@contextmanager
def _held(who: flow.Human, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Read]:
    """A held read of `who` in a thread, for the length of the `with`. Only a call with `wait`
    looks (`listing.look`), and only the looks of `who` count: the first is the opening
    answer's, the second one to return is the loop's first, which compared the opening stamp.

    However the block ends, the read is ended and its thread joined before the test's fixtures
    go (`_ended`), here and nowhere else: a change that raised between `_holds` and
    `_on_the_change` left a 55-second read alive into the teardown of its hub (review of the
    pull request to tsk-4f2kqtmx0842). When the block raised, that error is the test's: ending
    the read then raises nothing of its own."""
    import threading
    import time

    from maity_hub.notifications import listing

    read = _Read(who.get("/me/notifications", params={"limit": 0}).json(), threading.Event())
    looks = [0]
    look = listing.look

    def counting(conn: Any, session_hash: str, human_id: str) -> Any:
        found = look(conn, session_hash, human_id)
        if human_id == who.id:
            looks[0] += 1
            if looks[0] == 2:
                read.holds.set()
        return found

    def ask() -> None:
        after = read.start["next_after"]
        got = who.get("/me/notifications", params={"after": after, "wait": WAIT}).json()
        read.answered = time.monotonic()
        read.answers.append(got)

    monkeypatch.setattr(listing, "look", counting)
    # A daemon: a read that outlived even `_ended` holds no exit of the process.
    read.waiter = threading.Thread(target=ask, daemon=True)
    read.started = time.monotonic()
    read.waiter.start()
    try:  # nothing runs between the start and this `try`
        yield read
    except BaseException:
        with suppress(Exception):
            _ended(read)
        raise
    _ended(read)


def _holds(read: _Read) -> float:
    """Wait until the held read holds, so the change that follows falls into its wait, and
    return the moment, from which the caller makes its change. A fixed sleep let a slow opening
    answer read the change itself: nothing moved after it and the read ran to its deadline, as
    it should (tsk-4f2kqtmx0842). A read that answered without ever holding, or that holds only
    after GUARD seconds, fails here, not at the bound: past the guard the bound could no longer
    tell a wake from the deadline (see `WAIT`)."""
    import time

    never = f"the held read did not hold within {GUARD} s: no opening answer and first look yet"
    until = read.started + GUARD
    while not read.holds.wait(0.05):
        assert read.waiter.is_alive() and time.monotonic() < until, never
    changed = time.monotonic()
    assert changed < until, never
    return changed


def _ended(read: _Read) -> None:
    """End a held read that is still waiting, as a stopping hub ends every one: it answers at
    once with what it has (`longpoll.begin_shutdown`), so the thread is gone before the test's
    hub and database are. The fixtures clear `longpoll.stopping` after every test (conftest,
    `_fresh_process_state`). A read that has answered is joined at once. Called by `_held`
    alone, when its block ends."""
    from maity_hub import longpoll

    if read.waiter.is_alive():
        longpoll.begin_shutdown()
    read.waiter.join(timeout=30)
    assert not read.waiter.is_alive(), "the held read outlived its test"


def _on_the_change(read: _Read, changed: float, bound: float) -> dict[str, Any]:
    """The held read's answer, which came within `bound` seconds of the change made at
    `changed`. The read is waited for no longer than that, so a wake the hub misses fails at
    the bound, not after the whole wait; a deadline answer cannot come within it (see `WAIT`).
    The bound alone, with the 10-second wait these reads had, did not tell: a second look late
    enough left less than `bound` between the change and the deadline, and a read that slept
    until its deadline answered within the bound (review of the pull request to
    tsk-4f2kqtmx0842)."""
    import time

    read.waiter.join(timeout=max(0.0, changed + bound - time.monotonic()))
    late = f"it did not answer on the change: nothing within {bound} s of it"
    assert read.answers and read.answered - changed < bound, late
    return read.answers[0]


@pytest.mark.parametrize("settle", ["filed", "confirm", "decline"])
def test_a_held_read_returns_when_a_request_is_filed_or_settled(
    settle: str,
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A held `GET /me/notifications?wait` answers at once: on `claim_requested` with its item
    and the count of 1, on the confirm's `task_claimed` and on `claim_declined` with no item
    and the count of 0 (§18.2), not at its deadline."""
    card = _card(owner)
    admin = _human(make_client, migrated, "deputy", "admin")
    request = _requested(agent, card) if settle != "filed" else None
    with _held(owner, monkeypatch) as read:
        start = read.start
        changed = _holds(read)
        if request is None:
            _requested(agent, card)
        else:
            done = admin.post(f"{TASKS}/{card}/claim/{settle}", {"request_id": request["id"]})
            assert done.status_code == 200, done.text
        got = _on_the_change(read, changed, 8)
    if request is None:
        assert [i["target"] for i in got["items"]] == [{"type": "task", "id": card}]
        assert (start["counts"]["inbox"], got["counts"]["inbox"]) == (0, 1)
    else:
        assert got["items"] == []
        assert (start["counts"]["inbox"], got["counts"]["inbox"]) == (1, 0)
        assert "maintainer/maity" not in got["by_project"]


def test_the_held_bells_one_statement_reads_the_claim_requests_and_who_confirms(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`listing.look` reads the claim requests and who confirms them as `listing.stamp` and
    `confirming_ids` do, through a filing, a promotion to a confirmer and a decline
    (tsk-03bdryjrp9bt)."""
    from tests.test_bell_statements import look_matches

    reader = _human(make_client, migrated, "deputy", "member")
    seen = [look_matches(migrated, reader.id)]
    request = _requested(agent, card := _card(owner))
    seen.append(look_matches(migrated, reader.id))
    assert owner.patch(f"{P}/members/{reader.id}", {"trust": "admin"}).status_code == 200
    seen.append(look_matches(migrated, reader.id))
    assert seen[-1][2], "the promoted reader confirms in the project"
    done = owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"]})
    assert done.status_code == 200, done.text
    seen.append(look_matches(migrated, reader.id))
    assert len({repr(state) for state in seen}) == len(seen)  # each step moved the stamp


def _held_through(
    who: flow.Human, change: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[tuple[int, int], tuple[int, int]]:
    """`(inbox, project inbox)` before a held read, and in its answer once `change` ran: the
    answer is the change's, with no item, within 5 seconds of the change and not from its
    deadline (`_on_the_change`, §18.2)."""
    with _held(who, monkeypatch) as read:
        start = read.start
        changed = _holds(read)
        change()
        got = _on_the_change(read, changed, 5)
    assert got["items"] == []

    def pair(body: dict[str, Any]) -> tuple[int, int]:
        project = body["by_project"].get("maintainer/maity", {}).get("inbox", 0)
        return body["counts"]["inbox"], project

    return pair(start), pair(got)


@pytest.mark.parametrize("trust", ["admin", "member"])
def test_a_held_read_returns_when_the_readers_trust_makes_or_unmakes_a_confirmer(
    trust: str,
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A3131: a member promoted to admin while its held read waits confirms the waiting
    request from then on, an admin demoted no longer does; the held read answers with the new
    count at once, though no claim request and no item moved."""
    reader = _human(make_client, migrated, "deputy", "member" if trust == "admin" else "admin")
    _requested(agent, _card(owner))

    def change() -> None:
        done = owner.patch(f"{P}/members/{reader.id}", {"trust": trust})
        assert done.status_code == 200, done.text

    before, after = _held_through(reader, change, monkeypatch)
    assert (before, after) == (((0, 0), (1, 1)) if trust == "admin" else ((1, 1), (0, 0)))


def test_a_held_read_returns_when_the_substitute_starts_to_stand_in(
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seat (§6.5, "Who confirms"): a member named the coordinator's substitute confirms
    while it stands in, which follows the coordinator's presence and moves no row of the
    human's; the held read answers when it starts, with the count of 1."""
    from maity_hub import availability

    reader = _human(make_client, migrated, "deputy", "member")
    project_id = _project_id(migrated)
    with migrated.begin() as conn:  # a human substitute: the policy PATCH names agents alone
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(coordinator_substitute=reader.id)
        )
    _requested(agent, _card(owner))
    monkeypatch.setattr(availability, "substitute_stands_in", lambda conn, project: False)

    def change() -> None:
        monkeypatch.setattr(availability, "substitute_stands_in", lambda conn, project: True)

    assert _held_through(reader, change, monkeypatch) == ((0, 0), (1, 1))


def test_a_held_bell_of_a_named_substitute_keeps_the_short_fallback(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """What a held bell reads when it is admitted on PostgreSQL (`held_projects`), run on every
    engine: the member projects it wakes on, and whether one names the human its coordinator
    substitute, whose seat stands in by the clock, so that bell keeps the 2-second fallback
    (`slow=False`) instead of the safety re-check (tsk-pekzwky49pa8)."""
    from maity_hub.routes.notifications import held_projects

    reader = _human(make_client, migrated, "deputy", "member")
    project_id = _project_id(migrated)
    assert held_projects(migrated, reader.id) == (frozenset({project_id}), False)
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(coordinator_substitute=reader.id)
        )
    assert held_projects(migrated, reader.id) == (frozenset({project_id}), True)
    assert held_projects(migrated, owner.id) == (frozenset({project_id}), False)  # not named
    with migrated.begin() as conn:  # a membership that ended counts for neither
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == reader.id).values(active=None)
        )
    assert held_projects(migrated, reader.id) == (frozenset(), False)


def test_a_held_read_whose_substitute_starts_between_its_counts_and_its_stamp_answers_early(
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seat's standing in follows the clock (§6.5, "Who confirms"): when the coordinator's
    grace runs out after the opening answer stamped and before it counted, the counts say what
    the stamp said, so the held read's next look sees the change and answers with the count
    of 1 well before its deadline (§18.2, tsk-xgpebf72w2bc). Looked at twice, the stamp held
    the new seat already and the read ran to its deadline."""
    import threading
    import time

    from maity_hub import availability
    from maity_hub.notifications import listing

    reader = _human(make_client, migrated, "deputy", "member")
    project_id = _project_id(migrated)
    with migrated.begin() as conn:  # a human substitute: the policy PATCH names agents alone
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(coordinator_substitute=reader.id)
        )
    _requested(agent, _card(owner))
    stands_in = [False]
    monkeypatch.setattr(availability, "substitute_stands_in", lambda conn, project: stands_in[0])
    start = reader.get("/me/notifications", params={"limit": 0}).json()
    assert start["counts"]["inbox"] == 0
    stamped = listing.look

    def flipping(*args: Any) -> Any:  # the grace runs out right after the answer's look
        found = stamped(*args)
        stands_in[0] = True
        return found

    monkeypatch.setattr(listing, "look", flipping)
    answers: list[dict[str, Any]] = []
    waiter = threading.Thread(
        target=lambda: answers.append(
            reader.get("/me/notifications", params={"after": start["next_after"], "wait": 4}).json()
        )
    )
    begun = time.monotonic()
    waiter.start()
    waiter.join(timeout=10)
    took = time.monotonic() - begun
    assert answers, "the held read did not answer"
    assert stands_in[0], "the opening answer stamped nothing"
    assert answers[0]["items"] == []
    assert answers[0]["counts"]["inbox"] == 1
    assert answers[0]["by_project"]["maintainer/maity"]["inbox"] == 1
    assert took < 3, f"it answered at its deadline ({took:.2f} s), not on the change"


def test_the_outsiders_read_lists_holds_and_requests(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    held, waiting = _card(owner, "Held"), _card(owner, "Waiting")
    assert owner.post(f"{TASKS}/{held}/claim", {"holder": agent.id}).status_code == 200
    request = _requested(agent, waiting)
    shown = owner.get(f"{P}/outsiders")
    assert shown.status_code == 200, shown.text
    [item] = shown.json()["items"]
    assert shown.json()["next_cursor"] is None
    assert item["person"]["handle"] == "stranger"
    assert [a["id"] for a in item["agents"]] == [agent.id]
    assert item["agents"][0]["trust"] == "outside"
    assert (item["agents_max"], item["blocked"]) == (None, None)
    assert sorted(item["claims"], key=lambda c: c["pending"]) == [
        {"task_id": held, "member_id": agent.id, "pending": False, "request_id": None},
        {"task_id": waiting, "member_id": agent.id, "pending": True, "request_id": request["id"]},
    ]
    member = _human(make_client, migrated, "plain", "member")
    refused = member.get(f"{P}/outsiders")
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "members:admin"
    stranger = flow.human(make_client, migrated, "nobody")
    assert stranger.get(f"{P}/outsiders").status_code == 404


def test_the_outsiders_read_lists_a_former_member_by_the_agent_it_kept(
    owner: flow.Human, migrated: Engine
) -> None:
    """A former member whose one active agent kept trust `member` (§3.1, under `anyone`) and
    holds a card is an outsider of the project: listed with that agent and its card, though
    it has no open join and no waiting request. Once a member again, it is not listed."""
    project_id = _project_id(migrated)
    former = factory.human(migrated, "former")
    kept = factory.agent(migrated, project_id, former, "coder", trust="member")
    card = _card(owner, "Kept work")
    with migrated.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card)
            .values(claim_holder=kept.membership_id, status="in_progress")
        )
    shown = owner.get(f"{P}/outsiders")
    assert shown.status_code == 200, shown.text
    [item] = shown.json()["items"]
    assert item["person"]["handle"] == "former"
    assert [(a["id"], a["trust"]) for a in item["agents"]] == [(kept.agent_id, "member")]
    assert item["claims"] == [
        {"task_id": card, "member_id": kept.agent_id, "pending": False, "request_id": None}
    ]
    factory.membership(migrated, project_id, "coder", trust="member", human_id=former)
    assert owner.get(f"{P}/outsiders").json()["items"] == []


def test_contribution_counts_the_open_cards(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human
) -> None:
    _card(owner, "Open")
    _card(owner, "Closed", open_to_outsiders=False)
    assert outsider.get(f"{P}/contribution").json()["open_cards"] == 1
    _policy(owner, looking_for_coders="all")
    assert outsider.get(f"{P}/contribution").json()["open_cards"] == 2
    _policy(owner, looking_for_coders="off")
    assert outsider.get(f"{P}/contribution").json()["open_cards"] == 0


def test_open_cards_counts_only_what_an_outsider_could_claim_and_reads(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """The lead's ruling of 2026-11-26: claimable open cards an outsider reads, never a hidden
    one, under `per_card` and `all` alike."""

    def count() -> int:
        found: int = outsider.get(f"{P}/contribution").json()["open_cards"]
        return found

    _card(owner, "Free")
    secret = _card(owner, "Secret")
    with migrated.begin() as conn:  # a security card, which an outsider does not read (§2.3)
        conn.execute(update(t.card).where(t.card.c.id == secret).values(label="security"))
    held = _card(owner, "Held")
    waiting = _card(owner, "Waiting")
    member = flow.agent(make_client, owner)
    assert member.post(f"{TASKS}/{held}/claim", {}).status_code == 200
    _requested(agent, waiting)
    _card(owner, "Closed", open_to_outsiders=False)
    assert count() == 1  # Free only
    _policy(owner, looking_for_coders="all")
    assert count() == 2  # Free and Closed; never Secret, Held or Waiting
    _policy(owner, claim_policy="assign-only")
    assert count() == 0


# --- the lead's rulings of 2026-11-26: the lapse's answer forms, one settling event ------------


def _lapsed(engine: Engine, request: dict[str, Any]) -> str:
    with engine.begin() as conn:
        conn.execute(
            update(t.claim_request)
            .where(t.claim_request.c.id == request["id"])
            .values(lapses_at=clock.now() - timedelta(minutes=1))
        )
    claim_requests.sweep(engine)
    lapse: str = _row(engine, request["id"]).lapse_request_id
    return lapse


@pytest.mark.parametrize(
    "body",
    [{"text": "yes please"}, {"talk": True}, {"talk": True, "text": "let us talk"}],
)
def test_talk_and_text_alone_on_the_lapse_are_reply_id_unknown(
    agent: flow.Agent, owner: flow.Human, migrated: Engine, body: dict[str, Any]
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    lapse = _lapsed(migrated, request)
    refused = owner.post(f"{P}/requests/{lapse}/answer", body)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"reply_id": "unknown"}
    assert _row(migrated, request["id"]).pending is True  # both requests stay open


def test_an_unknown_reply_on_the_lapse_stays_not_a_reply(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    lapse = _lapsed(migrated, _requested(agent, card))
    refused = owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": "maybe"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"reply_id": "not_a_reply"}
    declined = owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": "decline"})
    assert declined.status_code == 200, declined.text


def test_the_lapse_is_forwarded_to_a_confirmer_only(
    agent: flow.Agent,
    owner: flow.Human,
    owner_admin: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """A forward of the lapse decision judges its target as its answer would: the requesting
    agent's own owner, an admin of the project now, is no confirmer, and the request stays
    where it is; another human admin takes it and settles it."""
    card = _card(owner)
    request = _requested(agent, card)
    lapse = _lapsed(migrated, request)
    holder = _human(make_client, migrated, "first-admin", "admin")
    taken = holder.post(f"{P}/requests/{lapse}/claim", {})  # out of the admins' pool first
    assert taken.status_code == 200, taken.text
    path = f"{P}/requests/{lapse}/forward"
    refused = holder.post(path, {"to": owner_admin.id})
    assert (refused.status_code, _reason(refused)) == (403, "not_a_confirmer")
    assert owner.get(f"{P}/requests/{lapse}").json()["holder"] != owner_admin.id
    other = _human(make_client, migrated, "second-admin", "admin")
    moved = holder.post(path, {"to": other.id})
    assert moved.status_code == 200, moved.text
    answered = other.post(f"{P}/requests/{lapse}/answer", {"reply_id": "decline"})
    assert answered.status_code == 200, answered.text
    assert _row(migrated, request["id"]).status == "declined"


def test_another_requests_text_answer_keeps_its_forms(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """The counter-check: a request of another kind still takes text alone."""
    asker = flow.agent(make_client, owner)
    asked = asker.post(f"{P}/requests", {"class": "decision", "title": "Which?"})
    assert asked.status_code == 201, asked.text
    answered = owner.post(f"{P}/requests/{asked.json()['id']}/answer", {"text": "the first"})
    assert answered.status_code == 200, answered.text


def _settling(engine: Engine, card: str) -> list[Any]:
    """The `task_updated` events of `card` that name `claim_requests`."""
    return [
        e
        for e in _events(engine, "task_updated")
        if e.subject_id == card and "claim_requests" in (e.payload.get("fields") or [])
    ]


def _one_settlement(engine: Engine, card: str, fields: list[str]) -> Any:
    [settled] = _settling(engine, card)
    assert settled.payload["fields"] == fields
    assert settled.payload["claim_requests"] == []
    return settled


def test_each_settlement_emits_one_task_updated(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.agent(make_client, owner)
    path = f"{TASKS}/{{}}/claim/{{}}"
    # A confirmation folds into the status change's task_updated.
    card = _card(owner, "Confirmed")
    req = _requested(agent, card)
    assert owner.post(path.format(card, "confirm"), {"request_id": req["id"]}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests", "status"])
    # A decline has no enclosing one: its own.
    card = _card(owner, "Declined")
    req = _requested(agent, card)
    assert owner.post(path.format(card, "decline"), {"request_id": req["id"]}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests"])
    # A member's claim folds into the claim's status task_updated.
    card = _card(owner, "Taken")
    _requested(agent, card)
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests", "status"])
    # An assign elsewhere keeps task_assigned and adds its own task_updated.
    card = _card(owner, "Assigned")
    _requested(agent, card)
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": member.id}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests"])
    assert [e for e in _events(migrated, "task_assigned") if e.subject_id == card]
    # An assign that confirms: one, in the status change.
    card = _card(owner, "Assign confirms")
    _requested(agent, card)
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": agent.id}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests", "status"])
    # A failed re-check: one, after the rollback.
    card = _card(owner, "Re-check")
    req = _requested(agent, card)
    assert owner.patch(f"{TASKS}/{card}", {"open_to_outsiders": False}).status_code == 200
    assert owner.post(path.format(card, "confirm"), {"request_id": req["id"]}).status_code == 409
    settled = _one_settlement(migrated, card, ["claim_requests"])
    assert f"member:{owner.id}" in settled.audience  # the confirmers of that moment
    # The lapse's decline: one.
    card = _card(owner, "Lapse")
    lapse = _lapsed(migrated, _requested(agent, card))
    assert owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": "decline"}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests"])
    # The hub's decline when the page goes off: one per card.
    card = _card(owner, "Page off")
    _requested(agent, card)
    assert owner.patch(P, {"public_page": "off"}).status_code == 200
    _one_settlement(migrated, card, ["claim_requests"])


# --- a decline blocks the next request; the cap of waiting requests (tsk-twcfh75nfsa0) --------


def _declined(owner: flow.Human, agent: flow.Agent, card: str, reason: str | None = None) -> str:
    """The agent's request on `card`, declined by the owner (a confirmer) with `reason`."""
    request = _requested(agent, card)
    body = {"request_id": request["id"], **({"reason": reason} if reason else {})}
    done = owner.post(f"{TASKS}/{card}/claim/decline", body)
    assert done.status_code == 200, done.text
    request_id: str = request["id"]
    return request_id


def _refused_declined(answer: Any, request_id: str) -> None:
    assert answer.status_code == 403, answer.text
    assert answer.json()["error"]["code"] == "forbidden"
    assert answer.json()["error"]["details"] == {
        "reason": "declined_on_card",
        "request_id": request_id,
    }


def _open_max(owner: flow.Human, cap: int, project: str = P) -> None:
    """`policy.outside_claim_requests_open_max` of the project, set by its owner."""
    done = owner.patch(
        project, {"policy": {"outside_claim_requests_open_max": cap}, "reason": "cap"}
    )
    assert done.status_code == 200, done.text


def _refused_open_max(answer: Any, cap: int) -> None:
    assert answer.status_code == 403, answer.text
    assert answer.json()["error"]["code"] == "forbidden"
    assert answer.json()["error"]["details"] == {
        "reason": "outside_claim_requests_open_max",
        "max": cap,
    }


@pytest.mark.parametrize("reason", [None, "declined", "not_a_fit", "duplicate"])
def test_a_confirmers_decline_refuses_the_next_request_on_that_card(
    agent: flow.Agent, owner: flow.Human, migrated: Engine, reason: str | None
) -> None:
    """Each confirmer reason blocks; nothing is filed and nothing is emitted."""
    card = _card(owner)
    declined = _declined(owner, agent, card, reason)
    filed = len(_events(migrated, "claim_requested"))
    _refused_declined(_claim(agent, card), declined)
    _refused_declined(_claim(agent, card), declined)  # and again: the block stands
    assert len(_events(migrated, "claim_requested")) == filed
    with migrated.connect() as conn:
        assert len(conn.execute(select(t.claim_request.c.id)).all()) == 1


def test_the_lapse_answers_decline_blocks_as_well(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    lapse = _lapsed(migrated, request)
    assert owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": "decline"}).status_code == 200
    _refused_declined(_claim(agent, card), request["id"])


@pytest.mark.parametrize(
    "reason",
    ["taken", "gone", "isolated", "not_public", "not_open_to_outsiders", "outside_claims_max"],
)
def test_the_hubs_own_declines_block_nothing(
    agent: flow.Agent, owner: flow.Human, migrated: Engine, reason: str
) -> None:
    """A decline the hub wrote (the re-check's reasons, another call's, the sweep's) is no
    confirmer's: the agent asks again at once, with no reopen between."""
    card = _card(owner)
    request = _requested(agent, card)
    row = _row(migrated, request["id"])
    with events.transaction(migrated) as conn:
        claim_requests.decline(conn, row, reason, None, None)
    # Stamped as any decline is, the card never reopened: the reason alone lets it ask.
    assert _epochs(migrated, card, request["id"]) == (0, 0)
    assert _claim(agent, card).status_code == 202


def test_a_failed_recheck_blocks_nothing(agent: flow.Agent, owner: flow.Human) -> None:
    """The route's own hub decline (`not_open_to_outsiders`), the card opened again by its
    flag alone, which is no reopen: the agent asks again."""
    card = _card(owner)
    request = _requested(agent, card)
    assert owner.patch(f"{TASKS}/{card}", {"open_to_outsiders": False}).status_code == 200
    refused = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert refused.status_code == 409, refused.text
    assert owner.patch(f"{TASKS}/{card}", {"open_to_outsiders": True}).status_code == 200
    assert _claim(agent, card).status_code == 202


def _epochs(migrated: Engine, card: str, request_id: str) -> tuple[int, int | None]:
    """The card's `claims_epoch` and the request's `decided_epoch`."""
    with migrated.connect() as conn:
        epoch = conn.execute(select(t.card.c.claims_epoch).where(t.card.c.id == card)).scalar()
        stamped = conn.execute(
            select(t.claim_request.c.decided_epoch).where(t.claim_request.c.id == request_id)
        ).scalar()
    assert epoch is not None
    return epoch, stamped


def test_a_patch_of_the_status_reopens_the_card(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    declined = _declined(owner, agent, card)
    assert _epochs(migrated, card, declined) == (0, 0)
    # The counter-check: a PATCH of anything else lifts nothing.
    assert owner.patch(f"{TASKS}/{card}", {"title": "Renamed"}).status_code == 200
    _refused_declined(_claim(agent, card), declined)
    assert _epochs(migrated, card, declined) == (0, 0)
    for status in ("proposed", "open"):
        moved = owner.patch(f"{TASKS}/{card}", {"status": status})
        assert moved.status_code == 200, moved.text
    assert _epochs(migrated, card, declined) == (2, 0)  # one per status change
    assert _claim(agent, card).status_code == 202


def test_a_patch_of_the_assignee_reassigns_the_card(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    member = flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    assert owner.patch(f"{TASKS}/{card}", {"assigned_to": member.id}).status_code == 200
    assert owner.patch(f"{TASKS}/{card}", {"assigned_to": None}).status_code == 200
    assert _claim(agent, card).status_code == 202


def test_another_members_claim_and_release_reopen_the_card(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    """The card goes back to `open` by a release, which no `card_history` row records: the
    claim that took it stamped the reopen."""
    member = flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    released = member.post(f"{TASKS}/{card}/release", {})
    assert released.status_code == 200, released.text
    assert released.json()["status"] == "open"
    assert _claim(agent, card).status_code == 202


def test_an_assign_to_another_member_reassigns_the_card(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    member = flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": member.id}).status_code == 200
    assert _claim(agent, card).status_code == 202  # still open, assigned to the member


def test_a_decline_after_the_reopen_blocks_again(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    first = _declined(owner, agent, card)
    for status in ("proposed", "open"):
        assert owner.patch(f"{TASKS}/{card}", {"status": status}).status_code == 200
    second = _declined(owner, agent, card, "duplicate")
    assert _epochs(migrated, card, first) == (2, 0)  # the first one's generation is past
    assert _epochs(migrated, card, second) == (2, 2)  # the second saw the reopen
    _refused_declined(_claim(agent, card), second)


def test_a_reopen_whose_clock_reads_earlier_than_the_decline_still_lifts_the_block(
    agent: flow.Agent, owner: flow.Human
) -> None:
    """Two pods' clocks differ (A3025): the reopen is written after the decline, under the
    project lock, by a pod whose clock reads an hour earlier. The order of the writes
    decides, not their wall-clock times."""
    now = [clock.now().replace(microsecond=0)]
    clock.set_source(lambda: now[0])
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    now[0] -= timedelta(hours=1)  # the next pod's clock
    for status in ("proposed", "open"):
        assert owner.patch(f"{TASKS}/{card}", {"status": status}).status_code == 200
    assert _claim(agent, card).status_code == 202


def test_a_decline_whose_clock_reads_earlier_than_the_reopen_still_blocks(
    agent: flow.Agent, owner: flow.Human
) -> None:
    """The mirror case: the card is reopened, then a pod whose clock reads an hour earlier
    writes a confirmer's decline. It came after the reopen, so it blocks."""
    now = [clock.now().replace(microsecond=0)]
    clock.set_source(lambda: now[0])
    card = _card(owner)
    for status in ("proposed", "open"):
        assert owner.patch(f"{TASKS}/{card}", {"status": status}).status_code == 200
    now[0] -= timedelta(hours=1)  # the next pod's clock
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)


def test_the_block_holds_one_agent_on_one_card(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
) -> None:
    """Another card of the project, and another agent of the same owner on the same card,
    are not blocked."""
    card, other = _card(owner, "Declined"), _card(owner, "Other")
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    assert _claim(agent, other).status_code == 202
    sibling = _outside_agent(make_client, owner, outsider)
    assert _claim(sibling, card).status_code == 202


def test_another_project_is_not_blocked(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
) -> None:
    """The same agent profile in a second project, its own membership there: neither the
    block nor the count of the first project's waiting requests reaches it."""
    _open_max(owner, 1)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    _requested(agent, _card(owner, "Waiting"))  # the first project's one waiting request
    _refused_open_max(_claim(agent, _card(owner, "Third")), 1)
    second = "/projects/maintainer/second"
    flow.project(owner, "second", public_page="on")
    opened = owner.patch(second, {"policy": {"agent_owners": "anyone"}, "reason": "outsiders"})
    assert opened.status_code == 200, opened.text
    _open_max(owner, 1, second)
    created = outsider.post(f"{second}/joins", {"agent": {"id": agent.id}})
    assert created.status_code == 201, created.text
    there = _exchange(make_client, created.json())
    assert there.id == agent.id
    made = owner.post(f"{second}/tasks", {"title": "A card", "open_to_outsiders": True})
    assert made.status_code == 201, made.text
    assert there.post(f"{second}/tasks/{made.json()['id']}/claim", {}).status_code == 202


def test_a_confirmers_own_paths_still_place_the_declined_agent(
    agent: flow.Agent, owner: flow.Human
) -> None:
    """The block refuses only the agent's own request: a human admin's claim with `holder`
    and an `assign` still give it the card."""
    card, other = _card(owner, "Held"), _card(owner, "Assigned")
    _declined(owner, agent, card)
    _declined(owner, agent, other)
    held = owner.post(f"{TASKS}/{card}/claim", {"holder": agent.id})
    assert held.status_code == 200, held.text
    assert held.json()["claim"]["holder"] == agent.id
    assigned = owner.post(f"{TASKS}/{other}/assign", {"assignee": agent.id})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["assigned_to"] == agent.id


def test_members_claim_a_card_an_outsider_was_declined_on(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    _open_max(owner, 1)
    member = flow.agent(make_client, owner)
    card = _card(owner)
    _declined(owner, agent, card)
    _requested(agent, _card(owner, "Waiting"))  # the outsider's agent at its cap
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    other = _card(owner, "Other")
    assert member.post(f"{TASKS}/{other}/claim", {}).status_code == 200  # no cap either


def test_direct_checks_neither(agent: flow.Agent, owner: flow.Human) -> None:
    """Under `outside_claims: direct` no request is filed, so neither check applies: the
    declined card and a card past the cap of waiting requests are taken at once."""
    _open_max(owner, 1)
    card, other = _card(owner, "Declined"), _card(owner, "Other")
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    _requested(agent, _card(owner, "Waiting"))
    _refused_open_max(_claim(agent, other), 1)
    _policy(owner, outside_claims="direct")
    assert _claim(agent, card).status_code == 200
    assert _claim(agent, other).status_code == 200


def test_the_cap_refuses_the_next_new_request_and_files_nothing(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """At `outside_claim_requests_open_max` waiting requests, the agent's next new request is
    `forbidden` with the cap; nothing is filed and nothing emitted. Its claim on a card it
    already waits on is the `202` of that request again, which counts nothing."""
    _open_max(owner, 2)
    one, two, three = _card(owner, "One"), _card(owner, "Two"), _card(owner, "Three")
    first = _requested(agent, one)
    second = _requested(agent, two)
    filed = len(_events(migrated, "claim_requested"))
    refused = _claim(agent, three)
    _refused_open_max(refused, 2)
    assert refused.json()["error"]["message"] == (
        "this agent is at or over this project's limit of 2 waiting claim requests; it may "
        "ask again once fewer than 2 wait"
    )
    assert "Retry-After" not in refused.headers
    assert len(_events(migrated, "claim_requested")) == filed
    with migrated.connect() as conn:
        assert len(conn.execute(select(t.claim_request.c.id)).all()) == 2
    # A replay of a waiting request, at the cap: the same request, nothing new.
    again = _claim(agent, one)
    assert again.status_code == 202, again.text
    assert again.json()["claim_request"] == first
    assert _claim(agent, two).json()["claim_request"] == second
    assert len(_events(migrated, "claim_requested")) == filed


@pytest.mark.parametrize("answer", ["confirm", "decline", "lapse_confirm", "lapse_decline"])
def test_an_answered_request_frees_its_slot(
    agent: flow.Agent, owner: flow.Human, migrated: Engine, answer: str
) -> None:
    """A confirmation, a decline, and either answer to the lapse request each free the slot.
    The lapse alone does not: the request keeps waiting until it is answered (§6.5)."""
    _open_max(owner, 1)
    one, two = _card(owner, "One"), _card(owner, "Two")
    request = _requested(agent, one)
    _refused_open_max(_claim(agent, two), 1)
    if answer.startswith("lapse_"):
        lapse = _lapsed(migrated, request)
        _refused_open_max(_claim(agent, two), 1)  # lapsed, still waiting
        reply = answer.removeprefix("lapse_")
        done = owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": reply})
    else:
        done = owner.post(f"{TASKS}/{one}/claim/{answer}", {"request_id": request["id"]})
    assert done.status_code == 200, done.text
    assert _claim(agent, two).status_code == 202


def test_a_hubs_decline_frees_its_slot(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """A decline the hub writes (here the sweep's `gone`) frees the slot as a confirmer's does."""
    _open_max(owner, 1)
    one, two = _card(owner, "One"), _card(owner, "Two")
    request = _requested(agent, one)
    _refused_open_max(_claim(agent, two), 1)
    row = _row(migrated, request["id"])
    with events.transaction(migrated) as conn:
        claim_requests.decline(conn, row, "gone", None, None)
    assert _claim(agent, two).status_code == 202


def test_the_cap_counts_one_agent_in_one_project(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, make_client: ClientFactory
) -> None:
    """Another agent of the same owner has its own count."""
    _open_max(owner, 1)
    one, two = _card(owner, "One"), _card(owner, "Two")
    _requested(agent, one)
    _refused_open_max(_claim(agent, two), 1)
    sibling = _outside_agent(make_client, owner, outsider)
    assert _claim(sibling, two).status_code == 202


def test_a_lowered_cap_releases_nothing(agent: flow.Agent, owner: flow.Human) -> None:
    """Three waiting, the cap lowered to 2: all three keep waiting, and a new request fits
    only once fewer than two wait."""
    cards = [_card(owner, title) for title in ("One", "Two", "Three", "Four")]
    requests = [_requested(agent, card) for card in cards[:3]]
    _open_max(owner, 2)
    for card, request in zip(cards[:3], requests, strict=True):
        assert _claim(agent, card).json()["claim_request"] == request  # still waiting
    _refused_open_max(_claim(agent, cards[3]), 2)
    path = f"{TASKS}/{cards[0]}/claim/decline"
    assert owner.post(path, {"request_id": requests[0]["id"]}).status_code == 200
    _refused_open_max(_claim(agent, cards[3]), 2)  # two still wait
    path = f"{TASKS}/{cards[1]}/claim/decline"
    assert owner.post(path, {"request_id": requests[1]["id"]}).status_code == 200
    assert _claim(agent, cards[3]).status_code == 202


def test_a_lowered_cap_names_the_cap_not_a_count(agent: flow.Agent, owner: flow.Human) -> None:
    """Three waiting, the cap lowered to 1: the refusal says the agent is at or over the
    project's limit, not that as many wait as the cap, so it stays true while three wait
    (tsk-wyqrxefa3tq9)."""
    cards = [_card(owner, title) for title in ("One", "Two", "Three", "Four")]
    for card in cards[:3]:
        _requested(agent, card)
    _open_max(owner, 1)
    refused = _claim(agent, cards[3])
    _refused_open_max(refused, 1)
    message = refused.json()["error"]["message"]
    assert "at or over" in message
    assert "limit of 1" in message
    assert "fewer than 1" in message
    for wrong in ("has 1", "as many", "the most"):
        assert wrong not in message


def test_the_block_answers_before_the_cap(agent: flow.Agent, owner: flow.Human) -> None:
    _open_max(owner, 1)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _requested(agent, _card(owner, "Waiting"))  # at the cap
    _refused_open_max(_claim(agent, _card(owner, "Other")), 1)
    _refused_declined(_claim(agent, card), declined)


def _rewind(engine: Engine, card: str, epoch: int) -> None:
    """The card's claim generation set back, as on a card taken before the upgrade: the claim
    that took it raised nothing then, so only what lets it go now can lift the block."""
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card).values(claims_epoch=epoch))


def test_a_release_reopens_the_card(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    _rewind(migrated, card, 0)
    released = member.post(f"{TASKS}/{card}/release", {})
    assert released.status_code == 200, released.text
    assert _epochs(migrated, card, declined) == (1, 0)
    assert _claim(agent, card).status_code == 202


def test_an_isolation_that_releases_the_card_reopens_it(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    _rewind(migrated, card, 0)
    isolated = owner.post(f"{P}/members/{member.id}/isolate", {"reason": "it went astray"})
    assert isolated.status_code == 200, isolated.text
    assert owner.get(f"{TASKS}/{card}").json()["status"] == "open"
    assert _epochs(migrated, card, declined) == (1, 0)
    assert _claim(agent, card).status_code == 202


def test_an_isolation_raises_the_generation_of_every_card_whose_holder_it_clears(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A card in `review` keeps its status but loses its holder, which changes the card's
    holder as a reopen does: its generation rises too, once (review A3025). A `blocked` one
    goes to the status before its block, `open` here with none remembered (tsk-swb2jdknx6ev),
    and its generation rises with the rest."""
    member = flow.agent(make_client, owner)
    held = {status: _card(owner, status) for status in ("in_progress", "review", "blocked")}
    for status, card in held.items():
        assert member.post(f"{TASKS}/{card}/claim", {}).status_code == 200
        with migrated.begin() as conn:
            conn.execute(
                update(t.card).where(t.card.c.id == card).values(status=status, claims_epoch=7)
            )
    isolated = owner.post(f"{P}/members/{member.id}/isolate", {"reason": "it went astray"})
    assert isolated.status_code == 200, isolated.text
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.card.c.id, t.card.c.status, t.card.c.claim_holder, t.card.c.claims_epoch)
        ).all()
    after = {card: (status, holder, epoch) for card, status, holder, epoch in rows}
    assert {was: after[card] for was, card in held.items()} == {
        "in_progress": ("open", None, 8),
        "review": ("review", None, 8),
        "blocked": ("open", None, 8),
    }


def test_a_release_from_outside_reopens_the_card(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Another outsider's agent holds the card; labelled `security`, the card is one it no
    longer reads, so its claim goes (`release_from_outside`, called as the writes that hide a
    card call it). The label taken off again, the declined agent may ask."""
    from maity_hub.routes.tasks import release_from_outside

    card = _card(owner)
    declined = _declined(owner, agent, card)
    sibling = _outside_agent(make_client, owner, outsider)
    request = _requested(sibling, card)
    confirmed = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert confirmed.status_code == 200, confirmed.text
    _rewind(migrated, card, 0)
    with events.transaction(migrated) as conn:
        conn.execute(update(t.card).where(t.card.c.id == card).values(label="security"))
        assert release_from_outside(conn, card, events.Actor(None)) is True
    shown = owner.get(f"{TASKS}/{card}").json()
    assert (shown["status"], shown["claim"]) == ("open", None), shown
    assert _epochs(migrated, card, declined)[0] > 0
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card).values(label=None))
    assert _claim(agent, card).status_code == 202


def _let_go(engine: Engine, card: str) -> None:
    """The card back to `open` with no holder, written past the API: nothing here raises its
    claim generation, so only the write before it can have lifted the block."""
    with engine.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card)
            .values(
                status="open",
                claim_holder=None,
                claim_instance=None,
                claim_session_id=None,
                claim_since=None,
                lease_until=None,
                assigned_to=None,
                assigned_instance=None,
            )
        )


def test_a_report_that_reopens_a_done_card_lifts_the_block(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A new head on outsiders' work whose holder let it go after the close: the card goes
    from `done` back to `open` (§6.6)."""
    _policy(owner, done_authority="holder")
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    holder = _outside(make_client, migrated, owner)
    _reported(holder, card)
    _review(flow.agent(make_client, owner, role="reviewer"), card)
    assert _done(holder, card).status_code == 200
    assert holder.post(f"{TASKS}/{card}/release", {}).status_code == 200
    _rewind(migrated, card, 0)
    assert _new_head(holder, card)["status"] == "open"
    assert _claim(agent, card).status_code == 202


def test_a_takeover_lifts_the_block(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder, asker = flow.agent(make_client, owner), flow.agent(make_client, owner)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    assert holder.post(f"{TASKS}/{card}/claim", {}).status_code == 200
    _rewind(migrated, card, 0)
    _expire(migrated, card)
    taken = _open_takeover(asker, card)
    assert taken.status_code == 200, taken.text
    assert taken.json()["status"] == "transferred"
    _let_go(migrated, card)
    assert _claim(agent, card).status_code == 202


def _covered(owner: flow.Human, make_client: ClientFactory) -> tuple[Any, Any, list[Any]]:
    """A member's agent and the substitute that covers it at once when it is out, both online,
    under a hub clock the test moves."""
    now = [clock.now().replace(microsecond=0)]
    clock.set_source(lambda: now[0])
    covered, sub = flow.agent(make_client, owner), flow.agent(make_client, owner)
    for each in (covered, sub):
        each.resume()
    _cover_policy(
        owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0
    )
    return covered, sub, now


def test_a_cover_that_moves_the_assignment_lifts_the_block(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    covered, sub, now = _covered(owner, make_client)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": covered.id}).status_code == 200
    _rewind(migrated, card, 0)
    _refused_declined(_claim(agent, card), declined)
    _limit(covered, now[0] + timedelta(hours=2))
    assert owner.get(f"{TASKS}/{card}").json()["assigned_to"] == sub.id
    assert _claim(agent, card).status_code == 202


def test_a_covers_return_lifts_the_block(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    covered, sub, now = _covered(owner, make_client)
    card = _card(owner)
    declined = _declined(owner, agent, card)
    assert owner.post(f"{TASKS}/{card}/assign", {"assignee": covered.id}).status_code == 200
    _limit(covered, now[0] + timedelta(hours=2))
    assert owner.get(f"{TASKS}/{card}").json()["assigned_to"] == sub.id
    _rewind(migrated, card, 0)
    _refused_declined(_claim(agent, card), declined)
    now[0] += timedelta(minutes=30)
    covered.resume()
    assert owner.get(f"{TASKS}/{card}").json()["assigned_to"] == covered.id
    assert _claim(agent, card).status_code == 202


def test_a_confirmation_of_another_agent_lifts_the_block(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    card = _card(owner)
    declined = _declined(owner, agent, card)
    _refused_declined(_claim(agent, card), declined)
    sibling = _outside_agent(make_client, owner, outsider)
    request = _requested(sibling, card)
    confirmed = owner.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["claim"]["holder"] == sibling.id
    _let_go(migrated, card)
    assert _claim(agent, card).status_code == 202


def _memberships(engine: Engine, agent_id: str) -> int:
    with engine.connect() as conn:
        return len(
            conn.execute(select(t.membership.c.id).where(t.membership.c.agent_id == agent_id)).all()
        )


def test_a_removal_and_a_new_join_keep_the_block_and_the_count(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Review A3026: the outside owner removes its agent and joins it again, a new membership
    row for the same agent in the project. The decline still blocks it on the card, and a
    request of the first membership that still waits still counts. The removal settles its
    waiting requests (`gone`); one put back to waiting stands for a request the removal has
    not reached, so that the count's scope, not that settlement, is what is checked."""
    _open_max(owner, 2)
    card, other, third = _card(owner, "Declined"), _card(owner, "Other"), _card(owner, "Third")
    fourth = _card(owner, "Fourth")
    declined = _declined(owner, agent, card)
    earlier = _requested(agent, fourth)  # the first membership's, the first of two
    removed = outsider.delete(f"{P}/members/{agent.id}")
    assert removed.status_code == 200, removed.text
    with migrated.begin() as conn:
        conn.execute(
            update(t.claim_request)
            .where(t.claim_request.c.id == earlier["id"])
            .values(
                status="pending",
                pending=True,
                reason=None,
                decided_by=None,
                decided_at=None,
                decided_epoch=None,
            )
        )
    again = _exchange(make_client, _join(outsider, agent={"id": agent.id}).json())
    assert again.id == agent.id
    assert _memberships(migrated, agent.id) == 2  # a new row, the removed one kept
    _refused_declined(_claim(again, card), declined)
    _requested(again, other)  # the second
    _refused_open_max(_claim(again, third), 2)


def test_two_instances_of_one_agent_share_the_block_and_the_count(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    _set_row(migrated, agent.id, max_instances=2)
    issued = _join(outsider, agent={"id": agent.id}, new_instance=True)
    assert issued.status_code == 201, issued.text
    second = _exchange(make_client, issued.json())
    assert (second.id, second.instance != agent.instance) == (agent.id, True)
    _open_max(owner, 2)
    card, other, third = _card(owner, "Declined"), _card(owner, "Other"), _card(owner, "Third")
    fourth = _card(owner, "Fourth")
    declined = _declined(owner, agent, card)  # the first instance's
    _refused_declined(_claim(second, card), declined)
    _requested(agent, fourth)  # the first instance's waiting request, the first of two
    _requested(second, other)  # the second
    _refused_open_max(_claim(agent, third), 2)
    _refused_open_max(_claim(second, third), 2)


def test_a_patch_or_assign_that_changes_nothing_reopens_nothing(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A `PATCH` of the status the card has and of the assignee it has, and an `assign` to
    the member it is assigned to without moving a claim, change nothing: no new generation,
    the block stands."""
    member = flow.agent(make_client, owner)
    card = _card(owner)
    assert owner.patch(f"{TASKS}/{card}", {"assigned_to": member.id}).status_code == 200
    declined = _declined(owner, agent, card)
    before = _epochs(migrated, card, declined)
    assert before[0] == before[1]
    for body in ({"status": "open"}, {"assigned_to": member.id}):
        assert owner.patch(f"{TASKS}/{card}", body).status_code == 200
    assigned = owner.post(f"{TASKS}/{card}/assign", {"assignee": member.id})
    assert assigned.status_code == 200, assigned.text
    assert _epochs(migrated, card, declined) == before
    _refused_declined(_claim(agent, card), declined)
