"""Pinning tests for the rules the supervisor writes twice (tsk-ch70sv61w8f4, PR C): each copy
as it behaves today, the differences between the two included, so that a later unification
shows every behaviour it changes.

- The restart decision after an exit: `_exited` (the plain exit) and `_react` (the watch's
  dead session), and the start failure in `_start`, which takes the same decision.
- The Record reset on a generation change: in full in `_step`, and since tsk-kfya5xadmn3p in
  full in `_place` (a target the runner lacks) as well, where it was in part before.
- "rm as the agents' user, else unlink": `_clear_agent_file` and the rejoin in `_join`.
- The repository grant lookup: `_refusal`, `_launch` and `_context`.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from maity_runner import capabilities, config, supervisor, tmux, watch, workspace
from maity_runner.asuser import AsUser
from test_supervisor import REPO, Clock, FakeTmux, Reports, load, placement, recorded

from maity import hub

PID = "plc-0003"
NAME = "maity_maity_agent-3"
TRIGGER = watch.NEVER_JOINED


@pytest.fixture
def world(tmp_path: Path) -> Any:
    cfg = load(tmp_path)
    clock, reports, backend = Clock(), Reports(), FakeTmux()
    logs: list[str] = []
    probes = {
        "stub": capabilities.Probe(None, None, None),
        "codex": capabilities.Probe("/usr/bin/codex", "0.40.0", None),
    }
    sup = supervisor.Supervisor(
        cfg, backend, reports, logs.append, probes, now=clock, rand=lambda: 0.5  # type: ignore[arg-type]
    )
    sup._stop_codex_daemon = lambda *args, **kwargs: None  # type: ignore[method-assign]
    return sup, backend, clock, logs


def dead(code: int = 1) -> tmux.Session:
    return tmux.Session(NAME, True, code, 4242, PID, 1)


def verdict(sup: supervisor.Supervisor, interactive: bool = False) -> dict[str, Any]:
    signals = watch.signals(process="gone", exit_code=1, below="unknown", pane_match=[],
                            login="unknown", pickup_code=None)  # fmt: skip
    return {
        "cause": "harness_exited", "trigger": TRIGGER, "episode": sup.now(),
        "attached": False, "interactive": interactive, "seen_at": sup.now(),
        "signals": signals,
    }  # fmt: skip


def running_rec(sup: supervisor.Supervisor, started: float, **fields: Any) -> supervisor.Record:
    rec = supervisor.Record(generation=1, since=started, state="running", started_at=started,
                            limits_unknown=2, nudges=3, **fields)  # fmt: skip
    sup.records[PID] = rec
    return rec


# --- the restart decision after an exit ------------------------------------------------------


def test_exited_after_a_long_run_restarts_at_the_first_step_without_a_reason(world: Any) -> None:
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 3600)
    sup._exited(rec, dead(), clock.now, backend)
    assert (rec.state, rec.reason, rec.detail, rec.exit_code) == ("exited", None, None, 1)
    assert rec.retry_at == clock.now + 10 and rec.crashes == []
    assert rec.limits_unknown == 0
    # What only the watch's copy does: no resume, no watch restart counted, no calm, no finding.
    assert (rec.resume, rec.watch_restarts, rec.nudges, rec.finding_n) == (False, [], 3, 0)
    assert NAME in backend.killed
    assert not any("crash loop" in line for line in logs)


def test_exited_backs_off_by_the_crash_count(world: Any) -> None:
    sup, backend, clock, _ = world
    rec = running_rec(sup, clock.now - 1, crashes=[clock.now - 5, clock.now - 3])
    sup._exited(rec, dead(), clock.now, backend)
    assert (rec.state, rec.reason) == ("exited", None)
    assert rec.crashes == [clock.now - 5, clock.now - 3, clock.now]
    assert rec.retry_at == clock.now + 40  # initial 10 x 2^2: the third quick exit


def test_exited_at_the_crash_cap_is_a_crash_loop_noted_in_the_log(world: Any) -> None:
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 1, crashes=[clock.now - n for n in (5, 4, 3, 2)])
    sup._exited(rec, dead(), clock.now, backend)
    assert (rec.state, rec.reason, rec.detail, rec.retry_at) == ("failed", "crash_loop", None, None)
    assert len(rec.crashes) == 5 and rec.exit_code == 1 and rec.limits_unknown == 0
    assert logs[-1].endswith(f"{PID}: crash loop after 5 quick exits")
    assert rec.finding_n == 0  # no finding from this copy


def test_exited_at_the_crash_cap_without_a_placement_logs_the_session_name(world: Any) -> None:
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 1, crashes=[clock.now - n for n in (5, 4, 3, 2)])
    del sup.records[PID]  # no placement holds the record: `_pid_of` finds none
    sup._exited(rec, dead(), clock.now, backend)
    assert rec.reason == "crash_loop"
    assert logs[-1] == f"{NAME}: crash loop after 5 quick exits"


def test_react_restarts_a_dead_session_at_the_first_step_whatever_the_crash_count(
    world: Any,
) -> None:
    """The watch's copy: `exited`/`hung` with the trigger as detail, the retry always after the
    first backoff step (the crashes are still counted), resuming, the watch restart counted."""
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 1, crashes=[clock.now - 5, clock.now - 3])
    v = verdict(sup)
    assert sup._react(placement(), rec, dead(), sup.targets["local"], clock.now, v)
    assert (rec.state, rec.reason, rec.detail, rec.exit_code) == ("exited", "hung", TRIGGER, 1)
    assert rec.crashes == [clock.now - 5, clock.now - 3, clock.now]
    assert rec.retry_at == clock.now + 10  # not 40 as `_exited` would back off
    assert rec.resume and rec.watch_restarts == [clock.now] and rec.nudges == 0
    assert rec.limits_unknown == 0 and rec.finding_n == 1
    assert logs[-1].endswith(f"{sup._watch_words(v)}: restart, resuming")
    assert NAME in backend.killed


def test_react_at_the_crash_cap_is_a_crash_loop_noted_with_the_watchs_words(world: Any) -> None:
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 1, crashes=[clock.now - n for n in (5, 4, 3, 2)])
    v = verdict(sup)
    assert sup._react(placement(), rec, dead(), sup.targets["local"], clock.now, v)
    assert (rec.state, rec.reason, rec.detail, rec.retry_at) == ("failed", "crash_loop", None, None)
    assert len(rec.crashes) == 5 and rec.exit_code == 1 and rec.limits_unknown == 0
    assert logs[-1].endswith(f"{sup._watch_words(v)}: crash loop after 5 quick exits")
    assert rec.finding_n == 1  # the finding goes with it
    # The crash cap wins before the watch's own: nothing counted, no resume, no calm.
    assert (rec.watch_restarts, rec.resume, rec.nudges) == ([], False, 3)


def test_react_past_the_watch_cap_holds_with_the_crashes_counted(world: Any) -> None:
    sup, backend, clock, logs = world
    rec = running_rec(sup, clock.now - 1, watch_restarts=[clock.now - 60])
    v = verdict(sup)
    assert sup._react(placement(), rec, dead(), sup.targets["local"], clock.now, v)
    assert (rec.state, rec.reason, rec.detail, rec.retry_at) == ("failed", "hung", TRIGGER, None)
    assert rec.crashes == [clock.now] and rec.exit_code == 1 and rec.limits_unknown == 0
    assert rec.watch_restarts == [clock.now - 60] and not rec.resume
    assert logs[-1].endswith(f"{sup._watch_words(v)}: held after 1 watch restart(s) within 120 min")


def test_a_start_failure_takes_the_decision_as_a_quick_exit_and_logs_no_crash_loop(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The third copy, in `_start`: the start time is the failure's, so every failure counts as
    a quick exit; no exit code, `limits_unknown` left, and the crash loop is not said."""
    sup, _, clock, logs = world
    assert sup.cfg.local is not None
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    harness = sup.cfg.harnesses["stub"]

    def broken(*_: Any) -> bool:
        raise RuntimeError("tmux hiccup")

    monkeypatch.setattr(sup, "_wants", broken)
    rec = supervisor.Record(generation=1, since=clock.now, state="starting", limits_unknown=2,
                            crashes=[clock.now - 5, clock.now - 3])  # fmt: skip
    sup.records[PID] = rec
    sup._start(placement(), rec, place, NAME, harness, {}, target=sup.targets["local"])
    assert (rec.state, rec.reason, rec.exit_code) == ("exited", None, None)
    assert rec.retry_at == clock.now + 40 and len(rec.crashes) == 3
    assert rec.limits_unknown == 2
    rec.crashes = [clock.now - n for n in (5, 4, 3, 2)]
    sup._start(placement(), rec, place, NAME, harness, {}, target=sup.targets["local"])
    assert (rec.state, rec.reason, rec.retry_at) == ("failed", "crash_loop", None)
    assert not any("crash loop" in line for line in logs)


