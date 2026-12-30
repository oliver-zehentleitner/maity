"""docs/api.md §11: the probe — reads, the cache, reports, the open release, the worker."""

from __future__ import annotations

import queue
import threading
import time
import urllib.request
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import NoResultFound

from maity_hub import clock, events, forge, probe
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory

REPO = {"url": "https://github.com/acme/maity", "default_branch": "main"}
SHA = "d91e294c" + "0" * 32
OTHER = "e" * 40
TOKEN = "test-token"
READER = forge.Forge(TOKEN)  # what the app builds from the settings
REAL_GET = forge.Forge._get
REAL_REQUIRE_PUBLIC = forge.Forge._require_public


class FakeGitHub:
    """The forge API by path; a value of `None` is a 404, an exception is raised."""

    def __init__(self) -> None:
        # The token sees the repository: a 404 below it is a missing ref.
        self.answers: dict[str, Any] = {"/repos/acme/maity": {"full_name": "acme/maity"}}
        self.calls: list[str] = []
        # A pull request's body by number, kept across `pull` (`name`): the cards it names.
        self.bodies: dict[int, str] = {}

    def __call__(self, path: str) -> Any:
        self.calls.append(path)
        # An answer for the exact path with its query wins over one for the path alone.
        answer = self.answers.get(path, self.answers.get(path.split("?")[0]))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def pull(
        self,
        number: int,
        head: str = SHA,
        merged: bool = False,
        ref: str = "agent-b/probe",
        repo: str = "acme/maity",
        **extra: Any,
    ) -> None:
        """A pull request from `ref` in `repo`; a merged one merged an hour from now, so after
        any report a test sends first (§6.6)."""
        merged_at = clock.rfc3339(clock.now() + timedelta(hours=1)) if merged else None
        self.answers[f"/repos/acme/maity/pulls/{number}"] = {
            "html_url": f"https://github.com/acme/maity/pull/{number}",
            "title": f"PR {number}",
            "body": self.bodies.get(number),
            "state": "closed" if merged else "open",
            "draft": False,
            "head": {"sha": head, "ref": ref, "repo": {"full_name": repo}},
            "base": {"ref": "main"},
            "mergeable": None if merged else True,
            "mergeable_state": "clean",
            "merged_at": merged_at,
            "merge_commit_sha": "f" * 40,
            **extra,
        }
        self.runs(head, [("ci / sqlite", "success")])

    def name(self, number: int, card_id: str) -> None:
        """The pull request's body names the card, now and on every later `pull`."""
        self.bodies[number] = f"Closes {card_id}."
        answer = self.answers.get(f"/repos/acme/maity/pulls/{number}")
        if isinstance(answer, dict):
            answer["body"] = self.bodies[number]

    def runs(self, sha: str, runs: list[tuple[str, str | None]]) -> None:
        self.answers[f"/repos/acme/maity/commits/{sha}/check-runs"] = {
            "total_count": len(runs),
            "check_runs": [{"name": name, "conclusion": result} for name, result in runs],
        }
        self.answers.setdefault(f"/repos/acme/maity/commits/{sha}/status", {"statuses": []})

    def branch(self, name: str, head: str = SHA) -> None:
        quoted = name.replace("/", "%2F")
        self.answers[f"/repos/acme/maity/branches/{quoted}"] = {"commit": {"sha": head}}

    def tag(self, name: str, sha: str = SHA) -> None:
        self.answers[f"/repos/acme/maity/git/ref/tags/{name}"] = {
            "object": {"sha": sha, "type": "commit"}
        }


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """The operator's forge token, as the environment sets it, for the tests that
    ask for the probe; the others run without one."""
    if {"probe", "github"} & set(request.fixturenames):
        return replace(
            settings, forge_github_token=TOKEN, forge_instance_namespaces=frozenset({"maintainer"})
        )
    return settings


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: fake(path))
    # The token sees the repository as public: the probe route asks so on every call before a
    # cached observation (review A2574 P2-1), which `_get` above does not cover.
    monkeypatch.setattr(forge.Forge, "_require_public", lambda _self, _repository, **_: None)
    # The tests drive the probe themselves; the worker thread has its own test.
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    return fake


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository=REPO)
    return owner


def _project(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project)).one()


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.event).where(t.event.c.kind == kind)).all())


def _report(**overrides: Any) -> dict[str, Any]:
    body = {
        "summary": "Adds the probe.",
        "head": SHA,
        "branch": "agent-b/probe",
        "upstream": "origin/agent-b/probe",
        "remote_head": SHA,
        "pr": {
            "number": 7,
            "url": "https://github.com/acme/maity/pull/7",
            "head": SHA,
            "state": "open",
        },
        "pr_status": "found",
        "pr_unknown_reason": None,
        "why": {"none": "a test report, nothing to keep"},  # §6.23
    }
    return {**body, **overrides}


# --- GET /probe ----------------------------------------------------------------------------


def test_without_a_token_the_probe_is_not_configured(owner: flow.Human) -> None:
    response = owner.get("/projects/maintainer/maity/probe?pr=3")
    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "probe_not_configured",
    )


def test_a_pull_request_read_has_the_contract_shape(owner: flow.Human, github: FakeGitHub) -> None:
    github.pull(3, title="hub: the probe (tsk-0001aaaabbbb, TSK-0002CCCCDDDD)")
    github.answers["/repos/acme/maity/pulls/3"][
        "body"
    ] = "Also tsk-0001aaaabbbb and ctr-0003eeeeffff; not xtsk-3, tsk-4-5 or hum-0004gggghhhh."
    body = owner.get("/projects/maintainer/maity/probe?pr=3").json()
    assert (body["forge"], body["repository"], body["fresh"]) == ("github", "acme/maity", True)
    assert (body["branch"], body["tag"], body["commit"]) == (None, None, None)
    assert body["pr"] == {
        "number": 3,
        "found": True,
        "url": "https://github.com/acme/maity/pull/3",
        "title": "hub: the probe (tsk-0001aaaabbbb, TSK-0002CCCCDDDD)",
        "state": "open",
        "draft": False,
        "head_sha": SHA,
        "head_ref": "agent-b/probe",
        "head_repo": "acme/maity",
        "card_ids": ["tsk-0001aaaabbbb", "tsk-0002ccccdddd", "ctr-0003eeeeffff"],
        "base": "main",
        "mergeable": "mergeable",
        "checks": "success",
        "checks_detail": [{"name": "ci / sqlite", "status": "success"}],
        "required_check": None,
        "merged_at": None,
        "merge_sha": None,
    }
    assert [call.split("?")[0] for call in github.calls] == [
        "/repos/acme/maity/pulls/3",
        f"/repos/acme/maity/commits/{SHA}/check-runs",
        f"/repos/acme/maity/commits/{SHA}/status",
    ]


def test_an_observation_is_cached_for_max_age(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)  # the floor has its own test
    github.pull(3)
    first = owner.get("/projects/maintainer/maity/probe?pr=3").json()
    cached = owner.get("/projects/maintainer/maity/probe?pr=3").json()
    assert cached["fresh"] is False and cached["observed_at"] == first["observed_at"]
    assert len(github.calls) == 3  # the pull request, its check runs, its statuses
    forced = owner.get("/projects/maintainer/maity/probe?pr=3&max_age=0").json()
    assert forced["fresh"] is True and len(github.calls) == 6


def test_a_forced_read_waits_the_floor(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """§11.4: `max_age=0` asks the forge at most once per 30 seconds per project and
    target; within them the observation answers with `fresh: false`."""
    github.pull(3)
    first = owner.get("/projects/maintainer/maity/probe?pr=3&max_age=0").json()
    again = owner.get("/projects/maintainer/maity/probe?pr=3&max_age=0").json()
    assert (first["fresh"], again["fresh"]) == (True, False)
    assert len(github.calls) == 3
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_observation).values(
                observed_at=clock.now() - timedelta(seconds=probe.FORCED_FLOOR)
            )
        )
    assert owner.get("/projects/maintainer/maity/probe?pr=3&max_age=0").json()["fresh"] is True
    assert len(github.calls) == 6


def test_the_first_found_release_tag_marks_the_project_released_for_good(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """§6.1: `released_at` is set once, by the probe finding a release's tag, whether
    the release card is done or not; a tag of no release does not count."""
    github.tag("v9.9.9")
    assert owner.get("/projects/maintainer/maity/probe?tag=v9.9.9").json()["tag"]["found"]
    assert _project(migrated).released_at is None
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    github.answers["/repos/acme/maity/git/ref/tags/v0.1.0"] = None
    project_id = _project(migrated).id
    probe.observe_release(migrated, READER, project_id)
    assert _project(migrated).released_at is None
    version = _project(migrated).rules_version
    github.tag("v0.1.0")
    probe.observe_release(migrated, READER, project_id, max_age=0)
    marked = _project(migrated)
    assert marked.released_at is not None and marked.rules_version == version + 1
    event = _events(migrated, "state_changed")[-1]
    assert event.payload == {
        "old": "build",
        "new": "build",
        "reason": None,
        "released_at": clock.rfc3339(marked.released_at),
        "rules_version": version + 1,
    }
    assert owner.get("/projects/maintainer/maity").json()["released_at"] == clock.rfc3339(
        marked.released_at
    )
    rules = owner.get("/projects/maintainer/maity/rules").text
    assert f"Released since {marked.released_at.date().isoformat()}." in rules
    assert "migrations stay backward compatible" in rules
    # Never cleared, never moved: another read of the tag and a state change keep it.
    probe.observe_release(migrated, READER, project_id, max_age=0)
    owner.patch(f"/projects/maintainer/maity/tasks/{release['id']}", {"status": "cancelled"})
    owner.patch("/projects/maintainer/maity", {"state": "review", "reason": "next"})
    assert _project(migrated).released_at == marked.released_at
    assert len([e for e in _events(migrated, "state_changed") if "released_at" in e.payload]) == 1


def test_a_pep440_release_finds_its_tag(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """§6.7: a release `0.1.0a4` looks for the tag `v0.1.0a4`, the way the repository
    tags its releases; a pre-release tag found does not mark the project released (§6.1)."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0a4", "kind": "release", "release": {"version": "0.1.0a4"}},
    )
    assert release.status_code == 201, release.text
    github.tag("v0.1.0a4")
    project_id = _project(migrated).id
    probe.observe_release(migrated, READER, project_id)
    assert "/repos/acme/maity/git/ref/tags/v0.1.0a4" in github.calls
    tag = owner.get(f"/projects/maintainer/maity/tasks/{release.json()['id']}").json()["release"][
        "tag"
    ]
    assert (tag["name"], tag["found"], tag["sha"]) == ("v0.1.0a4", True, SHA)
    assert _project(migrated).released_at is None


def test_a_semver_pre_release_tag_does_not_mark_the_project_released(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """§6.1: a found `v1.0.0-rc.1` leaves `released_at` null; the final `v1.0.0` after it
    sets it."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "1.0.0-rc.1", "kind": "release", "release": {"version": "1.0.0-rc.1"}},
    ).json()
    github.tag("v1.0.0-rc.1")
    project_id = _project(migrated).id
    probe.observe_release(migrated, READER, project_id)
    assert owner.get(f"/projects/maintainer/maity/tasks/{release['id']}").json()["release"]["tag"][
        "found"
    ]
    assert _project(migrated).released_at is None
    assert not [e for e in _events(migrated, "state_changed") if "released_at" in e.payload]
    owner.patch(f"/projects/maintainer/maity/tasks/{release['id']}", {"status": "cancelled"})
    owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "1.0.0", "kind": "release", "release": {"version": "1.0.0"}},
    )
    github.tag("v1.0.0")
    probe.observe_release(migrated, READER, project_id, max_age=0)
    assert _project(migrated).released_at is not None


def test_merged_conflicting_branch_and_tag(owner: flow.Human, github: FakeGitHub) -> None:
    github.pull(4, merged=True)
    github.pull(5, head=OTHER, mergeable=False, mergeable_state="dirty")
    github.runs(OTHER, [])
    github.branch("agent-b/probe", OTHER)
    github.answers["/repos/acme/maity/git/ref/tags/v0.1.0"] = {
        "object": {"sha": "a" * 40, "type": "tag"}
    }
    github.answers[f"/repos/acme/maity/git/tags/{'a' * 40}"] = {"object": {"sha": SHA}}
    merged = owner.get("/projects/maintainer/maity/probe?pr=4").json()["pr"]
    assert (merged["state"], merged["mergeable"], merged["merge_sha"]) == ("merged", None, "f" * 40)
    conflicting = owner.get("/projects/maintainer/maity/probe?pr=5").json()["pr"]
    assert (conflicting["mergeable"], conflicting["checks"]) == ("conflicting", "none")
    body = owner.get("/projects/maintainer/maity/probe?branch=agent-b/probe&tag=v0.1.0").json()
    assert body["branch"] == {"name": "agent-b/probe", "head_sha": OTHER, "found": True}
    assert body["tag"]["sha"] == SHA and body["tag"]["found"] is True
    # The tag carries its own time (§11); the answer's is the oldest of its reads, and the
    # branch and the tag are read one after the other, maybe in different seconds.
    assert body["observed_at"] <= body["tag"]["observed_at"]
    missing = owner.get("/projects/maintainer/maity/probe?branch=gone").json()["branch"]
    assert missing == {"name": "gone", "head_sha": None, "found": False}


