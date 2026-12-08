"""A flapping placement (docs/api.md §15.14, "Flapping"; tsk-z23zf1bb41qy): while the hub's
`health.flapping` is `true` the runner starts no run by itself after an exit and reports
`exited` with `retry_at: null`; a running agent, a first start, a start after a stop and the
loop's own runs are left as they are."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from maity_runner import capabilities, config, supervisor, tmux
from test_supervisor import (
    CONFIG,
    HEALTH,
    SESSION,
    Clock,
    FakeTmux,
    Reports,
    hung_round,
    interactive,
    placement,
    recorded,
    settle,
    states,
)
from test_supervisor_watch import QUIET_PAST_GRACE, drain, joined_then_quiet, make, running

from maity import state
from maity.runner import loop

FLAP = {**HEALTH, "flapping": True, "flapping_since": "2026-12-08T10:00:00Z"}
CLEAR = {**HEALTH, "flapping": False, "flapping_since": None}
PID = "plc-0003"
HELD = "held: the placement keeps restarting (flapping)"


@pytest.fixture
def world(tmp_path: Path) -> Any:
    """test_supervisor's world, as the watch's tests make it."""
    return make(tmp_path)


def last(reports: Any) -> dict[str, Any]:
    body: dict[str, Any] = reports.sent[-1][1]
    return body


def last_of(reports: Any, pid: str = PID) -> dict[str, Any]:
    body: dict[str, Any] = [b for p, b in reports.sent if p == pid][-1]
    return body


def holds(logs: list[str]) -> int:
    return sum(HELD in line for line in logs)


def held_exit(world: Any, **overrides: Any) -> None:
    """A supervised placement flagged from the start: its first start, then an exit, held."""
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement(health=FLAP, **overrides)])
    settle(sup)
    assert len(backend.started) == 1  # a first start is no start after an exit
    clock.now += 1
    backend.exit(SESSION, 1)
    sup.tick()


def test_an_exit_while_flapping_is_held_and_reported_without_retry_at(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    held_exit(world)
    body = last(reports)
    assert (body["state"], body["reason"], body["detail"]) == ("exited", None, None)
    assert body["retry_at"] is None and body["exit_code"] == 1 and body["restarts"] == 0
    sent = len(reports.sent)
    for _ in range(5):
        clock.now += 3600
        settle(sup)
    assert len(backend.started) == 1
    assert len(reports.sent) == sent  # nothing new to say
    assert holds(logs) == 1  # one line for the hold, not one a tick


def test_a_pending_backoff_is_cancelled_when_the_flag_arrives(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)
    sup.update([placement(health=HEALTH)])
    settle(sup)
    backend.exit(SESSION, 1)
    sup.tick()
    assert last(reports)["state"] == "exited" and last(reports)["retry_at"] is not None
    sup.update([placement(health=FLAP)])
    sup.tick()
    body = last(reports)  # a report of its own: the backoff is off
    assert (body["state"], body["retry_at"], body["exit_code"]) == ("exited", None, 1)
    clock.now += 3600
    settle(sup)
    assert len(backend.started) == 1
    assert holds(logs) == 1


def test_a_quota_exit_while_flapping_is_exited_quota_without_retry_at(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    sup.update([placement(health=FLAP)])
    settle(sup)
    backend.exit(SESSION, loop.EXIT_RATE_LIMITED)
    sup.tick()
    body = last(reports)
    assert (body["state"], body["reason"], body["detail"]) == ("exited", "quota", None)
    assert body["retry_at"] is None
    assert "rate_limited" not in [s for s, _, _ in states(reports)]
    clock.now += 3 * 3600  # past any limit's backoff
    settle(sup)
    assert len(backend.started) == 1


def test_an_idle_end_while_flapping_ends_the_session_then_holds(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    interactive(world, health=FLAP)
    hung_round(world)  # the own check still ends a session that stopped listening
    assert backend.terminated == [SESSION]
    body = last(reports)
    assert (body["state"], body["reason"], body["detail"]) == ("exited", "hung", "idle")
    assert body["retry_at"] is None
    clock.now += 3600
    settle(sup)
    assert len(backend.started) == 1
    assert sup.records[PID].resume  # a start a person makes later resumes it


def test_a_watch_end_while_flapping_ends_the_session_then_holds(tmp_path: Path) -> None:
    sup, backend, reports, clock, _ = make(tmp_path)
    running(sup, clock, {**joined_then_quiet(), "health": FLAP})
    backend.below = tmux.WAITING
    clock.now = QUIET_PAST_GRACE
    drain(sup)
    assert backend.terminated == [SESSION]  # the watch still ends a deaf session
    backend.exit(SESSION, 143)
    sup.tick()
    body = last(reports)
    assert (body["state"], body["reason"], body["detail"]) == ("exited", "hung", "not_listening")
    assert body["retry_at"] is None and body["finding"]["cause"] == "wait_deaf"
    clock.now += 3600
    settle(sup)
    assert len(backend.started) == 1


def test_a_failed_start_while_flapping_is_held(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sup, backend, reports, clock, _ = world
    recorded(sup.cfg)
    tries: list[str] = []

    def broken(name: str, *args: Any, **kwargs: Any) -> None:
        tries.append(name)
        raise tmux.TmuxError("timed out")

    monkeypatch.setattr(backend, "start", broken)
    sup.update([placement(health=FLAP)])
    settle(sup)
    body = last(reports)
    assert (body["state"], body["retry_at"]) == ("exited", None)
    clock.now += 3600
    settle(sup)
    assert len(tries) == 1


def test_a_running_agent_is_left_alone_when_the_flag_arrives(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)
    sup.update([placement(health=HEALTH)])
    settle(sup)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    sent = len(reports.sent)
    sup.update([placement(health=FLAP)])
    for _ in range(3):
        clock.now += 60
        sup.tick()
    assert sup.records[PID].state == "running"
    assert backend.terminated == [] and backend.killed == []
    assert len(reports.sent) == sent and holds(logs) == 0


def test_a_new_generation_clears_the_hold_and_starts(world: Any) -> None:
    sup, backend, reports, _, _ = world
    held_exit(world)
    sup.update([placement(health=CLEAR, generation=2)])  # a restart clears it with a new one
    settle(sup)
    assert len(backend.started) == 2
    body = last(reports)
    assert (body["state"], body["observed_generation"], body["restarts"]) == ("starting", 2, 0)


def test_a_clear_on_the_same_generation_starts_at_the_next_tick(world: Any) -> None:
    sup, backend, reports, _, _ = world
    held_exit(world)
    sup.update([placement(health=CLEAR)])
    settle(sup)
    assert len(backend.started) == 2
    assert last(reports)["state"] == "starting"


def test_an_older_hub_without_health_never_holds(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    recorded(sup.cfg)
    sup.update([placement()])
    settle(sup)
    backend.exit(SESSION, 1)
    sup.tick()
    assert last(reports)["retry_at"] is not None
    clock.now += 60
    settle(sup)
    assert len(backend.started) == 2 and holds(logs) == 0


def test_a_stop_then_desired_running_while_flapping_starts(world: Any) -> None:
    sup, backend, reports, _, _ = world
    recorded(sup.cfg)
    sup.update([placement(health=FLAP)])
    settle(sup)
    sup.update([placement(health=FLAP, desired="stopped")])
    sup.tick()
    backend.exit(SESSION, 143)
    sup.tick()
    assert states(reports)[-1] == ("stopped", "stopped_by_hub", None)
    sup.update([placement(health=FLAP)])  # a person's act, not a start after an exit
    settle(sup)
    assert len(backend.started) == 2


def test_the_hold_survives_a_runner_restart(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    held_exit(world)
    logs.clear()
    again = supervisor.Supervisor(
        sup.cfg, backend, reports, logs.append, sup.probes, now=clock, rand=lambda: 0.5
    )
    again.load()
    assert again.records[PID].state == "exited" and again.records[PID].retry_at is None
    again.update([placement(health=FLAP)])
    for _ in range(3):
        clock.now += 3600
        settle(again)
    assert len(backend.started) == 1
    assert holds(logs) == 0  # the hold was said once, before the restart


def test_a_second_hold_after_a_clear_is_said_again(world: Any) -> None:
    sup, backend, _, clock, logs = world
    held_exit(world)
    sup.update([placement(health=CLEAR)])
    settle(sup)
    sup.update([placement(health=FLAP)])
    clock.now += 1
    backend.exit(SESSION, 1)
    sup.tick()
    clock.now += 3600
    settle(sup)
    assert len(backend.started) == 2 and holds(logs) == 2


OTHER = "maity_maity_agent-4"


def one_slot(world: Any) -> None:
    """Room for one session, and two placements' clones: plc-0003 and plc-0004."""
    sup = world[0]
    sup.cfg = replace(sup.cfg, limits=replace(sup.cfg.limits, max_agents=1))
    recorded(sup.cfg, 3)
    recorded(sup.cfg, 4)


