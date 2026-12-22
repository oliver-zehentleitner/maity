"""docs/api.md §17.5 "An agent with trust `outside`", §16.9 "Recently": such an agent reads
exactly the ticker items the project's page shows, in the page's form, on every route
(`GET …/ticker`, `GET …/events`, `GET …/events/{seq}`, a wait, the resume packet); its filters
judge that form alone; nothing is for it and nothing wakes it, an item stored before with its
token and a waking reason included; a bridge reading for it reads none (tsk-a8cv7rms9nxe, the
review round of PR 2278 and the lead's rulings of 2026-11-30)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import Engine, func, select

from maity_hub import cards, clock, events, not_listening, public_snapshot
from maity_hub import tables as t
from maity_hub.principals import principal_id
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_bridge_calls import Calls
from tests.test_outside_agent_reads import Team, _gone, _seen_public, _ticker_seqs
from tests.test_outside_agent_reads import labels as labels  # noqa: F401  (fixtures)
from tests.test_outside_agent_reads import team as team  # noqa: F401
from tests.test_outsider_join import P, _row
from tests.test_outsider_join import make_client as make_client  # noqa: F401
from tests.test_outsider_join import on as on  # noqa: F401
from tests.test_outsider_join import outsider as outsider  # noqa: F401
from tests.test_outsider_join import owner as owner  # noqa: F401

# The keys of an event an agent with trust `outside` is served for a ticker item: no `wakes`.
EVENT_KEYS = {
    "seq", "kind", "at", "actor", "subject", "audience", "payload", "redacted", "conversation_id",
}  # fmt: skip
PAYLOAD_KEYS = {"type", "text", "url", "merge"}


def _stored(
    engine: Engine,
    project_id: str,
    payload: dict[str, Any],
    *,
    audience: list[str] | None = None,
    wakes: dict[str, list[str]] | None = None,
    days: int = 0,
) -> int:
    """A ticker event as an earlier hub stored it, straight in the table."""
    with engine.begin() as conn:
        seq = conn.execute(
            t.event.insert()
            .values(
                project_id=project_id,
                kind="ticker",
                at=clock.now() - timedelta(days=days),
                audience=audience or ["all"],
                wakes=wakes,
                payload={"text": "", "url": None, "held": [], "reasons": [], **payload},
                redacted=False,
            )
            .returning(t.event.c.seq)
        ).scalar_one()
    return int(seq)


def _merge(title: str, **more: Any) -> dict[str, Any]:
    return {
        "type": "merge",
        "text": f'#1 "{title}" by octocat — merged into main; touches web/',
        "url": "https://github.com/o/r/pull/1",
        "merge": {"pr": 1, "title": title, "author": "octocat", "public": True},
        "paths": ["secret/path.py"],
        "areas": ["web/"],
        "tasks": [],
        **more,
    }


def _legacy(team: Team) -> int:
    """A public merge an earlier hub wrote naming the outside agent: its `member:` token, a
    waking reason as a linked card's holder, and its instance in `wakes`, plus a contract."""
    project_id = _seen_public(team.engine)
    agent = team.agent
    reason = {
        "member_id": agent.id,
        "why": ["card_holder:tsk-1"],
        "wake": True,
        "muted": False,
        "instances": [agent.instance],
    }
    payload = _merge(
        "hub: an old fix",
        contract={"sections": ["17"], "sections_unknown": False},
        reasons=[reason],
    )
    return _stored(
        team.engine,
        project_id,
        payload,
        audience=["all", f"member:{agent.id}"],
        wakes={agent.id: [agent.instance]},
    )


