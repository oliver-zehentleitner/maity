"""Desired against actual, every TICK seconds (runner design §5.2, the reconcile table).

The connection (`serve`) hands over the placements as the hub wants them; the supervisor
compares them with the sessions tmux has and acts: start, restart after a backoff, stop with
grace, adopt a session it finds after its own restart, end a session no placement wants any
more. It reports what is actually there, one record per placement and only on a change of
(state, reason, detail, generation, restarts), each with the next `seq`, saved before it is
sent. A report the hub did not take is sent again on the next tick; one it refused as
`invalid` is not (`Supervisor._send`).

Long actions (clone, start) run as one task per placement, so a slow clone never holds up a
stop elsewhere. Everything else runs in the supervisor's own thread. `actual.json` keeps the
records across runner restarts; the sessions themselves are found again through their
`@maity_placement` and `@maity_generation` options.
"""

from __future__ import annotations

import dataclasses
import json
import math
import random
import re
import secrets
import subprocess
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from maity import clonecheck, ghpr, hub, repourl, state, textsafe
from maity.runner import gitleftovers, limitread, loop, pushserve, restart, scratchop
from maity.stamp import stamp as utc_stamp

from . import (
    adapters,
    capabilities,
    codexd,
    config,
    join,
    keeper,
    pushkey,
    scratch,
    skills,
    targets,
    venvs,
    watch,
    workspace,
)
from .asuser import AsUser, Unreachable
from .capabilities import ClaudeSeccomp
from .join import (
    DETAIL_CODE,
    STATE_MAX,
    HubRefused,
    Retry,
    _code_or_dash,
    join_detail,
    refusal_line,
)
from .private import FORGE_LOGIN as FORGE_LOGIN
from .private import MAITY_HOME_STATE as MAITY_HOME_STATE
from .private import MAITY_OUTSIDE_HARNESSES as MAITY_OUTSIDE_HARNESSES
from .private import other_credentials as other_credentials
from .private import other_scratches as other_scratches
from .private import private_paths as private_paths
from .targets import Target
from .tmux import IDLE, WAITING, WORKING, Session, Tmux, TmuxError, session_name

TICK = 5.0
PICKUP_RETRY = 15.0
# Logged at the start of a placement whose hub sends no `keep_the_why` field (§15.5).
NO_SKILL_FIELD = (
    "the hub names no Keep the Why skill on placements (a hub of 0.1.0a10 or older), so this "
    "runner delivers none; where the project uses Keep the Why, install the skill by hand for "
    'the agents\' user (docs/runners.md, "The Keep the Why skill") or update the hub'
)
RUNNING_AFTER = 10.0  # a process alive this long is `running`
# Codex's folder prompt at an interactive start (Codex 0.169, tui/src/onboarding): the
# runner answers only its restricted choice, looked for this long after the start.
FOLDER_PROMPT = "Folder access"
OPEN_RESTRICTED = "Open restricted"
TRUST_FOLDER = "Trust and continue"
FOLDER_PROMPT_WITHIN = 180.0
# The harnesses whose run without their OS sandbox is reported (`sandbox_unavailable`): those
# whose allowlist relies on it. Codex's sandbox is its whole confinement and is checked apart.
UNCONFINED_REPORTED = ("claude-code", "antigravity")


def running_detail(unconfined: bool, skill_missing: bool) -> str | None:
    """The detail a start reports with `running` (§15.7): one code only, so a session without
    its sandbox says that first; a missing Keep the Why skill only after (req-b3q6ttwgrp1v)."""
    if unconfined:
        return "sandbox_unavailable"
    return "keep_the_why_unavailable" if skill_missing else None


KILL_AFTER = 10.0  # from SIGTERM to kill-session
PUSH_RETRY = 60.0  # before a push key's agent that could not be ended is tried again
ACTUAL_FILE = "actual.json"
# The random leaf names the runner chose for each agy `/tmp` scratch (workspace layout): the
# name is not the placement id, so the runner keeps the names here to find each placement's own
# scratch again for removal on close and across a runner restart. Its own file, not the clone's,
# which the agent can write.
TMP_NAMES_FILE = "tmp_scratch.json"
# placement id -> leaves under the per-user `/tmp` parent an earlier start could not remove,
# retried at every start and at the close, so a failed removal orphans nothing (review A1769).
TMP_STALE_FILE = "tmp_scratch_stale.json"
APPROVED_FILE = "approved.json"
ADVERTISE_EVERY = 60.0  # at most one PATCH /runner for a changed `running` per this
SIZE_EVERY = 600.0  # a placement's clone and scratch are measured at most this often
# After a failed measure, wait this long before retrying. TICK is 5 s and
# scratch.size can block up to SIZE_TIMEOUT (60 s); retrying a failed `du` on
# every tick would stall the supervisor if `du` keeps timing out. SIZE_EVERY
# (10 min) is too long for a transient failure (path churn, or a first measure
# while the start task is still writing). 30 s is a few ticks later, well under
# SIZE_EVERY, and a timeout is not retried the moment it returns.
SIZE_RETRY = 30.0
LIVE = ("starting", "running", "stopping")
# The idle check of an interactive session (§15.14): a pane is read at most once per IDLE_EVERY;
# the minutes come from the placement's `health.settings`, these are the contract's defaults.
IDLE_EVERY = 60.0
HANG_AFTER_MINUTES = 30
REPLY_WITHIN_MINUTES = 10
TYPED_TRIES, TYPED_PAUSE = 10, 0.2  # up to 2 s for the nudge's line to show in the pane
NUDGE_CAP = 3  # nudges answered in a row without a `maity wait`: the next quiet spell ends it
NUDGE_LINE = (
    "maity-runner: you have not been listening for a while: no `maity wait` ran and nothing "
    "changed on this screen. Run `maity resume` if you lost track, then go back to your wait "
    "loop."
)
# The runner's watch (§15.14): how long work below the harness counts as work while the hub
# says the session is not listening, until the hub carries `health.settings`.
TOOL_CALL_MAX_MINUTES = 120
# A supervised run's activity file is read at most once per ACTIVITY_READ; `last_activity_at`
# alone moves a report at most once per ACTIVITY_EVERY (§15.14: at most once a minute).
ACTIVITY_READ, ACTIVITY_EVERY = 30.0, 60.0
# What an activity file may hold (`_activity_read`): no time before 2020-01-01 UTC, no
# count of breaks a loop could not reach.
ACTIVITY_FLOOR, ACTIVITY_WAITS_MAX = 1577836800.0, 2**31 - 1
# How far past a trigger's moment a placements read must have started to count as fresh: the
# hub's `server_time` has whole seconds, so the clock offset may move by up to one second
# between the read and the check (Gemini A2049).
FRESH_MARGIN = 1.0
# What the watch's line says it found, per cause: the runner's own words (§15.7).
CAUSE_WORDS = {
    "harness_exited": "the harness is gone",
    "not_waiting": "nothing runs below the harness",
    "wait_deaf": "a maity wait runs",
    "never_joined": "no session of its credential started",
    "usage_limit": "the harness stopped for its provider's limit",
    "login_invalid": "the harness's login is needed",
    "unknown": "no known cause",
}
LIMIT_BACKOFF = 15 * 60.0  # reset_unknown: 15 min, doubling ...
LIMIT_BACKOFF_MAX = 2 * 3600.0  # ... up to 2 h
HARNESS_ID = re.compile(r"^[a-z0-9-]{1,40}$")


def valid(p: Any) -> bool:
    """The fields the runner builds paths, names and URLs from, checked before any use."""
    if not isinstance(p, dict):
        return False
    space = p.get("workspace")
    generation = p.get("generation")
    return (
        isinstance(p.get("id"), str)
        and clonecheck.PLACEMENT_ID.fullmatch(p["id"]) is not None
        and isinstance(p.get("project"), str)
        and workspace.FULL_NAME.fullmatch(p["project"]) is not None
        and isinstance(p.get("project_id"), str)
        and workspace.TOKEN.fullmatch(p["project_id"]) is not None
        and isinstance(p.get("project_aliases", []), list)
        and all(
            isinstance(a, str) and workspace.FULL_NAME.fullmatch(a) is not None
            for a in p.get("project_aliases", [])
        )
        and isinstance(generation, int)
        and not isinstance(generation, bool)
        and generation >= 1
        and p.get("desired") in ("running", "stopped")
        and isinstance(space, dict)
        and isinstance(space.get("clone"), str)
        and workspace.TOKEN.fullmatch(space["clone"]) is not None
        and isinstance(p.get("harness"), str)
        and HARNESS_ID.fullmatch(p["harness"]) is not None
        and _count(p.get("seq", 0))
        and _count(p.get("stop_grace_seconds", 0))
        and p.get("stop_grace_seconds", 0) <= 900
        and isinstance(p.get("agent", {}), dict)
        and all(
            v is None or (isinstance(v, str) and len(v) <= 100)
            for v in ((p.get("agent") or {}).get("id"), (p.get("agent") or {}).get("handle"))
        )
    )


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def agent_dir_for(as_user: AsUser, agent_files: Path, placement: str) -> Path:
    """`<agent files>/agents/<placement>`, made as the agents' user: `agents/` made and kept
    0700 by the runner itself, since a mkdir with parents gives the mode to the last directory
    only, so under a umask of 002 it would be 0775, which `maity gh`'s lead commands refuse
    (`ghpr.owned_layout`, review A1758 of #2054); an older runner's 0775 is tightened."""
    agents = agent_files / "agents"
    as_user.mkdir(agents)
    as_user.tighten(agents)
    agent_dir = agents / placement
    as_user.mkdir(agent_dir)
    return agent_dir


def stamp(moment: float | None) -> str | None:
    if moment is None:
        return None
    return utc_stamp(moment)


def _shown(value: Any) -> str:
    """A value from the agents' side in one line of the runner's log: cleaned, at most 200
    characters."""
    return textsafe.inline(str(value))[:200]


def _when(mtime: Any) -> str:
    """An mtime from the agents' side as a UTC stamp, or `unknown` for anything that is no
    int (a bool included) or lies outside what a date can hold."""
    if not isinstance(mtime, int) or isinstance(mtime, bool):
        return "unknown"
    try:
        return utc_stamp(mtime)
    except (ValueError, OverflowError, OSError):
        return "unknown"


def _activity_read(data: Any, now: float) -> tuple[str, float | None, int] | None:
    """The loop's activity file as the agents' side left it (loop.Activity): `run`, open or
    waiting; `last_activity_at`, null or a finite time from ACTIVITY_FLOOR on, clamped to
    `now`; `waits`, an integer from 0 to ACTIVITY_WAITS_MAX. None when any of them is not
    so, or the file holds anything else: nothing is taken from it then."""
    if not isinstance(data, dict) or set(data) != {"run", "last_activity_at", "waits"}:
        return None
    run, at, waits = data["run"], data["last_activity_at"], data["waits"]
    if run not in ("open", "waiting"):
        return None
    if not isinstance(waits, int) or isinstance(waits, bool):
        return None
    if not 0 <= waits <= ACTIVITY_WAITS_MAX:
        return None
    if at is None:
        return run, None, waits
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    try:
        moment = float(at)
    except OverflowError:  # an integer past what a float holds
        return None
    if not math.isfinite(moment) or not ACTIVITY_FLOOR <= moment:
        return None
    return run, min(moment, now), waits


def _refuse_constant(name: str) -> Any:
    """`json.loads`'s hook for NaN and the infinities, which no file of the loop holds."""
    raise ValueError(f"not a JSON number: {name}")


def _entries(value: Any, most: int) -> list[dict[str, Any]]:
    """The dicts in a list from the agents' side, at most `most` of them (a forged answer
    cannot flood the log); nothing for any other value."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)][:most]


def _known(value: Any, known: tuple[str, ...], other: str) -> str:
    """A word from the agents' side's answer only when it is one of `known`; `other` for
    anything else, which is never logged as it came."""
    return value if isinstance(value, str) and value in known else other


def _shown_size(value: Any) -> str:
    """A size from the agents' side: a non-negative int (not a bool, `_count`), else
    `unknown`."""
    return str(value) if _count(value) else "unknown"


@dataclass(frozen=True)
class GateView:
    """What the start gate decided on for one harness: its probe and its sandbox. The
    launch uses the same view, so a tool the keeper swaps in between (§15.16) never starts
    under the other binary's sandbox decision."""

    found: capabilities.Probe | None
    sandbox: bool
    held: bool

    @staticmethod
    def of(target: Target, harness_id: str) -> GateView:
        return GateView(
            target.probes.get(harness_id),
            target.sandbox.get(harness_id, False),
            harness_id in target.held,
        )


@dataclass
class Record:
    """What the runner knows about one placement; persisted in actual.json."""

    generation: int = 0
    state: str | None = None
    reason: str | None = None
    detail: str | None = None
    exit_code: int | None = None
    restarts: int = 0
    crashes: list[float] = field(default_factory=list)
    retry_at: float | None = None
    started_at: float | None = None
    since: float = 0.0
    deadline_at: float | None = None
    kill_at: float | None = None
    session_hint: str | None = None
    seq: int = 0
    acked: list[Any] | None = None
    pending: dict[str, Any] | None = None
    waiting: str | None = None  # why nothing is done yet, logged once (join: R4, adapter: R5)
    joined_generation: int | None = None  # the generation this runner last joined for
    target: str | None = None  # where it runs; kept, so a `target: null` placement stays put
    limits_unknown: int = 0  # provider limits in a row without a reset time (§15.7 backoff)
    # The idle check of an interactive session (§15.14): when it was last read, a hash of
    # its pane then, since when it is quiet, when it was nudged, when it was ended for it.
    idle_checked_at: float | None = None
    pane: str | None = None
    quiet_since: float | None = None
    nudged_at: float | None = None
    hung_at: float | None = None
    hung_exits: list[float] = field(default_factory=list)  # for the crash cap (§15.14)
    binary: str | None = None  # the harness binary this session started with (§15.16)
    # Its OS sandbox as the start gate decided (GateView); None for a record from before.
    sandbox: bool | None = None
    # The placement names a Keep the Why skill and this start went without it (skills.py):
    # reported with `running` as `keep_the_why_unavailable` (§15.7).
    skill_missing: bool = False
    # The copy this start got (skills.key), so `gc --skills` keeps it while the session runs,
    # even after the hub names another commit; None when it started without one.
    skill_key: str | None = None
    # Whether `skill_key` is this record's start's own answer; False for a session adopted from
    # before (a state directory made anew, a record from before the field): its copy is unknown,
    # and while it runs no copy is replaced (`_skill`, the review of #2669).
    skill_known: bool = False
    resume: bool = False  # the next start resumes the harness's session (after `hung`)
    # Fresh sessions started in this generation (§15.7 `sessions`), and whether the hub reads
    # them: one whose placement carries `fresh_session` (§15.6) takes the field in a report.
    sessions: int = 0
    reports_sessions: bool = False
    nudges: int = 0  # nudges answered since a `maity wait` was last seen
    unsent: bool = False  # the nudge's line is typed but did not show yet: Enter waits for it
    left_typed: bool = False  # a dropped nudge's line may still sit in the input: not again
    # The sizes of its clone and its scratch as last measured (§15.5), for `maity-runner
    # status`; None until measured or where there is none.
    clone_bytes: int | None = None
    scratch_bytes: int | None = None
    sized_at: float | None = None
    # Last attempt to measure, success or failure. sized_at is only the last
    # success; a failure uses this plus SIZE_RETRY so the next tick does not
    # run `du` again immediately.
    size_tried_at: float | None = None
    # Where this start's scratch was made (tsk-c7zzd440x8pn): `holder` under `<root>/.scratch`,
    # `former` in the project's own `.scratch`, None for none or a record from before the
    # holder. A Claude Code session not started in the holder does not deny it
    # (_note_former_layout).
    scratch_layout: str | None = None
    # The read rules this start's Claude Code sandbox was given (tsk-667qbcp9ea4e;
    # adapters.read_rules): `root` with the workspaces root hidden and its own clone and scratch
    # opened again, None for a start with no Claude Code sandbox or a record from before. A
    # running session keeps the rules it was started with (_note_earlier_rules).
    read_rules: str | None = None
    # Codex's folder prompt at an interactive start: None while looked for, else `answered`,
    # `left` (a prompt the runner does not answer, until it is gone) or `none` (not seen in
    # time, or gone).
    folder_prompt: str | None = None
    # The runner's watch (§15.14): its restarts within `retry_window_minutes`; an end it began
    # ({at, then, trigger, finding}, `then` one of restart, held, auth); the diagnosis a worker
    # left for the tick; when it last looked; the quiet spell (`not_listening_since`) a
    # not_waiting nudge handled; the [trigger, episode] it reported with someone attached.
    watch_restarts: list[float] = field(default_factory=list)
    watch_end: dict[str, Any] | None = None
    watch_verdict: dict[str, Any] | None = None
    watch_looked_at: float | None = None
    watch_episode: float | None = None
    watch_seen: list[Any] | None = None
    # Since when the runner watches this session: the run's start for one it started (equal
    # to `started_at`), the adoption for one it found after its own restart, whose start it
    # does not know. The not_listening grace counts from it at the earliest, so an upgrade
    # does not act on every already-quiet session at once (the lead, seq 189230).
    watch_since: float | None = None
    watch_joined: bool = False  # a session of this run was seen: no never_joined for it
    # When the watch last acted on this run's session (a nudge, a TERM): the next decision
    # waits for facts read after it (ops' live check on 067c7e0e).
    watch_acted_at: float | None = None
    # The quiet spell (`not_listening_since`) the watch last sent a diagnostic for: one per
    # spell, whatever the watch then does about it (`_react`, cli/context/runner.md).
    diag_episode: float | None = None
    # The finding the next report carries (§15.7), how many were filed (in the report's key,
    # so a finding alone makes a report), and whether the hub takes one (`session` carried).
    finding: dict[str, Any] | None = None
    finding_n: int = 0
    reports_finding: bool = False
    finding_refused: int = 0  # the finding_n the hub refused once: a second refusal drops it
    # A supervised run's activity (§15.14), read from the loop's file, and whether the hub
    # takes it: one whose placements carry `health` takes `run` and `last_activity_at`.
    run: str | None = None
    activity_at: float | None = None
    activity_read_at: float | None = None
    reports_health: bool = False
    # The loop's count of its breaks between runs last read, and the `run` that follows a
    # `waiting` held until a report of it is settled (`_activity`), with its own time: a break
    # between two reads still reaches the hub, which opens a new run on the next `open`.
    waits: int = 0
    run_next: str | None = None
    run_next_at: float | None = None

    # The start could not remove the activity file an earlier run left: nothing of it is
    # taken for this run (`_activity`).
    activity_stale: bool = False
    # The exit a `pending` waits after, [state, reason, detail, exit_code] as `pending`
    # overwrote them: a start from it is one after an exit, held while flapping (`_hold`).
    # None for a first start, a start after a stop or a new generation.
    exit_before: list[Any] | None = None
    # A Codex placement whose start offered a push key: what the tick hands `pushserve` to
    # serve its push requests (`_serve_pushes`), {"target", "clone", "device", "inode",
    # "records", "path"}, the clone's `.git` as that start found it. None for every other
    # start, and from the moment a new start is decided. Saved, so a runner restarted beside a
    # live session goes on serving it.
    push_channel: dict[str, Any] | None = None

    def forget_activity(self) -> None:
        """No run read yet: a new start (its loop counts afresh), or a new generation."""
        self.run = self.activity_at = self.activity_read_at = None
        self.run_next = self.run_next_at = None
        self.waits = 0

    def new_generation(self, generation: int) -> None:
        """A new generation, where the placement is stepped (`_step`) and where its target is
        one the runner lacks (`_place`): its counts, its state, its activity and everything
        the watch counted or found start over. `target` is kept: `_step` sets it, and `_place`
        leaves the last known one (not the unknown name) for the report."""
        self.generation, self.restarts, self.crashes, self.retry_at = generation, 0, [], None
        self.hung_exits, self.resume, self.sessions = [], False, 0
        self.forget_activity()
        self.state = self.reason = self.detail = None
        self.waiting = None
        self.exit_code = None
        self.limits_unknown = 0
        # The watch counts over again, and nothing it found is the new generation's.
        self.watch_restarts, self.watch_end, self.watch_verdict = [], None, None
        self.watch_looked_at = self.watch_episode = self.watch_acted_at = None
        self.diag_episode = None
        self.watch_seen, self.finding = None, None
        self.exit_before = None

    def waiting_taken(self) -> bool:
        """Whether the last report the hub settled (took, or refused for good) said `run:
        waiting`, with no newer report pending."""
        tail = self.acked[-1] if self.acked else None
        settled = isinstance(tail, list) and tail[:2] == ["health", "waiting"]
        return settled and self.pending is None

    def calm(self) -> None:
        """Forget the idle check: a new start, or an agent that is listening again."""
        self.idle_checked_at = self.pane = self.quiet_since = self.nudged_at = None
        self.nudges, self.unsent, self.left_typed = 0, False, False

    def key(self) -> list[Any]:
        # Not `sessions`: it moves only at a start, between `starting` and `running`, and the
        # report of `running` carries it; a key of its own would send `starting` twice.
        # A finding moves it too, only once there is one: a record from before keeps its key.
        key = [self.state, self.reason, self.detail, self.generation, self.restarts]
        key = [*key, self.finding_n] if self.finding_n else key
        # A held exit (a flapping placement, `_hold`) is reported again, now with `retry_at:
        # null`, though its state, reason and detail are those of the backoff before it.
        key = [*key, "held"] if self.state == "exited" and self.retry_at is None else key
        # The activity last, as one item, so a change of it alone is told apart (`quiet`).
        return [*key, ["health", self.run, self.activity_at]] if self.reports_health else key

    def quiet(self) -> bool:
        """Whether the next report differs from the last one taken in its activity alone, which
        writes no line of the runner's log."""

        def bare(key: list[Any]) -> list[Any]:
            tail = key[-1] if key else None
            return key[:-1] if isinstance(tail, list) and tail[:1] == ["health"] else key

        return self.acked is not None and bare(self.key()) == bare(self.acked)

    def enter(self, now: float, state_: str, reason: str | None = None, **fields: Any) -> None:
        if (state_, reason) != (self.state, self.reason):
            self.since = now
        self.state, self.reason = state_, reason
        self.detail = fields.pop("detail", None)
        if state_ != "running":  # no run is open (§15.7); the next start's loop says so again
            self.run = self.run_next = self.run_next_at = None
        if state_ not in ("exited", "failed", "stopped", "rate_limited"):
            self.exit_code = None
        for name, value in fields.items():
            setattr(self, name, value)


Log = Callable[[str], None]


def changed(pid: str, rec: Record) -> str:
    """The log line for a placement's new reported state: codes and numbers only, so no
    URL, join code or credential can reach it."""
    return f"{pid}: {_state_text(rec)}"


def _state_text(rec: Record) -> str:
    words = [w for w in (rec.state, rec.reason, rec.detail) if w]
    restarts = f", restart {rec.restarts}" if rec.restarts else ""
    return f"{' '.join(words)} (generation {rec.generation}{restarts})"


def _final_exit(code: int | None) -> bool:
    """A supervised loop's final exit, which `Supervisor._exited` decides apart from the
    restart policy: a revoked credential, the hot loop, a folder refusal. The limit exits
    are not here: the watch decides them as `usage_limit`, after `login_invalid`."""
    return code in (loop.EXIT_REVOKED, loop.EXIT_HOT_LOOP, *loop.EXIT_FOLDER.values())


def _minutes(value: Any, default: int) -> float:
    """A `health.settings` value in seconds: an integer from 1 to 1440 (§15.14), else the
    default."""
    good = isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 1440
    return float(value if good else default) * 60


def _size_due(rec: Record | None, now: float) -> bool:
    """Whether this placement's clone and scratch should be measured at `now`.

    A successful measure waits SIZE_EVERY from sized_at. A failed measure (or
    one that has never succeeded) waits SIZE_RETRY from the last attempt, so a
    transient `du` failure is retried well before the ten-minute cadence, and a
    60 s timeout is not retried on every tick.
    """
    if rec is None:
        return False
    if rec.sized_at is not None and (
        rec.size_tried_at is None or rec.size_tried_at <= rec.sized_at
    ):
        return now - rec.sized_at >= SIZE_EVERY
    return rec.size_tried_at is None or now - rec.size_tried_at >= SIZE_RETRY


