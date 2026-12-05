"""Which events wake a held bell (`GET /me/notifications?wait=…`, docs/api.md §18.2;
hub/context/replicas.md 7030a981).

A held bell is woken by the events of its human's member projects (`wakeups.held`), in this
process and, on PostgreSQL, across replicas. `events.emit` asks `wakes` once per event and
sends the verdict both ways: on the `WakeHint` for this process's bells and as the mark of the
notice for every other replica's (`events.notice`).

The rule has one list, `listing.QUIET_KINDS`, the kinds the held bell's own look passes over
(`listing.quietly_moved`): an event of such a kind wakes no bell, and neither does a message
that names no human (`events.notification_recipients`, the rows the derive reads its messages
by). Every other kind wakes, a kind added later included, until it is put on that list. So the
wake and the look cannot disagree about a kind, and a notification kind (`items.EVENT_KINDS`)
that came onto the list would be lost twice; `tests/test_bell_wake_filter.py` fails for it.

What the list cannot know is a quiet kind whose write moves a count the bell answers on: the
writer says so (`events.emit(moves_bell_counts=True)`, a claim request's confirmation).
"""

from __future__ import annotations

from maity_hub.notifications.listing import QUIET_KINDS


def wakes(kind: str, *, recipients: bool) -> bool:
    """Whether an event of `kind` wakes the held bells of its project. `recipients`: for a
    message, whether it names any human as a chat's addressee or in a mention."""
    if kind == "message":
        return recipients
    return kind not in QUIET_KINDS
