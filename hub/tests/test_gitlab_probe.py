"""docs/api.md §17.4.1 "What the probe reads", "What a card shows (§6.6)" and "Visibility": a
GitLab project's merge request, branch, tag and commit through the probe, its pipeline status as
`checks`, `checks_detail` and `required_check`, `head_repo` of a fork, the visibility, and the
grant asked again right before every request to GitLab.

GitLab is faked at `outbound.read`: every request the client sends is recorded with the token it
carried, and answered by its path below `/api/v4`. The project's token is set through `PUT
…/forge/token`, its check with GitLab the real `gitlab.read_token` against the same fake: the
token itself, its bot user and the project with a Reporter's access level."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, select, update

from maity_hub import (
    clock,
    forge,
    forge_access,
    forge_project_tokens,
    gitlab_probe,
    outbound,
    probe,
    secretbox,
)
from maity_hub import gitlab as gitlab_client
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory
from tests.test_forge_project_token import HOST, KEY, TOKEN, URL
from tests.test_probe import OTHER, SHA, _report

OTHER_KIND = "gitlab.corp.example"  # GitLab by its name, listed by the operator as Gitea
GITEA = "gitea.corp.example"  # Gitea by its name, listed as Gitea
HOSTS = ((HOST, "gitlab"), (OTHER_KIND, "gitea"), (GITEA, "gitea"))
BASE = "/projects/maintainer/maity"
P = "/projects/acme%2Fwidget"  # the project's own path below /api/v4
OWN_ID = 7
NEW_TOKEN = "glpat-a-second-token-value"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """A hub that lists `gitlab.example` as GitLab, with an instance key."""
    return replace(settings, secret_key=KEY, forge_hosts=HOSTS)


@pytest.fixture(autouse=True)
def no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests drive the probe themselves."""
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)


class Lab:
    """GitLab at `outbound.read`: an answer per path (a JSON value, or an int for a bare
    status; no answer is a 404). `sent` keeps (path with query, token) of every request, and
    `during(path)`, when set, runs as a request is answered: a change GitLab's answer races."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {
            P: {
                "id": OWN_ID,
                "path_with_namespace": "acme/widget",
                "visibility": "private",
                "permissions": {"project_access": {"access_level": 20}},  # Reporter
            },
            # What `gitlab.read_token` reads when the token is set (§17.4.1): an active
            # `read_api` token of this project's own bot.
            "/personal_access_tokens/self": {
                "scopes": ["read_api"],
                "expires_at": "2027-06-30",
                "active": True,
                "revoked": False,
                "user_id": 42,
            },
            "/user": {"id": 42, "bot": True, "username": f"project_{OWN_ID}_bot_0a1b2c"},
        }
        self.sent: list[tuple[str, str]] = []
        self.during: Callable[[str], None] | None = None

    def __call__(self, url: str, **kwargs: Any) -> outbound.Answer:
        assert url.startswith(f"https://{HOST}/api/v4/"), url
        assert kwargs["host"] == HOST and kwargs["redirects"] == 0
        path = url.split("/api/v4", 1)[1]
        self.sent.append((path, kwargs["headers"]["PRIVATE-TOKEN"]))
        if self.during is not None:
            self.during(path)
        found = self.answers.get(path, self.answers.get(path.split("?")[0]))
        if found is None:
            return outbound.Answer(404, {}, b"{}")
        if isinstance(found, int):
            return outbound.Answer(found, {}, b"{}")
        headers = {"x-next-page": ""} if isinstance(found, list) else {}
        return outbound.Answer(200, headers, json.dumps(found).encode())

    def paths(self) -> list[str]:
        return [path.split("?")[0] for path, _ in self.sent]

    def mr(
        self,
        iid: int = 7,
        *,
        state: str = "opened",
        sha: str = SHA,
        source: int | None = OWN_ID,
        branch: str = "agent-b/probe",
        statuses: list[dict[str, Any]] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """A merge request; a merged one merged an hour from now, after any report (§6.6)."""
        merged = state == "merged"
        body = {
            "iid": iid,
            "state": state,
            "title": f"MR {iid}",
            "description": None,
            "draft": False,
            "sha": sha,
            "source_branch": branch,
            "target_branch": "main",
            "source_project_id": source,
            "target_project_id": OWN_ID,
            "detailed_merge_status": "mergeable",
            "merged_at": clock.rfc3339(clock.now() + timedelta(hours=1)) if merged else None,
            "merge_commit_sha": "f" * 40 if merged else None,
            **extra,
        }
        self.answers[f"{P}/merge_requests/{iid}"] = body
        self.statuses(sha, statuses if statuses is not None else [job("test", "success")])
        return body

    def statuses(self, sha: str, items: list[dict[str, Any]]) -> None:
        self.answers[f"{P}/repository/commits/{sha}/statuses"] = items

    def branch(self, name: str, head: str = SHA) -> None:
        self.answers[f"{P}/repository/branches/{name.replace('/', '%2F')}"] = {
            "commit": {"id": head}
        }


def job(name: str, status: str, allow_failure: bool = False) -> dict[str, Any]:
    return {"name": name, "status": status, "allow_failure": allow_failure}


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> Lab:
    fake = Lab()
    monkeypatch.setattr(outbound, "read", fake)
    return fake


def _put_token(who: flow.Human, token: str = TOKEN) -> Any:
    return who.client.put(
        f"/api/v1{BASE}/forge/token",
        json={"token": token, "url": URL},
        headers={"X-CSRF-Token": who.csrf},
    )


def _set_token(owner: flow.Human, lab: Lab) -> None:
    """The token set through `PUT …/forge/token`, checked by the real `gitlab.read_token`
    against the fake; what that check sent is cleared, so a test sees only its own reads."""
    answer = _put_token(owner)
    assert answer.status_code == 200, answer.text
    assert [path for path, _ in lab.sent] == ["/personal_access_tokens/self", "/user", P]
    lab.sent.clear()


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, lab: Lab) -> flow.Human:
    """The namespace owner of a GitLab project who confirmed its repository and set its token."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL, "default_branch": "main"})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(
                repository_owner_confirmed=True, repository_confirmed_by=owner.id
            )
        )
    _set_token(owner, lab)
    return owner


