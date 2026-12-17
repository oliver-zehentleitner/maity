"""`orgs.lock_for` (docs/api.md §6.26: an organisation's row is locked before any project's): the
organisations a project route locks and in which order, the project's lock after them, and
`project_moved` when the project went to another owner between the route's first read and that
lock. The routes' answers are pinned in test_project_moved.py and test_forge_project_token.py;
this pins the helper itself. SQLite takes no row locks, so what is pinned here is the order of
the calls; PostgreSQL and MariaDB run the same tests in CI."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import access, events, orgs
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.errors import ApiError
from tests import flow
from tests.conftest import ClientFactory
from tests.test_orgs import make_org

PROJECT_MOVED = (
    409,
    "invalid_transition",
    "the project moved to another owner meanwhile: try again",
    {"reason": "project_moved"},
)


@pytest.fixture
def world(make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """`maintainer/maity`, the owner's own project, and `oz-team/shop` of the organisation
    `oz-team`; `oz-two` another organisation of the owner's."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    team = make_org(owner, "oz-team", "OZ Team")["id"]
    two = make_org(owner, "oz-two", "OZ Two")["id"]
    made = owner.post(
        "/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team", "public_page": "off"}
    )
    assert made.status_code == 201, made.text
    return {"owner": owner.id, "team": team, "two": two}


class Calls:
    """Records `orgs.lock` and the project lock, in order; the project lock may first move the
    project to `values`, between the route's read and the lock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, values: dict[str, Any] | None = None):
        self.taken: list[tuple[str, str]] = []
        self.values = values
        real_org, real_project = orgs.lock, events.lock_project

        def org_lock(conn: Any, org_id: str) -> Any:
            self.taken.append(("org", org_id))
            return real_org(conn, org_id)

        def project_lock(conn: Any, project_id: str) -> Any:
            self.taken.append(("project", project_id))
            if self.values is not None:
                conn.execute(
                    update(t.project).where(t.project.c.id == project_id).values(self.values)
                )
            return real_project(conn, project_id)

        self.project_lock = project_lock
        monkeypatch.setattr(orgs, "lock", org_lock)
        # the default relock, which `lock_for` imports where it uses it
        monkeypatch.setattr(events, "lock_project", project_lock)


def mine(conn: Any, owner: str, name: str) -> access.Membership:
    return access.membership(conn, Caller(kind="human", via="cookie", human_id=owner), name)


def owned_by(owner_id: str, org_id: str | None) -> dict[str, Any]:
    if org_id is None:
        return {"owner_id": owner_id, "owner_human_id": owner_id, "owner_org_id": None}
    return {"owner_id": org_id, "owner_human_id": None, "owner_org_id": org_id}


def refused(call: Any) -> tuple[int, str, str, dict[str, Any]]:
    with pytest.raises(ApiError) as raised:
        call()
    error = raised.value
    return error.status, error.code, error.message, error.details


def test_the_owning_organisation_then_the_project_read_under_its_lock(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = Calls(monkeypatch)
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], "oz-team/shop")
        # another writer's change between the read and the lock: the lock's row is the one kept
        conn.execute(update(t.project).where(t.project.c.id == read.project.id).values(name="New"))
        locked = orgs.lock_for(conn, read)
    assert calls.taken == [("org", world["team"]), ("project", read.project.id)]
    assert (locked.project.id, locked.project.name) == (read.project.id, "New")
    assert locked.row is read.row  # the membership's own row is not read again


def test_a_humans_project_locks_no_organisation(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = Calls(monkeypatch)
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], "maintainer/maity")
        orgs.lock_for(conn, read)
    assert calls.taken == [("project", read.project.id)]


@pytest.mark.parametrize("name", ["oz-team/shop", "maintainer/maity"])
@pytest.mark.parametrize("also", ["team", "two"])
def test_another_organisation_is_locked_too_each_once_in_the_order_of_their_ids(
    world: dict[str, Any],
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    also: str,
) -> None:
    """The owning organisation and `also` (a transfer's receiver), whichever has the smaller id
    first, the same one once, and only then the project."""
    calls = Calls(monkeypatch)
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], name)
        orgs.lock_for(conn, read, also=world[also])
    owning = {world["team"]} if name == "oz-team/shop" else set()
    expected = [("org", i) for i in sorted(owning | {world[also]})]
    assert calls.taken == [*expected, ("project", read.project.id)]


@pytest.mark.parametrize(
    ("name", "to"), [("oz-team/shop", None), ("maintainer/maity", "team"), ("oz-team/shop", "two")]
)
def test_a_project_that_moved_before_its_lock_is_project_moved(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch, name: str, to: Any
) -> None:
    """Out of an organisation, into one, from one to another: the owner the project has under
    the lock is not the one whose organisation was locked first."""
    Calls(monkeypatch, owned_by(world["owner"], None if to is None else world[to]))
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], name)
        assert refused(lambda: orgs.lock_for(conn, read)) == PROJECT_MOVED


def test_without_the_organisations_the_project_is_locked_alone_and_no_move_is_asked(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`orgs_first=False`, a PATCH that is no rename: no organisation's lock, and the project
    as its lock finds it, moved or not."""
    calls = Calls(monkeypatch, owned_by(world["owner"], None))
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], "oz-team/shop")
        locked = orgs.lock_for(conn, read, orgs_first=False, also=world["two"])
    assert calls.taken == [("project", read.project.id)]
    assert locked.project.owner_org_id is None


def test_the_routes_own_project_lock_is_the_one_taken(
    world: dict[str, Any], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A route passes the lock it imported, so its own name stays the one a test replaces; the
    default is then not called."""
    calls = Calls(monkeypatch)
    used: list[str] = []

    def routes_lock(conn: Any, project_id: str) -> Any:
        used.append(project_id)
        return calls.project_lock(conn, project_id)

    def default(*_args: Any) -> Any:
        raise AssertionError("the default project lock was taken")

    monkeypatch.setattr(events, "lock_project", default)
    with migrated.begin() as conn:
        read = mine(conn, world["owner"], "oz-team/shop")
        orgs.lock_for(conn, read, relock=routes_lock)
    assert used == [read.project.id]
    assert calls.taken == [("org", world["team"]), ("project", read.project.id)]
