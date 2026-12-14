"""docs/api.md §6.1 `agent_owners`, `outside_roles`; §6.2 "An agent whose owner is no member":
a private project's agent leaves with its owner, a public one may keep agents of owners from
outside within `outside_roles` (tsk-kkgk4cpksrvx)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import agent_owners, clock, events
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
HUB = "hub"
LEFT = "The agent's owner is no longer a member of this project."


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _friend(make_client: ClientFactory, engine: Engine, member: bool = True) -> flow.Human:
    friend = flow.human(make_client, engine, "friend")
    if member:
        factory.membership(engine, _project(engine), "member", human_id=friend.id)
    return friend


def _row(engine: Engine, principal: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal),
                t.membership.c.active.is_(True),
            )
        ).one()


def _set(owner: flow.Human, **policy: Any) -> Any:
    return owner.patch(PROJECT, {"policy": policy, "reason": "who may bring agents"})


def _remove(owner: flow.Human, engine: Engine, human_id: str) -> Any:
    return owner.delete(f"{PROJECT}/members/{human_id}")


def _isolated(engine: Engine, agent_id: str) -> bool:
    return bool(_row(engine, agent_id).isolated_since is not None)


def _fields(response: Any) -> dict[str, Any]:
    fields: dict[str, Any] = response.json()["error"]["details"]["fields"]
    return fields


# --- the two policy fields ----------------------------------------------------------------------


def test_the_fields_default_and_are_checked(owner: flow.Human, make_client: ClientFactory) -> None:
    shown = owner.get(PROJECT).json()["policy"]
    assert shown["agent_owners"] is None and shown["outside_roles"] == ["coder"]
    assert _fields(_set(owner, agent_owners="everyone")) == {"policy.agent_owners": "unknown"}
    assert _fields(_set(owner, outside_roles=["coder", "reviewer"])) == {
        "outside_roles": "role_not_allowed"
    }
    for forbidden in ("tester", "red-team", "purple-team", "manager", "ops", "proxy"):
        assert _fields(_set(owner, outside_roles=[forbidden])) == {
            "outside_roles": "role_not_allowed"
        }
    assert _fields(_set(owner, outside_roles=["nobody"])) == {"outside_roles": "unknown"}
    done = _set(owner, agent_owners="anyone", outside_roles=["coder", "designer", "coder"])
    assert done.status_code == 200, done.text
    shown = done.json()["policy"]
    assert shown["agent_owners"] == "anyone" and shown["outside_roles"] == ["coder", "designer"]
    lead = flow.agent(make_client, owner, role="admin")
    refused = lead.patch(PROJECT, {"policy": {"agent_owners": "members"}, "reason": "no"})
    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["reason"] == "humans_only"


def _roles(owner: flow.Human, custom: list[dict[str, str]]) -> None:
    done = flow.put_roles(owner, PROJECT, custom)
    assert done.status_code == 200, done.text


def test_a_project_role_on_a_working_base_may_be_named(owner: flow.Human) -> None:
    _roles(owner, [{"name": "doc-writer", "base": "writer"}, {"name": "qa", "base": "tester"}])
    assert _set(owner, outside_roles=["doc-writer"]).status_code == 200
    assert _fields(_set(owner, outside_roles=["qa"])) == {"outside_roles": "role_not_allowed"}


# --- members: an agent leaves with its owner ----------------------------------------------------


def test_the_agent_is_isolated_by_the_hub_when_its_owner_leaves(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    mine = factory.agent(migrated, _project(migrated), friend.id).agent_id
    other = factory.agent(migrated, _project(migrated), owner.id).agent_id
    assert _set(owner, agent_owners="members").status_code == 200
    assert not _isolated(migrated, mine)  # its owner is a member
    assert _remove(owner, migrated, friend.id).status_code == 200
    row = _row(migrated, mine)
    assert row.isolated_by == HUB and row.isolated_reason == LEFT and row.isolated_since
    assert not _isolated(migrated, other)  # an owner who stays
    shown = owner.get(f"{PROJECT}/members/{mine}").json()
    assert shown["isolated"]["by"] == HUB and shown["isolated"]["reason"] == LEFT
    with migrated.connect() as conn:
        notice = conn.execute(
            select(t.request).where(
                t.request.c.filed_by == "hub", t.request.c.to_human == friend.id
            )
        ).all()
    assert any("isolated" in n.title for n in notice)


def test_an_isolation_in_place_is_never_overwritten(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    mine = factory.agent(migrated, _project(migrated), friend.id).agent_id
    _set(owner, agent_owners="members")
    first = owner.post(f"{PROJECT}/members/{mine}/isolate", {"reason": "it did a thing"})
    assert first.status_code == 200
    since = _row(migrated, mine).isolated_since
    _remove(owner, migrated, friend.id)
    kept = _row(migrated, mine)
    assert (kept.isolated_reason, kept.isolated_by, kept.isolated_since) == (
        "it did a thing",
        owner.id,
        since,
    )


def test_no_lift_while_the_owner_is_no_member_and_the_setting_reads_members(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    mine = factory.agent(migrated, _project(migrated), friend.id).agent_id
    _set(owner, agent_owners="members")
    _remove(owner, migrated, friend.id)
    path = f"{PROJECT}/members/{mine}/isolate"
    refused = owner.delete(path)
    assert refused.status_code == 400 and _fields(refused) == {"member": "owner_not_member"}
    assert _isolated(migrated, mine)
    # neither the owner's return nor a change to `anyone` lifts it by itself, but either allows it
    factory.membership(migrated, _project(migrated), "member", human_id=friend.id)
    assert _isolated(migrated, mine)
    assert owner.delete(path).status_code == 200
    assert not _isolated(migrated, mine)


def test_the_setting_coming_to_read_members_isolates_the_agents_of_outsiders(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated, member=False)
    lent = factory.agent(migrated, _project(migrated), friend.id).agent_id
    _set(owner, agent_owners="anyone")
    assert not _isolated(migrated, lent)
    _set(owner, agent_owners="members")
    assert _isolated(migrated, lent) and _row(migrated, lent).isolated_by == HUB


def test_the_hubs_isolation_withdraws_the_open_requests_to_the_owner_about_the_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.2: the owner's consent for a change of the agent and the pair of its cross-owner
    `reports_to` end with the isolation (`owner_not_member`)."""
    friend = _friend(make_client, migrated, member=False)
    lent = factory.agent(migrated, _project(migrated), friend.id).agent_id
    _set(owner, agent_owners="anyone")
    asked = owner.patch(f"{PROJECT}/members/{lent}", {"areas": ["web/"], "reports_to": owner.id})
    assert asked.status_code == 202, asked.text
    with migrated.connect() as conn:
        open_before = conn.execute(
            select(t.request.c.id, t.request.c.proposal).where(
                t.request.c.status == "open", t.request.c.proposal.is_not(None)
            )
        ).all()
    assert sorted(r.proposal["kind"] for r in open_before) == [
        "cross_owner_reports_to",
        "foreign_agent_change",
    ]
    _set(owner, agent_owners="members")
    assert _isolated(migrated, lent)
    with migrated.connect() as conn:
        after = conn.execute(
            select(t.request.c.status, t.request.c.withdraw_reason).where(
                t.request.c.id.in_([r.id for r in open_before])
            )
        ).all()
    assert [tuple(r) for r in after] == [("withdrawn", "owner_not_member")] * 2


