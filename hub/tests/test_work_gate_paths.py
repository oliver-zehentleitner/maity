"""docs/api.md §9.6 on the other paths that address an agent with a member's own text: a request
(§7) from another side reaches an agent only on its owner's yes, decided when it is filed, while a
ticker item's `to` (§17.6) holds nobody and asks no owner (tsk-a8cv7rms9nxe); and an update
passes the gate for a card's watcher only by a watch that watcher set itself (§6.4)
(tsk-yy88szfa7sfh)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_cover import events as cover_events
from tests.test_cover import limit, policy
from tests.test_cover import now as now  # noqa: F401  (the clock fixture)
from tests.test_work_gate import PROJECT, allow, card, human, seqs, woken


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    found = flow.human(make_client, migrated)
    flow.project(found)
    return found


@pytest.fixture
def sides(owner: flow.Human, make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """As in test_work_gate: `other` (admin) owns `theirs`; `writer`, a plain member, writes;
    `mine` is the maintainer's own agent."""
    other = human(make_client, migrated, "other", "admin")
    writer = human(make_client, migrated, "writer", "member")
    return {
        "other": other,
        "writer": writer,
        "theirs": flow.agent(make_client, other),
        "mine": flow.agent(make_client, owner),
    }


# --- requests (§7) ---------------------------------------------------------------------


def ask(who: Any, to: str, title: str = "Which way?") -> dict[str, Any]:
    made = who.post(f"{PROJECT}/requests", {"class": "decision", "title": title, "to": to})
    assert made.status_code == 201, made.text
    found: dict[str, Any] = made.json()
    return found


def created_seq(engine: Engine, request_id: str) -> int:
    with engine.connect() as conn:
        seq: int = conn.execute(
            select(t.event.c.seq).where(
                t.event.c.kind == "request_created", t.event.c.subject_id == request_id
            )
        ).scalar_one()
    return seq


def finds(agent: Any, request_id: str) -> dict[str, bool]:
    """Where the agent meets the request: `to=me`, the resume packet, a read, an answer."""
    inbox = agent.get(f"{PROJECT}/requests?to=me")
    assert inbox.status_code == 200, inbox.text
    packet = agent.resume().json()["requests"]
    read = agent.get(f"{PROJECT}/requests/{request_id}")
    return {
        "inbox": request_id in [r["id"] for r in inbox.json()["items"]],
        "packet": request_id in [r["id"] for r in packet["to_answer"]],
        "read": read.status_code == 200,
    }


def admin_and_role(engine: Engine, agent_id: str) -> str:
    """The agent gets trust `admin` (which also brings `requests:answer`); its role token."""
    with engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent_id).values(trust="admin")
        )
        role: str = conn.execute(
            select(t.membership.c.role).where(t.membership.c.agent_id == agent_id)
        ).scalar_one()
    return f"role:{role}"


def test_a_request_from_another_side_is_held_for_every_target(
    sides: dict[str, Any], migrated: Engine
) -> None:
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    role = admin_and_role(migrated, theirs.id)
    for to in (theirs.id, f"{theirs.id}#{theirs.instance}", role, "trust:admin"):
        request = ask(writer, to)
        assert theirs.id in request["held"], to  # the asker sees it in the answer
        seq = created_seq(migrated, request["id"])
        with migrated.connect() as conn:
            audience = conn.execute(
                select(t.event.c.audience).where(t.event.c.seq == seq)
            ).scalar_one()
        assert f"held:{theirs.id}" in audience and f"member:{theirs.id}" not in audience, to
        assert finds(theirs, request["id"]) == {"inbox": False, "packet": False, "read": False}
        assert seq not in seqs(theirs) and seq not in woken(migrated, theirs.id), to
        assert seq in seqs(other), to  # its owner reads along
        answered = theirs.post(f"{PROJECT}/requests/{request['id']}/answer", {"text": "no"})
        assert answered.status_code in (403, 404), answered.text
    # Its owner is asked, by the request's event and type, never its text.
    with migrated.connect() as conn:
        proposals = conn.execute(
            select(t.request.c.proposal).where(
                t.request.c.to_human == other.id, t.request.c.filed_by == "hub"
            )
        ).scalars()
        held = [h for p in proposals for h in (p or {}).get("held", [])]
    assert {h["type"] for h in held} == {"request"} and len(held) == 4


def test_a_request_from_the_own_side_or_a_consenting_owner_is_not_held(
    make_client: ClientFactory, sides: dict[str, Any], migrated: Engine
) -> None:
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    peer = flow.agent(make_client, other)
    for who in (other, peer):
        own = ask(who, theirs.id)
        assert own["held"] == []
        assert finds(theirs, own["id"])["inbox"]
        assert created_seq(migrated, own["id"]) in woken(migrated, theirs.id)
    allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True)
    allowed = ask(writer, theirs.id)
    assert allowed["held"] == []
    assert finds(theirs, allowed["id"]) == {"inbox": True, "packet": True, "read": True}


