"""docs/api.md §18.2, tsk-a5pxwgkgr73e: a held bell long-poll whose stamp moved only by rows
that make no item of the human (agents writing to each other) keeps holding without deriving
its answer again (`listing.quietly_moved`); a row that may make an item (a chat with the
human, a mention of them, a request to them) still derives and answers at once among the
chatter, and so does an account record (a personal request, a security item). A personal
request from a project the human is no member of answers at once on its own, without chatter.
A row that changes a relation the derive reads (a cover, a role) makes the next move of a head
derive again, in its own project or, for a cover, with the chatter in another one.

Counting rule: a full derivation is one call of `listing.answer`'s page derive,
`items.derive_page`, counted by wrapping it; the look itself is one statement per pass."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, func, select, update

from maity_hub import clock, events, wakeups
from maity_hub import tables as t
from maity_hub.notifications import items, listing, records
from tests import flow
from tests.conftest import ClientFactory
from tests.test_notifications import bell
from tests.test_personal_requests import _file, _outside_owner

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


@pytest.fixture
def derives(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry per derivation of a page (`items.derive_page`), the full read a held pass
    makes when its stamp moved."""
    calls: list[int] = []
    real = items.derive_page

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(items, "derive_page", counted)
    return calls


def _between(agent: flow.Agent, other: flow.Agent, n: int, project: str = PROJECT) -> None:
    """`n` messages from one agent to another: no item of the human's."""
    for k in range(n):
        said = agent.post(
            f"{project}/events",
            {"kind": "message", "type": "notice", "to": other.id, "body": f"between us {k}"},
        )
        assert said.status_code in (200, 201), said.text


def _held(owner: flow.Human, after: str, wait: int) -> tuple[threading.Thread, list[Any]]:
    answers: list[Any] = []
    waiter = threading.Thread(target=lambda: answers.append(bell(owner, after=after, wait=wait)))
    waiter.start()
    time.sleep(0.6)  # the first pass is done and the wait holds
    if _shared(owner):
        # On PostgreSQL the wait holds once its ring is registered: a slow runner can take
        # longer than the sleep for the opening answer, and a change written before that
        # answer's snapshot is in it, so the wait would rightly hold to its deadline.
        digest = wakeups._digest("bell", owner.id)
        until = time.monotonic() + 10
        while not _registered(digest) and waiter.is_alive() and time.monotonic() < until:
            time.sleep(0.02)
    return waiter, answers


def _registered(digest: str) -> bool:
    """Whether a held bell's ring is registered, read under the lock `wakeups` keeps it by."""
    with wakeups._held_lock:
        return digest in wakeups._rings


def _shared(owner: flow.Human) -> bool:
    engine: Engine = owner.client.app.state.engine  # type: ignore[attr-defined]
    return engine.dialect.name == "postgresql"


def _sharing_app(owner: flow.Human) -> TestClient:
    """A client of its own (no cookies) on the owner's running app, entered without a lifespan:
    no second app, so no second wake-up listener in the process. Each request runs as a
    TestClient outside `with` runs it, in a portal of its own."""
    peer = ("203.0.113.7", 50000)
    return TestClient(owner.client.app, base_url="https://hub.example", client=peer)


def _while_held(
    owner: flow.Human, derives: list[int], during: Callable[[], None], wait: int = 10
) -> tuple[list[Any], int, float]:
    start = bell(owner, limit=0)["next_after"]  # `limit=0` derives no page
    opening = len(derives)
    begun = time.monotonic()
    waiter, answers = _held(owner, start, wait)
    # The opening answer's derivation is no held pass's: wait for it, not for a time. On SQLite
    # nothing else in `_held` waits for it, and on a loaded runner it came after the sleep, so
    # it was counted as a held pass (`assert 1 == 0`, tsk-kfhd7yrgbhaq). Nothing written by the
    # test moves the stamp before `during`, so the first derivation is the opening one.
    until = time.monotonic() + 10
    while len(derives) == opening and waiter.is_alive() and time.monotonic() < until:
        time.sleep(0.02)
    assert len(derives) == opening + 1, (opening, len(derives))
    # Held passes count from the opening derivation, not from a second read: a held pass that
    # derived between the assertion and that read would go uncounted (review b3wm on PR 2472).
    before = opening + 1
    during()
    waiter.join(timeout=wait + 10)
    return answers, len(derives) - before, time.monotonic() - begun


