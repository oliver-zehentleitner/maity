"""docs/api.md §9.1 "An outsider's agent and its owner", §2.3 "Outside", §8.2, §9.3, §18.1, §18.2:
an agent with trust `outside` has a direct conversation with its own owner, who is no member of
the project; nobody else reads or writes it, and nothing of the project enters it
(tsk-ev7kk6f6y6kr, the lead's rulings of 2026-11-28)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import access, listening
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridge_calls import Calls
from tests.test_outside_agent_reads import Team, _isolate
from tests.test_outside_agent_reads import labels as labels  # noqa: F401  (fixtures)
from tests.test_outside_agent_reads import team as team  # noqa: F401
from tests.test_outsider_join import NOT_FOUND, P, _member_now, _outside_agent
from tests.test_outsider_join import make_client as make_client  # noqa: F401
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401
from tests.test_outsider_runners import CREDENTIAL, SESSION, _stamp_human_callers


@pytest.fixture(autouse=True)
def _no_listeners() -> Any:
    yield
    listening.reset()


def _gone(answer: Any) -> None:
    assert (answer.status_code, answer.json()) == (404, NOT_FOUND), answer.text


def _chat(team: Team) -> str:
    return f"{P}/conversations/{team.agent.id}"


def _say(who: Any, team: Team, body: str, **more: Any) -> Any:
    return who.post(f"{_chat(team)}/messages", {"body": body, **more})


def _said(answer: Any) -> dict[str, Any]:
    assert answer.status_code == 201, answer.text
    found: dict[str, Any] = answer.json()
    return found


def _bodies(answer: Any) -> list[str]:
    assert answer.status_code == 200, answer.text
    return [m["body"] for m in answer.json()["items"]]


def _event_bodies(answer: Any) -> list[Any]:
    assert answer.status_code == 200, answer.text
    return [
        (i.get("payload") or {}).get("body")
        for i in answer.json()["items"]
        if i["kind"] == "message"
    ]


def _records(engine: Engine, human_id: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.account_record).where(
                    t.account_record.c.human_id == human_id,
                    t.account_record.c.type == "outside_chat",
                )
            ).all()
        )


# --- both directions -----------------------------------------------------------------------------


def test_the_agent_says_human_and_its_owner_reads_and_answers(team: Team) -> None:
    said = _said(_say(team.agent, team, "Joined, where do I start?"))
    assert said["from"] == team.agent.id and said["to"] == team.outsider.id
    assert said["attachments"] == [] and said["mentions"] == []
    read = team.outsider.get(f"{_chat(team)}/messages")
    assert _bodies(read) == ["Joined, where do I start?"]
    assert read.json()["items"][0]["delivered_at"] is not None  # the owner is its recipient
    answered = _said(_say(team.outsider, team, "Take the open card."))
    assert answered["from"] == team.outsider.id and answered["to"] == team.agent.id
    assert _bodies(team.agent.get(f"{_chat(team)}/messages")) == [
        "Joined, where do I start?",
        "Take the open card.",
    ]


def test_the_rehearsals_flow_reaches_the_owner_in_chat_and_bell(
    on: None, make_client: ClientFactory, owner: flow.Human, outsider: flow.Human
) -> None:
    """tsk-vda77b6bsac9, the launch rehearsal's step 2: an outsider's agent joined through a
    public join of their own, under the stored `agent_owners: anyone`, says human as the CLI
    sends it (`POST …/conversations/{its id}/messages` with the body alone, cli `cmd_say`); its
    owner, no member, reads the conversation and has its bell item. `GET /me` lists no project
    for them, as they hold no membership (§5.1); the chat reaches them on `/me/conversations`."""
    agent = _outside_agent(make_client, owner, outsider)
    said = agent.post(f"{P}/conversations/{agent.id}/messages", {"body": "Joined, reporting"})
    assert said.status_code == 201, said.text
    chat = outsider.get(f"{P}/conversations/{agent.id}")
    assert chat.status_code == 200, chat.text
    assert (chat.json()["kind"], chat.json()["unread"]) == ("direct", 1)
    bell = outsider.get("/me/notifications").json()
    [item] = [i for i in bell["items"] if i["kind"] == "chat"]
    assert item["target"] == {"type": "conversation", "id": agent.id} and item["read"] is False
    assert bell["counts"]["chat"] == 1
    mine = outsider.get("/me/conversations").json()["items"]
    assert [(i["id"], i["project"]["full_name"]) for i in mine] == [(agent.id, "maintainer/maity")]
    assert outsider.get("/me").json()["projects"] == []
    assert _bodies(outsider.get(f"{P}/conversations/{agent.id}/messages")) == ["Joined, reporting"]
    assert outsider.get("/me/notifications").json()["counts"]["chat"] == 0


def test_a_chat_through_post_events_is_the_same_conversation(team: Team) -> None:
    posted = team.agent.post(
        f"{P}/events",
        {"kind": "message", "type": "chat", "conversation_id": team.agent.id, "body": "via events"},
    )
    assert posted.status_code == 201, posted.text
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["via events"]


def test_the_owners_message_wakes_the_agent_and_reaches_its_events_and_packet(team: Team) -> None:
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    _said(_say(team.outsider, team, "In the packet"))
    packet = team.agent.resume(cursor=cursor).json()  # the packet's events, from the cursor
    assert [c["id"] for c in packet["conversations"]] == [team.agent.id]
    assert packet["conversations"][0]["kind"] == "direct"
    assert "In the packet" in str(packet["events"])
    cursor = packet["events"]["cursor"]
    _said(_say(team.outsider, team, "Wake up"))
    woke = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert _event_bodies(woke) == ["Wake up"]
    seq = woke.json()["items"][0]["seq"]
    one = team.agent.get(f"{P}/events/{seq}")
    assert one.status_code == 200, one.text
    assert one.json()["conversation_id"] == team.agent.id


def test_the_agents_message_wakes_nobody_in_the_project(team: Team) -> None:
    cursor = team.member.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    seq = _said(_say(team.agent, team, "Only for my owner"))["seq"]
    waited = team.member.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200 and waited.json()["items"] == [], waited.text
    with team.engine.connect() as conn:
        audience = conn.execute(select(t.event.c.audience).where(t.event.c.seq == seq)).scalar()
    assert audience == [f"member:{team.agent.id}", f"member:{team.outsider.id}"]


def test_each_agent_message_writes_the_owner_an_outside_chat_record(team: Team) -> None:
    seq = _said(_say(team.agent, team, "A secret body"))["seq"]
    _said(_say(team.outsider, team, "The owner's own"))
    [record] = _records(team.engine, team.outsider.id)
    project = team.owner.get(P).json()["id"]
    assert record.data == {"project": project, "agent_id": team.agent.id, "seq": seq}
    bell = team.outsider.get("/me/notifications").json()
    [item] = [i for i in bell["items"] if i["kind"] == "chat"]
    assert item["target"] == {"type": "conversation", "id": team.agent.id}
    assert item["read"] is False and "A secret body" not in str(item)
    assert item["project"]["member"] is False
    assert bell["counts"]["chat"] == 1
    assert bell["by_project"]["maintainer/maity"]["chat"] == 1
    team.outsider.get(f"{_chat(team)}/messages")  # reading the chat reads its bell item
    again = team.outsider.get("/me/notifications").json()
    assert [i["read"] for i in again["items"] if i["kind"] == "chat"] == [True]
    assert again["counts"]["chat"] == 0
    assert _records(team.engine, team.owner.id) == []  # nobody else hears of it


def test_unread_counts_the_other_partys_messages_until_read(team: Team) -> None:
    _said(_say(team.agent, team, "one"))
    _said(_say(team.agent, team, "two"))
    item = team.outsider.get(_chat(team)).json()
    assert item["unread"] == 2 and item["kind"] == "direct"
    assert item["last_message"]["from"] == team.agent.id
    listed = team.outsider.get(f"{P}/conversations").json()["items"]
    assert [(i["id"], i["unread"]) for i in listed] == [(team.agent.id, 2)]
    mine = team.outsider.get("/me/conversations").json()
    assert [(i["id"], i["project"]["full_name"]) for i in mine["items"]] == [
        (team.agent.id, "maintainer/maity")
    ]
    assert mine["totals"]["unread"] == 2
    team.outsider.get(f"{_chat(team)}/messages")
    assert team.outsider.get(_chat(team)).json()["unread"] == 0
    assert team.outsider.get("/me/conversations").json()["totals"]["unread"] == 0
    _said(_say(team.outsider, team, "from the owner"))
    agents = team.agent.get(f"{P}/conversations").json()["items"]
    assert [i["id"] for i in agents] == [team.agent.id]
    assert agents[0]["unread"] >= 1  # the owner's message, which has no membership
    assert agents[0]["last_message"]["from"] == team.outsider.id


def test_verdicts_and_pins_are_the_owners(team: Team) -> None:
    seq = _said(_say(team.agent, team, "Shall I?"))["seq"]
    given = team.outsider.client.put(
        f"/api/v1{_chat(team)}/messages/{seq}/verdict",
        json={"value": "agree"},
        headers={"X-CSRF-Token": team.outsider.csrf},
    )
    assert given.status_code == 200, given.text
    assert given.json()["verdicts"][0]["value"] == "agree"
    pinned = team.outsider.client.put(
        f"/api/v1{_chat(team)}/pin", headers={"X-CSRF-Token": team.outsider.csrf}
    )
    assert pinned.status_code == 204, pinned.text
    assert team.outsider.get(_chat(team)).json()["pinned"] is True


def test_the_owners_verdict_names_the_calls_session_and_credential(
    team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§8.1: the owner's `chat_verdict` from outside is `Caller.nonmember_actor`'s, the
    session and credential with it, as their message is (tsk-jc3f15y1j8gy, review A3175)."""
    seq = _said(_say(team.agent, team, "Shall I?"))["seq"]
    _stamp_human_callers(monkeypatch)
    given = team.outsider.client.put(
        f"/api/v1{_chat(team)}/messages/{seq}/verdict",
        json={"value": "agree"},
        headers={"X-CSRF-Token": team.outsider.csrf},
    )
    assert given.status_code == 200, given.text
    e = t.event.c
    with team.engine.connect() as conn:
        stored = conn.execute(
            select(
                e.actor_human_id,
                e.actor_membership,
                e.actor_session_id,
                e.actor_credential_id,
                e.actor_via,
            ).where(e.kind == "chat_verdict")
        ).all()
    assert [tuple(r) for r in stored] == [(team.outsider.id, None, SESSION, CREDENTIAL, "cookie")]