@pytest.fixture
def unset(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """A confirmed GitLab project without a token."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL, "default_branch": "main"})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(
                repository_owner_confirmed=True, repository_confirmed_by=owner.id
            )
        )
    return owner


def reader(engine: Engine) -> forge.Forge:
    """What the app builds: the operator's (here no) token and the hub's grants."""
    return forge.Forge(None, access=forge_access.ForgeAccess(engine, None, KEY, frozenset(), HOSTS))


def project_row(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project)).one()


def token_row(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.forge_project_token)).one()


def refusal(response: Any) -> tuple[int, str, dict[str, Any]]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["details"]


# --- GET …/probe?pr= --------------------------------------------------------------------------


def test_a_merge_request_read_has_the_contract_shape(owner: flow.Human, lab: Lab) -> None:
    lab.mr(3, title="hub: the probe (tsk-0001aaaabbbb)", description="Also TSK-0002CCCCDDDD.")
    answer = owner.get(f"{BASE}/probe?pr=3")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["forge"], body["repository"], body["fresh"]) == ("gitlab", "acme/widget", True)
    assert (body["branch"], body["tag"], body["commit"]) == (None, None, None)
    assert body["pr"] == {
        "number": 3,
        "found": True,
        "url": f"{URL}/-/merge_requests/3",
        "title": "hub: the probe (tsk-0001aaaabbbb)",
        "state": "open",
        "draft": False,
        "head_sha": SHA,
        "head_ref": "agent-b/probe",
        "head_repo": "acme/widget",
        "card_ids": ["tsk-0001aaaabbbb", "tsk-0002ccccdddd"],
        "base": "main",
        "mergeable": "mergeable",
        "checks": "success",
        "checks_detail": [{"name": "test", "status": "success"}],
        "required_check": None,
        "merged_at": None,
        "merge_sha": None,
    }
    # The project's own token only, to the project's own host and path.
    assert {token for _, token in lab.sent} == {TOKEN}
    assert lab.paths() == [
        P,
        f"{P}/merge_requests/3",
        f"{P}/repository/commits/{SHA}/statuses",
    ]


def test_a_merge_request_gitlab_does_not_have_is_an_answer(owner: flow.Human, lab: Lab) -> None:
    body = owner.get(f"{BASE}/probe?pr=9").json()
    assert body["pr"] == {"number": 9, "found": False}


@pytest.mark.parametrize(
    ("state", "shown"), [("opened", "open"), ("locked", "open"), ("closed", "closed")]
)
def test_a_merge_requests_state(owner: flow.Human, lab: Lab, state: str, shown: str) -> None:
    lab.mr(3, state=state, draft=True)
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert (pr["state"], pr["draft"], pr["merged_at"], pr["merge_sha"]) == (shown, True, None, None)


@pytest.mark.parametrize(
    ("given", "merge_sha"),
    [
        ({"merge_commit_sha": "a" * 40, "squash_commit_sha": "b" * 40}, "a" * 40),
        ({"merge_commit_sha": None, "squash_commit_sha": "b" * 40}, "b" * 40),
        ({"merge_commit_sha": None, "squash_commit_sha": None}, SHA),  # a fast-forward merge
    ],
    ids=["merge commit", "squash commit", "fast-forward"],
)
def test_a_merged_merge_requests_merge_sha(
    owner: flow.Human, lab: Lab, given: dict[str, Any], merge_sha: str
) -> None:
    lab.mr(3, state="merged", **given)
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert (pr["state"], pr["mergeable"], pr["merge_sha"]) == ("merged", None, merge_sha)
    assert pr["merged_at"] is not None


def test_a_state_gitlab_does_not_name_is_no_answer(owner: flow.Human, lab: Lab) -> None:
    lab.mr(3, state="reopened-someday")
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[:2] == (503, "probe_unavailable")


@pytest.mark.parametrize(
    ("given", "mergeable"),
    [
        ({"detailed_merge_status": "mergeable"}, "mergeable"),
        ({"detailed_merge_status": "conflict"}, "conflicting"),
        ({"detailed_merge_status": "checking"}, "unknown"),
        ({"detailed_merge_status": "ci_must_pass"}, "unknown"),
        ({"detailed_merge_status": "unchecked", "has_conflicts": True}, "conflicting"),
        ({"detailed_merge_status": None, "merge_status": "can_be_merged"}, "mergeable"),
        ({"detailed_merge_status": None, "merge_status": "cannot_be_merged"}, "unknown"),
    ],
)
def test_gitlabs_merge_status_is_mergeable(given: dict[str, Any], mergeable: str) -> None:
    assert gitlab_probe.mergeable(given) == mergeable


# --- the pipeline: checks, checks_detail, required_check ---------------------------------------


@pytest.mark.parametrize(
    ("statuses", "checks", "detail"),
    [
        ([], "none", []),
        ([job("lint", "skipped")], "none", ["skipped"]),
        ([job("deploy", "manual", allow_failure=True)], "none", ["pending"]),
        (
            [job("lint", "skipped"), job("deploy", "manual", allow_failure=True)],
            "none",
            ["skipped", "pending"],
        ),
        ([job("test", "success"), job("deploy", "manual")], "pending", ["success", "pending"]),
        (
            [job("test", "success"), job("deploy", "manual", allow_failure=True)],
            "success",
            ["success", "pending"],
        ),
        ([job("test", "failed", allow_failure=True)], "success", ["success"]),
        ([job("test", "success"), job("lint", "failed")], "failure", ["success", "failure"]),
        ([job("test", "canceled")], "failure", ["cancelled"]),
        ([job("test", "canceled", allow_failure=True)], "failure", ["cancelled"]),
        ([job("test", "running"), job("lint", "failed")], "failure", ["pending", "failure"]),
        ([job("test", "success"), job("e2e", "running")], "pending", ["success", "pending"]),
        (
            [job(s, s) for s in ("created", "waiting_for_resource", "preparing", "scheduled")],
            "pending",
            ["pending"] * 4,
        ),
        ([job("test", "pending"), job("lint", "skipped")], "pending", ["pending", "skipped"]),
        ([job("test", "success"), job("lint", "skipped")], "success", ["success", "skipped"]),
    ],
    ids=[
        "no status", "only skipped", "only optional manual", "only skipped and optional manual",
        "blocking manual", "optional manual beside a pass", "failed allowed to fail", "failed",
        "canceled", "canceled allowed to fail", "a failure wins over a running job",
        "running", "every status still to run", "pending beside skipped",
        "skipped beside a pass",
    ],
)  # fmt: skip
def test_the_heads_statuses_as_checks_and_checks_detail(
    statuses: list[dict[str, Any]], checks: str, detail: list[str]
) -> None:
    """§17.4.1: `checks` from the raw statuses, not from `checks_detail`, so a head with only
    skipped or optional manual jobs is `none`; `canceled` stays `cancelled` in the detail."""
    summed, shown = gitlab_probe.checks(statuses, complete=True)
    assert summed == checks
    assert [d["status"] for d in shown] == detail
    assert [d["name"] for d in shown] == [s["name"] for s in statuses]


def test_statuses_past_the_last_page_read_are_unknown() -> None:
    summed, shown = gitlab_probe.checks([job("test", "success")], complete=False)
    assert (summed, shown) == ("unknown", [{"name": "test", "status": "success"}])
    assert forge.required_check("test", summed, shown) == {"name": "test", "status": "unknown"}


@pytest.mark.parametrize(
    ("status", "allow_failure", "required"),
    [
        ("success", False, "success"),
        ("failed", False, "failure"),
        ("failed", True, "success"),
        ("canceled", False, "cancelled"),
        ("skipped", False, "failure"),
        ("manual", False, "pending"),
        ("manual", True, "pending"),
        ("running", False, "pending"),
        ("created", False, "pending"),
    ],
)
def test_the_required_check_on_a_gitlab_head(
    owner: flow.Human,
    lab: Lab,
    migrated: Engine,
    status: str,
    allow_failure: bool,
    required: str,
) -> None:
    """§17.4.1: a manual job of either kind is `pending`, a skipped one `failure`, a failed
    one allowed to fail `success`, `canceled` `cancelled`; matched by the name exactly."""
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_required_check="ci-ok"))
    lab.mr(3, statuses=[job("ci-ok", status, allow_failure), job("ci-ok-not", "success")])
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert pr["required_check"] == {"name": "ci-ok", "status": required}


def test_a_required_check_no_status_carries_is_missing(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_required_check="ci-ok"))
    lab.mr(3, statuses=[job("CI-OK", "success")])
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert pr["required_check"] == {"name": "ci-ok", "status": "missing"}


def test_statuses_gitlab_refuses_to_show_are_unknown(owner: flow.Human, lab: Lab) -> None:
    lab.mr(3)
    lab.answers[f"{P}/repository/commits/{SHA}/statuses"] = 403
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert (pr["checks"], pr["checks_detail"]) == ("unknown", [])


# --- head_repo: a fork's merge request ---------------------------------------------------------


def test_a_forks_merge_request_names_the_forks_path(owner: flow.Human, lab: Lab) -> None:
    lab.mr(3, source=99)
    lab.answers["/projects/99"] = {"id": 99, "path_with_namespace": "someone/widget"}
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert pr["head_repo"] == "someone/widget"
    assert "_fork" not in pr  # kept for the hub, never shown


def test_a_fork_the_token_cannot_see_has_no_head_repo(owner: flow.Human, lab: Lab) -> None:
    lab.mr(3, source=99)  # `/projects/99` answers 404
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert pr["head_repo"] is None
    assert gitlab_probe.FORK not in pr


def test_a_forks_pipeline_is_read_in_the_fork(owner: flow.Human, lab: Lab) -> None:
    """Review finding 1: the head of a fork's merge request runs its pipeline in the fork, so
    its statuses are read there by the fork's id, not in the project (where none are)."""
    lab.mr(3, source=99, statuses=[])  # the project itself has no status for the head
    lab.answers["/projects/99"] = {"id": 99, "path_with_namespace": "someone/widget"}
    lab.answers[f"/projects/99/repository/commits/{SHA}/statuses"] = [job("test", "failed")]
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert (pr["checks"], pr["checks_detail"]) == (
        "failure",
        [{"name": "test", "status": "failure"}],
    )
    assert f"/projects/99/repository/commits/{SHA}/statuses" in lab.paths()
    assert f"{P}/repository/commits/{SHA}/statuses" not in lab.paths()


@pytest.mark.parametrize("status", [403, 404])
def test_a_fork_the_token_cannot_see_is_read_with_unknown_checks(
    owner: flow.Human, lab: Lab, migrated: Engine, status: int
) -> None:
    """Review findings 1 and 2: GitLab refusing the fork (403) or not knowing it (404) is
    GitLab not saying: the merge request is read, `head_repo` null, still a fork, and its
    checks `unknown`, never `none`; nothing of the fork's statuses is asked."""
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_required_check="ci-ok"))
    lab.mr(3, source=99, statuses=[])
    if status == 403:
        lab.answers["/projects/99"] = 403
    answer = owner.get(f"{BASE}/probe?pr=3")
    assert answer.status_code == 200, answer.text
    pr = answer.json()["pr"]
    assert (pr["head_repo"], pr["checks"], pr["checks_detail"]) == (None, "unknown", [])
    assert pr["required_check"] == {"name": "ci-ok", "status": "unknown"}
    assert not any("statuses" in path for path in lab.paths())
    with migrated.connect() as conn:
        stored = conn.execute(
            select(t.forge_observation.c.data).where(t.forge_observation.c.kind == "pr")
        ).scalar_one()
    assert stored[gitlab_probe.FORK] is True


