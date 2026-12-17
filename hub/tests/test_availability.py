"""docs/api.md §6.12: availability per member, the limit, the policy; the coordinator
seats of §6.1 and their reset on removal (§6.2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import availability, clock
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_tasks import task


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


def z(moment: datetime) -> str:
    return clock.rfc3339(moment)


def events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def member(who: Any, member_id: str) -> dict[str, Any]:
    response = who.get(f"/projects/maintainer/maity/members/{member_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def other_human(make_client: ClientFactory, engine: Engine, role: str = "member") -> flow.Human:
    with engine.connect() as conn:
        project_id = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "maity")
        ).scalar_one()
    human = flow.human(make_client, engine, handle="second")
    factory.membership(engine, project_id, role=role, human_id=human.id)
    return human


# --- the view -----------------------------------------------------------------------------


def test_a_new_member_is_available_with_the_default_policy(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume(harness="Claude Code")
    view = member(owner, agent.id)
    assert view["availability"]["state"] == "available"
    assert set(view["availability"]) == {"state", "since"}
    assert view["availability_policy"] == {
        "on_unavailable": "wait",
        "substitutes": [],
        "grace_minutes": 15,
    }
    assert view["covered_by"] is None and view["covering"] == []


def test_first_resume_stores_a_silent_baseline_and_repeated_resume_keeps_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)

    def stored() -> Any:
        with migrated.connect() as conn:
            return conn.execute(
                select(t.membership).where(t.membership.c.agent_id == agent.id)
            ).one()

    assert stored().availability_state is None
    agent.resume()
    baseline = stored()
    assert baseline.availability_state == "available"
    assert baseline.availability_since == now[0]
    assert baseline.outage_since is None
    assert events(migrated, "member_availability_changed") == []
    now[0] += timedelta(seconds=1)
    agent.resume()
    assert stored().availability_since == baseline.availability_since
    assert events(migrated, "member_availability_changed") == []


def test_an_agent_without_a_session_is_offline_and_a_paused_one_paused(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert member(owner, agent.id)["availability"]["state"] == "offline"
    agent.resume()
    paused = owner.patch(
        f"/projects/maintainer/maity/members/{agent.id}", {"paused": {"reason": "hold"}}
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["availability"]["state"] == "paused"


# --- an agent's limit ------------------------------------------------------------------------


def test_an_agent_declares_its_limit_and_its_next_resume_clears_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner, reports_to=owner.id)
    agent.resume(harness="Claude Code")
    until = now[0] + timedelta(hours=3)
    response = agent.post("/me/limit", {"until": z(until), "reason": "quota"})
    assert response.status_code == 200, response.text
    assert response.json()["availability"] == {
        "state": "limited",
        "since": z(now[0]),
        "until": z(until),
        "source": "self",
        "harness": "Claude Code",  # the session's, when the body names none
        "reason": "quota",
    }
    started = events(migrated, "member_availability_changed")
    assert len(started) == 1
    assert started[0].payload == {
        "member_id": agent.id,
        "state": "limited",
        "since": z(now[0]),
        "until": z(until),
        "source": "self",
        "cover": None,  # within the grace
    }
    # Its boss and its human (the same here), the admins, the coordinator (trust:admin).
    assert started[0].audience == [f"member:{owner.id}", "trust:admin"]

    now[0] += timedelta(minutes=5)
    agent.resume(harness="Claude Code")
    assert member(owner, agent.id)["availability"] == {"state": "available", "since": z(now[0])}
    ended = events(migrated, "member_availability_changed")
    assert len(ended) == 2 and ended[1].payload["state"] == "available"
    assert ended[1].payload["cover"] is None  # the outage ended within the grace


def test_until_is_rfc_3339_with_an_offset_within_seven_days(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()

    def refused(until: Any) -> Any:
        response = agent.post("/me/limit", {"until": until})
        assert response.status_code == 400, response.text
        return response.json()["error"]["details"]["fields"]["until"]

    soon = now[0] + timedelta(hours=1)
    assert refused(soon.strftime("%Y-%m-%dT%H:%M:%S")) == "format"  # no offset
    assert refused("in an hour") == "format"
    assert refused(soon.strftime("%Y-%m-%d")) == "format"
    assert refused(z(now[0] - timedelta(minutes=1))) == "past"
    assert refused(z(now[0] + timedelta(days=7, seconds=1))) == "too_far"
    # In range as written, outside it once in UTC: refused, never a 500 (§1.1).
    assert refused("0001-01-01T00:00:00+02:00") == "out_of_range"
    assert refused("9999-12-31T23:59:59-02:00") == "out_of_range"
    # Another offset is converted and stored in UTC.
    plus_two = (soon + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S+02:00")
    response = agent.post("/me/limit", {"until": plus_two})
    assert response.status_code == 200, response.text
    assert response.json()["availability"]["until"] == z(soon)


def test_an_agent_names_no_show_reason_in_and_clears_with_null(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    response = agent.post(
        "/me/limit",
        {"until": z(now[0] + timedelta(hours=1)), "show_reason_in": ["maintainer/maity"]},
    )
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"show_reason_in": "humans_only"}
    assert agent.post("/me/limit", {"until": z(now[0] + timedelta(hours=1))}).status_code == 200
    cleared = agent.post("/me/limit", {"until": None})
    assert cleared.status_code == 200
    assert cleared.json()["availability"]["state"] == "available"


def test_a_limit_holds_the_leases_to_until_plus_grace_for_at_most_a_day(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    card = task(owner)
    assert agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {}).status_code == 200

    def lease() -> datetime:
        with migrated.connect() as conn:
            found: datetime = conn.execute(
                select(t.card.c.lease_until).where(t.card.c.id == card["id"])
            ).scalar_one()
            return found

    until = now[0] + timedelta(hours=5)
    agent.post("/me/limit", {"until": z(until)})
    assert lease() == until + timedelta(minutes=15)
    # A new limit in the same outage: the bound counts from the outage's start.
    now[0] += timedelta(hours=1)
    agent.post("/me/limit", {"until": z(now[0] + timedelta(days=6))})
    assert lease() == now[0] - timedelta(hours=1) + availability.LEASE_HOLD


def test_a_limit_passes_and_the_coordinator_is_told(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    coordinator = flow.agent(make_client, owner, role="admin")
    coordinator.resume()
    agent = flow.agent(make_client, owner)
    agent.resume(harness="Claude Code")
    until = now[0] + timedelta(hours=2)
    agent.post("/me/limit", {"until": z(until)})
    # The agent's session goes away while it waits for its reset.
    with migrated.begin() as conn:
        conn.execute(
            update(t.agent_session)
            .where(t.agent_session.c.credential_id == agent.credential_id)
            .values(live=None, ended_at=now[0])
        )
    now[0] = until + timedelta(seconds=1)
    availability.sweep(migrated)
    ended = events(migrated, "member_limit_ended")
    assert len(ended) == 1
    assert ended[0].payload == {"member_id": agent.id, "until": z(until), "harness": "Claude Code"}
    assert ended[0].audience == ["trust:admin", f"member:{owner.id}"]
    view = member(owner, agent.id)
    assert view["availability"]["state"] == "offline"  # still out: no new announcement
    about_it = [
        e
        for e in events(migrated, "member_availability_changed")
        if e.payload["member_id"] == agent.id
    ]
    assert len(about_it) == 1
    availability.sweep(migrated)  # a second sweep finds nothing to say
    assert len(events(migrated, "member_limit_ended")) == 1


# --- a human's limit and the owner's absence ------------------------------------------------


def test_a_humans_reason_shows_only_where_they_choose(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    flow.project(owner, slug="other")
    agent = flow.agent(make_client, owner)
    agent.resume()
    until = now[0] + timedelta(days=2)
    response = owner.post(
        "/me/limit",
        {"until": z(until), "reason": "dentist", "show_reason_in": ["maintainer/other"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["member"]["limit"] == {
        "until": z(until),
        "since": z(now[0]),
        "reason": "dentist",
        "show_reason_in": ["maintainer/other"],
    }
    shown = member(agent, owner.id)["availability"]
    assert shown == {"state": "limited", "since": z(now[0]), "until": z(until), "source": "self"}
    other = owner.get(f"/projects/maintainer/other/members/{owner.id}").json()["availability"]
    assert other["reason"] == "dentist"
    # Every membership of the account had an outage.
    assert len(events(migrated, "member_availability_changed")) == 2
    assert owner.post("/me/limit", {"until": z(until), "harness": "x"}).status_code == 400
    refused = owner.post("/me/limit", {"until": z(until), "show_reason_in": ["maintainer/nowhere"]})
    assert refused.json()["error"]["details"]["fields"] == {"show_reason_in": "not_a_member"}
    owner.post("/me/limit", {"until": None})
    assert member(agent, owner.id)["availability"]["state"] == "available"
    assert owner.get("/me").json()["member"]["limit"] is None


@pytest.mark.parametrize(
    ("until", "why"),
    [
        # In range as written, before the year 1 once in UTC (§1.1, §6.1): never a 500.
        ("0001-01-01T00:00:00+02:00", "out_of_range"),
        # After the year 9999 once in UTC: more than 90 days ahead first, as before.
        ("9999-12-31T23:59:59-02:00", "too_far"),
        # No offset: never read as some local time.
        ("2026-12-20T00:00:00", "needs_a_zone"),
    ],
)
def test_an_absence_until_needs_a_zone_and_the_years_1_to_9999(
    owner: flow.Human, now: list[datetime], until: str, why: str
) -> None:
    refused = owner.patch("/projects/maintainer/maity", {"absence": {"until": until, "scope": "x"}})
    assert (refused.status_code, refused.json()["error"]["details"]["fields"]) == (
        400,
        {"absence": why},
    )
    assert owner.get("/projects/maintainer/maity").json()["absence"] is None


def test_the_owners_absence_makes_the_owner_limited_and_ends_within_90_days(
    owner: flow.Human, make_client: ClientFactory, now: list[datetime]
) -> None:
    until = now[0] + timedelta(days=10)
    too_far = owner.patch(
        "/projects/maintainer/maity",
        {"absence": {"until": z(now[0] + timedelta(days=91)), "scope": "away"}},
    )
    assert too_far.status_code == 400
    assert too_far.json()["error"]["details"]["fields"] == {"absence": "too_far"}
    set_ = owner.patch(
        "/projects/maintainer/maity", {"absence": {"until": z(until), "scope": "away"}}
    )
    assert set_.status_code == 200, set_.text
    shown = member(owner, owner.id)["availability"]
    assert shown == {"state": "limited", "since": z(now[0]), "until": z(until), "source": "absence"}
    # A stored limit wins over the absence.
    owner.post("/me/limit", {"until": z(now[0] + timedelta(hours=1))})
    assert member(owner, owner.id)["availability"]["source"] == "self"


# --- the policy -------------------------------------------------------------------------------


def test_an_admin_sets_a_members_policy(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    covered = flow.agent(make_client, owner)
    cover = flow.agent(make_client, owner)
    response = owner.patch(
        f"/projects/maintainer/maity/members/{covered.id}",
        {
            "availability_policy": {
                "on_unavailable": "substitute",
                "substitutes": [cover.id, "role:reviewer", owner.id],
            }
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["availability_policy"] == {
        "on_unavailable": "substitute",
        "substitutes": [cover.id, "role:reviewer", owner.id],
        "grace_minutes": 15,
    }
    updated = events(migrated, "member_updated")[-1]
    assert updated.payload["changed"] == ["availability_policy"]
    # Fields not named keep their value.
    owner.patch(
        f"/projects/maintainer/maity/members/{covered.id}",
        {"availability_policy": {"grace_minutes": 0}},
    )
    assert member(owner, covered.id)["availability_policy"]["on_unavailable"] == "substitute"


@pytest.mark.parametrize(
    ("policy", "field", "code"),
    [
        ({"on_unavailable": "panic"}, "on_unavailable", "unknown"),
        ({"on_unavailable": "substitute"}, "substitutes", "required"),
        ({"grace_minutes": 1441}, "grace_minutes", "out_of_range"),
        ({"substitutes": ["SELF"]}, "substitutes", "self"),
        ({"substitutes": ["agt-nobody"]}, "substitutes", "not_a_member"),
        ({"substitutes": ["role:boss"]}, "substitutes", "unknown_role"),
    ],
)
def test_a_bad_policy_is_invalid(
    owner: flow.Human,
    make_client: ClientFactory,
    policy: dict[str, Any],
    field: str,
    code: str,
) -> None:
    agent = flow.agent(make_client, owner)
    if policy.get("substitutes") == ["SELF"]:
        policy = {"substitutes": [agent.id]}
    response = owner.patch(
        f"/projects/maintainer/maity/members/{agent.id}", {"availability_policy": policy}
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {f"availability_policy.{field}": code}


def test_a_human_sets_their_own_policy_and_no_agent_decides_for_a_human(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    second = other_human(make_client, migrated)
    agent = flow.agent(make_client, owner)
    agent.resume()
    own = second.patch(
        f"/projects/maintainer/maity/members/{second.id}",
        {"availability_policy": {"on_unavailable": "substitute", "substitutes": [agent.id]}},
    )
    assert own.status_code == 200, own.text
    # members:admin for anything else, as before.
    assert (
        second.patch(
            f"/projects/maintainer/maity/members/{second.id}", {"areas": ["web/"]}
        ).status_code
        == 403
    )
    assert (
        second.patch(
            f"/projects/maintainer/maity/members/{agent.id}",
            {"availability_policy": {"grace_minutes": 5}},
        ).status_code
        == 403
    )
    # An agent learns first that this is a human's call (§2.3).
    for target, body in (
        (second.id, {"grace_minutes": 5}),
        (agent.id, {"on_unavailable": "substitute", "substitutes": [owner.id]}),
    ):
        refused = agent.patch(
            f"/projects/maintainer/maity/members/{target}", {"availability_policy": body}
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["reason"] == "humans_only"


def test_removing_a_substitute_takes_it_off_every_list(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    covered = flow.agent(make_client, owner)
    cover = flow.agent(make_client, owner)
    owner.patch(
        f"/projects/maintainer/maity/members/{covered.id}",
        {"availability_policy": {"on_unavailable": "substitute", "substitutes": [cover.id]}},
    )
    assert owner.delete(f"/projects/maintainer/maity/members/{cover.id}").status_code == 200
    assert member(owner, covered.id)["availability_policy"] == {
        "on_unavailable": "wait",  # an empty list with substitute is invalid
        "substitutes": [],
        "grace_minutes": 15,
    }
    assert events(migrated, "member_updated")[-1].payload["changed"] == ["availability_policy"]


# --- the coordinator seats (§6.1) -------------------------------------------------------------


def test_the_coordinator_seats_are_policy_fields_kept_by_a_preset(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    lead = flow.agent(make_client, owner, role="admin")
    worker = flow.agent(make_client, owner)
    policy = owner.get("/projects/maintainer/maity").json()["policy"]
    assert policy["coordinator"] == "trust:admin" and policy["coordinator_substitute"] is None

    def refused(change: dict[str, Any]) -> Any:
        response = owner.patch("/projects/maintainer/maity", {"policy": change, "reason": "test"})
        assert response.status_code == 400, response.text
        return response.json()["error"]["details"]["fields"]

    assert refused({"coordinator": owner.id}) == {"policy.coordinator": "not_an_agent_member"}
    assert refused({"coordinator_substitute": worker.id}) == {
        "policy.coordinator_substitute": "not_an_agent_admin"
    }
    response = owner.patch(
        "/projects/maintainer/maity",
        {"policy": {"coordinator": worker.id, "coordinator_substitute": lead.id}, "reason": "t"},
    )
    assert response.status_code == 200, response.text
    kept = owner.patch(
        "/projects/maintainer/maity", {"policy": {"preset": "solo"}, "reason": "t"}
    ).json()
    assert kept["policy"]["coordinator"] == worker.id
    assert kept["policy"]["coordinator_substitute"] == lead.id
    # Removing them resets both seats in one policy_changed.
    owner.delete(f"/projects/maintainer/maity/members/{worker.id}")
    owner.delete(f"/projects/maintainer/maity/members/{lead.id}")
    policy = owner.get("/projects/maintainer/maity").json()["policy"]
    assert policy["coordinator"] == "trust:admin" and policy["coordinator_substitute"] is None
    reset = [
        e for e in events(migrated, "policy_changed") if e.payload["reason"] == "member_removed"
    ]
    assert [
        (e.payload["new"]["coordinator"], e.payload["new"]["coordinator_substitute"]) for e in reset
    ] == [("trust:admin", lead.id), ("trust:admin", None)]


def test_the_coordinator_going_out_also_tells_the_owners(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    lead = flow.agent(make_client, owner, role="admin")
    lead.resume()
    lead.post("/me/limit", {"until": z(now[0] + timedelta(hours=1))})
    changed = events(migrated, "member_availability_changed")[-1]
    assert changed.audience == [f"member:{owner.id}", "trust:admin", "trust:owner"]


# --- a runner's rate limit (§15.7) ------------------------------------------------------------


def test_a_runners_rate_limit_is_the_agents_limit_until_the_next_report(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_placements import REPOSITORY, Setup, allow_instances, placed, report
    from tests.test_runner_stream import attach, hello
    from tests.test_runners import paired

    human = flow.human(make_client, migrated)
    flow.project(human, repository={"url": REPOSITORY})
    runner = paired(make_client, human)
    attach(human, runner)
    runner_client = make_client()
    assert hello(runner_client, runner).status_code == 200
    s = Setup(human, runner, runner_client, flow.agent(make_client, human), migrated)
    allow_instances(migrated, s.agent.id, 2)  # the joined clone and the placement's (§15.5)
    s.agent.resume()  # the run the runner started
    placement = placed(s)
    assert report(s, placement, 1).status_code == 200
    retry_at = clock.now().replace(microsecond=0) + timedelta(hours=4)
    missing = report(s, placement, 2, state="rate_limited", reason="quota")
    assert missing.json()["error"]["details"]["fields"] == {
        "retry_at": "required_with_rate_limited"
    }
    far = report(
        s,
        placement,
        2,
        state="rate_limited",
        reason="quota",
        retry_at=z(clock.now() + timedelta(days=8)),
    )
    assert far.json()["error"]["details"]["fields"] == {"retry_at": "too_far"}
    limited = report(
        s,
        placement,
        2,
        state="rate_limited",
        reason="quota",
        detail="reset_unknown",
        exit_code=1,
        retry_at=z(retry_at),
    )
    assert limited.status_code == 200, limited.text
    shown = member(s.owner, s.agent.id)["availability"]
    assert shown["state"] == "limited"
    assert (shown["until"], shown["source"], shown["harness"], shown["reason"]) == (
        z(retry_at),
        "runner",
        "claude-code",
        "quota",
    )
    changed = events(migrated, "member_availability_changed")
    assert changed[-1].actor_runner_id == s.runner.id
    assert report(s, placement, 3, state="starting").status_code == 200
    assert member(s.owner, s.agent.id)["availability"]["state"] != "limited"
    # The limit passing under a runner is the runner's restart: no member_limit_ended.
    report(s, placement, 4, state="rate_limited", reason="quota", retry_at=z(retry_at))
    clock.set_source(lambda: retry_at + timedelta(seconds=1))
    availability.sweep(migrated)
    assert events(migrated, "member_limit_ended") == []


# --- review of #262 -------------------------------------------------------------------------


def _lease(engine: Engine, card_id: str) -> datetime:
    with engine.connect() as conn:
        found: datetime = conn.execute(
            select(t.card.c.lease_until).where(t.card.c.id == card_id)
        ).scalar_one()
        return found


def test_an_ordinary_call_never_shortens_a_limits_hold(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    card = task(owner)
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    until = now[0] + timedelta(hours=5)
    agent.post("/me/limit", {"until": z(until)})
    held = until + timedelta(minutes=15)
    assert _lease(migrated, card["id"]) == held
    assert agent.get("/me").status_code == 200  # a call that renews leases
    assert _lease(migrated, card["id"]) == held


def test_renewals_and_new_limits_never_pass_the_outages_24_hours(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    card = task(owner)
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    start = now[0]
    agent.post("/me/limit", {"until": z(start + timedelta(days=6))})
    cap = start + availability.LEASE_HOLD
    assert _lease(migrated, card["id"]) == cap
    now[0] = start + timedelta(hours=23)
    agent.post("/me/limit", {"until": z(now[0] + timedelta(days=6))})  # renews, then holds
    assert _lease(migrated, card["id"]) == cap


def test_a_limit_renewed_after_the_expiry_read_it_is_not_cleared(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    agent.post("/me/limit", {"until": z(now[0] + timedelta(hours=1))})
    now[0] += timedelta(hours=1, seconds=1)
    later = now[0] + timedelta(hours=2)
    with migrated.begin() as conn:
        project = conn.execute(select(t.project)).one()
        [due] = availability.due_limits(conn, project.id)
        # A renewal lands between the read and the clearing.
        conn.execute(
            update(t.membership).where(t.membership.c.id == due.id).values(limit_until=later)
        )
        assert availability.end_limit(conn, project, due) is False
        stored = conn.execute(
            select(t.membership.c.limit_until).where(t.membership.c.id == due.id)
        ).scalar_one()
    assert stored == later
    assert events(migrated, "member_limit_ended") == []


def test_a_pause_on_top_of_a_limit_keeps_its_cap_and_a_pause_alone_holds_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    agent = flow.agent(make_client, owner)
    agent.resume()
    card = task(owner)
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    start = now[0]
    agent.post("/me/limit", {"until": z(start + timedelta(days=6))})
    cap = start + availability.LEASE_HOLD
    owner.patch(f"/projects/maintainer/maity/members/{agent.id}", {"paused": {"reason": "hold"}})
    now[0] = start + timedelta(hours=23)
    agent.post("/me/limit", {"until": z(now[0] + timedelta(days=6))})
    assert _lease(migrated, card["id"]) == cap
    # Without the limit, the pause alone: an ordinary renewal, no hold.
    agent.post("/me/limit", {"until": None})
    assert agent.get("/me").status_code == 200
    assert _lease(migrated, card["id"]) == now[0] + timedelta(seconds=7200)


def test_an_admin_agent_sets_a_members_policy_and_asks_for_a_reviewers(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    lead = flow.agent(make_client, owner, role="admin")
    worker = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    body = {"availability_policy": {"on_unavailable": "substitute", "substitutes": [lead.id]}}
    direct = lead.patch(f"/projects/maintainer/maity/members/{worker.id}", body)
    assert direct.status_code == 200, direct.text
    assert direct.json()["availability_policy"]["substitutes"] == [lead.id]
    asked = lead.patch(f"/projects/maintainer/maity/members/{reviewer.id}", body)
    assert asked.status_code == 202, asked.text
    assert asked.json()["title"] == f"Change cover for {asked.json()['title'].split()[-1]}"
    assert asked.json()["class"] == "consent"
    # Its own policy is not an admin agent's to set.
    assert lead.patch(f"/projects/maintainer/maity/members/{lead.id}", body).status_code == 403


def test_a_cover_proposal_whose_substitute_left_does_not_apply_at_go(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    lead = flow.agent(make_client, owner, role="admin")
    reviewer = flow.agent(make_client, owner, role="reviewer")
    stand_in = flow.agent(make_client, owner)
    body = {"availability_policy": {"on_unavailable": "substitute", "substitutes": [stand_in.id]}}
    asked = lead.patch(f"/projects/maintainer/maity/members/{reviewer.id}", body)
    assert asked.status_code == 202, asked.text
    assert owner.delete(f"/projects/maintainer/maity/members/{stand_in.id}").status_code == 200
    go = owner.post(
        f"/projects/maintainer/maity/requests/{asked.json()['id']}/answer", {"reply_id": "go"}
    )
    assert go.status_code == 400, go.text
    assert go.json()["error"]["details"]["fields"] == {
        "availability_policy.substitutes": "not_a_member"
    }
    still = owner.get(f"/projects/maintainer/maity/requests/{asked.json()['id']}").json()
    assert still["status"] == "open"
    assert member(owner, reviewer.id)["availability_policy"]["on_unavailable"] == "wait"


def test_seat_resets_name_the_humans_who_decide(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    covered = flow.agent(make_client, owner)
    cover = flow.agent(make_client, owner)
    owner.patch(
        f"/projects/maintainer/maity/members/{covered.id}",
        {"availability_policy": {"on_unavailable": "substitute", "substitutes": [cover.id]}},
    )
    owner.delete(f"/projects/maintainer/maity/members/{cover.id}")
    reset = [e for e in events(migrated, "member_updated") if e.payload.get("changed")][-1]
    assert reset.audience[:2] == ["all", f"member:{owner.id}"]


def test_a_state_never_stored_reads_the_same_since_on_every_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """An agent that never resumed has no announced state; its `since` is its joining,
    never the time of the read, so two reads (and a repeated removal) agree."""
    agent = flow.agent(make_client, owner)
    with migrated.connect() as conn:
        joined = conn.execute(
            select(t.membership.c.joined_at).where(t.membership.c.agent_id == agent.id)
        ).scalar_one()
    first = member(owner, agent.id)["availability"]
    now[0] += timedelta(minutes=1)
    second = member(owner, agent.id)["availability"]
    assert first == second == {"state": "offline", "since": z(joined)}


def test_one_removal_resets_every_policy_seat_in_one_policy_changed(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The arbiter seat and the coordinator seat named the same agent: one event (§6.2)."""
    flow.agent(make_client, owner, role="admin")  # an admin stays: the arbiter goes to role
    worker = flow.agent(make_client, owner)
    response = owner.patch(
        "/projects/maintainer/maity",
        {"policy": {"coordinator": worker.id, "contract_arbiter": worker.id}, "reason": "t"},
    )
    assert response.status_code == 200, response.text
    owner.delete(f"/projects/maintainer/maity/members/{worker.id}")
    reset = [
        e for e in events(migrated, "policy_changed") if e.payload["reason"] == "member_removed"
    ]
    assert len(reset) == 1
    new = reset[0].payload["new"]
    assert (new["coordinator"], new["contract_arbiter"]) == ("trust:admin", "trust:admin")
    assert f"member:{owner.id}" in reset[0].audience


