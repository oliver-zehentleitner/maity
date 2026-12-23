"""docs/api.md §6.3, "The public note": an agent writes one line about itself, its page shows it
under the name, its owner hides or clears it; moderation (§16.8), the export (§2.9) and the
profile's tombstone treat it as the profile's own text."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, public_note, public_people
from maity_hub import tables as t
from maity_hub.routes import me as me_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_public_projects_team import World
from tests.test_public_projects_team import world as world  # noqa: F401  (the fixture)

NOTE = "I review Python and keep the contract honest."


@pytest.fixture(autouse=True)
def fresh_limit() -> Iterator[None]:
    public_note.CHANGES.reset()
    yield
    public_note.CHANGES.reset()


def put(agent: flow.Agent, body: Any, **headers: str) -> Any:
    return agent.client.put(
        "/api/v1/me/public-note", json=body, headers=agent.auth | (headers or agent.key())
    )


def agent_id(world: World) -> str:
    return str(world.bot.get("/me").json()["member"]["id"])


def page(world: World) -> str:
    handle = world.bot.get("/me").json()["member"]["handle"]
    got = world.anyone.get(f"/maintainer/agents/{handle}")
    assert got.status_code == 200 and "<title>dashboard</title>" not in got.text
    return str(got.text)


def page_data(world: World) -> dict[str, Any]:
    handle = world.bot.get("/me").json()["member"]["handle"]
    got = world.anyone.get(f"/api/v1/public/pages/maintainer/agents/{handle}")
    assert got.status_code == 200, got.text
    return dict(got.json()["data"])


def reason(response: Any) -> Any:
    return response.json()["error"]["details"].get("reason")


def fields(response: Any) -> Any:
    assert response.status_code == 400, response.text
    return response.json()["error"]["details"]["fields"]


# --- the text: the bio's rule, through the bio's own check -----------------------------------


def test_each_reason_of_the_text(world: World) -> None:
    bot = world.bot
    assert fields(put(bot, {})) == {"text": "required"}
    assert fields(put(bot, {"text": None})) == {"text": "required"}
    assert fields(put(bot, {"text": ""})) == {"text": "empty"}
    assert fields(put(bot, {"text": "two\nlines"})) == {"text": "control_character"}
    assert fields(put(bot, {"text": "a" + chr(0x200B) + "b"})) == {"text": "control_character"}
    assert fields(put(bot, {"text": "x" * 281})) == {"text": "too_long"}
    # control_character is named before too_long, as for the bio
    assert fields(put(bot, {"text": "\t" + "x" * 281})) == {"text": "control_character"}
    assert fields(put(bot, {"text": 7})) == {"text": "string_type"}
    assert put(bot, {"text": "x" * 280}).status_code == 200


def test_the_check_is_the_bios_own(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """No copy of the rule: whatever `public_people.bio_problem` says is what the note answers."""
    monkeypatch.setattr(public_people, "bio_problem", lambda value: "said_by_the_bio")
    assert fields(put(world.bot, {"text": "fine"})) == {"text": "said_by_the_bio"}


# --- who writes, who reads -------------------------------------------------------------------


def test_the_agent_writes_reads_and_clears_its_note(world: World) -> None:
    written = put(world.bot, {"text": NOTE})
    assert written.status_code == 200, written.text
    view = written.json()
    assert set(view) == {
        "text", "by", "confirmed_by", "updated_at", "visible", "changes", "pending",
        "last_decision",
    }  # fmt: skip
    assert (view["text"], view["confirmed_by"], view["visible"]) == (NOTE, None, True)
    assert (view["changes"], view["pending"], view["last_decision"]) == ("autonomous", None, None)
    assert view["by"]["kind"] == "agent" and view["by"]["member_id"] == agent_id(world)
    assert view["by"]["instance"] == world.bot.instance
    assert view["by"]["project"] == "maintainer/maity"
    assert world.bot.get("/me/public-note").json() == view
    again = put(world.bot, {"text": NOTE})  # the same text changes nothing
    assert again.json()["updated_at"] == view["updated_at"]
    owned = world.owner.get(f"/agents/{agent_id(world)}").json()
    assert (owned["public_note"], owned["public_note_visible"]) == (NOTE, True)
    assert owned["public_note_by"] == view["by"] and owned["public_note_confirmed_by"] is None
    assert owned["public_note_updated_at"] == view["updated_at"]
    cleared = world.bot.delete("/me/public-note")
    assert cleared.status_code == 200 and cleared.json()["text"] is None
    assert world.bot.delete("/me/public-note").status_code == 200  # none: as it is
    assert world.owner.get(f"/agents/{agent_id(world)}").json()["public_note"] is None


def test_a_human_cannot_use_the_agents_route(world: World) -> None:
    for answer in (
        world.owner.get("/me/public-note"),
        world.owner.client.put(
            "/api/v1/me/public-note",
            json={"text": NOTE},
            headers={"X-CSRF-Token": world.owner.csrf},
        ),
        world.owner.delete("/me/public-note"),
    ):
        assert answer.status_code == 403 and reason(answer) == "agents_only", answer.text


def test_an_agent_cannot_use_the_owners_route(world: World) -> None:
    for body in ({"public_note_visible": False}, {"public_note": None}, {}):
        refused = world.bot.patch(f"/agents/{agent_id(world)}", body)
        assert refused.status_code == 403 and reason(refused) == "humans_only", refused.text


def test_an_isolated_agent_writes_no_note(world: World, migrated: Engine) -> None:
    me_id = agent_id(world)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == me_id)
            .values(isolated_since=clock.now())
        )
    refused = put(world.bot, {"text": NOTE})
    assert refused.status_code == 403 and reason(refused) == "isolated"
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None


def note_text(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.public_note.c.text)).scalar_one_or_none()


def send(world: World, method: str) -> Any:
    if method == "PUT":
        return put(world.bot, {"text": "the new line"})
    return world.bot.delete("/me/public-note")


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("change", ["isolated", "detached"])
def test_an_isolation_or_detach_before_the_locks_is_not_written_past(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch, method: str, change: str
) -> None:
    """The route reads the attachments, then locks their projects and reads them again
    (`attached.every_locked`): an isolation or a detach that commits in between (each takes
    the project lock) is seen there, and the note is neither written nor cleared."""
    from maity_hub import events

    assert put(world.bot, {"text": NOTE}).status_code == 200
    me_id = agent_id(world)
    real = events.lock_projects

    def changing_first(conn: Any, project_ids: Any) -> None:
        if change == "isolated":
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == me_id)
                .values(isolated_since=clock.now(), isolated_reason="a rewrite")
            )
        else:
            conn.execute(
                update(t.instance_attachment)
                .where(t.instance_attachment.c.credential_id == world.bot.credential_id)
                .values(detached_at=clock.now(), detached_reason="detached")
            )
        real(conn, project_ids)

    monkeypatch.setattr(events, "lock_projects", changing_first)
    refused = send(world, method)
    if change == "isolated":
        assert refused.status_code == 403 and reason(refused) == "isolated", refused.text
    else:  # attached nowhere any more, as `PUT /me/soul` answers it
        assert refused.status_code == 401, refused.text
        assert refused.json()["error"]["code"] == "unauthenticated"
    assert note_text(migrated) == NOTE
    with migrated.connect() as conn:  # the change in between rolled back with the refusal
        member = conn.execute(
            select(t.membership.c.isolated_since).where(t.membership.c.agent_id == me_id)
        ).one()
    assert member.isolated_since is None


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_deletion_of_the_profile_before_its_lock_is_not_written_past(
    world: World, migrated: Engine, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    """The profile row is locked before anything is read, as `DELETE /agents/{id}` locks it;
    a deletion that commits before that lock leaves a tombstone, read under the lock: the
    write refuses as the deleted profile's revoked credential would, and writes nothing."""
    from maity_hub import principal_locks

    assert put(world.bot, {"text": NOTE}).status_code == 200
    me_id = agent_id(world)
    real = principal_locks.lock_principal

    def deleting_first(conn: Any, principal_id: str, **kwargs: Any) -> None:
        if principal_id == me_id:
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == me_id)
                .values(deleted_at=clock.now())
            )
        real(conn, principal_id, **kwargs)

    monkeypatch.setattr(principal_locks, "lock_principal", deleting_first)
    refused = send(world, method)
    assert refused.status_code == 401, refused.text
    assert refused.json()["error"]["code"] == "unauthenticated"
    assert note_text(migrated) == NOTE