def test_a_merge_request_that_names_no_source_project_has_no_head_repo(
    owner: flow.Human, lab: Lab
) -> None:
    lab.mr(3, source=None)
    assert owner.get(f"{BASE}/probe?pr=3").json()["pr"]["head_repo"] is None


# --- ?branch=, ?tag=, ?commit= -----------------------------------------------------------------


def test_a_branch_a_tag_and_a_commit_in_the_shapes_of_11(owner: flow.Human, lab: Lab) -> None:
    lab.branch("agent-b/probe")
    lab.branch("main", head=OTHER)
    lab.answers[f"{P}/repository/tags/v0.1.0"] = {"name": "v0.1.0", "commit": {"id": OTHER}}
    lab.answers[f"{P}/repository/commits/{SHA}"] = {"id": SHA}
    lab.statuses(SHA, [job("test", "success"), job("deploy", "manual")])
    body = owner.get(f"{BASE}/probe?branch=agent-b/probe").json()
    assert body["branch"] == {"name": "agent-b/probe", "head_sha": SHA, "found": True}
    tag = owner.get(f"{BASE}/probe?tag=v0.1.0").json()["tag"]
    assert (tag["name"], tag["sha"], tag["found"]) == ("v0.1.0", OTHER, True)
    commit = owner.get(f"{BASE}/probe?commit={SHA}").json()["commit"]
    assert commit == {
        "sha": SHA,
        "found": True,
        "checks": "pending",
        "checks_detail": [
            {"name": "test", "status": "success"},
            {"name": "deploy", "status": "pending"},
        ],
        "required_check": None,
        "branch_head_sha": OTHER,
        "ahead": True,
    }


