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
from sqlalchemy import Engine, insert, select

from maity_hub import clock, forge, forge_access, github_app, ktw, outbound, probe, secretbox
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import flow
from tests.conftest import ClientFactory
from tests.test_keep_the_why import BASE, entry, export, kfile

URL = "https://github.com/maintainer-gh/private-thing"
REPO = "maintainer-gh/private-thing"
OPERATOR = "operator-token"
OWNER_TOKEN = "github_pat_owner_secret"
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
    read it, the operator's token sees it private."""

    def __init__(self) -> None:
        self.files = family_files()
        self.installation: int | None = None
        self.refused: dict[str, int] = {}  # token -> status the forge answers it with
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
                return {"private": True, "full_name": REPO}
            return {"private": True} if fg.token == OPERATOR else None
        prefix = f"/repos/{REPO}/contents/"
        if path.startswith(prefix):
            if not granted:
                return None
            found = self.files.get(path[len(prefix) :])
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
    fg = FakeForge()
    web = Web()
    monkeypatch.setattr(
        forge.Forge,
        "_send",
        lambda self, path, query=None, **kw: fg.send(self, path, query, **kw),
    )
    monkeypatch.setattr(outbound, "read", lambda url, **kw: web.read(url, **kw))
    monkeypatch.setattr(github_app.GitHubApp, "installation_of", lambda _a, _r: fg.installation)
    monkeypatch.setattr(github_app.GitHubApp, "token", lambda _a, i, keep=True: INSTALLATION_TOKEN)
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


def test_a_replica_that_missed_the_forget_serves_none_of_the_revoked_family(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """The token is deleted where this process does not hear of it (another replica's
    forget not arrived): the kept family is put back as that replica still holds it."""
    _token(migrated, owner.id)
    _read_family(owner)
    project_id = _project_id(migrated)
    kept = ktw.CACHE.cached(project_id)
    assert kept is not None
    assert owner.delete("/me/forge/github/token").status_code == 204
    with ktw.CACHE.guard:
        ktw.CACHE.entries[project_id] = kept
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
