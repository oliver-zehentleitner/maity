"""docs/api.md 17.4.1 "The merge scan", 17.2 to 17.4: a GitLab project's merges in the ticker,
and the deploy read of its `Deployment Hook`.

GitLab is faked at `outbound.read` as in `test_gitlab_probe` (`Lab`), with paged lists and raw
files beside its answers. The project's token is set through `PUT .../forge/token`, checked by
the real `gitlab.read_token` against the same fake. The source holds no character outside
ASCII: the em dash and the section sign of the item's text are `DASH` and `SECTION`."""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, insert, select, update

from maity_hub import (
    clock,
    events,
    forge,
    forge_access,
    forge_webhook,
    gitlab_probe,
    outbound,
    probe,
    ticker,
)
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory
from tests.test_forge_project_token import HOST, KEY, TOKEN, URL
from tests.test_forge_webhook import UUID, deployment, gitlab, hook_secret, mr
from tests.test_gitlab_probe import BASE, HOSTS, OWN_ID, Lab, P, _set_token, reader, token_row
from tests.test_probe import SHA
from tests.test_ticker_merges import (
    BASE_SHA,
    CONTRACT_AFTER,
    CONTRACT_BEFORE,
    MERGE_SHA,
    PATCH,
    enable,
    items,
    project_id,
    reasons,
)

AT = "2099-01-01T10:00:00Z"  # after the switch-on, and never more than an hour past
DASH = chr(0x2014)  # EM DASH, as the item's text has it
SECTION = chr(0xA7)  # SECTION SIGN
HOOK = f"/api/v1{BASE}/forge/webhook"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(settings, secret_key=KEY, forge_hosts=HOSTS)


@pytest.fixture(autouse=True)
def no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)


class ScanLab(Lab):
    """`Lab` with a list's pages by number (`pages[(path, page)] = (items, next page)`) and raw
    files (an answer of bytes, refused `too_large` past the read's cap as `outbound` does)."""

    def __init__(self) -> None:
        super().__init__()
        self.pages: dict[tuple[str, int], tuple[list[dict[str, Any]], str]] = {}

    def __call__(self, url: str, **kwargs: Any) -> outbound.Answer:
        path = url.split("/api/v4", 1)[1]
        bare, _, query = path.partition("?")
        found = self.answers.get(path)
        page = int(urllib.parse.parse_qs(query).get("page", ["0"])[0])
        if not isinstance(found, bytes) and (bare, page) not in self.pages:
            return super().__call__(url, **kwargs)
        assert kwargs["host"] == HOST and kwargs["redirects"] == 0
        self.sent.append((path, kwargs["headers"]["PRIVATE-TOKEN"]))
        if self.during is not None:
            self.during(path)
        if isinstance(found, bytes):
            if len(found) > kwargs["cap"]:
                raise outbound.Refused("too_large", answered=(200, {}))
            return outbound.Answer(200, {}, found)
        listed, following = self.pages[(bare, page)]
        return outbound.Answer(200, {"x-next-page": following}, json.dumps(listed).encode())

    def merged(self, *requests: dict[str, Any]) -> None:
        """The merged list, one page."""
        self.answers[f"{P}/merge_requests"] = list(requests)

    def diffs(self, iid: int, files: Any, count: Any = ...) -> None:
        """The merge request's diffs in one page (or a bare status), and its `changes_count`:
        by default the number of entries (a list GitLab gave whole), else `count`; None
        leaves it out."""
        self.answers[f"{P}/merge_requests/{iid}/diffs"] = files
        if isinstance(files, list):
            self.count(iid, str(len(files)) if count is ... else count)

    def count(self, iid: int, count: str | None) -> None:
        mr = {k: v for k, v in self.mr_of(iid).items() if k != "changes_count"}
        self.answers[f"{P}/merge_requests/{iid}"] = (
            mr if count is None else {**mr, "changes_count": count}
        )

    def base(self, iid: int, sha: str) -> None:
        self.answers[f"{P}/merge_requests/{iid}"] = {
            **self.mr_of(iid),
            "diff_refs": {"base_sha": sha},
        }

    def mr_of(self, iid: int) -> dict[str, Any]:
        found = self.answers.get(f"{P}/merge_requests/{iid}")
        return dict(found) if isinstance(found, dict) else {"iid": iid}

    def raw(self, path: str, sha: str, data: bytes) -> None:
        quoted = urllib.parse.quote(path, safe="")
        self.answers[f"{P}/repository/files/{quoted}/raw?ref={sha}"] = data


def merged_mr(
    iid: int,
    *,
    at: str = AT,
    title: str | None = None,
    source: int | None = OWN_ID,
    branch: str = "agent-b/x",
    target: str = "main",
) -> dict[str, Any]:
    return {
        "iid": iid,
        "state": "merged",
        "title": title or f"MR {iid}",
        "merged_at": at,
        "merge_commit_sha": MERGE_SHA,
        "sha": SHA,
        "target_branch": target,
        "source_branch": branch,
        "source_project_id": source,
        "target_project_id": OWN_ID,
        "author": {"username": "agent-b"},
    }


