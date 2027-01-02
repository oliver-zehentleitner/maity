"""Agent chats (docs/api.md §9.8): the room, without its messages.

A room for two agents of two different owners, in no project. Only an owner opens one, for an
agent of their own and by the other agent's global name; both owners read along. The opening
is the opener's yes for their own side (an allow entry, unless one covers the pair already);
the other agent is admitted at once when an allow entry of its owner covers the pair, and
else waits for that owner's answer to the request of §9.6 (`chat_request`), filed whether the
agent firewall's switch is on or off. Until it is admitted the agent learns nothing of the
chat: it is in no list and reads no view.

There is one open chat per pair of agents, whichever owner opened it, and the database keeps
that (`uq_agent_chat_one_open`); a closed chat is never opened again, and its `closed_reason`
is never written over (`_close`, one conditional `UPDATE`). A chat closes when an owner closes
it, when an owner says no or a deny entry comes to cover the pair, when an agent's last active
membership ends or its profile is deleted, and when an owner's account is deleted. A chat that
two ends at the same moment left open with an agent that holds no membership is closed by the
worker's next pass (`sweep`), and so is one an account's deletion left open, with that reason;
an open chat both of whose owners' accounts are deleted is removed by that pass, as the second
deletion removes it, and a closed one by a pass of its own once an hour
(`remove_of_two_deleted`).

The messages, the review, the redaction, the rules per side, the resume packet and the export
are later parts of §9.8; their tables are here already (`tables.agent_chat_message`,
`agent_chat_read`).
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from functools import partial
from typing import Any

from sqlalchemy import Connection, Engine, and_, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import (
    chat_access,
    chat_access_history,
    chat_gate,
    clock,
    listening,
    paging,
    worker_runs,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.clock import ts
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.ids import new_id
from maity_hub.mentions import global_name
from maity_hub.ratelimit import Limiter

log = logging.getLogger(__name__)

OPEN_PER_OWNER = 200  # open chats per owner that the owner opened (§1.7)
SWEEP_BATCH = 100  # chats one read of the sweep finds; a pass reads until it finds no more
REMOVAL_INTERVAL = 3600.0  # seconds; the pass over the chats of two deleted accounts (§2.9)
REMOVAL_FIRST = 300.0  # seconds after the start until that pass runs the first time
# `POST /me/agent-chats`: 20 calls an hour per human, whatever their outcome (§1.7), counted
# for the instance.
OPENINGS = Limiter(20, 3600, name="agent_chats.OPENINGS")
CLOSED_BY_OWNER = "closed_by_owner"
DECLINED = "declined"
MEMBERSHIP_REMOVED = "membership_removed"
ACCOUNT_DELETED = "account_deleted"
NO_ENTRY = "none"  # `incoming` of a participant no allow entry covers
# The strictest result of several entries holds (§9.6): `manual` before `screened` before
# `direct`.
STRICT = {chat_access.DIRECT: 0, chat_access.SCREENED: 1, chat_access.MANUAL: 2}
FIELDS = ("agent", "with", "incoming", "duration")
SETS_A_MODE = ("incoming", "duration")  # what an opening sends for the entry it would write
# `<owner>/<agent-handle>` (§6.3): the form only; whether it names anyone is step 5's.
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}/[a-z0-9][a-z0-9-]{0,63}$")


# Reads of the rows ---------------------------------------------------------------------------


def find(conn: Connection, chat_id: str) -> Any:
    return conn.execute(select(t.agent_chat).where(t.agent_chat.c.id == chat_id)).first()


def lock_chat(conn: Connection, chat_id: str) -> Any:
    return conn.execute(
        select(t.agent_chat).where(t.agent_chat.c.id == chat_id).with_for_update()
    ).first()


def participants(conn: Connection, chat_ids: Sequence[str]) -> dict[str, list[Any]]:
    """Per chat its two agents, the opening owner's first."""
    p = t.agent_chat_participant.c
    found: dict[str, list[Any]] = defaultdict(list)
    for part in chunks(chat_ids):
        for row in conn.execute(
            select(t.agent_chat_participant)
            .where(p.conversation_id.in_(part))
            .order_by(p.conversation_id, p.slot)
        ):
            found[row.conversation_id].append(row)
    return found


def _pair(first: str, second: str) -> tuple[str, str]:
    """The two ids in the order the chat keeps them, whichever owner opens."""
    return (first, second) if first < second else (second, first)


def _open_of(conn: Connection, first: str, second: str) -> Any:
    """The pair's open chat, or None."""
    low, high = _pair(first, second)
    c = t.agent_chat.c
    return conn.execute(
        select(t.agent_chat).where(
            c.low_agent_id == low, c.high_agent_id == high, c.is_open.is_(True)
        )
    ).first()


def _open_chats(conn: Connection, *where: Any) -> list[str]:
    """The ids of the open chats with a participant that matches `where`, in their order."""
    c, p = t.agent_chat.c, t.agent_chat_participant.c
    return list(
        conn.execute(
            select(c.id)
            .join(t.agent_chat_participant, p.conversation_id == c.id)
            .where(c.is_open.is_(True), *where)
            .distinct()
            .order_by(c.id)
        ).scalars()
    )


