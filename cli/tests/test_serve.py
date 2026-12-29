from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import fakehub
import pytest
from maity_runner import capabilities, config, serve
from maity_runner import cli as runner_cli

from maity import hub, state

CONFIG = """\
[hub]
url = "{url}"
state_dir = "{state_dir}"

[limits]
projects = ["oliver/maity"]
repositories = ["github.com/oliver-zehentleitner/maity"]

[harness.stub]
"""

PLACEMENT = {
    "id": "plc-0003",
    "project": "oliver/maity",
    "project_id": "maity",
    "generation": 4,
    "desired": "running",
}


def load(tmp_path: Path, url: str = "https://hub.example") -> config.Config:
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(url=url, state_dir=tmp_path / "st"))
    return config.load(path)


def err(status: int | None, code: str | None = None, retry_after: float | None = None) -> Any:
    error = hub.HubError(f"{status} {code}", code=code, status=status)
    error.retry_after = retry_after
    return error


class Script:
    """A client answering each call from a list: (method path, answer or exception)."""

    def __init__(self, *steps: tuple[str, Any]) -> None:
        self.steps = list(steps)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        if list(kwargs.get("query") or ()) == [("closed", "true")]:
            path += "?closed=true"
        self.calls.append((f"{method} {path}", kwargs))
        closed = path.endswith("?closed=true")
        if closed and (not self.steps or self.steps[0][0] != f"{method} {path}"):
            return {"items": []}  # the closed placements (§15.5), unless a test scripts them
        if not self.steps:
            raise serve.Stop
        expected, answer = self.steps.pop(0)
        assert expected == f"{method} {path}", (expected, method, path)
        if isinstance(answer, BaseException):
            raise answer
        return answer


RUNNER = {"id": "rnr-0002", "name": "home", "session_id": "rses-1"}
HELLO = ("POST /runner/hello", {"runner": RUNNER, "placements": [PLACEMENT], "cursor": 5120})


def events(*items: Any, cursor: int = 5121, superseded: bool = False) -> tuple[str, Any]:
    return (
        "GET /runner/events",
        {"items": list(items), "cursor": cursor, "superseded": superseded},
    )


def placements(*items: Any) -> tuple[str, Any]:
    return ("GET /runner/placements", {"items": list(items)})


class Clock:
    def __init__(self, poll_seconds: float = 1.0) -> None:
        self.now = 1000.0
        self.poll_seconds = poll_seconds
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def service(tmp_path: Path, script: Script, clock: Clock | None = None, **kwargs: Any) -> Any:
    cfg = load(tmp_path)
    clock = clock or Clock()
    seen: list[list[dict[str, Any]]] = []

    def call(method: str, path: str, **kw: Any) -> Any:
        if path == "/runner/events":
            clock.now += clock.poll_seconds
        return script.call(method, path, **kw)

    client: Any = type("C", (), {"call": staticmethod(call)})()

    def reconcile(placements: list[dict[str, Any]], read_at: float | None = None) -> None:
        seen.append(placements)

    svc = serve.Service(
        cfg, client, {"backend": "local"}, reconcile=reconcile,
        sleep=clock.sleep, monotonic=clock.monotonic, rand=lambda: 0.5, **kwargs,
    )  # fmt: skip
    return svc, seen, clock


def run(svc: serve.Service) -> int | None:
    try:
        return svc.run()
    except serve.Stop:
        return None


# --- the loop --------------------------------------------------------------------------------


def test_hello_then_a_wake_rereads_the_placements(tmp_path: Path) -> None:
    other = {**PLACEMENT, "id": "plc-0004"}
    script = Script(HELLO, events({"seq": 5121}), placements(PLACEMENT, other), events())
    svc, seen, _ = service(tmp_path, script)
    assert run(svc) is None
    hello = script.calls[0][1]["body"]
    assert hello["client"] == hub.CLIENT and hello["actual"] == []
    assert script.calls[1][1]["query"] == [("after", "5120"), ("wait", "55")]
    assert script.calls[1][1]["timeout"] == serve.POLL_WAIT + serve.POLL_SLACK
    assert script.calls[3][0] == "GET /runner/placements?closed=true"
    assert script.calls[4][1]["query"][0] == ("after", "5121")
    assert [len(p) for p in seen] == [1, 2]


def test_an_empty_poll_does_not_reread_until_the_interval(tmp_path: Path) -> None:
    script = Script(HELLO, events(), events(), placements(), events())
    clock = Clock(poll_seconds=serve.REREAD_INTERVAL / 2)
    svc, seen, _ = service(tmp_path, script, clock)
    run(svc)
    paths = [c[0] for c in script.calls]
    assert paths[:4] == [
        "POST /runner/hello", "GET /runner/events", "GET /runner/events", "GET /runner/placements"
    ]  # fmt: skip
    assert len(seen) == 2


class Wants:
    """A supervisor whose watch asks for the placements anew, as it answers in turn."""

    def __init__(self, *answers: bool) -> None:
        self.answers = list(answers)
        self.asked = 0
        self.t = 0.0  # its clock (`Supervisor.now`), moved on by the test's hub on each call

    def now(self) -> float:
        return self.t

    def advertised_capabilities(self) -> dict[str, Any]:
        return {"backend": "local"}

    def reconnected(self) -> None:
        pass

    def clock(self, server_time: Any) -> None:
        pass

    def wants_placements(self) -> bool:
        self.asked += 1
        return self.answers.pop(0) if self.answers else False


