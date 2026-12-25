"""docs/api.md §17.4.1 "Card links (§6.13)": a GitLab project's `pr` links to its merge requests
and `commit` links to its commits, on its own path, and how they are observed through the
probe's GitLab reads. GitLab is the fake of test_gitlab_probe (`Lab`, at `outbound.read`)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import clock, forge, probe
from maity_hub import tables as t
from maity_hub.board import links
from tests import flow
from tests.conftest import ClientFactory
from tests.test_board import LINK_FAILURES, fields_of, link, link_failures
from tests.test_forge_project_token import HOST, URL
from tests.test_gitlab_probe import HOSTS, OTHER_KIND, Lab, P, job, reader
from tests.test_gitlab_probe import lab as lab  # noqa: F401  (the fixture)
from tests.test_gitlab_probe import no_worker as no_worker  # noqa: F401  (the fixture)
from tests.test_gitlab_probe import owner as owner  # noqa: F401  (the fixture)
from tests.test_gitlab_probe import settings as settings  # noqa: F401  (the fixture)
from tests.test_gitlab_probe import unset as unset  # noqa: F401  (the fixture)
from tests.test_probe import SHA
from tests.test_tasks import task

MR = f"{URL}/-/merge_requests/3"
COMMIT = f"{URL}/-/commit/{SHA}"
DEEP = "/".join(f"g{n}" for n in range(21)) + "/proj"  # 22 segments, GitLab's limit
DEEP_URL = f"https://{HOST}/{DEEP}"


def _parse(url: str, kind: str = "pr", repository: str | None = URL, hosts: Any = HOSTS) -> Any:
    return links.parse_forge(url, kind, repository, hosts)


def _refused(url: str, kind: str = "pr", repository: str | None = URL, hosts: Any = HOSTS) -> str:
    with pytest.raises(links.LinkError) as refused:
        _parse(url, kind, repository, hosts)
    assert refused.value.field == "forge_url"
    return refused.value.code


# --- the shapes -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "kind", "stored", "number", "sha"),
    [
        (MR, "pr", MR, 3, None),
        (MR + "/", "pr", MR, 3, None),  # one trailing slash
        ("https://GitLab.Example/acme/widget/-/merge_requests/3", "pr", MR, 3, None),
        (f"https://{HOST}/ACME/Widget/-/merge_requests/3", "pr", MR, 3, None),  # the path's case
        (f"{URL}/-/merge_requests/2147483647", "pr", f"{URL}/-/merge_requests/2147483647",
         2147483647, None),  # fmt: skip
        (COMMIT, "commit", COMMIT, None, SHA),
        (f"{URL}/-/commit/{SHA.upper()}/", "commit", COMMIT, None, SHA),  # stored lower case
    ],
)
def test_a_merge_request_and_a_commit_of_the_own_path_are_forge_links(
    url: str, kind: str, stored: str, number: int | None, sha: str | None
) -> None:
    ref = _parse(url, kind)
    assert (ref.forge, ref.repository, ref.kind, ref.url) == ("gitlab", "acme/widget", kind, stored)
    assert (ref.number, ref.sha) == (number, sha)


def test_a_path_of_22_segments_is_a_project() -> None:
    ref = _parse(f"{DEEP_URL}/-/merge_requests/1", repository=DEEP_URL)
    assert (ref.repository, ref.number) == (DEEP, 1)


@pytest.mark.parametrize(
    "url",
    [
        f"{URL}/-/issues/3",  # a GitLab issue is no forge link (§17.4.1)
        f"{URL}/-/work_items/3",
        f"{URL}/-/merge_requests/x",
        f"{URL}/-/merge_requests/0",
        f"{URL}/-/merge_requests/03",
        f"{URL}/-/merge_requests/2147483648",
        f"{URL}/-/merge_requests/",
        f"{URL}/-/merge_requests/3/diffs",
        f"{URL}/-/merge_requests/3//",
        f"{URL}/-/merge_requests/3?tab=diffs",
        f"{URL}/-/merge_requests/3#note_1",
        f"{URL}/-/merge_requests/3?",  # an empty query, fragment or port is still one
        f"{URL}/-/merge_requests/3#",
        f"https://{HOST}:/acme/widget/-/merge_requests/3",
        f"{URL}/merge_requests/3",  # no `-` segment
        f"{URL}/pull/3",  # GitHub's shape on a GitLab host
        f"https://{HOST}:443/acme/widget/-/merge_requests/3",
        f"https://user@{HOST}/acme/widget/-/merge_requests/3",
        f"http://{HOST}/acme/widget/-/merge_requests/3",
        f"https://{HOST}/widget/-/merge_requests/3",  # 1 segment
        f"https://{HOST}/g/{DEEP}/-/merge_requests/3",  # 23 segments
        f"https://{HOST}/acme/widget.git/-/merge_requests/3",
        f"https://{HOST}/acme//widget/-/merge_requests/3",
        f"https://{HOST}/acme/../widget/-/merge_requests/3",
        f"https://{HOST}/acme/wid%67et/-/merge_requests/3",
    ],
)
def test_any_other_gitlab_page_is_not_a_forge_url(url: str) -> None:
    assert _refused(url) == "not_a_forge_url"


@pytest.mark.parametrize(
    "url",
    [
        f"{URL}/-/commit/{SHA[:7]}",
        f"{URL}/-/commit/{SHA}0",
        f"{URL}/-/commit/{'g' * 40}",
    ],
)
def test_a_commit_is_named_by_its_full_sha(url: str) -> None:
    assert _refused(url, "commit") == "not_a_forge_url"


def test_a_gitlab_issue_as_kind_issue_stays_not_a_forge_url() -> None:
    assert _refused(f"{URL}/-/issues/3", "issue") == "not_a_forge_url"


@pytest.mark.parametrize(
    ("url", "kind"), [(MR, "commit"), (MR, "issue"), (COMMIT, "pr"), (COMMIT, "issue")]
)
def test_a_url_of_the_other_kind_is_kind_mismatch(url: str, kind: str) -> None:
    assert _refused(url, kind) == "kind_mismatch"


@pytest.mark.parametrize(
    ("url", "repository"),
    [
        (f"https://{HOST}/acme/other/-/merge_requests/3", URL),  # another project of the group
        (f"https://{HOST}/acme/widget/sub/-/merge_requests/3", URL),  # a subgroup's project
        (MR, None),  # a project without a repository
        (MR, "https://github.com/acme/widget"),  # a project on GitHub
        (MR, "https://code.example.org/acme/widget"),  # a project on another listed GitLab host
    ],
)
def test_another_project_is_foreign_repository(url: str, repository: str | None) -> None:
    hosts = HOSTS + (("code.example.org", "gitlab"),)
    assert _refused(url, repository=repository, hosts=hosts) == "foreign_repository"


def test_a_host_the_read_list_does_not_name_as_gitlab_takes_no_forge_link() -> None:
    # Off the list: the project's own host, GitLab only by its name.
    assert _refused(MR, hosts=()) == "not_a_forge_url"
    elsewhere = "https://gitlab.elsewhere.example/acme/widget"
    assert _refused(f"{elsewhere}/-/merge_requests/3", repository=elsewhere) == "not_a_forge_url"
    # GitLab by its name, listed by the operator as another kind.
    other = f"https://{OTHER_KIND}/acme/widget"
    assert _refused(f"{other}/-/merge_requests/3", repository=other) == "not_a_forge_url"
    assert _refused(f"{other}/-/commit/{SHA}", "commit", repository=other) == "not_a_forge_url"


def test_a_host_that_folds_to_the_listed_one_is_not_it() -> None:
    """`hostname` lower-cases first: the Kelvin sign (U+212A) would read as `k`."""
    listed = "https://gitlab.work.example/acme/widget"
    hosts = (("gitlab.work.example", "gitlab"),)
    assert _parse(f"{listed}/-/merge_requests/1", repository=listed, hosts=hosts).number == 1
    folded = "https://gitlab.worK.example/acme/widget/-/merge_requests/1"
    assert _refused(folded, repository=listed, hosts=hosts) == "not_a_forge_url"
    github = "https://github.com/acme/widget"
    assert _refused(f"{github}/pull/7?", repository=github) == "not_a_forge_url"


def test_a_path_longer_than_the_stored_column_takes_no_forge_link() -> None:
    long_url = f"https://{HOST}/acme/{'w' * 252}"  # 257 characters of path
    assert _refused(f"{long_url}/-/merge_requests/3", repository=long_url) == "not_a_forge_url"


def test_github_links_are_unchanged_beside_the_read_list() -> None:
    github = "https://github.com/acme/widget"
    ref = _parse(f"{github}/pull/7/", repository=github)
    assert (ref.forge, ref.repository, ref.url) == ("github", "acme/widget", f"{github}/pull/7")
    assert _refused(f"{github}/-/merge_requests/7", repository=github) == "not_a_forge_url"
    assert _refused(MR, repository=github) == "foreign_repository"


# --- through the API -------------------------------------------------------------------------


def test_a_merge_request_and_a_commit_are_linked_on_a_gitlab_project(owner: flow.Human) -> None:
    card = task(owner)
    response = link(
        owner, card, kind="pr", forge_url=f"https://{HOST}/Acme/Widget/-/merge_requests/3/"
    )
    assert response.status_code == 201, response.text
    shown = response.json()
    assert (shown["forge_url"], shown["forge"], shown["repository"], shown["number"]) == (
        MR,
        "gitlab",
        "acme/widget",
        3,
    )
    assert shown["observed"] is None
    again = link(owner, card, kind="pr", forge_url=MR)
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_linked"
    commit = link(owner, card, kind="commit", forge_url=COMMIT).json()
    assert (commit["forge_url"], commit["sha"]) == (COMMIT, SHA)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"kind": "issue", "forge_url": f"{URL}/-/issues/3"}, "not_a_forge_url"),
        ({"kind": "pr", "forge_url": f"{URL}/-/merge_requests/x"}, "not_a_forge_url"),
        ({"kind": "commit", "forge_url": f"{URL}/-/commit/{SHA[:12]}"}, "not_a_forge_url"),
        ({"kind": "commit", "forge_url": MR}, "kind_mismatch"),
        ({"kind": "pr", "forge_url": f"https://{HOST}/acme/other/-/merge_requests/3"},
         "foreign_repository"),  # fmt: skip
    ],
)
def test_a_gitlab_link_the_contract_refuses_is_invalid(
    owner: flow.Human, body: dict[str, Any], code: str
) -> None:
    assert fields_of(link(owner, task(owner), **body)) == {"forge_url": code}


def test_a_card_is_created_with_a_merge_request_link(owner: flow.Human) -> None:
    card = task(owner, links=[{"kind": "pr", "forge_url": MR}])
    assert [(x["kind"], x["forge"], x["forge_url"]) for x in card["links"]] == [
        ("pr", "gitlab", MR)
    ]


def test_an_unlisted_gitlab_host_links_only_plain_urls(
    make_client: ClientFactory, migrated: Engine
) -> None:
    human = flow.human(make_client, migrated)
    elsewhere = "https://gitlab.elsewhere.example/acme/widget"
    flow.project(human, "maity", repository={"url": elsewhere})
    url = f"{elsewhere}/-/merge_requests/3"
    assert fields_of(link(human, task(human), kind="pr", forge_url=url)) == {
        "forge_url": "not_a_forge_url"
    }
    assert link(human, task(human), kind="url", url=url).status_code == 201


# --- observed through the probe's GitLab reads ------------------------------------------------


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


def _observed(owner: flow.Human, card: dict[str, Any]) -> list[Any]:
    view = owner.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()
    return [(x["forge_url"], x["observed"]) for x in view["links"]]


def test_links_are_observed_through_the_projects_own_reads(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    card = task(owner)
    link(owner, card, kind="pr", forge_url=MR)
    link(owner, card, kind="pr", forge_url=f"{URL}/-/merge_requests/9")  # GitLab has none
    link(owner, card, kind="commit", forge_url=COMMIT)
    lab.mr(3, statuses=[job("test", "success")])
    lab.answers[f"{P}/repository/commits/{SHA}"] = {"id": SHA}
    lab.branch("main", SHA)
    reads = links.observe(migrated, reader(migrated), _project_id(migrated))
    assert reads == 3  # the commit and the two merge requests
    seen = dict(_observed(owner, card))
    mr = seen[MR]
    assert (mr["found"], mr["title"], mr["state"]) == (True, "MR 3", "open")
    assert seen[f"{URL}/-/merge_requests/9"]["found"] is False
    commit = seen[COMMIT]
    assert (commit["found"], commit["sha"], commit["checks"]) == (True, SHA, "success")
    assert (commit["branch_head_sha"], commit["ahead"]) == (SHA, False)
    # Only the project's own path, with its own token.
    assert all(path.startswith(P) for path in lab.paths())
    with migrated.connect() as conn:
        observed = conn.execute(select(t.event).where(t.event.c.kind == "link_observed")).all()
    assert {e.payload["forge_url"] for e in observed} == {MR, f"{URL}/-/merge_requests/9", COMMIT}
    assert {e.payload["read_via"] for e in observed} == {"owner_token"}
    assert {e.payload["public"] for e in observed} == {False}  # §17.4.1


# GitLab: one token and one budget for all of a project's runs, so a commit's spent budget
# ends the reads too (on GitHub the items read with a budget of their own).
GITLAB_LINK_FAILURES = {
    **LINK_FAILURES,
    "spent-on-the-commit": ("commit", "spent", "403", "commit", ["commit"]),
}


@pytest.mark.parametrize("case", sorted(GITLAB_LINK_FAILURES))
def test_the_links_raise_the_worst_failure_and_stop_where_the_reads_must(
    owner: flow.Human, lab: Lab, migrated: Engine, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """As on GitHub (test_board): the round is given the worst failure of a project's link
    runs (a 5xx before a refusal), and a 5xx, a 401, a move or a spent budget on a commit
    run, and any failure of a merge request run, end the reads at once."""
    first, on_commit, on_other, raised_by, reads = GITLAB_LINK_FAILURES[case]
    failures = link_failures()
    card = task(owner)
    link(owner, card, kind="commit", forge_url=COMMIT)
    link(owner, card, kind="pr", forge_url=MR)
    runs = links._runs
    commit_first = first == "commit"
    monkeypatch.setattr(  # the order the test wants, whatever `due` gave
        links, "_runs", lambda rows: sorted(runs(rows), key=lambda run: run[0] != commit_first)
    )
    order: list[str] = []

    def commits(*_args: Any) -> int:
        order.append("commit")
        raise failures[on_commit]

    def requests(*_args: Any) -> int:
        order.append("other")
        raise failures[on_other]

    monkeypatch.setattr(links, "_observe_commits", commits)
    monkeypatch.setattr(links, "_observe_requests", requests)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        links.observe(migrated, reader(migrated), _project_id(migrated))
    assert raised.value is failures[on_commit if raised_by == "commit" else on_other]
    assert order == reads


def test_a_merge_request_that_merges_is_observed_again(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    card = task(owner)
    link(owner, card, kind="pr", forge_url=MR)
    lab.mr(3)
    links.observe(migrated, reader(migrated), _project_id(migrated))
    lab.mr(3, state="merged")
    with migrated.begin() as conn:  # the probe's cache answers for MAX_AGE: past it
        conn.execute(t.forge_observation.delete())
    links.observe(migrated, reader(migrated), _project_id(migrated))
    assert dict(_observed(owner, card))[MR]["state"] == "merged"


@pytest.mark.parametrize("apart", [timedelta(seconds=5), timedelta(microseconds=1)])
def test_an_older_read_that_ends_last_never_turns_the_link_back(
    owner: flow.Human,
    lab: Lab,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    apart: timedelta,
) -> None:
    """Two rounds overlap: the first reads the merge request open, the second, started later,
    reads it merged and stores first; then the first stores. The link stays merged and the
    stale write emits nothing, also when both reads started within the same second."""
    card = task(owner)
    link(owner, card, kind="pr", forge_url=MR)
    first = clock.now()
    reads = {
        "open": probe.Observation(
            {"number": 3, "found": True, "title": "MR 3", "state": "open"}, first, fresh=True
        ),
        "merged": probe.Observation(
            {"number": 3, "found": True, "title": "MR 3", "state": "merged"},
            first + apart,
            fresh=True,
        ),
    }
    order = ["merged", "open"]  # the later read stores first

    def answered(*args: Any, **kwargs: Any) -> probe.Observation:
        return reads[order.pop(0)]

    monkeypatch.setattr(probe, "observe", answered)
    links.observe(migrated, reader(migrated), _project_id(migrated))
    links.observe(migrated, reader(migrated), _project_id(migrated))
    assert dict(_observed(owner, card))[MR]["state"] == "merged"
    with migrated.connect() as conn:
        observed = conn.execute(select(t.event).where(t.event.c.kind == "link_observed")).all()
    assert [e.payload["new"]["state"] for e in observed] == ["merged"]


def _second_start() -> Any:
    """A moment at the start of a displayed second, so three reads a microsecond apart share it."""
    return clock.now().replace(microsecond=0)


@pytest.mark.parametrize("delivered", [["A", "C", "B"], ["C", "A", "B"]])
def test_three_merge_request_reads_in_one_second_never_turn_the_link_back(
    owner: flow.Human,
    lab: Lab,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    delivered: list[str],
) -> None:
    """Reads A, B and C start in that order within one displayed second; A and C read merged,
    B open, and B is delivered last. C equals what is stored, yet it moves the read's start on,
    so B is older than what is stored: the link stays merged and B emits nothing."""
    card = task(owner)
    link(owner, card, kind="pr", forge_url=MR)
    start = _second_start()

    def read(state: str, offset: int) -> probe.Observation:
        data = {"number": 3, "found": True, "title": "MR 3", "state": state}
        return probe.Observation(data, start + timedelta(microseconds=offset), fresh=True)

    reads = {"A": read("merged", 1), "B": read("open", 2), "C": read("merged", 3)}
    order = list(delivered)
    monkeypatch.setattr(probe, "observe", lambda *a, **k: reads[order.pop(0)])
    for _ in delivered:
        links.observe(migrated, reader(migrated), _project_id(migrated))
    assert dict(_observed(owner, card))[MR]["state"] == "merged"
    with migrated.connect() as conn:
        observed = conn.execute(select(t.event).where(t.event.c.kind == "link_observed")).all()
    assert [e.payload["new"]["state"] for e in observed] == ["merged"]


@pytest.mark.parametrize("delivered", [["A", "C", "B"], ["C", "A", "B"]])
def test_three_commit_reads_in_one_second_never_turn_the_link_back(
    owner: flow.Human,
    lab: Lab,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    delivered: list[str],
) -> None:
    """The same three reads of a commit link: A and C read its checks green, B red and late."""
    card = task(owner)
    link(owner, card, kind="commit", forge_url=COMMIT)
    start = _second_start()

    def read(checks: str, offset: int) -> probe.CommitObservation:
        data = {"sha": SHA, "found": True, "checks": checks, "checks_detail": [],
                "required_check": None, "branch_head_sha": SHA, "ahead": False}  # fmt: skip
        return probe.CommitObservation(data, start + timedelta(microseconds=offset), fresh=True)

    reads = {"A": read("success", 1), "B": read("failure", 2), "C": read("success", 3)}
    order = list(delivered)
    monkeypatch.setattr(probe, "observe_commit", lambda *a, **k: reads[order.pop(0)])
    for _ in delivered:
        links.observe(migrated, reader(migrated), _project_id(migrated))
    assert dict(_observed(owner, card))[COMMIT]["checks"] == "success"
    with migrated.connect() as conn:
        observed = conn.execute(select(t.event).where(t.event.c.kind == "link_observed")).all()
    assert [e.payload["new"]["checks"] for e in observed] == ["success"]


def test_without_its_token_a_gitlab_project_reads_no_link(
    unset: flow.Human, lab: Lab, migrated: Engine
) -> None:
    card = task(unset)
    assert link(unset, card, kind="pr", forge_url=MR).status_code == 201
    assert links.observe(migrated, reader(migrated), _project_id(migrated)) == 0
    assert lab.sent == [] and dict(_observed(unset, card))[MR] is None
