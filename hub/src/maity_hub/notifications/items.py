"""The items a human's bell shows (docs/api.md §18.1, §18.2), derived when they are read:
from the events of the projects the human is a member of, and from the human's own
account records. Nothing here is stored but the read marks; every item is checked
against what the human may read now.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, String, and_, cast, not_, or_, select
from sqlalchemy.orm import aliased

from maity_hub import (
    avatars,
    catalog,
    clock,
    events,
    handles,
    inbox,
    invitations,
    namespace,
    request_sql,
)
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.auth import sign_in_settings
from maity_hub.chunks import chunks
from maity_hub.deleted_accounts import deleted, deleted_person
from maity_hub.mentions import reaches as mention_reaches
from maity_hub.notifications import quotes, records
from maity_hub.notifications.seen import seen_of
from maity_hub.plain_text import plain_line
from maity_hub.text_language import text_language

WINDOW = timedelta(days=30)
REQUEST_EVENTS = quotes.REQUEST_EVENTS
# The only event kinds that can make a notification; the derive reads no other row.
EVENT_KINDS = (
    *REQUEST_EVENTS,
    "message",
    "mentioned",
    "jour_fixe_skipped",
    "jour_fixe_reported",
    "claim_requested",  # an outsider's claim request, for its human confirmers (§6.5)
)
NOT_MESSAGES = tuple(kind for kind in EVENT_KINDS if kind != "message")
ADDRESSED = ("request_created", "request_forwarded")  # one item per request, the latest
OUTCOMES = ("request_answered", "request_withdrawn")  # an item of the asker alone
TITLE_MAX = 200


@dataclass
class Item:
    kind: str
    at: datetime
    title: str | None
    target: dict[str, str] | None
    url: str
    seq: int | None = None  # an item from an event
    record: int | None = None  # an item from an account record
    project_id: str | None = None
    actor_membership: int | None = None
    redacted: bool = False
    read: bool = False
    member: bool = True  # False for a personal request of a project the human is not in
    record_type: str | None = None
    session_id: str | None = None  # a security item's session
    open: bool = False  # an inbox item from a record whose matter is not yet closed
    urgent: bool = False  # mailed at once whatever the kind's mode (§18.5)
    # What the item was derived from, for the mail's digest of what it quotes (`quotes`).
    quoted_from: quotes.Source | None = None

    @property
    def id(self) -> str:
        return f"ntf-{self.seq}" if self.seq is not None else f"ntf-acr-{self.record}"

    @property
    def order(self) -> tuple[datetime, int, int]:
        """§18.2: by `at`, then events before records, then by number."""
        return (self.at, 0 if self.seq is not None else 1, self.seq or self.record or 0)


@dataclass
class Scope:
    """What one read needs about the human: the active memberships and where each began."""

    human_id: str
    public_url: str
    memberships: list[Membership] = field(default_factory=list)
    joined_seq: dict[str, int] = field(default_factory=dict)  # project id → highest seq then
    language: str = "en"  # the human's own, for the texts the hub composes (§6.2)

    def say(self, key: str, **values: object) -> str:
        return catalog.section("notify", self.language)[key].format(**values)

    def membership(self, project_id: str) -> Membership | None:
        return next((m for m in self.memberships if m.project.id == project_id), None)


def scope(conn: Connection, human_id: str, public_url: str) -> Scope:
    members = conn.execute(
        select(t.membership).where(
            t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
        )
    ).all()
    found = Scope(human_id, public_url)
    found.language = text_language(conn, human_id)
    if not members:
        return found
    projects = {
        row.id: row
        for row in conn.execute(
            select(t.project).where(t.project.c.id.in_({m.project_id for m in members}))
        )
    }
    for member in members:
        project = projects[member.project_id]
        found.memberships.append(Membership(project, member, "human"))
        # Joining never replays a project's history (§18.2): the seq stored with the join.
        found.joined_seq[project.id] = int(member.joined_seq)
    return found


def derive(conn: Connection, where: Scope, *, sign_ins: bool = False) -> list[Item]:
    """Every item of the last 30 days (security items: while their record lives), newest
    first, with its read flag. `sign_ins`: with an item for each new sign-in too, which
    only the mailer reads; the bell never lists one (§2.6.5)."""
    now = clock.now()
    found: list[Item] = []
    for mine in where.memberships:
        found += _from_events(conn, where, mine, now)
    types = (*RECORD_TYPES, records.SIGN_IN) if sign_ins else RECORD_TYPES
    found += _from_records(conn, where, now, types)
    found.sort(key=lambda item: item.order, reverse=True)
    return found


# --- events --------------------------------------------------------------------------


def _from_events(conn: Connection, where: Scope, mine: Membership, now: datetime) -> list[Item]:
    window = _event_window(where, mine, now)
    rows = [
        *conn.execute(select(t.event).where(*window, t.event.c.kind.in_(NOT_MESSAGES))),
        *conn.execute(
            select(t.event).where(
                *window, t.event.c.kind == "message", _recipient(where.human_id, mine, now)
            )
        ),
    ]
    return _items_of(conn, where, mine, sorted(rows, key=lambda row: row.seq))


def _event_window(where: Scope, mine: Membership, now: datetime) -> tuple[Any, ...]:
    return (
        t.event.c.project_id == mine.project.id,
        t.event.c.seq > where.joined_seq[mine.project.id],
        t.event.c.at >= now - WINDOW,
    )


def _items_of(conn: Connection, where: Scope, mine: Membership, rows: Sequence[Any]) -> list[Item]:
    """The items of one project's event rows, in the order of `rows`."""
    if not rows:
        return []
    marks_from, marks_to = min(r.seq for r in rows), max(r.seq for r in rows)
    hidden = events.hidden_redactions(conn, rows, mine.row)
    marks = set(  # by range, not a list of every seq: the rows bound it
        conn.execute(
            select(t.notification_read.c.seq).where(
                t.notification_read.c.human_id == where.human_id,
                t.notification_read.c.seq.between(marks_from, marks_to),
            )
        ).scalars()
    )
    chats = _chat_marks(conn, mine)
    look = Lookup(conn, mine, [r for r in rows if r.actor_membership != mine.id])
    items: list[Item] = []
    held: dict[str, Item] = {}  # request id → its addressed item
    for row in rows:
        if row.actor_membership == mine.id:
            continue  # a human's own actions never notify them
        item = _classify(look, where, mine, row, hidden)
        if item is None:
            continue
        if row.kind in ADDRESSED and item.target is not None:
            earlier = held.get(item.target["id"])
            if earlier is not None:  # a forward replaces what the request said before
                items.remove(earlier)
            held[item.target["id"]] = item
        if item.kind == "chat" or (item.kind == "mention" and row.conversation_id is not None):
            item.read = row.seq <= chats.get(row.conversation_id, 0) or row.seq in marks
        else:
            item.read = row.seq in marks or (
                row.kind in ADDRESSED and settled(look.request(row.subject_id))
            )
        items.append(item)
    return items


def settled(request: Any) -> bool:
    """A request no longer open: answered, withdrawn or lapsed. Its `asks` item reads as
    read whatever its read mark (§18.1, §18.3): the inbox holds it no more, and no closing
    path writes a mark (hub/context/notifications.md f6d03972)."""
    return request is not None and request.status != "open"


# --- the page of a listing, derived without every chat ---------------------------------

CHUNK = 200  # the most message rows read at a time while a page is filled


