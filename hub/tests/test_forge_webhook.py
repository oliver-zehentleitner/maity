"""docs/api.md §17.4: the forge webhook — its secret sealed with MAITY_SECRET_KEY, signed
deliveries as triggers for the probe, refusals that tell nobody whether a project
exists, the limits before the body, and automatic deploys."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import body as body_reader
from maity_hub import (
    forge,
    forge_webhook,
    probe,
    ratelimit,
    secretbox,
    shared_counts,
)
from maity_hub import gitlab as gitlab_client
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.net import Origin
from tests import flow
from tests.conftest import ClientFactory
from tests.test_probe import READER, REPO, TOKEN, FakeGitHub
from tests.test_ticker_merges import merged, project_id

KEY = os.urandom(32)
HOOK = "/api/v1/projects/maintainer/maity/forge/webhook"


@pytest.fixture(autouse=True)
def _limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty limits, and one window for the whole test. The tests count sixty requests and
    expect the 61st refused; on PostgreSQL the counts sit in fixed 60-s windows of the wall
    clock, and requests that straddle a window's edge let the 61st through (it counts the
    sixty only by weight). The limiter's clock and the windows' clock stand still instead,
    the windows' at the start of one, as in test_mentions (at a window start) and
    test_device_codes."""
    for limiter in (forge_webhook.VERIFIED, forge_webhook.UNVERIFIED, forge_webhook.NOBODY):
        limiter.reset()
    frozen = time.monotonic()
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(monotonic=lambda: frozen))
    window_start = datetime.now(UTC).replace(second=0, microsecond=0)  # a 60-s multiple
    monkeypatch.setattr(shared_counts, "_now", lambda: window_start)


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(
        settings,
        forge_github_token=TOKEN,
        secret_key=KEY,
        forge_instance_namespaces=frozenset({"maintainer"}),
        # gitlab.com as by default; a GitLab-named host the operator lists as another kind.
        forge_hosts=(("gitlab.com", "gitlab"), ("gitlab.corp.example", "gitea")),
    )


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(forge.Forge, "_get", lambda _self, path, **_: fake(path))
    monkeypatch.setattr(probe.Worker, "start", lambda self: None)
    return fake


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, github: FakeGitHub) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity", repository=REPO)
    return owner


def secret(owner: flow.Human) -> str:
    response = owner.post("/projects/maintainer/maity/forge/webhook/secret", {})
    assert response.status_code == 201, response.text
    value: str = response.json()["secret"]
    return value


def signature(key: str, raw: bytes) -> str:
    return "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()


def deliver(
    client: Any,
    body: Any,
    key: str | None,
    event: str = "ping",
    path: str = HOOK,
    delivery: str = "d-1",
) -> Any:
    raw = json.dumps(body).encode()
    headers = {
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery,
        "Content-Type": "application/json",
    }
    if key is not None:
        headers["X-Hub-Signature-256"] = signature(key, raw)
    return client.post(path, content=raw, headers=headers)


UNKNOWN = "/api/v1/projects/maintainer/nope/forge/webhook"


def jobs(owner: flow.Human) -> list[Any]:
    """The queued reads, each with what it carries: a merge scan as one
    `("merges", project, delivery, number)` per pull request a delivery named (or one with
    both `None`), a deployment as `("deploy", project, id, delivery)`, a report by its card."""
    worker = owner.client.app.state.probe  # type: ignore[attr-defined]
    found: list[Any] = []
    while not worker.jobs.empty():
        job = worker.jobs.get_nowait()
        carried = worker._taken(job)
        if isinstance(job, tuple) and job[0] == "merges":
            named = [("merges", job[1], d, n) for n, d in carried.items()]
            found += named or [("merges", job[1], None, None)]
        elif isinstance(job, tuple) and job[0] == "deploy":
            found.append((*job, carried))
        else:
            found.append(job)
    return found


# --- the secret ------------------------------------------------------------------------


def test_the_secret_is_answered_once_and_sealed_at_rest(
    owner: flow.Human, migrated: Engine
) -> None:
    response = owner.post("/projects/maintainer/maity/forge/webhook/secret", {})
    body = response.json()
    assert body["url"] == "https://hub.example/api/v1/projects/maintainer/maity/forge/webhook"
    view = owner.get("/projects/maintainer/maity/forge/webhook").json()
    assert view["configured"] is True and "secret" not in view
    with migrated.connect() as conn:
        row = conn.execute(select(t.forge_webhook)).one()
        changed = conn.execute(
            select(t.event).where(t.event.c.kind == "forge_webhook_changed")
        ).one()
    assert body["secret"].encode() not in row.secret_sealed
    assert (
        secretbox.open_sealed(KEY, forge_webhook.field(row.project_id), row.secret_sealed)
        == body["secret"].encode()
    )
    assert changed.audience == ["trust:owner", "trust:admin"]
    assert (
        body["secret"] not in json.dumps(changed.payload) and changed.payload["action"] == "created"
    )


def test_rotating_stops_the_old_secret(owner: flow.Human) -> None:
    old = secret(owner)
    new = secret(owner)
    assert deliver(owner.client, {}, old).status_code == 401
    assert deliver(owner.client, {}, new).status_code == 202


def test_without_the_instance_key_no_secret_is_stored(
    make_client: ClientFactory, migrated: Engine, settings: Settings, github: FakeGitHub
) -> None:
    client = make_client(secret_key=None)
    human = flow.human(lambda **_: client, migrated)
    flow.project(human, "maity", repository=REPO)
    response = human.post("/projects/maintainer/maity/forge/webhook/secret", {})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "secret_key_missing")


def test_an_agent_admin_does_not_manage_the_webhook(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner, role="admin")
    assert agent.post("/projects/maintainer/maity/forge/webhook/secret", {}).status_code == 403
    assert agent.get("/projects/maintainer/maity/forge/webhook").status_code == 403


def test_removing_the_secret_refuses_deliveries(owner: flow.Human) -> None:
    key = secret(owner)
    assert owner.delete("/projects/maintainer/maity/forge/webhook/secret").status_code == 200
    assert deliver(owner.client, {}, key).status_code == 401


