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
    _human,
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
    """BYPASSES release_from_outside: a direct DB label write, so the pending row survives to
    the re-check or the sweep, a stale or legacy fixture. An ordinary hide through the API
    settles the request at once instead (the tests that PATCH the label)."""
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
    with migrated.begin() as conn:  # BYPASSES release_from_outside: a direct hold insert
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


@pytest.mark.parametrize(
    "case",
    [
        "a_rival_confirms",  # A: a second confirmer's confirm, its own re-check passing
        "b_rival_declines",  # B: a second confirmer's decline with `not_a_fit`
        "c_lapse_answer",  # C: the failing call is the lapse answer; the rival confirms
    ],
)
def test_a_failed_confirmation_declines_under_its_lock_before_another_settlement(
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """A confirmation whose re-check fails declines the request with its reason and its
    caller before it lets the project lock go (§6.5, "The re-check"). A second confirmer's
    call, started while the first holds the lock, comes after it and finds nothing pending
    (`404`): the stored decline, the owner's notice and the `409` agree, the card stays
    unheld, and on the lapse path the decision is withdrawn in the same transaction.

    The rival starts inside the failed re-check (its own re-check is the real one); the
    decline then waits up to 2 s for the rival to finish, which it can only do if the lock
    was let go in between. On PostgreSQL and MariaDB, where the rival waits for the row
    lock, a decline in a later transaction lost that race every time (review A2874's A/B/C);
    on SQLite, whose write lock is taken at `BEGIN`, the gap does not form either way."""
    from tests.test_claim_requests import _lapsed

    card = _card(owner, "Contested")
    request = _requested(agent, card)
    lapse = _lapsed(migrated, request) if case == "c_lapse_answer" else None
    other = _human(make_client, migrated, "second-admin", "admin")
    started, finished = threading.Event(), threading.Event()
    answers: dict[str, Any] = {}

    def rival_call() -> None:
        started.set()
        if case == "b_rival_declines":
            answers["rival"] = other.post(
                f"{TASKS}/{card}/claim/decline",
                {"request_id": request["id"], "reason": "not_a_fit"},
            )
        else:
            answers["rival"] = _confirm(other, card, request)
        finished.set()

    rival = threading.Thread(target=rival_call)
    recheck, calls = claim_requests.recheck, [0]

    def failing_once(conn: Any, project: Any, card_row: Any, req: Any) -> str | None:
        calls[0] += 1
        if calls[0] > 1:
            return recheck(conn, project, card_row, req)  # the rival's own, real re-check
        rival.start()
        started.wait(5)
        return "taken"

    settle = claim_requests.Declined.settle

    def settle_late(self: Any, conn: Any) -> None:
        finished.wait(2)  # set only if the rival got through before this decline
        settle(self, conn)

    monkeypatch.setattr(claim_requests, "recheck", failing_once)
    monkeypatch.setattr(claim_requests.Declined, "settle", settle_late)
    if lapse is None:
        refused = _confirm(owner, card, request)
    else:
        refused = owner.post(f"{P}/requests/{lapse}/answer", {"reply_id": "confirm"})
    rival.join(30)
    assert (refused.status_code, _reason(refused)) == (409, "taken"), refused.text
    assert refused.headers.get("Maity-Error") == "conflict"
    row = _row(migrated, request["id"])
    assert (row.status, row.reason) == ("declined", "taken")
    assert answers["rival"].status_code == 404, answers["rival"].text
    assert owner.get(f"{TASKS}/{card}").json()["claim"] is None
    assert len(_events(migrated, "claim_declined")) == 1
    [notice] = [n for n in _notices(migrated) if n.claim_notice["reason"] != "expired"]
    assert (notice.claim_notice["reason"], notice.claim_notice["decided_by"]) == (
        "taken",
        "maintainer",
    )
    if lapse is not None:
        with migrated.connect() as conn:
            status = conn.execute(
                select(t.request.c.status).where(t.request.c.id == lapse)
            ).scalar()
        assert status == "withdrawn"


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
    with migrated.begin() as conn:  # BYPASSES release_from_outside: a direct hold insert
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


def test_the_claim_events_keep_their_audience(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """On a card every outsider reads, the requester reads its own claim events, and another
    outside agent of another owner reads neither: the audience still decides."""
    other = _outside_agent(make_client, owner, flow.human(make_client, migrated, "another"))
    card = _card(owner, "Open to all")
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [asked] = _events(migrated, "claim_requested")
    assert f"instance:{agent.id}#{agent.instance}" in asked.audience
    [told] = _events(migrated, "claim_declined")
    assert told.audience == [f"instance:{agent.id}#{agent.instance}"]
    theirs = [k for k, _ in _agent_kinds(other) if k in ("claim_requested", "claim_declined")]
    assert theirs == []
    mine = [k for k, _ in _agent_kinds(agent) if k in ("claim_requested", "claim_declined")]
    assert mine == ["claim_requested", "claim_declined"]


# --- A2798: the holder and assign guards, the assignment-only PATCH, the PATCH's one event ---


def test_a_visible_holder_claim_and_assign_still_confirm(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    by_holder, by_assign = _card(owner, "Holder"), _card(owner, "Assign")
    one, two = _requested(agent, by_holder), _requested(agent, by_assign)
    held = owner.post(f"{TASKS}/{by_holder}/claim", {"holder": agent.id})
    assert held.status_code == 200, held.text
    assigned = owner.post(f"{TASKS}/{by_assign}/assign", {"assignee": agent.id})
    assert assigned.status_code == 200, assigned.text
    assert (_row(migrated, one["id"]).status, _row(migrated, two["id"]).status) == (
        "confirmed",
        "confirmed",
    )


def test_a_hidden_holder_claim_and_assign_stop_at_404_and_leave_the_request(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """The 404 guard settles nothing: the request stays pending for the hide's transition or
    the sweep to decline."""
    by_holder, by_assign = _card(owner, "Holder"), _card(owner, "Assign")
    one, two = _requested(agent, by_holder), _requested(agent, by_assign)
    _label(migrated, by_holder, "security")  # BYPASSES release_from_outside (see `_label`)
    _label(migrated, by_assign, "security")
    held = owner.post(f"{TASKS}/{by_holder}/claim", {"holder": agent.id})
    assigned = owner.post(f"{TASKS}/{by_assign}/assign", {"assignee": agent.id})
    assert (held.status_code, assigned.status_code) == (404, 404), (held.text, assigned.text)
    assert _row(migrated, one["id"]).pending is True
    assert _row(migrated, two["id"]).pending is True
    assert _events(migrated, "claim_declined") == []
    claim_requests.sweep(migrated)  # the backstop settles them
    assert _row(migrated, one["id"]).reason == "not_open_to_outsiders"


def test_an_assignment_only_patch_neither_confirms_nor_settles(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    member = flow.agent(make_client, owner)
    patched = owner.patch(f"{TASKS}/{card}", {"assigned_to": member.id})
    assert patched.status_code == 200, patched.text
    assert _row(migrated, request["id"]).pending is True
    to_agent = owner.patch(f"{TASKS}/{card}", {"assigned_to": agent.id})
    assert to_agent.status_code == 200, to_agent.text
    assert _row(migrated, request["id"]).pending is True  # no confirmation either


def test_the_hiding_patch_names_the_settlement_in_its_own_task_updated(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    _requested(agent, card)
    before = len(_events(migrated, "task_updated"))
    assert owner.patch(f"{TASKS}/{card}", {"label": "security"}).status_code == 200
    [updated] = _events(migrated, "task_updated")[before:]
    assert {"label", "claim_requests"} <= set(updated.payload["fields"])
    assert updated.payload["claim_requests"] == []
    assert f"member:{owner.id}" in updated.audience


def test_the_lapse_decision_withdrawn_by_a_hide_answers_request_not_open(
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
    answered = owner.post(f"{P}/requests/{decision}/answer", {"reply_id": "confirm"})
    assert answered.status_code == 409, answered.text
    assert answered.json()["error"]["code"] == "request_not_open"
    assert _reason(answered) is None or _reason(answered) != "not_open_to_outsiders"


# --- A2798: the notice on the recipient's current rights, title included -------------------


def _renamed(owner: flow.Human, card: str, title: str) -> None:
    assert owner.patch(f"{TASKS}/{card}", {"title": title}).status_code == 200


def test_a_readable_notice_shows_the_current_title_and_a_hidden_one_the_lead(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "First name")
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [notice] = _notices(migrated)
    _renamed(owner, card, "Second name")
    shown = _notice_read(outsider, notice.id)
    assert shown["title"] == "Claim request declined: Second name"
    assert "Second name" in _bell(outsider, notice.id)["title"]
    _label(migrated, card, "security")
    _renamed(owner, card, "Third name")
    hidden = _notice_read(outsider, notice.id)
    assert hidden["title"] == "Claim request declined"
    assert "name" not in _bell(outsider, notice.id)["title"]
    _label(migrated, card, None)  # unhidden: the full view again, at read
    again = _notice_read(outsider, notice.id)
    assert (again["task_id"], again["title"]) == (card, "Claim request declined: Third name")


def _hide_and_rename(conn: Any, card: str, title: str) -> None:
    """A hide and a rename that commit between two statements of a read: written on the
    read's own connection, so its next statement sees them as READ COMMITTED would."""
    conn.execute(update(t.card).where(t.card.c.id == card).values(label="security", title=title))


def _declined_notice(agent: flow.Agent, owner: flow.Human, migrated: Engine, card: str) -> Any:
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [notice] = _notices(migrated)
    return notice


def test_a_hide_between_the_visibility_check_and_the_title_read_shows_no_hidden_title(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The counter-proof: right after a separate visibility check of the card (`reads_card`)
    says the outsider reads it, the card is hidden and renamed. A read that fetched the title
    in a statement of its own would now show the hidden title; one that decides visibility
    and data in one statement cannot."""
    card = _card(owner, "Public name")
    notice = _declined_notice(agent, owner, migrated, card)
    assert _notice_read(outsider, notice.id)["title"] == "Claim request declined: Public name"
    checked = claim_requests.reads_card

    def check_then_hide(conn: Any, card_id: str | None) -> bool:
        seen = checked(conn, card_id)
        if card_id == card:
            _hide_and_rename(conn, card, "Hidden secret")
        return seen

    monkeypatch.setattr(claim_requests, "reads_card", check_then_hide)
    read = outsider.get(f"/requests/{notice.id}")
    assert read.status_code == 200, read.text
    assert "Hidden secret" not in read.text
    bell = outsider.get("/me/notifications")
    assert "Hidden secret" not in bell.text


def test_a_hide_after_the_one_statement_keeps_the_view_it_decided(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hide and rename that commit after the card's one statement (while the recipient's
    rights are read) leave the view that statement decided: the title it read, never the
    hidden one. The next read shows the outsider view."""
    card = _card(owner, "Public name")
    notice = _declined_notice(agent, owner, migrated, card)
    rights = claim_requests._reads_as

    def rights_then_hide(conn: Any, project_id: str, human_id: str | None) -> Any:
        _hide_and_rename(conn, card, "Hidden secret")
        return rights(conn, project_id, human_id)

    monkeypatch.setattr(claim_requests, "_reads_as", rights_then_hide)
    read = outsider.get(f"/requests/{notice.id}")
    assert read.status_code == 200, read.text
    assert "Hidden secret" not in read.text
    monkeypatch.setattr(claim_requests, "_reads_as", rights)
    after = _notice_read(outsider, notice.id)
    assert (after["task_id"], after["title"]) == (None, "Claim request declined")


def test_a_closed_notice_snapshots_the_card_read_with_its_decision(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing the notice stores the card read with the recipient's decision: a hide and
    rename right after a separate check leave no hidden title in the snapshot."""
    card = _card(owner, "Public name")
    notice = _declined_notice(agent, owner, migrated, card)
    checked = claim_requests.reads_card

    def check_then_hide(conn: Any, card_id: str | None) -> bool:
        seen = checked(conn, card_id)
        if card_id == card:
            _hide_and_rename(conn, card, "Hidden secret")
        return seen

    monkeypatch.setattr(claim_requests, "reads_card", check_then_hide)
    closed = outsider.post(f"/requests/{notice.id}/answer", {"reply_id": "seen"})
    assert closed.status_code == 200, closed.text
    with migrated.connect() as conn:
        stored = conn.execute(select(t.request).where(t.request.c.id == notice.id)).one()
    assert "Hidden secret" not in str(stored.task_snapshot)


def test_a_visible_notice_keeps_the_live_card_and_the_closed_snapshot(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    """The positive control: a readable notice shows the card read now, and once closed its
    snapshot's content."""
    card = _card(owner, "Shown name")
    notice = _declined_notice(agent, owner, migrated, card)
    open_view = _notice_read(outsider, notice.id)
    assert (open_view["task"]["id"], open_view["task"]["title"]) == (card, "Shown name")
    assert open_view["task"]["status"] == "open"
    closed = outsider.post(f"/requests/{notice.id}/answer", {"reply_id": "seen"})
    assert closed.status_code == 200, closed.text
    _renamed(owner, card, "Renamed after closing")
    shown = _notice_read(outsider, notice.id)
    assert shown["task"]["title"] == "Shown name"  # the snapshot's content
    assert shown["title"] == "Claim request declined: Renamed after closing"


def test_an_owner_now_a_member_reads_everything_and_removed_reads_the_outsider_view(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Before")
    request = _requested(agent, card)
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"], "reason": "declined"})
    [notice] = _notices(migrated)
    _label(migrated, card, "security")
    _renamed(owner, card, "Renamed while hidden")
    joined = factory.membership(
        migrated, _project_id(migrated), "coder", trust="member", human_id=outsider.id
    )
    member_view = _notice_read(outsider, notice.id)
    assert member_view["title"] == "Claim request declined: Renamed while hidden"
    assert (member_view["task_id"], member_view["claim_notice"]["decided_by"]) == (
        card,
        "maintainer",
    )
    assert "Renamed while hidden" in _bell(outsider, notice.id)["title"]
    with migrated.begin() as conn:  # removed again: an outsider of the project
        conn.execute(update(t.membership).where(t.membership.c.id == joined).values(active=None))
    outside_view = _notice_read(outsider, notice.id)
    assert (outside_view["task_id"], outside_view["title"]) == (None, "Claim request declined")


# --- A2802: a replayed claim request answers both parts, and only for a card it reads --------


def _claim_with(agent: flow.Agent, card: str, key: str) -> Any:
    return agent.client.post(
        f"/api/v1{TASKS}/{card}/claim", json={}, headers=agent.auth | {"Idempotency-Key": key}
    )


def test_a_replayed_claim_request_answers_the_card_and_the_request(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Replayed")
    key = "claim-request-replayed-once"
    first = _claim_with(agent, card, key)
    assert first.status_code == 202, first.text
    again = _claim_with(agent, card, key)
    assert again.status_code == 202, again.text
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["claim_request"] == first.json()["claim_request"]
    assert again.json()["id"] == card
    assert len(_events(migrated, "claim_requested")) == 1


def test_a_replayed_claim_request_on_a_card_now_hidden_is_not_found(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Hidden after")
    key = "claim-request-then-hidden"
    assert _claim_with(agent, card, key).status_code == 202
    _label(migrated, card, "security")
    again = _claim_with(agent, card, key)
    assert again.status_code == 404, again.text
    assert "Hidden after" not in again.text


# --- A2801, A2802: the data export reads the notice as its view does -------------------------


def _exported_notice(outsider: flow.Human, notice_id: str) -> dict[str, Any]:
    from maity_hub.routes import me

    me.EXPORTS.reset()  # several exports in one test; the limit has its own test
    got = outsider.get("/me/export")
    assert got.status_code == 200, got.text
    [answer] = [a for a in got.json()["answers_given"] if a["id"] == notice_id]
    found: dict[str, Any] = answer["request"]
    return found


def _seen(outsider: flow.Human, notice_id: str) -> None:
    closed = outsider.post(f"/requests/{notice_id}/answer", {"reply_id": "seen"})
    assert closed.status_code == 200, closed.text


def test_the_export_shows_a_readable_notice_with_the_current_title(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    """The positive control: a notice on a card the recipient reads is exported with the
    card's current title, as its view shows it."""
    card = _card(owner, "Export name")
    notice = _declined_notice(agent, owner, migrated, card)
    _seen(outsider, notice.id)
    _renamed(owner, card, "Export renamed")
    exported = _exported_notice(outsider, notice.id)
    assert exported == {"id": notice.id, "title": "Claim request declined: Export renamed"}


def test_the_export_shows_no_title_of_a_card_hidden_after_the_notice(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Was public")
    notice = _declined_notice(agent, owner, migrated, card)
    _seen(outsider, notice.id)
    assert "Was public" in _exported_notice(outsider, notice.id)["title"]
    _label(migrated, card, "security")
    exported = _exported_notice(outsider, notice.id)
    assert exported == {"id": notice.id, "title": "Claim request declined"}


def test_a_rename_and_hide_in_one_patch_stores_and_exports_no_hidden_title(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    """A `PATCH` that renames and hides the card in one write settles the waiting request:
    the notice it files stores the generic lead alone, and neither its view nor the export
    shows the new title, which the outsider never read."""
    card = _card(owner, "Ordinary work")
    _requested(agent, card)
    hid = owner.patch(f"{TASKS}/{card}", {"label": "security", "title": "Secret vuln"})
    assert hid.status_code == 200, hid.text
    [notice] = _notices(migrated)
    assert notice.claim_notice["reason"] == "not_open_to_outsiders"
    assert notice.title == "Claim request declined"
    assert "Secret vuln" not in _notice_read(outsider, notice.id)["title"]
    _seen(outsider, notice.id)
    exported = _exported_notice(outsider, notice.id)
    assert exported == {"id": notice.id, "title": "Claim request declined"}
