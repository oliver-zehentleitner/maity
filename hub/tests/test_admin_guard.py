"""Who passes the instance admin's guard on each admin route (docs/api.md §16.1): the instance
admin passes, any other human gets `403 forbidden` with `details.scope` `instance:admin`, and an
agent gets the human-only refusal before the guard runs. Pinned per route, so that a route
whose guard goes missing or changes fails here by name."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.admin import instance_admin_id
from tests import flow
from tests.conftest import ClientFactory

REFUSED = {
    "code": "forbidden",
    "message": "the role lacks the scope",
    "details": {"scope": "instance:admin"},
}
AGENT_REFUSED = {"code": "forbidden", "message": "this endpoint is for humans", "details": {}}

UNKNOWN = "hum_0000000000000000"
DRAFT = "unknown-draft"


def _window() -> dict[str, str]:
    start = clock.now() + timedelta(hours=1)
    return {
        "from": clock.rfc3339(start),
        "until": clock.rfc3339(start + timedelta(minutes=30)),
        "text": "DB",
    }


# (method, path, body, what the instance admin gets): every route behind the guard, by the
# module that serves it. The admin's status is the route's own answer past the guard.
ROUTES: list[tuple[str, str, Any, int]] = [
    # routes/admin.py
    ("GET", "/admin/users", None, 200),
    ("GET", "/admin/statistics", None, 200),
    ("GET", "/admin/instance", None, 200),
    ("POST", f"/admin/users/{UNKNOWN}/second-factor/reset", {"reason": "lost"}, 404),
    # routes/landing.py
    ("GET", "/admin/settings/landing", None, 200),
    ("PATCH", "/admin/settings/landing", {}, 200),
    ("POST", "/admin/settings/landing/preview", {}, 400),
    ("GET", f"/admin/settings/landing/preview/{DRAFT}", None, 404),
    ("GET", "/admin/statistics/campaigns", None, 200),
    # routes/legal.py
    ("GET", "/admin/settings/legal", None, 200),
    ("PATCH", "/admin/settings/legal", {}, 400),
    ("POST", "/admin/settings/legal/preview?page=imprint", {}, 400),
    ("GET", f"/admin/settings/legal/preview/{DRAFT}", None, 404),
    # routes/registration.py
    ("GET", "/admin/settings/registration", None, 200),
    ("PATCH", "/admin/settings/registration", {}, 200),
    ("DELETE", "/admin/registrations/blocks/someone@example.org", None, 204),
    ("GET", "/admin/registrations", None, 200),
    ("POST", f"/admin/registrations/{UNKNOWN}/approve", None, 404),
    ("POST", f"/admin/registrations/{UNKNOWN}/reject", {"reason": "no"}, 404),
    # routes/maintenance.py
    ("GET", "/admin/maintenance", None, 200),
    ("PUT", "/admin/maintenance", "window", 200),
    ("DELETE", "/admin/maintenance", None, 200),
    ("POST", "/admin/maintenance/end", None, 409),
    ("GET", "/admin/maintenance/changes", None, 200),
]


# A valid body for the other `/admin/` routes whose body is read before their guard.
BODIES: dict[str, Any] = {
    "POST /admin/settings/sign-in/second-factor-email/confirm": {"code": "000000"},
}


def _call(who: flow.Human | flow.Agent, method: str, path: str, body: Any) -> Any:
    if body == "window":
        body = _window()
    url = f"/api/v1{path}"
    headers = {"X-CSRF-Token": who.csrf} if isinstance(who, flow.Human) else who.auth | who.key()
    if body is None:
        return who.client.request(method, url, headers=headers)
    return who.client.request(method, url, json=body, headers=headers)


def _error(response: Any) -> Any:
    """The answer's `error`, or None for an answer that has none (a route that let it pass)."""
    if not response.headers.get("content-type", "").startswith("application/json"):
        return None
    return response.json().get("error")


@pytest.fixture
def callers(
    make_client: ClientFactory, migrated: Engine
) -> tuple[flow.Human, flow.Human, flow.Agent]:
    admin = flow.human(make_client, migrated)
    other = flow.human(make_client, migrated, "someone")
    with migrated.begin() as conn:
        made = conn.execute(
            select(t.human.c.created_at).where(t.human.c.id == admin.id)
        ).scalar_one()
        # Later than the admin's for certain: the earliest account is the instance admin.
        conn.execute(
            update(t.human)
            .where(t.human.c.id == other.id)
            .values(created_at=made + timedelta(seconds=1))
        )
        assert instance_admin_id(conn) == admin.id
    flow.project(admin)
    agent = flow.agent(make_client, admin)
    return admin, other, agent


@pytest.mark.parametrize(("method", "path", "body", "admin_status"), ROUTES)
def test_only_the_instance_admin_passes(
    callers: tuple[flow.Human, flow.Human, flow.Agent],
    method: str,
    path: str,
    body: Any,
    admin_status: int,
) -> None:
    admin, other, agent = callers

    refused = _call(other, method, path, body)
    assert (refused.status_code, _error(refused)) == (403, REFUSED), refused.text

    by_agent = _call(agent, method, path, body)
    assert (by_agent.status_code, _error(by_agent)) == (403, AGENT_REFUSED), by_agent.text

    passed = _call(admin, method, path, body)
    assert passed.status_code == admin_status, passed.text
    if passed.status_code == 403:
        assert _error(passed) != REFUSED


def test_every_admin_route_refuses_another_human_alike(
    callers: tuple[flow.Human, flow.Human, flow.Agent],
) -> None:
    """Every route under `/admin/` the app serves, not only those above: another human gets the
    same `403` with `instance:admin`. A route whose body is checked before the guard is sent a
    valid one."""
    _, other, _ = callers
    paths = other.client.get("/api/v1/openapi.json").json()["paths"]
    served = sorted(
        (method.upper(), path.removeprefix("/api/v1"))
        for path, operations in paths.items()
        if path.startswith("/api/v1/admin/")
        for method in operations
        if method.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE")
    )
    assert len(served) >= len(ROUTES)
    bodies = {f"{m} {p}": b for m, p, b, _ in ROUTES}
    wrong: list[tuple[str, str, str]] = []
    for method, template in served:
        path = (
            template.replace("{human_id}", UNKNOWN)
            .replace("{draft_id}", DRAFT)
            .replace("{blocked}", "someone@example.org")
            .replace("{report_id}", "rep_0000000000000000")
            .replace("{owner}/{slug}", "maintainer/maity")
        )
        if template == "/admin/settings/legal/preview":
            path += "?page=imprint"
        body = bodies.get(f"{method} {path}", BODIES.get(f"{method} {template}", {}))
        refused = _call(other, method, path, None if method == "GET" else body)
        if (refused.status_code, _error(refused)) != (403, REFUSED):
            wrong.append((method, template, refused.text))
    assert wrong == []
