"""The three questions left open by round 1 of #2236 (JOINS_ON), each pinned as the hub answers
it today (tsk-25n9d8a64w7a), with the joins switch on and off: what of the forge probe's
observation of a pull request an agent with trust `outside` reports reaches it and its owner;
what a group chat a human of the project adds it to opens to it and to its owner; and whether
messages to `all`, to a role or to a trust reach it, and whether it may send them (docs/api.md
§2.3 "Outside", "What it reads", "What it writes"; §6.6; §8.2; §9.2)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, update

from maity_hub import chat_gate, forge, probe
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_outside_agent_reads import Team
from tests.test_outside_agent_reads import labels as labels  # noqa: F401  (fixtures)
from tests.test_outside_agent_reads import team as team  # noqa: F401
from tests.test_outside_agent_writes import switch as switch  # noqa: F401
from tests.test_outsider_join import NOT_FOUND, P
from tests.test_outsider_join import make_client as make_client  # noqa: F401
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401
from tests.test_probe import READER, REPO, SHA, FakeGitHub, _report


def _gone(answer: Any) -> None:
    assert (answer.status_code, answer.json()) == (404, NOT_FOUND), answer.text


def _items(answer: Any) -> list[dict[str, Any]]:
    assert answer.status_code == 200, answer.text
    found: list[dict[str, Any]] = answer.json()["items"]
    return found


# --- (a) the probe on a pull request an agent with trust `outside` reports ----------------------


@pytest.fixture
def github(team: Team, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """The project's repository on the forge, read by a source that covers it (the operator's
    token for a public one, the namespace owner's grant for a private one): the fake answers
    every read, as such a source would."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_url=REPO["url"], repository_public=False))
    fake = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: fake(path))
    monkeypatch.setattr(forge.Forge, "_require_public", lambda _self, _repository: None)
    return fake


def _reported(team: Team) -> str:
    """A card a human hands the agent, and its report naming pull request 7 and its branch."""
    card_id = team.card("Delivered from outside")
    given = team.owner.post(f"{P}/tasks/{card_id}/claim", {"holder": team.agent.id})
    assert given.status_code == 200, given.text
    stored = team.agent.post(f"{P}/tasks/{card_id}/report", _report())
    assert stored.status_code == 200, stored.text
    assert stored.json()["report"]["observed"] is None  # the probe runs after the write
    return card_id


def test_a_reported_pull_request_is_observed_and_its_state_is_on_the_card_it_and_its_owner_read(
    team: Team, github: FakeGitHub, switch: str, make_client: ClientFactory
) -> None:
    """Today: the probe reads the pull request and the branch the agent named with the
    project's own reader, whatever the hub last found of the repository's visibility, and
    stores the forge's answer on the card's `report` (`observed`, `mismatch`). The agent reads
    it on its card, and so does its owner, an outsider, through the outsider's card read. The
    `probe_observed` event reaches neither: it is no kind the agent reads (§2.3), and the
    outsider reads no events. The card's public page carries no report.

    Open for launch (tsk-25n9d8a64w7a, (a)): where that reader covers a private repository
    (the namespace owner's grant), `observed` hands an agent the hub did not choose, and its
    owner, the state, head and checks of a pull request or branch of a private repository,
    and `mismatch` whether one exists, for any number or branch name it reports."""
    github.pull(7)
    github.branch("agent-b/probe")
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    assert "/repos/acme/maity/pulls/7" in github.calls
    assert "/repos/acme/maity/branches/agent-b%2Fprobe" in github.calls
    expected = {"pr_state": "open", "pr_head_sha": SHA, "checks": "success"}
    for reader in (team.agent, team.outsider):
        report = reader.get(f"{P}/tasks/{card_id}").json()["report"]
        assert report["mismatch"] is False
        assert {k: report["observed"][k] for k in expected} == expected
        assert report["observed"]["branch_head_sha"] == SHA
    kinds = {e["kind"] for e in _items(team.agent.get(f"{P}/events", params={"after": 0}))}
    assert "probe_observed" not in kinds and "task_reported" in kinds
    _gone(team.outsider.get(f"{P}/events", params={"after": 0}))
    # The counter-check: the project's owner reads the event the agent does not.
    owners = {e["kind"] for e in _items(team.owner.get(f"{P}/events", params={"after": 0}))}
    assert "probe_observed" in owners
    page = make_client().get(f"/api/v1/public/pages{P[len('/projects') :]}/tasks/{card_id}")
    assert page.status_code == 200, page.text
    assert set(page.json()["data"]) == {"id", "title", "status", "label", "holder", "body", "notes"}
    assert SHA not in page.text


def test_a_pull_request_the_forge_does_not_have_is_told_to_it_as_a_mismatch(
    team: Team, github: FakeGitHub, switch: str
) -> None:
    """The existence answer of (a): a number the forge does not answer reads `found: false`,
    so the card the agent reads says `mismatch: true` with no state, where an existing one says
    `false`."""
    github.branch("agent-b/probe")  # no pull request 7
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    report = team.agent.get(f"{P}/tasks/{card_id}").json()["report"]
    assert report["mismatch"] is True and report["observed"]["pr_state"] is None


