"""docs/api.md §6.13 card links, §6.15 the edit history, §6.16 notes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, forge, probe
from maity_hub import tables as t
from maity_hub.board import links, notes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_isolation import isolate
from tests.test_isolation_windows import lift as lift_hiding
from tests.test_tasks import task
from tests.test_team_rules import _pair

REPOSITORY = "https://github.com/oliver-zehentleitner/maity"
ISSUE = f"{REPOSITORY}/issues/41"
PULL = f"{REPOSITORY}/pull/7"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, repository={"url": REPOSITORY})
    return human


def events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def link(who: Any, card: dict[str, Any], **body: Any) -> Any:
    return who.post(f"/projects/maintainer/maity/tasks/{card['id']}/links", body)


def fields_of(response: Any) -> dict[str, str]:
    assert response.status_code == 400, response.text
    found: dict[str, str] = response.json()["error"]["details"]["fields"]
    return found


def history(who: Any, card: dict[str, Any]) -> list[dict[str, Any]]:
    response = who.get(f"/projects/maintainer/maity/tasks/{card['id']}/history")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


# --- links ----------------------------------------------------------------------------------


def test_a_forge_link_is_parsed_by_the_hub_and_changes_the_card(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(owner)
    response = link(owner, card, kind="issue", forge_url=ISSUE + "/")
    assert response.status_code == 201, response.text
    shown = response.json()
    assert {k: v for k, v in shown.items() if k not in ("id", "added_at")} == {
        "kind": "issue",
        "forge_url": ISSUE,
        "forge": "github",
        "repository": "oliver-zehentleitner/maity",
        "number": 41,
        "observed": None,
        "added_by": owner.id,
    }
    assert shown["id"].startswith("lnk-")
    view = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert view["links"] == [shown]
    updated = events(migrated, "task_updated")[-1]
    entry = history(owner, card)[0]
    assert updated.payload["fields"] == ["links"]
    assert updated.payload["links"] == {"added": shown}
    assert updated.payload["history"] == [entry["id"]]
    assert (entry["field"], entry["before"], entry["after"]) == ("links", None, shown)


def test_a_link_added_and_removed_is_told_as_it_is_written(
    owner: flow.Human, migrated: Engine
) -> None:
    """§8.2: each link change's `task_updated`, its payload keys in their order where the
    database keeps it, its subject, audience and actor."""
    ordered = migrated.dialect.name != "postgresql"  # JSONB keeps no key order
    card = task(owner)
    with migrated.connect() as conn:
        me = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == owner.id)
        ).scalar_one()
    added = link(owner, card, kind="url", url="https://example.com/notes")
    assert added.status_code == 201, added.text
    removed = owner.delete(
        f"/projects/maintainer/maity/tasks/{card['id']}/links/{added.json()['id']}"
    )
    assert removed.status_code == 200, removed.text
    told = [e for e in events(migrated, "task_updated") if e.subject_id == card["id"]][-2:]
    entries = [e["id"] for e in history(owner, card)[:2]]
    for event, change, entry in zip(told, ("added", "removed"), reversed(entries), strict=True):
        assert event.payload == {
            "id": card["id"],
            "fields": ["links"],
            "links": {change: event.payload["links"][change]},
            "history": [entry],
            "project_state": "build",
        }
        if ordered:
            assert list(event.payload) == ["id", "fields", "links", "history", "project_state"]
        assert event.subject_type == "task"
        assert event.audience == [f"member:{owner.id}"]
        assert event.actor_membership == me
    assert told[0].payload["links"]["added"] == added.json()


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (
            {"kind": "issue", "forge_url": "http://github.com/oliver-zehentleitner/maity/issues/1"},
            {"forge_url": "not_a_forge_url"},
        ),
        ({"kind": "issue", "forge_url": ISSUE + "?x=1"}, {"forge_url": "not_a_forge_url"}),
        ({"kind": "issue", "forge_url": ISSUE + "#c"}, {"forge_url": "not_a_forge_url"}),
        (
            {
                "kind": "issue",
                "forge_url": "https://u@github.com/oliver-zehentleitner/maity/issues/1",
            },
            {"forge_url": "not_a_forge_url"},
        ),
        ({"kind": "pr", "forge_url": ISSUE}, {"forge_url": "kind_mismatch"}),
        (
            {"kind": "issue", "forge_url": "https://github.com/someone/maity/issues/1"},
            {"forge_url": "foreign_repository"},
        ),
        (
            {"kind": "issue", "forge_url": "https://gitlab.com/a/b/issues/1"},
            {"forge_url": "not_a_forge_url"},
        ),
        ({"kind": "issue", "forge_url": ISSUE, "title": "mine"}, {"title": "read_only"}),
        ({"kind": "url", "url": "http://example.com"}, {"url": "not_https"}),
        ({"kind": "url", "url": "https://a:b@example.com"}, {"url": "user_info"}),
        ({"kind": "wiki", "url": "https://example.com"}, {"kind": "unknown"}),
    ],
)
def test_a_link_the_contract_refuses_is_invalid(
    owner: flow.Human, body: dict[str, Any], fields: dict[str, str]
) -> None:
    assert fields_of(link(owner, task(owner), **body)) == fields


def test_another_repository_of_the_owner_and_a_url_link_are_accepted(owner: flow.Human) -> None:
    card = task(owner)
    other = link(
        owner, card, kind="pr", forge_url="https://github.com/oliver-zehentleitner/other/pull/2"
    )
    assert other.status_code == 201, other.text
    plain = link(owner, card, kind="url", url="https://keepthewhy.com/linting/", label="docs")
    assert plain.status_code == 201, plain.text
    assert {k: plain.json()[k] for k in ("kind", "url", "label")} == {
        "kind": "url",
        "url": "https://keepthewhy.com/linting/",
        "label": "docs",
    }
    again = link(owner, card, kind="url", url="https://keepthewhy.com/linting/")
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_linked"
    assert again.json()["error"]["details"]["link"]["id"] == plain.json()["id"]


def test_a_project_without_a_repository_takes_no_forge_link(
    make_client: ClientFactory, migrated: Engine
) -> None:
    human = flow.human(make_client, migrated)
    flow.project(human)
    assert fields_of(link(human, task(human), kind="issue", forge_url=ISSUE)) == {
        "forge_url": "foreign_repository"
    }


def test_a_card_holds_at_most_twenty_links(owner: flow.Human) -> None:
    card = task(owner)
    for n in range(links.MAX_LINKS):
        assert link(owner, card, kind="url", url=f"https://example.com/{n}").status_code == 201
    assert fields_of(link(owner, card, kind="url", url="https://example.com/x")) == {
        "links": "too_many"
    }


def test_who_removes_a_link(owner: flow.Human, make_client: ClientFactory) -> None:
    adder = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    card = task(owner)
    added = link(adder, card, kind="url", url="https://example.com/a").json()
    path = f"/projects/maintainer/maity/tasks/{card['id']}/links/{added['id']}"
    refused = other.client.delete(f"/api/v1{path}", headers=other.auth)
    assert refused.status_code == 403
    removed = adder.client.delete(f"/api/v1{path}", headers=adder.auth)
    assert removed.status_code == 200 and removed.json() == added
    entry = history(owner, card)[0]
    assert (entry["field"], entry["before"], entry["after"]) == ("links", added, None)
    # The card's creator removes any link on it.
    second = link(adder, card, kind="url", url="https://example.com/b").json()
    assert (
        owner.delete(
            f"/projects/maintainer/maity/tasks/{card['id']}/links/{second['id']}"
        ).status_code
        == 200
    )
    assert owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"] == []


def test_a_closed_project_refuses_a_new_link_and_lets_one_go(owner: flow.Human) -> None:
    card = task(owner)
    added = link(owner, card, kind="url", url="https://example.com/a").json()
    owner.patch("/projects/maintainer/maity", {"state": "archived", "reason": "done"})
    closed = link(owner, card, kind="url", url="https://example.com/b")
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "project_closed"
    gone = owner.delete(f"/projects/maintainer/maity/tasks/{card['id']}/links/{added['id']}")
    assert gone.status_code == 200


def test_a_project_in_review_takes_links_without_a_reason(owner: flow.Human) -> None:
    card = task(owner)
    owner.patch("/projects/maintainer/maity", {"state": "review", "reason": "release"})
    assert link(owner, card, kind="url", url="https://example.com/a").status_code == 201


# --- history ----------------------------------------------------------------------------------


def test_a_new_card_has_one_created_entry_and_its_event_carries_no_body(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(
        owner, body="the why", label="feature", links=[{"kind": "issue", "forge_url": ISSUE}]
    )
    assert [lnk["number"] for lnk in card["links"]] == [41]
    entries = history(owner, card)
    assert len(entries) == 1
    created = entries[0]
    assert created["field"] == "created" and created["before"] is None
    assert created["after"]["body"] == "the why" and created["after"]["label"] == "feature"
    assert created["after"]["links"] == card["links"]
    assert created["actor"] == {
        "member_id": owner.id,
        "handle": "maintainer",
        "kind": "human",
        "session_id": None,
    }
    event = events(migrated, "task_created")[-1]
    assert "body" not in event.payload
    assert event.payload["history"] == [created["id"]]
    assert "body" in event.payload["fields"] and "links" in event.payload["fields"]


def test_a_patch_writes_one_entry_per_field_and_its_event_names_them(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    other = task(owner)
    card = task(owner, title="Old", body="line one\nline two")
    response = owner.patch(
        f"/projects/maintainer/maity/tasks/{card['id']}",
        {
            "title": "New",
            "body": "line one\nline 2",
            "label": "fix",
            "assigned_to": agent.id,
            "depends_on": [other["id"]],
        },
    )
    assert response.status_code == 200, response.text
    entries = {e["field"]: e for e in history(owner, card) if e["field"] != "created"}
    assert set(entries) == {"title", "body", "label", "assigned_to", "depends_on"}
    assert len({e["at"] for e in entries.values()}) == 1
    assert entries["title"]["diff"] == "@@ -1 +1 @@\n-Old\n+New"
    assert entries["body"]["before"] == "line one\nline two"
    assert entries["body"]["after"] == "line one\nline 2"
    assert "-line two" in entries["body"]["diff"] and entries["label"]["diff"] is None
    assert (entries["assigned_to"]["before"], entries["assigned_to"]["after"]) == (None, agent.id)
    assert (entries["depends_on"]["before"], entries["depends_on"]["after"]) == ([], [other["id"]])
    event = events(migrated, "task_updated")[-1]
    assert event.payload["fields"] == sorted(entries)
    assert sorted(event.payload["history"]) == sorted(e["id"] for e in entries.values())
    assert "body" not in event.payload and event.payload["title"] == "New"


def test_a_move_is_layout_not_history(owner: flow.Human, migrated: Engine) -> None:
    first, second = task(owner), task(owner)
    moved = owner.post(
        f"/projects/maintainer/maity/tasks/{second['id']}/move", {"before": first["id"]}
    )
    assert moved.status_code == 200, moved.text
    event = events(migrated, "task_updated")[-1]
    assert event.payload["fields"] == ["rank"] and event.payload["history"] == []
    assert [e["field"] for e in history(owner, second)] == ["created"]


def test_assigning_is_recorded(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    assert (
        owner.post(
            f"/projects/maintainer/maity/tasks/{card['id']}/assign", {"assignee": agent.id}
        ).status_code
        == 200
    )
    entry = history(owner, card)[0]
    assert (entry["field"], entry["before"], entry["after"]) == ("assigned_to", None, agent.id)


def test_the_history_pages_newest_first(owner: flow.Human) -> None:
    card = task(owner)
    for n in range(3):
        owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"title": f"T{n}"})
    first = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}/history?limit=2").json()
    assert [e["after"] for e in first["items"]] == ["T2", "T1"]
    rest = owner.get(
        f"/projects/maintainer/maity/tasks/{card['id']}/history?limit=2&cursor={first['next_cursor']}"
    ).json()
    assert [e["field"] for e in rest["items"]] == ["title", "created"]
    assert rest["next_cursor"] is None


def test_a_human_redacts_a_history_entry_and_the_events_values(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    card = task(owner)
    owner.patch(
        f"/projects/maintainer/maity/tasks/{card['id']}", {"title": "secret-ish", "label": "fix"}
    )
    entry = next(e for e in history(owner, card) if e["field"] == "title")
    path = f"/projects/maintainer/maity/tasks/{card['id']}/history/{entry['id']}/redact"
    refused = agent.post(path, {"reason": "leak"})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"
    done = owner.post(path, {"reason": "leak"})
    assert done.status_code == 200, done.text
    shown = done.json()
    assert shown["redacted"] is True and shown["before"]["reason"] == "leak"
    assert shown["after"] == shown["before"] == shown["diff"]
    assert (shown["id"], shown["field"], shown["actor"]["member_id"]) == (
        entry["id"],
        "title",
        owner.id,
    )
    event = events(migrated, "task_updated")[-1]
    assert event.payload["title"]["redacted"] is True  # the same value in the write's event
    assert event.payload["label"] == "fix" and event.payload["history"]
    notice = events(migrated, "event_redacted")
    assert len(notice) == 1
    assert notice[0].payload == {"history_id": entry["id"], "task_id": card["id"], "reason": "leak"}
    assert notice[0].audience == ["trust:owner", "trust:admin"]
    # Again: answered as it is, no second notice.
    assert owner.post(path, {"reason": "again"}).json()["before"]["reason"] == "leak"
    assert len(events(migrated, "event_redacted")) == 1


def test_a_history_tombstones_reason_reaches_only_owners_admins_and_the_redactor(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.15, §8.5: the reason in the history and in the write's event, per reader."""
    agent = flow.agent(make_client, owner, role="admin")  # reads every event, as an agent
    member = flow.human(make_client, migrated, "a-member")  # creates the card: in the audience
    guest = flow.human(make_client, migrated, "a-guest")  # project:read only
    admin = flow.human(make_client, migrated, "an-admin")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    for who, role in ((member, "member"), (guest, "guest"), (admin, "admin")):
        factory.membership(migrated, project_id, role, human_id=who.id)
    card = task(member, title="hunter2 in the title")
    owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"title": "clean"})
    for entry in history(owner, card):  # the created entry and the title change
        path = f"/projects/maintainer/maity/tasks/{card['id']}/history/{entry['id']}/redact"
        assert owner.post(path, {"reason": "a password"}).status_code == 200

    def in_history(who: Any) -> list[Any]:
        return [e[side] for e in history(who, card) for side in ("before", "after", "diff")]

    def in_events(who: Any) -> list[Any]:
        listed = who.get("/projects/maintainer/maity/events?after=0&limit=200")
        assert listed.status_code == 200, listed.text
        kinds = ("task_created", "task_updated")
        found = [e["payload"] for e in listed.json()["items"] if e["kind"] in kinds]
        return [v for p in found for v in p.values() if isinstance(v, dict) and v.get("redacted")]

    stored = len(in_events(owner))  # the created event's field values and the update's title
    assert stored > 1
    readers: list[tuple[Any, str | None, int]] = [
        (owner, "a password", stored),
        (admin, "a password", stored),
        (agent, None, stored),
        (member, None, stored),
        (guest, None, 0),
    ]
    for who, seen, carried in readers:
        marks = in_history(who) + in_events(who)
        assert len(marks) == 6 + carried, who  # two entries, each before, after and diff
        assert {m["reason"] for m in marks} == {seen}, who
        assert all(m["redacted"] is True and m["by"] == owner.id and m["at"] for m in marks)
    for plain in (agent, member, guest):
        assert "a password" not in json.dumps(history(plain, card))
        assert "a password" not in plain.get("/projects/maintainer/maity/events?after=0").text
    # The stored tombstones keep the reason; only the reading leaves it out.
    stored_reasons = {e.payload["title"]["reason"] for e in events(migrated, "task_updated")}
    assert stored_reasons == {"a password"}


