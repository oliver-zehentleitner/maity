"""What an agent's call costs before its route runs (docs/api.md §2.2, §2.4, §6.5; card
tsk-gccb30n012ea): the statements of its authentication, the writes it sends only when one is
due, and the project it resolves once. It runs before every route of every agent, so each
statement it repeats is paid on every call (hub/context/auth.md)."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, insert, select, update

from maity_hub import clock, idempotency, instances, landing_stats, statistics
from maity_hub import tables as t
from maity_hub.auth.caller import Caller, RequestFacts
from maity_hub.errors import ApiError
from maity_hub.net import Origin
from maity_hub.seen import ONLINE, SEEN_EVERY
from tests import factory, statements
from tests.conftest import ClientFactory
from tests.test_auth_agent import bearer, signed
from tests.test_idempotency import by_primary_key

API = "/api/v1"
PROJECT = f"{API}/projects/maintainer/maity"
TASKS = f"{PROJECT}/tasks"
EVENTS = f"{PROJECT}/events"
_FIRST_COLUMN = re.compile(r"^SELECT (\w+)\.", re.IGNORECASE)


@pytest.fixture
def agent(migrated: Engine) -> factory.Agent:
    project_id = factory.project(migrated, "maity")
    owner = factory.human(migrated, "maintainer")
    factory.membership(migrated, project_id, human_id=owner)
    return factory.agent(migrated, project_id, owner)


def _sent(engine: Engine, call: Any, status: int = 200) -> tuple[list[str], list[str]]:
    """The statements `call` sends, as (the authentication's, all): the authentication runs
    on the app's async engine (`deps._resolve`), the route on the sync one. Only reads and
    writes of rows: transaction control and a session's settings (SQLite's `BEGIN` and
    `PRAGMA query_only`) are left out, so the lists read the same on every engine."""
    before_route: list[str] = []
    everything: list[str] = []

    def heard(conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        text = " ".join(statement.split())
        if not text.upper().startswith(("SELECT", "INSERT", "UPDATE", "DELETE", "WITH")):
            return
        everything.append(text)
        if conn.engine.dialect.is_async:
            before_route.append(text)

    with statements.listening(engine, heard):
        response = call()
    assert response.status_code == status, response.text
    return before_route, everything


def _kinds(sent: list[str]) -> list[str]:
    """Each statement as its verb and its table: a SELECT's is its first column's, so a
    subquery in the column list or the WHERE does not name it."""
    found = []
    for statement in sent:
        words = statement.split(" ")
        if words[0].upper() == "SELECT":
            table = _FIRST_COLUMN.match(statement)
            found.append(f"SELECT {table.group(1) if table else '?'}")
        else:
            # INSERT INTO <table> and DELETE FROM <table>; UPDATE <table>.
            found.append(" ".join(words[: 3 if words[0].upper() in ("INSERT", "DELETE") else 2]))
    return found


def _writes(sent: list[str]) -> list[str]:
    return [kind for kind in _kinds(sent) if not kind.startswith("SELECT")]


def _project_reads(sent: list[str]) -> int:
    """The statements that resolve a project by its name (`namespace.resolve`)."""
    return sum("FROM project WHERE project.owner_id" in s and "project.slug" in s for s in sent)


def _project_rows(sent: list[str]) -> int:
    """The statements that read the project's row by the id the authentication found and
    check the name with it (`namespace.resolve_known`): one where a name's resolve is two."""
    return sum("FROM project LEFT OUTER JOIN human" in s and "project.id = " in s for s in sent)


@pytest.mark.parametrize("run", [1, 2])
def test_every_test_starts_the_process_s_nonce_claims_at_zero(run: int) -> None:
    """Where the database keeps the nonces, every `SWEEP_EVERY`th claim of the process also
    deletes the expired ones (`nonces.first_use`), and the count would come from whatever
    tests ran before. `conftest._fresh_process_state` starts it at zero for every test of
    every file (review A3228), so a list of a call's writes never holds that delete by
    chance. Each run leaves the count one short of a sweep; the one after it, in the same
    process, still finds zero."""
    from maity_hub.auth import nonces

    assert nonces._claims == [0]
    nonces._claims[0] = nonces.SWEEP_EVERY - 1


def test_a_statement_that_is_no_select_is_named_with_its_table() -> None:
    """`_kinds` names a write by its verb and its table, a delete too: an unexpected one in
    a list of writes says what it deleted from."""
    assert _kinds(
        [
            "DELETE FROM request_nonce WHERE request_nonce.expires_at < ?",
            "INSERT INTO request_nonce (credential_id, nonce) VALUES (?, ?)",
            "UPDATE credential SET last_used_at=?",
            "SELECT credential.id, (SELECT nonce_epoch.since FROM nonce_epoch) FROM credential",
        ]
    ) == [
        "DELETE FROM request_nonce",
        "INSERT INTO request_nonce",
        "UPDATE credential",
        "SELECT credential",
    ]


def test_the_last_use_s_update_compiles_on_every_engine() -> None:
    """The update of the last use tests the stored row with a NULL-safe comparison, which
    each engine spells its own way; a run on SQLite shows only SQLite's. Compiled here for
    all three, so a change of it is read on each."""
    from sqlalchemy.dialects import mysql, postgresql, sqlite

    from maity_hub.auth.caller import _last_use

    def where(dialect: Any, plain: str | None) -> str:
        statement = _last_use("crd-x", "signed", clock.now(), plain).values(last_used_via="signed")
        compiled = " ".join(str(statement.compile(dialect=dialect)).split())
        print(f"{dialect.name}: {compiled}")  # shown with `pytest -s`, for a review
        return compiled.split(" WHERE ")[1]

    by: dict[Any, str] = {
        postgresql.dialect: " OR credential.last_used_via IS DISTINCT FROM %(last_used_via_1)s",
        sqlite.dialect: " OR credential.last_used_via IS NOT ?",
        mysql.dialect: " OR NOT (credential.last_used_via <=> %s)",
    }
    for make, distinct in by.items():
        dialect = make()
        due, reseal = where(dialect, None), where(dialect, "plain")
        for found in (due, reseal):
            assert found.startswith("credential.id = "), found
            # Everything after the id is one bracket: the id AND (any of the tests).
            assert " AND (credential.last_used_at IS NULL OR credential.last_used_at <= " in found
            assert distinct in found and found.endswith(")"), (dialect.name, found)
        assert " OR credential.verifier = " in reseal and "credential.verifier" not in due


def _get(make_client: ClientFactory, agent: factory.Agent, path: str, query: str = "") -> Any:
    client = make_client()
    url = f"{path}?{query}" if query else path
    return lambda: client.get(url, headers=signed(agent, "GET", path, query))


