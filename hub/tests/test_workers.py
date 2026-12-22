"""Several worker processes per pod (`MAITY_WORKERS`, hub/context/replicas.md): the setting, the
refusal off PostgreSQL, each process's share of the pool, and one hub serving two processes on
one socket against PostgreSQL. The pieces that must hold across processes are tested between two
hubs in `test_two_processes`; here a request lands on whichever worker accepts it."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from sqlalchemy import Engine, select
from uvicorn.supervisors import multiprocess

from maity_hub import cli, serving
from maity_hub import tables as t
from maity_hub.cli import EXIT_CONFIG, _Server, _WorkerProcess, main
from maity_hub.config import ConfigError, Settings
from maity_hub.mail import outbox
from tests import flow
from tests.test_two_processes import (
    BEFORE_THE_FALLBACK,
    EVENTS,
    Hub,
    _cursor,
    _free_port,
    _listeners,
    _ready,
    _waiting,
    signed_by,
)

PG = "postgresql+psycopg://u:p@localhost/h"


def _settings(**env: str) -> Settings:
    return Settings.from_env({"MAITY_DATABASE_URL": PG, **env})


@pytest.mark.parametrize("value", ["0", "65", "many"])
def test_the_worker_count_is_a_number_from_one_to_sixty_four(value: str) -> None:
    with pytest.raises(ConfigError, match="MAITY_WORKERS"):
        _settings(MAITY_WORKERS=value)
    assert _settings().workers == 1 and _settings(MAITY_WORKERS="4").workers == 4


@pytest.mark.parametrize(
    "url", ["sqlite:///hub.db", "mysql+pymysql://u:p@localhost/h", "mariadb+pymysql://u@h/d"]
)
def test_several_workers_are_refused_off_postgresql(url: str) -> None:
    settings = replace(_settings(), database_url=url, workers=2)
    assert "needs PostgreSQL" in (serving.refusal(settings) or "")
    assert serving.refusal(replace(settings, workers=1)) is None
    assert serving.refusal(replace(_settings(), workers=2)) is None


def test_each_worker_holds_its_share_of_the_pool() -> None:
    settings = _settings(MAITY_WORKERS="4", MAITY_DB_POOL_SIZE="16", MAITY_DB_MAX_OVERFLOW="6")
    share = serving.per_worker(settings)
    assert (share.db_pool_size, share.db_max_overflow) == (4, 1)  # never more than the total
    # The async engine's part of the share: by default half the share of 4.
    assert share.db_async_pool_size is None and serving.pool_shares(share) == (2, 2)
    # A value that is set is divided by the workers.
    named = serving.per_worker(replace(settings, db_async_pool_size=8))
    assert named.db_async_pool_size == 2 and serving.pool_shares(named) == (2, 2)
    alone = replace(settings, workers=1)
    assert serving.per_worker(alone) is alone


@pytest.mark.parametrize(
    ("workers", "pool", "refused"),
    [(8, 16, False), (2, 4, False), (16, 16, True), (2, 3, True), (17, 16, True), (3, 2, True)],
)
def test_workers_whose_share_of_the_pool_cannot_be_split_are_refused(
    workers: int, pool: int, refused: bool
) -> None:
    """The minimum share of one connection per engine (tsk-zm2z04ep2cma, tsk-v874y63b4z8p): no
    request handler in the measured tests held two serving connections at once, the share is
    split between the sync and the async engine, and a part of 0 would be SQLAlchemy's
    `pool_size=0`, no limit at all."""
    settings = replace(_settings(), workers=workers, db_pool_size=pool)
    reason = serving.refusal(settings)
    if refused:
        assert (
            reason is not None and f"needs MAITY_DB_POOL_SIZE of at least {2 * workers}" in reason
        )
    else:
        assert reason is None


@pytest.mark.parametrize(
    ("pool", "wanted", "shares"),
    [(16, 2, (14, 2)), (2, 2, (1, 1)), (8, 5, (3, 5)), (8, 8, (1, 7)), (4, 9, (1, 3))],
)
def test_the_async_engine_holds_its_part_of_the_pool_never_all(
    pool: int, wanted: int, shares: tuple[int, int]
) -> None:
    """Carved out of the share, never on top: the two parts add up to the pool, and each holds
    at least one connection (tsk-v874y63b4z8p)."""
    settings = replace(_settings(), db_pool_size=pool, db_async_pool_size=wanted)
    assert serving.pool_shares(settings) == shares
    assert sum(shares) == pool


@pytest.mark.parametrize(
    ("workers", "pool", "overflow", "shares"),
    [
        (1, 16, 16, (8, 8)),
        (1, 8, 0, (4, 4)),
        (1, 4, 0, (2, 2)),
        (2, 8, 8, (2, 2)),
        (1, 32, 0, (24, 8)),
    ],
)
def test_by_default_the_async_engine_holds_8_but_at_most_half_the_share(
    workers: int, pool: int, overflow: int, shares: tuple[int, int]
) -> None:
    """MAITY_DB_ASYNC_POOL_SIZE unset: a pool lowered to stay under the database's connections
    (the chart's README, deploy/helm/check.sh's pool of 8) keeps half for the sync engine,
    where every route body still runs; a flat 8 left it 1 of 8 (tsk-v874y63b4z8p)."""
    settings = _settings(
        MAITY_WORKERS=str(workers),
        MAITY_DB_POOL_SIZE=str(pool),
        MAITY_DB_MAX_OVERFLOW=str(overflow),
    )
    assert settings.db_async_pool_size is None
    assert serving.pool_shares(serving.per_worker(settings)) == shares


def test_a_set_async_pool_size_still_takes_up_to_all_but_one() -> None:
    settings = _settings(MAITY_DB_POOL_SIZE="8", MAITY_DB_ASYNC_POOL_SIZE="8")
    assert settings.db_async_pool_size == 8 and serving.pool_shares(settings) == (1, 7)


def test_one_process_on_a_pool_of_one_is_refused_and_sqlite_is_not() -> None:
    settings = replace(_settings(), db_pool_size=1)
    assert "must be at least 2" in (serving.refusal(settings) or "")
    sqlite = replace(settings, database_url="sqlite:///hub.db")
    assert serving.refusal(sqlite) is None


def test_a_worker_that_cannot_build_its_app_stops_the_supervisor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """uvicorn starts a worker that exits otherwise again and again (pmwg, #1276)."""
    from uvicorn.config import STARTUP_FAILURE

    monkeypatch.setenv("MAITY_DATABASE_URL", PG)
    monkeypatch.setenv("MAITY_WEB_DIR", str(tmp_path / "missing"))
    with pytest.raises(SystemExit) as stopped:
        serving.app()
    assert stopped.value.code == STARTUP_FAILURE


def test_a_worker_drops_the_secrets_once_read_and_is_not_dumpable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker uvicorn starts on its own (no hub supervisor) is a fresh `exec`, dumpable again,
    and reads its own environment (`process_guard`)."""
    from maity_hub import process_guard

    built: list[Settings] = []

    def create_app(settings: Settings, engine: Any, started: bool = False) -> Any:
        built.append(settings)
        return object()

    monkeypatch.setattr("maity_hub.app.create_app", create_app)
    monkeypatch.setattr("maity_hub.app.serving_engine", lambda settings: None)
    monkeypatch.setenv("MAITY_DATABASE_URL", PG)
    monkeypatch.setenv("MAITY_FORGE_GITHUB_TOKEN", "ghp_x")
    serving.app()
    assert "MAITY_DATABASE_URL" not in os.environ and "MAITY_FORGE_GITHUB_TOKEN" not in os.environ
    assert built[0].database_url == PG and built[0].forge_github_token == "ghp_x"
    assert process_guard.dumpable() is (False if sys.platform == "linux" else None)


def test_each_worker_asks_whether_its_decoder_may_run_once_its_app_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the check learns is the worker's own (`avatars.decoder_refused`), so each worker
    asks, once; one that cannot build its app does not."""
    from maity_hub import avatars

    asked: list[bool] = []
    monkeypatch.setattr(avatars, "start_decoder_check", lambda: asked.append(True))
    monkeypatch.setattr("maity_hub.app.create_app", lambda settings, engine, started: object())
    monkeypatch.setattr("maity_hub.app.serving_engine", lambda settings: None)
    monkeypatch.setenv("MAITY_DATABASE_URL", PG)
    serving.app()
    assert asked == [True]
    monkeypatch.setattr("maity_hub.app.create_app", lambda settings, engine, started: 1 / 0)
    with pytest.raises(SystemExit):
        serving.app()
    assert asked == [True]


def test_a_worker_of_the_hub_builds_its_settings_from_what_it_was_handed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The supervisor's environment holds no secret; the worker's settings take them from its
    channel (`_WorkerProcess._receive`, `serving.hand_over`), and keep nothing once read."""
    monkeypatch.delenv("MAITY_DATABASE_URL", raising=False)
    monkeypatch.delenv("MAITY_FORGE_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("MAITY_WORKERS", "2")
    monkeypatch.setattr(serving, "_from_supervisor", False)  # restored after
    serving.hand_over({"MAITY_DATABASE_URL": PG, "MAITY_FORGE_GITHUB_TOKEN": "ghp_y"})
    settings = serving.worker_settings()
    assert settings.database_url == PG and settings.forge_github_token == "ghp_y"
    assert settings.workers == 2 and serving._handed == {}  # the environment's, and per worker
    assert "MAITY_FORGE_GITHUB_TOKEN" not in os.environ
    # Settings that do not build keep no secret either.
    serving.hand_over({"MAITY_DATABASE_URL": PG, "MAITY_FORGE_GITHUB_TOKEN": "ghp_y"})
    monkeypatch.setenv("MAITY_WORKERS", "many")
    with pytest.raises(ConfigError):
        serving.worker_settings()
    assert serving._handed == {}


def test_a_worker_of_the_supervisor_tries_the_flag_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It tried in its target, before it got the secrets: `serving.app` does not try again, so a
    refusal is logged once per worker, not twice."""
    from maity_hub import process_guard

    tried: list[bool] = []

    def undumpable() -> bool:
        tried.append(True)
        return False

    monkeypatch.setattr(process_guard, "undumpable", undumpable)
    monkeypatch.setattr("maity_hub.app.create_app", lambda settings, engine, started: object())
    monkeypatch.setattr("maity_hub.app.serving_engine", lambda settings: None)
    monkeypatch.setattr(serving, "_from_supervisor", False)  # restored after
    monkeypatch.setenv("MAITY_DATABASE_URL", PG)
    serving.app()
    assert tried == [True]  # one uvicorn started on its own
    serving.hand_over({"MAITY_DATABASE_URL": PG})
    serving.app()
    assert tried == [True]


def _worker(secrets: dict[str, str]) -> _WorkerProcess:
    return _WorkerProcess(cli._config(_settings(), "maity_hub.serving:app", 2), [], secrets)


class _Spawning:
    """What `spawn` is while it writes a new process for the child: the fds it passes on."""

    def duplicate_for_child(self, fd: int) -> int:
        return fd

    def DupFd(self, fd: int) -> int:  # noqa: N802  multiprocessing's name
        return fd


def test_what_spawn_writes_for_a_worker_holds_no_secret() -> None:
    """The worker reads what `spawn` pickles before any of its code runs, the process object
    and its target with it: there is no secret in it, and not the supervisor's end of the
    worker's channel."""
    from multiprocessing import context, reduction

    marker = "ghp_" + os.urandom(16).hex()
    worker = _worker({"MAITY_FORGE_GITHUB_TOKEN": marker})
    context.set_spawning_popen(_Spawning())  # type: ignore[arg-type]
    try:
        written = bytes(reduction.ForkingPickler.dumps(worker.process))
    finally:
        context.set_spawning_popen(None)
    assert b"_channel" in written and b"maity_hub.cli" in written  # the worker, its channel
    assert marker.encode() not in written and b"_secrets" not in written
    assert b"_handing" not in written


def test_a_worker_gets_the_secrets_after_it_said_it_is_ready() -> None:
    """Both ends in one process: the supervisor's `_hand` waits for the worker's word, then
    writes; the worker's `_receive` says it, then reads."""
    import threading

    worker = _worker({"MAITY_FORGE_GITHUB_TOKEN": "ghp_r"})
    supervisor = threading.Thread(target=worker._hand)
    supervisor.start()
    assert worker._receive() == {"MAITY_FORGE_GITHUB_TOKEN": "ghp_r"}
    supervisor.join(timeout=10)
    assert worker._secrets == {} and worker._handing.closed and worker._channel.closed


def test_a_worker_that_never_says_it_is_ready_gets_nothing_and_is_killed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from uvicorn.config import STARTUP_FAILURE

    killed: list[bool] = []
    worker = _worker({"MAITY_FORGE_GITHUB_TOKEN": "ghp_n"})
    monkeypatch.setattr(worker, "ready_seconds", 0.1)
    monkeypatch.setattr(worker.process, "kill", lambda: killed.append(True))
    with caplog.at_level("ERROR", logger="maity_hub.cli"):
        worker._hand()
    assert killed == [True] and "did not report ready" in caplog.text
    # Nothing was written on its channel, only its end: a late worker exits, it does not serve.
    assert worker._channel.poll(0)
    with pytest.raises(EOFError):
        worker._channel.recv_bytes()
    late = _worker({})
    late._handing.close()
    with pytest.raises(SystemExit) as stopped:
        late._receive()
    assert stopped.value.code == STARTUP_FAILURE


def test_every_worker_the_supervisor_starts_carries_the_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first ones and the replacement of a dead one alike: uvicorn builds each by the name
    `multiprocess.Process`, which `_supervise` binds to the secrets for its run only."""
    built: list[Any] = []
    uvicorns = multiprocess.Process

    def run(self: multiprocess.Multiprocess) -> None:
        self.init_processes()
        built.extend(self.processes)
        built.append(multiprocess.Process(self.config, self.sockets))  # a replacement

    monkeypatch.setattr(multiprocess.Multiprocess, "run", run)
    monkeypatch.setattr(_WorkerProcess, "start", lambda self: None)
    monkeypatch.setattr(signal, "signal", lambda sig, handler: None)  # the test process's own
    config = cli._config(_settings(), "maity_hub.serving:app", 2)
    cli._supervise(config, [], {"MAITY_FORGE_GITHUB_TOKEN": "ghp_z"})
    assert len(built) == 3 and all(type(p) is _WorkerProcess for p in built)
    assert all(p._secrets == {"MAITY_FORGE_GITHUB_TOKEN": "ghp_z"} for p in built)
    assert multiprocess.Process is uvicorns  # bound back, also when the run fails

    def fails(self: multiprocess.Multiprocess) -> None:
        raise RuntimeError("the supervisor failed")

    monkeypatch.setattr(multiprocess.Multiprocess, "run", fails)
    with pytest.raises(RuntimeError):
        cli._supervise(config, [], {})
    assert multiprocess.Process is uvicorns


def test_a_missing_dashboard_stops_several_workers_before_any_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MAITY_DATABASE_URL", PG)
    monkeypatch.setenv("MAITY_WORKERS", "2")
    monkeypatch.setenv("MAITY_WEB_DIR", str(tmp_path / "missing"))
    started: list[Any] = []
    monkeypatch.setattr(multiprocess.Multiprocess, "run", lambda self: started.append(self))
    assert main(["serve"]) == EXIT_CONFIG
    assert "is not a directory" in capsys.readouterr().err and not started


def test_serve_with_several_workers_on_sqlite_stops_in_one_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("MAITY_DATABASE_URL", "MAITY_BIND", "MAITY_PUBLIC_URL", "MAITY_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAITY_WORKERS", "2")
    assert main(["serve"]) == EXIT_CONFIG
    assert "MAITY_WORKERS=2 needs PostgreSQL" in capsys.readouterr().err


def test_a_worker_serves_with_the_hubs_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """uvicorn's worker builds its server in the child; ours releases the long-polls on the stop
    signal (`_Server.handle_exit`). The supervisor reaches the class by this module name."""
    assert isinstance(getattr(multiprocess, "Process", None), type)
    worker = _WorkerProcess.__new__(_WorkerProcess)
    worker.config = cli._config(_settings(), "maity_hub.serving:app", 2)
    worker._server = None
    assert type(worker.server) is _Server
    assert worker.config.factory is True and worker.config.workers == 2


def test_uvicorns_worker_still_keeps_its_server_where_ours_puts_it() -> None:
    """`_WorkerProcess.server` replaces uvicorn's property and fills uvicorn's private `_server`.
    An upgrade that renames either would leave a worker serving with uvicorn's own server, or
    failing in the child: this test fails first. Built by uvicorn's own `__init__`, not by hand
    as in the test above."""
    config = cli._config(_settings(), "maity_hub.serving:app", 2)
    uvicorns = multiprocess.Process(config, [])
    assert "_server" in vars(uvicorns) and uvicorns._server is None
    # uvicorn reads the server through the property ours overrides (`target`, `pong`).
    assert isinstance(vars(multiprocess.Process).get("server"), property)
    worker = _worker({})
    assert "_server" in vars(worker) and worker._server is None
    assert type(worker.server) is _Server and worker._server is worker.server


# --- one hub, two processes, PostgreSQL -------------------------------------------------------


def _pods(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.hub_pod.c.pod)).scalars())


@pytest.fixture
def hub(database_url: str, migrated: Engine, tmp_path: Path) -> Iterator[Hub]:
    if not database_url.startswith("postgresql"):
        pytest.skip("only PostgreSQL runs several workers")
    port = _free_port()
    log = tmp_path / "hub.log"
    env = {
        **os.environ,
        "MAITY_DATABASE_URL": migrated.url.render_as_string(hide_password=False),
        "MAITY_BIND": f"127.0.0.1:{port}",
        "MAITY_PUBLIC_URL": f"http://127.0.0.1:{port}",
        "MAITY_ALLOW_PLAIN_HTTP": "1",
        "MAITY_WEB_DIR": "",
        "MAITY_WORKERS": "2",
        # The suite's role is a superuser; the role check has its own tests (test_db_role.py).
        "MAITY_DB_ALLOW_PRIVILEGED": "1",
    }
    with log.open("wb") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "maity_hub", "serve"], env=env, stdout=out, stderr=out
        )
    served = Hub(f"http://127.0.0.1:{port}", process, log)
    try:
        deadline = time.monotonic() + 60
        _ready(served, deadline)
        while time.monotonic() < deadline:  # both workers listening
            if _listeners(migrated) >= 2:
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"the two workers' listeners did not connect:\n{log.read_text()[-2000:]}")
        # The lifespan starts the listener before `listening.start` writes the worker's
        # `hub_pod` row: a LISTEN seen is no row yet on a loaded runner (tsk-wcgg40xgrhcr).
        pods: list[str] = []
        while time.monotonic() < deadline:  # both workers' rows written
            pods = _pods(migrated)
            if len(set(pods)) >= 2:
                break
            time.sleep(0.1)
        else:
            pytest.fail(
                f"the two workers' hub_pod rows were not written, saw {pods}:\n"
                f"{log.read_text()[-2000:]}"
            )
        yield served
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture
def team(hub: Hub, migrated: Engine) -> tuple[flow.Human, flow.Agent, flow.Agent]:
    def client() -> Any:
        return httpx.Client(base_url=hub.url, timeout=40)

    owner = flow.human(client, migrated)
    flow.project(owner)
    return owner, flow.agent(client, owner), flow.agent(client, owner)


@pytest.fixture
def agents(team: tuple[flow.Human, flow.Agent, flow.Agent]) -> tuple[flow.Agent, flow.Agent]:
    return team[1], team[2]


def test_two_workers_are_two_processes_of_one_hub(hub: Hub, migrated: Engine) -> None:
    pods = _pods(migrated)
    assert len(set(pods)) == 2, pods
    assert "maity-hub: 2 workers" in hub.log.read_text()


def test_every_wait_wakes_whichever_worker_wrote(
    hub: Hub, agents: tuple[flow.Agent, flow.Agent]
) -> None:
    """Each request lands on either worker: a wake-up that did not cross between the two would
    end its wait only at the fallback read. Every one of the rounds must end before it, bar one a
    loaded runner may answer late."""
    writer, waiter = agents
    late = 0
    for attempt in range(8):
        cursor = _cursor(hub, waiter)
        begun = time.monotonic()
        thread, answers = _waiting(hub, waiter, cursor, 25)
        time.sleep(0.4)
        said = hub.post(
            writer,
            EVENTS,
            {"kind": "message", "type": "notice", "to": waiter.id, "body": f"{attempt}"},
        )
        assert said.status_code in (200, 201), said.text
        thread.join(timeout=30)
        assert answers and [e["kind"] for e in answers[0].json()["items"]] == ["message"]
        late += time.monotonic() - begun >= BEFORE_THE_FALLBACK
    assert late <= 1, late


def test_a_nonce_counts_once_over_both_workers(
    hub: Hub, agents: tuple[flow.Agent, flow.Agent]
) -> None:
    _, agent = agents
    for _ in range(6):
        headers = signed_by(agent, "GET", "/api/v1/me")
        assert hub.send(headers, "GET", "/api/v1/me").status_code == 200
        again = hub.send(headers, "GET", "/api/v1/me")
        assert again.status_code == 401 and again.headers["Maity-Error"] == "nonce_reused"


def test_a_newer_wait_supersedes_the_older_whatever_worker_holds_it(
    hub: Hub, agents: tuple[flow.Agent, flow.Agent]
) -> None:
    _, waiter = agents
    for _ in range(4):
        cursor = _cursor(hub, waiter)
        thread, first = _waiting(hub, waiter, cursor, 8)
        time.sleep(1)
        newer, second = _waiting(hub, waiter, cursor, 1)
        thread.join(timeout=30)
        newer.join(timeout=30)
        assert first and first[0].json()["superseded"] is True
        assert second and second[0].json()["superseded"] is False


def test_the_stop_signal_releases_the_waits_of_every_worker(
    hub: Hub, agents: tuple[flow.Agent, flow.Agent]
) -> None:
    writer, waiter = agents
    waits = [_waiting(hub, agent, _cursor(hub, agent), 50) for agent in (writer, waiter)]
    time.sleep(1)
    begun = time.monotonic()
    hub.process.send_signal(signal.SIGTERM)
    for thread, answers in waits:
        thread.join(timeout=30)
        assert answers and answers[0].status_code == 200
    hub.process.wait(timeout=30)
    assert time.monotonic() - begun < 15  # not the 50 seconds the waits asked for


def test_an_isolation_ends_the_agents_wait_on_every_worker(
    hub: Hub, team: tuple[flow.Human, flow.Agent, flow.Agent]
) -> None:
    """The worker that isolates ends the waits it holds; a wait held by another worker ends at
    its next read (e5kk, #1276). Repeated, so that some isolation lands on the other worker."""
    owner, _, waiter = team
    for _ in range(4):
        thread, answers = _waiting(hub, waiter, _cursor(hub, waiter), 40)
        time.sleep(0.5)
        begun = time.monotonic()
        isolated = owner.post(
            f"/projects/maintainer/maity/members/{waiter.id}/isolate", {"reason": "a test"}
        )
        assert isolated.status_code == 200, isolated.text
        thread.join(timeout=30)
        assert answers and answers[0].json()["items"] == []
        assert time.monotonic() - begun < BEFORE_THE_FALLBACK + 1.5
        lifted = owner.delete(f"/projects/maintainer/maity/members/{waiter.id}/isolate")
        assert lifted.status_code in (200, 204), lifted.text


def test_a_workers_pass_runs_once_per_interval_over_both_workers(
    hub: Hub, migrated: Engine
) -> None:
    """The mail worker in each process, claimed once per interval across the pod (dzse,
    #1276)."""
    from tests.test_two_processes import passes_of_the_mail_worker

    gaps = passes_of_the_mail_worker(migrated)
    assert len(gaps) >= 1 and min(gaps) >= outbox.INTERVAL, gaps


# --- several pods (`MAITY_REPLICAS`) -----------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "101", "many"])
def test_the_replica_count_is_a_number_from_one_to_a_hundred(value: str) -> None:
    with pytest.raises(ConfigError, match="MAITY_REPLICAS"):
        _settings(MAITY_REPLICAS=value)
    assert _settings().replicas == 1 and _settings(MAITY_REPLICAS="3").replicas == 3


def test_several_replicas_are_refused_off_postgresql() -> None:
    settings = replace(_settings(), database_url="sqlite:///hub.db", replicas=2)
    assert "MAITY_REPLICAS=2 needs PostgreSQL" in (serving.refusal(settings) or "")


def test_several_replicas_are_refused_with_a_local_attachment_directory(tmp_path: Path) -> None:
    """Each pod's directory holds only the files it took; the single-server setup keeps it."""
    local = replace(_settings(), attachment_dir=tmp_path, replicas=2)
    assert "local attachment directory" in (serving.refusal(local) or "")
    assert serving.refusal(replace(local, replicas=1)) is None
    assert serving.refusal(replace(local, attachment_dir=None)) is None  # attachments off
    s3 = _settings(MAITY_ATTACHMENT_STORE="s3", MAITY_ATTACHMENT_S3_BUCKET="maity-files")
    assert serving.refusal(replace(s3, attachment_dir=tmp_path, replicas=2)) is None


def test_the_connection_budget_counts_every_pod_and_process() -> None:
    settings = _settings(
        MAITY_REPLICAS="3", MAITY_WORKERS="2", MAITY_DB_POOL_SIZE="10", MAITY_DB_MAX_OVERFLOW="5"
    )
    # 3 pods and the surge pod; per pod 2 × (5 + 2 + 2 shared + 1 listener) + 1 health.
    assert serving.connections(settings) == 4 * (2 * (5 + 2 + 2 + 1) + 1)
    assert serving.budget_warning(settings, 100, 3) is None
    warning = serving.budget_warning(settings, 50, 3) or ""
    assert "84 database connections" in warning and "takes 47" in warning
    assert "overflow 2 + 2 shared + 1 listener" in warning  # the text adds up to the number
    assert (
        serving.connections(_settings()) == 16 + 16 + 2 + 1 + 1
    )  # the single-server hub, no surge


@pytest.mark.parametrize(
    ("replicas", "workers", "pool", "overflow"),
    [(1, 1, 16, 16), (2, 4, 16, 6), (5, 8, 17, 3), (3, 3, 7, 0)],
)
def test_the_budget_is_what_the_workers_hold(
    replicas: int, workers: int, pool: int, overflow: int
) -> None:
    """Pinned to `per_worker`: whatever a worker is given is what the budget counts (pmwg,
    #1278)."""
    settings = replace(
        _settings(), replicas=replicas, workers=workers, db_pool_size=pool, db_max_overflow=overflow
    )
    share = serving.per_worker(settings)
    held = workers * (share.db_pool_size + share.db_max_overflow + 2 + 1) + 1
    assert serving.connections(settings) == serving.pods_at_most(settings) * held
    assert serving.pods_at_most(settings) == replicas + (replicas > 1)


def test_a_budget_past_the_servers_limit_is_said_at_the_start(
    migrated: Engine, database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    from maity_hub.app import warn_on_connection_budget

    if not database_url.startswith("postgresql"):
        warn_on_connection_budget(migrated, replace(_settings(), replicas=100))
        assert not caplog.records  # only PostgreSQL has the limit to read
        return
    with caplog.at_level("WARNING"):
        warn_on_connection_budget(migrated, _settings())
        assert not caplog.records
        warn_on_connection_budget(migrated, _settings(MAITY_REPLICAS="100"))
    assert any("database connections" in r.getMessage() for r in caplog.records)
