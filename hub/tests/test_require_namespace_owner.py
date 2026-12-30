"""`project_names.require_namespace_owner` (docs/api.md §6.25, §6.26): the one check of the
four routes only a project's namespace owner passes, each route's texts its own. The routes'
answers are pinned in test_namespace_owner_gates.py and test_forge_project_token.py; this pins
the helper itself: what it asks, in which order, and with which words."""

from __future__ import annotations

from functools import partial
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import access, project_names
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.errors import ApiError
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_orgs import add_member, make_org

HUMANS = "humans text"
OTHERS = "others text"


def project_id(engine: Engine, slug: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == slug)
        ).scalar_one()
    return found


@pytest.fixture
def people(make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """`maintainer/maity` of `owner`, `anna` a second owner of it; `oz-team/shop` of the
    organisation `oz-team`, of which `owner` and `second` are owners and `adm` an admin, and
    `plain` a project owner with no role in the organisation."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    org = make_org(owner, "oz-team", "OZ Team")
    made = owner.post(
        "/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team", "public_page": "off"}
    )
    assert made.status_code == 201, made.text
    found: dict[str, Any] = {"owner": owner.id, "org": org["id"]}
    for handle, slug in (("anna", "maity"), ("second", "shop"), ("adm", "shop"), ("plain", "shop")):
        who = flow.human(make_client, migrated, handle)
        factory.membership(migrated, project_id(migrated, slug), "owner", human_id=who.id)
        found[handle] = who.id
    add_member(migrated, org["id"], found["second"], "owner")
    add_member(migrated, org["id"], found["adm"], "admin")
    return found


def mine(conn: Any, human_id: str, slug: str, kind: str = "human") -> access.Membership:
    """The membership of `human_id` in `maintainer/<slug>` or `oz-team/<slug>`, as `kind`
    calls: an agent kind on a human's own row shows what the kind alone decides."""
    name = f"maintainer/{slug}" if slug == "maity" else f"oz-team/{slug}"
    found = access.membership(conn, Caller(kind="human", via="cookie", human_id=human_id), name)
    if kind == "human":
        return found
    return access.Membership(found.project, found.row, kind)


def refused(call: Any) -> tuple[int, str, str, dict[str, Any]]:
    with pytest.raises(ApiError) as raised:
        call()
    error = raised.value
    return error.status, error.code, error.message, error.details


def ask(conn: Any, who: access.Membership, humans: str | None = HUMANS) -> None:
    project_names.require_namespace_owner(conn, who, humans=humans, others=OTHERS)


def test_the_namespace_owner_and_an_owner_of_the_organisation_pass(
    people: dict[str, Any], migrated: Engine
) -> None:
    with migrated.begin() as conn:
        # passing is raising nothing
        for human_id, slug in ((people["owner"], "maity"), (people["owner"], "shop")):
            ask(conn, mine(conn, human_id, slug))
        ask(conn, mine(conn, people["second"], "shop"))


def test_an_agent_is_humans_only_first_with_the_routes_text(
    people: dict[str, Any], migrated: Engine
) -> None:
    """Before anything else: an agent's call on the namespace owner's own row, or an
    organisation owner's, is still `humans_only`, in the words the route passes."""
    expected = (403, "forbidden", HUMANS, {"reason": "humans_only"})
    with migrated.begin() as conn:
        for human_id, slug in ((people["owner"], "maity"), (people["second"], "shop")):
            assert refused(partial(ask, conn, mine(conn, human_id, slug, "agent"))) == expected
        # nor does an agent pass as a non-owner: still the agent's refusal, not the owner's
        assert refused(lambda: ask(conn, mine(conn, people["anna"], "maity", "agent"))) == expected


def test_without_a_humans_text_the_kind_is_not_asked(
    people: dict[str, Any], migrated: Engine
) -> None:
    """For a route that admits humans only already (`HumanCaller`): nothing is asked of the
    kind, and the owner's checks decide alone."""
    with migrated.begin() as conn:
        ask(conn, mine(conn, people["owner"], "maity", "agent"), humans=None)  # raises nothing
        assert refused(
            lambda: ask(conn, mine(conn, people["anna"], "maity", "agent"), humans=None)
        ) == (403, "forbidden", OTHERS, {})


def test_another_owner_of_a_humans_project_is_forbidden_in_the_routes_words(
    people: dict[str, Any], migrated: Engine
) -> None:
    with migrated.begin() as conn:
        assert refused(lambda: ask(conn, mine(conn, people["anna"], "maity"))) == (
            403,
            "forbidden",
            OTHERS,
            {},
        )


@pytest.mark.parametrize("who", ["adm", "plain", "dropped"])
def test_on_an_organisations_project_anyone_but_its_owner_is_org_role(
    people: dict[str, Any], migrated: Engine, who: str
) -> None:
    """An admin of the organisation, a project owner with no role in it, and an owner whose
    member row is gone: `org_role`, the same for each, whatever the route's own words."""
    human_id = people["second" if who == "dropped" else who]
    if who == "dropped":
        with migrated.begin() as conn:
            conn.execute(
                t.org_member.delete().where(
                    t.org_member.c.org_id == people["org"], t.org_member.c.human_id == human_id
                )
            )
    with migrated.begin() as conn:
        assert refused(lambda: ask(conn, mine(conn, human_id, "shop"))) == (
            403,
            "forbidden",
            "the role in the organisation does not allow this",
            {"reason": "org_role"},
        )
