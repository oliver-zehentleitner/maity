"""docs/api.md §2.3 "Marketing": the built-in role `marketing` with the writer's scopes, and a
project role that kept the name `marketing` from before the built-in role existed: it stays
beside the built-in one, and `role_base` tells their members apart."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import guide, policy, project_roles, rules, scopes
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

BASE = "/projects/maintainer/maity"
# The project role a project had under the name before the upgrade (§2.3 "Marketing").
KEPT = {"name": "marketing", "base": "coder", "description": "Our own campaigns"}
# The row of §2.3's role table, word for word.
DESCRIPTION = (
    "writes posts, texts and campaigns for the project: social posts, blog and newsletter "
    "texts, campaign plans and their copy; answers the requests addressed to `role:marketing` "
    "(§7). Publishing waits for the owner's release: it prepares, the owner publishes or says "
    "go (below)"
)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    return owner


def project_id(migrated: Engine) -> str:
    with migrated.connect() as conn:
        return str(conn.execute(select(t.project.c.id).where(t.project.c.slug == "maity")).one().id)


def keep_project_role(migrated: Engine, base: str = "coder") -> str:
    """Store a project role `marketing` as a hub from before the built-in role holds it: a
    `PUT` can no longer add one."""
    pid = project_id(migrated)
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.id == pid)
            .values(roles=[{**KEPT, "base": base, "guide": "", "guide_by": None}], roles_version=1)
        )
    return pid


def make_kept(migrated: Engine, member_id: str, base: str) -> None:
    """Make the member with the global id `member_id` a holder of the kept project role."""
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where((t.membership.c.agent_id == member_id) | (t.membership.c.human_id == member_id))
            .values(role="marketing", role_base=base)
        )


def membership_row(migrated: Engine, member_id: str) -> Any:
    with migrated.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == member_id) | (t.membership.c.human_id == member_id)
            )
        ).one()


def member(migrated: Engine, pid: str, owner_id: str, base: str) -> int:
    """An agent member whose role is `marketing`, with `base` as its `role_base`: `marketing`
    for the built-in role, a project role's base for the kept project role."""
    agent = factory.agent(migrated, pid, owner_id, "marketing")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == agent.membership_id)
            .values(role_base=base)
        )
    return agent.membership_id


def put(owner: flow.Human, custom: list[dict[str, Any]], version: int) -> Any:
    return owner.client.put(
        f"/api/v1{BASE}/roles",
        json={"custom": custom, "base_version": version},
        headers={"X-CSRF-Token": owner.csrf},
    )


def test_the_role_has_exactly_the_writer_s_scopes_and_no_done_authority() -> None:
    assert scopes.scopes_for("member", "marketing", "agent") == scopes.scopes_for(
        "member", "writer", "agent"
    )
    for scope in ("tasks:review", "tasks:test", "releases:write", "agents:propose", "ticker:post"):
        assert not scopes.has_scope("member", "marketing", "agent", scope), scope
    assert scopes.counts_as("marketing") == "marketing"
    assert "marketing" not in scopes.SENSITIVE_ROLES
    assert "marketing" not in scopes.BASES  # no base for a project role
    assert "marketing" in scopes.WORK_ROLES  # an admin agent sets it as it sets `writer`
    assert "marketing" in policy.OUTSIDE_BASES  # `outside_roles` may name it (§6.1)


def test_get_roles_lists_it_built_in_with_its_description_and_guide(owner: flow.Human) -> None:
    answer = owner.get(f"{BASE}/roles")
    assert answer.status_code == 200, answer.text
    builtin = answer.json()["builtin"]
    names = [r["name"] for r in builtin]
    assert names.index("marketing") == names.index("writer") + 1
    found = next(r for r in builtin if r["name"] == "marketing")
    assert found["description"] == DESCRIPTION
    assert found["guide"] == guide.ROLE["marketing"]
    assert found["scopes"] == ["project:read", "tasks:write", "requests:ask", "events:post"]


def test_a_join_and_an_invitation_take_it(owner: flow.Human) -> None:
    join = owner.post(
        f"{BASE}/joins",
        {"agent": {"handle": "bot", "display_name": "Bot"}, "trust": "member", "role": "marketing"},
    )
    assert join.status_code == 201, join.text
    invitation = owner.post(f"{BASE}/invitations", {"role": "marketing", "trust": "member"})
    assert invitation.status_code == 201, invitation.text


def test_a_new_project_role_named_marketing_is_reserved(owner: flow.Human) -> None:
    refused = put(owner, [KEPT], 0)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"custom[0].name": "reserved"}


def test_a_kept_project_role_marketing_stays_beside_the_built_in_one(
    owner: flow.Human, migrated: Engine
) -> None:
    keep_project_role(migrated)
    read = owner.get(f"{BASE}/roles").json()
    assert "marketing" in [r["name"] for r in read["builtin"]]
    assert [r["name"] for r in read["custom"]] == ["marketing"]
    # The PUT that keeps it, with a new description, is taken; so is one beside a new role.
    kept = put(owner, [{**KEPT, "description": "Campaigns, our way"}], 1)
    assert kept.status_code == 200, kept.text
    legal = {"name": "legal", "base": "reviewer", "description": ""}
    both = put(owner, [{**KEPT, "description": "Campaigns, our way"}, legal], 2)
    assert both.status_code == 200, both.text


