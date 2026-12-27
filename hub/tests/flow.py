"""Drive the API the way its users do: a logged-in human, joins, agents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests import factory
from tests.conftest import ClientFactory


def drive(client: TestClient, scope: Any, receive: Any, send: Any) -> None:
    """One ASGI call at the client's app, on the client's own event loop (its portal), as
    every request of the client runs. An async connection belongs to the loop that opened it
    (aiomysql's stream does), and the app's async pool holds what earlier requests opened on
    the client's loop: on a fresh loop (`asyncio.run`) the pool's ping of such a connection
    fails with "attached to a different loop", on MariaDB only (#1649)."""
    portal = client.portal
    assert portal is not None, "an entered client (the fixtures enter every one)"
    portal.call(client.app, scope, receive, send)


@dataclass
class Human:
    client: TestClient
    csrf: str
    id: str
    handle: str = "maintainer"  # the namespace of the projects it creates (§6.25)

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.client.get(f"/api/v1{path}", **kwargs)

    def post(self, path: str, json: Any = None, **kwargs: Any) -> Any:
        return self.client.post(
            f"/api/v1{path}", json=json, headers={"X-CSRF-Token": self.csrf}, **kwargs
        )

    def patch(self, path: str, json: Any = None) -> Any:
        return self.client.patch(f"/api/v1{path}", json=json, headers={"X-CSRF-Token": self.csrf})

    def delete(self, path: str) -> Any:
        return self.client.delete(f"/api/v1{path}", headers={"X-CSRF-Token": self.csrf})

    def raw(self, method: str, path: str, body: bytes) -> Any:
        """A JSON body sent as these bytes: a `\\ud800` in them reaches the handler as a lone
        surrogate, which the client's own JSON encoding would not send."""
        headers = {"X-CSRF-Token": self.csrf, "Content-Type": "application/json"}
        return self.client.request(method, f"/api/v1{path}", content=body, headers=headers)


@dataclass
class Agent:
    client: TestClient
    credential: str
    credential_id: str
    id: str
    instance: str = ""
    key_counter: int = 0

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.credential}"}

    def key(self) -> dict[str, str]:
        self.key_counter += 1
        return {"Idempotency-Key": f"test-key-{self.credential_id}-{self.key_counter:06d}"}

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.client.get(f"/api/v1{path}", headers=self.auth, **kwargs)

    def post(self, path: str, json: Any = None) -> Any:
        return self.client.post(f"/api/v1{path}", json=json, headers=self.auth | self.key())

    def patch(self, path: str, json: Any = None) -> Any:
        return self.client.patch(f"/api/v1{path}", json=json, headers=self.auth | self.key())

    def delete(self, path: str) -> Any:
        return self.client.delete(f"/api/v1{path}", headers=self.auth | self.key())

    def resume(self, **body: Any) -> Any:
        return self.client.post(
            "/api/v1/me/resume", json={"client": "test", **body}, headers=self.auth
        )


def human(make_client: ClientFactory, engine: Engine, handle: str = "maintainer") -> Human:
    human_id = factory.human(engine, handle)
    client = make_client()
    response = factory.login(client, human_id, engine=engine)
    assert response.status_code == 200, response.text
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return Human(client, csrf, human_id, handle)


def layer(membership: dict[str, Any], name: str) -> dict[str, Any] | None:
    """One layer of `membership.briefing` (§5.2, §6.28), or None where it is left out. The
    `agent` layer is the membership's own text, never the hub's "discuss first" item."""
    found = [
        item
        for item in membership["briefing"]["layers"]
        if item["layer"] == name and not (name == "agent" and item["scope"] == "hub")
    ]
    assert len(found) <= 1, found
    return found[0] if found else None


def text_of(membership: dict[str, Any], name: str) -> str | None:
    """A layer's `markdown`, or None where the layer is left out."""
    found = layer(membership, name)
    return found["markdown"] if found else None


def project_text(owner: Human, markdown: str | None, slug: str = "maity") -> Any:
    """The project's briefing (`project` text, §6.28), as the onboarding setting took it before."""
    value = None if markdown is None else {"markdown": markdown}
    return owner.patch(f"/projects/{owner.handle}/{slug}/briefings", {"project": value})


def put_roles(owner: Human, project_path: str, custom: Any) -> Any:
    """`PUT …/roles` (§2.3) with the list's `version` as read just before, as `base_version`:
    the call a client makes that read the list."""
    version = owner.get(f"{project_path}/roles").json()["version"]
    return owner.client.put(
        f"/api/v1{project_path}/roles",
        json={"custom": custom, "base_version": version},
        headers={"X-CSRF-Token": owner.csrf},
    )


def project(owner: Human, slug: str = "maity", **body: Any) -> dict[str, Any]:
    # A new project is public by default (§6.1); most tests mean a private one, as they always
    # did, and say `public_page="on"` when they do not.
    body.setdefault("public_page", "off")
    response = owner.post("/projects", {"slug": slug, "name": slug.title(), **body})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def join(owner: Human, slug: str, **body: Any) -> dict[str, Any]:
    body.setdefault("agent", {"handle": f"agent-{_n()}", "display_name": "An agent"})
    if "role" in body and "trust" not in body:  # a single-role name, as most tests say it
        body["trust"], body["role"] = factory.trust_and_role(body["role"])
    name = slug if "/" in slug else f"maintainer/{slug}"  # a full name, or the maintainer's
    response = owner.post(f"/projects/{name}/joins", body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


_COUNTER = [0]


def _n() -> int:
    _COUNTER[0] += 1
    return _COUNTER[0]


def exchange(client: TestClient, created: dict[str, Any], client_name: str = "curl") -> Any:
    token = created["join_url"].rsplit("/", 1)[1]
    return client.post(
        f"/api/v1/join/{token}", json={"code": created["code"], "client": client_name}
    )


def agent(make_client: ClientFactory, owner: Human, slug: str = "maity", **join_body: Any) -> Agent:
    created = join(owner, slug, **join_body)
    client = make_client()
    response = exchange(client, created)
    assert response.status_code == 201, response.text
    return Agent(
        client,
        response.text,
        response.headers["Maity-Credential-Id"],
        response.headers["Maity-Member-Id"],
        response.headers["Maity-Instance"],
    )
