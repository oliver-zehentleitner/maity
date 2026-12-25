"""docs/api.md §17.5 with §7: a ticker decision item reaches exactly the members who may read
its request on the project route, `GET …/requests/{id}` (tsk-k915x41s9c59). One rule,
`inbox.may_read_in_project`, decides the item's readers when it is written
(`ticker.on_request_answered`) and again at every read (`ticker_read.withheld`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, events, inbox, ticker, ticker_read
from maity_hub import tables as t
from maity_hub.ids import new_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import count_statements
from tests.test_bridge_reads import _get, _pair
from tests.test_cover import limit, policy
from tests.test_requests import answer, asked
from tests.test_ticker import enable, listed

PROJECT = "/projects/maintainer/maity"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    enable(owner)
    return owner


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _human_member(
    make_client: ClientFactory, engine: Engine, handle: str, trust: str
) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, _project_id(engine), "coder", trust=trust, human_id=human.id)
    return human


@pytest.fixture
def people(owner: flow.Human, make_client: ClientFactory, migrated: Engine) -> dict[str, Any]:
    """One reader of each kind the rule tells apart: the owner, an admin agent, a proxy, the
    asker, a plain member, a human holder with trust `member`, a covered member and its
    substitute, a guest."""
    return {
        "owner": owner,
        "admin": flow.agent(make_client, owner, role="admin"),
        "proxy": flow.agent(make_client, owner, role="proxy"),
        "asker": flow.agent(make_client, owner),
        "web": flow.agent(make_client, owner),
        "holder": _human_member(make_client, migrated, "holda", "member"),
        "covered": flow.agent(make_client, owner),
        "sub": flow.agent(make_client, owner),
        "guest": _human_member(make_client, migrated, "gwen", "guest"),
    }


def _mid(engine: Engine, principal: str) -> int:
    with engine.connect() as conn:
        found: int = conn.execute(
            select(t.membership.c.id).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal)
            )
        ).scalar_one()
    return found


def _shape(name: str, engine: Engine, p: dict[str, Any]) -> dict[str, Any]:
    """The columns that make a request of the case `name`, on one asked by `asker` to the
    owner: the table of the plan, one row each."""
    if name == "round_team":  # filed from a round of the team's circle (§20.6)
        return {"jour_fixe": {"round_id": _rounds(engine, "team")[0]}}
    since = clock.rfc3339(clock.now())
    covered: dict[str, Any] = {
        "to_kind": "member",
        "to_member": _mid(engine, p["covered"].id),
        "cover": {"for": p["covered"].id, "by": p["sub"].id, "since": since},
    }
    step = {"reason": None, "at": since}
    shapes: dict[str, dict[str, Any]] = {
        "plain": {},
        "on_behalf_of": {"on_behalf_of": _mid(engine, p["web"].id)},
        "hub_filed": {"filed_by": "hub"},
        "to_member": {"to_kind": "member", "to_member": _mid(engine, p["web"].id)},
        "to_role": {"to_kind": "role", "to_role": "role:coder"},
        # Forwarded from the owner to `web`, then on to `holder`: `web` held it earlier.
        "forwarded": {
            "holder_member": _mid(engine, p["holder"].id),
            "forwarding": [
                {"action": "forwarded", "from": p["owner"].id, "to": p["web"].id, **step},
                {"action": "forwarded", "from": p["web"].id, "to": p["holder"].id, **step},
            ],
        },
        "pool": {"holder_pool": True},
        "covered": covered,
        "covered_held": {**covered, "held": [p["covered"].id]},
        "held": {"to_kind": "role", "to_role": "role:coder", "held": [p["web"].id]},
        "to_guest": {"to_kind": "member", "to_member": _mid(engine, p["guest"].id)},
        # To the owner in person: the human it is to reads it on `GET /requests/{id}`, not here.
        "personal": {"personal": True, "to_kind": "human", "to_human": p["owner"].id},
        "personal_hub_notice": {
            "personal": True,
            "to_kind": "human",
            "to_human": p["owner"].id,
            "filed_by": "hub",
        },
    }
    return shapes[name]


def _decided(engine: Engine, p: dict[str, Any], name: str, **extra: Any) -> tuple[str, int]:
    """A request of the case `name` (with `extra` columns over it), answered, and its decision
    item written as an answer writes it: the request's id and the item's seq."""
    request = asked(p["asker"], to="owner")
    stored = {
        "reply_id": None,
        "text": "yes",
        "talk": False,
        "by": p["owner"].id,
        "on_behalf_of": None,
        "at": clock.rfc3339(clock.now()),
        "conversation_id": None,
        "mentions": [],
    }
    shape = {**_shape(name, engine, p), **extra}  # read before the write lock
    with events.transaction(engine) as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request["id"])
            .values(status="answered", answer=stored, answered_at=clock.now(), **shape)
        )
        project = conn.execute(select(t.project)).one()
        row = conn.execute(select(t.request).where(t.request.c.id == request["id"])).one()
        ticker.on_request_answered(conn, project, row, None)
        seq: int = conn.execute(
            select(t.event.c.seq).where(
                t.event.c.kind == "ticker", t.event.c.subject_id == request["id"]
            )
        ).scalar_one()
    return request["id"], seq


def _audience(engine: Engine, seq: int) -> list[str]:
    with engine.connect() as conn:
        found: list[str] = conn.execute(
            select(t.event.c.audience).where(t.event.c.seq == seq)
        ).scalar_one()
    return found


def _reads_request(who: Any, request_id: str) -> bool:
    status: int = who.get(f"{PROJECT}/requests/{request_id}").status_code
    assert status in (200, 403, 404), status
    return status == 200


def _has_item(who: Any, seq: int) -> bool:
    return any(item["seq"] == seq for item in listed(who))


# Who of `people` reads the request, and so the item, per case: the parity test below checks
# the route and the ticker against each other, this table pins what both answer.
READERS = {
    "plain": {"owner", "admin", "proxy", "asker"},
    "on_behalf_of": {"owner", "admin", "proxy", "asker", "web"},
    "hub_filed": {"owner", "admin", "proxy"},  # now follows the route: no asker of a notice
    "to_member": {"owner", "admin", "proxy", "asker", "web"},
    "to_role": {"owner", "admin", "proxy", "asker", "web", "holder", "covered", "sub", "guest"},
    "forwarded": {"owner", "admin", "proxy", "asker", "holder"},  # widened: the holder now
    "pool": {"owner", "admin", "proxy", "asker"},
    "covered": {"owner", "admin", "proxy", "asker", "covered", "sub"},  # widened: the sub
    "covered_held": {"owner", "admin", "proxy", "asker"},
    "held": {"owner", "admin", "proxy", "asker", "holder", "covered", "sub", "guest"},
    "to_guest": {"owner", "admin", "proxy", "asker", "guest"},
    "round_team": {"owner", "admin", "proxy", "asker"},
    "personal": {"asker"},  # now follows the route: only its asker
    "personal_hub_notice": set(),  # now follows the route: nobody on a project route
}


@pytest.mark.parametrize("case", sorted(READERS))
def test_the_decision_item_reaches_exactly_the_readers_of_its_request(
    people: dict[str, Any], migrated: Engine, case: str
) -> None:
    request_id, seq = _decided(migrated, people, case)
    audience = _audience(migrated, seq)
    for name, who in people.items():
        reads = _reads_request(who, request_id)
        assert _has_item(who, seq) == reads, (case, name, "ticker and route agree")
        assert (f"member:{who.id}" in audience) == reads, (case, name, "the stored audience")
    assert {name for name, who in people.items() if _reads_request(who, request_id)} == (
        READERS[case]
    )


# --- the widened cases, through the routes that make them --------------------------------


def _admin_human(make_client: ClientFactory, engine: Engine, handle: str) -> flow.Human:
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, _project_id(engine), "admin", human_id=human.id)
    return human


def _forward(who: Any, request: dict[str, Any], to: str) -> None:
    moved = who.post(f"{PROJECT}/requests/{request['id']}/forward", {"to": to})
    assert moved.status_code == 200, moved.text


def _to_member(owner: flow.Human, who: flow.Human) -> None:
    lowered = owner.patch(f"{PROJECT}/members/{who.id}", {"trust": "member"})
    assert lowered.status_code == 200, lowered.text


def _item_of(who: Any, engine: Engine, request_id: str) -> list[dict[str, Any]]:
    """The decision item of `request_id` as `who` lists it, or none."""
    with engine.connect() as conn:
        seq = conn.execute(
            select(t.event.c.seq).where(
                t.event.c.kind == "ticker", t.event.c.subject_id == request_id
            )
        ).scalar_one()
    return [i for i in listed(who) if i["seq"] == seq]


@pytest.fixture
def now() -> list[datetime]:
    moment = [datetime.now(UTC).replace(microsecond=0)]
    clock.set_source(lambda: moment[0])
    return moment


def test_a_forwarded_holder_reads_the_decision_it_made_and_an_earlier_holder_does_not(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§7: a holder answers a request forwarded to it, also after it lost `requests:answer`;
    it reads the item of its own answer. The one it passed the request on from does not."""
    asker = flow.agent(make_client, owner)
    earlier = _admin_human(make_client, migrated, "ada")
    holder = _admin_human(make_client, migrated, "bea")
    request = asked(asker, options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}])
    _forward(owner, request, earlier.id)
    _forward(earlier, request, holder.id)
    _to_member(owner, earlier)
    _to_member(owner, holder)
    done = answer(holder, request, reply_id="b")
    assert done.status_code == 200, done.text
    [item] = _item_of(holder, migrated, request["id"])
    assert item["detail"] == {"request_title": "Which?", "reply_label": "B"}
    assert _item_of(earlier, migrated, request["id"]) == []
    assert earlier.get(f"{PROJECT}/requests/{request['id']}").status_code == 403
    assert _item_of(owner, migrated, request["id"]) != [], "the original addressee reads it"


