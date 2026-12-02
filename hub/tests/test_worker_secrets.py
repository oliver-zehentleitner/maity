"""The workers of `MAITY_WORKERS` and the helper `spawn` starts beside them start without a secret
in their environment, and still get their settings (`process_guard`, hub/context/images.md "The
hub's process is not dumpable").

A real supervisor (`cli._supervise`, as `maity-hub serve` runs it) in a fresh process, a secret
setting holding a marker made at run time, two workers whose app is `probe`: it builds the
worker's settings as `serving.app` does and reports them. A same-user process with an empty
environment then reads the `/proc/<pid>/environ` of that supervisor and of what descends from
it, and of nothing else, before and after a worker and the resource tracker are replaced."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="/proc and prctl are Linux's")

HUB_DIR = Path(__file__).resolve().parents[1]

# `maity-hub serve` from the parsed settings on: not dumpable, the secrets out of the environment,
# then uvicorn's supervisor. `plain` puts them back first, the environment of the supervisor before
# the fix: the counter-check.
SUPERVISOR = r"""
import os, sys
import uvicorn
from maity_hub import cli, process_guard
process_guard.undumpable()
secrets = process_guard.drop_secrets()
if sys.argv[1] == "plain":
    os.environ.update(secrets)
config = uvicorn.Config(
    "tests.test_worker_secrets:probe", factory=True, workers=2, host="127.0.0.1",
    port=int(sys.argv[2]), lifespan="on", log_level="warning",
)
cli._supervise(config, [config.bind_socket()], secrets)
"""

# A process of the hub's user, as an exploited decoder would be: an empty environment, the marker
# on stdin (not in its own arguments). It reads the test's own processes only: the supervisor this
# test started and what descends from it (its workers, its resource tracker), found from the
# supervisor's list of children, before any of them is opened; no other process on the machine.
SCAN = r"""
import json, os, sys
marker, supervisor = sys.stdin.buffer.read(), sys.argv[1]

def children(pid):
    found = []
    for tid in os.listdir(f"/proc/{pid}/task"):
        try:
            with open(f"/proc/{pid}/task/{tid}/children") as f:
                found += f.read().split()
        except OSError:  # the thread ended meanwhile
            pass
    return found

def parent(pid):
    with open(f"/proc/{pid}/stat", "rb") as f:
        return f.read().rsplit(b")", 1)[1].split()[1].decode()

family, todo = {}, [(supervisor, None)]
while todo:
    pid, expected = todo.pop()
    try:
        if expected is not None and parent(pid) != expected:
            continue  # gone, and its number taken by another process: not the test's
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            command = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                state = "secret" if marker in f.read() else "clean"
        except PermissionError:
            state = "denied"
        todo += [(child, pid) for child in children(pid)]
    except FileNotFoundError:  # gone meanwhile
        continue
    family[pid] = {"state": state, "tracker": "resource_tracker" in command, "parent": expected}
found = [pid for pid, p in family.items() if p["state"] == "secret"]
print(json.dumps({"found": found, "family": family}))
"""


def probe() -> Any:
    """A worker's app factory: the worker's settings, built as `serving.app` builds them, written
    to the test's directory; an app that answers with them."""
    from maity_hub import process_guard, serving

    settings = serving.worker_settings()
    token = settings.forge_github_token or ""
    report = {
        "pid": os.getpid(),
        "token": hashlib.sha256(token.encode()).hexdigest(),
        "workers": settings.workers,
        "dumpable": process_guard.dumpable(),
        "environ": [n for n in os.environ if n in process_guard.secret_names()],
    }
    Path(os.environ["MAITY_TEST_PROBE_DIR"], f"{os.getpid()}.json").write_text(json.dumps(report))
    body = json.dumps(report).encode()

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body})

    return app


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def _reports(directory: Path, count: int, process: subprocess.Popen[bytes]) -> dict[int, Any]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        reports = {}
        for path in directory.glob("*.json"):
            try:
                report = json.loads(path.read_text())
            except ValueError:  # being written
                continue
            reports[report["pid"]] = report
        if len(reports) >= count:
            return reports
        assert process.poll() is None, "the supervisor stopped"
        time.sleep(0.1)
    pytest.fail(f"{count} workers did not build their settings, saw {len(reports)}")


