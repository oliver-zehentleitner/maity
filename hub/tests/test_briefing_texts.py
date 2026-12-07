"""docs/api.md §6.28: the account's and the project's briefing texts, the layers assembled from
them, "discuss first" (§19.4), `project_texts` (§6.3) and the firewall for another owner's agent.

The resume packet carries the layers themselves (`membership.briefing`, §5.2), since the
maintainer allowed the break during the beta (req-yg92aqzf1knw).
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import account_deletion, briefing_layers, guide, rules
from maity_hub import events as hub_events
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows, same_for_3_and_30

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    return found


def events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def requests(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request)
                .where(t.request.c.filed_by == "hub", t.request.c.proposal.is_not(None))
                .order_by(t.request.c.created_at, t.request.c.id)
            )
        )


def lent(engine: Engine, make_client: ClientFactory, friend: flow.Human) -> flow.Agent:
    """An agent of `friend`, another owner, in the maintainer's project, able to resume."""
    made = factory.agent(engine, project_id(engine), friend.id, "coder")
    return flow.Agent(make_client(), made.value, made.credential_id, made.agent_id, made.instance)


def membership_row(engine: Engine, agent_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).one()


def layers(
    engine: Engine, agent_id: str, *, view: bool = False, restricted: bool = False
) -> list[dict[str, Any]]:
    row, project_key = membership_row(engine, agent_id), project_id(engine)
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_key)).one()
        built = briefing_layers.assemble(conn, project, row, restricted=restricted)
        found: list[dict[str, Any]] = briefing_layers.layers(conn, built, view=view)["layers"]
    return found


# --- the account's texts ------------------------------------------------------------------------


def test_a_human_writes_account_texts_with_versions_and_the_event_names_no_text(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    assert owner.get("/me/briefings").json() == {"roles": {}, "guides": {"trust": {}, "role": {}}}
    first = owner.patch(
        "/me/briefings",
        {
            "global": {"markdown": "Write to me in German."},
            "roles": {"reviewer": {"markdown": "Read context/ first."}},
            "guides": {"trust": {"admin": {"markdown": "You lead."}}},
        },
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["global"]["markdown"] == "Write to me in German."
    assert body["global"]["version"] == 1 and "by" not in body["global"]
    assert body["roles"]["reviewer"]["version"] == 1
    assert body["guides"]["trust"]["admin"]["markdown"] == "You lead."
    assert "warnings" not in body
    again = owner.patch("/me/briefings", {"global": {"markdown": "Write to me in English."}})
    assert again.json()["global"]["version"] == 2
    same = owner.patch("/me/briefings", {"global": {"markdown": "Write to me in English."}})
    assert same.json()["global"]["version"] == 2  # the same text is no change
    removed = owner.patch("/me/briefings", {"global": None})
    assert "global" not in removed.json()
    versions = owner.get("/me/briefings/versions", params={"text": "global"}).json()["items"]
    assert [(v["version"], v["markdown"]) for v in versions] == [
        (3, None),
        (2, "Write to me in English."),
        (1, "Write to me in German."),
    ]
    changed = events(migrated, "briefing_changed")
    assert [(e.payload["text"], e.payload["version"]) for e in changed] == [
        ("global", 1),
        ("guides.trust.admin", 1),
        ("roles.reviewer", 1),
        ("global", 2),
        ("global", 3),
    ]
    assert changed[0].payload == {"scope": "account", "text": "global", "version": 1}
    assert changed[0].audience == ["all"]
    assert changed[0].project_id == project_id(migrated)


def test_account_texts_refuse_unknown_keys_long_texts_and_an_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    refused = owner.patch(
        "/me/briefings",
        {
            "project": {"markdown": "x"},
            "roles": {"translator": {"markdown": "x"}},
            "guides": {"trust": {"owner": {"markdown": "x"}}, "role": {"coder": "x"}},
        },
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {
        "project": "unknown",
        "roles.translator": "unknown",
        "guides.trust.owner": "unknown",
        "guides.role.coder": "format",
    }
    long = owner.patch(
        "/me/briefings",
        {
            "guides": {"role": {"coder": {"markdown": "x" * 2049}}},
            "global": {"markdown": "y" * 8193},
        },
    )
    assert long.json()["error"]["details"]["fields"] == {
        "guides.role.coder": "too_long",
        "global": "too_long",
    }
    fits = owner.patch("/me/briefings", {"guides": {"role": {"coder": {"markdown": "x" * 2048}}}})
    assert fits.status_code == 200, fits.text
    assert owner.get("/me/briefings/versions", params={"text": "roles.nope"}).status_code == 400
    agent = flow.agent(make_client, owner)
    for answer in (agent.get("/me/briefings"), agent.patch("/me/briefings", {"global": None})):
        assert answer.status_code == 403
        assert answer.json()["error"]["details"]["reason"] == "humans_only"


def test_the_red_team_guide_is_changed_with_a_warning(owner: flow.Human) -> None:
    set_ = owner.patch(
        "/me/briefings", {"guides": {"role": {"red-team": {"markdown": "Staging."}}}}
    )
    assert set_.status_code == 200, set_.text
    assert set_.json()["warnings"] == [{"path": "guides.role.red-team", "code": "red_team_guard"}]
    removed = owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"red-team": None}}})
    assert "warnings" not in removed.json()  # no project text was set: nothing changed
    project = owner.patch(
        f"{PROJECT}/briefings", {"guides": {"role": {"red-team": {"markdown": "Only test."}}}}
    )
    assert project.json()["warnings"][0]["code"] == "red_team_guard"


