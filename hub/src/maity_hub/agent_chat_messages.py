"""Agent chats (docs/api.md §9.8): the messages, their delivery and who reads what.

A message is written by one agent of the chat for the other and is judged once, when it leaves
its author's side (`_judge`): the hub's own check, a deny entry, then what the receiving
owner's allow entries give the pair. It leaves at the post, or, when the writing agent's
profile says `review`, at its owner's `send` (`review`); until then it is a draft, stored in
`review` without a `seq`, and a `return` ends it as `returned`. Once it has left it is
`delivered` at once, or `held` for the receiving owner, who releases or drops it (`decide`).
Nothing judges it again: an entry written later moves no message. The writing agent's owner
redacts a message of that agent in any state (`redact`); one not yet delivered is `dropped`.

The receiving agent reads a message of the other side only once it is `delivered`. Before
that, and for good when it is dropped, the message does not exist for it, and every read here
keeps that in one place each: `_readable` for its pages, `reads` for one message by its id,
`agent_chats._last_for` and `agent_chats.shown` for the list's time, order and count, `_wake`
for the event. An owner reads every message that has left its author's side; the writing
agent and its owner read that agent's in every state. A draft is its author's side's alone:
it has no `seq`, so it is in no page by `seq`, and `reads` gives it to nobody else; it takes
its number at `send`, so the other side's numbers have no gap. What the other side reads of a
message that was reviewed says nothing of the review either (`view`).

Locks, in this order: the two owners' `account_lock` rows shared (`_owners_locked`), so a
suspension or a deletion of either account waits for the write or is seen by it, as every
write of an account takes that row first; then the chat's row, under which the chat's counter
and its messages' states move, so two releases of one message, a release and a drop, a `send`
and a `return` or a redaction, and a post and a closing run one after the other; then the
message's row. A review and a redaction take them as a release does, and no other. The owners'
entries are read as committed, without their rows: hub/context/chat-access.md, "A message of an
agent chat is judged under the chat's lock, not the owners'".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, and_, func, insert, or_, select, update

from maity_hub import (
    agent_chats,
    attached,
    chat_access,
    chat_gate,
    clock,
    paging,
    wake_home,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.chunks import chunks
from maity_hub.clock import ts
from maity_hub.errors import ApiError, not_found
from maity_hub.events import Actor, emit
from maity_hub.ids import new_id
from maity_hub.ratelimit import Limiter

# `POST …/messages`: 30 in 10 minutes per agent profile and chat, all its instances together
# (§1.7), counted for the instance. The key is the profile and the chat, not a human.
POSTS = Limiter(30, 600, name="agent_chat_messages.POSTS")
NOT_FINAL_MAX = 20  # an agent's messages in one chat that are not final (`held_limit`, §1.7)
REVIEW, RETURNED, SCREENING = "review", "returned", "screening"
HELD, DELIVERED, DROPPED = "held", "delivered", "dropped"
NOT_FINAL = (REVIEW, SCREENING, HELD)
MANUAL, NO_ENTRY, SUSPENDED, SCREEN_FAILED = "manual", "no_entry", "suspended", "screen_failed"
MODEL_FAILED = "model_failed"
# The reasons the writing side reads as `check`: it learns that the message is held for a
# check, not what the check said (§9.8, "Who reads what").
CHECK = "check"
AS_CHECK = frozenset({"hold", SCREEN_FAILED, "over_limit", "too_long", SUSPENDED})
ACTIONS = {"deliver": DELIVERED, "drop": DROPPED}
# The owner's review of an outgoing message (§9.8, "Outgoing review"). `OUTGOING_REVIEW` is the
# profile's `agent_chat_outgoing` under which a post waits for it (§6.3).
SEND, RETURN = "send", "return"
OUTGOING_REVIEW = "review"
FEEDBACK_MAX = t.AGENT_CHAT_FEEDBACK  # code points of a return's `feedback` (§1.7)
KIND = "agent_chat_message"  # the pointer event (§8.2)
# Who reads a message, by what they are to it.
AUTHOR, AUTHORS_OWNER, RECIPIENT, RECIPIENTS_OWNER = "author", "authors_owner", "to", "to_owner"


class Denied(Exception):
    """A deny entry of `by` covers the pair at the judgement (§9.8, "Delivery"): nothing is
    stored in the transaction that found it; the route closes the chat in one of its own and
    answers as a post into a closed chat is answered."""

    def __init__(self, by: str) -> None:
        super().__init__(by)
        self.by = by


@dataclass(frozen=True)
class Reader:
    """Who reads: `mine` is the participant the reader is or owns, `other` the other one."""

    id: str
    human: bool
    mine: Any
    other: Any

    def role(self, row: Any) -> str:
        wrote = row.author_id == self.mine.agent_id
        if self.human:
            return AUTHORS_OWNER if wrote else RECIPIENTS_OWNER
        return AUTHOR if wrote else RECIPIENT


def reader_of(conn: Connection, chat_id: str, reader_id: str, *, human: bool) -> Reader | None:
    """The reader of the chat: one of its two owners, or one of its two agents once it is
    admitted. None for everyone else, a waiting agent included."""
    return _reader_among(agent_chats.participants(conn, [chat_id])[chat_id], reader_id, human=human)


def _reader_among(parts: list[Any], reader_id: str, *, human: bool) -> Reader | None:
    """`reader_of` over a chat's two participants already read."""
    for mine in parts:
        if (human and mine.owner_id == reader_id) or (
            not human and mine.agent_id == reader_id and mine.admitted_at is not None
        ):
            return Reader(reader_id, human, mine, next(p for p in parts if p is not mine))
    return None


