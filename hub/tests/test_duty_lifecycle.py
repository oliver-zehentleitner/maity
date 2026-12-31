"""The calendar's lifecycle hooks, C3b (docs/api.md §21.4): leaving, isolation (and lift),
demotion to `guest` (and raising back), handover across replacing instances, and dormancy."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.duties import worker
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_duties import BASE, body, create, kinds

DUE = timedelta(minutes=60)


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(second=0, microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, now: list[datetime]) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def occurrences(engine: Engine, duty_id: str | None = None) -> list[Any]:
    with engine.connect() as conn:
        q = select(t.duty_occurrence).order_by(t.duty_occurrence.c.due_at, t.duty_occurrence.c.id)
        if duty_id is not None:
            q = q.where(t.duty_occurrence.c.duty_id == duty_id)
        return list(conn.execute(q).all())


def at(now: list[datetime], delta: timedelta, engine: Engine) -> None:
    now[0] = now[0] + delta
    worker.sweep(engine)


def online_agent(make_client: ClientFactory, owner: flow.Human, **kwargs: Any) -> flow.Agent:
    a = flow.agent(make_client, owner, **kwargs)
    assert a.resume().status_code == 200
    return a


def add_human(
    make_client: ClientFactory, engine: Engine, handle: str, trust: str = "admin"
) -> flow.Human:
    person = flow.human(make_client, engine, handle)
    with engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(engine, project_id, trust, human_id=person.id, last_seen_at=clock.now())
    return person


# --- Leaving (§21.4) --------------------------------------------------------------------------


def test_leaving_disables_duties_skips_pending_reoffers_role_and_resets_escalate_to(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    leaver = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    other = flow.agent(make_client, owner, role="reviewer")

    member_duty = create(owner, body(leaver.id, now, title="Leaver member duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Coder role duty", owner="role:coder")
    ).json()
    watched_duty = create(
        owner, body(other.id, now, title="Watched duty", escalate_to=leaver.id)
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    taken = leaver.post(f"{BASE}/duty-occurrences/{role_occ.id}/take")
    assert taken.status_code == 200, taken.text

    removed = owner.delete(f"{BASE}/members/{leaver.id}")
    assert removed.status_code == 200, removed.text

    # Member duty is disabled (by: null, duty_changed).
    d_after = owner.get(f"{BASE}/duties/{member_duty['id']}").json()
    assert d_after["enabled"] is False
    assert d_after["next_due_at"] is None
    disabled_events = [
        e
        for e in kinds(migrated, "duty_changed")
        if e.payload["duty_id"] == member_duty["id"] and e.payload["change"] == "disabled"
    ]
    assert len(disabled_events) == 1
    assert disabled_events[0].payload["by"] is None
    assert disabled_events[0].payload["fields"] == []
    assert disabled_events[0].payload["reason"] is None

    # Pending occurrence of leaver's member duty ended skipped (member_removed).
    [member_occ] = occurrences(migrated, member_duty["id"])
    assert member_occ.state == "skipped"
    assert member_occ.closed["by"] is None
    assert member_occ.closed["reason"] == "member_removed"
    skipped_events = [
        e for e in kinds(migrated, "duty_skipped") if e.payload["occurrence"] == member_occ.id
    ]
    assert len(skipped_events) == 1
    assert skipped_events[0].payload["reason"] == "member_removed"
    assert skipped_events[0].payload["by"] is None

    # Held role-duty occurrence went back on offer, leaving leaver out.
    [role_occ_after] = occurrences(migrated, role_duty["id"])
    assert role_occ_after.state == "pending"
    assert role_occ_after.holder_member_id is None
    assert role_occ_after.offered_to == [peer.id]
    offered_events = [
        e for e in kinds(migrated, "duty_offered") if e.payload["occurrence"] == role_occ.id
    ]
    assert len(offered_events) == 2
    assert offered_events[-1].audience == [f"member:{peer.id}"]

    # escalate_to reset to reports_to (by: null, duty_changed).
    w_after = owner.get(f"{BASE}/duties/{watched_duty['id']}").json()
    assert w_after["escalate_to"] == "reports_to"
    reset_events = [
        e
        for e in kinds(migrated, "duty_changed")
        if e.payload["duty_id"] == watched_duty["id"] and e.payload["change"] == "updated"
    ]
    assert len(reset_events) == 1
    assert reset_events[0].payload["by"] is None
    assert reset_events[0].payload["fields"] == ["escalate_to"]


def test_leaving_as_last_role_member_reoffers_and_escalates_nobody_available(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    solo = flow.agent(make_client, owner, role="coder")
    role_duty = create(
        owner, body("role:coder", now, title="Solo coder duty", owner="role:coder")
    ).json()
    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert solo.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    assert owner.delete(f"{BASE}/members/{solo.id}").status_code == 200

    [occ_after] = occurrences(migrated, role_duty["id"])
    assert occ_after.holder_member_id is None
    assert occ_after.offered_to == []
    assert occ_after.escalated_at is not None
    esc = [e for e in kinds(migrated, "duty_escalated") if e.payload["occurrence"] == role_occ.id]
    assert len(esc) == 1
    assert esc[0].payload["reason"] == "nobody_available"


def test_human_leaving_resets_escalate_to_on_member_and_role_duties(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    co_admin = add_human(make_client, migrated, "coadmin", trust="admin")
    agent = flow.agent(make_client, co_admin, role="coder")

    member_duty = create(
        co_admin, body(agent.id, now, title="Owned by co_admin", escalate_to=co_admin.id)
    ).json()
    role_duty = create(
        owner,
        body(
            "role:coder",
            now,
            title="Role escalating to co_admin",
            owner="role:coder",
            escalate_to=co_admin.id,
        ),
    ).json()

    assert co_admin.delete(f"{BASE}/members/{co_admin.id}").status_code == 200

    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["escalate_to"] == "reports_to"
    assert owner.get(f"{BASE}/duties/{role_duty['id']}").json()["escalate_to"] == "reports_to"


def test_agent_profile_deletion_triggers_leaving_hooks(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    leaver = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    member_duty = create(owner, body(leaver.id, now, title="Profile delete duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Role for profile delete", owner="role:coder")
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert leaver.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    deleted = owner.delete(f"/agents/{leaver.id}?cascade=true")
    assert deleted.status_code == 200, deleted.text

    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["enabled"] is False
    [member_occ] = occurrences(migrated, member_duty["id"])
    assert member_occ.state == "skipped" and member_occ.closed["reason"] == "member_removed"
    [role_occ_after] = occurrences(migrated, role_duty["id"])
    assert role_occ_after.holder_member_id is None
    assert role_occ_after.offered_to == [peer.id]


def test_admin_agent_removal_triggers_leaving_hooks(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    leaver = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    member_duty = create(owner, body(leaver.id, now, title="Admin-removed duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Role admin-removed", owner="role:coder")
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert leaver.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    removed = admin_agent.delete(f"{BASE}/members/{leaver.id}")
    assert removed.status_code == 202, removed.text
    req_id = removed.json()["id"]
    answered = owner.post(f"{BASE}/requests/{req_id}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text

    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["enabled"] is False
    [member_occ] = occurrences(migrated, member_duty["id"])
    assert member_occ.state == "skipped" and member_occ.closed["reason"] == "member_removed"
    [role_occ_after] = occurrences(migrated, role_duty["id"])
    assert role_occ_after.holder_member_id is None
    assert role_occ_after.offered_to == [peer.id]


# --- Isolation and lift (§21.4) ---------------------------------------------------------------


def test_isolation_pauses_duties_skips_pending_reoffers_role_keeps_escalate_to_and_lift_resumes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    target = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    other = flow.agent(make_client, owner, role="reviewer")

    member_duty = create(owner, body(target.id, now, title="Isolated member duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Role during isolation", owner="role:coder")
    ).json()
    watched_duty = create(
        owner,
        body(
            other.id,
            now,
            title="Escalates to isolated",
            escalate_to=target.id,
            escalate_after=1,
            remind_minutes=15,
        ),
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert target.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    iso = owner.post(f"{BASE}/members/{target.id}/isolate", {"reason": "quarantine"})
    assert iso.status_code == 200, iso.text

    # Member duty stays enabled, paused (next_due_at is None).
    d_paused = owner.get(f"{BASE}/duties/{member_duty['id']}").json()
    assert d_paused["enabled"] is True
    assert d_paused["next_due_at"] is None

    # Pending occurrence of target's member duty skipped (member_isolated).
    [m_occ] = occurrences(migrated, member_duty["id"])
    assert m_occ.state == "skipped"
    assert m_occ.closed["by"] is None
    assert m_occ.closed["reason"] == "member_isolated"

    # Held role-duty occurrence goes back on offer, leaving target out.
    [r_occ] = occurrences(migrated, role_duty["id"])
    assert r_occ.holder_member_id is None
    assert r_occ.offered_to == [peer.id]

    # escalate_to is NOT reset on isolation, and is passed over at escalation while isolated.
    w_during = owner.get(f"{BASE}/duties/{watched_duty['id']}").json()
    assert w_during["escalate_to"] == target.id
    at(now, timedelta(minutes=15), migrated)
    esc = [
        e for e in kinds(migrated, "duty_escalated") if e.payload["duty_id"] == watched_duty["id"]
    ]
    assert len(esc) == 1
    assert f"member:{target.id}" not in esc[0].audience
    assert f"member:{owner.id}" in esc[0].audience

    # Multiple days pass while isolated: no new occurrence opens for target's member duty.
    at(now, timedelta(days=2), migrated)
    assert len(occurrences(migrated, member_duty["id"])) == 1

    # Lift isolation: duty counts due times again from the lift (no catch-up for past days).
    lifted = owner.delete(f"{BASE}/members/{target.id}/isolate")
    assert lifted.status_code == 200, lifted.text
    d_resumed = owner.get(f"{BASE}/duties/{member_duty['id']}").json()
    assert d_resumed["enabled"] is True
    assert d_resumed["next_due_at"] is not None
    next_due = clock.parse_rfc3339(d_resumed["next_due_at"])
    assert next_due > now[0]

    worker.sweep(migrated)
    assert len(occurrences(migrated, member_duty["id"])) == 1
    at(now, (next_due - now[0]) + timedelta(minutes=1), migrated)
    all_member_occs = occurrences(migrated, member_duty["id"])
    assert len(all_member_occs) == 2
    assert all_member_occs[-1].state == "pending"
    assert all_member_occs[-1].missed_slots == 0


def test_owner_leaving_isolates_their_agent_and_triggers_duty_hooks(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    # Under default agent_owners="members", when a human leaves the project their agents
    # are isolated via agent_owners.human_left -> isolation.isolate (§6.2).
    colleague = add_human(make_client, migrated, "colleague_iso", trust="admin")
    their_agent = online_agent(make_client, colleague, role="coder")
    kept = online_agent(make_client, owner, role="coder")
    member_duty = create(colleague, body(their_agent.id, now, title="Colleague agent duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Role with colleague agent", owner="role:coder")
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert their_agent.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    # Colleague leaves: their_agent is isolated by the hub.
    assert colleague.delete(f"{BASE}/members/{colleague.id}").status_code == 200

    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["enabled"] is True
    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["next_due_at"] is None
    [m_occ] = occurrences(migrated, member_duty["id"])
    assert m_occ.state == "skipped" and m_occ.closed["reason"] == "member_isolated"
    [r_occ] = occurrences(migrated, role_duty["id"])
    assert r_occ.holder_member_id is None
    assert r_occ.offered_to == [kept.id]


# --- Demotion to guest and raising back (§21.4) -----------------------------------------------


def test_demotion_to_guest_pauses_skips_reoffers_resets_escalate_to_and_raise_resumes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    target = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    other = flow.agent(make_client, owner, role="reviewer")

    member_duty = create(owner, body(target.id, now, title="Demoted member duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Role on demotion", owner="role:coder")
    ).json()
    watched_duty = create(
        owner, body(other.id, now, title="Escalates to demoted", escalate_to=target.id)
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert target.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    demoted = owner.patch(f"{BASE}/members/{target.id}", {"trust": "guest"})
    assert demoted.status_code == 200, demoted.text

    d_paused = owner.get(f"{BASE}/duties/{member_duty['id']}").json()
    assert d_paused["enabled"] is True
    assert d_paused["next_due_at"] is None

    [m_occ] = occurrences(migrated, member_duty["id"])
    assert m_occ.state == "skipped"
    assert m_occ.closed["by"] is None
    assert m_occ.closed["reason"] == "member_guest"

    [r_occ] = occurrences(migrated, role_duty["id"])
    assert r_occ.holder_member_id is None
    assert r_occ.offered_to == [peer.id]

    w_after = owner.get(f"{BASE}/duties/{watched_duty['id']}").json()
    assert w_after["escalate_to"] == "reports_to"
    reset_events = [
        e
        for e in kinds(migrated, "duty_changed")
        if e.payload["duty_id"] == watched_duty["id"] and e.payload["change"] == "updated"
    ]
    assert len(reset_events) == 1
    assert reset_events[0].payload["by"] is None
    assert reset_events[0].payload["fields"] == ["escalate_to"]

    at(now, timedelta(days=2), migrated)
    assert len(occurrences(migrated, member_duty["id"])) == 1

    raised = owner.patch(f"{BASE}/members/{target.id}", {"trust": "member"})
    assert raised.status_code == 200, raised.text
    d_resumed = owner.get(f"{BASE}/duties/{member_duty['id']}").json()
    assert d_resumed["enabled"] is True
    assert d_resumed["next_due_at"] is not None
    next_due = clock.parse_rfc3339(d_resumed["next_due_at"])
    assert next_due > now[0]

    worker.sweep(migrated)
    assert len(occurrences(migrated, member_duty["id"])) == 1
    at(now, (next_due - now[0]) + timedelta(minutes=1), migrated)
    all_occs = occurrences(migrated, member_duty["id"])
    assert len(all_occs) == 2
    assert all_occs[-1].state == "pending"
    assert all_occs[-1].missed_slots == 0


def test_human_demoted_to_guest_resets_escalate_to(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    co_admin = add_human(make_client, migrated, "coadming", trust="admin")
    role_duty = create(
        owner,
        body(
            "role:coder",
            now,
            title="Role human guest",
            owner="role:coder",
            escalate_to=co_admin.id,
        ),
    ).json()

    assert owner.patch(f"{BASE}/members/{co_admin.id}", {"trust": "guest"}).status_code == 200
    assert owner.get(f"{BASE}/duties/{role_duty['id']}").json()["escalate_to"] == "reports_to"


def test_admin_agent_demotion_to_guest_triggers_duty_hooks(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    target = online_agent(make_client, owner, role="coder")
    peer = online_agent(make_client, owner, role="coder")
    member_duty = create(owner, body(target.id, now, title="Admin demote duty")).json()
    role_duty = create(
        owner, body("role:coder", now, title="Admin demote role", owner="role:coder")
    ).json()

    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert target.post(f"{BASE}/duty-occurrences/{role_occ.id}/take").status_code == 200

    res = admin_agent.patch(f"{BASE}/members/{target.id}", {"trust": "guest"})
    assert res.status_code == 200, res.text

    [m_occ] = occurrences(migrated, member_duty["id"])
    assert m_occ.state == "skipped" and m_occ.closed["reason"] == "member_guest"
    [r_occ] = occurrences(migrated, role_duty["id"])
    assert r_occ.holder_member_id is None and r_occ.offered_to == [peer.id]


def test_combined_isolation_and_guest_resumes_only_when_both_end(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    target = online_agent(make_client, owner, role="coder")
    member_duty = create(owner, body(target.id, now, title="Both paused")).json()

    assert owner.post(f"{BASE}/members/{target.id}/isolate", {"reason": "r"}).status_code == 200
    assert owner.patch(f"{BASE}/members/{target.id}", {"trust": "guest"}).status_code == 200

    # Lifting isolation while still guest keeps duties paused.
    assert owner.delete(f"{BASE}/members/{target.id}/isolate").status_code == 200
    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["next_due_at"] is None

    # Re-isolate, then raise trust while still isolated: still paused.
    assert owner.post(f"{BASE}/members/{target.id}/isolate", {"reason": "r2"}).status_code == 200
    assert owner.patch(f"{BASE}/members/{target.id}", {"trust": "member"}).status_code == 200
    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["next_due_at"] is None

    # Lifting isolation now resumes duties.
    assert owner.delete(f"{BASE}/members/{target.id}/isolate").status_code == 200
    assert owner.get(f"{BASE}/duties/{member_duty['id']}").json()["next_due_at"] is not None


# --- Handover (§6.17, §21.4) ------------------------------------------------------------------


def test_handover_routes_reminders_to_replacing_instance_and_shows_in_packet(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    inst_a = flow.agent(make_client, owner, role="coder")
    assert (
        owner.patch(f"{BASE}/members/{inst_a.id}", {"team": {"max_instances": 3}}).status_code
        == 200
    )
    assert inst_a.resume().status_code == 200
    inst_c = flow.agent(make_client, owner, agent={"id": inst_a.id}, new_instance=True)
    assert inst_c.resume().status_code == 200

    duty = create(owner, body(inst_a.id, now, title="Handover duty")).json()
    at(now, DUE, migrated)
    [occ] = occurrences(migrated, duty["id"])
    first_due = kinds(migrated, "duty_due")[-1]

    # Bind occurrence to inst_a and mark inst_a as having acknowledged attempt 0.
    with migrated.begin() as conn:
        conn.execute(
            update(t.duty_occurrence)
            .where(t.duty_occurrence.c.id == occ.id)
            .values(holder_instance=inst_a.instance)
        )
        cred_a = conn.execute(
            select(t.instance_attachment.c.credential_id).where(
                t.instance_attachment.c.instance == inst_a.instance
            )
        ).scalar_one()
        ses_a = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == cred_a, t.agent_session.c.live.is_(True)
            )
        ).scalar_one()
        conn.execute(
            update(t.agent_session_project)
            .where(t.agent_session_project.c.session_id == ses_a)
            .values(acknowledged_seq=first_due.seq)
        )

    # Handover: inst_b replaces inst_a (§6.17).
    inst_b = flow.agent(make_client, owner, agent={"id": inst_a.id}, replaces=inst_a.instance)
    assert inst_b.instance != inst_a.instance and inst_b.instance != inst_c.instance

    # inst_b finds the open occurrence in its resume packet (§21.4, §21.5).
    pkt = inst_b.resume().json()
    assert [d["occurrence"] for d in pkt["duties"]["due"]] == [occ.id]

    # Reminder attempt 1 resolves along the handover chain to inst_b (not inst_c).
    at(now, timedelta(minutes=30), migrated)
    rem = kinds(migrated, "duty_due")[-1]
    assert rem.payload["attempt"] == 1
    assert rem.audience == [f"instance:{inst_a.id}#{inst_b.instance}"]
    [occ_after] = occurrences(migrated, duty["id"])
    assert occ_after.holder_instance == inst_b.instance


# --- Dormancy (§6.18, §21.4) ------------------------------------------------------------------


def test_dormant_instance_reminder_falls_back_to_member_and_all_dormant_excludes_from_role_offer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    inst_a = flow.agent(make_client, owner, role="coder")
    assert (
        owner.patch(f"{BASE}/members/{inst_a.id}", {"team": {"max_instances": 3}}).status_code
        == 200
    )
    assert inst_a.resume().status_code == 200
    inst_c = flow.agent(make_client, owner, agent={"id": inst_a.id}, new_instance=True)
    assert inst_c.resume().status_code == 200
    peer = online_agent(make_client, owner, role="coder")

    # 1. Reminder to a dormant holding instance falls back to member: (never waking inst_a).
    duty = create(owner, body(inst_a.id, now, title="Dormant reminder duty")).json()
    at(now, DUE, migrated)
    [occ] = occurrences(migrated, duty["id"])
    first_due = kinds(migrated, "duty_due")[-1]
    with migrated.begin() as conn:
        conn.execute(
            update(t.duty_occurrence)
            .where(t.duty_occurrence.c.id == occ.id)
            .values(holder_instance=inst_a.instance)
        )
        conn.execute(update(t.agent_session_project).values(acknowledged_seq=first_due.seq))

    put_a = owner.patch(
        f"{BASE}/members/{inst_a.id}", {"dormant": True, "instance": inst_a.instance}
    )
    assert put_a.status_code == 200, put_a.text

    at(now, timedelta(minutes=30), migrated)
    rem = kinds(migrated, "duty_due")[-1]
    assert rem.payload["attempt"] == 1
    assert rem.audience == [f"member:{inst_a.id}"]
    [occ_after] = occurrences(migrated, duty["id"])
    assert occ_after.holder_instance != inst_a.instance

    # 2. Put inst_c dormant too -> every instance dormant -> member is limited ->
    #    role duty offer leaves dormbot out, offering only to peer.
    put_c = owner.patch(
        f"{BASE}/members/{inst_a.id}", {"dormant": True, "instance": inst_c.instance}
    )
    assert put_c.status_code == 200, put_c.text

    role_duty = create(
        owner, body("role:coder", now, title="Role with dormant member", owner="role:coder")
    ).json()
    assert peer.resume().status_code == 200
    at(now, DUE, migrated)
    [role_occ] = occurrences(migrated, role_duty["id"])
    assert role_occ.offered_to == [peer.id]
    assert inst_a.id not in role_occ.offered_to


def test_all_dormant_member_triggers_cover_for_member_duty(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = online_agent(make_client, owner, role="coder")
    sub = online_agent(make_client, owner, role="coder")
    assert (
        owner.patch(
            f"{BASE}/members/{covered.id}",
            {
                "availability_policy": {
                    "on_unavailable": "substitute",
                    "substitutes": [sub.id],
                    "grace_minutes": 0,
                }
            },
        ).status_code
        == 200
    )

    duty = create(owner, body(covered.id, now, title="Dormant covered duty")).json()
    at(now, DUE, migrated)
    [occ] = occurrences(migrated, duty["id"])

    # Put covered's only instance dormant -> limited -> cover moves pending occurrence to sub.
    assert sub.resume().status_code == 200
    put = owner.patch(
        f"{BASE}/members/{covered.id}", {"dormant": True, "instance": covered.instance}
    )
    assert put.status_code == 200, put.text

    [occ_after] = occurrences(migrated, duty["id"])
    with migrated.connect() as conn:
        sub_mid = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == sub.id)
        ).scalar_one()
    assert occ_after.holder_member_id == sub_mid
    assert occ_after.cover is not None and occ_after.cover["for"] == covered.id


# --- Review fix-round regressions (P1, P2a, P2b, P2c) -----------------------------------------


@pytest.mark.parametrize("transition", ["remove", "isolate", "guest"])
def test_substitute_lifecycle_reroutes_covered_member_duty_and_clears_covering(
    transition: str,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    covered = online_agent(make_client, owner, role="coder")
    sub1 = online_agent(make_client, owner, role="coder")
    sub2 = online_agent(make_client, owner, role="coder")
    assert (
        owner.patch(
            f"{BASE}/members/{covered.id}",
            {
                "availability_policy": {
                    "on_unavailable": "substitute",
                    "substitutes": [sub1.id, sub2.id],
                    "grace_minutes": 0,
                }
            },
        ).status_code
        == 200
    )

    duty = create(owner, body(covered.id, now, title=f"Covered {transition}")).json()
    at(now, DUE, migrated)
    [occ] = occurrences(migrated, duty["id"])

    # Put covered dormant -> cover starts and hands the pending occurrence to sub1.
    assert sub1.resume().status_code == 200
    assert sub2.resume().status_code == 200
    assert (
        owner.patch(
            f"{BASE}/members/{covered.id}", {"dormant": True, "instance": covered.instance}
        ).status_code
        == 200
    )
    with migrated.connect() as conn:
        covered_mid = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == covered.id)
        ).scalar_one()
        sub1_mid = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == sub1.id)
        ).scalar_one()
        sub2_mid = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == sub2.id)
        ).scalar_one()
    [occ_sub1] = occurrences(migrated, duty["id"])
    assert occ_sub1.holder_member_id == sub1_mid
    assert occ_sub1.cover is not None and occ_sub1.cover["by"] == sub1.id

    def apply_transition(agent: flow.Agent) -> None:
        if transition == "remove":
            assert owner.delete(f"{BASE}/members/{agent.id}").status_code == 200
        elif transition == "isolate":
            assert (
                owner.post(f"{BASE}/members/{agent.id}/isolate", {"reason": "r"}).status_code == 200
            )
        else:
            assert owner.patch(f"{BASE}/members/{agent.id}", {"trust": "guest"}).status_code == 200

    # 1. sub1 transitions while covered is still covered and sub2 is available -> routes to sub2.
    apply_transition(sub1)
    [occ_sub2] = occurrences(migrated, duty["id"])
    assert occ_sub2.state == "pending"
    assert occ_sub2.holder_member_id == sub2_mid
    assert occ_sub2.holder_instance is None
    assert occ_sub2.cover is not None and occ_sub2.cover["by"] == sub2.id
    assert occ_sub2.next_remind_at is not None and occ_sub2.next_remind_at <= now[0]

    # covering stops listing covered under sub1 (for isolate/guest) and lists covered under sub2.
    if transition != "remove":
        sub1_cov = owner.get(f"{BASE}/members/{sub1.id}").json()["covering"]
        assert all(c["member_id"] != covered.id for c in sub1_cov)
    sub2_cov = owner.get(f"{BASE}/members/{sub2.id}").json()["covering"]
    assert any(c["member_id"] == covered.id for c in sub2_cov)

    # Next sweep immediately reminds sub2.
    dues_before = len(kinds(migrated, "duty_due"))
    worker.sweep(migrated)
    dues_after = kinds(migrated, "duty_due")
    assert len(dues_after) == dues_before + 1
    assert dues_after[-1].audience == [f"member:{sub2.id}"]

    # 2. sub2 also transitions with no other substitute available -> returns to owner (covered).
    apply_transition(sub2)
    [occ_owner] = occurrences(migrated, duty["id"])
    assert occ_owner.state == "pending"
    assert occ_owner.holder_member_id == covered_mid
    assert occ_owner.holder_instance is None
    assert occ_owner.cover is None
    assert occ_owner.next_remind_at is not None and occ_owner.next_remind_at <= now[0]

    if transition != "remove":
        sub2_cov_after = owner.get(f"{BASE}/members/{sub2.id}").json()["covering"]
        assert all(c["member_id"] != covered.id for c in sub2_cov_after)

    # Next sweep immediately reminds covered (not stuck silent until expiry).
    dues_before_2 = len(kinds(migrated, "duty_due"))
    worker.sweep(migrated)
    dues_after_2 = kinds(migrated, "duty_due")
    assert len(dues_after_2) == dues_before_2 + 1
    assert dues_after_2[-1].audience == [f"member:{covered.id}"]


def test_substitute_lifecycle_skips_covered_occurrence_when_owner_cannot_hold(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    covered = online_agent(make_client, owner, role="coder")
    sub = online_agent(make_client, owner, role="coder")
    assert (
        owner.patch(
            f"{BASE}/members/{covered.id}",
            {
                "availability_policy": {
                    "on_unavailable": "substitute",
                    "substitutes": [sub.id],
                    "grace_minutes": 0,
                }
            },
        ).status_code
        == 200
    )

    duty = create(owner, body(covered.id, now, title="Neither can hold")).json()
    at(now, DUE, migrated)
    assert sub.resume().status_code == 200
    assert (
        owner.patch(
            f"{BASE}/members/{covered.id}", {"dormant": True, "instance": covered.instance}
        ).status_code
        == 200
    )
    # Mark owner as unable to hold in DB without skipping its already-covered occurrence.
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == covered.id)
            .values(isolated_since=now[0])
        )

    assert owner.post(f"{BASE}/members/{sub.id}/isolate", {"reason": "r"}).status_code == 200
    [occ_after] = occurrences(migrated, duty["id"])
    assert occ_after.state == "skipped"
    assert occ_after.closed["reason"] == "member_isolated"


def test_one_off_duty_past_due_while_paused_disables_on_resume_and_worker_open(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = online_agent(make_client, owner, role="coder")
    due_at = clock.rfc3339(now[0] + timedelta(minutes=20))
    duty = create(
        owner,
        body(agent.id, now, title="One-off paused", schedule={"at": due_at}),
    ).json()

    # 1. Isolate before due_at, advance past due_at, then lift isolation -> disabled by hub.
    assert owner.post(f"{BASE}/members/{agent.id}/isolate", {"reason": "r"}).status_code == 200
    now[0] = now[0] + timedelta(minutes=40)
    assert owner.delete(f"{BASE}/members/{agent.id}/isolate").status_code == 200

    d_after = owner.get(f"{BASE}/duties/{duty['id']}").json()
    assert d_after["enabled"] is False
    assert d_after["next_due_at"] is None
    assert occurrences(migrated, duty["id"]) == []
    disabled_events = [
        e
        for e in kinds(migrated, "duty_changed")
        if e.payload["duty_id"] == duty["id"] and e.payload["change"] == "disabled"
    ]
    assert len(disabled_events) == 1
    assert disabled_events[0].payload["by"] is None

    # 2. worker._open when upcoming is None and holder cannot hold -> also disabled by hub.
    due_at_2 = clock.rfc3339(now[0] + timedelta(minutes=20))
    duty2 = create(
        owner,
        body(agent.id, now, title="One-off worker skip", schedule={"at": due_at_2}),
    ).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(isolated_since=now[0])
        )
    at(now, timedelta(minutes=40), migrated)
    d2_after = owner.get(f"{BASE}/duties/{duty2['id']}").json()
    assert d2_after["enabled"] is False
    assert d2_after["next_due_at"] is None


def test_paused_and_removed_owner_next_due_at_null_and_refuse_reenable(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = online_agent(make_client, owner, role="coder")

    # 1. Create while isolated -> next_due_at stays None.
    assert owner.post(f"{BASE}/members/{agent.id}/isolate", {"reason": "r"}).status_code == 200
    created = create(owner, body(agent.id, now, title="Created while isolated"))
    assert created.status_code == 201, created.text
    duty = created.json()
    assert duty["enabled"] is True
    assert duty["next_due_at"] is None

    # 2. Patch schedule while isolated -> next_due_at stays None.
    p1 = owner.patch(
        f"{BASE}/duties/{duty['id']}",
        {"schedule": {"at": clock.rfc3339(now[0] + timedelta(minutes=45))}, "reason": "adjust"},
    )
    assert p1.status_code == 200, p1.text
    assert p1.json()["next_due_at"] is None

    # 3. Lift isolation, demote to guest -> patch schedule and re-enable keep next_due_at None.
    assert owner.delete(f"{BASE}/members/{agent.id}/isolate").status_code == 200
    assert owner.patch(f"{BASE}/members/{agent.id}", {"trust": "guest"}).status_code == 200
    p2 = owner.patch(
        f"{BASE}/duties/{duty['id']}",
        {"schedule": {"at": clock.rfc3339(now[0] + timedelta(minutes=30))}, "reason": "guest edit"},
    )
    assert p2.status_code == 200, p2.text
    assert p2.json()["next_due_at"] is None
    assert (
        owner.patch(f"{BASE}/duties/{duty['id']}", {"enabled": False, "reason": "off"}).status_code
        == 200
    )
    p3 = owner.patch(f"{BASE}/duties/{duty['id']}", {"enabled": True, "reason": "on"})
    assert p3.status_code == 200, p3.text
    assert p3.json()["enabled"] is True
    assert p3.json()["next_due_at"] is None

    # 4. Raise trust, remove member -> PATCH enabled: true is refused (400).
    assert owner.patch(f"{BASE}/members/{agent.id}", {"trust": "member"}).status_code == 200
    assert owner.delete(f"{BASE}/members/{agent.id}").status_code == 200
    p4 = owner.patch(f"{BASE}/duties/{duty['id']}", {"enabled": True, "reason": "try re-enable"})
    assert p4.status_code == 400, p4.text
    after = owner.get(f"{BASE}/duties/{duty['id']}").json()
    assert after["enabled"] is False
    assert after["next_due_at"] is None


def test_multi_hop_handover_routes_reminders_when_intermediate_instance_acked(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    inst_a = flow.agent(make_client, owner, role="coder")
    assert (
        owner.patch(f"{BASE}/members/{inst_a.id}", {"team": {"max_instances": 4}}).status_code
        == 200
    )
    assert inst_a.resume().status_code == 200
    sibling = flow.agent(make_client, owner, agent={"id": inst_a.id}, new_instance=True)
    assert sibling.resume().status_code == 200

    duty = create(owner, body(inst_a.id, now, title="Multi-hop handover")).json()
    at(now, DUE, migrated)
    [occ] = occurrences(migrated, duty["id"])
    first_due = kinds(migrated, "duty_due")[-1]

    # Bind occurrence to inst_a, leaving inst_a unacknowledged (acknowledged_seq = 0).
    with migrated.begin() as conn:
        conn.execute(
            update(t.duty_occurrence)
            .where(t.duty_occurrence.c.id == occ.id)
            .values(holder_instance=inst_a.instance)
        )
        conn.execute(update(t.agent_session_project).values(acknowledged_seq=0))

    # First handover: inst_b replaces inst_a and acknowledges first_due.seq.
    inst_b = flow.agent(make_client, owner, agent={"id": inst_a.id}, replaces=inst_a.instance)
    assert inst_b.resume().status_code == 200
    with migrated.begin() as conn:
        cred_b = conn.execute(
            select(t.instance_attachment.c.credential_id).where(
                t.instance_attachment.c.instance == inst_b.instance
            )
        ).scalar_one()
        ses_b = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == cred_b, t.agent_session.c.live.is_(True)
            )
        ).scalar_one()
        conn.execute(
            update(t.agent_session_project)
            .where(t.agent_session_project.c.session_id == ses_b)
            .values(acknowledged_seq=first_due.seq)
        )

    # Second handover: inst_c replaces inst_b, live with acknowledged_seq = 0.
    inst_c = flow.agent(make_client, owner, agent={"id": inst_a.id}, replaces=inst_b.instance)
    assert inst_c.resume().status_code == 200
    with migrated.begin() as conn:
        cred_c = conn.execute(
            select(t.instance_attachment.c.credential_id).where(
                t.instance_attachment.c.instance == inst_c.instance
            )
        ).scalar_one()
        ses_c = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == cred_c, t.agent_session.c.live.is_(True)
            )
        ).scalar_one()
        conn.execute(
            update(t.agent_session_project)
            .where(t.agent_session_project.c.session_id == ses_c)
            .values(acknowledged_seq=0)
        )

    # Reminder attempt 1 must route to inst_c (not member:) because intermediate inst_b acked.
    at(now, timedelta(minutes=30), migrated)
    rem = kinds(migrated, "duty_due")[-1]
    assert rem.payload["attempt"] == 1
    assert rem.audience == [f"instance:{inst_a.id}#{inst_c.instance}"]
    [occ_after] = occurrences(migrated, duty["id"])
    assert occ_after.holder_instance == inst_c.instance
