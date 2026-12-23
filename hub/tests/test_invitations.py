"""docs/api.md §3.4: invitations for humans — issue, list, revoke, the page, accepting —
and registration admitted by an address-bound invitation (§2.7.1)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import (
    access,
    clock,
    events,
    invitation_mail,
    invitations,
    registration,
    registration_mail,
    scopes,
    seats,
)
from maity_hub import tables as t
from maity_hub.auth import email_links
from maity_hub.auth.caller import SESSION_COOKIE, session_id_hash
from maity_hub.middleware import _logged_path
from maity_hub.routes import email_sign_in, joins
from maity_hub.routes import registration as registration_routes
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_device_codes import signed_in_by_code
from tests.test_email_sign_in import ask
from tests.test_email_sign_in import mail as mailed_sign_in
from tests.test_email_sign_in import setup as mail_setup
from tests.test_join_host import join_client
from tests.test_registration import MAIL, PASSWORD, SIGNING, hub, pending
from tests.test_registration_accounts import complete, requested, signed_in

PATH = "/projects/maintainer/maity/invitations"


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    for limiter in (
        joins.EXCHANGE_BY_ADDRESS,
        invitations.PER_PROJECT,
        *vars(registration_routes.LIMITS).values(),
    ):
        limiter.reset()
    registration.BREAKER.reset()
    yield


@pytest.fixture
def mailed(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """What would be mailed: invitation links, and registration mails by kind."""
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        invitation_mail,
        "send",
        lambda conn, *, invitation_id, to, url, **_: sent.append(("invite", to)),
    )
    monkeypatch.setattr(
        registration_mail,
        "send",
        lambda conn, *, kind, to, pending_id=None, **_: sent.append((kind, to)),
    )
    return sent


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def project_id(engine: Engine) -> str:
    with engine.connect() as conn:
        return str(conn.execute(select(t.project.c.id)).scalar_one())


def member(
    make_client: ClientFactory, engine: Engine, handle: str, role: str = "member"
) -> flow.Human:
    """A human who is a member of `maity` with `role`."""
    human = flow.human(make_client, engine, handle)
    factory.membership(engine, project_id(engine), role, human_id=human.id)
    return human


def issue(by: flow.Human, **body: Any) -> dict[str, Any]:
    created = by.post(PATH, body)
    assert created.status_code == 201, created.text
    found: dict[str, Any] = created.json()
    return found


def token_of(invitation: dict[str, Any]) -> str:
    return str(invitation["url"].rsplit("/", 1)[1])


def page(client: Any, token: str) -> Any:
    return client.get(f"/api/v1/invitations/{token}")


def accept(human: flow.Human, token: str) -> Any:
    return human.post(f"/invitations/{token}/accept")


def reason(response: Any) -> Any:
    return response.json()["error"]["details"].get("reason")


def kinds(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event).where(t.event.c.kind.in_(invitations.KINDS)).order_by(t.event.c.seq)
            )
        )


def test_the_admin_team_humans_hear_of_an_invitation_and_of_a_seat(
    owner: flow.Human, migrated: Engine
) -> None:
    """`access.admin_humans`: every active human with trust `owner` or `admin`, never a
    proxy, in the order they joined; the audience of an invitation and of a seat's reset."""
    pid = project_id(migrated)
    admin = factory.human(migrated, "an-admin")
    proxy = factory.human(migrated, "a-proxy")
    plain = factory.human(migrated, "a-member")
    gone = factory.human(migrated, "gone-admin")
    factory.membership(migrated, pid, "coder", trust="admin", human_id=admin)
    factory.membership(migrated, pid, "proxy", trust="admin", human_id=proxy)
    factory.membership(migrated, pid, "coder", trust="member", human_id=plain)
    factory.membership(migrated, pid, "coder", trust="admin", human_id=gone)
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == gone).values(active=None)
        )
    expected = [f"member:{owner.id}", f"member:{admin}"]
    with migrated.connect() as conn:
        assert access.admin_humans(conn, pid) == expected
        also = invitations.audience(conn, pid, f"member:{admin}", f"member:{plain}")
        assert also == [*expected, f"member:{plain}"]
        assert seats._deciders(conn, pid) == expected


# --- issue, list, revoke ----------------------------------------------------------------


def test_an_owner_issues_one_and_its_url_is_shown_once(
    owner: flow.Human, migrated: Engine, mailed: list[tuple[str, str]]
) -> None:
    made = issue(owner, address="Anna@Example.org", note="You review the web side.")
    assert made["id"].startswith("inv-") and (made["trust"], made["role"]) == ("member", "coder")
    assert made["url"].startswith("https://hub.example/invite/")
    assert len(token_of(made)) == 22
    expires = datetime.fromisoformat(made["expires_at"]) - datetime.fromisoformat(
        made["created_at"]
    )
    assert expires == timedelta(days=1)
    assert mailed == [("invite", "Anna@Example.org")]
    listed = owner.get(PATH).json()
    assert [i["id"] for i in listed["items"]] == [made["id"]]
    assert "url" not in listed["items"][0] and token_of(made) not in str(listed)
    with migrated.connect() as conn:
        row = conn.execute(select(t.invitation)).one()
    assert row.token_hash != token_of(made) and row.address_normalized == "anna@example.org"
    [created] = kinds(migrated)
    assert created.payload == {
        "id": made["id"],
        "trust": "member",
        "role": "coder",
        "address_bound": True,
        "handle_bound": False,
    }
    assert created.audience == [f"member:{owner.id}"]


def test_a_note_with_a_lone_surrogate_is_a_control_character(owner: flow.Human) -> None:
    # The escape is JSON text: the test client cannot send a lone surrogate as a str.
    raw = '{"note": "a\\ud800b", "trust": "member", "role": "coder"}'
    refused = owner.client.post(
        f"/api/v1{PATH}",
        content=raw,
        headers={"X-CSRF-Token": owner.csrf, "Content-Type": "application/json"},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"note": "control_character"}