def test_role_base_tells_the_kept_project_role_from_the_built_in_one(
    owner: flow.Human, migrated: Engine
) -> None:
    pid = keep_project_role(migrated)
    custom = member(migrated, pid, owner.id, "coder")
    builtin = member(migrated, pid, owner.id, "marketing")
    with migrated.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == pid)).one()
        rows = {
            r.id: r
            for r in conn.execute(
                select(t.membership).where(t.membership.c.id.in_([custom, builtin]))
            )
        }
    # A name in any input means the built-in role (§2.3 "Marketing").
    assert project_roles.base_of(project, "marketing") == "marketing"
    assert project_roles.custom_of(project, "marketing") is None
    assert project_roles.custom_of(project, "marketing", "marketing") is None
    assert project_roles.custom_of(project, "marketing", "coder") == project.roles[0]
    # Each member's scopes come from its own base: nobody's rights move.
    assert rows[custom].role_base == "coder"
    assert rows[builtin].role_base == "marketing"
    # `role:marketing` reaches the members of both.
    assert "role:marketing" in scopes.tokens_of("member", "marketing", "coder")
    assert "role:marketing" in scopes.tokens_of("member", "marketing", "marketing")
    # The rules text: the built-in role's line for the built-in member, the project role's
    # lines for the kept one.
    built_text = rules.generate(project, "member", "marketing", "x", base="marketing")
    kept_text = rules.generate(project, "member", "marketing", "x", base="coder")
    assert rules._ROLE["marketing"] in built_text
    assert "a project role with the scopes of a coder" in kept_text
    assert rules._ROLE["marketing"] not in kept_text
    # The guide likewise.
    assert guide.of(project, "member", "marketing", base="marketing")["role"] == (
        guide.ROLE["marketing"]
    )
    assert guide.of(project, "member", "marketing", base="coder")["role"] in (None, "")


def test_only_the_kept_project_role_s_own_members_keep_it_in_use(
    owner: flow.Human, migrated: Engine
) -> None:
    pid = keep_project_role(migrated)
    builtin = member(migrated, pid, owner.id, "marketing")
    # The built-in role's members do not hold the project role: it can go.
    with migrated.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == pid)).one()
        assert project_roles.uses(conn, project, "marketing") == []
    custom = member(migrated, pid, owner.id, "coder")
    refused = put(owner, [], 1)
    assert refused.status_code == 409, refused.text
    details = refused.json()["error"]["details"]
    assert (details["reason"], details["uses"]) == ("role_in_use", ["membership"])
    # A base change moves the project role's members and leaves the built-in role's.
    moved = put(owner, [{**KEPT, "base": "writer"}], 1)
    assert moved.status_code == 200, moved.text
    with migrated.connect() as conn:
        bases = dict(
            conn.execute(
                select(t.membership.c.id, t.membership.c.role_base).where(
                    t.membership.c.id.in_([custom, builtin])
                )
            ).all()
        )
    assert bases == {custom: "writer", builtin: "marketing"}


