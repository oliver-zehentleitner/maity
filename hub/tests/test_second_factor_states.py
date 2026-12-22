"""The second factor's gate, path by path (docs/api.md §2.8.2, §2.8.5, §2.8.8): what
`second_factor.state` answers for every stored session state, policy, factor, address and
standing it tells apart, what `gate` makes of each answer, what `session_view` shows of a
session that owes a step, and `view` over the same matrix (tsk-b66k55admewq).

The paths are numbered 0 to 17 as the card's plan lists them, and every case is named by its
path, so a failure reads "path 8: ...". The rows are written straight into the database and the
functions are called as `deps` and the routes call them: no request, so a case is one policy,
one human and one session row, nothing else."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock, instance_settings
from maity_hub import tables as t
from maity_hub.auth import second_factor, sessions
from maity_hub.auth.caller import Caller, session_expires_at
from maity_hub.config import Settings
from maity_hub.errors import ApiError
from maity_hub.mail import address as addresses
from maity_hub.notifications.address import claim_verified
from tests import factory
from tests.statements import count_statements
from tests.test_two_factor import START, Clock, records_of
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

ADDRESS = "ada@example.com"


@dataclass(frozen=True)
class Case:
    """One human under one policy. `factor`: `none` (no row), `totp` (enrolled) or `reset`
    (a row with `reset_required` and no secret). `address`: `never`, `verified` or `lost`
    (verified once, disabled now). `who`: `plain`, `admin` (the instance admin) or `owner`
    (of a project). `session` is the stored state of the session row; `want` what `state`
    answers for it."""

    name: str
    policy: str
    session: str = "full"
    factor: str = "none"
    address: str = "never"
    who: str = "plain"
    want: str = "full"


def person(engine: Engine, case: Case) -> str:
    """The case's policy and human, as rows; the human's id."""
    admin = factory.earlier_admin(engine)  # so that the human under test is not the admin
    human = admin if case.who == "admin" else factory.human(engine, "ada")
    if case.who == "owner":
        factory.membership(engine, factory.project(engine, "owned"), "owner", human_id=human)
    if case.address != "never":
        addresses.prepare(engine, None)
    with engine.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", case.policy, None)
        if case.address != "never":
            assert claim_verified(conn, ADDRESS, human, secret_key=None)
        if case.address == "lost":
            conn.execute(
                update(t.notification_settings)
                .where(t.notification_settings.c.human_id == human)
                .values(address_status="disabled")
            )
        if case.factor == "totp":
            conn.execute(
                insert(t.second_factor).values(
                    human_id=human,
                    secret=b"sealed",
                    generation=1,
                    enrolled_at=clock.now(),
                    last_used_at=clock.now(),
                )
            )
            conn.execute(
                insert(t.recovery_code),
                [
                    {"human_id": human, "code_hash": "a" * 64, "used_at": None},
                    {"human_id": human, "code_hash": "b" * 64, "used_at": clock.now()},
                ],
            )
        if case.factor == "reset":
            conn.execute(insert(t.second_factor).values(human_id=human, reset_required=True))
    return human


def session_of(engine: Engine, human: str, stored: str, method: str = "password") -> Any:
    """A session row of `human` in the stored state, as a sign-in's first factor makes it."""
    with engine.begin() as conn:
        _, _, public_id = sessions.create(
            conn, human, method=method, address="203.0.113.7", user_agent=None, state=stored
        )
        return conn.execute(
            select(t.human_session).where(t.human_session.c.public_id == public_id)
        ).one()


def reread(engine: Engine, row: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.human_session).where(t.human_session.c.public_id == row.public_id)
        ).one()


def cookie_caller(human: str, row: Any) -> Caller:
    """The caller of a cookie call, with the row authentication read (`deps`)."""
    return Caller(
        kind="human", via="cookie", human_id=human, human_session=row.id_hash, session_row=row
    )


SECOND, ENROL, FULL = "second_factor", "enrolment", "full"

