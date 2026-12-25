"""Device codes and an account that waits for approval (docs/api.md §2.7.5, §2.6.2, tsk-darqt21f0fpc
point 2, the owner's decision A on req-9jxp7eqnyktq): a pending account's session may neither create
nor approve a device code (`account_pending`), because the account is not approved yet; an approved
account signed in by the link by mail, whose session is not in good standing, still creates and
approves one. The reason is the account's status, not good standing."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests import flow
from tests.conftest import ClientFactory
from tests.test_device_codes import redeem
from tests.test_pending_mail_ways_in import active, ask_link, wait
from tests.test_pending_mail_ways_in import redeem as redeem_link
from tests.test_registration_accounts import pending_account

DC = "/api/v1/auth/device-codes"


def post(client: TestClient, path: str, body: Any = None) -> Any:
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf})


def created(client: TestClient) -> dict[str, Any]:
    answer = post(client, DC)
    assert answer.status_code == 201, answer.text
    return dict(answer.json())


def redeemed(make_client: ClientFactory, code: str) -> tuple[TestClient, int]:
    new = make_client(peer="198.51.100.24")
    answer = redeem(new, code)
    assert answer.status_code == 200, answer.text
    return new, int(answer.json()["match_number"])


# --- a pending account -----------------------------------------------------------------


def test_a_pending_session_neither_creates_nor_approves_a_device_code(
    make_client: ClientFactory, migrated: Engine
) -> None:
    flow.human(make_client, migrated)  # the first human: the instance admin
    """Creating is pinned already by `test_pending_good_standing.py` ("create a device code");
    the approval is pinned here."""
    _, person = pending_account(make_client, migrated)
    refused = person.post("/auth/device-codes")
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        403,
        "forbidden",
    ), refused.text
    assert refused.json()["error"]["details"] == {"reason": "account_pending"}
    for call in (
        person.post("/auth/device-codes/dvc-0000/approve", {"number": 47}),
        person.get("/auth/device-codes/dvc-0000"),
        person.post("/auth/device-codes/dvc-0000/deny"),
        person.delete("/auth/device-codes/dvc-0000"),
    ):
        assert (call.status_code, call.json()["error"]["code"]) == (
            403,
            "forbidden",
        ), call.text
        assert call.json()["error"]["details"] == {"reason": "account_pending"}


# --- an approved account signed in by mail link ----------------------------------------


@pytest.mark.parametrize("how", ["link", "code"])
def test_an_approved_account_signed_in_by_mail_still_creates_and_approves_a_device_code(
    make_client: ClientFactory, migrated: Engine, how: str
) -> None:
    client, _ = active(make_client, migrated)
    assert ask_link(client).status_code == 202
    redeem_link(client, migrated, how)
    listed = client.get("/api/v1/auth/sessions").json()["items"]
    assert [(s["method"], s["good_standing"]) for s in listed] == [
        ("email_link" if how == "link" else "email_code", False)
    ]
    assert client.get("/api/v1/me").json()["member"]["account_status"] == "active"

    code = created(client)
    new, number = redeemed(make_client, code["code"])
    approved = post(client, f"{DC}/{code['id']}/approve", {"number": number})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    approver = client.get("/api/v1/me").json()["member"]["id"]
    done = new.post("/api/v1/auth/device-login/complete")
    assert done.status_code == 200, done.text
    # A completion that still owes the second step answers 200 too (§2.8.2), but without a
    # member: the body names the approving account, and the new device reads that account.
    assert set(done.json()) == {"member", "next"}
    assert done.json()["member"]["id"] == approver
    signed_in = new.get("/api/v1/me")
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["member"]["id"] == approver


def test_the_same_session_loses_device_codes_while_the_account_waits(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The account's status decides, not how the session was made: a mail-link session that
    creates codes is refused them once the account waits for approval."""
    client, human = active(make_client, migrated)
    assert ask_link(client).status_code == 202
    redeem_link(client, migrated, "link")
    created(client)
    wait(migrated, human)
    refused = post(client, DC)
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        403,
        "forbidden",
    ), refused.text
    assert refused.json()["error"]["details"] == {"reason": "account_pending"}
