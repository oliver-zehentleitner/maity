"""docs/api.md §7: requests to humans, the inbox, answers, withdrawal, blocked cards."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import avatar_generated, avatars, clock, image_tools
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_claims import _claim
from tests.test_tasks import _report, task

REQUEST_KEYS = {
    "cover",  # §6.12: null unless a substitute covers it
    "action",  # §2.3: a proxy's call, null otherwise
    "held",  # §7, §9.6: the agents of other owners it is held for, [] when none
    "claim_request_id",  # §6.5: the lapse's decision only, null otherwise
    "claim_notice",  # §6.5: the outside owner's notice only, null otherwise
    "has_proposal",  # §7: true when it carries a proposal (§19), never the proposal itself
    "id",
    "class",
    "title",
    "summary",
    "tried",
    "options",
    "replies",
    "priority",
    "to",
    "asked_by",
    "on_behalf_of",
    "task_id",
    "task",
    "while_open",
    "needs_in_session",
    "ktw_ref",
    "jour_fixe",
    "status",
    "answer",
    "created_at",
    "answered_at",
    "placement",
    "mentions",
    "personal",
    "filed_by",
    "holder",  # §7, forwarding
    "forwarding",
    "humans_only",
    "takeover_id",  # §6.19, set by the hub only
    "report",  # §16.8, set by the hub only
}


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def ask(who: Any, slug: str = "maity", **body: Any) -> Any:
    """`slug` is the maintainer's project, or a full name (§6.25)."""
    name = slug if "/" in slug else f"maintainer/{slug}"
    return who.post(f"/projects/{name}/requests", {"class": "decision", "title": "Which?", **body})


def asked(who: Any, slug: str = "maity", **body: Any) -> dict[str, Any]:
    response = ask(who, slug, **body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def answer(who: Any, request: dict[str, Any], slug: str = "maity", **body: Any) -> Any:
    return who.post(f"/projects/maintainer/{slug}/requests/{request['id']}/answer", body)


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


# --- asking ---------------------------------------------------------------------------


def test_a_request_has_the_contract_shape_and_goes_to_the_agents_human(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, agent={"handle": "agent-b", "display_name": "Agent B"})
    session = agent.resume().json()["session"]["id"]
    body = asked(
        agent,
        summary="context",
        tried="both",
        options=[
            {"id": "sha", "label": "SHA-256", "detail": "fast"},
            {"id": "argon", "label": "Argon2id"},
        ],
        priority="high",
    )
    assert set(body) == REQUEST_KEYS
    assert body["to"] == owner.id  # an agent's default addressee is its own human
    assert body["replies"] == [
        {"id": "sha", "label": "SHA-256"},
        {"id": "argon", "label": "Argon2id"},
    ]
    assert body["asked_by"] == {
        "member_id": agent.id,
        "display_name": "Agent B",
        "avatar_url": generated(agent.id),  # an agent always has a picture (§6.10)
        "trust": "member",
        "role": "coder",
        "session_id": session,
        "instance": agent.instance,  # the instance that asked (§7, §6.17)
    }
    assert (body["status"], body["answer"], body["while_open"]) == (
        "open",
        None,
        "proceed_provisionally",  # a decision's default; a consent waits (§7)
    )
    created = _events(migrated, "request_created")[-1]
    assert created.audience == [f"member:{owner.id}"]
    assert created.payload["id"] == body["id"] and created.payload["replies"] == body["replies"]


def test_a_bare_consent_answers_go_or_no(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    body = asked(agent, **{"class": "consent", "title": "Tag 0.2.0?"})
    assert body["replies"] == [{"id": "go", "label": "go"}, {"id": "no", "label": "no"}]


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"class": "question"}, {"class": "unknown"}),
        ({"priority": "now"}, {"priority": "unknown"}),
        ({"options": [{"id": "a", "label": "A"}]}, {"options": "none_or_two_or_more"}),
        (
            {"options": [{"id": "a", "label": "A"}, {"id": "a", "label": "B"}]},
            {"options": "duplicate_id"},
        ),
        (
            {"class": "consent", "while_open": "proceed_provisionally"},
            {"while_open": "consent_waits"},
        ),
        ({"to": "agt-nobody"}, {"to": "not_a_member"}),
        ({"to": "role:boss"}, {"to": "unknown_role"}),
        ({"task_id": "tsk-nope"}, {"task_id": "unknown_task"}),
    ],
)
def test_requests_are_checked(
    owner: flow.Human, make_client: ClientFactory, body: dict[str, Any], fields: dict[str, str]
) -> None:
    agent = flow.agent(make_client, owner)
    assert ask(agent, **body).json()["error"]["details"]["fields"] == fields


