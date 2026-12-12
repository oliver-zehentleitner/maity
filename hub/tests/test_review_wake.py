"""docs/api.md §8.2 "The reviewer a report or a merge wakes", §6.6, §6.1 `review_lead`
(tsk-640bgvqgd5qy): a `task_reported`, and a `task_merged` under a reviewing done authority,
wake the card's reviewer or the review lead in place of the reviewing role, and by the
existing rules whenever the hub cannot rely on one. The audience is unchanged."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, select, update

from maity_hub import clock, events, merged, not_listening, review_wake
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_tasks import _report, task

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


class Team:
    """A coder, two reviewing agents (`first`, `second`) and the lead, each with a session."""

    def __init__(self, make_client: ClientFactory, owner: flow.Human, engine: Engine) -> None:
        self.owner, self.engine = owner, engine
        self.coder = flow.agent(make_client, owner, role="coder")
        self.lead = flow.agent(make_client, owner, role="reviewer")
        self.first = flow.agent(make_client, owner, role="reviewer")
        self.second = flow.agent(make_client, owner, role="purple-team")
        for agent in (self.coder, self.lead, self.first, self.second):
            ready(engine, agent)

    @property
    def reviewers(self) -> list[flow.Agent]:
        return [self.lead, self.first, self.second]


def ready(engine: Engine, agent: flow.Agent) -> None:
    """A session open, the availability baseline stored, a call just now (§5.3, §6.12)."""
    assert agent.resume().status_code == 200
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(availability_state="available")
        )
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(last_used_at=clock.now())
        )


def member_row(engine: Engine, agent_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
            )
        ).one()


def set_lead(owner: flow.Human, agent_id: str | None) -> None:
    answer = owner.patch(PROJECT, {"policy": {"review_lead": agent_id}, "reason": "test"})
    assert answer.status_code == 200, answer.text


def reported(team: Team, assign: str | None = None, by: flow.Agent | None = None) -> int:
    """A card the coder claims and reports (or `by` does); its `task_reported` seq."""
    card = task(team.owner)
    if assign is not None:
        member = assign_id(team.engine, assign)
        with team.engine.begin() as conn:
            conn.execute(update(t.card).where(t.card.c.id == card["id"]).values(assigned_to=member))
    worker = by or team.coder
    claimed = worker.post(f"{PROJECT}/tasks/{card['id']}/claim", {})
    assert claimed.status_code == 200, claimed.text
    done = worker.post(f"{PROJECT}/tasks/{card['id']}/report", _report())
    assert done.status_code == 200, done.text
    with team.engine.connect() as conn:
        seq: int = (
            conn.execute(
                select(t.event.c.seq)
                .where(t.event.c.kind == "task_reported", t.event.c.subject_id == card["id"])
                .order_by(t.event.c.seq.desc())
                .limit(1)
            )
            .scalars()
            .one()
        )
    return seq


def assign_id(engine: Engine, principal: str) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(
            select(t.membership.c.id).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal),
                t.membership.c.active.is_(True),
            )
        ).scalar_one()
    return found


def woken(engine: Engine, agent_id: str, seq: int) -> bool:
    """Whether the event `seq` is wake-relevant for the agent (`read_waking`, §8.2)."""
    row = member_row(engine, agent_id)
    with engine.connect() as conn:
        rows, _ = events.read_waking(conn, row.project_id, row, agent_id, seq - 1, 50)
    return any(r.seq == seq for r in rows)


def stored_target(engine: Engine, seq: int) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.event.c.wake_target).where(t.event.c.seq == seq)).scalar()


def wakes_of(team: Team, seq: int) -> dict[str, bool]:
    names = {team.lead.id: "lead", team.first.id: "first", team.second.id: "second"}
    return {names[a.id]: woken(team.engine, a.id, seq) for a in team.reviewers}


EVERY = {"lead": True, "first": True, "second": True}


# --- the target --------------------------------------------------------------------------


def test_with_the_lead_listening_another_reviewer_is_not_woken_by_a_report(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The card's RED test: on main every reviewer's `wait` returns the report."""
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team)
    assert stored_target(migrated, seq) == team.lead.id
    assert wakes_of(team, seq) == {"lead": True, "first": False, "second": False}