STATES = [
    # --- a session that owes the second step ---
    Case("path 1: second step, policy off", "off", SECOND, "totp", want="ended"),
    Case("path 1: second step, policy off, no factor", "off", SECOND, want="ended"),
    Case("path 2: second step by mail, policy optional", "optional", SECOND, want="ended"),
    Case(
        "path 2: second step by mail, policy optional, verified address",
        "optional",
        SECOND,
        address="verified",
        want="ended",
    ),
    Case(
        "path 2: second step by mail, policy required_admins",
        "required_admins",
        SECOND,
        who="admin",
        want="ended",
    ),
    Case(
        "path 3: second step by mail, policy email",
        "email",
        SECOND,
        address="verified",
        want=SECOND,
    ),
    Case(
        "path 3: second step by mail, policy email, address lost",
        "email",
        SECOND,
        address="lost",
        want=SECOND,
    ),
    Case("path 4: second step by TOTP, policy optional", "optional", SECOND, "totp", want=SECOND),
    Case(
        "path 4: second step by TOTP, policy required_admins",
        "required_admins",
        SECOND,
        "totp",
        who="admin",
        want=SECOND,
    ),
    Case(
        "path 4: second step by TOTP, policy email",
        "email",
        SECOND,
        "totp",
        address="verified",
        want=SECOND,
    ),
    # --- an enrolment session: the sign-in is not complete ---
    Case("path 5: enrolment session, policy off", "off", ENROL, who="admin", want="ended"),
    Case(
        "path 5: enrolment session, policy off, reset required", "off", ENROL, "reset", want="ended"
    ),
    Case(
        "path 6: enrolment session, enrolled meanwhile, policy optional",
        "optional",
        ENROL,
        "totp",
        want="ended",
    ),
    Case(
        "path 6: enrolment session, enrolled meanwhile, policy required_admins",
        "required_admins",
        ENROL,
        "totp",
        who="admin",
        want="ended",
    ),
    Case(
        "path 6: enrolment session, enrolled meanwhile, policy email",
        "email",
        ENROL,
        "totp",
        want="ended",
    ),
    Case(
        "path 7: enrolment session, policy email, verified address",
        "email",
        ENROL,
        address="verified",
        want="ended",
    ),
    Case(
        "path 7: enrolment session, policy email, verified address, reset required",
        "email",
        ENROL,
        "reset",
        address="verified",
        want="ended",
    ),
    Case(
        "path 8: enrolment session, policy email, address lost, no reset",
        "email",
        ENROL,
        address="lost",
        want="ended",
    ),
    Case("path 9: enrolment session, policy email, never an address", "email", ENROL, want=ENROL),
    Case(
        "path 9: enrolment session, policy email, never an address, reset required",
        "email",
        ENROL,
        "reset",
        want=ENROL,
    ),
    Case(
        "path 9: enrolment session, policy email, address lost, reset required",
        "email",
        ENROL,
        "reset",
        address="lost",
        want=ENROL,
    ),
    Case(
        "path 10: enrolment session, policy optional, reset required",
        "optional",
        ENROL,
        "reset",
        want=ENROL,
    ),
    Case(
        "path 10: enrolment session, policy required_admins, reset required",
        "required_admins",
        ENROL,
        "reset",
        want=ENROL,
    ),
    Case(
        "path 11: enrolment session, policy required_admins, the admin",
        "required_admins",
        ENROL,
        who="admin",
        want=ENROL,
    ),
    Case(
        "path 11: enrolment session, policy required_admins, an owner",
        "required_admins",
        ENROL,
        who="owner",
        want=ENROL,
    ),
    Case("path 12: enrolment session, policy optional, nothing asks", "optional", ENROL, want=FULL),
    Case(
        "path 12: enrolment session, policy optional, the admin",
        "optional",
        ENROL,
        who="admin",
        want=FULL,
    ),
    Case(
        "path 12: enrolment session, policy required_admins, neither admin nor owner",
        "required_admins",
        ENROL,
        want=FULL,
    ),
    # --- a full session ---
    Case("path 13: full session, policy off", "off", want=FULL),
    Case("path 13: full session, policy off, reset required", "off", factor="reset", want=FULL),
    Case(
        "path 13: full session, policy off, the admin, enrolled", "off", factor="totp", who="admin"
    ),
    Case("path 14: full session, enrolled, policy optional", "optional", factor="totp", want=FULL),
    Case(
        "path 14: full session, enrolled, policy required_admins, the admin",
        "required_admins",
        factor="totp",
        who="admin",
        want=FULL,
    ),
    Case("path 14: full session, enrolled, policy email", "email", factor="totp", want=FULL),
    Case("path 15: full session, policy optional, no factor", "optional", want=FULL),
    Case("path 15: full session, policy optional, the admin", "optional", who="admin", want=FULL),
    Case(
        "path 15: full session, policy optional, reset required",
        "optional",
        factor="reset",
        want=ENROL,
    ),
    Case(
        "path 16: full session, policy required_admins, the admin",
        "required_admins",
        who="admin",
        want=ENROL,
    ),
    Case(
        "path 16: full session, policy required_admins, an owner",
        "required_admins",
        who="owner",
        want=ENROL,
    ),
    Case(
        "path 16: full session, policy required_admins, neither admin nor owner",
        "required_admins",
        want=FULL,
    ),
    Case(
        "path 16: full session, policy required_admins, neither, reset required",
        "required_admins",
        factor="reset",
        want=ENROL,
    ),
    Case(
        "path 17: full session, policy email, verified address",
        "email",
        address="verified",
        want=FULL,
    ),
    Case(
        "path 17: full session, policy email, verified address, reset required",
        "email",
        factor="reset",
        address="verified",
        want=FULL,
    ),
    Case(
        "path 17: full session, policy email, address lost, no reset",
        "email",
        address="lost",
        want=FULL,
    ),
    Case(
        "path 17: full session, policy email, address lost, reset required",
        "email",
        factor="reset",
        address="lost",
        want=ENROL,
    ),
    Case("path 17: full session, policy email, never an address", "email", want=ENROL),
]

