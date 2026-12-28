"""A worker's pass once per interval, whichever pod is first (hub/context/replicas.md 24489a9c)."""

from __future__ import annotations

import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select, text, update

import maity_hub
from maity_hub import tables as t
from maity_hub import worker_runs
from maity_hub.worker_runs import claim

HOUR = 3600.0


def _ages(engine: Engine, name: str, *, started: float = 0, lease: float | None = None) -> None:
    """Move the row back in time, by seconds on the database's clock."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE worker_run SET started_at = started_at - make_interval(secs => :s) "
                "WHERE name = :n"
            ),
            {"s": started, "n": name},
        )
        if lease is not None:
            conn.execute(
                text(
                    "UPDATE worker_run SET lease_until = lease_until - make_interval(secs => :s) "
                    "WHERE name = :n"
                ),
                {"s": lease, "n": name},
            )


def _row(engine: Engine, name: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.worker_run).where(t.worker_run.c.name == name)).one()


@pytest.fixture
def replicas(migrated: Engine) -> Engine:
    if migrated.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL runs replicas")
    return migrated


def test_every_other_database_runs_every_pass_and_writes_nothing(migrated: Engine) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL claims")
    for _ in range(2):
        with claim(migrated, "w", HOUR) as held:
            assert held is not None and not held.is_set()
    with migrated.connect() as conn:
        assert conn.execute(select(t.worker_run)).all() == []


def test_the_first_pod_has_the_pass_and_the_other_is_refused(replicas: Engine) -> None:
    with claim(replicas, "w", HOUR, pod="a") as first:
        assert first is not None
        with claim(replicas, "w", 0, pod="b") as second:  # interval over, the lease still held
            assert second is None
    assert _row(replicas, "w").pod == "a"


def test_a_finished_pass_refuses_until_its_interval_is_over(replicas: Engine) -> None:
    with claim(replicas, "w", HOUR, pod="a"):
        pass
    with claim(replicas, "w", HOUR, pod="b") as refused:
        assert refused is None
    _ages(replicas, "w", started=HOUR + 1)
    with claim(replicas, "w", HOUR, pod="b") as taken:
        assert taken is not None
    assert _row(replicas, "w").pod == "b"


def test_a_pass_shorter_than_its_lease_leaves_the_next_to_the_interval(replicas: Engine) -> None:
    """Without the release an interval under five minutes would wait for the lease every time."""
    with claim(replicas, "w", 0, pod="a"):
        pass
    with claim(replicas, "w", 0, pod="b") as taken:
        assert taken is not None


def test_a_failed_pass_is_released_and_its_error_goes_on_up(replicas: Engine) -> None:
    with pytest.raises(ValueError), claim(replicas, "w", 0, pod="a"):
        raise ValueError
    with claim(replicas, "w", 0, pod="b") as taken:
        assert taken is not None


def test_a_dead_pods_lease_expires(replicas: Engine) -> None:
    """A pod that dies never releases: the context is left open, as it would be."""
    assert worker_runs._take(replicas, "w", HOUR, "dead")
    with claim(replicas, "w", 0, pod="b") as refused:
        assert refused is None
    _ages(replicas, "w", lease=worker_runs.LEASE.total_seconds() + 1)
    with claim(replicas, "w", 0, pod="b") as taken:
        assert taken is not None


def test_a_long_pass_renews_its_lease(replicas: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker_runs, "RENEW_EVERY", 0.0)
    with claim(replicas, "w", 0, pod="a") as held:
        assert held is not None
        _ages(replicas, "w", lease=worker_runs.LEASE.total_seconds() - 1)
        before = _row(replicas, "w").lease_until
        assert not held.is_set()
        assert _row(replicas, "w").lease_until - before > timedelta(minutes=4)


def test_a_pass_whose_renewal_finds_another_pod_stops(
    replicas: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_runs, "RENEW_EVERY", 0.0)
    with claim(replicas, "w", 0, pod="a") as held:
        assert held is not None
        with replicas.begin() as conn:
            conn.execute(update(t.worker_run).values(pod="b"))
        assert held.is_set()
        assert held.is_set()  # and stays stopped, with no further write
    assert _row(replicas, "w").pod == "b"  # its end leaves the other pod's lease alone
    assert _row(replicas, "w").lease_until > _row(replicas, "w").started_at


def test_stopping_the_worker_stops_the_pass(replicas: Engine) -> None:
    stop = threading.Event()
    with claim(replicas, "w", 0, stop, pod="a") as held:
        assert held is not None and not held.is_set()
        stop.set()
        assert held.is_set()


def test_of_many_pods_at_once_one_has_the_pass(replicas: Engine) -> None:
    barrier = threading.Barrier(8)
    won: list[str] = []

    def race(pod: str) -> None:
        barrier.wait()
        if worker_runs._take(replicas, "w", HOUR, pod):
            won.append(pod)

    threads = [threading.Thread(target=race, args=(f"pod-{n}",)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(won) == 1


def test_every_worker_claims_its_pass() -> None:
    """A new worker fails here until it follows the rule, or is named as staying per pod."""
    package = Path(maity_hub.__file__).parent
    workers = [p for p in package.rglob("*.py") if "\nclass Worker" in p.read_text()]
    assert len(workers) == 21
    assert [
        p.name
        for p in workers
        if "(worker_runs.SweepWorker)" not in p.read_text()
        and "worker_runs.claim(" not in p.read_text()
    ] == []


# --- SweepWorker (hub/context/replicas.md "One SweepWorker") ------------------------------

# Per worker what its copied loop did before it moved onto `SweepWorker`: claim name, thread
# name, failure line, waits out a maintenance window, hands its stop event to the pass, join.
SWEEPS = {
    "attachments": (
        "attachments",
        "maity-attachments",
        "the attachment sweep failed",
        False,
        True,
        5,
    ),
    "auth.known_sources": (
        "known_sources",
        "maity-known-sources",
        "the known-source sweep failed",
        False,
        False,
        5,
    ),
    "availability": (
        "availability",
        "maity-availability",
        "the availability sweep failed",
        True,
        False,
        5,
    ),
    "commitment": ("commitment", "maity-commitment", "the commitment sweep failed", True, False, 5),
    "duties.worker": ("duties", "maity-duties", "the duty sweep failed", True, False, 5),
    "idempotency": (
        "idempotency",
        "maity-idempotency",
        "the sweep of expired idempotency keys failed",
        False,
        False,
        5,
    ),
    "forge_recheck": (
        "forge_credentials",
        "maity-forge-credentials",
        "the daily check of the forge write credentials failed",
        False,
        True,
        5,
    ),
    "images": ("images", "maity-images", "the image sweep failed", False, True, 5),
    "invitations": (
        "invitations",
        "maity-invitations",
        "the sweep of expired invitations by handle failed",
        True,
        False,
        5,
    ),
    "jourfixe.worker": (
        "jour-fixe",
        "maity-jour-fixe",
        "the jour fixe sweep failed",
        True,
        False,
        5,
    ),
    "mail.outbox": ("mail", "maity-mail", "mail: a pass over the outbox failed", False, True, 25),
    "not_listening": (
        "not-listening",
        "maity-not-listening",
        "the not-listening sweep failed",
        True,
        False,
        5,
    ),
    "not_listening_digest": (
        "not-listening-digest",
        "maity-not-listening-digest",
        "the not-listening digest failed",
        False,
        False,
        5,
    ),
    "notifications.mailer": (
        "notification-mail",
        "maity-notify-mail",
        "notification mail: a pass failed",
        False,
        True,
        10,
    ),
    "org_invitations": (
        "org-invitations",
        "maity-org-invitations",
        "the sweep of expired organisation invitations failed",
        True,
        False,
        5,
    ),
    "public_pages": (
        "public-pages",
        "maity-public-pages",
        "rendering the public pages again failed",
        False,
        True,
        5,
    ),
    "public_snapshot": (
        "public-snapshot",
        "maity-public-snapshot",
        "rendering the public snapshots failed",
        False,
        True,
        5,
    ),
    "registration_accounts": (
        "registrations",
        "maity-registrations",
        "the registration expiry sweep failed",
        True,
        False,
        5,
    ),
    "reports": (
        "reports",
        "maity-reports",
        "the abuse report retention sweep failed",
        False,
        False,
        5,
    ),
    "takeovers": ("takeovers", "maity-takeovers", "the takeover sweep failed", True, False, 5),
}


@pytest.mark.parametrize("module", sorted(SWEEPS))
def test_each_sweep_keeps_its_claim_thread_log_and_flags(module: str) -> None:
    """The digest's own tick waits out a window and hands its stop itself (its flags are
    unused); every other worker's flags are the ones its copied loop had."""
    import importlib

    found = importlib.import_module(f"maity_hub.{module}")
    worker = found.Worker
    assert issubclass(worker, worker_runs.SweepWorker)
    assert (
        worker.claim_name,
        worker.thread_name,
        worker.failed,
        worker.skip_in_window,
        worker.pass_stop,
        worker.join_timeout,
    ) == SWEEPS[module]
    assert worker.logger is found.log  # the failure is logged under the module's own name