# --- the project's texts ------------------------------------------------------------------------


def test_project_texts_are_for_members_with_project_admin_and_roles_are_humans_only(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, "other")
    assert other.get(f"{PROJECT}/briefings").status_code == 404  # no member
    factory.membership(migrated, project_id(migrated), "coder", human_id=other.id)
    assert other.get(f"{PROJECT}/briefings").status_code == 200
    refused = other.patch(f"{PROJECT}/briefings", {"project": {"markdown": "x"}})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["scope"] == "project:admin"
    admin = flow.agent(make_client, owner, trust="admin", role="coder")
    own = admin.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Report to @lead."}})
    assert own.status_code == 200, own.text
    assert own.json()["project"]["by"]["kind"] == "agent"
    roles = admin.patch(f"{PROJECT}/briefings", {"roles": {"coder": {"markdown": "x"}}})
    assert roles.status_code == 403
    assert roles.json()["error"]["details"]["reason"] == "humans_only"
    coder = flow.agent(make_client, owner, role="coder")
    assert coder.patch(f"{PROJECT}/briefings", {"project": None}).status_code == 403
    assert coder.get(f"{PROJECT}/briefings").json()["project"]["markdown"] == "Report to @lead."


def test_a_project_role_takes_texts_and_the_versions_carry_their_writer(
    owner: flow.Human,
) -> None:
    assert (
        flow.put_roles(
            owner, PROJECT, [{"name": "translator", "base": "writer", "description": ""}]
        ).status_code
        == 200
    )
    written = owner.patch(
        f"{PROJECT}/briefings",
        {
            "roles": {"translator": {"markdown": "Translate the docs."}},
            "guides": {"role": {"translator": {"markdown": "You translate."}}},
        },
    )
    assert written.status_code == 200, written.text
    assert written.json()["guides"]["role"]["translator"]["by"]["handle"] == "maintainer"
    versions = owner.get(f"{PROJECT}/briefings/versions", params={"text": "roles.translator"})
    assert versions.json()["items"][0]["by"]["handle"] == "maintainer"
    roles = owner.get(f"{PROJECT}/roles").json()
    assert roles["custom"][0]["guide"] == "You translate."
    assert roles["custom"][0]["guide_by"] == "maintainer"


def test_the_project_text_no_longer_touches_the_onboarding_setting(
    owner: flow.Human, migrated: Engine
) -> None:
    """§6.1, §6.28: the project's briefing is its `project` text alone; the setting keeps its
    check-in and its version, and refuses a briefing as `moved`."""
    before = owner.get(PROJECT).json()["settings"]["onboarding"]
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Start with the README."}})
    assert owner.get(PROJECT).json()["settings"]["onboarding"] == before
    assert not [e for e in events(migrated, "project_updated")]
    set_ = owner.patch(
        PROJECT,
        {
            "settings": {
                "onboarding": {"briefing": "Read AGENTS.md.", "check_in_with": "coordinator"}
            }
        },
    )
    assert set_.status_code == 400, set_.text
    text = owner.get(f"{PROJECT}/briefings").json()["project"]
    assert (text["markdown"], text["version"]) == ("Start with the README.", 1)
    kinds = [e.payload.get("text") for e in events(migrated, "briefing_changed")]
    assert kinds == ["project"]


# --- the layers -----------------------------------------------------------------------------


