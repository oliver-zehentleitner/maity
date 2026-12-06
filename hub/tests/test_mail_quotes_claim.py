"""A waiting notification mail of an outsider's claim request is rebuilt when its card's title
changed before it leaves (docs/api.md §18.5, hub/context/notifications.md e16ac0fb). Apart
from `test_mail_quotes` for the claim's fixtures (a hub with public pages, an outsider's
agent from the real join)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select, update

from maity_hub import clock, events
from maity_hub import tables as t
from tests import flow
from tests.test_claim_requests import _card, _requested
from tests.test_claim_requests import agent as agent  # noqa: F401  (the claim's fixtures)
from tests.test_claim_requests import make_client as make_client  # noqa: F401
from tests.test_claim_requests import on as on  # noqa: F401
from tests.test_claim_requests import outsider as outsider  # noqa: F401
from tests.test_claim_requests import owner as owner  # noqa: F401
from tests.test_mail_quotes import _deliver
from tests.test_notification_address import S
from tests.test_notification_mail import at as at  # noqa: F401  (the clock fixture)
from tests.test_notification_mail import notifications, run


def test_a_claim_notice_whose_card_title_changed_while_its_mail_waits_is_rebuilt(
    at: Any, agent: flow.Agent, owner: flow.Human, outsider: flow.Human, migrated: Engine
) -> None:
    """The outside owner's notice of a declined claim is a personal request; its item comes
    from an account record and shows the card's current title while its recipient reads the
    card (`claim_requests.shown_notice`)."""
    from maity_hub.jourfixe import redaction

    card_id = _card(owner, "Private hub work")
    assert (
        outsider.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}}).status_code == 200
    )
    _verify(migrated, outsider.id, "outsider@example.org")
    at(minutes=1)
    request = _requested(agent, card_id)
    declined = owner.post(
        f"/projects/maintainer/maity/tasks/{card_id}/claim/decline",
        {"request_id": request["id"], "reason": "not_a_fit"},
    )
    assert declined.status_code == 200, declined.text
    at(minutes=4)
    run(migrated)
    [mail] = [m for m in notifications(migrated) if m.recipient == "outsider@example.org"]
    assert "Private hub work" in mail.subject
    with events.transaction(migrated) as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
        mark = redaction.mark("taken back", owner.id)
        redaction._redact_card(conn, row, ("Private hub work", None, "", ""), mark, None)
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=7)
    run(migrated)
    [rebuilt] = [m for m in notifications(migrated) if m.recipient == "outsider@example.org"]
    assert "Private hub work" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.subject


def _verify(engine: Engine, human_id: str, address: str = "owner@example.org") -> None:
    """The human's address verified now, as its link would (these fixtures make no mail)."""
    with engine.begin() as conn:
        conn.execute(
            update(t.notification_settings)
            .where(t.notification_settings.c.human_id == human_id)
            .values(
                address=address,
                address_normalized=address,
                address_status="verified",
                address_ever_verified=True,
                verified_at=clock.now(),
            )
        )


def test_a_card_title_changed_under_a_claim_request_rebuilds_the_mail(
    at: Any, agent: flow.Agent, owner: flow.Human, migrated: Engine
) -> None:
    """A `claim_requested` item quotes its card's current title, which a jour fixe proposal's
    redaction replaces on the card itself; the event stays as it was. `at` comes first: the
    clock is set before the fixtures write their events, which no later event may precede."""
    from maity_hub.jourfixe import redaction

    card_id = _card(owner, "Private hub work")
    at(minutes=0)
    assert owner.patch(S, {"email": {"kinds": {"inbox": {"mode": "immediate"}}}}).status_code == 200
    _verify(migrated, owner.id)
    at(minutes=1)
    _requested(agent, card_id)
    at(minutes=4)
    run(migrated)
    [mail] = notifications(migrated)
    assert "Private hub work" in mail.subject
    with events.transaction(migrated) as conn:
        row = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
        mark = redaction.mark("taken back", owner.id)
        redaction._redact_card(conn, row, ("Private hub work", None, "", ""), mark, None)
        claimed = conn.execute(select(t.event).where(t.event.c.kind == "claim_requested")).one()
    assert claimed.redacted is False
    after, record = _deliver(migrated, mail.id)
    assert after.status == "dropped" and record.commands == []
    at(minutes=7)
    run(migrated)
    [rebuilt] = notifications(migrated)
    assert "Private hub work" not in rebuilt.subject + rebuilt.body
    assert redaction.REDACTED_TITLE in rebuilt.subject
