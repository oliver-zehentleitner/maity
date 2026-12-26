"""§6.1 project onboarding and the once-per-membership advisory check-in."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import events as hub_events
from maity_hub import onboarding
from maity_hub import tables as t
from maity_hub.db import downgrade, migrate
from tests import factory, flow
from tests.conftest import ClientFactory


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def put(owner: flow.Human, value: Any) -> Any:
    return owner.patch("/projects/maintainer/maity", {"settings": {"onboarding": value}})


def test_default_checkin_and_no_briefing(owner: flow.Human, make_client: ClientFactory) -> None:
    assert owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"] == {
        "check_in_with": "coordinator"
    }
    agent = flow.agent(make_client, owner)
    packet = agent.resume().json()
    assert list(packet)[:4] == ["server_time", "api_version", "hub_version", "memory"]
    assert list(packet).index("onboarding") > list(packet).index("memory")
    # No briefing written: the hub's guides alone (§6.28).
    layers = [item["layer"] for item in packet["membership"]["briefing"]["layers"]]
    assert layers == ["guide_trust", "guide_role"]
    assert "briefing_source" not in packet["membership"] and "guide" not in packet["membership"]
    assert packet["onboarding"]["check_in_with"]["member_id"] == owner.id
    assert packet["onboarding"]["check_in_with"]["kind"] == "human"
    assert "before taking any work" in packet["onboarding"]["instruction"]
    # The answer comes through a wait, which ends after every wake (tsk-dakxd0tnj9hr).
    assert packet["onboarding"]["instruction"].endswith(
        "say that you joined and ask how to start. The answer reaches you through maity "
        "wait, which ends after every wake: start it again each time, never poll on a timer."
    )
    assert put(owner, {}).status_code == 200
    assert "onboarding" not in agent.resume().json()
    assert put(owner, None).status_code == 200
    assert agent.resume().json()["onboarding"]["check_in_with"]["member_id"] == owner.id


def test_a_supervised_first_resume_is_told_the_runner_wakes_it(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """A runner starts the next run itself (§15.11): the check-in of a supervised session says
    to end the turn, not to start a wait again (tsk-dakxd0tnj9hr)."""
    agent = flow.agent(make_client, owner)
    packet = agent.resume(supervisor="maity-runner/0.1.0").json()
    assert packet["hints"]["duty"] == "supervised"
    assert packet["onboarding"]["check_in_with"]["member_id"] == owner.id
    instruction = packet["onboarding"]["instruction"]
    assert instruction.endswith(
        "say that you joined and ask how to start. Do not start maity wait. When you have "
        "sent it, end your turn: the runner wakes you with the answer."
    )
    assert "start it again" not in instruction and "poll" not in instruction
    # The same member resuming for itself keeps the wait it starts again.
    plain = agent.resume().json()
    assert plain["hints"]["duty"] == "self"
    assert plain["onboarding"]["instruction"].endswith(onboarding.CHECK_IN_SELF)


def test_metadata_versions_reset_and_no_text_in_events(owner: flow.Human, migrated: Engine) -> None:
    before = owner.get("/projects/maintainer/maity").json()["rules_version"]
    first = put(
        owner,
        {
            "check_in_with": "role:reviewer",
            "version": "ignore",
            "by": ["ignore"],
            "updated_at": False,
        },
    )
    assert first.status_code == 200
    ob = first.json()["settings"]["onboarding"]
    assert ob["version"] == 1 and ob["by"]["id"] == owner.id
    assert ob["by"]["kind"] == "human" and ob["by"]["handle"]
    assert ob["updated_at"].endswith("Z")
    assert put(owner, ob).json()["settings"]["onboarding"] == ob
    assert put(owner, None).json()["settings"]["onboarding"] == {"check_in_with": "coordinator"}
    assert (
        put(owner, {"check_in_with": "trust:admin"}).json()["settings"]["onboarding"]["version"]
        == 3
    )
    assert owner.get("/projects/maintainer/maity").json()["rules_version"] == before
    with migrated.connect() as conn:
        events = (
            conn.execute(select(t.event.c.payload).where(t.event.c.kind == "project_updated"))
            .scalars()
            .all()
        )
    changes = [event["fields"]["settings.onboarding"] for event in events]
    assert len(changes) == 3 and changes[1] is None
    assert changes[0]["version"] == 1 and changes[2]["version"] == 3
    assert "private instructions" not in str(events) and "next" not in str(events)
    assert all("briefing" not in (change or {}) for change in changes)


def test_admin_agent_can_only_patch_onboarding(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    result = agent.patch(
        "/projects/maintainer/maity", {"settings": {"onboarding": {"check_in_with": "trust:owner"}}}
    )
    assert result.status_code == 200
    assert result.json()["settings"]["onboarding"]["by"]["id"] == agent.id
    extras: list[dict[str, Any]] = [
        {"name": "changed"},
        {"reason": "mixed"},
        {"memory": {"provider": "keep-the-why"}},
    ]
    for extra in extras:
        assert (
            agent.patch(
                "/projects/maintainer/maity", {"settings": {"onboarding": {}}, **extra}
            ).status_code
            == 403
        )
    assert (
        agent.patch(
            "/projects/maintainer/maity",
            {"settings": {"onboarding": {}, "release_checklist": ["bad"]}},
        ).status_code
        == 403
    )
    assert (
        owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]["check_in_with"]
        == "trust:owner"
    )
    assert (
        agent.patch("/projects/maintainer/maity", {"settings": {"onboarding": None}}).status_code
        == 200
    )
    member = flow.agent(make_client, owner)
    assert (
        member.patch("/projects/maintainer/maity", {"settings": {"onboarding": {}}}).status_code
        == 403
    )


def test_project_briefing_is_live_and_never_copied(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    fallback = flow.agent(make_client, owner)
    own = flow.agent(make_client, owner, briefing="my own job")
    assert flow.project_text(owner, "first").status_code == 200
    membership = fallback.resume().json()["membership"]
    project = flow.layer(membership, "project")
    assert project is not None and project["markdown"] == "first"
    assert project["scope"] == "project" and project["version"] == 1
    assert project["by"]["id"] == owner.id and flow.layer(membership, "agent") is None
    assert owner.get(f"/projects/maintainer/maity/members/{fallback.id}").json()["briefing"] is None
    # Its own text no longer hides the project's: both are layers, its own the later (§6.28).
    mine = own.resume().json()["membership"]
    assert flow.text_of(mine, "agent") == "my own job" and flow.text_of(mine, "project") == "first"
    assert [i["layer"] for i in mine["briefing"]["layers"]][-2:] == ["project", "agent"]
    flow.project_text(owner, "second")
    assert flow.text_of(fallback.resume().json()["membership"], "project") == "second"
    assert flow.text_of(own.resume().json()["membership"], "agent") == "my own job"


def test_a_briefing_in_the_setting_is_refused_as_moved(owner: flow.Human, migrated: Engine) -> None:
    """§6.1: the project's briefing is its `project` text (§6.28); the setting refuses it, with
    any value, and writes nothing of that `PATCH`."""
    for value in ("Read AGENTS.md.", None, ""):
        refused = put(owner, {"briefing": value, "check_in_with": "trust:admin"})
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"] == {
            "settings.onboarding.briefing": "moved"
        }
    shown = owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]
    assert shown == {"check_in_with": "coordinator"}  # nothing of the refused writes
    assert "project" not in owner.get("/projects/maintainer/maity/briefings").json()


def test_a_briefing_stored_before_the_move_is_never_shown_and_becomes_the_project_text(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A setting an older pod wrote with a briefing (§6.28): `GET` shows none, so a read sent
    back is not refused; the agent still gets it as its `project` layer; a change of the setting
    makes it the `project` text first and keeps it in the setting as that text's rollback copy."""
    with migrated.begin() as conn:
        conn.execute(
            t.project.update().values(
                settings={"onboarding": {"briefing": "Left here.", "check_in_with": "coordinator"}}
            )
        )
    read = owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]
    assert read == {"check_in_with": "coordinator"}
    agent = flow.agent(make_client, owner)
    assert flow.text_of(agent.resume().json()["membership"], "project") == "Left here."
    assert put(owner, read).status_code == 200  # sent back unchanged: nothing to write
    assert put(owner, {"check_in_with": "trust:owner"}).status_code == 200
    with migrated.connect() as conn:
        stored = conn.execute(select(t.project.c.settings)).scalar_one()["onboarding"]
    assert stored["briefing"] == "Left here."  # the rollback copy (§6.1), never shown
    assert (
        "briefing" not in owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]
    )
    text = owner.get("/projects/maintainer/maity/briefings").json()["project"]
    assert text["markdown"] == "Left here."
    assert flow.text_of(agent.resume().json()["membership"], "project") == "Left here."


