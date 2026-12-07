"""The thread that keeps the runner's managed harness tools (§15.16): installs a missing one
at start, looks for a newer version once a day, carries out the owner's `Update now`, and
advertises `capabilities.tools`. Its own hub client, so an install that takes minutes never
holds up the event wait; it reads `GET /runner` at most once a minute, and only while some
tool is updated.

A version is used from the next session start on: the probe of the harness is replaced, and
the supervisor launches with its absolute path; a running session keeps the binary it
started with (`Record.binary`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from maity import __version__, hub
from maity.stamp import parse_stamp
from maity.stamp import stamp as stamp
from maity_runner import capabilities, config, installers, tools
from maity_runner.asuser import AsUser

CHECK_EVERY = 24 * 3600.0
READ_EVERY = 60.0
LOGIN_TIMEOUT = 30
# The tool's own question whether it is logged in; exit 0 means yes (§15.16 "Logins").
LOGIN_STATUS = {"claude-code": ("auth", "status"), "codex": ("login", "status")}

Log = Callable[[str], None]


def cap(harness: config.Harness) -> str | None:
    """The highest version the runner's update may take: the sandbox-checked one under
    `track = "checked"` (the default), none under `"newest"` or without a checked version."""
    return capabilities.CHECKED.get(harness.id) if harness.track == "checked" else None


def _age(text: str | None, now: float) -> float | None:
    then = parse_stamp(text, strict=True)
    return None if then is None else now - then.timestamp()


def managed(harness: config.Harness) -> bool:
    return harness.install or harness.update != "never"


def logged_in(harness_id: str, binary: str, as_user: AsUser) -> bool:
    """The tool's own login answer; the runner never reads or handles a credential."""
    args = LOGIN_STATUS.get(harness_id)
    if args is None:
        return True
    try:
        done = as_user.run([binary, *args], timeout=LOGIN_TIMEOUT)
    except Exception:  # noqa: BLE001 - a tool that cannot answer is not logged in
        return False
    return done.returncode == 0


# Each probe's own answer for "not logged in": its exit code, and where the same code also
# means an error, the line it then writes (security review A1942). `codex login status`
# exits 1 with the line "Not logged in", and also exits 1 on an error, with another line.
# Claude Code has no entry, so none of its answers is `needed` (the lead, seq 189704): ops'
# live check (2026-11-21) saw `claude auth status` answer a logout and an unreadable
# configuration the same way (exit 1, `"loggedIn": false`), so a logout cannot be told from
# an error; a real logout shows as a restart and then `hung`, which costs availability only.
LOGIN_NEEDED: dict[str, tuple[int, str | None]] = {
    "codex": (1, "Not logged in"),
}


def login_state(
    harness_id: str, binary: str | None, as_user: AsUser, agent_path: str | None = None
) -> str:
    """The tool's own login answer as the watch's `login` signal (§15.7): `ok` on exit 0,
    `needed` only on the probe's documented "not logged in" answer (LOGIN_NEEDED), and
    `unknown` for anything else: another exit, a timeout, an error, a harness without a
    probe (agy, opencode, …) or no binary. `needed` ends a placement as `failed`/`auth`
    with no restart, so a flaky probe must never give it (security review A1942). Unlike
    `logged_in`, neither a missing probe nor a failed one counts as an answer. Through sudo
    or on an ssh host the probe runs with the agents' PATH (`agent_path`), as the harness
    probe does: a tool there finds its own helpers on it (Gemini review A1941)."""
    args = LOGIN_STATUS.get(harness_id)
    if args is None or not binary:
        return "unknown"
    env = {"PATH": agent_path} if not as_user.direct and agent_path else None
    try:
        done = as_user.run([binary, *args], env=env, timeout=LOGIN_TIMEOUT)
    except Exception:  # noqa: BLE001 - a probe that cannot run says nothing about the login
        return "unknown"
    if done.returncode == 0:
        return "ok"
    needed = LOGIN_NEEDED.get(harness_id)
    if needed is None or done.returncode != needed[0]:
        return "unknown"
    if needed[1] is None:
        return "needed"
    said = f"{done.stdout or ''}\n{done.stderr or ''}".splitlines()
    return "needed" if any(line.strip() == needed[1] for line in said) else "unknown"