def test_every_sweep_worker_is_in_the_table() -> None:
    package = Path(maity_hub.__file__).parent
    found = {
        ".".join(p.relative_to(package).with_suffix("").parts)
        for p in package.rglob("*.py")
        if "class Worker(worker_runs.SweepWorker)" in p.read_text()
    }
    assert found == set(SWEEPS)


class _Sweep(worker_runs.SweepWorker):
    claim_name, thread_name, failed = "test-sweep", "maity-test-sweep", "the test sweep failed"
    logger = worker_runs.log

    def __init__(self, engine: Engine, interval: float = 0.0) -> None:
        super().__init__(engine)
        self.interval = interval
        self.passes: list[object] = []

    def step(self, held: worker_runs.Claim) -> None:
        self.passes.append(held)
        if len(self.passes) >= 2:
            self._stop.set()


def _claims(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    real = worker_runs.claim

    def spy(engine: Engine, name: str, interval: float, stop: Any = None, **kw: Any) -> Any:
        seen.append((name, interval, stop))
        return real(engine, name, interval, stop, **kw)

    monkeypatch.setattr(worker_runs, "claim", spy)
    return seen


@pytest.mark.parametrize("pass_stop", [False, True])
def test_a_sweep_hands_its_stop_to_the_claim_only_when_flagged(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, pass_stop: bool
) -> None:
    seen = _claims(monkeypatch)
    worker = _Sweep(migrated)
    worker.pass_stop = pass_stop  # type: ignore[misc]
    worker.tick()
    assert seen == [("test-sweep", 0.0, worker._stop if pass_stop else None)]
    assert len(worker.passes) == 1


@pytest.mark.parametrize("skip", [False, True])
def test_a_sweep_waits_out_a_window_only_when_flagged(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, skip: bool
) -> None:
    from maity_hub import maintenance

    monkeypatch.setattr(maintenance, "running_now", lambda engine: True)
    worker = _Sweep(migrated)
    worker.skip_in_window = skip  # type: ignore[misc]
    assert worker.tick() is not skip
    assert len(worker.passes) == (0 if skip else 1)


def test_a_failed_pass_is_logged_and_the_next_tick_runs(
    migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    class Failing(_Sweep):
        def step(self, held: worker_runs.Claim) -> None:
            super().step(held)
            raise RuntimeError("boom")

    worker = Failing(migrated)
    with caplog.at_level("ERROR", logger=worker_runs.log.name):
        assert worker.tick() is True
        assert worker.tick() is True
    assert [r.getMessage() for r in caplog.records] == ["the test sweep failed"] * 2
    assert len(worker.passes) == 2


def test_a_sweep_thread_runs_under_its_name_until_stopped(migrated: Engine) -> None:
    worker = _Sweep(migrated)
    worker.start()
    assert worker._thread is not None and worker._thread.name == "maity-test-sweep"
    worker._thread.join(timeout=5)  # the second pass sets the stop
    assert not worker._thread.is_alive() and len(worker.passes) == 2
    worker.stop()  # stopping a finished worker joins at once


def test_a_sweep_waits_its_interval_before_the_first_pass(migrated: Engine) -> None:
    worker = _Sweep(migrated, interval=3600)
    worker.start()
    worker.stop()
    assert worker._thread is not None and not worker._thread.is_alive()
    assert worker.passes == []