def _stored(engine: Engine, agent: factory.Agent) -> tuple[Any, Any, Any, Any]:
    with engine.connect() as conn:
        credential = conn.execute(
            select(t.credential.c.last_used_at, t.credential.c.last_used_via).where(
                t.credential.c.id == agent.credential_id
            )
        ).one()
        member = conn.execute(
            select(t.membership.c.last_seen_at).where(t.membership.c.id == agent.membership_id)
        ).scalar()
        session = conn.execute(
            select(t.agent_session.c.last_seen_at).where(t.agent_session.c.id == agent.session_id)
        ).scalar()
    return credential.last_used_at, credential.last_used_via, member, session


def _claim(engine: Engine, agent: factory.Agent, **values: Any) -> str:
    with engine.connect() as conn:
        project_id = conn.execute(
            select(t.membership.c.project_id).where(t.membership.c.id == agent.membership_id)
        ).scalar_one()
    values = {
        "status": "in_progress",
        "claim_holder": agent.membership_id,
        "claim_instance": agent.instance,
        "claim_session_id": agent.session_id,
        "claim_since": clock.now(),
        "lease_until": clock.now() + timedelta(minutes=5),
        **values,
    }
    return factory.card(engine, project_id, agent.membership_id, **values)


def _card(engine: Engine, card_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.card.c.lease_until, t.card.c.claim_session_id).where(t.card.c.id == card_id)
        ).one()


# --- the statements of a call that changes nothing --------------------------------------------


