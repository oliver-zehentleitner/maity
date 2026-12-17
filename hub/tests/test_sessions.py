"""The session list, login `next` and session fixation (docs/api.md §2.1, §2.6.5)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.auth.caller import SESSION_COOKIE, session_id_hash
from maity_hub.db import migrate
from maity_hub.routes import auth as auth_routes
from tests import concurrency, factory, flow
from tests.conftest import ClientFactory
from tests.test_mentions import agent_named

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:142.0) Gecko/20100101 Firefox/142.0"
SAFARI_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)


def sign_in(
    make_client: ClientFactory, handle: str = "maintainer", agent: str = FIREFOX, **body: Any
) -> flow.Human:
    client = make_client()
    response = factory.login_handle(client, handle, headers={"User-Agent": agent}, **body)
    assert response.status_code == 200, response.text
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return flow.Human(client, csrf, "")


@pytest.fixture
def human(migrated: Engine) -> str:
    return factory.human(migrated, "maintainer")


def test_a_login_records_what_the_list_shows(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    me = sign_in(make_client)
    current = me.get("/auth/session").json()
    assert current["session_id"].startswith("hss-")
    listed = me.get("/auth/sessions").json()["items"]
    assert len(listed) == 1
    item = listed[0]
    assert item["id"] == current["session_id"]
    assert (item["current"], item["method"], item["browser"], item["os"]) == (
        True,
        "password",
        "Firefox",
        "Linux",
    )
    assert (item["ip"], item["approved_by"], item["good_standing"]) == ("203.0.113.7", None, True)
    assert item["ended_at"] is None and item["ended_by"] is None
    with migrated.begin() as conn:
        row = conn.execute(select(t.human_session)).one()
    assert row.public_id == item["id"] and row.id_hash not in str(listed)


def test_the_latest_call_moves_the_address_at_most_once_a_minute(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    """`last_seen_at` and `ip` are written at most once every 60 s (§2.4, §2.6.5)."""
    now = [clock.now()]
    clock.set_source(lambda: now[0])
    me = sign_in(make_client)
    signed_in = me.get("/auth/sessions").json()["items"][0]
    elsewhere = make_client(peer="198.51.100.9")
    elsewhere.cookies.update(me.client.cookies)

    def seen() -> tuple[Any, Any]:
        listed = elsewhere.get("/api/v1/auth/sessions").json()["items"][0]
        with migrated.connect() as conn:
            human_seen = conn.execute(
                select(t.human.c.last_seen_at).where(t.human.c.handle == "maintainer")
            ).scalar_one()
        return listed, human_seen

    now[0] += timedelta(seconds=59)
    within, human_within = seen()
    assert (within["ip"], within["last_seen_at"]) == (signed_in["ip"], signed_in["last_seen_at"])
    now[0] += timedelta(seconds=1)
    later, human_later = seen()
    assert later["ip"] == "198.51.100.9"
    assert later["last_seen_at"] != signed_in["last_seen_at"]
    assert human_later > human_within  # the human's moves with the session's write


def test_a_session_ended_within_the_minute_is_refused(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    """Within the minute the presence write matches nothing; the read still refuses a session
    that ended or idled out since."""
    me = sign_in(make_client)
    assert me.get("/auth/session").status_code == 200
    with migrated.begin() as conn:
        conn.execute(update(t.human_session).values(ended_at=clock.now()))
    assert me.get("/auth/session").status_code == 401
    other = sign_in(make_client)
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.ended_at.is_(None))
            .values(expires_at=clock.now() - timedelta(seconds=1))
        )
    assert other.get("/auth/session").status_code == 401


def test_the_list_is_the_callers_own_newest_first(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    first = sign_in(make_client)
    second = sign_in(make_client, agent=SAFARI_IOS)
    factory.human(migrated, "someone")
    stranger = sign_in(make_client, "someone")
    listed = second.get("/auth/sessions").json()["items"]
    assert [i["current"] for i in listed] == [True, False]
    assert (listed[0]["browser"], listed[0]["os"]) == ("Safari", "iOS")
    assert listed[1]["id"] == first.get("/auth/session").json()["session_id"]
    theirs = stranger.get("/auth/session").json()["session_id"]
    assert theirs not in {i["id"] for i in listed}
    assert second.delete(f"/auth/sessions/{theirs}").status_code == 404
    assert stranger.get("/auth/session").status_code == 200


def test_ending_another_session_and_again(make_client: ClientFactory, human: str) -> None:
    phone = sign_in(make_client, agent=SAFARI_IOS)
    laptop = sign_in(make_client)
    target = phone.get("/auth/session").json()["session_id"]
    ended = laptop.delete(f"/auth/sessions/{target}")
    assert ended.status_code == 200
    body = ended.json()
    assert (body["id"], body["ended_by"], body["current"]) == (target, "revoked", False)
    assert body["ended_at"] is not None
    assert phone.get("/auth/session").status_code == 401
    again = laptop.delete(f"/auth/sessions/{target}")
    assert again.status_code == 200 and again.json() == body
    assert target not in {i["id"] for i in laptop.get("/auth/sessions").json()["items"]}
    with_ended = laptop.get("/auth/sessions?ended=true").json()["items"]
    assert [(i["id"], i["ended_by"]) for i in with_ended if i["id"] == target] == [
        (target, "revoked")
    ]


def test_ending_the_current_session_is_a_logout(make_client: ClientFactory, human: str) -> None:
    me = sign_in(make_client)
    mine = me.get("/auth/session").json()["session_id"]
    response = me.delete(f"/auth/sessions/{mine}")
    assert response.status_code == 200
    assert response.json()["ended_by"] == "logout"
    assert SESSION_COOKIE not in me.client.cookies
    assert me.get("/auth/session").status_code == 401


def test_end_others_keeps_the_current_one(make_client: ClientFactory, human: str) -> None:
    others = [sign_in(make_client) for _ in range(2)]
    me = sign_in(make_client)
    response = me.post("/auth/sessions/end-others", {})
    assert response.status_code == 200
    assert [i["current"] for i in response.json()["items"]] == [True]
    for other in others:
        assert other.get("/auth/session").status_code == 401
    ended = me.get("/auth/sessions?ended=true").json()["items"]
    assert sorted(i["ended_by"] or "-" for i in ended) == ["-", "end_others", "end_others"]


def test_logout_and_password_change_say_why(make_client: ClientFactory, human: str) -> None:
    gone = sign_in(make_client)
    changed = sign_in(make_client)
    me = sign_in(make_client)
    gone.post("/auth/logout")
    response = me.post(
        "/auth/password", {"current": factory.PASSWORD, "new": "another long password"}
    )
    assert response.status_code == 200
    why = {i["current"]: i["ended_by"] for i in me.get("/auth/sessions?ended=true").json()["items"]}
    assert why[True] is None
    reasons = sorted(i["ended_by"] for i in me.get("/auth/sessions?ended=true").json()["items"][1:])
    assert reasons == ["logout", "password_change"]
    assert changed.get("/auth/session").status_code == 401


def test_an_expired_session_is_listed_as_ended(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    old = sign_in(make_client)
    old_id = old.get("/auth/session").json()["session_id"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id == old_id)
            .values(last_seen_at=clock.now() - timedelta(days=15))
        )
    me = sign_in(make_client)
    assert old_id not in {i["id"] for i in me.get("/auth/sessions").json()["items"]}
    expired = [i for i in me.get("/auth/sessions?ended=true").json()["items"] if i["id"] == old_id]
    assert expired[0]["ended_by"] == "expired"


def test_sessions_ended_over_30_days_ago_are_not_listed(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    old = sign_in(make_client)
    old_id = old.get("/auth/session").json()["session_id"]
    old.post("/auth/logout")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id == old_id)
            .values(ended_at=clock.now() - timedelta(days=31))
        )
    me = sign_in(make_client)
    assert old_id not in {i["id"] for i in me.get("/auth/sessions?ended=true").json()["items"]}


def test_no_agent_lists_or_ends_a_session(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = agent_named(make_client, owner, "agent-a")
    mine = owner.get("/auth/session").json()["session_id"]
    for response in (
        agent.get("/auth/sessions"),
        agent.client.delete(f"/api/v1/auth/sessions/{mine}", headers=agent.auth | agent.key()),
        agent.post("/auth/sessions/end-others", {}),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["details"] == {"reason": "humans_only"}
    assert owner.get("/auth/session").status_code == 200


def test_a_login_ends_the_session_the_browser_holds(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    factory.human(migrated, "someone")
    browser = make_client()
    first = factory.login_handle(browser, "someone")
    assert first.status_code == 200
    presented = browser.cookies[SESSION_COOKIE]
    second = factory.login_handle(browser, "maintainer")
    assert second.status_code == 200
    assert browser.cookies[SESSION_COOKIE] != presented
    with migrated.begin() as conn:
        rows = conn.execute(select(t.human_session).order_by(t.human_session.c.created_at)).all()
    assert [(r.ended_by is not None) for r in rows] == [True, False]


@pytest.mark.parametrize(
    ("given", "answered"),
    [
        (None, "/"),
        ("/", "/"),
        ("/maintainer/maity/board?task=tsk-1", "/maintainer/maity/board?task=tsk-1"),
        ("/invite/abc", "/invite/abc"),
        ("https://evil.example/x", "/"),
        ("//evil.example/x", "/"),
        ("/#/maintainer/maity", "/"),
        ("/a#b", "/"),
        ("/a b", "/"),
        ("/a\\b", "/"),
        ("/a\nb", "/"),
        ("/a//b", "/"),
        ("/api/v1/me", "/"),
        ("/assets/js/app.js", "/"),
        ("/mail/verify/token", "/"),
        ("/join/token", "/"),
        ("/badge/x/y.svg", "/"),
        ("/robots.txt", "/"),
        ("/impressum", "/"),
        ("/admin", "/admin"),
        ("/" + "x" * 512, "/"),
        ("/" + "x" * 511, "/" + "x" * 511),
        ("/a\x9bb", "/"),
        ("/a\u202eb", "/"),
        ("/a\ufeffb", "/"),
    ],
)
def test_login_answers_a_safe_next(
    make_client: ClientFactory, human: str, given: str | None, answered: str
) -> None:
    client = make_client()
    if given is None:
        response = factory.login_handle(client, "maintainer")
    else:
        response = factory.login_handle(client, "maintainer", next=given)
    assert response.status_code == 200
    assert response.json()["next"] == answered


# --- the rules for sessions not in good standing (device code and mail link) ---------


def row(name: str, method: str, minutes_old: float, confirmed: bool = False) -> Any:
    return SimpleNamespace(
        id_hash=name,
        public_id=f"hss-{name}",
        method=method,
        created_at=clock.now() - timedelta(minutes=minutes_old),
        second_factor=None,
        confirmed_at=clock.now() if confirmed else None,
    )


def test_who_may_end_which_session() -> None:
    now = clock.now()
    strong = row("strong", "password", 600)
    weak_young = row("weak-young", "email_link", 10)
    weak_old = row("weak-old", "device_code", 300)
    newer_weak = row("newer", "email_code", 5)

    def refusal(actor: Any, target: Any) -> str | None:
        return sessions.refusal(actor, target, now, account_status="active")

    assert refusal(strong, weak_young) is None
    assert refusal(strong, newer_weak) is None
    assert refusal(weak_young, strong) == "not_in_good_standing"
    assert refusal(weak_old, strong) == "not_in_good_standing"
    assert refusal(weak_young, weak_old) == "session_too_new"
    assert refusal(weak_young, newer_weak) is None
    assert refusal(weak_old, weak_young) is None
    assert refusal(weak_young, weak_young) is None  # a logout
    # A confirmed sign-in is in good standing, whatever its method.
    confirmed = row("weak-young", "email_link", 10, confirmed=True)
    assert refusal(confirmed, strong) is None
    assert refusal(weak_old, confirmed) == "not_in_good_standing"


def test_the_callers_own_session_in_good_standing(migrated: Engine, human: str) -> None:
    """`sessions.caller_in_good_standing` reads the caller's own session row and asks
    `good_standing`; no session, and a row not found, answer False."""

    def planted(value: str, method: str, **values: Any) -> str:
        with migrated.begin() as conn:
            conn.execute(
                insert(t.human_session).values(
                    id_hash=session_id_hash(value),
                    human_id=human,
                    csrf_token="c" * 64,
                    created_at=clock.now(),
                    last_seen_at=clock.now(),
                    expires_at=clock.now() + timedelta(days=30),
                    public_id=f"hss-{value}",
                    method=method,
                    **values,
                )
            )
        return session_id_hash(value)

    def caller(session_hash: str | None, status: str | None = "active") -> Any:
        return SimpleNamespace(
            human_session=session_hash, account_status=status, principal_id=human
        )

    strong = planted("strong", "password")
    weak = planted("weak", "device_code")
    confirmed = planted("confirmed", "device_code", confirmed_at=clock.now())
    with migrated.connect() as conn:
        assert sessions.caller_in_good_standing(conn, caller(strong)) is True
        assert sessions.caller_in_good_standing(conn, caller(confirmed)) is True
        assert sessions.caller_in_good_standing(conn, caller(weak)) is False
        assert sessions.caller_in_good_standing(conn, caller(strong, "pending")) is False
        # Without the status on the call, the account's row is read (`account_status_of`).
        assert sessions.caller_in_good_standing(conn, caller(strong, None)) is True
        assert sessions.caller_in_good_standing(conn, caller(session_id_hash("gone"))) is False
        assert sessions.caller_in_good_standing(conn, caller(None)) is False
        assert sessions.caller_in_good_standing(conn, None) is False
    refusal = sessions.not_in_good_standing("a message of the call")
    assert (refusal.status, refusal.code, refusal.message, refusal.details) == (
        403,
        "forbidden",
        "a message of the call",
        {"reason": "not_in_good_standing"},
    )


def test_ending_a_session_ends_what_it_approved(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    me = sign_in(make_client)
    approver = sign_in(make_client)
    approver_id = approver.get("/auth/session").json()["session_id"]
    now = clock.now()
    with migrated.begin() as conn:
        for public_id, approved_by in (("hss-child", approver_id), ("hss-grandchild", "hss-child")):
            conn.execute(
                insert(t.human_session).values(
                    id_hash=public_id * 2,
                    human_id=human,
                    csrf_token="0" * 64,
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + timedelta(days=30),
                    public_id=public_id,
                    method="device_code",
                    approved_by=approved_by,
                )
            )
    assert me.delete(f"/auth/sessions/{approver_id}").json()["ended_by"] == "revoked"
    ended = {i["id"]: i["ended_by"] for i in me.get("/auth/sessions?ended=true").json()["items"]}
    assert ended["hss-child"] == ended["hss-grandchild"] == "revoked"


@pytest.mark.parametrize(
    ("agent", "expected"),
    [
        (FIREFOX, ("Firefox", "Linux")),
        (SAFARI_IOS, ("Safari", "iOS")),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/141.0.0.0 Safari/537.36 Edg/141.0.0.0",
            ("Edge", "Windows"),
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
            ("Chrome", "macOS"),
        ),
        (
            "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/141.0.0.0 Mobile Safari/537.36",
            ("Chrome", "Android"),
        ),
        ("curl/8.9.1", (None, None)),
        (None, (None, None)),
        ("<script>alert(1)</script> Firefox/1", ("Firefox", None)),
    ],
)
def test_the_browser_and_system_names(agent: str | None, expected: tuple[Any, Any]) -> None:
    assert sessions.describe(agent) == expected


def test_the_migration_gives_existing_sessions_an_id(engine: Engine) -> None:
    migrate(engine, "0037")
    human_id = factory.human(engine, "maintainer")
    now = clock.now()
    # The table as revision 0037 had it: no column of the session list yet.
    before = sa.table(
        "human_session",
        *(sa.column(c, sa.String) for c in ("id_hash", "human_id", "csrf_token", "source")),
        *(sa.column(c, sa.DateTime) for c in ("created_at", "last_seen_at", "expires_at")),
        sa.column("ended_at", sa.DateTime),
    )
    with engine.begin() as conn:
        for name, ended in (("a" * 64, None), ("b" * 64, now)):
            conn.execute(
                sa.insert(before).values(
                    id_hash=name,
                    human_id=human_id,
                    csrf_token="0" * 64,
                    source="192.0.2.1",
                    created_at=now.replace(tzinfo=None),
                    last_seen_at=now.replace(tzinfo=None),
                    expires_at=(now + timedelta(days=30)).replace(tzinfo=None),
                    ended_at=ended.replace(tzinfo=None) if ended else None,
                )
            )
    migrate(engine)
    with engine.begin() as conn:
        rows = conn.execute(select(t.human_session).order_by(t.human_session.c.id_hash)).all()
    assert all(r.public_id.startswith("hss-") and r.method == "password" for r in rows)
    assert rows[0].public_id != rows[1].public_id
    assert [(r.ip, r.source, r.ended_by) for r in rows] == [
        ("192.0.2.1", "192.0.2.1", None),
        (None, None, "logout"),
    ]


def test_an_ended_session_keeps_no_address(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    gone = sign_in(make_client)
    gone_id = gone.get("/auth/session").json()["session_id"]
    expired = sign_in(make_client)
    expired_id = expired.get("/auth/session").json()["session_id"]
    gone.post("/auth/logout")
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id == expired_id)
            .values(last_seen_at=clock.now() - timedelta(days=15))
        )
    me = sign_in(make_client)
    listed = {i["id"]: i for i in me.get("/auth/sessions?ended=true").json()["items"]}
    assert listed[gone_id]["ip"] is None and listed[expired_id]["ip"] is None
    with migrated.begin() as conn:
        rows = {
            r.public_id: r
            for r in conn.execute(select(t.human_session)).all()
            if r.public_id in (gone_id, expired_id)
        }
    assert all(r.ip is None and r.source is None for r in rows.values())


# --- the instance's sign-in methods (§2.6.6) ----------------------------------------

SIGN_IN = "/admin/settings/sign-in"


def test_sign_in_settings_defaults_and_who_reads_them(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    got = owner.get(SIGN_IN).json()
    assert got == {
        "password": {"value": True, "source": "fixed"},
        "device_code": {"value": True, "source": "default"},
        "email_link": {"value": True, "source": "default"},
        "password_reset": {"value": True, "source": "default"},
        "second_factor": {"value": "optional", "source": "default"},
        "email_link_available": False,
        "missing": ["mail", "signing_key", "secret_key"],
        "password_reset_available": False,
        "password_reset_missing": ["mail", "signing_key"],
        # §2.11.1: off by default, and no client set.
        "providers": {
            provider: {
                "value": False,
                "source": "default",
                "label": label,
                "available": False,
                "missing": ["client", "switched_off"],
            }
            for provider, label in (("github", "GitHub"), ("gitlab", "GitLab"))
        },
    }
    other = flow.human(make_client, migrated, "someone")
    assert other.get(SIGN_IN).json()["error"]["details"] == {"scope": "instance:admin"}
    assert other.patch(SIGN_IN, {"device_code": False}).status_code == 403
    agent = agent_named(make_client, owner, "agent-a")
    assert agent.get(SIGN_IN).status_code == 403
    assert agent.patch(SIGN_IN, {"device_code": False}).status_code == 403


def test_the_admin_switches_a_method_and_the_environment_wins(
    make_client: ClientFactory, migrated: Engine
) -> None:
    flow.human(make_client, migrated)
    client = make_client(sign_in_device_code=False)
    factory.login_handle(client, "maintainer")
    owner = flow.Human(client, client.get("/api/v1/auth/session").json()["csrf_token"], "")
    assert owner.get(SIGN_IN).json()["device_code"] == {"value": False, "source": "env"}
    refused = owner.patch(SIGN_IN, {"device_code": True})
    assert refused.json()["error"]["details"]["fields"] == {"device_code": "set_by_environment"}
    changed = owner.patch(SIGN_IN, {"email_link": False}).json()
    assert changed["email_link"] == {"value": False, "source": "admin"}
    assert changed["missing"][0] == "switched_off"
    back = owner.patch(SIGN_IN, {"email_link": None}).json()
    assert back["email_link"] == {"value": True, "source": "default"}


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"password": False}, {"password": "fixed"}),
        ({"sms": True}, {"sms": "extra_forbidden"}),
        ({"device_code": "no"}, {"device_code": "invalid"}),
    ],
)
def test_a_refused_sign_in_patch_changes_nothing(
    make_client: ClientFactory, migrated: Engine, body: dict[str, Any], fields: dict[str, str]
) -> None:
    owner = flow.human(make_client, migrated)
    response = owner.patch(SIGN_IN, {**body, "email_link": False})
    assert response.json()["error"]["details"]["fields"] == fields
    with migrated.begin() as conn:
        assert conn.execute(select(t.instance_setting)).all() == []


def test_a_switch_in_the_environment_must_be_a_flag() -> None:
    from maity_hub.config import ConfigError, Settings

    with pytest.raises(ConfigError):
        Settings.from_env({"MAITY_SIGN_IN_EMAIL_LINK": "maybe"})
    assert Settings.from_env({"MAITY_SIGN_IN_EMAIL_LINK": "0"}).sign_in_email_link is False
    assert Settings.from_env({}).sign_in_email_link is None


def test_an_expired_session_loses_its_address_when_anyone_signs_in(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    old = sign_in(make_client)
    old_id = old.get("/auth/session").json()["session_id"]
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id == old_id)
            .values(last_seen_at=clock.now() - timedelta(days=15))
        )
    factory.human(migrated, "someone")
    sign_in(make_client, "someone")
    with migrated.begin() as conn:
        row = conn.execute(
            select(t.human_session).where(t.human_session.c.public_id == old_id)
        ).one()
    assert (row.ip, row.source) == (None, None)


# --- the refusals at the routes, with sessions not in good standing -------------------


def plant(
    make_client: ClientFactory,
    engine: Engine,
    human_id: str,
    method: str,
    minutes_old: float,
    approved_by: str | None = None,
) -> tuple[flow.Human, str]:
    """A live session made by `method`, with a cookie this test holds."""
    value, csrf = f"planted-{method}-{minutes_old}", "c" * 64
    public_id = f"hss-{abs(hash(value)) % 10**12:012d}"
    created = clock.now() - timedelta(minutes=minutes_old)
    with engine.begin() as conn:
        conn.execute(
            insert(t.human_session).values(
                id_hash=session_id_hash(value),
                human_id=human_id,
                csrf_token=csrf,
                created_at=created,
                last_seen_at=clock.now(),
                expires_at=clock.now() + timedelta(days=30),
                public_id=public_id,
                method=method,
                approved_by=approved_by,
            )
        )
    client = make_client()
    client.cookies.set(SESSION_COOKIE, value)
    return flow.Human(client, csrf, human_id), public_id


def test_a_session_not_in_good_standing_never_ends_one_that_is(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    strong = sign_in(make_client)
    strong_id = strong.get("/auth/session").json()["session_id"]
    weak, _ = plant(make_client, migrated, human, "device_code", 300)
    refused = weak.delete(f"/auth/sessions/{strong_id}")
    assert refused.status_code == 403
    assert refused.json()["error"]["details"] == {"reason": "not_in_good_standing"}
    assert strong.get("/auth/session").status_code == 200


def test_a_young_weak_session_ends_no_older_one(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    _, older_id = plant(make_client, migrated, human, "email_link", 120)
    young, _ = plant(make_client, migrated, human, "device_code", 10)
    refused = young.delete(f"/auth/sessions/{older_id}")
    assert refused.json()["error"]["details"] == {"reason": "session_too_new"}


def test_end_others_from_a_weak_session_spares_the_strong_ones(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    strong = sign_in(make_client)
    _, other_weak = plant(make_client, migrated, human, "email_code", 5)
    weak, _ = plant(make_client, migrated, human, "device_code", 300)
    live = {i["id"] for i in weak.post("/auth/sessions/end-others", {}).json()["items"]}
    assert strong.get("/auth/session").json()["session_id"] in live
    assert other_weak not in live


def test_end_others_holds_an_unfinished_sign_in_to_the_same_rule(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    """A session that still owes its second step is one of the others (§2.6.5), and "Who may
    end which session" holds for it as for a listed one: a caller not in good standing ends
    the one begun by mail, never the one begun with the password."""
    _, by_password = plant(make_client, migrated, human, "password", 5)
    _, by_mail = plant(make_client, migrated, human, "email_link", 5)
    weak, _ = plant(make_client, migrated, human, "device_code", 300)
    c = t.human_session.c
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(c.public_id.in_([by_password, by_mail]))
            .values(state="second_factor", sign_in_complete=False)
        )
    assert weak.post("/auth/sessions/end-others", {}).status_code == 200
    with migrated.connect() as conn:
        rows = conn.execute(
            select(c.public_id, c.ended_by).where(c.sign_in_complete.is_(False))
        ).all()
    ended = {row.public_id: row.ended_by for row in rows}
    assert ended == {by_password: None, by_mail: "end_others"}


def owing_the_second_step(engine: Engine, *public_ids: str, **values: Any) -> None:
    """Turn planted sessions into sign-ins that still owe their second step."""
    with engine.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id.in_(public_ids))
            .values(state="second_factor", sign_in_complete=False, **values)
        )


def session_row(engine: Engine, public_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.human_session).where(t.human_session.c.public_id == public_id)
        ).one()


def test_end_others_leaves_an_expired_unfinished_sign_in_its_own_end(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    """An unfinished sign-in past its expiry or its idle time ended then, as a listed session
    does (`live_session_clause`): "End my other sessions" writes no later end over it. The
    live one beside them ends."""
    me = sign_in(make_client)
    _, aged = plant(make_client, migrated, human, "email_link", 5)
    _, idle = plant(make_client, migrated, human, "email_code", 5)
    _, live = plant(make_client, migrated, human, "device_code", 5)
    owing_the_second_step(migrated, live)
    owing_the_second_step(migrated, aged, expires_at=clock.now() - timedelta(minutes=1))
    owing_the_second_step(migrated, idle, last_seen_at=clock.now() - timedelta(days=15))
    assert me.post("/auth/sessions/end-others", {}).status_code == 200
    now = clock.now()
    found = {}
    for public_id in (aged, idle, live):
        row = session_row(migrated, public_id)
        end = sessions.ended(row, now)
        found[public_id] = (row.ended_by, end[1] if end else None)
    assert found == {
        aged: (None, "expired"),
        idle: (None, "expired"),
        live: ("end_others", "end_others"),
    }


def test_end_others_ends_a_sign_in_that_completed_after_it_was_read(
    make_client: ClientFactory,
    migrated: Engine,
    human: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second step completes between the read of the others and the write of their end,
    which gives the session a new cookie hash (§2.8.2). The end goes by the session's public
    id, so the session ends all the same and its new cookie opens nothing. On a server
    database the read holds the row and no completion gets in between (the race test below);
    here the completion runs in the call's own transaction."""
    me = sign_in(make_client)
    _, owing = plant(make_client, migrated, human, "email_link", 5)
    owing_the_second_step(migrated, owing)
    before = session_row(migrated, owing).id_hash
    real = sessions.end_where
    cookies: list[str] = []

    def complete_then_end(conn: sa.Connection, which: Any, by: str) -> None:
        if by == "end_others" and not cookies:
            row = conn.execute(
                select(t.human_session).where(t.human_session.c.public_id == owing)
            ).one()
            cookies.append(sessions.complete_sign_in(conn, row, "totp")[0])
        real(conn, which, by)

    monkeypatch.setattr(sessions, "end_where", complete_then_end)
    answer = me.post("/auth/sessions/end-others", {})
    monkeypatch.setattr(sessions, "end_where", real)
    assert answer.status_code == 200, answer.text
    assert [item["current"] for item in answer.json()["items"]] == [True]
    row = session_row(migrated, owing)
    assert len(cookies) == 1 and row.id_hash == session_id_hash(cookies[0]) != before
    assert (row.sign_in_complete, row.ended_by) == (True, "end_others")
    late = make_client()
    late.cookies.set(SESSION_COOKIE, cookies[0])
    assert late.get("/api/v1/auth/session").status_code == 401