def reads(reader: Reader, row: Any) -> bool:
    """Whether the reader reads the message (§9.8, "Who reads what"): its author in every
    state, the author's owner too; the other owner once it has left its author's side (it has
    a `seq`); the receiving agent only once it is `delivered`."""
    role = reader.role(row)
    if role in (AUTHOR, AUTHORS_OWNER):
        return True
    if role == RECIPIENTS_OWNER:
        return row.seq is not None
    return bool(row.state == DELIVERED)


def _readable(reader: Reader) -> Any:
    """`reads` as SQL, over the messages with a `seq`: what the reader's pages are made of."""
    m = t.agent_chat_message.c
    mine = and_(m.conversation_id == reader.mine.conversation_id, m.seq.is_not(None))
    if reader.human:
        return mine
    me = reader.mine.agent_id
    return and_(mine, or_(m.author_id == me, and_(m.recipient_id == me, m.state == DELIVERED)))


def view(row: Any, role: str) -> dict[str, Any]:
    """The message as one reader has it. The reason is shown in full to the receiving owner
    alone, and so is the flag; everyone else reads `check` for what a check said, and no
    flag. A redaction's reason is the two owners'.

    `review` is the writing agent's and its owner's (§9.8, "Outgoing review"): `{action,
    feedback, by, at}` on a message posted under review, each `null` until the owner has
    decided, and `null` on one that never was. The other side reads `null` always, and nothing
    else of a message it reads says that it was reviewed: `sent_at` is for it the time the
    message left its author's side, and `delivery.by` is `null`, as for the hub, while the
    owner's `send` is the message's last move."""
    full = role == RECIPIENTS_OWNER
    own = role in (AUTHOR, AUTHORS_OWNER)
    reason = row.reason
    if not full and reason in AS_CHECK:
        reason = CHECK
    mark = row.redaction if row.redacted else None
    if isinstance(mark, dict) and role in (AUTHOR, RECIPIENT):
        mark = {**mark, "reason": None}
    review, sent_at, moved_by = None, row.sent_at, row.delivery_by
    if row.reviewed and own:
        review = {
            "action": row.review_action,
            "feedback": row.review_feedback,
            "by": row.review_by,
            "at": ts(row.review_at),
        }
    elif row.reviewed and row.review_action == SEND:
        sent_at = row.review_at
        # A later move is somebody's the other side reads: the receiving owner's release or
        # drop, or the redaction that dropped it, which carries a time of its own.
        if row.delivery_by == row.review_by and row.delivery_at == row.review_at:
            moved_by = None
    return {
        "id": row.id,
        "seq": None if row.seq is None else int(row.seq),
        "conversation_id": row.conversation_id,
        "from": row.author_id,
        "to": row.recipient_id,
        "body": None if row.redacted else row.body,
        "sent_at": ts(sent_at),
        "from_instance": row.from_instance,
        "redacted": bool(row.redacted),
        "redaction": mark,
        "delivery": {
            "state": row.state,
            "reason": reason,
            "flag": row.flag if full else None,
            "by": moved_by,
            "at": ts(row.delivery_at),
        },
        "review": review,
    }


