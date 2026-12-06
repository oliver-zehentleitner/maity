"""docs/api.md §6.28: the account's and the project's briefing texts, the layers assembled from
them, "discuss first" (§19.4), `project_texts` (§6.3) and the firewall for another owner's agent.

The resume packet keeps its shape of before the layers until the transition is decided
(req-yg92aqzf1knw): `membership.guide` and the one-text `membership.briefing` come from the same
assembly, `briefing_layers.legacy`.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import briefing_layers, guide
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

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


def layers(engine: Engine, agent_id: str, *, view: bool = False) -> list[dict[str, Any]]:
    row, project_key = membership_row(engine, agent_id), project_id(engine)
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_key)).one()
        built = briefing_layers.assemble(conn, project, row)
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


def test_the_project_text_and_the_onboarding_briefing_stay_one_text(
    owner: flow.Human, migrated: Engine
) -> None:
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Start with the README."}})
    onboarding = owner.get(PROJECT).json()["settings"]["onboarding"]
    assert onboarding["briefing"] == "Start with the README."
    assert onboarding["check_in_with"] == "coordinator"  # kept
    set_ = owner.patch(
        PROJECT,
        {
            "settings": {
                "onboarding": {"briefing": "Read AGENTS.md.", "check_in_with": "coordinator"}
            }
        },
    )
    assert set_.status_code == 200, set_.text
    text = owner.get(f"{PROJECT}/briefings").json()["project"]
    assert (text["markdown"], text["version"]) == ("Read AGENTS.md.", 2)
    kinds = [e.payload.get("text") for e in events(migrated, "briefing_changed")]
    assert kinds == ["project", "project"]


# --- the layers -----------------------------------------------------------------------------


def test_the_guide_comes_from_the_project_then_the_account_then_the_hub(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="reviewer")
    first = agent.resume().json()["membership"]["guide"]
    assert first == {
        "trust": guide.TRUST["member"],
        "role": guide.ROLE["reviewer"],
        "guide_by": None,
    }
    owner.patch("/me/briefings", {"guides": {"role": {"reviewer": {"markdown": "Mine."}}}})
    assert agent.resume().json()["membership"]["guide"]["role"] == "Mine."
    assert agent.resume().json()["membership"]["guide"]["guide_by"] == "maintainer"
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"reviewer": {"markdown": "Here."}}}})
    assert agent.resume().json()["membership"]["guide"]["role"] == "Here."
    owner.patch(f"{PROJECT}/briefings", {"guides": {"role": {"reviewer": None}}})
    owner.patch("/me/briefings", {"guides": {"role": {"reviewer": None}}})
    assert agent.resume().json()["membership"]["guide"]["role"] == guide.ROLE["reviewer"]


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
    briefing = agent.resume().json()["membership"]
    assert (briefing["briefing"], briefing["briefing_source"]) == (
        "You build the hub.",
        "membership",
    )


def test_without_an_own_briefing_the_packet_carries_the_project_text(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "How work runs here."}})
    shown = agent.resume().json()["membership"]
    assert shown["briefing"] == "How work runs here."
    assert shown["briefing_source"] == "project"
    assert shown["briefing_by"]["handle"] == "maintainer"
    assert shown["briefing_version"] == 1


def test_a_project_role_without_its_own_guide_gets_its_bases(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.put_roles(owner, PROJECT, [{"name": "translator", "base": "writer", "description": ""}])
    agent = flow.agent(make_client, owner, trust="member", role="translator")
    assert agent.resume().json()["membership"]["guide"]["role"] == guide.ROLE["writer"]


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
    assert theirs.resume().json()["membership"]["briefing"] == "First."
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
    assert mine.resume().json()["membership"]["briefing"] == "Second."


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
    assert theirs.resume().json()["membership"]["briefing"] == "Old."
    held = [x for x in layers(migrated, theirs.id) if x["layer"] == "project"][0]
    assert (held["markdown"], held["version"], held["pending_version"]) == ("Old.", 1, 2)
    consent = [r for r in requests(migrated) if getattr(r, "class") == "consent"]
    assert len(consent) == 1 and consent[0].to_human == friend.id
    no = friend.post(f"/requests/{consent[0].id}/answer", {"reply_id": "no"})
    assert no.status_code == 200, no.text
    assert theirs.resume().json()["membership"]["briefing"] == "Old."
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Newer."}})
    owner.patch(f"{PROJECT}/briefings", {"project": {"markdown": "Newest."}})
    consents = [r for r in requests(migrated) if getattr(r, "class") == "consent"]
    assert [r.status for r in consents] == ["answered", "withdrawn", "open"]
    assert consents[1].withdraw_reason == "superseded"
    go = friend.post(f"/requests/{consents[2].id}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert theirs.resume().json()["membership"]["briefing"] == "Newest."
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
    shown = agent.resume().json()["membership"]
    assert (shown["briefing"], shown["briefing_source"], shown["briefing_version"]) == (
        "From the setting.",
        "project",
        4,
    )
