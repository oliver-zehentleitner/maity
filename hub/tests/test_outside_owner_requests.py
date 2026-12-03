"""docs/api.md §7 "An outside asker", §2.3 "Outside", §8.2, §18.2: an agent with trust `outside`
asks its own owner, and nobody else, as a personal request; its owner, no member of the project,
reads and answers it through the account routes; the agent reads and withdraws its own asks and
their events, and nothing else of the project's requests reaches either of them
(tsk-rgx0h4k2gzjx, the maintainer's and the lead's go of 2026-12-02)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select

from maity_hub import access, clock, listening
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridge_calls import Calls
from tests.test_outside_agent_reads import Team
from tests.test_outside_agent_reads import labels as labels  # noqa: F401  (fixtures)
from tests.test_outside_agent_reads import team as team  # noqa: F401
from tests.test_outsider_join import (
    NOT_FOUND,
    P,
    _exchange,
    _join,
    _member_now,
    _outside_agent,
)
from tests.test_outsider_join import make_client as make_client  # noqa: F401
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401

OPTIONS = [{"id": "a", "label": "Left"}, {"id": "b", "label": "Right"}]
OWN_OWNER_ONLY = {"to": "own_owner_only"}


@pytest.fixture(autouse=True)
def _no_listeners() -> Any:
    yield
    listening.reset()


def _gone(answer: Any) -> None:
    assert (answer.status_code, answer.json()) == (404, NOT_FOUND), answer.text


def _fields(answer: Any) -> dict[str, str]:
    assert answer.status_code == 400, answer.text
    assert answer.json()["error"]["code"] == "invalid", answer.text
    found: dict[str, str] = answer.json()["error"]["details"]["fields"]
    return found


def _ask(who: Any, **body: Any) -> Any:
    return who.post(f"{P}/requests", {"class": "decision", "title": "Which way?", **body})


def _asked(who: Any, **body: Any) -> str:
    made = _ask(who, **body)
    assert made.status_code == 201, made.text
    request_id: str = made.json()["id"]
    return request_id


def _inbox(human: flow.Human, **params: Any) -> list[dict[str, Any]]:
    listed = human.get("/requests", params={"status": "all", **params})
    assert listed.status_code == 200, listed.text
    items: list[dict[str, Any]] = listed.json()["items"]
    return items


def _request_events(agent: flow.Agent, after: int = 0) -> list[tuple[str, str]]:
    seen = agent.get(f"{P}/events", params={"after": after})
    assert seen.status_code == 200, seen.text
    return [
        (str(item["kind"]), str((item.get("payload") or {}).get("id")))
        for item in seen.json()["items"]
        if item["kind"].startswith("request_")
    ]


def _members_request(team: Team) -> str:
    """A request the member's agent asks of its own owner, a member: a project request."""
    return _asked(team.member, title="A member's question")


def _second(make_client: ClientFactory, team: Team, engine: Engine) -> tuple[flow.Human, Any]:
    other = flow.human(make_client, engine, "another")
    return other, _outside_agent(make_client, team.owner, other)


# --- asking, reading, answering ------------------------------------------------------------------


def test_the_agent_asks_its_owner_who_reads_and_answers_it_and_the_agent_hears(team: Team) -> None:
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    made = _ask(team.agent, summary="Two ways to go.", options=OPTIONS)
    assert made.status_code == 201, made.text
    request = made.json()
    assert request["personal"] is True and request["status"] == "open"
    assert request["to"] == f"profile_owner:{team.agent.id}"
    assert request["asked_by"]["member_id"] == team.agent.id
    rid = request["id"]
    # The owner, no member, finds it in the personal inbox, with the project inline.
    [listed] = [r for r in _inbox(team.outsider) if r["id"] == rid]
    assert listed["personal"] is True and listed["project"]["full_name"] == "maintainer/maity"
    read = team.outsider.get(f"/requests/{rid}")
    assert read.status_code == 200 and read.json()["title"] == "Which way?"
    answered = team.outsider.post(f"/requests/{rid}/answer", {"reply_id": "b", "text": "Right."})
    assert answered.status_code == 200, answered.text
    # The agent reads its own ask in full, answer included, and hears of it.
    own = team.agent.get(f"{P}/requests/{rid}")
    assert own.status_code == 200, own.text
    assert own.json()["status"] == "answered" and own.json()["answer"]["reply_id"] == "b"
    events = _request_events(team.agent, cursor)
    assert events == [("request_created", rid), ("request_answered", rid)]
    woke = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    for item in woke.json()["items"]:
        assert set(item["payload"]) <= {"id", "personal", "status"}  # never the text (§7)