# --- (b) a group chat a human of the project adds it to -----------------------------------------


@pytest.fixture
def colleague(team: Team, make_client: ClientFactory) -> flow.Human:
    """A human of the project with trust `member`, beside its owner."""
    human = flow.human(make_client, team.engine, "colleague")
    with team.engine.connect() as conn:
        project_id = conn.execute(t.project.select()).one().id
    factory.membership(team.engine, project_id, "member", human_id=human.id)
    return human


@pytest.mark.parametrize("firewall", ["on", "off"])
def test_a_human_puts_it_in_a_group_chat_which_opens_nothing_to_it_or_its_owner(
    team: Team,
    colleague: flow.Human,
    switch: str,
    firewall: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Today: a human of the project, a member as well as its owner, may name it as a
    participant, at creation and later; the chat lists it. It reads none of it, through the
    chat routes, the events, its resume packet or a wait, and posts nothing there (`not_found`;
    a chat message through `POST …/events` is `invalid` as for a chat it is not in). Its
    owner, an outsider, reads it along nowhere: not in the chat routes (`not_found`), not in
    the observed list, not among its conversations or notifications across projects. The
    existing tests pin the same from each side
    (`test_outside_agent_reads.test_a_group_chat_it_was_added_to_is_closed_to_it_for_reads_and_
    writes`, `test_outside_agent_writes.test_a_group_chat_it_was_put_in_does_not_open_to_its_
    owner`); this one adds the member's add, the later add and the reads across projects, with
    the agent firewall (§9.6) on and off."""
    monkeypatch.setattr(chat_gate, "ON", firewall == "on")
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    made = colleague.post(
        f"{P}/conversations", {"title": "Backroom", "participants": [team.agent.id]}
    )
    assert made.status_code == 201, made.text
    room = made.json()["id"]
    later = team.owner.post(
        f"{P}/conversations", {"title": "Later", "participants": [colleague.id]}
    )
    assert later.status_code == 201, later.text
    other = later.json()["id"]
    added = team.owner.post(f"{P}/conversations/{other}/participants", {"member_id": team.agent.id})
    assert added.status_code == 200, added.text
    for chat in (room, other):
        listed = colleague.get(f"{P}/conversations/{chat}").json()["participants"]
        assert team.agent.id in {p["member_id"] for p in listed}  # it is in both
        said = colleague.post(f"{P}/conversations/{chat}/messages", {"body": f"secret {chat}"})
        assert said.status_code == 201, said.text
        for tail in ("", "/messages"):
            _gone(team.agent.get(f"{P}/conversations/{chat}{tail}"))
            _gone(team.outsider.get(f"{P}/conversations/{chat}{tail}"))
        _gone(team.agent.post(f"{P}/conversations/{chat}/messages", {"body": "hello"}))
    waited = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200 and waited.json()["items"] == []
    events = str(_items(team.agent.get(f"{P}/events", params={"after": 0})))
    packet = team.agent.resume().json()
    assert packet["conversations"] == []
    observed = team.outsider.get(f"{P}/conversations", params={"observed": "true"})
    across = team.outsider.get("/me/conversations")
    bell = team.outsider.get("/me/notifications")
    for text in (events, str(packet), observed.text, across.text, bell.text):
        for chat in (room, other):
            assert chat not in text and f"secret {chat}" not in text
    assert observed.status_code == 200 and observed.json()["items"] == []
    assert across.status_code == 200 and bell.status_code == 200
    # The counter-check: the member reads the chat it made.
    assert colleague.get(f"{P}/conversations/{room}/messages").status_code == 200


# --- what ends its credential (the docs of tsk-25n9d8a64w7a, item 1) ----------------------------


def test_neither_it_nor_its_owner_from_outside_revokes_its_credential_in_the_project(
    team: Team, switch: str
) -> None:
    """Today: the agent's revoke of its own credential is on its list and refused as any
    agent's (`credentials:admin`, a human's scope); its owner, an outsider, has no such call in
    the project (`access.OWNER_CALLS`), so the project's revoke answers it `not_found`. The
    project's admins revoke it, and its owner ends it by deleting the profile
    (`test_outside_agent_reads.test_the_cascade_removes_a_membership_from_outside_that_is_not_
    isolated`)."""
    path = f"{P}/credentials/{team.agent.credential_id}/revoke"
    own = team.agent.post(path, {})
    assert own.status_code == 403, own.text
    assert own.json()["error"]["details"] == {"scope": "credentials:admin"}
    _gone(team.outsider.post(path, {}))
    assert team.agent.get(f"{P}/tasks").status_code == 200  # still its credential
    revoked = team.owner.post(path, {})  # the counter-check: the project's owner revokes it
    assert revoked.status_code == 200, revoked.text
    assert team.agent.get(f"{P}/tasks").status_code == 401


# --- (c) messages to `all`, to a role, to a trust -----------------------------------------------


def _message(to: str, body: str) -> dict[str, Any]:
    return {"kind": "message", "type": "notice", "to": to, "body": body}


def test_no_message_reaches_it_to_all_a_role_a_trust_or_itself(team: Team, switch: str) -> None:
    """Today: an agent with trust `outside` reads no `message` event (§2.3, `events.
    OUTSIDE_CARD_KINDS` and `OUTSIDE_OWN_KINDS`), whether it goes to `all`, to its role, to a
    trust or to the agent itself, and none wakes its wait or reaches its resume packet. A
    card's note is how the project tells it something."""
    role = team.owner.get(f"{P}/members/{team.agent.id}").json()["role"]
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    sent = {}
    for to in ("all", f"role:{role}", "trust:admin", "trust:owner", team.agent.id):
        said = team.owner.post(f"{P}/events", _message(to, f"news for {to}"))
        assert said.status_code == 201, (to, said.text)
        sent[to] = said.json()["seq"]
    waited = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200 and waited.json()["items"] == []
    seen = _items(team.agent.get(f"{P}/events", params={"after": 0}))
    assert "message" not in {e["kind"] for e in seen}
    for to, seq in sent.items():
        _gone(team.agent.get(f"{P}/events/{seq}"))
        assert f"news for {to}" not in str(seen)
    assert "news for" not in str(team.agent.resume().json())
    # The counter-check: the member's agent of the same role reads `all` and the role.
    theirs = str(_items(team.member.get(f"{P}/events", params={"after": 0})))
    assert "news for all" in theirs and f"news for role:{role}" in theirs