def test_moving_a_reviewer_based_kept_member_to_the_built_in_role_waits_for_the_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3 ᵃ: the move changes only `role_base`, and with it the review authority."""
    keep_project_role(migrated, base="reviewer")
    admin = flow.agent(make_client, owner, role="admin")
    target = flow.agent(make_client, owner, role="reviewer")
    make_kept(migrated, target.id, "reviewer")
    waiting = admin.patch(f"{BASE}/members/{target.id}", {"role": "marketing"})
    assert waiting.status_code == 202, waiting.text
    assert waiting.json()["class"] == "consent"
    assert membership_row(migrated, target.id).role_base == "reviewer"  # the whole PATCH waits
    go = owner.post(f"{BASE}/requests/{waiting.json()['id']}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    assert membership_row(migrated, target.id).role_base == "marketing"


def test_a_change_filed_before_the_upgrade_settles_with_the_built_in_role(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A proposal stored when `marketing` named only the project role (on `reviewer`) carries
    that base; its go gives the built-in role, as the name means now (§2.3 "Marketing")."""
    admin = flow.agent(make_client, owner, role="admin")
    target = flow.agent(make_client, owner, role="reviewer")
    waiting = admin.patch(f"{BASE}/members/{target.id}", {"role": "marketing"})
    assert waiting.status_code == 202, waiting.text
    request_id = waiting.json()["id"]
    with migrated.begin() as conn:
        proposal = conn.execute(
            select(t.request.c.proposal).where(t.request.c.id == request_id)
        ).scalar_one()
        assert proposal["values"]["role_base"] == "marketing"
        proposal = {**proposal, "values": {**proposal["values"], "role_base": "reviewer"}}
        conn.execute(
            update(t.request).where(t.request.c.id == request_id).values(proposal=proposal)
        )
    go = owner.post(f"{BASE}/requests/{request_id}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    row = membership_row(migrated, target.id)
    assert (row.role, row.role_base) == ("marketing", "marketing")


def test_a_move_between_the_kept_and_the_built_in_role_is_a_role_change(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only `role_base` changes, and the rules bump, the signatures' check and the seats'
    check run as for any role change (§6.4, §6.9)."""
    from maity_hub import bridges, cards, seats

    pid = keep_project_role(migrated, base="reviewer")
    target = flow.agent(make_client, owner, role="reviewer")
    make_kept(migrated, target.id, "reviewer")
    dropped: list[Any] = []
    demoted: list[Any] = []
    bridged: list[Any] = []
    drop, demote, bridge = cards.drop_signatures, seats.demoted, bridges.after_role_change

    def counted_bridge(conn: Any, project: Any, row: Any, actor: Any) -> Any:
        bridged.append(row.id)
        return bridge(conn, project, row, actor)

    monkeypatch.setattr(bridges, "after_role_change", counted_bridge)

    def counted_drop(conn: Any, project: str, who: Any, actor: Any) -> Any:
        dropped.append(who)
        return drop(conn, project, who, actor)

    def counted_demote(conn: Any, project: str, row: Any, actor: Any) -> Any:
        demoted.append(row.id)
        return demote(conn, project, row, actor)

    monkeypatch.setattr(cards, "drop_signatures", counted_drop)
    monkeypatch.setattr(seats, "demoted", counted_demote)
    with migrated.connect() as conn:
        before = conn.execute(
            select(t.project.c.rules_version).where(t.project.c.id == pid)
        ).scalar_one()
    changed = owner.patch(f"{BASE}/members/{target.id}", {"role": "marketing"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["role_base"] == "marketing"
    with migrated.connect() as conn:
        after = conn.execute(
            select(t.project.c.rules_version).where(t.project.c.id == pid)
        ).scalar_one()
    assert after == before + 1
    assert target.id in dropped
    row_id = membership_row(migrated, target.id).id
    assert row_id in demoted
    assert row_id in bridged


def test_a_former_reviewer_s_signature_goes_with_the_move_to_the_built_in_role(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.4: a signature counts while its signer may give it. A kept marketing member on
    `reviewer` signs a card in review; the move to the built-in role, which reviews nothing,
    takes the signature off the card."""
    from tests.test_card_approvals import _authority, _in_review, _person, _sign

    _authority(owner, "reviewer_and_tester")
    keep_project_role(migrated, base="reviewer")
    signer = _person(make_client, migrated, "chk", "coder")
    make_kept(migrated, signer.id, "reviewer")
    worker = _person(make_client, migrated, "wor", "coder")
    card = _in_review(owner, worker)
    signed = _sign(signer, card)
    assert signed.status_code == 200, signed.text
    assert signed.json()["approvals"]["review"]["by"] == signer.id
    moved = owner.patch(f"{BASE}/members/{signer.id}", {"role": "marketing"})
    assert moved.status_code == 200, moved.text
    after = owner.get(f"{BASE}/tasks/{card['id']}").json()
    assert after["status"] == "review"
    assert after["approvals"] == {"review": None, "test": None}
    # Nor can it sign again: the built-in role holds no `tasks:review`.
    again = _sign(signer, card)
    assert again.status_code == 403, again.text


def test_an_outside_holder_of_the_kept_role_blocks_a_base_no_outsider_may_hold(
    owner: flow.Human, migrated: Engine
) -> None:
    """§6.1: no base change gives an agent held to `outside_roles` a role it may not hold."""
    pid = keep_project_role(migrated)
    free = put(owner, [{**KEPT, "base": "ops"}], 1)  # no outsider holds it yet
    assert free.status_code == 200, free.text
    back = put(owner, [KEPT], 2)
    assert back.status_code == 200, back.text
    outsider = factory.agent(migrated, pid, owner.id, "marketing", trust="outside")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == outsider.membership_id)
            .values(role_base="coder")
        )
    refused = put(owner, [{**KEPT, "base": "ops"}], 3)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"custom[0].base": "outside_roles"}
    # Atomic: the list, its version and the outsider's base are as before the refusal.
    with migrated.connect() as conn:
        stored = conn.execute(
            select(t.project.c.roles, t.project.c.roles_version).where(t.project.c.id == pid)
        ).one()
        base = conn.execute(
            select(t.membership.c.role_base).where(t.membership.c.id == outsider.membership_id)
        ).scalar_one()
    assert ([r["base"] for r in stored.roles], stored.roles_version, base) == (
        ["coder"],
        3,
        "coder",
    )
    allowed = put(owner, [{**KEPT, "base": "writer"}], 3)
    assert allowed.status_code == 200, allowed.text
