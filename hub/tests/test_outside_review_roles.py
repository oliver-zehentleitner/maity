"""docs/api.md §6.1 `outside_roles`, §6.2 "An agent whose owner is no member", §6.36 "Outside
reviewers" (point 8), B.1 of §6.30: the reviewing and testing roles open to an outsider's agent
together, by an admin's list alone (the default stays `["coder"]`), and held by such an agent
they give no done authority, no signature in `approvals` and no own approval; the security
teams among them read only what an outsider reads (§2.3 "What it reads"; tsk-y3c2tqg12gn7,
part 4 of the review requirement; hub/context/isolation.md 284bc59b)."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import access, cards, clock, guide, own_approvals
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.errors import ApiError
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridges import _agent, answer, connect
from tests.test_outside_reads import _app_routes
from tests.test_outsider_join import NOT_FOUND, P, _exchange, _join, _policy
from tests.test_outsider_join import make_client as make_client  # noqa: F401  (fixtures)
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401
from tests.test_probe import SHA, _report

OPENED = ["reviewer", "tester", "red-team", "purple-team"]
# The done authority each opened role would hold as a member's agent, and the signature it
# would give under `reviewer_and_tester` (§6.4; a security team counts as its base, §2.3).
AUTHORITY = {
    "reviewer": "reviewer",
    "tester": "tester",
    "red-team": "tester",
    "purple-team": "reviewer",
}
SLOT = {"reviewer": "review", "tester": "test", "red-team": "test", "purple-team": "review"}
CITE = {"path": "docs/api.md", "line": 1, "quote": "x"}


def _fields(answer: Any) -> Any:
    assert answer.status_code == 400, answer.text
    return answer.json()["error"]["details"]["fields"]


def _roles(owner: flow.Human, custom: list[dict[str, str]]) -> None:
    done = flow.put_roles(owner, P, custom)
    assert done.status_code == 200, done.text


def _open(owner: flow.Human, *roles: str) -> None:
    """The outsiders' opt-in with the roles on the list, as an admin sets it."""
    _policy(owner, agent_owners="anyone", outside_roles=["coder", *roles])


def _outsiders_agent(
    make_client: ClientFactory, owner: flow.Human, outsider: flow.Human, role: str
) -> flow.Agent:
    """An agent with trust `outside` in `role`, through the outsider's own join (§3.1)."""
    created = _join(outsider, role=role)
    assert created.status_code == 201, created.text
    return _exchange(make_client, created.json())


def _trust(engine: Engine, agent_id: str) -> tuple[str, str]:
    with engine.connect() as conn:
        row = conn.execute(
            select(t.membership.c.trust, t.membership.c.role).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).one()
    return str(row.trust), str(row.role)


def _card(owner: flow.Human, title: str = "A card", **body: Any) -> str:
    made = owner.post(f"{P}/tasks", {"title": title, **body})
    assert made.status_code == 201, made.text
    card_id: str = made.json()["id"]
    return card_id


def _reported(who: Any, card_id: str) -> None:
    assert who.post(f"{P}/tasks/{card_id}/claim", {}).status_code == 200
    stored = who.post(f"{P}/tasks/{card_id}/report", _report())
    assert stored.status_code == 200, stored.text


def _status(owner: flow.Human, card_id: str) -> str:
    status: str = owner.get(f"{P}/tasks/{card_id}").json()["status"]
    return status


def _done(who: Any, card_id: str, **more: Any) -> Any:
    return who.patch(f"{P}/tasks/{card_id}", {"status": "done", **more})


def _review(who: Any, card_id: str) -> Any:
    """An `approve` on the reported head, as an agent with trust `outside` sends it: to no
    one it may not name (§8.4), tied to the card it reads."""
    sent = who.post(
        f"{P}/events",
        {
            "kind": "message",
            "type": "review_result",
            "body": "Reviewed.",
            "task_id": card_id,
            "review": {"subject": "#7", "head": SHA, "verdict": "approve", "cites": [CITE]},
        },
    )
    assert sent.status_code == 201, sent.text
    return sent