def diff(path: str, patch: str = "@@ -1 +1 @@\n-a\n+b\n", **extra: Any) -> dict[str, Any]:
    return {"old_path": path, "new_path": path, "diff": patch, **extra}


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> ScanLab:
    fake = ScanLab()
    monkeypatch.setattr(outbound, "read", fake)
    return fake


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, lab: ScanLab) -> flow.Human:
    """The namespace owner of a confirmed GitLab project with its token, the ticker on."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL, "default_branch": "main"})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(
                repository_owner_confirmed=True, repository_confirmed_by=owner.id
            )
        )
    _set_token(owner, lab)
    enable(owner)
    return owner


def scan(engine: Engine, delivery: str | None = None, named: int | None = None) -> int:
    return probe.announce_merges(engine, reader(engine), project_id(engine), delivery, named)


def cursor(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.ticker_source)).one()


def sent_after_the_list(lab: ScanLab) -> list[str]:
    return [p for p in lab.paths() if p not in (P, f"{P}/merge_requests")]


# --- announcing ---------------------------------------------------------------------------------


def test_a_merged_merge_request_is_announced_as_the_contract_says(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8, title='hub: a "quoted" title'))
    lab.diffs(8, [diff("hub/a.py"), diff("README.md")])
    assert scan(migrated) == 1
    [item] = items(owner)
    payload = item["payload"]
    assert payload["text"] == (
        f'!8 "hub: a \\"quoted\\" title" by agent-b {DASH} merged into main; touches /'
    )
    assert payload["url"] == f"{URL}/-/merge_requests/8"
    assert payload["dedupe_key"] == "merge:8"
    assert payload["origin"] == {"via": "probe", "delivery": None}
    assert item["subject"] == {"type": "pull_request", "id": "8"}
    assert payload["merge"] == {
        "pr": 8,
        "title": 'hub: a "quoted" title',
        "merge_sha": MERGE_SHA,
        "base": "main",
        "merged_at": AT,
        "author": "agent-b",
        "public": False,
    }
    assert (payload["paths"], payload["paths_total"], payload["paths_truncated"]) == (
        ["hub/a.py", "README.md"],
        2,
        False,
    )
    # The project's own token only, to the project's own host; the list newest update first.
    assert {token for _, token in lab.sent} == {TOKEN}
    [listed] = [path for path, _ in lab.sent if path.startswith(f"{P}/merge_requests?")]
    query = urllib.parse.parse_qs(listed.split("?", 1)[1])
    assert (query["state"], query["target_branch"], query["sort"]) == (
        ["merged"],
        ["main"],
        ["desc"],
    )
    # Announced once: a second scan finds the dedupe key and reads no files again.
    lab.sent.clear()
    assert scan(migrated) == 0
    assert f"{P}/merge_requests/8/diffs" not in lab.paths()


def test_a_merge_into_another_branch_or_before_the_switch_on_is_no_item(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    before = clock.rfc3339(cursor(migrated).merges_since - timedelta(minutes=1))
    lab.merged(
        merged_mr(8, target="release"),
        merged_mr(9, at=before),
        {**merged_mr(10), "merged_at": None},
    )
    assert scan(migrated) == 0
    assert items(owner) == []
    assert sent_after_the_list(lab) == []


@pytest.mark.parametrize(
    ("visibility", "public"),
    [("public", True), ("internal", False), ("private", False), (None, False)],
)
def test_merge_public_is_true_only_for_gitlabs_public(
    owner: flow.Human, lab: ScanLab, migrated: Engine, visibility: str | None, public: bool
) -> None:
    lab.answers[P] = {**lab.answers[P], "visibility": visibility}
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["merge"]["public"] is public


def test_a_github_merge_keeps_its_hash_sign() -> None:
    merge = ticker.Merge(8, "t", None, None, "main", AT, None, None, [], False)
    assert merge.sign == "#"


# --- the contract's sections (17.3) -------------------------------------------------------------


def test_the_contracts_sections_are_read_at_the_merge_and_at_the_diffs_base(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("docs/api.md", PATCH)])
    lab.base(8, BASE_SHA)
    lab.raw("docs/api.md", MERGE_SHA, CONTRACT_AFTER.encode())
    lab.raw("docs/api.md", BASE_SHA, CONTRACT_BEFORE.encode())
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert payload["contract"] == {"sections": ["6.5", "13"], "sections_unknown": False}
    assert payload["text"].endswith(f"docs/api.md ({SECTION}6.5, {SECTION}13)")
    # The merge request is read once: for its count, its diff base kept from that read.
    assert lab.paths().count(f"{P}/merge_requests/8") == 1


def test_a_merge_without_the_contract_reads_no_file(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """The diffs, and the merge request for its count of changed files: nothing else."""
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert sent_after_the_list(lab) == [f"{P}/merge_requests/8/diffs", f"{P}/merge_requests/8"]


def test_a_base_file_gitlab_does_not_have_leaves_deleted_lines_unknown(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """GitLab names the diff's base, but the contract file is not there (a 404): its deleted
    lines have no file to be read in, so the sections are unknown, not the added ones alone."""
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("docs/api.md", PATCH)])
    lab.base(8, BASE_SHA)
    lab.raw("docs/api.md", MERGE_SHA, CONTRACT_AFTER.encode())
    assert scan(migrated) == 1
    contract = items(owner)[0]["payload"]["contract"]
    assert contract == {"sections": [], "sections_unknown": True}


def test_a_contract_file_the_merge_adds_names_its_sections_without_a_base(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """A new file: additions only, nothing at the base. Every changed line is in the file at
    the merge, so the sections are known."""
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("docs/api.md", "@@ -0,0 +1,3 @@\n+## 6. Projects\n+\n+text\n")])
    lab.base(8, BASE_SHA)
    lab.raw("docs/api.md", MERGE_SHA, b"## 6. Projects\n\ntext\n")
    assert scan(migrated) == 1
    contract = items(owner)[0]["payload"]["contract"]
    assert contract == {"sections": ["6"], "sections_unknown": False}


@pytest.mark.parametrize(
    "case", ["over 1 MiB", "diff too large", "diff collapsed", "empty diff", "no base"]
)
def test_sections_the_hub_cannot_tell_are_unknown(
    owner: flow.Human, lab: ScanLab, migrated: Engine, case: str
) -> None:
    lab.merged(merged_mr(8))
    extra = {"too_large": True} if case == "diff too large" else {}
    extra = {"collapsed": True} if case == "diff collapsed" else extra
    lab.diffs(8, [diff("docs/api.md", "" if case == "empty diff" else PATCH, **extra)])
    if case != "no base":
        lab.base(8, BASE_SHA)
    after = b"## 6. x\n" * (ticker.CONTRACT_CAP // 8 + 1) if case == "over 1 MiB" else b"## 6. x\n"
    lab.raw("docs/api.md", MERGE_SHA, after)
    lab.raw("docs/api.md", BASE_SHA, CONTRACT_BEFORE.encode())
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["contract"] == {"sections": [], "sections_unknown": True}


def test_the_diff_base_is_asked_at_most_once_per_merge_request(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """Two contract files and a merge request GitLab names no base for: one read of the merge
    request, both files' sections unknown."""
    enable(owner, contract_files=["docs/api.md", "docs/cli.md"])
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("docs/api.md", PATCH), diff("docs/cli.md", PATCH)])
    assert scan(migrated) == 1
    assert lab.paths().count(f"{P}/merge_requests/8") == 1
    contract = items(owner)[0]["payload"]["contract"]
    assert contract == {"sections": [], "sections_unknown": True}


