"""docs/api.md §5.3 "Not listening": an episode starts 10 minutes after an event waits
and the session neither called for events nor resumed; it ends when the cursor reaches
the waiting event, with `member_not_listening` at both ends and one notice to the
profile's owner, withdrawn at the end. Paused, unavailable and ended sessions are never
not listening. Neither end wakes anybody; an episode still open 30 minutes on writes
`member_not_listening_escalated` once, which wakes the member the agent reports to."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, events, not_listening
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory

BASE = "/projects/maintainer/maity"


def _with_position() -> Any:
    """A session with its one project row (§5.3): the position and the episode."""
    p = t.agent_session_project
    return select(
        t.agent_session,
        p.c.membership_id,
        p.c.acknowledged_seq,
        p.c.not_listening_since,
        p.c.not_listening_seq,
        p.c.not_listening_request_id,
    ).join(p, p.c.session_id == t.agent_session.c.id)


class Setup:
    def __init__(self, owner: flow.Human, agent: flow.Agent, engine: Engine) -> None:
        self.owner, self.agent, self.engine = owner, agent, engine
        self.now = clock.now()

    def at(self, minutes: float) -> None:
        moment = self.now + timedelta(minutes=minutes)
        clock.set_source(lambda: moment)

    def sweep(self) -> None:
        not_listening.sweep(self.engine)

    def session(self) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(
                _with_position().where(
                    t.agent_session.c.credential_id == self.agent.credential_id,
                    t.agent_session.c.live.is_(True),
                )
            ).one()

    def events(self) -> list[Any]:
        """The agent's `member_not_listening`, not those of a boss that stopped reading."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(t.event)
                .where(t.event.c.kind == "member_not_listening")
                .order_by(t.event.c.seq)
            )
            return [r for r in rows if r.payload["member_id"] == self.agent.id]

    def notices(self, status: str = "all") -> list[dict[str, Any]]:
        items = self.owner.get("/requests", params={"status": status}).json()["items"]
        return [r for r in items if r["filed_by"] == "hub"]

    def message(self) -> None:
        response = self.owner.post(
            f"{BASE}/conversations/{self.agent.id}/messages", {"body": "are you there?"}
        )
        assert response.status_code == 201, response.text


@pytest.fixture
def setup(make_client: ClientFactory, migrated: Engine) -> Setup:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner, role="member")
    s = Setup(owner, agent, migrated)
    clock.set_source(lambda: s.now)
    assert agent.resume().status_code == 200
    return s


def _cursor(s: Setup) -> int:
    return int(s.agent.get(f"{BASE}/events", params={"after": 0, "wait": 0}).json()["cursor"])


