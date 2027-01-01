"""docs/api.md §6.12 stage 2: cover by a substitute, the return, and the coordinator gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import availability, clock
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_tasks import task


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


def z(moment: datetime) -> str:
    return clock.rfc3339(moment)


def events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def policy(owner: flow.Human, member_id: str, **body: Any) -> None:
    response = owner.patch(
        f"/projects/maintainer/maity/members/{member_id}", {"availability_policy": body}
    )
    assert response.status_code == 200, response.text


def card_of(who: Any, card_id: str) -> dict[str, Any]:
    found: dict[str, Any] = who.get(f"/projects/maintainer/maity/tasks/{card_id}").json()
    return found


def ask(who: Any, to: str, klass: str = "decision") -> dict[str, Any]:
    body: dict[str, Any] = {"class": klass, "title": f"A {klass}", "to": to}
    response = who.post("/projects/maintainer/maity/requests", body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def limit(agent: flow.Agent, until: datetime) -> None:
    response = agent.post("/me/limit", {"until": z(until)})
    assert response.status_code == 200, response.text


# --- cover and return ---------------------------------------------------------------------------


def test_a_substitute_takes_the_work_and_gives_back_what_it_did_not_touch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner, reports_to=owner.id)
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (covered, sub, asker):
        agent.resume()
    held, assigned, other = task(owner), task(owner), task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{held['id']}/claim", {})
    owner.post(
        f"/projects/maintainer/maity/tasks/{assigned['id']}/assign", {"assignee": covered.id}
    )
    request = ask(asker, covered.id)
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)

    limit(covered, now[0] + timedelta(hours=2))
    changed = events(migrated, "member_availability_changed")[-1]
    assert changed.payload["cover"] == "substitute"
    [started] = events(migrated, "cover_started")
    assert changed.seq < started.seq  # the outage is announced first, then the cover
    assert {**started.payload, "tasks": sorted(started.payload["tasks"])} == {
        "member_id": covered.id,
        "substitute_id": sub.id,
        "tasks": sorted([held["id"], assigned["id"]]),
        "requests": [request["id"]],
        "duties": [],
        "left": [],
    }
    assert started.audience == [
        f"member:{covered.id}",
        f"member:{sub.id}",
        f"member:{owner.id}",
        "trust:admin",
    ]
    assert [e.payload["reason"] for e in events(migrated, "task_assigned")][-2:] == [
        "cover",
        "cover",
    ]
    moved = card_of(owner, held["id"])
    assert moved["claim"]["holder"] == sub.id
    assert moved["cover"] == {"for": covered.id, "by": sub.id, "since": z(now[0])}
    assert card_of(owner, assigned["id"])["assigned_to"] == sub.id
    assert card_of(owner, other["id"])["cover"] is None
    covered_view = owner.get(f"/projects/maintainer/maity/members/{covered.id}").json()
    assert covered_view["covered_by"] == {"member_id": sub.id, "since": z(now[0])}
    assert owner.get(f"/projects/maintainer/maity/members/{sub.id}").json()["covering"] == [
        {"member_id": covered.id, "since": z(now[0])}
    ]
    inbox = sub.get("/projects/maintainer/maity/requests?to=me").json()["items"]
    assert [r["id"] for r in inbox] == [request["id"]]
    assert inbox[0]["cover"] == {"for": covered.id, "by": sub.id, "since": z(now[0])}
    assert sub.resume().json()["membership"]["covering"] == [
        {"member_id": covered.id, "since": z(now[0])}
    ]

    # The substitute works on one card, and the member comes back.
    sub.post(
        f"/projects/maintainer/maity/tasks/{held['id']}/checkpoint",
        {"last_step": "a", "next_step": "b"},
    )
    now[0] += timedelta(minutes=30)
    covered.resume()
    [ended] = events(migrated, "cover_ended")
    assert ended.payload["kept"] == [held["id"]]
    assert sorted(ended.payload["returned"]) == sorted([assigned["id"], request["id"]])
    assert card_of(owner, held["id"])["claim"]["holder"] == sub.id  # touched: stays
    back = card_of(owner, assigned["id"])
    assert back["assigned_to"] == covered.id and back["cover"] is None
    assert (
        owner.get(f"/projects/maintainer/maity/members/{covered.id}").json()["covered_by"] is None
    )
    assert sub.get("/projects/maintainer/maity/requests?to=me").json()["items"] == []


def wait_on(who: Any, card_id: str, to: str) -> dict[str, Any]:
    body = {"class": "decision", "title": "May I?", "to": to, "task_id": card_id}
    response = who.post("/projects/maintainer/maity/requests", {**body, "while_open": "wait"})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def blocked(owner: flow.Human, card_id: str) -> tuple[str, str | None]:
    card = card_of(owner, card_id)
    return card["status"], card["blocked_by_request"]


def test_a_wait_the_substitute_filed_before_the_cover_keeps_no_block(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    """The cover's move is a change of holder: `claim.since` becomes the move, so a wait the
    substitute filed before it, which blocked nothing, holds no later block (§6.12, §7)."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    held = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{held['id']}/claim", {})
    now[0] += timedelta(seconds=1)
    early = wait_on(sub, held["id"], owner.id)
    assert blocked(owner, held["id"]) == ("in_progress", None)  # not the holder: no block
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    now[0] += timedelta(seconds=1)
    limit(covered, now[0] + timedelta(hours=2))
    moved = card_of(owner, held["id"])
    assert moved["claim"]["holder"] == sub.id and moved["claim"]["since"] == z(now[0])
    now[0] += timedelta(seconds=1)
    later = wait_on(sub, held["id"], owner.id)
    assert blocked(owner, held["id"]) == ("blocked", later["id"])
    answered = owner.post(
        f"/projects/maintainer/maity/requests/{later['id']}/answer", {"text": "yes"}
    )
    assert answered.status_code == 200, answered.text
    assert blocked(owner, held["id"]) == ("in_progress", None)
    assert owner.get(f"/projects/maintainer/maity/requests/{early['id']}").json()["status"] == (
        "open"
    )


