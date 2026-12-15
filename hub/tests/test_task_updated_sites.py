"""Each writer of `task_updated` (§8.2): its payload as it is written, keys in their order
where the database keeps it, its audience, actor and subject: `fields`, the new value of
each changed field but `body`, `history` and `project_state`, the seat reset after a removal
and the jour fixe redaction included. The close paths and the parent's `children` are
pinned in `test_card_close_paths.py`, the merge's close in `test_merged_closes.py`, the
signatures in `test_card_approvals.py` and the links in `test_board.py`."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import cards, claim_requests, seats
from maity_hub import tables as t
from maity_hub.events import Actor, transaction
from maity_hub.jourfixe import redaction
from maity_hub.routes.tasks import release_from_outside, status_moved
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_card_close_paths import (
    events_after,
    keeps_key_order,
    membership_of,
    newest,
    row,
)

BASE = "/projects/maintainer/maity/tasks"
ACTOR = Actor(membership_id=None, report_id="rpt-pinned")


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    person = flow.human(make_client, migrated)
    flow.project(person, "maity")
    return person


def updated(engine: Engine, seq: int, card_id: str | None = None) -> list[Any]:
    return [
        e
        for e in events_after(engine, seq)
        if e.kind == "task_updated" and (card_id is None or e.subject_id == card_id)
    ]


def check(event: Any, card_id: str, payload: dict[str, Any], engine: Engine) -> None:
    """The event's subject and payload, the keys in this order where it is kept."""
    assert (event.subject_type, event.subject_id) == ("task", card_id)
    assert event.payload == payload
    if keeps_key_order(engine):
        assert list(event.payload) == list(payload)


def _world(engine: Engine, **card: Any) -> SimpleNamespace:
    """A project, its human creator and one card of theirs, outside any route."""
    project_id = factory.project(engine)
    human_id = factory.human(engine)
    member = factory.membership(engine, project_id, "member", human_id=human_id)
    card_id = factory.card(engine, project_id, member, **card)
    return SimpleNamespace(project=project_id, human=human_id, member=member, card=card_id)


# --- the card routes ------------------------------------------------------------------------


def test_a_mirrored_edge_tells_the_other_card(owner: flow.Human, migrated: Engine) -> None:
    first = owner.post(BASE, {"title": "One"}).json()
    other = owner.post(BASE, {"title": "Two"}).json()
    near = owner.post(BASE, {"title": "Three"}).json()
    me = membership_of(migrated, owner.id)
    for field, partner in (("ships_with", other), ("related", near)):
        before = newest(migrated)
        changed = owner.patch(f"{BASE}/{first['id']}", {field: [partner["id"]]})
        assert changed.status_code == 200, changed.text
        [told] = updated(migrated, before, partner["id"])
        check(
            told,
            partner["id"],
            {
                "id": partner["id"],
                "fields": [field],
                field: [first["id"]],
                "history": [],
                "project_state": "build",
            },
            migrated,
        )
        assert told.audience == [f"member:{owner.id}"]
        assert told.actor_membership == me


