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

from maity_hub import clock, instances, landing_stats, statistics
from maity_hub import tables as t
from maity_hub.auth.caller import Caller, RequestFacts
from maity_hub.errors import ApiError
from maity_hub.net import Origin
from maity_hub.seen import ONLINE, SEEN_EVERY
from tests import factory, statements
from tests.conftest import ClientFactory
from tests.test_auth_agent import bearer, signed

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
            found.append(" ".join(words[: 3 if words[0].upper() == "INSERT" else 2]))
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


@pytest.fixture(autouse=True)
def _no_nonce_sweep_in_a_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Where the database keeps the nonces, every `SWEEP_EVERY`th claim of the process also
    deletes the expired ones (`nonces.first_use`). The process's count comes from whatever
    tests ran before, so each test here starts it at zero: no test of this file claims that
    many, and a list of a call's writes never holds that delete by chance."""
    from maity_hub.auth import nonces

    monkeypatch.setattr(nonces, "_claims", [0])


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
    """`last_used_via` is the latest call's (§6.17): a Bearer call a second after a signed one
    is stored, so an admin sees whom `signing: required` would lock out."""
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
    assert "UPDATE credential" in _kinds(before_route)  # sent: the row it read was due
    assert _stored(migrated, agent)[:2] == (other, "signed")  # and matched nothing


def test_an_overlapping_call_authenticated_another_way_is_still_written_at_once(
    make_client: ClientFactory,
    agent: factory.Agent,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stored `last_used_via` is tested in the update too: after a Bearer call's write a
    moment earlier, this signed call's is written, as it is without an overlap (§6.17)."""
    first = clock.now() + timedelta(hours=1)
    now = [first]
    clock.set_source(lambda: now[0])
    assert _get(make_client, agent, TASKS)().status_code == 200
    now[0] = first + SEEN_EVERY
    other = now[0] - timedelta(milliseconds=5)
    _overlapping(monkeypatch, agent, first, last_used_at=other, last_used_via="bearer")
    assert _get(make_client, agent, TASKS)().status_code == 200
    assert _stored(migrated, agent)[:2] == (now[0], "signed")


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
    assert "UPDATE credential" in _kinds(before_route)  # sent: the row it read was plain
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
    from maity_hub.auth import caller, nonces

    monkeypatch.setattr(nonces, "shared", lambda _conn: True)
    moment = clock.now().replace(microsecond=0) + timedelta(hours=1)
    clock.set_source(lambda: moment)
    since = moment - timedelta(seconds=10)
    with migrated.begin() as conn:
        conn.execute(delete(t.nonce_epoch))
        conn.execute(insert(t.nonce_epoch).values(id=nonces.EPOCH_ID, since=since))
    before, after = int(since.timestamp()) - 1, int(since.timestamp())
    unknown = "crd-" + "z" * 12

    def check(timestamp: int, credential_id: str) -> tuple[Any, list[str]]:
        sent: list[str] = []
        facts = _facts(agent, timestamp, credential_id)
        with (
            migrated.connect() as conn,
            statements.listening(
                migrated, lambda _c, _cursor, statement, *_: sent.append(statement)
            ),
        ):
            try:
                found: Any = caller._signed_credential(conn, facts, credential_id)[1].id
            except ApiError as refused:
                found = refused.code
        return found, _kinds([" ".join(s.split()) for s in sent if s.startswith("SELECT")])

    assert check(after, agent.credential_id) == (agent.credential_id, ["SELECT credential"])
    assert check(before, agent.credential_id) == ("timestamp_skew", ["SELECT credential"])
    assert check(before, unknown)[0] == "timestamp_skew"
    assert check(after, unknown)[0] == "unauthenticated"
    # Outside the window either way, whatever the epoch says.
    assert check(after - 400, agent.credential_id)[0] == "timestamp_skew"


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
