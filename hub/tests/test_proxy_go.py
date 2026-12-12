"""docs/api.md §2.3 "The proxy", §7: the owner's go on one governance call of a proxy."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import clock, cover, events, idempotency, inbox
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.auth import credentials
from maity_hub.ids import new_id
from maity_hub.routes import requests
from tests import factory, flow
from tests.conftest import ClientFactory

PROJECT = "/projects/maintainer/maity"
API = "/api/v1"
TICKER = f"{PROJECT}/ticker"
ITEM = json.dumps({"text": "A release is out", "type": "note", "areas": ["hub/"]})


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _project(engine: Engine) -> str:
    with engine.connect() as conn:
        found: str = conn.execute(select(t.project.c.id)).scalar_one()
    return found


class Proxy:
    """An agent's signed calls, as the CLI sends them (§2.2)."""

    def __init__(self, client: Any, agent: factory.Agent) -> None:
        self.client, self.agent = client, agent

    def call(
        self,
        method: str,
        path: str,
        body: str | None = None,
        *,
        on_request: str | None = None,
        signed_as: str | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        raw = body.encode() if body is not None else b""
        full = f"{API}{path}"
        stamp, nonce = str(int(clock.now().timestamp())), secrets.token_urlsafe(16)
        target, _, query = full.partition("?")
        canonical = credentials.canonical_string(
            method,
            target.encode(),
            query.encode(),
            stamp,
            nonce,
            raw,
            on_request=signed_as or on_request,
        )
        key = hashlib.sha256(self.agent.value.split(".")[2].encode()).digest()
        headers = {
            "Authorization": f"Maity-HMAC {self.agent.credential_id}",
            "Maity-Timestamp": stamp,
            "Maity-Nonce": nonce,
            "Maity-Signature": hmac.new(key, canonical.encode(), "sha256").hexdigest(),
            "Idempotency-Key": idempotency_key or secrets.token_urlsafe(16),
            "Content-Type": "application/json",
        }
        if on_request is not None:
            headers["Maity-On-Request"] = on_request
        return self.client.request(method, full, content=raw, headers=headers)

    def ask(self, action: dict[str, Any] | None = None, **body: Any) -> Any:
        wanted = {
            "class": "decision",
            "title": "Post this?",
            "to": "owner",
            "action": action or {"method": "POST", "path": TICKER, "query": None, "body": ITEM},
            **body,
        }
        return self.call("POST", f"{PROJECT}/requests", json.dumps(wanted))


@pytest.fixture
def proxy(owner: flow.Human, make_client: ClientFactory, migrated: Engine) -> Proxy:
    agent = factory.agent(migrated, _project(migrated), owner.id, "proxy", instance="prx1")
    return Proxy(make_client(), agent)


def _go(owner: flow.Human, proxy: Proxy, reply: str = "go", **action: Any) -> str:
    asked = proxy.ask(action or None)
    assert asked.status_code == 201, asked.text
    request_id: str = asked.json()["id"]
    answered = owner.post(f"{PROJECT}/requests/{request_id}/answer", {"reply_id": reply})
    assert answered.status_code == 200, answered.text
    return request_id


def _refused(response: Any, on_request: str) -> None:
    assert response.status_code == 403, response.text
    details = response.json()["error"]["details"]
    assert details["reason"] == "proxy_needs_decision"
    assert details["on_request"] == on_request


def test_the_request_shows_the_call_its_hash_and_go_and_no(owner: flow.Human, proxy: Proxy) -> None:
    view = proxy.ask().json()
    assert view["action"] == {
        "method": "POST",
        "path": TICKER,
        "query": None,
        "body": ITEM,
        "body_sha256": hashlib.sha256(ITEM.encode()).hexdigest(),
        "used_at": None,
        "used_seq": None,
    }
    assert [r["id"] for r in view["replies"]] == ["go", "no"]
    plain = owner.post(f"{PROJECT}/requests", {"class": "info", "title": "Hm", "to": "owner"})
    assert plain.json()["action"] is None


@pytest.mark.parametrize(
    ("body", "field", "value"),
    [
        ({"class": "info"}, "action", "class"),
        ({"to": "trust:admin"}, "action", "to"),
        ({"options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]}, "action", "options"),
    ],
)
def test_only_on_a_decision_or_consent_to_the_owner_without_options(
    proxy: Proxy, body: dict[str, Any], field: str, value: str
) -> None:
    refused = proxy.ask(**body)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"][field] == value


@pytest.mark.parametrize(
    ("change", "field", "value"),
    [
        ({"body": "not json"}, "action.body", "not_json"),
        ({"method": "GET"}, "action.method", "unknown"),
        ({"path": "no-slash"}, "action.path", "not_a_path"),
    ],
)
def test_the_call_is_checked(proxy: Proxy, change: dict[str, Any], field: str, value: str) -> None:
    action = {"method": "POST", "path": TICKER, "query": None, "body": None, **change}
    refused = proxy.ask(action)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"][field] == value


def test_a_body_over_the_cap_is_refused_by_name_and_one_at_it_fits(proxy: Proxy) -> None:
    def body(size: int) -> dict[str, Any]:
        return {"method": "POST", "path": TICKER, "body": json.dumps("x" * (size - 2))}

    assert proxy.ask(body(requests.ACTION_BODY_MAX)).status_code == 201
    refused = proxy.ask(body(requests.ACTION_BODY_MAX + 1))
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"]["action.body"] == "too_large"


def test_a_lone_surrogate_in_the_body_is_refused_and_an_emoji_is_not(proxy: Proxy) -> None:
    def ask(text: str) -> Any:
        # The body holds the character itself; the request's JSON writes it as `\ud800`.
        body = json.dumps({"text": text}, ensure_ascii=False)
        return proxy.ask({"method": "POST", "path": TICKER, "body": body})

    refused = ask("half \ud800 a pair")
    assert b"half \\ud800 a pair" in refused.request.content
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"action.body": "lone_surrogate"}
    asked = ask("🙂")
    assert asked.status_code == 201, asked.text
    assert json.loads(asked.json()["action"]["body"]) == {"text": "🙂"}


def test_only_a_proxy_sets_action(owner: flow.Human, make_client: ClientFactory) -> None:
    refused = owner.post(
        f"{PROJECT}/requests",
        {
            "class": "decision",
            "title": "Post this?",
            "to": "owner",
            "action": {"method": "POST", "path": TICKER},
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"]["action"] == "proxy_only"


def test_an_action_request_in_flight_is_refused_once_its_proxy_became_a_coder(
    owner: flow.Human,
    proxy: Proxy,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§7: only a proxy sets `action`. The request read its membership as a proxy; the
    role change to coder commits before the request takes the project lock. The check
    runs on the row read under the lock, so the request is refused (#1568)."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite serialises the two transactions; the race needs PostgreSQL")
    from tests.test_expert import _in_thread, _paused

    reached, release = _paused(monkeypatch, "_locked", requests)
    sent = _in_thread(proxy.ask)
    try:
        assert reached.wait(10), "the request never reached the lock"
        member = f"{PROJECT}/members/{proxy.agent.agent_id}"
        changed = owner.patch(member, {"trust": "member", "role": "coder"})
        assert changed.status_code == 200, changed.text
    finally:
        release.set()
    refused = sent.result(timeout=10)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"]["action"] == "proxy_only"
    assert owner.get(f"{PROJECT}/requests").json()["items"] == []


def test_a_signature_without_the_header_line_does_not_verify(proxy: Proxy) -> None:
    refused = proxy.call(
        "POST", TICKER, ITEM, on_request=new_id("request"), signed_as=new_id("request")
    )
    assert refused.headers["Maity-Error"] == "signature_invalid"
    assert refused.json()["error"]["message"] == "the signature does not verify"


def test_a_go_opens_exactly_one_call_and_records_it(
    owner: flow.Human, proxy: Proxy, migrated: Engine
) -> None:
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    done = proxy.call("POST", TICKER, ITEM, on_request=request_id)
    assert done.status_code == 201, done.text
    action = owner.get(f"{PROJECT}/requests/{request_id}").json()["action"]
    assert action["used_at"] is not None
    with migrated.connect() as conn:
        event = conn.execute(select(t.event).where(t.event.c.seq == action["used_seq"])).one()
    assert event.kind == "request_action_used"
    assert event.payload["id"] == request_id
    _refused(proxy.call("POST", TICKER, ITEM, on_request=request_id), "used")


def test_one_key_and_body_on_two_goes_runs_both(owner: flow.Human, proxy: Proxy) -> None:
    """§1.5: the key is kept apart per `Maity-On-Request`, so the second go is spent."""
    goes = [_go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM) for _ in range(2)]
    key = "one-key-for-two-goes"
    first, second = (
        proxy.call("POST", TICKER, ITEM, on_request=go, idempotency_key=key) for go in goes
    )
    assert first.status_code == second.status_code == 201, second.text
    assert "Idempotent-Replayed" not in second.headers
    assert first.json() != second.json()
    for go in goes:
        assert owner.get(f"{PROJECT}/requests/{go}").json()["action"]["used_at"] is not None


def test_without_the_header_the_call_is_refused_and_coder_scopes_need_none(proxy: Proxy) -> None:
    _refused(proxy.call("POST", TICKER, ITEM), "missing")
    assert proxy.call("GET", f"{PROJECT}/requests").status_code == 200


def test_an_open_or_refused_or_foreign_request_opens_nothing(
    owner: flow.Human, proxy: Proxy, make_client: ClientFactory, migrated: Engine
) -> None:
    opened = proxy.ask().json()["id"]
    _refused(proxy.call("POST", TICKER, ITEM, on_request=opened), "unanswered")
    declined = _go(owner, proxy, "no")
    _refused(proxy.call("POST", TICKER, ITEM, on_request=declined), "declined")
    _refused(proxy.call("POST", TICKER, ITEM, on_request=new_id("request")), "not_bound")
    other = factory.agent(migrated, _project(migrated), owner.id, "proxy", instance="prx2")
    theirs = _go(owner, Proxy(make_client(), other))
    _refused(proxy.call("POST", TICKER, ITEM, on_request=theirs), "not_bound")


def test_a_go_is_bound_to_the_method_path_query_and_body_and_stays_unused(
    owner: flow.Human, proxy: Proxy
) -> None:
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    changed = json.dumps({"text": "Another text", "type": "note", "areas": ["hub/"]})
    _refused(proxy.call("POST", TICKER, changed, on_request=request_id), "mismatch")
    _refused(proxy.call("POST", f"{TICKER}?a=1", ITEM, on_request=request_id), "mismatch")
    assert proxy.call("POST", TICKER, ITEM, on_request=request_id).status_code == 201


def test_two_calls_racing_on_one_go_succeed_at_most_once(owner: flow.Human, proxy: Proxy) -> None:
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(proxy.call, "POST", TICKER, ITEM, on_request=request_id) for _ in range(2)
        ]
    assert sorted(call.result().status_code for call in calls) == [201, 403]


def test_a_go_expires_after_24_hours(owner: flow.Human, proxy: Proxy, migrated: Engine) -> None:
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    with migrated.begin() as conn:
        conn.execute(
            update(t.request)
            .where(t.request.c.id == request_id)
            .values(answered_at=clock.now() - timedelta(hours=24, seconds=1))
        )
    _refused(proxy.call("POST", TICKER, ITEM, on_request=request_id), "expired")


def test_a_call_that_fails_leaves_the_go_unused(owner: flow.Human, proxy: Proxy) -> None:
    bad = json.dumps({"text": "x", "type": "not-a-type"})
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=bad)
    failed = proxy.call("POST", TICKER, bad, on_request=request_id)
    assert failed.status_code >= 400 and failed.status_code != 403, failed.text
    action = owner.get(f"{PROJECT}/requests/{request_id}").json()["action"]
    assert action["used_at"] is None and action["used_seq"] is None


def test_a_human_only_scope_stays_closed_to_an_agent_proxy(owner: flow.Human, proxy: Proxy) -> None:
    path = f"{PROJECT}"
    body = json.dumps({"name": "New name"})
    request_id = _go(owner, proxy, method="PATCH", path=path, query=None, body=body)
    refused = proxy.call("PATCH", path, body, on_request=request_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"].get("reason") != "proxy_needs_decision"


def test_only_the_owner_answers_directly(
    owner: flow.Human, proxy: Proxy, make_client: ClientFactory, migrated: Engine
) -> None:
    request_id = proxy.ask().json()["id"]
    admin = flow.human(make_client, migrated, "an-admin")
    factory.membership(migrated, _project(migrated), "coder", trust="admin", human_id=admin.id)
    second = factory.agent(migrated, _project(migrated), owner.id, "proxy", instance="prx3")
    for answering in (
        admin.post(f"{PROJECT}/requests/{request_id}/answer", {"reply_id": "go"}),
        Proxy(make_client(), second).call(
            "POST", f"{PROJECT}/requests/{request_id}/answer", json.dumps({"reply_id": "go"})
        ),
    ):
        assert answering.status_code == 403, answering.text
        assert answering.json()["error"]["details"]["reason"] == "action_needs_owner"


def test_action_needs_owner_comes_before_humans_only(
    owner: flow.Human, proxy: Proxy, make_client: ClientFactory, migrated: Engine
) -> None:
    request_id = proxy.ask(humans_only=True).json()["id"]
    second = factory.agent(migrated, _project(migrated), owner.id, "proxy", instance="prx4")
    refused = Proxy(make_client(), second).call(
        "POST", f"{PROJECT}/requests/{request_id}/answer", json.dumps({"reply_id": "go"})
    )
    assert refused.json()["error"]["details"]["reason"] == "action_needs_owner"


def test_nobody_else_is_offered_it_to_answer(
    owner: flow.Human, proxy: Proxy, migrated: Engine
) -> None:
    request_id = proxy.ask().json()["id"]
    admin = factory.agent(migrated, _project(migrated), owner.id, "coder", trust="admin")
    with migrated.connect() as conn:
        row = conn.execute(select(t.request).where(t.request.c.id == request_id)).one()
        member = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == admin.agent_id)
        ).one()
        project = conn.execute(select(t.project)).one()
        assert not inbox.may_answer(conn, row, Membership(project, member, "agent"))


def test_it_is_forwarded_only_to_a_human_owner_and_never_strands(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, proxy: Proxy
) -> None:
    request_id = proxy.ask().json()["id"]
    admin = flow.human(make_client, migrated, "an-admin")
    factory.membership(migrated, _project(migrated), "coder", trust="admin", human_id=admin.id)
    second = flow.human(make_client, migrated, "second-owner")
    factory.membership(migrated, _project(migrated), "owner", human_id=second.id)
    path = f"{PROJECT}/requests/{request_id}/forward"
    for target in ("trust:admin", admin.id):
        refused = owner.post(path, {"to": target})
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"]["to"] == "action_needs_owner"
    assert owner.post(path, {"to": second.id}).status_code == 200


def test_a_holder_leaving_gives_it_back_to_the_owner_not_the_admins(
    owner: flow.Human, proxy: Proxy, make_client: ClientFactory, migrated: Engine
) -> None:
    request_id = proxy.ask().json()["id"]
    second = flow.human(make_client, migrated, "second-owner")
    factory.membership(migrated, _project(migrated), "owner", human_id=second.id)
    path = f"{PROJECT}/requests/{request_id}"
    assert owner.post(f"{path}/forward", {"to": second.id}).status_code == 200
    with events.transaction(migrated) as conn:
        held = conn.execute(select(t.request.c.holder_member).where(t.request.c.id == request_id))
        requests.return_held_by(conn, held.scalar_one(), owner.id)
    view = owner.get(path).json()
    assert view["holder"] != "trust:admin"
    answered = owner.post(f"{path}/answer", {"reply_id": "go"})
    assert answered.status_code == 200, answered.text


def test_only_a_human_owner_covers_it(
    owner: flow.Human, proxy: Proxy, make_client: ClientFactory, migrated: Engine
) -> None:
    request_id = proxy.ask().json()["id"]
    admin = flow.human(make_client, migrated, "an-admin")
    pid = _project(migrated)
    factory.membership(migrated, pid, "coder", trust="admin", human_id=admin.id)
    second = flow.human(make_client, migrated, "second-owner")
    factory.membership(migrated, pid, "owner", human_id=second.id)
    with migrated.connect() as conn:
        row = conn.execute(select(t.request).where(t.request.c.id == request_id)).one()
        project = conn.execute(select(t.project)).one()
        members = {m.human_id: m for m in conn.execute(select(t.membership)).all()}
        assert not cover.may_take_request(conn, project, row, members[owner.id], members[admin.id])
        assert cover.may_take_request(conn, project, row, members[owner.id], members[second.id])


@pytest.mark.parametrize("savepoint", [False, True], ids=["engine", "savepoint"])
@pytest.mark.parametrize("lost", ["raises", "false"])
def test_a_retried_transaction_spends_the_go_again(
    owner: flow.Human,
    proxy: Proxy,
    monkeypatch: pytest.MonkeyPatch,
    lost: str,
    savepoint: bool,
) -> None:
    """The key write loses once, by an IntegrityError or by `_store` answering False: the
    whole transaction, the spent go included, rolls back and runs again, and the go is spent
    by the second run. `savepoint` takes the key write MariaDB and MySQL take on any engine
    (`idempotency._UPSERTS`)."""
    if savepoint:
        monkeypatch.setattr(idempotency, "_UPSERTS", frozenset())
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    store = idempotency._store
    failures = [IntegrityError("taken", {}, Exception("taken"))]

    def fails_once(*args: Any, **kwargs: Any) -> Any:
        if failures:
            failure = failures.pop()
            if lost == "false":
                return False
            raise failure
        return store(*args, **kwargs)

    monkeypatch.setattr(idempotency, "_store", fails_once)
    assert proxy.call("POST", TICKER, ITEM, on_request=request_id).status_code == 201
    assert not failures
    action = owner.get(f"{PROJECT}/requests/{request_id}").json()["action"]
    assert action["used_at"] is not None and action["used_seq"] is not None
    _refused(proxy.call("POST", TICKER, ITEM, on_request=request_id), "used")


@pytest.mark.parametrize("change", [{"trust": "admin"}, {"active": None}])
def test_a_go_counts_only_while_its_owner_still_stands(
    owner: flow.Human, proxy: Proxy, migrated: Engine, change: dict[str, Any]
) -> None:
    request_id = _go(owner, proxy, method="POST", path=TICKER, query=None, body=ITEM)
    project_id = _project(migrated)
    # The owner who said go is demoted or leaves before the proxy makes the call.
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == owner.id, t.membership.c.project_id == project_id)
            .values(change)
        )
    _refused(proxy.call("POST", TICKER, ITEM, on_request=request_id), "not_owner")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == owner.id)
            .values(trust="owner", active=True)
        )
    assert proxy.call("POST", TICKER, ITEM, on_request=request_id).status_code == 201
