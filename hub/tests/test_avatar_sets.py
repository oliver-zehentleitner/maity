"""Who may read a picture, decided for a page at once (docs/api.md §6.10; tsk-m49x61yesmb6, PR C).

`avatars.readable(conn, caller, ids)` is the set form of the rule, and `avatars.may_read` is one
id of it; `avatars.shown` gives a page's `avatar_url`s with one `urls` and one `public_urls`
read. The rule is unchanged: a matrix of callers and targets is decided by a copy of the rule
as it was read one id at a time (`_old_may_read`, `_old_avatar` below, the code of
`avatars.may_read` and `routes.people._avatar` before this change) and by the set form, and
the two agree everywhere on a stable database. A branch that compares the caller's memberships
with the target's reads both in one statement, so a membership that ended before that
statement is not paired with one read earlier; one that ends after it is the next read's.

Measured on SQLite before the change, for 1 and 5 rows: `GET /me/contacts` 9 and 37
statements, `GET /me/contact-of` 9 and 37, the reads of `avatars` for a person's listed agents
11 and 23; an organisation's page with 3 and 7 members 30 and 58. After it: 8, 8, 9 and 21,
each the same for both sizes."""

from __future__ import annotations

import re
import traceback
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import (
    Alias,
    CompoundSelect,
    Connection,
    Engine,
    Join,
    Select,
    insert,
    select,
    union,
    update,
)
from sqlalchemy.sql import visitors

from maity_hub import avatars, chunks, clock, public_pages
from maity_hub import tables as t
from maity_hub.ids import new_id
from maity_hub.scopes import OUTSIDE, has_scope
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import counts, counts_for, in_lists, listening
from tests.test_avatars import image
from tests.test_orgs import add_member, make_org
from tests.test_public_project_views import World, pages

HUB = SimpleNamespace(public_pages=True)
# The reads of the set form, by the function in `avatars` that sends them; `is_public` for an
# agent stays one id at a time, and its owner's listed agents are `public_people`'s.
BATCHED = {
    "_reads_orgs",
    "_shares_a_project",
    "_admin_of_their_agents",
    "_agent_reads",
    "public_ids",
    "_rows",
    "chosen_motifs",
}


# --- the rule as it was read one id at a time (before tsk-m49x61yesmb6, PR C) -----------------


def _old_active_memberships(member_id: str, *columns: Any) -> Any:
    column = t.membership.c.agent_id if member_id.startswith("agt-") else t.membership.c.human_id
    return select(*columns).where(column == member_id, t.membership.c.active.is_(True))


def _old_projects_of(conn: Connection, member_id: str) -> set[str]:
    return set(
        conn.execute(_old_active_memberships(member_id, t.membership.c.project_id)).scalars()
    )


def _old_reads_org(conn: Connection, human_id: str, org_id: str) -> bool:
    if (
        conn.execute(
            select(t.org_member.c.human_id).where(
                t.org_member.c.org_id == org_id, t.org_member.c.human_id == human_id
            )
        ).first()
        is not None
    ):
        return True
    m = t.membership.c
    return (
        conn.execute(
            select(m.id)
            .join(t.project, t.project.c.id == m.project_id)
            .where(
                t.project.c.owner_org_id == org_id,
                m.human_id == human_id,
                m.active.is_(True),
            )
            .limit(1)
        ).first()
        is not None
    )


