"""docs/api.md §15.8, `forge_kind`: the kind the operator's read list `MAITY_FORGE_HOSTS` gives a
repository's host, beside each `repository` a runner reads (the hello's `projects[]` and a
placement's `workspace`). A cross-check for the runner only, whose own `[forges]` decides (card 2b
of docs/design/gitlab-agent-side.md, tsk-7g73s1b8zc3t)."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import placements as pl
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.test_auth_agent import signed
from tests.test_placements import Setup, allow_instances, placed, report
from tests.test_runner_stream import attach, hello, send
from tests.test_runners import call, paired

REPOSITORY = "https://github.com/oliver-zehentleitner/maity"
LISTED = (("code.example.org", "gitea"), ("gitlab.com", "gitlab"), ("lab.example.org", "gitlab"))


def _setup(make_client: ClientFactory, migrated: Engine, hosts: Any = LISTED) -> Setup:
    """A runner and an agent as test_placements' `setup`, on a hub whose `MAITY_FORGE_HOSTS` is
    `hosts` (None: the Settings default)."""

    def client_of(**kw: Any) -> Any:
        return make_client(**kw) if hosts is None else make_client(forge_hosts=hosts, **kw)

    owner = flow.human(client_of, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    runner = paired(client_of, owner)
    attach(owner, runner)
    client = client_of()
    assert hello(client, runner).status_code == 200
    agent = flow.agent(client_of, owner, role="member")
    allow_instances(migrated, agent.id, 2)
    return Setup(owner, runner, client, agent, migrated)


def _move(engine: Engine, url: str | None) -> None:
    """The project's repository, set where the API would refuse a host the runner does not
    offer (the placement is made on GitHub first)."""
    with engine.begin() as conn:
        conn.execute(
            update(t.project).where(t.project.c.slug == "maity").values(repository_url=url)
        )


def _kinds(s: Setup) -> tuple[Any, Any, Any]:
    """`forge_kind` in the hello's project, in `GET /runner/placements` and in the answer to a
    status report, the three places a runner reads a placement or project from."""
    [project] = hello(s.client, s.runner).json()["projects"]
    [seen] = call(s.client, s.runner, "GET", "/api/v1/runner/placements").json()["items"]
    assert "forge_kind" in project and "forge_kind" in seen["workspace"]
    assert project["repository"] == seen["workspace"]["repository"]
    return project["forge_kind"], seen["workspace"]["forge_kind"], seen


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://gitlab.com/team/app", "gitlab"),  # the default list's own entry
        ("https://lab.example.org/group/sub/app", "gitlab"),
        ("https://code.example.org/team/app", "gitea"),  # a kind the runner does not know
        (REPOSITORY, None),  # github.com is never on the list
        ("https://gitlab.unlisted.example/team/app", None),  # GitLab by name only
        (None, None),  # no repository
    ],
)
def test_the_runner_reads_the_listed_kind(
    make_client: ClientFactory, migrated: Engine, url: str | None, kind: str | None
) -> None:
    s = _setup(make_client, migrated)
    body = placed(s)
    _move(migrated, url)
    in_hello, in_placement, seen = _kinds(s)
    assert in_hello == in_placement == kind
    answered = report(s, seen, 1)
    assert answered.status_code == 200, answered.text
    assert answered.json()["workspace"]["forge_kind"] == kind
    assert answered.json()["id"] == body["id"]


def test_the_default_list_names_gitlab_com_and_an_empty_one_nothing(
    make_client: ClientFactory, migrated: Engine
) -> None:
    default = _setup(make_client, migrated, hosts=None)  # the Settings default
    _move(migrated, "https://gitlab.com/team/app")
    [project] = hello(default.client, default.runner).json()["projects"]
    assert project["forge_kind"] == "gitlab"


def test_an_empty_list_names_no_kind_and_keeps_the_key(
    make_client: ClientFactory, migrated: Engine
) -> None:
    s = _setup(make_client, migrated, hosts=())
    placed(s)
    _move(migrated, "https://gitlab.com/team/app")
    assert _kinds(s)[:2] == (None, None)


def test_no_repository_names_no_kind() -> None:
    """An outsider's runner reads `repository: null` while the hub did not find it public
    (ruling Q1); the kind of its host would say what the URL may not
    (test_outsider_runners.test_a_repository_not_found_public_refuses_the_placement_and_is_withheld
    pins the null beside it through the API)."""
    assert pl.runner_forge_kind(None, LISTED) is None
    assert pl.runner_forge_kind("https://gitlab.com/team/app", LISTED) == "gitlab"


def test_every_runner_read_of_a_placement_carries_the_kind(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The hello's placements, the closed list and the workspace report's answer too (§15.8)."""
    s = _setup(make_client, migrated)
    body = placed(s)
    _move(migrated, "https://gitlab.com/team/app")
    [in_hello] = hello(s.client, s.runner).json()["placements"]
    assert in_hello["workspace"]["forge_kind"] == "gitlab"
    report(s, body, 1)
    s.owner.delete(f"/projects/maintainer/maity/placements/{body['id']}")
    assert report(s, body, 2, state="stopped", reason="stopped_by_hub").status_code == 200
    path, query = "/api/v1/runner/placements", "closed=true"
    closed = s.client.get(f"{path}?{query}", headers=signed(s.runner, "GET", path, query))
    [item] = closed.json()["items"]
    assert item["workspace"]["forge_kind"] == "gitlab"
    reported = send(
        s.client,
        s.runner,
        "POST",
        f"/api/v1/runner/placements/{body['id']}/workspace",
        {"epoch": 1, "state": "removed"},
    )
    assert reported.status_code == 200, reported.text
    assert reported.json()["workspace"]["forge_kind"] == "gitlab"


def test_the_projects_own_forge_setting_never_names_the_kind(
    make_client: ClientFactory, migrated: Engine
) -> None:
    s = _setup(make_client, migrated)
    _move(migrated, "https://git.firma.at/team/app")
    setting = {"host": "git.firma.at", "kind": "gitlab"}
    done = s.owner.patch("/projects/maintainer/maity", {"settings": {"repository_forge": setting}})
    assert done.status_code == 200, done.text
    [project] = hello(s.client, s.runner).json()["projects"]
    assert (project["repository"], project["forge_kind"]) == ("https://git.firma.at/team/app", None)