# Opening ---------------------------------------------------------------------------------------


def _shape(body: Any) -> tuple[str, str, str, dict[str, Any]]:
    """Step 3, the body's shape: `agent`, the two halves of `with`, and what was sent of
    `incoming` and `duration`. Nothing is read from the database here."""
    if not isinstance(body, dict):
        raise invalid({"body": "format"}, "the body is {agent, with, incoming?, duration?}")
    for field in body:
        if field not in FIELDS:
            raise invalid({str(field): "extra_forbidden"})
    for field in ("agent", "with"):
        if field not in body:
            raise invalid({field: "missing"})
    agent, named = body["agent"], body["with"]
    # No id holds a NUL or a lone surrogate, and no driver binds one as text: refused as any
    # other value that is no id, before a query sees it.
    if not paging.id_shaped(agent):
        raise invalid({"agent": "format"}, "agent is the id of a profile of yours")
    if not isinstance(named, str) or NAME.fullmatch(named) is None:
        raise invalid({"with": "format"}, "with is <owner>/<agent-handle>")
    sent = {field: body[field] for field in SETS_A_MODE if field in body}
    if "incoming" in sent and (
        not isinstance(sent["incoming"], str) or sent["incoming"] not in chat_access.INCOMING
    ):
        raise invalid({"incoming": "format"}, "incoming is direct, screened or manual")
    duration = sent.get("duration")
    if duration is not None and (
        not isinstance(duration, str) or duration not in chat_access.DURATIONS
    ):
        raise invalid({"duration": "format"}, "duration is hour, day, week or null")
    owner_handle, agent_handle = named.split("/", 1)
    return agent, owner_handle, agent_handle, sent


def _memberships_of(agent: Any) -> Any:
    """The active memberships of an agent, an id or a column: isolated ones count (§9.8,
    "Closing"). The one reading of "holds a membership", for an opening, for the close at a
    membership's end and for the sweep."""
    m = t.membership.c
    return select(m.id).where(m.agent_id == agent, m.active.is_(True))


def _has_membership(conn: Connection, agent_id: str) -> bool:
    return conn.execute(_memberships_of(agent_id).limit(1)).first() is not None


def _own_side(
    conn: Connection, me: str, agent_id: str, owner_handle: str, sent: dict[str, Any]
) -> None:
    """Step 4, the caller's own side, before the other agent is looked up. The caller's count
    of open chats is step 8's (`_room_for_one_more`)."""
    a = t.agent_profile.c
    # Held shared: the profile's deletion waits for this opening, or is seen by it.
    mine = conn.execute(
        select(a.owner_id, a.deleted_at).where(a.id == agent_id).with_for_update(read=True)
    ).first()
    if mine is None or mine.owner_id != me:
        raise not_found()
    if mine.deleted_at is not None:
        raise invalid({"agent": "deleted"}, "the profile was deleted")
    if not _has_membership(conn, agent_id):
        raise invalid({"agent": "no_membership"}, "the profile has no active membership")
    handle = conn.execute(select(t.human.c.handle).where(t.human.c.id == me)).scalar()
    if owner_handle == handle:
        raise invalid(
            {"with": "same_owner"},
            "two agents of one owner meet in a cross-project chat or a project's group chat",
        )
    if sent.get("incoming") == chat_access.SCREENED and not chat_access.decision_model_works(
        conn, me
    ):
        raise invalid(
            {"incoming": "needs_decision_model"},
            "incoming: screened needs a working decision model of yours",
        )


def _room_for_one_more(conn: Connection, me: str) -> None:
    """Step 8, the caller's count: a new chat while the caller has as many open ones that they
    opened as they may is refused. After step 7, so the pair's open chat is answered at the
    limit too (the lead's ruling of 2026-12-29); the caller's openings run one after the other
    (`open_chat`), so the count holds."""
    c = t.agent_chat.c
    opened = conn.execute(
        select(func.count()).where(c.created_by == me, c.is_open.is_(True))
    ).scalar_one()
    if opened >= OPEN_PER_OWNER:
        raise ApiError(
            409,
            "conversation_quota",
            "the owner has as many open agent chats that they opened as they may",
            {"max": OPEN_PER_OWNER, "scope": "owner"},
        )


def _other_agent(conn: Connection, owner_handle: str, agent_handle: str) -> Any:
    """Step 5's lookup: the agent profile whose current global name this is, when it is not
    deleted, has an active membership, and its owner's account is neither deleted nor
    suspended, is active and has a confirmed address (§2.11.4, "Others do not find it"). Only
    the current handles are compared: a former handle and an alias do not resolve. None for
    every case that fails, which the caller answers as one."""
    h, a = t.human.c, t.agent_profile.c
    owner_id = conn.execute(
        select(h.id).where(h.handle == owner_handle, h.deleted_at.is_(None)).order_by(h.id)
    ).scalar()
    if owner_id is None:
        return None
    # The owner's `account_lock` shared before the account is read, as `chat_access._human`
    # takes it: a deletion of that account waits for this opening, or has committed and is seen.
    write_guard.share(conn, owner_id)
    owner = conn.execute(
        select(h.id).where(
            h.id == owner_id,
            h.handle == owner_handle,
            h.deleted_at.is_(None),
            h.suspended_at.is_(None),
            h.account_status == "active",
            ~select(t.unconfirmed_account.c.human_id)
            .where(t.unconfirmed_account.c.human_id == h.id)
            .exists(),
        )
    ).first()
    if owner is None:
        return None
    found = conn.execute(
        select(a.id, a.owner_id)
        .where(a.owner_id == owner_id, a.handle == agent_handle, a.deleted_at.is_(None))
        .with_for_update(read=True)
    ).first()
    if found is None or not _has_membership(conn, found.id):
        return None
    return found