def _old_may_read(conn: Connection, caller: Any, owner_id: str) -> bool:
    from maity_hub import agent_owners, attached
    from maity_hub.admin import is_instance_admin

    if caller.kind == "agent":
        if caller.agent_id == owner_id:
            return True
        if caller.membership_id is not None:
            memberships = select(t.membership.c.id).where(t.membership.c.id == caller.membership_id)
        else:
            memberships = attached.free_memberships(caller)
        mine = set(
            conn.execute(
                select(t.membership.c.project_id).where(
                    t.membership.c.id.in_(memberships), t.membership.c.trust != OUTSIDE
                )
            ).scalars()
        )
        return bool(mine & _old_projects_of(conn, owner_id))
    if caller.kind != "human":
        return False
    me = caller.human_id
    if me == owner_id:
        return True
    if owner_id.startswith("org-"):
        return _old_reads_org(conn, me, owner_id)
    if owner_id.startswith("agt-"):
        if agent_owners.owner_of(conn, owner_id) == me:
            return True
    elif is_instance_admin(conn, me):
        return True
    my_projects = {
        row.project_id: (row.trust, row.role_base)
        for row in conn.execute(
            select(t.membership.c.project_id, t.membership.c.trust, t.membership.c.role_base).where(
                t.membership.c.human_id == me, t.membership.c.active.is_(True)
            )
        )
    }
    if set(my_projects) & _old_projects_of(conn, owner_id):
        return True
    if owner_id.startswith("hum-"):
        admin_of = {
            p
            for p, (trust, role) in my_projects.items()
            if has_scope(trust, role, "human", "members:admin")
        }
        agents_in = set(
            conn.execute(
                select(t.membership.c.project_id)
                .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
                .where(t.agent_profile.c.owner_id == owner_id, t.membership.c.active.is_(True))
            ).scalars()
        )
        return bool(admin_of & agents_in)
    return False


def _old_branches(conn: Connection, caller: Any, owner_id: str) -> set[str]:
    """Every branch of the old per-id rule that admits the pair, each asked on its own (the
    rule itself stops at the first): which one decides a pair, and whether it decides alone."""
    from maity_hub import agent_owners
    from maity_hub.admin import is_instance_admin

    found: set[str] = set()
    if caller.kind == "agent":
        if caller.agent_id == owner_id:
            found.add("self")
        probe = SimpleNamespace(**{**vars(caller), "agent_id": None})
        if _old_may_read(conn, probe, owner_id):
            found.add("shared project")
        return found
    if caller.kind != "human":
        return found
    me = caller.human_id
    if me == owner_id:
        found.add("self")
    if owner_id.startswith("org-"):
        member = conn.execute(
            select(t.org_member.c.human_id).where(
                t.org_member.c.org_id == owner_id, t.org_member.c.human_id == me
            )
        ).first()
        if member is not None:
            found.add("organisation member")
        m = t.membership.c
        in_project = conn.execute(
            select(m.id)
            .join(t.project, t.project.c.id == m.project_id)
            .where(t.project.c.owner_org_id == owner_id, m.human_id == me, m.active.is_(True))
        ).first()
        if in_project is not None:
            found.add("organisation project")
        return found
    if owner_id.startswith("agt-"):
        if agent_owners.owner_of(conn, owner_id) == me:
            found.add("owner")
    elif is_instance_admin(conn, me):
        found.add("instance admin")
    rows = conn.execute(
        select(t.membership.c.project_id, t.membership.c.trust, t.membership.c.role_base).where(
            t.membership.c.human_id == me, t.membership.c.active.is_(True)
        )
    ).all()
    if {r.project_id for r in rows} & _old_projects_of(conn, owner_id):
        found.add("shared project")
    if owner_id.startswith("hum-"):
        admin_of = {
            r.project_id for r in rows if has_scope(r.trust, r.role_base, "human", "members:admin")
        }
        agents_in = set(
            conn.execute(
                select(t.membership.c.project_id)
                .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
                .where(t.agent_profile.c.owner_id == owner_id, t.membership.c.active.is_(True))
            ).scalars()
        )
        if admin_of & agents_in:
            found.add("admin of their agents")
    return found


def _old_avatar(conn: Connection, caller: Any, owner_id: str) -> str | None:
    if _old_may_read(conn, caller, owner_id):
        return avatars.urls(conn, [owner_id])[owner_id]
    if avatars.is_public(conn, HUB, owner_id):  # type: ignore[arg-type]
        return avatars.public_urls(conn, [owner_id])[owner_id]
    return None