def test_a_spent_rate_limit_is_probe_unavailable_with_retry_at(
    owner: flow.Human, github: FakeGitHub
) -> None:
    """§11.4: while the source's budget is spent the probe says when it reads again."""
    from datetime import UTC, datetime, timedelta

    at = (datetime.now(UTC) + timedelta(minutes=10)).replace(microsecond=0)
    github.answers["/repos/acme/maity/pulls/9"] = forge.ForgeUnavailableError(
        "spent", rate_limited=True, retry_at=at
    )
    answer = owner.get("/projects/maintainer/maity/probe?pr=9")
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "probe_unavailable")
    assert answer.json()["error"]["details"]["retry_at"] == clock.rfc3339(at)


def test_an_unanswering_forge_is_probe_unavailable_with_the_last_observation(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    github.answers["/repos/acme/maity/pulls/9"] = forge.ForgeUnavailableError("503")
    first = owner.get("/projects/maintainer/maity/probe?pr=9")
    assert (first.status_code, first.json()["error"]["code"]) == (503, "probe_unavailable")
    assert first.json()["error"]["details"] == {}
    github.pull(9)
    owner.get("/projects/maintainer/maity/probe?pr=9")
    github.answers["/repos/acme/maity/pulls/9"] = forge.ForgeUnavailableError("503")
    again = owner.get("/projects/maintainer/maity/probe?pr=9&max_age=0").json()["error"]
    assert again["details"]["last"]["head_sha"] == SHA
    assert again["details"]["last"]["observed_at"] is not None


def test_a_probe_read_needs_a_ref(owner: flow.Human, github: FakeGitHub) -> None:
    response = owner.get("/projects/maintainer/maity/probe")
    assert response.json()["error"]["details"]["fields"] == {"pr": "one_of_pr_branch_tag_commit"}
    assert (
        owner.get("/projects/maintainer/maity/probe?branch=a%20b").json()["error"]["code"]
        == "invalid"
    )


def test_an_agent_reads_the_probe_with_project_read(
    owner: flow.Human, make_client: ClientFactory, github: FakeGitHub
) -> None:
    agent = flow.agent(make_client, owner)
    github.pull(3)
    assert agent.get("/projects/maintainer/maity/probe?pr=3").json()["pr"]["number"] == 3


@pytest.mark.parametrize(
    ("answer", "reason"), [(True, "private_without_grant"), (None, "no_grant")]
)
def test_a_private_repository_is_not_configured_and_only_an_admin_sees_why(
    owner: flow.Human,
    make_client: ClientFactory,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    answer: bool | None,
    reason: str,
) -> None:
    """§11.4: the instance token reads public repositories only."""
    agent = flow.agent(make_client, owner)
    sent: list[str] = []

    def send(_self: forge.Forge, path: str, query: Any = None, **_: Any) -> Any:
        sent.append(path)
        return None if answer is None else {"private": answer}

    monkeypatch.setattr(forge.Forge, "_get", REAL_GET)
    monkeypatch.setattr(forge.Forge, "_require_public", REAL_REQUIRE_PUBLIC)
    monkeypatch.setattr(forge.Forge, "_send", send)
    monkeypatch.setattr(forge, "_seen", {})
    refused = owner.get("/projects/maintainer/maity/probe?pr=3")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "probe_not_configured"
    assert refused.json()["error"]["details"] == {"reason": reason}
    hidden = agent.get("/projects/maintainer/maity/probe?pr=3").json()["error"]
    assert (hidden["code"], hidden["details"]) == ("probe_not_configured", {})
    assert sent == ["/repos/acme/maity"]


# --- the forge client ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("runs", "summary"),
    [
        ([], "none"),
        ([("a", "success"), ("b", "skipped")], "success"),
        ([("a", "success"), ("b", None)], "pending"),
        ([("a", None), ("b", "timed_out")], "failure"),
    ],
)
def test_checks_are_summed_up(
    github: FakeGitHub, runs: list[tuple[str, str | None]], summary: str
) -> None:
    github.runs(SHA, runs)
    assert READER.checks("acme/maity", SHA)[0] == summary


def test_the_token_never_follows_a_redirect_to_another_host() -> None:
    handler = forge._SameHostOnly()
    request = urllib.request.Request("https://api.github.com/repos/a/b")
    with pytest.raises(forge.ForgeUnavailableError):
        handler.redirect_request(request, None, 301, "Moved", {}, "https://evil.example/x")
    with pytest.raises(forge.NotCoveredError):  # nor within the API host (§11.4)
        handler.redirect_request(
            request, None, 301, "Moved", {}, "https://api.github.com/repositories/1"
        )


# --- reports (§6.6) ------------------------------------------------------------------------


def _reported_card(owner: flow.Human, make_client: ClientFactory, **report: Any) -> tuple[Any, str]:
    agent = flow.agent(make_client, owner)
    card = owner.post("/projects/maintainer/maity/tasks", {"title": "A card"}).json()
    assert agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {}).status_code == 200
    stored = agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/report", _report(**report))
    assert stored.status_code == 200, stored.text
    assert stored.json()["report"]["observed"] is None  # never awaited inside the write
    return agent, card["id"]


def test_the_probe_fills_a_report(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert report["mismatch"] is False
    observed = report["observed"]
    assert (observed["pr_state"], observed["pr_head_sha"], observed["checks"]) == (
        "open",
        SHA,
        "success",
    )
    assert observed["branch_head_sha"] == SHA and observed["observed_at"] is not None
    [event] = _events(migrated, "probe_observed")
    # The holder alone: an admin reads it without being named, and is not woken (§8.2).
    assert event.audience == [f"instance:{agent.id}#{agent.instance}"]
    read = owner.get("/projects/maintainer/maity/events").json()
    assert any(e["kind"] == "probe_observed" for e in read["items"])
    assert event.payload == {"task": card_id, "observed": observed, "mismatch": False}
    assert probe.observe_report(migrated, READER, card_id, max_age=60) is False  # nothing new


def test_a_head_the_forge_does_not_show_is_a_mismatch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7, head=OTHER)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    probe.observe_report(migrated, READER, card_id)
    assert (
        owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]["mismatch"]
        is True
    )
    [event] = _events(migrated, "probe_observed")
    assert event.audience == [f"instance:{agent.id}#{agent.instance}", "trust:admin"]


def test_an_observation_of_a_closed_card_wakes_nobody_without_a_mismatch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7)
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="done"))
    assert probe.observe_report(migrated, READER, card_id) is True
    [event] = _events(migrated, "probe_observed")
    assert event.audience == []
    assert event.payload["mismatch"] is False


def test_a_merged_head_other_than_the_reported_on_a_closed_card_wakes_nobody_and_stays_readable(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7, head=OTHER, state="closed", merged=True)
    _, card_id = _reported_card(owner, make_client)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="done"))
    probe.observe_report(migrated, READER, card_id)
    [event] = _events(migrated, "probe_observed")
    assert event.audience == []
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert (report["mismatch"], report["observed"]["pr_state"]) == (True, "merged")
    assert report["observed"]["pr_head_sha"] == OTHER


def test_an_observation_of_a_closed_card_with_a_mismatch_still_reaches_who_must_act(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.answers["/repos/acme/maity/pulls/7"] = None
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="done"))
    probe.observe_report(migrated, READER, card_id)
    [event] = _events(migrated, "probe_observed")
    assert event.audience == [f"instance:{agent.id}#{agent.instance}", "trust:admin"]


def test_a_pull_request_the_forge_does_not_have_is_a_mismatch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.answers["/repos/acme/maity/pulls/7"] = None
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)
    probe.observe_report(migrated, READER, card_id)
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert (report["mismatch"], report["observed"]["pr_state"]) == (True, None)
    assert report["observed"]["branch_head_sha"] == SHA


def test_a_deleted_branch_is_no_mismatch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7, merged=True)
    _, card_id = _reported_card(owner, make_client)
    probe.observe_report(migrated, READER, card_id)
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert (report["mismatch"], report["observed"]["branch_head_sha"]) == (False, None)
    assert report["observed"]["pr_state"] == "merged"


def test_a_failing_probe_leaves_the_report_for_the_next_round(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.answers["/repos/acme/maity/branches/agent-b%2Fprobe"] = forge.ForgeUnavailableError("x")
    _, card_id = _reported_card(owner, make_client)
    probe.sweep(migrated, READER)  # logged, not raised
    assert (
        owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]["observed"]
        is None
    )
    github.branch("agent-b/probe")
    github.pull(7)
    probe.sweep(migrated, READER)
    assert (
        owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]["observed"]
        is not None
    )


def test_the_worker_probes_right_after_a_report(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: fake(path))
    fake.pull(7)
    fake.branch("agent-b/probe")

    def with_token(**overrides: Any) -> Any:  # every app starts its worker
        return make_client(
            forge_instance_namespaces=frozenset({"maintainer"}),
            forge_github_token=TOKEN,
            **overrides,
        )

    human = flow.human(with_token, migrated)
    flow.project(human, "maity", repository=REPO)
    agent = flow.agent(with_token, human)
    card = human.post("/projects/maintainer/maity/tasks", {"title": "A card"}).json()
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/claim", {})
    agent.post(f"/projects/maintainer/maity/tasks/{card['id']}/report", _report())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        report = human.get(f"/projects/maintainer/maity/tasks/{card['id']}").json()["report"]
        if report["observed"] is not None:
            break
        time.sleep(0.05)
    assert report["observed"] is not None and report["mismatch"] is False


# --- the open release (§6.7) ---------------------------------------------------------------


def test_the_release_is_refreshed_and_turns_ready(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    owner.patch(
        f"/projects/maintainer/maity/tasks/{release['id']}",
        {"release": {"pull_requests_typed": [{"number": 1}]}},
    )
    github.pull(1)
    github.answers["/repos/acme/maity/git/ref/tags/v0.1.0"] = None
    project_id = _project(migrated).id
    assert len(_events(migrated, "release_ready")) == 1  # empty at creation, so ready
    assert probe.observe_release(migrated, READER, project_id) is True
    view = owner.get(f"/projects/maintainer/maity/tasks/{release['id']}").json()["release"]
    assert view["readiness"]["blocking"] == [{"reason": "pr_open", "pr": 1}]
    assert view["tag"]["found"] is False and view["tag"]["observed_at"] is not None
    events = _events(migrated, "probe_observed")  # one per changed ref
    assert [set(e.payload["observations"]) for e in events] == [{"pr:1"}, {"tag:v0.1.0"}]
    github.pull(1, merged=True)
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is True
    assert owner.get(f"/projects/maintainer/maity/tasks/{release['id']}").json()["release"][
        "readiness"
    ] == {
        "ready": True,
        "blocking": [],
    }
    assert len(_events(migrated, "release_ready")) == 2  # announced again on this turn
    assert (
        probe.observe_release(migrated, READER, project_id, max_age=0) is False
    )  # nothing changed
    assert len(_events(migrated, "probe_observed")) == 3


def test_whoever_sees_the_merge_first_announces_it(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    """GET /probe reads the merge before the worker does: the release card still
    gets its probe_observed, and release_ready comes at once, not a sweep later."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    owner.patch(
        f"/projects/maintainer/maity/tasks/{release['id']}",
        {"release": {"pull_requests_typed": [{"number": 1}]}},
    )
    github.pull(1)
    github.answers["/repos/acme/maity/git/ref/tags/v0.1.0"] = None
    project_id = _project(migrated).id
    probe.observe_release(migrated, READER, project_id)
    before = len(_events(migrated, "probe_observed"))
    ready_before = len(_events(migrated, "release_ready"))
    github.pull(1, merged=True)
    seen = owner.get("/projects/maintainer/maity/probe?pr=1&max_age=0").json()["pr"]
    assert seen["state"] == "merged"
    events = _events(migrated, "probe_observed")
    assert len(events) == before + 1
    assert events[-1].payload["task"] == release["id"]
    assert events[-1].payload["observations"]["pr:1"]["state"] == "merged"
    assert len(_events(migrated, "release_ready")) == ready_before + 1
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is False  # already known


# --- the review round on the probe -----------------------------------------------------------


def test_a_repository_the_token_cannot_see_leaves_the_report_unverified(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    github.answers["/repos/acme/maity"] = None  # private, and the token has no access

    def require_public(_self: forge.Forge, _repository: str, *, seconds: float = 600) -> None:
        # The check before a read still takes the "public" it kept (up to PUBLIC_SECONDS); the
        # question whether a 404 is an answer asks again (VISIBILITY_SECONDS) and gets the 404.
        if seconds < forge.PUBLIC_SECONDS:
            raise forge.NotCoveredError("no_grant")

    monkeypatch.setattr(forge.Forge, "_require_public", require_public)
    github.answers["/repos/acme/maity/pulls/7"] = None
    github.answers["/repos/acme/maity/branches/agent-b%2Fprobe"] = None
    _, card_id = _reported_card(owner, make_client)
    with pytest.raises(forge.ForgeUnavailableError):
        probe.observe_report(migrated, READER, card_id)
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert (report["observed"], report["mismatch"]) == (None, None)  # never a false mismatch
    answer = owner.get("/projects/maintainer/maity/probe?pr=7")
    # the 404 question is the visibility check itself: refused as the token does not cover it
    assert (answer.status_code, answer.headers["Maity-Error"]) == (409, "probe_not_configured")
    assert answer.json()["error"]["details"] == {"reason": "no_grant"}


def test_an_answer_of_another_shape_is_unavailable_not_a_crash(
    owner: flow.Human, github: FakeGitHub
) -> None:
    github.answers["/repos/acme/maity/pulls/3"] = {"state": "open"}  # no head, no base
    answer = owner.get("/projects/maintainer/maity/probe?pr=3")
    assert (answer.status_code, answer.headers["Maity-Error"]) == (503, "probe_unavailable")


def test_a_report_replaced_within_the_same_second_keeps_its_own_verdict(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    github.pull(7)
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)
    real_observe = probe.observe

    def a_second_report_arrives(*args: Any, **kwargs: Any) -> probe.Observation:
        observation = real_observe(*args, **kwargs)
        with migrated.begin() as conn:  # same reported_at, another head
            report = conn.execute(
                select(t.card.c.report).where(t.card.c.id == card_id)
            ).scalar_one()
            replaced = {**report, "head": OTHER, "remote_head": OTHER}
            conn.execute(t.card.update().where(t.card.c.id == card_id).values(report=replaced))
        return observation

    monkeypatch.setattr(probe, "observe", a_second_report_arrives)
    assert probe.observe_report(migrated, READER, card_id) is False
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert (report["head"], report["observed"]) == (OTHER, None)


def test_only_a_changed_verdict_is_announced_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(7)
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    time.sleep(1.1)  # observed_at moves on; nothing else does
    probe.observe_report(migrated, READER, card_id, max_age=0)
    reported = [e for e in _events(migrated, "probe_observed") if e.payload.get("task") == card_id]
    assert len(reported) == 1


def _reported_events(engine: Engine, card_id: str) -> list[Any]:
    return [e for e in _events(engine, "probe_observed") if e.payload.get("task") == card_id]


def _report_again(agent: flow.Human, card_id: str) -> None:
    again = agent.post(f"/projects/maintainer/maity/tasks/{card_id}/report", _report())
    assert again.status_code == 200, again.text
    assert again.json()["report"]["observed"] is None


def test_a_new_report_on_an_unchanged_pull_request_wakes_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """The agent reports again; the forge says what it said for the last report: stored on
    the new report and emitted to nobody, so the views that read every event show it filled
    (req-658tp9mj77ny)."""
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    _report_again(agent, card_id)
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    report = owner.get(f"/projects/maintainer/maity/tasks/{card_id}").json()["report"]
    assert report["observed"]["pr_head_sha"] == SHA and report["mismatch"] is False
    told, quiet = _reported_events(migrated, card_id)
    assert told.audience and quiet.audience == []
    assert quiet.payload == {"task": card_id, "observed": report["observed"], "mismatch": False}
    read = owner.get("/projects/maintainer/maity/events").json()["items"]
    assert [e["seq"] for e in read if e["kind"] == "probe_observed"][-1] == quiet.seq


def test_a_new_report_the_forge_contradicts_again_wakes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """A second wrong head is news to the holder, though the forge says what it said."""
    github.pull(7, head=OTHER)
    github.branch("agent-b/probe", head=OTHER)
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    third = "c" * 40
    pr = {**_report()["pr"], "head": third}
    again = agent.post(
        f"/projects/maintainer/maity/tasks/{card_id}/report",
        _report(head=third, remote_head=third, pr=pr),
    )
    assert again.status_code == 200, again.text
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    first, second = _reported_events(migrated, card_id)
    assert first.payload["mismatch"] is second.payload["mismatch"] is True
    assert second.audience == first.audience != []


def test_a_new_holder_is_told_what_the_last_one_was(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """The last observation told the earlier holder: the one now holding the card is told it."""
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    _report_again(agent, card_id)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(claim_instance="zz99"))
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _, second = _reported_events(migrated, card_id)
    assert second.audience == [f"instance:{agent.id}#zz99"]


def test_an_observation_that_woke_nobody_told_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """Observed on a closed card (to nobody), then reopened: the holder's next report is told."""
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="done"))
    assert probe.observe_report(migrated, READER, card_id) is True
    with migrated.begin() as conn:
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(status="in_progress"))
    _report_again(agent, card_id)
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    quiet, told = _reported_events(migrated, card_id)
    assert quiet.audience == [] and told.audience == [f"instance:{agent.id}#{agent.instance}"]