def test_to_its_owners_own_id_is_the_same_as_omitted(team: Team) -> None:
    rid = _asked(team.agent, to=team.outsider.id, **{"class": "info"})
    assert [r["id"] for r in _inbox(team.outsider) if r["id"] == rid] == [rid]


def test_the_resume_packet_carries_its_own_asks_alone(team: Team) -> None:
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    open_one = _asked(team.agent, title="Still open")
    answered = _asked(team.agent, title="Answered")
    _members_request(team)
    assert team.outsider.post(f"/requests/{answered}/answer", {"text": "Yes."}).status_code == 200
    packet = team.agent.resume(cursor=cursor).json()["requests"]
    assert [r["id"] for r in packet["mine_open"]] == [open_one]
    assert [r["id"] for r in packet["answered_since_cursor"]] == [answered]
    assert packet["to_answer"] == []


# --- the refusals --------------------------------------------------------------------------------


def test_every_other_to_is_the_same_invalid_whether_it_exists_or_not(team: Team) -> None:
    answers = [
        _ask(team.agent, to=to)
        for to in (
            team.owner.id,  # a member, the project's owner
            team.member.id,  # a member agent
            f"{team.member.id}#zz",
            "owner",
            "trust:owner",
            "trust:admin",
            "role:coder",
            "role:nope",
            "hum-000000000000",  # nobody
            "agt-000000000000",
            f"profile_owner:{team.agent.id}",
            f"human:{team.outsider.id}",
            team.agent.id,  # itself
            "",
        )
    ]
    bodies = {(a.status_code, str(a.json())) for a in answers}
    assert len(bodies) == 1, bodies  # one answer, whatever exists
    assert _fields(answers[0]) == OWN_OWNER_ONLY
    assert _inbox(team.outsider) == []


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"class": "contract"}, "class"),
        ({"class": "bogus"}, "class"),
        ({"priority": "urgent"}, "priority"),
        ({"on_behalf_of": "agt-000000000000"}, "on_behalf_of"),
        ({"action": {"method": "POST", "path": "/projects/maintainer/maity/tasks"}}, "action"),
        ({"task_id": "tsk-000000000000"}, "task_id"),
        (
            {"needs_in_session": {"reason": "x", "member_id": "agt-000000000000"}},
            "needs_in_session",
        ),
        ({"ktw_ref": "abc"}, "ktw_ref"),
        ({"humans_only": True}, "humans_only"),
    ],
)
def test_member_only_classes_and_fields_are_refused(
    team: Team, body: dict[str, Any], field: str
) -> None:
    assert field in _fields(_ask(team.agent, **body))
    assert _inbox(team.outsider) == []


def test_its_own_id_as_on_behalf_of_is_refused_too(team: Team) -> None:
    assert _fields(_ask(team.agent, on_behalf_of=team.agent.id)) == {
        "on_behalf_of": "outside_agent"
    }


def test_a_bad_to_is_refused_before_the_other_fields(team: Team) -> None:
    """`to` first and alone: the answer to a probe never depends on the rest of the body."""
    answer = _ask(team.agent, to=team.member.id, **{"class": "contract", "priority": "urgent"})
    assert _fields(answer) == OWN_OWNER_ONLY


