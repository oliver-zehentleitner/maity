"""`GET /me/notifications` and `POST /me/notifications/read` (docs/api.md §18.2, §18.3):
the counts, the items, positions and read marks, all from one snapshot."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, NamedTuple

from sqlalchemy import Connection, and_, case, false, func, insert, or_, select, true, update
from sqlalchemy.dialects import postgresql, sqlite

from maity_hub import (
    claim_requests,
    clock,
    conversation_list,
    events,
    namespace,
    outside_chat,
    wakeups,
)
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.inbox import open_requests
from maity_hub.notifications import items as derived
from maity_hub.notifications import records
from maity_hub.notifications.items import EVENT_KINDS, REQUEST_EVENTS, Item, Scope
from maity_hub.notifications.positions import Position
from maity_hub.scopes import OUTSIDE

COUNTED = ("inbox", "chat", "mention")


# --- counts --------------------------------------------------------------------------


def counts(
    conn: Connection,
    where: Scope,
    found: list[Item],
    confirming: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """§18.2: `inbox` from open requests, the waiting claim requests the human confirms and
    the open inbox records, `chat` from the
    chats' own unread (`conversation_list.unread_chats`, the number of the chat list),
    `mention` and `security` from unread items; `total` is what asks for the human. The
    keys are exactly these five. `confirming`: the projects where the human confirms, as
    `claim_requests.confirming_ids` observed them for the stamp of the same answer
    (`look`); without it the counts look themselves."""
    by_project: dict[str, dict[str, Any]] = {}
    chats = conversation_list.unread_chats(conn, where.memberships, where.human_id)
    for mine in where.memberships:
        entry = dict.fromkeys(COUNTED, 0)
        entry["inbox"] = open_requests(conn, mine.id)
        entry["chat"] = chats[mine.project.id]
        by_project[mine.project.id] = {"member": True, **entry}
    # The direct chat of an agent of theirs with trust `outside` in a project they are no
    # member of (§9.1, §18.2): the number `GET /me/conversations` adds to its totals too.
    for project_id, unread in outside_chat.unread_by_project(conn, where.human_id).items():
        entry = by_project.setdefault(project_id, {"member": False, **dict.fromkeys(COUNTED, 0)})
        entry["chat"] += unread
    # The waiting claim requests the human confirms (§6.5, §18.1): the count of the list
    # `GET /claim-requests` gives, by its own rule, one grouped count; a confirming project is
    # one of these memberships. Given the observation of the answer's stamp, the counts take
    # it: a seat's standing in follows the clock, and a second look could see the grace run
    # out where the stamp did not, leaving a held read to its deadline (tsk-xgpebf72w2bc).
    if confirming is None:
        confirmed = [p.id for p in claim_requests.confirms_in(conn, where.memberships)]
    else:
        confirmed = [p for p in confirming if by_project.get(p, {}).get("member")]
    if confirmed:
        for project_id, waiting in claim_requests.waiting_counts(
            conn, confirmed, where.human_id
        ).items():
            by_project[project_id]["inbox"] += waiting
    loose = 0
    for project_id, open_count, outside_asks in _open_personal(conn, where.human_id):
        if project_id is None:  # an organisation's invitation: no project's count
            loose += open_count
            continue
        entry = by_project.setdefault(project_id, {"member": False, **dict.fromkeys(COUNTED, 0)})
        if entry["member"]:
            entry["inbox"] += open_count
            continue
        # A project they are no member of: its entry counts what its dashed tab's Inbox lists, the
        # asks of their agents there with trust `outside` that they read among its members (§7,
        # "An outside asker"); the rest of its personal requests counts in `counts.inbox` alone,
        # as one with no project does.
        entry["inbox"] += int(outside_asks or 0)
        loose += open_count - int(outside_asks or 0)
    for item in found:
        if item.read or item.kind != "mention" or item.project_id is None:
            continue
        if item.project_id in by_project:
            by_project[item.project_id][item.kind] += 1
    total = dict.fromkeys((*COUNTED, "security"), 0)
    shown: dict[str, Any] = {}
    slugs = namespace.full_names(conn, by_project)  # keyed on full names (§6.25, §18)
    for project_id, entry in by_project.items():
        for kind in COUNTED:
            total[kind] += entry[kind]
        entry["total"] = entry["inbox"] + entry["chat"] + entry["mention"]
        if not entry["member"]:
            entry = {
                "member": False,
                "inbox": entry["inbox"],
                "chat": entry["chat"],
                "total": entry["inbox"] + entry["chat"],
            }
        if any(entry.get(kind) for kind in COUNTED):
            shown[slugs[project_id]] = entry
    for item in found:
        if not item.read and item.kind == "security":
            total["security"] += 1
        # A pending registration or a disabled address: belongs to no project, counts
        # until its matter is closed, not until it is read (§18.1).
        if item.kind == "inbox" and item.open:
            total["inbox"] += 1
    total["inbox"] += loose
    total["total"] = total["inbox"] + total["chat"] + total["mention"]
    return {"counts": total, "by_project": shown}


def _open_personal(conn: Connection, human_id: str) -> list[Any]:
    """`(project_id, count, outside_asks)` of the human's open personal requests, counted in
    SQL: `outside_asks` the rows the project's dashed tab lists in its Inbox (js/inbox.js
    `outsideAsk`, §18.2), by one rule for both: an ask in the shape `inbox.outside_ask` reads,
    asked by a membership of the profile it is addressed to (`to_profile`), whose CURRENT
    membership in the project has trust `outside` and is one the outsider reads among the
    members (`routes.members.outside_shown`: `public_members.agent_shown`, its owner, this
    human, served), the profile theirs now. So an isolated or held agent's ask counts in
    `counts.inbox` alone, as its tab lists it not, and the ask of a membership since removed
    counts again once the profile joined again, as its tab lists it again by the profile
    (tsk-7bdmppqfma8r). The shape is restated here: a change there is a change here."""
    from maity_hub import public_members, public_people

    c = t.request.c
    asker = t.membership.alias("asker")
    now = t.membership.alias("now")
    agent = t.agent_profile.c
    human = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    outside_ask = and_(
        # The owner's account served: else the members the outsider reads name no agent of theirs.
        true() if public_people.served(conn, human) else false(),
        c.filed_by.is_(None),
        c.to_kind == "profile_owner",
        asker.c.agent_id == c.to_profile,
        now.c.trust == OUTSIDE,
        public_members.agent_shown(now.c, c.to_profile),
        agent.owner_id == human_id,
        c.on_behalf_of.is_(None),
        c.proposal.is_(None),
        c.placement_id.is_(None),
        c.org_id.is_(None),
        c.takeover_id.is_(None),
        c.claim_notice.is_(None),
        c.claim_request_id.is_(None),
    )
    # No join multiplies a request: `asker` and the profile by their keys, `now` by the
    # unique (project_id, agent_id, active), which holds one active membership per profile and
    # project (a removed one's `active` is NULL).
    joined = (
        t.request.outerjoin(asker, asker.c.id == c.asked_by)
        .outerjoin(
            now,
            and_(
                now.c.agent_id == c.to_profile,
                now.c.project_id == c.project_id,
                now.c.active.is_(True),
            ),
        )
        .outerjoin(t.agent_profile, agent.id == c.to_profile)
    )
    return list(
        conn.execute(
            select(c.project_id, func.count(), func.sum(case((outside_ask, 1), else_=0)))
            .select_from(joined)
            .where(c.personal.is_(True), c.to_human == human_id, c.status == "open")
            .group_by(c.project_id)
        ).all()
    )


# --- positions -----------------------------------------------------------------------

# The kinds a held long-poll's look passes over as quiet besides the item kinds it filters
# (`quietly_moved`): an agent's own work on cards, notes, sessions and probes, which changes no
# relation `items.derive_page` reads. Every other kind (a cover starting or ending, a claim, a
# membership's role or trust, a chat's participants, and any kind added later) is not quiet:
# the derive judges older rows with the relations of now, so such a row may make an item of a
# row below the seen head (review of #1623).
QUIET_KINDS = frozenset(
    {
        *events.CARD_KINDS,
        *events.NOTE_KINDS,
        "task_checkpoint",
        "placement_reported",
        "probe_observed",
        "link_observed",
        "session_started",
        "session_paused",
        "session_model_changed",
    }
)


def stamp(
    conn: Connection, human_id: str, confirming: tuple[str, ...] | None = None
) -> tuple[Any, ...]:
    """A few aggregate reads that change whenever a notifications answer could: the
    human's memberships, each project's highest `seq` among the kinds that make items,
    the account records and their read marks, the event items' read marks, the
    chats' marks, the projects' claim requests and the projects where the human confirms
    them. A held long-poll compares it before it
    derives everything again (§18.2), read with the rest in one statement (`look`, which
    reads the same parts: a change here is a change there, and `tests/test_bell_statements.py`
    compares the two). `confirming`: that last part as the caller observed it
    for its counts (`claim_requests.confirming_ids`), else read here. A pending registration's
    decision moves no record and no event, and is not a new item: the counts take it at
    the next answer."""
    members = sorted(
        conn.execute(
            select(t.membership.c.id, t.membership.c.project_id).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            )
        ).all()
    )
    project_ids = [project_id for _, project_id in members]
    heads = (
        sorted(
            conn.execute(
                select(t.event.c.project_id, func.max(t.event.c.seq))
                # Only the kinds that can make an item (§18.1): a card's or a placement's
                # churn moves no notification, so it wakes no held long-poll either.
                .where(
                    t.event.c.project_id.in_(project_ids), t.event.c.kind.in_(EVENT_KINDS)
                ).group_by(t.event.c.project_id)
            ).all()
        )
        if project_ids
        else []
    )
    records = conn.execute(
        select(func.max(t.account_record.c.n), func.count(t.account_record.c.read_at)).where(
            t.account_record.c.human_id == human_id
        )
    ).one()
    reads = conn.execute(
        select(func.count(), func.max(t.notification_read.c.seq)).where(
            t.notification_read.c.human_id == human_id
        )
    ).one()
    # The chat marks: the human's own, and their mark of each chat with an agent of theirs with
    # trust `outside`, held on the agent's membership, member or not (§9.1).
    r = t.conversation_read.c
    readers: list[Any] = [r.reader.in_([member_id for member_id, _ in members])] if members else []
    readers += [
        and_(r.reader == agent.id, r.conversation_id == agent.agent_id)
        for agent in outside_chat.owned(conn, human_id)
    ]
    chats = (
        conn.execute(select(func.count(), func.sum(r.last_seq)).where(or_(*readers))).one()
        if readers
        else (0, None)
    )
    # The claim requests of the human's projects, filed and still waiting: a filing moves the
    # first, every settlement (a confirm's `task_claimed`, every `claim_declined`, the sweep's
    # declines) the second, so `counts.inbox` drops at once (§18.2). A head of those kinds
    # would move with every agent's own claim, a quiet kind (`QUIET_KINDS`).
    c = t.claim_request.c
    claims = (
        conn.execute(
            select(func.count(), func.count(c.pending)).where(c.project_id.in_(project_ids))
        ).one()
        if project_ids
        else (0, 0)
    )
    # Who confirms them: the projects where the human confirms now, by the rule of the count
    # (`claim_requests.confirming_ids`, the one `counts` asks through `confirms_in`). A promotion
    # or demotion, an isolation, a seat taken or lost or a substitute standing in moves the
    # count and no aggregate above; the seat's standing in moves no row at all (review A3131).
    if not project_ids:
        confirms: tuple[str, ...] = ()
    elif confirming is None:
        confirms = claim_requests.confirming_ids(conn, human_id)
    else:
        confirms = confirming
    return (
        tuple(members),
        tuple(heads),
        tuple(records),
        tuple(reads),
        tuple(chats),
        tuple(claims),
        confirms,
    )


class Look(NamedTuple):
    """What a held long-poll reads in one statement (`look`)."""

    session: Any  # the cookie session's `ended_at`, `expires_at`, `last_seen_at`; None if none
    stamp: tuple[Any, ...]  # `(stamp, tops)`, what the held loop compares between passes
    confirming: tuple[str, ...]  # `claim_requests.confirming_ids`, inside the stamp as well


def look(conn: Connection, session_hash: str, human_id: str) -> Look:
    """The cookie session, the held stamp and who confirms, in one statement: what a held
    long-poll compares between passes, and what each of its answers reads before it derives.

    The held stamp is `stamp`, its `confirms` part included, and each member project's highest
    `seq` of any kind, the position `quietly_moved` looks past. `stamp`'s aggregates are scalar
    subqueries; the memberships come as rows, outer-joined to the session's one row, each with
    its project and its project's two heads as correlated subqueries (the index's one-row
    lookup, as `head` reads them). Who confirms is `claim_requests.confirms_in` over those rows,
    the rule `confirming_ids` asks, so it costs a statement only for a project that names the
    human its coordinator substitute (`_seated`). Only a call with `wait` reads it; the mail pass
    stores `stamp` alone, which card churn does not move. The values are those of `stamp`, the
    positions' grouped read and `confirming_ids`, read in one snapshot (tsk-03bdryjrp9bt)."""
    from maity_hub.access import Membership

    s, e, p = t.human_session.c, t.event.c, t.project
    m = t.membership.c
    mine = t.membership.alias("mine")
    agent = t.membership.alias("agent")
    ar, nr, r, c = (
        t.account_record.c,
        t.notification_read.c,
        t.conversation_read.c,
        t.claim_request.c,
    )

    def scalar(*columns: Any, where: Any) -> Any:
        return [select(column).where(where).scalar_subquery() for column in columns]

    member_ids = select(mine.c.id).where(mine.c.human_id == human_id, mine.c.active.is_(True))
    project_ids = select(mine.c.project_id).where(
        mine.c.human_id == human_id, mine.c.active.is_(True)
    )
    record_n, record_read = scalar(
        func.max(ar.n), func.count(ar.read_at), where=ar.human_id == human_id
    )
    read_count, read_max = scalar(func.count(), func.max(nr.seq), where=nr.human_id == human_id)
    # The chat marks in two parts, added up below: the human's own (`reader` one of their
    # memberships), and their mark of the chat of each agent of theirs with trust `outside`,
    # held on the agent's membership, member of the project or not (`outside_chat.owned`,
    # §9.1), reached by a join from the human's agent profiles. The two never share a row: a
    # membership is a human's or an agent's (`one_principal`). Each part reads
    # `conversation_read` by its primary key; one condition with both under an OR, the second
    # a correlated EXISTS, scanned the whole table, every tenant's chats, twice a look (review
    # A3224).
    member_chats, member_chat_sum = scalar(
        func.count(), func.sum(r.last_seq), where=r.reader.in_(member_ids)
    )
    outside_marks = t.agent_profile.join(agent, agent.c.agent_id == t.agent_profile.c.id).join(
        t.conversation_read, and_(r.reader == agent.c.id, r.conversation_id == agent.c.agent_id)
    )
    outside_chats, outside_chat_sum = (
        select(column)
        .select_from(outside_marks)
        .where(
            t.agent_profile.c.owner_id == human_id,
            agent.c.active.is_(True),
            agent.c.trust == OUTSIDE,
        )
        .scalar_subquery()
        for column in (func.count(), func.sum(r.last_seq))
    )
    claim_count, claim_pending = scalar(
        func.count(), func.count(c.pending), where=c.project_id.in_(project_ids)
    )
    head = (
        select(func.max(e.seq))
        .where(e.project_id == m.project_id, e.kind.in_(EVENT_KINDS))
        .scalar_subquery()
    )
    top = select(func.max(e.seq)).where(e.project_id == m.project_id).scalar_subquery()
    rows = conn.execute(
        select(
            s.ended_at,
            s.expires_at,
            s.last_seen_at,
            record_n.label("record_n"),
            record_read.label("record_read"),
            read_count.label("read_count"),
            read_max.label("read_max"),
            member_chats.label("member_chats"),
            member_chat_sum.label("member_chat_sum"),
            outside_chats.label("outside_chats"),
            outside_chat_sum.label("outside_chat_sum"),
            claim_count.label("claim_count"),
            claim_pending.label("claim_pending"),
            head.label("head"),
            top.label("top"),
            *(column.label(f"m_{column.name}") for column in t.membership.c),
            *(column.label(f"p_{column.name}") for column in p.c),
        ).select_from(
            t.human_session.outerjoin(
                t.membership, and_(m.human_id == human_id, m.active.is_(True))
            ).outerjoin(p, p.c.id == m.project_id)
        )
        # The human's own session alone: a hash of another human's reads nothing (review A3224).
        .where(s.id_hash == session_hash, s.human_id == human_id)
    ).all()
    if not rows:
        return Look(None, (), ())
    first = rows[0]
    members = [row for row in rows if row.m_id is not None]
    memberships = [
        Membership(_part(row, "p_", p.c), _part(row, "m_", t.membership.c), "human")
        for row in members
        if row.p_id is not None
    ]
    confirms = tuple(
        sorted(project.id for project in claim_requests.confirms_in(conn, memberships))
    )
    found = (
        tuple(sorted((row.m_id, row.m_project_id) for row in members)),
        tuple(sorted({(row.m_project_id, row.head) for row in members if row.head is not None})),
        (first.record_n, first.record_read),
        (first.read_count, first.read_max),
        _chats(first),
        (first.claim_count, first.claim_pending),
        confirms,
    )
    tops = tuple(sorted({(row.m_project_id, row.top) for row in members if row.top is not None}))
    session = SimpleNamespace(
        ended_at=first.ended_at, expires_at=first.expires_at, last_seen_at=first.last_seen_at
    )
    return Look(session, (found, tops), confirms)