def test_what_issuing_refuses(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    assert owner.post(PATH, {"ttl_seconds": 604_801}).json()["error"]["details"]["fields"] == {
        "ttl_seconds": "out_of_range"
    }
    assert owner.post(PATH, {"ttl_seconds": 59}).status_code == 400
    assert owner.post(PATH, {"note": "x" * 1025}).status_code == 400
    assert owner.post(PATH, {"note": "é" * 513}).status_code == 400  # 1 KiB of UTF-8
    assert owner.post(PATH, {"address": "not an address"}).status_code == 400
    assert owner.post(PATH, {"role": "boss"}).status_code == 400
    admin = member(make_client, migrated, "an-admin", "admin")
    assert issue(admin, role="reviewer")["role"] == "reviewer"
    assert owner.post(PATH, {"role": "member"}).status_code == 400  # the old single role
    for body in ({"trust": "admin"}, {"trust": "owner"}):
        refused = admin.post(PATH, body)
        assert (refused.status_code, reason(refused)) == (403, "owner_only")
    assert issue(owner, trust="owner")["trust"] == "owner"
    plain = member(make_client, migrated, "a-member")
    assert plain.post(PATH, {}).status_code == 403
    assert plain.get(PATH).status_code == 403


def test_no_invitation_names_the_role_proxy(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.3, §3.4: a proxy is an agent (the maintainer's decision of 2026-12-22) and an
    invitation is a person's, so none names the role, at any trust, by an owner or anyone
    else; nothing is created."""
    admin = member(make_client, migrated, "an-admin", "admin")
    for by in (owner, admin):
        for trust in scopes.TRUSTS:
            refused = by.post(PATH, {"trust": trust, "role": "proxy"})
            assert refused.status_code == 400, (trust, refused.text)
            assert refused.json()["error"]["details"]["fields"] == {"role": "proxy_is_for_agents"}
    refused = owner.post(PATH, {"role": "proxy", "handle": "an-admin"})
    assert refused.json()["error"]["details"]["fields"] == {"role": "proxy_is_for_agents"}
    with migrated.connect() as conn:
        assert conn.execute(select(t.invitation.c.id)).all() == []


def _made_proxy(engine: Engine, invitation_id: str) -> None:
    """The invitation as one issued before the rule: role `proxy` at trust `admin`."""
    with engine.begin() as conn:
        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == invitation_id)
            .values(trust="admin", role="proxy")
        )


def test_an_open_invitation_naming_proxy_admits_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: an invitation that names the role `proxy`, open from before the rule, is refused
    at accept (`forbidden`, `proxy_is_for_agents`), and stays as it is: no membership, the
    invitation open for its revocation or expiry. Its page says it admits no registration."""
    made = issue(owner, address="anna@example.org")
    _made_proxy(migrated, made["id"])
    anna = flow.human(make_client, migrated, "anna")
    hold(migrated, anna.id, "anna@example.org")
    refused = accept(anna, token_of(made))
    assert (refused.status_code, reason(refused)) == (403, "proxy_is_for_agents"), refused.text
    with migrated.connect() as conn:
        row = conn.execute(select(t.invitation)).one()
        assert (row.used_at, row.voided_at, row.declined_at) == (None, None, None)
        joined = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == anna.id)
        ).all()
        assert joined == []
        assert not invitations.admits_address(conn, "anna@example.org")
        assert not invitations.admits(conn, row, conn.execute(select(t.project)).one())
    with migrated.begin() as conn:  # the same invitation with another role admits
        conn.execute(update(t.invitation).values(role="coder"))
    taken = accept(anna, token_of(made))
    assert (taken.status_code, taken.json()["role"]) == (201, "coder"), taken.text


def test_a_member_accepting_an_invitation_naming_proxy_is_answered_as_for_any(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: `already_member` is checked before `proxy_is_for_agents`, so a person who is a
    member already gets the answer of any invitation (the decision 1d1db73e, round 2): the
    address-bound invitation is used up, one without an address stays open, and the
    membership is as it was; nobody becomes a proxy."""
    bound = issue(owner, address="anna@example.org")
    unbound = issue(owner)
    _made_proxy(migrated, bound["id"])
    _made_proxy(migrated, unbound["id"])
    anna = flow.human(make_client, migrated, "anna")
    hold(migrated, anna.id, "anna@example.org")
    factory.membership(migrated, project_id(migrated), "coder", human_id=anna.id)
    for made in (bound, unbound):
        refused = accept(anna, token_of(made))
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"]["fields"] == {"token": "already_member"}
    with migrated.connect() as conn:
        rows = {r.id: r for r in conn.execute(select(t.invitation))}
        used = rows[bound["id"]]
        assert (used.used_at is not None, used.used_by) == (True, anna.id)
        assert (used.voided_at, used.declined_at) == (None, None)
        still = rows[unbound["id"]]
        assert (still.used_at, still.voided_at, still.declined_at) == (None, None, None)
        held = conn.execute(
            select(t.membership.c.role, t.membership.c.trust).where(
                t.membership.c.human_id == anna.id
            )
        ).all()
        assert [tuple(m) for m in held] == [("coder", "member")]
    assert [e.kind for e in kinds(migrated)][-1] == "invitation_used"


def test_a_go_on_an_invitation_naming_proxy_withdraws_its_request(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4 "By handle": a `go` on an invitation that names the role `proxy` no longer
    applies: `forbidden`, `proxy_is_for_agents`, the request withdrawn and the invitation
    declined by that withdrawal; the person is no member."""
    person = flow.human(make_client, migrated, "anna")
    made = issue(owner, handle="anna")
    _made_proxy(migrated, made["id"])
    [pending] = person.get("/requests").json()["items"]
    refused = person.post(f"/requests/{pending['id']}/answer", {"reply_id": "go"})
    assert (refused.status_code, reason(refused)) == (403, "proxy_is_for_agents"), refused.text
    assert person.get(f"/requests/{pending['id']}").json()["status"] == "withdrawn"
    with migrated.connect() as conn:
        row = conn.execute(select(t.invitation)).one()
        assert (row.used_at, row.declined_at is not None) == (None, True)
        joined = conn.execute(
            select(t.membership.c.id).where(t.membership.c.human_id == person.id)
        ).all()
        assert joined == []


def test_a_lone_surrogate_in_the_note_is_refused_and_an_emoji_is_not(owner: flow.Human) -> None:
    # The note's reason for a character the plain-text rule refuses (§1.7.1, §3.4).
    refused = owner.raw("POST", PATH, b'{"note": "a \\ud800 b"}')
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"note": "control_character"}
    made = owner.raw("POST", PATH, b'{"note": "\\ud83d\\ude42 welcome"}')
    assert made.status_code == 201, made.text


def test_an_agent_never_touches_invitations(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    lead = flow.agent(make_client, owner, role="admin")
    made = issue(owner)
    assert lead.post(PATH, {}).status_code == 403
    assert lead.get(PATH).status_code == 403
    revoked = lead.client.delete(f"/api/v1{PATH}/{made['id']}", headers=lead.auth | lead.key())
    assert revoked.status_code == 403
    # An admin agent reads every event of the project, but not these (§3.4, §8.2).
    seen = lead.get("/projects/maintainer/maity/events?after=0").json()["items"]
    assert not [e for e in seen if e["kind"] in invitations.KINDS]


def test_twenty_an_hour_per_project(owner: flow.Human) -> None:
    for _ in range(20):
        issue(owner)
    assert owner.post(PATH, {}).status_code == 429


def test_revoking_and_what_cannot_be_revoked(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner)
    first = owner.delete(f"{PATH}/{made['id']}")
    assert first.status_code == 200 and first.json()["revoked_at"]
    again = owner.delete(f"{PATH}/{made['id']}")
    assert again.status_code == 200 and again.json() == first.json()
    assert page(make_client(), token_of(made)).status_code == 404
    revoked_guest = flow.human(make_client, migrated, "late")
    assert accept(revoked_guest, token_of(made)).status_code == 404
    expired = issue(owner)
    with migrated.begin() as conn:
        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == expired["id"])
            .values(expires_at=clock.now() - timedelta(seconds=1))
        )
    too_late = owner.delete(f"{PATH}/{expired['id']}")
    assert too_late.json()["error"]["details"] == {"from": "expired", "to": "revoked"}
    used = issue(owner)
    guest = flow.human(make_client, migrated, "guest")
    assert accept(guest, token_of(used)).status_code == 201
    refused = owner.delete(f"{PATH}/{used['id']}")
    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == {"from": "used", "to": "revoked"}
    assert owner.delete(f"{PATH}/inv-unknown").status_code == 404
    assert [e.kind for e in kinds(migrated)] == [
        "invitation_created",
        "invitation_revoked",
        "invitation_created",
        "invitation_created",
        "invitation_used",
    ]  # the second DELETE told nobody again


