"""Notifications for humans: the bell, positions, read marks and watches (docs/api.md
§18.1–§18.3, §6.4)."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, wakeups
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.notifications import positions, records
from maity_hub.routes import notifications
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows
from tests.test_personal_requests import _file

N = "/me/notifications"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


def bell(who: flow.Human, **query: Any) -> dict[str, Any]:
    response = who.get(N, params=query)
    assert response.status_code == 200, response.text
    return dict(response.json())


def second_session(make_client: ClientFactory, owner: flow.Human) -> flow.Human:
    client = make_client(peer="198.51.100.30")
    factory.login_handle(client, "maintainer")
    return flow.Human(client, client.get("/api/v1/auth/session").json()["csrf_token"], owner.id)


def test_only_a_humans_session_reads_it(make_client: ClientFactory, owner: flow.Human) -> None:
    agent = flow.agent(make_client, owner)
    refused = agent.get(N)
    assert refused.json()["error"]["details"] == {"reason": "humans_only"}
    assert agent.post(f"{N}/read", {"ids": ["ntf-1"]}).status_code == 403


def test_an_empty_bell(owner: flow.Human) -> None:
    got = bell(owner)
    assert got["counts"]["total"] == 0 and got["by_project"] == {}
    # The owner's own sign-in is no item (§2.6.5); its record moves `sessions_rev` alone.
    assert got["items"] == [] and got["pinned"] == []
    assert isinstance(got["sessions_rev"], str)
    assert isinstance(got["next_after"], str) and "." not in got["next_after"][:3]
    assert got["next_cursor"] is None


def test_a_request_to_the_human_is_an_inbox_item(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    asked = agent.post(
        "/projects/maintainer/maity/requests",
        {"class": "decision", "title": "Which?", "to": "owner"},
    )
    assert asked.status_code == 201, asked.text
    got = bell(owner)
    assert got["counts"]["inbox"] == 1 and got["counts"]["total"] == 1
    assert got["by_project"]["maintainer/maity"]["inbox"] == 1
    item = next(i for i in got["items"] if i["kind"] == "inbox")
    assert item["title"].endswith("asks: Which?")
    assert item["target"] == {"type": "request", "id": asked.json()["id"]}
    assert item["url"] == "https://hub.example/maintainer/maity/inbox"
    assert item["actor"]["member_id"] == agent.id


def test_a_chat_message_counts_and_reads_through_the_chat(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    sent = agent.post(
        f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "done"}
    )
    assert sent.status_code in (200, 201), sent.text
    got = bell(owner)
    assert got["counts"]["chat"] == 1 and got["counts"]["total"] == 1
    item = next(i for i in got["items"] if i["kind"] == "chat")
    assert item["target"] == {"type": "conversation", "id": agent.id}
    marked = owner.post(f"{N}/read", {"ids": [item["id"]]})
    assert marked.status_code == 200 and marked.json()["counts"]["chat"] == 0
    chats = owner.get(f"/projects/maintainer/maity/conversations/{agent.id}/messages").json()
    assert chats["items"][-1]["seq"] == item["seq"]


def test_cards_and_watches_notify_nobody(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """§18.1 (2026-10-26): a card's changes, and a watch on it, show on the board, not
    as notifications; only four kinds remain, and items carry no `reason`."""
    agent = flow.agent(make_client, owner)
    mine = owner.post("/projects/maintainer/maity/tasks", {"title": "Mine"}).json()
    theirs = agent.post("/projects/maintainer/maity/tasks", {"title": "Theirs"}).json()
    watched = owner.client.put(
        f"/api/v1/projects/maintainer/maity/tasks/{theirs['id']}/watch",
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert watched.status_code == 200
    assert agent.post(f"/projects/maintainer/maity/tasks/{mine['id']}/claim", {}).status_code == 200
    agent.patch(f"/projects/maintainer/maity/tasks/{theirs['id']}", {"title": "Theirs, renamed"})
    got = bell(owner)
    assert got["items"] == [
        i for i in got["items"] if i["kind"] in ("inbox", "chat", "mention", "security")
    ]
    assert not [i for i in got["items"] if i["kind"] != "security"]
    assert set(got["counts"]) == {"inbox", "chat", "mention", "security", "total"}
    assert all("reason" not in i for i in got["items"])


def test_an_unknown_kind_is_invalid(owner: flow.Human) -> None:
    for asked, reason in (
        ("card", "unknown"),
        ("agent,chat", "unknown"),
        ("bogus", "unknown"),
    ):
        refused = owner.get(N, params={"kind": asked})
        assert refused.status_code == 400, asked
        assert refused.json()["error"]["details"]["fields"] == {"kind": reason}
    head = bell(owner, limit=0)["next_after"]
    marked = owner.post(f"{N}/read", {"up_to": head, "kind": "ticker"})
    assert marked.json()["error"]["details"]["fields"] == {"kind": "unknown"}


def test_a_request_opened_to_the_admins_reaches_an_admin(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """§18.1: `request_forwarded` that opens the request to `trust:admin` is an `inbox`
    item for a human holding `admin`, though the request was not addressed to them."""
    agent = flow.agent(make_client, owner)
    admin = flow.human(make_client, migrated, "an-admin")
    with migrated.connect() as conn:
        project_id = str(conn.execute(select(t.project.c.id)).scalar_one())
    factory.membership(migrated, project_id, "admin", human_id=admin.id)
    asked = agent.post(
        "/projects/maintainer/maity/requests",
        {"class": "decision", "title": "Which?", "to": "owner"},
    ).json()
    assert not [i for i in bell(admin)["items"] if i["kind"] == "inbox"]
    opened = owner.post(
        f"/projects/maintainer/maity/requests/{asked['id']}/forward",
        {"to": "trust:admin", "reason": "yours"},
    )
    assert opened.status_code == 200, opened.text
    [found] = [i for i in bell(admin)["items"] if i["kind"] == "inbox"]  # one per request
    assert found["target"] == {"type": "request", "id": asked["id"]}
    events = admin.get("/projects/maintainer/maity/events").json()["items"]
    forwarded = max(e["seq"] for e in events if e["kind"] == "request_forwarded")
    assert found["seq"] == forwarded  # the forward itself is the item
    assert found["title"].endswith("asks: Which?")
    assert not [i for i in bell(owner)["items"] if i["kind"] == "inbox"]  # no longer holds it
    with migrated.begin() as conn:  # the admin loses the role: the item goes with it
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == admin.id).values(trust="member")
        )
    assert not [i for i in bell(admin)["items"] if i["kind"] == "inbox"]


def test_a_claim_leaves_the_item_with_the_claiming_admin_only(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    admins = [flow.human(make_client, migrated, h) for h in ("admin-one", "admin-two")]
    with migrated.connect() as conn:
        project_id = str(conn.execute(select(t.project.c.id)).scalar_one())
    for admin in admins:
        factory.membership(migrated, project_id, "admin", human_id=admin.id)
    asked = agent.post(
        "/projects/maintainer/maity/requests",
        {"class": "decision", "title": "Which?", "to": "owner"},
    ).json()
    owner.post(
        f"/projects/maintainer/maity/requests/{asked['id']}/forward",
        {"to": "trust:admin", "reason": "yours"},
    )
    claimed = admins[0].post(f"/projects/maintainer/maity/requests/{asked['id']}/claim", {})
    assert claimed.status_code == 200, claimed.text
    holding, other = ([i for i in bell(a)["items"] if i["kind"] == "inbox"] for a in admins)
    assert len(holding) == 1 and other == []


def test_own_actions_never_notify(owner: flow.Human) -> None:
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "Mine"}).json()
    owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"title": "Renamed"})
    assert bell(owner)["items"] == []


def test_positions_follow_new_items_and_never_skip(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    start = bell(owner, limit=0)
    assert start["items"] == []
    for n in range(3):
        agent.post(
            f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": f"m{n}"}
        )
    first = bell(owner, after=start["next_after"], limit=2)
    assert [i["kind"] for i in first["items"]] == ["chat", "chat"]
    assert first["items"][0]["seq"] < first["items"][1]["seq"]
    rest = bell(owner, after=first["next_after"], limit=2)
    assert len(rest["items"]) == 1 and rest["items"][0]["seq"] > first["items"][1]["seq"]
    assert bell(owner, after=rest["next_after"])["items"] == []


def test_a_position_that_does_not_open_is_invalid(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, "someone")
    theirs = bell(other, limit=0)["next_after"]
    mine = bell(owner, limit=0)["next_after"]
    tampered = mine[:-2] + ("AA" if mine[-2:] != "AA" else "BB")
    for bad in (theirs, tampered, "4237.118", "x"):
        response = owner.get(N, params={"after": bad})
        assert response.json()["error"]["details"]["fields"] == {"after": "position"}, bad
        marked = owner.post(f"{N}/read", {"up_to": bad})
        assert marked.json()["error"]["details"]["fields"] == {"up_to": "position"}


def test_a_changed_instance_key_invalidates_positions(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    old = bell(owner, limit=0)["next_after"]
    keyed = make_client(secret_key=b"k" * 32)
    factory.login_handle(keyed, "maintainer")
    csrf = keyed.get("/api/v1/auth/session").json()["csrf_token"]
    response = keyed.get(f"/api/v1{N}", params={"after": old}, headers={"X-CSRF-Token": csrf})
    assert response.json()["error"]["details"]["fields"] == {"after": "position"}


def test_a_big_vector_becomes_a_handle(
    make_client: ClientFactory, owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(positions, "MAX_LENGTH", 40)
    handle = bell(owner, limit=0)["next_after"]
    monkeypatch.setattr(positions, "MAX_LENGTH", 4096)
    assert bell(owner, after=handle)["items"] == []


def _stored(engine: Engine, human_id: str) -> list[Any]:
    p = t.notification_position.c
    with engine.connect() as conn:
        return list(conn.execute(select(p.id, p.last_used_at).where(p.human_id == human_id)))


def _age(engine: Engine, handle: str, days: int = 10) -> Any:
    """Move the handle's last use back, and say to when, as stored."""
    p = t.notification_position.c
    with engine.begin() as conn:
        conn.execute(
            update(t.notification_position)
            .where(p.id == handle)
            .values(last_used_at=clock.now() - timedelta(days=days))
        )
        return conn.execute(select(p.last_used_at).where(p.id == handle)).scalar_one()