def derive_page(
    conn: Connection,
    where: Scope,
    *,
    count: int,
    newest_first: bool,
    wanted: Callable[[Item], bool],
    since: Any = None,
    kinds: set[str] | None = None,
    projects: set[str] | None = None,
    unread: bool = False,
) -> list[Item]:
    """The items a page of `count` can reach: of each project's events, of its plain chat
    messages and of the account records, only the first `count` that `wanted` accepts,
    newest first or oldest first as the page is read. A page cut from it equals the one
    cut from `derive`, which holds every item of 30 days and costs that much per call;
    the counts read `count_items` instead.

    A message row that `notification_recipient` lists as naming the human may be a mention,
    so it is derived with the rest; the row only selects (`_classify` decides).

    `kinds` and `projects`, the page's filters (`wanted` applies them too): a source that can
    give no item of them is not read at all, since every row it holds would be rejected one
    chunk at a time to the end of the window (tsk-p8w1s1zwsx2y). The plain chats give only
    `chat`; the events besides them give `inbox` only from requests and the jour fixe, so
    without `inbox` only their messages and mentions are read; the records give no `mention`,
    and `chat` only from an outsider's agent's chat (§9.1); a project outside `projects` gives
    nothing.

    `unread`, the page's own filter: a request's `asks` item reads as read once the request
    is closed (`settled`), so its rows are left out in SQL, not read and dropped one chunk at
    a time; a long history of answered requests would otherwise be walked to the end of the
    window for an empty page (review A3065 of #2340)."""
    now = clock.now()
    found: list[Item] = []
    for mine in where.memberships:
        if projects is not None and mine.project.id not in projects:
            continue
        window = _event_window(where, mine, now)
        if since is not None:
            # Read after a position (`after`, oldest first): start right behind it, so a held
            # poll looks at what came since, not at the window from its beginning (§18.2).
            start = where.joined_seq[mine.project.id]
            floor = max(since.projects.get(mine.project.id, start), start)
            window = (*window, t.event.c.seq > floor)
        # A personal request's events never make an item (`_classify`: it is one item,
        # from its record), nor do a request's that is another member's alone, so both
        # are left out in SQL, not read and dropped one by one.
        concerned = may_concern_member(mine.id)
        # One item per request, the latest addressed one (`ADDRESSED`): `_items_of` keeps
        # it only among the rows it is given, so a page read in chunks takes only the
        # newest such event of each request. Every one of them is classified alike, since
        # `_request_concerns` asks who holds the request now, not then.
        later = aliased(t.event)
        superseded = (
            select(later.c.seq)
            .where(
                later.c.project_id == t.event.c.project_id,
                later.c.subject_type == "request",
                later.c.subject_id == t.event.c.subject_id,
                later.c.kind.in_(ADDRESSED),
                later.c.seq > t.event.c.seq,
            )
            .exists()
        )
        # An answer or a withdrawal is an item of the asker alone (`_request_concerns`), and a
        # human's own actions none (`_items_of`): both in SQL too, so a long history of
        # requests the human answered, or that were addressed to them and closed by someone
        # else, is not read in chunks and dropped (review A3078 of #2340). `may_concern_member`
        # stays the wider look `listing.quietly_moved` shares.
        asked_here = (
            select(t.request.c.id)
            .where(t.request.c.id == t.event.c.subject_id, request_sql.asked(mine))
            .exists()
        )
        others: tuple[Any, ...] = (
            t.event.c.kind.in_(NOT_MESSAGES),
            or_(t.event.c.kind.notin_(REQUEST_EVENTS), concerned),
            or_(t.event.c.kind.notin_(ADDRESSED), ~superseded),
            or_(t.event.c.kind.notin_(OUTCOMES), asked_here),
            or_(t.event.c.actor_membership.is_(None), t.event.c.actor_membership != mine.id),
        )
        if unread:
            others = (
                *others,
                or_(t.event.c.kind.notin_(ADDRESSED), _still_open(t.event.c.subject_id)),
            )
        if kinds is not None and "inbox" not in kinds:
            others = (*others, t.event.c.kind == "mentioned")
        # The messages that may mention the human, apart: from `notification_recipient`, so
        # the project's other messages are never read (hub/context/notifications.md
        # fc79a4a6). Kept out of `others`, where an OR with the other kinds walked every
        # message of the window on PostgreSQL. Both sources are cut to the page alike.
        mentions = (
            t.event.c.kind == "message",
            _recipient(where.human_id, mine, now, mention=True),
        )
        # Every item of these rows may be on the page: no `keep` beyond `wanted`.
        # Its first chunk is a whole one: few of these rows are rejected, so one statement
        # covers a page whatever the history, as the load test keeps (test_load.py).
        if kinds is None or kinds & {"inbox", "mention", "chat"}:
            for condition in (others, mentions):
                found += _paged(
                    conn,
                    where,
                    mine,
                    window,
                    condition,
                    lambda i: True,
                    count,
                    newest_first,
                    wanted,
                    CHUNK,
                )
        if kinds is None or "chat" in kinds:
            found += _chats(conn, where, mine, window, count, newest_first, wanted)
    # The records give `chat` only from an outsider's agent's chat (`outside_chat`, §9.1).
    if kinds is None or kinds - {"mention"}:
        found += _records_paged(
            conn,
            where,
            now,
            count,
            newest_first,
            wanted,
            None if since is None else since.account,
            unread,
        )
    found.sort(key=lambda item: item.order, reverse=True)
    return found


def _still_open(request_id: Any) -> Any:
    """The request `request_id` names is open: the SQL side of `not settled(...)`, so an
    unread page leaves a closed request's rows out before they are read."""
    r = t.request.c
    return select(r.id).where(r.id == request_id, r.status == "open").exists()


def may_concern_member(member_id: int) -> Any:
    """A request event's request is not personal and may concern the member: a superset of
    `_request_concerns` (the exact test, in `_classify`). Left out is a request filed to
    another member that no admin pool holds, nobody covers, and the member neither holds
    nor asked: agents asking each other, which make no item of the human's
    (tsk-spa1tad26vs1). By the membership's id, so the held long-poll's look
    (`listing.quietly_moved`) can use it on the stamp's memberships."""
    r = t.request.c
    return (
        select(r.id)
        .where(
            r.id == t.event.c.subject_id,
            r.personal.is_(False),
            or_(
                r.to_kind != "member",
                r.to_member == member_id,
                r.holder_member == member_id,
                r.holder_pool.is_(True),
                r.cover.is_not(None),
                r.asked_by == member_id,
                r.on_behalf_of == member_id,
            ),
        )
        .exists()
    )


def names(human_id: str) -> Any:
    """A message row whose payload text has a `member_id` and the human's id: a superset
    of the rows that mention them (the exact test is `_classify`). The id alone would not
    do, a chat message names its addressee in `to`."""
    text = cast(t.event.c.payload, String)
    return and_(
        text.contains("member_id", autoescape=True), text.contains(human_id, autoescape=True)
    )


def addressed(human_id: str) -> Any:
    """A row whose audience text holds the human's `member:` token: a superset of the rows
    whose audience lists it (the exact test is `_classify`)."""
    return cast(t.event.c.audience, String).contains(f'"member:{human_id}"', autoescape=True)


def _recipient(
    human_id: str,
    mine: Membership,
    now: datetime,
    *,
    chat: bool | None = None,
    mention: bool | None = None,
) -> Any:
    """The message rows of one project that may make an item of the human: those
    `notification_recipient` lists for them in the window, narrowed by its flags. An index
    range per person and project, where the payload and audience text was matched over
    every message of the window (hub/context/notifications.md fc79a4a6); `_classify` stays
    the exact test."""
    r = t.notification_recipient.c
    found = select(r.seq).where(
        r.human_id == human_id, r.project_id == mine.project.id, r.at >= now - WINDOW
    )
    if chat is not None:
        found = found.where(r.chat.is_(chat))
    if mention is not None:
        found = found.where(r.mention.is_(mention))
    return t.event.c.seq.in_(found)