def test_no_diff_base_is_asked_without_a_merge_sha(
    owner: flow.Human, lab: ScanLab, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab.merged({**merged_mr(8), "merge_commit_sha": None, "squash_commit_sha": None, "sha": None})
    lab.diffs(8, [diff("docs/api.md", PATCH)])
    lab.base(8, BASE_SHA)
    asked: list[int] = []
    real = gitlab_probe.Reader.merge_base

    def counted(self: gitlab_probe.Reader, number: int) -> str | None:
        asked.append(number)
        return real(self, number)

    monkeypatch.setattr(gitlab_probe.Reader, "merge_base", counted)
    assert scan(migrated) == 1
    assert asked == []
    contract = items(owner)[0]["payload"]["contract"]
    assert contract == {"sections": [], "sections_unknown": True}


def test_a_contract_file_of_exactly_one_mib_is_read(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("docs/api.md", PATCH)])
    lab.base(8, BASE_SHA)
    after = CONTRACT_AFTER.encode()
    lab.raw("docs/api.md", MERGE_SHA, after + b"\n" * (ticker.CONTRACT_CAP - len(after)))
    lab.raw("docs/api.md", BASE_SHA, CONTRACT_BEFORE.encode())
    assert scan(migrated) == 1
    contract = items(owner)[0]["payload"]["contract"]
    assert contract == {"sections": ["6.5", "13"], "sections_unknown": False}


# --- paths and truncation (17.3) ----------------------------------------------------------------


def _paged(lab: ScanLab, iid: int, count: int) -> None:
    pages = [list(range(start, min(start + 100, count))) for start in range(0, count, 100)]
    diffs = f"{P}/merge_requests/{iid}/diffs"
    for number, names in enumerate(pages, start=1):
        following = str(number + 1) if number < len(pages) else ""
        lab.pages[(diffs, number)] = ([diff(f"hub/f{n}.py") for n in names], following)
    lab.count(iid, str(count))


@pytest.mark.parametrize(
    ("count", "total", "truncated"),
    [(250, 250, False), (300, 300, False), (301, 300, True), (400, 300, True)],
)
def test_paths_are_read_up_to_300_and_more_is_truncated(
    owner: flow.Human,
    make_client: ClientFactory,
    lab: ScanLab,
    migrated: Engine,
    count: int,
    total: int,
    truncated: bool,
) -> None:
    hub = flow.agent(make_client, owner, areas=["hub/"])
    docs = flow.agent(make_client, owner, areas=["docs/"])
    lab.merged(merged_mr(8))
    _paged(lab, 8, count)
    assert scan(migrated) == 1
    [item] = items(owner)
    payload = item["payload"]
    assert (payload["paths_total"], payload["paths_truncated"]) == (total, truncated)
    assert len(payload["paths"]) == 50
    why = reasons(item)
    if truncated:  # more reach, never less: every area's owner (17.3)
        assert why[hub.id] == ["area_owner:*"] and why[docs.id] == ["area_owner:*"]
    else:
        assert why[hub.id] == ["area_owner:hub/"] and docs.id not in why
    # No page past the cap is read.
    assert f"{P}/merge_requests/8/diffs?per_page=100&page=4" not in [p for p, _ in lab.sent]


