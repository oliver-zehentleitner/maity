"""docs/api.md §11.3: a grant that is revoked (the owner's token deleted, a link on a user
account unlinked, or the grant refused by the forge) leaves none of the family it read."""

from __future__ import annotations

import base64
import json
from collections import OrderedDict
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import (
    clock,
    events,
    forge,
    forge_access,
    forge_links,
    forge_tokens,
    github_app,
    ktw,
    outbound,
    probe,
    secretbox,
    wakeups,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory
from tests.test_keep_the_why import BASE, entry, export, kfile

URL = "https://github.com/maintainer-gh/private-thing"
REPO = "maintainer-gh/private-thing"
OPERATOR = "operator-token"
OWNER_TOKEN = "github_pat_owner_secret"
NARROW_TOKEN = "github_pat_owner_narrow"
INSTALLATION_TOKEN = "ghs_installation_7"
KEY = secretbox.parse_key(base64.b64encode(b"k" * 32).decode())
APP = github_app.GitHubApp("1", "maity-test", "unused", "client", "secret")
WHY = "/projects/maintainer/widget/keep-the-why"
PROJECT = "/projects/maintainer/widget"
SECRET = "uuid-2"  # an entry of the family the grant read


def family_files() -> dict[str, bytes]:
    return {
        ".keep-the-why": kfile(
            f"{BASE}/state.json", "m", ["- hub: hub — the server", "- cli: cli — the command"]
        ),
        "hub/.keep-the-why": kfile(f"{BASE}/hub/state.json", "m---hub"),
        "cli/.keep-the-why": kfile(f"{BASE}/cli/state.json", "m---cli"),
    }


def states() -> dict[str, Any]:
    return {
        f"{BASE}/state.json": export(entry(1), entry(2, "open")),
        f"{BASE}/hub/state.json": export(entry(3)),
        f"{BASE}/cli/state.json": export(entry(7)),
    }


class FakeForge:
    """The private repository by credential: the owner's token and the installation token
    read it, the operator's token sees it private unless `public` is set."""

    def __init__(self, web: Web) -> None:
        self.web = web
        self.files = family_files()
        self.installation: int | None = None
        self.refused: dict[str, int] = {}  # token -> status the forge answers it with
        self.refuse_paths: dict[str, int] = {}  # file path -> status on granted reads
        self.public = False  # repository became public (operator token can read it)
        self.down = False  # no answer at all
        self.sent: list[tuple[str | None, str]] = []

    def send(self, fg: forge.Forge, path: str, query: Any = None, raw_cap: Any = None) -> Any:
        self.sent.append((fg.token, path))
        if self.down:
            raise forge.ForgeUnavailableError("the forge did not answer: timeout")
        if fg.token in self.refused:
            raise forge.ForgeUnavailableError("refused", self.refused[fg.token])
        granted = fg.token in (OWNER_TOKEN, INSTALLATION_TOKEN)
        if path == f"/repos/{REPO}":
            if granted:
                return {"private": not self.public, "full_name": REPO}
            if fg.token == OPERATOR:
                return {"private": not self.public, "full_name": REPO}
            return None
        prefix = f"/repos/{REPO}/contents/"
        if path.startswith(prefix):
            rel = path[len(prefix) :]
            if granted and rel in self.refuse_paths:
                raise forge.ForgeUnavailableError("refused", self.refuse_paths[rel])
            if not granted and not (self.public and fg.token == OPERATOR):
                return None
            found = self.files.get(rel)
            if found is None:
                return None
            return {
                "type": "file",
                "size": len(found),
                "encoding": "base64",
                "content": base64.b64encode(found).decode(),
            }
        return None


class Web:
    def __init__(self) -> None:
        self.states = states()

    def read(self, url: str, **_: Any) -> outbound.Answer:
        found = self.states.get(url)
        if found is None:
            return outbound.Answer(404, {}, b"")
        return outbound.Answer(200, {}, json.dumps(found).encode())


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeForge:
    web = Web()
    fg = FakeForge(web)
    monkeypatch.setattr(
        forge.Forge,
        "_send",
        lambda self, path, query=None, **kw: fg.send(self, path, query, **kw),
    )
    monkeypatch.setattr(outbound, "read", lambda url, **kw: web.read(url, **kw))

    def _inst(_a: Any, _r: str) -> int | None:
        if fg.down:
            raise forge.ForgeUnavailableError("the forge did not answer: timeout")
        return fg.installation

    def _app_token(_a: Any, _i: int, keep: bool = True) -> str:
        if fg.down:
            raise forge.ForgeUnavailableError("the forge did not answer: timeout")
        return INSTALLATION_TOKEN

    monkeypatch.setattr(github_app.GitHubApp, "installation_of", _inst)
    monkeypatch.setattr(github_app.GitHubApp, "token", _app_token)
    monkeypatch.setattr(github_app, "_tokens", {})
    monkeypatch.setattr(forge, "_seen", {})
    monkeypatch.setattr(forge_access, "_last_via", OrderedDict())
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    # the views' background refresh would read on its own; the tests read themselves
    monkeypatch.setattr(ktw, "_refresh_later", lambda *a, **k: None)
    return fg


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(
        settings,
        forge_github_token=OPERATOR,
        github_app=APP,
        secret_key=KEY,
        forge_instance_namespaces=frozenset({"maintainer"}),
    )


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "widget", repository={"url": URL})
    assert human.post(f"{PROJECT}/repository/confirm", {"url": URL}).status_code == 200
    return human