def test_refs_gitlab_does_not_have_are_answers(owner: flow.Human, lab: Lab) -> None:
    assert owner.get(f"{BASE}/probe?branch=gone").json()["branch"] == {
        "name": "gone",
        "head_sha": None,
        "found": False,
    }
    tag = owner.get(f"{BASE}/probe?tag=v9").json()["tag"]
    assert (tag["sha"], tag["found"]) == (None, False)
    assert owner.get(f"{BASE}/probe?commit={OTHER}").json()["commit"] == {
        "sha": OTHER,
        "found": False,
    }


# --- refusals ----------------------------------------------------------------------------------


def test_without_a_token_every_read_is_no_grant_and_nothing_is_sent(
    unset: flow.Human, lab: Lab
) -> None:
    for query in ("pr=3", "branch=main", "tag=v1", f"commit={SHA}"):
        assert refusal(unset.get(f"{BASE}/probe?{query}")) == (
            409,
            "probe_not_configured",
            {"reason": "no_grant"},
        )
    assert lab.sent == []
    repository = unset.get(BASE).json()["repository"]
    assert (repository["probe_configured"], repository["probe_via"]) == (False, None)


@pytest.mark.parametrize(
    ("url", "setting", "probe_reason", "put_reason"),
    [
        (f"https://{OTHER_KIND}/acme/widget", None, "forge_not_github", "forge_not_gitlab"),
        (
            f"https://{OTHER_KIND}/acme/widget",
            {"host": OTHER_KIND, "kind": "gitlab"},
            "forge_not_github",
            "forge_not_gitlab",
        ),
        ("https://gitlab.unlisted.example/acme/widget", None, "host_not_listed", "host_not_listed"),
        (
            "https://code.example/acme/widget",
            {"host": "code.example", "kind": "gitlab"},
            "host_not_listed",
            "host_not_listed",
        ),
        ("https://gitea.example/acme/widget", None, "forge_not_github", "forge_not_gitlab"),
        (f"https://{GITEA}/acme/widget", None, "forge_not_github", "forge_not_gitlab"),
    ],
    ids=[
        "gitlab name listed as gitea",
        "gitlab name listed as gitea, set gitlab",
        "unlisted",
        "set gitlab",
        "gitea unlisted",
        "gitea name listed as gitea",
    ],
)
def test_the_probe_gate_and_the_token_route_refuse_a_host_alike(
    make_client: ClientFactory,
    migrated: Engine,
    lab: Lab,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    setting: dict[str, str] | None,
    probe_reason: str,
    put_reason: str,
) -> None:
    """The card's note 1: a host the operator's list gives another kind is no GitLab project,
    whatever its name or `settings.repository_forge` say, at the probe's gate and at `PUT
    …/forge/token` alike: `host_not_listed` only for a host the list does not name at all, by
    one code path (`forge.gate_reason`). Both refuse before any GitLab access."""
    asked: list[str] = []
    monkeypatch.setattr(gitlab_client, "read_token", lambda *args: asked.append("read_token"))
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": url})
    if setting is not None:
        with migrated.begin() as conn:
            conn.execute(update(t.project).values(settings={"repository_forge": setting}))
    assert refusal(owner.get(f"{BASE}/probe?pr=3")) == (
        409,
        "probe_not_configured",
        {"reason": probe_reason},
    )
    put = owner.client.put(
        f"/api/v1{BASE}/forge/token",
        json={"token": TOKEN, "url": url},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert refusal(put) == (409, "probe_not_configured", {"reason": put_reason})
    assert (asked, lab.sent) == ([], [])


def test_a_reader_without_project_admin_gets_no_reason(
    unset: flow.Human, lab: Lab, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, unset, role="coder")
    answer = agent.get(f"{BASE}/probe?pr=3")
    assert refusal(answer) == (409, "probe_not_configured", {})
    assert lab.sent == []


def test_a_token_set_by_whom_the_confirmation_does_not_name_is_not_used(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_owner_confirmed=False))
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[2] == {"reason": "no_grant"}
    assert lab.sent == []