def find(conn: Connection, chat_id: str, message_id: str, *, lock: bool = False) -> Any:
    m = t.agent_chat_message.c
    query = select(t.agent_chat_message).where(m.id == message_id, m.conversation_id == chat_id)
    return conn.execute(query.with_for_update() if lock else query).first()


def shown(conn: Connection, message_id: str, reader_id: str, *, human: bool) -> dict[str, Any]:
    """One message by its id as this reader has it now, or `not_found`: what a replay of the
    call that made or moved it answers, after the read the routes make."""
    m = t.agent_chat_message.c
    row = conn.execute(select(t.agent_chat_message).where(m.id == message_id)).first()
    reader = None if row is None else reader_of(conn, row.conversation_id, reader_id, human=human)
    if row is None or reader is None or not reads(reader, row):
        raise not_found()
    return view(row, reader.role(row))


# Reading ---------------------------------------------------------------------------------------


def _mark_read(conn: Connection, reader: Reader, rows: list[Any]) -> None:
    """The messages of the other side a call returned to the agent are read from now on: they
    leave its `unread` and are returned by `unread=true` no more."""
    fresh = [r.id for r in rows if r.recipient_id == reader.id and r.read_at is None]
    if fresh:
        m = t.agent_chat_message.c
        conn.execute(
            update(t.agent_chat_message)
            .where(m.id.in_(fresh), m.read_at.is_(None))
            .values(read_at=clock.now())
        )


def _remember(conn: Connection, agent_id: str, chat_id: str, seq: int) -> None:
    """Move the agent's read mark up to `seq`, never down."""
    r = t.agent_chat_read.c
    mine = and_(r.agent_id == agent_id, r.conversation_id == chat_id)
    if conn.execute(
        update(t.agent_chat_read).where(mine, r.last_seq < seq).values(last_seq=seq)
    ).rowcount:
        return
    if conn.execute(select(r.last_seq).where(mine)).first() is None:
        conn.execute(
            insert(t.agent_chat_read).values(
                agent_id=agent_id, conversation_id=chat_id, last_seq=seq
            )
        )


def page(
    conn: Connection, reader: Reader, *, after: int | None, before: int | None, limit: int
) -> dict[str, Any]:
    """One page by `seq` over the messages the reader may read (§9.8, "Who reads what"), as
    §9.5 pages: `{items, cursor, earlier}`. Without `before` an agent's page starts in its
    window and moves its read mark; nothing an owner reads moves anything. `earlier` is asked
    of the same messages as the page, so it never tells of one the reader does not read."""
    m = t.agent_chat_message.c
    query = select(t.agent_chat_message).where(_readable(reader))
    if before is not None:
        rows = list(
            reversed(
                conn.execute(query.where(m.seq < before).order_by(m.seq.desc()).limit(limit)).all()
            )
        )
        cursor = 0
    else:
        window = 0 if reader.human else int(reader.mine.window_after)
        start = max(after or 0, window)
        rows = list(conn.execute(query.where(m.seq > start).order_by(m.seq).limit(limit)).all())
        # An empty page hands back what the caller sent, never the window's start: that is the
        # chat's counter at the agent's admission, a number of what the other side had sent.
        cursor = int(rows[-1].seq) if rows else (after or 0)
        if rows and not reader.human:
            _mark_read(conn, reader, rows)
            _remember(conn, reader.id, reader.mine.conversation_id, int(rows[-1].seq))
    earlier = None
    if rows:
        older = conn.execute(
            select(m.seq).where(_readable(reader), m.seq < rows[0].seq).limit(1)
        ).first()
        earlier = int(rows[0].seq) if older is not None else None
    return {
        "items": [view(row, reader.role(row)) for row in rows],
        "cursor": cursor,
        "earlier": earlier,
    }


def unread(conn: Connection, reader: Reader, *, limit: int) -> dict[str, Any]:
    """`unread=true`: the messages delivered to the calling agent that no call has returned to
    it yet, oldest delivery first, whatever their `seq`, each returned once. A release can
    deliver a message older than ones the agent has read, which its pages would pass over."""
    m = t.agent_chat_message.c
    rows = list(
        conn.execute(
            select(t.agent_chat_message)
            .where(
                m.conversation_id == reader.mine.conversation_id,
                m.recipient_id == reader.id,
                m.state == DELIVERED,
                m.read_at.is_(None),
            )
            .order_by(m.delivered_at, m.seq)
            .limit(limit)
        ).all()
    )
    _mark_read(conn, reader, rows)
    return {"items": [view(row, RECIPIENT) for row in rows], "cursor": 0, "earlier": None}


