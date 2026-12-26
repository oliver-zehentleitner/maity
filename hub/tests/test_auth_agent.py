"""docs/api.md §2.2, §2.4, §2.5: agent credentials, side effects, forwarded headers."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update
from sqlalchemy.exc import OperationalError

from maity_hub import avatar_generated, avatars, clock, image_tools, middleware
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.auth.caller import RequestFacts, attachment_in, authenticate, settle_in_project
from maity_hub.ids import new_id
from maity_hub.net import Origin
from tests import factory, flow, statements
from tests.conftest import ClientFactory


@pytest.fixture
def agent(migrated: Engine) -> factory.Agent:
    project_id = factory.project(migrated, "maity")
    owner = factory.human(migrated, "maintainer")
    factory.membership(migrated, project_id, human_id=owner)
    return factory.agent(migrated, project_id, owner)


def bearer(agent: factory.Agent) -> dict[str, str]:
    return {"Authorization": f"Bearer {agent.value}"}


def signed(
    agent: factory.Credentialed,
    method: str,
    path: str,
    query: str = "",
    body: bytes = b"",
    *,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """What the CLI sends, built from the contract's description alone (§2.2)."""
    secret = agent.value.split(".")[2]
    key = hashlib.sha256(secret.encode()).digest()
    timestamp_text = str(timestamp if timestamp is not None else int(clock.now().timestamp()))
    nonce = nonce or secrets.token_urlsafe(16)
    canonical = "\n".join(
        [
            "MAITY-HMAC-V1",
            method,
            path,
            query,
            timestamp_text,
            nonce,
            hashlib.sha256(body).hexdigest(),
        ]
    )
    return {
        "Authorization": f"Maity-HMAC {agent.credential_id}",
        "Maity-Timestamp": timestamp_text,
        "Maity-Nonce": nonce,
        "Maity-Signature": hmac.new(key, canonical.encode(), "sha256").hexdigest(),
    }


# --- bearer ---------------------------------------------------------------------------