def test_an_unset_setting_follows_the_public_page(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated, member=False)
    lent = factory.agent(migrated, _project(migrated), friend.id).agent_id
    on = owner.patch(PROJECT, {"public_page": "on"})
    assert on.status_code == 200, on.text
    assert not _isolated(migrated, lent)  # `anyone` while the project has a page
    off = owner.patch(PROJECT, {"public_page": "off"})
    assert off.status_code == 200, off.text
    assert _isolated(migrated, lent)  # unset while the page turns off reads `members`


def test_a_set_value_keeps_whatever_the_public_page_does(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated, member=False)
    lent = factory.agent(migrated, _project(migrated), friend.id).agent_id
    _set(owner, agent_owners="anyone")
    owner.patch(PROJECT, {"public_page": "on"})
    owner.patch(PROJECT, {"public_page": "off"})
    assert not _isolated(migrated, lent)


# --- anyone: outsiders do the work, within outside_roles ----------------------------------------


def test_outsiders_within_the_limits_keep_working_the_others_are_isolated(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    worker = factory.agent(migrated, _project(migrated), friend.id, "member").agent_id
    lead = factory.agent(migrated, _project(migrated), friend.id, "admin").agent_id
    guest = factory.agent(migrated, _project(migrated), friend.id, "coder", trust="guest").agent_id
    _set(owner, agent_owners="anyone")
    assert _remove(owner, migrated, friend.id).status_code == 200
    assert not _isolated(migrated, worker)  # trust member, role coder
    assert not _isolated(migrated, guest)  # trust guest, role coder
    assert _isolated(migrated, lead)  # trust admin
    assert _row(migrated, lead).isolated_by == HUB


def test_the_roles_not_on_the_list_isolate_when_the_owner_leaves(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    designer = factory.agent(migrated, _project(migrated), friend.id, "designer").agent_id
    _set(owner, agent_owners="anyone")  # the default list is `coder` alone
    _remove(owner, migrated, friend.id)
    assert _isolated(migrated, designer)


def test_the_lift_of_an_agent_beyond_the_limits_waits_until_it_is_within_them(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    lead = factory.agent(migrated, _project(migrated), friend.id, "admin").agent_id
    _set(owner, agent_owners="anyone")
    _remove(owner, migrated, friend.id)
    path = f"{PROJECT}/members/{lead}/isolate"
    refused = owner.delete(path)
    assert refused.status_code == 400 and _fields(refused) == {"member": "outside_owner"}
    # an admin may change the isolated member's trust and role: another owner's agent, so the
    # change waits for its owner's go
    asked = owner.patch(f"{PROJECT}/members/{lead}", {"trust": "member"})
    assert asked.status_code in (200, 202), asked.text
    with migrated.begin() as conn:  # as the owner's go would leave it
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == lead)
            .values(trust="member", role="coder", role_base="coder")
        )
    assert owner.delete(path).status_code == 200


def test_a_change_that_would_break_the_limits_is_invalid(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    worker = factory.agent(migrated, _project(migrated), friend.id, "member").agent_id
    _set(owner, agent_owners="anyone")
    _remove(owner, migrated, friend.id)
    member_id = worker
    reviewer = owner.patch(f"{PROJECT}/members/{member_id}", {"role": "reviewer"})
    assert reviewer.status_code == 400 and _fields(reviewer) == {"role": "outside_owner"}
    admin = owner.patch(f"{PROJECT}/members/{member_id}", {"trust": "admin"})
    assert admin.status_code == 400 and _fields(admin) == {"trust": "outside_owner"}
    narrowed = _set(owner, outside_roles=["designer"])  # the worker is a coder
    assert narrowed.status_code == 400 and _fields(narrowed) == {"outside_roles": "outside_owner"}
    widened = _set(owner, outside_roles=["coder", "designer"])
    assert widened.status_code == 200
    assert (_row(migrated, worker).trust, _row(migrated, worker).role) == ("member", "coder")


def test_a_member_whose_owner_is_a_member_is_not_held_to_the_limits(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    lead = factory.agent(migrated, _project(migrated), friend.id, "admin").agent_id
    _set(owner, agent_owners="anyone")
    assert not _isolated(migrated, lead)
    assert _set(owner, outside_roles=["designer"]).status_code == 200


# --- under both: what the leaving person created ------------------------------------------------


@pytest.mark.parametrize("setting", ["members", "anyone"])
def test_the_joins_a_leaving_human_created_are_revoked(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, setting: str
) -> None:
    friend = _friend(make_client, migrated)
    _set(owner, agent_owners=setting)
    made = flow.join(friend, "maity")
    mine = flow.join(owner, "maity")
    assert _remove(owner, migrated, friend.id).status_code == 200
    with migrated.connect() as conn:
        rows = {r.id: r for r in conn.execute(select(t.join_link))}
        told = conn.execute(select(t.event).where(t.event.c.kind == "join_revoked")).all()
    assert rows[made["id"]].revoked_at is not None  # the person who issued it is gone
    assert rows[mine["id"]].revoked_at is None  # another's stays
    # On the word of whoever ended the membership, and told as a `DELETE` of it (§3.1).
    assert rows[made["id"]].revoked_by == owner.id
    assert [(e.subject_id, e.payload["revoked_by"]) for e in told] == [(made["id"], owner.id)]


# --- the limits hold on every path ----------------------------------------------------------------


def _pending(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request)
                .where(t.request.c.proposal.is_not(None), t.request.c.status == "open")
                .order_by(t.request.c.created_at, t.request.c.id)
            )
        )


def test_an_isolated_outsider_is_set_within_the_limits_never_beyond_them(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    lead = factory.agent(migrated, _project(migrated), friend.id, "admin").agent_id
    _set(owner, agent_owners="anyone")
    _remove(owner, migrated, friend.id)
    assert _isolated(migrated, lead)
    path = f"{PROJECT}/members/{lead}"
    for body, field in (
        ({"trust": "admin"}, "trust"),
        ({"role": "reviewer"}, "role"),
        ({"role": "ops"}, "role"),
    ):
        refused = owner.patch(path, body)
        assert refused.status_code == 400 and _fields(refused) == {field: "outside_owner"}
    # one field after the other is a way within the limits: the owner's go follows
    assert owner.patch(path, {"trust": "member"}).status_code == 202


def test_the_go_checks_the_limits_as_they_are_then(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    worker = factory.agent(migrated, _project(migrated), friend.id, "member").agent_id
    _set(owner, agent_owners="anyone", outside_roles=["coder", "designer"])
    asked = owner.patch(f"{PROJECT}/members/{worker}", {"role": "designer"})
    assert asked.status_code == 202, asked.text  # its owner is a member: the change waits
    [waiting] = _pending(migrated)
    _remove(owner, migrated, friend.id)  # the worker stays: a coder, within the limits
    assert not _isolated(migrated, worker)
    answered = friend.post(f"/requests/{waiting.id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text
    assert _row(migrated, worker).role == "designer"
    narrowed = _set(owner, outside_roles=["coder"])
    assert narrowed.status_code == 400 and _fields(narrowed) == {"outside_roles": "outside_owner"}


def test_the_go_after_the_list_narrowed_is_refused(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    worker = factory.agent(migrated, _project(migrated), friend.id, "member").agent_id
    _set(owner, agent_owners="anyone", outside_roles=["coder", "designer"])
    asked = owner.patch(f"{PROJECT}/members/{worker}", {"role": "designer"})
    assert asked.status_code == 202, asked.text
    [waiting] = _pending(migrated)
    assert _set(owner, outside_roles=["coder"]).status_code == 200  # no outsider holds designer
    _remove(owner, migrated, friend.id)
    answered = friend.post(f"/requests/{waiting.id}/answer", {"reply_id": "go"})
    assert answered.status_code == 400 and _fields(answered) == {"role": "outside_owner"}
    assert _row(migrated, worker).role == "coder"


def test_a_project_role_in_outside_roles_keeps_a_working_base(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _roles(owner, [{"name": "doc-writer", "base": "writer"}])
    assert _set(owner, outside_roles=["doc-writer"]).status_code == 200
    rebased = flow.put_roles(owner, PROJECT, [{"name": "doc-writer", "base": "reviewer"}])
    assert rebased.status_code == 400
    assert _fields(rebased) == {"custom[0].base": "outside_roles"}
    removed = flow.put_roles(owner, PROJECT, [])
    assert removed.status_code == 409
    assert removed.json()["error"]["details"]["uses"] == ["outside_roles"]
    other = flow.put_roles(owner, PROJECT, [{"name": "doc-writer", "base": "designer"}])
    assert other.status_code == 200, other.text  # another base that works


def test_a_narrower_list_in_the_call_that_switches_to_members_is_not_refused(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    worker = factory.agent(migrated, _project(migrated), friend.id, "member").agent_id
    _set(owner, agent_owners="anyone", outside_roles=["coder", "designer"])
    _remove(owner, migrated, friend.id)
    owner.patch(f"{PROJECT}/members/{worker}", {"role": "designer"})  # waits for its owner
    with migrated.begin() as conn:  # as the owner's go would leave it
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == worker)
            .values(role="designer", role_base="designer")
        )
    assert _set(owner, outside_roles=["coder"]).status_code == 400
    both = _set(owner, agent_owners="members", outside_roles=["coder"])
    assert both.status_code == 200, both.text
    assert _isolated(migrated, worker)


# --- blue-team: closed to outside owners' agents (B.1 of §6.30), with a fall back to coder -----


def _store_list(engine: Engine, roles: list[str]) -> None:
    """A list as a project stored it while `blue-team` was allowed: written as it was then."""
    with engine.begin() as conn:
        conn.execute(update(t.project).values(outside_roles=roles))


def _stored_list(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project.c.outside_roles)).scalar_one()


def _owner_gone(engine: Engine, human_id: str) -> None:
    """The owner's membership ended without the hub's pass having run since: the state a
    deploy finds an agent on `blue-team` in, from before the role closed."""
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == human_id)
            .values(active=None, removed_at=clock.now())
        )


def _notices(engine: Engine, human_id: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request).where(
                    t.request.c.filed_by == "hub", t.request.c.to_human == human_id
                )
            ).all()
        )


