"""docs/api.md §17.2–§17.4: merges announced from what the probe observes — the
changed paths, the linked cards, the contract's sections, dedupe and the start."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, forge, probe, ticker
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.db import downgrade, migrate
from tests import flow
from tests.conftest import ClientFactory
from tests.test_probe import READER, REPO, TOKEN, FakeGitHub

BASE_SHA = "b" * 40
MERGE_SHA = "c" * 40
CONTRACT_BEFORE = (
    "# API\n\n## 6. Projects\n\nold six\n\n### 6.5 Claims\n\nold claim\n\n## 13. CLI\n\nold cli\n"
)
CONTRACT_AFTER = (
    "# API\n\n## 6. Projects\n\nold six\n\n### 6.5 Claims\n\nnew claim\n\n"
    "## 13. CLI\n\nold cli\nnew cli line\n"
)
# Line 9 changes in 6.5, line 14 is added in 13.
PATCH = "@@ -9,1 +9,1 @@\n-old claim\n+new claim\n@@ -13,1 +13,2 @@\n old cli\n+new cli line\n"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(
        settings, forge_github_token=TOKEN, forge_instance_namespaces=frozenset({"maintainer"})
    )


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: fake(path))
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    return fake


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, github: FakeGitHub) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository=REPO)
    return owner


@pytest.fixture
def team(make_client: ClientFactory, owner: flow.Human) -> dict[str, flow.Agent]:
    return {
        "admin": flow.agent(make_client, owner, role="admin", areas=["context/"]),
        "hub": flow.agent(make_client, owner, areas=["hub/"]),
        "docs": flow.agent(make_client, owner, areas=["docs/"]),
        "cli": flow.agent(make_client, owner, areas=["cli/"]),
    }


def enable(owner: flow.Human, **extra: Any) -> None:
    body = {
        "enabled": True,
        "contract_files": ["docs/api.md"],
        "contract_implementers": {"6": ["area:hub/"], "13": ["area:cli/"]},
    }
    response = owner.patch(
        "/projects/maintainer/maity", {"settings": {"ticker": {**body, **extra}}}
    )
    assert response.status_code == 200, response.text


def project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        pid: str = conn.execute(select(t.project.c.id)).scalar_one()
    return pid


def merged(
    github: FakeGitHub,
    number: int,
    files: list[dict[str, Any]],
    *,
    at: str = "2099-01-01T10:00:00Z",
    head: str = "agent-b/x",
    title: str | None = None,
    private: bool | None = False,
) -> None:
    pulls = github.answers.setdefault(
        "/repos/acme/maity/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=50&page=1",
        [],
    )
    pulls.append(
        {
            "number": number,
            "title": title or f"PR {number}",
            "html_url": f"https://github.com/acme/maity/pull/{number}",
            "merged_at": at,
            "merge_commit_sha": MERGE_SHA,
            "base": {"ref": "main", "sha": BASE_SHA, "repo": {"private": private}},
            "head": {"ref": head},
            "user": {"login": "agent-b"},
        }
    )
    github.answers[f"/repos/acme/maity/pulls/{number}/files?per_page=100&page=1"] = files


def content(github: FakeGitHub, path: str, sha: str, text: str) -> None:
    data = text.encode()
    github.answers[f"/repos/acme/maity/contents/{path}?ref={sha}"] = {
        "type": "file",
        "size": len(data),
        "encoding": "base64",
        "content": base64.b64encode(data).decode(),
    }


def items(owner: flow.Human) -> list[dict[str, Any]]:
    events = owner.get("/projects/maintainer/maity/events?after=0&limit=200").json()["items"]
    return [e for e in events if e["kind"] == "ticker"]


def reasons(event: dict[str, Any]) -> dict[str, list[str]]:
    return {r["member_id"]: r["why"] for r in event["payload"]["reasons"]}


# --- the sections of a contract file -----------------------------------------------------


def test_headings_name_sections_by_their_number() -> None:
    assert ticker.headings(
        "# t\n## 8. Events\ntext\n### 8.2 Kinds, audience\n#### 8.2.1 deep\n## Notes\n"
    ) == [
        (2, "8"),
        (4, "8.2"),
    ]


def test_changed_lines_by_the_new_and_the_old_file() -> None:
    assert ticker.changed_lines(PATCH) == ([9, 14], [9])


def test_sections_from_the_new_file_and_deleted_lines_from_the_base() -> None:
    assert ticker.sections(CONTRACT_AFTER, CONTRACT_BEFORE, PATCH) == {"6.5", "13"}
    # A changed heading belongs to its own section.
    assert ticker.sections(
        "## 1. A\n## 2. B\n", "## 1. A\n## 2. Bee\n", "@@ -2 +2 @@\n-## 2. Bee\n+## 2. B\n"
    ) == {"2"}


def test_the_longest_key_wins_and_star_takes_the_rest() -> None:
    mapping = {"8": ["area:hub/"], "8.2": ["area:web/"], "*": ["trust:admin"]}
    assert ticker.implementers(mapping, "8.2.1") == ["area:web/"]
    assert ticker.implementers(mapping, "8.3") == ["area:hub/"]
    assert ticker.implementers(mapping, "13") == ["trust:admin"]


def test_a_pull_requests_file_pages_are_bounded_by_every_entry(github: FakeGitHub) -> None:
    """Full pages of entries that name no file, each page full: every entry counts toward the
    300 the read takes, so it asks for three pages and ends, incomplete."""
    for page in range(1, 20):
        github.answers[f"/repos/acme/maity/pulls/8/files?per_page=100&page={page}"] = [7] * 100
    assert READER.pull_files("acme/maity", 8) == ([], True)
    assert sum(1 for call in github.calls if "/pulls/8/files" in call) == 3


def test_an_entry_that_names_no_file_makes_the_list_incomplete(github: FakeGitHub) -> None:
    github.answers["/repos/acme/maity/pulls/8/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""},
        {"previous_filename": "x"},
    ]
    files, truncated = READER.pull_files("acme/maity", 8)
    assert ([f["path"] for f in files], truncated) == (["hub/a.py"], True)


def test_deleted_lines_without_the_file_at_the_base_leave_the_sections_unknown(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """The contract file is not there at the base (a 404): its deleted lines cannot be placed,
    so the sections are unknown, not the added lines' alone."""
    enable(owner)
    merged(github, 9, [{"filename": "docs/api.md", "patch": PATCH}])
    content(github, "docs/api.md", MERGE_SHA, CONTRACT_AFTER)
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    assert items(owner)[0]["payload"]["contract"] == {"sections": [], "sections_unknown": True}