def _refuse_sent(sent: dict[str, Any], reason: str, **details: Any) -> None:
    """An `incoming` or a `duration` sent where no entry is written would be dropped unsaid:
    refused instead, naming each field sent (§9.8, "Opening", step 7 and "Opening is the
    opener's yes")."""
    if sent:
        raise ApiError(
            400,
            "invalid",
            "the request does not validate",
            {"fields": {field: reason for field in sent}, **details},
        )


def open_chat(conn: Connection, me: str, body: Any) -> tuple[int, str]:
    """`POST /me/agent-chats` from step 3 on (§9.8, "Opening"; the caller and the limit are the
    route's): `(201, id)` of the chat it opened, or `(200, id)` of the open chat the pair has.
    One failure is the whole call, in the contract's order, and nothing is written then."""
    agent_id, owner_handle, agent_handle, sent = _shape(body)
    # The caller's human row first, as every write of the caller's entries takes it
    # (`chat_access._lock`): their openings run one after the other, so the count of step 8
    # holds, and the caller's entries read below stay as read. The other owner's entries are
    # judged here as committed now, for the answer's order, and once more after the chat's
    # insert under their row held shared (`chat_access.hold_entries`), which is what counts:
    # hub/context/chat-access.md, "An opening judges the other side again under a shared lock
    # on that owner's row".
    chat_access._lock(conn, me)
    _own_side(conn, me, agent_id, owner_handle, sent)
    other = _other_agent(conn, owner_handle, agent_handle)
    if other is None:
        raise not_found()
    entries = chat_gate._entries(conn, [me, other.owner_id])
    theirs = chat_gate.pair(
        other.id, chat_gate.Party(agent_id, "agent", me), entries[other.owner_id]
    )
    if theirs.denied:
        raise not_found()  # the one answer of step 5: a name that is not there, or a no
    mine = chat_gate.pair(agent_id, chat_gate.Party(other.id, "agent", other.owner_id), entries[me])
    if mine.denied:
        raise ApiError(
            403,
            "forbidden",
            "a deny entry of yours covers this pair",
            {"reason": "chat_denied"},
        )
    existing = _open_of(conn, agent_id, other.id)
    if existing is not None:
        _refuse_sent(sent, "chat_exists", conversation_id=existing.id)
        return 200, str(existing.id)
    _room_for_one_more(conn, me)
    team = chat_gate.team_pair(conn, agent_id, other.id)
    if mine.allows:
        _refuse_sent(sent, "entry_exists", entry_ids=sorted(e.id for e in mine.allows))
    incoming = sent.get("incoming", chat_access.DIRECT if team else chat_access.MANUAL)
    if not mine.allows and not team and incoming == chat_access.DIRECT:
        raise invalid(
            {"incoming": "needs_decision_model"},
            "nothing is delivered direct to an agent outside your agent's project team",
        )
    chat_id = new_id("agent_chat")
    now = clock.now()
    low, high = _pair(agent_id, other.id)
    try:
        with conn.begin_nested():
            conn.execute(
                insert(t.agent_chat).values(
                    id=chat_id,
                    created_by=me,
                    created_at=now,
                    low_agent_id=low,
                    high_agent_id=high,
                    is_open=True,
                    next_seq=1,
                )
            )
    except IntegrityError:
        # The other owner opened the pair's chat at the same moment and committed first: the
        # database let one in, and this call answers as step 7 does.
        existing = _open_of(conn, agent_id, other.id)
        if existing is None:
            raise
        _refuse_sent(sent, "chat_exists", conversation_id=existing.id)
        return 200, str(existing.id)
    # The other side again, now that the chat is written: under the other owner's row held
    # shared, a write of their entries has committed and is read here, or waits for this
    # opening, and its `recheck` then finds the chat. A deny now is step 5's answer, and the
    # whole call rolls back; who is admitted is this judgement's, so an allow written meanwhile
    # admits at once and files no request.
    chat_access.hold_entries(conn, other.owner_id)
    theirs = chat_gate.pair(
        other.id,
        chat_gate.Party(agent_id, "agent", me),
        chat_gate._entries(conn, [other.owner_id])[other.owner_id],
    )
    if theirs.denied:
        raise not_found()
    admitted = bool(theirs.allows)
    conn.execute(
        insert(t.agent_chat_participant),
        [
            {
                "conversation_id": chat_id,
                "agent_id": agent_id,
                "owner_id": me,
                "slot": 0,
                "admitted_at": now,
                "window_after": 0,
            },
            {
                "conversation_id": chat_id,
                "agent_id": other.id,
                "owner_id": other.owner_id,
                "slot": 1,
                "admitted_at": now if admitted else None,
                "window_after": 0,
            },
        ],
    )
    if not mine.allows:
        _opener_yes(conn, me, chat_id, agent_id, other, incoming, sent.get("duration"))
    if not admitted:
        from maity_hub import chat_request

        chat_request.sync(conn, other.owner_id)
    return 201, chat_id