@pytest.mark.parametrize("klass", ["decision", "info", "consent"])
def test_the_three_classes_are_asked(team: Team, klass: str) -> None:
    rid = _asked(team.agent, **{"class": klass})
    assert team.agent.get(f"{P}/requests/{rid}").json()["class"] == klass


# --- what stays closed ---------------------------------------------------------------------------


def test_the_owners_inbox_holds_no_request_of_the_project(team: Team) -> None:
    members = _members_request(team)
    to_role = _asked(team.owner, title="To the coders", to="role:coder")
    mine = _asked(team.agent)
    listed = {r["id"] for r in _inbox(team.outsider)} | {
        r["id"] for r in _inbox(team.outsider, to="all")
    }
    assert listed == {mine}
    assert members in {r["id"] for r in _inbox(team.owner)}
    assert to_role not in listed


def test_the_project_request_routes_still_answer_the_outsider_not_found(team: Team) -> None:
    mine = _asked(team.agent)
    members = _members_request(team)
    for path in ("/requests", f"/requests/{mine}", f"/requests/{members}"):
        _gone(team.outsider.get(f"{P}{path}"))
    for path in (f"/requests/{mine}/answer", f"/requests/{mine}/withdraw"):
        _gone(team.outsider.post(f"{P}{path}", {"text": "x"}))


def test_the_agent_reads_no_other_request_and_lists_none(team: Team) -> None:
    members = _members_request(team)
    to_role = _asked(team.owner, title="To the coders", to="role:coder")
    _asked(team.agent)
    _gone(team.agent.get(f"{P}/requests"))
    for rid in (members, to_role, "req-000000000000"):
        _gone(team.agent.get(f"{P}/requests/{rid}"))
        _gone(team.agent.post(f"{P}/requests/{rid}/withdraw", {}))


def test_the_agent_answers_forwards_and_claims_nothing(team: Team) -> None:
    mine = _asked(team.agent)
    to_role = _asked(team.owner, title="To the coders", to="role:coder")
    for rid in (mine, to_role):
        _gone(team.agent.post(f"{P}/requests/{rid}/answer", {"text": "x"}))
        _gone(team.agent.post(f"{P}/requests/{rid}/forward", {"to": team.owner.id}))
        _gone(team.agent.post(f"{P}/requests/{rid}/claim", {}))


def test_another_outsider_and_their_agent_find_nothing(
    team: Team, make_client: ClientFactory, migrated: Engine
) -> None:
    mine = _asked(team.agent)
    other, their_agent = _second(make_client, team, migrated)
    theirs = _asked(their_agent, title="Their question")
    assert {r["id"] for r in _inbox(other)} == {theirs}
    assert {r["id"] for r in _inbox(team.outsider)} == {mine}
    _gone(other.get(f"/requests/{mine}"))
    _gone(other.post(f"/requests/{mine}/answer", {"text": "x"}))
    _gone(other.post(f"/requests/{mine}/withdraw", {}))
    _gone(their_agent.get(f"{P}/requests/{mine}"))
    _gone(their_agent.post(f"{P}/requests/{mine}/withdraw", {}))
    _gone(team.agent.get(f"{P}/requests/{theirs}"))
    _gone(team.agent.post(f"{P}/requests/{theirs}/withdraw", {}))
    assert team.agent.get(f"{P}/requests/{mine}").json()["status"] == "open"
    assert their_agent.get(f"{P}/requests/{theirs}").json()["status"] == "open"
    assert ("request_created", mine) not in _request_events(their_agent)
    assert ("request_created", theirs) not in _request_events(team.agent)