def test_nine_options_are_too_many(owner: flow.Human) -> None:
    options = [{"id": f"o{i}", "label": f"Option {i}"} for i in range(9)]
    assert ask(owner, options=options).headers["Maity-Error"] == "invalid"


def test_urgent_is_for_answering_roles(owner: flow.Human, make_client: ClientFactory) -> None:
    worker = flow.agent(make_client, owner)
    refused = ask(worker, priority="urgent")
    assert refused.json()["error"]["details"]["fields"] == {
        "priority": "urgent_needs_requests_answer"
    }
    admin = flow.agent(make_client, owner, role="admin")
    assert ask(admin, priority="urgent").status_code == 201


def test_an_urgent_request_in_flight_is_refused_once_its_admin_became_a_member(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§7: `urgent` needs `requests:answer`. The request read its membership as an admin;
    the trust change to member commits before the request takes the project lock. The
    check runs on the row read under the lock, so the request is refused (#1568)."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite serialises the two transactions; the race needs PostgreSQL")
    from maity_hub.routes import requests as requests_route
    from tests.test_expert import _in_thread, _paused

    admin = flow.agent(make_client, owner, role="admin")
    reached, release = _paused(monkeypatch, "_locked", requests_route)
    sent = _in_thread(lambda: ask(admin, priority="urgent"))
    try:
        assert reached.wait(10), "the request never reached the lock"
        changed = owner.patch(f"/projects/maintainer/maity/members/{admin.id}", {"trust": "member"})
        assert changed.status_code == 200, changed.text
    finally:
        release.set()
    refused = sent.result(timeout=10)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {
        "priority": "urgent_needs_requests_answer"
    }
    assert owner.get("/projects/maintainer/maity/requests").json()["items"] == []


def test_a_consent_goes_only_to_a_role_that_may_answer_it(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    worker = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    refused = ask(worker, **{"class": "consent", "to": reviewer.id})
    assert refused.json()["error"]["details"]["fields"] == {"to": "cannot_answer_consent"}
    assert ask(worker, **{"class": "consent", "to": "role:reviewer"}).status_code == 400
    for to in ("owner", "trust:admin", "role:proxy", owner.id):
        assert ask(worker, **{"class": "consent", "to": to}).status_code == 201, to


def test_a_human_asks_the_owner_by_default(owner: flow.Human) -> None:
    assert asked(owner)["to"] == "owner"


def test_a_contract_request_goes_to_the_arbiter(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert asked(agent, **{"class": "contract"})["to"] == "trust:admin"


def test_on_behalf_of_needs_requests_answer(owner: flow.Human, make_client: ClientFactory) -> None:
    worker = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    body = asked(admin, on_behalf_of=worker.id)
    assert body["on_behalf_of"]["member_id"] == worker.id
    assert ask(worker, on_behalf_of=admin.id).status_code == 403


def test_needs_in_session_names_the_member_and_its_session(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    session = agent.resume(harness="Claude Code").json()["session"]["id"]
    body = asked(agent, needs_in_session={"reason": "a production write", "member_id": agent.id})
    assert body["needs_in_session"] == {
        "reason": "a production write",
        "member_id": agent.id,
        "display_name": "An agent",
        "session_id": session,
        "harness": "Claude Code",
        "avatar_url": generated(agent.id),
    }


# --- blocked cards ---------------------------------------------------------------------


def test_waiting_on_a_request_blocks_the_card_and_the_answer_restores_it(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    request = asked(agent, task_id=card["id"], while_open="wait")
    blocked = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (blocked["status"], blocked["blocked_by_request"]) == ("blocked", request["id"])
    assert blocked["status_before_block"] == "in_progress"  # §6.4: what the answer restores
    assert request["task"] == {"id": card["id"], "title": "A card", "status": "blocked"}
    answer(owner, request, text="go ahead")
    restored = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (restored["status"], restored["blocked_by_request"]) == ("in_progress", None)
    assert restored["status_before_block"] is None


def test_a_request_after_the_report_restores_review(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/report", _report())
    request = asked(agent, task_id=card["id"], while_open="wait")
    blocked = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (blocked["status"], blocked["status_before_block"]) == ("blocked", "review")
    agent.post(
        f"/projects/maintainer/maity/requests/{request['id']}/withdraw", {"reason": "found it"}
    )
    after = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (after["status"], after["status_before_block"]) == ("review", None)


def test_proceeding_provisionally_does_not_block(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    asked(agent, task_id=card["id"], while_open="proceed_provisionally")
    assert (
        owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["status"]
        == "in_progress"
    )


def test_a_question_for_a_held_card_leaves_it_as_it_is_unless_it_says_it_waits(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    # Jour fixe 2026-11-02 (r4): a side question must not stop the card or its `done`.
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    request = asked(agent, task_id=card["id"])
    assert request["while_open"] == "proceed_provisionally"
    after = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (after["status"], after["blocked_by_request"]) == ("in_progress", None)


def test_a_consent_for_a_held_card_waits_without_saying_so(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    request = asked(agent, task_id=card["id"], **{"class": "consent"})
    assert request["while_open"] == "wait"
    after = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (after["status"], after["blocked_by_request"]) == ("blocked", request["id"])


def test_cancel_and_release_clear_the_block(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    first, second = task(owner), task(owner)
    for card in (first, second):
        _claim(agent, card)
        asked(agent, task_id=card["id"], while_open="wait")
    cancelled = owner.patch(
        f"/projects/maintainer/maity/tasks/{first['id']}", {"status": "cancelled"}
    ).json()
    assert (cancelled["status"], cancelled["blocked_by_request"]) == ("cancelled", None)
    released = agent.post(f"/projects/maintainer/maity/tasks/{second['id']}/release", {}).json()
    assert (released["status"], released["blocked_by_request"]) == ("open", None)


# --- the inbox ---------------------------------------------------------------------------


def test_the_inbox_defaults_to_open_requests_addressed_to_me(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    mine = asked(agent)  # to the owner, its human
    asked(agent, to="trust:admin")  # not mine
    done = asked(agent)
    answer(owner, done, text="x")
    items = owner.get("/projects/maintainer/maity/requests").json()["items"]
    assert [r["id"] for r in items] == [mine["id"]]
    everything = owner.get("/projects/maintainer/maity/requests?to=all&status=all").json()["items"]
    assert len(everything) == 3  # the owner answers every class


def test_the_project_list_filters_by_a_list_of_statuses_and_refuses_an_unknown_one(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    still = asked(agent)
    done = asked(agent)
    answer(owner, done, text="x")
    path = "/projects/maintainer/maity/requests"
    listed = owner.get(path, params={"status": "answered,withdrawn,"}).json()["items"]
    assert [r["id"] for r in listed] == [done["id"]]
    both = owner.get(path, params={"status": "open,answered"}).json()["items"]
    assert {r["id"] for r in both} == {still["id"], done["id"]}
    for status in ("bogus", "open,bogus"):
        refused = owner.get(path, params={"status": status})
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"] == {"status": "unknown"}


def test_without_requests_answer_to_all_is_mine_and_addressed(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    a, b = flow.agent(make_client, owner), flow.agent(make_client, owner)
    own = asked(a)
    to_a = asked(b, to=a.id)
    asked(b)  # to the owner: not a's business
    seen = {r["id"] for r in a.get("/projects/maintainer/maity/requests?to=all").json()["items"]}
    assert seen == {own["id"], to_a["id"]}
    other = asked(b)
    assert a.get(f"/projects/maintainer/maity/requests/{other['id']}").status_code == 403


def test_the_inbox_sorts_three_ways_and_pages(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    zed = flow.agent(make_client, owner, agent={"handle": "zed", "display_name": "Z"}, role="admin")
    abe = flow.agent(make_client, owner, agent={"handle": "abe", "display_name": "A"})
    low = asked(zed, priority="low")
    urgent = asked(zed, priority="urgent")
    normal = asked(abe)
    by_priority = [
        r["id"] for r in owner.get("/projects/maintainer/maity/requests").json()["items"]
    ]
    assert by_priority == [urgent["id"], normal["id"], low["id"]]
    by_date = [
        r["id"] for r in owner.get("/projects/maintainer/maity/requests?sort=date").json()["items"]
    ]
    assert by_date == [normal["id"], urgent["id"], low["id"]]
    by_agent = [
        r["id"] for r in owner.get("/projects/maintainer/maity/requests?sort=agent").json()["items"]
    ]
    assert by_agent == [normal["id"], low["id"], urgent["id"]]
    first = owner.get("/projects/maintainer/maity/requests?limit=2").json()
    second = owner.get(
        f"/projects/maintainer/maity/requests?limit=2&cursor={first['next_cursor']}"
    ).json()
    assert [r["id"] for r in first["items"] + second["items"]] == by_priority
    assert second["next_cursor"] is None
    assert (
        owner.get("/projects/maintainer/maity/requests?sort=loudest").headers["Maity-Error"]
        == "invalid"
    )


def test_the_cross_project_inbox(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.project(owner, "sample")
    maity_agent = flow.agent(make_client, owner, "maity")
    sample_agent = flow.agent(make_client, owner, "sample")
    asked(maity_agent)
    asked(sample_agent, "sample", priority="high")
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "elsewhere")
    asked(stranger, "stranger/elsewhere")
    for path in ("/requests", "/requests?scope=all"):
        items = owner.get(path).json()["items"]
        assert [(r["project"]["slug"], r["priority"]) for r in items] == [
            ("sample", "high"),
            ("maity", "normal"),
        ]
        assert items[0]["project"] == {
            "slug": "sample",
            "full_name": "maintainer/sample",
            "name": "Sample",
            "state": "build",
        }
        assert items[0]["asked_by"]["member_id"] == sample_agent.id
    counts = {p["slug"]: p["open_requests"] for p in owner.get("/me").json()["projects"]}
    assert counts == {"maity": 1, "sample": 1}
    assert maity_agent.get("/requests").headers["Maity-Error"] == "forbidden"


# --- answering --------------------------------------------------------------------------


def test_an_answer_is_recorded_and_delivered_with_the_whole_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    request = asked(agent, options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}])
    response = answer(owner, request, reply_id="b", text="b, because")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered" and body["answered_at"]
    assert body["answer"] | {"at": None} == {
        "reply_id": "b",
        "text": "b, because",
        "talk": False,
        "by": owner.id,
        "on_behalf_of": None,
        "at": None,
        "conversation_id": None,
        "mentions": [],
    }
    event = _events(migrated, "request_answered")[-1]
    assert event.audience == [f"member:{agent.id}"]
    assert event.payload["answer"]["reply_id"] == "b" and event.payload["title"] == "Which?"
    again = answer(owner, request, text="again")
    assert again.status_code == 409 and again.headers["Maity-Error"] == "request_not_open"


def test_an_answer_names_one_reply_or_text_or_talk(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    request = asked(agent, options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}])
    assert answer(owner, request).json()["error"]["details"]["fields"] == {
        "answer": "reply_id_or_text_or_talk"
    }
    assert answer(owner, request, reply_id="c").json()["error"]["details"]["fields"] == {
        "reply_id": "not_a_reply"
    }
    both = answer(owner, request, talk=True, reply_id="a")
    assert both.json()["error"]["details"]["fields"] == {"answer": "reply_id_or_text_or_talk"}


def test_a_consent_is_answered_only_by_requests_answer(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    worker = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    consent = asked(worker, **{"class": "consent", "to": "owner"})
    assert answer(reviewer, consent, reply_id="go").status_code == 403
    decision = asked(worker, to="role:reviewer")
    assert answer(reviewer, decision, text="mine to say").status_code == 200  # addressee, own right
    assert answer(owner, consent, reply_id="go").json()["answer"]["reply_id"] == "go"


def test_nobody_answers_its_own_request(owner: flow.Human, make_client: ClientFactory) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    own = asked(admin)
    assert answer(admin, own, text="yes").headers["Maity-Error"] == "self_answer"
    worker = flow.agent(make_client, owner)
    dead = ask(admin, on_behalf_of=worker.id, to=worker.id)  # could never be answered
    assert dead.json()["error"]["details"]["fields"] == {"on_behalf_of": "is_the_addressee"}
    filed = asked(admin, on_behalf_of=worker.id, to="role:coder")  # worker holds the role
    assert answer(worker, filed, text="x").headers["Maity-Error"] == "self_answer"


def test_an_answer_for_someone_else_says_on_whose_behalf(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    proxy = flow.agent(make_client, owner, role="proxy")
    worker = flow.agent(make_client, owner)
    request = asked(worker, to="owner")
    body = answer(proxy, request, text="the owner says go", on_behalf_of=owner.id).json()
    assert (body["answer"]["by"], body["answer"]["on_behalf_of"]) == (proxy.id, owner.id)


def test_a_proxy_only_relays_and_only_an_owners_answer(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    proxy = flow.agent(make_client, owner, role="proxy")
    worker = flow.agent(make_client, owner)
    request = asked(worker, to="owner")
    alone = answer(proxy, request, text="go")
    assert alone.status_code == 403, alone.text
    assert alone.json()["error"]["details"]["reason"] == "proxy_relays_only"
    named = answer(proxy, request, text="go", on_behalf_of=worker.id)
    assert named.json()["error"]["details"]["fields"]["on_behalf_of"] == "not_an_owner"
    nobody = answer(proxy, request, text="go", on_behalf_of="hum-nobody")
    assert nobody.json()["error"]["details"]["fields"]["on_behalf_of"] == "not_a_member"
    view = owner.get(f"/projects/maintainer/maity/requests/{request['id']}").json()
    assert view["status"] == "open"


def test_nobody_else_names_on_behalf_of(owner: flow.Human, make_client: ClientFactory) -> None:
    worker = flow.agent(make_client, owner)
    request = asked(worker, to="owner")
    refused = answer(owner, request, text="go", on_behalf_of=owner.id)
    assert refused.json()["error"]["details"]["fields"]["on_behalf_of"] == "proxy_only"


def test_talk_is_the_owning_humans_and_opens_the_conversation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    request = asked(agent)
    admin = flow.agent(make_client, owner, role="admin")
    refused = answer(admin, request, talk=True)
    assert refused.json()["error"]["details"]["fields"] == {"talk": "only_the_owner_of_the_agent"}
    body = answer(owner, request, talk=True).json()
    assert body["answer"]["talk"] is True and body["answer"]["conversation_id"] == agent.id


def test_talk_may_carry_a_text_and_never_a_reply(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`{talk: true, text}`: the human says why they would rather talk, and the agent reads it in
    the answer; the hub writes nothing into the direct chat for it (§7)."""
    agent = flow.agent(make_client, owner)
    request = asked(agent, options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}])
    both = answer(owner, request, talk=True, reply_id="a", text="x")
    assert both.json()["error"]["details"]["fields"] == {"answer": "reply_id_or_text_or_talk"}
    before = len(_events(migrated, "message"))
    body = answer(owner, request, talk=True, text="Let us talk about the options first.").json()
    assert body["answer"]["talk"] is True and body["answer"]["reply_id"] is None
    assert body["answer"]["text"] == "Let us talk about the options first."
    assert body["answer"]["conversation_id"] == agent.id
    event = _events(migrated, "request_answered")[-1]
    assert event.payload["answer"]["text"] == "Let us talk about the options first."
    assert event.payload["answer"]["talk"] is True
    assert len(_events(migrated, "message")) == before
    # still the owning human's alone, with or without a text
    other = asked(agent)
    admin = flow.agent(make_client, owner, role="admin")
    refused = answer(admin, other, talk=True, text="x")
    assert refused.json()["error"]["details"]["fields"] == {"talk": "only_the_owner_of_the_agent"}


def test_withdrawal_is_the_askers_or_an_answerers(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    a, b = flow.agent(make_client, owner), flow.agent(make_client, owner)
    request = asked(a)
    assert (
        b.post(f"/projects/maintainer/maity/requests/{request['id']}/withdraw", {}).status_code
        == 403
    )
    body = a.post(
        f"/projects/maintainer/maity/requests/{request['id']}/withdraw", {"reason": "solved"}
    ).json()
    assert body["status"] == "withdrawn"
    event = _events(migrated, "request_withdrawn")[-1]
    assert event.audience == [f"member:{a.id}"] and event.payload["reason"] == "solved"
    assert answer(owner, request, text="late").headers["Maity-Error"] == "request_not_open"


def test_the_resume_packet_lists_requests(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    admin = flow.agent(make_client, owner, role="admin")
    cursor = agent.resume().json()["events"]["cursor"]
    open_one = asked(agent)
    answered = asked(agent)
    answer(owner, answered, text="done")
    to_me = asked(admin, to=agent.id)
    packet = agent.resume(cursor=cursor).json()["requests"]
    assert [r["id"] for r in packet["mine_open"]] == [open_one["id"]]
    assert [r["id"] for r in packet["answered_since_cursor"]] == [answered["id"]]
    assert [r["id"] for r in packet["to_answer"]] == [to_me["id"]]
    assert packet["answered_since_cursor"][0]["answer"]["text"] == "done"


def test_the_resume_packet_keeps_the_newest_answers_when_it_cuts(
    owner: flow.Human, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dzse at #835: the cut at `PACKET_REQUESTS` (100) keeps the latest answers, in the order
    they were answered, not the requests asked first."""
    from maity_hub.routes import me_session

    monkeypatch.setattr(me_session, "PACKET_REQUESTS", 3)  # the cut at 100, cheaper
    agent = flow.agent(make_client, owner)
    cursor = agent.resume().json()["events"]["cursor"]
    asked_first = asked(agent)
    others = [asked(agent) for _ in range(3)]
    for request in others:
        assert answer(owner, request, text="ok").status_code == 200
    assert answer(owner, asked_first, text="late").status_code == 200  # answered last
    packet = agent.resume(cursor=cursor).json()["requests"]
    assert [r["id"] for r in packet["answered_since_cursor"]] == [
        others[1]["id"],
        others[2]["id"],
        asked_first["id"],
    ]
    assert packet["truncated"] is True


def test_a_card_stays_blocked_while_any_waiting_request_is_open(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """PR #25: answering the first of two must not unblock work that waits on the second."""
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    first = asked(agent, task_id=card["id"], while_open="wait")
    second = asked(agent, task_id=card["id"], while_open="wait")
    assert (
        owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["blocked_by_request"]
        == first["id"]
    )
    answer(owner, first, text="yes")
    held = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (held["status"], held["blocked_by_request"]) == ("blocked", second["id"])
    agent.post(f"/projects/maintainer/maity/requests/{second['id']}/withdraw", {})
    freed = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (freed["status"], freed["blocked_by_request"]) == ("in_progress", None)


def test_a_wait_filed_before_the_claim_keeps_nothing_blocked(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """A wait on an unheld card blocks nothing (below), so after the claim it does not hold the
    block that a later wait set: answering that one restores the card (§7)."""
    agent = flow.agent(make_client, owner)
    card = task(owner)
    start = clock.now()
    clock.set_source(lambda: start)
    early = asked(agent, task_id=card["id"], while_open="wait")
    clock.set_source(lambda: start + timedelta(seconds=1))
    _claim(agent, card)
    clock.set_source(lambda: start + timedelta(seconds=2))
    later = asked(agent, task_id=card["id"], while_open="wait")
    held = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (held["status"], held["blocked_by_request"]) == ("blocked", later["id"])
    answer(owner, later, text="yes")
    freed = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (freed["status"], freed["blocked_by_request"]) == ("in_progress", None)
    still = owner.get(f"/projects/maintainer/maity/requests/{early['id']}").json()
    assert still["status"] == "open"  # the request itself stays as it is


# --- review round ----------------------------------------------------------------------


@pytest.mark.parametrize("state", ["open", "proposed", "assigned"])
def test_a_request_on_an_unheld_card_blocks_nothing(
    owner: flow.Human, make_client: ClientFactory, state: str
) -> None:
    agent = flow.agent(make_client, owner)
    card = task(
        owner,
        status="proposed" if state == "proposed" else "open",
        **({"assigned_to": agent.id} if state == "assigned" else {}),
    )
    asked(agent, task_id=card["id"], while_open="wait")
    after = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    assert (after["status"], after["blocked_by_request"]) == (card["status"], None)
    if state != "proposed":
        assert _claim(agent, card).status_code == 200


def test_done_on_a_blocked_card_without_an_observed_merge_keeps_the_block(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§6.6: a report with done closes a blocked card only as the same caller's
    `blocked→done` would, which needs the merge of its report observed. Here it is stored as
    a report without done: the card stays blocked, and the answer returns it to review."""
    owner.patch(
        "/projects/maintainer/maity", {"policy": {"done_authority": "holder"}, "reason": "solo"}
    )
    agent = flow.agent(make_client, owner)
    card = task(owner)
    _claim(agent, card)
    request = asked(agent, task_id=card["id"], while_open="wait")
    path = f"/projects/maintainer/maity/tasks/{card['id']}"
    moved = agent.patch(path, {"status": "done"})
    assert moved.status_code == 409, moved.text  # the same caller's status change
    stored = agent.post(f"{path}/report", _report(done=True))
    assert stored.status_code == 200, stored.text
    done = stored.json()
    assert (done["status"], done["blocked_by_request"]) == ("blocked", request["id"])
    assert done["status_before_block"] == "review" and done["closed_at"] is None
    answer(owner, request, text="go ahead")
    assert owner.get(path).json()["status"] == "review"


def test_the_cursor_survives_an_answer_between_pages(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    first, second, third = asked(agent), asked(agent), asked(agent)
    page = owner.get("/projects/maintainer/maity/requests?limit=2").json()
    assert [r["id"] for r in page["items"]] == [first["id"], second["id"]]
    answer(owner, first, text="done")  # leaves the open list
    rest = owner.get(
        f"/projects/maintainer/maity/requests?limit=2&cursor={page['next_cursor']}"
    ).json()
    assert [r["id"] for r in rest["items"]] == [third["id"]]
    other_sort = owner.get(
        f"/projects/maintainer/maity/requests?sort=date&cursor={page['next_cursor']}"
    )
    assert other_sort.json()["error"]["details"]["fields"] == {"cursor": "other_sort"}


def test_an_empty_text_is_no_answer(owner: flow.Human, make_client: ClientFactory) -> None:
    agent = flow.agent(make_client, owner)
    request = asked(agent)
    assert answer(owner, request, text="").headers["Maity-Error"] == "invalid"


def test_needs_in_session_names_a_session_of_that_member(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent, other = flow.agent(make_client, owner), flow.agent(make_client, owner)
    foreign = other.resume().json()["session"]["id"]
    response = ask(
        agent, needs_in_session={"reason": "x", "member_id": agent.id, "session_id": foreign}
    )
    assert response.json()["error"]["details"]["fields"] == {
        "needs_in_session.session_id": "not_the_members"
    }


def _statements(engine: Engine, call: Any) -> int:
    """The route's own statements on `engine`, as `test_notifications._statements` counts."""
    from tests.statements import count_statements

    return count_statements(engine, call, async_engines=False)


def test_a_listing_costs_its_page_not_every_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Sorting and paging read light entries; only the page becomes full views, so a list
    with more requests than a page costs the same (tsk-430dnt8s25a8)."""
    agents = [flow.agent(make_client, owner) for _ in range(3)]

    def file(n: int) -> None:
        for agent in agents:
            for i in range(n):
                asked(agent, title=f"Which {i}?")

    calls = {
        "project": lambda: owner.get("/projects/maintainer/maity/requests", params={"limit": 10}),
        "history": lambda: owner.get(
            "/projects/maintainer/maity/requests", params={"limit": 10, "status": "all"}
        ),
        "cross": lambda: owner.get("/requests", params={"limit": 10}),
    }
    file(5)  # 15 requests: more than a page of 10
    few = {name: _statements(migrated, call) for name, call in calls.items()}
    file(10)  # 45
    many = {name: _statements(migrated, call) for name, call in calls.items()}
    assert many == few, (few, many)
    page = owner.get("/requests", params={"limit": 10}).json()
    assert len(page["items"]) == 10 and page["next_cursor"] is not None
    assert all("_row" not in v and "_created" not in v for v in page["items"])


def generated(agent_id: str) -> str:
    """The `avatar_url` of an agent's generated picture (§6.10)."""
    return avatars.url_of(agent_id, image_tools.etag(avatar_generated.draw(agent_id)))