# --- the matrix ---------------------------------------------------------------------------


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine, settings: Any) -> World:
    public_pages.configure(replace(settings, public_pages=True))
    return World(make_client, migrated)


def _human(engine: Engine, handle: str, **values: Any) -> str:
    human_id = factory.human(engine, handle)
    if values:
        with engine.begin() as conn:
            conn.execute(update(t.human).where(t.human.c.id == human_id).values(**values))
    return human_id


def _upload(engine: Engine, owner_id: str) -> None:
    with engine.begin() as conn:
        avatars.store_upload(conn, owner_id, image(size=(64, 64)))


def _remove(engine: Engine, membership_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == membership_id)
            .values(active=None, removed_at=clock.now())
        )


def _matrix(world: World, make_client: ClientFactory) -> tuple[dict[str, Any], dict[str, str]]:
    """The callers and the targets: every branch of §6.10, both ways."""
    engine = world.migrated
    project = world.project_id
    _upload(engine, world.owner.id)  # the instance admin, with an upload, public
    _upload(engine, world.anna.id)  # a co-member with an upload, private below
    with engine.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == world.anna.id).values(public_profile=False)
        )
    flow.project(world.anna, "annas")  # a private project of anna's
    with engine.connect() as conn:
        annas = conn.execute(select(t.project.c.id).where(t.project.c.slug == "annas")).scalar_one()
    unlisted = factory.agent(engine, annas, world.anna.id)  # anna's, in no public project
    plain = _human(engine, "plain")  # no picture, in no project
    shown = _human(engine, "shown")  # public, with an upload, in no project
    _upload(engine, shown)
    gone = _human(engine, "gone", deleted_at=clock.now())
    _upload(engine, gone)
    factory.membership(engine, project, "member", human_id=gone)
    left = _human(engine, "left")
    _upload(engine, left)
    _remove(engine, factory.membership(engine, project, "member", human_id=left))
    outsider = flow.human(pages(make_client), engine, "outsider")
    outside_agent = factory.agent(engine, project, outsider.id, "coder", trust=OUTSIDE)
    lead = flow.human(pages(make_client), engine, "lead")  # an admin of anna's project
    factory.membership(engine, annas, "coder", "admin", human_id=lead.id)
    org = make_org(world.owner)
    add_member(engine, org["id"], world.anna.id, "member")
    # Owners who share no project with their agent: only the owner branch lets them read it.
    remote = _human(engine, "remote")  # its agent is in the public project, listed
    remote_agent = factory.agent(engine, project, remote)
    hermit = _human(engine, "hermit")  # its agent is in a private project, not listed
    hidden = factory.project(engine, "hidden")
    hermit_agent = factory.agent(engine, hidden, hermit)
    # An agent in a project of the organisation: the organisation's member (anna, no member of
    # the project) does not read it; its owner does. An agent's owner is always a human.
    firm_project = factory.project(engine, "firm-work", owner_id=org["id"])
    firm_agent = factory.agent(engine, firm_project, world.owner.id)
    # A member of the organisation's project with no `org_member` row: it reads the
    # organisation's picture by the project alone (the second branch of `_reads_orgs`).
    contributor = _human(engine, "contributor")
    factory.membership(engine, firm_project, "member", human_id=contributor)
    # An admin of a project where a person's agent is a member, sharing no project with the
    # person themselves: it reads their picture by the admin branch alone.
    patron = _human(engine, "patron")  # in no project of its own
    _upload(engine, patron)
    workshop = factory.project(engine, "workshop")
    factory.agent(engine, workshop, patron)
    steward = _human(engine, "steward")
    factory.membership(engine, workshop, "coder", "admin", human_id=steward)
    targets = {
        "admin": world.owner.id,
        "co-member": world.anna.id,
        "listed agent": world.bot.id,
        "unlisted agent": unlisted.agent_id,
        "outside agent": outside_agent.agent_id,
        "no picture": plain,
        "public person": shown,
        "deleted": gone,
        "removed": left,
        "outsider": outsider.id,
        "lead": lead.id,
        "organisation": org["id"],
        "remote owner's listed agent": remote_agent.agent_id,
        "hermit's unlisted agent": hermit_agent.agent_id,
        "agent in the organisation's project": firm_agent.agent_id,
        "owner of an agent in another's project": patron,
    }
    callers = {
        "instance admin": SimpleNamespace(kind="human", human_id=world.owner.id),
        "co-member": SimpleNamespace(kind="human", human_id=world.anna.id),
        "stranger": SimpleNamespace(kind="human", human_id=plain),
        "outsider": SimpleNamespace(kind="human", human_id=outsider.id),
        "lead": SimpleNamespace(kind="human", human_id=lead.id),
        "owner of a listed agent": SimpleNamespace(kind="human", human_id=remote),
        "owner of an unlisted agent": SimpleNamespace(kind="human", human_id=hermit),
        "member of an organisation's project": SimpleNamespace(kind="human", human_id=contributor),
        "admin of a project with that agent": SimpleNamespace(kind="human", human_id=steward),
        "agent": SimpleNamespace(
            kind="agent",
            agent_id=world.bot.id,
            membership_id=None,
            credential_id=world.bot.credential_id,
        ),
        "agent in its project": SimpleNamespace(
            kind="agent",
            agent_id=unlisted.agent_id,
            membership_id=unlisted.membership_id,
            credential_id=unlisted.credential_id,
        ),
        "outside agent": SimpleNamespace(
            kind="agent",
            agent_id=outside_agent.agent_id,
            membership_id=None,
            credential_id=outside_agent.credential_id,
        ),
        "runner": SimpleNamespace(kind="runner"),
    }
    return callers, targets