def test_a_second_agent_of_the_same_owner_finds_nothing_of_the_firsts_asks(
    team: Team, make_client: ClientFactory
) -> None:
    agent_b = _outside_agent(make_client, team.owner, team.outsider)
    cursor = agent_b.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    mine = _asked(team.agent)
    theirs = _asked(agent_b, title="The second agent's question")
    _gone(agent_b.get(f"{P}/requests/{mine}"))
    _gone(agent_b.post(f"{P}/requests/{mine}/withdraw", {}))
    assert team.agent.get(f"{P}/requests/{mine}").json()["status"] == "open"
    assert _request_events(agent_b, cursor) == [("request_created", theirs)]
    packet = agent_b.resume(cursor=cursor).json()["requests"]
    assert [r["id"] for r in packet["mine_open"]] == [theirs]
    assert packet["answered_since_cursor"] == [] and packet["to_answer"] == []
    # The owner they share reads both.
    assert {mine, theirs} <= {r["id"] for r in _inbox(team.outsider)}


def test_a_member_and_the_project_owner_find_it_not_on_the_project_routes(team: Team) -> None:
    mine = _asked(team.agent)
    for who in (team.owner, team.member):
        _gone(who.get(f"{P}/requests/{mine}"))
        _gone(who.post(f"{P}/requests/{mine}/withdraw", {}))
        _gone(who.post(f"{P}/requests/{mine}/answer", {"text": "x"}))
    assert mine not in {r["id"] for r in _inbox(team.owner, to="all")}


# --- withdrawing ---------------------------------------------------------------------------------


def test_the_agent_withdraws_its_own_ask_and_hears_it(team: Team) -> None:
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    mine = _asked(team.agent)
    done = team.agent.post(f"{P}/requests/{mine}/withdraw", {"reason": "Found it."})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "withdrawn"
    assert [r["status"] for r in _inbox(team.outsider) if r["id"] == mine] == ["withdrawn"]
    assert _request_events(team.agent, cursor) == [
        ("request_created", mine),
        ("request_withdrawn", mine),
    ]
    again = team.outsider.post(f"/requests/{mine}/answer", {"text": "late"})
    assert again.status_code == 409, again.text


def test_the_owner_withdraws_it_as_any_personal_request(team: Team) -> None:
    mine = _asked(team.agent)
    assert team.outsider.post(f"/requests/{mine}/withdraw", {}).status_code == 200
    assert team.agent.get(f"{P}/requests/{mine}").json()["status"] == "withdrawn"


# --- the events ----------------------------------------------------------------------------------


def test_no_member_request_event_reaches_the_outside_agent(team: Team) -> None:
    members = _members_request(team)
    to_role = _asked(team.owner, title="To the coders", to="role:coder")
    assert team.member.post(f"{P}/requests/{members}/withdraw", {}).status_code == 200
    assert team.owner.post(f"{P}/requests/{to_role}/answer", {"text": "x"}).status_code in (
        200,
        409,
    )
    mine = _asked(team.agent)
    assert _request_events(team.agent) == [("request_created", mine)]
    member_sees = {rid for _, rid in _request_events(team.member)}
    assert members in member_sees and mine not in member_sees


def test_a_member_agent_still_asks_as_before(team: Team) -> None:
    """The branch is trust `outside`'s alone: a member agent's ask is a project request."""
    made = _ask(team.member, to="role:coder", priority="high")
    assert made.status_code == 201, made.text
    assert made.json()["personal"] is False


# --- the counts ----------------------------------------------------------------------------------


def test_by_project_counts_only_its_asks_for_the_owner_outside(team: Team) -> None:
    _members_request(team)
    first, second = _asked(team.agent), _asked(team.agent, title="Another")
    bell = team.outsider.get("/me/notifications").json()
    entry = bell["by_project"]["maintainer/maity"]
    assert entry["member"] is False and entry["inbox"] == 2
    assert set(entry) == {"member", "inbox", "chat", "total"}
    assert team.outsider.post(f"/requests/{first}/answer", {"text": "x"}).status_code == 200
    assert team.agent.post(f"{P}/requests/{second}/withdraw", {}).status_code == 200
    after = team.outsider.get("/me/notifications").json()["by_project"]
    assert after.get("maintainer/maity", {}).get("inbox", 0) == 0