# --- the Record reset on a generation change -------------------------------------------------


# A watch restart end of generation 1 whose TERM went out, its session not yet seen gone.
END = {"then": "restart", "trigger": TRIGGER, "finding": {"cause": "wait_deaf"}, "termed": True}


def lived(clock: Clock) -> supervisor.Record:
    """A generation-1 record with every field either reset touches set to a value of its own."""
    t = clock.now - 100
    return supervisor.Record(
        generation=1, since=t, state="exited", reason="hung", detail=TRIGGER, exit_code=7,
        restarts=4, crashes=[t], retry_at=clock.now + 50, sessions=2, waiting="capacity",
        hung_exits=[t], resume=True, limits_unknown=3, hung_at=t, started_at=t,
        run="working", activity_at=t, activity_read_at=t, run_next="waiting", run_next_at=t,
        waits=5, watch_restarts=[t], watch_end=dict(END, at=t),
        watch_verdict={"generation": 1}, watch_looked_at=t, watch_episode=t, watch_acted_at=t,
        watch_seen=[TRIGGER, t], finding={"cause": "unknown"}, finding_n=2,
        exit_before=["exited", "hung", TRIGGER, 7], target="local",
    )  # fmt: skip


def no_launch(sup: supervisor.Supervisor, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """`_launch` replaced by a list of the records it was called for: `_step` stops there."""
    launched: list[Any] = []

    def launch(p: Any, rec: supervisor.Record, now: float, target: Any) -> int:
        launched.append(rec)
        return 0

    monkeypatch.setattr(sup, "_launch", launch)
    return launched


KEPT_BY_BOTH = {"finding_n": 2, "hung_at": 1_800_000_000.0 - 100}


def test_a_new_generation_resets_the_record_in_full_in_step(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup, _, clock, _ = world
    rec = sup.records[PID] = lived(clock)
    launched = no_launch(sup, monkeypatch)
    sup._step(placement(generation=2), sup.targets["local"], None, None, clock.now, 0, 0)
    assert launched == [rec]  # the reset alone, nothing entered after it
    assert (rec.generation, rec.restarts, rec.crashes, rec.sessions) == (2, 0, [], 0)
    assert (rec.state, rec.reason, rec.detail, rec.exit_code) == (None, None, None, None)
    assert (rec.retry_at, rec.hung_exits, rec.resume, rec.limits_unknown) == (None, [], False, 0)
    assert rec.waiting is None and rec.exit_before is None and rec.finding is None
    assert (rec.run, rec.activity_at, rec.activity_read_at, rec.run_next, rec.run_next_at,
            rec.waits) == (None, None, None, None, None, 0)  # fmt: skip
    assert (rec.watch_restarts, rec.watch_end, rec.watch_verdict, rec.watch_looked_at,
            rec.watch_episode, rec.watch_acted_at, rec.watch_seen) == (
        [], None, None, None, None, None, None)  # fmt: skip
    assert {name: getattr(rec, name) for name in KEPT_BY_BOTH} == KEPT_BY_BOTH


def test_a_new_generation_on_an_unknown_target_resets_the_record_in_full(world: Any) -> None:
    """`_place` for a target the runner lacks: the same full reset as in `_step`, then
    `failed`. Nothing of the old generation's record stays but what both resets keep and the
    last known target (tsk-kfya5xadmn3p)."""
    sup, _, clock, _ = world
    rec = sup.records[PID] = lived(clock)
    sup._place(placement(generation=2, target="nowhere"), {}, {}, {}, clock.now)
    assert sup.records[PID] is rec
    assert (rec.generation, rec.restarts, rec.crashes, rec.sessions) == (2, 0, [], 0)
    assert rec.finding is None
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", "target_unknown")
    assert rec.since == clock.now  # entered from the reset's empty state, not from `exited`
    assert (rec.retry_at, rec.hung_exits, rec.resume, rec.limits_unknown) == (None, [], False, 0)
    assert rec.exit_code is None  # generation 1's code is gone with the reset
    assert rec.waiting is None and rec.exit_before is None
    assert (rec.run, rec.activity_at, rec.activity_read_at, rec.run_next, rec.run_next_at,
            rec.waits) == (None, None, None, None, None, 0)  # fmt: skip
    assert (rec.watch_restarts, rec.watch_end, rec.watch_verdict, rec.watch_looked_at,
            rec.watch_episode, rec.watch_acted_at, rec.watch_seen) == (
        [], None, None, None, None, None, None)  # fmt: skip
    assert rec.target == "local"  # not the unknown name
    assert {name: getattr(rec, name) for name in KEPT_BY_BOTH} == KEPT_BY_BOTH
    # The failed report carries no exit code of generation 1.
    body = sup._body(rec)
    assert (body["state"], body["observed_generation"], body["exit_code"]) == ("failed", 2, None)
    assert body["target"] == "local"


def test_a_new_generation_on_an_unknown_target_after_a_failed_one_reports_from_the_refusal(
    world: Any,
) -> None:
    """From a generation that is already `failed`/`harness_refused` (generation 1 exited with
    code 7, then lost its target), health reported: the reset leaves nothing for `enter` to
    keep, so the new failed report's `since` is the refusal's own, and neither generation 1's
    activity time nor its exit code reaches it (tsk-kfya5xadmn3p)."""
    sup, _, clock, _ = world
    t = clock.now - 100
    rec = sup.records[PID] = supervisor.Record(
        generation=1, since=t, state="failed", reason="harness_refused", detail="target_unknown",
        exit_code=7, run=None, activity_at=t, activity_read_at=t, waits=2, target="local",
        reports_health=True,
    )  # fmt: skip
    sup._place(placement(generation=2, target="nowhere"), {}, {}, {}, clock.now)
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", "target_unknown")
    assert rec.since == clock.now  # not t: the same state and reason, but a new generation
    body = sup._body(rec)
    assert (body["observed_generation"], body["since"]) == (2, supervisor.stamp(clock.now))
    assert "last_activity_at" in body and body["last_activity_at"] is None
    assert body["exit_code"] is None and "run" not in body


def test_a_failed_on_an_unknown_target_starts_nothing_until_the_next_generation(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`failed` waits for the next generation. The same generation on a known target (the
    runner restarted with the target added, say) starts nothing; the next one starts."""
    sup, _, clock, _ = world
    rec = sup.records[PID] = replace(lived(clock), watch_end=None)
    launched = no_launch(sup, monkeypatch)
    sup._place(placement(generation=2, target="nowhere"), {}, {}, {}, clock.now)
    clock.now += 10_000
    sup._step(placement(generation=2), sup.targets["local"], None, None, clock.now, 0, 0)
    assert launched == [] and rec.state == "failed" and not rec.resume
    sup._step(placement(generation=3), sup.targets["local"], None, None, clock.now, 0, 0)
    assert launched == [rec]
    assert (rec.retry_at, rec.hung_exits, rec.resume, rec.limits_unknown) == (None, [], False, 0)


def test_a_watch_end_of_the_old_generation_leaves_the_unknown_target_failed(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generation 1's restart end, its TERM sent, does not outlive the reset in `_place`
    (tsk-kfya5xadmn3p). The same generation on a known target stays `failed`/`target_unknown`:
    no `exited`/`hung`, no resume, no finding of generation 1, no restart. The next
    generation starts."""
    sup, _, clock, _ = world
    rec = sup.records[PID] = lived(clock)
    launched = no_launch(sup, monkeypatch)
    sup._place(placement(generation=2, target="nowhere"), {}, {}, {}, clock.now)
    assert rec.state == "failed" and rec.watch_end is None
    failed_since = rec.since
    for _ in range(2):  # past the first backoff step too
        clock.now += 10_000
        sup._step(placement(generation=2), sup.targets["local"], None, None, clock.now, 0, 0)
        assert (rec.state, rec.reason, rec.detail, rec.generation) == (
            "failed", "harness_refused", "target_unknown", 2)  # fmt: skip
        assert rec.since == failed_since and rec.retry_at is None and not rec.resume
        assert rec.finding is None and rec.finding_n == KEPT_BY_BOTH["finding_n"]
        assert rec.watch_restarts == [] and rec.exit_code is None
        assert launched == []
    sup._step(placement(generation=3), sup.targets["local"], None, None, clock.now, 0, 0)
    assert launched == [rec]


def test_a_tmux_collision_is_logged_once_per_generation_across_an_unknown_target(
    world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Intended with tsk-kfya5xadmn3p: the full reset in `_place` forgets the wait reason
    already logged, as every new generation does, so generation 2 logs the same collision
    again. Once per generation; the placement stays `failed` either way."""
    sup, _, clock, logs = world
    launched = no_launch(sup, monkeypatch)
    local = sup.targets["local"]
    unlabelled = tmux.Session(NAME, False, None, 4242, None, None)
    line = f"{PID}: not started yet: an unlabelled session {NAME} holds its name"

    def collisions() -> int:
        return sum("holds its name" in entry for entry in logs)

    for _ in range(2):  # generation 1, stepped twice: logged once
        sup._step(placement(), local, None, unlabelled, clock.now, 0, 0)
        clock.now += 10
    assert collisions() == 1 and logs[-1] == line
    sup._place(placement(generation=2, target="nowhere"), {}, {}, {}, clock.now)
    rec = sup.records[PID]
    assert (rec.state, rec.generation, rec.waiting) == ("failed", 2, None)
    for _ in range(2):  # generation 2, its target back, the same session there: once again
        clock.now += 10
        sup._step(placement(generation=2), local, None, unlabelled, clock.now, 0, 0)
    assert collisions() == 2 and logs[-1] == line
    assert (rec.state, rec.reason, rec.detail) == ("failed", "harness_refused", "target_unknown")
    assert launched == []


# --- "rm as the agents' user, else unlink" ---------------------------------------------------


def as_agents(monkeypatch: pytest.MonkeyPatch, code: int) -> list[list[str]]:
    ran: list[list[str]] = []

    def run(self: AsUser, argv: Any, *args: Any, **kwargs: Any) -> Any:
        ran.append(list(argv))
        return SimpleNamespace(returncode=code, stdout="", stderr="")

    monkeypatch.setattr(AsUser, "run", run)
    return ran


def test_clear_agent_file_unlinks_here_and_says_it_is_gone(tmp_path: Path) -> None:
    path = tmp_path / "limit.json"
    path.write_text("{}")
    target: Any = SimpleNamespace(as_user=AsUser())
    assert supervisor.Supervisor._clear_agent_file(path, target) is True
    assert not path.exists()
    assert supervisor.Supervisor._clear_agent_file(path, target) is True  # missing is fine


@pytest.mark.parametrize(("code", "gone"), [(0, True), (1, False)])
def test_clear_agent_file_runs_rm_as_the_agents_user_and_reads_its_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, gone: bool
) -> None:
    ran = as_agents(monkeypatch, code)
    path = tmp_path / "limit.json"
    target: Any = SimpleNamespace(as_user=AsUser("agents"))
    assert supervisor.Supervisor._clear_agent_file(path, target) is gone
    assert ran == [["rm", "-f", "--", str(path)]]


def test_clear_agent_file_lets_an_unlink_error_through(tmp_path: Path) -> None:
    (tmp_path / "dir").mkdir()
    target: Any = SimpleNamespace(as_user=AsUser())
    with pytest.raises(IsADirectoryError):
        supervisor.Supervisor._clear_agent_file(tmp_path / "dir", target)


class Gone:
    """A pickup the hub answers with 404: `_join` stops right after the credential's removal."""

    def call(self, *args: Any, **kwargs: Any) -> Any:
        raise hub.HubError("join: not_found", code="not_found", status=404)


def test_a_rejoin_unlinks_the_credential_here(world: Any) -> None:
    sup, _, _, _ = world
    sup.client = Gone()
    place = recorded(sup.cfg)
    assert place.credential.exists()
    target: Any = SimpleNamespace(as_user=AsUser())
    with pytest.raises(workspace.Refused):
        sup._join(placement(), place, "agt-3", True, target)
    assert not place.credential.exists()
    place.credential.parent.mkdir(exist_ok=True)
    with pytest.raises(workspace.Refused):  # a missing credential is fine
        sup._join(placement(), place, "agt-3", True, target)


@pytest.mark.parametrize("code", [0, 1])
def test_a_rejoin_runs_rm_as_the_agents_user_and_ignores_its_code(
    world: Any, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """Unlike `_clear_agent_file`, a failed `rm` here goes on to the pickup unsaid."""
    sup, _, _, logs = world
    sup.client = Gone()
    place = recorded(sup.cfg)
    ran = as_agents(monkeypatch, code)
    target: Any = SimpleNamespace(as_user=AsUser("agents"))
    with pytest.raises(workspace.Refused):  # the pickup's refusal, not the rm's
        sup._join(placement(), place, "agt-3", True, target)
    assert ran == [["rm", "-f", "--", str(place.credential)]]
    assert not any("rm" in line.split() for line in logs)


def test_a_join_without_rejoin_removes_nothing(world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sup, _, _, _ = world
    sup.client = Gone()
    place = recorded(sup.cfg)
    ran = as_agents(monkeypatch, 0)
    for user in (AsUser(), AsUser("agents")):
        with pytest.raises(workspace.Refused):
            sup._join(placement(), place, "agt-3", False, SimpleNamespace(as_user=user))
    assert ran == [] and place.credential.exists()


# --- the repository grant lookup -------------------------------------------------------------


class Asked(dict[str, config.RepositoryGrant]):
    """The runner's `repositories`, recording each key it is asked for."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.asked: list[str] = []

    def get(self, key: str, default: Any = None) -> Any:
        self.asked.append(key)
        return super().get(key, default)


def test_the_three_grant_lookups_read_the_normalised_repository(world: Any) -> None:
    """`_refusal` (codex without its sandbox), `_launch` (codex, its left-out parts) and
    `_context` (every start) each normalise the placement's repository and fall back to an
    empty grant."""
    sup, _, clock, logs = world
    key = "github.com/oliver-zehentleitner/maity"
    grant = config.RepositoryGrant(pull_requests=True)
    asked = Asked({key: grant})
    sup.cfg = replace(sup.cfg, repositories=asked)
    spelled = "https://GitHub.com/oliver-zehentleitner/maity.git"
    p = placement(harness="codex")
    p["workspace"] = {**p["workspace"], "repository": spelled}
    local = sup.targets["local"]
    local.sandbox["codex"] = False
    assert sup._refusal(p, local) == ("harness_refused", None)
    assert asked.asked == [key]
    local.sandbox["codex"] = True
    asked.asked.clear()
    rec = sup.records[PID] = supervisor.Record(generation=1, since=clock.now)
    recorded(sup.cfg)
    sup._launch(p, rec, clock.now, local)
    for task in list(sup.tasks.values()):
        task.join(5)
    assert asked.asked[0] == key  # `_launch`, then the start's own lookups
    assert any(f"repositories.{key}: pull_requests" in line for line in logs)
    harness = sup.cfg.harnesses["codex"]
    assert sup.cfg.local is not None
    place = workspace.locate(sup.cfg.local.workspaces, "maity", "agent-3")
    asked.asked.clear()
    assert sup._context(p, harness, place, local).grant is grant
    assert asked.asked == [key]
    asked.asked.clear()
    other = placement(workspace={**p["workspace"], "repository": REPO + "-other"})
    assert sup._context(other, harness, place, local).grant == config.RepositoryGrant()
    assert asked.asked == [key + "-other"]