def test_only_a_tombstone_with_who_and_when_is_shaped_per_reader() -> None:
    """§8.5: a task event's field value or task copy counts as a tombstone only with
    `redacted: true`, `by` and `at`; another dict value keeps its keys as they are."""
    from types import SimpleNamespace

    from maity_hub.event_views import without_reason

    mark = {"redacted": True, "reason": "a password", "by": "hum-x", "at": "2026-11-14T00:00:00Z"}
    lookalike = {"redacted": True, "reason": "kept"}  # a dict-valued field, not a tombstone
    for kind, payload in (
        ("task_updated", {"title": mark, "extra": lookalike}),
        ("note_added", {"note": {"body": "n"}, "task": {"title": mark, "extra": lookalike}}),
    ):
        row = SimpleNamespace(kind=kind, payload=payload, redacted=False, conversation_id=None)
        shown = without_reason(row, None)
        values = shown if kind == "task_updated" else shown["task"]
        assert values["title"] == {**mark, "reason": None}, kind
        assert values["extra"] == lookalike, kind


def test_a_replayed_link_removal_shows_its_tombstone_without_the_reason(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(agent)
    added = link(agent, card, kind="url", url="https://example.com/secret").json()
    path = f"/api/v1/projects/maintainer/maity/tasks/{card['id']}/links/{added['id']}"
    keyed = agent.auth | {"Idempotency-Key": "link-removal-reason-0001"}
    assert agent.client.delete(path, headers=keyed).status_code == 200
    removal = next(e for e in history(owner, card) if e["field"] == "links" and e["after"] is None)
    owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/history/{removal['id']}/redact",
        {"reason": "a password"},
    )
    for headers in (keyed, agent.auth):  # the replay, and a new removal answered from the entry
        again = agent.client.delete(path, headers=headers)
        assert again.status_code == 200, again.text
        assert again.json()["redacted"] is True and again.json()["reason"] is None
    assert owner.delete(path.removeprefix("/api/v1")).json()["reason"] == "a password"