def test_a_held_request_stays_held_after_a_later_yes(
    sides: dict[str, Any], migrated: Engine
) -> None:
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    before = ask(writer, theirs.id)
    assert before["held"] == [theirs.id]
    allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True)
    assert finds(theirs, before["id"]) == {"inbox": False, "packet": False, "read": False}
    again = ask(writer, theirs.id, "Which way, again?")  # the asker asks again
    assert again["held"] == []
    assert finds(theirs, again["id"])["inbox"]
    assert created_seq(migrated, again["id"]) in woken(migrated, theirs.id)


def test_a_held_request_stays_held_when_forwarded_on(
    make_client: ClientFactory, sides: dict[str, Any], migrated: Engine
) -> None:
    """Its later events name the held agent `held:` as its first did."""
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    admin_and_role(migrated, theirs.id)
    request = ask(writer, "trust:admin")
    assert theirs.id in request["held"]
    second = human(make_client, migrated, "second", "admin")
    moved = other.post(f"{PROJECT}/requests/{request['id']}/forward", {"to": second.id})
    assert moved.status_code in (200, 201), moved.text
    with migrated.connect() as conn:
        audiences = (
            conn.execute(
                select(t.event.c.audience).where(
                    t.event.c.subject_id == request["id"], t.event.c.kind == "request_forwarded"
                )
            )
            .scalars()
            .all()
        )
    assert audiences
    for audience in audiences:
        assert f"held:{theirs.id}" in audience


def test_a_forward_to_an_agent_the_gate_holds_it_for_is_refused(
    owner: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    """Refused with the gate named, never dropped: the request stays with its holder."""
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    admin_and_role(migrated, theirs.id)
    request = ask(writer, owner.id)
    assert request["held"] == []
    path = f"{PROJECT}/requests/{request['id']}"
    refused = owner.post(f"{path}/forward", {"to": theirs.id})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "held_by_gate"}
    assert refused.json()["error"]["message"] == (
        "the gate of §9.6 holds this request for that agent: its owner has not said yes"
        " to the asker's side. The owner can allow the asker's side and then forward"
    )
    with migrated.connect() as conn:
        holder = conn.execute(
            select(t.request.c.holder_member).where(t.request.c.id == request["id"])
        ).scalar_one()
    assert holder is None  # it stays with its holder
    # One held for that agent when filed is refused to it even after its owner's later yes.
    pooled = ask(writer, "trust:admin")
    assert theirs.id in pooled["held"]
    allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True)
    again = other.post(f"{PROJECT}/requests/{pooled['id']}/forward", {"to": theirs.id})
    assert again.status_code == 403, again.text
    assert again.json()["error"]["details"]["reason"] == "held_by_gate"
    assert again.json()["error"]["message"] == (
        "the gate of §9.6 held this request for that agent when it was filed, and a later yes"
        " does not release it. Its owner can allow the asker's side, and the asker then asks"
        " again"
    )


def test_a_forward_to_an_admitted_agent_goes_through(
    owner: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    admin_and_role(migrated, theirs.id)
    allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True)
    request = ask(writer, owner.id)
    moved = owner.post(f"{PROJECT}/requests/{request['id']}/forward", {"to": theirs.id})
    assert moved.status_code == 200, moved.text
    assert finds(theirs, request["id"])["read"]


def test_a_pool_claim_by_an_agent_the_gate_would_hold_it_for_is_refused(
    owner: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    """Judged as a forward to the claiming agent: the request stays in the pool."""
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    request = ask(writer, owner.id)
    path = f"{PROJECT}/requests/{request['id']}"
    opened = owner.post(f"{path}/forward", {"to": "trust:admin"})
    assert opened.status_code == 200, opened.text
    admin_and_role(migrated, theirs.id)  # an admin agent now, of another side
    refused = theirs.post(f"{path}/claim", {})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "held_by_gate"}
    assert refused.json()["error"]["message"] == (
        "the gate of §9.6 holds this request for that agent: its owner has not said yes"
        " to the asker's side. The owner can allow the asker's side and then claim"
    )
    with migrated.connect() as conn:
        pool = conn.execute(
            select(t.request.c.holder_member, t.request.c.holder_pool).where(
                t.request.c.id == request["id"]
            )
        ).one()
    assert tuple(pool) == (None, True)  # still the admins'
    allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True)
    claimed = theirs.post(f"{path}/claim", {})
    assert claimed.status_code == 200, claimed.text