def test_a_wait_the_member_filed_during_its_cover_keeps_no_block_after_the_return(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    """The return is a change of holder too: a wait the covered member filed while the
    substitute held the card holds no block once the card is back (§6.12, §7)."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    held = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{held['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    now[0] += timedelta(seconds=1)
    limit(covered, now[0] + timedelta(hours=2))
    assert card_of(owner, held["id"])["claim"]["holder"] == sub.id
    now[0] += timedelta(seconds=1)
    early = wait_on(covered, held["id"], owner.id)
    assert blocked(owner, held["id"]) == ("in_progress", None)  # not the holder: no block
    now[0] += timedelta(minutes=30)
    covered.resume()  # back: the untouched claim returns
    back = card_of(owner, held["id"])
    assert back["claim"]["holder"] == covered.id and back["claim"]["since"] == z(now[0])
    now[0] += timedelta(seconds=1)
    later = wait_on(covered, held["id"], owner.id)
    assert blocked(owner, held["id"]) == ("blocked", later["id"])
    answered = owner.post(
        f"/projects/maintainer/maity/requests/{later['id']}/answer", {"text": "yes"}
    )
    assert answered.status_code == 200, answered.text
    assert blocked(owner, held["id"]) == ("in_progress", None)
    assert owner.get(f"/projects/maintainer/maity/requests/{early['id']}").json()["status"] == (
        "open"
    )


def test_a_substitute_answers_on_the_covered_members_behalf(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (covered, sub, asker):
        agent.resume()
    request = ask(asker, covered.id)
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    answered = sub.post(
        f"/projects/maintainer/maity/requests/{request['id']}/answer",
        {"text": "yes, from the stand-in"},
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["answer"]["by"] == sub.id
    assert answered.json()["answer"]["on_behalf_of"] == covered.id
    # Answered, the request still carries `cover` until the return, but the substitute
    # holds nothing of the covered member any more: it covers nobody (§6.12).
    view = owner.get(f"/projects/maintainer/maity/members/{sub.id}").json()
    assert view["covering"] == []


def test_cover_never_hands_over_what_the_entry_may_not_take(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner, role="admin")  # a consent may go to it
    reviewer = flow.agent(make_client, owner, role="reviewer")
    member = flow.agent(make_client, owner)
    for agent in (covered, reviewer, member):
        agent.resume()
    in_review = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{in_review['id']}/claim", {})
    covered.post(
        f"/projects/maintainer/maity/tasks/{in_review['id']}/report",
        {"summary": "done", "code": False, "pr_status": "none"},
    )
    own_question = ask(reviewer, covered.id)  # the reviewer's own question
    consent = ask(member, covered.id, klass="consent")  # needs requests:answer
    policy(
        owner,
        covered.id,
        on_unavailable="substitute",
        substitutes=[reviewer.id, member.id],
        grace_minutes=0,
    )
    limit(covered, now[0] + timedelta(hours=1))
    started = {e.payload["substitute_id"]: e.payload for e in events(migrated, "cover_started")}
    # The review goes to the one without done authority; the reviewer's own question
    # to the next entry; the consent to nobody: neither holds requests:answer.
    assert started[member.id]["tasks"] == [in_review["id"]]
    assert started[member.id]["requests"] == [own_question["id"]]
    assert started[member.id]["left"] == [consent["id"]]
    assert reviewer.id not in started  # it took nothing: no cover_started for it


def test_a_humans_owner_decisions_and_consents_wait_for_a_human(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (sub, asker):
        agent.resume()
    decision = ask(asker, owner.id)
    to_owner = ask(asker, "owner")
    policy(owner, owner.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    response = owner.post("/me/limit", {"until": z(now[0] + timedelta(hours=3))})
    assert response.status_code == 200, response.text
    [started] = events(migrated, "cover_started")
    assert started.payload["requests"] == []  # every request to the owner is an owner decision
    assert sorted(started.payload["left"]) == sorted([decision["id"], to_owner["id"]])


def test_the_policy_acts_only_after_the_grace_and_never_for_a_limit_within_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    short = flow.agent(make_client, owner)
    long = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (short, long, sub):
        agent.resume()
    for member in (short, long):
        policy(
            owner, member.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=15
        )
    limit(short, now[0] + timedelta(minutes=10))
    limit(long, now[0] + timedelta(hours=2))
    assert events(migrated, "cover_started") == []
    assert events(migrated, "member_availability_changed")[-1].payload["cover"] is None
    sub.get("/me")  # keeps the substitute present
    now[0] += timedelta(minutes=16)
    sub.get("/me")
    availability.sweep(migrated)
    started = events(migrated, "cover_started")
    assert [e.payload["member_id"] for e in started] == [long.id]


def test_with_nobody_available_the_cover_waits_and_tries_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)  # never resumed: offline
    covered.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    assert events(migrated, "member_availability_changed")[-1].payload["cover"] == "none_available"
    assert events(migrated, "cover_started") == []
    sub.resume()
    availability.sweep(migrated)
    [started] = events(migrated, "cover_started")
    assert started.payload["tasks"] == [card["id"]]


def test_the_wait_policy_moves_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    policy(owner, agent.id, grace_minutes=0)
    limit(agent, now[0] + timedelta(hours=1))
    assert events(migrated, "member_availability_changed")[-1].payload["cover"] == "wait"
    assert events(migrated, "cover_started") == []


def test_area_routing_sends_a_new_card_to_the_substitute(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    routed = task(owner, area="hub/")
    assert routed["assigned_to"] == sub.id
    assert routed["cover"] == {"for": covered.id, "by": sub.id, "since": z(now[0])}
    covered.resume()  # back: an untouched routed card returns as well
    assert card_of(owner, routed["id"])["assigned_to"] == covered.id


# --- the coordinator gate -----------------------------------------------------------------------


def test_agents_make_no_new_assignments_while_the_coordinator_is_out(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    lead = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    stand_in = flow.agent(make_client, owner, role="admin")
    worker = flow.agent(make_client, owner)
    for agent in (lead, admin, stand_in, worker):
        agent.resume()
    owner.patch("/projects/maintainer/maity", {"policy": {"coordinator": lead.id}, "reason": "t"})
    policy(owner, lead.id, grace_minutes=0)
    until = now[0] + timedelta(hours=3)
    limit(lead, until)
    card = task(owner)
    refused = admin.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": worker.id}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "coordinator_unavailable"
    assert refused.json()["error"]["details"] == {"coordinator": lead.id, "until": z(until)}
    on_behalf = admin.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/claim", {"holder": worker.id}
    )
    assert on_behalf.json()["error"]["code"] == "coordinator_unavailable"
    created = admin.post(
        "/projects/maintainer/maity/tasks", {"title": "A card", "assigned_to": worker.id}
    )
    assert created.status_code == 409, created.text
    assert created.json()["error"]["code"] == "coordinator_unavailable"
    patched = admin.patch(
        f"/projects/maintainer/maity/tasks/{card['id']}", {"assigned_to": worker.id}
    )
    assert patched.status_code == 409, patched.text
    assert patched.json()["error"]["code"] == "coordinator_unavailable"
    # The right comes first: an agent without it is refused as without, gate or not.
    unrighted = worker.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": worker.id}
    )
    assert unrighted.status_code == 403, unrighted.text
    # Work in progress goes on, and humans are not gated.
    assert (
        worker.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {}).status_code == 200
    )
    other = task(owner)
    assert (
        owner.post(
            f"/projects/maintainer/maity/tasks/{other['id']}/assign", {"assignee": worker.id}
        ).status_code
        == 200
    )
    # An available coordinator_substitute lifts the gate.
    owner.patch(
        "/projects/maintainer/maity",
        {"policy": {"coordinator_substitute": stand_in.id}, "reason": "t"},
    )
    third = task(owner)
    assert (
        admin.post(
            f"/projects/maintainer/maity/tasks/{third['id']}/assign", {"assignee": worker.id}
        ).status_code
        == 200
    )


def test_no_gate_without_a_coordinator_and_none_within_the_grace(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    worker = flow.agent(make_client, owner)
    for agent in (admin, worker):
        agent.resume()
    limit(admin, now[0] + timedelta(hours=1))  # the only agent admin, within its grace
    card = task(owner)
    assert (
        admin.post(
            f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": worker.id}
        ).status_code
        == 200
    )


# --- review of #285 -------------------------------------------------------------------------


def test_a_card_moved_on_to_a_third_member_is_never_taken_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    third = flow.agent(make_client, owner)
    for agent in (covered, sub, third):
        agent.resume()
    held, assigned = task(owner), task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{held['id']}/claim", {})
    owner.post(
        f"/projects/maintainer/maity/tasks/{assigned['id']}/assign", {"assignee": covered.id}
    )
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))

    def covering(who: flow.Agent) -> list[Any]:
        view = owner.get(f"/projects/maintainer/maity/members/{who.id}").json()
        return [c["member_id"] for c in view["covering"]]

    assert covering(sub) == [covered.id]
    # The substitute gives the held card back to the board and a third member claims it;
    # a human hands the assigned one to the third member, who claims it too.
    assert sub.post(f"/projects/maintainer/maity/tasks/{held['id']}/release").status_code == 200
    assert third.post(f"/projects/maintainer/maity/tasks/{held['id']}/claim", {}).status_code == 200
    owner.post(f"/projects/maintainer/maity/tasks/{assigned['id']}/assign", {"assignee": third.id})
    assert (
        third.post(f"/projects/maintainer/maity/tasks/{assigned['id']}/claim", {}).status_code
        == 200
    )
    # The substitute holds nothing of the covered member any more: it covers nobody,
    # and the third member never became a substitute (§6.12 "holds").
    assert covering(sub) == [] and covering(third) == []
    covered.resume()
    for card in (held, assigned):
        shown = card_of(owner, card["id"])
        assert shown["claim"]["holder"] == third.id and shown["cover"] is None
    ended = events(migrated, "cover_ended")
    assert all(not e.payload["returned"] and not e.payload["kept"] for e in ended)


def test_a_substitute_who_could_not_answer_a_proposals_kind_is_skipped(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    from tests import factory

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    # A human member without members:admin: available, but no answerer of the kind.
    plain = flow.human(make_client, migrated, handle="plain")
    factory.membership(
        migrated, project_id, role="member", human_id=plain.id, last_seen_at=clock.now()
    )  # seen at the join, as every join writes it: a call within the minute writes nothing (§2.4)
    admin_human = flow.human(make_client, migrated, handle="admin")
    factory.membership(
        migrated, project_id, role="admin", human_id=admin_human.id, last_seen_at=clock.now()
    )
    lead = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    for agent in (lead, reviewer):
        agent.resume()
    # An admin agent's change of a reviewer waits for a human with members:admin.
    asked = lead.patch(f"/projects/maintainer/maity/members/{reviewer.id}", {"role": "coder"})
    assert asked.status_code == 202, asked.text
    policy(
        owner,
        owner.id,
        on_unavailable="substitute",
        substitutes=[plain.id, admin_human.id],
        grace_minutes=0,
    )
    for human in (plain, admin_human):
        human.get("/me")  # present: both could cover, by availability
    owner.post("/me/limit", {"until": z(now[0] + timedelta(hours=2))})
    started = {e.payload["substitute_id"]: e.payload for e in events(migrated, "cover_started")}
    assert started[admin_human.id]["requests"] == [asked.json()["id"]]
    assert plain.id not in started


# --- the rights of a substitute, on trust and role (§6.12, §2.3) ------------------------------


def test_an_entry_that_became_a_guest_a_proxy_or_an_expert_does_not_cover(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """The policy was valid when it was set; the walk checks every entry as it is now."""
    covered = flow.agent(make_client, owner)
    guest, proxy, expert, sub = (flow.agent(make_client, owner) for _ in range(4))
    for agent in (covered, guest, proxy, expert, sub):
        agent.resume()
    card = task(owner)
    owner.post(f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": covered.id})
    policy(
        owner,
        covered.id,
        on_unavailable="substitute",
        substitutes=[guest.id, proxy.id, expert.id, sub.id],
        grace_minutes=0,
    )
    with migrated.begin() as conn:
        for agent, values in (
            (guest, {"trust": "guest"}),
            (proxy, {"role": "proxy", "role_base": "proxy"}),
            (expert, {"role": "expert", "role_base": "expert"}),  # takes no cards (§2.3)
        ):
            conn.execute(
                update(t.membership).where(t.membership.c.agent_id == agent.id).values(**values)
            )
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert started.payload["substitute_id"] == sub.id
    assert started.payload["tasks"] == [card["id"]]


def test_a_card_with_an_open_takeover_stays_with_the_covered_member(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """The takeover's `from` is not rewritten under it (§6.12, §6.19)."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (covered, sub, asker):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    opened = asker.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/takeover", {"reason": "silent for hours"}
    )
    assert opened.status_code == 201, opened.text
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert started.payload["tasks"] == [] and started.payload["left"] == [card["id"]]
    assert card_of(owner, card["id"])["claim"]["holder"] == covered.id