def test_a_stored_position_is_written_and_each_use_moves_its_last_use(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bell reads in a transaction that only reads; the vector it stores and the last use
    of a handle it opens are written after it (`positions.Later`). The row is there once the
    answer is, and every use, `after` and `up_to` alike, moves its last use, from which
    retention keeps it 30 days."""
    monkeypatch.setattr(positions, "MAX_LENGTH", 40)
    token = bell(owner, limit=0)["next_after"]
    monkeypatch.setattr(positions, "MAX_LENGTH", 4096)
    [row] = _stored(migrated, owner.id)
    aged = _age(migrated, row.id)
    assert bell(owner, after=token, limit=0)["items"] == []
    [used] = _stored(migrated, owner.id)  # an inline position this time: no second row
    assert used.last_used_at > aged
    aged = _age(migrated, row.id)
    marked = owner.post(f"{N}/read", {"up_to": token})
    assert marked.status_code == 200, marked.text
    [used] = _stored(migrated, owner.id)
    assert used.last_used_at > aged


@pytest.mark.parametrize("route", ["after", "up_to"])
@pytest.mark.parametrize("unused_days", [31, 10])
def test_a_handle_the_sweep_deletes_before_its_touch_does_not_open(
    make_client: ClientFactory,
    owner: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    unused_days: int,
) -> None:
    """The snapshot reads a stored position; the hourly sweep commits its delete before the
    last use is written after the snapshot. A handle unused past 30 days is then gone: the
    call answers the position that no longer opens, as one the snapshot had not found, and an
    `up_to` mark marks nothing. A handle used within 30 days stays and is touched as before."""
    from maity_hub.notifications import retention

    agent = flow.agent(make_client, owner)
    said = agent.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": "@maintainer look"},
    )
    assert said.status_code in (200, 201), said.text
    monkeypatch.setattr(positions, "MAX_LENGTH", 40)
    token = bell(owner, limit=0)["next_after"]  # covers the mention
    monkeypatch.setattr(positions, "MAX_LENGTH", 4096)
    [row] = _stored(migrated, owner.id)
    aged = _age(migrated, row.id, days=unused_days)
    swept: list[int] = []
    # Inside the snapshot, once it has opened the handle: the sweep commits in between.
    step = "_answer" if route == "after" else "_chosen"
    real = getattr(notifications, step)

    def then_sweep(*args: Any, **kwargs: Any) -> Any:
        found = real(*args, **kwargs)
        swept.append(retention.prune(migrated)["notification_position"])
        return found

    def use() -> Any:
        if route == "after":
            return owner.get(N, params={"after": token, "limit": 0})
        return owner.post(f"{N}/read", {"up_to": token})

    monkeypatch.setattr(notifications, step, then_sweep)
    answer = use()
    monkeypatch.setattr(notifications, step, real)
    mentions = bell(owner)["counts"]["mention"]
    if unused_days > 30:
        assert swept == [1]
        assert answer.status_code == 400, answer.text
        assert answer.json()["error"]["details"]["fields"] == {route: "position"}, answer.text
        assert _stored(migrated, owner.id) == []
        assert mentions == 1  # nothing marked
        again = use()  # the snapshot itself finds no handle now: the answer of before
        assert (answer.status_code, answer.json()) == (again.status_code, again.json())
        return
    assert swept == [0]
    assert answer.status_code == 200, answer.text
    [used] = _stored(migrated, owner.id)
    assert used.last_used_at > aged
    assert mentions == (1 if route == "after" else 0)


def test_mark_all_read_skips_security_items(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    with migrated.begin() as conn:
        records.write(conn, owner.id, "second_factor_changed", {"change": "enabled"})
    said = agent.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": "@maintainer look"},
    )
    assert said.status_code in (200, 201), said.text
    got = bell(owner)
    assert got["counts"]["mention"] == 1 and got["counts"]["security"] == 1
    after = owner.post(f"{N}/read", {"up_to": got["next_after"]}).json()
    assert after["counts"]["mention"] == 0
    assert after["counts"]["security"] == got["counts"]["security"]


def test_a_sign_in_moves_sessions_rev_and_lists_nothing(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    """`sessions_rev` names the newest session record (§18.2), the one the session list gives
    as `created.record`; a new sign-in and an end both move it, and neither is an item."""
    before = bell(owner)
    newer = second_session(make_client, owner)
    newer_id = newer.get("/auth/session").json()["session_id"]
    signed_in = bell(owner)
    listed = {s["id"]: s for s in owner.get("/auth/sessions").json()["items"]}
    assert signed_in["sessions_rev"] == listed[newer_id]["created"]["record"]
    assert signed_in["sessions_rev"] != before["sessions_rev"]
    assert signed_in["items"] == [] and signed_in["counts"]["security"] == 0
    assert owner.delete(f"/auth/sessions/{newer_id}").status_code == 200
    ended = bell(owner)
    assert ended["sessions_rev"] not in (signed_in["sessions_rev"], None)
    assert ended["items"] == []


def test_a_personal_request_is_one_inbox_item_from_its_record(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    request_id = _file(migrated, agent.id)
    got = bell(owner)
    inbox = [i for i in got["items"] if i["kind"] == "inbox"]
    assert len(inbox) == 1 and inbox[0]["record"].startswith("acr-")
    assert inbox[0]["url"] == f"https://hub.example/requests/{request_id}"
    assert got["counts"]["inbox"] == 1


def test_the_long_poll_returns_on_a_new_item(make_client: ClientFactory, owner: flow.Human) -> None:
    agent = flow.agent(make_client, owner)
    start = bell(owner, limit=0)["next_after"]
    answers: list[dict[str, Any]] = []
    waiter = threading.Thread(target=lambda: answers.append(bell(owner, after=start, wait=10)))
    begun = time.monotonic()
    waiter.start()
    time.sleep(0.6)
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "now"})
    waiter.join(timeout=15)
    assert answers and [i["kind"] for i in answers[0]["items"]] == ["chat"]
    assert time.monotonic() - begun < 8


def test_the_long_poll_returns_on_a_session_record(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    """A new sign-in lists no item, yet a held long-poll answers at once, with `next_after`
    past the record and `sessions_rev` moved (§18.2); the next one waits again."""
    start = bell(owner, limit=0)
    answers: list[dict[str, Any]] = []
    waiter = threading.Thread(
        target=lambda: answers.append(bell(owner, after=start["next_after"], wait=10))
    )
    begun = time.monotonic()
    waiter.start()
    time.sleep(0.6)
    second_session(make_client, owner)
    waiter.join(timeout=15)
    assert answers and answers[0]["items"] == []
    assert answers[0]["sessions_rev"] != start["sessions_rev"]
    assert answers[0]["next_after"] != start["next_after"]
    assert time.monotonic() - begun < 8
    again = time.monotonic()
    assert bell(owner, after=answers[0]["next_after"], wait=1)["items"] == []
    assert time.monotonic() - again >= 0.9  # nothing new: it waited


def test_a_session_record_before_the_long_poll_answers_it_at_once(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    """A sign-in recorded past `after` before the request comes lists no item, yet the long-poll
    answers at once with the moved `sessions_rev`, as for an item already past `after`
    (§18.2); from the answer's `next_after` it waits again."""
    start = bell(owner, limit=0)
    second_session(make_client, owner)  # between one answer and the next request
    begun = time.monotonic()
    got = bell(owner, after=start["next_after"], wait=5)
    assert time.monotonic() - begun < 2.5, "it waited for the record it already had"
    assert got["items"] == [] and got["sessions_rev"] != start["sessions_rev"]
    again = time.monotonic()
    assert bell(owner, after=got["next_after"], wait=1)["items"] == []
    assert time.monotonic() - again >= 0.9  # seen: it waits


def test_the_long_poll_answers_when_the_hub_stops(owner: flow.Human) -> None:
    from maity_hub import longpoll

    start = bell(owner, limit=0)["next_after"]
    answers: list[dict[str, Any]] = []
    waiter = threading.Thread(target=lambda: answers.append(bell(owner, after=start, wait=30)))
    begun = time.monotonic()
    waiter.start()
    time.sleep(0.6)
    longpoll.begin_shutdown()
    waiter.join(timeout=10)
    assert answers and answers[0]["items"] == []
    assert time.monotonic() - begun < 5  # not the 30 seconds it asked for


def test_the_cursor_keeps_items_that_share_a_timestamp(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    frozen = clock.now().replace(microsecond=123456)
    clock.set_source(lambda: frozen)
    for n in range(3):
        agent.post(
            f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": f"m{n}"}
        )
    seen: list[int] = []
    page = bell(owner, kind="chat", limit=1)
    seen += [i["seq"] for i in page["items"]]
    while page["next_cursor"]:
        page = bell(owner, kind="chat", limit=1, cursor=page["next_cursor"])
        seen += [i["seq"] for i in page["items"]]
    assert len(seen) == 3 and len(set(seen)) == 3


def test_a_session_ended_during_a_wait_gets_nothing(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    other = second_session(make_client, owner)
    mine = owner.get("/auth/session").json()["session_id"]
    start = bell(owner, limit=0)["next_after"]
    answers: list[Any] = []
    waiter = threading.Thread(
        target=lambda: answers.append(owner.get(N, params={"after": start, "wait": 10}))
    )
    waiter.start()
    time.sleep(0.6)
    # Another password session ends the waiting one.
    assert other.delete(f"/auth/sessions/{mine}").json()["ended_by"] == "revoked"
    agent.post(f"/projects/maintainer/maity/conversations/{agent.id}/messages", {"body": "private"})
    waiter.join(timeout=15)
    assert answers and answers[0].status_code == 401
    assert "private" not in answers[0].text


def test_a_session_ended_right_after_the_first_snapshot_gets_nothing(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end lands after the wait's first snapshot found the session live and before the
    wait decides whether to hold: the end's own session record, past `after`, must not turn
    that snapshot into a 200 (tsk-dry8zarwzrv8, the flake of the test above)."""
    mine = owner.get("/auth/session").json()["session_id"]
    start = bell(owner, limit=0)["next_after"]
    first_snapshot = notifications._limited
    ended: list[bool] = []

    async def end_after_the_first_snapshot(request: Any, work: Any) -> Any:
        found = await first_snapshot(request, work)
        if not ended:
            ended.append(True)
            with migrated.begin() as conn:
                sessions.end_where(conn, t.human_session.c.public_id == mine, "revoked")
        return found

    monkeypatch.setattr(notifications, "_limited", end_after_the_first_snapshot)
    response = owner.get(N, params={"after": start, "wait": 5})
    assert ended
    assert response.status_code == 401, response.text


def _slow_registration(monkeypatch: pytest.MonkeyPatch, during: Callable[[Any], None]) -> None:
    """`wakeups.opened` that outlasts a `wait` of 1 s, as an announcement on PostgreSQL may
    when it waits for a pooled connection; `during` runs inside it, given `on_superseded`."""

    async def opened(_engine: Any, _kind: str, _key: str, on_superseded: Any, *_: Any) -> Any:
        during(on_superseded)
        await asyncio.sleep(1.5)
        return lambda: None

    monkeypatch.setattr(wakeups, "opened", opened)


def test_a_session_ended_during_a_slow_registration_gets_nothing(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait's time runs from its registration, and a look follows it: a registration that
    outlasted the wait answered the opening read with a 200 for a session ended meanwhile
    (reviews A3223, A3224)."""
    mine = owner.get("/auth/session").json()["session_id"]
    start = bell(owner, limit=0)["next_after"]

    def end(_superseded: Any) -> None:
        with migrated.begin() as conn:
            sessions.end_where(conn, t.human_session.c.public_id == mine, "revoked")

    _slow_registration(monkeypatch, end)
    response = owner.get(N, params={"after": start, "wait": 1})
    assert response.status_code == 401, response.text


def test_a_wait_superseded_during_a_slow_registration_says_so(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newer wait of the session on another replica announced while this one registered:
    the answer says `superseded`, past the wait's time as well (reviews A3223, A3224)."""
    start = bell(owner, limit=0)["next_after"]
    _slow_registration(monkeypatch, lambda superseded: superseded())
    answer = bell(owner, after=start, wait=1)
    assert answer["superseded"] is True and answer["items"] == []


def test_two_first_uses_agree_on_one_position_key(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def first_use() -> None:
        try:
            barrier.wait()
            positions.prepare(migrated, None)
        except BaseException as error:  # noqa: BLE001  reported below
            errors.append(error)

    threads = [threading.Thread(target=first_use) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    issued = bell(owner, limit=0)["next_after"]
    assert bell(owner, after=issued)["items"] == []


def test_a_card_view_shows_only_the_readers_own_watch(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    card = agent.post("/projects/maintainer/maity/tasks", {"title": "Watched"}).json()
    owner.client.put(
        f"/api/v1/projects/maintainer/maity/tasks/{card['id']}/watch",
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["watching"] is True
    listed = owner.get("/projects/maintainer/maity/tasks").json()["items"]
    assert next(c for c in listed if c["id"] == card["id"])["watching"] is True
    assert agent.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["watching"] is False
    assert "watchers" not in owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()


def test_a_malformed_cursor_is_invalid(owner: flow.Human) -> None:
    import base64
    import json

    raw = json.dumps(["2026-10-23T10:00:00+00:00", "x", 1]).encode()
    cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    response = owner.get(N, params={"cursor": cursor})
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"cursor": "invalid"}


def test_a_replayed_card_write_carries_watching(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(make_client, owner)
    key = {"Idempotency-Key": "replay-key-0000000001"}
    body = {"title": "Once"}
    first = agent.client.post(
        "/api/v1/projects/maintainer/maity/tasks", json=body, headers=agent.auth | key
    )
    again = agent.client.post(
        "/api/v1/projects/maintainer/maity/tasks", json=body, headers=agent.auth | key
    )
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert first.json()["watching"] is False and again.json()["watching"] is False


# --- group chats (§9.2) ----------------------------------------------------------------


def group_member(make_client: ClientFactory, engine: Engine, handle: str) -> flow.Human:
    from tests.test_group_chats import other_human

    return other_human(make_client, engine, handle)


def test_a_group_chat_notifies_its_participants(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from tests.test_group_chats import create, say

    someone = group_member(make_client, migrated, "someone")
    chat = create(owner, someone.id, title="Release go/no-go").json()
    assert say(someone, chat["id"], "ship it?").status_code in (200, 201)
    got = bell(owner)
    assert got["counts"]["chat"] == 1 and got["by_project"]["maintainer/maity"]["chat"] == 1
    item = next(i for i in got["items"] if i["kind"] == "chat")
    assert item["title"] == "Human someone in Release go/no-go"
    assert item["target"] == {"type": "conversation", "id": chat["id"]}
    assert item["url"] == f"https://hub.example/maintainer/maity/chat/{chat['id']}"
    marked = owner.post(f"{N}/read", {"ids": [item["id"]]}).json()
    assert marked["counts"]["chat"] == 0
    say(owner, chat["id"], "yes")  # the writer's own message notifies nobody but the others
    assert bell(owner)["counts"]["chat"] == 0
    assert bell(someone)["counts"]["chat"] == 1


def test_an_observer_reads_along_without_notifications(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from tests.test_group_chats import create, say

    agent = flow.agent(make_client, owner)  # the owner owns it
    someone = group_member(make_client, migrated, "someone")
    chat = create(someone, agent.id, title="Agents only").json()
    assert chat.get("id"), chat
    say(agent, chat["id"], "working on it")
    got = bell(owner)
    assert got["counts"]["chat"] == 0
    assert not any(i["target"] == {"type": "conversation", "id": chat["id"]} for i in got["items"])


def test_a_mention_in_a_group_chat_is_a_mention(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from tests.test_group_chats import create, say

    someone = group_member(make_client, migrated, "someone")
    chat = create(owner, someone.id, title="Room").json()
    say(someone, chat["id"], "@maintainer please look")
    item = next(i for i in bell(owner)["items"] if i["kind"] in ("chat", "mention"))
    assert item["kind"] == "mention"
    assert item["title"] == "Human someone mentioned you in Room"


def test_after_leaving_a_group_chat_nothing_more(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from sqlalchemy import update

    from maity_hub import tables as t
    from tests.test_group_chats import create, membership_row, say

    someone = group_member(make_client, migrated, "someone")
    third = group_member(make_client, migrated, "third")
    chat = create(someone, owner.id, third.id, title="Room").json()
    say(someone, chat["id"], "before you left")
    assert bell(owner)["counts"]["chat"] == 1
    mine = membership_row(migrated, owner.id).id
    with migrated.begin() as conn:  # the owner left the chat
        conn.execute(
            update(t.conversation_participant)
            .where(
                t.conversation_participant.c.conversation_id == chat["id"],
                t.conversation_participant.c.membership_id == mine,
            )
            .values(here=None, left_at=clock.now(), reason="left")
        )
    say(someone, chat["id"], "after you left")
    got = bell(owner)
    # A chat the human left drops out, what came before included (§18.1).
    assert got["counts"]["chat"] == 0
    assert not any(i["kind"] == "chat" for i in got["items"])


def test_a_group_message_redacted_before_it_is_read_counts_as_the_chat_counts_it(
    make_client: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from tests.test_group_chats import create, redact, say

    someone = group_member(make_client, migrated, "someone")
    chat = create(owner, someone.id, title="Room").json()
    seq = say(someone, chat["id"], "a secret").json()["seq"]
    assert redact(someone, seq).status_code == 200
    listed = owner.get("/projects/maintainer/maity/conversations").json()["items"]
    unread = next(c["unread"] for c in listed if c["id"] == chat["id"])
    got = bell(owner)
    assert got["counts"]["chat"] == unread == 1
    assert got["by_project"]["maintainer/maity"]["chat"] == 1
    item = next(i for i in got["items"] if i["kind"] == "chat")
    assert (item["redacted"], item["title"]) == (True, None)


def _statements(engine: Engine, call: Any) -> int:
    """The route's own statements on `engine`: not the authentication's (the async engine, its
    presence write once a minute) and not a background worker's tick during the call."""
    from tests.statements import count_statements

    return count_statements(engine, call, async_engines=False)


@flat_rows("/me/notifications")
def test_the_bell_costs_the_same_statements_for_more_personal_requests(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Every personal request is an inbox item: its request and its asker are read for all
    of them together, not three statements per item (tsk-430dnt8s25a8)."""
    agents = [flow.agent(make_client, owner) for _ in range(3)]

    def file(n: int) -> None:
        for agent in agents:
            for _ in range(n):
                _file(migrated, agent.id)

    def read() -> None:
        assert owner.get("/me/notifications", params={"limit": 50}).status_code == 200

    # Both sizes above a page (limit 50): the page is read only as far as it reaches, so
    # a fuller window costs the same; under a page it costs less (fewer chunks).
    file(20)
    read()  # the first read of a session does one-time work; it is not a cost per item
    few = _statements(migrated, read)
    file(20)
    many = _statements(migrated, read)
    assert many == few, (few, many)
    assert bell(owner, limit=0)["counts"]["inbox"] == 3 * 40


@pytest.mark.parametrize("limit", [0, 20])
def test_the_bell_costs_the_same_statements_for_more_traffic_between_agents(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, limit: int
) -> None:
    """Agents writing to and asking each other make no item of the human's, so more of that
    costs the bell no statement: the counts call (`limit=0`, on every dashboard page) and a
    page alike (tsk-spa1tad26vs1)."""
    one, other = flow.agent(make_client, owner), flow.agent(make_client, owner)
    chat = one.post(f"/projects/maintainer/maity/conversations/{one.id}/messages", {"body": "hi"})
    assert chat.status_code in (200, 201), chat.text

    def talk(n: int) -> None:
        for i in range(n):
            sent = one.post(
                "/projects/maintainer/maity/events",
                {"kind": "message", "type": "notice", "body": f"m{i}", "to": other.id},
            )
            assert sent.status_code == 201, sent.text
            asked = one.post(
                "/projects/maintainer/maity/requests",
                {"class": "decision", "title": f"q{i}", "to": other.id},
            )
            assert asked.status_code == 201, asked.text

    def read() -> None:
        assert owner.get(N, params={"limit": limit}).status_code == 200

    read()  # the first read of a session does one-time work; it is not a cost per row
    talk(30)
    few = _statements(migrated, read)
    talk(120)
    many = _statements(migrated, read)
    assert many == few, (few, many)
    got = bell(owner, limit=limit)
    assert got["counts"]["chat"] == 1 and got["counts"]["total"] == 1
    assert [i["kind"] for i in got["items"]] == ([] if limit == 0 else ["chat"])


def test_a_filtered_page_costs_the_same_statements_for_more_items_it_does_not_list(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`?kind=mention&project=…` (the link "1 unread mention" opens) reads only what can be
    such an item: the chats and requests of the human, in that project and in another, cost
    it nothing however many there are (tsk-p8w1s1zwsx2y)."""
    flow.project(owner, "lab")
    here, there = flow.agent(make_client, owner), flow.agent(make_client, owner, "lab")
    mention = here.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": "all", "body": "cc @maintainer"},
    )
    assert mention.status_code == 201, mention.text

    def items_for_the_human(n: int) -> None:
        for agent, slug in ((here, "maity"), (there, "lab")):
            for i in range(n):
                chat = agent.post(
                    f"/projects/maintainer/{slug}/conversations/{agent.id}/messages",
                    {"body": f"done {i}"},
                )
                assert chat.status_code in (200, 201), chat.text
                asked = agent.post(
                    f"/projects/maintainer/{slug}/requests",
                    {"class": "decision", "title": f"q{i}", "to": "owner"},
                )
                assert asked.status_code == 201, asked.text

    query = {"kind": "mention", "project": "maintainer/maity", "limit": 50}

    def read() -> None:
        assert owner.get(N, params=query).status_code == 200

    read()  # the first read of a session does one-time work; it is not a cost per row
    items_for_the_human(30)
    few = _statements(migrated, read)
    items_for_the_human(120)
    many = _statements(migrated, read)
    assert many == few, (few, many)
    listed = bell(owner, **query)["items"]
    assert [(i["kind"], i["seq"]) for i in listed] == [("mention", mention.json()["seq"])]


def _walk(who: flow.Human, **query: Any) -> list[str]:
    """Every item id, page by page through `next_cursor`."""
    ids: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **query, **({"cursor": cursor} if cursor else {})}
        page = who.get("/me/notifications", params=params).json()
        ids += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            return ids


@pytest.mark.parametrize("query", [{}, {"unread": "true"}, {"kind": "inbox"}])
def test_paging_reads_as_far_as_the_page_and_lists_what_the_whole_window_holds(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, query: dict[str, Any]
) -> None:
    """The page is cut while the sources are read (tsk-r8f0jm3xs9y6); walked to its end it
    lists exactly what deriving the whole window lists, in §18.2's order."""
    from maity_hub.notifications import items, listing
    from tests.test_request_forwarding import admin_human, forward

    agents = [flow.agent(make_client, owner) for _ in range(2)]
    admin = admin_human(make_client, migrated, "admin")
    # A request forwarded away and back: its `request_created` and `request_forwarded`
    # lie pages apart, and only the latest may be listed (one item per request).
    bounced = (
        agents[0]
        .post(
            "/projects/maintainer/maity/requests",
            {"class": "decision", "title": "Bounced?", "to": "owner"},
        )
        .json()
    )
    for n in range(7):
        for agent in agents:
            _file(migrated, agent.id)
            agent.post(
                "/projects/maintainer/maity/requests", {"class": "decision", "title": f"Which {n}?"}
            )
        if n == 3:
            assert forward(owner, bounced, admin.id).status_code == 200
            assert forward(admin, bounced, owner.id).status_code == 200
    owner.post("/me/notifications/read", {"ids": [_walk(owner)[2]]})  # one read item
    with migrated.connect() as conn:
        where = items.scope(conn, owner.id, "http://testserver")
        unread = query.get("unread") == "true"
        kinds = {query["kind"]} if "kind" in query else None
        whole = listing.select_items(
            items.derive(conn, where), kinds=kinds, projects=None, unread=unread
        )
        expected = [i.id for i in sorted(whole, key=lambda i: i.order, reverse=True)]
    assert expected, "the fixture produced items"
    assert _walk(owner, **query) == expected


def test_a_page_derives_about_a_page_of_items_however_full_the_window(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from maity_hub.notifications import items

    agent = flow.agent(make_client, owner)
    for _ in range(120):
        _file(migrated, agent.id)
    with migrated.connect() as conn:
        where = items.scope(conn, owner.id, "http://testserver")
        page = items.derive_page(
            conn, where, count=21, newest_first=True, wanted=lambda _item: True
        )
        whole = items.derive(conn, where)
    assert len(whole) >= 120
    assert len(page) <= 21 * 3  # per source at most a page: events, chats, records


def test_a_wait_with_limit_0_is_invalid(owner: flow.Human) -> None:
    """It would wait for an item it may not list (§18.2, seq 109132); `limit=0` without a wait
    still answers the counts."""
    start = bell(owner, limit=0)
    response = owner.get(N, params={"after": start["next_after"], "wait": 5, "limit": 0})
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"wait": "needs_limit"}
    assert bell(owner, after=start["next_after"], wait=0, limit=0)["items"] == []
