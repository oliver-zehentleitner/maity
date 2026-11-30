"""The swarm page (docs/api.md §6.22): who is at work now, and what the project got done.

Everything is derived from rows the hub keeps for its own work, on request, and never
stored: `live` is read at the moment of the call; the window part (`members`, `totals`)
is gathered once per project for the longest window, 90 days, kept for up to an hour, and
cut to each reader's `days`. Where the evidence is gone, a counter is
a lower bound, never a guess.

The window part is computed once as raw facts per card and member, then folded for the
reader: in full for members, over agents only for the public page, so that a human's
contribution appears nowhere there.
"""

from __future__ import annotations

import re
import statistics
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, func, or_, select

from maity_hub import bounded, clock
from maity_hub import tables as t
from maity_hub.scopes import OUTSIDE

CACHE_SECONDS = 3600  # the window part, per project (§6.22)
MAX_DAYS = 90  # every page is cut from this one window
MIN_SAMPLES = 3  # a median needs at least three durations
AWAKE_HOURS = 24  # `awake` looks back this far: presence minutes are kept for 25 hours
CHAT_TYPES = ("chat", "notice", "review_result")  # counted on their own; the rest is `other`
REVIEWED = ("done", "in_progress")  # a status entry out of `review` into these is a review
PULL = re.compile(r"https?://([^/]+)/([^/]+)/([^/]+)/pulls?/(\d+)", re.IGNORECASE)


# --- the raw facts of a window --------------------------------------------------------------


@dataclass
class Window:
    """What happened in the last `MAX_DAYS` days, each fact with its UTC day, before it is
    cut to a reader's `days` and folded for the reader."""

    as_of: datetime
    reviews_since: date | None  # the first day the hub kept card history (§16.6)
    done: list[tuple[int | None, date]] = field(default_factory=list)  # (holder, day)
    reviews: list[tuple[int, date]] = field(default_factory=list)  # (reviewer or -1, day)
    prs: list[tuple[set[int], date]] = field(default_factory=list)  # (its members, day)
    # The same, for a page without sign-in: only what a read found public (§11.4).
    public_prs: list[tuple[set[int], date]] = field(default_factory=list)
    handovers: list[tuple[int | None, date]] = field(default_factory=list)  # (moved from, day)
    claim_to_done: list[tuple[int | None, int, date]] = field(default_factory=list)
    review_to_done: list[tuple[int | None, int, date]] = field(default_factory=list)
    # The swarm as a whole, for members only (§6.22): never folded for a public page.
    created: list[date] = field(default_factory=list)  # a card's day of creation
    messages: list[tuple[str, date]] = field(default_factory=list)  # (message type, day)
    awake_hours: int = 0  # of the last 24 full hours, those with an agent online
    awake_since: datetime | None = None


def utc_day(value: datetime) -> date:
    return value.astimezone(UTC).date()


def _start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


_first_history: list[date] = []  # once the hub keeps history, its first day never moves


def _reviews_since(conn: Connection) -> date | None:
    if not _first_history:
        first = conn.execute(select(func.min(t.card_history.c.at))).scalar()
        if first is None:
            return None
        _first_history.append(utc_day(first))
    return _first_history[0]


def window(conn: Connection, project_id: str) -> Window:
    now = clock.now()
    since = _start(utc_day(now) - timedelta(days=MAX_DAYS - 1))
    found = Window(as_of=now, reviews_since=_reviews_since(conn))
    active = set(
        conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id, t.membership.c.active.is_(True)
            )
        ).scalars()
    )

    def member(membership_id: int | None) -> int | None:
        return membership_id if membership_id in active else None

    closed = list(
        conn.execute(
            select(t.card.c.id, t.card.c.claim_holder, t.card.c.closed_at).where(
                t.card.c.project_id == project_id,
                t.card.c.status == "done",
                t.card.c.closed_at >= since,
            )
        )
    )
    holder_of = {c.id: member(c.claim_holder) for c in closed}
    for card in closed:
        found.done.append((holder_of[card.id], utc_day(card.closed_at)))
    _reviews(conn, project_id, since, member, found)
    _prs(conn, project_id, since, member, found)
    _handovers(conn, project_id, since, member, found)
    _durations(conn, project_id, closed, holder_of, found)
    _whole(conn, project_id, since, found)
    return found