# --- pins for the clean-up of tsk-mpqqc07cww6v: what stays as it is -------------------------


def _row(**values: Any) -> Any:
    from types import SimpleNamespace

    base = {
        "agent_id": None,
        "human_id": None,
        "trust": "member",
        "paused_since": None,
        "limit_until": None,
        "limit_source": None,
        "limit_harness": None,
        "limit_reason": None,
    }
    return SimpleNamespace(**{**base, **values})


def test_computed_reads_the_pause_the_limits_the_dormancy_and_the_absence_in_that_order() -> None:
    """`computed` (§6.12): a pause before an agent's limit, its limit before the dormancy;
    a human's own limit before the owner's absence, the absence for an owner only; then the
    presence."""
    from types import SimpleNamespace

    now = datetime(2026, 12, 1, tzinfo=UTC)
    ahead, past = now + timedelta(hours=1), now - timedelta(hours=1)
    project = SimpleNamespace(absence_until=ahead)
    no_absence = SimpleNamespace(absence_until=None)
    human = SimpleNamespace(limit_until=ahead, limit_reason="r", limit_show_reason_in=["a/b"])
    no_human_limit = SimpleNamespace(limit_until=past, limit_reason=None, limit_show_reason_in=None)
    limited = {"limit_until": ahead, "limit_source": "self", "limit_harness": "h"}
    agent = _row(agent_id="agt-x", **limited)
    assert availability.computed(
        _row(agent_id="agt-x", paused_since=now, **limited), "online", None, project, now
    ) == {"state": "paused"}
    assert availability.computed(agent, "offline", None, project, now, dormant=True) == {
        "state": "limited",
        "until": ahead,
        "source": "self",
        "harness": "h",
        "reason": None,
    }
    assert availability.computed(
        _row(agent_id="agt-x", limit_until=past), "online", None, project, now, dormant=True
    ) == {"state": "limited", "until": None, "source": "dormant"}
    assert availability.computed(
        _row(agent_id="agt-x", trust="owner"), "offline", None, project, now
    ) == {"state": "offline"}
    owner_row = _row(human_id="hum-x", trust="owner")
    assert availability.computed(owner_row, "online", human, project, now) == {
        "state": "limited",
        "until": ahead,
        "source": "self",
        "reason": "r",
        "show_reason_in": ["a/b"],
    }
    assert availability.computed(owner_row, "online", no_human_limit, project, now) == {
        "state": "limited",
        "until": ahead,
        "source": "absence",
    }
    assert availability.computed(owner_row, "online", None, project, now)["source"] == "absence"
    assert availability.computed(
        _row(human_id="hum-x"), "online", no_human_limit, project, now
    ) == {"state": "available"}
    assert availability.computed(owner_row, "offline", no_human_limit, no_absence, now) == {
        "state": "offline"
    }