@pytest.mark.parametrize(
    "change",
    ["checks", "pr_state", "pr_head_sha", "branch_head_sha"],
)
def test_a_new_report_wakes_when_the_pull_request_changed(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    change: str,
) -> None:
    """Each part of the observation, changed since the last report's, is announced."""
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    _report_again(agent, card_id)
    if change == "checks":
        github.runs(SHA, [("ci / sqlite", "failure")])
    elif change == "pr_state":
        github.pull(7, merged=True)
    elif change == "pr_head_sha":
        github.pull(7, head=OTHER)
    else:
        github.branch("agent-b/probe", head=OTHER)
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    first, second = _reported_events(migrated, card_id)
    assert first.payload["observed"][change] != second.payload["observed"][change]


def test_a_report_after_its_announced_one_was_redacted_is_announced(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """A redacted event says nothing: the next report's observation is told again."""
    github.pull(7)
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    with migrated.begin() as conn:
        conn.execute(
            update(t.event).where(t.event.c.kind == "probe_observed").values(redacted=True)
        )
    _report_again(agent, card_id)
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _, again = _reported_events(migrated, card_id)
    assert again.audience != []


def _release_with_pull(owner: flow.Human, migrated: Engine, github: FakeGitHub) -> str:
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    owner.patch(
        f"/projects/maintainer/maity/tasks/{release['id']}",
        {"release": {"pull_requests_typed": [{"number": 1}]}},
    )
    github.pull(1)
    github.tag("v0.1.0")
    project_id = str(_project(migrated).id)
    assert probe.observe_release(migrated, READER, project_id) is True
    return project_id


def test_a_mergeable_state_settling_wakes_nobody(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """The forge computes `mergeable` lazily: `unknown` and `mergeable` take turns on an
    unchanged pull request. Stored, but not announced."""
    project_id = _release_with_pull(owner, migrated, github)
    before = len(_events(migrated, "probe_observed"))
    for mergeable in (None, True, None):
        github.pull(
            1, mergeable=mergeable, mergeable_state="unknown" if mergeable is None else "clean"
        )
        assert probe.observe_release(migrated, READER, project_id, max_age=0) is True
    stored = probe.last(migrated, project_id, "pr", "1")
    assert stored is not None and stored.data["mergeable"] == "unknown"
    assert len(_events(migrated, "probe_observed")) == before


def test_a_pull_request_that_starts_or_stops_conflicting_wakes(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    project_id = _release_with_pull(owner, migrated, github)
    before = len(_events(migrated, "probe_observed"))
    github.pull(1, mergeable=False, mergeable_state="dirty")
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is True
    github.pull(1, mergeable=None, mergeable_state="unknown")  # out of the conflict
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is True
    events = _events(migrated, "probe_observed")[before:]
    assert [e.payload["observations"]["pr:1"]["mergeable"] for e in events] == [
        "conflicting",
        "unknown",
    ]


def test_a_round_ends_at_the_first_read_the_forge_does_not_answer(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    for _ in range(3):
        _reported_card(owner, make_client)
    github.answers["/repos/acme/maity/branches/agent-b%2Fprobe"] = forge.ForgeUnavailableError(
        "rate limited"
    )
    probe.sweep(migrated, READER)
    assert len(github.calls) == 1  # not one timeout per card


def test_a_set_stop_ends_the_round_before_the_next_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    _reported_card(owner, make_client)
    stop = threading.Event()
    stop.set()
    probe.sweep(migrated, READER, stop)
    assert github.calls == []


def test_a_new_repository_starts_without_the_old_observations(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    github.pull(3)
    owner.get("/projects/maintainer/maity/probe?pr=3")
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_observation)).all()
    moved = owner.patch(
        "/projects/maintainer/maity", {"repository": {"url": "https://github.com/acme/maity-next"}}
    )
    assert moved.status_code == 200, moved.text
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_observation)).all() == []


def test_a_slow_read_that_started_first_never_replaces_a_newer_one(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow read of "open" starts; meanwhile a fast read sees "merged" and is
    stored. The slow one ends last but is the older observation, and stays out."""
    project = _project(migrated)
    github.pull(1)  # what the slow read will see
    real_read = probe._read
    calls = [0]

    def slow_then_fast(*args: Any) -> dict[str, Any]:
        calls[0] += 1
        if calls[0] == 1:
            seen = real_read(*args)  # "open", as the forge said when this read began
            github.pull(1, merged=True)
            probe.observe(migrated, READER, project, "pr", "1", 0)  # the fast read, nested
            return seen
        return real_read(*args)

    monkeypatch.setattr(probe, "_read", slow_then_fast)
    probe.observe(migrated, READER, project, "pr", "1", 0)
    stored = probe.last(migrated, project.id, "pr", "1")
    assert stored is not None and stored.data["state"] == "merged"


def test_each_round_starts_at_another_project() -> None:
    """A round ends at its first unanswered read; turning the order spreads the reads."""
    probe._turns.clear()
    firsts = {probe._rotated(["a", "b", "c"], "sweep")[0] for _ in range(3)}
    assert firsts == {"a", "b", "c"}
    assert probe._rotated([], "sweep") == []


def test_the_sweep_and_the_merge_round_turn_on_their_own() -> None:
    """Due together after a reset, the two kinds of round each still reach every
    project: a shared counter would start one of them at the same project each time."""
    probe._turns.clear()
    merges, sweeps = [], []
    for _ in range(4):
        merges.append(probe._rotated(["a", "b"], "merges")[0])
        sweeps.append(probe._rotated(["a", "b"], "sweep")[0])
    assert set(merges) == {"a", "b"} and set(sweeps) == {"a", "b"}


def _other_project_report(owner: flow.Human, make_client: ClientFactory, github: FakeGitHub) -> str:
    """A report in a second project, acme/other, seen open once."""
    flow.project(owner, "other", repository={**REPO, "url": "https://github.com/acme/other"})
    agent = flow.agent(make_client, owner, "other")
    base = "/projects/maintainer/other/tasks"
    card = owner.post(base, {"title": "Another card"}).json()
    assert agent.post(f"{base}/{card['id']}/claim", {}).status_code == 200
    url = "https://github.com/acme/other/pull/7"
    body = _report(pr={"number": 7, "url": url, "head": SHA, "state": "open"})
    assert agent.post(f"{base}/{card['id']}/report", body).status_code == 200
    github.answers["/repos/acme/other"] = {"full_name": "acme/other"}
    for path in ("pulls/7", "branches/agent-b%2Fprobe"):
        github.answers[f"/repos/acme/other/{path}"] = github.answers[f"/repos/acme/maity/{path}"]
    return str(card["id"])


def _observed(engine: Engine, card_id: str) -> Any:
    with engine.connect() as conn:
        report = conn.execute(select(t.card.c.report).where(t.card.c.id == card_id)).scalar_one()
    return report["observed"]


@pytest.mark.parametrize("reason", ["no_grant", "private_without_grant"])
def test_a_project_no_source_covers_costs_the_others_nothing(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    reason: str,
) -> None:
    github.pull(7)
    github.branch("agent-b/probe")
    _, covered = _reported_card(owner, make_client)
    other = _other_project_report(owner, make_client, github)
    assert probe.observe_report(migrated, READER, other) is True
    assert probe.observe_report(migrated, READER, covered) is True
    with migrated.begin() as conn:  # the refused report comes first in the re-reads
        row = conn.execute(select(t.card).where(t.card.c.id == other)).one()
        other_project = row.project_id
        older = {**row.report["observed"], "observed_at": "2020-01-01T00:00:00Z"}
        conn.execute(
            update(t.card)
            .where(t.card.c.id == other)
            .values(report={**row.report, "observed": older})
        )
    for path in list(github.answers):
        if path.startswith("/repos/acme/other"):
            github.answers[path] = forge.NotCoveredError(reason)
    github.pull(7, head="b" * 40)  # what a new read of the covered project sees
    monkeypatch.setattr(probe, "MAX_AGE", 0)
    monkeypatch.setattr(probe, "REREAD_PER_ROUND", 1)  # the refused report must not use it up
    with caplog.at_level("WARNING", logger="maity_hub.probe"):
        probe.sweep(migrated, READER)
    assert _observed(migrated, covered)["pr_head_sha"] == "b" * 40
    assert _observed(migrated, other)["pr_head_sha"] == SHA
    lines = [r.getMessage() for r in caplog.records if reason in r.getMessage()]
    assert lines == [f"probe: project {other_project}: no source covers the repository ({reason})"]


def test_a_project_no_source_covers_is_asked_once_a_round(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The first refusal takes the project's other jobs out of the round: one log line."""
    github.pull(7)
    github.branch("agent-b/probe")
    _reported_card(owner, make_client)
    other = _other_project_report(owner, make_client, github)
    assert probe.observe_report(migrated, READER, other) is True
    with migrated.connect() as conn:
        other_project = conn.execute(
            select(t.card.c.project_id).where(t.card.c.id == other)
        ).scalar_one()
    releases: list[str] = []
    links: list[str] = []

    def refused(_engine: Engine, _fg: Any, project_id: str) -> None:
        releases.append(project_id)
        if project_id == other_project:
            raise forge.NotCoveredError("no_grant")

    monkeypatch.setattr(probe, "observe_release", refused)
    monkeypatch.setattr(probe, "observe_links", lambda _e, _f, p: links.append(p))
    monkeypatch.setattr(probe, "MAX_AGE", 0)
    before = _observed(migrated, other)
    with caplog.at_level("WARNING", logger="maity_hub.probe"):
        probe.sweep(migrated, READER)
    assert releases.count(other_project) == 1
    assert other_project not in links and len(links) == 1  # the covered project still has its turn
    assert _observed(migrated, other) == before  # nor is its report read again
    lines = [r.getMessage() for r in caplog.records if "no_grant" in r.getMessage()]
    assert lines == [f"probe: project {other_project}: no source covers the repository (no_grant)"]


def test_a_project_whose_stored_url_names_no_repository_ends_only_its_own_turn(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A URL stored before the write checked it (`https://github.com/acme/`) is refused at
    the forge's door (§6.1); the round goes on with the other projects, as for one no
    source covers, and does not end at that project."""
    github.pull(7)
    github.branch("agent-b/probe")
    _reported_card(owner, make_client)
    other = _other_project_report(owner, make_client, github)
    assert probe.observe_report(migrated, READER, other) is True
    with migrated.connect() as conn:
        other_project = conn.execute(
            select(t.card.c.project_id).where(t.card.c.id == other)
        ).scalar_one()
    releases: list[str] = []
    links: list[str] = []

    def short_url(_engine: Engine, fg: Any, project_id: str) -> None:
        releases.append(project_id)
        if project_id == other_project:  # the read the stored URL would make, as made:
            # through the real `_get`, with the operator's token and no grant
            assert fg.token is not None and fg.granted is None
            repository = forge.repository_of("https://github.com/acme/")
            REAL_GET(fg, f"/repos/{repository}/releases?per_page=1")

    monkeypatch.setattr(probe, "observe_release", short_url)
    monkeypatch.setattr(probe, "observe_links", lambda _e, _f, p: links.append(p))
    monkeypatch.setattr(probe, "MAX_AGE", 0)
    for _ in range(2):  # whichever project the round starts at
        links.clear()
        probe.sweep(migrated, READER)
        assert other_project not in links and len(links) == 1, links
    assert not any("/repos/acme//" in call for call in github.calls)


def test_a_merge_round_goes_on_past_a_project_no_source_covers(
    monkeypatch: pytest.MonkeyPatch, owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    flow.project(owner, "other", repository={**REPO, "url": "https://github.com/acme/other"})
    with migrated.begin() as conn:
        projects = conn.execute(select(t.project.c.id)).scalars().all()
        for project_id in projects:
            conn.execute(
                insert(t.ticker_source).values(project_id=project_id, merges_since=clock.now())
            )
    seen: list[str] = []

    def announce(_engine: Engine, _fg: Any, project_id: str, *_rest: Any) -> None:
        seen.append(project_id)
        raise forge.NotCoveredError("no_grant")

    monkeypatch.setattr(probe, "announce_merges", announce)
    probe.merge_sweep(migrated, READER)
    assert sorted(seen) == sorted(projects)


# --- the required check (§6.1, §6.6) and `?commit=` (§11) ----------------------------------------


@pytest.mark.parametrize(
    ("runs", "status"),
    [
        ([("ci-ok", "success")], "success"),
        ([("ci-ok", "skipped")], "failure"),
        ([("ci-ok", "neutral")], "failure"),
        ([("ci-ok", "timed_out")], "failure"),
        ([("ci-ok", "cancelled")], "cancelled"),
        ([("ci-ok", None)], "pending"),
        ([("ci-ok", "success"), ("ci-ok", "cancelled")], "cancelled"),
        ([("ci-ok", "cancelled"), ("ci-ok", None)], "pending"),
        ([("ci-ok", None), ("ci-ok", "failure")], "failure"),
        ([("ci / sqlite", "success")], "missing"),
    ],
)
def test_the_required_check_takes_the_worst_of_its_name(
    runs: list[tuple[str, str | None]], status: str
) -> None:
    detail = [{"name": n, "status": r or "pending"} for n, r in runs]  # as `checks()` reads them
    assert forge.required_check("ci-ok", "success", detail) == {"name": "ci-ok", "status": status}


def test_the_required_check_is_unknown_on_a_partial_read_and_null_without_a_name() -> None:
    """§11.4: never `missing` from a read that did not see every check."""
    assert forge.required_check("ci-ok", "unknown", []) == {"name": "ci-ok", "status": "unknown"}
    assert forge.required_check(None, "success", [{"name": "ci-ok", "status": "success"}]) is None


def _name_the_check(owner: flow.Human, name: str | None) -> None:
    named = owner.patch(
        "/projects/maintainer/maity", {"repository": {**REPO, "required_check": name}}
    )
    assert named.status_code == 200, named.text


def test_a_pull_request_read_carries_the_required_check(
    owner: flow.Human, github: FakeGitHub
) -> None:
    _name_the_check(owner, "ci / sqlite")
    github.pull(3)
    body = owner.get("/projects/maintainer/maity/probe?pr=3").json()
    assert body["pr"]["required_check"] == {"name": "ci / sqlite", "status": "success"}
    github.answers["/repos/acme/maity/pulls/4"] = None
    missing = owner.get("/projects/maintainer/maity/probe?pr=4").json()
    assert missing["pr"] == {"number": 4, "found": False}


def _commit(github: FakeGitHub, sha: str, runs: list[tuple[str, str | None]]) -> None:
    github.answers[f"/repos/acme/maity/git/commits/{sha}"] = {"sha": sha}
    github.runs(sha, runs)


def test_a_commit_read_has_the_contract_shape(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)  # the floor has its own test
    _name_the_check(owner, "ci-ok")
    _commit(github, SHA, [("ci-ok", "success"), ("lint", None)])
    github.branch("main", head=OTHER)
    body = owner.get(f"/projects/maintainer/maity/probe?commit={SHA.upper()}").json()
    assert (body["pr"], body["branch"], body["tag"]) == (None, None, None)
    assert body["commit"] == {
        "sha": SHA,
        "found": True,
        "checks": "pending",
        "checks_detail": [
            {"name": "ci-ok", "status": "success"},
            {"name": "lint", "status": "pending"},
        ],
        "required_check": {"name": "ci-ok", "status": "success"},
        "branch_head_sha": OTHER,
        "ahead": True,
    }
    github.branch("main", head=SHA)
    again = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}&max_age=0").json()
    assert (again["commit"]["branch_head_sha"], again["commit"]["ahead"]) == (SHA, False)


def test_a_commit_the_forge_does_not_have_is_found_false_and_reads_no_branch(
    owner: flow.Human, github: FakeGitHub
) -> None:
    github.answers[f"/repos/acme/maity/git/commits/{OTHER}"] = forge.ForgeUnavailableError(
        "No commit found for SHA", status=422
    )
    body = owner.get(f"/projects/maintainer/maity/probe?commit={OTHER}").json()
    assert body["commit"] == {"sha": OTHER, "found": False}
    assert not any("/branches/" in call for call in github.calls)


@pytest.mark.parametrize("sha", ["abc1234", SHA + "0", "g" * 40])
def test_a_commit_that_is_no_full_sha_is_invalid(
    owner: flow.Human, github: FakeGitHub, sha: str
) -> None:
    response = owner.get(f"/projects/maintainer/maity/probe?commit={sha}")
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {"commit": "not_a_sha"}
    assert github.calls == []


def test_a_refused_branch_reads_as_null_and_a_spent_budget_drops_the_commit_read(
    owner: flow.Human, github: FakeGitHub
) -> None:
    """§6.13: refused without the budget being spent, `branch_head_sha`/`ahead` are null,
    never `false`; a spent budget drops the read as a whole."""
    _commit(github, SHA, [("ci-ok", "success")])
    branch = "/repos/acme/maity/branches/main"
    github.answers[branch] = forge.ForgeUnavailableError("refused", status=403)
    body = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()
    assert (body["commit"]["branch_head_sha"], body["commit"]["ahead"]) == (None, None)
    github.answers[branch] = forge.ForgeUnavailableError("later", status=403, rate_limited=True)
    _commit(github, OTHER, [("ci-ok", "success")])
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={OTHER}")
    assert dropped.status_code == 503
    assert dropped.json()["error"]["code"] == "probe_unavailable"


@pytest.mark.parametrize(
    ("status", "unanswered"),
    [(None, True), (502, True), (503, False)],
    ids=["no-status", "server-error-head", "server-error-undecodable"],
)
def test_a_branch_read_without_a_whole_answer_drops_the_commit_read_and_keeps_the_last(
    owner: flow.Human,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    status: int | None,
    unanswered: bool,
) -> None:
    """A branch read that got no whole answer (a cut transfer, a timeout), whatever its head
    said, or a server error (a 5xx whose body did not decode included) is no refusal: the
    commit read is dropped, never stored with null `branch_head_sha`/`ahead`, and the last
    answer stays."""
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    _commit(github, SHA, [("ci-ok", "success")])
    github.branch("main", head=OTHER)
    first = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()
    assert first["commit"]["branch_head_sha"] == OTHER
    github.answers["/repos/acme/maity/branches/main"] = forge.ForgeUnavailableError(
        "the forge did not answer: unavailable", status=status, unanswered=unanswered
    )
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}&max_age=0")
    assert dropped.status_code == 503
    kept = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()
    assert (kept["commit"]["branch_head_sha"], kept["commit"]["ahead"]) == (OTHER, True)


def _checked_card(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> tuple[Any, str]:
    """A reported card whose last observation told its holder `ci-ok: success`."""
    _name_the_check(owner, "ci-ok")
    github.pull(7)
    github.runs(SHA, [("ci-ok", "success")])
    github.branch("agent-b/probe")
    agent, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    [told] = _reported_events(migrated, card_id)
    assert told.audience and told.payload["observed"]["required_check"] == {
        "name": "ci-ok",
        "status": "success",
    }
    return agent, card_id


def test_a_required_check_status_change_wakes_the_holder(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """§6.6: a skipped run leaves the summary `success`; the required check fails."""
    _, card_id = _checked_card(owner, make_client, migrated, github)
    github.runs(SHA, [("ci-ok", "skipped")])
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _, changed = _reported_events(migrated, card_id)
    assert changed.payload["observed"]["checks"] == "success"
    assert changed.payload["observed"]["required_check"]["status"] == "failure"
    assert changed.audience != []


def test_a_renamed_required_check_wakes_nobody_whatever_its_status(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """spq4's P3 on #1295: a rename with a status change is no news from the forge; a later
    status change under the new name is."""
    _, card_id = _checked_card(owner, make_client, migrated, github)
    _name_the_check(owner, "ci / sqlite")  # its status: `missing`
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _, renamed = _reported_events(migrated, card_id)
    assert renamed.payload["observed"]["required_check"] == {
        "name": "ci / sqlite",
        "status": "missing",
    }
    assert renamed.audience == []
    github.runs(SHA, [("ci-ok", "success"), ("ci / sqlite", "success")])
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    *_, now_success = _reported_events(migrated, card_id)
    assert now_success.payload["observed"]["required_check"]["status"] == "success"
    assert now_success.audience != []  # the same name as the last observation: news


def test_a_required_check_cleared_or_named_first_wakes_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    _, card_id = _checked_card(owner, make_client, migrated, github)
    _name_the_check(owner, None)
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _, cleared = _reported_events(migrated, card_id)
    assert cleared.payload["observed"]["required_check"] is None
    assert cleared.audience == []
    _name_the_check(owner, "ci-ok")  # named again, as the last told: nothing new either
    github.runs(SHA, [("ci-ok", "success"), ("lint", "success")])
    _name_the_check(owner, "lint")  # a first name the readers were never told
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    *_, first = _reported_events(migrated, card_id)
    assert first.payload["observed"]["required_check"] == {"name": "lint", "status": "success"}
    assert first.audience == []


def test_a_required_check_renamed_back_is_compared_with_the_last_observation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """nyh5's P2 on #1306: A, B, A again; the baseline is the last stored observation, so the
    second rename is a silent new baseline too, whatever the status under A meanwhile."""
    _, card_id = _checked_card(owner, make_client, migrated, github)
    _name_the_check(owner, "lint")
    github.runs(SHA, [("ci-ok", "success"), ("lint", "success")])
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    github.runs(SHA, [("ci-ok", "skipped"), ("lint", "success")])
    _name_the_check(owner, "ci-ok")
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    *_, back = _reported_events(migrated, card_id)
    assert back.payload["observed"]["required_check"] == {"name": "ci-ok", "status": "failure"}
    assert back.audience == []


def test_a_status_change_after_a_rename_and_a_new_report_wakes_the_holder(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """e5kk's P2 on #1306: after a silent rename and a new report, the first status change
    under the new name is news, also on the first read for the new report: compared with the
    last observation whatever its audience, not with the last one told."""
    agent, card_id = _checked_card(owner, make_client, migrated, github)
    _name_the_check(owner, "lint")
    github.runs(SHA, [("ci-ok", "success"), ("lint", "success")])
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    _report_again(agent, card_id)  # `report.observed` is null again
    github.runs(SHA, [("ci-ok", "success"), ("lint", "skipped")])  # the summary stays
    assert probe.observe_report(migrated, READER, card_id, max_age=0) is True
    *_, failed = _reported_events(migrated, card_id)
    assert failed.payload["observed"]["checks"] == "success"
    assert failed.payload["observed"]["required_check"] == {"name": "lint", "status": "failure"}
    assert failed.audience != []


def test_a_commit_read_is_stored_whole_or_not_at_all(owner: flow.Human, github: FakeGitHub) -> None:
    """e5kk's P1 on #1306: a branch read refused by a spent budget stores no commit row,
    so no later read finds a commit observation without `branch_head_sha`/`ahead`."""
    _commit(github, SHA, [("ci-ok", "success")])
    branch = "/repos/acme/maity/branches/main"
    github.answers[branch] = forge.ForgeUnavailableError("later", status=403, rate_limited=True)
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}")
    assert dropped.status_code == 503
    assert "last" not in dropped.json()["error"]["details"]
    github.answers.pop(branch)
    github.branch("main", head=OTHER)
    body = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()
    assert (body["commit"]["branch_head_sha"], body["commit"]["ahead"]) == (OTHER, True)


def test_the_last_commit_observation_on_a_spent_budget_has_the_contract_shape(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """e5kk's P1 on #1306: `details.last` is the §6.13 shape, not the stored row."""
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    _name_the_check(owner, "ci-ok")
    _commit(github, SHA, [("ci-ok", "success")])
    github.branch("main", head=OTHER)
    first = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()["commit"]
    for path in [p for p in github.answers if SHA in p or p.endswith("/branches/main")]:
        github.answers[path] = forge.ForgeUnavailableError("later", status=403, rate_limited=True)
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}&max_age=0")
    assert dropped.status_code == 503
    last = dropped.json()["error"]["details"]["last"]
    assert {k: v for k, v in last.items() if k != "observed_at"} == first


def test_review_last_preserves_complete_refused_branch(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """nyh5's P2 on #1306: a branch refused without a spent budget is a complete answer with
    `branch_head_sha`/`ahead` null. `details.last` is that answer, not the commit joined with
    an older branch read the refusal left in the cache."""
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    _name_the_check(owner, "ci-ok")
    _commit(github, SHA, [("ci-ok", "success")])
    github.branch("main", head=SHA)
    first = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}").json()["commit"]
    assert (first["branch_head_sha"], first["ahead"]) == (SHA, False)
    branch = "/repos/acme/maity/branches/main"
    github.answers[branch] = forge.ForgeUnavailableError("refused", status=403)
    refused = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}&max_age=0")
    assert refused.status_code == 200, refused.text
    second = refused.json()["commit"]
    assert (second["branch_head_sha"], second["ahead"]) == (None, None)
    commit = f"/repos/acme/maity/git/commits/{SHA}"
    github.answers[commit] = forge.ForgeUnavailableError("later", status=403, rate_limited=True)
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={SHA}&max_age=0")
    assert dropped.status_code == 503
    last = dropped.json()["error"]["details"]["last"]
    assert {k: v for k, v in last.items() if k != "observed_at"} == {
        k: v for k, v in second.items() if k != "observed_at"
    }


def test_review_last_keeps_the_not_found_answer(
    owner: flow.Human, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dzse's nit on #1306: a commit the forge does not know is a complete answer too, so a
    later read dropped for a spent budget shows it as `details.last`, not nothing."""
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    github.answers[f"/repos/acme/maity/git/commits/{OTHER}"] = None
    first = owner.get(f"/projects/maintainer/maity/probe?commit={OTHER}").json()["commit"]
    assert first == {"sha": OTHER, "found": False}
    commit = f"/repos/acme/maity/git/commits/{OTHER}"
    github.answers[commit] = forge.ForgeUnavailableError("later", status=403, rate_limited=True)
    dropped = owner.get(f"/projects/maintainer/maity/probe?commit={OTHER}&max_age=0")
    assert dropped.status_code == 503
    last = dropped.json()["error"]["details"]["last"]
    assert last is not None
    assert {k: v for k, v in last.items() if k != "observed_at"} == first


def test_a_slower_commit_answer_never_replaces_a_newer_kept_one(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dzse's nit on #1306: an answer read earlier but kept last stays out once a newer
    answer was kept in between (the check under the project lock in `_kept`, as in `_put`)."""
    project = _project(migrated)
    now = clock.now()
    older = probe.CommitObservation({"sha": SHA, "found": False}, now, True)
    newer_data = {"sha": SHA, "found": True, "checks": "success", "checks_detail": []}
    newer = probe.CommitObservation(
        {**newer_data, "required_check": None, "branch_head_sha": SHA, "ahead": False},
        now + timedelta(seconds=5),
        True,
    )
    real_transaction = events.transaction
    raced = [False]

    def newer_kept_first(engine: Engine) -> Any:
        if not raced[0]:  # the older answer passed the first look; the newer one wins the lock
            raced[0] = True
            probe._kept(engine, project, SHA, newer)
        return real_transaction(engine)

    monkeypatch.setattr(probe, "transaction", newer_kept_first)
    probe._kept(migrated, project, SHA, older)
    assert raced[0]
    last = probe.last_commit(migrated, project, SHA)
    assert last is not None and last.data["found"] is True
    assert last.observed_at == newer.observed_at


# --- the forge budget and the worker's bounds -------------------------------------------------


def _rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.forge_observation)).all())


