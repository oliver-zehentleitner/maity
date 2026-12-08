"""Two long-polls of one key on one replica: exactly one of them ends as superseded
(docs/api.md §8.3, tsk-javm686g22kx).

A wait that reaches the hub later than a newer one of its key, because its announcement took
longer, must not end that newer wait as well: the later arrival or the later database start
wins, and one of the two keeps waiting. Only PostgreSQL announces waits, so only there can the
two orders differ; elsewhere these tests hold the in-process rule."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Engine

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
