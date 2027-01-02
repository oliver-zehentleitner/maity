"""docs/api.md §11.4: which source reads a project's repository.

The App's reads (`installation_of`, `token`) and the forge's answers (`Forge._send`) are
faked; the choice, the confirmation it depends on and what each reader may read run
for real.
"""

from __future__ import annotations

import base64
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import (
    clock,
    errors,
    events,
    forge,
    forge_access,
    forge_links,
    github_app,
    ktw,
    ktw_reads,
    namespace,
    probe,
    secretbox,
    wakeups,
)
from maity_hub import tables as t
from maity_hub.config import Settings
from tests import factory, flow
from tests.conftest import ClientFactory

URL = "https://github.com/maintainer-gh/private-thing"
REPO = "maintainer-gh/private-thing"
OPERATOR = "operator-token"
OWN = frozenset({"maintainer"})  # MAITY_FORGE_INSTANCE_NAMESPACES: the owner's namespace
OWNER_TOKEN = "github_pat_owner_secret"
KEY = secretbox.parse_key(base64.b64encode(b"k" * 32).decode())
APP = github_app.GitHubApp("1", "maity-test", "unused", "client", "secret")


class FakeForge:
    """The forge by credential and path: what each token sees."""

    def __init__(self) -> None:
        self.private = True
        self.installation: int | None = 7
        self.gone: str | None = None  # the installation was suspended or removed
        self.owner_token_status = 200
        self.sent: list[tuple[str | None, str]] = []
        self.mints = 0

    def send(self, fg: forge.Forge, path: str, query: Any = None) -> Any:
        self.sent.append((fg.token, path))
        if fg.token == OWNER_TOKEN and self.owner_token_status != 200:
            raise forge.ForgeUnavailableError("refused", self.owner_token_status)
        if path == f"/repos/{REPO}":
            if fg.token in (OPERATOR, None) and self.private:
                return {"private": True} if fg.token == OPERATOR else None
            return {"private": self.private, "full_name": REPO}
        if path.startswith(f"/repos/{REPO}/branches/"):
            if fg.token in (OPERATOR, None) and self.private:
                return None
            return {"commit": {"sha": "a" * 40}}
        return None

    def token(self, _app: Any, installation_id: int, keep: bool = True) -> str:
        self.mints += 1
        if self.gone is not None:
            raise github_app.InstallationGoneError(self.gone)
        return f"ghs_installation_{installation_id}"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeForge:
    fg = FakeForge()
    monkeypatch.setattr(
        forge.Forge, "_send", lambda self, path, query=None, **_: fg.send(self, path, query)
    )
    monkeypatch.setattr(github_app.GitHubApp, "installation_of", lambda _app, repo: fg.installation)
    monkeypatch.setattr(
        github_app.GitHubApp, "token", lambda _app, i, keep=True: fg.token(_app, i, keep)
    )
    monkeypatch.setattr(forge, "_seen", {})
    monkeypatch.setattr(forge_access, "_last_via", OrderedDict())
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)  # the tests read themselves
    return fg


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(
        settings,
        forge_github_token=OPERATOR,
        github_app=APP,
        secret_key=KEY,
        forge_instance_namespaces=OWN,
    )


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human, "maity", repository={"url": URL})
    return human


def _project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        project_id: str = conn.execute(select(t.project.c.id)).scalar_one()
    return project_id


def _link(
    engine: Engine,
    human_id: str,
    installation_id: int = 7,
    status: str = "active",
    checked: timedelta = timedelta(0),
) -> None:
    """A link on a user account, last checked `checked` ago."""
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(
            insert(t.forge_link).values(
                id=f"fgl-{human_id[-6:]}{installation_id}",
                human_id=human_id,
                forge="github",
                installation_id=installation_id,
                account_id=42,
                account_login="maintainer-gh",
                account_type="User",
                repository_selection="selected",
                status=status,
                linked_at=now - checked,
                checked_at=now - checked,
            )
        )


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


def _reader(engine: Engine, own: frozenset[str] = OWN) -> forge.Forge:
    access = forge_access.ForgeAccess(engine, APP, KEY, own)
    return forge.Forge(OPERATOR, access=access).for_project(_project_id(engine))


def _confirm(owner: flow.Human) -> None:
    assert (
        owner.post("/projects/maintainer/maity/repository/confirm", {"url": URL}).status_code == 200
    )


# --- the owner's grants count only with the confirmation ---------------------------------


