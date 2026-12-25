"""docs/api.md §17.4.1, "The grant": a GitLab project's access token, `GET`, `PUT` and `DELETE
…/forge/token`, the conditional save, the binding to the repository URL, and what a read may
use. GitLab's answer (`gitlab.read_token`) is faked here by `GitLab`; the reads it makes are
tested against a fake GitLab server in test_gitlab_token_check.py."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import (
    account_deletion,
    clock,
    events,
    forge,
    forge_project_tokens,
    project_names,
    secretbox,
)
from maity_hub import gitlab as gitlab_client
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_orgs import team
from tests.test_two_factor import Clock, code_now, enrol
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

KEY = secretbox.parse_key(base64.b64encode(b"g" * 32).decode())
OTHER_KEY = bytes(range(32))
HOST = "gitlab.example"
URL = f"https://{HOST}/acme/widget"
PROJECT = "/projects/maintainer/maity"
TOKEN_PATH = f"{PROJECT}/forge/token"
TOKEN = "glpat-the-secret-token-value"
GITLAB_ID = 4711
UNCONFIGURED = {
    "configured": False,
    "url": None,
    "set_at": None,
    "set_by": None,
    "expires_at": None,
    "scopes": None,
    "last_result": None,
}


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """A hub that lists `gitlab.example` as GitLab and has an instance key, unless the test
    asks for `no_key`."""
    key = None if "no_key" in request.fixturenames else KEY
    return replace(settings, secret_key=key, forge_hosts=((HOST, "gitlab"),))


@pytest.fixture
def no_key() -> None:
    """The instance has no MAITY_SECRET_KEY."""


def read(**changes: Any) -> gitlab_client.TokenRead:
    """What GitLab says of an acceptable token: this project's own, Reporter, `read_api`."""
    values: dict[str, Any] = {
        "scopes": ("read_api",),
        "expires_at": date(2027, 6, 30),
        "active": True,
        "kind": "project",
        "token_project_id": GITLAB_ID,
        "project_id": GITLAB_ID,
        "access_level": 20,
    }
    values.update(changes)
    return gitlab_client.TokenRead(**values)


class GitLab:
    """`gitlab_client.read_token`, answering `answer` (a `TokenRead`, or an exception to raise)
    and recording every (host, path, token) it was asked with. `during` runs inside the read,
    while no connection of the request is held: a change that lands during the check."""

    def __init__(self) -> None:
        self.answer: Any = read()
        self.asked: list[tuple[str, str, str]] = []
        self.during: Any = None

    def __call__(
        self, host: str, path: str, token: str, hosts: tuple[tuple[str, str], ...]
    ) -> gitlab_client.TokenRead:
        assert (host, "gitlab") in hosts  # asked only at a host the operator lists
        self.asked.append((host, path, token))
        if self.during is not None:
            self.during()
        if isinstance(self.answer, BaseException):
            raise self.answer
        answer: gitlab_client.TokenRead = self.answer
        return answer


@pytest.fixture
def gitlab(monkeypatch: pytest.MonkeyPatch) -> GitLab:
    fake = GitLab()
    monkeypatch.setattr(gitlab_client, "read_token", fake)
    return fake


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL})
    return owner


def put(who: flow.Human, token: str = TOKEN, url: str = URL, path: str = TOKEN_PATH) -> Any:
    return who.client.put(
        f"/api/v1{path}", json={"token": token, "url": url}, headers={"X-CSRF-Token": who.csrf}
    )


def project_row(engine: Engine, slug: str = "maity") -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project).where(t.project.c.slug == slug)).one()


def stored(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.forge_project_token)).all())


def token_events(who: flow.Human, project: str = PROJECT) -> list[dict[str, Any]]:
    items = who.get(f"{project}/events", params={"limit": 200}).json()["items"]
    return [e["payload"] for e in items if e["kind"] == "forge_token_changed"]


def refusal(response: Any) -> tuple[int, str, dict[str, Any]]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["details"]


# --- GET ------------------------------------------------------------------------------------


def test_an_unconfigured_project_answers_every_field_null(owner: flow.Human) -> None:
    answer = owner.get(TOKEN_PATH)
    assert answer.status_code == 200, answer.text
    assert answer.json() == UNCONFIGURED


def test_no_agent_and_no_member_without_project_admin_reads_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    assert admin_agent.get(TOKEN_PATH).status_code == 403
    member = flow.human(make_client, migrated, "colleague")
    factory.membership(migrated, project_row(migrated).id, "member", human_id=member.id)
    assert member.get(TOKEN_PATH).status_code == 403


# --- PUT: a token taken ---------------------------------------------------------------------


