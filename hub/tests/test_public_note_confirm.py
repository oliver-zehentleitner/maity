"""docs/api.md §6.3, "The public note": under `public_note_changes: confirm` a new text waits for
the owner's go on a hub-filed consent request; under `autonomous` it is live at once and the
owner gets one notice, updated in place while unseen. Withdrawals, the re-check of a go, the
export and the deletions' scrub of the texts."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import (
    account_deletion,
    clock,
    events,
    moderation,
    principal_locks,
    public_note,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.routes import me as me_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_public_note import NOTE, agent_id, fields, page_data, put, reason, report
from tests.test_public_projects_team import World, pages
from tests.test_public_projects_team import world as world  # noqa: F401  (the fixture)

NEW = "I review Python, keep the contract honest and write the tests first."


@pytest.fixture(autouse=True)
def fresh_limit() -> Iterator[None]:
    public_note.CHANGES.reset()
    yield
    public_note.CHANGES.reset()


def confirm(world: World, value: str = "confirm") -> None:
    switched = world.owner.patch(f"/agents/{agent_id(world)}", {"public_note_changes": value})
    assert switched.status_code == 200, switched.text
    assert switched.json()["public_note_changes"] == value


def note_requests(world: World, status: str = "open", word: str = "") -> list[dict[str, Any]]:
    items = world.owner.get("/requests", params={"status": status}).json()["items"]
    return [
        r
        for r in items
        if r.get("filed_by") == "hub" and r["title"].endswith(f"{word}its public note")
    ]


def consents(world: World, status: str = "open") -> list[dict[str, Any]]:
    return [r for r in note_requests(world, status) if r["class"] == "consent"]


def notices(world: World, status: str = "open") -> list[dict[str, Any]]:
    return [r for r in note_requests(world, status) if r["class"] == "info"]


def change_of(world: World, request_id: str) -> dict[str, Any]:
    return dict(world.owner.get(f"/requests/{request_id}").json()["public_note_change"])


def answer(world: World, request_id: str, reply: str, text: str | None = None) -> Any:
    body: dict[str, Any] = {"reply_id": reply}
    if text is not None:
        body["text"] = text
    return world.owner.post(f"/requests/{request_id}/answer", body)


def status_of(engine: Engine, request_id: str) -> tuple[str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.request.c.status, t.request.c.withdraw_reason).where(
                t.request.c.id == request_id
            )
        ).one()
    return row.status, row.withdraw_reason


def pending_rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.public_note_pending)).all())


def mine(world: World) -> dict[str, Any]:
    return dict(world.bot.get("/me/public-note").json())


# --- the owner's switch --------------------------------------------------------------------------


def test_the_owner_sets_the_switch_and_its_views_carry_it(world: World) -> None:
    path = f"/agents/{agent_id(world)}"
    got = world.owner.get(path).json()
    assert (got["public_note_changes"], got["public_note_pending"]) == ("autonomous", None)
    for wrong in ("sometimes", None, 3, "Confirm"):
        assert fields(world.owner.patch(path, {"public_note_changes": wrong})) == {
            "public_note_changes": "unknown"
        }
    refused = world.bot.patch(path, {"public_note_changes": "confirm"})
    assert refused.status_code == 403 and reason(refused) == "humans_only"
    confirm(world)
    [listed] = world.owner.get("/agents").json()["items"]
    assert listed["public_note_changes"] == "confirm"
    assert mine(world)["changes"] == "confirm"
    confirm(world, "autonomous")
    assert world.owner.get(path).json()["public_note_changes"] == "autonomous"


# --- the confirm flow ----------------------------------------------------------------------------


def test_under_confirm_a_write_waits_and_files_one_consent(world: World) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200  # live, autonomous
    confirm(world)
    written = put(world.bot, {"text": NEW})
    assert written.status_code == 202, written.text
    view = written.json()
    assert view["text"] == NOTE  # the old note stays until the go
    pending = view["pending"]
    assert pending["text"] == NEW and pending["at"]
    assert page_data(world)["note"] == NOTE
    [request] = consents(world)
    assert pending["request_id"] == request["id"]
    assert request["to"] == f"profile_owner:{agent_id(world)}" and request["personal"] is True
    assert request["options"] == []  # no options: its replies are go and no
    assert request["asked_by"]["member_id"] == agent_id(world)
    assert request["asked_by"]["instance"] is None
    handle = world.bot.get("/me").json()["member"]["handle"]
    assert request["title"] == f"{handle} wants to change its public note"
    assert request["summary"] == f"{len(NOTE)} -> {len(NEW)} characters"
    assert request["has_proposal"] is True and "public_note_change" not in request
    assert change_of(world, request["id"]) == {"agent_id": agent_id(world), "old": NOTE, "new": NEW}
    owned = world.owner.get(f"/agents/{agent_id(world)}").json()
    assert owned["public_note"] == NOTE and owned["public_note_pending"] == pending
    assert mine(world)["pending"] == pending
    # the same text again changes nothing and files nothing
    again = put(world.bot, {"text": NEW})
    assert again.status_code == 202 and again.json()["pending"] == pending
    assert [r["id"] for r in consents(world)] == [request["id"]]


def test_a_go_applies_the_text_confirmed_by_the_owner(world: World) -> None:
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    went = answer(world, request["id"], "go", "Good line.")
    assert went.status_code == 200, went.text
    view = mine(world)
    assert view["text"] == NEW and view["pending"] is None
    assert view["by"]["kind"] == "agent" and view["by"]["instance"] == world.bot.instance
    assert view["by"]["project"] == "maintainer/maity"
    owner_id = world.owner.id
    assert view["confirmed_by"] == {"kind": "human", "id": owner_id, "handle": "maintainer"}
    decision = view["last_decision"]
    assert (decision["result"], decision["text"]) == ("approved", "Good line.")
    assert decision["at"]
    assert page_data(world)["note"] == NEW  # rendered again at once
    assert notices(world) == []  # the owner's go files no notice


def test_a_no_drops_the_text_and_keeps_the_old_note(world: World) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    assert answer(world, request["id"], "no", "Too long.").status_code == 200
    view = mine(world)
    assert (view["text"], view["pending"]) == (NOTE, None)
    decision = view["last_decision"]
    assert (decision["result"], decision["text"]) == ("declined", "Too long.")
    assert page_data(world)["note"] == NOTE


def test_a_new_write_supersedes_the_open_request_one_open_per_profile(
    world: World, migrated: Engine
) -> None:
    confirm(world)
    assert put(world.bot, {"text": "first"}).status_code == 202
    [first] = consents(world)
    assert put(world.bot, {"text": "second"}).status_code == 202
    assert put(world.bot, {"text": "third"}).status_code == 202
    [open_one] = consents(world)
    assert open_one["id"] != first["id"]
    assert status_of(migrated, first["id"]) == ("withdrawn", "superseded")
    assert change_of(world, open_one["id"])["new"] == "third"
    assert mine(world)["pending"]["request_id"] == open_one["id"]
    assert [row.text for row in pending_rows(migrated)] == ["third"]


def test_the_owner_clearing_withdraws_it(world: World, migrated: Engine) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    cleared = world.owner.patch(f"/agents/{agent_id(world)}", {"public_note": None})
    assert cleared.status_code == 200
    assert (cleared.json()["public_note"], cleared.json()["public_note_pending"]) == (None, None)
    assert status_of(migrated, request["id"]) == ("withdrawn", "cleared")
    assert pending_rows(migrated) == []


def test_a_remove_withdraws_it(world: World, migrated: Engine) -> None:
    me_id = agent_id(world)
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    resolve = f"/admin/reports/{report(world, world.anna, me_id)}/resolve"
    assert world.owner.post(resolve, {"action": "remove"}).status_code == 200
    assert status_of(migrated, request["id"]) == ("withdrawn", "moderation")
    assert mine(world)["pending"] is None and pending_rows(migrated) == []
    late = answer(world, request["id"], "go")
    assert late.status_code == 409, late.text  # withdrawn: nothing to answer


def test_the_agents_delete_clears_both_and_withdraws(world: World, migrated: Engine) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    cleared = world.bot.delete("/me/public-note")
    assert cleared.status_code == 200
    assert (cleared.json()["text"], cleared.json()["pending"]) == (None, None)
    assert status_of(migrated, request["id"]) == ("withdrawn", "superseded")
    [notice] = notices(world)  # the first write's, autonomous; under confirm no further one
    assert change_of(world, notice["id"])["new"] == NOTE


def test_back_to_autonomous_the_request_waits_and_is_answered_as_before(world: World) -> None:
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    confirm(world, "autonomous")
    [request] = consents(world)
    assert mine(world)["pending"]["request_id"] == request["id"]
    assert answer(world, request["id"], "go").status_code == 200
    assert mine(world)["text"] == NEW


def test_back_to_autonomous_the_next_write_goes_live_and_withdraws(
    world: World, migrated: Engine
) -> None:
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    confirm(world, "autonomous")
    live = put(world.bot, {"text": NOTE})
    assert live.status_code == 200, live.text
    assert (live.json()["text"], live.json()["pending"]) == (NOTE, None)
    assert status_of(migrated, request["id"]) == ("withdrawn", "superseded")
    assert consents(world) == []
    assert page_data(world)["note"] == NOTE


def test_a_replay_of_a_waiting_write_answers_202_again(world: World) -> None:
    confirm(world)
    key = {"Idempotency-Key": "public-note-confirm-replay-01"}
    first = put(world.bot, {"text": NEW}, **key)
    assert first.status_code == 202
    replay = put(world.bot, {"text": NEW}, **key)
    assert replay.status_code == 202 and replay.json() == first.json()
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert len(consents(world)) == 1


# --- the re-check of a go ------------------------------------------------------------------------


@pytest.mark.parametrize("lost", ["deleted", "suspended"])
def test_a_go_after_the_profile_or_owner_is_lost_is_refused(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    me_id = agent_id(world)
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    if lost == "deleted":  # a tombstone that withdrew nothing, as a deletion racing the go
        with migrated.begin() as conn:
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == me_id)
                .values(deleted_at=clock.now())
            )
    else:  # the owner suspended after the answer was authenticated
        owner_id = world.owner.id
        real = moderation.suspended
        monkeypatch.setattr(
            moderation, "suspended", lambda conn, who: who == owner_id or real(conn, who)
        )
    refused = answer(world, request["id"], "go")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "invalid_transition"
    assert reason(refused) == "proposer_lost"
    assert status_of(migrated, request["id"]) == ("open", None)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


def test_a_go_under_a_remove_hold_is_refused(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    me_id = agent_id(world)
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    real = moderation.stands
    monkeypatch.setattr(
        moderation,
        "stands",
        lambda conn, kind, target, *actions: (target == me_id and "remove" in actions)
        or real(conn, kind, target, *actions),
    )
    refused = answer(world, request["id"], "go")
    assert refused.status_code == 403 and reason(refused) == "moderation_hold", refused.text
    assert status_of(migrated, request["id"]) == ("open", None)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


def test_a_go_settles_the_profile_it_locked_and_no_other(world: World, migrated: Engine) -> None:
    """The answer locks the profile the request is addressed to (`to_profile`) and the go
    applies to that profile; a payload that names another one applies nothing."""
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    with migrated.begin() as conn:
        proposal = conn.execute(
            select(t.request.c.proposal).where(t.request.c.id == request["id"])
        ).scalar_one()
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request["id"])
            .values(proposal={**proposal, "agent_id": "agt-someoneelse0"})
        )
    refused = answer(world, request["id"], "go")
    assert refused.status_code == 409 and reason(refused) == "proposer_lost", refused.text
    assert status_of(migrated, request["id"]) == ("open", None)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


def close_stale(world: World, migrated: Engine, request_id: str, close: str) -> None:
    """A go on a consent no stored text waits for is refused and applies nothing; the owner's
    `no` or withdrawal still closes it."""
    refused = answer(world, request_id, "go")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "invalid_transition"
    assert reason(refused) == "proposer_lost"
    assert status_of(migrated, request_id) == ("open", None)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None
    if close == "no":
        done = answer(world, request_id, "no")
        expected = "answered"
    else:
        done = world.owner.post(f"/requests/{request_id}/withdraw", {})
        expected = "withdrawn"
    assert done.status_code == 200, done.text
    assert status_of(migrated, request_id)[0] == expected
    assert mine(world)["text"] is None
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


@pytest.mark.parametrize("close", ["no", "withdraw"])
@pytest.mark.parametrize("stored", ["missing", "another_request"])
def test_a_go_applies_only_the_text_stored_for_its_own_request(
    world: World, migrated: Engine, stored: str, close: str
) -> None:
    """The request's copy of the text (`new`) is never applied: without the pending row of
    this very request there is no writing instance to name, and nothing the owner saw waiting."""
    confirm(world)
    assert put(world.bot, {"text": "first"}).status_code == 202
    [first] = consents(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    assert change_of(world, request["id"])["new"] == NEW  # the copy is there
    with migrated.begin() as conn:
        pending = t.public_note_pending
        if stored == "missing":
            conn.execute(pending.delete())
        else:  # the row names the earlier, withdrawn request
            conn.execute(pending.update().values(request_id=first["id"]))
    close_stale(world, migrated, request["id"], close)


@pytest.mark.parametrize("close", ["no", "withdraw"])
def test_a_consent_left_open_by_a_downgrade_is_not_applied_after_the_upgrade(
    world: World, migrated: Engine, close: str
) -> None:
    """20261223120000_note_confirm's downgrade drops the waiting text and leaves its request
    open; after the upgrade again the owner sees nothing waiting, a go publishes nothing (it
    would have no writing instance), and a `no` or a withdrawal closes the request."""
    from alembic.script import ScriptDirectory

    from maity_hub.db import alembic_config, downgrade, migrate

    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    assert len(pending_rows(migrated)) == 1
    rev = "20261223120000_note_confirm"
    script = ScriptDirectory.from_config(alembic_config(migrated))
    down = script.get_revision(rev).down_revision
    assert isinstance(down, str)
    downgrade(migrated, down)
    migrate(migrated)
    assert pending_rows(migrated) == []
    owned = world.owner.get(f"/agents/{agent_id(world)}").json()
    assert owned["public_note_pending"] is None and owned["public_note"] is None
    assert mine(world)["pending"] is None
    assert [r["id"] for r in consents(world)] == [request["id"]]  # still open
    close_stale(world, migrated, request["id"], close)


@pytest.mark.parametrize("change", ["deleted", "held"])
def test_a_deletion_or_hold_before_the_answers_profile_lock_is_not_applied_past(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The answer takes the profile's row lock first, before the request's project, as the
    note's writes do (`proposals.lock_first`): a deletion or a `remove` that commits before
    that lock (each holds the row) is read by the re-check under it, and nothing is applied."""
    me_id = agent_id(world)
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    real_lock, real_stands = principal_locks.lock_principal, moderation.stands
    landed: list[str] = []

    def changing_first(conn: Any, principal_id: str, **kwargs: Any) -> None:
        if principal_id == me_id and not landed:
            landed.append(change)
            if change == "deleted":
                conn.execute(
                    update(t.agent_profile)
                    .where(t.agent_profile.c.id == me_id)
                    .values(deleted_at=clock.now())
                )
        real_lock(conn, principal_id, **kwargs)

    def held(conn: Any, kind: str, target: str, *actions: str) -> bool:
        if landed == ["held"] and target == me_id and "remove" in actions:
            return True
        return bool(real_stands(conn, kind, target, *actions))

    monkeypatch.setattr(principal_locks, "lock_principal", changing_first)
    monkeypatch.setattr(moderation, "stands", held)
    refused = answer(world, request["id"], "go")
    assert landed == [change]  # the answer took the profile's lock
    if change == "deleted":
        assert refused.status_code == 409 and reason(refused) == "proposer_lost", refused.text
    else:
        assert refused.status_code == 403 and reason(refused) == "moderation_hold", refused.text
    assert status_of(migrated, request["id"]) == ("open", None)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None
        deleted = conn.execute(
            select(t.agent_profile.c.deleted_at).where(t.agent_profile.c.id == me_id)
        ).scalar()
    assert deleted is None  # the change in between rolled back with the refusal