def test_the_card_named_reviewer_comes_before_the_lead(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team, assign=team.second.id)  # a purple-team agent counts as reviewer
    assert stored_target(migrated, seq) == team.second.id
    assert wakes_of(team, seq) == {"lead": False, "first": False, "second": True}


def test_an_assignee_that_reviews_nothing_leaves_it_to_the_lead(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team, assign=team.coder.id)
    assert stored_target(migrated, seq) == team.lead.id


# --- every fallback wakes by the existing rules ------------------------------------------------


def test_the_seat_unset_wakes_every_reviewer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    seq = reported(team)
    assert stored_target(migrated, seq) is None
    assert wakes_of(team, seq) == EVERY


@pytest.mark.parametrize(
    "state",
    ["paused", "limited", "offline", "stored_not_set", "stored_out", "episode", "dormant"],
)
def test_a_lead_that_cannot_be_relied_on_wakes_every_reviewer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, state: str
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    row = member_row(migrated, team.lead.id)
    with migrated.begin() as conn:
        m, c = t.membership.c, t.credential.c
        if state == "paused":
            conn.execute(
                update(t.membership).where(m.id == row.id).values(paused_since=clock.now())
            )
        elif state == "limited":
            later = clock.now() + timedelta(hours=1)
            conn.execute(update(t.membership).where(m.id == row.id).values(limit_until=later))
        elif state == "offline":  # no long-poll, the last call long ago
            old = clock.now() - timedelta(hours=3)
            conn.execute(
                update(t.credential).where(c.id == team.lead.credential_id).values(last_used_at=old)
            )
        elif state == "stored_not_set":
            conn.execute(update(t.membership).where(m.id == row.id).values(availability_state=None))
        elif state == "stored_out":  # computed available, stored not: either counts
            conn.execute(
                update(t.membership).where(m.id == row.id).values(availability_state="limited")
            )
        elif state == "episode":
            session = conn.execute(
                select(t.agent_session.c.id).where(
                    t.agent_session.c.credential_id == team.lead.credential_id,
                    t.agent_session.c.live.is_(True),
                )
            ).scalar_one()
            found = conn.execute(
                select(t.agent_session_project).where(
                    t.agent_session_project.c.session_id == session,
                    t.agent_session_project.c.membership_id == row.id,
                )
            ).first()
            values = {"not_listening_since": clock.now(), "not_listening_seq": 1}
            if found is None:
                conn.execute(
                    insert(t.agent_session_project).values(
                        session_id=session, membership_id=row.id, **values
                    )
                )
            else:
                conn.execute(
                    update(t.agent_session_project)
                    .where(
                        t.agent_session_project.c.session_id == session,
                        t.agent_session_project.c.membership_id == row.id,
                    )
                    .values(**values)
                )
        else:  # dormant: its only instance rests
            conn.execute(
                update(t.instance_attachment)
                .where(
                    t.instance_attachment.c.credential_id == team.lead.credential_id,
                    t.instance_attachment.c.membership_id == row.id,
                )
                .values(dormant_since=clock.now())
            )
    seq = reported(team)
    assert stored_target(migrated, seq) is None, state
    assert wakes_of(team, seq)["first"] and wakes_of(team, seq)["second"], state


def test_an_isolated_lead_wakes_every_reviewer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    isolated = owner.post(f"{PROJECT}/members/{team.lead.id}/isolate", {"reason": "a check"})
    assert isolated.status_code == 200, isolated.text
    seq = reported(team)
    assert stored_target(migrated, seq) is None
    assert wakes_of(team, seq)["first"] and wakes_of(team, seq)["second"]


