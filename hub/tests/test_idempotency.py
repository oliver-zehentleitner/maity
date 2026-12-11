"""docs/api.md §1.5, through a probe route: slice 1 has no agent write of its own."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, insert, select, update
from starlette.routing import Mount

from maity_hub import clock, idempotency, namespace
from maity_hub import tables as t
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import ApiError
from tests import factory, flow, statements
from tests.conftest import ClientFactory

CALLS: list[dict[str, Any]] = []
KEY = {"Idempotency-Key": "k" * 16}
TOGETHER = [threading.Barrier(2)]
COUNTING = threading.Lock()
MET: list[bool] = []


def _meet(dialect: str) -> bool:
    """Both calls inside their action at once: where the database lets two writers in
    (PostgreSQL, MariaDB) a broken barrier fails the call, so the test exercises the contested
    key write there and cannot pass with the calls run one after the other. SQLite alone takes
    the write lock at BEGIN IMMEDIATE and lets the second in after the first committed: there
    the barrier breaks, and that serialized case is the one it tests. Whether the barrier held."""
    serialized = dialect == "sqlite"
    try:
        # Generous where both must arrive, so a slow CI runner does not break it; short on
        # SQLite, where the first call waits it out alone.
        TOGETHER[0].wait(timeout=1 if serialized else 5)
    except threading.BrokenBarrierError:
        if not serialized:
            raise
        return False
    return True


@pytest.fixture
def client(make_client: ClientFactory) -> Iterator[TestClient]:
    CALLS.clear()
    client = make_client()
    app = client.app

    def load(_conn: Connection, resource_id: str) -> dict[str, Any]:
        return {"id": resource_id, "loaded": True}

    idempotency.register("probe", idempotency.plain(load), idempotency.own)

    @app.post("/api/v1/probe")  # type: ignore[attr-defined, untyped-decorator]
    def probe(request: Request, caller: AnyCaller) -> JSONResponse:
        def action(_conn: Connection) -> idempotency.Outcome:
            CALLS.append({"by": caller.principal_id})
            return idempotency.Outcome(201, "probe", f"p-{len(CALLS)}", {"id": f"p-{len(CALLS)}"})

        return idempotency.run(engine_of(request), request, caller, action)

    @app.post("/api/v1/conflict")  # type: ignore[attr-defined, untyped-decorator]
    def conflict(request: Request, caller: AnyCaller) -> JSONResponse:
        def action(conn: Connection) -> idempotency.Outcome:
            CALLS.append({"conflict": True})
            # A unique violation inside the action itself, as a second release
            # in flight would be: it must surface once, not run twice.
            conn.execute(
                insert(t.idempotency_key).values(
                    caller="x", idem_key="dup", body_hash="0", status_code=1, created_at=clock.now()
                )
            )
            conn.execute(
                insert(t.idempotency_key).values(
                    caller="x", idem_key="dup", body_hash="0", status_code=1, created_at=clock.now()
                )
            )
            return idempotency.Outcome(201, None, None, {})

        return idempotency.run(engine_of(request), request, caller, action)

    @app.post("/api/v1/failing")  # type: ignore[attr-defined, untyped-decorator]
    def failing(request: Request, caller: AnyCaller) -> JSONResponse:
        def action(_conn: Connection) -> idempotency.Outcome:
            CALLS.append({"failing": True})
            raise ApiError(409, "already_claimed", "held")

        return idempotency.run(engine_of(request), request, caller, action)

    @app.post("/api/v1/together")  # type: ignore[attr-defined, untyped-decorator]
    def together(request: Request, caller: AnyCaller) -> JSONResponse:
        def action(_conn: Connection) -> idempotency.Outcome:
            # Each call's own id, taken before the barrier: after it both would read the
            # same count where both actions run, and the replay could not tell them apart.
            with COUNTING:
                CALLS.append({"together": True})
                made = f"p-{len(CALLS)}"
            MET.append(_meet(engine_of(request).dialect.name))
            return idempotency.Outcome(201, "probe", made, {"id": made})

        return idempotency.run(engine_of(request), request, caller, action)

    @app.post("/api/v1/race")  # type: ignore[attr-defined, untyped-decorator]
    def race(request: Request, caller: AnyCaller) -> JSONResponse:
        engine = engine_of(request)

        def action(_conn: Connection) -> idempotency.Outcome:
            CALLS.append({"race": True})
            # Another request with the same key commits while this one runs.
            with engine.begin() as other:
                other.execute(
                    insert(t.idempotency_key).values(
                        caller=caller.idempotency_caller,
                        idem_key=KEY["Idempotency-Key"],
                        body_hash=idempotency.fingerprint(other, request),
                        status_code=201,
                        resource_type="probe",
                        resource_id="p-other",
                        created_at=clock.now(),
                    )
                )
            return idempotency.Outcome(201, "probe", "p-mine", {"id": "p-mine"})

        return idempotency.run(engine, request, caller, action)

    # Routes added after create_app sit behind the dashboard mount at "/"; move it last.
    routes = app.router.routes  # type: ignore[attr-defined]
    routes.sort(key=lambda route: isinstance(route, Mount))
    yield client
    idempotency.LOADERS.pop("probe", None)


@pytest.fixture
def agent(migrated: Engine) -> factory.Agent:
    project_id = factory.project(migrated)
    return factory.agent(migrated, project_id, factory.human(migrated))


def _auth(agent: factory.Agent) -> dict[str, str]:
    return {"Authorization": f"Bearer {agent.value}"}


def test_an_agent_post_without_a_key_is_invalid(client: TestClient, agent: factory.Agent) -> None:
    response = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent))
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"Idempotency-Key": "required"}
    assert CALLS == []


@pytest.mark.parametrize("key", ["short", "x" * 129])
def test_a_key_outside_16_to_128_characters_is_invalid(
    client: TestClient, agent: factory.Agent, key: str
) -> None:
    response = client.post(
        "/api/v1/probe", json={}, headers=_auth(agent) | {"Idempotency-Key": key}
    )
    assert response.headers["Maity-Error"] == "invalid"


def test_a_repeat_replays_status_and_current_resource(
    client: TestClient, agent: factory.Agent
) -> None:
    first = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first.headers
    again = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert again.status_code == 201
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json() == {"id": "p-1", "loaded": True}
    assert len(CALLS) == 1


def test_a_repeat_with_another_body_is_a_mismatch(client: TestClient, agent: factory.Agent) -> None:
    client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    response = client.post("/api/v1/probe", json={"a": 2}, headers=_auth(agent) | KEY)
    assert response.status_code == 409
    assert response.headers["Maity-Error"] == "idempotency_mismatch"
    assert len(CALLS) == 1


def test_a_key_stored_before_the_call_hash_is_a_mismatch(
    client: TestClient, agent: factory.Agent, migrated: Engine
) -> None:
    """A key stored with the body's hash alone, as before the call's hash (§1.5), answers
    `idempotency_mismatch` on every repeat until it expires."""
    client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    with migrated.begin() as conn:
        conn.execute(
            update(t.idempotency_key).values(body_hash=hashlib.sha256(b'{"a":1}').hexdigest())
        )
    again = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert again.status_code == 409
    assert again.headers["Maity-Error"] == "idempotency_mismatch"
    assert len(CALLS) == 1


def test_keys_are_per_credential(
    client: TestClient, agent: factory.Agent, migrated: Engine
) -> None:
    other = factory.agent(migrated, factory.project(migrated), agent.owner_id)
    client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    response = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(other) | KEY)
    assert response.status_code == 201
    assert "Idempotent-Replayed" not in response.headers
    assert len(CALLS) == 2


def test_a_key_expires_after_24_hours(client: TestClient, agent: factory.Agent) -> None:
    client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    start = clock.now()
    clock.set_source(lambda: start + timedelta(hours=24, seconds=1))
    response = client.post("/api/v1/probe", json={"a": 2}, headers=_auth(agent) | KEY)
    assert response.status_code == 201
    assert len(CALLS) == 2


def test_resume_needs_no_key(client: TestClient, agent: factory.Agent) -> None:
    response = client.post("/api/v1/me/resume", json={"client": "curl"}, headers=_auth(agent))
    assert response.status_code == 200


def test_a_human_may_send_a_key_and_need_not(client: TestClient, migrated: Engine) -> None:
    factory.human(migrated, "maintainer")
    factory.login_handle(client, "maintainer")
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    headers = {"X-CSRF-Token": csrf}
    assert client.post("/api/v1/probe", json={}, headers=headers).status_code == 201
    client.post("/api/v1/probe", json={}, headers=headers | KEY)
    replay = client.post("/api/v1/probe", json={}, headers=headers | KEY)
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert len(CALLS) == 2


def test_a_call_refused_before_it_ran_leaves_its_key_unused(
    client: TestClient, agent: factory.Agent
) -> None:
    """The CLI retries a `timestamp_skew` with the same key: that is no replay."""
    from tests.test_auth_agent import signed

    body = b'{"a": 1}'
    stale = int(clock.now().timestamp()) - 400
    headers = {"Content-Type": "application/json"} | KEY
    refused = client.post(
        "/api/v1/probe",
        content=body,
        headers=headers | signed(agent, "POST", "/api/v1/probe", body=body, timestamp=stale),
    )
    assert refused.headers["Maity-Error"] == "timestamp_skew"
    retried = client.post(
        "/api/v1/probe",
        content=body,
        headers=headers | signed(agent, "POST", "/api/v1/probe", body=body),
    )
    assert retried.status_code == 201
    assert "Idempotent-Replayed" not in retried.headers
    assert len(CALLS) == 1


def test_a_conflict_inside_the_action_runs_once_and_is_the_internal_envelope(
    client: TestClient, agent: factory.Agent
) -> None:
    response = client.post("/api/v1/conflict", json={}, headers=_auth(agent) | KEY)
    assert response.status_code == 500
    assert response.headers["Maity-Error"] == "internal"
    assert response.json()["error"] == {
        "code": "internal",
        "message": "an unexpected failure",
        "details": {},
    }
    assert response.headers["Cache-Control"] == "no-store"
    assert len(CALLS) == 1


def test_a_failed_call_stores_nothing_and_may_be_repeated(
    client: TestClient, agent: factory.Agent
) -> None:
    for _ in range(2):
        response = client.post("/api/v1/failing", json={}, headers=_auth(agent) | KEY)
        assert response.headers["Maity-Error"] == "already_claimed"
        assert "Idempotent-Replayed" not in response.headers
    assert len(CALLS) == 2


def test_losing_the_race_for_a_key_replays_the_winner(
    client: TestClient, agent: factory.Agent, migrated: Engine
) -> None:
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite takes the write lock at BEGIN: a second writer cannot interleave")
    response = client.post("/api/v1/race", json={"a": 1}, headers=_auth(agent) | KEY)
    assert response.status_code == 201
    assert response.headers["Idempotent-Replayed"] == "true"
    assert response.json() == {"id": "p-other", "loaded": True}


def test_two_calls_with_one_key_at_once_run_once_and_the_other_replays(
    client: TestClient, agent: factory.Agent, migrated: Engine
) -> None:
    """Both in flight together: the key's one-statement insert lets one call store it, and the
    other, finding the key held when its insert comes, rolls back and replays the first
    (tsk-vq4aph0fd6bs). On PostgreSQL and MariaDB both actions run, each with its own id, and
    the key's insert waits for the other writer; on SQLite the second call starts after the
    first committed and replays at once."""
    TOGETHER[0] = threading.Barrier(2)
    MET.clear()
    answers: list[Any] = []

    def call() -> None:
        answers.append(client.post("/api/v1/together", json={"a": 1}, headers=_auth(agent) | KEY))

    threads = [threading.Thread(target=call) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(a.status_code for a in answers) == [201, 201], [a.text for a in answers]
    if migrated.dialect.name == "sqlite":
        assert MET == [False]  # the second call replayed without running its action
    else:
        assert MET == [True, True]  # both actions ran at once: the key's write was contested
    replayed = [a for a in answers if a.headers.get("Idempotent-Replayed") == "true"]
    ran = [a for a in answers if "Idempotent-Replayed" not in a.headers]
    assert len(replayed) == 1 and len(ran) == 1
    # The replay shows what the call that ran stored, whichever action ran last.
    assert replayed[0].json() == {"id": ran[0].json()["id"], "loaded": True}


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "mariadb"])
def test_a_broken_barrier_fails_the_call_where_two_writers_may_run(dialect: str) -> None:
    """The contested-key test above can pass on PostgreSQL and MariaDB only with both actions
    at the barrier: a call that finds it broken there fails, so a run one after the other does
    not pass as a race. Only SQLite, which serializes writers, may break it."""
    TOGETHER[0] = threading.Barrier(2)
    TOGETHER[0].abort()
    with pytest.raises(threading.BrokenBarrierError):
        _meet(dialect)
    assert _meet("sqlite") is False


def test_both_calls_at_the_barrier_meet() -> None:
    TOGETHER[0] = threading.Barrier(2)
    met: list[bool] = []
    other = threading.Thread(target=lambda: met.append(_meet("postgresql")))
    other.start()
    met.append(_meet("postgresql"))
    other.join()
    assert met == [True, True]


def test_a_key_used_again_after_24_hours_runs_again_over_its_expired_row(
    client: TestClient, agent: factory.Agent, migrated: Engine
) -> None:
    """The same call with the same key a day later runs again, though the expired row is still
    there: the sweep is no longer part of the write (tsk-vq4aph0fd6bs), so the key's insert
    takes that row over instead of tripping on its primary key."""
    first = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert first.json() == {"id": "p-1"}
    start = clock.now()
    later = start + timedelta(hours=24, seconds=1)
    clock.set_source(lambda: later)
    again = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert again.status_code == 201, again.text
    assert "Idempotent-Replayed" not in again.headers
    assert again.json() == {"id": "p-2"}
    with migrated.connect() as conn:
        rows = conn.execute(select(t.idempotency_key)).all()
    assert [(r.resource_id, r.created_at) for r in rows] == [("p-2", later)]
    # And the key is held again from now on: a repeat replays the second call.
    replay = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert replay.json() == {"id": "p-2", "loaded": True}
    assert len(CALLS) == 2


def test_the_key_s_one_statement_compiles_for_postgresql_and_sqlite() -> None:
    """A run on SQLite shows only SQLite's: compiled here for both engines that take it, so a
    change of it is read on each (MariaDB and MySQL keep the savepoint)."""
    from sqlalchemy.dialects import postgresql, sqlite

    values = {
        "caller": "crd-x",
        "idem_key": "k" * 16,
        "body_hash": "0",
        "status_code": 201,
        "resource_type": "probe",
        "resource_id": "p-1",
        "created_at": clock.now(),
    }
    makers: list[Any] = [postgresql.dialect, sqlite.dialect]
    for make in makers:
        dialect = make()
        compiled = " ".join(
            str(idempotency.upsert(dialect.name, values).compile(dialect=dialect)).split()
        )
        print(f"{dialect.name}: {compiled}")  # shown with `pytest -s`, for a review
        conflict = compiled.split(" ON CONFLICT ", 1)[1]
        assert conflict.startswith("(caller, idem_key) DO UPDATE SET "), compiled
        for column in ("body_hash", "status_code", "resource_type", "resource_id", "created_at"):
            assert f"{column} = excluded.{column}" in conflict, compiled
        assert "caller = excluded" not in conflict and "idem_key = excluded" not in conflict
        assert " WHERE idempotency_key.created_at <= " in conflict, compiled
        assert conflict.endswith(("RETURNING idempotency_key.idem_key", "RETURNING idem_key"))


def by_primary_key(statement: str) -> bool:
    """Whether a DELETE of keys names one key by its primary key, whatever the engine writes
    for a parameter (`?` on SQLite, `%(caller_1)s` on PostgreSQL, `%s` on MariaDB and MySQL)."""
    where = statement.split(" WHERE ", 1)[1] if " WHERE " in statement else ""
    return where.startswith("idempotency_key.caller = ") and (
        " AND idempotency_key.idem_key = " in where
    )


def test_the_key_s_own_delete_reads_as_by_its_primary_key_on_every_engine() -> None:
    """`by_primary_key` holds for the savepoint path's DELETE as each engine renders it, and
    not for the sweep's, so the checks that use it hold on PostgreSQL and MariaDB too."""
    from sqlalchemy import delete
    from sqlalchemy.dialects import mysql, postgresql, sqlite

    k = t.idempotency_key.c
    cutoff = clock.now() - idempotency.RETENTION
    own = delete(t.idempotency_key).where(
        k.caller == "crd-x", k.idem_key == "k" * 16, k.created_at <= cutoff
    )
    sweep = delete(t.idempotency_key).where(k.created_at <= cutoff)
    makers: list[Any] = [postgresql.dialect, mysql.dialect, sqlite.dialect]
    for make in makers:
        dialect = make()
        rendered = " ".join(str(own.compile(dialect=dialect)).split())
        print(f"{dialect.name}: {rendered}")  # shown with `pytest -s`, for a review
        assert by_primary_key(rendered), rendered
        assert not by_primary_key(" ".join(str(sweep.compile(dialect=dialect)).split()))