def _opener_yes(
    conn: Connection,
    me: str,
    chat_id: str,
    agent_id: str,
    other: Any,
    incoming: str,
    duration: str | None,
) -> None:
    """Opening is the opener's yes for their own side (§9.8): the allow entry for the pair,
    written as one under `/me/chat-access/allow` is, with the cause `agent_chat` in the
    history. As any new entry it may admit the agent in a project's group chat too, so the
    owner's chats are settled and the rules announced as after that write."""
    from maity_hub import chat_rules

    with (
        chat_access_history.caused(chat_access_history.agent_chat(chat_id)),
        chat_rules.announcing(conn, me),
    ):
        chat_access.create_allow(
            conn,
            me,
            {
                "agents": [agent_id],
                "owner_id": other.owner_id,
                "their_agents": [other.id],
                "their_human": False,
                "incoming": incoming,
                "duration": duration,
            },
        )
        chat_gate.recheck(conn, me)


# The entries change, and the answer -------------------------------------------------------------


def waiting_of(conn: Connection, owner: str) -> dict[str, dict[str, list[Any]]]:
    """Per side, per agent of `owner`, the open agent chats in which the agent waits for that
    side: rows of `conversation_id`, `agent_id` and `other_id`, the side's agent in the chat.
    What the request of §9.6 is filed for, whether the firewall's switch is on or off."""
    c, p = t.agent_chat.c, t.agent_chat_participant.c
    o = t.agent_chat_participant.alias("other")
    rows = conn.execute(
        select(p.conversation_id, p.agent_id, o.c.agent_id.label("other_id"), o.c.owner_id)
        .select_from(
            t.agent_chat_participant.join(t.agent_chat, c.id == p.conversation_id).join(
                o, and_(o.c.conversation_id == p.conversation_id, o.c.agent_id != p.agent_id)
            )
        )
        .where(p.owner_id == owner, p.admitted_at.is_(None), c.is_open.is_(True))
        .order_by(p.agent_id, p.conversation_id)
    ).all()
    found: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        found[row.owner_id][row.agent_id].append(row)
    return found


def recheck(conn: Connection, owner: str) -> None:
    """After a change of `owner`'s entries (§9.6, "The lists"; §9.8, "Closing"): in each open
    agent chat of the owner's agents, a deny entry that covers the pair closes the chat with
    `declined`, and an allow entry that covers it admits the owner's agent when it waits. An
    agent once admitted stays so when its entry goes. Then the owner's request is brought up
    to date, and the other owner's where a chat closed."""
    from maity_hub import chat_request

    ids = _open_chats(conn, t.agent_chat_participant.c.owner_id == owner)
    if not ids:
        return
    entries = chat_gate._entries(conn, [owner])[owner]
    touched = {owner}
    for chat_id in ids:
        chat = lock_chat(conn, chat_id)
        if chat is None or chat.is_open is None:
            continue
        mine, other = _sides(participants(conn, [chat_id])[chat_id], owner)
        judged = chat_gate.pair(
            mine.agent_id, chat_gate.Party(other.agent_id, "agent", other.owner_id), entries
        )
        if judged.denied:
            if _close(conn, chat_id, DECLINED, owner):
                touched.add(other.owner_id)
        elif judged.allows and mine.admitted_at is None:
            _admit(conn, chat, mine.agent_id)
    for human_id in sorted(touched):
        chat_request.sync(conn, human_id)


def _sides(parts: list[Any], owner: str) -> tuple[Any, Any]:
    """The participant of `owner` and the other one."""
    mine = next(p for p in parts if p.owner_id == owner)
    return mine, next(p for p in parts if p.owner_id != owner)


def _admit(conn: Connection, chat: Any, agent_id: str) -> None:
    """The agent is admitted: it finds the chat from here on, and its window starts now."""
    p = t.agent_chat_participant.c
    conn.execute(
        update(t.agent_chat_participant)
        .where(p.conversation_id == chat.id, p.agent_id == agent_id, p.admitted_at.is_(None))
        .values(admitted_at=clock.now(), window_after=int(chat.next_seq) - 1)
    )


def declined(conn: Connection, owner: str, side: str) -> None:
    """The owner answered the request for `side` with `no` (§9.6): each agent chat in which an
    agent of the owner waits for that side closes with `declined`; nothing is kept, and a
    later opening asks again. The caller syncs the owner's request; the side's is synced
    here."""
    from maity_hub import chat_request

    closed = False
    for rows in waiting_of(conn, owner).get(side, {}).values():
        for row in rows:
            closed = _close(conn, row.conversation_id, DECLINED, owner) or closed
    if closed:
        chat_request.sync(conn, side)