def test_end_others_waits_for_a_completing_second_step_and_ends_that_session(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    """Two writers: a second step has completed in a transaction that is still open (the
    session's row is held, its cookie hash is new). "End my other sessions" waits for it at
    its one read of the others, takes the session as it stands after the commit, and ends it:
    the completed sign-in does not outlive the call."""
    _, owing = plant(make_client, migrated, human, "email_link", 5)
    plant(make_client, migrated, human, "password", 300)  # the caller
    current = session_id_hash("planted-password-300")
    owing_the_second_step(migrated, owing)
    with concurrency.race(migrated) as race:
        row = race.first.execute(
            select(t.human_session).where(t.human_session.c.public_id == owing)
        ).one()
        cookie, _ = sessions.complete_sign_in(race.first, row, "totp")
        ending = race.run(
            race.second,
            lambda: auth_routes.end_other_sessions(
                race.second, human, current, account_status="active"
            ),
        )
        assert concurrency.waiting(ending)
        race.first.commit()
        concurrency.finished(ending)
        race.second.commit()
    row = session_row(migrated, owing)
    assert row.id_hash == session_id_hash(cookie)
    assert (row.sign_in_complete, row.ended_by) == (True, "end_others")


def test_the_approval_chain_skips_what_the_caller_may_not_end(
    make_client: ClientFactory, migrated: Engine, human: str
) -> None:
    caller, caller_id = plant(make_client, migrated, human, "device_code", 30)
    _, target = plant(make_client, migrated, human, "device_code", 5)
    _, older = plant(make_client, migrated, human, "device_code", 200, approved_by=target)
    answer = caller.delete(f"/auth/sessions/{target}").json()
    assert answer["ended_by"] == "revoked" and answer["skipped"] == [older]
    live = {i["id"] for i in caller.get("/auth/sessions").json()["items"]}
    assert older in live and target not in live and caller_id in live
