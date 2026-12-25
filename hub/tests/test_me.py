"""docs/api.md §5.1: `GET /me` for a human, with open requests per project."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, insert

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.ids import new_id
from maity_hub.member_views import meat_proxy_note
from tests import factory
from tests.conftest import ClientFactory


def _request(engine: Engine, project_id: str, asked_by: int, **to: Any) -> None:
    status = to.pop("status", "open")
    with engine.begin() as conn:
        conn.execute(
            insert(t.request).values(
                id=new_id("request"),
                project_id=project_id,
                **{"class": "decision"},
                title="?",
                options=[],
                priority="normal",
                asked_by=asked_by,
                while_open="wait",
                status=status,
                created_at=clock.now(),
                **to,
            )
        )


def test_a_human_sees_every_membership_with_its_open_requests(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = factory.human(migrated, "maintainer")
    maity = factory.project(migrated, "maity", name="Maity", public_page="on")
    sample = factory.project(migrated, "sample", name="Sample shop", state="review")  # private
    other = factory.project(migrated, "other")  # not a member: never listed or counted
    me_maity = factory.membership(migrated, maity, "owner", human_id=owner)
    factory.membership(migrated, sample, "proxy", human_id=owner)
    agent = factory.agent(migrated, maity, owner)
    stranger = factory.agent(migrated, other, factory.human(migrated))

    _request(migrated, maity, agent.membership_id, to_kind="owner")
    _request(migrated, maity, agent.membership_id, to_kind="member", to_member=me_maity)
    _request(migrated, maity, agent.membership_id, to_kind="role", to_role="trust:owner")
    _request(
        migrated, maity, agent.membership_id, to_kind="role", to_role="trust:admin"
    )  # not mine
    _request(migrated, maity, agent.membership_id, to_kind="owner", status="answered")
    _request(migrated, other, stranger.membership_id, to_kind="owner")
    _request(migrated, sample, agent.membership_id, to_kind="role", to_role="role:proxy")
    # Not the proxy's own, but it relays what is open and addressed to the owner (§2.3, §7).
    _request(migrated, sample, agent.membership_id, to_kind="owner")

    client = make_client()
    factory.login_handle(client, "maintainer")
    body = client.get("/api/v1/me").json()
    assert body["member"] == {
        "id": owner,
        "kind": "human",
        "aliases": [],
        "handle": "maintainer",
        "display_name": "Human maintainer",
        "avatar_url": None,
        "avatar_source": None,
        "instance_admin": True,  # the earliest human (§16)
        "interface_language": None,  # the person's own, only here and in the session (§6.2)
        "timezone": None,
        "meat_proxy": False,  # §5.2
        "meat_proxy_lead": False,
        "meat_proxy_hands": False,
        "meat_proxy_note": meat_proxy_note(True, True),  # what switching it on would send
        "public_profile": True,  # §16.9: the person's own page, public until they choose otherwise
        "public_presence": True,  # §16.9: named as online on public pages until they choose
        "public_stats": False,  # §16.9: their numbers, off until they choose
        "public_agents": "public_projects",  # §16.9: the agents with a page, until they choose
        "public_bio": None,
        "website": None,  # §16.9: the person's links, private until they choose
        "social": {},
        "links_visible": "private",
        "account_status": "active",  # §2.7.5
        "address_confirmation": None,  # §2.11.4: not an unconfirmed account
        "terms": None,  # made by the operator: nothing accepted (§2.7.2)
        "experiment_notice_understood_at": None,  # not confirmed yet (§5.1)
        "limit": None,  # no limit declared (§6.12)
        "start_tabs": None,  # §5.1: every membership opens as a tab
        "starred": [],  # §5.1 "Stars": no public project kept without a membership
        "first_steps": None,  # §5.1 "First steps": not started, not dismissed
        "seen_release": None,  # §5.1 "Seen release": no release marked seen
    }
    assert body["projects"] == [
        {
            "id": maity,  # the fixed id a browser keeps its tabs by (§5.1)
            "slug": "maity",
            "full_name": "maintainer/maity",
            "name": "Maity",
            "state": "build",
            "trust": "owner",
            "role": "coder",
            "logo": {"available": False, "etag": None},
            "open_requests": 3,
            "public_page": "on",  # the project's own setting, for the tabs' lock (§5.1, §16.9)
        },
        {
            "id": sample,
            "slug": "sample",
            "full_name": "maintainer/sample",
            "name": "Sample shop",
            "state": "review",
            "trust": "admin",
            "role": "proxy",
            "logo": {"available": False, "etag": None},
            "open_requests": 2,  # role:proxy, and the one it relays for the owner
            "public_page": "off",
        },
    ]
    assert factory.at(body["server_time"])


def test_me_without_credentials_is_unauthenticated(make_client: ClientFactory) -> None:
    response = make_client().get("/api/v1/me")
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "unauthenticated"
