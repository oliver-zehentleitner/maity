"""`GET /requests?personal=&project=` (docs/api.md §7; tsk-zvhhdv1z8w3k).

A project's inbox shows the open personal requests about that project beside the project's
own list. It read all of `GET /requests`, every membership's listing and the whole personal
inbox, and kept the few it wanted in the browser. The two filters leave the other streams out
in SQL (`routes/requests.py` `_all_page`): these hold the filtered list to the unfiltered one
filtered by hand, page by page, and its statements to a count that does not grow with the
other projects the human is in."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, insert, select

from maity_hub import clock, cross_owner
from maity_hub import tables as t
from tests import factory
from tests.conftest import ClientFactory
from tests.statements import count_statements
from tests.test_requests_all_paging import Seeded, _seed

BETA = "bob/beta"


def _walk(seeded: Seeded, limit: int, **params: Any) -> list[dict[str, Any]]:
    """Every page of the caller's `GET /requests` with `params`; each page but the last full."""
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(500):
        query = {**params, "limit": limit, **({"cursor": cursor} if cursor else {})}
        response = seeded.client.get("/requests", params=query)
        assert response.status_code == 200, response.text
        page = response.json()
        cursor = page["next_cursor"]
        if cursor is not None:
            assert len(page["items"]) == limit, (params, limit)  # pages stay full
        items += page["items"]
        if cursor is None:
            return items
    raise AssertionError(f"no last page: {params}")


def _full_name(item: dict[str, Any]) -> str | None:
    return item["project"]["full_name"] if item.get("project") else None


def _add_elsewhere(conn: Connection, seeded: Seeded) -> list[str]:
    """Two personal requests the caller's inbox holds that are not beta's: one to the caller
    about gamma, and a cross-owner `reports_to` request about gamma the caller asked."""
    row = conn.execute(select(t.request).where(t.request.c.id == "req-prs00000000")).one()
    gamma = seeded.projects["gamma"]
    rows = [
        {**row._mapping, "id": "req-prsgamma0001", "project_id": gamma},
        {
            **row._mapping,
            "id": "req-prsgamma0002",
            "project_id": gamma,
            "to_human": factory_id(conn, "bob"),
            "asked_by": None,
            "asked_by_human": seeded.caller.human_id,
            "filed_by": None,
            "proposal": {"kind": cross_owner.KIND},
        },
    ]
    conn.execute(insert(t.request), rows)
    return [r["id"] for r in rows]


def factory_id(conn: Connection, handle: str) -> str:
    found: str = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).scalar_one()
    return found


@pytest.fixture
def seeded(make_client: ClientFactory, migrated: Engine) -> Seeded:
    found = _seed(make_client, migrated)
    with migrated.begin() as conn:
        _add_elsewhere(conn, found)
    return found


@pytest.mark.parametrize("sort", ["priority", "date", "agent"])
def test_the_filters_keep_what_the_unfiltered_list_holds_of_them(seeded: Seeded, sort: str) -> None:
    every = _walk(seeded, 200, sort=sort, status="all", to="all")
    cases: list[tuple[dict[str, Any], Any]] = [
        ({"personal": "true"}, lambda i: i["personal"]),
        ({"personal": "false"}, lambda i: not i["personal"]),
        ({"project": BETA}, lambda i: _full_name(i) == BETA),
        ({"project": "maintainer/alpha"}, lambda i: _full_name(i) == "maintainer/alpha"),
        ({"personal": "true", "project": BETA}, lambda i: i["personal"] and _full_name(i) == BETA),
        (
            {"personal": "false", "project": BETA},
            lambda i: not i["personal"] and _full_name(i) == BETA,
        ),
    ]
    for params, keep in cases:
        wanted = [i["id"] for i in every if keep(i)]
        assert wanted, params  # the filter has something to keep, and something to leave
        assert len(wanted) < len(every), params
        for limit in (2, 7):
            shown = _walk(seeded, limit, sort=sort, status="all", to="all", **params)
            assert [i["id"] for i in shown] == wanted, (params, limit)
            assert shown == [i for i in every if keep(i)], (params, limit)