def free_the_slot(world: Any, flag: dict[str, Any]) -> None:
    """plc-0004 is stopped and its session ends: the one slot is free again."""
    sup, backend, _, _, _ = world
    sup.update([placement(3, health=flag), placement(4, health=HEALTH, desired="stopped")])
    sup.tick()
    backend.exit(OTHER, 143)
    sup.tick()


def capacity_after_an_exit(world: Any) -> dict[str, Any]:
    """plc-0003 exits with a backoff; plc-0004 takes the one slot meanwhile; at retry_at
    plc-0003 waits for capacity. Returns the exit's report."""
    sup, backend, reports, clock, _ = world
    one_slot(world)
    sup.update([placement(3, health=HEALTH)])
    settle(sup)
    clock.now += 1
    backend.exit(SESSION, 1)
    sup.tick()
    exited = last_of(reports)
    assert exited["state"] == "exited" and exited["retry_at"] is not None
    sup.update([placement(3, health=HEALTH), placement(4, health=HEALTH)])
    settle(sup)
    assert [s[0] for s in backend.started] == [SESSION, OTHER]
    retry_at = sup.records[PID].retry_at
    assert retry_at is not None
    clock.now = retry_at + 1
    sup.tick()
    rec = sup.records[PID]
    assert (rec.state, rec.reason, rec.exit_code) == ("pending", "capacity", None)
    return exited