def test_the_guide_comes_from_the_project_then_the_account_then_the_hub(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="reviewer")

    def role_guide() -> dict[str, Any]:
        found = flow.layer(agent.resume().json()["membership"], "guide_role")
        assert found is not None
        return found

    first = agent.resume().json()["membership"]
    assert flow.text_of(first, "guide_trust") == guide.TRUST["member"]
    assert role_guide() == {
        "layer": "guide_role",
        "scope": "hub",
        "markdown": guide.ROLE["reviewer"],
        "by": {"kind": "hub"},
        "version": None,
        "updated_at": None,
    }
    owner.patch("/me/briefings", {"guides": {"role": {"reviewer": {"markdown": "Mine."}}}})
    mine = role_guide()
    assert (mine["markdown"], mine["scope"], mine["version"]) == ("Mine.", "account", 1)
    assert mine["by"] == {"kind": "human", "id": owner.id, "handle": "maintainer"}
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"reviewer": {"markdown": "Here."}}}})
    assert (role_guide()["markdown"], role_guide()["scope"]) == ("Here.", "project")
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"reviewer": None}}})
    owner.patch("/me/briefings", {"guides": {"role": {"reviewer": None}}})
    assert role_guide()["markdown"] == guide.ROLE["reviewer"]


def test_the_layers_come_in_their_order_with_writer_and_version(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="coder", briefing="You build the hub.")
    owner.patch(
        "/me/briefings", {"global": {"markdown": "G"}, "roles": {"coder": {"markdown": "R"}}}
    )
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "P"}})
    found = layers(migrated, agent.id)
    assert [(x["layer"], x["scope"]) for x in found] == [
        ("guide_trust", "hub"),
        ("guide_role", "hub"),
        ("owner_global", "account"),
        ("role", "account"),
        ("project", "project"),
        ("agent", "membership"),
    ]
    assert found[0]["by"] == {"kind": "hub"} and found[0]["version"] is None
    assert found[2]["by"]["handle"] == "maintainer" and found[2]["version"] == 1
    # The packet carries the same layers, from the same function (§5.2).
    packet = agent.resume().json()["membership"]
    assert packet["briefing"] == {"notice": briefing_layers.NOTICE, "layers": found}
    assert {"guide", "briefing_source", "briefing_by", "briefing_version"}.isdisjoint(packet)
    own = flow.layer(packet, "agent")
    assert own is not None and own["markdown"] == "You build the hub."
    assert own["by"]["kind"] == "human" and own["version"] == 1


def test_the_packet_carries_the_project_text_beside_an_own_briefing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "How work runs here."}})
    shown = flow.layer(agent.resume().json()["membership"], "project")
    assert shown is not None
    assert (shown["markdown"], shown["scope"], shown["version"]) == (
        "How work runs here.",
        "project",
        1,
    )
    assert shown["by"]["handle"] == "maintainer"