def _paged(
    conn: Connection,
    where: Scope,
    mine: Membership,
    window: tuple[Any, ...],
    condition: tuple[Any, ...],
    keep: Callable[[Item], bool],
    count: int,
    newest_first: bool,
    wanted: Callable[[Item], bool],
    first: int | None = None,
) -> list[Item]:
    """The first `count` items of one project's rows under `condition` that `keep` and
    `wanted` accept, read in chunks of the order the listing uses (`at`, then `seq`) until
    they are found: a page costs the page, not every row of the window. `first` is the
    first chunk's size, by default as many as are wanted."""

    def read(beyond: tuple[Any, ...], sort: tuple[Any, ...], size: int) -> Sequence[Any]:
        query = select(t.event).where(*window, *condition, *beyond)
        return conn.execute(query.order_by(*sort).limit(size)).all()

    def take(rows: Sequence[Any]) -> list[Item]:
        found = _items_of(conn, where, mine, sorted(rows, key=lambda r: r.seq))
        return [item for item in found if keep(item) and wanted(item)]

    size = first or max(count, 1)  # then more while a filter rejects them
    return _chunked(t.event.c.at, t.event.c.seq, read, take, count, newest_first, size)


def _chunked(
    at: Any,
    tie: Any,
    read: Callable[[tuple[Any, ...], tuple[Any, ...], int], Sequence[Any]],
    take: Callable[[Sequence[Any]], list[Item]],
    count: int,
    newest_first: bool,
    size: int,
) -> list[Item]:
    """The first `count` items `take` makes of the rows `read` gives, in the order of `at`,
    then `tie`, read in chunks after the last row read (a keyset) until they are found,
    each chunk up to four times the one before, at most `CHUNK`. `read` gets the
    condition to continue after the last row, the order and the chunk's size."""
    taken: list[Item] = []
    last: tuple[Any, Any] | None = None
    sort = (at.desc(), tie.desc()) if newest_first else (at, tie)
    while len(taken) < count:
        beyond: tuple[Any, ...] = ()
        if last is not None:
            before = (at < last[0]) if newest_first else (at > last[0])
            later = (tie < last[1]) if newest_first else (tie > last[1])
            beyond = (or_(before, and_(at == last[0], later)),)
        rows = read(beyond, sort, size)
        if not rows:
            break
        last = (getattr(rows[-1], at.key), getattr(rows[-1], tie.key))
        taken += take(rows)
        if len(rows) < size:
            break
        size = min(size * 4, CHUNK)
    taken.sort(key=lambda item: item.order, reverse=newest_first)
    return taken[:count]


def _chats(
    conn: Connection,
    where: Scope,
    mine: Membership,
    window: tuple[Any, ...],
    count: int,
    newest_first: bool,
    wanted: Callable[[Item], bool],
) -> list[Item]:
    """The first `count` plain chat items of one project that `wanted` accepts. A chat
    item is a conversation's message whose audience names the human (`_classify`), so
    only those rows are read: the other messages of the project, agents writing to each
    other, are no item of the human's however many there are (tsk-spa1tad26vs1)."""
    plain = (
        t.event.c.kind == "message",
        t.event.c.conversation_id.is_not(None),
        _recipient(where.human_id, mine, clock.now(), chat=True, mention=False),
    )
    return _paged(
        conn, where, mine, window, plain, lambda i: i.kind == "chat", count, newest_first, wanted
    )


def _records_paged(
    conn: Connection,
    where: Scope,
    now: datetime,
    count: int,
    newest_first: bool,
    wanted: Callable[[Item], bool],
    after_record: int | None = None,
    unread: bool = False,
) -> list[Item]:
    """The first `count` record items that `wanted` accepts, read as `_paged` reads rows;
    with `after_record`, only the records after a position's record number; with `unread`,
    without a personal request's record once its request is closed (`settled`)."""
    c = t.account_record.c

    def read(beyond: tuple[Any, ...], sort: tuple[Any, ...], size: int) -> Sequence[Any]:
        query = _record_rows(where, now)
        if after_record is not None:
            query = query.where(c.n > after_record)
        if unread:
            query = query.where(
                or_(
                    c.type != "personal_request_created",
                    _still_open(c.data["request_id"].as_string()),
                )
            )
        return conn.execute(query.where(*beyond).order_by(*sort).limit(size)).all()

    def take(rows: Sequence[Any]) -> list[Item]:
        return [item for item in _record_items(conn, where, now, rows) if wanted(item)]

    # A whole chunk first, as for the events: one statement for most pages.
    return _chunked(c.at, c.n, read, take, count, newest_first, CHUNK)


def count_items(conn: Connection, where: Scope) -> list[Item]:
    """What the counts read of the items (§18.2): the mentions, and the security and the
    open inbox records. `inbox` counts open requests on its own, so the many request
    items never need deriving for a count. A message is a mention only when the
    classification says so (the payload text is a superset), so its candidates are
    classified, and only they."""
    now = clock.now()
    found: list[Item] = []
    for mine in where.memberships:
        window = _event_window(where, mine, now)
        rows = conn.execute(
            select(t.event)
            .where(
                *window,
                or_(
                    t.event.c.kind == "mentioned",
                    and_(
                        t.event.c.kind == "message",
                        _recipient(where.human_id, mine, now, mention=True),
                    ),
                ),
            )
            .order_by(t.event.c.seq)
        ).all()
        found += [i for i in _items_of(conn, where, mine, rows) if i.kind == "mention"]
    kept = (*records.SECURITY, *records.INBOX)
    found += _record_items(conn, where, now, conn.execute(_record_rows(where, now, kept)).all())
    return found


def pinned(conn: Connection, where: Scope, limit: int) -> list[Item]:
    """The newest `limit` unread security items of the human, of every kind and any age
    while their record lives (§18.2 "Pinned"). They come from account records alone, so no
    project's events are read. The rows that never become an item (`records_without_item`)
    are left out in SQL; a security event of a project whose human is no longer its
    recipient (`security_events.still_for`) can only be told apart in Python, so the rows are
    read in chunks until `limit` items are found or none are left: otherwise such a record
    takes a place, and an older alert drops out of the block while it is still counted in
    `counts.security`."""
    now = clock.now()
    c = t.account_record.c

    def read(beyond: tuple[Any, ...], sort: tuple[Any, ...], size: int) -> Sequence[Any]:
        query = _record_rows(where, now, records.SECURITY).where(
            c.read_at.is_(None), ~records_without_item(), *beyond
        )
        return conn.execute(query.order_by(*sort).limit(size)).all()

    def take(rows: Sequence[Any]) -> list[Item]:
        return [i for i in _record_items(conn, where, now, rows) if i.kind == "security"]

    return _chunked(c.at, c.n, read, take, limit, True, max(limit, 1))


