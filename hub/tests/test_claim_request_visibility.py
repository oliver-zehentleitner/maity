"""docs/api.md §6.5 with §2.3 "Outside" (tsk-5q5emh2nm61k, slice B, the lead's rulings of
2026-11-26): an outsider's claim request follows what its agent reads now. A card that
became `security` or held is not open to it on any confirmation path, its waiting request
settles once with that card, the owner's notice shows its recipient only what it reads now,
and the requester's own events reach it for a card it reads.

Every hidden case stands beside a visible one that the same call lets through."""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import claim_requests, clock, outsiders, probe, public_pages
from maity_hub import tables as t
from maity_hub.events import Actor, transaction
from maity_hub.routes.tasks import release_from_outside
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_claim_requests import (
    TASKS,
    P,
    _card,
    _events,
    _notices,
    _policy,
    _project_id,
    _reason,
    _requested,
    _row,
)
from tests.test_outside_reads import _hold_on
from tests.test_outsider_join import _outside_agent


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """A hub that serves public pages, without its probe or public-pages worker."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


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
    monkeypatch: pytest.MonkeyPatch,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
) -> flow.Agent:
    """An agent with trust `outside` from the real join and exchange."""
    monkeypatch.setattr(outsiders, "JOINS_ON", True)
    return _outside_agent(make_client, owner, outsider)


@pytest.fixture(autouse=True)
def labels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The label `security` through the API, as test_outside_agent_reads sets it: the labels
    §6.4 lists are `fix`, `feature` and `chore`, a card carries `security` from elsewhere."""
    from maity_hub import cards

    monkeypatch.setattr(cards, "LABELS", (*cards.LABELS, "security"))


def _label(engine: Engine, card: str, label: str | None) -> None:
    """The label written on the row alone, past every transition: what a re-check and the
    sweep must catch by themselves."""
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card).values(label=label))


def _confirm(who: flow.Human, card: str, request: dict[str, Any]) -> Any:
    return who.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})


def _agent_kinds(agent: flow.Agent) -> list[tuple[str, Any]]:
    read = agent.get(f"{P}/events", params={"after": 0})
    assert read.status_code == 200, read.text
    return [(e["kind"], e.get("payload") or {}) for e in read.json()["items"]]


# --- point 1: every confirmation re-checks what the agent reads ---------------------------