def test_a_substitute_reads_the_decision_while_it_covers_and_not_after_the_return(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, now: list[datetime]
) -> None:
    """§6.12: the substitute reads the covered member's request and answers it; it reads the
    item while the request carries its cover, and no longer once the member is back."""
    covered = flow.agent(make_client, owner)
    sub = flow.agent(make_client, owner)
    asker = flow.agent(make_client, owner)
    for agent in (covered, sub, asker):
        agent.resume()
    request = asked(asker, to=covered.id)
    policy(owner, covered.id, on_unavailable="substitute", substitutes=[sub.id], grace_minutes=0)
    limit(covered, now[0] + timedelta(hours=1))
    done = answer(sub, request, text="yes, from the stand-in")
    assert done.status_code == 200, done.text
    [item] = _item_of(sub, migrated, request["id"])
    assert f"member:{sub.id}" in _audience(migrated, item["seq"])
    now[0] += timedelta(minutes=30)
    covered.resume()  # back: the request loses its cover
    assert sub.get(f"{PROJECT}/requests/{request['id']}").status_code == 403
    assert _item_of(sub, migrated, request["id"]) == [], "checked again at the read (§17.5)"
    assert _item_of(covered, migrated, request["id"]) != []


# --- the bridge and the outsider --------------------------------------------------------