@pytest.mark.parametrize("close", ["no", "withdraw"])
def test_a_no_and_the_owners_withdrawal_take_the_profile_lock_first(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch, close: str
) -> None:
    """The profile's row before the request's project, on every close by the owner."""
    from maity_hub.routes import requests as requests_routes

    me_id = agent_id(world)
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    [request] = consents(world)
    order: list[str] = []
    real_lock, real_project = principal_locks.lock_principal, events.lock_project

    def principal(conn: Any, principal_id: str, **kwargs: Any) -> None:
        order.append("profile" if principal_id == me_id else "other")
        real_lock(conn, principal_id, **kwargs)

    def project(conn: Any, project_id: str) -> Any:
        order.append("project")
        return real_project(conn, project_id)

    monkeypatch.setattr(principal_locks, "lock_principal", principal)
    monkeypatch.setattr(events, "lock_project", project)
    monkeypatch.setattr(requests_routes, "lock_project", project)
    if close == "no":
        done = answer(world, request["id"], "no")
    else:
        done = world.owner.post(f"/requests/{request['id']}/withdraw", {})
    assert done.status_code == 200, done.text
    assert "profile" in order and "project" in order
    assert order.index("profile") < order.index("project"), order
    assert pending_rows(migrated) == []


# --- the owner's notice under autonomous ---------------------------------------------------------