def _number(value: Any) -> str:
    """A threshold or a daily limit in a title: `0.85`, `500`, never `500.0`. A fraction is
    the shortest text that reads back as the same float (`repr`), so two stored values never
    read alike: `0.9000002 to 0.9000001`, where six digits (`:g`) gave `0.9 to 0.9`. §11.9
    takes any number from 0.5 to 1, so no count of decimals is enough."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value)


def records_without_item() -> Any:
    """The security records `_record_items` gives no item (§18.1): a forge access that went
    (unlinked, a token removed or refused); a decision model's change that holds more for the
    owner, or `rejected` (§11.9). Kept in step with the `continue`s there; a row this leaves
    in is still told apart there (a `from` or `to` that is no number)."""
    c = t.account_record.c
    change = c.data["change"].as_string()
    before, after = c.data["from"].as_float(), c.data["to"].as_float()
    loosened = or_(
        and_(change == "threshold", after < before),
        and_(change == "daily_limit", after > before),
    )
    return or_(
        and_(
            c.type == "forge_access_changed",
            or_(change.is_(None), change.not_in(records.FORGE_SECURITY)),
        ),
        and_(
            c.type == "decision_model_changed",
            or_(
                change.is_(None),
                and_(change.not_in(("set", "replaced", "removed")), not_(loosened)),
            ),
        ),
    )


def _classify(
    look: Lookup, where: Scope, mine: Membership, row: Any, hidden: frozenset[str]
) -> Item | None:
    """The one item an event gives this human, or None: `inbox` wins over `mention`,
    `mention` over `chat` (§18.1)."""
    principal = where.human_id
    readable = events.readable_by(row, mine.row, principal, hidden)
    payload = row.payload or {}
    project = mine.project
    home = look.home
    base: dict[str, Any] = {
        "at": row.at,
        "seq": row.seq,
        "project_id": project.id,
        "actor_membership": row.actor_membership,
        "redacted": bool(row.redacted),
        "quoted_from": quotes.source(row),
    }
    if row.kind in REQUEST_EVENTS and readable:
        request = look.request(row.subject_id)
        if request is None or request.personal:
            return None  # a personal request is one item, from its record
        if not _request_concerns(look, request, mine, row):
            return None
        base["quoted_from"] = quotes.source(row, request.title)
        verb = {"request_answered": "answered", "request_withdrawn": "withdrew"}.get(
            row.kind, "asks"
        )
        who = look.name(row.actor_membership) if row.actor_membership else "Maity"
        return Item(
            kind="inbox",
            title=_cut(where.say(verb, who=who, title=request.title)),
            target={"type": "request", "id": request.id},
            url=_url(where, f"{home}/inbox"),
            **base,
        )
    if row.kind == "message" and readable:
        # An `@all` in a group chat mentions every participant it reached (§8.6).
        mentioned = mention_reaches(
            payload.get("mentions"),
            principal,
            row.audience if row.conversation_id is not None else None,
            own=row.actor_membership == mine.id,
        )
        writer = look.name(row.actor_membership)
        if row.conversation_id is not None and f"member:{principal}" in (row.audience or []):
            room = look.room(row.conversation_id)
            if room is not None and not look.inside(row):
                return None  # a group chat notifies its participants, from their stay on
            chat = room if room is not None else look.handle(row.conversation_id)
            title = where.say("chat", who=writer, chat=chat)
            if mentioned:
                title = where.say("mentioned", who=writer, chat=chat)
            return Item(
                kind="mention" if mentioned else "chat",
                title=None if row.redacted else _cut(title),
                target={"type": "conversation", "id": row.conversation_id},
                url=_url(where, f"{home}/chat/{row.conversation_id}"),
                **base,
            )
        if mentioned and payload.get("type") != "chat":
            return Item(
                kind="mention",
                title=(
                    None
                    if row.redacted
                    else _cut(where.say("mentioned", who=writer, chat=project.name))
                ),
                target={"type": "project", "id": project.id},
                url=_url(where, f"{home}/messages"),
                **base,
            )
        return None
    if (
        row.kind == "jour_fixe_skipped"
        and payload.get("skip_reason") == "no_moderator"
        and f"member:{principal}" in (row.audience or [])
    ):
        # Nobody holding the right was there, and only the keepers can grant it (§20.9);
        # dropped once the human keeps the series no more, or can no longer see it (§18.1).
        from maity_hub.jourfixe import series as series_mod

        found = look.conn.execute(
            select(t.jour_fixe_series).where(t.jour_fixe_series.c.id == payload.get("series_id"))
        ).first()
        if (
            found is None
            or not series_mod.is_keeper(found, mine)
            or series_mod.sight(look.conn, found, mine) != "full"
        ):
            return None
        return Item(
            kind="inbox",
            title=_cut(where.say("jf_no_moderator", topic=found.topic)),
            target={"type": "jour_fixe_series", "id": str(payload.get("series_id"))},
            url=_url(where, f"{home}/jour-fixe"),
            **base,
        )
    if row.kind == "jour_fixe_reported" and f"member:{principal}" in (row.audience or []):
        # The report for its human recipients (§20.2), while they are on the list.
        from maity_hub.jourfixe import choices

        found = look.conn.execute(
            select(t.jour_fixe_series).where(t.jour_fixe_series.c.id == payload.get("series_id"))
        ).first()
        if found is None or not choices.receives(look.conn, found, mine.row):
            return None
        from maity_hub.jourfixe import circle

        round_row = look.conn.execute(
            select(t.jour_fixe_round).where(t.jour_fixe_round.c.id == payload.get("round_id"))
        ).first()
        if round_row is None or not circle.reads(look.conn, round_row, mine):
            return None  # a moderator of the series reads only the rounds it moderated
        return Item(
            kind="inbox",
            title=_cut(where.say("jf_reported", topic=found.topic)),
            target={"type": "jour_fixe_round", "id": str(payload.get("round_id"))},
            url=_url(where, f"{home}/jour-fixe/{payload.get('round_id')}"),
            **base,
        )
    if row.kind == "claim_requested" and readable and f"member:{principal}" in (row.audience or []):
        # One item for each human confirmer its audience names (§6.5, §18.1); not a request.
        # Fails closed: listed only while the human still confirms that claim.
        from maity_hub import claim_requests

        filed = look.conn.execute(
            select(t.claim_request.c.owner_id).where(
                t.claim_request.c.id == (payload.get("claim_request") or {}).get("id")
            )
        ).first()
        if filed is None or not claim_requests.is_confirmer(look.conn, mine, filed.owner_id):
            return None
        task_id = str(payload.get("task_id"))
        card_title = look.conn.execute(
            select(t.card.c.title).where(t.card.c.id == task_id)
        ).scalar()
        base["quoted_from"] = quotes.source(row, card_title)
        return Item(
            kind="inbox",
            title=_cut(
                where.say("claim_asks", who=look.name(row.actor_membership), title=card_title)
            ),
            target={"type": "task", "id": task_id},
            url=_url(where, f"{home}/tasks/{task_id}"),
            **base,
        )
    if row.kind == "mentioned" and readable and f"member:{principal}" in (row.audience or []):
        task = payload.get("task") or {}
        copied = task.get("title")
        if isinstance(copied, dict):  # redacted since (§20.8): the card's own title now
            from maity_hub.jourfixe.redaction import REDACTED_TITLE

            copied = REDACTED_TITLE
        return Item(
            kind="mention",
            title=_cut(
                where.say(
                    "mentioned",
                    who=look.name(row.actor_membership),
                    chat=f"{task.get('id')} {copied}",
                )
            ),
            target={"type": "task", "id": str(task.get("id"))},
            url=_url(where, f"{home}/board?task={task.get('id')}"),
            **base,
        )
    return None


def _request_concerns(look: Lookup, request: Any, mine: Membership, row: Any) -> bool:
    """§18.1: a new or forwarded request the human holds now — an earlier holder, or an
    admin after another admin claimed it, no longer; an answer or a withdrawal of a
    request they asked."""
    if row.kind in ADDRESSED:
        return inbox.addressed_to(request, mine)
    return inbox.is_asker(request, mine)


# --- account records -----------------------------------------------------------------


def _two_factor_title(where: Scope, data: dict[str, Any]) -> str:
    """The bell's line for a change of the second factor (§18.1); a change this hub does
    not know says that the sign-in changed, never a guess."""
    change = f"tf_{data.get('change')}"
    # Not changes; other placeholders.
    alarms = ("tf_changed", "tf_failed", "tf_failed_reset", "tf_failed_daily")
    if change not in catalog.section("notify", "en") or change in alarms:
        change = "tf_changed"
    return where.say(change, by=data.get("by"))


# The records the bell lists; a new sign-in is not among them (§2.6.5).
RECORD_TYPES = (
    *records.SECURITY,
    *records.INBOX,
    *records.NOTICES,
    "personal_request_created",
    records.OUTSIDE_CHAT,
)


def _record_rows(where: Scope, now: datetime, types: Sequence[str] = RECORD_TYPES) -> Any:
    """The human's records of `types` the hub still keeps: the last `records.KEPT`, and a
    `mail_disabled` record of any age, listed while the address stays disabled (§18.2,
    §18.7). The other open records are not read past `KEPT`: a pending registration expires
    long before, and the digest writes a new `agents_not_listening` record once the open one
    left it, which keeps that item within what the mailer's `mail_item_sent` rows remember
    (context/notifications.md c28a0dba-829b-4476-a422-9eadcca9337a)."""
    c = t.account_record.c
    return select(t.account_record).where(
        c.human_id == where.human_id,
        or_(c.at >= now - records.KEPT, c.type == "mail_disabled"),
        c.type.in_(types),
    )


def _from_records(
    conn: Connection, where: Scope, now: datetime, types: Sequence[str] = RECORD_TYPES
) -> list[Item]:
    return _record_items(conn, where, now, conn.execute(_record_rows(where, now, types)).all())


def _personal_kind(request: Any) -> str:
    """The kind of a personal request's item (§18.1): `invitation` for the consent request
    an invitation by handle files (§3.4), so that its bell, push and mail follow that kind's
    settings (§18.4); `inbox` for every other."""
    proposal = request.proposal if isinstance(request.proposal, dict) else {}
    return "invitation" if proposal.get("kind") == invitations.KIND else "inbox"


def _record_items(conn: Connection, where: Scope, now: datetime, rows: Sequence[Any]) -> list[Item]:
    """The items of these account records (§18.1)."""
    # The open inbox records by the sweep's rule (`records.open_records`): the newest record
    # of a type is read from the table, not from `rows`, as a paged read hands over one
    # chunk, which may hold an older record without the newest (`_records_paged`).
    open_records = records.open_records(conn, rows)
    # The personal requests and their askers' names in a fixed number of statements, not
    # three per record: a human with many hub notices reads them all on every call.
    asked = {
        (row.data or {}).get("request_id")
        for row in rows
        if row.type == "personal_request_created" and row.at >= now - WINDOW
    }
    requests_by_id = _by_id(conn, t.request, {r for r in asked if r is not None})
    names = _member_names(conn, {r.asked_by for r in requests_by_id.values() if r.asked_by})
    inviters = _inviter_names(
        conn,
        {r.asked_by_human for r in requests_by_id.values() if not r.asked_by and r.asked_by_human},
    )
    restricted_reads = RestrictedNotices(conn)
    # The security events of a project: whether each still reaches the human, and the names
    # their titles show, in a fixed number of statements, not up to seven per record.
    security_look = _SecurityNames.of(conn, where, rows)
    items = []
    for row in rows:
        data = row.data or {}
        if row.type == "personal_request_created":
            if row.at < now - WINDOW:
                continue
            request = requests_by_id.get(str(data.get("request_id")))
            if request is None:
                continue
            asker = (
                names.get(request.asked_by, "someone")
                if request.asked_by
                else inviters.get(request.asked_by_human, "Maity")
            )
            # A claim request's notice: only what its recipient reads now (§6.5).
            shown_title = quotes.request_title(conn, request)
            items.append(
                Item(
                    kind=_personal_kind(request),
                    at=row.at,
                    record=row.n,
                    project_id=request.project_id,
                    title=_cut(where.say("asks_you", who=asker, title=shown_title)),
                    target={"type": "request", "id": request.id},
                    url=_url(where, f"/requests/{request.id}"),
                    read=row.read_at is not None or settled(request),
                    member=where.membership(request.project_id) is not None,
                    record_type=row.type,
                    quoted_from=quotes.record_source(row, request, shown_title),
                )
            )
        elif row.type == records.SIGN_IN:  # the mailer's alone (`derive`)
            method = data.get("method")
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(
                        where.say("sign_in", **seen_of(where.language, data), method=method)
                    ),
                    target={"type": "session", "id": str(data.get("session_id"))},
                    url=_url(where, "/account/security/sessions"),
                    read=row.read_at is not None,
                    record_type=row.type,
                    session_id=data.get("session_id"),
                )
            )
        elif row.type == "second_factor_changed":
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(_two_factor_title(where, data)),
                    target={"type": "settings", "id": "security"},
                    url=_url(where, "/account/security"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == "second_factor_failed":
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(
                        where.say(
                            # The reset's alarm says so: the mailbox, not the app, is
                            # in other hands (§2.10, §18.1); the daily cap says what
                            # stopped (§2.8.6).
                            {
                                "password_reset": "tf_failed_reset",
                                "daily_limit": "tf_failed_daily",
                            }.get(str(data.get("method")), "tf_failed"),
                            **seen_of(where.language, data),
                        )
                    ),
                    target={"type": "settings", "id": "security"},
                    url=_url(where, "/account/security"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type in ("password_reset", "password_changed"):
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(where.say(row.type, **seen_of(where.language, data))),
                    target={"type": "settings", "id": "security"},
                    url=_url(where, "/account/security"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type in ("identity_linked", "identity_unlinked"):
            provider_id = str(data.get("provider") or "")
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(
                        where.say(
                            row.type,
                            provider=sign_in_settings.LABELS.get(provider_id, provider_id),
                            login=str(data.get("login") or ""),
                            **seen_of(where.language, data),
                        )
                    ),
                    target={"type": "settings", "id": "security"},
                    url=_url(where, "/account/security"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == "email_address_changed":
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=where.say("address_changed"),
                    target={"type": "settings", "id": "notifications"},
                    url=_url(where, "/account/notifications"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == records.MAIL_PATH_ON:
            # `path` is one of the two `preferences.MAIL_PATHS`.
            reset = data.get("path") == "password_reset"
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(
                        where.say(
                            "mail_path_password_reset" if reset else "mail_path_sign_in_link",
                            **seen_of(where.language, data),
                        )
                    ),
                    target={"type": "settings", "id": "notifications"},
                    url=_url(where, "/account/notifications"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == "forge_access_changed":
            change = data.get("change")
            if change not in records.FORGE_SECURITY:
                continue  # a record, no notification (§18.1)
            credential = data.get("credential")
            default = data.get("default")
            agent = data.get("agent")
            if (
                change in records.DEFAULT_TITLES
                and isinstance(credential, dict)
                and (isinstance(default, dict))
            ):
                # A default set or removed (§11.8): the credential, the role, the project.
                title = where.say(
                    records.DEFAULT_TITLES[change],
                    name=credential.get("name") or "",
                    role=default.get("role") or "",
                    project=default.get("project") or "",
                )
            elif change in ("assigned", "unassigned") and isinstance(credential, dict):
                # An assignment (§11.8): the credential, the agent, the project or all.
                title = where.say(
                    records.WRITE_CREDENTIAL_TITLES[change],
                    name=credential.get("name") or "",
                    agent=(agent.get("handle") if isinstance(agent, dict) else None) or "",
                    project=data.get("project") or where.say("all_projects"),
                )
            elif change in records.WRITE_CREDENTIAL_TITLES and isinstance(credential, dict):
                # A forge write credential's change (§11.8): its name and login.
                title = where.say(
                    records.WRITE_CREDENTIAL_TITLES[change],
                    name=credential.get("name") or "",
                    login=data.get("login") or where.say("an_account"),
                )
            else:
                title = where.say(
                    "forge_not_admin" if change == "not_admin" else "forge_added",
                    login=data.get("login") or where.say("an_account"),
                    source=data.get("source"),
                )
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(title),
                    target={"type": "settings", "id": "forge"},
                    url=_url(where, "/settings/forge"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == "decision_model_changed":
            word = records.decision_model_alarm(data)
            if word is None:
                continue  # holds more for the owner, or `rejected`: a record alone (§11.9)
            # The model's name or id and the provider, or the two values in effect: never
            # the key or the endpoint, which no record holds.
            title = where.say(
                word,
                model=data.get("model") or "",
                provider=data.get("provider") or "",
                before=_number(data.get("from")),
                after=_number(data.get("to")),
            )
            items.append(
                Item(
                    kind="security",
                    at=row.at,
                    record=row.n,
                    title=_cut(title),
                    target={"type": "settings", "id": "security"},
                    url=_url(where, "/account/security"),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type in records.PROJECT_SECURITY and security_look is not None:
            found = _project_security_item(security_look, where, row, data)
            if found is not None:
                items.append(found)
        elif row.type == "registration_pending":
            # Listed while the registration waits, however old, and read once decided
            # (§18.1, §18.3); no read mark closes it.
            pending = row.n in open_records
            if not pending and row.at < now - WINDOW:
                continue
            items.append(
                Item(
                    kind="inbox",
                    at=row.at,
                    record=row.n,
                    title=_cut(where.say("waits", handle=data.get("handle"))),
                    target={"type": "registration", "id": str(data.get("human"))},
                    url=_url(where, "/admin/registration"),
                    read=not pending,
                    record_type=row.type,
                    open=pending,
                )
            )
        elif row.type == "agents_not_listening" and row.n in open_records:
            # Only the newest record can be open, and a closing one `{instances: 0}` is not.
            # Listed while any instance is away, with the count as it is now (§5.3,
            # §18.1): the record marks only when it began, the rest is read live.
            from maity_hub import not_listening_digest
            from maity_hub.notifications import preferences

            away = not_listening_digest.away_of(conn, where.human_id, now)
            if (
                away
                and preferences.preferences(conn, where.human_id)["not_listening"]["mode"] == "bell"
            ):
                items.append(
                    Item(
                        kind="inbox",
                        at=row.at,
                        record=row.n,
                        title=_cut(
                            where.say(
                                (
                                    "not_listening"
                                    if all(a.kind == not_listening_digest.EPISODE for a in away)
                                    else "agents_away"
                                ),
                                n=len(away),
                            )
                        ),
                        target={"type": "agents"},
                        url=_url(where, "/agents"),
                        read=False,
                        record_type=row.type,
                        open=True,
                    )
                )
        elif row.type == "moderation_applied" and row.at >= now - WINDOW:
            # The affected account's notice of an action on its content (§16.8): the
            # action and the note, never the reporter. Read by a read mark as any notice:
            # nothing in it is the human's to act on.
            title = where.say("moderated", action=data.get("action"), type=data.get("type"))
            if data.get("note"):
                title = f"{title}: {data['note']}"
            items.append(
                Item(
                    kind="inbox",
                    at=row.at,
                    record=row.n,
                    title=_cut(title),
                    target={"type": "moderation", "id": str(data.get("report"))},
                    url=_url(where, "/account"),
                    read=row.read_at is not None,
                    record_type=row.type,
                    urgent=data.get("action") == "suspend",
                )
            )
        elif row.type == "restricted_changed" and row.at >= now - WINDOW:
            # A restricted text, or the set, changed (§6.4): listed only while the human
            # reads the event now, on its list and in the set; never the text, its length or
            # the card's title, here nor in a mail or a push.
            mine = where.membership(str(data.get("project_id")))
            if mine is None or not restricted_reads.reads(mine, data.get("seq")):
                continue
            home = f"/{namespace.full_name(conn, mine.project)}"
            task_id = data.get("task_id")
            items.append(
                Item(
                    kind="inbox",
                    at=row.at,
                    record=row.n,
                    project_id=mine.project.id,
                    title=_cut(where.say("restricted_text" if task_id else "restricted_set")),
                    target=(
                        {"type": "task", "id": str(task_id)}
                        if task_id
                        else {"type": "settings", "id": "restricted_access"}
                    ),
                    url=_url(
                        where, f"{home}/board?task={task_id}" if task_id else f"{home}/settings"
                    ),
                    read=row.read_at is not None,
                    record_type=row.type,
                )
            )
        elif row.type == records.OUTSIDE_CHAT and row.at >= now - WINDOW:
            # A message of the human's agent with trust `outside` in a project they are no
            # member of (§9.1, §18.1): listed while they still read that chat, read by its read
            # mark or once they read the chat past it; never the body.
            from maity_hub import outside_chat

            agent = outside_chat.record_live(conn, where.human_id, data)
            seq = data.get("seq")
            if agent is None or not isinstance(seq, int) or isinstance(seq, bool):
                continue
            handle = handles.of_agent(conn, agent.agent_id) or agent.agent_id
            home = f"/{namespace.name_of(conn, agent.project_id)}"
            items.append(
                Item(
                    kind="chat",
                    at=row.at,
                    record=row.n,
                    project_id=agent.project_id,
                    actor_membership=agent.id,
                    title=_cut(where.say("chat", who=handle, chat=handle)),
                    target={"type": "conversation", "id": agent.agent_id},
                    url=_url(where, f"{home}/chat/{agent.agent_id}"),
                    read=row.read_at is not None
                    or seq <= outside_chat.mark(conn, agent.id, agent.agent_id),
                    member=False,
                    record_type=row.type,
                )
            )
        elif row.type == "mail_disabled":
            # Listed and counted while the address stays disabled, however old, one item
            # per human (the newest record), and read once the address is set again and
            # verified, or removed (§18.1, §18.7); no read mark closes it (§18.3).
            disabled = row.n in open_records
            if not disabled and row.at < now - WINDOW:
                continue
            items.append(
                Item(
                    kind="inbox",
                    at=row.at,
                    record=row.n,
                    title=_cut(where.say("mail_disabled", address=data.get("address"))),
                    target={"type": "settings", "id": "notifications"},
                    url=_url(where, "/account/notifications"),
                    read=not disabled,
                    record_type=row.type,
                    open=disabled,
                )
            )
    return items


@dataclass
class _SecurityNames:
    """What the items of the security events of a project in one batch of records need,
    read once for the batch (`of`): whether each still reaches the human
    (`security_events.Recipients`), and the projects', runners', agents' and humans' names."""

    recipients: Any
    projects: dict[str, str]  # project id → display name
    full_names: dict[str, str]  # project id → full name, for a route
    runners: dict[str, str]  # runner id → name
    handles: dict[str, str]  # agent id → handle
    humans: dict[str, str]  # human id → display name

    @classmethod
    def of(cls, conn: Connection, where: Scope, rows: Sequence[Any]) -> _SecurityNames | None:
        from maity_hub.notifications import security_events

        found = [
            (row.type, row.data if isinstance(row.data, dict) else {})
            for row in rows
            if row.type in records.PROJECT_SECURITY
        ]
        if not found:
            return None  # no statement for a batch without one
        recipients = security_events.Recipients(conn, where.human_id, found)
        projects: set[str] = set()
        routed: set[str] = set()
        runners: set[str] = set()
        agents: set[str] = set()
        humans: set[str] = set()
        for kind, data in found:
            for key, into in (("project_id", projects), ("runner_id", runners)):
                if isinstance(data.get(key), str):
                    into.add(data[key])
            for key in ("agent_id", "actor"):
                if isinstance(data.get(key), str):
                    agents.add(data[key])
            if kind in (security_events.TRUST_RAISED, security_events.POLICY_BY_AGENT):
                routed.add(str(data.get("project_id")))
            member = str(data.get("member_id") or "")
            if kind == security_events.TRUST_RAISED:
                (agents if member.startswith("agt-") else humans).add(member)
        return cls(
            recipients,
            _column_by_id(conn, t.project.c.name, projects),
            namespace.full_names(conn, sorted(routed)) if routed else {},
            _column_by_id(conn, t.runner.c.name, runners),
            _column_by_id(conn, t.agent_profile.c.handle, agents),
            _column_by_id(conn, t.human.c.display_name, humans),
        )

    def handle(self, agent_id: str) -> str:
        """`_handle`, from what was read."""
        return str(self.handles.get(agent_id) or agent_id)

    def principal(self, principal: str) -> str:
        """`_principal_name` of a member whose trust was raised, from what was read."""
        if principal.startswith("hum-"):
            return str(self.humans.get(principal) or principal)
        return f"{self.handles.get(principal) or principal} (agent)"


def _column_by_id(conn: Connection, column: Any, ids: set[str]) -> dict[str, Any]:
    """id → `column` of the rows of its table with these ids, a row not found left out."""
    table = column.table
    found: dict[str, Any] = {}
    for part in chunks(sorted(ids)):
        found.update(conn.execute(select(table.c.id, column).where(table.c.id.in_(part))).all())
    return found


def _project_security_item(
    look: _SecurityNames, where: Scope, row: Any, data: dict[str, Any]
) -> Item | None:
    """The `security` item of a security event of a project (§18.1): listed only while the
    human still is what made them a recipient, the names read now, never a value."""
    from maity_hub.notifications import security_events

    if not look.recipients.still_for(row.type, data):
        return None
    project_id = data.get("project_id")
    project_name = None
    if isinstance(project_id, str):
        project_name = look.projects.get(project_id)
        if project_name is None:
            return None  # the project is gone, and with it what the item named
    runner_id = data.get("runner_id")
    runner_name = look.runners.get(runner_id) if isinstance(runner_id, str) else None
    agent_id = data.get("agent_id")
    agent = look.handle(agent_id) if isinstance(agent_id, str) else None
    target: dict[str, str] = (
        {"type": "agents", "id": agent_id} if isinstance(agent_id, str) else {"type": "agents"}
    )
    route = f"/agents/{agent_id}" if isinstance(agent_id, str) else "/agents"
    if row.type == security_events.LEAKED and not agent_id:
        title = where.say("leaked_runner", runner=runner_name or runner_id)
        target, route = {"type": "runner", "id": str(runner_id)}, "/runners"
    elif row.type == security_events.LEAKED:
        title = where.say("leaked_agent", agent=agent)
    elif row.type == security_events.SANDBOX:
        title = where.say(
            "sandbox_off",
            agent=agent or data.get("placement_id"),
            runner=runner_name or runner_id or "-",
        )
    elif row.type == security_events.TRUST_RAISED:
        member = str(data.get("member_id") or "")
        name = look.handle(member) if member.startswith("agt-") else look.principal(member)
        title = where.say("trust_raised", member=name, trust=data.get("new"), project=project_name)
        target = {"type": "member", "id": member}
        route = f"/{look.full_names.get(str(project_id), str(project_id))}/team/{member}"
    else:
        named = data.get("fields")
        fields: list[Any] = named if isinstance(named, list) else []
        title = where.say(
            "policy_by_agent",
            agent=look.handle(str(data.get("actor"))),
            project=project_name,
            fields=", ".join(str(f) for f in fields) or "-",
        )
        target = {"type": "settings", "id": "policy"}
        route = f"/{look.full_names.get(str(project_id), str(project_id))}/settings"
    return Item(
        kind="security",
        at=row.at,
        record=row.n,
        project_id=project_id if isinstance(project_id, str) else None,
        title=_cut(title),
        target=target,
        url=_url(where, route),
        read=row.read_at is not None,
        member=isinstance(project_id, str) and where.membership(project_id) is not None,
        record_type=row.type,
    )


class RestrictedNotices:
    """Whether the human reads the event a `restricted_changed` notice names (§6.4, §18.1):
    on its private list and in the set at this read, the set resolved once per project. The
    bell and the export (`export._account_records`) read the notices through it."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self._in_set: dict[str, bool] = {}

    def reads(self, mine: Membership, seq: Any) -> bool:
        from maity_hub import restricted

        if not isinstance(seq, int) or isinstance(seq, bool):
            return False
        project_id = mine.project.id
        if project_id not in self._in_set:
            self._in_set[project_id] = mine.id in restricted.resolve(self.conn, mine.project)
        if not self._in_set[project_id]:
            return False
        listed = self.conn.execute(
            select(t.restricted_event_list.c.seq).where(
                t.restricted_event_list.c.seq == seq,
                t.restricted_event_list.c.membership_id == mine.id,
            )
        ).first()
        return listed is not None