@dataclass
class Keeper:
    cfg: config.Config
    client: hub.Client | None
    log: Log
    probes: dict[str, capabilities.Probe]  # the supervisor's own dict, replaced in place
    advertised: dict[str, Any]  # the capabilities object hello and PATCH /runner send
    agent_path: str
    as_user: AsUser
    sessions_on: Callable[[str, str | None], int] = lambda harness_id, binary: 0
    advertise: Callable[[], None] = lambda: None
    # The local target's own sandbox state (targets.Target.sandbox, .held), replaced in place
    # with the probe: the supervisor refuses or starts a placement on what they say.
    sandbox: dict[str, bool] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)
    # The binaries running sessions started from; None when one of them is not known.
    binaries_in_use: Callable[[], set[str] | None] = lambda: set()
    # The supervisor's lock, under which its start gate reads probes, sandbox and held: the
    # three change together, never half seen (supervisor.GateView).
    guard: threading.RLock = field(default_factory=threading.RLock)
    now: Callable[[], float] = time.time
    pause: Callable[[float], None] = time.sleep
    lock: threading.RLock = field(default_factory=threading.RLock)
    started: bool = False

    # --- what the runner reports ----------------------------------------------------------

    def entries(self) -> list[dict[str, Any]]:
        """`capabilities.tools`: one per harness the configuration lists, and `maity`."""
        out = []
        for harness in self.cfg.harnesses.values():
            if harness.id == "stub":
                continue
            found = self.probes.get(harness.id)
            if managed(harness):
                entry = tools.report(
                    self.cfg.tools_dir,
                    harness.id,
                    install=harness.install,
                    update=harness.update,
                    sessions_on_older=self.sessions_on(harness.id, found.path if found else None),
                )
                if entry["state"] == "missing" and harness.install:
                    entry["state"] = "installing"
                if found is not None and found.reason == "login_needed":
                    entry["state"], entry["reason"] = "login_needed", None
            else:  # what it finds, untouched (§15.16: nothing changes from today)
                version = found.version if found is not None else None
                entry = {
                    "id": harness.id, "install": False, "update": "never",
                    "version": version, "previous_version": None, "latest": None,
                    "state": "current" if version else "missing", "reason": None,
                    "checked_at": None, "updated_at": None, "sessions_on_older": 0,
                    "update_requested_at": None,
                }  # fmt: skip
            out.append(entry)
        out.append(
            {
                "id": "maity", "install": False, "update": "never",
                "version": capabilities.ascii_text(__version__, 80), "previous_version": None,
                "latest": None, "state": "current", "reason": None, "checked_at": None,
                "updated_at": None, "sessions_on_older": 0, "update_requested_at": None,
            }  # fmt: skip
        )
        return out

    def refresh(self, harness: config.Harness) -> bool:
        """Probe the harness again: the managed binary, its version answer, its login, and
        its OS sandbox at that binary and version (an install, update or rollback changes
        all of them). Whether anything the runner advertises changed."""
        found = capabilities.probe(harness, self.agent_path, self.as_user, self.cfg.tools_dir)
        if found.available and managed(harness) and found.path is not None:
            if not logged_in(harness.id, found.path, self.as_user):
                found = capabilities.Probe(found.path, found.version, "login_needed")
        tools_ok = capabilities.sandbox_available(
            harness, self.agent_path, self.as_user, self.cfg.tools_dir
        )
        on = tools_ok and capabilities.sandbox_version_ok(harness.id, found.version)
        held = capabilities.sandbox_held(harness.id, tools_ok, found.version)
        with self.guard:
            changed = self.probes.get(harness.id) != found or self.sandbox.get(harness.id) != on
            self.probes[harness.id] = found
            self.sandbox[harness.id] = on
            if held:
                self.held.add(harness.id)
            else:
                self.held.discard(harness.id)
        for entry in self.advertised.get("harnesses", []):
            if entry.get("id") == harness.id:
                entry.update(
                    version=found.version,
                    available=found.available,
                    reason=found.reason,
                    sandbox="n/a" if harness.id == "stub" else "on" if on else "off",
                )
        return changed

    def publish(self) -> None:
        with self.lock:
            self.advertised["tools"] = self.entries()
        self.advertise()

    # --- what the runner does -------------------------------------------------------------

    def take(self, harness: config.Harness, requested_at: str | None = None) -> None:
        factory = tools.INSTALLERS.get(harness.id)
        if factory is None:
            return
        state = tools.load(self.cfg.tools_dir, harness.id)
        self.log(
            f"tools: {harness.id}: {'installing' if state.version is None else 'checking'}"
            + (f" (Update now of {requested_at})" if requested_at else "")
        )
        result = tools.take(
            self.cfg.tools_dir,
            harness.id,
            factory(),
            stamp(self.now()),
            requested_at=requested_at,
            started=self.publish,
            cap=cap(harness),
        )
        if result.state == "failed":
            self.log(f"tools: {harness.id}: failed ({result.reason})")
            # tools.take keeps only the reason code, so the CPU refusal (installers' agy gate,
            # before any fetch) is named here: only for that failure, never for another one.
            if harness.id == "antigravity" and result.reason == "installer_failed":
                refusal = installers.agy_cpu_refusal()
                if refusal is not None:
                    self.log(f"tools: {harness.id}: {refusal}")
        elif result.version != state.version:
            self.log(f"tools: {harness.id}: {result.version} for new sessions")
        if result.held is not None and result.state != "failed":
            self.log(f"tools: {harness.id}: {result.latest} offered, held at {result.held}"
                     ' (track = "checked")')  # fmt: skip
        self.refresh(harness)
        self.publish()

    def requests(self) -> list[tuple[str, str]]:
        """The owner's `Update now` requests, from `GET /runner` (§15.16)."""
        if self.client is None:
            return []
        try:
            view = self.client.call("GET", "/runner")
        except hub.HubError as exc:
            self.log(f"tools: reading Update now failed ({exc})")
            return []
        items = view.get("update_requests") if isinstance(view, dict) else None
        found = []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get("tool"), str):
                at = item.get("requested_at")
                if isinstance(at, str):
                    found.append((item["tool"], at))
        return found

    def step(self) -> None:
        """One round: the first install, the daily check, the requests, a login the owner
        has since given, and the versions no session uses any more."""
        now = self.now()
        for harness in self.cfg.harnesses.values():
            if not managed(harness):
                continue
            current = tools.binary(self.cfg.tools_dir, harness.id)
            known = self.probes.get(harness.id)
            moved = (str(current) if current else None) != (known and known.path)
            waiting = known is not None and known.reason == "login_needed"
            # `maity runner tools rollback` on this machine, or a login asked for again
            if self.started and (moved or waiting) and self.refresh(harness):
                self.publish()
            state = tools.load(self.cfg.tools_dir, harness.id)
            if state.version is None and not harness.install:
                pass  # `install = false`: a missing tool is never installed, not even by Update now
            elif not self.started and state.version is None:
                self.take(harness)
            elif harness.update == "daily":
                age = _age(state.checked_at, now)
                if age is None or age >= CHECK_EVERY:
                    self.take(harness)
            for version in tools.prune(self.cfg.tools_dir, harness.id, self.binaries_in_use()):
                self.log(f"tools: {harness.id}: {version} removed, no session uses it")
        self.started = True
        if not any(h.update == "daily" for h in self.cfg.harnesses.values()):
            return
        for tool_id, requested_at in self.requests():
            asked = self.cfg.harnesses.get(tool_id)
            if asked is None or asked.update != "daily":
                continue  # the hub refuses those; one that slips through is left standing
            state = tools.load(self.cfg.tools_dir, tool_id)
            if state.update_requested_at == requested_at:
                continue
            if state.version is None and not asked.install:
                # `install = false`: Update now updates, it never installs. The report names
                # the request as settled, so the hub drops it rather than keep it standing.
                with tools.locked(self.cfg.tools_dir, tool_id):
                    state = tools.load(self.cfg.tools_dir, tool_id)
                    state.update_requested_at = requested_at
                    tools.save(self.cfg.tools_dir, tool_id, state)
                self.log(f"tools: {tool_id}: Update now of {requested_at} skipped, not installed"
                         " and install = false")  # fmt: skip
                self.publish()
                continue
            self.take(asked, requested_at=requested_at)

    def run(self, stopping: threading.Event) -> None:
        for harness in self.cfg.harnesses.values():
            if managed(harness):
                self.refresh(harness)
        self.publish()
        while not stopping.is_set():
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - the keeper never takes the runner down
                self.log(f"tools: {type(exc).__name__}: {exc}")
            stopping.wait(READ_EVERY)