def test_the_set_decides_every_caller_and_target_as_one_id_at_a_time(
    world: World, make_client: ClientFactory
) -> None:
    callers, targets = _matrix(world, make_client)
    ids = list(targets.values())
    seen: set[tuple[bool, bool]] = set()
    owned: set[tuple[str, str]] = set()
    alone: dict[str, set[tuple[str, str]]] = {}
    assert (len(callers), len(targets)) == (13, 16)
    with world.migrated.connect() as conn:
        for who, caller in callers.items():
            read = avatars.readable(conn, caller, ids)
            urls = avatars.shown(conn, HUB, caller, ids)  # type: ignore[arg-type]
            for what, owner_id in targets.items():
                old = _old_may_read(conn, caller, owner_id)
                branches = _old_branches(conn, caller, owner_id)
                assert bool(branches) == old, (who, what, branches)
                if len(branches) == 1:
                    alone.setdefault(next(iter(branches)), set()).add((who, what))
                assert (owner_id in read) == old, (who, what)
                assert avatars.may_read(conn, caller, owner_id) == old, (who, what)
                before = _old_avatar(conn, caller, owner_id)
                assert urls[owner_id] == before, (who, what)
                seen.add((old, before is not None))
                if old and _by_ownership_alone(conn, caller, owner_id):
                    owned.add((who, what))
    # Both answers occur, a readable target without a picture and a public picture included.
    assert seen == {(True, True), (True, False), (False, True), (False, False)}, seen
    # The owner branch (`agent_owners.owners_of`) is the one reason for these: the owner shares
    # no project with its agent, and an agent's picture is no instance admin's to read.
    assert owned == {
        ("owner of a listed agent", "remote owner's listed agent"),
        ("owner of an unlisted agent", "hermit's unlisted agent"),
        ("outsider", "outside agent"),
        ("instance admin", "agent in the organisation's project"),
    }, owned
    # Every branch of the rule is the one reason for some pair, so the set form is checked
    # against each branch on its own, not only where another branch admits the pair too.
    assert set(alone) == {
        "self",
        "organisation member",
        "organisation project",
        "owner",
        "instance admin",
        "shared project",
        "admin of their agents",
    }, alone
    # The second branch of an organisation's picture, and the admin of a project with the
    # person's agent: each admits its pair alone.
    assert ("member of an organisation's project", "organisation") in alone["organisation project"]
    assert ("admin of a project with that agent", "owner of an agent in another's project") in (
        alone["admin of their agents"]
    )
    # A member of the organisation does not read the agent in its project.
    with world.migrated.connect() as conn:
        anna = callers["co-member"]
        assert not avatars.may_read(conn, anna, targets["agent in the organisation's project"])