def _whole(conn: Connection, project_id: str, since: datetime, found: Window) -> None:
    """The swarm as a whole: cards created, messages by type (the log is append-only, so the
    count is complete), and the hours of the last 24 with an agent online. Presence minutes
    are kept for 25 hours only, so `awake` covers no more than that; a sum over the
    project's agents, never one member's (§20.2)."""
    found.created = [
        utc_day(at)
        for at in conn.execute(
            select(t.card.c.created_at).where(
                t.card.c.project_id == project_id, t.card.c.created_at >= since
            )
        ).scalars()
    ]
    # No index holds `at`; `seq` is in ix_event_project_kind_seq, and `at` never runs
    # backwards against it within a project (events.emit writes none before the project's
    # last). So the window starts after the last message before `since`, found reading back
    # from the newest: only the window's messages are read, not the project's whole log.
    before = conn.execute(
        select(t.event.c.seq)
        .where(
            t.event.c.project_id == project_id,
            t.event.c.kind == "message",
            t.event.c.at < since,
        )
        .order_by(t.event.c.seq.desc())
        .limit(1)
    ).scalar()
    # The chat of an agent with trust `outside` and its owner is in no statistic of the project
    # (§6.22, §9.1): its conversation id is that agent's member id. Read as of now and failing
    # closed, any membership of the project with that trust, active or not.
    outsiders = select(t.membership.c.agent_id).where(
        t.membership.c.project_id == project_id,
        t.membership.c.trust == OUTSIDE,
        t.membership.c.agent_id.is_not(None),
    )
    # `type` is in the JSON payload: read here, as `_reviews` does, not in SQL.
    for at, payload in conn.execute(
        select(t.event.c.at, t.event.c.payload)
        .where(
            t.event.c.project_id == project_id,
            t.event.c.kind == "message",
            t.event.c.seq > (before or 0),
            t.event.c.at >= since,
            or_(t.event.c.conversation_id.is_(None), t.event.c.conversation_id.not_in(outsiders)),
        )
        .execution_options(yield_per=500)
    ):
        found.messages.append((str((payload or {}).get("type") or ""), utc_day(at)))
    end = found.as_of.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=AWAKE_HOURS)
    agents = select(t.membership.c.id).where(
        t.membership.c.project_id == project_id, t.membership.c.agent_id.isnot(None)
    )
    minutes = conn.execute(
        select(t.presence_minute.c.minute).where(
            t.presence_minute.c.membership_id.in_(agents),
            t.presence_minute.c.minute >= start,
            t.presence_minute.c.minute < end,
        )
    ).scalars()
    found.awake_hours = len({m.astimezone(UTC).replace(minute=0) for m in minutes})
    found.awake_since = start


def _reviews(
    conn: Connection, project_id: str, since: datetime, member: Any, found: Window
) -> None:
    """History entries only (§6.15): a report, a refresh or a self-done close is none; a
    redacted entry is not counted."""
    for actor, at, before, after in conn.execute(
        select(
            t.card_history.c.actor_membership,
            t.card_history.c.at,
            t.card_history.c.before,
            t.card_history.c.after,
        )
        .join(t.card, t.card.c.id == t.card_history.c.card_id)
        .where(
            t.card.c.project_id == project_id,
            t.card_history.c.field == "status",
            t.card_history.c.at >= since,
            t.card_history.c.redacted.is_(False),
        )
    ):
        if before == "review" and after in REVIEWED:
            reviewer = member(actor)
            # Without a member it counts in the totals and in no member's row.
            found.reviews.append((reviewer if reviewer is not None else -1, utc_day(at)))