def test_an_event_unread_for_ten_minutes_starts_an_episode(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(9)
    s.sweep()
    assert s.session().not_listening_since is None and s.events() == []
    s.at(11)
    s.sweep()
    session = s.session()
    assert session.not_listening_since is not None
    [started] = s.events()
    payload = started.payload
    assert (payload["member_id"], payload["session_id"], payload["ended"]) == (
        s.agent.id,
        session.id,
        False,
    )
    assert payload["instance"] == s.agent.instance
    assert s.notices() == []  # no request per episode: the owner hears through the digest
    # The instance view says since when.
    view = s.owner.get(f"{BASE}/members/{s.agent.id}").json()
    assert view["instances"][0]["session"]["not_listening_since"] is not None
    # The member view's session does not carry it (§6.2).
    assert "not_listening_since" not in (view.get("session") or {})
    # Checked again, nothing new: one episode.
    s.at(13)
    s.sweep()
    assert len(s.events()) == 1


def test_reading_the_waiting_event_ends_the_episode(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(11)
    s.sweep()
    # A call that acknowledges nothing does not end it.
    s.agent.get(f"{BASE}/events", params={"after": "latest", "wait": 0})
    s.sweep()
    assert s.session().not_listening_since is not None
    cursor = _cursor(s)
    s.agent.get(f"{BASE}/events", params={"after": cursor, "wait": 0})
    s.sweep()
    assert s.session().not_listening_since is None
    started, ended = s.events()
    assert ended.payload["ended"] is True and ended.payload["since"] == started.payload["since"]


def test_a_session_that_called_for_events_lately_is_listening(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(8)
    s.agent.get(f"{BASE}/events", params={"after": "latest", "wait": 0})
    s.at(11)
    s.sweep()  # the event is 11 minutes old, but the last call is 3 minutes ago
    assert s.session().not_listening_since is None and s.events() == []


def test_a_call_for_events_within_the_minute_counts_though_it_is_not_stored(
    setup: Setup,
) -> None:
    """A call for events within `SEEN_EVERY` of the stored one writes nothing (§5.3, §2.4), so
    the check counts from the latest call the stored one may stand for: never before 10 minutes
    after the real last call, and by 10 minutes and `SEEN_EVERY` after the stored one."""
    s = setup
    s.message()
    s.at(0.5)
    s.agent.get(f"{BASE}/events", params={"after": "latest", "wait": 0})
    assert s.session().events_at == s.now  # the resume's, within the minute
    s.at(10.25)
    s.sweep()  # 10.25 minutes after the stored call, 9.75 after the last one
    assert s.session().not_listening_since is None and s.events() == []
    s.at(11)
    s.sweep()  # 10 minutes and SEEN_EVERY after the stored call
    assert s.session().not_listening_since == s.now + timedelta(minutes=11)
    assert len(s.events()) == 1


def test_a_resume_starts_the_ten_minutes_again(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(8)
    assert s.agent.resume().status_code == 200
    s.at(11)
    s.sweep()  # the event is 11 minutes old, but the resume is 3 minutes ago
    assert s.session().not_listening_since is None and s.events() == []
    s.at(18.5)
    s.sweep()  # 10.5 minutes after the resume: within the minute it may stand for
    assert s.session().not_listening_since is None
    s.at(19)
    s.sweep()  # 11 minutes after the resume, counted from the minute after it (§5.3)
    assert s.session().not_listening_since == s.now + timedelta(minutes=19)


def test_the_cursor_a_resume_sends_counts_as_acknowledged(setup: Setup) -> None:
    s = setup
    s.message()
    cursor = _cursor(s)
    s.at(1)
    assert s.agent.resume(cursor=cursor).status_code == 200
    assert s.session().acknowledged_seq == cursor
    s.at(30)
    s.sweep()
    assert s.session().not_listening_since is None and s.events() == []


def test_a_resume_without_a_cursor_leaves_the_events_above_the_old_one_waiting(
    setup: Setup,
) -> None:
    """The new session starts at the old one's acknowledged cursor, and the events its
    packet delivers are acknowledged only by a later call for events. A session that
    works from the packet and never calls again is not listening ten minutes after its
    resume, which §5.3 accepts: the hub cannot tell "received and busy" from "never saw
    it"."""
    s = setup
    s.message()
    s.at(1)
    assert s.agent.resume().status_code == 200
    s.at(12)
    s.sweep()  # counted from the minute after the resume (§5.3)
    assert s.session().not_listening_since == s.now + timedelta(minutes=12)
    [started] = s.events()
    assert started.payload["ended"] is False


def test_a_paused_agent_is_never_not_listening(setup: Setup) -> None:
    s = setup
    s.message()
    response = s.owner.patch(f"{BASE}/members/{s.agent.id}", {"paused": {"reason": "later"}})
    assert response.status_code == 200, response.text
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is None and s.notices() == []


def test_an_unavailable_agent_is_never_not_listening(setup: Setup) -> None:
    s = setup
    s.message()
    with s.engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == s.agent.id)
            .values(availability_state="rate_limited")
        )
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is None and s.notices() == []


def test_a_pause_during_an_episode_ends_it(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(11)
    s.sweep()
    s.owner.patch(f"{BASE}/members/{s.agent.id}", {"paused": {"reason": "later"}})
    s.sweep()
    assert s.session().not_listening_since is None
    assert [e.payload["ended"] for e in s.events()] == [False, True]


def test_an_ended_session_ends_its_episode_and_a_new_one_starts_clean(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(11)
    s.sweep()
    first = s.session().id
    assert s.agent.resume().status_code == 200  # a new session; the old one ends
    s.sweep()
    with s.engine.connect() as conn:
        old = conn.execute(_with_position().where(t.agent_session.c.id == first)).one()
    assert old.not_listening_since is None
    assert [e.payload["ended"] for e in s.events()] == [False, True]


def test_a_later_episode_of_the_same_session_counts_again(setup: Setup) -> None:
    s = setup
    s.message()
    s.at(11)
    s.sweep()
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.sweep()  # the first episode ends
    s.message()
    s.at(30)
    s.sweep()
    assert len([e for e in s.events() if not e.payload["ended"]]) == 2


def test_the_start_names_the_member_it_reports_to_and_the_end_wakes_nobody(setup: Setup) -> None:
    from maity_hub import events

    s = setup
    with s.engine.begin() as conn:  # the agent reports to its owner: a boss to route to
        boss = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == s.owner.id)
        ).scalar_one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == s.agent.id)
            .values(reports_to=boss)
        )
    s.message()
    s.at(11)
    s.sweep()
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.sweep()
    started, ended = s.events()
    # With a boss the admins still read it (`admins_always`, unlike `holder_stalled`).
    assert started.audience == [f"member:{s.owner.id}", "trust:admin"]
    with s.engine.connect() as conn:
        reader = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == s.agent.id)
        ).one()
    # The agent itself is not in the audience as reports-to: not woken by its own episode.
    assert not events.wakes(ended, reader, s.agent.id)


