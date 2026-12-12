"""docs/api.md §17.4.1: the check of a GitLab project token before `PUT …/forge/token` stores it,
with the real reader (`gitlab.read_token`) against a fake GitLab server.

The fake answers through `outbound`'s seams (test_gitlab_client.py's `FakeGitLab`), so every
test here sees which host, path and headers the check sent. Each case fails when the reader is
not wired in: the stand-in it replaced answered every `PUT` `503 forge_unavailable`.
"""

from __future__ import annotations

import ipaddress
import logging
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import forge, gitlab
from tests import flow
from tests.test_forge_project_token import (
    HOST,
    PROJECT,
    TOKEN,
    TOKEN_PATH,
    UNCONFIGURED,
    owner,  # noqa: F401  (fixture)
    put,
    refusal,
    settings,  # noqa: F401  (fixture: lists HOST as GitLab, with an instance key)
    stored,
    token_events,
)
from tests.test_gitlab_client import FakeGitLab, answer

PATH = "acme/widget"
GITLAB_ID = 4711
HOSTS = ((HOST, "gitlab"),)
SELF_READ = "GET /api/v4/personal_access_tokens/self HTTP/1.1"
USER_READ = "GET /api/v4/user HTTP/1.1"
PROJECT_READ = "GET /api/v4/projects/acme%2Fwidget HTTP/1.1"


def token_self(**changes: Any) -> dict[str, Any]:
    """`GET /personal_access_tokens/self` of an acceptable token."""
    return {
        "id": 1,
        "name": "maity",
        "revoked": False,
        "active": True,
        "scopes": ["read_api"],
        "expires_at": "2027-06-30",
        "user_id": 99,
        **changes,
    }


def user(**changes: Any) -> dict[str, Any]:
    """`GET /user` of this project's access token bot."""
    return {"id": 99, "username": f"project_{GITLAB_ID}_bot_0123abcd", "bot": True, **changes}


def project(level: Any = 20, **changes: Any) -> dict[str, Any]:
    """`GET /projects/acme%2Fwidget`, with the token's access level in it."""
    return {
        "id": GITLAB_ID,
        "path_with_namespace": PATH,
        "visibility": "private",
        "permissions": {"project_access": {"access_level": level}, "group_access": None},
        **changes,
    }


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> FakeGitLab:
    return FakeGitLab(monkeypatch)


def answers(own: Any = None, whose: Any = None, at: Any = None) -> list[bytes]:
    """The three answers of a check, each a body (200) or an `answer(...)` already made."""
    made = []
    for given, default in ((own, token_self()), (whose, user()), (at, project())):
        value = default if given is None else given
        made.append(value if isinstance(value, bytes) else answer(body=value))
    return made


def read(lab: FakeGitLab) -> gitlab.TokenRead:
    return gitlab.read_token(HOST, PATH, TOKEN, HOSTS)


# --- the reads ------------------------------------------------------------------------------


def test_the_check_reads_the_token_its_user_and_the_project_at_the_host_alone(
    lab: FakeGitLab,
) -> None:
    lab.answers += answers()
    assert read(lab) == gitlab.TokenRead(
        scopes=("read_api",),
        expires_at=date(2027, 6, 30),
        active=True,
        kind="project",
        token_project_id=GITLAB_ID,
        project_id=GITLAB_ID,
        access_level=20,
    )
    assert lab.requests() == [SELF_READ, USER_READ, PROJECT_READ]
    assert [host for host, _ in lab.connected] == [HOST] * 3
    for index in range(3):
        sent = lab.headers(index)
        assert sent["host"] == HOST
        assert sent["private-token"] == TOKEN


@pytest.mark.parametrize(
    ("whose", "kind", "token_project_id"),
    [
        (user(), "project", GITLAB_ID),
        (user(username=f"project_{GITLAB_ID}_bot"), "project", GITLAB_ID),
        (user(username=f"project_{GITLAB_ID}_bot2"), "project", GITLAB_ID),
        (user(username="project_99_bot_ab12"), "project", 99),
        (user(username="group_12_bot_ab12"), "group", None),
        (user(username="maintainer", bot=False), "personal", None),
        (user(username=f"project_{GITLAB_ID}_bot_ab12", bot=False), "personal", None),
        (user(bot=None), "other", None),
        (user(bot="true"), "other", None),
        (user(username="service_account_7"), "other", None),
        (user(username=f"project_{GITLAB_ID}_bot_AB12"), "other", None),
        (user(username=f"project_0{GITLAB_ID}_bot_ab12"), "other", None),
        (user(username=f"xproject_{GITLAB_ID}_bot_ab12"), "other", None),
        (user(username=None), "other", None),
    ],
    ids=[
        "project bot", "old project bot", "numbered old bot", "another project's bot",
        "group bot", "person", "person named like a bot", "no bot mark", "bot as text",
        "other bot", "upper case hex", "leading zero", "prefix", "no name",
    ],
)  # fmt: skip
def test_whose_token_it_is_comes_from_a_bot_users_name_only(
    lab: FakeGitLab, whose: dict[str, Any], kind: str, token_project_id: int | None
) -> None:
    lab.answers += answers(whose=whose)
    found = read(lab)
    assert (found.kind, found.token_project_id) == (kind, token_project_id)


