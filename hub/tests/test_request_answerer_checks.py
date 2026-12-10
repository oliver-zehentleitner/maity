"""docs/api.md §7 "Forwarding and claiming a decision request": the holder who forwards a
request "must also be one who may answer" it, "by the checks of an answer in its order".

`answer` and the forward (`_refuse_unless_answerer`) each state those seven checks
(hub/context/requests.md, "A request is forwarded only by a holder who may answer it"). Here
the same caller and the same request go to both routes, and the two refusals are compared
with each other and with the literal: a change of one copy, or of both at once, is seen.
The order of the refusals is pinned for each route, and so is what differs between the
routes by the contract: where the holder test sits, and what only an answer carries. The
relayed owner of a proxy (`on_behalf_of`, §2.3) sits between the second and the third check
on both routes (the owner's decision req-mebqeep66nqe of 2026-12-09)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_placements import Setup, place, placed
from tests.test_placements import setup as setup  # noqa: F401 - the placement fixture
from tests.test_request_forwarding import admin_human, forward, lowered_to_guest
from tests.test_requests import answer, asked
from tests.test_runner_stream import member

Refusal = tuple[int, dict[str, Any]]

ACTION = {"method": "POST", "path": "/projects/maintainer/maity/ticker", "query": None}
UNKNOWN_KIND = {"kind": "no-such-kind"}
ANOTHERS_INVITATION = {"kind": "invitation", "to": "hum-somebody-else"}

ACTION_NEEDS_OWNER: dict[str, Any] = {
    "code": "forbidden",
    "message": "only a human with trust owner answers a proxy's call, directly",
    "details": {"reason": "action_needs_owner"},
}
HUMANS_ONLY: dict[str, Any] = {
    "code": "forbidden",
    "message": "only a human answers or holds this request",
    "details": {"reason": "humans_only"},
}
# An agent on a placement's consent request: the third check's refusal, with its own text.
HUMANS_ONLY_PLACEMENT: dict[str, Any] = {
    "code": "forbidden",
    "message": "only the runner's owner answers a placement's consent request",
    "details": {"reason": "humans_only"},
}
RUNNER_OWNER_ONLY: dict[str, Any] = {
    "code": "forbidden",
    "message": "only the runner's owner answers a placement's consent request",
    "details": {"reason": "runner_owner_only"},
}
NOT_THE_INVITEE: dict[str, Any] = {
    "code": "forbidden",
    "message": "this request is not theirs to answer",
    "details": {"reason": "not_the_invitee"},
}
LACKS_THE_SCOPE: dict[str, Any] = {
    "code": "forbidden",
    "message": "the role lacks the scope",
    "details": {"scope": "requests:answer"},
}
SELF_ANSWER: dict[str, Any] = {
    "code": "self_answer",
    "message": "nobody answers a request it asked or that was filed for it",
    "details": {},
}
NOT_HOLDER: dict[str, Any] = {
    "code": "forbidden",
    "message": "only the request's holder does this",
    "details": {"reason": "not_request_holder"},
}
PROXY_RELAYS_ONLY: dict[str, Any] = {
    "code": "forbidden",
    "message": "a proxy records its owner's answer, with on_behalf_of",
    "details": {"reason": "proxy_relays_only"},
}


def invalid(fields: dict[str, str]) -> dict[str, Any]:
    return {
        "code": "invalid",
        "message": "the request does not validate",
        "details": {"fields": fields},
    }


def unknown_kind(request: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": "proposal_kind_unknown",
        "message": f"request {request['id']} carries a proposal of a kind this hub does not know",
        "details": {"kind": "no-such-kind"},
    }


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def mark(engine: Engine, request: dict[str, Any], **values: Any) -> None:
    """What the request is, set on its row: the checks read the row, and several of these
    states no route files on a `decision` request anyone holds."""
    with engine.begin() as conn:
        conn.execute(update(t.request).where(t.request.c.id == request["id"]).values(**values))


def refusal(response: Any) -> Refusal:
    """The whole refusal: the status and the error with its code, message and details."""
    error: dict[str, Any] = response.json()["error"]
    assert set(error) == {"code", "message", "details"}, error
    assert response.headers["Maity-Error"] == error["code"]
    return (response.status_code, error)


def both(who: Any, request: dict[str, Any], to: str, **answer_body: Any) -> tuple[Refusal, Refusal]:
    """The same caller's answer and forward of the same request, both refused, so that the
    second finds the request as the first did."""
    body = answer_body or {"text": "yes"}
    return (refusal(answer(who, request, **body)), refusal(forward(who, request, to)))


def same_on_both(who: Any, request: dict[str, Any], to: str, status: int, error: Any) -> None:
    answered, forwarded = both(who, request, to)
    assert answered == forwarded
    assert answered == (status, error)
    assert forwarded == (status, error)


def untouched(owner: flow.Human, request: dict[str, Any]) -> None:
    after = owner.get(f"/projects/maintainer/maity/requests/{request['id']}").json()
    assert (after["status"], after["forwarding"]) == ("open", request["forwarding"])


# --- each check, the same caller and request on both routes ---------------------------


def test_a_proposal_of_an_unknown_kind_fails_loud_on_both_routes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The first check (`proposals.require_known`), for the holder itself."""
    request = asked(flow.agent(make_client, owner))
    admin = admin_human(make_client, migrated, "admin")
    mark(migrated, request, proposal=UNKNOWN_KIND)
    same_on_both(owner, request, admin.id, 500, unknown_kind(request))


