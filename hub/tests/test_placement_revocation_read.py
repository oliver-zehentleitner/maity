"""docs/api.md §15.5 and §15.6: the revocation of the credential a placement names is read
once (`placements.revocation_of`), by the clone's removal (`placements.owner_only_revocation`)
and by the check of every start (`routes/placements._check_rejoin`). The refusals of a start
as literals, the two readers side by side for every state, and what each read sends."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import update

from maity_hub import clock
from maity_hub import placements as pl
from maity_hub import tables as t
from maity_hub.routes import placements as routes
from tests import flow
from tests.conftest import ClientFactory
from tests.statements import count_statements
from tests.test_placement_workspace import PATH, setup, with_credential, workspace
from tests.test_placements import REVOCATIONS, Setup, get, placed

__all__ = ["setup"]  # the fixture of test_placement_workspace

OWNER_ONLY = {
    "error": {
        "code": "forbidden",
        "message": "only the agent's owner starts it again after this revocation",
        "details": {"reason": "owner_only"},
    }
}
NOT_REVOKED = {
    "error": {
        "code": "invalid",
        "message": "the request does not validate",
        "details": {"fields": {"rejoin": "credential_not_revoked"}},
    }
}

# The credential a placement names: none, one not revoked, or one revoked as `REVOCATIONS`
# says (reason, by whom). The last value: only the profile's owner undoes it.
STATES: list[tuple[str, str | None, str | None, bool]] = [
    ("none", None, None, False),
    ("live", None, None, False),
    *(("revoked", reason, by, not anyone) for reason, by, anyone in REVOCATIONS),
]
STATE_IDS = [f"{kind}-{reason}-{by}" for kind, reason, by, _ in STATES]


def _in_state(
    s: Setup, make_client: ClientFactory, kind: str, reason: str | None, by: str | None
) -> dict[str, Any]:
    """A running placement whose credential is in the state named, its agent's profile owned
    by someone else: the setup's owner is the runner's owner, not the profile's."""
    someone = flow.human(make_client, s.engine, "someone")
    if kind == "none":
        body = placed(s)
        assert body["credential_id"] is None
    else:
        body, credential_id = with_credential(s, make_client)
    who = {"owner": s.owner.id, "runner_owner": s.owner.id, "someone": someone.id}
    with s.engine.begin() as conn:
        if kind == "revoked":
            # As `auth.revocation.revoke` stores it, without the stop a revocation brings.
            conn.execute(
                update(t.credential)
                .where(t.credential.c.id == credential_id)
                .values(revoked_at=clock.now(), revoked_by=who.get(by or ""), revoked_reason=reason)
            )
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == s.agent.id)
            .values(owner_id=someone.id)
        )
    return body


def _stop(s: Setup, placement_id: str) -> None:
    stopped = s.owner.patch(f"{PATH}/{placement_id}", {"desired": "stopped"})
    assert stopped.status_code == 200, stopped.text


@pytest.mark.parametrize("how", ["asked", "restart", "patch"])
def test_a_start_only_the_owner_makes_is_refused_with_one_error(
    setup: Setup, make_client: ClientFactory, how: str
) -> None:
    # §15.6: `forbidden` with `details.reason: "owner_only"`, the whole error the same on a
    # `restart` with `rejoin: true`, a `restart` with `{}` and a `PATCH desired: running`.
    body = _in_state(setup, make_client, "revoked", "revoked", "owner")
    _stop(setup, body["id"])
    path = f"{PATH}/{body['id']}"
    if how == "patch":
        refused = setup.owner.patch(path, {"desired": "running"})
    else:
        refused = setup.owner.post(f"{path}/restart", {"rejoin": True} if how == "asked" else {})
    assert (refused.status_code, refused.json()) == (403, OWNER_ONLY)
    after = get(setup, body["id"])
    assert (after["desired"], after["generation"]) == ("stopped", body["generation"])


@pytest.mark.parametrize("kind", ["none", "live"])
def test_a_rejoin_asked_for_without_a_revocation_is_refused_with_one_error(
    setup: Setup, make_client: ClientFactory, kind: str
) -> None:
    # §15.6: `rejoin: true` is `invalid` (`details.fields.rejoin: "credential_not_revoked"`)
    # where the placement names no credential and where it names one that is not revoked.
    # Only a `restart` asks; a `restart` with `{}` and a `PATCH desired: running` start it.
    body = _in_state(setup, make_client, kind, None, None)
    _stop(setup, body["id"])
    path = f"{PATH}/{body['id']}"
    refused = setup.owner.post(f"{path}/restart", {"rejoin": True})
    assert (refused.status_code, refused.json()) == (400, NOT_REVOKED)
    after = get(setup, body["id"])
    assert (after["desired"], after["generation"]) == ("stopped", body["generation"])
    assert setup.owner.patch(path, {"desired": "running"}).status_code == 200
    assert setup.owner.post(f"{path}/restart", {}).status_code == 200