def _chats(row: Any) -> tuple[Any, Any]:
    """`stamp`'s `(count, sum)` of the chat marks out of `look`'s two parts: the sum is None
    when neither part has a row, as SQL's sum over no row."""
    sums = [part for part in (row.member_chat_sum, row.outside_chat_sum) if part is not None]
    return row.member_chats + row.outside_chats, sum(sums) if sums else None


def _part(row: Any, prefix: str, columns: Iterable[Any]) -> SimpleNamespace:
    """A membership or project row out of `look`'s joined one, by its own column names."""
    return SimpleNamespace(
        **{column.name: getattr(row, prefix + column.name) for column in columns}
    )


def quietly_moved(
    conn: Connection, human_id: str, seen: tuple[Any, ...], now: tuple[Any, ...]
) -> bool:
    """Whether a held stamp (`look`) moved by nothing but rows that can make no item of
    the human: the same memberships, account records and read marks, and in every member
    project only rows past the seen position, of any kind, that `items.derive_page` would leave
    out in SQL. A held long-poll then keeps holding with `now` as its stamp instead of deriving
    everything again (§18.2): agents writing to each other move the heads all the time and are
    no item of the human's (tsk-a5pxwgkgr73e).

    The look is a superset of the derive's own rows in the range: a request's event unless its
    request is personal or another member's alone (`may_concern_member`), a message only where its
    text may mention the human (`names`) or its audience names them in a chat (`addressed`),
    every other kind that makes items. Any row of a kind outside those and `QUIET_KINDS` makes
    the move not quiet: a change of a relation the derive reads with its state of now (a
    cover, a claim, a role) can make an item of an older row, in its own project or in another
    (a cover in one project, chatter in a second), which the next derive then finds, as it did
    before this look. The held loop calls it whenever the look's stamp, its positions included,
    moved (`routes.notifications`, `unchanged`), so a relation change that moves the positions
    alone is read when it is looked at, not left for a later move of a head or mark; a quiet
    move counts as unchanged and the new stamp is the one seen from then on.

    It reads one range per project whose position moved, `(seen position, new
    position]`: within a project `seq` follows commit order (`events.emit` inserts under
    `lock_project`), so no row below a visible position is still to commit, the argument the
    held events wait rests on (hub/context/events.md, 2263cf0a). The statement stops at its first
    row (`LIMIT 1`), but the range has no bound in rows: a long wait whose stamp does not move
    collects every row written meanwhile into the next look's."""
    (seen_stamp, seen_tops), (now_stamp, now_tops) = seen, now
    members = now_stamp[0]
    if members != seen_stamp[0] or now_stamp[2:] != seen_stamp[2:]:
        return False
    before = dict(seen_tops)
    after = dict(now_tops)
    if len(after) != len(now_tops) or any(
        after.get(project_id, -1) < floor for project_id, floor in before.items()
    ):
        return False
    member_of = {project_id: member_id for member_id, project_id in members}
    ranges = []
    for project_id, top in now_tops:
        floor = before.get(project_id, 0)
        if floor == top:
            continue
        if project_id not in member_of:  # cannot be: the positions are read for these memberships
            return False
        e = t.event.c
        ranges.append(
            and_(
                e.project_id == project_id,
                e.seq > floor,
                e.seq <= top,
                or_(
                    e.kind.notin_(REQUEST_EVENTS), derived.may_concern_member(member_of[project_id])
                ),
            )
        )
    if not ranges:
        return True
    e = t.event.c
    found = conn.execute(
        select(e.seq)
        .where(
            or_(*ranges),
            e.kind.notin_(QUIET_KINDS),
            or_(
                e.kind != "message",
                derived.names(human_id),
                and_(e.conversation_id.is_not(None), derived.addressed(human_id)),
            ),
        )
        .limit(1)
    ).first()
    return found is None


