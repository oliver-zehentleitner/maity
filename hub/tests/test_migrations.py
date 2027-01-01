from __future__ import annotations

import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, Insert

from maity_hub.db import (
    create_revision,
    current_revision,
    downgrade,
    head_revision,
    migrate,
    revision_id,
)


@pytest.mark.wheel
def test_migrate_reaches_head_and_is_idempotent(engine: Engine) -> None:
    assert current_revision(engine) is None
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)


@pytest.mark.wheel
def test_every_migration_downgrades(engine: Engine) -> None:
    migrate(engine)
    downgrade(engine)
    assert current_revision(engine) is None


def test_sqlite_keeps_foreign_keys_on_after_a_migration(engine: Engine) -> None:
    """Migrations switch SQLite's foreign keys off to rebuild tables; the pooled
    connection must come back with them on, or the hub would stop enforcing them."""
    if engine.dialect.name != "sqlite":
        return
    migrate(engine)
    downgrade(engine, "0002")  # a downgrade rebuilds referenced tables
    migrate(engine)
    for _ in range(3):  # whichever pooled connection comes next
        with engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_sqlite_keeps_the_event_seq_autoincrement_through_every_migration(engine: Engine) -> None:
    """A migration that rebuilds `event` on SQLite must keep AUTOINCREMENT, or a seq
    freed by a delete could be handed out again (0002, docs/api.md §8)."""
    if engine.dialect.name != "sqlite":
        return

    def ddl() -> str:
        with engine.connect() as conn:
            sql: str = conn.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'event'"
            ).scalar_one()
        return sql

    migrate(engine)
    assert "AUTOINCREMENT" in ddl()
    downgrade(engine, "0002")
    assert "AUTOINCREMENT" in ddl()


def test_create_revision_names_the_migration_by_time_and_slug(
    engine: Engine, tmp_path: Path
) -> None:
    """A new revision's id cannot collide with a parallel branch's: the UTC second and the
    slug, cut to the 32 characters of `alembic_version`; `tools/rechain.py` chains it."""
    from datetime import UTC, datetime

    migrations = tmp_path / "migrations"
    shutil.copytree(Path(str(files("maity_hub") / "migrations")), migrations)
    head = head_revision(engine)
    assert head is not None
    now = datetime(2026, 10, 30, 10, 25, 12, tzinfo=UTC)
    created = create_revision(engine, "Add the tasks!", migrations, now=now)
    assert created.name == "20261030102512_add_the_tasks.py"
    assert 'revision: str = "20261030102512_add_the_tasks"' in created.read_text()
    assert f'down_revision: str | None = "{head}"' in created.read_text()
    assert revision_id("x" * 80, now) == "20261030102512_" + "x" * 17
    assert len(revision_id("x" * 80, now)) == 32


def test_every_revision_id_fits_the_version_column() -> None:
    """`alembic_version.version_num` is 32 characters on PostgreSQL, which SQLite and MariaDB do
    not enforce: a longer id passes everywhere but there, and fails every test's setup."""
    import re

    pattern = re.compile(r'^(?:revision|down_revision)(?:: str(?: \| None)?)? = "([^"]+)"$', re.M)
    too_long = [
        (path.name, found)
        for path in Path(str(files("maity_hub") / "migrations" / "versions")).glob("*.py")
        for found in pattern.findall(path.read_text())
        if len(found) > 32
    ]
    assert not too_long, f"revision ids over 32 characters: {too_long}"


def test_the_profile_delete_downgrade_restores_one_handle_per_owner(engine: Engine) -> None:
    """0032 down: deleted profiles whose handle a live one took get their id appended, so
    the old `(owner_id, handle)` key holds again and is enforced."""
    from datetime import UTC, datetime

    import pytest
    from sqlalchemy import insert
    from sqlalchemy.exc import IntegrityError

    from maity_hub import tables as t

    migrate(engine)
    now = datetime(2026, 10, 23, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            insert(t.human).values(
                id="hum-o", handle="o", display_name="O", password_hash="x", created_at=now
            )
        )
        for n, deleted in (("1", now), ("2", now), ("3", None)):
            conn.execute(
                insert(t.agent_profile).values(
                    id=f"agt-{n}", owner_id="hum-o", handle="same", display_name="Same",
                    created_at=now, deleted_at=deleted, live=None if deleted else True,
                )
            )  # fmt: skip
    downgrade(engine, "0020")
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("SELECT id, handle FROM agent_profile ORDER BY id").all()
    assert [tuple(r) for r in rows] == [
        ("agt-1", "same~agt-1"),
        ("agt-2", "same~agt-2"),
        ("agt-3", "same"),
    ]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO agent_profile (id, owner_id, handle, display_name, created_at) "
            "VALUES ('agt-4', 'hum-o', 'same', 'Same', '2026-10-23 00:00:00')"
        )


def _before(engine: Engine, revision: str) -> str:
    """The revision `revision` builds on, read from the chain: it is re-chained whenever
    a migration lands before it."""
    from alembic.script import ScriptDirectory

    from maity_hub.db import alembic_config

    down = ScriptDirectory.from_config(alembic_config(engine)).get_revision(revision).down_revision
    assert isinstance(down, str)
    return down


def _before_namespace(engine: Engine) -> str:
    """The revision 0060 builds on. Read from the chain, not written down: 0060 is
    re-chained whenever a migration lands before it."""
    from alembic.script import ScriptDirectory

    from maity_hub.db import alembic_config

    down = ScriptDirectory.from_config(alembic_config(engine)).get_revision("0060").down_revision
    assert isinstance(down, str)
    return down


def _namespace_rows(engine: Engine) -> dict[str, str]:
    """Humans a, b and c, and a project `shop` whose first owner (a) left: just before the
    namespace, without its owner column; returns the ids. Only 0060 is undone, so a run
    that stops in 0060 ends on the same revision on every database (MySQL and MariaDB
    commit each revision's DDL as it goes, SQLite and PostgreSQL roll back the run)."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    ids = {h: factory.human(engine, h) for h in ("a", "b", "c")}
    ids["shop"] = factory.project(engine, "shop", owner_id=ids["a"])
    start = datetime(2026, 10, 1, tzinfo=UTC)
    with engine.begin() as conn:
        for n, (who, active) in enumerate((("a", None), ("b", True), ("c", True))):
            conn.execute(
                insert_membership(ids["shop"], ids[who], start + timedelta(days=n), active)
            )
    downgrade(engine, _before_namespace(engine))
    with engine.begin() as conn:  # a limit as the old schema stored it: slugs
        conn.execute(update(t.human).where(t.human.c.id == ids["b"]).values(
            limit_show_reason_in=["shop", "gone"]))  # fmt: skip
    return ids


def insert_membership(project_id: str, human_id: str, joined: object, active: object) -> Insert:
    from sqlalchemy import insert

    from maity_hub import tables as t

    return insert(t.membership).values(
        project_id=project_id, human_id=human_id, trust="owner", role="coder",
        role_base="coder", areas=["/"], capabilities=[], joined_at=joined, active=active,
        joined_seq=0,  # at head (since 20261112190000), before the downgrade
    )  # fmt: skip


def test_the_namespace_owner_is_the_oldest_active_owner(engine: Engine) -> None:
    """0060: the creator left, so the next oldest active owner holds the namespace; a
    limit's `show_reason_in` names full names."""
    from sqlalchemy import select

    from maity_hub import tables as t

    ids = _namespace_rows(engine)
    migrate(engine)
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == ids["shop"])).one()
        shown = conn.execute(
            select(t.human.c.limit_show_reason_in).where(t.human.c.id == ids["b"])
        ).scalar()
    assert project.owner_id == ids["b"]
    assert shown == ["b/shop"]


def test_the_namespace_migration_stops_on_a_project_without_an_active_human_owner(
    engine: Engine,
) -> None:
    import pytest
    from sqlalchemy import update

    from maity_hub import tables as t

    _namespace_rows(engine)
    with engine.begin() as conn:
        conn.execute(update(t.membership).values(active=None))
    with pytest.raises(Exception, match="no human with an active owner membership in: shop"):
        migrate(engine)
    # 0060 checks before it changes anything, so a stop leaves no half schema.
    assert current_revision(engine) == _before_namespace(engine)


def test_trust_and_role_maps_every_stored_role_and_token_both_ways(engine: Engine) -> None:
    """0067 (§2.3, #419): memberships, invitations, joins and the stored tokens, written
    in the new model, go down to the single role and come back."""
    from datetime import timedelta

    from sqlalchemy import insert, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    now = clock.now()
    project = factory.project(
        engine, "split", settings={"onboarding": {"check_in_with": "trust:admin"}}
    )
    owner = factory.human(engine, "boss")
    owner_row = factory.membership(engine, project, "owner", human_id=owner)
    # An owner whose role is not coder stays an owner on the way down.
    designer = factory.membership(
        engine, project, "designer", trust="owner", human_id=factory.human(engine, "maker")
    )
    seats = {
        "admin": ("admin", "coder"),
        "proxy": ("admin", "proxy"),
        "reviewer": ("member", "reviewer"),
        "coder": ("member", "coder"),
        "tester": ("member", "tester"),
        "guest": ("guest", "reviewer"),
    }
    agents = {
        name: factory.agent(engine, project, owner, role, trust=trust)
        for name, (trust, role) in seats.items()
    }
    with engine.begin() as conn:
        conn.execute(
            t.project.update()
            .where(t.project.c.id == project)
            .values(contract_arbiter="trust:admin", coordinator="trust:admin")
        )
        conn.execute(
            t.membership.update()
            .where(t.membership.c.id == agents["coder"].membership_id)
            .values(
                availability_policy={
                    "on_unavailable": "substitute",
                    "substitutes": ["trust:admin", "role:reviewer", "role:coder"],
                    "grace_minutes": 15,
                }
            )
        )
        conn.execute(
            insert(t.event).values(
                project_id=project, kind="message", at=now, payload={}, redacted=False,
                audience=["trust:owner", "trust:admin", "role:coder", "role:reviewer", "all"],
            )
        )  # fmt: skip
        conn.execute(
            insert(t.request).values(
                id="req-split", project_id=project, title="Which?", options=[],
                priority="normal", to_kind="role", to_role="trust:admin",
                asked_by=agents["coder"].membership_id, while_open="wait", status="open",
                created_at=now, forwarding=[{"to": "trust:admin"}],
                proposal={"kind": "member_change", "action": "patch",
                          "values": {"trust": "guest", "role": "coder",
                                     "availability_policy": {"substitutes": ["trust:admin"]}}},
                **{"class": "decision"},
            )
        )  # fmt: skip
        for n, values in enumerate(({"role": "tester"}, {"trust": "member"})):
            conn.execute(
                insert(t.request).values(
                    id=f"req-half-{n}", project_id=project, title="Change", options=[],
                    priority="normal", to_kind="owner", asked_by=agents["admin"].membership_id,
                    while_open="wait", status="open", created_at=now, **{"class": "consent"},
                    proposal={"kind": "member_change", "action": "patch",
                              "membership_id": agents["reviewer"].membership_id,
                              "values": values},
                )
            )  # fmt: skip
        conn.execute(
            insert(t.invitation).values(
                id="inv-split", project_id=project, trust="admin", role="coder",
                token_hash="a" * 64, created_by=owner, created_at=now,
                expires_at=now + timedelta(days=1),
            )
        )  # fmt: skip
    card = factory.card(engine, project, owner_row, contract={"arbiter": "trust:admin"})

    downgrade(engine, _before(engine, "0067"))
    with engine.connect() as conn:
        old: dict[int, str] = {
            r[0]: r[1] for r in conn.exec_driver_sql("SELECT id, role FROM membership")
        }
        assert old[owner_row] == old[designer] == "owner"
        proposal = conn.execute(
            select(t.request.c.proposal).where(t.request.c.id == "req-split")
        ).scalar()
        assert proposal is not None
        assert proposal["values"]["availability_policy"] == {"substitutes": ["role:" + "admin"]}
        # Fail closed: an open member_change consent is withdrawn, never applied in the
        # single role with a trust × role value.
        statuses = dict(
            conn.execute(
                select(t.request.c.id, t.request.c.status).where(
                    t.request.c.id.in_(["req-split", "req-half-0", "req-half-1"])
                )
            ).all()
        )
        assert set(statuses.values()) == {"withdrawn"}
        # Fail closed: the guest is removed and its credential revoked, never a member.
        guest = conn.execute(
            select(t.membership.c.active).where(t.membership.c.id == agents["guest"].membership_id)
        ).scalar()
        assert guest is None
        revoked = conn.execute(
            select(t.credential.c.revoked_at).where(
                t.credential.c.id == agents["guest"].credential_id
            )
        ).scalar()
        assert revoked is not None
        expected = {
            "admin": "admin", "proxy": "proxy", "reviewer": "reviewer", "coder": "member",
            "tester": "member", "guest": "member",
        }  # fmt: skip
        for name, role in expected.items():
            assert old[agents[name].membership_id] == role
        assert conn.exec_driver_sql("SELECT role FROM invitation").scalar() == "admin"
        row = conn.execute(select(t.project.c.contract_arbiter, t.project.c.coordinator)).one()
        assert tuple(row) == ("role:" + "admin", "role:" + "admin")  # the old tokens
        audience = conn.execute(select(t.event.c.audience).where(t.event.c.kind == "message"))
        assert audience.scalar() == [
            "role:" + "owner",
            "role:" + "admin",
            "role:" + "member",
            "role:reviewer",
            "all",
        ]
        request = conn.exec_driver_sql(
            "SELECT to_role FROM request WHERE id = 'req-split'"
        ).scalar()
        assert request == "admin"

    migrate(engine)
    with engine.connect() as conn:
        rows = conn.execute(select(t.membership.c.id, t.membership.c.trust, t.membership.c.role))
        back = {r.id: (r.trust, r.role) for r in rows}
        assert back[owner_row] == back[designer] == ("owner", "coder")
        proposal = conn.execute(
            select(t.request.c.proposal).where(t.request.c.id == "req-split")
        ).scalar()
        # Withdrawn on the way down, the consent keeps its values as they were.
        assert proposal is not None and proposal["values"] == {
            "trust": "guest",
            "role": "coder",
            "availability_policy": {"substitutes": ["trust:admin"]},
        }
        for name in ("admin", "proxy", "reviewer", "coder"):
            assert back[agents[name].membership_id] == seats[name]
        # What the single role could not hold comes back as a member coder.
        assert back[agents["tester"].membership_id] == ("member", "coder")
        assert back[agents["guest"].membership_id] == ("member", "coder")
        row = conn.execute(select(t.project)).one()
        assert (row.contract_arbiter, row.coordinator) == ("trust:admin", "trust:admin")
        assert row.settings["onboarding"]["check_in_with"] == "trust:admin"
        cover = conn.execute(
            select(t.membership.c.availability_policy).where(
                t.membership.c.id == agents["coder"].membership_id
            )
        ).scalar()
        assert cover is not None and cover["substitutes"] == [
            "trust:admin",
            "role:reviewer",
            "role:coder",
        ]
        audience = conn.execute(select(t.event.c.audience).where(t.event.c.kind == "message"))
        assert audience.scalar() == [
            "trust:owner",
            "trust:admin",
            "role:coder",
            "role:reviewer",
            "all",
        ]
        request = conn.execute(
            select(t.request.c.to_role, t.request.c.forwarding).where(t.request.c.id == "req-split")
        ).one()
        assert (request.to_role, request.forwarding) == ("trust:admin", [{"to": "trust:admin"}])
        invitation = conn.execute(select(t.invitation.c.trust, t.invitation.c.role)).one()
        assert tuple(invitation) == ("admin", "coder")
        contract = conn.execute(select(t.card.c.contract).where(t.card.c.id == card)).scalar()
        assert contract == {"arbiter": "trust:admin"}


def test_a_placement_profile_splits_its_role() -> None:
    """0067 on a placement's `new_profile`, a JSON column the hub reads at the pickup."""
    import importlib.util

    path = files("maity_hub") / "migrations" / "versions" / "0067_trust_and_role.py"
    spec = importlib.util.spec_from_file_location("m0067", str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    up = module._profile_up({"display_name": "X", "role": "admin", "areas": []})
    assert up == {"display_name": "X", "trust": "admin", "role": "coder", "areas": []}
    assert module._profile_down(up) == {"display_name": "X", "role": "admin", "areas": []}
    assert module._profile_up(None) is None


def test_settings_stored_for_removed_notification_kinds_are_deleted(engine: Engine) -> None:
    """0084 (§18.4): the kinds removed on 2026-10-26 leave `browser.kinds`,
    `browser.content` and `email.kinds`; the four that exist, and a row with nothing to
    delete, stay as they were."""
    from sqlalchemy import insert, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    migrate(engine, _before(engine, "0084"))
    old = {
        "browser": {
            "enabled": True,
            "kinds": {"card": True, "chat": False},
            "content": {"chat": True, "agent": True},
        },
        "email": {
            "kinds": {"ticker": {"mode": "off"}, "inbox": {"mode": "daily"}},
            "language": "de",
        },
    }
    clean = {"email": {"kinds": {"security": {"mode": "off"}}}}
    owners = {"old": factory.human(engine, "old"), "clean": factory.human(engine, "clean")}
    with engine.begin() as conn:
        for name, stored in (("old", old), ("clean", clean)):
            conn.execute(
                insert(t.notification_settings).values(
                    human_id=owners[name],
                    preferences=stored,
                    address_status="none",
                    epoch=0,
                    hard_failures=0,
                    updated_at=clock.now(),
                )
            )
    migrate(engine)
    with engine.connect() as conn:
        rows = dict(
            conn.execute(
                select(t.notification_settings.c.human_id, t.notification_settings.c.preferences)
            ).all()
        )
    assert rows[owners["old"]] == {
        "browser": {"enabled": True, "kinds": {"chat": False}, "content": {"chat": True}},
        "email": {"kinds": {"inbox": {"mode": "daily"}}, "language": "de"},
    }
    assert rows[owners["clean"]] == clean


def test_the_old_landing_body_is_carried_into_the_first_section_page(engine: Engine) -> None:
    """0090 (§16.7): the title, call to action and Markdown of the one-body landing become
    the `en` page, a `hero` and a `text` section; a landing that held nothing stays off,
    and going back restores the old columns from that page."""
    import sqlalchemy as sa

    migrate(engine, _before(engine, "0090"))
    old = sa.table(
        "instance_landing",
        sa.column("id", sa.String),
        sa.column("enabled", sa.Boolean),
        sa.column("title", sa.String),
        sa.column("markdown", sa.Text),
        sa.column("cta", sa.JSON),
        sa.column("updated_at", sa.DateTime),
        sa.column("updated_by", sa.String),
    )
    from maity_hub import clock

    cta = {"label": "Sign in", "href": "/login"}
    with engine.begin() as conn:
        conn.execute(
            sa.insert(old).values(
                id="landing",
                enabled=True,
                title="Bring your agent",
                markdown="# Hi",
                cta=cta,
                updated_at=clock.now(),
                updated_by=None,
            )
        )
    migrate(engine)
    new = sa.table(
        "instance_landing",
        sa.column("enabled", sa.Boolean),
        sa.column("default_language", sa.String),
        sa.column("pages", sa.JSON),
        sa.column("footer", sa.JSON),
    )
    with engine.connect() as conn:
        row = conn.execute(sa.select(new)).one()
    assert (row.enabled, row.default_language, row.footer) == (True, "en", None)
    assert row.pages == {
        "en": {
            "title": "Bring your agent",
            "description": "",
            "sections": [
                {
                    "type": "hero",
                    "enabled": True,
                    "title": "Bring your agent",
                    "cta_primary": cta,
                },
                {"type": "text", "enabled": True, "markdown": "# Hi"},
            ],
        }
    }
    downgrade(engine, _before(engine, "0090"))
    with engine.connect() as conn:
        back = conn.execute(sa.select(old.c.enabled, old.c.title, old.c.markdown, old.c.cta)).one()
    assert tuple(back) == (True, "Bring your agent", "# Hi", cta)


def test_a_landing_that_held_nothing_stays_off_and_empty(engine: Engine) -> None:
    import sqlalchemy as sa

    migrate(engine)
    with engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from instance_landing")).scalar() == 0
        assert conn.execute(sa.text("select count(*) from legal_page")).scalar() == 0


@pytest.mark.parametrize(
    ("title", "markdown", "cta", "kinds", "page_title"),
    [
        ("Hello", "Body", None, ["text"], "Hello"),  # a title alone is the page's title
        (None, "Body", {"label": "Go", "href": "/login"}, ["text"], "Maity"),  # no title: no hero
        ("Hello", None, {"label": "Go", "href": "/login"}, ["hero"], "Hello"),
        ("Hello", "Body", {"label": "Go", "href": "/login"}, ["hero", "text"], "Hello"),
        (None, "Body", None, ["text"], "Maity"),
    ],
)
def test_a_carried_landing_passes_the_checks_of_the_setting(
    engine: Engine,
    title: str | None,
    markdown: str | None,
    cta: dict[str, str] | None,
    kinds: list[str],
    page_title: str,
) -> None:
    """0090 must never make a hero the setting itself would refuse: a hero needs a title and
    a call to action, and the old schema allowed either to be null (§16.7)."""
    import sqlalchemy as sa

    from maity_hub import clock, landing

    migrate(engine, _before(engine, "0090"))
    old = sa.table(
        "instance_landing",
        sa.column("id", sa.String),
        sa.column("enabled", sa.Boolean),
        sa.column("title", sa.String),
        sa.column("markdown", sa.Text),
        sa.column("cta", sa.JSON),
        sa.column("updated_at", sa.DateTime),
        sa.column("updated_by", sa.String),
    )
    with engine.begin() as conn:
        conn.execute(
            sa.insert(old).values(
                id="landing",
                enabled=True,
                title=title,
                markdown=markdown,
                cta=cta,
                updated_at=clock.now(),
                updated_by=None,
            )
        )
    migrate(engine)
    new = sa.table(
        "instance_landing", sa.column("pages", sa.JSON), sa.column("enabled", sa.Boolean)
    )
    with engine.connect() as conn:
        row = conn.execute(sa.select(new)).one()
    page = row.pages["en"]
    assert page["title"] == page_title and [s["type"] for s in page["sections"]] == kinds
    current = {
        "enabled": False,
        "default_language": "en",
        "pages": {},
        "footer": {"operator": None, "social": []},
        "variants": {},
        "campaigns": [],
    }
    checked = landing.check({"enabled": True, "pages": row.pages}, current)
    assert checked["pages"] == row.pages  # the editor can write it back unchanged


def test_the_states_before_2026_10_27_are_mapped_once(engine: Engine) -> None:
    """0094 (§6.1): `freeze` and `fixes-only` become `review`, `accepted` becomes `archived`,
    `build` and `archived` stay; downgrading maps `review` back to `freeze`."""
    from sqlalchemy import select

    from maity_hub import tables as t
    from tests import factory

    migrate(engine, _before(engine, "0094"))
    old = ("build", "freeze", "fixes-only", "accepted", "archived")
    ids = {state: factory.project(engine, f"p-{state}", state=state) for state in old}

    def states() -> dict[str, str]:
        with engine.connect() as conn:
            return dict(conn.execute(select(t.project.c.id, t.project.c.state)).all())

    migrate(engine)
    assert states() == {
        ids["build"]: "build",
        ids["freeze"]: "review",
        ids["fixes-only"]: "review",
        ids["accepted"]: "archived",
        ids["archived"]: "archived",
    }
    downgrade(engine, _before(engine, "0094"))
    assert states()[ids["freeze"]] == "freeze" and states()[ids["accepted"]] == "archived"


def test_the_org_alias_downgrade_drops_what_the_old_check_cannot_hold(engine: Engine) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import insert, text

    from maity_hub import tables as t

    migrate(engine)
    now = datetime(2026, 11, 1, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            insert(t.human).values(
                id="hum-o", handle="o", display_name="O", password_hash="x", created_at=now
            )
        )
        conn.execute(
            insert(t.org).values(id="org-o", handle="new", display_name="O", created_at=now)
        )
        for values in ({"org_id": "org-o", "handle": "old"}, {"human_id": "hum-o", "handle": "p"}):
            conn.execute(insert(t.handle_alias).values(**values, scope="human", created_at=now))
    downgrade(engine, _before(engine, "20261101050000_org_alias"))
    with engine.connect() as conn:
        left = conn.execute(text("SELECT handle FROM handle_alias")).scalars().all()
    assert left == ["p"]


def test_a_project_with_a_found_release_tag_is_released_by_0097(engine: Engine) -> None:
    """0097 (§6.1): `released_at` from the earliest found tag of a release; a missing tag,
    a tag of no release and a project without either stay `null`."""
    from datetime import UTC, datetime

    from sqlalchemy import insert, select

    from maity_hub import tables as t
    from tests import factory

    migrate(engine, _before(engine, "0097"))
    ids = {name: factory.project(engine, name) for name in ("two", "missing", "other", "none")}
    early, late = datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 20, tzinfo=UTC)
    tags = [
        ("two", "0.1.0", "v0.1.0", True, late),
        ("two", "0.2.0", "v0.2.0", True, early),
        ("missing", "0.1.0", "v0.1.0", False, early),
        ("other", "0.1.0", "v9.0.0", True, early),
    ]
    maker = factory.human(engine, "maker")
    members = {name: factory.membership(engine, ids[name], human_id=maker) for name in ids}
    for name, version, _ref, _found, _at in tags:
        factory.card(
            engine, ids[name], members[name], kind="release", title=version,
            release_version=version,
        )  # fmt: skip
    with engine.begin() as conn:
        for name, _version, ref, found, at in tags:
            conn.execute(
                insert(t.forge_observation).values(
                    project_id=ids[name], kind="tag", ref=ref, observed_at=at,
                    data={"name": ref, "sha": None, "found": found},
                )
            )  # fmt: skip
    migrate(engine)
    with engine.connect() as conn:
        released = dict(conn.execute(select(t.project.c.id, t.project.c.released_at)).all())
    assert released[ids["two"]] == early
    assert released[ids["missing"]] is None and released[ids["other"]] is None
    assert released[ids["none"]] is None


