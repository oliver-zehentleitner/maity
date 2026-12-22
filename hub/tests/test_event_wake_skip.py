"""docs/api.md §8.3, tsk-x1rsd4r6htcv (rev 2): a held `…/events` wait is not woken by an event
this process wrote whose audience cannot concern it (`longpoll.could_concern`, from the
waiter's immutable identity); its look leaves those events out, at most 64 of them
(`longpoll.SKIPPED_MAX`), a saturated set reads in full, and one read at the deadline keeps the
cursor exact (hub/context/events.md c6d62f26).

Every scenario here runs twice: filtered, and as the oracle with `could_concern` always true,
which is the wake on every event the hub had before. What the client gets, the items over all
its polls and the last cursor, must be the same."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, update

from maity_hub import clock, events, longpoll, wakeups
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.ids import new_id
from maity_hub.routes import events as events_route
from tests import factory, flow
from tests.conftest import ClientFactory, patch_method_of
from tests.test_bridge_reads import PROJECT, _get, _pair, _project
from tests.test_event_quiet_passes import FAST, _is_look, _until_waiting
from tests.test_group_chats import create, say

FILTERED, ORACLE = "filtered", "oracle"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events_route, "FALLBACK_SECONDS", FAST)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", FAST)  # with a listener (PostgreSQL) too


@pytest.fixture
def unpaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """No timed pass inside the wait: after its first pass it looks again only when woken, at
    the shutdown or at its deadline. A timed pass can come between an in-process event's commit
    and its announcement (`on_commit`, then `Waiter.skip`), find it committed and not skipped,
    and read in full, correctly (a pass that cannot tell reads). That read takes the event's
    seq as examined before `skip` keeps it, at the new cursor, so `skipped_past` is False at
    the end and no final read comes (review P3-2 of #2398, tsk-3rx20zxajqg7; the cost test's
    race, tsk-pekzwky49pa8). With a 0.2 s gap there every final-read test failed."""
    monkeypatch.setattr(events_route, "FALLBACK_SECONDS", 60)
    monkeypatch.setattr(wakeups, "SAFETY_SECONDS", 60)


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry per full read of a held wait (`events.read_waking`)."""
    calls: list[int] = []
    real = events.read_waking

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(events, "read_waking", counted)
    return calls


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(max_workers=2) as running:
        yield running


# --- the scenario's parts --------------------------------------------------------------------


@dataclass
class World:
    """The waiter (`reader`, read through `base`), another agent, and where events go."""

    engine: Engine
    project_id: str
    reader: factory.Agent
    other: factory.Agent
    base: str
    card: str
    member_id: int  # the membership whose role or trust a test changes
    served: str | None = None  # a bridge's served agent: sent as `Maity-For`
    labels: dict[int, str] = field(default_factory=dict)

    @property
    def principal(self) -> str:
        return self.served or self.reader.agent_id

    def get(self, client: Any, query: str) -> Any:
        return _get(client, self.reader, f"{self.base}{query}", self.served)


def _world(
    engine: Engine,
    owner: flow.Human,
    role: str = "coder",
    *,
    bridge: bool = False,
    sibling: bool = False,
) -> World:
    project_id = _project(engine)
    other = factory.agent(engine, project_id, owner.id, "coder", instance="ot01")
    if bridge:
        served, reader = _pair(engine, owner)
        if role != "coder":
            _set_member(engine, served.membership_id, role=role, role_base=role)
        member = served
    else:
        member = factory.agent(engine, project_id, owner.id, role, instance="qt01")
        reader = _sibling(engine, member, "sb02") if sibling else member
    card = factory.card(engine, project_id, other.membership_id)
    return World(
        engine,
        project_id,
        reader,
        other,
        f"{PROJECT}/events?",
        card,
        member.membership_id,
        served=member.agent_id if bridge else None,
    )


def _sibling(engine: Engine, agent: factory.Agent, instance: str) -> factory.Agent:
    """A second instance of the same agent in the same membership (§6.17)."""
    credential_id, session_id = new_id("credential"), new_id("session")
    value, verifier = credentials.issue(credential_id)
    with engine.begin() as conn:
        conn.execute(
            insert(t.credential).values(
                id=credential_id,
                agent_id=agent.agent_id,
                instance=instance,
                verifier=verifier,
                created_at=clock.now(),
            )
        )
        conn.execute(
            insert(t.instance_attachment).values(
                credential_id=credential_id,
                membership_id=agent.membership_id,
                instance=instance,
                attached_at=clock.now(),
            )
        )
        conn.execute(
            insert(t.agent_session).values(
                id=session_id,
                credential_id=credential_id,
                harness="Claude Code",
                model="claude-opus-5-5",
                started_at=clock.now(),
                last_seen_at=clock.now(),
                live=True,
            )
        )
        conn.execute(
            insert(t.agent_session_project).values(
                session_id=session_id, membership_id=agent.membership_id, acknowledged_seq=0
            )
        )
    return replace(
        agent,
        credential_id=credential_id,
        value=value,
        verifier=verifier,
        session_id=session_id,
        instance=instance,
    )


def _set_member(engine: Engine, membership_id: int, **values: Any) -> None:
    """A change of the member's row and nothing else: no event, no notice, no refresh."""
    with engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.id == membership_id).values(**values)
        )


def _emit(
    world: World,
    label: str,
    audience: list[str],
    *,
    kind: str = "state_changed",
    payload: dict[str, Any] | None = None,
    remote: bool = False,
    **options: Any,
) -> int:
    """One event, labelled. `remote`: committed as another replica's would reach this one, a
    notice with no hint after the commit.

    The label is stored before the commit: a reader can see the event as soon as it commits,
    and one written from a thread nobody waits for would otherwise read as its bare seq."""
    if not remote:
        with events.transaction(world.engine) as conn:
            seq = events.emit(conn, world.project_id, kind, audience, payload or {}, **options)
            world.labels[seq] = label
    else:
        with world.engine.begin() as conn:
            conn.info[events._PENDING] = []
            try:
                seq = events.emit(conn, world.project_id, kind, audience, payload or {}, **options)
                world.labels[seq] = label
            finally:
                conn.info.pop(events._PENDING, None)
        events.notifier.notify(world.project_id, seq)
    return seq


def _update(world: World, label: str, watchers: list[int]) -> int:
    """An `update` message on the card: `emit` adds `watchers:<card>` and stores `watchers`."""
    payload: dict[str, Any] = {
        "type": "update",
        "to": None,
        "body": label,
        "conversation_id": None,
        "task_id": world.card,
        "mentions": [],
        "attachments": [],
        "held": [],
    }
    return _emit(
        world,
        label,
        [f"member:{world.other.agent_id}"],
        kind="message",
        payload=payload,
        subject=("task", world.card),
        card_watchers=watchers,
    )