# --- deliveries ------------------------------------------------------------------------


def test_refusals_look_alike_whether_the_project_exists_or_not(owner: flow.Human) -> None:
    secret(owner)
    unsigned = deliver(owner.client, {}, None)
    wrong = deliver(owner.client, {}, "not the secret")
    nobody = deliver(owner.client, {}, "x", path="/api/v1/projects/maintainer/nope/forge/webhook")
    for response in (unsigned, wrong, nobody):
        assert response.status_code == 401
        assert response.json()["error"] == {
            "code": "webhook_signature",
            "message": response.json()["error"]["message"],
            "details": {},
        }
    assert len({r.json()["error"]["message"] for r in (unsigned, wrong, nobody)}) == 1


def test_a_ping_is_accepted_and_recorded(owner: flow.Human) -> None:
    key = secret(owner)
    response = deliver(owner.client, {"zen": "hi"}, key)
    assert (response.status_code, response.json()) == (202, {})
    view = owner.get("/projects/maintainer/maity/forge/webhook").json()
    assert view["last_result"] == "ok" and view["last_delivery_at"]


def test_an_unverified_request_records_nothing(owner: flow.Human) -> None:
    secret(owner)
    deliver(owner.client, {}, "wrong")
    assert owner.get("/projects/maintainer/maity/forge/webhook").json()["last_delivery_at"] is None


def test_a_closed_pull_request_makes_the_probe_look_when_the_ticker_is_on(
    owner: flow.Human,
) -> None:
    key = secret(owner)
    body = {"action": "closed", "pull_request": {"number": 7, "merged": True}}
    assert deliver(owner.client, body, key, "pull_request").status_code == 202
    assert jobs(owner) == [], "the ticker is off: nothing is announced"
    assert owner.get("/projects/maintainer/maity/forge/webhook").json()["last_result"] == "ignored"
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    assert deliver(owner.client, body, key, "pull_request").status_code == 202
    [job] = jobs(owner)
    assert job[0] == "merges" and job[2] == "d-1"