@dataclass
class Supervisor:
    cfg: config.Config
    backend: Tmux | None  # the local target's tmux server; None on the ssh backend
    client: hub.Client | None
    log: Log
    probes: dict[str, capabilities.Probe]
    now: Callable[[], float] = time.time
    rand: Callable[[], float] = random.random
    pause: Callable[[float], None] = time.sleep
    desired: list[dict[str, Any]] = field(default_factory=list)
    synced: bool = False  # the hub's placements have been read at least once
    records: dict[str, Record] = field(default_factory=dict)
    tasks: dict[str, threading.Thread] = field(default_factory=dict)
    orphans: dict[str, float] = field(default_factory=dict)
    # A session of a placement this runner no longer has is still running (its grace, `_orphans`):
    # its record is gone, so the copy it reads is not known (`_skill`).
    orphans_live: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)
    first_tick: bool = True  # until the first tick after the hub's placements were read
    capabilities: dict[str, Any] | None = None  # for PATCH /runner when `running` changes
    advertised_at: float = 0.0
    advertised_counts: dict[str, int] = field(default_factory=dict)
    # A reconnect bumps `invalidation_gen`; a successful live-count advertise records the
    # generation it sent for in `advertised_gen`. They differ exactly while a reconnect's
    # resend is still owed, which forces `_advertise` to send whatever the count is and gates
    # the commit against a race.
    invalidation_gen: int = 0
    advertised_gen: int = 0
    targets: dict[str, Target] = field(default_factory=dict)
    target_errors: dict[str, str] = field(default_factory=dict)  # the last one logged
    # The placements the hub reads as closed (`GET /runner/placements?closed=true`), and those
    # whose scratch is gone since this service started (§15.5).
    closed_placements: list[dict[str, Any]] = field(default_factory=list)
    scratch_cleared: set[str] = field(default_factory=set)
    # target name -> the running Claude Code placements last logged as still on the former
    # scratch layout there (`_note_former_layout`), so the line is written once per change.
    former_noted: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # target name -> the running Claude Code placements last logged as still on the read rules
    # they were started with (`_note_earlier_rules`), so the line is written once per change.
    earlier_rules_noted: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # (placement id, target name, workspaces root) whose start in the holder already asked for
    # the Codex daemon left in the former-layout home there, in this runner process
    # (_stop_former_codex_daemon, tsk-51ee14fexd7f). Kept here, never in the saved Record (A3094);
    # a placement's entries go with its record.
    former_codexd_checked: set[tuple[str, str, str]] = field(default_factory=set)
    # The push key's agents (pushkey.py), on local targets only: none is ever begun on an ssh
    # host (pushkey.excluded), so nothing here holds, asks or ends anything on one.
    #
    # One state per (placement id, target name), in `push_held`, `push_ending` and
    # `push_retry`. Every read and every change of it happens under `self.lock`, the one lock
    # of this state; no call on the agents' side (pushkey.*) is made while it is held, and
    # none of them waits for another placement. The state says who alone may touch the
    # placement's agent directory:
    #
    #   absent        nothing of a push key is there, as far as a trustworthy look said (never
    #                 begun; a stop that removed the directory; the probe's "no", never a call
    #                 that failed). Nobody touches the directory.
    #   starting      `push_held[k] is None`. A start was decided and is in flight. Only that
    #                 start's thread touches the directory: `_push_key` (a former agent ended,
    #                 a new one begun) and `_push_rollback` (its own agent ended again).
    #   settled at N  `push_held[k] == N`. No start is in flight; the directory may hold an
    #                 agent. N is the reading of the sessions current when the start was over
    #                 (0: a former run's). Only a reading numbered above N judges it.
    #   ending        settled, and k in `push_ending`: the tick's thread claimed it and is
    #                 ending the agent. Only that call touches the directory.
    #   `push_retry[k] = T` beside settled: an end failed; no end is tried before T.
    #
    #   absent or settled -> starting   `_launch`, when the start is decided (`_push_claim`)
    #   starting -> settled at N        the start's thread, when it is over, however it ends
    #                                   (`_run_start` -> `_push_settled`); or `_launch`
    #                                   itself, when that thread could not be started
    #   starting -> absent              the start's thread, after its own stop saw nothing
    #                                   left (`_push_key` for a placement that gets no key,
    #                                   `_push_rollback`)
    #   settled -> ending               the tick's thread (`_stop_push_agent`: the sweep
    #                                   `_end_push_agents` and the close `_clear_scratch`),
    #                                   decided from the state as it is under the lock at
    #                                   that moment, never from a list made earlier
    #   ending -> absent                the same call, after pushkey.stop saw nothing left
    #   ending -> settled, retry at T   the same call, after a stop that failed or could not
    #                                   see the agent end
    #   absent -> settled at 0          `_read_push_agents`, once per target and run
    #
    # So an end never runs beside a start of the same placement: an end claims only a settled
    # entry, a start is claimed only by `_launch`, both under the lock, and both on the tick's
    # thread. A close is put off while the entry is starting or ending (`_clear_scratch`
    # leaves the placement uncleared and comes back next tick). An entry is dropped only by
    # the three arrows into "absent". `push_reading`: the number of the tick's reading of the
    # sessions, counted before they are read.
    #
    # None of this decides whether a session may start: that is read from the disk at each
    # start, by the start itself (`_push_key`). A start that offers no key looks at its
    # placement's record and empties it, or fails; `push_fresh` only says which starts need
    # no second look, at an agent's directory the state knows is not there.
    push_held: dict[tuple[str, str], int | None] = field(default_factory=dict)
    push_fresh: set[tuple[str, str]] = field(default_factory=set)
    push_ending: set[tuple[str, str]] = field(default_factory=set)
    push_reading: int = 0
    push_read: set[str] = field(default_factory=set)
    push_retry: dict[tuple[str, str], float] = field(default_factory=dict)
    # A Codex placement's push requests (`_serve_pushes`, maity.runner.pushserve): at most one
    # worker per placement, so a push of up to pushserve.OP_TIMEOUT never holds the tick or
    # another placement; the last thing said about each, so a failure is logged once per change.
    push_serving: dict[str, threading.Thread] = field(default_factory=dict)
    push_said: dict[str, str] = field(default_factory=dict)
    # One lock per placement around each op on its clone's `.git/maity`: a worker's serve or
    # clear, and a Codex start's `pushserve.start` (`_push_lock`), so a clear never runs beside
    # a start's mark.
    push_locks: dict[str, threading.Lock] = field(default_factory=dict)
    # Channels no session serves any more, each to be cleared once by the placement's worker
    # (`_close_channels`): handed over from the Record when its session is gone, when a new
    # start is decided, when a start fails and when the placement is closed (`_push_retire`).
    # Kept outside the Record, so a closed placement's channel is cleared too. While a
    # placement has one, or a worker, no new start of it begins (`_push_hold_start`).
    push_pending: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Targets whose scratch layout could not be told, each logged once with its cause until an
    # answer comes (_host_layout; review A2069).
    layout_unknown: set[str] = field(default_factory=set)
    # placement id -> the random leaf name of its agy `/tmp` scratch (TMP_NAMES_FILE).
    scratch_names: dict[str, str] = field(default_factory=dict)
    # placement id -> earlier leaves not yet removed (TMP_STALE_FILE).
    scratch_stale: dict[str, list[str]] = field(default_factory=dict)
    # Serialises the TMP_NAMES_FILE write: `_save_scratch_names` holds it across snapshot + write,
    # so two start threads (or a start and a tick) never race a stale snapshot over a fresh one.
    scratch_names_lock: threading.Lock = field(default_factory=threading.Lock)
    # Held across a snapshot of the records and its write (save), so a `_start` worker's save
    # before its session starts is never overwritten by an older snapshot (the review of #2093).
    records_save_lock: threading.Lock = field(default_factory=threading.Lock)
    # What `capabilities.agy_sandbox` answered, per target name and agy binary, for the
    # service's lifetime as the Codex sandbox probe is: after any host change that bears on it
    # (AppArmor or agy's profile, a sysctl, a container's seccomp), restart the runner
    # (tsk-xjy2d5617sar).
    agy_sandbox: dict[tuple[str, str], str] = field(default_factory=dict)
    # The runner's own lines about each placement, for a finding's `log` (§15.7, "The runner's
    # log lines"): in memory only, dropped when the placement is closed.
    notes: watch.Notes = field(default_factory=watch.Notes)
    # The watch (§15.14): its diagnosis workers, one per placement at most (the login probe
    # can take 30 s, and the tick holds the lock); the hub's clock minus this one, from
    # `server_time` (§15.8); the login probe (keeper.login_state; replaced in tests).
    watching: dict[str, threading.Thread] = field(default_factory=dict)
    hub_offset: float = 0.0
    login: Callable[[str, str | None, AsUser, str | None], str] = keeper.login_state
    # When the request that last read the placements, and with them each `session`, started
    # (this supervisor's clock, `now`; `_fresh` puts it in hub time), and since when the watch
    # wants a fresh read (None: it wants none): it acts on a trigger only with facts read after
    # the trigger began to hold (ops' live check: a join wakes no runner). Only a read that
    # started at or after that moment answers the request (`update`).
    facts_read_at: float | None = None
    wants_read_after: float | None = None

    def __post_init__(self) -> None:
        if not self.targets and self.cfg.local is not None and self.backend is not None:
            self.targets = {"local": targets.local(self.cfg, self.probes, self.backend)}

    # --- the runner's own lines about a placement (§15.7) -----------------------------------

    def note(self, pid: str, text: str, log: bool = True) -> None:
        """Keep `<pid>: <text>` among the placement's notes, the only lines a finding's `log`
        takes, and write it to the service log unless `log` is false (where the log already
        has its own line for the event). `text` is the runner's own: fixed wording, codes,
        numbers, timestamps and the names it gave (harness, mode, target). A value from the
        agents' side (a path, a branch, an exception's text) goes in only as a placeholder
        (`<path>`, `<branch>`, `<error>`), never as itself."""
        line = self.notes.add(pid, self.now(), text)
        if log:
            self.log(line)

    def _pid_of(self, rec: Record) -> str | None:
        """The placement a record belongs to; never from a session's tmux label, which the
        agents' side can set."""
        with self.lock:
            return next((pid for pid, r in self.records.items() if r is rec), None)

    # --- the runner's watch (§15.14, "The runner's watch") ----------------------------------

    def clock(self, server_time: Any) -> None:
        """Take the hub's `server_time` (§15.8: the `hello` packet, each `/runner/events`
        answer): the watch measures in hub time. A value not in the wire form changes
        nothing."""
        offset = watch.offset_from(server_time, self.now())
        if offset is not None:
            with self.lock:
                self.hub_offset = offset

    @staticmethod
    def _resting(p: dict[str, Any]) -> bool:
        """Paused or dormant (§15.8 `session`): neither the watch nor the own check acts."""
        facts = watch.session_facts(p)
        return facts is not None and facts.resting

    def _trigger_now(
        self, p: dict[str, Any], rec: Record, now: float
    ) -> tuple[str | None, watch.SessionFacts | None, Any]:
        """The trigger that holds now, the facts it was read from, and its episode (the
        quiet spell's start for `not_listening`, the run's start for `never_joined`)."""
        facts = watch.session_facts(p)
        settings = self.cfg.limits.watch
        run = None if rec.started_at is None else rec.started_at + self.hub_offset
        if (
            run is not None and facts is not None and facts.started_at is not None
            and facts.started_at >= math.floor(run)
        ):  # fmt: skip
            # A session of this run was seen once: never_joined stays off for the rest of the
            # run, whatever a later read says at the edge of a second (Codex A1940).
            rec.watch_joined = True
        trigger_ = watch.trigger(
            facts,
            interactive=p.get("mode") == "interactive",
            run_started=None if rec.watch_joined else run,
            watched_since=None if rec.watch_since is None else rec.watch_since + self.hub_offset,
            hub_now=now + self.hub_offset,
            grace=settings.not_listening_grace_minutes * 60.0,
            join_within=settings.join_within_minutes * 60.0,
        )
        episode = None
        if facts is not None:
            episode = (
                facts.not_listening_since if trigger_ == watch.NOT_LISTENING else rec.started_at
            )
        return trigger_, facts, episode

    def _fresh(self, rec: Record, trigger_: str, facts: watch.SessionFacts) -> bool:
        """Whether the placements were read after `trigger_` began to hold (hub time): for
        `never_joined` the run's start plus `join_within_minutes`, for `not_listening` the
        later of the quiet spell's start and `watch_since`, plus the grace. Only such facts
        can show a join or a renewed listen that happened after the trigger's moment. The read
        must also have started after the watch's own last action on the session (a nudge, a
        TERM, `watch_acted_at`): what the agent did about it shows only in facts read since.

        Both sides are put in hub time with the offset as it is now, so one offset is used for
        both (Gemini A2049); the read's stamp is kept on this supervisor's own clock. The hub's
        `server_time` has whole seconds, so the offset may be off by up to one second between
        two readings: a read counts as fresh only `FRESH_MARGIN` past the moment, so a read
        taken just before it never passes for one taken after."""
        if self.facts_read_at is None:
            return False
        read = self.facts_read_at + self.hub_offset
        settings = self.cfg.limits.watch
        if trigger_ == watch.NEVER_JOINED:
            if rec.started_at is None:
                return False
            began = rec.started_at + self.hub_offset + settings.join_within_minutes * 60.0
        else:
            since = facts.not_listening_since
            if since is None:
                return False
            # The same "later of" as the trigger and the quiet clamp: `watch_since`, else the
            # run's start (Gemini A2049).
            watched = rec.watch_since if rec.watch_since is not None else rec.started_at
            if watched is not None:
                since = max(since, watched + self.hub_offset)
            began = since + settings.not_listening_grace_minutes * 60.0
        if rec.watch_acted_at is not None:
            # And after the watch's own last action on the session: facts read before a nudge
            # cannot show the `maity wait` it brought back (ops' live check on 067c7e0e).
            began = max(began, rec.watch_acted_at + self.hub_offset)
        return read >= began + FRESH_MARGIN

    @staticmethod
    def _drop_unsent_end(rec: Record) -> None:
        """An end the watch decided but sent no TERM for yet is dropped, with no finding: a
        session that exits or vanishes before the TERM ended on its own and goes to the exit
        handling as if the watch had never decided (its final exits, the crash count); after a
        runner restart, an adopted session is watched afresh. An end whose TERM went out is
        kept, so its kill and its entry still follow. Ends from before `termed` were sent."""
        if rec.watch_end is not None and not rec.watch_end.get("termed", True):
            rec.watch_end = None

    def _abort_end(self, pid: str, rec: Record, verdict: dict[str, Any], why: str) -> bool:
        """An end the watch began is not carried to the kill: the session stays, and the
        finding is reported once on a `running` report. Its restart was never counted
        (`_watch_ended` counts one only once the session is gone)."""
        rec.watch_end = None
        line = f"{self._watch_words(verdict)}: the end is called off, {why}"
        return self._file(pid, rec, verdict, line)

    def _watch(
        self, p: dict[str, Any], rec: Record, session: Session, target: Target, now: float
    ) -> bool:
        """The watch's pass over a placement whose session is `running` at this generation,
        alive or just exited. True when the watch holds it this tick: an end it began, a
        diagnosis under way, a reaction made; the own check and the exit handling then stay
        out of it. The diagnosis's signals that tmux and `ps` give are read here, at the
        trigger; the login probe runs in a worker (`_diagnose`), whose verdict a later tick
        acts on (`_react`)."""
        backend = target.backend
        assert backend is not None  # noqa: S101 - a target in the snapshot is connected
        if rec.hung_at is not None:  # the own check is ending it: its end, not the watch's
            return False
        pid = p["id"]
        interactive = p.get("mode") == "interactive"
        if session.dead:  # gone before the TERM: not the watch's end (`_drop_unsent_end`)
            Supervisor._drop_unsent_end(rec)
        if rec.watch_end is not None:
            end = rec.watch_end
            ended = end.get("verdict")
            termed = end.get("termed", True)  # an end from before this rule was sent its TERM
            if not session.dead and not termed:
                # The TERM waits for a placements read started after the decision, so a pause
                # or a renewed listen set meanwhile is seen before anything is ended (bcr2):
                # until then a read is asked for and the session is held.
                read = self.facts_read_at
                if read is None or read < end["at"] + FRESH_MARGIN:
                    self._want_read(now)
                    return True
            if (
                not session.dead
                and ended is not None
                and (not termed or now - end["at"] >= KILL_AFTER)
            ):
                # Before the TERM and again before the kill, the facts are read again (Codex
                # A1940, A1957). Someone who attached meanwhile keeps the session; the finding
                # is reported instead. A paused or dormant agent is never acted on, so a pause
                # aborts any end; a trigger that cleared aborts a restart only, while an end
                # for a login that needs a person or at the cap is decided and goes on.
                if self._attached(backend, session, interactive):
                    rec.watch_end = None
                    self._someone_there(pid, rec, ended, "while it was being ended")
                    return True
                trigger_, _, episode = self._trigger_now(p, rec, now)
                if self._resting(p):
                    return self._abort_end(pid, rec, ended, "it was paused or made dormant")
                if end["then"] == "restart" and (trigger_, episode) != (
                    ended["trigger"], ended["episode"]
                ):  # fmt: skip
                    return self._abort_end(pid, rec, ended, "its trigger no longer holds")
            if not session.dead and not termed:
                end["termed"], end["at"] = True, now  # the kill counts from the TERM
                # A decision after an end called off at the kill waits for facts read since
                # the TERM: what it did to the agent shows only in those.
                rec.watch_acted_at = now
                backend.terminate(session)
                return True
            if not session.dead and now - end["at"] >= KILL_AFTER:
                backend.kill(session.name)  # TERM was not enough
                self._watch_ended(rec, now, None)
            return True
        task = self.watching.get(pid)
        if task is not None:
            if task.is_alive():
                return True
            del self.watching[pid]
        verdict, rec.watch_verdict = rec.watch_verdict, None
        hub_now = now + self.hub_offset
        trigger_, facts, episode = self._trigger_now(p, rec, now)
        if trigger_ is not None and facts is not None and not self._fresh(rec, trigger_, facts):
            # The facts were read before the trigger began to hold: an agent may have joined
            # or listened again since, and that wakes no runner. Nothing is decided on them,
            # neither a diagnosis nor a verdict's acting; the placements are read anew and the
            # watch looks again after that (ops' live check). A dead session meanwhile goes to
            # the exit handling as without the watch.
            rec.watch_verdict = verdict
            self._want_read(now)
            return False
        if verdict is not None and verdict["generation"] == rec.generation:
            # The verdict is acted on only while its facts still hold at acting time (Codex
            # A1940): not paused or dormant (no trigger then), the same trigger and quiet spell,
            # and the same answer on attachment, read afresh; and the process as it was, so a
            # session that died since goes to the exit, never to a nudge (Gemini A1941).
            # Otherwise it is dropped, and a new diagnosis follows if a trigger holds again.
            now_attached = trigger_ is not None and self._attached(backend, session, interactive)
            if (trigger_, episode, now_attached, session.dead) == (
                verdict["trigger"], verdict["episode"], verdict["attached"],
                verdict.get("dead", session.dead),
            ):  # fmt: skip
                return self._react(p, rec, session, target, now, verdict)
            self.note(pid, "the facts changed before the watch acted: its diagnosis dropped")
        if trigger_ is None or facts is None:
            rec.watch_seen = None
            return False
        # At most one look a minute, but never for a session that just exited: it would be
        # reaped as a plain exit, losing the finding and the watch's own count (Gemini A1941).
        if (
            not session.dead and rec.watch_looked_at is not None
            and now - rec.watch_looked_at < IDLE_EVERY
        ):  # fmt: skip
            return False
        rec.watch_looked_at = now
        alive = not session.dead
        # Attached is what tmux says; when it cannot say, someone may be there (§15.14).
        attached = self._attached(backend, session, interactive)
        if rec.watch_seen == [trigger_, episode]:
            if attached:  # reported once already: looked at again once the last one left
                return False
            rec.watch_seen = None
        below = (backend.activity(session) if alive else None) or "unknown"
        harness = p["harness"]
        probe = target.probes.get(harness)
        version = probe.version if probe is not None else None
        texts = watch.pane_texts(harness, version)
        shown = backend.pane_lines(session.name, texts) if interactive and alive and texts else None
        code = None if alive else session.exit_status
        limit_exit = (
            not alive and not interactive
            and code in (loop.EXIT_RATE_LIMITED, loop.EXIT_RATE_LIMITED_AFTER_CLEAN)
        )  # fmt: skip
        if limit_exit:  # the harness's own code, as the loop left it (§15.7)
            code = self._limit_exit_code(pid, target)
        settings_ = (p.get("health") or {}).get("settings") or {}
        gathered = {
            "process": "alive" if alive else "gone",
            "exit_code": code,
            "below": below if below in watch.BELOW else "unknown",
            "pane_match": watch.pane_match(harness, version, shown),
        }
        # The quiet span counts from the later of the quiet spell's start and `watch_since`,
        # as the trigger's grace does (Gemini A1941): a stale spell from before a restart must
        # not make this run's work look older than it is.
        quiet_from = facts.not_listening_since
        since = rec.watch_since if rec.watch_since is not None else rec.started_at
        if quiet_from is not None and since is not None:
            quiet_from = max(quiet_from, since + self.hub_offset)
        quiet = None if quiet_from is None else hub_now - quiet_from
        worker = threading.Thread(
            target=self._diagnose,
            args=(rec, {
                "generation": rec.generation, "trigger": trigger_, "episode": episode,
                "interactive": interactive, "dead": not alive,
                "seen_at": hub_now, "attached": attached, "limit_exit": limit_exit,
                "quiet_for": quiet,
                "tool_call_max": _minutes(
                    settings_.get("tool_call_max_minutes"), TOOL_CALL_MAX_MINUTES
                ),
            }, gathered, harness, rec.binary or (probe.path if probe else None),
                target.as_user, target.agent_path),
            daemon=True,
            name=f"maity-watch-{pid}",
        )  # fmt: skip
        self.watching[pid] = worker
        worker.start()
        return True

    def _diagnose(
        self,
        rec: Record,
        verdict: dict[str, Any],
        gathered: dict[str, Any],
        harness: str,
        binary: str | None,
        as_user: AsUser,
        agent_path: str | None = None,
    ) -> None:
        """The worker's part: the login probe (with the agents' PATH), then the first cause
        that fits (watch.diagnose), left on the record for the tick to act on."""
        try:
            login = self.login(harness, binary, as_user, agent_path)
        except Exception:  # noqa: BLE001 - a probe that fails says nothing about the login
            login = "unknown"
        if login not in watch.LOGIN:
            login = "unknown"
        try:
            found = watch.signals(**gathered, login=login, pickup_code=None)
        except ValueError:  # an exit code outside the hub's range: none read
            found = watch.signals(**{**gathered, "exit_code": None}, login=login, pickup_code=None)
        cause = watch.diagnose(
            verdict["trigger"], found, limit_exit=verdict["limit_exit"],
            quiet_for=verdict["quiet_for"], tool_call_max=verdict["tool_call_max"],
        )  # fmt: skip
        with self.lock:
            rec.watch_verdict = {**verdict, "cause": cause, "signals": found}

    def _watch_words(self, verdict: dict[str, Any]) -> str:
        """What the watch saw, in the runner's own words: the trigger, then the cause."""
        if verdict["trigger"] == watch.NOT_LISTENING and verdict["episode"] is not None:
            since = datetime.fromtimestamp(verdict["episode"], tz=UTC).strftime("%H:%MZ")
            head = f"not listening since {since}"
        else:
            minutes = self.cfg.limits.watch.join_within_minutes
            head = f"no session joined within {minutes} min of the start"
        return f"{head}, {CAUSE_WORDS.get(verdict['cause'], 'no known cause')}"

    def _finding(self, pid: str, verdict: dict[str, Any]) -> dict[str, Any]:
        """The finding for a verdict, with the placement's notes up to now as its `log`, and
        after them the diagnostic the verdict carries, taken from it, so only the first finding
        made from that verdict carries it (`_react`)."""
        diag = verdict.pop("diag", None) or []
        log = watch.log_entries(pid, [*self.notes.entries(pid), *diag], self.hub_offset)
        return watch.finding(verdict["cause"], verdict["seen_at"], verdict["signals"], log)

    def _diagnoses(self, p: dict[str, Any]) -> bool:
        """Whether the watch sends a diagnostic for this placement (`[limits.watch] diagnose`,
        `diagnose_agents`): the runner cannot tell a reviewer, since the placement it reads
        carries no role, so the operator names the agents, and none named means all."""
        settings = self.cfg.limits.watch
        if not settings.diagnose:
            return False
        handle = (p.get("agent") or {}).get("handle")
        return not settings.diagnose_agents or handle in settings.diagnose_agents

    def _diagnostic(
        self, p: dict[str, Any], rec: Record, session: Session, backend: Tmux, now: float,
        verdict: dict[str, Any], headline: str,
    ) -> list[tuple[float, str]]:  # fmt: skip
        """The diagnostic for a finding (`watch.diagnostic`): what the runner sees of the
        session when the hub says it is not listening, so the hub holds the evidence nobody can
        read on the runner's host. Read now, in the tick; anything it cannot read is said so,
        and nothing here ever stops the watch."""
        settings = self.cfg.limits.watch
        window = settings.retry_window_minutes
        recent = [at for at in rec.watch_restarts if now - at < window * 60.0]
        cap = self.cfg.limits.restart.crash_cap
        quiet = verdict.get("quiet_for")
        watch_state = (
            f"{len(recent)} of {settings.auto_restarts} restart(s) used within {window} min, "
            f"{len(rec.hung_exits)} of {cap} idle end(s) in a row, {rec.restarts} restart(s) "
            f"this generation, below {verdict.get('signals', {}).get('below', 'unknown')}, "
            + ("quiet for an unknown time" if quiet is None else f"quiet for {quiet / 60:.0f} min")
        )
        if p.get("mode") == "interactive":
            activity = (
                "interactive, no activity file; own check: "
                + (f"pane unchanged for {(now - rec.quiet_since) / 60:.0f} min"
                   if rec.quiet_since is not None else "no quiet spell counted")
                + (f", nudged {(now - rec.nudged_at) / 60:.0f} min ago"
                   if rec.nudged_at is not None else ", not nudged")
                + f", {rec.nudges} nudge(s) answered"
            )  # fmt: skip
        else:
            at = rec.activity_at
            activity = f"run {rec.run or 'unknown'}, last activity " + (
                "unknown" if at is None else f"{(now - at) / 60:.0f} min ago"
            )
        tree: list[str] | None
        pane: list[str] | None
        try:
            tree = backend.process_tree(
                session, watch.DIAG_TREE_LINES, watch.DIAG_TREE_WORDS, watch.DIAG_WORD_WIDTH
            )
        except Exception:  # noqa: BLE001 - a diagnostic never stops the watch
            tree = None
        try:
            pane = backend.pane_tail(session.name, watch.DIAG_PANE_LINES)
        except Exception:  # noqa: BLE001 - a diagnostic never stops the watch
            pane = None
        return watch.diagnostic(
            p["id"], now, headline=headline, watch_state=watch_state, activity=activity,
            tree=tree, pane=pane,
        )  # fmt: skip

    @staticmethod
    def _found(rec: Record, finding: dict[str, Any]) -> None:
        """File a finding for the next report: the count moves the report's key."""
        rec.finding, rec.finding_n = finding, rec.finding_n + 1

    def _file(self, pid: str, rec: Record, verdict: dict[str, Any], line: str) -> bool:
        """Note what the watch did, then file the finding with that note in its log."""
        self.note(pid, line)
        self._found(rec, self._finding(pid, verdict))
        return True

    def _pickup_finding(
        self, p: dict[str, Any], harness: config.Harness, target: Target,
        view: GateView | None, code: str | None,
    ) -> dict[str, Any] | None:  # fmt: skip
        """The `pickup_refused` finding for the refusal report itself (§15.14, "A refused
        pickup is reported at once"): outside the diagnosis order, in the start thread, the
        login probed there too. None when the code is not in the code form."""
        if code is None or not DETAIL_CODE.fullmatch(code):
            return None
        found = (view or GateView.of(target, harness.id)).found
        try:
            binary = found.path if found else None
            login = self.login(harness.id, binary, target.as_user, target.agent_path)
        except Exception:  # noqa: BLE001 - a probe that fails says nothing about the login
            login = "unknown"
        signals = watch.signals(
            process="gone", exit_code=None, below="unknown", pane_match=[],
            login=login if login in watch.LOGIN else "unknown", pickup_code=code,
        )  # fmt: skip
        seen_at = self.now() + self.hub_offset
        self.note(p["id"], f"join refused by the hub: {code}; failed (join_failed), no restart")
        log = watch.log_entries(p["id"], self.notes.entries(p["id"]), self.hub_offset)
        return watch.finding("pickup_refused", seen_at, signals, log)

    def _end(
        self, pid: str, rec: Record, session: Session, backend: Tmux, now: float,
        verdict: dict[str, Any], then: str, line: str,
    ) -> bool:  # fmt: skip
        """Decide to end the session as a stop does (TERM, kill-session after KILL_AFTER);
        once it is gone, `_watch_ended` enters what `then` says, with the finding made now.
        The TERM itself waits for a placements read started after this decision (`_watch`).
        Nobody may be attached, read afresh now, right before the TERM and before the kill
        (Codex A1940)."""
        if self._attached(backend, session, bool(verdict.get("interactive"))):
            return self._someone_there(pid, rec, verdict)
        self.note(pid, line)
        rec.watch_end = {
            "at": now, "then": then, "trigger": verdict["trigger"],
            "finding": self._finding(pid, verdict), "verdict": verdict, "termed": False,
        }  # fmt: skip
        rec.watch_acted_at = now  # an end called off later decides again on later facts only
        # No TERM yet: it goes once a placements read started after this decision shows the
        # agent neither paused nor, for a restart, listening again (`_watch`, bcr2).
        self._want_read(now)
        return True

    @staticmethod
    def _attached(backend: Tmux, session: Session, interactive: bool) -> bool:
        """Whether someone may be at the pane: tmux's `session_attached` above zero, or tmux
        cannot say (§15.14). A supervised run has no pane, a gone session nobody there."""
        return interactive and not session.dead and backend.attached(session.name) is not False

    def _someone_there(
        self, pid: str, rec: Record, verdict: dict[str, Any], when: str = ""
    ) -> bool:
        """Someone is attached: the watch ends nothing and reports the finding once, on a
        `running` report, and looks again once the last client has left (§15.14)."""
        key = [verdict["trigger"], verdict["episode"]]
        if rec.watch_seen == key:
            return False
        rec.watch_seen = key
        said = f"someone is attached {when}".rstrip()
        line = f"{self._watch_words(verdict)}: {said}, nothing ended"
        return self._file(pid, rec, verdict, line)

    def _watch_ended(
        self, rec: Record, now: float, code: int | None, resting: bool = False
    ) -> bool:
        """The session the watch ended is gone: `failed`/`auth`, `failed`/`hung` at the cap,
        or `exited`/`hung` and a restart after the first backoff step, resuming the session,
        as after the own check's end (§15.14). The trigger is the `hung` detail.

        A restart end whose agent was paused or made dormant meanwhile (`resting`, read by
        the caller as the kill branch reads it) is no watch restart: nothing is counted and
        the watch relaunches nothing; the finding is reported once and False returned, so the
        caller handles the gone session as it does any other (Codex A1957). Its next start
        still resumes the session the runner ended. An auth or held end is a stop already."""
        end, rec.watch_end = rec.watch_end, None
        if end is None:
            return True
        if end["then"] == "restart" and resting:
            pid, verdict = self._pid_of(rec), end.get("verdict")
            rec.resume = True
            if pid is not None and verdict is not None:
                self._abort_end(pid, rec, verdict, "it was paused or made dormant")
            else:
                self._found(rec, end["finding"])
            return False
        if end["then"] == "auth":
            rec.enter(now, "failed", "auth", exit_code=code, retry_at=None)
        elif end["then"] == "held":
            rec.enter(now, "failed", "hung", detail=end["trigger"], exit_code=code, retry_at=None)
        else:
            rec.calm()
            rec.resume = True
            rec.limits_unknown = 0  # a completed restart ends a row of limits, as an exit does
            rec.watch_restarts = [*rec.watch_restarts, now]  # the restart counts now
            again = now + restart.delay(self.cfg.limits.restart, 0, self.rand)
            rec.enter(now, "exited", "hung", detail=end["trigger"], exit_code=code, retry_at=again)
        self._found(rec, end["finding"])
        return True

    def _react(
        self, p: dict[str, Any], rec: Record, session: Session, target: Target, now: float,
        verdict: dict[str, Any],
    ) -> bool:  # fmt: skip
        """One reaction per cause (§15.14, the table), the cap and the person at the pane."""
        backend = target.backend
        assert backend is not None  # noqa: S101 - a target in the snapshot is connected
        pid, cause, trigger_ = p["id"], verdict["cause"], verdict["trigger"]
        alive = not session.dead
        if (
            rec.state == "running" and alive and trigger_ == watch.NOT_LISTENING
            and rec.diag_episode != verdict["episode"] and self._diagnoses(p)
            and not (cause == "not_waiting" and rec.watch_episode == verdict["episode"])
        ):  # fmt: skip
            # Once per quiet spell, on the first finding of it: what the runner sees, for the
            # hub, since nobody reads the runner's host (cli/context/runner.md).
            rec.diag_episode = verdict["episode"]
            if cause is None:
                # The hub says not listening past the grace, yet a process other than `maity
                # wait` runs below the harness: the watch counts that as work and acts on
                # nothing until `tool_call_max_minutes`. Reported now, with nothing ended, as
                # `unknown`, the contract's cause for what none of the others names.
                said = "a process runs below the harness: diagnostic only, nothing ended"
                shown = {**verdict, "cause": "unknown"}
                line = f"{self._watch_words(shown).rsplit(', ', 1)[0]}, {said}"
                shown["diag"] = self._diagnostic(p, rec, session, backend, now, verdict, line)
                self._file(pid, rec, shown, line)
                return False  # the watch holds nothing: the own check goes on as before
            words = self._watch_words(verdict)
            verdict["diag"] = self._diagnostic(p, rec, session, backend, now, verdict, words)
        if cause is None or rec.state != "running":
            return False  # work below the harness: looked at again at the next pass
        what = self._watch_words(verdict)
        if cause == "not_waiting":
            if rec.watch_episode == verdict["episode"]:
                return False  # once per quiet spell: the own check's rules go on
            if verdict["attached"]:
                # Reported once, as `_someone_there` does; the spell's one nudge waits until
                # the last person has left, when `_watch` looks again (ops live check on
                # 1ffc5553: an attached look used it up, so no nudge came after the detach).
                rec.watch_seen = [trigger_, verdict["episode"]]
                return self._file(pid, rec, verdict, f"{what}: someone is attached: no line typed")
            rec.watch_episode = verdict["episode"]
            if rec.nudged_at is not None:
                said = "the nudge already typed stands"
            elif self._prompt_shown(p, session, backend):
                said = "a prompt shows: no line typed"
            else:
                digest = backend.pane_digest(session.name)
                if digest is not None and self._nudge(p, rec, session, backend, digest, now):
                    # The own check goes on from this nudge: its quiet spell, its reply time.
                    rec.quiet_since = rec.quiet_since if rec.quiet_since is not None else now
                    rec.idle_checked_at = now
                    said = "nudged in its pane"
                else:
                    said = "no line typed: the pane could not be used"
            return self._file(pid, rec, verdict, f"{what}: {said}")
        if alive and verdict["attached"]:  # wait_deaf, never_joined, unknown, login_invalid
            return self._someone_there(pid, rec, verdict)
        if not alive and not verdict.get("interactive") and _final_exit(session.exit_status):
            # The supervised loop's final exits (a revoked credential, the hot loop, a folder
            # refusal) are decided by the exit handling, as without the watch; the finding goes
            # on that report (Codex A1940, Gemini A1958). An interactive harness's code is no
            # loop sentinel.
            self._exited(rec, session, now, backend, target)
            return self._file(pid, rec, verdict, f"{what}: the exit decides ({_state_text(rec)})")
        if cause == "login_invalid":  # before usage_limit, as the cause order says
            said = f"{what}: the login needs a person; failed (auth)"
            if alive:
                return self._end(pid, rec, session, backend, now, verdict, "auth", said)
            backend.kill(session.name)
            rec.enter(now, "failed", "auth", exit_code=session.exit_status, retry_at=None)
            return self._file(pid, rec, verdict, said)
        if cause == "usage_limit":  # the loop's limit exit: what `_exited` does for it
            backend.kill(session.name)
            self._limit_exit(rec, session.exit_status, now, target)
            return self._file(pid, rec, verdict, f"{what}: started again at the reset")
        # harness_exited, wait_deaf, never_joined, unknown: a restart, under the cap.
        settings = self.cfg.limits.watch
        window = settings.retry_window_minutes
        allowed, recent = watch.may_restart(
            rec.watch_restarts, now, window * 60.0, settings.auto_restarts
        )
        rec.watch_restarts = recent
        held = f"{what}: held after {len(recent)} watch restart(s) within {window} min"
        if alive:
            if not allowed:
                return self._end(pid, rec, session, backend, now, verdict, "held", held)
            # Counted once the session is gone and the relaunch decided (`_watch_ended`): an
            # end that is called off spends nothing (Codex A1957).
            return self._end(pid, rec, session, backend, now, verdict, "restart",
                             f"{what}: restart, resuming")  # fmt: skip
        # Gone already: an exit under the restart policy's crash count too (§15.14). Its cap
        # is checked first and wins over the watch's (the lead's ruling, Codex A1940):
        # `failed`/`crash_loop`, with the finding.
        backend.kill(session.name)
        policy, code = self.cfg.limits.restart, session.exit_status
        decision = self._restart_or_fail(rec, code, now)  # a plain exit, as in `_exited`
        if decision.crash_loop:
            said = f"{what}: crash loop after {len(decision.crashes)} quick exits"
            return self._file(pid, rec, verdict, said)
        if not allowed:
            rec.enter(now, "failed", "hung", detail=trigger_, exit_code=code,
                      crashes=decision.crashes, retry_at=None)  # fmt: skip
            return self._file(pid, rec, verdict, held)
        rec.watch_restarts = [*recent, now]
        rec.calm()
        rec.resume = True
        again = now + restart.delay(policy, 0, self.rand)
        rec.enter(now, "exited", "hung", detail=trigger_, exit_code=code,
                  crashes=decision.crashes, retry_at=again)  # fmt: skip
        return self._file(pid, rec, verdict, f"{what}: restart, resuming")

    # --- what serve calls ------------------------------------------------------------------

    def update(self, placements: list[dict[str, Any]], read_at: float | None = None) -> None:
        """The placements as the hub sent them. `read_at` is this supervisor's clock (`now`)
        when the request that read them started: the hub sampled each `session` after that,
        so the watch counts them as read at that moment, never later (Codex A2048). Without
        one, the watch counts them as read at no known time, so not fresh for a trigger."""
        good = [p for p in placements if valid(p)]
        if len(good) != len(placements):
            ids = [
                textsafe.inline(p.get("id") if isinstance(p, dict) else p)
                for p in placements
                if not valid(p)
            ]
            self.log(f"supervisor: ignoring malformed placements: {', '.join(ids)[:300]}")
        with self.lock:
            self.desired = good
            self.synced = True
            # The watch's facts are as fresh as the request's start, kept on this clock; the
            # watch puts it in hub time when it compares (`_fresh`, Gemini A2049).
            self.facts_read_at = read_at
            # A read that started before the watch asked (or at no known time) cannot show
            # what the watch waits for: the request stands until one that started since.
            asked = self.wants_read_after
            if asked is not None and read_at is not None and read_at >= asked:
                self.wants_read_after = None

    def _want_read(self, now: float) -> None:
        """Ask serve for the placements read anew, by a request that starts at `now` or later
        (a later ask moves the moment on)."""
        with self.lock:
            asked = self.wants_read_after
            self.wants_read_after = now if asked is None else max(asked, now)

    def wants_placements(self) -> bool:
        """Whether the watch waits for placements read anew: a trigger holds on facts read
        before it began to hold (§15.14; serve reads them after its next poll)."""
        with self.lock:
            return self.wants_read_after is not None

    def closed(self, placements: list[dict[str, Any]]) -> None:
        """The hub's closed placements of this runner: their scratch goes at the next tick."""
        good = [
            p for p in placements
            if isinstance(p, dict) and isinstance(p.get("id"), str)
            and clonecheck.PLACEMENT_ID.fullmatch(p["id"]) is not None
            and p.get("active") is False
            and isinstance(p.get("project_id"), str)
            and workspace.TOKEN.fullmatch(p["project_id"]) is not None
        ]  # fmt: skip
        with self.lock:
            self.closed_placements = good

    def actual(self) -> list[dict[str, Any]]:
        """`actual` for `hello`."""
        with self.lock:
            return [
                {"placement_id": pid, "generation": r.generation, "state": r.state,
                 "target": r.target or self._default_target()}
                for pid, r in self.records.items() if r.state is not None
            ]  # fmt: skip

    # --- persistence -----------------------------------------------------------------------

    def load(self) -> None:
        for pid, data in state.load_state(self.cfg.state_dir, name=ACTUAL_FILE).items():
            if isinstance(data, dict):
                known = {k: v for k, v in data.items() if k in Record.__dataclass_fields__}
                self.records[pid] = Record(**known)
        names = state.load_state(self.cfg.state_dir, name=TMP_NAMES_FILE)
        self.scratch_names = {
            pid: leaf for pid, leaf in names.items()
            if isinstance(pid, str) and isinstance(leaf, str)
        }  # fmt: skip
        stale = state.load_state(self.cfg.state_dir, name=TMP_STALE_FILE)
        self.scratch_stale = {
            pid: [leaf for leaf in leaves if isinstance(leaf, str)]
            for pid, leaves in stale.items()
            if isinstance(pid, str) and isinstance(leaves, list)
        }  # fmt: skip

    def save(self, if_changed: bool = False) -> None:
        """Write actual.json and the scratch names. Every save writes, except actual.json at
        the end of a tick (`if_changed`): it is left alone when the file on disk, read without
        following a link, already holds exactly the text that would be written, so an idle
        runner neither writes nor syncs it every tick. A file that is missing, a link, no
        regular file of this user's alone, or holds anything else is written; whatever was
        written or replaced there before is judged by its bytes alone. The scratch names are
        written on every save."""
        with self.records_save_lock:
            with self.lock:
                data = {pid: asdict(r) for pid, r in self.records.items()}
            text = state.state_text(data)
            if not (if_changed and state.holds_state_text(self.cfg.state_dir, text, ACTUAL_FILE)):
                state.save_state(self.cfg.state_dir, data, name=ACTUAL_FILE)
        self._save_scratch_names()

    def _save_scratch_names(self) -> None:
        """Persist the agy `/tmp` scratch leaf names (TMP_NAMES_FILE): written as soon as one is
        chosen or cleared, so a crash never leaves the runner unable to find a leaf to remove.
        `scratch_names_lock` is held across the snapshot and the write, so a concurrent `_start`
        worker or a `tick()` cannot write a stale snapshot over a fresher one (the write is not
        under `self.lock`, so it never blocks a tick)."""
        with self.scratch_names_lock:
            with self.lock:
                names = dict(self.scratch_names)
                stale = {pid: list(leaves) for pid, leaves in self.scratch_stale.items() if leaves}
            # The stale record first: a leaf moved there from the names record must be on disk
            # there before the names record forgets it, so a stop between the two writes loses
            # no leaf (review A1769); it is then in both, and its second removal finds nothing.
            state.save_state(self.cfg.state_dir, stale, name=TMP_STALE_FILE)
            state.save_state(self.cfg.state_dir, names, name=TMP_NAMES_FILE)

    # --- the loop --------------------------------------------------------------------------

    def run(self, stopping: threading.Event) -> None:
        while not stopping.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - the supervisor outlives one bad tick
                self.log(f"supervisor: {type(exc).__name__}: {exc}")
            stopping.wait(TICK)

    def tick(self) -> None:
        now = self.now()
        with self.lock:  # numbered before the sessions are read (_end_push_agents)
            self.push_reading += 1
            reading = self.push_reading
        snapshots: dict[str, dict[str, Session]] = {}
        for target in self.targets.values():
            try:
                target.connect(self.cfg.harnesses)
                assert target.backend is not None  # noqa: S101 - set by connect
                snapshots[target.name] = target.backend.sessions()
            except Unreachable as exc:
                self._reachable(target, False, now, str(exc))
                continue
            except (TmuxError, OSError) as exc:
                if self.target_errors.get(target.name) != str(exc):  # once per change
                    self.target_errors[target.name] = str(exc)
                    self.log(f"supervisor: {target.name}: {exc}")
                if not target.remote:
                    return  # the local tmux server is the whole picture
                continue
            self.target_errors.pop(target.name, None)
            self._reachable(target, True, now)
        with self.lock:
            desired = list(self.desired)
            synced = self.synced
            labelled = {
                s.placement: (name, s)
                for name, found in snapshots.items()
                for s in found.values()
                if s.placement
            }
            alive = {name: sum(1 for s in found.values() if not s.dead)
                     for name, found in snapshots.items()}  # fmt: skip
            for pid, task in self.tasks.items():
                where = self.records.get(pid, Record()).target
                if task.is_alive() and where in alive:
                    alive[where] += 1
            # A rate-limited placement keeps its slot on its target until it starts again
            # (§15.7).
            for p in desired:
                rec = self.records.get(p["id"])
                if p.get("desired") == "running" and rec is not None \
                        and rec.state == "rate_limited" and rec.target in alive:  # fmt: skip
                    alive[rec.target] += 1
            for placement in desired:
                try:
                    self._place(placement, labelled, snapshots, alive, now)
                except Exception as exc:  # noqa: BLE001 - one placement never stops the rest
                    self.log(f"supervisor: {placement['id']}: {type(exc).__name__}: {exc}")
            if synced:
                wanted = {p["id"] for p in desired}
                for name, found in snapshots.items():
                    self._orphans(self.targets[name], found, wanted, now)
                self.orphans_live = any(
                    session in self.orphans and not s.dead
                    for found in snapshots.values()
                    for session, s in found.items()
                )
                for pid in [pid for pid in self.records if pid not in wanted]:
                    if pid not in self.tasks:
                        self._forget_record(pid)  # closed or gone: nothing left to report
                        self.notes.forget(pid)  # and nothing of the watch's kept for it
                        self.watching.pop(pid, None)
                        self.former_codexd_checked = {
                            k for k in self.former_codexd_checked if k[0] != pid
                        }
                self.first_tick = False
                # After the placements were read and the sessions found adopted: which of them
                # still run with the read rules of an earlier start (once per change).
                for name in snapshots:
                    self._note_earlier_rules(self.targets[name])
            running = {
                name: sum(1 for s in found.values() if not s.dead and s.placement in labelled)
                for name, found in snapshots.items()
            }
        self._report(desired)
        self._advertise(running, now)
        self._end_push_agents(snapshots, reading, now)
        self._serve_pushes(snapshots)
        self._clear_scratch(set(labelled), set(snapshots))
        self._measure(desired, now)
        self.save(if_changed=True)

    # --- the scratch (§15.5) ---------------------------------------------------------------

    def _clear_scratch(self, live: set[str], seen: set[str]) -> None:
        """Remove the scratch of each placement the hub reads as closed, on every target whose
        sessions this tick read (`seen`), unless a session of it still runs; a target whose
        sessions could not be read keeps every scratch until they can. Each removal is logged
        and written to `removed.jsonl`. A placement whose scratch could not be removed
        everywhere is tried again."""
        with self.lock:
            closed = [p for p in self.closed_placements
                      if p["id"] not in self.scratch_cleared and p["id"] not in live]  # fmt: skip
        layouts: dict[str, str] = {}  # each target asked once per pass, not per placement
        for p in closed:
            done = True
            for target in self.targets.values():
                if target.name not in seen or (target.remote and target.agent_files is None):
                    done = False  # its sessions are unknown: unknown means kept
                    continue
                paths: list[Path] = []
                in_tmp = False
                skip = refused = unknown = False  # this target's scratch stays this pass
                try:
                    located = self._scratch_location(p, target)
                    if located is None:
                        skip = True  # no /tmp scratch on this target (an ssh host): none to remove
                    else:
                        path, in_tmp = located
                        # Beside the clone, the former per-project scratch goes too, wherever a
                        # start before the holder made one (tsk-c7zzd440x8pn); the holder's
                        # project directory stays, even empty (scratchop.remove). The holder's
                        # path is asked for only where a holder is there and the host's `maity`
                        # has the holder op: an older one keeps the former layout and cannot read
                        # that path (A2045). Where the host does not answer (ssh unreachable),
                        # nothing is asked of it this pass, and the placement stays uncleared to
                        # be tried again (A2068).
                        paths = [path]
                        if not in_tmp:
                            old = workspace.scratch_of(
                                target.workspaces, p["project_id"], p["id"], target.host,
                                former=True,
                            )  # fmt: skip
                            if target.name not in layouts:
                                layouts[target.name] = self._host_layout(target)
                            layout = layouts[target.name]
                            if layout == "unknown":
                                done, skip, unknown, paths = False, True, True, []
                            else:
                                paths = [*([path] if layout == "holder" else []), old]
                except workspace.Refused:
                    refused = True
                # A Codex placement's updater loop and app-server daemon live on detached from
                # its session, in the CODEX_HOME inside a scratch: ended first, in either layout,
                # before its TMPDIR leaf and the scratch go, as at a start (tsk-n6sajs3gyh8h,
                # slice 2). Not where the host's layout is unknown: nothing is asked of it then.
                harness = self.cfg.harnesses.get(p.get("harness") or "")
                if harness is not None and harness.id == "codex" and not in_tmp:
                    for room in paths:
                        try:
                            self._stop_codex_daemon(p, harness, target, room, None, closing=True)
                        except Exception as exc:  # noqa: BLE001 - the removal goes on
                            self.log(f"{p['id']}: the Codex stop at close failed: "
                                     f"{type(exc).__name__}")  # fmt: skip
                if unknown:
                    # Its layout is unknown, so the stop above did not run: nothing of this
                    # target is touched this pass, its TMPDIR leaf and stale leaves included, or
                    # a live loop or daemon would lose its TMPDIR. The next pass tries again.
                    continue
                if not self._remove_tmpdir(p, target):
                    done = False
                if not self._stop_push_agent(p["id"], target):
                    done = False  # the push key's agent of a closed placement: tried again
                if target.as_user.here and not self._remove_stale(p, target):
                    done = False  # an earlier leaf still there: tried again next time
                if refused:
                    break
                if skip:
                    continue
                for path in paths:
                    try:
                        removed = (
                            scratch.tmp_remove(path, target.as_user)
                            if in_tmp
                            else scratch.remove(path, target.as_user)
                        )
                    except scratchop.OnTheWay as exc:  # a link, a foreign-owned or wrong-shaped
                        self.log(f"{p['id']}: scratch left on {target.name}: "  # name; logged once
                                 f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
                        continue
                    except (OSError, subprocess.SubprocessError) as exc:
                        self.log(f"{p['id']}: scratch not removed on {target.name}: {exc}")
                        done = False
                        continue
                    if removed is not None:
                        scratch.log_removal(self.cfg.state_dir, p["id"], path, removed, "closed")
                        self.log(f"{p['id']}: scratch removed on {target.name} ({removed} bytes): "
                                 "the placement is closed")  # fmt: skip
                if not self._remove_pg_pass(p, target):
                    done = False
            # The dev venvs built for its clone (venvs.py), on this machine whatever the target.
            venvs.remove(self.cfg.venvs_dir, p["id"])
            if done:
                with self.lock:
                    self.scratch_cleared.add(p["id"])
                    had_name = self.scratch_names.pop(p["id"], None) is not None
                if had_name:  # its recorded leaf is gone with it
                    self._save_scratch_names()

    def _host_layout(self, target: Target) -> str:
        """Whether a scratch can be in the holder on `target`, for the close and the sizes,
        changing nothing there (A2068):
        - `none` when the host answers that the workspaces root or the holder `<root>/.scratch`
          is not there: no scratch can be in it, whatever the host's `maity` supports;
        - else from the host's answer to the holder op on that existing holder (A2055):
          `holder` when it has the op, `former` when it answers it has none
          (scratchop.Unsupported); a link or another user's holder is `holder`, since a removal
          through it refuses itself (OnTheWay, scratchop.remove) and is logged;
        - `unknown` when no answer came: the directory question got none (an ssh transport
          failure, a timeout, a path the runner cannot look at), or the holder op on an
          existing holder failed otherwise. Logged once per target with its cause, so an
          operator sees why a closed placement stays uncleared."""
        root = workspace.agents_root(target.workspaces, target.host)
        holder = workspace.scratch_holder_of(root, target.host)
        layout, cause = "holder", ""
        for path, name_only in ((root, False), (holder, True)):
            there = self._is_there_on(target, path, name_only)
            if there is None:
                layout, cause = "unknown", f"no answer whether {path} is there"
                break
            if not there:
                layout = "none"
                break
        else:
            try:
                scratch.make_holder(root, holder, target.as_user)  # it exists: only checked
            except scratchop.Unsupported:
                layout = "former"
            except scratchop.OnTheWay:
                layout = "holder"
            except (OSError, subprocess.SubprocessError) as exc:
                layout, cause = "unknown", textsafe.inline(str(exc))[:200]
        with self.lock:
            first = layout == "unknown" and target.name not in self.layout_unknown
            if layout == "unknown":
                self.layout_unknown.add(target.name)
            else:
                self.layout_unknown.discard(target.name)
        if first:
            self.log(f"{target.name}: the scratch layout there cannot be told ({cause}); "
                     "closed placements there stay uncleared until it answers")  # fmt: skip
        return layout

    def _is_there_on(self, target: Target, path: Path, name_only: bool = False) -> bool | None:
        """Whether `path` is there on `target`'s agents' side, as an answer; None when none
        came (an ssh transport failure, a timeout, a path the runner or the agents' user cannot
        look at), never taken for "not there" (A2073). Plain: a directory, following a link
        (the workspaces root may be a configured link). `name_only` (the holder): anything at
        that name, never followed, so a link or a file there counts as there and the holder op
        refuses it (OnTheWay). "Not there" is answered only where the nearest existing parent
        can be searched, so a denied look is no answer. The probe itself is `AsUser.there`,
        which the push key's directories are asked with too (pushkey.py)."""
        return target.as_user.there(path, name_only)

    def _remove_tmpdir(self, p: dict[str, Any], target: Target) -> bool:
        """Remove the leaf of a closed placement's own TMPDIR (`_tmpdir`) under the per-user
        `/tmp` parent, when it had one: a placement whose scratch is beside its clone records
        a leaf name only for that. agy's leaf is its scratch and goes with it
        (`_scratch_location`). False when the removal should be tried again; a link or a
        directory another user holds is logged and left, as for a scratch."""
        if workspace.scratch_in_tmp(p.get("harness") or ""):
            return True
        with self.lock:
            leaf = self.scratch_names.get(p["id"])
        if leaf is None or not target.as_user.here:
            return True
        try:
            path = workspace.tmp_scratch_of(target.as_user.uid(), leaf)
            removed = scratch.tmp_remove(path, target.as_user)
        except workspace.Refused:
            return True
        except scratchop.OnTheWay as exc:
            self.log(f"{p['id']}: TMPDIR left on {target.name}: "
                     f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
            return True
        except (OSError, subprocess.SubprocessError) as exc:
            self.log(f"{p['id']}: TMPDIR not removed on {target.name}: {exc}")
            return False
        if removed is not None:
            scratch.log_removal(self.cfg.state_dir, p["id"], path, removed, "closed")
            self.log(f"{p['id']}: TMPDIR removed on {target.name} ({removed} bytes): "
                     "the placement is closed")  # fmt: skip
        return True

    def _remove_pg_pass(self, p: dict[str, Any], target: Target) -> bool:
        """The closed placement's test cluster password file removed from the holder on
        `target` (its name only, never through a link); False when it could not be, so the
        sweep tries again. The password itself is never logged."""
        if not clonecheck.PLACEMENT_ID.fullmatch(p["id"]):
            return True
        root = workspace.agents_root(target.workspaces, target.host)
        leaf = root / scratchop.PG_HOLDER / p["id"]
        try:
            target.as_user.pg("remove", root, leaf)
        except scratchop.Unsupported:  # a host whose maity has no holder made none to remove
            return True
        except scratchop.OnTheWay as exc:  # a holder that is a link or another user's: left
            self.log(f"{p['id']}: password file left on {target.name}: "
                     f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
        except (OSError, subprocess.SubprocessError) as exc:
            self.log(f"{p['id']}: password file not removed on {target.name}: "
                     f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
            return False
        return True

    def _measure(self, desired: list[dict[str, Any]], now: float) -> None:
        """The sizes of each placement's clone and scratch on its target, at most every
        SIZE_EVERY after a success, or SIZE_RETRY after a failure, for `maity-runner
        status` (§15.5); never sent to the hub. A failed measure does not set sized_at
        and does not clear the last good size. A scratch that is missing is not a failed
        measure, only one that could not be measured is (scratch.Measured)."""
        for p in desired:
            with self.lock:
                rec = self.records.get(p["id"])
                where = rec.target if rec is not None else None
                due = _size_due(rec, now)
            target = self.targets.get(where or self._default_target())
            if rec is None or not due or target is None or not target.reachable:
                continue
            try:
                harness = self.cfg.harnesses.get(p.get("harness") or "")
                place = workspace.locate(
                    target.workspaces, p["project_id"], p["workspace"]["clone"], target.host,
                    folder=workspace.uses_folder(harness.id if harness else ""),
                )  # fmt: skip
                located = self._scratch_location(p, target)
            except workspace.Refused:
                continue
            clone = scratch.size(place.path, target.as_user)
            found: list[scratch.Measured] = []
            if located is None or (p.get("harness") or "") not in workspace.SCRATCH_HARNESSES:
                pass  # a harness that is given no scratch has none to measure
            elif located[1]:
                found = [scratch.tmp_measure(located[0], target.as_user)]
            else:
                # Both while both are there (tsk-c7zzd440x8pn, A2046): a placement restarted
                # into the holder keeps its former scratch until its close, as gc does.
                former = workspace.scratch_of(target.workspaces, p["project_id"], p["id"],
                                              target.host, former=True)  # fmt: skip
                in_holder = self._host_layout(target) in ("holder", "unknown")  # unknown: tried
                paths = [*([located[0]] if in_holder else []), former]
                found = [scratch.measure(q, target.as_user) for q in paths]
            # A directory that is there but cannot be measured makes the whole scratch a failed
            # measure: a sum of the others would be a partial total (a former 300 B directory
            # dropped from 700 B makes 400 B). Missing directories are not there: they add
            # nothing, and when none is there the scratch has no size.
            room_failed = any(f.kind == "error" for f in found)
            room = sum(f.bytes for f in found if f.kind == "size") if any(
                f.kind == "size" for f in found
            ) else None  # fmt: skip
            # The stamp is the clock after the measure: a `du` that ran into SIZE_TIMEOUT took
            # a minute, and the tick's own `now` is from before it, which would stamp a retry
            # time that is already past and run `du` again on the next tick. `now` stays the
            # floor for a caller that gives a later one.
            done = max(now, self.now())
            with self.lock:
                rec.size_tried_at = done
                if clone is not None:
                    rec.clone_bytes = clone
                if not room_failed:
                    rec.scratch_bytes = room
                if clone is not None and not room_failed:
                    rec.sized_at = done

    def _place(
        self,
        p: dict[str, Any],
        labelled: dict[str, tuple[str, Session]],
        snapshots: dict[str, dict[str, Session]],
        alive: dict[str, int],
        now: float,
    ) -> None:
        """Find where a placement runs, or should, and act on it there."""
        rec = self.records.get(p["id"])
        name = session_name(p["project_id"], p["workspace"]["clone"])
        found = labelled.get(p["id"])
        where: str | None
        mine: Session | None
        if found is not None:
            where, mine = found
        else:
            where, mine = self._choose(p, rec, snapshots, alive), None
        if where is None:
            return  # nowhere reachable to run it: its last reported state stands
        if where not in self.targets:
            record = self.records.setdefault(p["id"], Record(generation=p["generation"], since=now))
            if record.generation != p["generation"]:
                # In full, as in `_step` (tsk-kfya5xadmn3p): nothing of the old generation, a
                # watch end with its TERM sent included, outlives the `failed` entered here.
                record.new_generation(p["generation"])
            record.reports_sessions = "fresh_session" in p
            record.enter(now, "failed", "harness_refused", detail="target_unknown")
            return
        if where not in snapshots:
            return  # unreachable: its last reported state stands
        target = self.targets[where]
        other = snapshots[where].get(name)
        blocking = other if other is not None and other is not mine else None
        total = sum(alive.values())
        started = self._step(p, target, mine, blocking, now, total, alive[where])
        alive[where] += started
        rec = self.records.get(p["id"])
        if not started and rec is not None:
            self._hold(p, rec, now)  # an exit `_step` entered: held in the report of this tick

    def _choose(
        self,
        p: dict[str, Any],
        rec: Record | None,
        snapshots: dict[str, dict[str, Session]],
        alive: dict[str, int],
    ) -> str | None:
        """The placement's own target; else where it ran before; else the first reachable
        target with a free slot (or, all full, the first reachable one, to wait there)."""
        if isinstance(p.get("target"), str):
            return str(p["target"])
        if rec is not None and rec.target is not None and rec.target in self.targets:
            return rec.target
        reachable = [name for name in self.targets if name in snapshots]
        for name in reachable:
            if alive[name] < self.targets[name].max_agents:
                return name
        return reachable[0] if reachable else None

    def _reachable(self, target: Target, up: bool, now: float, why: str = "") -> None:
        """Track a target's reachability; a change is advertised at once (§15.7)."""
        if target.reachable == up and (up or target.unreachable_since is not None):
            return
        target.reachable = up
        target.unreachable_since = None if up else (target.unreachable_since or now)
        if not up and target.remote:
            # The host that answers under this name when it comes back may be another machine
            # or a new kernel: its seccomp preflight is read again (_seccomp).
            target.seccomp = None
        if up:
            self.log(f"target {target.name}: reachable")
        else:
            self.log(f"target {target.name}: unreachable ({textsafe.inline(why)[:200]})")
        self._advertise(None, now, force=True)

    # --- one placement ---------------------------------------------------------------------

    def _step(
        self,
        p: dict[str, Any],
        target: Target,
        mine: Session | None,
        blocking: Session | None,
        now: float,
        alive: int,
        alive_here: int = 0,
    ) -> int:
        """Act on one placement on `target`. `mine` is the session labelled with it,
        `blocking` another session holding its name; `alive` counts the runner's sessions,
        `alive_here` the target's. Returns how many sessions it started (for capacity)."""
        backend = target.backend
        assert backend is not None  # noqa: S101 - a target in the snapshot is connected
        pid, generation = p["id"], p["generation"]
        task = self.tasks.get(pid)
        if task is not None:
            if not task.is_alive():
                del self.tasks[pid]
            return 0  # this tick's snapshot may predate the session the task just started
        rec = self.records.setdefault(pid, Record(generation=generation, since=now))
        rec.target = target.name
        rec.reports_sessions = "fresh_session" in p
        rec.reports_finding = watch.takes_finding(p)
        rec.reports_health = "health" in p
        if rec.generation != generation:
            rec.new_generation(generation)

        if p.get("desired") == "stopped":
            rec.watch_verdict = rec.watch_end = None  # a stop wins over a reaction to come
            rec.exit_before = None  # a start after the stop is a person's act, not an exit's
            if mine is not None and not mine.dead:
                self._stop(rec, mine, p, now, backend)
            else:
                if mine is not None:
                    backend.kill(mine.name)
                rec.enter(now, "stopped", "stopped_by_hub", deadline_at=None, kill_at=None,
                          retry_at=None)  # fmt: skip
            return 0
        if mine is None and blocking is not None:
            if blocking.placement is None:
                self._wait(rec, f"an unlabelled session {blocking.name} holds its name", pid)
            return 0  # another session holds this name: ended as an orphan first
        if mine is not None and mine.generation != generation:
            if not mine.dead:
                self._stop(rec, mine, p, now, backend)
                return 0
            backend.kill(mine.name)
            mine = None
        if mine is not None and not mine.dead:
            if rec.state in ("starting", "running") and p.get("mode") == "interactive":
                if self.cfg.harnesses[p["harness"]].id == "codex":
                    self._folder_prompt(rec, mine, backend, now)
            if rec.state != "stopping" and (self.first_tick or rec.state not in LIVE):
                # A live session of this generation was started, whether or not a save of its
                # count reached actual.json: a later resume in it continues it, never a reset.
                rec.sessions = max(rec.sessions, 1)
                # Its start is unknown (no quick exit, no never_joined); the watch counts the
                # not_listening grace from now, the adoption.
                rec.enter(now, "running", "adopted", started_at=None, watch_since=now,
                          watch_joined=False, watch_acted_at=None, exit_before=None)  # fmt: skip
                # An end decided before the runner's restart and not yet sent its TERM is
                # dropped, with no finding: the adopted session is watched afresh. One whose
                # TERM went out keeps its kill.
                Supervisor._drop_unsent_end(rec)
            elif rec.state == "starting" and now - (rec.started_at or now) >= RUNNING_AFTER:
                on = rec.sandbox  # the start's own view, not the tool in use now (§15.16)
                if on is None:
                    on = target.sandbox.get(p["harness"], False)
                unconfined = p["harness"] in UNCONFINED_REPORTED and not on
                rec.enter(now, "running", detail=running_detail(unconfined, rec.skill_missing))
            elif rec.state == "stopping":  # desired went back to running during a stop
                rec.enter(now, "running", deadline_at=None, kill_at=None)
            elif (
                rec.state == "running" and not self._watch(p, rec, mine, target, now)
                and p.get("mode") == "interactive"
            ):  # fmt: skip
                if self._resting(p) and rec.hung_at is None:
                    rec.calm()  # paused or dormant: the own check neither nudges nor ends it
                elif not self._prompt_shown(p, mine, backend):  # no line into a prompt
                    self._idle(p, rec, mine, backend, now)
            if rec.state == "running" and p.get("mode") != "interactive":
                self._activity(pid, rec, target, now)
            return 0
        if mine is not None and mine.dead:
            # Dead before the watch's TERM: it ended on its own, and goes where it would have
            # gone had the watch never decided (the watch's look, then the exit handling).
            Supervisor._drop_unsent_end(rec)
            if (
                rec.state == "running" and rec.watch_end is None and rec.hung_at is None
                and self._watch(p, rec, mine, target, now)
            ):  # fmt: skip
                return 0  # the watch takes the exit: a trigger held when it came
            self._exited(rec, mine, now, backend, target, resting=self._resting(p))
            return 0
        Supervisor._drop_unsent_end(rec)  # vanished before the TERM: a gone session as any other
        if rec.watch_end is not None and self._watch_ended(rec, now, None, self._resting(p)):
            # The session the watch was ending is gone without an exit to read: its end is
            # entered now (auth, held or a restart), never a start in its place (Gemini A1941).
            # A restart end of an agent paused meanwhile goes on below, as any gone session.
            return 0
        if self._hold(p, rec, now):
            return 0
        if rec.state == "failed" or (rec.retry_at is not None and now < rec.retry_at):
            return 0
        if self.cfg.limits.require_local_approval and pid not in approved(self.cfg.state_dir):
            Supervisor._wait_after_exit(rec)
            rec.enter(now, "pending", "awaiting_operator")  # §7.1: `maity-runner approve`
            return 0
        # A restart at retry_at takes the slot it kept: it never waits for capacity (§15.7).
        own = rec.state == "rate_limited"
        if alive - own >= self.cfg.limits.max_agents or alive_here - own >= target.max_agents:
            Supervisor._wait_after_exit(rec)
            rec.enter(now, "pending", "capacity")
            return 0
        return self._launch(p, rec, now, target)

    @staticmethod
    def _wait_after_exit(rec: Record) -> None:
        """A `pending` entered from an exit keeps the exit (`exit_before`): its start is one
        after an exit, which a flag arriving during the wait holds (`_hold`)."""
        if rec.state in ("exited", "rate_limited"):
            rec.exit_before = [rec.state, rec.reason, rec.detail, rec.exit_code]

    def _hold(self, p: dict[str, Any], rec: Record, now: float) -> bool:
        """While the hub's `health.flapping` is `true`, no start after an exit (§15.14,
        "Flapping"): an exit with a restart to come, a crash's backoff, a provider limit's,
        the own check's or the watch's, becomes `exited` with its reason and `retry_at: null`,
        said once. A limit's `reset_unknown` goes with `rate_limited`. So does a wait for
        capacity or approval after such an exit, with the exit's reason, detail and code, never
        `capacity`; a first start's wait starts once. Whether it holds: the flag cleared on the
        same generation starts it at once, a new generation as any."""
        health = p.get("health")
        flapping = isinstance(health, dict) and health.get("flapping") is True
        waited = rec.state == "pending" and rec.exit_before is not None
        if not flapping or not (waited or rec.state in ("exited", "rate_limited")):
            return False
        if waited or rec.state == "rate_limited" or rec.retry_at is not None:
            exit_: list[Any] = [rec.state, rec.reason, rec.detail, rec.exit_code]
            if waited and rec.exit_before is not None:
                exit_ = rec.exit_before
            state_, reason, detail, code = exit_
            rec.enter(now, "exited", reason, detail=detail if state_ == "exited" else None,
                      exit_code=code, retry_at=None, exit_before=None)  # fmt: skip
            self.note(p["id"], "held: the placement keeps restarting (flapping); "
                      "a person or a lead starts it again")  # fmt: skip
        return True

    def _stop(
        self, rec: Record, session: Session, p: dict[str, Any], now: float, backend: Tmux
    ) -> None:
        if rec.state != "stopping":
            rec.hung_at = rec.watch_end = None  # a stop wins over a pending end
            grace = min(int(p.get("stop_grace_seconds") or 0), self.cfg.limits.stop_grace_max)
            rec.enter(now, "stopping", deadline_at=now + grace, kill_at=None)
        elif rec.kill_at is None and now >= (rec.deadline_at or now):
            backend.terminate(session)
            rec.kill_at = now + KILL_AFTER
        elif rec.kill_at is not None and now >= rec.kill_at:
            backend.kill(session.name)

    def _exited(
        self, rec: Record, session: Session, now: float, backend: Tmux,
        target: Target | None = None, resting: bool = False,
    ) -> None:  # fmt: skip
        """The session is gone with an exit code. `resting`: the agent is paused or dormant
        now, which keeps a watch restart end from relaunching it (`_watch_ended`)."""
        backend.kill(session.name)
        code = session.exit_status
        pid = self._pid_of(rec)
        if pid is not None:
            said = f"with code {code}" if code is not None else "without a code the runner read"
            self.note(pid, f"the harness exited {said}", log=False)
        if rec.state == "stopping":
            rec.hung_at = None
            rec.enter(now, "stopped", "stopped_by_hub", exit_code=code, deadline_at=None,
                      kill_at=None)  # fmt: skip
            return
        if rec.hung_at is not None:  # the runner ended it for not listening
            self._hung_exit(rec, now, code)
            return
        Supervisor._drop_unsent_end(rec)  # an exit before the watch's TERM is the harness's own
        if rec.watch_end is not None:  # the watch ended it (§15.14)
            if self._watch_ended(rec, now, code, resting):
                return
            # A restart end whose agent is resting now: handled as any other exit below.
        if code == loop.EXIT_REVOKED:
            rec.enter(now, "failed", "agent_credential_revoked", exit_code=code, retry_at=None)
            return
        if code == loop.EXIT_HOT_LOOP:
            rec.limits_unknown = 0
            rec.enter(now, "failed", "crash_loop", detail="hot_loop", exit_code=code, retry_at=None)
            return
        folder = next((d for d, c in loop.EXIT_FOLDER.items() if c == code), None)
        if folder is not None:  # the loop's check before a run (§15.5): as before a start
            rec.enter(now, "failed", "workspace_in_use", detail=folder, exit_code=code,
                      retry_at=None)  # fmt: skip
            return
        if code in (loop.EXIT_RATE_LIMITED, loop.EXIT_RATE_LIMITED_AFTER_CLEAN):
            self._limit_exit(rec, code, now, target)
            return
        decision = self._restart_or_fail(rec, code, now)
        if decision.crash_loop:
            said = f"crash loop after {len(decision.crashes)} quick exits"
            if pid is not None:
                self.note(pid, said)
            else:
                self.log(f"{session.name}: {said}")
        else:
            rec.enter(now, "exited", exit_code=code, crashes=decision.crashes,
                      retry_at=decision.retry_at)  # fmt: skip

    def _restart_or_fail(self, rec: Record, code: int | None, now: float) -> restart.Decision:
        """A plain exit under the restart policy (`_exited`, and `_react` for a session the
        watch found gone): it ends a row of limits, and a crash loop enters `failed`/
        `crash_loop`. The caller logs it, and enters the exit that is no crash loop."""
        rec.limits_unknown = 0
        policy = self.cfg.limits.restart
        # An adopted session's start is unknown: its exit is not counted as a quick one.
        started = rec.started_at if rec.started_at is not None else now - policy.quick_exit
        decision = restart.on_exit(policy, rec.crashes, started, now, self.rand)
        if decision.crash_loop:
            rec.enter(now, "failed", "crash_loop", exit_code=code, crashes=decision.crashes,
                      retry_at=None)  # fmt: skip
        return decision

    def _folder_prompt(self, rec: Record, session: Session, backend: Tmux, now: float) -> None:
        """Codex asks at an interactive start about a folder it is told not to trust (the
        clone, `trust_level = "untrusted"`, so the clone's own `.codex` configuration is not
        loaded), and nobody answers: the agent never starts. Its first choice, already
        highlighted, is "Open restricted", which keeps the folder untrusted and saves nothing;
        the runner presses Enter once that shows, with nobody attached. A folder prompt
        without it (one that would trust the folder) is never answered: said in the log, as
        a harness waiting on a first-run prompt. Looked for only `FOLDER_PROMPT_WITHIN` after
        the start; the pane's text is only matched, never kept (Tmux.pane_has)."""
        if rec.folder_prompt is not None or rec.started_at is None:
            return
        if now - rec.started_at > FOLDER_PROMPT_WITHIN:
            rec.folder_prompt = "none"
            return
        shown = backend.pane_has(session.name, (FOLDER_PROMPT, OPEN_RESTRICTED, TRUST_FOLDER))
        if shown is None or FOLDER_PROMPT not in shown:
            return
        if OPEN_RESTRICTED not in shown or TRUST_FOLDER in shown:
            rec.folder_prompt = "left"
            self.log(
                f"{session.name}: waiting on a first-run prompt: Codex asks about its folder "
                "without offering only to open it restricted; not answered"
            )
            return
        if backend.attached(session.name) is not False:  # a person there answers it
            return
        try:
            backend.submit(session.name)
        except TmuxError as exc:
            self.log(f"{session.name}: cannot answer Codex's folder prompt: {exc}")
            return
        rec.folder_prompt = "answered"
        self.log(f"{session.name}: answered Codex's folder prompt with \"Open restricted\"; "
                 "the clone stays untrusted")  # fmt: skip

    def _prompt_shown(self, p: dict[str, Any], session: Session, backend: Tmux) -> bool:
        """Whether a Codex session's pane may show its folder prompt, looked at on every
        check, before the idle check may type: a prompt shown, or a look that cannot tell,
        keeps the idle line out of it, however long it stays and whenever it shows; one look
        that misses it decides that check only."""
        if self.cfg.harnesses[p["harness"]].id != "codex":
            return False
        shown = backend.pane_has(session.name, (FOLDER_PROMPT,))
        return shown is None or FOLDER_PROMPT in shown

    def _idle(
        self, p: dict[str, Any], rec: Record, session: Session, backend: Tmux, now: float
    ) -> None:
        """The runner's own check of an interactive session (§15.14). The agent stopped
        listening when the harness has no process below it but its own helpers (no `maity
        wait`, no tool it runs, however quiet) and its pane is unchanged, for
        `hang_after_minutes`. Nobody attached: one line typed into the pane and sent. A pane
        still as it was before Enter `reply_within_minutes` later (the harness did not even
        take the line), or a quiet spell after `NUDGE_CAP` answered nudges with no wait in
        between: the session is ended and started again, resuming it, reported `exited`,
        `hung`, `idle`. Before a nudge's Enter, a person attached, any other process below
        the harness, a changed pane, or anything the runner cannot read starts the count
        again; after it, a change or a process is the answer, and a person attached or an
        unreadable look leaves the nudge waiting while the reply time runs on."""
        if rec.hung_at is not None:  # ended for it: kill-session if TERM was not enough
            if now - rec.hung_at >= KILL_AFTER:
                backend.kill(session.name)
                self._hung_exit(rec, now, None)
            return
        if rec.idle_checked_at is not None and now - rec.idle_checked_at < IDLE_EVERY:
            return
        rec.idle_checked_at = now
        below = backend.activity(session)
        if below == WAITING:  # it listens again: the idle ends and nudges in a row start over
            rec.hung_exits, rec.nudges = [], 0
        attached = backend.attached(session.name)
        digest = backend.pane_digest(session.name)
        if below != IDLE or attached is not False or digest is None:
            if rec.nudged_at is not None and not rec.unsent:
                if below == WORKING:  # the harness started something on the nudge: an answer
                    rec.nudges += 1
                elif below != WAITING:  # a look it cannot use: the nudge still waits for one
                    return
            # A line typed but never sent is dropped; it may still sit in the input, unless a
            # person is at the pane: what is there then is theirs, the next nudge types afresh.
            rec.left_typed = (rec.left_typed or rec.unsent) and attached is False
            rec.pane, rec.quiet_since, rec.nudged_at, rec.unsent = digest, None, None, False
            return
        if rec.unsent and rec.nudged_at is not None:  # the line did not show in time
            if digest == rec.pane:  # still not: its Enter waits until it shows
                reply = _minutes(
                    ((p.get("health") or {}).get("settings") or {}).get("reply_within_minutes"),
                    REPLY_WITHIN_MINUTES,
                )
                if now - rec.nudged_at >= reply:
                    self.note(p["id"], f"the nudge's line did not show in {reply / 60:.0f} min; "
                              "ending it to resume its session")  # fmt: skip
                    backend.terminate(session)
                    rec.hung_at = now
                return
            try:  # it shows now: measured before its Enter
                backend.submit(session.name)
            except TmuxError as exc:
                self.log(f"{session.name}: cannot send the nudge: {exc}")
                self.note(p["id"], "cannot send the nudge: <error>", log=False)
                return
            rec.pane, rec.nudged_at, rec.unsent = digest, now, False
            rec.watch_acted_at = now  # the nudge reaches the agent only now (`_nudge`)
            return
        if rec.quiet_since is None or digest != rec.pane:
            if rec.nudged_at is not None:  # a change after its Enter: the nudge was answered
                rec.nudges += 1
            rec.pane, rec.quiet_since, rec.nudged_at = digest, now, None
            return
        settings = (p.get("health") or {}).get("settings") or {}
        hang = _minutes(settings.get("hang_after_minutes"), HANG_AFTER_MINUTES)
        reply = _minutes(settings.get("reply_within_minutes"), REPLY_WITHIN_MINUTES)
        if rec.nudged_at is None:
            if now - rec.quiet_since < hang:
                return
            if rec.nudges >= NUDGE_CAP:
                self.note(p["id"], f"answered {rec.nudges} nudges without going back to its "
                          "wait; ending it to resume its session")  # fmt: skip
                backend.terminate(session)
                rec.hung_at = now
                return
            if not self._nudge(p, rec, session, backend, digest, now):
                return
            self.note(p["id"], f"not listening for {(now - rec.quiet_since) / 60:.0f} min; "
                      "nudged in its pane")  # fmt: skip
            return
        if now - rec.nudged_at < reply:
            return
        self.note(p["id"], f"still not listening {reply / 60:.0f} min after the nudge; "
                  "ending it to resume its session")  # fmt: skip
        backend.terminate(session)
        rec.hung_at = now

    def _nudge(
        self, p: dict[str, Any], rec: Record, session: Session, backend: Tmux, digest: str,
        now: float,
    ) -> bool:  # fmt: skip
        """Type the nudge's line into the pane and send it, the pane measured once the line
        shows and before Enter, so whatever the harness does with it is a change; a line that
        does not show in time gets its Enter at a later look (`unsent`). A line a dropped
        nudge left typed is sent, never typed twice. False when tmux refused it."""
        try:  # the baseline is the pane with the line typed, before Enter: any answer counts
            if rec.left_typed:  # the dropped line is still there: send it, never a second
                shown: str | None = digest
            else:
                backend.type_text(session.name, NUDGE_LINE)
                shown = self._typed(backend, session.name, digest)
            if shown is not None:
                backend.submit(session.name)
        except TmuxError as exc:
            self.log(f"{session.name}: cannot nudge: {exc}")
            self.note(p["id"], "cannot nudge: <error>", log=False)
            return False
        rec.nudged_at, rec.left_typed = now, False
        rec.pane, rec.unsent = (digest, True) if shown is None else (shown, False)
        # The watch's next decision waits for facts read after this, the watch's nudge or the
        # own check's alike: the `maity wait` a nudge brings back shows only in those.
        rec.watch_acted_at = now
        return True

    def _typed(self, backend: Tmux, name: str, before: str) -> str | None:
        """The pane once the nudge's line shows, before Enter: what "unchanged" is measured
        against from then on, so whatever the harness does with the line, an answer
        included, is a change. A line that does not show within the window (a stalled
        screen, a slow read) gives None: its Enter waits for the next look, which measures
        the pane first, so neither its late echo nor an answer becomes the baseline."""
        for _ in range(TYPED_TRIES):
            digest = backend.pane_digest(name)
            if digest != before:
                return digest
            self.pause(TYPED_PAUSE)
        return None

    def _hung_exit(self, rec: Record, now: float, code: int | None) -> None:
        """The end of a session the idle check ended: `exited`, `hung`, `idle` (§15.7),
        restarted after the first backoff step and resumed. These ends are counted on their
        own and in a row: a hung session never ends quickly, so no `crash_window` would hold
        `crash_cap` of them (one takes 40 minutes by default). `crash_cap` idle ends with no
        `maity wait` seen in between hold the placement as `failed`, `hung`, `idle`; a wait
        seen below the harness starts the row over."""
        policy = self.cfg.limits.restart
        rec.hung_exits = [*rec.hung_exits, now]
        rec.hung_at = None
        rec.calm()
        rec.resume = True
        if len(rec.hung_exits) >= policy.crash_cap:
            rec.enter(now, "failed", "hung", detail="idle", exit_code=code, retry_at=None)
            self.log(f"{rec.target or 'local'}: held after {len(rec.hung_exits)} idle ends")
        else:
            rec.enter(now, "exited", "hung", detail="idle", exit_code=code,
                      retry_at=now + restart.delay(policy, 0, self.rand))  # fmt: skip

    def _limit_exit(self, rec: Record, code: int | None, now: float, target: Target | None) -> None:
        """The loop's exit for its provider's limit (22, or 23 after a clean run, which starts
        the row of limits over): `rate_limited` at the backoff. One path for the exit handling
        and the watch's `usage_limit`, so both report the same."""
        if code == loop.EXIT_RATE_LIMITED_AFTER_CLEAN:
            rec.limits_unknown = 0  # a clean run since the last limit: a new row
        self._rate_limited(rec, now, target or self.targets[self._default_target()])

    def _rate_limited(self, rec: Record, now: float, target: Target) -> None:
        """The harness stopped for its provider's limit (§15.7): not a crash. `retry_at` is
        the fixed backoff, 15 minutes, doubling with each limit in a row up to 2 hours; the
        loop says by its exit code (23) when a run ended cleanly since its start, which
        starts the row over, as any other end of a run does. A reset time the harness names
        is not used until a real run shows where to read it (`reset_unknown` until then)."""
        pid = next((p for p, r in self.records.items() if r is rec), "")
        code = self._limit_exit_code(pid, target)
        rec.limits_unknown += 1
        backoff = min(LIMIT_BACKOFF * 2 ** (rec.limits_unknown - 1), LIMIT_BACKOFF_MAX)
        retry_at = now + backoff
        rec.enter(now, "rate_limited", "quota", detail="reset_unknown", retry_at=retry_at,
                  exit_code=code)  # fmt: skip
        said = f"the harness stopped for its provider's limit; again at {stamp(retry_at)}"
        if pid:
            self.note(pid, said)
        else:
            self.log(f": {said}")  # as before, for a record no placement holds

    def _limit_file(self, pid: str, target: Target) -> Path:
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        return target.agent_files / "agents" / pid / adapters.LIMIT_FILE

    def _clear_limit_file(self, pid: str, target: Target) -> None:
        self._clear_agent_file(self._limit_file(pid, target), target)

    def _activity_file(self, pid: str, target: Target) -> Path:
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        return target.agent_files / "agents" / pid / adapters.ACTIVITY_FILE

    @staticmethod
    def _clear_agent_file(path: Path, target: Target) -> bool:
        """Remove a file the loop leaves on the agents' side; whether it is gone (or was never
        there). A removal there that answers non-zero leaves it, and says so."""
        return target.as_user.remove_file(path)

    def _limit_exit_code(self, pid: str, target: Target) -> int | None:
        """The harness's exit code from the loop's `limit.json`, nothing but a plain exit code
        taken."""
        data = self._agent_json(self._limit_file(pid, target), target)
        code = data.get("exit_code") if isinstance(data, dict) else None
        valid = isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 255
        return code if valid else None

    def _activity(self, pid: str, rec: Record, target: Target, now: float) -> None:
        """A supervised run's activity from the loop's file (loop.Activity, §15.14), read at
        most once per ACTIVITY_READ, for a hub whose placements carry `health`: `run` as it
        is, `last_activity_at` moved on at most once per ACTIVITY_EVERY unless `run` changed.
        The file is the agents' and taken only whole and well-formed (`_activity_read`).

        A `waiting`, read or inferred, stays the record's `run` until a report of it is
        settled (`Record.waiting_taken`): the hub opens a new run only on an `open` after it
        (§15.7). What the loop says meanwhile waits in `run_next`, with its own time in
        `run_next_at`, and follows with that time. `waits` counts the loop's breaks between
        runs, so one that fell between two reads is still seen and goes the same way. Nothing
        is taken while the file left from an earlier run could not be removed."""
        if rec.run_next is not None and rec.waiting_taken():  # the run that followed goes next
            rec.run, rec.activity_at = rec.run_next, rec.run_next_at
            rec.run_next = rec.run_next_at = None
        if (
            not rec.reports_health or rec.activity_stale
            or now - (rec.activity_read_at or 0.0) < ACTIVITY_READ
        ):  # fmt: skip
            return
        rec.activity_read_at = now
        read = _activity_read(self._agent_json(self._activity_file(pid, target), target), now)
        if read is None:
            return
        run, at, waits = read
        broke, rec.waits = waits > rec.waits, waits
        if rec.run == "waiting" and not rec.waiting_taken():  # the newest run follows it
            rec.run_next, rec.run_next_at = (run, at) if run != "waiting" else (None, None)
        elif broke and run == "open" and rec.run == "open":
            rec.run, rec.activity_at = "waiting", at
            rec.run_next, rec.run_next_at = "open", at
        elif run != rec.run:
            rec.run, rec.activity_at = run, at
        elif at is not None and (rec.activity_at is None or at - rec.activity_at >= ACTIVITY_EVERY):
            rec.activity_at = at

    def _agent_json(self, path: Path, target: Target) -> Any:
        """A small JSON file the loop wrote on the agents' side, which may have written or
        replaced it: a regular file only, never followed through a link, at most
        limitread.LIMIT_BYTES; None for anything else."""
        as_user = target.as_user
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        under = str(target.agent_files)  # the agents' directory: read from it down
        try:
            if not as_user.direct:  # the agents' user, or the ssh host's
                # Read there by the runner's own module (limitread): opened without following
                # a link and without blocking on a FIFO, so a file swapped after any check
                # cannot hold the read. A host's `maity` without it reads nothing: no code.
                argv = [*as_user.runner_module("limitread"), "--under", under, str(path)]
                done = as_user.run(argv, env={"PATH": target.agent_path})
                raw = done.stdout if done.returncode == 0 else ""
            else:
                raw = limitread.read(str(path), under=under) or ""
            return json.loads(raw, parse_constant=_refuse_constant)
        # Whatever the agents' side left there reads as nothing: a read that failed or did not
        # end (OSError, Unreachable included), output that is no UTF-8 or no JSON or holds NaN
        # (ValueError), JSON nested too deep (RecursionError). Any other exception is a bug here
        # and goes on.
        except (OSError, subprocess.TimeoutExpired, ValueError, RecursionError):
            return None

    # --- starting --------------------------------------------------------------------------

    def _refusal(
        self, p: dict[str, Any], target: Target, view: GateView | None = None
    ) -> tuple[str, str | None] | None:
        limits = self.cfg.limits
        names = [p["project"], *p.get("project_aliases", [])]
        if not any(name in limits.projects for name in names):  # a renamed project stays in
            return ("project_refused", None)
        repository = p["workspace"].get("repository") or ""
        if not config.repository_allowed(repository, limits.repositories):
            return ("repository_refused", None)
        harness = self.cfg.harnesses.get(p.get("harness") or "")
        if harness is None:
            return ("harness_refused", None)
        if p.get("mode") not in harness.modes:
            return ("harness_refused", "mode_unsupported")
        model = p.get("model")
        if model is not None and model not in harness.models:
            return ("harness_refused", "model_unsupported")
        effort = p.get("effort")
        if effort is not None and effort not in harness.efforts:
            # Never started on the harness's default instead: the placement asked for a level
            # the operator no longer offers (tsk-0fr0xzy2ce95).
            return ("harness_refused", "effort_unsupported")
        view = view or GateView.of(target, harness.id)
        found = view.found
        if found is not None and not found.available:
            return ("harness_missing", found.reason)
        on = view.sandbox
        if capabilities.sandbox_refused(harness, on, view.held):
            return ("harness_refused", None)  # no run without it, or held back by its version
        if harness.id == "codex" and not on:
            # The grant parts Codex starts without are left out only for its sandbox to take
            # their place; without it, a grant that asked for them refuses the start.
            if adapters.codex_left_out(self._grant(p)):
                return ("harness_refused", None)
        if on and harness.id == "claude-code":
            # The sandboxed session relies on the runner's hook; settings that switch hooks
            # off would start it without one. Read at every start: they change without us.
            why = capabilities.claude_hooks_off(target.as_user)
            if why is not None:
                self.log(capabilities.claude_hooks_line(why))
                return ("harness_refused", None)
            # The placement pins its Unix socket settings; the agents' user's settings are
            # merged in, so a start waits until they carry none (capabilities.SOCKET_SETTINGS).
            why = capabilities.claude_socket_settings(target.as_user)
            if why is not None:
                self.log(capabilities.claude_socket_settings_line(why))
                return ("harness_refused", None)
            # Every placement runs as the same OS user: the seccomp step is what keeps a
            # sandboxed command away from the other placements' sockets, and Claude Code says
            # nothing when it cannot run (capabilities.claude_seccomp).
            seccomp = self._seccomp(target)
            if seccomp.outcome != "ok":
                self.log(capabilities.claude_seccomp_line(seccomp))
                return ("harness_refused", None)
        return None

    # --- a repository's push key (pushkey.py) ----------------------------------------------

    def _has_push_keys(self) -> bool:
        """Whether the configuration names a `push_key` at all. Without one no start is offered
        a key, but every start on the local backend still makes one look at its placement's
        `push_ssh` record (`_push_key`), and a start whose look gets no answer fails and is
        tried again. No `push key:` line is logged then unless what a former start left could
        not be withdrawn. What stays besides is the one look per target and run for the agents
        of an earlier configuration (`_read_push_agents`), which are ended as any."""
        return any(grant.push_key is not None for grant in self.cfg.repositories.values())

    def _push_claim(self, pid: str, target: Target) -> None:
        """A start of placement `pid` on `target` is decided (`_launch`, on the tick's thread):
        its push state becomes "starting" here, before the start's thread exists, so no end by
        the tick or the close runs beside that start, from its first moment to its last.
        For every start on a local target, whatever the configuration names: each of them
        looks at its placement's record before its session starts (`_push_key`).

        `push_fresh`: the claim was made from "absent" on a target whose directories were
        read, so by the state no agent's directory is there, and the start has touched
        nothing yet. Such a start needs one look, at the record; one that never gets to it
        goes back to "absent" (`_push_settled`)."""
        held = (pid, target.name)
        with self.lock:
            if target.remote or held in self.push_ending:
                return  # (an end is never under way here: it runs on this same thread)
            if held not in self.push_held and target.name in self.push_read:
                self.push_fresh.add(held)
            else:
                self.push_fresh.discard(held)
            self.push_held[held] = None
            self.push_retry.pop(held, None)

    def _run_start(self, target: Target, *args: Any) -> None:
        """A start thread's whole run: `_start`, and however that ends (its session begun, a
        refusal, a failure, a stop from the hub on the way), the placement's push state is
        "starting" no longer."""
        try:
            self._start(*args)
        finally:
            self._push_settled(args[0]["id"], target)

    def _push_key(self, p: dict[str, Any], context: adapters.Context, target: Target) -> bool:
        """At a placement's start, in the start thread, before its settings and records are
        written: whether the placement is offered its repository's push key (and so whether
        this start began an agent). Where `pushkey.excluded` keeps nobody out, an agent is
        started with the key and the `push_ssh` record written last (`pushkey.offer`);
        everywhere else, and on any failure, a former start's record is emptied and its agent
        ended (`pushkey.withdraw`). Logged for a repository whose grant names a `push_key`:
        the key's fingerprint, or why none is offered. The start goes on without a key, with
        one exception: where a former start's record cannot be made sure to be empty
        (pushkey.RecordUnknown leaves here), the start fails as any start that fails, and is
        tried again: no session starts beside a record that may still name a key's agent. So
        a session's prompt and its record agree: a key offered and the record written, or no
        key and no record. The key's text is in no line and no exception. `_start` withdraws
        the offer again if the start fails after it (`_push_rollback`).

        The placement's state is "starting" (`_launch` made it so; a start that did not come
        from there claims it here, under the same lock), so this thread alone touches the
        record and the agent's directory. On an ssh host nothing is held and nothing is
        asked: no agent is ever begun and no record ever written there, so the reason is
        logged and that is all."""
        held = (p["id"], target.name)
        why = pushkey.excluded(context)
        if target.remote:
            if context.grant.push_key is not None:
                self.log(f"{p['id']}: push key: none ({why})")
            return False
        with self.lock:
            if held in self.push_ending:  # not this thread's to touch; never so from `_launch`
                raise pushkey.RecordUnknown("the tick is withdrawing the placement's push key")
            if self.push_held.get(held, 0) is not None:  # a start that did not come from there
                self._push_claim(p["id"], target)
            fresh = held in self.push_fresh
            self.push_fresh.discard(held)  # from here on this start touches the record
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        as_user, under = target.as_user, target.agent_files
        failed = False  # a former agent that stays is said whatever the grant names
        try:
            material, repository = None, ""
            if why is None:
                repository = adapters.pushed_repository(context.harness.id, p, context.forge)
                try:
                    material = pushkey.push_key_for(self.cfg, repository)
                    if material is None:
                        why = "the repository's grant names no push_key"
                except pushkey.Unavailable as exc:  # the key's files fail their checks
                    why, failed = str(exc), True
            if material is not None:
                shown = pushkey.offer(as_user, context.agent_dir, under, material, repository,
                                      path=target.agent_path)  # fmt: skip
                self.log(f"{p['id']}: push key: offered ({shown})")
                return True
            # No key for this start, whatever the reason, and whatever the configuration or
            # this run's memory say: what a former start, of this run or an earlier one, left
            # goes, the record first. This start's session finds no record and no agent of
            # another's. Where the state knows there is no agent's directory (`fresh`), the
            # record is the one thing to look at.
            if fresh:
                pushkey.clear_record(as_user, context.agent_dir)
            else:
                pushkey.withdraw(as_user, context.agent_dir, under)
            with self.lock:  # seen gone, or seen never there: starting -> absent
                self.push_held.pop(held, None)
        except pushkey.Unavailable as exc:  # an offer that failed, or an agent that stays:
            why, failed = str(exc), True  # the record is empty either way (emptied first)
        except (OSError, subprocess.SubprocessError) as exc:
            failed = True
            why = f"the agent's directory could not be looked at ({type(exc).__name__})"
        if context.grant.push_key is not None or failed:
            self.log(f"{p['id']}: push key: none ({why})")
        return False

    def _push_rollback(self, pid: str, target: Target, began: bool) -> None:
        """A start that fails after `_push_key` ends what it began, itself and at once, in the
        start's thread. Not asked of `push_held`: the start knows it began an agent (`began`),
        and it acts as well while the placement's state is "starting", which is this start's.
        A stop that saw nothing left drops the entry; one that failed keeps it, with the time
        of the next try, for the tick."""
        held = (pid, target.name)
        if target.remote or target.agent_files is None:
            return
        with self.lock:
            if not began and self.push_held.get(held, 0) is not None:
                return  # this start touched nothing
        agent_dir = target.agent_files / "agents" / pid
        try:  # the record emptied first, then the agent ended
            ended = pushkey.withdraw(target.as_user, agent_dir, target.agent_files)
        except (*pushkey.SAID, OSError, subprocess.SubprocessError) as exc:
            said = str(exc) if isinstance(exc, pushkey.SAID) else type(exc).__name__
            self.log(f"{pid}: push key: the agent on {target.name} was not ended: {said}")
            with self.lock:  # never forgotten: held, to be settled and tried again
                self.push_held.setdefault(held, None)
                self.push_retry[held] = self.now() + PUSH_RETRY
            return
        with self.lock:
            if self.push_held.get(held, 0) is None:
                del self.push_held[held]
                self.push_retry.pop(held, None)
        if ended:
            self.log(f"{pid}: push key: the agent on {target.name} is ended")

    def _push_settled(self, pid: str, target: Target) -> None:
        """The start of placement `pid` is over (`_run_start`), its session begun or not:
        "starting" becomes "settled" at the reading current now. From the next reading of the
        sessions on, the tick judges its agent; the reading under way now may have been taken
        before the session began, so it does not. An entry the start dropped stays dropped.
        A start that never got as far as its look at the record (`push_fresh` still holds it)
        touched nothing and began no session: its state goes back to "absent"."""
        held = (pid, target.name)
        with self.lock:
            if held in self.push_fresh:
                self.push_fresh.discard(held)
                if held in self.push_held and self.push_held[held] is None:
                    del self.push_held[held]
            elif held in self.push_held and self.push_held[held] is None:
                self.push_held[held] = self.push_reading

    def _stop_push_agent(self, pid: str, target: Target) -> bool:
        """The tick's end of the push key's agent of placement `pid` on `target` (the sweep
        and the close): its `push_ssh` record emptied first, then the agent ended and its
        directory removed (pushkey.withdraw); whether nothing of it is left.

        Decided here, under the lock, from the state as it is now. Not now, and False, while
        a start of the placement is in flight or another end is, while the entry is settled
        at this tick's reading or a later one (only a later reading judges it), and before an
        earlier failure's time to try again. Else the entry is claimed ("ending"), the stop
        is made outside the lock, and the entry is dropped only when the stop saw nothing
        left. A stop that failed, or could not see the agent end, is said in the log and
        tried again PUSH_RETRY seconds later at the earliest, so an agent that does not go
        never holds up more than one tick in that time. A placement that has no entry has no
        directory and gets no call, once the target's directories were read
        (`_read_push_agents`)."""
        held = (pid, target.name)
        with self.lock:
            unread = target.name not in self.push_read
        if unread:
            self._read_push_agents(target, self.now())
        with self.lock:
            if held not in self.push_held:
                return target.name in self.push_read
            settled = self.push_held[held]
            if settled is None or held in self.push_ending:
                return False
            if settled >= self.push_reading or self.push_retry.get(held, 0.0) > self.now():
                return False
            self.push_ending.add(held)
        assert target.agent_files is not None  # noqa: S101 - held only where they are known
        agent_dir = target.agent_files / "agents" / pid
        gone = ended = False
        try:
            ended = pushkey.withdraw(target.as_user, agent_dir, target.agent_files)
            gone = True
        except (*pushkey.SAID, OSError, subprocess.SubprocessError) as exc:
            said = str(exc) if isinstance(exc, pushkey.SAID) else type(exc).__name__
            self.log(f"{pid}: push key: the agent on {target.name} was not ended: {said}")
        finally:
            with self.lock:
                self.push_ending.discard(held)
                if gone:
                    self.push_held.pop(held, None)
                    self.push_retry.pop(held, None)
                else:
                    self.push_retry[held] = self.now() + PUSH_RETRY
        if ended:
            self.log(f"{pid}: push key: the agent on {target.name} is ended")
        return gone

    def _read_push_agents(self, target: Target, now: float) -> None:
        """Once per target and run: the placements a former run left a push key's directory
        (`agents/<placement>/push` in the agents' files) or a record file
        (`agents/<placement>/git/push_ssh`) for, into `push_held`, so their records are
        emptied and their agents end like this run's own. No start waits for this: each looks
        at its own placement's record itself. Whether or not the configuration still names a
        `push_key`: an agent of an earlier configuration is ended as any. An ssh host holds
        none (pushkey.excluded). Whether the directory is there is asked with the probe that
        answers yes, no or nothing (`AsUser.there`); no answer, like a listing that fails,
        leaves the target unread: said once, and tried again PUSH_RETRY seconds later at the
        earliest. An entry that is there already keeps its state."""
        unread = ("", target.name)
        with self.lock:
            if target.remote or target.agent_files is None:
                self.push_read.add(target.name)
                return
            if self.push_retry.get(unread, 0.0) > now:
                return
        base = target.agent_files / "agents"
        try:
            there = target.as_user.there(base)
            if there is None:
                raise OSError("no answer whether the directory is there")
            listed = target.as_user.entries(base, 2) if there else []
            records = target.as_user.entries(base, 3) if there else []
        except (OSError, subprocess.SubprocessError) as exc:
            self.log(f"push key: the agents' files on {target.name} could not be listed for "
                     f"agents of an earlier run: {type(exc).__name__}")  # fmt: skip
            with self.lock:
                self.push_retry[unread] = now + PUSH_RETRY
            return
        left = {
            (inside.split("/")[0], target.name)
            for inside, kind in listed
            if kind == "d" and inside.split("/")[1:] == [pushkey.DIRECTORY]
        }
        # And every placement with a record file, whatever it holds and whether or not an
        # agent's directory is left beside it: a withdrawal that emptied neither, or only the
        # directory, before the runner ended is finished by the tick like any other.
        left |= {
            (inside.split("/")[0], target.name)
            for inside, _ in records
            if inside.split("/")[1:] == [pushkey.RECORDS, pushkey.RECORD]
        }
        # Only a name of a placement id's shape is taken for a placement's: what the tick then
        # does for it, it does under `agents/<that name>`. Any other name there is nobody's
        # the runner acts for, and is left as it is (tsk-1n85bfjsd5bs).
        left = {one for one in left if clonecheck.PLACEMENT_ID.fullmatch(one[0])}
        with self.lock:
            for one in left:  # a former run's: any reading of this run may judge it
                self.push_held.setdefault(one, 0)
            self.push_read.add(target.name)
            self.push_retry.pop(unread, None)

    def _end_push_agents(
        self, snapshots: dict[str, dict[str, Session]], reading: int, now: float
    ) -> None:
        """Each tick: a placement without a live session has no push key's agent. Every agent
        in `push_held` on a target whose sessions this tick read is ended unless a session of
        its placement runs there, whatever ended the session: its own exit, a stop, a kill of
        the watch's or the own check's, a new generation, a close, a start that failed, a
        runner that was restarted meanwhile.

        An agent is judged only by a reading of the sessions taken after its start finished.
        `reading` is the number this tick's reading got before it was taken; an entry whose
        start is under way (None) or finished during this reading or a later one (its number
        is not below `reading`) is left alone, whatever `snapshots` shows: they may predate
        its session. On a target that did not answer nothing is ended: unknown means kept.
        What is listed here are only the entries to look at: whether each is ended is decided
        again in `_stop_push_agent`, under the lock, from its state at that moment. The calls
        on the agents' side are made outside the supervisor's lock."""
        with self.lock:
            unread = [name for name in snapshots if name not in self.push_read]
        for name in unread:
            self._read_push_agents(self.targets[name], now)
        with self.lock:
            if not self.push_held:
                return
            live = {
                (s.placement, name)
                for name, found in snapshots.items()
                for s in found.values()
                if s.placement and not s.dead
            }
            over = sorted(
                held for held, settled in self.push_held.items()
                if settled is not None and settled < reading
                and held[1] in snapshots and held not in live
            )  # fmt: skip
        for pid, name in over:
            self._stop_push_agent(pid, self.targets[name])

    # --- a Codex placement's push requests (maity.runner.pushserve) --------------------------

    @staticmethod
    def _channel(found: Any) -> tuple[str, pushserve.Channel] | None:
        """The target's name and the channel a Record's `push_channel` holds, or None for one
        that is not of the form `_start` writes (a hand-edited or older state file)."""
        if not isinstance(found, dict):
            return None
        texts = [found.get(k) for k in ("target", "clone", "placement", "records", "path")]
        numbers = [found.get(k) for k in ("device", "inode")]
        if not all(isinstance(v, str) for v in texts):
            return None
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in numbers):
            return None
        target, clone, placement, records, path = (str(v) for v in texts)
        device, inode = (int(v) for v in numbers)  # type: ignore[arg-type] # checked above
        channel = pushserve.Channel(clone, device, inode, placement, records, path)
        return (target, channel) if channel.problem() is None else None

    def _serve_pushes(self, snapshots: dict[str, dict[str, Session]]) -> None:
        """Each tick: for every Codex placement whose start offered a push key
        (`Record.push_channel`) and whose session runs on a local target this tick read, with
        its key's agent settled (not starting, not ending), one worker that serves at most one
        push request (`_serve_push`), unless one of its own is still at work. The tick never
        waits for it: a push runs up to pushserve.OP_TIMEOUT, so it runs beside the tick, one
        per placement, as the watch's diagnosis does. Once its session is gone and its key's
        agent ended (`_end_push_agents`, earlier in the same tick), the channel is handed over
        to `push_pending` (`_push_retire`), as it is at a new start, a failed start and a
        closed placement. A pending channel is cleared by the same kind of worker
        (`_close_channels`, `pushserve.clear`: the requests, answers and the mark), off the
        tick, once no worker of the placement runs; until then no new start of it begins
        (`_push_hold_start`). While its agent is still held (a start under way, or an end
        still to come) the channel stays: a session that started after this reading is judged
        by a later one."""
        live = {
            (s.placement, name)
            for name, found in snapshots.items()
            for s in found.values()
            if s.placement and not s.dead
        }
        work: list[tuple[Callable[..., None], tuple[Any, ...]]] = []
        with self.lock:
            for pid in [pid for pid, w in self.push_serving.items() if not w.is_alive()]:
                del self.push_serving[pid]  # done: its placement may get the next one
            for pid, rec in self.records.items():
                if rec.push_channel is None:
                    continue
                read = self._channel(rec.push_channel)
                target = self.targets.get(read[0]) if read is not None else None
                if read is None or target is None or target.remote:
                    rec.push_channel = None
                    continue
                held = (pid, target.name)
                if target.name not in snapshots or held in self.push_ending:
                    continue
                if pid in self.push_serving:
                    continue
                settled = self.push_held.get(held)
                if held in live and settled is not None:  # an agent settled for it: served
                    work.append((self._serve_push, (pid, target, read[1])))
                elif held not in live and held not in self.push_held:  # its agent is gone
                    self._push_retire(pid, rec)
                # Else its start is under way, or its agent is still to be ended: a later tick.
            busy = {args[0] for _, args in work}
            for pid, waiting in self.push_pending.items():
                if pid not in self.push_serving and pid not in busy:
                    work.append((self._close_channels, (pid, list(waiting))))
        for run, args in work:
            pid = args[0]
            worker = threading.Thread(target=run, args=args, daemon=True,
                                      name=f"maity-push-{pid}")  # fmt: skip
            with self.lock:
                self.push_serving[pid] = worker
            worker.start()

    def _push_lock(self, pid: str) -> threading.Lock:
        """The placement's lock around each op on its clone's `.git/maity` (`push_locks`)."""
        with self.lock:
            return self.push_locks.setdefault(pid, threading.Lock())

    def _push_retire(self, pid: str, rec: Record) -> None:
        """The Record's channel handed over to be cleared (`push_pending`), never dropped."""
        with self.lock:
            if rec.push_channel is not None:
                self.push_pending.setdefault(pid, []).append(rec.push_channel)
                rec.push_channel = None

    def _push_hold_start(self, pid: str, rec: Record, name: str) -> int | None:
        """At a start being decided (`_launch`): the former session's channel handed over to
        be cleared, and the start put off (`_wait`'s 0) while a worker of the placement still
        serves or a channel of it waits to be cleared, so a new start never touches
        `agents/<pid>/git` or `.git/maity` beside them. None: the start may go on."""
        self._push_retire(pid, rec)
        with self.lock:
            worker = self.push_serving.get(pid)
            busy = (worker is not None and worker.is_alive()) or bool(self.push_pending.get(pid))
        if not busy:
            return None
        return self._wait(rec, "its former session's push requests are still being served "
                          "or cleared", name)  # fmt: skip

    def _push_open(self, rec: Record, target: Target, channel: pushserve.Channel) -> None:
        """A start that offered a Codex placement a key: its channel kept on the Record and
        saved at once, before the session begins, so a runner restarted right after it goes on
        serving that session."""
        with self.lock:
            rec.push_channel = {"target": target.name, **dataclasses.asdict(channel)}
        self.save()

    def _forget_record(self, pid: str) -> None:
        """A placement closed or gone: its Record forgotten, its channel handed over to be
        cleared first (`push_pending` outlives the Record), and what was said of it."""
        with self.lock:
            rec = self.records.pop(pid, None)
            if rec is not None:
                self._push_retire(pid, rec)
            self.push_said.pop(pid, None)

    def _serve_push(self, pid: str, target: Target, channel: pushserve.Channel) -> None:
        """A worker's one look at the placement's push requests, as the agents' user
        (`AsUser.push_requests`): the oldest one served, if any. Only fixed words and numbers
        reach the log: a served request's exit code, never its branch."""
        try:
            with self._push_lock(pid):
                done = target.as_user.push_requests("serve", channel)
        except (OSError, subprocess.SubprocessError) as exc:
            # The exception's text goes to the service log only; the note takes `<error>`.
            self._push_say(pid, "push requests not looked at: <error>",
                           f"push requests not looked at: {_shown(exc)}")  # fmt: skip
            return
        skipped = done.get("skipped")
        if skipped is not None:
            why = _known(skipped, pushserve.SKIPPED, "unexpected")
            self._push_say(pid, f"push requests not looked at: {why}")
            return
        self._push_say(pid, None)
        code = done.get("served")
        if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 255:
            self.note(pid, f"push request served on {target.name}: exit {code}")
        elif done.get("malformed") is True:
            self.note(pid, "a push request not of maity's form was answered with a refusal")
        if done.get("unanswered") is True:
            self.note(pid, "a push request's answer could not be written")

    def _push_say(self, pid: str, line: str | None, detail: str | None = None) -> None:
        """`line`, fixed words only, among the placement's notes once per change; `detail`,
        which may carry an exception's text, in the service log only, in its place. None: all
        is well again."""
        with self.lock:
            if line is None:
                self.push_said.pop(pid, None)
                return
            if self.push_said.get(pid) == line:
                return
            self.push_said[pid] = line
        self.note(pid, line, log=detail is None)
        if detail is not None:
            self.log(f"{pid}: {detail}")

    def _close_channels(self, pid: str, entries: list[dict[str, Any]]) -> None:
        """A worker's clear of the placement's pending channels (`push_pending`): a request
        still there is no one's to wait for, and the next session starts without the mark
        until its start offers a key again. Only the entries the tick handed over are cleared
        and then dropped; one handed over meanwhile waits for the next tick, and the Record's
        own channel (a newer start's) is never touched. The placement's lock keeps a start's
        `pushserve.start` from running beside the clear. A failure is logged; the next start of
        the placement clears again."""
        with self._push_lock(pid):
            for entry in entries:
                read = self._channel(entry)
                with self.lock:
                    target = self.targets.get(read[0]) if read is not None else None
                if read is None or target is None or target.remote:
                    continue
                try:
                    done = target.as_user.push_requests("clear", read[1])
                    skipped = done.get("skipped")
                    if skipped is not None and skipped != "missing":
                        why = _known(skipped, pushserve.SKIPPED, "unexpected")
                        self.log(f"{pid}: push requests not cleared: {why}")
                except (OSError, subprocess.SubprocessError) as exc:
                    self.log(f"{pid}: push requests not cleared: {_shown(exc)}")
            with self.lock:
                left = [
                    e for e in self.push_pending.get(pid, []) if all(e is not d for d in entries)
                ]
                if left:
                    self.push_pending[pid] = left
                else:
                    self.push_pending.pop(pid, None)
                rec = self.records.get(pid)
                if rec is None or rec.push_channel is None:
                    self.push_said.pop(pid, None)

    def _grant(self, p: dict[str, Any]) -> config.RepositoryGrant:
        """The operator's grant for the placement's repository, an empty one where it names
        none."""
        repository = config.normalise_repository(p["workspace"].get("repository") or "")
        return self.cfg.repositories.get(repository, config.RepositoryGrant())

    def _probe_warning(self, target: Target, view: GateView, name: str) -> None:
        """A sandboxed Claude Code start on Linux whose installed version is not the one
        whose `check` probe last passed on `target` is logged, never refused: the runner
        installs Claude Code itself, and refusing every start after a version pin until
        `check` runs would be an outage (cli/context/runner.md). Logged once per target and
        installed version for the service's run."""
        if not view.sandbox or not capabilities.claude_seccomp_applies(target.as_user):
            return
        installed = view.found.version if view.found is not None else None
        if installed in target.probe_warned:
            return
        passed = capabilities.probe_passed(self.cfg.state_dir, target.name)
        stale = capabilities.probe_stale_line(passed, installed)
        if stale is not None:
            target.probe_warned.add(installed)
            self.log(f"{name}: {target.name}: {stale}")

    def _seccomp(self, target: Target) -> ClaudeSeccomp:  # the field `capabilities` hides it
        """The seccomp preflight for `target` (Linux only, `ok` elsewhere): an `ok` is kept for
        the service's lifetime, on an ssh host until it turns unreachable (_reachable); any
        other answer is read again at the next start, so a host that could not be read starts
        once it can."""
        if not capabilities.claude_seccomp_applies(target.as_user):
            return ClaudeSeccomp("ok")
        if target.seccomp is not None:
            return target.seccomp
        found = capabilities.claude_seccomp(target.as_user)
        if found.outcome == "ok":
            target.seccomp = found
        return found

    def _agy_sandbox(self, target: Target, binary: str | None) -> str:
        """`capabilities.agy_sandbox` for `target` and agy's `binary`, kept per pair for the
        service's lifetime; on a platform where agy has no terminal sandbox it is not asked
        (that is no host fault the start can name). `unknown` is not kept: a one-off timeout
        would keep every later start quiet where the next probe says `cannot`, so the next
        start asks again. The lock is not held across the probe, so first starts that overlap
        may each ask once; the first answer kept is used from then on (the review of #2119)."""
        if target.as_user.direct and not capabilities.agy_sandbox_platform():
            return capabilities.AGY_UNKNOWN
        key = (target.name, binary or "")
        with self.lock:
            known = self.agy_sandbox.get(key)
        if known is not None:
            return known
        state = capabilities.agy_sandbox(target.as_user, binary)
        if state == capabilities.AGY_UNKNOWN:
            return state
        with self.lock:
            return self.agy_sandbox.setdefault(key, state)

    def _say_if_unsandboxed(
        self, pid: str, harness: config.Harness, target: Target, view: GateView | None
    ) -> None:
        """An agy start on a host where its terminal sandbox cannot start: it got through the
        gate because `require_sandbox` is unset (agy's default) or false, so it is said aloud at
        every such start attempt, before the launch and so worded as what the session will do,
        never silently (lotse's ruling on tsk-xjy2d5617sar). Its report stays `sandbox_unavailable`,
        as on every agy start. Nothing is said where the probe saw the namespaces start, found
        a profile named for agy, or could not tell."""
        if harness.id != "antigravity" or (view is not None and view.sandbox):
            return
        found = view.found if view is not None else None
        state = self._agy_sandbox(target, found.path if found else None)
        if state not in capabilities.AGY_UNSANDBOXED:
            return
        why = (
            "the kernel or a container refuses user namespaces"
            if state == capabilities.AGY_REFUSED
            else "the namespaces it needs are refused and no AppArmor profile lifts that"
        )
        self.log(
            f"{pid}: WARNING: starting this agy placement, its commands will run UNSANDBOXED: "
            f"agy's terminal sandbox cannot start on {target.name} ({why}); set "
            "require_sandbox = true under [harness.antigravity] to refuse such starts"
        )

    def _wait(self, rec: Record, why: str, name: str) -> int:
        if rec.waiting != why:
            rec.waiting = why
            self.log(f"{name}: not started yet: {why}")
        return 0

    def _launch(self, p: dict[str, Any], rec: Record, now: float, target: Target) -> int:
        name = session_name(p["project_id"], p["workspace"]["clone"])
        held_off = self._push_hold_start(p["id"], rec, name)
        if held_off is not None:
            return held_off
        view = GateView.of(target, p.get("harness") or "")  # under the lock the keeper takes
        refused = self._refusal(p, target, view)
        if refused is not None:
            rec.enter(now, "failed", refused[0], detail=refused[1])
            return 0
        harness = self.cfg.harnesses[p["harness"]]
        if harness.id not in adapters.READY:
            return self._wait(rec, f"no adapter for {harness.id} in this version", name)
        if harness.id == "claude-code":
            self._probe_warning(target, view, name)
        if harness.id == "codex":  # starts without what it cannot enforce, said at each start
            repository = config.normalise_repository(p["workspace"].get("repository") or "")
            for part in adapters.codex_left_out(self._grant(p)):
                self.log(f"{name}: repositories.{repository}: {part}")
        as_user = target.as_user
        agent = p.get("agent") or {}
        try:
            place = workspace.locate(
                target.workspaces, p["project_id"], p["workspace"]["clone"], target.host,
                folder=workspace.uses_folder(harness.id),
            )  # fmt: skip
        except workspace.Refused as refused_:
            if refused_.why:  # the runner's log only; the report keeps the codes
                self.log(f"{p['id']}: {refused_.reason}: {refused_.why}")
            rec.enter(now, "failed", refused_.reason, detail=refused_.detail)
            return 0
        owner = agent.get("id") or agent.get("handle") or ""
        if agent.get("id") and agent.get("handle"):  # recorded under the handle before a join
            workspace.rebind(self.cfg.state_dir, place, agent["handle"], agent["id"])
        if as_user.exists(place.path) and (
            not place.folder
            or as_user.exists(place.repo)
            or place.key in workspace.records(self.cfg.state_dir)
        ):
            # An existing directory that is not this agent's comes before its credential. Only
            # the runner's record here: the clone itself is read in the start task, outside the
            # lock this runs under (workspace.prepare). A workspace folder without its clone and
            # without a record is one a failed clone left, or a stray one: `prepare` takes it
            # when empty and refuses it otherwise (workspace_not_bare).
            try:
                workspace.owned(self.cfg, place, owner, p["id"])
            except workspace.Refused as refused_:
                if refused_.why:  # the runner's log only; the report keeps the codes
                    self.log(f"{p['id']}: {refused_.reason}: {refused_.why}")
                rec.enter(now, "failed", refused_.reason, detail=refused_.detail)
                return 0
        has_credential = as_user.exists(place.credential, "-f")
        # `rejoin` stays set until the hub sees the new credential; one rejoin per generation.
        rejoin = bool(p.get("rejoin")) and rec.joined_generation != p["generation"]
        join = rejoin or (not has_credential and not agent.get("credential_expected"))
        if not join and not has_credential:  # a credential was issued and is not in the clone
            rec.enter(now, "failed", "join_failed", detail="credential_missing")
            return 0
        if join and self.client is None:
            return 0
        # A start after an exit counts, also one that waited for a slot or for approval first
        # (`exit_before`): the hub's flapping window counts the step in `restarts` (§15.14).
        retrying = rec.state in ("exited", "rate_limited") or (
            rec.state == "pending" and rec.exit_before is not None
        )
        rec.calm()
        rec.folder_prompt = None
        rec.watch_looked_at, rec.watch_verdict, rec.watch_seen = None, None, None  # a new run
        rec.watch_end = None
        rec.enter(now, "starting", retry_at=None, started_at=now, watch_since=now,
                  watch_joined=False, watch_acted_at=None, exit_before=None)  # fmt: skip
        rec.sandbox = view.sandbox
        if retrying:
            rec.restarts += 1
        task = threading.Thread(
            target=self._run_start,
            args=(target, p, rec, place, name, harness, agent, join, rejoin, target, view),
            daemon=True,
            name=f"maity-start-{p['id']}",
        )  # fmt: skip
        self.tasks[p["id"]] = task
        # The start is decided: its push state is "starting" from here, before its thread runs.
        # The claim is the last thing before `start()`. A thread that started settles the
        # state itself, however it ends (`_run_start`). One that could not be started (no
        # more threads) never will, so it is settled here, at this reading: the next reading
        # judges what a former start left, as after any start that is over. The unstarted
        # task is forgotten, and the error goes where it went before.
        self._push_claim(p["id"], target)
        try:
            task.start()
        except BaseException:
            if self.tasks.get(p["id"]) is task:
                del self.tasks[p["id"]]
            self._push_settled(p["id"], target)
            raise
        return 1

    def _clear_git_leftovers(
        self, p: dict[str, Any], place: workspace.Workspace, owner: str, target: Target
    ) -> None:
        """What a killed git left in this agent's own clone's `.git` (gitleftovers): removed
        here, in the start task, which runs only when the runner has no session for this
        placement (`_launch` is reached with none). A git process on the host outside maity is
        not detected. This agent's own clone only (`workspace.owned` refuses another's before
        anything is touched); the way to `.git` is anchored at the target's workspaces root.
        One log line per removal: path, size, mtime.

        A failure of the cleanup never fails the start: it is logged in one line, the files
        stay, and the clone check then names what is left. What comes back is the agents'
        side's (an mtime the agent set, JSON from the agents' user or an ssh host), so only
        validated fields reach the log: a path only when it is one of the five allowed, a size
        and an mtime only as ints, a reason only as one of the fixed codes; an error's text is
        cleaned with `textsafe.inline` and cut to 200 characters."""
        as_user = target.as_user
        try:  # the probe runs on the agents' side too (sudo, ssh): its failure is no refusal
            present = as_user.exists(place.repo / ".git", "-d")
        except Exception as exc:  # noqa: BLE001 - a cleanup never fails the start
            self.log(f"{p['id']}: git leftovers not cleared: {_shown(exc)}")
            return
        if not present:
            return
        # Mandatory before anything is removed, and a refusal of the start when the clone is
        # another's, as for the worktree prune: not caught here.
        workspace.owned(self.cfg, place, owner, p["id"])
        # The clone's path is built from the resolved root on a local target
        # (workspace.locate), so the root is resolved too, as every local caller here does: a
        # root through a link or a relative one would otherwise put the clone "outside" it.
        root = workspace.agents_root(Path(target.workspaces), target.host)
        try:
            found = as_user.git_leftovers(root, place.repo)
            if not isinstance(found, dict):
                self.log(f"{p['id']}: git leftovers not cleared: no answer")
                return
            if found.get("skipped") is not None:
                why = _known(found["skipped"], gitleftovers.SKIPPED, "unexpected")
                self.log(f"{p['id']}: git leftovers skipped: {why}")
                return
            for item in _entries(found.get("removed"), len(gitleftovers.NAMES)):
                path = _known(item.get("path"), gitleftovers.PATHS, "an unexpected path")
                self.log(
                    f"{p['id']}: removed {path} left by a killed git "
                    f"(size {_shown_size(item.get('size'))}, mtime {_when(item.get('mtime'))})"
                )
            for item in _entries(found.get("kept"), len(gitleftovers.NAMES)):
                path = _known(item.get("path"), gitleftovers.PATHS, "an unexpected path")
                why = _known(item.get("why"), gitleftovers.KEPT, "unexpected")
                given = item.get("size")
                size = f" ({_shown_size(given)} bytes)" if given is not None else ""
                self.log(f"{p['id']}: kept {path}: {why}{size}")
        except Exception as exc:  # noqa: BLE001 - a cleanup never fails the start
            self.log(f"{p['id']}: git leftovers not cleared: {_shown(exc)}")

    def _start(
        self,
        p: dict[str, Any],
        rec: Record,
        place: workspace.Workspace,
        name: str,
        harness: config.Harness,
        agent: dict[str, Any],
        join: bool = False,
        rejoin: bool = False,
        target: Target | None = None,
        view: GateView | None = None,
    ) -> None:
        """The long part of a start, in its own thread: clone if missing, join if needed,
        then tmux; with the binary and sandbox the gate decided on (`view`)."""
        target = target or self.targets[self._default_target()]
        assert target.backend is not None  # noqa: S101 - connected before a launch
        as_user = target.as_user
        owner = agent.get("id") or agent.get("handle") or ""
        try:
            if not self._wants(p["id"], p["generation"]):
                with self.lock:  # stopped or moved on while the task was queued
                    rec.enter(self.now(), "stopped", "stopped_by_hub")
                return
            self._say_if_unsandboxed(p["id"], harness, target, view)
            # A Claude Code subagent's leftover worktree under the clone's `.claude/worktrees/`
            # would read as unsupported and refuse the start (worktree, §15.5): clear it first, by
            # file operations only (the runner runs no git in an existing clone). Only this agent's
            # own existing clone is touched — `workspace.owned` refuses a clone another agent or a
            # person holds before anything is pruned — and a worktree pointing elsewhere is left,
            # so a planted redirect still refuses the start. Gated on either a `.claude/worktrees`
            # directory or a `.git/worktrees` registration, so a stale entry left without its
            # working tree is still cleared; a restart's prune discards uncommitted work in the
            # leftover worktree, since there is no in-session save.
            if as_user.exists(place.repo) and (
                as_user.exists(place.repo / ".claude" / "worktrees", "-d")
                or as_user.exists(place.repo / ".git" / "worktrees", "-d")
            ):
                workspace.owned(self.cfg, place, owner, p["id"])
                try:
                    pruned = as_user.worktree_prune(place.repo)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self.log(f"{p['id']}: worktree prune skipped: {exc}")
                    self.note(p["id"], "worktree prune skipped: <error>", log=False)
                else:
                    if pruned.get("removed"):
                        where = workspace.listed([str(w) for w in pruned["removed"]])
                        self.log(f"{p['id']}: cleared leftover worktree(s): {where}")
                        self.note(p["id"], f"cleared {len(pruned['removed'])} leftover "
                                  "worktree(s): <path>", log=False)  # fmt: skip
                    if pruned.get("left"):  # one it could not remove, or not its own to remove
                        where = workspace.listed([str(w) for w in pruned["left"]])
                        self.log(f"{p['id']}: left worktree(s) the prune did not remove: {where}")
                        self.note(p["id"], f"left {len(pruned['left'])} worktree(s) the prune "
                                  "did not remove: <path>", log=False)  # fmt: skip
            self._clear_git_leftovers(p, place, owner, target)
            workspace.prepare(
                self.cfg, place, p["workspace"].get("repository") or "", owner, p["id"],
                p["workspace"].get("branch"), as_user,
            )  # fmt: skip
            # agy loads what lies in its start directory and above it: a workspace folder holds
            # the clone and nothing else, outside any work tree, at its real path (§15.5).
            workspace.check_folder(place, as_user)
            if join:
                self._join(p, place, owner, rejoin, target)
                with self.lock:
                    rec.joined_generation = p["generation"]
            if workspace.stale_index_lock(place.repo, as_user=as_user):
                with self.lock:
                    rec.detail = "stale_index_lock"
            if not self._wants(p["id"], p["generation"]):  # the clone took a while
                with self.lock:
                    rec.enter(self.now(), "stopped", "stopped_by_hub")
                return
            scratch = self._scratch(p, harness, target)
            with self.lock:  # the layout this session's sandbox is set up for
                rec.scratch_layout = scratch_layout(scratch)
            skill = self._skill(p, target)
            if not self._wants(p["id"], p["generation"]):  # so may a fetch of the skill
                with self.lock:
                    rec.enter(self.now(), "stopped", "stopped_by_hub")
                return
            with self.lock:  # reported with `running` (keep_the_why_unavailable)
                # Any value but null names a skill, a malformed one included (skills.named).
                rec.skill_missing = skill is None and p.get("keep_the_why") is not None
                rec.skill_key = skill.parent.name if skill is not None else None
                rec.skill_known = True
            # Before `_context` removes the old TMPDIR leaf and before the session starts.
            self._stop_codex_daemon(p, harness, target, scratch, view)
            self._stop_former_codex_daemon(p, harness, target, scratch, view)
            built = self._venvs(p, harness, place, target)
            if not self._wants(p["id"], p["generation"]):  # so may a build of the venvs
                with self.lock:
                    rec.enter(self.now(), "stopped", "stopped_by_hub")
                return
            # A reset (§15.6): the generation's first session is a fresh one, never the last
            # conversation resumed; a later resume in it (after `hung`) continues the new one.
            reset = bool(p.get("fresh_session")) and rec.sessions == 0
            # The hub's kind for the repository against `[forges]`, at each start: logged only,
            # `forge_of` alone decides the records and the prompt (card 2b).
            disagrees = config.forge_disagreement(
                self.cfg.forges, config.placement_label(p["id"]), p["workspace"]
            )
            if disagrees is not None:
                self.log(disagrees)
            context = self._context(p, harness, place, target, rec.resume and not reset,
                                    view=view, scratch=scratch, skill=skill,
                                    venvs=built)  # fmt: skip
            # A sandboxed Claude Code placement with no TMPDIR of its own fails closed: its
            # commands would share /tmp/claude-<uid> (tsk-k7svzz2p4v7y). No detail: the list of
            # `harness_refused` details is a closed contract list (§15.7); the cause is logged.
            # Nor without a scratch under a holder its sandbox denies (tsk-c7zzd440x8pn, A2045):
            # that deny keeps out every scratch made after the start.
            # Nor where its sandbox cannot hide the workspaces root (tsk-667qbcp9ea4e): with
            # the root hidden it reads its own clone and scratch there and nothing else.
            why = (adapters.scratch_refusal(context) or adapters.private_tmpdir_refusal(context)
                   or adapters.root_refusal(context))  # fmt: skip
            if why is not None:
                raise workspace.Refused("harness_refused", why=why)
            with self.lock:  # the read rules this session's sandbox is given
                rec.read_rules = adapters.read_rules(context)
            # The push key's agent and record after every refusal, and before the settings and
            # the prompt are built: they deny `git push` and name `maity git push` only where
            # the key is offered. If anything from here to the session's own start fails, the
            # record is emptied and the agent ended here, not left for the tick to find.
            # The tick judges record and agent only once this start is over (`_run_start`).
            began = False
            try:
                began = self._push_key(p, context, target)
                if began:
                    context = dataclasses.replace(context, push_key=True)
                # The token source of a repository whose grant names a token file: its kind
                # and who can read it, or why this placement gets none. A state only; the
                # file is not opened here, and nothing of it is in the line.
                token = adapters.forge_token_state(context)
                if token is not None:
                    self.log(f"{p['id']}: forge token: {token}")
                if harness.id == "codex" and not target.remote:
                    # Its push channel is cleared and (with a key) marked in `launch`: never
                    # beside a former session's worker on the same `.git/maity`, which ends
                    # within its op's own time limit.
                    lock = self._push_lock(p["id"])
                    if not lock.acquire(timeout=pushserve.OP_TIMEOUT + 30):
                        raise OSError("a former session's push request is still being served")
                    try:
                        launch = adapters.launch(context)
                    finally:
                        lock.release()
                    if began:
                        # Served from the tick after its session began (`_serve_pushes`),
                        # with the `.git` this start found (the launch's device and inode);
                        # kept and saved before the session begins, so a runner restarted
                        # right after it goes on serving it. Till then its agent is
                        # "starting", which no tick serves or clears.
                        self._push_open(rec, target, adapters.push_channel(
                            context, int(launch.env[clonecheck.GIT_DEVICE_ENV]),
                            int(launch.env[clonecheck.GIT_INODE_ENV]),
                        ))  # fmt: skip
                else:
                    launch = adapters.launch(context)
                if (scratch is not None and not workspace.scratch_in_tmp(harness.id)
                        and adapters.gets_test_cluster(harness.id)
                        and adapters.pg_dir(scratch) is None):  # fmt: skip
                    self.log(f"{p['id']}: no MAITY_PG_DIR: a PostgreSQL socket under "
                             f"{scratch / adapters.PG} would not fit a Unix socket path; "
                             "set a shorter workspaces root")  # fmt: skip
                self._clear_limit_file(p["id"], target)  # only this run's loop may leave one
                # Nor an activity file: one left from an earlier run is not this run's
                # (§15.14). One that stays is not trusted: nothing of it is reported for this
                # run.
                try:
                    cleared = self._clear_agent_file(self._activity_file(p["id"], target), target)
                except (OSError, subprocess.TimeoutExpired):
                    cleared = False
                if not cleared:
                    self.log(f"{p['id']}: the earlier run's activity.json was not removed; "
                             "no activity is reported for this run")  # fmt: skip
                with self.lock:
                    rec.forget_activity()
                    rec.activity_stale = not cleared
                # The copy this session starts with is on disk before it runs: `gc --skills`
                # reads it from the record, and a service stopped right after the start must
                # not leave the previous run's key there (the review of #2093).
                self.save()
                target.backend.start(
                    name, place.path, launch.argv, launch.env, p["id"], p["generation"]
                )
            except BaseException:
                self._push_retire(p["id"], rec)  # a channel of a start that failed: cleared
                self._push_rollback(p["id"], target, began)
                raise
        except workspace.Refused as refused:
            if refused.why:  # only the service log gets the full local explanation
                self.log(f"{p['id']}: {refused.reason}: {refused.why}")
                safe = (
                    refused.finding.report_reason()
                    if isinstance(refused, workspace.CloneRefused)
                    else "<error>"
                )
                self.note(p["id"], f"{_code_or_dash(refused.reason)}: {safe}", log=False)
            finding = None
            if isinstance(refused, HubRefused) and watch.takes_finding(p):
                finding = self._pickup_finding(p, harness, target, view, refused.detail)
            elif isinstance(refused, workspace.CloneRefused) and watch.takes_finding(p):
                signals = watch.signals(
                    process="gone",
                    exit_code=None,
                    below="unknown",
                    pane_match=[],
                    login="unknown",
                    pickup_code=None,
                )
                finding = self._finding(
                    p["id"],
                    {
                        "cause": "unknown",
                        "signals": signals,
                        "seen_at": self.now() + self.hub_offset,
                    },
                )
            with self.lock:
                rec.enter(self.now(), "failed", refused.reason, detail=refused.detail,
                          exit_code=refused.exit_code)  # fmt: skip
                if finding is not None:
                    self._found(rec, finding)
            return
        except adapters.NotYet as refused:
            # A fail-closed adapter refusal (opencode's model guard): a clean harness_refused,
            # not a crash-loop-counted start failure, since retrying cannot fix a model that is
            # not among the harness's configured ones.
            self.log(f"{name}: {refused}")
            with self.lock:
                rec.enter(self.now(), "failed", "harness_refused", detail="model_unsupported")
            return
        except Retry as again:
            self.log(f"{name}: {again}; trying again in {PICKUP_RETRY:.0f} s")
            self.note(p["id"], f"the pickup got no answer; trying again in {PICKUP_RETRY:.0f} s",
                      log=False)  # fmt: skip
            with self.lock:
                rec.retry_at = self.now() + PICKUP_RETRY
            return
        except scratchop.Unsupported as old:
            # An ssh host whose `maity` predates the codex launch-write op cannot anchor the
            # home. The no-scratch fall-back would put CODEX_HOME back under the hidden state
            # directory (the original incident: no command runs), so refuse the placement with
            # a clear reason the operator can act on, rather than crash-looping it: detail
            # `codex_host_too_old` (docs/api.md §15.7). A hub older than that code refuses the
            # detail; the report then goes once more without it (`_send`). `retry_at` stays
            # None, so the start does not crash-loop and only a new generation retries.
            # `old` carries the host's own message, the host version among it when it names one.
            self.log(
                f"{p['id']}: codex placement refused: the host's maity is too old for the "
                f"codex launch-write op: {old}"
            )
            self.note(p["id"], "codex placement refused: the host's maity is too old for the "
                      "codex launch-write op", log=False)  # fmt: skip
            with self.lock:
                rec.enter(self.now(), "failed", "harness_refused", detail="codex_host_too_old",
                          retry_at=None)  # fmt: skip
            return
        except Exception as exc:  # noqa: BLE001 - a start task never dies leaving `starting`
            # Counted like a quick exit: a passing tmux hiccup is retried after the backoff,
            # a lasting one ends in crash_loop instead of a permanent wrong reason.
            self.log(f"{name}: start failed: {type(exc).__name__}: {exc}")
            self.note(p["id"], "start failed: <error>", log=False)
            now = self.now()
            with self.lock:
                decision = restart.on_exit(
                    self.cfg.limits.restart, rec.crashes, now, now, self.rand
                )
                if decision.crash_loop:
                    rec.enter(now, "failed", "crash_loop", crashes=decision.crashes, retry_at=None)
                else:
                    rec.enter(now, "exited", crashes=decision.crashes, retry_at=decision.retry_at)
            return
        hint = target.attach_hint(name)
        with self.lock:
            rec.session_hint = hint if len(hint) <= 200 and hint.isascii() else None
            rec.resume = False
            rec.binary = context.binary
            if not launch.resumed:
                rec.sessions += 1
        self.log(f"{name}: started generation {p['generation']}")
        how = "resuming its session" if launch.resumed else "a fresh session"
        self.note(p["id"], f"started {harness.id} ({_code_or_dash(p.get('mode'))}) on "
                  f"{target.name}, generation {p['generation']}, {how}",
                  log=False)  # fmt: skip
        if reset and not launch.resumed:
            self.log(f"{name}: reset: a fresh session, the last one not resumed")
            self.note(p["id"], "reset: a fresh session, the last one not resumed", log=False)
        if harness.id == "opencode":  # name the model in effect: the placement's, or the default
            self.log(f"{name}: opencode model {p.get('model') or harness.default_model}")
        self._say_if_unchecked(name, harness, target, view)

    def _say_if_unchecked(
        self, name: str, harness: config.Harness, target: Target, view: GateView | None
    ) -> None:
        """The start log's line about a version other than the checked one, in `check`'s
        words (capabilities.unchecked_warning / unchecked_note)."""
        found = (view or GateView.of(target, harness.id)).found  # the version that started
        version = found.version if found else None
        # The way back as `check` names it; an ssh host's tools are not the runner's.
        tools_dir = None if target.remote else self.cfg.tools_dir
        warning = capabilities.unchecked_warning(harness, version, tools_dir)
        note = capabilities.unchecked_note(harness.id, version, harness.track)
        if (warning or note) is not None:
            self.log(f"{name}: {warning or note}")

    # --- the join (§15.9) -------------------------------------------------------------------

    def _join(
        self,
        p: dict[str, Any],
        place: workspace.Workspace,
        owner: str,
        rejoin: bool,
        target: Target | None = None,
    ) -> None:
        """Pick up a join for the placement and run `maity join` in the clone. The URL and
        the code go to the child on stdin, never on a command line or into a log; the
        credential is written by the agent-side CLI, so the runner never holds it."""
        assert self.client is not None  # noqa: S101 - _launch checks it
        target = target or self.targets[self._default_target()]
        as_user = target.as_user
        if rejoin:  # only a rejoin removes a credential; a failed removal goes on unsaid
            self._clear_agent_file(place.credential, target)
        try:
            pickup = self.client.call(
                "POST",
                f"/runner/placements/{p['id']}/join",
                body={"observed_generation": p["generation"]},
            )
        except hub.HubError as exc:
            if exc.status is None or exc.status >= 500 or exc.status == 429:
                raise Retry("the pickup got no answer") from None  # a re-pickup revokes it
            # A 404 (the placement gone, or no such route) is not the join token's `not_found`.
            gone = exc.status == 404
            reason, why = exc.details.get("reason"), exc.details.get("why")
            self.note(p["id"], refusal_line("pickup", exc.code, reason, why))
            detail = None if gone else join_detail(exc.code, reason)
            if detail is not None and detail != "network":
                raise HubRefused("join_failed", detail) from None
            raise workspace.Refused("join_failed", detail) from None
        url, code = pickup.get("join_url"), pickup.get("code")
        if not isinstance(url, str) or not isinstance(code, str):
            raise workspace.Refused("join_failed")
        joined, why = join.run_join(
            place, url, code, self.cfg.state_dir, as_user, target.agent_path
        )
        if not joined:
            # The child's machine line carries the code only (for `forbidden`, the reason in
            # its place), and the exchange answers `not_found` without a why (§15.9).
            self.note(p["id"], refusal_line("exchange", why))
            if why is not None and why != "network":  # the hub's code, from the machine line
                raise HubRefused("join_failed", why)
            raise workspace.Refused("join_failed", why)
        try:
            if not as_user.direct:
                path = place.credential.parent / state.STATE_FILE
                found = json.loads(as_user.read_whole(path, STATE_MAX, under=place.path))
                member = found.get("member_id") if isinstance(found, dict) else None
            else:
                member = state.load_state(place.credential.parent).get("member_id")
        except (state.StateError, OSError, ValueError) as exc:  # joined; the record catches up
            self.log(f"{place.path.name}: joined, but its state cannot be read: {exc}")
            return
        if isinstance(member, str) and member != owner:
            workspace.rebind(self.cfg.state_dir, place, owner, member)

    def _context(
        self,
        p: dict[str, Any],
        harness: config.Harness,
        place: workspace.Workspace,
        target: Target | None = None,
        resume: bool = False,
        view: GateView | None = None,
        scratch: Path | None = None,
        skill: Path | None = None,
        venvs: tuple[Path, ...] = (),
    ) -> adapters.Context:
        target = target or self.targets[self._default_target()]
        view = view or GateView.of(target, harness.id)
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        agent_dir = agent_dir_for(target.as_user, target.agent_files, p["id"])
        found = view.found
        # The password holder first, so every sandbox of this start is denied a path that exists;
        # only here: an ssh host's sessions get no test cluster (adapters.pg_launch).
        holder = self._pg_holder(target) if target.as_user.here else None
        # A GitLab repository is not asked whether it answers without a login: gh's login is
        # GitHub's and serves no git call of that placement, so it is hidden either way.
        forge = config.forge_of(self.cfg.forges, p["workspace"].get("repository") or "")
        login = self._forge_login(p, harness, view.sandbox, forge)
        private = self._private(target, place, scratch, harness.id, login)
        if holder is not None:
            private = (*private, holder)
        pg_pass = None
        # Not on an ssh host: pgenv runs as this interpreter's module (adapters.pg_launch). Not
        # for a harness whose sandbox refuses the cluster's Unix socket (gets_test_cluster): no
        # password file is drawn for it. The holder is still made and denied, for the others.
        if (holder is not None and scratch is not None and not workspace.scratch_in_tmp(harness.id)
                and adapters.gets_test_cluster(harness.id)
                and target.as_user.here and adapters.pg_dir(scratch) is not None):  # fmt: skip
            pg_pass = self._pg_pass(p, holder, target)
        tmp_parent = self._tmp_scratch_parent(target, harness)
        if tmp_parent is not None:
            self._make_tmp_parent(tmp_parent, target)
        tmpdir = (
            self._tmpdir(p, scratch, target)
            if tmp_parent is not None and harness.id in workspace.OWN_TMPDIR_HARNESSES
            else None
        )
        return adapters.Context(
            placement=p,
            harness=harness,
            binary=found.path if found else None,
            version=found.version if found else None,  # the probe the sandbox gate reads too
            clone=place.repo,
            folder=place.path if place.folder else None,
            agent_dir=agent_dir,
            grant=self._grant(p),
            restart=self.cfg.limits.restart,
            sandbox=view.sandbox,
            hosts=tuple(
                h
                for h in (
                    urllib.parse.urlsplit(self.cfg.hub_url).hostname,
                    repourl.host(p["workspace"].get("repository") or ""),
                )
                if h
            ),
            private=private,
            workspaces=workspace.agents_root(target.workspaces, not target.as_user.here),
            as_user=target.as_user,
            agent_path=target.agent_path,
            agents_home=target.agents_home,
            resume=resume,
            git=self.cfg.git,
            scratch=scratch,
            tmp_scratch_parent=tmp_parent,
            tmpdir=tmpdir,
            pg_pass=pg_pass,
            skill=skill,
            skill_source=self._skill_source(p) if skill is not None else None,
            skill_state=self.cfg.state_dir if skill is not None else None,
            venvs=venvs,
            forge=forge,
        )

    def _skill_source(self, p: dict[str, Any]) -> Path | None:
        """The runner's own checked copy of the skill the placement names, which `_skill`
        made sure of before: what a Codex placement's skills directory is written from."""
        try:
            wanted = skills.named(p)
        except skills.Unavailable:
            return None
        if wanted is None:
            return None
        return skills.plugin_root(self.cfg.skills_dir, *wanted).parent

    def _skill(self, p: dict[str, Any], target: Target) -> Path | None:
        """The Keep the Why skill the placement names (§15.5), as the plugin root of a checked
        copy the agents can read (skills.py); None when it names none, and None with a log line
        when it cannot be had. Where the agents run as the runner's own user on this host (the
        `single` layout), the runner's own copy; elsewhere (the agent_user layout, an ssh host)
        the agents' user may not read the runner's directory, so the checked copy is put below
        that user's home and checked there at every start (skills.deliver, tsk-7casfxb7cn49)."""
        if "keep_the_why" not in p:
            # A hub that sends the field sends it on every placement, null for a project
            # without Keep the Why; one that does not (0.1.0a10 and older) names no skill even
            # where the project uses it, and the runner would deliver nothing without a word
            # (tsk-2k0jcaxfd0ja). Said at each start, as the placement's other start lines.
            self.log(f"{p['id']}: {NO_SKILL_FIELD}")
        try:
            wanted = skills.named(p)
        except skills.Unavailable as exc:
            self.log(f"{p['id']}: no Keep the Why skill: {exc}")
            return None
        if wanted is None:
            return None
        # The copies a session may be reading by path: never swapped for a fresh fetch under it
        # (skills.ensure, tsk-xn6m7cx4ft16). Every record's, this placement's earlier one too, as
        # `gc --skills` keeps them; a record outlives its session, which only keeps more. A
        # running session whose copy is unknown (adopted, `skill_known` False) may read any:
        # then None, and no copy is replaced, as `gc` keeps every copy then (the review of
        # #2669). A `starting` record has no session yet, so it holds nothing. A session ending
        # in its orphan grace has no record any more: unknown too (tsk-6y750whjf96m).
        with self.lock:
            unknown = self.orphans_live or any(
                r.state in LIVE and r.state != "starting" and not r.skill_known
                for r in self.records.values()
            )
            keys = {r.skill_key for r in self.records.values() if r.skill_key}
        in_use: set[str] | None = None if unknown else keys
        try:
            if target.as_user.direct and target.as_user.here and not target.host:
                found = skills.ensure(self.cfg.skills_dir, self.cfg.state_dir, *wanted, in_use)
            else:
                home = self._agents_home(target)
                found = skills.deliver(
                    target.as_user, home, self.cfg.skills_dir, self.cfg.state_dir, *wanted, in_use
                )
            # Resolved on this machine, as the workspaces are (`_context`): a link above the
            # skills directory (a linked home) would otherwise give MAITY_KTW_SKILL_DIR and every
            # harness's rules a path other than the one the sandbox mounts. Only the parts above
            # `<skills_dir>/keep-the-why` can be links (skills.ensure and verify refuse one at or
            # below it), so the copy's key, `found.parent.name`, stays. Never on an ssh host.
            return found.resolve() if target.as_user.here else found
        except (
            skills.Unavailable,
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as exc:
            # RuntimeError: a link loop above the skills directory, on Python before 3.13.
            # ValueError too (a decoding error, the review of #2089): the skill is never what
            # fails a start, so it is never counted as a crash.
            self.log(f"{p['id']}: no Keep the Why skill: {textsafe.inline(str(exc))[:200]}")
            return None

    def _venvs(
        self, p: dict[str, Any], harness: config.Harness, place: workspace.Workspace, target: Target
    ) -> tuple[Path, ...]:
        """The dev venvs `[backend.local] clone_venvs` names, built for this clone (venvs.py,
        cli/context/runner.md): for Claude Code only, and only where the agents run as the
        runner's own user on this host (the `single` layout), so the venvs sit where the runner
        builds them. A venv that cannot be had is logged and left out; it never fails a start."""
        local = self.cfg.local
        if local is None or not local.clone_venvs or harness.id != "claude-code":
            return ()
        if not (target.as_user.direct and target.as_user.here and not target.host):
            self.log(f"{p['id']}: no dev venvs: the runner builds them only where the agents run "
                     "as its own user on this host (the single layout)")  # fmt: skip
            return ()
        repository = p["workspace"].get("repository") or ""
        branch = p["workspace"].get("branch")
        try:
            git_dir = venvs.fetch(self.cfg.venvs_dir, p["id"], repository, branch)
        except (venvs.Unavailable, OSError) as exc:
            self.log(f"{p['id']}: no dev venvs: {textsafe.inline(str(exc))[:200]}")
            return ()
        built = []
        for sub in local.clone_venvs:
            try:
                lock = venvs.lock_of(git_dir, sub)
                venv = venvs.build(self.cfg.venvs_dir, p["id"], sub, lock, place.repo).resolve()
            except (venvs.Unavailable, OSError, ValueError) as exc:
                self.log(f"{p['id']}: no dev venv for {sub}: {textsafe.inline(str(exc))[:200]}")
                continue
            if not venvs.link(place.repo, sub, venv):
                self.log(f"{p['id']}: dev venv for {sub} built; {sub}/.venv in the clone is "
                         "something else and stays as it is")  # fmt: skip
            built.append(venv)
        return tuple(built)

    def _agents_home(self, target: Target) -> Path:
        """The home of the user the agents run as on `target`: the remote login's, read on
        connecting (its agent_files lie in it), or the agents' user's here."""
        if not target.as_user.here:
            assert target.agent_files is not None  # noqa: S101 - connected before a start
            return target.agent_files.parent
        return config.home_of(target.as_user.user) if target.as_user.user else Path.home()

    def _stop_former_codex_daemon(
        self,
        p: dict[str, Any],
        harness: config.Harness,
        target: Target,
        scratch: Path | None,
        view: GateView | None,
    ) -> None:
        """A placement that started in the former per-project layout and moved into the holder
        left that home's daemon running: only its close stopped it, and a placement that keeps
        running never closes (tsk-51ee14fexd7f). The first Codex start in the holder in this
        runner process, per target and workspaces root, stops it too (`_stop_codex_daemon` with
        `former_home`); that home is usually gone, which says nothing. The mark is not saved, so
        the next runner process asks again (A3094), and it is per target, so a placement moved
        to another host has that host's former home checked (A3095)."""
        if harness.id != "codex" or scratch_layout(scratch) != "holder":
            return
        key = (p["id"], target.name, str(target.workspaces))
        with self.lock:
            if key in self.former_codexd_checked:
                return
            self.former_codexd_checked.add(key)
        old = workspace.scratch_of(target.workspaces, p["project_id"], p["id"], target.host,
                                   former=True)  # fmt: skip
        self._stop_codex_daemon(p, harness, target, old, view, former_home=True)

    def _stop_codex_daemon(
        self,
        p: dict[str, Any],
        harness: config.Harness,
        target: Target,
        scratch: Path | None,
        view: GateView | None,
        closing: bool = False,
        former_home: bool = False,
    ) -> None:
        """A Codex start stops the app-server daemon an earlier start left in the placement's
        CODEX_HOME (codexd): it is detached from the pane's process group, so a stop's TERM
        never reached it, and it keeps the first start's TMPDIR, a leaf `_context` is about to
        remove (tsk-n6sajs3gyh8h). In the start thread, outside the lock: it may take seconds.
        With the binary the session starts and the home its launch env names. A failed stop is
        logged and the start goes on. `closing`: the same stop when the placement is closed,
        before its scratch goes (`_clear_scratch`); its log lines say the close goes on.
        `former_home`: the former layout's home, which a start in the holder also checks
        (tsk-51ee14fexd7f). It is usually gone, which is no news, so that line is not logged;
        every other line says it is about the former-layout home."""
        if harness.id != "codex":
            return
        found = (view or GateView.of(target, harness.id)).found
        if found is None or not found.path:
            return  # the gate refuses a Codex start without its binary
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        going = "the close goes on" if closing else "the start goes on"

        def say(line: str) -> None:
            if former_home and line.startswith("no codex-home yet"):
                return
            self.log(f"{p['id']}: former-layout home: {line}" if former_home
                     else f"{p['id']}: {line}")  # fmt: skip

        # The agents' home as the target found it when it was set up or connected: no account
        # lookup or remote call outside the stop's deadline.
        if target.agents_home is None:
            say(f"the agents' home is not known; no Codex app-server daemon stopped, {going}")
            return
        # The path `agent_dir_for` returns, made nothing of: `_context` makes it, and here no
        # work may run outside the stop's deadline. With a scratch the home ignores it anyway.
        agent_dir = target.agent_files / "agents" / p["id"]
        # The root the home is checked from, link by link: a directory the runner makes and
        # checks itself. For a scratch, the workspaces root every scratch op is anchored at
        # (scratch._under, three levels up in either layout); without one, the agents' files.
        root = scratch.parents[2] if scratch is not None else target.agent_files
        try:
            codexd.stop_codex_daemon(
                target.as_user, found.path, adapters.codex_home_of(scratch, agent_dir), root,
                target.agents_home, target.agent_path, say, going,
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - a daemon stop never refuses the start
            say(f"the Codex app-server daemon stop failed: {type(exc).__name__}")

    def _tmpdir(self, p: dict[str, Any], scratch: Path | None, target: Target) -> Path | None:
        """A short TMPDIR of the placement's own where its scratch's `tmp` leaves no room for a
        Unix socket (adapters.scratch_tmpdir), as under the default `~/maity-workspaces`:
        `tmp` in a fresh leaf under the per-user `/tmp` parent this placement's sandbox hides
        (workspace.tmp_scratch_of, made as agy's scratch is, `_tmp_scratch`), opened again for
        this placement alone (adapters) and removed with it (`_clear_scratch`). Called only for
        a placement that is given that parent and whose sandbox lets it write the re-opened
        `tmp` (workspace.OWN_TMPDIR_HARNESSES: Codex and Claude Code, on this machine). None
        where the scratch's own `tmp` fits, where a leaf would not fit either (a long uid on
        macOS), or where it cannot be made: a Codex session then starts with no TMPDIR, as
        before, and a sandboxed Claude Code one is refused in `_start`
        (adapters.private_tmpdir_refusal; tsk-0zb9mgzmbwn4, tsk-k7svzz2p4v7y)."""
        if scratch is not None and adapters.scratch_tmpdir(scratch) is not None:
            return None
        try:
            uid = target.as_user.uid()
            longest = workspace.tmp_scratch_of(uid, "0" * 32) / "tmp"
        except (OSError, workspace.Refused):
            return None
        if not adapters.fits_socket(longest):
            return None
        leaf = self._tmp_scratch(p, target, "temp directory")
        return None if leaf is None else leaf / "tmp"

    def _make_tmp_parent(self, parent: Path, target: Target) -> None:
        """Create the per-user `/tmp` scratch parent (0700, owned by the agents' user) before a
        placement that only hides it starts, so the deny path the sandbox is given is a real
        directory. A missing deny path leaves some sandboxes a placeholder file at it; an agy
        placement of the same user would then see a file where its parent must be and get no
        scratch. Best effort: a failure is logged, the hiding still holds, and the agy start
        makes the parent itself if it is still missing."""
        try:
            scratch.tmp_make_parent(parent, target.as_user)
        except (scratchop.OnTheWay, OSError, subprocess.SubprocessError) as exc:
            self.log(f"the shared /tmp scratch parent was not pre-created on {target.name}: "
                     f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip

    def _tmp_scratch_parent(self, target: Target, harness: config.Harness) -> Path | None:
        """The agy per-user `/tmp` scratch parent to hide from this placement's sandbox, or None.
        Only a placement whose sandbox hides that parent is given it (workspace.hides_tmp_scratch_
        parent): such a placement may run as the same user as an agy one, so the parent is hidden
        from it and the deny/none path is set to it; an agy placement owns it and is not given it
        here, and a harness that opens no such rule (opencode, stub) is given None so the runner
        pre-creates nothing for it. None too where there is no local `/tmp` scratch (an ssh host,
        or no uid). This single field drives both the sandbox's deny path (adapters) and the
        runner's pre-create (_make_tmp_parent), so the two cannot name different placements."""
        if not workspace.hides_tmp_scratch_parent(harness.id) or not target.as_user.here:
            return None
        try:
            uid = target.as_user.uid()
        except OSError:
            return None
        return workspace.TMP_SCRATCH_ROOT.resolve() / f"maity-scratch-{uid}"

    def _scratch(self, p: dict[str, Any], harness: config.Harness, target: Target) -> Path | None:
        """The placement's scratch, made as the agents' user with `tmp` in it (§15.5); None
        for a harness that gets none (workspace.SCRATCH_HARNESSES). A restart or an adoption
        finds the beside-clone scratch as it was; agy's `/tmp` scratch is emptied and remade
        with a fresh name at every start, so nothing in it survives a restart (`_tmp_scratch`).
        Through a link the agents made the runner makes nothing, and a scratch it cannot make
        (a host whose `maity` has no `scratchop` yet) is none either: the session then starts
        without one, and the log says why (a sandboxed Claude Code start is then refused,
        adapters.scratch_refusal). The holder `<root>/.scratch` is stricter: one that is a
        link, another user's, or cannot be made refuses the start (workspace.Refused). agy's
        scratch goes under `/tmp` instead of beside the clone, its sandbox being unable to
        write there."""
        if harness.id not in workspace.SCRATCH_HARNESSES:
            return None
        if workspace.scratch_in_tmp(harness.id):
            return self._tmp_scratch(p, target)
        # Every scratch under the one holder `<root>/.scratch`, checked at each start: a real
        # directory of the agents' user, reached without following a link, or no start at all,
        # since a Claude Code sandbox denies that holder to keep every other scratch out
        # (tsk-c7zzd440x8pn). An ssh host whose `maity` has no holder op keeps the former
        # per-project layout and its per-project denies. A holder that cannot be made for any
        # other reason refuses the start too: without it the session would start with no holder
        # deny, so a later scratch would not be hidden from it (the security leg's P3, A2047).
        root = workspace.agents_root(target.workspaces, target.host)
        former = False
        try:
            holder = workspace.scratch_holder_of(root, target.host)
            scratch.make_holder(root, holder, target.as_user)
        except scratchop.Unsupported:
            former = True
        except (OSError, subprocess.SubprocessError) as exc:  # OnTheWay included
            raise workspace.Refused(
                "harness_refused",
                why=f"the scratch holder on {target.name} is not usable: "
                f"{textsafe.inline(str(exc))[:200]}",
            ) from None
        path = workspace.scratch_of(target.workspaces, p["project_id"], p["id"], target.host,
                                    former=former)  # fmt: skip
        if not former:
            self._note_former_layout(target, p["id"])
        try:
            scratch.make(path, target.as_user)
        except scratchop.OnTheWay:
            self.log(f"{p['id']}: no scratch: a directory on the way to {path} is a link")
            return None
        except (OSError, subprocess.SubprocessError) as exc:  # a host's maity without it, too
            self.log(f"{p['id']}: no scratch on {target.name}: {textsafe.inline(str(exc))[:200]}")
            return None
        return path

    def _note_former_layout(self, target: Target, starting: str) -> None:
        """Log, once per change, the running Claude Code placements on `target` whose session
        was not started in the holder (Record.scratch_layout): started before this runner made
        scratches under `<root>/.scratch` (a record from before has none), or on the former
        layout. Their sandboxes do not deny the holder, so a scratch made there stays readable
        from them until they are restarted, which the upgrade procedure does (tsk-c7zzd440x8pn).
        Taken from what each start recorded, not from the directories found (A2045): a restart
        leaves its former scratch until the close, and an adopted older session may have none.
        Named by id, so an operator can check the window is closed."""
        with self.lock:
            old = [p["id"] for p in self.desired
                   if p["id"] != starting and p.get("harness") == "claude-code"
                   and (rec := self.records.get(p["id"])) is not None
                   and rec.state == "running" and rec.scratch_layout != "holder"
                   and (rec.target or self._default_target()) == target.name]  # fmt: skip
        found = tuple(sorted(old))
        with self.lock:
            if self.former_noted.get(target.name, ()) == found:
                return
            self.former_noted[target.name] = found
        if found:
            self.log(f"{target.name}: scratches are made under {workspace.SCRATCH} now, while "
                     "these Claude Code placements still run on the former layout and can read "
                     f"them until restarted: {', '.join(found)}")  # fmt: skip

    def _note_earlier_rules(self, target: Target) -> None:
        """Log, once per change, the running Claude Code placements on `target` whose record
        names no read rules (Record.read_rules is None), as a record written before the field
        existed does not. Such a session runs with the read rules it was started with;
        restarting it gives it the current ones, which the upgrade procedure does
        (tsk-667qbcp9ea4e). Taken from what each start recorded. Not one known to run without
        its sandbox (Record.sandbox False), which has no such rules. Named by id, so an
        operator can see when none is left."""
        with self.lock:
            old = [p["id"] for p in self.desired
                   if p.get("harness") == "claude-code"
                   and (rec := self.records.get(p["id"])) is not None
                   and rec.state == "running" and rec.read_rules is None
                   and rec.sandbox is not False
                   and (rec.target or self._default_target()) == target.name]  # fmt: skip
            found = tuple(sorted(old))
            if self.earlier_rules_noted.get(target.name, ()) == found:
                return
            self.earlier_rules_noted[target.name] = found
        if found:
            self.log(f"{target.name}: these Claude Code placements run with the read rules "
                     "they were started with; restart each to give it the current ones: "
                     f"{', '.join(found)}")  # fmt: skip

    def _pg_holder(self, target: Target) -> Path | None:
        """The test clusters' password holder (scratchop.PG_HOLDER) under `target`'s workspaces
        root, made 0700 before any settings of this start are written, so its path exists when
        a sandbox is told to deny it; None when it cannot be made (the log says why), and then
        no session of this start gets a test cluster."""
        root = workspace.agents_root(target.workspaces, target.host)
        holder = root / scratchop.PG_HOLDER
        try:
            target.as_user.pg("make", root, holder)
        except (scratchop.OnTheWay, OSError, subprocess.SubprocessError) as exc:
            self.log(f"no test cluster password holder on {target.name}: "
                     f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
            return None
        return holder

    def _pg_pass(self, p: dict[str, Any], holder: Path, target: Target) -> Path | None:
        """The placement's password file in `holder`, drawn once and kept across restarts; None
        when it is not one the runner vouches for (the log says why), and then the session gets
        no test cluster: without the password it would be made with trust."""
        leaf = holder / str(p["id"])
        try:
            made = target.as_user.pg("make", holder.parent, leaf)
        except (scratchop.OnTheWay, OSError, subprocess.SubprocessError) as exc:
            self.log(f"{p['id']}: no MAITY_PG_DIR: {textsafe.inline(str(exc))[:200]}")
            return None
        if made.get("pg_pass") is not True:
            self.log(f"{p['id']}: no MAITY_PG_DIR: its password file is not one the runner made")
            return None
        return leaf

    def _tmp_scratch(self, p: dict[str, Any], target: Target, what: str = "scratch") -> Path | None:
        """agy's scratch under the host's shared temp directory (workspace.tmp_scratch_of),
        owned by the uid agy runs as: its sandbox makes the beside-clone `.scratch` read-only,
        so the scratch goes to the host-shared writable location instead. Any earlier leaf of
        this placement is removed and a leaf with a fresh, random name is made, so nothing
        carries across a restart; the chosen name is recorded (TMP_NAMES_FILE) so the session
        and the supervisor find this placement's own scratch again. None when the uid is unknown
        (an ssh host) or a level is a link or a directory another user holds, the session then
        starting without one.

        The new name is recorded *before* the leaf is made, so a crash or an OnTheWay between
        the make and a later save can never orphan a leaf the runner cannot find again. The
        previous run's leaf is removed first, while it is still the recorded name; its name is
        dropped from the record only once it is actually gone. A leaf that cannot be removed is
        kept on record (`scratch_stale`) and tried again at every start and at the close, so a
        failed removal orphans nothing (review A1769). `what` names the leaf in the log: the
        agy scratch, or a placement's own TMPDIR (`_tmpdir`)."""
        try:
            uid = target.as_user.uid()
        except OSError as exc:
            self.log(f"{p['id']}: no {what} on {target.name}: {textsafe.inline(str(exc))[:200]}")
            return None
        self._remove_stale(p, target, uid)
        with self.lock:
            old = self.scratch_names.get(p["id"])
        if old is not None:  # a prior run's leaf: the leaf is made fresh each start
            try:
                scratch.tmp_remove(workspace.tmp_scratch_of(uid, old), target.as_user)
            except (OSError, subprocess.SubprocessError) as exc:  # OnTheWay included
                self.log(f"{p['id']}: previous {what} leaf not removed on {target.name}: "
                         f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
                if not isinstance(exc, scratchop.OnTheWay):  # a link or a foreign one: left
                    with self.lock:  # kept on record, tried again at the next start or close
                        kept = self.scratch_stale.setdefault(p["id"], [])
                        if old not in kept:
                            kept.append(old)
            except workspace.Refused:
                pass  # not a leaf name the runner makes: nothing to remove
            else:  # gone: drop its recorded name before the new one takes its place
                with self.lock:
                    if self.scratch_names.get(p["id"]) == old:
                        del self.scratch_names[p["id"]]
                self._save_scratch_names()
        leaf = secrets.token_hex(16)
        try:
            path = workspace.tmp_scratch_of(uid, leaf)
        except workspace.Refused:
            return None
        with self.lock:  # recorded before the leaf is made: a crash after the make cannot orphan it
            self.scratch_names[p["id"]] = leaf
        self._save_scratch_names()
        try:
            scratch.tmp_make(path, target.as_user)
        except (scratchop.OnTheWay, OSError, subprocess.SubprocessError) as exc:
            # The name stays recorded; the next start removes or replaces it, so it is not orphaned.
            self.log(f"{p['id']}: no {what} on {target.name}: {textsafe.inline(str(exc))[:200]}")
            return None
        return path

    def _remove_stale(self, p: dict[str, Any], target: Target, uid: int | None = None) -> bool:
        """Try again to remove every leaf of this placement that an earlier start could not
        (`scratch_stale`); True when none is left. A link or a directory another user holds
        is logged and dropped, as a scratch's would be; any other failure keeps the leaf on
        record for the next try."""
        with self.lock:
            stale = list(self.scratch_stale.get(p["id"], ()))
        if not stale:
            return True
        if uid is None:
            try:
                uid = target.as_user.uid()
            except OSError:
                return False
        left: list[str] = []
        for leaf in stale:
            try:
                scratch.tmp_remove(workspace.tmp_scratch_of(uid, leaf), target.as_user)
            except workspace.Refused:
                continue  # not a leaf name the runner makes: nothing to remove
            except scratchop.OnTheWay as exc:
                self.log(f"{p['id']}: earlier leaf left on {target.name}: "
                         f"{textsafe.inline(str(exc))[:200]}")  # fmt: skip
            except (OSError, subprocess.SubprocessError) as exc:
                self.log(f"{p['id']}: earlier leaf not removed on {target.name}: {exc}")
                left.append(leaf)
        with self.lock:
            if left:
                self.scratch_stale[p["id"]] = left
            else:
                self.scratch_stale.pop(p["id"], None)
        self._save_scratch_names()
        return not left

    def _scratch_location(self, p: dict[str, Any], target: Target) -> tuple[Path, bool] | None:
        """Where a placement's scratch is on `target` and whether it is the `/tmp` one (agy):
        beside the clone, or under the shared temp directory for a harness whose sandbox cannot
        write beside the clone. Decided from the placement's own recorded harness, not an active
        config entry, so a placement closed after its harness was taken out of the configuration
        is still swept. None when the `/tmp` one cannot be worked out (an ssh host has no uid, or
        no leaf name was recorded for this placement). workspace.Refused for a bad token."""
        if workspace.scratch_in_tmp(p.get("harness") or ""):
            try:
                uid = target.as_user.uid()
            except OSError:
                return None
            with self.lock:
                leaf = self.scratch_names.get(p["id"])
            if leaf is None:
                return None
            return workspace.tmp_scratch_of(uid, leaf), True
        return workspace.scratch_of(target.workspaces, p["project_id"], p["id"], target.host), False

    def _private(
        self, target: Target, place: workspace.Workspace, scratch: Path | None = None,
        harness_id: str = "", forge_login: bool = False,
    ) -> tuple[Path, ...]:  # fmt: skip
        """What the agent's sandbox may not read, as the agents' side of `target` sees it: its
        user's home secrets, its own files (every agent's socket, log and settings), the
        other clones' credentials and the other placements' scratch (all but `scratch`, its
        own) it can list; here also the runner's state and config. For a harness whose `maity`
        runs outside its sandbox (`harness_id`), `maity`'s own state in the home as well, and
        with `forge_login` (`_forge_login`) the forge login."""
        outside = harness_id in MAITY_OUTSIDE_HARNESSES
        login = forge_login and outside
        as_user = target.as_user
        assert target.agent_files is not None  # noqa: S101 - connected before a launch
        try:
            others = other_credentials(target.workspaces, place.repo, as_user)
        except workspace.Refused:
            self.log(f"{place.path.name}: not every clone under {target.workspaces} on "
                     f"{target.name} could be listed; not starting an agent whose sandbox "
                     "might read another's credential")  # fmt: skip
            raise
        try:
            others += other_scratches(target.workspaces, scratch, as_user, target.host)
        except workspace.Refused:
            self.log(f"{place.path.name}: not every scratch under {target.workspaces} on "
                     f"{target.name} could be listed; not starting an agent whose sandbox "
                     "might read another placement's scratch")  # fmt: skip
            raise
        # Every forge token file too (config.RepositoryGrant.forge_token_file), where the agents
        # run, so also on an ssh host, as the configuration spells it there: the file is the
        # agents' user's to read, and this deny is all that keeps a sandboxed command from it.
        # `maity glab mr merge` reads it outside the sandbox (MAITY_OUTSIDE_HARNESSES).
        tokens = tuple(Path(g.forge_token_file) for g in self.cfg.repositories.values()
                       if g.forge_token_file is not None)  # fmt: skip
        if not as_user.here:  # an ssh host: its home was read on connecting
            return private_paths(None, target.agent_files.parent, place.repo, others,
                                 (target.agent_files, *tokens), here=False,
                                 maity_outside=outside, forge_login=login)  # fmt: skip
        home = config.home_of(as_user.user) if as_user.user else Path.home()
        # Every push key's file too (pushkey.py): on this machine, where the file is. In the
        # `single` layout the agents' user is the file's owner, and this deny is what keeps a
        # sandboxed command from reading it.
        keys = tuple(g.push_key for g in self.cfg.repositories.values() if g.push_key is not None)
        return private_paths(self.cfg.state_dir, home, place.repo, others,
                             (self.cfg.path, target.agent_files, *keys, *tokens),
                             maity_outside=outside, forge_login=login)  # fmt: skip

    def _forge_login(
        self, p: dict[str, Any], harness: config.Harness, sandbox: bool,
        forge: str = ghpr.GITHUB,
    ) -> bool:  # fmt: skip
        """Whether gh's login directory (FORGE_LOGIN) is hidden from this placement's sandbox.
        Every sandboxed Claude Code placement whose repository is GitLab's (`forge`, the
        runner's `[forges]`, by the repository's host, port or not): never asked, and whether
        or not it has a push record, since gh's login is GitHub's, that placement's own git
        gets no credential from it, and `maity gh` and `maity git push` refuse there; so the
        directory is hidden whether the repository is public or not, and no call goes to its
        host at the start. A sandboxed Claude Code placement of a GitHub repository: only with
        a push record (`adapters.push_record`'s repository), which the check asks, and only
        where it answers without a login now (`adapters.answers_anonymously`). A placement
        without a repository has no host `[forges]` could list, so it is GitHub's without a
        push record: unchanged. Only the directory: a login in the macOS Keychain is not
        covered. Logged per placement as a state only: public, login directory hidden;
        private, unchanged; or gitlab, login directory hidden."""
        if not sandbox:
            return False
        if forge == ghpr.GITLAB:
            if harness.id != "claude-code":
                return False
            self.log(f"{p['id']}: forge login: {adapters.LOGIN_GITLAB}")
            return True
        repository = adapters.pushed_repository(harness.id, p)
        if not repository:
            return False
        public = adapters.answers_anonymously(repository)
        state_text = adapters.LOGIN_PUBLIC if public else adapters.LOGIN_PRIVATE
        self.log(f"{p['id']}: forge login: {state_text}")
        return public

    def _default_target(self) -> str:
        return next(iter(self.targets), "local")

    def _wants(self, pid: str, generation: int) -> bool:
        with self.lock:
            return any(
                p["id"] == pid and p["generation"] == generation and p["desired"] == "running"
                for p in self.desired
            )

    # --- sessions nobody wants -------------------------------------------------------------

    def _orphans(
        self, target: Target, sessions: dict[str, Session], wanted: set[str], now: float
    ) -> None:
        """A session labelled with a placement this runner no longer has (deleted while it
        was offline) ends after `stop_grace_max`. A session without a label is one being
        started, or not this runner's: never touched."""
        for name, session in sessions.items():
            if session.placement is None or session.placement in wanted:
                self.orphans.pop(name, None)
                continue
            backend = target.backend
            assert backend is not None  # noqa: S101 - a target in the snapshot is connected
            if session.dead:
                backend.kill(name)
                self.orphans.pop(name, None)
                continue
            first = self.orphans.setdefault(name, now)
            if now - first >= self.cfg.limits.stop_grace_max + KILL_AFTER:
                backend.kill(name)
                self.log(f"{name}: ended (orphaned: placement {session.placement} is gone)")
            elif now - first >= self.cfg.limits.stop_grace_max:
                backend.terminate(session)

    # --- advertising -----------------------------------------------------------------------

    def sessions_on(self, harness_id: str, binary: str | None) -> int:
        """Running sessions of `harness_id` that started with another binary than `binary`
        (`sessions_on_older`, §15.16); unknown binaries (started before this) count too."""
        with self.lock:
            harness_of = {p["id"]: p["harness"] for p in self.desired}
            return sum(
                1
                for pid, rec in self.records.items()
                if rec.state == "running"
                and harness_of.get(pid) == harness_id
                and rec.binary != binary
            )

    def binaries_in_use(self) -> set[str] | None:
        """The harness binaries live sessions started from, so `tools.prune` keeps their
        versions; None when a live session's binary is not known."""
        with self.lock:
            live = [r for r in self.records.values()
                    if r.state in ("starting", "running", "stopping")]  # fmt: skip
            if any(r.binary is None for r in live):
                return None
            return {r.binary for r in live if r.binary is not None}

    def advertise_now(self) -> None:
        """`PATCH /runner` at once: the capabilities themselves changed (a tool, §15.16)."""
        self._advertise(None, self.now(), force=True)

    def advertised_capabilities(self) -> dict[str, Any]:
        """A copy of the capabilities for serve's `hello`, with the live `running` counts in it.

        `hello` runs on serve's connection thread while `_advertise` runs on this tick thread,
        and both reach the one shared capabilities dict. The copy is read under `self.lock` -- the
        lock `_advertise`'s write-back also takes -- so the two coordinate over the `running`
        fields and a reconnect carries the count last counted here, never the `running: 0` the
        dict was first built with (the reconnect that leaves the hub reading 0/N while agents run,
        tsk-yfc9n6kmvs52)."""
        with self.lock:
            if not isinstance(self.capabilities, dict):
                return self.capabilities  # type: ignore[return-value]
            caps = {**self.capabilities}
            caps["targets"] = [
                dict(t) if isinstance(t, dict) else t for t in self.capabilities.get("targets", [])
            ]
            return caps

    def reconnected(self) -> None:
        """Serve calls this after each `hello`. The hub's stored `running` is then whatever that
        hello carried, which may be stale, so mark an invalidation: bump the generation so the
        next `_advertise` sends even when the count is 0, the counts dict is empty, or the count
        is unchanged. The invalidation is a generation, not an emptied cache -- an empty cache
        reads as `nothing to send` (a 0 count never reaches the hub, tsk-yfc9n6kmvs52)."""
        with self.lock:
            self.invalidation_gen += 1

    def _advertise(self, running: dict[str, int] | None, now: float, force: bool = False) -> None:
        """`PATCH /runner` with the targets' `running` and reachability: at most every
        ADVERTISE_EVERY seconds for a changed count, at once (`force`) for reachability, and
        always once an invalidation (a reconnect) is pending, whatever the count."""
        if self.client is None or self.capabilities is None:
            return
        with self.lock:
            # Zero counts are left out, so a runner with nothing running matches its hello.
            counts = {
                k: v
                for k, v in (self.advertised_counts if running is None else running).items()
                if v
            }
            gen = self.invalidation_gen
            dirty = gen != self.advertised_gen  # a reconnect is pending
            # A pending invalidation sends regardless of the count being unchanged or throttled.
            if (
                not force
                and not dirty
                and (counts == self.advertised_counts or now - self.advertised_at < ADVERTISE_EVERY)
            ):
                return
            total = sum(counts.values())
            caps = {**self.capabilities, "running": total}
            entries = []
            for entry in caps.get("targets", []):
                target = self.targets.get(entry.get("name"))
                entry = {**entry, "running": counts.get(entry.get("name"), 0)}
                if target is not None:
                    entry["reachable"] = target.reachable
                    entry["unreachable_since"] = stamp(target.unreachable_since)
                entries.append(entry)
            caps["targets"] = entries
        # The network call is made without the lock held.
        try:
            self.client.call("PATCH", "/runner", body={"capabilities": caps})
        except hub.HubError as exc:
            self.log(f"supervisor: advertising running={total} failed ({exc})")
            return
        with self.lock:
            # Commit only if no invalidation arrived while this PATCH was in flight; otherwise a
            # stale (older) PATCH would write its counts into `advertised_counts`/the
            # capabilities, over the live state. Left uncommitted it stays dirty (its captured
            # `gen` is older than the reconnect's) and the next tick re-sends.
            if self.invalidation_gen != gen:
                return
            self.advertised_counts, self.advertised_at = counts, now
            # Advance the advertised generation only on a live send (`running` is the tick's
            # per-target counts). A forced cached send (`running is None`: `advertise_now`, a
            # reachability change) leaves the generation behind, so a reconnect's invalidation
            # stays pending and the next live tick re-sends the current count, not the cache.
            if running is not None:
                self.advertised_gen = gen
            # The live counts also go back into the shared capabilities, so serve's next `hello`
            # carries this total and these per-target counts, not the 0 the dict was built with.
            # `self.lock` guards these `running` fields -- the one place the tick thread and
            # serve's hello thread coordinate over the shared dict (see `advertised_capabilities`).
            self.capabilities["running"] = total
            for entry in self.capabilities.get("targets", []):
                entry["running"] = counts.get(entry.get("name"), 0)

    # --- reports ---------------------------------------------------------------------------

    def _body(self, rec: Record) -> dict[str, Any]:
        window = self.cfg.limits.restart.crash_window
        counting = rec.reason == "crash_loop" or bool(rec.crashes)
        return {
            "seq": rec.seq,
            "observed_generation": rec.generation,
            "state": rec.state,
            "reason": rec.reason,
            "detail": rec.detail,
            "exit_code": (
                rec.exit_code
                if rec.state in ("exited", "failed", "stopped", "rate_limited")
                else None
            ),
            "restarts": rec.restarts,
            # Only to a hub that knows the field: an older one refuses a report that has it.
            **({"sessions": rec.sessions} if rec.reports_sessions else {}),
            "retry_at": stamp(rec.retry_at) if rec.state in ("exited", "rate_limited") else None,
            "crash_count": len(rec.crashes) if counting else None,
            "crash_window_seconds": window if counting else None,
            "deadline_at": stamp(rec.deadline_at) if rec.state == "stopping" else None,
            "target": rec.target or self._default_target(),
            "since": stamp(rec.since),
            "session_hint": rec.session_hint if rec.state in ("starting", "running") else None,
            # What the watch found (§15.7), once, and only to a hub that takes it.
            **({"finding": rec.finding} if rec.reports_finding and rec.finding else {}),
            # A supervised run's activity (§15.14), only to a hub whose placements carry
            # `health`: an older one refuses a report with a field it does not know.
            **({"last_activity_at": stamp(rec.activity_at)} if rec.reports_health else {}),
            **({"run": rec.run} if rec.reports_health and rec.run and rec.state == "running"
               else {}),  # fmt: skip
        }

    def _report(self, desired: list[dict[str, Any]]) -> None:
        with self.lock:
            outgoing: list[tuple[str, Record, dict[str, Any]]] = []
            for p in desired:
                rec = self.records.get(p["id"])
                if rec is None or rec.state is None:
                    continue
                key = rec.key()
                # A report carrying a finding goes again as it is, with its `seq`, until it is
                # settled: its reply may only be lost, and the hub knows a report by its `seq`
                # alone, so a copy in a new one would give the finding twice (Codex A1957).
                # The new state is reported right after it.
                held = rec.pending is not None and "finding_n" in rec.pending
                if (
                    not held and key != rec.acked
                    and (rec.pending is None or rec.pending["key"] != key)
                ):  # fmt: skip
                    self._pend(p, rec, key)
                if rec.pending is not None:
                    outgoing.append((p["id"], rec, rec.pending))
        if not outgoing or self.client is None:
            return
        self.save()  # the seq is on disk before it is sent
        for pid, rec, pending in outgoing:
            again: dict[str, Any] | None = pending
            while again is not None:
                again = self._send(pid, rec, again)

    def _pend(self, p: dict[str, Any], rec: Record, key: list[Any]) -> None:
        """The next report of `rec`, with the next `seq`, as its `pending`. A body that cannot
        be built leaves the record as it was, so the other placements' reports still go: the
        activity the agents' side gave is dropped, and the next tick builds it without."""
        try:
            body = self._body(rec)
        except Exception as exc:  # noqa: BLE001 - one record never stops the rest
            self.log(f"report for {p['id']} not built: {type(exc).__name__}")
            rec.activity_at = None
            return
        rec.seq = max(rec.seq, p.get("seq") or 0) + 1  # validated in update()
        body["seq"] = rec.seq
        rec.pending = {"key": key, "body": body}
        # The finding stays on the record until a report carrying it is taken (Codex A1940):
        # a body that replaces this one before then carries it on.
        if "finding" in body:
            rec.pending["finding_n"] = rec.finding_n
        if not rec.quiet():
            self.note(p["id"], _state_text(rec))  # the line `changed` writes

    def _send(self, pid: str, rec: Record, pending: dict[str, Any]) -> dict[str, Any] | None:
        """POST one report (§15.8). Returns the report to send at once in its place, with the
        same `seq` -- the same report with `detail: null` when the hub refused it as `invalid`
        for its detail alone, or without its `finding` when it refused it for the finding
        alone -- else None. A report refused as `invalid` is never sent again as it was: the
        same body meets the same refusal every tick and the hub never records the state.
        Any other `invalid` is dropped: the record counts as settled until its state changes,
        and the next change reports afresh, carrying a finding the dropped report held on to
        it once; refused a second time, the finding is dropped (Codex A1957, Gemini A2033).
        A finding refused alone is dropped at once, its state still reported. A failure that
        is no refusal of the body (no answer, an authentication refusal, `429`, `5xx`,
        maintenance) sends the same body with its `seq` again on the next tick (Codex A1965).
        The stripped report and the drop are saved at once, so a restart before the end of the
        tick never sends the refused body again."""
        assert self.client is not None  # noqa: S101 - _report checks it
        try:
            self.client.call("POST", f"/runner/placements/{pid}/status", body=pending["body"])
        except hub.HubError as exc:
            if exc.code in ("stale_generation", "not_found"):
                with self.lock:  # the hub moved on: settled, until the state changes
                    if rec.pending is pending:
                        rec.acked, rec.pending = pending["key"], None
                    self._delivered(rec, pending)
                return None
            if _refused(exc):
                fields = exc.details.get("fields")
                detail = pending["body"].get("detail")
                if isinstance(fields, dict) and set(fields) == {"detail"} and detail is not None:
                    # A hub older than the detail code (or one that pairs it otherwise): the
                    # state, reason and seq still stand, and a refused report stored nothing,
                    # so the seq is still free. A finding in it goes along unchanged.
                    self.log(f"report for {pid} refused for its detail {detail!r} ({exc}); "
                             "sent again without the detail")  # fmt: skip
                    stripped = {**pending, "body": {**pending["body"], "detail": None}}
                    with self.lock:
                        if rec.pending is not pending:
                            return None
                        rec.pending = stripped
                    # On disk before it is sent, like the first: a restart then sends the
                    # stripped report, never the refused one again.
                    self.save()
                    return stripped
                finding_only = (
                    isinstance(fields, dict) and bool(fields) and "finding" in pending["body"]
                    and all(k == "finding" or str(k).startswith("finding.") for k in fields)
                )  # fmt: skip
                if finding_only:
                    # The finding is what the hub refuses: the state still stands and goes at
                    # once without it, with the same seq, so a failed state still reaches the
                    # owner (Gemini A2033). The finding is dropped, unless a newer one took its
                    # place meanwhile.
                    self.log(f"report for {pid} refused for its finding ({exc}); "
                             "sent again without it, the finding dropped")  # fmt: skip
                    body = {k: v for k, v in pending["body"].items() if k != "finding"}
                    stripped = {k: v for k, v in pending.items() if k != "finding_n"}
                    stripped["body"] = body
                    with self.lock:
                        if rec.pending is not pending:
                            return None
                        rec.pending = stripped
                        self._delivered(rec, pending)
                    self.save()  # a restart sends the stripped report, never the refused one
                    return stripped
                if "finding_n" in pending:
                    # Settled as dropped, as any other `invalid` (Gemini A2033): never sent
                    # again as it was, and the next state change carries the finding on once;
                    # a second refusal drops it (Codex A1957).
                    with self.lock:
                        if rec.pending is pending:
                            rec.acked, rec.pending = pending["key"], None
                        kept = self._finding_refused(rec, pending)
                    said = "the next change carries its finding" if kept else "its finding dropped"
                    self.log(f"report for {pid} refused as invalid ({exc}); dropped, {said}")
                    self.save()
                    return None
                self.log(f"report for {pid} refused as invalid ({exc}); dropped, "
                         "the next change reports afresh")  # fmt: skip
                with self.lock:
                    if rec.pending is not pending:
                        return None
                    rec.acked, rec.pending = pending["key"], None
                self.save()  # the drop is on disk: a restart does not send it again
                return None
            self.log(f"report for {pid} not taken ({exc}); sent again on the next tick")
            return None
        with self.lock:
            if rec.pending is pending:
                rec.acked, rec.pending = pending["key"], None
            self._delivered(rec, pending)
        return None

    @staticmethod
    def _delivered(rec: Record, pending: dict[str, Any]) -> None:
        """The report `pending` is settled: the finding it carried is done with, unless a
        newer one took its place meanwhile."""
        if pending.get("finding_n") is not None and pending["finding_n"] == rec.finding_n:
            rec.finding = None

    @staticmethod
    def _finding_refused(rec: Record, pending: dict[str, Any]) -> bool:
        """The hub refused a report carrying the finding: the next report carries it on, but
        a finding refused twice is dropped, since it may be what the hub refuses, and it must
        not hold every later report back. True while the record still holds a finding for the
        next report (this one carried on, or a newer one), False when it was dropped."""
        n = pending.get("finding_n")
        if n is None or n != rec.finding_n:
            return rec.finding is not None
        if rec.finding_refused == n:
            rec.finding = None
            return False
        rec.finding_refused = n
        return True


def _refused(exc: hub.HubError) -> bool:
    """A definitive answer about the body: the hub validated it and refused it (400
    `invalid`). Anything else proves nothing about the body or about whether an earlier try
    was taken: no answer, a 5xx, 408, 429, or an authentication refusal such as
    `timestamp_skew`. So the same body with the same `seq` goes again (Codex A1957, A1965)."""
    return exc.status == 400 and exc.code == "invalid"


def scratch_layout(scratch: Path | None) -> str | None:
    """`holder` for a scratch at `<root>/.scratch/<project>/<id>`, `former` for one at
    `<root>/<project>/.scratch/<id>`, None for none or one elsewhere (agy's under `/tmp`)."""
    holder = adapters.scratch_holder(scratch)
    if scratch is None or holder is None:
        return None
    return "former" if holder == scratch.parent else "holder"


def local_backend(cfg: config.Config) -> Tmux:
    """The tmux server of `cfg`'s local backend (also for `stop-all`, without the hub)."""
    backend = targets.local(cfg, {}).backend
    assert backend is not None  # noqa: S101 - built by targets.local
    return backend


def approved(state_dir: Path) -> dict[str, Any]:
    """Placements the operator approved on this host (`maity-runner approve`)."""
    return state.load_state(state_dir, name=APPROVED_FILE)


def build(cfg: config.Config, client: hub.Client | None, log: Log,
          probes: dict[str, capabilities.Probe],
          capabilities_: dict[str, Any] | None = None,
          found: list[Target] | None = None) -> Supervisor:  # fmt: skip
    """The supervisor for `cfg`'s targets: `local`, or one per ssh host."""
    by_name = {t.name: t for t in (found if found is not None else targets.build(cfg, probes))}
    supervisor = Supervisor(
        cfg, by_name["local"].backend if "local" in by_name else None, client, log, probes,
        capabilities=capabilities_, targets=by_name,
    )  # fmt: skip
    supervisor.load()
    return supervisor