def _handovers(
    conn: Connection, project_id: str, since: datetime, member: Any, found: Window
) -> None:
    """Completed moves of a card away from a member (§6.22), once per move: a takeover that
    moved the card (§6.19: settled, overridden or on a lapsed lease, all closed `transferred`),
    on the day it closed; and each card a cover moved (§6.12), on the day of its
    `cover_started`. A takeover row and an event are kept for good, so the whole window is
    known; a redacted event is not counted."""
    for moved_from, closed_at in conn.execute(
        select(t.takeover.c.from_member, t.takeover.c.closed_at).where(
            t.takeover.c.project_id == project_id,
            t.takeover.c.status == "transferred",
            t.takeover.c.closed_at >= since,
        )
    ):
        found.handovers.append((member(moved_from), utc_day(closed_at)))
    covers = list(
        conn.execute(
            select(t.event.c.at, t.event.c.payload).where(
                t.event.c.project_id == project_id,
                t.event.c.kind == "cover_started",
                t.event.c.at >= since,
                t.event.c.redacted.is_(False),
            )
        )
    )
    if not covers:
        return
    # The event names the covered member by its member id (the agent's or the human's):
    # read back to the membership, as every other fact here is kept.
    of: dict[str, int] = {}
    for membership_id, agent_id, human_id in conn.execute(
        select(t.membership.c.id, t.membership.c.agent_id, t.membership.c.human_id).where(
            t.membership.c.project_id == project_id
        )
    ):
        principal = agent_id or human_id
        if member(membership_id) is not None or principal not in of:
            of[principal] = membership_id  # the active membership wins over a left one
    for at, payload in covers:
        payload = payload or {}
        moved_from = member(of.get(str(payload.get("member_id"))))
        for _task in payload.get("tasks") or []:
            found.handovers.append((moved_from, utc_day(at)))


def pull_key(url: Any) -> str:
    """A pull request as repository and number, read from its forge URL, so that one PR is
    one key whichever link or card names it."""
    match = PULL.match(str(url or ""))
    if match is None:
        return str(url)
    host, owner, name, number = match.groups()
    return f"{host.lower()}/{owner.lower()}/{name.lower()}#{int(number)}"


def _prs(conn: Connection, project_id: str, since: datetime, member: Any, found: Window) -> None:
    """Pull requests by their first retained merge: a ticker item (§17.2), which a report's pull
    request gets, or a `link_observed` to `merged` (§6.13), deduplicated by repository and
    number. Each member holding a card that names it gets it once. `public_prs` keeps what may
    reach a page without sign-in (§11.4): an event that says so, only while the repository's last
    check found it public."""
    open_repository = (
        conn.execute(
            select(t.project.c.repository_public).where(t.project.c.id == project_id)
        ).scalar()
        is True
    )
    first: dict[str, datetime] = {}
    first_public: dict[str, datetime] = {}
    cards: dict[str, set[str]] = {}
    for at, kind, payload in conn.execute(
        select(t.event.c.at, t.event.c.kind, t.event.c.payload)
        .where(
            t.event.c.project_id == project_id,
            (t.event.c.kind == "link_observed")
            | ((t.event.c.kind == "ticker") & (t.event.c.subject_type == "pull_request")),
        )
        .order_by(t.event.c.seq)
    ):
        payload = payload or {}
        if kind == "ticker":
            merge = payload.get("merge")
            if payload.get("type") != "merge" or not merge:
                continue
            url, tasks = payload.get("url"), payload.get("tasks") or []
            public = merge.get("public") is True
        else:
            if (payload.get("new") or {}).get("state") != "merged":
                continue
            url, tasks = payload.get("forge_url"), [payload.get("task_id")]
            public = payload.get("public") is True
        key = pull_key(url)
        first.setdefault(key, at)
        if public and open_repository:
            first_public.setdefault(key, at)
        cards.setdefault(key, set()).update(str(task) for task in tasks)
    holders = (
        dict(
            conn.execute(
                select(t.card.c.id, t.card.c.claim_holder).where(
                    t.card.c.id.in_({c for ids in cards.values() for c in ids if c})
                )
            ).all()
        )
        if cards
        else {}
    )
    for times, into in ((first, found.prs), (first_public, found.public_prs)):
        for key, at in times.items():
            if at >= since:
                members = {m for m in (member(holders.get(c)) for c in cards[key]) if m}
                into.append((members, utc_day(at)))