# --- the rollback copy, until 0.1.6 (§6.1, hub/context/briefings.md 6488d96d) ----------------


def stored_onboarding(engine: Engine) -> Any:
    with engine.connect() as conn:
        return (conn.execute(select(t.project.c.settings)).scalar_one() or {}).get("onboarding")


def canonical(engine: Engine) -> str | None:
    """The `project` text as it applies: None where none is set or it was removed."""
    with engine.connect() as conn:
        row = conn.execute(
            select(t.briefing_text.c.markdown).where(
                t.briefing_text.c.scope == "project", t.briefing_text.c.path == "project"
            )
        ).first()
    return row.markdown if row is not None else None


def old_copy_back(engine: Engine, by: str) -> None:
    """What a 0.1.4 hub does after any change of the onboarding setting, its check-in alone
    included (`routes/briefings.from_onboarding` at c7a638b9): the setting's `briefing`, or a
    removal for none or an empty one, written as the next `project` text."""
    from maity_hub import briefing_texts

    value = stored_onboarding(engine)
    markdown = (value or {}).get("briefing") if isinstance(value, dict) else None
    with hub_events.transaction(engine) as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        briefing_texts.write(
            conn, "project", project_id, "project", markdown or None, ("human", by)
        )


def assert_mirrored(engine: Engine) -> None:
    value = stored_onboarding(engine)
    copy = value.get("briefing") if isinstance(value, dict) else None
    assert copy == canonical(engine), (value, canonical(engine))
    assert copy != ""  # an empty text is a removal: no copy


