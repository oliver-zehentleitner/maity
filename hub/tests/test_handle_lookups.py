"""Every handle lookup that maps stored ids to handles goes through `principals.handles_of`
(tsk-fed9tb4w4gjh), or `handles.of*` for one id (tsk-ee3z4rakddq9), and each shows the same
handle it showed with its own query: the stored handle of the row, for a live member, a human
who left the project, a deleted account and a deleted agent profile alike (their rows stay,
§2.9, §6.3), and nothing for an id that names no row. Where the caller keeps an order
(`policy.own_agents`), it is the stored order."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import NoResultFound

from maity_hub import (
    chat_access,
    claim_requests,
    clock,
    handles,
    invitations,
    limit_overrides,
    outsiders,
    policy,
    principals,
)
from maity_hub import tables as t
from maity_hub.ids import new_id
from maity_hub.jourfixe import rounds
from maity_hub.project_views import confirmed_by_of
from maity_hub.routes import requests as request_routes
from tests import factory


class World(SimpleNamespace):
    live: str  # a member's human id
    left: str  # a human whose membership ended
    deleted: str  # a deleted account
    agent: str  # a deleted agent profile
    members: dict[str, int]  # principal id → membership id
    handles: dict[str, str]  # principal id → handle, read straight from its row


@pytest.fixture
def world(migrated: Engine) -> World:
    project_id = factory.project(migrated, "lookups")
    live = factory.human(migrated, "lookup-live")
    left = factory.human(migrated, "lookup-left")
    deleted = factory.human(migrated, "lookup-deleted")
    members = {
        live: factory.membership(migrated, project_id, "owner", human_id=live),
        left: factory.membership(migrated, project_id, "member", human_id=left),
        deleted: factory.membership(migrated, project_id, "member", human_id=deleted),
    }
    stored = factory.agent(migrated, project_id, live, "coder")
    members[stored.agent_id] = stored.membership_id
    now = clock.now()
    m = t.membership.c
    with migrated.begin() as conn:
        gone = [members[left], members[deleted], stored.membership_id]
        conn.execute(update(t.membership).where(m.id.in_(gone)).values(active=None))
        conn.execute(update(t.human).where(t.human.c.id == deleted).values(deleted_at=now))
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == stored.agent_id)
            .values(handle="lookup-agent", deleted_at=now, live=None)
        )
        handles = dict(conn.execute(select(t.human.c.id, t.human.c.handle)).all())
        handles.update(
            dict(conn.execute(select(t.agent_profile.c.id, t.agent_profile.c.handle)).all())
        )
    return World(
        live=live, left=left, deleted=deleted, agent=stored.agent_id, members=members,
        handles=handles,
    )  # fmt: skip


def _everyone(world: World) -> list[str]:
    return [world.live, world.left, world.deleted, world.agent]


def test_a_claim_decider_is_named_by_its_handle(migrated: Engine, world: World) -> None:
    with migrated.connect() as conn:
        for principal in _everyone(world):
            shown = claim_requests._handle_of(conn, world.members[principal])
            assert shown == world.handles[principal], principal


def test_an_outsider_is_named_by_its_handle(migrated: Engine, world: World) -> None:
    with migrated.connect() as conn:
        for human_id in (world.live, world.left, world.deleted):
            assert outsiders._handle(conn, human_id) == world.handles[human_id]


def test_own_agents_shows_the_handles_in_the_stored_order(migrated: Engine, world: World) -> None:
    stored = [world.deleted, "hum-nobody", world.live, world.left]
    with migrated.connect() as conn:
        shown = policy.own_agents_shown(conn, {policy.OWNERS_OF: stored})
    assert shown == {
        policy.OWNERS_OF: [world.handles[world.deleted], world.handles[world.live],
                           world.handles[world.left]],
    }  # fmt: skip


def test_a_limit_override_names_its_setter(migrated: Engine, world: World) -> None:
    rows: dict[str, Any] = {
        "a": SimpleNamespace(updated_by=world.live),
        "b": SimpleNamespace(updated_by=world.deleted),
        "c": SimpleNamespace(updated_by=None),
        "d": SimpleNamespace(updated_by="hum-nobody"),
    }
    with migrated.connect() as conn:
        handles = limit_overrides._handles(conn, rows)
    assert handles == {w: world.handles[w] for w in (world.live, world.deleted)}


def test_an_invitation_by_handle_shows_the_current_handle(migrated: Engine, world: World) -> None:
    rows = [
        SimpleNamespace(id="inv-1", invitee_id=world.live),
        SimpleNamespace(id="inv-2", invitee_id=world.deleted),
        SimpleNamespace(id="inv-3", invitee_id=None),
        SimpleNamespace(id="inv-4", invitee_id="hum-nobody"),
    ]
    with migrated.connect() as conn:
        assert invitations.handles_now(conn, rows) == {
            "inv-1": world.handles[world.live],
            "inv-2": world.handles[world.deleted],
        }


def test_a_jour_fixe_round_names_each_member(migrated: Engine, world: World) -> None:
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.membership).where(t.membership.c.id.in_(world.members.values()))
        ).all()
        who = rounds._who(conn, list(rows))
    for principal in _everyone(world):
        entry = who[world.members[principal]]
        assert entry["member_id"] == principal
        assert entry["kind"] == ("agent" if principal.startswith("agt-") else "human")
        assert entry["handle"] == world.handles[principal], principal


def test_a_confirmed_repository_names_the_confirming_human(migrated: Engine, world: World) -> None:
    projects = [
        SimpleNamespace(
            id="p1", repository_owner_confirmed=True, repository_confirmed_by=world.live
        ),
        SimpleNamespace(
            id="p2", repository_owner_confirmed=True, repository_confirmed_by=world.deleted
        ),
        SimpleNamespace(
            id="p3", repository_owner_confirmed=False, repository_confirmed_by=world.left
        ),
        SimpleNamespace(id="p4", repository_owner_confirmed=True, repository_confirmed_by=None),
        SimpleNamespace(
            id="p5", repository_owner_confirmed=True, repository_confirmed_by="hum-nobody"
        ),
    ]
    with migrated.connect() as conn:
        assert confirmed_by_of(conn, projects) == {
            "p1": {"id": world.live, "handle": world.handles[world.live]},
            "p2": {"id": world.deleted, "handle": world.handles[world.deleted]},
            "p3": None,
            "p4": None,
            "p5": None,
        }


def test_a_request_s_asker_is_named_by_its_handle(migrated: Engine, world: World) -> None:
    rows = [
        SimpleNamespace(id="r-agent", asked_by=world.members[world.agent], asked_by_human=None),
        SimpleNamespace(id="r-left", asked_by=world.members[world.left], asked_by_human=None),
        SimpleNamespace(id="r-inviter", asked_by=None, asked_by_human=world.deleted),
        SimpleNamespace(id="r-live-inviter", asked_by=None, asked_by_human=world.live),
        SimpleNamespace(id="r-nobody", asked_by=None, asked_by_human="hum-nobody"),
    ]
    with migrated.connect() as conn:
        assert request_routes._asker_handles(conn, rows) == {
            "r-agent": world.handles[world.agent],
            "r-left": world.handles[world.left],
            "r-inviter": world.handles[world.deleted],
            "r-live-inviter": world.handles[world.live],
            "r-nobody": "",
        }


def test_one_principal_s_handle_is_its_stored_handle(migrated: Engine, world: World) -> None:
    """`handles.of*` (tsk-ee3z4rakddq9) show the row's stored handle for a live human, one who
    left, a deleted account and a deleted agent profile alike, as the copies they replace did,
    and agree with `principals.handles_of` on a mixed batch."""
    with migrated.connect() as conn:
        rows = {
            r.id: r
            for r in conn.execute(
                select(t.membership).where(t.membership.c.id.in_(world.members.values()))
            )
        }
        for principal in _everyone(world):
            stored = world.handles[principal]
            assert handles.of(conn, principal) == stored, principal
            assert handles.named(conn, principal) == (stored or principal), principal
            assert handles.of_member(conn, rows[world.members[principal]]) == stored, principal
            if principal.startswith("agt-"):
                assert handles.of_agent(conn, principal) == stored
                assert handles.of_agent_required(conn, principal) == stored
            else:
                assert handles.of_human(conn, principal) == stored
                assert handles.of_human_required(conn, principal) == stored
        assert principals.handles_of(conn, _everyone(world)) == {
            p: handles.of(conn, p) for p in _everyone(world)
        }


def test_an_unknown_id_has_no_handle_and_the_required_form_raises(migrated: Engine) -> None:
    """None where the copies with `.scalar()` gave None; `NoResultFound` where the copies with
    `.scalar_one()` raised it."""
    with migrated.connect() as conn:
        assert handles.of(conn, "hum-nobody") is None
        assert handles.of(conn, "agt-nobody") is None
        # A text a human reads falls back to the member id rather than failing.
        assert handles.named(conn, "hum-nobody") == "hum-nobody"
        assert handles.named(conn, "agt-nobody") == "agt-nobody"
        assert handles.of_human(conn, "hum-nobody") is None
        assert handles.of_agent(conn, "agt-nobody") is None
        nobody = SimpleNamespace(agent_id=None, human_id="hum-nobody")
        assert handles.of_member(conn, nobody) is None
        with pytest.raises(NoResultFound):
            handles.of_human_required(conn, "hum-nobody")
        with pytest.raises(NoResultFound):
            handles.of_agent_required(conn, "agt-nobody")


def test_one_principal_s_handle_is_one_statement_and_a_batch_one_per_table(
    migrated: Engine, world: World
) -> None:
    """Each single lookup sends the one SELECT of the copy it replaces, on the table of its
    kind; a mixed batch sends one statement per table, not one per id."""
    from tests.statements import counts, listening

    def sent(call: Any) -> list[str]:
        seen: list[str] = []
        with listening(migrated, lambda c, cursor, statement, *_: seen.append(statement)):
            call()
        return [" ".join(s.split()) for s in seen if counts(s)]

    with migrated.connect() as conn:
        conn.execute(select(1))  # the transaction's BEGIN, before the counting starts
        human, agent = world.live, world.agent
        for call, table in (
            (lambda: handles.of(conn, human), "human"),
            (lambda: handles.of(conn, agent), "agent_profile"),
            (lambda: handles.of_human(conn, human), "human"),
            (lambda: handles.of_human_required(conn, human), "human"),
            (lambda: handles.of_agent(conn, agent), "agent_profile"),
            (lambda: handles.of_agent_required(conn, agent), "agent_profile"),
        ):
            statements = sent(call)
            assert len(statements) == 1, statements
            statement = statements[0]
            assert statement.startswith(
                f"SELECT {table}.handle FROM {table} WHERE {table}.id ="
            ), statement
        batch = sent(lambda: principals.handles_of(conn, _everyone(world)))
        assert len(batch) == 2, batch


@pytest.mark.parametrize(("humans", "statements"), [(500, 1), (501, 2)])
def test_a_chat_access_listing_reads_the_handles_in_batches_of_500(
    migrated: Engine, humans: int, statements: int
) -> None:
    """The chat access listing (`chat_access.render`) names each human by `principals.handles_of`:
    up to `chunks.CHUNK` (500) distinct humans in one statement on the human table, as its own
    query did; above that one statement per 500 ids, on purpose, to keep each IN list far below
    the bound-parameter limits. The handles shown are those one statement over every id reads."""
    from tests.statements import counts, listening

    ids = [new_id("human") for _ in range(humans)]
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(
            insert(t.human),
            [
                {"id": i, "handle": f"batch-{n}", "display_name": f"Batch {n}",
                 "password_hash": "x", "created_at": now}
                for n, i in enumerate(ids)
            ],
        )  # fmt: skip
    rows = [
        SimpleNamespace(
            id=f"cha-{n}", kind=chat_access.DENY, owner_id=None, subject_human_id=i,
            subject_agent_id=None, project_id=None, agents_all=False, by="someone", since=now,
        )  # fmt: skip
        for n, i in enumerate(ids)
    ]
    seen: list[str] = []
    with migrated.connect() as conn:
        conn.execute(select(1))  # the transaction's BEGIN, before the listening starts
        with listening(migrated, lambda c, cursor, statement, *_: seen.append(statement)):
            shown = chat_access.render(conn, rows)
        one = select(t.human.c.id, t.human.c.handle).where(t.human.c.id.in_(ids))
        before = {row.id: row.handle for row in conn.execute(one)}
    on_humans = [s for s in seen if counts(s) and " FROM human WHERE " in " ".join(s.split())]
    assert len(on_humans) == statements, on_humans
    assert len(before) == humans
    assert {v["human_id"]: v["handle"] for v in shown} == before


def test_the_second_factor_reads_the_handle_with_the_statement_and_the_error_of_before(
    migrated: Engine, world: World
) -> None:
    """The second factor's notices and reset mails name the account by
    `handles.of_human_required`. Its statement is the one `second_factor._handle` sent, the
    expression below compiled for this database, with the same parameter; a deleted account
    still shows its stored handle; an id with no row raises `NoResultFound`, as `.scalar_one()`
    on that expression does."""
    from tests.statements import counts, listening

    def before(human_id: str) -> Any:
        return select(t.human.c.handle).where(t.human.c.id == human_id)

    heard: list[tuple[str, list[Any]]] = []

    def hear(conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        if counts(statement):
            values = parameters.values() if isinstance(parameters, dict) else parameters
            heard.append((statement, list(values)))

    with migrated.connect() as conn:
        conn.execute(select(1))  # the transaction's BEGIN, before the listening starts
        with listening(migrated, hear):
            shown = handles.of_human_required(conn, world.live)
        assert heard == [(str(before(world.live).compile(dialect=migrated.dialect)), [world.live])]
        assert shown == conn.execute(before(world.live)).scalar_one() == world.handles[world.live]
        assert handles.of_human_required(conn, world.deleted) == world.handles[world.deleted]
        with pytest.raises(NoResultFound):
            conn.execute(before("hum-nobody")).scalar_one()
        with pytest.raises(NoResultFound):
            handles.of_human_required(conn, "hum-nobody")


def test_the_second_factor_s_handle_statement_is_the_same_on_every_engine() -> None:
    """The statement `handles.of_human_required` builds compiles, for SQLite, PostgreSQL and
    MariaDB alike, to the SQL and the parameters of `second_factor._handle`'s expression."""
    from sqlalchemy.dialects import mysql, postgresql, sqlite

    built: list[Any] = []

    class Found:
        def scalar_one(self) -> str:
            return "someone"

    class Recording:
        def execute(self, statement: Any) -> Found:
            built.append(statement)
            return Found()

    assert handles.of_human_required(Recording(), "hum-x") == "someone"  # type: ignore[arg-type]
    before = select(t.human.c.handle).where(t.human.c.id == "hum-x")
    dialects = (sqlite.dialect(), postgresql.dialect(), mysql.dialect())  # type: ignore[no-untyped-call]
    for dialect in dialects:
        old, new = before.compile(dialect=dialect), built[0].compile(dialect=dialect)
        assert (str(new), new.params) == (str(old), old.params), dialect.name


