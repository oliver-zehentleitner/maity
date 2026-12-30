"""The security events of a project (docs/api.md §18.1, "Security events of a project"): a
leaked credential, a trust raised to admin or owner, a policy change made by an agent and an
agent running without its sandbox reach the responsible humans as `security` items, in the
bell and by mail through the notification mail budget."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import events, seats
from maity_hub import tables as t
from maity_hub.events import Actor
from maity_hub.notifications import records, security_events
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows
from tests.test_notification_address import S, outbox_rows
from tests.test_notification_mail import at as at  # noqa: F401  (the clock fixture)
from tests.test_notification_mail import notifications, run, setup
from tests.test_placements import REPOSITORY, Setup, allow_instances, placed, report
from tests.test_runner_stream import attach, hello
from tests.test_runners import paired

M = "/projects/maintainer/maity"


@pytest.fixture
def placement_setup(make_client: ClientFactory, migrated: Engine) -> Setup:
    """A runner of the maintainer's attached to the project and an agent to place on it, as
    `tests/test_placements.py` sets them up."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(make_client, owner)
    attach(owner, runner)
    client = make_client()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(make_client, owner, role="member")
    allow_instances(migrated, agent.id, 2)
    return Setup(owner, runner, client, agent, migrated)


def project_id(engine: Engine, slug: str = "maity") -> str:
    with engine.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == slug)
        ).scalar_one()
    return found


def security(who: Any) -> list[dict[str, Any]]:
    answer = who.get("/me/notifications")
    assert answer.status_code == 200, answer.text
    return [i for i in answer.json()["items"] if i["kind"] == "security"]


def records_of(engine: Engine, human_id: str, kind: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            dict(r.data or {})
            for r in conn.execute(
                select(t.account_record).where(
                    t.account_record.c.human_id == human_id, t.account_record.c.type == kind
                )
            ).all()
        ]


def co_owner(make_client: ClientFactory, engine: Engine, handle: str = "grace") -> flow.Human:
    """A second human with trust `owner` in the maintainer's project."""
    other = flow.human(make_client, engine, handle)
    factory.membership(engine, project_id(engine), role="coder", trust="owner", human_id=other.id)
    return other


# --- a leaked credential -----------------------------------------------------------------


def test_a_leaked_agent_credential_tells_its_owner_once_and_nobody_else(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    leaked = make_client().post(
        "/api/v1/auth/login", json={"email": agent.credential, "password": "x"}
    )
    assert leaked.status_code == 400
    [item] = security(owner)
    assert (
        item["title"]
        == f"Credential of {agent_handle(migrated, agent.id)} revoked: it was sent in a request"
    )
    assert item["url"].endswith(f"/agents/{agent.id}")
    assert "mty1." not in str(item)  # never the value
    assert security(other) == []  # a project owner who does not own the agent
    [data] = records_of(migrated, owner.id, security_events.LEAKED)
    assert data == {
        "credential_id": agent.credential_id,
        "agent_id": agent.id,
        "projects": [project_id(migrated)],
    }


def agent_handle(engine: Engine, agent_id: str) -> str:
    with engine.connect() as conn:
        handle: str = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent_id)
        ).scalar_one()
    return handle