def test_the_list_keeps_each_ended_one_thirty_days_from_its_end(
    owner: flow.Human, migrated: Engine
) -> None:
    """§3.4: open ones, and used, revoked, voided or expired ones by the time they ended."""
    made = {name: issue(owner) for name in ("open", "old_revoked", "revoked", "voided",
                                            "expired", "old_expired")}  # fmt: skip
    now = clock.now()
    long_ago, lately = now - timedelta(days=31), now - timedelta(days=2)
    changes: dict[str, dict[str, Any]] = {
        "old_revoked": {"revoked_at": long_ago, "expires_at": now - timedelta(days=29)},
        "revoked": {"revoked_at": lately},
        "voided": {"voided_at": lately, "void_reason": "issuer"},
        "expired": {"expires_at": lately},
        "old_expired": {"expires_at": long_ago},
    }
    with migrated.begin() as conn:
        for name, values in changes.items():
            conn.execute(
                update(t.invitation).where(t.invitation.c.id == made[name]["id"]).values(**values)
            )
    listed = {i["id"] for i in owner.get(PATH).json()["items"]}
    assert listed == {made[n]["id"] for n in ("open", "revoked", "voided", "expired")}
    first = owner.get(f"{PATH}?limit=3").json()
    rest = owner.get(f"{PATH}?limit=3&cursor={first['next_cursor']}").json()
    assert len(first["items"]) == 3 and rest["next_cursor"] is None
    assert {i["id"] for i in first["items"] + rest["items"]} == listed


# --- the page ---------------------------------------------------------------------------


def test_the_page_says_who_invites_to_what(owner: flow.Human, make_client: ClientFactory) -> None:
    made = issue(owner, role="reviewer", note="Welcome.")
    shown = page(make_client(), token_of(made))
    assert shown.status_code == 200
    assert shown.json() == {
        "project": {
            "slug": "maity",
            "full_name": "maintainer/maity",
            "name": "Maity",
            "logo_url": None,
        },
        "trust": "member",
        "role": "reviewer",
        "invited_by": {
            "display_name": shown.json()["invited_by"]["display_name"],
            "handle": "maintainer",
        },
        "note": "Welcome.",
        "expires_at": made["expires_at"],
        "address_bound": False,
        "registration": "sign_in_only",  # a fresh instance is closed and has no mail
        "restricted_texts": False,  # no restricted-access setting
    }
    # The inviter's handle is the only one the page carries (§3.4).
    rest = {key: value for key, value in shown.json().items() if key != "invited_by"}
    assert "handle" not in str(rest)
    assert token_of(made) not in shown.text


