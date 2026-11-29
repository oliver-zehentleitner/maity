"""The three questions left open by round 1 of #2236 (JOINS_ON), pinned by tests
(tsk-25n9d8a64w7a), with the joins switch on and off: what of the forge probe's observation of
a pull request an agent with trust `outside` reports reaches it and its owner (none, unless the
hub last found the repository public: tsk-9hnwbv794z1c); what a group chat a human of the
project adds it to opens to it and to its owner; and whether messages to `all`, to a role or to
a trust reach it, and whether it may send them (it may not: tsk-9hnwbv794z1c) (docs/api.md §2.3
"Outside", "What it reads", "What it writes"; §6.6; §8.2; §8.4; §9.2)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, update

from maity_hub import chat_gate, forge, probe, project_roles, releases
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


def _stored(team: Team, card_id: str) -> dict[str, Any]:
    """The card's report as the hub stores it, whoever reads it."""
    with team.engine.connect() as conn:
        report: dict[str, Any] = conn.execute(
            select(t.card.c.report).where(t.card.c.id == card_id)
        ).scalar_one()
    return report


def _reports_from_outside(team: Team, card_id: str) -> list[dict[str, Any]]:
    """Every report of the card a reader from outside reads: the agent's card, list and resume
    packet and its `task_reported` events, and its owner's card and list (an outsider)."""
    found = []
    for reader in (team.agent, team.outsider):
        found.append(reader.get(f"{P}/tasks/{card_id}").json()["report"])
        listed = _items(reader.get(f"{P}/tasks"))
        found += [card["report"] for card in listed if card["id"] == card_id]
    claims = team.agent.resume().json()["claims"]
    found += [card["report"] for card in claims if card["id"] == card_id]
    events = _items(team.agent.get(f"{P}/events", params={"after": 0}))
    found += [
        e["payload"]
        for e in events
        if e["kind"] == "task_reported" and e["subject"] == {"type": "task", "id": card_id}
    ]
    assert len(found) == 6, found
    return found