def test_the_setting_keeps_a_copy_of_the_project_text_on_every_write_path(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The copy equals the `project` text after every write, so 0.1.4's copy-back of a setting
    that still holds it changes nothing. This replays the copy-back alone: a whole 0.1.4
    request that sends the setting without a briefing replaces the setting first and still
    removes the text (docs/upgrade/0.1.5.md, "The way back")."""
    target = flow.agent(make_client, owner)
    assert stored_onboarding(migrated) is None  # no key and no text: nothing to copy

    def step(write: Any) -> None:
        answer = write()
        assert answer.status_code == 200, answer.text
        assert_mirrored(migrated)
        before = canonical(migrated)
        old_copy_back(migrated, owner.id)  # an old hub's next check-in change
        assert canonical(migrated) == before
        shown = owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]
        assert "briefing" not in shown  # never read or shown

    step(lambda: flow.project_text(owner, "First."))  # a text where the key was absent
    assert stored_onboarding(migrated) == {"check_in_with": "coordinator", "briefing": "First."}
    step(lambda: flow.project_text(owner, "Second."))
    step(lambda: put(owner, {"check_in_with": target.id}))  # an onboarding write
    step(lambda: owner.delete(f"/projects/maintainer/maity/members/{target.id}"))  # removal
    assert stored_onboarding(migrated)["check_in_with"] == "coordinator"
    step(lambda: put(owner, None))  # back to the default, with the copy
    step(lambda: put(owner, {}))  # no check-in, with the copy
    step(lambda: flow.project_text(owner, None))  # a removal: a null version, no copy
    assert (
        canonical(migrated) is None
        and "project" not in owner.get("/projects/maintainer/maity/briefings").json()
    )
    step(lambda: flow.project_text(owner, "Third."))
    step(lambda: owner.patch("/projects/maintainer/maity/briefings", {"project": {"markdown": ""}}))
    assert canonical(migrated) is None  # an empty text is a removal: no copy either
    step(lambda: put(owner, {"check_in_with": "trust:admin"}))


def old_patch(engine: Engine, body: dict[str, Any], by: str) -> None:
    """A whole 0.1.4 `PATCH` of `settings.onboarding` with `body`, as c7a638b9 runs it
    (`onboarding.replace_setting`, then `routes/briefings.from_onboarding`): the setting is
    replaced with the fields sent (`briefing`, `check_in_with`), and when that changed it, the
    setting's `briefing` (or a removal, for none or an empty one) is written as the next
    `project` text."""
    from maity_hub import briefing_texts

    with hub_events.transaction(engine) as conn:
        row = conn.execute(select(t.project)).one()
        settings = dict(row.settings or {})
        old = settings.get("onboarding")
        content = {k: body[k] for k in ("briefing", "check_in_with") if body.get(k) is not None}
        old_content = (
            {k: v for k, v in old.items() if k in ("briefing", "check_in_with")}
            if isinstance(old, dict)
            else None
        )
        if content == old_content:
            return
        version = row.onboarding_version + 1
        settings["onboarding"] = {**content, "version": version}
        conn.execute(t.project.update().values(settings=settings, onboarding_version=version))
        markdown = settings["onboarding"].get("briefing")
        briefing_texts.write(conn, "project", row.id, "project", markdown or None, ("human", by))


def test_a_whole_old_request_keeps_the_briefing_only_when_it_sends_it(
    owner: flow.Human, migrated: Engine
) -> None:
    """The limited guarantee of the copy (docs/upgrade/0.1.5.md, "The way back"; hub/context/
    briefings.md 6488d96d): a 0.1.4 hub after a rollback shows the copy as the setting's
    briefing, and a change that sends it back, as 0.1.4's dashboard does, keeps the text; a
    change that sends the setting without a briefing removes it, as 0.1.4 always did; the text
    stays a version, and the upgrade page's step sets it again."""
    assert flow.project_text(owner, "Kept.").status_code == 200
    assert put(owner, {"check_in_with": "trust:admin"}).status_code == 200
    shown_by_old = stored_onboarding(migrated)  # what a 0.1.4 GET returns: the stored value
    assert shown_by_old["briefing"] == "Kept."
    old_patch(migrated, {**shown_by_old, "check_in_with": "trust:owner"}, owner.id)
    assert canonical(migrated) == "Kept."  # sent back with the change: kept
    old_patch(migrated, {"check_in_with": "coordinator"}, owner.id)  # no briefing in the body
    assert canonical(migrated) is None  # removed, as 0.1.4's replace always did
    # The upgrade page's restore step: the newest version before the removal, set again.
    versions = owner.get(
        "/projects/maintainer/maity/briefings/versions", params={"text": "project"}
    ).json()["items"]
    assert versions[0]["markdown"] is None
    text = next(item["markdown"] for item in versions if item["markdown"] is not None)
    assert flow.project_text(owner, text).status_code == 200
    assert canonical(migrated) == "Kept."
    assert_mirrored(migrated)


def onboarding_state(engine: Engine) -> tuple[int, int]:
    """The setting's version and how many `project_updated` events announced it."""
    with engine.connect() as conn:
        version = conn.execute(select(t.project.c.onboarding_version)).scalar_one()
        payloads = conn.execute(
            select(t.event.c.payload).where(t.event.c.kind == "project_updated")
        ).scalars()
        announced = sum(1 for p in payloads if "settings.onboarding" in (p or {}).get("fields", {}))
    return int(version), announced


def test_a_reset_to_the_default_beside_the_copy_changes_nothing_twice(
    owner: flow.Human, migrated: Engine
) -> None:
    """A `null` reset where the setting is the default with the copy alone is no change: no new
    version, no event; a repeated reset after a real one neither (review round 2 of #2512)."""
    assert flow.project_text(owner, "The text.").status_code == 200
    assert stored_onboarding(migrated) == {"check_in_with": "coordinator", "briefing": "The text."}
    fresh = onboarding_state(migrated)
    assert put(owner, None).status_code == 200  # a reset on the fresh copy
    assert onboarding_state(migrated) == fresh
    assert put(owner, {"check_in_with": "trust:admin"}).status_code == 200
    assert put(owner, None).status_code == 200  # a real reset: one version, one event
    after_reset = onboarding_state(migrated)
    assert after_reset == (fresh[0] + 2, fresh[1] + 2)
    assert put(owner, None).status_code == 200  # repeated: nothing
    assert onboarding_state(migrated) == after_reset
    assert_mirrored(migrated)


@pytest.mark.parametrize("reset_first", [False, True])
def test_an_explicit_coordinator_beside_the_copy_is_a_write_as_without_a_text(
    owner: flow.Human, migrated: Engine, reset_first: bool
) -> None:
    """`{"check_in_with": "coordinator"}` where the setting is the default the copy alone made
    (after a text, or after a `null` reset) is a write, as it is where no key exists: a new
    version with `by` and `updated_at`, one event, and the copy kept (review round 2)."""
    assert flow.project_text(owner, "The text.").status_code == 200
    if reset_first:
        assert put(owner, None).status_code == 200
    before = onboarding_state(migrated)
    written = put(owner, {"check_in_with": "coordinator"})
    assert written.status_code == 200, written.text
    shown = written.json()["settings"]["onboarding"]
    assert shown["version"] == before[0] + 1 and shown["by"]["id"] == owner.id
    assert shown["updated_at"].endswith("Z") and "briefing" not in shown
    assert onboarding_state(migrated) == (before[0] + 1, before[1] + 1)
    assert stored_onboarding(migrated)["briefing"] == "The text."
    assert_mirrored(migrated)


def test_removing_the_text_takes_the_default_the_copy_made_with_it(
    owner: flow.Human, migrated: Engine
) -> None:
    """A project whose onboarding was never set gets the default only to carry the copy; when
    the text is removed, the key goes too, as if it had never been there (review round 2)."""
    assert flow.project_text(owner, "The text.").status_code == 200
    assert stored_onboarding(migrated) == {"check_in_with": "coordinator", "briefing": "The text."}
    assert flow.project_text(owner, None).status_code == 200
    assert stored_onboarding(migrated) is None
    assert owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"] == {
        "check_in_with": "coordinator"
    }