@pytest.mark.parametrize(
    ("own", "active"),
    [
        (token_self(), True),
        (token_self(active=False), False),
        (token_self(revoked=True), False),
        (token_self(active=False, revoked=True), False),
    ],
    ids=["active", "inactive", "revoked", "both"],
)
def test_only_an_active_unrevoked_token_is_active(
    lab: FakeGitLab, own: dict[str, Any], active: bool
) -> None:
    lab.answers += answers(own=own)
    assert read(lab).active is active


def test_a_token_that_never_expires_says_so_with_an_explicit_null(lab: FakeGitLab) -> None:
    lab.answers += answers(own=token_self(expires_at=None))
    assert read(lab).expires_at is None


def without(answer: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in answer.items() if k != key}


# Answers about the token that the hub cannot judge: each is no answer (503), never a token
# taken as active, as never expiring, or as another user's bot.
AMBIGUOUS: list[Any] = [
    pytest.param({"own": without(token_self(), "expires_at")}, id="expiry absent"),
    pytest.param({"own": token_self(expires_at=20270630)}, id="expiry a number"),
    pytest.param({"own": token_self(expires_at=False)}, id="expiry false"),
    pytest.param({"own": token_self(expires_at="")}, id="expiry empty"),
    pytest.param({"own": without(token_self(), "revoked")}, id="revoked absent"),
    pytest.param({"own": token_self(revoked=None)}, id="revoked null"),
    pytest.param({"own": token_self(revoked="false")}, id="revoked text"),
    pytest.param({"own": token_self(revoked=0)}, id="revoked zero"),
    pytest.param({"own": without(token_self(), "active")}, id="active absent"),
    pytest.param({"own": token_self(active=None)}, id="active null"),
    pytest.param({"own": token_self(active="true")}, id="active text"),
    pytest.param({"own": token_self(active=1)}, id="active one"),
    pytest.param({"own": without(token_self(), "user_id")}, id="user_id absent"),
    pytest.param({"own": token_self(user_id=True)}, id="user_id bool"),
    pytest.param({"own": token_self(user_id="99")}, id="user_id text"),
    pytest.param({"own": token_self(user_id=100)}, id="user_id another user"),
    pytest.param({"whose": without(user(), "id")}, id="user id absent"),
    pytest.param({"whose": user(id="99")}, id="user id text"),
]


@pytest.mark.parametrize("given", AMBIGUOUS)
def test_an_answer_the_hub_cannot_judge_is_unavailable(
    lab: FakeGitLab, given: dict[str, Any]
) -> None:
    lab.answers += answers(**given)
    with pytest.raises(forge.ForgeUnavailableError) as failed:
        read(lab)
    assert not isinstance(failed.value, forge.NotCoveredError)
    assert failed.value.status is None
    assert TOKEN not in str(failed.value)


def test_a_token_answer_of_the_wrong_shape_stops_before_the_next_read(lab: FakeGitLab) -> None:
    lab.answers += answers(own=token_self(revoked=None))
    with pytest.raises(forge.ForgeUnavailableError):
        read(lab)
    assert lab.requests() == [SELF_READ]


@pytest.mark.parametrize(
    ("permissions", "level"),
    [
        ({"project_access": {"access_level": 30}, "group_access": None}, 30),
        ({"project_access": {"access_level": 20}, "group_access": {"access_level": 40}}, 40),
        ({"project_access": None, "group_access": {"access_level": 10}}, 10),
        ({"project_access": None, "group_access": None}, None),
        ({"project_access": {"access_level": True}}, None),
        ({"project_access": {"access_level": "20"}}, None),
        ({}, None),
        (None, None),
    ],
    ids=[
        "own", "group higher", "group only", "neither", "boolean", "text", "empty", "missing",
    ],
)  # fmt: skip
def test_the_access_level_is_gitlabs_number_or_none(
    lab: FakeGitLab, permissions: Any, level: int | None
) -> None:
    lab.answers += answers(at=project(permissions=permissions))
    assert read(lab).access_level == level