def test_agents_writing_to_each_other_derive_nothing_while_held(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter() -> None:
        for _ in range(4):
            _between(one, two, 3)
            time.sleep(0.6)  # past the pass's poll, so every burst is looked at

    answers, derived, took = _while_held(owner, derives, chatter, wait=4)
    assert answers and answers[0]["items"] == []
    # No pass derived, and the deadline answers from its last look (tsk-03bdryjrp9bt).
    assert derived == 0, derived
    assert took >= 3.5  # it held to the deadline


def test_a_chat_with_the_human_after_agent_chatter_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter_then_chat() -> None:
        _between(one, two, 3)
        time.sleep(0.6)
        one.post(f"{PROJECT}/conversations/{one.id}/messages", {"body": "to you"})

    answers, derived, took = _while_held(owner, derives, chatter_then_chat)
    assert answers and [i["kind"] for i in answers[0]["items"]] == ["chat"]
    assert took < 8 and derived == 1, (took, derived)


def test_a_mention_among_agent_chatter_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter_with_mention() -> None:
        _between(one, two, 2)
        said = one.post(
            f"{PROJECT}/events",
            {"kind": "message", "type": "notice", "to": "all", "body": "@maintainer look"},
        )
        assert said.status_code in (200, 201), said.text
        _between(one, two, 2)

    answers, _, took = _while_held(owner, derives, chatter_with_mention)
    assert answers and "mention" in [i["kind"] for i in answers[0]["items"]]
    assert took < 8


def test_a_read_mark_moving_still_derives(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    """Only a move of the heads alone is looked at: a read mark (here the human reading a chat)
    is a stamp part the look leaves to the full derivation. That pass finds the chat's unread
    gone, and a held call answers counts that changed with no item at once (§18.2,
    tsk-ndmybdb2eeq7), not at its deadline."""
    one = flow.agent(make_client, owner)
    one.post(f"{PROJECT}/conversations/{one.id}/messages", {"body": "older"})
    head = bell(owner, limit=0)
    seen = head["next_after"]
    assert head["counts"]["chat"] == 1

    def read() -> None:
        assert owner.post("/me/notifications/read", {"up_to": seen}).status_code == 200
        time.sleep(1.2)

    answers, derived, took = _while_held(owner, derives, read, wait=3)
    assert derived >= 1, derived  # the pass after the mark
    assert answers and answers[0]["items"] == [] and answers[0]["counts"]["chat"] == 0, answers
    assert took < 2.8, took  # answered on the mark's pass, not at the deadline


def test_a_read_mark_between_the_opening_answer_and_the_hold_answers_at_once(
    make_client: ClientFactory,
    owner: flow.Human,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mark that commits after the opening answer's snapshot and whose ring is delivered
    before the wait's ring is registered wakes nobody (`wakeups.rung` finds no waiter). The
    wait still answers at once, not at the safety re-check or its deadline: its first pause
    ends at once and looks from the opening stamp (main CI on caf79e0c, tsk-pekzwky49pa8).

    The test plays the notice delivered before the registration, as a fixed schedule. From the
    gap on until the held call has answered, every dispatch of the human's bell ring is
    swallowed: delivered while no waiter is registered, it reaches nobody, which is what such
    a delivery amounts to. Ordering alone was not enough (review on PR 2392): a dispatch seen
    before the registration still looks up its callbacks afterwards and, landing after it,
    woke the wait by itself without the fix.

    The ring's payload is only the human's digest, so a setup notice of that digest still
    queued cannot be told from the mark's own. The test therefore brackets the mark with two
    flush notices of its own on the same channel: PostgreSQL delivers the notices of
    different transactions in the order they committed, and the one listener connection
    dispatches them in that order. When the first flush arrives, every setup notice has been
    dispatched; when the second arrives, the mark's own ring, committed between the two, has
    been, so a ring of the human counted between them is the mark's. Only then may the wait
    register. A quiet period instead would only make a late setup notice unlikely.

    That order holds for one listener: every app a test client starts runs a listener of its
    own (`app.py`), and all of them dispatch into this process's `wakeups.rung`, so a second
    one would deliver each notice again, interleaved with the first's (review on PR 2392). The
    agent's client therefore talks to the owner's app without a lifespan of its own, and the
    test asserts that every dispatch it saw came from one thread.

    On PostgreSQL only: elsewhere the held bell polls, and `held_projects`, read in exactly
    that gap, is not called."""
    if not _shared(owner):
        pytest.skip("the ring and its registration are PostgreSQL's")
    from maity_hub.routes import notifications as route

    until = time.monotonic() + 10  # the app's listener has `LISTEN` in effect
    while not wakeups._listening.is_set() and time.monotonic() < until:
        time.sleep(0.02)
    assert wakeups._listening.is_set(), "the app's listener never listened"
    one = flow.agent(lambda **_: _sharing_app(owner), owner)  # no second listener
    one.post(f"{PROJECT}/conversations/{one.id}/messages", {"body": "older"})
    head = bell(owner, limit=0)
    seen = head["next_after"]
    assert head["counts"]["chat"] == 1
    digest = wakeups._digest("bell", owner.id)
    swallowing = threading.Event()
    rings: list[str] = []  # the human's rings and the flushes, in dispatch order
    dispatchers: set[int] = set()  # the threads that dispatched them
    flushed: dict[str, threading.Event] = {}
    real_rung = wakeups.rung

    def delivered_before_the_hold(payload: str) -> None:
        if payload in flushed or (payload == digest and swallowing.is_set()):
            dispatchers.add(threading.get_ident())
            rings.append(payload)
            if payload in flushed:
                flushed[payload].set()
            # A ring of the human from the gap until the answer is delivered while no waiter
            # was registered: it reaches nobody.
            return
        real_rung(payload)

    def flush(name: str) -> None:
        """A notice of the test's own on the bell channel, committed now; returns once the
        listener dispatched it, so every notice committed before it has been dispatched."""
        flushed[name] = threading.Event()
        engine: Engine = owner.client.app.state.engine  # type: ignore[attr-defined]
        with engine.begin() as conn:
            conn.execute(select(func.pg_notify(wakeups.RINGS["bell"], name)))
        assert flushed[name].wait(10), f"the flush {name} was never dispatched"

    monkeypatch.setattr(wakeups, "rung", delivered_before_the_hold)
    marked: list[float] = []
    real = route.held_projects

    def marking_in_the_gap(engine: Engine, human_id: str) -> Any:
        if not marked:  # the held call's own read, after its opening snapshot
            swallowing.set()
            flush("test-flush-before-the-mark")  # every setup notice is dispatched
            assert owner.post("/me/notifications/read", {"up_to": seen}).status_code == 200
            flush("test-flush-after-the-mark")  # the mark's own ring is dispatched
            assert len(dispatchers) == 1, dispatchers  # one listener: one commit order
            first = rings.index("test-flush-before-the-mark")
            last = rings.index("test-flush-after-the-mark")
            # The mark's ring arrived before the registration.
            assert digest in rings[first + 1 : last], rings
            marked.append(time.monotonic())
        return real(engine, human_id)

    monkeypatch.setattr(route, "held_projects", marking_in_the_gap)
    try:
        answer = bell(owner, after=bell(owner, limit=0)["next_after"], wait=8)
        answered = time.monotonic()
    finally:
        swallowing.clear()
    assert marked, "the held call read no projects"
    assert len(dispatchers) == 1, dispatchers  # every dispatch seen, to the answer
    assert answer["items"] == [] and answer["counts"]["chat"] == 0, answer
    # Without the look after the hold the lost ring wakes nothing: the 20 s safety re-check
    # (the listener listens), cut at the 8 s deadline.
    assert answered - marked[0] < 1.5, answered - marked[0]


def _at_once(answers: list[Any], took: float, kind: str) -> None:
    assert answers and kind in [i["kind"] for i in answers[0]["items"]], answers
    assert took < 8, took


def test_a_request_to_the_human_among_agent_chatter_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter_with_request() -> None:
        _between(one, two, 2)
        asked = one.post(
            f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": "owner"}
        )
        assert asked.status_code == 201, asked.text
        _between(one, two, 2)

    answers, _, took = _while_held(owner, derives, chatter_with_request)
    _at_once(answers, took, "inbox")


def test_a_personal_request_among_agent_chatter_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter_with_personal() -> None:
        _between(one, two, 2)
        _file(migrated, one.id)
        _between(one, two, 2)

    answers, _, took = _while_held(owner, derives, chatter_with_personal)
    _at_once(answers, took, "inbox")


def test_a_personal_request_from_a_project_without_membership_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    """The asker's owner is no member of the project: the request comes as their account record."""
    outside, agent_id = _outside_owner(make_client, migrated)
    seen = bell(outside, limit=0)["next_after"]
    begun = time.monotonic()
    waiter, answers = _held(outside, seen, 10)
    _file(migrated, agent_id)
    waiter.join(timeout=20)
    _at_once(answers, time.monotonic() - begun, "inbox")


def test_a_security_item_among_agent_chatter_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def chatter_with_security() -> None:
        _between(one, two, 2)
        with migrated.begin() as conn:
            records.write(conn, owner.id, "second_factor_changed", {"change": "enabled"})
        _between(one, two, 2)

    answers, _, took = _while_held(owner, derives, chatter_with_security)
    _at_once(answers, took, "security")


def test_a_cover_among_agent_chatter_makes_an_older_request_an_item_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    """A request from one agent to another, filed while the wait holds, is no item of the
    human's, and the pass after it leaves it below the seen head. It becomes the human's when the
    human starts to cover the addressee (`inbox.covers`), and the cover moves no head. The next
    move of a head, agents writing to each other, derives again and finds it (prju's probe,
    review of #1623)."""
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def cover_then_chatter() -> None:
        asked = one.post(f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": two.id})
        assert asked.status_code == 201, asked.text
        time.sleep(1.2)  # a pass sees the request's head move and holds: it is not the human's
        _cover(migrated, asked.json()["id"], two.id, owner.id)
        time.sleep(0.6)
        _between(one, two, 3)

    answers, _, took = _while_held(owner, derives, cover_then_chatter)
    _at_once(answers, took, "inbox")


def test_a_cover_alone_makes_an_older_request_an_item_at_the_next_look(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    """The cover moves the positions and no head, and nothing follows it: the next look reads
    the rows past the seen positions and derives, so the item comes then, well before the
    deadline. Before, a move of the positions alone held to the deadline, whose full answer found
    it; the deadline now answers from the last look, which must not miss it, and with the wake
    filter (tsk-g7q473gkannz) no chatter wakes the bell to a later look (tsk-03bdryjrp9bt)."""
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def cover_alone() -> None:
        asked = one.post(f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": two.id})
        assert asked.status_code == 201, asked.text
        time.sleep(1.2)  # a pass sees the request's head move and holds: it is not the human's
        _cover(migrated, asked.json()["id"], two.id, owner.id)

    answers, _, took = _while_held(owner, derives, cover_alone)
    _at_once(answers, took, "inbox")


def _cover(migrated: Engine, request_id: str, member_id: str, by: str) -> None:
    """A cover of `member_id` by `by` that takes the request, written as cover.py writes it,
    its wakes included: it moves no head of an item kind."""
    with events.transaction(migrated) as conn:
        row = conn.execute(select(t.request).where(t.request.c.id == request_id)).one()
        cover = {"for": member_id, "by": by, "since": clock.now().isoformat()}
        conn.execute(update(t.request).where(t.request.c.id == request_id).values(cover=cover))
        events.emit(
            conn,
            row.project_id,
            "cover_started",
            [f"member:{member_id}"],
            {"member_id": member_id, "substitute_id": by, "tasks": [],
             "requests": [request_id], "left": []},  # fmt: skip
        )


def test_a_cover_in_one_project_and_chatter_in_another_answers_at_once(
    make_client: ClientFactory, owner: flow.Human, derives: list[int], migrated: Engine
) -> None:
    """The cover moves no head in its project, and only the other project's head moves after it:
    the look still reads the first project past its seen position (spq4, review of #1623)."""
    flow.project(owner, "other")
    other = "/projects/maintainer/other"
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)
    three, four = flow.agent(make_client, owner, "other"), flow.agent(make_client, owner, "other")
    # A message in each project before the wait: its item head then stands past the agents'
    # joins. This head's look reads from the position of any kind and needs none of it. On a
    # look from the item heads (a1f50690) the message in the second project keeps the test red
    # for the right reason: without it the joins of `three` and `four` there would make it
    # derive anyway. The one in this project only keeps the two projects alike.
    _between(one, two, 1)
    _between(three, four, 1, other)

    def cover_here_chatter_there() -> None:
        asked = one.post(f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": two.id})
        assert asked.status_code == 201, asked.text
        time.sleep(1.2)  # a pass sees the request's head move and holds: it is not the human's
        _cover(migrated, asked.json()["id"], two.id, owner.id)
        time.sleep(0.6)
        _between(three, four, 3, other)

    answers, _, took = _while_held(owner, derives, cover_here_chatter_there)
    _at_once(answers, took, "inbox")


def test_a_role_change_among_agent_chatter_derives_again(
    make_client: ClientFactory, owner: flow.Human, derives: list[int]
) -> None:
    """A membership's role or trust is a relation the derive reads (a pool of admins): its row
    is not quiet, so the chatter after it derives again."""
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)

    def role_then_chatter() -> None:
        changed = owner.patch(f"{PROJECT}/members/{two.id}", {"trust": "admin"})
        assert changed.status_code == 200, changed.text
        time.sleep(0.6)
        _between(one, two, 3)
        time.sleep(1.2)

    _, derived, _ = _while_held(owner, derives, role_then_chatter, wait=4)
    # A pass after the change; the deadline answers from its last look (tsk-03bdryjrp9bt).
    assert derived >= 1, derived


def _flat(statements: list[str]) -> list[str]:
    return [" ".join(s.lower().replace('"', "").split()) for s in statements]


def _per_project_heads(statements: list[str]) -> list[str]:
    """The statements that read each project's highest `seq` grouped (`listing.stamp`'s heads),
    which no bell call reads any more: a held one reads them in its look."""
    return [s for s in _flat(statements) if "max(event.seq)" in s and "group by" in s]


def _looks(statements: list[str]) -> list[str]:
    """`listing.look`: the session, the stamp and the positions in one statement."""
    return [s for s in _flat(statements) if "human_session" in s and "max(event.seq)" in s]


def test_a_call_that_cannot_hold_reads_no_stamp(
    owner: flow.Human, migrated: Engine, make_client: ClientFactory
) -> None:
    """The positions of any kind cost a read per call: an answer without `wait` reads neither
    them nor the heads, a held one reads both, in its look (fmzu, review of #1623;
    tsk-03bdryjrp9bt)."""
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)
    _between(one, two, 2)
    start = bell(owner, limit=0)["next_after"]  # the key's first use is behind
    statements: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(migrated, "before_cursor_execute", heard)
    try:
        bell(owner, limit=0)
        assert _per_project_heads(statements) == [], statements
        assert _looks(statements) == [], statements
        statements.clear()
        bell(owner, after=start, wait=1)
        assert _per_project_heads(statements) == [], statements
        looks = _looks(statements)
        assert looks, statements
        assert all("event.kind in " in s for s in looks), looks  # the stamp's heads
        # The positions of any kind: a second `max(event.seq)` with no kind beside it.
        assert all(s.count("max(event.seq)") == 2 for s in looks), looks
    finally:
        event.remove(migrated, "before_cursor_execute", heard)


def test_a_held_call_whose_first_answer_has_items_reads_its_stamp_in_its_one_look(
    owner: flow.Human, migrated: Engine, make_client: ClientFactory
) -> None:
    """A held call with an item past `after` answers at once and compares no stamp (gb8w,
    review of #1623). The stamp comes in the one statement that also reads the session and who
    confirms, which every held answer reads before it derives (tsk-03bdryjrp9bt): no statement
    of its own."""
    one = flow.agent(make_client, owner)
    start = bell(owner, limit=0)["next_after"]  # the key's first use is behind
    asked = one.post(f"{PROJECT}/requests", {"class": "decision", "title": "Go?", "to": "owner"})
    assert asked.status_code == 201, asked.text
    statements: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(migrated, "before_cursor_execute", heard)
    try:
        took = time.monotonic()
        answer = bell(owner, after=start, wait=5)
        assert time.monotonic() - took < 4 and answer["items"], answer
        assert _per_project_heads(statements) == [], statements
        assert len(_looks(statements)) == 1, statements
    finally:
        event.remove(migrated, "before_cursor_execute", heard)


def test_the_quiet_kinds_make_no_item() -> None:
    """A kind the look passes over is none the derive reads."""
    assert not listing.QUIET_KINDS & set(items.EVENT_KINDS)
