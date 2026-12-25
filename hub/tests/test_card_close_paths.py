"""Every way a card closes (§6.4, §6.15, §16.8): the close columns each path writes, the
`task_updated` its parent hears with the `children` counts (§6.4 Child cards), and where
the takeover reconcile of the close (§6.19) comes among the events. The merge's own close is
pinned in `test_merged_closes.py`."""

from __future__ import annotations

import itertools
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, func, select, update

from maity_hub import clock, releases, takeovers
from maity_hub import tables as t
from maity_hub.events import Actor, transaction
from maity_hub.routes.tasks import audience, cancel_by_moderation
from tests import factory, flow
from tests.conftest import ClientFactory

BASE = "/projects/maintainer/maity/tasks"
PARENT_KEYS = ["id", "fields", "children", "history", "project_state"]


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    person = flow.human(make_client, migrated)
    flow.project(person, "maity")
    return person


def stepping() -> None:
    """Each read of the clock a millisecond after the last: two reads never agree, so a
    column that shares its moment with another was written from one read."""
    start = clock.now()
    ticks = itertools.count(1)
    clock.set_source(lambda: start + timedelta(milliseconds=next(ticks)))


def reconciled(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The newest event `seq` at each call of `takeovers.reconcile`: where the reconcile of a
    close comes among the write's events."""
    real = takeovers.reconcile
    seen: list[int] = []

    def watching(conn: Connection, *args: Any, **kwargs: Any) -> Any:
        seen.append(conn.execute(select(func.max(t.event.c.seq))).scalar_one())
        return real(conn, *args, **kwargs)

    monkeypatch.setattr(takeovers, "reconcile", watching)
    return seen


def newest(engine: Engine) -> int:
    with engine.connect() as conn:
        found = conn.execute(select(t.event.c.seq).order_by(t.event.c.seq.desc())).first()
    return int(found[0]) if found else 0


def events_after(engine: Engine, seq: int) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.seq > seq).order_by(t.event.c.seq))
        )


def row(engine: Engine, card_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.card).where(t.card.c.id == card_id)).one()


def membership_of(engine: Engine, human_id: str) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == human_id)
        ).scalar_one()
    return found


def keeps_key_order(engine: Engine) -> bool:
    """PostgreSQL stores a payload as JSONB, which keeps no key order; the others keep it."""
    return engine.dialect.name != "postgresql"


def check_parent_event(
    engine: Engine, event: Any, parent_id: str, children: dict[str, int], actor: int | None
) -> None:
    """The parent's `task_updated` of a child's close: its own card's audience, the actor of
    the close, the counts and nothing else, in this key order."""
    parent = row(engine, parent_id)
    with engine.connect() as conn:
        expected_audience = audience(conn, parent)
        state = conn.execute(
            select(t.project.c.state).where(t.project.c.id == parent.project_id)
        ).scalar_one()
    assert (event.kind, event.subject_type, event.subject_id) == ("task_updated", "task", parent_id)
    assert event.audience == expected_audience
    assert event.actor_membership == actor
    assert event.payload == {
        "id": parent_id,
        "fields": ["children"],
        "children": children,
        "history": [],
        "project_state": state,
    }
    if keeps_key_order(engine):
        assert list(event.payload) == PARENT_KEYS


# --- PATCH (§6.4) ---------------------------------------------------------------------------