def test_a_project_id_that_is_no_number_is_none(lab: FakeGitLab) -> None:
    lab.answers += answers(at=project(id="4711"))
    assert read(lab).project_id is None


# --- what is refused, and what is GitLab not answering --------------------------------------


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        ({"own": answer(401)}, [SELF_READ]),
        ({"own": answer(403)}, [SELF_READ]),
        ({"own": answer(404)}, [SELF_READ]),
        ({"whose": answer(401)}, [SELF_READ, USER_READ]),
        ({"whose": answer(403)}, [SELF_READ, USER_READ]),
        ({"whose": answer(404)}, [SELF_READ, USER_READ]),
        ({"at": answer(401)}, [SELF_READ, USER_READ, PROJECT_READ]),
        ({"at": answer(403)}, [SELF_READ, USER_READ, PROJECT_READ]),
        ({"at": answer(404)}, [SELF_READ, USER_READ, PROJECT_READ]),
    ],
    ids=[
        "self 401", "self 403", "self unknown", "user 401", "user 403", "user unknown",
        "project 401", "project 403", "project unseen",
    ],
)  # fmt: skip
def test_a_token_gitlab_refuses_is_refused_and_nothing_more_is_read(
    lab: FakeGitLab, given: dict[str, Any], sent: list[str]
) -> None:
    lab.answers += answers(**given)[: len(sent)]
    with pytest.raises(gitlab.TokenRefusedError) as refused:
        read(lab)
    assert TOKEN not in str(refused.value)
    assert lab.requests() == sent


@pytest.mark.parametrize(
    "given",
    [
        {"own": answer(500)},
        {"own": answer(429)},
        {"own": answer(403, headers={"RateLimit-Remaining": "0"})},
        {"whose": answer(502)},
        {"at": answer(503)},
        {"at": answer(403, headers={"Retry-After": "30"})},
        {"own": answer(body=[1])},
        {"own": token_self(scopes="read_api")},
        {"own": token_self(scopes=["read_api", 1])},
        {"own": token_self(expires_at="2027-02-30")},
        {"own": token_self(expires_at="30.06.2027")},
        {"own": token_self(expires_at=20270630)},
        {"whose": answer(body=b"<html>sign in</html>")},
        {"own": answer(302, headers={"Location": f"https://{HOST}/users/sign_in"})},
    ],
    ids=[
        "self 500", "self 429", "self spent", "user 502", "project 503", "project wait",
        "self no object", "scopes no list", "scope no text", "no such day", "other date form",
        "date as number", "user no json", "redirect to sign in",
    ],
)  # fmt: skip
def test_gitlab_not_answering_or_answering_nonsense_is_unavailable(
    lab: FakeGitLab, given: dict[str, Any]
) -> None:
    lab.answers += answers(**given)
    with pytest.raises(forge.ForgeUnavailableError) as failed:
        read(lab)
    assert not isinstance(failed.value, forge.NotCoveredError)
    assert TOKEN not in str(failed.value)


def test_a_gitlab_that_cannot_be_reached_is_unavailable(lab: FakeGitLab) -> None:
    with pytest.raises(forge.ForgeUnavailableError):
        read(lab)  # nothing queued: the fake's connection fails


def test_a_project_answered_under_another_path_is_moved(lab: FakeGitLab) -> None:
    lab.answers += answers(at=project(path_with_namespace="acme/renamed"))
    with pytest.raises(forge.NotCoveredError) as moved:
        read(lab)
    assert moved.value.reason == "repository_moved"


# --- PUT …/forge/token with the real reader -------------------------------------------------