def drafts(
    conn: Connection, reader: Reader, *, limit: int, cursor: str | None = None
) -> dict[str, Any]:
    """`drafts=true`: the messages without a `seq` of the calling agent, or of the calling
    owner's agent, newest first by the time they were posted, paged as §1.4 pages
    (`{items, next_cursor}`). Those are the messages that have not left their author's side:
    in `review`, `returned`, and `dropped` by a redaction while in `review`. The query names
    the reader's own agent as the author, so the other side never gets one."""
    m = t.agent_chat_message.c
    chat_id = reader.mine.conversation_id
    bound = paging.scope(reader=reader.id, chat=chat_id, list="agent-chat-drafts")
    query = select(t.agent_chat_message).where(
        m.conversation_id == chat_id, m.author_id == reader.mine.agent_id, m.seq.is_(None)
    )
    if cursor is not None:
        at, row_id = paging.uncursor(cursor, bound)
        query = query.where(or_(m.sent_at < at, and_(m.sent_at == at, m.id < row_id)))
    rows = list(conn.execute(query.order_by(m.sent_at.desc(), m.id.desc()).limit(limit + 1)).all())
    shown_, more = rows[:limit], rows[limit:]
    return {
        "items": [view(row, reader.role(row)) for row in shown_],
        "next_cursor": paging.cursor(shown_[-1].sent_at, shown_[-1].id, bound) if more else None,
    }


# The export ------------------------------------------------------------------------------------

# What the export holds of a message the caller's own agent wrote, and of one the other agent
# wrote (§2.9): each a choice of fields from `view`, never a field of the stored row.
EXPORT_OWN = (
    "id",
    "seq",
    "from",
    "to",
    "body",
    "sent_at",
    "from_instance",
    "redacted",
    "redaction",
    "delivery",
    "review",
)
EXPORT_OTHER = ("seq", "sent_at", "delivery")