def _by_ownership_alone(conn: Connection, caller: Any, owner_id: str) -> bool:
    """Whether the caller, a human, reads this agent's picture only as its owner: it owns the
    agent and holds no active membership in a project the agent is in."""
    if caller.kind != "human" or not owner_id.startswith("agt-"):
        return False
    from maity_hub import agent_owners

    if agent_owners.owners_of(conn, [owner_id]).get(owner_id) != caller.human_id:
        return False
    m = t.membership.c
    theirs = set(
        conn.execute(
            select(m.project_id).where(m.agent_id == owner_id, m.active.is_(True))
        ).scalars()
    )
    mine = set(
        conn.execute(
            select(m.project_id).where(m.human_id == caller.human_id, m.active.is_(True))
        ).scalars()
    )
    return not theirs & mine


def test_a_readable_person_without_a_picture_shows_none_even_when_public(
    world: World, migrated: Engine
) -> None:
    """`avatar_url` is null where the caller may read the person and no picture applies,
    though their profile is public: the public address is for a caller who may not read."""
    plain = _human(migrated, "plain")
    factory.membership(migrated, world.project_id, "member", human_id=plain)
    anna = SimpleNamespace(kind="human", human_id=world.anna.id)
    with migrated.connect() as conn:
        assert avatars.readable(conn, anna, [plain]) == {plain}
        assert avatars.shown(conn, HUB, anna, [plain]) == {plain: None}  # type: ignore[arg-type]


# --- the statements -----------------------------------------------------------------------


def _contacts(engine: Engine, me: str, reverse: bool) -> Any:
    made = [0]

    def grow(n: int) -> None:
        for _ in range(n):
            made[0] += 1
            other = _human(engine, f"contact-{new_id('human')[4:]}")
            _upload(engine, other)
            pair = (other, me) if reverse else (me, other)
            with engine.begin() as conn:
                conn.execute(
                    insert(t.contact).values(
                        human_id=pair[0],
                        contact_id=pair[1],
                        since=clock.now() - timedelta(seconds=made[0]),
                    )
                )

    return grow


@pytest.mark.parametrize(("path", "reverse"), [("/me/contacts", False), ("/me/contact-of", True)])
def test_the_contact_lists_cost_the_same_for_1_and_5_people(
    world: World, make_client: ClientFactory, path: str, reverse: bool
) -> None:
    """Read by a human who is no instance admin, so every branch of the rule is asked."""
    reader = flow.human(pages(make_client), world.migrated, "reader")
    one, five = counts_for(
        world.migrated,
        lambda: reader.get(path, params={"limit": 200}),
        _contacts(world.migrated, reader.id, reverse),
    )
    assert one == five, (one, five)
    items = reader.get(path, params={"limit": 200}).json()["items"]
    assert len(items) == 5 and all(i["avatar_url"] for i in items)  # public pictures


