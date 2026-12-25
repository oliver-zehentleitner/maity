"""docs/api.md §6.1 and §6.36 (#2506), the review requirement's settings (tsk-340jwya09az9,
part 1 of the build): the seven `review_*` policy fields, who writes them, their checks, how
the two lists of outside reviewers are stored, how they are served per reader in the project
view, the resume packet, `policy_changed` and the data export, and what a role's removal does
to `review_merge_role` (the lead's rulings on the build, 2026-12-25). What the fields count is
not built here."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, handles
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
ALLOW, DENY, NAMES = "review_outside_allow", "review_outside_deny", "review_outside_names"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _set(who: Any, **policy: Any) -> Any:
    return _change(who, "review rule", **policy)


def _change(who: Any, reason: str, /, **policy: Any) -> Any:
    return who.patch(PROJECT, {"policy": policy, "reason": reason})


def _one(who: Any, name: str, value: Any) -> Any:
    """A PATCH of the one policy field `name`."""
    return who.patch(PROJECT, {"policy": {name: value}, "reason": "review rule"})


def _fields(response: Any) -> dict[str, Any]:
    assert response.status_code == 400, response.text
    fields: dict[str, Any] = response.json()["error"]["details"]["fields"]
    return fields


def _policy(who: Any) -> dict[str, Any]:
    response = who.get(PROJECT)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()["policy"]
    return found


def _member(
    make_client: ClientFactory, engine: Engine, handle: str, trust: str = "member"
) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, _project(engine), "coder", trust=trust, human_id=human.id)
    return human


def _profile(engine: Engine, owner_id: str, handle: str) -> str:
    """An agent profile of `owner_id` in no project: an outsider's agent, as a list names it."""
    agent_id = new_id("agent")
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_profile).values(
                id=agent_id,
                owner_id=owner_id,
                handle=handle,
                display_name=handle,
                created_at=clock.now(),
            )
        )
    return agent_id


def _stored(engine: Engine) -> tuple[Any, Any]:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.project.c.review_outside_allow, t.project.c.review_outside_deny)
        )
        allow, deny = row.one()
    return allow, deny


def _policy_events(who: Any) -> list[dict[str, Any]]:
    response = who.get(f"{PROJECT}/events", params={"after": 0, "limit": 200})
    assert response.status_code == 200, response.text
    return [e for e in response.json()["items"] if e["kind"] == "policy_changed"]


def _stored_events(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event.c.payload)
                .where(t.event.c.kind == "policy_changed")
                .order_by(t.event.c.seq)
            ).scalars()
        )


# --- the five fields a human with project:admin sets -----------------------------------------


def test_every_project_starts_without_a_requirement(owner: flow.Human) -> None:
    shown = _policy(owner)
    assert {k: v for k, v in shown.items() if k.startswith("review_") and k != "review_lead"} == {
        "review_approvals": 0,
        "review_distinct_vendors": 0,
        "review_outside_max": None,
        ALLOW: [],
        DENY: [],
        NAMES: {},
        "review_own_min": 0,
        "review_merge_role": None,
    }


def test_the_three_counts_take_0_to_100(owner: flow.Human) -> None:
    for name in ("review_approvals", "review_distinct_vendors", "review_own_min"):
        for wrong in (-1, 101, "2", True, 1.5, None):
            assert _fields(_set(owner, **{name: wrong})) == {name: "out_of_range"}, (name, wrong)
    done = _set(owner, review_approvals=100, review_distinct_vendors=100, review_own_min=100)
    assert done.status_code == 200, done.text
    shown = done.json()["policy"]
    assert (shown["review_approvals"], shown["review_distinct_vendors"]) == (100, 100)
    assert shown["review_own_min"] == 100


def test_a_count_above_review_approvals_is_refused_unless_the_same_patch_lowers_it(
    owner: flow.Human,
) -> None:
    assert _fields(_set(owner, review_distinct_vendors=1)) == {
        "review_distinct_vendors": "above_approvals"
    }
    assert _fields(_set(owner, review_approvals=2, review_own_min=3)) == {
        "review_own_min": "above_approvals"
    }
    done = _set(owner, review_approvals=3, review_distinct_vendors=2, review_own_min=1)
    assert done.status_code == 200, done.text
    # Lowering the total below a stored count names that count, and nothing takes effect.
    lowered = _set(owner, review_approvals=1, review_merge_role="manager")
    assert _fields(lowered) == {"review_distinct_vendors": "above_approvals"}
    assert _policy(owner)["review_approvals"] == 3
    assert _policy(owner)["review_merge_role"] is None
    both = _set(owner, review_approvals=1, review_distinct_vendors=1)
    assert both.status_code == 200, both.text
    assert both.json()["policy"]["review_own_min"] == 1