def test_a_project_role_without_its_own_guide_gets_its_bases(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.put_roles(owner, PROJECT, [{"name": "translator", "base": "writer", "description": ""}])
    agent = flow.agent(make_client, owner, trust="member", role="translator")
    assert flow.text_of(agent.resume().json()["membership"], "guide_role") == guide.ROLE["writer"]


def test_another_owners_agent_gets_its_own_owners_global_first(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch("/me/briefings", {"global": {"markdown": "Friend's way."}})
    owner.patch("/me/briefings", {"global": {"markdown": "Maintainer's way."}})
    found = [(x["layer"], x["markdown"]) for x in layers(migrated, theirs.id)]
    assert ("own_owner_global", "Friend's way.") in found
    assert found.index(("own_owner_global", "Friend's way.")) < found.index(
        ("owner_global", "Maintainer's way.")
    )
    mine = flow.agent(make_client, owner)
    assert "own_owner_global" not in [x["layer"] for x in layers(migrated, mine.id)]


# --- discuss first ----------------------------------------------------------------------------


def test_discuss_first_is_a_preference_with_an_override_per_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    assert owner.get("/me/preferences").json()["discuss_first"] is False
    assert agent.resume().json()["membership"]["discuss_first"] == {
        "on": False,
        "source": "preference",
    }
    on = owner.patch("/me/preferences", {"discuss_first": True})
    assert on.status_code == 200, on.text
    assert on.json()["discuss_first"] is True
    assert events(migrated, "preferences_changed")[-1].payload == {
        "human_id": owner.id,
        "discuss_first": True,
    }
    assert agent.resume().json()["membership"]["discuss_first"] == {
        "on": True,
        "source": "preference",
    }
    sentence = [x for x in layers(migrated, agent.id) if x["layer"] == "agent"]
    assert sentence[0]["scope"] == "hub" and "discuss it with maintainer" in sentence[0]["markdown"]
    member = f"{PROJECT}/members/{agent.id}"
    off = owner.patch(member, {"discuss_first": False})
    assert off.status_code == 200, off.text
    assert off.json()["discuss_first"] is False
    assert agent.resume().json()["membership"]["discuss_first"] == {
        "on": False,
        "source": "membership",
    }
    assert owner.patch(member, {"discuss_first": None}).json()["discuss_first"] is None
    assert agent.resume().json()["membership"]["discuss_first"]["source"] == "preference"
    refused = agent.patch(member, {"discuss_first": True})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"
    mixed = owner.patch(member, {"discuss_first": True, "areas": ["/"]})
    assert mixed.json()["error"]["details"]["fields"] == {"discuss_first": "alone"}
    assert agent.patch("/me/preferences", {"discuss_first": True}).status_code == 403


def test_only_the_agents_owner_sets_its_discuss_first(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    refused = owner.patch(f"{PROJECT}/members/{theirs.id}", {"discuss_first": True})
    assert refused.status_code == 403
    allowed = friend.patch(f"{PROJECT}/members/{theirs.id}", {"discuss_first": True})
    assert allowed.status_code == 204, allowed.text  # its owner is no member: no body


# --- project_texts and the firewall -------------------------------------------------------------


def test_project_texts_is_the_owners_setting(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    path = f"/agents/{agent.id}"
    assert owner.get(path).json()["project_texts"] == "consent_at_join"
    assert owner.patch(path, {"project_texts": "consent_per_change"}).json()["project_texts"] == (
        "consent_per_change"
    )
    wrong = owner.patch(path, {"project_texts": "never"})
    assert wrong.json()["error"]["details"]["fields"] == {"project_texts": "unknown"}


def test_a_change_reaches_another_owners_agent_at_once_with_a_notice(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    mine = flow.agent(make_client, owner)
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "First."}})
    assert flow.text_of(theirs.resume().json()["membership"], "project") == "First."
    filed = requests(migrated)
    assert len(filed) == 1  # for the friend's agent only, never the owner's own
    notice = filed[0]
    assert getattr(notice, "class") == "info" and notice.to_human == friend.id
    assert notice.title == "maintainer/maity changed the project briefing of " + theirs_handle(
        migrated, theirs.id
    )
    assert "First." in notice.summary and "(no text)" in notice.summary
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Second."}})
    filed = requests(migrated)
    assert len(filed) == 1  # the open notice is updated, not a second one filed
    assert "Second." in filed[0].summary and "(no text)" in filed[0].summary
    assert flow.text_of(mine.resume().json()["membership"], "project") == "Second."


def theirs_handle(engine: Engine, agent_id: str) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent_id)
        ).scalar_one()
    return found


def test_under_consent_per_change_the_agent_keeps_its_text_until_the_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Old."}})
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "New."}})
    held = [x for x in layers(migrated, theirs.id) if x["layer"] == "project"][0]
    assert (held["markdown"], held["version"], held["pending_version"]) == ("Old.", 1, 2)
    assert flow.layer(theirs.resume().json()["membership"], "project") == held
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"]
    assert len(consent) == 1 and consent[0].to_human == friend.id
    no = friend.post(f"/requests/{consent[0].id}/answer", {"reply_id": "no"})
    assert no.status_code == 200, no.text
    assert flow.text_of(theirs.resume().json()["membership"], "project") == "Old."
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Newer."}})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Newest."}})
    consents = [r for r in requests(migrated) if getattr(r, "class") == "consent"]
    assert [r.status for r in consents] == ["answered", "withdrawn", "open"]
    assert consents[1].withdraw_reason == "superseded"
    go = friend.post(f"/requests/{consents[2].id}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert flow.text_of(theirs.resume().json()["membership"], "project") == "Newest."
    assert (
        "pending_version"
        not in [x for x in layers(migrated, theirs.id) if x["layer"] == "project"][0]
    )


def test_a_first_text_waits_out_of_the_packet_and_the_view_shows_it_empty(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"roles": {"coder": {"markdown": "Code well."}}})
    assert "role" not in [x["layer"] for x in layers(migrated, theirs.id)]
    shown = [x for x in layers(migrated, theirs.id, view=True) if x["layer"] == "role"]
    assert shown == [
        {
            "layer": "role",
            "scope": None,
            "markdown": None,
            "by": None,
            "version": None,
            "updated_at": None,
            "pending_version": 1,
        }
    ]
    # The view route shows it so too, to the agent's owner (§19.3.1).
    view = friend.get(f"{PROJECT}/members/{theirs.id}/briefing").json()["membership"]
    assert [x for x in view["briefing"]["layers"] if x["layer"] == "role"] == shown


