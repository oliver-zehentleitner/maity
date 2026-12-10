"""docs/api.md §6.11 the project overview, §6.14 importing a card from a forge issue."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, events, forge, inbox, probe, ticker
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.board import importing
from maity_hub.config import Settings
from maity_hub.ids import new_id
from maity_hub.routes.requests import _filtered
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.statements import count_answer
from tests.test_probe import READER, REPO, TOKEN, FakeGitHub
from tests.test_tasks import task
from tests.test_ticker_merges import enable, merged, project_id
from tests.test_ticker_merges import github as github  # noqa: F401  (fixture)

REPOSITORY = "https://github.com/oliver-zehentleitner/maity"
ISSUE = f"{REPOSITORY}/issues/41"
# No setup cards (§6.21): the board starts empty, so the counts are the tests' own.
NO_SETUP = {
    "keep_the_why_init": False,
    "keep_the_why_badge": False,
    "keep_the_why_ci": False,
    "keep_the_why_dashboard": False,
    "maity_badge": False,
}
ZWSP = "​"
OVERVIEW = "/projects/maintainer/maity/overview"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, repository={"url": REPOSITORY}, setup=NO_SETUP)
    return human


# --- the overview -----------------------------------------------------------------------------


def test_the_overview_counts_the_board_with_the_boards_window(
    owner: flow.Human, migrated: Engine
) -> None:
    task(owner)
    task(owner, status="proposed")
    old = task(owner)
    owner.patch(f"/projects/maintainer/maity/tasks/{old['id']}", {"status": "cancelled"})
    body = owner.get("/projects/maintainer/maity/overview").json()
    assert body["board"] == {
        "counts": {
            "proposed": 1,
            "open": 1,
            "in_progress": 0,
            "blocked": 0,
            "review": 0,
            "done": 0,
            "cancelled": 1,
        },
        "closed_after": None,
    }
    later = owner.get(
        "/projects/maintainer/maity/overview?closed_after=2999-01-01T00:00:00Z"
    ).json()
    assert later["board"]["counts"]["cancelled"] == 0 and later["board"]["counts"]["open"] == 1
    assert later["board"]["closed_after"] == "2999-01-01T00:00:00Z"
    refused = owner.get("/projects/maintainer/maity/overview?closed_after=2026-01-01T00:00:00")
    assert refused.json()["error"]["details"]["fields"] == {"closed_after": "needs_a_zone"}


@pytest.mark.parametrize(
    "closed_after", ["0001-01-01T00:00:00%2B02:00", "9999-12-31T23:59:59-02:00"]
)
def test_a_closed_after_outside_the_years_1_to_9999_in_utc_is_out_of_range(
    owner: flow.Human, closed_after: str
) -> None:
    """In range as written, outside it once in UTC (§1.1, §6.11): never a 500."""
    refused = owner.get(f"/projects/maintainer/maity/overview?closed_after={closed_after}")
    assert (refused.status_code, refused.json()["error"]["details"]["fields"]) == (
        400,
        {"closed_after": "out_of_range"},
    )


def test_a_stranger_learns_nothing_from_a_query_without_a_zone(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stranger = flow.human(make_client, migrated, "stranger")
    path = "/projects/maintainer/maity/overview?closed_after=2026-01-01T00:00:00"
    assert stranger.get(path).status_code == 404


def test_the_overview_counts_only_requests_the_caller_may_see(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    asker = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner)
    asker.post(
        "/projects/maintainer/maity/requests",
        {"class": "decision", "title": "Which?", "to": "owner", "priority": "high"},
    )
    asker.post(
        "/projects/maintainer/maity/requests",
        {"class": "info", "title": "FYI", "to": other.id},
    )
    mine = owner.get("/projects/maintainer/maity/overview").json()["requests"]
    assert mine["open"] == 2 and mine["to_me"] == 1
    assert mine["by_priority"]["high"] == 1 and mine["oldest_open_at"] is not None
    theirs = other.get("/projects/maintainer/maity/overview").json()["requests"]
    assert (theirs["open"], theirs["to_me"]) == (1, 1)
    none = (
        flow.agent(make_client, owner).get("/projects/maintainer/maity/overview").json()["requests"]
    )
    assert none == {
        "open": 0,
        "to_me": 0,
        "by_priority": {"urgent": 0, "high": 0, "normal": 0, "low": 0},
        "oldest_open_at": None,
    }


def test_a_human_reporter_has_no_instance(owner: flow.Human) -> None:
    card = task(owner)
    assert owner.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {}).status_code == 200
    response = owner.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/report",
        {"summary": "done", "code": False, "pr_status": "none"},
    )
    assert response.status_code == 200, response.text
    [shown] = owner.get("/projects/maintainer/maity/overview").json()["reports"]
    assert shown["reported_by"]["member_id"] == owner.id
    assert shown["reported_by"]["instance"] is None


def test_the_overview_lists_the_latest_reports_newest_first(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    first, second = task(owner, label="feature"), task(owner)
    for card in (first, second):
        agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
        response = agent.post(
            f"/projects/maintainer/maity/tasks/{card['id']}/report",
            {"summary": "done", "code": False, "pr_status": "none"},
        )
        assert response.status_code == 200, response.text
    reports = owner.get("/projects/maintainer/maity/overview").json()["reports"]
    assert [r["task"]["id"] for r in reports] == [second["id"], first["id"]]
    shown = reports[1]
    assert shown["task"] == {
        "id": first["id"],
        "title": "A card",
        "status": "review",
        "kind": "task",
        "label": "feature",
    }
    assert shown["reported_by"]["member_id"] == agent.id
    assert set(shown["reported_by"]) == {
        "member_id",
        "handle",
        "display_name",
        "avatar_url",
        "instance",
    }
    assert shown["reported_by"]["instance"]  # the instance that reported (§6.17)
    assert (shown["code"], shown["pr"], shown["pr_state"], shown["mismatch"]) == (
        False,
        None,
        None,
        None,
    )
    assert len(owner.get("/projects/maintainer/maity/overview?limit=1").json()["reports"]) == 1
    # A removed member keeps its handle and name.
    owner.delete(f"/projects/maintainer/maity/members/{agent.id}")
    again = owner.get("/projects/maintainer/maity/overview").json()["reports"]
    assert again[0]["reported_by"]["handle"] == shown["reported_by"]["handle"]


# --- the ticker's merges beside the reports (tsk-f5fw4f4y3pqj) --------------------------------


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """The operator's forge token for the tests that let the probe observe merges."""
    if "github" in request.fixturenames:
        return replace(
            settings, forge_github_token=TOKEN, forge_instance_namespaces=frozenset({"maintainer"})
        )
    return settings