def test_the_page_says_whether_the_new_member_reads_the_restricted_texts(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4: `true` under `all_except` for an invitation above `guest`, `false` otherwise;
    from the project and the invitation alone, the same for every reader."""
    member_level, guest_level = issue(owner), issue(owner, trust="guest", role="coder")
    anna = member(make_client, migrated, "anna")
    visitor = make_client()

    def shown(made: dict[str, Any], client: Any = visitor) -> Any:
        response = page(client, token_of(made))
        assert response.status_code == 200, response.text
        return response.json()["restricted_texts"]

    def stored(value: Any) -> None:
        with migrated.begin() as conn:
            settings = dict(conn.execute(select(t.project.c.settings)).scalar_one() or {})
            settings["restricted_access"] = value
            conn.execute(update(t.project).values(settings=settings))
        joins.EXCHANGE_BY_ADDRESS.reset()  # each step its own room under 10 a minute (§3.4)

    assert (shown(member_level), shown(guest_level)) == (False, False)  # no setting
    stored({"mode": "all_except", "members": []})
    assert (shown(member_level), shown(guest_level)) == (True, False)
    # A list that names someone changes nothing: no person is looked at, nor who reads.
    stored({"mode": "all_except", "members": [owner.id, anna.id]})
    assert (shown(member_level), shown(member_level, anna.client)) == (True, True)
    stored({"mode": "nobody_except", "members": [owner.id]})
    assert (shown(member_level), shown(guest_level)) == (False, False)
    stored(None)
    assert shown(member_level) is False


def test_the_page_is_one_not_found_for_every_dead_token(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    visitor = make_client()
    expired = issue(owner, ttl_seconds=60)
    with migrated.begin() as conn:
        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == expired["id"])
            .values(expires_at=clock.now() - timedelta(seconds=1))
        )
    answers = [page(visitor, "A" * 22), page(visitor, token_of(expired))]
    assert {a.status_code for a in answers} == {404}
    assert answers[0].json() == answers[1].json()


@pytest.mark.parametrize(
    ("env", "bound", "expected"),
    [
        ({"MAITY_REGISTRATION": "open"}, False, "sign_in_or_register"),
        ({}, True, "sign_in_or_register"),  # closed, with mail: an address-bound one admits
        ({}, False, "sign_in_only"),  # an unbound one admits nobody to register
        ({"MAITY_REGISTRATION": "allowlist", "MAITY_REGISTRATION_DOMAINS": "@x.org"}, True,
         "sign_in_or_register"),
    ],
)  # fmt: skip
def test_registration_on_the_page_follows_the_instance_and_the_invitation(
    owner: flow.Human,
    make_client: ClientFactory,
    env: dict[str, str],
    bound: bool,
    expected: str,
) -> None:
    settings = hub(MAITY_MAIL_SIGNING_KEY=SIGNING, **MAIL, **env)
    visitor = make_client(mail=settings.mail, registration=settings.registration)
    made = issue(owner, **({"address": "anna@example.org"} if bound else {}))
    assert page(visitor, token_of(made)).json()["registration"] == expected


def test_no_mail_no_registration_on_the_page(owner: flow.Human, make_client: ClientFactory) -> None:
    settings = hub(MAITY_REGISTRATION="open")
    visitor = make_client(mail=settings.mail, registration=settings.registration)
    made = issue(owner, address="anna@example.org")
    assert page(visitor, token_of(made)).json()["registration"] == "sign_in_only"


def test_the_page_and_accept_share_the_join_exchange_limit(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    visitor = make_client(peer="198.51.100.20")
    made = issue(owner)
    answers = [page(visitor, token_of(made)).status_code for _ in range(11)]
    assert answers == [200] * 10 + [429]


def test_the_join_host_never_serves_the_page(owner: flow.Human, make_client: ClientFactory) -> None:
    made = issue(owner)
    answer = join_client(make_client).get(
        f"/api/v1/invitations/{token_of(made)}", follow_redirects=False
    )
    assert answer.status_code in (302, 404) and "invited_by" not in answer.text


def test_the_token_is_masked_in_the_log() -> None:
    assert _logged_path({"path": "/api/v1/invitations/9fK2abc/accept"}) == (
        "/api/v1/invitations/…/accept"
    )


# --- the link's host (§3.4, §1.1) -------------------------------------------------------


def test_an_invitation_goes_out_over_the_join_host_by_default_when_there_is_one(
    make_client: ClientFactory, migrated: Engine, mailed: list[tuple[str, str]]
) -> None:
    from tests.test_join_host import JOIN, PUBLIC, hosted_human

    owner = hosted_human(make_client, migrated, "hosted")
    flow.project(owner)
    path = f"/projects/{owner.handle}/maity/invitations"
    over_join = owner.post(path, {"address": "anna@example.org"}).json()
    assert over_join["via"] == "join"
    assert over_join["url"] == f"{JOIN}/i/{token_of(over_join)}"
    over_public = owner.post(path, {"via": "public"}).json()
    assert over_public["via"] == "public"
    assert over_public["url"] == f"{PUBLIC}/invite/{token_of(over_public)}"
    listed = {i["id"]: i["via"] for i in owner.get(path).json()["items"]}
    assert listed == {over_join["id"]: "join", over_public["id"]: "public"}
    # The same token opens the invitation page in both shapes, whatever `via` says.
    visitor = make_client(peer="198.51.100.21")
    assert page(visitor, token_of(over_join)).status_code == 200
    assert page(visitor, token_of(over_public)).status_code == 200
    assert mailed == [("invite", "anna@example.org")]


def test_the_mailed_link_is_the_one_in_the_url(
    make_client: ClientFactory, migrated: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_join_host import JOIN, hosted_human

    links: list[str] = []
    monkeypatch.setattr(
        invitation_mail,
        "send",
        lambda conn, *, invitation_id, to, url, **_: links.append(url),
    )
    owner = hosted_human(make_client, migrated, "hosted")
    flow.project(owner)
    made = owner.post(f"/projects/{owner.handle}/maity/invitations", {"address": "a@example.org"})
    assert links == [made.json()["url"]] and links[0].startswith(f"{JOIN}/i/")


def test_without_a_join_host_the_link_is_the_pages_and_via_join_is_invalid(
    owner: flow.Human,
) -> None:
    made = issue(owner)
    assert made["via"] == "public" and made["url"].startswith("https://hub.example/invite/")
    refused = owner.post(PATH, {"via": "join"})
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"] == {"via": "no_join_host"}
    assert owner.post(PATH, {"via": "elsewhere"}).json()["error"]["code"] == "invalid"
    assert [i["via"] for i in owner.get(PATH).json()["items"]] == ["public"]  # nothing was made


def test_an_invitation_stored_without_a_host_reads_public(
    owner: flow.Human, migrated: Engine
) -> None:
    """What the migration leaves on the invitations that exist: the server default."""
    made = issue(owner)
    with migrated.begin() as conn:
        row = dict(conn.execute(select(t.invitation)).one()._mapping)
        conn.execute(t.invitation.delete())
        row.pop("via")
        conn.execute(t.invitation.insert().values(**row))
    assert [i["via"] for i in owner.get(PATH).json()["items"]] == ["public"]
    assert made["via"] == "public"


# --- accepting --------------------------------------------------------------------------


def test_accepting_makes_a_member_and_uses_the_invitation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner, role="reviewer")
    guest = flow.human(make_client, migrated, "guest")
    joined = accept(guest, token_of(made))
    assert joined.status_code == 201, joined.text
    shown = joined.json()
    assert (shown["id"], shown["trust"], shown["role"], shown["kind"]) == (
        guest.id,
        "member",
        "reviewer",
        "human",
    )
    assert guest.get("/projects/maintainer/maity").status_code == 200
    owners_view = owner.get(f"/projects/maintainer/maity/members/{owner.id}").json()
    guests_view = owner.get(f"/projects/maintainer/maity/members/{guest.id}").json()
    for key in ("briefing", "briefing_version", "briefing_by"):  # as every human starts
        assert guests_view.get(key) == owners_view.get(key), key
    used = owner.get(PATH).json()["items"][0]
    assert used["used_by"] == guest.id and used["used_at"]
    with migrated.connect() as conn:
        joined_event = conn.execute(
            select(t.event).where(t.event.c.kind == "member_joined").order_by(t.event.c.seq.desc())
        ).first()
    assert joined_event is not None and joined_event.payload["id"] == guest.id
    assert [e.kind for e in kinds(migrated)] == ["invitation_created", "invitation_used"]
    assert accept(guest, token_of(made)).status_code == 404  # used: as if it never was


def test_accepting_needs_a_session(owner: flow.Human, make_client: ClientFactory) -> None:
    made = issue(owner)
    assert make_client().post(f"/api/v1/invitations/{token_of(made)}/accept").status_code == 401


def test_a_closed_project_and_a_pending_account_accept_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner)
    guest = flow.human(make_client, migrated, "guest")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == guest.id).values(account_status="pending")
        )
    waiting = accept(guest, token_of(made))
    assert (waiting.status_code, reason(waiting)) == (403, "account_pending")
    unknown = accept(guest, "A" * 22)  # the same: a pending account learns nothing
    assert (unknown.status_code, reason(unknown)) == (403, "account_pending")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == guest.id).values(account_status="active")
        )
        conn.execute(update(t.project).values(state="archived"))
    closed = accept(guest, token_of(made))
    assert (closed.status_code, closed.json()["error"]["code"]) == (409, "project_closed")
    assert owner.get(PATH).json()["items"][0]["used_at"] is None  # it waits


def _by_mail(client: Any, engine: Engine, human_id: str, how: str) -> flow.Human:
    """`ada`, signed in on `client` by a link or a code from her mailbox (§2.6.3): a session
    fresh from the sign-in, as the real routes make it."""
    assert ask(client).status_code == 202
    url, code = mailed_sign_in(engine)
    if how == "email_link":
        client.get(url, headers={"sec-fetch-site": "same-origin"})
        done = client.post(
            url,
            data={"form": client.cookies.get("maity_form")},
            headers={"sec-fetch-site": "same-origin"},
            follow_redirects=False,
        )
        assert done.status_code == 303, done.text
    else:
        done = client.post(
            "/api/v1/auth/email-code",
            json={"code": code},
            headers={"x-csrf-token": client.cookies.get("maity_csrf", "")},
        )
        assert done.status_code == 200, done.text
    session = client.get("/api/v1/auth/session").json()
    ada = flow.Human(client, session["csrf_token"], human_id, "ada")
    current = [s for s in ada.get("/auth/sessions").json()["items"] if s["current"]]
    assert [(s["method"], s["good_standing"]) for s in current] == [(how, False)]
    return ada


@dataclass
class Ada:
    """`ada` with two sessions on one client (one app, one portal: a second client on the
    same app would cross event loops on MariaDB's async pool): an earlier password session
    and a session fresh from her mailbox. The client presents the mailbox session; the
    password session's cookie is swapped in only for the confirm."""

    client: Any
    id: str
    by_mail: flow.Human
    mail_cookie: str
    password_cookie: str
    password_csrf: str

    def present(self, cookie: str) -> None:
        self.client.cookies.delete(SESSION)
        self.client.cookies.set(SESSION, cookie)

    def confirm_from_password(self) -> Any:
        """The "This was me" on the mailbox session, from her password session (§2.6.5)."""
        mine = [s for s in self.by_mail.get("/auth/sessions").json()["items"] if s["current"]]
        self.present(self.password_cookie)
        try:
            return flow.Human(self.client, self.password_csrf, self.id, "ada").post(
                f"/auth/sessions/{mine[0]['id']}/confirm"
            )
        finally:
            self.present(self.mail_cookie)

    def mail_session(self, **values: Any) -> None:
        """Set columns of the mailbox session's row (a way into good standing, §2.6.5)."""
        with self.client.app.state.engine.begin() as conn:
            conn.execute(
                update(t.human_session)
                .where(t.human_session.c.id_hash == session_id_hash(self.mail_cookie))
                .values(**values)
            )


SESSION = SESSION_COOKIE


def ada_by_mail(
    make_client: ClientFactory, engine: Engine, monkeypatch: pytest.MonkeyPatch, how: str
) -> Ada:
    """`ada` signed in by password first (the earlier session, which may confirm the later
    one), then on the same client by a link or a code from her mailbox."""
    monkeypatch.setattr(email_sign_in, "LIMITS", email_links.RequestLimits())
    client, ada_id = mail_setup(make_client, engine)
    assert factory.login(client, ada_id, engine=engine).status_code == 200
    password_cookie = str(client.cookies.get(SESSION))
    password_csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    with engine.begin() as conn:  # strictly earlier than the mailbox session
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.human_id == ada_id)
            .values(created_at=clock.now() - timedelta(minutes=1))
        )
    client.cookies.delete(SESSION)  # else the mail sign-in ends the session it is shown
    by_mail = _by_mail(client, engine, ada_id, how)
    return Ada(
        client, ada_id, by_mail, str(client.cookies.get(SESSION)), password_cookie, password_csrf
    )