def head(conn: Connection, where: Scope) -> Position:
    """Per project its highest visible `seq`, 0 without events, for the account its highest
    record. One statement for every membership, each project's `max(seq)` a correlated
    subquery: it stays the index's one-row lookup per project, where a `GROUP BY project_id`
    reads every event row of the human's projects on SQLite and PostgreSQL
    (hub/context/notifications.md 1309e2d7)."""
    project_ids = [mine.project.id for mine in where.memberships]
    projects = dict.fromkeys(project_ids, 0)
    if project_ids:
        e = t.event.c
        top = (
            select(func.coalesce(func.max(e.seq), 0))
            .where(e.project_id == t.project.c.id)
            .scalar_subquery()
        )
        for project_id, seq in conn.execute(
            select(t.project.c.id, top).where(t.project.c.id.in_(project_ids))
        ).all():
            projects[project_id] = int(seq)
    account = int(
        conn.execute(
            select(func.coalesce(func.max(t.account_record.c.n), 0)).where(
                t.account_record.c.human_id == where.human_id
            )
        ).scalar_one()
    )
    return Position(projects, account)


def behind(item: Item, position: Position, where: Scope) -> bool:
    if item.seq is not None and item.project_id is not None:
        return position.covers_event(item.project_id, item.seq, where.joined_seq[item.project_id])
    return position.covers_record(item.record or 0)


