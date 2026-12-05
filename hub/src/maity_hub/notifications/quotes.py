"""What a notification mail quotes, compared again before it leaves (docs/api.md §18.5).

A notification mail is built as text and may wait in the outbox (an SMTP retry, mail switched
off, a budget). The mailer marks it with a short digest per event it quotes, taken from the very
data the item was derived from (`source`): the event's kind, its `redacted` flag, its payload,
and the row title an item quotes beside it (a request's title, a claim request's card title).
Before delivery the outbox reads the same data again (`changed`); when a digest no longer
matches, a redaction (or any rewrite) touched what the mail says: the row is dropped and its
items are handed back to the mailer (`give_back`), which builds a new mail from the items as
they are now (hub/context/notifications.md e16ac0fb).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, delete, func, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.chunks import chunks

# Marks on the outbox row, never headers (every name with `_`, `outbox._message`).
QUOTES_MARK = "_quotes"  # "<seq>:<digest> …" of the events the mail quotes
ITEMS_MARK = "_items"  # the keys of every item in the mail ("e:<seq>", "r:<record>")

# The events whose item quotes the title of their request row (`items._classify`).
REQUEST_EVENTS = ("request_created", "request_forwarded", "request_answered", "request_withdrawn")
# The event whose item quotes the current title of its card.
CARD_TITLED = "claim_requested"

DIGEST_HEX = 16

Source = tuple[str, bool, dict[str, Any], str | None]


def source(row: Any, title: str | None = None) -> Source:
    """What an event can put into a mail: kind, redacted, payload, and the row title its item
    quotes beside it. Kept by reference on the item; hashed only when a mail is built."""
    return (str(row.kind), bool(row.redacted), row.payload or {}, title)


def digest(found: Source) -> str:
    text = json.dumps(list(found), sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:DIGEST_HEX]


def mark(digests: dict[int, str]) -> str:
    return " ".join(f"{seq}:{value}" for seq, value in sorted(digests.items()))


def parse(value: Any) -> dict[int, str]:
    found: dict[int, str] = {}
    for part in str(value or "").split():
        seq, _, value_of = part.partition(":")
        if seq.isdigit() and value_of:
            found[int(seq)] = value_of
    return found


def state(conn: Connection, seqs: Iterable[int]) -> dict[int, str]:
    """The digest of each event as it stands now; an event that is gone has none."""
    rows: list[Any] = []
    for part in chunks(sorted(set(seqs))):
        rows += conn.execute(
            select(
                t.event.c.seq,
                t.event.c.kind,
                t.event.c.redacted,
                t.event.c.payload,
                t.event.c.subject_id,
            ).where(t.event.c.seq.in_(part))
        ).all()
    requests = _titles(
        conn, t.request, {r.subject_id for r in rows if r.kind in REQUEST_EVENTS and r.subject_id}
    )
    cards = _titles(
        conn,
        t.card,
        {str((r.payload or {}).get("task_id")) for r in rows if r.kind == CARD_TITLED},
    )
    found: dict[int, str] = {}
    for row in rows:
        title: str | None = None
        if row.kind in REQUEST_EVENTS:
            title = requests.get(row.subject_id)
        elif row.kind == CARD_TITLED:
            title = cards.get(str((row.payload or {}).get("task_id")))
        found[int(row.seq)] = digest(source(row, title))
    return found


def _titles(conn: Connection, table: Any, ids: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for part in chunks(sorted(ids)):
        for row in conn.execute(select(table.c.id, table.c.title).where(table.c.id.in_(part))):
            found[row.id] = row.title
    return found


def changed(conn: Connection, headers: dict[str, Any]) -> bool:
    """Whether an event the mail quotes was rewritten or is gone since the mail was built. A
    row without the mark (queued before it existed, or quoting no event) is not compared."""
    marked = parse(headers.get(QUOTES_MARK))
    if not marked:
        return False
    now = state(conn, marked)
    return any(now.get(seq) != value for seq, value in marked.items())


def give_back(conn: Connection, human_id: str, headers: dict[str, Any]) -> None:
    """The mail's items are no longer mailed: their sent marks go, and the human's next pass
    derives again and mails what is due at once, as a mail held over the instance budget is
    (`held_since`). Under the human's settings row, which a mailer pass holds to its end, so a
    pass and a give-back run one after the other."""
    conn.execute(
        select(t.notification_settings.c.human_id)
        .where(t.notification_settings.c.human_id == human_id)
        .with_for_update()
    )
    keys = sorted(set(str(headers.get(ITEMS_MARK) or "").split()))
    for part in chunks(keys):
        conn.execute(
            delete(t.mail_item_sent).where(
                t.mail_item_sent.c.human_id == human_id, t.mail_item_sent.c.item.in_(part)
            )
        )
    state_row = t.notification_mail_state
    conn.execute(
        update(state_row)
        .where(state_row.c.human_id == human_id)
        .values(
            held_since=func.coalesce(state_row.c.held_since, clock.now()),
            waiting=True,
            stamp=None,
        )
    )
