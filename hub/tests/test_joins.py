"""docs/api.md §3: the join link, the join page and the exchange."""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, events, join_line, render
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory

CODE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$")


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def _token(created: dict[str, str]) -> str:
    return created["join_url"].rsplit("/", 1)[1]


# --- §3.1 the join link ---------------------------------------------------------------


def test_a_join_answers_the_paste_lines_once(owner: flow.Human) -> None:
    response = owner.post(
        "/projects/maintainer/maity/joins",
        {
            "agent": {"handle": "agent-b", "display_name": "Agent B"},
            "trust": "member",
            "role": "coder",
            "areas": ["hub/"],
            "capabilities": [],
            "ttl_seconds": 900,
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {
        "id",
        "join_url",
        "code",
        "paste_lines",
        "agent_id",
        "project",
        "expires_at",
        "via",
        "instruction",
    }
    assert body["via"] == "public"  # no join host configured
    assert body["join_url"].startswith("https://hub.example/join/")
    assert len(_token(body)) >= 22  # 128 bits, base64url
    assert CODE.match(body["code"])
    join = f"maity join {body['join_url']} --code {body['code']}"
    hint = " ".join(f"'{line}'" for line in join_line.no_pipx_hint("pipx install maity"))
    assert body["paste_lines"] == {
        "join": join,
        "posix": (
            'export PATH="$PATH:${PIPX_BIN_DIR:-$HOME/.local/bin}" '
            "&& { command -v maity >/dev/null 2>&1 || { { command -v pipx >/dev/null 2>&1 || "
            f"{{ printf '%s\\n' {hint} >&2; false; }}; }} && {{ pipx install maity; }}; }}; }} "
            f"&& {join}"
        ),
        "windows": (
            "$OutputEncoding = [Console]::InputEncoding = [Console]::OutputEncoding = "
            "New-Object System.Text.UTF8Encoding $false; "
            '$env:Path += ";$(if ($env:PIPX_BIN_DIR) { $env:PIPX_BIN_DIR } '
            'else { "$HOME\\.local\\bin" })"; '
            "if (-not (Get-Command maity -ErrorAction SilentlyContinue)) { "
            "if (Get-Command pipx -ErrorAction SilentlyContinue) { pipx install maity } "
            "else { python -m pip install --user pipx; python -m pipx install maity } }; "
            f"if (Get-Command maity -ErrorAction SilentlyContinue) {{ {join} }}"
        ),
    }  # only the join, or installs when missing and joins, once per platform (§3.2)
    assert body["agent_id"].startswith("agt-")
    assert body["project"] == "maintainer/maity"
    listed = owner.get("/projects/maintainer/maity/joins").json()["items"]
    assert set(listed[0]) == {
        "id",
        "agent_id",
        "trust",
        "role",
        "created_by",
        "created_at",
        "expires_at",
        "used_at",
        "burned",
        "revoked_at",
        "revoked_by",
        "via",
        "new_instance",
        "replaces",
        "instance",
        "takes_over",
        "handover",
        "subagents",  # the owner's instruction and its language (§3.1)
        "subagents_language",
    }
    assert body["code"] not in str(listed) and _token(body) not in str(listed)


def test_the_profile_is_created_with_the_join(owner: flow.Human) -> None:
    created = flow.join(owner, "maity", agent={"handle": "agent-b", "display_name": "Agent B"})
    agents = owner.get("/agents").json()["items"]
    assert [a["id"] for a in agents] == [created["agent_id"]]
    assert agents[0]["memberships"] == []  # the exchange makes the membership


def test_a_join_names_an_own_agent_or_a_new_one(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    mine = owner.post("/agents", {"handle": "mine", "display_name": "Mine"}).json()
    assert flow.join(owner, "maity", agent={"id": mine["id"]})["agent_id"] == mine["id"]
    other = flow.human(make_client, migrated, "someone")
    theirs = other.post("/agents", {"handle": "theirs", "display_name": "Theirs"}).json()
    response = owner.post("/projects/maintainer/maity/joins", {"agent": {"id": theirs["id"]}})
    assert response.json()["error"]["details"]["fields"] == {"agent.id": "not_yours"}
    neither = owner.post("/projects/maintainer/maity/joins", {"agent": {}})
    assert neither.json()["error"]["details"]["fields"] == {"agent": "id_or_handle"}


@pytest.mark.parametrize("ttl", [59, 3601])
def test_the_ttl_is_bounded(owner: flow.Human, ttl: int) -> None:
    response = owner.post(
        "/projects/maintainer/maity/joins",
        {"agent": {"handle": "aa", "display_name": "A"}, "ttl_seconds": ttl},
    )
    assert response.json()["error"]["details"]["fields"] == {"ttl_seconds": "out_of_range"}


def test_joins_need_members_admin(owner: flow.Human, make_client: ClientFactory) -> None:
    admin_agent = flow.agent(make_client, owner, role="admin")
    response = admin_agent.post(
        "/projects/maintainer/maity/joins", {"agent": {"handle": "x", "display_name": "X"}}
    )
    assert response.status_code == 403
    assert response.headers["Maity-Error"] == "forbidden"


def _access_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "maity_hub.access"]


def test_a_refused_join_names_the_missing_scope_in_the_request_log(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """tsk-5d8hdtqhje26: ops could not tell which check refused an owner's joins, because
    the line had only the status; it names the code and the scope (§1.1)."""
    from tests import factory

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    member = flow.human(make_client, migrated, "plain")
    factory.membership(migrated, project_id, "member", human_id=member.id)
    policy = owner.patch(
        "/projects/maintainer/maity", {"policy": {"member_agents": "off"}, "reason": "test"}
    )
    assert policy.status_code == 200, policy.text
    with caplog.at_level(logging.INFO, logger="maity_hub.access"):
        response = member.post(
            "/projects/maintainer/maity/joins",
            {"agent": {"handle": "helper", "display_name": "Helper"}},
        )
    assert response.json()["error"]["details"] == {"scope": "members:admin"}, response.text
    assert re.fullmatch(
        r"POST /api/v1/projects/maintainer/maity/joins 403 ms=\d+ "
        r"route=/api/v1/projects/\{owner\}/\{slug\}/joins error=forbidden scope=members:admin",
        _access_lines(caplog)[-1],
    )


def test_a_join_for_an_existing_member_keeps_the_membership(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    first = flow.agent(make_client, owner, role="member", areas=["hub/"])
    differing = owner.post(
        "/projects/maintainer/maity/joins",
        {"agent": {"id": first.id}, "trust": "admin", "areas": ["web/"], "capabilities": []},
    )
    assert differing.status_code == 400
    assert differing.json()["error"]["details"]["fields"] == {
        "trust": "differs_from_membership",
        "areas": "differs_from_membership",
    }
    owner.patch(f"/projects/maintainer/maity/members/{first.id}", {"team": {"max_instances": 2}})
    second_clone = flow.agent(
        make_client, owner, agent={"id": first.id}, areas=["hub/"], new_instance=True
    )
    assert second_clone.id == first.id
    assert second_clone.credential_id != first.credential_id
    with migrated.connect() as conn:
        memberships = conn.execute(
            select(t.membership).where(t.membership.c.agent_id == first.id)
        ).all()
    assert len(memberships) == 1 and (memberships[0].trust, memberships[0].role) == (
        "member",
        "coder",
    )


def test_delete_revokes_an_unused_join_and_refuses_a_spent_one(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    unused = flow.join(owner, "maity")
    revoked = owner.delete(f"/projects/maintainer/maity/joins/{unused['id']}")
    assert revoked.status_code == 200 and revoked.json()["revoked_at"]
    again = owner.delete(f"/projects/maintainer/maity/joins/{unused['id']}")
    assert again.status_code == 200 and again.json() == revoked.json()
    assert flow.exchange(make_client(), unused).headers["Maity-Error"] == "not_found"

    used = flow.join(owner, "maity")
    flow.exchange(make_client(), used)
    response = owner.delete(f"/projects/maintainer/maity/joins/{used['id']}")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_transition"
    assert response.json()["error"]["details"] == {"from": "used", "to": "revoked"}


def test_a_revocation_names_who_revoked_and_tells_the_humans_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.1, §8.2: `revoked_by` on the join, and one `join_revoked` to its creator and the
    human `members:admin` holders, never the URL or the code; agents read none of it."""
    unused = flow.join(owner, "maity")
    revoked = owner.delete(f"/projects/maintainer/maity/joins/{unused['id']}").json()
    assert revoked["revoked_by"] == owner.id
    owner.delete(f"/projects/maintainer/maity/joins/{unused['id']}")  # idempotent: no event
    with migrated.connect() as conn:
        rows = conn.execute(select(t.event).where(t.event.c.kind == "join_revoked")).all()
    [event] = rows
    assert event.payload == {
        "id": unused["id"],
        "agent_id": unused["agent_id"],
        "trust": "member",
        "role": "coder",
        "revoked_by": owner.id,
    }
    assert event.audience == [f"member:{owner.id}"]
    assert (event.subject_type, event.subject_id) == ("join", unused["id"])
    assert "join_revoked" in events.HUMANS_ONLY_KINDS
    listed = owner.get("/projects/maintainer/maity/joins").json()["items"]
    assert [j["revoked_by"] for j in listed if j["id"] == unused["id"]] == [owner.id]
    fresh = flow.join(owner, "maity")
    listed = owner.get("/projects/maintainer/maity/joins").json()["items"]
    assert [j["revoked_by"] for j in listed if j["id"] == fresh["id"]] == [None]


# --- §3.2 the join page ---------------------------------------------------------------


def test_the_page_is_markdown_for_an_agent(owner: flow.Human, make_client: ClientFactory) -> None:
    created = flow.join(
        owner,
        "maity",
        agent={"handle": "agent-b", "display_name": "B"},
        role="member",
        areas=["hub/"],
    )
    client = make_client()
    for path in (f"/join/{_token(created)}", f"/api/v1/join/{_token(created)}"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/markdown; charset=utf-8"
        text = response.text
        assert text.startswith("# Join Maity on Maity")
        for heading in range(1, 8):
            assert f"\n## {heading}. " in text
        assert "`agent-b`" in text and "`hub/`" in text
        assert "| Your handle | `agent-b` |" in text  # the row `maity join` reads (cli)
        assert "~/.local/state/maity/hub.example/agent-b" in text
        assert f"https://hub.example/api/v1/join/{_token(created)}" in text
        assert created["code"] not in text
        assert "{{" not in text and "Template for the join page" not in text


@pytest.mark.parametrize("repository", [None, "https://github.com/acme/widget"])
def test_join_page_names_the_expected_repository(
    owner: flow.Human, make_client: ClientFactory, repository: str | None
) -> None:
    if repository:
        assert (
            owner.patch(
                "/projects/maintainer/maity", {"repository": {"url": repository}}
            ).status_code
            == 200
        )
    created = flow.join(owner, "maity")
    for accept in ["text/markdown", "text/html"]:
        response = make_client().get(f"/join/{_token(created)}", headers={"Accept": accept})
        assert response.status_code == 200
        assert "Expected repository" in response.text
        assert (repository or "not configured") in response.text.replace("\\", "")
        assert "{{project_repository}}" not in response.text
        assert created["code"] not in response.text


def test_the_page_is_html_for_a_browser_with_no_form(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    created = flow.join(owner, "maity")
    response = make_client().get(f"/join/{_token(created)}", headers={"Accept": "text/html"})
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    # On the public host the page stands in the frame of §16.7.5, with its policy (§3.2).
    assert response.headers["Content-Security-Policy"] == render.DOOR_CSP
    assert response.headers["Referrer-Policy"] == "no-referrer"
    page = response.text.lower()
    assert "<form" not in page and "<script" not in page and "<input" not in page
    assert '<a href="/">' in page
    assert created["code"] not in response.text


def test_a_project_name_cannot_inject_html_or_markdown(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "evil", name="<script>x</script> [click](javascript:alert(1))")
    created = flow.join(owner, "evil")
    page = make_client().get(f"/join/{_token(created)}", headers={"Accept": "text/html"}).text
    assert "<script>x" not in page and 'href="javascript' not in page


def test_a_spent_or_unknown_token_has_no_page(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    used = flow.join(owner, "maity")
    flow.exchange(make_client(), used)
    expired = flow.join(owner, "maity", ttl_seconds=60)
    start = clock.now()
    clock.set_source(lambda: start + timedelta(seconds=61))
    client = make_client()
    for path in (
        f"/join/{_token(used)}",
        f"/join/{_token(expired)}",
        "/join/nope",
        "/api/v1/join/nope",
    ):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.headers["Maity-Error"] == "not_found"


def test_a_dead_link_on_the_public_host_is_the_dead_link_page(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§3.2: every dead token is the same page at `/join/{token}` on the public host, as on the
    join host, HTML or Markdown by `Accept`; the API path keeps the envelope unless HTML is
    asked for."""
    client = make_client()
    used = flow.join(owner, "maity")
    flow.exchange(client, used)
    revoked = flow.join(owner, "maity")
    owner.delete(f"/projects/maintainer/maity/joins/{revoked['id']}")
    burned = flow.join(owner, "maity")
    for _ in range(3):
        flow.exchange(client, {**burned, "code": "ZZZZ-ZZZZ-ZZZZ"})
    expired = flow.join(owner, "maity", ttl_seconds=60)
    start = clock.now()
    clock.set_source(lambda: start + timedelta(seconds=61))
    tokens = [_token(x) for x in (used, revoked, burned, expired)] + ["A" * 22, "nope"]
    pages: dict[str, set[str]] = {"html": set(), "markdown": set()}
    for token in tokens:
        for accept, kind, media in (
            ("text/html", "html", "text/html"),
            ("text/markdown", "markdown", "text/markdown"),
            ("*/*", "markdown", "text/markdown"),
            (None, "markdown", "text/markdown"),
        ):
            headers = {"Accept": accept} if accept else {}
            page = client.get(f"/join/{token}", headers=headers)
            assert page.status_code == 404, (token, accept)
            assert page.headers["Maity-Error"] == "not_found"
            assert page.headers["content-type"].startswith(media), (token, accept)
            assert "no longer works" in page.text and "new join line" in page.text
            pages[kind].add(page.text)
        api = client.get(f"/api/v1/join/{token}", headers={"Accept": "application/json"})
        assert api.status_code == 404 and api.headers["Maity-Error"] == "not_found"
        assert api.json()["error"]["code"] == "not_found"
        bare = client.get(f"/api/v1/join/{token}")
        assert bare.status_code == 404 and bare.json()["error"]["code"] == "not_found"
        html = client.get(f"/api/v1/join/{token}", headers={"Accept": "text/html"})
        assert html.status_code == 404 and html.headers["Maity-Error"] == "not_found"
        assert html.headers["content-type"].startswith("text/html")
        pages["html"].add(html.text)
    assert len(pages["html"]) == 1 and len(pages["markdown"]) == 1  # never says which reason
    assert "<h1>This join link no longer works</h1>" in pages["html"].pop()


# --- §3.3 the exchange -------------------------------------------------------------------


def test_the_exchange_answers_the_bare_credential_and_facts_in_headers(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    created = flow.join(owner, "maity")
    response = flow.exchange(make_client(), created)
    assert response.status_code == 201
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["Cache-Control"] == "no-store"
    assert re.fullmatch(r"mty1\.crd-[0-9a-z]+\.[A-Za-z0-9_-]{43}", response.text)
    assert response.headers["Maity-Credential-Id"] == response.text.split(".")[1]
    assert response.headers["Maity-Member-Id"] == created["agent_id"]
    assert response.headers["Maity-Project"] == "maintainer/maity"
    assert response.headers["Maity-Hub"] == "https://hub.example"
    me = make_client().get("/api/v1/me", headers={"Authorization": f"Bearer {response.text}"})
    assert me.json()["member"]["id"] == created["agent_id"]


def test_the_exchange_is_single_use(owner: flow.Human, make_client: ClientFactory) -> None:
    created = flow.join(owner, "maity")
    assert flow.exchange(make_client(), created).status_code == 201
    assert flow.exchange(make_client(), created).headers["Maity-Error"] == "not_found"


def test_the_code_is_read_the_crockford_way(owner: flow.Human, make_client: ClientFactory) -> None:
    created = flow.join(owner, "maity")
    sloppy = created["code"].lower().replace("-", " ").replace("1", "l").replace("0", "o")
    response = flow.exchange(make_client(), {**created, "code": sloppy})
    assert response.status_code == 201


def test_three_wrong_codes_burn_the_join(owner: flow.Human, make_client: ClientFactory) -> None:
    created = flow.join(owner, "maity")
    client = make_client()
    for _ in range(3):
        wrong = flow.exchange(client, {**created, "code": "ZZZZ-ZZZZ-ZZZZ"})
        assert wrong.status_code == 403
        assert wrong.headers["Maity-Error"] == "code_invalid"
    assert flow.exchange(client, created).headers["Maity-Error"] == "not_found"
    listed = owner.get("/projects/maintainer/maity/joins").json()["items"][0]
    assert listed["burned"] is True and listed["used_at"] is None


def test_two_wrong_codes_do_not_burn(owner: flow.Human, make_client: ClientFactory) -> None:
    created = flow.join(owner, "maity")
    client = make_client()
    for _ in range(2):
        flow.exchange(client, {**created, "code": "ZZZZ-ZZZZ-ZZZZ"})
    assert flow.exchange(client, created).status_code == 201


def test_a_refused_exchange_names_its_cause_in_the_log(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """tsk-e9pc50wdk9b9: every join that no longer works answers the same bare not_found, so
    the hub's log names which check refused it, with the join's row id and never its token or
    code. The attempt slot's join state is read only at debug, as the exchange's own
    transaction sees it. No level is set here: the records come through conftest's setting,
    the same way a failing test in CI shows them (review A2100)."""
    from maity_hub.routes import joins

    client = make_client()
    created = flow.join(owner, "maity")
    token = created["join_url"].rsplit("/", 1)[1]
    client.post("/api/v1/join/nope", json={"code": "x", "client": "curl"})
    assert flow.exchange(client, created).status_code == 201
    assert flow.exchange(client, created).status_code == 404  # used
    burned = flow.join(owner, "maity")
    for _ in range(3):
        flow.exchange(client, {**burned, "code": "ZZZZ-ZZZZ-ZZZZ"})
    assert flow.exchange(client, burned).status_code == 404
    said = [r.getMessage() for r in caplog.records if r.name == "maity_hub.routes.joins"]
    assert "join answered not_found: no join with this token (join None)" in said
    assert f"join answered not_found: used (join {created['id']})" in said
    assert f"join answered not_found: burned (join {burned['id']})" in said
    assert not any(token in line or created["code"] in line for line in said)
    with migrated.begin() as conn:
        cause = joins._no_slot(conn, created["id"], clock.now())
    assert cause.startswith("no attempt slot: failed_attempts=")
    assert "used=True" in cause and "burned=False" in cause and "expired=False" in cause
    # The state is noted at debug only; at info no read is made and nothing is logged for it.
    caplog.clear()
    with migrated.begin() as conn:
        joins._note_no_slot(conn, created["id"], clock.now())
    noted = [r.getMessage() for r in caplog.records if r.name == "maity_hub.routes.joins"]
    assert noted == [f"join {created['id']}: {cause}"]
    caplog.clear()
    caplog.set_level(logging.INFO, logger="maity_hub.routes.joins")
    with migrated.begin() as conn:
        joins._note_no_slot(conn, created["id"], clock.now())
    assert not [r for r in caplog.records if r.name == "maity_hub.routes.joins"]


def test_a_failing_slot_diagnostic_still_answers_not_found(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review of #2118 (A2100): the refusal never depends on the diagnostic. When the
    attempt slot matches no row and reading the join's state for the debug line fails, the
    exchange still answers the same 404 `not_found`, with the plain reason at info."""
    from sqlalchemy import false
    from sqlalchemy.exc import OperationalError

    from maity_hub.routes import joins

    def broken(conn: Any, join_id: Any, now: Any) -> str:
        raise OperationalError("SELECT", {}, Exception("the read failed"))

    monkeypatch.setattr(joins, "_no_slot", broken)
    created = flow.join(owner, "maity")

    def no_slot(table: Any) -> Any:  # the attempt slot's UPDATE then matches no row
        statement = update(table)  # SQLAlchemy's own, imported above, not joins'
        return statement.where(false()) if table is t.join_link else statement

    monkeypatch.setattr(joins, "update", no_slot)
    response = flow.exchange(make_client(), created)
    assert response.status_code == 404 and response.headers["Maity-Error"] == "not_found"
    said = [r.getMessage() for r in caplog.records if r.name == "maity_hub.routes.joins"]
    assert f"join answered not_found: no attempt slot (join {created['id']})" in said
    assert f"join {created['id']}: no attempt slot; its state could not be read" in said


def test_the_exchange_is_limited_to_ten_per_minute(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    client = make_client()
    for _ in range(10):
        client.post("/api/v1/join/nope", json={"code": "x", "client": "curl"})
    response = client.post("/api/v1/join/nope", json={"code": "x", "client": "curl"})
    assert response.status_code == 429
    assert response.headers["Maity-Error"] == "rate_limited"


def test_the_exchange_over_plain_http_off_loopback_is_refused(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    created = flow.join(owner, "maity")
    plain = make_client(base_url="http://hub.example")
    assert flow.exchange(plain, created).headers["Maity-Error"] == "insecure_transport"
    loopback = make_client(base_url="http://localhost:8080", peer="127.0.0.1")
    assert flow.exchange(loopback, created).status_code == 201


def test_the_exchange_emits_member_joined_to_everyone(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    created = flow.join(owner, "maity", agent={"handle": "agent-b", "display_name": "B"})
    flow.exchange(make_client(), created)
    with migrated.connect() as conn:
        rows = conn.execute(
            select(t.event).where(t.event.c.kind == "member_joined").order_by(t.event.c.seq)
        ).all()
    joined = rows[-1]
    assert joined.audience == ["all"]
    assert joined.payload["id"] == created["agent_id"] and joined.payload["handle"] == "agent-b"


def test_the_exchange_records_the_client_and_needs_it(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    created = flow.join(owner, "maity")
    token = _token(created)
    missing = make_client().post(f"/api/v1/join/{token}", json={"code": created["code"]})
    assert missing.json()["error"]["details"]["fields"] == {"client": "missing"}
    agent = flow.agent(make_client, owner)
    listed = owner.get(f"/projects/maintainer/maity/members/{agent.id}/credentials").json()["items"]
    assert listed[0]["client"] == "curl"
    assert listed[0]["resumed_at"] is None  # "never resumed"


def test_concurrent_wrong_codes_burn_after_exactly_three(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    created = flow.join(owner, "maity")
    clients = [make_client(peer=f"203.0.113.{i + 20}") for i in range(8)]

    def guess(client: object) -> str:
        response = flow.exchange(client, {**created, "code": "ZZZZ-ZZZZ-ZZZZ"})  # type: ignore[arg-type]
        return str(response.headers["Maity-Error"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(guess, clients))
    assert outcomes.count("code_invalid") == 3  # exactly three codes were compared
    assert set(outcomes) <= {"code_invalid", "not_found"}
    with migrated.connect() as conn:
        row = conn.execute(select(t.join_link).where(t.join_link.c.id == created["id"])).one()
    assert (row.failed_attempts, row.burned_at is not None) == (3, True)
    assert flow.exchange(make_client(), created).headers["Maity-Error"] == "not_found"


@pytest.mark.parametrize(
    "area", ["hub/`x", "a\n\n## Injected", "[x](https://evil.example)", "../etc", "a/../b", ""]
)
def test_areas_are_plain_paths(owner: flow.Human, area: str) -> None:
    response = owner.post(
        "/projects/maintainer/maity/joins",
        {"agent": {"handle": "aa", "display_name": "A"}, "areas": [area]},
    )
    assert response.json()["error"]["details"]["fields"] == {"areas": "invalid_path"}


def test_ordinary_areas_are_fine(owner: flow.Human) -> None:
    flow.join(owner, "maity", areas=["/", "hub/", "context/", "docs/api.md", "web/js/app.js"])


def test_a_new_instance_of_an_admin_agent_is_the_owners_to_give(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A join that leaves trust and role out takes the member's own: for an agent the
    owner raised to trust `admin`, that is a credential with trust admin, which only an
    owner hands out, even to the agent's own human (§2.3 "The owner's rights")."""
    from tests import factory

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    deputy = flow.human(make_client, migrated, "deputy")
    factory.membership(migrated, project_id, "admin", human_id=deputy.id)
    agent = flow.agent(make_client, deputy, "maintainer/maity")
    members = "/projects/maintainer/maity/members"
    asked = owner.patch(f"{members}/{agent.id}", {"trust": "admin"})
    assert asked.status_code == 202, asked.text  # the deputy's agent: its owner agrees first
    go = deputy.post(f"/requests/{asked.json()['id']}/answer", {"reply_id": "go"})
    assert go.status_code == 200, go.text
    deputy.patch(f"{members}/{agent.id}", {"team": {"max_instances": 3}})
    with caplog.at_level(logging.INFO, logger="maity_hub.access"):
        refused = deputy.post(
            "/projects/maintainer/maity/joins", {"agent": {"id": agent.id}, "new_instance": True}
        )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "owner_only"}
    assert _access_lines(caplog)[-1].endswith(" error=forbidden reason=owner_only")


# --- §3.3 the creator at the exchange ---------------------------------------------------


def _creator(make_client: ClientFactory, migrated: Engine, handle: str, role: str) -> flow.Human:
    from tests import factory

    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    human = flow.human(make_client, migrated, handle)
    factory.membership(migrated, project_id, role, human_id=human.id)
    return human


def _set_trust(migrated: Engine, human: flow.Human, trust: str, *, active: bool = True) -> None:
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership)
            .where(t.membership.c.human_id == human.id)
            .values(trust=trust, active=True if active else None)
        )


@pytest.mark.parametrize(
    ("grant", "now"),
    [
        ({"trust": "admin", "role": "coder"}, "admin"),
        ({"trust": "admin", "role": "proxy"}, "admin"),
    ],
    ids=["trust-admin", "role-proxy"],
)
def test_an_owner_grant_needs_the_creator_still_owner(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    grant: dict[str, str],
    now: str,
) -> None:
    """Trust `admin` and the role `proxy` are an owner's to give (§2.3): a creator who is
    no longer an owner at the exchange voids the join, answered as an unknown one."""
    co_owner = _creator(make_client, migrated, "co-owner", "owner")
    created = flow.join(co_owner, "maity", **grant)
    _set_trust(migrated, co_owner, now)
    refused = flow.exchange(make_client(), created)
    assert (refused.status_code, refused.headers["Maity-Error"]) == (404, "not_found")
    with migrated.connect() as conn:
        joined = conn.execute(
            select(t.membership.c.id).where(t.membership.c.agent_id == created["agent_id"])
        ).first()
    assert joined is None


def test_an_owner_grant_stands_while_the_creator_is_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    co_owner = _creator(make_client, migrated, "co-owner", "owner")
    created = flow.join(co_owner, "maity", trust="admin", role="proxy")
    assert flow.exchange(make_client(), created).status_code == 201


@pytest.mark.parametrize(
    ("trust", "active"), [("member", True), ("admin", False)], ids=["demoted", "left"]
)
def test_areas_and_capabilities_need_the_creator_still_admin(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, trust: str, active: bool
) -> None:
    """A join with areas and capabilities, made with `members:admin`: a creator demoted
    below it, or gone from the project, voids it at the exchange."""
    admin = _creator(make_client, migrated, "an-admin", "admin")
    created = flow.join(admin, "maity", areas=["hub/"], capabilities=["tag"])
    _set_trust(migrated, admin, trust, active=active)
    refused = flow.exchange(make_client(), created)
    assert (refused.status_code, refused.headers["Maity-Error"]) == (404, "not_found")


def test_a_join_stands_while_the_creator_holds_members_admin(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = _creator(make_client, migrated, "an-admin", "admin")
    created = flow.join(admin, "maity", areas=["hub/"], capabilities=["tag"])
    assert flow.exchange(make_client(), created).status_code == 201


def _set_member(migrated: Engine, agent: flow.Agent, **values: object) -> None:
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.agent_id == agent.id).values(**values)
        )


def _instances(migrated: Engine, agent: flow.Agent) -> int:
    query = select(t.credential.c.id).where(t.credential.c.agent_id == agent.id)
    with migrated.connect() as conn:
        return len(conn.execute(query).all())


@pytest.mark.parametrize(
    "raised",
    [{"trust": "admin"}, {"role": "proxy", "role_base": "proxy"}],
    ids=["trust-admin", "role-proxy"],
)
def test_a_new_instance_needs_what_the_member_holds_now(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, raised: dict[str, str]
) -> None:
    """A join for a member adds an instance to the membership as it is at the exchange: an
    admin's join made while the agent was a plain member is void once an owner raised it
    to trust `admin` or the role `proxy`, an owner's to give (§2.3, §3.1)."""
    admin = _creator(make_client, migrated, "an-admin", "admin")
    agent = flow.agent(make_client, admin, "maity")
    _set_member(migrated, agent, max_instances=3)
    created = flow.join(admin, "maity", agent={"id": agent.id}, new_instance=True)
    _set_member(migrated, agent, **raised)
    refused = flow.exchange(make_client(), created)
    assert (refused.status_code, refused.headers["Maity-Error"]) == (404, "not_found")
    assert _instances(migrated, agent) == 1


def test_a_new_instance_follows_a_member_lowered_since(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The other way round: a co-owner's join for an admin agent, the co-owner now an admin
    and the agent lowered to trust `member` meanwhile. The instance gets trust `member`,
    which an admin gives, so the join stands."""
    co_owner = _creator(make_client, migrated, "co-owner", "owner")
    agent = flow.agent(make_client, co_owner, "maity")
    _set_member(migrated, agent, trust="admin", max_instances=3)
    created = flow.join(co_owner, "maity", agent={"id": agent.id}, new_instance=True)
    _set_trust(migrated, co_owner, "admin")
    _set_member(migrated, agent, trust="member")
    joined = flow.exchange(make_client(), created)
    assert joined.status_code == 201, joined.text
    assert _instances(migrated, agent) == 2


# --- a removed member stays removed (§3.3, §6.2) ------------------------------------------


def _open_join_for(
    owner: flow.Human, make_client: ClientFactory, kind: str
) -> tuple[str, dict[str, Any]]:
    """An agent member and an open join naming it, of `kind`: `new_instance`, `replaces`, or
    `first`, a second first join made before the agent became a member through another."""
    if kind == "first":
        first = flow.join(owner, "maity")
        second = flow.join(owner, "maity", agent={"id": first["agent_id"]})
        assert flow.exchange(make_client(), first).status_code == 201
        return first["agent_id"], second
    agent = flow.agent(make_client, owner, "maity")
    team = {"team": {"max_instances": 3}}
    assert owner.patch(f"/projects/maintainer/maity/members/{agent.id}", team).status_code == 200
    body = {"new_instance": True} if kind == "new_instance" else {"replaces": agent.instance}
    return agent.id, flow.join(owner, "maity", agent={"id": agent.id}, **body)


def _join_row(migrated: Engine, join_id: str) -> Any:
    with migrated.connect() as conn:
        return conn.execute(select(t.join_link).where(t.join_link.c.id == join_id)).one()


def _active(migrated: Engine, agent_id: str) -> bool:
    query = select(t.membership.c.id).where(
        t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
    )
    with migrated.connect() as conn:
        return conn.execute(query).first() is not None


KINDS = ["new_instance", "replaces", "first"]


@pytest.mark.parametrize("kind", KINDS)
def test_removing_an_agent_revokes_every_open_join_naming_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, kind: str
) -> None:
    """§6.2: the removal revokes every unused join naming the agent, whatever it adds,
    attributed to whoever removed it; the exchange then answers as for a revoked join."""
    agent_id, created = _open_join_for(owner, make_client, kind)
    assert owner.delete(f"/projects/maintainer/maity/members/{agent_id}").status_code == 200
    row = _join_row(migrated, created["id"])
    assert row.revoked_at is not None
    assert row.revoked_by == owner.id
    refused = flow.exchange(make_client(), created)
    assert (refused.status_code, refused.headers["Maity-Error"]) == (404, "not_found")
    assert not _active(migrated, agent_id)


@pytest.mark.parametrize("kind", KINDS)
def test_an_exchange_never_brings_back_a_removed_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, kind: str
) -> None:
    """§3.3: a join made before the agent's removal brings no membership back at its
    exchange, also where the removal did not revoke it (here: un-revoked by hand, as a
    join older than that rule would be)."""
    agent_id, created = _open_join_for(owner, make_client, kind)
    assert owner.delete(f"/projects/maintainer/maity/members/{agent_id}").status_code == 200
    with migrated.begin() as conn:
        conn.execute(
            update(t.join_link)
            .where(t.join_link.c.id == created["id"])
            .values(revoked_at=None, revoked_by=None)
        )
    refused = flow.exchange(make_client(), created)
    assert (refused.status_code, refused.headers["Maity-Error"]) == (404, "not_found")
    assert not _active(migrated, agent_id)


def test_a_join_made_after_the_removal_brings_the_agent_in_again(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A human who makes a new join after the removal decides anew: it makes a membership."""
    agent = flow.agent(make_client, owner, "maity")
    assert owner.delete(f"/projects/maintainer/maity/members/{agent.id}").status_code == 200
    again = flow.exchange(make_client(), flow.join(owner, "maity", agent={"id": agent.id}))
    assert again.status_code == 201, again.text
    assert _active(migrated, agent.id)
