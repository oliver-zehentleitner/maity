"""Two long-polls of one key on one replica: exactly one of them ends as superseded
(docs/api.md §8.3, tsk-javm686g22kx).

A wait that reaches the hub later than a newer one of its key, because its announcement took
longer, must not end that newer wait as well: the later arrival or the later database start
wins, and one of the two keeps waiting. Only PostgreSQL announces waits, so only there can the
two orders differ; elsewhere these tests hold the in-process rule."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from maity_hub import wakeups
from tests import flow
from tests.conftest import ClientFactory
from tests.test_device_codes import started
from tests.test_notifications import bell


@pytest.fixture
def human(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity")
    return human


def _the_first_announcement_comes_last(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first wait's announcement is held back until the second one's is through, so the
    first reads its start from the database clock after the second: the order of arrival and the
    order of the database starts differ, as they can when a pooled connection is slow."""
    through = threading.Event()
    lock = threading.Lock()
    calls = [0]
    original = wakeups._announce

    def announce(*args: Any, **kwargs: Any) -> None:
        with lock:
            calls[0] += 1
            mine = calls[0]
        if mine == 1:
            through.wait(timeout=10)
        try:
            original(*args, **kwargs)
        finally:
            if mine == 2:
                through.set()

    monkeypatch.setattr(wakeups, "_announce", announce)