def _access(owner: flow.Human) -> forge_access.ForgeAccess:
    app: Any = owner.client.app
    access: forge_access.ForgeAccess = app.state.forge_access
    return access


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        project_id: str = conn.execute(select(t.project.c.id)).scalar_one()
    return project_id


def _token(engine: Engine, human_id: str) -> None:
    assert KEY is not None
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.forge_token).values(
                human_id=human_id,
                forge="github",
                login="maintainer-gh",
                token_sealed=secretbox.seal(KEY, f"forge_token:{human_id}", OWNER_TOKEN.encode()),
                status="active",
                set_at=now,
                checked_at=now,
            )
        )


def _user_link(engine: Engine, human_id: str) -> str:
    now = clock.now()
    link_id = "fgl-user"
    with engine.begin() as conn:
        conn.execute(
            insert(t.forge_link).values(
                id=link_id,
                human_id=human_id,
                forge="github",
                installation_id=7,
                account_id=42,
                account_login="maintainer-gh",
                account_type="User",
                repository_selection="all",
                status="active",
                linked_at=now - timedelta(minutes=1),
                checked_at=now - timedelta(minutes=1),
            )
        )
    return link_id


def _read_family(owner: flow.Human) -> None:
    first = owner.get(WHY)
    assert first.status_code == 200, first.text
    assert first.json()["summary"]["entries"] == 4
    assert SECRET in first.text


def _nothing_served(owner: flow.Human, answer: Any) -> None:
    assert SECRET not in answer.text, answer.text
    body = answer.json()
    if answer.status_code == 200:
        assert body["members"] == [] and body["summary"]["entries"] == 0
    else:
        assert "last" not in body.get("error", {}).get("details", {}), answer.text


def _views_serve_nothing(owner: flow.Human) -> None:
    why = owner.get(WHY)  # without max_age: from the cache while one is kept
    _nothing_served(owner, why)
    view = owner.get(PROJECT)
    assert view.status_code == 200
    export_view = view.json()["keep_the_why_export"]
    assert SECRET not in view.text
    assert export_view is None or (
        export_view["members"] == [] and export_view["summary"]["entries"] == 0
    ), export_view
    listed = owner.get("/projects")
    assert listed.status_code == 200 and SECRET not in listed.text
    for item in listed.json()["items"]:
        kept = item["keep_the_why_export"]
        assert kept is None or (kept["members"] == [] and kept["summary"]["entries"] == 0)
    exported = owner.get(f"{WHY}/export")
    assert SECRET not in exported.text, exported.text


def _after_revocation(owner: flow.Human, fake: FakeForge) -> None:
    _views_serve_nothing(owner)
    fake.down = True  # a transient failure afterwards brings none of it back
    _views_serve_nothing(owner)
    later = owner.get(WHY, params={"max_age": 0})
    _nothing_served(owner, later)