def test_a_flood_of_unknown_refs_stores_nothing_and_keeps_a_bounded_few(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reader's look at refs the forge does not have, and the project's records name
    nowhere, stores no observation; the process keeps at most MISSING_KEPT of them, each
    answering the cache and `details.last` as a stored one would."""
    monkeypatch.setattr(probe, "MISSING_KEPT", 8)
    base = "/projects/maintainer/maity/probe"
    for n in range(40):
        body = owner.get(f"{base}?branch=nobody-{n}&tag=v0.0.{n}&pr={100 + n}").json()
        assert (body["branch"]["found"], body["tag"]["found"], body["pr"]["found"]) == (
            False,
            False,
            False,
        )
        sha = f"{n:040x}"
        assert owner.get(f"{base}?commit={sha}").json()["commit"] == {"sha": sha, "found": False}
    assert _rows(migrated) == []
    assert len(probe._missing) == 8
    calls = len(github.calls)
    again = owner.get(f"{base}?pr=139").json()
    assert again["pr"]["found"] is False and again["fresh"] is False
    assert len(github.calls) == calls, "the kept answer answers within max_age"
    github.answers["/repos/acme/maity/pulls/139"] = forge.ForgeUnavailableError("later")
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)  # the floor has its own test
    dropped = owner.get(f"{base}?pr=139&max_age=0").json()["error"]["details"]
    assert dropped["last"]["found"] is False


def test_a_missing_ref_the_project_names_is_stored(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project's own reads (a report, the release, a link) store a missing ref as before,
    and a ref with an observation stored is stored when a reader finds it gone."""
    monkeypatch.setattr(probe, "FORCED_FLOOR", 0)
    project = _project(migrated)
    probe.observe(migrated, READER, project, "pr", "77")
    github.branch("short-lived")
    owner.get("/projects/maintainer/maity/probe?branch=short-lived")
    del github.answers["/repos/acme/maity/branches/short-lived"]
    gone = owner.get("/projects/maintainer/maity/probe?branch=short-lived&max_age=0").json()
    assert gone["branch"]["found"] is False
    stored = {(row.kind, row.ref): row.data["found"] for row in _rows(migrated)}
    assert stored == {("pr", "77"): False, ("branch", "short-lived"): False}


def test_a_flood_of_webhook_deliveries_waits_as_one_job_per_project_and_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every delivery that names merges of a project waits in one scan, each named pull
    request keeping its delivery up to NAMED_KEPT; a deployment's deliveries wait as one read
    of it; a report or links once each."""
    worker = probe.Worker(None, READER)  # type: ignore[arg-type]  # never started
    for n in range(500):
        worker.merges_now("prj-a", f"delivery-{n}", n)
        worker.deploy_now("prj-a", 9, f"deploy-{n}", GH_URL)
        worker.report_stored("tsk-a")
    worker.merges_now("prj-b", None, None)
    worker.deploy_now("prj-a", 10, "deploy-10", GH_URL)
    jobs = [worker.jobs.get_nowait() for _ in range(worker.jobs.qsize())]
    assert jobs == [
        ("merges", "prj-a"),
        ("deploy", "prj-a", 9, GH_URL),
        "tsk-a",
        ("merges", "prj-b"),
        ("deploy", "prj-a", 10, GH_URL),
    ]
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(probe, "announce_merges", lambda *args: seen.append(args[2:]))
    monkeypatch.setattr(probe, "announce_deploy", lambda *args: seen.append(args[2:]))
    for job in jobs[:2]:
        assert job is not None
        worker._do(job)
    named = {n: f"delivery-{n}" for n in range(probe.NAMED_KEPT)}
    assert seen == [("prj-a", None, None, named), ("prj-a", 9, "deploy-0", None, GH_URL)]
    worker.merges_now("prj-a", "delivery-new", 1)  # taken off the queue: a new job
    assert worker.jobs.get_nowait() == ("merges", "prj-a")


def test_the_probe_queue_is_bounded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Past QUEUE_MAX a job is left to the rounds, and the producer never waits."""
    monkeypatch.setattr(probe, "QUEUE_MAX", 5)
    worker = probe.Worker(None, READER)  # type: ignore[arg-type]  # never started
    with caplog.at_level("WARNING", logger="maity_hub.probe"):
        for n in range(50):
            worker.report_stored(f"tsk-{n}")
            worker.deploy_now("prj-a", n, None, GH_URL)
    assert worker.jobs.qsize() == 5 and len(worker._pending) == 5
    assert "probe: the queue is full; a report job waits for the next round" in caplog.messages
    # A deployment, which no round reads, is kept for the next merge round, at most
    # DEPLOYS_KEPT per project; one past the bound is dropped, and the log says so.
    assert "probe: the queue is full; a deploy job waits for the next round" in caplog.messages
    kept_ids = [d for d, _, _, _ in worker.kept.of("prj-a")]
    assert len(kept_ids) == probe.DEPLOYS_KEPT
    assert kept_ids[-1] == 49, "the newest kept, the oldest dropped"
    assert "probe: 1 kept deploy job(s) dropped, past the bound" in caplog.messages
    assert not any("prj-a" in m for m in caplog.messages)
    worker.jobs.get_nowait()
    worker._taken("tsk-0")
    worker.report_stored("tsk-late")  # room again
    assert "tsk-late" in worker._pending


def test_an_ask_that_meets_a_full_queue_loses_no_job_asked_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second ask of the same merge scan, made while the first finds the queue full, either
    joins a job that is on the queue or queues one itself: it never joins one that is then
    left out. The second ask runs on another thread while the first is inside the queue."""
    worker = probe.Worker(None, READER)  # type: ignore[arg-type]  # never started
    real_put = worker.jobs.put_nowait
    second: list[threading.Thread] = []
    full_once = [True]

    def put_nowait(item: Any) -> None:
        if full_once[0]:
            full_once[0] = False
            asking = threading.Thread(target=worker.merges_now, args=("prj-a", "d-two", 2))
            asking.start()
            asking.join(timeout=0.3)  # it waits for the first ask, or joins its job
            second.append(asking)
            raise queue.Full
        real_put(item)

    monkeypatch.setattr(worker.jobs, "put_nowait", put_nowait)
    worker.merges_now("prj-a", "d-one", 1)
    second[0].join(timeout=5)
    assert worker.jobs.qsize() == 1, "the second ask is on the queue"
    assert worker._pending[("merges", "prj-a")] == {2: "d-two"}


def _missing_pr_then(owner: flow.Human, github: FakeGitHub, ref: str) -> None:
    """A reader looks first: the answer is kept in the process, nothing stored."""
    body = owner.get(f"/projects/maintainer/maity/probe?{ref}").json()
    assert any(v and v.get("found") is False for v in body.values() if isinstance(v, dict))


def test_the_releases_read_after_a_readers_look_stores_the_missing_tag(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """A reader's look at the release's tag keeps its not-found answer in the process; the
    release's own read within that time reads the forge and stores it, so the release sees
    it not found."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    )
    assert release.status_code in (200, 201), release.text
    _missing_pr_then(owner, github, "tag=v0.1.0")
    assert _rows(migrated) == []
    calls = len(github.calls)
    probe.observe_release(migrated, READER, _project(migrated).id)
    assert len(github.calls) > calls, "the project's own read asks the forge"
    stored = {(row.kind, row.ref): row.data["found"] for row in _rows(migrated)}
    assert stored[("tag", "v0.1.0")] is False


def test_a_commit_links_read_after_a_readers_look_stores_both_rows(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """A commit a reader looked at first: a link's read of it stores the commit's row and its
    complete answer together, never the answer alone."""
    _missing_pr_then(owner, github, f"commit={OTHER}")
    probe.observe_commit(migrated, READER, _project(migrated), OTHER)
    kinds = {row.kind for row in _rows(migrated) if row.ref == OTHER}
    assert kinds == {"commit", probe.COMMIT_ANSWER}


def test_a_reports_read_after_a_readers_look_stores_the_missing_pull_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)  # names pull request 7, which is not there
    _missing_pr_then(owner, github, "pr=7")
    assert probe.observe_report(migrated, READER, card_id, probe.MAX_AGE) is True
    stored = {(row.kind, row.ref): row.data["found"] for row in _rows(migrated)}
    assert stored[("pr", "7")] is False
    assert _observed(migrated, card_id)["pr_state"] is None


def test_the_worker_waits_for_no_sources_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spent budget holds its own source's projects in a round, so the next round comes
    after the interval, whatever the operator's token's budget says."""
    from datetime import UTC, datetime

    held = datetime.now(UTC) + timedelta(hours=1)
    worker = probe.Worker(None, forge.Forge("ghp_x"), interval=300)  # type: ignore[arg-type]
    monkeypatch.setattr(forge.Forge, "retry_at", lambda _self: held)
    soon = worker._after(probe.MERGE_INTERVAL)
    assert soon < held and soon > datetime.now(UTC)


def _two_sources(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, list[tuple[str, str]]]:
    """Two GitHub projects read with two tokens, their release and link reads recorded."""
    flow.project(owner, "other", repository={**REPO, "url": "https://github.com/acme/other"})
    with migrated.connect() as conn:
        rows = conn.execute(select(t.project.c.id, t.project.c.slug)).all()
    ids = {row.slug: row.id for row in rows}
    tokens = {ids["maity"]: "token-slow", ids["other"]: "token-other"}
    monkeypatch.setattr(forge.Forge, "for_project", lambda _self, p, **_: forge.Forge(tokens[p]))
    done: list[tuple[str, str]] = []
    monkeypatch.setattr(probe, "observe_links", lambda _e, _f, p: done.append(("links", p)))
    return ids["maity"], ids["other"], done


def test_a_spent_budget_leaves_out_only_its_own_sources_projects(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    spent, other, done = _two_sources(owner, migrated, monkeypatch)

    def release(_engine: Engine, _fg: Any, project_id: str) -> None:
        done.append(("release", project_id))
        if project_id == spent:
            raise forge.ForgeUnavailableError("spent", 403, rate_limited=True)

    monkeypatch.setattr(probe, "observe_release", release)
    for _ in range(2):  # whichever project the round starts at
        done.clear()
        probe.sweep(migrated, READER)
        assert ("release", other) in done and ("links", other) in done, done
        assert ("links", spent) not in done


def test_a_slow_source_takes_its_share_of_a_round_and_no_more(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source that answers, but slowly, is left out once its reads took SOURCE_SECONDS in
    a round; the other source's projects are read in the same round. The clock is stepped."""
    slow, other, done = _two_sources(owner, migrated, monkeypatch)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])

    def release(_engine: Engine, _fg: Any, project_id: str) -> None:
        done.append(("release", project_id))
        if project_id == slow:
            now[0] += probe.SOURCE_SECONDS + 1  # answered, after a long time

    monkeypatch.setattr(probe, "observe_release", release)
    for _ in range(2):  # whichever project the round starts at
        done.clear()
        probe.sweep(migrated, READER)
        assert ("release", other) in done and ("links", other) in done, done
        assert ("release", slow) in done and ("links", slow) not in done


