"""One reader of a presented session cookie (`auth.caller.presented_hash`,
`auth.caller.live_session_row`): what each place that reads a `maity_session` value answers
for an ASCII value, a non-ASCII one, an empty one, an ended session and an expired one
(docs/api.md §2.1, hub/context/auth.md). Each place keeps its own answer, and the places do
not all answer alike: that is pinned here, so a change of the shared reader shows."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import access, clock
from maity_hub import tables as t
from maity_hub.auth import caller as caller_module
from maity_hub.routes import auth as auth_routes
from tests import factory
from tests.conftest import ClientFactory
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