def advanced(position: Position, listed: list[Item], where: Scope) -> Position:
    """`next_after` of a cut list: per component the highest number listed, or the
    component of `after` (raised to where the membership began); left projects drop."""
    projects = {
        mine.project.id: max(
            position.projects.get(mine.project.id, 0), where.joined_seq[mine.project.id]
        )
        for mine in where.memberships
    }
    account = position.account
    for item in listed:
        if item.seq is not None and item.project_id in projects:
            projects[item.project_id] = max(projects[item.project_id], item.seq)
        elif item.record is not None:
            account = max(account, item.record)
    return Position(projects, account)


def at_least(position: Position, floor: Position | None) -> Position:
    """No component is ever lower than in `after`."""
    if floor is None:
        return position
    return Position(
        {p: max(seq, floor.projects.get(p, 0)) for p, seq in position.projects.items()},
        max(position.account, floor.account),
    )


# --- the listing ---------------------------------------------------------------------


def cursor_of(item: Item) -> str:
    """The exact place of the last listed item: its `at` to the microsecond and the tie
    keys, so items that share a timestamp are neither skipped nor repeated."""
    raw = json.dumps([item.at.astimezone(UTC).isoformat(), item.order[1], item.order[2]])
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def older_than(cursor: str) -> tuple[datetime, int, int] | None:
    try:
        at, side, number = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        moment = datetime.fromisoformat(str(at))
        place = (moment, int(side), int(number))
    except (binascii.Error, ValueError, TypeError):
        return None
    if moment.utcoffset() != timedelta(0):
        return None  # a cursor this hub made is UTC
    return place