def test_a_patch_that_closes_a_child_tells_the_parent_before_the_reconcile(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = owner.post(BASE, {"title": "The parent"}).json()
    child = owner.post(BASE, {"title": "The child", "parent": parent["id"]}).json()
    before = newest(migrated)
    seen = reconciled(monkeypatch)
    stepping()
    response = owner.patch(f"{BASE}/{child['id']}", {"status": "cancelled"})
    assert response.status_code == 200, response.text
    told = [e for e in events_after(migrated, before) if e.kind == "task_updated"]
    assert [e.subject_id for e in told] == [child["id"], parent["id"]]
    check_parent_event(
        migrated, told[1], parent["id"], {"open": 0, "total": 1}, membership_of(migrated, owner.id)
    )
    assert seen == [told[1].seq]  # the reconcile after the parent's event
    closed = row(migrated, child["id"])
    # Its own read of the clock: the close moment is not the write's `updated_at`.
    assert closed.closed_at is not None and closed.closed_at < closed.updated_at
    assert (closed.status_before_block, closed.blocked_by_request) == (None, None)


def test_a_patch_that_moves_a_child_tells_both_parents_in_id_order(
    owner: flow.Human, migrated: Engine
) -> None:
    first = owner.post(BASE, {"title": "One"}).json()
    second = owner.post(BASE, {"title": "Two"}).json()
    old, new = sorted([first, second], key=lambda c: c["id"], reverse=True)
    child = owner.post(BASE, {"title": "The child", "parent": old["id"]}).json()
    before = newest(migrated)
    assert owner.patch(f"{BASE}/{child['id']}", {"parent": new["id"]}).status_code == 200
    told = [
        e
        for e in events_after(migrated, before)
        if e.kind == "task_updated" and e.subject_id != child["id"]
    ]
    assert [e.subject_id for e in told] == sorted([old["id"], new["id"]])
    me = membership_of(migrated, owner.id)
    counts = {old["id"]: {"open": 0, "total": 0}, new["id"]: {"open": 1, "total": 1}}
    for event in told:
        check_parent_event(migrated, event, event.subject_id, counts[event.subject_id], me)


def test_a_patch_that_cancels_a_release_ends_it_in_flight(
    owner: flow.Human, migrated: Engine
) -> None:
    created = owner.post(
        BASE, {"title": "1.0.0", "kind": "release", "release": {"version": "1.0.0"}}
    )
    assert created.status_code == 201, created.text
    card_id = created.json()["id"]
    assert row(migrated, card_id).release_in_flight is True
    assert owner.patch(f"{BASE}/{card_id}", {"status": "cancelled"}).status_code == 200
    closed = row(migrated, card_id)
    assert (closed.status, closed.release_in_flight) == ("cancelled", None)


# --- a report that closes (§6.6) ------------------------------------------------------------


def test_a_report_that_closes_a_child_shares_its_moment_and_tells_the_parent_first(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = {"policy": {"done_authority": "holder"}, "reason": "test"}
    assert owner.patch("/projects/maintainer/maity", policy).status_code == 200
    parent = owner.post(BASE, {"title": "The parent"}).json()
    child = owner.post(BASE, {"title": "The child", "parent": parent["id"]}).json()
    assert owner.post(f"{BASE}/{child['id']}/claim", {}).status_code == 200
    before = newest(migrated)
    seen = reconciled(monkeypatch)
    stepping()
    report = {"summary": "ready", "code": False, "pr_status": "none", "done": True}
    response = owner.post(f"{BASE}/{child['id']}/report", report)
    assert response.status_code == 200, response.text
    after = events_after(migrated, before)
    assert [(e.kind, e.subject_id) for e in after if e.kind.startswith("task_")] == [
        ("task_reported", child["id"]),
        ("task_updated", child["id"]),  # the status moved
        ("task_updated", parent["id"]),
    ]
    told = [e for e in after if e.kind == "task_updated"]
    check_parent_event(
        migrated, told[1], parent["id"], {"open": 0, "total": 1}, membership_of(migrated, owner.id)
    )
    assert seen == [told[1].seq]  # the reconcile after the parent's event
    closed = row(migrated, child["id"])
    assert closed.status == "done"
    assert closed.closed_at == closed.updated_at  # one moment for the whole write
    assert (closed.status_before_block, closed.blocked_by_request) == (None, None)


# --- moderation's remove (§16.8) ------------------------------------------------------------


def _moderated(engine: Engine, **child: Any) -> tuple[str, str, str]:
    """A project, a parent and a child card made by one human member; returns their ids."""
    project_id = factory.project(engine)
    member = factory.membership(engine, project_id, "member", human_id=factory.human(engine))
    parent = factory.card(engine, project_id, member, title="The parent")
    values = {"title": "The child", "parent": parent, **child}
    return project_id, parent, factory.card(engine, project_id, member, **values)


def test_a_removed_child_is_cancelled_its_parent_told_then_the_reconcile(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, parent_id, child_id = _moderated(
        migrated,
        status="blocked",
        status_before_block="in_progress",
        changed_by_credential="crd-written-before",
        changed_via="bearer",
    )
    before = newest(migrated)
    seen = reconciled(monkeypatch)
    actor = Actor(membership_id=None, report_id="rpt-removed")
    stepping()
    with transaction(migrated) as conn:
        cancel_by_moderation(conn, child_id, actor, None)  # type: ignore[arg-type]
    told = events_after(migrated, before)
    assert [(e.kind, e.subject_id) for e in told] == [
        ("task_updated", child_id),
        ("task_updated", parent_id),
    ]
    first, second = told
    closed = row(migrated, child_id)
    with migrated.connect() as conn:
        # A status change reaches the card's watchers too (§6.4).
        assert first.audience == [*audience(conn, closed), f"watchers:{child_id}"]
    assert (first.actor_membership, first.actor_report_id) == (None, "rpt-removed")
    history = first.payload["history"]
    assert isinstance(history, list) and history
    # Every close column in the payload, the unchanged ones too.
    assert first.payload == {
        "status": "cancelled",
        "closed_at": clock.rfc3339(closed.closed_at),
        "status_before_block": None,
        "blocked_by_request": None,
        "id": child_id,
        "fields": ["blocked_by_request", "closed_at", "status", "status_before_block"],
        "history": history,
        "project_state": "build",
    }
    if keeps_key_order(migrated):
        assert list(first.payload) == [
            "status",
            "closed_at",
            "status_before_block",
            "blocked_by_request",
            "id",
            "fields",
            "history",
            "project_state",
        ]
    check_parent_event(migrated, second, parent_id, {"open": 0, "total": 1}, None)
    assert second.actor_report_id == "rpt-removed"
    assert seen == [second.seq]  # the reconcile after the parent's event
    assert closed.status == "cancelled"
    assert closed.closed_at is not None and closed.closed_at < closed.updated_at
    assert (closed.status_before_block, closed.blocked_by_request) == (None, None)
    assert (closed.changed_by_credential, closed.changed_via) == (None, None)
    assert row(migrated, parent_id).updated_at > closed.updated_at  # the parent touched after


def test_a_removed_release_ends_it_in_flight(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The release's view, its frozen data and the recheck read the forge; the columns do not.
    # `task_views._task_views` imports `release_view` when it runs, so it gets this one.
    monkeypatch.setattr(releases, "release_view", lambda *_: None)
    monkeypatch.setattr(releases, "close", lambda *_: None)
    monkeypatch.setattr(releases, "recheck", lambda *_, **__: None)
    project_id = factory.project(migrated)
    member = factory.membership(migrated, project_id, "member", human_id=factory.human(migrated))
    data = {"version": "1.0.0", "pull_requests_typed": [], "checklist": [], "next_item": 1}
    card_id = factory.card(
        migrated,
        project_id,
        member,
        kind="release",
        title="1.0.0",
        release_version="1.0.0",
        release_in_flight=True,
        release_data={**data, "ready_announced": False},
    )
    with transaction(migrated) as conn:
        cancel_by_moderation(conn, card_id, Actor(None, report_id="rpt-r"), None)  # type: ignore[arg-type]
    closed = row(migrated, card_id)
    assert (closed.status, closed.release_in_flight) == ("cancelled", None)


def test_a_removed_closed_card_stays_as_it_is(migrated: Engine) -> None:
    _, _, child_id = _moderated(migrated, status="done")
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == child_id).values(closed_at=None))
    before = newest(migrated)
    with transaction(migrated) as conn:
        cancel_by_moderation(conn, child_id, Actor(None, report_id="rpt-x"), None)  # type: ignore[arg-type]
    assert events_after(migrated, before) == []
    assert (row(migrated, child_id).status, row(migrated, child_id).closed_at) == ("done", None)