def test_hold_cap_holds_for_a_stored_limit_or_the_owners_absence_and_nothing_else(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """`hold_cap` (§6.12): 24 hours after the outage began while an agent's own stored limit
    is live (a pause on top of it or not, the dormancy never), or a human's own limit, or,
    for the owner only, the owner's absence; None otherwise, and for a membership that does
    not exist."""
    agent = flow.agent(make_client, owner)
    second = other_human(make_client, migrated)
    start = now[0] - timedelta(hours=2)
    ahead, past = now[0] + timedelta(hours=1), now[0] - timedelta(minutes=1)
    with migrated.begin() as conn:
        rows = {
            r.agent_id or r.human_id: r
            for r in conn.execute(select(t.membership).where(t.membership.c.active.is_(True)))
        }
        mine, theirs, its = rows[owner.id].id, rows[second.id].id, rows[agent.id].id
        conn.execute(update(t.membership).values(outage_since=start))
        project_id = rows[owner.id].project_id

        def cap(membership_id: int) -> datetime | None:
            return availability.hold_cap(conn, membership_id, now[0])

        held = start + availability.LEASE_HOLD
        assert (cap(mine), cap(theirs), cap(its), cap(10**9)) == (None, None, None, None)
        conn.execute(update(t.membership).where(t.membership.c.id == its).values(limit_until=past))
        assert cap(its) is None
        conn.execute(update(t.membership).where(t.membership.c.id == its).values(limit_until=ahead))
        assert cap(its) == held
        conn.execute(
            update(t.membership).where(t.membership.c.id == its).values(paused_since=now[0])
        )
        assert cap(its) == held
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == its)
            .values(outage_since=None, limit_until=past)
        )
        assert cap(its) is None
        conn.execute(update(t.membership).where(t.membership.c.id == its).values(limit_until=ahead))
        assert cap(its) == now[0] + availability.LEASE_HOLD  # no outage stored: from now
        # A human's limit stored on the membership counts for nothing: the account's does.
        conn.execute(
            update(t.membership).where(t.membership.c.id == mine).values(limit_until=ahead)
        )
        assert cap(mine) is None
        conn.execute(
            update(t.project).where(t.project.c.id == project_id).values(absence_until=ahead)
        )
        assert (cap(mine), cap(theirs)) == (held, None)
        conn.execute(
            update(t.project).where(t.project.c.id == project_id).values(absence_until=past)
        )
        assert cap(mine) is None
        conn.execute(update(t.human).where(t.human.c.id == second.id).values(limit_until=ahead))
        assert (cap(mine), cap(theirs)) == (None, held)
        conn.execute(update(t.human).where(t.human.c.id == second.id).values(limit_until=past))
        assert cap(theirs) is None