def test_a_holder_who_is_no_owner_neither_answers_nor_forwards_a_proxys_call(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The second check (`action_needs_owner`): a human admin the call is addressed to."""
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=admin.id)
    mark(migrated, request, action=ACTION)
    same_on_both(admin, request, owner.id, 403, ACTION_NEEDS_OWNER)
    untouched(owner, request)


def test_an_agent_holding_a_humans_only_request_neither_answers_nor_forwards_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The third check (`humans_only`): the agent the request is addressed to."""
    agent = flow.agent(make_client, owner, role="admin")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(owner, to=agent.id)
    mark(migrated, request, humans_only=True)
    same_on_both(agent, request, admin.id, 403, HUMANS_ONLY)
    untouched(owner, request)


def placement_request(s: Setup, asker: Any, to: str) -> dict[str, Any]:
    """A `decision` request held by `to` that carries a placement on the owner's runner: a
    consent filed before the rule was a project request, held to the same rule (§15.6)."""
    request = asked(asker, to=to)
    mark(s.engine, request, placement_id=placed(s)["id"])
    return request


def test_a_holder_off_the_runners_side_neither_answers_nor_forwards_a_placements_consent(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    """The fourth check (`runner_owner_only`), with the text of the request routes."""
    other = member(make_client, setup.engine, "admin")
    request = placement_request(setup, setup.agent, other.id)
    same_on_both(other, request, setup.owner.id, 403, RUNNER_OWNER_ONLY)
    untouched(setup.owner, request)


def test_a_holder_the_proposals_kind_refuses_neither_answers_nor_forwards_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The fifth check (the kind's own rule): an invitation of somebody else, held by the
    owner."""
    request = asked(flow.agent(make_client, owner))
    admin = admin_human(make_client, migrated, "admin")
    mark(migrated, request, proposal=ANOTHERS_INVITATION)
    same_on_both(owner, request, admin.id, 403, NOT_THE_INVITEE)


def test_a_holder_lowered_to_guest_gets_the_same_refusal_on_both_routes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The sixth check (`inbox.may_answer`): the refusal names the scope."""
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=admin.id)
    lowered_to_guest(owner, admin)
    same_on_both(admin, request, owner.id, 403, LACKS_THE_SCOPE)
    untouched(owner, request)


def test_the_asker_holding_its_own_request_gets_self_answer_on_both_routes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The seventh check (`self_answer`): a role in `to` makes the asker its holder."""
    admin = admin_human(make_client, migrated, "admin")
    worker = flow.agent(make_client, owner)  # a coder
    request = asked(worker, to="role:coder")
    same_on_both(worker, request, admin.id, 409, SELF_ANSWER)
    untouched(owner, request)


# --- the proxy relays its owner on both routes (§2.3; req-mebqeep66nqe, 2026-12-09) ------


@pytest.mark.parametrize("to", ["member", "role:proxy"])
def test_a_proxy_neither_answers_nor_forwards_in_its_own_right(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, to: str
) -> None:
    """The relayed owner, between the second and the third check: a proxy holding a request
    addressed to it, by its member id or by its role, without `on_behalf_of`."""
    proxy = flow.agent(make_client, owner, role="proxy")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=proxy.id if to == "member" else to)
    same_on_both(proxy, request, admin.id, 403, PROXY_RELAYS_ONLY)
    untouched(owner, request)


def test_a_proxy_forwards_for_its_owner_as_it_answers_for_them(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    proxy = flow.agent(make_client, owner, role="proxy")
    admin = admin_human(make_client, migrated, "admin")
    worker = flow.agent(make_client, owner)
    request = asked(worker, to=proxy.id)
    named = forward(proxy, request, admin.id, on_behalf_of=worker.id)
    assert refusal(named) == (400, invalid({"on_behalf_of": "not_an_owner"}))
    nobody = forward(proxy, request, admin.id, on_behalf_of="hum-nobody")
    assert refusal(nobody) == (400, invalid({"on_behalf_of": "not_a_member"}))
    untouched(owner, request)
    moved = forward(proxy, request, admin.id, on_behalf_of=owner.id, reason="the owner's")
    assert moved.status_code == 200, moved.text
    assert moved.json()["holder"] == admin.id
    [step] = moved.json()["forwarding"]
    assert (step["action"], step["to"], step["by"], step["on_behalf_of"], step["reason"]) == (
        "forwarded",
        admin.id,
        proxy.id,
        owner.id,
        "the owner's",
    )
    done = answer(admin, request, text="yes")
    assert done.status_code == 200, done.text


def test_an_admin_forwards_as_before_and_names_no_one_on_whose_behalf(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    holder = admin_human(make_client, migrated, "holder")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=holder.id)
    named = forward(holder, request, admin.id, on_behalf_of=owner.id)
    assert refusal(named) == (400, invalid({"on_behalf_of": "proxy_only"}))
    assert refusal(answer(holder, request, text="yes", on_behalf_of=owner.id)) == refusal(named)
    untouched(owner, request)
    moved = forward(holder, request, admin.id)
    assert moved.status_code == 200, moved.text
    [step] = moved.json()["forwarding"]
    assert set(step) == {"action", "from", "to", "by", "reason", "at"}
    assert (step["from"], step["to"], step["by"]) == (holder.id, admin.id, holder.id)


def test_a_proxys_call_comes_before_the_relayed_owner_on_both_routes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    proxy = flow.agent(make_client, owner, role="proxy")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=proxy.id)
    mark(migrated, request, action=ACTION)
    same_on_both(proxy, request, admin.id, 403, ACTION_NEEDS_OWNER)


def test_the_relayed_owner_comes_before_humans_only_on_both_routes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    proxy = flow.agent(make_client, owner, role="proxy")
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=proxy.id)
    mark(migrated, request, humans_only=True)
    same_on_both(proxy, request, admin.id, 403, PROXY_RELAYS_ONLY)
    relayed = {"on_behalf_of": owner.id}
    answered = refusal(answer(proxy, request, text="yes", **relayed))
    assert answered == refusal(forward(proxy, request, admin.id, **relayed)) == (403, HUMANS_ONLY)


# --- the order, on both routes: whoever fails two checks gets the first one's refusal ----


def test_an_unknown_kind_comes_before_a_proxys_call(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=admin.id)
    mark(migrated, request, proposal=UNKNOWN_KIND, action=ACTION)
    same_on_both(admin, request, owner.id, 500, unknown_kind(request))


def test_a_proxys_call_comes_before_humans_only_for_an_agent_holding_both(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    request = asked(owner, to=agent.id)
    mark(migrated, request, action=ACTION, humans_only=True)
    same_on_both(agent, request, owner.id, 403, ACTION_NEEDS_OWNER)


def test_no_agent_comes_before_not_the_runners_owner_on_a_placements_consent(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    """An agent is never the runner's owner, so it fails the third and the fourth check: the
    third answers, `humans_only` with the placement's text."""
    agent = flow.agent(make_client, setup.owner, role="admin")
    other = member(make_client, setup.engine, "admin")
    request = placement_request(setup, setup.owner, agent.id)
    same_on_both(agent, request, other.id, 403, HUMANS_ONLY_PLACEMENT)


def test_the_kinds_rule_comes_before_the_scope(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=admin.id)
    lowered_to_guest(owner, admin)
    mark(migrated, request, proposal=ANOTHERS_INVITATION)
    same_on_both(admin, request, owner.id, 403, NOT_THE_INVITEE)


def test_the_scope_comes_before_self_answer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An asker that holds its own request by a role and was lowered to guest fails the
    sixth and the seventh check."""
    admin = admin_human(make_client, migrated, "admin")
    worker = flow.agent(make_client, owner)  # a coder
    request = asked(worker, to="role:coder")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == worker.id).values(trust="guest")
        )
    same_on_both(worker, request, admin.id, 403, LACKS_THE_SCOPE)


# --- the order of an answer around what only an answer carries ---------------------------


def test_on_an_answer_a_proxys_call_comes_before_the_relayed_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`on_behalf_of` from one who is no proxy is `invalid` (§2.3), but only after the
    second check."""
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), to=admin.id)
    mark(migrated, request, action=ACTION)
    refused = refusal(answer(admin, request, text="yes", on_behalf_of=owner.id))
    assert refused == (403, ACTION_NEEDS_OWNER)