def test_the_target_writing_the_event_itself_wakes_every_other_reviewer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team, by=team.lead)
    assert stored_target(migrated, seq) is None
    assert wakes_of(team, seq) == {"lead": False, "first": True, "second": True}


@pytest.mark.parametrize("who", ["human", "guest", "outside", "isolated"])
def test_a_named_reviewer_that_is_no_target_wakes_by_the_existing_rules(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, who: str
) -> None:
    """Not the lead either: the card named its reviewer, and that one cannot be relied on."""
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    if who == "human":
        named = owner.id
        with migrated.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.human_id == owner.id)
                .values(role="reviewer", role_base="reviewer")
            )
    else:
        named = team.first.id
        with migrated.begin() as conn:
            values: dict[str, Any] = (
                {"isolated_since": clock.now(), "isolated_reason": "x", "isolated_by": "hub"}
                if who == "isolated"
                else {"trust": who}
            )
            conn.execute(
                update(t.membership)
                .where(t.membership.c.agent_id == team.first.id)
                .values(**values)
            )
    seq = reported(team, assign=named)
    assert stored_target(migrated, seq) is None, who
    assert wakes_of(team, seq)["lead"] and wakes_of(team, seq)["second"], who


def test_an_agent_its_owner_makes_outside_is_no_target(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == team.lead.id)
            .values(joined_outside=True)
        )
    seq = reported(team)
    assert stored_target(migrated, seq) is None
    assert wakes_of(team, seq)["first"] and wakes_of(team, seq)["second"]


# --- who else is woken as before ------------------------------------------------------------


def test_a_human_reviewer_and_a_tester_are_woken_as_before(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    tester = flow.agent(make_client, owner, role="tester")
    ready(migrated, tester)
    answer = owner.patch(
        PROJECT, {"policy": {"done_authority": "reviewer_and_tester"}, "reason": "test"}
    )
    assert answer.status_code == 200, answer.text
    set_lead(owner, team.lead.id)
    seq = reported(team)
    assert stored_target(migrated, seq) == team.lead.id
    assert woken(migrated, tester.id, seq)  # `role:tester`: not narrowed
    assert not woken(migrated, team.first.id, seq)
    # A human with the reviewer role reads and is woken as before: only agents are narrowed.
    human = flow.human(make_client, migrated, handle="person")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    from tests import factory

    factory.membership(migrated, project_id, role="reviewer", human_id=human.id)
    row = member_row_human(migrated, human.id)
    with migrated.connect() as conn:
        rows, _ = events.read_waking(conn, project_id, row, human.id, seq - 1, 50)
    assert any(r.seq == seq for r in rows)


def member_row_human(engine: Engine, human_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            )
        ).one()


def test_the_wake_rules_alone_with_a_target() -> None:
    """`events.wakes` asks no database: only an agent reached through the reviewing role alone
    is narrowed; its own `member:` token, `trust:admin` or `role:tester` wake it as before."""

    def row(kind: str, audience: list[str], **payload: Any) -> Any:
        return SimpleNamespace(
            seq=7,
            kind=kind,
            payload=payload,
            audience=audience,
            actor_membership=None,
            actor_credential_id=None,
            conversation_id=None,
            wakes=None,
            wake_target="agt-t",
        )

    def member(agent_id: str | None, trust: str, role: str, base: str | None = None) -> Any:
        return SimpleNamespace(
            id=hash(agent_id) % 1000,
            agent_id=agent_id,
            trust=trust,
            role=role,
            role_base=base or role,
            isolated_since=None,
        )

    report = [
        "member:agt-holder",
        "role:reviewer",
        "role:purple-team",
        "role:tester",
        "trust:admin",
    ]
    r = row("task_reported", report)
    assert events.wakes(r, member("agt-t", "member", "reviewer"), "agt-t")
    assert not events.wakes(r, member("agt-o", "member", "reviewer"), "agt-o")
    assert not events.wakes(r, member("agt-p", "member", "purple-team", "purple-team"), "agt-p")
    assert not events.wakes(r, member("agt-l", "member", "legal", "reviewer"), "agt-l")
    assert events.wakes(r, member("agt-a", "admin", "reviewer"), "agt-a")  # trust:admin
    assert events.wakes(r, member("agt-x", "member", "tester"), "agt-x")
    assert events.wakes(r, member(None, "member", "reviewer"), "hum-r")  # a human
    holder = row("task_reported", report)
    assert events.wakes(holder, member("agt-holder", "member", "reviewer"), "agt-holder")
    unset = SimpleNamespace(**{**vars(r), "wake_target": None})
    assert events.wakes(unset, member("agt-o", "member", "reviewer"), "agt-o")

    both = ["role:reviewer", "role:purple-team", "role:tester", "trust:admin"]
    merge = row("task_merged", both, done_authority="reviewer_and_tester", closed=False)
    assert events.wakes(merge, member("agt-t", "member", "reviewer"), "agt-t")
    assert not events.wakes(merge, member("agt-o", "member", "reviewer"), "agt-o")
    assert events.wakes(merge, member("agt-x", "member", "tester"), "agt-x")
    closed = row("task_merged", both, done_authority="reviewer", closed=True)
    assert not events.wakes(closed, member("agt-t", "member", "reviewer"), "agt-t")