def test_a_token_gitlab_refuses_is_recorded_rejected_and_answers_token_rejected(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    lab.answers[f"{P}/merge_requests/3"] = 401
    assert refusal(owner.get(f"{BASE}/probe?pr=3")) == (
        409,
        "probe_not_configured",
        {"reason": "token_rejected"},
    )
    assert token_row(migrated).last_result == "rejected"
    # Review finding 3: the project's source is gone at once, not after the next choice.
    repository = owner.get(BASE).json()["repository"]
    assert (repository["probe_configured"], repository["probe_via"]) == (False, None)
    sent = len(lab.sent)
    # From then on nothing is sent with it: the choice refuses before any request.
    assert refusal(owner.get(f"{BASE}/probe?branch=main"))[2] == {"reason": "token_rejected"}
    assert len(lab.sent) == sent
    assert owner.get(f"{BASE}/forge/token").json()["last_result"] == "rejected"


@pytest.mark.parametrize("status", [403, 404, 502])
def test_only_a_401_rejects_the_token(
    owner: flow.Human, lab: Lab, migrated: Engine, status: int
) -> None:
    """A refusal that is not GitLab refusing the token (no permission on one read, a project
    gone, GitLab down) marks nothing: the read is unavailable, or `no_grant` for a project the
    token cannot see (a 404), for now."""
    lab.answers[f"{P}/merge_requests/3"] = status
    expected = (409, "probe_not_configured") if status == 404 else (503, "probe_unavailable")
    if status == 404:
        lab.answers.pop(P)  # the project itself: a 404 on a merge request is an answer
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[:2] == expected
    assert token_row(migrated).last_result == "ok"


def test_a_gitlab_projects_reader_refuses_every_github_read(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    """The reads that stay GitHub's (§17.4.1) never run with a GitLab grant, and the GitLab
    project's reader sends nothing to api.github.com: no token goes there, GitLab's least."""
    chosen = reader(migrated).for_project(project_row(migrated).id)
    assert (chosen.via, chosen.token, chosen.configured_for(URL)) == ("owner_token", None, False)
    assert chosen.probes(URL)
    for read in (
        lambda: chosen.pull_request("acme/widget", 3),
        lambda: chosen.read_repository("acme/widget"),
        lambda: chosen.items("acme/widget", [3]),
        lambda: chosen.file("acme/widget", "README.md", 10),
    ):
        with pytest.raises(forge.NotCoveredError) as refused:
            read()
        assert refused.value.reason == "forge_not_github"
    assert chosen.repository_public("acme/widget") is False
    assert lab.sent == []


# --- the grant, asked again right before every request (the card's note 2) ----------------------


def test_a_token_removed_during_a_read_sends_nothing_more(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    """The source was chosen with the token; it is removed while GitLab answers the project
    read: the next request asks the grant again and is not sent."""
    lab.mr(3)

    def remove(path: str) -> None:
        if path == P:
            with migrated.begin() as conn:
                conn.execute(delete(t.forge_project_token))

    lab.during = remove
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[2] == {"reason": "no_grant"}
    assert lab.paths() == [P]


def test_a_confirmation_moved_during_a_read_sends_nothing_more(
    owner: flow.Human, lab: Lab, migrated: Engine, make_client: ClientFactory
) -> None:
    lab.mr(3)

    def unconfirm(path: str) -> None:
        if path == f"{P}/merge_requests/3":
            with migrated.begin() as conn:
                conn.execute(update(t.project).values(repository_owner_confirmed=False))

    lab.during = unconfirm
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[2] == {"reason": "no_grant"}
    assert lab.paths() == [P, f"{P}/merge_requests/3"]


def test_a_token_replaced_during_a_read_is_the_one_sent_next(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    lab.mr(3)
    project_id = project_row(migrated).id

    def replace_token(path: str) -> None:
        if path == P:
            assert KEY is not None
            sealed = secretbox.seal(KEY, forge_project_tokens.field(project_id), NEW_TOKEN.encode())
            with migrated.begin() as conn:
                conn.execute(
                    update(t.forge_project_token).values(token_sealed=sealed, generation="b" * 32)
                )

    lab.during = replace_token
    assert owner.get(f"{BASE}/probe?pr=3").status_code == 200
    assert [token for _, token in lab.sent] == [TOKEN, NEW_TOKEN, NEW_TOKEN]


def test_a_401_after_a_replacement_marks_only_the_token_sent(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    """GitLab refuses the old token, sent before the replacement: the new one is not marked."""
    lab.answers[P] = 401
    project_id = project_row(migrated).id

    def replace_token(path: str) -> None:
        assert KEY is not None
        sealed = secretbox.seal(KEY, forge_project_tokens.field(project_id), NEW_TOKEN.encode())
        with migrated.begin() as conn:
            conn.execute(
                update(t.forge_project_token).values(token_sealed=sealed, generation="b" * 32)
            )

    lab.during = replace_token
    assert refusal(owner.get(f"{BASE}/probe?pr=3"))[2] == {"reason": "token_rejected"}
    assert token_row(migrated).last_result == "ok"


# --- probe_configured and probe_via --------------------------------------------------------------


def test_the_projects_source_is_its_token_while_set(owner: flow.Human, lab: Lab) -> None:
    repository = owner.get(BASE).json()["repository"]
    assert (repository["probe_configured"], repository["probe_via"]) == (True, "owner_token")
    assert owner.delete(f"{BASE}/forge/token").status_code == 200
    repository = owner.get(BASE).json()["repository"]
    assert (repository["probe_configured"], repository["probe_via"]) == (False, None)


# --- a card's report (§6.6) ----------------------------------------------------------------------


def _reported(
    owner: flow.Human, make_client: ClientFactory, lab: Lab, **report: Any
) -> tuple[Any, str]:
    """A card claimed and reported with merge request 7, which names the card."""
    agent = flow.agent(make_client, owner)
    card = owner.post(f"{BASE}/tasks", {"title": "A card"}).json()
    lab.answers[f"{P}/merge_requests/7"]["description"] = f"Closes {card['id']}."
    assert agent.post(f"{BASE}/tasks/{card['id']}/claim", {}).status_code == 200
    pr = {"number": 7, "url": f"{URL}/-/merge_requests/7", "head": SHA, "state": "open"}
    stored = agent.post(f"{BASE}/tasks/{card['id']}/report", _report(pr=pr, **report))
    assert stored.status_code == 200, stored.text
    return agent, card["id"]


def _card(owner: flow.Human, card_id: str) -> dict[str, Any]:
    return dict(owner.get(f"{BASE}/tasks/{card_id}").json())


def _policy(owner: flow.Human, **policy: Any) -> None:
    response = owner.patch(BASE, {"policy": policy, "reason": "the merge closes the loop"})
    assert response.status_code == 200, response.text


def _merges(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        rows = conn.execute(select(t.event).where(t.event.c.kind == "task_merged")).all()
    return [row.payload for row in rows]


def test_a_report_is_observed_and_its_mismatch_read(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    lab.mr(7, statuses=[job("test", "success"), job("deploy", "manual")])
    lab.branch("agent-b/probe")
    _, card_id = _reported(owner, make_client, lab)
    assert probe.observe_report(migrated, reader(migrated), card_id)
    report = _card(owner, card_id)["report"]
    observed = {k: v for k, v in report["observed"].items() if k != "observed_at"}
    assert observed == {
        "pr_state": "open",
        "pr_head_sha": SHA,
        "checks": "pending",
        "required_check": None,
        "branch_head_sha": SHA,
    }
    assert report["mismatch"] is False
    lab.mr(7, sha=OTHER)  # pushed since the report
    assert probe.observe_report(migrated, reader(migrated), card_id)
    assert _card(owner, card_id)["report"]["mismatch"] is True


@pytest.mark.parametrize("fork_path", [{"id": 99, "path_with_namespace": "someone/widget"}, None])
def test_a_forks_merge_request_is_no_mismatch_beside_a_project_branch_of_its_name(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    lab: Lab,
    fork_path: dict[str, Any] | None,
) -> None:
    """The reported branch lives in the fork, readable or not; the project's own branch of
    that name is another one, whose head contradicts nothing (§17.4.1 `head_repo`)."""
    lab.mr(7, source=99)
    if fork_path is not None:
        lab.answers["/projects/99"] = fork_path
    lab.branch("agent-b/probe", head=OTHER)  # the project's own, unrelated branch
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    assert _card(owner, card_id)["report"]["mismatch"] is False


def test_the_projects_own_branch_of_another_head_is_a_mismatch(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    """The counterpart of the fork: from the project itself, the branch is the reported one."""
    lab.mr(7)
    lab.branch("agent-b/probe", head=OTHER)
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    assert _card(owner, card_id)["report"]["mismatch"] is True


def test_the_cards_own_merged_merge_request_closes_it_under_auto(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="admin", merged_closes="auto")
    lab.mr(7, state="merged")
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["pr"], told["merge_sha"], told["closed"]) == (7, "f" * 40, True)
    assert _card(owner, card_id)["status"] == "done"


def test_the_holders_own_merged_merge_request_closes_the_card_under_holder(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="holder", merged_closes="auto")
    lab.mr(7, state="merged")
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["closed"], told.get("blocked_by")) == (True, None)
    assert _card(owner, card_id)["status"] == "done"


def test_a_merged_merge_request_of_another_branch_closes_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="holder", merged_closes="auto")
    lab.mr(7, state="merged", branch="agent-c/elsewhere")
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["closed"], told["blocked_by"]) == (False, ["head_ref"])
    assert _card(owner, card_id)["status"] == "review"


def test_a_merge_request_merged_before_the_current_claim_began_closes_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="holder", merged_closes="auto")
    lab.mr(7, state="merged")  # merged an hour from now
    _, card_id = _reported(owner, make_client, lab)
    with migrated.begin() as conn:  # the claim the card is held under now began later
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card_id)
            .values(claim_since=clock.now() + timedelta(hours=2))
        )
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["closed"], told["blocked_by"]) == (False, ["merged_before_claim"])
    assert _card(owner, card_id)["status"] == "review"


