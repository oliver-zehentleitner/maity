"""docs/api.md §5.3: `member_views.presences`, the presence-only pass the sweep, the reconcile,
cover, the jour fixe and the public pages read (`availability.presences_of`), gives every row
the `presence` its member view shows, for the same reads whatever the number of rows
(tsk-qq7nstd8adm9)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import clock, instances, listening
from maity_hub import member_views as mv
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.availability import presences_of
from maity_hub.ids import new_id
from maity_hub.seen import AWAY, ONLINE, SEEN_EVERY
from tests import factory
from tests.statements import count_statements


def _instance(engine: Engine, agent: factory.Agent, instance: str, *, session: bool = True) -> str:
    """Another instance of `agent` in its membership, with a live session of its own."""
    credential_id = new_id("credential")
    _, verifier = credentials.issue(credential_id)
    with engine.begin() as conn:
        conn.execute(
            insert(t.credential).values(
                id=credential_id,
                agent_id=agent.agent_id,
                instance=instance,
                verifier=verifier,
                created_at=clock.now(),
                last_used_at=clock.now(),
            )
        )
        conn.execute(
            insert(t.instance_attachment).values(
                credential_id=credential_id,
                membership_id=agent.membership_id,
                instance=instance,
                attached_at=clock.now(),
            )
        )
        if session:
            session_id = new_id("session")
            conn.execute(
                insert(t.agent_session).values(
                    id=session_id,
                    credential_id=credential_id,
                    harness="Claude Code",
                    model="m",
                    started_at=clock.now(),
                    last_seen_at=clock.now(),
                    live=True,
                )
            )
            conn.execute(
                insert(t.agent_session_project).values(
                    session_id=session_id,
                    membership_id=agent.membership_id,
                    acknowledged_seq=0,
                )
            )
    return credential_id


def _used(engine: Engine, credential_id: str, ago: timedelta) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == credential_id)
            .values(last_used_at=clock.now() - ago)
        )


def _pause_membership(engine: Engine, membership_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == membership_id)
            .values(paused_since=clock.now(), paused_reason="held", paused_by="someone")
        )


def _pause_instance(engine: Engine, credential_id: str) -> None:
    a = t.instance_attachment
    with engine.begin() as conn:
        conn.execute(
            update(a)
            .where(a.c.credential_id == credential_id)
            .values(paused_since=clock.now(), paused_reason="held", paused_by="someone")
        )


def _bridge(engine: Engine, project_id: str, served: int, carrier: int, by: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(t.bridge).values(
                id=new_id("bridge"),
                project_id=project_id,
                served=served,
                bridge=carrier,
                purpose="git",
                cross_owner=False,
                created_by=by,
                created_at=clock.now(),
            )
        )


def _rows(conn: Connection, project_id: str) -> list[Any]:
    return list(
        conn.execute(
            select(t.membership)
            .where(t.membership.c.project_id == project_id)
            .order_by(t.membership.c.id)
        ).all()
    )


def _from_views(conn: Connection, rows: list[Any]) -> dict[int, str]:
    """The presences as `availability.presences_of` read them before: from the member views."""
    return {r.id: v["presence"] for r, v in zip(rows, mv.member_views(conn, rows), strict=True)}


def _cases(engine: Engine) -> tuple[str, dict[str, int]]:
    """A project with one member for each way to the presence; the name of each case -> its
    membership id."""
    project_id = factory.project(engine)
    elsewhere = factory.project(engine)
    owner = factory.human(engine)
    case: dict[str, int] = {}

    human = factory.human(engine)
    case["human"] = factory.membership(engine, project_id, human_id=human)
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == case["human"])
            .values(last_seen_at=clock.now())
        )
    case["human never seen"] = factory.membership(
        engine, project_id, human_id=factory.human(engine)
    )

    online = factory.agent(engine, project_id, owner, instance="on01")
    _used(engine, online.credential_id, timedelta(0))
    case["online"] = online.membership_id
    away = factory.agent(engine, project_id, owner, instance="aw01")
    _used(engine, away.credential_id, timedelta(minutes=30))
    case["away"] = away.membership_id
    listens = factory.agent(engine, project_id, owner, instance="ls01")
    case["listening"] = listens.membership_id
    case["offline"] = factory.agent(engine, project_id, owner, with_session=False).membership_id

    held = factory.agent(engine, project_id, owner)
    _used(engine, held.credential_id, timedelta(0))
    _pause_membership(engine, held.membership_id)
    case["paused membership"] = held.membership_id

    one_paused = factory.agent(engine, project_id, owner)
    _used(engine, one_paused.credential_id, timedelta(0))
    _pause_instance(engine, one_paused.credential_id)
    case["its one instance paused"] = one_paused.membership_id

    both = factory.agent(engine, project_id, owner, instance="bo01")
    _used(engine, both.credential_id, timedelta(0))
    _pause_instance(engine, both.credential_id)
    _pause_instance(engine, _instance(engine, both, "bo02"))
    case["every instance paused"] = both.membership_id

    mixed = factory.agent(engine, project_id, owner, instance="mx01")
    _used(engine, mixed.credential_id, timedelta(minutes=30))
    _pause_instance(engine, _instance(engine, mixed, "mx02"))
    case["one of two instances paused"] = mixed.membership_id

    profile = factory.agent(engine, elsewhere, owner)  # its instance is in the other project
    case["no instance"] = factory.membership(engine, project_id, agent_id=profile.agent_id)

    revoked = factory.agent(engine, project_id, owner)
    detached = factory.agent(engine, project_id, owner)
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == revoked.credential_id)
            .values(revoked_at=clock.now())
        )
        conn.execute(
            update(t.instance_attachment)
            .where(t.instance_attachment.c.credential_id == detached.credential_id)
            .values(detached_at=clock.now(), detached_reason="removed")
        )
    case["instance revoked"] = revoked.membership_id
    case["instance detached"] = detached.membership_id
    paused_then_revoked = factory.agent(engine, project_id, owner)
    _pause_instance(engine, paused_then_revoked.credential_id)
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == paused_then_revoked.credential_id)
            .values(revoked_at=clock.now())
        )
    case["paused instance, removed"] = paused_then_revoked.membership_id

    isolated = factory.agent(engine, project_id, owner)
    _used(engine, isolated.credential_id, timedelta(0))
    with engine.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == isolated.membership_id)
            .values(isolated_since=clock.now(), isolated_reason="why", isolated_by="someone")
        )
    case["isolated"] = isolated.membership_id

    suspended = factory.human(engine)
    with engine.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == suspended).values(suspended_at=clock.now())
        )
    case["suspended human"] = factory.membership(engine, project_id, human_id=suspended)
    theirs = factory.agent(engine, project_id, suspended)
    _used(engine, theirs.credential_id, timedelta(0))
    case["suspended owner's agent"] = theirs.membership_id

    # The order of §5.3 decides between instances: one away beats one offline.
    ranked = factory.agent(engine, project_id, owner, instance="rk01")
    _used(engine, ranked.credential_id, timedelta(minutes=30))
    _instance(engine, ranked, "rk02", session=False)
    case["one instance away, one offline"] = ranked.membership_id

    # Bridges (§2.3): each served agent has no session of its own.
    def bridged(
        name: str,
        spoil: Any = None,
        *,
        carrier_owner: str = owner,
        carrier_session: bool = True,
        served_paused: bool = False,
    ) -> None:
        served = factory.agent(engine, project_id, owner, with_session=False)
        if served_paused:
            _pause_instance(engine, served.credential_id)
        carrier = factory.agent(
            engine, project_id, carrier_owner, instance="brg1", with_session=carrier_session
        )
        _used(engine, carrier.credential_id, timedelta(0))
        if spoil is not None:
            spoil(carrier)
        _bridge(engine, project_id, served.membership_id, carrier.membership_id, owner)
        case[name] = served.membership_id
        case[f"{name}: its bridge"] = carrier.membership_id

    bridged("bridged")
    bridged("bridged, bridge paused", lambda c: _pause_membership(engine, c.membership_id))
    bridged("bridged, bridge's instance paused", lambda c: _pause_instance(engine, c.credential_id))

    def isolate(c: factory.Agent) -> None:
        with engine.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == c.membership_id)
                .values(isolated_since=clock.now())
            )

    bridged("bridged, bridge isolated", isolate)
    bridged("bridged, bridge suspended", carrier_owner=suspended)
    # Its own instance paused ranks below the offline bridge, which decides (§5.3, §2.3).
    bridged("own instance paused, bridge offline", carrier_session=False, served_paused=True)
    # An isolated bridge carries nothing, not even its "offline": the paused one stays paused.
    bridged("own instance paused, bridge isolated", isolate, served_paused=True)
    away_served = factory.agent(engine, project_id, owner, with_session=False, instance="as01")
    away_bridge = factory.agent(engine, project_id, owner, instance="ab01")
    _used(engine, away_bridge.credential_id, timedelta(minutes=30))
    _bridge(engine, project_id, away_served.membership_id, away_bridge.membership_id, owner)
    case["bridged, bridge away"] = away_served.membership_id
    return project_id, case


EXPECTED = {
    "human": "online",
    "human never seen": "offline",
    "online": "online",
    "away": "away",
    "listening": "online",
    "offline": "offline",
    "paused membership": "paused",
    "its one instance paused": "paused",
    "every instance paused": "paused",
    "one of two instances paused": "away",
    "no instance": "offline",
    "instance revoked": "offline",
    "instance detached": "offline",
    "paused instance, removed": "offline",
    "isolated": "offline",
    "suspended human": "paused",
    "suspended owner's agent": "paused",
    "bridged": "online",
    "bridged, bridge paused": "offline",
    "bridged, bridge's instance paused": "offline",
    "bridged, bridge isolated": "offline",
    "bridged, bridge away": "away",
    "bridged, bridge suspended": "offline",
    "bridged, bridge suspended: its bridge": "paused",
    "one instance away, one offline": "away",
    "own instance paused, bridge offline": "offline",
    "own instance paused, bridge isolated": "paused",
}


@pytest.fixture
def cases(migrated: Engine) -> tuple[str, dict[str, int]]:
    return _cases(migrated)


def _listen(engine: Engine, membership_id: int) -> tuple[str, str]:
    with engine.connect() as conn:
        session_id = conn.execute(
            select(t.agent_session_project.c.session_id).where(
                t.agent_session_project.c.membership_id == membership_id
            )
        ).scalar_one()
    return session_id, listening.opened(session_id)


def test_presences_are_those_of_the_member_views(
    migrated: Engine, cases: tuple[str, dict[str, int]]
) -> None:
    project_id, case = cases
    key, wait = _listen(migrated, case["listening"])
    try:
        with migrated.connect() as conn:
            rows = _rows(conn, project_id)
            shown = _from_views(conn, rows)
            found = mv.presences(conn, rows)
            assert presences_of(conn, rows) == found
    finally:
        listening.closed(key, wait)
    assert found == shown
    named = {name: found[membership_id] for name, membership_id in case.items()}
    assert {name: named[name] for name in EXPECTED} == EXPECTED


def test_each_row_alone_as_in_the_list(migrated: Engine, cases: tuple[str, dict[str, int]]) -> None:
    """One row at a time reads the same: nothing depends on the rows read with it."""
    project_id, _ = cases
    with migrated.connect() as conn:
        for row in _rows(conn, project_id):
            assert mv.presences(conn, [row]) == _from_views(conn, [row]), row.id


def test_the_parity_sees_every_paused_instance_as_paused(
    migrated: Engine, cases: tuple[str, dict[str, int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The negative control of the parity: read `[]` (every instance paused) as no team, and
    the membership whose instances are all paused shows another presence than its view."""
    project_id, case = cases
    monkeypatch.setattr(
        mv, "_team", lambda unpaused, membership_id: unpaused.get(membership_id, [])
    )
    with migrated.connect() as conn:
        rows = _rows(conn, project_id)
        shown = _from_views(conn, rows)
        found = mv.presences(conn, rows)
    differ = {name for name, i in case.items() if found[i] != shown[i]}
    assert "every instance paused" in differ
    assert "its one instance paused" in differ
    assert "one of two instances paused" not in differ
    assert "no instance" not in differ