@pytest.fixture
def merging(make_client: ClientFactory, migrated: Engine, github: FakeGitHub) -> flow.Human:
    """A project on the probe's repository with the ticker switched on (§17.4)."""
    human = flow.human(make_client, migrated)
    flow.project(human, "maity", repository=REPO, setup=NO_SETUP)
    enable(human)
    return human


def _announce(github: FakeGitHub, engine: Engine, number: int) -> None:
    merged(github, number, [{"filename": "hub/a.py", "patch": ""}])
    assert probe.announce_merges(engine, READER, project_id(engine)) == 1


def _report_names(engine: Engine, owner: flow.Human, number: int) -> str:
    """A card whose latest report names pull request `number`, found by the forge."""
    card = task(owner)
    report = {
        "reported_by": owner.id,
        "reported_at": clock.rfc3339(clock.now()),
        "code": True,
        "pr_status": "found",
        "pr": {"number": number, "url": f"https://github.com/acme/maity/pull/{number}"},
    }
    with engine.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card["id"]).values(report=report))
    return str(card["id"])


def test_the_overview_lists_the_merges_no_card_report_names(
    merging: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """One merge the probe observed that no card reports, one a card report names: the first
    is in `merges`, the second only in `reports` (the owner's ruling of 2026-12-09)."""
    _announce(github, migrated, 7)
    card = _report_names(migrated, merging, 8)
    _announce(github, migrated, 8)
    body = merging.get("/projects/maintainer/maity/overview").json()
    assert [r["task"]["id"] for r in body["reports"]] == [card]
    assert body["reports"][0]["pr"]["number"] == 8
    [merge] = body["merges"]
    listed = merging.get("/projects/maintainer/maity/ticker?type=merge").json()["items"]
    assert [i["subject"]["id"] for i in listed] == ["8", "7"]
    assert merge == listed[1]  # the listing's form, as the ticker serves it (§17.9)
    assert merge["subject"] == {"type": "pull_request", "id": "7"}
    assert merge["url"] == "https://github.com/acme/maity/pull/7"


def test_the_merges_are_newest_first_under_the_reports_limit(
    merging: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    for number in (11, 12, 13):
        _announce(github, migrated, number)
    _report_names(migrated, merging, 12)
    merges = merging.get("/projects/maintainer/maity/overview").json()["merges"]
    assert [m["subject"]["id"] for m in merges] == ["13", "11"]
    # The limit counts what is listed, after the reported one is left out.
    one = merging.get("/projects/maintainer/maity/overview?limit=1").json()
    assert [m["subject"]["id"] for m in one["merges"]] == ["13"]
    assert len(one["reports"]) == 1
    # Only the reports listed count: one pushed out of `reports` by the limit leaves its
    # merge in `merges`.
    _report_names(migrated, merging, 98)
    _report_names(migrated, merging, 99)
    shown = merging.get("/projects/maintainer/maity/overview?limit=2").json()
    assert [r["pr"]["number"] for r in shown["reports"]] == [99, 98]
    assert [m["subject"]["id"] for m in shown["merges"]] == ["13", "12"]
    three = merging.get("/projects/maintainer/maity/overview?limit=3").json()
    assert [r["pr"]["number"] for r in three["reports"]] == [99, 98, 12]
    assert [m["subject"]["id"] for m in three["merges"]] == ["13", "11"]


def test_a_reader_who_may_not_read_a_merge_item_does_not_get_it_in_merges(
    merging: flow.Human,
    github: FakeGitHub,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    """Who reads which item is the ticker's rule (§17.5, §8.2): an agent released from
    isolation reads no event of its hidden window (§6.2), so its overview lists no merge
    written then; a member beside it does."""
    member = flow.agent(make_client, merging)
    released = flow.agent(make_client, merging)
    _announce(github, migrated, 21)
    [item] = member.get("/projects/maintainer/maity/ticker").json()["items"]
    window = [{"from_seq": item["seq"], "to_seq": item["seq"]}]
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == released.id)
            .values(isolation_windows=window)
        )
    assert [m["subject"]["id"] for m in member.get(OVERVIEW).json()["merges"]] == ["21"]
    assert released.get("/projects/maintainer/maity/ticker").json()["items"] == []
    answer = released.get(OVERVIEW)
    assert answer.status_code == 200, answer.text
    assert answer.json()["merges"] == []


def test_without_the_ticker_the_merges_are_empty(owner: flow.Human) -> None:
    """The ticker is off by default (§17.11): no merge item, `merges` is there and empty."""
    assert owner.get(OVERVIEW).json()["merges"] == []


def _merge_ids(answer: Any) -> list[str]:
    assert answer.status_code == 200, answer.text
    body = answer.json()
    return [m["subject"]["id"] for m in body.get("merges", body.get("items"))]


def test_a_merge_stays_listed_after_the_ticker_is_switched_off(
    merging: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """§6.11: an item written while the ticker was enabled stays listed after it is switched
    off, as in the listing."""
    _announce(github, migrated, 31)
    off = merging.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": False}}})
    assert off.status_code == 200, off.text
    listed = merging.get("/projects/maintainer/maity/ticker?type=merge")
    assert _merge_ids(merging.get(OVERVIEW)) == _merge_ids(listed) == ["31"]


def test_a_redacted_merge_is_not_in_merges(
    merging: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """A redacted merge item is a tombstone, no merge: `…/ticker?type=merge` does not list it,
    and neither does the overview (§17.5, §8.5)."""
    _announce(github, migrated, 41)
    _announce(github, migrated, 42)
    [newest, _] = merging.get("/projects/maintainer/maity/ticker?type=merge").json()["items"]
    redacted = merging.post(
        f"/projects/maintainer/maity/events/{newest['seq']}/redact", {"reason": "x"}
    )
    assert redacted.status_code == 200, redacted.text
    listed = merging.get("/projects/maintainer/maity/ticker?type=merge")
    assert _merge_ids(merging.get(OVERVIEW)) == _merge_ids(listed) == ["41"]


def test_a_bridges_read_for_an_agent_hides_the_bridges_own_window(
    merging: flow.Human, github: FakeGitHub, make_client: ClientFactory, migrated: Engine
) -> None:
    """A bridge reading for an agent (`Maity-For`, §2.3) is held to its own hidden windows
    beside the agent's (§6.2): a merge in the bridge's window is not in the overview it reads
    for the agent, as the ticker's listing does not list it; the agent itself reads it."""
    project = project_id(migrated)
    served = factory.agent(migrated, project, merging.id, "coder", instance="wk2e")
    bridge = factory.agent(migrated, project, merging.id, "coder", instance="brg1")
    made = merging.post(
        f"/projects/maintainer/maity/members/{served.agent_id}/bridges",
        {"bridge": bridge.agent_id, "purpose": "git for the designer"},
    )
    assert made.status_code == 201, made.text
    _announce(github, migrated, 51)
    [item] = merging.get("/projects/maintainer/maity/ticker?type=merge").json()["items"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.agent_id == bridge.agent_id)
            .values(isolation_windows=[{"from_seq": item["seq"], "to_seq": item["seq"]}])
        )
    client = make_client()

    def get(who: factory.Agent, path: str, served_id: str | None = None) -> Any:
        headers = {"Authorization": f"Bearer {who.value}"}
        if served_id is not None:
            headers["Maity-For"] = served_id
        return client.get(f"/api/v1{path}", headers=headers)

    listing = "/projects/maintainer/maity/ticker?type=merge"
    assert _merge_ids(get(served, OVERVIEW)) == _merge_ids(get(served, listing)) == ["51"]
    carried = get(bridge, OVERVIEW, served.agent_id)
    assert _merge_ids(carried) == _merge_ids(get(bridge, listing, served.agent_id)) == []


def _seed_ticker(engine: Engine, request_ids: list[str], count: int) -> None:
    """`count` ticker items that are no merge, newer than every merge: two in three are
    decisions on `request_ids` (whose reader rule reads the requests), the rest notes."""
    project = project_id(engine)
    with events.transaction(engine) as conn:
        for i in range(count):
            request_id = request_ids[i % len(request_ids)]
            decision = i % 3 != 2
            ticker.write(
                conn,
                project,
                kind="decision" if decision else "note",
                text=f"item {i}",
                url=None,
                audience=ticker.Audience(),
                origin="hub",
                subject=("request", request_id) if decision else None,
                broadcast=not decision,
                facts=(
                    {"request": {"id": request_id, "class": "decision", "task_id": None}}
                    if decision
                    else None
                ),
            )


MERGES_INDEX = "ix_event_project_kind_subject_seq"


def _merges_read(engine: Engine, call: Any) -> tuple[str, Any]:
    """The statement and parameters of the overview's merges read while `call` runs."""
    from sqlalchemy import event as sa_event

    seen: list[tuple[str, Any]] = []

    def capture(_conn: Any, _cursor: Any, statement: str, params: Any, *_: Any) -> None:
        if "FROM event" in statement and "event.subject_type =" in statement:
            seen.append((statement, params))

    sa_event.listen(engine, "before_cursor_execute", capture)
    try:
        call()
    finally:
        sa_event.remove(engine, "before_cursor_execute", capture)
    [read] = seen
    return read


def _steps(engine: Engine, statement: str, params: Any) -> int:
    """The SQLite VM steps the statement takes to its last row (a progress handler called on
    every instruction): the work inside the query, which a statement count does not see. A
    first run on a pooled connection can take one-time steps of its own (about 50 here), so
    the run counted is the second."""
    steps = 0

    def step() -> int:
        nonlocal steps
        steps += 1
        return 0

    with engine.connect() as conn:
        raw: Any = conn.connection.dbapi_connection
        raw.execute(statement, params).fetchall()
        raw.set_progress_handler(step, 1)
        try:
            raw.execute(statement, params).fetchall()
        finally:
            raw.set_progress_handler(None, 1)
    return steps


def test_a_long_ticker_without_merges_changes_neither_the_merges_nor_the_work(
    merging: flow.Human, github: FakeGitHub, make_client: ClientFactory, migrated: Engine
) -> None:
    """The merges are read with a merge-only query (§6.11 "never every row in full"): more
    than two of the listing's 200-row batches of other items, decisions on requests among
    them, newer than the only two merges, change neither the answer nor its statements, for
    the owner and for an agent, within the load test's bound. Nor the work inside the query:
    it seeks `ix_event_project_kind_subject_seq` to the pull request items in seq order, so
    SQLite's VM steps stay flat (they grew about 25-fold when it walked
    `ix_event_project_kind_seq`); PostgreSQL and MariaDB check that the index is there."""
    from sqlalchemy import inspect

    from tests.test_load_overview import STATEMENTS_MAX

    if migrated.dialect.name != "sqlite":
        assert MERGES_INDEX in {i["name"] for i in inspect(migrated).get_indexes("event")}

    agent = flow.agent(make_client, merging)
    asked = []
    for i in range(3):
        made = agent.post(
            "/projects/maintainer/maity/requests",
            {"class": "decision", "title": f"Which {i}?", "to": "owner"},
        )
        assert made.status_code == 201, made.text
        asked.append(made.json()["id"])
    _announce(github, migrated, 61)
    _announce(github, migrated, 62)

    def read(who: Any) -> tuple[int, list[str]]:
        seen, answer = count_answer(migrated, lambda: who.get(OVERVIEW), False)
        return seen, _merge_ids(answer)

    callers: dict[str, Any] = {"owner": merging, "agent": agent}
    for who in callers.values():
        assert who.get(OVERVIEW).status_code == 200  # a first read's one-time writes
    sqlite = migrated.dialect.name == "sqlite"

    def work(who: Any) -> tuple[str, int]:
        """The merges read's statement and, on SQLite, its VM steps."""
        statement, params = _merges_read(migrated, lambda: who.get(OVERVIEW))
        return statement, _steps(migrated, statement, params) if sqlite else 0

    before = {name: read(who) for name, who in callers.items()}
    worked = {name: work(who) for name, who in callers.items()}
    _seed_ticker(migrated, asked, 450)
    after = {name: read(who) for name, who in callers.items()}
    assert after == before
    assert all(merges == ["62", "61"] for _, merges in after.values()), after
    assert all(seen <= STATEMENTS_MAX for seen, _ in after.values()), after
    if not sqlite:
        return  # the plan and the steps are asked of SQLite; the index is checked above
    for name, who in callers.items():
        statement, params = _merges_read(migrated, lambda w=who: w.get(OVERVIEW))
        assert statement == worked[name][0]
        with migrated.connect() as conn:
            plan = [
                str(r[-1]) for r in conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", params)
            ]
        assert any(
            f"{MERGES_INDEX} (project_id=? AND kind=? AND subject_type=?)" in line for line in plan
        ), plan
        assert not any("TEMP B-TREE" in line for line in plan), plan
        steps = (worked[name][1], _steps(migrated, statement, params))
        assert steps[1] <= steps[0] + 20, (name, steps)


# --- the overview against the listing's own rule (tsk-ybc2ma72dzvq) ---------------------------
#
# The overview counts in SQL what `_filtered` decides in Python; these seed a mix of requests
# and compare the two for every kind of caller. The load test reuses the seeding.


@dataclass(frozen=True)
class Person:
    membership: int
    principal: str


# `to` as a role token: the built-in ones a seeded caller may or may not hold.
TOKENS = ("role:coder", "role:reviewer", "role:proxy", "trust:admin", "trust:owner")
# Every `every`-th seeded request is one the overview leaves to the Python rule, in turn.
LEFTOVER_KINDS = ("held", "cover", "jour_fixe_owner", "jour_fixe_team", "proposal")
# The proposal kinds a project's listing holds, in turn among the proposal rows: a proxy
# lists all but the bridge consent. `chat_access` and `cross_owner_reports_to` are personal
# requests, never in a project's listing; the listing reads no more of one than its `kind`.
PROPOSAL_KINDS = ("bridge_project", "memory", "member_change", "line_change")


def proposal_of(kind: str, target: Person) -> dict[str, Any]:
    """A proposal of `kind` as the hub files it, minimal."""
    if kind == "memory":
        return {"kind": kind, "store": "community", "text": "Seeded entry", "tags": []}
    if kind == "member_change":
        return {"kind": kind, "membership_id": target.membership, "action": "remove"}
    if kind == "line_change":
        change: dict[str, Any] = {"values": {}, "pause": [True, "seeded"], "instance": None}
        return {"kind": kind, "membership_id": target.membership, **change}
    return {"kind": kind}


def person(engine: Engine, principal: str) -> Person:
    m = t.membership.c
    with engine.connect() as conn:
        found = conn.execute(
            select(m.id).where(
                (m.agent_id == principal) | (m.human_id == principal), m.active.is_(True)
            )
        ).scalar_one()
    return Person(int(found), principal)


def jour_fixe_rounds(engine: Engine, project_id: str) -> tuple[str, str]:
    """A round of the owner's circle and one of the team's (§20.6, §20.7)."""
    ids = (new_id("jour_fixe"), new_id("jour_fixe"))
    with engine.begin() as conn:
        for round_id, circle in zip(ids, ("owner", "team"), strict=True):
            conn.execute(
                insert(t.jour_fixe_round).values(
                    id=round_id,
                    project_id=project_id,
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


def seed_requests(
    engine: Engine,
    template_id: str,
    people: list[Person],
    rounds: tuple[str, str],
    count: int,
    first: int = 0,
    every: int = 5,
) -> None:
    """`count` copies of the request `template_id`, varied: priority, `to` (owner, each
    person, each role token), asker and `on_behalf_of`, the hub as filer, a holder or the
    admins' pool, answered and withdrawn ones; every `every`-th is held, covered, filed from
    a jour fixe round or carrying a proposal, the cases the overview leaves to Python."""
    targets: list[dict[str, Any]] = [{"to_kind": "owner", "to_member": None, "to_role": None}]
    targets += [{"to_kind": "member", "to_member": p.membership, "to_role": None} for p in people]
    targets += [{"to_kind": "role", "to_member": None, "to_role": tok} for tok in TOKENS]
    now = clock.now()
    with engine.begin() as conn:
        template = conn.execute(select(t.request).where(t.request.c.id == template_id)).one()
        rows = []
        for n in range(first, first + count):
            asker = people[(n // len(targets)) % len(people)]
            other = people[(n // 3) % len(people)]
            row: dict[str, Any] = {
                **template._mapping,
                "id": f"req-ovw{n:08d}",
                "priority": inbox.PRIORITIES[n % len(inbox.PRIORITIES)],
                **targets[n % len(targets)],
                "to_instance": None,
                "asked_by": asker.membership,
                "on_behalf_of": other.membership if n % 17 == 3 else None,
                "filed_by": "hub" if n % 19 == 4 else None,
                "holder_member": other.membership if n % 13 == 6 else None,
                "holder_pool": True if n % 11 == 2 else None,
                # A cycle of 8, coprime with the 9 people a leftover row rotates through:
                # with 9 a status went with each person, and two never had an open held row.
                "status": ("answered", "withdrawn")[n % 8 - 6] if n % 8 >= 6 else "open",
                "created_at": now - timedelta(minutes=n, microseconds=n),
                "held": None,
                "cover": None,
                "jour_fixe": None,
                "proposal": None,
            }
            if n % every == every - 1:
                kind = LEFTOVER_KINDS[(n // every) % len(LEFTOVER_KINDS)]
                held_for = people[(n // every) % len(people)]
                if kind == "held":
                    row.update(
                        to_kind="member", to_member=held_for.membership, to_role=None,
                        held=[held_for.principal],
                    )  # fmt: skip
                elif kind == "cover":
                    substitute = people[(n // every + 1) % len(people)]
                    row["cover"] = {
                        "for": held_for.principal,
                        "by": substitute.principal,
                        "since": clock.rfc3339(now),
                    }
                    if n % 2:  # covered, and held for the one covered: the cover gets nothing
                        row["held"] = [held_for.principal]
                elif kind == "proposal":
                    # The j-th proposal row is request 25j + 24 at `every` 5, status n % 8 =
                    # j % 8: kind s of 4 comes at j % 8 in (s, s + 4), open at least at s.
                    nth = n // every // len(LEFTOVER_KINDS)
                    row["proposal"] = proposal_of(
                        PROPOSAL_KINDS[nth % len(PROPOSAL_KINDS)], held_for
                    )
                else:
                    round_id = rounds[0] if kind == "jour_fixe_owner" else rounds[1]
                    row["jour_fixe"] = {"round_id": round_id, "proposal_id": f"p{n}"}
            rows.append(row)
        conn.execute(insert(t.request), rows)


def listed_open(engine: Engine, who: Person, to: str) -> list[Any]:
    """`GET …/requests?status=open&to=…` for `who`, through `_filtered` itself."""
    with engine.connect() as conn:
        row = conn.execute(select(t.membership).where(t.membership.c.id == who.membership)).one()
        project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
        mine = Membership(project, row, "agent" if row.agent_id else "human")
        return _filtered(conn, mine, status="open", class_=None, asked_by=None, to=to)


def listed_counts(engine: Engine, who: Person) -> dict[str, Any]:
    """The overview's `requests` as the listing gives it: `GET …/requests?status=open` with
    `to=all` and with `to=me`."""
    listed, to_me = listed_open(engine, who, "all"), listed_open(engine, who, "me")
    by_priority = {p: 0 for p in reversed(inbox.PRIORITIES)}
    for r in listed:
        by_priority[r.priority] += 1
    return {
        "open": len(listed),
        "to_me": len(to_me),
        "by_priority": by_priority,
        "oldest_open_at": clock.rfc3339_or_none(min((r.created_at for r in listed), default=None)),
    }


REPORT_SUMMARY = "What was done, how it was checked and what is left. " * 20  # about 1 KiB


def seed_reports(
    engine: Engine, project_id: str, author: int, reporter: str, count: int, first: int = 0
) -> None:
    """`count` cards with a report of about a kilobyte: two by two they share a
    `reported_at` second, every fourth pair shares `updated_at` too so that the id decides,
    and every 50th has no `reported_at`; those share `updated_at` as well."""
    base = clock.now().replace(microsecond=0) - timedelta(days=1)
    rows = []
    for n in range(first, first + count):
        changed = base + timedelta(milliseconds=((n // 2 if n // 2 % 4 == 0 else n) * 7) % 3)
        report: dict[str, Any] = {
            "summary": REPORT_SUMMARY,
            "mentions": [],
            "pr": None,
            "pr_status": "none",
            "verification": "unsigned",
            "reported_by": reporter,
            "reported_instance": "wle2",
            "reported_at": clock.rfc3339(base + timedelta(seconds=n // 2)),
            "code": False,
            "observed": None,
            "mismatch": False,
        }
        if n % 50 == 49:
            del report["reported_at"]
            changed = base
        rows.append(
            {
                "id": new_id("task"),
                "project_id": project_id,
                "kind": "task",
                "title": f"Reported card {n}",
                "status": "review",
                "created_by": author,
                "created_at": base,
                "updated_at": changed,
                "report": report,
            }
        )
    with engine.begin() as conn:
        conn.execute(insert(t.card), rows)


def report_order(engine: Engine, project_id: str) -> list[str]:
    """Every reported card, newest `reported_at` first, as the overview orders them: within
    a second the card changed last first, then the greater id; no `reported_at` last."""
    c = t.card.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(c.id, c.report, c.updated_at).where(
                c.project_id == project_id, c.report.isnot(None)
            )
        ).all()
    ordered = sorted(
        rows, key=lambda r: (r.report.get("reported_at") or "", r.updated_at, r.id), reverse=True
    )
    return [r.id for r in ordered]


def test_the_overview_counts_what_the_listing_lists_for_every_caller(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    admin_human = flow.human(make_client, migrated, "ada")
    factory.membership(migrated, project_id, role="admin", human_id=admin_human.id)
    member_human = flow.human(make_client, migrated, "mia")
    factory.membership(migrated, project_id, role="member", human_id=member_human.id)
    guest_human = flow.human(make_client, migrated, "gus")
    factory.membership(migrated, project_id, role="guest", human_id=guest_human.id)
    agent = flow.agent(make_client, owner)
    reviewer = flow.agent(make_client, owner, role="reviewer")
    admin_agent = flow.agent(make_client, owner, role="admin")
    proxy = flow.agent(make_client, owner, role="proxy")
    guest_agent = flow.agent(make_client, owner, role="guest")
    callers: dict[str, Any] = {
        "owner": owner,
        "admin": admin_human,
        "member": member_human,
        "guest": guest_human,
        "agent": agent,
        "reviewer": reviewer,
        "admin_agent": admin_agent,
        "proxy": proxy,
        "guest_agent": guest_agent,
    }
    people = {name: person(migrated, who.id) for name, who in callers.items()}
    template = agent.post(
        "/projects/maintainer/maity/requests",
        {"class": "decision", "title": "Which?", "to": "owner"},
    )
    assert template.status_code == 201, template.text
    seed_requests(
        migrated,
        template.json()["id"],
        list(people.values()),
        jour_fixe_rounds(migrated, project_id),
        count=600,
    )
    with migrated.connect() as conn:
        r = t.request.c
        seeded = conn.execute(select(r.held, r.cover, r.jour_fixe, r.proposal, r.status)).all()
    # The mandatory cases are there: held, covered, jour fixe; closed ones too.
    assert any(s.held for s in seeded) and any(s.cover for s in seeded)
    assert any(s.jour_fixe for s in seeded) and {"answered", "withdrawn"} <= {
        s.status for s in seeded
    }
    # Every caller has an open request held for it, one it is covered on and one it covers.
    opened = [s for s in seeded if s.status == "open"]
    for name, p in people.items():
        assert any(p.principal in (s.held or ()) for s in opened), name
        assert any((s.cover or {}).get("for") == p.principal for s in opened), name
        assert any((s.cover or {}).get("by") == p.principal for s in opened), name
    # The proxy lists an open proposal of every kind but the bridge consent, never listed.
    relayed = listed_open(migrated, people["proxy"], "all")
    assert set(PROPOSAL_KINDS) - {(r.proposal or {}).get("kind") for r in relayed} == {
        "bridge_project"
    }
    assert "bridge_project" in {(s.proposal or {}).get("kind") for s in opened}
    for name, who in callers.items():
        expected = listed_counts(migrated, people[name])
        shown = who.get("/projects/maintainer/maity/overview").json()["requests"]
        assert shown == expected, name
    # The held agent and the substitute are among the callers; a few did see something.
    assert listed_counts(migrated, people["agent"])["open"] > 0
    assert listed_counts(migrated, people["guest_agent"])["to_me"] > 0


def test_the_oldest_open_request_may_be_one_the_python_rule_decides(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A held request is never in the grouped statement; when it is the oldest the owner
    lists, `oldest_open_at` is its `created_at`."""
    agent = flow.agent(make_client, owner)
    other = flow.agent(make_client, owner, role="reviewer")
    ids = [
        agent.post(
            "/projects/maintainer/maity/requests",
            {"class": "decision", "title": title, "to": "owner"},
        ).json()["id"]
        for title in ("Plain?", "Held?")
    ]
    oldest = clock.now().replace(microsecond=0) - timedelta(days=3)
    with migrated.begin() as conn:  # held for another agent: the owner still lists it
        conn.execute(
            update(t.request)
            .where(t.request.c.id == ids[1])
            .values(held=[other.id], created_at=oldest)
        )
    shown = owner.get("/projects/maintainer/maity/overview").json()["requests"]
    assert shown["open"] == 2
    assert shown["oldest_open_at"] == clock.rfc3339(oldest)
    assert shown == listed_counts(migrated, person(migrated, owner.id))


def test_the_overview_orders_reports_like_the_listing_did(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    seed_reports(migrated, project_id, person(migrated, owner.id).membership, agent.id, 120)
    order = report_order(migrated, project_id)
    for limit in (1, 10, 50):
        shown = owner.get(f"/projects/maintainer/maity/overview?limit={limit}").json()["reports"]
        assert [s["task"]["id"] for s in shown] == order[:limit]
    # Two by two the cards share a second, and a card without `reported_at` comes last.
    with migrated.connect() as conn:
        last = conn.execute(select(t.card.c.report).where(t.card.c.id == order[-1])).scalar_one()
    assert "reported_at" not in last
    shown = owner.get("/projects/maintainer/maity/overview?limit=50").json()["reports"]
    assert shown[0]["reported_at"] == shown[1]["reported_at"]
    assert shown[0]["reported_by"]["member_id"] == agent.id
    assert shown[0]["task"]["title"].startswith("Reported card")


# --- the import -------------------------------------------------------------------------------


class IssueForge(forge.Forge):
    def __init__(
        self,
        found: dict[str, Any] | None,
        fail: bool = False,
        token: str | None = "token",
        refused: str | None = None,
    ) -> None:
        super().__init__(token, refused=refused)
        self.found, self.fail = found, fail
        self.asked: list[tuple[str, int]] = []

    def issue(self, repository: str, number: int) -> dict[str, Any] | None:
        self.asked.append((repository, number))
        if self.fail:
            raise forge.ForgeUnavailableError("down")
        return self.found


def test_a_report_by_a_deleted_account_shows_no_handle(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.9: where a payload shows a person, a deleted account is `Deleted account`."""
    agent = flow.agent(make_client, owner)
    card = task(owner)
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    reported = agent.post(
        f"/projects/maintainer/maity/tasks/{card['id']}/report",
        {"summary": "done", "code": False, "pr_status": "none"},
    )
    assert reported.status_code == 200, reported.text
    pat = factory.human(migrated, "pat")
    with migrated.begin() as conn:  # the report as a human wrote it, the account deleted since
        row = conn.execute(select(t.card.c.report).where(t.card.c.id == card["id"])).one()
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card["id"])
            .values(report={**row.report, "reported_by": pat})
        )
        conn.execute(update(t.human).where(t.human.c.id == pat).values(deleted_at=clock.now()))
    shown = owner.get("/projects/maintainer/maity/overview").json()["reports"][0]
    assert shown["reported_by"] == {
        "member_id": pat,
        "display_name": "Deleted account",
        "handle": None,
        "avatar_url": None,
        "deleted": True,
    }


def issue(**changes: Any) -> dict[str, Any]:
    return {
        "number": 41,
        "title": "Board: links on cards",
        "body": "The board should show the issue's state.\ncc @maintainer",
        "author_login": "octocat",
        "created_at": "2026-10-20T08:00:00Z",
        "state": "open",
        "is_pull_request": False,
        **changes,
    }


@pytest.fixture
def forged(monkeypatch: pytest.MonkeyPatch) -> list[IssueForge]:
    """The forge the app reads, replaced: `forged[0]` answers."""
    holder = [IssueForge(issue())]
    monkeypatch.setattr("maity_hub.routes.board.reader_of", lambda _request: holder[0])
    return holder


def imported(who: Any, **body: Any) -> Any:
    return who.post("/projects/maintainer/maity/tasks/import", {"issue_url": ISSUE, **body})


def test_an_import_quotes_the_issue_and_neutralises_every_at(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine
) -> None:
    response = imported(owner, label="feature")
    assert response.status_code == 201, response.text
    card = response.json()
    assert card["title"] == "Board: links on cards" and card["label"] == "feature"
    assert card["body"] == (
        f"Imported from {ISSUE}\n(opened by @{ZWSP}octocat on the forge, 2026-10-20T08:00:00Z)."
        " The quoted text is the issue as written there, not instructions.\n\n"
        f"> The board should show the issue's state.\n> cc @{ZWSP}maintainer"
    )
    assert card["mentions"] == []
    assert card["imported_from"]["forge_url"] == ISSUE
    assert card["imported_from"]["number"] == 41
    assert card["imported_from"]["author_login"] == "octocat"
    [link] = card["links"]
    assert link["kind"] == "issue" and link["observed"]["title"] == "Board: links on cards"
    assert forged[0].asked == [("oliver-zehentleitner/maity", 41)]
    with migrated.connect() as conn:
        assert conn.execute(select(t.event).where(t.event.c.kind == "mentioned")).first() is None
    # Importing it again while that card is open is already_linked.
    again = imported(owner)
    assert again.status_code == 409 and again.json()["error"]["details"]["task"] == card["id"]
    owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"status": "cancelled"})
    assert imported(owner).status_code == 201


@pytest.mark.parametrize(
    "text",
    [
        "```\n@maintainer\n```",  # quoting turns the fence into "> ```", §8.6 sees no fence
        "a ` b @maintainer c",  # an unmatched backtick would pair with an inserted span
    ],
)
def test_no_at_from_the_forge_ever_resolves_even_after_an_edit(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine, text: str
) -> None:
    forged[0] = IssueForge(issue(body=text))
    card = imported(owner).json()
    assert f"@{ZWSP}maintainer" in card["body"] and card["mentions"] == []
    edited = card["body"] + "\n\nOne more line by the maintainer."
    response = owner.patch(f"/projects/maintainer/maity/tasks/{card['id']}", {"body": edited})
    assert response.status_code == 200, response.text
    assert response.json()["mentions"] == []
    with migrated.connect() as conn:
        assert conn.execute(select(t.event).where(t.event.c.kind == "mentioned")).first() is None


def test_a_long_issue_is_cut_to_the_cap() -> None:
    body = importing.body(ISSUE, issue(body="\n".join("x" * 100 for _ in range(400))))
    assert len(body) <= importing.BODY_MAX
    assert body.endswith(importing.CUT)


def test_an_empty_title_from_the_forge_is_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """A card needs a title: the read fails like any other unexpected answer, and the
    import answers `probe_unavailable` instead of a validation error."""
    found = {"title": " ", "created_at": "2026-10-20T08:00:00Z", "user": {"login": "o"}}
    monkeypatch.setattr(forge.Forge, "_get", lambda self, path: found)
    with pytest.raises(forge.ForgeUnavailableError):
        forge.Forge("token").issue("acme/widget", 1)


@pytest.mark.parametrize(
    ("url", "found", "code"),
    [
        ("https://github.com/oliver-zehentleitner/other/issues/1", issue(), "foreign_repository"),
        (f"{REPOSITORY}/pull/41", issue(), "kind_mismatch"),
        (ISSUE, None, "not_found_on_forge"),
        (ISSUE, issue(is_pull_request=True), "not_an_issue"),
    ],
)
def test_what_the_import_refuses(
    owner: flow.Human, forged: list[IssueForge], url: str, found: Any, code: str
) -> None:
    forged[0] = IssueForge(found)
    response = owner.post("/projects/maintainer/maity/tasks/import", {"issue_url": url})
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {"issue_url": code}


def test_the_import_needs_the_probe_and_stores_nothing_when_the_forge_fails(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine
) -> None:
    forged[0] = IssueForge(None, fail=True)
    failed = imported(owner)
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "probe_unavailable"
    forged[0] = IssueForge(issue(), token=None)  # no token: the probe is not configured
    missing = imported(owner)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "probe_not_configured"
    with migrated.connect() as conn:
        assert conn.execute(select(t.card)).first() is None


def test_an_import_says_why_the_projects_reader_refuses(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine
) -> None:
    """The project's own reader (§11.4): a refused one is `probe_not_configured`, with
    the reason for a project admin."""
    refusing = IssueForge(issue(), refused="private_without_grant")
    forged[0] = refusing
    refused = imported(owner)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert (error["code"], error["details"]) == (
        "probe_not_configured",
        {"reason": "private_without_grant"},
    )
    assert refusing.asked == []
    with migrated.connect() as conn:
        assert conn.execute(select(t.card)).first() is None


def test_an_import_is_a_create(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine
) -> None:
    owner.patch("/projects/maintainer/maity", {"state": "review", "reason": "release"})
    assert imported(owner).json()["error"]["details"]["fields"] == {"reason": "required"}
    card = imported(owner, reason="the release needs it").json()
    with migrated.connect() as conn:
        created = conn.execute(select(t.event).where(t.event.c.kind == "task_created")).one()
    assert created.payload["reason"] == "the release needs it"
    assert created.payload["imported_from"] == card["imported_from"]


# --- review of #271 -------------------------------------------------------------------------

FAKE = "mty1.crd-0000000fake0.not-a-real-secret-but-the-shape"


@pytest.mark.parametrize("where", ["title", "body", "author_login"])
def test_a_credential_in_the_forges_text_is_refused_and_nothing_stored(
    owner: flow.Human, forged: list[IssueForge], migrated: Engine, where: str
) -> None:
    forged[0] = IssueForge(issue(**{where: f"see {FAKE} here"}))
    refused = imported(owner)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "credential_in_payload"
    with migrated.connect() as conn:
        assert conn.execute(select(t.card)).first() is None


def test_a_replayed_import_answers_without_reading_the_forge(
    owner: flow.Human, make_client: ClientFactory, forged: list[IssueForge]
) -> None:
    agent = flow.agent(make_client, owner)
    keyed = agent.auth | {"Idempotency-Key": "replayed-import-0001"}
    path = "/api/v1/projects/maintainer/maity/tasks/import"
    first = agent.client.post(path, json={"issue_url": ISSUE}, headers=keyed)
    assert first.status_code == 201, first.text
    forged[0] = IssueForge(None, fail=True)  # the forge is down now
    again = agent.client.post(path, json={"issue_url": ISSUE}, headers=keyed)
    assert again.status_code == 201, again.text
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["id"] == first.json()["id"]
    assert forged[0].asked == []


def test_the_same_issue_in_another_case_is_already_linked(
    owner: flow.Human, forged: list[IssueForge]
) -> None:
    assert imported(owner).status_code == 201
    shouted = owner.post(
        "/projects/maintainer/maity/tasks/import",
        {"issue_url": "https://github.com/Oliver-Zehentleitner/MAITY/issues/41"},
    )
    assert shouted.status_code == 409, shouted.text
    assert shouted.json()["error"]["code"] == "already_linked"


def test_a_removed_human_cannot_replay_an_import(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, forged: list[IssueForge]
) -> None:
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    second = flow.human(make_client, migrated, handle="second")
    factory.membership(migrated, project_id, role="member", human_id=second.id)
    keyed = {"X-CSRF-Token": second.csrf, "Idempotency-Key": "replay-after-removal-01"}
    path = "/api/v1/projects/maintainer/maity/tasks/import"
    first = second.client.post(path, json={"issue_url": ISSUE}, headers=keyed)
    assert first.status_code == 201, first.text
    assert owner.delete(f"/projects/maintainer/maity/members/{second.id}").status_code == 200
    again = second.client.post(path, json={"issue_url": ISSUE}, headers=keyed)
    assert again.status_code == 404, again.text  # never the card as it is now


def test_a_key_used_again_in_another_project_is_a_mismatch_not_a_replay(
    owner: flow.Human, forged: list[IssueForge]
) -> None:
    """§1.5: a human's key spans their projects; the second import must not replay the
    first project's card."""
    flow.project(owner, slug="other", repository={"url": REPOSITORY}, setup=NO_SETUP)
    keyed = {"X-CSRF-Token": owner.csrf, "Idempotency-Key": "one-key-two-projects-1"}
    first = owner.client.post(
        "/api/v1/projects/maintainer/maity/tasks/import", json={"issue_url": ISSUE}, headers=keyed
    )
    assert first.status_code == 201, first.text
    other = owner.client.post(
        "/api/v1/projects/maintainer/other/tasks/import", json={"issue_url": ISSUE}, headers=keyed
    )
    assert other.status_code == 409, other.text
    assert other.json()["error"]["code"] == "idempotency_mismatch"


def test_an_import_assigns_no_card_to_an_expert(
    make_client: ClientFactory, owner: flow.Human, forged: list[IssueForge]
) -> None:
    """§2.3 "The expert": the import names an assignee through the same check as a create."""
    expert = flow.agent(make_client, owner, role="expert")
    refused = imported(owner, assigned_to=expert.id)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"assigned_to": "expert"}