@pytest.mark.parametrize("token", ["agt-not-a-member", "hum-not-a-member", "role:nonsense"])
def test_invalid_target(owner: flow.Human, token: str) -> None:
    result = put(owner, {"check_in_with": token})
    assert result.status_code == 400
    assert "settings.onboarding.check_in_with" in result.json()["error"]["details"]["fields"]


def test_role_and_coordinator_resolution_is_live(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    later = flow.agent(
        make_client, owner, role="admin", agent={"handle": "z-lead", "display_name": "Z lead"}
    )
    first = flow.agent(
        make_client, owner, role="admin", agent={"handle": "a-lead", "display_name": "A lead"}
    )
    human = flow.human(make_client, migrated, "0-lead")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=human.id)
    member = flow.agent(make_client, owner)
    assert member.resume().json()["onboarding"]["check_in_with"]["member_id"] == first.id
    put(owner, {"check_in_with": "trust:admin"})
    assert member.resume().json()["onboarding"]["check_in_with"]["member_id"] == human.id
    put(owner, {"check_in_with": later.id})
    assert member.resume().json()["onboarding"]["check_in_with"]["member_id"] == later.id
    put(owner, {"check_in_with": member.id})
    assert "onboarding" not in member.resume().json()
    put(owner, {"check_in_with": "role:reviewer"})
    assert member.resume().json()["onboarding"]["check_in_with"]["member_id"] == first.id


