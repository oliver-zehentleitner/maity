"""docs/api.md §2.7.5: a session of an account that waits for approval is never in good
standing, however it was made, and the account ends its sessions under the rules §2.6.5 sets
for sessions not in good standing. Nothing the account needs while it waits asks for good
standing; once the account is approved the same sessions are in good standing by §2.6.5's
rules, and an ordinary account's sessions answer as they always did.

The calls that need good standing are in two lists here. `REACHABLE` are the two a pending
session may make at all (`deps.PENDING_MAY`). `CONFINED` are the others: the confinement
refuses them with `account_pending` before the route runs, and each one's own check answers
`not_in_good_standing` for a pending account as well, shown here with the confinement taken
away."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from maity_hub import clock, deps, invitations, registration, registration_mail
from maity_hub import tables as t
from maity_hub.auth import mail_factor, passwords, second_factor, sessions
from maity_hub.auth.caller import SESSION_COOKIE, Caller, account_status_of, session_id_hash
from maity_hub.errors import ApiError
from maity_hub.routes import registration as registration_routes
from tests import factory, flow
from tests import test_mail_factor as mail_factor_tests
from tests.conftest import ClientFactory
from tests.test_bell_confirm import _address_change, plant
from tests.test_registration import PASSWORD
from tests.test_registration_accounts import ADMIN, pending_account
from tests.test_restricted_text import _card, _set
from tests.test_restricted_text import get as restricted_get
from tests.test_sessions import owing_the_second_step

ADDRESS = "ada@example.com"
SETTINGS = "/me/notification-settings"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for limiter in vars(registration_routes.LIMITS).values():
        limiter.reset()
    registration.BREAKER._at.clear()
    registration.BREAKER._open_until = 0.0
    monkeypatch.setattr(registration_mail, "send", lambda conn, **kwargs: None)
    yield


@pytest.fixture
def admin(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)  # the first human: the instance admin


def by_password(make_client: ClientFactory, human_id: str, password: str = PASSWORD) -> flow.Human:
    """A new browser signed in with the registered address and the password (§2.1)."""
    client = make_client()
    answer = client.post("/api/v1/auth/login", json={"email": ADDRESS, "password": password})
    assert answer.status_code == 200, answer.text
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return flow.Human(client, csrf, human_id)


def listed(who: flow.Human) -> list[dict[str, Any]]:
    answer = who.get("/auth/sessions")
    assert answer.status_code == 200, answer.text
    items: list[dict[str, Any]] = answer.json()["items"]
    return items


def own(who: flow.Human) -> str:
    [mine] = [s["id"] for s in listed(who) if s["current"]]
    return str(mine)


def aged(engine: Engine, public_id: str, age: timedelta) -> None:
    """The session as one signed in `age` ago."""
    with engine.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(t.human_session.c.public_id == public_id)
            .values(created_at=clock.now() - age)
        )


def reason(response: Any) -> str | None:
    found: str | None = response.json()["error"]["details"].get("reason")
    return found


def waiting(
    make_client: ClientFactory, engine: Engine
) -> tuple[flow.Human, flow.Human, str, str, str]:
    """A pending account with the session its registration started, three hours old, and a
    second one signed in by password just now: (older, younger, their ids, the human)."""
    done, older = pending_account(make_client, engine)
    older_id = own(older)
    aged(engine, older_id, timedelta(hours=3))
    younger = by_password(make_client, done.human_id)
    return older, younger, older_id, own(younger), done.human_id


# --- (1) what the session list says ----------------------------------------------------------


def test_the_session_a_registration_starts_is_not_in_good_standing_while_the_account_waits(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _, person = pending_account(make_client, migrated)
    assert [(s["method"], s["good_standing"]) for s in listed(person)] == [("register", False)]


def test_a_password_session_is_not_in_good_standing_while_the_account_waits(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _, younger, _, _, _ = waiting(make_client, migrated)
    assert sorted((s["method"], s["good_standing"]) for s in listed(younger)) == [
        ("password", False),
        ("register", False),
    ]


def test_no_way_of_signing_in_gives_a_pending_account_good_standing() -> None:
    """§2.7.5 "however it was made": the password, a confirmation and the second factor give
    none while the account waits, and each gives what it always gave once it does not."""
    made = [
        ("password", None, False, True),
        ("register", None, False, True),
        ("email_link", None, False, False),
        ("email_code", None, False, False),
        ("device_code", None, False, False),
        ("email_link", None, True, True),  # "This was me"
        ("device_code", "totp", False, True),
        ("device_code", "recovery_code", False, True),
        ("device_code", "email", False, False),
    ]
    for method, factor, confirmed, standing in made:
        row = SimpleNamespace(
            method=method, second_factor=factor, confirmed_at=clock.now() if confirmed else None
        )
        assert sessions.good_standing(row, account_status="pending") is False, method
        assert sessions.good_standing(row, account_status="active") is standing, method


def test_an_account_status_the_rule_does_not_know_gives_no_good_standing() -> None:
    """Only `active` is in good standing by §2.6.5's rules: a status added later answers as
    `pending` does until the rule names it. Neither the actor nor the target of an end is
    in good standing then, so the answer is the hour's (`session_too_new`), never
    `not_in_good_standing`, which would say the target is."""
    unknown = "no-such-status"
    for method, factor, confirmed in [
        ("password", None, False),
        ("register", None, False),
        ("email_link", None, True),
        ("device_code", "totp", False),
        ("device_code", "recovery_code", False),
        ("email_link", None, False),
    ]:
        row = SimpleNamespace(
            method=method, second_factor=factor, confirmed_at=clock.now() if confirmed else None
        )
        assert sessions.good_standing(row, account_status=unknown) is False, method
    now = clock.now()

    def by_password(name: str, age: timedelta) -> Any:
        return SimpleNamespace(
            id_hash=name,
            method="password",
            second_factor=None,
            confirmed_at=None,
            created_at=now - age,
        )

    young, old = by_password("young", timedelta(minutes=10)), by_password("old", timedelta(hours=3))
    assert sessions.refusal(young, old, now, account_status="active") is None
    assert sessions.refusal(young, old, now, account_status=unknown) == "session_too_new"
    assert sessions.refusal(old, young, now, account_status=unknown) is None
    assert sessions.refusal(young, young, now, account_status=unknown) is None  # a logout


# --- (2) the calls that need good standing ---------------------------------------------------

# The two a pending session may make at all (§2.7.5 "What it may do"), as the tests below
# make them from a session younger than an hour on one older than it.
REACHABLE = ("DELETE /auth/sessions/{id}", "POST /auth/sessions/end-others")


def test_a_young_pending_session_does_not_end_an_older_one(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`DELETE /auth/sessions/{id}`: `session_too_new`, as for any session not in good
    standing that is younger than an hour (§2.6.5)."""
    older, younger, older_id, _, _ = waiting(make_client, migrated)
    refused = younger.delete(f"/auth/sessions/{older_id}")
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "forbidden"
    assert refused.json()["error"]["details"] == {"reason": "session_too_new"}
    assert older.get("/auth/session").status_code == 200  # still signed in