@pytest.mark.parametrize("how", ["email_link", "email_code"])
def test_a_session_fresh_from_the_mailbox_accepts_nothing(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    """§3.4, §2.6.5: accepting needs a session in good standing; one signed in from the
    mailbox is not, until an allowed session confirms it."""
    made = issue(owner)
    two = ada_by_mail(make_client, migrated, monkeypatch, how)
    ada = two.by_mail
    refused = accept(ada, token_of(made))
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "forbidden"
    assert reason(refused) == "not_in_good_standing"
    unknown = accept(ada, "A" * 22)  # the same: it learns nothing of the token
    assert (unknown.status_code, reason(unknown)) == (403, "not_in_good_standing")
    with migrated.connect() as conn:
        assert (
            conn.execute(select(t.membership.c.id).where(t.membership.c.human_id == ada.id)).first()
            is None
        )
    assert owner.get(PATH).json()["items"][0]["used_at"] is None  # it stays open
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]
    # "This was me" from her password session puts the mailbox session in good standing.
    confirmed = two.confirm_from_password()
    assert confirmed.status_code == 200, confirmed.text
    joined = accept(ada, token_of(made))
    assert joined.status_code == 201, joined.text
    assert owner.get(PATH).json()["items"][0]["used_by"] == ada.id


@dataclass
class ByCode:
    """A human with two sessions: `desk`, signed in by password, and `phone`, a session the
    desk approved by a device code (§2.6.2) — not in good standing until it is confirmed."""

    desk: flow.Human
    phone: flow.Human

    def confirm_from_desk(self) -> Any:
        """The "This was me" on the phone's session, from the desk that approved it (§2.6.5)."""
        mine = self.phone.get("/auth/session").json()["session_id"]
        return self.desk.post(f"/auth/sessions/{mine}/confirm")