def test_no_owner_grant_is_used_without_the_confirmation(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """The contract's main point: an App installation and a token of the owner both
    cover the repository, and neither reads it while the URL is unconfirmed."""
    _link(migrated, owner.id)
    _token(migrated, owner.id)
    reader = _reader(migrated)
    assert (reader.granted, reader.via, reader.token) == (None, "instance", OPERATOR)
    with pytest.raises(forge.NotCoveredError) as raised:
        reader.branch(REPO, "main")
    assert raised.value.reason == "unconfirmed"
    assert all(token == OPERATOR for token, _ in fake.sent)


def test_a_confirmed_installation_reads_with_its_token(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _link(migrated, owner.id)
    _confirm(owner)
    reader = _reader(migrated)
    assert (reader.granted, reader.via) == ("app", "app")
    assert reader.branch(REPO, "main")["found"] is True
    assert fake.sent[-1] == ("ghs_installation_7", f"/repos/{REPO}/branches/main")


def test_a_grant_reads_its_projects_repository_and_no_other(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _link(migrated, owner.id)
    _confirm(owner)
    reader = _reader(migrated)
    reader.file("someone/else", "README.md", 100)
    assert fake.sent[-1] == (None, "/repos/someone/else/contents/README.md")  # anonymous
    with pytest.raises(forge.NotCoveredError):
        reader.items("someone/else", [1])


def test_a_confirmed_owner_token_reads_when_no_installation_covers(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    fake.installation = None
    _link(migrated, owner.id)
    _token(migrated, owner.id)
    _confirm(owner)
    reader = _reader(migrated)
    assert reader.via == "owner_token"
    assert reader.branch(REPO, "main")["found"] is True
    assert fake.sent[-1] == (OWNER_TOKEN, f"/repos/{REPO}/branches/main")


def test_an_installation_of_another_human_is_never_tried(
    owner: flow.Human, migrated: Engine, fake: FakeForge, make_client: ClientFactory
) -> None:
    """The App names installation 7, which is linked, but to a co-owner: only the
    namespace owner's grants count."""
    anna = flow.human(make_client, migrated, "anna")
    factory.membership(migrated, _project_id(migrated), "owner", human_id=anna.id)
    _link(migrated, anna.id)
    _confirm(owner)
    reader = _reader(migrated)
    assert reader.via == "instance"
    with pytest.raises(forge.NotCoveredError) as raised:
        reader.branch(REPO, "main")
    assert raised.value.reason == "private_without_grant"


def test_refs_the_forge_does_not_have_keep_the_chosen_reader(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ref that is not there is an answer: the choice stays, and no lookup of the App runs
    again for it. Only the repository itself missing chooses again."""
    _link(migrated, owner.id)
    _confirm(owner)
    lookups: list[str] = []

    def installation_of(_app: Any, repo: str) -> int | None:
        lookups.append(repo)
        return fake.installation

    monkeypatch.setattr(github_app.GitHubApp, "installation_of", installation_of)
    real_send = fake.send
    gone = [False]  # the repository itself is no longer there for the grant

    def send(fg: forge.Forge, path: str, query: Any = None) -> Any:
        if gone[0] or "/branches/nobody-" in path:
            fake.sent.append((fg.token, path))
            return None
        return real_send(fg, path, query)

    monkeypatch.setattr(forge.Forge, "_send", lambda self, path, query=None, **_: send(self, path))
    base = forge.Forge(OPERATOR, access=forge_access.ForgeAccess(migrated, APP, KEY, OWN))
    project_id = _project_id(migrated)
    for n in range(20):
        reader = base.for_project(project_id)
        assert reader.via == "app"
        assert reader.branch(REPO, f"nobody-{n}")["found"] is False
    assert lookups == [REPO], "one choice for every ref that is not there"
    assert fake.sent.count(("ghs_installation_7", f"/repos/{REPO}")) == 1  # asked once, kept
    gone[0] = True
    monkeypatch.setattr(forge, "_seen", {})  # the repository is asked about again
    with pytest.raises(forge.ForgeUnavailableError):
        base.for_project(project_id).branch(REPO, "nobody-gone")
    base.for_project(project_id)
    assert lookups == [REPO, REPO], "the repository itself missing chooses again"


def test_a_reader_is_still_chosen_only_while_its_facts_stand(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """`still_chosen` asks the database alone: the kept reader is the choice while nothing it
    rests on changed; a new grant of the owner (here a token stored) makes it no longer so,
    and nothing is asked of the forge for the answer."""
    _link(migrated, owner.id)
    _confirm(owner)
    base = forge.Forge(OPERATOR, access=forge_access.ForgeAccess(migrated, APP, KEY, OWN))
    project_id = _project_id(migrated)
    reader = base.for_project(project_id)
    sent = len(fake.sent)
    assert base.still_chosen(project_id, reader) is True
    _token(migrated, owner.id)
    assert base.still_chosen(project_id, reader) is False
    assert len(fake.sent) == sent and fake.mints == 1, "asked nothing of the forge"


# --- a repository that turns private, a grant that goes away ------------------------------


def test_a_repository_that_turns_private_falls_back_and_is_no_longer_read(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.private = False
    reader = _reader(migrated)
    assert reader.via == "instance"
    assert reader.branch(REPO, "main")["found"] is True
    fake.private = True
    forge._seen.clear()  # the next check is due (10 minutes, or a refusal)
    reads_before = len(fake.sent)
    with pytest.raises(forge.NotCoveredError) as raised:
        _reader(migrated).branch(REPO, "main")
    assert raised.value.reason == "private_without_grant"
    assert fake.sent[reads_before:] == [(OPERATOR, f"/repos/{REPO}")]  # the check, no read
    assert forge_access.probe_via(_project_id(migrated), URL, None, True) is None


def test_a_rejected_owner_token_falls_back_to_the_operators_token(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    fake.installation = None
    _token(migrated, owner.id)
    _confirm(owner)
    fake.owner_token_status = 401
    reader = _reader(migrated)
    assert reader.via == "instance"
    with pytest.raises(forge.NotCoveredError) as raised:
        reader.branch(REPO, "main")
    assert raised.value.reason == "token_rejected"
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_token.c.status)).scalar_one() == "rejected"
        [record] = conn.execute(
            select(t.account_record.c.data).where(
                t.account_record.c.type == "forge_access_changed",
                t.account_record.c.human_id == owner.id,
            )
        ).scalars()
    assert record["change"] == "token_rejected"


def _replace_token(engine: Engine, human_id: str, value: str) -> None:
    """The owner stores a new token: sealed anew, active again."""
    assert KEY is not None
    with engine.begin() as conn:
        conn.execute(
            update(t.forge_token)
            .where(t.forge_token.c.human_id == human_id)
            .values(
                token_sealed=secretbox.seal(KEY, f"forge_token:{human_id}", value.encode()),
                status="active",
            )
        )


def _token_state(engine: Engine, human_id: str) -> tuple[str, int]:
    """The token's status and how many `token_rejected` records its owner has."""
    with engine.connect() as conn:
        status = conn.execute(
            select(t.forge_token.c.status).where(t.forge_token.c.human_id == human_id)
        ).scalar_one()
        records = conn.execute(
            select(t.account_record.c.data).where(
                t.account_record.c.type == "forge_access_changed",
                t.account_record.c.human_id == human_id,
            )
        ).scalars()
        return status, sum(1 for r in records if r["change"] == "token_rejected")


def test_a_refusal_of_a_replaced_token_leaves_the_new_one_alone(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """A read still under way with the old token is refused after the owner stored a
    new one: the new token stays active, no record, and the next choice uses it."""
    fake.installation = None
    _token(migrated, owner.id)
    _confirm(owner)
    reader = _reader(migrated)
    assert reader.via == "owner_token"
    _replace_token(migrated, owner.id, "github_pat_new_one")
    fake.owner_token_status = 401  # the old token, revoked at the forge
    with pytest.raises(forge.ForgeUnavailableError):
        reader.branch(REPO, "main")
    assert _token_state(migrated, owner.id) == ("active", 0)
    again = _reader(migrated)
    assert (again.via, again.token) == ("owner_token", "github_pat_new_one")


def test_a_token_replaced_during_the_choice_is_not_marked(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """The choice read the token, the owner replaced it, then the forge refused the
    old one: the choice falls back and the new token stays active."""
    fake.installation = None
    _token(migrated, owner.id)
    _confirm(owner)
    send = fake.send

    def replaced_then_refused(fg: forge.Forge, path: str, query: Any = None) -> Any:
        if fg.token == OWNER_TOKEN:
            _replace_token(migrated, owner.id, "github_pat_new_one")
            raise forge.ForgeUnavailableError("refused", 401)
        return send(fg, path, query)

    fake.send = replaced_then_refused  # type: ignore[method-assign]
    assert _reader(migrated).via == "instance"
    assert _token_state(migrated, owner.id) == ("active", 0)


def test_a_refusal_after_a_transfer_marks_the_grant_it_was_read_with(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, fake: FakeForge
) -> None:
    """The project moved to another owner while a read with the former owner's token
    was under way: the refusal marks the former owner's token, never the new owner's."""
    fake.installation = None
    _token(migrated, owner.id)
    _confirm(owner)
    reader = _reader(migrated)
    assert reader.via == "owner_token"
    anna = flow.human(make_client, migrated, "anna")
    _token(migrated, anna.id)
    with migrated.begin() as conn:
        conn.execute(update(t.project).values(**namespace.owner_values(anna.id)))
    fake.owner_token_status = 401
    with pytest.raises(forge.ForgeUnavailableError):
        reader.branch(REPO, "main")
    assert _token_state(migrated, owner.id) == ("rejected", 1)
    assert _token_state(migrated, anna.id) == ("active", 0)


@pytest.mark.parametrize("state", ["suspended", "removed"])
def test_a_gone_installation_falls_back_with_its_reason(
    owner: flow.Human, migrated: Engine, fake: FakeForge, state: str
) -> None:
    _link(migrated, owner.id)
    _confirm(owner)
    fake.gone = state
    reader = _reader(migrated)
    with pytest.raises(forge.NotCoveredError) as raised:
        reader.branch(REPO, "main")
    assert raised.value.reason == f"installation_{state}"
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_link.c.status)).scalar_one() == state


def test_a_suspended_link_asks_for_a_new_mint_not_for_a_token_held_from_before(
    owner: flow.Human, migrated: Engine, fake: FakeForge, settings: Settings
) -> None:
    """Another replica found it suspended; a token held here must not turn it `active` again:
    only a mint that succeeds says the installation is back. Retried 10 minutes after the last
    check, not before (test_a_suspended_link_on_a_user_account_is_retried_every_10_minutes)."""
    assert settings.github_app is not None
    held = (settings.github_app.app_id, 7)
    _link(migrated, owner.id, status="suspended", checked=timedelta(minutes=10))
    _confirm(owner)
    github_app._tokens[held] = ("from before", time.time() + 3000)
    try:
        _reader(migrated).branch(REPO, "main")
        assert held not in github_app._tokens  # the fake mints without storing
    finally:
        github_app._tokens.clear()


def test_a_suspended_link_on_a_user_account_is_retried_every_10_minutes(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """§11.4: the hub retries a suspended installation at most every 10 minutes: within them no
    mint is made and the reason stays `installation_suspended`; once they passed a mint that
    succeeds sets it `active` again (A2509 2b)."""
    _link(migrated, owner.id, status="suspended", checked=timedelta(minutes=9, seconds=59))
    _confirm(owner)
    with pytest.raises(forge.NotCoveredError) as raised:
        _reader(migrated).branch(REPO, "main")
    assert raised.value.reason == "installation_suspended"
    assert fake.mints == 0
    with migrated.begin() as conn:
        conn.execute(update(t.forge_link).values(checked_at=clock.now() - timedelta(minutes=10)))
    assert _reader(migrated).via == "app"
    assert fake.mints == 1
    with migrated.connect() as conn:
        assert conn.execute(select(t.forge_link.c.status)).scalar_one() == "active"


def test_a_read_that_brings_a_suspended_link_back_tells_every_process(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read's mint that succeeds on a suspended link sets it `active` again, a status change
    as any other: a refused mint another hub process kept for the installation is dropped
    there too (the notice, which PostgreSQL sends at commit, in the transaction that writes
    the status; recorded here), so that process does not answer from it and set the link
    back to `suspended`."""
    assert settings.github_app is not None
    key = (settings.github_app.app_id, 7)
    notices: list[tuple[str, bool]] = []

    def announce(conn: Any, what: str) -> None:
        notices.append((what, events.in_transaction(conn)))

    monkeypatch.setattr(wakeups, "announce_forget", announce)
    _link(migrated, owner.id, status="suspended", checked=timedelta(minutes=10))
    _confirm(owner)
    notices.clear()
    assert _reader(migrated).via == "app"
    assert notices == [(f"refusal:{key[0]}:7", True)], "in the status write's transaction"
    # The other process: a refusal it kept from before, then the notice reaches it.
    github_app._refuse(key, github_app._generation(key), "suspended", 403)
    for what, _ in notices:
        wakeups.forgotten(what)
    assert key not in github_app._refused


def test_a_new_url_takes_the_grant_away_at_once(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _link(migrated, owner.id)
    _confirm(owner)
    assert _reader(migrated).via == "app"
    owner.patch(
        "/projects/maintainer/maity",
        {"repository": {"url": "https://github.com/maintainer-gh/other"}},
    )
    reader = _reader(migrated)
    assert reader.via == "instance" and reader.granted is None


# --- what the API says ------------------------------------------------------------------


def test_the_probe_names_the_reason_to_an_admin(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _link(migrated, owner.id)
    refused = owner.get("/projects/maintainer/maity/probe?branch=main")
    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == {"reason": "unconfirmed"}
    _confirm(owner)
    answer = owner.get("/projects/maintainer/maity/probe?branch=main")
    assert answer.status_code == 200, answer.text
    repository = owner.get("/projects/maintainer/maity").json()["repository"]
    assert (repository["probe_via"], repository["probe_configured"]) == ("app", True)


def _stored(engine: Engine) -> str | None:
    with engine.connect() as conn:
        stored: str | None = conn.execute(select(t.project.c.probe_via)).scalar_one()
        return stored


def _on_postgresql(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        pytest.skip("only PostgreSQL runs replicas")


def test_another_replica_shows_the_source_this_one_found(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    """The probe runs on one replica per interval (24489a9c): the others never choose."""
    _on_postgresql(migrated)
    _link(migrated, owner.id)
    _confirm(owner)
    _reader(migrated).branch(REPO, "main")
    assert _stored(migrated) == "app"
    forge_access._last_via.clear()  # what another replica knows
    assert owner.get("/projects/maintainer/maity").json()["repository"]["probe_via"] == "app"


def test_no_source_found_is_stored_and_differs_from_no_choice_yet(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _on_postgresql(migrated)
    assert forge_access.probe_via("p", URL, None, True) == "instance"  # no choice yet
    with pytest.raises(forge.NotCoveredError):
        _reader(migrated).branch(REPO, "main")
    assert _stored(migrated) == forge_access.NO_SOURCE
    assert forge_access.probe_via("p", URL, _stored(migrated), True) is None


def test_a_project_locked_by_the_request_that_reads_is_skipped_not_waited_for(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    _on_postgresql(migrated)
    project_id = _project_id(migrated)
    access = forge_access.ForgeAccess(migrated, None, None)
    with migrated.begin() as held:
        held.execute(select(t.project.c.id).with_for_update())
        writer = threading.Thread(target=access._note_via, args=(project_id, "app"), daemon=True)
        writer.start()
        writer.join(10)
        waited = writer.is_alive()
    writer.join(10)
    assert not waited
    assert _stored(migrated) is None
    access._note_via(project_id, "app")  # the next choice writes it
    assert _stored(migrated) == "app"


def test_every_other_database_writes_nothing_and_shows_what_it_knows(
    owner: flow.Human, migrated: Engine, fake: FakeForge
) -> None:
    if migrated.dialect.name == "postgresql":
        pytest.skip("PostgreSQL stores it")
    _link(migrated, owner.id)
    _confirm(owner)
    _reader(migrated).branch(REPO, "main")
    assert _stored(migrated) is None
    assert owner.get("/projects/maintainer/maity").json()["repository"]["probe_via"] == "app"


# --- the contract reads count from the choice of the source on (tsk-v8tv4jgzseq9) ---------

API_TEXT = "# API\n\n## 6 Cards\n\n### 6.2 Members\n\nWho.\n\n### 6.3 Roles\n\nWhat.\n"


@pytest.fixture
def contracts(fake: FakeForge, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeForge]:
    """The fake forge also answers the file the contract cards name, and no kept read of
    another test is there (the caller's limit is the module's, reset between tests)."""
    from maity_hub import contract_text

    contract_text.forget()
    answer = fake.send
    contents = f"/repos/{REPO}/contents/docs/api.md"

    def send(fg: forge.Forge, path: str, query: Any = None) -> Any:
        if path.startswith(contents):
            fake.sent.append((fg.token, path))
            data = API_TEXT.encode()
            return {
                "type": "file",
                "size": len(data),
                "encoding": "base64",
                "content": base64.b64encode(data).decode(),
            }
        return answer(fg, path, query)

    monkeypatch.setattr(fake, "send", send)
    yield fake
    contract_text.forget()


def _contract_card(owner: flow.Human, section: str) -> str:
    response = owner.post(
        "/projects/maintainer/maity/tasks",
        {"title": "A contract", "kind": "contract", "contract": {"section": section}},
    )
    assert response.status_code == 201, response.text
    card_id: str = response.json()["id"]
    return card_id


def _read(owner: flow.Human, card_id: str) -> Any:
    return owner.get(f"/projects/maintainer/maity/tasks/{card_id}/contract")


def _by_owner_token(owner: flow.Human, migrated: Engine, fake: FakeForge) -> None:
    fake.installation = None
    _token(migrated, owner.id)
    _confirm(owner)
    fake.private = False  # the repository reads with the owner's token and the operator's alike


def test_choices_the_forge_does_not_answer_count_against_the_caller(
    owner: flow.Human, migrated: Engine, contracts: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unanswered choice is kept for nothing and asks the forge again at every read: each
    read is counted from that first question, so the caller's limit holds before any card
    text is read, and a caller over it makes no further call to the forge."""
    from maity_hub import contract_text

    _by_owner_token(owner, migrated, contracts)
    contracts.owner_token_status = 503
    monkeypatch.setattr(contract_text.BY_CALLER, "limit", 2)
    card = _contract_card(owner, "6.2")
    first, second = _read(owner, card), _read(owner, card)
    assert first.status_code == second.status_code == 409, (first.text, second.text)
    asked = len(contracts.sent)
    assert asked == 2  # each choice asked the forge once, with the owner's token
    limited = _read(owner, card)
    assert limited.status_code == 429, limited.text
    assert limited.json()["error"]["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1
    assert len(contracts.sent) == asked, "a caller over its limit asks the forge nothing"
    whole = owner.get("/projects/maintainer/maity/contract")
    assert whole.status_code == 429 and len(contracts.sent) == asked


def test_a_caller_over_its_limit_makes_no_outbound_call_to_choose_a_source(
    owner: flow.Human, migrated: Engine, contracts: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_hub import contract_text

    _by_owner_token(owner, migrated, contracts)
    monkeypatch.setattr(contract_text.BY_CALLER, "limit", 1)
    assert contract_text.BY_CALLER.hit(owner.id) == 0  # the caller's one read is spent
    sent = len(contracts.sent)
    refused = _read(owner, _contract_card(owner, "6.2"))
    assert refused.status_code == 429, refused.text
    assert len(contracts.sent) == sent, "no installation, no token read, no branch, no file"


def test_a_read_with_a_remote_choice_and_a_remote_read_is_charged_once(
    owner: flow.Human, migrated: Engine, contracts: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_hub import contract_text

    _by_owner_token(owner, migrated, contracts)
    monkeypatch.setattr(contract_text.BY_CALLER, "limit", 2)
    cards = [_contract_card(owner, s) for s in ("6.2", "6.3", "6")]
    first = _read(owner, cards[0])  # the choice, the head and the text: all asked of the forge
    assert first.status_code == 200, first.text
    paths = [path for _, path in contracts.sent]
    assert f"/repos/{REPO}" in paths and any("/branches/" in p for p in paths)
    assert any("/contents/" in p for p in paths)
    assert _read(owner, cards[1]).status_code == 200  # the second unit: a text of its own
    assert _read(owner, cards[2]).status_code == 429  # the third read has none left


def test_fully_local_reads_are_not_charged(
    owner: flow.Human, migrated: Engine, contracts: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maity_hub import contract_text

    _by_owner_token(owner, migrated, contracts)
    monkeypatch.setattr(contract_text.BY_CALLER, "limit", 1)
    card = _contract_card(owner, "6.2")
    assert _read(owner, card).status_code == 200  # the one unit
    sent = len(contracts.sent)
    for _ in range(5):  # a kept choice, a kept head and a kept text
        assert _read(owner, card).status_code == 200
    assert len(contracts.sent) == sent
    assert owner.get("/projects/maintainer/maity/contract").status_code == 429  # a cold read


# --- the App's own budget is spent (§11.4, `forge.request`) ------------------------------------
#
# A choice that is not kept looks the installation up with the App's JWT, which has a budget of
# its own (`GitHubApp.source`). While that is spent the lookup raises a rate-limited
# `ForgeUnavailableError`; the installation this process found for the repository last stands in
# for it. The transport side, a held JWT budget holding no probe read of a bound reader, is
# `test_forge_transport.py::test_a_spent_jwt_budget_holds_no_probe_read`.


def _spent_lookup(fake: FakeForge, monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """`installation_of` answers as `fake` says until `state["spent"]`, then raises as the
    transport does for a source whose budget is spent."""
    state = {"spent": False}

    def installation_of(_app: Any, repo: str) -> int | None:
        if state["spent"]:
            raise forge.ForgeUnavailableError("spent", rate_limited=True)
        return fake.installation

    monkeypatch.setattr(github_app.GitHubApp, "installation_of", installation_of)
    return state


def _access(engine: Engine) -> forge_access.ForgeAccess:
    return forge_access.ForgeAccess(engine, APP, KEY, OWN)


def _cold(access: forge_access.ForgeAccess, engine: Engine) -> forge.Forge:
    """The reader of a project whose choice is not kept."""
    access._chosen.clear()
    return forge.Forge(OPERATOR, access=access).for_project(_project_id(engine))


def test_a_spent_app_budget_does_not_stop_a_known_installation(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"  # found, and remembered
    state["spent"] = True
    reader = _cold(access, migrated)  # a cold choice, the lookup refused
    assert (reader.granted, reader.via) == ("app", "app")
    assert reader.branch(REPO, "main")["found"] is True
    assert fake.sent[-1] == ("ghs_installation_7", f"/repos/{REPO}/branches/main")


def test_a_spent_app_budget_with_no_installation_known_reads_without_a_token(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit: a process that never found the installation cannot name it while the App's
    budget is spent. The choice is not kept; no token of the owner's or the operator's is
    tried in its place, and the next read chooses again."""
    state = _spent_lookup(fake, monkeypatch)
    state["spent"] = True
    _link(migrated, owner.id)
    _token(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    reader = _cold(access, migrated)
    assert (reader.token, reader.granted) == (None, None)
    assert access._chosen == {}
    state["spent"] = False
    assert _cold(access, migrated).via == "app"


def test_a_known_installation_stands_in_for_an_hour_at_most(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"
    state["spent"] = True
    when, found = access._installations[REPO]
    access._installations[REPO] = (when - forge_access.INSTALLATION_KEPT - 1, found)
    assert _cold(access, migrated).token is None


def test_a_stand_in_installation_is_checked_like_a_fresh_one(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link must name it, and its status counts: grant validation is the same."""
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"
    state["spent"] = True
    with migrated.begin() as conn:  # the link is for another installation now
        conn.execute(update(t.forge_link).values(installation_id=8))
    reader = _cold(access, migrated)
    assert reader.granted is None and reader.via == "instance"
    with migrated.begin() as conn:  # and removed
        conn.execute(update(t.forge_link).values(installation_id=7, status="removed"))
    reader = _cold(access, migrated)
    assert reader.granted is None
    assert reader.owner_reason == "installation_removed"


def test_a_lookup_that_found_no_installation_forgets_the_known_one(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"
    fake.installation = None  # the repository left the installation
    assert _cold(access, migrated).granted is None
    assert REPO not in access._installations
    state["spent"] = True
    assert _cold(access, migrated).token is None


def test_only_a_spent_budget_lets_a_known_installation_stand_in(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A forge that did not answer for any other reason is no budget: the old behaviour."""
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"

    def down(_app: Any, repo: str) -> int | None:
        raise forge.ForgeUnavailableError("the forge answered 502", 502)

    monkeypatch.setattr(github_app.GitHubApp, "installation_of", down)
    assert state["spent"] is False
    assert _cold(access, migrated).token is None


def _org_link(engine: Engine, human_id: str, *, checked: timedelta, ok: timedelta) -> str:
    """A link on the forge organisation `acme`, last checked `checked` ago, its last
    successful owner check `ok` ago."""
    now = clock.now()
    link_id = f"fgl-{human_id[-6:]}org"
    with engine.begin() as conn:
        conn.execute(
            insert(t.forge_link).values(
                id=link_id,
                human_id=human_id,
                forge="github",
                installation_id=7,
                account_id=9,
                account_login="acme",
                account_type="Organization",
                repository_selection="all",
                status="active",
                linked_at=now - max(checked, ok),
                checked_at=now - checked,
                forge_user_id=42,
                owner_ok_at=now - ok,
            )
        )
    return link_id


def _checked_at(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.forge_link.c.checked_at)).scalar_one()


def _hold_app_budget() -> None:
    forge._budgets[APP.source] = forge._Budget(until=time.time() + 600)


@pytest.fixture
def refreshed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The owner checks that are due and run (`forge_links.refresh`); each finds the link
    removed. One that is not due is the real one."""
    ran: list[str] = []
    real = forge_links.refresh

    def refresh(engine: Engine, app: Any, link: Any) -> Any:
        if not forge_links.due(link):
            return real(engine, app, link)
        ran.append(link.id)
        return None

    monkeypatch.setattr(forge_links, "refresh", refresh)
    return ran


def test_a_due_owner_check_is_not_claimed_while_the_app_budget_is_spent(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    refreshed: list[str],
) -> None:
    """The check starts with the App's own calls, which a spent budget refuses: claiming it
    would burn the cadence of every replica for a check that cannot be made, and its "no
    answer" must not send the choice on to the owner's token."""
    _org_link(migrated, owner.id, checked=timedelta(minutes=30), ok=timedelta(minutes=30))
    _token(migrated, owner.id)
    _confirm(owner)
    before = _checked_at(migrated)
    _hold_app_budget()  # the lookup was answered meanwhile: the budget turned spent after it
    access = _access(migrated)
    reader = _cold(access, migrated)
    assert (reader.token, reader.granted) == (None, None)
    assert reader.owner_reason == errors.ORG_UNANSWERED
    assert refreshed == [] and _checked_at(migrated) == before, "nothing was claimed"
    assert OWNER_TOKEN not in [token for token, _ in fake.sent], "no other grant was tried"
    assert access._chosen == {}, "kept for nothing"
    forge._budgets.clear()  # the budget is back: the check is made, once
    _cold(access, migrated)
    assert refreshed == [f"fgl-{owner.id[-6:]}org"]


def test_a_stand_in_installation_does_not_burn_the_cadence_of_a_due_owner_check(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
    refreshed: list[str],
) -> None:
    state = _spent_lookup(fake, monkeypatch)
    link_id = _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=1))
    _token(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    assert _cold(access, migrated).via == "app"  # found and remembered; the link serves
    with migrated.begin() as conn:  # ten minutes later its check is due
        conn.execute(
            update(t.forge_link).values(
                checked_at=clock.now() - timedelta(minutes=30),
                owner_ok_at=clock.now() - timedelta(minutes=30),
            )
        )
    before = _checked_at(migrated)
    state["spent"] = True
    _hold_app_budget()
    reader = _cold(access, migrated)  # the installation stands in; the check cannot be made
    assert (reader.token, reader.granted) == (None, None)
    assert reader.owner_reason == errors.ORG_UNANSWERED
    assert refreshed == [] and _checked_at(migrated) == before
    assert OWNER_TOKEN not in [token for token, _ in fake.sent]
    state["spent"] = False
    forge._budgets.clear()
    _cold(access, migrated)
    assert refreshed == [link_id], "made when the budget is back"


def test_a_fresh_owner_check_serves_while_the_app_budget_is_spent(
    owner: flow.Human, migrated: Engine, fake: FakeForge, refreshed: list[str]
) -> None:
    """Nothing is due: no check is made, so the spent budget is no reason to refuse it."""
    _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=1))
    _confirm(owner)
    _hold_app_budget()
    reader = _cold(_access(migrated), migrated)
    assert (reader.granted, reader.via) == ("app", "app")
    assert refreshed == []


def test_a_stand_in_deadline_is_kept_by_the_reader_cache(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a stand-in installation chose is kept, and what it read answered, no longer than
    it stands in: a personal link, which has no deadline of its own, included."""
    state = _spent_lookup(fake, monkeypatch)
    _link(migrated, owner.id)
    _confirm(owner)
    access = _access(migrated)
    project_id = _project_id(migrated)
    base = forge.Forge(OPERATOR, access=access)
    fresh = access.reader(project_id, base)
    assert fresh.via == "app" and fresh.serves_until is None
    assert access._chosen[project_id][3] is None, "a fresh answer has no deadline but the cache's"
    access._chosen.clear()
    state["spent"] = True
    when, found = access._installations[REPO]
    access._installations[REPO] = (when - (forge_access.INSTALLATION_KEPT - 30), found)
    standing = access.reader(project_id, base)
    assert standing.via == "app"
    deadline = access._chosen[project_id][3]
    assert deadline is not None and standing.serves_until == deadline
    assert 25 <= (deadline - clock.now()).total_seconds() <= 35
    assert access.reader(project_id, base) is standing  # kept while it stands in
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real() + timedelta(seconds=40))
    access._installations[REPO] = (when - forge_access.INSTALLATION_KEPT - 1, found)  # and aged
    after = access.reader(project_id, base)
    assert after is not standing and after.token is None, "not served from the cache past it"


def test_a_stand_in_deadline_bounds_an_organisation_links_deadline_too(
    owner: flow.Human, migrated: Engine, fake: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _spent_lookup(fake, monkeypatch)
    _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=1))
    _confirm(owner)
    access = _access(migrated)
    project_id = _project_id(migrated)
    base = forge.Forge(OPERATOR, access=access)
    own = access.reader(project_id, base).serves_until
    assert own is not None  # its owner check's: 10 minutes from the last success
    access._chosen.clear()
    state["spent"] = True
    when, found = access._installations[REPO]
    access._installations[REPO] = (when - (forge_access.INSTALLATION_KEPT - 30), found)
    reader = access.reader(project_id, base)
    assert reader.serves_until is not None and reader.serves_until < own
    assert 25 <= (reader.serves_until - clock.now()).total_seconds() <= 35


@pytest.mark.parametrize("link", ["personal", "organisation"])
def test_a_fresh_read_that_crosses_the_stand_in_deadline_is_not_answered(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
    link: str,
) -> None:
    """What a stand-in installation chose is answered no longer than it stands in: a read that
    starts before the deadline and ends after it is answered to its own call as unavailable,
    with none of what it read, and kept for no other (a personal link has no callback to ask
    whether it serves still, an organisation's does and says yes)."""
    state = _spent_lookup(fake, monkeypatch)
    if link == "personal":
        _link(migrated, owner.id)
    else:
        _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=1))
    _confirm(owner)
    access = _access(migrated)
    project_id = _project_id(migrated)
    base = forge.Forge(OPERATOR, access=access)
    access.reader(project_id, base)  # the installation is found
    access._chosen.clear()
    state["spent"] = True
    when, found = access._installations[REPO]
    access._installations[REPO] = (when - (forge_access.INSTALLATION_KEPT - 30), found)
    reader = access.reader(project_id, base)
    assert reader.serves_until is not None
    assert (reader.still_serves is None) == (link == "personal")
    assert reader.still_serves is None or reader.still_serves()
    summary = {
        "status": dict.fromkeys((*ktw.STATUSES, "other"), 0),
        "findings": {"errors": 0, "warnings": 0},
        "entries": 0,
        "attention": 0,
    }
    offset = [timedelta(0)]
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real() + offset[0])
    reads: list[int] = []

    def walk(_reader: forge.Forge, repository: str, deadline: float | None = None) -> Any:
        reads.append(1)
        if len(reads) == 1:
            offset[0] = timedelta(seconds=40)  # the stand-in ends while this read is made
        member = ktw.Member(path=".", name="secret-plan", id="sid", read=ktw.Read(summary, [], 0))
        return ktw.Family([member], False)

    monkeypatch.setattr(ktw, "walk", walk)
    cache = ktw.Cache(bind=False)
    entry, fresh = cache.get(reader, project_id, URL, 0)
    assert fresh and not entry.keep and entry.snapshot is not None
    assert entry.snapshot.members == [] and entry.snapshot.error is not None
    assert entry.snapshot.error["reason"] == "forge_unavailable"
    assert cache.cached(project_id) is None and cache.last_good == {}
    offset[0] = timedelta(0)  # a read that ends before the deadline is answered and kept
    entry, fresh = cache.get(reader, project_id, URL, 0)
    assert fresh and entry.keep and [m.name for m in entry.snapshot.members] == ["secret-plan"]  # type: ignore[union-attr]
    assert cache.cached(project_id) is not None and len(reads) == 2


@pytest.mark.parametrize("link", ["personal", "organisation"])
def test_a_fresh_read_that_crosses_the_stand_in_deadline_is_forge_unavailable_on_the_views(
    owner: flow.Human,
    migrated: Engine,
    fake: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
    link: str,
) -> None:
    """The §11.5 views (`ktw_reads._member`, the export and the bodies) answer such a read as
    the Why does, `ktw_unavailable` with `forge_unavailable` (503), to every reader: no reason
    of an organisation's link, which the route would answer by reader as 409
    `probe_not_configured`, and none at all for a link on a user account."""
    state = _spent_lookup(fake, monkeypatch)
    if link == "personal":
        _link(migrated, owner.id)
    else:
        _org_link(migrated, owner.id, checked=timedelta(minutes=1), ok=timedelta(minutes=1))
    _confirm(owner)
    access = _access(migrated)
    project_id = _project_id(migrated)
    base = forge.Forge(OPERATOR, access=access)
    access.reader(project_id, base)  # the installation is found
    access._chosen.clear()
    state["spent"] = True
    when, found = access._installations[REPO]
    access._installations[REPO] = (when - (forge_access.INSTALLATION_KEPT - 30), found)
    reader = access.reader(project_id, base)
    assert reader.serves_until is not None
    summary = {
        "status": dict.fromkeys((*ktw.STATUSES, "other"), 0),
        "findings": {"errors": 0, "warnings": 0},
        "entries": 0,
        "attention": 0,
    }
    offset = [timedelta(0)]
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real() + offset[0])

    def walk(_reader: forge.Forge, repository: str, deadline: float | None = None) -> Any:
        offset[0] = timedelta(seconds=40)  # the stand-in ends while this read is made
        member = ktw.Member(path=".", name="secret-plan", id="sid", read=ktw.Read(summary, [], 0))
        return ktw.Family([member], False)

    monkeypatch.setattr(ktw, "walk", walk)
    cache = ktw.Cache(bind=False)
    entry, fresh = cache.get(reader, project_id, URL, 0)
    assert fresh and entry.snapshot is not None
    offset[0] = timedelta(0)
    with pytest.raises(errors.ApiError) as refused:
        ktw_reads._member(reader, reader, project_id, URL, None, ".", 0, ktw.Cache(bind=False))
    assert (refused.value.status, refused.value.code) == (503, "ktw_unavailable")
    assert refused.value.details == {"reason": "forge_unavailable"}