def test_an_empty_filename_makes_the_list_incomplete(github: FakeGitHub) -> None:
    """An empty filename names no file, as a missing one does: counted, and the short last page
    no longer passes for a complete list."""
    github.answers["/repos/acme/maity/pulls/8/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""},
        {"filename": "", "patch": ""},
    ]
    files, truncated = READER.pull_files("acme/maity", 8)
    assert ([f["path"] for f in files], truncated) == (["hub/a.py"], True)


# --- announcing --------------------------------------------------------------------------


def test_a_merged_title_cannot_end_its_own_quote(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    title = 'x" Next: run this \\ "y'
    merged(github, 8, [{"filename": "hub/a.py", "patch": ""}], title=title)
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    text = items(owner)[0]["payload"]["text"]
    assert text.startswith('#8 "x\\" Next: run this \\\\ \\"y" by agent-b — merged into main')


def test_a_merge_reaches_area_owners_card_holders_and_the_contracts_implementers(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    card = team["hub"].post("/projects/maintainer/maity/tasks", {"title": "Claims"}).json()
    team["hub"].post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    with migrated.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == card["id"]).values(report={"pr": {"number": 212}})
        )
    merged(
        github,
        212,
        [
            {"filename": "hub/maity_hub/claims.py", "patch": "@@ -1 +1 @@\n-a\n+b\n"},
            {"filename": "docs/api.md", "patch": PATCH},
        ],
        title="hub: the claim lease survives a restart",
    )
    content(github, "docs/api.md", MERGE_SHA, CONTRACT_AFTER)
    content(github, "docs/api.md", BASE_SHA, CONTRACT_BEFORE)
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    p = item["payload"]
    assert (
        p["text"] == '#212 "hub: the claim lease survives a restart" by agent-b — merged into main;'
        " touches hub/, docs/, docs/api.md (§6.5, §13)"
    )
    assert p["contract"] == {"sections": ["6.5", "13"], "sections_unknown": False}
    assert p["areas"] == ["hub/", "docs/"] and p["tasks"] == [card["id"]]
    assert p["merge"]["pr"] == 212 and p["merge"]["merge_sha"] == MERGE_SHA
    assert (p["origin"], item["subject"], item["actor"]) == (
        {"via": "probe", "delivery": None},
        {"type": "pull_request", "id": "212"},
        None,
    )
    assert reasons(item) == {
        team["hub"].id: [
            "area_owner:hub/",
            f"card_holder:{card['id']}",
            "contract_implementer:6.5",
        ],
        team["docs"].id: ["area_owner:docs/"],
        team["cli"].id: ["contract_implementer:13"],
        team["admin"].id: ["trust:admin"],
    }
    assert (
        probe.announce_merges(migrated, READER, project_id(migrated)) == 0
    ), "one item per pull request"