def test_a_merged_merge_request_whose_head_is_not_the_reported_head_closes_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="holder", merged_closes="auto")
    lab.mr(7, state="merged")  # its head is SHA, as the report's `pr.head`
    _, card_id = _reported(owner, make_client, lab, head=OTHER, remote_head=OTHER)
    probe.observe_report(migrated, reader(migrated), card_id)
    assert _card(owner, card_id)["report"]["mismatch"] is False
    [told] = _merges(migrated)
    assert (told["closed"], told["blocked_by"]) == (False, ["reported_head"])
    assert _card(owner, card_id)["status"] == "review"


def test_a_merge_request_that_closed_another_card_closes_no_second_one(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    _policy(owner, done_authority="admin", merged_closes="auto")
    lab.mr(7, state="merged")
    _, first = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), first)
    _, second = _reported(owner, make_client, lab)  # the description names the second now
    probe.observe_report(migrated, reader(migrated), second)
    told = {m["task"]: m for m in _merges(migrated)}
    assert told[first]["closed"] is True
    assert (told[second]["closed"], told[second]["blocked_by"]) == (False, ["pull_request_shared"])
    assert _card(owner, second)["status"] == "review"


@pytest.mark.parametrize("fork_path", [{"id": 99, "path_with_namespace": "someone/widget"}, None])
def test_a_forks_merged_merge_request_closes_nothing(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    lab: Lab,
    fork_path: dict[str, Any] | None,
) -> None:
    _policy(owner, done_authority="admin", merged_closes="auto")
    lab.mr(7, state="merged", source=99)
    if fork_path is not None:
        lab.answers["/projects/99"] = fork_path
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["closed"], told["blocked_by"]) == (False, ["head_ref"])
    assert _card(owner, card_id)["status"] == "review"