# --- views ---------------------------------------------------------------------------


def view(
    conn: Connection, where: Scope, item: Item, seen: dict[Any, Any] | None = None
) -> dict[str, Any]:
    """`seen` holds what the items of one answer share, the project and the actor, so a
    page of twenty reads each once."""
    seen = {} if seen is None else seen
    project = None
    if item.project_id is not None:
        if ("project", item.project_id) not in seen:
            row = conn.execute(
                select(t.project.c.slug, t.project.c.name).where(t.project.c.id == item.project_id)
            ).one()
            full_name = namespace.name_of(conn, item.project_id)
            seen["project", item.project_id] = {
                "slug": row.slug,
                "full_name": full_name,
                "name": row.name,
            }
        project = dict(seen["project", item.project_id])
        if item.record_type in ("personal_request_created", records.OUTSIDE_CHAT):
            project["member"] = item.member
    answer: dict[str, Any] = {
        "id": item.id,
        **({"seq": item.seq} if item.seq is not None else {"record": f"acr-{item.record}"}),
        "kind": item.kind,
        "at": clock.rfc3339(item.at),
        "project": project,
        "actor": _shared_actor(conn, item.actor_membership, seen),
        "title": None if item.redacted else item.title,
        "target": item.target,
        "url": item.url,
        "read": item.read,
        "redacted": item.redacted,
    }
    return answer


