"""The bell's open inbox records (docs/api.md §18.1, §18.2, §18.3, §18.7): a
`registration_pending` or `mail_disabled` item is listed and counted while its matter is
open, however old, no read mark closes it, and it reads as read once the matter closed."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.notifications import items, records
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


# --- the address state decides (§18.7) --------------------------------------------------


def _status(engine: Engine, human_id: str, status: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == human_id)
            .values(
                address_status=status,
                address=None if status == "none" else "me@example.org",
                hard_failures=0,
            )
        )


@pytest.mark.parametrize("days", [31, 100])
def test_a_disabled_address_stays_listed_and_counted_however_old(
    me: flow.Human, migrated: Engine, days: int
) -> None:
    """Past the 30 days of the other items, and past the 90 days the hub keeps a closed
    record (§18.2, "however old")."""
    _address(migrated, me.id, "disabled")
    n = _record(migrated, me.id, "mail_disabled", days, address="me@example.org")
    bell = _bell(me)
    assert [i["read"] for i in _item(bell, n)] == [False]
    assert bell["counts"]["inbox"] == 1


@pytest.mark.parametrize("status", ["verified", "none"])
def test_an_address_set_again_or_removed_closes_the_item_at_once(
    me: flow.Human, migrated: Engine, status: str
) -> None:
    """Set again and verified, or removed: read on its own and no longer counted, while
    the record is days old (§18.1, §18.7)."""
    _address(migrated, me.id, "disabled")
    n = _record(migrated, me.id, "mail_disabled", 5, address="me@example.org")
    assert _bell(me)["counts"]["inbox"] == 1
    _status(migrated, me.id, status)
    bell = _bell(me)
    assert [i["read"] for i in _item(bell, n)] == [True]
    assert bell["counts"]["inbox"] == 0


def test_an_address_disabled_twice_counts_once(me: flow.Human, migrated: Engine) -> None:
    """One item while the address is disabled (§18.2): the newest record; the earlier
    disablement's reads as read."""
    _address(migrated, me.id, "disabled")
    earlier = _record(migrated, me.id, "mail_disabled", 20, address="me@example.org")
    newest = _record(migrated, me.id, "mail_disabled", 2, address="me@example.org")
    bell = _bell(me)
    assert [i["read"] for i in _item(bell, newest)] == [False]
    assert [i["read"] for i in _item(bell, earlier)] == [True]
    assert bell["counts"]["inbox"] == 1


def test_the_bell_and_the_sweep_read_one_rule(me: flow.Human, migrated: Engine) -> None:
    """The bell's open inbox items are the records `records.open_records` keeps from the
    sweep, for one set of records of every open-matter type."""
    _address(migrated, me.id, "disabled")
    waiting, decided = _registration(migrated, "pending"), _registration(migrated, "active")
    # Written oldest first, as the hub writes them: the numbers grow with `at`.
    _record(migrated, me.id, "mail_disabled", 100, address="me@example.org")
    open_registration = _record(
        migrated, me.id, "registration_pending", 40, human=waiting, handle="w"
    )
    _record(migrated, me.id, "agents_not_listening", 10, instances=1, holding=0)
    _record(migrated, me.id, "registration_pending", 5, human=decided, handle="d")
    _record(migrated, me.id, "agents_not_listening", 5, instances=0, holding=0)
    newest_disabled = _record(migrated, me.id, "mail_disabled", 2, address="me@example.org")
    expected = {open_registration, newest_disabled}
    with migrated.connect() as conn:
        where = items.scope(conn, me.id, "https://hub.example")
        bell = {
            i.record
            for i in items.count_items(conn, where)
            if i.open and i.record_type in records.INBOX
        }
        rows = conn.execute(
            select(t.account_record).where(
                t.account_record.c.human_id == me.id,
                t.account_record.c.type.in_(records.INBOX),
            )
        ).all()
        assert bell == records.open_records(conn, rows) == expected