def test_a_projects_open_personal_requests(seeded: Seeded) -> None:
    """What the web's project inbox asks for: beta's open personal requests, the cross-owner
    request about beta the caller asked among them; gamma's personal requests (one to the
    caller, one cross-owner), the answered ones, the one about no project and the projects' own
    requests are left out."""
    shown = _walk(seeded, 2, personal="true", project=BETA, status="open")
    ids = {i["id"] for i in shown}
    assert ids == {f"req-prs{n:08d}" for n in (0, 1, 2, 4, 6, 7, 9)}
    assert all(i["personal"] and i["status"] == "open" for i in shown)
    assert all(i["project"]["full_name"] == BETA for i in shown)
    everything = {i["id"] for i in _walk(seeded, 200, status="open")}
    assert {"req-prsgamma0001", "req-prsgamma0002"} <= everything  # listed without the filter


def test_a_projects_old_name_filters_as_its_name_does(seeded: Seeded, migrated: Engine) -> None:
    with migrated.begin() as conn:
        bob = factory_id(conn, "bob")
        conn.execute(
            insert(t.project_alias).values(
                project_id=seeded.projects["beta"],
                owner_id=bob,
                owner_human_id=bob,
                slug="old-beta",
                created_at=clock.now() - timedelta(days=1),
            )
        )
    params = {"personal": "true", "status": "all"}
    by_old_name = _walk(seeded, 3, project="bob/old-beta", **params)
    assert by_old_name == _walk(seeded, 3, project=BETA, **params)


@pytest.mark.parametrize(
    ("params", "fields"),
    [
        ({"project": "beta"}, {"project": "malformed"}),
        ({"project": "bob/beta/x"}, {"project": "malformed"}),
        ({"project": "Bob/Beta"}, {"project": "malformed"}),
        ({"project": ""}, {"project": "malformed"}),
        ({"personal": "maybe"}, {"personal": "bool_parsing"}),
    ],
)
def test_a_bad_filter_is_invalid(seeded: Seeded, params: dict[str, str], fields: Any) -> None:
    response = seeded.client.get("/requests", params=params)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == fields


@pytest.mark.parametrize("name", ["bob/nothing", "nobody-here/beta", "dora/beta"])
def test_a_name_of_no_project_lists_nothing(seeded: Seeded, name: str) -> None:
    response = seeded.client.get("/requests", params={"project": name, "status": "all"})
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "next_cursor": None}


def test_a_project_the_caller_is_no_member_of_lists_only_their_personal_requests(
    seeded: Seeded, make_client: ClientFactory, migrated: Engine
) -> None:
    """A project of another owner the caller is not in: nothing of its own list, and the
    personal requests to the caller about it, as without the filter (§7)."""
    with migrated.begin() as conn:
        bob = factory_id(conn, "bob")
    delta = factory.project(migrated, "delta", owner_id=bob)
    factory.membership(migrated, delta, "owner", human_id=bob)
    assert _walk(seeded, 5, project="bob/delta", status="all") == []
    with migrated.begin() as conn:
        row = conn.execute(select(t.request).where(t.request.c.id == "req-prs00000000")).one()
        about_delta = {**row._mapping, "id": "req-prsdelta001", "project_id": delta}
        conn.execute(insert(t.request).values(about_delta))
    shown = _walk(seeded, 5, project="bob/delta", status="all")
    assert [i["id"] for i in shown] == ["req-prsdelta001"]


# Headers that differ between any two calls, whatever they answer.
VOLATILE_HEADERS = {"date", "server-timing", "x-request-id", "maity-server-time"}


