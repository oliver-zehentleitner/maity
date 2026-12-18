"""`maity-runner serve`: the connection to the hub (runner design §5.2, docs/api.md §15.8).

`hello` opens a runner session and hands over the placements and a cursor; one long-poll
on `/runner/events` keeps the runner `listening` and wakes it; after every wake, and every
REREAD_INTERVAL regardless, it re-reads `/runner/placements`. An event is a wake-up only, so
a lost or duplicated one costs nothing. What happens to the placements is `reconcile`, the
local backend's business (R3); this module only keeps the desired state current.

A connection error, a 5xx, a 429, a clock skew or local state that cannot be written (a full
disk) backs off with full jitter and starts again with `hello`. A revoked credential, a
configuration error, a hub that refuses the runner, a state directory that cannot be written
at the start and a second `serve` taking over the stream end the service with EXIT_CONFIG,
which the systemd unit does not restart: retrying cannot fix any of them. Agents keep running in
every case; ending them is a placement's or the operator's decision, never the connection's.
"""

from __future__ import annotations

import os
import random
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from maity import clonecheck, hub, sign, state, textsafe
from maity.redact import safe_url
from maity.stamp import stamp as utc_stamp

from . import capabilities, config, filelock, keeper, supervisor, targets

EXIT_CONFIG = 78  # EX_CONFIG; RestartPreventExitStatus in the unit
POLL_WAIT = 55
POLL_SLACK = 15.0  # the request timeout beyond the long-poll's own wait
REREAD_INTERVAL = 600.0
BACKOFF_CAP = 60.0
BACKOFF_RESET = 30.0  # a long-poll that lasted this long proves the connection
POLL_FLOOR = 1.0  # an empty long-poll that returned sooner is waited out: never spin
RETRY_AFTER_CAP = 3600.0
LOCK_FILE = "serve.lock"
STATUS_FILE = "status.json"
RUNNER_FILE = "runner.json"  # written by `pair`: hub, runner id, credential id
REVOKE = "revoke the runner in the dashboard"


class Fatal(Exception):
    """Retrying cannot help: the service ends with EXIT_CONFIG."""


class Stop(BaseException):
    """SIGTERM or SIGINT: stop polling; the agents keep running."""


def utc(stamp: float | None = None) -> str:
    return utc_stamp(stamp)


def log(message: str) -> None:
    """One line per event on standard error, in a format a service manager keeps."""
    print(f"{utc()} maity-runner: {message}", file=sys.stderr, flush=True)


def fatal_reason(err: hub.HubError) -> str | None:
    """Why `err` ends the service, or None when backing off and saying `hello` again can
    help (no answer, a 5xx, 408, 429, a clock skew the client could not settle in one go)."""
    if err.code == "credential_revoked":
        return (
            "the runner's credential was revoked; re-pair the runner in the dashboard and run "
            "`maity-runner pair` here, or remove the runner"
        )
    if err.code == "timestamp_skew" or err.status is None:
        return None
    if err.status in (408, 429) or err.status >= 500:
        return None
    return f"the hub refuses this runner: {textsafe.inline(str(err))}"


def backoff(attempt: int, err: hub.HubError | None, rand: Callable[[], float]) -> float:
    """Full jitter: uniform in [0, min(cap, 2^attempt)] seconds, never below Retry-After."""
    delay = rand() * min(BACKOFF_CAP, 2.0**attempt)
    if err is not None and err.retry_after is not None:
        delay = max(delay, min(err.retry_after, RETRY_AFTER_CAP))
    return delay


