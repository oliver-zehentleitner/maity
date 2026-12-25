"""docs/api.md §2.3 "Project roles": a project's own roles on a built-in base."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import cards, events, guide, project_roles, scopes
from maity_hub import tables as t
from maity_hub.principals import principal_id
from tests import flow
from tests.conftest import ClientFactory

BASE = "/projects/maintainer/maity"
LEGAL = {
    "name": "legal",
    "base": "reviewer",
    "description": "Checks licences",
}


CONTRACT = Path(__file__).parents[2] / "docs" / "api.md"


def contract_reserved() -> list[str]:
    """The names §2.3 lists as "none of the built-in roles, trusts or tokens (…)", read
    from the contract, so a name added there and missing in the hub fails here."""
    text = " ".join(CONTRACT.read_text(encoding="utf-8").split())
    section = text.split("**Project roles.**", 1)[1]
    listed = re.search(r"built-in roles, trusts or tokens \(([^)]*)\)", section)
    assert listed, "§2.3 no longer lists the reserved names in the form this test reads"
    return re.findall(r"`([^`]+)`", listed.group(1))


RESERVED_IN_CONTRACT = contract_reserved()


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    return owner


def put(owner: flow.Human, custom: Any) -> Any:
    return flow.put_roles(owner, BASE, custom)


def assign(owner: flow.Human, member_id: str, role: str) -> Any:
    return owner.patch(f"{BASE}/members/{member_id}", {"trust": "member", "role": role})


def test_the_list_is_put_whole_and_read_back(owner: flow.Human, migrated: Engine) -> None:
    assert owner.get(f"{BASE}/roles").json()["custom"] == []
    response = put(owner, [LEGAL, {"name": "translator", "base": "writer"}])
    assert response.status_code == 200, response.text
    expected = [
        {**LEGAL, "guide": "", "guide_by": None},
        {"name": "translator", "base": "writer", "description": "", "guide": "", "guide_by": None},
    ]
    assert response.json() == {"custom": expected, "version": 1}
    assert owner.get(f"{BASE}/roles").json()["custom"] == expected
    with migrated.connect() as conn:
        [changed] = conn.execute(
            select(t.event).where(t.event.c.kind == "policy_changed").order_by(t.event.c.seq)
        ).all()
    assert changed.payload["fields"] == ["roles"]
    assert changed.payload["new"] == expected
    # The same list again changes nothing: no second event.
    assert put(owner, [LEGAL, {"name": "translator", "base": "writer"}]).status_code == 200
    with migrated.connect() as conn:
        kinds = conn.execute(select(t.event.c.kind)).scalars().all()
    assert kinds.count("policy_changed") == 1


def test_a_stored_guide_stays_with_its_role_and_a_new_role_has_none(
    owner: flow.Human, migrated: Engine
) -> None:
    """§2.3: a guide is set with the briefings (§6.28), not in a `PUT`; one stored before
    stays with its role and who set it, and shows in the list."""
    assert put(owner, [LEGAL]).status_code == 200
    stored = [{**LEGAL, "guide": "You check", "guide_by": "maintainer"}]
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(roles=stored))
    changed = {**LEGAL, "description": "Checks licences and notices"}
    response = put(owner, [changed, {"name": "translator", "base": "writer"}])
    assert response.status_code == 200, response.text
    expected = [
        {**changed, "guide": "You check", "guide_by": "maintainer"},
        {"name": "translator", "base": "writer", "description": "", "guide": "", "guide_by": None},
    ]
    assert response.json() == {"custom": expected, "version": 2}
    assert owner.get(f"{BASE}/roles").json()["custom"] == expected
    # Removed and put again, the role starts without a guide.
    assert put(owner, []).status_code == 200
    assert put(owner, [LEGAL]).json()["custom"] == [{**LEGAL, "guide": "", "guide_by": None}]


@pytest.mark.parametrize(
    ("custom", "fields"),
    [
        ([{"name": "coder", "base": "coder"}], {"custom[0].name": "reserved"}),
        ([{"name": "owner", "base": "coder"}], {"custom[0].name": "reserved"}),
        ([{"name": "red-team", "base": "tester"}], {"custom[0].name": "reserved"}),
        ([{"name": "Legal", "base": "coder"}], {"custom[0].name": "format"}),
        ([{"name": "l", "base": "coder"}], {"custom[0].name": "format"}),
        ([{"name": "legal", "base": "proxy"}], {"custom[0].base": "unknown"}),
        ([{"name": "legal", "base": "manager"}], {"custom[0].base": "unknown"}),
        ([{"name": "legal", "base": "purple-team"}], {"custom[0].base": "unknown"}),
        ([{"name": "expert", "base": "coder"}], {"custom[0].name": "reserved"}),
        ([{"name": "legal", "base": "expert"}], {"custom[0].base": "unknown"}),
        ([LEGAL, LEGAL], {"custom[1].name": "duplicate"}),
        ([{**LEGAL, "guide": "You check"}], {"custom[].guide": "moved"}),
        ([LEGAL, {**LEGAL, "name": "law", "guide": ""}], {"custom[].guide": "moved"}),
        (
            [{**LEGAL, "guide": "x", "description": "x" * 201}],
            {"custom[].guide": "moved", "custom[0].description": "too_long"},
        ),
        ([{**LEGAL, "description": "x" * 201}], {"custom[0].description": "too_long"}),
        ([{**LEGAL, "colour": "red"}], {"custom[0].colour": "unknown_field"}),
        ([{"name": f"role-{i}", "base": "coder"} for i in range(13)], {"custom": "too_many"}),
    ],
)
def test_the_list_is_checked(owner: flow.Human, custom: Any, fields: dict[str, str]) -> None:
    response = put(owner, custom)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == fields


def test_the_contracts_reserved_list_is_read() -> None:
    """Guards the parametrization below against a parse that finds nothing."""
    assert len(RESERVED_IN_CONTRACT) >= 11
    assert {"owner", "outside", "none"} <= set(RESERVED_IN_CONTRACT)


@pytest.mark.parametrize("name", RESERVED_IN_CONTRACT)
def test_every_name_the_contract_reserves_is_refused(owner: flow.Human, name: str) -> None:
    """§2.3: a project role named after a built-in role, trust or token is `invalid`,
    `details.fields.name: "reserved"`."""
    response = put(owner, [{"name": name, "base": "coder"}])
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == "invalid"
    assert error["details"]["fields"] == {"custom[0].name": "reserved"}
    # Refused by the hub's own list, not by a check that happens to catch it.
    assert name in scopes.ROLES or name in project_roles.RESERVED


def test_only_a_human_with_project_admin_puts_the_list(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner, trust="admin", role="coder")
    refused = agent.client.put(
        f"/api/v1{BASE}/roles", json={"custom": [LEGAL]}, headers=agent.auth | agent.key()
    )
    assert refused.status_code in (401, 403), refused.text
    assert agent.get(f"{BASE}/roles").status_code == 200  # every member reads it


def test_the_list_shows_every_built_in_role_with_its_description_guide_and_scopes(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    put(owner, [LEGAL])
    # A guest reads it too, and sees the role's own scopes, not what its trust leaves it.
    guest = flow.agent(make_client, owner, trust="guest", role="coder")
    answer = guest.get(f"{BASE}/roles").json()
    assert set(answer) == {"builtin", "custom", "trusts", "version"}
    assert [r["name"] for r in answer["custom"]] == ["legal"]
    builtin = answer["builtin"]
    assert [r["name"] for r in builtin] == list(guide.DESCRIPTION)
    assert {r["name"] for r in builtin} == set(scopes.ROLES)
    for role in builtin:
        name = role["name"]
        assert set(role) == {"name", "description", "guide", "scopes"}
        assert role["description"] == guide.DESCRIPTION[name]
        assert role["guide"] == guide.ROLE[name]
        assert role["scopes"] == scopes.role_scopes(name)
    by_name = {r["name"]: r for r in builtin}
    # §2.3: a proxy has the coder's scopes; the answers it relays are opened per call.
    assert by_name["proxy"]["scopes"] == by_name["coder"]["scopes"]
    assert by_name["purple-team"]["scopes"] == by_name["reviewer"]["scopes"]
    assert by_name["ops"]["scopes"] == [
        "project:read",
        "tasks:write",
        "releases:write",
        "requests:ask",
        "events:post",
        "ticker:post",
        "agents:propose",
    ]


def contract_table(header: str) -> list[list[str]]:
    """The rows of the §2.3 table under `header`, each as its cells."""
    lines = CONTRACT.read_text(encoding="utf-8").splitlines()
    rows = []
    for line in lines[lines.index(header) + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip().strip("|").split(" | ")])
    return rows


def contract_grants(roles: list[str]) -> dict[str, Any]:
    """What §2.3's scope table ("Scope | Granted by") grants, read clause by clause: the scopes
    of each role, the scopes each trust adds with the mark it carries (ʰ, ᵃ or none), and the
    scope a proxy holds as relay. `roles`: every built-in role, for "every role"."""
    by_role: dict[str, set[str]] = {role: set() for role in roles}
    by_trust: dict[str, dict[str, str]] = {}
    proxy: set[str] = set()
    for first, granted in contract_table("| Scope | Granted by |"):
        found = re.match(r"`([^`]+)`", first)
        assert found, first
        scope = found.group(1)
        for clause in (c.strip() for c in granted.split(";")):
            named = re.findall(r"`([^`]+)`", clause)
            if clause.startswith(("every trust, every role", "every role")):
                for role in set(roles) - set(named):  # "every role but `expert`"
                    by_role[role].add(scope)
            elif clause.startswith(("role ", "roles ")):
                for role in named:
                    by_role[role].add(scope)
            elif clause.startswith(("trust ", "`admin`")):
                for trust, mark in re.findall(r"`(owner|admin)`(?: ([ʰᵃ]))?", clause):
                    by_trust.setdefault(trust, {})[scope] = mark
                if "a proxy only as relay" in clause:
                    proxy.add(scope)
    return {"roles": by_role, "trusts": by_trust, "proxy": proxy}


def test_the_roles_answer_says_what_the_contracts_scope_table_grants(
    owner: flow.Human,
) -> None:
    """tsk-dt17w52jpepm: the scopes per role and what trust `owner` and `admin` add, as `GET
    …/roles` answers them, are what §2.3's scope table and trust table print; the hub reads
    them from the grants it checks, so a change on either side fails here."""
    answer = owner.get(f"{BASE}/roles").json()
    builtin = {r["name"]: r["scopes"] for r in answer["builtin"]}
    table = contract_grants(list(builtin))
    # Guards against a parse that finds too little: every scope of the hub is a row.
    assert {s for row in table["trusts"].values() for s in row} | {
        s for held in table["roles"].values() for s in held
    } == set(scopes.SCOPES)
    for role, held in builtin.items():
        assert set(held) == table["roles"][role], role
        assert held == [s for s in scopes.SCOPES if s in held]  # the hub's order
    who = {row[0].strip("`"): row[1] for row in contract_table("| Trust | Who | What it grants |")}
    names = [entry["name"] for entry in answer["trusts"]]
    assert names == [trust for trust in who if trust in table["trusts"]] == ["owner", "admin"]
    # The trusts a proxy holds, as the role table's `proxy` row names them ("with its trust
    # `admin`"): the same fact the hub refuses a proxy at any other trust by (PROXY_TRUSTS).
    role_table = contract_table("| Role | What the member does | Its scopes |")
    [proxy_row] = [row for row in role_table if row[0] == "`proxy`"]
    proxy_trusts = set(re.findall(r"with its trust `(\w+)`", proxy_row[2]))
    assert proxy_trusts == set(scopes.PROXY_TRUSTS) == {"admin"}
    for entry in answer["trusts"]:
        marks = table["trusts"][entry["name"]]
        assert set(entry) == {"name", "adds", "agent", "proxy_adds"}
        assert set(entry["adds"]) == set(marks), entry["name"]
        if entry["name"] in proxy_trusts:
            assert entry["proxy_adds"] == sorted(table["proxy"]) == ["requests:answer"]
        else:  # no proxy holds the trust: no proxy grant to show (`owner`)
            assert entry["proxy_adds"] is None, entry["name"]
        if who[entry["name"]] == "humans only":
            assert entry["agent"] is None, entry["name"]
            continue
        agent = entry["agent"]
        assert set(agent["adds"]) == {s for s, mark in marks.items() if mark != "ʰ"}
        assert set(agent["limited"]) == {s for s, mark in marks.items() if mark == "ᵃ"}
    by_name = {entry["name"]: entry for entry in answer["trusts"]}
    # The field feedback: an ops agent with trust admin creates cards (its role's `tasks:write`)
    # and holds `tasks:admin` from its trust, but no human-only scope.
    assert "tasks:write" in builtin["ops"]
    assert "tasks:admin" in by_name["admin"]["agent"]["adds"]
    assert "project:admin" not in by_name["admin"]["agent"]["adds"]
    assert by_name["admin"]["agent"]["limited"] == ["members:admin"]
    # The review finding: no proxy holds trust owner, so the owner row offers a proxy nothing;
    # the relay grant stays under admin.
    assert by_name["owner"]["proxy_adds"] is None
    assert by_name["admin"]["proxy_adds"] == ["requests:answer"]


def test_a_project_role_is_assigned_and_has_exactly_its_bases_scopes(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    put(owner, [LEGAL, {"name": "community", "base": "coder"}])
    agent = flow.agent(make_client, owner)
    assert assign(owner, agent.id, "nope").json()["error"]["details"]["fields"] == {
        "role": "unknown"
    }
    view = assign(owner, agent.id, "legal").json()
    assert (view["role"], view["role_base"]) == ("legal", "reviewer")
    scopes = agent.resume().json()["membership"]["scopes"]
    assert "tasks:review" in scopes and "releases:write" in scopes
    view = assign(owner, agent.id, "community").json()
    assert (view["role"], view["role_base"]) == ("community", "coder")
    assert "tasks:review" not in agent.resume().json()["membership"]["scopes"]


def test_a_join_and_an_invitation_take_a_project_role(owner: flow.Human) -> None:
    put(owner, [LEGAL])
    join = owner.post(
        f"{BASE}/joins",
        {"agent": {"handle": "lawyer", "display_name": "L"}, "trust": "member", "role": "legal"},
    )
    assert join.status_code == 201, join.text
    invited = owner.post(f"{BASE}/invitations", {"role": "legal"})
    assert invited.status_code == 201, invited.text
    unknown = owner.post(f"{BASE}/invitations", {"role": "nope"})
    assert unknown.json()["error"]["details"]["fields"] == {"role": "unknown"}


def test_a_role_in_use_cannot_be_removed(owner: flow.Human, make_client: ClientFactory) -> None:
    put(owner, [LEGAL])
    agent = flow.agent(make_client, owner)
    assign(owner, agent.id, "legal")
    refused = put(owner, [])
    assert refused.status_code == 409, refused.text
    details = refused.json()["error"]["details"]
    assert (details["reason"], details["role"], details["uses"]) == (
        "role_in_use",
        "legal",
        ["membership"],
    )
    assign(owner, agent.id, "coder")
    asked = owner.post(f"{BASE}/requests", {"class": "decision", "title": "A", "to": "role:legal"})
    assert asked.status_code == 201, asked.text
    assert put(owner, []).json()["error"]["details"]["uses"] == ["request"]


def test_a_role_moved_to_another_base_takes_its_members_along(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    put(owner, [LEGAL])
    agent = flow.agent(make_client, owner)
    assign(owner, agent.id, "legal")
    put(owner, [{**LEGAL, "base": "coder"}])
    assert owner.get(f"{BASE}/members/{agent.id}").json()["role_base"] == "coder"
    assert "tasks:review" not in agent.resume().json()["membership"]["scopes"]


def test_role_base_names_the_project_roles_on_it_but_their_own_token_only_them(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """A request to `role:reviewer` reaches a project role on `reviewer` (§2.3, §8.2);
    one to `role:legal` only the project role's members, never the reviewers."""
    put(owner, [LEGAL])
    lawyer, reviewer = flow.agent(make_client, owner), flow.agent(make_client, owner)
    assign(owner, lawyer.id, "legal")
    assign(owner, reviewer.id, "reviewer")
    to_reviewer = owner.post(
        f"{BASE}/requests", {"class": "decision", "title": "R", "to": "role:reviewer"}
    ).json()["id"]
    to_legal = owner.post(
        f"{BASE}/requests", {"class": "decision", "title": "L", "to": "role:legal"}
    ).json()["id"]
    lawyer_sees = {r["id"] for r in lawyer.resume().json()["requests"]["to_answer"]}
    reviewer_sees = {r["id"] for r in reviewer.resume().json()["requests"]["to_answer"]}
    assert {to_reviewer, to_legal} <= lawyer_sees
    assert to_reviewer in reviewer_sees and to_legal not in reviewer_sees


