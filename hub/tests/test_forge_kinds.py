"""docs/api.md §6.1 and §16.14: GitLab, Gitea and Bitbucket repository addresses, the project
setting `repository_forge` for the kind of the project's own host, and `MAITY_FORGE_HOSTS`, the
operator's list of hosts a later card may read. A link is an address the browser opens; nothing
here makes the hub request a host other than GitHub's (tsk-sqpcbndm0tvd)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import config, forge, settings_overview
from maity_hub import tables as t
from maity_hub.config import ConfigError, Settings
from tests import factory, flow
from tests.conftest import ClientFactory

PATH = "/projects/maintainer/maity"
DEEP = "/".join(f"g{n}" for n in range(21)) + "/proj"


def _refusal(url: str) -> forge.RepositoryURLError:
    with pytest.raises(forge.RepositoryURLError) as caught:
        forge.stored_repository_url(url)
    return caught.value


# --- the URL forms, per forge ------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "kind"),
    [
        ("https://gitlab.com/group/proj", "gitlab"),
        ("https://gitlab.com/" + DEEP, "gitlab"),
        ("https://gitlab.corp.example/platform/team/api", "gitlab"),
        ("https://gitea.com/owner/repo", "gitea"),
        ("https://codeberg.org/owner/repo", "gitea"),
        ("https://forgejo.corp.example/owner/repo", "gitea"),
        ("https://bitbucket.org/workspace/repo", "bitbucket"),
        ("https://bitbucket.corp.example/projects/KEY/repos/slug", "bitbucket"),
    ],
)
@pytest.mark.parametrize("suffix", ["", "/", ".git", ".git/"])
def test_each_forges_address_is_stored_without_its_suffix(
    base: str, kind: str, suffix: str
) -> None:
    assert len(DEEP.split("/")) == 22
    stored = forge.stored_repository_url(base + suffix)
    assert stored == base
    assert forge.kind_of(stored) == kind


def test_a_page_under_a_project_is_refused_with_the_project_hint() -> None:
    for url in (
        "https://gitlab.com/group/proj/-/tree/main",
        "https://gitlab.com/group/proj/-/merge_requests/3",
        "https://gitlab.corp.example/group/proj/-",
        "https://git.corp.example/group/-/proj",
        # github.com and bitbucket.org: a repository is always `owner/name`, so a longer path
        # is a page under it.
        "https://bitbucket.org/ws/repo/src/main",
        "https://bitbucket.org/ws/repo/pull-requests/3",
        "https://github.com/o/r/tree/main",
        "https://github.com/o/r/c",
    ):
        assert _refusal(url).hint == "page_address", url


@pytest.mark.parametrize(
    "url",
    [
        "git@gitlab.com:group/proj.git",
        "git@bitbucket.org:workspace/repo.git",
        "gitea@codeberg.org:owner/repo",
        "ssh://git@gitlab.com/group/proj.git",
        "SSH://git@gitlab.corp.example:2222/group/proj.git",
        "git+ssh://git@gitea.com/owner/repo.git",
        "Ssh+Git://git@gitea.com/owner/repo.git",
        "a@b:",
        "a@b://c",
    ],
)
def test_an_ssh_address_is_refused_with_the_https_hint(url: str) -> None:
    assert _refusal(url).hint == "ssh_address"


LONG_RUNS = ["!" * 50_000, "a" + "!" * 50_000 + "@", "a@" + "!" * 50_000, "ssh://" + "!" * 50_000]


class _Counted:
    """A compiled pattern whose every use is counted, then done as the original does it."""

    def __init__(self, pattern: re.Pattern[str], uses: dict[str, int], name: str) -> None:
        self._pattern = pattern
        self._uses = uses
        self._name = name

    def __getattr__(self, attribute: str) -> Any:
        self._uses[self._name] += 1
        return getattr(self._pattern, attribute)


@pytest.fixture
def checks_run(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """How often the URL check reached a pattern or a scan: the SSH tests, the host's and the
    segments' patterns. A value past `forge.INPUT_URL_MAX` must be refused before all of them
    (§6.1), so its cost is the length check alone; counted, not timed, so a loaded CI runner
    cannot fail it (a 0.5 s bound did, under xdist)."""
    uses = {"_ssh_address": 0, "_scp_part": 0, "_DNS_HOST": 0, "_SEGMENT": 0}
    for name in ("_ssh_address", "_scp_part"):
        original = getattr(forge, name)

        def counted(*args: Any, _name: str = name, _original: Any = original) -> Any:
            uses[_name] += 1
            return _original(*args)

        monkeypatch.setattr(forge, name, counted)
    for name in ("_DNS_HOST", "_SEGMENT"):
        monkeypatch.setattr(forge, name, _Counted(getattr(forge, name), uses, name))
    return uses


def test_the_counters_see_an_ordinary_check(checks_run: dict[str, int]) -> None:
    """The guard below means something only if the counters see the work of a value that is
    not cut by its length."""
    assert forge.stored_repository_url("https://gitlab.com/group/proj") == (
        "https://gitlab.com/group/proj"
    )
    assert checks_run["_ssh_address"] == 1 and checks_run["_DNS_HOST"] >= 1, checks_run
    assert checks_run["_SEGMENT"] >= 2, checks_run
    assert (
        forge.stored_repository_url("https://gitlab.com/group/proj")
        and checks_run["_ssh_address"] == 2
    )
    with pytest.raises(forge.RepositoryURLError):
        forge.stored_repository_url("git@gitlab.com:group/proj.git")
    assert checks_run["_scp_part"] >= 1, checks_run


@pytest.mark.parametrize("url", LONG_RUNS, ids=["bangs", "user-bangs-at", "at-bangs", "ssh-bangs"])
def test_a_long_value_is_refused_at_once(url: str, checks_run: dict[str, int]) -> None:
    assert len(url) > forge.INPUT_URL_MAX
    assert _refusal(url).hint is None
    assert checks_run == {"_ssh_address": 0, "_scp_part": 0, "_DNS_HOST": 0, "_SEGMENT": 0}


def test_a_long_value_is_refused_at_once_through_the_api(
    make_client: ClientFactory, migrated: Engine, checks_run: dict[str, int]
) -> None:
    owner = flow.human(make_client, migrated)
    for url in LONG_RUNS[:2]:
        checks_run.update(dict.fromkeys(checks_run, 0))
        response = owner.post(
            "/projects",
            {"slug": "lab", "name": "Lab", "repository": {"url": url}, "public_page": "off"},
        )
        assert response.status_code == 400
        assert response.json()["error"]["details"] == {
            "fields": {"repository.url": "not_a_repository_url"}
        }
        assert checks_run == {
            "_ssh_address": 0,
            "_scp_part": 0,
            "_DNS_HOST": 0,
            "_SEGMENT": 0,
        }, url[:8]


@pytest.mark.parametrize(
    "url",
    [
        "http://gitlab.com/group/proj",
        "https://gitlab.com:443/group/proj",
        "https://gitea.com:3000/owner/repo",
        "https://bitbucket.org/workspace",
        "https://github.com/owner",
        "git://gitlab.com/group/proj.git",
        # Not the SSH form: an empty or spaced user or host, no `:` after the host, a newline.
        "@gitlab.com:group/proj",
        "git@:group/proj",
        "git@gitlab.com",
        "git@gitlab.com/group:proj",
        "g it@gitlab.com:group/proj",
        "git@git lab.com:group/proj",
        "git@gitlab.com:group/proj\n",
        "ssh://git@gitlab.com/group/proj\n",
        "https://git@gitlab.com:group/proj",
    ],
)
def test_a_plain_refusal_has_no_hint(url: str) -> None:
    assert _refusal(url).hint is None


def test_the_api_names_the_hint_beside_the_field(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    for url, hint in (
        ("git@gitlab.com:group/proj.git", "ssh_address"),
        ("https://gitlab.com/group/proj/-/tree/main", "page_address"),
        ("https://bitbucket.org/ws/repo/src/main", "page_address"),
        ("https://github.com/o/r/tree/main", "page_address"),
    ):
        response = owner.post(
            "/projects",
            {"slug": "lab", "name": "Lab", "repository": {"url": url}, "public_page": "off"},
        )
        assert response.status_code == 400, url
        error = response.json()["error"]
        assert error["details"] == {
            "fields": {"repository.url": "not_a_repository_url"},
            "hint": hint,
        }
        assert error["message"] == forge.HINTS[hint]
    assert "repository's own address" in forge.HINTS["page_address"]
    for url in ("http://gitlab.com/a/b", "https://bitbucket.org/ws"):
        plain = owner.post(
            "/projects",
            {"slug": "lab", "name": "Lab", "repository": {"url": url}},
        )
        assert plain.status_code == 400, url
        assert plain.json()["error"]["details"] == {
            "fields": {"repository.url": "not_a_repository_url"}
        }, url


# --- the project setting -----------------------------------------------------------------


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, repository={"url": "https://git.firma.at/team/app"})
    return human


def _forge(client: Any, path: str = PATH) -> Any:
    return client.get(path).json()["repository"]["forge"]


def test_the_admin_sets_the_kind_of_the_own_host_and_it_applies_at_once(
    owner: flow.Human, migrated: Engine
) -> None:
    assert _forge(owner) == "other"
    assert owner.get(PATH).json()["settings"]["repository_forge"] is None
    value = {"host": "git.firma.at", "kind": "gitlab"}
    response = owner.patch(PATH, {"settings": {"repository_forge": value}})
    assert response.status_code == 200, response.text
    assert response.json()["repository"]["forge"] == "gitlab"
    assert response.json()["settings"]["repository_forge"] == value
    assert _forge(owner) == "gitlab"
    with migrated.connect() as conn:
        events = conn.execute(
            select(t.event.c.payload).where(t.event.c.kind == "project_updated")
        ).all()
    assert {"fields": {"settings.repository_forge": value}} in [e.payload for e in events]
    # The kind is a link, never a read target (§11): a GitLab host off the operator's read list
    # is not read, and says so (§17.4.1).
    probe = owner.get(PATH + "/probe?pr=1").json()["error"]
    assert probe["details"] == {"reason": "host_not_listed"}
    cleared = owner.patch(PATH, {"settings": {"repository_forge": None}})
    assert cleared.json()["repository"]["forge"] == "other"


def test_it_applies_to_the_own_host_only(owner: flow.Human) -> None:
    flow.project(owner, "second", repository={"url": "https://git.firma.at/team/other"})
    flow.project(owner, "third", repository={"url": "https://gitea.corp.example/a/b"})
    other_host = {"host": "git.elsewhere.example", "kind": "gitea"}
    assert owner.patch(PATH, {"settings": {"repository_forge": other_host}}).status_code == 200
    assert _forge(owner) == "other"
    own = {"host": "git.firma.at", "kind": "bitbucket"}
    assert owner.patch(PATH, {"settings": {"repository_forge": own}}).status_code == 200
    assert _forge(owner) == "bitbucket"
    # Another project on the same host keeps its own kind, and a label rule stays a label rule.
    assert _forge(owner, "/projects/maintainer/second") == "other"
    assert _forge(owner, "/projects/maintainer/third") == "gitea"
    # A new address on another host: the stored setting no longer names the project's host.
    moved = owner.patch(PATH, {"repository": {"url": "https://code.example.org/team/app"}})
    assert moved.status_code == 200, moved.text
    assert moved.json()["repository"]["forge"] == "other"


def test_github_com_is_never_remapped(owner: flow.Human) -> None:
    refused = owner.patch(
        PATH, {"settings": {"repository_forge": {"host": "github.com", "kind": "gitlab"}}}
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {
        "settings.repository_forge.host": "github_not_remapped"
    }
    stored = {"host": "git.firma.at", "kind": "gitlab"}
    owner.patch(PATH, {"settings": {"repository_forge": stored}})
    moved = owner.patch(PATH, {"repository": {"url": "https://github.com/team/app"}})
    assert moved.json()["repository"]["forge"] == "github"


@pytest.mark.parametrize(
    ("value", "field", "code"),
    [
        ({"host": "git.firma.at", "kind": "github"}, "kind", "unknown_forge"),
        ({"host": "git.firma.at", "kind": "other"}, "kind", "unknown_forge"),
        ({"host": "git.firma.at", "kind": "GitLab"}, "kind", "unknown_forge"),
        ({"host": "Git.Firma.at", "kind": "gitlab"}, "host", "not_a_host"),
        ({"host": "git.firma.at:8443", "kind": "gitlab"}, "host", "not_a_host"),
        ({"host": "https://git.firma.at", "kind": "gitlab"}, "host", "not_a_host"),
        ({"host": "10.0.0.1", "kind": "gitlab"}, "host", "not_a_host"),
        ({"host": "localhost", "kind": "gitlab"}, "host", "not_a_host"),
        ({"host": "gitlab", "kind": "gitlab"}, "host", "not_a_host"),
    ],
)
def test_a_malformed_setting_is_invalid(
    owner: flow.Human, value: dict[str, str], field: str, code: str
) -> None:
    response = owner.patch(PATH, {"settings": {"repository_forge": value}})
    assert response.status_code == 400
    assert response.json()["error"]["details"]["fields"] == {
        f"settings.repository_forge.{field}": code
    }
    assert _forge(owner) == "other"


@pytest.mark.parametrize("role", ["admin", "member"])
def test_agents_may_not_set_it(owner: flow.Human, make_client: ClientFactory, role: str) -> None:
    agent = flow.agent(make_client, owner, role=role)
    value = {"host": "git.firma.at", "kind": "gitlab"}
    response = agent.patch(PATH, {"settings": {"repository_forge": value}})
    assert response.status_code == 403
    assert response.json()["error"]["details"]["reason"] == "humans_only"
    assert _forge(agent) == "other"


@pytest.mark.parametrize(("role", "status"), [("admin", 200), ("member", 403)])
def test_only_a_human_project_admin_sets_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, role: str, status: int
) -> None:
    human = flow.human(make_client, migrated, "other")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, role, human_id=human.id)
    value = {"host": "git.firma.at", "kind": "gitea"}
    response = human.patch(PATH, {"settings": {"repository_forge": value}})
    assert response.status_code == status
    assert _forge(human) == ("gitea" if status == 200 else "other")


# --- MAITY_FORGE_HOSTS, the read list ------------------------------------------------------


def test_the_read_list_is_parsed() -> None:
    hosts = config.parse_forge_hosts(" git.corp.example=gitea, code.example.org=gitlab ,")
    assert hosts == (("code.example.org", "gitlab"), ("git.corp.example", "gitea"))
    assert config.parse_forge_hosts("") == ()
    env = {"MAITY_FORGE_HOSTS": "bitbucket.corp.example=bitbucket"}
    assert Settings.from_env(env).forge_hosts == (("bitbucket.corp.example", "bitbucket"),)
    # Unset: gitlab.com is read; set and empty, or only spaces: no host at all (§17.4.1).
    assert Settings.from_env({}).forge_hosts == (("gitlab.com", "gitlab"),)
    assert Settings.from_env({"MAITY_FORGE_HOSTS": ""}).forge_hosts == ()
    assert Settings.from_env({"MAITY_FORGE_HOSTS": "   "}).forge_hosts == ()
    listed = Settings.from_env({"MAITY_FORGE_HOSTS": "code.example.org=gitlab"}).forge_hosts
    assert listed == (("code.example.org", "gitlab"),)


@pytest.mark.parametrize(
    "value",
    [
        "git.corp.example",
        "git.corp.example=",
        "=gitlab",
        "git.corp.example=github",
        "git.corp.example=other",
        "git.corp.example=GitLab",
        "github.com=gitlab",
        "Git.Corp.example=gitlab",
        "git.corp.example:8443=gitlab",
        "https://git.corp.example=gitlab",
        "10.0.0.1=gitlab",
        "localhost=gitlab",
        "gitlab=gitlab",
        "git.corp.example=gitlab,git.corp.example=gitea",
        "git.corp.example=gitlab=gitea",
    ],
)
def test_a_malformed_read_list_stops_the_start(value: str) -> None:
    with pytest.raises(ConfigError, match="MAITY_FORGE_HOSTS"):
        Settings.from_env({"MAITY_FORGE_HOSTS": value})


def test_the_read_list_is_shown_to_the_instance_admin_and_is_not_secret() -> None:
    value = "git.corp.example=gitea"
    rows = settings_overview.settings_list(Settings.from_env({"MAITY_FORGE_HOSTS": value}))
    row = next(r for r in rows if r["name"] == "MAITY_FORGE_HOSTS")
    assert row == {
        "name": "MAITY_FORGE_HOSTS",
        "group": "forge",
        "source": "environment",
        "value": value,
        "secret": False,
        "admin": None,
    }


def test_a_listed_host_does_not_choose_the_link_kind(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The list gates reads for later cards; the kind of a link is the project's setting or the
    host's name (the owner's decision of 2026-12-09)."""
    listed = (("git.firma.at", "gitlab"),)
    owner = flow.human(lambda **kw: make_client(forge_hosts=listed, **kw), migrated)
    flow.project(owner, repository={"url": "https://git.firma.at/team/app"})
    assert _forge(owner) == "other"