def test_without_returning_the_key_keeps_its_savepoint_and_takes_over_an_expired_row(
    client: TestClient, agent: factory.Agent, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MariaDB's and MySQL's path, taken on SQLite here by hiding the one statement: the key's
    expired row is deleted inside the savepoint, by its primary key, and a live one refuses the
    insert as before."""
    monkeypatch.setattr(idempotency, "_UPSERTS", frozenset())
    sent: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(" ".join(statement.split()))

    first = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert first.json() == {"id": "p-1"}
    later = clock.now() + timedelta(hours=24, seconds=1)
    clock.set_source(lambda: later)
    with statements.listening(migrated, heard):
        again = client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    assert again.status_code == 201 and again.json() == {"id": "p-2"}, again.text
    written = [s for s in sent if "idempotency_key" in s and not s.startswith("SELECT")]
    assert [s.split(" WHERE ")[0].split(" (")[0] for s in written] == [
        "DELETE FROM idempotency_key",
        "INSERT INTO idempotency_key",
    ], written
    assert by_primary_key(written[0]), written[0]
    assert any(s.startswith("SAVEPOINT") for s in sent)
    assert (
        client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY).headers[
            "Idempotent-Replayed"
        ]
        == "true"
    )


def test_the_sweep_deletes_the_expired_keys_and_keeps_the_live_ones(migrated: Engine) -> None:
    now = clock.now()
    with migrated.begin() as conn:
        for key, age in (("expired", timedelta(hours=24)), ("live", timedelta(hours=23))):
            conn.execute(
                insert(t.idempotency_key).values(
                    caller="crd-x",
                    idem_key=key,
                    body_hash="0",
                    status_code=201,
                    created_at=now - age,
                )
            )
    assert idempotency.Worker(migrated, interval=0).tick()
    with migrated.connect() as conn:
        left = conn.execute(select(t.idempotency_key.c.idem_key)).scalars().all()
    assert left == ["live"]


def _create(owner: flow.Human, project: str) -> Any:
    """The same card, with the same key, in `project`."""
    return owner.client.post(
        f"/api/v1/projects/{project}/tasks",
        json={"title": "Same card"},
        headers={"X-CSRF-Token": owner.csrf} | KEY,
    )


def test_a_key_used_again_in_another_project_is_a_mismatch(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A human's key spans their projects: the second project's call must not replay
    the card the first one made (§1.5)."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "one")
    flow.project(owner, "two")
    assert _create(owner, "maintainer/one").status_code == 201
    other = _create(owner, "maintainer/two")
    assert other.status_code == 409, other.text
    assert other.headers["Maity-Error"] == "idempotency_mismatch"
    assert owner.get("/projects/maintainer/two/tasks").json()["items"] == []


def test_a_key_on_another_route_is_a_mismatch(client: TestClient, agent: factory.Agent) -> None:
    client.post("/api/v1/probe", json={"a": 1}, headers=_auth(agent) | KEY)
    response = client.post("/api/v1/failing", json={"a": 1}, headers=_auth(agent) | KEY)
    assert response.headers["Maity-Error"] == "idempotency_mismatch"
    assert [{"by": agent.agent_id}] == CALLS


def test_an_old_name_of_the_project_replays_the_same_call(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The project counts by its id: the call through an alias (§6.25) is the same."""
    owner = flow.human(make_client, migrated)
    project = flow.project(owner, "maity")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.project_alias).values(
                project_id=project["id"],
                **namespace.owner_values(owner.id),
                slug="old",
                created_at=clock.now(),
            )
        )
    first = _create(owner, "maintainer/maity")
    assert first.status_code == 201, first.text
    again = _create(owner, "maintainer/old")
    assert again.status_code == 201, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]


def test_a_served_member_or_a_go_scopes_the_key_within_the_stored_callers_length() -> None:
    """One scope per served membership and `Maity-On-Request`, the credential's own
    without either, and every one fits `idempotency_key.caller`, the longest credential id's
    (a runner's) included."""
    from dataclasses import replace

    from maity_hub.auth.caller import Bridged, Caller, OnRequest
    from maity_hub.ids import new_id

    own = Caller(kind="agent", via="signed", agent_id="agt-x", credential_id=new_id("credential"))
    bridged = replace(own, membership_id=7, bridge=Bridged(1, "agt-b", None, "brg-x"))
    go = OnRequest(new_id("request"), "POST", "/x", None, None)
    scopes = [
        own,
        bridged,
        replace(bridged, membership_id=8),
        replace(own, on_request=go),
        replace(own, on_request=replace(go, request_id=new_id("request"))),
        replace(bridged, on_request=go),
        replace(bridged, credential_id=new_id("runner_credential"), on_request=go),
    ]
    callers = [scope.idempotency_caller for scope in scopes]
    assert callers[0] == own.credential_id
    assert len(set(callers)) == len(callers)
    assert all(len(caller) <= t.ID for caller in callers)