def test_each_write_files_one_notice_updated_in_place_while_unseen(world: World) -> None:
    assert put(world.bot, {"text": "first"}).status_code == 200
    [notice] = notices(world)
    assert notice["to"] == f"profile_owner:{agent_id(world)}"
    assert [o["id"] for o in notice["options"]] == ["seen"]
    handle = world.bot.get("/me").json()["member"]["handle"]
    assert notice["title"] == f"{handle} changed its public note"
    assert notice["summary"] == "0 -> 5 characters"
    assert notice["has_proposal"] is True and "public_note_change" not in notice
    assert change_of(world, notice["id"]) == {
        "agent_id": agent_id(world),
        "seen_text": None,
        "new": "first",
    }
    assert put(world.bot, {"text": "second!"}).status_code == 200
    assert put(world.bot, {"text": "second!"}).status_code == 200  # no change, nothing filed
    [same] = notices(world)
    assert same["id"] == notice["id"] and same["summary"] == "0 -> 7 characters"
    assert change_of(world, notice["id"])["seen_text"] is None  # what the owner last saw
    assert change_of(world, notice["id"])["new"] == "second!"
    assert answer(world, notice["id"], "seen").status_code == 200
    assert put(world.bot, {"text": "third"}).status_code == 200
    [fresh] = notices(world)
    assert fresh["id"] != notice["id"]
    assert change_of(world, fresh["id"]) == {
        "agent_id": agent_id(world),
        "seen_text": "second!",
        "new": "third",
    }
    assert world.bot.delete("/me/public-note").status_code == 200  # a change too
    assert change_of(world, fresh["id"])["new"] is None
    assert [n["id"] for n in notices(world)] == [fresh["id"]]