# --- the read gate: which projects are read as GitLab (§17.4.1, tsk-en7hs4w9cjs1) ---------


@pytest.mark.parametrize(
    ("env", "source", "value"),
    [
        ({}, "default", "gitlab.com=gitlab"),
        ({"MAITY_FORGE_HOSTS": ""}, "environment", None),
        ({"MAITY_FORGE_HOSTS": "   "}, "environment", None),
        (
            {"MAITY_FORGE_HOSTS": " code.example.org=gitlab "},
            "environment",
            "code.example.org=gitlab",
        ),
    ],
)
def test_the_read_lists_default_and_its_explicit_empty_value_are_shown(
    env: dict[str, str], source: str, value: str | None
) -> None:
    rows = settings_overview.settings_list(Settings.from_env(env))
    row = next(r for r in rows if r["name"] == "MAITY_FORGE_HOSTS")
    assert (row["source"], row["value"], row["secret"]) == (source, value, False)


LISTED = (
    ("code.example.org", "gitlab"),
    ("gitlab.com", "gitlab"),
    ("gitlab.corp.example", "gitea"),
)


@pytest.mark.parametrize(
    ("url", "setting", "reason"),
    [
        ("https://github.com/acme/api", None, None),
        (None, None, None),
        ("https://gitlab.com/group/proj", None, None),
        ("https://code.example.org/a/b/c", None, None),
        # GitLab by its name or by the project's setting only: links, never a read.
        ("https://gitlab.elsewhere.example/a/b", None, "host_not_listed"),
        ("https://git.firma.at/a/b", {"host": "git.firma.at", "kind": "gitlab"}, "host_not_listed"),
        # The setting for another host changes nothing.
        (
            "https://git.firma.at/a/b",
            {"host": "git.other.example", "kind": "gitlab"},
            "forge_not_github",
        ),
        # The operator's kind wins over the name.
        ("https://gitlab.corp.example/a/b", None, "forge_not_github"),
        # ... and over the project's setting.
        (
            "https://gitlab.corp.example/a/b",
            {"host": "gitlab.corp.example", "kind": "gitlab"},
            "forge_not_github",
        ),
        ("https://gitea.corp.example/a/b", None, "forge_not_github"),
        ("https://bitbucket.org/a/b", None, "forge_not_github"),
        ("https://git.firma.at/a/b", None, "forge_not_github"),
    ],
)
def test_the_gate_reason(url: str | None, setting: Any, reason: str | None) -> None:
    assert forge.gate_reason(url, LISTED, setting) == reason
    github_only = forge.github_only_reason(url, LISTED, setting)
    assert github_only == ("host_not_listed" if reason == "host_not_listed" else "forge_not_github")