def test_a_bridge_reading_for_a_proxy_gets_no_decision_item(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Now follows the route: a bridge calls under no governance scope (§2.3), so it reads no
    request through the proxy's `requests:answer`, and no item of one either."""
    served, bridge = _pair(migrated, owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == served.agent_id)
            .values(role="proxy", role_base="proxy")
        )
    asker = flow.agent(make_client, owner)
    request = asked(asker, to="owner")
    assert answer(owner, request, text="yes").status_code == 200
    client = make_client()
    route = _get(client, bridge, f"{PROJECT}/requests/{request['id']}", served.agent_id)
    assert route.status_code == 403, route.text
    through = _get(client, bridge, f"{PROJECT}/ticker", served.agent_id)
    assert through.status_code == 200, through.text
    assert through.json()["items"] == []
    seq = [i for i in listed(owner) if i["type"] == "decision"][0]["seq"]
    events_read = _get(client, bridge, f"{PROJECT}/events?after={seq - 1}", served.agent_id)
    assert seq not in [e["seq"] for e in events_read.json()["items"]]
    by_seq = _get(client, bridge, f"{PROJECT}/events/{seq}", served.agent_id)
    assert by_seq.status_code == 404, by_seq.text


def test_a_forward_or_a_cover_opens_no_decision_item_to_an_outside_agent(
    people: dict[str, Any], migrated: Engine
) -> None:
    """An agent with trust `outside` reads only the items the project's page shows (§17.5),
    which shows none here: a forward or a cover naming it changes nothing."""
    outsider = people["web"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == outsider.id)
            .values(trust="outside")
        )
    outsider_mid = _mid(migrated, outsider.id)
    for case in ("forwarded", "covered"):
        shape = _shape(case, migrated, people)
        # Held for the outsider when it is decided: the holder, or the substitute.
        values: dict[str, Any] = (
            {"holder_member": outsider_mid}
            if case == "forwarded"
            else {"cover": {**shape["cover"], "by": outsider.id}}
        )
        request_id, seq = _decided(migrated, people, case, **values)
        assert outsider.get(f"{PROJECT}/requests/{request_id}").status_code != 200
        assert f"member:{outsider.id}" not in _audience(migrated, seq)
        assert not any(i["seq"] == seq for i in listed(outsider))