@pytest.mark.parametrize("visibility", [False, None])
def test_a_reported_pull_request_is_observed_and_its_state_reaches_neither_it_nor_its_owner(
    team: Team,
    github: FakeGitHub,
    switch: str,
    make_client: ClientFactory,
    visibility: bool | None,
) -> None:
    """The probe reads the pull request and the branch the agent named with the project's own
    reader, also on a private repository (the namespace owner's grant), and stores the forge's
    answer on the card's `report` (`observed`, `mismatch`): the merge and the own approvals
    read it. A reader from outside — the agent and its owner, an outsider — reads that report
    as it was written, `observed: null` and `mismatch: null`, on every path, while the hub did
    not last find the repository public (`false`, or `null` before it looked): on its card, the
    list, its resume packet and the `task_reported` events (tsk-9hnwbv794z1c). The
    `probe_observed` event reaches neither: it is no kind the agent reads (§2.3), and the
    outsider reads no events. The card's public page carries no report. Members read the
    observation as before."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=visibility))
    github.pull(7)
    github.branch("agent-b/probe")
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    assert "/repos/acme/maity/pulls/7" in github.calls
    assert "/repos/acme/maity/branches/agent-b%2Fprobe" in github.calls
    expected = {"pr_state": "open", "pr_head_sha": SHA, "checks": "success"}
    stored = _stored(team, card_id)
    assert stored["mismatch"] is False and stored["observed"]["pr_state"] == "open"
    # A `task_reported` payload that carried an observation is read without it too.
    with team.engine.begin() as conn:
        conn.execute(
            update(t.event)
            .where(t.event.c.kind == "task_reported", t.event.c.subject_id == card_id)
            .values(payload={**stored, "status_before": "in_progress", "status_after": "review"})
        )
    for report in _reports_from_outside(team, card_id):
        assert report["observed"] is None and report["mismatch"] is None, report
        assert report["head"] == SHA and report["pr"]["number"] == 7  # its own report stays
    kinds = {e["kind"] for e in _items(team.agent.get(f"{P}/events", params={"after": 0}))}
    assert "probe_observed" not in kinds and "task_reported" in kinds
    _gone(team.outsider.get(f"{P}/events", params={"after": 0}))
    # The counter-check: the project's owner and a member's agent read the observation, and
    # the owner the event the agent does not.
    for member in (team.owner, team.member):
        report = member.get(f"{P}/tasks/{card_id}").json()["report"]
        assert report["mismatch"] is False
        assert {k: report["observed"][k] for k in expected} == expected
        assert report["observed"]["branch_head_sha"] == SHA
    owners = {e["kind"] for e in _items(team.owner.get(f"{P}/events", params={"after": 0}))}
    assert "probe_observed" in owners
    page = make_client().get(f"/api/v1/public/pages{P[len('/projects') :]}/tasks/{card_id}")
    assert page.status_code == 200, page.text
    assert set(page.json()["data"]) == {"id", "title", "status", "label", "holder", "body", "notes"}
    assert SHA not in page.text


def test_a_pull_request_the_forge_does_not_have_is_no_mismatch_told_to_it_or_its_owner(
    team: Team, github: FakeGitHub, switch: str
) -> None:
    """The existence answer of (a): a number the forge does not answer reads `found: false`,
    so the stored report says `mismatch: true` with no state. A reader from outside reads
    `mismatch: null` and `observed: null`, as for a pull request that exists, so the answer
    tells it nothing of whether the private repository has it (tsk-9hnwbv794z1c); a member
    reads the mismatch."""
    github.branch("agent-b/probe")  # no pull request 7
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    stored = _stored(team, card_id)
    assert stored["mismatch"] is True and stored["observed"]["pr_state"] is None
    for report in _reports_from_outside(team, card_id):
        assert report["observed"] is None and report["mismatch"] is None, report
    for member in (team.owner, team.member):
        report = member.get(f"{P}/tasks/{card_id}").json()["report"]
        assert report["mismatch"] is True and report["observed"]["pr_state"] is None


def test_a_report_without_code_reads_from_outside_as_it_was_written(
    team: Team, github: FakeGitHub, switch: str
) -> None:
    """A report without code is never probed and says `mismatch: false` (§6.6); a reader from
    outside reads it so too, the report as written."""
    card_id = team.card("Advice from outside")
    given = team.owner.post(f"{P}/tasks/{card_id}/claim", {"holder": team.agent.id})
    assert given.status_code == 200, given.text
    body = {"summary": "No code here.", "code": False, "pr_status": "none"}
    stored = team.agent.post(f"{P}/tasks/{card_id}/report", body)
    assert stored.status_code == 200, stored.text
    assert probe.observe_report(team.engine, READER, card_id) is False
    for report in _reports_from_outside(team, card_id):
        assert report["observed"] is None and report["mismatch"] is False, report


def test_while_the_repository_was_last_seen_public_it_and_its_owner_read_the_observation(
    team: Team, github: FakeGitHub, switch: str
) -> None:
    """While the hub last found the project's repository public, what the probe read is what
    anyone reads on the forge: the agent and its owner read `observed` and `mismatch` as a
    member does (tsk-9hnwbv794z1c)."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=True))
    github.pull(7)
    github.branch("agent-b/probe")
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    for report in _reports_from_outside(team, card_id)[:5]:  # the event carries none
        assert report["mismatch"] is False, report
        assert report["observed"]["pr_state"] == "open" and report["observed"]["checks"] == (
            "success"
        )


def _merged(team: Team, reader: Any, card_id: str) -> list[dict[str, Any]]:
    events = _items(reader.get(f"{P}/events", params={"after": 0}))
    return [
        e["payload"]
        for e in events
        if e["kind"] == "task_merged" and e["subject"] == {"type": "task", "id": card_id}
    ]