def select_items(
    found: list[Item], *, kinds: set[str] | None, projects: set[str] | None, unread: bool
) -> list[Item]:
    return [
        item
        for item in found
        if (kinds is None or item.kind in kinds)
        and (projects is None or item.project_id in projects)
        and not (unread and item.read)
    ]


# --- reading -------------------------------------------------------------------------


def mark(
    conn: Connection,
    where: Scope,
    found: list[Item],
    chosen: Iterable[Item],
    session: Any,
) -> list[dict[str, str]]:
    """Mark `chosen` read as this session may (§18.3): a chat item moves the chat's own
    mark, never backwards; a security item only from a session allowed to. Reading confirms
    nothing (§2.6.5). Returns the security items it left unread, each with its reason."""
    now = clock.now()
    seqs: list[int] = []
    skipped: list[dict[str, str]] = []
    for item in chosen:
        if item.read or item.record_type in records.INBOX:
            continue  # an open matter reads as read only once it is closed (§18.3)
        if item.kind == "security" and (reason := refusal(item, session)) is not None:
            skipped.append({"id": item.id, "reason": reason})
            continue
        if item.record is not None:
            conn.execute(
                update(t.account_record)
                .where(t.account_record.c.n == item.record, t.account_record.c.read_at.is_(None))
                .values(read_at=now, read_by=session.public_id)
            )
            if item.record_type == records.OUTSIDE_CHAT:
                _move_outside_mark(conn, where, item.record)
        elif item.target and item.target["type"] == "conversation":
            _move_chat_mark(conn, where, item)
        elif item.seq is not None:
            seqs.append(item.seq)
    if seqs:  # one statement; a mark that another wrote meanwhile is skipped, not an error
        conn.execute(
            ignoring_duplicates(conn, t.notification_read),
            [{"human_id": where.human_id, "seq": seq, "at": now} for seq in seqs],
        )
    wakeups.ring(conn, "bell", where.human_id)  # the human's other held bells look again
    return skipped