def by_device_code(make_client: ClientFactory, engine: Engine, handle: str) -> ByCode:
    desk = flow.human(make_client, engine, handle)
    phone = signed_in_by_code(make_client, desk)
    current = [s for s in phone.get("/auth/sessions").json()["items"] if s["current"]]
    assert [(s["method"], s["good_standing"]) for s in current] == [("device_code", False)]
    return ByCode(desk, phone)


def test_a_device_code_session_accepts_nothing(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§3.4, §2.6.5: a session a device code made is not in good standing either, approved
    from a signed-in device as it is, until that device confirms it."""
    made = issue(owner)
    guest = by_device_code(make_client, migrated, "guest")
    refused = accept(guest.phone, token_of(made))
    assert (refused.status_code, reason(refused)) == (403, "not_in_good_standing")
    assert owner.get(PATH).json()["items"][0]["used_at"] is None  # it stays open
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]
    assert guest.confirm_from_desk().status_code == 200
    joined = accept(guest.phone, token_of(made))
    assert joined.status_code == 201, joined.text


# Every way into good standing (§2.6.5, §2.8.2) on the mailbox session's row: the method a
# password or a registration gives, or the second factor TOTP or a recovery code gives.
STANDING = {
    "password": {"method": "password"},
    "register": {"method": "register"},
    "totp": {"second_factor": "totp"},
    "recovery_code": {"second_factor": "recovery_code"},
}


@pytest.mark.parametrize("way", sorted(STANDING))
def test_every_way_into_good_standing_accepts(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
) -> None:
    made = issue(owner)
    two = ada_by_mail(make_client, migrated, monkeypatch, "email_link")
    two.mail_session(**STANDING[way])
    current = [s for s in two.by_mail.get("/auth/sessions").json()["items"] if s["current"]]
    assert current[0]["good_standing"] is True
    joined = accept(two.by_mail, token_of(made))
    assert joined.status_code == 201, joined.text


def test_a_password_session_accepts(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The session `flow.human` makes signs in by password: in good standing (§2.6.5)."""
    made = issue(owner)
    guest = flow.human(make_client, migrated, "guest")
    current = [s for s in guest.get("/auth/sessions").json()["items"] if s["current"]]
    assert [(s["method"], s["good_standing"]) for s in current] == [("password", True)]
    assert accept(guest, token_of(made)).status_code == 201


def hold(engine: Engine, human_id: str, address: str, status: str = "verified") -> None:
    """The notification settings of `human_id`, with `address` in `status` (§18.4)."""
    held = status in ("verified", "disabled")
    with engine.begin() as conn:
        conn.execute(
            t.notification_settings.insert().values(
                human_id=human_id,
                preferences={},
                address=address if held else None,
                address_normalized=address.strip().lower() if held else None,
                address_status=status,
                pending_address=None if held else address,
                epoch=0,
                hard_failures=0,
                updated_at=clock.now(),
            )
        )


def test_an_address_bound_invitation_is_for_that_address(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner, address="Anna@Example.org")
    guest = flow.human(make_client, migrated, "guest")
    mismatch = accept(guest, token_of(made))  # no address at all
    assert (mismatch.status_code, reason(mismatch)) == (403, "invitation_address_mismatch")
    hold(migrated, guest.id, "bob@example.org")
    other = accept(guest, token_of(made))
    assert (other.status_code, reason(other)) == (403, "invitation_address_mismatch")
    with migrated.begin() as conn:  # the account's address changes to the invited one
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == guest.id)
            .values(address="Anna@Example.org ", address_normalized="anna@example.org")
        )
    assert accept(guest, token_of(made)).status_code == 201