def test_the_watch_asking_rereads_after_the_poll_once_per_round(tmp_path: Path) -> None:
    script = Script(HELLO, events(), placements(PLACEMENT), events())
    svc, seen, _ = service(tmp_path, script)  # each poll is short: no interval passes
    svc.supervisor = Wants(True, False)
    run(svc)
    paths = [c[0] for c in script.calls if not c[0].endswith("?closed=true")]
    assert paths == [
        "POST /runner/hello", "GET /runner/events", "GET /runner/placements",
        "GET /runner/events", "GET /runner/events",
    ]  # fmt: skip
    assert len(seen) == 2  # the hello's placements and the one read the watch asked for
    assert svc.supervisor.asked == 2


def test_placements_are_stamped_with_the_start_of_their_read(tmp_path: Path) -> None:
    script = Script(HELLO, events({"seq": 5121}), placements(PLACEMENT), events())
    cfg = load(tmp_path)
    clock, wants = Clock(), Wants()
    stamps: list[float | None] = []

    def call(method: str, path: str, **kw: Any) -> Any:
        wants.t += 10  # every request takes ten seconds on the supervisor's clock
        if path == "/runner/events":
            clock.now += clock.poll_seconds
        return script.call(method, path, **kw)

    def reconcile(placements: list[dict[str, Any]], read_at: float | None = None) -> None:
        stamps.append(read_at)

    client: Any = type("C", (), {"call": staticmethod(call)})()
    svc: Any = serve.Service(
        cfg, client, {"backend": "local"}, reconcile=reconcile,
        sleep=clock.sleep, monotonic=clock.monotonic, rand=lambda: 0.5,
    )  # fmt: skip
    svc.supervisor = wants
    run(svc)
    # The hello started at 0 and the read after the wake at 20 (the hello and the poll took
    # ten seconds each): each is stamped with its start, not with its answer's arrival.
    assert stamps == [0.0, 20.0]


def test_a_lost_connection_backs_off_with_jitter_and_says_hello_again(tmp_path: Path) -> None:
    script = Script(
        HELLO, ("GET /runner/events", err(None)),
        ("POST /runner/hello", err(503)),
        HELLO, events(),
    )  # fmt: skip
    svc, _, clock = service(tmp_path, script)
    run(svc)
    assert clock.slept == [0.5 * 2, 0.5 * 4]  # rand 0.5 × min(60, 2^attempt)
    assert [c[0] for c in script.calls].count("POST /runner/hello") == 3


def test_the_backoff_is_capped_and_reset_by_a_long_poll(tmp_path: Path) -> None:
    failures = [("POST /runner/hello", err(None))] * 8
    script = Script(*failures, HELLO, events(), ("GET /runner/events", err(502)), HELLO)
    clock = Clock(poll_seconds=serve.BACKOFF_RESET)
    svc, _, _ = service(tmp_path, script, clock)
    run(svc)
    assert clock.slept[:8] == [0.5 * min(60, 2**n) for n in range(1, 9)]
    assert clock.slept[8] == 0.5 * 2  # after a 30 s long-poll the count starts again


def test_retry_after_is_honoured(tmp_path: Path) -> None:
    script = Script(("POST /runner/hello", err(429, "rate_limited", retry_after=42)), HELLO)
    svc, _, clock = service(tmp_path, script)
    run(svc)
    assert clock.slept == [42]


def test_a_clock_skew_backs_off_instead_of_ending(tmp_path: Path) -> None:
    script = Script(("POST /runner/hello", err(401, "timestamp_skew")), HELLO)
    svc, _, clock = service(tmp_path, script)
    run(svc)
    assert len(clock.slept) == 1


@pytest.mark.parametrize(
    ("failure", "words"),
    [
        (err(401, "credential_revoked"), "revoked"),
        (err(401, "unauthenticated"), "refuses"),
        (err(404, "not_found"), "refuses"),
        (err(400, "invalid"), "refuses"),
    ],
)
def test_answers_retrying_cannot_fix_end_with_78(
    tmp_path: Path, failure: Any, words: str, capsys: pytest.CaptureFixture[str]
) -> None:
    script = Script(HELLO, ("GET /runner/events", failure))
    svc, _, clock = service(tmp_path, script)
    assert run(svc) == serve.EXIT_CONFIG
    assert clock.slept == []
    assert words in capsys.readouterr().err
    status = state.load_state(tmp_path / "st", name=serve.STATUS_FILE)
    assert status["connected"] is False and words in status["error"]


def test_a_second_service_taking_the_stream_ends_this_one(tmp_path: Path) -> None:
    script = Script(HELLO, events(superseded=True))
    svc, _, _ = service(tmp_path, script)
    assert run(svc) == serve.EXIT_CONFIG