def test_a_merge_under_notify_wakes_the_done_authority(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    lab.mr(7, state="merged")
    _, card_id = _reported(owner, make_client, lab)
    probe.observe_report(migrated, reader(migrated), card_id)
    [told] = _merges(migrated)
    assert (told["task"], told["closed"], told["done_authority"]) == (card_id, False, "reviewer")


def test_the_sweep_observes_a_gitlab_report(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    lab.mr(7)
    lab.branch("agent-b/probe")
    _, card_id = _reported(owner, make_client, lab)
    probe.sweep(migrated, reader(migrated))
    assert _card(owner, card_id)["report"]["observed"]["pr_state"] == "open"


def test_the_sweep_leaves_a_gitlab_project_without_its_token_alone(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, lab: Lab
) -> None:
    lab.mr(7)
    _, card_id = _reported(owner, make_client, lab)
    assert owner.delete(f"{BASE}/forge/token").status_code == 200
    probe.sweep(migrated, reader(migrated))
    assert _card(owner, card_id)["report"]["observed"] is None
    assert lab.sent == []


# --- visibility (§16.9) --------------------------------------------------------------------------


def _page_on(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.project).values(public_page="on", repository_public=None))


@pytest.mark.parametrize(
    ("visibility", "public"), [("public", True), ("internal", False), ("private", False)]
)
def test_only_public_counts_as_public(
    owner: flow.Human, lab: Lab, migrated: Engine, visibility: str, public: bool
) -> None:
    _page_on(migrated)
    lab.answers[P]["visibility"] = visibility
    probe.observe_visibility(migrated, reader(migrated), project_row(migrated).id)
    assert project_row(migrated).repository_public is public


def test_a_project_without_its_token_counts_as_private(
    unset: flow.Human, lab: Lab, migrated: Engine
) -> None:
    _page_on(migrated)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_public=True))
    probe.observe_visibility(migrated, reader(migrated), project_row(migrated).id)
    assert project_row(migrated).repository_public is False
    assert lab.sent == []


def test_a_visibility_gitlab_does_not_answer_counts_as_private(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    _page_on(migrated)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_public=True))
    lab.answers[P] = 502
    probe.observe_visibility(migrated, reader(migrated), project_row(migrated).id)
    assert project_row(migrated).repository_public is False


@pytest.mark.parametrize("by", ["observe", "sweep"])
def test_a_host_taken_off_the_list_takes_the_url_off_the_page(
    make_client: ClientFactory,
    migrated: Engine,
    lab: Lab,
    by: str,
) -> None:
    """Review finding 5 (§16.9, fail closed): the page showed the repository while GitLab
    said public; the operator takes the host off the list, so nothing reads it any more, and
    it is no longer known public: the stored `true` is cleared and the URL leaves the page,
    with nothing asked of GitLab."""
    owner = flow.human(lambda **kw: make_client(public_pages=True, **kw), migrated)
    flow.project(owner, "maity", repository={"url": URL, "default_branch": "main"})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(
                repository_owner_confirmed=True, repository_confirmed_by=owner.id
            )
        )
    _set_token(owner, lab)
    assert owner.patch(BASE, {"public_page": "on"}).status_code == 200
    lab.answers[P]["visibility"] = "public"
    project_id = project_row(migrated).id
    probe.observe_visibility(migrated, reader(migrated), project_id)
    assert project_row(migrated).repository_public is True

    def shown() -> str:
        got = make_client(public_pages=True).get("/maintainer/maity")
        assert got.status_code == 200
        return str(got.text)

    assert URL in shown()
    sent = len(lab.sent)
    delisted = forge.Forge(
        None,
        access=forge_access.ForgeAccess(migrated, None, KEY, frozenset(), ((GITEA, "gitea"),)),
    )
    if by == "observe":
        probe.observe_visibility(migrated, delisted, project_id)
    else:
        probe.sweep(migrated, delisted)
    assert project_row(migrated).repository_public is False
    assert URL not in shown()
    assert len(lab.sent) == sent