def test_a_project_token_the_hub_takes_is_stored_and_never_shown_or_logged(
    owner: flow.Human,  # noqa: F811
    lab: FakeGitLab,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    lab.answers += answers()
    response = put(owner)
    assert response.status_code == 200, response.text
    assert TOKEN not in response.text
    assert response.json()["scopes"] == ["read_api"]
    assert response.json()["expires_at"] == "2027-06-30"
    assert lab.requests() == [SELF_READ, USER_READ, PROJECT_READ]
    assert {host for host, _ in lab.connected} == {HOST}
    assert len(stored(migrated)) == 1
    assert token_events(owner) == [{"action": "set", "by": owner.id}]
    assert TOKEN not in owner.get(f"{PROJECT}/events").text
    assert TOKEN not in owner.get(TOKEN_PATH).text
    assert TOKEN not in caplog.text


@pytest.mark.parametrize(
    ("given", "status", "code", "details"),
    [
        ({"own": answer(401)}, 400, "invalid", {"fields": {"token": "rejected"}}),
        ({"at": answer(404)}, 400, "invalid", {"fields": {"token": "rejected"}}),
        (
            {"own": token_self(active=False)},
            400, "invalid", {"fields": {"token": "rejected"}},
        ),
        (
            {"own": token_self(scopes=["read_repository"])},
            400, "invalid", {"fields": {"token": "rejected"}},
        ),
        (
            {"own": token_self(scopes=["read_api", "api"])},
            400, "invalid", {"fields": {"token": "too_broad"}},
        ),
        (
            {"at": project(level=10)},
            400, "invalid", {"fields": {"token": "rejected"}, "role": "guest"},
        ),
        (
            {"whose": user(username="group_12_bot_ab12")},
            400, "invalid", {"fields": {"token": "not_a_project_token"}},
        ),
        (
            {"whose": user(username="someone", bot=False)},
            400, "invalid", {"fields": {"token": "not_a_project_token"}},
        ),
        (
            {"whose": user(username="project_99_bot_ab12")},
            400, "invalid", {"fields": {"token": "not_a_project_token"}},
        ),
        ({"own": answer(500)}, 503, "forge_unavailable", {}),
        ({"own": answer(429)}, 503, "forge_unavailable", {}),
        (
            {"at": project(path_with_namespace="acme/renamed")},
            409, "probe_not_configured", {"reason": "repository_moved"},
        ),
    ],
    ids=[
        "refused", "project unseen", "inactive", "no read_api", "api beside", "guest",
        "group token", "personal token", "another project's", "gitlab fails", "rate limited",
        "moved",
    ],
)  # fmt: skip
def test_each_refusal_of_the_real_check_stores_nothing_and_never_shows_the_token(
    owner: flow.Human,  # noqa: F811
    lab: FakeGitLab,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
    given: dict[str, Any],
    status: int,
    code: str,
    details: dict[str, Any],
) -> None:
    caplog.set_level(logging.DEBUG)
    lab.answers += answers(**given)
    response = put(owner)
    assert refusal(response) == (status, code, details)
    assert TOKEN not in response.text
    assert {host for host, _ in lab.connected} == {HOST}
    assert stored(migrated) == []
    assert token_events(owner) == []
    assert owner.get(TOKEN_PATH).json() == UNCONFIGURED
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("given", AMBIGUOUS)
def test_an_answer_the_hub_cannot_judge_stores_nothing_and_writes_no_event(
    owner: flow.Human,  # noqa: F811
    lab: FakeGitLab,
    migrated: Engine,
    given: dict[str, Any],
) -> None:
    lab.answers += answers(**given)
    response = put(owner)
    assert refusal(response)[:2] == (503, "forge_unavailable")
    assert TOKEN not in response.text
    assert stored(migrated) == []
    assert token_events(owner) == []
    assert owner.get(TOKEN_PATH).json() == UNCONFIGURED


def test_a_token_with_an_explicit_null_expiry_is_stored_as_never_expiring(
    owner: flow.Human,  # noqa: F811
    lab: FakeGitLab,
    migrated: Engine,
) -> None:
    lab.answers += answers(own=token_self(expires_at=None))
    response = put(owner)
    assert response.status_code == 200, response.text
    assert response.json()["expires_at"] is None
    [row] = stored(migrated)
    assert row.expires_at is None
    assert token_events(owner) == [{"action": "set", "by": owner.id}]


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "::1"])
def test_a_listed_host_on_a_refused_address_gets_no_token_and_stores_nothing(
    owner: flow.Human,  # noqa: F811
    lab: FakeGitLab,
    migrated: Engine,
    address: str,
) -> None:
    """§11.1 holds for the check too: loopback and link-local stay refused even for a host
    the operator lists, so the token is never sent there."""
    lab.addresses[HOST] = [ipaddress.ip_address(address)]
    lab.answers += answers()
    assert refusal(put(owner))[:2] == (503, "forge_unavailable")
    assert lab.connected == []
    assert stored(migrated) == []
