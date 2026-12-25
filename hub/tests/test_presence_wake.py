"""docs/api.md §8.2 "Presence events wake where the cover policy leaves something to do",
§6.12, §5.3 (tsk-tyrsht33svn7): `member_availability_changed`, `session_paused` and
`session_model_changed` wake only where a person has something to do: the cover policy left the
member's work with nobody, or the member holds open claims. The audiences are unchanged, so
everyone named still reads each event."""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, events
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_review_wake import ready
from tests.test_tasks import task

PROJECT = "/projects/maintainer/maity"


class Crew:
    """A worker that reports to `boss`, the coordinator seat on `coordinator`, an admin agent,
    a substitute; the owner is the worker's human (§6.12 "the human")."""

    def __init__(self, make_client: ClientFactory, owner: flow.Human, engine: Engine) -> None:
        self.owner, self.engine = owner, engine
        self.boss = flow.agent(make_client, owner, role="coder")
        self.coordinator = flow.agent(make_client, owner, role="coder")
        self.admin = flow.agent(make_client, owner, role="admin")
        self.substitute = flow.agent(make_client, owner, role="coder")
        self.worker = flow.agent(make_client, owner, role="coder", reports_to=self.boss.id)
        for agent in (self.boss, self.coordinator, self.admin, self.worker):
            ready(engine, agent)
        set_policy = owner.patch(
            PROJECT, {"policy": {"coordinator": self.coordinator.id}, "reason": "test"}
        )
        assert set_policy.status_code == 200, set_policy.text

    def cover(self, on_unavailable: str, *, substitute_ready: bool = True) -> None:
        """The worker's policy acts at once (grace 0); its substitute listed, `available` or
        not (never resumed: `offline`)."""
        if substitute_ready:
            ready(self.engine, self.substitute)
        policy: dict[str, Any] = {"on_unavailable": on_unavailable, "grace_minutes": 0}
        if on_unavailable == "substitute":
            policy["substitutes"] = [self.substitute.id]
        answer = self.owner.patch(
            f"{PROJECT}/members/{self.worker.id}", {"availability_policy": policy}
        )
        assert answer.status_code == 200, answer.text

    def claim(self) -> str:
        card = task(self.owner)
        claimed = self.worker.post(f"{PROJECT}/tasks/{card['id']}/claim", {})
        assert claimed.status_code == 200, claimed.text
        return str(card["id"])

    def limit(self) -> Any:
        """The worker declares a limit: an outage starts; its `member_availability_changed`."""
        until = clock.rfc3339(clock.now() + timedelta(hours=2))
        answer = self.worker.post("/me/limit", {"until": until})
        assert answer.status_code == 200, answer.text
        return last(self.engine, "member_availability_changed")

    def pause(self) -> Any:
        answer = self.owner.patch(
            f"{PROJECT}/members/{self.worker.id}", {"paused": {"reason": "hold"}}
        )
        assert answer.status_code == 200, answer.text
        return last(self.engine, "session_paused")

    def model_change(self) -> Any:
        for model in ("m1", "m2"):
            answer = self.worker.resume(harness="Claude Code", model=model)
            assert answer.status_code == 200, answer.text
        return last(self.engine, "session_model_changed")

    def who_wakes(self, row: Any) -> dict[str, bool]:
        names = {
            "boss": self.boss.id,
            "coordinator": self.coordinator.id,
            "human": self.owner.id,
            "admin": self.admin.id,
            "worker": self.worker.id,
        }
        return {name: woken(self.engine, member_id, row.seq) for name, member_id in names.items()}


@pytest.fixture
def crew(make_client: ClientFactory, migrated: Engine) -> Crew:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return Crew(make_client, owner, migrated)


def last(engine: Engine, kind: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq.desc()).limit(1)
        ).one()


def membership(engine: Engine, member_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == member_id) | (t.membership.c.human_id == member_id),
                t.membership.c.active.is_(True),
            )
        ).one()


def woken(engine: Engine, member_id: str, seq: int) -> bool:
    """Whether the event `seq` ends the member's `wait` (`read_waking`, §8.2)."""
    row = membership(engine, member_id)
    with engine.connect() as conn:
        rows, _ = events.read_waking(conn, row.project_id, row, member_id, seq - 1, 50)
    return any(r.seq == seq for r in rows)


def readable(engine: Engine, member_id: str, seq: int) -> bool:
    row = membership(engine, member_id)
    with engine.connect() as conn:
        rows, _, _ = events.read(conn, row.project_id, row, member_id, seq - 1, 50)
    return any(r.seq == seq for r in rows)