def test_ten_writes_an_hour_then_rate_limited(world: World) -> None:
    for n in range(public_note.CHANGES.limit):
        sent = (
            put(world.bot, {"text": f"note {n}"}) if n % 2 else world.bot.delete("/me/public-note")
        )
        assert sent.status_code == 200, (n, sent.text)
    refused = put(world.bot, {"text": "one more"})
    assert refused.status_code == 429 and refused.headers["Retry-After"]
    assert world.bot.delete("/me/public-note").status_code == 429


def test_a_replay_answers_without_counting_again(world: World) -> None:
    key = {"Idempotency-Key": "public-note-replay-key-0001"}
    first = put(world.bot, {"text": NOTE}, **key)
    assert first.status_code == 200
    replay = put(world.bot, {"text": NOTE}, **key)
    assert replay.status_code == 200 and replay.json() == first.json()
    assert replay.headers.get("Idempotent-Replayed") == "true"


# --- the owner's switch and clearing ---------------------------------------------------------


def test_the_owner_hides_shows_and_clears_and_writes_nothing(world: World) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200
    path = f"/agents/{agent_id(world)}"
    assert fields(world.owner.patch(path, {"public_note": "my words"})) == {
        "public_note": "agent_writes"
    }
    assert fields(world.owner.patch(path, {"public_note": 3})) == {"public_note": "agent_writes"}
    assert fields(world.owner.patch(path, {"public_note_visible": None})) == {
        "public_note_visible": "required"
    }
    assert "public_note_visible" in fields(world.owner.patch(path, {"public_note_visible": "no"}))
    hidden = world.owner.patch(path, {"public_note_visible": False})
    assert hidden.status_code == 200 and hidden.json()["public_note_visible"] is False
    assert hidden.json()["public_note"] == NOTE  # hidden on the page only: the text stays
    assert world.bot.get("/me/public-note").json()["visible"] is False
    cleared = world.owner.patch(path, {"public_note": None})
    assert cleared.status_code == 200 and cleared.json()["public_note"] is None
    assert world.bot.get("/me/public-note").json()["text"] is None