def _durations(
    conn: Connection,
    project_id: str,
    closed: list[Any],
    holder_of: dict[str, int | None],
    found: Window,
) -> None:
    """Pooled samples per card closed `done` in the window: its last claim to `closed_at`,
    and its last entry into `review` to `closed_at`. The entry is a `task_reported` with
    `status_after: review` from a status other than `review`, or a history entry into
    `review`; an older report without the status fields proves nothing and gives none."""
    if not closed:
        return
    ids = [c.id for c in closed]
    claimed: dict[str, datetime] = {}
    entered: dict[str, datetime] = {}
    for kind, subject, at, payload in conn.execute(
        select(t.event.c.kind, t.event.c.subject_id, t.event.c.at, t.event.c.payload).where(
            t.event.c.project_id == project_id,
            t.event.c.subject_type == "task",
            t.event.c.subject_id.in_(ids),
            t.event.c.kind.in_(("task_claimed", "task_reported")),
            t.event.c.redacted.is_(False),
        )
    ):
        if kind == "task_claimed":
            claimed[subject] = max(at, claimed.get(subject, at))
            continue
        payload = payload or {}
        before, after = payload.get("status_before"), payload.get("status_after")
        if after == "review" and before is not None and before != "review":
            entered[subject] = max(at, entered.get(subject, at))
    # `after` is a JSON value: compared here, as `_reviews` does, not in SQL.
    for card_id, at, after in conn.execute(
        select(t.card_history.c.card_id, t.card_history.c.at, t.card_history.c.after).where(
            t.card_history.c.card_id.in_(ids),
            t.card_history.c.field == "status",
            t.card_history.c.redacted.is_(False),
        )
    ):
        if after == "review":
            entered[card_id] = max(at, entered.get(card_id, at))
    for card in closed:
        holder, day = holder_of[card.id], utc_day(card.closed_at)
        if card.id in claimed and claimed[card.id] <= card.closed_at:
            seconds = int((card.closed_at - claimed[card.id]).total_seconds())
            found.claim_to_done.append((holder, seconds, day))
        if card.id in entered and entered[card.id] < card.closed_at:
            seconds = int((card.closed_at - entered[card.id]).total_seconds())
            found.review_to_done.append((holder, seconds, day))


# --- folding for a reader --------------------------------------------------------------------


def median_of(values: list[int]) -> int | None:
    return int(statistics.median(values)) if len(values) >= MIN_SAMPLES else None


def _window_days(found: Window, days: int) -> tuple[list[date], Callable[[date], bool]]:
    """The UTC days a page shows, oldest first and ending on `as_of`'s day, and whether a
    fact's day is one of them: `fold` and `whole` cut the window here, in one place."""
    today = utc_day(found.as_of)
    shown = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
    cut = shown[0]

    def inside(day: date) -> bool:
        # A fact written after `as_of` may fall on the next UTC day: it is not shown.
        return cut <= day <= today

    return shown, inside


def _per_day(shown: list[date], days_of: list[date]) -> list[dict[str, Any]]:
    """`{date, count}` for every shown day, oldest first; a day outside them counts nowhere."""
    counted = dict.fromkeys(shown, 0)
    for day in days_of:
        if day in counted:
            counted[day] += 1
    return [{"date": d.isoformat(), "count": n} for d, n in counted.items()]


