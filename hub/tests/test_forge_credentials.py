"""docs/api.md §11.8: a human's forge write credentials, the store (`/me/forge/credentials`).

GitHub's check runs through the forge's one transport against a fake opener (`forge_fakes`),
so every test sees what was sent where; GitLab's check is the real reader against a fake
GitLab server (`test_gitlab_client.FakeGitLab`) or, on the routes, a stand-in for it."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import clock, forge, forge_credentials, gitlab, ids, secretbox
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.routes import me
from tests import flow
from tests.conftest import ClientFactory
from tests.forge_fakes import FakeOpener, WithHeaders, install
from tests.list_rows import flat_rows, rows_under, same_for_3_and_30
from tests.test_gitlab_client import FakeGitLab, answer
from tests.test_two_factor import Clock, code_now, enrol
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

KEY = b"w" * 32  # the instance's MAITY_SECRET_KEY
FINE = "github_pat_11AAAA_write_credential_never_printed"
CLASSIC = "ghp_classic_write_credential_never_printed"
LAB_TOKEN = "glpat-write-credential-never-printed"
LAB = "gitlab.example.org"
HOSTS = (("gitea.example.org", "gitea"), (LAB, "gitlab"))
USER = {"id": 7, "login": "coder-bot"}
EXPIRY = {"github-authentication-token-expiration": "2027-03-01 00:00:00 UTC"}
PATH = "/me/forge/credentials"


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """An instance key, and a GitLab and a Gitea host on the operator's list; without the key
    for a test that asks for `no_key`."""
    key = None if "no_key" in request.fixturenames else KEY
    return replace(settings, secret_key=key, forge_hosts=HOSTS)


@pytest.fixture
def human(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


@pytest.fixture
def no_key() -> None:
    """The instance has no MAITY_SECRET_KEY."""


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeOpener:
    """GitHub's `GET /user`: the fine-grained token's answer, with its expiry."""
    fake = install(monkeypatch)
    fake.answers["/user"] = WithHeaders(USER, EXPIRY)
    return fake


def body(**changes: Any) -> dict[str, Any]:
    return {"name": "coder bot", "forge": "github", "host": "github.com", "token": FINE, **changes}


def create(who: flow.Human, **changes: Any) -> Any:
    return who.post(PATH, body(**changes))


def put_token(who: flow.Human, credential_id: str, token: str) -> Any:
    return who.client.put(
        f"/api/v1{PATH}/{credential_id}/token",
        json={"token": token},
        headers={"X-CSRF-Token": who.csrf},
    )


def rows(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.forge_credential)).all())


def records(engine: Engine, human_id: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        found = conn.execute(
            select(t.account_record.c.data)
            .where(
                t.account_record.c.human_id == human_id,
                t.account_record.c.type == "forge_access_changed",
            )
            .order_by(t.account_record.c.n)
        ).scalars()
        return [dict(data) for data in found]


def titles(who: flow.Human) -> list[str]:
    items = who.get("/me/notifications").json()["items"]
    return sorted(i["title"] for i in items if i["kind"] == "security")


def sent_tokens(fake: FakeOpener) -> list[str]:
    return [str(r.get_header("Authorization")) for r in fake.requests]


# --- the check with GitHub, and the stored credential ----------------------------------------


def test_a_github_token_is_checked_sealed_and_shown_without_it(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    made = create(human, memo="fine-grained\nrenew in March")
    assert made.status_code == 201, made.text
    shown = made.json()
    assert shown["id"].startswith("fcr-") and ids.has_shape("forge_credential", shown["id"])
    assert {
        k: v for k, v in shown.items() if k not in ("id", "checked_at", "set_at", "created_at")
    } == {
        "name": "coder bot",
        "memo": "fine-grained\nrenew in March",
        "forge": "github",
        "host": "github.com",
        "kind": "token",
        "token_type": "github_fine_grained",
        "login": "coder-bot",
        "scopes": None,
        "expires_at": "2027-03-01T00:00:00Z",
        "repositories": None,
        "status": "active",
        "warnings": [],
        "assignments": [],
        "defaults": [],
    }
    # The check: `GET /user` on GitHub's API host, with the token alone.
    assert [r.full_url for r in github.requests] == [f"https://{forge.API_HOST}/user"]
    assert sent_tokens(github) == [f"Bearer {FINE}"]
    [row] = rows(migrated)
    assert FINE.encode() not in row.token_sealed and len(row.generation) == 32
    opened = secretbox.open_sealed(KEY, forge_credentials.field(row.id), row.token_sealed)
    assert opened == FINE.encode()
    listed = human.get(PATH)
    assert listed.json() == {"credentials": [shown]}
    assert human.get(f"{PATH}/{shown['id']}").json() == shown
    assert FINE not in made.text + listed.text


def test_a_classic_token_is_taken_with_its_scopes_and_a_warning(
    human: flow.Human, github: FakeOpener
) -> None:
    """The hub refuses no type the forge accepts (§11.8): a classic token reaches every
    repository its account may write, which the owner is told."""
    github.answers["/user"] = WithHeaders(USER, {"X-OAuth-Scopes": "repo, workflow"})
    shown = create(human, token=CLASSIC).json()
    assert (shown["token_type"], shown["scopes"], shown["expires_at"]) == (
        "github_classic",
        ["repo", "workflow"],
        None,
    )
    assert shown["warnings"] == ["all_repositories"]


def test_an_expiry_with_an_offset_is_read_in_utc_and_a_past_one_is_expired(
    human: flow.Human, github: FakeOpener
) -> None:
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2027-03-01 02:00:00 +0200"}
    )
    assert create(human).json()["expires_at"] == "2027-03-01T00:00:00Z"
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2020-01-01 00:00:00 UTC"}
    )
    assert create(human, name="old").json()["status"] == "expired"


@pytest.mark.parametrize(
    ("answered", "status", "code"),
    [
        (401, 400, "invalid"),
        (403, 400, "invalid"),
        (500, 503, "forge_unavailable"),
        ((403, {"X-RateLimit-Remaining": "0"}), 503, "forge_unavailable"),
        (WithHeaders([], {}), 503, "forge_unavailable"),
        (WithHeaders(USER, {"github-authentication-token-expiration": "soon"}), 503, None),
    ],
    ids=["401", "403", "500", "rate limited", "no user", "an expiry of no shape"],
)
def test_a_refused_or_unanswered_check_stores_nothing(
    human: flow.Human,
    migrated: Engine,
    github: FakeOpener,
    answered: Any,
    status: int,
    code: str | None,
) -> None:
    github.answers["/user"] = answered
    refused = create(human)
    assert refused.status_code == status, refused.text
    assert refused.json()["error"]["code"] == (code or "forge_unavailable")
    if status == 400:
        assert refused.json()["error"]["details"] == {"fields": {"token": "rejected"}}
    assert FINE not in refused.text
    assert rows(migrated) == [] and records(migrated, human.id) == []


INVISIBLE = chr(0x200B)  # zero width space: a format character, never plain text


@pytest.mark.parametrize(
    ("changes", "fields"),
    [
        ({"name": ""}, {"name": "length"}),
        ({"name": "x" * 81}, {"name": "length"}),
        ({"name": f"coder{INVISIBLE}bot"}, {"name": "control_character"}),
        ({"name": "line\nbreak"}, {"name": "control_character"}),
        ({"memo": "a\ttab"}, {"memo": "control_character"}),
        ({"memo": "m" * 2001}, {"memo": "length"}),
        ({"forge": "gitea"}, {"forge": "unknown_forge"}),
        ({"host": "gitlab.example.org"}, {"host": "forge_mismatch"}),
        ({"host": "example.org"}, {"host": "host_not_listed"}),
        ({"forge": "gitlab", "host": "github.com"}, {"host": "forge_mismatch"}),
        ({"forge": "gitlab", "host": "gitea.example.org"}, {"host": "forge_mismatch"}),
        ({"forge": "gitlab", "host": "gitlab.com"}, {"host": "host_not_listed"}),
        ({"repositories": []}, {"repositories": "empty"}),
        (
            {"repositories": [f"https://github.com/acme/r{i}" for i in range(51)]},
            {"repositories": "too_many"},
        ),
        ({"repositories": ["git@github.com:acme/widget.git"]}, None),
        (
            {"repositories": ["https://github.com/acme/a", "https://gitlab.com/acme/b"]},
            {"repositories.1": "other_host"},
        ),
        ({"token": "github_pat_with space"}, {"token": "malformed"}),
        ({"token": f"github_pat_{chr(0xE9)}"}, {"token": "malformed"}),
    ],
)
def test_what_does_not_validate_never_reaches_the_forge(
    human: flow.Human,
    migrated: Engine,
    github: FakeOpener,
    changes: dict[str, Any],
    fields: dict[str, str] | None,
) -> None:
    refused = create(human, **changes)
    assert refused.status_code == 400, refused.text
    if fields is not None:
        assert refused.json()["error"]["details"]["fields"] == fields
    assert github.requests == [] and rows(migrated) == []


def test_repositories_are_stored_as_creation_stores_a_url_once_each(
    human: flow.Human, github: FakeOpener
) -> None:
    sent = [
        "HTTPS://GitHub.com/Acme/Widget.git",
        "https://github.com/Acme/Widget/",
        "https://github.com/acme/other",
    ]
    shown = create(human, repositories=sent).json()
    assert shown["repositories"] == [
        "https://github.com/Acme/Widget",
        "https://github.com/acme/other",
    ]


def test_a_name_is_unique_after_case_folding_and_checked_before_the_forge(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    assert create(human).status_code == 201
    taken = create(human, name="CODER BOT")
    assert taken.status_code == 400
    assert taken.json()["error"]["details"]["fields"] == {"name": "taken"}
    assert len(github.requests) == 1  # the first one's check only


def test_fifty_credentials_and_no_more(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    now = clock.now()
    with migrated.begin() as conn:
        for number in range(forge_credentials.LIVE_MAX):
            conn.execute(
                insert(t.forge_credential).values(
                    id=ids.new_id("forge_credential"), human_id=human.id, name=f"c{number}",
                    forge="github", host="github.com", kind="token", token_type="unknown",
                    login="x", status="active", token_sealed=b"s", generation="a" * 32,
                    checked_at=now, set_at=now, created_at=now,
                )
            )  # fmt: skip
    refused = create(human)
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"credentials": "too_many"}
    assert github.requests == []


@flat_rows("/me/forge/credentials")
def test_the_credentials_cost_the_same_for_3_and_for_30(
    human: flow.Human, migrated: Engine
) -> None:
    """The list sits under `credentials`; 30 rows stay inside the limit of 50 (§1.7)."""
    count = [0]

    def grow(n: int) -> None:
        now = clock.now()
        with migrated.begin() as conn:
            for _ in range(n):
                count[0] += 1
                conn.execute(
                    insert(t.forge_credential).values(
                        id=ids.new_id("forge_credential"), human_id=human.id,
                        name=f"c{count[0]}", forge="github", host="github.com", kind="token",
                        token_type="unknown", login="x", status="active", token_sealed=b"s",
                        generation="a" * 32, checked_at=now, set_at=now, created_at=now,
                    )
                )  # fmt: skip

    same_for_3_and_30(migrated, PATH, lambda: human.get(PATH), grow, rows=rows_under("credentials"))


def test_without_the_secret_key_nothing_is_checked_or_stored(
    human: flow.Human, migrated: Engine, github: FakeOpener, no_key: None
) -> None:
    refused = create(human)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "secret_key_missing")
    assert github.requests == [] and rows(migrated) == []


def test_an_agent_reads_and_writes_none(
    human: flow.Human, make_client: ClientFactory, github: FakeOpener
) -> None:
    """The agent's own reads included (§11.8): what it learns is its resolved identity."""
    credential_id = create(human).json()["id"]
    flow.project(human, "maity")
    agent = flow.agent(make_client, human)
    for answered in (
        agent.get(PATH),
        agent.get(f"{PATH}/{credential_id}"),
        agent.post(PATH, body()),
        agent.patch(f"{PATH}/{credential_id}", {"name": "mine"}),
        agent.delete(f"{PATH}/{credential_id}"),
    ):
        assert answered.status_code == 403, answered.text
        assert answered.json()["error"]["details"]["reason"] == "humans_only"
    assert len(github.requests) == 1