def test_after_a_no_to_a_first_text_the_view_shows_it_empty_with_nothing_pending(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """tsk-8c5wapccrmyw: after the owner's `no` to a layer's first text nothing waits, so the
    view's empty item carries no `pending_version` (§5.2); while the consent is open it does."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"roles": {"coder": {"markdown": "Code well."}}})

    def role_item() -> list[dict[str, Any]]:
        view = friend.get(f"{PROJECT}/members/{theirs.id}/briefing").json()["membership"]
        return [x for x in view["briefing"]["layers"] if x["layer"] == "role"]

    assert role_item()[0]["pending_version"] == 1  # open: the version waits
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"][0]
    friend.post(f"/requests/{consent.id}/answer", {"reply_id": "no"})
    assert role_item() == [
        {
            "layer": "role",
            "scope": None,
            "markdown": None,
            "by": None,
            "version": None,
            "updated_at": None,
        }
    ]
    assert "role" not in [
        x["layer"] for x in theirs.resume().json()["membership"]["briefing"]["layers"]
    ]


def test_the_view_shows_another_owners_global_text_only_to_that_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§19.3.1: `own_owner_global` carries its `markdown` only for the agent's owner; a project
    admin who is not that owner reads its outline."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch("/me/briefings", {"global": {"markdown": "Friend's own way."}})
    owner.patch("/me/briefings", {"global": {"markdown": "Maintainer's way."}})

    def own_global(reader: flow.Human) -> dict[str, Any]:
        view = reader.get(f"{PROJECT}/members/{theirs.id}/briefing")
        assert view.status_code == 200, view.text
        found = [x for x in view.json()["membership"]["briefing"]["layers"]]
        return {x["layer"]: x for x in found}

    mine = own_global(friend)
    assert mine["own_owner_global"]["markdown"] == "Friend's own way."
    admin = own_global(owner)
    assert "markdown" not in admin["own_owner_global"]
    assert admin["own_owner_global"]["version"] == 1
    assert admin["own_owner_global"]["by"]["handle"] == "friend"
    assert admin["owner_global"]["markdown"] == "Maintainer's way."  # one the admin reads anyway


def test_an_account_text_of_the_project_owner_reaches_the_firewall_too(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent(migrated, make_client, friend)
    owner.patch("/me/briefings", {"guides": {"trust": {"member": {"markdown": "Be kind."}}}})
    filed = requests(migrated)
    assert len(filed) == 1 and "trust guide briefing" in filed[0].title
    assert guide.TRUST["member"].split(".")[0] in filed[0].summary  # the hub's default before
    friend.patch("/me/briefings", {"global": {"markdown": "Only mine."}})
    assert len(requests(migrated)) == 1  # the agent's own owner's text files nothing


# --- the backfill's fallbacks ----------------------------------------------------------------


def test_an_onboarding_briefing_without_a_text_is_still_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A setting an older pod wrote beside the texts (a rolling deploy) still reaches the agent."""
    agent = flow.agent(make_client, owner)
    project_key = project_id(migrated)
    with migrated.begin() as conn:
        row = conn.execute(select(t.project).where(t.project.c.id == project_key)).one()
        settings = {
            **(row.settings or {}),
            "onboarding": {
                "briefing": "From the setting.",
                "check_in_with": "coordinator",
                "version": 4,
                "by": {"id": owner.id, "handle": "maintainer", "kind": "human"},
            },
        }
        conn.execute(update(t.project).where(t.project.c.id == row.id).values(settings=settings))
    shown = flow.layer(agent.resume().json()["membership"], "project")
    assert shown is not None
    assert (shown["markdown"], shown["scope"], shown["version"]) == (
        "From the setting.",
        "project",
        4,
    )
    assert shown["by"]["id"] == owner.id
    # The setting shows no briefing (§6.1), though the agent still gets it.
    assert "briefing" not in owner.get(PROJECT).json()["settings"]["onboarding"]


# --- the review of #2448 --------------------------------------------------------------------


def write_setting(engine: Engine, briefing: str) -> None:
    """The onboarding briefing as an older pod writes it, beside the texts."""
    project_key = project_id(engine)
    with engine.begin() as conn:
        row = conn.execute(select(t.project).where(t.project.c.id == project_key)).one()
        settings = {
            **(row.settings or {}),
            "onboarding": {"briefing": briefing, "check_in_with": "coordinator", "version": 2},
        }
        conn.execute(update(t.project).where(t.project.c.id == row.id).values(settings=settings))


def test_a_first_project_briefing_waits_for_the_go_in_the_packet(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A) 1: the agent had no project text, and its packet carries none until its owner's go."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    assert flow.project_text(owner, "First.").status_code == 200
    assert flow.layer(theirs.resume().json()["membership"], "project") is None
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"]
    assert len(consent) == 1
    friend.post(f"/requests/{consent[0].id}/answer", {"reply_id": "go"})
    assert flow.text_of(theirs.resume().json()["membership"], "project") == "First."


def test_a_setting_an_older_pod_wrote_is_the_text_a_hold_keeps(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A) 1: with no `project` text yet, the setting's briefing is made a stored version before
    the change, so the agent keeps it, with the newer version waiting in its packet."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    write_setting(migrated, "From the old pod.")
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Through the texts."}})
    held = flow.layer(theirs.resume().json()["membership"], "project")
    assert held is not None
    assert (held["markdown"], held["version"], held["pending_version"]) == (
        "From the old pod.",
        2,
        3,
    )
    assert [x for x in layers(migrated, theirs.id) if x["layer"] == "project"][0] == held


def test_a_held_role_guide_still_ends_with_the_fixed_sentences(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A) 2: the restricted-text sentence ends the guide the agent keeps, not only the new one."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"coder": {"markdown": "Newer."}}}})
    held = [x for x in layers(migrated, theirs.id, restricted=True) if x["layer"] == "guide_role"]
    assert held[0]["markdown"] == f"{guide.ROLE['coder']} {rules.RESTRICTED}"
    assert held[0]["pending_version"] == 1


def test_after_a_no_and_a_switch_the_next_change_applies(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A) 3: a `no` keeps the old text until the next change; under `consent_at_join` that change
    applies at once and ends the hold. After the `no` nothing is pending."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Old."}})
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "New."}})
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"][0]
    friend.post(f"/requests/{consent.id}/answer", {"reply_id": "no"})
    held = [x for x in layers(migrated, theirs.id) if x["layer"] == "project"][0]
    assert held["markdown"] == "Old." and "pending_version" not in held
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_at_join"})
    kept = flow.layer(theirs.resume().json()["membership"], "project")
    assert kept is not None and kept["markdown"] == "Old."  # until the next change
    assert "pending_version" not in kept  # after the `no` nothing waits, in the packet too
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Newest."}})
    assert flow.text_of(theirs.resume().json()["membership"], "project") == "Newest."
    with migrated.connect() as conn:
        assert conn.execute(select(t.briefing_hold)).all() == []


