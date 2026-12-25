"""What a notification mail quotes, compared again before it leaves (docs/api.md §18.5).

A notification mail is built as text and may wait in the outbox (an SMTP retry, mail switched
off, a budget). The mailer marks it with a short digest per item it quotes, taken from the very
data the item was derived from: for an event (`source`) its kind, its `redacted` flag, its
payload, and the row title an item quotes beside it (a request's title, a claim request's card
title); for a personal request's record (`record_source`) the request's title as its item shows
it, a claim request's notice with the card's title and its visibility. A mark not in its form
counts as changed.
Before delivery the outbox reads the same data again (`changed`); when a digest no longer
matches, a redaction (or any rewrite) touched what the mail says: the row is dropped and its
items are handed back to the mailer (`give_back`), which builds a new mail from the items as
they are now (hub/context/notifications.md e16ac0fb).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, delete, func, select, update

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.notifications import records

# Marks on the outbox row, never headers (every name with `_`, `outbox._message`).
QUOTES_MARK = "_quotes"  # "<item key>=<digest> …" of the items the mail quotes
ITEMS_MARK = "_items"  # the keys of every item in the mail ("e:<seq>", "r:<record>")

# The events whose item quotes the title of their request row (`items._classify`).
REQUEST_EVENTS = ("request_created", "request_forwarded", "request_answered", "request_withdrawn")
# The event whose item quotes the current title of its card.
CARD_TITLED = "claim_requested"
# The account record whose item quotes its personal request's title as its reader sees it.
PERSONAL_REQUEST = "personal_request_created"

DIGEST_HEX = 16
_KEY = re.compile(r"[er]:[0-9]{1,19}")
_DIGEST = re.compile(f"[0-9a-f]{{{DIGEST_HEX}}}")

Source = tuple[Any, ...]


def source(row: Any, title: str | None = None) -> Source:
    """What an event can put into a mail: kind, redacted, payload, and the row title its item
    quotes beside it. Kept by reference on the item; hashed only when a mail is built."""
    return (str(row.kind), bool(row.redacted), row.payload or {}, title)


def record_source(row: Any, request: Any, title: Any) -> Source:
    """What a personal request's record puts into a mail: the request and its title as shown
    (`request_title`), a claim request's notice with the card's title and its visibility."""
    return (str(row.type), str(request.id), title)


def request_title(conn: Connection, request: Any) -> Any:
    """A personal request's title as its item shows it: a claim request's notice only what its
    recipient reads now (§6.5), every other request its own title."""
    if request.claim_notice is not None:
        from maity_hub import claim_requests  # it reaches the notifications through the bell

        return claim_requests.shown_notice(conn, request)["title"]
    return request.title


def digest(found: Source) -> str:
    text = json.dumps(list(found), sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:DIGEST_HEX]


def mark(digests: dict[str, str]) -> str:
    return " ".join(f"{key}={value}" for key, value in sorted(digests.items()))


def parse(value: Any) -> dict[str, str] | None:
    """The mark's digests by item key; None for a mark that is not in this form, which the
    outbox reads as changed (fails closed)."""
    if not isinstance(value, str):
        return None  # the mailer writes a string, empty when the mail quotes nothing
    if value and not value.strip():
        return None  # blanks are no empty mark: the mailer writes "" for one
    found: dict[str, str] = {}
    for part in value.split():
        key, sep, value_of = part.partition("=")
        if not sep or not _KEY.fullmatch(key) or not _DIGEST.fullmatch(value_of):
            return None
        found[key] = value_of
    return found


def state(conn: Connection, keys: Iterable[str]) -> dict[str, str]:
    """The digest of each item as its rows stand now; an item whose rows are gone has none."""
    wanted = set(keys)
    seqs = sorted(int(k[2:]) for k in wanted if k.startswith("e:"))
    numbers = sorted(int(k[2:]) for k in wanted if k.startswith("r:"))
    found: dict[str, str] = {}
    rows: list[Any] = []
    for part in chunks(seqs):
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
    for row in rows:
        title: str | None = None
        if row.kind in REQUEST_EVENTS:
            title = requests.get(row.subject_id)
        elif row.kind == CARD_TITLED:
            title = cards.get(str((row.payload or {}).get("task_id")))
        found[f"e:{row.seq}"] = digest(source(row, title))
    marks: list[Any] = []
    for part in chunks(numbers):
        marks += conn.execute(
            select(t.account_record.c.n, t.account_record.c.type, t.account_record.c.data).where(
                t.account_record.c.n.in_(part), t.account_record.c.type == PERSONAL_REQUEST
            )
        ).all()
    asked = {str((m.data or {}).get("request_id")) for m in marks}
    by_id: dict[str, Any] = {}
    for ids in chunks(sorted(asked)):
        by_id.update(
            {r.id: r for r in conn.execute(select(t.request).where(t.request.c.id.in_(ids)))}
        )
    for m in marks:
        request = by_id.get(str((m.data or {}).get("request_id")))
        if request is not None:
            found[f"r:{m.n}"] = digest(record_source(m, request, request_title(conn, request)))
    return found


def _titles(conn: Connection, table: Any, ids: set[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for part in chunks(sorted(ids)):
        for row in conn.execute(select(table.c.id, table.c.title).where(table.c.id.in_(part))):
            found[row.id] = row.title
    return found


def changed(conn: Connection, headers: dict[str, Any]) -> bool:
    """Whether an item the mail quotes was rewritten or its rows are gone since the mail was
    built; a mark not in its form counts as changed. An empty mark quotes nothing to compare."""
    marked = parse(headers.get(QUOTES_MARK))
    if marked is None:
        return True
    if not marked:
        return False
    now = state(conn, marked)
    return any(now.get(key) != value for key, value in marked.items())


def legacy(row: Any) -> bool:
    """A notification mail queued by the release before the marks: it is not sent as built,
    since it may have waited any time (mail off, incomplete settings) and nothing tells what it
    quotes now (context/notifications.md e16ac0fb)."""
    return (
        row.kind == "notification"
        and row.human_id is not None
        and QUOTES_MARK not in (row.headers or {})
    )


# The record items a pass mails on their own, never in the notification mail; one marked in the
# same moment as a legacy mail was not its item (`mailer.AT_ONCE` and the sign-in alert, which
# goes on its own while `security` is immediate). Held equal to the mailer's by a test.
MAILED_ON_THEIR_OWN = (
    "second_factor_changed",
    "second_factor_failed",
    "password_reset",
    "password_changed",
    "identity_linked",
    "identity_unlinked",
    records.SIGN_IN,
)
# The release before marked a mail's items right after it queued the row, in the same
# transaction (`mailer._send`), and builds one notification mail per human and pass, a pass a
# minute: what that human had marked from the row's `created_at` to this much after it were
# that mail's items.
LEGACY_WINDOW = timedelta(seconds=5)


def legacy_items(conn: Connection, row: Any) -> list[str]:
    """The keys a legacy mail's build marked as mailed, found by its own sent marks: every event
    item marked within `LEGACY_WINDOW` of the row, and every record item but those a pass mails
    on their own (left marked: a second security mail is worse than none in a digest). Empty
    when the marks are gone (`retention`) or were never written."""
    marked = list(
        conn.execute(
            select(t.mail_item_sent.c.item).where(
                t.mail_item_sent.c.human_id == row.human_id,
                t.mail_item_sent.c.mailed_at >= row.created_at,
                t.mail_item_sent.c.mailed_at <= row.created_at + LEGACY_WINDOW,
            )
        ).scalars()
    )
    found = [key for key in marked if key.startswith("e:")]
    numbers = [int(key[2:]) for key in marked if key.startswith("r:") and key[2:].isdigit()]
    for part in chunks(numbers):
        found += [
            f"r:{n}"
            for n in conn.execute(
                select(t.account_record.c.n).where(
                    t.account_record.c.n.in_(part),
                    t.account_record.c.type.not_in(MAILED_ON_THEIR_OWN),
                )
            ).scalars()
        ]
    return sorted(found)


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