def test_an_old_row_naming_the_agent_is_served_in_the_page_form_on_every_route(
    team: Team,
) -> None:
    """Findings 1, 3 and 4: no `wakes`, no reason, no `for_me`; a merge's public areas kept."""
    seq = _legacy(team)
    view = team.agent.get(f"{P}/events/{seq}").json()
    assert set(view) == EVENT_KEYS, view
    assert set(view["payload"]) == PAYLOAD_KEYS
    assert view["audience"] == ["all"] and view["actor"] is None
    assert view["payload"]["merge"]["areas"] == ["web/"]
    listed = [e for e in team.agent.get(f"{P}/events?after=0").json()["items"] if e["seq"] == seq]
    assert [set(e) for e in listed] == [EVENT_KEYS - {"conversation_id"}]  # as every list's
    [entry] = team.agent.get(f"{P}/ticker").json()["items"]
    assert entry["seq"] == seq and entry["areas"] == ["web/"]
    assert (entry["for_me"], entry["why"], entry["muted"]) == (False, [], False)
    assert entry["contract"] is None and entry["tasks"] == []
    assert entry["detail"] is None and entry["actor"] is None
    packet = team.agent.resume(cursor=0).json()["ticker"]
    assert [i["seq"] for i in packet["items"]] == [seq]
    assert packet["for_me"] == 0 and packet["others"] == 1
    assert packet["items"][0]["for_me"] is False
    # The counter-check: a member reads the stored item in full.
    full = team.member.get(f"{P}/events/{seq}").json()
    assert full["payload"]["paths"] == ["secret/path.py"] and "contract" in full["payload"]


def test_an_old_row_with_a_waking_reason_does_not_wake_the_agent(team: Team) -> None:
    """Finding 3: the wait judges the reader's trust, not the stored token and reason."""
    cursor = team.agent.get(f"{P}/events", params={"after": "latest"}).json()["cursor"]
    seq = _legacy(team)
    waited = team.agent.get(f"{P}/events", params={"after": cursor, "wait": 1})
    assert waited.status_code == 200, waited.text
    assert seq not in [e["seq"] for e in waited.json()["items"]]
    assert seq in _ticker_seqs(team.agent.get(f"{P}/ticker"))  # readable, never woken


def test_the_filters_judge_the_page_form_alone(team: Team) -> None:
    """Finding 2: `area` and `type` over the stored paths and contract would be an oracle."""
    seq = _legacy(team)
    for query in ("area=secret/", "type=contract", "for=me", "area=hub/", "type=deploy"):
        assert _ticker_seqs(team.agent.get(f"{P}/ticker?{query}")) == [], query
    for query in ("area=web/", "type=merge", "area=/"):
        assert _ticker_seqs(team.agent.get(f"{P}/ticker?{query}")) == [seq], query
    # The counter-check: a member's filters still read the stored fields.
    for query in ("area=secret/", "type=contract"):
        assert seq in _ticker_seqs(team.member.get(f"{P}/ticker?{query}")), query


def test_the_agent_reads_the_same_twenty_items_the_page_shows(team: Team) -> None:
    """Finding 6, the lead's ruling: 22 items in the 7 days, the agent gets the page's 20;
    one older than 7 days and a private merge never."""
    project_id = _seen_public(team.engine)
    old = _stored(team.engine, project_id, _merge("too old"), days=8)
    private = _stored(team.engine, project_id, _merge("private", merge={"public": False}))
    seqs = [_stored(team.engine, project_id, _merge(f"fix {n}")) for n in range(22)]
    page = set(seqs[2:])  # the newest 20, as the page's own snapshot holds them
    with team.engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        snapshot = public_snapshot.ticker(conn, project)
    assert [e["merge"]["title"] for e in snapshot] == [f"fix {n}" for n in range(21, 1, -1)]
    listed = _ticker_seqs(team.agent.get(f"{P}/ticker?limit=100"))
    assert set(listed) == page and len(listed) == 20
    events = {e["seq"] for e in team.agent.get(f"{P}/events?after=0&limit=200").json()["items"]}
    assert events & {old, private, *seqs} == page
    for gone in (old, private, seqs[0], seqs[1]):
        _gone(team.agent.get(f"{P}/events/{gone}"))
    packet = team.agent.resume(cursor=0).json()["ticker"]
    assert {i["seq"] for i in packet["items"]} == page and packet["others"] == 20
    # The counter-check: a member lists all 24.
    assert {old, private, *seqs} <= set(_ticker_seqs(team.member.get(f"{P}/ticker?limit=100")))