def test_removal_and_a_role_change_end_the_holds_and_their_requests(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A) 4: a removed member's holds go and its open requests are withdrawn; a role change
    drops the holds of the layers that follow the role."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    other = lent(migrated, make_client, friend)
    for agent in (theirs, other):
        friend.patch(f"/agents/{agent.id}", {"project_texts": "consent_per_change"})
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"coder": {"markdown": "Code."}}}})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Here."}})

    def holds(agent: flow.Agent) -> set[str]:
        row = membership_row(migrated, agent.id)
        with migrated.connect() as conn:
            return set(
                conn.execute(
                    select(t.briefing_hold.c.layer).where(t.briefing_hold.c.membership_id == row.id)
                ).scalars()
            )

    assert holds(theirs) == holds(other) == {"guide_role", "project"}
    moved = owner.patch(f"{PROJECT}/members/{other.id}", {"role": "reviewer"})
    assert moved.status_code == 202, moved.text  # another owner's agent: its owner's go
    friend.post(f"/requests/{moved.json()['id']}/answer", {"reply_id": "go"})
    assert holds(other) == {"project"}
    removed_row = membership_row(migrated, theirs.id)
    gone = owner.delete(f"{PROJECT}/members/{theirs.id}")
    assert gone.status_code in (200, 204), gone.text
    with migrated.connect() as conn:
        left = conn.execute(
            select(t.request.c.status).where(
                t.request.c.asked_by == removed_row.id, t.request.c.filed_by == "hub"
            )
        ).scalars()
        assert set(left) == {"withdrawn"}
        assert (
            conn.execute(
                select(t.briefing_hold).where(t.briefing_hold.c.membership_id == removed_row.id)
            ).all()
            == []
        )