def test_a_signed_call_on_a_project_route_costs_five_reads_and_no_write(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """Within a minute of the last write and with no claim: the credential, the project's
    name (its owner's handle, then the project), the attachment and the session, and nothing
    written but the nonce where the database keeps it. Before, seven more: three updates, the
    hold's two reads, the lease's update and the move."""
    call = _get(make_client, agent, TASKS)
    call()  # the first call of the minute writes the last use and the presence
    before_route, everything = _sent(migrated, call)
    spent = ["INSERT INTO request_nonce"] if migrated.dialect.name == "postgresql" else []
    assert _writes(everything) == spent, everything
    reads = [kind for kind in _kinds(before_route) if kind.startswith("SELECT")]
    assert sorted(reads) == sorted(
        [
            "SELECT credential",  # with the nonce epoch where the nonces are shared
            "SELECT human",  # the project's name: its owner's handle, then the project
            "SELECT project",
            "SELECT instance_attachment",
            "SELECT agent_session",
        ]
    ), before_route
    assert "SELECT nonce_epoch" not in reads  # no statement of its own (§2.2)
    # The route resolves the name no second time: it reads the project's row by its id, once,
    # in its own transaction.
    assert _project_reads(everything) == 1, everything
    assert _project_reads(before_route) == 1 and _project_rows(before_route) == 0, before_route
    assert _project_rows(everything) == 1, everything


def test_a_call_outside_a_project_costs_three_reads_and_no_write(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    call = _get(make_client, agent, f"{API}/me")
    call()
    before_route, everything = _sent(migrated, call)
    spent = ["INSERT INTO request_nonce"] if migrated.dialect.name == "postgresql" else []
    assert _writes(everything) == spent, everything
    assert sorted(_kinds(before_route)) == sorted(
        ["SELECT credential", "SELECT instance_attachment", "SELECT agent_session", *spent]
    ), before_route


def test_a_notice_resolves_its_project_once(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """A write names its project three times (the attachment, the idempotency key's
    fingerprint, the membership) and resolves the name once; the fingerprint takes the id,
    and the membership reads the row by it."""
    client = make_client()
    notice = {"kind": "message", "type": "notice", "to": agent.owner_id, "body": "seen"}
    body = json.dumps(notice).encode()

    def post() -> Any:
        headers = signed(agent, "POST", EVENTS, body=body)
        headers |= {"Content-Type": "application/json", "Idempotency-Key": "k" * 24}
        return client.post(EVENTS, content=body, headers=headers)

    _, everything = _sent(migrated, post, 201)
    assert _project_reads(everything) == 1, everything
    _, replayed = _sent(migrated, post, 201)  # the replay's fingerprint too
    assert _project_reads(replayed) == 1, replayed


# A notice's statements on SQLite, everything counted (`statements.count_answer`: BEGIN,
# SAVEPOINT and RELEASE too, a PRAGMA not): 26 before tsk-vq4aph0fd6bs, 21 after it. The bound
# leaves no room for one of the five to come back. The key's savepoint path (MariaDB's and
# MySQL's, `idempotency._store`), taken on SQLite, adds its SAVEPOINT, its DELETE of the key's
# expired row and its RELEASE: 24.
NOTICE_STATEMENTS_SQLITE = {"own": 21, "savepoint": 24}


@pytest.fixture(params=["own", "savepoint"])
def key_path(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """The engine's own path for the key's row, and the savepoint path forced on it by hiding
    the one statement (`idempotency._UPSERTS`), so the branch MariaDB and MySQL take is run
    on every engine, SQLite included."""
    if request.param == "savepoint":
        monkeypatch.setattr(idempotency, "_UPSERTS", frozenset())
    return str(request.param)


def _one_statement(engine: Engine) -> bool:
    """Whether `idempotency._store` writes the key in one statement on `engine` (read at call
    time, after `key_path` may have hidden it)."""
    return engine.dialect.name in idempotency._UPSERTS and bool(engine.dialect.insert_returning)


def test_a_notice_writes_its_key_in_one_statement_and_reads_nothing_it_wrote(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine, key_path: str
) -> None:
    """A notice (tsk-vq4aph0fd6bs): no sweep of expired keys and no savepoint around its own key
    (one INSERT that skips a live key), the writer's membership read once (the route's row goes
    on to the onboarding check), and the new event not read back after its INSERT. On MariaDB
    and MySQL the key keeps its savepoint, and the only DELETE of a key is its own expired row,
    by its primary key, never a sweep of the table."""
    client = make_client()
    client.get(f"{API}/me", headers=signed(agent, "GET", f"{API}/me"))  # the minute's presence
    notice = {"kind": "message", "type": "notice", "to": agent.owner_id, "body": "seen"}
    body = json.dumps(notice).encode()

    def post() -> Any:
        headers = signed(agent, "POST", EVENTS, body=body)
        headers |= {"Content-Type": "application/json", "Idempotency-Key": "n" * 24}
        return client.post(EVENTS, content=body, headers=headers)

    every: list[str] = []  # transaction control included, which `_sent` leaves out

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        every.append(" ".join(statement.split()))

    with statements.listening(migrated, heard):
        answer = post()
    assert answer.status_code == 201, answer.text
    sent = [s for s in every if s.upper().startswith(("SELECT", "INSERT", "UPDATE", "DELETE"))]
    if _one_statement(migrated):
        assert not [s for s in every if s.upper().startswith(("SAVEPOINT", "RELEASE"))], every
        assert "DELETE FROM idempotency_key" not in _writes(sent), sent
    else:
        assert key_path == "savepoint" or migrated.dialect.name not in ("postgresql", "sqlite")
        assert any(s.upper().startswith("SAVEPOINT") for s in every), every
        swept = [s for s in sent if s.startswith("DELETE FROM idempotency_key")]
        assert len(swept) <= 1, swept
        assert all(by_primary_key(s) for s in swept), swept
    assert _writes(sent).count("INSERT INTO idempotency_key") == 1, sent
    # The writer's own row, read whole by its id: by the route (`access.membership`), and
    # before, once more by the onboarding check in `emit`.
    own_row = [
        s
        for s in sent
        if s.startswith("SELECT membership.id, membership.project_id, membership.human_id")
        and " FROM membership WHERE " in s
        and "membership.id = " in s
    ]
    assert len(own_row) == 1, own_row
    inserted = _kinds(sent).index("INSERT INTO event")
    assert "SELECT event" not in _kinds(sent)[inserted:], _kinds(sent)


def test_a_notice_costs_at_most_its_bound_on_sqlite(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine, key_path: str
) -> None:
    """The whole notice, its authentication included, once the minute's presence is written
    and the agent has checked in (its first message to its owner): the steady state. Counted
    on SQLite only, for each path of the key's row; MariaDB's own path is the savepoint one."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("the bound is SQLite's; another engine sends its own transaction control")
    client = make_client()

    def notice(text: str, key: str) -> Any:
        body = json.dumps(
            {"kind": "message", "type": "notice", "to": agent.owner_id, "body": text}
        ).encode()
        headers = signed(agent, "POST", EVENTS, body=body)
        headers |= {"Content-Type": "application/json", "Idempotency-Key": key * 24}
        return client.post(EVENTS, content=body, headers=headers)

    assert notice("checked in", "a").status_code == 201
    counted, answer = statements.count_answer(migrated, lambda: notice("seen", "b"))
    assert answer.status_code == 201, answer.text
    path = "own" if _one_statement(migrated) else "savepoint"
    print(f"a notice on SQLite, the key's {path} path: {counted} statements")  # `pytest -s`
    assert counted <= NOTICE_STATEMENTS_SQLITE[path], counted


def test_the_project_s_id_is_known_for_the_very_name_the_route_was_called_with() -> None:
    caller = Caller(kind="agent", via="signed", route_project_id=("maintainer/maity", "prj-1"))
    assert caller.project_id_named("maintainer/maity") == "prj-1"
    # Another project, an alias or another spelling of the same one: resolved, never reused.
    for other in ("maintainer/other", "Maintainer/maity", "old-name/maity", "maintainer/maity/"):
        assert caller.project_id_named(other) is None
    assert Caller(kind="human", via="cookie").project_id_named("maintainer/maity") is None


def _rename(engine: Engine, slug: str) -> Any:
    """The project renamed to `slug`, its name before an alias (§6.25); the row before."""
    with engine.begin() as conn:
        project = conn.execute(select(t.project).where(t.project.c.slug == "maity")).one()
        conn.execute(update(t.project).where(t.project.c.id == project.id).values(slug=slug))
        conn.execute(
            t.project_alias.insert().values(
                owner_id=project.owner_id,
                owner_human_id=project.owner_id,
                slug="maity",
                project_id=project.id,
                created_at=clock.now(),
            )
        )
    return project


def test_a_known_id_never_answers_for_what_the_name_means_now(
    agent: factory.Agent, migrated: Engine
) -> None:
    """`resolve_known` is `resolve`, read now: the id the authentication found saves the
    name's statements only while the name is still that project's current one. A project
    renamed since is found through its alias, a name that has come to mean another project
    gives that other project, and a name that means none gives none, each exactly as
    `resolve` answers, whatever the id says."""
    from maity_hub import namespace

    def both(name: str, known: str | None) -> tuple[Any, Any]:
        sent: list[str] = []
        heard = lambda _c, _cursor, statement, *_: sent.append(statement)  # noqa: E731
        with migrated.connect() as conn:
            resolved = namespace.resolve(conn, name)
            with statements.listening(migrated, heard):
                found = namespace.resolve_known(conn, name, known)
        assert (found and found.id) == (resolved and resolved.id), (name, known)
        return found, len(sent)

    with migrated.connect() as conn:
        first = conn.execute(select(t.project)).one()
    other = factory.project(migrated, "other")
    found, cost = both("maintainer/maity", first.id)
    assert found.id == first.id and cost == 1  # the current name: the row, by one statement
    assert found._fields == first._fields  # the project's row and nothing beside it
    assert both("maintainer/maity", None)[0].id == first.id
    # The name means another project than the id: that other project, never the id's.
    assert both("maintainer/other", first.id)[0].id == other
    assert both("maintainer/maity", other)[0].id == first.id
    assert both("maintainer/nothing", first.id)[0] is None
    assert both("nobody/maity", first.id)[0] is None
    assert both("not a name", first.id)[0] is None
    _rename(migrated, "renamed")
    assert both("maintainer/maity", first.id)[0].id == first.id  # its alias, resolved in full
    assert both("maintainer/renamed", first.id) == (both("maintainer/renamed", None)[0], 1)
    # The old name given to another project (the alias gone): the name means that one now.
    with migrated.begin() as conn:
        conn.execute(delete(t.project_alias))
        conn.execute(update(t.project).where(t.project.c.id == other).values(slug="maity"))
    assert both("maintainer/maity", first.id)[0].id == other


def test_a_route_reads_the_project_as_its_own_transaction_finds_it(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project's setting changed after the agent's call was authenticated, where the
    route's name was resolved, and before the route reads its membership: the route answers
    with the project as it is now, not as the authentication read it (review A3227). The
    change commits on a connection of its own, where the endpoint asks for its engine: the
    caller is authenticated by then, and the route's transaction has not begun."""
    from maity_hub import deps
    from maity_hub.routes import projects

    real = deps.engine_of  # the one the route imported
    changed: list[bool] = []

    def changing_first(request: Any) -> Any:
        if not changed:
            changed.append(True)
            # The authentication resolved the route's name and bound its id to it.
            assert request.state.caller.project_id_named("maintainer/maity") is not None
            with migrated.begin() as other:
                other.execute(update(t.project).values(name="Renamed since", lease_seconds=901))
        return real(request)

    monkeypatch.setattr(projects, "engine_of", changing_first)
    response = _get(make_client, agent, PROJECT)()
    assert response.status_code == 200, response.text
    assert changed and response.json()["name"] == "Renamed since"
    assert response.json()["policy"]["lease_seconds"] == 901


def test_a_route_under_an_alias_answers_and_resolves_the_alias_in_its_transaction(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """Under a project's former name the authentication resolves the alias, and the route,
    which finds the id's project under another current name, resolves the alias again in its
    own transaction, as it did before the id was known; a call under the current name right
    after reads the row by its id."""
    _rename(migrated, "renamed")
    old = _get(make_client, agent, TASKS)
    assert old().status_code == 200
    before_route, everything = _sent(migrated, old)
    assert _project_reads(before_route) == 1, before_route
    assert (_project_reads(everything), _project_rows(everything)) == (2, 1), everything
    new = _get(make_client, agent, f"{API}/projects/maintainer/renamed/tasks")
    assert new().status_code == 200
    _, everything = _sent(migrated, new)
    assert (_project_reads(everything), _project_rows(everything)) == (1, 1), everything
    gone = _get(make_client, agent, f"{API}/projects/maintainer/nothing/tasks")
    assert gone().status_code == 404


# --- the last use and the presence, once a minute ---------------------------------------------


def test_the_last_use_and_presence_are_written_once_a_minute(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """§2.4: the credential's last use, the membership's and the session's presence at most
    once every 60 s, each by one statement on the call that finds it due and by none within
    the minute."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    due = ["UPDATE agent_session", "UPDATE credential", "UPDATE membership"]

    def writes() -> list[str]:
        call = _get(make_client, agent, TASKS)  # signed at the moment of the call
        found = _writes(_sent(migrated, call)[1])
        return sorted(w for w in found if w != "INSERT INTO request_nonce")

    assert writes() == due
    assert _stored(migrated, agent) == (first, "signed", first, first)
    now[0] = first + SEEN_EVERY - timedelta(seconds=1)
    assert writes() == []
    assert _stored(migrated, agent) == (first, "signed", first, first)
    now[0] = first + SEEN_EVERY
    assert writes() == due
    assert _stored(migrated, agent) == (now[0], "signed", now[0], now[0])


def test_a_call_authenticated_another_way_writes_the_last_use_at_once(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """A call authenticated the other way than the stored `last_used_via` is written at once
    (§10): a Bearer call a second after a signed one is stored, so an admin sees whom
    `signing: required` would lock out (§6.17). Of two calls that overlap either's may be
    the one stored
    (`test_of_two_overlapping_calls_within_the_minute_either_s_method_may_be_stored`)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    assert _get(make_client, agent, TASKS)().status_code == 200
    now[0] = first + timedelta(seconds=1)
    client = make_client()
    _, everything = _sent(migrated, lambda: client.get(TASKS, headers=bearer(agent)))
    assert _writes(everything) == ["UPDATE credential"]
    assert _stored(migrated, agent) == (now[0], "bearer", first, first)
    now[0] = first + timedelta(seconds=2)
    _, again = _sent(migrated, lambda: client.get(TASKS, headers=bearer(agent)))
    assert _writes(again) == []


def test_an_instance_seen_by_one_replica_is_written_by_none_within_the_minute(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """The stored times decide, not the process: a call that lands on another replica within
    the minute writes nothing either, and the first one past it writes once, whichever
    replica it reaches."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    one, other = make_client(), make_client()  # two apps on one database: two replicas

    def writes(client: Any) -> list[str]:
        _, everything = _sent(
            migrated, lambda: client.get(TASKS, headers=signed(agent, "GET", TASKS))
        )
        return sorted(w for w in _writes(everything) if w != "INSERT INTO request_nonce")

    assert len(writes(one)) == 3
    now[0] = first + timedelta(seconds=30)
    assert writes(other) == []
    now[0] = first + SEEN_EVERY
    assert len(writes(other)) == 3
    now[0] = first + SEEN_EVERY + timedelta(seconds=30)
    assert writes(one) == []


def _overlapping(
    monkeypatch: pytest.MonkeyPatch, agent: factory.Agent, read: Any, **written: Any
) -> None:
    """Another call of the same credential overlaps the next one: both read the credential
    while its stored last use was `read`, and the other one's write (`written`) commits
    before this call sends its own. Deterministic: the other call's write is made where this
    call has read its row and written nothing yet, right before `_present`."""
    from maity_hub.auth import caller as caller_module

    real = caller_module._present

    def other_call_first(conn: Any, caller: Any, attached: Any, renew: bool) -> Any:
        assert caller.credential_row.last_used_at == read  # the row both calls read
        conn.execute(
            update(t.credential).where(t.credential.c.id == agent.credential_id).values(**written)
        )
        return real(conn, caller, attached, renew)

    monkeypatch.setattr(caller_module, "_present", other_call_first)


def test_two_calls_that_overlap_when_the_last_use_is_due_write_it_once(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At the minute's boundary two calls both read a last use that is due. The first one's
    write commits; the second sends its update, which tests the stored row again and writes
    nothing, so the last use is written once in the minute (review A3227)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    assert _get(make_client, agent, TASKS)().status_code == 200
    now[0] = first + SEEN_EVERY
    other = now[0] - timedelta(milliseconds=5)  # the other call's clock, a moment earlier
    _overlapping(monkeypatch, agent, first, last_used_at=other, last_used_via="signed")
    before_route, _ = _sent(migrated, _get(make_client, agent, TASKS))
    # Two: the other call's, made by `_overlapping` on this connection, and this call's own,
    # sent because the row it read was due.
    assert _kinds(before_route).count("UPDATE credential") == 2
    assert _stored(migrated, agent)[:2] == (other, "signed")  # and matched nothing


def test_an_overlapping_call_authenticated_another_way_is_still_written_at_once(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stored `last_used_via` is tested in the update too. Where this signed call sends
    its update, here because the row it read was a minute old, a Bearer call's write a moment
    earlier does not make it match nothing: the stored method is another one, so this call's
    is written. Only there: a call whose read row was not due sends no update, and of two
    calls that overlap within the minute either's may be the one stored (§10; the test
    below)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    assert _get(make_client, agent, TASKS)().status_code == 200
    now[0] = first + SEEN_EVERY
    other = now[0] - timedelta(milliseconds=5)
    _overlapping(monkeypatch, agent, first, last_used_at=other, last_used_via="bearer")
    assert _get(make_client, agent, TASKS)().status_code == 200
    assert _stored(migrated, agent)[:2] == (now[0], "signed")


def test_of_two_overlapping_calls_within_the_minute_either_s_method_may_be_stored(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§10: "Of two calls that overlap, either's may be the one stored." A call decides from
    the credential row it read whether to send the last use's update (`_present`). Within the
    minute a signed call that read a fresh signed row sends none, though a Bearer call's use
    was stored before it settled: the stored method is the Bearer call's, one of the two, and
    not the later settler's. The mirror image likewise. Two calls in flight at once have no
    order outside the hub, and the next call authenticated the other way than the stored one
    is written at once, within the minute
    (`test_a_call_authenticated_another_way_writes_the_last_use_at_once`), so the stored
    method follows the calls again (the maintainer's decision, 2026-12-05;
    hub/context/auth.md)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    assert _get(make_client, agent, TASKS)().status_code == 200
    assert _stored(migrated, agent)[:2] == (first, "signed")
    # A signed call reads the fresh signed row; a Bearer call's use is stored before it settles.
    now[0] = first + timedelta(seconds=1)
    bearer_use = now[0] - timedelta(milliseconds=5)
    with monkeypatch.context() as overlap:
        _overlapping(overlap, agent, first, last_used_at=bearer_use, last_used_via="bearer")
        before_route, _ = _sent(migrated, _get(make_client, agent, TASKS))
    # One: the Bearer call's, made by `_overlapping` on this connection; none of this call's.
    assert _kinds(before_route).count("UPDATE credential") == 1
    assert _stored(migrated, agent)[:2] == (bearer_use, "bearer")
    # The mirror image: a Bearer call reads the fresh Bearer row, a signed call's use is stored.
    now[0] = first + timedelta(seconds=2)
    signed_use = now[0] - timedelta(milliseconds=5)
    client = make_client()
    with monkeypatch.context() as overlap:
        _overlapping(overlap, agent, bearer_use, last_used_at=signed_use, last_used_via="signed")
        before_route, _ = _sent(migrated, lambda: client.get(TASKS, headers=bearer(agent)))
    assert _kinds(before_route).count("UPDATE credential") == 1
    assert _stored(migrated, agent)[:2] == (signed_use, "signed")


def test_a_reseal_is_written_within_the_minute_and_by_one_of_two_overlapping_calls(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reseal on use (§2.2) rides in the last use's update: a plain row that verified is
    sealed by that call though its last use is a second old, and of two calls that both read
    the plain row the second finds it sealed and writes nothing."""
    from maity_hub.auth import verifiers
    from tests.test_sealed_verifiers import KEY

    def verifier() -> str:
        with migrated.connect() as conn:
            stored: str = conn.execute(select(t.credential.c.verifier)).scalar_one()
        return stored

    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    plain = verifier()
    assert _get(make_client, agent, TASKS)().status_code == 200  # no key: stays plain
    assert verifier() == plain
    sealing = make_client(secret_key=KEY, seal_verifiers=True)

    def call() -> Any:
        return sealing.get(TASKS, headers=signed(agent, "GET", TASKS))

    # Two calls overlap a second later: the other one has sealed the row and written its use.
    now[0] = first + timedelta(seconds=1)
    other = now[0] - timedelta(milliseconds=5)
    sealed = verifiers.resealed("credential", agent.credential_id, plain)
    assert sealed is not None and sealed != plain
    with monkeypatch.context() as overlap:
        _overlapping(
            overlap, agent, first, last_used_at=other, last_used_via="signed", verifier=sealed
        )
        before_route, _ = _sent(migrated, call)
    # Two: the other call's, made by `_overlapping`, and this call's own, sent because the row
    # it read was plain.
    assert _kinds(before_route).count("UPDATE credential") == 2
    assert (verifier(), *_stored(migrated, agent)[:2]) == (sealed, other, "signed")
    # Without an overlap: a plain row is sealed by the call that verified it, within the minute.
    with migrated.begin() as conn:
        conn.execute(update(t.credential).values(verifier=plain, last_used_at=first))
    now[0] = first + timedelta(seconds=2)
    assert call().status_code == 200
    assert verifier().startswith("s1:")
    assert _stored(migrated, agent)[:2] == (now[0], "signed")


# --- leases and the claims' session, where there is a claim -----------------------------------


def test_leases_are_renewed_on_every_call_that_holds_a_claim_and_only_there(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """§6.5: without a claim neither the limit's hold is read nor a card written; with one,
    every call renews it, within the minute too; the long-poll renews none (§2.4)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])

    def call(path: str = TASKS, query: str = "") -> tuple[list[str], list[str]]:
        return _sent(migrated, _get(make_client, agent, path, query))

    call()
    now[0] = first + timedelta(seconds=10)
    before_route, _ = call()
    assert "SELECT membership" not in _kinds(before_route)  # the hold of a limit (§6.12)
    assert "UPDATE card" not in _kinds(before_route)
    held = _claim(migrated, agent, lease_until=first)
    sibling = _claim(migrated, agent, claim_instance="zzzz", lease_until=first)
    now[0] = first + timedelta(seconds=20)
    before_route, _ = call()
    assert _kinds(before_route).count("UPDATE card") == 1
    assert _card(migrated, held).lease_until == now[0] + timedelta(seconds=7200)
    assert _card(migrated, sibling).lease_until == first  # another instance's (§6.5)
    renewed = now[0]
    now[0] = first + timedelta(seconds=30)
    before_route, _ = call(EVENTS, "wait=1")
    assert "UPDATE card" not in _kinds(before_route)
    assert _card(migrated, held).lease_until == renewed + timedelta(seconds=7200)
    now[0] = first + timedelta(seconds=40)
    call()
    assert _card(migrated, held).lease_until == now[0] + timedelta(seconds=7200)


def test_a_claim_handed_over_moves_to_the_session_on_the_very_next_call(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """A takeover, a cover and a replacement hand a card over with no session
    (`claim_session_id` null): the instance's next call moves it, a second after its last one
    and on the long-poll as well, and the call after that has nothing to move."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])

    def wait() -> tuple[list[str], list[str]]:
        return _sent(migrated, _get(make_client, agent, EVENTS, "wait=1"))

    wait()
    handed = _claim(migrated, agent, claim_session_id=None)
    elsewhere = _claim(migrated, agent, claim_session_id="ses-ended000000")
    now[0] = first + timedelta(seconds=1)
    before_route, _ = wait()
    assert _kinds(before_route).count("UPDATE card") == 1
    assert _card(migrated, handed).claim_session_id == agent.session_id
    assert _card(migrated, elsewhere).claim_session_id == agent.session_id
    now[0] = first + timedelta(seconds=2)
    before_route, _ = wait()
    assert "UPDATE card" not in _kinds(before_route)


# --- the claim columns, on the read that settles a call and on no other -----------------------


def _attachment_reads(sent: list[str]) -> list[bool]:
    """The reads of an instance's live attachments in `sent` (`caller.attachments`), each as
    whether it asks for the instance's claims: the two EXISTS over the cards, `holds` and
    `strays`."""
    reads = [s for s in sent if s.startswith("SELECT instance_attachment.membership_id")]
    for read in reads:  # both columns or neither, and no card without them
        assert (" AS holds" in read) == (" AS strays" in read) == ("FROM card" in read), read
    return [" AS holds" in read for read in reads]


def test_only_the_read_that_settles_a_call_asks_for_its_claims(
    agent: factory.Agent, migrated: Engine
) -> None:
    """`attachment_in` reads the attachment alone; with `claims`, for `deps._resolve`, also
    whether the instance holds a claim there and whether one strays from its session. A call
    cannot be settled on a row read without them: it is refused before anything is written
    (review A3228)."""
    from maity_hub.auth import caller as auth

    with migrated.connect() as conn:
        project_id = conn.execute(
            select(t.membership.c.project_id).where(t.membership.c.id == agent.membership_id)
        ).scalar_one()
    facts = _facts(agent, int(clock.now().timestamp()), agent.credential_id)
    sent: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(" ".join(statement.split()))

    with migrated.begin() as conn, statements.listening(migrated, heard):
        who = auth.authenticate(conn, facts)
        plain = auth.attachment_in(conn, who, project_id)
        settling = auth.attachment_in(conn, who, project_id, claims=True)
        every = auth.attachments(conn, agent.credential_id)
        assert plain is not None and settling is not None
        assert _attachment_reads(sent) == [False, True, False]
        del sent[:]
        for unsettled in ([plain], every):
            with pytest.raises(RuntimeError, match="read with their claims"):
                auth._present(conn, who, unsettled, True)
        with pytest.raises(RuntimeError, match="read with their claims"):
            auth.settle_in_project(conn, who, plain, facts, renew_leases=True)
        # Refused before the session's read and every write (the read's limit is read first).
        assert _writes(sent) == [] and "SELECT agent_session" not in _kinds(sent), sent
        settled = auth.settle_in_project(conn, who, settling, facts, renew_leases=True)
    assert not hasattr(plain, "holds") and not hasattr(plain, "strays")
    assert (settling.holds, settling.strays) == (False, False)
    assert plain._mapping == {k: v for k, v in settling._mapping.items() if k in plain._fields}
    assert settled.membership_id == agent.membership_id
    assert "UPDATE credential" in _writes(sent)  # the settled call wrote what was due


def test_a_call_reads_its_claims_once_where_it_is_settled(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """Through the whole call: a project route's attachment read carries the claim columns
    (it settles the call), and so does the one read of a call outside a project. The parts of
    `GET /bootstrap` find the project's attachment again, each in its own transaction, to
    refuse another project's or an isolated one: three reads, none of them with a subquery
    on the cards, which nobody there reads."""
    before_route, everything = _sent(migrated, _get(make_client, agent, TASKS))
    assert _attachment_reads(before_route) == [True] == _attachment_reads(everything)
    before_route, everything = _sent(migrated, _get(make_client, agent, f"{API}/me"))
    assert _attachment_reads(before_route) == [True]
    client = make_client()
    answered: list[Any] = []

    def bundle() -> Any:
        path = f"{API}/bootstrap?project=maintainer/maity"
        answered.append(client.get(path, headers=bearer(agent)))
        return answered[-1]

    before_route, everything = _sent(migrated, bundle)
    parts = answered[0].json()
    assert [parts[part]["status"] for part in ("me", "head", "project", "members")] == [200] * 4
    assert _attachment_reads(before_route) == [True]  # the bundle's one call, outside a project
    in_parts = _attachment_reads(everything)
    assert in_parts.count(True) == 1 and in_parts.count(False) >= 3, everything


# --- the readers of the last use ---------------------------------------------------------------


@pytest.mark.parametrize(("ago", "online"), [(121, 1), (180, 1), (181, 0)])
def test_an_instance_counts_as_online_up_to_a_minute_past_its_stored_last_use(
    agent: factory.Agent, migrated: Engine, ago: int, online: int
) -> None:
    """The stored `last_used_at` may be up to a minute older than the latest call (§2.4), so
    every count of instances online reads it a minute later, never early (§5.3): the instance
    view, the landing's counters and the operator's statistics."""
    moment = clock.now()
    clock.set_source(lambda: moment)
    stored = moment - timedelta(seconds=ago)
    with migrated.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(last_used_at=stored)
        )
        landing_stats.reset()
        assert landing_stats.compute(conn)["instances_online"] == online
        assert statistics._online(conn, moment) == online
    assert (instances.presence(stored, True, False) == "online") is bool(online)
    assert (ONLINE + SEEN_EVERY).total_seconds() == 180


# --- the nonce epoch, read with the credential (§2.2) -----------------------------------------


def _facts(agent: factory.Credentialed, timestamp: int, credential_id: str) -> RequestFacts:
    headers = signed(agent, "GET", f"{API}/me", timestamp=timestamp)
    headers["Authorization"] = f"Maity-HMAC {credential_id}"
    return RequestFacts(
        method="GET",
        raw_path=f"{API}/me".encode(),
        path=f"{API}/me",
        raw_query=b"",
        headers={name.lower(): value for name, value in headers.items()},
        cookies={},
        body=b"",
        origin=Origin("203.0.113.7", "https"),
        allow_plain_http=False,
    )


def test_the_epoch_is_read_with_the_credential_and_refuses_as_it_did(
    agent: factory.Agent, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the nonces are shared, a signed call reads since when they are known in the
    credential's own statement. What it refuses stays: a request signed before the epoch is
    `timestamp_skew`, for an unknown credential too (the skew comes first), and one signed
    after it goes on to its credential. Driven on every engine with `nonces.shared` set: the
    epoch's row and the read are the same SQL, only PostgreSQL uses them."""
    from maity_hub.auth import nonces

    monkeypatch.setattr(nonces, "shared", lambda _conn: True)
    moment = clock.now().replace(microsecond=0) + timedelta(hours=1)
    clock.set_source(lambda: moment)
    since = moment - timedelta(seconds=10)
    with migrated.begin() as conn:
        conn.execute(delete(t.nonce_epoch))
        conn.execute(insert(t.nonce_epoch).values(id=nonces.EPOCH_ID, since=since))
    before, after = int(since.timestamp()) - 1, int(since.timestamp())
    known = agent.credential_id

    def check(timestamp: int, credential_id: str) -> tuple[Any, list[str]]:
        return _judged(migrated, agent, timestamp, credential_id)

    assert check(after, known) == (known, ["SELECT credential"])
    assert check(before, known) == ("timestamp_skew", ["SELECT credential"])
    # An unknown credential's epoch is read on its own; the skew is refused before it is.
    alone = ["SELECT credential", "SELECT nonce_epoch"]
    assert check(before, UNKNOWN) == ("timestamp_skew", alone)
    assert check(after, UNKNOWN) == ("unauthenticated", alone)
    # An id the hub never issued is looked up nowhere, and still refused in that order.
    assert check(before, NEVER_ISSUED) == ("timestamp_skew", ["SELECT nonce_epoch"])
    assert check(after, NEVER_ISSUED) == ("unauthenticated", ["SELECT nonce_epoch"])
    assert check(before, RUNNER) == ("timestamp_skew", ["SELECT nonce_epoch"])


UNKNOWN = "crd-" + "z" * 12  # an id of the hub's form that names no credential
NEVER_ISSUED = "crd-!"  # no id the hub could have issued: refused without a lookup (§2.2)
RUNNER = "rcrd-" + "z" * 12  # a runner credential's form, unknown too


def _judged(
    engine: Engine, agent: factory.Credentialed, timestamp: int, credential_id: str
) -> tuple[Any, list[str]]:
    """What a signed call's first checks (`_signed_credential`: the headers, the window, the
    epoch, the credential) answer for `timestamp` and `credential_id`: the credential's id or
    the refusal's code, and every statement they sent, in order. Nothing is committed, as
    after a refusal."""
    from maity_hub.auth import caller

    sent: list[str] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        text = " ".join(statement.split())
        if text.upper().startswith(("SELECT", "INSERT", "UPDATE", "DELETE", "WITH")):
            sent.append(text)

    facts = _facts(agent, timestamp, credential_id)
    with engine.connect() as conn, statements.listening(engine, heard):
        try:
            found: Any = caller._signed_credential(conn, facts, credential_id)[1].id
        except ApiError as refused:
            found = refused.code
    return found, _kinds(sent)


@pytest.mark.parametrize("shared", [True, False])
def test_a_signed_call_outside_the_window_is_refused_before_any_statement(
    agent: factory.Agent, migrated: Engine, monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    """§2.2: `|Maity-Timestamp - server time| <= 300 s`, else `timestamp_skew`. The test
    needs the clock alone, so it comes before the credential and the epoch are read, where
    the nonces are shared and where the process keeps them: a call outside the window is
    refused as skew whoever it names (a known credential, an unknown one, an id never
    issued, a runner's) and whatever the epoch says, and sends no statement (review A3228).
    Inside the window the epoch and the credential decide, in that order, as before."""
    from maity_hub.auth import caller, nonces

    monkeypatch.setattr(nonces, "shared", lambda _conn: shared)
    moment = clock.now().replace(microsecond=0) + timedelta(hours=1)
    clock.set_source(lambda: moment)
    now = int(moment.timestamp())
    known = agent.credential_id

    def known_since(seconds_ago: int) -> None:
        since = moment - timedelta(seconds=seconds_ago)
        monkeypatch.setattr(caller, "PROCESS_STARTED", int(since.timestamp()))
        with migrated.begin() as conn:
            conn.execute(delete(t.nonce_epoch))
            conn.execute(insert(t.nonce_epoch).values(id=nonces.EPOCH_ID, since=since))

    def check(timestamp: int, credential_id: str) -> tuple[Any, list[str]]:
        return _judged(migrated, agent, timestamp, credential_id)

    # The nonces known for an hour, and then since ten seconds ago (a request can be both
    # outside the window and signed before they were known): outside the window, nothing.
    for seconds_ago in (3600, 10):
        known_since(seconds_ago)
        for outside in (now - 301, now + 301, now - 3600, 1):
            for credential_id in (known, UNKNOWN, NEVER_ISSUED, RUNNER):
                assert check(outside, credential_id) == ("timestamp_skew", []), (
                    seconds_ago,
                    outside,
                    credential_id,
                )
    # The window's two ends are inside it; the credential decides there.
    known_since(3600)
    for inside in (now - 300, now, now + 300):
        assert check(inside, known)[0] == known
        assert check(inside, UNKNOWN)[0] == "unauthenticated"
        assert check(inside, NEVER_ISSUED)[0] == "unauthenticated"
    # Inside the window and signed before the nonces were known: skew, before the credential.
    known_since(10)
    for credential_id in (known, UNKNOWN, NEVER_ISSUED, RUNNER):
        assert check(now - 11, credential_id)[0] == "timestamp_skew"
    assert check(now - 10, known)[0] == known
    assert check(now - 10, UNKNOWN)[0] == "unauthenticated"


def test_a_signed_call_outside_the_window_reaches_no_database_through_the_whole_call(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """The same through the app, on the engine the suite runs on: the answer is
    `timestamp_skew` with the server's time, for a known and an unknown credential alike,
    and neither the authentication nor anything after it sends a statement."""
    client = make_client()
    path = f"{API}/me"
    stale = int(clock.now().timestamp()) - 301
    for credential_id in (agent.credential_id, UNKNOWN):
        headers = signed(agent, "GET", path, timestamp=stale)
        headers["Authorization"] = f"Maity-HMAC {credential_id}"
        answered: list[Any] = []

        def call(headers: dict[str, str] = headers, answered: list[Any] = answered) -> Any:
            answered.append(client.get(path, headers=headers))
            return answered[-1]

        _, everything = _sent(migrated, call, 401)
        assert everything == [], credential_id
        assert answered[0].headers["Maity-Error"] == "timestamp_skew"
        assert "server_time" in answered[0].json()["error"]["details"]


def test_a_missing_epoch_is_set_by_the_database_and_the_call_is_judged_against_it(
    agent: factory.Agent, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No epoch row (the tables were emptied by a crash or a failover, or no signed request
    came yet): the credential's read finds none, so the call asks `nonces.epoch`, which sets
    it by the database's clock, and is judged against what that returns, for a known and an
    unknown credential, before either is told apart. A call outside the window is refused
    without asking; a stored epoch is never asked for again by a known credential's call.
    `nonces.epoch` itself is PostgreSQL's (`test_auth_agent`, the tests after a loss): here it
    is stood in for by one that sets the row to a moment the test chooses."""
    from maity_hub.auth import nonces

    monkeypatch.setattr(nonces, "shared", lambda _conn: True)
    moment = clock.now().replace(microsecond=0) + timedelta(hours=1)
    clock.set_source(lambda: moment)
    database_now = moment - timedelta(seconds=10)  # the database's clock, behind the replica's
    before, after = int(database_now.timestamp()) - 1, int(database_now.timestamp())
    asked: list[Any] = []

    def epoch(conn: Any) -> Any:
        stored = select(t.nonce_epoch.c.since).where(t.nonce_epoch.c.id == nonces.EPOCH_ID)
        asked.append(conn.execute(stored).scalar())
        if asked[-1] is None:
            conn.execute(insert(t.nonce_epoch).values(id=nonces.EPOCH_ID, since=database_now))
        return conn.execute(stored).scalar_one()

    monkeypatch.setattr(nonces, "epoch", epoch)

    def lost(timestamp: int, credential_id: str) -> Any:
        with migrated.begin() as conn:
            conn.execute(delete(t.nonce_epoch))
        del asked[:]
        return _judged(migrated, agent, timestamp, credential_id)[0]

    known = agent.credential_id
    for credential_id, goes_on_to in ((known, known), (UNKNOWN, "unauthenticated")):
        assert lost(after, credential_id) == goes_on_to
        assert asked == [None]  # asked once, and it found none: set in this transaction
        assert lost(before, credential_id) == "timestamp_skew"
        assert asked == [None]
    assert lost(after - 400, known) == "timestamp_skew" and asked == []  # outside the window
    with migrated.begin() as conn:
        conn.execute(insert(t.nonce_epoch).values(id=nonces.EPOCH_ID, since=database_now))
    assert _judged(migrated, agent, after, known) == (known, ["SELECT credential"])
    assert asked == []  # read with the credential
    assert _judged(migrated, agent, before, known)[0] == "timestamp_skew" and asked == []


def test_a_signed_call_before_the_shared_epoch_is_refused_for_an_unknown_credential_too(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """On PostgreSQL, through the whole call: the refusals keep their order, and a call past
    the epoch sends no statement for it."""
    if migrated.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB keep the nonce window in the process")
    with migrated.begin() as conn:
        since = conn.execute(select(t.nonce_epoch.c.since)).scalar_one()
    stale = int(since.timestamp()) - 1
    moment = since + timedelta(seconds=30)
    clock.set_source(lambda: moment)
    client = make_client()
    path = f"{API}/me"
    headers = signed(agent, "GET", path, timestamp=stale)
    assert client.get(path, headers=headers).headers["Maity-Error"] == "timestamp_skew"
    headers["Authorization"] = "Maity-HMAC crd-" + "z" * 12
    assert client.get(path, headers=headers).headers["Maity-Error"] == "timestamp_skew"
    before_route, _ = _sent(migrated, lambda: client.get(path, headers=signed(agent, "GET", path)))
    assert "SELECT nonce_epoch" not in _kinds(before_route), before_route
    assert _kinds(before_route).count("INSERT INTO request_nonce") == 1


# --- an events wait (tsk-j8fccggzb6ev) ----------------------------------------------------


def _head(make_client: ClientFactory, agent: factory.Agent) -> int:
    """A notice of the agent's own, so the wait below has a cursor to acknowledge (`after=N`,
    §8.3) and nothing that wakes it: what it caused itself never does (§8.2)."""
    client = make_client()
    body = json.dumps(
        {"kind": "message", "type": "notice", "to": agent.owner_id, "body": "head"}
    ).encode()
    headers = signed(agent, "POST", EVENTS, body=body)
    headers |= {"Content-Type": "application/json", "Idempotency-Key": "h" * 24}
    sent = client.post(EVENTS, content=body, headers=headers)
    assert sent.status_code == 201, sent.text
    seq: int = sent.json()["seq"]
    return seq


def _wait(make_client: ClientFactory, agent: factory.Agent, after: int) -> Any:
    """`GET …/events?after=N&wait=1`: a held wait that nothing wakes, answered at its end."""
    return _get(make_client, agent, EVENTS, f"after={after}&wait=1")


def test_an_events_wait_reads_the_session_only_in_its_authentication(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """The session's `supervisor` (§15.11) comes with the session row authentication reads
    (`_present`), so the wait's start sends no SELECT of `agent_session` of its own. Before, it
    read `supervisor` in a statement of its own on every wait."""
    call = _wait(make_client, agent, _head(make_client, agent))
    call()
    before_route, everything = _sent(migrated, call)
    assert _kinds(before_route).count("SELECT agent_session") == 1, before_route
    assert _kinds(everything).count("SELECT agent_session") == 1, everything


def test_an_events_wait_costs_a_bounded_number_of_statements(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """The whole held wait of an agent with nothing to read, within the minute of its last
    write, as `statements.count_statements` counts it (transaction control included). Measured
    on SQLite: 20 before the supervisor came with the session, 19 since, 18 since the call for
    events is written only when due (one more when it is). PostgreSQL adds the nonce's insert
    and the wait's announcement (`wakeups.opened`)."""
    if migrated.dialect.name != "sqlite":
        pytest.skip("the bound is SQLite's; PostgreSQL adds the nonce and the announcement")
    call = _wait(make_client, agent, _head(make_client, agent))
    call()
    assert statements.count_statements(migrated, call) <= 18
    _age_events_at(migrated, agent)
    assert statements.count_statements(migrated, call) <= 19


def _events_writes(sent: list[str]) -> int:
    """The updates of the session's call for events (`not_listening.called`)."""
    return sum(s.startswith("UPDATE agent_session SET events_at") for s in sent)


def _age_events_at(engine: Engine, agent: factory.Agent) -> Any:
    """The session's stored call for events, made one `SEEN_EVERY` and a second old: due."""
    aged = clock.now() - SEEN_EVERY - timedelta(seconds=1)
    with engine.begin() as conn:
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.id == agent.session_id)
            .values(events_at=aged)
        )
    return aged


def _events_at(engine: Engine, agent: factory.Agent) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.agent_session.c.events_at).where(t.agent_session.c.id == agent.session_id)
        ).scalar()


def test_a_call_for_events_is_written_only_when_the_stored_one_is_due(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """`events_at` at most once every `SEEN_EVERY` (§5.3, §2.4), decided from the session row
    authentication read: a wait and the head (`after=latest&wait=0`) within the minute of the
    stored call write nothing; one at least a minute after it writes it. Before, every call for
    events wrote it."""
    call = _wait(make_client, agent, _head(make_client, agent))
    head = _get(make_client, agent, EVENTS, "after=latest&wait=0")
    call()  # never written by the factory's session: due, and written
    stored = _events_at(migrated, agent)
    assert stored is not None
    for each in (call, head):
        _, everything = _sent(migrated, each)
        assert _events_writes(everything) == 0, everything
    assert _events_at(migrated, agent) == stored
    for each in (call, head):
        aged = _age_events_at(migrated, agent)
        _, everything = _sent(migrated, each)
        assert _events_writes(everything) == 1, everything
        assert _events_at(migrated, agent) > aged


def test_two_calls_for_events_that_overlap_when_it_is_due_write_it_once(
    agent: factory.Agent, migrated: Engine
) -> None:
    """Both read the same due row; the update tests the stored row again, so the second matches
    nothing, as the presence updates do."""
    from maity_hub import not_listening

    aged = _age_events_at(migrated, agent)
    with migrated.begin() as conn:
        not_listening.called(conn, agent.session_id, aged)
    first = _events_at(migrated, agent)
    moment = clock.now() + timedelta(seconds=1)
    clock.set_source(lambda: moment)
    with migrated.begin() as conn:
        not_listening.called(conn, agent.session_id, aged)  # read before the first wrote
    assert first > aged and _events_at(migrated, agent) == first
