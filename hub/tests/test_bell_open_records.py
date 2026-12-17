"""The bell's open inbox records (docs/api.md §18.1, §18.2, §18.3, §18.7): a
`registration_pending` or `mail_disabled` item is listed and counted while its matter is
open, however old, no read mark closes it, and it reads as read once the matter closed."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.notifications import records
from tests import factory, flow
from tests.conftest import ClientFactory

BELL = "/me/notifications"


@pytest.fixture
def me(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    return flow.human(make_client, migrated)


def _record(engine: Engine, human_id: str, kind: str, days: float, **data: Any) -> int:
    """A record of `kind`, its `at` set `days` back."""
    with engine.begin() as conn:
        n = records.write(conn, human_id, kind, data)
        conn.execute(
            update(t.account_record)
            .where(t.account_record.c.n == n)
            .values(at=clock.now() - timedelta(days=days))
        )
    return n


def _address(engine: Engine, human_id: str, status: str) -> None:
    """The human's notification settings with an address in `status`."""
    with engine.begin() as conn:
        conn.execute(
            insert(t.notification_settings).values(
                human_id=human_id,
                preferences={},
                address=None if status == "none" else "me@example.org",
                address_status=status,
                epoch=0,
                hard_failures=3 if status == "disabled" else 0,
                updated_at=clock.now(),
            )
        )


def _registration(engine: Engine, status: str) -> str:
    """A registering human whose registration is in `status`."""
    human_id = factory.human(engine, f"reg{status}")
    with engine.begin() as conn:
        conn.execute(
            insert(t.account_registration).values(
                human_id=human_id,
                created_at=clock.now(),
                expires_at=clock.now() + timedelta(days=30),
                status=status,
            )
        )
    return human_id


def _bell(human: flow.Human) -> dict[str, Any]:
    got: dict[str, Any] = human.get(BELL, params={"limit": 50}).json()
    return got


def _item(bell: dict[str, Any], n: int) -> list[dict[str, Any]]:
    return [i for i in bell["items"] if i.get("record") == f"acr-{n}"]


def test_a_disabled_address_is_one_open_item_no_read_mark_closes(
    me: flow.Human, migrated: Engine
) -> None:
    _address(migrated, me.id, "disabled")
    n = _record(migrated, me.id, "mail_disabled", 5, address="me@example.org")
    bell = _bell(me)
    [item] = _item(bell, n)
    assert item["title"] == "Mail to me@example.org disabled after 3 failures"
    assert (item["kind"], item["read"], item["target"]) == (
        "inbox",
        False,
        {"type": "settings", "id": "notifications"},
    )
    assert bell["counts"]["inbox"] == 1 and bell["by_project"] == {}
    for body in ({"ids": [item["id"]]}, {"up_to": bell["next_after"]}):
        assert me.post(f"{BELL}/read", body).json()["counts"]["inbox"] == 1, body
        assert [i["read"] for i in _item(_bell(me), n)] == [False], body


def test_a_registration_still_waiting_after_thirty_days_is_listed_and_counted(
    me: flow.Human, migrated: Engine
) -> None:
    waiting = _registration(migrated, "pending")
    n = _record(migrated, me.id, "registration_pending", 31, human=waiting, handle="regpending")
    bell = _bell(me)
    [item] = _item(bell, n)
    assert (item["read"], item["target"]) == (False, {"type": "registration", "id": waiting})
    assert bell["counts"]["inbox"] == 1


def test_a_decided_registration_is_read_and_not_counted_and_goes_after_thirty_days(
    me: flow.Human, migrated: Engine
) -> None:
    decided = _registration(migrated, "active")
    recent = _record(migrated, me.id, "registration_pending", 5, human=decided, handle="r")
    old = _record(migrated, me.id, "registration_pending", 31, human=decided, handle="r")
    bell = _bell(me)
    assert [i["read"] for i in _item(bell, recent)] == [True]
    assert _item(bell, old) == []
    assert bell["counts"]["inbox"] == 0