def test_a_diff_list_gitlab_does_not_give_is_truncated(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """No list of the diffs (an older GitLab answers 404), or an entry that names no path."""
    lab.merged(merged_mr(8), merged_mr(9))
    lab.diffs(9, [diff("hub/a.py"), {"old_path": "x", "diff": ""}])
    assert scan(migrated) == 2
    found = {i["payload"]["merge"]["pr"]: i["payload"] for i in items(owner)}
    assert (found[8]["paths"], found[8]["paths_truncated"]) == ([], True)
    assert (found[9]["paths"], found[9]["paths_truncated"]) == (["hub/a.py"], True)


def test_a_rename_touches_both_paths(owner: flow.Human, lab: ScanLab, migrated: Engine) -> None:
    lab.merged(merged_mr(8))
    lab.diffs(
        8, [{"old_path": "cli/a.py", "new_path": "hub/a.py", "renamed_file": True, "diff": ""}]
    )
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["paths"] == ["hub/a.py", "cli/a.py"]


def _diff_reads(lab: ScanLab, iid: int = 8) -> int:
    return lab.paths().count(f"{P}/merge_requests/{iid}/diffs")


def _endless(lab: ScanLab, entries: Any, pages: int = 50) -> None:
    """Pages that each name the next one, far past any bound the read should keep; `entries`
    is a page's list, or a function of the page's number that makes it."""
    diffs = f"{P}/merge_requests/8/diffs"
    for number in range(1, pages + 1):
        listed = entries(number) if callable(entries) else entries
        lab.pages[(diffs, number)] = (listed, str(number + 1))


def test_an_empty_page_that_names_a_next_one_ends_the_read_truncated(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8))
    _endless(lab, [])
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths"], payload["paths_truncated"]) == ([], True)
    assert _diff_reads(lab) == 1


def test_entries_without_a_path_count_toward_the_cap(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """Pages of 100 entries that name no path, each naming a next page: three pages reach the
    300 the read takes, and it ends there, incomplete."""
    lab.merged(merged_mr(8))
    _endless(lab, [{"old_path": "x", "diff": ""}] * 100)
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths"], payload["paths_truncated"]) == ([], True)
    assert _diff_reads(lab) == 3


def test_the_diff_pages_are_bounded_whatever_gitlab_names(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """One entry a page, each page naming the next: the read stops at its page bound."""
    lab.merged(merged_mr(8))
    _endless(lab, lambda number: [diff(f"hub/f{number}.py")])
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths_total"], payload["paths_truncated"]) == (10, True)
    assert _diff_reads(lab) == gitlab_probe.DIFF_PAGES == 10


@pytest.mark.parametrize(
    ("size", "reads", "total", "truncated"),
    [(50, 6, 300, False), (30, 10, 300, False), (20, 10, 200, True)],
)
def test_a_proxys_shorter_pages_are_read_up_to_the_page_bound(
    owner: flow.Human,
    lab: ScanLab,
    migrated: Engine,
    size: int,
    reads: int,
    total: int,
    truncated: bool,
) -> None:
    """A proxy that cuts GitLab's pages to `size` entries: 300 paths are read in full down to
    30 a page; below that the bound leaves the list incomplete."""
    lab.merged(merged_mr(8))
    diffs = f"{P}/merge_requests/8/diffs"
    count = 300
    pages = [list(range(start, min(start + size, count))) for start in range(0, count, size)]
    for number, names in enumerate(pages, start=1):
        following = str(number + 1) if number < len(pages) else ""
        lab.pages[(diffs, number)] = ([diff(f"hub/f{n}.py") for n in names], following)
    lab.count(8, "300")
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths_total"], payload["paths_truncated"]) == (total, truncated)
    assert _diff_reads(lab) == reads


@pytest.mark.parametrize(
    ("count", "truncated"),
    [
        ("50", False),  # the list GitLab gave is the whole merge
        ("75", True),  # GitLab's diff limits cut the list: its last page ends early
        ("1000+", True),  # GitLab's own form for a count over its limit
        (None, True),  # no count: completeness cannot be told
        ("", True),
        ("49", True),  # another number than the entries seen
        ("5" + chr(0x663), True),  # a digit outside ASCII is no number the hub reads
    ],
    ids=["equal", "more", "over the limit", "missing", "empty", "fewer", "non-ascii digit"],
)
def test_a_list_below_the_cap_is_complete_only_when_the_merge_request_counts_it(
    owner: flow.Human, lab: ScanLab, migrated: Engine, count: str | None, truncated: bool
) -> None:
    """GitLab cuts a merge request's diffs short at the instance's diff limits and the pages
    simply end; only the merge request's own `changes_count` says the list is whole."""
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff(f"hub/f{n}.py") for n in range(50)], count=count)
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths_total"], payload["paths_truncated"]) == (50, truncated)
    assert lab.paths().count(f"{P}/merge_requests/8") == 1


def test_a_list_cut_at_the_cap_reads_no_count(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """Past the cap the list is incomplete anyway: no read of the merge request for its count."""
    lab.merged(merged_mr(8))
    _paged(lab, 8, 400)
    assert scan(migrated) == 1
    assert f"{P}/merge_requests/8" not in lab.paths()


# --- a fork's merge request ---------------------------------------------------------------------


@pytest.mark.parametrize("source", [OWN_ID, 99, None])
def test_only_the_projects_own_branch_links_a_card_by_its_checkpoint(
    owner: flow.Human, make_client: ClientFactory, lab: ScanLab, migrated: Engine, source: Any
) -> None:
    """A fork's branch of the same name is another branch (17.3 "Linked cards"); a merge
    request whose source GitLab does not name is not taken for the project's own either."""
    agent = flow.agent(make_client, owner)
    card = agent.post(f"{BASE}/tasks", {"title": "x"}).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card["id"])
            .values(checkpoint={"branch": "agent-b/x"})
        )
    lab.merged(merged_mr(8, source=source))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["tasks"] == ([card["id"]] if source == OWN_ID else [])


