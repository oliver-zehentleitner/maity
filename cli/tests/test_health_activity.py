"""Placement health, runner part 1a (docs/api.md §15.14, tsk-z23zf1bb41qy): a supervised run's
activity read from its output, `run` and `last_activity_at` for a hub whose placements carry
`health`, and the tool backstop that ends a run past `tool_call_max_minutes`."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from maity_runner import adapters, supervisor
from test_supervisor import Clock, placement, recorded, settle, states, world  # noqa: F401

from maity.runner import loop

# A table for the tests only: no harness has a verified one yet (adapters.TOOL_EVENTS).
TOOLS = {"open": [{"type": "item.started", "item.type": "command"}],
         "close": [{"type": "item.completed", "item.type": "command"}]}  # fmt: skip
NAME, PID = "maity_maity_agent-3", "plc-0003"


def test_a_tool_call_opens_only_by_the_table(tmp_path: Path) -> None:
    clock = Clock()
    file = tmp_path / "activity.json"
    act = loop.Activity(str(file), TOOLS, 60.0, now=clock)
    act.state("open")
    act.line("plain text is activity, never a tool call")
    act.line(json.dumps({"type": "item.started", "item": {"type": "message"}}))
    assert act.tool_since is None
    act.line(json.dumps({"type": "item.started", "item": {"type": "command"}}))
    assert act.tool_since == clock.now and not act.overdue()
    assert json.loads(file.read_text())["tool_since"] == clock.now
    clock.now += 60
    assert act.overdue()
    act.line(json.dumps({"type": "item.completed", "item": {"type": "command"}}))
    assert act.tool_since is None and not act.overdue()
    empty = loop.Activity(None, {}, 1.0, now=clock)  # an empty table never opens one
    empty.line(json.dumps({"type": "item.started", "item": {"type": "command"}}))
    assert empty.tool_since is None and adapters.TOOL_EVENTS == {}


def test_a_codex_reviewer_silent_after_one_job_while_running_is_ended_at_the_tool_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Tonight's case in the form the contract covers: the harness did one job, opened a call
    that never returns, and stays alive and silent while the placement shows `running`. The
    loop ends the run at `tool_call_max_minutes` (EXIT_TOOL) instead of holding it forever."""
    monkeypatch.setattr(loop, "POLL", 0.05)
    act = loop.Activity(str(tmp_path / "activity.json"), TOOLS, 0.5)
    opened = json.dumps({"type": "item.started", "item": {"type": "command"}})
    script = f"echo job done; echo '{opened}'; exec sleep 300"
    started = time.monotonic()
    assert loop._run(["sh", "-c", script], {}, activity=act) == loop.EXIT_TOOL
    assert time.monotonic() - started < 15
    assert "job done" in capsys.readouterr().out  # the output still reaches the pane
    assert act.last is not None


def test_the_loop_reports_its_runs_and_stops_for_the_tool_bound(tmp_path: Path) -> None:
    file = tmp_path / "activity.json"
    spec = {"first": ["first"], "again": ["again"], "resume": True,
            "restart": {"initial": 1, "factor": 2, "max": 4, "crash_window": 60,
                        "crash_cap": 3, "quick_exit": 10}}  # fmt: skip
    ran: list[tuple[list[str], str]] = []

    def run(argv: list[str], env: dict[str, str]) -> int:
        ran.append((argv, json.loads(file.read_text())["run"]))
        return 0 if len(ran) == 1 else loop.EXIT_TOOL

    seen: list[str] = []

    def wait() -> tuple[int, str, str]:
        seen.append(json.loads(file.read_text())["run"])
        return 0, '{"seq": 5}', ""

    the_loop = loop.Loop(spec, run, wait, sleep=lambda s: None, log=lambda _: None,
                         activity=loop.Activity(str(file)))  # fmt: skip
    assert the_loop.main() == loop.EXIT_TOOL
    # After a `hung` end the loop starts resuming; each run open, the wait between `waiting`.
    assert ran == [(["again"], "open"), (["again"], "open")] and seen == ["waiting"]


def test_the_tool_bound_comes_from_the_placements_health() -> None:
    assert adapters.tool_max_seconds({}) == 120 * 60
    health = {"health": {"settings": {"tool_call_max_minutes": 5}}}
    assert adapters.tool_max_seconds(health) == 300
    for bad in (0, 1441, True, "5"):
        settings = {"tool_call_max_minutes": bad}
        assert adapters.tool_max_seconds({"health": {"settings": settings}}) == 7200


def _running(sup: Any, clock: Clock, p: dict[str, Any]) -> None:
    recorded(sup.cfg)
    sup.update([p])
    settle(sup)
    clock.now += supervisor.RUNNING_AFTER
    sup.tick()
    assert sup.records[PID].state == "running"


def test_a_tool_bound_end_is_hung_tool_resumed_and_held_at_the_cap(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, backend, reports, clock, _ = world
    _running(sup, clock, placement())
    for _ in range(sup.cfg.limits.restart.crash_cap - 1):
        backend.exit(NAME, loop.EXIT_TOOL)
        sup.tick()
        rec = sup.records[PID]
        assert states(reports)[-1] == ("exited", "hung", "tool") and rec.resume
        clock.now = (rec.retry_at or clock.now) + 1
        settle(sup)
        clock.now += supervisor.RUNNING_AFTER
        sup.tick()
    backend.exit(NAME, loop.EXIT_TOOL)
    sup.tick()
    assert states(reports)[-1] == ("failed", "hung", "tool")


def test_run_and_activity_go_only_to_a_hub_whose_placements_carry_health(
    world: Any,  # noqa: F811 - test_supervisor's fixture
) -> None:
    sup, _, reports, clock, logs = world
    _running(sup, clock, placement())
    assert all("run" not in b and "last_activity_at" not in b for _, b in reports.sent)
    files = sup.targets["local"].agent_files / "agents" / PID
    files.mkdir(parents=True, exist_ok=True)
    (files / adapters.ACTIVITY_FILE).write_text(
        json.dumps({"run": "open", "last_activity_at": clock.now - 5, "tool_since": None})
    )
    sup.update([placement(health={"flapping": False, "settings": {}})])
    sup.tick()
    body = reports.sent[-1][1]
    assert body["run"] == "open" and body["last_activity_at"] == supervisor.stamp(clock.now - 5)
    noted = len(logs)
    # Activity alone: read at most every ACTIVITY_READ, reported at most once a minute.
    (files / adapters.ACTIVITY_FILE).write_text(
        json.dumps({"run": "open", "last_activity_at": clock.now + 20, "tool_since": None})
    )
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    assert reports.sent[-1][1] is body
    (files / adapters.ACTIVITY_FILE).write_text(
        json.dumps({"run": "waiting", "last_activity_at": clock.now, "tool_since": None})
    )
    clock.now += supervisor.ACTIVITY_READ
    sup.tick()
    assert reports.sent[-1][1]["run"] == "waiting" and len(logs) == noted  # no log line for it