def test_an_outside_agents_owner_reads_no_project_text_in_the_view_or_a_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """C): the view applies the packet's rule for an agent from outside, and a request to its
    owner names the versions, never the texts."""
    stranger = flow.human(make_client, migrated, "stranger")
    made = factory.agent(migrated, project_id(migrated), stranger.id, "coder", trust="outside")
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Members only."}})
    stranger.patch("/me/briefings", {"global": {"markdown": "The stranger's way."}})
    view = stranger.get(f"{PROJECT}/members/{made.agent_id}/briefing")
    assert view.status_code == 200, view.text
    shown = view.json()["membership"]
    # Its guides, its own owner's text, nothing of the project's briefings (§2.3, §6.28).
    assert [i["layer"] for i in shown["briefing"]["layers"]] == ["guide_role", "own_owner_global"]
    assert "Members only." not in str(shown)
    assert flow.text_of(shown, "own_owner_global") == "The stranger's way."  # the owner reads it
    packet = flow.Agent(make_client(), made.value, made.credential_id, made.agent_id, made.instance)
    assert packet.resume().json()["membership"]["briefing"] == shown["briefing"]
    notice = [r for r in requests(migrated) if r.to_human == stranger.id]
    assert len(notice) == 1
    assert "Members only." not in notice[0].summary
    assert "version 1" in notice[0].summary
    assert notice[0].proposal["after"]["markdown"] is None
    owner.patch("/me/briefings", {"global": {"markdown": "The owner's way."}})
    later = packet.resume().json()["membership"]["briefing"]
    assert "The owner's way." not in str(later) and "owner_global" not in [
        i["layer"] for i in later["layers"]
    ]


def test_a_text_takes_no_hidden_character(owner: flow.Human) -> None:
    """D): §1.7.1, as the preferences: a NUL, a bidi control or a tag character is refused.
    Each written by its code point, so this file holds none of them (tools/invisible_unicode)."""
    hidden = (0x0, 0x202E, 0xE0041, 0x200B)  # NUL, right-to-left override, tag A, zero width
    for bad in [f"a{chr(point)}b" for point in hidden]:
        refused = owner.patch("/me/briefings", {"global": {"markdown": bad}})
        assert refused.status_code == 400, bad
        assert refused.json()["error"]["details"]["fields"] == {"global": "control_character"}
    fine = owner.patch("/me/briefings", {"global": {"markdown": "Lines\n\tand tabs."}})
    assert fine.status_code == 200, fine.text


def test_a_cut_summary_says_so_and_the_request_carries_the_whole_text(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """D): past the summary's cap, the cut is marked and `briefing_change` holds the whole text,
    for the request's addressee to read before a go."""
    friend = flow.human(make_client, migrated, "friend")
    theirs = lent(migrated, make_client, friend)
    friend.patch(f"/agents/{theirs.id}", {"project_texts": "consent_per_change"})
    long = "\n".join(f"line {i} " + "x" * 90 for i in range(150)) + "\nTHE TAIL"
    assert len(long) <= 16384
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": long}})
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"][0]
    assert "THE TAIL" not in consent.summary and "cut here" in consent.summary
    shown = friend.get(f"/requests/{consent.id}")
    assert shown.status_code == 200, shown.text
    assert shown.json()["briefing_change"]["after"]["markdown"] == long


def test_deleting_an_account_removes_its_texts_and_keeps_the_projects(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """E): the account's own texts and versions go with it and its switch is reset; a
    project's text it wrote stays the project's. The export holds the account's texts."""
    writer = flow.human(make_client, migrated, "writer")
    factory.membership(migrated, project_id(migrated), "admin", human_id=writer.id)
    writer.patch("/me/briefings", {"global": {"markdown": "Mine."}})
    writer.patch("/me/preferences", {"discuss_first": True})
    writer.patch(f"{PROJECT}/briefings", {"project": {"markdown": "The project's."}})
    exported = writer.get("/me/export").json()
    assert exported["briefing_versions"] == [
        {
            "text": "global",
            "version": 1,
            "markdown": "Mine.",
            "at": exported["briefing_versions"][0]["at"],
        }
    ]
    assert exported["account"]["discuss_first"] is True
    settings = owner.client.app.state.settings  # type: ignore[attr-defined]
    with hub_events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, settings, writer.id)
    with migrated.connect() as conn:
        rows = conn.execute(select(t.briefing_text.c.scope, t.briefing_text.c.scope_id)).all()
        versions = conn.execute(
            select(t.briefing_text_version.c.scope).where(
                t.briefing_text_version.c.scope_id == writer.id
            )
        ).all()
        switch = conn.execute(
            select(t.human.c.discuss_first).where(t.human.c.id == writer.id)
        ).scalar_one()
    assert ("account", writer.id) not in [tuple(r) for r in rows]
    assert ("project", project_id(migrated)) in [tuple(r) for r in rows]
    assert versions == [] and switch is False


def test_a_project_role_named_like_a_built_in_one_keeps_its_own_guide(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """F): a project role that kept the name `marketing` reads its stored guide; the built-in
    role's members read the project's text for `guides.role.marketing`, which is theirs."""
    project_key = project_id(migrated)
    kept = {"name": "marketing", "base": "writer", "description": "", "guide": "Kept.",
            "guide_by": "maintainer"}  # fmt: skip
    with migrated.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == project_key).values(roles=[kept]))
    builtin = flow.agent(make_client, owner, trust="member", role="marketing")
    custom = factory.agent(migrated, project_key, owner.id, "marketing", trust="member")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == custom.membership_id)
            .values(role_base="writer")
        )
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"marketing": {"markdown": "Built."}}}})
    mine = {x["layer"]: x["markdown"] for x in layers(migrated, builtin.id)}
    theirs = {x["layer"]: x["markdown"] for x in layers(migrated, custom.agent_id)}
    assert mine["guide_role"] == "Built."
    assert theirs["guide_role"] == "Kept."