NOBODY = {"boss": False, "coordinator": False, "human": False, "admin": False, "worker": False}
THE_PEOPLE = {"boss": True, "coordinator": True, "human": True, "admin": True, "worker": False}


# --- member_availability_changed ---------------------------------------------------------------


def test_a_cover_by_a_substitute_does_not_end_the_coordinators_wait(crew: Crew) -> None:
    """The substitute and the boss get `cover_started`; the outage itself is nobody's work."""
    crew.cover("substitute")
    crew.claim()
    cursor = last(crew.engine, "member_updated").seq
    changed = crew.limit()
    assert changed.payload["cover"] == "substitute"
    assert last(crew.engine, "cover_started").seq > changed.seq
    waited = crew.coordinator.get(f"{PROJECT}/events?after={cursor}&wait=1")
    assert waited.status_code == 200, waited.text
    assert waited.json()["items"] == []
    assert crew.who_wakes(changed) == NOBODY


def test_an_outage_within_the_grace_still_wakes_them(crew: Crew) -> None:
    """The hub writes no event when the grace ends (tsk-5apmy9hew2xw): the start is the one
    chance to wake them, with or without claims (the lead's decision, the balance note)."""
    changed = crew.limit()  # the default policy: `wait` after 15 minutes
    assert changed.payload["cover"] is None
    assert crew.who_wakes(changed) == THE_PEOPLE
    crew.claim()
    assert crew.worker.resume(harness="Claude Code").status_code == 200
    back = last(crew.engine, "member_availability_changed")
    assert back.payload["cover"] is None  # returned within the grace
    assert crew.who_wakes(back) == THE_PEOPLE


def test_with_nobody_to_cover_the_boss_the_coordinator_and_the_human_are_woken(
    crew: Crew,
) -> None:
    crew.cover("substitute", substitute_ready=False)
    crew.claim()
    changed = crew.limit()
    assert changed.payload["cover"] == "none_available"
    assert crew.who_wakes(changed) == THE_PEOPLE


def test_with_nobody_to_cover_and_no_claims_they_are_woken_all_the_same(crew: Crew) -> None:
    crew.cover("substitute", substitute_ready=False)
    changed = crew.limit()
    assert changed.payload["cover"] == "none_available"
    assert crew.who_wakes(changed) == THE_PEOPLE


def test_waiting_for_a_member_with_open_claims_wakes_them(crew: Crew) -> None:
    crew.cover("wait")
    crew.claim()
    changed = crew.limit()
    assert changed.payload["cover"] == "wait"
    assert changed.claims_held is True
    assert crew.who_wakes(changed) == THE_PEOPLE


def test_waiting_for_a_member_without_claims_wakes_nobody(crew: Crew) -> None:
    crew.cover("wait")
    changed = crew.limit()
    assert changed.payload["cover"] == "wait"
    assert changed.claims_held is False
    assert crew.who_wakes(changed) == NOBODY


def test_a_closed_card_is_no_open_claim(crew: Crew) -> None:
    crew.cover("wait")
    card_id = crew.claim()
    with crew.engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="done"))
    changed = crew.limit()
    assert changed.claims_held is False
    assert crew.who_wakes(changed) == NOBODY


def test_the_return_wakes_by_the_cover_it_ends(crew: Crew) -> None:
    """The return carries the cover that ran: `wait` with claims wakes, as the start did."""
    crew.cover("wait")
    crew.claim()
    crew.limit()
    assert crew.worker.resume(harness="Claude Code").status_code == 200
    back = last(crew.engine, "member_availability_changed")
    assert (back.payload["state"], back.payload["cover"]) == ("available", "wait")
    assert crew.who_wakes(back) == THE_PEOPLE


def test_everyone_named_still_reads_an_availability_change_that_woke_nobody(crew: Crew) -> None:
    crew.cover("substitute")
    changed = crew.limit()
    assert crew.who_wakes(changed) == NOBODY
    for member_id in (crew.boss.id, crew.coordinator.id, crew.owner.id, crew.admin.id):
        assert readable(crew.engine, member_id, changed.seq), member_id


# --- session_paused ------------------------------------------------------------------------------


def test_a_pause_of_a_member_with_an_open_claim_wakes_the_boss(crew: Crew) -> None:
    crew.claim()
    paused = crew.pause()
    woke = crew.who_wakes(paused)
    assert (woke["boss"], woke["worker"]) == (True, True)