def test_cards_are_written_in_the_one_shape_the_code_reads(engine: Engine) -> None:
    """0101: a reported card without `reported_instances` gets the instance of its report,
    a contract without a place gets the default place; nothing else is touched."""
    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    human_id = factory.human(engine, "a")
    project_id = factory.project(engine, "shop", owner_id=human_id)
    membership_id = factory.membership(engine, project_id, "owner", human_id=human_id)
    report = {"reported_by": "agt-x", "reported_instance": "ab12"}
    old_report = factory.card(engine, project_id, membership_id, report=report)
    new_report = factory.card(
        engine,
        project_id,
        membership_id,
        report=report,
        reported_instances=[{"member_id": "agt-y", "instance": "cd34"}],
    )
    unreported = factory.card(engine, project_id, membership_id)
    bare = {"arbiter": "trust:admin", "state": "proposed", "watchers": []}
    old_contract = factory.card(engine, project_id, membership_id, kind="contract", contract=bare)
    placed = {**bare, "path": "docs/other.md", "section": "2.1"}
    new_contract = factory.card(engine, project_id, membership_id, kind="contract", contract=placed)
    downgrade(engine, "0100")
    with engine.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == old_report).values(reported_instances=None)
        )
    migrate(engine)
    with engine.connect() as conn:
        found = {
            r.id: r for r in conn.execute(select(t.card).where(t.card.c.project_id == project_id))
        }
    assert found[old_report].reported_instances == [{"member_id": "agt-x", "instance": "ab12"}]
    assert found[new_report].reported_instances == [{"member_id": "agt-y", "instance": "cd34"}]
    assert found[unreported].reported_instances is None
    assert found[old_contract].contract == {**bare, "path": "docs/api.md", "section": None}
    assert found[new_contract].contract == placed


def test_an_older_setup_gets_the_ci_and_dashboard_options_as_not_chosen(engine: Engine) -> None:
    """0107: a project's `setup` from before `keep_the_why_ci`, `keep_the_why_dashboard`
    and `dashboard_path` gets them as `false`, `false` and `null` (nothing was chosen);
    a project without `setup` keeps `null`; the downgrade takes the three keys away."""
    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    old = {"keep_the_why_init": True, "keep_the_why_badge": False, "maity_badge": True}
    with_cards = factory.project(engine, "cards")
    without = factory.project(engine, "plain")
    none = factory.project(engine, "none")
    downgrade(engine, "0102")
    with engine.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == with_cards)
            .values(setup={**old, "cards": ["tsk-1"]})
        )
        conn.execute(
            update(t.project).where(t.project.c.id == without).values(setup={**old, "cards": None})
        )
        conn.execute(update(t.project).where(t.project.c.id == none).values(setup=None))
    migrate(engine, "0107")
    added = {"keep_the_why_ci": False, "keep_the_why_dashboard": False, "dashboard_path": None}
    with engine.connect() as conn:
        found = dict(conn.execute(select(t.project.c.id, t.project.c.setup)).all())
    assert found[with_cards] == {**old, **added, "cards": ["tsk-1"]}
    assert found[without] == {**old, **added, "cards": None}
    assert found[none] is None
    downgrade(engine, "0102")
    with engine.connect() as conn:
        found = dict(conn.execute(select(t.project.c.id, t.project.c.setup)).all())
    assert found[with_cards] == {**old, "cards": ["tsk-1"]}
    assert found[none] is None


def test_a_project_without_setup_gets_nothing_chosen_and_rounds_lose_their_mode(
    engine: Engine,
) -> None:
    """20261101060000: a null `setup` becomes every option off and no cards, a chosen one
    stays, the column refuses null; `mode` goes and the downgrade brings it back as `chat`."""
    from sqlalchemy import inspect, select, update
    from sqlalchemy.exc import IntegrityError

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    empty = factory.project(engine, "empty")
    chosen = factory.project(engine, "chosen")
    setup = {"keep_the_why_init": True, "cards": ["tsk-1"]}
    migrate_to = _before(engine, "20261101060000_setup_round_mode")
    downgrade(engine, migrate_to)
    columns = {c["name"]: c for c in inspect(engine).get_columns("jour_fixe_round")}
    assert columns["mode"]["nullable"] is False
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == empty).values(setup=None))
        conn.execute(update(t.project).where(t.project.c.id == chosen).values(setup=setup))
    migrate(engine)
    with engine.connect() as conn:
        found = dict(conn.execute(select(t.project.c.id, t.project.c.setup)).all())
    assert found[empty] == {
        "keep_the_why_init": False,
        "keep_the_why_badge": False,
        "keep_the_why_ci": False,
        "keep_the_why_dashboard": False,
        "dashboard_path": None,
        "maity_badge": False,
        "cards": [],
    }
    assert found[chosen] == setup
    assert "mode" not in {c["name"] for c in inspect(engine).get_columns("jour_fixe_round")}
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == empty).values(setup=None))


def test_project_roles_give_every_membership_its_base_and_go_back_to_it(engine: Engine) -> None:
    """0112: every membership so far holds a built-in role and gets it as `role_base`; the
    downgrade turns a project role into its base wherever it is named."""
    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    human = factory.human(engine, "a")
    project_id = factory.project(engine, "shop", owner_id=human)
    downgrade(engine, _before(engine, "0112"))
    reviewer = factory.membership(
        engine, project_id, role="reviewer", human_id=factory.human(engine, "b")
    )
    migrate(engine)
    with engine.connect() as conn:
        bases = dict(conn.execute(select(t.membership.c.id, t.membership.c.role_base)).all())
    assert bases[reviewer] == "reviewer"
    assert set(bases.values()) <= {"coder", "reviewer"}
    with engine.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(
                roles=[
                    {
                        "name": "legal",
                        "base": "reviewer",
                        "description": "",
                        "guide": "",
                        "guide_by": None,
                    }
                ]
            )
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == reviewer)
            .values(role="legal", role_base="reviewer")
        )
    downgrade(engine, _before(engine, "0112"))
    with engine.connect() as conn:
        role = conn.execute(
            select(t.membership.c.role).where(t.membership.c.id == reviewer)
        ).scalar_one()
    assert role == "reviewer"


def test_a_human_with_the_meat_proxy_switch_on_gets_both_parts_by_0103(engine: Engine) -> None:
    """0103 (§5.2): `meat_proxy` true becomes both parts true, false both false; downgrading
    makes the switch the or of the parts."""
    from sqlalchemy import text

    from tests import factory

    migrate(engine, _before(engine, "0103"))
    on, off = factory.human(engine, "on"), factory.human(engine, "off")
    with engine.begin() as conn:
        conn.execute(text("UPDATE human SET meat_proxy = :v WHERE id = :id"), {"v": True, "id": on})

    def parts() -> dict[str, tuple[bool, bool]]:
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT id, meat_proxy_lead, meat_proxy_hands FROM human")
            ).all()
        return {r[0]: (bool(r[1]), bool(r[2])) for r in rows}

    migrate(engine)
    assert parts()[on] == (True, True) and parts()[off] == (False, False)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE human SET meat_proxy_hands = :v WHERE id = :id"), {"v": False, "id": on}
        )
    downgrade(engine, _before(engine, "0103"))
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, meat_proxy FROM human")).all()
    switch = {r[0]: bool(r[1]) for r in rows}
    assert switch[on] is True and switch[off] is False


def test_the_single_schedule_becomes_one_series_with_its_rounds_and_grants(
    engine: Engine,
) -> None:
    """20261031190604 (§20.1, "From the single schedule"): a project with `policy.jour_fixe` gets
    one series, `circle: all`, topic "How we work", its schedule, its rounds and `created_by`
    the human of the last change; the admin agents get the right, at once when their owner set
    the policy, else pending; a project with rounds but no policy gets a disabled series; one
    `jour_fixe_series_changed` and one rules bump each. The downgrade puts the schedule back."""
    from datetime import UTC, datetime

    import sqlalchemy as sa
    from sqlalchemy import text

    from maity_hub import tables as t
    from maity_hub.types import JSON_VALUE
    from tests import factory

    revision = "20261031190604_jour_fixe_series"
    migrate(engine, _before(engine, revision))
    scheduled = factory.project(engine, "scheduled")
    by_hand = factory.project(engine, "byhand")
    with engine.connect() as conn:
        setter = conn.execute(text("SELECT id FROM human WHERE handle = 'maintainer'")).scalar_one()
    other = factory.human(engine, "otter")
    factory.membership(engine, scheduled, "owner", human_id=setter)
    factory.membership(engine, scheduled, "owner", human_id=other)
    own = factory.agent(
        engine, scheduled, setter, "admin", trust="admin", with_session=False, picture=False
    )
    foreign = factory.agent(
        engine, scheduled, other, "admin", trust="admin", with_session=False, picture=False
    )
    policy = {
        "enabled": True,
        "recurrence": {"freq": "daily"},
        "time": "10:00",
        "timezone": "UTC",
        "moderator": "admin_agent",
        "answer_window_minutes": 90,
        "step_window_minutes": 120,
        "report_window_hours": 12,
    }
    now = datetime.now(UTC)
    project = sa.table("project", sa.column("id"), sa.column("jour_fixe", JSON_VALUE))
    with engine.begin() as conn:
        conn.execute(project.update().where(project.c.id == scheduled).values(jour_fixe=policy))
        conn.execute(
            t.event.insert().values(
                project_id=scheduled,
                kind="policy_changed",
                at=now,
                actor_human_id=setter,
                audience=["all"],
                payload={"old": {"jour_fixe": None}, "new": {"jour_fixe": policy}},
                redacted=False,
            )
        )
        # This revision still has `mode`, which the code's table no longer names.
        # MariaDB reflects a JSON column as LONGTEXT, so the JSON type is named here.
        rounds = sa.Table(
            "jour_fixe_round",
            sa.MetaData(),
            *(sa.Column(name, JSON_VALUE) for name in ("steps", "invited", "absent", "posts")),
            autoload_with=conn,
        )
        for n, project_id in enumerate((scheduled, by_hand)):
            conn.execute(
                rounds.insert().values(
                    id=f"jfx-old{n}",
                    project_id=project_id,
                    status="reported",
                    trigger="manual",
                    mode="message",
                    scheduled_for=now,
                    steps=[],
                    invited=[],
                    absent=[],
                    answers_received=0,
                    posts=[],
                    created_at=now,
                )
            )
    migrate(engine)
    with engine.connect() as conn:
        series = {r.project_id: r for r in conn.execute(sa.select(t.jour_fixe_series)).all()}
        assert series[scheduled].topic == "How we work" and series[scheduled].circle == "all"
        assert series[scheduled].enabled is True and series[scheduled].created_by == setter
        assert series[scheduled].config["answer_window_minutes"] == 90
        assert series[by_hand].enabled is False and series[by_hand].created_by is None
        rounds_of = dict(
            conn.execute(sa.select(t.jour_fixe_round.c.id, t.jour_fixe_round.c.series_id)).all()
        )
        assert rounds_of == {"jfx-old0": series[scheduled].id, "jfx-old1": series[by_hand].id}
        grants = {
            r.membership_id: r.state
            for r in conn.execute(
                sa.select(t.jour_fixe_moderator).where(
                    t.jour_fixe_moderator.c.series_id == series[scheduled].id
                )
            )
        }
        assert grants == {own.membership_id: "active", foreign.membership_id: "pending"}
        changed = conn.execute(
            sa.select(t.event.c.project_id, t.event.c.payload).where(
                t.event.c.kind == "jour_fixe_series_changed"
            )
        ).all()
        assert {r.project_id for r in changed} == {scheduled, by_hand}
        assert all(r.payload["change"] == "created" and r.payload["by"] is None for r in changed)
    downgrade(engine, _before(engine, revision))
    with engine.connect() as conn:
        restored = conn.execute(
            sa.select(project.c.jour_fixe).where(project.c.id == scheduled)
        ).scalar_one()
    assert restored["time"] == "10:00" and restored["moderator"] == "admin_agent"


def test_an_account_with_a_verified_or_disabled_address_counts_as_having_had_one(
    engine: Engine,
) -> None:
    """20261031191500 (§2.8.8): the flag "ever verified" is set for `verified` and `disabled`
    addresses at the upgrade, so no such account falls under "never had one"."""
    from sqlalchemy import select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    migrate(engine, _before(engine, "20261031191500_mail_factor"))
    humans = {
        status: factory.human(engine, f"h-{status}")
        for status in ("none", "pending", "verified", "disabled")
    }
    with engine.begin() as conn:
        for status, human_id in humans.items():
            conn.execute(
                t.notification_settings.insert().values(
                    human_id=human_id,
                    preferences={},
                    address_status=status,
                    epoch=0,
                    hard_failures=0,
                    updated_at=clock.now(),
                )
            )
    migrate(engine)
    with engine.connect() as conn:
        flags = {
            row.address_status: row.address_ever_verified
            for row in conn.execute(
                select(
                    t.notification_settings.c.address_status,
                    t.notification_settings.c.address_ever_verified,
                )
            )
        }
    assert flags == {"none": False, "pending": False, "verified": True, "disabled": True}


def test_the_mail_factor_downgrade_refuses_while_email_is_stored(engine: Engine) -> None:
    """Below this revision a stored `email` would silently fall to the environment's policy,
    which §2.8.8's rule 5 forbids: the operator switches first."""
    from maity_hub import clock
    from maity_hub import tables as t

    revision = "20261031191500_mail_factor"
    migrate(engine)
    with engine.begin() as conn:
        conn.execute(
            t.instance_setting.insert().values(
                name="sign_in.second_factor", value="email", updated_at=clock.now()
            )
        )
    with pytest.raises(RuntimeError, match="sign_in.second_factor is email"):
        downgrade(engine, _before(engine, revision))
    # PostgreSQL and SQLite roll the whole run back; MariaDB cannot roll DDL back, so it stays
    # at the refusing revision, and the recorded revision has to name the schema it has.
    stays_at = revision if engine.dialect.name in ("mariadb", "mysql") else head_revision(engine)
    assert current_revision(engine) == stays_at
    with engine.begin() as conn:
        conn.execute(t.instance_setting.delete())
    downgrade(engine, _before(engine, revision))


def test_the_per_instance_placement_downgrade_refuses_while_a_membership_holds_two(
    make_client: Any, migrated: Engine
) -> None:
    """20261117130000 down (§15.5): the old key allows one active placement per membership,
    so the downgrade refuses while one holds two, and goes through once one is closed."""
    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import flow
    from tests.test_placements import REPOSITORY, Setup, allow_instances, placed
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    revision = "20261117130000_plc_per_instance"
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    s = Setup(owner, runner, client, agent, migrated)
    allow_instances(migrated, agent.id, 3)
    first, second = placed(s), placed(s)
    with pytest.raises(RuntimeError, match="more than one active placement"):
        downgrade(migrated, _before(migrated, revision))
    # PostgreSQL and SQLite roll the whole run back; MariaDB cannot roll DDL back, so it stays
    # at the refusing revision, and the recorded revision has to name the schema it has.
    stays_at = (
        revision if migrated.dialect.name in ("mariadb", "mysql") else head_revision(migrated)
    )
    assert current_revision(migrated) == stays_at
    with migrated.begin() as conn:  # one of the two closed
        conn.execute(
            update(t.placement).where(t.placement.c.id == second["id"]).values(active=None)
        )
    downgrade(migrated, _before(migrated, revision))
    assert current_revision(migrated) == _before(migrated, revision)
    with migrated.connect() as conn:
        assert conn.execute(
            select(t.placement.c.id).where(t.placement.c.active.is_(True))
        ).scalars().all() == [first["id"]]


def test_the_placement_agent_id_downgrade_refuses_while_a_placement_names_only_it(
    make_client: Any, migrated: Engine
) -> None:
    """20261120205253 down (§15.6): the old check needs a membership or a new handle, so the
    downgrade refuses while a placement admits a profile by `agent_id` alone."""
    from sqlalchemy import delete

    from maity_hub import tables as t
    from tests import flow
    from tests.test_placements import REPOSITORY, Setup, placed
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    revision = "20261120205253_plc_agent_id"
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    s = Setup(owner, runner, client, agent, migrated)
    own = owner.post("/agents", {"handle": "agent-own", "display_name": "Own"}).json()["id"]
    admitting = placed(s, agent={"id": own})
    with pytest.raises(RuntimeError, match="agent_id alone"):
        downgrade(migrated, _before(migrated, revision))
    with migrated.begin() as conn:
        conn.execute(delete(t.placement).where(t.placement.c.id == admitting["id"]))
    downgrade(migrated, _before(migrated, revision))
    assert current_revision(migrated) == _before(migrated, revision)
    migrate(migrated)
    assert current_revision(migrated) == head_revision(migrated)


def test_profiles_public_switches_every_account_on_and_indexes_every_page(engine: Engine) -> None:
    """20261102110000 up: every account's `public_profile` is on (§16.9, tsk-my5gvj4warte), a
    new account defaults to on, and every stored page is `indexed` until it renders again. It
    migrates to the head afterwards, so the new account is made as the current schema makes it.
    The booleans are SQL's `false`/`true`: PostgreSQL casts no integer to a boolean."""
    migrate(engine, _before(engine, "20261102110000_profiles_public"))
    with engine.begin() as conn:
        for n, chosen in (("a", "false"), ("b", "true")):
            conn.exec_driver_sql(
                "INSERT INTO human (id, handle, display_name, password_hash, created_at, "
                f"public_profile) VALUES ('hum-{n}', '{n}x', 'N', 'x', '2026-11-01 00:00:00', "
                f"{chosen})"
            )
        conn.exec_driver_sql(
            "INSERT INTO public_page (path, kind, target_id, body, etag, inputs, lastmod, "
            "rendered_at) VALUES ('/ax', 'person', 'hum-a', '<p>', 'e', 'i', "
            "'2026-11-01 00:00:00', '2026-11-01 00:00:00')"
        )
    migrate(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO human (id, handle, display_name, password_hash, created_at) "
            "VALUES ('hum-c', 'cx', 'N', 'x', '2026-11-02 00:00:00')"
        )
        profiles = conn.exec_driver_sql("SELECT id, public_profile FROM human ORDER BY id").all()
        indexed = conn.exec_driver_sql("SELECT indexed FROM public_page").scalar_one()
    assert [(i, bool(v)) for i, v in profiles] == [
        ("hum-a", True),
        ("hum-b", True),
        ("hum-c", True),
    ]
    assert bool(indexed) is True


