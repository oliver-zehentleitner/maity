"""Who acts as a project's namespace owner (docs/api.md §6.25, §6.26, §11.4, §16.9): the human who
owns the namespace, for a project of an organisation any owner of it. Four routes ask it, each in
its own words: the transfer, the repository confirmation and the public page here, the GitLab
token in test_forge_project_token.py. These pins hold each route's refusal as it is, code, text
and details, for an agent, a co-owner who is not the namespace owner, and an admin or a member of
the organisation that owns the project; and that an owner of the organisation passes."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.routes import projects as project_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_orgs import add_member, delete_org, make_org

URL = "https://github.com/acme/maity"
HUMANS = "/projects/maintainer/maity"
ORGS = "/projects/oz-team/shop"

ORG_ROLE = (
    403,
    "forbidden",
    "the role in the organisation does not allow this",
    {"reason": "org_role"},
)


def refusal(response: Any) -> tuple[int, str, str, dict[str, Any]]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["message"], error["details"]


def humans_only(message: str) -> tuple[int, str, str, dict[str, Any]]:
    return 403, "forbidden", message, {"reason": "humans_only"}


def not_the_owner(message: str) -> tuple[int, str, str, dict[str, Any]]:
    return 403, "forbidden", message, {}


def project_id(engine: Engine, slug: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == slug)
        ).scalar_one()
    return found


@pytest.fixture
def people(make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """`maintainer/maity`, a human's project, with `anna` a second owner of it; `oz-team/shop`,
    an organisation's, with `second` another owner of the organisation and `adm` and `mem` its
    admin and member, both owners of the project but not of the organisation; and an admin
    agent in each project."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL})
    anna = flow.human(make_client, migrated, "anna")
    factory.membership(migrated, project_id(migrated, "maity"), "owner", human_id=anna.id)
    org = make_org(owner, "oz-team", "OZ Team")
    second = flow.human(make_client, migrated, "second")
    add_member(migrated, org["id"], second.id, "owner")
    made = owner.post(
        "/projects",
        {
            "slug": "shop",
            "name": "Shop",
            "owner": "oz-team",
            "repository": {"url": URL},
            "public_page": "off",
        },
    )
    assert made.status_code == 201, made.text
    shop = project_id(migrated, "shop")
    found = {"owner": owner, "anna": anna, "second": second, "org": org}
    for handle, role in (("adm", "admin"), ("mem", "member")):
        who = flow.human(make_client, migrated, handle)
        add_member(migrated, org["id"], who.id, role)
        factory.membership(migrated, shop, "owner", human_id=who.id)
        found[role] = who
    found["agent"] = flow.agent(make_client, owner, role="admin")
    found["org_agent"] = flow.agent(make_client, owner, "oz-team/shop", role="admin")
    return found


# --- the transfer (`project_names.authority`) --------------------------------------------------


def test_who_transfers_a_project(people: dict[str, Any]) -> None:
    owner, anna = people["owner"], people["anna"]
    to = {"to": anna.id}
    assert refusal(people["agent"].post(f"{HUMANS}/transfer", to)) == humans_only(
        "a project is transferred by a human"
    )
    assert refusal(anna.post(f"{HUMANS}/transfer", {"to": owner.id})) == not_the_owner(
        "only the project's namespace owner transfers it"
    )
    for role in ("admin", "member"):
        assert refusal(people[role].post(f"{ORGS}/transfer", to)) == ORG_ROLE
    assert refusal(people["org_agent"].post(f"{ORGS}/transfer", to)) == humans_only(
        "a project is transferred by a human"
    )
    # an owner of the organisation passes: it hands the project to themselves in the call
    moved = people["second"].post(f"{ORGS}/transfer", {"to": people["second"].id})
    assert moved.status_code == 200, moved.text


# --- the repository confirmation (`confirm_repository`) ----------------------------------------