def _scan(supervisor: int, marker: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-I", "-c", SCAN, str(supervisor)],
        input=marker.encode(),
        env={},
        capture_output=True,
        check=True,
        timeout=60,
    )
    seen: dict[str, Any] = json.loads(done.stdout)
    return seen


def _tracker(seen: dict[str, Any]) -> tuple[int, str]:
    trackers = [(int(pid), p["state"]) for pid, p in seen["family"].items() if p["tracker"]]
    assert len(trackers) == 1, seen  # the scan sees it: the test is not vacuous
    return trackers[0]


def _run(mode: str, tmp_path: Path) -> dict[str, Any]:
    """Start, scan; kill the resource tracker and both first workers, so that every worker and
    the tracker are replacements; scan again, ask a replacement worker over HTTP."""
    marker = f"secret-marker-{secrets.token_hex(16)}"
    probes = tmp_path / "probes"
    probes.mkdir()
    port = _port()
    env = {
        **os.environ,
        "MAITY_FORGE_GITHUB_TOKEN": marker,
        "MAITY_WORKERS": "2",
        "MAITY_TEST_PROBE_DIR": str(probes),
    }
    log = tmp_path / "supervisor.log"
    with log.open("wb") as out:
        process = subprocess.Popen(
            [sys.executable, "-c", SUPERVISOR, mode, str(port)],
            cwd=HUB_DIR,
            env=env,
            stdout=out,
            stderr=out,
        )
    try:
        first = _reports(probes, 2, process)
        before = _scan(process.pid, marker)
        tracker, _ = _tracker(before)
        os.kill(tracker, signal.SIGKILL)
        replaced: dict[int, Any] = {}
        for count, pid in enumerate(first, start=3):
            os.kill(pid, signal.SIGKILL)
            replaced = _reports(probes, count, process)
        after = _scan(process.pid, marker)
        answers = {
            json.loads(httpx.get(f"http://127.0.0.1:{port}/", timeout=10).content)["pid"]
            for _ in range(4)
        }
        return {
            "marker": hashlib.sha256(marker.encode()).hexdigest(),
            "first": first,
            "replacements": {pid: r for pid, r in replaced.items() if pid not in first},
            "before": before,
            "after": after,
            "tracker": tracker,
            "supervisor": process.pid,
            "answers": answers,
            "log": log,
        }
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def test_no_worker_and_no_helper_of_the_supervisor_starts_with_a_secret(tmp_path: Path) -> None:
    run = _run("guarded", tmp_path)
    # The scan reached every worker of the test's supervisor, the first ones and the replacements,
    # and the supervisor's own environment is closed to it.
    assert set(map(str, run["first"])) <= set(run["before"]["family"]), run
    assert set(map(str, run["replacements"])) <= set(run["after"]["family"]), run
    assert run["before"]["family"][str(run["supervisor"])]["state"] == "denied"
    # No readable environment of the supervisor's family holds the marker: not the tracker, not
    # a worker, at the start and after both were replaced.
    assert run["before"]["found"] == [] and run["after"]["found"] == [], run
    assert _tracker(run["before"])[1] == "clean"
    relaunched, state = _tracker(run["after"])
    assert relaunched != run["tracker"] and state == "clean"  # the relaunched one as well
    # Every worker, the replacements too, built its settings with the secret it was handed.
    workers = [*run["first"].values(), *run["replacements"].values()]
    assert len(run["replacements"]) == 2, run
    for report in workers:
        assert report["token"] == run["marker"] and report["workers"] == 2
        assert report["environ"] == [] and report["dumpable"] is False
    # And serves: only replacements are left to answer.
    assert run["answers"] and run["answers"] <= set(run["replacements"]), run


def test_with_the_secrets_left_in_the_environment_the_tracker_holds_them(
    tmp_path: Path,
) -> None:
    """The counter-check: a supervisor that keeps the secrets in its environment, as before, hands
    them to the resource tracker `spawn` starts, at the start and when it starts it again."""
    run = _run("plain", tmp_path)
    tracker, state = _tracker(run["before"])
    assert state == "secret" and str(tracker) in run["before"]["found"]
    relaunched, state = _tracker(run["after"])
    assert state == "secret" and str(relaunched) in run["after"]["found"]
