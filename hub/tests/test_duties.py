"""The agent calendar's duties and routes, C1 (docs/api.md §21.1, §21.5): who keeps a duty,
what a write checks, the bounds on an agent's own duties, and the routes C3 completes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.duties import schedule as sched
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows, same_for_3_and_30

BASE = "/projects/maintainer/maity"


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


@pytest.fixture
def agent(make_client: ClientFactory, owner: flow.Human) -> flow.Agent:
    return flow.agent(make_client, owner)


def hhmm(moment: datetime, minutes: int = 60) -> str:
    return (moment + timedelta(minutes=minutes)).strftime("%H:%M")


def body(agent_id: str, now: list[datetime], **fields: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "owner": f"member:{agent_id}",
        "title": "Read the overnight CI failures",
        "schedule": {"recurrence": {"freq": "daily"}, "times": [hhmm(now[0])], "timezone": "UTC"},
        "reason": "a test duty",
    }
    found.update(fields)
    return found


def create(who: Any, payload: dict[str, Any]) -> Any:
    return who.post(f"{BASE}/duties", payload)


def delete(who: Any, duty_id: str, payload: dict[str, Any]) -> Any:
    headers = {"X-CSRF-Token": who.csrf} if isinstance(who, flow.Human) else who.auth | who.key()
    return who.client.request(
        "DELETE", f"/api/v1{BASE}/duties/{duty_id}", json=payload, headers=headers
    )


def fields_of(answer: Any) -> Any:
    return answer.json()["error"]["details"].get("fields")


def reason_of(answer: Any) -> Any:
    return answer.json()["error"]["details"].get("reason")


def kinds(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


# --- create and read --------------------------------------------------------------------------


def test_the_owner_sets_a_duty_for_its_agent(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    made = create(owner, body(agent.id, now))
    assert made.status_code == 201, made.text
    duty = made.json()
    assert duty["id"].startswith("dty-")
    assert duty["owner"] == f"member:{agent.id}"
    assert duty["created_by"] == owner.id
    assert duty["edited_by"] is None and duty["edited_at"] is None
    assert duty["escalate_to"] == "reports_to"
    assert (duty["remind_minutes"], duty["escalate_after"], duty["max_snoozes"]) == (30, 3, 3)
    assert duty["enabled"] is True and duty["version"] == 1
    assert duty["next_due_at"] == clock.rfc3339(now[0] + timedelta(minutes=60))
    changed = kinds(migrated, "duty_changed")
    assert [e.payload["change"] for e in changed] == ["created"]
    assert changed[0].payload["by"] == owner.id
    assert changed[0].payload["reason"] == "a test duty"  # kept in the event (§21.1, "Writes")
    assert f"member:{agent.id}" in changed[0].audience
    assert agent.get(f"{BASE}/duties/{duty['id']}").json() == duty
    listed = agent.get(f"{BASE}/duties", params={"owner": "member:me"}).json()
    assert [d["id"] for d in listed["items"]] == [duty["id"]]
    assert listed["next_cursor"] is None


def test_an_agent_keeps_its_own_duties_but_not_one_set_by_others(
    owner: flow.Human, agent: flow.Agent, now: list[datetime]
) -> None:
    own = create(agent, body(agent.id, now))
    assert own.status_code == 201, own.text
    assert own.json()["created_by"] == agent.id
    changed = agent.patch(
        f"{BASE}/duties/{own.json()['id']}", {"remind_minutes": 45, "reason": "slower"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 2
    theirs = create(
        owner, body(agent.id, now, schedule={"at": clock.rfc3339(now[0] + timedelta(hours=5))})
    )
    assert theirs.status_code == 201, theirs.text
    refused = agent.patch(
        f"{BASE}/duties/{theirs.json()['id']}", {"remind_minutes": 45, "reason": "mine now"}
    )
    assert refused.status_code == 403
    assert reason_of(refused) == "not_duty_keeper"
    assert delete(agent, theirs.json()["id"], {"reason": "gone"}).status_code == 403


@pytest.mark.parametrize(
    ("owner_value", "reason"),
    [
        ("role:nosuchrole", "unknown_role"),
        ("role:proxy", "proxy"),
        ("role:expert", "expert"),
        ("role:steward", "steward"),
        ("member:nobody", "not_a_member"),
    ],
)
def test_an_invalid_owner_is_refused(
    owner: flow.Human, agent: flow.Agent, now: list[datetime], owner_value: str, reason: str
) -> None:
    refused = create(owner, body(agent.id, now, owner=owner_value))
    assert refused.status_code == 400
    assert fields_of(refused) == {"owner": reason}


def test_a_human_holds_no_duty(owner: flow.Human, now: list[datetime]) -> None:
    refused = create(owner, body(owner.id, now))
    assert refused.status_code == 400
    assert fields_of(refused) == {"owner": "not_an_agent"}


def test_every_write_needs_a_reason(
    owner: flow.Human, agent: flow.Agent, now: list[datetime]
) -> None:
    payload = body(agent.id, now)
    del payload["reason"]
    refused = create(owner, payload)
    assert refused.status_code == 400
    assert fields_of(refused) == {"reason": "required"}


@pytest.mark.parametrize(
    ("schedule", "fields"),
    [
        (
            {"recurrence": {"freq": "daily"}, "times": ["07:30", "07:40"], "timezone": "UTC"},
            {"schedule": "too_close"},
        ),
        (
            {"recurrence": {"freq": "daily"}, "times": ["07:30", "07:30"], "timezone": "UTC"},
            {"schedule.times": "not_distinct"},
        ),
        (
            {"recurrence": {"freq": "daily"}, "times": ["7:30"], "timezone": "UTC"},
            {"schedule.times": "format"},
        ),
        (
            {"recurrence": {"freq": "daily"}, "times": ["07:30"], "timezone": "Mars/Base"},
            {"schedule.timezone": "unknown_timezone"},
        ),
        (
            {"recurrence": {"freq": "hourly"}, "times": ["07:30"], "timezone": "UTC"},
            {"schedule.recurrence.freq": "unknown"},
        ),
        ({"at": "2020-01-01T00:00:00Z"}, {"schedule.at": "out_of_range"}),
        ({"at": "20991201T120000Z"}, {"schedule.at": "format"}),
        ({"at": "2099-12-01 12:00:00+00:00"}, {"schedule.at": "format"}),
        (
            {"recurrence": {"freq": "daily", "note": "x"}, "times": ["07:30"], "timezone": "UTC"},
            {"schedule.recurrence.note": "unknown"},
        ),
        (
            {
                "recurrence": {"freq": "weekly", "weekdays": ["mon", "mon"]},
                "times": ["07:30"],
                "timezone": "UTC",
            },
            {"schedule.recurrence.weekdays": "not_distinct"},
        ),
        (
            {
                "recurrence": {
                    "freq": "monthly",
                    "month_weekday": {"ordinal": 1, "weekday": "mon", "pad": "x" * 100},
                },
                "times": ["07:30"],
                "timezone": "UTC",
            },
            {"schedule.recurrence.month_weekday": "invalid"},
        ),
    ],
)
def test_a_schedule_is_checked(
    owner: flow.Human, agent: flow.Agent, now: list[datetime], schedule: Any, fields: Any
) -> None:
    refused = create(owner, body(agent.id, now, schedule=schedule))
    assert refused.status_code == 400, refused.text
    assert fields_of(refused) == fields


def raw_post(who: flow.Human, path: str, payload: dict[str, Any]) -> Any:
    """`payload` as ASCII JSON, so a lone surrogate travels as its escape."""
    import json

    headers = {"X-CSRF-Token": who.csrf, "Content-Type": "application/json"}
    return who.client.post(f"/api/v1{path}", content=json.dumps(payload), headers=headers)


@pytest.mark.parametrize("bad", ["a\ud800b", "a\x00b"])
@pytest.mark.parametrize("field", ["body", "owner", "escalate_to", "reason"])
def test_a_nul_or_lone_surrogate_is_a_control_character(
    owner: flow.Human,
    agent: flow.Agent,
    migrated: Engine,
    now: list[datetime],
    field: str,
    bad: str,
) -> None:
    refused = raw_post(owner, f"{BASE}/duties", body(agent.id, now, **{field: bad}))
    assert refused.status_code == 400, refused.text
    assert fields_of(refused) == {field: "control_character"}
    with migrated.connect() as conn:
        assert conn.execute(select(t.duty.c.id)).first() is None


@pytest.mark.parametrize("bad", ["a\ud800b", "a\x00b"])
def test_a_skip_reason_or_done_note_with_a_control_character_is_refused(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime], bad: str
) -> None:
    from maity_hub.duties import worker

    create(owner, body(agent.id, now))
    now[0] += timedelta(minutes=61)
    worker.sweep(migrated)
    [item] = owner.get(f"{BASE}/duty-occurrences").json()["items"]
    path = f"{BASE}/duty-occurrences/{item['id']}"
    skipped = raw_post(owner, f"{path}/skip", {"reason": bad})
    assert skipped.status_code == 400, skipped.text
    assert fields_of(skipped) == {"reason": "control_character"}
    done = raw_post(owner, f"{path}/done", {"note": bad})
    assert done.status_code == 400, done.text
    assert fields_of(done) == {"note": "control_character"}


def test_two_times_a_dst_gap_moves_onto_one_instant_are_one() -> None:
    # 02:00 and 02:30 do not exist on 2027-03-28 in Vienna: both open at 03:00 local.
    schedule = {
        "recurrence": {"freq": "daily"},
        "times": ["02:00", "02:30"],
        "timezone": "Europe/Vienna",
    }
    start = datetime(2027, 3, 27, 12, 0, tzinfo=UTC)
    found = sched.due_between(schedule, start, start + timedelta(days=1), start)
    assert found == [datetime(2027, 3, 28, 1, 0, tzinfo=UTC)]


@pytest.mark.parametrize("times", [["08:00", "18:00"], ["18:00", "08:00"]])
def test_a_weekly_interval_counts_from_the_earliest_of_all_times(times: list[str]) -> None:
    # Biweekly on Monday and Wednesday, set on Wednesday 2027-01-06 at 12:00: that day's 18:00
    # is the first due time, whatever the order of `times`, and its week is the counted one.
    schedule = {
        "recurrence": {"freq": "weekly", "interval": 2, "weekdays": ["mon", "wed"]},
        "times": times,
        "timezone": "UTC",
    }
    set_at = datetime(2027, 1, 6, 12, 0, tzinfo=UTC)
    found = sched.due_between(schedule, set_at, set_at + timedelta(days=14), set_at)
    assert found == [
        datetime(2027, 1, 6, 18, 0, tzinfo=UTC),
        datetime(2027, 1, 18, 8, 0, tzinfo=UTC),
        datetime(2027, 1, 18, 18, 0, tzinfo=UTC),
        datetime(2027, 1, 20, 8, 0, tzinfo=UTC),
    ]


def test_two_own_duties_on_one_instant_are_too_close(
    agent: flow.Agent, now: list[datetime]
) -> None:
    schedule = {"recurrence": {"freq": "daily"}, "times": ["10:00"], "timezone": "UTC"}
    first = create(agent, body(agent.id, now, schedule=schedule))
    assert first.status_code == 201, first.text
    same = create(agent, body(agent.id, now, schedule=schedule))
    assert same.status_code == 400, same.text
    assert fields_of(same) == {"schedule": "too_close"}


def test_a_patch_that_keeps_the_schedule_is_spaced_from_the_duty_s_own_anchor(
    agent: flow.Agent, now: list[datetime]
) -> None:
    # Two biweekly own duties five minutes apart on alternate weeks never meet; a later edit
    # of another field of the first counts its weeks from its own anchor, not from the edit.
    from maity_hub.jourfixe.schedule import WEEKDAYS

    weekday = WEEKDAYS[(now[0] + timedelta(days=2)).weekday()]

    def biweekly(at: str) -> dict[str, Any]:
        rule = {"freq": "weekly", "interval": 2, "weekdays": [weekday]}
        return {"recurrence": rule, "times": [at], "timezone": "UTC"}

    first = create(agent, body(agent.id, now, schedule=biweekly("10:00")))
    assert first.status_code == 201, first.text
    now[0] += timedelta(days=7)
    other = create(agent, body(agent.id, now, schedule=biweekly("10:05")))
    assert other.status_code == 201, other.text
    edit = agent.patch(
        f"{BASE}/duties/{first.json()['id']}", {"remind_minutes": 45, "reason": "slower"}
    )
    assert edit.status_code == 200, edit.text


def test_an_agents_own_duties_are_bounded(agent: flow.Agent, now: list[datetime]) -> None:
    def times(start: int) -> list[str]:
        return [f"{(start + 15 * i) // 60:02d}:{(start + 15 * i) % 60:02d}" for i in range(24)]

    for start in (0, 6 * 60):
        made = create(
            agent,
            body(
                agent.id,
                now,
                schedule={
                    "recurrence": {"freq": "daily"},
                    "times": times(start),
                    "timezone": "UTC",
                },
            ),
        )
        assert made.status_code == 201, made.text
    refused = create(
        agent,
        body(
            agent.id,
            now,
            schedule={"recurrence": {"freq": "daily"}, "times": ["13:00"], "timezone": "UTC"},
        ),
    )
    assert refused.status_code == 400
    assert fields_of(refused) == {"schedule": "too_many_due_times"}


def test_an_agents_own_duties_keep_15_minutes_between_them(
    agent: flow.Agent, now: list[datetime]
) -> None:
    first = create(
        agent,
        body(
            agent.id,
            now,
            schedule={"recurrence": {"freq": "daily"}, "times": ["10:00"], "timezone": "UTC"},
        ),
    )
    assert first.status_code == 201, first.text
    close = create(
        agent,
        body(
            agent.id,
            now,
            schedule={"recurrence": {"freq": "daily"}, "times": ["10:10"], "timezone": "UTC"},
        ),
    )
    assert close.status_code == 400
    assert fields_of(close) == {"schedule": "too_close"}


def test_twenty_enabled_own_duties_at_most(agent: flow.Agent, now: list[datetime]) -> None:
    for i in range(20):
        at = f"{i:02d}:00"
        made = create(
            agent,
            body(
                agent.id,
                now,
                schedule={"recurrence": {"freq": "daily"}, "times": [at], "timezone": "UTC"},
            ),
        )
        assert made.status_code == 201, made.text
    refused = create(
        agent,
        body(
            agent.id,
            now,
            schedule={"recurrence": {"freq": "daily"}, "times": ["21:00"], "timezone": "UTC"},
        ),
    )
    assert refused.status_code == 400
    assert fields_of(refused) == {"owner": "too_many"}


# --- changes ----------------------------------------------------------------------------------


def test_a_text_change_names_both_and_sets_the_editor(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    duty = create(agent, body(agent.id, now)).json()
    path = f"{BASE}/duties/{duty['id']}"
    alone = owner.patch(path, {"title": "Something else", "reason": "clearer"})
    assert alone.status_code == 400
    assert fields_of(alone) == {"body": "text_whole"}
    edited = owner.patch(path, {"title": "Something else", "body": None, "reason": "clearer"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["edited_by"] == owner.id
    assert edited.json()["created_by"] == agent.id
    last = kinds(migrated, "duty_changed")[-1]
    assert last.payload["change"] == "updated"
    assert last.payload["fields"] == ["body", "title"]
    assert f"member:{agent.id}" in last.audience
    fixed = owner.patch(path, {"owner": f"member:{agent.id}", "reason": "move"})
    assert fixed.status_code == 400
    assert fields_of(fixed) == {"owner": "fixed"}


def test_a_stale_base_version_is_a_conflict(
    owner: flow.Human, agent: flow.Agent, now: list[datetime]
) -> None:
    duty = create(owner, body(agent.id, now)).json()
    stale = owner.patch(
        f"{BASE}/duties/{duty['id']}", {"enabled": False, "reason": "off", "base_version": 7}
    )
    assert stale.status_code == 409
    details = stale.json()["error"]["details"]
    assert (details["current_version"], details["base_version"]) == (1, 7)


def test_a_delete_answers_the_duty_as_it_was_and_skips_its_pending_occurrence(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    from maity_hub.duties import worker

    duty = create(owner, body(agent.id, now)).json()
    now[0] += timedelta(minutes=61)
    worker.sweep(migrated)
    gone = delete(owner, duty["id"], {"reason": "not needed"})
    assert gone.status_code == 200, gone.text
    assert gone.json()["id"] == duty["id"]
    assert owner.get(f"{BASE}/duties/{duty['id']}").status_code == 404
    items = owner.get(f"{BASE}/duty-occurrences", params={"duty": duty["id"]}).json()["items"]
    assert len(items) == 1
    assert items[0]["state"] == "skipped"
    assert items[0]["closed"]["reason"] == "duty_deleted"
    assert items[0]["closed"]["by"] is None
    assert (items[0]["title"], items[0]["body"], items[0]["created_by"]) == (None, None, None)
    assert [e.payload["change"] for e in kinds(migrated, "duty_changed")] == ["created", "deleted"]


def test_another_owners_admin_gets_202_consent_and_may_disable_or_delete(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    admin = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=admin.id, last_seen_at=clock.now())
    pending_create = create(admin, body(agent.id, now))
    assert pending_create.status_code == 202, pending_create.text
    req = pending_create.json()
    assert req["class"] == "consent"
    assert req["while_open"] == "wait"
    assert req["task_id"] is None
    assert req["title"].startswith("Set a duty for ")
    # Nothing created yet until the owner says go.
    assert owner.get(f"{BASE}/duties").json()["items"] == []
    duty = create(owner, body(agent.id, now)).json()
    pending_edit = admin.patch(
        f"{BASE}/duties/{duty['id']}", {"remind_minutes": 60, "reason": "slower"}
    )
    assert pending_edit.status_code == 202, pending_edit.text
    assert pending_edit.json()["title"].startswith("Change a duty of ")
    # Disable-only PATCH and DELETE take effect on the call (§21.1).
    off = admin.patch(f"{BASE}/duties/{duty['id']}", {"enabled": False, "reason": "stop it"})
    assert off.status_code == 200, off.text
    assert off.json()["enabled"] is False
    assert delete(admin, duty["id"], {"reason": "gone"}).status_code == 200


def _proxy(make_client: ClientFactory, migrated: Engine, owner: flow.Human) -> Any:
    from tests.test_proxy_go import Proxy

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    made = factory.agent(migrated, project_id, owner.id, "proxy", instance="prx1")
    return Proxy(make_client(), made)


def _unrounded(now: list[datetime]) -> None:
    """A signed call stamped before the process started is skew (§2.2): the proxy signs with
    the clock, so the fixture's minute is not rounded down here."""
    now[0] = datetime.now(UTC)