def test_a_merge_wakes_a_project_role_on_the_done_authoritys_base(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    put(owner, [LEGAL, {"name": "community", "base": "coder"}])
    lawyer, helper = flow.agent(make_client, owner), flow.agent(make_client, owner)
    assign(owner, lawyer.id, "legal")
    assign(owner, helper.id, "community")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    with events.transaction(migrated) as conn:
        events.emit(
            conn,
            project_id,
            "task_merged",
            cards.done_role_tokens("reviewer"),
            {"done_authority": "reviewer", "closed": False},
        )
    with migrated.connect() as conn:
        for agent, woken in ((lawyer, True), (helper, False)):
            row = conn.execute(
                select(t.membership).where(t.membership.c.agent_id == agent.id)
            ).one()
            who = principal_id(conn, row.id)
            assert who is not None
            rows, _ = events.read_waking(conn, project_id, row, who, 0, 50)
            assert ("task_merged" in {r.kind for r in rows}) == woken


def test_role_base_in_substitutes_takes_a_project_role_on_that_base(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from maity_hub import cover

    put(owner, [LEGAL])
    covered, lawyer = flow.agent(make_client, owner), flow.agent(make_client, owner)
    assign(owner, lawyer.id, "legal")
    for substitutes, expected in ((["role:reviewer"], [lawyer.id]), (["role:legal"], [lawyer.id])):
        response = owner.patch(
            f"{BASE}/members/{covered.id}",
            {"availability_policy": {"on_unavailable": "substitute", "substitutes": substitutes}},
        )
        assert response.status_code == 200, response.text
        with migrated.connect() as conn:
            project = conn.execute(select(t.project)).one()
            row = conn.execute(
                select(t.membership).where(t.membership.c.agent_id == covered.id)
            ).one()
            assert [m.agent_id for m in cover.cover_order(conn, project, row)] == expected
    # The substitutes entry keeps the role in use.
    assign(owner, lawyer.id, "coder")
    assert put(owner, []).json()["error"]["details"]["uses"] == ["substitutes"]


def test_the_rules_carry_a_project_roles_guide_quoted_with_who_set_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    put(owner, [LEGAL])
    guide = "You check licences.\nAsk before merging."  # stored before the guides moved
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(roles=[{**LEGAL, "guide": guide, "guide_by": "maintainer"}])
        )
    agent = flow.agent(make_client, owner)
    assign(owner, agent.id, "legal")
    rules = agent.get(f"{BASE}/rules").text
    assert "Your role is legal, a project role with the scopes of a reviewer." in rules
    assert "Set by maintainer:\n\n> You check licences.\n> Ask before merging." in rules


def test_the_onboardings_check_in_with_keeps_the_role_in_use(owner: flow.Human) -> None:
    put(owner, [LEGAL])
    response = owner.patch(
        "/projects/maintainer/maity", {"settings": {"onboarding": {"check_in_with": "role:legal"}}}
    )
    assert response.status_code == 200, response.text
    assert put(owner, []).json()["error"]["details"]["uses"] == ["check_in_with"]


def test_an_open_cards_needs_keeps_the_role_in_use(owner: flow.Human) -> None:
    put(owner, [LEGAL])
    made = owner.post(f"{BASE}/tasks", {"title": "Check it", "needs": "legal"})
    assert made.status_code == 201, made.text
    refused = put(owner, [])
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"]["uses"] == ["card"]
    closed = owner.patch(f"{BASE}/tasks/{made.json()['id']}", {"status": "cancelled"})
    assert closed.status_code == 200, closed.text
    assert put(owner, []).status_code == 200


def test_a_role_is_looked_up_by_name_first_match_as_stored() -> None:
    """`base_of` and `custom_of` read the stored list as it is: the first entry of a name
    wins, the entry itself comes back (not a copy), and a name the list lacks is None."""
    first = {"name": "legal", "base": "reviewer", "description": ""}
    second = {"name": "legal", "base": "writer", "description": ""}
    kept = {"name": "marketing", "base": "coder", "description": ""}
    project = SimpleNamespace(roles=[first, second, kept])
    nothing: Any = None
    assert project_roles.custom_of(project, "legal") is first
    assert project_roles.custom_of(project, "legal", "reviewer") is first
    assert project_roles.base_of(project, "legal") == "reviewer"
    assert project_roles.custom_of(project, "translator") is None
    assert project_roles.base_of(project, "translator") is None
    assert project_roles.custom_of(project, nothing) is None
    assert project_roles.base_of(project, nothing) is None
    # A built-in role is itself; a project role that kept its name only with another base.
    assert project_roles.base_of(project, "coder") == "coder"
    assert project_roles.custom_of(project, "coder") is None
    assert project_roles.base_of(project, "marketing") == "marketing"
    assert project_roles.custom_of(project, "marketing") is None
    assert project_roles.custom_of(project, "marketing", "marketing") is None
    assert project_roles.custom_of(project, "marketing", "coder") is kept
    # A built-in name the list lacks, held with another base: no project role.
    assert project_roles.custom_of(project, "writer", "coder") is None
    # No roles stored at all.
    bare = SimpleNamespace(roles=None)
    assert project_roles.custom_of(bare, "legal") is None
    assert project_roles.base_of(bare, "legal") is None
    assert project_roles.base_of(bare, "reviewer") == "reviewer"