@pytest.mark.parametrize("firewall", ["on", "off"])
def test_it_may_send_to_all_to_a_role_and_to_a_trust(
    team: Team,
    colleague: flow.Human,
    switch: str,
    firewall: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Today: its `POST …/events` takes `all`, a role and a trust as `to`, as a member's agent's
    does; only a member or instance it names is held to the public page (§2.3 "What it
    reads"). The humans those tokens name read it at once. Another owner's agent reads it at
    once while the agent firewall is off (`MAITY_AGENT_FIREWALL`, off unless switched on);
    with it on, only on its owner's yes (§9.6): the message waits for it and its owner gets one
    `chat_access` request for the outsider's side. A role is checked against the project's
    roles, so `unknown_role` tells it whether the project has a role of that name, one of its
    own included, which no read open to it lists (`GET …/roles` is `not_found`)."""
    monkeypatch.setattr(chat_gate, "ON", firewall == "on")
    for to in ("all", "role:coder", "trust:admin", "trust:owner"):
        said = team.agent.post(f"{P}/events", _message(to, f"from outside to {to}"))
        assert said.status_code == 201, (to, said.text)
    unknown = team.agent.post(f"{P}/events", _message("role:legal", "x"))
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["error"]["details"]["fields"] == {"to": "unknown_role"}
    legal = {"name": "legal", "base": "reviewer", "description": "Checks licences"}
    assert flow.put_roles(team.owner, P, [legal]).status_code == 200
    _gone(team.agent.get(f"{P}/roles"))
    known = team.agent.post(f"{P}/events", _message("role:legal", "x"))
    assert known.status_code == 201, known.text
    human = str(_items(colleague.get(f"{P}/events", params={"after": 0})))
    assert "from outside to all" in human
    owners = str(_items(team.owner.get(f"{P}/events", params={"after": 0})))
    for to in ("all", "role:coder", "trust:admin", "trust:owner"):
        assert f"from outside to {to}" in owners, to
    member = str(_items(team.member.get(f"{P}/events", params={"after": 0})))
    with team.engine.connect() as conn:
        audiences = list(
            conn.execute(
                select(t.event.c.audience)
                .where(t.event.c.kind == "message", t.event.c.actor_membership.is_not(None))
                .order_by(t.event.c.seq)
            ).scalars()
        )
        asked = conn.execute(select(t.request.c.to_human, t.request.c.proposal)).all()
    mine = f"member:{team.agent.id}"
    held = [f"held:{team.member.id}"] if firewall == "on" else []
    assert audiences == [
        ["all", mine, *held],
        ["role:coder", mine, *held],
        ["trust:admin", mine],
        ["trust:owner", mine],
        ["role:legal", mine],
    ]
    if firewall == "off":  # the member's agent reads both and nobody is asked
        assert "from outside to all" in member and "from outside to role:coder" in member
        assert asked == []
    else:  # held for its owner's yes, who is asked once for the outsider's side
        assert "from outside to" not in member
        assert [(r.to_human, r.proposal["kind"], r.proposal["side"]) for r in asked] == [
            (team.owner.id, "chat_access", team.outsider.id)
        ]