@flat_rows("/me/briefings/versions")
def test_the_account_text_versions_cost_the_same_for_3_and_for_30(
    owner: flow.Human, migrated: Engine
) -> None:
    count = [0]

    def grow(n: int) -> None:
        for _ in range(n):
            count[0] += 1
            written = owner.patch("/me/briefings", {"global": {"markdown": f"v{count[0]}"}})
            assert written.status_code == 200, written.text

    same_for_3_and_30(
        migrated,
        "/me/briefings/versions",
        lambda: owner.get("/me/briefings/versions", params={"text": "global", "limit": 200}),
        grow,
    )


@flat_rows("/projects/{}/{}/briefings/versions")
def test_the_project_text_versions_cost_the_same_for_3_and_for_30(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, "other")
    factory.membership(migrated, project_id(migrated), "admin", human_id=other.id)
    count = [0]

    def grow(n: int) -> None:
        for _ in range(n):  # two writers, so the writers' lookup is part of what is measured
            count[0] += 1
            who = owner if count[0] % 2 else other
            written = who.patch(f"{PROJECT}/briefings", {"project": {"markdown": f"v{count[0]}"}})
            assert written.status_code == 200, written.text

    same_for_3_and_30(
        migrated,
        "/projects/{}/{}/briefings/versions",
        lambda: owner.get(
            f"{PROJECT}/briefings/versions", params={"text": "project", "limit": 200}
        ),
        grow,
    )


# --- the second review round of #2448 ------------------------------------------------------


def test_the_project_text_is_plain_and_the_setting_takes_none(owner: flow.Human) -> None:
    """1): the project text refuses a hidden character; the onboarding setting takes no briefing
    at all since the layers (§6.1: `moved`). Built from code points, so this file holds none."""
    for point in (0x0, 0x202E, 0xE0041, 0x200B):
        bad = f"a{chr(point)}b"
        through_setting = owner.patch(
            PROJECT,
            {"settings": {"onboarding": {"briefing": bad, "check_in_with": "coordinator"}}},
        )
        assert through_setting.status_code == 400, hex(point)
        assert through_setting.json()["error"]["details"]["fields"] == {
            "settings.onboarding.briefing": "moved"
        }
        through_texts = owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": bad}})
        assert through_texts.status_code == 400, hex(point)
        assert through_texts.json()["error"]["details"]["fields"] == {
            "project": "control_character"
        }
    assert owner.get(f"{PROJECT}/briefings").json().get("project") is None  # nothing stored
    assert "briefing" not in (owner.get(PROJECT).json()["settings"].get("onboarding") or {})


def test_the_owners_rows_are_locked_in_one_order_before_any_write(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2): the firewall's rows come by owner, and each route locks every human row it will
    touch, sorted, after the projects' and before it writes."""
    from maity_hub import briefing_firewall

    friends = [flow.human(make_client, migrated, handle) for handle in ("zed", "amy")]
    for friend in friends:
        lent(migrated, make_client, friend)
        lent(migrated, make_client, friend)
    project_key = project_id(migrated)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_key)).one()
        _, rows, agents = briefing_firewall._foreign_rows(conn, project)
    keys = [(agents[r.agent_id].owner_id, r.id) for r in rows]
    assert keys == sorted(keys) and len(keys) == 4
    locked: list[list[str]] = []
    real = briefing_firewall.lock_humans

    def spy(conn: Any, human_ids: Any) -> list[str]:
        done = real(conn, human_ids)
        locked.append(done)
        return done

    monkeypatch.setattr(briefing_firewall, "lock_humans", spy)
    owner.patch("/me/briefings", {"global": {"markdown": "Mine."}})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Ours."}})
    expected = sorted(f.id for f in friends)
    assert locked == [sorted([owner.id, *expected]), expected]