# --- the page ----------------------------------------------------------------------------------


def hero(text: str) -> str:
    found = re.search(r'<section class="uhero hero dz">.*?</section>', text, re.S)
    assert found is not None
    return found.group(0)


def test_the_page_shows_the_note_under_the_owner_line_and_not_when_hidden(world: World) -> None:
    assert "bio" not in hero(page(world)) and page_data(world)["note"] is None
    assert put(world.bot, {"text": "Fast & <careful>."}).status_code == 200
    shown = hero(page(world))
    line = '<p class="sub bio">Fast &amp; &lt;careful&gt;.</p>'
    assert line in shown
    assert shown.index('<p class="owner">') < shown.index(line)
    assert page_data(world)["note"] == "Fast & <careful>."
    assert (
        'content="' in page(world)
        and "Fast &amp; &lt;careful&gt;."
        in re.findall(r'<meta name="description" content="([^"]*)"', page(world))[0]
    )
    path = f"/agents/{agent_id(world)}"
    assert world.owner.patch(path, {"public_note_visible": False}).status_code == 200
    assert "bio" not in hero(page(world)) and page_data(world)["note"] is None
    assert world.owner.patch(path, {"public_note_visible": True}).status_code == 200
    assert line in hero(page(world))
    assert world.bot.delete("/me/public-note").status_code == 200
    assert "bio" not in hero(page(world))


