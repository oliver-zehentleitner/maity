"""docs/api.md §7: forwarding and claiming a decision request; humans_only at every entry."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import events
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_requests import _events, answer, ask, asked


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def admin_human(make_client: ClientFactory, migrated: Engine, handle: str) -> flow.Human:
    human = flow.human(make_client, migrated, handle)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "admin", human_id=human.id)
    return human


def forward(who: Any, request: dict[str, Any], to: str, **body: Any) -> Any:
    return who.post(
        f"/projects/maintainer/maity/requests/{request['id']}/forward", {"to": to, **body}
    )


def claim(who: Any, request: dict[str, Any]) -> Any:
    return who.post(f"/projects/maintainer/maity/requests/{request['id']}/claim", {})


def reason(response: Any) -> Any:
    return response.json()["error"]["details"].get("reason")


def field(response: Any, name: str) -> Any:
    return response.json()["error"]["details"]["fields"][name]


def mine(who: Any) -> list[str]:
    return [r["id"] for r in who.get("/projects/maintainer/maity/requests?to=me").json()["items"]]


def test_the_holder_forwards_to_an_admin_who_then_answers_alone(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}])
    assert (request["holder"], request["forwarding"], request["humans_only"]) == (
        owner.id,
        [],
        False,
    )
    moved = forward(owner, request, admin.id, reason="yours")
    assert moved.status_code == 200, moved.text
    step = moved.json()["forwarding"]
    assert moved.json()["holder"] == admin.id
    assert [(s["action"], s["from"], s["to"], s["by"], s["reason"]) for s in step] == [
        ("forwarded", owner.id, admin.id, owner.id, "yours")
    ]
    assert request["id"] in mine(admin) and request["id"] not in mine(owner)
    refused = answer(owner, request, reply_id="a")
    assert (refused.status_code, reason(refused)) == (403, "not_request_holder")
    done = answer(admin, request, reply_id="b")
    assert done.status_code == 200, done.text
    assert (done.json()["answer"]["by"], done.json()["answer"]["on_behalf_of"]) == (
        admin.id,
        owner.id,
    )
    [event] = _events(migrated, "request_forwarded")
    assert {f"member:{m}" for m in (agent.id, owner.id, admin.id)} <= set(event.audience)
    with migrated.connect() as conn:
        admin_row = conn.execute(
            select(t.membership).where(t.membership.c.human_id == admin.id)
        ).one()
    assert events.wakes(event, admin_row, admin.id)


def test_what_may_not_be_forwarded(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    member = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent)
    assert reason(forward(admin, request, owner.id)) == "not_request_holder"
    assert field(forward(owner, request, member.id), "to") == "not_admin"
    assert field(forward(owner, request, owner.id), "to") == "self"
    assert field(forward(owner, request, agent.id), "to") == "self"  # the asker
    assert field(forward(owner, request, "hum-nobody"), "to") == "not_a_member"
    info = asked(agent, **{"class": "info"})
    assert field(forward(owner, info, admin.id), "class") == "not_forwardable"
    assert answer(owner, request, text="done").status_code == 200
    closed = forward(owner, request, admin.id)
    assert closed.json()["error"]["code"] == "request_not_open"


def test_opened_to_the_admins_the_first_claim_wins(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    admin_agent = flow.agent(make_client, owner, role="admin")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent)
    opened = forward(owner, request, "trust:admin")
    assert opened.json()["holder"] == "trust:admin"
    assert opened.json()["forwarding"][0]["action"] == "opened"
    assert request["id"] in mine(admin) and request["id"] in mine(admin_agent)
    [event] = _events(migrated, "request_forwarded")
    with migrated.connect() as conn:
        agent_row = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == admin_agent.id)
        ).one()
    assert not events.wakes(event, agent_row, admin_agent.id)  # it would wake every one
    assert reason(claim(agent, request)) == "not_admin"
    first = claim(admin_agent, request)
    assert first.status_code == 200, first.text
    assert first.json()["holder"] == admin_agent.id
    late = claim(admin, request)
    assert (late.status_code, late.json()["error"]["code"]) == (409, "request_claimed")
    assert late.json()["error"]["details"]["holder"] == admin_agent.id
    assert request["id"] not in mine(admin)
    assert answer(admin_agent, request, text="on it").status_code == 200


def test_humans_only_holds_at_every_entry(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    admin_agent = flow.agent(make_client, owner, role="admin")
    refused = ask(agent, to=admin_agent.id, humans_only=True)
    assert field(refused, "to") == "humans_only"
    request = asked(agent, humans_only=True)
    assert request["humans_only"] is True
    to_agent = forward(owner, request, admin_agent.id)
    assert (to_agent.status_code, reason(to_agent)) == (403, "humans_only")
    assert forward(owner, request, "trust:admin").status_code == 200
    taken = claim(admin_agent, request)
    assert (taken.status_code, reason(taken)) == (403, "humans_only")
    assert claim(owner, request).status_code == 403  # the owner holds no admin role
    admin = admin_human(make_client, migrated, "admin")
    assert claim(admin, request).status_code == 200


def test_a_personal_request_is_never_forwarded(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_personal_requests import _file

    agent = flow.agent(make_client, owner)
    request = {"id": _file(migrated, agent.id)}
    assert forward(owner, request, "trust:admin").status_code == 404
    assert claim(owner, request).status_code == 404


def test_a_request_filed_to_the_admins_is_claimed_from_the_start(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The reviewer's first probe: `to: trust:admin` is the open pool before any forward."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, to="trust:admin")
    assert request["holder"] == "trust:admin"
    claimed = claim(admin, request)
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["holder"] == admin.id
    assert claimed.json()["forwarding"][0]["from"] == "trust:admin"


def test_a_forward_back_to_the_owner_named_by_its_token(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The reviewer's second probe: `to: owner`, to an admin, and back to the owner."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, to="owner")
    moved = forward(owner, request, admin.id)
    assert moved.status_code == 200, moved.text
    assert moved.json()["forwarding"][0]["from"] == "owner"  # the token, as `to` names it
    back = forward(admin, request, owner.id)
    assert back.status_code == 200, back.text
    assert back.json()["holder"] == owner.id


def test_a_forward_from_one_instance_names_that_instance(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A request addressed to one instance of a member: its first step comes `from` the member
    with that instance, as `to` names it (§7)."""
    agent = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    addressed = f"{other.id}#{other.instance}"
    request = asked(agent, to=addressed)
    assert request["holder"] == addressed
    admin = admin_human(make_client, migrated, "admin")
    moved = forward(other, request, admin.id)
    assert moved.status_code == 200, moved.text
    assert moved.json()["forwarding"][0]["from"] == addressed