def test_an_organisations_members_cost_the_same_for_1_and_5(
    world: World, make_client: ClientFactory
) -> None:
    org = make_org(world.owner)
    reader = flow.human(pages(make_client), world.migrated, "reader")
    add_member(world.migrated, org["id"], reader.id, "member")

    def grow(n: int) -> None:
        for _ in range(n):
            member = _human(world.migrated, f"member-{new_id('human')[4:]}")
            _upload(world.migrated, member)
            add_member(world.migrated, org["id"], member, "member")

    # The organisation's owner and the reader are members already.
    one, five = counts_for(
        world.migrated, lambda: reader.get(f"/people/{org['handle']}"), grow, sizes=(3, 7), have=2
    )
    assert one == five, (one, five)
    assert len(reader.get(f"/people/{org['handle']}").json()["members"]) == 7


def _avatar_reads(engine: Engine, call: Any) -> int:
    """The statements `call` sends from `avatars`: the rule and the pictures."""
    seen = [0]

    def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        stack = traceback.extract_stack()
        if counts(statement) and any(f.filename.endswith("avatars.py") for f in stack):
            seen[0] += 1

    with listening(engine, count, async_engines=False):
        answer = call()
    assert answer.status_code == 200, answer.text
    return seen[0]


def test_a_persons_listed_agents_cost_the_same_for_1_and_5(
    world: World, make_client: ClientFactory
) -> None:
    """The listed agents of a person's page, read by a co-member of theirs."""
    made = [1]  # the world's bot is listed already

    def call() -> Any:
        return world.anna.get(f"/people/{world.owner.handle}")

    found = []
    for size in (1, 5):
        while made[0] < size:
            made[0] += 1
            handle = f"bot-{made[0]}"
            flow.agent(
                pages(make_client),
                world.owner,
                agent={"handle": handle, "display_name": handle},
            )
        found.append(_avatar_reads(world.migrated, call))
        assert len(call().json()["agents"]) == size
    assert found[0] == found[1], found


# --- a membership that ends while the page is read ------------------------------------------


def test_a_membership_ended_while_the_page_is_read_shows_no_picture(
    world: World, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader shares a project with each contact, until its membership ends in `/me/
    contacts`' own transaction, after the page's first read of the rule (a hook on the instance
    admin's check, which the rule asks before it reads any membership). No contact's picture
    is then the reader's to read: the membership ended before the statement that reads the
    reader's memberships with the contact's, and the decision is made on that statement's
    rows, not on a read of the reader's memberships taken before it."""
    engine = world.migrated
    reader = flow.human(make_client, engine, "reader")  # no public pages: no public fallback
    member = factory.membership(engine, world.project_id, "member", human_id=reader.id)
    contacts = []
    for i in range(3):
        other = _human(engine, f"colleague-{i}", public_profile=False)
        _upload(engine, other)
        factory.membership(engine, world.project_id, "member", human_id=other)
        with engine.begin() as conn:
            conn.execute(
                insert(t.contact).values(
                    human_id=reader.id, contact_id=other, since=clock.now() - timedelta(seconds=i)
                )
            )
        contacts.append(other)
    before = reader.get("/me/contacts").json()["items"]
    assert all(i["avatar_url"] for i in before)  # a co-member reads them
    from maity_hub import admin

    real = admin.is_instance_admin
    fired: list[bool] = []

    def ending(conn: Connection, human_id: str) -> bool:
        if not fired:
            fired.append(True)
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == member)
                .values(active=None, removed_at=clock.now())
            )
        return real(conn, human_id)

    monkeypatch.setattr(admin, "is_instance_admin", ending)
    after = reader.get("/me/contacts")
    monkeypatch.undo()
    assert fired and after.status_code == 200, after.text
    assert [i["avatar_url"] for i in after.json()["items"]] == [None, None, None]


# --- the shape of the statements that compare memberships ----------------------------------

# The branches that compare the caller's memberships with the target's, and the one other
# branch that reads memberships (an organisation's projects, the caller's alone, by design).
JOINED = {"_shares_a_project", "_admin_of_their_agents", "_agent_reads"}