def test_status_file_after_hello(tmp_path: Path) -> None:
    script = Script(HELLO)
    svc, _, _ = service(tmp_path, script)
    run(svc)
    status = state.load_state(tmp_path / "st", name=serve.STATUS_FILE)
    assert status["connected"] is True and status["session_id"] == "rses-1"
    assert status["pid"] == os.getpid() and status["cursor"] == 5120
    assert status["placements"] == [{**PLACEMENT, "agent": None}]


def test_the_status_file_leaves_out_a_placement_id_with_a_trailing_newline(
    tmp_path: Path,
) -> None:
    hello = {"runner": RUNNER, "placements": [PLACEMENT, {**PLACEMENT, "id": "plc-0004\n"}],
             "cursor": 5120}  # fmt: skip
    svc, _, _ = service(tmp_path, Script(("POST /runner/hello", hello)))
    run(svc)
    status = state.load_state(tmp_path / "st", name=serve.STATUS_FILE)
    assert [p["id"] for p in status["placements"]] == ["plc-0003"]


# --- capabilities ----------------------------------------------------------------------------


def fake_tool(bin_dir: Path, name: str, output: str, code: int = 0) -> None:
    script = bin_dir / name
    script.write_text(f"#!/bin/sh\necho '{output}'\nexit {code}\n")
    script.chmod(0o755)


def test_capabilities(tmp_path: Path, bin_dir: Path) -> None:
    fake_tool(bin_dir, "claude", "2.1.308 (Claude Code)")
    fake_tool(bin_dir, "codex", "broken", code=1)
    path = tmp_path / "runner.toml"
    path.write_text(
        CONFIG.format(url="https://hub.example", state_dir=tmp_path / "st")
        + '\n[harness.claude-code]\nmodes = ["interactive", "supervised"]\nmodels = ["opus"]\n'
        + "\n[harness.codex]\n"
    )
    cfg = config.load(path)
    probes = {h.id: capabilities.probe(h, str(bin_dir)) for h in cfg.harnesses.values()}
    caps = capabilities.build(cfg, probes)
    by_id = {h["id"]: h for h in caps["harnesses"]}
    assert by_id["claude-code"] == {
        "id": "claude-code", "version": "2.1.308", "available": True, "reason": None,
        "modes": ["interactive", "supervised"], "default_mode": "interactive",
        "models": ["opus"], "targets": ["local"], "confinement": "allowlist", "sandbox": "off",
    }  # fmt: skip
    assert by_id["codex"]["available"] is False and by_id["codex"]["reason"] == "version_failed"
    missing = config.Harness("codex", ("supervised",), "supervised", binary="no-such-codex")
    assert capabilities.probe(missing, str(bin_dir)).reason == "binary_not_found"
    assert by_id["stub"]["confinement"] == "none" and by_id["stub"]["sandbox"] == "n/a"
    assert caps["projects"] == ["oliver/maity"] and caps["backend"] == "local"
    assert caps["targets"][0]["isolation"]["kind"] == "shared_user"
    text = json.dumps(caps)
    assert all(32 <= ord(c) < 127 for c in text)


@pytest.mark.parametrize(
    ("printed", "version", "on"),
    [("2.1.295--rc (Claude Code)", "2.1.295--rc", False),
     ("2.1.295-rc-1+b-2 (Claude Code)", "2.1.295-rc-1+b-2", False),
     ("2.1.295 (Claude Code)", "2.1.295", True),
     # A malformed token is no version: the line is kept whole, and the gate takes none.
     ("2.1.295+ (Claude Code)", "2.1.295+ (Claude Code)", False),
     ("2.1.295-_dev (Claude Code)", "2.1.295-_dev (Claude Code)", False)],
)  # fmt: skip
def test_the_local_probe_keeps_the_whole_version(
    bin_dir: Path, printed: str, version: str, on: bool
) -> None:
    """A prerelease with `-` in it stays one: never read as the release before it."""
    fake_tool(bin_dir, "claude", printed)
    harness = config.Harness("claude-code", ("supervised",), "supervised", binary="claude")
    found = capabilities.probe(harness, str(bin_dir))
    assert found.version == version
    assert capabilities.sandbox_version_ok("claude-code", found.version) is on


def test_ascii_text() -> None:
    assert capabilities.ascii_text("a‮b\x01c" + "x" * 300) == "abc" + "x" * 197


# --- end to end against the fake hub, signed -------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


def paired(tmp_path: Path, fake: fakehub.FakeHub) -> Path:
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(url=fake.url, state_dir=tmp_path / "st"))
    path.chmod(0o600)
    code = runner_cli.main(
        ["pair", f"{fake.url}/r/{fakehub.PAIR_TOKEN}", "--code", fakehub.PAIR_CODE,
         "--config", str(path)]
    )  # fmt: skip
    assert code == 0
    return path


def route(answers: list[Any]) -> Callable[[fakehub.Seen], tuple[Any, ...]]:
    def answer(seen: fakehub.Seen) -> tuple[Any, ...]:
        result: tuple[Any, ...] = answers.pop(0) if len(answers) > 1 else answers[0]
        return result

    return answer