def test_a_request_to_trust_owner_is_an_owner_decision(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (sub, asker):
        agent.resume()
    to_token = ask(asker, "trust:owner")
    policy(owner, owner.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    owner.post("/me/limit", {"until": z(now[0] + timedelta(hours=3))})
    [started] = events(migrated, "cover_started")
    assert started.payload["requests"] == [] and started.payload["left"] == [to_token["id"]]


def test_an_agents_new_takeover_waits_for_the_coordinator(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    """A takeover moves a card on an agent's initiative, as `assign` does (§6.12, §6.19)."""
    lead = flow.agent(make_client, owner)
    holder = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (lead, holder, asker):
        agent.resume()
    owner.patch("/projects/maintainer/maity", {"policy": {"coordinator": lead.id}, "reason": "t"})
    policy(owner, lead.id, grace_minutes=0)
    limit(lead, now[0] + timedelta(hours=3))
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    refused = asker.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/takeover", {"reason": "silent for hours"}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "coordinator_unavailable"


def test_an_assignment_claimed_by_a_third_member_is_not_taken_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """Still assigned to the substitute, but claimed by someone else: the return leaves the
    claim alone."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    third = flow.agent(make_client, owner)
    for agent in (covered, sub, third):
        agent.resume()
    assigned = task(owner)
    owner.post(
        f"/projects/maintainer/maity/tasks/{assigned['id']}/assign", {"assignee": covered.id}
    )
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    assert card_of(owner, assigned["id"])["assigned_to"] == sub.id
    on_behalf = owner.post(
        f"/projects/maintainer/maity/tasks/{assigned['id']}/claim", {"holder": third.id}
    )
    assert on_behalf.status_code == 200, on_behalf.text
    covered.resume()
    shown = card_of(owner, assigned["id"])
    assert shown["claim"]["holder"] == third.id and shown["cover"] is None
    assert shown["assigned_to"] != covered.id


def test_a_forwarded_request_is_not_in_the_cover_set(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """After a forward the request is its holder's (§7), not the addressee's to hand on."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (covered, sub, asker):
        agent.resume()
    admin = flow.agent(make_client, owner, role="admin")
    admin.resume()
    request = ask(asker, covered.id)
    forwarded = covered.post(
        f"/projects/maintainer/maity/requests/{request['id']}/forward", {"to": admin.id}
    )
    assert forwarded.status_code == 200, forwarded.text
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert request["id"] not in started.payload["requests"] + started.payload["left"]


def test_a_returned_assignment_gets_its_instance_by_the_teams_distribution(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """Under `round_robin` a returned card is not left without an instance (§6.18)."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    team = owner.patch(
        f"/projects/maintainer/maity/members/{covered.id}",
        {"team": {"distribution": "round_robin"}},
    )
    assert team.status_code == 200, team.text
    card = task(owner)
    owner.post(f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": covered.id})
    before = card_of(owner, card["id"])["assigned_instance"]
    assert before is not None
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    assert card_of(owner, card["id"])["assigned_to"] == sub.id
    covered.resume()
    back = card_of(owner, card["id"])
    assert back["assigned_to"] == covered.id and back["assigned_instance"] == before


def test_trust_admin_expands_at_its_place_in_the_cover_order_by_handle(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`trust:admin` stands for the admin agents at its own position in `substitutes`,
    ordered by `handle` (§6.12), never only as a fallback after the named members."""
    from maity_hub import cover

    covered, named, plain = (flow.agent(make_client, owner) for _ in range(3))
    admins = [flow.agent(make_client, owner) for _ in range(3)]
    for agent in (covered, named, plain, *admins):
        agent.resume()
    policy(
        owner,
        covered.id,
        on_unavailable="substitute",
        substitutes=["trust:admin", named.id],
        grace_minutes=0,
    )
    with migrated.begin() as conn:
        for agent in admins:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent.id)
                .values(trust="admin", role="coder", role_base="coder")
            )
        project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
        row = conn.execute(select(t.membership).where(t.membership.c.agent_id == covered.id)).one()
        handles = dict(conn.execute(select(t.agent_profile.c.id, t.agent_profile.c.handle)).all())
        order = [m.agent_id for m in cover.cover_order(conn, project, row)]
    by_handle = sorted((a.id for a in admins), key=lambda agent_id: handles[agent_id])
    assert order == [*by_handle, named.id]  # the admins first, where the policy put them


def test_every_substitute_of_a_run_lists_whom_it_covers(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """`covering` comes from the items each member holds as cover: the second entry,
    which took what the first could not, lists the covered member too."""
    covered = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    member = flow.agent(make_client, owner)
    for agent in (covered, reviewer, member):
        agent.resume()
    in_review = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{in_review['id']}/claim", {})
    covered.post(
        f"/projects/maintainer/maity/tasks/{in_review['id']}/report",
        {"summary": "done", "code": False, "pr_status": "none"},
    )
    plain = task(owner)
    owner.post(f"/projects/maintainer/maity/tasks/{plain['id']}/assign", {"assignee": covered.id})
    policy(
        owner,
        covered.id,
        on_unavailable="substitute",
        substitutes=[reviewer.id, member.id],
        grace_minutes=0,
    )
    limit(covered, now[0] + timedelta(hours=1))
    started = {e.payload["substitute_id"]: e.payload for e in events(migrated, "cover_started")}
    assert started[reviewer.id]["tasks"] == [plain["id"]]
    assert started[member.id]["tasks"] == [in_review["id"]]  # the reviewer may not take it
    for sub in (reviewer, member):
        view = owner.get(f"/projects/maintainer/maity/members/{sub.id}").json()
        assert [c["member_id"] for c in view["covering"]] == [covered.id]
        packet = sub.resume().json()
        assert [c["member_id"] for c in packet["membership"]["covering"]] == [covered.id]
    covered.resume()  # back: the run ends, nobody covers anyone
    for sub in (reviewer, member):
        assert owner.get(f"/projects/maintainer/maity/members/{sub.id}").json()["covering"] == []


def test_a_security_team_covers_for_the_role_it_is_built_on(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Picking a substitute counts a security team as its role (§2.3): `role:reviewer`
    takes the purple team as well, and `role:purple-team` still names it."""
    from maity_hub import cover

    covered, reviewer, purple, coder = (flow.agent(make_client, owner) for _ in range(4))
    for agent in (covered, reviewer, purple, coder):
        agent.resume()
    with migrated.begin() as conn:
        for agent, role in ((reviewer, "reviewer"), (purple, "purple-team"), (coder, "coder")):
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == agent.id)
                .values(role=role, role_base=role)
            )
    for substitutes, expected in (
        (["role:reviewer"], {reviewer.id, purple.id}),
        (["role:purple-team"], {purple.id}),
    ):
        policy(owner, covered.id, on_unavailable="substitute", substitutes=substitutes)
        with migrated.begin() as conn:
            project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
            row = conn.execute(
                select(t.membership).where(t.membership.c.agent_id == covered.id)
            ).one()
            handles = dict(
                conn.execute(select(t.agent_profile.c.id, t.agent_profile.c.handle)).all()
            )
            order = [m.agent_id for m in cover.cover_order(conn, project, row)]
        assert order == sorted(expected, key=lambda agent_id: handles[agent_id])


def test_a_covered_member_becomes_an_expert_only_after_its_cards_are_settled(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3 "The expert": a cover's end would give the cards back to the member, so the
    role change waits until no substitute holds a card for it."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert started.payload["tasks"] == [card["id"]]
    changed = owner.patch(f"/projects/maintainer/maity/members/{covered.id}", {"role": "expert"})
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["details"] == {"reason": "holds_cards"}


@pytest.mark.parametrize("settled", ["touched", "cancelled"])
def test_a_covered_member_whose_covered_cards_stay_with_the_substitute_may_become_an_expert(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    settled: str,
) -> None:
    """§2.3 "The expert" refuses only for cards the cover's end would give back. A card the
    substitute touched, or one closed since, stays with the substitute (§6.12, `cover.end`),
    so it is no card on the way to the member (tsk-7fb0aq64y2mp)."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert started.payload["tasks"] == [card["id"]]
    if settled == "touched":
        touched = sub.post(
            f"/projects/maintainer/maity/tasks/{card['id']}/checkpoint",
            {"last_step": "a", "next_step": "b"},
        )
        assert touched.status_code == 200, touched.text
    else:
        closed = owner.patch(
            f"/projects/maintainer/maity/tasks/{card['id']}", {"status": "cancelled"}
        )
        assert closed.status_code == 200, closed.text
    changed = owner.patch(f"/projects/maintainer/maity/members/{covered.id}", {"role": "expert"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["role"] == "expert"


def test_a_leftover_card_of_an_earlier_cover_does_not_hold_up_the_expert_role(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """The guard reads only the running cover's cards (`cover.since` = the member's
    `cover_since`), as `cover.end` returns only those: a card still marked from an earlier,
    ended cover would not come back with this one's end. Written past the API, since a
    cover's end clears its own marks."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    [started] = events(migrated, "cover_started")
    assert started.payload["tasks"] == [card["id"]]
    with migrated.begin() as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == card["id"])).one()
        earlier = {**row.cover, "since": z(now[0] - timedelta(days=1))}
        conn.execute(update(t.card).where(t.card.c.id == card["id"]).values(cover=earlier))
    changed = owner.patch(f"/projects/maintainer/maity/members/{covered.id}", {"role": "expert"})
    assert changed.status_code == 200, changed.text


def test_the_substitute_of_a_running_cover_does_not_become_an_expert(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3 "The expert", §6.12: while a cover runs, area routing hands the covered
    member's new cards to its substitute, so the substitute's role change waits until the
    cover ends."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    assert events(migrated, "cover_started")
    changed = owner.patch(f"/projects/maintainer/maity/members/{sub.id}", {"role": "expert"})
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["details"] == {"reason": "holds_cards"}
    covered.resume()  # back: the cover ends
    changed = owner.patch(f"/projects/maintainer/maity/members/{sub.id}", {"role": "expert"})
    assert changed.status_code == 200, changed.text
    assert task(owner, area="hub/")["assigned_to"] == covered.id


def test_area_routing_sends_no_card_to_a_substitute_that_became_an_expert(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3 "The expert", §6.12: `cover.routed` checks the substitute's role when it routes;
    written past the API here, as the role change itself waits for the cover to end. The
    card goes to the covered member, as without cover."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    assert events(migrated, "cover_started")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == sub.id)
            .values(role="expert", role_base="expert")
        )
    routed = task(owner, area="hub/")
    assert routed["assigned_to"] == covered.id
    assert routed["cover"] is None


def test_area_routing_sends_no_card_to_a_substitute_that_became_a_steward(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3 "The steward", §6.12: a steward is never a card's routed owner. The role change
    to steward waits for no cover, so `cover.routed` checks it: the card goes to the covered
    member, as without cover (A2648 P3-1)."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    assert events(migrated, "cover_started")
    changed = owner.patch(f"/projects/maintainer/maity/members/{sub.id}", {"role": "steward"})
    assert changed.status_code == 200, changed.text
    routed = task(owner, area="hub/")
    assert routed["assigned_to"] == covered.id
    assert routed["cover"] is None


def test_a_covered_claim_does_not_go_back_to_a_member_that_became_an_expert(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3 "The expert": the return checks the member's role when it writes; written past
    the API here, as the role change itself waits for the cover to end."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == covered.id)
            .values(role="expert", role_base="expert")
        )
    now[0] += timedelta(minutes=30)
    covered.resume()
    [ended] = events(migrated, "cover_ended")
    assert ended.payload["kept"] == [card["id"]] and ended.payload["returned"] == []
    assert card_of(owner, card["id"])["claim"]["holder"] == sub.id


def test_a_covered_claim_does_not_go_back_to_a_member_that_became_a_guest(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§2.3: as for an expert, the return checks the member when it writes; the trust is
    written past the API, as its own route would release the claim first."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == covered.id).values(trust="guest")
        )
    now[0] += timedelta(minutes=30)
    covered.resume()
    [ended] = events(migrated, "cover_ended")
    assert ended.payload["kept"] == [card["id"]] and ended.payload["returned"] == []
    assert card_of(owner, card["id"])["claim"]["holder"] == sub.id


# --- substitute and return target, checked again at use (§6.12) ------------------------------


@pytest.mark.parametrize("change", ["guest", "proxy", "isolated", "dropped"])
def test_area_routing_sends_no_card_to_a_substitute_that_is_no_valid_target_any_more(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
    change: str,
) -> None:
    """While a cover runs, `cover.routed` asks the rules the cover started with again at
    each new card: a substitute lowered to `guest`, made a `proxy`, isolated, or no longer
    named by the policy gets none, through the routes that make those changes during the
    running cover. The card goes to the covered member, as without cover."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)  # never resumed: offline
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    assert events(migrated, "cover_started")
    assert task(owner, area="hub/")["assigned_to"] == sub.id  # valid: the substitute's
    base = f"/projects/maintainer/maity/members/{sub.id}"
    if change == "guest":
        changed = owner.patch(base, {"trust": "guest"})
    elif change == "proxy":
        changed = owner.patch(base, {"trust": "admin", "role": "proxy"})
    elif change == "isolated":
        changed = owner.post(f"{base}/isolate", {"reason": "a test"})
    else:
        changed = owner.patch(
            f"/projects/maintainer/maity/members/{covered.id}",
            {"availability_policy": {"substitutes": [other.id]}},
        )
    assert changed.status_code == 200, changed.text
    routed = task(owner, area="hub/")
    assert routed["assigned_to"] == covered.id
    assert routed["cover"] is None


def test_area_routing_keeps_the_substitute_through_a_role_change_that_leaves_it_valid(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """The check is the start's rules, not "no change at all": a substitute named by id
    that becomes a reviewer still covers."""
    covered = flow.agent(make_client, owner, areas=["hub/"])
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    changed = owner.patch(f"/projects/maintainer/maity/members/{sub.id}", {"role": "reviewer"})
    assert changed.status_code == 200, changed.text
    routed = task(owner, area="hub/")
    assert routed["assigned_to"] == sub.id
    assert routed["cover"] == {"for": covered.id, "by": sub.id, "since": z(now[0])}


def test_a_covered_claim_goes_back_to_a_member_whose_new_role_still_takes_cards(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """The return asks `cover.takes_cards` of the member as it is then: a role change
    during the cover to one that holds cards (a steward) gives the claim back, while one
    that takes none (the tests above: an expert, a guest) leaves it with the substitute."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    for agent in (covered, sub):
        agent.resume()
    card = task(owner)
    covered.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=2))
    assert card_of(owner, card["id"])["claim"]["holder"] == sub.id
    changed = owner.patch(f"/projects/maintainer/maity/members/{covered.id}", {"role": "steward"})
    assert changed.status_code == 200, changed.text
    now[0] += timedelta(minutes=30)
    covered.resume()
    [ended] = events(migrated, "cover_ended")
    assert ended.payload["returned"] == [card["id"]] and ended.payload["kept"] == []
    assert card_of(owner, card["id"])["claim"]["holder"] == covered.id


def test_a_request_moves_only_to_a_substitute_that_may_answer_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """A transfer's consent is answered by its receiver alone (`project_names`): a human
    admin substitute holds `requests:answer` but would answer it `403 not_the_receiver`, so
    the cover leaves it with the covered owner (`left`) instead of moving it."""
    from tests import factory

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    anna = flow.human(make_client, migrated, "anna")
    factory.membership(migrated, project_id, "owner", human_id=anna.id, last_seen_at=clock.now())
    admin_human = flow.human(make_client, migrated, handle="adm")
    factory.membership(
        migrated, project_id, role="admin", human_id=admin_human.id, last_seen_at=clock.now()
    )
    asker = flow.agent(make_client, owner)
    asker.resume()
    plain = ask(asker, anna.id)  # a decision the admin may answer for anna
    filed = owner.post("/projects/maintainer/maity/transfer", {"to": anna.id})
    assert filed.status_code == 202, filed.text
    consent = filed.json()
    policy(
        owner, anna.id, on_unavailable="substitute", substitutes=[admin_human.id], grace_minutes=0
    )
    admin_human.get("/me")  # present
    limited = anna.post("/me/limit", {"until": z(now[0] + timedelta(hours=2))})
    assert limited.status_code == 200, limited.text
    [started] = events(migrated, "cover_started")
    assert started.payload["substitute_id"] == admin_human.id
    assert started.payload["requests"] == [plain["id"]]
    assert started.payload["left"] == [consent["id"]]
    shown = owner.get(f"/projects/maintainer/maity/requests/{consent['id']}").json()
    assert shown["cover"] is None