def test_join_subagents_gives_coders_and_reviewers_their_owners_instruction(engine: Engine) -> None:
    """20261106210000_join_subagents (§6.2, req-7s40gwjt3h11): a coder or reviewer membership
    and an open join for one take the role default, set by the profile owner (for a join, its
    creator) in the language the hub speaks to that human; other roles, used joins and humans
    stay as they were."""
    from datetime import timedelta

    from sqlalchemy import event, insert, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    revision = "20261106210000_join_subagents"
    migrate(engine, _before(engine, revision))
    project_id = factory.project(engine, "subagents")
    names = ("chosen", "written", "plain", "odd", "both")
    chosen, written, plain, odd, both = (factory.human(engine, h) for h in names)
    now = clock.now()
    # chosen: an interface language; written: only a mail language; plain: neither; odd: an
    # interface tag that is no interface language, and a mail language; both: both, where
    # the interface language wins.
    with engine.begin() as conn:
        for human_id, interface in ((chosen, "de"), (odd, "xx"), (both, "it")):
            conn.execute(
                update(t.human).where(t.human.c.id == human_id).values(interface_language=interface)
            )
        for human_id, mail in ((written, "fr"), (odd, "fr"), (both, "es")):
            conn.execute(
                insert(t.notification_settings).values(
                    human_id=human_id,
                    preferences={"email": {"language": mail}},
                    address_status="none",
                    epoch=0,
                    hard_failures=0,
                    updated_at=now,
                )
            )
    coder = factory.agent(engine, project_id, chosen, "coder", picture=False)
    reviewer = factory.agent(engine, project_id, written, "reviewer", picture=False)
    tester = factory.agent(engine, project_id, plain, "tester", picture=False)
    english = factory.agent(engine, project_id, plain, "coder", picture=False)
    odd_reviewer = factory.agent(engine, project_id, odd, "reviewer", picture=False)
    both_coder = factory.agent(engine, project_id, both, "coder", picture=False)
    both_writer = factory.agent(engine, project_id, both, "writer", picture=False)

    def join(n: int, role: str, creator: str, **values: Any) -> str:
        trust, role = factory.trust_and_role(role)
        with engine.begin() as conn:
            conn.execute(
                insert(t.join_link).values(
                    id=f"join-{n}",
                    project_id=project_id,
                    token_hash=f"{n:064x}",
                    code_hash="0" * 64,
                    role=role,
                    trust=trust,
                    areas=["/"],
                    capabilities=[],
                    created_by=creator,
                    created_at=now,
                    expires_at=now + timedelta(days=1),
                    failed_attempts=0,
                    new_agent_handle=f"new-{n}",
                    new_agent_display_name=f"New {n}",
                    **values,
                )
            )
        return f"join-{n}"

    open_coder = join(1, "coder", written)
    used_coder = join(2, "coder", written, used_at=now)
    open_tester = join(3, "tester", chosen)
    revoked = join(4, "coder", chosen, revoked_at=now)
    burned = join(5, "reviewer", chosen, burned_at=now)
    odd_join = join(6, "coder", odd)
    both_join = join(7, "reviewer", both)
    # More owners with an interface language add rows, never statements (akbp, #1447).
    many = [factory.human(engine, f"many-{n}") for n in range(10)]
    with engine.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id.in_(many)).values(interface_language="ko"))
    crowd = [factory.agent(engine, project_id, h, "coder", picture=False).agent_id for h in many]
    for n, h in enumerate(many):
        join(10 + n, "reviewer", h)
    # 1200 owners without an interface language, one open join each: the first 600 with
    # the mail language nl, the others with no settings at all (English).
    fallback = [f"hum-fallback-{n}" for n in range(1200)]
    with engine.begin() as conn:
        conn.execute(
            insert(t.human),
            [
                {
                    "id": h,
                    "handle": h,
                    "display_name": h,
                    "password_hash": "x",
                    "created_at": now,
                }
                for h in fallback
            ],
        )
        conn.execute(
            insert(t.notification_settings),
            [
                {
                    "human_id": h,
                    "preferences": {"email": {"language": "nl"}},
                    "address_status": "none",
                    "epoch": 0,
                    "hard_failures": 0,
                    "updated_at": now,
                }
                for h in fallback[:600]
            ],
        )
    for n, h in enumerate(fallback):
        join(100 + n, "coder", h)
    # A mail language that is no string, or no interface language, counts as none: English,
    # as `languages.of_interface` decides (§6.2).
    stored: list[Any] = [
        {},
        {"email": {}},
        {"email": {"language": None}},
        {"email": {"language": 5}},
        {"email": {"language": "xx"}},
        {"email": "de"},
        {"email": {"language": ["de"]}},
    ]
    shapes = [factory.human(engine, f"shape-{n}") for n in range(len(stored))]
    with engine.begin() as conn:
        for h, preferences in zip(shapes, stored, strict=True):
            conn.execute(
                insert(t.notification_settings).values(
                    human_id=h,
                    preferences=preferences,
                    address_status="none",
                    epoch=0,
                    hard_failures=0,
                    updated_at=now,
                )
            )
    for n, h in enumerate(shapes):
        join(2000 + n, "reviewer", h)
    statements: list[str] = []

    def count(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if statement.lstrip().upper().startswith("UPDATE"):
            statements.append(statement.split()[1].strip('"`'))

    event.listen(engine, "before_cursor_execute", count)
    try:
        migrate(engine, revision)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    # One statement per table, whatever the number of humans and their languages.
    assert statements.count("membership") == 1 and statements.count("join_link") == 1, statements
    with engine.connect() as conn:
        members = {
            row.agent_id: (row.subagents, row.subagents_language, row.subagents_by)
            for row in conn.execute(
                # Named columns: a later migration adds more, which this revision lacks.
                select(
                    t.membership.c.agent_id,
                    t.membership.c.subagents,
                    t.membership.c.subagents_language,
                    t.membership.c.subagents_by,
                ).where(t.membership.c.agent_id.is_not(None))
            )
        }
        joins = {
            row.id: (row.subagents, row.subagents_language)
            # The columns of that revision only: later ones (`revoked_by`) are not there yet.
            for row in conn.execute(
                select(t.join_link.c.id, t.join_link.c.subagents, t.join_link.c.subagents_language)
            )
        }
    assert members[coder.agent_id] == (True, "de", chosen)
    assert members[reviewer.agent_id] == (True, "fr", written)
    assert members[english.agent_id] == (True, "en", plain)
    assert members[tester.agent_id] == (False, None, None)
    assert members[odd_reviewer.agent_id] == (True, "fr", odd)
    assert members[both_coder.agent_id] == (True, "it", both)
    assert members[both_writer.agent_id] == (False, None, None)
    assert [joins.pop(j) for j in (revoked, burned)] == [(False, None)] * 2
    assert [joins.pop(j) for j in (odd_join, both_join)] == [(True, "fr"), (True, "it")]
    assert all(members[a] == (True, "ko", h) for a, h in zip(crowd, many, strict=True))
    assert {joins.pop(f"join-{10 + n}") for n in range(10)} == {(True, "ko")}
    assert {joins.pop(f"join-{100 + n}") for n in range(600)} == {(True, "nl")}
    assert {joins.pop(f"join-{100 + n}") for n in range(600, 1200)} == {(True, "en")}
    assert [joins.pop(f"join-{2000 + n}") for n in range(len(stored))] == [(True, "en")] * len(
        stored
    )
    assert joins == {
        open_coder: (True, "fr"),
        used_coder: (False, None),
        open_tester: (False, None),
    }
    downgrade(engine, _before(engine, revision))


def test_avatar_size_draws_every_agents_generated_picture(engine: Engine) -> None:
    """20261107160000_avatar_size (§6.10): every agent profile there is, a deleted one too,
    gets its generated picture as the hub draws it for a new one; an upload stays and keeps
    showing. The downgrade takes the generated pictures and the new table and column again."""
    from sqlalchemy import insert, inspect, select, update

    from maity_hub import avatar_generated, avatars, clock, image_tools
    from maity_hub import tables as t
    from tests import factory

    revision = "20261107160000_avatar_size"
    migrate(engine, _before(engine, revision))
    project_id = factory.project(engine, "pictures")
    owner = factory.human(engine, "pictures-owner")
    agents = [factory.agent(engine, project_id, owner, "coder", picture=False) for _ in range(3)]
    ids = [a.agent_id for a in agents]
    uploaded = b"an uploaded picture"
    with engine.begin() as conn:  # a deleted profile gets one too
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == ids[2])
            .values(deleted_at=clock.now(), live=None)
        )
        conn.execute(
            insert(t.avatar_image).values(
                owner_id=ids[0],
                source="uploaded",
                data=uploaded,
                etag=image_tools.etag(uploaded),
                updated_at=clock.now(),
            )
        )
    migrate(engine, revision)
    with engine.connect() as conn:
        rows = {
            (row.owner_id, row.source): bytes(row.data)
            for row in conn.execute(select(t.avatar_image))
        }
        chosen = conn.execute(select(t.agent_profile.c.avatar_motif)).scalars().all()
        shown = avatars.states(conn, ids)
    assert {key: rows[key] for key in rows if key[1] == "generated"} == {
        (agent_id, "generated"): avatar_generated.draw(agent_id) for agent_id in ids
    }
    assert rows[(ids[0], "uploaded")] == uploaded
    assert chosen == [None] * 3
    assert [shown[i]["avatar_source"] for i in ids] == ["uploaded", "generated", "generated"]
    downgrade(engine, _before(engine, revision))
    with engine.connect() as conn:
        sources = conn.execute(select(t.avatar_image.c.source)).scalars().all()
    assert sources == ["uploaded"]
    tables = inspect(engine)
    assert "avatar_size" not in tables.get_table_names()
    assert "avatar_motif" not in {c["name"] for c in tables.get_columns("agent_profile")}


def test_the_expert_migration_stops_on_a_project_role_named_expert(engine: Engine) -> None:
    """20261108230000: the built-in role `expert` takes the name (§2.3 "The expert"); the
    upgrade names each project that still has a project role `expert` and stops, and runs
    once the role is gone."""
    from sqlalchemy import update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    human = factory.human(engine, "a")
    shop = factory.project(engine, "shop", owner_id=human)
    factory.project(engine, "docs", owner_id=human)
    before = _before(engine, "20261108230000_expert_role")
    downgrade(engine, before)
    role = {"name": "expert", "base": "coder", "description": "", "guide": "", "guide_by": None}
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == shop).values(roles=[role]))
    with pytest.raises(Exception, match=f"project role named `expert`: {human}/shop\\. Move"):
        migrate(engine)
    assert current_revision(engine) == before
    with engine.begin() as conn:
        conn.execute(
            update(t.project).where(t.project.c.id == shop).values(roles=[{**role, "name": "x"}])
        )
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)


def test_the_steward_migration_renames_a_project_role_named_steward(engine: Engine) -> None:
    """20261125120000: the built-in role `steward` takes the name (§2.3 "The steward"); a
    project role `steward` becomes `steward-custom` wherever the name is stored, with its
    members' base unchanged, and another project's roles are left alone."""
    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import factory

    rev = "20261125120000_steward_role"
    migrate(engine)
    human = factory.human(engine, "a")
    helper = factory.human(engine, "b")
    shop = factory.project(engine, "shop", owner_id=human)
    docs = factory.project(engine, "docs", owner_id=human)
    downgrade(engine, _before(engine, rev))
    role = {"name": "steward", "base": "writer", "description": "", "guide": "", "guide_by": None}
    legal = {**role, "name": "legal"}
    with engine.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == shop)
            .values(
                roles=[role, legal],
                outside_roles=["coder", "steward"],
                settings={
                    "onboarding": {"check_in_with": "role:steward"},
                    "ticker": {
                        "enabled": True,
                        "contract_implementers": {"2.3": ["role:steward", "role:coder"]},
                    },
                },
            )
        )
        conn.execute(update(t.project).where(t.project.c.id == docs).values(roles=[legal]))
        conn.execute(
            insert_membership(shop, helper, factory.at("2026-11-20T10:00:00Z"), True).values(
                trust="member",
                role="steward",
                role_base="writer",
                availability_policy={"substitutes": ["role:steward", "role:legal"]},
            )
        )
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    with engine.connect() as conn:
        stored = conn.execute(
            select(t.project.c.roles, t.project.c.outside_roles, t.project.c.settings).where(
                t.project.c.id == shop
            )
        ).one()
        member = conn.execute(
            select(
                t.membership.c.role, t.membership.c.role_base, t.membership.c.availability_policy
            ).where(t.membership.c.human_id == helper)
        ).one()
        other = conn.execute(select(t.project.c.roles).where(t.project.c.id == docs)).scalar_one()
    assert [r["name"] for r in stored.roles] == ["steward-custom", "legal"]
    assert stored.outside_roles == ["coder", "steward-custom"]
    assert stored.settings["onboarding"]["check_in_with"] == "role:steward-custom"
    # A stored `role:steward` would otherwise reach the built-in stewards (A2648 P2-3).
    assert stored.settings["ticker"] == {
        "enabled": True,
        "contract_implementers": {"2.3": ["role:steward-custom", "role:coder"]},
    }
    assert (member.role, member.role_base) == ("steward-custom", "writer")
    assert member.availability_policy["substitutes"] == ["role:steward-custom", "role:legal"]
    assert other == [legal]


def test_the_steward_migration_renames_what_an_open_request_waits_to_apply(engine: Engine) -> None:
    """20261125120000 (A2648 delta P2): an open request's `proposal` is renamed, `role`,
    `role_base` only where it holds the project role's name (never a built-in base), and the
    `role:` token in `availability_policy.substitutes`, with a consent's shown canonical form
    and hash; a closed request keeps what it applied."""
    import hashlib
    import json

    from sqlalchemy import insert, select, update

    from maity_hub import tables as t
    from tests import factory

    rev = "20261125120000_steward_role"
    migrate(engine)
    human = factory.human(engine, "a")
    shop = factory.project(engine, "shop", owner_id=human)
    downgrade(engine, _before(engine, rev))
    role = {"name": "steward", "base": "writer", "description": "", "guide": "", "guide_by": None}
    now = factory.at("2026-11-20T10:00:00Z")

    def shown(value: object) -> tuple[str, str]:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return text, hashlib.sha256(text.encode()).hexdigest()

    policy = {"on_unavailable": "substitute", "substitutes": ["role:steward", "role:coder"]}
    proposals = {
        "req-consent": ("open", {
            "kind": "foreign_agent", "target": 1,
            "values": {"role": "steward", "role_base": "writer", "availability_policy": policy},
            "canonical": {"role": shown("steward")[0], "availability_policy": shown(policy)[0]},
            "sha256": {"role": shown("steward")[1], "availability_policy": shown(policy)[1]},
        }),
        "req-base": ("open", {"action": "patch",
                              "values": {"role": "steward", "role_base": "steward"}}),
        "req-builtin": ("open", {"action": "patch",
                                 "values": {"role": "coder", "role_base": "coder"}}),
        "req-closed": ("withdrawn", {"action": "patch",
                                     "values": {"role": "steward", "role_base": "writer"}}),
    }  # fmt: skip
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == shop).values(roles=[role]))
        conn.execute(insert_membership(shop, human, now, True))
        asker = conn.execute(
            select(t.membership.c.id).where(t.membership.c.project_id == shop)
        ).scalar_one()
        for request_id, (status, proposal) in proposals.items():
            conn.execute(
                insert(t.request).values(
                    id=request_id, project_id=shop, title="Change", options=[],
                    priority="normal", to_kind="owner", asked_by=asker, while_open="wait",
                    status=status, created_at=now, proposal=proposal, **{"class": "consent"},
                )
            )  # fmt: skip
    migrate(engine)
    with engine.connect() as conn:
        stored = dict(conn.execute(select(t.request.c.id, t.request.c.proposal)).all())
    consent = stored["req-consent"]
    renamed_policy = {**policy, "substitutes": ["role:steward-custom", "role:coder"]}
    assert consent["values"] == {
        "role": "steward-custom",
        "role_base": "writer",  # a built-in base, never renamed
        "availability_policy": renamed_policy,
    }
    assert consent["canonical"] == {
        "role": shown("steward-custom")[0],
        "availability_policy": shown(renamed_policy)[0],
    }
    assert consent["sha256"] == {
        "role": shown("steward-custom")[1],
        "availability_policy": shown(renamed_policy)[1],
    }
    assert stored["req-base"]["values"] == {"role": "steward-custom", "role_base": "steward-custom"}
    assert stored["req-builtin"] == proposals["req-builtin"][1]
    assert stored["req-closed"] == proposals["req-closed"][1]  # history keeps what it applied


def test_the_steward_migration_marks_a_consent_for_a_removed_project_role_steward(
    engine: Engine,
) -> None:
    """20261125120000 (A2692 P2-1): the project role `steward` was removed while a consent
    waited to apply it. The upgrade has nothing to rename, and without a mark the old name
    would now mean the built-in steward. So every open proposal that names `steward` (as role,
    as base, or as a `substitutes` token) is marked `role_gone`, and a go stays refused. A
    proposal for another role, a closed request, and a project that still has the project role
    (renamed instead) are left alone."""
    from sqlalchemy import insert, select, update

    from maity_hub import tables as t
    from tests import factory

    rev = "20261125120000_steward_role"
    migrate(engine)
    human = factory.human(engine, "a")
    gone = factory.project(engine, "gone", owner_id=human)
    kept = factory.project(engine, "kept", owner_id=human)
    downgrade(engine, _before(engine, rev))
    role = {"name": "steward", "base": "writer", "description": "", "guide": "", "guide_by": None}
    now = factory.at("2026-11-20T10:00:00Z")
    cover = {"on_unavailable": "substitute", "substitutes": ["role:steward"]}
    requests: dict[str, tuple[str, str, dict[str, Any]]] = {
        "req-role": (gone, "open", {"kind": "foreign_agent", "target": 1,
                                    "values": {"role": "steward", "role_base": "writer"}}),
        "req-cover": (gone, "open", {"action": "patch",
                                     "values": {"availability_policy": cover}}),
        "req-other": (gone, "open", {"action": "patch",
                                     "values": {"role": "coder", "role_base": "coder"}}),
        "req-closed": (gone, "withdrawn", {"action": "patch",
                                           "values": {"role": "steward", "role_base": "writer"}}),
        "req-kept": (kept, "open", {"action": "patch",
                                    "values": {"role": "steward", "role_base": "writer"}}),
    }  # fmt: skip
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == kept).values(roles=[role]))
        askers = {}
        for project in (gone, kept):
            conn.execute(insert_membership(project, human, now, True))
            askers[project] = conn.execute(
                select(t.membership.c.id).where(t.membership.c.project_id == project)
            ).scalar_one()
        for request_id, (project, status, proposal) in requests.items():
            conn.execute(
                insert(t.request).values(
                    id=request_id, project_id=project, title="Change", options=[],
                    priority="normal", to_kind="owner", asked_by=askers[project],
                    while_open="wait", status=status, created_at=now, proposal=proposal,
                    **{"class": "consent"},
                )
            )  # fmt: skip
    migrate(engine)
    with engine.connect() as conn:
        stored = dict(conn.execute(select(t.request.c.id, t.request.c.proposal)).all())
    for marked in ("req-role", "req-cover"):
        assert stored[marked] == {**requests[marked][2], "role_gone": "steward"}
    for untouched in ("req-other", "req-closed"):
        assert stored[untouched] == requests[untouched][2]
    assert "role_gone" not in stored["req-kept"]
    assert stored["req-kept"]["values"]["role"] == "steward-custom"


def test_the_steward_migration_takes_the_next_free_name_and_logs_it(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """20261125120000: where `steward-custom` (and `-2`) are taken, the project role gets the
    next free name, `steward-custom-3`, and the upgrade logs which project got which name; it
    never stops (the lead's ruling, seq 221098)."""
    import logging

    from sqlalchemy import select, update

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    human = factory.human(engine, "a")
    shop = factory.project(engine, "shop", owner_id=human)
    before = _before(engine, "20261125120000_steward_role")
    downgrade(engine, before)
    role = {"name": "steward", "base": "coder", "description": "", "guide": "", "guide_by": None}
    taken = [{**role, "name": "steward-custom"}, {**role, "name": "steward-custom-2"}]
    with engine.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == shop).values(roles=[role, *taken]))
    with caplog.at_level(logging.WARNING, logger="maity_hub.migrations.steward_role"):
        migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    with engine.connect() as conn:
        roles = conn.execute(select(t.project.c.roles).where(t.project.c.id == shop)).scalar_one()
    assert [r["name"] for r in roles] == ["steward-custom-3", "steward-custom", "steward-custom-2"]
    assert f"project {human}/shop: the project role `steward` is renamed `steward-custom-3`" in (
        caplog.text
    )