def test_a_replayed_history_redaction_shows_the_reason_as_a_fresh_read_does(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§1.5, §8.5: a replay of `…/redact` shows the tombstone's reason as the caller's own
    `GET …/history` does now, not as it did when the key was stored."""
    bea = flow.human(make_client, migrated, "bea")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=bea.id)
    card = task(owner, title="hunter2 in the title")
    entry = history(owner, card)[0]
    path = f"/projects/maintainer/maity/tasks/{card['id']}/history/{entry['id']}/redact"
    assert owner.post(path, {"reason": "a password"}).status_code == 200
    keyed = {"X-CSRF-Token": bea.csrf, "Idempotency-Key": "history-redaction-reason-0001"}

    def bea_redacts() -> Any:  # she loses to the owner's redaction: the answer is his tombstone
        answer = bea.client.post(f"/api/v1{path}", json={"reason": "bea's"}, headers=keyed)
        assert answer.status_code == 200, answer.text
        return answer

    first = bea_redacts()
    assert first.json()["after"]["reason"] == "a password"  # an admin reads it (§8.5)
    again = bea_redacts()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["after"]["reason"] == "a password"
    demoted = owner.patch(f"/projects/maintainer/maity/members/{bea.id}", {"trust": "member"})
    assert demoted.status_code == 200, demoted.text
    fresh = next(e for e in history(bea, card) if e["id"] == entry["id"])
    assert fresh["after"]["reason"] is None
    replayed = bea_redacts()
    assert replayed.headers["Idempotent-Replayed"] == "true"
    assert {replayed.json()[side]["reason"] for side in ("before", "after", "diff")} == {None}
    assert "a password" not in replayed.text


# --- notes ------------------------------------------------------------------------------------


def note(who: Any, card: dict[str, Any], body: str = "a finding") -> Any:
    return who.post(f"/projects/maintainer/maity/tasks/{card['id']}/notes", {"body": body})


def test_a_note_never_changes_the_card_and_tells_holder_creator_and_mentioned(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    writer = flow.agent(make_client, owner)
    card = task(owner, body="as written")
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    response = note(writer, card, "the CLI needs `--no-code` too, @maintainer")
    assert response.status_code == 201, response.text
    shown = response.json()
    assert shown["state"] == "open" and shown["resolution"] is None
    assert shown["author"] == {
        "member_id": writer.id,
        "handle": shown["author"]["handle"],
        "kind": "agent",
    }
    assert [m["member_id"] for m in shown["mentions"]] == [owner.id]
    view = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert view["body"] == "as written" and view["notes"] == {"open": 1, "total": 1}
    added = events(migrated, "note_added")[-1]
    assert added.audience == [f"member:{holder.id}", f"member:{owner.id}"]
    assert added.payload["note"] == shown
    assert added.payload["task"] == {"id": card["id"], "title": "A card", "status": "in_progress"}
    assert [e["field"] for e in history(owner, card)] == ["created"]  # no history


def test_the_creator_resolves_a_note_and_the_holder_does_not(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    creator = flow.agent(make_client, owner)
    holder = flow.agent(make_client, owner)
    card = task(creator)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    posted = note(owner, card).json()
    path = f"/projects/maintainer/maity/tasks/{card['id']}/notes/{posted['id']}/resolve"
    assert holder.post(path, {"state": "dismissed"}).status_code == 403
    done = creator.post(path, {"state": "incorporated", "reason": "in the body now"})
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "incorporated"
    assert done.json()["resolution"]["by"] == creator.id
    again = creator.post(path, {"state": "dismissed"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_transition"
    resolved = events(migrated, "note_resolved")[-1]
    assert resolved.audience == [
        f"member:{owner.id}",
        f"member:{holder.id}",
        f"member:{creator.id}",
    ]
    listed = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}/notes").json()["items"]
    assert listed == []  # default open
    everything = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}/notes?state=all").json()
    assert [n["id"] for n in everything["items"]] == [posted["id"]]


def test_a_creator_lowered_to_guest_resolves_no_note(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 "Guest", §6.16: a note is resolved by the card's creator or `tasks:admin`, and a
    guest holds neither right: having created the card, before the demotion, is no short-cut
    past `tasks:write`. The same creator as a member still resolves it."""
    creator = flow.agent(make_client, owner)
    card = task(creator)
    first = note(owner, card, "first").json()
    second = note(owner, card, "second").json()

    def path(posted: dict[str, Any]) -> str:
        return f"/projects/maintainer/maity/tasks/{card['id']}/notes/{posted['id']}/resolve"

    lowered = owner.patch(f"/projects/maintainer/maity/members/{creator.id}", {"trust": "guest"})
    assert lowered.status_code == 200, lowered.text
    refused = creator.post(path(first), {"state": "dismissed"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "tasks:admin"
    assert events(migrated, "note_resolved") == []
    again = owner.patch(f"/projects/maintainer/maity/members/{creator.id}", {"trust": "member"})
    assert again.status_code == 200, again.text
    done = creator.post(path(second), {"state": "incorporated"})
    assert done.status_code == 200, done.text
    listed = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}/notes").json()["items"]
    assert [n["id"] for n in listed] == [first["id"]]  # the guest's attempt changed nothing


def test_an_admin_expert_without_tasks_write_still_resolves_a_note(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """The counter-check of the test above: `tasks:admin` alone resolves, as on a link."""
    expert = flow.agent(make_client, owner, trust="admin", role="expert", areas=["docs/"])
    card = task(owner)
    posted = note(owner, card).json()
    path = f"/projects/maintainer/maity/tasks/{card['id']}/notes/{posted['id']}/resolve"
    assert expert.post(path, {"state": "dismissed"}).status_code == 200


def test_a_redacted_note_keeps_its_place_and_its_event_is_redacted(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(owner)
    posted = note(owner, card, "token: hunter2 @maintainer").json()
    done = owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/notes/{posted['id']}/redact",
        {"reason": "secret", "base_version": posted["version"]},
    )
    assert done.status_code == 200, done.text
    assert done.json()["body"]["redacted"] is True and done.json()["mentions"] == []
    assert done.json()["state"] == "open"
    added = events(migrated, "note_added")[-1]
    assert added.payload["note"]["body"]["reason"] == "secret"
    notice = events(migrated, "event_redacted")[-1]
    assert notice.payload["note_id"] == posted["id"] and notice.payload["seq"] == added.seq


def test_agents_fill_at_most_150_notes_and_a_card_holds_50_open(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)

    def fill(count: int, kind: str, state: str) -> None:
        with migrated.begin() as conn:
            author = conn.execute(
                select(t.membership.c.id).where(
                    (t.membership.c.agent_id == agent.id)
                    if kind == "agent"
                    else (t.membership.c.human_id == owner.id)
                )
            ).scalar_one()
            for n in range(count):
                conn.execute(
                    insert(t.card_note).values(
                        id=f"nte-fill{kind[0]}{state[0]}{n:04d}",
                        card_id=card["id"],
                        author=author,
                        author_kind=kind,
                        body="x",
                        mentions=[],
                        state=state,
                        created_at=clock.now(),
                        redacted=False,
                    )
                )

    fill(notes.AGENTS_MAX, "agent", "dismissed")
    assert fields_of(note(agent, card)) == {"body": "note_cap"}
    assert note(owner, card).status_code == 201  # the humans' places
    fill(notes.OPEN_MAX - 1, "human", "open")
    assert fields_of(note(owner, card)) == {"body": "note_cap"}


def test_a_member_posts_at_most_20_notes_in_ten_minutes(owner: flow.Human) -> None:
    card = task(owner)
    for n in range(20):
        assert note(owner, card, f"n{n}").status_code == 201
    limited = note(owner, card, "one more")
    assert limited.status_code == 429 and "Retry-After" in limited.headers


def test_a_closed_project_refuses_notes_but_lets_them_be_resolved(owner: flow.Human) -> None:
    card = task(owner)
    posted = note(owner, card).json()
    owner.patch("/projects/maintainer/maity", {"state": "archived", "reason": "done"})
    assert note(owner, card).json()["error"]["code"] == "project_closed"
    resolved = owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/notes/{posted['id']}/resolve",
        {"state": "dismissed"},
    )
    assert resolved.status_code == 200


def test_a_note_is_at_most_4_kib_and_mentions_are_the_hubs(owner: flow.Human) -> None:
    card = task(owner)
    assert fields_of(note(owner, card, "x" * 4097)) == {"body": "too_long"}
    posted = owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/notes", {"body": "x", "mentions": []}
    )
    assert fields_of(posted) == {"mentions": "read_only"}


def test_a_lone_surrogate_in_a_note_is_refused_and_an_emoji_is_not(owner: flow.Human) -> None:
    """The model's own refusal, before the byte cap encodes the body: never a 500."""
    card = task(owner)
    path = f"/projects/maintainer/maity/tasks/{card['id']}/notes"
    refused = owner.raw("POST", path, b'{"body": "half \\ud800 a pair"}')
    assert fields_of(refused) == {"body": "string_unicode"}
    paired = owner.raw("POST", path, b'{"body": "a pair \\ud83d\\ude42 and \xf0\x9f\x99\x82"}')
    assert paired.status_code == 201, paired.text
    assert paired.json()["body"] == "a pair 🙂 and 🙂"


# --- observation (the probe's worker) ----------------------------------------------------------


class FakeForge(forge.Forge):
    def __init__(self, answers: dict[int, dict[str, Any] | None], public: bool = True) -> None:
        super().__init__("token")
        self.answers = answers
        self.public = public
        self.reads: list[tuple[str, list[int]]] = []

    def items(
        self, repository: str, numbers: list[int]
    ) -> tuple[dict[int, dict[str, Any] | None], bool]:
        self.reads.append((repository, numbers))
        return {n: self.answers.get(n) for n in numbers}, self.public


@pytest.mark.parametrize("granted", [None, "app", "owner_token"])
def test_a_link_event_names_the_source_that_read_it(
    owner: flow.Human, migrated: Engine, granted: str | None
) -> None:
    """§11.4: of a read through an owner's grant, only the bare count reaches a page without
    sign-in, and only while that read found the repository public."""
    card = task(owner)
    link(owner, card, kind="pr", forge_url=PULL)
    number = int(PULL.rsplit("/", 1)[1])
    answer = {"type": "PullRequest", "title": "A", "state": "closed", "merged": True}
    fg = FakeForge({number: answer})
    object.__setattr__(fg, "granted", granted)
    assert fg.via == (granted or "instance")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    probe.observe_links(migrated, fg, project_id)
    [seen] = events(migrated, "link_observed")
    assert seen.payload["public"] is True  # the read said so
    assert seen.payload["read_via"] == (granted or "instance")


def test_a_projects_many_links_stop_at_its_sources_share_and_go_on_next_round(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One project's links, one read each (a batch of one): each read takes a little over half
    of the source's share on a stepped clock. The round reads two and leaves the third due;
    the next round reads that one first."""
    monkeypatch.setattr(links, "BATCH", 1)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])
    card = task(owner)
    for number in (41, 42, 43):
        added = link(owner, card, kind="issue", forge_url=f"{REPOSITORY}/issues/{number}")
        assert added.status_code in (200, 201), added.text
    answer = {"type": "Issue", "title": "A", "state": "open", "merged": False}

    class Slow(FakeForge):
        def items(
            self, repository: str, numbers: list[int]
        ) -> tuple[dict[int, dict[str, Any] | None], bool]:
            now[0] += probe.SOURCE_SECONDS / 2 + 1  # answered, slowly
            return super().items(repository, numbers)

    fg = Slow({n: answer for n in (41, 42, 43)})
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    first = probe._Sources()
    first.note(project_id, fg)
    first.run(project_id, probe.observe_links, migrated, fg, project_id)
    read_first = [numbers[0] for _, numbers in fg.reads]
    assert len(read_first) == 2, "the share stops the third read"
    assert first.skipped(project_id), "the source sits out the rest of the round"
    second = probe._Sources()
    second.note(project_id, fg)
    second.run(project_id, probe.observe_links, migrated, fg, project_id)
    [left] = {41, 42, 43} - set(read_first)
    assert fg.reads[2][1] == [left], "the link not read goes first"


def test_links_of_a_project_without_a_source_now_ask_nothing(
    owner: flow.Human, migrated: Engine
) -> None:
    """A reader without a token (the choice had no answer): the links read nothing, raise
    nothing, and stay due for the next round."""
    card = task(owner)
    assert link(owner, card, kind="issue", forge_url=ISSUE).status_code in (200, 201)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    reader = forge.Forge(None, project_id=project_id, choice_unanswered=True)
    assert probe.observe_links(migrated, reader, project_id) == 0
    with migrated.connect() as conn:
        assert conn.execute(select(t.card_link.c.observed)).scalar_one() is None


def test_a_link_never_read_goes_before_commit_links_read_already(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The links are read oldest first whatever their kind: commit links read before, each
    read slow enough to use the source's share, do not keep an issue link never read from
    its turn."""
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])
    card = task(owner)
    for n in range(3):
        sha = f"{n + 1:040x}"
        added = link(owner, card, kind="commit", forge_url=f"{REPOSITORY}/commit/{sha}")
        assert added.status_code in (200, 201), added.text
    added = link(owner, card, kind="issue", forge_url=ISSUE)
    assert added.status_code in (200, 201), added.text
    with migrated.begin() as conn:  # the commit links were read before
        conn.execute(
            update(t.card_link)
            .where(t.card_link.c.kind == "commit")
            .values(observed={"found": False, links.READ_AT: "2026-01-01T00:00:00.000000"})
        )
        project_id = conn.execute(select(t.project.c.id)).scalar_one()

    def slow_commit(_engine: Engine, _fg: Any, _project: Any, sha: str, *_a: Any) -> Any:
        now[0] += probe.SOURCE_SECONDS + 1
        return probe.CommitObservation({"sha": sha, "found": False}, clock.now(), True)

    monkeypatch.setattr(probe, "observe_commit", slow_commit)
    answer = {"type": "Issue", "title": "A", "state": "open", "merged": False}
    fg = FakeForge({41: answer})
    sources = probe._Sources()
    sources.note(project_id, fg)
    sources.run(project_id, probe.observe_links, migrated, fg, project_id)
    assert [numbers for _, numbers in fg.reads] == [[41]], "the issue link had its turn"