REASON = {SECOND: "second_factor_required", ENROL: "second_factor_enrolment_required"}
ENDED_BY = {"ended": "second_factor_disabled", "expired": "expired"}


def gate_answer(conn: Any, hub: Settings, caller: Caller, method: str, path: str) -> Any:
    """What `gate` makes of the call: None when it passes, (403, code, reason) for its refusal,
    ("ended", id_hash, by) for a session it hands to `deps` to end."""
    try:
        second_factor.gate(conn, hub, caller, method, f"/api/v1{path}")
    except second_factor.SessionEnded as ended:
        return ("ended", ended.id_hash, ended.by)
    except ApiError as refused:
        return (refused.status, refused.code, refused.details["reason"])
    return None


@pytest.mark.parametrize("case", STATES, ids=lambda case: case.name)
def test_the_state_and_the_gate_on_every_path(
    migrated: Engine, settings: Settings, moment: Clock, case: Case
) -> None:
    human = person(migrated, case)
    row = session_of(migrated, human, case.session)
    assert (row.state, row.sign_in_complete) == (case.session, case.session == FULL)
    moment.move(seconds=30)
    with migrated.connect() as conn:
        assert second_factor.state(conn, settings, row) == case.want
        conn.rollback()  # path 12 writes; its writes are held below, on their own
    caller = cookie_caller(human, row)
    with migrated.connect() as conn:
        # `GET /auth/session` is on both lists of calls, `GET /me` on neither.
        session = gate_answer(conn, settings, caller, "GET", "/auth/session")
        me = gate_answer(conn, settings, caller, "GET", "/me")
        conn.rollback()
    if case.want == FULL:
        assert (session, me) == (None, None)
    elif case.want in ENDED_BY:
        # Ended whatever the call, one of its own few included; `deps` ends it and answers 401.
        assert session == me == ("ended", row.id_hash, ENDED_BY[case.want])
    else:
        assert (session, me) == (None, (403, "forbidden", REASON[case.want]))
    kept = reread(migrated, row)  # nothing here committed a change of the session
    assert (kept.state, kept.sign_in_complete, kept.ended_at) == (
        case.session,
        case.session == FULL,
        None,
    )