def test_the_invite_by_handle_downgrade_revokes_what_an_older_hub_would_show_as_open(
    engine: Engine,
) -> None:
    """§3.4: an older hub knows neither the invitation by handle nor `declined_at`, so the
    downgrade revokes an open one at its run and a declined one at its `no`; a link
    invitation and a used one by handle stay as they were."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert, text

    from maity_hub import tables as t

    migrate(engine)
    now = datetime(2026, 11, 9, tzinfo=UTC)
    declined_at = now + timedelta(hours=1)
    with engine.begin() as conn:
        for human_id in ("hum-a", "hum-b"):
            conn.execute(
                insert(t.human).values(
                    id=human_id, handle=human_id[4:], display_name="X", password_hash="x",
                    created_at=now,
                )
            )  # fmt: skip
    from tests import factory

    project_id = factory.project(engine, "p", owner_id="hum-a")
    with engine.begin() as conn:
        common = {
            "project_id": project_id, "trust": "member", "role": "coder", "created_by": "hum-a",
            "created_at": now, "expires_at": now + timedelta(days=1),
        }  # fmt: skip
        by_handle = {"handle": "b", "invitee_id": "hum-b"}
        conn.execute(
            insert(t.invitation).values(id="inv-open", token_hash="1", **common, **by_handle)
        )
        conn.execute(
            insert(t.invitation).values(
                id="inv-declined", token_hash="2", declined_at=declined_at, **common, **by_handle
            )
        )
        conn.execute(
            insert(t.invitation).values(
                id="inv-used", token_hash="3", used_at=now, used_by="hum-b", **common, **by_handle
            )
        )
        conn.execute(insert(t.invitation).values(id="inv-link", token_hash="4", **common))
    downgrade(engine, _before(engine, "20261109200000_invite_by_handle"))
    with engine.connect() as conn:
        rows: dict[str, Any] = dict(
            conn.execute(text("SELECT id, revoked_at FROM invitation ORDER BY id")).all()
        )
    assert rows["inv-open"] is not None
    assert str(rows["inv-declined"])[:16] == declined_at.strftime("%Y-%m-%d %H:%M")
    assert rows["inv-used"] is None and rows["inv-link"] is None


def test_notif_recipients_backfills_the_window_in_batches_and_runs_again(engine: Engine) -> None:
    """20261112170000_notif_recipients: each message of the notifications' 30 days gets a row
    per human its audience (a chat) or its mentions name, over more than one batch; an older
    message, an agent and an id that is no human get none. A MariaDB run that stopped part way
    left the table and some rows; the next run keeps them and writes the rest."""
    from datetime import timedelta

    from sqlalchemy import MetaData, insert, inspect, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    revision = "20261112170000_notif_recipients"
    migrate(engine, _before(engine, revision))
    project_id = factory.project(engine, "recipients")
    a, b = factory.human(engine, "rec-a"), factory.human(engine, "rec-b")
    now = clock.now()

    def message(at: Any, audience: list[str], mentions: list[str], chat: bool) -> dict[str, Any]:
        return {
            "project_id": project_id, "kind": "message", "at": at, "audience": audience,
            "conversation_id": "agt-chat" if chat else None, "redacted": False,
            "payload": {"text": "x", "mentions": [{"member_id": m} for m in mentions]},
        }  # fmt: skip

    many = [message(now, [f"member:{a}"], [b], chat=False) for _ in range(2001)]  # > BATCH
    special = [
        message(now, [f"member:{a}", "member:agt-x"], [], chat=True),  # a's chat
        message(now, [f"member:{b}"], [], chat=False),  # an audience outside a chat
        message(now - timedelta(days=40), [f"member:{a}"], [a], chat=True),  # too old
        message(now, ["role:coder"], ["hum-gone", "agt-x"], chat=False),  # no human
        message(now, [f"member:{a}"], [a], chat=True),  # both
    ]
    with engine.begin() as conn:
        conn.execute(insert(t.event), many + special)
        seqs = list(conn.execute(select(t.event.c.seq).order_by(t.event.c.seq)).scalars())
    first = seqs[: len(many)]
    chat, outside, old, nobody, both = seqs[len(many) :]
    migrate(engine, revision)

    def rows() -> set[tuple[str, int, bool, bool]]:
        with engine.connect() as conn:
            r = t.notification_recipient
            query = select(r.c.human_id, r.c.seq, r.c.chat, r.c.mention)
            return {(row[0], row[1], row[2], row[3]) for row in conn.execute(query)}

    expected = {(b, seq, False, True) for seq in first} | {
        (a, chat, True, False),
        (a, both, True, True),
    }
    assert rows() == expected
    assert not {old, outside, nobody} & {seq for _, seq, _, _ in rows()}
    downgrade(engine, _before(engine, revision))
    # What a MariaDB run that stopped after some batches leaves, where each DDL statement
    # commits alone: the table without its window index (hcrb on #1703), the first rows.
    with engine.begin() as conn:
        tables = MetaData()
        tables.reflect(conn, only=["human", "event", "project"])
        bare = t.notification_recipient.to_metadata(tables)
        bare.indexes.clear()
        bare.create(conn)
        conn.execute(
            insert(t.notification_recipient),
            [
                {"human_id": b, "seq": seq, "project_id": project_id, "at": now, "chat": False,
                 "mention": True}
                for seq in first[:10]
            ],
        )  # fmt: skip
    migrate(engine, revision)
    assert rows() == expected
    indexes = {i["name"] for i in inspect(engine).get_indexes("notification_recipient")}
    assert "ix_notification_recipient_window" in indexes


def test_join_seq_fills_every_membership_in_batches_and_runs_again(engine: Engine) -> None:
    """20261112190000_join_seq: each membership, removed ones too, gets the highest seq of its
    project's events at or before its `joined_at` (0 for none), the value the bell looked up
    on every read before, over more than one batch. A MariaDB run that stopped part way left
    the column and some values; the next run keeps them and fills the rest. The downgrade
    drops the column and keeps the rows."""
    from datetime import timedelta

    from sqlalchemy import func, insert, inspect, select, text

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    revision = "20261112190000_join_seq"
    migrate(engine, _before(engine, revision))
    busy, empty = factory.project(engine, "join-seq"), factory.project(engine, "join-seq-2")
    t0 = clock.now()
    many = 501  # > BATCH
    humans = [f"hum-joinseq{n:05d}" for n in range(many + 3)]
    with engine.begin() as conn:
        conn.execute(
            insert(t.human),
            [
                {"id": h, "handle": h, "display_name": h, "password_hash": "x", "created_at": t0}
                for h in humans
            ],
        )
        conn.execute(
            insert(t.event),
            [
                {"project_id": busy, "kind": "message", "at": t0 + timedelta(hours=k),
                 "audience": ["role:coder"], "payload": {"body": str(k)}, "redacted": False}
                for k in range(4)
            ],
        )  # fmt: skip

        def joined(project_id: str, human_id: str, at: Any, active: Any = True) -> dict[str, Any]:
            return {
                "project_id": project_id, "human_id": human_id, "trust": "member",
                "role": "coder", "role_base": "coder", "areas": ["/"], "capabilities": [],
                "joined_at": at, "active": active,
            }  # fmt: skip

        conn.execute(
            insert(t.membership),
            [joined(busy, h, t0 + timedelta(hours=1)) for h in humans[:many]]
            + [
                joined(busy, humans[many], t0 - timedelta(hours=1)),  # before any event
                joined(busy, humans[many + 1], t0 + timedelta(hours=9), None),  # removed
                joined(empty, humans[many + 2], t0 + timedelta(hours=9)),  # no events
            ],
        )
        # What the bell computed on each read until this revision.
        expected = dict(
            conn.execute(
                select(t.membership.c.id, func.coalesce(func.max(t.event.c.seq), 0))
                .select_from(t.membership)
                .outerjoin(
                    t.event,
                    (t.event.c.project_id == t.membership.c.project_id)
                    & (t.event.c.at <= t.membership.c.joined_at),
                )
                .group_by(t.membership.c.id)
            ).all()
        )
    assert len(set(expected.values())) == 3  # 0, the second event, the last event

    def stored() -> dict[int, int]:
        with engine.connect() as conn:
            rows = select(t.membership.c.id, t.membership.c.joined_seq)
            return {row[0]: row[1] for row in conn.execute(rows)}

    migrate(engine, revision)
    assert stored() == expected
    [column] = [c for c in inspect(engine).get_columns("membership") if c["name"] == "joined_seq"]
    assert column["nullable"] is False
    downgrade(engine, _before(engine, revision))
    assert "joined_seq" not in {c["name"] for c in inspect(engine).get_columns("membership")}
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.membership)).scalar() == len(
            expected
        )
    # What a MariaDB run that stopped after a batch leaves: the column, still nullable, and
    # the values of the first rows.
    first = sorted(expected)[:10]
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE membership ADD COLUMN joined_seq BIGINT"))
        for membership_id in first:
            conn.execute(
                t.membership.update()
                .where(t.membership.c.id == membership_id)
                .values(joined_seq=expected[membership_id])
            )
    migrate(engine, revision)
    assert stored() == expected


def test_firewall_waiting_is_schema_only(engine: Engine) -> None:
    """§9.6, "The switch" (req-5tngzfgp3nne o2): the revision adds the columns and the index
    and marks no one, even an agent in an open group chat with someone of another side; who
    waits is the hub's to write once the switch is on (`chat_gate.switch_on`). The downgrade
    drops the columns and nothing else: the stays, chats and entries are kept."""
    from datetime import UTC, datetime

    from sqlalchemy import func, insert, inspect, select, text

    from maity_hub import tables as t
    from tests import factory

    migrate(engine)
    now = datetime(2026, 11, 12, tzinfo=UTC)
    a, b = factory.human(engine, "a"), factory.human(engine, "b")
    project_id = factory.project(engine, "p", owner_id=a)
    human_a = factory.membership(engine, project_id, "owner", human_id=a)
    factory.membership(engine, project_id, "admin", human_id=b)
    agent_a = factory.agent(engine, project_id, a, with_session=False)
    agent_b = factory.agent(engine, project_id, b, with_session=False)
    rooms = {  # chat: (closed, members)
        "cnv-mixed": (False, [human_a, agent_a.membership_id, agent_b.membership_id]),
        "cnv-alone": (False, [human_a, agent_a.membership_id]),
        "cnv-closed": (True, [human_a, agent_b.membership_id]),
    }
    with engine.begin() as conn:
        for chat, (closed, members) in rooms.items():
            conn.execute(
                insert(t.conversation).values(
                    id=chat, project_id=project_id, created_by=human_a, created_at=now,
                    closed_at=now if closed else None,
                )
            )  # fmt: skip
            for membership_id in members:
                conn.execute(
                    insert(t.conversation_participant).values(
                        conversation_id=chat, membership_id=membership_id, joined_at=now,
                        window_after=0, here=True,
                    )
                )  # fmt: skip

    def counts() -> tuple[int, int]:
        with engine.connect() as conn:
            return (
                conn.execute(select(func.count()).select_from(t.conversation_participant))
                .scalar_one(),
                conn.execute(select(func.count()).select_from(t.conversation)).scalar_one(),
            )  # fmt: skip

    before = counts()
    downgrade(engine, _before(engine, "20261113010000_firewall_waiting"))
    assert counts() == before == (7, 3)
    migrate(engine)
    assert counts() == before
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT p.conversation_id, m.agent_id, m.human_id, p.waiting_for, p.waiting"
                " FROM conversation_participant p JOIN membership m ON m.id = p.membership_id"
            )
        ).all()
    found = {(r[0], r[1] or r[2]): (r[3], bool(r[4])) for r in rows}
    if engine.dialect.name in ("mysql", "mariadb", "sqlite"):
        import json

        found = {
            k: (json.loads(w) if isinstance(w, str) else w, flag) for k, (w, flag) in found.items()
        }
    assert found == {
        ("cnv-mixed", a): (None, False),
        ("cnv-mixed", agent_a.agent_id): (None, False),
        ("cnv-mixed", agent_b.agent_id): (None, False),
        ("cnv-alone", a): (None, False),
        ("cnv-alone", agent_a.agent_id): (None, False),
        ("cnv-closed", a): (None, False),
        ("cnv-closed", agent_b.agent_id): (None, False),
    }
    assert "ix_chat_access_until" in {i["name"] for i in inspect(engine).get_indexes("chat_access")}
    assert "lapsed_at" in {c["name"] for c in inspect(engine).get_columns("chat_access")}


def test_sealed_verifiers_only_widens_and_the_downgrade_opens_sealed_rows(engine: Engine) -> None:
    """The upgrade only widens: with the instance key given the rows stay plain. Rows sealed
    later (`maity-hub seal-verifiers`) the downgrade opens with the key and writes the same hex
    back, next to plain ones; it refuses without the key or with another."""
    from sqlalchemy import insert, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from maity_hub.auth import credentials, verifiers
    from tests import factory

    revision = "20261114020000_sealed_verifiers"
    key, other = bytes(range(32)), bytes(32)
    migrate(engine)
    project_id = factory.project(engine)
    human = factory.human(engine)
    factory.membership(engine, project_id, human_id=human)
    agent = factory.agent(engine, project_id, human)
    _, runner_verifier = credentials.issue("rcrd-migration")
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.runner).values(
                id="rnr-migration", owner_id=human, name="laptop", created_at=now, updated_at=now
            )
        )
        conn.execute(
            insert(t.runner_enrollment).values(
                id="renr-migration",
                name="laptop",
                attach=[],
                token_hash="a" * 64,
                code_hash="b" * 64,
                created_by=human,
                created_at=now,
                expires_at=now,
                failed_attempts=0,
            )
        )
        conn.execute(
            insert(t.runner_credential).values(
                id="rcrd-migration",
                runner_id="rnr-migration",
                verifier=runner_verifier,
                enrollment_id="renr-migration",
                created_at=now,
            )
        )
    plain = {agent.credential_id: agent.verifier, "rcrd-migration": runner_verifier}

    def stored() -> dict[str, str]:
        with engine.connect() as conn:
            rows = [
                *conn.execute(select(t.credential.c.id, t.credential.c.verifier)),
                *conn.execute(select(t.runner_credential.c.id, t.runner_credential.c.verifier)),
            ]
        return {row.id: row.verifier for row in rows}

    before = _before(engine, revision)
    downgrade(engine, before)
    migrate(engine, secret_key=key)  # with the key: widened, the rows stay plain
    assert stored() == plain
    downgrade(engine, before)  # only plain rows: no key needed
    assert stored() == plain
    migrate(engine)
    assert stored() == plain
    assert verifiers.seal_plain(engine, key) == {"credential": 1, "runner_credential": 1}
    sealed = stored()
    assert all(value.startswith("s1:") for value in sealed.values())
    assert not set(sealed.values()) & set(plain.values())
    for refused_with in (None, other):
        with pytest.raises(RuntimeError, match="sealed verifiers|does not open"):
            downgrade(engine, before, secret_key=refused_with)
        if engine.dialect.name in ("mariadb", "mysql"):
            migrate(engine, secret_key=key)  # it stays at the refusing revision there
        assert stored() == sealed
    downgrade(engine, before, secret_key=key)
    assert stored() == plain
    migrate(engine, secret_key=key)
    assert stored() == plain  # the upgrade run again seals nothing either
    # A mix of sealed and plain rows: the sealed one is opened, the plain one kept.
    verifiers.seal_plain(engine, key)
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(verifier=agent.verifier)
        )
    downgrade(engine, before, secret_key=key)
    assert stored() == plain


def test_the_access_history_downgrade_drops_the_table_with_rows_and_returns(
    migrated: Engine,
) -> None:
    """20261118180000 down and up again with a row stored: the table goes with its index. On
    MariaDB the index (human_id, n) is the one the foreign key on `human_id` uses, so dropping
    it alone first was refused (error 1553, issue #1993)."""
    from sqlalchemy import func, inspect, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    revision = "20261118180000_access_history"
    anna = factory.human(migrated, "anna")
    with migrated.begin() as conn:
        conn.execute(
            t.chat_access_history.insert().values(
                id="cah-migration", human_id=anna, kind="entry", data={}, at=clock.now()
            )
        )
    downgrade(migrated, _before(migrated, revision))
    assert current_revision(migrated) == _before(migrated, revision)
    assert "chat_access_history" not in inspect(migrated).get_table_names()
    migrate(migrated)
    assert current_revision(migrated) == head_revision(migrated)
    indexes = {i["name"] for i in inspect(migrated).get_indexes("chat_access_history")}
    assert "ix_chat_access_history_human" in indexes
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.chat_access_history)).scalar() == 0


def test_the_flapping_downgrade_drops_the_restarts_and_the_flag_and_returns(
    make_client: Any, migrated: Engine
) -> None:
    """20261208140000 down and up again with a restart recorded and a placement flagged: the
    table goes with its index, the column with its value; both come back empty."""
    from sqlalchemy import func, inspect, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import flow
    from tests.test_placements import REPOSITORY, Setup, allow_instances, placed
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    revision = "20261208140000_plc_flapping"
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 2)
    body = placed(Setup(owner, runner, client, agent, migrated))
    with migrated.begin() as conn:
        conn.execute(
            t.placement_restart.insert().values(
                placement_id=body["id"], at=clock.now(), source="runner", reason="network"
            )
        )
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(flapping_since=clock.now())
        )
    downgrade(migrated, _before(migrated, revision))
    assert current_revision(migrated) == _before(migrated, revision)
    assert "placement_restart" not in inspect(migrated).get_table_names()
    assert "flapping_since" not in {c["name"] for c in inspect(migrated).get_columns("placement")}
    migrate(migrated)
    assert current_revision(migrated) == head_revision(migrated)
    indexes = {i["name"] for i in inspect(migrated).get_indexes("placement_restart")}
    assert "ix_placement_restart_placement" in indexes
    with migrated.connect() as conn:
        assert conn.execute(select(func.count()).select_from(t.placement_restart)).scalar() == 0
        assert conn.execute(select(t.placement.c.flapping_since)).scalars().all() == [None]


def test_the_flapping_request_downgrade_drops_the_column_and_the_upgrade_keeps_the_placement(
    make_client: Any, migrated: Engine
) -> None:
    """20261208150000 down and up again with a placement that names its request: the downgrade
    drops the column and keeps the row; the upgrade keeps the row with the column null."""
    from sqlalchemy import inspect, select, update

    from maity_hub import tables as t
    from tests import flow
    from tests.test_placements import REPOSITORY, Setup, allow_instances, placed
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    revision = "20261208150000_plc_flapping_req"
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 2)
    body = placed(Setup(owner, runner, client, agent, migrated))
    with migrated.begin() as conn:
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == body["id"])
            .values(flapping_request_id="req-migration")
        )
    downgrade(migrated, _before(migrated, revision))
    assert current_revision(migrated) == _before(migrated, revision)
    assert "flapping_request_id" not in {
        c["name"] for c in inspect(migrated).get_columns("placement")
    }
    with migrated.connect() as conn:
        assert conn.execute(select(t.placement.c.id)).scalars().all() == [body["id"]]
    migrate(migrated)
    assert current_revision(migrated) == head_revision(migrated)
    with migrated.connect() as conn:
        rows = conn.execute(select(t.placement.c.id, t.placement.c.flapping_request_id)).all()
    assert [tuple(r) for r in rows] == [(body["id"], None)]


def test_the_merges_index_is_built_over_existing_events_and_dropped_again(
    migrated: Engine,
) -> None:
    """20261210125948 (§6.11 the overview's merges): the upgrade builds
    `ix_event_project_kind_subject_seq` over the events already there and rewrites none; the
    downgrade drops the index alone and keeps the events."""
    from sqlalchemy import insert, inspect, select

    from maity_hub import tables as t
    from tests import factory

    revision = "20261210125948_event_merges_inde"
    name = "ix_event_project_kind_subject_seq"
    project_id = factory.project(migrated, "alpha")
    downgrade(migrated, _before(migrated, revision))
    assert name not in {i["name"] for i in inspect(migrated).get_indexes("event")}
    with migrated.begin() as conn:
        conn.execute(
            insert(t.event).values(
                project_id=project_id,
                kind="ticker",
                at=factory.at("2026-12-10T10:00:00Z"),
                audience=[],
                payload={"type": "merge"},
                subject_type="pull_request",
                subject_id="7",
                redacted=False,
            )
        )
    for _ in range(2):  # up, down, up
        migrate(migrated)
        assert current_revision(migrated) == head_revision(migrated)
        [index] = [i for i in inspect(migrated).get_indexes("event") if i["name"] == name]
        assert index["column_names"] == ["project_id", "kind", "subject_type", "seq", "subject_id"]
        with migrated.connect() as conn:
            assert conn.execute(select(t.event.c.subject_id)).scalars().all() == ["7"]
        downgrade(migrated, _before(migrated, revision))
        assert name not in {i["name"] for i in inspect(migrated).get_indexes("event")}
    migrate(migrated)


def test_verdict_set_seq_gets_its_index_and_the_placement_credential_index_goes(
    migrated: Engine,
) -> None:
    """20261213011231 (§9.7, §8.5): the upgrade indexes `chat_verdict.set_seq`, which the
    redaction of a `chat_verdict` event updates by, and drops `ix_placement_credential_id`,
    which `uq_placement_credential_id_active` covers; the downgrade brings the old index back
    and drops the new one, the verdict and its foreign key on `set_seq` kept either way."""
    from sqlalchemy import insert, inspect, select

    from maity_hub import tables as t
    from tests import factory

    revision = "20261213011231_verdict_set_seq"
    project_id = factory.project(migrated, "alpha")
    human_id = factory.human(migrated, "ada")
    with migrated.begin() as conn:
        for kind in ("message", "chat_verdict"):
            conn.execute(
                insert(t.event).values(
                    project_id=project_id,
                    kind=kind,
                    at=factory.at("2026-12-13T01:00:00Z"),
                    audience=[],
                    payload={},
                    redacted=False,
                )
            )
        seqs = (
            conn.execute(
                select(t.event.c.seq).where(t.event.c.project_id == project_id).order_by("seq")
            )
            .scalars()
            .all()
        )
        assert len(seqs) == 2
        conn.execute(
            insert(t.chat_verdict).values(
                message_seq=seqs[0],
                human_id=human_id,
                project_id=project_id,
                conversation_id="mem_alpha",
                value="disagree",
                sentence="Not so.",
                set_seq=seqs[1],
                at=factory.at("2026-12-13T01:00:00Z"),
            )
        )

    def indexes(table: str) -> dict[str | None, list[str | None]]:
        return {i["name"]: i["column_names"] for i in inspect(migrated).get_indexes(table)}

    def kept() -> None:
        with migrated.connect() as conn:
            assert conn.execute(select(t.chat_verdict.c.set_seq)).scalars().all() == [seqs[1]]
        keys = inspect(migrated).get_foreign_keys("chat_verdict")
        assert ["set_seq"] in [k["constrained_columns"] for k in keys]

    for _ in range(2):  # down and up again, twice
        assert current_revision(migrated) == head_revision(migrated)
        assert indexes("chat_verdict")["ix_chat_verdict_set_seq"] == ["set_seq"]
        assert "ix_placement_credential_id" not in indexes("placement")
        kept()
        downgrade(migrated, _before(migrated, revision))
        assert "ix_chat_verdict_set_seq" not in indexes("chat_verdict")
        assert indexes("placement")["ix_placement_credential_id"] == ["credential_id"]
        kept()
        migrate(migrated)


# What 20261121120000_inst_attach moves from `credential` to `instance_attachment` and from
# `agent_session` to `agent_session_project` (§6.17, §5.3).
_ATTACHMENT_MOVED = (
    "dormant_since", "dormant_by", "exchange_seq", "first_after", "first_cursor",
    "ktw_acknowledged_at", "ktw_acknowledged_session", "ktw_acknowledge_by", "ktw_session_id",
    "ktw_reminded_at", "ktw_request_id", "paused_reason", "paused_since", "paused_by",
    "paused_line",
)  # fmt: skip
_POSITION_MOVED = (
    "acknowledged_seq", "not_listening_since", "not_listening_seq", "not_listening_request_id",
)  # fmt: skip


