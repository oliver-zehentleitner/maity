"""Takeovers within one owner's agents (docs/api.md §6.19)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, takeovers
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


@pytest.fixture
def later() -> Iterator[list[timedelta]]:
    """Moves the hub's clock forward by what the test appends."""
    shift = [timedelta()]
    start = clock.now()
    clock.set_source(lambda: start + sum(shift, timedelta()))
    yield shift
    clock.reset()


def _held(owner: flow.Human, holder: flow.Agent) -> str:
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "A card"})
    assert card.status_code == 201, card.text
    card_id: str = card.json()["id"]
    claimed = holder.post(f"/projects/maintainer/maity/tasks/{card_id}/claim", {})
    assert claimed.status_code == 200, claimed.text
    return card_id


def _open(who: Any, card_id: str, **body: Any) -> Any:
    return who.post(
        f"/projects/maintainer/maity/tasks/{card_id}/takeover",
        {"reason": "silent for hours", **body},
    )


def _expire(engine: Engine, card_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(lease_until=clock.now()))


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def _card(owner: flow.Human, card_id: str) -> Any:
    return owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()


# --- opening -----------------------------------------------------------------------------


def test_a_takeover_opens_a_window_and_tells_the_holder(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    response = _open(asker, card_id)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "open" and body["window_minutes"] == 60
    assert body["from"] == {"member_id": holder.id, "instance": holder.instance}
    assert body["to"] == {"member_id": asker.id, "instance": asker.instance}
    assert body["requested_by"] == {
        "kind": "agent",
        "member_id": asker.id,
        "instance": asker.instance,
    }
    opened = _events(migrated, "takeover_opened")[-1]
    assert f"instance:{holder.id}#{holder.instance}" in opened.audience
    assert f"member:{owner.id}" in opened.audience  # the card's creator
    again = _open(asker, card_id)
    assert again.status_code == 409 and again.json()["error"]["code"] == "takeover_open"
    assert again.json()["error"]["details"] == {"takeover": body["id"]}
    listed = asker.get("/projects/maintainer/maity/takeovers").json()["items"]
    assert [i["id"] for i in listed] == [body["id"]]


def test_accepting_moves_the_card_with_a_fresh_lease(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover = _open(asker, card_id).json()
    path = f"/projects/maintainer/maity/takeovers/{takeover['id']}"
    stranger = asker.post(f"{path}/respond", {"accept": True})
    assert stranger.status_code == 409 and stranger.json()["error"]["code"] == "not_holder"
    accepted = holder.post(f"{path}/respond", {"accept": True})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "transferred"
    assert accepted.json()["outcome"]["how"] == "accepted"
    card = _card(owner, card_id)
    assert card["claim"]["holder"] == asker.id and card["claim"]["instance"] == asker.instance
    assert card["assigned_to"] == asker.id and card["assigned_instance"] == asker.instance
    claimed = _events(migrated, "task_claimed")[-1]
    assert claimed.payload["takeover_id"] == takeover["id"]
    assert claimed.payload["from"] == {"member_id": holder.id, "instance": holder.instance}
    assert f"instance:{holder.id}#{holder.instance}" in claimed.audience
    assert _events(migrated, "takeover_closed")[-1].payload["status"] == "transferred"
    closed = holder.post(f"{path}/respond", {"accept": True})
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "takeover_closed"
    assert closed.json()["error"]["details"] == {"status": "transferred"}
    assert asker.get("/projects/maintainer/maity/takeovers").json()["items"] == []
    assert len(asker.get("/projects/maintainer/maity/takeovers?status=all").json()["items"]) == 1


def test_an_objection_holds_the_card_until_settled(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    path = f"/projects/maintainer/maity/takeovers/{_open(asker, card_id).json()['id']}"
    objected = holder.post(f"{path}/respond", {"object": {"reasons": "nearly done"}})
    assert objected.status_code == 200, objected.text
    assert objected.json()["status"] == "objected"
    assert objected.json()["objection"]["by"]["kind"] == "agent"
    answered = _events(migrated, "takeover_answered")[-1]
    assert answered.payload["objection"]["reasons"] == "nearly done"
    assert _card(owner, card_id)["claim"]["holder"] == holder.id
    withdrawn = asker.post(f"{path}/withdraw", {"reason": "fair enough"})
    assert withdrawn.status_code == 200 and withdrawn.json()["status"] == "withdrawn"


def test_the_window_elapsing_transfers_the_card(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, later: list[timedelta]
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id).json()["id"]
    later.append(timedelta(minutes=61))
    takeovers.sweep(migrated)
    takeovers.sweep(migrated)  # settled once: a second sweep moves nothing
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert (row["status"], row["outcome"]["how"]) == ("transferred", "window_elapsed")
    assert len(_events(migrated, "takeover_closed")) == 1
    assert _card(owner, card_id)["claim"]["holder"] == asker.id


def test_an_expired_lease_transfers_at_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    _expire(migrated, card_id)
    response = _open(asker, card_id)
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["outcome"]["how"]) == (
        "transferred",
        "lease_expired",
    )
    assert _card(owner, card_id)["claim"]["holder"] == asker.id


def test_a_human_admins_takeover_is_immediate(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    response = _open(owner, card_id)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"]["how"] == "immediate"
    assert response.json()["requested_by"]["kind"] == "human"
    assert _card(owner, card_id)["claim"]["holder"] == owner.id


def test_a_card_a_human_holds_is_never_taken_over(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    card_id = owner.post("/projects/maintainer/maity/tasks", {"title": "Mine"}).json()["id"]
    assert owner.post(f"/projects/maintainer/maity/tasks/{card_id}/claim", {}).status_code == 200
    response = _open(admin, card_id)
    assert response.status_code == 403
    assert response.json()["error"] == {
        "code": "forbidden",
        "message": "a card a human holds is never taken over",
        "details": {"reason": "humans_only"},
    }
    moved = admin.post(f"/projects/maintainer/maity/tasks/{card_id}/assign", {"assignee": admin.id})
    assert moved.status_code == 403
    assert moved.json()["error"]["details"]["reason"] == "humans_only"


def test_a_takeover_needs_a_held_card(owner: flow.Human, make_client: ClientFactory) -> None:
    asker = flow.agent(make_client, owner)
    card_id = owner.post("/projects/maintainer/maity/tasks", {"title": "Free"}).json()["id"]
    response = _open(asker, card_id)
    assert response.status_code == 409 and response.json()["error"]["code"] == "not_claimed"


def test_naming_someone_else_needs_tasks_admin_or_the_lead(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    refused = _open(asker, card_id, to=other.id)
    assert refused.status_code == 403, refused.text
    admin = flow.agent(make_client, owner, role="admin")
    assert _open(admin, card_id, to=other.id).status_code == 201


def test_the_lead_moves_a_card_within_its_team(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    lead = flow.agent(make_client, owner)
    path = f"/projects/maintainer/maity/members/{lead.id}"
    assert owner.patch(path, {"team": {"max_instances": 2}}).status_code == 200
    sibling = flow.agent(make_client, owner, agent={"id": lead.id}, new_instance=True)
    assert owner.patch(path, {"team": {"lead_instance": lead.instance}}).status_code == 200
    card_id = _held(owner, sibling)
    response = _open(lead, card_id, to=f"{lead.id}#{lead.instance}")
    assert response.status_code == 201, response.text
    open_choice = _open(flow.agent(make_client, owner, role="admin"), card_id, to=lead.id)
    assert open_choice.status_code == 409  # one open takeover per card


def test_a_member_id_that_leaves_the_choice_open_is_refused(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    team = flow.agent(make_client, owner)
    path = f"/projects/maintainer/maity/members/{team.id}"
    assert owner.patch(path, {"team": {"max_instances": 2}}).status_code == 200
    flow.agent(make_client, owner, agent={"id": team.id}, new_instance=True)
    admin = flow.agent(make_client, owner, role="admin")
    response = _open(admin, _held(owner, holder), to=team.id)
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"to": "instance_required"}


# --- the card routes ----------------------------------------------------------------------


def test_an_agent_moves_a_held_card_only_through_a_takeover(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    card_id = _held(owner, holder)
    path = f"/projects/maintainer/maity/tasks/{card_id}"
    for response in (
        admin.post(f"{path}/assign", {"assignee": admin.id}),
        admin.post(f"{path}/release", {}),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "takeover_required"
        assert response.json()["error"]["details"] == {
            "holder": holder.id,
            "instance": holder.instance,
        }
    # After the lease ran out the move is the admin's, and on record as a takeover.
    _expire(migrated, card_id)
    moved = admin.post(f"{path}/assign", {"assignee": admin.id})
    assert moved.status_code == 200, moved.text
    record = admin.get(f"/projects/maintainer/maity/takeovers?status=all&task_id={card_id}").json()
    (only,) = record["items"]
    assert (only["status"], only["outcome"]["how"]) == ("transferred", "lease_expired")
    assert only["from"]["member_id"] == holder.id and only["to"]["member_id"] == admin.id


def test_an_open_takeover_blocks_an_agents_move(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id).json()["id"]
    _expire(migrated, card_id)  # a lease that runs out later does not end the takeover
    moved = admin.post(f"/projects/maintainer/maity/tasks/{card_id}/release", {})
    assert moved.status_code == 409 and moved.json()["error"]["code"] == "takeover_open"
    # A human admin's move decides it.
    assert owner.post(f"/projects/maintainer/maity/tasks/{card_id}/release", {}).status_code == 200
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert (row["status"], row["outcome"]["how"]) == ("cancelled", "decided")


def test_the_holders_own_release_cancels_the_takeover(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id).json()["id"]
    assert holder.post(f"/projects/maintainer/maity/tasks/{card_id}/release", {}).status_code == 200
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert (row["status"], row["outcome"]["how"]) == ("cancelled", "cancelled")


# --- withdraw and override --------------------------------------------------------------------


def test_only_the_requester_withdraws(owner: flow.Human, make_client: ClientFactory) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    path = f"/projects/maintainer/maity/takeovers/{_open(asker, _held(owner, holder)).json()['id']}"
    assert holder.post(f"{path}/withdraw", {}).status_code == 403
    assert asker.post(f"{path}/withdraw", {}).json()["status"] == "withdrawn"


def test_the_admin_team_overrides_an_open_takeover(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner, role="admin")
    card_id = _held(owner, holder)
    path = f"/projects/maintainer/maity/takeovers/{_open(asker, card_id).json()['id']}"
    party = asker.post(f"{path}/override", {"reason": "release waits"})
    assert party.status_code == 403
    assert party.json()["error"]["details"]["reason"] == "party_to_takeover"
    member = flow.agent(make_client, owner)
    outside = member.post(f"{path}/override", {"reason": "release waits"})
    assert outside.json()["error"]["details"]["reason"] == "admin_team_only"
    admin = flow.agent(make_client, owner, role="admin")  # same owner as every agent here
    response = admin.post(f"{path}/override", {"reason": "release waits"})
    assert response.status_code == 200, response.text
    assert response.json()["override"]["by"] == admin.id
    assert response.json()["outcome"]["how"] == "override"
    assert _events(migrated, "takeover_overridden")
    assert "trust:admin" in _events(migrated, "takeover_closed")[-1].audience


# --- policy ------------------------------------------------------------------------------------


def test_the_window_is_project_policy(owner: flow.Human, make_client: ClientFactory) -> None:
    out = owner.patch(
        "/projects/maintainer/maity", {"policy": {"takeover_window_minutes": 4}, "reason": "test"}
    )
    assert out.status_code == 400
    changed = owner.patch(
        "/projects/maintainer/maity", {"policy": {"takeover_window_minutes": 15}, "reason": "test"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["policy"]["takeover_window_minutes"] == 15
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    assert _open(asker, _held(owner, holder)).json()["window_minutes"] == 15


def test_removing_a_party_cancels_its_takeovers(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    takeover_id = _open(asker, _held(owner, holder)).json()["id"]
    assert owner.delete(f"/projects/maintainer/maity/members/{asker.id}").status_code == 200
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert (row["status"], row["outcome"]["how"]) == ("cancelled", "cancelled")


def test_a_replacement_cancels_a_takeover_from_the_replaced_instance(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id).json()["id"]
    flow.agent(make_client, owner, agent={"id": holder.id}, replaces=holder.instance)
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert row["status"] == "cancelled"


def test_a_humans_expired_claim_is_never_taken_over(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    card_id = owner.post("/projects/maintainer/maity/tasks", {"title": "Mine"}).json()["id"]
    assert owner.post(f"/projects/maintainer/maity/tasks/{card_id}/claim", {}).status_code == 200
    _expire(migrated, card_id)  # expired or not, a human's card stays theirs (§2.3)
    for who in (admin, owner):
        response = _open(who, card_id)
        assert response.status_code == 403, response.text
        assert response.json()["error"]["details"]["reason"] == "humans_only"
    assert _card(owner, card_id)["claim"]["holder"] == owner.id


# --- escalation ---------------------------------------------------------------------------


def _disputed(owner: flow.Human, make_client: ClientFactory) -> tuple[Any, Any, str, str]:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner, role="admin")
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id).json()["id"]
    objected = holder.post(
        f"/projects/maintainer/maity/takeovers/{takeover_id}/respond",
        {"object": {"reasons": "nearly done"}},
    )
    assert objected.status_code == 200, objected.text
    return holder, asker, card_id, takeover_id


def test_a_party_escalates_to_the_admin_team(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder, asker, card_id, takeover_id = _disputed(owner, make_client)
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    stranger = flow.agent(make_client, owner)
    refused = stranger.post(f"{path}/escalate", {})
    assert refused.status_code == 403, refused.text
    escalated = holder.post(f"{path}/escalate", {"reason": "we disagree"})
    assert escalated.status_code == 200, escalated.text
    assert escalated.json()["status"] == "escalated"
    request_id = escalated.json()["request_id"]
    asked = owner.get(f"/projects/maintainer/maity/requests/{request_id}").json()
    assert asked["class"] == "decision" and asked["to"] == "trust:admin"
    assert [r["id"] for r in asked["replies"]] == ["transfer", "keep"]
    assert asked["while_open"] == "proceed_provisionally"
    assert asked["takeover_id"] == takeover_id and asked["tried"] == "nearly done"
    assert _events(migrated, "takeover_escalated")
    answer = f"/projects/maintainer/maity/requests/{request_id}/answer"
    party = asker.post(answer, {"reply_id": "transfer"})
    assert party.status_code == 403
    assert party.json()["error"]["details"]["reason"] == "party_to_takeover"
    member = stranger.post(answer, {"reply_id": "transfer"})
    assert member.json()["error"]["details"]["reason"] == "admin_team_only"
    text_only = owner.post(answer, {"text": "move it"})
    assert text_only.status_code == 400
    assert text_only.json()["error"]["details"]["fields"] == {"reply_id": "required"}
    decided = owner.post(answer, {"reply_id": "transfer"})
    assert decided.status_code == 200, decided.text
    row = owner.get(path).json()
    assert (row["status"], row["outcome"]["how"]) == ("transferred", "decided")
    assert _card(owner, card_id)["claim"]["holder"] == asker.id


def test_keep_refuses_the_takeover(owner: flow.Human, make_client: ClientFactory) -> None:
    holder, _, card_id, takeover_id = _disputed(owner, make_client)
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    request_id = holder.post(f"{path}/escalate", {}).json()["request_id"]
    admin = flow.agent(make_client, owner, role="admin")  # an admin agent, same owner
    kept = admin.post(
        f"/projects/maintainer/maity/requests/{request_id}/answer", {"reply_id": "keep"}
    )
    assert kept.status_code == 200, kept.text
    row = owner.get(path).json()
    assert (row["status"], row["outcome"]["how"]) == ("refused", "decided")
    assert _card(owner, card_id)["claim"]["holder"] == holder.id


def test_an_unsettled_dispute_escalates_itself(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, later: list[timedelta]
) -> None:
    _, _, _, takeover_id = _disputed(owner, make_client)
    later.append(timedelta(minutes=61))
    takeovers.sweep(migrated)
    takeovers.sweep(migrated)  # escalated once
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert row["status"] == "escalated" and row["request_id"] is not None
    assert len(_events(migrated, "takeover_escalated")) == 1


def test_withdrawing_an_escalated_takeover_withdraws_its_request(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder, asker, _, takeover_id = _disputed(owner, make_client)
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    request_id = holder.post(f"{path}/escalate", {}).json()["request_id"]
    assert asker.post(f"{path}/withdraw", {}).json()["status"] == "withdrawn"
    asked = owner.get(f"/projects/maintainer/maity/requests/{request_id}").json()
    assert asked["status"] == "withdrawn"


def test_an_escalation_is_neither_forwarded_nor_claimed_by_a_party(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner, role="admin")
    receiver = flow.agent(make_client, owner, role="admin")
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id, to=receiver.id).json()["id"]
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    holder.post(f"{path}/respond", {"object": {"reasons": "nearly done"}})
    request_id = holder.post(f"{path}/escalate", {}).json()["request_id"]
    requests = f"/projects/maintainer/maity/requests/{request_id}"
    judge = flow.agent(make_client, owner, role="admin")  # holds it as an admin
    forwarded = judge.post(f"{requests}/forward", {"to": receiver.id})
    assert forwarded.status_code == 403, forwarded.text
    assert forwarded.json()["error"]["details"]["reason"] == "party_to_takeover"
    pooled = judge.post(f"{requests}/forward", {"to": "trust:admin"})
    assert pooled.status_code == 200, pooled.text
    claimed = receiver.post(f"{requests}/claim", {})
    assert claimed.status_code == 403, claimed.text
    assert claimed.json()["error"]["details"]["reason"] == "party_to_takeover"


def test_a_takeover_between_two_owners_is_refused_for_now(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    colleague = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=colleague.id)
    theirs = flow.agent(make_client, colleague, agent={"handle": "theirs", "display_name": "T"})
    mine = flow.agent(make_client, owner)
    card_id = _held(owner, theirs)
    for who in (mine, owner):  # an agent of another owner, and that owner as a human admin
        response = _open(who, card_id)
        assert response.status_code == 403, response.text
        assert response.json()["error"]["details"]["reason"] == "cross_owner"
    assert _card(owner, card_id)["claim"]["holder"] == theirs.id


# --- where a member's work ends ------------------------------------------------------------


@pytest.mark.parametrize("ends", ["guest", "isolated", "paused"])
def test_a_receiver_that_takes_no_work_is_refused(
    owner: flow.Human, make_client: ClientFactory, ends: str
) -> None:
    holder = flow.agent(make_client, owner)
    receiver = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    path = f"/projects/maintainer/maity/members/{receiver.id}"
    if ends == "guest":
        assert owner.patch(path, {"trust": "guest"}).status_code == 200
    elif ends == "isolated":
        assert owner.post(f"{path}/isolate", {"reason": "checking"}).status_code == 200
    else:
        assert owner.patch(path, {"paused": {"reason": "quota"}}).status_code == 200
    response = _open(admin, _held(owner, holder), to=f"{receiver.id}#{receiver.instance}")
    if ends == "paused":
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "paused"
    else:
        assert response.status_code == 400, response.text
        assert response.json()["error"]["details"]["fields"] == {"to": ends}


@pytest.mark.parametrize("ends", ["guest", "isolated", "paused"])
def test_a_receiver_that_stopped_taking_work_gets_nothing_on_transfer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, ends: str
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner, role="admin")
    receiver = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    takeover_id = _open(asker, card_id, to=f"{receiver.id}#{receiver.instance}").json()["id"]
    if ends == "paused":  # a pause leaves an open takeover as it is: the move checks it
        member = f"/projects/maintainer/maity/members/{receiver.id}"
        assert owner.patch(member, {"paused": {"reason": "quota"}}).status_code == 200
    else:  # the change lands without the route's cancel, as a race between the two would
        with migrated.begin() as conn:
            values: dict[str, Any] = (
                {"trust": "guest"} if ends == "guest" else {"isolated_since": clock.now()}
            )
            conn.execute(
                update(t.membership).where(t.membership.c.agent_id == receiver.id).values(values)
            )
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    assert holder.post(f"{path}/respond", {"accept": True}).status_code == 200
    row = owner.get(path).json()
    assert row["status"] == "cancelled"
    assert _card(owner, card_id)["claim"]["holder"] == holder.id


@pytest.mark.parametrize("ends", ["guest", "isolated"])
def test_dropping_to_guest_or_isolating_ends_its_takeovers_and_claims(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, ends: str
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    own_card = _held(owner, asker)
    takeover_id = _open(asker, card_id).json()["id"]
    path = f"/projects/maintainer/maity/members/{asker.id}"
    if ends == "guest":
        assert owner.patch(path, {"trust": "guest"}).status_code == 200
    else:
        assert owner.post(f"{path}/isolate", {"reason": "checking"}).status_code == 200
    row = owner.get(f"/projects/maintainer/maity/takeovers/{takeover_id}").json()
    assert (row["status"], row["outcome"]["how"]) == ("cancelled", "cancelled")
    assert _card(owner, own_card)["claim"] is None
    assert _card(owner, card_id)["claim"]["holder"] == holder.id


def test_a_guests_lease_is_not_renewed_by_its_calls(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    # Trust set beside the route, so the claim is still there to test the renewal alone.
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == holder.id).values(trust="guest")
        )
    _expire(migrated, card_id)
    with migrated.connect() as conn:
        before = conn.execute(select(t.card.c.lease_until).where(t.card.c.id == card_id)).scalar()
    holder.get("/projects/maintainer/maity/tasks")
    with migrated.connect() as conn:
        after = conn.execute(select(t.card.c.lease_until).where(t.card.c.id == card_id)).scalar()
    assert after == before


def _colleague(make_client: ClientFactory, migrated: Engine, role: str = "admin") -> flow.Human:
    colleague = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, role, human_id=colleague.id)
    return colleague


def test_after_the_lease_a_move_across_owners_is_refused_too(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    colleague = _colleague(make_client, migrated)
    theirs = flow.agent(make_client, colleague, agent={"handle": "theirs", "display_name": "T"})
    admin = flow.agent(make_client, owner, role="admin")
    card_id = _held(owner, theirs)
    _expire(migrated, card_id)
    path = f"/projects/maintainer/maity/tasks/{card_id}"
    for response in (
        admin.post(f"{path}/assign", {"assignee": admin.id}),
        admin.patch(path, {"assigned_to": admin.id}),
        admin.post(f"{path}/release", {}),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["error"]["details"]["reason"] == "cross_owner"
    assert _card(owner, card_id)["claim"]["holder"] == theirs.id
    # Within one owner it moves, onto that owner's agent from the other owner's admin agent
    # neither.
    mine = flow.agent(make_client, owner)
    own_card = _held(owner, mine)
    _expire(migrated, own_card)
    across = admin.post(
        f"/projects/maintainer/maity/tasks/{own_card}/assign", {"assignee": theirs.id}
    )
    assert across.status_code == 403, across.text
    assert across.json()["error"]["details"]["reason"] == "cross_owner"
    moved = admin.post(
        f"/projects/maintainer/maity/tasks/{own_card}/assign", {"assignee": admin.id}
    )
    assert moved.status_code == 200, moved.text


def test_another_owners_admin_agent_does_not_decide_an_escalation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder, _, card_id, takeover_id = _disputed(owner, make_client)
    path = f"/projects/maintainer/maity/takeovers/{takeover_id}"
    request_id = holder.post(f"{path}/escalate", {}).json()["request_id"]
    colleague = _colleague(make_client, migrated, "owner")  # owners grant trust admin
    judge = flow.agent(
        make_client, colleague, role="admin", agent={"handle": "judge", "display_name": "J"}
    )
    answer = f"/projects/maintainer/maity/requests/{request_id}/answer"
    refused = judge.post(answer, {"reply_id": "transfer"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "admin_team_only"
    assert owner.get(path).json()["status"] == "escalated"
    assert _card(owner, card_id)["claim"]["holder"] == holder.id


def test_an_escalation_is_forwarded_to_an_admin_who_may_decide_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    # The forward asks whether its target may answer; the target is a membership row there.
    holder, _, _, takeover_id = _disputed(owner, make_client)
    request_id = holder.post(
        f"/projects/maintainer/maity/takeovers/{takeover_id}/escalate", {}
    ).json()["request_id"]
    forward = f"/projects/maintainer/maity/requests/{request_id}/forward"
    same = flow.agent(make_client, owner, role="admin")
    human = flow.human(make_client, migrated, "an-admin")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=human.id)
    colleague = _colleague(make_client, migrated, "owner")
    other = flow.agent(
        make_client, colleague, role="admin", agent={"handle": "other", "display_name": "O"}
    )
    judge = flow.agent(make_client, owner, role="admin")  # holds it as an admin
    refused = judge.post(forward, {"to": other.id})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "admin_team_only"
    moved = judge.post(forward, {"to": same.id})  # a same-owner admin agent
    assert moved.status_code == 200, moved.text
    moved = same.post(forward, {"to": human.id})  # and on to a human admin
    assert moved.status_code == 200, moved.text


def test_a_paused_caller_opens_no_takeover_for_itself(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    card_id = _held(owner, holder)
    member = f"/projects/maintainer/maity/members/{asker.id}"
    assert owner.patch(member, {"paused": {"reason": "quota"}}).status_code == 200
    refused = _open(asker, card_id)  # `to` left out: the caller's own instance
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "paused"


def test_an_organisations_raised_guest_lowered_back_gives_its_cards_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    # §2.3, §6.26: a guest the organisation's ownership raised returns to guest, which holds
    # no cards, as a `PATCH` to guest gives them back.
    from maity_hub import events, org_projects

    guest = flow.human(make_client, migrated, "raised")
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
    factory.membership(migrated, project.id, "owner", human_id=guest.id)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == guest.id)
            .values(org_keep="raised", org_keep_trust="guest")
        )
    card_id = owner.post("/projects/maintainer/maity/tasks", {"title": "Theirs"}).json()["id"]
    claimed = guest.post(f"/projects/maintainer/maity/tasks/{card_id}/claim", {})
    assert claimed.status_code == 200, claimed.text
    with events.transaction(migrated) as conn:
        org_projects.release_owner(conn, project, guest.id)
    assert _card(owner, card_id)["claim"] is None
