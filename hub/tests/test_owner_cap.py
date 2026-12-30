"""The one per-owner cap check of §16.5 (`limits.refuse_over`): the agent profiles and the
organisations one human holds and the projects of one namespace, each with its own count and
refusal, the account override before the instance's value (§16.5.1), and the owner's lock."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import limits, orgs
from maity_hub.errors import ApiError
from tests import factory, flow
from tests.conftest import ClientFactory

SETTINGS = "/admin/settings/limits"


@pytest.fixture
def admin(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin: the earliest account."""
    return flow.human(make_client, migrated)


def _refused(engine: Engine, cap: limits.Cap, owner_id: str, limit: int | None) -> Any:
    with engine.begin() as conn:
        try:
            limits.refuse_over(conn, cap, owner_id, limit)
        except ApiError as error:
            return error.status, error.code, error.message, error.details
    return None


def test_below_the_cap_passes_at_and_above_it_is_refused(migrated: Engine) -> None:
    owner = factory.human(migrated, "ada")
    for _ in range(2):
        factory.project(migrated, owner_id=owner)
    assert _refused(migrated, limits.PROJECTS, owner, 3) is None  # below
    factory.project(migrated, owner_id=owner)
    message = "the namespace holds as many projects as allowed"
    assert _refused(migrated, limits.PROJECTS, owner, 3) == (
        409,
        "project_limit",
        message,
        {"limit": 3, "count": 3, "source": "instance"},
    )
    assert _refused(migrated, limits.PROJECTS, owner, 2) == (  # above: a value lowered since
        409,
        "project_limit",
        message,
        {"limit": 2, "count": 3, "source": "instance"},
    )
    assert _refused(migrated, limits.PROJECTS, owner, None) is None  # unlimited
    # Another owner's rows never count.
    assert _refused(migrated, limits.PROJECTS, factory.human(migrated, "bob"), 1) is None


def test_the_account_override_comes_before_the_instance_value(
    admin: flow.Human, migrated: Engine
) -> None:
    factory.project(migrated, owner_id=admin.id)
    assert _refused(migrated, limits.PROJECTS, admin.id, 5) is None
    account = f"/admin/users/{admin.id}/limits"
    assert admin.patch(account, {"max_projects_per_owner": 1}).status_code == 200
    refused = _refused(migrated, limits.PROJECTS, admin.id, 5)
    assert refused[3] == {"limit": 1, "count": 1, "source": "account_override"}
    assert admin.patch(account, {"max_projects_per_owner": "unlimited"}).status_code == 200
    assert _refused(migrated, limits.PROJECTS, admin.id, 1) is None


def _steps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The order of the override's read and the owner's lock."""
    steps: list[str] = []
    for_account, lock_owner = limits.for_account, limits.lock_owner

    def read(conn: Any, name: str, owner_id: str, value: int | None) -> tuple[int | None, str]:
        steps.append("override")
        return for_account(conn, name, owner_id, value)

    def lock(conn: Any, owner_id: str) -> None:
        steps.append("lock")
        lock_owner(conn, owner_id)

    monkeypatch.setattr(limits, "for_account", read)
    monkeypatch.setattr(limits, "lock_owner", lock)
    return steps


@pytest.mark.parametrize(("limit", "expected"), [(5, ["override", "lock"]), (None, ["override"])])
def test_a_cap_reads_the_override_then_locks_and_never_locks_unlimited(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, limit: int | None, expected: list[str]
) -> None:
    owner = factory.human(migrated, "ada")
    steps = _steps(monkeypatch)
    for cap in (limits.AGENTS, limits.PROJECTS):
        steps.clear()
        assert _refused(migrated, cap, owner, limit) is None
        assert steps == expected


@pytest.mark.parametrize("limit", [5, None])
def test_an_organisation_locks_the_human_first_whatever_the_cap(
    migrated: Engine, monkeypatch: pytest.MonkeyPatch, limit: int | None
) -> None:
    """`orgs.create` keeps its own order (`locked`): the lock, then the override, also under
    `unlimited`."""
    owner = factory.human(migrated, "ada")
    steps = _steps(monkeypatch)
    with migrated.begin() as conn:
        orgs.create(conn, owner, "ada-team", "Ada Team", limit)
    assert steps == ["lock", "override"]


SITES: list[tuple[str, str, str, dict[str, Any]]] = [
    # (the cap, the second creation's path and body, its refusal's code and message)
    ("max_agents_per_human", "/agents", "agent_limit", {"handle": "two", "display_name": "Two"}),
    ("max_orgs_per_human", "/orgs", "org_limit", {"handle": "two-team", "display_name": "Two"}),
    (
        "max_projects_per_owner",
        "/projects",
        "project_limit",
        {"slug": "two", "name": "Two", "public_page": "off"},
    ),
]
MESSAGES = {
    "agent_limit": "the human holds as many agent profiles as allowed",
    "org_limit": "the human owns as many organisations as allowed",
    "project_limit": "the namespace holds as many projects as allowed",
}
FIRST = {
    "/agents": {"handle": "one", "display_name": "One"},
    "/orgs": {"handle": "one-team", "display_name": "One"},
    "/projects": {"slug": "one", "name": "One", "public_page": "off"},
}


@pytest.mark.parametrize(("name", "path", "code", "body"), SITES)
def test_each_site_answers_at_its_cap_as_before(
    admin: flow.Human, name: str, path: str, code: str, body: dict[str, Any]
) -> None:
    assert admin.patch(SETTINGS, {name: 1}).status_code == 200
    first = admin.post(path, FIRST[path])
    assert first.status_code == 201, first.text
    refused = admin.post(path, body)
    assert refused.status_code == 409
    assert refused.json()["error"] == {
        "code": code,
        "message": MESSAGES[code],
        "details": {"limit": 1, "count": 1, "source": "instance"},
    }