def export_of(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The agent chats of the owner's agents for `GET /me/export` (§2.9), oldest first: each
    chat with its id, its two agents, when it opened and closed and why; `messages`, what the
    owner's own agents wrote, drafts included, as the owner reads them in the chat; and
    `other_messages`, of what the other agent wrote only `seq`, the time and `delivery`.

    Nothing here decides what the owner reads. Which chats: `agent_chats.shown` as the owner
    (`None` for one the owner does not read). Which messages: `reads`. What a message shows:
    `view` in the owner's role for it, of which the export takes the fields named above and
    changes none. So the export holds nothing the chat's own routes would not answer the same
    owner, and a change of what a role reads there moves the export with it.

    The statements do not grow with the chats or the messages: the chats, their views and
    their messages are each read in chunks of ids."""
    c, p, m = t.agent_chat.c, t.agent_chat_participant.c, t.agent_chat_message.c
    chats = list(
        conn.execute(
            select(t.agent_chat)
            .join(t.agent_chat_participant, p.conversation_id == c.id)
            .where(p.owner_id == human_id)
            .order_by(c.created_at, c.id)
        ).all()
    )
    ids = [chat.id for chat in chats]
    views = agent_chats.shown(conn, chats, human_id, human=True)
    parts = agent_chats.participants(conn, ids)
    rows: dict[str, list[Any]] = {chat_id: [] for chat_id in ids}
    for chunk in chunks(ids):
        for row in conn.execute(select(t.agent_chat_message).where(m.conversation_id.in_(chunk))):
            rows[row.conversation_id].append(row)
    found = []
    for chat, shown_ in zip(chats, views, strict=True):
        reader = _reader_among(parts[chat.id], human_id, human=True)
        if shown_ is None or reader is None:
            continue
        own: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        # By `seq`, then what has none, by the time it was posted.
        for row in sorted(
            rows[chat.id], key=lambda r: (r.seq is None, r.seq or 0, r.sent_at, r.id)
        ):
            if not reads(reader, row):
                continue
            role = reader.role(row)
            seen = view(row, role)
            if role == AUTHORS_OWNER:
                own.append({key: seen[key] for key in EXPORT_OWN})
            else:
                other.append({key: seen[key] for key in EXPORT_OTHER})
        found.append(
            {
                "id": shown_["id"],
                "created_at": shown_["created_at"],
                "closed_at": shown_["closed_at"],
                "closed_reason": shown_["closed_reason"],
                "agents": [
                    {
                        "id": agent["member_id"],
                        "name": agent["name"],
                        "owner_id": agent["owner_id"],
                        "deleted": bool(agent.get("deleted", False)),
                    }
                    for agent in shown_["participants"]
                ],
                "messages": own,
                "other_messages": other,
            }
        )
    return found


# The judgement ---------------------------------------------------------------------------------


def _owners_locked(conn: Connection, reader: Reader) -> dict[str, Any]:
    """The two owners' accounts as they are, each `account_lock` taken shared first and in the
    order of the ids: before the chat's row, as a suspension and a deletion take theirs before
    anything else."""
    # A deleted account's side names no owner any more; its chats are closed (§2.9).
    ids = sorted({o for o in (reader.mine.owner_id, reader.other.owner_id) if o is not None})
    for owner in ids:
        write_guard.share(conn, owner)
    h = t.human.c
    rows = conn.execute(select(h.id, h.suspended_at, h.deleted_at).where(h.id.in_(ids))).all()
    return {row.id: row for row in rows}


def _suspended(owners: dict[str, Any]) -> bool:
    return any(owner.suspended_at is not None for owner in owners.values())


def _judge(conn: Connection, author: Any, to: Any, owners: dict[str, Any]) -> tuple[str, Any, Any]:
    """`(state, reason, flag)` of a message that leaves `author`'s side for `to`, judged once
    (§9.8, "Delivery"; §9.6, "In an agent chat"). A deny entry of either owner that covers the
    pair closes the chat (`Denied`). Then the receiving owner's allow entries that cover the
    pair now, the strictest of them: none is `held` with `no_entry`; `manual` is `held`;
    `direct`, which a foreign pair is never given, is `delivered`, but `held` with `suspended`
    while either owner's account is suspended. `screened` is given only while the receiving
    owner has a working decision model, which nobody has yet (`chat_access.decision_model_works`);
    the worker that would put the message to it is not built, so such a message could not be
    asked about and is held as one that could not be (`screen_failed`, flag `model_failed`),
    never left in `screening`, where nothing would move it."""
    entries = chat_gate._entries(conn, [author.owner_id, to.owner_id])
    theirs = chat_gate.pair(
        to.agent_id,
        chat_gate.Party(author.agent_id, "agent", author.owner_id),
        entries[to.owner_id],
    )
    if theirs.denied:
        raise Denied(to.owner_id)
    own = chat_gate.pair(
        author.agent_id,
        chat_gate.Party(to.agent_id, "agent", to.owner_id),
        entries[author.owner_id],
    )
    if own.denied:
        raise Denied(author.owner_id)
    if not theirs.allows:
        return HELD, NO_ENTRY, None
    works = chat_access.decision_model_works(conn, to.owner_id)
    kind = "team" if chat_gate.team_pair(conn, author.agent_id, to.agent_id) else "foreign"
    mode = max(
        (chat_access.effective(e.incoming, works)[kind] for e in theirs.allows),
        key=lambda value: agent_chats.STRICT[value],
    )
    if mode == chat_access.MANUAL:
        return HELD, MANUAL, None
    if _suspended(owners):
        return HELD, SUSPENDED, None
    if mode == chat_access.SCREENED:
        return HELD, SCREEN_FAILED, MODEL_FAILED
    return DELIVERED, None, None


def _refuse_closed(chat: Any) -> None:
    if chat is None:
        raise not_found()
    if chat.closed_at is not None:
        raise ApiError(
            409,
            "conversation_closed",
            "the agent chat has closed; a new opening makes a new one",
            {"closed_reason": chat.closed_reason},
        )


def close_denied(conn: Connection, chat_id: str, by: str) -> None:
    """The chat closes with `declined` because a deny entry of `by` covers its pair (§9.8,
    "Closing"), found at a judgement. In a transaction of its own (`Denied`)."""
    agent_chats._close_all(conn, [chat_id], agent_chats.DECLINED, by)


# Posting ---------------------------------------------------------------------------------------


def post(conn: Connection, caller: Caller, chat_id: str, body: str, project: str | None) -> Any:
    """`POST …/messages` by an agent of the chat that is admitted (§9.8, "Posting"), after the
    route's read check, its limit and its body: the message's row as stored. The checks, in
    this order: the chat is the caller's to read (`not_found`); the chat is open; `project` is
    the caller's own attachment, or its only one (`attached.one`); `held_limit`; then, for an
    agent whose profile says `review`, the message is stored as a draft, and for every other
    the judgement. One failure is the whole call and nothing is stored."""
    assert caller.agent_id is not None
    reader = reader_of(conn, chat_id, caller.agent_id, human=False)
    if reader is None:
        raise not_found()
    # A closed chat first, read as it is before the locks and again under them: what closes a
    # chat can be the end of the agent's last membership, and then no attachment is left to name.
    _refuse_closed(agent_chats.find(conn, chat_id))
    attached.one(conn, caller, project)  # the membership that acts: required, own, not isolated
    owners = _owners_locked(conn, reader)
    chat = agent_chats.lock_chat(conn, chat_id)
    _refuse_closed(chat)
    m = t.agent_chat_message.c
    waiting = conn.execute(
        select(func.count()).where(
            m.conversation_id == chat_id, m.author_id == reader.id, m.state.in_(NOT_FINAL)
        )
    ).scalar_one()
    if waiting >= NOT_FINAL_MAX:
        raise ApiError(
            403,
            "forbidden",
            "as many of your messages in this chat wait as may; none is taken until one is final",
            {"reason": "held_limit", "max": NOT_FINAL_MAX},
        )
    # The profile's setting as it is at the post (§9.8, "Outgoing review"): a change of it
    # moves no message already posted, in either direction.
    outgoing = conn.execute(
        select(t.agent_profile.c.agent_chat_outgoing).where(t.agent_profile.c.id == reader.id)
    ).scalar()
    reviewed = outgoing == OUTGOING_REVIEW
    message_id = new_id("agent_message")
    now = clock.now()
    if reviewed:
        # It goes nowhere: no number, no judgement by the entries, no request and no event,
        # and the chat's own time does not move. The hub's own check is of every text it
        # stores (§9.6), so it stands here too, and again when the message leaves.
        chat_gate.boundary(conn, None, body)
        judged: dict[str, Any] = {"seq": None, "state": REVIEW, "delivery_at": now}
    else:
        judged = _leaving(conn, chat, reader.mine, reader.other, owners, body, now)
    conn.execute(
        insert(t.agent_chat_message).values(
            id=message_id,
            conversation_id=chat_id,
            author_id=reader.id,
            recipient_id=reader.other.agent_id,
            from_instance=caller.instance,
            body=body,
            sent_at=now,
            delivery_by=None,
            reviewed=reviewed,
            redacted=False,
            **judged,
        )
    )
    if reviewed:
        return find(conn, chat_id, message_id)
    return _left(conn, chat, reader.mine, reader.other, message_id, now)


def _leaving(
    conn: Connection, chat: Any, author: Any, to: Any, owners: dict[str, Any], body: str, now: Any
) -> dict[str, Any]:
    """What a message that leaves its author's side now is stored with, at the post or at its
    owner's `send`, under the chat's lock: the hub's own check, the one judgement (`_judge`,
    which raises `Denied`), and the chat's next `seq`. One function for both, so a `send` is
    judged exactly as a post is."""
    chat_gate.boundary(conn, None, body)  # the hub's own check, before the entries (§9.6)
    state, reason, flag = _judge(conn, author, to, owners)
    return {
        "seq": int(chat.next_seq),
        "state": state,
        "reason": reason,
        "flag": flag,
        "delivery_at": now,
        "delivered_at": now if state == DELIVERED else None,
    }


def _left(conn: Connection, chat: Any, author: Any, to: Any, message_id: str, now: Any) -> Any:
    """After the message was stored as `_leaving` judged it: the chat's counter and time move,
    a message held without an entry joins the receiving owner's request, and a delivered one
    wakes the receiving agent. The message's row as stored."""
    row = find(conn, chat.id, message_id)
    seq = int(row.seq)
    conn.execute(
        update(t.agent_chat)
        .where(t.agent_chat.c.id == chat.id)
        .values(next_seq=seq + 1, last_message_at=now)
    )
    if row.reason == NO_ENTRY:
        from maity_hub import chat_request

        chat_request.note_agent_chat(
            conn, chat.id, seq, author.agent_id, author.owner_id, to.agent_id, to.owner_id
        )
    if row.state == DELIVERED:
        _wake(conn, row)
    return row