# Closing ---------------------------------------------------------------------------------------


def _close(conn: Connection, chat_id: str, reason: str, by: str | None) -> bool:
    """Close the chat if it is open: one conditional `UPDATE`, so of two closings at once the
    first to commit closes it and the other writes nothing, and a reason once written is never
    written over. True when this call closed it."""
    c = t.agent_chat.c
    done = conn.execute(
        update(t.agent_chat)
        .where(c.id == chat_id, c.is_open.is_(True))
        .values(is_open=None, closed_at=clock.now(), closed_reason=reason, closed_by=by)
    ).rowcount
    return bool(done)


def _close_all(conn: Connection, ids: list[str], reason: str, by: str | None) -> None:
    """Close each of the chats that is open, and bring both owners' requests up to date: a
    chat that has closed is no longer what a request waits for (§9.6, "The request")."""
    from maity_hub import chat_request

    owners: set[str] = set()
    for chat_id in ids:
        if _close(conn, chat_id, reason, by):
            owners.update(p.owner_id for p in participants(conn, [chat_id])[chat_id])
    live = set(
        conn.execute(
            select(t.human.c.id).where(t.human.c.id.in_(owners), t.human.c.deleted_at.is_(None))
        ).scalars()
    )
    for human_id in sorted(live):
        chat_request.sync(conn, human_id)


def close_by_owner(conn: Connection, me: str, chat_id: str) -> Any:
    """`DELETE /me/agent-chats/{id}` by one of the two owners (§9.8, "Closing"): the chat's
    row after it. A chat that has closed already stays as it is, whatever closed it, and
    nothing is written. None when `me` is neither owner or there is no such chat."""
    chat = find(conn, chat_id)
    if chat is None:
        return None
    if all(p.owner_id != me for p in participants(conn, [chat_id])[chat_id]):
        return None
    _close_all(conn, [chat_id], CLOSED_BY_OWNER, me)
    return find(conn, chat_id)


def membership_ended(conn: Connection, agent_id: str) -> None:
    """One of the profile's memberships ended: when it was the last active one, the agent's
    open agent chats close with `membership_removed` (§9.8, "Closing"). While another remains,
    isolated or not, they stay."""
    # No lock on the profile row before this read, by decision: it would be taken after the
    # project's lock, the reverse of a profile's deletion. What that leaves reachable, and why
    # it was accepted: hub/context/chat-access.md, "The end of a membership closes an agent chat
    # without a lock on the profile".
    if _has_membership(conn, agent_id):
        return
    profile_deleted(conn, agent_id)


def profile_deleted(conn: Connection, agent_id: str) -> None:
    """The profile is deleted, or has no active membership left (§6.3, §9.8): its open agent
    chats close with `membership_removed`. Those an account's deletion closed before with
    `account_deleted` keep that reason (`_close`)."""
    ids = _open_chats(conn, t.agent_chat_participant.c.agent_id == agent_id)
    _close_all(conn, ids, MEMBERSHIP_REMOVED, None)


def account_deleted(conn: Connection, human_id: str) -> None:
    """The owner's account is deleted (§2.9): each agent chat of its agents closes with
    `account_deleted`, before the account's profiles are deleted, so that reason and no other
    stands. The chat is kept for the other owner, without the person; once that owner's
    account is deleted too, the chat is removed with its messages."""
    p = t.agent_chat_participant.c
    o = t.agent_chat_participant.alias("other")
    rows = conn.execute(
        select(p.conversation_id, t.human.c.deleted_at)
        .select_from(
            t.agent_chat_participant.join(
                o, and_(o.c.conversation_id == p.conversation_id, o.c.agent_id != p.agent_id)
            ).join(t.human, t.human.c.id == o.c.owner_id)
        )
        .where(p.owner_id == human_id)
        .order_by(p.conversation_id)
    ).all()
    _close_all(
        conn, [r.conversation_id for r in rows if r.deleted_at is None], ACCOUNT_DELETED, None
    )
    _remove(conn, [r.conversation_id for r in rows if r.deleted_at is not None])


def _remove(conn: Connection, ids: list[str]) -> None:
    """Remove the chats, each with its messages, its read marks and its two participants
    (§2.9): what is left of a chat once both owners' accounts are deleted. The rows that
    name the chat first, then the chat's own."""
    for part in chunks(ids):
        for table in (t.agent_chat_message, t.agent_chat_read, t.agent_chat_participant):
            conn.execute(delete(table).where(table.c.conversation_id.in_(part)))
        conn.execute(delete(t.agent_chat).where(t.agent_chat.c.id.in_(part)))


# The sweep -------------------------------------------------------------------------------------


def _owner_gone(chat: Any) -> Any:
    """The chat's participants whose owner's account is deleted, a row each: none, one or
    both. The participant keeps its owner's id and the deleted account keeps its row, so the
    owner is found after the deletion as before it. `chat` an id or a column."""
    p = t.agent_chat_participant.c
    return (
        select(p.conversation_id)
        .join(t.human, t.human.c.id == p.owner_id)
        .where(p.conversation_id == chat, t.human.c.deleted_at.is_not(None))
    )


