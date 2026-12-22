"""The consent split of a member change (docs/api.md §6.2, "Another owner's agent" and "Across
owners"), as the members `PATCH` makes it on the call and as an admin agent's change makes it at
its owner's go (§2.3 ᵃ): which fields wait for the agent's owner, which `reports_to` waits for
both owners, what applies at once, which open requests a newer change withdraws, the order of
it all in the event log, and the answers (tsk-ten6k56rb15p).

Other parts are pinned elsewhere: the `202` replay with the pair beside it and the owner's view
(test_foreign_agent), the pair's own requests and its supersession (test_cross_owner)."""

from __future__ import annotations

from typing import Any, NamedTuple

import pytest
from sqlalchemy import Engine, func, select, update

from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
# The events of the split: requests filed, withdrawn and answered, and what applied.
KINDS = (
    "request_created",
    "request_withdrawn",
    "request_answered",
    "member_updated",
    "member_changed_by_agent",
)


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


class Mark(NamedTuple):
    seq: int
    requests: frozenset[str]


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _row(engine: Engine, principal: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal),
                t.membership.c.active.is_(True),
            )
        ).one()


def _requests(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.request)
                .where(t.request.c.proposal.is_not(None))
                .order_by(t.request.c.created_at, t.request.c.id)
            )
        )


def _request(engine: Engine, request_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.request).where(t.request.c.id == request_id)).one()


def _mark(engine: Engine) -> Mark:
    with engine.connect() as conn:
        seq = conn.execute(select(func.coalesce(func.max(t.event.c.seq), 0))).scalar_one()
        ids = frozenset(conn.execute(select(t.request.c.id)).scalars())
    return Mark(int(seq), ids)


def _label(row: Any, mark: Mark) -> str:
    proposal = row.proposal or {}
    kind = proposal.get("kind")
    if kind == "cross_owner_reports_to":
        name = f"pair:{proposal['side']}"
    elif kind == "foreign_agent_change":
        name = "owner"
    elif kind == "member_change":
        name = "admin"
    else:
        name = str(kind)
    return f"old {name}" if row.id in mark.requests else name


def _trail(engine: Engine, mark: Mark, names: dict[str, str]) -> list[tuple[str, str]]:
    """The split's events since `mark`, in log order: a request by what it asks (`old` when it
    was there at the mark), a member by the name the test gave it."""
    with engine.connect() as conn:
        labels = {r.id: _label(r, mark) for r in conn.execute(select(t.request))}
        rows = conn.execute(
            select(t.event)
            .where(t.event.c.seq > mark.seq, t.event.c.kind.in_(KINDS))
            .order_by(t.event.c.seq)
        ).all()
    return [
        (
            e.kind,
            (
                labels[e.subject_id]
                if e.subject_type == "request"
                else names.get(e.subject_id, e.subject_id)
            ),
        )
        for e in rows
    ]


def _event(engine: Engine, mark: Mark, kind: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.event).where(t.event.c.seq > mark.seq, t.event.c.kind == kind)
        ).one()


def put(who: Any, member_id: str, **body: Any) -> Any:
    return who.patch(f"{PROJECT}/members/{member_id}", body)


def answer(who: Any, request_id: str, reply: str) -> Any:
    return who.post(f"/requests/{request_id}/answer", {"reply_id": reply})


def _lent(engine: Engine, friend: flow.Human, *, role: str = "coder") -> str:
    """An agent of `friend`, who is no member of the project, in the project."""
    agent = factory.agent(engine, _project(engine), friend.id).agent_id
    if role != "coder":
        _set(engine, agent, role=role, role_base=role)
    return agent


def _set(engine: Engine, principal: str, **values: Any) -> None:
    membership_id = _row(engine, principal).id
    with engine.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.id == membership_id).values(**values)
        )


def _admin(make_client: ClientFactory, owner: flow.Human) -> flow.Agent:
    return flow.agent(make_client, owner, role="admin", reports_to=owner.id)


def _go(owner: flow.Human, request_id: str) -> Any:
    done = owner.post(f"{PROJECT}/requests/{request_id}/answer", {"reply_id": "go"})
    assert done.status_code == 200, done.text
    return done


# The members PATCH: the split on the call.