def link_failures() -> dict[str, forge.ForgeUnavailableError]:
    """The failures a link run meets in the tests of which one goes to the round."""
    return {
        "5xx": forge.ForgeUnavailableError("the forge answered 502", status=502),
        "403": forge.ForgeUnavailableError("the forge answered 403", status=403),
        "401": forge.ForgeUnavailableError("the forge answered 401", status=401),
        "moved": forge.NotCoveredError("repository_moved"),
        "spent": forge.ForgeUnavailableError("spent", status=403, rate_limited=True),
    }


# (first run, the commit run's failure, the other run's failure, which is raised, the reads)
LINK_FAILURES = {
    # a 5xx goes to the round whether it came first or after a commit's refusal
    "5xx-on-the-commit-first": ("commit", "5xx", "403", "commit", ["commit"]),
    "5xx-after-a-commit-refusal": ("commit", "403", "5xx", "other", ["commit", "other"]),
    # a commit run's 401 or move ends the reads at once
    "401-on-the-commit": ("commit", "401", "403", "commit", ["commit"]),
    "moved-on-the-commit": ("commit", "moved", "403", "commit", ["commit"]),
    # a commit's spent budget (REST) leaves the items (GraphQL) read; it outranks their 403
    "spent-on-the-commit": ("commit", "spent", "403", "commit", ["commit", "other"]),
    # any failure of the other kinds ends them at once
    "403-on-the-other-first": ("other", "5xx", "403", "other", ["other"]),
    "401-on-the-other-first": ("other", "5xx", "401", "other", ["other"]),
    "moved-on-the-other-first": ("other", "5xx", "moved", "other", ["other"]),
}