@pytest.mark.parametrize(
    ("status", "address"),
    [("verified", "anna@example.org"), ("disabled", "anna@example.org"), ("pending", None)],
)
def test_the_account_address_is_the_verified_one_only(
    owner: flow.Human,
    migrated: Engine,
    make_client: ClientFactory,
    status: str,
    address: str | None,
) -> None:
    guest = flow.human(make_client, migrated, "guest")
    hold(migrated, guest.id, "anna@example.org", status)
    with migrated.connect() as conn:
        assert invitations.account_address(conn, guest.id) == address
        assert invitations.account_address(conn, "hum-nobody") is None


def test_an_unverified_address_does_not_accept_an_address_bound_invitation(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner, address="anna@example.org")
    guest = flow.human(make_client, migrated, "guest")
    hold(migrated, guest.id, "anna@example.org", "pending")  # asked for, not proven
    refused = accept(guest, token_of(made))
    assert (refused.status_code, reason(refused)) == (403, "invitation_address_mismatch")


def test_registering_with_the_invited_address_then_accepting_runs_through(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = issue(owner, address="anna@example.org")
    closed = hub(MAITY_MAIL_SIGNING_KEY=SIGNING, MAITY_REGISTRATION_APPROVAL="automatic", **MAIL)
    row = requested(make_client, migrated, closed, address="anna@example.org")
    done = complete(migrated, closed, row.id, handle="anna-lee")
    assert (done.kind, done.account_status) == ("created", "active")
    anna = signed_in(make_client, done)
    accepted = accept(anna, token_of(made))
    assert accepted.status_code == 201, accepted.text
    assert owner.get(PATH).json()["items"][0]["used_by"] == anna.id


def test_a_member_already_and_two_invitations_for_one_person(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    first, second = issue(owner), issue(owner)
    guest = flow.human(make_client, migrated, "guest")
    assert accept(guest, token_of(first)).status_code == 201
    again = accept(guest, token_of(second))
    assert again.status_code == 400
    assert again.json()["error"]["details"]["fields"] == {"token": "already_member"}
    assert owner.get(PATH).json()["items"][0]["used_at"] is None  # open for someone else
    assert accept(owner, token_of(second)).status_code == 400  # the owner is one too


def test_an_address_bound_invitation_of_a_member_is_used_up(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
) -> None:
    guest = member(make_client, migrated, "guest")
    made = issue(owner, address="guest@example.org")
    hold(migrated, guest.id, "guest@example.org")
    assert accept(guest, token_of(made)).status_code == 400
    assert owner.get(PATH).json()["items"][0]["used_by"] == guest.id


def test_an_issuer_who_lost_the_authority_voids_it(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = member(make_client, migrated, "an-admin", "admin")
    made = issue(admin)
    with migrated.begin() as conn:  # demoted between issue and accept
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == admin.id).values(trust="member")
        )
    guest = flow.human(make_client, migrated, "guest")
    void = accept(guest, token_of(made))
    assert (void.status_code, reason(void)) == (403, "invitation_void")
    listed = owner.get(PATH).json()["items"][0]
    assert listed["voided_at"] and listed["used_at"] is None
    voided = kinds(migrated)[-1]
    assert voided.kind == "invitation_voided" and f"member:{admin.id}" in voided.audience
    assert voided.payload == {
        "id": made["id"],
        "trust": "member",
        "role": "coder",
        "address_bound": False,
        "handle_bound": False,
    }
    assert accept(guest, token_of(made)).status_code == 404


def test_a_suspended_issuers_invitation_admits_nobody(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    admin = member(make_client, migrated, "an-admin", "admin")
    made = issue(admin)
    with migrated.begin() as conn:  # suspended between issue and accept (§16.8)
        conn.execute(
            update(t.human).where(t.human.c.id == admin.id).values(suspended_at=clock.now())
        )
    guest = flow.human(make_client, migrated, "guest")
    void = accept(guest, token_of(made))
    assert (void.status_code, reason(void)) == (403, "invitation_void")


def test_an_owner_invitation_needs_the_issuer_still_owner(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    second = member(make_client, migrated, "co-owner", "owner")
    made = issue(second, trust="admin")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == second.id).values(trust="admin")
        )
    guest = flow.human(make_client, migrated, "guest")
    assert reason(accept(guest, token_of(made))) == "invitation_void"


def test_two_accepts_at_once_use_it_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The second waits for the first's project lock and then finds it used. SQLite
    serialises every writer anyway, so this runs on PostgreSQL and MariaDB. The first
    transaction is released on every exit before the worker is joined."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite serialises writers; the lock is for the server databases")
    made = issue(owner)
    guest = flow.human(make_client, migrated, "guest")
    first = migrated.connect()
    started, answered = threading.Event(), threading.Event()

    def second() -> int:
        started.set()
        status = int(accept(guest, token_of(made)).status_code)
        answered.set()
        return status

    pool = ThreadPoolExecutor(max_workers=1)
    first_tx = first.begin()
    try:
        events.lock_project(first, project_id(migrated))
        first.execute(
            update(t.invitation)
            .where(t.invitation.c.id == made["id"])
            .values(used_at=clock.now(), used_by=owner.id)
        )
        waiting = pool.submit(second)
        assert started.wait(timeout=10)
        assert not answered.wait(timeout=0.5)  # held by the first
        first_tx.commit()
        assert waiting.result(timeout=10) == 404
    finally:
        if first_tx.is_active:
            first_tx.rollback()
        first.close()
        pool.shutdown(wait=True, cancel_futures=True)