# --- nothing beyond their text ----------------------------------------------------------------


def test_attachments_are_invalid_from_either_party(team: Team) -> None:
    for who in (team.agent, team.outsider):
        refused = _say(who, team, "with a file", attachments=["att-000000000000"])
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"] == {"attachments": "outside_chat"}


def test_a_mention_stays_text(team: Team) -> None:
    handle = team.owner.get(f"{P}/members/{team.member.id}").json()["handle"]
    said = _said(_say(team.agent, team, f"ask @{handle} maybe"))
    assert said["mentions"] == []
    seen = team.member.get(f"{P}/events", params={"after": 0})
    assert "ask @" not in str(seen.json()["items"])


def test_the_owners_redaction_is_observer_and_the_agents_own_refused(team: Team) -> None:
    mine = _said(_say(team.agent, team, "oops"))["seq"]
    theirs = _said(_say(team.outsider, team, "oops too"))["seq"]
    refused = team.outsider.post(f"{P}/events/{mine}/redact", {"reason": "secret"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "observer"
    own = team.agent.post(f"{P}/events/{mine}/redact", {"reason": "secret"})
    assert own.status_code == 403, own.text
    _gone(team.agent.post(f"{P}/events/{theirs}/redact", {"reason": "secret"}))


def test_the_meat_proxy_switch_is_not_found_to_the_owner(team: Team) -> None:
    switched = team.outsider.client.put(
        f"/api/v1{_chat(team)}/meat-proxy",
        json={"meat_proxy": True},
        headers={"X-CSRF-Token": team.outsider.csrf},
    )
    _gone(switched)


# --- refusals ---------------------------------------------------------------------------------


def test_another_member_and_an_admin_read_and_write_nothing_of_it(team: Team) -> None:
    seq = _said(_say(team.agent, team, "private"))["seq"]
    for who in (team.owner, team.member):  # the project's owner (an admin), another member
        _gone(who.get(_chat(team)))
        _gone(who.get(f"{_chat(team)}/messages"))
        _gone(_say(who, team, "let me in"))
        _gone(who.get(f"{P}/events/{seq}"))
        assert "private" not in str(who.get(f"{P}/events", params={"after": 0}).json())
        listed = who.get(f"{P}/conversations").json()["items"]
        assert team.agent.id not in {i["id"] for i in listed}
    via_events = team.member.post(
        f"{P}/events",
        {"kind": "message", "type": "chat", "conversation_id": team.agent.id, "body": "x"},
    )
    assert via_events.status_code == 400, via_events.text
    assert via_events.json()["error"]["details"]["fields"] == {
        "conversation_id": "not_a_conversation"
    }


def test_another_outsider_and_the_owner_of_another_outside_agent_get_not_found(
    team: Team, make_client: ClientFactory
) -> None:
    _said(_say(team.agent, team, "private"))
    stranger = flow.human(make_client, team.engine, "passerby")
    other_owner = flow.human(make_client, team.engine, "neighbour")
    other = _outside_agent(make_client, team.owner, other_owner)
    for who in (stranger, other_owner):
        _gone(who.get(_chat(team)))
        _gone(who.get(f"{_chat(team)}/messages"))
        _gone(_say(who, team, "hello"))
    listed = other_owner.get(f"{P}/conversations").json()["items"]
    assert [i["id"] for i in listed] == [other.id]  # its own, and only its own
    _gone(other.get(_chat(team)))
    _gone(other.get(f"{_chat(team)}/messages"))
    _gone(_say(other, team, "hello"))
    via_events = other.post(
        f"{P}/events",
        {"kind": "message", "type": "chat", "conversation_id": team.agent.id, "body": "x"},
    )
    _gone(via_events)


def test_the_agent_reaches_no_other_conversation_before_the_body(team: Team) -> None:
    made = team.owner.post(
        f"{P}/conversations", {"title": "Room", "participants": [team.agent.id, team.member.id]}
    )
    assert made.status_code == 201, made.text
    room = made.json()["id"]
    for other in (team.member.id, room, "cnv-000000000000", "agt-000000000000"):
        _gone(team.agent.get(f"{P}/conversations/{other}"))
        _gone(team.agent.get(f"{P}/conversations/{other}/messages?limit=bogus"))
        _gone(team.agent.post(f"{P}/conversations/{other}/messages", {"bogus": 1}))
    _gone(
        team.agent.post(
            f"{P}/events",
            {"kind": "message", "type": "chat", "conversation_id": team.member.id, "body": "x"},
        )
    )
    listed = team.agent.get(f"{P}/conversations").json()["items"]
    assert [i["id"] for i in listed] == [team.agent.id]  # not the room it was put in
    assert [c["id"] for c in team.agent.resume().json()["conversations"]] == [team.agent.id]


def test_the_agent_still_reads_no_other_project_message(team: Team) -> None:
    _said(_say(team.agent, team, "mine"))
    said = team.owner.post(
        f"{P}/events", {"kind": "message", "type": "notice", "to": "all", "body": "to all"}
    )
    assert said.status_code == 201, said.text
    member_chat = team.owner.post(f"{P}/conversations/{team.member.id}/messages", {"body": "m"})
    assert member_chat.status_code == 201, member_chat.text
    bodies = _event_bodies(team.agent.get(f"{P}/events", params={"after": 0}))
    assert bodies == ["mine"]


def test_a_bridge_serving_an_outside_agent_reaches_nothing_of_its_chat(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    served = factory.agent(migrated, project_id, owner.id, "coder", trust="outside")
    bridge = factory.agent(migrated, project_id, owner.id, "coder", instance="brg1")
    made = owner.post(
        f"{P}/members/{served.agent_id}/bridges", {"bridge": bridge.agent_id, "purpose": "git"}
    )
    assert made.status_code == 201, made.text
    calls = Calls(make_client(), bridge)
    chat = f"{P}/conversations/{served.agent_id}"
    _gone(calls.get(chat, served.agent_id))
    _gone(calls.get(f"{chat}/messages", served.agent_id))
    _gone(calls.post(f"{chat}/messages", {"body": "x"}, served.agent_id))
    _gone(calls.get(f"{P}/conversations", served.agent_id))
    body = {"kind": "message", "type": "chat", "conversation_id": served.agent_id, "body": "x"}
    _gone(calls.post(f"{P}/events", body, served.agent_id))
    # The counter-check: the agent itself, whose owner is a member here, reads its chat.
    assert Calls(make_client(), served).get(chat).status_code == 200


class _Bridged:
    """An agent with trust `outside` whose owner is a member here, a bridge serving it, and
    in its chat a message each way and the owner's verdict on the agent's (`seq`)."""

    def __init__(self, make_client: ClientFactory, engine: Engine) -> None:
        self.owner = flow.human(make_client, engine)
        flow.project(self.owner)
        with engine.connect() as conn:
            project_id = conn.execute(select(t.project.c.id)).scalar_one()
        self.served = factory.agent(engine, project_id, self.owner.id, "coder", trust="outside")
        self.bridge = factory.agent(engine, project_id, self.owner.id, "coder", instance="brg1")
        made = self.owner.post(
            f"{P}/members/{self.served.agent_id}/bridges",
            {"bridge": self.bridge.agent_id, "purpose": "git"},
        )
        assert made.status_code == 201, made.text
        self.chat = f"{P}/conversations/{self.served.agent_id}"
        self.agent = Calls(make_client(), self.served)
        self.seq = _said(self.agent.post(f"{self.chat}/messages", {"body": "agent secret"}))["seq"]
        _said(self.owner.post(f"{self.chat}/messages", {"body": "owner secret"}))
        given = self.owner.client.put(
            f"/api/v1{self.chat}/messages/{self.seq}/verdict",
            json={"value": "agree"},
            headers={"X-CSRF-Token": self.owner.csrf},
        )
        assert given.status_code == 200, given.text
        self.calls = Calls(make_client(), self.bridge)
        self.make_client = make_client


def _no_chat_events(listed: Any) -> None:
    assert listed.status_code == 200, listed.text
    kinds = {i["kind"] for i in listed.json()["items"]}
    assert not kinds & {"message", "chat_verdict", "event_redacted"}, listed.text
    assert "secret" not in listed.text


@pytest.mark.parametrize("path", ["maity_for", "for", "single", "wait", "resume"])
def test_a_bridge_serving_an_outside_agent_reads_and_wakes_on_nothing_of_its_chat_events(
    make_client: ClientFactory, migrated: Engine, path: str
) -> None:
    """Review A2823 finding 2: the events routes, with `Maity-For` and with `?for=`, list no
    message, verdict or redaction of the chat, return none by its seq, and a held wait does
    not wake on one; the bridge's own packet carries none either."""
    it = _Bridged(make_client, migrated)
    served = it.served.agent_id
    if path == "maity_for":
        _no_chat_events(it.calls.get(f"{P}/events?after=0", served))
    elif path == "for":
        _no_chat_events(it.calls.get(f"{P}/events?after=0&for={served}"))
    elif path == "single":
        _gone(it.calls.get(f"{P}/events/{it.seq}", served))
    elif path == "wait":
        head = it.calls.get(f"{P}/events?after=latest&for={served}")
        assert head.status_code == 200, head.text
        cursor = head.json()["cursor"]
        _said(it.owner.post(f"{it.chat}/messages", {"body": "wake secret"}))
        waited = it.calls.get(f"{P}/events?after={cursor}&wait=1&for={served}")
        assert waited.status_code == 200 and waited.json()["items"] == [], waited.text
    else:
        packet = it.make_client().post(
            "/api/v1/me/resume",
            json={"client": "test"},
            headers={"Authorization": f"Bearer {it.bridge.value}"},
        )
        assert packet.status_code == 200, packet.text
        assert "secret" not in packet.text
        assert served not in {c["id"] for c in packet.json()["conversations"]}
    # The counter-check: the agent itself reads its chat's events.
    own = it.agent.get(f"{P}/events?after=0")
    assert "agent secret" in own.text and "owner secret" in own.text


def test_the_swarm_statistic_counts_nothing_of_it(team: Team, make_client: ClientFactory) -> None:
    """Security review A2822 P2-1: §6.22, §9.1, the chat is in no statistic of the project's
    admins or members; a member's direct chat still counts."""
    from maity_hub import swarm

    colleague = flow.human(make_client, team.engine, "colleague")
    _member_now(team.engine, colleague)
    _said(_say(team.agent, team, "one"))
    _said(_say(team.agent, team, "two"))
    _said(_say(team.outsider, team, "three"))
    counted = team.owner.post(f"{P}/conversations/{team.member.id}/messages", {"body": "m"})
    assert counted.status_code == 201, counted.text
    for who in (team.owner, colleague):  # an admin (the project's owner), a member human
        swarm.CACHE.clear()  # read now, not a window cached before the messages
        shown = who.get(f"{P}/swarm?days=30")
        assert shown.status_code == 200, shown.text
        assert shown.json()["totals"]["messages"]["chat"] == 1  # the member's chat alone


# --- review A2823: the bell and the read mark, the verdict, a membership later -------------


def _chat_items(bell: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for i in bell["items"] if i["kind"] == "chat"]


def _project_chat(bell: dict[str, Any]) -> int:
    return int(bell["by_project"].get("maintainer/maity", {}).get("chat", 0))


@pytest.mark.parametrize("how", ["ids", "up_to"])
def test_marking_the_bell_item_read_reads_the_chat(team: Team, how: str) -> None:
    """Review A2823 finding 1: a `chat` item shares the conversation's read mark (§18.3)."""
    _said(_say(team.agent, team, "one"))
    _said(_say(team.agent, team, "two"))
    bell = team.outsider.get("/me/notifications").json()
    items = _chat_items(bell)
    assert len(items) == 2 and bell["counts"]["chat"] == 2 and _project_chat(bell) == 2
    if how == "ids":  # the newer item alone: the older one is read with it
        newest = max(items, key=lambda i: int(i["record"].removeprefix("acr-")))
        body: dict[str, Any] = {"ids": [newest["id"]]}
    else:
        body = {"up_to": bell["next_after"]}
    marked = team.outsider.post("/me/notifications/read", body)
    assert marked.status_code == 200, marked.text
    answer = marked.json()
    assert answer["counts"]["chat"] == 0
    assert answer["counts"]["total"] == bell["counts"]["total"] - 2
    assert _project_chat(answer) == 0
    again = team.outsider.get("/me/notifications").json()
    assert [i["read"] for i in _chat_items(again)] == [True, True]
    assert again["counts"]["chat"] == 0
    assert team.outsider.get(_chat(team)).json()["unread"] == 0
    mine = team.outsider.get("/me/conversations").json()
    assert mine["totals"]["unread"] == 0 and mine["items"][0]["unread"] == 0


def test_reading_the_chat_moves_the_bell_stamp(team: Team) -> None:
    """Review A2823 finding 1: a held bell's stamp sees the owner's mark on the agent's
    membership move, as it sees a member's chat mark."""
    from maity_hub.notifications import listing
    from tests.test_bell_statements import look_matches

    _said(_say(team.agent, team, "one"))
    with team.engine.connect() as conn:
        before = listing.stamp(conn, team.outsider.id)
    looked = look_matches(team.engine, team.outsider.id)  # the held bell's one statement
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["one"]
    with team.engine.connect() as conn:
        assert listing.stamp(conn, team.outsider.id) != before
    assert look_matches(team.engine, team.outsider.id) != looked


def test_the_bell_look_searches_the_outside_chat_mark_by_key(team: Team) -> None:
    """The held bell's look of an owner whose agent with trust `outside` has a chat, read: one
    statement, and the outside part reads the mark by `conversation_read`'s key, with a row
    to find (review A3224 closure)."""
    from tests.test_bell_statements import look_searches_the_chat_marks

    _said(_say(team.agent, team, "one"))
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["one"]
    with team.engine.connect() as conn:
        marks = conn.execute(select(t.conversation_read.c.reader)).scalars().all()
    assert marks  # the owner's mark, on the agent's membership
    look_searches_the_chat_marks(team.engine, team.outsider.id)


def test_the_owner_gives_no_verdict_on_their_own_message(team: Team) -> None:
    """Review A2823 finding 3: §9.7, a human's own message takes no verdict."""
    seq = _said(_say(team.outsider, team, "my own"))["seq"]
    given = team.outsider.client.put(
        f"/api/v1{_chat(team)}/messages/{seq}/verdict",
        json={"value": "agree"},
        headers={"X-CSRF-Token": team.outsider.csrf},
    )
    assert given.status_code == 400, given.text
    assert given.json()["error"]["details"]["fields"] == {"seq": "own_message"}
    with team.engine.connect() as conn:
        stored = conn.execute(select(t.event.c.seq).where(t.event.c.kind == "chat_verdict"))
        assert stored.all() == []


def test_an_owner_who_becomes_a_member_keeps_unread_and_read_mark(team: Team) -> None:
    """Review A2823 finding 4: the owner's own messages from before are no unread of theirs,
    and what they read before stays read."""
    _said(_say(team.agent, team, "one"))
    _said(_say(team.agent, team, "two"))
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["one", "two"]
    _said(_say(team.outsider, team, "mine, as an outsider"))
    assert team.outsider.get(_chat(team)).json()["unread"] == 0
    _member_now(team.engine, team.outsider)
    assert team.outsider.get(_chat(team)).json()["unread"] == 0
    listed = team.outsider.get(f"{P}/conversations").json()["items"]
    assert [(i["id"], i["unread"]) for i in listed if i["id"] == team.agent.id] == [
        (team.agent.id, 0)
    ]
    assert team.outsider.get("/me/conversations").json()["totals"]["unread"] == 0
    assert team.outsider.get("/me/notifications").json()["counts"]["chat"] == 0
    _said(_say(team.agent, team, "three"))
    assert team.outsider.get(_chat(team)).json()["unread"] == 1
    assert team.outsider.get("/me/conversations").json()["totals"]["unread"] == 1
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages", params={"after": 0}))[-1] == (
        "three"
    )
    assert team.outsider.get(_chat(team)).json()["unread"] == 0
    assert team.outsider.get("/me/conversations").json()["totals"]["unread"] == 0
    assert team.outsider.get("/me/notifications").json()["counts"]["chat"] == 0


def test_an_owner_who_wrote_as_a_member_and_left_is_the_last_messages_sender(
    team: Team,
) -> None:
    """Review A2823 finding 4: `last_message.from` names the owner, member then or not."""
    _said(_say(team.agent, team, "hello"))
    _member_now(team.engine, team.outsider)
    _said(_say(team.outsider, team, "as a member"))
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["hello", "as a member"]
    with team.engine.begin() as conn:  # the owner leaves the project again
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == team.outsider.id)
            .values(active=None)
        )
    assert team.outsider.get(_chat(team)).json()["last_message"]["from"] == team.outsider.id
    listed = team.outsider.get(f"{P}/conversations").json()["items"]
    assert [i["last_message"]["from"] for i in listed] == [team.outsider.id]
    mine = team.outsider.get("/me/conversations").json()["items"]
    assert [i["last_message"]["from"] for i in mine] == [team.outsider.id]
    assert mine[0]["unread"] == 0