@pytest.mark.parametrize("case", sorted(LINK_FAILURES))
def test_the_links_raise_the_worst_failure_and_stop_where_the_reads_must(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """GitHub, as GitLab: the round is given the worst failure of a project's link runs (a
    5xx before a refusal), so a later, milder refusal never hides a forge that did not
    answer; a 5xx, a 401 or a move on a commit run, and any failure of the other kinds, end
    the reads at once."""
    first, on_commit, on_other, raised_by, reads = LINK_FAILURES[case]
    failures = link_failures()
    card = task(owner)
    for kind, url in (("commit", f"{REPOSITORY}/commit/{1:040x}"), ("issue", ISSUE)):
        added = link(owner, card, kind=kind, forge_url=url)
        assert added.status_code in (200, 201), added.text
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    runs = links._runs
    commit_first = first == "commit"
    monkeypatch.setattr(  # the order the test wants, whatever `due` gave
        links, "_runs", lambda rows: sorted(runs(rows), key=lambda run: run[0] != commit_first)
    )
    order: list[str] = []

    def commits(*_args: Any) -> int:
        order.append("commit")
        raise failures[on_commit]

    def items(*_args: Any) -> int:
        order.append("other")
        raise failures[on_other]

    monkeypatch.setattr(links, "_observe_commits", commits)
    monkeypatch.setattr(links, "_observe_items", items)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        links.observe(migrated, FakeForge({}), project_id)
    expected = failures[on_commit if raised_by == "commit" else on_other]
    assert raised.value is expected
    assert order == reads


def test_the_probe_reads_own_repository_links_in_one_batch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    issue = link(owner, card, kind="issue", forge_url=ISSUE).json()
    mismatch = link(owner, card, kind="issue", forge_url=f"{REPOSITORY}/issues/7").json()
    pull = link(owner, card, kind="pr", forge_url=PULL).json()
    foreign = link(
        owner, card, kind="pr", forge_url="https://github.com/oliver-zehentleitner/other/pull/3"
    ).json()
    fg = FakeForge(
        {
            41: {"type": "Issue", "title": "Board: links", "state": "open", "merged": False},
            7: {"type": "PullRequest", "title": "A PR", "state": "closed", "merged": True},
        }
    )
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    probe.observe_links(migrated, fg, project_id)
    assert fg.reads == [("oliver-zehentleitner/maity", [7, 41])]  # never the other repository
    shown = {
        lnk["id"]: lnk["observed"]
        for lnk in owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"]
    }
    assert {k: v for k, v in shown[issue["id"]].items() if k != "observed_at"} == {
        "found": True,
        "title": "Board: links",
        "state": "open",
    }
    assert shown[mismatch["id"]]["reason"] == "kind_mismatch"
    assert shown[pull["id"]]["state"] == "merged"
    assert shown[foreign["id"]] is None  # not observed
    seen = events(migrated, "link_observed")
    assert {e.payload["link_id"] for e in seen} == {issue["id"], mismatch["id"], pull["id"]}
    assert {e.payload["public"] for e in seen} == {True}  # the read said so (§11.4)
    # The holder too when the state changed; a kind mismatch has none.
    assert {e.payload["link_id"]: e.audience for e in seen} == {
        issue["id"]: ["all", f"member:{holder.id}"],
        mismatch["id"]: ["all"],
        pull["id"]: ["all", f"member:{holder.id}"],
    }
    # Nothing changed: no new event; the card closes, one more read, then never.
    probe.observe_links(migrated, fg, project_id)
    assert len(events(migrated, "link_observed")) == 3
    # A second later the card closes: one more read after that, then never.
    later = datetime.now(UTC) + timedelta(seconds=2)
    clock.set_source(lambda: later)
    owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"status": "cancelled"})
    probe.observe_links(migrated, fg, project_id)
    probe.observe_links(migrated, fg, project_id)
    assert len(fg.reads) == 3


