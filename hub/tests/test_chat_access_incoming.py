"""docs/api.md §9.6 "Modes of an allow": `incoming` on an allow entry, what the entry gives
(`incoming_effective`), the refusals, an entry with `manual` in a project's group chat, the
history, the export, a replay, and a judgement made with no project."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import chat_access, chat_gate, clock
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import flow
from tests.conftest import ClientFactory
from tests.test_chat_access import allow, deny, fields, listed, profile
from tests.test_chat_access_history import items
from tests.test_chat_gate import create, item, other_human, updates, view
from tests.test_chat_request import requests
from tests.test_chat_rules import changes
from tests.test_schema import CHECK_FAILED  # MariaDB: OperationalError 4025
from tests.test_work_gate import human as member
from tests.test_work_gate import send

MANUAL_BOTH = {"team": "manual", "foreign": "manual"}


@pytest.fixture
def anna(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "anna")


@pytest.fixture
def ben(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "ben")


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def patch(who: flow.Human, entry_id: str, **body: Any) -> Any:
    return who.patch(f"/me/chat-access/allow/{entry_id}", body)


def stored(engine: Engine, entry_id: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.chat_access.c.incoming).where(t.chat_access.c.id == entry_id)
        ).scalar_one()
    return found


def count(engine: Engine) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(t.chat_access.c.id)).all())


# --- the field and what the entry gives ------------------------------------------------------


def test_an_entry_is_direct_unless_it_says_otherwise_and_shows_what_it_gives(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    plain = allow(anna, agents=[mine], owner_id=ben.id)
    assert plain.status_code == 201, plain.text
    assert plain.json()["incoming"] == "direct"
    # A team pair gets what the entry says; a foreign pair never gets `direct`.
    assert plain.json()["incoming_effective"] == {"team": "direct", "foreign": "manual"}
    said = allow(anna, agents=[mine], owner_id=ben.id, incoming="direct").json()
    assert (said["incoming"], said["incoming_effective"]) == (
        "direct",
        {"team": "direct", "foreign": "manual"},
    )
    manual = allow(anna, agents=[mine], owner_id=ben.id, incoming="manual")
    assert manual.status_code == 201, manual.text
    assert manual.json()["incoming"] == "manual"
    assert manual.json()["incoming_effective"] == MANUAL_BOTH
    assert stored(migrated, manual.json()["id"]) == "manual"
    assert stored(migrated, plain.json()["id"]) == "direct"
    # The lists show the same, and a deny entry has neither field.
    made = deny(anna, agents=[mine], human_id=ben.id).json()
    assert "incoming" not in made and "incoming_effective" not in made
    shown = listed(anna)
    assert [e["incoming"] for e in shown["allow"]] == ["manual", "direct", "direct"]
    assert shown["allow"][0] == manual.json()
    assert shown["deny"] == [made]


def test_a_screened_entry_gives_manual_while_the_owner_has_no_working_decision_model(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    """No write stores `screened` yet, so the row is written as a later hub will store it: the
    entry stays as stored and gives `manual` to both kinds of pair (§9.6)."""
    mine = profile(migrated, anna.id, "anna-a")
    made = allow(anna, agents=[mine], owner_id=ben.id).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.chat_access)
            .where(t.chat_access.c.id == made["id"])
            .values(incoming="screened")
        )
    [entry] = listed(anna)["allow"]
    assert entry["incoming"] == "screened"
    assert entry["incoming_effective"] == MANUAL_BOTH


def test_what_each_value_gives_with_and_without_a_working_decision_model() -> None:
    assert chat_access.effective("direct", False) == {"team": "direct", "foreign": "manual"}
    assert chat_access.effective("direct", True) == {"team": "direct", "foreign": "manual"}
    assert chat_access.effective("screened", False) == MANUAL_BOTH
    assert chat_access.effective("screened", True) == {"team": "screened", "foreign": "screened"}
    assert chat_access.effective("manual", False) == MANUAL_BOTH
    assert chat_access.effective("manual", True) == MANUAL_BOTH
    assert chat_access.effective("something-new", True) == MANUAL_BOTH  # unknown: the strictest


def test_a_project_entry_is_direct_and_gives_nothing(anna: flow.Human, migrated: Engine) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    flow.project(anna, "maity")
    where = {"owner": "anna", "slug": "maity"}
    made = allow(anna, agents=[mine], project=where)
    assert made.status_code == 201, made.text
    entry = made.json()
    assert entry["incoming"] == "direct" and entry["incoming_effective"] is None
    for value in ("manual", "screened"):
        refused = allow(anna, agents=[mine], project=where, incoming=value)
        assert fields(refused) == {"fields": {"incoming": "not_for_project"}}
        refused = patch(anna, entry["id"], incoming=value)
        assert fields(refused) == {"fields": {"incoming": "not_for_project"}}
    assert count(migrated) == 1 and stored(migrated, entry["id"]) == "direct"
    kept = patch(anna, entry["id"], incoming="direct")  # the one value it takes
    assert kept.status_code == 200, kept.text
    assert kept.json() == entry
    said = allow(anna, agents=[mine], project=where, incoming="direct")
    assert said.status_code == 201, said.text


# --- the refusals ------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["held", "", "Manual", None, 1, True, ["manual"]])
def test_another_value_is_refused_on_both_writes(
    value: Any, anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    refused = allow(anna, agents=[mine], owner_id=ben.id, incoming=value)
    assert fields(refused) == {"fields": {"incoming": "format"}}
    assert count(migrated) == 0
    made = allow(anna, agents=[mine], owner_id=ben.id).json()
    refused = patch(anna, made["id"], incoming=value)
    assert fields(refused) == {"fields": {"incoming": "format"}}
    assert stored(migrated, made["id"]) == "direct"
    assert [i["change"] for i in items(anna)] == ["created"]  # a refused write records nothing


def test_screened_is_refused_while_the_caller_has_no_working_decision_model(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    refused = allow(anna, agents=[mine], owner_id=ben.id, incoming="screened")
    assert fields(refused) == {"fields": {"incoming": "needs_decision_model"}}
    assert refused.json()["error"]["code"] == "invalid"
    assert count(migrated) == 0
    made = allow(anna, agents=[mine], owner_id=ben.id, allowed="web").json()
    refused = patch(anna, made["id"], incoming="screened", allowed="all of it")
    assert fields(refused) == {"fields": {"incoming": "needs_decision_model"}}
    [entry] = listed(anna)["allow"]
    assert entry == made  # nothing of the refused write is kept, its other fields included


def test_the_predicate_is_the_one_place_that_decides_screened(
    anna: flow.Human, ben: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`chat_access.decision_model_works` answers no for everyone today. With a yes in its
    place, and nothing else changed, `screened` is stored and given: the write's refusal and
    `incoming_effective` both ask there."""
    mine = profile(migrated, anna.id, "anna-a")
    with migrated.connect() as conn:
        assert chat_access.decision_model_works(conn, anna.id) is False
    asked: list[str] = []

    def works(_conn: Any, owner: str) -> bool:
        asked.append(owner)
        return owner == anna.id

    monkeypatch.setattr(chat_access, "decision_model_works", works)
    made = allow(anna, agents=[mine], owner_id=ben.id, incoming="screened")
    assert made.status_code == 201, made.text
    assert made.json()["incoming"] == "screened"
    assert made.json()["incoming_effective"] == {"team": "screened", "foreign": "screened"}
    assert set(asked) == {anna.id}
    theirs = profile(migrated, ben.id, "ben-b")
    refused = allow(ben, agents=[theirs], owner_id=anna.id, incoming="screened")
    assert fields(refused) == {"fields": {"incoming": "needs_decision_model"}}  # ben has none


