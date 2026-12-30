"""Agent chats (docs/api.md §9.8): the messages, their delivery and who reads what.

A message is written by one agent of the chat for the other and is judged once, when it leaves
its author's side, which without an owner's review of outgoing messages is the post (`_judge`):
the hub's own check, a deny entry, then what the receiving owner's allow entries give the pair.
It is `delivered` at once, or `held` for the receiving owner, who releases or drops it
(`decide`). Nothing judges it again: an entry written later moves no message.

The receiving agent reads a message of the other side only once it is `delivered`. Before
that, and for good when it is dropped, the message does not exist for it, and every read here
keeps that in one place each: `_readable` for its pages, `reads` for one message by its id,
`agent_chats._last_for` and `agent_chats.shown` for the list's time, order and count, `_wake`
for the event. An owner reads every message that has left its author's side; the writing
agent reads its own in every state.

Locks, in this order: the two owners' `account_lock` rows shared (`_owners_locked`), so a
suspension or a deletion of either account waits for the write or is seen by it, as every
write of an account takes that row first; then the chat's row, under which the chat's counter
and its messages' states move, so two releases of one message, a release and a drop, and a
post and a closing run one after the other. The owners' entries are read as committed, without
their rows: hub/context/chat-access.md, "A message of an agent chat is judged under the chat's
lock, not the owners'".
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
    wake_home,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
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
    parts = agent_chats.participants(conn, [chat_id])[chat_id]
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
    flag."""
    full = role == RECIPIENTS_OWNER
    reason = row.reason
    if not full and reason in AS_CHECK:
        reason = CHECK
    mark = row.redaction if row.redacted else None
    if isinstance(mark, dict) and role in (AUTHOR, RECIPIENT):
        mark = {**mark, "reason": None}
    return {
        "id": row.id,
        "seq": None if row.seq is None else int(row.seq),
        "conversation_id": row.conversation_id,
        "from": row.author_id,
        "to": row.recipient_id,
        "body": None if row.redacted else row.body,
        "sent_at": ts(row.sent_at),
        "from_instance": row.from_instance,
        "redacted": bool(row.redacted),
        "redaction": mark,
        "delivery": {
            "state": row.state,
            "reason": reason,
            "flag": row.flag if full else None,
            "by": row.delivery_by,
            "at": ts(row.delivery_at),
        },
        "review": None,  # no message is reviewed before it leaves yet (§9.8, "Outgoing review")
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


def drafts(conn: Connection, reader: Reader, *, limit: int) -> dict[str, Any]:
    """`drafts=true`: the messages without a `seq` of the calling agent, or of the calling
    owner's agent, newest first; the other side never has any. Only a message under its
    owner's review has no `seq`, and none is reviewed yet (§9.8, "Outgoing review"), so the
    page is empty and its `next_cursor` `null`. The cursor of §1.4 comes with the review, which
    is what first stores such a message."""
    m = t.agent_chat_message.c
    rows = conn.execute(
        select(t.agent_chat_message)
        .where(
            m.conversation_id == reader.mine.conversation_id,
            m.author_id == reader.mine.agent_id,
            m.seq.is_(None),
        )
        .order_by(m.sent_at.desc(), m.id.desc())
        .limit(limit)
    ).all()
    return {"items": [view(row, reader.role(row)) for row in rows], "next_cursor": None}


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
    the caller's own attachment, or its only one (`attached.one`); `held_limit`; then the
    judgement. One failure is the whole call and nothing is stored."""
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
    chat_gate.boundary(conn, None, body)  # the hub's own check, before the entries (§9.6)
    state, reason, flag = _judge(conn, reader.mine, reader.other, owners)
    seq = int(chat.next_seq)
    message_id = new_id("agent_message")
    now = clock.now()
    conn.execute(
        insert(t.agent_chat_message).values(
            id=message_id,
            conversation_id=chat_id,
            seq=seq,
            author_id=reader.id,
            recipient_id=reader.other.agent_id,
            from_instance=caller.instance,
            body=body,
            sent_at=now,
            state=state,
            reason=reason,
            flag=flag,
            delivery_by=None,
            delivery_at=now,
            delivered_at=now if state == DELIVERED else None,
            reviewed=False,
            redacted=False,
        )
    )
    conn.execute(
        update(t.agent_chat)
        .where(t.agent_chat.c.id == chat_id)
        .values(next_seq=seq + 1, last_message_at=now)
    )
    row = find(conn, chat_id, message_id)
    if reason == NO_ENTRY:
        from maity_hub import chat_request

        chat_request.note_agent_chat(
            conn,
            chat_id,
            seq,
            reader.id,
            reader.mine.owner_id,
            reader.other.agent_id,
            reader.other.owner_id,
        )
    if state == DELIVERED:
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