ESCALATED = "member_not_listening_escalated"


def _boss(s: Setup, make_client: ClientFactory) -> flow.Agent:
    """An agent of the same owner the episode's agent reports to, with a session (§6.2)."""
    boss = flow.agent(make_client, s.owner, role="member")
    assert boss.resume().status_code == 200
    with s.engine.begin() as conn:
        row = conn.execute(select(t.membership.c.id).where(t.membership.c.agent_id == boss.id))
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == s.agent.id)
            .values(reports_to=row.scalar_one())
        )
    return boss


def _woken(s: Setup, boss: flow.Agent) -> list[str]:
    """The kinds of the not-listening events the boss's `wait` returns: the wake-relevant
    read its long-poll makes (`events.read_waking`, §8.2, §8.3)."""
    with s.engine.connect() as conn:
        member = conn.execute(select(t.membership).where(t.membership.c.agent_id == boss.id)).one()
        rows, _ = events.read_waking(
            conn,
            member.project_id,
            member,
            boss.id,
            0,
            500,
            instance=boss.instance,
            credential_id=boss.credential_id,
        )
    return [r.kind for r in rows if r.kind.startswith("member_not_listening")]


def _read(s: Setup, boss: flow.Agent) -> list[str]:
    """The kinds of the not-listening events the boss reads (§8.2)."""
    items = boss.get(f"{BASE}/events", params={"after": 0, "wait": 0}).json()["items"]
    return [e["kind"] for e in items if e["kind"].startswith("member_not_listening")]


def _escalations(s: Setup) -> list[Any]:
    """The agent's escalations; the boss, which does not read here, may have its own."""
    with s.engine.connect() as conn:
        rows = conn.execute(
            select(t.event).where(t.event.c.kind == ESCALATED).order_by(t.event.c.seq)
        )
        return [r for r in rows if r.payload["member_id"] == s.agent.id]


def test_the_start_at_ten_minutes_wakes_nobody_not_even_the_boss(
    setup: Setup, make_client: ClientFactory
) -> None:
    """The card's first RED test (tsk-e10jxtfgyrp2): on main the boss's `wait` returns the
    start. The boss still reads it."""
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(11)
    s.sweep()
    [started] = s.events()
    assert started.payload["ended"] is False
    assert _woken(s, boss) == []
    assert _read(s, boss) == ["member_not_listening"]


