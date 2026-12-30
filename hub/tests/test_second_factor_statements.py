"""How often a request reads the second factor's row today (tsk-b66k55admewq): a pin of the
current numbers, not a budget anyone chose.

`second_factor.state`, `session_view` and `view` each ask `via`, `asks`, `must_enrol` and
`step_life`, and each of those reads the factor's row (`factor_of`) for itself; `GET /bootstrap`
runs the gate once for the request and once per caller part. A full session's gate reads the
row once and never under `off`, so the call every signed-in human makes all day gains nothing
from reading it once; the repeats fall on the rare sessions that owe a step, and on
`GET /auth/second-factor`. They stay as they are: each read sees what is committed when it
runs, and one read per call would decide from one row where a concurrent enrolment commits in
between. These numbers make that cost visible and a later change to it measurable.

Counted as `tests/test_auth_statements.py` counts: standalone SELECTs by the first table after
FROM, on the test's engine and the app's async engine (where a call authenticates and its gate
runs). The policy is the `instance_setting` read (`sign_in_settings.resolve`), once per
`policy()`."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import instance_settings
from maity_hub import tables as t
from maity_hub.auth import second_factor
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_auth_statements import TASKS, _reads
from tests.test_mail_factor import last_mail
from tests.test_mail_factor import login as mail_login
from tests.test_mail_factor import setup as mail_setup
from tests.test_mail_factor import verify as mail_verify
from tests.test_two_factor import KEY, Clock, enrol, parked_enrolment, second_step, signed_in
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)

SESSION = "/api/v1/auth/session"
FACTOR = "/api/v1/auth/second-factor"
BOOTSTRAP = "/api/v1/bootstrap?project=maintainer/maity"


def factor_reads(engine: Engine, client: Any, path: str) -> int:
    return _reads(engine, lambda: client.get(path))["second_factor"]


def factor_and_policy_reads(engine: Engine, client: Any, path: str) -> tuple[int, int]:
    reads = _reads(engine, lambda: client.get(path))
    return reads["second_factor"], reads["instance_setting"]


# --- the sessions ---------------------------------------------------------------------------------


def at_the_totp_step(make_client: ClientFactory, engine: Engine, moment: Clock) -> Any:
    """A session that owes the TOTP code, under `optional`; its human owns `maintainer/maity`."""
    human = signed_in(make_client, engine)
    flow.project(human)
    enrol(human, moment)
    client = make_client(secret_key=KEY)
    second_step(client)
    return client


def at_the_mail_step(make_client: ClientFactory, engine: Engine) -> Any:
    """A session that owes the mailed code, under `email`."""
    client, _ = mail_setup(make_client, engine)
    assert mail_login(client).json()["via"] == "email"
    return client


def in_enrolment_as_admin(make_client: ClientFactory, engine: Engine, moment: Clock) -> Any:
    """A fresh enrolment session of the instance admin under `required_admins`."""
    admin = signed_in(make_client, engine)
    flow.project(admin)  # before the policy holds the admin's own session at enrolment
    switched = admin.patch("/admin/settings/sign-in", {"second_factor": "required_admins"})
    assert switched.status_code == 200, switched.text
    parked = make_client(secret_key=KEY)
    assert factory.login_handle(parked, "maintainer").json() == {
        "second_factor": "enrolment_required"
    }
    return parked


def in_enrolment_under_email(make_client: ClientFactory, engine: Engine) -> Any:
    """A fresh enrolment session under `email` of a human who never had an address: its first
    factor is a device code (§2.1), so the session is made as that sign-in makes it."""
    client, human = mail_setup(make_client, engine, verified=False)
    with engine.begin() as conn:
        cookie, _, _, state = second_factor.begin(
            conn,
            client.app.state.settings,
            human,
            method="device_code",
            address="198.51.100.5",
            user_agent=None,
        )
    assert state == "enrolment"
    client.cookies.set("maity_session", cookie)
    return client


def owed(client: Any) -> Any:
    """What `GET /auth/session` says the session owes, None for a full one."""
    answer = client.get(SESSION)
    assert answer.status_code == 200, answer.text
    return answer.json().get("second_factor")


# --- `GET /auth/session` of a session that owes a step: the gate, then `session_view` -----------


def test_the_session_at_the_totp_step_reads_the_factor_six_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # The gate's `state`: `via` and `step_life` (2). `session_view`: `state` again (2), then
    # `step_life` and `via` (2).
    client = at_the_totp_step(make_client, migrated, moment)
    assert owed(client) == "required"
    assert factor_reads(migrated, client, SESSION) == 6


def test_the_session_at_the_mail_step_reads_the_factor_six_times(
    make_client: ClientFactory, migrated: Engine
) -> None:
    client = at_the_mail_step(make_client, migrated)
    assert owed(client) == "required"
    assert factor_reads(migrated, client, SESSION) == 6


def test_the_session_in_enrolment_reads_the_factor_four_times_under_required_admins(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # `state`: `asks` and `must_enrol` (2), for the gate and again for `session_view`.
    client = in_enrolment_as_admin(make_client, migrated, moment)
    assert owed(client) == "enrolment_required"
    assert factor_reads(migrated, client, SESSION) == 4


def test_the_session_in_enrolment_reads_the_factor_six_times_under_email(
    make_client: ClientFactory, migrated: Engine
) -> None:
    # `state`: `asks` reads it and asks `must_enrol`, which reads it; then `must_enrol` (3),
    # for the gate and again for `session_view`.
    client = in_enrolment_under_email(make_client, migrated)
    assert owed(client) == "enrolment_required"
    assert factor_reads(migrated, client, SESSION) == 6


def test_parked_enrolment_of_the_two_factor_tests_counts_the_same(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # The fixture the two-factor tests share for this session, without a project.
    _, parked = parked_enrolment(make_client, migrated, moment)
    assert factor_reads(migrated, parked, SESSION) == 4


# --- `GET /auth/second-factor`: a full session's gate, then `view` -------------------------------


def test_the_view_of_an_enrolled_human_under_optional(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # The factor: the gate's `must_enrol` (1); `view` itself, `via`, `asks`, `must_enrol` (4).
    # The policy: the gate (1); `view` for `instance_off`, in `asks`, in `must_enrol`, for
    # `required` under `required_admins` and in `_totp_is_the_only_way_in` (5).
    human = signed_in(make_client, migrated)
    enrol(human, moment)
    assert human.get("/auth/second-factor").json()["via"] == "totp"
    assert factor_and_policy_reads(migrated, human.client, FACTOR) == (5, 6)


def test_the_view_of_a_human_whose_factor_is_the_mail(
    make_client: ClientFactory, migrated: Engine
) -> None:
    # The factor: the gate's `must_enrol` (1); `view` itself, `asks` and its `must_enrol`,
    # `via`, `must_enrol` (5). The policy: the gate (1); `view` for `instance_off`, in `asks`
    # and in `must_enrol` (3): not enrolled, so the two last conditions are not asked.
    client = at_the_mail_step(make_client, migrated)
    _, code, _ = last_mail(migrated)
    assert mail_verify(client, email_code=code).status_code == 200
    assert owed(client) is None
    shown = client.get(FACTOR).json()
    assert (shown["enrolled"], shown["via"], shown["required"]) == (False, "email", False)
    assert factor_and_policy_reads(migrated, client, FACTOR) == (6, 4)


# --- `GET /bootstrap?project=`: the gate for the request and for each of five caller parts,
# and `session_view` in the session part ----------------------------------------------------


def parts_of(client: Any) -> dict[str, int]:
    answer = client.get(BOOTSTRAP)
    assert answer.status_code == 200, answer.text
    return {name: part["status"] for name, part in answer.json().items()}


def test_a_bootstrap_of_a_second_step_session_reads_the_factor_sixteen_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # Seven evaluations of `state`, two reads each (14), and `session_view`'s own two.
    client = at_the_totp_step(make_client, migrated, moment)
    assert parts_of(client) == {
        "maintenance": 200,
        "session": 200,
        "me": 403,
        "head": 403,
        "project": 403,
        "members": 403,
    }
    assert factor_reads(migrated, client, BOOTSTRAP) == 16


def test_a_bootstrap_of_an_enrolment_session_reads_the_factor_fourteen_times(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    # Seven evaluations of `state`, two reads each.
    client = in_enrolment_as_admin(make_client, migrated, moment)
    assert parts_of(client) == {
        "maintenance": 200,
        "session": 200,
        "me": 403,
        "head": 403,
        "project": 403,
        "members": 403,
    }
    assert factor_reads(migrated, client, BOOTSTRAP) == 14


@pytest.mark.parametrize(("policy", "reads"), [("optional", 7), ("off", 0)])
def test_a_bootstrap_of_a_full_session_reads_the_factor_once_per_evaluation(
    make_client: ClientFactory, migrated: Engine, policy: str, reads: int
) -> None:
    # Seven evaluations of `state`, each in its own transaction, one read each: nothing a
    # single read per `state` call would save. None under `off`.
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", policy, None)
    assert set(parts_of(owner.client).values()) == {200}
    assert factor_reads(migrated, owner.client, BOOTSTRAP) == reads


# --- the hot path: any call of a full session ---------------------------------------------------


@pytest.mark.parametrize(
    ("policy", "reads"), [("optional", 1), ("required_admins", 1), ("email", 1), ("off", 0)]
)
def test_a_full_session_call_reads_the_factor_once_and_never_under_off(
    make_client: ClientFactory, migrated: Engine, policy: str, reads: int
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    factory.earlier_admin(migrated)  # the owner is not the instance admin
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", policy, None)
        if policy != "off":
            # Enrolled, so no policy holds the session at enrolment: the gate's one read.
            conn.execute(
                t.second_factor.insert().values(human_id=owner.id, secret=b"sealed", generation=1)
            )
    assert factor_and_policy_reads(migrated, owner.client, f"/api/v1{TASKS}") == (reads, 1)