def _unrelated(world: World) -> list[Callable[[], int]]:
    """Events that wake the reader under no rule: skipped, or woken for by a token the filter
    cannot rule out (a role or trust it does not hold, its own `held:`, a sibling's instance,
    an unknown form, a kind that wakes outside its audience, a notice without a hint)."""
    other, me = world.other.agent_id, world.principal
    return [
        lambda: _emit(world, "member other", [f"member:{other}"]),
        lambda: _emit(world, "instance other", [f"instance:{other}#ot01"]),
        lambda: _emit(world, "instance sibling", [f"instance:{me}#zz99"]),
        lambda: _emit(world, "role not held", ["role:tester"]),
        lambda: _emit(world, "trust not held", ["trust:admin"]),
        lambda: _update(world, "watchers without", [world.other.membership_id]),
        lambda: _emit(world, "held other", [f"held:{other}", f"member:{other}"]),
        lambda: _emit(world, "held self", [f"held:{me}", "all"]),
        lambda: _emit(world, "waiting other", [f"waiting:{other}"]),
        lambda: _emit(world, "runner", ["runner:rnr-zzzzzzzzzzzz"]),
        lambda: _emit(world, "restricted", ["restricted:set"], kind="restricted_changed"),
        lambda: _emit(world, "unknown form", ["zzz:1"]),
        lambda: _emit(world, "remote other", [f"member:{other}"], remote=True),
    ]


def _delivered(world: World) -> list[Callable[[], int]]:
    """Events that wake the reader: each must reach it, filtered or not."""
    me = world.principal
    return [
        lambda: _emit(world, "all", ["all"]),
        lambda: _emit(world, "member self", [f"member:{me}"]),
        lambda: _emit(world, "instance self", [f"instance:{me}#{world.reader.instance}"]),
        lambda: _emit(world, "role held", ["role:coder"]),
        lambda: _update(world, "watchers with", [world.reader.membership_id]),
        lambda: _emit(world, "remote self", [f"member:{me}"], remote=True),
    ]


def _labelled(world: World, got: Any) -> tuple[list[str], str]:
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["superseded"] is False
    cursor = body["cursor"]
    return [world.labels.get(e["seq"], str(e["seq"])) for e in body["items"]], world.labels.get(
        cursor, str(cursor)
    )


def _drain(world: World, client: Any, cursor: int) -> tuple[list[str], str, int]:
    """Every item the client gets from `cursor` on, polling again as the CLI does, and the last
    cursor: the polls' split may differ with timing, what is delivered may not."""
    items: list[str] = []
    for _ in range(40):
        got = world.get(client, f"after={cursor}&wait=1")
        labels, _ = _labelled(world, got)
        cursor = got.json()["cursor"]
        if not labels:
            return items, world.labels.get(cursor, str(cursor)), cursor
        items += labels
    raise AssertionError("the drain never ended")


def _latest(world: World, client: Any) -> int:
    got = world.get(client, "after=latest")
    assert got.status_code == 200, got.text
    cursor: int = got.json()["cursor"]
    world.labels[cursor] = "start"
    return cursor


@dataclass
class Outcome:
    held: tuple[list[str], str]  # the held wait's own answer
    delivered: tuple[list[str], str]  # over the held wait and every poll after it
    skips: int  # what the waiter skipped (`Waiter.skips`); 0 for the oracle
    cursor: int = 0  # the last cursor, as a number


def _run(
    world: World,
    make_client: ClientFactory,
    pool: ThreadPoolExecutor,
    during: Callable[[], None],
    wait: int = 2,
    after_held: Callable[[], None] | None = None,
) -> Outcome:
    client = make_client()
    after = _latest(world, client)
    entered: list[longpoll.Waiter] = []
    hooked = "enter" in vars(longpoll.registry)
    enter = longpoll.registry.enter  # the test's own hook on it, if any, stays inside

    def entering(waiter: longpoll.Waiter) -> None:
        entered.append(waiter)
        enter(waiter)

    # `during` starts after the wait's first read: what it changes is then seen by later passes
    # only, in both runs alike, not by a first read that a slow start let come after it.
    first_read = threading.Event()
    read_up_to = longpoll.Waiter.read_up_to

    def reading(self: longpoll.Waiter, examined: int) -> None:
        read_up_to(self, examined)
        first_read.set()

    longpoll.registry.enter = entering  # type: ignore[method-assign]
    longpoll.Waiter.read_up_to = reading  # type: ignore[method-assign]
    try:
        held = pool.submit(world.get, make_client(), f"after={after}&wait={wait}")
        deadline = time.monotonic() + 10
        while not (entered and first_read.is_set()) and not held.done():
            assert time.monotonic() < deadline, "the wait never read"
            time.sleep(0.01)
        during()
        got = held.result(timeout=60)
    finally:
        longpoll.Waiter.read_up_to = read_up_to  # type: ignore[method-assign]
        if hooked:
            longpoll.registry.enter = enter  # type: ignore[method-assign]
        else:
            del longpoll.registry.enter
    if after_held is not None:
        after_held()
    first = _labelled(world, got)
    items, last, cursor = _drain(world, client, got.json()["cursor"])
    return Outcome(first, (first[0] + items, last), entered[0].skips, cursor)


def _both(
    monkeypatch: pytest.MonkeyPatch, scenario: Callable[[str], Outcome]
) -> tuple[Outcome, Outcome]:
    """The scenario as the oracle (every event wakes), then filtered."""
    with monkeypatch.context() as patched:
        patched.setattr(longpoll, "could_concern", lambda *_: True)
        oracle = scenario(ORACLE)
    filtered = scenario(FILTERED)
    assert oracle.skips == 0
    return oracle, filtered


def _all(steps: list[Callable[[], int]]) -> Callable[[], None]:
    def run() -> None:
        for step in steps:
            step()

    return run


# --- (a) the oracle: the same items and cursor ----------------------------------------------


def test_a_held_wait_delivers_what_the_oracle_delivers_for_every_kind_of_audience(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two waits: one while only unrelated events come (it answers at its deadline, the cursor
    past them all), one while everything comes (every delivering event reaches the client)."""

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)
        quiet = _run(world, make_client, pool, _all(_unrelated(world)))
        assert quiet.held == ([], "remote other"), (mode, quiet)  # the head, nothing woke
        mixed = _run(world, make_client, pool, _all(_unrelated(world) + _delivered(world)))
        return Outcome(
            quiet.held, (quiet.delivered[0] + mixed.delivered[0], mixed.delivered[1]), quiet.skips
        )

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held
    assert filtered.delivered == oracle.delivered
    assert oracle.delivered[0] == [
        "all",
        "member self",
        "instance self",
        "role held",
        "watchers with",
        "remote self",
    ]
    # Skipped: another member's and instance's tokens, another watcher list, another's held
    # and waiting tokens, another runner; nothing else.
    assert filtered.skips == 6, filtered


@pytest.mark.parametrize("case", ["participant", "not a participant", "bridge", "second instance"])
def test_an_all_in_a_group_chat_is_delivered_as_the_oracle_delivers_it(
    case: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`@all` (§8.6) reaches each participant through its own `member:` token, which the
    message's audience holds (`events.wakes`): a participant, the agent a bridge reads for and
    another instance of a participant are woken; an agent outside the chat may be skipped."""

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner, bridge=case == "bridge", sibling=case == "second instance")
        third = factory.agent(migrated, world.project_id, owner.id, "coder", instance="th03")
        inside = [world.other.agent_id, third.agent_id]
        if case != "not a participant":
            inside.append(world.principal)
        chat = create(owner, *inside)
        assert chat.status_code == 201, chat.text

        def during() -> None:
            sent = say(owner, chat.json()["id"], "@all the release is tagged")
            assert sent.status_code == 201, sent.text
            world.labels[sent.json()["seq"]] = "@all"

        return _run(world, make_client, pool, during)

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held
    assert filtered.delivered == oracle.delivered
    if case == "not a participant":
        assert oracle.held == ([], "@all") and filtered.skips == 1
    else:
        assert oracle.held == (["@all"], "@all") and filtered.skips == 0