def test_a_link_job_is_per_project_and_waits_once(migrated: Engine) -> None:
    worker = probe.Worker(migrated, FakeForge({}))  # never started: only the queue is read
    worker.links_added("prj-a")
    worker.links_added("prj-a")
    worker.links_added("prj-b")
    jobs = [worker.jobs.get_nowait() for _ in range(worker.jobs.qsize())]
    assert jobs == [(probe.LINKS, "prj-a"), (probe.LINKS, "prj-b")]


# --- review of #267 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (
            {"kind": "issue", "forge_url": "https://github.com:bad/o/r/issues/1"},
            {"forge_url": "not_a_forge_url"},
        ),
        (
            {"kind": "issue", "forge_url": "https://[broken/o/r/issues/1"},
            {"forge_url": "not_a_forge_url"},
        ),
        ({"kind": "url", "url": "https://example.com:port/x"}, {"url": "not_a_url"}),
        ({"kind": "url", "url": "https://[broken"}, {"url": "not_a_url"}),
    ],
)
def test_a_malformed_url_is_invalid_not_a_crash(
    owner: flow.Human, body: dict[str, Any], fields: dict[str, str]
) -> None:
    assert fields_of(link(owner, task(owner), **body)) == fields


def test_the_diff_keeps_lines_that_start_like_its_headers() -> None:
    from maity_hub.board.history import diff

    shown = diff("-- old\n++ kept", "++ new\n++ kept")
    assert shown.splitlines() == ["@@ -1,2 +1,2 @@", "--- old", "+++ new", " ++ kept"]


def test_a_replayed_add_and_a_repeated_removal_answer_as_the_first(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    path = f"/api/v1/projects/maintainer/maity/tasks/{card['id']}/links"
    keyed = agent.auth | {"Idempotency-Key": "replay-of-a-link-0001"}
    body = {"kind": "url", "url": "https://example.com/a"}
    added = agent.client.post(path, json=body, headers=keyed)
    assert added.status_code == 201, added.text
    gone = agent.client.delete(f"{path}/{added.json()['id']}", headers=agent.auth)
    assert gone.status_code == 200
    replayed = agent.client.post(path, json=body, headers=keyed)
    assert replayed.status_code == 201, replayed.text
    assert replayed.headers.get("Idempotent-Replayed") == "true"
    assert replayed.json() == added.json()
    again = agent.client.delete(f"{path}/{added.json()['id']}", headers=agent.auth)
    assert (again.status_code, again.json()) == (200, added.json())
    nothing = agent.client.delete(f"{path}/lnk-000000000000", headers=agent.auth)
    assert nothing.status_code == 404


def test_a_repeated_removal_shows_the_tombstone_once_its_entry_is_redacted(
    owner: flow.Human,
) -> None:
    card = task(owner)
    added = link(owner, card, kind="url", url="https://example.com/secret").json()
    path = f"/projects/maintainer/maity/tasks/{card['id']}/links/{added['id']}"
    assert owner.delete(path).status_code == 200
    removal = next(e for e in history(owner, card) if e["field"] == "links" and e["after"] is None)
    owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/history/{removal['id']}/redact",
        {"reason": "leak"},
    )
    again = owner.delete(path)
    assert again.status_code == 200 and again.json()["redacted"] is True
    assert "url" not in again.json()


def test_a_link_the_card_was_created_with_is_removed_twice_like_any_other(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner, links=[{"kind": "url", "url": "https://example.com/initial"}])
    [initial] = card["links"]
    path = f"/api/v1/projects/maintainer/maity/tasks/{card['id']}/links/{initial['id']}"
    first = agent.client.delete(path, headers=agent.auth)
    assert first.status_code == 403  # not its link, card or admin
    removed = owner.delete(path.removeprefix("/api/v1"))
    assert (removed.status_code, removed.json()) == (200, initial)
    again = owner.delete(path.removeprefix("/api/v1"))
    assert (again.status_code, again.json()) == (200, initial)


def _link_path(card: dict[str, Any], link_id: str) -> str:
    return f"/api/v1/projects/maintainer/maity/tasks/{card['id']}/links/{link_id}"