def test_review_outside_max_is_null_or_0_to_100(owner: flow.Human) -> None:
    for wrong in (-1, 101, "1", False, 0.5):
        assert _fields(_set(owner, review_outside_max=wrong)) == {
            "review_outside_max": "out_of_range"
        }
    for good in (0, 100, None):
        done = _set(owner, review_outside_max=good)
        assert done.status_code == 200, done.text
        assert done.json()["policy"]["review_outside_max"] == good


def test_review_merge_role_names_a_role_of_the_project(owner: flow.Human) -> None:
    assert flow.put_roles(owner, PROJECT, [{"name": "merger", "base": "coder"}]).status_code == 200
    for role in ("manager", "merger", None):
        done = _set(owner, review_merge_role=role)
        assert done.status_code == 200, done.text
        assert done.json()["policy"]["review_merge_role"] == role
    for wrong in ("nobody", "", 3, ["manager"]):
        assert _fields(_set(owner, review_merge_role=wrong)) == {
            "review_merge_role": "unknown_role"
        }


def test_an_admin_sets_the_five_and_no_agent_sets_any(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = _member(make_client, migrated, "admin-human", trust="admin")
    done = _set(admin, review_approvals=2, review_outside_max=1, review_merge_role="manager")
    assert done.status_code == 200, done.text
    member = _member(make_client, migrated, "plain")
    assert _set(member, review_approvals=1).status_code == 403
    lead = flow.agent(make_client, owner, role="admin")
    for name, value in (
        ("review_approvals", 1),
        ("review_distinct_vendors", 0),
        ("review_outside_max", None),
        ("review_own_min", 0),
        ("review_merge_role", None),
        (ALLOW, []),
        (DENY, []),
    ):
        refused = _set(lead, **{name: value})
        assert refused.status_code == 403, (name, refused.text)
        assert refused.json()["error"]["details"]["reason"] == "humans_only"


def test_a_change_needs_a_reason_and_a_preset_change_keeps_all_seven(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    missing = owner.patch(PROJECT, {"policy": {"review_approvals": 1}})
    assert _fields(missing) == {"reason": "required"}
    stranger = flow.human(make_client, migrated, "stranger")
    values = {
        "review_approvals": 3,
        "review_distinct_vendors": 2,
        "review_outside_max": 1,
        ALLOW: ["stranger"],
        DENY: [],
        "review_own_min": 1,
        "review_merge_role": "manager",
    }
    assert _set(owner, **values).status_code == 200
    changed = _set(owner, preset="solo")
    assert changed.status_code == 200, changed.text
    shown = changed.json()["policy"]
    assert {k: shown[k] for k in values} == {**values, ALLOW: [stranger.id]}


def test_review_outside_names_is_read_only(owner: flow.Human) -> None:
    sent_back = _policy(owner)
    refused = _set(owner, **{k: v for k, v in sent_back.items() if k.startswith("review_out")})
    assert _fields(refused) == {NAMES: "read_only"}
    assert _fields(_set(owner, review_outside_names={})) == {NAMES: "read_only"}


# --- the two lists: written by an owner ------------------------------------------------------


def test_only_an_owner_writes_either_list_also_with_the_stored_value(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = _member(make_client, migrated, "admin-human", trust="admin")
    for name in (ALLOW, DENY):
        refused = _set(admin, **{name: []})  # equal to what is stored
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["reason"] == "owner_only"
    # Refused with another field in the same body: nothing of the call takes effect.
    refused = _set(admin, review_approvals=2, review_outside_deny=[])
    assert refused.status_code == 403
    assert _policy(owner)["review_approvals"] == 0
    assert _set(owner, review_outside_allow=[]).status_code == 200


def test_entries_resolve_to_ids_merge_and_read_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    ada = flow.human(make_client, migrated, "ada")  # no member: outsiders as a rule
    bob = flow.human(make_client, migrated, "bob")
    agent = _profile(migrated, bob.id, "reviewer")
    with migrated.begin() as conn:  # an alias names its person
        conn.execute(
            t.handle_alias.insert().values(
                scope=handles.HUMANS,
                handle="old-ada",
                human_id=ada.id,
                live=True,
                created_at=clock.now(),
            )
        )
    sent = ["ada", agent, "old-ada", ada.id, agent]
    done = _set(owner, review_outside_allow=sent, review_outside_deny=["bob"])
    assert done.status_code == 200, done.text
    shown = done.json()["policy"]
    assert shown[ALLOW] == [ada.id, agent]  # merged in the place of the first
    assert shown[DENY] == [bob.id]
    assert shown[NAMES] == {
        ada.id: {"handle": "ada", "name": None, "deleted": False},
        agent: {"handle": "reviewer", "name": "bob/reviewer", "deleted": False},
        bob.id: {"handle": "bob", "name": None, "deleted": False},
    }
    # Stored as ids, no owner with an agent's entry (§6.36, "An agent's entry and its owner").
    allow, deny = _stored(migrated)
    assert allow == [ada.id, agent]
    assert deny == [bob.id]
    # One person on both lists is accepted (the deny list wins when counted), and a list read
    # and sent back passes.
    again = _set(
        owner, review_outside_allow=shown[ALLOW], review_outside_deny=[*shown[DENY], ada.id]
    )
    assert again.status_code == 200, again.text
    assert again.json()["policy"][DENY] == [bob.id, ada.id]


def test_the_checks_of_a_new_entry(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    suspended = flow.human(make_client, migrated, "suspended")
    pending = flow.human(make_client, migrated, "pending")
    deleted = flow.human(make_client, migrated, "deleted")
    live = flow.human(make_client, migrated, "live")
    of_suspended = _profile(migrated, suspended.id, "a1")
    gone_profile = _profile(migrated, live.id, "a2")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == suspended.id).values(suspended_at=clock.now())
        )
        conn.execute(
            update(t.human).where(t.human.c.id == pending.id).values(account_status="pending")
        )
        conn.execute(
            update(t.human).where(t.human.c.id == deleted.id).values(deleted_at=clock.now())
        )
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == gone_profile)
            .values(deleted_at=clock.now(), live=None)
        )
    wrong: list[Any] = [None, "live", {"people": []}, ["live", 3], [None]]
    for name in (ALLOW, DENY):
        for entry in ("suspended", "pending", "deleted", suspended.id, "nobody", new_id("human")):
            assert _fields(_one(owner, name, [entry])) == {name: "unknown_handle"}, entry
        for entry in (of_suspended, gone_profile, new_id("agent")):
            assert _fields(_one(owner, name, [entry])) == {name: "unknown_agent"}, entry
        for value in wrong:
            assert _fields(_one(owner, name, value)) == {name: "unknown"}, value
        # 201 as sent, before they merge into one.
        assert _fields(_one(owner, name, ["live"] * 201)) == {name: "too_many"}
        # A list that is no list of strings is `unknown` before it is counted (the lead's
        # ruling 4 of 2026-12-25: invalid before too_many).
        assert _fields(_one(owner, name, ["live"] * 200 + [3])) == {name: "unknown"}
        done = _one(owner, name, ["live"] * 200)
        assert done.status_code == 200 and done.json()["policy"][name] == [live.id]