# --- the list: what an admin may open --------------------------------------------------------


def test_the_list_takes_the_four_roles_and_the_project_roles_on_reviewer_or_tester(
    on: None, owner: flow.Human
) -> None:
    _roles(
        owner,
        [{"name": "qa", "base": "tester"}, {"name": "auditor", "base": "reviewer"}],
    )
    roles = ["coder", *OPENED, "qa", "auditor"]
    done = owner.patch(P, {"policy": {"outside_roles": roles}, "reason": "outside reviewers"})
    assert done.status_code == 200, done.text
    assert done.json()["policy"]["outside_roles"] == roles


@pytest.mark.parametrize("role", ["manager", "ops", "proxy", "blue-team", "steward", "deployer"])
def test_the_list_still_refuses_the_closed_roles(on: None, owner: flow.Human, role: str) -> None:
    _roles(owner, [{"name": "deployer", "base": "ops"}])
    refused = owner.patch(P, {"policy": {"outside_roles": ["coder", role]}, "reason": "no"})
    assert _fields(refused) == {"outside_roles": "role_not_allowed"}


def test_the_default_opens_none_of_them(on: None, owner: flow.Human, outsider: flow.Human) -> None:
    """Nothing opens without an admin's list: the default stays `["coder"]`, and an
    outsider's join for a reviewing role is refused under it."""
    _policy(owner, agent_owners="anyone")
    assert owner.get(P).json()["policy"]["outside_roles"] == ["coder"]
    for role in OPENED:
        refused = _join(outsider, role=role)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"] == {
            "reason": "member_join_limit",
            "field": "role",
        }


def test_a_listed_project_role_may_move_to_reviewer_but_never_to_ops(
    on: None, owner: flow.Human
) -> None:
    """`PUT …/roles` keeps a listed project role on a base the list may name (§2.3, §6.1)."""
    _roles(owner, [{"name": "doc-writer", "base": "writer"}])
    _policy(owner, outside_roles=["coder", "doc-writer"])
    assert flow.put_roles(owner, P, [{"name": "doc-writer", "base": "reviewer"}]).status_code == 200
    refused = flow.put_roles(owner, P, [{"name": "doc-writer", "base": "ops"}])
    assert _fields(refused) == {"custom[0].base": "outside_roles"}


# --- no done authority, no signature, no own approval -----------------------------------------