def _role_changes(engine: Engine, agent_id: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(t.event.c.payload).where(t.event.c.kind == "member_updated")
        ).scalars()
        return [p for p in rows if p.get("id") == agent_id and "role" in p.get("changed", [])]


def test_blue_team_is_not_allowed_on_the_list(owner: flow.Human) -> None:
    """`blue-team` is `invalid` in `outside_roles` (§6.1; B.1 of §6.30), as `manager`, `ops` and
    `proxy` are; the roles that work stay allowed."""
    assert _fields(_set(owner, outside_roles=["coder", "blue-team"])) == {
        "outside_roles": "role_not_allowed"
    }
    assert _set(owner, outside_roles=["coder", "writer", "expert"]).status_code == 200


def test_the_reviewing_and_testing_roles_stay_closed_until_they_carry_no_done_authority(
    owner: flow.Human,
) -> None:
    """Not built yet (docs/api.md §6.1 `outside_roles`): the contract opens them together with
    the rule that withholds their done authority from an outside owner's agent, and until that
    rule is built they stay `invalid` (hub/context/isolation.md)."""
    for role in ("reviewer", "tester", "red-team", "purple-team"):
        assert _fields(_set(owner, outside_roles=["coder", role])) == {
            "outside_roles": "role_not_allowed"
        }, role


