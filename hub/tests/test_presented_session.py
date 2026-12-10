"""One reader of a presented session cookie (`auth.caller.presented_hash`,
`auth.caller.live_session_row`): what each place that reads a `maity_session` value answers
for an ASCII value, a non-ASCII one, an empty one, an ended session and an expired one
(docs/api.md §2.1, hub/context/auth.md). Each place keeps its own answer, and the places do
not all answer alike: that is pinned here, so a change of the shared reader shows."""

from __future__ import annotations

import re
import sys
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, event, select, update

from maity_hub import access, clock
from maity_hub import tables as t
from maity_hub.auth import caller as caller_module
from maity_hub.auth.caller import RequestFacts
from maity_hub.errors import ApiError
from maity_hub.net import Origin
from maity_hub.routes import auth as auth_routes
from tests import factory
from tests.conftest import ClientFactory
from tests.statements import listening
from tests.test_email_sign_in import setup as email_setup

# Raw bytes, since the client encodes a str header as ASCII; Starlette reads the cookie header
# as latin-1, so the UTF-8 "é" arrives as "Ã©" and is non-ASCII.
NON_ASCII = "s\xe9"
NON_ASCII_HEADER = b"s\xe9"

# The states a presented value is in. `live` is a session of an ASCII id; `deleted` is a live
# session of a human whose account is deleted (§2.9).
STATES = ["live", "ended", "expired", "deleted"]
# Values that name no session whatever the database holds.
NAMELESS = ["unknown", "non-ascii", "empty", "absent"]
CASES = STATES + NAMELESS


def state_of(case: str) -> str:
    """What the database holds when `case` is presented: the session in that state, or a live
    one that the value does not name."""
    return case if case in STATES else "live"


class Presented:
    """One session in `state`, and the value each case presents."""

    def __init__(self, engine: Engine, state: str, session_id: str, csrf: str, human: str) -> None:
        self.engine, self.state, self.csrf, self.human = engine, state, csrf, human
        self.id_hash = caller_module.session_id_hash(session_id)
        self._value = session_id

    def value(self, case: str) -> str | None:
        if case in STATES:
            return self._value
        return {"unknown": "no-such-session", "non-ascii": NON_ASCII, "empty": "", "absent": None}[
            case
        ]

    def header(self, case: str) -> bytes:
        """A `Cookie` header presenting `case`; none for an absent cookie."""
        if case == "absent":
            return b"other=1"
        if case == "non-ascii":
            return b"maity_session=" + NON_ASCII_HEADER
        return b"maity_session=" + (self.value(case) or "").encode()

    def row(self) -> Any:
        with self.engine.begin() as conn:
            return conn.execute(
                select(t.human_session).where(t.human_session.c.id_hash == self.id_hash)
            ).one()


def present(
    make_client: ClientFactory, engine: Engine, state: str, client: Any = None
) -> Presented:
    """A signed-in human whose one session is put in `state`: the cookie it was given is the
    value that session answers to."""
    owner = factory.human(engine, "maintainer")
    client = client or make_client()
    assert factory.login_handle(client, "maintainer").status_code == 200
    session_id, csrf = client.cookies["maity_session"], client.cookies["maity_csrf"]
    now = clock.now()
    values: dict[str, Any] = {
        "ended": {"ended_at": now},
        "expired": {"expires_at": now - timedelta(seconds=1)},
    }.get(state, {})
    with engine.begin() as conn:
        if values:
            conn.execute(
                update(t.human_session).where(t.human_session.c.human_id == owner).values(**values)
            )
        if state == "deleted":
            conn.execute(update(t.human).where(t.human.c.id == owner).values(deleted_at=now))
        stored = conn.execute(
            select(t.human_session.c.csrf_token).where(t.human_session.c.human_id == owner)
        ).scalar_one()
    assert stored == csrf
    return Presented(engine, state, session_id, csrf, owner)


@pytest.mark.parametrize(
    ("value", "named"),
    [
        ("abc", True),
        ("a" * 128, True),
        (NON_ASCII, False),
        ("é", False),
        ("", False),
        (None, False),
    ],
)
def test_presented_hash_names_a_session_only_for_a_non_empty_ascii_value(
    value: str | None, named: bool
) -> None:
    expected = caller_module.session_id_hash(value) if named and value else None
    assert caller_module.presented_hash(value) == expected