@pytest.mark.parametrize("role", OPENED)
def test_an_outsiders_agent_in_the_role_holds_it_at_trust_outside(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    assert _trust(migrated, agent.id) == ("outside", role)


@pytest.mark.parametrize("role", OPENED)
def test_it_moves_no_card_to_done_by_its_role(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    role: str,
) -> None:
    """§6.2: by that role it moves no card from `review`; a member's agent in the same role
    does (the counter-check)."""
    _open(owner, role)
    _policy(owner, done_authority=AUTHORITY[role])
    agent = _outsiders_agent(make_client, owner, outsider, role)
    worker = flow.agent(make_client, owner)
    card_id = _card(owner)
    _reported(worker, card_id)
    assert _status(owner, card_id) == "review"
    refused = _done(agent, card_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"].get("reason") != "own_approvals"
    assert _status(owner, card_id) == "review"
    members = flow.agent(make_client, owner, role=role)
    moved = _done(members, card_id)
    assert moved.status_code == 200, moved.text
    assert _status(owner, card_id) == "done"


@pytest.mark.parametrize("role", OPENED)
def test_it_signs_no_approval(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """§6.2: it signs no approval under `reviewer_and_tester`; a member's agent in the same
    role signs (the counter-check)."""
    _open(owner, role)
    _policy(owner, done_authority="reviewer_and_tester")
    agent = _outsiders_agent(make_client, owner, outsider, role)
    worker = flow.agent(make_client, owner)
    card_id = _card(owner)
    _reported(worker, card_id)
    refused = _done(agent, card_id, approve=SLOT[role])
    assert refused.status_code == 403, refused.text
    with migrated.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    assert not (card.approvals or {}).get(SLOT[role])
    members = flow.agent(make_client, owner, role=role)
    signed = _done(members, card_id, approve=SLOT[role])
    assert signed.status_code == 200, signed.text
    with migrated.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    assert (card.approvals or {}).get(SLOT[role])


@pytest.mark.parametrize("role", OPENED)
def test_the_signature_itself_refuses_it(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """`cards.sign` refuses it on its own, whatever path calls it (the move above stops at the
    done authority first); a member's agent in the same role signs (the counter-check)."""
    _open(owner, role)
    _policy(owner, done_authority="reviewer_and_tester")
    agent = _outsiders_agent(make_client, owner, outsider, role)
    members = flow.agent(make_client, owner, role=role)
    unsigned = SimpleNamespace(approvals=None)
    with migrated.begin() as conn:
        project = conn.execute(select(t.project)).one()

        def mine(agent_id: str) -> Membership:
            row = conn.execute(
                select(t.membership).where(
                    t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
                )
            ).one()
            return Membership(project=project, row=row, kind="agent")

        signed = cards.sign(conn, mine(members.id), unsigned, SLOT[role], 1)
        assert signed[SLOT[role]]["by"] == members.id
        with pytest.raises(ApiError) as refused:
            cards.sign(conn, mine(agent.id), unsigned, SLOT[role], 1)
    assert (refused.value.status, refused.value.code) == (403, "forbidden")


def _strangers_worker(make_client: ClientFactory, owner: flow.Human, engine: Engine) -> flow.Agent:
    """An agent whose profile now belongs to a human who is no member: an outside agent of
    another owner than the reviewer's (§2.3), so its owner's exclusion plays no part."""
    agent = flow.agent(make_client, owner)
    stranger = flow.human(make_client, engine, f"worker-{agent.id[-6:]}")
    with engine.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == agent.id)
            .values(owner_id=stranger.id)
        )
    return agent


@pytest.mark.parametrize("role", OPENED)
def test_its_approve_is_no_own_approval_and_its_stamp_is_outside(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """§2.3 "Own approvals": on outsiders' work its `approve` counts nothing, so the move to
    `done` by the done authority, a member's reviewer, stays `own_approvals`; the stamp says
    `outside` (§6.36). That reviewer's own `approve` then opens the move (the counter-check)."""
    _open(owner, role)
    _policy(owner, done_authority="reviewer")
    agent = _outsiders_agent(make_client, owner, outsider, role)
    card_id = _card(owner)
    _reported(_strangers_worker(make_client, owner, migrated), card_id)
    judge = flow.agent(make_client, owner, role="reviewer")
    own = {"reason": "own_approvals", "needed": 1, "counted": 0}
    refused = _done(judge, card_id)  # an agent's own move is no approval
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == own
    sent = _review(agent, card_id)
    assert sent.json()["payload"]["review_stamp"]["kind"] == "outside"
    refused = _done(judge, card_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == own
    with migrated.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
        project = conn.execute(select(t.project)).one()
        assert own_approvals.counted(conn, card, project) == 0
    _review(judge, card_id)
    moved = _done(judge, card_id)
    assert moved.status_code == 200, moved.text


@pytest.mark.parametrize("role", OPENED)
def test_the_done_paths_count_it_as_an_outside_caller(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """The one definition the done paths ask (`cards.outside_caller`, `own_approvals.
    outside_agent`): true for the outsider's agent in the role, false for a member's."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    members = flow.agent(make_client, owner, role=role)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        assert own_approvals.outside_agent(conn, project, agent.id)
        assert not own_approvals.outside_agent(conn, project, members.id)
        assert not own_approvals._own_agent(conn, project, agent.id, set())


# --- what the security teams read: only what an outsider reads ---------------------------------

TEAMS = ["red-team", "purple-team"]


def _gone(answer: Any) -> None:
    assert (answer.status_code, answer.json()) == (404, NOT_FOUND), answer.text


@pytest.fixture
def labels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The label `security` through the API, as tests/test_outside_agent_reads.py sets it."""
    monkeypatch.setattr(cards, "LABELS", (*cards.LABELS, "security"))


@pytest.mark.parametrize("role", TEAMS)
def test_a_security_teams_agent_reads_no_route_beyond_the_outsiders(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    role: str,
) -> None:
    """Every `GET` project route off `access.OUTSIDE_AGENT_READS` answers it `not_found`
    before its query, whatever its role (§2.3 "What it reads")."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    project = access.API_PROJECT
    routes = sorted(
        path
        for method, path in _app_routes(agent.client.app)
        if method == "GET"
        and (path == project or path.startswith(project + "/"))
        and ("GET", path) not in access.OUTSIDE_AGENT_READS
    )
    assert len(routes) > 20
    for path in routes:
        filled = re.sub(
            r"{(\w+)(?::[^}]*)?}",
            lambda m: {"owner": "maintainer", "slug": "maity"}.get(m.group(1), "zz"),
            path,
        )
        answer = agent.client.get(f"{filled}?limit=bogus", headers=agent.auth)
        assert (answer.status_code, answer.json()) == (404, NOT_FOUND), path


@pytest.mark.parametrize("role", TEAMS)
def test_a_security_teams_agent_reads_no_security_card_that_is_not_done(
    on: None,
    labels: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """A finding's card labelled `security` and not done is gone for it, its events too; a
    member's agent of the same security team reads it (the counter-check)."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    members = flow.agent(make_client, owner, role=role)
    secret = _card(owner, "A hole", label="security")
    fixed = _card(owner, "A fixed hole", label="security")
    with migrated.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == fixed).values(status="done", closed_at=clock.now())
        )
    for tail in ("", "/history", "/notes"):
        _gone(agent.get(f"{P}/tasks/{secret}{tail}"))
        assert members.get(f"{P}/tasks/{secret}{tail}").status_code == 200
    seen = {item["id"] for item in agent.get(f"{P}/tasks").json()["items"]}
    assert secret not in seen and fixed in seen
    assert secret not in str(agent.get(f"{P}/events", params={"after": 0}).json()["items"])
    assert secret in str(owner.get(f"{P}/events", params={"after": 0}).json()["items"])


@pytest.mark.parametrize("role", TEAMS)
def test_a_message_to_its_teams_token_never_reaches_it(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    role: str,
) -> None:
    """`role:<team>` addresses the team; an agent with trust `outside` reads no message of
    the project (§2.3 "What it reads", §8.2), the team's token included; the member's agent
    of the team reads it (the counter-check)."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    members = flow.agent(make_client, owner, role=role)
    said = owner.post(
        f"{P}/events",
        {"kind": "message", "type": "notice", "to": f"role:{role}", "body": "the targets"},
    )
    assert said.status_code == 201, said.text
    seq = said.json()["seq"]
    assert "the targets" not in str(agent.get(f"{P}/events", params={"after": 0}).json())
    _gone(agent.get(f"{P}/events/{seq}"))
    assert "the targets" in str(members.get(f"{P}/events", params={"after": 0}).json())


@pytest.mark.parametrize("role", TEAMS)
def test_a_security_teams_resume_packet_is_read_as_from_outside(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    role: str,
) -> None:
    """No rules' text, no memory of its team's role, no project briefing (§2.3, §5.2); a
    member's agent of the team gets them (the counter-check)."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    members = flow.agent(make_client, owner, role=role)
    written = members.post(f"{P}/memory", {"store": "role", "text": "Staging is at x."})
    assert written.status_code == 201, written.text
    packet = agent.resume().json()
    assert "markdown" not in packet["rules"]
    assert {"setup", "onboarding", "keep_the_why"}.isdisjoint(packet)
    assert packet["membership"]["briefing_source"] != "project"
    for store in ("team", "role", "community"):
        assert packet["memory"][store]["items"] == [], store
    member = members.resume().json()
    assert member["memory"]["role"]["items"] and "markdown" in member["rules"]


def test_a_listed_security_team_still_gets_no_bridge_of_another_owner(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 "The bridge": the security-team limit holds whatever `outside_roles` says; a listed
    `reviewer` or `tester` at trust `member` is no bridge's of an owner who is no member either,
    since the bridge reads and acts as the served agent at its trust (the lead's ruling of
    2026-12-26); a listed `coder` follows the list (B.1 of §6.30, the counter-check)."""
    _open(owner, *OPENED)
    friend = flow.human(make_client, migrated, "friend")
    bridge = _agent(migrated, friend)
    for team in TEAMS:
        refused = connect(owner, _agent(migrated, owner, team), bridge)
        assert _fields(refused) == {"member": "security_team"}, team
    for role in ("reviewer", "tester"):
        refused = connect(owner, _agent(migrated, owner, role), bridge)
        assert _fields(refused) == {"member": "outside_role"}, role
    asked = connect(owner, _agent(migrated, owner, "coder"), bridge)
    assert asked.status_code == 202, asked.text


# --- held only at trust `outside` (the lead's ruling of 2026-12-26) -----------------------------
#
# Reads follow the trust (`access.reads_from_outside`): an agent kept at `member` or `guest`
# after its owner left reads as a member. So the new bases are held from outside only at trust
# `outside`; a kept agent on one is beyond the limits (§6.1, §6.2; isolation.md 284bc59b).

KEPT_PROJECT_ROLES = [{"name": "qa", "base": "tester"}, {"name": "auditor", "base": "reviewer"}]


def _friends_agent(
    migrated: Engine, owner: flow.Human, make_client: ClientFactory, role: str
) -> Any:
    """A member's agent in `role` at trust `member`, its owner `friend` a member for now."""
    friend = flow.human(make_client, migrated, "friend")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=friend.id)
    agent_id = factory.agent(migrated, project_id, friend.id, role).agent_id
    return SimpleNamespace(friend=friend, agent_id=agent_id)


def _row(migrated: Engine, agent_id: str) -> Any:
    with migrated.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).one()


@pytest.mark.parametrize("role", OPENED)
def test_a_kept_agent_on_a_new_base_is_isolated_when_its_owner_leaves(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine, role: str
) -> None:
    """Listed, the role is still beyond the limits for an agent at trust `member` whose owner
    left: the hub isolates it and its lift is `outside_owner` (§6.2). A kept `coder` stays (the
    counter-check)."""
    _open(owner, role)
    kept = _friends_agent(migrated, owner, make_client, role)
    coder = factory.agent(migrated, _row(migrated, kept.agent_id).project_id, kept.friend.id)
    assert owner.delete(f"{P}/members/{kept.friend.id}").status_code == 200
    row = _row(migrated, kept.agent_id)
    assert (row.trust, row.role, row.isolated_by) == ("member", role, "hub")
    assert row.isolated_since is not None
    assert _row(migrated, coder.agent_id).isolated_since is None
    refused = owner.delete(f"{P}/members/{kept.agent_id}/isolate")
    assert _fields(refused) == {"member": "outside_owner"}


@pytest.mark.parametrize("role", [*OPENED, "qa", "auditor"])
def test_a_kept_coder_is_never_set_to_a_new_base(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine, role: str
) -> None:
    """A `PATCH` of a kept agent at trust `member` to a listed role on a new base, a project
    role on `reviewer` or `tester` included, is `outside_owner` (§6.2); to a listed `designer`
    it is not (the counter-check)."""
    _roles(owner, KEPT_PROJECT_ROLES)
    _open(owner, role, "designer")
    kept = _friends_agent(migrated, owner, make_client, "coder")
    assert owner.delete(f"{P}/members/{kept.friend.id}").status_code == 200
    assert _row(migrated, kept.agent_id).isolated_since is None
    refused = owner.patch(f"{P}/members/{kept.agent_id}", {"role": role})
    assert _fields(refused) == {"role": "outside_owner"}
    asked = owner.patch(f"{P}/members/{kept.agent_id}", {"role": "designer"})
    assert asked.status_code in (200, 202), asked.text


@pytest.mark.parametrize("base", ["reviewer", "tester"])
def test_a_project_role_a_kept_agent_holds_is_not_moved_to_a_new_base(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine, base: str
) -> None:
    """`PUT …/roles` would give the kept agent a new base by moving its project role: refused
    `outside_roles` (§2.3, §6.2); with no kept holder the move goes through (the
    counter-check)."""
    _roles(owner, [{"name": "doc-writer", "base": "writer"}])
    _open(owner, "doc-writer")
    kept = _friends_agent(migrated, owner, make_client, "coder")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == kept.agent_id)
            .values(role="doc-writer", role_base="writer")
        )
    assert owner.delete(f"{P}/members/{kept.friend.id}").status_code == 200
    assert _row(migrated, kept.agent_id).isolated_since is None
    moved = flow.put_roles(owner, P, [{"name": "doc-writer", "base": base}])
    assert _fields(moved) == {"custom[0].base": "outside_roles"}
    assert owner.delete(f"{P}/members/{kept.agent_id}").status_code == 200
    _roles(owner, [{"name": "doc-writer", "base": base}])