# --- the merge ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("authority", "target", "tester_woken"),
    [
        ("reviewer", True, False),
        ("reviewer_and_tester", True, True),
        ("tester", False, True),
        ("holder", False, False),
        ("admin", False, False),
    ],
)
def test_a_merge_names_a_target_only_under_a_reviewing_authority(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    authority: str,
    target: bool,
    tester_woken: bool,
) -> None:
    team = Team(make_client, owner, migrated)
    tester = flow.agent(make_client, owner, role="tester")
    ready(migrated, tester)
    set_lead(owner, team.lead.id)
    answer = owner.patch(PROJECT, {"policy": {"done_authority": authority}, "reason": "test"})
    assert answer.status_code == 200, answer.text
    card = task(owner)
    assert team.coder.post(f"{PROJECT}/tasks/{card['id']}/claim", {}).status_code == 200
    assert team.coder.post(f"{PROJECT}/tasks/{card['id']}/report", _report()).status_code == 200
    with events.transaction(migrated) as conn:
        merged._tell(conn, card["id"], "f" * 40)
    with migrated.connect() as conn:
        told = conn.execute(
            select(t.event).where(t.event.c.kind == "task_merged").order_by(t.event.c.seq.desc())
        ).first()
    assert told is not None
    assert (told.wake_target == team.lead.id) == target, authority
    reviewers_woken = authority in ("reviewer", "reviewer_and_tester")
    assert woken(migrated, team.lead.id, told.seq) == reviewers_woken
    assert woken(migrated, team.first.id, told.seq) == (reviewers_woken and not target)
    assert woken(migrated, tester.id, told.seq) == tester_woken


def test_a_card_the_hub_closed_names_no_target() -> None:
    assert review_wake.merge_target(None, None, None, "reviewer", True) is None  # type: ignore[arg-type]
    assert review_wake.merge_target(None, None, None, "tester", False) is None  # type: ignore[arg-type]


# --- what stays as it was ------------------------------------------------------------------


def test_the_target_is_never_served_and_every_reviewer_still_reads_the_event(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team)
    assert stored_target(migrated, seq) == team.lead.id
    for reader in (team.first, team.lead):
        answer = reader.get(f"{PROJECT}/events", params={"after": seq - 1})
        assert answer.status_code == 200, answer.text
        items = [i for i in answer.json()["items"] if i["seq"] == seq]
        assert len(items) == 1  # the audience is unchanged: it reads the report
        assert "wake_target" not in json.dumps(answer.json())
    view = owner.get(f"{PROJECT}/events", params={"after": seq - 1}).json()
    assert "wake_target" not in json.dumps(view)
    resumed = team.first.resume()
    assert "wake_target" not in resumed.text