def test_a_proxy_keeps_another_members_duty_only_with_its_owners_go(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # §21.1, "The caller's own limits hold": `tasks:admin`, opened by a go for this call.
    import json

    from tests.test_proxy_go import _go

    _unrounded(now)
    proxy = _proxy(make_client, migrated, owner)
    text = json.dumps(body(agent.id, now))
    refused = proxy.call("POST", f"{BASE}/duties", text)
    assert refused.status_code == 403, refused.text
    details = refused.json()["error"]["details"]
    assert (details["reason"], details["on_request"]) == ("proxy_needs_decision", "missing")
    go = _go(owner, proxy, method="POST", path=f"{BASE}/duties", query=None, body=text)
    made = proxy.call("POST", f"{BASE}/duties", text, on_request=go)
    assert made.status_code == 201, made.text
    assert made.json()["created_by"] == proxy.agent.agent_id
    # Its occurrence too: a proxy closes it as a keeper only with a go.
    from maity_hub.duties import worker

    now[0] += timedelta(minutes=61)
    worker.sweep(migrated)
    [item] = owner.get(f"{BASE}/duty-occurrences").json()["items"]
    skip = json.dumps({"reason": "not today"})
    path = f"{BASE}/duty-occurrences/{item['id']}/skip"
    closed = proxy.call("POST", path, skip)
    assert closed.status_code == 403, closed.text
    assert reason_of(closed) == "proxy_needs_decision"
    go = _go(owner, proxy, method="POST", path=path, query=None, body=skip)
    assert proxy.call("POST", path, skip, on_request=go).status_code == 200


def test_a_proxy_that_is_the_agents_boss_still_needs_a_go(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    import json

    _unrounded(now)
    proxy = _proxy(make_client, migrated, owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == agent.id)
            .values(reports_to=proxy.agent.membership_id)
        )
    refused = proxy.call("POST", f"{BASE}/duties", json.dumps(body(agent.id, now)))
    assert refused.status_code == 403, refused.text
    assert reason_of(refused) == "proxy_needs_decision"


def test_a_guest_is_refused_before_its_owner_is_read(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(trust="guest")
        )
    refused = create(agent, body(agent.id, now))
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["scope"] == "tasks:write"


def test_a_setter_names_only_an_escalation_target_it_may_already_wake(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # §21.1, "Escalation targets": on a duty set by others, a named target is one the setter
    # may already wake under §9.6. A boss of another owner (with `line_consent`) sets a duty
    # for its subordinate; the subordinate's owner has admitted nobody for that boss.
    friend = flow.human(make_client, migrated, "friend")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=friend.id)
    lent = factory.agent(migrated, project_id, friend.id)
    peer = factory.agent(migrated, project_id, friend.id)
    boss = flow.agent(make_client, owner)
    with migrated.begin() as conn:
        boss_row = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == boss.id)
        ).scalar_one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == lent.membership_id)
            .values(reports_to=boss_row, line_consent=True)
        )
    held = create(boss, body(lent.agent_id, now, escalate_to=peer.agent_id))
    assert held.status_code == 403, held.text
    assert reason_of(held) == "escalate_not_admitted"
    # A human is no agent the gate holds, and `reports_to` names nobody: both pass.
    to_friend = create(boss, body(lent.agent_id, now, escalate_to=friend.id))
    assert to_friend.status_code == 201, to_friend.text
    duty = to_friend.json()
    edit = boss.patch(
        f"{BASE}/duties/{duty['id']}", {"escalate_to": peer.agent_id, "reason": "to the peer"}
    )
    assert edit.status_code == 403, edit.text
    assert reason_of(edit) == "escalate_not_admitted"
    # The agent's own duty is self-managed: any member of its own owner passes.
    itself = flow.Agent(make_client(), lent.value, lent.credential_id, lent.agent_id, lent.instance)
    own = create(itself, body(lent.agent_id, now, escalate_to=peer.agent_id))
    assert own.status_code == 201, own.text
    # A keeper's edit of that self-managed duty is the keeper's write: checked as its own.
    path = f"{BASE}/duties/{own.json()['id']}"
    assert boss.patch(path, {"escalate_to": None, "reason": "reset"}).status_code == 200
    again = boss.patch(path, {"escalate_to": peer.agent_id, "reason": "to the peer"})
    assert again.status_code == 403, again.text
    assert reason_of(again) == "escalate_not_admitted"