def _left_open(conn: Connection, after: str, limit: int) -> list[str]:
    """The next `limit` open chats after `after`, by id, one of whose agents holds no active
    membership: one statement, whatever the number of open chats. A chat of a deleted account
    is among them by this condition alone: the deletion deletes the account's profiles, which
    ends their every membership, and a profile never changes its owner."""
    c = t.agent_chat.c
    p = t.agent_chat_participant.alias("part")
    return list(
        conn.execute(
            select(c.id)
            .join(p, p.c.conversation_id == c.id)
            .where(c.is_open.is_(True), c.id > after, ~_memberships_of(p.c.agent_id).exists())
            .distinct()
            .order_by(c.id)
            .limit(limit)
        ).scalars()
    )


def _of_two_deleted(conn: Connection, after: str, limit: int) -> list[str]:
    """The next `limit` chats after `after`, by id, both of whose owners' accounts are
    deleted, open or closed: one statement, and no other chat is in it. It starts from the
    participants, one row a chat, and reads each one's owner by the account's id; nothing
    indexes a deleted account, so it reads through the participants' rows."""
    p = t.agent_chat_participant.alias("part")
    o = t.agent_chat_participant.alias("other")
    mine, theirs = t.human.alias("owner"), t.human.alias("other_owner")
    return list(
        conn.execute(
            select(p.c.conversation_id)
            .select_from(
                p.join(mine, mine.c.id == p.c.owner_id)
                .join(o, and_(o.c.conversation_id == p.c.conversation_id, o.c.slot == 1))
                .join(theirs, theirs.c.id == o.c.owner_id)
            )
            .where(
                p.c.slot == 0,
                p.c.conversation_id > after,
                mine.c.deleted_at.is_not(None),
                theirs.c.deleted_at.is_not(None),
            )
            .order_by(p.c.conversation_id)
            .limit(limit)
        ).scalars()
    )


def _settle(conn: Connection, chat_id: str) -> bool:
    """Close or remove the chat the sweep found, when it is still what the sweep closes or
    removes: read again in this transaction, under the chat's row lock, since an owner may
    have closed it, the agent may hold a membership again, or the chat may be gone, which is
    left without an error. True when this call closed or removed it. The chat's row first,
    then the owners' rows where a request is withdrawn (`_close_all`), as at every close; the
    memberships are read without a lock on the profile, as `membership_ended` reads them.

    What is done is decided here, from what this transaction reads. Both owners' accounts
    deleted: the chat is removed, open or closed, as the second deletion removes it
    (`_remove`); no account's row is locked for it, and no request is left to bring up to
    date. One deleted: an open chat closes with `account_deleted`, whatever the memberships,
    and a closed one stays. None: an open chat closes with `membership_removed` when an agent
    holds no membership. The memberships are read before the accounts: a deletion that commits
    between the two reads is then seen by the second, and never as a membership's end alone."""
    chat = lock_chat(conn, chat_id)
    if chat is None:
        return False
    is_open = chat.is_open is not None
    held = not is_open or all(
        _has_membership(conn, part.agent_id) for part in participants(conn, [chat_id])[chat_id]
    )
    gone = len(conn.execute(_owner_gone(chat_id)).all())
    if gone == 2:
        _remove(conn, [chat_id])
        return True
    if not is_open:
        return False
    if gone:
        reason = ACCOUNT_DELETED
    elif not held:
        reason = MEMBERSHIP_REMOVED
    else:
        return False
    _close_all(conn, [chat_id], reason, None)
    return True


def _settle_each(
    engine: Engine, find: Any, what: str, stop: worker_runs.Stopping | None = None
) -> int:
    """Settle every chat `find` finds, `SWEEP_BATCH` chats a read, until a read finds no more
    or `stop` is set, asked before each read: one statement when there is nothing to do.
    Each chat is settled in a transaction of its own, run again after a transient deadlock
    with a write of an owner's entries (`db.retrying`); a chat whose close or removal fails
    is logged and the others still go on. Returns how many it closed or removed."""
    from maity_hub import events
    from maity_hub.db import read_transaction, retrying

    def one(chat_id: str) -> bool:
        with events.transaction(engine) as conn:
            return _settle(conn, chat_id)

    done = 0
    after = ""
    while stop is None or not stop.is_set():
        with read_transaction(engine) as conn:
            ids = find(conn, after, SWEEP_BATCH)
        for chat_id in ids:
            try:
                done += retrying(partial(one, chat_id))
            except Exception:  # one chat's failure must not stop the others
                log.exception("the agent chat sweep could not %s %s", what, chat_id)
        if len(ids) < SWEEP_BATCH:
            break
        after = ids[-1]
    return done