def test_github_not_answering_leaves_a_gitlab_projects_work_in_the_round(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub does not answer: its projects sit out the round, a GitLab project is read."""
    lab_url = "https://gitlab.example/acme/lab"
    flow.project(owner, "lab", repository={"url": lab_url})
    with migrated.connect() as conn:
        ids = {r.slug: r.id for r in conn.execute(select(t.project.c.id, t.project.c.slug))}
    lab_reader = forge.Forge(None, gitlab=SimpleNamespace(host="gitlab.example", url=lab_url))
    readers = {ids["maity"]: forge.Forge("token-gh"), ids["lab"]: lab_reader}
    monkeypatch.setattr(forge.Forge, "for_project", lambda _self, p, **_: readers[p])
    done: list[tuple[str, str]] = []
    monkeypatch.setattr(probe, "observe_links", lambda _e, _f, p: done.append(("links", p)))

    def release(_engine: Engine, _fg: Any, project_id: str) -> None:
        done.append(("release", project_id))
        if project_id == ids["maity"]:
            raise forge.ForgeUnavailableError("the forge did not answer: TimeoutError")

    monkeypatch.setattr(probe, "observe_release", release)
    for _ in range(2):  # whichever project the round starts at
        done.clear()
        probe.sweep(migrated, READER)
        assert ("release", ids["lab"]) in done and ("links", ids["lab"]) in done, done
        assert ("links", ids["maity"]) not in done


def test_the_choices_take_a_share_and_then_only_kept_choices_are_read(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A choice of a reader that takes the choices' whole share (a slow App): the round goes on
    only with projects whose choice is kept, and chooses for no other."""
    first, second, done = _two_sources(owner, migrated, monkeypatch)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])
    chosen: list[str] = []

    def slow_choice(_self: Any, project_id: str, **_: Any) -> forge.Forge:
        chosen.append(project_id)
        now[0] += probe.SOURCE_SECONDS + 1
        return forge.Forge(f"token-{project_id}")

    monkeypatch.setattr(forge.Forge, "for_project", slow_choice)
    monkeypatch.setattr(forge.Forge, "kept_for", lambda _self, _p: None)  # nothing kept
    monkeypatch.setattr(probe, "observe_release", lambda _e, _f, p: done.append(("release", p)))
    probe.sweep(migrated, READER)
    assert len(chosen) == 1, "no second cold choice once the share is used"
    assert {p for _, p in done} <= set(chosen), "the project not chosen waits"
    assert ("links", chosen[0]) not in done, "the slow choice's source sat out the round"