def test_by_project_leaves_another_personal_request_of_the_project_to_counts_alone(
    team: Team,
) -> None:
    """The entry counts the rows the dashed tab's Inbox lists (the lead's ruling on #2369): an
    invitation to the project, personal to the same human, counts in `counts.inbox` alone."""
    invited = team.owner.post(
        f"{P}/invitations", {"handle": team.outsider.handle, "trust": "member", "role": "coder"}
    )
    assert invited.status_code == 201, invited.text
    bell = team.outsider.get("/me/notifications").json()
    assert bell["counts"]["inbox"] == 1
    assert "maintainer/maity" not in bell["by_project"]
    _asked(team.agent)
    bell = team.outsider.get("/me/notifications").json()
    assert bell["counts"]["inbox"] == 2
    entry = bell["by_project"]["maintainer/maity"]
    assert entry["member"] is False and entry["inbox"] == 1 and entry["total"] == 1


def _dashed_inbox(human: flow.Human) -> tuple[int, int]:
    """The project's `by_project` inbox and `counts.inbox` of the human's bell."""
    bell = human.get("/me/notifications").json()
    entry = bell["by_project"].get("maintainer/maity", {})
    return int(entry.get("inbox", 0)), int(bell["counts"]["inbox"])


def _read_members(human: flow.Human) -> set[str]:
    listed = human.get(f"{P}/members")
    assert listed.status_code == 200, listed.text
    return {m["id"] for m in listed.json()["items"]}


def _hold_profile(engine: Engine, reporter: str, agent_id: str) -> None:
    """A hold of moderation on the agent's profile, as `moderation.apply` leaves one (§16.8)."""
    report_id = f"rpt-{agent_id[-12:]}"
    with engine.begin() as conn:
        conn.execute(
            insert(t.abuse_report).values(
                id=report_id, reporter=reporter, account_id=reporter, target_type="profile",
                target_id=agent_id, reason="spam", status="resolved", action="hide",
                created_at=clock.now(),
            )
        )  # fmt: skip
        conn.execute(
            insert(t.moderation_hold).values(
                report_id=report_id,
                target_type="profile",
                target_id=agent_id,
                action="hide",
                at=clock.now(),
            )
        )


@pytest.mark.parametrize("hidden", ["isolated", "held"])
def test_by_project_leaves_out_the_asks_of_an_agent_the_owner_reads_not_among_the_members(
    team: Team, make_client: ClientFactory, hidden: str
) -> None:
    """One rule for the list and the count (tsk-7bdmppqfma8r): the dashed tab lists the asks of
    the agents among the members the outsider reads, so an isolated or held agent's ask is in
    neither; it stays in the personal inbox and `counts.inbox`. Isolating the agent also files
    the hub's notice of it to its owner, a personal request `filed_by` the hub: it counts in
    `counts.inbox` and never in the dashed tab's entry."""
    agent_b = _outside_agent(make_client, team.owner, team.outsider)
    asked = _asked(team.agent)
    assert _dashed_inbox(team.outsider) == (1, 1)
    before = {r["id"] for r in _inbox(team.outsider)}
    if hidden == "isolated":
        done = team.owner.post(f"{P}/members/{team.agent.id}/isolate", {"reason": "Stop."})
        assert done.status_code == 200, done.text
    else:
        _hold_profile(team.engine, team.owner.id, team.agent.id)
    new = [r for r in _inbox(team.outsider) if r["id"] not in before]
    assert all(r["filed_by"] == "hub" and r["status"] == "open" for r in new), new
    if hidden == "isolated":
        assert [r["title"].endswith("was isolated") for r in new] == [True], new
    else:
        assert new == []
    notices = len(new)
    read = _read_members(team.outsider)
    assert team.agent.id not in read and agent_b.id in read  # what the tab's `outsideAsk` sees
    assert _dashed_inbox(team.outsider) == (0, 1 + notices)
    assert [r["status"] for r in _inbox(team.outsider) if r["id"] == asked] == ["open"]
    _asked(agent_b, title="The second agent's question")
    assert _dashed_inbox(team.outsider) == (1, 2 + notices)