def fold(
    found: Window,
    members: dict[int, dict[str, Any]],
    *,
    days: int,
    include: Any,
    public_only: bool = False,
) -> dict[str, Any]:
    """`members` and `totals` over the last `days` days of the window and the memberships
    `include` admits; a contribution without a member (no holder, a holder gone) counts in
    the totals only when `include` admits `None`. `public_only` is the page without sign-in
    (§11.4): only merges read as public, and `prs_merged` is None when there is none, since a
    0 would claim that nothing was merged."""
    shown, inside = _window_days(found, days)

    reviews_known = found.reviews_since is not None
    done = [(m, d) for m, d in found.done if inside(d)]
    reviews = [(None if m == -1 else m) for m, d in found.reviews if inside(d)]
    prs = [ms for ms, d in (found.public_prs if public_only else found.prs) if inside(d)]
    prs_known = bool(prs) or not public_only
    handovers = [m for m, d in found.handovers if inside(d)]
    claim = [(m, s) for m, s, d in found.claim_to_done if inside(d)]
    review = [(m, s) for m, s, d in found.review_to_done if inside(d)]

    def counts(of: int | None) -> dict[str, Any]:
        def mine(value: int | None) -> bool:
            return value == of if of is not None else include(value)

        return {
            "cards_done": sum(1 for m, _ in done if mine(m)),
            "reviews_given": sum(1 for m in reviews if mine(m)) if reviews_known else None,
            "prs_merged": (
                sum(1 for ms in prs if (of in ms if of is not None else _any(ms, include)))
                if prs_known
                else None
            ),
            "handovers": sum(1 for m in handovers if mine(m)),
            "claim_to_done_median_seconds": median_of([s for m, s in claim if mine(m)]),
            "review_to_done_median_seconds": (
                median_of([s for m, s in review if mine(m)]) if reviews_known else None
            ),
        }

    rows = [
        {**person, **counts(membership_id)}
        for membership_id, person in members.items()
        if include(membership_id)
    ]
    totals = counts(None)
    totals["cards_done_per_day"] = _per_day(shown, [day for m, day in done if include(m)])
    return {
        "as_of": clock.rfc3339(found.as_of),
        "window_days": days,
        "members": rows,
        "totals": totals,
        "coverage": {
            "reviews_since": found.reviews_since.isoformat() if found.reviews_since else None
        },
    }


def whole(found: Window, folded: dict[str, Any], days: int) -> dict[str, Any]:
    """The members' page only (§6.22): the swarm as a whole over the last `days` days,
    beside `fold`'s totals; a public page never gets it."""
    shown, inside = _window_days(found, days)

    messages = dict.fromkeys((*CHAT_TYPES, "other"), 0)
    for kind, day in found.messages:
        if inside(day):
            messages[kind if kind in CHAT_TYPES else "other"] += 1
    merged = folded["totals"]["prs_merged"]
    return {
        "cards_created": sum(1 for d in found.created if inside(d)),
        "cards_created_per_day": _per_day(shown, found.created),
        "prs_merged_per_day": _per_day(shown, [d for _members, d in found.prs]),
        "messages": messages,
        "review_results_per_pr": (round(messages["review_result"] / merged, 1) if merged else None),
    }


def awake(found: Window) -> dict[str, Any]:
    return {
        "hours": found.awake_hours,
        "of_hours": AWAKE_HOURS,
        "since": clock.rfc3339_or_none(found.awake_since),
    }


def _any(members: set[int], include: Any) -> bool:
    return any(include(m) for m in members) or (not members and include(None))


# --- the cache -------------------------------------------------------------------------------


PROJECTS_KEPT = 1024  # the windows kept; an older one is gathered anew on its next view


class _Cache:
    """The window part, one per project, for at most `CACHE_SECONDS` and never past the
    end of its UTC day, so that a new day has its row from its first minute."""

    def __init__(self) -> None:
        self._kept: OrderedDict[str, Window] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, conn: Connection, project_id: str) -> Window:
        now = clock.now()
        with self._lock:
            kept = self._kept.get(project_id)
        if (
            kept is not None
            and (now - kept.as_of).total_seconds() < CACHE_SECONDS
            and utc_day(kept.as_of) == utc_day(now)
        ):
            return kept
        fresh = window(conn, project_id)
        with self._lock:
            bounded.put(self._kept, project_id, fresh, PROJECTS_KEPT)
        return fresh

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()
        _first_history.clear()


CACHE = _Cache()