def _shared_actor(
    conn: Connection, membership_id: int | None, seen: dict[Any, Any]
) -> dict[str, Any] | None:
    if ("actor", membership_id) not in seen:
        seen["actor", membership_id] = _actor(conn, membership_id)
    found: dict[str, Any] | None = seen["actor", membership_id]
    return None if found is None else dict(found)


def _inviter_names(conn: Connection, human_ids: set[str]) -> dict[str, str]:
    """The display names of the humans who invite to an organisation, in one statement:
    "Deleted account" for one who deleted theirs (§2.9). A request the hub files on nobody's
    behalf has no inviter, its caller says "Maity"."""
    if not human_ids:
        return {}
    rows = conn.execute(
        select(t.human.c.id, t.human.c.display_name, t.human.c.deleted_at).where(
            t.human.c.id.in_(human_ids)
        )
    ).all()
    return {
        row.id: str(deleted_person()["display_name"]) if deleted(row) else str(row.display_name)
        for row in rows
    }


def _actor(conn: Connection, membership_id: int | None) -> dict[str, Any] | None:
    if membership_id is None:
        return None
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).first()
    if row is None:
        return None
    principal = row.human_id or row.agent_id
    return {
        "member_id": principal,
        "display_name": _name(conn, membership_id),
        "avatar_url": avatars.urls(conn, [principal])[principal],
    }