@pytest.mark.parametrize("base", ["reviewer", "tester"])
def test_a_rebase_onto_a_new_base_ends_a_bridge_of_an_owner_who_is_no_member(
    on: None, owner: flow.Human, make_client: ClientFactory, migrated: Engine, base: str
) -> None:
    """A member's own agent at trust `member` on a listed project role, served by a live bridge
    of an owner who is no member: moving the role onto `reviewer` or `tester` puts it beyond the
    bridge's limits, so `PUT …/roles` ends the connection (`member_removed`), as a role `PATCH`
    or a policy change does (§2.3, "The bridge"). A role moved onto `coder` keeps its bridge
    (the counter-check)."""
    _roles(
        owner, [{"name": "doc-writer", "base": "writer"}, {"name": "helper", "base": "designer"}]
    )
    _open(owner, "doc-writer", "helper")
    friend = flow.human(make_client, migrated, "friend")
    bridge = _agent(migrated, friend)
    served = {}
    for name, was in (("doc-writer", "writer"), ("helper", "designer")):
        served[name] = _agent(migrated, owner)
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == served[name])
                .values(role=name, role_base=was)
            )
        asked = connect(owner, served[name], bridge)
        assert asked.status_code == 202, asked.text
        assert answer(friend, asked.json()["id"], "go").status_code == 200
    moved = [{"name": "doc-writer", "base": base}, {"name": "helper", "base": "coder"}]
    done = flow.put_roles(owner, P, moved)
    assert done.status_code == 200, done.text
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.bridge, t.membership.c.agent_id).join(
                t.membership, t.membership.c.id == t.bridge.c.served
            )
        ).all()
    state = {row.agent_id: (row.live, row.end_reason) for row in rows}
    assert state == {
        served["doc-writer"]: (None, "member_removed"),
        served["helper"]: (True, None),
    }