@pytest.mark.parametrize(("kind", "reason", "by", "owner_only"), STATES, ids=STATE_IDS)
def test_the_removal_and_every_start_decide_alike_on_the_same_placement(
    setup: Setup,
    make_client: ClientFactory,
    kind: str,
    reason: str | None,
    by: str | None,
    owner_only: bool,
) -> None:
    # One placement, one caller who is not the profile's owner: what the removal's read says
    # (`owner_only_revocation`), what the removal then does (it stops the placement so the
    # rejoin waits), and what each start answers are the same decision in every state.
    body = _in_state(setup, make_client, kind, reason, by)
    with setup.engine.connect() as conn:
        stored = pl.row(conn, body["id"])
        revoked = pl.revocation_of(conn, stored)
        waits = pl.owner_only_revocation(conn, stored)
    assert (revoked is not None) == (kind == "revoked")
    if revoked is not None:
        assert (revoked.revoked_reason, revoked.revoked_at is not None) == (reason, True)
    assert waits is owner_only
    answer = workspace(setup, body["id"], state="removed", removes_at=None)
    assert answer.status_code == 200, answer.text
    after = get(setup, body["id"])
    assert (after["rejoin"], after["desired"]) == (True, "stopped" if waits else "running")
    path = f"{PATH}/{body['id']}"
    starts = [
        setup.owner.post(f"{path}/restart", {}),
        setup.owner.patch(path, {"desired": "running"}),
    ]
    for started in starts:
        if waits:
            assert (started.status_code, started.json()) == (403, OWNER_ONLY)
        else:
            assert started.status_code == 200, started.text
    # Asked for, the same decision; with no credential there is still none to replace (the
    # removal revoked the one that was not revoked yet).
    asked = setup.owner.post(f"{path}/restart", {"rejoin": True})
    if kind == "none":
        assert (asked.status_code, asked.json()) == (400, NOT_REVOKED)
    elif waits:
        assert (asked.status_code, asked.json()) == (403, OWNER_ONLY)
    else:
        assert asked.status_code == 200, asked.text
    assert get(setup, body["id"])["desired"] == ("stopped" if waits else "running")


@pytest.mark.parametrize(("kind", "reason", "by", "owner_only"), STATES, ids=STATE_IDS)
def test_the_profiles_owner_starts_it_in_every_state(
    setup: Setup,
    make_client: ClientFactory,
    kind: str,
    reason: str | None,
    by: str | None,
    owner_only: bool,
) -> None:
    # The same states with the caller the profile's owner: the removal decides as before
    # (it knows no caller), and every start is let through.
    body = _in_state(setup, make_client, kind, reason, by)
    with setup.engine.begin() as conn:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id == setup.agent.id)
            .values(owner_id=setup.owner.id)
        )
    workspace(setup, body["id"], state="removed", removes_at=None)
    assert get(setup, body["id"])["desired"] == ("stopped" if owner_only else "running")
    path = f"{PATH}/{body['id']}"
    assert setup.owner.patch(path, {"desired": "running"}).status_code == 200
    assert setup.owner.post(f"{path}/restart", {}).status_code == 200
    asked = setup.owner.post(f"{path}/restart", {"rejoin": True})
    if kind == "none":  # still no credential to replace
        assert (asked.status_code, asked.json()) == (400, NOT_REVOKED)
    else:
        assert asked.status_code == 200, asked.text


@pytest.mark.parametrize(
    ("kind", "removal", "start"), [("none", 0, 0), ("live", 1, 1), ("revoked", 2, 1)]
)
def test_the_reads_send_what_they_sent_before_they_were_one(
    setup: Setup, make_client: ClientFactory, kind: str, removal: int, start: int
) -> None:
    # Counted with `tests/statements.py` on an open connection: the removal's read is the
    # credential and, once it is revoked, the runner's owner; the start's check is the
    # credential alone, the route hands it the runner it read already.
    body = _in_state(setup, make_client, kind, "revoked", "owner")
    with setup.engine.connect() as conn:
        stored = pl.row(conn, body["id"])
        runner = routes._runner(conn, stored.runner_id)
        sent = (
            count_statements(setup.engine, lambda: pl.owner_only_revocation(conn, stored)),
            count_statements(
                setup.engine,
                lambda: routes._check_rejoin(conn, stored, runner, True, asked=False),
            ),
        )
    assert sent == (removal, start)