def test_a_leaked_runner_credential_tells_the_runners_owner(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    runner = paired(make_client, owner)
    leaked = make_client().post("/api/v1/auth/login", json={"email": runner.value, "password": "x"})
    assert leaked.status_code == 400
    [item] = security(owner)
    assert item["title"] == "Runner credential of home-laptop revoked: it was sent in a request"
    assert item["url"].endswith("/runners")
    [data] = records_of(migrated, owner.id, security_events.LEAKED)
    assert data == {"credential_id": runner.credential_id, "runner_id": runner.id}


def test_a_string_that_only_looks_like_a_credential_tells_nobody(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    fake = agent.credential[:-4] + "AAAA"
    assert (
        make_client().post("/api/v1/auth/login", json={"email": fake, "password": "x"}).status_code
        == 400
    )
    assert security(owner) == []


# --- a trust raised ----------------------------------------------------------------------


def test_a_raise_to_admin_tells_the_other_owners_not_who_made_it(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    raised = owner.patch(f"{M}/members/{agent.id}", {"trust": "admin"})
    assert raised.status_code == 200, raised.text
    assert security(owner) == []  # the human who raised it
    [item] = security(other)
    assert item["title"] == f"{agent_handle(migrated, agent.id)} is now admin in Maity"
    assert item["url"].endswith(f"/maintainer/maity/team/{agent.id}")
    assert records_of(migrated, other.id, security_events.TRUST_RAISED) == [
        {
            "project_id": project_id(migrated),
            "member_id": agent.id,
            "old": "member",
            "new": "admin",
            "by": owner.id,
        }
    ]


def test_an_owner_who_also_owns_the_agent_is_told_once(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    pid = project_id(migrated)
    theirs = factory.agent(migrated, pid, other.id)
    # Raised through the members PATCH, another owner's agent waits for its owner's consent,
    # whose go makes them the approver, who is not told; the rule itself, called as the
    # PATCH calls it after the change, with the maintainer as the one who made it:
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == theirs.membership_id)
            .values(trust="admin")
        )
        row = conn.execute(
            select(t.membership).where(t.membership.c.id == theirs.membership_id)
        ).one()
        security_events.trust_raised(conn, pid, row, "member", [owner.id])
    assert len(records_of(migrated, other.id, security_events.TRUST_RAISED)) == 1
    assert records_of(migrated, owner.id, security_events.TRUST_RAISED) == []


def test_a_lowering_and_a_raise_within_the_lower_trusts_tell_nobody(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    assert owner.patch(f"{M}/members/{agent.id}", {"trust": "guest"}).status_code == 200
    assert owner.patch(f"{M}/members/{agent.id}", {"trust": "member"}).status_code == 200
    assert security(other) == []


def test_a_join_with_trust_admin_tells_the_other_owners(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    admin = flow.agent(make_client, owner, role="admin")
    [data] = records_of(migrated, other.id, security_events.TRUST_RAISED)
    assert (data["member_id"], data["old"], data["new"]) == (admin.id, None, "admin")
    assert records_of(migrated, owner.id, security_events.TRUST_RAISED) == []  # made the join


def test_an_item_drops_out_once_the_human_is_no_owner_there(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    assert owner.patch(f"{M}/members/{agent.id}", {"trust": "admin"}).status_code == 200
    assert len(security(other)) == 1
    assert owner.patch(f"{M}/members/{other.id}", {"trust": "member"}).status_code == 200
    assert security(other) == []  # fails closed


# --- a policy change made by an agent ----------------------------------------------------


def test_a_seat_reset_by_an_agent_tells_the_owners(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    admin = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    pid = project_id(migrated)
    with events.transaction(migrated) as conn:
        conn.execute(
            update(t.project).where(t.project.c.id == pid).values(contract_arbiter=reviewer.id)
        )
        actor_row = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == admin.id)
        ).scalar_one()
        removed = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == reviewer.id)
        ).one()
        seats.reset(conn, pid, removed, Actor(membership_id=actor_row))
    for human in (owner, other):
        [data] = records_of(migrated, human.id, security_events.POLICY_BY_AGENT)
        assert (data["actor"], data["fields"]) == (admin.id, ["contract_arbiter"])
    title = f"{agent_handle(migrated, admin.id)} changed the policy of Maity: contract_arbiter"
    assert [i["title"] for i in security(other)].count(title) == 1


def test_a_policy_change_by_a_human_tells_nobody(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    changed = owner.patch(M, {"policy": {"badge": "members"}})
    assert changed.status_code == 200, changed.text
    assert records_of(migrated, other.id, security_events.POLICY_BY_AGENT) == []


# --- an agent without its sandbox --------------------------------------------------------


def sandbox_records(s: Setup) -> list[dict[str, Any]]:
    return records_of(s.engine, s.owner.id, security_events.SANDBOX)


def test_running_without_the_sandbox_tells_the_owner_once_per_episode(
    placement_setup: Setup,
) -> None:
    """One record per unsandboxed episode (§15.7), which spans generations; the episode's
    inbox notice is tests/test_unsandboxed_notice.py."""
    s = placement_setup
    body = placed(s)
    assert report(s, body, 1, detail="sandbox_unavailable").status_code == 200
    assert (
        report(s, body, 2, detail="sandbox_unavailable", since="2026-10-22T13:05:00Z").status_code
        == 200
    )
    assert report(s, body, 3, state="exited", reason="network").status_code == 200
    assert (
        report(s, body, 4, detail="sandbox_unavailable", since="2026-10-22T13:10:00Z").status_code
        == 200
    )
    assert len(sandbox_records(s)) == 1  # a restart within the episode says it once
    [item] = security(s.owner)
    assert (
        item["title"]
        == f"{agent_handle(s.engine, s.agent.id)} runs without its sandbox on home-laptop"
    )
    restarted = s.owner.post(f"{M}/placements/{body['id']}/restart").json()
    assert restarted["generation"] == 2
    assert (
        report(
            s, restarted, 5, detail="sandbox_unavailable", since="2026-10-22T13:20:00Z"
        ).status_code
        == 200
    )
    assert [r["generation"] for r in sandbox_records(s)] == [1]  # the same episode
    assert (
        report(s, restarted, 6, since="2026-10-22T13:25:00Z").status_code == 200
    )  # with its sandbox: the episode ends
    assert (
        report(
            s, restarted, 7, detail="sandbox_unavailable", since="2026-10-22T13:30:00Z"
        ).status_code
        == 200
    )
    assert [r["generation"] for r in sandbox_records(s)] == [1, 2]


def test_running_with_the_sandbox_tells_nobody(placement_setup: Setup) -> None:
    s = placement_setup
    body = placed(s)
    assert report(s, body, 1).status_code == 200
    assert sandbox_records(s) == []


# --- the mail ----------------------------------------------------------------------------


def _record(engine: Engine, owner: Any, agent: Any, kind: str) -> None:
    pid = project_id(engine)
    data = {
        security_events.LEAKED: {
            "credential_id": agent.credential_id,
            "agent_id": agent.id,
            "projects": [pid],
        },
        security_events.TRUST_RAISED: {
            "project_id": pid,
            "member_id": agent.id,
            "old": "member",
            "new": "admin",
            "by": None,
        },
        security_events.POLICY_BY_AGENT: {
            "project_id": pid,
            "seq": 1,
            "actor": agent.id,
            "fields": ["coordinator"],
        },
        security_events.SANDBOX: {
            "project_id": pid,
            "placement_id": "plc-x",
            "generation": 1,
            "agent_id": agent.id,
            "runner_id": "rnr-gone",  # a runner no longer there reads as its id
        },
    }[kind]
    with engine.begin() as conn:
        records.write(conn, owner.id, kind, data)


@pytest.mark.parametrize("kind", security_events.KINDS)
def test_each_is_notification_mail_by_the_security_mode(
    make_client: ClientFactory, migrated: Engine, at: Any, kind: str
) -> None:
    owner, agent = setup(make_client, migrated)
    _record(migrated, owner, agent, kind)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)  # the notification budget, not the security one
    [item] = security(owner)
    assert mail.subject.endswith(item["title"])
    assert item["url"] in mail.body
    assert "Stop these mails (security): https://hub.example/mail/unsubscribe/" in mail.body
    # Only the sign-in alert of the set-up's session is security mail: never this item.
    assert not any(
        item["title"] in r.subject for r in outbox_rows(migrated) if r.kind == "security"
    )
    at(minutes=10)
    run(migrated)
    assert len(notifications(migrated)) == 1  # once


def test_the_security_mode_off_mails_none_and_the_bell_still_lists_it(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    assert owner.patch(S, {"email": {"kinds": {"security": {"mode": "off"}}}}).status_code == 200
    _record(migrated, owner, agent, security_events.SANDBOX)
    at(minutes=3)
    run(migrated)
    assert notifications(migrated) == []
    assert len(security(owner)) == 1  # the bell lists it whatever the mail mode


# --- the pinned block, the export, an organisation's invitation (review of #2582) ---------


def test_records_that_no_longer_reach_the_human_take_no_place_in_the_pinned_block(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, _ = setup(make_client, migrated)
    with migrated.begin() as conn:
        records.write(conn, owner.id, "second_factor_changed", {"change": "disabled", "by": "x"})
    at(minutes=1)
    gone = {"project_id": "prj-gone", "member_id": "agt-x", "old": None, "new": "admin"}
    with migrated.begin() as conn:
        for _ in range(60):  # newer than the alert, and more than the block's 50
            records.write(conn, owner.id, security_events.TRUST_RAISED, gone)
    answer = owner.get("/me/notifications").json()
    assert [i["title"] for i in answer["pinned"]] == ["Two-factor sign-in turned off"]
    assert answer["counts"]["security"] == 1


def _export(who: flow.Human) -> dict[str, dict[str, Any]]:
    from maity_hub.routes import me

    me.EXPORTS.reset()
    response = who.get("/me/export")
    assert response.status_code == 200, response.text
    return {r["type"]: r["data"] for r in response.json()["account_records"]}


def test_the_export_names_nobody_elses_member_and_follows_the_recipient_rule(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    owner, agent = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    assert owner.patch(f"{M}/members/{agent.id}", {"trust": "admin"}).status_code == 200
    shown = _export(other)[security_events.TRUST_RAISED]
    assert shown == {"project_id": project_id(migrated), "old": "member", "new": "admin"}
    # demoted, the export drops it as the bell does
    assert owner.patch(f"{M}/members/{other.id}", {"trust": "member"}).status_code == 200
    assert security_events.TRUST_RAISED not in _export(other)


def test_an_organisation_owner_by_invitation_is_told_to_the_projects_other_owners(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_orgs import make_org

    owner = flow.human(make_client, migrated)
    make_org(owner)
    made = owner.post("/projects", {"slug": "shop", "name": "Shop", "owner": "oz-team"})
    assert made.status_code in (200, 201), made.text
    other = flow.human(make_client, migrated, "grace")
    shop = project_id(migrated, "shop")
    factory.membership(migrated, shop, role="coder", trust="owner", human_id=other.id)
    guest = flow.human(make_client, migrated, "guest")
    invited = owner.post("/orgs/oz-team/members/invitations", {"handle": "guest", "role": "owner"})
    assert invited.status_code == 202, invited.text
    [pending] = guest.get("/requests").json()["items"]
    assert guest.post(f"/requests/{pending['id']}/answer", {"reply_id": "go"}).status_code == 200
    [data] = records_of(migrated, other.id, security_events.TRUST_RAISED)
    assert (data["project_id"], data["member_id"], data["new"], data["by"]) == (
        shop,
        guest.id,
        "owner",
        owner.id,
    )
    assert records_of(migrated, owner.id, security_events.TRUST_RAISED) == []  # the inviter
    assert records_of(migrated, guest.id, security_events.TRUST_RAISED) == []  # the invited


# --- the lock order, the cost of a read, the queued mail (review round 2 of #2582) ---------


def test_an_organisation_owner_is_told_after_every_project_is_locked(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hub locks projects before humans: made an owner of an organisation with two
    projects, every project is locked before any human row, and each human row is first
    locked in the order of their ids, not project by project: the recipients'
    (`records.write`) and the incoming owner's, whose start tabs are written while their
    membership is made (`start_tabs.membership_made`), alike."""
    from maity_hub import org_projects, start_tabs
    from tests.test_orgs import make_org

    owner = flow.human(make_client, migrated)
    make_org(owner)
    for slug in ("shop", "store"):
        made = owner.post("/projects", {"slug": slug, "name": slug, "owner": "oz-team"})
        assert made.status_code in (200, 201), made.text
    people = [flow.human(make_client, migrated, h) for h in ("grace", "heidi", "ivan")]
    # The invited one has the highest id: a lock of their row taken while their first
    # membership is made, ahead of the recipients', is out of order whatever ids are drawn.
    *told, guest = sorted(people, key=lambda h: h.id)
    for slug in ("shop", "store"):
        for human in told:
            factory.membership(
                migrated, project_id(migrated, slug), role="coder", trust="owner", human_id=human.id
            )
    invited = owner.post(
        "/orgs/oz-team/members/invitations", {"handle": guest.handle, "role": "owner"}
    )
    assert invited.status_code == 202, invited.text
    [pending] = guest.get("/requests").json()["items"]

    locks: list[tuple[str, str]] = []
    project_lock, human_lock = events.lock_project, records.lock_human
    tabs_lock = start_tabs.membership_made

    def locking_project(conn: Any, key: str) -> Any:
        locks.append(("project", key))
        return project_lock(conn, key)

    def locking_human(conn: Any, key: str) -> None:
        locks.append(("human", key))
        human_lock(conn, key)

    def locking_tabs(conn: Any, key: str, project: str) -> None:
        locks.append(("human", key))  # its `SELECT … FOR UPDATE` of the human's row
        tabs_lock(conn, key, project)

    monkeypatch.setattr(events, "lock_project", locking_project)
    monkeypatch.setattr(org_projects, "lock_project", locking_project)
    monkeypatch.setattr(records, "lock_human", locking_human)
    monkeypatch.setattr(start_tabs, "membership_made", locking_tabs)
    assert guest.post(f"/requests/{pending['id']}/answer", {"reply_id": "go"}).status_code == 200
    projects = {project_id(migrated, s) for s in ("shop", "store")}
    # From the first lock of one of the organisation's projects on: both projects before any
    # human, no project but those (held already) after, and every human first locked in
    # ascending order of ids, the incoming owner among them.
    start = next(i for i, (kind, key) in enumerate(locks) if kind == "project" and key in projects)
    tail = locks[start:]
    first_human = next(i for i, (kind, _) in enumerate(tail) if kind == "human")
    assert {key for kind, key in tail[:first_human] if kind == "project"} >= projects, locks
    assert {key for kind, key in tail[first_human:] if kind == "project"} <= projects, locks
    in_order: list[str] = []
    for kind, key in tail:
        if kind == "human" and key not in in_order:
            in_order.append(key)
    assert in_order == sorted(in_order), locks
    assert {guest.id, *(h.id for h in told)} <= set(in_order), locks
    for human in told:
        assert len(records_of(migrated, human.id, security_events.TRUST_RAISED)) == 2


def test_a_project_moved_to_an_organisation_tells_each_new_owner_of_the_others(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Every owner the project gains is one before any raise is told, so each hears of the
    others whatever the order of their ids, not only the ones whose id sorts before."""
    from tests.test_orgs import add_member, team

    owner = flow.human(make_client, migrated)
    org, people = team(make_client, migrated, owner)
    third = flow.human(make_client, migrated, "team-owner3")
    add_member(migrated, org["id"], third.id, "owner")
    flow.project(owner, "shop")
    moved = owner.post("/projects/maintainer/shop/transfer", {"to": org["id"]})
    assert moved.status_code == 200, moved.text
    second = people["owner2"]
    for human, other in ((second, third), (third, second)):
        [data] = records_of(migrated, human.id, security_events.TRUST_RAISED)
        assert (data["member_id"], data["by"]) == (other.id, owner.id)
    assert records_of(migrated, owner.id, security_events.TRUST_RAISED) == []  # who moved it


def _bell_statements(engine: Engine, who: flow.Human) -> int:
    from tests.statements import count_statements

    def read() -> None:
        assert who.get("/me/notifications", params={"limit": 50}).status_code == 200

    return count_statements(engine, read, async_engines=False)


@flat_rows("/me/notifications")
def test_the_bell_reads_the_security_events_of_a_project_in_the_same_statements_for_more(
    make_client: ClientFactory, migrated: Engine, at: Any
) -> None:
    """Whether each security event of a project still reaches the human, and the names in
    its title, are read for the whole batch of records, not per record: 60 and 120 of them
    (above a page and the pinned block both times) cost the same statements."""
    owner, agent = setup(make_client, migrated)

    def write(rounds: int) -> None:
        for _ in range(rounds):
            for kind in security_events.KINDS:
                _record(migrated, owner, agent, kind)

    write(15)
    _bell_statements(migrated, owner)  # the first read of a session does one-time work
    few = _bell_statements(migrated, owner)
    write(15)
    many = _bell_statements(migrated, owner)
    assert many == few, (few, many)
    pinned = owner.get("/me/notifications").json()["pinned"]
    assert len(pinned) == 50 and {i["kind"] for i in pinned} == {"security"}


@pytest.mark.parametrize("demoted", [False, True])
def test_a_queued_mail_of_an_event_that_no_longer_reaches_the_human_goes_back(
    make_client: ClientFactory, migrated: Engine, at: Any, demoted: bool
) -> None:
    """A notification mail that waited in the outbox is looked at again before it is sent: a
    trust raise told to an owner who was demoted since is not mailed, as the bell no longer
    lists it, and the mail's items go back to the mailer, which finds nothing to mail."""
    from tests.test_mail_quotes import _deliver

    owner, _ = setup(make_client, migrated)
    other = co_owner(make_client, migrated)
    pid = project_id(migrated)
    raised = {"project_id": pid, "member_id": other.id, "old": "member", "new": "owner", "by": None}
    with migrated.begin() as conn:
        records.write(conn, owner.id, security_events.TRUST_RAISED, raised)
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    if demoted:
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.project_id == pid, t.membership.c.human_id == owner.id)
                .values(trust="member")
            )
    after, _ = _deliver(migrated, mail.id)
    assert after.status == ("dropped" if demoted else "sent")
    at(minutes=10)
    run(migrated)
    assert notifications(migrated) == []  # not mailed again, nor rebuilt without it


@pytest.mark.parametrize("mixed", [False, True])
def test_a_queued_mail_whose_record_is_gone_is_not_sent(
    make_client: ClientFactory, migrated: Engine, at: Any, mixed: bool
) -> None:
    """Retention may delete a record while its mail waits: a mail whose records cannot all be
    found again is not sent, even when the records left would pass, and its items go back to
    the mailer, which mails what is still there (`mixed`) and nothing that is gone."""
    from maity_hub.notifications import quotes
    from tests.test_mail_quotes import _deliver, _sent_marks

    owner, _ = setup(make_client, migrated)
    pid = project_id(migrated)
    handles = ["grace", "heidi"] if mixed else ["grace"]
    others = [co_owner(make_client, migrated, h) for h in handles]
    numbers = []
    with migrated.begin() as conn:
        for other in others:
            raised = {
                "project_id": pid,
                "member_id": other.id,
                "old": "member",
                "new": "owner",
                "by": None,
            }
            numbers.append(records.write(conn, owner.id, security_events.TRUST_RAISED, raised))
    at(minutes=3)
    run(migrated)
    [mail] = notifications(migrated)
    keys = {f"r:{n}" for n in numbers}
    assert set(str(mail.headers[quotes.ITEMS_MARK]).split()) == keys  # one mail, every item
    gone, *kept = numbers
    with migrated.begin() as conn:  # as the retention sweep deletes it
        conn.execute(t.account_record.delete().where(t.account_record.c.n == gone))
    after, server = _deliver(migrated, mail.id)
    assert after.status == "dropped"
    assert server.data == b""  # nothing went to the server
    assert not keys & _sent_marks(migrated, owner.id)  # given back
    at(minutes=10)
    run(migrated)
    rebuilt = notifications(migrated)
    assert [set(str(r.headers[quotes.ITEMS_MARK]).split()) for r in rebuilt] == (
        [{f"r:{n}" for n in kept}] if mixed else []
    )