def test_who_confirms_the_repository(people: dict[str, Any]) -> None:
    body = {"url": URL}
    assert refusal(people["agent"].post(f"{HUMANS}/repository/confirm", body)) == humans_only(
        "only the namespace owner confirms the repository"
    )
    assert refusal(people["anna"].post(f"{HUMANS}/repository/confirm", body)) == not_the_owner(
        "only the project's namespace owner confirms its repository"
    )
    for role in ("admin", "member"):
        assert refusal(people[role].post(f"{ORGS}/repository/confirm", body)) == ORG_ROLE
    assert refusal(people["org_agent"].post(f"{ORGS}/repository/confirm", body)) == humans_only(
        "only the namespace owner confirms the repository"
    )
    assert people["second"].post(f"{ORGS}/repository/confirm", body).status_code == 200
    assert people["owner"].post(f"{HUMANS}/repository/confirm", body).status_code == 200


# --- the public page (`_namespace_owner_only`) -------------------------------------------------


@pytest.mark.parametrize("field", [{"public_page": "on"}, {"public_about": "About us"}])
def test_who_sets_the_public_page(people: dict[str, Any], field: dict[str, str]) -> None:
    # An agent never reaches the namespace owner's check: `project:admin`, which the PATCH asks
    # first, is a human's alone (§2.3 ʰ), so its own `humans_only` text is never answered.
    lacks_the_scope = (403, "forbidden", "the role lacks the scope", {"scope": "project:admin"})
    assert refusal(people["agent"].patch(HUMANS, field)) == lacks_the_scope
    assert refusal(people["org_agent"].patch(ORGS, field)) == lacks_the_scope
    assert refusal(people["anna"].patch(HUMANS, field)) == not_the_owner(
        "only the project's namespace owner sets its public page"
    )
    for role in ("admin", "member"):
        assert refusal(people[role].patch(ORGS, field)) == ORG_ROLE
    assert people["second"].patch(ORGS, field).status_code == 200
    assert people["owner"].patch(HUMANS, field).status_code == 200


# --- the look at a new project's repository (`_create_served`) ---------------------------------


def _served(engine: Engine, settings: Settings, owner: str | None, human_id: str) -> bool:
    """`_create_served` with the app's engine and a hub that lists `oz-team` as its own."""
    hub = replace(settings, forge_instance_namespaces=frozenset({"oz-team", "maintainer"}))
    state = SimpleNamespace(engine=engine, settings=hub)
    request: Any = SimpleNamespace(app=SimpleNamespace(state=state))
    return project_routes._create_served(request, owner, human_id)


def test_only_an_owner_of_a_live_organisation_is_served_at_creation(
    make_client: ClientFactory, migrated: Engine, settings: Settings
) -> None:
    """An organisation that is deleted, or whose member rows are gone, gives nobody its owner's
    rights for the look at a new project's repository, whatever row of the member table is left."""
    owner = flow.human(make_client, migrated)
    org = make_org(owner, "oz-team", "OZ Team")
    admin = flow.human(make_client, migrated, "adm")
    add_member(migrated, org["id"], admin.id, "admin")
    assert _served(migrated, settings, "oz-team", owner.id) is True
    assert _served(migrated, settings, None, owner.id) is True  # their own namespace
    assert _served(migrated, settings, "oz-team", admin.id) is False
    # deleted, its owner's member row left in place (which a deletion never does)
    with migrated.begin() as conn:
        conn.execute(update(t.org).where(t.org.c.id == org["id"]).values(deleted_at=clock.now()))
    assert _served(migrated, settings, "oz-team", owner.id) is False


def test_an_organisation_deleted_as_the_route_deletes_it_serves_nobody(
    make_client: ClientFactory, migrated: Engine, settings: Settings
) -> None:
    owner = flow.human(make_client, migrated)
    make_org(owner, "oz-team", "OZ Team")
    assert _served(migrated, settings, "oz-team", owner.id) is True
    gone = delete_org(owner, "oz-team", "oz-team")
    assert gone.status_code in (200, 204), gone.text
    assert _served(migrated, settings, "oz-team", owner.id) is False


def test_an_owner_whose_member_row_is_gone_is_not_served(
    make_client: ClientFactory, migrated: Engine, settings: Settings
) -> None:
    owner = flow.human(make_client, migrated)
    org = make_org(owner, "oz-team", "OZ Team")
    with migrated.begin() as conn:
        conn.execute(t.org_member.delete().where(t.org_member.c.org_id == org["id"]))
    assert _served(migrated, settings, "oz-team", owner.id) is False