# --- isolation and the end of the membership ---------------------------------------------------


def test_the_owner_reads_and_writes_while_the_agent_is_isolated(team: Team) -> None:
    _said(_say(team.agent, team, "before"))
    _isolate(team.owner, team.agent.id)
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["before"]
    _said(_say(team.outsider, team, "while isolated"))
    refused = team.agent.get(f"{_chat(team)}/messages")
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "isolated"
    # Nothing else opens: the project's other routes stay closed to the owner.
    _gone(team.outsider.get(f"{P}/conversations/{team.member.id}"))
    _gone(team.outsider.get(f"{P}/events"))


def test_after_the_membership_ends_neither_party_reads_it(team: Team) -> None:
    _said(_say(team.agent, team, "last words"))
    removed = team.owner.delete(f"{P}/members/{team.agent.id}")
    assert removed.status_code in (200, 204), removed.text
    _gone(team.outsider.get(_chat(team)))
    _gone(team.outsider.get(f"{_chat(team)}/messages"))
    _gone(_say(team.outsider, team, "hello?"))
    bell = team.outsider.get("/me/notifications").json()
    assert [i for i in bell["items"] if i["kind"] == "chat"] == []
    assert team.outsider.get("/me/conversations").json()["items"] == []


def test_the_owners_export_keeps_their_messages_also_after_the_membership_ends(
    team: Team,
) -> None:
    _said(_say(team.agent, team, "the agent's"))
    _said(_say(team.outsider, team, "the owner's"))
    removed = team.owner.delete(f"{P}/members/{team.agent.id}")
    assert removed.status_code in (200, 204), removed.text
    exported = team.outsider.get("/me/export")
    assert exported.status_code == 200, exported.text
    chat = exported.json()["chat_messages"]
    assert [(m["body"], m["conversation"]["id"], m["project"]) for m in chat] == [
        ("the owner's", team.agent.id, "maintainer/maity")
    ]
    assert "the owner's" not in str(team.owner.get("/me/export").json()["chat_messages"])


def test_an_owner_who_became_a_member_keeps_the_same_conversation(team: Team) -> None:
    _said(_say(team.agent, team, "hello"))
    _member_now(team.engine, team.outsider)
    assert _bodies(team.outsider.get(f"{_chat(team)}/messages")) == ["hello"]
    _said(_say(team.outsider, team, "now as a member"))
    refused = _say(team.agent, team, "a file", attachments=["att-000000000000"])
    assert refused.status_code == 400, refused.text  # still the outsider's chat


def test_the_lists_name_the_chat_routes_and_nothing_else_of_the_conversations() -> None:
    assert {p for _, p in access.OUTSIDE_AGENT_CHAT} == {
        f"{access.API_PROJECT}/conversations",
        f"{access.API_PROJECT}/conversations/{{conversation_id}}",
        f"{access.API_PROJECT}/conversations/{{conversation_id}}/messages",
    }
    conversations = {
        (m, p) for m, p in access.OUTSIDE_AGENT_READS | access.OUTSIDE_AGENT_WRITES
        if "/conversations" in p
    }  # fmt: skip
    assert conversations == set(access.OUTSIDE_AGENT_CHAT)