def test_a_listed_gitlab_host_is_a_gitlab_project_and_only_the_list_says_so() -> None:
    assert forge.gitlab_project("https://GitLab.com/group/proj", LISTED)
    assert forge.gitlab_project("https://code.example.org/a/b", LISTED)
    assert not forge.gitlab_project("https://gitlab.com/group/proj", ())
    assert not forge.gitlab_project("https://gitlab.corp.example/a/b", LISTED)
    assert not forge.gitlab_project("https://github.com/a/b", LISTED)
    assert not forge.gitlab_project(None, LISTED)
    assert forge.listed_kind("https://gitlab.corp.example/a/b", LISTED) == "gitea"
    assert forge.listed_kind("https://user@code.example.org/a/b", LISTED) == "gitlab"
    assert forge.listed_kind("https://code.example.org:8443/a/b", LISTED) is None


def test_a_gitlab_projects_repository_is_its_full_path() -> None:
    url = "https://gitlab.com/" + DEEP
    assert forge.repository_of(url, LISTED) == DEEP
    assert forge.repository_of("https://code.example.org/team/app", LISTED) == "team/app"
    # Without the list, or for a host the list does not read as GitLab, nothing is named.
    for unread, hosts in ((url, ()), ("https://gitlab.corp.example/a/b", LISTED)):
        with pytest.raises(forge.NotCoveredError) as caught:
            forge.repository_of(unread, hosts)
        assert caught.value.reason == "forge_not_github"
    assert forge.repository_of("https://github.com/acme/api", LISTED) == "acme/api"