# --- (b) races at each step of the loop, made certain by hooks ------------------------------


def _once(action: Callable[[], Any]) -> Callable[[], None]:
    """`action` at the first call only, in a thread the caller waits for: from the event loop's
    thread the write must not run in it, but must be committed when the hook returns."""
    fired: list[bool] = []

    def fire() -> None:
        if fired:
            return
        fired.append(True)
        done = threading.Thread(target=action)
        done.start()
        done.join()

    return fire


def _nth(wanted: int, action: Callable[[], None]) -> Callable[[int], None]:
    def at(n: int) -> None:
        if n == wanted:
            action()

    return at


def _hook(
    monkeypatch: pytest.MonkeyPatch,
    owner_of: Any,
    name: str,
    before: Callable[[int], None] | None = None,
    after: Callable[[int], None] | None = None,
) -> None:
    """Calls `before(n)` and `after(n)` around the n-th call of `owner_of.name`. `owner_of` is
    a class or a module, or one object (`longpoll.registry`), whose method is then patched on
    its class for that object alone, so nothing of it stays on the object."""
    real = getattr(owner_of, name)
    calls = [0]

    def hooked(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        if before is not None:
            before(calls[0])
        result = real(*args, **kwargs)
        if after is not None:
            after(calls[0])
        return result

    if isinstance(owner_of, (type, ModuleType)):
        monkeypatch.setattr(owner_of, name, hooked)
    else:
        patch_method_of(monkeypatch, owner_of, name, hooked)


def _final_reads(
    monkeypatch: pytest.MonkeyPatch, paused: threading.Event | None = None
) -> list[bool]:
    """One entry per end of a wait that reads once more: `Waiter.skipped_past` answered True, so
    `final_read` follows. Each entry says whether `paused` was set by then (True without one)."""
    found: list[bool] = []
    real = longpoll.Waiter.skipped_past

    def past(self: longpoll.Waiter, since: int) -> bool:
        kept = real(self, since)
        if kept:
            found.append(paused is None or paused.is_set())
        return kept

    monkeypatch.setattr(longpoll.Waiter, "skipped_past", past)
    return found


@pytest.mark.parametrize("what", ["unrelated", "for the reader"])
@pytest.mark.parametrize(
    "where",
    ["after the read", "after the clear", "before the copy", "after the copy", "before the enter"],
)
def test_an_event_at_each_step_of_the_loop_is_delivered_as_the_oracle_delivers_it(
    where: str,
    what: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the read and before the clear (`Waiter.read_up_to` runs between them); after the
    clear (`Waiter.saturated_now` is asked right after it); in the look's thread before the copy
    of the skipped set (`Waiter.skipped_now` is the copy); after the copy and before the look's
    statement; and a notice before the waiter is registered at all."""

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)
        audience = [f"member:{world.other.agent_id}" if what == "unrelated" else "all"]
        fire = _once(lambda: _emit(world, "raced", audience))
        with monkeypatch.context() as patched:
            if where == "after the read":
                _hook(patched, longpoll.Waiter, "read_up_to", after=_nth(1, fire))
            elif where == "after the clear":
                _hook(patched, longpoll.Waiter, "saturated_now", before=_nth(1, fire))
            elif where == "before the copy":
                _hook(patched, longpoll.Waiter, "skipped_now", before=_nth(1, fire))
            elif where == "after the copy":
                _hook(patched, longpoll.Waiter, "skipped_now", after=_nth(1, fire))
            else:
                _hook(patched, longpoll.registry, "enter", before=_nth(1, fire))
            # The deadline counts from before the first read: 3 s leave a loaded runner time for
            # the raced event's pass before it, as `wait=1` did not (tsk-hb2gjcxa25x3).
            return _run(world, make_client, pool, lambda: None, wait=3)

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held
    assert filtered.delivered == oracle.delivered
    if what == "unrelated":
        assert oracle.held == ([], "raced")  # the cursor past it at the deadline
    else:
        assert oracle.delivered[0] == ["raced"]
    if what == "unrelated" and where != "before the enter":
        assert filtered.skips == 1


@pytest.mark.parametrize("when", ["just before it", "during it", "unordered"])
def test_an_event_racing_the_final_read_is_delivered_as_the_oracle_delivers_it(
    when: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wait skipped an event, so it reads once at its deadline; an event for the reader
    comes just before that read (committed when it starts), during it (on SQLite its commit
    waits for the read's lock), or from a thread nobody waits for. The oracle reads no final
    time: there the event comes with the deadline, and the next poll gets it."""
    finals: dict[str, tuple[int, int, list[str]]] = {}

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)
        skipped = _once(lambda: _emit(world, "skipped", [f"member:{world.other.agent_id}"]))
        fired: list[str] = []  # where the race fired: inside the held wait or after it
        ended: list[bool] = []  # the held wait has answered: a read now is a poll's
        unwaited: list[threading.Thread] = []

        def raced() -> None:
            _emit(world, "raced", [f"member:{world.principal}"])

        def race() -> None:
            if fired:
                return
            fired.append("after the wait" if ended else "in the wait")
            if when == "just before it":
                _once(raced)()
            else:
                unwaited.append(threading.Thread(target=raced))
                unwaited[0].start()

        def after_held() -> None:
            ended.append(True)
            race()

        with monkeypatch.context() as patched:
            _hook(patched, longpoll.Waiter, "read_up_to", after=_nth(1, skipped))
            if when != "during it":
                _hook(patched, longpoll.Waiter, "skipped_past", before=lambda _n: race())
            armed = _final_reads(patched)
            entered: list[bool] = []  # full reads of the held wait after a true predicate

            def in_the_final_read(_n: int) -> None:
                # The final read itself (`read(True, since)` in `final_read`), not only the
                # predicate before it: a route that answered there without the read would
                # still deliver the event, in the drain (review seq 266648).
                if armed and not ended:
                    entered.append(True)
                    if when == "during it":
                        race()

            _hook(patched, events, "read_waking", before=in_the_final_read)
            # Where no final read comes (the oracle's), the event comes with the deadline. It
            # counts from before the first read: with `wait=1` a first read 1.1 s late ended the
            # wait before the skip, and the test passed without a final read (tsk-3rx20zxajqg7).
            outcome = _run(world, make_client, pool, lambda: None, wait=3, after_held=after_held)
        finals[mode] = (len(armed), len(entered), fired)
        for thread in unwaited:  # the wait did not wait for it; the check here does
            thread.join(timeout=10)
            assert not thread.is_alive(), "the racing event was never committed"
        if "raced" not in outcome.delivered[0]:  # it came after the drain had ended
            items, last, cursor = _drain(world, make_client(), outcome.cursor)
            outcome.delivered = (outcome.delivered[0] + items, last)
        return outcome

    oracle, filtered = _both(monkeypatch, scenario)
    assert oracle.delivered == filtered.delivered == (["raced"], "raced")
    assert filtered.skips == 1
    # What the test is about: the filtered wait's deadline found the skip and read once more,
    # with the event raced in the wait, before that read or during it; the oracle's did not
    # read again. A wait that ended before the skip would pass the rest unraced, and one that
    # skipped the read would race only after it, its event delivered by the drain.
    assert finals[FILTERED] == (1, 1, ["in the wait"]), finals
    assert finals[ORACLE][:2] == (0, 0), finals


# --- every empty answer after a skip: the shutdown, the deadline after a wake of all --------


@pytest.mark.parametrize("exit_by", ["shutdown", "wake of all, then the deadline"])
def test_an_empty_answer_after_a_skipped_event_has_the_oracles_cursor(
    exit_by: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Past its first read, one event for another member commits (skipped), then the process
    stops (`begin_shutdown`: `stopping` and a wake of every waiter), or every waiter is woken
    as after the listener's reconnect (`wake_all` with a spread) and the wait ends at its
    deadline. The answer is empty, and its cursor is past the event, as the oracle's is
    (review A, seq 257197)."""

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)

        def during() -> None:
            _emit(world, "skipped", [f"member:{world.other.agent_id}"])
            time.sleep(0.2)  # the oracle's wake has read meanwhile; nothing else moves
            if exit_by == "shutdown":
                longpoll.begin_shutdown()
            else:
                longpoll.registry.wake_all(spread=0.1)

        try:
            return _run(
                world,
                make_client,
                pool,
                during,
                # The deadline still ends the wait after the wake of all, but counts from before
                # the first read: 3 s leave a loaded runner time for `during` (tsk-hb2gjcxa25x3).
                wait=20 if exit_by == "shutdown" else 3,
                after_held=longpoll.stopping.clear,
            )
        finally:
            longpoll.stopping.clear()

    oracle, filtered = _both(monkeypatch, scenario)
    assert oracle.held == filtered.held == ([], "skipped")
    assert filtered.delivered == oracle.delivered
    assert filtered.skips == 1


def test_review_shutdown_cursor(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review A's deterministic case (seq 257237), as written: an unrelated event, then
    `stopping` and a wake of all at once, with the real two-second fallback."""

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)

        def stopping() -> None:
            _unrelated(world)[0]()
            longpoll.stopping.set()
            longpoll.registry.wake_all()

        try:
            return _run(
                world, make_client, pool, stopping, wait=12, after_held=longpoll.stopping.clear
            )
        finally:
            longpoll.stopping.clear()

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held


@pytest.mark.parametrize(
    ("stopping", "superseded"), [(True, False), (False, False), (False, True), (True, True)]
)
def test_a_final_read_that_fails(
    stopping: bool,
    superseded: bool,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    unpaced: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The final read raises (review A3115). The rule: a supersession during the read wins,
    as after every read of the wait (the CLI exits 6 on it); else, while the process stops
    (a database closing under it), the answer is the cursor a pass examined, the one before
    the skipped event; at any other time the failure is the call's, the 500 `internal` of
    any unexpected failure (docs/api.md §1.3)."""
    from maity_hub.errors import ERROR_HEADER

    world = _world(migrated, owner)
    paused = threading.Event()
    waiters: list[longpoll.Waiter] = []
    tried: list[bool] = []  # one entry per final read, failed here

    def failing(_n: int) -> None:
        if armed:
            tried.append(True)
            if superseded:
                longpoll.registry.supersede(waiters[0])  # while the read is in flight
            raise RuntimeError("the pool is closing")

    def pausing(_n: int) -> None:
        paused.set()

    with monkeypatch.context() as patched:
        # Armed only where the end of the wait found the skip, so the final read follows; a
        # hook after every `skipped_past` armed with no final read to come, and the stopping
        # case, whose answer is the same cursor without one, passed (review P3-3 of #2398).
        armed = _final_reads(patched, paused)
        _hook(patched, events, "read_waking", before=failing)
        # The first pass's pause takes its length from `wakeups.fallback`, after the pass's
        # deadline and `stopping` check. Set once its read returned, as before, a slow loop let
        # that check see the shutdown: an empty answer with no look, so no final read
        # (tsk-hb2gjcxa25x3). The deadline counts from before the first read, hence 3 s.
        _hook(patched, wakeups, "fallback", after=pausing)
        try:
            client = make_client()
            after = _latest(world, client)
            wait = 20 if stopping else 3
            held = pool.submit(world.get, make_client(), f"after={after}&wait={wait}")
            waiters.append(_until_waiting(world.reader.credential_id))
            assert paused.wait(timeout=10)  # the first pass checked and pauses
            _emit(world, "skipped", [f"member:{world.other.agent_id}"])
            if stopping:
                longpoll.begin_shutdown()
            got = held.result(timeout=30)
        finally:
            longpoll.stopping.clear()
    # The end of the wait, after the first pass's pause, found the skip, and the one final
    # read ran.
    assert (armed, tried) == ([True], [True])
    if superseded:
        assert got.status_code == 200, got.text
        assert got.json()["superseded"] is True and got.json()["cursor"] == after
    elif stopping:
        assert got.status_code == 200, got.text
        assert (got.json()["items"], got.json()["cursor"], got.json()["superseded"]) == (
            [],
            after,
            False,
        )
    else:
        assert got.status_code == 500, got.text
        assert got.headers[ERROR_HEADER] == "internal"


def test_a_final_read_that_finds_the_reader_gone_answers_as_the_loop_does(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    unpaced: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The final read finds the agent isolated (None) and the wait was superseded during it:
    as after the loop's own read, the reader gone answers first, `since` and not superseded
    (review lead, seq 257392), what a read on every wake would have answered."""
    world = _world(migrated, owner)
    paused = threading.Event()
    waiters: list[longpoll.Waiter] = []
    real_isolated = events.is_isolated

    def isolated(membership: Any) -> bool:
        if armed:
            longpoll.registry.supersede(waiters[0])  # during the final read
            return True
        return real_isolated(membership)

    def pausing(_n: int) -> None:
        paused.set()

    with monkeypatch.context() as patched:
        armed = _final_reads(patched, paused)  # only where the final read follows
        # As in `test_a_final_read_that_fails`: the event once the first pass checked its
        # deadline and pauses, not once its read returned, and a deadline that counts from
        # before that read of 3 s. With `wait=1` a first read 1.1 s late ended the wait before
        # the skip, with no final read (tsk-3rx20zxajqg7).
        _hook(patched, wakeups, "fallback", after=pausing)
        patched.setattr(events, "is_isolated", isolated)
        client = make_client()
        after = _latest(world, client)
        held = pool.submit(world.get, make_client(), f"after={after}&wait=3")
        waiters.append(_until_waiting(world.reader.credential_id))
        assert paused.wait(timeout=10)  # the first pass checked and pauses
        _emit(world, "skipped", [f"member:{world.other.agent_id}"])
        got = held.result(timeout=30)
    assert armed == [True] and waiters[0].superseded  # superseded by the final read alone
    assert got.status_code == 200, got.text
    assert (got.json()["items"], got.json()["cursor"], got.json()["superseded"]) == (
        [],
        after,
        False,
    )


def test_a_skip_a_later_full_read_covered_costs_no_final_read(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    unpaced: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
    reads: list[int],
) -> None:
    """A skipped event, then one of an unknown form, which wakes and reads in full past both:
    nothing is left out at the deadline, so the wait answers without another read (review
    Google 257226), with the oracle's cursor. No timed pass: one between the skipped event's
    commit and its skip would read in full, a read more (`unpaced`)."""
    counts: dict[str, int] = {}

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)

        def during() -> None:
            reads.clear()
            _emit(world, "skipped", [f"member:{world.other.agent_id}"])
            _emit(world, "unknown form", ["zzz:1"])

        # The deadline counts from before the first read, `during` runs after it: with `wait=1`
        # a first read 1.1 s late ended the wait before both events (tsk-3rx20zxajqg7).
        outcome = _run(world, make_client, pool, during, wait=3)
        counts[mode] = len(reads) - 1  # the drain's own read
        return outcome

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held == ([], "unknown form")
    assert filtered.skips == 1
    assert counts[FILTERED] == 1, counts  # the read the unknown form woke; no final one


def test_a_human_waiter_skips_a_watcher_list_without_it_and_wakes_on_its_own(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A human's identity names its membership row, the id `event_watcher` lists (§6.4): an
    `update` on a card it does not watch is skipped, one it watches is delivered, as on the
    oracle."""
    from sqlalchemy import select

    with migrated.connect() as conn:
        mine = int(
            conn.execute(
                select(t.membership.c.id).where(t.membership.c.human_id == owner.id)
            ).scalar_one()
        )

    def scenario(mode: str) -> list[str]:
        world = _world(migrated, owner)
        after = owner.get(f"{PROJECT}/events?after=latest").json()["cursor"]
        world.labels[after] = "start"
        held = pool.submit(owner.get, f"{PROJECT}/events?after={after}&wait=2")
        _until_waiting("session:")
        time.sleep(0.2)  # past the first read
        _update(world, "not watched", [world.other.membership_id])
        _update(world, "watched", [mine])
        got = held.result(timeout=30)
        return _labelled(world, got)[0]

    with monkeypatch.context() as patched:
        patched.setattr(longpoll, "could_concern", lambda *_: True)
        oracle = scenario(ORACLE)
    skipped: list[int] = []
    real_skip = longpoll.Waiter.skip

    def counting(self: longpoll.Waiter, seq: int) -> None:
        skipped.append(seq)
        real_skip(self, seq)

    with monkeypatch.context() as patched:
        patched.setattr(longpoll.Waiter, "skip", counting)
        filtered = scenario(FILTERED)
    assert filtered == oracle == ["watched"]
    assert len(skipped) == 1  # the update on the card it does not watch


# --- (c) a role or trust changed during the wait, before any refresh -------------------------


@pytest.mark.parametrize(
    "case", ["granted", "revoked", "trust", "bridge granted", "second instance granted"]
)
def test_a_role_or_trust_changed_while_waiting_decides_at_once(
    case: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row changes and the event follows at once, no pass in between needed: a `role:` or
    `trust:` token always wakes, and the read takes the row as it is now."""
    revoked = case == "revoked"

    def scenario(mode: str) -> Outcome:
        world = _world(
            migrated,
            owner,
            "reviewer" if revoked else "coder",
            bridge=case.startswith("bridge"),
            sibling=case.startswith("second"),
        )
        member = world.member_id

        def during() -> None:
            if case == "trust":
                _set_member(migrated, member, trust="admin")
                _emit(world, "changed", ["trust:admin"])
            elif revoked:
                _set_member(migrated, member, role="coder", role_base="coder")
                _emit(world, "changed", ["role:reviewer"])
            else:
                _set_member(migrated, member, role="reviewer", role_base="reviewer")
                _emit(world, "changed", ["role:reviewer"])

        return _run(world, make_client, pool, during)

    oracle, filtered = _both(monkeypatch, scenario)
    assert filtered.held == oracle.held
    assert filtered.delivered == oracle.delivered
    assert oracle.held == (([], "changed") if revoked else (["changed"], "changed"))


# --- (d) a burst past the bound: a forced read, at most 64 binds -----------------------------


@dataclass
class Look:
    """One look as executed: how many seqs its `NOT IN` bound (0 without one), read from the
    execution's own parameters, not from the statement's text, the look's `since`, and the
    statement, for the message of a failing assertion."""

    binds: int
    since: Any
    statement: str


def _looks(engine: Engine) -> tuple[Callable[[], None], list[Look]]:
    """Every look the engine executes (`_is_look`). The size is the length of the expanding
    parameter's value in the execution's compiled parameters, on any dialect and driver."""
    found: list[Look] = []

    def heard(
        _conn: Any, _cursor: Any, statement: str, _parameters: Any, context: Any, *_: Any
    ) -> None:
        if not _is_look(statement):
            return
        compiled = getattr(context, "compiled", None)
        values = (getattr(context, "compiled_parameters", None) or [{}])[0]
        binds, since = 0, None
        names = getattr(compiled, "bind_names", {}) if compiled is not None else {}
        for bind, name in names.items():
            if bind.expanding:
                # The list itself, or, once expanded for the cursor, `<name>_1` … `<name>_n`.
                value = values.get(name)
                if isinstance(value, (list, tuple)):
                    binds += len(value)
                else:
                    binds += sum(
                        1
                        for key in values
                        if key.startswith(f"{name}_") and key[len(name) + 1 :].isdigit()
                    )
            elif bind.effective_value is not None and name.startswith("seq_"):
                since = values.get(name, bind.effective_value)  # the look's `seq > since`
        found.append(Look(binds, since, statement))

    event.listen(engine, "before_cursor_execute", heard)
    return (lambda: event.remove(engine, "before_cursor_execute", heard)), found


@pytest.mark.parametrize("dialect", ["sqlite", "mysql", "postgresql"])
def test_the_look_renders_one_bind_per_left_out_seq_on_every_dialect(dialect: str) -> None:
    """The look's shape compiled for each engine (MariaDB is SQLAlchemy's `mysql` dialect):
    `NOT IN (…)` with one placeholder per seq left out, as the expanding parameter becomes at
    execution (`render_postcompile`)."""
    from importlib import import_module

    from sqlalchemy import func, select

    found = import_module(f"sqlalchemy.dialects.{dialect}").dialect()
    head = (
        select(func.max(t.event.c.seq))
        .where(t.event.c.project_id == "p", t.event.c.seq > 1, t.event.c.seq.not_in([2, 3, 4]))
        .scalar_subquery()
    )
    statement = select(t.membership.c.id, head.label("head")).where(t.membership.c.id == 1)
    text = str(statement.compile(dialect=found, compile_kwargs={"render_postcompile": True}))
    assert _is_look(text)
    # Up to the list's own closing bracket: a named placeholder, `%(seq_2_1)s` on PostgreSQL,
    # holds brackets of its own, which a parse up to the first `)` would take for the end.
    start = end = text.index("NOT IN (") + len("NOT IN (")
    depth = 1
    while depth:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    assert text[start : end - 1].count(",") == 2, text


def test_a_burst_past_the_bound_forces_a_read_and_binds_at_most_64(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    fast: None,
    pool: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The burst comes while the loop stands just after its clear on its second pass, before
    it asks for the saturation: every notice of it is heard before that pass goes on, so 64
    are kept, the 65th saturates and wakes, the rest are not kept. A smaller burst later (at
    the fourth pass) shows the look leaving them out again."""
    burst, later = longpoll.SKIPPED_MAX + 16, 10
    # ("check", 0, saturated), ("copy", kept, saturated) and ("read", 0, False)
    steps: list[tuple[str, int, bool]] = []
    labels: dict[int, str] = {}  # the filtered run's, for the message below

    def scenario(mode: str) -> Outcome:
        world = _world(migrated, owner)
        other = world.other.agent_id

        def emitting(first: int, count: int) -> Callable[[], None]:
            def run() -> None:  # one transaction: announced one by one after its commit
                with events.transaction(migrated) as conn:
                    for n in range(first, first + count):
                        audience = [f"member:{other}"]
                        seq = events.emit(conn, world.project_id, "state_changed", audience, {})
                        world.labels[seq] = f"unrelated {n}"

            return _once(run)

        real_check = longpoll.Waiter.saturated_now
        real_copy, real_read = longpoll.Waiter.skipped_now, longpoll.Waiter.read_up_to
        checks = [0]

        def checked(self: longpoll.Waiter) -> bool:
            checks[0] += 1  # the first is the second pass's: the first pass reads unasked
            if checks[0] == 1:
                emitting(0, burst)()
            if checks[0] == 3:
                emitting(burst, later)()
            found = real_check(self)
            if mode == FILTERED:
                steps.append(("check", 0, found))
            return found

        def copied(self: longpoll.Waiter) -> tuple[frozenset[int], bool]:
            found = real_copy(self)
            if mode == FILTERED:
                steps.append(("copy", len(found[0]), found[1]))
            return found

        def read_up_to(self: longpoll.Waiter, examined: int) -> None:
            if mode == FILTERED:
                steps.append(("read", 0, False))
            real_read(self, examined)

        if mode == FILTERED:
            labels.update(world.labels)  # the same dict's entries, seen again at the end
            world.labels = labels
        with monkeypatch.context() as patched:
            patched.setattr(longpoll.Waiter, "saturated_now", checked)
            patched.setattr(longpoll.Waiter, "skipped_now", copied)
            patched.setattr(longpoll.Waiter, "read_up_to", read_up_to)
            return _run(world, make_client, pool, lambda: None, wait=3)

    unhook, looks = _looks(migrated)
    try:
        oracle, filtered = _both(monkeypatch, scenario)
    finally:
        unhook()
    last = f"unrelated {burst + later - 1}"
    assert filtered.held == oracle.held == ([], last)
    assert filtered.delivered == oracle.delivered
    assert filtered.skips == burst + later
    saturated_at = steps.index(("check", 0, True))
    assert steps[saturated_at + 1] == ("read", 0, False), steps  # the forced full read
    assert ("copy", later, False) in steps[saturated_at:], steps
    assert max(kept for _, kept, _ in steps) <= longpoll.SKIPPED_MAX
    sizes = [look.binds for look in looks]
    assert sizes and max(sizes) <= longpoll.SKIPPED_MAX, sizes
    # The look left the later burst out, one bind each. On a failure, every look's binds and
    # `since` beside the later burst's seqs tell a look that bound nothing (the code) from
    # one this probe could not read.
    seqs = sorted(seq for seq, name in labels.items() if name.startswith("unrelated "))[-later:]
    assert later in sizes, (
        seqs,
        [(look.binds, look.since) for look in looks],
        next((look.statement for look in looks if "NOT IN" in look.statement.upper()), None),
    )


# --- (e) the cost: N unrelated events, a bounded number of reads -----------------------------


N_UNRELATED = 30


def test_unrelated_events_during_a_held_wait_cost_no_read_each(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    pool: ThreadPoolExecutor,
    reads: list[int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Counting every statement the wait sends (not the writer's, not SQLite's `BEGIN IMMEDIATE`,
    not the `long_poll` row): its first read, its looks, and one read at the deadline; no read
    per event, and none forced, as 30 stay below the bound. On main each event costs a read.
    Uses nothing new of the hub, so it runs on main as it is (red there).

    Each event gets one pass of its own, after it is committed and announced: the fallback is
    set past the wait, and the test wakes the waiter itself once the event is in, then waits
    for that pass's look to have run. With a timed fallback a pass could look between an
    event's commit and its announcement, see it committed and not yet skipped, and read in
    full, correctly (a pass that cannot tell reads): PostgreSQL's wider gap there made a third
    read on main (tsk-pekzwky49pa8, `AssertionError: (3, 54, 104)`)."""
    monkeypatch.setattr(events_route, "FALLBACK_SECONDS", 60)
    project_id = _project(migrated)
    reader = factory.agent(migrated, project_id, owner.id, "coder", instance="qt01")
    other = factory.agent(migrated, project_id, owner.id, "coder", instance="ot01")
    client = make_client()
    after = _get(client, reader, f"{PROJECT}/events?after=latest").json()["cursor"]
    writer = threading.get_ident()
    seen: list[str] = []
    looked: list[int] = []  # one entry per look that has run (`after_cursor_execute`)

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if threading.get_ident() == writer:
            return
        if statement != "BEGIN IMMEDIATE" and "long_poll" not in statement:
            seen.append(statement)

    def ran(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if threading.get_ident() != writer and _is_look(statement):
            looked.append(1)

    def until(done: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + 10
        while not done():
            assert time.monotonic() < deadline, what
            time.sleep(0.005)

    event.listen(migrated, "before_cursor_execute", heard)
    event.listen(migrated, "after_cursor_execute", ran)
    try:
        held = pool.submit(_get, make_client(), reader, f"{PROJECT}/events?after={after}&wait=5")
        waiter = _until_waiting(reader.credential_id)
        until(lambda: bool(reads), "the wait's first read never came")
        reads.clear()
        for _ in range(N_UNRELATED):
            with events.transaction(migrated) as conn:
                last = events.emit(
                    conn, project_id, "state_changed", [f"member:{other.agent_id}"], {}
                )
            wanted = len(looked) + 1
            waiter.wake()  # the pass a fallback would make, now that the event is announced
            until(lambda: len(looked) >= wanted, "the woken pass never looked")  # noqa: B023
        got = held.result(timeout=30)
    finally:
        event.remove(migrated, "after_cursor_execute", ran)
        event.remove(migrated, "before_cursor_execute", heard)
    assert got.status_code == 200, got.text
    assert (got.json()["items"], got.json()["cursor"]) == ([], last)
    looks = sum(map(_is_look, seen))
    with capsys.disabled():
        print(
            f"\n[wake-skip] N={N_UNRELATED}: statements={len(seen)} looks={looks} "
            f"reads={len(reads)}"
        )
    # No read per event: only the deadline's, as the last pass's look left skipped events out.
    assert len(reads) == 1 + N_UNRELATED // 64, (len(reads), looks, len(seen))


# --- (f) what stays as it was ----------------------------------------------------------------


def _me() -> longpoll.Identity:
    """Built when called, not at import: (e) above also runs against main, which has neither."""
    return longpoll.Identity(membership_id=7, principal="agt-me", instance="qt01")


def _skippable() -> events.WakeHint:
    return events.WakeHint(frozenset({"member:agt-other"}), frozenset(), False)


def _woken(waiter_of: Callable[[asyncio.AbstractEventLoop], longpoll.Waiter], *notices: Any) -> Any:
    """Registers a waiter, sends `notices` to the registry from another thread, and tells
    whether the waiter was woken, with the waiter."""

    async def waiting() -> tuple[bool, longpoll.Waiter]:
        loop = asyncio.get_running_loop()
        registry = longpoll.Registry()
        waiter = waiter_of(loop)
        registry.enter(waiter)

        def send() -> None:
            for notice in notices:
                registry.notify(*notice)

        sender = threading.Thread(target=send)
        sender.start()
        sender.join()
        try:
            await asyncio.wait_for(waiter.event.wait(), timeout=0.3)
        except TimeoutError:
            return False, waiter
        return True, waiter

    return asyncio.run(waiting())


def _events_waiter(loop: asyncio.AbstractEventLoop) -> longpoll.Waiter:
    return longpoll.Waiter(
        key="k", project_id="p", session_id=None, loop=loop, membership_id=7, identity=_me()
    )


def test_an_unrelated_in_process_event_is_skipped_and_recorded() -> None:
    woken, waiter = _woken(_events_waiter, ("p", 11, _skippable()))
    assert not woken and waiter.skipped_now() == (frozenset({11}), False) and waiter.skips == 1


def test_a_notice_without_a_hint_wakes_as_before() -> None:
    """Another replica's event (`notify_from_elsewhere`) names only the project and seq."""
    woken, waiter = _woken(_events_waiter, ("p", 11))
    assert woken and waiter.skips == 0


@pytest.mark.parametrize("kind", ["bell", "runner", "no identity"])
def test_waiters_that_are_no_held_events_wait_wake_as_before(kind: str) -> None:
    """A bell's or device's waiter and a runner's read several projects (`project_ids`); a
    waiter without an identity is none of this route's. Each wakes on every notice."""

    def waiter_of(loop: asyncio.AbstractEventLoop) -> longpoll.Waiter:
        if kind == "no identity":
            return longpoll.Waiter(key="k", project_id="p", session_id=None, loop=loop)
        return longpoll.Waiter(
            key="k",
            project_id=None,
            session_id=None,
            loop=loop,
            project_ids=frozenset({"p"}),
            identity=longpoll.Identity(None, "agt-me", runner_id="rnr-1"),
        )

    woken, waiter = _woken(waiter_of, ("p", 11, _skippable()))
    assert woken and waiter.skips == 0


def test_the_skipped_set_saturates_past_the_bound_and_wakes() -> None:
    notices = [("p", n, _skippable()) for n in range(1, longpoll.SKIPPED_MAX + 1)]
    woken, waiter = _woken(_events_waiter, *notices)
    assert not woken and len(waiter.skipped_now()[0]) == longpoll.SKIPPED_MAX
    woken, waiter = _woken(_events_waiter, *notices, ("p", 999, _skippable()))
    skipped, saturated = waiter.skipped_now()
    assert woken and saturated and len(skipped) == longpoll.SKIPPED_MAX and 999 not in skipped
    waiter.read_up_to(longpoll.SKIPPED_MAX // 2)
    skipped, saturated = waiter.skipped_now()
    assert not saturated and skipped == frozenset(
        range(longpoll.SKIPPED_MAX // 2 + 1, longpoll.SKIPPED_MAX + 1)
    )


def test_a_full_read_past_a_skip_leaves_nothing_for_a_final_read() -> None:
    woken, waiter = _woken(_events_waiter, ("p", 5, _skippable()), ("p", 12, _skippable()))
    assert not woken and waiter.skipped_past(4) and waiter.skipped_past(11)
    waiter.read_up_to(10)
    assert waiter.skipped_past(10) and not waiter.skipped_past(12)
    waiter.read_up_to(12)
    assert not waiter.skipped_past(0) and waiter.skips == 2  # the count stays for the wait


def test_supersede_end_and_wake_all_still_wake_a_waiter_that_skipped() -> None:
    async def waiting() -> list[bool]:
        loop = asyncio.get_running_loop()
        registry = longpoll.Registry()
        found = []
        for how in ("supersede", "end", "wake_all"):
            waiter = _events_waiter(loop)
            registry.enter(waiter)
            registry.notify("p", 3, _skippable())
            assert waiter.skips == 1
            if how == "supersede":
                registry.supersede(waiter)
            elif how == "end":
                registry.end(7)
            else:
                registry.wake_all()
            await asyncio.wait_for(waiter.event.wait(), timeout=2)
            found.append(waiter.superseded or waiter.ended or how == "wake_all")
            registry.leave(waiter)
        return found

    assert asyncio.run(waiting()) == [True, True, True]


def test_the_notifier_hands_the_hint_only_to_a_hinted_listener() -> None:
    plain: list[tuple[Any, ...]] = []
    hinted: list[tuple[Any, ...]] = []
    stop_plain = events.notifier.subscribe(lambda p, s: plain.append((p, s)))
    stop_hinted = events.notifier.subscribe(lambda p, s, h: hinted.append((p, s, h)), hinted=True)
    try:
        events.notifier.notify("prj-hint", 1, _skippable())
        events.notifier.notify("prj-hint", 2)
        events.notifier.notify_from_elsewhere("prj-hint", 3)
    finally:
        stop_plain()
        stop_hinted()
    assert [n for n in plain if n[0] == "prj-hint"] == [
        ("prj-hint", 1),
        ("prj-hint", 2),
        ("prj-hint", 3),
    ]
    assert [n for n in hinted if n[0] == "prj-hint"] == [
        ("prj-hint", 1, _skippable()),
        ("prj-hint", 2, None),
        ("prj-hint", 3, None),
    ]


def test_emit_announces_its_audience_and_watchers_after_the_commit(
    owner: flow.Human, migrated: Engine
) -> None:
    world = _world(migrated, owner)
    heard: list[tuple[Any, ...]] = []
    stop = events.notifier.subscribe(lambda p, s, h: heard.append((p, s, h)), hinted=True)
    try:
        seq = _update(world, "update", [world.reader.membership_id])
        merged = _emit(world, "merged", [f"member:{world.other.agent_id}"], kind="task_merged")
    finally:
        stop()
    hints = {s: h for p, s, h in heard if p == world.project_id}
    assert hints[seq] == events.WakeHint(
        frozenset({f"member:{world.other.agent_id}", f"watchers:{world.card}"}),
        frozenset({world.reader.membership_id}),
        False,
        bell=False,  # a card's update wakes no held bell (`notifications.bell_wake`)
    )
    assert hints[merged].always is True


# --- (g) every audience form the hub writes is judged ----------------------------------------


# Every audience token form `emit` and its helpers write (grep of the audience construction in
# hub/src, 2026-12-02): `all`; `member:` (everywhere); `instance:` (instances, handover,
# holder_stalled, chat_gate, jourfixe, requests, review_delivery); `role:` and `trust:`
# (scopes.tokens_of, project_roles, availability.coordinator_token, routes/events `to`);
# `watchers:` (events.emit); `held:` (chat_gate, ticker, requests); `waiting:` (group_chats);
# `runner:` (runners.audience); `restricted:` (restricted.CARD_TOKEN, SET_TOKEN).
ME, OTHER = "agt-me", "agt-other"
FORMS: list[tuple[str, bool]] = [
    ("all", True),
    (f"member:{ME}", True),
    (f"member:{OTHER}", False),
    (f"member:hum-{OTHER}", False),
    (f"instance:{ME}#qt01", True),
    (f"instance:{ME}#zz99", True),  # a sibling's: the team reads it, so it may concern
    (f"instance:{OTHER}#qt01", False),
    (f"instance:{ME}", True),  # no `#`: no form it knows
    ("role:coder", True),
    ("role:never-held", True),
    ("trust:admin", True),
    ("trust:owner", True),
    ("watchers:tsk-1", False),  # with the list below, which does not hold membership 7
    (f"held:{ME}", True),
    (f"held:{OTHER}", False),
    (f"waiting:{ME}", True),
    (f"waiting:{OTHER}", False),
    ("runner:rnr-other", False),
    ("restricted:tsk-1", True),
    ("restricted:set", True),
    ("zzz:1", True),
    ("public_page:x", True),
    ("nocolon", True),
    ("", True),
]


@pytest.mark.parametrize(("token", "concerns"), FORMS)
def test_every_audience_form_is_known_or_wakes(token: str, concerns: bool) -> None:
    hint = events.WakeHint(frozenset({token}), frozenset({8}), False)
    assert longpoll.could_concern(_me(), hint) is concerns


def test_an_all_in_a_group_chat_concerns_exactly_its_participants() -> None:
    """`@all` adds no token (§8.6): its message's audience is the chat's, `member:` for each
    participant and `waiting:` for a waiting agent (`group_chats.audience`), and `wakes` wakes
    through the reader's own `member:` token only. Its mention entry is payload, not audience."""

    def chat(*tokens: str) -> events.WakeHint:
        return events.WakeHint(frozenset(tokens), frozenset(), False)

    assert longpoll.could_concern(_me(), chat(f"member:{ME}", f"member:{OTHER}", "member:hum-x"))
    assert not longpoll.could_concern(_me(), chat(f"member:{OTHER}", "member:hum-x"))
    assert longpoll.could_concern(_me(), chat(f"waiting:{ME}", "member:hum-x"))  # not proven
    assert not longpoll.could_concern(_me(), chat(f"waiting:{OTHER}", "member:hum-x"))
    served = longpoll.Identity(9, "agt-served", served="agt-served")
    assert longpoll.could_concern(served, chat("member:agt-served", "member:hum-x"))
    assert "message" not in events.WAKES_OUTSIDE_AUDIENCE  # an `@all` wakes by its audience


def test_the_watchers_list_bridge_runner_and_always_rules() -> None:
    def hint(*tokens: str, watchers: frozenset[int] = frozenset(), always: bool = False) -> Any:
        return events.WakeHint(frozenset(tokens), watchers, always)

    concern = longpoll.could_concern
    assert concern(_me(), hint("watchers:tsk-1", watchers=frozenset({7})))
    assert concern(_me(), hint("watchers:tsk-1"))  # an empty list: not proven, wakes
    assert not concern(_me(), hint("watchers:tsk-1", watchers=frozenset({8})))
    no_membership = replace(_me(), membership_id=None)
    assert concern(no_membership, hint("watchers:tsk-1", watchers=frozenset({8})))
    bridge = longpoll.Identity(7, "agt-served", served="agt-served2")
    assert concern(bridge, hint("member:agt-served2"))
    assert concern(bridge, hint("instance:agt-served2#x"))
    assert not concern(bridge, hint("member:agt-other"))
    runner = replace(_me(), runner_id="rnr-mine")
    assert concern(runner, hint("runner:rnr-mine"))
    assert not concern(runner, hint("runner:rnr-other"))
    assert concern(_me(), hint("member:agt-other", always=True))
    assert concern(replace(_me(), principal=None), hint("member:agt-other"))
    assert not concern(_me(), hint())  # no token at all reaches nobody by audience
    assert concern(_me(), hint("member:agt-other", "all"))


def test_every_kind_that_wakes_outside_its_audience_is_always() -> None:
    """`events.wakes` wakes without a token of the reader for these kinds only: a restricted
    card change (private list), a merge (done authority's role), a forward (payload holder),
    a ticker item (payload reasons)."""
    assert {
        "restricted_changed",
        "task_merged",
        "request_forwarded",
        "ticker",
    } == events.WAKES_OUTSIDE_AUDIENCE