def test_a_forks_merge_request_linked_by_its_report_is_announced(
    owner: flow.Human, make_client: ClientFactory, lab: ScanLab, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    card = agent.post(f"{BASE}/tasks", {"title": "x"}).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.card).where(t.card.c.id == card["id"]).values(report={"pr": {"number": 8}})
        )
    lab.merged(merged_mr(8, source=99))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["tasks"] == [card["id"]]


def test_a_project_id_that_is_a_boolean_names_no_own_branch(
    owner: flow.Human, make_client: ClientFactory, lab: ScanLab, migrated: Engine
) -> None:
    """`id: true` against `source_project_id: 1`: `True == 1` in Python, yet neither is the
    other's project, so the checkpoint names no head of this merge."""
    agent = flow.agent(make_client, owner)
    card = agent.post(f"{BASE}/tasks", {"title": "x"}).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card["id"])
            .values(checkpoint={"branch": "agent-b/x"})
        )
    lab.answers[P] = {**lab.answers[P], "id": True}
    lab.merged(merged_mr(8, source=1))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert items(owner)[0]["payload"]["tasks"] == []


# --- the one-hour rule and the cursor (17.4) ----------------------------------------------------


def test_a_missed_merge_older_than_an_hour_is_discarded_and_the_cursor_moves(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    now = clock.now()
    with migrated.begin() as conn:
        conn.execute(update(t.ticker_source).values(merges_since=now - timedelta(hours=3)))
    old = clock.rfc3339(now - timedelta(hours=2))
    recent = clock.rfc3339(now - timedelta(minutes=59))
    lab.merged(merged_mr(8, at=old), merged_mr(9, at=recent))
    lab.diffs(8, [diff("hub/a.py")])
    lab.diffs(9, [diff("hub/b.py")])
    assert scan(migrated) == 1
    assert [i["payload"]["merge"]["pr"] for i in items(owner)] == [9]
    assert f"{P}/merge_requests/8/diffs" not in lab.paths(), "no read for a discarded merge"
    assert cursor(migrated).scanned_until is not None


@pytest.mark.parametrize("answer", [503, 429, 403], ids=["down", "rate limited", "403"])
def test_a_list_gitlab_does_not_answer_writes_nothing_and_keeps_the_cursor(
    owner: flow.Human, lab: ScanLab, migrated: Engine, answer: int
) -> None:
    lab.answers[f"{P}/merge_requests"] = answer
    with pytest.raises(forge.ForgeUnavailableError) as failed:
        scan(migrated)
    assert not isinstance(failed.value, forge.NotCoveredError)
    assert failed.value.rate_limited is (answer == 429)
    assert items(owner) == []
    assert cursor(migrated).scanned_until is None
    assert token_row(migrated).last_result == "ok", "only a 401 rejects the token"
    if answer == 429:
        return  # the token's budget is held until its reset
    # Once GitLab answers again, the scan writes and the cursor moves.
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("hub/a.py")])
    assert scan(migrated) == 1
    assert cursor(migrated).scanned_until is not None


def test_a_merged_list_gitlab_does_not_give_keeps_the_cursor(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    """A 404 on the list of merge requests is no empty list: the cursor stays where it was, so
    the merges behind it are read once GitLab lists them again. A 200 with `[]` moves it."""
    with pytest.raises(forge.ForgeUnavailableError) as failed:
        scan(migrated)  # the project answers; its merged list is not there
    assert not isinstance(failed.value, forge.NotCoveredError)
    assert cursor(migrated).scanned_until is None
    lab.merged()
    assert scan(migrated) == 0
    assert cursor(migrated).scanned_until is not None


def test_an_entry_with_an_empty_path_makes_the_list_incomplete(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("hub/a.py"), {"old_path": "", "new_path": "", "diff": ""}])
    assert scan(migrated) == 1
    payload = items(owner)[0]["payload"]
    assert (payload["paths"], payload["paths_truncated"]) == (["hub/a.py"], True)