def _answer(seeded: Seeded, params: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
    response = seeded.client.get("/requests", params=params)
    headers = {k.lower(): v for k, v in response.headers.items()}
    kept = {k: v for k, v in headers.items() if k not in VOLATILE_HEADERS}
    return response.status_code, response.json(), kept


def test_every_project_name_gets_the_same_answer_whatever_else_the_query_holds(
    seeded: Seeded, migrated: Engine
) -> None:
    """A name of no project, a private project of another owner the caller has nothing in,
    an old name of that project, and a project the caller is in where nothing waits for them
    (`to=me`): the same status, body and headers for every query, a bad value of each
    parameter that can be refused included. Otherwise the filter would tell which private
    names exist (the review of PR 2872: a malformed cursor was read only after a name of no
    project had answered empty). The caller's own project with a bad value is refused the
    same way."""
    with migrated.begin() as conn:
        bob = factory_id(conn, "bob")
    private = factory.project(migrated, "delta", owner_id=bob)
    factory.membership(migrated, private, "owner", human_id=bob)
    empty = factory.project(migrated, "epsilon", owner_id=bob)
    factory.membership(migrated, empty, "owner", human_id=bob)
    factory.membership(migrated, empty, "member", human_id=seeded.client.id)
    with migrated.begin() as conn:
        conn.execute(
            insert(t.project_alias).values(
                project_id=private,
                owner_id=bob,
                owner_human_id=bob,
                slug="old-delta",
                created_at=clock.now() - timedelta(days=1),
            )
        )
    first = seeded.client.get("/requests", params={"limit": 1, "status": "all"}).json()
    valid = first["next_cursor"]
    assert valid is not None
    other_sort = seeded.client.get("/requests", params={"limit": 1, "sort": "date"}).json()
    names = ("bob/nothing", "bob/delta", "bob/old-delta", "bob/epsilon")
    queries: list[dict[str, Any]] = [
        {},
        {"cursor": valid},
        {"cursor": "x"},
        {"cursor": other_sort["next_cursor"]},
        {"personal": "maybe"},
        {"limit": 0},
        {"limit": 201},
        {"limit": "x"},
        {"status": "x"},
        {"sort": "x"},
        {"scope": "x"},
        {"to": "profile_owner:agt-x"},
        {"to": "role:nope"},
        {"asked_by": "agt-nobody00000"},
        {"class": "x"},
        # Text PostgreSQL cannot bind (the second review of PR 2872): refused before the name
        # is resolved, never bound for one project and not for another.
        {"class": "x\x00"},
        {"asked_by": "agt-\x00"},
        {"to": "role:\x00"},
    ]
    refused = 0
    for query in queries:
        for personal in (None, "true", "false"):
            params = {**query, **({"personal": personal} if personal else {})}
            if "personal" in query:
                params["personal"] = query["personal"]
            answers = {name: _answer(seeded, {**params, "project": name}) for name in names}
            first_answer = answers[names[0]]
            for name, answer in answers.items():
                assert answer == first_answer, (params, name, answer, first_answer)
            status, body, _headers = first_answer
            if status == 200:
                assert body == {"items": [], "next_cursor": None}, params
            else:
                refused += 1
                # The caller's own project, with requests: refused the same way.
                own = _answer(seeded, {**params, "project": "maintainer/alpha"})
                assert own[:2] == first_answer[:2], (params, own)
    # cursor x2, personal, limit x3, status, sort, scope, and the three NUL filters
    assert refused == 3 * 12


@pytest.mark.parametrize("name", ["class", "asked_by", "to"])
def test_a_filter_with_a_nul_is_invalid(seeded: Seeded, name: str) -> None:
    response = seeded.client.get("/requests", params={name: "a\x00b"})
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"] == {name: "control_character"}


def test_a_projects_personal_inbox_costs_the_same_however_many_projects(
    seeded: Seeded, migrated: Engine
) -> None:
    """The caller in 3 projects, then in 9: the filtered list sends the same statements, where
    the whole inbox the web read before grows with every membership."""
    with migrated.begin() as conn:
        bob = factory_id(conn, "bob")

    def filtered() -> Any:
        params = {"personal": "true", "project": BETA, "status": "open"}
        return seeded.client.get("/requests", params=params)

    def personal() -> Any:  # what the web's project inbox reads (js/inbox.js `load`)
        return seeded.client.get("/requests", params={"personal": "true", "status": "open"})

    def whole() -> Any:
        return seeded.client.get("/requests", params={"limit": 200})

    calls = {"filtered": filtered, "personal": personal, "whole": whole}
    sent: dict[str, list[int]] = {name: [] for name in calls}
    for more in (0, 6):
        for n in range(more):
            extra = factory.project(migrated, f"more-{n}", owner_id=bob)
            factory.membership(migrated, extra, "owner", human_id=bob)
            factory.membership(migrated, extra, "member", human_id=seeded.client.id)
        for name, call in calls.items():
            assert call().status_code == 200  # a first read's one-time writes are not counted
            sent[name].append(count_statements(migrated, call, async_engines=False))
    assert sent["filtered"][0] == sent["filtered"][1], sent
    assert sent["personal"][0] == sent["personal"][1], sent
    assert sent["whole"][1] > sent["whole"][0], sent
    assert sent["filtered"][0] < sent["whole"][0], sent
    print("statements", sent)