def test_the_reason_off_github_follows_the_projects_choice() -> None:
    url = "https://gitlab.com/group/proj"
    unlisted = forge.Forge(None, refused="host_not_listed")
    assert forge.unread_reason(unlisted, url) == "host_not_listed"
    assert forge.unread_reason(unlisted, url, github_only=True) == "host_not_listed"
    ungranted = forge.Forge(None, refused="no_grant")
    assert forge.unread_reason(ungranted, url) == "no_grant"
    assert forge.unread_reason(ungranted, url, github_only=True) == "forge_not_github"
    assert forge.unread_reason(forge.Forge(None), url) == "forge_not_github"


def _gated(
    make_client: ClientFactory, migrated: Engine, hosts: tuple[tuple[str, str], ...], url: str
) -> tuple[flow.Human, Any]:
    def client(**kw: Any) -> Any:
        return make_client(forge_hosts=hosts, **kw)

    owner = flow.human(client, migrated)
    flow.project(owner, repository={"url": url})
    return owner, flow.agent(client, owner, "maity")


def _reason(response: Any) -> Any:
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "probe_not_configured"
    return error["details"].get("reason")


def _reads(client: Any) -> dict[str, Any]:
    """The reason of every read that refuses an unread project: the probe, the contract text,
    the import and the Keep the Why views."""
    issue = {"issue_url": "https://github.com/acme/api/issues/3"}
    return {
        "probe": _reason(client.get(PATH + "/probe?pr=1")),
        "contract": _reason(client.get(PATH + "/contract")),
        "import": _reason(client.post(PATH + "/tasks/import", issue)),
        "export": _reason(client.get(PATH + "/keep-the-why/export")),
        "bodies": _reason(client.get(PATH + "/keep-the-why/bodies")),
    }


