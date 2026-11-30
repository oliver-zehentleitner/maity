"""`events.mark_delivered` writes a page's first deliveries in one INSERT; when another read
delivered one of them between its look-up and that INSERT, the key refuses the whole statement
and each is written on its own, so the rest are delivered and the earlier time stands
(docs/api.md §9)."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import Engine, insert, select

from maity_hub import clock, events
from maity_hub import tables as t
from tests import flow
from tests.conftest import ClientFactory

CHATS = "/projects/maintainer/maity/conversations"


def test_a_seq_delivered_meanwhile_leaves_the_rest_delivered_one_by_one(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    agent = flow.agent(make_client, owner)
    seqs = []
    for i in range(3):
        sent = owner.post(f"{CHATS}/{agent.id}/messages", {"body": f"message {i}"})
        assert sent.status_code == 201, sent.text
        seqs.append(sent.json()["seq"])
    raced = seqs[1]
    earlier = clock.now() - timedelta(minutes=5)

    with migrated.begin() as conn:
        rows = conn.execute(select(t.event).where(t.event.c.seq.in_(seqs))).all()
        assert {r.payload["to"] for r in rows} == {agent.id}

        def raced_now() -> datetime:
            # Between the look-up of known deliveries and the INSERT: another read delivers one.
            clock.reset()
            conn.execute(insert(t.message_delivery).values(seq=raced, delivered_at=earlier))
            return clock.now()

        clock.set_source(raced_now)
        try:
            events.mark_delivered(conn, list(rows), agent.id)
        finally:
            clock.reset()

    with migrated.connect() as conn:
        delivered = dict(
            conn.execute(select(t.message_delivery.c.seq, t.message_delivery.c.delivered_at)).all()
        )
    assert set(delivered) == set(seqs)
    assert delivered[raced] == earlier  # the first time stands
    assert all(delivered[s] > earlier for s in seqs if s != raced)