def test_the_holding_instance_removes_a_link_and_a_sibling_instance_does_not(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    holding, sibling = _pair(make_client, owner)
    card = task(owner)
    claimed = holding.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    assert claimed.status_code == 200, claimed.text
    first = link(owner, card, kind="url", url="https://example.com/a").json()
    second = link(owner, card, kind="url", url="https://example.com/b").json()
    refused = sibling.client.delete(_link_path(card, first["id"]), headers=sibling.auth)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "tasks:admin"
    removed = holding.client.delete(_link_path(card, second["id"]), headers=holding.auth)
    assert (removed.status_code, removed.json()) == (200, second)


def test_a_member_with_tasks_write_removes_its_link_and_a_guest_does_not(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    member = flow.agent(make_client, owner)
    card = task(owner)
    added = link(member, card, kind="url", url="https://example.com/a").json()
    removed = member.client.delete(_link_path(card, added["id"]), headers=member.auth)
    assert (removed.status_code, removed.json()) == (200, added)
    # Lowered to guest, it removes neither the link it added nor one on a card it created.
    own_card = task(member)
    own = link(member, card, kind="url", url="https://example.com/b").json()
    on_own_card = link(owner, own_card, kind="url", url="https://example.com/c").json()
    lowered = owner.patch(f"/projects/maintainer/maity/members/{member.id}", {"trust": "guest"})
    assert lowered.status_code == 200, lowered.text
    for target, link_id in ((card, own["id"]), (own_card, on_own_card["id"])):
        refused = member.client.delete(_link_path(target, link_id), headers=member.auth)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["scope"] == "tasks:write"
    assert len(owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"]) == 1


def test_an_admin_expert_without_tasks_write_removes_a_link_it_did_not_add(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    expert = flow.agent(make_client, owner, trust="admin", role="expert", areas=["docs/"])
    card = task(owner)
    added = link(owner, card, kind="url", url="https://example.com/a").json()
    removed = expert.client.delete(_link_path(card, added["id"]), headers=expert.auth)
    assert (removed.status_code, removed.json()) == (200, added)
    assert owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"] == []


def test_the_cards_creator_a_writer_without_tasks_admin_removes_a_link_it_did_not_add(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    creator = flow.agent(make_client, owner, trust="member", role="coder")  # no tasks:admin
    card = task(creator)  # unclaimed: the creator is neither the adder nor the holder
    added = link(owner, card, kind="url", url="https://example.com/a").json()
    path = _link_path(card, added["id"])
    removed = creator.client.delete(path, headers=creator.auth)
    assert (removed.status_code, removed.json()) == (200, added)
    again = creator.client.delete(path, headers=creator.auth)
    assert (again.status_code, again.json()) == (200, added)
    assert owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"] == []


def test_a_removed_link_answers_whom_the_rule_lets_remove_it_and_no_one_else(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    adder = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    card = task(owner)
    added = link(adder, card, kind="url", url="https://example.com/a").json()
    path = _link_path(card, added["id"])
    assert owner.delete(path.removeprefix("/api/v1")).status_code == 200
    again = adder.client.delete(path, headers=adder.auth)
    assert (again.status_code, again.json()) == (200, added)
    unknown = other.client.delete(_link_path(card, "lnk-000000000000"), headers=other.auth)
    outside = other.client.delete(path, headers=other.auth)
    assert outside.status_code == unknown.status_code == 404
    assert outside.json() == unknown.json()


def test_a_member_lowered_to_guest_removes_no_link_and_replays_none(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§6.13: removing a link takes `tasks:write` before the adder, the holder or the creator
    is looked at, and the replay of a removal answers whom the same rule lets remove it. A
    member lowered to guest is refused on the link it added and on one it holds the card by;
    the link it removed as a member answers it `not_found` now, as it answers any outsider."""
    member = flow.agent(make_client, owner)
    card = task(member)
    claimed = member.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    assert claimed.status_code == 200, claimed.text
    gone = link(member, card, kind="url", url="https://example.com/a").json()
    kept = link(member, card, kind="url", url="https://example.com/b").json()
    assert (
        member.client.delete(_link_path(card, gone["id"]), headers=member.auth).status_code == 200
    )
    lowered = owner.patch(f"/projects/maintainer/maity/members/{member.id}", {"trust": "guest"})
    assert lowered.status_code == 200, lowered.text
    refused = member.client.delete(_link_path(card, kept["id"]), headers=member.auth)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "tasks:write"
    replay = member.client.delete(_link_path(card, gone["id"]), headers=member.auth)
    unknown = member.client.delete(_link_path(card, "lnk-000000000000"), headers=member.auth)
    assert replay.status_code == unknown.status_code == 404
    assert replay.json() == unknown.json()
    assert [
        x["id"] for x in owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"]
    ] == [kept["id"]]


def test_a_link_removed_in_a_hidden_window_answers_as_an_unknown_one(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    admin = flow.agent(make_client, owner, role="admin")  # tasks:admin, any link
    card = task(owner)
    added = link(admin, card, kind="url", url="https://example.com/a").json()
    path = _link_path(card, added["id"])
    isolate(owner, admin.id)
    assert owner.delete(path.removeprefix("/api/v1")).status_code == 200
    assert lift_hiding(owner, admin, hide=True).status_code == 200
    again = owner.delete(path.removeprefix("/api/v1"))
    assert (again.status_code, again.json()) == (200, added)
    unknown = admin.client.delete(_link_path(card, "lnk-000000000000"), headers=admin.auth)
    hidden = admin.client.delete(path, headers=admin.auth)
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json() == unknown.json()


# --- commit links (§6.13) -------------------------------------------------------------------

SHA = "d91e294c" + "0" * 32
HEAD = "a" * 40
COMMIT = f"{REPOSITORY}/commit/{SHA}"


class CommitForge(FakeForge):
    """A forge with commits and a default branch head; it counts the reads of each."""

    def __init__(self, head: str | Exception | None = SHA) -> None:
        super().__init__({})
        self.head = head
        self.commits: dict[str, tuple[str, list[dict[str, str]]] | Exception | None] = {
            SHA: ("success", [{"name": "ci-ok", "status": "success"}])
        }
        self.calls: list[str] = []

    def commit(self, repository: str, sha: str) -> dict[str, Any]:
        self.calls.append(f"commit:{sha}")
        known = self.commits.get(sha)
        if isinstance(known, Exception):
            raise known
        if known is None:
            return {"sha": sha, "found": False}
        checks, detail = known
        return {"sha": sha, "found": True, "checks": checks, "checks_detail": detail}

    def branch(self, repository: str, name: str) -> dict[str, Any]:
        self.calls.append(f"branch:{name}")
        if isinstance(self.head, Exception):
            raise self.head
        return {"name": name, "head_sha": self.head, "found": self.head is not None}


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        return str(conn.execute(select(t.project.c.id)).scalar_one())


def _later(seconds: int) -> None:
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    clock.set_source(lambda: moment)


def test_a_commit_link_names_its_full_sha_in_lower_case(owner: flow.Human) -> None:
    card = task(owner)
    response = link(owner, card, kind="commit", forge_url=f"{REPOSITORY}/commit/{SHA.upper()}")
    assert response.status_code == 201, response.text
    shown = response.json()
    assert {k: v for k, v in shown.items() if k not in ("id", "added_at", "added_by")} == {
        "kind": "commit",
        "forge_url": COMMIT,
        "forge": "github",
        "repository": "oliver-zehentleitner/maity",
        "sha": SHA,
        "observed": None,
    }
    again = link(owner, card, kind="commit", forge_url=COMMIT)
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_linked"


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"kind": "commit", "forge_url": f"{REPOSITORY}/commit/d91e294"}, "not_a_forge_url"),
        ({"kind": "commit", "forge_url": f"{REPOSITORY}/commit/{'g' * 40}"}, "not_a_forge_url"),
        ({"kind": "commit", "forge_url": f"{REPOSITORY}/commit/{SHA}0"}, "not_a_forge_url"),
        ({"kind": "commit", "forge_url": PULL}, "kind_mismatch"),
        ({"kind": "pr", "forge_url": COMMIT}, "kind_mismatch"),
    ],
)
def test_a_commit_link_takes_only_a_full_sha_of_its_kind(
    owner: flow.Human, body: dict[str, Any], fields: str
) -> None:
    assert fields_of(link(owner, task(owner), **body)) == {"forge_url": fields}


def test_a_commit_link_is_observed_and_wakes_the_holder_once_it_falls_behind(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    added = link(owner, card, kind="commit", forge_url=COMMIT).json()
    fg = CommitForge(head=SHA)
    probe.observe_links(migrated, fg, _project_id(migrated))
    [first] = events(migrated, "link_observed")
    assert first.payload["new"] == {
        "found": True,
        "sha": SHA,
        "checks": "success",
        "required_check": None,
        "branch_head_sha": SHA,
        "ahead": False,
    }
    assert first.audience == ["all"]  # not ahead: the holder sleeps on
    assert first.payload["public"] is False
    observed = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"][0]
    assert observed["id"] == added["id"]
    assert set(observed["observed"]) == {*links.COMMIT_SHOWN, "observed_at"}
    # The branch moves on: `ahead` turns true and wakes the holder, once.
    fg.head = HEAD
    _later(probe.MAX_AGE + 1)
    probe.observe_links(migrated, fg, _project_id(migrated))
    ahead = events(migrated, "link_observed")[-1]
    assert ahead.payload["new"]["ahead"] is True
    assert ahead.audience == ["all", f"member:{holder.id}"]
    fg.head = "b" * 40
    _later(2 * probe.MAX_AGE + 2)
    probe.observe_links(migrated, fg, _project_id(migrated))
    still = events(migrated, "link_observed")[-1]
    assert still.payload["new"]["branch_head_sha"] == "b" * 40
    assert still.audience == ["all"]  # still ahead: nobody woken again


def test_a_spent_budget_keeps_the_last_commit_observation(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(owner)
    link(owner, card, kind="commit", forge_url=COMMIT)
    fg = CommitForge(head=SHA)
    probe.observe_links(migrated, fg, _project_id(migrated))
    before = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"][0]
    fg.head = forge.ForgeUnavailableError("spent", status=403, rate_limited=True)
    _later(probe.MAX_AGE + 1)
    with pytest.raises(forge.ForgeUnavailableError):
        probe.observe_links(migrated, fg, _project_id(migrated))
    after = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"][0]
    assert after["observed"] == before["observed"]
    assert len(events(migrated, "link_observed")) == 1


def test_a_commit_the_forge_lacks_is_found_false_and_a_refused_branch_null(
    owner: flow.Human, migrated: Engine
) -> None:
    card = task(owner)
    missing = "c" * 40
    link(owner, card, kind="commit", forge_url=f"{REPOSITORY}/commit/{missing}")
    link(owner, card, kind="commit", forge_url=COMMIT)
    fg = CommitForge(head=forge.ForgeUnavailableError("refused", status=403))
    probe.observe_links(migrated, fg, _project_id(migrated))
    shown = {
        lnk["sha"]: lnk["observed"]
        for lnk in owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"]
    }
    assert set(shown[missing]) == {"found", "observed_at"} and shown[missing]["found"] is False
    assert (shown[SHA]["branch_head_sha"], shown[SHA]["ahead"]) == (None, None)


def test_commit_links_are_read_once_per_sha_and_never_on_a_closed_card(
    owner: flow.Human, migrated: Engine
) -> None:
    one, two = task(owner), task(owner)
    link(owner, one, kind="commit", forge_url=COMMIT)
    link(owner, two, kind="commit", forge_url=COMMIT)
    fg = CommitForge(head=SHA)
    probe.observe_links(migrated, fg, _project_id(migrated))
    assert fg.calls == [f"commit:{SHA}", "branch:main"]  # one read for both cards
    assert len(events(migrated, "link_observed")) == 2
    owner.patch(f"/projects/maintainer/maity/tasks/{one['id']}", {"status": "cancelled"})
    owner.patch(f"/projects/maintainer/maity/tasks/{two['id']}", {"status": "cancelled"})
    _later(probe.MAX_AGE + 1)
    fg.calls.clear()
    probe.observe_links(migrated, fg, _project_id(migrated))
    assert fg.calls == []  # a commit link is read only while its card is not closed


class DuringBranchRead(CommitForge):
    """A forge whose branch read runs `meanwhile` once, as if the API was called while the
    probe waited for the forge (the read holds no lock)."""

    def __init__(self, meanwhile: Any) -> None:
        super().__init__(head=HEAD)
        self.meanwhile = meanwhile

    def branch(self, repository: str, name: str) -> dict[str, Any]:
        if self.meanwhile is not None:
            act, self.meanwhile = self.meanwhile, None
            act()
        return super().branch(repository, name)


def test_link_observed_is_read_by_everyone_and_wakes_only_its_member_token(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """e5kk's P1 on #1306: `all` lets everyone read a link observation, it wakes nobody
    (§8.2); only the holder's `member:` token wakes, when `ahead` turned `true`."""
    from maity_hub import events as hub_events

    holder, bystander = flow.agent(make_client, owner), flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    link(owner, card, kind="commit", forge_url=COMMIT)
    probe.observe_links(migrated, CommitForge(head=HEAD), _project_id(migrated))
    [seen] = events(migrated, "link_observed")
    assert seen.audience == ["all", f"member:{holder.id}"]

    def membership_of(principal: str) -> Any:
        with migrated.connect() as conn:
            return conn.execute(
                select(t.membership).where(t.membership.c.agent_id == principal)
            ).one()

    assert hub_events.readable_by(seen, membership_of(bystander.id), bystander.id)
    assert not hub_events.wakes(seen, membership_of(bystander.id), bystander.id)
    assert hub_events.wakes(seen, membership_of(holder.id), holder.id)


def test_a_card_cancelled_during_the_commit_read_gets_no_observation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """e5kk, nyh5 and dzse on #1306: the card is read again under the project lock."""
    holder = flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    link(owner, card, kind="commit", forge_url=COMMIT)
    cancel = DuringBranchRead(
        lambda: owner.patch(
            f"/projects/maintainer/maity/tasks/{card['id']}", {"status": "cancelled"}
        )
    )
    probe.observe_links(migrated, cancel, _project_id(migrated))
    assert events(migrated, "link_observed") == []
    shown = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert shown["status"] == "cancelled" and shown["links"][0]["observed"] is None


def test_a_card_claimed_anew_during_the_commit_read_wakes_its_new_holder(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    first, second = flow.agent(make_client, owner), flow.agent(make_client, owner)
    card = task(owner)
    first.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    link(owner, card, kind="commit", forge_url=COMMIT)

    def hand_over() -> None:
        released = first.post(f"/projects/maintainer/maity/tasks/{card['id']}/release", {})
        assert released.status_code == 200, released.text
        claimed = second.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
        assert claimed.status_code == 200, claimed.text

    probe.observe_links(migrated, DuringBranchRead(hand_over), _project_id(migrated))
    [seen] = events(migrated, "link_observed")
    assert seen.payload["new"]["ahead"] is True
    assert seen.audience == ["all", f"member:{second.id}"]


def test_the_read_after_a_card_closed_wakes_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """vuur on #1306: the one read after the card closed is stored and shown, no wake."""
    holder = flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    link(owner, card, kind="pr", forge_url=PULL)
    closed = owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"status": "cancelled"})
    assert closed.status_code == 200, closed.text
    answer = {"type": "PullRequest", "title": "A PR", "state": "closed", "merged": True}
    probe.observe_links(migrated, FakeForge({7: answer}), _project_id(migrated))
    [seen] = events(migrated, "link_observed")
    assert seen.payload["new"]["state"] == "merged"
    assert seen.audience == ["all"]


def test_ahead_back_from_a_refused_branch_read_wakes_nobody_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """dzse's P3-2 on #1306: `true`, `null` (refused), `true` wakes the holder once."""
    holder = flow.agent(make_client, owner)
    card = task(owner)
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    link(owner, card, kind="commit", forge_url=COMMIT)
    fg = CommitForge(head=HEAD)
    probe.observe_links(migrated, fg, _project_id(migrated))
    fg.head = forge.ForgeUnavailableError("refused", status=403)
    _later(probe.MAX_AGE + 1)
    probe.observe_links(migrated, fg, _project_id(migrated))
    # dzse's Nit-1: in the null state the stored observation holds `_ahead_known`; the view
    # must not show it.
    shown = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"][0]
    assert shown["observed"]["ahead"] is None
    assert set(shown["observed"]) == {*links.COMMIT_SHOWN, "observed_at"}
    fg.head = HEAD
    _later(2 * probe.MAX_AGE + 2)
    probe.observe_links(migrated, fg, _project_id(migrated))
    seen = events(migrated, "link_observed")
    assert [e.payload["new"]["ahead"] for e in seen] == [True, None, True]
    assert [e.audience for e in seen] == [["all", f"member:{holder.id}"], ["all"], ["all"]]
    shown = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["links"][0]
    assert set(shown["observed"]) == {*links.COMMIT_SHOWN, "observed_at"}


def test_a_refused_commit_read_still_reads_the_rounds_other_links(
    owner: flow.Human, migrated: Engine
) -> None:
    """dzse's N2 on #1306: a spent budget on a commit leaves the issue and PR links read."""
    card = task(owner)
    link(owner, card, kind="commit", forge_url=COMMIT)
    link(owner, card, kind="pr", forge_url=PULL)

    class Spent(FakeForge):
        def commit(self, repository: str, sha: str) -> dict[str, Any]:
            raise forge.ForgeUnavailableError("spent", status=403, rate_limited=True)

    fg = Spent({7: {"type": "PullRequest", "title": "A PR", "state": "open", "merged": False}})
    with pytest.raises(forge.ForgeUnavailableError):
        probe.observe_links(migrated, fg, _project_id(migrated))
    assert len(fg.reads) == 1
    [seen] = events(migrated, "link_observed")
    assert seen.payload["new"]["state"] == "open"