def test_a_successful_deployment_is_announced_once_to_everyone_waking_no_one(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    key = secret(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    github.answers["/repos/acme/maity/deployments/42"] = {
        "environment": "production",
        "sha": "1cddc4d" + "0" * 33,
        "ref": "main",
    }
    github.answers["/repos/acme/maity/deployments/42/statuses?per_page=1"] = [
        {"state": "success", "log_url": "https://ci.example/run/9"}
    ]
    assert (
        deliver(
            owner.client,
            {"deployment": {"id": 42}, "deployment_status": {"state": "success"}},
            key,
            "deployment_status",
        ).status_code
        == 202
    )
    [job] = jobs(owner)
    with migrated.connect() as conn:
        pid = conn.execute(select(t.project.c.id)).scalar_one()
    assert probe.announce_deploy(migrated, READER, pid, job[2], job[3]) is True
    assert (
        probe.announce_deploy(migrated, READER, pid, job[2], job[3]) is False
    ), "one item per deploy"
    with migrated.connect() as conn:
        row = conn.execute(select(t.event).where(t.event.c.kind == "ticker")).one()
    assert row.audience == ["all"] and row.payload["reasons"] == []
    assert row.payload["text"] == "Deployed 1cddc4d to production"
    assert row.payload["origin"] == {"via": "webhook", "delivery": "d-1"}
    assert row.payload["dedupe_key"] == "deploy:production:1cddc4d" + "0" * 33


def test_a_deployment_the_queue_had_no_room_for_is_read_in_the_next_merge_round(
    owner: flow.Human, github: FakeGitHub, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deployment whose delivery finds the probe's queue full is kept, and the next merge
    round reads it and announces it as its own read would have."""
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    github.answers["/repos/acme/maity/deployments/42"] = {
        "environment": "production",
        "sha": "1cddc4d" + "0" * 33,
        "ref": "main",
    }
    github.answers["/repos/acme/maity/deployments/42/statuses?per_page=1"] = [
        {"state": "success", "log_url": "https://ci.example/run/9"}
    ]
    monkeypatch.setattr(probe, "QUEUE_MAX", 1)
    worker = probe.Worker(migrated, READER)  # never started: the test drives it
    worker.report_stored("tsk-takes-the-room")
    with migrated.connect() as conn:
        pid = conn.execute(select(t.project.c.id)).scalar_one()
    worker.deploy_now(pid, 42, "d-1")
    assert worker.jobs.qsize() == 1 and ("deploy", pid, 42) not in worker._pending
    probe.merge_sweep(migrated, READER, None, worker.kept, False)  # its kept deployments
    with migrated.connect() as conn:
        row = conn.execute(select(t.event).where(t.event.c.kind == "ticker")).one()
    assert row.payload["text"] == "Deployed 1cddc4d to production"
    assert row.payload["origin"] == {"via": "webhook", "delivery": "d-1"}
    assert worker.kept.projects() == [], "read once, then let go"


def test_a_deployment_the_forge_does_not_call_successful_writes_nothing(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    github.answers["/repos/acme/maity/deployments/43"] = {"environment": "staging", "sha": "a" * 40}
    github.answers["/repos/acme/maity/deployments/43/statuses?per_page=1"] = [{"state": "failure"}]
    with migrated.connect() as conn:
        pid = conn.execute(select(t.project.c.id)).scalar_one()
    assert probe.announce_deploy(migrated, READER, pid, 43, "d-2") is False


def test_a_body_over_one_mebibyte_is_refused(owner: flow.Human) -> None:
    key = secret(owner)
    response = deliver(owner.client, {"padding": "x" * (1024 * 1024)}, key)
    assert (response.status_code, response.json()["error"]["code"]) == (413, "payload_too_large")


def test_bad_requests_to_unknown_slugs_rate_limit_a_known_one_alike(owner: flow.Human) -> None:
    secret(owner)
    for _ in range(60):
        assert deliver(owner.client, {}, "x", path=UNKNOWN).status_code == 401
    known = deliver(owner.client, {}, "wrong")
    unknown = deliver(owner.client, {}, "x", path=UNKNOWN)
    for response in (known, unknown):
        assert response.status_code == 429 and response.json()["error"]["code"] == "rate_limited"
        assert response.headers["Retry-After"]


def test_bad_requests_to_a_known_slug_rate_limit_unknown_ones_alike(owner: flow.Human) -> None:
    secret(owner)
    for _ in range(60):
        assert deliver(owner.client, {}, "wrong").status_code == 401
    known = deliver(owner.client, {}, "wrong")
    unknown = deliver(owner.client, {}, "x", path=UNKNOWN)
    for response in (known, unknown):
        assert response.status_code == 429 and response.json()["error"]["code"] == "rate_limited"


def test_bad_requests_from_an_address_delay_a_verified_delivery_from_it_too(
    owner: flow.Human,
) -> None:
    # The accepted cost of treating every slug alike before the body (A's ruling on
    # #235): the probe catches such a delivery up on its interval.
    key = secret(owner)
    for _ in range(60):
        deliver(owner.client, {}, "x", path=UNKNOWN)
    response = deliver(owner.client, {}, key)
    assert (response.status_code, response.json()["error"]["code"]) == (429, "rate_limited")


def test_a_verified_delivery_gives_its_places_back(owner: flow.Human) -> None:
    key = secret(owner)
    for _ in range(59):
        deliver(owner.client, {}, "wrong")
    for _ in range(3):  # each takes the 60th place and gives it back
        assert deliver(owner.client, {}, key).status_code == 202
    assert deliver(owner.client, {}, "wrong").status_code == 401
    assert deliver(owner.client, {}, "wrong").status_code == 429


@pytest.mark.parametrize("known", [True, False])
def test_after_sixty_bad_requests_a_held_body_is_refused_at_once_for_every_slug(
    owner: flow.Human, migrated: Engine, known: bool
) -> None:
    # Oracle 1 of the re-check: known slugs used to hang, unknown ones to answer 429.
    secret(owner)
    forge_webhook.NOBODY.take("192.0.2.7", 60)  # held()'s address: sixty refused already
    assert held(migrated, [HOOK if known else UNKNOWN]) == ([429], 0)


@pytest.mark.parametrize("known", [True, False])
def test_sixty_held_bodies_on_one_slug_refuse_any_other_alike(
    owner: flow.Human, migrated: Engine, known: bool
) -> None:
    # Oracle 2 of the re-check: whether the held slug exists changed the 61st answer.
    secret(owner)
    slug_path = HOOK if known else UNKNOWN
    early, read = held(
        migrated, [slug_path] * 60 + ["/api/v1/projects/maintainer/random-one/forge/webhook"]
    )
    assert (early, read) == ([429], 60)


def test_a_full_slug_bucket_takes_no_place_of_the_address(
    owner: flow.Human, migrated: Engine
) -> None:
    # Refused at once on one slug, the address keeps its places for the others.
    secret(owner)
    forge_webhook.UNVERIFIED.take("maintainer/maity|192.0.2.7", 60)
    assert held(migrated, [HOOK] * 60 + [UNKNOWN]) == ([429] * 60, 1)


def test_sixty_verified_deliveries_a_minute_per_project(owner: flow.Human) -> None:
    key = secret(owner)
    for _ in range(60):
        assert deliver(owner.client, {}, key).status_code == 202
    over = deliver(owner.client, {}, key)
    assert (over.status_code, over.json()["error"]["code"]) == (429, "rate_limited")
    assert (
        owner.get("/projects/maintainer/maity/forge/webhook").json()["last_result"]
        == "rate_limited"
    )


def test_a_body_declared_too_large_or_of_no_length_is_refused_alike(owner: flow.Human) -> None:
    key = secret(owner)
    big = deliver(owner.client, {"padding": "x" * (1024 * 1024)}, key)
    big_unknown = deliver(owner.client, {"padding": "x" * (1024 * 1024)}, "x", path=UNKNOWN)

    def chunked() -> Any:
        yield b"{}"

    headers = {"X-GitHub-Event": "ping", "X-Hub-Signature-256": signature(key, b"{}")}
    unsized = owner.client.post(HOOK, content=chunked(), headers=headers)
    unsized_unknown = owner.client.post(UNKNOWN, content=chunked(), headers=headers)
    for response in (big, big_unknown, unsized, unsized_unknown):
        assert (response.status_code, response.json()["error"]["code"]) == (
            413,
            "payload_too_large",
        )


def held(migrated: Engine, paths: list[str]) -> tuple[list[int], int]:
    """One request to each of `paths`, in order, from one address, their bodies held
    back: the statuses of those answered before any body came, and how many began to
    read theirs."""
    read = 0

    async def run() -> list[int]:
        release = asyncio.Event()

        async def receive() -> dict[str, Any]:
            nonlocal read
            read += 1
            await release.wait()
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(_message: Any) -> None:
            return None

        def scope(path: str) -> dict[str, Any]:
            return {
                "type": "http",
                "method": "POST",
                "path": path,
                "headers": [(b"content-length", b"2"), (b"x-hub-signature-256", b"sha256=0")],
                "state": {"origin": Origin("192.0.2.7", "https")},
            }

        tasks = []
        for path in paths:  # one after the other, so the buckets fill in this order
            tasks.append(
                asyncio.create_task(forge_webhook.handle(scope(path), receive, send, migrated, KEY))
            )
            await asyncio.sleep(0)
        for _ in range(500):  # every task at its body or answered, at most five seconds
            if read + sum(task.done() for task in tasks) >= len(paths):
                break
            await asyncio.sleep(0.01)
        early = [task.result() for task in tasks if task.done()]
        release.set()
        await asyncio.gather(*tasks)
        return early

    return asyncio.run(run()), read


def test_parallel_requests_read_at_most_sixty_bodies_per_project_and_address(
    owner: flow.Human, migrated: Engine
) -> None:
    secret(owner)
    assert held(migrated, [HOOK] * 61) == ([429], 60), "the 61st is refused before its body"


def test_a_held_back_body_hangs_alike_for_every_slug(owner: flow.Human, migrated: Engine) -> None:
    # One request each: neither is answered before its body comes (A's ruling on #235).
    secret(owner)
    assert held(migrated, [HOOK]) == ([], 1)
    assert held(migrated, [UNKNOWN]) == ([], 1)


def test_a_body_that_does_not_arrive_in_time_is_request_timeout_alike_for_every_slug(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret(owner)
    monkeypatch.setattr(body_reader, "BODY_SECONDS", 0.05)

    async def never() -> dict[str, Any]:
        await asyncio.sleep(5)
        return {"type": "http.request", "body": b"{}", "more_body": False}

    def deliver(path: str) -> tuple[int, Any]:
        sent: list[Any] = []

        async def send(message: Any) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": [(b"content-length", b"2"), (b"x-hub-signature-256", b"sha256=0")],
            "state": {"origin": Origin("192.0.2.8", "https")},
        }
        status = asyncio.run(forge_webhook.handle(scope, never, send, migrated, KEY))
        return status, dict(sent[0]["headers"])

    for path in (HOOK, UNKNOWN):
        status, headers = deliver(path)
        assert (status, headers[b"maity-error"], headers[b"connection"]) == (
            408,
            b"request_timeout",
            b"close",
        ), path


def test_parallel_requests_to_unknown_slugs_read_at_most_sixty_bodies_per_address(
    owner: flow.Human, migrated: Engine
) -> None:
    assert held(migrated, [UNKNOWN] * 61) == ([429], 60)


def test_a_body_nested_too_deep_is_invalid(owner: flow.Human) -> None:
    key = secret(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    raw = b"[" * 100_000 + b"]" * 100_000
    headers = {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": signature(key, raw)}
    response = owner.client.post(HOOK, content=raw, headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid")


def test_an_unrelated_event_is_ignored(owner: flow.Human) -> None:
    key = secret(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    body = {"action": "closed", "pull_request": {"number": 7}, "deployment": {"id": 4}}
    for event in ("push", "pull_request_review", "deployment"):
        assert deliver(owner.client, body, key, event).status_code == 202
    assert deliver(owner.client, {"action": "opened"}, key, "pull_request").status_code == 202
    assert deliver(owner.client, {"deployment": {"id": "4"}}, key, "deployment_status")
    assert jobs(owner) == []
    assert owner.get("/projects/maintainer/maity/forge/webhook").json()["last_result"] == "ignored"


def test_a_signed_body_that_is_not_an_object_is_invalid_in_the_envelope(
    owner: flow.Human,
) -> None:
    key = secret(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    for body in ([1], "text", 7):
        response = deliver(owner.client, body, key, "pull_request")
        assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid")
    response = deliver(owner.client, {"pull_request": [1], "action": "closed"}, key, "pull_request")
    assert response.status_code == 202
    [job] = jobs(owner)
    assert job[3] is None


def test_two_signature_headers_are_refused(owner: flow.Human) -> None:
    key = secret(owner)
    raw = b"{}"
    headers = [
        ("X-GitHub-Event", "ping"),
        ("X-Hub-Signature-256", signature(key, raw)),
        ("X-Hub-Signature-256", "sha256=" + "0" * 64),
    ]
    assert owner.client.post(HOOK, content=raw, headers=headers).status_code == 401
    assert owner.client.post(HOOK, content=raw, headers=headers[:2]).status_code == 202


def test_a_delivery_id_is_kept_only_in_its_shape(owner: flow.Human) -> None:
    key = secret(owner)
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    body = {"action": "closed", "pull_request": {"number": 7}}
    for given, kept in (
        ("72d3162e-cc78-11e3-81ab-4c9367dc0958", "72d3162e-cc78-11e3-81ab-4c9367dc0958"),
        ("x" * 20_000, None),
        ("x" * 65, None),
        ("a b", None),
    ):
        assert deliver(owner.client, body, key, "pull_request", delivery=given).status_code == 202
        assert [job[2] for job in jobs(owner)] == [kept]


def test_the_secret_appears_in_no_log(owner: flow.Human, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    key = secret(owner)
    deliver(owner.client, {}, key)
    deliver(owner.client, {}, "wrong")
    owner.get("/projects/maintainer/maity/forge/webhook")
    assert caplog.records
    assert not [r for r in caplog.records if key in r.getMessage()]


def test_only_the_named_merge_carries_the_delivery(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    merged(github, 7, [])
    merged(github, 8, [])
    assert probe.announce_merges(migrated, READER, project_id(migrated), "d-1", 7) == 2
    with migrated.connect() as conn:
        rows = conn.execute(select(t.event).where(t.event.c.kind == "ticker")).all()
    origins = {row.payload["merge"]["pr"]: row.payload["origin"] for row in rows}
    assert origins == {
        7: {"via": "webhook", "delivery": "d-1"},
        8: {"via": "probe", "delivery": None},
    }


def test_a_deployment_out_of_bounds_writes_nothing(
    owner: flow.Human, github: FakeGitHub, migrated: Engine
) -> None:
    owner.patch("/projects/maintainer/maity", {"settings": {"ticker": {"enabled": True}}})
    ok = [{"state": "success"}]
    cases = {
        50: {"environment": "e" * 65, "sha": "a" * 40},
        51: {"environment": "production", "sha": "not a sha"},
        52: {"environment": "production", "sha": "a" * 39},
    }
    for number, found in cases.items():
        github.answers[f"/repos/acme/maity/deployments/{number}"] = found
        github.answers[f"/repos/acme/maity/deployments/{number}/statuses?per_page=1"] = ok
        assert probe.announce_deploy(migrated, READER, project_id(migrated), number, None) is False
    github.answers["/repos/acme/maity/deployments/53"] = {"environment": "e" * 64, "sha": "b" * 64}
    github.answers["/repos/acme/maity/deployments/53/statuses?per_page=1"] = [
        {"state": "success", "log_url": "javascript:alert(1)"}
    ]
    assert probe.announce_deploy(migrated, READER, project_id(migrated), 53, None) is True
    with migrated.connect() as conn:
        row = conn.execute(select(t.event).where(t.event.c.kind == "ticker")).one()
    assert row.subject_id == "e" * 64 + "@" + "b" * 64
    assert row.payload["url"] is None and row.payload["deploy"]["log_url"] is None


def test_a_secret_the_key_does_not_open_counts_as_not_set(
    owner: flow.Human, migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    secret(owner)
    assert owner.get("/projects/maintainer/maity/forge/webhook").json()["configured"] is True
    assert forge_webhook.check_secrets(migrated, KEY) == 0
    assert forge_webhook.check_secrets(migrated, os.urandom(32)) == 1
    assert forge_webhook.check_secrets(migrated, None) == 1
    assert any("cannot be opened (maity)" in r.getMessage() for r in caplog.records)
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_webhook).values(
                secret_sealed=secretbox.seal(KEY, forge_webhook.field("prj-other"), b"x")
            )
        )
    view = owner.get("/projects/maintainer/maity/forge/webhook").json()
    assert view["configured"] is False, "a secret copied from another project's row"


def test_a_sealed_value_opens_only_with_its_key_and_field() -> None:
    sealed = secretbox.seal(KEY, "a", b"secret")
    again = secretbox.seal(KEY, "a", b"secret")
    assert sealed[: secretbox.NONCE_BYTES] != again[: secretbox.NONCE_BYTES]
    assert sealed != again
    assert secretbox.open_sealed(KEY, "a", sealed) == b"secret"
    for key, name in ((KEY, "b"), (os.urandom(32), "a")):
        with pytest.raises(secretbox.SealedError):
            secretbox.open_sealed(key, name, sealed)


def test_a_secret_the_key_cannot_open_fails_loud(
    owner: flow.Human, migrated: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    key = secret(owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.forge_webhook).values(
                secret_sealed=secretbox.seal(os.urandom(32), forge_webhook.FIELD, b"x")
            )
        )
    assert deliver(owner.client, {}, key).status_code == 401
    assert any("does not open" in r.getMessage() for r in caplog.records)


def test_a_bad_instance_key_stops_the_hub() -> None:
    from maity_hub.config import ConfigError

    with pytest.raises(ConfigError):
        Settings.from_env({"MAITY_SECRET_KEY": "dG9vIHNob3J0"})


# --- GitLab deliveries (§17.4.1) ---------------------------------------------------------

LAB = "https://gitlab.com/Acme/Lab"
LAB_HOOK = "/api/v1/projects/maintainer/lab/forge/webhook"
UUID = "0a1b2c3d-4e5f-6a7b-8c9d-0e1f2a3b4c5d"


def hook_secret(owner: flow.Human, slug: str) -> str:
    response = owner.post(f"/projects/maintainer/{slug}/forge/webhook/secret", {})
    assert response.status_code == 201, response.text
    value: str = response.json()["secret"]
    return value


def gitlab(
    client: Any,
    body: Any,
    token: str | None,
    event: str = "Merge Request Hook",
    path: str = LAB_HOOK,
    uuid: str = UUID,
    extra: tuple[tuple[str, str], ...] = (),
) -> Any:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    headers = [
        ("X-Gitlab-Event", event),
        ("X-Gitlab-Event-UUID", uuid),
        ("Content-Type", "application/json"),
    ]
    if token is not None:
        headers.append(("X-Gitlab-Token", token))
    return client.post(path, content=raw, headers=[*headers, *extra])


def mr(action: str, iid: Any = 5, url: Any = LAB, **attributes: Any) -> dict[str, Any]:
    project = {} if url is None else {"web_url": url}
    return {
        "object_kind": "merge_request",
        "project": project,
        "object_attributes": {"iid": iid, "action": action, **attributes},
    }


def deployment(status: str = "success", deployment_id: Any = 11, url: str = LAB) -> dict[str, Any]:
    return {
        "object_kind": "deployment",
        "status": status,
        "deployment_id": deployment_id,
        "project": {"web_url": url},
    }


def pid_of(migrated: Engine, slug: str) -> str:
    with migrated.connect() as conn:
        found: str = conn.execute(
            select(t.project.c.id).where(t.project.c.slug == slug)
        ).scalar_one()
    return found


def last_result(owner: flow.Human, slug: str = "lab") -> Any:
    return owner.get(f"/projects/maintainer/{slug}/forge/webhook").json()["last_result"]


def ticker_on(owner: flow.Human, slug: str = "lab") -> None:
    response = owner.patch(
        f"/projects/maintainer/{slug}", {"settings": {"ticker": {"enabled": True}}}
    )
    assert response.status_code == 200, response.text


def card_naming(owner: flow.Human, migrated: Engine, number: int) -> str:
    """A card of the GitLab project whose current report names merge request `number`."""
    card = owner.post("/projects/maintainer/lab/tasks", {"title": "A merge request"}).json()
    with migrated.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card["id"])
            .values(report={"pr": {"number": number}})
        )
    card_id: str = card["id"]
    return card_id


@pytest.fixture
def lab(owner: flow.Human) -> str:
    """A GitLab project (gitlab.com is on the read list) with a webhook secret."""
    flow.project(owner, "lab", repository={"url": LAB, "default_branch": "main"})
    return hook_secret(owner, "lab")


def confirm(migrated: Engine, by: str | None, confirmed: bool = True) -> None:
    """The lab project's repository confirmed (§11.4) by `by`, or not."""
    with migrated.begin() as conn:
        conn.execute(
            update(t.project)
            .where(t.project.c.slug == "lab")
            .values(repository_owner_confirmed=confirmed, repository_confirmed_by=by)
        )


@pytest.fixture
def granted(owner: flow.Human, lab: str, migrated: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project's grant (§17.4.1), as `grant_token` stores it."""
    grant_token(owner, migrated, monkeypatch)


def grant_token(
    owner: flow.Human, migrated: Engine, monkeypatch: pytest.MonkeyPatch, url: str = LAB
) -> None:
    """A project token stored through `PUT …/forge/token` for `url`, the URL the project
    carries, with GitLab's check answered by a stand-in, and the repository confirmed by its
    setter."""
    answer = gitlab_client.TokenRead(
        scopes=("read_api",),
        expires_at=date(2027, 6, 30),
        active=True,
        kind="project",
        token_project_id=4711,
        project_id=4711,
        access_level=20,
    )
    monkeypatch.setattr(gitlab_client, "read_token", lambda _host, _path, _token, _hosts: answer)
    response = owner.client.put(
        "/api/v1/projects/maintainer/lab/forge/token",
        json={"token": "glpat-the-lab-token", "url": url},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert response.status_code == 200, response.text
    confirm(migrated, owner.id)


def test_a_gitlab_token_missing_wrong_repeated_or_beside_a_signature_is_refused(
    owner: flow.Human, lab: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    compared: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        compared.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    body = mr("merge")
    refused = [
        gitlab(owner.client, body, None),
        gitlab(owner.client, body, "not the secret"),
        gitlab(owner.client, body, lab, extra=(("X-Gitlab-Token", lab),)),
        gitlab(owner.client, body, lab, extra=(("X-Hub-Signature-256", signature(lab, b"{}")),)),
        gitlab(owner.client, body, lab, path="/api/v1/projects/maintainer/nope/forge/webhook"),
    ]
    for response in refused:
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "webhook_signature"
        assert response.json()["error"]["details"] == {}
    assert len({r.json()["error"]["message"] for r in refused}) == 1
    assert (b"not the secret", lab.encode()) in compared, "compared in constant time"
    view = owner.get("/projects/maintainer/lab/forge/webhook").json()
    assert view["last_delivery_at"] is None, "an unverified request records nothing"


@pytest.mark.parametrize(
    ("repository", "reason"),
    [
        ("https://github.com/acme/other", "forge_not_gitlab"),
        ("https://codeberg.org/acme/other", "forge_not_gitlab"),
        ("https://gitlab.corp.example/acme/other", "forge_not_gitlab"),  # listed as gitea
        ("https://gitlab.unlisted.example/acme/other", "host_not_listed"),
        (None, "forge_not_gitlab"),
    ],
)
def test_a_gitlab_delivery_to_a_project_not_read_as_gitlab_is_refused_before_its_body(
    owner: flow.Human, repository: str | None, reason: str
) -> None:
    body = {} if repository is None else {"repository": {"url": repository}}
    flow.project(owner, "other", **body)
    key = hook_secret(owner, "other")
    path = "/api/v1/projects/maintainer/other/forge/webhook"
    for raw in (b"not json at all", json.dumps(mr("merge")).encode()):
        response = gitlab(owner.client, raw, key, path=path)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "probe_not_configured"
        assert response.json()["error"]["details"] == {"reason": reason}
    assert last_result(owner, "other") == "not_read"


def test_a_github_delivery_to_a_gitlab_project_is_forge_not_github(
    owner: flow.Human, lab: str, granted: None
) -> None:
    for body in ({"zen": "hi"}, "not an object"):
        response = deliver(owner.client, body, lab, path=LAB_HOOK)
        assert response.status_code == 409
        assert response.json()["error"]["details"] == {"reason": "forge_not_github"}
    raw = b"not json"
    headers = {"X-GitHub-Event": "ping", "X-Hub-Signature-256": signature(lab, raw)}
    assert owner.client.post(LAB_HOOK, content=raw, headers=headers).status_code == 409
    assert last_result(owner) == "not_read"
    assert jobs(owner) == []


def test_a_refused_gitlab_delivery_counts_against_the_projects_limit(
    owner: flow.Human, lab: str
) -> None:
    for _ in range(60):
        assert deliver(owner.client, {}, lab, path=LAB_HOOK).status_code == 409
    assert deliver(owner.client, {}, lab, path=LAB_HOOK).status_code == 429


def test_a_verified_gitlab_body_that_is_not_an_object_is_invalid(
    owner: flow.Human, lab: str, granted: None
) -> None:
    for raw in (b"[1]", b"not json", b"[" * 100_000 + b"]" * 100_000):
        response = gitlab(owner.client, raw, lab)
        assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid")


@pytest.mark.parametrize(
    "url",
    [
        None,  # missing
        7,
        "gitlab.com/acme/lab",
        "https://gitlab.com/acme",
        "https://gitlab.com/acme/lab.GIT",  # §6.1 drops only a lower-case `.git`
        "http://gitlab.com/acme/lab",
        "https://gitlab.com/acme/other",
        "https://gitlab.com/acme/lab/sub",
        "https://gitlab.example.org/acme/lab",
    ],
)
def test_a_body_naming_no_or_another_project_is_ignored(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, url: Any
) -> None:
    ticker_on(owner)
    card_naming(owner, migrated, 5)
    response = gitlab(owner.client, mr("merge", url=url), lab)
    assert (response.status_code, response.json()) == (202, {})
    assert jobs(owner) == [], "no read for a body that names another project"
    assert last_result(owner) == "ignored"


@pytest.mark.parametrize(
    "url",
    [
        "https://gitlab.com/Acme/Lab",
        "https://gitlab.com/acme/lab",
        "https://GitLab.com/ACME/LAB",
        "https://gitlab.com/Acme/Lab.git",
        "https://gitlab.com/Acme/Lab/",
        "https://gitlab.com/acme/lab.git/",
        "HTTPS://GITLAB.COM/acme/Lab",
    ],
)
def test_the_projects_url_matches_as_stored_its_path_ignoring_case(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, url: str
) -> None:
    ticker_on(owner)
    response = gitlab(owner.client, mr("merge", url=url), lab)
    assert response.status_code == 202
    assert jobs(owner) == [("merges", pid_of(migrated, "lab"), UUID, 5)]
    assert last_result(owner) == "ok"


def test_without_a_grant_a_gitlab_delivery_reads_nothing(
    owner: flow.Human, lab: str, migrated: Engine
) -> None:
    ticker_on(owner)
    card_naming(owner, migrated, 5)
    for body, event in ((mr("merge"), "Merge Request Hook"), (deployment(), "Deployment Hook")):
        assert gitlab(owner.client, body, lab, event).status_code == 202
    assert jobs(owner) == []
    assert last_result(owner) == "ignored"


def test_without_a_grant_a_body_that_is_not_an_object_is_ignored_not_invalid(
    owner: flow.Human, lab: str, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for raw in (b"[1]", b"not json"):
        response = gitlab(owner.client, raw, lab)
        assert (response.status_code, response.json()) == (202, {})
    assert jobs(owner) == []
    assert last_result(owner) == "ignored"
    grant_token(owner, migrated, monkeypatch)
    response = gitlab(owner.client, b"[1]", lab)
    assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid")
    assert jobs(owner) == []


@pytest.mark.parametrize(
    "legacy",
    [
        "https://gitlab.com/Acme/Lab/",
        "https://gitlab.com/Acme/Lab.git",
        "https://GitLab.com/Acme/Lab",
    ],
    ids=["trailing slash", "dot git", "upper-case host"],
)
def test_a_url_stored_before_normalisation_still_matches_the_body(
    owner: flow.Human,
    lab: str,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    legacy: str,
) -> None:
    # A row from before §6.1's normalisation keeps its spelling; card 3's store grants it.
    with migrated.begin() as conn:
        conn.execute(
            update(t.project).where(t.project.c.slug == "lab").values(repository_url=legacy)
        )
    grant_token(owner, migrated, monkeypatch, url=legacy)
    ticker_on(owner)
    for given in ("https://gitlab.com/acme/lab", legacy):
        assert gitlab(owner.client, mr("merge", url=given), lab).status_code == 202
        assert jobs(owner) == [("merges", pid_of(migrated, "lab"), UUID, 5)]
    assert gitlab(owner.client, mr("merge", url="https://gitlab.com/acme/other"), lab)
    assert jobs(owner) == []


@pytest.mark.parametrize("number", [0, -3])
def test_an_iid_or_deployment_id_below_one_reads_nothing(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, number: int
) -> None:
    ticker_on(owner)
    card_naming(owner, migrated, number)
    for body, event in (
        (mr("merge", iid=number), "Merge Request Hook"),
        (mr("close", iid=number), "Merge Request Hook"),
        (deployment(deployment_id=number), "Deployment Hook"),
    ):
        response = gitlab(owner.client, body, lab, event)
        assert (response.status_code, response.json()) == (202, {})
    assert jobs(owner) == []
    assert last_result(owner) == "ignored"


def test_an_update_whose_oldrev_is_blank_pushed_nothing(
    owner: flow.Human, lab: str, granted: None, migrated: Engine
) -> None:
    card_naming(owner, migrated, 5)
    for oldrev in ("", "   ", "\t"):
        assert gitlab(owner.client, mr("update", oldrev=oldrev), lab).status_code == 202
    assert jobs(owner) == []


def test_the_grant_is_decided_on_the_project_as_it_is_after_the_body(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticker_on(owner)
    card_naming(owner, migrated, 5)
    looked_up = forge_webhook._lookup

    def confirmation_cleared_after_the_lookup(*args: Any) -> Any:
        found = looked_up(*args)
        confirm(migrated, None, confirmed=False)  # as an owner's demotion clears it (§6.26)
        return found

    monkeypatch.setattr(forge_webhook, "_lookup", confirmation_cleared_after_the_lookup)
    response = gitlab(owner.client, mr("merge"), lab)
    assert (response.status_code, response.json()) == (202, {})
    assert jobs(owner) == [], "the stale row's confirmation admits no read"
    assert last_result(owner) == "ignored"


def test_a_stored_token_reads_only_while_the_store_grants_it(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, make_client: ClientFactory
) -> None:
    ticker_on(owner)
    pid = pid_of(migrated, "lab")
    assert gitlab(owner.client, mr("merge"), lab).status_code == 202
    assert jobs(owner) == [("merges", pid, UUID, 5)], "a granted token reads"
    other = flow.human(make_client, migrated, "colleague")
    for confirmed_by, confirmed in ((None, False), (other.id, True)):
        confirm(migrated, confirmed_by, confirmed)
        assert gitlab(owner.client, mr("merge"), lab).status_code == 202
        assert jobs(owner) == [], "unconfirmed, or confirmed by another than its setter"
    confirm(migrated, owner.id)
    with migrated.begin() as conn:
        conn.execute(update(t.forge_project_token).values(last_result="rejected"))
    assert gitlab(owner.client, mr("merge"), lab).status_code == 202
    assert jobs(owner) == [], "a token GitLab refused"
    assert last_result(owner) == "ignored"


def test_a_queued_card_read_asks_the_grant_again_before_every_gitlab_request(
    owner: flow.Human,
    lab: str,
    granted: None,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§17.4.1 "The grant": the intake decided the grant when it queued the card's read; the
    read itself does not rely on that. The token is removed while GitLab answers the read's
    first request: no further request is sent, and the report stays unobserved."""
    from maity_hub import outbound

    card = card_naming(owner, migrated, 5)
    with migrated.begin() as conn:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card)
            .values(report={"pr": {"number": 5, "head": "a" * 40}, "pr_status": "found"})
        )
    assert gitlab(owner.client, mr("close"), lab).status_code == 202
    assert jobs(owner) == [card], "the intake queued the card's read with the grant it saw"
    sent: list[str] = []

    def gitlab_answers(url: str, **kwargs: Any) -> outbound.Answer:
        assert kwargs["headers"]["PRIVATE-TOKEN"] == "glpat-the-lab-token"
        sent.append(url.split("/api/v4", 1)[1])
        with migrated.begin() as conn:  # removed while GitLab answers
            conn.execute(t.forge_project_token.delete())
        body = {"id": 1, "path_with_namespace": "Acme/Lab", "visibility": "private"}
        return outbound.Answer(200, {}, json.dumps(body).encode())

    monkeypatch.setattr(outbound, "read", gitlab_answers)
    worker = owner.client.app.state.probe  # type: ignore[attr-defined]
    with pytest.raises(forge.NotCoveredError) as refused:  # the queued job, as the worker runs it
        probe.observe_report(migrated, worker.fg, card, 0)
    assert refused.value.reason == "no_grant"
    assert sent == ["/projects/Acme%2FLab"]
    with migrated.connect() as conn:
        report = conn.execute(select(t.card.c.report).where(t.card.c.id == card)).scalar_one()
    assert report.get("observed") is None


def test_a_merge_is_read_when_the_ticker_is_on_or_a_card_names_it(
    owner: flow.Human, lab: str, granted: None, migrated: Engine
) -> None:
    pid = pid_of(migrated, "lab")
    assert gitlab(owner.client, mr("merge"), lab).status_code == 202
    assert jobs(owner) == [], "the ticker is off and no card names it: nothing is read"
    assert last_result(owner) == "ignored"
    card = card_naming(owner, migrated, 5)
    assert gitlab(owner.client, mr("merge"), lab).status_code == 202
    assert jobs(owner) == [card], "the ticker is off: only the card is read again"
    ticker_on(owner)
    assert gitlab(owner.client, mr("merge"), lab).status_code == 202
    assert jobs(owner) == [("merges", pid, UUID, 5), card]
    assert gitlab(owner.client, mr("merge", iid=6), lab).status_code == 202
    assert jobs(owner) == [("merges", pid, UUID, 6)], "no card names 6"
    assert last_result(owner) == "ok"


@pytest.mark.parametrize(
    "body",
    [mr("close"), mr("update", oldrev="a" * 40)],
    ids=["close", "update with new commits"],
)
def test_a_close_or_a_push_is_read_only_for_a_card_that_names_it(
    owner: flow.Human, lab: str, granted: None, migrated: Engine, body: dict[str, Any]
) -> None:
    ticker_on(owner)
    assert gitlab(owner.client, body, lab).status_code == 202
    assert jobs(owner) == [], "no card names it: nothing is read, ticker or not"
    assert last_result(owner) == "ignored"
    card = card_naming(owner, migrated, 5)
    card_naming(owner, migrated, 9)
    assert gitlab(owner.client, body, lab).status_code == 202
    assert jobs(owner) == [card]
    assert last_result(owner) == "ok"


def test_other_merge_request_actions_and_events_are_ignored(
    owner: flow.Human, lab: str, granted: None, migrated: Engine
) -> None:
    ticker_on(owner)
    card_naming(owner, migrated, 5)
    for body, event in (
        (mr("update"), "Merge Request Hook"),  # no new commits: a title or a label
        (mr("update", oldrev=""), "Merge Request Hook"),
        (mr("open"), "Merge Request Hook"),
        (mr("approved"), "Merge Request Hook"),
        (mr("merge", iid="5"), "Merge Request Hook"),
        (mr("merge", iid=True), "Merge Request Hook"),
        ({**mr("merge"), "object_kind": "deployment"}, "Merge Request Hook"),
        (mr("merge"), "Deployment Hook"),
        (mr("merge"), "Pipeline Hook"),
        ({**mr("merge"), "object_kind": "push"}, "Push Hook"),
        (mr("merge"), "merge request hook"),
    ):
        response = gitlab(owner.client, body, lab, event)
        assert (response.status_code, response.json()) == (202, {})
    assert jobs(owner) == []
    assert last_result(owner) == "ignored"


def test_a_successful_gitlab_deployment_is_read_with_the_ticker_on(
    owner: flow.Human, lab: str, granted: None, migrated: Engine
) -> None:
    assert gitlab(owner.client, deployment(), lab, "Deployment Hook").status_code == 202
    assert jobs(owner) == [], "the deploy item needs the ticker"
    ticker_on(owner)
    for body in (deployment("failed"), deployment("running"), deployment(deployment_id="11")):
        assert gitlab(owner.client, body, lab, "Deployment Hook").status_code == 202
    assert jobs(owner) == []
    assert gitlab(owner.client, deployment(), lab, "Deployment Hook").status_code == 202
    assert jobs(owner) == [("deploy", pid_of(migrated, "lab"), 11, UUID)]
    assert last_result(owner) == "ok"


@pytest.mark.parametrize(
    ("given", "kept"),
    [(UUID, UUID), ("x" * 64, "x" * 64), ("x" * 65, None), ("a b", None)],
)
def test_the_event_uuid_is_kept_as_the_delivery_only_in_its_shape(
    owner: flow.Human, lab: str, granted: None, given: str, kept: str | None
) -> None:
    ticker_on(owner)
    assert gitlab(owner.client, mr("merge"), lab, uuid=given).status_code == 202
    assert [job[2] for job in jobs(owner)] == [kept]


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("https://gitlab.com/acme/lab/-/jobs/1", True),
        ("https://GITLAB.com/acme/lab/-/jobs/1", True),
        ("https://gitlab.com", True),
        ("http://gitlab.com/acme/lab/-/jobs/1", False),
        ("https://gitlab.com/" + "x" * 2030, False),  # 2049 characters
        ("https://ci.example/acme/lab/-/jobs/1", False),
        ("https://gitlab.com.evil.example/acme/lab/-/jobs/1", False),
        ("https://user@gitlab.com/acme/lab/-/jobs/1", False),
        ("https://gitlab.com:8443/acme/lab/-/jobs/1", False),
        ("javascript:alert(1)", False),
        (None, False),
        (7, False),
    ],
)
def test_a_gitlab_log_url_is_kept_only_https_bounded_and_on_the_projects_host(
    value: Any, kept: bool
) -> None:
    assert forge_webhook.gitlab_log_url(value, LAB) == (value if kept else None)
    assert forge_webhook.gitlab_log_url("https://gitlab.com/" + "x" * 2029, LAB) is not None


def test_a_log_url_host_is_compared_in_ascii_and_never_against_no_host() -> None:
    kde = "https://gitlab.kde.org/acme/lab"
    assert forge_webhook.gitlab_log_url("https://gitlab.kde.org/acme/lab/-/jobs/1", kde)
    # U+212A KELVIN SIGN folds to "k" under str.lower: another host all the same.
    kelvin = "https://gitlab.Kde.org/acme/lab/-/jobs/1"
    assert forge_webhook.gitlab_log_url(kelvin, kde) is None
    assert (
        forge_webhook.gitlab_log_url("https://gitlab.kde.org/x", "https://gitlab.Kde.org/a/b")
        is None
    )
    # A malformed stored URL that names no host matches no log URL, an empty authority neither.
    assert forge_webhook.gitlab_log_url("https:///acme/lab/-/jobs/1", "https:///acme/lab") is None
    assert forge_webhook.gitlab_log_url("https://gitlab.com/x", "https:///acme/lab") is None