def test_a_bridge_reading_for_an_outside_agent_reads_no_ticker_item(
    team: Team, make_client: ClientFactory
) -> None:
    """Finding 5, the lead's ruling: no outside ticker item through a bridge, on `GET …/ticker`
    as on the events routes; the agent itself reads it."""
    project_id = _seen_public(team.engine)
    served = factory.agent(team.engine, project_id, team.owner.id, "coder", trust="outside")
    bridge = factory.agent(team.engine, project_id, team.owner.id, "coder", instance="brg1")
    made = team.owner.post(
        f"{P}/members/{served.agent_id}/bridges", {"bridge": bridge.agent_id, "purpose": "git"}
    )
    assert made.status_code == 201, made.text
    seq = _stored(team.engine, project_id, _merge("hub: bridged"))
    calls = Calls(make_client(), bridge)
    listed = calls.get(f"{P}/ticker", served.agent_id)
    assert listed.status_code == 200, listed.text
    assert seq not in _ticker_seqs(listed)
    events = calls.get(f"{P}/events?after=0", served.agent_id)
    assert events.status_code == 200, events.text
    assert seq not in [e["seq"] for e in events.json()["items"]]
    _gone(calls.get(f"{P}/events/{seq}", served.agent_id))
    # The counter-check: the served agent itself reads it on both routes.
    itself = Calls(make_client(), served)
    assert seq in _ticker_seqs(itself.get(f"{P}/ticker"))
    assert itself.get(f"{P}/events/{seq}").status_code == 200


def test_a_batch_with_a_merge_and_a_ticker_item_wakes_the_outside_agent_by_neither(
    team: Team, make_client: ClientFactory
) -> None:
    """§2.3 and §17.5 in one read: the `task_merged` under `done_authority: reviewer` (the
    outside flag `events.merge_reader_outside` asks, tsk-4bfgr4q6zz3x) and a page-shown ticker
    item stored with a waking reason for the outside agent. The outside agent reads the item and
    is woken by neither, on `read_waking` and in the not-listening check; a member reviewer named
    by the same item is woken by both, so neither rule holds back the other."""
    project_id = _seen_public(team.engine)
    reviewer = flow.agent(make_client, team.owner, role="reviewer")
    with events.transaction(team.engine) as conn:
        cursor = int(conn.execute(select(func.max(t.event.c.seq))).scalar_one())
        events.emit(
            conn,
            project_id,
            "task_merged",
            cards.done_role_tokens("reviewer"),
            {"done_authority": "reviewer", "closed": False},
        )
    reasons = [
        {"member_id": who.id, "why": ["area_owner:/"], "wake": True, "muted": False}
        for who in (team.agent, reviewer)
    ]
    seq = _stored(
        team.engine,
        project_id,
        _merge("hub: both at once", reasons=reasons),
        audience=["all", f"member:{team.agent.id}", f"member:{reviewer.id}"],
    )
    both = {"task_merged", "ticker"}
    readers = [(_row(team.engine, a.id), w) for a, w in ((team.agent, set()), (reviewer, both))]
    with team.engine.connect() as conn:
        for row, woken in readers:
            agent = row.agent_id
            who = principal_id(conn, row.id)
            assert who is not None
            waking, _ = events.read_waking(conn, project_id, row, who, cursor, 50)
            assert {r.kind for r in waking} == woken, (agent, [r.kind for r in waking])
            read, _, _ = events.read(conn, project_id, row, who, cursor, 50)
            assert seq in {r.seq for r in read}, agent  # the item reads either way
            session = SimpleNamespace(acknowledged_seq=cursor)
            credential = SimpleNamespace(dormant_since=None, instance=None, id=None)
            waiting = not_listening.oldest_waiting(conn, session, row, credential)
            assert (waiting.kind if waiting else None) == ("task_merged" if woken else None), agent