@pytest.mark.parametrize(
    "answer",
    [401, None, {"id": OWN_ID, "path_with_namespace": "acme/moved", "visibility": "public"}],
    ids=["token rejected", "project gone", "repository moved"],
)
def test_a_visibility_read_gitlab_refuses_fails_closed(
    owner: flow.Human, lab: Lab, migrated: Engine, answer: Any
) -> None:
    """A previously public project whose read now ends in a refusal (`token_rejected`,
    `no_grant`, `repository_moved`) is no longer known public: stored false, and the page
    loses its URL (§16.9)."""
    _page_on(migrated)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_public=True))
    if answer is None:
        lab.answers.pop(P)
    else:
        lab.answers[P] = answer
    probe.observe_visibility(migrated, reader(migrated), project_row(migrated).id)
    assert project_row(migrated).repository_public is False


def test_a_choice_is_kept_only_under_the_facts_it_was_made_on(
    owner: flow.Human, lab: Lab, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project's confirmation lands between the read of the facts and the choice: the
    reader chosen then must not be the one kept under the unconfirmed facts, or a later
    return to those facts would read with a token the grant no longer gives."""
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_owner_confirmed=False))
    access = forge_access.ForgeAccess(migrated, None, KEY, frozenset(), HOSTS)
    real = forge_access.ForgeAccess._facts
    landed: list[bool] = []

    def facts_then_confirm(self: Any, project_id: str) -> Any:
        found = real(self, project_id)
        if not landed:
            landed.append(True)
            with migrated.begin() as conn:
                conn.execute(update(t.project).values(repository_owner_confirmed=True))
        return found

    monkeypatch.setattr(forge_access.ForgeAccess, "_facts", facts_then_confirm)
    project_id = project_row(migrated).id
    forge.Forge(None, access=access).for_project(project_id)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_owner_confirmed=False))
    again = forge.Forge(None, access=access).for_project(project_id)
    assert (again.gitlab, again.refused) == (None, "no_grant")


def test_a_gitlab_host_that_does_not_answer_ends_only_its_own_work_in_a_round(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    lab: Lab,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A GitLab host down (or a project token's budget spent) leaves only that host's
    projects out of the sweep's round: a GitHub project's report after it is still read."""
    from tests.test_probe import REPO, FakeGitHub

    github = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: github(path))
    monkeypatch.setattr(forge.Forge, "_require_public", lambda _self, _repository, **_: None)
    github.pull(7)
    github.branch("agent-b/probe")
    lab.mr(7)
    _, gitlab_card = _reported(owner, make_client, lab)  # first: its work comes first
    lab.answers[P] = 503  # the GitLab host stops answering
    flow.project(owner, "hubby", repository=REPO)
    agent = flow.agent(make_client, owner, "hubby")
    hubby = "/projects/maintainer/hubby"
    card = owner.post(f"{hubby}/tasks", {"title": "A card"}).json()
    assert agent.post(f"{hubby}/tasks/{card['id']}/claim", {}).status_code == 200
    assert agent.post(f"{hubby}/tasks/{card['id']}/report", _report()).status_code == 200
    access = forge_access.ForgeAccess(migrated, None, KEY, frozenset({"maintainer"}), HOSTS)
    probe.sweep(migrated, forge.Forge("test-token", access=access))
    assert _card(owner, gitlab_card)["report"]["observed"] is None
    github_card = owner.get(f"{hubby}/tasks/{card['id']}").json()
    assert github_card["report"]["observed"]["pr_state"] == "open"


def test_a_rejection_is_recorded_whatever_the_calling_account_became(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    """The record of GitLab's 401 is the hub's own, not the caller's write: the write guard
    of the calling account (here one with no account row at all) does not stop it."""
    import contextvars

    from maity_hub import write_guard

    project = project_row(migrated)
    with migrated.connect() as conn:
        used = forge_project_tokens.grant(conn, KEY, project)
    gitlab_reader = gitlab_probe.Reader(migrated, KEY, project.id, URL, HOSTS)

    def as_a_gone_caller() -> None:
        write_guard.bind("hum-nobody-at-all")
        gitlab_reader._rejected(used)

    contextvars.copy_context().run(as_a_gone_caller)
    assert token_row(migrated).last_result == "rejected"


def test_a_merge_requests_url_is_built_from_the_url_as_stored_anew(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    """A row stored before URLs were normalised (`.git`, a trailing slash) gives the same
    link as the normalised one."""
    legacy = URL + ".git/"
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(repository_url=legacy))
        conn.execute(update(t.forge_project_token).values(url=legacy))
    lab.mr(3)
    pr = owner.get(f"{BASE}/probe?pr=3").json()["pr"]
    assert pr["url"] == f"{URL}/-/merge_requests/3"


def test_a_reader_chosen_for_another_url_is_no_grant() -> None:
    """The repository changed to another GitLab repository between the choice and the read:
    the read says `no_grant` (its grant was bound to the old URL), not `forge_not_github`."""
    from types import SimpleNamespace

    stale = forge.Forge(None, refused="forge_not_github", gitlab=SimpleNamespace(url=URL))
    project = SimpleNamespace(id="prj-x", repository_url=f"https://{HOST}/acme/other")
    with pytest.raises(forge.NotCoveredError) as refused:
        probe._gitlab_of(stale, project)
    assert refused.value.reason == "no_grant"


def test_the_sweep_looks_at_a_gitlab_projects_visibility(
    owner: flow.Human, lab: Lab, migrated: Engine
) -> None:
    _page_on(migrated)
    lab.answers[P]["visibility"] = "public"
    probe.sweep(migrated, reader(migrated))
    assert project_row(migrated).repository_public is True