def test_a_held_entry_stays_whatever_becomes_of_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An entry the stored list holds is accepted as it is, and one whose account or profile
    is deleted stays, read as deleted (§6.36, "An entry whose person or agent goes")."""
    eve = flow.human(make_client, migrated, "eve")
    zed = flow.human(make_client, migrated, "zed")
    agent = _profile(migrated, zed.id, "helper")
    assert _set(owner, review_outside_allow=[eve.id, agent]).status_code == 200
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == eve.id).values(deleted_at=clock.now()))
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == agent)
            .values(deleted_at=clock.now(), live=None)
        )
    shown = _policy(owner)
    gone = {"handle": None, "name": None, "deleted": True}
    assert shown[ALLOW] == [eve.id, agent]
    assert shown[NAMES] == {eve.id: gone, agent: gone}
    sent_back = _set(owner, review_outside_allow=[*shown[ALLOW], "zed"])
    assert sent_back.status_code == 200, sent_back.text
    assert sent_back.json()["policy"][ALLOW] == [eve.id, agent, zed.id]


def test_a_list_sent_back_emits_nothing_and_a_removed_entry_is_new_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A list read and sent back changes nothing and emits nothing; an entry removed and
    added again later is checked as every new entry is (§6.36, "The write")."""
    zoe = flow.human(make_client, migrated, "zoe")
    agent = _profile(migrated, zoe.id, "helper")
    assert _set(owner, review_outside_allow=[agent], review_outside_deny=[agent]).status_code == 200
    before = len(_stored_events(migrated))
    kept = _set(owner, review_outside_allow=[agent], review_outside_deny=[agent])
    assert kept.status_code == 200, kept.text
    assert len(_stored_events(migrated)) == before  # nothing changed, nothing emitted
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == zoe.id).values(suspended_at=clock.now()))
    # Held, the suspended owner's agent stays matched as before (§6.36).
    assert _set(owner, review_outside_allow=[agent]).status_code == 200
    assert _set(owner, review_outside_allow=[]).status_code == 200
    assert _fields(_set(owner, review_outside_allow=[agent])) == {ALLOW: "unknown_agent"}
    assert _stored(migrated) == ([], [agent])