@pytest.mark.parametrize(
    "caller",
    [
        Caller(kind="agent", via="bearer", agent_id="agt-none"),
        Caller(kind="agent", via="signed", agent_id="agt-none"),
        Caller(kind="runner", via="signed", runner_id="run-none"),
        Caller(kind="human", via="bearer", human_id="hum-none"),  # a human without a session
    ],
    ids=lambda caller: f"{caller.kind} by {caller.via}",
)
def test_path_0_the_gate_returns_at_once_without_a_cookie_session(
    migrated: Engine, settings: Settings, caller: Caller
) -> None:
    """Path 0: an agent, a runner or a human caller without a dashboard session passes on
    every call, under the strictest policy, without one statement."""
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", "required_admins", None)
    with migrated.connect() as conn:
        sent = count_statements(
            migrated, lambda: second_factor.gate(conn, settings, caller, "POST", "/api/v1/projects")
        )
    assert sent == 0


# --- the life of a second step (paths 3 and 4) -------------------------------------------------

BY_TOTP = Case("path 4: the second step by TOTP lives 5 minutes", "optional", SECOND, "totp")
BY_MAIL = Case(
    "path 3: the second step by mail lives 15 minutes", "email", SECOND, address="verified"
)
BY_MAIL_AND_ENROLLED = Case(
    "path 4: the second step by TOTP lives 5 minutes under email too",
    "email",
    SECOND,
    "totp",
    address="verified",
)


@pytest.mark.parametrize(
    ("case", "minutes"),
    [(BY_TOTP, 5), (BY_MAIL, 15), (BY_MAIL_AND_ENROLLED, 5)],
    ids=lambda value: value.name if isinstance(value, Case) else f"{value} minutes",
)
def test_a_second_step_expires_at_its_life_and_not_before(
    migrated: Engine, settings: Settings, moment: Clock, case: Case, minutes: int
) -> None:
    human = person(migrated, case)
    row = session_of(migrated, human, SECOND)
    assert row.created_at == START
    caller = cookie_caller(human, row)

    def at(**since_the_first_factor: float) -> tuple[str, Any]:
        moment.at = START + timedelta(**since_the_first_factor)
        with migrated.connect() as conn:
            return (
                second_factor.state(conn, settings, row),
                gate_answer(conn, settings, caller, "GET", "/auth/session"),
            )

    alive = (SECOND, None)
    expired = ("expired", ("ended", row.id_hash, "expired"))
    assert at(seconds=0) == alive
    assert at(minutes=minutes, seconds=-1) == alive  # the last second of its life
    assert at(minutes=minutes) == expired  # at the life, not only after it
    assert at(minutes=minutes, seconds=1) == expired
    # The two lives next to each other: a mail session is alive where a TOTP one has expired.
    assert at(minutes=6) == (alive if minutes == 15 else expired)
    assert at(minutes=14, seconds=59) == (alive if minutes == 15 else expired)
    assert at(minutes=4, seconds=59) == alive


# --- what each session may call --------------------------------------------------------------

SECOND_STEP_MAY = [
    ("GET", "/bootstrap"),
    ("GET", "/auth/session"),
    ("POST", "/auth/second-factor/verify"),
    ("POST", "/auth/second-factor/email"),
    ("POST", "/auth/logout"),
]
ENROLMENT_MAY = [
    ("GET", "/bootstrap"),
    ("GET", "/auth/session"),
    ("POST", "/auth/logout"),
    ("POST", "/auth/reauthenticate"),
    ("GET", "/auth/second-factor"),
    ("POST", "/auth/second-factor/totp"),
    ("POST", "/auth/second-factor/totp/confirm"),
]
MOVED_MAY = [
    ("GET", "/me/notifications"),
    ("POST", "/me/notifications/read"),
    ("POST", "/auth/sessions/ses-0123456789ab/confirm"),
]
NOBODY_HELD_MAY = [
    ("GET", "/me"),
    ("GET", "/auth/sessions"),
    ("POST", "/auth/password"),
    ("POST", "/auth/second-factor/recovery-codes"),
    ("DELETE", "/auth/second-factor"),
    ("GET", "/projects"),
    ("POST", "/auth/sessions/end-others"),
]