def test_a_patch_names_its_fields_and_carries_no_body(owner: flow.Human, migrated: Engine) -> None:
    card = owner.post(BASE, {"title": "Before", "body": "old body"}).json()
    before = newest(migrated)
    body = {"title": "After", "body": "new body", "label": "fix"}
    changed = owner.patch(f"{BASE}/{card['id']}", body)
    assert changed.status_code == 200, changed.text
    [told] = updated(migrated, before, card["id"])
    history = told.payload["history"]
    assert isinstance(history, list) and len(history) == 3
    check(
        told,
        card["id"],
        {
            "title": "After",
            "label": "fix",
            "id": card["id"],
            "fields": ["body", "label", "title"],
            "history": history,
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [f"member:{owner.id}"]
    assert told.actor_membership == membership_of(migrated, owner.id)


def test_a_move_tells_each_card_whose_rank_changed(owner: flow.Human, migrated: Engine) -> None:
    first = owner.post(BASE, {"title": "One"}).json()
    second = owner.post(BASE, {"title": "Two"}).json()
    before = newest(migrated)
    moved = owner.post(f"{BASE}/{second['id']}/move", {"before": first["id"]})
    assert moved.status_code == 200, moved.text
    told = updated(migrated, before)
    assert told and second["id"] in [e.subject_id for e in told]
    for event in told:
        check(
            event,
            event.subject_id,
            {
                "id": event.subject_id,
                "fields": ["rank"],
                "rank": row(migrated, event.subject_id).rank,
                "history": [],
                "project_state": "build",
            },
            migrated,
        )
        assert event.audience == [f"member:{owner.id}"]
        assert event.actor_membership == membership_of(migrated, owner.id)


def test_a_checklist_tick_tells_the_release(owner: flow.Human, migrated: Engine) -> None:
    settings = {"settings": {"release_checklist": ["CHANGELOG has a section"]}}
    assert owner.patch("/projects/maintainer/maity", settings).status_code == 200
    created = owner.post(
        BASE, {"title": "1.0.0", "kind": "release", "release": {"version": "1.0.0"}}
    )
    assert created.status_code == 201, created.text
    card = created.json()
    item = card["release"]["checklist"][0]["id"]
    before = newest(migrated)
    ticked = owner.post(f"{BASE}/{card['id']}/checklist/{item}", {"done": True})
    assert ticked.status_code == 200, ticked.text
    [told] = updated(migrated, before, card["id"])
    release = told.payload["release"]
    assert release["checklist"][0]["done"] is True
    check(
        told,
        card["id"],
        {
            "id": card["id"],
            "fields": ["release"],
            "release": release,
            "history": [],
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [f"member:{owner.id}"]
    assert told.actor_membership == membership_of(migrated, owner.id)


# --- status_moved (§6.4) --------------------------------------------------------------------


@pytest.mark.parametrize("settled", [None, ["member:hum-confirmer", "member:hum-x"]])
def test_a_status_moved_under_another_event(migrated: Engine, settled: list[str] | None) -> None:
    world = _world(migrated, status="open")
    before = newest(migrated)
    with transaction(migrated) as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == world.card)).one()
        status_moved(conn, card, "build", ACTOR, settled=settled)
    [told] = updated(migrated, before)
    payload: dict[str, Any] = {
        "id": world.card,
        "fields": ["status"] if settled is None else ["claim_requests", "status"],
        "status": "open",
        **({"claim_requests": []} if settled is not None else {}),
        "history": [],
        "project_state": "build",
    }
    check(told, world.card, payload, migrated)
    readers = [f"member:{world.human}", *(settled or [])]
    assert told.audience == [*readers, f"watchers:{world.card}"]
    assert (told.actor_membership, told.actor_report_id) == (None, "rpt-pinned")


# --- an outsider's assignment ended (§2.3 "Outside") ----------------------------------------


def test_an_outsider_assignment_ended_names_the_old_assignee_before_the_watchers(
    migrated: Engine,
) -> None:
    project_id = factory.project(migrated)
    creator = factory.human(migrated)
    creator_member = factory.membership(migrated, project_id, "member", human_id=creator)
    outsider = factory.agent(migrated, project_id, creator, "coder", trust="outside")
    card_id = factory.card(
        migrated,
        project_id,
        creator_member,
        label="security",
        assigned_to=outsider.membership_id,
        contract={"watchers": ["hum-watching"]},
    )
    before = newest(migrated)
    with transaction(migrated) as conn:
        assert release_from_outside(conn, card_id, ACTOR) is True
    [told] = updated(migrated, before, card_id)
    history = told.payload["history"]
    assert isinstance(history, list) and len(history) == 1
    check(
        told,
        card_id,
        {
            "assigned_to": None,
            "id": card_id,
            "fields": ["assigned_to"],
            "history": history,
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [
        f"member:{creator}",
        f"member:{outsider.agent_id}",
        "member:hum-watching",
    ]
    assert (told.actor_membership, told.actor_report_id) == (None, "rpt-pinned")


# --- signatures dropped, a claim request settled --------------------------------------------


def test_a_dropped_signature_tells_the_card(migrated: Engine) -> None:
    gone = {"by": "hum-gone", "at": "2026-12-01T00:00:00Z", "revision": 1}
    world = _world(migrated, status="review", approvals={"review": gone, "test": None})
    before = newest(migrated)
    with transaction(migrated) as conn:
        cards.drop_signatures(conn, world.project, "hum-gone", ACTOR)
    [told] = updated(migrated, before)
    check(
        told,
        world.card,
        {
            "id": world.card,
            "fields": ["approvals"],
            "approvals": {"review": None, "test": None},
            "history": [],
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [f"member:{world.human}"]
    assert (told.actor_membership, told.actor_report_id) == (None, "rpt-pinned")


def test_a_settled_claim_request_tells_the_readers_and_the_confirmers(migrated: Engine) -> None:
    world = _world(migrated)
    before = newest(migrated)
    with transaction(migrated) as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == world.project)).one()
        confirmers = ["member:hum-confirmer", f"member:{world.human}"]
        claim_requests.settled_event(conn, project, world.card, confirmers, ACTOR)
    [told] = updated(migrated, before)
    check(
        told,
        world.card,
        {
            "id": world.card,
            "fields": ["claim_requests"],
            "claim_requests": [],
            "history": [],
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [f"member:{world.human}", "member:hum-confirmer"]
    assert (told.actor_membership, told.actor_report_id) == (None, "rpt-pinned")


# --- the hub's own edits after a removal and a redaction ------------------------------------


def test_a_removed_arbiter_resets_the_card_with_an_empty_history(migrated: Engine) -> None:
    """§6.2, §8.2: the reset is the hub's own change, an event and no history entry (§6.15),
    so its `history` is empty, as for every such change."""
    project_id = factory.project(migrated)
    creator = factory.human(migrated)
    creator_member = factory.membership(migrated, project_id, "member", human_id=creator)
    arbiter = factory.agent(migrated, project_id, creator, "coder")
    contract: dict[str, Any] = {
        "arbiter": arbiter.agent_id,
        "state": "proposed",
        "watchers": [],
        "path": None,
        "section": None,
    }
    card_id = factory.card(migrated, project_id, creator_member, kind="contract", contract=contract)
    deciders = ["member:hum-decider", f"member:{creator}"]
    before = newest(migrated)
    with transaction(migrated) as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        removed = conn.execute(
            select(t.membership).where(t.membership.c.id == arbiter.membership_id)
        ).one()
        seats._reset_card_arbiters(
            conn,
            project,
            arbiter.agent_id,
            removed,
            {"contract_arbiter": "trust:admin"},
            deciders,
            ACTOR,
        )
    [told] = updated(migrated, before)
    check(
        told,
        card_id,
        {
            "id": card_id,
            "fields": ["contract"],
            "contract": {**contract, "arbiter": "trust:admin"},
            "history": [],
            "project_state": "build",
        },
        migrated,
    )
    assert told.audience == [f"member:{creator}", "member:hum-decider"]
    assert (told.actor_membership, told.actor_report_id) == (None, "rpt-pinned")


@pytest.mark.parametrize("hub_title", [True, False])
def test_a_redacted_proposal_card_carries_its_new_title_and_the_project_state(
    migrated: Engine, hub_title: bool
) -> None:
    """§20.8, §8.2: the placeholder title as the new value of `title`, never the body, an
    empty `history` (the hub's own edit) and `project_state`. A title a person edited since
    is left, and the event names `body` alone."""
    title = "The proposal" if hub_title else "Renamed by a person"
    world = _world(migrated, title=title, body="the hub's body")
    before = newest(migrated)
    mark = {"at": "2026-12-01T00:00:00Z", "by": "hum-redactor", "reason": "private"}
    texts = ("The proposal", "private reason", "the hub's body", "the placeholder body")
    with transaction(migrated) as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == world.card)).one()
        redaction._redact_card(conn, card, texts, mark, None)
    told = updated(migrated, before)
    assert len(told) == 1
    payload: dict[str, Any] = {
        **({"title": redaction.REDACTED_TITLE} if hub_title else {}),
        "id": world.card,
        "fields": ["body", "title"] if hub_title else ["body"],
        "history": [],
        "project_state": "build",
    }
    check(told[0], world.card, payload, migrated)
    assert told[0].audience == [f"member:{world.human}"]
    assert told[0].actor_membership is None and told[0].actor_report_id is None


def test_a_proposal_titled_as_the_placeholder_already_changes_only_its_body(
    migrated: Engine,
) -> None:
    """§20.8: an adoption copies a proposal's title as it is, the placeholder included; a
    redaction changes no field to the value it holds, so the event names `body` alone and
    carries no `title`."""
    placeholder = redaction.REDACTED_TITLE
    world = _world(migrated, title=placeholder, body="the hub's body")
    before = newest(migrated)
    mark = {"at": "2026-12-01T00:00:00Z", "by": "hum-redactor", "reason": "private"}
    texts = (placeholder, "private reason", "the hub's body", "the placeholder body")
    with transaction(migrated) as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == world.card)).one()
        redaction._redact_card(conn, card, texts, mark, None)
    [told] = updated(migrated, before)
    check(
        told,
        world.card,
        {"id": world.card, "fields": ["body"], "history": [], "project_state": "build"},
        migrated,
    )
    assert (row(migrated, world.card).title, row(migrated, world.card).body) == (
        placeholder,
        "the placeholder body",
    )


def test_a_proposal_card_with_nothing_left_to_change_tells_nothing(migrated: Engine) -> None:
    """Both fields hold their placeholders already: no write and no `task_updated`, and the
    copies elsewhere are redacted all the same: a history entry holding the reason, and the
    card's title in a `mentioned` event written under it (§20.8)."""
    from maity_hub.events import emit

    placeholder = redaction.REDACTED_TITLE
    world = _world(migrated, title=placeholder, body="the placeholder body")
    created = row(migrated, world.card).created_at
    with transaction(migrated) as conn:
        conn.execute(
            t.card_history.insert().values(
                id="hst-seededreason",
                card_id=world.card,
                at=created,
                field="body",
                before=None,
                after="the hub's body with the private reason",
                redacted=False,
            )
        )
        mentioned = emit(
            conn,
            world.project,
            "mentioned",
            [],
            {"task": {"id": world.card, "title": placeholder}},
            subject=("task", world.card),
        )
    written = row(migrated, world.card).updated_at
    before = newest(migrated)
    mark = {"at": "2026-12-01T00:00:00Z", "by": "hum-redactor", "reason": "private"}
    texts = (placeholder, "private reason", "the placeholder body", "the placeholder body")
    with transaction(migrated) as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == world.card)).one()
        redaction._redact_card(conn, card, texts, mark, None)
    assert updated(migrated, before) == []
    assert row(migrated, world.card).updated_at == written
    with migrated.connect() as conn:
        entry = conn.execute(
            select(t.card_history).where(t.card_history.c.id == "hst-seededreason")
        ).one()
        event = conn.execute(select(t.event).where(t.event.c.seq == mentioned)).one()
    assert (entry.redacted, entry.after) == (True, None)
    assert event.payload["task"]["title"] == {"redacted": True, **mark}