def test_a_missing_team_is_no_team_and_an_empty_one_every_instance_paused(
    migrated: Engine, cases: tuple[str, dict[str, int]]
) -> None:
    """`unpaused_presences` leaves out a membership without an instance (none ever, or every
    one revoked or detached) and gives `[]` for one whose every instance is paused; the views
    show none for the first and "paused" for each instance of the second (§5.3, §6.17)."""
    project_id, case = cases
    assert mv._team({}, 1) == []
    assert mv._team({1: []}, 1) == ["paused"]
    assert mv._team({1: ["away"]}, 1) == ["away"]
    with migrated.connect() as conn:
        rows = _rows(conn, project_id)
        unpaused = instances.unpaused_presences(conn, [r.id for r in rows])
        handles = dict(conn.execute(select(t.agent_profile.c.id, t.agent_profile.c.handle)).all())
        views = instances.views(conn, rows, handles)
    for name in (
        "no instance",
        "instance revoked",
        "instance detached",
        "paused instance, removed",
    ):
        assert case[name] not in unpaused, name
        assert views[case[name]] == [], name
    for name in ("every instance paused", "its one instance paused"):
        assert unpaused[case[name]] == [], name
        assert {i["presence"] for i in views[case[name]]} == {"paused"}, name
    assert unpaused[case["one of two instances paused"]] == ["away"]
    assert sorted(i["presence"] for i in views[case["one of two instances paused"]]) == [
        "away",
        "paused",
    ]