def test_a_token_is_checked_at_the_urls_host_sealed_and_never_shown(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    answer = put(owner)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert TOKEN not in answer.text
    assert body["set_at"]
    assert {k: v for k, v in body.items() if k != "set_at"} == {
        "configured": True,
        "url": URL,
        "set_by": {"id": owner.id, "handle": "maintainer"},
        "expires_at": "2027-06-30",
        "scopes": ["read_api"],
        "last_result": "ok",
    }
    # Every request of the check went to the host the owner saw, for the project's path.
    assert gitlab.asked == [(HOST, "acme/widget", TOKEN)]
    assert owner.get(TOKEN_PATH).json() == body
    [row] = stored(migrated)
    assert TOKEN.encode() not in row.token_sealed
    assert KEY is not None
    opened = secretbox.open_sealed(KEY, f"forge_project_token:{row.project_id}", row.token_sealed)
    assert opened == TOKEN.encode()
    assert token_events(owner) == [{"action": "set", "by": owner.id}]
    assert TOKEN not in json.dumps(owner.get(f"{PROJECT}/events").json())


def test_a_second_token_replaces_the_first(owner: flow.Human, gitlab: GitLab) -> None:
    assert put(owner).status_code == 200
    assert put(owner, "glpat-a-second-token").status_code == 200
    assert gitlab.asked[-1][2] == "glpat-a-second-token"
    assert [e["action"] for e in token_events(owner)] == ["set", "replaced"]


@pytest.mark.parametrize(
    ("level", "name"), [(20, "reporter"), (30, "developer"), (40, "maintainer"), (50, "owner")]
)
def test_reporter_and_every_higher_role_is_taken(
    owner: flow.Human, gitlab: GitLab, level: int, name: str
) -> None:
    gitlab.answer = read(access_level=level)
    assert put(owner).status_code == 200, name


def test_a_url_differing_only_as_creation_stores_one_is_the_same(
    owner: flow.Human, gitlab: GitLab
) -> None:
    assert put(owner, url="https://GITLAB.example/acme/widget.git/").status_code == 200


# --- PUT: refusals, nothing stored ----------------------------------------------------------


def _nothing_stored(owner: flow.Human, migrated: Engine) -> None:
    assert stored(migrated) == []
    assert token_events(owner) == []
    assert owner.get(TOKEN_PATH).json() == UNCONFIGURED


@pytest.mark.parametrize(
    ("answer", "fields", "role"),
    [
        (gitlab_client.TokenRefusedError(), {"token": "rejected"}, None),
        (read(active=False), {"token": "rejected"}, None),
        (read(scopes=("read_repository",)), {"token": "rejected"}, None),
        (read(scopes=()), {"token": "rejected"}, None),
        (read(scopes=("read_api", "api")), {"token": "too_broad"}, None),
        (read(scopes=("read_api", "write_repository")), {"token": "too_broad"}, None),
        (read(access_level=10), {"token": "rejected"}, "guest"),
        (read(access_level=15), {"token": "rejected"}, "planner"),
        (read(access_level=5), {"token": "rejected"}, "minimal_access"),
        (read(access_level=0), {"token": "rejected"}, "no_access"),
        (read(access_level=25), {"token": "rejected"}, "unknown"),
        (read(access_level=None), {"token": "rejected"}, "unknown"),
        (read(kind="group", token_project_id=None), {"token": "not_a_project_token"}, None),
        (read(kind="personal", token_project_id=None), {"token": "not_a_project_token"}, None),
        (read(token_project_id=99), {"token": "not_a_project_token"}, None),
        (read(kind="project", project_id=None), {"token": "not_a_project_token"}, None),
    ],
    ids=[
        "refused", "inactive", "no read_api", "no scope", "api beside", "write beside", "guest",
        "planner", "minimal access", "no access", "unknown level", "no level", "group token",
        "personal token", "another project's", "no project id",
    ],
)  # fmt: skip
def test_a_token_gitlab_refuses_or_the_hub_does_not_take_is_invalid_and_not_stored(
    owner: flow.Human,
    gitlab: GitLab,
    migrated: Engine,
    answer: Any,
    fields: dict[str, str],
    role: str | None,
) -> None:
    gitlab.answer = answer
    refused = put(owner)
    status, code, details = refusal(refused)
    assert (status, code, details["fields"]) == (400, "invalid", fields)
    assert details.get("role") == role
    assert TOKEN not in refused.text
    _nothing_stored(owner, migrated)


def test_a_role_never_carries_a_string_of_gitlabs(owner: flow.Human, gitlab: GitLab) -> None:
    """`details.role` comes from the hub's own list by the numeric level, whatever else GitLab
    said: a level it does not list reads `unknown`."""
    assert set(forge_project_tokens.ROLES.values()) >= {"guest", "planner", "minimal_access"}
    assert all(name == name.lower() for name in forge_project_tokens.ROLES.values())
    gitlab.answer = read(access_level=11)
    assert refusal(put(owner))[2]["role"] == "unknown"


def test_gitlab_not_answering_is_forge_unavailable(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    gitlab.answer = forge.ForgeUnavailableError("timed out")
    assert refusal(put(owner))[:2] == (503, "forge_unavailable")
    _nothing_stored(owner, migrated)


def test_a_gitlab_that_cannot_be_reached_stores_nothing(
    owner: flow.Human, migrated: Engine
) -> None:
    """The real reader, unfaked: the test network reaches no GitLab, so the check is GitLab
    not answering, and no token is ever stored unchecked."""
    assert refusal(put(owner))[:2] == (503, "forge_unavailable")
    _nothing_stored(owner, migrated)


def test_a_project_gitlab_answers_under_another_path_is_repository_moved(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    gitlab.answer = forge.NotCoveredError("repository_moved")
    assert refusal(put(owner)) == (409, "probe_not_configured", {"reason": "repository_moved"})
    _nothing_stored(owner, migrated)


@pytest.mark.parametrize(
    "url", [URL + "-other", "https://gitlab.example/acme/other", "https://evil.example/acme/widget"]
)
def test_another_url_than_the_projects_is_repository_changed_before_gitlab_is_asked(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, url: str
) -> None:
    assert refusal(put(owner, url=url)) == (
        409,
        "conflict",
        {"reason": "repository_changed", "url": URL},
    )
    assert gitlab.asked == []
    _nothing_stored(owner, migrated)


def test_a_project_without_a_repository_is_repository_changed(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    """§1.3, §17.4.1: with no repository, no `url` matches, so the compare answers first; never
    `forge_not_gitlab`, whatever URL is sent."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    for url in (URL, "https://github.com/acme/widget", "not a url"):
        assert refusal(put(owner, url=url)) == (
            409,
            "conflict",
            {"reason": "repository_changed", "url": None},
        )
    assert gitlab.asked == []


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://github.com/acme/widget", "forge_not_gitlab"),
        ("https://gitea.example/acme/widget", "forge_not_gitlab"),
        ("https://gitlab.other.example/acme/widget", "host_not_listed"),
    ],
)
def test_a_project_the_hub_does_not_read_as_gitlab_is_probe_not_configured(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab, url: str, reason: str
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": url})
    assert refusal(put(owner, url=url)) == (409, "probe_not_configured", {"reason": reason})
    assert gitlab.asked == []


def test_a_host_gitlab_only_by_the_projects_setting_is_not_listed(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    url = "https://code.example/acme/widget"
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": url})
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).values(
                settings={"repository_forge": {"host": "code.example", "kind": "gitlab"}}
            )
        )
    assert refusal(put(owner, url=url)) == (
        409,
        "probe_not_configured",
        {"reason": "host_not_listed"},
    )
    assert gitlab.asked == []


def test_without_the_secret_key_nothing_is_checked_or_stored(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, no_key: None
) -> None:
    assert refusal(put(owner))[:2] == (409, "secret_key_missing")
    assert gitlab.asked == []
    _nothing_stored(owner, migrated)


# --- PUT: who --------------------------------------------------------------------------------


def test_only_the_namespace_owner_sets_it_never_an_agent_or_a_co_admin(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    refused = admin_agent.client.put(
        f"/api/v1{TOKEN_PATH}", json={"token": TOKEN, "url": URL}, headers=admin_agent.auth
    )
    assert refused.status_code == 403
    co_admin = flow.human(make_client, migrated, "co-admin")
    factory.membership(migrated, project_row(migrated).id, "admin", human_id=co_admin.id)
    assert co_admin.get(TOKEN_PATH).status_code == 200  # project:admin reads it
    assert refusal(put(co_admin))[:2] == (403, "forbidden")
    assert gitlab.asked == []
    assert stored(migrated) == []


def test_setting_it_needs_a_recent_factor_before_gitlab_is_asked(
    owner: flow.Human, gitlab: GitLab, moment: Clock
) -> None:
    secret, _ = enrol(owner, moment)
    moment.move(minutes=11)
    refused = put(owner)
    assert refusal(refused)[:2] == (403, "forbidden")
    assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert gitlab.asked == []
    # The removal needs none.
    assert owner.delete(TOKEN_PATH).status_code == 200
    assert owner.post("/auth/second-factor/verify", {"code": code_now(secret, moment.at)})
    assert put(owner).status_code == 200


def test_an_organisations_owner_sets_it_and_its_admin_does_not(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    owner = flow.human(make_client, migrated)
    _, people = team(make_client, migrated, owner)
    made = owner.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert made.status_code in (200, 201), made.text
    path = "/projects/oz-team/shop/forge/token"
    assert put(people["owner2"], path=path).status_code == 200
    with migrated.connect() as conn:
        shop = conn.execute(select(t.project.c.id).where(t.project.c.slug == "shop")).scalar_one()
    factory.membership(migrated, shop, "admin", human_id=people["admin"].id)
    assert refusal(put(people["admin"], path=path)) == (403, "forbidden", {"reason": "org_role"})


def _error(response: Any) -> tuple[int, str, str, dict[str, Any]]:
    error = response.json()["error"]
    return response.status_code, error["code"], error["message"], error["details"]


def test_who_sets_it_is_refused_in_the_routes_own_words(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    """The namespace owner's check of `PUT` as it answers now (test_namespace_owner_gates.py has
    the other routes that ask it): an agent is refused before the route, by `HumanCaller`; a
    co-owner who is not the namespace owner gets the route's own text; an admin and a member of
    the organisation that owns the project, both owners of the project, get `org_role`."""
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository={"url": URL})
    agent = flow.agent(make_client, owner, trust="admin", role="coder")
    refused = agent.client.put(
        f"/api/v1{TOKEN_PATH}", json={"token": TOKEN, "url": URL}, headers=agent.auth
    )
    assert _error(refused) == (403, "forbidden", "this endpoint is for humans", {})
    co_owner = flow.human(make_client, migrated, "co-owner")
    factory.membership(migrated, project_row(migrated).id, "owner", human_id=co_owner.id)
    assert _error(put(co_owner)) == (
        403,
        "forbidden",
        "only the project's namespace owner sets its GitLab token",
        {},
    )
    _, people = team(make_client, migrated, owner)
    made = owner.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert made.status_code == 201, made.text
    path = "/projects/oz-team/shop/forge/token"
    shop = project_row(migrated, "shop").id
    for role in ("admin", "member"):
        factory.membership(migrated, shop, "owner", human_id=people[role].id)
        assert _error(put(people[role], path=path)) == (
            403,
            "forbidden",
            "the role in the organisation does not allow this",
            {"reason": "org_role"},
        )
    assert gitlab.asked == []
    assert stored(migrated) == []
    assert put(people["owner2"], path=path).status_code == 200


# --- the conditional save ---------------------------------------------------------------------


def test_a_url_change_during_the_check_stores_nothing(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """A co-admin's change lands while GitLab is asked: the save finds another URL than the
    check started from, refuses, and emits nothing."""
    moved = "https://gitlab.example/acme/elsewhere"

    def change() -> None:
        with migrated.begin() as conn:
            conn.execute(update(t.project).values(repository_url=moved))

    gitlab.during = change
    assert refusal(put(owner)) == (409, "conflict", {"reason": "repository_changed", "url": moved})
    assert gitlab.asked == [(HOST, "acme/widget", TOKEN)]
    _nothing_stored(owner, migrated)


def test_a_url_changed_and_changed_back_during_the_check_is_what_was_checked(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """The save compares the URL, not a version: the same URL the check ran for is stored."""

    def change_and_back() -> None:
        for url in ("https://gitlab.example/acme/elsewhere", URL):
            with migrated.begin() as conn:
                conn.execute(update(t.project).values(repository_url=url))

    gitlab.during = change_and_back
    assert put(owner).status_code == 200


def test_a_new_namespace_owner_during_the_check_stores_nothing(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, "other")

    def transfer() -> None:
        with migrated.begin() as conn:
            conn.execute(update(t.project).values(owner_id=other.id, owner_human_id=other.id))

    gitlab.during = transfer
    refused = put(owner)
    assert refusal(refused) == (409, "conflict", {"reason": "repository_changed", "url": URL})
    assert stored(migrated) == []


def test_an_organisation_owner_demoted_during_the_check_stores_nothing(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    owner = flow.human(make_client, migrated)
    org, people = team(make_client, migrated, owner)
    made = owner.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert made.status_code in (200, 201), made.text
    second = people["owner2"]

    def demote() -> None:
        with migrated.begin() as conn:
            conn.execute(
                update(t.org_member)
                .where(t.org_member.c.org_id == org["id"], t.org_member.c.human_id == second.id)
                .values(role="admin")
            )

    gitlab.during = demote
    refused = put(second, path="/projects/oz-team/shop/forge/token")
    assert refusal(refused) == (403, "forbidden", {"reason": "org_role"})
    assert stored(migrated) == []


# --- bound to the URL -------------------------------------------------------------------------


def test_a_change_or_clearing_of_the_url_removes_it_by_whoever_changed_it(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    co_admin = flow.human(make_client, migrated, "co-admin")
    factory.membership(migrated, project_row(migrated).id, "admin", human_id=co_admin.id)
    assert put(owner).status_code == 200
    # The same URL again keeps it.
    assert co_admin.patch(PROJECT, {"repository": {"url": URL}}).status_code == 200
    assert len(stored(migrated)) == 1
    changed = co_admin.patch(PROJECT, {"repository": {"url": "https://gitlab.example/acme/x"}})
    assert changed.status_code == 200, changed.text
    assert stored(migrated) == []
    assert token_events(owner)[-1] == {"action": "removed", "by": co_admin.id}
    assert owner.get(TOKEN_PATH).json() == UNCONFIGURED
    # A clearing removes the next one.
    assert owner.patch(PROJECT, {"repository": {"url": URL}}).status_code == 200
    assert put(owner).status_code == 200
    assert owner.patch(PROJECT, {"repository": None}).status_code == 200
    assert stored(migrated) == []
    assert token_events(owner)[-1] == {"action": "removed", "by": owner.id}


def test_a_transfer_removes_it(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    other = flow.human(make_client, migrated, "other")
    assert put(owner).status_code == 200
    project_id = project_row(migrated).id
    with events.transaction(migrated) as conn:
        project = events.lock_project(conn, project_id)
        project_names.move_to(conn, project, other.id, None, other.id)
    assert stored(migrated) == []
    with migrated.connect() as conn:
        kinds = conn.execute(
            select(t.event.c.payload).where(t.event.c.kind == "forge_token_changed")
        ).scalars()
        assert [p["action"] for p in kinds] == ["set", "removed"]


# --- DELETE ------------------------------------------------------------------------------------


def test_a_co_admin_removes_it_and_a_second_removal_changes_nothing(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    co_admin = flow.human(make_client, migrated, "co-admin")
    factory.membership(migrated, project_row(migrated).id, "admin", human_id=co_admin.id)
    assert put(owner).status_code == 200
    removed = co_admin.delete(TOKEN_PATH)
    assert (removed.status_code, removed.json()) == (200, UNCONFIGURED)
    again = co_admin.delete(TOKEN_PATH)
    assert (again.status_code, again.json()) == (200, UNCONFIGURED)
    assert [e["action"] for e in token_events(owner)] == ["set", "removed"]
    assert token_events(owner)[-1]["by"] == co_admin.id


def test_no_agent_and_no_plain_member_removes_it(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    assert put(owner).status_code == 200
    admin_agent = flow.agent(make_client, owner, trust="admin", role="coder")
    refused = admin_agent.client.delete(f"/api/v1{TOKEN_PATH}", headers=admin_agent.auth)
    assert refused.status_code == 403
    member = flow.human(make_client, migrated, "colleague")
    factory.membership(migrated, project_row(migrated).id, "member", human_id=member.id)
    assert member.delete(TOKEN_PATH).status_code == 403
    assert len(stored(migrated)) == 1


# --- what a read may use ------------------------------------------------------------------------


def _confirm(engine: Engine, by: str | None, confirmed: bool = True, slug: str = "maity") -> Any:
    with engine.begin() as conn:
        conn.execute(
            update(t.project).values(
                repository_owner_confirmed=confirmed, repository_confirmed_by=by
            )
        )
    return project_row(engine, slug)


def _no_grant(engine: Engine, project: Any, key: bytes | None = KEY) -> str:
    with engine.connect() as conn, pytest.raises(forge_project_tokens.NoGrant) as refused:
        forge_project_tokens.grant(conn, key, project)
    return refused.value.reason


def test_a_read_uses_it_only_while_its_setter_confirmed_the_repository(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    assert put(owner).status_code == 200
    assert _no_grant(migrated, _confirm(migrated, None, confirmed=False)) == "no_grant"
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        granted = forge_project_tokens.grant(conn, KEY, project)
    assert (granted.token, granted.url) == (TOKEN, URL) and len(granted.generation) == 32
    # A stored token the instance key cannot open counts as none.
    assert _no_grant(migrated, project, OTHER_KEY) == "no_grant"
    assert _no_grant(migrated, project, None) == "no_grant"
    with migrated.connect() as conn:
        assert forge_project_tokens.view(conn, project.id, OTHER_KEY) == UNCONFIGURED


def test_an_organisations_token_is_unused_once_another_owner_confirms(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    owner = flow.human(make_client, migrated)
    _, people = team(make_client, migrated, owner)
    owner.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert put(owner, path="/projects/oz-team/shop/forge/token").status_code == 200
    project = _confirm(migrated, owner.id, slug="shop")
    with migrated.connect() as conn:
        assert forge_project_tokens.grant(conn, KEY, project).token == TOKEN
    other = _confirm(migrated, people["owner2"].id, slug="shop")
    assert _no_grant(migrated, other) == "no_grant"
    # Reset: nobody's grants count, the token's setter's neither.
    assert _no_grant(migrated, _confirm(migrated, None, False, "shop")) == "no_grant"


def test_only_gitlabs_refusal_makes_a_token_rejected_never_its_stored_expiry(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """GitLab decides whether a token expired (§17.4.1): a stored `expires_at` long past still
    hands the token to the read, which GitLab then refuses; only that refusal, recorded by a
    later check, answers `token_rejected`."""
    gitlab.answer = read(expires_at=date(2000, 1, 1))
    assert put(owner).status_code == 200
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        used = forge_project_tokens.grant(conn, KEY, project)
    assert used.token == TOKEN
    assert owner.get(TOKEN_PATH).json()["expires_at"] == "2000-01-01"  # shown, nothing more
    # A later check reads expiry and scopes again; a refusal there is `rejected`.
    with migrated.begin() as conn:
        later = read(expires_at=date(2028, 1, 1))
        assert forge_project_tokens.checked_again(conn, project.id, used, later)
    assert owner.get(TOKEN_PATH).json()["expires_at"] == "2028-01-01"
    with migrated.begin() as conn:
        assert forge_project_tokens.checked_again(conn, project.id, used, None)
    assert owner.get(TOKEN_PATH).json()["last_result"] == "rejected"
    assert _no_grant(migrated, project) == "token_rejected"


# --- the account's deletion ------------------------------------------------------------------


def test_the_tokens_a_deleted_account_set_go_with_it(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, settings: Settings
) -> None:
    assert put(owner).status_code == 200
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, settings, owner.id)
    assert stored(migrated) == []
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.event.c.payload, t.event.c.actor_membership, t.event.c.actor_human_id)
            .where(t.event.c.kind == "forge_token_changed")
            .order_by(t.event.c.seq)
        ).all()
    # The removal names nobody (§2.9, §17.4.1): `by: null` and no actor, never the deleted account.
    assert [r.payload for r in rows] == [
        {"action": "set", "by": owner.id},
        {"action": "removed", "by": None},
    ]
    assert rows[0].actor_membership is not None  # the owner's own PUT has its actor
    assert (rows[1].actor_membership, rows[1].actor_human_id) == (None, None)


def test_the_pre_checks_come_in_the_contracts_order_before_any_outbound_call(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab, no_key: None
) -> None:
    """§17.4.1 fixes the first three refusals and their order, all before GitLab is asked:
    the URL compare, then a project the hub does not read as GitLab, then no instance key.
    A request that would fail all three gets the first; with the URL right, the second."""
    owner = flow.human(make_client, migrated)
    github = "https://github.com/acme/widget"
    flow.project(owner, "maity", repository={"url": github})
    assert refusal(put(owner, url=URL))[2] == {"reason": "repository_changed", "url": github}
    assert refusal(put(owner, url=github)) == (
        409,
        "probe_not_configured",
        {"reason": "forge_not_gitlab"},
    )
    assert gitlab.asked == []


# --- review round 1 (#2610) -------------------------------------------------------------------


def test_a_grants_repr_never_shows_the_token() -> None:
    grant = forge_project_tokens.Grant(TOKEN, URL, "a" * 32)
    assert TOKEN not in repr(grant) and TOKEN not in str(grant)
    assert URL in repr(grant)


@pytest.mark.parametrize(
    "token",
    ["glpat-ab\r\nX-Evil: 1", "glpat-ab\ncd", "glpat ab", "glpat-\x00ab", "glpat-\x7fab",
     "glpat-" + chr(0xE4) + "b", "glpat-" + chr(0x200B) + "ab", "\tglpat-ab"],
    ids=["crlf", "lf", "space", "nul", "del", "non-ascii", "zero-width", "tab"],
)  # fmt: skip
def test_a_token_that_is_not_printable_ascii_is_malformed_before_anything_is_read(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, token: str
) -> None:
    refused = put(owner, token=token)
    assert refusal(refused) == (400, "invalid", {"fields": {"token": "malformed"}})
    assert gitlab.asked == []
    _nothing_stored(owner, migrated)


def test_a_late_check_of_a_replaced_token_does_not_touch_the_new_one(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """A read took the first token; a `PUT` replaced it while GitLab was asked about the first;
    the late `rejected` for the first is not written onto the second."""
    assert put(owner).status_code == 200
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        first = forge_project_tokens.grant(conn, KEY, project)
    assert put(owner, "glpat-the-second-token").status_code == 200
    with migrated.begin() as conn:
        assert not forge_project_tokens.checked_again(conn, project.id, first, None)
    assert owner.get(TOKEN_PATH).json()["last_result"] == "ok"
    with migrated.connect() as conn:
        second = forge_project_tokens.grant(conn, KEY, project)
    assert second.token == "glpat-the-second-token"
    assert second.generation != first.generation
    # A late check after a removal writes nothing either.
    assert owner.delete(TOKEN_PATH).status_code == 200
    with migrated.begin() as conn:
        assert not forge_project_tokens.checked_again(conn, project.id, second, None)
    assert stored(migrated) == []


def _store_url(engine: Engine, url: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.project).values(repository_url=url))


@pytest.mark.parametrize(
    "legacy",
    [
        "https://GitLab.Example/acme/widget",
        "https://gitlab.example/acme/widget.git",
        "https://gitlab.example/acme/widget/",
    ],
    ids=["upper-case host", "dot git", "trailing slash"],
)
def test_a_url_stored_before_normalisation_is_asked_at_its_normalised_host_and_path(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, legacy: str
) -> None:
    """A row stored before URLs were normalised (20261114130000_repo_url_2048) keeps its
    spelling: GitLab is asked at the host and path creation would store, and the token stays
    bound to the URL as the project carries it, so a read can use it."""
    _store_url(migrated, legacy)
    answer = put(owner, url=legacy)
    assert answer.status_code == 200, answer.text
    assert gitlab.asked == [(HOST, "acme/widget", TOKEN)]
    assert answer.json()["url"] == legacy
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        assert forge_project_tokens.grant(conn, KEY, project).url == legacy


@pytest.mark.parametrize(
    "malformed",
    ["gitlab.example/acme/widget", "https://gitlab.example", "https://gitlab.example/acme"],
    ids=["no scheme", "no path", "one segment"],
)
def test_a_stored_url_that_names_no_repository_is_forge_not_gitlab_never_a_500(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, malformed: str
) -> None:
    _store_url(migrated, malformed)
    assert refusal(put(owner, url=malformed)) == (
        409,
        "probe_not_configured",
        {"reason": "forge_not_gitlab"},
    )
    assert gitlab.asked == []
    assert stored(migrated) == []


def test_a_bridge_calling_for_an_agent_neither_reads_sets_nor_removes_it(
    owner: flow.Human, gitlab: GitLab, make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_bridge_calls import Calls, _pair

    assert put(owner).status_code == 200
    served, bridge, _ = _pair(migrated, owner, trust="admin")
    calls = Calls(make_client(), bridge)
    assert calls.get(TOKEN_PATH, served.agent_id).status_code == 403
    body = {"token": "glpat-from-a-bridge", "url": URL}
    assert calls.send("PUT", TOKEN_PATH, body, served.agent_id).status_code == 403
    assert calls.send("DELETE", TOKEN_PATH, None, served.agent_id).status_code == 403
    assert all(token != "glpat-from-a-bridge" for _, _, token in gitlab.asked)
    assert len(stored(migrated)) == 1


def _unopenable(engine: Engine) -> None:
    """A stored token sealed under another key: the hub cannot open it."""
    with engine.begin() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
        conn.execute(
            update(t.forge_project_token).values(
                token_sealed=secretbox.seal(
                    OTHER_KEY, forge_project_tokens.field(project_id), b"glpat-old"
                )
            )
        )


def test_a_token_over_an_unopenable_row_is_set_not_replaced(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    assert put(owner).status_code == 200
    _unopenable(migrated)
    assert owner.get(TOKEN_PATH).json() == UNCONFIGURED
    assert put(owner, "glpat-a-fresh-token").status_code == 200
    assert [e["action"] for e in token_events(owner)] == ["set", "set"]
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        row = conn.execute(select(t.forge_project_token)).one()
    assert KEY is not None
    opened = secretbox.open_sealed(KEY, forge_project_tokens.field(project.id), row.token_sealed)
    assert opened == b"glpat-a-fresh-token"


def test_an_unopenable_row_is_removed_by_delete(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    assert put(owner).status_code == 200
    _unopenable(migrated)
    removed = owner.delete(TOKEN_PATH)
    assert (removed.status_code, removed.json()) == (200, UNCONFIGURED)
    assert stored(migrated) == []
    assert token_events(owner)[-1] == {"action": "removed", "by": owner.id}


def _org_shop(make_client: ClientFactory, migrated: Engine) -> dict[str, flow.Human]:
    owner = flow.human(make_client, migrated)
    _, people = team(make_client, migrated, owner)
    made = owner.post(
        "/projects",
        {"slug": "shop", "name": "Shop", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert made.status_code in (200, 201), made.text
    return people


SHOP = "/projects/oz-team/shop"


def test_on_an_organisations_project_an_owner_or_an_admin_removes_it_a_member_not(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab
) -> None:
    people = _org_shop(make_client, migrated)
    path = f"{SHOP}/forge/token"
    assert put(people["owner2"], path=path).status_code == 200
    shop = project_row(migrated, "shop").id
    factory.membership(migrated, shop, "member", human_id=people["member"].id)
    assert people["member"].delete(path).status_code == 403
    assert len(stored(migrated)) == 1
    removed = people["owner"].delete(path)  # another owner of the organisation, no step-up
    assert (removed.status_code, removed.json()) == (200, UNCONFIGURED)
    assert token_events(people["owner"], SHOP)[-1] == {
        "action": "removed",
        "by": people["owner"].id,
    }
    assert put(people["owner2"], path=path).status_code == 200
    factory.membership(migrated, shop, "admin", human_id=people["admin"].id)
    assert people["admin"].delete(path).status_code == 200  # project:admin, not an org owner
    assert stored(migrated) == []


def test_deleting_the_account_that_set_an_organisations_token_removes_it(
    make_client: ClientFactory, migrated: Engine, gitlab: GitLab, settings: Settings
) -> None:
    people = _org_shop(make_client, migrated)
    assert put(people["owner2"], path=f"{SHOP}/forge/token").status_code == 200
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, settings, people["owner2"].id)
    assert stored(migrated) == []
    assert token_events(people["owner"], SHOP)[-1] == {"action": "removed", "by": None}


# --- review round 2 (#2610) -------------------------------------------------------------------


def test_two_saves_at_the_same_clock_are_still_told_apart(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """Every save writes its own generation: a late `rejected` for the first token never marks
    the second, even when both were saved at the very same moment."""
    moment = clock.now()
    clock.set_source(lambda: moment)
    try:
        assert put(owner).status_code == 200
        project = _confirm(migrated, owner.id)
        with migrated.connect() as conn:
            first = forge_project_tokens.grant(conn, KEY, project)
        assert put(owner, "glpat-the-second-token").status_code == 200
        with migrated.connect() as conn:
            second = forge_project_tokens.grant(conn, KEY, project)
            set_at = conn.execute(select(t.forge_project_token.c.set_at)).scalar_one()
        assert set_at == moment  # the two saves share their time
        assert second.generation != first.generation
        with migrated.begin() as conn:
            assert not forge_project_tokens.checked_again(conn, project.id, first, None)
        assert owner.get(TOKEN_PATH).json()["last_result"] == "ok"
    finally:
        clock.reset()


@pytest.mark.parametrize(
    "later",
    [
        read(active=False),
        read(access_level=10),
        read(access_level=None),
        read(scopes=("read_api", "api")),
        read(scopes=("read_repository",)),
        read(kind="personal", token_project_id=None),
    ],
    ids=["inactive", "guest", "no level", "too broad", "no read_api", "not a project token"],
)
def test_a_later_check_records_ok_only_for_a_token_the_hub_would_take_now(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, later: gitlab_client.TokenRead
) -> None:
    """§17.4.1: a follow-up check judges GitLab's answer as setup does; a token the hub would
    refuse now is `rejected`, and its expiry and scopes are not taken over."""
    assert put(owner).status_code == 200
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        used = forge_project_tokens.grant(conn, KEY, project)
    before = owner.get(TOKEN_PATH).json()
    changed_later = replace(later, expires_at=date(2031, 1, 1))
    with migrated.begin() as conn:
        assert forge_project_tokens.checked_again(conn, project.id, used, changed_later)
    after = owner.get(TOKEN_PATH).json()
    assert after["last_result"] == "rejected"
    assert (after["expires_at"], after["scopes"]) == (before["expires_at"], before["scopes"])
    assert _no_grant(migrated, project) == "token_rejected"


@pytest.mark.parametrize("change", ["demoted", "removed"])
def test_a_delete_decides_on_the_membership_as_it_is_under_the_lock(
    owner: flow.Human,
    gitlab: GitLab,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """A co-admin lowered or removed between the route's first read and its lock no longer
    removes the token: the membership is read again under the lock."""
    co_admin = flow.human(make_client, migrated, "co-admin")
    member_id = factory.membership(
        migrated, project_row(migrated).id, "admin", human_id=co_admin.id
    )
    assert put(owner).status_code == 200
    locking = events.lock_project

    def demote_then_lock(conn: Any, project_id: str) -> Any:
        # A removal marks the row as no longer active (`active` NULL, the true-or-null marker).
        values = {"trust": "member"} if change == "demoted" else {"active": None}
        conn.execute(update(t.membership).where(t.membership.c.id == member_id).values(values))
        return locking(conn, project_id)

    monkeypatch.setattr(events, "lock_project", demote_then_lock)
    refused = co_admin.delete(TOKEN_PATH)
    assert refused.status_code == (403 if change == "demoted" else 404), refused.text
    monkeypatch.setattr(events, "lock_project", locking)
    assert len(stored(migrated)) == 1
    assert [e["action"] for e in token_events(owner)] == ["set"]


# --- review round 3 (#2610) -------------------------------------------------------------------


def test_a_rejection_is_sticky_for_its_token_and_only_a_new_save_clears_it(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    """A slow `ok` for a token that lands after its rejection writes nothing (§17.4.1:
    `rejected` until the owner sets a token again); a new `PUT` starts afresh."""
    assert put(owner).status_code == 200
    project = _confirm(migrated, owner.id)
    with migrated.connect() as conn:
        used = forge_project_tokens.grant(conn, KEY, project)
    with migrated.begin() as conn:
        assert forge_project_tokens.checked_again(conn, project.id, used, None)
    with migrated.begin() as conn:  # the slow check of the same token, finishing late
        assert not forge_project_tokens.checked_again(conn, project.id, used, read())
    assert owner.get(TOKEN_PATH).json()["last_result"] == "rejected"
    assert _no_grant(migrated, project) == "token_rejected"
    # The owner sets a token again: a new generation, `ok`, and later checks land on it.
    assert put(owner, "glpat-a-fresh-token").status_code == 200
    assert owner.get(TOKEN_PATH).json()["last_result"] == "ok"
    with migrated.connect() as conn:
        fresh = forge_project_tokens.grant(conn, KEY, project)
    assert fresh.token == "glpat-a-fresh-token" and fresh.generation != used.generation
    with migrated.begin() as conn:
        assert forge_project_tokens.checked_again(conn, project.id, fresh, read())
    assert owner.get(TOKEN_PATH).json()["last_result"] == "ok"


# --- the organisation's lock before the project's (§6.26) --------------------------------------


def _moved_at_the_project_lock(monkeypatch: pytest.MonkeyPatch, change: Any) -> None:
    """`change(conn, project_id)` runs once, at the route's project lock: between the route's
    first read of the project (its owner, its name) and the lock."""
    locking = events.lock_project
    done: list[bool] = []

    def change_then_lock(conn: Any, project_id: str) -> Any:
        if not done:
            done.append(True)
            change(conn, project_id)
        return locking(conn, project_id)

    monkeypatch.setattr(events, "lock_project", change_then_lock)


def _owned_by(owner_id: str, org_id: str | None) -> dict[str, Any]:
    if org_id is None:
        return {"owner_id": owner_id, "owner_human_id": owner_id, "owner_org_id": None}
    return {"owner_id": org_id, "owner_human_id": None, "owner_org_id": org_id}


PROJECT_MOVED = (
    409,
    "invalid_transition",
    "the project moved to another owner meanwhile: try again",
    {"reason": "project_moved"},
)


@pytest.mark.parametrize("way", ["out_of_the_organisation", "into_an_organisation"])
def test_a_delete_that_finds_the_project_moved_at_its_lock_is_refused(
    make_client: ClientFactory,
    migrated: Engine,
    gitlab: GitLab,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    """The route reads the owning organisation, locks it, then the project: a project that went
    to another owner in between is `project_moved`, and nothing is removed."""
    people = _org_shop(make_client, migrated)
    owner = people["owner"]
    if way == "out_of_the_organisation":
        path, slug = f"{SHOP}/forge/token", "shop"
        assert put(people["owner2"], path=path).status_code == 200
        values = _owned_by(owner.id, None)
    else:
        flow.project(owner, "maity", repository={"url": URL})
        path, slug = TOKEN_PATH, "maity"
        assert put(owner).status_code == 200
        values = _owned_by(owner.id, project_row(migrated, "shop").owner_org_id)

    def move(conn: Any, project_id: str) -> None:
        conn.execute(update(t.project).where(t.project.c.id == project_id).values(values))

    before = project_row(migrated, slug)
    _moved_at_the_project_lock(monkeypatch, move)
    assert _error(owner.delete(path)) == PROJECT_MOVED
    monkeypatch.undo()
    assert project_row(migrated, slug).owner_org_id == before.owner_org_id  # undone with the call
    assert len(stored(migrated)) == 1


def test_a_delete_whose_name_names_another_project_under_the_lock_is_refused(
    make_client: ClientFactory,
    migrated: Engine,
    gitlab: GitLab,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The membership is read again under the locks by the project's name: when that name now
    names another project of the same organisation (renamed in between, and another one renamed
    to it), the owners match but the project does not, and the call is `project_moved` too."""
    people = _org_shop(make_client, migrated)
    owner = people["owner"]
    made = owner.post(
        "/projects",
        {"slug": "shop2", "name": "Shop 2", "owner": "oz-team", "repository": {"url": URL}},
    )
    assert made.status_code == 201, made.text
    path = f"{SHOP}/forge/token"
    assert put(people["owner2"], path=path).status_code == 200
    other = project_row(migrated, "shop2").id

    def swap(conn: Any, project_id: str) -> None:
        conn.execute(update(t.project).where(t.project.c.id == project_id).values(slug="shop-old"))
        conn.execute(update(t.project).where(t.project.c.id == other).values(slug="shop"))

    _moved_at_the_project_lock(monkeypatch, swap)
    assert _error(owner.delete(path)) == PROJECT_MOVED
    monkeypatch.undo()
    assert project_row(migrated, "shop").id != other  # undone with the call
    assert len(stored(migrated)) == 1


# --- the token is the probe source a release's readiness reads (§6.7) ------------------------


def _open_release(owner: flow.Human, engine: Engine) -> dict[str, Any]:
    """An open release on a confirmed repository, with nothing to wait for but a probe source
    and no observation."""
    _confirm(engine, owner.id)
    empty = owner.patch(PROJECT, {"settings": {"release_checklist": []}})
    assert empty.status_code == 200, empty.text
    card = owner.post(
        f"{PROJECT}/tasks", {"title": "0.1.0", "kind": "release", "release": {"version": "0.1.0"}}
    )
    assert card.status_code == 201, card.text
    result: dict[str, Any] = card.json()
    assert result["release"]["readiness"]["blocking"] == [{"reason": "probe_not_configured"}]
    return result


def _ready_events(engine: Engine) -> int:
    with engine.connect() as conn:
        return len(conn.execute(select(t.event).where(t.event.c.kind == "release_ready")).all())


def _announced(engine: Engine, card: dict[str, Any]) -> bool:
    with engine.connect() as conn:
        data = conn.execute(select(t.card.c.release_data).where(t.card.c.id == card["id"])).scalar()
    return bool((data or {}).get("ready_announced"))


def test_setting_and_removing_the_token_rechecks_the_open_release(
    owner: flow.Human, gitlab: GitLab, migrated: Engine
) -> None:
    card = _open_release(owner, migrated)
    assert put(owner).status_code == 200
    assert _announced(migrated, card) and _ready_events(migrated) == 1
    assert owner.delete(TOKEN_PATH).status_code == 200
    assert not _announced(migrated, card)
    assert put(owner).status_code == 200
    assert _ready_events(migrated) == 2


def test_a_source_changed_without_a_recheck_is_caught_by_the_next_card_write(
    owner: flow.Human, gitlab: GitLab, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe source can change where nothing rechecks (a choice on a read, a transfer, a
    rejected token): the next card write, even one the release does not read, catches up."""
    from maity_hub import releases

    card = _open_release(owner, migrated)
    with monkeypatch.context() as patched:
        patched.setattr(releases, "recheck", lambda *_, **__: None)
        assert put(owner).status_code == 200
    assert _ready_events(migrated) == 0
    unrelated = owner.post(f"{PROJECT}/tasks", {"title": "Unrelated"})
    assert unrelated.status_code == 201, unrelated.text
    assert _announced(migrated, card) and _ready_events(migrated) == 1
    with monkeypatch.context() as patched:
        patched.setattr(releases, "recheck", lambda *_, **__: None)
        assert owner.delete(TOKEN_PATH).status_code == 200
    path = f"{PROJECT}/tasks/{unrelated.json()['id']}"
    assert owner.patch(path, {"title": "Still unrelated"}).status_code == 200
    assert not _announced(migrated, card)