class Lookup:
    """What classifying a batch of one project's event rows reads, each kind in one query
    for the whole batch instead of one per row: the requests the rows name, the
    memberships behind the actors, and the profiles and humans behind them. Every answer
    equals the single lookup's below; an id the batch did not name falls back to it."""

    def __init__(self, conn: Connection, mine: Membership, rows: list[Any]) -> None:
        self.conn = conn
        self.mine = mine
        # The dashboard's address of the project is `/<owner>/<slug>` (§6.25, §16.11).
        self.home = f"/{namespace.full_name(conn, mine.project)}"
        self.request_ids = {r.subject_id for r in rows if r.kind in REQUEST_EVENTS and r.subject_id}
        self.requests = _by_id(conn, t.request, self.request_ids)
        self.member_ids = {r.actor_membership for r in rows if r.actor_membership is not None}
        self.members = {
            row.id: (row.human_id, row.agent_id)
            for row in (
                conn.execute(
                    select(
                        t.membership.c.id, t.membership.c.human_id, t.membership.c.agent_id
                    ).where(t.membership.c.id.in_(self.member_ids))
                ).all()
                if self.member_ids
                else []
            )
        }
        principals = {h or a for h, a in self.members.values() if h or a}
        self.conversation_ids = {r.conversation_id for r in rows if r.conversation_id is not None}
        self._rooms: dict[str, str] | None = None
        self._stays: dict[str, int] | None = None
        principals |= self.conversation_ids
        self.human_ids = {p for p in principals if p.startswith("hum-")}
        self.agent_ids = principals - self.human_ids
        self.humans = dict(
            conn.execute(
                select(t.human.c.id, t.human.c.display_name).where(t.human.c.id.in_(self.human_ids))
            ).all()
            if self.human_ids
            else []
        )
        self.handles = dict(
            conn.execute(
                select(t.agent_profile.c.id, t.agent_profile.c.handle).where(
                    t.agent_profile.c.id.in_(self.agent_ids)
                )
            ).all()
            if self.agent_ids
            else []
        )

    def _group_chats(self) -> None:
        """The batch's group chats, read once: their names, and the member's stays in them."""
        if self._rooms is not None:
            return
        ids = {c for c in self.conversation_ids if c.startswith("cnv-")}
        self._rooms, self._stays = {}, {}
        if not ids:
            return
        for found, title in self.conn.execute(
            select(t.conversation.c.id, t.conversation.c.title).where(t.conversation.c.id.in_(ids))
        ):
            self._rooms[found] = str(title or found)
        for found, window in self.conn.execute(
            select(
                t.conversation_participant.c.conversation_id,
                t.conversation_participant.c.window_after,
            ).where(
                t.conversation_participant.c.conversation_id.in_(ids),
                t.conversation_participant.c.membership_id == self.mine.id,
                t.conversation_participant.c.here.is_(True),
            )
        ):
            self._stays[found] = window

    def room(self, conversation_id: str) -> str | None:
        """A group chat's name (its title, else its id); None for a direct chat (§9.2)."""
        if not conversation_id.startswith("cnv-"):
            return None
        self._group_chats()
        assert self._rooms is not None
        return self._rooms.get(conversation_id, conversation_id)

    def inside(self, row: Any) -> bool:
        """The member is a participant of the group chat now, and the message falls into
        their current stay; an observer, who only reads along, never is (§9.2)."""
        self._group_chats()
        assert self._stays is not None
        window = self._stays.get(row.conversation_id)
        return window is not None and row.seq > window

    def request(self, request_id: str | None) -> Any:
        if request_id is None or request_id not in self.request_ids:
            return _request(self.conn, request_id)
        return self.requests.get(request_id)

    def name(self, membership_id: int | None) -> str:
        if membership_id not in self.member_ids:
            return _name(self.conn, membership_id)
        found = self.members.get(membership_id)
        if found is None:
            return "someone"
        human_id, agent_id = found
        return self.principal_name(human_id or agent_id)

    def principal_name(self, principal: str | None) -> str:
        if principal is None:
            return "someone"
        if principal.startswith("hum-"):
            if principal not in self.human_ids:
                return _principal_name(self.conn, principal)
            return str(self.humans.get(principal) or principal)
        if principal not in self.agent_ids:
            return _principal_name(self.conn, principal)
        return f"{self.handles.get(principal) or principal} (agent)"

    def handle(self, agent_id: str) -> str:
        if agent_id not in self.agent_ids:
            return handles.of_agent(self.conn, agent_id) or agent_id
        return str(self.handles.get(agent_id) or agent_id)