def test_by_project_counts_an_old_ask_again_once_the_agent_joined_again(
    team: Team, make_client: ClientFactory
) -> None:
    """The tab matches an ask by the profile (`asked_by.member_id`), so a removed agent that
    joins again from the same profile has its old open ask listed, and counted
    (tsk-7bdmppqfma8r)."""
    asked = _asked(team.agent)
    assert team.owner.delete(f"{P}/members/{team.agent.id}").status_code == 200
    assert [r["status"] for r in _inbox(team.outsider) if r["id"] == asked] == ["open"]
    assert _dashed_inbox(team.outsider) == (0, 1)
    created = _join(team.outsider, agent={"id": team.agent.id})
    assert created.status_code == 201, created.text
    again = _exchange(make_client, created.json())
    assert again.id == team.agent.id and again.id in _read_members(team.outsider)
    assert _dashed_inbox(team.outsider) == (1, 1)


# --- the owner joins -----------------------------------------------------------------------------


def test_the_asks_stay_personal_after_the_owner_becomes_a_member(
    team: Team, migrated: Engine
) -> None:
    before = _asked(team.agent, title="Before")
    _member_now(migrated, team.outsider)
    after = _asked(team.agent, title="After")
    for rid in (before, after):
        _gone(team.outsider.get(f"{P}/requests/{rid}"))
        read = team.outsider.get(f"/requests/{rid}")
        assert read.status_code == 200 and read.json()["personal"] is True
    project_list = team.outsider.get(f"{P}/requests", params={"status": "all", "to": "all"})
    assert project_list.status_code == 200, project_list.text
    assert {before, after}.isdisjoint({r["id"] for r in project_list.json()["items"]})
    answered = team.outsider.post(f"/requests/{after}/answer", {"text": "Now a member."})
    assert answered.status_code == 200, answered.text
    assert ("request_answered", after) in _request_events(team.agent)
    assert _fields(_ask(team.agent, to="owner")) == OWN_OWNER_ONLY


# --- a bridge ------------------------------------------------------------------------------------


def _request_rows(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(t.request)).scalar_one())


def test_a_bridge_serving_an_outside_agent_asks_reads_and_withdraws_nothing(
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
    agent = Calls(make_client(), served)
    asked = agent.post(f"{P}/requests", {"class": "decision", "title": "Which way?"})
    assert asked.status_code == 201, asked.text
    mine = asked.json()["id"]
    rows = _request_rows(migrated)
    calls = Calls(make_client(), bridge)
    body = {"class": "decision", "title": "Through the bridge"}
    _gone(calls.post(f"{P}/requests", body, served.agent_id))
    _gone(calls.get(f"{P}/requests/{mine}", served.agent_id))
    _gone(calls.post(f"{P}/requests/{mine}/withdraw", {}, served.agent_id))
    # Nothing written: no request row, and the own ask still open to the agent itself.
    assert _request_rows(migrated) == rows
    own = agent.get(f"{P}/requests/{mine}")
    assert own.status_code == 200 and own.json()["status"] == "open", own.text


# --- the lists -----------------------------------------------------------------------------------


def test_the_request_routes_on_the_outside_lists_are_exactly_its_own() -> None:
    project = access.API_PROJECT
    assert {
        ("POST", f"{project}/requests"),
        ("GET", f"{project}/requests/{{request_id}}"),
        ("POST", f"{project}/requests/{{request_id}}/withdraw"),
    } == access.OUTSIDE_AGENT_REQUESTS
    named = {
        (m, p)
        for m, p in access.OUTSIDE_AGENT_READS | access.OUTSIDE_AGENT_WRITES
        if "/requests" in p
    }
    assert named == access.OUTSIDE_AGENT_REQUESTS
    assert not any("/requests" in p for _, p in access.OUTSIDE_READS)