def test_patch_the_fields_of_another_owners_agent_wait_and_answer_with_the_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend)
    mark = _mark(migrated)
    asked = put(owner, lent, role="reviewer", areas=["web/"], paused={"reason": "quota"})
    assert asked.status_code == 202, asked.text
    body = asked.json()
    assert body["to"] == f"human:{friend.id}" and "cross_owner_reports_to" not in body
    [filed] = _requests(migrated)
    assert body["id"] == filed.id
    assert filed.proposal["values"] == {
        "role": "reviewer",
        "role_base": "reviewer",
        "areas": ["web/"],
    }
    assert filed.proposal["pause"] == [True, "quota"] and filed.proposal["instance"] is None
    assert _trail(migrated, mark, {lent: "lent"}) == [("request_created", "owner")]
    row = _row(migrated, lent)
    assert (row.role, row.areas, row.paused_since) == ("coder", ["/"], None)


def test_patch_a_cross_owner_edge_of_an_own_agent_files_the_pair_before_the_rest_applies(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Not another owner's agent: the edge waits for the boss's side, the other fields apply on
    the call, after the pair is filed. The caller is the subordinate's owner: one request."""
    friend = flow.human(make_client, migrated, "friend")
    boss = _lent(migrated, friend)
    mine = flow.agent(make_client, owner)
    mark = _mark(migrated)
    headers = {"X-CSRF-Token": owner.csrf, "Idempotency-Key": "consent-split-own-edge-0001"}
    path = f"/api/v1{PROJECT}/members/{mine.id}"
    asked = owner.client.patch(path, json={"areas": ["web/"], "reports_to": boss}, headers=headers)
    assert asked.status_code == 202, asked.text
    [pair] = _requests(migrated)
    assert asked.json()["id"] == pair.id and pair.proposal["side"] == "boss"
    assert pair.to_human == friend.id and pair.proposal["requests"] == [pair.id]
    assert _trail(migrated, mark, {mine.id: "mine"}) == [
        ("request_created", "pair:boss"),
        ("member_updated", "mine"),
    ]
    row = _row(migrated, mine.id)
    assert row.areas == ["web/"] and row.reports_to is None
    again = owner.client.patch(path, json={"areas": ["web/"], "reports_to": boss}, headers=headers)
    assert again.headers.get("idempotent-replayed") == "true"
    assert again.status_code == 202 and again.json() == asked.json()


def test_patch_by_an_admin_agent_files_the_pair_before_the_role_and_its_announcement(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An admin agent's own call (no go needed): both owners are asked, before the role applies
    and before `member_changed_by_agent`, which names no request."""
    friend = flow.human(make_client, migrated, "friend")
    boss = _lent(migrated, friend)
    mine = flow.agent(make_client, owner)
    admin = _admin(make_client, owner)
    mark = _mark(migrated)
    asked = put(admin, mine.id, role="writer", reports_to=boss)
    assert asked.status_code == 202, asked.text
    first, second = _requests(migrated)
    assert asked.json()["id"] == first.id
    assert (first.proposal["side"], second.proposal["side"]) == ("boss", "subordinate")
    assert (first.to_human, second.to_human) == (friend.id, owner.id)
    assert _trail(migrated, mark, {mine.id: "mine"}) == [
        ("request_created", "pair:boss"),
        ("request_created", "pair:subordinate"),
        ("member_updated", "mine"),
        ("member_changed_by_agent", "mine"),
    ]
    announced = _event(migrated, mark, "member_changed_by_agent").payload
    assert (announced["change"], announced["old"], announced["new"]) == ("role", "coder", "writer")
    assert "request_id" not in announced
    assert _row(migrated, mine.id).role == "writer"


def test_patch_fields_and_a_cross_owner_edge_of_another_owners_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The owner's request first, then the pair; nothing applies; the answer is the owner's
    request with the pair beside it."""
    friend = flow.human(make_client, migrated, "friend")
    other = flow.human(make_client, migrated, "other")
    lent = _lent(migrated, friend)
    boss = _lent(migrated, other)
    mark = _mark(migrated)
    asked = put(owner, lent, role="reviewer", reports_to=boss)
    assert asked.status_code == 202, asked.text
    fields, first, second = _requests(migrated)
    body = asked.json()
    assert body["id"] == fields.id and body["cross_owner_reports_to"] == [first.id, second.id]
    assert fields.proposal["values"] == {"role": "reviewer", "role_base": "reviewer"}
    assert fields.proposal["cross_owner_reports_to"] == [first.id, second.id]
    assert (first.to_human, second.to_human) == (other.id, friend.id)
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_created", "owner"),
        ("request_created", "pair:boss"),
        ("request_created", "pair:subordinate"),
    ]
    row = _row(migrated, lent)
    assert (row.role, row.reports_to) == ("coder", None)


def test_patch_withdraws_and_files_the_owners_request_before_it_withdraws_the_pair(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    other = flow.human(make_client, migrated, "other")
    lent = _lent(migrated, friend)
    boss = _lent(migrated, other)
    assert put(owner, lent, role="reviewer", reports_to=boss).status_code == 202
    mark = _mark(migrated)
    asked = put(owner, lent, areas=["api/"], reports_to=None)
    assert asked.status_code == 202, asked.text
    assert "cross_owner_reports_to" not in asked.json()
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_withdrawn", "old owner"),
        ("request_created", "owner"),
        ("request_withdrawn", "old pair:subordinate"),
        ("request_withdrawn", "old pair:boss"),
    ]
    for old in mark.requests:
        assert _request(migrated, old).withdraw_reason == "superseded"
    fresh = _request(migrated, asked.json()["id"])
    assert fresh.proposal["values"] == {"areas": ["api/"], "reports_to": None}


def test_patch_that_needs_no_consent_applies_at_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    mine = flow.agent(make_client, owner)
    mark = _mark(migrated)
    done = put(owner, mine.id, areas=["web/"])
    assert done.status_code == 200, done.text
    assert done.json()["areas"] == ["web/"]
    assert _requests(migrated) == []
    assert _trail(migrated, mark, {mine.id: "mine"}) == [("member_updated", "mine")]


def test_patch_refused_by_validation_withdraws_and_files_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend)
    open_id = put(owner, lent, role="reviewer").json()["id"]
    mark = _mark(migrated)
    refused = put(owner, lent, areas=["web/"], reports_to="hmn-nobodyhere")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"reports_to": "not_a_member"}
    assert _request(migrated, open_id).status == "open"
    assert _trail(migrated, mark, {lent: "lent"}) == []