def test_an_episode_still_open_at_thirty_minutes_wakes_the_boss_once(
    setup: Setup, make_client: ClientFactory
) -> None:
    """30 minutes counted as the 10 are, from the latest call the stored one may stand for
    (here the resume's minute, so the start is at 11 and the wake at 31): the hub writes
    `member_not_listening_escalated` once, to the start's audience, and it wakes the boss."""
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(11)
    s.sweep()
    [started] = s.events()
    s.at(30.5)
    s.sweep()
    assert _escalations(s) == []
    s.at(31)
    s.sweep()
    [escalated] = _escalations(s)
    assert escalated.audience == started.audience
    assert escalated.payload == {
        k: started.payload[k] for k in ("member_id", "instance", "session_id", "since")
    }
    assert _woken(s, boss) == [ESCALATED]
    assert _read(s, boss) == ["member_not_listening", ESCALATED]
    # Checked again while the episode stays open: still one.
    s.at(45)
    s.sweep()
    assert len(_escalations(s)) == 1
    # The end wakes nobody, as before.
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.sweep()
    assert [e.payload["ended"] for e in s.events()] == [False, True]
    assert _woken(s, boss) == [ESCALATED]


def test_an_episode_that_ends_at_twenty_minutes_wakes_nobody(
    setup: Setup, make_client: ClientFactory
) -> None:
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(11)
    s.sweep()
    s.at(20)
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.sweep()
    assert [e.payload["ended"] for e in s.events()] == [False, True]
    s.at(45)
    s.sweep()
    assert _escalations(s) == []
    assert _woken(s, boss) == []
    assert _read(s, boss) == ["member_not_listening", "member_not_listening"]


def test_an_episode_opened_overdue_escalates_at_once_though_it_is_read_before_the_next_sweep(
    setup: Setup, make_client: ClientFactory
) -> None:
    """Review round 1: the first sweep that sees the episode comes late (minute 35, the
    episode's 30 minutes already past), and the agent reads before the next one. The pass
    that opens the episode escalates it, start first: the boss is woken once."""
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(35)
    s.sweep()
    [started] = s.events()
    [escalated] = _escalations(s)
    assert started.seq < escalated.seq
    assert escalated.payload["since"] == started.payload["since"]
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.at(36)
    s.sweep()
    assert [e.payload["ended"] for e in s.events()] == [False, True]
    assert len(_escalations(s)) == 1
    assert _woken(s, boss) == [ESCALATED]


def test_an_episode_opened_overdue_and_still_open_escalates_once(
    setup: Setup, make_client: ClientFactory
) -> None:
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(35)
    s.sweep()
    s.at(36)
    s.sweep()
    assert [e.payload["ended"] for e in s.events()] == [False]
    assert len(_escalations(s)) == 1
    assert _woken(s, boss) == [ESCALATED]


def test_a_later_episode_of_the_same_session_is_escalated_again(
    setup: Setup, make_client: ClientFactory
) -> None:
    """The mark that keeps the second event to one per episode ends with the episode."""
    s = setup
    boss = _boss(s, make_client)
    s.message()
    s.at(11)
    s.sweep()
    s.at(31)
    s.sweep()
    s.agent.get(f"{BASE}/events", params={"after": _cursor(s), "wait": 0})
    s.sweep()  # the first episode ends at 31
    s.message()
    s.at(42)
    s.sweep()  # the second starts
    s.at(61)
    s.sweep()
    assert len(_escalations(s)) == 1
    s.at(62)
    s.sweep()
    first, second = _escalations(s)
    assert first.payload["since"] != second.payload["since"]
    assert _woken(s, boss) == [ESCALATED, ESCALATED]


def _supervise(s: Setup) -> None:
    with s.engine.begin() as conn:
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.credential_id == s.agent.credential_id)
            .values(supervisor="maity-runner/0.1.0")
        )


def _place(s: Setup, make_client: ClientFactory) -> str:
    """An active placement on a paired runner that names the agent's credential, as the
    pickup sets it (§15.9)."""
    from tests.test_placements import allow_instances
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    # Room for the placement at its creation (§15.5); it then runs the joined instance.
    allow_instances(s.engine, s.agent.id, 2)
    repository = {"url": "https://github.com/oliver-zehentleitner/maity"}
    patched = s.owner.patch(BASE, {"repository": repository})
    assert patched.status_code == 200, patched.text
    runner = paired(make_client, s.owner)
    attach(s.owner, runner)
    assert hello(make_client(), runner).status_code == 200
    response = s.owner.post(
        f"{BASE}/placements",
        {"agent": {"id": s.agent.id}, "runner": runner.id, "harness": "claude-code"},
    )
    assert response.status_code == 201, response.text
    placement_id: str = response.json()["id"]
    with s.engine.begin() as conn:
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == placement_id)
            .values(credential_id=s.agent.credential_id)
        )
    return placement_id