def sweep(engine: Engine) -> int:
    """Close each open chat one of whose agents holds no active membership (§9.8, "Closing"):
    with `membership_removed`, what the close at a membership's end leaves when two ends meet
    (`membership_ended`), and with `account_deleted` when an owner's account is deleted, what
    that deletion left open (`account_deleted`). An open chat both of whose owners' accounts
    are deleted is among them, since neither agent holds a membership, and is removed as the
    second deletion removes it (`_settle`). Returns how many it closed or removed.

    One pass of the worker (`not_listening.Worker`), every minute: it reads the open chats
    until it finds no more, one statement when there is nothing to do (`_settle_each`;
    hub/context/chat-access.md, "A sweep closes an agent chat whose agent holds no
    membership"). The closed chats of two deleted accounts are not this pass's
    (`remove_of_two_deleted`)."""
    return _settle_each(engine, _left_open, "close")


def remove_of_two_deleted(
    engine: Engine,
    interval: float = REMOVAL_INTERVAL,
    pod: str = listening.POD,
    stop: worker_runs.Stopping | None = None,
) -> int | None:
    """The hourly pass: remove each chat both of whose owners' accounts are deleted, open or
    closed, as the second deletion does (§2.9): what two deletions at the same moment leave,
    each of which closed the chat and read the other account as it was before. Under a claim
    of its own, so one pod runs it per interval; every database but PostgreSQL claims
    nothing, and there the worker's own clock keeps the hour (`not_listening.Worker.tick`).
    Returns how many it removed, None when another pod has the pass or ran it within
    `interval`. The pass asks the claim before each read, which renews its lease, and ends
    where another pod has it or `stop` (the worker's) is set.

    Not every minute, by decision: its read goes through every chat's participants, and
    nobody reads a chat of two deleted accounts, so an hour costs nothing
    (hub/context/chat-access.md, "A sweep closes an agent chat whose agent holds no
    membership")."""
    with worker_runs.claim(engine, "agent-chats-removal", interval, stop, pod=pod) as held:
        if held is None:
            return None
        return _settle_each(engine, _of_two_deleted, "remove", held)


# The view and the list -------------------------------------------------------------------------


def _access(parts: list[Any], reader_id: str, *, human: bool) -> str | None:
    """`observer` for one of the two owners, `participant` for one of the two agents once it
    is admitted, None for everyone else, a waiting agent included."""
    for part in parts:
        if human and part.owner_id == reader_id:
            return "observer"
        if not human and part.agent_id == reader_id and part.admitted_at is not None:
            return "participant"
    return None


def may_read(conn: Connection, chat_id: str, reader_id: str, *, human: bool) -> bool:
    return _access(participants(conn, [chat_id])[chat_id], reader_id, human=human) is not None