# An admin agent's change at the owner's go (§2.3 ᵃ): the split at `admin_agents.settle`.


def test_go_files_the_fields_of_another_owners_agent_for_its_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend, role="reviewer")
    admin = _admin(make_client, owner)
    waiting = put(admin, lent, role="coder", areas=["web/"])
    assert waiting.status_code == 202, waiting.text
    mark = _mark(migrated)
    done = _go(owner, waiting.json()["id"])
    assert done.json()["id"] == waiting.json()["id"] and done.json()["status"] == "answered"
    [fields] = [r for r in _requests(migrated) if r.id not in mark.requests]
    assert fields.to_human == friend.id
    assert fields.proposal["values"] == {"role": "coder", "role_base": "coder", "areas": ["web/"]}
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_created", "owner"),
        ("request_answered", "old admin"),
    ]
    row = _row(migrated, lent)
    assert (row.role, row.areas) == ("reviewer", ["/"])


def test_go_applies_the_rest_and_announces_it_before_it_files_the_pair(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An own agent with a cross-owner boss: the role applies and is announced, naming the
    request, and only then are both owners asked."""
    friend = flow.human(make_client, migrated, "friend")
    boss = _lent(migrated, friend)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    admin = _admin(make_client, owner)
    waiting = put(admin, reviewer.id, role="coder", reports_to=boss)
    assert waiting.status_code == 202, waiting.text
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    first, second = [r for r in _requests(migrated) if r.id not in mark.requests]
    assert (first.proposal["side"], second.proposal["side"]) == ("boss", "subordinate")
    assert (first.to_human, second.to_human) == (friend.id, owner.id)
    assert _trail(migrated, mark, {reviewer.id: "reviewer"}) == [
        ("member_updated", "reviewer"),
        ("member_changed_by_agent", "reviewer"),
        ("request_created", "pair:boss"),
        ("request_created", "pair:subordinate"),
        ("request_answered", "old admin"),
    ]
    announced = _event(migrated, mark, "member_changed_by_agent").payload
    assert announced["request_id"] == waiting.json()["id"]
    row = _row(migrated, reviewer.id)
    assert (row.role, row.reports_to) == ("coder", None)


def test_go_files_the_owners_request_then_the_pair_and_remembers_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend, role="reviewer")
    boss = flow.agent(make_client, owner)
    admin = _admin(make_client, owner)
    waiting = put(admin, lent, role="coder", reports_to=boss.id)
    assert waiting.status_code == 202, waiting.text
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    fields, first, second = [r for r in _requests(migrated) if r.id not in mark.requests]
    assert fields.proposal["kind"] == "foreign_agent_change"
    assert fields.proposal["values"] == {"role": "coder", "role_base": "coder"}
    assert fields.proposal["cross_owner_reports_to"] == [first.id, second.id]
    assert (first.to_human, second.to_human) == (owner.id, friend.id)
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_created", "owner"),
        ("request_created", "pair:boss"),
        ("request_created", "pair:subordinate"),
        ("request_answered", "old admin"),
    ]
    row = _row(migrated, lent)
    assert (row.role, row.reports_to) == ("reviewer", None)


def test_go_withdraws_the_pair_before_the_owners_request_and_files_anew(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend, role="reviewer")
    boss = flow.agent(make_client, owner)
    later = flow.agent(make_client, owner)
    admin = _admin(make_client, owner)
    # Fields that need no go (§2.3 ᵃ): the owner's request and the pair on the call.
    assert put(admin, lent, areas=["web/"], reports_to=boss.id).status_code == 202
    waiting = put(admin, lent, role="coder", reports_to=later.id)
    assert waiting.status_code == 202, waiting.text
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_withdrawn", "old pair:subordinate"),
        ("request_withdrawn", "old pair:boss"),
        ("request_withdrawn", "old owner"),
        ("request_created", "owner"),
        ("request_created", "pair:boss"),
        ("request_created", "pair:subordinate"),
        ("request_answered", "old admin"),
    ]
    old = [r for r in _requests(migrated) if r.id in mark.requests and r.id != waiting.json()["id"]]
    assert len(old) == 3
    assert all((r.status, r.withdraw_reason) == ("withdrawn", "superseded") for r in old)


def test_go_that_needs_no_further_consent_applies_and_names_the_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    admin = _admin(make_client, owner)
    waiting = put(admin, reviewer.id, role="coder")
    assert waiting.status_code == 202, waiting.text
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    assert _trail(migrated, mark, {reviewer.id: "reviewer"}) == [
        ("member_updated", "reviewer"),
        ("member_changed_by_agent", "reviewer"),
        ("request_answered", "old admin"),
    ]
    assert _event(migrated, mark, "member_changed_by_agent").payload["request_id"] == (
        waiting.json()["id"]
    )
    assert _row(migrated, reviewer.id).role == "coder"


def test_go_clears_a_boss_who_left_meanwhile_for_an_own_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer", reports_to=owner.id)
    boss = flow.agent(make_client, owner)
    admin = _admin(make_client, owner)
    waiting = put(admin, reviewer.id, role="coder", reports_to=boss.id)
    assert waiting.status_code == 202, waiting.text
    assert owner.delete(f"{PROJECT}/members/{boss.id}").status_code == 200
    assert _row(migrated, reviewer.id).reports_to == _row(migrated, owner.id).id
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    row = _row(migrated, reviewer.id)
    assert (row.role, row.reports_to) == ("coder", None)
    assert _trail(migrated, mark, {reviewer.id: "reviewer"}) == [
        ("member_updated", "reviewer"),
        ("member_changed_by_agent", "reviewer"),
        ("request_answered", "old admin"),
    ]
    assert _event(migrated, mark, "member_updated").payload["reports_to"] is None


def test_go_asks_the_owner_to_clear_a_boss_who_left_meanwhile(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Another owner's agent: the cleared boss waits with the fields for its owner."""
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend, role="reviewer")
    sibling = _lent(migrated, friend)
    admin = _admin(make_client, owner)
    waiting = put(admin, lent, role="coder", reports_to=sibling)
    assert waiting.status_code == 202, waiting.text
    assert owner.delete(f"{PROJECT}/members/{sibling}").status_code == 200
    mark = _mark(migrated)
    _go(owner, waiting.json()["id"])
    [fields] = [r for r in _requests(migrated) if r.id not in mark.requests]
    assert fields.proposal["values"] == {"role": "coder", "role_base": "coder", "reports_to": None}
    assert _trail(migrated, mark, {lent: "lent"}) == [
        ("request_created", "owner"),
        ("request_answered", "old admin"),
    ]


def test_go_refused_for_its_proposer_withdraws_and_files_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    friend = flow.human(make_client, migrated, "friend")
    lent = _lent(migrated, friend, role="reviewer")
    boss = flow.agent(make_client, owner)
    later = flow.agent(make_client, owner)
    admin = _admin(make_client, owner)
    assert put(admin, lent, areas=["web/"], reports_to=boss.id).status_code == 202
    waiting = put(admin, lent, role="coder", reports_to=later.id)
    assert waiting.status_code == 202, waiting.text
    _set(migrated, admin.id, trust="member")
    mark = _mark(migrated)
    refused = owner.post(f"{PROJECT}/requests/{waiting.json()['id']}/answer", {"reply_id": "go"})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "proposer_not_admin"
    assert all(_request(migrated, r).status == "open" for r in mark.requests)
    assert _trail(migrated, mark, {lent: "lent"}) == []
