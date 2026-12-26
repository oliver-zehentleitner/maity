"""A dashboard call's authentication sends one standalone SELECT each for the session (with
its human) and for the instance settings (tsk-6srccd2r1h62). The presence UPDATEs before it
also read `human_session` in a scalar subquery (auth/caller.py `owner`); those embedded reads
are not counted here. It runs before every route of a signed-in human, so each
statement it repeats is paid on every call."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import clock, instance_settings
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import listening, outer_table

# A route whose own work reads neither the sessions nor the settings, and the human table
# once: the project's owner by handle (namespace.resolve). Every other read counted is the
# authentication's. Standalone SELECTs are counted by the first table of their own FROM, outside
# any parentheses, so the session read, which joins its human and carries subqueries in its
# select list (the unconfirmed flag's EXISTS), counts as `human_session`; a subquery inside an
# UPDATE is not counted.
TASKS = "/projects/maintainer/maity/tasks"
NOTIFICATIONS = "/me/notifications"  # one of the calls a moved session keeps (§2.8.5)


def _reads(engine: Engine, call: Any) -> Counter[str]:
    """The SELECTs `call` sends, by the first table of their own FROM."""
    seen: Counter[str] = Counter()

    def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        table = outer_table(statement)
        if table is not None:
            seen[table] += 1

    with listening(engine, count):
        response = call()
    assert response.status_code == 200, response.text
    return seen


@pytest.mark.parametrize("policy", ["optional", "off"])
def test_a_cookie_call_reads_session_human_and_settings_once(
    make_client: ClientFactory, migrated: Engine, policy: str
) -> None:
    # `optional` (the default) asks whether the human must enrol; `off` asks nothing.
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", policy, None)
    reads = _reads(migrated, lambda: owner.get(TASKS))
    assert (reads["human_session"], reads["human"], reads["instance_setting"]) == (1, 1, 1), reads


@pytest.mark.parametrize(
    ("statement", "table"),
    [
        ("SELECT a.x FROM human_session JOIN human ON 1", "human_session"),
        (
            "SELECT a.x, EXISTS (SELECT y FROM unconfirmed_account WHERE z) AS f\n"
            "FROM human_session JOIN human ON 1",
            "human_session",
        ),
        ("SELECT (SELECT max(y) FROM a) FROM (SELECT 1 FROM b) AS c", None),
        ("UPDATE human_session SET x = (SELECT y FROM human)", None),
    ],
)
def test_a_read_counts_by_the_table_of_its_own_from(statement: str, table: str | None) -> None:
    assert outer_table(statement) == table


def test_a_confirmation_committed_just_before_the_call_counts(
    make_client: ClientFactory, migrated: Engine
) -> None:
    # #1540 review: the gate decides on the session as it stands once the call's own writes
    # locked it, as its own read did before the reads were shared. A device-code sign-in of
    # a project owner without a factor, under `required_admins`, is moved into enrolment;
    # confirmed ("This was me") it is in good standing and keeps its notifications (§2.8.5).
    if migrated.dialect.name == "sqlite":
        pytest.skip("a commit between two statements of a call needs a second writer")
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    session = t.human_session.c
    with migrated.begin() as conn:
        instance_settings.put(conn, "sign_in.second_factor", "required_admins", None)
        conn.execute(
            update(t.human_session)
            .where(session.human_id == owner.id)
            .values(method="device_code", confirmed_at=None, confirmed_by=None)
        )
    refused = owner.get(NOTIFICATIONS)
    assert refused.status_code == 403, refused.text  # unconfirmed: no standing
    # Presence due again: within `SEEN_EVERY` the call writes, locks and reads nothing more,
    # and the session read it starts with is the one it decides on. Due, it writes presence,
    # takes the session's lock and reads the session again under it: the case at stake here.
    with migrated.begin() as conn:
        conn.execute(
            update(t.human_session)
            .where(session.human_id == owner.id)
            .values(last_seen_at=clock.now() - timedelta(minutes=2))
        )
    fired: list[str] = []

    def confirm(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        # Another session confirms this one just before the call's first session write.
        if fired or not statement.lstrip().startswith("UPDATE human_session"):
            return
        fired.append(statement)
        with migrated.begin() as other:
            other.execute(
                update(t.human_session)
                .where(session.human_id == owner.id)
                .values(confirmed_at=clock.now(), confirmed_by="ses-other")
            )

    with listening(migrated, confirm):
        answered = owner.get(NOTIFICATIONS)
    assert fired, "the call wrote no session"
    assert answered.status_code == 200, answered.text