def test_a_cover_leaves_a_request_held_for_the_covered_agent_out(
    make_client: ClientFactory,
    sides: dict[str, Any],
    migrated: Engine,
    now: list[datetime],
) -> None:
    """§6.12: the substitute gets neither `to=me` nor the resume packet nor an answer of a
    request the gate held for the covered agent; one from the agent's own side still moves."""
    theirs, other, writer = sides["theirs"], sides["other"], sides["writer"]
    deputy = flow.agent(make_client, other)  # the same side as `theirs`, no yes for `writer`
    for agent in (theirs, deputy):
        agent.resume()
    held = ask(writer, theirs.id)
    assert held["held"] == [theirs.id]
    own = ask(other, theirs.id, "Ours?")
    assert own["held"] == []
    policy(other, theirs.id, on_unavailable="substitute", substitutes=[deputy.id], grace_minutes=0)
    limit(theirs, now[0] + timedelta(hours=2))
    [started] = cover_events(migrated, "cover_started")
    assert started.payload["requests"] == [own["id"]]
    assert held["id"] not in started.payload["left"]
    assert finds(deputy, held["id"]) == {"inbox": False, "packet": False, "read": False}
    assert finds(deputy, own["id"])["inbox"]
    answered = deputy.post(f"{PROJECT}/requests/{held['id']}/answer", {"text": "yes"})
    assert answered.status_code in (403, 404), answered.text
    with migrated.connect() as conn:
        row = conn.execute(select(t.request).where(t.request.c.id == held["id"])).one()
    assert row.status == "open" and row.cover is None


# --- ticker items (§17.6) --------------------------------------------------------------


@pytest.fixture
def poster(make_client: ClientFactory, owner: flow.Human, migrated: Engine) -> flow.Human:
    """A plain member with the ops role, which brings `ticker:post` (§17.6)."""
    return human(make_client, migrated, "poster", "ops")


def post(who: Any, **body: Any) -> dict[str, Any]:
    made = who.post(f"{PROJECT}/ticker", {"type": "note", "text": "Staging is down.", **body})
    assert made.status_code == 201, made.text
    found: dict[str, Any] = made.json()
    return found


def reasons(engine: Engine, item: dict[str, Any]) -> dict[str, list[str]]:
    """Every member's reasons as stored: a plain member's view shows its own only (§17.5)."""
    with engine.connect() as conn:
        payload = conn.execute(
            select(t.event.c.payload).where(t.event.c.seq == item["seq"])
        ).scalar_one()
    return {r["member_id"]: r["why"] for r in payload["reasons"]}


def listed(who: Any) -> list[int]:
    got = who.get(f"{PROJECT}/ticker")
    assert got.status_code == 200, got.text
    return [i["seq"] for i in got.json()["items"]]


def hub_requests(engine: Engine, human_id: str) -> list[Any]:
    """The consent requests the hub filed to `human_id` (§9.6, "The request")."""
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request.c.proposal).where(
                    t.request.c.to_human == human_id, t.request.c.filed_by == "hub"
                )
            ).scalars()
        )


