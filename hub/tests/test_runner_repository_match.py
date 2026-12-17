"""A runner's repository patterns match by one rule (`runners.repository_offered`) for the
placement check and for a viewer's part of the runner, and a target's isolation loses the OS
user by one strip (`runners.isolation_without_user`) in the request summary and in the view.
Each caller keeps its own handling of what the other skips (§15.3, §15.6;
hub/context/placements.md)."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update

from maity_hub import placements as pl
from maity_hub import runners
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_placements import (
    REPOSITORY,
    Setup,
    admin_agent,
    place,
    placed,
    setup,  # noqa: F401  (the fixture)
)
from tests.test_runner_stream import CAPABILITIES, attach, hello
from tests.test_runners import error

P = "/projects/maintainer/maity"
ELSEWHERE = {**CAPABILITIES, "repositories": ["gitlab.example/*"]}


# --- the shared rule ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://github.com/o/maity", "github.com/o/maity"),
        ("https://github.com/o/maity/", "github.com/o/maity"),
        ("https://github.com/o/maity//", "github.com/o/maity"),
        ("http://github.com/o/maity", "http://github.com/o/maity"),
        ("HTTPS://github.com/o/maity", "HTTPS://github.com/o/maity"),
        ("https://github.com/O/Maity.git", "github.com/O/Maity.git"),
        ("", ""),
    ],
)
def test_a_repository_is_named_without_https_and_trailing_slashes(url: str, name: str) -> None:
    assert runners.repository_name(url) == name


@pytest.mark.parametrize(
    ("patterns", "url", "offered"),
    [
        (["github.com/o/*"], "https://github.com/o/maity", True),
        (["github.com/o/*"], "https://github.com/o/maity/", True),
        (["github.com/o/maity"], "https://github.com/o/maity", True),
        (["github.com/o/mai?y"], "https://github.com/o/maity", True),
        (["github.com/o/[lm]aity"], "https://github.com/o/maity", True),
        (["github.com/o/*"], "https://github.com/O/maity", False),  # case is kept
        (["github.com/O/*"], "https://github.com/o/maity", False),
        (["github.com/o/*"], "http://github.com/o/maity", False),
        (["github.com/o/maity"], "https://github.com/o/maity.git", False),
        (["gitlab.example/*"], "https://github.com/o/maity", False),
        ([], "https://github.com/o/maity", False),
        ([None, 7, ["github.com/o/*"], "github.com/o/*"], "https://github.com/o/maity", True),
        ([None, 7, ["github.com/o/*"]], "https://github.com/o/maity", False),
        (["*"], "", True),  # the empty name, as `fnmatchcase` reads it
        (["github.com/*"], "", False),
    ],
)
def test_a_pattern_offers_a_repository_by_fnmatchcase(
    patterns: list[Any], url: str, offered: bool
) -> None:
    assert runners.repository_offered(patterns, url) is offered


@pytest.mark.parametrize(
    ("pattern", "name", "matches"),
    [
        ("github.com/o/*", "github.com/o/maity", True),
        ("github.com/o/maity", "github.com/o/maity", True),
        ("github.com/o/*", "github.com/O/maity", False),
        # The name is taken as given: no `https://` or slash is stripped here.
        ("github.com/o/maity", "https://github.com/o/maity", False),
        ("github.com/o/maity", "github.com/o/maity/", False),
        ("*", "", True),
        (None, "github.com/o/maity", False),
        (7, "github.com/o/maity", False),
        (["github.com/o/*"], "github.com/o/maity", False),
    ],
)
def test_one_pattern_matches_a_name_already_made(pattern: Any, name: str, matches: bool) -> None:
    assert runners.pattern_matches(pattern, name) is matches


def test_the_case_is_kept_where_the_platform_folds_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """`fnmatchcase`, not `fnmatch`: the latter folds the case where `os.path.normcase` does
    (Windows), which this POSIX host shows only with the fold put in."""
    monkeypatch.setattr(os.path, "normcase", str.lower)
    assert runners.repository_offered(["github.com/o/*"], "https://github.com/O/maity") is False
    assert runners.pattern_matches("github.com/o/*", "github.com/O/maity") is False


def _runner(capabilities: Any) -> Any:
    return SimpleNamespace(capabilities=capabilities)


def _refused(runner: Any, url: str | None) -> tuple[int, str, str]:
    with pytest.raises(pl.Refusal) as raised:
        pl.check_repository(runner, url)
    return raised.value.status, raised.value.code, raised.value.message


def test_the_check_refuses_a_project_without_a_repository_with_its_own_message() -> None:
    offered = _runner({"repositories": ["*"]})
    assert _refused(offered, None) == (
        409,
        "repository_not_offered",
        "the project has no repository",
    )
    unmatched = (
        409,
        "repository_not_offered",
        "the runner does not offer the project's repository",
    )
    assert _refused(_runner(None), REPOSITORY) == unmatched
    assert _refused(_runner({}), REPOSITORY) == unmatched
    assert _refused(_runner({"repositories": None}), REPOSITORY) == unmatched
    assert _refused(_runner({"repositories": []}), REPOSITORY) == unmatched
    pl.check_repository(_runner({"repositories": ["github.com/*"]}), REPOSITORY)  # taken


def test_the_check_matches_an_empty_url_and_iterates_a_repositories_value_as_it_is() -> None:
    """Kept as they were, not decided: the view skips an empty URL and ignores a value that
    is not a list (`test_the_view_skips_what_the_check_takes`). Each call below is taken:
    a refusal would fail the test."""
    pl.check_repository(_runner({"repositories": ["*"]}), "")
    # A string is iterated character by character: `*` is one of them.
    pl.check_repository(_runner({"repositories": "x*"}), REPOSITORY)
    # A dict is iterated by its keys.
    pl.check_repository(_runner({"repositories": {"github.com/*": 1}}), REPOSITORY)
    # Without a wildcard character no single character names the repository.
    assert _refused(_runner({"repositories": REPOSITORY}), REPOSITORY)[1] == (
        "repository_not_offered"
    )


# --- the isolation strip -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("isolation", "stripped"),
    [
        ({"kind": "shared_user", "user": "oliver", "runner_separate": False},
         {"kind": "shared_user", "runner_separate": False}),
        ({"kind": "pod", "user": None}, {"kind": "pod"}),
        ({"kind": "own_user"}, {"kind": "own_user"}),
        ({}, {}),
    ],
)  # fmt: skip
def test_the_isolation_loses_the_user_in_a_copy(
    isolation: dict[str, Any], stripped: dict[str, Any]
) -> None:
    before = dict(isolation)
    found = runners.isolation_without_user(isolation)
    assert found == stripped and list(found) == list(stripped)
    assert found is not isolation and isolation == before
    target = {"name": "local", "isolation": isolation}
    shown = runners.without_user(target)
    assert shown == {"name": "local", "isolation": stripped}
    assert shown is not target and target == {"name": "local", "isolation": before}
    summary = pl._isolation({"targets": [target]}, "local")
    assert summary == stripped and summary is not isolation and isolation == before


def test_each_caller_keeps_its_own_handling_of_an_isolation_that_is_no_dict() -> None:
    for odd in ("shared_user", ["user"], None):
        target = {"name": "local", "isolation": odd}
        assert runners.without_user(target) is target
    assert runners.without_user("local") == "local"
    assert pl._isolation({"targets": [{"name": "local", "isolation": None}]}, "local") is None
    assert pl._isolation({"targets": []}, None) is None
    assert pl._isolation(None, "local") is None
    with pytest.raises(AttributeError):
        pl._isolation({"targets": [{"name": "local", "isolation": "shared_user"}]}, "local")


# --- the view ----------------------------------------------------------------------------------


def _advertise(s: Setup, **values: Any) -> None:
    with s.engine.begin() as conn:
        conn.execute(
            update(t.runner)
            .where(t.runner.c.id == s.runner.id)
            .values(capabilities={**CAPABILITIES, **values})
        )


def _colleague_reads(s: Setup, make_client: ClientFactory) -> Any:
    with s.engine.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    colleague = flow.human(make_client, s.engine, "colleague")
    factory.membership(s.engine, project_id, role="admin", human_id=colleague.id)

    def read() -> Any:
        found = colleague.get(f"/runners/{s.runner.id}")
        assert found.status_code == 200, found.text
        return found.json()["capabilities"]["repositories"]

    return read


@pytest.mark.parametrize("url", [None, ""])
def test_the_view_skips_what_the_check_takes(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
    url: str | None,
) -> None:
    """A project without a repository, or with an empty URL, offers no pattern to the viewer;
    a `repositories` value that is not a list is shown as it is."""
    read = _colleague_reads(setup, make_client)
    _advertise(setup, repositories=["*", "github.com/oliver-zehentleitner/*", "x/*"])
    assert read() == ["*", "github.com/oliver-zehentleitner/*"]
    with setup.engine.begin() as conn:
        conn.execute(update(t.project).values(repository_url=url))
    assert read() == []
    _advertise(setup, repositories="github.com/*")
    assert read() == "github.com/*"


# --- the order of the refusals -----------------------------------------------------------------


def test_a_project_without_a_repository_is_refused_when_placed(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    flow.project(setup.owner, "bare")
    assert attach(setup.owner, setup.runner, "bare").status_code == 201
    agent = flow.agent(make_client, setup.owner, "bare")
    response = setup.owner.post(
        "/projects/maintainer/bare/placements",
        {"agent": {"id": agent.id}, "runner": setup.runner.id, "harness": "claude-code"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "repository_not_offered"
    assert response.json()["error"]["message"] == "the project has no repository"


def test_the_harness_wins_over_the_repository_and_an_earlier_check_over_both(
    setup: Setup,  # noqa: F811
) -> None:
    assert hello(setup.client, setup.runner, capabilities=ELSEWHERE).status_code == 200
    both = place(setup, model="gpt-9")
    assert (both.status_code, error(both)) == (409, "harness_not_offered")
    repository = place(setup)
    assert (repository.status_code, error(repository)) == (409, "repository_not_offered")
    setup.owner.patch(P, {"state": "archived", "reason": "done"})
    closed = place(setup, model="gpt-9", reason="late")
    assert (closed.status_code, error(closed)) == (409, "project_closed")


def test_a_spec_change_checks_the_repository_after_the_harness(
    setup: Setup,  # noqa: F811
) -> None:
    body = placed(setup)
    assert hello(setup.client, setup.runner, capabilities=ELSEWHERE).status_code == 200
    path = f"{P}/placements/{body['id']}"
    both = setup.owner.patch(path, {"model": "gpt-9"})
    assert (both.status_code, error(both)) == (409, "harness_not_offered")
    repository = setup.owner.patch(path, {"model": "opus"})
    assert (repository.status_code, error(repository)) == (409, "repository_not_offered")


def test_a_go_checks_the_repository_again_last(
    setup: Setup,  # noqa: F811
    make_client: ClientFactory,
) -> None:
    admin = admin_agent(make_client, setup)
    proposed = place(setup, admin, reason="a second pair of hands")
    assert proposed.status_code == 201, proposed.text
    body = proposed.json()
    request_id = body["approval"]["request_id"]

    def go() -> Any:
        return setup.owner.post(f"/requests/{request_id}/answer", {"reply_id": "go"})

    supervised_only = {**CAPABILITIES["harnesses"][0], "modes": ["supervised"]}
    neither = {**ELSEWHERE, "harnesses": [supervised_only]}
    assert hello(setup.client, setup.runner, capabilities=neither).status_code == 200
    both = go()
    assert (both.status_code, error(both)) == (409, "harness_not_offered")
    assert hello(setup.client, setup.runner, capabilities=ELSEWHERE).status_code == 200
    repository = go()
    assert (repository.status_code, error(repository)) == (409, "repository_not_offered")
    assert setup.owner.get(f"/requests/{request_id}").json()["status"] == "open"
    pending = setup.owner.get(f"{P}/placements/{body['id']}").json()
    assert pending["approval"]["status"] == "pending"
    assert hello(setup.client, setup.runner).status_code == 200
    answered = go()
    assert answered.status_code == 200, answered.text
    approved = setup.owner.get(f"{P}/placements/{body['id']}").json()
    assert approved["approval"]["status"] == "approved"


def test_a_restart_does_not_check_the_repository(setup: Setup) -> None:  # noqa: F811
    body = placed(setup, desired="stopped")
    assert hello(setup.client, setup.runner, capabilities=ELSEWHERE).status_code == 200
    restarted = setup.owner.post(f"{P}/placements/{body['id']}/restart")
    assert restarted.status_code == 200, restarted.text
    assert (restarted.json()["generation"], restarted.json()["desired"]) == (2, "running")