def test_a_humans_limit_cleared_or_expired_leaves_none_of_its_four_fields(
    owner: flow.Human, migrated: Engine, now: list[datetime]
) -> None:
    """`until: null` from a human, and the expiry at `until`, clear `limit_until`,
    `limit_since`, `limit_reason` and `limit_show_reason_in`; the expiry returns whose it
    cleared, and a limit declared again since its read stays."""

    def stored() -> tuple[Any, ...]:
        with migrated.connect() as conn:
            row = conn.execute(select(t.human).where(t.human.c.id == owner.id)).one()
        return (row.limit_until, row.limit_since, row.limit_reason, row.limit_show_reason_in)

    until = now[0] + timedelta(hours=2)
    body = {"until": z(until), "reason": "away", "show_reason_in": ["maintainer/maity"]}
    assert owner.post("/me/limit", body).status_code == 200
    assert stored() == (until, now[0], "away", ["maintainer/maity"])
    assert owner.post("/me/limit", {"until": None}).status_code == 200
    assert stored() == (None, None, None, None)
    assert owner.post("/me/limit", body).status_code == 200
    now[0] = until
    with migrated.begin() as conn:
        assert availability.expire_human_limits(conn) == [owner.id]
    assert stored() == (None, None, None, None)
    with migrated.begin() as conn:
        assert availability.expire_human_limits(conn) == []


def test_the_availability_audiences_keep_their_order(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """`member_availability_changed`: boss, the agent's human when a member, the admins,
    the coordinator; `member_limit_ended`: the coordinator, then the human. Pinned as
    stored, the order included."""
    boss = flow.agent(make_client, owner, role="admin")
    agent = flow.agent(make_client, owner)
    agent.resume()
    set_boss = owner.patch(
        f"/projects/maintainer/maity/members/{agent.id}", {"reports_to": boss.id}
    )
    assert set_boss.status_code == 200, set_boss.text
    until = now[0] + timedelta(hours=1)
    agent.post("/me/limit", {"until": z(until)})
    [changed] = [
        e
        for e in events(migrated, "member_availability_changed")
        if e.payload["member_id"] == agent.id
    ]
    assert changed.audience == [f"member:{boss.id}", f"member:{owner.id}", "trust:admin"]
    now[0] = until + timedelta(seconds=1)
    availability.sweep(migrated)
    [ended] = events(migrated, "member_limit_ended")
    assert ended.audience == ["trust:admin", f"member:{owner.id}"]