def test_on_an_answer_the_relayed_owner_comes_before_humans_only(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    request = asked(owner, to=agent.id)
    mark(migrated, request, humans_only=True)
    refused = refusal(answer(agent, request, text="yes", on_behalf_of=owner.id))
    assert refused == (
        400,
        {
            "code": "invalid",
            "message": "the request does not validate",
            "details": {"fields": {"on_behalf_of": "proxy_only"}},
        },
    )
    assert refusal(answer(agent, request, text="yes")) == (403, HUMANS_ONLY)


# --- where the holder test sits: first on a forward, after the fourth check on an answer --


def forwarded_to_another(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> tuple[dict[str, Any], flow.Human]:
    """A request the owner forwarded to an admin, who holds it now."""
    request = asked(flow.agent(make_client, owner))
    holder = admin_human(make_client, migrated, "holder")
    moved = forward(owner, request, holder.id)
    assert moved.status_code == 200, moved.text
    result: dict[str, Any] = moved.json()
    return (result, holder)


def test_one_who_does_not_hold_a_forwarded_proxys_call_and_is_no_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """An answer refuses by the second check before it asks who holds the request; a
    forward asks that first (§7, "Forward" and "Answering")."""
    request, holder = forwarded_to_another(owner, make_client, migrated)
    other = admin_human(make_client, migrated, "other")
    mark(migrated, request, action=ACTION)
    answered, forwarded = both(other, request, owner.id)
    assert answered == (403, ACTION_NEEDS_OWNER)
    assert forwarded == (403, NOT_HOLDER)
    untouched(owner, request)


def test_an_agent_that_does_not_hold_a_forwarded_humans_only_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    request, holder = forwarded_to_another(owner, make_client, migrated)
    agent = flow.agent(make_client, owner, role="admin")
    mark(migrated, request, humans_only=True)
    answered, forwarded = both(agent, request, owner.id)
    assert answered == (403, HUMANS_ONLY)
    assert forwarded == (403, NOT_HOLDER)
    untouched(owner, request)


def test_one_off_the_runners_side_who_does_not_hold_a_forwarded_placements_consent(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    request = asked(setup.agent)
    holder = admin_human(make_client, setup.engine, "holder")
    moved = forward(setup.owner, request, holder.id)
    assert moved.status_code == 200, moved.text
    other = member(make_client, setup.engine, "admin")
    mark(setup.engine, request, placement_id=placed(setup)["id"])
    answered, forwarded = both(other, request, setup.owner.id)
    assert answered == (403, RUNNER_OWNER_ONLY)
    assert forwarded == (403, NOT_HOLDER)


def test_one_who_does_not_hold_a_forwarded_request_gets_that_before_the_kinds_rule(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """From the fifth check on, the holder test has run on an answer too: both routes say
    `not_request_holder` to the owner who passed the request on."""
    request, holder = forwarded_to_another(owner, make_client, migrated)
    mark(migrated, request, proposal=ANOTHERS_INVITATION)
    other = admin_human(make_client, migrated, "other")
    same_on_both(owner, request, other.id, 403, NOT_HOLDER)


def test_on_a_forward_the_holder_test_comes_before_the_first_check(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A request nobody forwarded yet, of an unknown kind: an admin who is not its addressee
    is told so on a forward, while an answer fails loud on the kind first."""
    request = asked(flow.agent(make_client, owner))
    admin = admin_human(make_client, migrated, "admin")
    mark(migrated, request, proposal=UNKNOWN_KIND)
    answered, forwarded = both(admin, request, owner.id)
    assert answered == (500, unknown_kind(request))
    assert forwarded == (403, NOT_HOLDER)


def test_a_request_that_is_no_decision_is_refused_as_such_before_any_check_of_the_forward(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Only a `decision` request is forwarded (§7): for any other class the forward never
    reaches the seven checks, and the answer gives the check's refusal."""
    admin = admin_human(make_client, migrated, "admin")
    request = asked(flow.agent(make_client, owner), **{"class": "info"}, to=admin.id)
    lowered_to_guest(owner, admin)
    answered, forwarded = both(admin, request, owner.id)
    assert answered == (403, LACKS_THE_SCOPE)
    assert forwarded == (
        400,
        {
            "code": "invalid",
            "message": "only a decision request is forwarded",
            "details": {"fields": {"class": "not_forwardable"}},
        },
    )


# --- the text of `runner_owner_only` where a placement gives it --------------------------


def test_a_placement_by_one_off_the_runners_side_is_refused_with_the_placements_text(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    """§15.6: the same reason as on a placement's consent request, with a text of its own."""
    other = member(make_client, setup.engine, "admin")
    theirs = flow.agent(make_client, other, role="member")
    assert refusal(place(setup, other, agent={"id": theirs.id})) == (
        403,
        {
            "code": "forbidden",
            "message": "only the runner's owner places agents on it",
            "details": {"reason": "runner_owner_only"},
        },
    )
