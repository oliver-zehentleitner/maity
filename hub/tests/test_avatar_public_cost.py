"""docs/api.md §6.10: a public picture of an agent checks that one agent, and the picture's rows
are read once per owner (tsk-nstm4qq579wc)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import avatars, clock, public_pages, public_people
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import counts, listening
from tests.test_avatar_public import PUBLIC, digest
from tests.test_avatars import image, put_agent, put_human
from tests.test_public_project_views import World

HUB: Any = SimpleNamespace(public_pages=True)


@pytest.fixture(autouse=True)
def _fresh_changes() -> None:
    avatars.CHANGES.reset()


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, settings: Any) -> World:
    public_pages.configure(replace(settings, public_pages=True))
    return World(make_client, migrated)


class Reads:
    def __init__(self) -> None:
        self.sql: list[tuple[str, str]] = []

    def hear(self, _conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        if counts(statement):
            self.sql.append((" ".join(statement.split()), repr(parameters)))

    def picture_rows(self) -> list[str]:
        """The reads of `avatars._rows`: which stored pictures owners have."""
        prefix = "SELECT avatar_image.owner_id, avatar_image.source, avatar_image.etag"
        return [params for sql, params in self.sql if sql.startswith(prefix)]


def _get(world: World, url: str) -> tuple[Any, Reads]:
    reads = Reads()
    with listening(world.migrated, reads.hear):
        answer = world.anyone.get(f"{PUBLIC}/{digest(url)}")
    return answer, reads


def _url(agent: flow.Agent) -> str:
    return str(agent.get("/me").json()["member"]["avatar_url"])


@pytest.mark.parametrize("mode", ["public_projects", "all"])
def test_an_agents_public_picture_reads_only_that_agent(
    world: World, migrated: Engine, make_client: ClientFactory, mode: str
) -> None:
    assert world.owner.patch("/me", {"public_agents": mode}).status_code == 200
    url = put_agent(world.bot, image(size=(70, 70))).json()["avatar_url"]
    created = world.owner.post("/agents", {"handle": "alone", "display_name": "Alone"})
    assert created.status_code == 201, created.text
    hidden_url = str(created.json()["avatar_url"])

    first, before = _get(world, url)
    assert first.status_code == 200, first.text
    refused, before_refused = _get(world, hidden_url)
    assert refused.status_code == 404

    others: list[str] = [created.json()["id"]]
    for n in range(3):
        other = flow.agent(
            make_client,
            world.owner,
            agent={"handle": f"other-{n}", "display_name": f"Other {n}"},
        )
        others.append(other.id)
    with migrated.connect() as conn:
        owner = conn.execute(select(t.human).where(t.human.c.id == world.owner.id)).one()
        listed = {entry.agent.id for entry in public_people.listed_agents(conn, owner)}
    assert listed == {world.bot.id, *others[1:]}

    again, after = _get(world, url)
    assert again.status_code == 200 and again.content == first.content
    assert again.headers["etag"] == first.headers["etag"]
    assert len(after.picture_rows()) == 1, after.sql
    assert len(before.picture_rows()) == 1, before.sql
    assert len(after.sql) == len(before.sql), (before.sql, after.sql)
    for sql, params in after.sql:
        assert not any(other in params for other in others), (sql, params)
        assert "agent_session" not in sql, (sql, params)

    again_refused, after_refused = _get(world, hidden_url)
    assert again_refused.status_code == 404
    assert len(after_refused.sql) == len(before_refused.sql), (
        before_refused.sql,
        after_refused.sql,
    )
    for sql, params in after_refused.sql:
        assert not any(other in params for other in others[1:]), (sql, params)


@pytest.mark.parametrize("kind", ["person", "shared"])
def test_a_public_picture_reads_each_owners_picture_rows_once(
    world: World, migrated: Engine, kind: str
) -> None:
    assert world.owner.patch("/me", {"public_profile": True}).status_code == 200
    url = put_human(world.owner, "/me/avatar", image(size=(90, 90))).json()["avatar_url"]
    stored = world.owner.client.get(url)
    assert stored.status_code == 200
    expected_owners = 1
    if kind == "shared":
        # The same bytes under an agent (agt- sorts before hum-) that is not public: the person
        # after it answers.
        shared = put_agent(world.bot, image(size=(90, 90))).json()["avatar_url"]
        assert digest(shared) == digest(url)
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == world.bot.id)
                .values(active=None, removed_at=clock.now())
            )
        expected_owners = 2

    got, reads = _get(world, url)
    assert got.status_code == 200, got.text
    assert got.content == stored.content
    assert got.headers["etag"] == f'"{digest(url)}"'
    assert len(reads.picture_rows()) == expected_owners, reads.sql

    # The member's own read still finds the picture itself.
    with migrated.connect() as conn:
        found = avatars.stored(conn, world.owner.id)
    assert found == (stored.content, f'"{digest(url)}"', "uploaded")


def _hold(conn: Connection, target: str, reporter: str) -> str:
    report_id = f"rpt-{target[-12:]}"
    conn.execute(
        insert(t.abuse_report).values(
            id=report_id,
            reporter=reporter,
            account_id=reporter,
            target_type="profile",
            target_id=target,
            reason="spam",
            status="resolved",
            action="hide",
            created_at=clock.now(),
        )
    )
    conn.execute(
        insert(t.moderation_hold).values(
            report_id=report_id,
            target_type="profile",
            target_id=target,
            action="hide",
            at=clock.now(),
        )
    )
    return report_id


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "agent_held",
        "owner_held",
        "owner_suspended",
        "owner_deleted",
        "agent_deleted",
        "isolated",
        "inactive",
        "project_private",
    ],
)
@pytest.mark.parametrize("mode", ["public_projects", "all"])
def test_an_agents_public_picture_keeps_the_listing_rule(
    world: World, migrated: Engine, make_client: ClientFactory, mode: str, change: str
) -> None:
    bot = world.bot.id
    url = _url(world.bot)
    other = flow.agent(
        make_client, world.owner, agent={"handle": "another", "display_name": "Another"}
    ).id
    owner_id = world.owner.id
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == owner_id).values(public_agents=mode))
        member = update(t.membership).where(t.membership.c.agent_id == bot)
        profile = update(t.agent_profile).where(t.agent_profile.c.id == bot)
        human = update(t.human).where(t.human.c.id == owner_id)
        if change == "agent_held":
            _hold(conn, bot, world.anna.id)
        elif change == "owner_held":
            _hold(conn, owner_id, world.anna.id)
        elif change == "owner_suspended":
            conn.execute(human.values(suspended_at=clock.now(), suspended_report="rpt-x"))
        elif change == "owner_deleted":
            conn.execute(human.values(deleted_at=clock.now()))
        elif change == "agent_deleted":
            conn.execute(profile.values(deleted_at=clock.now(), live=None))
        elif change == "isolated":
            conn.execute(member.values(isolated_since=clock.now()))
        elif change == "inactive":
            conn.execute(member.values(active=None, removed_at=clock.now()))
        elif change == "project_private":
            conn.execute(
                update(t.project)
                .where(t.project.c.id == world.project_id)
                .values(public_page="off")
            )

    expected = change == "none" or (mode == "all" and change in ("isolated", "project_private"))
    got, reads = _get(world, url)
    assert got.status_code == (200 if expected else 404), got.text
    with migrated.connect() as conn:
        owner = conn.execute(select(t.human).where(t.human.c.id == owner_id)).one()
        listed = [entry.agent.id for entry in public_people.listed_agents(conn, owner)]
        assert (bot in listed) == expected
        assert avatars.is_public(conn, HUB, bot) == expected
    if expected:
        assert len(reads.picture_rows()) == 1, reads.sql
    else:
        # A refused picture never reads the image's bytes.
        assert not any(sql.startswith("SELECT avatar_image.data") for sql, _ in reads.sql)
    # The other agent of the same owner is none of this request's reads.
    for sql, params in reads.sql:
        assert other not in params, (sql, params)


@pytest.mark.parametrize("change", ["delete", "replace"])
def test_a_picture_deleted_or_replaced_after_its_row_was_read_is_not_served(
    world: World, migrated: Engine, change: str
) -> None:
    owner_id = world.owner.id
    url = put_human(world.owner, "/me/avatar", image(size=(90, 90))).json()["avatar_url"]
    original = world.owner.client.get(url).content
    tag = f'"{digest(url)}"'

    reads = Reads()
    with migrated.connect() as conn:
        picture = avatars._rows(conn, [owner_id])[owner_id]
        assert avatars.stored(conn, owner_id, picture) == (original, tag, "uploaded")
        if migrated.dialect.name == "sqlite":
            # SQLite lets no other connection write while this one reads.
            conn.rollback()
        # On a database server the writer commits while the reader's transaction stays open
        # (READ COMMITTED).
        with migrated.begin() as writer:
            if change == "delete":
                avatars.remove_upload(writer, owner_id)
            else:
                avatars.store_upload(writer, owner_id, b"replacement picture")
        with listening(migrated, reads.hear):
            found = avatars.stored(conn, owner_id, picture)
    assert found is None
    data_reads = [sql for sql, _ in reads.sql if sql.startswith("SELECT")]
    assert len(data_reads) == 1, reads.sql

    # Without a reused row, the picture that applies now is read.
    with migrated.connect() as conn:
        current = avatars._rows(conn, [owner_id]).get(owner_id)
        expected: tuple[bytes, str, str] | None = None
        if current is not None:
            data = conn.execute(
                select(t.avatar_image.c.data).where(
                    t.avatar_image.c.owner_id == owner_id,
                    t.avatar_image.c.source == current.source,
                )
            ).scalar_one()
            expected = (bytes(data), current.etag, current.source)
            assert current.etag != tag
        assert avatars.stored(conn, owner_id) == expected
        if change == "replace":
            assert expected is not None and expected[0] == b"replacement picture"