def test_serve_end_to_end_signed_with_the_runner_credential(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    fake.routes[("POST", "/api/v1/runner/hello")] = route(
        [(200, {"runner": {"id": "rnr-0002", "name": "home", "session_id": "rses-1"},
                "placements": [], "cursor": 7})]
    )  # fmt: skip
    fake.routes[("GET", "/api/v1/runner/events")] = route(
        [(200, {"items": [{"seq": 8}], "cursor": 8, "superseded": False}),
         (200, {"items": [], "cursor": 8, "superseded": True})]
    )  # fmt: skip
    fake.routes[("GET", "/api/v1/runner/placements")] = route([(200, {"items": [PLACEMENT]})])
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    runner_calls = [s for s in fake.signed() if s.path.startswith("/api/v1/runner/")]
    assert [s.path for s in runner_calls] == [
        "/api/v1/runner/hello", "/api/v1/runner/events", "/api/v1/runner/placements",
        "/api/v1/runner/placements", "/api/v1/runner/events",
    ]  # fmt: skip
    # After the active placements, the closed ones, for their scratch (§15.5).
    assert [runner_calls[2].query, runner_calls[3].query] == ["", "closed=true"]
    assert all(
        s.headers["authorization"] == f"Maity-HMAC {fakehub.RUNNER_CREDENTIAL_ID}"
        for s in runner_calls
    )
    assert "idempotency-key" not in runner_calls[0].headers
    assert runner_calls[0].json()["capabilities"]["harnesses"][0]["id"] == "stub"
    err = capsys.readouterr().err
    assert fakehub.SECRET not in err and "took over the event stream" in err
    capsys.readouterr()
    assert runner_cli.main(["status", "--config", str(path), "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    # No supervisor record yet: the stub placement was not started in this run.
    assert view["runner_id"] == "rnr-0002" and view["placements"] == [
        {**PLACEMENT, "agent": None, "state": None, "attach": None, "clone_bytes": None,
         "scratch_bytes": None}
    ]  # fmt: skip


def test_serve_refuses_to_start_without_a_credential(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(url="https://hub.example", state_dir=tmp_path / "st"))
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert "maity-runner pair" in capsys.readouterr().err


def test_serve_refuses_a_credential_of_another_hub(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    path.write_text(path.read_text().replace(fake.url, "https://other.example"))
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert "pair again for this hub" in capsys.readouterr().err


def test_serve_with_a_broken_configuration_exits_78(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "runner.toml"
    path.write_text('[hub]\nurl = "https://h.example"\ntypo = 1\n')
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert "hub.typo: unknown key" in capsys.readouterr().err


def test_status_without_a_service(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    capsys.readouterr()
    assert runner_cli.main(["status", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "rnr-0002" in out and "not running" in out


def test_sigterm_stops_polling_and_exits_0(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub
) -> None:
    import signal
    import subprocess
    import time

    path = paired(tmp_path, fake)

    def slow_poll(seen: fakehub.Seen) -> tuple[Any, ...]:
        time.sleep(0.2)
        return (200, {"items": [], "cursor": 7, "superseded": False})

    fake.routes[("POST", "/api/v1/runner/hello")] = route(
        [(200, {"runner": {"id": "rnr-0002", "session_id": "rses-1"}, "placements": [],
                "cursor": 7})]
    )  # fmt: skip
    fake.routes[("GET", "/api/v1/runner/events")] = slow_poll
    process = subprocess.Popen(  # noqa: S603 - this interpreter, fixed arguments
        [sys.executable, "-m", "maity_runner", "serve", "--config", str(path)],
        stderr=subprocess.PIPE,
        text=True,
    )
    status = tmp_path / "st" / serve.STATUS_FILE
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not (
        status.exists() and json.loads(status.read_text()).get("connected")
    ):
        time.sleep(0.05)
    process.send_signal(signal.SIGTERM)
    _, err = process.communicate(timeout=20)
    assert process.returncode == 0, err
    assert "agents keep running" in err
    assert json.loads(status.read_text())["connected"] is False


# --- review round: no spin, 78 on local trouble, one service per state directory ------------


def test_empty_answers_that_do_not_hold_are_waited_out(tmp_path: Path) -> None:
    script = Script(HELLO, events(), events(), events())
    clock = Clock(poll_seconds=0.0)
    svc, _, _ = service(tmp_path, script, clock)
    run(svc)
    assert clock.slept == [serve.POLL_FLOOR] * 3


def test_retry_after_is_capped(tmp_path: Path) -> None:
    script = Script(("POST /runner/hello", err(429, "rate_limited", retry_after=99_999_999)), HELLO)
    svc, _, clock = service(tmp_path, script)
    run(svc)
    assert clock.slept == [serve.RETRY_AFTER_CAP]


def test_a_status_that_cannot_be_written_backs_off_and_the_service_runs_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A full disk while serving: the status write fails, the service backs off and says
    `hello` again instead of ending with EXIT_CONFIG, which the unit would not restart."""
    script = Script(HELLO, HELLO, events())
    svc, seen, clock = service(tmp_path, script)
    (tmp_path / "st").mkdir(mode=0o500)

    def freed(seconds: float) -> None:  # the disk has room again after the first backoff
        clock.sleep(seconds)
        (tmp_path / "st").chmod(0o700)

    svc.sleep = freed
    try:
        assert run(svc) is None  # ended by the script running out, never with EXIT_CONFIG
    finally:
        (tmp_path / "st").chmod(0o700)
    assert clock.slept == [0.5 * 2.0]  # backoff(1): full jitter up to 2 s
    assert [c for c, _ in script.calls].count("POST /runner/hello") == 2
    assert (tmp_path / "st" / serve.STATUS_FILE).is_file()
    err_text = capsys.readouterr().err
    assert "local state cannot be written" in err_text and "trying again in 1 s" in err_text


def test_a_state_directory_that_cannot_be_written_at_the_start_ends_with_78(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """A unit pointed at a directory it cannot write ends at once, not every ten seconds."""
    path = paired(tmp_path, fake)
    (tmp_path / "st").chmod(0o500)
    try:
        assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    finally:
        (tmp_path / "st").chmod(0o700)
    assert "cannot start" in capsys.readouterr().err


def test_an_unreadable_runner_file_ends_with_78(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    (tmp_path / "st" / serve.RUNNER_FILE).chmod(0o000)
    try:
        assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    finally:
        (tmp_path / "st" / serve.RUNNER_FILE).chmod(0o600)
    assert "cannot start" in capsys.readouterr().err


def test_a_second_service_on_the_same_state_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "st").mkdir(mode=0o700)
    with serve.one_service(tmp_path / "st"):
        with pytest.raises(serve.Fatal, match="already runs"):
            with serve.one_service(tmp_path / "st"):
                pass
    with serve.one_service(tmp_path / "st"):  # released on exit
        pass


def test_an_error_inside_the_service_lock_is_not_read_as_a_second_service(
    tmp_path: Path,
) -> None:
    (tmp_path / "st").mkdir(mode=0o700)
    with pytest.raises(serve.Fatal, match="from the body"):
        with serve.one_service(tmp_path / "st"):
            raise serve.Fatal("from the body")
    with serve.one_service(tmp_path / "st"):  # and the lock is let go
        pass


def open_files_under(root: Path) -> set[str]:
    """The files this process holds open under `root`. Only these: the fake hub's thread opens
    and closes sockets of its own meanwhile, so a count of every fd is flaky (tsk-c4jvdzz4nd7v)."""
    prefix = str(root.resolve()) + os.sep
    held = set()
    for fd in os.listdir("/proc/self/fd"):
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:  # closed while we looked
            continue
        if target.startswith(prefix):
            held.add(target)
    return held


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_serve_lets_its_lock_go_on_any_error_while_opening_the_service(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, monkeypatch: pytest.MonkeyPatch,
    error: type[BaseException],
) -> None:  # fmt: skip
    """An error serve does not map to 78 (an interrupt while probing, a slip in a probe)
    leaves serve as it is, and the lock with it: a fresh one_service takes it at once, and
    no file is left open."""
    path = paired(tmp_path, fake)

    def open_service(*args: Any, **kwargs: Any) -> Any:
        raise error("while probing")

    monkeypatch.setattr(serve, "open_service", open_service)
    before = open_files_under(tmp_path) if os.path.isdir("/proc/self/fd") else None
    with pytest.raises(error, match="while probing"):
        serve.serve(path)
    if before is not None:
        assert open_files_under(tmp_path) - before == set()
    with serve.one_service(tmp_path / "st"):
        pass


@contextmanager
def held_elsewhere(path: Path) -> Iterator[None]:
    """`path` locked as another process holds it: its own open file, so flock contends."""
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def test_serve_while_another_holds_the_lock_ends_with_78_and_says_why(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    capsys.readouterr()
    with held_elsewhere(tmp_path / "st" / serve.LOCK_FILE):
        assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    err_text = capsys.readouterr().err
    assert (
        f"cannot start: another `maity-runner serve` already runs on {tmp_path / 'st'}\n"
        in err_text
    )
    assert not any(s.path.startswith("/api/v1/runner/") for s in fake.signed())


def test_a_refused_serve_probes_no_harness_and_builds_no_service(
    tmp_path: Path,
    home: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The lock comes before the work: a second `serve` never probes, connects or builds."""
    path = paired(tmp_path, fake)
    built: list[str] = []
    real_open, real_probe = serve.open_service, capabilities.probe

    def open_service(*args: Any, **kwargs: Any) -> Any:
        built.append("open_service")
        return real_open(*args, **kwargs)

    def probe(*args: Any, **kwargs: Any) -> Any:
        built.append("probe")
        return real_probe(*args, **kwargs)

    monkeypatch.setattr(serve, "open_service", open_service)
    monkeypatch.setattr(capabilities, "probe", probe)
    capsys.readouterr()
    with held_elsewhere(tmp_path / "st" / serve.LOCK_FILE):
        assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert built == []
    assert "cannot start: another `maity-runner serve` already runs on" in capsys.readouterr().err


def test_an_unpaired_runner_still_hears_to_pair_before_any_lock(
    tmp_path: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No state directory at all: the pairing check speaks, and no lock file is made."""
    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(url="https://hub.example", state_dir=tmp_path / "st"))
    assert runner_cli.main(["serve", "--config", str(path)]) == serve.EXIT_CONFIG
    assert "run `maity-runner pair` first" in capsys.readouterr().err
    assert not (tmp_path / "st" / serve.LOCK_FILE).exists()


def test_status_cleans_what_the_hub_wrote_and_ignores_a_reused_pid(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    path = paired(tmp_path, fake)
    state.save_state(
        tmp_path / "st",
        {"pid": os.getpid(), "connected": True, "error": None,
         "placements": [{"id": "plc-1\x1b]8;;evil\x07", "project": "oliver/maity",
                         "project_id": "maity"}]},
        name=serve.STATUS_FILE,
    )  # fmt: skip
    capsys.readouterr()
    assert runner_cli.main(["status", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out
    assert "not running" in out  # this pid is pytest, not a runner


def test_the_unit_ships_with_the_package(capsys: pytest.CaptureFixture[str]) -> None:
    assert runner_cli.main(["unit"]) == 0
    unit = capsys.readouterr().out
    assert "KillMode=process" in unit and "RestartPreventExitStatus=78" in unit
    assert "PrivateTmp" not in unit.replace("No PrivateTmp", "")


def test_local_trouble_while_backing_off_is_logged_and_the_backoff_goes_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = Script(("POST /runner/hello", err(503)))
    svc, _, clock = service(tmp_path, script)
    (tmp_path / "st").mkdir(mode=0o500)
    try:
        assert run(svc) is None  # the script ran out: never EXIT_CONFIG
    finally:
        (tmp_path / "st").chmod(0o700)
    assert clock.slept == [1.0]
    assert "local state cannot be written" in capsys.readouterr().err


def test_hub_words_never_forge_a_log_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hostile = hub.HubError("503: \x1b]8;;https://evil\x07x\x1b]8;;\x07\nFORGED line", status=503)
    script = Script(("POST /runner/hello", hostile), ("POST /runner/hello", err(404)))
    svc, _, _ = service(tmp_path, script)
    run(svc)
    logged = capsys.readouterr().err
    assert "\x1b" not in logged and "\x07" not in logged
    assert not any(line.startswith("FORGED") for line in logged.splitlines())


def test_a_page_that_does_not_move_the_cursor_is_waited_out(tmp_path: Path) -> None:
    script = Script(
        HELLO, events({"seq": 1}, cursor=5120), placements(), events({"seq": 1}, cursor=5120)
    )
    clock = Clock(poll_seconds=0.0)
    svc, _, _ = service(tmp_path, script, clock)
    run(svc)
    assert clock.slept[:1] == [serve.POLL_FLOOR]


def test_a_maintenance_window_is_slept_out_without_counting_as_a_failure(tmp_path: Path) -> None:
    window = err(503, "maintenance", retry_after=1800)
    window.details = {"from": "2026-11-02T13:00:00Z", "until": "2026-11-02T13:30:00Z", "text": "DB"}
    script = Script(HELLO, ("GET /runner/events", window), HELLO, events())
    svc, _, clock = service(tmp_path, script)
    assert run(svc) is None  # it said hello again instead of stopping
    assert clock.slept == [1800 + 0.5 * hub.MAINTENANCE_JITTER]  # Retry-After plus jitter
    status = json.loads((tmp_path / "st" / serve.STATUS_FILE).read_text())
    assert status["connected"] is True  # the second hello


def test_status_prints_the_attach_line_of_a_running_placement(
    tmp_path: Path, home: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """The first live runner test (2026-11-09): the supervisor kept `session_hint`, but
    `status` showed no way to reach the session."""
    from maity_runner import supervisor

    path = paired(tmp_path, fake)
    hint = "sudo -u maity-agent tmux -S /home/maity-agent/.maity-runner/tmux attach -t maity_a_3"
    state.save_state(
        tmp_path / "st",
        {"pid": None, "placements": [
            {"id": "plc-0003", "project": "oliver/maity", "generation": 2, "desired": "running"},
            {"id": "plc-0004", "project": "oliver/maity", "generation": 1, "desired": "running"},
            {"id": "plc-0005", "project": "oliver/maity", "generation": 1, "desired": "running"},
        ]},
        name=serve.STATUS_FILE,
    )  # fmt: skip
    state.save_state(
        tmp_path / "st",
        {"plc-0003": {"state": "running", "session_hint": hint},
         "plc-0004": {"state": "failed", "session_hint": "stale attach line"},
         "plc-0005": {"state": "starting", "session_hint": "tmux attach \x1b]8;;evil\x07"}},
        name=supervisor.ACTUAL_FILE,
    )  # fmt: skip
    capsys.readouterr()
    assert runner_cli.main(["status", "--config", str(path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    at = lines.index(next(line for line in lines if "plc-0003" in line))
    assert "state running" in lines[at] and lines[at + 1] == f"  attach   {hint}"
    failed = lines.index(next(line for line in lines if "plc-0004" in line))
    assert "state failed" in lines[failed] and "stale attach line" not in "\n".join(lines)
    assert "\x1b" not in "\n".join(lines) and "\x07" not in "\n".join(lines)
    assert runner_cli.main(["status", "--config", str(path), "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)["placements"]
    assert [(p["state"], p["attach"]) for p in shown][:2] == [("running", hint), ("failed", None)]


def test_the_keeper_changes_the_targets_tools_under_the_supervisors_lock(
    tmp_path: Path,
) -> None:
    """The keeper writes the local target's own probes, sandbox and held state, and under
    the lock the start gate reads them under (supervisor.GateView): never half of a swap."""
    cfg = _tools_config(tmp_path, "\ninstall = true\n")
    state.write_credential(cfg.state_dir, state.Secret(fakehub.CREDENTIAL))
    svc = serve.open_service(cfg, {})
    assert svc.keeper is not None and svc.supervisor is not None
    local = svc.supervisor.targets["local"]
    assert svc.keeper.guard is svc.supervisor.lock
    assert svc.keeper.probes is local.probes
    assert svc.keeper.sandbox is local.sandbox and svc.keeper.held is local.held


def _tools_config(tmp_path: Path, codex: str) -> config.Config:
    """test_supervisor's configuration, with `codex` appended to its [harness.codex]."""
    from test_supervisor import CONFIG

    path = tmp_path / "runner.toml"
    path.write_text(CONFIG.format(root=tmp_path, max_agents=2) + codex)
    (tmp_path / "st").mkdir(mode=0o700, exist_ok=True)
    return config.load(path)


@pytest.mark.parametrize(
    ("codex", "reports"), [("", False), ("\ninstall = true\n", True),
                           ('\nupdate = "daily"\n', True)],
)  # fmt: skip
def test_only_a_runner_that_manages_a_tool_reports_tools(
    tmp_path: Path, codex: str, reports: bool
) -> None:
    """A hub from before §15.16 refuses `capabilities.tools`: a runner that manages no tool
    leaves it out, and its hello is what such a hub accepts; one that manages a tool sends
    it, and runs the tool thread."""
    cfg = _tools_config(tmp_path, codex)
    state.write_credential(cfg.state_dir, state.Secret(fakehub.CREDENTIAL))
    svc = serve.open_service(cfg, {})
    assert ("tools" in svc.advertised) is reports
    assert (svc.keeper is not None) is reports
    if reports:
        ids = [entry["id"] for entry in svc.advertised["tools"]]
        assert ids == ["codex", "maity"]


# --- the hub's forge kind (card 2b, tsk-7g73s1b8zc3t) ----------------------------------------

GITHUB_REPO = "https://github.com/oliver-zehentleitner/maity"
LISTED_FORGES = (("gitlab.com", "gitlab"), ("lab.example.org", "gitlab"))


def _project(repository: Any, **kind: Any) -> dict[str, Any]:
    return {"slug": "maity", "full_name": "oliver/maity", "name": "Maity",
            "repository": repository, **kind}  # fmt: skip


@pytest.mark.parametrize(
    ("entry", "line"),
    [
        # Same kind: nothing to say.
        (_project(GITHUB_REPO, forge_kind=None), None),
        (_project("https://gitlab.com/g/p", forge_kind="gitlab"), None),
        (_project("https://lab.example.org/g/sub/p", forge_kind="gitlab"), None),
        # Different kind, both ways, and a kind the runner has no commands for.
        (_project(GITHUB_REPO, forge_kind="gitlab"),
         "project oliver/maity: the hub reads host github.com as gitlab (MAITY_FORGE_HOSTS), "
         "this runner as github ([forges]); the runner's [forges] decides"),
        (_project("https://lab.example.org/g/p", forge_kind=None),
         "project oliver/maity: the hub does not list host lab.example.org in MAITY_FORGE_HOSTS, "
         "this runner reads it as gitlab ([forges]); the runner's [forges] decides"),
        (_project("https://code.example.org/g/p", forge_kind="gitea"),
         "project oliver/maity: the hub reads host code.example.org as gitea (MAITY_FORGE_HOSTS), "
         "this runner as github ([forges]); the runner's [forges] decides"),
        # No key: an older hub. No repository: withheld or none, nothing to compare.
        (_project(GITHUB_REPO), None),
        (_project("https://gitlab.com/g/p"), None),
        (_project(None, forge_kind="gitlab"), None),
        (_project("not a url", forge_kind="gitlab"), None),
        # An unknown value is named and never compared.
        (_project("https://gitlab.com/g/p", forge_kind="forgejo"),
         "project oliver/maity: the hub names an unknown forge kind 'forgejo' for host gitlab.com; "
         "ignored, the runner's [forges] decides"),
        (_project(GITHUB_REPO, forge_kind=42),
         "project oliver/maity: the hub names an unknown forge kind of type int for host "
         "github.com; ignored, the runner's [forges] decides"),
        (_project(GITHUB_REPO, forge_kind={}),
         "project oliver/maity: the hub names an unknown forge kind of type dict for host "
         "github.com; ignored, the runner's [forges] decides"),
        (_project(GITHUB_REPO, forge_kind="github"),
         "project oliver/maity: the hub names an unknown forge kind 'github' for host github.com; "
         "ignored, the runner's [forges] decides"),
    ],
)  # fmt: skip
def test_the_hubs_forge_kind_against_forges(entry: dict[str, Any], line: str | None) -> None:
    assert config.forge_disagreement(LISTED_FORGES, "project oliver/maity", entry) == line


def test_an_unknown_kind_is_shown_cut_and_cleaned() -> None:
    entry = _project(GITHUB_REPO, forge_kind="\x1b[31m" + "x" * 100 + "\n")
    found = config.forge_disagreement(LISTED_FORGES, "project oliver/maity", entry)
    assert found is not None and "\n" not in found and "\x1b" not in found
    shown = found.split("unknown forge kind '", 1)[1].split("'", 1)[0]
    assert len(shown) <= config.SHOWN_KIND_MAX + 1 and shown.endswith("…")


MARKER = "<<HUB-TEXT>>"


@pytest.mark.parametrize(
    "kind",
    [{"a": MARKER}, [MARKER] * 1000, {"nested": {"deep": [MARKER]}}, 10**50, True, 1.5],
)
def test_a_structured_unknown_kind_is_named_by_its_type_only(kind: Any) -> None:
    found = config.forge_disagreement(
        LISTED_FORGES, "project oliver/maity", _project(GITHUB_REPO, forge_kind=kind)
    )
    assert found == (
        f"project oliver/maity: the hub names an unknown forge kind of type "
        f"{type(kind).__name__} for host github.com; ignored, the runner's [forges] decides"
    )


@pytest.mark.parametrize(
    "name",
    [None, 42, {"x": MARKER}, "", "a" * 512, "oliver/maity\n" + MARKER, f"oliver/{MARKER}",
     "oliver/maity\x1b[2J", "Oliver/Maity", "o/" + "m" * 64],
)  # fmt: skip
def test_a_project_name_the_full_name_rule_refuses_is_a_fixed_label(name: Any) -> None:
    assert config.project_label(name) == config.UNNAMED_PROJECT
    assert config.project_label("oliver/maity") == "project oliver/maity"


@pytest.mark.parametrize("pid", [None, "plc-", "plc-0003\n", "x" * 512, f"plc-{MARKER}"])
def test_a_placement_id_its_rule_refuses_is_a_fixed_label(pid: Any) -> None:
    assert config.placement_label(pid) == config.UNNAMED_PLACEMENT
    assert config.placement_label("plc-0003") == "placement plc-0003"


def test_the_host_is_the_runners_own_parse_and_long_urls_are_not_read() -> None:
    entry = _project("https://someuser:hubsecret@gitlab.com/g/hubpath", forge_kind=None)
    found = config.forge_disagreement(LISTED_FORGES, "project oliver/maity", entry)
    assert found is not None and "host gitlab.com " in found
    assert not any(part in found for part in ("someuser", "hubsecret", "hubpath"))
    long = _project("https://gitlab.com/g/" + "p" * config.FORGE_CHECK_URL_MAX, forge_kind=None)
    assert config.forge_disagreement(LISTED_FORGES, "project oliver/maity", long) is None


def test_the_hello_line_stays_bounded_and_carries_no_hub_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = [
        {**_project(GITHUB_REPO, forge_kind="gitlab"), "full_name": "x" * 512 + MARKER},
        {**_project(GITHUB_REPO, forge_kind={"k": MARKER}), "full_name": "a/b\n" + MARKER},
        {k: v for k, v in _project(GITHUB_REPO, forge_kind="k" * 5000).items() if k != "full_name"},
    ]
    answer = {"runner": RUNNER, "projects": projects, "placements": [], "cursor": 1}
    svc, _, _ = service(tmp_path, Script(("POST /runner/hello", answer)))
    capsys.readouterr()
    svc.hello()
    lines = [line for line in capsys.readouterr().err.splitlines() if "forge" in line]
    assert len(lines) == 3
    for line in lines:
        assert MARKER not in line and "xxxx" not in line
        assert "k" * (config.SHOWN_KIND_MAX + 1) not in line
        assert f"maity-runner: {config.UNNAMED_PROJECT}: the hub " in line
        assert len(line) < 250, line


def test_each_hello_logs_the_projects_whose_forge_kind_differs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = [
        _project(GITHUB_REPO, forge_kind="gitlab"),
        _project("https://gitlab.com/g/p", forge_kind="gitlab"),
        {**_project(GITHUB_REPO, forge_kind=[1]), "full_name": "oliver/other"},
        "not an object",
    ]
    answer = {"runner": RUNNER, "projects": projects, "placements": [], "cursor": 1}
    svc, _, _ = service(tmp_path, Script(("POST /runner/hello", answer),
                                         ("POST /runner/hello", answer)))  # fmt: skip
    capsys.readouterr()
    svc.hello()
    svc.hello()
    err = capsys.readouterr().err
    assert err.count("project oliver/maity: the hub reads host github.com as gitlab") == 2
    assert err.count("project oliver/other: the hub names an unknown forge kind of type list") == 2
    assert "gitlab.com" not in err


@pytest.mark.parametrize("projects", [None, "x", [_project(GITHUB_REPO)]])
def test_a_hello_without_kinds_logs_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], projects: Any
) -> None:
    """An older hub: no `projects` key, a malformed one, or projects without `forge_kind`."""
    answer = {"runner": RUNNER, "placements": [], "cursor": 1}
    if projects is not None:
        answer["projects"] = projects
    svc, _, _ = service(tmp_path, Script(("POST /runner/hello", answer)))
    capsys.readouterr()
    svc.hello()
    assert "forge" not in capsys.readouterr().err
