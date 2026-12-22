"""docs/api.md §6.26: an organisation's row is locked before any project's. A project route
reads the project's owner with the caller's membership, locks the owning organisation, then the
project, and answers `409 project_moved` when the project went to another owner in between, the
organisation that owns it now being unlocked. These pins hold each route as it is: which
organisations it locks and in which order, and where it checks (a rename, a transfer, the
repository confirmation; the forge token's removal is in test_forge_project_token.py). The move
is made by a hook at the route's project lock, as test_org_transfer.py makes it at the
organisation's lock."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import events, orgs
from maity_hub import tables as t
from maity_hub.routes import projects as project_routes
from tests import flow
from tests.conftest import ClientFactory
from tests.test_orgs import make_org

PROJECT_MOVED = (
    409,
    "invalid_transition",
    "the project moved to another owner meanwhile: try again",
    {"reason": "project_moved"},
)


def refusal(response: Any) -> tuple[int, str, str, dict[str, Any]]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["message"], error["details"]


def owned_by(owner_id: str, org_id: str | None) -> dict[str, Any]:
    if org_id is None:
        return {"owner_id": owner_id, "owner_human_id": owner_id, "owner_org_id": None}
    return {"owner_id": org_id, "owner_human_id": None, "owner_org_id": org_id}


def row(engine: Engine, slug: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project).where(t.project.c.slug == slug)).one()


class Locks:
    """Records the organisation and project locks the route takes, in order, and moves the
    project to `values` at its first project lock (None: no move)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, values: dict[str, Any] | None) -> None:
        self.taken: list[tuple[str, str]] = []
        self.values = values
        # The route calls `lock_project` by the name it imported from `events`: replaced there.
        real_org, real_project = orgs.lock, events.lock_project

        def org_lock(conn: Any, org_id: str) -> Any:
            self.taken.append(("org", org_id))
            return real_org(conn, org_id)

        def project_lock(conn: Any, project_id: str) -> Any:
            first = not any(kind == "project" for kind, _ in self.taken)
            self.taken.append(("project", project_id))
            if first and self.values is not None:
                conn.execute(
                    update(t.project).where(t.project.c.id == project_id).values(self.values)
                )
            return real_project(conn, project_id)

        monkeypatch.setattr(orgs, "lock", org_lock)
        monkeypatch.setattr(project_routes, "lock_project", project_lock)

    def before_the_project(self) -> list[str]:
        """The organisations locked before the first project lock, in order."""
        found: list[str] = []
        for kind, ident in self.taken:
            if kind == "project":
                break
            found.append(ident)
        return found


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


@pytest.fixture
def two_orgs(owner: flow.Human) -> tuple[str, str]:
    """`oz-team` and `oz-two`, both the owner's."""
    return make_org(owner, "oz-team", "OZ Team")["id"], make_org(owner, "oz-two", "OZ Two")["id"]


def org_project(owner: flow.Human, slug: str = "shop", org: str = "oz-team") -> None:
    made = owner.post(
        "/projects",
        {"slug": slug, "name": slug.title(), "owner": org, "public_page": "off"},
    )
    assert made.status_code == 201, made.text


# --- PATCH: a rename locks the organisation, any other change does not --------------------------