def kept_target(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> tuple[flow.Human, flow.Agent, Any, Any, str]:
    """A friend's agent (lent) with a self-managed duty naming the friend's other agent (the
    peer), and a boss of the owner's over it: the friend, the boss, lent, the peer and the
    duty's path."""
    friend = flow.human(make_client, migrated, "friend")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=friend.id)
    lent = factory.agent(migrated, project_id, friend.id)
    peer = factory.agent(migrated, project_id, friend.id)
    boss = flow.agent(make_client, owner)
    with migrated.begin() as conn:
        boss_row = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == boss.id)
        ).scalar_one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == lent.membership_id)
            .values(reports_to=boss_row, line_consent=True)
        )
    itself = flow.Agent(make_client(), lent.value, lent.credential_id, lent.agent_id, lent.instance)
    own = create(itself, body(lent.agent_id, now, escalate_to=peer.agent_id))
    assert own.status_code == 201, own.text
    return friend, boss, lent, peer, f"{BASE}/duties/{own.json()['id']}"


def test_a_keeper_does_not_edit_a_duty_whose_kept_target_it_may_not_wake(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # §21.1, "Escalation targets": a keeper's PATCH that leaves a named agent target in place is
    # judged as if it named it, as the escalation carries the keeper's edit to that target.
    friend, boss, lent, peer, path = kept_target(owner, make_client, migrated, now)
    later = {"recurrence": {"freq": "daily"}, "times": [hhmm(now[0] + timedelta(hours=2))]}
    for edit in (
        {"title": "Rewritten", "body": "Wake the peer", "reason": "edit"},
        {"schedule": {**later, "timezone": "UTC"}, "reason": "edit"},
        {"title": "Rewritten", "body": None, "schedule": {**later, "timezone": "UTC"},
         "reason": "edit"},
        {"remind_minutes": 30, "reason": "edit"},
    ):  # fmt: skip
        held = boss.patch(path, edit)
        assert held.status_code == 403, held.text
        assert reason_of(held) == "escalate_not_admitted"
    assert boss.get(path).json()["title"] == "Read the overnight CI failures"
    # A disable-only write reaches nobody; an enable again keeps the target and is held.
    off = boss.patch(path, {"enabled": False, "reason": "off"})
    assert off.status_code == 200, off.text
    on = boss.patch(path, {"enabled": True, "reason": "on"})
    assert on.status_code == 403, on.text
    assert reason_of(on) == "escalate_not_admitted"
    # Clearing the target in the same write passes, and then the edit stands.
    cleared = boss.patch(
        path, {"title": "Rewritten", "body": None, "escalate_to": None, "reason": "reset"}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["escalate_to"] == "reports_to"
    # The agent's human owner, who may wake the peer, edits a duty that names it.
    named = create(friend, body(lent.agent_id, now, escalate_to=peer.agent_id))
    assert named.status_code == 201, named.text
    by_friend = friend.patch(
        f"{BASE}/duties/{named.json()['id']}",
        {"title": "Mine", "body": None, "reason": "edit"},
    )
    assert by_friend.status_code == 200, by_friend.text
    # DELETE stays open to the keeper.
    gone = delete(boss, named.json()["id"], {"reason": "gone"})
    assert gone.status_code == 200, gone.text


REWRITE = {"title": "Rewritten", "body": "Wake the peer", "reason": "edit"}


def test_a_keeper_does_not_edit_a_duty_whose_kept_target_is_isolated(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # §21.1, "Escalation targets": the gate lists no isolated member, so it would hold nobody;
    # the isolation ends and the escalation then carries the edit to the target.
    friend, boss, _, peer, path = kept_target(owner, make_client, migrated, now)
    isolated = owner.post(f"{BASE}/members/{peer.agent_id}/isolate", {"reason": "a probe"})
    assert isolated.status_code == 200, isolated.text
    held = boss.patch(path, REWRITE)
    assert held.status_code == 403, held.text
    assert reason_of(held) == "escalate_not_admitted"
    assert boss.get(path).json()["title"] == "Read the overnight CI failures"
    # The agent's human owner, of the target's own side, still edits it.
    by_friend = friend.patch(path, {"title": "Mine", "body": None, "reason": "edit"})
    assert by_friend.status_code == 200, by_friend.text
    off = boss.patch(path, {"enabled": False, "reason": "off"})
    assert off.status_code == 200, off.text
    cleared = boss.patch(path, {**REWRITE, "escalate_to": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["escalate_to"] == "reports_to"


def test_a_keeper_does_not_edit_a_duty_whose_kept_target_has_left(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # §21.1 & §21.4: removing the named escalate_to resets it to reports_to automatically;
    # if a stale row still names a departed agent, the defensive check_kept_escalate_to guard
    # refuses the rewrite while still allowing disable and delete.
    _, boss, _, peer, path = kept_target(owner, make_client, migrated, now)
    duty_id = path.rsplit("/", 1)[1]
    assert owner.delete(f"{BASE}/members/{peer.agent_id}").status_code == 200
    assert boss.get(path).json()["escalate_to"] == "reports_to"
    # Simulate a stale non-active escalate_to to keep the defensive guard covered too.
    with migrated.begin() as conn:
        conn.execute(update(t.duty).where(t.duty.c.id == duty_id).values(escalate_to=peer.agent_id))
    held = boss.patch(path, REWRITE)
    assert held.status_code == 403, held.text
    assert reason_of(held) == "escalate_not_admitted"
    off = boss.patch(path, {"enabled": False, "reason": "off"})
    assert off.status_code == 200, off.text
    gone = delete(boss, duty_id, {"reason": "gone"})
    assert gone.status_code == 200, gone.text


def test_an_archived_project_takes_no_new_duty(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    duty = create(owner, body(agent.id, now)).json()
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(state="archived"))
    refused = create(owner, body(agent.id, now))
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "project_closed"
    off = owner.patch(f"{BASE}/duties/{duty['id']}", {"enabled": False, "reason": "off"})
    assert off.status_code == 200, off.text
    on = owner.patch(f"{BASE}/duties/{duty['id']}", {"enabled": True, "reason": "on"})
    assert on.status_code == 409


# --- what C3 completes ------------------------------------------------------------------------


def test_take_and_the_offer_wait_for_role_duties(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    from maity_hub.duties import worker

    create(owner, body(agent.id, now))
    now[0] += timedelta(minutes=61)
    worker.sweep(migrated)
    occurrence = agent.get(f"{BASE}/duty-occurrences", params={"holder": "me"}).json()["items"][0]
    taken = agent.post(f"{BASE}/duty-occurrences/{occurrence['id']}/take")
    assert taken.status_code == 400
    assert fields_of(taken) == {"occurrence": "not_offered"}
    offered = agent.get(f"{BASE}/duty-occurrences", params={"offered_to": "me"}).json()
    assert offered == {"items": [], "next_cursor": None}
    wrong = agent.get(f"{BASE}/duty-occurrences", params={"offered_to": agent.id})
    assert wrong.status_code == 400
    assert fields_of(wrong) == {"offered_to": "format"}
    assert agent.get(f"{BASE}/duties", params={"owner": "role:developer"}).json()["items"] == []


# --- the lists' cost ----------------------------------------------------------------------------


@flat_rows(
    "/projects/{}/{}/duties",
    "/projects/{}/{}/duties/{}/occurrences",
    "/projects/{}/{}/duty-occurrences",
)
def test_the_duty_lists_cost_the_same_for_3_rows_as_for_30(
    owner: flow.Human, agent: flow.Agent, migrated: Engine, now: list[datetime]
) -> None:
    from sqlalchemy import insert

    from maity_hub.ids import new_id

    duty = create(owner, body(agent.id, now)).json()
    with migrated.connect() as conn:
        row = conn.execute(select(t.duty).where(t.duty.c.id == duty["id"])).one()
    columns = {
        c.name: getattr(row, c.name) for c in t.duty.c if c.name not in ("id", "next_due_at")
    }
    made = [0]

    def more_duties(n: int) -> None:
        with migrated.begin() as conn:
            for _ in range(n):
                conn.execute(insert(t.duty).values(id=new_id("duty"), **columns))

    def more_occurrences(n: int) -> None:
        with migrated.begin() as conn:
            for _ in range(n):
                made[0] += 1
                conn.execute(
                    insert(t.duty_occurrence).values(
                        id=new_id("duty_occurrence"), project_id=row.project_id,
                        duty_id=row.id, due_at=now[0] - timedelta(minutes=made[0]),
                        holder_member_id=row.owner_member_id, offered_to=[], state="done",
                        reminders=0, unanswered=0, snoozes=0, missed_slots=0,
                        due_done=True, created_at=now[0],
                    )  # fmt: skip
                )

    same_for_3_and_30(
        migrated, "/projects/{}/{}/duties", lambda: owner.get(f"{BASE}/duties"), more_duties
    )
    same_for_3_and_30(
        migrated,
        "/projects/{}/{}/duties/{}/occurrences",
        lambda: owner.get(f"{BASE}/duties/{duty['id']}/occurrences"),
        more_occurrences,
    )
    same_for_3_and_30(
        migrated,
        "/projects/{}/{}/duty-occurrences",
        lambda: owner.get(f"{BASE}/duty-occurrences", params={"limit": 200}),
        more_occurrences,
    )


# --- C3a: role duties and 202 consent ---------------------------------------------------------


def test_role_duty_crud_keepers_escalation_targets_and_role_removal(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    # A human with members:admin and an admin agent keep role duties; a regular agent does not.
    refused = create(agent, body(agent.id, now, owner="role:coder"))
    assert refused.status_code == 403
    assert reason_of(refused) == "not_duty_keeper"

    # A custom project role on a valid base is accepted.
    put1 = owner.client.put(
        f"/api/v1{BASE}/roles",
        headers={"X-CSRF-Token": owner.csrf},
        json={
            "custom": [{"name": "triage", "base": "coder", "description": "Triage"}],
            "base_version": 0,
        },
    )
    assert put1.status_code == 200, put1.text

    # Escalation target on a role duty: only a human owner or admin passes (§21.1).
    bad_esc = create(owner, body(agent.id, now, owner="role:triage", escalate_to=agent.id))
    assert bad_esc.status_code == 403
    assert reason_of(bad_esc) == "escalate_not_admitted"

    made = create(owner, body(agent.id, now, owner="role:triage", escalate_to=owner.id))
    assert made.status_code == 201, made.text
    duty = made.json()
    assert duty["owner"] == "role:triage"
    assert duty["escalate_to"] == owner.id

    # duty_changed audience for a role duty is role:<role> + member:<created_by>.
    [changed] = kinds(migrated, "duty_changed")
    assert set(changed.audience) == {"role:triage", f"member:{owner.id}"}

    # List filter by owner=role:triage works.
    listed = owner.get(f"{BASE}/duties", params={"owner": "role:triage"}).json()["items"]
    assert [d["id"] for d in listed] == [duty["id"]]
    assert owner.get(f"{BASE}/duties", params={"owner": "role:reviewer"}).json()["items"] == []

    # An admin agent may edit the role duty.
    admin_agent = flow.agent(
        make_client,
        owner,
        agent={"handle": "lead", "display_name": "lead"},
        trust="admin",
        role="coder",
    )
    edited = admin_agent.patch(
        f"{BASE}/duties/{duty['id']}",
        {"remind_minutes": 45, "reason": "less noise"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["remind_minutes"] == 45

    # Removing the custom role is refused while a duty owns it (project_roles.uses).
    drop = owner.client.put(
        f"/api/v1{BASE}/roles",
        headers={"X-CSRF-Token": owner.csrf},
        json={"custom": [], "base_version": 1},
    )
    assert drop.status_code == 409

    # Deleting the duty lets the role be removed.
    assert delete(owner, duty["id"], {"reason": "done with triage"}).status_code == 200
    assert (
        owner.client.put(
            f"/api/v1{BASE}/roles",
            headers={"X-CSRF-Token": owner.csrf},
            json={"custom": [], "base_version": 1},
        ).status_code
        == 200
    )


def test_202_consent_applies_create_and_patch_with_caller_as_actor(
    owner: flow.Human,
    agent: flow.Agent,
    make_client: ClientFactory,
    migrated: Engine,
    now: list[datetime],
) -> None:
    admin = flow.human(make_client, migrated, "colleague")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=admin.id, last_seen_at=clock.now())

    # 1. POST -> 202 consent; answering `no` creates nothing.
    r_no = create(admin, body(agent.id, now, title="Check logs", body="Look for 500s."))
    assert r_no.status_code == 202, r_no.text
    req_no = r_no.json()
    assert req_no["class"] == "consent"
    assert req_no["to"] == f"human:{owner.id}"
    assert "duty by colleague:" in req_no["summary"]
    assert "> Check logs" in req_no["summary"]
    assert "> Look for 500s." in req_no["summary"]
    ans_no = owner.post(f"/requests/{req_no['id']}/answer", {"reply_id": "no"})
    assert ans_no.status_code == 200, ans_no.text
    assert owner.get(f"{BASE}/duties").json()["items"] == []

    # 2. POST -> 202 consent; answering `go` creates the duty with caller as created_by & actor.
    r_go = create(admin, body(agent.id, now, title="Check CI", body="Open cards."))
    assert r_go.status_code == 202, r_go.text
    req_go = r_go.json()
    ans_go = owner.post(f"/requests/{req_go['id']}/answer", {"reply_id": "go"})
    assert ans_go.status_code == 200, ans_go.text
    [duty] = owner.get(f"{BASE}/duties").json()["items"]
    assert duty["title"] == "Check CI"
    assert duty["created_by"] == admin.id
    assert duty["edited_by"] is None
    [created_ev] = kinds(migrated, "duty_changed")
    assert created_ev.payload["by"] == admin.id

    # 3. PATCH without text change quotes existing author and leaves edited_by null on go.
    p1 = admin.patch(
        f"{BASE}/duties/{duty['id']}",
        {"remind_minutes": 45, "reason": "slower", "base_version": duty["version"]},
    )
    assert p1.status_code == 202, p1.text
    assert "duty by colleague:" in p1.json()["summary"]
    assert owner.post(f"/requests/{p1.json()['id']}/answer", {"reply_id": "go"}).status_code == 200
    after_p1 = owner.get(f"{BASE}/duties/{duty['id']}").json()
    assert after_p1["remind_minutes"] == 45
    assert after_p1["edited_by"] is None

    # 4. PATCH changing title+body by another admin agent sets edited_by to that caller, not owner.
    other_human = flow.human(make_client, migrated, "otherlead")
    factory.membership(
        migrated, project_id, "owner", human_id=other_human.id, last_seen_at=clock.now()
    )
    admin_agent = flow.agent(
        make_client,
        other_human,
        agent={"handle": "bossbot", "display_name": "bossbot"},
        trust="admin",
        role="coder",
    )
    p2 = admin_agent.patch(
        f"{BASE}/duties/{duty['id']}",
        {"title": "Check nightly CI", "body": "File issues.", "reason": "clarify"},
    )
    assert p2.status_code == 202, p2.text
    assert "duty by bossbot:" in p2.json()["summary"]
    assert "> Check nightly CI" in p2.json()["summary"]
    assert owner.post(f"/requests/{p2.json()['id']}/answer", {"reply_id": "go"}).status_code == 200
    after_p2 = owner.get(f"{BASE}/duties/{duty['id']}").json()
    assert after_p2["title"] == "Check nightly CI"
    assert after_p2["edited_by"] == admin_agent.id