@dataclass
class Service:
    cfg: config.Config
    client: hub.Client
    advertised: dict[str, Any]
    # Takes the placements and `read_at`, the supervisor's clock when the read started.
    reconcile: Callable[..., None] = lambda placements, read_at=None: None
    # The hub's closed placements of this runner (§15.8 `closed=true`), for their scratch.
    closed: Callable[[list[dict[str, Any]]], None] = lambda placements: None
    actual: Callable[[], list[dict[str, Any]]] = lambda: []
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    rand: Callable[[], float] = random.random
    cursor: int | None = None
    session_id: str | None = None
    placements: list[dict[str, Any]] = field(default_factory=list)
    last_read: float = 0.0
    connected: bool = False
    supervisor: supervisor.Supervisor | None = None
    keeper: keeper.Keeper | None = None

    # --- one connection --------------------------------------------------------------------

    def hello(self) -> None:
        # The supervisor's copy carries the live `running` counts; `self.advertised` holds only
        # the 0 the dict was built with, which a reconnect would otherwise re-assert to the hub
        # (tsk-yfc9n6kmvs52). Fall back to the base dict when no supervisor is wired (tests).
        caps = (
            self.advertised
            if self.supervisor is None
            else self.supervisor.advertised_capabilities()
        )
        started = self._started()
        packet = self.client.call(
            "POST",
            "/runner/hello",
            body={"client": hub.CLIENT, "capabilities": caps, "actual": self.actual()},
        )
        runner = packet.get("runner") if isinstance(packet, dict) else None
        self.session_id = runner.get("session_id") if isinstance(runner, dict) else None
        cursor = packet.get("cursor")
        self.cursor = cursor if isinstance(cursor, int) else 0
        self.connected = True
        if self.supervisor is not None and isinstance(packet, dict):  # the watch's hub time
            self.supervisor.clock(packet.get("server_time"))
        log(f"connected as {self._name(runner)}; session {textsafe.inline(self.session_id)}")
        self._forge_kinds(packet.get("projects"))
        self._take(packet.get("placements"), started)

    def _forge_kinds(self, projects: Any) -> None:
        """Each project whose `forge_kind` from the hub differs from `[forges]`, logged at every
        hello (card 2b). Only a warning; `check` never compares, as the hello changes state."""
        for entry in projects if isinstance(projects, list) else []:
            name = entry.get("full_name") if isinstance(entry, dict) else None
            line = config.forge_disagreement(self.cfg.forges, config.project_label(name), entry)
            if line is not None:
                log(line)

    def poll(self) -> bool:
        """One long-poll; True when it returned events (a wake-up)."""
        answer = self.client.call(
            "GET",
            "/runner/events",
            query=[("after", str(self.cursor or 0)), ("wait", str(POLL_WAIT))],
            timeout=POLL_WAIT + POLL_SLACK,
        )
        if not isinstance(answer, dict):
            raise hub.HubError("the event stream answered with something that is not an object")
        if answer.get("superseded"):
            raise Fatal(
                "another `maity-runner serve` with this credential took over the event stream; "
                "run one service per runner"
            )
        cursor = answer.get("cursor")
        if isinstance(cursor, int):
            self.cursor = cursor
        if self.supervisor is not None:  # the watch measures in hub time (§15.8, §15.14)
            self.supervisor.clock(answer.get("server_time"))
        items = answer.get("items")
        return bool(items)

    def read_placements(self) -> None:
        started = self._started()
        answer = self.client.call("GET", "/runner/placements")
        self._take(answer.get("items") if isinstance(answer, dict) else None, started)
        self.read_closed()

    def _started(self) -> float | None:
        """The supervisor's clock (the watch's) as a read of the placements starts: the hub
        sampled each placement's `session` after it, never before, so the watch counts the
        facts as read at this moment, not when the answer came (Codex A2048)."""
        return self.supervisor.now() if self.supervisor is not None else None

    def read_closed(self) -> None:
        """The closed placements whose scratch the supervisor removes (§15.5). A hub that
        refuses the read leaves them for the next one; it never ends the service."""
        try:
            answer = self.client.call("GET", "/runner/placements", query=[("closed", "true")])
        except hub.HubError as exc:
            if exc.status is None or exc.status >= 500 or exc.status == 429:
                raise
            log(f"closed placements not read: {textsafe.inline(str(exc))}")
            return
        items = answer.get("items") if isinstance(answer, dict) else None
        self.closed([p for p in items or [] if isinstance(p, dict)])

    def _take(self, placements: Any, read_at: float | None = None) -> None:
        self.placements = [p for p in placements or [] if isinstance(p, dict)]
        self.last_read = self.monotonic()
        self.write_status()
        self.reconcile(self.placements, read_at=read_at)

    @staticmethod
    def _name(runner: Any) -> str:
        if not isinstance(runner, dict):
            return "this runner"
        return f"{textsafe.inline(runner.get('name'))} ({textsafe.inline(runner.get('id'))})"

    # --- the loop --------------------------------------------------------------------------

    def run(self) -> int:
        """Until a fatal answer (EXIT_CONFIG) or Stop (raised by the signal handler)."""
        attempt = 0
        while True:
            try:
                self.hello()
                # The hello just (re)set the hub's `running` count to what it carried; have the
                # supervisor re-PATCH the live total on its next tick even if it has not changed,
                # so a reconnect never leaves a stale count standing (tsk-yfc9n6kmvs52).
                if self.supervisor is not None:
                    self.supervisor.reconnected()
                while True:
                    started, before = self.monotonic(), self.cursor
                    woken = self.poll()
                    held = self.monotonic() - started
                    if held >= BACKOFF_RESET:
                        attempt = 0
                    if held < POLL_FLOOR and (not woken or self.cursor == before):
                        # An answer that neither held nor moved the cursor: never spin.
                        self.sleep(POLL_FLOOR - held)
                    # Also when the watch asks for facts newer than its trigger: an agent's join
                    # or a renewed listen wakes no runner. At most one read per poll round, so
                    # never more often than a long-poll allows (§15.14, ops' live check).
                    wants = self.supervisor is not None and self.supervisor.wants_placements()
                    if woken or wants or self.monotonic() - self.last_read >= REREAD_INTERVAL:
                        self.read_placements()
            except Fatal as exc:
                return self._fatal(str(exc))
            except OSError as exc:  # local files, never the network (that is HubError)
                # The state directory worked at the start (one_service): a full disk or a
                # passing error, which a later try can get past. Ending with EXIT_CONFIG would
                # leave the agents unsupervised until someone starts the service by hand.
                attempt += 1
                delay = backoff(attempt, None, self.rand)
                self.connected = False
                log(f"local state cannot be written: {exc}; trying again in {delay:.0f} s")
                self.sleep(delay)
            except hub.HubError as exc:
                until = hub.maintenance_until(exc)
                if until is not None:
                    # A window (§16.12): sleep it out, then say `hello` again; an exit would
                    # only have the unit restart it over and over for the whole window.
                    delay = hub.maintenance_sleep(exc, self.rand)
                    self.connected = False
                    self._status_or_log(error=f"maintenance until {until} UTC", retry_in=delay)
                    log(f"maintenance until {until} UTC; trying again in {delay:.0f} s")
                    self.sleep(delay)
                    continue
                reason = fatal_reason(exc)
                if reason is not None:
                    return self._fatal(reason)
                attempt += 1
                delay = backoff(attempt, exc, self.rand)
                self.connected = False
                text = textsafe.inline(str(exc))  # the hub's words: one line, no escapes
                self._status_or_log(error=text, retry_in=delay)
                log(f"{text}; trying again in {delay:.0f} s")
                self.sleep(delay)

    def _fatal(self, reason: str) -> int:
        self.connected = False
        try:
            self.write_status(error=reason)
        except OSError:
            pass  # the reason goes to the log either way
        log(f"stopping: {reason}. Agents keep running.")
        return EXIT_CONFIG

    # --- local state -----------------------------------------------------------------------

    def _status_or_log(self, error: str, retry_in: float) -> None:
        """`write_status` while backing off; a status that cannot be written is logged, and
        the backoff goes on (a full disk ends no service)."""
        try:
            self.write_status(error=error, retry_in=retry_in)
        except OSError as local:
            log(f"local state cannot be written: {local}")

    def write_status(self, error: str | None = None, retry_in: float | None = None) -> None:
        """`<state_dir>/status.json`, read by `maity-runner status` without the hub."""
        state.save_state(
            self.cfg.state_dir,
            {
                "pid": os.getpid(),
                "connected": self.connected,
                "session_id": self.session_id,
                "cursor": self.cursor,
                "error": error,
                "retry_at": utc(time.time() + retry_in) if retry_in is not None else None,
                "placements": [
                    {
                        **{
                            k: p.get(k)
                            for k in ("id", "project", "project_id", "generation", "desired")
                        },
                        "agent": (p.get("agent") or {}).get("handle"),
                    }
                    for p in self.placements
                    # never a path or a line from an unchecked id
                    if isinstance(p.get("id"), str) and clonecheck.PLACEMENT_ID.fullmatch(p["id"])
                ],
                "updated_at": utc(),
            },
            name=STATUS_FILE,
        )