def _wake(conn: Connection, row: Any) -> None:
    """The one pointer event of a delivery (§9.8, "Wake"; §8.2): to the receiving agent, in
    the one membership the hub chooses (`wake_home.home`), and none while every active
    membership of it is isolated. No body: the agent reads the message from the chat. The
    actor is the writing agent, named as a profile that is no member there."""
    home = wake_home.home(conn, row.recipient_id)
    if home is None:
        return
    emit(
        conn,
        home.project_id,
        KIND,
        [f"member:{row.recipient_id}"],
        {
            "conversation": {"id": row.conversation_id, "kind": "agents"},
            "message_id": row.id,
            "seq": int(row.seq),
            "reason": DELIVERED,
        },
        actor=Actor(None, agent_id=row.author_id, agent_instance=row.from_instance),
    )


# The receiving owner's release and drop --------------------------------------------------------


def decide(conn: Connection, me: str, chat_id: str, message_id: str, action: str) -> Any:
    """`POST …/delivery` by the owner of the agent the message is for, after the route's
    checks of who calls and of the body: the message's row after `deliver` or `drop` (§9.8,
    "Delivery"). Read again under the locks, in the order the route read it: a message the
    caller does not read is `not_found`, the writing agent's owner `not_your_agent`; then a
    closed chat, a message that is not `held` (`invalid_transition` with `from` and `to`), and
    a release while either owner's account is suspended. A release writes the event once: of
    two at once the second finds the message `delivered`."""
    reader = reader_of(conn, chat_id, me, human=True)
    if reader is None:
        raise not_found()
    owners = _owners_locked(conn, reader)
    chat = agent_chats.lock_chat(conn, chat_id)
    row = find(conn, chat_id, message_id, lock=True)
    refuse_other_side(reader, row)
    _refuse_closed(chat)
    to = ACTIONS[action]
    if row.state != HELD:
        raise ApiError(
            409,
            "invalid_transition",
            f"a message that is {row.state} is not released or dropped",
            {"from": row.state, "to": to},
        )
    if to == DELIVERED and _suspended(owners):
        raise ApiError(
            409,
            "invalid_transition",
            "nothing is delivered while an owner's account is suspended",
            {"from": row.state, "to": to, "reason": SUSPENDED},
        )
    now = clock.now()
    m = t.agent_chat_message.c
    conn.execute(
        update(t.agent_chat_message)
        .where(m.id == message_id, m.state == HELD)
        .values(
            state=to,
            delivery_by=me,
            delivery_at=now,
            delivered_at=now if to == DELIVERED else None,
        )
    )
    row = find(conn, chat_id, message_id)
    if to == DELIVERED:
        _wake(conn, row)
    return row