def test_a_capacity_wait_after_an_exit_is_held_when_the_flag_arrives(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    exited = capacity_after_an_exit(world)
    sup.update([placement(3, health=FLAP), placement(4, health=HEALTH)])
    sup.tick()
    body = last_of(reports)  # the exit's own reason, detail and code, never `capacity`
    assert (body["state"], body["reason"], body["detail"]) == ("exited", None, None)
    assert body["exit_code"] == exited["exit_code"] == 1 and body["retry_at"] is None
    free_the_slot(world, FLAP)
    for _ in range(3):
        clock.now += 3600
        settle(sup)
    assert [s[0] for s in backend.started] == [SESSION, OTHER]  # no second start of plc-0003
    assert sup.records[PID].state == "exited" and holds(logs) == 1


def test_a_held_capacity_wait_survives_a_runner_restart(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    capacity_after_an_exit(world)
    again = supervisor.Supervisor(
        sup.cfg, backend, reports, logs.append, sup.probes, now=clock, rand=lambda: 0.5
    )
    again.load()
    assert again.records[PID].state == "pending"
    again.update([placement(3, health=FLAP), placement(4, health=HEALTH)])
    again.tick()
    body = last_of(reports)
    assert (body["state"], body["reason"], body["exit_code"], body["retry_at"]) == (
        "exited", None, 1, None
    )  # fmt: skip
    free_the_slot((again, *world[1:]), FLAP)
    clock.now += 3600
    settle(again)
    assert [s[0] for s in backend.started] == [SESSION, OTHER]


def test_a_cleared_flag_starts_a_held_capacity_wait(world: Any) -> None:
    sup, backend, _, clock, _ = world
    capacity_after_an_exit(world)
    sup.update([placement(3, health=FLAP), placement(4, health=HEALTH)])
    sup.tick()
    free_the_slot(world, CLEAR)
    settle(sup)
    assert [s[0] for s in backend.started] == [SESSION, OTHER, SESSION]


def test_a_first_start_waiting_for_capacity_starts_once_when_flagged(world: Any) -> None:
    sup, backend, reports, clock, logs = world
    one_slot(world)
    sup.update([placement(4, health=HEALTH)])
    settle(sup)
    sup.update([placement(3, health=HEALTH), placement(4, health=HEALTH)])
    sup.tick()
    assert (sup.records[PID].state, sup.records[PID].reason) == ("pending", "capacity")
    sup.update([placement(3, health=FLAP), placement(4, health=HEALTH)])
    sup.tick()
    assert sup.records[PID].state == "pending"  # a first start is no start after an exit
    free_the_slot(world, FLAP)
    settle(sup)
    assert [s[0] for s in backend.started] == [OTHER, SESSION]
    assert holds(logs) == 0


def test_a_restart_after_a_capacity_wait_after_an_exit_counts(world: Any) -> None:
    """The hub's flapping window counts the step in `restarts` (runner_starts): a start after
    an exit is one there even when it waited for a slot first."""
    sup, backend, reports, _, _ = world
    capacity_after_an_exit(world)
    assert last_of(reports)["restarts"] == 0
    free_the_slot(world, HEALTH)
    settle(sup)
    assert [s[0] for s in backend.started] == [SESSION, OTHER, SESSION]
    body = last_of(reports)
    assert (body["state"], body["restarts"]) == ("starting", 1)


def test_a_restart_after_an_approval_wait_after_an_exit_counts(world: Any) -> None:
    sup, backend, reports, clock, _ = world
    sup.cfg = replace(sup.cfg, limits=replace(sup.cfg.limits, require_local_approval=True))
    state.save_state(sup.cfg.state_dir, {PID: 1}, name=supervisor.APPROVED_FILE)
    recorded(sup.cfg)
    sup.update([placement(health=HEALTH)])
    settle(sup)
    clock.now += 1
    backend.exit(SESSION, 1)
    sup.tick()
    retry_at = sup.records[PID].retry_at
    assert retry_at is not None
    state.save_state(sup.cfg.state_dir, {}, name=supervisor.APPROVED_FILE)  # taken back
    clock.now = retry_at + 1
    sup.tick()
    waiting = last_of(reports)
    assert (waiting["state"], waiting["reason"], waiting["restarts"]) == (
        "pending", "awaiting_operator", 0
    )  # fmt: skip
    state.save_state(sup.cfg.state_dir, {PID: 2}, name=supervisor.APPROVED_FILE)
    settle(sup)
    assert len(backend.started) == 2
    body = last_of(reports)
    assert (body["state"], body["restarts"]) == ("starting", 1)


def test_a_first_start_after_a_capacity_wait_is_no_restart(world: Any) -> None:
    sup, backend, reports, _, _ = world
    one_slot(world)
    sup.update([placement(4, health=HEALTH)])
    settle(sup)
    sup.update([placement(3, health=HEALTH), placement(4, health=HEALTH)])
    sup.tick()
    assert (sup.records[PID].state, sup.records[PID].reason) == ("pending", "capacity")
    free_the_slot(world, HEALTH)
    settle(sup)
    assert [s[0] for s in backend.started] == [OTHER, SESSION]
    body = last_of(reports)
    assert (body["state"], body["restarts"]) == ("starting", 0)


def test_the_loops_own_runs_are_not_told_of_the_flag(tmp_path: Path) -> None:
    """The supervised loop's runs within one session are no starts the hub counts, and its hot
    loop cap bounds them (lotse's Q5): the flag does not reach the loop's spec."""
    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(root=tmp_path, max_agents=2)
        + '\n[harness.opencode]\nmodes = ["supervised"]\nmodels = ["xai/grok"]\n'
    )
    (tmp_path / "st").mkdir(mode=0o700)
    cfg = config.load(path)
    backend = FakeTmux()
    probes = {"opencode": capabilities.Probe("/usr/bin/opencode", "2.3.0", None)}
    sup = supervisor.Supervisor(
        cfg, backend, Reports(), lambda line: None, probes, now=Clock(), rand=lambda: 0.5  # type: ignore[arg-type]
    )
    recorded(cfg)
    sup.update([placement(harness="opencode", model="xai/grok", health=FLAP)])
    settle(sup)
    ((_, argv, _),) = backend.started
    spec = Path(argv[-1]).read_text()
    assert "flapping" not in spec and "flapping" not in json.dumps(argv)