def test_a_due_round_runs_while_jobs_keep_coming(monkeypatch: pytest.MonkeyPatch) -> None:
    """The rounds are looked at before every job, not only when the queue is empty."""
    worker = probe.Worker(None, READER)  # type: ignore[arg-type]  # never started
    rounds: list[str] = []
    done: list[Any] = []
    monkeypatch.setattr(worker, "_claimed", lambda name, *_: rounds.append(name))
    monkeypatch.setattr(worker, "_do", done.append)
    for n in range(5):
        worker.report_stored(f"tsk-{n}")
    overdue = clock.now() - timedelta(seconds=1)
    worker._next_sweep = worker._next_merges = overdue
    assert worker._step() is True
    assert rounds == ["probe-merges", "probe-sweep"] and done == ["tsk-0"]
    assert worker._step() is True
    assert rounds == ["probe-merges", "probe-sweep"] and done == ["tsk-0", "tsk-1"]


def test_a_stopping_worker_starts_no_round(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = probe.Worker(None, READER)  # type: ignore[arg-type]  # never started
    rounds: list[str] = []
    monkeypatch.setattr(worker, "_claimed", lambda name, *_: rounds.append(name))
    worker._next_sweep = worker._next_merges = clock.now() - timedelta(seconds=1)
    worker.stopping.set()
    assert worker._step() is False and rounds == []


REFUSALS: dict[str, tuple[forge.ForgeUnavailableError, bool]] = {
    "401": (forge.ForgeUnavailableError("refused", 401), True),
    "403": (forge.ForgeUnavailableError("refused", 403), True),
    "404": (forge.ForgeUnavailableError("refused", 404), True),
    "graphql_forbidden": (forge.graphql_refusal([{"type": "FORBIDDEN"}]), True),
    "graphql_saml": (forge.graphql_refusal([{"type": "SAML_SSO_ENFORCED"}]), True),
    "no_status": (forge.ForgeUnavailableError("no forge token"), True),
    "unanswered": (forge.ForgeUnavailableError("timeout", unanswered=True), False),
    "502": (forge.ForgeUnavailableError("bad gateway", 502), False),
}


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_one_projects_refusal_leaves_the_providers_other_projects_in_the_round(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    """A refusal of one project's grant or read (a 4xx that is no rate limit, a GraphQL
    refusal, any error without a sign of the forge being down): only that project sits out.
    No answer at all, or a 5xx, is the forge itself: every project of it sits out the round."""
    error, other_read = REFUSALS[name]
    refused, other, done = _two_sources(owner, migrated, monkeypatch)
    monkeypatch.setattr(forge.Forge, "for_project", lambda _self, p, **_: forge.Forge("token"))

    def release(_engine: Engine, _fg: Any, project_id: str) -> None:
        done.append(("release", project_id))
        if project_id == refused:
            raise error

    monkeypatch.setattr(probe, "observe_release", release)
    probe._turns.clear()
    seen = []
    for _ in range(2):  # whichever project the round starts at
        done.clear()
        probe.sweep(migrated, READER)
        assert ("links", refused) not in done
        seen.append(("links", other) in done)
    # Where the refused project comes first, the other is read only if the refusal is its own;
    # where the other comes first, it is read in any case.
    assert all(seen) is other_read


def test_a_project_left_without_a_choice_is_chosen_first_next_round(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every GitHub choice takes the choices' whole share: one is made a round. The rounds
    start their choices at another project each time, so each is chosen in turn; a GitLab
    project, whose choice asks no forge, is chosen and read in every round."""
    first, second, done = _two_sources(owner, migrated, monkeypatch)
    lab_url = "https://gitlab.example/acme/lab"
    flow.project(owner, "lab", repository={"url": lab_url})
    with migrated.connect() as conn:
        lab_id = conn.execute(select(t.project.c.id).where(t.project.c.slug == "lab")).scalar()
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])
    chosen: list[str] = []
    lab_reader = forge.Forge(None, gitlab=SimpleNamespace(host="gitlab.example", url=lab_url))

    def choice(_self: Any, project_id: str, **_: Any) -> forge.Forge:
        chosen.append(project_id)
        if project_id == lab_id:
            return lab_reader
        now[0] += probe.SOURCE_SECONDS + 1
        return forge.Forge(f"token-{project_id}")

    monkeypatch.setattr(forge.Forge, "for_project", choice)
    monkeypatch.setattr(forge.Forge, "kept_for", lambda _self, _p: None)
    monkeypatch.setattr(probe, "observe_release", lambda _e, _f, p: done.append(("release", p)))
    probe._turns.clear()
    github_chosen: list[str] = []
    for _ in range(3):
        chosen.clear()
        done.clear()
        probe.sweep(migrated, READER)
        assert lab_id in chosen and ("release", lab_id) in done, (chosen, done)
        on_github = [p for p in chosen if p != lab_id]
        assert len(on_github) == 1
        github_chosen += on_github
    assert {first, second} <= set(github_chosen), "each GitHub project had its turn"


def test_a_project_deleted_during_the_sweep_leaves_the_others_in_the_round(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone, other, done = _two_sources(owner, migrated, monkeypatch)

    def choice(_self: Any, project_id: str, **_: Any) -> forge.Forge:
        if project_id == gone:
            raise NoResultFound("deleted since the round read its projects")
        return forge.Forge("token")

    monkeypatch.setattr(forge.Forge, "for_project", choice)
    monkeypatch.setattr(probe, "observe_release", lambda _e, _f, p: done.append(("release", p)))
    probe._turns.clear()
    for _ in range(2):  # whichever project the round starts at
        done.clear()
        probe.sweep(migrated, READER)
        assert ("release", other) in done and ("links", other) in done, done


def _two_scanned(owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Two GitHub projects with the ticker on, each read with a token of its own."""
    first, second, _ = _two_sources(owner, migrated, monkeypatch)
    with migrated.begin() as conn:
        for project_id in (first, second):
            conn.execute(
                insert(t.ticker_source).values(project_id=project_id, merges_since=clock.now())
            )
    return first, second


@pytest.mark.parametrize("change", ["deleted", "changed_choice"])
def test_a_merge_scans_recheck_ends_only_its_own_projects_turn(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """The merge scan asks at its start whether the round's reader is still the project's
    choice. A project deleted meanwhile (the question raises) or one whose source changed
    (the answer is no) reads nothing with that reader, and the other project's scan still runs
    in the same round; a changed choice keeps its cursor for the next round."""
    first, second = _two_scanned(owner, migrated, monkeypatch)
    listed: list[str] = []

    def merged_pulls(self: forge.Forge, *_a: Any, **_k: Any) -> tuple[list[Any], None]:
        listed.append(str(self.token))
        return [], None

    def still(_self: Any, project_id: str, _reader: Any) -> bool:
        if project_id != first:
            return True
        if change == "deleted":
            raise NoResultFound("deleted since the round chose its reader")
        return False

    monkeypatch.setattr(forge.Forge, "merged_pulls", merged_pulls)
    monkeypatch.setattr(forge.Forge, "still_chosen", still)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(settings={"ticker": {"enabled": True}}))
    for _ in range(2):  # whichever project the round starts at
        listed.clear()
        probe.merge_sweep(migrated, READER)
        assert listed == ["token-other"], listed
    with migrated.connect() as conn:
        cursor = conn.execute(
            select(t.ticker_source.c.scanned_until).where(t.ticker_source.c.project_id == first)
        ).scalar()
    assert cursor is None, "the first project's scan did not move its cursor"


LAB_URL = "https://gitlab.example/acme/lab"
GH_URL = "https://github.com/acme/maity"  # the `maity` project's repository in `_kept`


def _kept(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str, probe.KeptDeploys, dict[str, forge.Forge]]:
    """The GitHub project `maity` and a GitLab project `lab`, both with the ticker on,
    their readers by project (a test may change them), and an empty book of kept deployments."""
    flow.project(owner, "lab", repository={"url": LAB_URL})
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    owner.patch("/projects/maintainer/lab", {"settings": {"ticker": {"enabled": True}}})
    with migrated.connect() as conn:
        ids = {r.slug: r.id for r in conn.execute(select(t.project.c.id, t.project.c.slug))}
    lab = forge.Forge(None, gitlab=SimpleNamespace(host="gitlab.example", url=LAB_URL))
    readers = {ids["maity"]: forge.Forge("token"), ids["lab"]: lab}
    monkeypatch.setattr(forge.Forge, "for_project", lambda _self, p, **_: readers[p])
    return ids["maity"], ids["lab"], probe.KeptDeploys(), readers


def _held(kept: probe.KeptDeploys, project_id: str) -> list[int]:
    return [d for d, _, _, _ in kept.of(project_id)]


def test_kept_deployments_wait_for_a_silent_provider_and_the_others_are_read(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh, lab, kept, _ = _kept(owner, migrated, monkeypatch)
    for project_id, deployment_id, url in ((gh, 1, GH_URL), (gh, 2, GH_URL), (lab, 3, LAB_URL)):
        kept.keep(project_id, deployment_id, f"d-{deployment_id}", url)
    read: list[int] = []

    def deploy(_e: Any, _fg: Any, project_id: str, deployment_id: int, _d: Any, *_r: Any) -> bool:
        read.append(deployment_id)
        if project_id == gh:
            raise forge.ForgeUnavailableError("timeout", unanswered=True)
        return True

    monkeypatch.setattr(probe, "announce_deploy", deploy)
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert sorted(read) == [1, 3], "GitHub's silence holds its second deployment back"
    assert _held(kept, gh) == [1, 2] and _held(kept, lab) == []
    monkeypatch.setattr(probe, "announce_deploy", lambda *_a: True)  # GitHub answers again
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert kept.projects() == [], "read the next round, nothing lost"


def test_kept_deployments_of_a_slow_source_stop_at_its_share(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    for deployment_id in (1, 2, 3):
        kept.keep(gh, deployment_id, None, GH_URL)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])

    def slow(*_a: Any) -> bool:
        now[0] += probe.SOURCE_SECONDS / 2 + 1
        return True

    monkeypatch.setattr(probe, "announce_deploy", slow)
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert _held(kept, gh) == [3], "two read within the share, one kept"
    stop = threading.Event()
    stop.set()
    probe.merge_sweep(migrated, READER, stop, kept, False)
    assert _held(kept, gh) == [3], "a stopping round reads and lets go of none"


def test_kept_deployments_of_a_project_gone_are_let_go_and_the_others_read(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project deleted with deployments kept: they are let go, the round goes on with the
    others, and a failure of one project's read keeps its deployment for the next round."""
    gh, lab, kept, _ = _kept(owner, migrated, monkeypatch)
    kept.keep("prj-deleted00", 1, None, GH_URL)
    kept.keep(gh, 2, None, GH_URL)
    kept.keep(lab, 3, None, LAB_URL)

    def deploy(_e: Any, _fg: Any, project_id: str, _d: int, _v: Any, *_r: Any) -> bool:
        if project_id == gh:
            raise RuntimeError("the database did not answer")
        return True

    monkeypatch.setattr(probe, "announce_deploy", deploy)
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert kept.projects() == [gh], "the gone project let go, GitLab read, GitHub kept"


def test_a_choice_without_an_answer_keeps_the_deployments_for_the_next_round(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh, _, kept, readers = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 1, "d-1", GH_URL)
    readers[gh] = forge.Forge(None, project_id=gh, choice_unanswered=True)
    read: list[int] = []
    monkeypatch.setattr(probe, "announce_deploy", lambda _e, _f, _p, d, _v, *_r: read.append(d))
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert read == [] and _held(kept, gh) == [1], "nothing read, nothing let go"
    readers[gh] = forge.Forge("token")  # the choice answers again
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert read == [1] and kept.projects() == []


def test_a_gitlab_deployment_is_read_when_the_choices_share_is_used(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow GitHub choice uses the choices' share: the GitLab project's choice asks no forge,
    so its kept deployment is read in the same round, whichever comes first."""
    gh, lab, kept, readers = _kept(owner, migrated, monkeypatch)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])

    def choice(_self: Any, project_id: str, **_: Any) -> forge.Forge:
        if project_id == gh:
            now[0] += probe.SOURCE_SECONDS + 1
        return readers[project_id]

    monkeypatch.setattr(forge.Forge, "for_project", choice)
    monkeypatch.setattr(forge.Forge, "kept_for", lambda _self, _p: None)
    read: list[str] = []
    monkeypatch.setattr(probe, "announce_deploy", lambda _e, _f, p, _d, _v, *_r: read.append(p))
    probe._turns.clear()
    for _ in range(2):  # whichever project the round starts at
        kept.keep(gh, 1, None, GH_URL)
        kept.keep(lab, 2, None, LAB_URL)
        read.clear()
        probe.merge_sweep(migrated, READER, None, kept, False)
        assert lab in read, read


def test_a_delivery_during_the_read_of_a_kept_deployment_keeps_it(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new delivery for a kept deployment while it is read: the read lets go of nothing,
    so the later delivery's read comes in the next round."""
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 1, "d-1", GH_URL)

    def deploy(_e: Any, _fg: Any, project_id: str, deployment_id: int, _d: Any, *_r: Any) -> bool:
        kept.keep(project_id, deployment_id, "d-2", GH_URL)  # the success delivery, meanwhile
        return False  # the read saw no success yet

    monkeypatch.setattr(probe, "announce_deploy", deploy)
    probe.merge_sweep(migrated, READER, None, kept, False)
    [(deployment_id, delivery, _repo, _gen)] = kept.of(gh)
    assert (deployment_id, delivery) == (1, "d-1"), "kept, its first delivery with it"


def test_a_kept_deployment_uses_the_rounds_reader_without_a_second_choice(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round chooses once per project and passes that reader into `announce_deploy`: no
    second `for_project` call happens during kept reads, and a direct call without a reader
    whose choice had no answer raises instead of reading unauthenticated."""
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    github.answers["/repos/acme/maity/deployments/42"] = {
        "environment": "production",
        "sha": "1cddc4d" + "0" * 33,
        "ref": "main",
    }
    github.answers["/repos/acme/maity/deployments/42/statuses?per_page=1"] = [
        {"state": "success", "log_url": "https://ci.example/run/9"}
    ]
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 42, "d-1", GH_URL)
    choices: list[str] = []

    def choice(_self: Any, project_id: str, **_: Any) -> forge.Forge:
        choices.append(project_id)
        return forge.Forge("token")

    monkeypatch.setattr(forge.Forge, "for_project", choice)
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert choices == [gh], "no second reader choice inside announce_deploy"
    assert kept.projects() == []
    with migrated.connect() as conn:
        row = conn.execute(select(t.event).where(t.event.c.kind == "ticker")).one()
    assert row.payload["origin"] == {"via": "webhook", "delivery": "d-1"}

    # A direct job read with an unanswered choice raises instead of returning False.
    monkeypatch.setattr(
        forge.Forge,
        "for_project",
        lambda _s, p, **_: forge.Forge(None, project_id=p, choice_unanswered=True),
    )
    with pytest.raises(forge.ForgeUnavailableError):
        probe.announce_deploy(migrated, READER, gh, 42, "d-2")


def test_a_kept_deployment_is_not_read_once_the_projects_source_changed(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project's source changes between two kept deployments' reads (a transfer, a
    grant's end): the second is not read with the round's reader; it stays kept, and the next
    round reads it with its new choice."""
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 1, None, GH_URL)
    kept.keep(gh, 2, None, GH_URL)
    answers = iter([True, False, True, True])  # the change comes before the second read
    monkeypatch.setattr(forge.Forge, "still_chosen", lambda _s, _p, _r: next(answers))
    read: list[int] = []
    monkeypatch.setattr(probe, "announce_deploy", lambda _e, _f, _p, d, _v, *_r: read.append(d))
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert read == [1] and _held(kept, gh) == [2]
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert read == [1, 2] and kept.projects() == []


def test_a_stop_during_the_kept_reads_starts_no_scan(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The GitHub project's kept read sets the stop: no scan starts after it. The GitLab
    project, with its ticker on too, may come first in the rotated order and scan before the
    stop, which is correct, so only the scans after the stop are counted."""
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    stop = threading.Event()
    after_stop: list[str] = []
    monkeypatch.setattr(probe, "announce_deploy", lambda *_a: stop.set())

    def scan(_e: Any, _f: Any, project_id: str, *_r: Any) -> None:
        if stop.is_set():
            after_stop.append(project_id)

    monkeypatch.setattr(probe, "announce_merges", scan)
    probe._turns.clear()
    for _ in range(2):  # whichever project the round starts at
        kept.keep(gh, 7, None, GH_URL)
        stop.clear()
        probe.merge_sweep(migrated, READER, stop, kept)
        assert stop.is_set(), "the kept read ran"
        assert after_stop == [], after_stop


def test_a_busy_projects_kept_deployments_are_read_in_the_first_round(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A merge scan that takes the project's whole share every round: its kept deployments
    come first, so they are read in the first round all the same."""
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    now = [0.0]
    monkeypatch.setattr(probe, "_monotonic", lambda: now[0])
    scans: list[str] = []

    def busy_scan(_e: Any, _f: Any, project_id: str, *_r: Any) -> None:
        scans.append(project_id)
        now[0] += probe.SOURCE_SECONDS + 1

    read: list[int] = []
    monkeypatch.setattr(probe, "announce_merges", busy_scan)
    monkeypatch.setattr(probe, "announce_deploy", lambda _e, _f, _p, d, _v, *_r: read.append(d))
    kept.keep(gh, 7, None, GH_URL)
    probe.merge_sweep(migrated, READER, None, kept)
    assert read == [7] and gh in scans, (read, scans)
    assert kept.projects() == []


@pytest.mark.parametrize("where", ["still_chosen", "announce_deploy"])
def test_a_project_deleted_between_choice_and_kept_read_ends_only_its_own_turn(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    """A project deleted after the round chose its reader (caught either at `still_chosen`
    or inside `announce_deploy`): its kept entries are let go, its scan does not run, and the
    other project's kept deployments are still read in the same round."""
    gh, lab, kept, _ = _kept(owner, migrated, monkeypatch)
    read: list[tuple[str, int]] = []
    scans: list[str] = []

    def still(_self: Any, project_id: str, _reader: Any) -> bool:
        if where == "still_chosen" and project_id == gh:
            raise NoResultFound("deleted between choice and kept read")
        return True

    def deploy(_e: Any, _fg: Any, project_id: str, deployment_id: int, _d: Any, *_r: Any) -> bool:
        if where == "announce_deploy" and project_id == gh:
            raise NoResultFound("deleted during kept read")
        read.append((project_id, deployment_id))
        return True

    monkeypatch.setattr(forge.Forge, "still_chosen", still)
    monkeypatch.setattr(probe, "announce_deploy", deploy)
    monkeypatch.setattr(probe, "announce_merges", lambda _e, _f, p, *_r: scans.append(p))
    probe._turns.clear()
    for _ in range(2):  # whichever project the round starts at
        kept.keep(gh, 1, None, GH_URL)
        kept.keep(lab, 2, None, LAB_URL)
        read.clear()
        scans.clear()
        probe.merge_sweep(migrated, READER, None, kept)
        assert read == [(lab, 2)], read
        assert gh not in scans, "the deleted project's scan did not run"
        assert kept.projects() == [], "the deleted project's kept entries were let go"


@pytest.mark.parametrize("reason", ["no_grant", "not_covered", "rate_limited"])
def test_an_excluded_source_keeps_its_deployments_for_the_next_round(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    """A source that does not read the repository now (no grant, NotCoveredError, or a spent
    budget) keeps the project's kept deployments for the next round."""
    gh, _, kept, readers = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 10, "d-10", GH_URL)
    kept.keep(gh, 11, "d-11", GH_URL)
    if reason == "no_grant":
        readers[gh] = forge.Forge(None, refused="no_grant", project_id=gh)
    else:

        def failing(*_a: Any) -> bool:
            if reason == "not_covered":
                raise forge.NotCoveredError("token_rejected")
            raise forge.ForgeUnavailableError("rate limited", rate_limited=True)

        monkeypatch.setattr(probe, "announce_deploy", failing)
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert _held(kept, gh) == [10, 11], "nothing let go when the source is excluded"


def test_a_pod_without_the_merge_round_claim_reads_only_its_kept_deployments(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When another pod holds `probe-merges`, this pod reads its own kept deployments through
    `merge_sweep(..., scan=False)` and runs no merge scan."""
    gh, _, _, _ = _kept(owner, migrated, monkeypatch)
    worker = probe.Worker(migrated, READER)
    worker.kept.keep(gh, 99, "d-99", GH_URL)
    monkeypatch.setattr(worker, "_claimed", lambda *_a: False)
    read: list[tuple[str, int, Any]] = []
    scans: list[str] = []

    def read_one(_e: Any, _f: Any, p: str, d: int, v: Any, *_r: Any) -> bool:
        read.append((p, d, v))
        return True

    monkeypatch.setattr(probe, "announce_deploy", read_one)
    monkeypatch.setattr(probe, "announce_merges", lambda _e, _f, p, *_r: scans.append(p))
    worker._merge_round()
    assert read == [(gh, 99, "d-99")], read
    assert scans == [], "no merge scan on a pod without the claim"
    assert worker.kept.projects() == []


def test_a_redelivery_entering_the_queue_during_an_in_flight_kept_read_keeps_the_entry(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A redelivery arriving while an older kept read is in flight refreshes the kept entry's
    generation even when the ordinary queue has room: the earlier read does not clear it, so a
    transient error in the ordinary job does not lose the newer obligation."""
    gh, _, _, _ = _kept(owner, migrated, monkeypatch)
    worker = probe.Worker(migrated, READER)
    repo = "https://github.com/acme/maity"
    worker.kept.keep(gh, 1, "d-1", repo)
    phase = ["kept-first"]

    def deploy(_e: Any, _fg: Any, project_id: str, deployment_id: int, _d: Any, *_r: Any) -> bool:
        if phase[0] == "kept-first":
            # Queue has room: the redelivery enters the ordinary queue while the kept read runs.
            worker.deploy_now(project_id, deployment_id, "d-2", repo)
            phase[0] = "ordinary"
            return False  # earlier read saw no success yet
        if phase[0] == "ordinary":
            phase[0] = "kept-retry"
            raise forge.ForgeUnavailableError("transient outage", unanswered=True)
        phase[0] = "done"
        return True

    monkeypatch.setattr(probe, "announce_deploy", deploy)
    probe.merge_sweep(migrated, READER, None, worker.kept, False)
    assert _held(worker.kept, gh) == [1], "earlier kept read did not clear the refreshed entry"
    job = worker.jobs.get_nowait()
    assert isinstance(job, tuple) and job[:3] == ("deploy", gh, 1)
    worker._do(job)  # ordinary job hits a transient error
    assert _held(worker.kept, gh) == [1], "entry stays kept for the next merge round"
    probe.merge_sweep(migrated, READER, None, worker.kept, False)
    assert phase[0] == "done" and worker.kept.projects() == []


@pytest.mark.parametrize("reason", ["no_grant", "choice_unanswered"])
def test_a_disabled_ticker_clears_kept_deployments_even_without_an_available_reader(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    """Disabling the ticker is a definitive local discard condition applied before deferring
    for reader availability, so a stale delivery does not survive and replay after re-enabling."""
    gh, _, kept, readers = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 7, "d-7", "https://github.com/acme/maity")
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": False}}})
    if reason == "no_grant":
        readers[gh] = forge.Forge(None, refused="no_grant", project_id=gh)
    else:
        readers[gh] = forge.Forge(None, project_id=gh, choice_unanswered=True)
    read: list[int] = []
    monkeypatch.setattr(probe, "announce_deploy", lambda _e, _f, _p, d, _v, *_r: read.append(d))
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert kept.projects() == [] and read == [], "cleared locally without needing a reader"
    # Re-enabling the ticker and restoring a reader must not replay the discarded delivery.
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    readers[gh] = forge.Forge("token")
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert read == []


@pytest.mark.parametrize("reader_available", [True, False])
def test_a_repository_change_discards_kept_deployments_without_reading_the_replacement_repo(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    reader_available: bool,
) -> None:
    """A kept entry stores its originating repository: if the project switches repositories
    before the retry, the entry is discarded without asking the replacement repository for the
    old deployment id (whether or not a reader is available)."""
    gh, _, kept, readers = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 42, "d-42", "https://github.com/acme/maity")
    owner.patch(
        "/projects/maintainer/maity",
        {"repository": {"url": "https://github.com/acme/replacement"}},
    )
    if not reader_available:
        readers[gh] = forge.Forge(None, refused="no_grant", project_id=gh)
    github.calls.clear()
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert kept.projects() == [], "stale entry discarded on repository change"
    assert not any("deployments" in c for c in github.calls), github.calls
    # Direct announce_deploy with expected_repository also refuses before touching the forge.
    assert (
        probe.announce_deploy(
            migrated,
            forge.Forge("token"),
            gh,
            42,
            "d-42",
            expected_repository="https://github.com/acme/maity",
        )
        is False
    )
    assert not any("deployments" in c for c in github.calls), github.calls


def test_an_ordinary_deploy_job_is_held_to_the_repository_its_delivery_came_for(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #2851 (Codex 012): the queued job carries the repository of its delivery, so
    after a change of repository it does not read the old deployment id against the new one."""
    gh, _, _, _ = _kept(owner, migrated, monkeypatch)
    worker = probe.Worker(migrated, READER)
    worker.deploy_now(gh, 42, "d-42", GH_URL)  # the queue has room: an ordinary job
    job = worker.jobs.get_nowait()
    assert job == ("deploy", gh, 42, GH_URL)
    owner.patch(
        "/projects/maintainer/maity",
        {"repository": {"url": "https://github.com/acme/replacement"}},
    )
    github.calls.clear()
    worker._do(job)
    assert not any("deployments" in c for c in github.calls), github.calls
    with migrated.connect() as conn:
        assert conn.execute(select(t.event).where(t.event.c.kind == "ticker")).all() == []


@pytest.mark.parametrize("old_first", [True, False])
def test_deliveries_from_two_repositories_wait_apart_in_either_order(
    owner: flow.Human,
    migrated: Engine,
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    old_first: bool,
) -> None:
    """Re-reviews of #2851: two repositories can number their deployments alike, and the
    webhook callbacks can finish in either order. The old repository's delivery and the
    replacement's wait apart, in the queue and in the kept store alike, so neither displaces
    nor absorbs the other: the old one reads nothing and the replacement's is read."""
    gh, _, _, _ = _kept(owner, migrated, monkeypatch)
    replacement = "https://github.com/acme/replacement"
    owner.patch("/projects/maintainer/maity", {"repository": {"url": replacement}})
    old, new = ("d-old", GH_URL), ("d-new", replacement)
    worker = probe.Worker(migrated, READER)
    for delivery, repository in (old, new) if old_first else (new, old):
        worker.deploy_now(gh, 42, delivery, repository)
        worker.kept.keep(gh, 42, delivery, repository)  # as a delivery past a full queue
    worker.deploy_now(gh, 42, "d-again", replacement)  # same repository: joins, adds nothing
    worker.kept.refresh(gh, 42, "d-again", replacement)
    jobs = [worker.jobs.get_nowait() for _ in range(worker.jobs.qsize())]
    assert all(isinstance(job, tuple) for job in jobs)
    deploys = [job for job in jobs if isinstance(job, tuple)]
    assert sorted(deploys) == sorted([("deploy", gh, 42, GH_URL), ("deploy", gh, 42, replacement)])
    assert sorted((d, v, r) for d, v, r, _ in worker.kept.of(gh)) == [
        (42, "d-new", replacement),
        (42, "d-old", GH_URL),
    ]
    github.calls.clear()
    for job in deploys:
        assert worker._pending[job] == ("d-old" if job[3] == GH_URL else "d-new")
        worker._do(job)
    reads = [c for c in github.calls if "deployments/42" in c and "statuses" not in c]
    assert reads == ["/repos/acme/replacement/deployments/42"], github.calls
    probe.merge_sweep(migrated, READER, None, worker.kept, False)
    assert GH_URL not in [r for _, _, r, _ in worker.kept.of(gh)], "the old entry let go"
    assert not any("/repos/acme/maity/deployments" in c for c in github.calls), github.calls


def test_a_project_without_a_repository_matches_no_kept_deployment(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #2851 (Google): `None` is never a wildcard. A kept entry whose project lost its
    repository is let go at once, so a repository attached later is never asked for it; a
    delivery while the project has no repository is neither queued nor kept; and
    `announce_deploy` with `None` as the expected repository reads nothing."""
    gh, _, kept, _ = _kept(owner, migrated, monkeypatch)
    kept.keep(gh, 42, "d-42", GH_URL)
    with migrated.begin() as conn:
        conn.execute(update(t.project).where(t.project.c.id == gh).values(repository_url=None))
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert kept.projects() == [], "let go while the project has no repository"
    owner.patch(
        "/projects/maintainer/maity",
        {"repository": {"url": "https://github.com/acme/replacement"}},
    )
    github.calls.clear()
    probe.merge_sweep(migrated, READER, None, kept, False)
    assert not any("deployments" in c for c in github.calls), github.calls

    worker = probe.Worker(migrated, READER)
    worker.deploy_now(gh, 43, "d-43", None)
    assert worker.jobs.qsize() == 0 and worker.kept.projects() == []
    assert (
        probe.announce_deploy(migrated, forge.Forge("token"), gh, 43, "d-43", None, None) is False
    )
    assert not any("deployments" in c for c in github.calls), github.calls


# --- pins for the G2 clean-up (tsk-j4000xbasxty): behaviour that the helpers below keep -----


def test_the_release_round_reads_reported_and_typed_pull_requests_in_number_order(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """`observe_release` reads the shipped cards' reported pull requests and the typed ones,
    each once and by number, then the tag; a pull request the release does not name is
    announced on no release."""
    _, shipped = _reported_card(owner, make_client)  # reports pull request 7
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {
            "title": "0.1.0",
            "kind": "release",
            "release": {"version": "0.1.0"},
            "depends_on": [shipped],
        },
    ).json()
    path = f"/projects/maintainer/maity/tasks/{release['id']}"
    typed = [{"number": 9}, {"number": 3}, {"number": 7}]
    assert owner.patch(path, {"release": {"pull_requests_typed": typed}}).status_code == 200
    for number in (3, 7, 9, 12):
        github.pull(number)
    github.tag("v0.1.0")
    github.calls.clear()
    assert probe.observe_release(migrated, READER, _project(migrated).id) is True
    reads = [c for c in github.calls if "/pulls/" in c or "/git/ref/" in c]
    assert reads == [
        "/repos/acme/maity/pulls/3",
        "/repos/acme/maity/pulls/7",
        "/repos/acme/maity/pulls/9",
        "/repos/acme/maity/git/ref/tags/v0.1.0",
    ]
    told = [set(e.payload["observations"]) for e in _events(migrated, "probe_observed")]
    assert {"pr:3"} in told and {"pr:7"} in told and {"pr:9"} in told
    before = len(_events(migrated, "probe_observed"))
    project = _project(migrated)
    probe.observe(migrated, READER, project, "pr", "12", max_age=0)  # not the release's
    assert all(
        "observations" not in e.payload for e in _events(migrated, "probe_observed")[before:]
    )


def test_a_release_tag_is_shown_with_its_stored_data_and_observed_at(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """`release.tag` is the stored row's data as it is plus `observed_at`; the probe's own
    `stamped` shape leaves out the keys the hub keeps for itself (`_…`). Both as today."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    at, project_id = clock.now(), _project(migrated).id
    with migrated.begin() as conn:
        conn.execute(
            insert(t.forge_observation).values(
                project_id=project_id,
                kind="tag",
                ref="v0.1.0",
                observed_at=at,
                data={"found": True, "sha": SHA, "_kept": 1},
            )
        )
    stamped = {"found": True, "sha": SHA, "_kept": 1, "observed_at": clock.rfc3339(at)}
    one = owner.get(f"/projects/maintainer/maity/tasks/{release['id']}").json()
    assert one["release"]["tag"] == stamped
    listed = owner.get("/projects/maintainer/maity/tasks?kind=release").json()["items"]
    assert [item["release"]["tag"] for item in listed] == [stamped]
    shown = probe.Observation({"found": True, "sha": SHA, "_kept": 1}, at, fresh=False)
    assert shown.stamped() == {"found": True, "sha": SHA, "observed_at": clock.rfc3339(at)}


def test_guarded_and_covered_keep_their_outcomes_and_log_lines(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def raising(error: BaseException) -> Any:
        def work() -> None:
            raise error

        return work

    def done() -> None:
        return None

    caplog.set_level("WARNING", logger=probe.log.name)
    cases = [
        (forge.NotCoveredError("no_grant"), False, None, None),
        (forge.ForgeUnavailableError("down"), False, False, None),
        (RuntimeError("boom"), True, True, "probe: work failed"),
    ]
    for error, guarded, covered, given in cases:
        line = given or f"probe: {error}"
        caplog.clear()
        assert probe._guarded(raising(error)) is guarded
        assert [r.getMessage() for r in caplog.records] == [line]
        not_covered: set[str] = set()
        failed: list[forge.ForgeUnavailableError] = []
        caplog.clear()
        assert probe._covered(not_covered, "prj-1", raising(error), failed=failed) is covered
        if covered is None:
            assert not_covered == {"prj-1"} and failed == []
            assert [r.getMessage() for r in caplog.records] == [f"probe: project prj-1: {error}"]
        else:
            assert not_covered == set() and failed == ([error] if covered is False else [])
            assert [r.getMessage() for r in caplog.records] == [line]
    assert probe._guarded(done) is True
    assert probe._covered(set(), "prj-1", done) is True


def test_the_release_round_names_its_pull_requests_without_computing_the_release(
    owner: flow.Human, migrated: Engine, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round and the announcement need the release's pull request numbers only: no
    groups, readiness or probe check (`releases.pr_numbers`). The recheck after a changed
    observation still computes the release, once per change."""
    from maity_hub import releases

    project_id = _release_with_pull(owner, migrated, github)
    computed: list[str] = []
    live = releases._live

    def counted(conn: Any, card: Any, *rest: Any) -> dict[str, Any]:
        computed.append(card.id)
        return live(conn, card, *rest)

    monkeypatch.setattr(releases, "_live", counted)
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is False  # unchanged
    assert computed == []
    github.pull(1, merged=True)
    assert probe.observe_release(migrated, READER, project_id, max_age=0) is True
    assert len(computed) == 1  # the recheck of the one changed ref


def test_a_report_observation_reads_the_cards_recent_events_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeGitHub
) -> None:
    """What the card's last observation told its readers and what it showed are scanned from
    one read of its latest `probe_observed` events (`_recent_observed`)."""
    from sqlalchemy import event as sa_event

    github.pull(7)
    github.branch("agent-b/probe")
    _, card_id = _reported_card(owner, make_client)
    assert probe.observe_report(migrated, READER, card_id) is True
    github.pull(7, head=OTHER)  # a mismatch: the holder and the admins are told
    sent: list[str] = []

    def note(_c: Any, _cur: Any, statement: str, *_: Any) -> None:
        text = " ".join(statement.split())
        if text.upper().startswith("SELECT") and "event.payload" in text and "FROM event" in text:
            sent.append(text)

    sa_event.listen(migrated, "before_cursor_execute", note)
    try:
        assert probe.observe_report(migrated, READER, card_id) is True
    finally:
        sa_event.remove(migrated, "before_cursor_execute", note)
    assert len(sent) == 1, sent


def test_a_release_reads_its_version_from_the_column(
    owner: flow.Human, migrated: Engine, github: FakeGitHub
) -> None:
    """`release_view` and `tags` take the version from `release_version`, the column with
    the uniqueness constraint, not from the copy in `release_data` (written together, never
    apart; set apart here so the two reads tell)."""
    release = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}},
    ).json()
    project_id = _project(migrated).id
    with migrated.begin() as conn:
        data = conn.execute(select(t.card.c.release_data).where(t.card.c.id == release["id"]))
        stored: dict[str, Any] = dict(data.scalar() or {})
        conn.execute(
            update(t.card)
            .where(t.card.c.id == release["id"])
            .values(release_data={**stored, "version": "9.9.9"})
        )
        for version, sha in (("0.1.0", SHA), ("9.9.9", OTHER)):
            conn.execute(
                insert(t.forge_observation).values(
                    project_id=project_id,
                    kind="tag",
                    ref=f"v{version}",
                    observed_at=clock.now(),
                    data={"found": True, "sha": sha},
                )
            )
    one = owner.get(f"/projects/maintainer/maity/tasks/{release['id']}").json()["release"]
    assert (one["version"], one["tag"]["sha"]) == ("0.1.0", SHA)
    listed = owner.get("/projects/maintainer/maity/tasks?kind=release").json()["items"]
    assert [item["release"]["tag"]["sha"] for item in listed] == [SHA]