def _by_id(conn: Connection, table: Any, ids: set[str]) -> dict[str, Any]:
    if not ids:
        return {}
    return {row.id: row for row in conn.execute(select(table).where(table.c.id.in_(ids))).all()}


# --- small lookups -------------------------------------------------------------------


def _request(conn: Connection, request_id: str | None) -> Any:
    if request_id is None:
        return None
    return conn.execute(select(t.request).where(t.request.c.id == request_id)).first()


def actor_name(conn: Connection, membership_id: int | None) -> str:
    """A member's display name, an agent's handle marked `(agent)`."""
    return _name(conn, membership_id)


def _name(conn: Connection, membership_id: int | None) -> str:
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).first()
    if row is None:
        return "someone"
    return _principal_name(conn, row.human_id or row.agent_id)


def _member_names(conn: Connection, membership_ids: set[int]) -> dict[int, str]:
    """`_name` for many members in three statements; a member not found is left out, and
    its caller says "someone" as `_name` does."""
    if not membership_ids:
        return {}
    members = conn.execute(
        select(t.membership.c.id, t.membership.c.human_id, t.membership.c.agent_id).where(
            t.membership.c.id.in_(membership_ids)
        )
    ).all()
    humans = {m.human_id for m in members if m.human_id}
    agents = {m.agent_id for m in members if m.agent_id}
    human_names = dict(
        conn.execute(
            select(t.human.c.id, t.human.c.display_name).where(t.human.c.id.in_(humans))
        ).all()
        if humans
        else []
    )
    agent_handles = dict(
        conn.execute(
            select(t.agent_profile.c.id, t.agent_profile.c.handle).where(
                t.agent_profile.c.id.in_(agents)
            )
        ).all()
        if agents
        else []
    )
    found: dict[int, str] = {}
    for m in members:
        if m.human_id:
            found[m.id] = str(human_names.get(m.human_id) or m.human_id)
        elif m.agent_id:
            found[m.id] = f"{agent_handles.get(m.agent_id) or m.agent_id} (agent)"
        else:
            found[m.id] = "someone"
    return found


def _principal_name(conn: Connection, principal: str | None) -> str:
    if principal is None:
        return "someone"
    if principal.startswith("hum-"):
        name = conn.execute(
            select(t.human.c.display_name).where(t.human.c.id == principal)
        ).scalar()
        return str(name or principal)
    handle = conn.execute(
        select(t.agent_profile.c.handle).where(t.agent_profile.c.id == principal)
    ).scalar()
    return f"{handle or principal} (agent)"


def _chat_marks(conn: Connection, mine: Membership) -> dict[str, int]:
    from maity_hub import outside_chat

    found = {
        row.conversation_id: int(row.last_seq)
        for row in conn.execute(
            select(t.conversation_read).where(t.conversation_read.c.reader == mine.id)
        ).all()
    }
    # The chat of an agent of theirs with trust `outside`: the mark on its membership (§9.1).
    for (_, conversation_id), seq in outside_chat.owner_marks(
        conn, mine.principal_id, [mine.project.id]
    ).items():
        found[conversation_id] = seq
    return found


def _url(where: Scope, route: str) -> str:
    return f"{where.public_url}{route}"


def _cut(text: str) -> str:
    """Text only, at most 200 characters (§18.2), on one line: every title is built through
    here from the catalog's words and stored names and titles (a display name, a project's
    name, a request's or card's title), so `plain_line` folds each stored part that holds a
    character the plain-text rule refuses (§1.7.1); the catalog's words hold none."""
    flat = " ".join(plain_line(text).split())
    return flat if len(flat) <= TITLE_MAX else flat[: TITLE_MAX - 1] + "…"