# --- the cost and the adapter -----------------------------------------------------------


def _rounds(engine: Engine, *circles: str) -> list[str]:
    """Rounds of these circles, as a round's row holds its `config` (§20.6, §20.7)."""
    ids = [new_id("jour_fixe") for _ in circles]
    with engine.begin() as conn:
        for round_id, circle in zip(ids, circles, strict=True):
            conn.execute(
                insert(t.jour_fixe_round).values(
                    id=round_id,
                    project_id=_project_id_in(conn),
                    status="reported",
                    trigger="manual",
                    scheduled_for=clock.now(),
                    steps=[],
                    invited=[],
                    absent=[],
                    answers_received=0,
                    posts=[],
                    config={"circle": circle},
                    created_at=clock.now(),
                )
            )
    return ids


def _project_id_in(conn: Any) -> str:
    found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _to_owners_circle(engine: Engine, round_id: str) -> None:
    """The round's `config` as an owner's: an item written before §20.7 kept the decision
    items of such a round out (`ticker.on_request_answered`)."""
    with engine.begin() as conn:
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == round_id)
            .values(config={"circle": "owner"})
        )


def _batch_cost(engine: Engine, seqs: list[int], principal: str) -> tuple[int, frozenset[int]]:
    """The statements `withheld` sends for the decision items `seqs` read by `principal`, and
    the seqs it withholds. `count_statements` counts every statement on the engine but a
    `PRAGMA`; `withheld` sends nothing but its one `SELECT` of the requests."""
    with engine.connect() as conn:
        rows = conn.execute(select(t.event).where(t.event.c.seq.in_(seqs))).all()
        member = conn.execute(
            select(t.membership).where(
                (t.membership.c.agent_id == principal) | (t.membership.c.human_id == principal)
            )
        ).one()
        cost = count_statements(
            engine, lambda: ticker_read.withheld(conn, rows, member), async_engines=False
        )
        hidden = ticker_read.withheld(conn, rows, member)
    return cost, hidden


def test_withheld_reads_a_batch_in_exactly_one_statement_whatever_it_holds(
    people: dict[str, Any], migrated: Engine
) -> None:
    """The requests and the `config` of the rounds they were filed from, in one `SELECT`: a
    batch without a round's request, one round-linked decision, a mixed batch and five round
    decisions from three rounds cost the same."""
    first, second, third = _rounds(migrated, "team", "team", "team")
    plain = [_decided(migrated, people, case)[1] for case in ("forwarded", "covered", "plain")]
    linked = [
        _decided(migrated, people, "plain", jour_fixe={"round_id": round_id})[1]
        for round_id in (first, first, second, third, third)
    ]
    reader = people["admin"].id
    batches = {
        "no round": plain,
        "one round-linked": linked[:1],
        "mixed": [*plain, linked[0]],
        "five from three rounds": linked,
    }
    costs = {name: _batch_cost(migrated, seqs, reader)[0] for name, seqs in batches.items()}
    assert costs == dict.fromkeys(batches, 1)
    assert _batch_cost(migrated, [*plain, *linked], reader)[1] == frozenset()