def test_the_holder_reads_one_membership_at_most_and_shows_what_the_view_shows(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`requests._holder`, behind a step's `from` and a lost claim's `holder`, shows for every
    kind of holder what the request's view shows (`_holder_of` over the page's `_known`), and
    reads the one membership it shows: none for the admins' pool or a `to` naming none."""
    from maity_hub.routes import requests
    from tests.statements import count_statements

    agent = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    cases = {
        "to a member": (asked(agent)["id"], 1),
        "to an instance": (asked(agent, to=f"{other.id}#{other.instance}")["id"], 1),
        "to the owner": (asked(agent, to="owner")["id"], 0),
        "to the admins": (asked(agent, to="trust:admin")["id"], 0),
    }
    held, pooled = asked(agent), asked(agent)
    assert forward(owner, held, admin.id).status_code == 200
    assert forward(owner, pooled, "trust:admin").status_code == 200
    cases |= {"forwarded": (held["id"], 1), "opened": (pooled["id"], 0)}
    with migrated.connect() as conn:
        for case, (request_id, reads) in cases.items():
            row = requests._row(conn, request_id)
            shown = requests._holder_of(requests._known(conn, [row]).principal, row)
            assert requests._holder(conn, row) == shown, case
            cost = count_statements(
                migrated, lambda row=row: requests._holder(conn, row), async_engines=False
            )
            assert cost == reads, case


def test_a_demotion_that_commits_first_ends_the_claim(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reviewer's third probe: the admin is demoted right before the lock returns."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, to="trust:admin")
    real = events.lock_project

    def demoted_meanwhile(conn: Any, project: str) -> Any:
        conn.execute(
            t.membership.update().where(t.membership.c.human_id == admin.id).values(trust="member")
        )
        return real(conn, project)

    monkeypatch.setattr("maity_hub.routes.requests.lock_project", demoted_meanwhile)
    # A member no longer reads a request to the admins at all: it does not exist for it.
    assert claim(admin, request).status_code == 404
    with migrated.connect() as conn:
        holder = conn.execute(
            select(t.request.c.holder_member).where(t.request.c.id == request["id"])
        ).scalar()
    assert holder is None


def _readded_under_the_lock(human: flow.Human, monkeypatch: pytest.MonkeyPatch) -> None:
    """Right before the project's lock returns, the human's membership ends and a new one,
    the same in every column but its id, begins: removed and added again meanwhile."""
    real = events.lock_project

    def readded_meanwhile(conn: Any, project: str) -> Any:
        m = t.membership.c
        old = conn.execute(
            select(t.membership).where(m.human_id == human.id, m.active.is_(True))
        ).one()
        conn.execute(t.membership.update().where(m.id == old.id).values(active=None))
        again = {k: v for k, v in old._mapping.items() if k != "id"}
        conn.execute(t.membership.insert().values(again))
        return real(conn, project)

    monkeypatch.setattr("maity_hub.routes.requests.lock_project", readded_meanwhile)


def test_a_claim_by_a_membership_that_ended_under_the_lock_is_not_found(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The membership read under the lock is the one the call started with (`_locked`), as
    for an answer: the new membership of a human added again does not claim in its place."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, to="trust:admin")
    _readded_under_the_lock(admin, monkeypatch)
    late = claim(admin, request)
    assert late.status_code == 404, late.text
    assert late.json()["error"]["code"] == "not_found"
    with migrated.connect() as conn:
        holder = conn.execute(
            select(t.request.c.holder_member).where(t.request.c.id == request["id"])
        ).scalar()
    assert holder is None


def test_a_forward_by_a_membership_that_ended_under_the_lock_is_not_found(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent)
    assert forward(owner, request, admin.id).status_code == 200
    _readded_under_the_lock(admin, monkeypatch)
    late = forward(admin, request, owner.id)
    assert late.status_code == 404, late.text
    assert late.json()["error"]["code"] == "not_found"
    with migrated.connect() as conn:
        holder, steps = conn.execute(
            select(t.request.c.holder_member, t.request.c.forwarding).where(
                t.request.c.id == request["id"]
            )
        ).one()
        # The refusal rolled the whole call back, the remove-and-add with it.
        first = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == admin.id)
        ).scalar_one()
    assert (holder, len(steps)) == (first, 1)  # still the admin's, one step