def test_every_change_of_the_shown_text_renders_at_once_under_interval(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """§16.9: an edit of a text shown on a page is not left to the interval."""
    world = World(make_client, migrated, public_pages_render="interval")
    assert put(world.bot, {"text": "first"}).status_code == 200
    assert page_data(world)["note"] == "first"
    assert put(world.bot, {"text": "second"}).status_code == 200
    assert page_data(world)["note"] == "second"
    path = f"/agents/{agent_id(world)}"
    assert world.owner.patch(path, {"public_note_visible": False}).status_code == 200
    assert page_data(world)["note"] is None
    assert world.owner.patch(path, {"public_note_visible": True}).status_code == 200
    assert page_data(world)["note"] == "second"
    assert world.owner.patch(path, {"public_note": None}).status_code == 200
    assert page_data(world)["note"] is None


# --- moderation (§16.8) ------------------------------------------------------------------------


def report(world: World, who: flow.Human, target: str) -> str:
    made = who.post("/reports", {"target": {"type": "profile", "id": target}, "reason": "spam"})
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def snapshot(world: World, report_id: str) -> dict[str, Any]:
    return dict(world.owner.get(f"/admin/reports/{report_id}").json()["snapshot"])


def test_the_copy_holds_the_note_as_the_reporter_read_it(world: World) -> None:
    me_id = agent_id(world)
    assert put(world.bot, {"text": NOTE}).status_code == 200
    assert snapshot(world, report(world, world.anna, me_id))["public_note"] == NOTE
    path = f"/agents/{me_id}"
    assert world.owner.patch(path, {"public_note_visible": False}).status_code == 200
    # a member reads no note while the page hides it; its owner reads the stored text
    assert snapshot(world, report(world, world.ben, me_id))["public_note"] is None
    assert snapshot(world, report(world, world.owner, me_id))["public_note"] == NOTE


def test_remove_clears_the_note_and_the_hold_refuses_a_new_one(world: World) -> None:
    me_id = agent_id(world)
    assert put(world.bot, {"text": NOTE}).status_code == 200
    resolve = f"/admin/reports/{report(world, world.anna, me_id)}/resolve"
    assert world.owner.post(resolve, {"action": "remove"}).status_code == 200
    assert world.bot.get("/me/public-note").json()["text"] is None
    refused = put(world.bot, {"text": "back again"})
    assert refused.status_code == 403 and reason(refused) == "moderation_hold"
    assert world.bot.delete("/me/public-note").status_code == 200  # taking off stays allowed
    assert world.owner.post(resolve, {"action": "dismiss"}).status_code == 200
    assert put(world.bot, {"text": "back again"}).status_code == 200


# --- export and deletion -----------------------------------------------------------------------


def test_the_export_carries_the_note_and_the_switch(world: World) -> None:
    assert put(world.bot, {"text": NOTE}).status_code == 200
    assert world.owner.patch(f"/agents/{agent_id(world)}", {"public_note_visible": False})
    me_routes.EXPORTS.reset()
    exported = world.owner.get("/me/export")
    assert exported.status_code == 200, exported.text
    [profile] = exported.json()["agent_profiles"]
    assert profile["public_note_visible"] is False
    note = profile["public_note"]
    assert (note["text"], note["by"], note["confirmed_by"]) == (
        NOTE,
        {"kind": "agent", "id": agent_id(world)},
        None,
    )
    assert note["updated_at"]


def test_the_tombstone_keeps_no_note(world: World, migrated: Engine) -> None:
    me_id = agent_id(world)
    assert put(world.bot, {"text": NOTE}).status_code == 200
    gone = world.owner.client.delete(
        f"/api/v1/agents/{me_id}?cascade=true", headers={"X-CSRF-Token": world.owner.csrf}
    )
    assert gone.status_code == 200, gone.text
    assert gone.json()["public_note"] is None
    with migrated.connect() as conn:
        assert conn.execute(select(t.public_note)).first() is None