def test_an_owners_round_opens_no_decision_item_to_requests_answer(
    people: dict[str, Any], migrated: Engine
) -> None:
    """§20.7 at the read: a decision of a round that is the owner's circle reaches its asker and
    its addressee, never a holder of `requests:answer` through the scope; the route agrees, and
    the batch still costs one statement. The writer leaves such a decision out at once
    (tests/test_jour_fixe_circle.py
    `test_the_answer_writes_no_ticker_item_and_the_request_goes_to_one_human_at_most`)."""
    owners, team = _rounds(migrated, "team", "team")
    request_id, seq = _decided(migrated, people, "plain", jour_fixe={"round_id": owners})
    _other, kept = _decided(migrated, people, "plain", jour_fixe={"round_id": team})
    _to_owners_circle(migrated, owners)
    for name in ("admin", "proxy"):
        who = people[name]
        assert not _reads_request(who, request_id), name
        assert not _has_item(who, seq), name
        assert _has_item(who, kept), name
        cost, hidden = _batch_cost(migrated, [seq, kept], who.id)
        assert (cost, hidden) == (1, frozenset({seq})), name
    for name in ("owner", "asker"):  # the addressee and the asker
        assert _reads_request(people[name], request_id), name
        assert _has_item(people[name], seq), name


def test_writing_a_decision_costs_no_statement_per_member(
    people: dict[str, Any], migrated: Engine
) -> None:
    def written() -> int:
        request = asked(people["asker"], to="owner")
        with events.transaction(migrated) as conn:
            conn.execute(
                update(t.request)
                .where(t.request.c.id == request["id"])
                .values(status="answered", answer={"text": "yes", "by": people["owner"].id})
            )
            project = conn.execute(select(t.project)).one()
            row = conn.execute(select(t.request).where(t.request.c.id == request["id"])).one()
            return count_statements(
                migrated,
                lambda: ticker.on_request_answered(conn, project, row, None),
                async_engines=False,
            )

    before = written()
    for n in range(3):
        extra = factory.human(migrated, f"extra{n}")
        factory.membership(migrated, _project_id(migrated), "admin", human_id=extra)
    assert written() == before


def _row(**overrides: Any) -> Any:
    base = {
        "id": 7,
        "agent_id": "agt-x",
        "human_id": None,
        "trust": "member",
        "role": "proxy",
        "role_base": "proxy",
    }
    return SimpleNamespace(**{**base, **overrides})


def test_the_reader_of_a_bridge_holds_no_requests_answer() -> None:
    plain = ticker_read.RequestReader.of_row(_row())
    assert plain.may("requests:answer"), "a proxy relays answers (§2.3)"
    carried = ticker_read.RequestReader.of_row(events.CarriedRow(_row(trust="admin"), ()))
    assert (carried.bridged, carried.trust) == (True, "member")
    assert not carried.may("requests:answer")
    assert carried.may("project:read")


@pytest.mark.parametrize(
    ("trust", "role", "kind"),
    [
        ("owner", "coder", "human"),
        ("admin", "coder", "agent"),
        ("admin", "proxy", "agent"),
        ("member", "proxy", "agent"),
        ("member", "coder", "agent"),
        ("guest", "coder", "human"),
    ],
)
def test_the_reader_of_a_row_may_what_its_membership_may(trust: str, role: str, kind: str) -> None:
    from maity_hub.access import Membership

    row = _row(
        trust=trust,
        role=role,
        role_base=role,
        agent_id="agt-x" if kind == "agent" else None,
        human_id="hum-x" if kind == "human" else None,
    )
    reader = ticker_read.RequestReader.of_row(row)
    membership = Membership(None, row, kind)
    assert (reader.id, reader.principal_id, reader.kind) == (
        membership.id,
        membership.principal_id,
        kind,
    )
    for scope in ("requests:answer", "project:read", "tasks:write"):
        assert reader.may(scope) == membership.may(scope), scope


def test_the_reader_of_a_ticker_member_is_that_member() -> None:
    member = ticker.Member(3, "agt-y", "admin", "coder", "coder", "agent", ())
    reader = ticker_read.RequestReader.of_member(member)
    assert (reader.id, reader.principal_id, reader.trust, reader.kind, reader.bridged) == (
        3,
        "agt-y",
        "admin",
        "agent",
        False,
    )
    request = SimpleNamespace(
        id="req-1",
        personal=False,
        filed_by=None,
        asked_by=1,
        on_behalf_of=None,
        held=None,
        holder_member=None,
        holder_pool=False,
        cover=None,
        to_kind="owner",
        to_member=None,
        to_role=None,
        status="answered",
        proposal=None,
    )
    assert inbox.may_read_in_project(None, request, reader, set())  # type: ignore[arg-type]