def test_a_rename_of_a_humans_project_that_went_into_an_organisation_is_refused(
    owner: flow.Human, two_orgs: tuple[str, str], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    flow.project(owner, "shop")
    locks = Locks(monkeypatch, owned_by(owner.id, two_orgs[0]))
    refused = owner.patch("/projects/maintainer/shop", {"slug": "store", "reason": "new name"})
    assert refusal(refused) == PROJECT_MOVED
    assert locks.before_the_project() == []  # it had no organisation to lock
    monkeypatch.undo()
    shop = row(migrated, "shop")
    assert (shop.owner_org_id, shop.slug) == (None, "shop")


def test_a_rename_of_an_organisations_project_that_went_to_a_human_is_refused(
    owner: flow.Human, two_orgs: tuple[str, str], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_project(owner)
    locks = Locks(monkeypatch, owned_by(owner.id, None))
    refused = owner.patch("/projects/oz-team/shop", {"slug": "store", "reason": "new name"})
    assert refusal(refused) == PROJECT_MOVED
    assert locks.before_the_project() == [two_orgs[0]]
    monkeypatch.undo()
    assert row(migrated, "shop").owner_org_id == two_orgs[0]


def test_a_patch_that_is_no_rename_neither_locks_the_organisation_nor_checks_a_move(
    owner: flow.Human, two_orgs: tuple[str, str], migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As the route is now: only a rename reads the namespace, so only a rename takes the
    organisation's lock and asks whether the project moved. Any other PATCH goes on, under the
    project's lock alone, on the project as that lock finds it."""
    org_project(owner)
    locks = Locks(monkeypatch, owned_by(owner.id, None))
    changed = owner.patch("/projects/oz-team/shop", {"name": "Another name"})
    assert changed.status_code == 200, changed.text
    assert locks.before_the_project() == []
    assert [kind for kind, _ in locks.taken] == ["project"]
    monkeypatch.undo()
    shop = row(migrated, "shop")
    assert (shop.owner_org_id, shop.name) == (None, "Another name")  # the move was kept


# --- the transfer: both organisations, in the order of their ids -------------------------------


def test_a_transfer_locks_both_organisations_in_the_order_of_their_ids(
    owner: flow.Human, two_orgs: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = two_orgs
    org_project(owner)
    # one way and back: in one of the two the owning organisation has the larger id
    for name, to in (("oz-team/shop", second), ("oz-two/shop", first)):
        # One nested context per direction: it undoes its own hooks only, the fixtures' stay.
        with monkeypatch.context() as hooks:
            locks = Locks(hooks, None)
            moved = owner.post(f"/projects/{name}/transfer", {"to": to})
            assert moved.status_code == 200, moved.text
            assert locks.before_the_project() == sorted({first, second})


def test_a_transfer_to_a_human_locks_only_the_owning_organisation(
    owner: flow.Human, two_orgs: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    org_project(owner)
    locks = Locks(monkeypatch, None)
    moved = owner.post("/projects/oz-team/shop/transfer", {"to": owner.id})
    assert moved.status_code == 200, moved.text
    assert locks.before_the_project() == [two_orgs[0]]


@pytest.mark.parametrize("start", ["human", "organisation"])
def test_a_transfer_that_finds_the_project_moved_is_refused(
    owner: flow.Human,
    two_orgs: tuple[str, str],
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    start: str,
) -> None:
    first, second = two_orgs
    if start == "human":
        flow.project(owner, "shop")
        name, values = "maintainer/shop", owned_by(owner.id, first)
    else:
        org_project(owner)
        name, values = "oz-team/shop", owned_by(owner.id, None)
    before = row(migrated, "shop")
    Locks(monkeypatch, values)
    refused = owner.post(f"/projects/{name}/transfer", {"to": second})
    assert refusal(refused) == PROJECT_MOVED
    monkeypatch.undo()
    assert row(migrated, "shop").owner_id == before.owner_id


# --- the repository confirmation -------------------------------------------------------------


@pytest.mark.parametrize("start", ["human", "organisation"])
def test_a_confirmation_that_finds_the_project_moved_is_refused(
    owner: flow.Human,
    two_orgs: tuple[str, str],
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    start: str,
) -> None:
    """Before any other check of the call: the project moved, so its namespace owner is
    another, and the call is to be made again."""
    url = "https://github.com/acme/shop"
    if start == "human":
        flow.project(owner, "shop", repository={"url": url})
        name, values, locked = "maintainer/shop", owned_by(owner.id, two_orgs[0]), []
    else:
        org_project(owner)
        carried = owner.patch("/projects/oz-team/shop", {"repository": {"url": url}})
        assert carried.status_code == 200, carried.text
        name, values, locked = "oz-team/shop", owned_by(owner.id, None), [two_orgs[0]]
    locks = Locks(monkeypatch, values)
    refused = owner.post(f"/projects/{name}/repository/confirm", {"url": url})
    assert refusal(refused) == PROJECT_MOVED
    assert locks.before_the_project() == locked
    monkeypatch.undo()
    assert row(migrated, "shop").repository_owner_confirmed is False