def test_a_stored_list_reads_without_blue_team_and_the_next_write_stores_it_so(
    owner: flow.Human, migrated: Engine
) -> None:
    """A list stored while `blue-team` was allowed reads without it, and the next write of the
    policy, of any of its fields, stores it so (§6.1; no migration)."""
    _store_list(migrated, ["coder", "blue-team", "designer"])
    assert owner.get(PROJECT).json()["policy"]["outside_roles"] == ["coder", "designer"]
    assert _stored_list(migrated) == ["coder", "blue-team", "designer"]  # read only
    assert _set(owner, agent_owners="anyone").status_code == 200  # another field
    assert _stored_list(migrated) == ["coder", "designer"]


def test_a_blue_team_agent_falls_back_to_coder_when_its_owner_leaves(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.2: under `anyone`, with `coder` on the list, an agent on `blue-team` whose owner left
    continues as a coder instead of being isolated: a role change as a PATCH makes it, and a
    personal notice to its owner naming the old role."""
    friend = _friend(make_client, migrated)
    agent = factory.agent(migrated, _project(migrated), friend.id, "blue-team").agent_id
    _set(owner, agent_owners="anyone")  # the default list: `coder`
    assert _remove(owner, migrated, friend.id).status_code == 200
    row = _row(migrated, agent)
    assert (row.trust, row.role, row.role_base) == ("member", "coder", "coder")
    assert row.isolated_since is None
    changed = _role_changes(migrated, agent)
    assert changed and set(changed[-1]["changed"]) >= {"role", "role_base"}
    told = [n for n in _notices(migrated, friend.id) if "continues as a coder" in n.title]
    assert told and "Old role: `blue-team`." in told[0].summary


def test_a_blue_team_agent_without_coder_on_the_list_is_isolated(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    agent = factory.agent(migrated, _project(migrated), friend.id, "blue-team").agent_id
    _set(owner, agent_owners="anyone", outside_roles=["designer"])
    _remove(owner, migrated, friend.id)
    assert _isolated(migrated, agent)
    assert _row(migrated, agent).role == "blue-team"


def test_resume_settles_a_blue_team_agent_before_the_packet(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """At the agent's next `POST /me/resume`, before the packet is built (§6.2): the packet
    already names `coder`."""
    friend = _friend(make_client, migrated)
    made = factory.agent(migrated, _project(migrated), friend.id, "blue-team")
    _set(owner, agent_owners="anyone")
    _owner_gone(migrated, friend.id)  # no pass ran: still on blue-team
    assert _row(migrated, made.agent_id).role == "blue-team"
    agent = flow.Agent(make_client(), made.value, made.credential_id, made.agent_id, made.instance)
    packet = agent.resume()
    assert packet.status_code == 200, packet.text
    assert packet.json()["membership"]["role"] == "coder"
    assert _row(migrated, made.agent_id).role == "coder"


def test_resume_isolates_a_blue_team_agent_that_may_not_fall_back(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = _friend(make_client, migrated)
    made = factory.agent(migrated, _project(migrated), friend.id, "blue-team")
    _set(owner, agent_owners="anyone", outside_roles=["designer"])
    _owner_gone(migrated, friend.id)
    agent = flow.Agent(make_client(), made.value, made.credential_id, made.agent_id, made.instance)
    agent.resume()
    assert _isolated(migrated, made.agent_id)


def test_the_fall_back_decides_on_the_rows_as_they_are_under_the_lock(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """#2165 review A2393: a caller holding a row read before the lock (a second resume, or a
    change committed meanwhile) neither tells the owner twice, nor isolates an agent another
    call already settled, nor writes over a role an admin set in between."""
    friend = _friend(make_client, migrated)
    made = factory.agent(migrated, _project(migrated), friend.id, "blue-team")
    _set(owner, agent_owners="anyone")
    _owner_gone(migrated, friend.id)
    stale = _row(migrated, made.agent_id)  # still on blue-team
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
    with events.transaction(migrated) as conn:
        agent_owners.settle_closed_role(conn, project, stale, agent_owners.HUB)
    with events.transaction(migrated) as conn:  # a second resume that read the row before
        agent_owners.settle_closed_role(conn, project, stale, agent_owners.HUB)
    row = _row(migrated, made.agent_id)
    assert (row.role, row.isolated_since) == ("coder", None)
    told = [n for n in _notices(migrated, friend.id) if "continues as a coder" in n.title]
    assert len(told) == 1
    with migrated.begin() as conn:  # an admin's change, committed after `stale` was read
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == made.agent_id)
            .values(role="blue-team", role_base="blue-team")
        )
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == made.agent_id)
            .values(role="designer", role_base="designer")
        )
    with events.transaction(migrated) as conn:
        assert not agent_owners.fall_back(conn, project, stale, agent_owners.HUB)
    assert _row(migrated, made.agent_id).role == "designer"


def test_a_narrower_list_is_not_refused_for_a_blue_team_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.2: `details.fields.outside_roles: "outside_owner"` does not count an agent on
    `blue-team`; the pass after the change settles it."""
    friend = _friend(make_client, migrated)
    made = factory.agent(migrated, _project(migrated), friend.id, "blue-team")
    _set(owner, agent_owners="anyone", outside_roles=["coder", "designer"])
    _owner_gone(migrated, friend.id)
    narrowed = _set(owner, outside_roles=["coder"])
    assert narrowed.status_code == 200, narrowed.text
    assert _row(migrated, made.agent_id).role == "coder"  # the pass after the change