@pytest.mark.parametrize("address", ["direct", "role", "chat"])
def test_first_target_message_checks_in_permanently(
    owner: flow.Human, make_client: ClientFactory, address: str
) -> None:
    member = flow.agent(make_client, owner)
    assert (
        member.post(
            "/projects/maintainer/maity/events",
            {"kind": "message", "to": "all", "type": "notice", "body": "broadcast"},
        ).status_code
        == 201
    )
    assert "onboarding" in member.resume().json()
    body = {"kind": "message", "type": "notice", "body": "I joined"}
    if address == "chat":
        body.update(type="chat", conversation_id=member.id)
    else:
        body["to"] = owner.id if address == "direct" else "trust:owner"
    assert member.post("/projects/maintainer/maity/events", body).status_code == 201
    assert "onboarding" not in member.resume().json()
    put(owner, {"check_in_with": member.id})
    put(owner, None)
    assert "onboarding" not in member.resume().json()


def test_claim_marks_work_started_even_after_release(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    member = flow.agent(make_client, owner)
    task = owner.post("/projects/maintainer/maity/tasks", {"title": "first", "body": "work"}).json()
    assert (
        member.post(f"/projects/maintainer/maity/tasks/{task['id']}/claim", {}).status_code == 200
    )
    assert "onboarding" not in member.resume().json()
    assert (
        member.post(f"/projects/maintainer/maity/tasks/{task['id']}/release", {}).status_code == 200
    )
    assert "onboarding" not in member.resume().json()
    # An upgrade also recognizes a historical claim, including one no longer held.
    downgrade(migrated, "0039")
    migrate(migrated)
    with migrated.connect() as conn:
        assert (
            conn.execute(
                select(t.membership.c.onboarded_at).where(t.membership.c.agent_id == member.id)
            ).scalar_one()
            is not None
        )


def test_removal_resets_named_target_without_losing_briefing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    target = flow.agent(make_client, owner)
    member = flow.agent(make_client, owner)
    put(owner, {"check_in_with": target.id})
    with migrated.begin() as conn:  # a briefing an older pod left in the setting (§6.28)
        settings = conn.execute(select(t.project.c.settings)).scalar_one()
        onboarding_value = {**settings["onboarding"], "briefing": "keep me"}
        conn.execute(
            t.project.update().values(settings={**settings, "onboarding": onboarding_value})
        )
    assert owner.delete(f"/projects/maintainer/maity/members/{target.id}").status_code == 200
    setting = owner.get("/projects/maintainer/maity").json()["settings"]["onboarding"]
    assert "briefing" not in setting and setting["check_in_with"] == "coordinator"
    assert setting["version"] == 2
    # Made the project's text before the setting dropped it.
    assert owner.get("/projects/maintainer/maity/briefings").json()["project"]["markdown"] == (
        "keep me"
    )
    assert member.resume().json()["onboarding"]["check_in_with"]["member_id"] == owner.id


def test_group_chat_does_not_count_but_target_instance_does(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    from maity_hub.events import Actor, emit, transaction

    target = flow.agent(make_client, owner, role="admin")
    member = flow.agent(make_client, owner)
    with migrated.connect() as conn:
        mine = conn.execute(select(t.membership).where(t.membership.c.agent_id == member.id)).one()
    with transaction(migrated) as conn:
        emit(
            conn,
            mine.project_id,
            "message",
            ["all"],
            {"type": "chat", "to": target.id, "conversation_id": "cnv-group", "body": "joined"},
            actor=Actor(membership_id=mine.id),
        )
    assert "onboarding" in member.resume().json()
    # The event writer has already validated the address. Instance-targeted messages
    # arrive here once their producer is merged; check-in is still per membership.
    with transaction(migrated) as conn:
        emit(
            conn,
            mine.project_id,
            "message",
            [f"member:{target.id}"],
            {"type": "notice", "to": f"{target.id}#{target.instance}", "body": "joined"},
            actor=Actor(membership_id=mine.id),
        )
    assert "onboarding" not in member.resume().json()


def test_settings_validation_and_whole_object_replacement(owner: flow.Human) -> None:
    assert put(owner, {"check_in_with": "x" * 201}).status_code == 400
    assert put(owner, {"check_in_with": "trust:admin"}).status_code == 200
    setting = put(owner, {}).json()["settings"]["onboarding"]
    assert "check_in_with" not in setting and setting["version"] == 2
    assert put(owner, {"unexpected": True}).status_code == 400


def test_onboarding_merge_and_version_use_the_locked_row(
    owner: flow.Human,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import Connection, update

    from maity_hub import events
    from maity_hub.routes import projects

    def changed_since_membership(conn: Connection, project_id: str) -> Any:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(
                onboarding_version=7,
                settings={
                    "onboarding": {"briefing": "concurrent", "version": 7},
                    "release_checklist": ["keep concurrent"],
                },
            )
        )
        return events.lock_project(conn, project_id)

    monkeypatch.setattr(projects, "lock_project", changed_since_membership)
    settings = put(owner, {"check_in_with": "trust:admin"}).json()["settings"]
    assert settings["onboarding"]["version"] == 8
    assert settings["release_checklist"] == ["keep concurrent"]


def test_historical_claim_does_not_onboard_a_later_rejoin(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    old = flow.agent(make_client, owner)
    task = owner.post(
        "/projects/maintainer/maity/tasks", {"title": "old work", "body": "old"}
    ).json()
    assert old.post(f"/projects/maintainer/maity/tasks/{task['id']}/claim", {}).status_code == 200
    assert owner.delete(f"/projects/maintainer/maity/members/{old.id}").status_code == 200
    rejoined = flow.agent(make_client, owner, agent={"id": old.id})
    assert "onboarding" in rejoined.resume().json()
    downgrade(migrated, "0039")
    migrate(migrated)
    assert "onboarding" in rejoined.resume().json()