def test_bearer_over_tls_answers_the_agents_me(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    response = make_client().get("/api/v1/me", headers=bearer(agent))
    assert response.status_code == 200
    body = response.json()
    assert body["member"] == {
        "id": agent.agent_id,
        "kind": "agent",
        "handle": agent.agent_id,
        "aliases": [],
        "name": f"maintainer/{agent.agent_id}",  # the global name (§6.3)
        "display_name": f"Agent {agent.agent_id}",
        # no upload: the hub's generated picture (§6.10)
        "avatar_url": avatars.url_of(
            agent.agent_id, image_tools.etag(avatar_generated.draw(agent.agent_id))
        ),
        "owner_id": agent.owner_id,
        "instance": agent.instance,  # the calling instance (§5.1, §6.17)
        "avatar_source": "generated",
        "avatar_motif": None,
    }
    assert body["projects"][0]["id"].startswith("prj-")  # its fixed id (§5.1, §6.25)
    assert [{k: v for k, v in p.items() if k != "id"} for p in body["projects"]] == [
        {
            "slug": "maity",
            "full_name": "maintainer/maity",
            "name": "Project maity",
            "state": "build",
            "trust": "member",
            "role": "coder",
            "logo": {"available": False, "etag": None},
            # the membership's and the instance's there (§5.1, §6.17)
            "isolated": None,
            "paused": None,
            "dormant": None,
            # its own resolved identity (§11.8): no credential, no repository, so all null
            "forge_identity": {
                "credential": None,
                "forge": None,
                "host": None,
                "login": None,
                "status": None,
                "source": "none",
            },
        }
    ]
    assert "open_requests" not in body["projects"][0]


def test_bearer_over_plain_http_off_loopback_is_insecure_transport(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    response = make_client(base_url="http://hub.example").get("/api/v1/me", headers=bearer(agent))
    assert response.status_code == 403
    assert response.headers["Maity-Error"] == "insecure_transport"


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1"])
def test_bearer_over_plain_http_on_loopback_is_fine(
    make_client: ClientFactory, agent: factory.Agent, peer: str
) -> None:
    client = make_client(base_url="http://localhost:8080", peer=peer)
    assert client.get("/api/v1/me", headers=bearer(agent)).status_code == 200


def test_plain_http_mode_accepts_bearer_from_anywhere(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client(base_url="http://hub.lan", allow_plain_http=True)
    assert client.get("/api/v1/me", headers=bearer(agent)).status_code == 200


@pytest.mark.parametrize(
    "value",
    [
        "mty1.crd-nobody.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "not-a-credential",
    ],
)
def test_an_unknown_bearer_is_unauthenticated(make_client: ClientFactory, value: str) -> None:
    # Sent in the header, never in a body: the payload filter would refuse it first.
    response = make_client().get("/api/v1/me", headers={"Authorization": f"Bearer {value}"})
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "unauthenticated"


def test_a_wrong_secret_is_unauthenticated(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    forged = f"mty1.{agent.credential_id}.{'C' * 43}"
    response = make_client().get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.headers["Maity-Error"] == "unauthenticated"


def test_a_revoked_credential_says_so(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    with migrated.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(revoked_at=clock.now(), revoked_reason="by_owner")
        )
    response = make_client().get("/api/v1/me", headers=bearer(agent))
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "credential_revoked"
    assert response.json()["error"]["details"] == {"reason": "by_owner"}


def test_the_header_authenticates_when_a_cookie_is_present_too(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client()
    client.cookies.set("maity_session", "whatever", domain="hub.example")
    response = client.get("/api/v1/me", headers=bearer(agent))
    assert response.json()["member"]["kind"] == "agent"


# --- signed -------------------------------------------------------------------------------


def test_a_signed_request_authenticates_over_plain_http(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client(base_url="http://hub.example")
    response = client.get("/api/v1/me", headers=signed(agent, "GET", "/api/v1/me"))
    assert response.status_code == 200, response.text
    assert response.json()["member"]["id"] == agent.agent_id


def test_the_signature_covers_the_canonical_query(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    # Sent as b=2&a=x%20y&a=1; signed as a=x%20y&a=1&b=2: sorted by key, repeats in order.
    headers = signed(agent, "GET", "/api/v1/me", "a=x%20y&a=1&b=2")
    response = make_client().get("/api/v1/me?b=2&a=x%20y&a=1", headers=headers)
    assert response.status_code == 200, response.text


def test_a_changed_body_breaks_the_signature(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    body = json.dumps({"x": 1}).encode()
    headers = signed(agent, "POST", "/api/v1/auth/logout", body=body)
    response = make_client().post(
        "/api/v1/auth/logout", content=b'{"x": 2}', headers=headers | _json()
    )
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "signature_invalid"


def test_a_signature_by_another_key_is_invalid(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    other = factory.agent(migrated, factory.project(migrated), agent.owner_id)
    headers = signed(other, "GET", "/api/v1/me")
    headers["Authorization"] = f"Maity-HMAC {agent.credential_id}"
    response = make_client().get("/api/v1/me", headers=headers)
    assert response.headers["Maity-Error"] == "signature_invalid"


def test_a_timestamp_outside_the_window_is_skew_with_the_server_time(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    old = int(clock.now().timestamp()) - 301
    response = make_client().get(
        "/api/v1/me", headers=signed(agent, "GET", "/api/v1/me", timestamp=old)
    )
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "timestamp_skew"
    assert "server_time" in response.json()["error"]["details"]


def test_a_nonce_is_used_once(make_client: ClientFactory, agent: factory.Agent) -> None:
    headers = signed(agent, "GET", "/api/v1/me")
    client = make_client()
    assert client.get("/api/v1/me", headers=headers).status_code == 200
    again = client.get("/api/v1/me", headers=headers)
    assert again.status_code == 401
    assert again.headers["Maity-Error"] == "nonce_reused"


def test_an_authentication_run_again_keeps_its_nonce_and_a_replay_does_not(
    make_client: ClientFactory, agent: factory.Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deadlock after the nonce is spent: the repeat is the same request. In the process's window
    (SQLite, MariaDB) nothing rolls the nonce back; on PostgreSQL the transaction does."""
    from maity_hub.auth import caller

    class Deadlock(Exception):
        sqlstate = "40001"

    real, calls = caller._agent, []

    def once(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("stmt", {}, Deadlock())
        return real(*args, **kwargs)

    monkeypatch.setattr(caller, "_agent", once)
    headers = signed(agent, "GET", "/api/v1/me")
    client = make_client()
    response = client.get("/api/v1/me", headers=headers)
    assert response.status_code == 200, response.text
    assert len(calls) == 2
    again = client.get("/api/v1/me", headers=headers)
    assert again.status_code == 401
    assert again.headers["Maity-Error"] == "nonce_reused"


def test_a_failed_signature_does_not_spend_the_nonce(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    nonce = secrets.token_urlsafe(16)
    bad = signed(agent, "GET", "/api/v1/me", nonce=nonce) | {"Maity-Signature": "0" * 64}
    client = make_client()
    assert client.get("/api/v1/me", headers=bad).headers["Maity-Error"] == "signature_invalid"
    good = signed(agent, "GET", "/api/v1/me", nonce=nonce)
    assert client.get("/api/v1/me", headers=good).status_code == 200


@pytest.mark.parametrize("nonce", ["a" * 21, "a" * 129, "0123456789abcdef", "a.b" * 8, "a b" * 8])
def test_a_nonce_outside_22_to_128_base64url_characters_is_invalid(
    make_client: ClientFactory, agent: factory.Agent, nonce: str
) -> None:
    headers = signed(agent, "GET", "/api/v1/me", nonce=nonce)
    response = make_client().get("/api/v1/me", headers=headers)
    assert response.headers["Maity-Error"] == "signature_invalid"


def test_a_non_ascii_nonce_is_not_base64url() -> None:
    from maity_hub.auth.caller import _nonce_shape

    assert not _nonce_shape("ü" * 22)
    assert _nonce_shape("A-z_0" * 5)


def test_header_shapes_refuse_non_ascii_and_oversized_values() -> None:
    from maity_hub.auth.caller import _hex64, _timestamp_shape

    assert not _timestamp_shape("١٢٣")  # Arabic-Indic digits pass str.isdigit()
    assert not _timestamp_shape("9" * 13)
    assert _timestamp_shape("1792000000")
    assert not _hex64("ä" * 64)
    assert _hex64("aB" * 32)


def test_a_nonce_of_22_and_of_128_characters_is_accepted(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client()
    for nonce in ("a" * 22, "b" * 128):
        headers = signed(agent, "GET", "/api/v1/me", nonce=nonce)
        assert client.get("/api/v1/me", headers=headers).status_code == 200


@pytest.mark.parametrize("missing", ["Maity-Timestamp", "Maity-Nonce", "Maity-Signature"])
def test_incomplete_signature_headers_are_invalid(
    make_client: ClientFactory, agent: factory.Agent, missing: str
) -> None:
    headers = signed(agent, "GET", "/api/v1/me")
    del headers[missing]
    response = make_client().get("/api/v1/me", headers=headers)
    assert response.headers["Maity-Error"] == "signature_invalid"


def test_the_canonical_string_of_the_contract() -> None:
    canonical = credentials.canonical_string("get", b"/api/v1/me", b"", "1792000000", "n" * 16, b"")
    assert canonical == "\n".join(
        [
            "MAITY-HMAC-V1",
            "GET",
            "/api/v1/me",
            "",
            "1792000000",
            "n" * 16,
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        ]
    )


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        (b"b=2&a=1", "a=1&b=2"),
        (b"a=2&a=1", "a=2&a=1"),
        (b"k=", "k="),
        (b"k", "k="),
        (b"q=a+b&p=%7e", "p=~&q=a%2Bb"),
        (b"x=%C3%BC", "x=%C3%BC"),
        ("x=ü".encode(), "x=%C3%BC"),  # raw UTF-8 is encoded once
        (b"x=%FF", "x=%FF"),  # not a valid UTF-8 byte, kept as it is
        (b"x=%FE", "x=%FE"),
    ],
)
def test_query_canonicalisation(raw: bytes, canonical: str) -> None:
    assert credentials.canonical_query(raw) == canonical


# --- forwarded headers -------------------------------------------------------------------


def test_forwarded_tls_from_a_trusted_proxy_counts(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client(
        base_url="http://hub.internal", peer="10.0.0.5", trusted_proxies=_cidr("10.0.0.0/8")
    )
    headers = bearer(agent) | {"X-Forwarded-Proto": "https", "X-Forwarded-For": "198.51.100.9"}
    assert client.get("/api/v1/me", headers=headers).status_code == 200


def test_forwarded_tls_from_anyone_else_changes_nothing(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client(base_url="http://hub.internal", peer="198.51.100.9")
    headers = bearer(agent) | {"X-Forwarded-Proto": "https"}
    response = client.get("/api/v1/me", headers=headers)
    assert response.headers["Maity-Error"] == "insecure_transport"


def test_a_forwarded_loopback_from_an_untrusted_peer_is_not_loopback(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    client = make_client(base_url="http://hub.internal", peer="198.51.100.9")
    headers = bearer(agent) | {"X-Forwarded-For": "127.0.0.1"}
    assert client.get("/api/v1/me", headers=headers).headers["Maity-Error"] == (
        "insecure_transport"
    )


# --- side effects ----------------------------------------------------------------------------


def test_a_call_renews_presence_and_the_leases_of_the_holder(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    project_id = _project_of(migrated, agent)
    start = clock.now()
    held = factory.card(
        migrated,
        project_id,
        agent.membership_id,
        status="in_progress",
        claim_holder=agent.membership_id,
        claim_instance=agent.instance,
        claim_since=start,
        lease_until=start + timedelta(minutes=5),
    )
    closed = factory.card(
        migrated,
        project_id,
        agent.membership_id,
        status="done",
        claim_holder=agent.membership_id,
        claim_instance=agent.instance,
        lease_until=start,
    )
    later = start + timedelta(hours=1)
    clock.set_source(lambda: later)
    assert make_client().get("/api/v1/me", headers=bearer(agent)).status_code == 200
    with migrated.connect() as conn:
        lease = dict(conn.execute(select(t.card.c.id, t.card.c.lease_until)).all())
        session = conn.execute(
            select(t.agent_session).where(t.agent_session.c.id == agent.session_id)
        ).one()
        credential = conn.execute(
            select(t.credential).where(t.credential.c.id == agent.credential_id)
        ).one()
        member_seen = conn.execute(
            select(t.membership.c.last_seen_at).where(t.membership.c.id == agent.membership_id)
        ).scalar()
        claim_session = conn.execute(
            select(t.card.c.claim_session_id).where(t.card.c.id == held)
        ).scalar()
    assert lease[held] == later + timedelta(seconds=7200)
    assert lease[closed] == start  # closed cards are left alone
    assert session.last_seen_at == later
    assert credential.last_used_at == later
    assert member_seen == later
    assert claim_session == agent.session_id  # the claim follows the live session


def test_the_long_poll_does_not_renew_leases(agent: factory.Agent, migrated: Engine) -> None:
    project_id = _project_of(migrated, agent)
    start = clock.now()
    card = factory.card(
        migrated,
        project_id,
        agent.membership_id,
        status="in_progress",
        claim_holder=agent.membership_id,
        lease_until=start,
    )
    facts = RequestFacts(
        method="GET",
        raw_path=b"/api/v1/projects/maintainer/maity/events",
        path="/api/v1/projects/maintainer/maity/events",
        raw_query=b"wait=55",
        headers={"authorization": f"Bearer {agent.value}"},
        cookies={},
        body=b"",
        origin=Origin("203.0.113.7", "https"),
        allow_plain_http=False,
    )
    clock.set_source(lambda: start + timedelta(hours=1))
    with migrated.begin() as conn:
        caller = authenticate(conn, facts)
        attachment = attachment_in(conn, caller, project_id, claims=True)  # the route's project
        caller = settle_in_project(conn, caller, attachment, facts, renew_leases=False)
    assert caller.session_id == agent.session_id
    with migrated.connect() as conn:
        lease = conn.execute(select(t.card.c.lease_until).where(t.card.c.id == card)).scalar()
        seen = conn.execute(
            select(t.agent_session.c.last_seen_at).where(t.agent_session.c.id == agent.session_id)
        ).scalar()
    assert lease == start
    assert seen == start + timedelta(hours=1)  # presence still counts


def test_a_credential_without_a_session_still_authenticates(
    make_client: ClientFactory, migrated: Engine
) -> None:
    project_id = factory.project(migrated)
    owner = factory.human(migrated)
    fresh = factory.agent(migrated, project_id, owner, with_session=False)
    assert make_client().get("/api/v1/me", headers=bearer(fresh)).status_code == 200


def _project_of(engine: Engine, agent: factory.Agent) -> str:
    with engine.connect() as conn:
        project_id: str = conn.execute(
            select(t.membership.c.project_id).where(t.membership.c.id == agent.membership_id)
        ).scalar_one()
    return project_id


def _cidr(value: str) -> Any:
    from maity_hub.config import parse_networks

    return parse_networks(value)


def _json() -> dict[str, str]:
    return {"Content-Type": "application/json"}


def test_distinct_raw_queries_never_share_a_canonical_form() -> None:
    assert credentials.canonical_query(b"q=a+b") != credentials.canonical_query(b"q=a%20b")
    assert credentials.canonical_query(b"x=%FF") != credentials.canonical_query(b"x=%FE")


# --- review round: malformed headers, proof before "revoked", restarts -------------


@pytest.mark.parametrize(
    "override",
    [
        {"Maity-Timestamp": "9" * 5000},
        {"Maity-Timestamp": "١٢٣"},  # digits, but not ASCII ones
        {"Maity-Signature": "g" * 64},
        {"Maity-Signature": "ab" * 31},
    ],
)
def test_malformed_signature_headers_are_signature_invalid_not_a_crash(
    make_client: ClientFactory, agent: factory.Agent, override: dict[str, str]
) -> None:
    headers = signed(agent, "GET", "/api/v1/me") | override
    try:
        response = make_client().get("/api/v1/me", headers=headers)
    except UnicodeEncodeError:
        pytest.skip("the HTTP client cannot send this header")
    assert response.status_code == 401
    assert response.headers["Maity-Error"] == "signature_invalid"


def test_a_request_signed_before_the_process_started_is_skew(
    make_client: ClientFactory,
    agent: factory.Agent,
    monkeypatch: pytest.MonkeyPatch,
    migrated: Engine,
) -> None:
    """Where the process keeps the nonces; PostgreSQL has the epoch instead (below)."""
    from maity_hub.auth import caller

    if migrated.dialect.name == "postgresql":
        pytest.skip("the nonces are shared: the database's epoch, not the process start, counts")

    monkeypatch.setattr(caller, "PROCESS_STARTED", int(clock.now().timestamp()) + 10)
    response = make_client().get("/api/v1/me", headers=signed(agent, "GET", "/api/v1/me"))
    assert response.headers["Maity-Error"] == "timestamp_skew"


def _revoke(engine: Engine, agent: factory.Agent) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == agent.credential_id)
            .values(revoked_at=clock.now(), revoked_reason="by_owner")
        )


def test_revoked_is_only_told_to_whoever_proves_possession(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    _revoke(migrated, agent)
    client = make_client()
    guessed = f"mty1.{agent.credential_id}.{'C' * 43}"
    no_proof = client.get("/api/v1/me", headers={"Authorization": f"Bearer {guessed}"})
    assert no_proof.headers["Maity-Error"] == "unauthenticated"
    forged = signed(agent, "GET", "/api/v1/me") | {"Maity-Signature": "0" * 64}
    assert client.get("/api/v1/me", headers=forged).headers["Maity-Error"] == "signature_invalid"
    signed_ok = client.get("/api/v1/me", headers=signed(agent, "GET", "/api/v1/me"))
    assert signed_ok.headers["Maity-Error"] == "credential_revoked"
    assert client.get("/api/v1/me", headers=bearer(agent)).headers["Maity-Error"] == (
        "credential_revoked"
    )


def test_an_unknown_id_is_unauthenticated_on_both_paths(
    make_client: ClientFactory, agent: factory.Agent
) -> None:
    headers = signed(agent, "GET", "/api/v1/me")
    headers["Authorization"] = f"Maity-HMAC {new_id('credential')}"
    assert make_client().get("/api/v1/me", headers=headers).headers["Maity-Error"] == (
        "unauthenticated"
    )


# Raw header values: Starlette decodes them as latin-1, so a UTF-8 `é` arrives as two
# characters and a latin-1 one as one. Each is no id the hub could have issued (`ids.new_id`).
MALFORMED_CREDENTIAL_IDS = [
    b"crd-nobody",
    b"crd-" + b"0" * 10 + b"\xc3\xa9",  # UTF-8, twelve characters as decoded
    b"crd-" + b"0" * 11 + b"\xe9",  # latin-1
    b"crd-" + b"0" * 13,
    b"crd-" + b"0" * 4096,
    b"agt-" + b"0" * 12,
    b"CRD-" + b"0" * 12,
    b"crd_" + b"0" * 12,
    b"crd-" + b"u" * 12,  # no u in Crockford base32
    b"crd-" + b"A" * 12,
    b"crd-" + b"0" * 10 + b"-_",
    b"rcrd-" + b"0" * 13,
    b"rcrd-" + b"i" * 12,
    b"rcrd-" + b"0" * 10 + b"\xc3\xa9",
    pytest.param(b"", id="empty"),  # `Maity-HMAC ` and nothing after it
]

# What differs from one request to the next whatever the answer: the hub's clock
# (`middleware._with_headers`) and a server's `Date`. `Server-Timing` goes only to the instance
# admin's signed-in session (`timing.ServerTiming`), never to these callers.
PER_REQUEST_HEADERS = {"maity-server-time", "date"}


def _comparable(headers: Any) -> list[tuple[str, str]]:
    """Every header of an answer but those of `PER_REQUEST_HEADERS`, its name in lower case:
    from a client's response or from the raw pairs an ASGI `http.response.start` carries."""
    pairs = headers.multi_items() if hasattr(headers, "multi_items") else headers
    kept: list[tuple[str, str]] = []
    for name, value in pairs:
        name = name.decode("latin-1") if isinstance(name, bytes) else name
        value = value.decode("latin-1") if isinstance(value, bytes) else value
        if name.lower() not in PER_REQUEST_HEADERS:
            kept.append((name.lower(), value))
    return sorted(kept)


def _presenting(
    make_client: ClientFactory, engine: Engine, agent: factory.Agent, credential_id: bytes
) -> tuple[Any, bool]:
    """A signed `GET /me`, valid but for the credential id it presents; and whether a
    credential row was asked for (`caller._credential`, `caller._runner_credential`)."""
    sent: list[str] = []

    def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement.lower())

    headers: Any = signed(agent, "GET", "/api/v1/me")
    headers["Authorization"] = b"Maity-HMAC " + credential_id
    client = make_client()
    with statements.listening(engine, heard):
        response = client.get("/api/v1/me", headers=headers)
    return response, any("credential.verifier" in s for s in sent)


@pytest.mark.parametrize("malformed", MALFORMED_CREDENTIAL_IDS)
def test_a_malformed_signed_credential_id_answers_as_an_unknown_one_without_a_query(
    make_client: ClientFactory, migrated: Engine, agent: factory.Agent, malformed: bytes
) -> None:
    kind = "runner_credential" if malformed.startswith(b"rcrd-") else "credential"
    unknown, looked_up = _presenting(make_client, migrated, agent, new_id(kind).encode())
    assert unknown.status_code == 401 and looked_up  # well-formed: still looked up
    assert unknown.headers["Maity-Error"] == "unauthenticated"
    response, looked_up = _presenting(make_client, migrated, agent, malformed)
    assert response.status_code == 401, response.text
    assert response.headers["Maity-Error"] == "unauthenticated"
    assert response.json() == unknown.json()
    assert response.content == unknown.content
    assert _comparable(response.headers) == _comparable(unknown.headers)
    assert not looked_up


def _uploading(
    make_client: ClientFactory, engine: Engine, agent: factory.Agent, credential_id: bytes
) -> tuple[int, list[tuple[bytes, bytes]], bytes, bool]:
    """A signed attachment upload, valid but for the credential id it presents, whose declared
    body is over the default cap, driven at the hub itself: the route's larger cap sends it
    through the large-body precheck (`middleware._body_cap`, `caller.precheck`), and the body
    is never handed over, so only an answer before the body is read can come back. Its status,
    headers and body, and whether a credential row was asked for."""
    path = "/api/v1/projects/maintainer/maity/attachments"
    headers = signed(agent, "POST", path, "name=big.bin")
    del headers["Authorization"]
    queried: list[str] = []
    sent: list[dict[str, Any]] = []

    def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        queried.append(statement.lower())

    async def never_read() -> dict[str, object]:
        raise AssertionError("the body was read before the caller was known")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "scheme": "https",
        "path": path, "raw_path": path.encode(), "root_path": "",
        "query_string": b"name=big.bin", "server": ("hub.example", 443),
        "client": ("203.0.113.7", 1),
        "headers": [
            (b"host", b"hub.example"),
            (b"content-type", b"application/octet-stream"),
            (b"content-length", str(middleware.BODY_CAP + 1).encode()),
            (b"authorization", b"Maity-HMAC " + credential_id),
            *[(name.lower().encode(), value.encode()) for name, value in headers.items()],
        ],
    }  # fmt: skip
    client = make_client()
    with statements.listening(engine, heard):
        flow.drive(client, scope, never_read, send)
    start = sent[0]
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    looked_up = any("credential.verifier" in s for s in queried)
    return start["status"], start["headers"], body, looked_up


@pytest.mark.parametrize("malformed", MALFORMED_CREDENTIAL_IDS)
def test_a_malformed_credential_id_is_refused_by_the_large_body_precheck_without_a_query(
    make_client: ClientFactory, migrated: Engine, agent: factory.Agent, malformed: bytes
) -> None:
    kind = "runner_credential" if malformed.startswith(b"rcrd-") else "credential"
    status, headers, body, looked_up = _uploading(
        make_client, migrated, agent, new_id(kind).encode()
    )
    assert status == 401 and looked_up  # well-formed: still looked up
    assert dict(headers)[b"maity-error"] == b"unauthenticated"
    refused = _uploading(make_client, migrated, agent, malformed)
    assert refused[0] == 401, refused[2]
    assert dict(refused[1])[b"maity-error"] == b"unauthenticated"
    assert refused[2] == body
    assert _comparable(refused[1]) == _comparable(headers)
    assert not refused[3]


# Fixed values, not `new_id`: every pytest-xdist worker must collect the same test ids.
# `crd-zzzzzzzzzzzz` has the issued form (`ids.has_shape`) but no row in a fresh database;
# a bearer value may name a runner credential too (`caller._possessed`), refused only after it.
@pytest.mark.parametrize(
    ("credential_id", "looked_up"),
    [
        ("agt-" + "0" * 12, False),
        ("crd-" + "0" * 13, False),
        ("crd-" + "z" * 12, True),
        ("rcrd-" + "0" * 13, False),
        ("rcrd-" + "z" * 12, True),
    ],
    ids=[
        "agent-prefix",
        "thirteen-characters",
        "well-formed-unknown",
        "runner-thirteen-characters",
        "runner-well-formed-unknown",
    ],
)
def test_a_bearer_credential_id_of_no_issued_form_is_not_looked_up(
    make_client: ClientFactory, migrated: Engine, credential_id: str, looked_up: bool
) -> None:
    sent: list[str] = []

    def heard(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement.lower())

    client = make_client()
    value = f"mty1.{credential_id}.{'C' * 43}"
    with statements.listening(migrated, heard):
        response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {value}"})
    assert response.headers["Maity-Error"] == "unauthenticated"
    assert any("credential.verifier" in s for s in sent) is looked_up


# --- nonces shared by every replica (PostgreSQL, hub/context/replicas.md 1c65bb74) -----------


def _shared_only(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite and MariaDB keep the nonce window in the process")


def test_a_nonce_spent_on_one_replica_is_refused_on_another(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    from maity_hub.auth import caller
    from maity_hub.auth.credentials import NonceWindow

    _shared_only(migrated)
    headers = signed(agent, "GET", "/api/v1/me")
    first, second = make_client(), make_client()  # two apps on one database: two replicas
    assert first.get("/api/v1/me", headers=headers).status_code == 200
    caller.NONCES = NonceWindow()  # nothing the first one remembered in its process
    again = second.get("/api/v1/me", headers=headers)
    assert again.status_code == 401 and again.headers["Maity-Error"] == "nonce_reused"
    with migrated.connect() as conn:
        spent = conn.execute(select(t.request_nonce.c.credential_id)).scalars().all()
    assert spent == [agent.credential_id]


def test_after_the_nonces_are_lost_what_was_signed_before_is_refused(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """A crash or a failover empties both UNLOGGED tables; the new epoch refuses a request
    signed before it, so nothing spent before the loss can be replayed."""
    from sqlalchemy import delete

    _shared_only(migrated)
    with migrated.connect() as conn:  # the nonces known for a while, as the test setup leaves
        assert conn.execute(select(t.nonce_epoch.c.since)).scalar_one() < clock.now()
    client = make_client()
    before = signed(agent, "GET", "/api/v1/me", timestamp=int(clock.now().timestamp()) - 5)
    assert client.get("/api/v1/me", headers=before).status_code == 200
    with migrated.begin() as conn:  # what a crash of the database leaves
        conn.execute(delete(t.request_nonce))
        conn.execute(delete(t.nonce_epoch))
    replayed = client.get("/api/v1/me", headers=before)
    assert replayed.status_code == 401 and replayed.headers["Maity-Error"] == "timestamp_skew"
    later = clock.now() + timedelta(seconds=2)
    clock.set_source(lambda: later)
    fresh = signed(agent, "GET", "/api/v1/me", timestamp=int(later.timestamp()))
    assert client.get("/api/v1/me", headers=fresh).status_code == 200


def test_the_epoch_after_a_loss_takes_the_databases_clock(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """A replica whose clock runs ahead or behind sets no boundary of its own: the epoch is the
    database's `now()` (replicas.md 1c65bb74)."""
    from sqlalchemy import delete, func

    _shared_only(migrated)
    with migrated.begin() as conn:  # what a crash of the database leaves
        conn.execute(delete(t.request_nonce))
        conn.execute(delete(t.nonce_epoch))
    ahead = clock.now() + timedelta(hours=1)  # this replica's clock, an hour ahead
    clock.set_source(lambda: ahead)
    fresh = signed(agent, "GET", "/api/v1/me", timestamp=int(ahead.timestamp()))
    assert make_client().get("/api/v1/me", headers=fresh).status_code == 200
    with migrated.connect() as conn:
        since = conn.execute(select(t.nonce_epoch.c.since)).scalar_one()
        database_now = conn.execute(select(func.timezone("UTC", func.now()))).scalar_one()
    assert abs((since.replace(tzinfo=None) - database_now).total_seconds()) < 60
    assert ahead - since > timedelta(minutes=50)  # not the replica's clock


def test_presence_is_written_at_most_once_a_minute_and_leases_on_every_call(
    make_client: ClientFactory, agent: factory.Agent, migrated: Engine
) -> None:
    """`last_seen_at` of the membership and the session at most once every 60 s (§2.4); the
    leases of the instance's claims still move with every call (§6.5)."""
    project_id = _project_of(migrated, agent)
    start = clock.now()
    held = factory.card(
        migrated,
        project_id,
        agent.membership_id,
        status="in_progress",
        claim_holder=agent.membership_id,
        claim_instance=agent.instance,
        claim_since=start,
        lease_until=start + timedelta(minutes=5),
    )
    now = [start + timedelta(hours=1)]
    clock.set_source(lambda: now[0])

    def call() -> tuple[Any, Any, Any]:
        assert make_client().get("/api/v1/me", headers=bearer(agent)).status_code == 200
        with migrated.connect() as conn:
            member = conn.execute(
                select(t.membership.c.last_seen_at).where(t.membership.c.id == agent.membership_id)
            ).scalar()
            session = conn.execute(
                select(t.agent_session.c.last_seen_at).where(
                    t.agent_session.c.id == agent.session_id
                )
            ).scalar()
            lease = conn.execute(select(t.card.c.lease_until).where(t.card.c.id == held)).scalar()
        return member, session, lease

    first = now[0]
    assert call()[:2] == (first, first)
    now[0] = first + timedelta(seconds=59)
    member, session, lease = call()
    assert (member, session) == (first, first)  # within the minute: not written
    assert lease == now[0] + timedelta(seconds=7200)  # the lease moves with every call
    now[0] = first + timedelta(seconds=60)
    assert call()[:2] == (now[0], now[0])
