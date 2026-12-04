"""tsk-g7q473gkannz, hub/context/replicas.md 7030a981: a held bell (`GET /me/notifications`
with `wait`, docs/api.md §18.2) is woken only by the events that wake bells
(`notifications.bell_wake.wakes`): not by an agent's card, note or session work, nor by a
message that names no human. The verdict travels on the `WakeHint` in the writing process and
as a mark of the notice to every other replica (`events.notice`).

Counting rule of the held test: a look is one ended pause of the held wait
(`wakeups.Held.pause`, counted by wrapping it), since the wait looks at its stamp after each;
the first ends right after the registration (tsk-qwvz5t1ghkh1) and is not counted."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import psycopg
import pytest
from sqlalchemy import Engine

from maity_hub import events, longpoll, wakeups
from maity_hub.notifications import bell_wake, items, listing
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bell_quiet_heads import _between, _held, _shared
from tests.test_notifications import bell
from tests.test_wakeups import _SLOW_FALLBACK, _notify, _url

PROJECT = "/projects/maintainer/maity"


# --- the one list ----------------------------------------------------------------------------


def test_every_kind_that_makes_a_notification_wakes_the_bell() -> None:
    """The guard of the one list (`listing.QUIET_KINDS`): a kind the derive reads
    (`items.EVENT_KINDS`, "the only event kinds that can make a notification") that came onto
    it, or that `wakes` otherwise passed over, would hold its notification back to the safety
    re-check. A message wakes where it names a human, the rows the derive reads it by."""
    asleep = [kind for kind in items.EVENT_KINDS if not bell_wake.wakes(kind, recipients=True)]
    assert asleep == [], f"notification kinds that wake no bell: {asleep}"


def test_what_the_look_passes_over_wakes_no_bell_and_an_unlisted_kind_does() -> None:
    assert listing.QUIET_KINDS  # the list is not empty: the filter filters
    for kind in listing.QUIET_KINDS:
        assert not bell_wake.wakes(kind, recipients=False), kind
    assert not bell_wake.wakes("message", recipients=False)
    # Neither an item kind nor listed: a relation the derive reads may have changed, and a
    # kind added later wakes until it is put on the list.
    for kind in ("cover_started", "member_updated", "claim_declined", "a_kind_added_later"):
        assert bell_wake.wakes(kind, recipients=False), kind


# --- the notice ------------------------------------------------------------------------------


def _read_before_the_mark(payload: str) -> tuple[str, int] | None:
    """`wakeups.handle` as the releases before the mark read a payload (0.1.2)."""
    project_id, _, seq = payload.rpartition(":")
    if not project_id or not seq.isdigit():
        return None
    return project_id, int(seq)


@pytest.mark.parametrize("seq", [1, 9, 10, 412, 100200300])
def test_the_notice_carries_the_mark_and_an_older_replica_reads_it_as_before(seq: int) -> None:
    loud = events.notice("prj-a:b", seq, bell=True)
    quiet = events.notice("prj-a:b", seq, bell=False)
    assert loud == f"prj-a:b:{seq}"  # unchanged: what an older replica writes too
    assert events.parse_notice(loud) == ("prj-a:b", seq, True)
    assert events.parse_notice(quiet) == ("prj-a:b", seq, False)
    # A replica of a release before the mark wakes for both, with the same project and seq.
    assert _read_before_the_mark(loud) == _read_before_the_mark(quiet) == ("prj-a:b", seq)


@pytest.mark.parametrize("payload", ["", "prj:", ":7", "no seq here", "prj:7x", "prj:-7", "prj:٣"])
def test_a_payload_that_is_no_notice_is_none(payload: str) -> None:
    assert events.parse_notice(payload) is None


# --- the registry ----------------------------------------------------------------------------


def _woken(waiter_of: Any, *notice: Any) -> bool:
    async def waiting() -> bool:
        registry = longpoll.Registry()
        waiter = waiter_of(asyncio.get_running_loop())
        registry.enter(waiter)
        sender = threading.Thread(target=lambda: registry.notify(*notice))
        sender.start()
        sender.join()
        try:
            await asyncio.wait_for(waiter.event.wait(), timeout=0.3)
        except TimeoutError:
            return False
        return True

    return asyncio.run(waiting())


def _bell(loop: asyncio.AbstractEventLoop) -> longpoll.Waiter:
    return longpoll.Waiter(
        key="bell:s",
        project_id=None,
        session_id=None,
        loop=loop,
        project_ids=frozenset({"p"}),
        bell=True,
    )


def _several(loop: asyncio.AbstractEventLoop) -> longpoll.Waiter:
    """A device-code wait's or a runner's waiter: several projects, no bell."""
    return longpoll.Waiter(
        key="k", project_id=None, session_id=None, loop=loop, project_ids=frozenset({"p"})
    )


def _events_wait(loop: asyncio.AbstractEventLoop) -> longpoll.Waiter:
    me = longpoll.Identity(membership_id=7, principal="agt-me", instance="qt01")
    return longpoll.Waiter(key="e", project_id="p", session_id=None, loop=loop, identity=me)


def _hint(*, bell: bool) -> events.WakeHint:
    return events.WakeHint(frozenset({"member:agt-other"}), frozenset(), False, bell)


def test_a_held_bell_sleeps_through_an_event_that_wakes_no_bell() -> None:
    assert not _woken(_bell, "p", 11, _hint(bell=False))  # this process wrote it
    assert not _woken(_bell, "p", 11, events.ELSEWHERE_NO_BELL)  # another replica did
    assert _woken(_bell, "p", 11, _hint(bell=True))
    assert _woken(_bell, "p", 11)  # an older replica's notice: no mark, so it wakes


def test_every_other_waiter_wakes_for_it_as_before() -> None:
    assert _woken(_several, "p", 11, _hint(bell=False))
    assert _woken(_several, "p", 11, events.ELSEWHERE_NO_BELL)
    # A held events wait reads another replica's event whatever its mark says of bells.
    assert _woken(_events_wait, "p", 11, events.ELSEWHERE_NO_BELL)


def test_the_listener_hands_the_mark_on() -> None:
    heard: list[tuple[Any, ...]] = []
    stop = events.notifier.subscribe(lambda p, s, h: heard.append((p, s, h)), hinted=True)
    try:
        wakeups.handle("prj-mark:07")
        wakeups.handle("prj-mark:8")
    finally:
        stop()
    assert [n for n in heard if n[0] == "prj-mark"] == [
        ("prj-mark", 7, events.ELSEWHERE_NO_BELL),
        ("prj-mark", 8, None),
    ]


# --- emit ------------------------------------------------------------------------------------


def _emitted(engine: Engine, project_id: str, kind: str, **more: Any) -> tuple[int, Any]:
    heard: list[tuple[Any, ...]] = []
    stop = events.notifier.subscribe(lambda p, s, h: heard.append((p, s, h)), hinted=True)
    try:
        with events.transaction(engine) as conn:
            seq = events.emit(
                conn,
                project_id,
                kind,
                more.pop("audience", ["all"]),
                more.pop("payload", {}),
                **more,
            )
    finally:
        stop()
    return seq, next(h for p, s, h in heard if (p, s) == (project_id, seq))


def test_emit_says_whether_its_event_wakes_the_bells(migrated: Engine) -> None:
    project_id = factory.project(migrated)
    human = factory.human(migrated, "reader")  # a recipient row names a real account

    def bell_of(kind: str, **more: Any) -> bool:
        hint: events.WakeHint = _emitted(migrated, project_id, kind, **more)[1]
        return hint.bell

    assert not bell_of("task_updated", payload={"id": "tsk-x", "fields": [], "history": []})
    assert not bell_of("session_started")
    assert not bell_of("message", audience=["member:agt-a", "member:agt-b"])
    assert not bell_of(  # an agents' chat: a conversation, yet no human in it
        "message", audience=["member:agt-a", "member:agt-b"], conversation_id="agt-a"
    )
    assert bell_of("message", audience=["member:agt-a", f"member:{human}"], conversation_id="agt-a")
    assert bell_of("message", payload={"mentions": [{"member_id": human}]})
    assert bell_of("request_created")
    assert bell_of("claim_requested")
    assert bell_of("state_changed")  # on no list: it wakes
    # A quiet kind whose write moves a count the bell answers on (a confirmed claim request).
    assert bell_of("task_claimed", moves_bell_counts=True)
    assert not bell_of("task_claimed")


def test_emit_marks_the_notice_of_an_event_that_wakes_no_bell(migrated: Engine) -> None:
    if migrated.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB run one replica: no notice")
    project_id = factory.project(migrated)
    with psycopg.connect(_url(migrated).replace("+psycopg", ""), autocommit=True) as watch:
        watch.execute(f"LISTEN {events.CHANNEL}")
        quiet, _ = _emitted(migrated, project_id, "session_started")
        loud, _ = _emitted(migrated, project_id, "request_created")
        payloads = [n.payload for n in watch.notifies(timeout=2)]
    mine = [p for p in payloads if p.startswith(f"{project_id}:")]
    assert mine == [f"{project_id}:0{quiet}", f"{project_id}:{loud}"]


# --- a held bell, across replicas and in the hub ----------------------------------------------


def test_another_replicas_marked_notice_leaves_a_held_bell_asleep_and_an_unmarked_one_wakes_it(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    if migrated.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB run one replica: no listener")
    monkeypatch.setattr(wakeups, "FALLBACK_SECONDS", _SLOW_FALLBACK)
    monkeypatch.setattr(wakeups, "BACKOFF_FIRST", 0.05)
    running = wakeups.Listener(_url(migrated))
    running.start()
    assert running.listening.wait(10)
    heard: list[tuple[str, int]] = []
    stop = events.notifier.subscribe(lambda p, s: heard.append((p, s)))

    async def hold_and_wait() -> tuple[bool, float]:
        hold = wakeups.held(
            migrated,
            "bell",
            wait_key="s-quiet",
            ring_key="hum-quiet",
            poll=0.5,
            project_ids=frozenset({"prj-quiet"}),
        )
        try:
            _notify(migrated, "prj-quiet:09")  # card churn on another replica
            until = time.monotonic() + 10
            while ("prj-quiet", 9) not in heard and time.monotonic() < until:
                await asyncio.sleep(0.02)
            assert ("prj-quiet", 9) in heard  # the listener delivered it to the notifier
            await asyncio.sleep(0.2)
            assert hold.waiter is not None
            slept = not hold.waiter.event.is_set()
            began = time.monotonic()
            threading.Timer(0.1, _notify, args=(migrated, "prj-quiet:10")).start()
            await hold.pause(_SLOW_FALLBACK)
            return slept, time.monotonic() - began
        finally:
            hold.close()

    try:
        slept, woke_after = asyncio.run(hold_and_wait())
    finally:
        stop()
        running.stop()
    assert slept, "a notice marked as waking no bell woke the held bell"
    assert woke_after < _SLOW_FALLBACK  # the unmarked notice, not the fallback


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


def test_agents_at_work_cost_a_held_bell_no_look(
    make_client: ClientFactory, owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Agents writing to each other and working a card while a human's bell holds: on
    PostgreSQL, where the bell sleeps until something wakes it, none of it makes the bell look
    at its stamp. On SQLite and MariaDB the bell polls, wake or not, so there only the
    answer is checked: it holds to its deadline and lists nothing."""
    one, two = flow.agent(make_client, owner), flow.agent(make_client, owner)
    looks: list[float] = []
    real = wakeups.Held.pause

    async def counted(self: wakeups.Held, remaining: float) -> None:
        await real(self, remaining)
        looks.append(time.monotonic())  # the pause ended: the wait looks

    monkeypatch.setattr(wakeups.Held, "pause", counted)
    start = bell(owner, limit=0)["next_after"]
    begun = time.monotonic()
    waiter, answers = _held(owner, start, 4)
    # The look right after the registration is behind (tsk-qwvz5t1ghkh1).
    until = time.monotonic() + 10
    while _shared(owner) and len(looks) < 1 and time.monotonic() < until:
        time.sleep(0.02)
    time.sleep(0.3)
    before = len(looks)
    for k in range(3):
        _between(one, two, 2)
        made = one.post(f"{PROJECT}/tasks", {"title": f"Card {k}"})
        assert made.status_code in (200, 201), made.text
        time.sleep(0.5)
    during = len(looks) - before
    waiter.join(timeout=14)
    assert answers and answers[0]["items"] == []
    assert time.monotonic() - begun >= 3.5  # it held to the deadline
    if not _shared(owner):
        return  # the poll looks every half second whatever was written
    # Nine events while it held, and not one pause ended for them.
    assert during == 0, f"{during} looks for events that wake no bell"