def test_a_reviewer_not_woken_is_not_waited_for_and_the_target_is(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The not-listening check (§5.3) reads `events.wakes` and the unchanged `wakes`: the
    report waits for the target alone."""
    team = Team(make_client, owner, migrated)
    set_lead(owner, team.lead.id)
    seq = reported(team)
    for agent, waits in ((team.lead, True), (team.first, False), (team.second, False)):
        row = member_row(migrated, agent.id)
        session = SimpleNamespace(acknowledged_seq=seq - 1)
        credential = SimpleNamespace(dormant_since=None, instance=agent.instance, id=None)
        with migrated.connect() as conn:
            waiting = not_listening.oldest_waiting(conn, session, row, credential)
        assert (waiting is not None and waiting.seq == seq) == waits, agent.id


# --- measuring ------------------------------------------------------------------------------


def test_wakes_per_reviewer_before_and_after(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Six reports and one merge under `reviewer`: every reviewer woken by each without the
    seat (as on main), the lead alone with it; a fallback (the lead paused) brings the others
    back."""
    team = Team(make_client, owner, migrated)

    def round_of(reports: int) -> dict[str, int]:
        counts = {"lead": 0, "first": 0, "second": 0}
        seqs = [reported(team) for _ in range(reports)]
        card = task(owner)
        assert team.coder.post(f"{PROJECT}/tasks/{card['id']}/claim", {}).status_code == 200
        assert team.coder.post(f"{PROJECT}/tasks/{card['id']}/report", _report()).status_code == 200
        with events.transaction(migrated) as conn:
            merged._tell(conn, card["id"], "e" * 40)
        with migrated.connect() as conn:
            seqs.append(
                conn.execute(
                    select(t.event.c.seq)
                    .where(t.event.c.kind == "task_merged")
                    .order_by(t.event.c.seq.desc())
                    .limit(1)
                )
                .scalars()
                .one()
            )
        for seq in seqs:
            for name, was in wakes_of(team, seq).items():
                counts[name] += was
        return counts

    before = round_of(6)
    set_lead(owner, team.lead.id)
    after = round_of(6)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == team.lead.id)
            .values(paused_since=clock.now())
        )
    fallback = round_of(6)
    # Seven events a round: six reports and the merge (the merged card's report not counted).
    assert before == {"lead": 7, "first": 7, "second": 7}
    assert after == {"lead": 7, "first": 0, "second": 0}
    assert fallback == before  # the existing rules (a pause is applied apart from them)
    print(f"\nwakes per reviewer: before {before}, after {after}, lead paused {fallback}")


def test_the_statements_a_report_and_a_merge_add(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """What `review_wake` reads per write, by case (SQLite: the listening registry is in
    memory; PostgreSQL reads it in one more statement)."""
    team = Team(make_client, owner, migrated)
    card = task(owner)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        row = conn.execute(select(t.card).where(t.card.c.id == card["id"])).one()

    def count(project_row: Any, card_row: Any) -> int:
        seen: list[str] = []

        def listen(*args: Any) -> None:
            seen.append(args[2])

        event.listen(migrated, "before_cursor_execute", listen)
        try:
            with migrated.connect() as conn:
                review_wake.target(conn, project_row, card_row, None)
        finally:
            event.remove(migrated, "before_cursor_execute", listen)
        return len([s for s in seen if s.lstrip().upper().startswith("SELECT")])

    unset = count(project, row)
    seated = SimpleNamespace(**{**project._mapping, "review_lead": team.lead.id})
    with_lead = count(seated, row)
    assigned = SimpleNamespace(
        **{**row._mapping, "assigned_to": assign_id(migrated, team.first.id)}
    )
    with_named = count(seated, assigned)
    print(f"\nstatements: seat unset {unset}, lead {with_lead}, named reviewer {with_named}")
    # Unset and no assignee: nothing read. A target: its membership, its instances, their
    # sessions with any episode (one read), and the four reads of `own_approvals.outside_agent`.
    assert (unset, with_lead, with_named) == (0, 7, 7)