def test_a_pause_of_a_member_without_claims_wakes_only_the_member(crew: Crew) -> None:
    paused = crew.pause()
    assert paused.claims_held is False
    assert crew.who_wakes(paused) == {**NOBODY, "worker": True}


def test_a_pause_wakes_no_admin_through_trust_admin(crew: Crew) -> None:
    crew.claim()
    paused = crew.pause()
    assert "trust:admin" in paused.audience
    assert not crew.who_wakes(paused)["admin"]
    assert readable(crew.engine, crew.admin.id, paused.seq)


def test_a_pause_always_wakes_the_paused_member(crew: Crew) -> None:
    for claims in (False, True):
        if claims:
            crew.claim()
        paused = crew.pause()
        assert crew.who_wakes(paused)["worker"], claims
        lifted = crew.owner.patch(f"{PROJECT}/members/{crew.worker.id}", {"paused": None})
        assert lifted.status_code == 200, lifted.text
        assert crew.who_wakes(last(crew.engine, "session_paused"))["worker"], claims


def test_the_audiences_are_unchanged(crew: Crew) -> None:
    crew.claim()
    paused = crew.pause()
    assert paused.audience == [f"member:{crew.worker.id}", f"member:{crew.boss.id}", "trust:admin"]


# --- session_model_changed -----------------------------------------------------------------------


def test_a_model_change_of_an_instance_with_an_open_claim_wakes_the_boss(crew: Crew) -> None:
    crew.claim()
    changed = crew.model_change()
    assert changed.claims_held is True
    woke = crew.who_wakes(changed)
    assert woke["boss"] and not woke["admin"] and not woke["human"]


def test_a_model_change_of_an_instance_without_claims_wakes_nobody(crew: Crew) -> None:
    changed = crew.model_change()
    assert changed.claims_held is False
    assert crew.who_wakes(changed) == NOBODY
    assert readable(crew.engine, crew.boss.id, changed.seq)


def test_a_claim_of_another_instance_of_the_team_does_not_count(crew: Crew) -> None:
    """Per instance (§5.3): the instance that changed its model holds nothing."""
    card_id = crew.claim()
    with crew.engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(claim_instance="zz99"))
    changed = crew.model_change()
    assert changed.claims_held is False
    assert not crew.who_wakes(changed)["boss"]


# --- the record ---------------------------------------------------------------------------------


def test_the_record_is_never_served(crew: Crew) -> None:
    crew.claim()
    crew.pause()
    answer = crew.boss.get(f"{PROJECT}/events?after=0&limit=200")
    assert answer.status_code == 200, answer.text
    assert "claims_held" not in json.dumps(answer.json())


def _row(kind: str, payload: dict[str, Any], audience: list[str], **extra: Any) -> Any:
    return SimpleNamespace(
        seq=9,
        kind=kind,
        payload=payload,
        audience=audience,
        actor_membership=None,
        actor_credential_id=None,
        conversation_id=None,
        wakes=None,
        subject_type="member",
        subject_id="agt-w",
        **extra,
    )


def _reader(agent_id: str | None, role: str = "coder", trust: str = "member") -> Any:
    return SimpleNamespace(
        id=7, agent_id=agent_id, role=role, role_base=role, trust=trust, isolated_since=None
    )


def test_a_row_written_before_the_record_wakes_as_it_did_where_claims_decide() -> None:
    """No record (`claims_held` null): the balance note, an empty wake rather than a missed one."""
    boss = _reader("agt-b")
    admin = _reader("agt-a", "admin", "admin")
    paused = _row("session_paused", {}, ["member:agt-w", "member:agt-b", "trust:admin"])
    assert events.wakes(paused, boss, "agt-b")
    assert not events.wakes(paused, admin, "agt-a")  # never through `trust:admin`
    audience = ["member:agt-b", "trust:admin", "member:agt-c"]
    for cover, wakes in (("wait", True), ("none_available", True), ("substitute", False)):
        row = _row("member_availability_changed", {"cover": cover}, audience)
        assert events.wakes(row, boss, "agt-b") is wakes, cover
    nulled = _row("member_availability_changed", {"cover": None}, audience)
    assert events.wakes(nulled, boss, "agt-b")  # no event at the grace's end yet
    model = _row("session_model_changed", {}, ["member:agt-b", "trust:admin"])
    assert events.wakes(model, boss, "agt-b")
    assert not events.wakes(
        _row("session_model_changed", {}, model.audience, claims_held=False), boss, "agt-b"
    )