# --- `releases:write`: no release card from outside ----------------------------------------------


@pytest.mark.parametrize("role", ["reviewer", "purple-team"])
def test_an_outside_releaser_writes_no_release_card(
    on: None,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    role: str,
) -> None:
    """Its role gives `releases:write`, yet at trust `outside` it creates no release card
    (`forbidden` `outside_trust`, §2.3 "What it writes", §6.7), edits no release field and ticks
    no checklist item: both routes are on its write list, but a release card is not one it reads
    (`public_cards.outside_clause`), so both answer `not_found` before `releases:write` is asked
    (§2.3). A member's agent of the role does all three (the counter-check)."""
    _open(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    release = {"kind": "release", "title": "9.9.9", "release": {"version": "9.9.9"}}
    refused = agent.post(f"{P}/tasks", release)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "outside_trust", "field": "kind"}
    members = flow.agent(make_client, owner, role=role)
    made = members.post(f"{P}/tasks", release)
    assert made.status_code == 201, made.text
    path = f"{P}/tasks/{made.json()['id']}"
    listed = members.patch(path, {"release": {"checklist": [{"text": "notes"}]}})
    assert listed.status_code == 200, listed.text
    before = listed.json()["release"]
    tick = f"{path}/checklist/{before['checklist'][0]['id']}"
    edit = {"release": {"checklist": [{"text": "from outside"}]}}
    assert agent.patch(path, edit).status_code == 404
    assert agent.post(tick, {"done": True}).status_code == 404
    assert owner.get(path).json()["release"] == before
    assert members.post(tick, {"done": True}).status_code == 200
    assert members.patch(path, edit).status_code == 200