# --- export and deletion -------------------------------------------------------------------------


def test_the_export_carries_the_waiting_text_and_the_switch(world: World) -> None:
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202
    me_routes.EXPORTS.reset()
    exported = world.owner.get("/me/export")
    assert exported.status_code == 200, exported.text
    [profile] = exported.json()["agent_profiles"]
    assert profile["public_note_changes"] == "confirm"
    assert profile["public_note_pending"]["text"] == NEW
    assert set(profile["public_note_pending"]) == {"text", "at"}
    assert profile["public_note"] is None


def note_proposals(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(select(t.request.c.proposal).where(t.request.c.proposal.is_not(None)))
        return [
            dict(row.proposal)
            for row in rows
            if (row.proposal or {}).get("kind") in (public_note.CONSENT, public_note.NOTICE)
        ]


def every_kind_of_note_request(world: World) -> None:
    """A notice (autonomous), an answered consent and an open one."""
    assert put(world.bot, {"text": NOTE}).status_code == 200
    confirm(world)
    assert put(world.bot, {"text": "applied"}).status_code == 202
    [applied] = consents(world)
    assert answer(world, applied["id"], "go").status_code == 200
    assert put(world.bot, {"text": NEW}).status_code == 202
    assert len(note_proposals(world.migrated)) == 3


def assert_no_text(engine: Engine) -> None:
    found = note_proposals(engine)
    assert len(found) == 3
    for proposal in found:
        keys = public_note.TEXT_KEYS[proposal["kind"]]
        assert all(proposal[key] is None for key in keys), proposal
    assert pending_rows(engine) == []


def test_the_profiles_deletion_withdraws_and_forgets_every_text(
    world: World, migrated: Engine
) -> None:
    every_kind_of_note_request(world)
    [waiting] = consents(world)
    [notice] = notices(world)
    gone = world.owner.client.delete(
        f"/api/v1/agents/{agent_id(world)}?cascade=true",
        headers={"X-CSRF-Token": world.owner.csrf},
    )
    assert gone.status_code == 200, gone.text
    assert gone.json()["public_note_pending"] is None
    assert status_of(migrated, waiting["id"]) == ("withdrawn", "profile_deleted")
    assert status_of(migrated, notice["id"]) == ("withdrawn", "profile_deleted")
    assert_no_text(migrated)


def test_the_owners_account_deletion_forgets_every_text(world: World, migrated: Engine) -> None:
    every_kind_of_note_request(world)
    owner_id = world.owner.id
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, world.owner.client.app.state.settings, owner_id)  # type: ignore[attr-defined]
    assert_no_text(migrated)
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