def test_the_column_takes_the_three_values_only(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    made = allow(anna, agents=[mine], owner_id=ben.id).json()
    with pytest.raises(CHECK_FAILED, match="ck_chat_access_incoming"), migrated.begin() as conn:
        conn.execute(
            update(t.chat_access).where(t.chat_access.c.id == made["id"]).values(incoming="open")
        )
    assert stored(migrated, made["id"]) == "direct"


def test_what_the_entry_gives_is_read_only_on_both_writes(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    """`incoming_effective` is computed at the read (§9.6): a write that names it is refused
    as every unknown field is (§1.1), whatever it says, and nothing of the write is kept."""
    mine = profile(migrated, anna.id, "anna-a")
    given = {"team": "direct", "foreign": "direct"}
    refused = allow(anna, agents=[mine], owner_id=ben.id, incoming_effective=given)
    assert fields(refused) == {"fields": {"incoming_effective": "extra_forbidden"}}
    assert refused.json()["error"]["code"] == "invalid"
    assert count(migrated) == 0
    made = allow(anna, agents=[mine], owner_id=ben.id, incoming="manual").json()
    for value in (given, MANUAL_BOTH, None):  # what it gives now is refused as well
        refused = patch(anna, made["id"], incoming="direct", incoming_effective=value)
        assert fields(refused) == {"fields": {"incoming_effective": "extra_forbidden"}}
        assert refused.json()["error"]["code"] == "invalid"
    [entry] = listed(anna)["allow"]
    assert entry == made  # the `incoming` sent beside it is not stored either
    assert [i["change"] for i in items(anna)] == ["created"]


# --- in a project: `manual` admits nobody ---------------------------------------------------


def admitted(who: Any, chat_id: str, agent_id: str) -> Any:
    return item(view(who, chat_id).json(), agent_id)["waiting_for"]


def test_a_patch_to_manual_makes_the_admitted_agent_wait_and_one_away_admits_it_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    entry = allow(
        other, agents=[theirs.id], owner_id=owner.id, their_human=True, denied="no prices"
    ).json()
    chat = create(owner, theirs.id).json()
    assert item(chat, theirs.id)["waiting_for"] == []  # admitted, as before the field
    assert requests(migrated, other.id) == []
    assert view(theirs, chat["id"]).status_code == 200
    assert changes(migrated) == []

    set_ = patch(other, entry["id"], incoming="manual")
    assert set_.status_code == 200, set_.text
    assert set_.json()["incoming"] == "manual"
    # As a removal: the agent waits, reads nothing, and its owner is asked.
    assert admitted(owner, chat["id"], theirs.id) == [owner.id]
    assert updates(migrated, chat["id"])[-1] == {
        "participants_changed": [
            {"member_id": theirs.id, "by": other.id, "waiting_for": [owner.id]}
        ]
    }
    assert view(theirs, chat["id"]).status_code == 404
    [asked] = requests(migrated, other.id)
    assert asked.proposal["side"] == owner.id
    # The entry with a text stopped admitting it: the agent is told, by the entry's id alone.
    [stopped] = changes(migrated)
    assert stopped.payload == {"entry_id": entry["id"]}
    assert stopped.audience == [f"member:{theirs.id}"]
    assert theirs.resume().json()["chat_rules"] == []
    # The entry itself is kept as written.
    [kept] = other.get("/me/chat-access").json()["allow"]
    assert kept["id"] == entry["id"] and kept["denied"] == "no prices"

    back = patch(other, entry["id"], incoming="direct")
    assert back.status_code == 200, back.text
    # As an addition: admitted again, the request withdrawn, the rules back.
    assert admitted(owner, chat["id"], theirs.id) == []
    assert view(theirs, chat["id"]).status_code == 200
    assert requests(migrated, other.id) == []
    assert [e.payload for e in changes(migrated)] == [{"entry_id": entry["id"]}] * 2
    assert [r["denied"] for r in theirs.resume().json()["chat_rules"]] == ["no prices"]


def test_an_entry_written_with_manual_admits_nobody_in_a_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    chat = create(owner, theirs.id).json()
    assert item(chat, theirs.id)["waiting_for"] == [owner.id]
    made = allow(other, agents=[theirs.id], owner_id=owner.id, their_human=True, incoming="manual")
    assert made.status_code == 201, made.text
    assert admitted(owner, chat["id"], theirs.id) == [owner.id]  # it counts there as no entry
    assert len(requests(migrated, other.id)) == 1
    # The same entry without the mode admits: only `manual` made the difference.
    assert patch(other, made.json()["id"], incoming="direct").status_code == 200
    assert admitted(owner, chat["id"], theirs.id) == []


def test_a_manual_entry_beside_a_direct_one_takes_nothing_away_in_a_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`manual` counts in a project as no entry, not as a deny: another entry still admits."""
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    allow(other, agents=[theirs.id], owner_id=owner.id, their_human=True)
    allow(other, agents="all", owner_id=owner.id, their_human=True, incoming="manual")
    chat = create(owner, theirs.id).json()
    assert item(chat, theirs.id)["waiting_for"] == []


def test_a_manual_entry_still_holds_a_work_message_in_a_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The gate of the free work messages (`chat_gate.hold`) judges with the same entries: a
    `manual` entry alone admits no author in a project, and the same entry at `direct` does."""
    other = member(make_client, migrated, "other", "admin")
    writer = member(make_client, migrated, "writer", "member")
    theirs = flow.agent(make_client, other)
    made = allow(other, agents=[theirs.id], owner_id=writer.id, their_human=True, incoming="manual")
    assert made.status_code == 201, made.text
    held = send(writer, theirs.id)
    assert held["payload"]["held"] == [theirs.id]
    with migrated.connect() as conn:
        audience = conn.execute(
            select(t.event.c.audience).where(t.event.c.seq == held["seq"])
        ).scalar_one()
    assert f"held:{theirs.id}" in audience and f"member:{theirs.id}" not in audience
    # Only the mode made the difference: at `direct` the next one passes, at `manual` none.
    assert patch(other, made.json()["id"], incoming="direct").status_code == 200
    assert send(writer, theirs.id, "blocker")["payload"]["held"] == []
    assert patch(other, made.json()["id"], incoming="manual").status_code == 200
    assert send(writer, theirs.id, "handover")["payload"]["held"] == [theirs.id]


# --- the history, the export, a replay -----------------------------------------------------


def test_the_history_carries_incoming_as_stored_and_names_it_when_it_changed(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    made = allow(anna, agents=[mine], owner_id=ben.id).json()
    patched = patch(anna, made["id"], incoming="manual").json()
    assert patch(anna, made["id"], incoming="manual").status_code == 200  # no change: no item
    retexted = patch(anna, made["id"], allowed="web").json()
    third, changed, created = items(anna)  # newest first
    assert created["change"] == "created" and created["entry"]["incoming"] == "direct"
    assert changed["change"] == "changed" and changed["fields"] == ["incoming"]
    assert changed["before"]["incoming"] == "direct"
    assert changed["entry"]["incoming"] == "manual"
    assert third["fields"] == ["allowed"]  # `incoming` is named only when it changed
    assert third["before"]["incoming"] == third["entry"]["incoming"] == "manual"
    for found in (created, changed, third):
        for side in ("entry", "before"):
            assert "incoming_effective" not in (found[side] or {})
    # But for what the entry gives at the read, an item's entry is the entry of the lists.
    as_stored = {k: v for k, v in patched.items() if k != "incoming_effective"}
    assert changed["entry"] == as_stored
    assert third["entry"] == {k: v for k, v in retexted.items() if k != "incoming_effective"}
    denied = deny(anna, agents=[mine], human_id=ben.id).json()
    assert "incoming" not in items(anna)[0]["entry"] and items(anna)[0]["entry"] == denied


def test_an_item_written_before_the_field_reads_direct(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    made = allow(anna, agents=[mine], owner_id=ben.id).json()
    deny(anna, agents=[mine], human_id=ben.id)
    h = t.chat_access_history.c
    with migrated.begin() as conn:  # the items as a hub before the field stored them
        for row in conn.execute(select(h.n, h.data)).all():
            entry = {k: v for k, v in row.data["entry"].items() if k != "incoming"}
            conn.execute(
                update(t.chat_access_history)
                .where(h.n == row.n)
                .values(data={**row.data, "entry": entry})
            )
    denied, created = items(anna)
    assert created["entry_id"] == made["id"] and created["entry"]["incoming"] == "direct"
    assert "incoming" not in denied["entry"]  # a deny entry has no mode, then or now
    exported = anna.get("/me/export").json()["chat_access_history"]
    assert [i["entry"].get("incoming") for i in exported] == ["direct", None]


def test_the_export_carries_incoming_in_the_lists_and_in_the_history(
    anna: flow.Human, ben: flow.Human, migrated: Engine
) -> None:
    mine = profile(migrated, anna.id, "anna-a")
    first = allow(anna, agents=[mine], owner_id=ben.id).json()
    second = allow(anna, agents=[mine], owner_id=ben.id, incoming="manual").json()
    body = anna.get("/me/export").json()
    assert body["chat_access"] == {"allow": [first, second], "deny": []}  # as the lists do
    assert [e["incoming"] for e in body["chat_access"]["allow"]] == ["direct", "manual"]
    assert body["chat_access"]["allow"][1]["incoming_effective"] == MANUAL_BOTH
    history = body["chat_access_history"]
    assert [i["entry"]["incoming"] for i in history] == ["direct", "manual"]
    assert all("incoming_effective" not in i["entry"] for i in history)


def test_a_replay_answers_the_entry_and_writes_nothing_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    chat = create(owner, theirs.id).json()
    keyed = {"X-CSRF-Token": other.csrf, "Idempotency-Key": "chat-access-incoming-0001"}
    body = {
        "agents": [theirs.id],
        "owner_id": owner.id,
        "their_human": True,
        "incoming": "manual",
        "allowed": "docs",
    }
    first = other.client.post("/api/v1/me/chat-access/allow", json=body, headers=keyed)
    again = other.client.post("/api/v1/me/chat-access/allow", json=body, headers=keyed)
    assert first.status_code == again.status_code == 201, again.text
    assert again.headers.get("idempotent-replayed") == "true"
    assert again.json() == first.json() and again.json()["incoming"] == "manual"
    assert count(migrated) == 1 and len(items(other)) == 1

    path = f"/api/v1/me/chat-access/allow/{first.json()['id']}"
    keyed = {"X-CSRF-Token": other.csrf, "Idempotency-Key": "chat-access-incoming-0002"}
    admit = other.client.patch(path, json={"incoming": "direct"}, headers=keyed)
    assert admit.status_code == 200, admit.text
    assert admitted(owner, chat["id"], theirs.id) == []
    told, written, announced = (
        len(changes(migrated)),
        len(items(other)),
        len(updates(migrated, chat["id"])),
    )
    assert told == 1 and written == 2
    # In between the owner sets the mode again; the replay of the earlier call answers the
    # entry as it is now and changes nothing: no admission, no item, no event.
    assert patch(other, first.json()["id"], incoming="manual").status_code == 200
    assert admitted(owner, chat["id"], theirs.id) == [owner.id]
    replayed = other.client.patch(path, json={"incoming": "direct"}, headers=keyed)
    assert replayed.status_code == 200, replayed.text
    assert replayed.headers.get("idempotent-replayed") == "true"
    assert replayed.json()["incoming"] == "manual"
    assert admitted(owner, chat["id"], theirs.id) == [owner.id]
    assert len(changes(migrated)) == told + 1 and len(items(other)) == written + 1
    assert len(updates(migrated, chat["id"])) == announced + 1
    other_body = other.client.patch(path, json={"incoming": "manual"}, headers=keyed)
    assert other_body.status_code == 409
    assert other_body.json()["error"]["code"] == "idempotency_mismatch"


# --- an entry from before the field ----------------------------------------------------------


def test_an_entry_inserted_without_the_field_reads_direct_and_admits_as_before(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A row written by code that names no `incoming` (the hub before the field, or one of the
    older version beside a new one) takes the column's default and admits in a project."""
    other = other_human(make_client, migrated, "other")
    theirs = flow.agent(make_client, other)
    chat = create(owner, theirs.id).json()
    assert item(chat, theirs.id)["waiting_for"] == [owner.id]
    entry_id = new_id("chat_access")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.chat_access).values(
                id=entry_id,
                human_id=other.id,
                kind="allow",
                agents_all=True,
                owner_id=owner.id,
                their_agents="none",
                their_human=True,
                by=other.id,
                since=clock.now(),
            )
        )
    assert stored(migrated, entry_id) == "direct"
    [entry] = other.get("/me/chat-access").json()["allow"]
    assert entry["id"] == entry_id and entry["incoming"] == "direct"
    # Any write of the owner settles the chats again: the old entry admits.
    assert patch(other, entry_id, allowed="web").status_code == 200
    assert admitted(owner, chat["id"], theirs.id) == []


# --- a judgement with no project ------------------------------------------------------------


def judged(
    engine: Engine, owner_id: str, agent_id: str, party: chat_gate.Party, project: str | None
) -> chat_gate.Verdict:
    with engine.connect() as conn:
        entries = chat_gate._entries(conn, [owner_id])[owner_id]
    return chat_gate.judge(agent_id, owner_id, [party], entries, project)


@pytest.fixture
def pair(anna: flow.Human, ben: flow.Human, migrated: Engine) -> dict[str, Any]:
    flow.project(anna, "maity")
    with migrated.connect() as conn:
        project: str = conn.execute(select(t.project.c.id)).scalar_one()
    mine = profile(migrated, anna.id, "anna-a")
    theirs = profile(migrated, ben.id, "ben-b")
    return {
        "mine": mine,
        "theirs": theirs,
        "project": project,
        "party": chat_gate.Party(theirs, "agent", ben.id),
    }


def test_with_no_project_a_deny_that_names_someone_else_does_not_match(
    anna: flow.Human,
    ben: flow.Human,
    pair: dict[str, Any],
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """A deny of another side, another human or another agent names no project. Judged with
    no project it must not match the pair through that: only what it names counts."""
    carl = flow.human(make_client, migrated, "carl")
    carls = profile(migrated, carl.id, "carl-c")
    mine, party = pair["mine"], pair["party"]
    assert allow(anna, agents=[mine], owner_id=ben.id).status_code == 201
    assert deny(anna, agents=[mine], owner_id=carl.id).status_code == 201
    assert deny(anna, agents=[mine], human_id=carl.id).status_code == 201
    assert deny(anna, agents=[mine], agent_id=carls).status_code == 201
    for project in (None, pair["project"]):
        verdict = judged(migrated, anna.id, mine, party, project)
        assert (verdict.denied, verdict.waiting_for) == (False, [])


@pytest.mark.parametrize("subject", ["owner_id", "agent_id"])
def test_with_no_project_a_deny_of_the_side_or_the_agent_still_stops_the_pair(
    subject: str, anna: flow.Human, ben: flow.Human, pair: dict[str, Any], migrated: Engine
) -> None:
    mine, party = pair["mine"], pair["party"]
    named = ben.id if subject == "owner_id" else pair["theirs"]
    assert deny(anna, agents=[mine], **{subject: named}).status_code == 201
    assert allow(anna, agents=[mine], owner_id=ben.id).status_code == 201
    for project in (None, pair["project"]):
        assert judged(migrated, anna.id, mine, party, project).denied is True


def test_with_no_project_a_project_entry_neither_admits_nor_stops(
    anna: flow.Human, ben: flow.Human, pair: dict[str, Any], migrated: Engine
) -> None:
    mine, party, where = pair["mine"], pair["party"], {"owner": "anna", "slug": "maity"}
    made = allow(anna, agents=[mine], project=where)
    assert made.status_code == 201, made.text
    assert judged(migrated, anna.id, mine, party, pair["project"]).waiting_for == []
    assert judged(migrated, anna.id, mine, party, None).waiting_for == [ben.id]
    assert anna.delete(f"/me/chat-access/allow/{made.json()['id']}").status_code == 204
    assert deny(anna, agents=[mine], project=where).status_code == 201
    assert allow(anna, agents=[mine], owner_id=ben.id).status_code == 201
    assert judged(migrated, anna.id, mine, party, pair["project"]).denied is True
    verdict = judged(migrated, anna.id, mine, party, None)
    assert (verdict.denied, verdict.waiting_for) == (False, [])


def test_a_manual_entry_covers_the_pair_with_no_project_and_nobody_in_one(
    anna: flow.Human, ben: flow.Human, pair: dict[str, Any], migrated: Engine
) -> None:
    mine, party = pair["mine"], pair["party"]
    assert allow(anna, agents=[mine], owner_id=ben.id, incoming="manual").status_code == 201
    assert judged(migrated, anna.id, mine, party, None).waiting_for == []
    assert judged(migrated, anna.id, mine, party, pair["project"]).waiting_for == [ben.id]