def test_confirm_on_a_card_that_became_security_is_not_open_to_outsiders(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    shown, hidden = _card(owner, "Shown"), _card(owner, "Hidden")
    keep, drop = _requested(agent, shown), _requested(agent, hidden)
    _label(migrated, hidden, "security")
    refused = _confirm(owner, hidden, drop)
    assert refused.status_code == 409, refused.text
    assert _reason(refused) == "not_open_to_outsiders"
    row = _row(migrated, drop["id"])
    assert (row.status, row.reason, row.pending) == ("declined", "not_open_to_outsiders", None)
    assert _confirm(owner, shown, keep).status_code == 200  # the visible control


def test_confirm_on_a_held_card_is_not_open_to_outsiders(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    with migrated.begin() as conn:
        _hold_on(conn, owner.id, card)
    refused = _confirm(owner, card, request)
    assert (refused.status_code, _reason(refused)) == (409, "not_open_to_outsiders")


def test_the_earlier_reason_keeps_its_place(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """A card that is hidden and taken is `taken`: the re-check's order stands (§6.5)."""
    card = _card(owner)
    request = _requested(agent, card)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card).values(status="cancelled"))
    _label(migrated, card, "security")
    refused = _confirm(owner, card, request)
    assert (refused.status_code, _reason(refused)) == (409, "taken")


def test_the_lapse_answer_re_checks_what_the_agent_reads(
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
    decision = _row(migrated, request["id"]).lapse_request_id
    assert decision is not None
    _label(migrated, card, "security")
    answered = owner.post(f"{P}/requests/{decision}/answer", {"reply_id": "confirm"})
    assert answered.status_code == 409, answered.text
    assert _reason(answered) == "not_open_to_outsiders"
    row = _row(migrated, request["id"])
    assert (row.status, row.reason) == ("declined", "not_open_to_outsiders")


# --- point 2: the hidden card settles its request once --------------------------------------


def test_a_security_label_settles_the_request_once_and_taking_it_off_gives_nothing(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    labelled = owner.patch(f"{TASKS}/{card}", {"label": "security"})
    assert labelled.status_code == 200, labelled.text
    row = _row(migrated, request["id"])
    assert (row.status, row.reason, row.decided_by) == ("declined", "not_open_to_outsiders", None)
    assert len(_events(migrated, "claim_declined")) == 1
    assert [n.claim_notice["reason"] for n in _notices(migrated)] == ["not_open_to_outsiders"]
    assert owner.patch(f"{TASKS}/{card}", {"label": None}).status_code == 200
    assert _row(migrated, request["id"]).status == "declined"  # nothing comes back
    gone = _confirm(owner, card, request)
    assert gone.status_code == 404, gone.text  # no request waits: the not-pending contract
    assert len(_events(migrated, "claim_declined")) == 1


def test_a_label_that_hides_nothing_leaves_the_request_waiting(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    assert owner.patch(f"{TASKS}/{card}", {"label": "fix"}).status_code == 200
    assert _row(migrated, request["id"]).pending is True


def test_a_moderation_hold_settles_the_request_in_its_transition(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    with transaction(migrated) as conn:
        _hold_on(conn, owner.id, card)
        release_from_outside(conn, card, Actor(None))  # as `moderation.apply` calls it
    row = _row(migrated, request["id"])
    assert (row.status, row.reason) == ("declined", "not_open_to_outsiders")


def test_a_policy_change_alone_keeps_its_semantics(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    _policy(owner, looking_for_coders="off")
    assert _row(migrated, request["id"]).pending is True  # declined only by a re-check


def test_the_sweep_settles_a_request_on_a_card_hidden_past_the_transition(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    shown, hidden = _card(owner, "Shown"), _card(owner, "Hidden")
    keep, drop = _requested(agent, shown), _requested(agent, hidden)
    _label(migrated, hidden, "security")
    claim_requests.sweep(migrated)
    claim_requests.sweep(migrated)  # a second pass settles nothing again
    assert _row(migrated, drop["id"]).reason == "not_open_to_outsiders"
    assert _row(migrated, keep["id"]).pending is True
    assert len(_events(migrated, "claim_declined")) == 1


def test_a_hidden_card_files_no_lapse_and_no_expired_notice(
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
    _label(migrated, card, "security")
    waiting = _row(migrated, request["id"])
    with transaction(migrated) as conn:
        claim_requests.lapse(conn, waiting)
    row = _row(migrated, request["id"])
    assert (row.lapse_request_id, row.reason) == (None, "not_open_to_outsiders")
    assert "expired" not in [n.claim_notice["reason"] for n in _notices(migrated)]


def test_hiding_a_lapsed_request_withdraws_its_decision_once(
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
    decision = _row(migrated, request["id"]).lapse_request_id
    assert owner.patch(f"{TASKS}/{card}", {"label": "security"}).status_code == 200
    with migrated.connect() as conn:
        status = conn.execute(select(t.request.c.status).where(t.request.c.id == decision)).scalar()
    assert status == "withdrawn"
    assert len(_events(migrated, "request_withdrawn")) == 1
    reasons = sorted(n.claim_notice["reason"] for n in _notices(migrated))
    assert reasons == ["expired", "not_open_to_outsiders"]


def test_a_confirmation_and_a_label_at_once_settle_the_request_once(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    answers: list[Any] = []
    start = threading.Barrier(2)

    def confirm() -> None:
        start.wait()
        answers.append(("confirm", _confirm(owner, card, request).status_code))

    def label() -> None:
        start.wait()
        answers.append(("label", owner.patch(f"{TASKS}/{card}", {"label": "security"}).status_code))

    runs = [threading.Thread(target=confirm), threading.Thread(target=label)]
    for run in runs:
        run.start()
    for run in runs:
        run.join()
    row = _row(migrated, request["id"])
    assert row.pending is None and row.status in ("confirmed", "declined"), answers
    if row.status == "declined":
        assert len(_events(migrated, "claim_declined")) == 1
    else:  # confirmed first: the label then releases the card from the agent
        assert _events(migrated, "claim_declined") == []
        assert owner.get(f"{TASKS}/{card}").json()["claim"] is None
    assert len(_notices(migrated)) == (1 if row.status == "declined" else 0)


def test_a_replayed_decline_settles_once(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    path = f"{TASKS}/{card}/claim/decline"
    body = {"request_id": request["id"], "reason": "declined"}
    key = {"X-CSRF-Token": owner.csrf, "Idempotency-Key": "decline-once-of-one-request"}
    first = owner.client.post(f"/api/v1{path}", json=body, headers=key)
    again = owner.client.post(f"/api/v1{path}", json=body, headers=key)
    assert (first.status_code, again.status_code) == (200, 200), again.text
    other = owner.post(path, body)
    assert other.status_code == 404, other.text
    assert len(_events(migrated, "claim_declined")) == 1
    assert len(_notices(migrated)) == 1


# --- point 3: the notice shows its recipient what it reads now -----------------------------


def _notice_read(outsider: flow.Human, notice_id: str) -> dict[str, Any]:
    read = outsider.get(f"/requests/{notice_id}")
    assert read.status_code == 200, read.text
    shown: dict[str, Any] = read.json()
    return shown


def _bell(outsider: flow.Human, notice_id: str) -> dict[str, Any]:
    listed = outsider.get("/me/notifications")
    assert listed.status_code == 200, listed.text
    [item] = [i for i in listed.json()["items"] if (i.get("target") or {}).get("id") == notice_id]
    found: dict[str, Any] = item
    return found


def test_a_notice_read_while_public_and_after_hiding(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Secret plan")
    request = _requested(agent, card)
    assert (
        owner.post(
            f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "not_a_fit"}
        ).status_code
        == 200
    )
    [notice] = _notices(migrated)
    shown = _notice_read(outsider, notice.id)  # the visible control
    assert (shown["task_id"], shown["title"]) == (card, "Claim request declined: Secret plan")
    assert shown["claim_notice"]["decided_by"] == "maintainer"
    assert "Secret plan" in _bell(outsider, notice.id)["title"]
    _label(migrated, card, "security")
    hidden = _notice_read(outsider, notice.id)
    assert (hidden["task_id"], hidden["task"], hidden["title"]) == (
        None,
        None,
        "Claim request declined",
    )
    assert hidden["claim_notice"] == {
        "claim_request_id": request["id"],
        "reason": "not_a_fit",
        "decided_by": None,
    }
    assert "Secret plan" not in _bell(outsider, notice.id)["title"]
    closed = outsider.post(f"/requests/{notice.id}/answer", {"reply_id": "seen"})
    assert closed.status_code == 200, closed.text
    assert "Secret plan" not in closed.text and card not in closed.text
    after = _notice_read(outsider, notice.id)
    assert (after["task_id"], after["task"]) == (None, None)
    with migrated.connect() as conn:
        stored = conn.execute(select(t.request).where(t.request.c.id == notice.id)).one()
    assert stored.task_id == card  # the internal record keeps its link
    assert stored.task_snapshot is None


def test_a_notice_closed_while_public_hides_its_snapshot_once_hidden(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Open plan")
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [notice] = _notices(migrated)
    closed = outsider.post(f"/requests/{notice.id}/answer", {"reply_id": "seen"})
    assert closed.status_code == 200, closed.text
    assert _notice_read(outsider, notice.id)["task"]["title"] == "Open plan"
    with migrated.begin() as conn:
        _hold_on(conn, owner.id, card)
    shown = _notice_read(outsider, notice.id)
    assert (shown["task_id"], shown["task"]) == (None, None)
    assert "Open plan" not in shown["title"]


def test_a_project_no_longer_public_hides_the_card_from_its_notice(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Inner work")
    _requested(agent, card)
    off = owner.patch(P, {"public_page": "off"})
    assert off.status_code == 200, off.text
    [notice] = _notices(migrated)
    assert notice.claim_notice["reason"] == "not_public"
    shown = _notice_read(outsider, notice.id)
    assert (shown["task_id"], shown["task"], shown["title"]) == (
        None,
        None,
        "Claim request declined",
    )
    assert "Inner work" not in _bell(outsider, notice.id)["title"]


def test_a_member_owner_keeps_the_notice_view(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    """The owner of the outside agent who is a member of the project reads the card: the
    notice keeps its view for it whatever the label."""
    factory.membership(
        migrated, _project_id(migrated), "coder", trust="member", human_id=outsider.id
    )
    card = _card(owner, "Member plan")
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [notice] = _notices(migrated)
    _label(migrated, card, "security")
    shown = _notice_read(outsider, notice.id)
    assert (shown["task_id"], shown["claim_notice"]["decided_by"]) == (card, "maintainer")


# --- point 4: the requester's own events ----------------------------------------------------


def test_the_requester_reads_its_events_for_a_card_it_reads_only(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    shown, hidden = _card(owner, "Shown"), _card(owner, "Hidden")
    keep, drop = _requested(agent, shown), _requested(agent, hidden)
    owner.post(f"{TASKS}/{shown}/claim/decline", {"request_id": keep["id"], "reason": "declined"})
    assert owner.patch(f"{TASKS}/{hidden}", {"label": "security"}).status_code == 200
    kinds = _agent_kinds(agent)
    mine = [(k, p.get("task_id")) for k, p in kinds if k in ("claim_requested", "claim_declined")]
    assert ("claim_requested", shown) in mine and ("claim_declined", shown) in mine
    assert all(task != hidden for _, task in mine), mine
    assert _row(migrated, drop["id"]).reason == "not_open_to_outsiders"