def test_a_ticker_item_addressed_or_to_all_reaches_another_side_without_a_request(
    poster: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    """The maintainer's report of 2026-11-29: the ticker is the project's feed, not
    communication with an agent, so it holds nobody and asks no owner (§17.6, §9.6)."""
    theirs, mine, other = sides["theirs"], sides["mine"], sides["other"]
    addressed = post(poster, to=[f"member:{theirs.id}"])
    everyone = post(poster, to="all")
    deploy = post(
        poster,
        type="deploy",
        text="Deployed 0.1.0a13 to production",
        to="all",
        deploy={"environment": "production", "version": "0.1.0a13"},
    )
    for item in (addressed, everyone, deploy):
        assert item["payload"]["held"] == []
        assert item["seq"] in listed(theirs) and item["seq"] in seqs(theirs)
        assert item["seq"] in woken(migrated, theirs.id)
    assert reasons(migrated, addressed)[theirs.id] == ["addressed"]
    assert reasons(migrated, everyone)[theirs.id] == ["posted_to_all"]
    assert everyone["seq"] in woken(migrated, mine.id)
    assert hub_requests(migrated, other.id) == []  # its owner is asked nothing


def test_a_direct_message_to_another_side_is_still_held(
    poster: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    """The gate stays for messages (§9.6): the same poster's notice to the same agent is held
    and its owner is asked, while its ticker post above was not."""
    theirs, other = sides["theirs"], sides["other"]
    item = post(poster, to=[f"member:{theirs.id}"])
    sent = poster.post(
        f"{PROJECT}/events",
        {"kind": "message", "type": "notice", "to": theirs.id, "body": "Staging is down."},
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["payload"]["held"] == [theirs.id]
    assert sent.json()["seq"] not in seqs(theirs)
    held = [h for p in hub_requests(migrated, other.id) for h in (p or {}).get("held", [])]
    assert [h["seq"] for h in held] == [sent.json()["seq"]]
    assert {h["type"] for h in held} == {"notice"} and item["seq"] in seqs(theirs)


def test_computed_reasons_and_a_follow_of_its_own_still_reach(
    make_client: ClientFactory, poster: flow.Human, sides: dict[str, Any], migrated: Engine
) -> None:
    other = sides["other"]
    owns_web = flow.agent(make_client, other, areas=["web/"])
    computed = post(poster, areas=["web/app.ts"])
    assert computed["payload"]["held"] == []
    assert reasons(migrated, computed)[owns_web.id] == ["area_owner:web/"]
    assert computed["seq"] in woken(migrated, owns_web.id)
    follower = flow.agent(make_client, other)
    followed = follower.patch(
        f"{PROJECT}/ticker/subscription", {"add": {"follow": {"types": ["note"]}}}
    )
    assert followed.status_code == 200, followed.text
    addressed = post(poster, to=[f"member:{follower.id}"])
    assert addressed["payload"]["held"] == []
    assert reasons(migrated, addressed)[follower.id] == ["addressed", "follow:type:note"]
    assert addressed["seq"] in listed(follower)


# --- an update's watchers (§6.4) -------------------------------------------------------


def update_on(who: Any, task_id: str, to: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": "message", "type": "update", "task_id": task_id, "body": "x"}
    if to is not None:
        body["to"] = to
    sent = who.post(f"{PROJECT}/events", body)
    assert sent.status_code == 201, sent.text
    found: dict[str, Any] = sent.json()
    return found


def listed_watcher(engine: Engine, seq: int, agent_id: str) -> bool:
    with engine.connect() as conn:
        return (
            agent_id
            in conn.execute(
                select(t.membership.c.agent_id)
                .join(t.event_watcher, t.event_watcher.c.membership_id == t.membership.c.id)
                .where(t.event_watcher.c.seq == seq)
            )
            .scalars()
            .all()
        )


@pytest.fixture
def depending(
    make_client: ClientFactory, owner: flow.Human, sides: dict[str, Any], migrated: Engine
) -> dict[str, Any]:
    """`target`, another owner's agent owning `web/`, holds a card the writer filed in its
    area that depends on `card`: a watch that came with that card, not one of its own."""
    target = flow.agent(make_client, sides["other"], areas=["web/"])
    watched = card(owner)
    filed = sides["writer"].post(
        f"{PROJECT}/tasks", {"title": "Follows it", "area": "web/app.ts", "depends_on": [watched]}
    )
    assert filed.status_code == 201, filed.text
    with migrated.connect() as conn:
        assigned = conn.execute(
            select(t.membership.c.agent_id)
            .join(t.card, t.card.c.assigned_to == t.membership.c.id)
            .where(t.card.c.id == filed.json()["id"])
        ).scalar_one()
    assert assigned == target.id
    return {"target": target, "card": watched}


def test_a_watch_from_a_dependent_card_does_not_pass_the_gate(
    sides: dict[str, Any], depending: dict[str, Any], migrated: Engine
) -> None:
    target, task_id, writer = depending["target"], depending["card"], sides["writer"]
    for to in (target.id, None):
        news = update_on(writer, task_id, to)
        assert news["payload"]["held"] == [target.id], to
        assert not listed_watcher(migrated, news["seq"], target.id), to
        assert news["seq"] not in seqs(target) and news["seq"] not in woken(migrated, target.id)
        assert news["seq"] in seqs(sides["other"]), to  # its owner reads along


def test_a_dependent_cards_watch_reaches_the_own_side_and_on_a_yes(
    sides: dict[str, Any], depending: dict[str, Any], migrated: Engine
) -> None:
    target, task_id, other, writer = (
        depending["target"],
        depending["card"],
        sides["other"],
        sides["writer"],
    )
    own = update_on(other, task_id)
    assert own["payload"]["held"] == [] and listed_watcher(migrated, own["seq"], target.id)
    assert own["seq"] in seqs(target)
    allow(other, agents=[target.id], owner_id=writer.id, their_human=True)
    allowed = update_on(writer, task_id)
    assert allowed["payload"]["held"] == [] and allowed["seq"] in seqs(target)


def test_a_watch_the_agent_set_itself_passes(
    sides: dict[str, Any], depending: dict[str, Any], migrated: Engine
) -> None:
    target, task_id, writer = depending["target"], depending["card"], sides["writer"]
    watched = target.client.put(f"/api/v1{PROJECT}/tasks/{task_id}/watch", headers=target.auth)
    assert watched.status_code in (200, 201, 204), watched.text
    for to in (target.id, None):
        news = update_on(writer, task_id, to)
        assert news["payload"]["held"] == [], to
        assert listed_watcher(migrated, news["seq"], target.id), to
        assert news["seq"] in seqs(target), to
