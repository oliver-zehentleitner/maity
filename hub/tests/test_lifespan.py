"""The lifespan's background objects (`app.Background`): started in the order they always were,
stopped in `app.STOP_ORDER`, and a start that raises half-way stops what was started before it.
The order is pinned here as two written-out lists, not read from the app."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from maity_hub import app as hub_app
from maity_hub import (
    attachments,
    availability,
    commitment,
    forge_recheck,
    idempotency,
    images,
    invitations,
    listening,
    not_listening,
    not_listening_digest,
    org_invitations,
    probe,
    public_pages,
    public_snapshot,
    registration_accounts,
    reports,
    request_stats,
    takeovers,
    wakeups,
)
from maity_hub.auth import known_sources
from maity_hub.config import Settings
from maity_hub.duties import worker as duties
from maity_hub.jourfixe import worker as jour_fixe
from maity_hub.mail import outbox
from maity_hub.notifications import mailer

# What a lifespan starts, in its order. `load_watch`, a task on the loop between `stats` and
# `pages`, is not in these lists: it runs only once the loop turns (see the last test).
STARTS = [
    "probe",
    "images",
    "availability",
    "not_listening",
    "digest",
    "commitment",
    "registrations",
    "reports",
    "sources",
    "keys",
    "forge_credentials",
    "org_invitations",
    "handle_invitations",
    "jour_fixe",
    "duties",
    "takeovers",
    "mail",
    "sweeper",
    "notify",
    "stats",
    "pages",
    "snapshot",
    "listener",
    "listening",
]
# The order they stop in: not the reverse of the starts everywhere.
STOPS = [
    "listening",
    "listener",
    "pages",
    "snapshot",
    "stats",
    "notify",
    "sweeper",
    "mail",
    "takeovers",
    "duties",
    "jour_fixe",
    "reports",
    "sources",
    "keys",
    "forge_credentials",
    "org_invitations",
    "handle_invitations",
    "registrations",
    "commitment",
    "availability",
    "not_listening",
    "digest",
    "images",
    "probe",
]
CLASSES: dict[str, type] = {
    "probe": probe.Worker,
    "images": images.Worker,
    "availability": availability.Worker,
    "not_listening": not_listening.Worker,
    "digest": not_listening_digest.Worker,
    "commitment": commitment.Worker,
    "registrations": registration_accounts.Worker,
    "reports": reports.Worker,
    "sources": known_sources.Worker,
    "keys": idempotency.Worker,
    "forge_credentials": forge_recheck.Worker,
    "org_invitations": org_invitations.Worker,
    "handle_invitations": invitations.Worker,
    "jour_fixe": jour_fixe.Worker,
    "duties": duties.Worker,
    "takeovers": takeovers.Worker,
    "mail": outbox.Worker,
    "sweeper": attachments.Worker,
    "notify": mailer.Worker,
    "stats": request_stats.Reporter,
    "pages": public_pages.Worker,
    "snapshot": public_snapshot.Worker,
    "listener": wakeups.Listener,
}

Log = list[tuple[str, str]]


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> Log:
    """Every start and stop of a background object, in the order made; none starts a thread."""
    made: Log = []

    def noting(what: str, name: str) -> Any:
        return lambda *_args, **_options: made.append((what, name))

    for name, cls in CLASSES.items():
        monkeypatch.setattr(cls, "start", noting("start", name))
        monkeypatch.setattr(cls, "stop", noting("stop", name))
    monkeypatch.setattr(listening, "start", noting("start", "listening"))
    monkeypatch.setattr(listening, "stop", noting("stop", "listening"))
    return made


@pytest.fixture
def every(settings: Settings, migrated: Engine, tmp_path: Path) -> Settings:
    """Settings under which the optional ones start too: the probe and the attachment sweep."""
    files = tmp_path / "files"
    files.mkdir()
    return replace(settings, forge_github_token="ghp_lifespan", attachment_dir=files)


def _named(log: Log, what: str) -> list[str]:
    return [name for did, name in log if did == what]


def _expected(names: list[str], engine: Engine) -> list[str]:
    """Without the listener off PostgreSQL, where there is none."""
    return [n for n in names if n != "listener" or engine.dialect.name == "postgresql"]


def test_a_lifespan_starts_and_stops_in_the_order_it_always_did(
    every: Settings, migrated: Engine, log: Log
) -> None:
    with TestClient(hub_app.create_app(every, migrated)):
        assert log == [("start", name) for name in _expected(STARTS, migrated)]
        log.clear()
    assert log == [("stop", name) for name in _expected(STOPS, migrated)]


def test_the_optional_ones_are_neither_started_nor_stopped(
    settings: Settings, migrated: Engine, log: Log
) -> None:
    with TestClient(hub_app.create_app(settings, migrated)):
        pass
    assert "probe" not in dict.fromkeys(name for _, name in log)
    assert "sweeper" not in dict.fromkeys(name for _, name in log)
    assert _named(log, "stop") == [
        n for n in _expected(STOPS, migrated) if n not in ("probe", "sweeper")
    ]


def test_a_start_that_fails_half_way_stops_what_was_started(
    every: Settings, migrated: Engine, log: Log, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(_self: object) -> None:
        log.append(("start", "takeovers"))
        raise RuntimeError("no thread for this one")

    monkeypatch.setattr(takeovers.Worker, "start", fails)
    with (
        pytest.raises(RuntimeError, match="no thread for this one"),
        TestClient(hub_app.create_app(every, migrated)),
    ):
        pytest.fail("the lifespan started")
    before = STARTS[: STARTS.index("takeovers")]
    # Nothing after the failed one was started, and the failed one is not stopped.
    assert _named(log, "start") == [*before, "takeovers"]
    assert _named(log, "stop") == [name for name in STOPS if name in before]
    assert log.index(("start", "takeovers")) < log.index(("stop", _named(log, "stop")[0]))


def test_the_stop_order_names_each_object_once() -> None:
    assert [n for n in hub_app.STOP_ORDER if n != "load_watch"] == STOPS
    assert len(set(hub_app.STOP_ORDER)) == len(hub_app.STOP_ORDER)
    assert hub_app.STOP_ORDER.index("load_watch") == hub_app.STOP_ORDER.index("snapshot") + 1


def test_a_name_outside_the_stop_order_or_started_twice_stops_the_start() -> None:
    background = hub_app.Background()
    started: list[str] = []

    class Runs:
        def start(self) -> None:
            started.append("started")

        def stop(self) -> None:
            started.append("stopped")

    with pytest.raises(ValueError, match="STOP_ORDER"):
        background.start("a-new-worker", Runs())
    assert started == []  # refused before it runs: nothing is left to stop
    background.start("images", Runs())
    with pytest.raises(ValueError, match="twice"):
        background.start("images", Runs())
    assert started == ["started"]


def test_stops_follow_the_stop_order_and_a_coroutine_is_awaited() -> None:
    stopped: list[str] = []
    background = hub_app.Background()

    async def ends_the_task() -> None:
        await asyncio.sleep(0)
        stopped.append("load_watch")

    # Noted in the starts' order; stopped in the stop order, the task's end awaited in its place.
    background.started("stats", lambda: stopped.append("stats"))
    background.started("load_watch", ends_the_task)
    background.started("snapshot", lambda: stopped.append("snapshot"))
    background.started("listening", lambda: stopped.append("listening"))
    asyncio.run(background.stop())
    assert stopped == ["listening", "snapshot", "load_watch", "stats"]
    asyncio.run(background.stop())  # nothing is stopped twice
    assert len(stopped) == 4