def _leaves(source: Any) -> list[Any]:
    """The tables and aliases a FROM item joins, however the joins nest."""
    if isinstance(source, Join):
        return _leaves(source.left) + _leaves(source.right)
    return [source]


def _is_membership(source: Any) -> bool:
    return source is t.membership or (isinstance(source, Alias) and source.element is t.membership)


_MEMBERSHIP_NAME = re.compile(r"(?<![a-z0-9_])membership(?![a-z0-9_])")


def _reads_membership(compiled: Any, sql: str = "") -> bool:
    """Whether a statement reads the membership table anywhere, under any alias and in any
    subquery, CTE or compound select: a Core select by its elements, not the rendered (and
    maybe quoted) SQL. SQLAlchemy's traversal reaches a table from the columns it is selected
    by, without `select_from` (every shape of `_membership_shapes`, checked on the real
    library). Anything else (raw text, or a driver-level read, which reaches the listener with
    no compiled statement) is judged on its SQL instead, `sql` as the cursor received it or the
    compiled string, in any case and quoting, so the guard fails closed, not open."""
    statement = getattr(compiled, "statement", None)
    if isinstance(statement, (Select, CompoundSelect)):
        return any(_is_membership(element) for element in visitors.iterate(statement))
    rendered = f"{sql}\n{getattr(compiled, 'string', '') or ''}"
    return _MEMBERSHIP_NAME.search(rendered.lower()) is not None


def _listener(sent: list[tuple[str, set[str], bool, bool]], within: str | None = "readable") -> Any:
    """The guard's `before_cursor_execute` listener: each statement sent from inside `within`
    (a function of `avatars`; None: every statement), with the `avatars` frames it came from,
    whether it joins two memberships and whether it reads one."""

    def heard(
        _conn: Any, _cursor: Any, statement: str, _params: Any, context: Any, *_: Any
    ) -> None:
        names = {f.name for f in traceback.extract_stack() if f.filename.endswith("avatars.py")}
        if within is None or within in names:
            compiled = getattr(context, "compiled", None)
            sent.append(
                (
                    statement,
                    names,
                    _joins_two_memberships(compiled),
                    _reads_membership(compiled, statement),
                )
            )

    return heard


def _membership_shapes() -> dict[str, Any]:
    """Every way a statement may read the membership table, and one that reads none."""
    m = t.membership
    alias = m.alias("m")
    sub = select(m.c.project_id).subquery()
    cte = select(m.c.project_id).cte("c")
    return {
        "plain columns": select(m.c.project_id).where(m.c.human_id == "hum-x"),
        "an alias's columns": select(alias.c.project_id),
        "implicit FROM with a join": select(m.c.id).join(
            t.project, t.project.c.id == m.c.project_id
        ),
        "IN a subquery": select(t.human.c.id).where(t.human.c.id.in_(select(m.c.human_id))),
        "a FROM subquery": select(sub.c.project_id),
        "a CTE": select(cte.c.project_id),
        "a UNION": union(select(t.human.c.id), select(m.c.human_id)),
        "select_from": select(t.human.c.id).select_from(m),
    }


def test_the_membership_detector_finds_every_shape_of_a_read(migrated: Engine) -> None:
    """`_reads_membership` on real compiled statements, on the test engine's dialect: every
    shape that reads the membership table, and none for a read of another table only."""
    found = {
        name: _reads_membership(statement.compile(dialect=migrated.dialect))
        for name, statement in _membership_shapes().items()
    }
    assert all(found.values()), found
    assert not _reads_membership(select(t.human.c.id).compile(dialect=migrated.dialect))
    text = SimpleNamespace(statement=None, string='SELECT "MEMBERSHIP".id FROM "MEMBERSHIP"')
    assert _reads_membership(text)  # no Core statement: the rendered SQL, any case or quoting
    assert not _reads_membership(SimpleNamespace(statement=None, string="SELECT 1"))