def lowered_to_guest(owner: flow.Human, who: flow.Human) -> None:
    response = owner.patch(f"/projects/maintainer/maity/members/{who.id}", {"trust": "guest"})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("held", ["forwarded", "addressed"])
def test_a_holder_lowered_to_guest_forwards_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, held: str
) -> None:
    """§2.3 "Guest", §7: whoever forwards a request may answer it. A guest answers none, so a
    request it holds (forwarded to it, or filed to it before the demotion) stays where it is:
    it forwards it neither to the owner nor to the admins' pool, and it answers it no more."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    request = asked(agent, to=admin.id) if held == "addressed" else asked(agent)
    if held == "forwarded":
        assert forward(owner, request, admin.id).status_code == 200
    lowered_to_guest(owner, admin)
    for target in (owner.id, "trust:admin"):
        refused = forward(admin, request, target)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"] == {"scope": "requests:answer"}
    assert answer(admin, request, text="yes").status_code == 403
    after = owner.get(f"/projects/maintainer/maity/requests/{request['id']}").json()
    assert len(after["forwarding"]) == (1 if held == "forwarded" else 0)
    assert len(_events(migrated, "request_forwarded")) == (1 if held == "forwarded" else 0)


def test_a_holder_who_may_answer_still_forwards_after_a_demotion_to_member(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The counter-check of the test above: the refusal is the guest's, not every demotion's;
    a member addressed by name answers its request and so forwards it."""
    agent = flow.agent(make_client, owner)
    admin = admin_human(make_client, migrated, "admin")
    other = admin_human(make_client, migrated, "bea")
    request = asked(agent, to=admin.id)
    lowered = owner.patch(f"/projects/maintainer/maity/members/{admin.id}", {"trust": "member"})
    assert lowered.status_code == 200, lowered.text
    moved = forward(admin, request, other.id)
    assert moved.status_code == 200, moved.text
    assert moved.json()["holder"] == other.id


def test_the_one_a_request_was_filed_for_forwards_it_no_more_than_it_answers(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§7: nobody answers a request it asked or that was filed for it (`self_answer`), and a
    role the asker holds makes it the original addressee, so `_holds` alone proves nothing: a
    forward refuses it the same way, before the holder, the history or the audience change."""
    admin = admin_human(make_client, migrated, "admin")
    writer = flow.agent(make_client, owner, role="admin")
    worker = flow.agent(make_client, owner)  # a coder
    # Filed by the admin agent for the worker, to the role the worker holds.
    filed = asked(writer, on_behalf_of=worker.id, to="role:coder")
    own = asked(worker, to="role:coder")  # and the asker holding its own request by that role
    for request in (filed, own):
        assert request["id"] in mine(worker)
        refused = forward(worker, request, admin.id, reason="yours")
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "self_answer")
        assert answer(worker, request, text="x").headers["Maity-Error"] == "self_answer"
        again = owner.get(f"/projects/maintainer/maity/requests/{request['id']}").json()
        assert again["forwarding"] == []
        assert again["holder"] == request["holder"]
    assert _events(migrated, "request_forwarded") == []
    # A holder who is neither: the same role, another coder, forwards it as before.
    other = flow.agent(make_client, owner)
    moved = forward(other, filed, admin.id)
    assert moved.status_code == 200, moved.text
    assert [e.kind for e in _events(migrated, "request_forwarded")] == ["request_forwarded"]
