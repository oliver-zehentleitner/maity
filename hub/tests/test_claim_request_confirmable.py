"""docs/api.md §6.4 `can_confirm`, §6.5 "Who confirms" and "What waits for a confirmer"
(tsk-xrn8967mbrtk): each `claim_requests` item says whether its reader confirms it now, by the
one check of `…/claim/confirm`, and a confirmer lists the requests that wait for it.

Each rule is checked against its counter-case: the reader who confirms beside one who does not,
the listed request beside one left out."""

from __future__ import annotations

import json
import secrets
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import availability, clock, outsiders, probe, public_pages
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.list_rows import flat_rows, same_for_3_and_30
from tests.statements import listening
from tests.test_bridge_calls import Calls
from tests.test_claim_requests import TASKS, P, _card, _human, _policy, _project_id, _requested
from tests.test_outsider_join import _outside_agent
from tests.test_proxy_go import Proxy

LIST = f"{P}/claim-requests"
ALL = "/claim-requests"


@pytest.fixture
def make_client(make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> ClientFactory:
    """A hub that serves public pages, without its probe or public-pages worker."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    monkeypatch.setattr(public_pages.Worker, "start", lambda self: None)
    return lambda **kw: make_client(**{"public_pages": True, **kw})


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity", public_page="on")
    return human


@pytest.fixture
def outsider(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated, "stranger")


@pytest.fixture
def agent(
    monkeypatch: pytest.MonkeyPatch,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
) -> flow.Agent:
    """An agent with trust `outside` from the real join and exchange."""
    monkeypatch.setattr(outsiders, "JOINS_ON", True)
    return _outside_agent(make_client, owner, outsider)


def _item(reader: Any, card: str) -> dict[str, Any]:
    """The card's one `claim_requests` item as `reader` reads it."""
    read = reader.get(f"{TASKS}/{card}")
    assert read.status_code == 200, read.text
    items: list[dict[str, Any]] = read.json()["claim_requests"]
    assert len(items) == 1, items
    return items[0]


def _can(reader: Any, card: str) -> Any:
    return _item(reader, card)["can_confirm"]


def _listed(reader: Any, path: str = LIST) -> list[str]:
    answer = reader.get(path)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert set(body) == {"items", "next_cursor"}
    return [item["id"] for item in body["items"]]


def _in_list(reader: Any, card: str) -> dict[str, Any]:
    answer = reader.get(f"{TASKS}?status=all&limit=200")
    assert answer.status_code == 200, answer.text
    found = [c for c in answer.json()["items"] if c["id"] == card]
    assert len(found) == 1
    items: list[dict[str, Any]] = found[0]["claim_requests"]
    return items[0]


# --- can_confirm on the card ---------------------------------------------------------------


def test_can_confirm_is_the_readers_own_on_the_list_and_the_single_read(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    member = _human(make_client, migrated, "plain", "member")
    admin = _human(make_client, migrated, "boss", "admin")
    for reader, expected in ((owner, True), (admin, True), (member, False)):
        assert _can(reader, card) is expected
        assert _in_list(reader, card)["can_confirm"] is expected
        assert set(_item(reader, card)) == {
            "id", "member_id", "instance", "requested_at", "can_confirm"
        }  # fmt: skip
    # The field is the reader's check, the one `…/claim/confirm` answers by.
    refused = member.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert refused.json()["error"]["details"]["reason"] == "not_a_confirmer"


def test_the_requesting_agent_reads_false_and_its_202_carries_the_object_without_it(
    agent: flow.Agent, owner: flow.Human
) -> None:
    card = _card(owner)
    filed = agent.post(f"{TASKS}/{card}/claim", {})
    assert filed.status_code == 202, filed.text
    body = filed.json()
    assert set(body["claim_request"]) == {"id", "member_id", "instance", "requested_at"}
    assert body["claim_requests"][0]["can_confirm"] is False
    assert _can(agent, card) is False


def test_every_reader_from_outside_reads_false(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """An outsider of the public project, the requesting agent's owner from outside, and the
    agent itself: the same shape as a member's, `false` for every one of them."""
    card = _card(owner)
    _requested(agent, card)
    passer_by = flow.human(make_client, migrated, "passer-by")
    for reader in (passer_by, outsider, agent):
        item = _item(reader, card)
        assert item["can_confirm"] is False
        assert _in_list(reader, card)["can_confirm"] is False
    assert _can(owner, card) is True


def test_the_owner_of_the_agent_joined_as_admin_reads_false(
    agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    card = _card(owner)
    _requested(agent, card)
    factory.membership(
        migrated, _project_id(migrated), "coder", trust="admin", human_id=outsider.id
    )
    assert _can(outsider, card) is False
    assert _listed(outsider) == []
    assert _can(owner, card) is True


def test_an_admin_agent_confirms_under_agent_and_direct_only(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    assert _can(admin_agent, card) is False
    assert _listed(admin_agent) == []
    _policy(owner, outside_claims="agent")
    assert _can(admin_agent, card) is True
    assert _listed(admin_agent) == [request["id"]]
    _policy(owner, outside_claims="direct")  # a request from before the switch keeps waiting
    assert _can(admin_agent, card) is True
    assert _can(owner, card) is True


def test_the_coordinator_seat_confirms_under_agent(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    seat = flow.agent(make_client, owner, role="coder")
    other = flow.agent(make_client, owner, role="coder")
    done = owner.patch(P, {"policy": {"coordinator": seat.id}, "reason": "seat"})
    assert done.status_code == 200, done.text
    assert (_can(seat, card), _can(other, card)) == (False, False)  # `human`: agents confirm none
    _policy(owner, outside_claims="agent")
    assert (_can(seat, card), _can(other, card)) == (True, False)
    assert (_listed(seat), _listed(other)) == ([request["id"]], [])
    confirmed = seat.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert confirmed.status_code == 200, confirmed.text


def test_the_substitute_confirms_while_it_stands_in(
    agent: flow.Agent,
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The substitute must be an agent admin when it is set; one demoted since confirms only
    through the seat, and the seat is its only while it stands in. Whether it stands in is
    `availability.substitute_stands_in` (tested in test_availability); here it is set."""
    card = _card(owner)
    request = _requested(agent, card)
    seat = flow.agent(make_client, owner, role="coder")
    substitute = flow.agent(make_client, owner, trust="admin", role="coder")
    done = owner.patch(
        P,
        {
            "policy": {"coordinator": seat.id, "coordinator_substitute": substitute.id},
            "reason": "s",
        },
    )
    assert done.status_code == 200, done.text
    _policy(owner, outside_claims="agent")
    with migrated.begin() as conn:  # demoted after it was set: no tasks:admin of its own
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == substitute.id)
            .values(trust="member")
        )
    monkeypatch.setattr(availability, "substitute_stands_in", lambda conn, project: False)
    assert (_can(substitute, card), _listed(substitute)) == (False, [])
    monkeypatch.setattr(availability, "substitute_stands_in", lambda conn, project: True)
    assert (_can(substitute, card), _listed(substitute)) == (True, [request["id"]])
    confirmed = substitute.post(f"{TASKS}/{card}/claim/confirm", {"request_id": request["id"]})
    assert confirmed.status_code == 200, confirmed.text


def test_a_bridge_confirms_nothing_and_its_served_agent_does(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    _policy(owner, outside_claims="agent")
    project_id = _project_id(migrated)
    served = factory.agent(migrated, project_id, owner.id, "coder", trust="admin")
    bridge = factory.agent(migrated, project_id, owner.id, "coder", instance="brg1")
    made = owner.post(
        f"{P}/members/{served.agent_id}/bridges", {"bridge": bridge.agent_id, "purpose": "git"}
    )
    assert made.status_code == 201, made.text
    through = Calls(make_client(), bridge)
    read = through.get(f"{TASKS}/{card}", served.agent_id)
    assert read.status_code == 200, read.text
    assert read.json()["claim_requests"][0]["can_confirm"] is False
    listed = through.get(LIST, served.agent_id)
    assert (listed.status_code, listed.json()["items"]) == (200, [])
    itself = Calls(make_client(), served)
    assert itself.get(f"{TASKS}/{card}").json()["claim_requests"][0]["can_confirm"] is True
    assert [i["id"] for i in itself.get(LIST).json()["items"]] == [request["id"]]


def test_a_proxy_reads_false_and_its_owners_go_stays_unspent(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A proxy confirms nothing (§6.5, the filter), so the confirmer check refuses it before it
    asks for `tasks:admin`, the scope a proxy's go opens: a write that answers the card, here
    its watch, leaves the owner's go bound to it unused, and a confirm bound to a go is
    refused without spending it."""
    card = _card(owner)
    request = _requested(agent, card)
    proxy = Proxy(
        make_client(),
        factory.agent(migrated, _project_id(migrated), owner.id, "proxy", instance="prx1"),
    )
    watch = f"{TASKS}/{card}/watch"
    confirm = f"{TASKS}/{card}/claim/confirm"
    confirm_body = json.dumps({"request_id": request["id"]})
    gone: list[str] = []
    for method, path, body in (("PUT", watch, None), ("POST", confirm, confirm_body)):
        asked = proxy.ask({"method": method, "path": path, "query": None, "body": body})
        assert asked.status_code == 201, asked.text
        go = asked.json()["id"]
        answered = owner.post(f"{P}/requests/{go}/answer", {"reply_id": "go"})
        assert answered.status_code == 200, answered.text
        gone.append(go)
    watched = proxy.call("PUT", watch, None, on_request=gone[0])
    assert watched.status_code == 200, watched.text
    assert watched.json()["claim_requests"][0]["can_confirm"] is False
    refused = proxy.call("POST", confirm, confirm_body, on_request=gone[1])
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "not_a_confirmer"
    for go in gone:
        action = owner.get(f"{P}/requests/{go}").json()["action"]
        assert (action["used_at"], action["used_seq"]) == (None, None), go
    with migrated.connect() as conn:
        used = conn.execute(select(t.event).where(t.event.c.kind == "request_action_used")).all()
    assert used == []


def test_no_event_carries_can_confirm(
    agent: flow.Agent, owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Filing, a PATCH beside a waiting request, a decline, a confirm: the field is the
    reader's, and no stored event shows it."""
    card = _card(owner)
    first = _requested(agent, card)
    assert owner.patch(f"{TASKS}/{card}", {"title": "Renamed"}).status_code == 200
    declined = owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": first["id"]})
    assert declined.status_code == 200, declined.text
    # A confirmer's decline blocks the agent's next request on this card until it is reopened
    # or reassigned (§6.5, `declined_on_card`), so the confirmed request is on another card.
    other = _card(owner)
    again = _requested(agent, other)
    confirmed = owner.post(f"{TASKS}/{other}/claim/confirm", {"request_id": again["id"]})
    assert confirmed.status_code == 200, confirmed.text
    with migrated.connect() as conn:
        payloads = conn.execute(select(t.event.c.kind, t.event.c.payload)).all()
    kinds = {row.kind for row in payloads}
    assert {"claim_requested", "claim_declined", "task_claimed", "task_updated"} <= kinds
    assert not [row.kind for row in payloads if "can_confirm" in json.dumps(row.payload)]


# --- the lists of what waits for a confirmer -----------------------------------------------


def _waiting(
    engine: Engine, project_id: str, member: int, owner_id: str, at: Any, title: str = "A card"
) -> str:
    """A card with a waiting claim request of the outside agent `member`, written directly."""
    with engine.connect() as conn:
        creator = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id, t.membership.c.trust == "owner"
            )
        ).scalar_one()
    card = factory.card(engine, project_id, creator, title=title, open_to_outsiders=True)
    request_id = new_id("claim_request")
    with engine.begin() as conn:
        conn.execute(
            insert(t.claim_request).values(
                id=request_id,
                project_id=project_id,
                task_id=card,
                member_id=member,
                instance="wle2",
                owner_id=owner_id,
                status="pending",
                pending=True,
                requested_at=at,
                lapses_at=at + timedelta(hours=1),
            )
        )
    return request_id


def test_the_list_is_what_the_cards_show_with_can_confirm_true(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    project_id = _project_id(migrated)
    mine = _card(owner, "Mine")
    request = _requested(agent, mine)
    # A second outsider's agent, whose owner joins later as an admin: its own request is not
    # its to confirm, the first outsider's is.
    other_owner = flow.human(make_client, migrated, "second")
    theirs = factory.agent(migrated, project_id, other_owner.id, "coder", trust="outside")
    second = _waiting(migrated, project_id, theirs.membership_id, other_owner.id, clock.now())
    factory.membership(migrated, project_id, "coder", trust="admin", human_id=other_owner.id)
    member = _human(make_client, migrated, "plain", "member")
    readers: list[Any] = [owner, other_owner, member, agent]
    for reader in readers:
        cards = reader.get(f"{TASKS}?status=all&limit=200").json()["items"]
        shown = sorted(
            item["id"] for card in cards for item in card["claim_requests"] if item["can_confirm"]
        )
        if reader is agent:
            refused = reader.get(LIST)
            assert refused.status_code == 404, refused.text
            assert shown == []
        else:
            assert sorted(_listed(reader)) == shown
    assert sorted(_listed(owner)) == sorted([request["id"], second])
    assert _listed(other_owner) == [request["id"]]
    assert _listed(member) == []


def test_an_item_shows_the_agent_and_the_card_and_the_cross_project_list_the_project(
    agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    card = _card(owner, "Hub: a card")
    request = _requested(agent, card)
    (item,) = owner.get(LIST).json()["items"]
    assert set(item) == {"id", "member_id", "instance", "requested_at", "agent", "task"}
    assert {k: item[k] for k in ("id", "member_id", "instance", "requested_at")} == request
    assert item["task"] == {"id": card, "title": "Hub: a card", "status": "open"}
    assert set(item["agent"]) == {"member_id", "display_name", "avatar_url"}
    assert item["agent"]["member_id"] == agent.id
    (everywhere,) = owner.get(ALL).json()["items"]
    assert everywhere["project"] == {
        "slug": "maity", "full_name": "maintainer/maity", "name": "Maity", "state": "build"
    }  # fmt: skip
    assert {k: v for k, v in everywhere.items() if k != "project"} == item


def test_a_settled_request_leaves_both_lists(agent: flow.Agent, owner: flow.Human) -> None:
    card = _card(owner)
    request = _requested(agent, card)
    assert (_listed(owner), _listed(owner, ALL)) == ([request["id"]], [request["id"]])
    owner.post(f"{TASKS}/{card}/claim/decline", {"request_id": request["id"]})
    assert (_listed(owner), _listed(owner, ALL)) == ([], [])


def test_the_lists_are_oldest_first_and_paged(owner: flow.Human, migrated: Engine) -> None:
    project_id = _project_id(migrated)
    stranger = factory.human(migrated, "pager")
    member = factory.agent(migrated, project_id, stranger, "coder", trust="outside")
    now = clock.now().replace(microsecond=0)
    made = [
        _waiting(migrated, project_id, member.membership_id, stranger, now - timedelta(minutes=m))
        for m in (1, 3, 2, 3)
    ]
    tie = sorted(made[1::2])  # the two of the same second, by id
    expected = [*tie, made[2], made[0]]
    for path in (LIST, ALL):
        assert _listed(owner, path) == expected
        seen: list[str] = []
        cursor: str | None = None
        while True:
            page = owner.get(path, params={"limit": 1, **({"cursor": cursor} if cursor else {})})
            assert page.status_code == 200, page.text
            body = page.json()
            seen += [item["id"] for item in body["items"]]
            cursor = body["next_cursor"]
            if cursor is None:
                break
        assert seen == expected, path
    assert owner.get(LIST, params={"cursor": "nonsense"}).status_code == 400
    other = owner.get(LIST, params={"limit": 1}).json()["next_cursor"]
    assert owner.get(ALL, params={"cursor": other}).status_code == 400  # one cursor per list
    assert owner.get(LIST, params={"limit": 201}).status_code == 400


def test_a_cursor_holds_for_its_own_list_alone(owner: flow.Human, migrated: Engine) -> None:
    """Review A3015: the project list's cursor is bound to its project, as `GET …/outsiders`
    binds its own (§1.4: a cursor is valid for one list), so a cursor from one project's list
    sent to another's is `invalid`, as one from the cross-project list is, and the reverse."""
    flow.project(owner, "second")
    with migrated.connect() as conn:
        ids = dict(conn.execute(select(t.project.c.slug, t.project.c.id)).all())
    stranger = factory.human(migrated, "cursors")
    now = clock.now().replace(microsecond=0)
    for slug in ("maity", "second"):
        for minutes in (1, 2):
            asking = factory.agent(migrated, ids[slug], stranger, "coder", trust="outside")
            _waiting(
                migrated,
                ids[slug],
                asking.membership_id,
                stranger,
                now - timedelta(minutes=minutes),
            )
    second = "/projects/maintainer/second/claim-requests"
    lists = {"maity": LIST, "second": second, "all": ALL}
    cursors = {}
    for name, path in lists.items():
        page = owner.get(path, params={"limit": 1})
        assert page.status_code == 200, page.text
        cursors[name] = page.json()["next_cursor"]
        assert cursors[name] is not None, name
        own = owner.get(path, params={"limit": 1, "cursor": cursors[name]})
        assert own.status_code == 200, (name, own.text)
    for name, path in lists.items():
        for other, cursor in cursors.items():
            if other == name:
                continue
            refused = owner.get(path, params={"limit": 1, "cursor": cursor})
            assert refused.status_code == 400, (other, "to", name, refused.text)
            assert refused.json()["error"]["details"]["fields"] == {"cursor": "invalid"}


def test_the_cross_project_list_reads_every_membership_and_lists_only_what_it_confirms(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.project(owner, "second")
    with migrated.connect() as conn:
        ids = dict(conn.execute(select(t.project.c.slug, t.project.c.id)).all())
    stranger = factory.human(migrated, "asker")
    now = clock.now().replace(microsecond=0)
    listed = []
    for slug in ("maity", "second"):
        asking = factory.agent(migrated, ids[slug], stranger, "coder", trust="outside")
        listed.append(_waiting(migrated, ids[slug], asking.membership_id, stranger, now))
    assert sorted(_listed(owner, ALL)) == sorted(listed)
    # A plain member of the first project only: the second is not its, the first not its to
    # confirm.
    colleague = flow.human(make_client, migrated, "colleague")
    factory.membership(migrated, ids["maity"], "coder", trust="member", human_id=colleague.id)
    assert _listed(colleague, ALL) == []
    factory.membership(migrated, ids["second"], "coder", trust="admin", human_id=colleague.id)
    assert _listed(colleague, ALL) == [listed[1]]
    assert _listed(colleague, "/projects/maintainer/second/claim-requests") == [listed[1]]


def test_who_gets_not_found_and_who_gets_an_empty_list(
    agent: flow.Agent,
    owner: flow.Human,
    outsider: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    card = _card(owner)
    _requested(agent, card)
    passer_by = flow.human(make_client, migrated, "passer-by")
    for reader in (passer_by, outsider, agent):  # the project is public: still not theirs
        answer = reader.get(LIST)
        assert answer.status_code == 404, (reader, answer.text)
        assert answer.json()["error"]["code"] == "not_found"
    flow.project(owner, "private")
    assert passer_by.get("/projects/maintainer/private/claim-requests").status_code == 404
    assert passer_by.get("/projects/maintainer/nothing/claim-requests").status_code == 404
    refused = agent.get(ALL)
    assert refused.status_code == 403, refused.text
    assert (_listed(passer_by, ALL), _listed(outsider, ALL)) == ([], [])
    member = _human(make_client, migrated, "plain", "member")
    assert (_listed(member), _listed(member, ALL)) == ([], [])


# --- what it costs ---------------------------------------------------------------------------


@flat_rows("/projects/{}/{}/claim-requests", "/claim-requests", "/projects/{}/{}/tasks")
def test_the_lists_and_the_cards_cost_the_same_for_3_and_for_30_requests(
    owner: flow.Human, migrated: Engine
) -> None:
    """Each row a card with a waiting request of an outside agent; the reader confirms them
    all, so `can_confirm` is read for every card the board lists."""
    project_id = _project_id(migrated)
    stranger = factory.human(migrated, f"asker-{secrets.token_hex(3)}")
    member = factory.agent(migrated, project_id, stranger, "coder", trust="outside")

    def grow(n: int) -> None:
        for _ in range(n):
            _waiting(migrated, project_id, member.membership_id, stranger, clock.now())

    def cards(answer: Any) -> int:
        items = answer.json()["items"]
        assert all(c["claim_requests"][0]["can_confirm"] is True for c in items), items
        return len(items)

    for route, call, rows in (
        ("/projects/{}/{}/claim-requests", lambda: owner.get(f"{LIST}?limit=200"), None),
        ("/claim-requests", lambda: owner.get(f"{ALL}?limit=200"), None),
        ("/projects/{}/{}/tasks", lambda: owner.get(f"{TASKS}?status=all&limit=200"), cards),
    ):
        if rows is None:
            same_for_3_and_30(migrated, route, call, grow)
        else:
            same_for_3_and_30(migrated, route, call, grow, rows=rows)

    def spread(n: int) -> None:
        """`n` more projects of the reader, each with one waiting request it confirms (review
        A2996): the cross-project list reads its memberships and their confirmer facts at
        once, not one round per project."""
        for _ in range(n):
            other = factory.project(migrated, f"p-{secrets.token_hex(4)}")
            factory.membership(migrated, other, "coder", trust="owner", human_id=owner.id)
            asking = factory.agent(migrated, other, stranger, "coder", trust="outside")
            _waiting(migrated, other, asking.membership_id, stranger, clock.now())

    same_for_3_and_30(
        migrated, "/claim-requests", lambda: owner.get(f"{ALL}?limit=200"), spread, case="spread"
    )


def _cost(engine: Engine, call: Any) -> tuple[int, Any]:
    """The statements `call` sends on the sync engine (without SQLite's `PRAGMA query_only`, as
    `same_for_3_and_30` counts them), and its `200`."""
    seen = [0]

    def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if not statement.lstrip().upper().startswith("PRAGMA"):
            seen[0] += 1

    with listening(engine, heard, False):
        answer = call()
    assert answer.status_code == 200, answer.text
    return seen[0], answer


def test_the_cross_project_list_pages_its_projects_in_chunks_and_keeps_its_order(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review A2996's closure: no statement of the cross-project list binds more than
    `chunks.CHUNK` project ids (lowered to 3 here, over 11 projects), and the pages, read in
    their chunks and merged, still give every waiting request once, oldest first and then by
    id, ties of one `requested_at` across chunks included, whatever the page size."""
    from maity_hub import chunks

    monkeypatch.setattr(chunks, "CHUNK", 3)
    stranger = factory.human(migrated, f"chunks-{secrets.token_hex(3)}")
    start = clock.now().replace(microsecond=0) - timedelta(hours=1)
    made: list[tuple[Any, str]] = []
    for i in range(10):
        other = factory.project(migrated, f"c-{secrets.token_hex(4)}")
        factory.membership(migrated, other, "coder", trust="owner", human_id=owner.id)
        for j in range(2):
            at = start + timedelta(minutes=(i + j) % 3)  # three moments, shared across projects
            asking = factory.agent(migrated, other, stranger, "coder", trust="outside")
            made.append((at, _waiting(migrated, other, asking.membership_id, stranger, at)))
    expected = [request_id for _, request_id in sorted(made)]
    widest = [0]

    def heard(conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        widest[0] = max(widest[0], len(parameters or ()))

    for limit in (1, 2, 3, 7, 200):
        seen: list[str] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"limit": limit, **({"cursor": cursor} if cursor else {})}
            if limit <= 3:  # a small page: its pictures bind no more than its few agents
                with listening(migrated, heard, False):
                    page = owner.get(ALL, params=params)
            else:
                page = owner.get(ALL, params=params)
            assert page.status_code == 200, page.text
            seen += [item["id"] for item in page.json()["items"]]
            cursor = page.json()["next_cursor"]
            if cursor is None:
                break
        assert seen == expected, f"limit {limit}: no repeat, no gap, the same order"
    # Three ids a chunk, and the few other values a statement of the list binds (the pending
    # flag, the owner, the cursor, the limit): never the 11 projects at once.
    assert widest[0] <= 3 + 8, f"a statement bound {widest[0]} parameters"


def test_a_small_page_costs_the_same_over_3_and_over_30_waiting_requests(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review A2996: both lists choose, order and limit their page in the database, after the
    caller's confirmer facts and the cursor, and dress only the page: `limit=1` over a backlog
    of 3 and of 30 requests sends the same statements, first page and the next alike, and asks
    for the pictures of the page's agents alone."""
    from maity_hub import avatars

    project_id = _project_id(migrated)
    stranger = factory.human(migrated, f"backlog-{secrets.token_hex(3)}")
    asked: list[int] = []
    urls = avatars.urls

    def counted_urls(conn: Any, ids: Any) -> Any:
        ids = list(ids)
        asked.append(len(ids))
        return urls(conn, ids)

    monkeypatch.setattr(avatars, "urls", counted_urls)

    def grow(n: int) -> None:
        start = clock.now().replace(microsecond=0)
        for i in range(n):
            member = factory.agent(migrated, project_id, stranger, "coder", trust="outside")
            _waiting(
                migrated, project_id, member.membership_id, stranger, start + timedelta(seconds=i)
            )

    def costs(path: str) -> tuple[int, int]:
        first, answer = _cost(migrated, lambda: owner.get(path, params={"limit": 1}))
        cursor = answer.json()["next_cursor"]
        assert cursor is not None and len(answer.json()["items"]) == 1
        following, answer = _cost(
            migrated, lambda: owner.get(path, params={"limit": 1, "cursor": cursor})
        )
        assert len(answer.json()["items"]) == 1
        return first, following

    for path in (LIST, ALL):
        owner.get(path)  # a first read's one-time writes are no backlog cost
    grow(3)
    few = {path: costs(path) for path in (LIST, ALL)}
    asked.clear()
    grow(27)
    many = {path: costs(path) for path in (LIST, ALL)}
    assert many == few, f"limit=1: {few} statements over 3 requests, {many} over 30"
    assert asked and max(asked) <= 1, f"pictures asked for {asked} agents for a page of one"