# --- the lock order: one ascending pass of projects, before the owner's human row ---------------


def record_locks(monkeypatch: pytest.MonkeyPatch, profile_id: str) -> list[str]:
    """The lock calls from here on, in order: `account:<human>` (the account lock taken
    shared), `profile` (the profile's row), `project:<id>` the first time a project is locked
    (a later lock of a project held already waits for nothing) and `human:<id>` (a human
    row, the account records'). The projects held are forgotten at the profile's account lock
    and at its row lock, where the write's own transaction starts taking locks."""
    from maity_hub.routes import requests as requests_routes

    order: list[str] = []
    held: set[str] = set()
    real_principal, real_human = principal_locks.lock_principal, principal_locks.lock_human
    real_project, real_share = events.lock_project, write_guard.share

    def principal(conn: Any, principal_id: str, **kwargs: Any) -> None:
        if principal_id == profile_id:
            held.clear()
        order.append("profile" if principal_id == profile_id else f"principal:{principal_id}")
        real_principal(conn, principal_id, **kwargs)

    def human(conn: Any, human_id: str, **kwargs: Any) -> None:
        order.append(f"human:{human_id}")
        real_human(conn, human_id, **kwargs)

    def project(conn: Any, project_id: str) -> Any:
        if project_id not in held:
            held.add(project_id)
            order.append(f"project:{project_id}")
        return real_project(conn, project_id)

    def share(conn: Any, human_id: str) -> None:
        held.clear()
        order.append(f"account:{human_id}")
        real_share(conn, human_id)

    monkeypatch.setattr(principal_locks, "lock_principal", principal)
    monkeypatch.setattr(principal_locks, "lock_human", human)
    monkeypatch.setattr(events, "lock_project", project)
    monkeypatch.setattr(requests_routes, "lock_project", project)
    monkeypatch.setattr(moderation, "lock_project", project)
    monkeypatch.setattr(write_guard, "share", share)
    return order