def ignoring_duplicates(conn: Connection, table: Any) -> Any:
    """`INSERT` that skips a row whose key exists, waiting for a concurrent writer of it
    first, on every database the hub runs on."""
    if conn.dialect.name == "postgresql":
        return postgresql.insert(table).on_conflict_do_nothing()
    if conn.dialect.name == "sqlite":
        return sqlite.insert(table).on_conflict_do_nothing()
    return insert(table).prefix_with("IGNORE")  # MariaDB / MySQL


# The security items that only an earlier session in good standing marks read (§18.3); the
# other security kinds any session of the human may. A new sign-in is no item at all.
GUARDED = ("email_address_changed",)


def refusal(item: Item, session: Any) -> str | None:
    """Why `session` may not mark the security `item` read, or None (§18.3): `not_earlier`
    when it was created after the address change, else `not_in_good_standing`."""
    if item.record_type not in GUARDED:
        return None
    since = item.at
    if not session.created_at < since:
        return "not_earlier"
    if not sessions.good_standing(session):
        return "not_in_good_standing"
    return None


def _move_chat_mark(conn: Connection, where: Scope, item: Item) -> None:
    mine = where.membership(item.project_id or "")
    if mine is None or item.seq is None or item.target is None:
        return
    conversation_id = item.target["id"]
    # The chat of an agent of theirs with trust `outside`: the mark on its membership (§9.1).
    reader = outside_chat.reader(conn, mine.project.id, where.human_id, conversation_id, mine.id)
    conversation_list.move_read_mark(conn, reader, conversation_id, item.seq)


def _move_outside_mark(conn: Connection, where: Scope, record: int) -> None:
    """An `outside_chat` item shares its conversation's read mark (§9.1, §18.3): marked read,
    it moves the owner's mark up to the message's `seq`, never back, so the chat's unread and
    the counts drop with it and an older item of the chat reads as read too."""
    data = conn.execute(
        select(t.account_record.c.data).where(
            t.account_record.c.n == record, t.account_record.c.human_id == where.human_id
        )
    ).scalar()
    seq = (data or {}).get("seq")
    agent = outside_chat.record_live(conn, where.human_id, data or {})
    if agent is None or not isinstance(seq, int) or isinstance(seq, bool):
        return
    conversation_list.move_read_mark(conn, agent.id, agent.agent_id, seq)