def test_another_humans_credential_is_not_found_and_not_deleted(
    human: flow.Human, make_client: ClientFactory, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = create(human).json()["id"]
    other = flow.human(make_client, migrated, "other")
    assert other.get(PATH).json() == {"credentials": []}
    assert other.get(f"{PATH}/{credential_id}").status_code == 404
    assert other.patch(f"{PATH}/{credential_id}", {"name": "mine"}).status_code == 404
    assert put_token(other, credential_id, FINE).status_code == 404
    assert other.delete(f"{PATH}/{credential_id}").status_code == 204
    assert [row.id for row in rows(migrated)] == [credential_id]
    assert len(github.requests) == 1  # nothing was checked for the other human


# --- changing, replacing and deleting ----------------------------------------------------------


def test_a_rename_and_a_memo_write_no_record_and_repositories_do(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = create(human).json()["id"]
    one = f"{PATH}/{credential_id}"
    renamed = human.patch(one, {"name": "Coder Bot", "memo": None})
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["memo"]) == ("Coder Bot", None)
    narrowed = human.patch(one, {"repositories": ["https://github.com/acme/widget"]})
    assert narrowed.json()["repositories"] == ["https://github.com/acme/widget"]
    unchanged = human.patch(one, {"repositories": ["https://github.com/acme/widget.git"]})
    assert unchanged.status_code == 200
    widened = human.patch(one, {"repositories": None})
    assert widened.json()["repositories"] is None
    assert [(r["change"], r.get("repositories", "-")) for r in records(migrated, human.id)] == [
        ("credential_created", "-"),
        ("repositories_changed", ["https://github.com/acme/widget"]),
        ("repositories_changed", None),
    ]


def test_a_name_change_to_a_taken_name_is_refused(human: flow.Human, github: FakeOpener) -> None:
    first = create(human).json()["id"]
    create(human, name="second")
    refused = human.patch(f"{PATH}/{first}", {"name": "SECOND"})
    assert refused.json()["error"]["details"]["fields"] == {"name": "taken"}
    assert human.patch(f"{PATH}/{first}", {"name": "CODER BOT"}).status_code == 200
    assert human.patch(f"{PATH}/{first}", {"name": None}).status_code == 400


def test_a_replaced_token_is_checked_on_the_credentials_forge_and_warns_of_a_new_login(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = create(human).json()["id"]
    [before] = rows(migrated)
    github.answers["/user"] = WithHeaders({"id": 8, "login": "other-bot"}, {})
    replaced = put_token(human, credential_id, CLASSIC)
    assert replaced.status_code == 200, replaced.text
    shown = replaced.json()
    assert (shown["login"], shown["token_type"], shown["expires_at"]) == (
        "other-bot",
        "github_classic",
        None,
    )
    assert shown["warnings"] == ["all_repositories", "login_changed"]
    assert sent_tokens(github)[-1] == f"Bearer {CLASSIC}"
    [after] = rows(migrated)
    assert after.generation != before.generation and after.set_at >= before.set_at
    opened = secretbox.open_sealed(KEY, forge_credentials.field(credential_id), after.token_sealed)
    assert opened == CLASSIC.encode()
    # The login only on that answer: a read names no warning of it.
    assert human.get(f"{PATH}/{credential_id}").json()["warnings"] == ["all_repositories"]
    github.answers["/user"] = 401
    refused = put_token(human, credential_id, FINE)
    assert refused.json()["error"]["details"] == {"fields": {"token": "rejected"}}
    [kept] = rows(migrated)
    assert kept.token_sealed == after.token_sealed
    assert [r["change"] for r in records(migrated, human.id)] == [
        "credential_created",
        "token_replaced",
    ]


def test_a_deleted_credential_goes_with_its_token_and_deletes_again_as_204(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = create(human).json()["id"]
    assert human.delete(f"{PATH}/{credential_id}").status_code == 204
    assert rows(migrated) == []
    assert human.delete(f"{PATH}/{credential_id}").status_code == 204
    assert human.get(f"{PATH}/{credential_id}").status_code == 404
    assert put_token(human, credential_id, FINE).status_code == 404
    deleted = records(migrated, human.id)[-1]
    assert deleted == {
        "forge": "github",
        "source": "write_credential",
        "change": "credential_deleted",
        "credential": {"id": credential_id, "name": "coder bot"},
        "login": "coder-bot",
    }
    assert len(records(migrated, human.id)) == 2


# --- the step-up (§2.8.4) ----------------------------------------------------------------------


def test_every_write_that_can_change_an_agents_credential_needs_a_recent_factor(
    human: flow.Human, migrated: Engine, github: FakeOpener, moment: Clock
) -> None:
    """Creating, replacing the token, a change of repositories (narrowing included) and
    deleting; a rename, a memo and repositories sent unchanged do not. A stale factor is
    refused before a token reaches the forge."""
    secret, _ = enrol(human, moment)
    credential_id = create(human).json()["id"]
    one = f"{PATH}/{credential_id}"
    moment.move(minutes=11)
    checks = len(github.requests)
    for refused in (
        create(human, name="second"),
        put_token(human, credential_id, FINE),
        human.patch(one, {"repositories": ["https://github.com/acme/widget"]}),
        human.delete(one),
    ):
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["reason"] == "step_up_required"
    assert len(github.requests) == checks
    assert len(rows(migrated)) == 1 and rows(migrated)[0].repositories is None
    free = human.patch(one, {"name": "renamed", "memo": "note", "repositories": None})
    assert free.status_code == 200, free.text
    assert human.post("/auth/second-factor/verify", {"code": code_now(secret, moment.at)})
    assert human.patch(one, {"repositories": ["https://github.com/acme/widget"]}).status_code == 200
    assert put_token(human, credential_id, FINE).status_code == 200
    assert human.delete(one).status_code == 204


# --- the records and the notifications (§18.1) ---------------------------------------------------


def test_each_change_is_a_security_item_named_by_the_credential(
    human: flow.Human, migrated: Engine, github: FakeOpener
) -> None:
    credential_id = create(human).json()["id"]
    one = f"{PATH}/{credential_id}"
    human.patch(one, {"repositories": ["https://github.com/acme/widget"]})
    put_token(human, credential_id, FINE)
    human.delete(one)
    assert titles(human) == sorted(
        [
            "Forge write credential added: coder bot (coder-bot)",
            "Forge write credential's repositories changed: coder bot (coder-bot)",
            "Forge write credential replaced: coder bot (coder-bot)",
            "Forge write credential deleted: coder bot (coder-bot)",
        ]
    )
    everything = json.dumps(records(migrated, human.id))
    assert FINE not in everything and "credential_created" in everything


# --- GitLab ------------------------------------------------------------------------------------


def lab_read(**changes: Any) -> gitlab.CredentialRead:
    found = {
        "scopes": ("api", "write_repository"),
        "expires_at": date(2027, 6, 30),
        "active": True,
        "kind": "project",
        "login": "project_4711_bot_0123abcd",
        **changes,
    }
    return gitlab.CredentialRead(**found)


@pytest.fixture
def lab_check(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """`gitlab.read_credential` stood in for: what it was asked, the answer `answers[0]`."""
    asked: list[Any] = [lab_read()]

    def read(host: str, token: str, hosts: Any) -> gitlab.CredentialRead:
        asked.append((host, token, tuple(hosts)))
        if isinstance(asked[0], BaseException):
            raise asked[0]
        found: gitlab.CredentialRead = asked[0]
        return found

    monkeypatch.setattr(gitlab, "read_credential", read)
    return asked


def test_a_gitlab_token_is_checked_on_its_listed_host(
    human: flow.Human, lab_check: list[Any]
) -> None:
    made = create(human, forge="gitlab", host="GitLab.Example.org", token=LAB_TOKEN)
    assert made.status_code == 201, made.text
    shown = made.json()
    assert (shown["host"], shown["token_type"], shown["login"]) == (
        LAB,
        "gitlab_project",
        "project_4711_bot_0123abcd",
    )
    assert (shown["scopes"], shown["expires_at"]) == (
        ["api", "write_repository"],
        "2027-06-30T00:00:00Z",
    )
    assert lab_check[1:] == [(LAB, LAB_TOKEN, HOSTS)]
    other = create(
        human,
        name="mixed",
        forge="gitlab",
        host=LAB,
        token=LAB_TOKEN,
        repositories=["https://github.com/acme/widget"],
    )
    assert other.json()["error"]["details"]["fields"] == {"repositories.0": "other_host"}


@pytest.mark.parametrize(
    ("given", "status"),
    [
        (gitlab.TokenRefusedError(), 400),
        (lab_read(active=False), 400),
        (forge.ForgeUnavailableError("no answer"), 503),
    ],
    ids=["refused", "inactive", "no answer"],
)
def test_a_gitlab_token_refused_or_unanswered_is_not_stored(
    human: flow.Human, migrated: Engine, lab_check: list[Any], given: Any, status: int
) -> None:
    lab_check[0] = given
    refused = create(human, forge="gitlab", host=LAB, token=LAB_TOKEN)
    assert refused.status_code == status, refused.text
    assert rows(migrated) == []


@pytest.mark.parametrize(
    ("kind", "token_type"),
    [("personal", "gitlab_personal"), ("group", "gitlab_group"), ("other", "unknown")],
)
def test_every_gitlab_token_type_is_taken_and_named(
    human: flow.Human, lab_check: list[Any], kind: str, token_type: str
) -> None:
    lab_check[0] = lab_read(kind=kind, expires_at=None)
    shown = create(human, forge="gitlab", host=LAB, token=LAB_TOKEN).json()
    assert (shown["token_type"], shown["expires_at"]) == (token_type, None)


SELF_READ = "GET /api/v4/personal_access_tokens/self HTTP/1.1"
USER_READ = "GET /api/v4/user HTTP/1.1"


def _self(**changes: Any) -> dict[str, Any]:
    return {
        "id": 1,
        "revoked": False,
        "active": True,
        "scopes": ["write_repository"],
        "expires_at": None,
        "user_id": 99,
        **changes,
    }


def test_the_gitlab_reader_reads_the_token_and_its_user_and_no_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lab = FakeGitLab(monkeypatch)
    lab.answers += [answer(body=_self()), answer(body={"id": 99, "username": "ada", "bot": False})]
    found = gitlab.read_credential(LAB, LAB_TOKEN, HOSTS)
    assert found == gitlab.CredentialRead(
        scopes=("write_repository",), expires_at=None, active=True, kind="personal", login="ada"
    )
    assert lab.requests() == [SELF_READ, USER_READ]
    assert [host for host, _ in lab.connected] == [LAB, LAB]


@pytest.mark.parametrize(
    ("given", "raised"),
    [
        ([answer(status=401)], gitlab.TokenRefusedError),
        ([answer(status=404)], gitlab.TokenRefusedError),
        ([answer(body=_self()), answer(status=403)], gitlab.TokenRefusedError),
        ([answer(status=500)], forge.ForgeUnavailableError),
        ([answer(body=_self()), answer(body={"id": 99})], forge.ForgeUnavailableError),
        (
            [answer(body=_self()), answer(body={"id": 5, "username": "x"})],
            forge.ForgeUnavailableError,
        ),
    ],
    ids=["401", "404", "403 on the user", "500", "no username", "another user"],
)
def test_the_gitlab_reader_refuses_or_fails_without_an_answer_it_reads(
    monkeypatch: pytest.MonkeyPatch, given: list[bytes], raised: type[Exception]
) -> None:
    lab = FakeGitLab(monkeypatch)
    lab.answers += given
    with pytest.raises(raised):
        gitlab.read_credential(LAB, LAB_TOKEN, HOSTS)


def test_the_gitlab_reader_sends_nothing_to_a_host_not_listed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lab = FakeGitLab(monkeypatch)
    with pytest.raises(forge.NotCoveredError):
        gitlab.read_credential("gitea.example.org", LAB_TOKEN, HOSTS)
    assert lab.connected == []


# --- the export and the deletion (§2.9) --------------------------------------------------------


def test_the_export_holds_every_field_but_the_token(human: flow.Human, github: FakeOpener) -> None:
    shown = create(human, memo="renew in March").json()
    exported = human.get("/me/export")
    assert exported.status_code == 200, exported.text
    assert exported.json()["forge_credentials"] == [shown]
    assert FINE not in exported.text


def test_an_active_credential_reads_expired_once_its_expiry_passes(
    human: flow.Human, github: FakeOpener, moment: Clock
) -> None:
    """Stored `active`, the credential reads `expired` in every answer once `expires_at` (five
    minutes on) has passed, with nothing rewriting its row; one without an end stays active."""
    github.answers["/user"] = WithHeaders(
        USER, {"GitHub-Authentication-Token-Expiration": "2026-10-25 12:05:00 UTC"}
    )
    credential_id = create(human).json()["id"]
    github.answers["/user"] = WithHeaders(USER, {})
    endless_id = create(human, name="endless").json()["id"]

    def read() -> list[dict[str, str]]:
        one = human.get(f"{PATH}/{credential_id}").json()["status"]
        listed = {c["id"]: c["status"] for c in human.get(PATH).json()["credentials"]}
        me.EXPORTS.reset()  # two exports in one test; the limit has its own test
        export = human.get("/me/export").json()["forge_credentials"]
        exported = {c["id"]: c["status"] for c in export}
        return [
            {"one": one, "listed": listed[credential_id], "exported": exported[credential_id]},
            {"listed": listed[endless_id], "exported": exported[endless_id]},
        ]

    active = {"one": "active", "listed": "active", "exported": "active"}
    endless = {"listed": "active", "exported": "active"}
    moment.move(minutes=4, seconds=59)
    assert read() == [active, endless]
    moment.move(seconds=1)
    assert read() == [dict.fromkeys(active, "expired"), endless]


def test_the_status_reads_the_expiry_against_now() -> None:
    later = datetime.now(UTC) + timedelta(days=1)
    checked = forge_credentials.Checked("unknown", "x", None, later)
    assert checked.status(datetime.now(UTC)) == "active"
    assert checked.status(later) == "expired"
    # A rejected token reads rejected before and after its expiry.
    assert forge_credentials.status_at("rejected", later, later) == "rejected"
    assert forge_credentials.status_at("rejected", later, datetime.now(UTC)) == "rejected"