def assert_one_pass(order: list[str], projects: set[str]) -> None:
    """From the profile's row lock on: `projects` each locked, in ascending order of their ids,
    every one before the first human row."""
    mine = order[order.index("profile") :]
    locked = [entry.split(":", 1)[1] for entry in mine if entry.startswith("project:")]
    assert set(locked) == projects, order
    assert locked == sorted(locked), order
    humans = [i for i, entry in enumerate(mine) if entry.startswith("human:")]
    last_project = max(i for i, entry in enumerate(mine) if entry.startswith("project:"))
    assert not humans or last_project < humans[0], order


def second_project(world: World, make_client: ClientFactory) -> tuple[flow.Agent, str]:
    """The same profile in a second project of the owner, through a credential of its own,
    attached there alone (§2.2); the project's id."""
    flow.project(world.owner, "second")
    sibling = flow.agent(pages(make_client), world.owner, "second", agent={"id": world.bot.id})
    assert sibling.id == world.bot.id
    with world.migrated.connect() as conn:
        second_id = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "second")
        ).scalar_one()
    return sibling, str(second_id)


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("filed_in", ["lower", "higher"])
def test_a_write_from_another_project_locks_the_requests_project_in_the_one_pass(
    world: World,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    filed_in: str,
) -> None:
    """The consent waits in one project; the write comes from an instance attached only to
    the other. The write withdraws it, so its project is locked with the writer's own in one
    pass in id order, before any human row: never after a project of a higher id."""
    me_id = agent_id(world)
    sibling, second_id = second_project(world, make_client)
    agents = {world.project_id: world.bot, second_id: sibling}
    lower, higher = sorted(agents)
    filer, writer = (lower, higher) if filed_in == "lower" else (higher, lower)
    confirm(world)
    assert put(agents[filer], {"text": "first"}).status_code == 202
    [request] = consents(world)
    order = record_locks(monkeypatch, me_id)
    if method == "PUT":
        done = put(agents[writer], {"text": NEW})
        assert done.status_code == 202, done.text
    else:
        done = agents[writer].delete("/me/public-note")
        assert done.status_code == 200, done.text
    assert status_of(migrated, request["id"]) == ("withdrawn", "superseded")
    assert_one_pass(order, {lower, higher})


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_the_agents_write_takes_its_owners_account_lock_before_the_profile(
    world: World, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    """The order of a deletion of the owner's account (§2.9: the account lock, then the
    projects, then the profiles): the agent's write takes that account lock shared before the
    profile's row, as every change of an account without its session does, so the two never
    each hold what the other waits for."""
    me_id = agent_id(world)
    assert put(world.bot, {"text": NOTE}).status_code == 200
    order = record_locks(monkeypatch, me_id)
    done = put(world.bot, {"text": NEW}) if method == "PUT" else world.bot.delete("/me/public-note")
    assert done.status_code == 200, done.text
    account = f"account:{world.owner.id}"
    assert account in order and "profile" in order, order
    assert order.index(account) < order.index("profile"), order


def test_the_profiles_deletion_locks_both_requests_projects_before_the_owners_row(
    world: World, make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A notice in one project and a consent in the other: the withdrawal of both locks both
    projects in one pass in id order before it closes the first, whose record locks the
    owner's human row (`public_note.withdraw`)."""
    me_id = agent_id(world)
    sibling, second_id = second_project(world, make_client)
    assert put(world.bot, {"text": NOTE}).status_code == 200  # the notice, in the first project
    confirm(world)
    assert put(sibling, {"text": NEW}).status_code == 202  # the consent, in the second
    [waiting], [notice] = consents(world), notices(world)
    order = record_locks(monkeypatch, me_id)
    with events.transaction(migrated) as conn:
        principal_locks.lock_principal(conn, me_id)  # the caller's, as `delete_profile`'s
        public_note.profile_deleted(conn, me_id)
    assert status_of(migrated, waiting["id"]) == ("withdrawn", "profile_deleted")
    assert status_of(migrated, notice["id"]) == ("withdrawn", "profile_deleted")
    assert_one_pass(order, {world.project_id, second_id})


def test_a_remove_takes_the_account_then_the_profile_then_every_project_in_one_pass(
    world: World, make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A moderation `remove` of the profile: its owner's account lock shared, the profile's
    row, then in one pass in id order the projects of the note's requests, which it withdraws,
    and of the memberships, where the picture is announced, before the owner's human row."""
    from maity_hub import motifs

    me_id = agent_id(world)
    sibling, second_id = second_project(world, make_client)
    name = motifs.current().motifs[0].name  # a picture to announce in every project
    assert world.owner.patch(f"/agents/{me_id}", {"avatar_motif": name}).status_code == 200
    confirm(world)
    assert put(sibling, {"text": NEW}).status_code == 202  # the consent, in the second project
    [waiting] = consents(world)
    report_id = report(world, world.anna, me_id)
    with migrated.connect() as conn:
        row = conn.execute(select(t.abuse_report).where(t.abuse_report.c.id == report_id)).one()
    order = record_locks(monkeypatch, me_id)
    with events.transaction(migrated) as conn:
        moderation._reset_profile(conn, row)
    assert status_of(migrated, waiting["id"]) == ("withdrawn", "moderation")
    account = f"account:{world.owner.id}"
    assert order.index(account) < order.index("profile"), order
    assert_one_pass(order, {world.project_id, second_id})


# --- the reads of a profile's requests: by the index, not over the instance's history -----------

PROFILE_INDEX = "ix_request_to_profile_status"
HISTORY = 600  # requests of others: to the owner in person, and to the project's owner
ON_REQUEST = re.compile(r"\bFROM request\b")


def request_statements(migrated: Engine, agent: str) -> dict[str, list[tuple[str, Any]]]:
    """For each read of the note on `request`, the statements it sends, with their parameters:
    the agent's and the owner's view (`last_decision`), the open requests a write locks and
    withdraws (`_open`) and the deletions' scrub (`forget_texts`, rolled back)."""
    from sqlalchemy import event

    calls: dict[str, Any] = {
        "view": lambda conn: public_note.view(conn, agent),
        "open": lambda conn: public_note.request_projects(conn, agent),
        "forget": lambda conn: public_note.forget_texts(conn, [agent]),
    }
    found: dict[str, list[tuple[str, Any]]] = {}
    for name, call in calls.items():
        sent: list[tuple[str, Any]] = []

        def note(
            _c: Any, _cur: Any, statement: str, parameters: Any, *_: Any, to: Any = sent
        ) -> None:
            if statement.lstrip().startswith("SELECT") and ON_REQUEST.search(statement):
                to.append((statement, parameters))

        with migrated.connect() as conn:
            event.listen(migrated, "before_cursor_execute", note)
            try:
                call(conn)
            finally:
                event.remove(migrated, "before_cursor_execute", note)
                conn.rollback()
        found[name] = sent
    return found


def test_the_notes_reads_of_requests_use_the_profile_index_beside_unrelated_history(
    world: World, migrated: Engine
) -> None:
    """`GET /me/public-note` (the owner's last answer) and the lookup of the open requests a
    write locks and withdraws read the profile's requests by `ix_request_to_profile_status`,
    never every request of the instance, for a profile with requests and for one without
    (SQLite's plan, with the statistics `migrate` collects; the index is in the schema for
    every database)."""
    from sqlalchemy import insert

    from maity_hub.db import collect_statistics

    if migrated.dialect.name != "sqlite":
        pytest.skip("the plan check reads SQLite's EXPLAIN QUERY PLAN")
    assert put(world.bot, {"text": NOTE}).status_code == 200  # a notice
    confirm(world)
    assert put(world.bot, {"text": NEW}).status_code == 202  # a consent
    [notice] = notices(world)
    with migrated.begin() as conn:
        row = dict(
            conn.execute(select(t.request).where(t.request.c.id == notice["id"])).one()._mapping
        )
        history = []
        for n in range(HISTORY):
            personal = n % 2 == 0
            history.append(
                row
                | {
                    "id": f"req-history{n:05d}",
                    "to_kind": "human" if personal else "owner",
                    "to_profile": None,
                    "to_human": row["to_human"] if personal else None,
                    "personal": personal,
                    "proposal": None,
                    "status": ("open", "answered", "withdrawn")[n % 3],
                }
            )
        conn.execute(insert(t.request), history)
    collect_statistics(migrated)
    for agent in (agent_id(world), "agt-norequests0"):
        reads = request_statements(migrated, agent)
        assert all(reads.values()), reads  # each read sends at least one statement on request
        with migrated.connect() as conn:
            for name, statements in reads.items():
                for statement, parameters in statements:
                    plan = [
                        str(line[-1])
                        for line in conn.exec_driver_sql(
                            f"EXPLAIN QUERY PLAN {statement}", parameters
                        )
                    ]
                    on_request = [line for line in plan if " request " in f"{line} "]
                    assert on_request, (name, plan)
                    assert all(PROFILE_INDEX in line for line in on_request), (name, plan)