def _dedupe(calls: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return list(dict.fromkeys(calls))


EVERY_CALL = _dedupe([*SECOND_STEP_MAY, *ENROLMENT_MAY, *MOVED_MAY, *NOBODY_HELD_MAY])

HELD = [
    (
        Case("path 4: a second-step session by TOTP", "optional", SECOND, "totp", want=SECOND),
        "password",
        SECOND_STEP_MAY,
    ),
    (
        Case(
            "path 3: a second-step session by mail",
            "email",
            SECOND,
            address="verified",
            want=SECOND,
        ),
        "password",
        SECOND_STEP_MAY,
    ),
    (
        Case(
            "path 11: a fresh enrolment session",
            "required_admins",
            ENROL,
            who="admin",
            want=ENROL,
        ),
        "password",
        ENROLMENT_MAY,
    ),
    (
        Case("path 9: a fresh enrolment session under email", "email", ENROL, want=ENROL),
        "password",
        ENROLMENT_MAY,
    ),
    (
        Case(
            "path 16: a full session in good standing moved into enrolment",
            "required_admins",
            who="admin",
            want=ENROL,
        ),
        "password",
        _dedupe([*ENROLMENT_MAY, *MOVED_MAY]),
    ),
    (
        Case(
            "path 16: a full session without standing moved into enrolment",
            "required_admins",
            who="owner",
            want=ENROL,
        ),
        "device_code",  # never confirmed: no good standing (§2.6.5)
        ENROLMENT_MAY,
    ),
    (
        Case(
            "path 15: a full session in good standing moved into enrolment by a reset",
            "optional",
            factor="reset",
            want=ENROL,
        ),
        "password",
        _dedupe([*ENROLMENT_MAY, *MOVED_MAY]),
    ),
    (
        Case(
            "path 17: a full session in good standing moved into enrolment under email",
            "email",
            want=ENROL,
        ),
        "password",
        _dedupe([*ENROLMENT_MAY, *MOVED_MAY]),
    ),
]


@pytest.mark.parametrize(("case", "method", "may"), HELD, ids=[held[0].name for held in HELD])
def test_a_held_session_reaches_its_own_calls_and_no_other(
    migrated: Engine,
    settings: Settings,
    moment: Clock,
    case: Case,
    method: str,
    may: list[tuple[str, str]],
) -> None:
    human = person(migrated, case)
    row = session_of(migrated, human, case.session, method)
    caller = cookie_caller(human, row)
    answers = {}
    with migrated.connect() as conn:
        for call in EVERY_CALL:
            answers[call] = gate_answer(conn, settings, caller, *call)
    refusal = (403, "forbidden", REASON[case.want])
    assert answers == {call: None if call in may else refusal for call in EVERY_CALL}


# --- path 12: the sign-in completes in place -----------------------------------------------------

IN_PLACE = [case for case in STATES if case.name.startswith("path 12:")]


def last_login(engine: Engine, human: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(t.human.c.last_login_at).where(t.human.c.id == human)
        ).scalar_one()


def sign_ins(engine: Engine, row: Any) -> list[Any]:
    created = records_of(engine, "session_created")
    return [record.data for record in created if record.data["session_id"] == row.public_id]


@pytest.mark.parametrize("case", IN_PLACE, ids=lambda case: case.name)
def test_path_12_completes_the_sign_in_in_place(
    migrated: Engine, settings: Settings, moment: Clock, case: Case
) -> None:
    """The enrolment session becomes a full one as it is: same cookie value and CSRF token, the
    sign-in recorded once and `last_login_at` moved to the call, not to the first factor."""
    human = person(migrated, case)
    row = session_of(migrated, human, ENROL)
    assert (last_login(migrated, human), sign_ins(migrated, row)) == (None, [])
    moment.move(minutes=3)
    with migrated.begin() as conn:
        second_factor.gate(conn, settings, cookie_caller(human, row), "GET", "/api/v1/me")
    after = reread(migrated, row)
    assert (after.state, after.sign_in_complete, after.ended_at) == (FULL, True, None)
    assert (after.id_hash, after.csrf_token, after.created_at) == (
        row.id_hash,
        row.csrf_token,
        row.created_at,
    )
    assert (after.second_factor, after.second_factor_at) == (None, None)  # no code was given
    assert last_login(migrated, human) == START + timedelta(minutes=3)
    [record] = sign_ins(migrated, row)
    assert (record["method"], record["ip"]) == ("password", "203.0.113.7")
    assert "second_factor" not in record
    # A second call with the row as it was read before: full, and no second record.
    with migrated.begin() as conn:
        assert second_factor.state(conn, settings, row) == FULL
    assert len(sign_ins(migrated, row)) == 1
    with migrated.begin() as conn:
        assert second_factor.state(conn, settings, after) == FULL


@pytest.mark.parametrize("case", IN_PLACE, ids=lambda case: case.name)
def test_path_12_refuses_a_session_that_ended_meanwhile(
    migrated: Engine, settings: Settings, moment: Clock, case: Case
) -> None:
    """The row is the one authentication read while the session was live; it was ended before
    the gate ran. Nothing completes: a 401 as authentication gives an ended session, no record,
    no `last_login_at`."""
    human = person(migrated, case)
    row = session_of(migrated, human, ENROL)
    with migrated.begin() as conn:
        sessions.end_where(conn, t.human_session.c.id_hash == row.id_hash, "end_others")
    for call in (
        lambda conn: second_factor.state(conn, settings, row),
        lambda conn: second_factor.gate(
            conn, settings, cookie_caller(human, row), "GET", "/api/v1/auth/session"
        ),
    ):
        with migrated.begin() as conn, pytest.raises(ApiError) as refused:
            call(conn)
        assert (refused.value.status, refused.value.code) == (401, "unauthenticated")
        assert str(refused.value) == "the session has ended or expired"
    after = reread(migrated, row)
    assert (after.state, after.sign_in_complete, after.ended_by) == (ENROL, False, "end_others")
    assert (last_login(migrated, human), sign_ins(migrated, row)) == (None, [])


# --- what `GET /auth/session` shows of a session that owes a step ------------------------------


def shown(engine: Engine, hub: Settings, row: Any) -> Any:
    with engine.connect() as conn:
        return second_factor.session_view(conn, hub, row)


def test_the_session_view_of_a_second_step_by_totp(
    migrated: Engine, settings: Settings, moment: Clock
) -> None:
    human = person(migrated, BY_MAIL_AND_ENROLLED)  # TOTP before mail (§2.8.8)
    row = session_of(migrated, human, SECOND)
    moment.move(minutes=2)
    assert shown(migrated, settings, row) == {
        "second_factor": "required",
        "session_id": row.public_id,
        "csrf_token": row.csrf_token,
        "expires_at": clock.rfc3339(START + timedelta(minutes=5)),
        "via": "totp",
    }
    moment.move(minutes=3)
    assert shown(migrated, settings, row) is None  # expired: no view, the gate ends it


@pytest.mark.parametrize("address", ["verified", "lost"])
def test_the_session_view_of_a_second_step_by_mail(
    migrated: Engine, settings: Settings, moment: Clock, address: str
) -> None:
    human = person(migrated, Case("mail", "email", SECOND, address=address))
    row = session_of(migrated, human, SECOND)
    moment.move(minutes=6)  # past a TOTP step's life
    want = {
        "second_factor": "required",
        "session_id": row.public_id,
        "csrf_token": row.csrf_token,
        "expires_at": clock.rfc3339(START + timedelta(minutes=15)),
        "via": "email",
        "mail": "unavailable",  # this row was sent no mail
    }
    if address == "verified":
        want["address_hint"] = "a***@example.com"
    assert shown(migrated, settings, row) == want
    moment.move(minutes=9)
    assert shown(migrated, settings, row) is None  # 15 minutes: expired


@pytest.mark.parametrize(
    "case",
    [
        Case("path 11: a fresh enrolment session", "required_admins", ENROL, who="admin"),
        Case("path 9: a fresh enrolment session under email", "email", ENROL),
        Case("path 16: a full session moved into enrolment", "required_admins", who="owner"),
        Case("path 15: a full session after a reset", "optional", factor="reset"),
    ],
    ids=lambda case: case.name,
)
def test_the_session_view_of_an_enrolment(
    migrated: Engine, settings: Settings, moment: Clock, case: Case
) -> None:
    human = person(migrated, case)
    row = session_of(migrated, human, case.session)
    moment.move(minutes=20)  # no second step's life applies: the session's own expiry
    expires = session_expires_at(row)
    assert expires == START + timedelta(days=14, seconds=60)  # idle, from the latest call
    assert shown(migrated, settings, row) == {
        "second_factor": "enrolment_required",
        "session_id": row.public_id,
        "csrf_token": row.csrf_token,
        "expires_at": clock.rfc3339(expires),
    }


@pytest.mark.parametrize(
    "case",
    [case for case in STATES if case.want in (FULL, "ended")],
    ids=lambda case: case.name,
)
def test_the_session_view_is_none_for_a_full_and_for_an_ended_session(
    migrated: Engine, settings: Settings, moment: Clock, case: Case
) -> None:
    human = person(migrated, case)
    row = session_of(migrated, human, case.session)
    with migrated.connect() as conn:
        assert second_factor.session_view(conn, settings, row) is None
        conn.rollback()


# --- `GET /auth/second-factor` over the same matrix ----------------------------------------------

NOT_ENROLLED = {
    "enrolled": False,
    "enrolled_at": None,
    "recovery_codes_left": 0,
    "recovery_codes_expiring": 0,
    "last_used_at": None,
}
ENROLLED = {
    "enrolled": True,
    "enrolled_at": clock.rfc3339(START),
    "recovery_codes_left": 1,  # of the two rows, the unused one
    "recovery_codes_expiring": 0,
    "last_used_at": clock.rfc3339(START),
}


def seen(policy: str, factor: str, via: str | None, required: bool, **who: str) -> Any:
    name = ", ".join([policy, factor, *who.values(), f"via {via}", f"required {required}"])
    return pytest.param(Case(name, policy, factor=factor, **who), via, required, id=name)


VIEWS = [
    # policy, factor, the route of a sign-in's second step, whether the factor is required
    seen("off", "none", None, False),
    seen("off", "totp", None, False),
    seen("off", "totp", None, False, who="admin"),
    seen("off", "reset", None, False),
    seen("optional", "none", None, False),
    seen("optional", "none", None, False, who="admin"),
    seen("optional", "totp", "totp", False),
    seen("optional", "totp", "totp", False, who="owner"),
    seen("optional", "reset", None, True),
    seen("required_admins", "none", None, False),
    seen("required_admins", "none", None, True, who="admin"),
    seen("required_admins", "none", None, True, who="owner"),
    seen("required_admins", "totp", "totp", False),
    seen("required_admins", "totp", "totp", True, who="admin"),
    seen("required_admins", "totp", "totp", True, who="owner"),
    seen("required_admins", "reset", None, True),
    seen("email", "none", "email", False, address="verified"),
    seen("email", "none", "email", False, address="lost"),
    seen("email", "none", None, True, address="never"),
    seen("email", "reset", "email", False, address="verified"),
    seen("email", "reset", None, True, address="lost"),
    seen("email", "reset", None, True, address="never"),
    seen("email", "totp", "totp", False, address="verified"),
    seen("email", "totp", "totp", True, address="lost"),  # TOTP is the only way in
    seen("email", "totp", "totp", True, address="never"),
    seen("email", "none", "email", False, address="verified", who="admin"),
]


@pytest.mark.parametrize(("case", "via", "required"), VIEWS)
def test_the_view_over_policy_factor_address_and_standing(
    migrated: Engine,
    settings: Settings,
    moment: Clock,
    case: Case,
    via: str | None,
    required: bool,
) -> None:
    human = person(migrated, case)
    moment.move(minutes=1)
    with migrated.connect() as conn:
        found = second_factor.view(conn, settings, human)
    assert found == {
        "instance_off": case.policy == "off",
        **(ENROLLED if case.factor == "totp" else NOT_ENROLLED),
        "via": via,
        "required": required,
    }
