"""The jour fixe's clock (docs/api.md §20.1): the presence minutes, the schedule's slots
and the deadlines, acted on in the background once a minute. A deadline that passed while
the hub was down is acted on when it is back."""

from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import Engine, select

from maity_hub import clock, listening, maintenance, worker_runs
from maity_hub import tables as t
from maity_hub.events import transaction
from maity_hub.jourfixe import redaction, rounds

log = logging.getLogger(__name__)
INTERVAL = 30.0  # seconds; tests set it out of reach and call `sweep` themselves
REDACTIONS_INTERVAL = 3600.0  # seconds; the pass over redactions not completed (§20.8)
REDACTIONS_FIRST = 300.0  # seconds after the start until that pass runs the first time


def sweep(engine: Engine) -> None:
    with transaction(engine) as conn:
        rounds.record_presence(conn, clock.now())
        project_ids = list(conn.execute(select(t.project.c.id).order_by(t.project.c.id)).scalars())
    for project_id in project_ids:
        try:
            with transaction(engine) as conn:
                rounds.handle_deadlines(conn, project_id)
                rounds.handle_schedule(conn, project_id)
        except Exception:  # one project's failure must not stop the others
            log.exception("the jour fixe sweep of %s failed", project_id)


def complete_redactions(
    engine: Engine,
    interval: float = REDACTIONS_INTERVAL,
    pod: str = listening.POD,
    stop: worker_runs.Stopping | None = None,
) -> int | None:
    """The hourly pass (§20.8): every redacted proposal's request whose events were not all
    replaced is completed (`redaction.complete_all`), under a claim of its own, so one pod
    runs it per interval. Returns how many events it replaced, None when another pod has the
    pass or ran it within `interval`. The pass asks the claim before each project, which
    renews its lease, and ends where another pod has it or `stop` (the worker's) is set."""
    with worker_runs.claim(engine, "jour-fixe-redactions", interval, stop, pod=pod) as held:
        if held is None:
            return None
        return redaction.complete_all(engine, held)


class Worker:
    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        self.engine = engine
        self.interval = INTERVAL if interval is None else interval  # read now: tests set it
        self.redactions_interval = REDACTIONS_INTERVAL
        self.redactions_first = REDACTIONS_FIRST
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="maity-jour-fixe", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        # The first pass of the redactions a few minutes after the start, then one an interval.
        # Its claim still gives one pass an interval across pods, so of pods that start
        # together one runs it.
        due = time.monotonic() + self.redactions_first
        while not self._stop.wait(self.interval):
            try:
                if maintenance.running_now(self.engine):
                    continue  # nobody can answer during a window; it decides after (§16.12)
                with worker_runs.claim(self.engine, "jour-fixe", self.interval) as held:
                    if held is not None:
                        sweep(self.engine)
            except Exception:
                log.exception("the jour fixe sweep failed")
            if time.monotonic() < due:
                continue
            try:
                ran = complete_redactions(self.engine, self.redactions_interval, stop=self._stop)
            except Exception:
                log.exception("the pass over the redactions failed")
                ran = 0  # the next one an interval from now, as after a pass
            # A refused claim is asked again at the next tick, not an interval later: this
            # clock and the database's, which the claim compares, are not the same clock.
            if ran is not None:
                due = time.monotonic() + self.redactions_interval