@pytest.mark.parametrize(
    ("table", "quoted", "reads"),
    [("membership", False, True), ("membership", True, True), ("human", False, False)],
)
def test_a_driver_level_read_is_classified_by_the_guards_listener(
    migrated: Engine, table: str, quoted: bool, reads: bool
) -> None:
    """A read sent by `exec_driver_sql` reaches the listener with no compiled statement: the
    guard's own listener (`_listener`) still classifies it, by the SQL the cursor received,
    the table's name quoted as the engine's dialect quotes it or not."""
    name = migrated.dialect.identifier_preparer.quote_identifier(table) if quoted else table
    sql = f"SELECT id FROM {name}"
    sent: list[tuple[str, set[str], bool, bool]] = []
    with (
        listening(migrated, _listener(sent, within=None), async_engines=False),
        migrated.connect() as conn,
    ):
        conn.exec_driver_sql(sql).all()
    driver = [entry for entry in sent if entry[0] == sql]
    assert len(driver) == 1, sent
    assert driver[0][3] is reads, driver


def _joins_two_memberships(compiled: Any) -> bool:
    """Whether a compiled statement joins two distinct occurrences of the membership table in
    one FROM item, whatever their aliases are called: the structure, not the rendered SQL."""
    statement = getattr(compiled, "statement", None)
    if not isinstance(statement, Select):
        return False
    for source in statement.get_final_froms():
        memberships = {id(leaf) for leaf in _leaves(source) if _is_membership(leaf)}
        if len(memberships) >= 2:
            return True
    return False


def test_each_comparison_of_memberships_is_one_statement(
    world: World, make_client: ClientFactory
) -> None:
    """The mid-read test above catches the caller's memberships read before the page; this
    one catches a branch split into two statements of its own (the caller's memberships, then
    the target's), which would pair two moments again. Every statement a comparing branch
    sends joins two occurrences of the membership table in one FROM (the compiled statement's
    structure, whatever the aliases are called), and no other statement of the rule reads a
    membership but an organisation's project's."""
    callers, targets = _matrix(world, make_client)
    ids = list(targets.values())
    sent: list[tuple[str, set[str], bool, bool]] = []
    with (
        listening(world.migrated, _listener(sent), async_engines=False),
        world.migrated.connect() as conn,
    ):
        for caller in callers.values():
            avatars.readable(conn, caller, ids)
    comparing = [(s, n, j) for s, n, j, _ in sent if n & JOINED]
    assert {name for _, n, _ in comparing for name in n & JOINED} == JOINED  # each one ran
    assert all(j for _, _, j in comparing), [s for s, _, j in comparing if not j]
    others = [(s, n) for s, n, _, reads in sent if not n & JOINED and reads]
    assert others, "the organisations' projects read no membership"  # the detector sees one
    assert all("_reads_orgs" in n for _, n in others), [s for s, _ in others]


# --- the IN lists in chunks ---------------------------------------------------------------


def test_many_targets_are_decided_in_chunks_alike(
    world: World, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    callers, targets = _matrix(world, make_client)
    ids = list(targets.values())
    with world.migrated.connect() as conn:
        by_default = {
            who: (avatars.readable(conn, c, ids), avatars.shown(conn, HUB, c, ids))  # type: ignore[arg-type]
            for who, c in callers.items()
        }
    monkeypatch.setattr(chunks, "CHUNK", 2)
    widths: list[int] = []

    def heard(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        names = {f.name for f in traceback.extract_stack() if f.filename.endswith("avatars.py")}
        if names & BATCHED and "is_public" not in names:
            widths.append(max(in_lists(statement), default=0))

    with (
        listening(world.migrated, heard, async_engines=False),
        world.migrated.connect() as conn,
    ):
        in_twos = {
            who: (avatars.readable(conn, c, ids), avatars.shown(conn, HUB, c, ids))  # type: ignore[arg-type]
            for who, c in callers.items()
        }
    assert in_twos == by_default
    assert widths and max(widths) <= 2, widths