def _reflected(engine: Engine, *names: str) -> dict[str, Any]:
    """The tables as the database has them now: a migration test reads one revision's shape,
    which the current `tables.py` no longer describes."""
    import sqlalchemy as sa

    meta = sa.MetaData()
    return {name: sa.Table(name, meta, autoload_with=engine) for name in names}


def test_inst_attach_moves_each_instance_s_project_state_onto_its_one_attachment(
    engine: Engine,
) -> None:
    """20261121120000_inst_attach (§6.17, "One instance in several projects"): every
    credential becomes one attachment with its own values (attached at its creation, through
    its join, not detached even when revoked), gains its profile as `agent_id`, and every
    session one position row in its membership with its cursor and its episode. The data
    work is two INSERT … SELECT and one UPDATE, whatever the number of rows; the downgrade
    puts every value back, and refuses while an instance is attached to two projects."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete, event, insert, select, update

    from maity_hub import tables as t
    from tests import factory

    revision = "20261121120000_inst_attach"
    before = _before(engine, revision)
    migrate(engine, before)
    # Naive for the reflected tables, which store UTC without a zone as UtcDateTime does.
    aware = datetime(2026, 11, 21, 12, 0, 0, 123456, tzinfo=UTC)
    now = aware.replace(tzinfo=None)
    owner = factory.human(engine, "owner")
    boss = factory.human(engine, "boss")
    alpha = factory.project(engine, "alpha")
    beta = factory.project(engine, "beta")
    factory.membership(engine, alpha, "owner", human_id=owner)

    def agent(**keywords: Any) -> factory.Agent:
        return factory.agent(engine, alpha, owner, "coder", picture=False, **keywords)

    active, revoked, resting, owing = agent(), agent(), agent(), agent()
    replaced = agent(instance="aaaa", with_session=False)
    old = _reflected(engine, "credential", "agent_session")
    credential, session = old["credential"], old["agent_session"]
    with engine.begin() as conn:
        join_id = "join-inst-attach"
        conn.execute(
            insert(t.join_link).values(
                id=join_id, project_id=alpha, token_hash="f" * 64, code_hash="0" * 64,
                role="coder", trust="member", areas=["/"], capabilities=[], created_by=owner,
                created_at=aware, expires_at=aware + timedelta(days=1), failed_attempts=0,
                used_at=aware, agent_id=replaced.agent_id, new_instance=True, replaces="aaaa",
                instance="bbbb",
            )
        )  # fmt: skip

        def change(who: factory.Agent, **values: Any) -> None:
            conn.execute(
                update(credential).where(credential.c.id == who.credential_id).values(**values)
            )

        # 1: active, and confirmed Keep the Why in its session.
        change(
            active,
            ktw_acknowledged_at=now,
            ktw_acknowledged_session=active.session_id,
            last_used_at=now,
        )
        # 2: revoked.
        change(revoked, revoked_at=now, revoked_by=owner, revoked_reason="manual")
        # 3: dormant, and paused by a human who keeps its line.
        change(
            resting,
            dormant_since=now - timedelta(hours=1),
            dormant_by=boss,
            paused_reason="hold on",
            paused_since=now,
            paused_by=boss,
            paused_line=True,
        )
        # 4: an open Keep the Why deadline, reminded, the owner's request filed.
        change(
            owing,
            ktw_session_id=owing.session_id,
            ktw_acknowledge_by=now - timedelta(minutes=5),
            ktw_reminded_at=now,
            ktw_request_id="req-inst-attach",
        )
        # 5: a replaced chain: aaaa revoked, bbbb its successor with the handover numbers.
        change(replaced, revoked_at=now, revoked_reason="replaced")
        conn.execute(
            insert(credential).values(
                id="crd-successor", membership_id=replaced.membership_id, instance="bbbb",
                replaces="aaaa", verifier="0" * 64, created_at=now + timedelta(seconds=1),
                join_id=join_id, exchange_seq=17, first_after=17, first_cursor=23,
            )
        )  # fmt: skip
        # 6: the active instance's session with a position and an open episode, and an
        # ended session before it.
        conn.execute(
            update(session)
            .where(session.c.id == active.session_id)
            .values(
                acknowledged_seq=42,
                not_listening_since=now,
                not_listening_seq=40,
                not_listening_request_id="req-not-listening",
            )
        )
        conn.execute(
            insert(session).values(
                id="ses-ended", credential_id=active.credential_id,
                membership_id=active.membership_id, started_at=now - timedelta(days=1),
                last_seen_at=now - timedelta(days=1), ended_at=now - timedelta(hours=2),
                acknowledged_seq=7,
            )
        )  # fmt: skip
    # 7: one profile in two projects, its instance in each with the same legacy id.
    twin = agent(instance="wle2", with_session=False)
    twin_beta = factory.membership(engine, beta, "coder", agent_id=twin.agent_id)
    crowd = factory.membership(engine, beta, "coder", agent_id=active.agent_id)
    with engine.begin() as conn:
        conn.execute(
            insert(credential).values(
                id="crd-twin-beta", membership_id=twin_beta, instance="wle2",
                verifier="0" * 64, created_at=now,
            )
        )  # fmt: skip
        # More rows add rows, never statements.
        conn.execute(
            insert(credential),
            [
                {
                    "id": f"crd-crowd-{n:04d}", "membership_id": crowd, "instance": f"c{n:04d}",
                    "verifier": "0" * 64, "created_at": now, "paused_line": n % 2 == 0,
                    "dormant_since": now if n % 3 == 0 else None,
                }
                for n in range(300)
            ],
        )  # fmt: skip
        conn.execute(
            insert(session),
            [
                {
                    "id": f"ses-crowd-{n:04d}", "credential_id": f"crd-crowd-{n:04d}",
                    "membership_id": crowd, "started_at": now, "last_seen_at": now,
                    "acknowledged_seq": n, "live": True,
                }
                for n in range(300)
            ],
        )  # fmt: skip

    def old_rows() -> tuple[dict[str, Any], dict[str, Any]]:
        shape = _reflected(engine, "credential", "agent_session")
        with engine.connect() as conn:
            credentials = {r.id: r._asdict() for r in conn.execute(select(shape["credential"]))}
            sessions = {r.id: r._asdict() for r in conn.execute(select(shape["agent_session"]))}
        return credentials, sessions

    credentials, sessions = old_rows()
    assert len(credentials) == 5 + 1 + 2 + 300  # the factory's, the successor, twins, crowd
    statements: list[tuple[str, str]] = []

    def count(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        words = statement.split()
        verb = words[0].upper() if words else ""
        if verb == "INSERT":
            target = words[2].strip('"`')
        elif verb == "UPDATE":
            target = words[1].strip('"`')
        else:
            return
        if target != "alembic_version" and not target.startswith("_alembic_tmp_"):
            statements.append((verb, target))

    event.listen(engine, "before_cursor_execute", count)
    try:
        migrate(engine, revision)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    # Two INSERT … SELECT and one UPDATE, whatever the number of rows (persistence.md).
    assert sorted(statements) == [
        ("INSERT", "agent_session_project"),
        ("INSERT", "instance_attachment"),
        ("UPDATE", "credential"),
    ], statements

    new = _reflected(engine, "credential", "instance_attachment", "agent_session_project")
    with engine.connect() as conn:
        attachments = [r._asdict() for r in conn.execute(select(new["instance_attachment"]))]
        positions = [r._asdict() for r in conn.execute(select(new["agent_session_project"]))]
        profiles: dict[str, str] = dict(
            conn.execute(select(new["credential"].c.id, new["credential"].c.agent_id)).all()
        )
        memberships = dict(conn.execute(select(t.membership.c.id, t.membership.c.agent_id)).all())
    # One attachment per credential, with its own values.
    assert sorted(a["credential_id"] for a in attachments) == sorted(credentials)
    for attached in attachments:
        was = credentials[attached["credential_id"]]
        assert attached["membership_id"] == was["membership_id"]
        assert attached["instance"] == was["instance"]
        assert attached["attached_at"] == was["created_at"]
        assert attached["join_id"] == was["join_id"]
        assert attached["attached_by"] is None
        # Revoked ones too stay attached (QA4).
        assert attached["detached_at"] is None and attached["detached_reason"] is None
        moved = {name: attached[name] for name in _ATTACHMENT_MOVED}
        assert moved == {name: was[name] for name in _ATTACHMENT_MOVED}, was["id"]
    # Every credential has the profile of its membership.
    assert profiles == {c: memberships[w["membership_id"]] for c, w in credentials.items()}
    assert profiles["crd-twin-beta"] == profiles[twin.credential_id] == twin.agent_id
    by_credential = {a["credential_id"]: a for a in attachments}
    assert by_credential["crd-twin-beta"]["membership_id"] == twin_beta
    assert by_credential[twin.credential_id]["membership_id"] == twin.membership_id
    assert by_credential[resting.credential_id]["paused_by"] == boss  # spot checks
    assert by_credential["crd-successor"]["first_cursor"] == 23
    # One position row per session, in its membership, with its cursor and its episode.
    assert sorted(p["session_id"] for p in positions) == sorted(sessions)
    for position in positions:
        was = sessions[position["session_id"]]
        assert position["membership_id"] == was["membership_id"]
        assert {name: position[name] for name in _POSITION_MOVED} == {
            name: was[name] for name in _POSITION_MOVED
        }
    [episode] = [p for p in positions if p["session_id"] == active.session_id]
    assert (episode["acknowledged_seq"], episode["not_listening_seq"]) == (42, 40)

    # A clean downgrade puts every value back.
    downgrade(engine, before)
    assert current_revision(engine) == before
    assert old_rows() == (credentials, sessions)

    # Attached to a second project, the instance cannot go back to one membership.
    migrate(engine, revision)
    second = factory.attach(engine, active, factory.project(engine, "gamma"))
    _refused_before_any_change(engine, "a credential has more than one instance_attachment row")
    with engine.begin() as conn:  # the rows go, as only a restore would remove them
        conn.execute(
            delete(t.agent_session_project).where(t.agent_session_project.c.membership_id == second)
        )
        conn.execute(
            delete(t.instance_attachment).where(t.instance_attachment.c.membership_id == second)
        )
    downgrade(engine, before)
    assert current_revision(engine) == before
    assert old_rows() == (credentials, sessions)


def _refused_before_any_change(engine: Engine, condition: str) -> None:
    """The downgrade of 20261121120000_inst_attach refuses, naming `condition`, before its
    first DDL: PostgreSQL and SQLite would roll a later failure back, MariaDB would not, so
    every engine stays at the revision with the schema untouched. The message advises no
    detach, which keeps the row, but a restore."""
    from sqlalchemy import inspect

    revision = "20261121120000_inst_attach"
    with pytest.raises(RuntimeError, match=condition) as refused:
        downgrade(engine, _before(engine, revision))
    assert "database restore" in str(refused.value)
    assert "detach" not in str(refused.value)
    assert current_revision(engine) == revision
    shape = inspect(engine)
    credential = {c["name"] for c in shape.get_columns("credential")}
    assert "agent_id" in credential and "membership_id" not in credential
    session = {c["name"] for c in shape.get_columns("agent_session")}
    assert "membership_id" not in session and "acknowledged_seq" not in session
    assert "attach" in {c["name"] for c in shape.get_columns("join_link")}
    assert {"instance_attachment", "agent_session_project"} <= set(shape.get_table_names())


def _at_inst_attach(engine: Engine) -> tuple[str, str, Any]:
    """The database at 20261121120000_inst_attach with an owner, projects alpha and beta,
    and one agent in alpha whose credential and live session fit the older schema."""
    from tests import factory

    migrate(engine, "20261121120000_inst_attach")
    owner = factory.human(engine, "owner")
    alpha = factory.project(engine, "alpha")
    beta = factory.project(engine, "beta")
    factory.membership(engine, alpha, "owner", human_id=owner)
    return alpha, beta, factory.agent(engine, alpha, owner, "coder")


def test_inst_attach_downgrade_refuses_a_credential_with_two_attachments(
    engine: Engine,
) -> None:
    """A credential attached to two projects, the second one detached: the row stays, so
    the downgrade still refuses."""
    from sqlalchemy import update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    _, beta, agent = _at_inst_attach(engine)
    with engine.begin() as conn:  # no live session: only the attachment is doubled
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.id == agent.session_id)
            .values(live=None, ended_at=clock.now())
        )
    second = factory.attach(engine, agent, beta)
    with engine.begin() as conn:
        conn.execute(
            update(t.instance_attachment)
            .where(t.instance_attachment.c.membership_id == second)
            .values(detached_at=clock.now(), detached_reason="detached")
        )
    _refused_before_any_change(engine, "a credential has more than one instance_attachment row")


def test_inst_attach_downgrade_refuses_a_session_with_two_positions(engine: Engine) -> None:
    from sqlalchemy import insert

    from maity_hub import tables as t
    from tests import factory

    _, beta, agent = _at_inst_attach(engine)
    in_beta = factory.membership(engine, beta, "coder", agent_id=agent.agent_id)
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_session_project).values(
                session_id=agent.session_id, membership_id=in_beta, acknowledged_seq=0
            )
        )
    _refused_before_any_change(engine, "a session has more than one agent_session_project row")


def test_inst_attach_downgrade_refuses_a_session_without_a_position(engine: Engine) -> None:
    from sqlalchemy import insert

    from maity_hub import clock
    from maity_hub import tables as t

    _, _, agent = _at_inst_attach(engine)
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_session).values(
                id="ses-nowhere", credential_id=agent.credential_id, started_at=clock.now(),
                last_seen_at=clock.now(), ended_at=clock.now(),
            )
        )  # fmt: skip
    _refused_before_any_change(engine, "a session has no agent_session_project row")


def test_inst_attach_downgrade_refuses_a_credential_without_an_attachment(
    engine: Engine,
) -> None:
    from sqlalchemy import insert

    from maity_hub import clock
    from maity_hub import tables as t

    _, _, agent = _at_inst_attach(engine)
    with engine.begin() as conn:
        conn.execute(
            insert(t.credential).values(
                id="crd-nowhere", agent_id=agent.agent_id, instance="zzzz", verifier="0" * 64,
                created_at=clock.now(),
            )
        )  # fmt: skip
    _refused_before_any_change(engine, "a credential has no instance_attachment row")


def test_acct_lock_rows_backfills_every_human_without_one_and_its_downgrade_keeps_them(
    engine: Engine,
) -> None:
    """A human made after 0076 got its `account_lock` row only on first need; the backfill gives
    every human one, leaves an existing row as it is, and the downgrade deletes nothing."""
    from sqlalchemy import insert, select

    from maity_hub import clock
    from maity_hub import tables as t

    rev = "20261123120000_acct_lock_rows"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    with engine.begin() as conn:
        for n in ("1", "2"):
            conn.execute(
                insert(t.human).values(
                    id=f"hum-{n}", handle=f"h{n}", display_name=n, password_hash="x",
                    created_at=clock.now(),
                )
            )  # fmt: skip
        conn.execute(insert(t.account_lock).values(human_id="hum-1"))  # made on first need

    def rows() -> list[str]:
        with engine.connect() as conn:
            found = conn.execute(select(t.account_lock.c.human_id).order_by("human_id"))
            return [str(r) for r in found.scalars()]

    assert rows() == ["hum-1"]
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    assert rows() == ["hum-1", "hum-2"]
    downgrade(engine, _before(engine, rev))
    assert rows() == ["hum-1", "hum-2"]


def test_own_approvals_marks_the_agents_whose_owner_is_no_member_and_reads_the_defaults(
    engine: Engine,
) -> None:
    """§2.3 "Own approvals": an agent membership whose owner held no membership of its project
    when the agent joined (by the rows' joined_at and removed_at) is marked `joined_outside`;
    one whose owner was a member then is not, whatever came after, nor is a human. The two
    policy columns stay null, which reads as 1 and `members`; the downgrade drops all three
    columns."""
    from sqlalchemy import inspect, select

    from maity_hub import policy
    from maity_hub import tables as t
    from tests import factory

    rev = "20261123140000_own_approvals"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    from sqlalchemy import update

    member, stranger = factory.human(engine, "member"), factory.human(engine, "stranger")
    elsewhere, gone = factory.human(engine, "elsewhere"), factory.human(engine, "gone")
    project_id = factory.project(engine, "alpha")
    beta = factory.project(engine, "beta")
    factory.membership(engine, project_id, "owner", human_id=member)
    factory.membership(engine, beta, "coder", human_id=elsewhere)  # a member of beta only
    later = factory.human(engine, "later")
    removed = factory.membership(engine, project_id, "coder", human_id=gone)
    joined_later = factory.membership(engine, project_id, "coder", human_id=later)
    early, back = factory.human(engine, "early"), factory.human(engine, "back")
    left_first = factory.membership(engine, project_id, "coder", human_id=early)
    before = factory.human(engine, "before")
    left_before = factory.membership(engine, project_id, "coder", human_id=before)
    first_stay = factory.membership(engine, project_id, "coder", human_id=back)
    with engine.begin() as conn:  # a removed row first, so the rejoin's row can be inserted
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == first_stay)
            .values(active=None, removed_at=factory.at("2026-10-20T10:00:00Z"))
        )
    second_stay = factory.membership(engine, project_id, "coder", human_id=back)
    own = factory.agent(engine, project_id, member, "coder", picture=False).agent_id
    outside = factory.agent(engine, project_id, stranger, "coder", picture=False).agent_id
    other_project = factory.agent(engine, project_id, elsewhere, "coder", picture=False).agent_id
    left = factory.agent(engine, project_id, gone, "coder", picture=False).agent_id
    came_in_outside = factory.agent(engine, project_id, later, "coder", picture=False).agent_id
    owner_left_first = factory.agent(engine, project_id, early, "coder", picture=False).agent_id
    owner_rejoined = factory.agent(engine, project_id, back, "coder", picture=False).agent_id
    owner_left_before = factory.agent(engine, project_id, before, "coder", picture=False).agent_id
    t0 = factory.at("2026-11-01T10:00:00Z")
    with engine.begin() as conn:
        conn.execute(update(t.membership).values(joined_at=t0))  # everyone joined together
        # Removed the moment its agent joined: no membership at the agent's join.
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == left_first)
            .values(active=None, removed_at=t0)
        )
        # Left a day before its agent joined, never back: outside.
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == left_before)
            .values(
                joined_at=factory.at("2026-10-01T10:00:00Z"),
                active=None,
                removed_at=factory.at("2026-10-31T10:00:00Z"),
            )
        )
        # Left before, came back before its agent joined: the second row counts.
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == first_stay)
            .values(joined_at=factory.at("2026-10-01T10:00:00Z"))
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == second_stay)
            .values(joined_at=factory.at("2026-10-25T10:00:00Z"))
        )
        # Left after its agent joined (review A2211, case D): the row stays (§6.2).
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == removed)
            .values(active=None, removed_at=factory.at("2026-11-02T10:00:00Z"))
        )
        # Became a member only after its agent joined (case B): the history marks it.
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == joined_later)
            .values(joined_at=factory.at("2026-11-03T10:00:00Z"))
        )
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    with engine.connect() as conn:
        marked = dict(
            conn.execute(
                select(t.membership.c.agent_id, t.membership.c.joined_outside).where(
                    t.membership.c.agent_id.is_not(None)
                )
            ).all()
        )
        humans = conn.execute(
            select(t.membership.c.joined_outside).where(t.membership.c.human_id.is_not(None))
        ).scalars()
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    assert marked == {
        own: False,
        outside: True,
        other_project: True,
        left: False,  # a member when it joined: never outside, whatever came after
        came_in_outside: True,  # its owner joined after it: outside for good (§2.3)
        owner_left_first: True,  # removed at the agent's join: held nothing then
        owner_rejoined: False,  # an earlier removed row does not hide the rejoin
        owner_left_before: True,  # an ended row before the agent's join holds nothing then
    }
    assert set(humans) == {False}
    assert (project.own_approvals, project.own_agents) == (None, None)
    assert (policy.own_approvals(project), policy.own_agents(project)) == (1, "members")
    downgrade(engine, _before(engine, rev))
    columns = {c["name"] for c in inspect(engine).get_columns("membership")}
    assert "joined_outside" not in columns
    project_columns = {c["name"] for c in inspect(engine).get_columns("project")}
    assert not {"own_approvals", "own_agents"} & project_columns


def test_review_signer_adds_two_null_columns_and_drops_them_again(engine: Engine) -> None:
    """§2.3 "Own approvals": `event.review_signer` and `event.review_pr` arrive null on every
    existing event (a review result stored before has no record and counts as no own
    approval), with their index; the downgrade drops them and the upgrade adds them again."""
    from sqlalchemy import inspect, select, text

    from maity_hub import tables as t
    from tests import factory

    rev = "20261123170000_review_signer"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    project_id = factory.project(engine, "alpha")
    with engine.begin() as conn:  # the table as it is before the revision: plain SQL
        conn.execute(
            text(
                "INSERT INTO event (project_id, kind, at, audience, payload, redacted) "
                "VALUES (:project, 'message', :at, '[]', :payload, :redacted)"
            ),
            {
                "project": project_id,
                "at": factory.at("2026-11-20T10:00:00Z"),
                "payload": '{"type": "review_result"}',
                "redacted": False,
            },
        )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            stored = conn.execute(select(t.event.c.review_signer, t.event.c.review_pr)).all()
        assert stored == [(None, None)]
        indexes = {i["name"] for i in inspect(engine).get_indexes("event")}
        assert "ix_event_review_pr" in indexes
        downgrade(engine, _before(engine, rev))
        columns = {c["name"] for c in inspect(engine).get_columns("event")}
        assert not {"review_signer", "review_pr"} & columns
        assert "ix_event_review_pr" not in {i["name"] for i in inspect(engine).get_indexes("event")}
    migrate(engine)


def test_the_review_signer_downgrade_keeps_the_event_seq_autoincrement_and_its_high_mark_on_sqlite(
    engine: Engine,
) -> None:
    """The downgrade rebuilds `event` on SQLite: AUTOINCREMENT stays, and the seq of a highest
    event deleted before it is not handed out again, after the downgrade nor after the upgrade
    back (0002, §8.1: a reader that read it would skip the next one)."""
    if engine.dialect.name != "sqlite":
        return
    from datetime import UTC, datetime

    from tests import factory

    rev = "20261123170000_review_signer"
    migrate(engine, rev)
    project = factory.project(engine, "seqs")

    def ddl() -> str:
        with engine.connect() as conn:
            sql: str = conn.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'event'"
            ).scalar_one()
        return sql

    def insert_one() -> int:
        with engine.begin() as conn:
            seq = conn.exec_driver_sql(
                "INSERT INTO event (project_id, kind, at, audience, payload, redacted)"
                " VALUES (?, 'message', ?, '[\"all\"]', '{}', 0)",
                (project, datetime(2026, 11, 23, 17, 0, tzinfo=UTC)),
            ).lastrowid
        assert isinstance(seq, int)
        return seq

    first, second = insert_one(), insert_one()
    assert second == first + 1
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM event WHERE seq = ?", (second,))
    downgrade(engine, _before(engine, rev))
    assert "AUTOINCREMENT" in ddl()
    after_downgrade = insert_one()
    assert after_downgrade == second + 1  # not `second` again
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM event WHERE seq = ?", (after_downgrade,))
    freed = insert_one()
    assert freed == after_downgrade + 1  # AUTOINCREMENT: a freed highest seq stays unused
    migrate(engine, rev)
    assert "AUTOINCREMENT" in ddl()
    assert insert_one() == freed + 1


def test_org_link_check_adds_two_null_columns_and_its_downgrade_drops_organisation_links(
    engine: Engine,
) -> None:
    """§11.4: `forge_link.forge_user_id` and `owner_ok_at` arrive null on a user account's link
    and change nothing for it; the downgrade deletes the links to installations on a forge
    organisation, which only this revision's code writes (the lead's ruling Q3), keeps every
    other link, and drops both columns."""
    from sqlalchemy import inspect, select, text, update

    from maity_hub import tables as t
    from tests import factory

    rev = "20261124170513_org_link_check"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    human_id = factory.human(engine, "maintainer")
    at = factory.at("2026-11-24T10:00:00Z")
    with engine.begin() as conn:  # the table as it is before the revision: plain SQL
        conn.execute(
            text(
                "INSERT INTO forge_link (id, human_id, forge, installation_id, account_id, "
                "account_login, account_type, repository_selection, status, linked_at, "
                "checked_at) VALUES ('fgl-user', :human, 'github', 7, 42, 'maintainer-gh', "
                "'User', 'selected', 'active', :at, :at)"
            ),
            {"human": human_id, "at": at},
        )
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)
    with engine.connect() as conn:
        stored = conn.execute(select(t.forge_link.c.forge_user_id, t.forge_link.c.owner_ok_at))
        assert stored.all() == [(None, None)]
    with engine.begin() as conn:  # a link this revision's code writes
        conn.execute(
            text(
                "INSERT INTO forge_link (id, human_id, forge, installation_id, account_id, "
                "account_login, account_type, repository_selection, status, linked_at, "
                "checked_at) VALUES ('fgl-org', :human, 'github', 8, 99, 'acme', "
                "'Organization', 'all', 'active', :at, :at)"
            ),
            {"human": human_id, "at": at},
        )
        conn.execute(
            update(t.forge_link)
            .where(t.forge_link.c.id == "fgl-org")
            .values(forge_user_id=42, owner_ok_at=at)
        )
    downgrade(engine, _before(engine, rev))
    columns = {c["name"] for c in inspect(engine).get_columns("forge_link")}
    assert not {"forge_user_id", "owner_ok_at"} & columns
    with engine.connect() as conn:
        kept = conn.execute(text("SELECT id FROM forge_link ORDER BY id")).scalars().all()
    assert kept == ["fgl-user"]
    migrate(engine)


def test_outside_claims_reads_the_defaults_on_older_rows_and_its_downgrade_drops_it_all(
    engine: Engine,
) -> None:
    """§6.1, §6.4, §6.5: a project from before the revision reads `per_card`, `human` and no
    cap from its null columns, and a card from before it reads `open_to_outsiders: false`; the
    claim request table arrives empty with its one-pending key; the downgrade drops the table
    and the four columns, a filed request included, and the upgrade adds them again."""
    from sqlalchemy import inspect, select, update

    from maity_hub import clock, policy
    from maity_hub import tables as t
    from maity_hub.ids import new_id
    from tests import factory

    rev = "20261126090000_outside_claims"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    project_id = factory.project(engine, "alpha")
    owner = factory.human(engine, "owner")
    member = factory.membership(engine, project_id, "owner", human_id=owner)
    with engine.begin() as conn:  # the card as it is before the revision: its own columns
        columns = {c["name"] for c in inspect(conn).get_columns("card")}
        assert "open_to_outsiders" not in columns
    card_id = factory.card(engine, project_id, member)
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
            card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
            assert conn.execute(select(t.claim_request)).all() == []
        assert (project.looking_for_coders, project.outside_claims) == (None, None)
        assert project.outside_claims_max is None
        shown = policy.of(project)
        assert [shown[f] for f in ("looking_for_coders", "outside_claims")] == ["per_card", "human"]
        assert shown["outside_claims_max"] is None
        assert card.open_to_outsiders is False
        uniques = {u["name"] for u in inspect(engine).get_unique_constraints("claim_request")}
        assert "uq_claim_request_one_pending" in uniques
        with engine.begin() as conn:  # a request filed and a value set: both go down with it
            conn.execute(
                update(t.project)
                .where(t.project.c.id == project_id)
                .values(looking_for_coders="all", outside_claims="direct", outside_claims_max=2)
            )
            conn.execute(
                update(t.card).where(t.card.c.id == card_id).values(open_to_outsiders=True)
            )
            conn.execute(
                t.claim_request.insert().values(
                    id=new_id("claim_request"),
                    project_id=project_id,
                    task_id=card_id,
                    member_id=member,
                    instance="wle2",
                    owner_id=owner,
                    status="pending",
                    pending=True,
                    requested_at=clock.now(),
                    lapses_at=clock.now(),
                )
            )
        downgrade(engine, _before(engine, rev))
        assert "claim_request" not in inspect(engine).get_table_names()
        project_columns = {c["name"] for c in inspect(engine).get_columns("project")}
        assert not {"looking_for_coders", "outside_claims", "outside_claims_max"} & project_columns
        assert "open_to_outsiders" not in {c["name"] for c in inspect(engine).get_columns("card")}
    migrate(engine)


def test_claims_epoch_arrives_0_old_declines_get_epoch_0_and_the_downgrade_drops_both(
    engine: Engine,
) -> None:
    """§6.5 "An outsider's claim": `card.claims_epoch` is 0 on a card from before the
    revision, and a request declined before it gets `decided_epoch = 0`, so a decline from
    before the deploy blocks from the deploy on; a pending or confirmed one stays null. A
    project from before it reads `outside_claim_requests_open_max` 3 (§6.1). The downgrade
    drops the three columns, raised and set values included, and the upgrade adds them
    again."""
    from sqlalchemy import inspect, select, update

    from maity_hub import clock, policy
    from maity_hub import tables as t
    from maity_hub.ids import new_id
    from tests import factory

    rev = "20261201120000_claims_epoch"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns(table: str) -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns(table)}

    assert "claims_epoch" not in columns("card")
    assert "decided_epoch" not in columns("claim_request")
    assert "outside_claim_requests_open_max" not in columns("project")
    project_id = factory.project(engine, "alpha")
    owner = factory.human(engine, "o")
    member = factory.membership(engine, project_id, "owner", human_id=owner)
    card_id = factory.card(engine, project_id, member)
    requests = {}
    with engine.begin() as conn:  # the request rows as they are before the revision
        for status in ("declined", "confirmed", "pending"):
            requests[status] = new_id("claim_request")
            conn.execute(
                t.claim_request.insert().values(
                    id=requests[status],
                    project_id=project_id,
                    task_id=card_id,
                    member_id=member,
                    instance="wle2",
                    owner_id=owner,
                    status=status,
                    pending=True if status == "pending" else None,
                    reason="not_a_fit" if status == "declined" else None,
                    requested_at=clock.now(),
                    lapses_at=clock.now(),
                )
            )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            epochs = conn.execute(select(t.card.c.claims_epoch)).scalars().all()
            stamped = dict(
                conn.execute(select(t.claim_request.c.status, t.claim_request.c.decided_epoch))
                .tuples()
                .all()
            )
        assert epochs == [0]
        assert stamped == {"declined": 0, "confirmed": None, "pending": None}
        with engine.connect() as conn:
            project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        assert project.outside_claim_requests_open_max == 3
        assert policy.of(project)["outside_claim_requests_open_max"] == 3
        with engine.begin() as conn:
            conn.execute(update(t.card).values(claims_epoch=t.card.c.claims_epoch + 3))
            conn.execute(update(t.project).values(outside_claim_requests_open_max=9))
        downgrade(engine, _before(engine, rev))
        assert "claims_epoch" not in columns("card")
        assert "decided_epoch" not in columns("claim_request")
        assert "outside_claim_requests_open_max" not in columns("project")
    migrate(engine)


def test_key_ids_arrive_null_on_old_rows_and_the_downgrade_drops_them(engine: Engine) -> None:
    """hub/context/secrets.md: a recovery code and a known source from before the revision
    keep their rows and read `key_id` None (no backfill); a row written after it names its
    key. The downgrade drops both columns and keeps the rows, and the upgrade adds them
    again."""
    from sqlalchemy import inspect, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261202130000_key_ids"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns(table: str) -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns(table)}

    assert "key_id" not in columns("recovery_code")
    assert "key_id" not in columns("known_source")
    human = factory.human(engine, "o")
    with engine.begin() as conn:  # the rows as they are before the revision
        conn.execute(t.recovery_code.insert().values(human_id=human, code_hash="c" * 64))
        conn.execute(
            t.known_source.insert().values(
                human_id=human, fingerprint="f" * 64, last_at=clock.now()
            )
        )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            codes = conn.execute(select(t.recovery_code.c.code_hash, t.recovery_code.c.key_id))
            sources = conn.execute(select(t.known_source.c.fingerprint, t.known_source.c.key_id))
            assert [tuple(r) for r in codes] == [("c" * 64, None)]
            assert [tuple(r) for r in sources] == [("f" * 64, None)]
        with engine.begin() as conn:
            conn.execute(update(t.recovery_code).values(key_id="0123456789ab"))
            conn.execute(update(t.known_source).values(key_id="0123456789ab"))
        downgrade(engine, _before(engine, rev))
        assert "key_id" not in columns("recovery_code")
        assert "key_id" not in columns("known_source")
        with engine.connect() as conn:
            assert conn.execute(select(t.recovery_code.c.code_hash)).scalars().all() == ["c" * 64]
            assert conn.execute(select(t.known_source.c.fingerprint)).scalars().all() == ["f" * 64]
    migrate(engine)


def test_request_tombstone_brings_an_earlier_redaction_to_every_event_of_its_request(
    engine: Engine,
) -> None:
    """20261205184453_request_tombstone (§20.8, §8.5): a report proposal redacted before the
    revision has its request's created event as a tombstone and its forward, claim and
    withdrawal as written. The revision gives each of those the tombstone with the proposal's
    stored redaction (`at`, `by`, `reason`) and one `event_redacted` to the event's own
    audience, by the redactor's membership. It leaves the tombstone that was there, the
    ticker's decision item, an event written after the redaction, the events of a proposal
    that is not redacted and another project's events. An event of a personal request, which
    shows only its id and status, gets the tombstone when it stands before the notice of the
    request's created tombstone, and stays when it stands after it or that notice is missing.
    A second run writes nothing."""
    from datetime import timedelta

    from sqlalchemy import insert, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    revision = "20261205184453_request_tombstone"
    migrate(engine, _before(engine, revision))
    here, elsewhere = factory.project(engine, "tombstones"), factory.project(engine, "elsewhere")
    redactor = factory.human(engine, "redactor")
    member = factory.membership(engine, here, "admin", human_id=redactor)
    now = clock.now()
    redaction = {"at": "2026-11-20T10:00:00Z", "by": redactor, "reason": "a secret"}
    tombstone = {"redacted": True, **redaction}
    placeholder = "[redacted jour fixe proposal]"

    def proposal(n: int, request_id: str | None, mark: dict[str, Any] | None) -> dict[str, Any]:
        text = None if mark else f"Proposal {n}"
        return {
            "id": f"r{n}", "title": text, "reason": text, "topic_id": None,
            "statement_proposal_id": None, "triage": "to_owner", "humans_only": False,
            "decision": None, "request_id": request_id, "task_id": None, "redaction": mark,
        }  # fmt: skip

    report = {
        "by": None, "source": "hub", "summary": None, "summary_redaction": None,
        "findings": [], "proposals_not_carded": [],
        "proposals": [
            proposal(1, "req-redacted", redaction),
            proposal(2, "req-open", None),
            proposal(3, None, redaction),  # decided by the moderator: no request
            proposal(4, "req-personal", redaction),
            proposal(5, "req-unplaced", redaction),
        ],
    }  # fmt: skip

    def row(project_id: str, kind: str, request_id: str, **values: Any) -> dict[str, Any]:
        shown = {"id": request_id, "title": "Rotate the deploy key", "summary": "two years old"}
        return {
            "project_id": project_id, "kind": kind, "at": now, "subject_type": "request",
            "subject_id": request_id, "audience": [f"member:{redactor}"],
            "conversation_id": None, "payload": shown, "redacted": False,
            "actor_membership": None, **values,
        }  # fmt: skip

    later = {"id": "req-redacted", "title": placeholder, "summary": None, "status": "answered"}

    def personal(request_id: str) -> dict[str, Any]:
        return {"id": request_id, "personal": True, "status": "withdrawn"}

    rows = [
        row(here, "request_created", "req-redacted", payload=tombstone, redacted=True),
        row(here, "event_redacted", "1", subject_type="event", payload={"seq": 1, "reason": "x"}),
        row(here, "request_forwarded", "req-redacted", audience=["trust:admin"]),
        row(here, "request_claimed", "req-redacted", audience=["trust:admin", "member:agt-x"]),
        row(here, "request_withdrawn", "req-redacted"),
        row(here, "ticker", "req-redacted", payload={"type": "decision", "text": "Decided"}),
        row(here, "request_answered", "req-redacted", payload=later),  # after the redaction
        row(here, "request_created", "req-open"),
        row(here, "request_forwarded", "req-open"),
        row(elsewhere, "request_forwarded", "req-redacted"),  # another project's event
        # A personal request's events show its id and status: judged by their place, before or
        # after the notice of the created tombstone (seq 11, announced by seq 13).
        row(here, "request_created", "req-personal", payload=tombstone, redacted=True),
        row(here, "request_withdrawn", "req-personal", payload=personal("req-personal")),
        row(here, "event_redacted", "11", subject_type="event", payload={"seq": 11, "reason": "x"}),
        row(here, "request_withdrawn", "req-personal", payload=personal("req-personal")),
        # A created tombstone nothing announced: the place of the next event is unknown.
        row(here, "request_created", "req-unplaced", payload=tombstone, redacted=True),
        row(here, "request_withdrawn", "req-unplaced", payload=personal("req-unplaced")),
    ]
    with engine.begin() as conn:
        conn.execute(
            insert(t.jour_fixe_round).values(
                id="jfx-earlier", project_id=here, status="reported", trigger="manual",
                scheduled_for=now, steps=[], invited=[], absent=[], answers_received=0,
                posts=[], report=report, created_at=now,
            )
        )  # fmt: skip
        for values in rows:  # one at a time: the seqs follow the list
            conn.execute(insert(t.event).values(**values))

    from sqlalchemy import inspect

    # The columns this revision knows: a later one adds to `event` (`wake_target`).
    present = {column["name"] for column in inspect(engine).get_columns("event")}
    known = [c for c in t.event.c if c.name in present]

    def stored() -> list[Any]:
        with engine.connect() as conn:
            return list(conn.execute(select(*known).order_by(t.event.c.seq)))

    before = stored()
    assert [r.kind for r in before] == [r["kind"] for r in rows]
    assert [r.seq for r in before] == list(range(1, len(rows) + 1))  # the notices name 1 and 11
    created, old_notice, forwarded, claimed, withdrawn, ticker, answered, *others = before
    placed_before = others[4]  # the personal request's event before its created notice
    rewritten = (forwarded, claimed, withdrawn, placed_before)
    others.remove(placed_before)
    migrate(engine, revision)
    after = stored()
    by_seq = {r.seq: r for r in after}
    for was in rewritten:  # the proposal's own redaction, on each
        assert by_seq[was.seq].redacted and by_seq[was.seq].payload == tombstone
        assert by_seq[was.seq].audience == was.audience and by_seq[was.seq].kind == was.kind
    # As they were: among them the personal request's event after the notice, and the event
    # whose place is unknown.
    for was in (created, old_notice, ticker, answered, *others):
        assert tuple(by_seq[was.seq]) == tuple(was)
    notices = after[len(before) :]
    assert [(n.kind, n.subject_type, n.subject_id) for n in notices] == [
        ("event_redacted", "event", str(was.seq)) for was in rewritten
    ]
    for notice, was in zip(notices, rewritten, strict=True):
        assert notice.payload == {"seq": was.seq, "reason": "a secret"}
        assert notice.audience == was.audience and notice.project_id == here
        assert notice.actor_membership == member and notice.actor_session_id is None
        assert not notice.redacted and notice.wakes is None
        assert notice.at >= now - timedelta(seconds=1)  # written now, not at the redaction's time
    assert "Rotate the deploy key" not in " ".join(
        str(r.payload) for r in after if r.subject_id == "req-redacted" and r.project_id == here
    )
    downgrade(engine, _before(engine, revision))  # changes nothing
    assert [tuple(r) for r in stored()] == [tuple(r) for r in after]
    migrate(engine, revision)  # a second run: no event rewritten, no second notice
    assert [tuple(r) for r in stored()] == [tuple(r) for r in after]


def test_briefing_texts_copy_the_onboarding_briefing_and_stored_guides_and_keep_them(
    engine: Engine,
) -> None:
    """§6.28: the revision copies each project's onboarding briefing into its `project` text,
    with the setting's version, writer and time, and each project role's stored guide into
    `guides.role.<name>`, its writer found by the stored handle; both stay where they were. The
    new columns read their defaults on old rows. The downgrade drops the tables and columns and
    leaves the setting and the guides, and the upgrade copies them again."""
    from sqlalchemy import inspect, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261206104504_briefing_texts"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    assert "briefing_text" not in inspect(engine).get_table_names()
    owner = factory.human(engine, "o")
    plain = factory.project(engine, "plain")
    project_id = factory.project(engine, "alpha")
    onboarding = {
        "briefing": "Start with the README.",
        "check_in_with": "coordinator",
        "version": 3,
        "by": {"id": owner, "handle": "o", "kind": "human"},
        "updated_at": "2026-11-02T08:00:00Z",
    }
    roles = [
        {"name": "legal", "base": "reviewer", "description": "", "guide": "You check.",
         "guide_by": "o"},
        {"name": "bare", "base": "coder", "description": "", "guide": "", "guide_by": None},
        {"name": "lost", "base": "writer", "description": "", "guide": "Gone.",
         "guide_by": "nobody"},
        # A former handle of the author still finds them (§6.24).
        {"name": "renamed", "base": "writer", "description": "", "guide": "Old name.",
         "guide_by": "old-o"},
        # A project role that kept a built-in role's name: its path would be the built-in
        # role's, so it is not copied and keeps reading its stored guide.
        {"name": "marketing", "base": "writer", "description": "", "guide": "Kept.",
         "guide_by": "o"},
    ]  # fmt: skip
    flagged = factory.project(engine, "beta")  # a version that is a JSON boolean
    with engine.begin() as conn:
        row = conn.execute(select(t.project.c.settings).where(t.project.c.id == project_id))
        settings = {**(row.scalar_one() or {}), "onboarding": onboarding}
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id)
            .values(settings=settings, roles=roles)
        )
        conn.execute(
            update(t.project)
            .where(t.project.c.id == flagged)
            .values(settings={"onboarding": {"briefing": "Beta.", "version": True}})
        )
        conn.execute(
            t.handle_alias.insert().values(
                human_id=owner, scope="human", handle="old-o", created_at=clock.now()
            )
        )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            texts = {
                (r.scope_id, r.path): r
                for r in conn.execute(select(t.briefing_text).order_by(t.briefing_text.c.path))
            }
            versions = conn.execute(select(t.briefing_text_version)).all()
            kept = conn.execute(
                select(t.project.c.settings, t.project.c.roles).where(t.project.c.id == project_id)
            ).one()
            human = conn.execute(select(t.human.c.discuss_first).where(t.human.c.id == owner))
            assert human.scalar_one() is False
        assert set(texts) == {
            (project_id, "project"),
            (project_id, "guides.role.legal"),
            (project_id, "guides.role.lost"),
            (project_id, "guides.role.renamed"),
            (flagged, "project"),
        }
        assert texts[(project_id, "guides.role.renamed")].by_id == owner
        assert texts[(flagged, "project")].version == 1  # `true` is no version
        assert all(scope_id != plain for scope_id, _ in texts)
        text = texts[(project_id, "project")]
        assert (text.scope, text.markdown, text.version) == ("project", onboarding["briefing"], 3)
        assert (text.by_kind, text.by_id) == ("human", owner)
        assert text.updated_at.isoformat().startswith("2026-11-02T08:00:00")
        legal = texts[(project_id, "guides.role.legal")]
        assert (legal.markdown, legal.version, legal.by_kind, legal.by_id) == (
            "You check.", 1, "human", owner
        )  # fmt: skip
        lost = texts[(project_id, "guides.role.lost")]
        assert (lost.by_kind, lost.by_id) == ("unknown", None)
        assert len(versions) == 5
        assert kept.settings["onboarding"] == onboarding and kept.roles == roles  # left in place
        downgrade(engine, _before(engine, rev))
        tables = inspect(engine).get_table_names()
        assert not {"briefing_text", "briefing_text_version", "briefing_hold"} & set(tables)
        for table in ("human", "membership"):
            assert "discuss_first" not in {c["name"] for c in inspect(engine).get_columns(table)}
        profile = {c["name"] for c in inspect(engine).get_columns("agent_profile")}
        assert "project_texts" not in profile
    migrate(engine)


def test_avatar_size_source_takes_only_avatar_images_sources_and_the_upgrade_stops_on_another(
    engine: Engine,
) -> None:
    """§6.10: `avatar_size.source` is checked as `avatar_image.source` is. A row the hub never
    writes (here `motif`) stops the upgrade with its count and value and changes nothing; once
    it is gone the upgrade adds the check, which then refuses such a row, and the downgrade
    drops it again."""
    from sqlalchemy import delete, insert, select

    from maity_hub import tables as t
    from tests.test_schema import CHECK_FAILED  # MariaDB: OperationalError 4025

    rev = "20261207005429_avatar_size_sourc"
    before = _before(engine, rev)
    migrate(engine)
    downgrade(engine, before)

    def size(source: str, owner: str) -> Insert:
        return insert(t.avatar_size).values(
            owner_id=owner, source=source, size=64, base_etag="b", data=b"png", etag="e"
        )

    with engine.begin() as conn:
        conn.execute(size("uploaded", "hum-kept"))
        conn.execute(size("motif", "hum-odd"))
        conn.execute(size("motif", "agt-odd"))
    with pytest.raises(RuntimeError, match=r"2 row\(s\) whose source .*: 'motif'\. The hub"):
        migrate(engine, rev)
    assert current_revision(engine) == before
    with engine.begin() as conn:
        conn.execute(delete(t.avatar_size).where(t.avatar_size.c.source == "motif"))
    migrate(engine, rev)
    with engine.connect() as conn:
        kept = conn.execute(select(t.avatar_size.c.owner_id, t.avatar_size.c.source)).all()
    assert [tuple(r) for r in kept] == [("hum-kept", "uploaded")]
    for source in ("forge", "generated"):
        with engine.begin() as conn:
            conn.execute(size(source, f"hum-{source}"))
    # The constraint's name in the error, so that no other failure passes for it.
    with pytest.raises(CHECK_FAILED, match="ck_avatar_size_source"), engine.begin() as conn:
        conn.execute(size("motif", "hum-odd"))
    downgrade(engine, before)
    with engine.begin() as conn:  # the check is gone with the downgrade
        conn.execute(size("motif", "hum-odd"))
        conn.execute(delete(t.avatar_size).where(t.avatar_size.c.source == "motif"))
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)


def test_a_pictures_source_is_checked_exactly_and_the_upgrade_stops_on_a_padded_one(
    engine: Engine,
) -> None:
    """§6.10: `avatar_image.source` and `avatar_size.source` are checked exactly on every
    engine. MariaDB's binary collation pads, so its old check took `'forge '` for `forge`: there
    such rows stop the upgrade, each value with its own count and the exact `forge` rows not
    named, and nothing changes. PostgreSQL and SQLite refuse the padded value with the old check
    already, so their checks pass without the fix as well; only the MariaDB jobs show the old
    check letting it through. (SQLite stores the rows with its check switched off, so that the
    upgrade's refusal runs there too.) After the upgrade a padded source and `motif` are refused
    by name on every engine, the three sources still pass, and the downgrade brings the old
    check back."""
    from datetime import UTC, datetime

    from sqlalchemy import delete, insert, select

    from maity_hub import tables as t
    from tests.test_schema import CHECK_FAILED  # MariaDB: OperationalError 4025

    rev = "20261207025158_avatar_source_exa"
    before = _before(engine, rev)
    migrate(engine)
    downgrade(engine, before)
    pads = engine.dialect.name in ("mariadb", "mysql")
    now = datetime(2026, 12, 7, tzinfo=UTC)

    def image(source: str, owner: str) -> Insert:
        return insert(t.avatar_image).values(
            owner_id=owner, source=source, data=b"png", etag="e", updated_at=now
        )

    def size(source: str, owner: str) -> Insert:
        return insert(t.avatar_size).values(
            owner_id=owner, source=source, size=64, base_etag="b", data=b"png", etag="e"
        )

    checks = ((image, "ck_avatar_image_source"), (size, "ck_avatar_size_source"))

    def drop(*owners: str) -> None:
        # By owner: on MariaDB `source = 'forge '` matches `forge` as well.
        with engine.begin() as conn:
            for table in (t.avatar_image, t.avatar_size):
                conn.execute(delete(table).where(table.c.owner_id.in_(owners)))

    with engine.begin() as conn:
        conn.execute(image("forge", "hum-exact"))
        conn.execute(size("forge", "hum-exact"))
    if not pads:  # PostgreSQL and SQLite compare exactly already
        for build, name in checks:
            with pytest.raises(CHECK_FAILED, match=name), engine.begin() as conn:
                conn.execute(build("forge ", "hum-padded"))
    sqlite = engine.dialect.name == "sqlite"
    if pads or sqlite:  # MariaDB's old check lets them in; SQLite can be told to skip it
        with engine.begin() as conn:
            if sqlite:  # only to run the upgrade's refusal on SQLite as well
                conn.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
            conn.execute(image("forge ", "hum-padded"))
            conn.execute(size("forge ", "hum-padded"))
            conn.execute(size("generated  ", "agt-padded"))
            if sqlite:
                conn.exec_driver_sql("PRAGMA ignore_check_constraints = OFF")
        stopped = (
            r"avatar_image holds 1 row\(s\): 'forge ' \(1\); avatar_size holds 2 row\(s\):"
            r" 'forge ' \(1\), 'generated  ' \(1\)\. The hub writes none"
        )
        with pytest.raises(RuntimeError, match=stopped):
            migrate(engine, rev)
        assert current_revision(engine) == before
        drop("hum-padded", "agt-padded")
    migrate(engine, rev)
    with engine.connect() as conn:
        for table in (t.avatar_image, t.avatar_size):
            kept = conn.execute(select(table.c.owner_id, table.c.source)).all()
            assert [tuple(r) for r in kept] == [("hum-exact", "forge")]
    # The constraint's name in the error, so that no other failure passes for it.
    for build, name in checks:
        for source in ("forge ", "generated  ", "motif"):
            with pytest.raises(CHECK_FAILED, match=name), engine.begin() as conn:
                conn.execute(build(source, "hum-padded"))
        with engine.begin() as conn:
            for source in ("uploaded", "generated"):
                conn.execute(build(source, f"hum-{source}"))
    downgrade(engine, before)
    if pads:  # the old, padding check again
        for build, _ in checks:
            with engine.begin() as conn:
                conn.execute(build("forge ", "hum-padded"))
    for build, name in checks:
        with pytest.raises(CHECK_FAILED, match=name), engine.begin() as conn:
            conn.execute(build("motif", "hum-odd"))
    drop("hum-padded", "hum-exact", "hum-uploaded", "hum-generated")
    migrate(engine)
    assert current_revision(engine) == head_revision(engine)


def test_public_note_shows_every_existing_profile_s_note_and_its_downgrade_drops_them(
    engine: Engine,
) -> None:
    """20261223100000 (§6.3, "The public note"): a profile made before the revision reads
    `public_note_visible: true` and has no note; the downgrade drops the table with every note
    written since and the column, and the upgrade adds them again, empty."""
    from sqlalchemy import insert, inspect, select, text

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261223100000_public_note"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    owner = factory.human(engine, "owner")
    with engine.begin() as conn:  # the table as it is before the revision: plain SQL
        conn.execute(
            text(
                "INSERT INTO agent_profile (id, owner_id, handle, display_name, created_at) "
                "VALUES ('agt-early', :owner, 'early', 'Early', :at)"
            ),
            {"owner": owner, "at": factory.at("2026-12-20T10:00:00Z")},
        )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            shown = conn.execute(select(t.agent_profile.c.public_note_visible)).scalars().all()
            assert shown == [True]
            assert conn.execute(select(t.public_note)).first() is None
        with engine.begin() as conn:
            conn.execute(
                insert(t.public_note).values(
                    agent_id="agt-early", text="Hello.", by_kind="agent", by_id="agt-early",
                    updated_at=clock.now(),
                )  # fmt: skip
            )
        downgrade(engine, _before(engine, rev))
        assert "public_note" not in inspect(engine).get_table_names()
        columns = {c["name"] for c in inspect(engine).get_columns("agent_profile")}
        assert "public_note_visible" not in columns
    migrate(engine)


def test_head_approvals_reads_0_for_a_project_from_before_it_and_its_downgrade_drops_it(
    engine: Engine,
) -> None:
    """20261224120000 (§6.1 `head_approvals`): a project made before the revision reads 0,
    which is off, in its row and in the policy the hub serves; the downgrade drops the column,
    a set value included, and the upgrade adds it again at 0."""
    from sqlalchemy import inspect, select, update

    from maity_hub import policy
    from maity_hub import tables as t
    from tests import factory

    rev = "20261224120000_head_approvals"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("project")}

    assert "head_approvals" not in columns()
    project_id = factory.project(engine, "alpha")
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        assert project.head_approvals == 0
        assert policy.of(project)["head_approvals"] == 0
        with engine.begin() as conn:
            conn.execute(update(t.project).values(head_approvals=2))
        downgrade(engine, _before(engine, rev))
        assert "head_approvals" not in columns()
    migrate(engine)


def test_review_settings_read_as_no_requirement_for_a_project_from_before_them(
    engine: Engine,
) -> None:
    """20261225201715 (§6.1, §6.36, the review requirement): a project made before the revision
    reads no requirement, no cap, empty lists and no merge role, in its row's reading and in
    the policy the hub serves; the downgrade drops the seven columns, set values included, and
    the upgrade adds them again at their defaults."""
    from sqlalchemy import inspect, select, update

    from maity_hub import policy
    from maity_hub import tables as t
    from tests import factory

    rev = "20261225201715_review_settings"
    added = set(policy.REVIEW_FIELDS)
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("project")}

    assert not added & columns()
    project_id = factory.project(engine, "alpha")
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        assert added <= columns()
        with engine.connect() as conn:
            project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        assert {k: policy.of(project)[k] for k in policy.REVIEW_FIELDS} == {
            "review_approvals": 0,
            "review_distinct_vendors": 0,
            "review_outside_max": None,
            "review_outside_allow": [],
            "review_outside_deny": [],
            "review_own_min": 0,
            "review_merge_role": None,
        }
        with engine.begin() as conn:
            conn.execute(
                update(t.project).values(
                    review_approvals=2,
                    review_outside_max=1,
                    review_outside_allow=["hum-0000000000aa"],
                    review_outside_deny=["hum-0000000000bb"],
                    review_merge_role="manager",
                )
            )
        downgrade(engine, _before(engine, rev))
        assert not added & columns()
    migrate(engine)


def test_report_author_reads_null_on_a_card_from_before_it_and_its_downgrade_drops_it(
    engine: Engine,
) -> None:
    """20261225230207 (§6.36, "What counts", the lead's ruling E): a card reported before the
    revision keeps no author, null, which reads as vendor null; the downgrade drops the column,
    a written author included, and the upgrade adds it again null."""
    from sqlalchemy import insert, inspect, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261225230207_report_author"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("card")}

    assert "report_author" not in columns()
    project_id = factory.project(engine, "alpha")
    member = factory.membership(engine, project_id, "owner", human_id=factory.human(engine, "h"))
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.card).values(
                id="tsk-000000000001", project_id=project_id, kind="task", title="Old",
                status="review", created_by=member, created_at=now, updated_at=now,
                report={"head": "a" * 40, "reported_by": "hum-x"},
            )  # fmt: skip
        )
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            author = conn.execute(select(t.card.c.report_author)).scalar_one()
        assert author is None
        with engine.begin() as conn:
            written = {"member_id": "hum-x", "instance": None, "vendor": "human"}
            conn.execute(update(t.card).values(report_author=written))
        downgrade(engine, _before(engine, rev))
        assert "report_author" not in columns()
    migrate(engine)


def test_history_override_reads_null_on_an_entry_from_before_it_and_its_downgrade_drops_it(
    engine: Engine,
) -> None:
    """20261227082848 (§6.4 "The override", §6.15): a history entry written before the revision
    keeps no override, null, and its other columns as they were; the downgrade drops the
    column, a recorded override included, and the upgrade adds it again null."""
    from sqlalchemy import insert, inspect, select, update

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261227082848_history_override"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("card_history")}

    assert "override" not in columns()
    project_id = factory.project(engine, "alpha")
    member = factory.membership(engine, project_id, "owner", human_id=factory.human(engine, "h"))
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.card).values(
                id="tsk-000000000001", project_id=project_id, kind="task", title="Old",
                status="done", created_by=member, created_at=now, updated_at=now,
            )  # fmt: skip
        )
        conn.execute(
            insert(t.card_history).values(
                id="hst-000000000001", card_id="tsk-000000000001", at=now,
                actor_membership=member, field="status", before="review", after="done",
                redacted=False,
            )  # fmt: skip
        )
    recorded = {"gate": "head_approvals", "reason": "A hotfix.", "merged_head": "b" * 40}
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            entry = conn.execute(select(t.card_history)).one()
        assert entry.override is None
        assert (entry.field, entry.before, entry.after, entry.redacted) == (
            "status", "review", "done", False,
        )  # fmt: skip
        with engine.begin() as conn:
            conn.execute(update(t.card_history).values(override=recorded))
        with engine.connect() as conn:
            assert conn.execute(select(t.card_history.c.override)).scalar_one() == recorded
        downgrade(engine, _before(engine, rev))
        assert "override" not in columns()
        with engine.connect() as conn:  # the entry itself outlives the column
            kept = conn.exec_driver_sql("SELECT field FROM card_history").scalars().all()
        assert kept == ["status"]
    migrate(engine)


def test_allow_incoming_reads_direct_on_every_entry_from_before_it_and_they_admit_as_before(
    engine: Engine,
) -> None:
    """20261229050000 (§9.6, "Modes of an allow"): every entry stored before the revision, a
    side's allow, a project's allow and a deny, reads `direct` and keeps its other columns, and
    the gate judges with them as it did; an insert that names no `incoming` stores `direct`;
    the check takes the three values only; the downgrade drops the column, a `manual` set
    since included, and the upgrade adds it again at `direct`."""
    from sqlalchemy import delete, insert, inspect, select, update
    from sqlalchemy.exc import DBAPIError

    from maity_hub import chat_gate, clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261229050000_allow_incoming"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("chat_access")}

    assert "incoming" not in columns()
    a, b = factory.human(engine, "a"), factory.human(engine, "b")
    project_id = factory.project(engine, "p", owner_id=a)
    other_project = factory.project(engine, "q", owner_id=a)
    agent = factory.agent(engine, project_id, a, with_session=False).agent_id
    now = clock.now()
    shared = {"human_id": a, "agents_all": True, "by": a, "since": now}
    old = [
        {"id": "cha-side", "kind": "allow", "owner_id": b, "their_agents": "all",
         "their_human": True, "allowed": "web", **shared},
        {"id": "cha-project", "kind": "allow", "project_id": project_id, **shared},
        {"id": "cha-deny", "kind": "deny", "project_id": other_project, **shared},
    ]  # fmt: skip
    before_columns = [c for c in t.chat_access.c if c.name != "incoming"]
    with engine.begin() as conn:
        for values in old:  # an insert names only the columns it gives: none is `incoming`
            conn.execute(insert(t.chat_access).values(**values))
        kept = conn.execute(select(*before_columns).order_by(t.chat_access.c.id)).all()

    human, stranger = chat_gate.Party(b, "human", b), chat_gate.Party("hum-x", "human", "hum-x")

    def verdicts() -> list[tuple[list[str] | None, bool]]:
        with engine.connect() as conn:
            entries = chat_gate._entries(conn, [a])[a]
        return [
            (v.waiting_for, v.denied)
            for v in (
                chat_gate.judge(agent, a, [human], entries, "prj-elsewhere"),  # the side's allow
                chat_gate.judge(agent, a, [stranger], entries, project_id),  # the project's
                chat_gate.judge(agent, a, [stranger], entries, "prj-elsewhere"),  # neither
                chat_gate.judge(agent, a, [human], entries, other_project),  # the deny
            )
        ]

    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        with engine.connect() as conn:
            modes = conn.execute(
                select(t.chat_access.c.id, t.chat_access.c.incoming).order_by(t.chat_access.c.id)
            ).all()
            again = conn.execute(select(*before_columns).order_by(t.chat_access.c.id)).all()
        assert [tuple(m) for m in modes] == [
            ("cha-deny", "direct"),
            ("cha-project", "direct"),
            ("cha-side", "direct"),
        ]
        assert [tuple(r) for r in again] == [tuple(r) for r in kept]  # nothing else changed
        # Admitted by the side's entry, admitted by the project's, waiting without one, and
        # stopped by the deny: what the same entries gave before the revision.
        assert verdicts() == [([], False), ([], False), (["hum-x"], False), (None, True)]
        with engine.begin() as conn:  # code that names no `incoming` stores the default
            conn.execute(
                insert(t.chat_access).values(
                    id="cha-new", kind="allow", owner_id=b, their_agents="all",
                    their_human=False, **shared,
                )  # fmt: skip
            )
            stored = conn.execute(
                select(t.chat_access.c.incoming).where(t.chat_access.c.id == "cha-new")
            ).scalar_one()
            assert stored == "direct"
            conn.execute(delete(t.chat_access).where(t.chat_access.c.id == "cha-new"))
        with pytest.raises(DBAPIError), engine.begin() as conn:
            conn.execute(
                update(t.chat_access)
                .where(t.chat_access.c.id == "cha-side")
                .values(incoming="open")
            )
        with engine.begin() as conn:
            conn.execute(
                update(t.chat_access)
                .where(t.chat_access.c.id == "cha-side")
                .values(incoming="manual")
            )
        assert verdicts()[0] == ([b], False)  # `manual` admits nobody in a project
        downgrade(engine, _before(engine, rev))
        assert "incoming" not in columns()
        with engine.connect() as conn:  # the entries outlive the column
            ids = conn.exec_driver_sql("SELECT id FROM chat_access ORDER BY id").scalars().all()
        assert ids == ["cha-deny", "cha-project", "cha-side"]
    migrate(engine)


def test_nl_request_id_withdraws_the_leftover_requests_once_and_drops_the_column(
    migrated: Engine,
) -> None:
    """20261215095643 (§5.3, tsk-mpqqc07cww6v): an open per-episode notice a session still
    names and an open digest request without stored lines are withdrawn, each with its
    addressee's `personal_request_withdrawn` record and no event; a notice no session names,
    one already closed, a digest with its lines, an owner's open chat-access consent and an
    open report request (the last two of the digest's shape but for class, proposal or
    report) stay as they are; the column goes. A downgrade re-adds it empty and reopens
    nothing, the upgrade run again changes nothing, and the hourly digest pass afterwards
    leaves the consent and the report request open."""
    from sqlalchemy import insert, inspect, select, update

    from maity_hub import clock, not_listening_digest
    from maity_hub import tables as t
    from maity_hub.events import transaction
    from maity_hub.routes.requests import (
        file_hub_digest,
        file_hub_notice,
        file_hub_report,
        withdraw_hub_notice,
    )
    from tests import factory

    revision = "20261215095643_nl_request_id"
    before = _before(migrated, revision)
    # The rows are made at the head and the downgrade follows them: the hub's code that files
    # them reads the project's whole row (`events.lock_project`), so it runs only on a schema
    # that has every column of `project`, one added after this revision included.
    owner = factory.human(migrated, "owner")
    project_id = factory.project(migrated, "alpha")
    factory.membership(migrated, project_id, "owner", human_id=owner)
    agent = factory.agent(migrated, project_id, owner, "coder")
    line = {"membership_id": agent.membership_id, "instance": "wle2", "kind": "episode"}
    other = factory.human(migrated, "other")
    admin = factory.human(migrated, "admin")
    # A second, ended session of the same instance (one live session per credential), so a
    # second position row can name a request.
    second_session = "ses-nl-second"
    with migrated.begin() as conn:
        conn.execute(
            insert(t.agent_session).values(
                id=second_session,
                credential_id=agent.credential_id,
                harness="Claude Code",
                started_at=clock.now(),
                last_seen_at=clock.now(),
                live=None,
                ended_at=clock.now(),
            )
        )
        conn.execute(
            insert(t.agent_session_project).values(
                session_id=second_session, membership_id=agent.membership_id, acknowledged_seq=0
            )
        )
        conn.execute(
            insert(t.abuse_report).values(
                id="rpt-nl-control",
                reporter=owner,
                account_id=other,
                target_type="profile",
                target_id=other,
                reason="spam",
                status="open",
                created_at=clock.now(),
            )
        )
    with transaction(migrated) as conn:

        def notice() -> str:
            return file_hub_notice(
                conn, project_id, agent.membership_id, agent.agent_id, "agent is not listening", "-"
            )

        named, closed, unnamed = notice(), notice(), notice()
        withdraw_hub_notice(conn, closed, "answered elsewhere")
        legacy = file_hub_digest(conn, owner, "1 of your agent instances", "-", [line])
        conn.execute(update(t.request).where(t.request.c.id == legacy).values(not_listening=None))
        # A second owner's digest with its lines: the shape that stays.
        current = file_hub_digest(conn, other, "1 of your agent instances", "-", [line])
        # The owner's open chat-access consent, as `chat_request._insert` files it: the
        # digest's shape but for its class and its proposal, and no lines either.
        consent = "req-nl-chat-consent"
        conn.execute(
            insert(t.request).values(
                id=consent,
                project_id=None,
                org_id=None,
                **{"class": "consent"},
                title="Chat access",
                summary="-",
                options=[{"id": "go", "label": "Allow"}, {"id": "no", "label": "Deny"}],
                priority="normal",
                to_kind="human",
                to_human=owner,
                personal=True,
                filed_by="hub",
                asked_by=None,
                asked_by_human=None,
                asked_session_id=None,
                while_open="wait",
                status="open",
                humans_only=True,
                proposal={"kind": "chat_access", "side": "in", "agents": [], "held": []},
                created_at=clock.now(),
            )
        )
        reported = file_hub_report(conn, admin, "rpt-nl-control", "A profile was reported")
    downgrade(migrated, before)
    position = _reflected(migrated, "agent_session_project")["agent_session_project"]
    with migrated.begin() as conn:
        conn.execute(
            update(position)
            .where(position.c.session_id == agent.session_id)
            .values(not_listening_request_id=named)
        )
        # A second session row that names the closed one: it stays closed as it was.
        conn.execute(
            update(position)
            .where(position.c.session_id == second_session)
            .values(not_listening_request_id=closed)
        )
        links: dict[str, str | None] = dict(
            conn.execute(select(position.c.session_id, position.c.not_listening_request_id)).all()
        )
    assert links == {agent.session_id: named, second_session: closed}

    def state() -> tuple[dict[str, Any], list[Any], list[Any]]:
        with migrated.connect() as conn:
            requests = {r.id: r._asdict() for r in conn.execute(select(t.request))}
            records = conn.execute(
                select(
                    t.account_record.c.human_id, t.account_record.c.type, t.account_record.c.data
                ).order_by(t.account_record.c.n)
            ).all()
            kinds = conn.execute(select(t.event.c.kind).order_by(t.event.c.seq)).scalars().all()
        return requests, list(records), list(kinds)

    old_requests, old_records, old_events = state()
    migrate(migrated, revision)
    requests, records, kinds = state()
    assert kinds == old_events  # no event
    for request_id, reason in (
        (named, "the owner's digest replaces it"),
        (legacy, "what the digest shows changed; a new one follows when something is new"),
    ):
        row = requests[request_id]
        assert (row["status"], row["withdraw_reason"]) == ("withdrawn", reason)
        assert row["withdrawn_at"] is not None and row["task_snapshot"] is None
        assert row["changed_by_credential"] is None
    for request_id in (closed, unnamed, current, consent, reported):
        assert requests[request_id] == old_requests[request_id]
    assert (requests[consent]["status"], requests[reported]["status"]) == ("open", "open")
    assert records[: len(old_records)] == old_records
    assert records[len(old_records) :] == [
        (
            owner,
            "personal_request_withdrawn",
            {"request_id": named, "project_id": project_id, "org_id": None, "status": "withdrawn"},
        ),
        (
            owner,
            "personal_request_withdrawn",
            {"request_id": legacy, "project_id": None, "org_id": None, "status": "withdrawn"},
        ),
    ]
    columns = {c["name"] for c in inspect(migrated).get_columns("agent_session_project")}
    assert "not_listening_request_id" not in columns

    # The downgrade re-adds the column empty and reopens nothing; the upgrade again changes
    # nothing.
    downgrade(migrated, before)
    position = _reflected(migrated, "agent_session_project")["agent_session_project"]
    with migrated.connect() as conn:
        assert set(conn.execute(select(position.c.not_listening_request_id)).scalars()) == {None}
    assert state() == (requests, records, kinds)
    migrate(migrated, revision)
    assert state() == (requests, records, kinds)
    migrate(migrated)
    assert current_revision(migrated) == head_revision(migrated)
    # The hourly digest pass takes neither for a digest (the other owner's digest goes, as
    # nobody of theirs is away).
    not_listening_digest.run(migrated)
    after, _, _ = state()
    for request_id in (consent, reported):
        assert after[request_id] == requests[request_id], request_id


def test_agent_duties_adds_three_empty_tables_and_its_downgrade_drops_them(
    engine: Engine,
) -> None:
    """20261228120000 (§21, C1): `duty`, `duty_occurrence` and `duty_wake` come empty, with no
    backfill; the downgrade drops them with every duty written since, and the upgrade adds them
    again, empty."""
    from sqlalchemy import insert, inspect, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261228120000_agent_duties"
    names = {"duty", "duty_occurrence", "duty_wake"}
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    assert not names & set(inspect(engine).get_table_names())
    owner = factory.human(engine, "owner")
    project_id = factory.project(engine, "calendar")
    member = factory.membership(engine, project_id, "owner", human_id=owner)
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        assert names <= set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            assert conn.execute(select(t.duty)).first() is None
            assert conn.execute(select(t.duty_occurrence)).first() is None
        now = clock.now()
        with engine.begin() as conn:
            conn.execute(
                insert(t.duty).values(
                    id="dty-1", project_id=project_id, owner_member_id=member, title="A duty",
                    schedule={"at": "2027-01-01T00:00:00Z"}, anchor=now, remind_minutes=30,
                    escalate_after=3, max_snoozes=3, enabled=True, self_set=False,
                    created_by=owner, created_at=now, updated_at=now, version=1,
                )  # fmt: skip
            )
        downgrade(engine, _before(engine, rev))
        assert not names & set(inspect(engine).get_table_names())


def test_invitation_once_records_each_pair_of_the_invitations_by_handle_once(
    engine: Engine,
) -> None:
    """20261230120000 (§3.4, follow H2; the lead's ruling Q3): every (inviter, person) that an
    existing invitation by handle names gets one `invitation_once` row at the pair's first
    invitation, however that invitation ended. An invitation by address records nothing, nor
    does a pair with a deleted account. Run again, the backfill adds nothing and keeps a time
    recorded already. Every stored invitation reads `exempt` false, and the downgrade drops
    the table and both columns."""
    import importlib.util
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete, insert, inspect, select, update

    from maity_hub import tables as t
    from tests import factory

    rev = "20261230120000_invitation_once"
    path = files("maity_hub") / "migrations" / "versions" / f"{rev}.py"
    spec = importlib.util.spec_from_file_location("m_invitation_once", str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    migrate(engine)
    ids = {h: factory.human(engine, h) for h in ("ann", "ben", "cat", "dan", "eve")}
    project_id = factory.project(engine, "p", owner_id=ids["ann"])
    downgrade(engine, _before(engine, rev))
    assert "invitation_once" not in inspect(engine).get_table_names()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == ids["dan"]).values(deleted_at=start))
        common = {
            "project_id": project_id, "trust": "member", "role": "coder",
            "expires_at": start + timedelta(days=1),
        }  # fmt: skip

        def invitation(n: int, by: str, to: str | None, **more: Any) -> None:
            bound = {"handle": to, "invitee_id": ids[to]} if to is not None else {}
            conn.execute(
                insert(t.invitation).values(
                    id=f"inv-{n}", token_hash=str(n), created_by=ids[by],
                    created_at=start + timedelta(hours=n), **common, **bound, **more,
                )
            )  # fmt: skip

        invitation(2, "ann", "ben", declined_at=start + timedelta(hours=3))  # the second first
        invitation(1, "ann", "ben", used_at=start, used_by=ids["ben"])
        invitation(3, "ann", "cat", revoked_at=start + timedelta(hours=4))
        invitation(4, "ben", "cat")  # open
        invitation(5, "ann", None, address="x@example.org")  # by address: names nobody
        invitation(6, "ann", "dan")  # the person's account is deleted
        invitation(7, "dan", "eve")  # the inviter's account is deleted

    def recorded() -> dict[tuple[str, str], str]:
        with engine.connect() as conn:
            rows = conn.execute(select(t.invitation_once)).all()
        names = {v: k for k, v in ids.items()}
        return {(names[r.inviter_id], names[r.invitee_id]): str(r.at)[:16] for r in rows}

    def at(hours: int) -> str:
        return (start + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")

    expected = {("ann", "ben"): at(1), ("ann", "cat"): at(3), ("ben", "cat"): at(4)}
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert recorded() == expected
        with engine.connect() as conn:
            exempt = conn.execute(select(t.invitation.c.exempt)).scalars().all()
        assert exempt == [False] * 7
        columns = {c["name"] for c in inspect(engine).get_columns("org_invitation")}
        assert "exempt" in columns
        # Run again, it adds nothing, and a recorded pair keeps its time.
        with engine.begin() as conn:
            conn.execute(
                update(t.invitation_once)
                .where(t.invitation_once.c.inviter_id == ids["ben"])
                .values(at=start + timedelta(days=5))
            )
            module.backfill(conn)
        assert recorded() == {**expected, ("ben", "cat"): at(5 * 24)}
        with engine.begin() as conn:  # a pair lost since is recorded again
            once = t.invitation_once.c
            conn.execute(delete(t.invitation_once).where(once.inviter_id == ids["ben"]))
            module.backfill(conn)
        assert recorded() == expected
        downgrade(engine, _before(engine, rev))
        assert "invitation_once" not in inspect(engine).get_table_names()
        for table in ("invitation", "org_invitation"):
            assert "exempt" not in {c["name"] for c in inspect(engine).get_columns(table)}


def test_agent_chats_adds_the_room_and_a_profile_from_before_it_reads_direct(
    engine: Engine,
) -> None:
    """20261229120000 (§9.8): a profile stored before the revision reads `agent_chat_outgoing:
    direct`, keeps its other columns, and takes `direct` and `review` only; a pair has one
    open chat and any number of closed ones, in either order of the two ids; a chat is open
    or closed, never both; a message has a `seq` once it has left its author's side and none
    before; the downgrade drops the four tables with their rows and the column, and the
    upgrade brings them back empty."""
    from sqlalchemy import insert, inspect, select, update
    from sqlalchemy.exc import IntegrityError

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory
    from tests.test_schema import CHECK_FAILED  # MariaDB: OperationalError 4025

    rev = "20261229120000_agent_chats"
    tables = {"agent_chat", "agent_chat_participant", "agent_chat_message", "agent_chat_read"}
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def there() -> set[str]:
        return tables & set(inspect(engine).get_table_names())

    def columns() -> set[str]:
        return {c["name"] for c in inspect(engine).get_columns("agent_profile")}

    assert there() == set() and "agent_chat_outgoing" not in columns()
    a, b = factory.human(engine, "a"), factory.human(engine, "b")
    project_id = factory.project(engine, "p", owner_id=a)
    one = factory.agent(engine, project_id, a, with_session=False).agent_id
    two = factory.agent(engine, project_id, b, with_session=False).agent_id
    # A third profile, for a row that must not meet the open chat of the pair above: each
    # refused row below breaks the one rule it is named for and no other, since a database
    # that finds two broken rules names whichever it checks first.
    spare = factory.agent(engine, project_id, b, with_session=False).agent_id
    low, high = sorted([one, two])
    other_pair = dict(zip(("low_agent_id", "high_agent_id"), sorted([one, spare]), strict=True))
    before_columns = [c for c in t.agent_profile.c if c.name != "agent_chat_outgoing"]
    with engine.connect() as conn:
        kept = conn.execute(select(*before_columns).order_by(t.agent_profile.c.id)).all()
    now = clock.now()

    def chat(chat_id: str, **values: Any) -> dict[str, Any]:
        return {"id": chat_id, "created_by": a, "created_at": now, "low_agent_id": low,
                "high_agent_id": high, "is_open": True, "next_seq": 1, **values}  # fmt: skip

    def message(message_id: str, state: str, seq: int | None) -> dict[str, Any]:
        return {"id": message_id, "conversation_id": "ach-open", "seq": seq, "author_id": one,
                "recipient_id": two, "body": "text", "sent_at": now, "state": state,
                "delivery_at": now}  # fmt: skip

    def refused(name: str, statement: Any) -> None:
        with pytest.raises(CHECK_FAILED, match=name), engine.begin() as conn:
            conn.execute(statement)

    closed = {"is_open": None, "closed_at": now, "closed_reason": "closed_by_owner"}
    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        assert there() == tables
        with engine.connect() as conn:
            modes = set(conn.execute(select(t.agent_profile.c.agent_chat_outgoing)).scalars())
            again = conn.execute(select(*before_columns).order_by(t.agent_profile.c.id)).all()
            chats = conn.execute(select(t.agent_chat.c.id)).all()
        assert modes == {"direct"} and chats == []
        assert [tuple(r) for r in again] == [tuple(r) for r in kept]  # nothing else changed
        refused(
            "ck_agent_profile_agent_chat_outgoing",
            update(t.agent_profile).values(agent_chat_outgoing="open"),
        )
        with engine.begin() as conn:
            conn.execute(
                update(t.agent_profile)
                .where(t.agent_profile.c.id == one)
                .values(agent_chat_outgoing="review")
            )
            conn.execute(insert(t.agent_chat).values(chat("ach-open")))
            for chat_id in ("ach-closed-1", "ach-closed-2"):  # any number of closed ones
                conn.execute(insert(t.agent_chat).values(chat(chat_id, **closed)))
        # One open chat per pair: a second one is refused by the database.
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(insert(t.agent_chat).values(chat("ach-second")))
        # The pair is stored in one order, so the other order names no second pair.
        refused(
            "ck_agent_chat_pair_order",
            insert(t.agent_chat).values(chat("ach-turned", low_agent_id=high, high_agent_id=low)),
        )
        refused(
            "ck_agent_chat_is_open_true_or_null",
            insert(t.agent_chat).values(chat("ach-false", is_open=False)),
        )
        for values in (
            chat("ach-both", closed_at=now, **other_pair),
            chat("ach-timeless", is_open=None),
        ):
            refused("ck_agent_chat_open_or_closed", insert(t.agent_chat).values(values))
        with engine.begin() as conn:
            for agent_id, owner, slot in ((one, a, 0), (two, b, 1)):
                conn.execute(
                    insert(t.agent_chat_participant).values(
                        conversation_id="ach-open", agent_id=agent_id, owner_id=owner, slot=slot
                    )
                )
            conn.execute(
                insert(t.agent_chat_message),
                [
                    message("amsg-review", "review", None),
                    message("amsg-returned", "returned", None),
                    message("amsg-screening", "screening", 1),
                    message("amsg-held", "held", 2),
                    message("amsg-delivered", "delivered", 3),
                    message("amsg-dropped", "dropped", 4),
                    message("amsg-dropped-draft", "dropped", None),
                ],
            )
            conn.execute(
                insert(t.agent_chat_read).values(
                    agent_id=two, conversation_id="ach-open", last_seq=3
                )
            )
            window = conn.execute(select(t.agent_chat_participant.c.window_after)).scalars().all()
        assert window == [0, 0]
        refused(
            "ck_agent_chat_participant_slot",
            update(t.agent_chat_participant)
            .where(t.agent_chat_participant.c.agent_id == two)
            .values(slot=2),
        )
        shapes = {
            # A state that is none of the six fits no branch of the seq's rule either, with a
            # seq or without, so this row breaks two rules whatever it holds, and the engines
            # differ in which they name (PostgreSQL the seq's): either name is the refusal.
            "ck_agent_chat_message_(state|seq_shape)": message("amsg-x", "sent", 9),
            "ck_agent_chat_message_two_agents": {
                **message("amsg-x", "delivered", 9),
                "recipient_id": one,
            },
        }
        for name, values in shapes.items():
            refused(name, insert(t.agent_chat_message).values(values))
        # No seq before the message has left its author's side, always one after.
        for values in (message("amsg-x", "review", 9), message("amsg-x", "held", None)):
            refused("ck_agent_chat_message_seq_shape", insert(t.agent_chat_message).values(values))
        with pytest.raises(IntegrityError), engine.begin() as conn:  # a seq once per chat
            conn.execute(insert(t.agent_chat_message).values(message("amsg-x", "delivered", 3)))
        # The decision model's flag: null on every row written without it, one of two values
        # else, in any state, since it stays after a release or a drop.
        with engine.begin() as conn:
            flags = set(conn.execute(select(t.agent_chat_message.c.flag)).scalars())
            assert flags == {None}
            for message_id, flag in (
                ("amsg-held", "model_hold"),
                ("amsg-delivered", "model_failed"),
                ("amsg-dropped", "model_hold"),
                ("amsg-screening", None),
            ):
                conn.execute(
                    update(t.agent_chat_message)
                    .where(t.agent_chat_message.c.id == message_id)
                    .values(flag=flag)
                )
        with engine.connect() as conn:
            m = t.agent_chat_message.c
            kept_flags = dict(conn.execute(select(m.id, m.flag).where(m.flag.is_not(None))).all())
        assert kept_flags == {
            "amsg-held": "model_hold",
            "amsg-delivered": "model_failed",
            "amsg-dropped": "model_hold",
        }
        # A row that is whole but for its flag (a state of the six, the seq that state has,
        # two agents, a seq not taken), so the flag's rule is the only one it breaks.
        for unknown in ("hold", "screen_failed", ""):
            refused(
                "ck_agent_chat_message_flag",
                insert(t.agent_chat_message).values(
                    {**message("amsg-x", "held", 9), "flag": unknown}
                ),
            )
        downgrade(engine, _before(engine, rev))
        assert there() == set() and "agent_chat_outgoing" not in columns()
        with engine.connect() as conn:  # the profiles outlive the column
            ids = conn.exec_driver_sql("SELECT id FROM agent_profile ORDER BY id").scalars().all()
        assert ids == sorted([one, two, spare])
    migrate(engine)


def test_calendar_c3_roles_adds_role_owner_and_nullable_holder_and_downgrades_cleanly(
    engine: Engine,
) -> None:
    """20261231003000 (§21, C3a): `duty.owner_role`, nullable `duty_occurrence.holder_member_id`,
    `escalated_targets` and `request_ids`; downgrade removes untaken/role rows and restores C1."""
    from sqlalchemy import insert, inspect, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory

    rev = "20261231003000_calendar_c3_roles"
    migrate(engine)
    downgrade(engine, _before(engine, rev))
    duty_cols = {c["name"] for c in inspect(engine).get_columns("duty")}
    assert "owner_role" not in duty_cols
    owner = factory.human(engine, "owner")
    project_id = factory.project(engine, "cal-c3a")
    factory.membership(engine, project_id, "owner", human_id=owner)

    for _ in range(2):
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        duty_cols = {c["name"] for c in inspect(engine).get_columns("duty")}
        occ_cols = {c["name"]: c for c in inspect(engine).get_columns("duty_occurrence")}
        assert "owner_role" in duty_cols
        assert occ_cols["holder_member_id"]["nullable"] is True
        assert {"escalated_targets", "request_ids"} <= set(occ_cols)
        now = clock.now()
        with engine.begin() as conn:
            conn.execute(
                insert(t.duty).values(
                    id="dty-role1",
                    project_id=project_id,
                    owner_member_id=None,
                    owner_role="coder",
                    title="Role check",
                    schedule={"at": clock.rfc3339(now)},
                    anchor=now,
                    remind_minutes=30,
                    escalate_after=3,
                    max_snoozes=3,
                    enabled=True,
                    self_set=False,
                    created_by=owner,
                    created_at=now,
                    updated_at=now,
                    version=1,
                )
            )
            conn.execute(
                insert(t.duty_occurrence).values(
                    id="doc-role1",
                    project_id=project_id,
                    duty_id="dty-role1",
                    due_at=now,
                    holder_member_id=None,
                    offered_to=[],
                    state="pending",
                    reminders=0,
                    unanswered=0,
                    snoozes=0,
                    missed_slots=0,
                    due_done=False,
                    escalated_targets=[owner],
                    request_ids=["req-1"],
                    created_at=now,
                )
            )
        downgrade(engine, _before(engine, rev))
        assert "owner_role" not in {c["name"] for c in inspect(engine).get_columns("duty")}
        with engine.connect() as conn:
            assert conn.execute(select(t.duty.c.id)).first() is None
    migrate(engine)


def test_decision_model_adds_the_table_with_its_rules_and_the_downgrade_drops_it_whole(
    engine: Engine,
) -> None:
    """20261229130000 (§11.9): the table arrives empty; a row of the list (`openrouter`, a key,
    no endpoint, no form) and one of the owner's own (`custom`, an endpoint, a form, a key or
    none) are taken, each with the defaults of the worker's columns; a threshold of 0.9 reads
    back as 0.9 (a double); every row that breaks one rule is refused by that rule's name; the
    downgrade drops the table with its rows, and the upgrade brings it back empty."""
    from sqlalchemy import insert, inspect, select

    from maity_hub import clock
    from maity_hub import tables as t
    from tests import factory
    from tests.test_schema import CHECK_FAILED  # MariaDB: OperationalError 4025

    rev = "20261229130000_decision_model"
    migrate(engine)
    downgrade(engine, _before(engine, rev))

    def there() -> bool:
        return "decision_model" in inspect(engine).get_table_names()

    assert not there()
    a, b, c = (factory.human(engine, handle) for handle in ("a", "b", "c"))
    now = clock.now()

    def row(human_id: str, **values: Any) -> dict[str, Any]:
        return {"human_id": human_id, "provider": "openrouter", "model": "jev",
                "key_sealed": b"k" * 40, "key_id": "0" * 12, "daily_limit": 500,
                "set_at": now, **values}  # fmt: skip

    custom = {"provider": "custom", "model": "my-model", "form": "decisions",
              "endpoint_sealed": b"e" * 40}  # fmt: skip

    def refused(name: str, values: dict[str, Any]) -> None:
        with pytest.raises(CHECK_FAILED, match=name), engine.begin() as conn:
            conn.execute(insert(t.decision_model).values(values))

    for _ in range(2):  # up, down, up
        migrate(engine)
        assert current_revision(engine) == head_revision(engine)
        assert there()
        with engine.connect() as conn:
            assert conn.execute(select(t.decision_model)).all() == []
        with engine.begin() as conn:
            conn.execute(insert(t.decision_model).values(row(a, threshold=0.9)))
            conn.execute(insert(t.decision_model).values(row(b, **custom, key_sealed=None)))
        with engine.connect() as conn:
            stored = {r.human_id: r for r in conn.execute(select(t.decision_model))}
        assert stored[a].threshold == 0.9 and stored[b].threshold is None
        for found in stored.values():
            assert (found.operator_host, found.rejected, found.checks_used) == (False, False, 0)
            assert found.checks_day is None and found.last_failure_reason is None
        # Each row below breaks the one rule it is named for and no other.
        refused("ck_decision_model_provider", row(c, provider="router"))
        refused("ck_decision_model_form", row(c, **{**custom, "form": "completion"}))
        for shape in (
            row(c, form="decisions"),  # the list's entry has its form from the list
            row(c, endpoint_sealed=b"e" * 40),  # and no endpoint
            row(c, key_sealed=None),  # and always a key
            row(c, **{**custom, "form": None}),  # the owner's own has its form
            row(c, **{**custom, "endpoint_sealed": None}),  # and its endpoint
        ):
            refused("ck_decision_model_shape", shape)
        for threshold in (0.49, 1.01):
            refused("ck_decision_model_threshold", row(c, threshold=threshold))
        for limit in (0, 10001):
            refused("ck_decision_model_daily_limit", row(c, daily_limit=limit))
        refused("ck_decision_model_checks_used", row(c, checks_used=-1))
        downgrade(engine, _before(engine, rev))
        assert not there()
        with engine.connect() as conn:  # the humans outlive the table
            ids = conn.exec_driver_sql("SELECT id FROM human ORDER BY id").scalars().all()
        assert set(ids) >= {a, b, c}
    migrate(engine)