# --- a security team's role guide from outside: the hub's default alone ------------------------


def _guides(owner: flow.Human, role: str) -> None:
    """The role's guide in the project and on the project owner's account, both set."""
    texts = {"guides": {"role": {role: {"markdown": f"{role}: staging is at 10.0.0.9."}}}}
    for path in ("/me/briefings", f"{P}/briefings"):
        set_ = owner.patch(path, texts)
        assert set_.status_code == 200, set_.text


@pytest.mark.parametrize("role", TEAMS)
def test_an_outside_security_team_gets_the_hubs_default_guide_alone(
    on: None, owner: flow.Human, outsider: flow.Human, make_client: ClientFactory, role: str
) -> None:
    """The project's and the account's `guides.role.<team>`, where §6.28 asks the owner to keep
    the red team's targets, never reach an agent with trust `outside`: its packet's guide is the
    hub's default, with no `guide_by` (the lead's ruling of 2026-12-26). Without the project's
    text it still does not fall back to the account's. A member's agent of the team gets the
    project's text (the counter-check)."""
    _open(owner, role)
    _guides(owner, role)
    agent = _outsiders_agent(make_client, owner, outsider, role)
    expected = {"role": guide.ROLE[role], "guide_by": None}
    assert {k: agent.resume().json()["membership"]["guide"][k] for k in expected} == expected
    removed = owner.patch(f"{P}/briefings", {"guides": {"role": {role: None}}})
    assert removed.status_code == 200, removed.text
    assert {k: agent.resume().json()["membership"]["guide"][k] for k in expected} == expected
    _guides(owner, role)
    members = flow.agent(make_client, owner, role=role)
    theirs = members.resume().json()["membership"]["guide"]
    assert theirs["role"].startswith(f"{role}: staging") and theirs["guide_by"] == "maintainer"


def test_an_outside_reviewer_keeps_the_projects_role_guide(
    on: None, owner: flow.Human, outsider: flow.Human, make_client: ClientFactory
) -> None:
    """Only the security teams read the default alone: an outside `reviewer` gets the project's
    `guides.role.reviewer` with its `guide_by`, as before."""
    _open(owner, "reviewer")
    _guides(owner, "reviewer")
    agent = _outsiders_agent(make_client, owner, outsider, "reviewer")
    got = agent.resume().json()["membership"]["guide"]
    assert got["role"].startswith("reviewer: staging") and got["guide_by"] == "maintainer"