@pytest.mark.parametrize("case", CASES)
def test_the_live_row_is_a_session_not_ended_and_not_expired(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    held = present(make_client, migrated, state_of(case))
    with migrated.connect() as conn:
        row = caller_module.live_session_row(conn, held.value(case))
    # Its human's deletion is not its question (`has_live_session` asks it, `_anonymous` not).
    assert (row is not None) is (case in ("live", "deleted"))
    if row is not None:
        assert row.id_hash == held.id_hash


@pytest.mark.parametrize("case", CASES)
def test_a_cookie_call_answers_only_for_a_live_session(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    """`caller._cookie` through `GET /me`: 200 for a live session of a live account, else 401."""
    held = present(make_client, migrated, state_of(case))
    headers: Any = {"Cookie": held.header(case)}
    response = make_client().get("/api/v1/me", headers=headers)
    if case == "live":
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 401, response.text
        assert response.headers["Maity-Error"] == "unauthenticated"


@pytest.mark.parametrize("case", CASES)
def test_has_live_session_answers_true_only_for_a_live_session_of_a_live_account(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    held = present(make_client, migrated, state_of(case))
    value = held.value(case)
    cookies = {} if value is None else {caller_module.SESSION_COOKIE: value}
    with migrated.connect() as conn:
        assert caller_module.has_live_session(conn, cookies) is (case == "live")


@pytest.mark.parametrize("case", CASES)
def test_end_presented_ends_what_is_not_ended_even_when_it_is_expired(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    """A login ends the session its browser presents (§2.6.5). Unlike the live row it does not
    ask whether the session is still alive: an expired one that was never ended is ended too."""
    held = present(make_client, migrated, state_of(case))
    before = held.row()
    with migrated.begin() as conn:
        auth_routes.end_presented(conn, held.value(case))
    after = held.row()
    if case in ("live", "expired", "deleted"):
        assert after.ended_at is not None and after.ended_by == "logout"
    elif case == "ended":
        assert (after.ended_at, after.ended_by) == (before.ended_at, before.ended_by)
    else:
        assert (after.ended_at, after.ended_by) == (None, None)


@pytest.mark.parametrize("case", CASES)
def test_the_dashboard_gate_names_the_human_only_of_a_live_session_of_a_live_account(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    """`access._session_human`: the human of a live session, else None."""
    held = present(make_client, migrated, state_of(case))
    value = held.value(case)
    with migrated.connect() as conn:
        human = access._session_human(conn, value if value is not None else "")
    assert human == (held.human if case == "live" else None)


@pytest.mark.parametrize("case", CASES)
def test_a_mail_sign_in_refuses_a_wrong_csrf_token_only_of_a_live_session(
    make_client: ClientFactory, migrated: Engine, case: str
) -> None:
    """`email_sign_in._anonymous`: a session that is not ended and not expired holds the call
    to its CSRF token, whoever the account is (a deleted one included: it asks no more than
    the session); a value that names no live session holds it to nothing."""
    client, _ = email_setup(make_client, migrated)  # the account the mail goes to: `ada`
    held = present(make_client, migrated, state_of(case), client)  # another human's session
    body = {"address": "ada@example.com"}
    wrong: Any = {"Cookie": held.header(case), "x-csrf-token": "wrong"}
    response = client.post("/api/v1/auth/email-link", json=body, headers=wrong)
    holds = case in ("live", "deleted")
    assert response.status_code == (403 if holds else 202), response.text
    if holds:
        assert response.json()["error"]["code"] == "csrf_mismatch"
        right: Any = {"Cookie": held.header(case), "x-csrf-token": held.csrf}
        assert client.post("/api/v1/auth/email-link", json=body, headers=right).status_code == 202


# A standalone SELECT, by the first table after FROM (as `tests/test_auth_statements.py`).
_FROM = re.compile(r"^\s*SELECT\b.*?\bFROM\s+(\w+)", re.IGNORECASE | re.DOTALL)

# The three public sign-in calls whose `_anonymous` runs before the IP limit (`LOGIN_BY_ADDRESS`,
# `_page_limit`): `POST /auth/email-code`, `POST /auth/password-reset/check` and `/complete`.
ANONYMOUS_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("/api/v1/auth/email-code", {"code": "123456"}),
    ("/api/v1/auth/password-reset/check", {"token": "x"}),
    ("/api/v1/auth/password-reset/complete", {"token": "x", "new": "a new password"}),
]
ANONYMOUS_IDS = [path for path, _ in ANONYMOUS_CALLS]


def _in_anonymous() -> bool:
    frame: Any = sys._getframe()
    while frame is not None:
        if frame.f_code.co_name == "_anonymous":
            return True
        frame = frame.f_back
    return False


def checkouts_in_anonymous(call: Any) -> int:
    """The connections `call` takes from any pool while `email_sign_in._anonymous` runs: a
    pool `checkout` whose stack holds `_anonymous`. The call's own later reads are not
    counted, and neither is the app's background work."""
    seen = [0]

    def checkout(*_: Any) -> None:
        if _in_anonymous():
            seen[0] += 1

    event.listen(Engine, "checkout", checkout)
    try:
        call()
    finally:
        event.remove(Engine, "checkout", checkout)
    return seen[0]


@pytest.mark.parametrize("path,body", ANONYMOUS_CALLS, ids=ANONYMOUS_IDS)
@pytest.mark.parametrize("case", ["absent", "empty", "non-ascii", "unknown"])
def test_a_public_sign_in_call_takes_no_connection_for_a_value_that_names_no_session(
    make_client: ClientFactory, path: str, body: dict[str, Any], case: str
) -> None:
    """`email_sign_in._anonymous` asks `presented_hash` before it connects: an absent, empty or
    non-ASCII cookie names no session, so the call takes no connection before its IP limit.
    An unknown ASCII value does take one, to look the session up."""
    client = make_client()
    cookie = {
        "absent": None,
        "empty": b"maity_session=",
        "non-ascii": b"maity_session=" + NON_ASCII_HEADER,
        "unknown": b"maity_session=no-such-session",
    }[case]
    headers: Any = {} if cookie is None else {"Cookie": cookie}
    answers: list[Any] = []

    def call() -> None:
        answers.append(client.post(path, json=body, headers=headers))

    taken = checkouts_in_anonymous(call)
    assert answers[0].status_code != 500, answers[0].text
    assert taken == (1 if case == "unknown" else 0)


@pytest.mark.parametrize("path,body", ANONYMOUS_CALLS, ids=ANONYMOUS_IDS)
@pytest.mark.parametrize("case", ["live", "expired"])
def test_the_session_is_judged_alive_after_the_connection_is_back(
    make_client: ClientFactory, migrated: Engine, path: str, body: dict[str, Any], case: str
) -> None:
    """`email_sign_in._anonymous` reads the session's row, gives the connection back, and only
    then reads the clock for `session_alive`, as before the shared reader."""
    client, _ = email_setup(make_client, migrated)
    held = present(make_client, migrated, case, client)
    log: list[str] = []
    real_now = clock.now

    def now() -> Any:
        if _in_anonymous():
            log.append("clock")
        return real_now()

    def checkin(*_: Any) -> None:
        if _in_anonymous():
            log.append("release")

    wrong: Any = {"Cookie": held.header(case), "x-csrf-token": "wrong"}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(clock, "now", now)
        event.listen(Engine, "checkin", checkin)
        try:
            response = client.post(path, json=body, headers=wrong)
        finally:
            event.remove(Engine, "checkin", checkin)
    if case == "live":
        assert response.json()["error"]["code"] == "csrf_mismatch", response.text
    assert "clock" in log and "release" in log, log
    assert log.index("release") < log.index("clock"), log


def cookie_facts(value: str | None) -> RequestFacts:
    """The facts of a `GET /me` that presents `value` as its `maity_session` cookie."""
    cookies = {} if value is None else {caller_module.SESSION_COOKIE: value}
    return RequestFacts(
        method="GET",
        raw_path=b"/api/v1/me",
        path="/api/v1/me",
        raw_query=b"",
        headers={},
        cookies=cookies,
        body=b"",
        origin=Origin("203.0.113.7", "https"),
        allow_plain_http=False,
    )


def test_an_empty_cookie_is_refused_without_a_statement(migrated: Engine) -> None:
    """`caller._cookie` and `access._session_human` take `presented_hash`, which is `None` for
    an empty value, and refuse before their joined query: one statement fewer than before the
    shared reader, with the same refusal. This pins that as deliberate. An unknown non-empty
    value still reads its session once."""
    with migrated.connect() as conn:

        def reads(call: Any) -> tuple[int, Any]:
            seen = [0]

            def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
                found = _FROM.match(statement)
                if found and found.group(1) == "human_session":
                    seen[0] += 1

            with listening(migrated, count):
                answer = call()
            return seen[0], answer

        def cookie_call(value: str) -> Any:
            try:
                caller_module.authenticate(conn, cookie_facts(value))
            except ApiError as error:
                return error.status
            return 200

        empty_cookie, refused = reads(lambda: cookie_call(""))
        unknown_cookie, _ = reads(lambda: cookie_call("no-such-session"))
        empty_gate = reads(lambda: access._session_human(conn, ""))[0]
        unknown_gate = reads(lambda: access._session_human(conn, "no-such-session"))[0]
    assert refused == 401
    assert (empty_cookie, unknown_cookie) == (0, 1)
    assert (empty_gate, unknown_gate) == (0, 1)