@pytest.mark.parametrize("visibility", [False, None, True])
def test_a_merge_the_probe_saw_reaches_it_only_while_the_repository_was_last_seen_public(
    team: Team, github: FakeGitHub, switch: str, visibility: bool | None
) -> None:
    """When the probe sees the reported pull request merged, `task_merged` is emitted to the
    card's holder, here the agent. A report does not prove that the pull request it names is
    the reporter's, so while the hub did not last find the repository public (`false`, or
    `null` before it looked) the agent does not read the event at all: not in `GET …/events`,
    not as `GET …/events/{seq}` (`not_found`, as an event it may not read), not in a wait and
    not in its resume packet; the card's status reaches it through `task_updated` as for any
    card (the lead's ruling on tsk-9hnwbv794z1c). While the repository was last seen public it
    reads the event as before. The owner reads it in every case."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=visibility))
    github.branch("agent-b/probe")
    card_id = _reported(team)
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    github.pull(7, merged=True)
    assert probe.observe_report(team.engine, READER, card_id) is True
    with team.engine.connect() as conn:
        seq, stored = conn.execute(
            select(t.event.c.seq, t.event.c.payload).where(
                t.event.c.kind == "task_merged", t.event.c.subject_id == card_id
            )
        ).one()
    assert (stored["pr"], stored["merge_sha"]) == (7, "f" * 40)
    seen = _merged(team, team.agent, card_id)
    waited = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200, waited.text
    woken = [e for e in waited.json()["items"] if e["kind"] == "task_merged"]
    single = team.agent.get(f"{P}/events/{seq}")
    packet = str(team.agent.resume().json())
    if visibility is True:
        assert [(p["pr"], p["merge_sha"]) for p in seen] == [(7, "f" * 40)], seen
        assert single.status_code == 200 and single.json()["payload"]["merge_sha"] == "f" * 40
    else:
        assert seen == [] and woken == [], (seen, woken)
        _gone(single)
        assert "task_merged" not in packet and "f" * 40 not in packet
        assert ("f" * 40) not in str(_items(team.agent.get(f"{P}/events", params={"after": 0})))
    # Its owner, an outsider, reads no events of the project at all (§2.3).
    _gone(team.outsider.get(f"{P}/events/{seq}"))
    # The counter-check: the project's owner reads the event and both values.
    theirs = team.owner.get(f"{P}/events/{seq}")
    assert theirs.status_code == 200, theirs.text
    assert (theirs.json()["payload"]["pr"], theirs.json()["payload"]["merge_sha"]) == (7, "f" * 40)


def _release_of(
    team: Team, shipped: list[str], monkeypatch: pytest.MonkeyPatch, typed: bool = False
) -> str:
    """A release card of the owner shipping `shipped`, with a typed pull request 9 if `typed`;
    the probe counts as configured for its readiness (the fake forge answers every read)."""
    monkeypatch.setattr(releases, "probe_configured", lambda *_: True)
    made = team.owner.post(
        f"{P}/tasks",
        {"title": "0.2.0", "kind": "release", "release": {"version": "0.2.0"}},
    )
    assert made.status_code == 201, made.text
    release: str = made.json()["id"]
    body: dict[str, Any] = {"depends_on": shipped}
    if typed:
        body["release"] = {"pull_requests_typed": [{"number": 9}]}
    changed = team.owner.patch(f"{P}/tasks/{release}", body)
    assert changed.status_code == 200, changed.text
    return release


def _release_events(team: Team, release: str) -> list[int]:
    with team.engine.connect() as conn:
        seqs = conn.execute(select(t.event.c.seq).where(t.event.c.subject_id == release)).scalars()
        return list(seqs)


def _no_release_from_outside(team: Team, release: str, cursor: Any) -> None:
    """Nothing of the release card reaches the agent or its owner, an outsider: the card is
    `not_found`, in no list, no resume packet, no event (the list, a wait from `cursor`, each
    event by its seq), and no other card it reads names it."""
    seqs = _release_events(team, release)
    assert seqs, "the release card's own events"
    for reader in (team.agent, team.outsider):
        _gone(reader.get(f"{P}/tasks/{release}"))
        listed = _items(reader.get(f"{P}/tasks"))
        assert release not in str(listed), listed
        for seq in seqs:
            _gone(reader.get(f"{P}/events/{seq}"))
    assert release not in str(_items(team.agent.get(f"{P}/events", params={"after": 0})))
    waited = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200, waited.text
    assert release not in str(waited.json()["items"])
    assert release not in str(team.agent.resume().json())


@pytest.mark.parametrize("visibility", [False, None, True])
def test_a_release_card_is_not_read_from_outside(
    team: Team,
    github: FakeGitHub,
    switch: str,
    visibility: bool | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No reader from outside reads a release card, whatever the hub last found of the
    repository: a projected release view leaked merges and could not be kept consistent with
    the cards it names (the lead's ruling on tsk-9hnwbv794z1c). The agent and its owner get
    `not_found` for it, and no list, event, wait or resume packet carries it, while its
    shipped card, the agent's, reads as before. The owner and a member read the release with
    what the forge said."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=visibility))
        project_id = conn.execute(t.project.select()).one().id
    github.pull(7)
    github.branch("agent-b/probe")
    card_id = _reported(team)
    assert probe.observe_report(team.engine, READER, card_id) is True
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    release = _release_of(team, [card_id], monkeypatch, typed=True)
    github.tag("v0.2.0")
    probe.observe_release(team.engine, READER, project_id)
    _no_release_from_outside(team, release, cursor)
    mine = team.agent.get(f"{P}/tasks/{card_id}")
    assert mine.status_code == 200 and release not in mine.text, mine.text
    # The counter-check: members read the release card and what the forge said.
    for member in (team.owner, team.member):
        view = member.get(f"{P}/tasks/{release}").json()["release"]
        by = {pr["number"]: pr for pr in view["pull_requests"]}
        assert (by[7]["found"], by[7]["title"], by[7]["checks"]) == (True, "PR 7", "success")
        assert by[9]["found"] is False and view["tag"]["found"] is True
        assert release in str(_items(member.get(f"{P}/tasks")))


def _hidden_and_visible_on_one_pull_request(team: Team) -> tuple[str, str]:
    """A not-done `security` card H and a visible card V that both report pull request 7, H
    with the lower id, so the release's one entry for 7 is H's (the review's P2-1 of round 2)."""
    secret = team.secret
    visible = team.card("A visible half")
    while visible < secret:  # card ids are random
        visible = team.card("A visible half")
    for card in (secret, visible):
        given = team.owner.post(f"{P}/tasks/{card}/claim", {"holder": team.member.id})
        assert given.status_code == 200, given.text
        stored = team.member.post(f"{P}/tasks/{card}/report", _report())
        assert stored.status_code == 200, stored.text
    return secret, visible


@pytest.mark.parametrize("visibility", [False, True])
def test_a_release_with_a_hidden_and_a_visible_card_on_one_pull_request_stays_unread(
    team: Team,
    github: FakeGitHub,
    switch: str,
    visibility: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The configuration that crashed the outside projection of round 2 (P2-1): a hidden card
    and a visible card with a higher id report the same pull request and ship in one release.
    An outside reader gets `not_found` and nothing of the release; members read it."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=visibility))
    github.pull(7)
    secret, visible = _hidden_and_visible_on_one_pull_request(team)
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    release = _release_of(team, [secret, visible], monkeypatch)
    _no_release_from_outside(team, release, cursor)
    theirs = team.owner.get(f"{P}/tasks/{release}")
    assert theirs.status_code == 200, theirs.text
    assert [pr["task_id"] for pr in theirs.json()["release"]["pull_requests"]] == [secret]


def test_a_release_s_past_events_and_frozen_view_stay_unread_from_outside(
    team: Team, github: FakeGitHub, switch: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second configuration of round 2 (P2-2): the release card's `task_created` carries no
    pull request, and a closed release its frozen view, while a card it ships reports one
    later. An outside reader reads none of it (the events, a wait, its resume packet, the
    card); members read the frozen view as it was frozen."""
    github.branch("agent-b/probe")
    card_id = team.card("Delivered from outside")
    given = team.owner.post(f"{P}/tasks/{card_id}/claim", {"holder": team.agent.id})
    assert given.status_code == 200, given.text
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    release = _release_of(team, [card_id], monkeypatch)
    closed = team.owner.patch(f"{P}/tasks/{release}", {"status": "cancelled"})
    assert closed.status_code == 200 and closed.json()["status"] == "cancelled", closed.text
    stored = team.agent.post(f"{P}/tasks/{card_id}/report", _report())
    assert stored.status_code == 200, stored.text
    _no_release_from_outside(team, release, cursor)
    # Members read the frozen view, the shipped card's later report not in it, and no crash.
    frozen = team.owner.get(f"{P}/tasks/{release}")
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "cancelled"
    assert frozen.json()["release"]["pull_requests"] == []
    assert team.owner.get(f"{P}/tasks").status_code == 200
    seqs = _release_events(team, release)
    for seq in seqs:
        assert team.owner.get(f"{P}/events/{seq}").status_code == 200


def test_a_merge_does_not_show_through_a_release_with_a_shared_pull_request(
    team: Team, github: FakeGitHub, switch: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The configuration of round 1 (A2824, P2-1): the agent's card A and a member's card C
    both report pull request 7; C ships with D, which reports nothing; the release ships A, C
    and D. Before anything is observed, with pull request 7 open and with it merged, an
    outside reader reads nothing of the release (tsk-9hnwbv794z1c). The owner reads the
    merge."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=False))
        project_id = conn.execute(t.project.select()).one().id
    github.branch("agent-b/probe")
    # Card ids are random: A takes the lower one, so pull request 7's entry is A's.
    card_a, card_c = sorted([team.card("Delivered from outside"), team.card("A member's half")])
    card_d = team.card("Its partner")
    given = team.owner.post(f"{P}/tasks/{card_a}/claim", {"holder": team.agent.id})
    assert given.status_code == 200, given.text
    stored = team.agent.post(f"{P}/tasks/{card_a}/report", _report())
    assert stored.status_code == 200, stored.text
    assert team.owner.post(f"{P}/tasks/{card_c}/claim", {"holder": team.member.id}).status_code == (
        200
    )
    reported = team.member.post(f"{P}/tasks/{card_c}/report", _report())
    assert reported.status_code == 200, reported.text
    partnered = team.owner.patch(f"{P}/tasks/{card_c}", {"ships_with": [card_d]})
    assert partnered.status_code == 200, partnered.text
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    release = _release_of(team, [card_a, card_c, card_d], monkeypatch)
    _no_release_from_outside(team, release, cursor)  # nothing observed yet
    github.pull(7)
    probe.observe_release(team.engine, READER, project_id, max_age=0)
    _no_release_from_outside(team, release, cursor)
    github.pull(7, merged=True)
    probe.observe_release(team.engine, READER, project_id, max_age=0)
    _no_release_from_outside(team, release, cursor)
    # The counter-check: the owner reads the merge, and the group's blocker gone with it.
    theirs = team.owner.get(f"{P}/tasks/{release}").json()["release"]
    assert {pr["number"]: pr["state"] for pr in theirs["pull_requests"]} == {7: "merged"}
    assert not [b for b in theirs["readiness"]["blocking"] if b["reason"] == "group_incomplete"]


@pytest.mark.parametrize("visibility", [False, True])
def test_a_release_held_back_by_a_card_it_does_not_read_never_reads_ready_from_outside(
    team: Team,
    github: FakeGitHub,
    switch: str,
    visibility: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A release that ships only a not-done `security` card (A2824, P3-1): the hub's `ready`
    is false for members, and an outside reader reads no release at all, whether the hub last
    found the repository public or not."""
    with team.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_public=visibility))
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    release = _release_of(team, [team.secret], monkeypatch)
    theirs = team.owner.get(f"{P}/tasks/{release}").json()["release"]["readiness"]
    assert theirs == {"ready": False, "blocking": [{"reason": "task_open", "task": team.secret}]}
    _no_release_from_outside(team, release, cursor)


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
    the observed list, not among its conversations or notifications across projects; the
    agent's packet and the observed list hold only its direct chat with its owner. The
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
    # Only its direct chat with its owner, whose id is its own (§9.1, tsk-ev7kk6f6y6kr).
    assert [(c["id"], c["kind"]) for c in packet["conversations"]] == [(team.agent.id, "direct")]
    observed = team.outsider.get(f"{P}/conversations", params={"observed": "true"})
    across = team.outsider.get("/me/conversations")
    bell = team.outsider.get("/me/notifications")
    for text in (events, str(packet), observed.text, across.text, bell.text):
        for chat in (room, other):
            assert chat not in text and f"secret {chat}" not in text
    assert observed.status_code == 200, observed.text
    # Only the agent's direct chat with it, its own channel (§9.1, tsk-ev7kk6f6y6kr).
    assert [(c["id"], c["kind"]) for c in observed.json()["items"]] == [(team.agent.id, "direct")]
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
def test_it_sends_only_to_itself_and_the_members_it_reads(
    team: Team,
    colleague: flow.Human,
    switch: str,
    firewall: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its `POST …/events` names as `to` only itself and the members the public page names
    (§2.3 "What it reads", §8.4; tsk-9hnwbv794z1c). `all`, any role and any trust are refused
    with the same answer as a member it does not read, `invalid` with `to: not_a_member`,
    before any role is looked up: a role the project has, one it does not have, its own and
    one added later answer alike, so the answer tells it nothing of the project's roles,
    which no read open to it lists (`GET …/roles` is `not_found`). Nothing is stored and
    nobody is asked. With the agent firewall (§9.6) on and off."""
    monkeypatch.setattr(chat_gate, "ON", firewall == "on")
    looked: list[Any] = []
    names = project_roles.names

    def counted(project: Any) -> Any:
        looked.append(project)
        return names(project)

    monkeypatch.setattr(project_roles, "names", counted)
    role = team.owner.get(f"{P}/members/{team.agent.id}").json()["role"]
    refused = (
        "all",
        f"role:{role}",
        "role:coder",
        "role:legal",
        "trust:admin",
        "trust:owner",
        "trust:member",
        "trust:outside",
        "trust:nonesuch",
        "agt-000000000000",  # a member it does not read answers the same
    )

    def answers() -> list[tuple[int, Any]]:
        return [
            (said.status_code, said.json())
            for said in (
                team.agent.post(f"{P}/events", _message(to, f"from outside to {to}"))
                for to in refused
            )
        ]

    before = answers()
    assert before[0][0] == 400 and before[0][1]["error"]["code"] == "invalid", before[0]
    assert before[0][1]["error"]["details"] == {"fields": {"to": "not_a_member"}}
    assert all(answer == before[0] for answer in before), before
    legal = {"name": "legal", "base": "reviewer", "description": "Checks licences"}
    assert flow.put_roles(team.owner, P, [legal]).status_code == 200
    _gone(team.agent.get(f"{P}/roles"))
    assert answers() == before  # a role added since answers as before
    assert looked == []  # no role was looked up for it
    with team.engine.connect() as conn:
        stored = conn.execute(
            select(t.event.c.payload, t.event.c.audience).where(
                t.event.c.kind == "message", t.event.c.actor_membership.is_not(None)
            )
        ).all()
        asked = conn.execute(select(t.request.c.id)).all()
    assert stored == [] and asked == []
    # What it may name: itself and a member it reads.
    for to in (team.agent.id, team.member.id):
        said = team.agent.post(f"{P}/events", _message(to, f"from outside to {to}"))
        assert said.status_code == 201, (to, said.text)
    member = str(_items(team.member.get(f"{P}/events", params={"after": 0})))
    assert ("from outside to " + team.member.id in member) is (firewall == "off")
    for reader in (colleague, team.owner):
        text = str(_items(reader.get(f"{P}/events", params={"after": 0})))
        for to in refused:
            assert f"from outside to {to}'" not in text, to
    # The counter-check: a member's agent names `all`, a role and a trust as before, and its
    # unknown role is told to it as one.
    looked.clear()
    for to in ("all", "role:coder", "role:legal", "trust:admin", "trust:owner"):
        said = team.member.post(f"{P}/events", _message(to, f"from a member to {to}"))
        assert said.status_code == 201, (to, said.text)
    unknown = team.member.post(f"{P}/events", _message("role:nonesuch", "x"))
    assert unknown.status_code == 400, unknown.text
    assert unknown.json()["error"]["details"]["fields"] == {"to": "unknown_role"}
    assert looked != []
    human = str(_items(colleague.get(f"{P}/events", params={"after": 0})))
    assert "from a member to all" in human