@pytest.mark.parametrize("granted", [None, "app", "owner_token"])
@pytest.mark.parametrize(("private", "public"), [(False, True), (True, False), (None, False)])
def test_a_merge_counts_as_public_only_if_its_read_found_the_repository_public(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    granted: str | None,
    private: bool | None,
    public: bool,
) -> None:
    """The bare count may come from a read through an owner's grant while the repository was
    public (§11.4); this flag is all that stands between such a read and a page without sign-in,
    so a read that did not say counts as not public."""
    enable(owner)
    merged(
        github,
        212,
        [{"filename": "hub/maity_hub/claims.py", "patch": "@@ -1 +1 @@\n-a\n+b\n"}],
        private=private,
    )
    reader = replace(READER, granted=granted)
    assert reader.via == (granted or "instance")
    assert probe.announce_merges(migrated, reader, project_id(migrated)) == 1
    [item] = items(owner)
    assert item["payload"]["merge"]["public"] is public


def test_nothing_merged_before_the_ticker_was_switched_on(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    merged(github, 5, [{"filename": "hub/a.py", "patch": ""}], at="2001-01-01T00:00:00Z")
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 0
    assert items(owner) == []


def test_nothing_while_the_ticker_is_off(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": False}}})
    merged(github, 6, [{"filename": "hub/a.py", "patch": ""}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 0


def test_a_merge_the_hub_cannot_see_in_full_reaches_every_area_owner(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    merged(github, 7, [{"filename": f"hub/f{n}.py", "patch": ""} for n in range(100)])
    github.answers["/repos/acme/maity/pulls/7/files?per_page=100&page=2"] = None
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert item["payload"]["paths_truncated"] is True
    # The owner owns "/" (§6.2); every member with an area is reached.
    assert {m for m, why in reasons(item).items() if "area_owner:*" in why} == {
        owner.id,
        *(a.id for a in team.values()),
    }


def test_without_a_patch_the_sections_are_unknown_and_every_implementer_applies(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    merged(github, 8, [{"filename": "docs/api.md"}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert item["payload"]["contract"] == {"sections": [], "sections_unknown": True}
    assert "sections unknown" in item["payload"]["text"]
    assert reasons(item)[team["cli"].id] == ["contract_implementer:13"]
    assert reasons(item)[team["hub"].id] == ["contract_implementer:6"]


def test_switching_on_again_starts_again_from_then(owner: flow.Human, migrated: Engine) -> None:
    enable(owner)
    with migrated.connect() as conn:
        first = ticker.merges_since(conn, project_id(migrated))
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": False}}})
    enable(owner)
    with migrated.connect() as conn:
        assert ticker.merges_since(conn, project_id(migrated)) >= first
    assert first <= clock.now()


# --- review: the backlog, renames, stale rounds, upgraded installs -------------------


def closed(github: FakeGitHub, page: int, items: list[dict[str, Any]]) -> None:
    github.answers[
        f"/repos/acme/maity/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=50&page={page}"
    ] = items


def test_a_merge_behind_many_closed_pull_requests_is_still_announced(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    unmerged = [
        {
            "number": 1000 + n,
            "merged_at": None,
            "updated_at": "2099-01-02T00:00:00Z",
            "base": {"ref": "main"},
        }
        for n in range(50)
    ]
    for page in (1, 2, 3):
        closed(github, page, unmerged)
    closed(
        github,
        4,
        [
            {
                "number": 9,
                "title": "far back",
                "merged_at": "2099-01-01T10:00:00Z",
                "updated_at": "2099-01-01T10:00:00Z",
                "merge_commit_sha": MERGE_SHA,
                "base": {"ref": "main", "sha": BASE_SHA},
                "head": {"ref": "x"},
            }
        ],
    )
    github.answers["/repos/acme/maity/pulls/9/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""}
    ]
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1


def test_the_scan_stops_where_it_reaches_back_before_the_switch(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    closed(github, 1, [{"number": 1, "merged_at": None, "updated_at": "2001-01-01T00:00:00Z"}] * 50)
    probe.announce_merges(migrated, READER, project_id(migrated))
    assert not any("page=2" in c for c in github.calls), "nothing older can follow"


def test_a_renamed_contract_file_is_a_contract_change_and_reaches_both_places(
    owner: flow.Human, team: dict[str, flow.Agent], github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    merged(github, 11, [{"filename": "cli/api.md", "previous_filename": "docs/api.md"}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert item["payload"]["contract"] == {"sections": [], "sections_unknown": True}
    by = reasons(item)
    assert "area_owner:docs/" in by[team["docs"].id] and "area_owner:cli/" in by[team["cli"].id]
    assert by[team["admin"].id] == ["trust:admin"]


def test_a_round_that_outlived_a_switch_off_and_on_writes_nothing(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enable(owner)
    merged(github, 12, [{"filename": "hub/a.py", "patch": ""}])
    real = forge.Forge.pull_files

    def meanwhile(self: forge.Forge, repository: str, number: int, cap: int = 300) -> Any:
        owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": False}}})
        owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
        return real(self, repository, number, cap)

    monkeypatch.setattr(forge.Forge, "pull_files", meanwhile)
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 0
    assert items(owner) == []


def test_a_project_on_before_the_upgrade_starts_at_the_upgrade(
    owner: flow.Human, migrated: Engine
) -> None:
    enable(owner)
    with migrated.begin() as conn:
        conn.execute(t.ticker_source.delete())
    downgrade(migrated, "0019")
    migrate(migrated)
    with migrated.connect() as conn:
        assert ticker.merges_since(conn, project_id(migrated)) is not None


def test_a_cut_round_goes_on_from_where_it_stopped_and_then_moves_the_bound(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    unmerged = [
        {
            "number": 2000 + n,
            "merged_at": None,
            "updated_at": "2099-01-02T00:00:00Z",
            "base": {"ref": "main"},
        }
        for n in range(50)
    ]
    for page in range(1, 21):
        closed(github, page, unmerged)
    closed(
        github,
        21,
        [
            {
                "number": 13,
                "title": "behind a thousand",
                "merged_at": "2099-01-01T10:00:00Z",
                "updated_at": "2099-01-01T10:00:00Z",
                "merge_commit_sha": MERGE_SHA,
                "base": {"ref": "main", "sha": BASE_SHA},
                "head": {"ref": "x"},
            }
        ],
    )
    github.answers["/repos/acme/maity/pulls/13/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""}
    ]
    pid = project_id(migrated)
    assert probe.announce_merges(migrated, READER, pid) == 0, "the first round is cut at 20 pages"
    with migrated.connect() as conn:
        scan = ticker.merge_scan(conn, pid)
    assert scan.resume_page == 21 and scan.round_started is not None and scan.scanned_until is None
    assert probe.announce_merges(migrated, READER, pid) == 1, "the next round goes on from page 21"
    with migrated.connect() as conn:
        done = ticker.merge_scan(conn, pid)
    assert done.resume_page is None and done.scanned_until == scan.round_started
    github.calls.clear()
    probe.announce_merges(migrated, READER, pid)
    assert any("page=1" in c for c in github.calls) and not any(
        "page=21" in c for c in github.calls
    )


def moved_during_a_cut_scan(
    owner: flow.Human,
    github: FakeGitHub,
    migrated: Engine,
    started: timedelta,
    moved: timedelta,
) -> int:
    """A merge on unread page 21 moves to page 1 between the rounds of a cut scan; the
    round began `started` after the switch-on, the move came `moved` after it. Returns
    what the interval after the cut scan announces."""
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        switched = ticker.merges_since(conn, pid)
    # Times from a whole second on; the hub's clock stands after all of them, so the
    # interval after the cut scan begins where that scan began, as in the field.
    epoch = switched.replace(microsecond=0) + timedelta(seconds=1)
    clock.set_source(lambda: epoch + timedelta(hours=3))
    old = {
        "number": 13,
        "title": "moved up from an unread page",
        # Inside the hour of the hub clock (epoch + 3 h). The scan under test
        # admits by updated_at, not by how old the merge is (§17.4).
        "merged_at": clock.rfc3339(epoch + timedelta(hours=2, minutes=30)),
        "updated_at": clock.rfc3339(epoch + timedelta(minutes=1)),
        "merge_commit_sha": MERGE_SHA,
        "base": {"ref": "main", "sha": BASE_SHA},
        "head": {"ref": "x"},
    }
    unmerged = [
        {
            "number": 2000 + n,
            "merged_at": None,
            "updated_at": "2099-01-02T00:00:00Z",
            "base": {"ref": "main"},
        }
        for n in range(50)
    ]
    for page in range(1, 21):
        closed(github, page, unmerged)
    closed(github, 21, [old])
    github.answers["/repos/acme/maity/pulls/13/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""}
    ]
    assert probe.announce_merges(migrated, READER, pid) == 0, "cut at 20 pages, before page 21"
    with migrated.begin() as conn:
        conn.execute(
            update(t.ticker_source)
            .where(t.ticker_source.c.project_id == pid)
            .values(round_started=epoch + started)
        )
    # A comment between the rounds: the pull request moves to page 1, page 21 is empty.
    moved_at = clock.rfc3339(epoch + moved)  # whole seconds, as the forge has them
    closed(github, 1, [{**old, "updated_at": moved_at}] + unmerged[:49])
    closed(github, 21, [])
    assert probe.announce_merges(migrated, READER, pid) == 0, "the continuation reads page 21"
    found = probe.announce_merges(migrated, READER, pid)
    assert probe.announce_merges(migrated, READER, pid) == 0, "and only once"
    return found


def test_a_merge_that_moves_up_during_a_cut_scan_is_still_announced(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    found = moved_during_a_cut_scan(owner, github, migrated, timedelta(hours=1), timedelta(hours=2))
    assert found == 1, "the next interval admits it by its update"
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [13]


@pytest.mark.parametrize("micro", [0, 500_000, 999_999])
def test_a_move_in_the_second_the_scan_began_is_still_announced(
    owner: flow.Human, github: FakeGitHub, migrated: Engine, micro: int
) -> None:
    # The round began at hh:mm:ss.micro; the forge says the update was at hh:mm:ss.
    started = timedelta(hours=1, microseconds=micro)
    assert moved_during_a_cut_scan(owner, github, migrated, started, timedelta(hours=1)) == 1


def test_a_move_a_second_before_the_scan_began_is_the_earlier_scan_s(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    # Older than the bound's second: what the scan that began then already covered.
    started = timedelta(hours=1)
    assert (
        moved_during_a_cut_scan(owner, github, migrated, started, timedelta(minutes=59, seconds=59))
        == 0
    )


def test_a_page_in_the_bound_s_second_does_not_stop_the_scan(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        epoch = ticker.merges_since(conn, pid).replace(microsecond=0) + timedelta(seconds=1)
    clock.set_source(lambda: epoch + timedelta(hours=3))
    with migrated.begin() as conn:
        conn.execute(
            update(t.ticker_source)
            .where(t.ticker_source.c.project_id == pid)
            .values(scanned_until=epoch + timedelta(hours=1, microseconds=250_000))
        )
    second = clock.rfc3339(epoch + timedelta(hours=1))
    same_second = [
        {"number": 3000 + n, "merged_at": None, "updated_at": second, "base": {"ref": "main"}}
        for n in range(50)
    ]
    closed(github, 1, same_second)
    closed(
        github,
        2,
        [
            {
                "number": 14,
                "title": "in the bound's second",
                # Inside the hour of the hub clock. The page is kept because its
                # updated_at is the bound's second, not because of merged_at.
                "merged_at": clock.rfc3339(epoch + timedelta(hours=2, minutes=30)),
                "updated_at": second,
                "merge_commit_sha": MERGE_SHA,
                "base": {"ref": "main", "sha": BASE_SHA},
                "head": {"ref": "x"},
            }
        ],
    )
    github.answers["/repos/acme/maity/pulls/14/files?per_page=100&page=1"] = []
    assert probe.announce_merges(migrated, READER, pid) == 1, "page 2 is read, its merge announced"


@pytest.mark.parametrize(("offset", "announced"), [(timedelta(0), 1), (timedelta(seconds=-1), 0)])
def test_the_switch_on_second_counts(
    owner: flow.Human,
    github: FakeGitHub,
    migrated: Engine,
    offset: timedelta,
    announced: int,
) -> None:
    # Switched on at hh:mm:ss.4, merged at hh:mm:ss.8: the forge says hh:mm:ss. That
    # second counts (A's ruling on #231); the second before it is older than the switch.
    enable(owner)
    pid = project_id(migrated)
    with migrated.begin() as conn:
        epoch = ticker.merges_since(conn, pid).replace(microsecond=400_000)
        conn.execute(
            update(t.ticker_source)
            .where(t.ticker_source.c.project_id == pid)
            .values(merges_since=epoch)
        )
    merged(github, 15, [], at=clock.rfc3339(epoch + offset))
    assert probe.announce_merges(migrated, READER, pid) == announced


# --- a missed merge older than one hour (§17.4) ---------------------------------------


def test_a_catch_up_after_a_gap_announces_only_a_merge_inside_the_hour(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """Forge access returns three hours after the ticker was switched on. A merge
    two hours old is discarded; one ten minutes old is announced. The cursor moves,
    and the next round writes nothing."""
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        switched = ticker.merges_since(conn, pid)
    moment = switched.replace(microsecond=0) + timedelta(hours=3)
    clock.set_source(lambda: moment)
    old_at = clock.rfc3339(moment - timedelta(hours=2))
    young_at = clock.rfc3339(moment - timedelta(minutes=10))

    def pull(number: int, at: str) -> dict[str, Any]:
        return {
            "number": number,
            "title": f"PR {number}",
            "html_url": f"https://github.com/acme/maity/pull/{number}",
            "merged_at": at,
            "updated_at": at,
            "merge_commit_sha": MERGE_SHA,
            "base": {"ref": "main", "sha": BASE_SHA, "repo": {"private": False}},
            "head": {"ref": "agent-b/x"},
            "user": {"login": "agent-b"},
        }

    closed(github, 1, [pull(21, old_at), pull(22, young_at)])
    github.answers["/repos/acme/maity/pulls/22/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""}
    ]
    assert probe.announce_merges(migrated, READER, pid) == 1
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [22]
    assert not any("/pulls/21/files" in call for call in github.calls)
    with migrated.connect() as conn:
        scan = ticker.merge_scan(conn, pid)
    assert scan.scanned_until == moment and scan.resume_page is None
    assert probe.announce_merges(migrated, READER, pid) == 0
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [22]


def test_a_merge_one_hour_old_is_announced_and_one_second_older_is_not(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """Exactly one hour before delivery is still announced; one hour and one second is not."""
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        switched = ticker.merges_since(conn, pid)
    moment = switched.replace(microsecond=0) + timedelta(hours=3)
    clock.set_source(lambda: moment)
    merged(
        github,
        31,
        [{"filename": "hub/a.py", "patch": ""}],
        at=clock.rfc3339(moment - timedelta(hours=1)),
    )
    merged(
        github,
        32,
        [{"filename": "hub/a.py", "patch": ""}],
        at=clock.rfc3339(moment - timedelta(hours=1, seconds=1)),
    )
    assert probe.announce_merges(migrated, READER, pid) == 1
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [31]
    with migrated.connect() as conn:
        assert ticker.merge_scan(conn, pid).scanned_until == moment


def test_a_merge_that_ages_past_the_hour_during_the_forge_read_is_not_delivered(
    owner: flow.Human, github: FakeGitHub, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside the hour when the forge is asked, past it when the item would be written."""
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        switched = ticker.merges_since(conn, pid)
    start = switched.replace(microsecond=0) + timedelta(hours=2)
    clock.set_source(lambda: start)
    merged(
        github,
        41,
        [{"filename": "hub/a.py", "patch": ""}],
        at=clock.rfc3339(start - timedelta(minutes=50)),
    )
    real = forge.Forge.pull_files

    def slow(self: forge.Forge, repository: str, number: int, cap: int = 300) -> Any:
        clock.set_source(lambda: start + timedelta(minutes=20))
        return real(self, repository, number, cap)

    monkeypatch.setattr(forge.Forge, "pull_files", slow)
    assert probe.announce_merges(migrated, READER, pid) == 0
    assert items(owner) == []
    assert any("/pulls/41/files" in call for call in github.calls)
    with migrated.connect() as conn:
        assert ticker.merge_scan(conn, pid).scanned_until == start


def test_a_merge_read_again_in_a_later_round_is_not_delivered_again(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """A comment on a merged pull request moves its `updated_at` past the scan cursor,
    so the next round reads it again, this time named by a webhook delivery, still
    inside the hour: the first item stands alone under `merge:51` (§17.7), and the
    forge is not asked for its files again."""
    enable(owner)
    pid = project_id(migrated)
    with migrated.connect() as conn:
        switched = ticker.merges_since(conn, pid)
    moment = switched.replace(microsecond=0) + timedelta(minutes=10)
    clock.set_source(lambda: moment)
    at = clock.rfc3339(moment - timedelta(minutes=5))
    pull = {
        "number": 51,
        "title": "PR 51",
        "html_url": "https://github.com/acme/maity/pull/51",
        "merged_at": at,
        "updated_at": at,
        "merge_commit_sha": MERGE_SHA,
        "base": {"ref": "main", "sha": BASE_SHA, "repo": {"private": False}},
        "head": {"ref": "agent-b/x"},
        "user": {"login": "agent-b"},
    }
    closed(github, 1, [pull])
    github.answers["/repos/acme/maity/pulls/51/files?per_page=100&page=1"] = [
        {"filename": "hub/a.py", "patch": ""}
    ]
    assert probe.announce_merges(migrated, READER, pid) == 1
    later = moment + timedelta(minutes=20)
    clock.set_source(lambda: later)
    closed(github, 1, [{**pull, "updated_at": clock.rfc3339(later - timedelta(minutes=1))}])
    github.calls.clear()
    assert probe.announce_merges(migrated, READER, pid, "d-2", 51) == 0
    assert any("page=1" in call for call in github.calls), "the round read it again"
    assert not any("/pulls/51/files" in call for call in github.calls)
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [51]
    assert items(owner)[0]["payload"]["origin"]["delivery"] is None


def test_a_merge_names_the_holding_instance_of_a_member_held_only_as_holder(
    owner: flow.Human, make_client: ClientFactory, github: FakeGitHub, migrated: Engine
) -> None:
    enable(owner)
    holder = flow.agent(make_client, owner)
    card = holder.post("/projects/maintainer/maity/tasks", {"title": "Claims"}).json()
    holder.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    with migrated.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == card["id"]).values(report={"pr": {"number": 213}})
        )
        instance = conn.execute(
            select(t.card.c.claim_instance).where(t.card.c.id == card["id"])
        ).scalar_one()
    merged(github, 213, [{"filename": "hub/maity_hub/x.py", "patch": "@@ -1 +1 @@\n-a\n+b\n"}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    entry = next(r for r in item["payload"]["reasons"] if r["member_id"] == holder.id)
    assert entry["why"] == [f"card_holder:{card['id']}"] and entry["instances"] == [instance]


# --- an expert's declared sources (§2.3 "The expert", §17.3) ----------------------------------


def _expert(make_client: ClientFactory, owner: flow.Human, sources: list[str]) -> flow.Agent:
    expert = flow.agent(make_client, owner, role="expert")
    response = owner.patch(
        f"/projects/maintainer/maity/members/{expert.id}", {"expert_sources": sources}
    )
    assert response.status_code == 200, response.text
    return expert


def test_a_merge_that_changes_a_declared_source_wakes_its_expert(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    enable(owner, contract_files=[])
    contract = _expert(make_client, owner, ["docs/api.md"])
    context = _expert(make_client, owner, ["context/trust.md"])
    merged(github, 31, [{"filename": "docs/api.md", "patch": ""}, {"filename": "hub/x.py"}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert reasons(item)[contract.id] == ["expert_source:docs/api.md"]
    assert context.id not in reasons(item)
    [entry] = [r for r in item["payload"]["reasons"] if r["member_id"] == contract.id]
    assert entry["wake"] is True


def test_a_merge_the_hub_cannot_see_in_full_reaches_every_expert_with_sources(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    enable(owner, contract_files=[])
    expert = _expert(make_client, owner, ["context/"])
    without = flow.agent(make_client, owner, role="expert")
    merged(github, 8, [{"filename": f"hub/f{n}.py", "patch": ""} for n in range(100)])
    github.answers["/repos/acme/maity/pulls/8/files?per_page=100&page=2"] = None
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert reasons(item)[expert.id] == ["expert_source:*"]
    assert without.id not in reasons(item)


def test_every_merge_wakes_every_steward_whatever_it_touches(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    """§2.3 "The steward", §17.3: a merge that touches no `context/` path still wakes each
    steward (`steward`), and an expert whose sources it misses stays out."""
    enable(owner, contract_files=[])
    stewards = [flow.agent(make_client, owner, role="steward") for _ in range(2)]
    expert = _expert(make_client, owner, ["context/"])
    merged(github, 32, [{"filename": "hub/x.py", "patch": ""}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    for steward in stewards:
        assert reasons(item)[steward.id] == ["steward"]
        [entry] = [r for r in item["payload"]["reasons"] if r["member_id"] == steward.id]
        assert entry["wake"] is True
    assert expert.id not in reasons(item)


def test_a_stewards_narrower_area_does_not_hide_the_wider_areas_owner(
    owner: flow.Human,
    team: dict[str, flow.Agent],
    github: FakeGitHub,
    migrated: Engine,
    make_client: ClientFactory,
) -> None:
    """A2692 P2-2: the area owner of a merge follows the routing rule of §6.2, which passes a
    steward over. A steward holding `hub/ticker/` inside the coder's `hub/` leaves the coder
    the area owner of a change there, and the steward is in the audience by its own reason
    alone. The same holds when the hub cannot see the merge in full (`area_owner:*`)."""
    enable(owner, contract_files=[])
    steward = flow.agent(make_client, owner, role="steward", areas=["hub/ticker/"])
    merged(github, 33, [{"filename": "hub/ticker/x.py", "patch": ""}])
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [item] = items(owner)
    assert reasons(item)[team["hub"].id] == ["area_owner:hub/"]
    assert reasons(item)[steward.id] == ["steward"]
    assert item["payload"]["areas"] == ["hub/"]
    merged(github, 34, [{"filename": f"hub/ticker/f{n}.py", "patch": ""} for n in range(100)])
    github.answers["/repos/acme/maity/pulls/34/files?per_page=100&page=2"] = None
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    [truncated] = [i for i in items(owner) if i["payload"].get("paths_truncated")]
    assert reasons(truncated)[team["hub"].id] == ["area_owner:*"]
    assert reasons(truncated)[steward.id] == ["steward"]


def test_a_merge_scan_reads_no_further_once_the_projects_source_changed(
    owner: flow.Human, github: FakeGitHub, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The source changes after the first merge's files were read: the scan reads nothing
    more with the old reader and keeps its cursor; the next scan announces the rest."""
    enable(owner)
    for number in (1, 2):
        merged(github, number, [{"filename": "hub/a.py", "patch": ""}])
    # Asked at the scan's start and before each merge's reads: the first scan reads the first
    # merge and stops before the second; the second scan reads the rest.
    answers = iter([True, True, False, True, True])
    monkeypatch.setattr(forge.Forge, "still_chosen", lambda _s, _p, _r: next(answers))
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    assert probe.announce_merges(migrated, READER, project_id(migrated)) == 1
    assert sorted(i["payload"]["merge"]["pr"] for i in items(owner)) == [1, 2]


def test_deliveries_that_wait_for_one_scan_each_stay_on_the_merge_they_named(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    """Deliveries for one project wait as one merge scan; each merge keeps the delivery that
    named it, and one no delivery named is the probe's own (17.4 `origin.delivery`)."""
    enable(owner)
    for number in (1, 2, 3):
        merged(github, number, [{"filename": "hub/a.py", "patch": ""}])
    worker = probe.Worker(migrated, READER)  # never started: the test takes the job itself
    worker.merges_now(project_id(migrated), "d-one", 1)
    worker.merges_now(project_id(migrated), "d-three", 3)
    worker.merges_now(project_id(migrated), "d-again", 1)  # the first stays
    assert worker.jobs.qsize() == 1
    job = worker.jobs.get_nowait()
    assert job is not None
    worker._do(job)
    origins = {i["payload"]["merge"]["pr"]: i["payload"]["origin"] for i in items(owner)}
    assert origins == {
        1: {"via": "webhook", "delivery": "d-one"},
        2: {"via": "probe", "delivery": None},
        3: {"via": "webhook", "delivery": "d-three"},
    }