# --- the command -----------------------------------------------------------------------------


@contextmanager
def stop_on_signals() -> Iterator[None]:
    def handler(signum: int, frame: Any) -> None:
        raise Stop

    previous = {s: signal.signal(s, handler) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for signum, old in previous.items():
            signal.signal(signum, old)


@contextmanager
def one_service(state_dir: Path) -> Iterator[None]:
    """An exclusive lock on the state directory for the `with` (filelock.exclusive, never
    waiting): a second `serve` on the same host is refused at start, before it probes a
    harness or reaches a host, instead of taking the event stream from the first and leaving
    both stopped on `superseded`. `stop-all` and `gc --yes` hold it too, so no service starts
    under them. Fatal when another holds it."""
    with ExitStack() as stack:  # only the taking is refused, never the body's errors
        try:
            stack.enter_context(filelock.exclusive(state_dir / LOCK_FILE, wait=False))
        except filelock.Held:
            raise Fatal(f"another `maity-runner serve` already runs on {state_dir}") from None
        yield


def connect_hosts(
    cfg: config.Config, hosts: list[targets.Target], say: Callable[[str], None]
) -> None:
    """Each ssh host reached once before the first hello, so what is advertised is what the
    hosts have; one that does not answer is advertised unreachable. A harness a host has
    unavailable is logged with its reason, as the local target's is."""
    for target in hosts:
        try:
            target.connect(cfg.harnesses)
            target.reachable = True
        except OSError as exc:
            say(f"target {target.name}: unreachable ({exc})")
            continue
        for harness_id, found in target.probes.items():
            if not found.available:
                say(f"target {target.name}: harness {harness_id} is advertised as "
                    f"unavailable ({found.reason})")  # fmt: skip


def paired_key(cfg: config.Config, runner_state: dict[str, Any]) -> sign.SigningKey:
    """The runner's signing key, after the checks that need no harness, host or hub: paired
    with this hub, a credential there, the state directory and the credential private. Fatal
    otherwise. `serve` runs them before its lock, so an unpaired runner hears to pair first."""
    base = hub.hub_base(cfg.hub_url)
    paired = runner_state.get("hub")
    if paired and paired != base:
        raise Fatal(
            f"the credential in {cfg.state_dir} was issued by {safe_url(paired)}, not by "
            f"{base}; pair again for this hub"
        )
    try:
        if not state.has_credential(cfg.state_dir):
            raise Fatal(f"no runner credential in {cfg.state_dir}; run `maity-runner pair` first")
        state.check_private(cfg.state_dir, REVOKE)
        state.check_private(state.credential_path(cfg.state_dir), REVOKE)
        return sign.signing_key(state.read_credential(cfg.state_dir))
    except (state.StateError, sign.CredentialFormatError) as exc:
        raise Fatal(str(exc)) from None


def open_service(cfg: config.Config, runner_state: dict[str, Any]) -> Service:
    """The service for `cfg`: every harness probed or every ssh host reached, the
    supervisor and the keeper built. Fatal when the state directory cannot be used."""
    key = paired_key(cfg, runner_state)
    base = hub.hub_base(cfg.hub_url)
    probes: dict[str, capabilities.Probe] = {}
    found_targets = None
    if cfg.backend == "ssh":
        found_targets = targets.build(cfg, probes)
        connect_hosts(cfg, found_targets, log)
    else:
        path = capabilities.agent_path(cfg, os.environ.get("PATH", ""))
        as_user = cfg.as_user()
        probes = {
            h.id: capabilities.probe(h, path, as_user, cfg.tools_dir)
            for h in cfg.harnesses.values()
        }
        for harness_id, found in probes.items():
            if not found.available:
                log(f"harness {harness_id} is advertised as unavailable ({found.reason})")
    service = Service(
        cfg, hub.Client(base, key), capabilities.build(cfg, probes, targets=found_targets)
    )
    # Its own client: reports go out while the connection thread sits in a long-poll.
    sup = supervisor.build(
        cfg, hub.Client(base, key), log, probes, service.advertised, found_targets
    )
    service.reconcile, service.actual, service.closed = sup.update, sup.actual, sup.closed
    service.supervisor = sup
    if found_targets is None and any(keeper.managed(h) for h in cfg.harnesses.values()):
        # Only a runner that manages a tool advertises `tools` (§15.16): a hub from before
        # them refuses the field, and a runner that manages none stays as it was for it.
        # Its own client: an install takes minutes and never holds up the event wait.
        service.keeper = keeper.Keeper(
            cfg,
            hub.Client(base, key),
            log,
            probes,
            service.advertised,
            capabilities.agent_path(cfg, os.environ.get("PATH", "")),
            cfg.as_user(),
            sessions_on=sup.sessions_on,
            advertise=sup.advertise_now,
            sandbox=sup.targets["local"].sandbox if "local" in sup.targets else {},
            held=sup.targets["local"].held if "local" in sup.targets else set(),
            binaries_in_use=sup.binaries_in_use,
            guard=sup.lock,
        )
        service.advertised["tools"] = service.keeper.entries()
    return service


def serve(config_path: Path) -> int:
    try:
        cfg = config.load(config_path)
    except config.ConfigError as exc:
        for problem in exc.problems:
            log(problem)
        return EXIT_CONFIG
    missing = config.unsupported(cfg)
    if missing:
        for problem in missing:
            log(problem)
        return EXIT_CONFIG
    # Held from before the first probe to the end: a second `serve`, or one started under
    # `stop-all`, is refused before it probes a harness, reaches a host or builds a thread.
    # The `with` lets it go on any way out, an interrupt while probing included.
    with ExitStack() as lock:
        try:
            runner_state = state.load_state(cfg.state_dir, name=RUNNER_FILE)
            paired_key(cfg, runner_state)  # an unpaired runner hears to pair, not of a lock
            lock.enter_context(one_service(cfg.state_dir))
            service = open_service(cfg, runner_state)
        except (Fatal, state.StateError, hub.HubError, OSError) as exc:
            log(f"cannot start: {exc}")
            return EXIT_CONFIG
        return _serve(service, config_path)


def _serve(service: Service, config_path: Path) -> int:
    """The started service until a fatal answer or a signal; the caller holds the lock."""
    cfg = service.cfg
    log(f"serving {safe_url(cfg.hub_url)} from {config_path}")
    stopping = threading.Event()
    if service.supervisor is not None:
        threading.Thread(
            target=service.supervisor.run, args=(stopping,), daemon=True, name="maity-supervisor"
        ).start()
    if service.keeper is not None:
        threading.Thread(
            target=service.keeper.run, args=(stopping,), daemon=True, name="maity-tools"
        ).start()
    with stop_on_signals():
        try:
            return service.run()
        except Stop:
            service.connected = False
            try:
                service.write_status(error="stopped")
            except OSError:
                pass
            log("stopped by signal; agents keep running")
            return 0
        finally:
            stopping.set()