def _people(conn: Connection, parts: list[Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The profiles and the owners' accounts the participants name, by id."""
    a, h = t.agent_profile.c, t.human.c
    profiles: dict[str, Any] = {}
    for chunk in chunks(p.agent_id for p in parts):
        for row in conn.execute(
            select(a.id, a.handle, a.deleted_at, a.agent_chat_outgoing).where(a.id.in_(chunk))
        ):
            profiles[row.id] = row
    humans: dict[str, Any] = {}
    for chunk in chunks(p.owner_id for p in parts):
        for owner in conn.execute(select(h.id, h.handle, h.deleted_at).where(h.id.in_(chunk))):
            humans[owner.id] = owner
    return profiles, humans


def _counts(conn: Connection, chat_ids: list[str], column: Any, state: str, ids: set[str]) -> Any:
    """Per chat, how many messages in `state` name one of `ids` in `column`."""
    m = t.agent_chat_message.c
    found: dict[str, int] = {}
    if not ids:
        return found
    for part in chunks(chat_ids):
        for chat_id, n in conn.execute(
            select(m.conversation_id, func.count())
            .where(m.conversation_id.in_(part), m.state == state, column.in_(sorted(ids)))
            .group_by(m.conversation_id)
        ):
            found[chat_id] = int(n)
    return found


def shown(
    conn: Connection, chats: Sequence[Any], reader_id: str, *, human: bool, item: bool = False
) -> list[dict[str, Any] | None]:
    """Each chat as `reader_id` reads it (§9.8): the conversation view, or with `item` the
    list's item (no `observers`; `last_message_at`, `unread`, and for a human `held` and
    `review`). None for a chat the reader may not read."""
    ids = [c.id for c in chats]
    parts = participants(conn, ids)
    everyone = [p for chat_id in ids for p in parts[chat_id]]
    profiles, humans = _people(conn, everyone)
    entries = chat_gate._entries(conn, {p.owner_id for p in everyone})
    team = chat_gate.team_projects(conn, {p.agent_id for p in everyone})
    works: dict[str, bool] = {}
    m = t.agent_chat_message.c
    held: dict[str, int] = {}
    review: dict[str, int] = {}
    unread: dict[str, int] = {}
    if item and human:
        mine = {p.agent_id for p in everyone if p.owner_id == reader_id}
        held = _counts(conn, ids, m.recipient_id, "held", mine)
        review = _counts(conn, ids, m.author_id, "review", mine)
    elif item:
        for part in chunks(ids):
            for chat_id, n in conn.execute(
                select(m.conversation_id, func.count())
                .where(
                    m.conversation_id.in_(part),
                    m.recipient_id == reader_id,
                    m.state == "delivered",
                    m.read_at.is_(None),
                )
                .group_by(m.conversation_id)
            ):
                unread[chat_id] = int(n)

    def incoming(part: Any, other: Any, pair_is_team: bool) -> str:
        judged = chat_gate.pair(
            part.agent_id,
            chat_gate.Party(other.agent_id, "agent", other.owner_id),
            entries[part.owner_id],
        )
        if not judged.allows:
            return NO_ENTRY
        if part.owner_id not in works:
            works[part.owner_id] = chat_access.decision_model_works(conn, part.owner_id)
        kind = "team" if pair_is_team else "foreign"
        given = [
            chat_access.effective(e.incoming, works[part.owner_id])[kind] for e in judged.allows
        ]
        return max(given, key=lambda value: STRICT[value])

    def participant(part: Any, other: Any, pair_is_team: bool) -> dict[str, Any]:
        profile, owner = profiles[part.agent_id], humans[part.owner_id]
        gone = profile.deleted_at is not None or owner.deleted_at is not None
        reads_own = reader_id in (part.agent_id, part.owner_id)
        view: dict[str, Any] = {
            "member_id": part.agent_id,
            "kind": "agent",
            "handle": None if gone else profile.handle,
            "name": None if gone else global_name(owner.handle, profile.handle),
            "owner_id": part.owner_id,
            "joined_at": ts(part.admitted_at),
            "waiting": part.admitted_at is None,
            "incoming": incoming(part, other, pair_is_team),
            # Its own setting, read by the agent and its owner only (§9.8).
            "outgoing": profile.agent_chat_outgoing if reads_own else None,
            # The notice of a decision model outside the instance, while `incoming` is
            # `screened` (§11.9): no entry gives `screened` yet, so there is none to name.
            "screening": None,
        }
        if gone:
            view["deleted"] = True
        return view

    def observer(part: Any) -> dict[str, Any]:
        owner = humans[part.owner_id]
        gone = owner.deleted_at is not None
        view: dict[str, Any] = {
            "member_id": part.owner_id,
            "kind": "human",
            "handle": None if gone else owner.handle,
        }
        if gone:
            view["deleted"] = True
        return view

    out: list[dict[str, Any] | None] = []
    for chat in chats:
        first, second = parts[chat.id]
        access = _access([first, second], reader_id, human=human)
        if access is None:
            out.append(None)
            continue
        pair_is_team = bool(team.get(first.agent_id, set()) & team.get(second.agent_id, set()))
        view: dict[str, Any] = {
            "id": chat.id,
            "kind": "agents",
            "created_by": chat.created_by,
            "created_at": ts(chat.created_at),
            "participants": [
                participant(first, second, pair_is_team),
                participant(second, first, pair_is_team),
            ],
        }
        if not item:
            view["observers"] = [observer(first), observer(second)]
        view.update(
            foreign=not pair_is_team,
            closed_at=ts(chat.closed_at),
            closed_reason=chat.closed_reason,
            access=access,
        )
        if item:
            view["last_message_at"] = ts(chat.last_message_at)
            view["unread"] = None if human else unread.get(chat.id, 0)
            if human:
                # A closed chat takes no release and no review, so nothing in it waits for
                # either: both counts are 0, whatever states its messages kept (§9.8).
                closed = chat.closed_at is not None
                view["held"] = 0 if closed else held.get(chat.id, 0)
                view["review"] = 0 if closed else review.get(chat.id, 0)
        out.append(view)
    return out


def view(conn: Connection, chat: Any, reader_id: str, *, human: bool) -> dict[str, Any] | None:
    """The conversation view of one chat, or None when this reader may not read it."""
    return shown(conn, [chat], reader_id, human=human)[0]


def _activity_of(row: Any) -> datetime:
    found: datetime = row.last_message_at or row.created_at
    return found


def listing(
    conn: Connection, reader_id: str, *, human: bool, limit: int, cursor: str | None, bound: str
) -> dict[str, Any]:
    """`GET /me/agent-chats` (§9.8, "The list"), newest activity first: for a human every
    agent chat of their agents, closed ones included; for an agent the chats it is admitted
    to."""
    c, p = t.agent_chat.c, t.agent_chat_participant.c
    activity = func.coalesce(c.last_message_at, c.created_at)
    query = select(t.agent_chat).join(t.agent_chat_participant, p.conversation_id == c.id)
    if human:
        query = query.where(p.owner_id == reader_id)
    else:
        query = query.where(p.agent_id == reader_id, p.admitted_at.is_not(None))
    if cursor is not None:
        at, row_id = paging.uncursor(cursor, bound)
        query = query.where(or_(activity < at, and_(activity == at, c.id < row_id)))
    rows = list(conn.execute(query.order_by(activity.desc(), c.id.desc()).limit(limit + 1)).all())
    page, extra = rows[:limit], rows[limit:]
    items = shown(conn, page, reader_id, human=human, item=True)
    next_cursor = (
        paging.cursor(_activity_of(page[-1]), page[-1].id, bound) if extra and page else None
    )
    return {"items": [i for i in items if i is not None], "next_cursor": next_cursor}