def test_a_deleted_owner_token_leaves_none_of_the_family_it_read(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _token(migrated, owner.id)
    _read_family(owner)
    assert owner.delete("/me/forge/github/token").status_code == 204
    _after_revocation(owner, fake)


def test_an_unlinked_user_account_link_leaves_none_of_the_family_it_read(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    fake.installation = 7
    link_id = _user_link(migrated, owner.id)
    _read_family(owner)
    assert owner.delete(f"/me/forge/github/links/{link_id}").status_code == 204
    _after_revocation(owner, fake)


@pytest.mark.parametrize("grant_kind", ["owner_token", "user_link"])
def test_a_replica_that_missed_the_forget_serves_none_of_the_revoked_family(
    grant_kind: str, owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """The grant is revoked where this process does not hear of it (another replica's
    forget not arrived): the kept family is put back as that replica still holds it, and
    GET project, GET /projects, and GET /bootstrap are hit before the keep-the-why route."""
    if grant_kind == "owner_token":
        _token(migrated, owner.id)
    else:
        fake.installation = 7
        link_id = _user_link(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    kept = ktw.CACHE.cached(project_id)
    assert kept is not None
    if grant_kind == "owner_token":
        assert owner.delete("/me/forge/github/token").status_code == 204
    else:
        assert owner.delete(f"/me/forge/github/links/{link_id}").status_code == 204

    def put_back() -> None:
        with ktw.CACHE.guard:
            ktw.CACHE.entries[project_id] = kept

    # 1. GET /projects/{owner}/{slug} before keep-the-why
    put_back()
    view = owner.get(PROJECT)
    assert view.status_code == 200 and SECRET not in view.text
    assert view.json()["keep_the_why_export"] is None

    # 2. GET /projects before keep-the-why
    put_back()
    listed = owner.get("/projects")
    assert listed.status_code == 200 and SECRET not in listed.text
    for item in listed.json()["items"]:
        assert item["keep_the_why_export"] is None

    # 3. GET /bootstrap before keep-the-why
    put_back()
    boot = owner.get("/bootstrap", params={"project": "maintainer/widget"})
    assert boot.status_code == 200 and SECRET not in boot.text
    assert boot.json()["project"]["status"] == 200
    assert boot.json()["project"]["body"]["keep_the_why_export"] is None

    # 4. GET /projects/{owner}/{slug}/keep-the-why
    put_back()
    _views_serve_nothing(owner)


def test_an_external_401_on_a_cached_granted_reader_drops_the_family_at_once(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    _token(migrated, owner.id)
    _read_family(owner)
    fake.refused[OWNER_TOKEN] = 401  # revoked on the forge
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    refused = owner.get(WHY)
    assert refused.status_code != 200
    _nothing_served(owner, refused)
    fake.refused.clear()
    fake.down = True
    now[0] += ktw.FORCE_INTERVAL + 1
    _nothing_served(owner, owner.get(WHY, params={"max_age": 0}))
    view = owner.get(PROJECT).json()["keep_the_why_export"]
    assert view is None or view["members"] == []


@pytest.mark.parametrize("grant_kind", ["owner_token", "user_link"])
def test_a_transient_outage_after_chosen_expires_keeps_details_last(
    grant_kind: str,
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An active personal token or user-account link keeps details.last when a transient
    forge outage happens after ForgeAccess._chosen has expired."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    if grant_kind == "owner_token":
        _token(migrated, owner.id)
    else:
        fake.installation = 7
        _user_link(migrated, owner.id)
    _read_family(owner)

    # Expire both the KTW cache entry and ForgeAccess._chosen
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    _access(owner)._chosen.clear()
    fake.down = True

    answer = owner.get(WHY)
    assert answer.status_code == 503, answer.text
    details = answer.json()["error"]["details"]
    assert "last" in details, answer.text
    assert details["last"]["summary"]["entries"] == 4
    assert SECRET in answer.text


def test_a_refusal_on_a_child_config_drops_the_family_and_last_good(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 403/401 on a same-repository child .keep-the-why raises RootUnavailable and
    drops the kept family and every member's last_good."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    _token(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    assert any(k[0] == project_id for k in ktw.CACHE.last_good)

    fake.refuse_paths["hub/.keep-the-why"] = 403
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    refused = owner.get(WHY)
    assert refused.status_code != 200, refused.text
    _nothing_served(owner, refused)
    assert not any(k[0] == project_id for k in ktw.CACHE.last_good)


def _put_token(owner: flow.Human, monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    monkeypatch.setattr(forge_tokens, "login_of", lambda _tok: "maintainer-gh")
    saved = owner.client.put(
        "/api/v1/me/forge/github/token",
        json={"token": token},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert saved.status_code == 200, saved.text


@pytest.mark.parametrize("afterwards", ["replace_token", "delete_token", "unlink_app"])
def test_a_first_personal_token_keeps_the_app_family_through_a_transient_outage(
    afterwards: str,
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A first personal token leaves the App as the source, also on another replica: a later
    transient outage keeps details.last. Replacing or revoking a grant still drops the family."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    fake.installation = 7
    link_id = _user_link(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    kept = ktw.CACHE.cached(project_id)
    assert kept is not None and kept.granted == "app"
    saved_last_good = dict(ktw.CACHE.last_good)

    announced: list[str] = []
    real_announce = wakeups.announce_forget

    def spy_announce(conn: Any, what: str) -> None:
        announced.append(what)
        real_announce(conn, what)

    monkeypatch.setattr(wakeups, "announce_forget", spy_announce)
    _put_token(owner, monkeypatch, OWNER_TOKEN)

    assert ktw.CACHE.cached(project_id) == kept
    assert ktw.CACHE.last_good == saved_last_good
    assert f"repository-except-app:{project_id}" in announced
    wakeups.forgotten(f"repository-except-app:{project_id}")
    assert ktw.CACHE.cached(project_id) == kept

    now[0] += ktw.DEFAULT_MAX_AGE + 1
    _access(owner)._chosen.clear()
    fake.down = True
    answer = owner.get(WHY)
    assert answer.status_code == 503, answer.text
    details = answer.json()["error"]["details"]
    assert "last" in details, answer.text
    assert details["last"]["summary"]["entries"] == 4
    assert SECRET in answer.text

    # The fallback kept after that outage is still an App read on every replica.
    wakeups.forgotten(f"repository-except-app:{project_id}")
    assert ktw.CACHE.cached(project_id) is not None

    fake.down = False
    if afterwards == "replace_token":
        _put_token(owner, monkeypatch, NARROW_TOKEN)
    elif afterwards == "delete_token":
        assert owner.delete("/me/forge/github/token").status_code == 204
    else:
        assert owner.delete(f"/me/forge/github/links/{link_id}").status_code == 204
    assert ktw.CACHE.cached(project_id) is None
    assert not any(k[0] == project_id for k in ktw.CACHE.last_good)
    fake.down = True
    _access(owner)._chosen.clear()
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    _views_serve_nothing(owner)


@pytest.mark.parametrize("stale", ["owner_token", "mixed", "unlinked_app"])
def test_a_first_personal_token_drops_a_family_of_a_revoked_grant(
    stale: str,
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This replica missed the revocation: adding a first personal token drops what the
    revoked grant read, here and where the notice arrives, although a new grant now serves."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    project_id = _project_id(migrated)
    if stale == "unlinked_app":
        fake.installation = 7
        link_id = _user_link(migrated, owner.id)
        _read_family(owner)
        kept = ktw.CACHE.cached(project_id)
        saved_last_good = dict(ktw.CACHE.last_good)
        assert owner.delete(f"/me/forge/github/links/{link_id}").status_code == 204
        fake.installation = None
    else:
        _token(migrated, owner.id)
        _read_family(owner)
        fake.installation = 7
        _user_link(migrated, owner.id)
        if stale == "mixed":
            # The App reads the configuration, and a member keeps the export the token read.
            web_states = fake.web.states
            fake.web.states = {}
            now[0] += ktw.DEFAULT_MAX_AGE + 1
            _access(owner)._chosen.clear()
            mixed = owner.get(WHY)
            fake.web.states = web_states
            assert mixed.status_code == 200 and SECRET in mixed.text, mixed.text
            entry = ktw.CACHE.cached(project_id)
            assert entry is not None and entry.granted == "app" and not entry.app_only
        kept = ktw.CACHE.cached(project_id)
        saved_last_good = dict(ktw.CACHE.last_good)
        assert owner.delete("/me/forge/github/token").status_code == 204

    assert kept is not None
    with ktw.CACHE.guard:
        ktw.CACHE.entries[project_id] = kept
        ktw.CACHE.last_good.update(saved_last_good)

    announced: list[str] = []
    real_announce = wakeups.announce_forget

    def spy_announce(conn: Any, what: str) -> None:
        announced.append(what)
        real_announce(conn, what)

    monkeypatch.setattr(wakeups, "announce_forget", spy_announce)
    _put_token(owner, monkeypatch, OWNER_TOKEN)
    assert ktw.CACHE.cached(project_id) is None

    # Another replica hears the same notice.
    with ktw.CACHE.guard:
        ktw.CACHE.entries[project_id] = kept
        ktw.CACHE.last_good.update(saved_last_good)
    expected = (
        f"repository:{project_id}"
        if stale == "unlinked_app"
        else f"repository-except-app:{project_id}"
    )
    assert expected in announced
    wakeups.forgotten(expected)
    assert ktw.CACHE.cached(project_id) is None
    assert not any(k[0] == project_id for k in ktw.CACHE.last_good)


def test_replacing_a_rejected_personal_token_forgets_the_app_family(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected token is still a stored token: saving another replaces it and forgets reads."""

    fake.installation = 7
    _user_link(migrated, owner.id)
    _token(migrated, owner.id)
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_token)
            .where(t.forge_token.c.human_id == owner.id)
            .values(status="rejected")
        )
    _read_family(owner)
    project_id = _project_id(migrated)
    assert ktw.CACHE.cached(project_id) is not None

    _put_token(owner, monkeypatch, NARROW_TOKEN)
    assert ktw.CACHE.cached(project_id) is None


def test_replacing_the_owner_token_forgets_the_kept_family(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PUT /me/forge/github/token with a narrower replacement token forgets kept reads."""
    _token(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    assert ktw.CACHE.cached(project_id) is not None

    monkeypatch.setattr(forge_tokens, "login_of", lambda _tok: "maintainer-gh")
    replaced = owner.client.put(
        "/api/v1/me/forge/github/token",
        json={"token": NARROW_TOKEN},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert replaced.status_code == 200, replaced.text
    assert ktw.CACHE.cached(project_id) is None
    _views_serve_nothing(owner)


def test_relinking_an_installation_forgets_the_kept_family(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
) -> None:
    """Relinking an installation in forge_links.link forgets kept reads."""
    fake.installation = 7
    _user_link(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    assert ktw.CACHE.cached(project_id) is not None

    found = {
        "id": 7,
        "account": {"id": 42, "login": "maintainer-gh", "type": "User"},
        "repository_selection": "selected",
        "suspended": False,
    }
    with events.transaction(migrated) as conn:
        forge_links.link(conn, owner.id, found, app=APP)
    assert ktw.CACHE.cached(project_id) is None


@pytest.mark.parametrize("status", [401, 403])
def test_an_external_401_or_403_on_an_app_reader_drops_token_and_forgets_everywhere(
    status: int,
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 401/403 on an App reader drops the cached installation token and announces both
    token and repository forgets across replicas."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    fake.installation = 7
    _user_link(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)

    github_app._tokens[(APP.app_id, 7)] = (INSTALLATION_TOKEN, 9_999_999_999.0)
    announced: list[str] = []
    real_announce = wakeups.announce_forget

    def spy_announce(conn: Any, what: str) -> None:
        announced.append(what)
        real_announce(conn, what)

    monkeypatch.setattr(wakeups, "announce_forget", spy_announce)

    fake.refused[INSTALLATION_TOKEN] = status
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    refused = owner.get(WHY)
    assert refused.status_code != 200, refused.text
    _nothing_served(owner, refused)
    assert (APP.app_id, 7) not in github_app._tokens
    assert f"token:{APP.app_id}:7" in announced
    assert f"repository:{project_id}" in announced


def test_success_path_drops_last_good_on_grant_to_ungranted_transition(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When a granted read transitions to an ungranted read (e.g. token deleted and repo
    became public simultaneously) and a member export fails, last_good is not leaked."""
    now = [1000.0]
    monkeypatch.setattr(ktw, "now", lambda: now[0])
    _token(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    kept = ktw.CACHE.cached(project_id)
    assert kept is not None and kept.granted == "owner_token"
    saved_last_good = dict(ktw.CACHE.last_good)

    assert owner.delete("/me/forge/github/token").status_code == 204
    # Simulate a lagging replica that still holds kept and last_good while the repo is now
    # public and its member export endpoints are unavailable.
    with ktw.CACHE.guard:
        ktw.CACHE.entries[project_id] = kept
        ktw.CACHE.last_good.update(saved_last_good)
    fake.public = True
    fake.web.states.clear()

    reader = forge.Forge(OPERATOR, access=_access(owner))
    now[0] += ktw.DEFAULT_MAX_AGE + 1
    entry_after, _ = ktw.CACHE.get(reader, project_id, URL)
    assert entry_after.snapshot is not None
    exported = json.dumps(entry_after.snapshot.answer())
    assert SECRET not in exported, exported


def test_token_rejected_owner_is_exempt_from_caller_write_guard(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
) -> None:
    """A 401 on the owner's token marks it rejected even when triggered under another
    caller's ended write_guard context."""
    _token(migrated, owner.id)
    _read_family(owner)
    access = _access(owner)
    with migrated.connect() as conn:
        row = conn.execute(select(t.forge_token).where(t.forge_token.c.human_id == owner.id)).one()
        digest = forge_access._digest(row.token_sealed)

    # Bind a nonexistent/ended caller on the write_guard ContextVar (as if another human
    # whose account was deleted triggered the read). Without write_guard.exempt(conn),
    # _token_rejected_owner fails before updating the owner's token.
    token_ctx = write_guard._HUMAN.set("hum-ended-caller")
    try:
        access._token_rejected_owner(owner.id, digest)
    finally:
        write_guard._HUMAN.reset(token_ctx)

    with migrated.connect() as conn:
        status = conn.execute(
            select(t.forge_token.c.status).where(t.forge_token.c.human_id == owner.id)
        ).scalar_one()
    assert status == "rejected"