# --- who reads the lists ---------------------------------------------------------------------


def test_only_a_human_with_project_admin_reads_the_entries(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    ada = flow.human(make_client, migrated, "ada")
    bob = flow.human(make_client, migrated, "bob")
    assert (
        _set(owner, review_outside_allow=["ada", "bob"], review_outside_deny=["bob"]).status_code
        == 200
    )
    admin = _member(make_client, migrated, "admin-human", trust="admin")
    member = _member(make_client, migrated, "plain")
    lead = flow.agent(make_client, owner, role="admin")
    who: Any
    for who in (owner, admin):
        shown = _policy(who)
        assert shown[ALLOW] == [ada.id, bob.id] and shown[DENY] == [bob.id]
        assert set(shown[NAMES]) == {ada.id, bob.id}
    for who in (member, lead):
        shown = _policy(who)
        assert shown[ALLOW] == {"count": 2} and shown[DENY] == {"count": 1}
        assert NAMES not in shown
        assert "hum-" not in str({k: v for k, v in shown.items() if k.startswith("review_")})
    listed = member.get("/projects").json()["items"][0]["policy"]
    assert listed[ALLOW] == {"count": 2} and NAMES not in listed
    packet = lead.resume(harness="test-harness", harness_version="2.1", model="m").json()
    assert packet["project"]["policy"][ALLOW] == {"count": 2}
    assert packet["project"]["policy"][DENY] == {"count": 1}
    assert NAMES not in packet["project"]["policy"]


def test_policy_changed_keeps_the_ids_and_is_served_per_reader(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    ada = flow.human(make_client, migrated, "ada")
    member = _member(make_client, migrated, "plain")
    admin = _member(make_client, migrated, "admin-human", trust="admin")
    lead = flow.agent(make_client, owner, role="admin")
    allowed = _change(owner, "allow ada", review_outside_allow=["ada"], review_approvals=1)
    assert allowed.status_code == 200, allowed.text
    # The list sent unchanged beside another key withholds nothing.
    raised = _change(owner, "two now", review_outside_allow=[ada.id], review_approvals=2)
    assert raised.status_code == 200, raised.text
    who: Any
    stored = _stored_events(migrated)[-2:]
    assert stored[0]["new"][ALLOW] == [ada.id]
    assert stored[0]["old"][ALLOW] == []
    assert NAMES not in stored[0]["new"]
    for who in (owner, admin):
        changed, unchanged = _policy_events(who)[-2:]
        assert changed["payload"]["reason"] == "allow ada"
        assert changed["payload"]["new"][ALLOW] == [ada.id]
        assert changed["payload"]["old"][ALLOW] == []
        assert changed["payload"]["new"][NAMES] == {
            ada.id: {"handle": "ada", "name": None, "deleted": False}
        }
        # Admins get `review_outside_names` in `old` as well (the lead's ruling 3).
        assert changed["payload"]["old"][NAMES] == {}
        assert unchanged["payload"]["reason"] == "two now"
    for who in (member, lead):
        changed, unchanged = _policy_events(who)[-2:]
        assert changed["payload"]["reason"] is None  # it may name a person
        assert changed["payload"]["new"][ALLOW] == {"count": 1}
        assert changed["payload"]["old"][ALLOW] == {"count": 0}
        assert NAMES not in changed["payload"]["new"]
        assert unchanged["payload"]["reason"] == "two now"
        assert unchanged["payload"]["new"][ALLOW] == {"count": 1}


def test_every_read_of_policy_changed_is_projected_per_reader(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The lead's ruling 2 (2026-12-25): the stored payload keeps the ids, so every path that
    serves it projects it: the feed (above), one event by its seq, and the resume packet's
    events."""
    ada = flow.human(make_client, migrated, "ada")
    member = _member(make_client, migrated, "plain")
    lead = flow.agent(make_client, owner, role="admin")
    allowed = _change(owner, "allow ada", review_outside_allow=["ada"])
    assert allowed.status_code == 200, allowed.text
    seq = _policy_events(owner)[-1]["seq"]
    full = owner.get(f"{PROJECT}/events/{seq}")
    assert full.status_code == 200, full.text
    assert full.json()["payload"]["new"][ALLOW] == [ada.id]
    assert full.json()["payload"]["reason"] == "allow ada"
    one = member.get(f"{PROJECT}/events/{seq}")
    assert one.status_code == 200, one.text
    assert one.json()["payload"]["new"][ALLOW] == {"count": 1}
    assert one.json()["payload"]["reason"] is None
    assert ada.id not in one.text and NAMES not in one.text
    packet = lead.resume(cursor=0).json()
    told = [e for e in packet["events"]["items"] if e["seq"] == seq]
    assert len(told) == 1
    assert told[0]["payload"]["new"][ALLOW] == {"count": 1}
    assert told[0]["payload"]["reason"] is None
    assert ada.id not in str(told[0])


def test_the_export_shows_a_non_admin_no_entry(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The lead's ruling 2: the data export too (§2.9). It carries no `policy` object and no
    `policy_changed` payload, only the names of the fields an agent changed (§18.1), so a
    member without `project:admin` finds no entry of either list in it, nor the names."""
    ada = flow.human(make_client, migrated, "ada")
    member = _member(make_client, migrated, "plain")
    assert _change(owner, "allow ada", review_outside_allow=["ada"]).status_code == 200
    exported = member.get("/me/export")
    assert exported.status_code == 200, exported.text
    assert ada.id not in exported.text
    assert NAMES not in exported.text and ALLOW not in exported.text
    # Counter-check: the member reads the project's policy, and there only the count.
    assert _policy(member)[ALLOW] == {"count": 1}


# --- a role's removal and `review_merge_role` -----------------------------------------------


def _rules_version(engine: Engine) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(select(t.project.c.rules_version)).scalar_one()
    return found


def test_removing_the_merge_role_clears_it_and_tells_why(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The lead's ruling 1 (2026-12-25): the setting only names a role, so the role's removal
    is not blocked; the setting goes back to `null` in the same transaction, with its own
    `policy_changed` and reason, and the version moves once."""
    member = _member(make_client, migrated, "plain")
    roles = [{"name": "merger", "base": "coder"}, {"name": "legal", "base": "writer"}]
    assert flow.put_roles(owner, PROJECT, roles).status_code == 200
    assert _set(owner, review_merge_role="merger").status_code == 200
    # Counter-check: removing another role keeps the setting and writes the roles' event alone.
    before, version = len(_stored_events(migrated)), _rules_version(migrated)
    assert flow.put_roles(owner, PROJECT, roles[:1]).status_code == 200
    assert _policy(owner)["review_merge_role"] == "merger"
    assert len(_stored_events(migrated)) == before + 1
    assert _rules_version(migrated) == version + 1
    # The named role goes: not refused, the setting cleared, two events, one version.
    before, version = len(_stored_events(migrated)), _rules_version(migrated)
    removed = flow.put_roles(owner, PROJECT, [])
    assert removed.status_code == 200, removed.text
    assert _policy(owner)["review_merge_role"] is None
    roles_event, cleared = _stored_events(migrated)[before:]
    assert roles_event["fields"] == ["roles"]
    assert cleared["reason"] == "role_removed"
    assert cleared["old"]["review_merge_role"] == "merger"
    assert cleared["new"]["review_merge_role"] is None
    assert cleared["rules_version"] == roles_event["rules_version"] == version + 1
    assert _rules_version(migrated) == version + 1
    # No list changed, so every reader reads the reason.
    assert _policy_events(member)[-1]["payload"]["reason"] == "role_removed"


def test_a_built_in_merge_role_stays_when_project_roles_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Counter-check of ruling 1: only a removed project role the setting names clears it."""
    assert flow.put_roles(owner, PROJECT, [{"name": "merger", "base": "coder"}]).status_code == 200
    assert _set(owner, review_merge_role="manager").status_code == 200
    before = len(_stored_events(migrated))
    assert flow.put_roles(owner, PROJECT, []).status_code == 200
    assert _policy(owner)["review_merge_role"] == "manager"
    assert len(_stored_events(migrated)) == before + 1  # the roles' event alone