def test_the_lookups_send_no_more_statements_than_their_own_queries_did(
    migrated: Engine, world: World
) -> None:
    """One statement per kind of id (human, agent profile), as each copy's own query sent; a
    lookup with no id sends none (the repository confirmation's empty `IN` sent one before).
    Counted with `tests/statements.py` on an open connection, so no check-out ping counts."""
    from tests.statements import count_statements

    unconfirmed = [SimpleNamespace(id="p", repository_owner_confirmed=False,
                                   repository_confirmed_by=None)]  # fmt: skip
    confirmed = [SimpleNamespace(id="p", repository_owner_confirmed=True,
                                 repository_confirmed_by=world.live)]  # fmt: skip
    asked = [
        SimpleNamespace(id="r1", asked_by=world.members[world.agent], asked_by_human=None),
        SimpleNamespace(id="r2", asked_by=None, asked_by_human=world.live),
    ]
    with migrated.connect() as conn:
        rows = list(
            conn.execute(
                select(t.membership).where(t.membership.c.id.in_(world.members.values()))
            ).all()
        )
        calls = {
            "claim decider (its membership, then the handle)": (
                lambda: claim_requests._handle_of(conn, world.members[world.agent]),
                2,
            ),
            "outsider": (lambda: outsiders._handle(conn, world.live), 1),
            "own_agents": (
                lambda: policy.own_agents_shown(conn, {policy.OWNERS_OF: [world.live]}),
                1,
            ),
            "limit override setters": (
                lambda: limit_overrides._handles(
                    conn, {"a": SimpleNamespace(updated_by=world.live)}
                ),
                1,
            ),
            "invitation handles": (
                lambda: invitations.handles_now(
                    conn, [SimpleNamespace(id="i", invitee_id=world.live)]
                ),
                1,
            ),
            "jour fixe members (humans, agents)": (lambda: rounds._who(conn, rows), 2),
            "confirmed repository": (lambda: confirmed_by_of(conn, confirmed), 1),
            "no confirmed repository": (lambda: confirmed_by_of(conn, unconfirmed), 0),
            "askers (two membership joins, the inviters)": (
                lambda: request_routes._asker_handles(conn, asked),
                3,
            ),
        }
        sent = {name: count_statements(migrated, call) for name, (call, _) in calls.items()}
    assert sent == {name: most for name, (_, most) in calls.items()}