def test_a_supervised_session_an_active_placement_names_is_never_not_listening(
    setup: Setup, make_client: ClientFactory
) -> None:
    s = setup
    _place(s, make_client)
    _supervise(s)
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is None and s.events() == []


def test_a_supervised_session_no_placement_names_is_not_listening(setup: Setup) -> None:
    """Local mode (§15.13): a runner supervises the session, no placement names its
    credential, and nobody reports its stop but this check (§5.3)."""
    s = setup
    _supervise(s)
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is not None
    [started] = s.events()
    assert started.payload["ended"] is False


def test_a_closed_placement_no_longer_leaves_a_supervised_session_out(
    setup: Setup, make_client: ClientFactory
) -> None:
    s = setup
    placement_id = _place(s, make_client)
    _supervise(s)
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is None
    # Closed at once: the runner never acted on it (§15.5).
    closed = s.owner.delete(f"{BASE}/placements/{placement_id}")
    assert closed.status_code == 200 and closed.json()["active"] is False, closed.text
    s.at(12)
    s.sweep()
    assert s.session().not_listening_since is not None


def test_a_placement_naming_the_credential_ends_the_episode(
    setup: Setup, make_client: ClientFactory
) -> None:
    """An exclusion that begins ends the episode (§5.3)."""
    s = setup
    _supervise(s)
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is not None
    _place(s, make_client)
    s.at(12)
    s.sweep()
    assert s.session().not_listening_since is None
    started, ended = s.events()
    assert (started.payload["ended"], ended.payload["ended"]) == (False, True)


def test_a_runner_revoke_under_stop_leaves_a_due_revocation_out(
    setup: Setup, make_client: ClientFactory
) -> None:
    """Under `stop` the placement closes and the credential's revocation is only due; the
    agent may never call again to have it written (§15.3), so it counts as revoked."""
    s = setup
    placement_id = _place(s, make_client)
    _supervise(s)
    policy = {"policy": {"on_runner_revoke": "stop"}, "reason": "the runner's agents"}
    assert s.owner.patch(BASE, policy).status_code == 200
    with s.engine.connect() as conn:
        runner_id = conn.execute(
            select(t.placement.c.runner_id).where(t.placement.c.id == placement_id)
        ).scalar_one()
    revoked = s.owner.post(f"/runners/{runner_id}/revoke", {})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["on_runner_revoke"][0]["stopped"] == [placement_id]
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is None and s.events() == []
    with s.engine.connect() as conn:
        credential = conn.execute(
            select(t.credential).where(t.credential.c.id == s.agent.credential_id)
        ).one()
    assert credential.revoked_at is None and credential.revoke_due_at is not None


def test_the_escalation_wakes_only_the_instances_the_bosss_team_rule_chose() -> None:
    """A reports-to agent whose team wakes its lead only: the escalation wakes the lead,
    not a sibling, and a dormant boss not; the start and the end wake neither (§5.3, §8.2
    "Team wake")."""
    from types import SimpleNamespace

    from maity_hub import events

    boss = SimpleNamespace(
        id=7, agent_id="agt-boss", role="member", lead_instance="lead", isolated_since=None
    )
    escalated = SimpleNamespace(
        kind=ESCALATED,
        payload={},
        audience=["member:agt-boss", "trust:admin"],
        wakes={"agt-boss": ["lead"]},
        actor_membership=None,
        actor_credential_id=None,
        conversation_id=None,
    )
    assert events.wakes(escalated, boss, "agt-boss", instance="lead")
    assert not events.wakes(escalated, boss, "agt-boss", instance="other")
    assert not events.wakes(escalated, boss, "agt-boss", instance="lead", dormant=True)
    for ended in (False, True):
        episode = SimpleNamespace(
            **{**vars(escalated), "kind": "member_not_listening", "payload": {"ended": ended}}
        )
        assert not events.wakes(episode, boss, "agt-boss", instance="lead")
    admin = SimpleNamespace(
        id=8, agent_id="agt-admin", role="admin", lead_instance=None, isolated_since=None
    )
    assert not events.wakes(escalated, admin, "agt-admin", instance="x")  # trust:admin reads