@pytest.mark.parametrize(
    ("order", "changed"),
    [
        (("online", "offline", "away", "paused"), "one instance away, one offline"),
        (("online", "away", "paused", "offline"), "own instance paused, bridge offline"),
    ],
)
def test_the_cases_pin_the_order_of_presences(
    migrated: Engine,
    cases: tuple[str, dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
    order: tuple[str, ...],
    changed: str,
) -> None:
    """Another `PRESENCE_ORDER` shows another presence for a case of `EXPECTED`: the parity
    test would fail on a changed ranking, while both readers still agree (one ladder)."""
    project_id, case = cases
    monkeypatch.setattr(mv, "PRESENCE_ORDER", order)
    with migrated.connect() as conn:
        rows = _rows(conn, project_id)
        found = mv.presences(conn, rows)
        assert found == _from_views(conn, rows)
    assert found[case[changed]] != EXPECTED[changed]


def test_one_reading_of_the_clock_per_call(
    migrated: Engine, cases: tuple[str, dict[str, int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every presence of a call, a member's, an instance's and a bridge's, is taken at the same
    `now`, in `presences` as in `member_views`; `presences` reads the clock once."""
    project_id, _ = cases
    reads: list[datetime] = []
    real = clock.now

    def now() -> datetime:
        reads.append(real())
        return reads[-1]

    nows: list[Any] = []
    member_presence, instance_presence = mv.presence, instances.presence

    def member(*args: Any, now: Any = None) -> str:
        nows.append(now)
        return member_presence(*args, now=now)

    def instance(*args: Any, now: Any = None) -> str:
        nows.append(now)
        return instance_presence(*args, now=now)

    monkeypatch.setattr(clock, "now", now)
    monkeypatch.setattr(mv, "presence", member)
    monkeypatch.setattr(instances, "presence", instance)
    with migrated.connect() as conn:
        rows = _rows(conn, project_id)
        mv.presences(conn, rows)
        assert len(reads) == 1
        assert nows and set(nows) == {reads[0]}
        nows.clear()
        mv.member_views(conn, rows)
    assert None not in nows
    assert len(set(nows)) == 1


def _across_the_cutoff(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, cutoff: timedelta
) -> dict[tuple[str, timedelta], tuple[str, str]]:
    """A human membership and an agent instance whose latest call (`seen.latest_call`) is
    exactly `cutoff` before one pinned `now`, and one microsecond more: per (kind, past the
    cutoff) the presence `presences` gives and the one `member_views` shows, both at that
    `now`."""
    project_id = factory.project(engine)
    owner = factory.human(engine)
    now = clock.now()
    ids: dict[tuple[str, timedelta], int] = {}
    for past in (timedelta(0), timedelta(microseconds=1)):
        ago = SEEN_EVERY + cutoff + past
        human = factory.membership(engine, project_id, human_id=factory.human(engine))
        with engine.begin() as conn:
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == human)
                .values(last_seen_at=now - ago)
            )
        ids[("human", past)] = human
        agent = factory.agent(engine, project_id, owner)
        with engine.begin() as conn:
            conn.execute(
                update(t.credential)
                .where(t.credential.c.id == agent.credential_id)
                .values(last_used_at=now - ago)
            )
        ids[("instance", past)] = agent.membership_id
    monkeypatch.setattr(clock, "now", lambda: now)
    with engine.connect() as conn:
        rows = _rows(conn, project_id)
        found = mv.presences(conn, rows)
        assert mv.presences(conn, rows, now=now) == found
        shown = _from_views(conn, rows)
    return {key: (found[i], shown[i]) for key, i in ids.items()}


def test_the_online_cutoff_is_inclusive_and_shared(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At one pinned `now`, a latest call exactly `ONLINE` ago is online and one microsecond
    earlier away, for a human membership and for an agent instance (`instances.presence`),
    in `presences` and in `member_views` alike (§5.3, `seen.presence_by_age`)."""
    found = _across_the_cutoff(migrated, monkeypatch, ONLINE)
    for kind in ("human", "instance"):
        assert found[(kind, timedelta(0))] == ("online", "online"), kind
        assert found[(kind, timedelta(microseconds=1))] == ("away", "away"), kind


def test_the_away_cutoff_is_inclusive_and_shared(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At one pinned `now`, a latest call exactly `AWAY` ago is away and one microsecond
    earlier offline, for a human membership and for an agent instance, in `presences` and in
    `member_views` alike."""
    found = _across_the_cutoff(migrated, monkeypatch, AWAY)
    for kind in ("human", "instance"):
        assert found[(kind, timedelta(0))] == ("away", "away"), kind
        assert found[(kind, timedelta(microseconds=1))] == ("offline", "offline"), kind


def test_the_same_statements_for_3_and_30_rows(migrated: Engine) -> None:
    """With bridges among the rows, and more of them with more rows, so that the bridges'
    pass (`carry`) is counted as well."""
    project_id = factory.project(migrated)
    owner = factory.human(migrated)

    def grow(n: int) -> None:
        for i in range(n):
            if i % 3 == 0:
                factory.membership(migrated, project_id, human_id=factory.human(migrated))
            elif i % 3 == 1:
                factory.agent(migrated, project_id, owner)
            else:  # a served agent and its bridge: two rows
                served = factory.agent(migrated, project_id, owner, with_session=False)
                carrier = factory.agent(migrated, project_id, owner, instance="brg1")
                _bridge(migrated, project_id, served.membership_id, carrier.membership_id, owner)

    def counted() -> tuple[int, int]:
        with migrated.connect() as conn:
            rows = _rows(conn, project_id)
            return count_statements(migrated, lambda: mv.presences(conn, rows)), len(rows)

    grow(3)
    small, few = counted()
    grow(27)
    large, many = counted()
    assert (few, many) == (4, 40)
    assert small == large, f"{small} statements for {few} rows, {large} for {many}"
    with migrated.connect() as conn:
        rows = _rows(conn, project_id)
        views = count_statements(migrated, lambda: mv.member_views(conn, rows))
    assert large < views