def test_gitlab_com_by_default_is_a_gitlab_project_read_with_its_own_grant_only(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Unset, the list reads gitlab.com: no project token yet, so \x60no_grant\x60 on the probe; the
    reads that stay GitHub's say \x60forge_not_github\x60 (§17.4.1)."""
    owner, agent = _gated(
        make_client, migrated, Settings.from_env({}).forge_hosts, "https://gitlab.com/group/proj"
    )
    repository = owner.get(PATH).json()["repository"]
    assert (repository["forge"], repository["probe_configured"]) == ("gitlab", False)
    assert repository["probe_via"] is None
    github_only = "forge_not_github"
    assert _reads(owner) == {
        "probe": "no_grant",
        "contract": github_only,
        "import": github_only,
        "export": github_only,
        "bodies": github_only,
    }
    # The reason is for project:admin only.
    assert agent.get(PATH + "/probe?pr=1").json()["error"]["details"] == {}


@pytest.mark.parametrize(
    ("hosts", "url", "setting"),
    [
        # Set and empty: gitlab.com is not read either.
        ((), "https://gitlab.com/group/proj", None),
        ((("code.example.org", "gitlab"),), "https://gitlab.corp.example/team/app", None),
        ((("code.example.org", "gitlab"),), "https://git.firma.at/team/app", "gitlab"),
    ],
)
def test_a_gitlab_host_off_the_list_is_not_read_and_says_so(
    make_client: ClientFactory,
    migrated: Engine,
    hosts: tuple[tuple[str, str], ...],
    url: str,
    setting: str | None,
) -> None:
    owner, agent = _gated(make_client, migrated, hosts, url)
    if setting is not None:
        value = {"host": url.split("/")[2], "kind": setting}
        assert owner.patch(PATH, {"settings": {"repository_forge": value}}).status_code == 200
    repository = owner.get(PATH).json()["repository"]
    assert (repository["forge"], repository["probe_configured"]) == ("gitlab", False)
    assert set(_reads(owner).values()) == {"host_not_listed"}
    hidden = agent.get(PATH + "/probe?pr=1").json()["error"]
    assert (hidden["code"], hidden["details"]) == ("probe_not_configured", {})


@pytest.mark.parametrize(
    "url",
    [
        "https://gitea.corp.example/team/app",
        "https://bitbucket.org/team/app",
        # Listed with another kind: the operator's kind wins over the host's name.
        "https://gitlab.corp.example/team/app",
    ],
)
def test_other_forges_keep_forge_not_github(
    make_client: ClientFactory, migrated: Engine, url: str
) -> None:
    owner, _ = _gated(make_client, migrated, (("gitlab.corp.example", "gitea"),), url)
    assert set(_reads(owner).values()) == {"forge_not_github"}