def test_a_file_list_gitlab_does_not_answer_keeps_the_cursor(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged(merged_mr(8))
    lab.diffs(8, 502)
    with pytest.raises(forge.ForgeUnavailableError):
        scan(migrated)
    assert items(owner) == []
    assert cursor(migrated).scanned_until is None


def test_a_project_gitlab_no_longer_shows_is_no_grant_and_keeps_the_cursor(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.answers.pop(P)  # a 404: the token does not see the project
    with pytest.raises(forge.NotCoveredError) as refused:
        scan(migrated)
    assert refused.value.reason == "no_grant"
    assert lab.paths() == [P]
    assert cursor(migrated).scanned_until is None


def test_a_scan_cut_at_its_page_bound_goes_on_from_the_next_page(
    owner: flow.Human, lab: ScanLab, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound of pages per round (20 on GitHub as on GitLab), here one: the first round
    keeps its page and leaves the cursor; the next one goes on from page 2 and moves it."""
    listed = f"{P}/merge_requests"
    lab.pages[(listed, 1)] = ([merged_mr(8)], "2")
    lab.pages[(listed, 2)] = ([merged_mr(9)], "")
    lab.diffs(8, [diff("hub/a.py")])
    lab.diffs(9, [diff("hub/b.py")])
    pid = project_id(migrated)
    gl = reader(migrated).for_project(pid).gitlab
    real = type(gl).merged_pulls
    monkeypatch.setattr(
        type(gl), "merged_pulls", lambda self, *args, **kwargs: real(self, *args, **kwargs, pages=1)
    )
    assert scan(migrated) == 1
    assert (cursor(migrated).resume_page, cursor(migrated).scanned_until) == (2, None)
    assert scan(migrated) == 1
    assert cursor(migrated).resume_page is None and cursor(migrated).scanned_until is not None
    assert sorted(i["payload"]["merge"]["pr"] for i in items(owner)) == [8, 9]


# --- the grant: no token, a 401, re-asked before every request ----------------------------------


def test_without_a_token_nothing_is_scanned_and_nothing_sent(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    assert owner.delete(f"{BASE}/forge/token").status_code == 200
    lab.merged(merged_mr(8))
    assert scan(migrated) == 0
    probe.merge_sweep(migrated, reader(migrated))
    assert lab.sent == [] and items(owner) == []


@pytest.mark.parametrize(
    "hosts", [(), ((HOST, "gitea"),)], ids=["host not listed", "listed as another kind"]
)
def test_a_host_not_read_as_gitlab_is_not_scanned(
    owner: flow.Human, lab: ScanLab, migrated: Engine, hosts: tuple[tuple[str, str], ...]
) -> None:
    lab.merged(merged_mr(8))
    fg = forge.Forge(None, access=forge_access.ForgeAccess(migrated, None, KEY, frozenset(), hosts))
    assert probe.announce_merges(migrated, fg, project_id(migrated)) == 0
    probe.merge_sweep(migrated, fg)
    assert lab.sent == [] and items(owner) == []


def test_a_401_rejects_the_token_and_nothing_is_sent_after(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.answers[f"{P}/merge_requests"] = 401
    with pytest.raises(forge.NotCoveredError) as refused:
        scan(migrated)
    assert refused.value.reason == "token_rejected"
    assert token_row(migrated).last_result == "rejected"
    assert cursor(migrated).scanned_until is None
    sent = len(lab.sent)
    assert scan(migrated) == 0
    probe.merge_sweep(migrated, reader(migrated))
    assert len(lab.sent) == sent


@pytest.mark.parametrize(
    "removed_at", [P, f"{P}/merge_requests"], ids=["during the project read", "during the list"]
)
def test_the_grant_is_asked_again_before_every_request(
    owner: flow.Human, lab: ScanLab, migrated: Engine, removed_at: str
) -> None:
    """The token is removed while GitLab answers the project read that opens the scan: the
    list, the next request of the same read, is not sent; removed while GitLab answers the
    list, no file is read with it (the scan sees its source changed before the merge's reads,
    `Forge.still_chosen`, and stops there, its cursor kept)."""
    lab.merged(merged_mr(8))
    lab.diffs(8, [diff("hub/a.py")])

    def remove(path: str) -> None:
        if path.split("?")[0] == removed_at:
            with migrated.begin() as conn:
                conn.execute(delete(t.forge_project_token))

    lab.during = remove
    if removed_at == P:
        with pytest.raises(forge.NotCoveredError) as refused:
            scan(migrated)
        assert refused.value.reason == "no_grant"
    else:
        assert scan(migrated) == 0
    assert lab.paths() == ([P] if removed_at == P else [P, f"{P}/merge_requests"])
    assert items(owner) == [] and cursor(migrated).scanned_until is None


# --- the round across projects ------------------------------------------------------------------


def _second_gitlab_project(owner: flow.Human, lab: ScanLab, migrated: Engine) -> str:
    """`acme/gadget` on the same host, with its own token, the ticker on."""
    url = f"https://{HOST}/acme/gadget"
    flow.project(owner, "gadget", repository={"url": url, "default_branch": "main"})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.slug == "gadget")
            .values(repository_owner_confirmed=True, repository_confirmed_by=owner.id)
        )
    lab.answers["/projects/acme%2Fgadget"] = {
        "id": OWN_ID,
        "path_with_namespace": "acme/gadget",
        "visibility": "private",
        "permissions": {"project_access": {"access_level": 20}},
    }
    put = owner.client.put(
        "/api/v1/projects/maintainer/gadget/forge/token",
        json={"token": TOKEN, "url": url},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert put.status_code == 200, put.text
    response = owner.patch(
        "/projects/maintainer/gadget", {"settings": {"ticker": {"enabled": True}}}
    )
    assert response.status_code == 200, response.text
    with migrated.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == "gadget")
        ).scalar_one()
    return found


@pytest.mark.parametrize("rate_limited", [False, True])
def test_a_gitlab_scan_that_fails_ends_only_its_own_part_of_the_round(
    owner: flow.Human,
    lab: ScanLab,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    rate_limited: bool,
) -> None:
    """A GitLab host down leaves its projects out of the merge round; a spent budget only the
    project whose token it is. A GitHub project's scan still runs either way."""
    widget = project_id(migrated)
    gadget = _second_gitlab_project(owner, lab, migrated)
    flow.project(owner, "hubby", repository={"url": "https://github.com/acme/hubby"})
    with migrated.connect() as conn:
        hubby = conn.execute(select(t.project.c.id).where(t.project.c.slug == "hubby")).scalar_one()
    with migrated.begin() as conn:
        conn.execute(insert(t.ticker_source).values(project_id=hubby, merges_since=clock.now()))
    seen: list[str] = []

    def announce(_engine: Engine, _fg: Any, pid: str) -> int:
        seen.append(pid)
        if pid != hubby:
            status = 429 if rate_limited else 503
            raise forge.ForgeUnavailableError("no answer", status, rate_limited=rate_limited)
        return 0

    monkeypatch.setattr(probe, "announce_merges", announce)
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, _path, **_: None)
    monkeypatch.setattr(forge.Forge, "_require_public", lambda _self, _repository, **_: None)
    access = forge_access.ForgeAccess(migrated, None, KEY, frozenset({"maintainer"}), HOSTS)
    for _ in range(3):  # whichever project the round starts at
        seen.clear()
        probe.merge_sweep(migrated, forge.Forge("test-token", access=access))
        assert hubby in seen
        gitlab_seen = [pid for pid in seen if pid in (widget, gadget)]
        assert len(gitlab_seen) == (2 if rate_limited else 1), seen


# --- the webhook's queued reads (card 7's jobs) -------------------------------------------------


def test_a_merge_request_hook_queues_the_scan_and_the_delivery_goes_on_its_merge(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    secret = hook_secret(owner, "maity")
    response = gitlab(owner.client, mr("merge", iid=8, url=URL), secret, path=HOOK)
    assert response.status_code == 202, response.text
    worker = owner.client.app.state.probe  # type: ignore[attr-defined]
    job = worker.jobs.get_nowait()
    assert job == ("merges", project_id(migrated))
    waited = worker._taken(job)
    assert waited == {8: UUID}
    lab.merged(merged_mr(8), merged_mr(9))
    lab.diffs(8, [diff("hub/a.py")])
    lab.diffs(9, [diff("hub/b.py")])
    # as the worker runs it
    assert probe.announce_merges(migrated, worker.fg, job[1], None, None, waited) == 2
    origins = {i["payload"]["merge"]["pr"]: i["payload"]["origin"] for i in items(owner)}
    assert origins == {
        8: {"via": "webhook", "delivery": UUID},
        9: {"via": "probe", "delivery": None},
    }
    # A delivery repeated finds the dedupe key and writes nothing.
    assert probe.announce_merges(migrated, worker.fg, job[1], None, None, waited) == 0


def test_a_body_claiming_a_merge_gitlab_does_not_list_writes_nothing(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.merged()
    assert scan(migrated, UUID, 8) == 0
    assert items(owner) == []


# --- the deploy read (17.4.1 `Deployment Hook`) -------------------------------------------------


def gitlab_deployment(
    status: str = "success", environment: Any = "production", log_url: Any = None
) -> dict[str, Any]:
    return {
        "id": 11,
        "iid": 3,
        "ref": "main",
        "sha": SHA,
        "status": status,
        "environment": {"name": environment} if environment is not None else None,
        "deployable": {"web_url": log_url or f"{URL}/-/jobs/42"},
    }


def deploy(engine: Engine) -> bool:
    return probe.announce_deploy(engine, reader(engine), project_id(engine), 11, UUID)


def test_a_deployment_hook_queues_the_read_and_a_success_is_announced(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    secret = hook_secret(owner, "maity")
    response = gitlab(owner.client, deployment(url=URL), secret, "Deployment Hook", path=HOOK)
    assert response.status_code == 202, response.text
    worker = owner.client.app.state.probe  # type: ignore[attr-defined]
    job = worker.jobs.get_nowait()
    assert job == ("deploy", project_id(migrated), 11)
    delivery = worker._taken(job)
    assert delivery == UUID
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()
    assert probe.announce_deploy(migrated, worker.fg, job[1], job[2], delivery) is True
    [item] = items(owner)
    payload = item["payload"]
    assert payload["text"] == f"Deployed {SHA[:7]} to production"
    assert payload["deploy"] == {
        "environment": "production",
        "sha": SHA,
        "version": None,
        "log_url": f"{URL}/-/jobs/42",
    }
    assert payload["origin"] == {"via": "webhook", "delivery": UUID}
    assert payload["reasons"] == [] and item["audience"] == ["all"]
    assert {token for _, token in lab.sent} == {TOKEN}
    assert lab.paths() == [P, f"{P}/deployments/11"]


def test_a_gitlab_deployment_the_queue_had_no_room_for_is_read_in_the_next_merge_round(
    owner: flow.Human, lab: ScanLab, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on GitHub: kept for want of room, read by the next merge round through the
    project's reader, which asks the grant before each request, and announced."""
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()
    monkeypatch.setattr(probe, "QUEUE_MAX", 1)
    worker = probe.Worker(migrated, reader(migrated))  # never started: the test drives it
    worker.report_stored("tsk-takes-the-room")
    worker.deploy_now(project_id(migrated), 11, UUID)
    assert ("deploy", project_id(migrated), 11) not in worker._pending
    probe.merge_sweep(migrated, worker.fg, None, worker.kept, False)  # its kept deployments
    assert worker.kept.projects() == [], "read once, then let go"
    [item] = items(owner)
    assert item["payload"]["text"] == f"Deployed {SHA[:7]} to production"
    assert item["payload"]["origin"] == {"via": "webhook", "delivery": UUID}
    assert {token for _, token in lab.sent} == {TOKEN}


@pytest.mark.parametrize(
    "log_url",
    ["https://ci.example/acme/widget/-/jobs/42", f"http://{HOST}/acme/widget/-/jobs/42"],
)
def test_a_log_url_off_the_projects_host_or_not_https_is_null(
    owner: flow.Human, lab: ScanLab, migrated: Engine, log_url: str
) -> None:
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment(log_url=log_url)
    assert deploy(migrated) is True
    payload = items(owner)[0]["payload"]
    assert (payload["url"], payload["deploy"]["log_url"]) == (None, None)


@pytest.mark.parametrize(
    "given",
    [
        gitlab_deployment("failed"),
        gitlab_deployment("running"),
        gitlab_deployment(environment=None),
        {**gitlab_deployment(), "sha": "not-a-sha"},
        None,
    ],
    ids=["failed", "running", "no environment", "no sha", "not there"],
)
def test_a_deployment_that_is_not_a_success_writes_nothing(
    owner: flow.Human, lab: ScanLab, migrated: Engine, given: Any
) -> None:
    if given is not None:
        lab.answers[f"{P}/deployments/11"] = given
    assert deploy(migrated) is False
    assert items(owner) == []


def test_a_deployment_read_without_a_token_sends_nothing(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    assert owner.delete(f"{BASE}/forge/token").status_code == 200
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()
    assert deploy(migrated) is False
    assert lab.sent == [] and items(owner) == []


def test_a_deployment_read_gitlab_refuses_rejects_the_token(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.answers[f"{P}/deployments/11"] = 401
    with pytest.raises(forge.NotCoveredError) as refused:
        deploy(migrated)
    assert refused.value.reason == "token_rejected"
    assert token_row(migrated).last_result == "rejected"
    assert items(owner) == []


def test_a_deployment_read_asks_the_grant_before_every_request(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()

    def remove(path: str) -> None:
        if path == P:
            with migrated.begin() as conn:
                conn.execute(delete(t.forge_project_token))

    lab.during = remove
    with pytest.raises(forge.NotCoveredError) as refused:
        deploy(migrated)
    assert refused.value.reason == "no_grant"
    assert lab.paths() == [P]
    assert items(owner) == []


def test_a_repository_changed_during_the_deploy_read_writes_nothing(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()

    def move(path: str) -> None:
        if path == f"{P}/deployments/11":
            with migrated.begin() as conn:
                conn.execute(update(t.project).values(repository_url=f"https://{HOST}/acme/other"))

    lab.during = move
    assert deploy(migrated) is False
    assert items(owner) == []


class _Committed:
    """The project row as a write that commits right before the deploy's lock leaves it."""

    def __init__(self, row: Any, **changes: Any) -> None:
        self._row, self._changes = row, changes

    def __getattr__(self, name: str) -> Any:
        return self._changes[name] if name in self._changes else getattr(self._row, name)


@pytest.mark.parametrize(
    "changes",
    [
        {"repository_url": f"https://{HOST}/acme/other"},
        {"settings": {"ticker": {"enabled": False}}},
    ],
    ids=["repository changed", "ticker switched off"],
)
def test_the_deploy_is_judged_on_the_row_its_lock_returns(
    owner: flow.Human,
    lab: ScanLab,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
) -> None:
    """A PATCH that commits between the deployment read and the write: the check reads the
    row the project's lock returns, held to the write, and writes nothing. The lock is
    stood in for by one that returns the row as such a PATCH leaves it, which SQLite, whose
    writer takes the whole database at BEGIN, cannot race for real."""
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment()
    locked: list[str] = []
    real = events.lock_project  # what `probe` imports by that name

    def lock_after_a_patch(conn: Any, project_id: str) -> Any:
        locked.append(project_id)
        return _Committed(real(conn, project_id), **changes)

    monkeypatch.setattr(probe, "lock_project", lock_after_a_patch)
    assert deploy(migrated) is False
    assert locked == [project_id(migrated)]
    assert items(owner) == []


def test_an_https_scheme_folded_from_a_long_s_is_no_https_url() -> None:
    """U+017F LATIN SMALL LETTER LONG S folds onto `s` under a Unicode IGNORECASE: neither the
    item's URL check nor a GitLab deploy's log URL takes it for `https`."""
    folded = "http" + chr(0x17F) + f"://{HOST}/acme/widget/-/jobs/42"
    assert ticker.https_url(folded) is False
    assert forge_webhook.gitlab_log_url(folded, URL) is None
    assert ticker.https_url(f"HTTPS://{HOST}/acme/widget/-/jobs/42") is True


@pytest.mark.parametrize("space", [0xA0, 0x2003, 0x3000], ids=["no-break", "em", "ideographic"])
def test_a_url_with_a_unicode_space_is_no_https_url(space: int) -> None:
    """Only the scheme is held to ASCII: a Unicode space anywhere after it still ends the one
    URL an item takes, as before, for a manual post and a deploy's log URL alike."""
    assert ticker.https_url(f"https://{HOST}/a" + chr(space) + "b") is False
    assert ticker.https_url(f"https://{HOST}/a?q=1" + chr(space)) is False
    assert ticker.https_url(f"https://{HOST}/a" + chr(0xE9) + "b") is True  # not a space


def test_a_deploys_log_url_with_a_folded_scheme_is_null(
    owner: flow.Human, lab: ScanLab, migrated: Engine
) -> None:
    folded = "http" + chr(0x17F) + f"://{HOST}/acme/widget/-/jobs/42"
    lab.answers[f"{P}/deployments/11"] = gitlab_deployment(log_url=folded)
    assert deploy(migrated) is True
    payload = items(owner)[0]["payload"]
    assert (payload["url"], payload["deploy"]["log_url"]) == (None, None)