def test_end_others_from_a_young_pending_session_leaves_the_older_ones(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`POST /auth/sessions/end-others` ends what the session may end and nothing else."""
    older, younger, older_id, younger_id, _ = waiting(make_client, migrated)
    answer = younger.post("/auth/sessions/end-others")
    assert answer.status_code == 200, answer.text
    assert sorted(s["id"] for s in answer.json()["items"]) == sorted([older_id, younger_id])
    assert older.get("/auth/session").status_code == 200


def test_end_others_from_a_young_pending_session_holds_an_unfinished_sign_in_to_the_same_rule(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """A sign-in by password that still owes its second step (an instance with the mail as
    second factor asks one of a pending account too) is one of the others. No session of a
    pending account is in good standing, the unfinished ones begun with the password
    included, so only the hour decides: the caller ends the one begun after it and leaves
    the one begun before it."""
    _, younger, _, younger_id, human_id = waiting(make_client, migrated)
    aged(migrated, younger_id, timedelta(minutes=30))
    _, before = plant(make_client, migrated, human_id, "password", 120)
    _, after = plant(make_client, migrated, human_id, "password", 5)
    owing_the_second_step(migrated, before, after)
    assert younger.post("/auth/sessions/end-others").status_code == 200
    c = t.human_session.c
    with migrated.connect() as conn:
        rows = conn.execute(
            select(c.public_id, c.ended_by).where(c.sign_in_complete.is_(False))
        ).all()
    assert {row.public_id: row.ended_by for row in rows} == {before: None, after: "end_others"}


# Every other call that needs good standing, with what a body for it looks like. A pending
# session is refused each before the route runs (`account_pending`, §2.7.5).
CONFINED: dict[str, tuple[str, str, Any]] = {
    "confirm a sign-in": ("POST", "/auth/sessions/hss-0000/confirm", {}),
    "approve a held address change": (
        "POST",
        f"{SETTINGS}/email/address-change/approve",
        {"id": "x", "address": "new@example.org"},
    ),
    "reject a held address change": (
        "POST",
        f"{SETTINGS}/email/address-change/reject",
        {"id": "x", "address": "new@example.org"},
    ),
    "turn a mail path back on": ("PATCH", SETTINGS, {"email": {"sign_in_link": True}}),
    "replace a held address change": ("PATCH", SETTINGS, {"email": {"address": "b@example.org"}}),
    "mark an address change read": ("POST", "/me/notifications/read", {"ids": ["ntf-acr-1"]}),
    "read a card's restricted text": (
        "GET",
        "/projects/maintainer/maity/tasks/tsk-0000/restricted",
        None,
    ),
    "accept an invitation": ("POST", "/invitations/no-such-token/accept", {}),
    "answer an invitation by handle": ("POST", "/requests/req-0000/answer", {"decision": "go"}),
    "start a second factor": ("POST", "/auth/second-factor/totp", {}),
    "create a device code": ("POST", "/auth/device-codes", {}),
}


@pytest.mark.parametrize("call", sorted(CONFINED))
def test_a_pending_session_is_refused_every_other_call_that_needs_good_standing(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine, call: str
) -> None:
    flow.project(admin)
    _, person = pending_account(make_client, migrated)
    method, path, body = CONFINED[call]
    refused = person.client.request(
        method, f"/api/v1{path}", json=body, headers={"X-CSRF-Token": person.csrf}
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"] == {"reason": "account_pending"}


@dataclass
class Scene:
    """An ordinary account with a project, signed in by password, for the checks behind the
    confinement: `make_pending` puts it where a registration under approval leaves one."""

    owner: flow.Human
    engine: Engine
    make_client: ClientFactory
    given: Any = None  # what the call's preparation left for the call

    def caller(self) -> Caller:
        """The owner's session as a route's caller, its account status not read yet."""
        cookie = self.owner.client.cookies[SESSION_COOKIE]
        return Caller(
            kind="human",
            via="cookie",
            human_id=self.owner.id,
            human_session=session_id_hash(cookie),
        )

    def session_aged(self, age: timedelta) -> None:
        aged(self.engine, own(self.owner), age)


def _confirm(scene: Scene) -> str | None:
    answer = scene.owner.post(f"/auth/sessions/{scene.given}/confirm")
    assert answer.status_code in (200, 403), answer.text
    return None if answer.status_code == 200 else reason(answer)


def _decide(scene: Scene, verb: str) -> str | None:
    answer = scene.owner.post(
        f"{SETTINGS}/email/address-change/{verb}", {"id": "x", "address": "new@example.org"}
    )
    # No change is held: a session past the standing check is told so.
    assert answer.status_code in (409, 403), answer.text
    return None if answer.status_code == 409 else reason(answer)


def _mail_path_on(scene: Scene) -> str | None:
    # The owner has no second factor: the current password goes with it (§18.4).
    answer = scene.owner.patch(
        SETTINGS, {"email": {"sign_in_link": True}, "current_password": factory.PASSWORD}
    )
    assert answer.status_code in (200, 403), answer.text
    return None if answer.status_code == 200 else reason(answer)


def _mark_read(scene: Scene) -> str | None:
    answer = scene.owner.post("/me/notifications/read", {"ids": [scene.given]})
    assert answer.status_code == 200, answer.text
    skipped = answer.json()["skipped"]
    assert [s["id"] for s in skipped] in ([], [scene.given])
    return skipped[0]["reason"] if skipped else None


def _restricted(scene: Scene) -> str | None:
    answer = restricted_get(scene.owner, scene.given)
    assert answer.status_code in (200, 403), answer.text
    return None if answer.status_code == 200 else reason(answer)


def _accept(scene: Scene) -> str | None:
    """The check both ways of accepting share: the token's accept, and a `go` on an
    invitation by handle or an organisation's (`invitations.standing_refusal`)."""
    with scene.engine.begin() as conn:
        refusal = invitations.standing_refusal(conn, scene.caller())
    return None if refusal is None else refusal.details["reason"]


def _proof(scene: Scene) -> str | None:
    """§2.8.1's proof for an account without a password: good standing and 24 hours."""
    with scene.engine.begin() as conn:
        try:
            second_factor.require_proof(conn, scene.caller())
        except ApiError as refused:
            found: str | None = refused.details["reason"]
            return found
    return None


def _plant_newer(scene: Scene) -> None:
    _, scene.given = plant(scene.make_client, scene.engine, scene.owner.id, "email_link", -1)


def _mail_path_off(scene: Scene) -> None:
    off = scene.owner.patch(SETTINGS, {"email": {"sign_in_link": False}})
    assert off.status_code == 200, off.text


def _later_address_change(scene: Scene) -> None:
    scene.session_aged(timedelta(minutes=10))  # the session existed before the change
    scene.given = _address_change(scene.engine, scene.owner.id)


def _card_in_the_set(scene: Scene) -> None:
    scene.given = _card(scene.owner)["id"]
    _set(scene.engine, "nobody_except", [scene.owner.id])


def _no_password(scene: Scene) -> None:
    scene.session_aged(timedelta(hours=25))
    with scene.engine.begin() as conn:
        conn.execute(  # the hash no password matches: an account without one (§2.8.1)
            update(t.human)
            .where(t.human.c.id == scene.owner.id)
            .values(password_hash=passwords.DUMMY_HASH)
        )


def _nothing(scene: Scene) -> None:
    return None


# The check of each call in `CONFINED` that has one of its own: what the call needs first,
# and the call. `replace a held address change` shares `approve`'s function
# (`address.change_address` and `decide_held`, covered by test_notification_address), an
# invitation by handle shares the accept's, and a device code has no standing check in the
# hub: the confinement is what refuses it.
BEHIND: dict[str, tuple[Callable[[Scene], None], Callable[[Scene], str | None]]] = {
    "confirm a sign-in": (_plant_newer, _confirm),
    "approve a held address change": (_nothing, lambda scene: _decide(scene, "approve")),
    "reject a held address change": (_nothing, lambda scene: _decide(scene, "reject")),
    "turn a mail path back on": (_mail_path_off, _mail_path_on),
    "mark an address change read": (_later_address_change, _mark_read),
    "read a card's restricted text": (_card_in_the_set, _restricted),
    "accept an invitation": (_nothing, _accept),
    "start a second factor": (_no_password, _proof),
}


def test_every_check_behind_the_confinement_is_a_call_the_confinement_refuses() -> None:
    assert set(BEHIND) <= set(CONFINED)


@pytest.fixture
def scene(make_client: ClientFactory, migrated: Engine) -> Scene:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    return Scene(owner, migrated, make_client)


def make_pending(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """The account waits for approval, and the confinement that would refuse its call is
    taken away, so that the call's own check answers."""
    with scene.engine.begin() as conn:
        conn.execute(
            update(t.human).where(t.human.c.id == scene.owner.id).values(account_status="pending")
        )
    monkeypatch.setattr(deps, "_confine_pending", lambda *args: None)


@pytest.mark.parametrize("call", sorted(BEHIND))
def test_behind_the_confinement_a_pending_session_is_not_in_good_standing(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    prepare, attempt = BEHIND[call]
    prepare(scene)
    make_pending(scene, monkeypatch)
    assert attempt(scene) == "not_in_good_standing"


def test_a_pending_session_moved_into_enrolment_keeps_no_call() -> None:
    """§2.8.5: only a session in good standing keeps "This was me" while it must enrol."""
    row = SimpleNamespace(
        sign_in_complete=True, method="password", second_factor=None, confirmed_at=None
    )
    path = "/auth/sessions/hss-0000/confirm"

    def keeps(status: str) -> bool:
        caller = Caller(kind="human", via="cookie", human_id="hum-x", account_status=status)
        return second_factor._moved_call(None, caller, row, "POST", path)  # type: ignore[arg-type]

    assert keeps("active") is True
    assert keeps("pending") is False


# --- (3) what the account needs while it waits -----------------------------------------------


def test_a_pending_session_reads_its_own_state(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _, person = pending_account(make_client, migrated)
    me = person.get("/me")
    assert me.status_code == 200 and me.json()["member"]["account_status"] == "pending"
    assert person.get("/auth/session").status_code == 200
    assert person.get("/bootstrap").status_code == 200
    assert person.get("/auth/sessions").status_code == 200


def test_a_pending_session_signs_out(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    _, person = pending_account(make_client, migrated)
    assert person.post("/auth/logout").status_code == 200
    assert person.get("/auth/session").status_code == 401


def test_a_young_pending_session_ends_itself_by_its_id(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    older, younger, _, younger_id, _ = waiting(make_client, migrated)
    ended = younger.delete(f"/auth/sessions/{younger_id}")
    assert ended.status_code == 200, ended.text
    assert ended.json()["ended_by"] == "logout"
    assert younger.get("/auth/session").status_code == 401
    assert older.get("/auth/session").status_code == 200


def test_a_pending_session_ends_one_made_after_it(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """Someone else signed in with the password: the session that was there first ends it."""
    older, younger, _, younger_id, _ = waiting(make_client, migrated)
    ended = older.delete(f"/auth/sessions/{younger_id}")
    assert ended.status_code == 200, ended.text
    assert younger.get("/auth/session").status_code == 401


def test_end_others_from_a_pending_session_ends_the_ones_made_after_it(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    older, younger, older_id, _, _ = waiting(make_client, migrated)
    answer = older.post("/auth/sessions/end-others")
    assert answer.status_code == 200, answer.text
    assert [s["id"] for s in answer.json()["items"]] == [older_id]
    assert younger.get("/auth/session").status_code == 401


def test_a_pending_session_an_hour_old_ends_an_older_one(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    older, younger, older_id, younger_id, _ = waiting(make_client, migrated)
    aged(migrated, younger_id, timedelta(minutes=61))
    ended = younger.delete(f"/auth/sessions/{older_id}")
    assert ended.status_code == 200, ended.text
    assert older.get("/auth/session").status_code == 401


def test_a_pending_account_changes_its_password_which_ends_its_other_sessions(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """The way out for a young session that may not end an older one: the password change
    asks for the password, not for good standing, and ends every other session (§2.1)."""
    older, younger, _, _, human_id = waiting(make_client, migrated)
    new = "another good long passphrase"
    changed = younger.post("/auth/password", {"current": PASSWORD, "new": new})
    assert changed.status_code == 200, changed.text
    assert older.get("/auth/session").status_code == 401
    assert younger.get("/auth/session").status_code == 200
    again = by_password(make_client, human_id, new)
    assert again.get("/me").json()["member"]["account_status"] == "pending"


# Where the mail is the second factor (§2.8.8) every new session of every human owes that
# step, a pending account's too, and §2.7.5 lets a pending session finish it.


def mail_browser(make_client: ClientFactory) -> TestClient:
    """A browser of a hub whose second factor is the mail."""
    mail_factor.BY_HUMAN.reset()
    client: TestClient = mail_factor_tests.browser(make_client)
    return client


def owing_the_mail(make_client: ClientFactory, engine: Engine) -> TestClient:
    """A pending account's sign-in by password on such a hub, the mail sent and the second
    step still owed: the session reaches neither its account nor anything else."""
    pending_account(make_client, engine)
    client = mail_browser(make_client)
    answer = client.post("/api/v1/auth/login", json={"email": ADDRESS, "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"second_factor": "required", "via": "email", "expires_in": 900}
    owed = client.get("/api/v1/me")
    assert (owed.status_code, reason(owed)) == (403, "second_factor_required")
    return client


def restricted_pending_session(client: TestClient) -> None:
    """The session the verify made is the one the password alone makes elsewhere (§2.8.2):
    it reads its own pending state and is refused everything else as before."""
    me = client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    assert (me.json()["member"]["account_status"], me.json()["projects"]) == ("pending", [])
    refused = client.get("/api/v1/projects")
    assert (refused.status_code, reason(refused)) == (403, "account_pending")
    [mine] = [s for s in client.get("/api/v1/auth/sessions").json()["items"] if s["current"]]
    assert (mine["method"], mine["second_factor"], mine["good_standing"]) == (
        "password",
        True,
        False,
    )


def test_a_pending_account_finishes_its_sign_in_with_the_mailed_code(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    client = owing_the_mail(make_client, migrated)
    _, code, _ = mail_factor_tests.last_mail(migrated)
    done = mail_factor_tests.verify(client, email_code=code)
    assert done.status_code == 200, done.text
    restricted_pending_session(client)


def test_a_pending_account_finishes_its_sign_in_with_the_mailed_link(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    client = owing_the_mail(make_client, migrated)
    token, _, _ = mail_factor_tests.last_mail(migrated)
    assert token is not None
    done = mail_factor_tests.verify(client, email_token=token)
    assert done.status_code == 200, done.text
    restricted_pending_session(client)


def test_a_pending_account_has_the_mail_sent_again_and_finishes_with_the_new_code(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    client = owing_the_mail(make_client, migrated)
    _, first, _ = mail_factor_tests.last_mail(migrated)
    again = mail_factor_tests.resend(client)
    assert again.status_code == 200, again.text
    assert len(mail_factor_tests.mails(migrated)) == 2
    _, code, _ = mail_factor_tests.last_mail(migrated)
    if first != code:  # the earlier code is void (§2.8.8)
        void = mail_factor_tests.verify(client, email_code=first)
        assert (void.status_code, void.json()["error"]["code"]) == (403, "code_invalid")
    done = mail_factor_tests.verify(client, email_code=code)
    assert done.status_code == 200, done.text
    restricted_pending_session(client)


def test_a_pending_account_changes_its_password_after_the_step_up_by_mail(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`POST /auth/password` is a step-up call (§2.8.4), and with the mail as second factor
    every human is asked: the session the registration started, which never gave a second
    factor, has the code mailed, gives it, and changes the password."""
    done, _ = pending_account(make_client, migrated)
    client = mail_browser(make_client)
    client.cookies.set(SESSION_COOKIE, done.session_id)
    client.cookies.set("maity_csrf", done.csrf)
    new = "another good long passphrase"
    change = {"current": PASSWORD, "new": new}
    headers = {"X-CSRF-Token": done.csrf}
    asked = client.post("/api/v1/auth/password", json=change, headers=headers)
    assert (asked.status_code, reason(asked)) == (403, "step_up_required")
    sent = mail_factor_tests.resend(client)
    assert sent.status_code == 200, sent.text
    token, code, _ = mail_factor_tests.last_mail(migrated)
    assert token is None  # a step-up's mail carries a code only
    stepped = mail_factor_tests.verify(client, email_code=code)
    assert stepped.status_code == 200 and "valid_until" in stepped.json(), stepped.text
    changed = client.post("/api/v1/auth/password", json=change, headers=headers)
    assert changed.status_code == 200, changed.text
    assert client.get("/api/v1/me").json()["member"]["account_status"] == "pending"
    old = make_client().post("/api/v1/auth/login", json={"email": ADDRESS, "password": PASSWORD})
    assert old.status_code == 401, old.text
    assert by_password(make_client, done.human_id, new).get("/me").status_code == 200


# --- (4) the same account once it is approved ------------------------------------------------


def test_an_approval_gives_the_sessions_that_were_there_their_good_standing(
    admin: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§2.7.5: the sessions stay and gain good standing by §2.6.5's rules from then on.
    Nothing is stored with the session: the next call reads the account as it is."""
    older, younger, older_id, _, human_id = waiting(make_client, migrated)
    assert younger.delete(f"/auth/sessions/{older_id}").status_code == 403
    approved = admin.post(f"{ADMIN}/{human_id}/approve")
    assert approved.status_code == 200, approved.text
    assert sorted((s["method"], s["good_standing"]) for s in listed(younger)) == [
        ("password", True),
        ("register", True),
    ]
    ended = younger.delete(f"/auth/sessions/{older_id}")
    assert ended.status_code == 200, ended.text
    assert older.get("/auth/session").status_code == 401


@pytest.mark.parametrize("call", sorted(BEHIND))
def test_an_active_accounts_password_session_passes_every_standing_check(
    scene: Scene, call: str
) -> None:
    """The control of the matrix above, with the confinement in place: the same call, the
    same preparation, an account that does not wait."""
    prepare, attempt = BEHIND[call]
    prepare(scene)
    assert attempt(scene) is None


# --- (5) an ordinary account, as before ------------------------------------------------------


def test_an_ordinary_accounts_young_password_session_ends_an_older_one(
    make_client: ClientFactory, migrated: Engine
) -> None:
    older = flow.human(make_client, migrated)
    older_id = own(older)
    aged(migrated, older_id, timedelta(hours=3))
    younger = flow.human(make_client, migrated)  # the same human, a second browser
    assert [s["good_standing"] for s in listed(younger)] == [True, True]
    ended = younger.delete(f"/auth/sessions/{older_id}")
    assert ended.status_code == 200, ended.text
    assert older.get("/auth/session").status_code == 401


def test_end_others_from_an_ordinary_accounts_young_password_session_ends_them_all(
    make_client: ClientFactory, migrated: Engine
) -> None:
    older = flow.human(make_client, migrated)
    aged(migrated, own(older), timedelta(hours=3))
    younger = flow.human(make_client, migrated)
    answer = younger.post("/auth/sessions/end-others")
    assert answer.status_code == 200, answer.text
    assert [s["current"] for s in answer.json()["items"]] == [True]
    assert older.get("/auth/session").status_code == 401


def test_an_ordinary_accounts_mail_session_keeps_the_rules_it_had(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Not in good standing by its method: it never ends the password session, and while it
    is young no older session either (§2.6.5), exactly as before."""
    strong = flow.human(make_client, migrated)
    strong_id = own(strong)
    aged(migrated, strong_id, timedelta(hours=3))
    old_weak, old_weak_id = plant(make_client, migrated, strong.id, "device_code", 120)
    weak, _ = plant(make_client, migrated, strong.id, "email_link", 5)
    standing = {s["id"]: s["good_standing"] for s in listed(weak)}
    assert (standing[strong_id], standing[old_weak_id], standing[own(weak)]) == (True, False, False)
    refused = weak.delete(f"/auth/sessions/{strong_id}")
    assert (refused.status_code, reason(refused)) == (403, "not_in_good_standing")
    too_new = weak.delete(f"/auth/sessions/{old_weak_id}")
    assert (too_new.status_code, reason(too_new)) == (403, "session_too_new")
    assert old_weak.delete(f"/auth/sessions/{own(weak)}").status_code == 200


def test_the_callers_account_status_is_read_from_the_account_when_the_call_carries_none(
    scene: Scene,
) -> None:
    """`account_status_of`: a caller built without the status authentication reads asks the
    account's row, so no reader of good standing answers for a status it did not see."""
    with scene.engine.begin() as conn:
        assert account_status_of(conn, scene.caller()) == "active"
        conn.execute(
            update(t.human).where(t.human.c.id == scene.owner.id).values(account_status="pending")
        )
        assert account_status_of(conn, scene.caller()) == "pending"