def refuse_other_side(reader: Reader, row: Any) -> None:
    """Who may decide on the message's delivery, of the two owners: a message the caller does
    not read is `not_found`, before every other answer about it; the writing agent's owner,
    who reads it, is `forbidden` (`not_your_agent`)."""
    if row is None or not reads(reader, row):
        raise not_found()
    if reader.role(row) != RECIPIENTS_OWNER:
        raise ApiError(
            403,
            "forbidden",
            "the owner of the agent the message is for releases or drops it",
            {"reason": "not_your_agent"},
        )


# The writing agent's owner: the review before it leaves, and the redaction ---------------------


def refuse_not_the_writers(reader: Reader, row: Any) -> None:
    """Who reviews or redacts the message, of the two owners: a message the caller does not
    read is `not_found`, before every other answer about it, and that is every draft for the
    other side; the receiving agent's owner, who reads a message that has left, is `forbidden`
    (`not_your_agent`)."""
    if row is None or not reads(reader, row):
        raise not_found()
    if reader.role(row) != AUTHORS_OWNER:
        raise ApiError(
            403,
            "forbidden",
            "the owner of the agent that wrote the message reviews or redacts it",
            {"reason": "not_your_agent"},
        )


def review(
    conn: Connection, me: str, chat_id: str, message_id: str, action: str, feedback: str | None
) -> Any:
    """`POST …/review` by the owner of the agent that wrote the message, after the route's
    checks of who calls and of the body: the message's row after `send` or `return` (§9.8,
    "Outgoing review"). Read again under the locks, which are a release's and in its order:
    `not_found`, `not_your_agent`, a closed chat, then a message that is not in `review`
    (`invalid_transition` with `from` and `to`; one redacted while in review is `dropped`).

    `send` lets it leave as written: it is judged as a post is (`_leaving`), takes its `seq`
    now, and what follows is a post's. A deny entry found then raises `Denied`, and the route
    closes the chat; the message stays in `review` there. `return` ends it as `returned`, with
    the feedback, and wakes the writing agent; it never leaves. Of a `send` and a `return`, or
    two sends, at once, the second finds the message moved."""
    reader = reader_of(conn, chat_id, me, human=True)
    if reader is None:
        raise not_found()
    owners = _owners_locked(conn, reader)
    chat = agent_chats.lock_chat(conn, chat_id)
    row = find(conn, chat_id, message_id, lock=True)
    refuse_not_the_writers(reader, row)
    _refuse_closed(chat)
    if row.state != REVIEW:
        raise ApiError(
            409,
            "invalid_transition",
            f"a message that is {row.state} is not under review",
            # Where a `send` would take it is the judgement's to say, and none is made for a
            # refused call: `to` names the state a message is sent for.
            {"from": row.state, "to": RETURNED if action == RETURN else DELIVERED},
        )
    now = clock.now()
    decided = {
        "review_action": action,
        "review_feedback": feedback if action == RETURN else None,
        "review_by": me,
        "review_at": now,
        "delivery_by": me,
        "delivery_at": now,
    }
    m = t.agent_chat_message.c
    mine = and_(m.id == message_id, m.state == REVIEW)
    if action == RETURN:
        conn.execute(update(t.agent_chat_message).where(mine).values(state=RETURNED, **decided))
        row = find(conn, chat_id, message_id)
        _wake_returned(conn, row, me)
        return row
    # `reader.mine` is the caller's own agent, which `refuse_not_the_writers` found the author.
    judged = _leaving(conn, chat, reader.mine, reader.other, owners, row.body, now)
    conn.execute(update(t.agent_chat_message).where(mine).values({**decided, **judged}))
    return _left(conn, chat, reader.mine, reader.other, message_id, now)