def test_the_membership_is_read_again_under_the_projects_lock(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever held the lock may have paused the agent meanwhile: the check sees that
    and starts no episode."""
    s = setup
    s.message()
    s.at(11)
    real = events.lock_project

    def paused_while_waiting(conn: Any, project_id: str) -> Any:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == s.agent.id)
            .values(paused_since=clock.now(), paused_reason="meanwhile")
        )
        return real(conn, project_id)

    monkeypatch.setattr(not_listening, "lock_project", paused_while_waiting)
    s.sweep()
    assert s.session().not_listening_since is None and s.events() == [] and s.notices() == []


@pytest.mark.parametrize("mode", ["inbox", "bell", "off"])
def test_an_episode_files_no_request_in_any_mode(setup: Setup, mode: str) -> None:
    """§5.3: the episode feeds the owner's digest and files no request of its own; the
    member it reports to hears of it whatever the owner's mode."""
    s = setup
    changed = s.owner.patch("/me/notification-settings", {"not_listening": {"mode": mode}})
    assert changed.status_code == 200, changed.text
    s.message()
    s.at(11)
    s.sweep()
    assert s.session().not_listening_since is not None
    assert len(s.events()) == 1
    assert s.notices() == []


def test_a_request_per_episode_from_before_is_withdrawn_at_the_first_digest_hour(
    setup: Setup,
) -> None:
    """§5.3: when the digest replaces the requests per episode, the hub withdraws every one
    still open at the first digest hour; the episode itself goes on."""
    from maity_hub import not_listening_digest
    from maity_hub.events import transaction
    from maity_hub.routes.requests import file_hub_notice

    s = setup
    s.message()
    s.at(11)
    s.sweep()
    session = s.session()
    with transaction(s.engine) as conn:  # as the hub filed it before the digest
        member = conn.execute(
            select(t.membership).where(t.membership.c.id == session.membership_id)
        ).one()
        old = file_hub_notice(
            conn, member.project_id, member.id, s.agent.id, "agent (x) is not listening", "-"
        )
        conn.execute(
            update(t.agent_session_project)
            .where(t.agent_session_project.c.session_id == session.id)
            .values(not_listening_request_id=old)
        )
    assert [n["status"] for n in s.notices()] == ["open"]
    s.at(200)
    not_listening_digest.run(s.engine)
    statuses = {n["id"]: n["status"] for n in s.notices()}
    assert statuses[old] == "withdrawn"
    assert s.session().not_listening_since is not None
    assert s.session().not_listening_request_id is None


def test_an_agent_without_an_owner_adds_no_owner_to_the_audience(setup: Setup) -> None:
    """`audience_of` as `commitment.audience`: an agent id that names no profile has no owner,
    and that owner reads nothing, so no `member:None` from the project's agent memberships
    (whose `human_id` is NULL), and no read of the owner's membership. Unreachable through the
    membership's foreign key; a guard for consistency. An agent with an owner: as before."""
    from types import SimpleNamespace

    from tests.statements import count_statements

    s = setup
    with s.engine.connect() as conn:
        member = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == s.agent.id)
        ).one()
        orphan = SimpleNamespace(**{**member._asdict(), "agent_id": "agt-nobody000000"})
        not_listening.audience_of(conn, member)  # the transaction's own BEGIN, not counted
        assert not_listening.audience_of(conn, member) == ["trust:admin", f"member:{s.owner.id}"]
        assert not_listening.audience_of(conn, orphan) == ["trust:admin"]
        owned = count_statements(s.engine, lambda: not_listening.audience_of(conn, member))
        ownerless = count_statements(s.engine, lambda: not_listening.audience_of(conn, orphan))
        assert ownerless == owned - 1