def _held(migrated: Engine, change: Any, call: Any) -> Any:
    """`change` (a held transaction under the project's lock) commits while `call`
    waits for that lock; returns `call`'s answer. Released before the worker is joined."""
    first = migrated.connect()
    started, answered = threading.Event(), threading.Event()

    def other() -> Any:
        started.set()
        found = call()
        answered.set()
        return found

    pool = ThreadPoolExecutor(max_workers=1)
    first_tx = first.begin()
    try:
        events.lock_project(first, project_id(migrated))
        change(first)
        waiting = pool.submit(other)
        assert started.wait(timeout=10)
        assert not answered.wait(timeout=0.5)  # held by the first
        first_tx.commit()
        return waiting.result(timeout=10)
    finally:
        if first_tx.is_active:
            first_tx.rollback()
        first.close()
        pool.shutdown(wait=True, cancel_futures=True)


def test_an_accept_that_wins_leaves_nothing_to_revoke(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A revocation waits for an accept in flight and then finds it used (§3.4)."""
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite serialises writers; the lock is for the server databases")
    made = issue(owner)

    def use(conn: Any) -> None:
        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == made["id"])
            .values(used_at=clock.now(), used_by=owner.id)
        )

    answer = _held(migrated, use, lambda: owner.delete(f"{PATH}/{made['id']}"))
    assert answer.status_code == 409
    assert answer.json()["error"]["details"] == {"from": "used", "to": "revoked"}
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]


def test_two_revocations_tell_once(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    if migrated.dialect.name == "sqlite":
        pytest.skip("SQLite serialises writers; the lock is for the server databases")
    made = issue(owner)
    path = f"{PATH}/{made['id']}"

    def revoke(conn: Any) -> None:
        conn.execute(
            update(t.invitation)
            .where(t.invitation.c.id == made["id"])
            .values(revoked_at=clock.now())
        )

    answer = _held(migrated, revoke, lambda: owner.delete(path))
    assert answer.status_code == 200 and answer.json()["revoked_at"]
    assert [e.kind for e in kinds(migrated)] == ["invitation_created"]  # the waiter told no one


# --- registration admitted by an invitation (§2.7.1) ------------------------------------


def test_closed_registers_an_invited_address_and_answers_every_address_alike(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    mailed: list[tuple[str, str]],
) -> None:
    settings = hub(MAITY_MAIL_SIGNING_KEY=SIGNING, **MAIL)  # closed, with mail
    visitor = make_client(mail=settings.mail, registration=settings.registration)
    made = issue(owner, address="anna@example.org")
    issue(owner)  # an unbound one admits nobody
    mailed.clear()

    def register(given: str) -> Any:
        return visitor.post("/api/v1/auth/register", json={"address": given, "password": PASSWORD})

    answers = [register("Anna@Example.org"), register("bob@example.org")]
    assert [(a.status_code, a.json()) for a in answers] == [(202, {"expires_in": 86400})] * 2
    assert [row.address_normalized for row in pending(migrated)] == ["anna@example.org"]
    assert mailed == [("register_link", "Anna@Example.org")]
    owner.delete(f"{PATH}/{made['id']}")  # it stops admitting
    mailed.clear()
    assert register("anna@example.org").status_code == 202
    assert mailed == []


def test_an_invitation_whose_issuer_lost_authority_admits_nobody_to_register(
    owner: flow.Human,
    make_client: ClientFactory,
    migrated: Engine,
    mailed: list[tuple[str, str]],
) -> None:
    settings = hub(MAITY_MAIL_SIGNING_KEY=SIGNING, **MAIL)
    visitor = make_client(mail=settings.mail, registration=settings.registration)
    admin = member(make_client, migrated, "an-admin", "admin")
    issue(admin, address="anna@example.org")
    with migrated.begin() as conn:
        conn.execute(
            update(t.membership).where(t.membership.c.human_id == admin.id).values(active=None)
        )
    mailed.clear()
    answer = visitor.post(
        "/api/v1/auth/register", json={"address": "anna@example.org", "password": PASSWORD}
    )
    assert answer.status_code == 202 and mailed == [] and pending(migrated) == []


# --- the invitation's mail (§3.4, §18.5) ----------------------------------------------------


def test_an_address_bound_invitation_is_mailed_when_mail_is_on(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_notification_address import outbox_rows, with_mail

    owner = with_mail(make_client, migrated)
    flow.project(owner)
    made = owner.post(
        "/projects/maintainer/maity/invitations",
        {
            "address": "new@example.org",
            "trust": "member",
            "role": "reviewer",
            "note": "Hi! See https://evil.example",
        },
    )
    assert made.status_code == 201, made.text
    [mail] = [r for r in outbox_rows(migrated) if r.recipient == "new@example.org"]
    assert mail.kind == "invitation"  # a budget of its own, never security mail's (§16.2)
    from maity_hub.mail import outbox

    assert outbox.BUDGETS["invitation"] == "invitation_max_per_hour"
    assert "invitation" not in outbox.DROPPED_OVER_BUDGET  # over it, queued like security mail
    assert mail.subject.startswith("[Maity] ") and "Maity" in mail.subject
    for shown in (made.json()["url"], "maintainer/maity", "member", "reviewer", "Hi!"):
        assert shown in mail.body, shown
    # By display name and handle, as the invitation page shows the inviter (§3.4).
    assert " (@maintainer) invites you to the Maity project " in mail.body
    assert "(@maintainer)" not in mail.subject
    assert "https://evil.example" not in mail.body and "evil[.]example" in mail.body  # §18.5
    unbound = owner.post("/projects/maintainer/maity/invitations", {})
    assert unbound.status_code == 201
    assert len([r for r in outbox_rows(migrated) if r.subject == mail.subject]) == 1


def test_without_mail_nothing_is_queued_and_the_inviter_passes_the_link_on(
    make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_notification_address import outbox_rows

    owner = flow.human(make_client, migrated)
    flow.project(owner)
    made = owner.post("/projects/maintainer/maity/invitations", {"address": "new@example.org"})
    assert made.status_code == 201 and made.json()["url"]
    assert [r for r in outbox_rows(migrated) if r.recipient == "new@example.org"] == []