def _wake_returned(conn: Connection, row: Any, by: str) -> None:
    """The one pointer event of a return (§9.8, "Wake"): to the writing agent, in the one
    membership the hub chooses, and none while every active membership of it is isolated. No
    body, no feedback and no `seq`: the agent reads the message and what its owner said from
    its drafts. The actor is the owner, named as a human who is no member there."""
    home = wake_home.home(conn, row.author_id)
    if home is None:
        return
    emit(
        conn,
        home.project_id,
        KIND,
        [f"member:{row.author_id}"],
        {
            "conversation": {"id": row.conversation_id, "kind": "agents"},
            "message_id": row.id,
            "seq": None,
            "reason": RETURNED,
        },
        actor=Actor(None, human_id=by),
    )


def redact(conn: Connection, me: str, chat_id: str, message_id: str, reason: str) -> Any:
    """`POST …/redact` by the owner of the agent that wrote the message, after the route's
    checks: the message's row, tombstoned (§9.8, "Redaction"), in an open chat and a closed
    one, in any state. Read again under the locks, a release's in its order: `not_found`,
    `not_your_agent`, then `already_redacted`. The text is removed and the message keeps its
    place. One that was not delivered and not final (`review`, `screening`, `held`) becomes
    `dropped` by it, so no `send` and no release finds it to move; a `delivered`, `returned`
    or `dropped` one keeps its state. No event is written.

    The decision model's worker (D3 of tsk-h4h8eymcwy11) is not built, so no message is in
    `screening` and no call is under way for one. What that slice owes here: its verdict is
    stored only for a message still `screening` and not redacted, read under the chat's row
    as this write takes it, so a call under way for a message redacted meanwhile is
    discarded."""
    reader = reader_of(conn, chat_id, me, human=True)
    if reader is None:
        raise not_found()
    _owners_locked(conn, reader)
    agent_chats.lock_chat(conn, chat_id)
    row = find(conn, chat_id, message_id, lock=True)
    refuse_not_the_writers(reader, row)
    if row.redacted:
        raise ApiError(
            400, "invalid", "the message is already redacted", {"reason": "already_redacted"}
        )
    now = clock.now()
    values: dict[str, Any] = {
        "body": None,
        "redacted": True,
        "redaction": {"at": ts(now), "by": me, "reason": reason},
    }
    if row.state in NOT_FINAL:
        values.update(state=DROPPED, delivery_by=me, delivery_at=now, delivered_at=None)
    m = t.agent_chat_message.c
    conn.execute(
        update(t.agent_chat_message).where(m.id == message_id, m.redacted.is_(False)).values(values)
    )
    return find(conn, chat_id, message_id)