def _two_waits(wait_of: Callable[[], dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The first wait, then 0.5 s later the second, both of one key: the answer of each."""
    answers: dict[str, dict[str, Any]] = {}
    errors: list[BaseException] = []

    def run(name: str) -> None:
        try:
            answers[name] = wait_of()
        except BaseException as error:  # noqa: BLE001  reported below
            errors.append(error)

    first = threading.Thread(target=run, args=("first",))
    second = threading.Thread(target=run, args=("second",))
    first.start()
    time.sleep(0.5)
    second.start()
    first.join(timeout=20)
    second.join(timeout=20)
    assert not first.is_alive() and not second.is_alive()
    assert errors == []
    assert set(answers) == {"first", "second"}
    return answers


def _superseded(answers: dict[str, dict[str, Any]]) -> dict[str, bool]:
    return {name: bool(answer.get("superseded")) for name, answer in answers.items()}


def _device_waits(desk: flow.Human) -> Callable[[], dict[str, Any]]:
    code = started(desk)
    return lambda: dict(desk.get(f"/auth/device-codes/{code['id']}?wait=3").json())


def _bell_waits(owner: flow.Human) -> Callable[[], dict[str, Any]]:
    start = bell(owner, limit=0)["next_after"]
    return lambda: bell(owner, after=start, wait=3)


def test_two_device_code_waits_of_one_key_leave_exactly_one_superseded(
    human: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    wait_of = _device_waits(human)
    _the_first_announcement_comes_last(monkeypatch)
    answers = _superseded(_two_waits(wait_of))
    assert sorted(answers.values()) == [False, True], answers


def test_two_bell_waits_of_one_session_leave_exactly_one_superseded(
    human: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    wait_of = _bell_waits(human)
    _the_first_announcement_comes_last(monkeypatch)
    answers = _superseded(_two_waits(wait_of))
    assert sorted(answers.values()) == [False, True], answers


def _no_announcements(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL announces each wait, and its start decides")


def test_without_announcements_the_later_device_code_wait_takes_over(
    human: flow.Human, migrated: Engine
) -> None:
    """One process and no database clock (SQLite, MariaDB): the later arrival stays, as
    before."""
    _no_announcements(migrated)
    answers = _superseded(_two_waits(_device_waits(human)))
    assert answers == {"first": True, "second": False}


def test_without_announcements_the_later_bell_wait_takes_over(
    human: flow.Human, migrated: Engine
) -> None:
    """One process and no database clock (SQLite, MariaDB): the later arrival stays, as
    before."""
    _no_announcements(migrated)
    answers = _superseded(_two_waits(_bell_waits(human)))
    assert answers == {"first": True, "second": False}


def _superseded_while_it_announces(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait's announcement returns with the wait already superseded, and nothing woke it: a
    newer wait of its key can do that in `Registry.enter`, when this wait reaches it after the
    newer one (`previous.started > waiter.started`). A loop that pauses before it looks at
    `superseded` then sleeps the fallback (2 s on PostgreSQL) or the poll."""
    original = wakeups.held

    async def held(*args: Any, **kwargs: Any) -> Any:
        hold = await original(*args, **kwargs)
        hold.waiter.superseded = True
        return hold

    monkeypatch.setattr(wakeups, "held", held)


async def _device_hold(engine: Engine) -> float:
    """One device-code long-poll whose code stays `waiting`, its duration."""
    from maity_hub.routes import device_codes

    began = time.monotonic()
    answer = await device_codes._hold(engine, lambda: {"status": "waiting"}, 6, "k")
    assert answer.get("superseded") is True, answer
    return time.monotonic() - began


def test_a_device_code_wait_superseded_before_its_first_pause_answers_at_once(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _superseded_while_it_announces(monkeypatch)
    took = asyncio.run(_device_hold(migrated))
    assert took < 0.15, f"the superseded wait took {took:.3f} s"


class _RouteClock:
    """`routes.device_codes.time` with an offset a test adds: the registration of a wait can
    take longer than its budget. Only the route's module sees it."""

    def __init__(self) -> None:
        self.offset = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self.offset

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)


@pytest.mark.parametrize("key", ["code:s", "pending:p"])
@pytest.mark.parametrize("registration_seconds", [0.0, 10.0])
def test_a_device_code_wait_superseded_during_its_registration_answers_superseded(
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    registration_seconds: float,
) -> None:
    """Superseded while it registered, also when the registration used up the whole budget of
    6 s: the answer is `superseded`, not the opening body of an ordinary timeout. The creator's
    wait (`code:`) and the pending cookie's (`pending:`) share the helper."""
    from maity_hub.routes import device_codes

    clock = _RouteClock()
    monkeypatch.setattr(device_codes, "time", clock)
    original = wakeups.held

    async def held(*args: Any, **kwargs: Any) -> Any:
        hold = await original(*args, **kwargs)
        hold.waiter.superseded = True
        clock.offset += registration_seconds
        return hold

    monkeypatch.setattr(wakeups, "held", held)

    async def run() -> dict[str, Any]:
        return await device_codes._hold(migrated, lambda: {"status": "waiting"}, 6, key)

    answer = asyncio.run(run())
    assert answer.get("superseded") is True, answer


@pytest.mark.parametrize("key", ["code:s", "pending:p"])
def test_a_device_code_wait_superseded_during_its_last_read_answers_superseded(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    """A newer wait of the key registers while this one reads the status, and the read finds the
    status unchanged after the budget of 6 s is up: the loop ends, and the answer is still
    `superseded`, not the opening body of an ordinary timeout. The creator's wait (`code:`) and
    the pending cookie's (`pending:`) share the helper."""
    from maity_hub.routes import device_codes

    clock = _RouteClock()
    monkeypatch.setattr(device_codes, "time", clock)
    holds: list[Any] = []
    original = wakeups.held

    async def held(*args: Any, **kwargs: Any) -> Any:
        hold = await original(*args, **kwargs)
        holds.append(hold)
        return hold

    monkeypatch.setattr(wakeups, "held", held)
    reads = [0]

    def read() -> dict[str, Any]:
        reads[0] += 1
        if reads[0] > 1:  # the read inside the loop: a replacement registers during it
            holds[0].waiter.superseded = True
            clock.offset += 10.0
        return {"status": "waiting"}

    async def run() -> dict[str, Any]:
        return await device_codes._hold(migrated, read, 6, key)

    answer = asyncio.run(run())
    assert reads[0] >= 2
    assert answer.get("superseded") is True, answer


def test_a_displaced_pending_wait_whose_sign_in_completed_answers_superseded_not_404(
    make_client: ClientFactory, human: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two pending-cookie long-polls of one device: the second displaces the first while the
    first sleeps in its pause. The sign-in then completes, which clears the pending hash, so a
    read by the first finds no row and would answer 404. The first is superseded and answers
    `superseded`, not 404. The first's pause is held until both have happened."""
    from tests.test_device_codes import phone, redeem

    code = started(human)
    device = phone(make_client)
    redeemed = redeem(device, code["code"])
    assert redeemed.status_code == 200, redeemed.text
    match = redeemed.json()["match_number"]
    approved = human.post(f"/auth/device-codes/{code['id']}/approve", {"number": match})
    assert approved.status_code == 200, approved.text

    in_pause = threading.Event()
    release = threading.Event()
    original = wakeups.Held.pause

    async def pause(self: Any, remaining: float) -> None:
        in_pause.set()
        await run_in_threadpool(release.wait, 15)
        await original(self, remaining)

    monkeypatch.setattr(wakeups.Held, "pause", pause)

    answers: dict[str, Any] = {}
    first = threading.Thread(
        target=lambda: answers.__setitem__("first", device.get("/api/v1/auth/device-login?wait=8"))
    )
    first.start()
    assert in_pause.wait(timeout=10)
    second = threading.Thread(
        target=lambda: answers.__setitem__("second", device.get("/api/v1/auth/device-login?wait=2"))
    )
    second.start()
    time.sleep(0.7)  # the second wait registers and displaces the first
    done = device.post("/api/v1/auth/device-login/complete")
    assert done.status_code == 200, done.text
    release.set()
    first.join(timeout=20)
    second.join(timeout=20)
    older = answers["first"]
    assert older.status_code == 200, older.text
    assert older.json().get("superseded") is True, older.json()
