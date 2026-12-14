"""The direct conversation of an agent with trust `outside` and its own owner (docs/api.md §9.1,
"An outsider's agent and its owner"; tsk-ev7kk6f6y6kr).

A direct conversation needs both parties to be members (`routes.events.chat_parties`), except
where the agent holds trust `outside`: its owner, the human who owns its profile, need not be.
Such an owner holds no membership in the project, so where the chat code reads the human party's
membership row it reads an `OwnerParty` instead, which names no membership. Nobody else reads or
writes the conversation: the agent reaches it through `access.OUTSIDE_AGENT_CHAT` for its own
member id alone, the owner through `access.OWNER_CALLS` as an `Outsider`, and every other caller
is told it does not exist.

The owner's read mark is the `conversation_read` row keyed by the agent's membership and the
conversation's id (the agent's member id): a direct conversation's agent side reads by its event
cursor and never writes that row, the agent has exactly one owner, and the row goes with the
membership (hub/context/joins.md ca6ae088). It stays there while the owner is a member too
(`reader`), so joining or leaving neither resets nor splits it. Each message from the agent
writes the owner an account record `outside_chat` `{project, agent_id, seq}`, which is their
`chat` notification (§18.1): no project event reaches a human who is no member.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, and_, func, or_, select

from maity_hub import tables as t
from maity_hub import wakeups
from maity_hub.scopes import OUTSIDE

RECORD = "outside_chat"  # the account record of a message from the agent (§18.1)


@dataclass(frozen=True)
class OwnerParty:
    """The human party of an outside agent's direct conversation who is no member of its
    project, shaped like the membership row `chat_parties` returns where the chat code reads
    one. `id` names no membership row."""

    human_id: str
    id: None = None
    agent_id: None = None
    trust: None = None
    isolated_since: None = None
    isolation_windows: tuple[dict[str, int], ...] = ()


def is_outside(agent_row: Any) -> bool:
    """Whether a direct conversation's agent membership holds trust `outside`."""
    return getattr(agent_row, "trust", None) == OUTSIDE


def owner_party(human: Any) -> bool:
    """Whether a direct conversation's human party is an owner who is no member."""
    return isinstance(human, OwnerParty)


def mark(conn: Connection, agent_membership: int, agent_id: str) -> int:
    """How far the owner who is no member has read the conversation (§9.1)."""
    found = conn.execute(
        select(t.conversation_read.c.last_seq).where(
            t.conversation_read.c.reader == agent_membership,
            t.conversation_read.c.conversation_id == agent_id,
        )
    ).scalar()
    return int(found or 0)


def move_mark(
    conn: Connection, agent_membership: int, agent_id: str, seq: int, human_id: str
) -> None:
    """Move the owner's read mark up to `seq`, never back; their held bell looks again."""
    from maity_hub.conversation_list import move_read_mark

    if conn.dialect.name == "postgresql":
        wakeups.ring(conn, "bell", human_id)
    move_read_mark(conn, agent_membership, agent_id, seq)


def _agents(
    conn: Connection,
    human_id: str,
    project_ids: list[str] | None = None,
    *,
    members_too: bool = False,
) -> list[Any]:
    """The active memberships with trust `outside` of the human's agents in projects the human
    is no active member of, with the project row's id: the outside chats they have. With
    `members_too` also those in projects the human is a member of, where the human's read mark
    of the chat stays on the agent's membership all the same (`reader`)."""
    return list(conn.execute(_agents_query(human_id, project_ids, members_too)).all())


def _agents_query(human_id: str, project_ids: list[str] | None, members_too: bool) -> Any:
    m = t.membership.c
    own = t.membership.alias("own")
    member = (
        select(own.c.id)
        .where(
            own.c.project_id == m.project_id,
            own.c.human_id == human_id,
            own.c.active.is_(True),
        )
        .correlate(t.membership)
        .exists()
    )
    query = (
        select(t.membership)
        .join(t.agent_profile, t.agent_profile.c.id == m.agent_id)
        .where(
            m.active.is_(True),
            m.trust == OUTSIDE,
            t.agent_profile.c.owner_id == human_id,
        )
        .order_by(m.project_id, t.agent_profile.c.handle)
    )
    if not members_too:
        query = query.where(~member)
    if project_ids is not None:
        query = query.where(m.project_id.in_(project_ids))
    return query


@dataclass(frozen=True)
class Chat:
    """One outside chat of a human, as `chats` reads it: the agent's membership row, the
    human's read mark (0 without one), the agent's messages past it, the newest message."""

    agent: Any
    mark: int
    unread: int = 0
    last: Any = None


def chats(
    conn: Connection,
    human_id: str,
    project_ids: list[str] | None = None,
    *,
    members_too: bool = False,
    unread: bool = True,
    last: bool = False,
) -> list[Chat]:
    """The human's outside chats as `_agents` lists them, in its order, each with its mark,
    with `unread` the agent's messages past it (as `unread` counts them) and with `last` the
    newest message (as `entries` shows it): a statement each, however many chats
    (tsk-cegwjfz94y97). The counts and the newest messages are grouped by the agent's
    membership; the newest is the highest seq joined back to its row, as
    `conversation_list._latest` reads it, which every engine runs alike."""
    m, e, r = t.membership.c, t.event.c, t.conversation_read.c
    on_mark = and_(r.reader == m.id, r.conversation_id == m.agent_id)
    seen = func.coalesce(r.last_seq, 0)
    rows = conn.execute(
        _agents_query(human_id, project_ids, members_too)
        .outerjoin(t.conversation_read, on_mark)
        .add_columns(seen.label("owner_mark"))
    ).all()
    if not rows:
        return []
    ids = [row.id for row in rows]
    in_chat = and_(
        e.project_id == m.project_id, e.conversation_id == m.agent_id, e.kind == "message"
    )
    counts: dict[int, int] = {}
    if unread:
        counted = (
            select(m.id, func.count())
            .select_from(
                t.membership.join(t.event, and_(in_chat, e.actor_membership == m.id)).outerjoin(
                    t.conversation_read, on_mark
                )
            )
            .where(m.id.in_(ids), e.seq > seen)
            .group_by(m.id)
        )
        counts = {int(member): int(n) for member, n in conn.execute(counted)}
    lasts: dict[int, Any] = {}
    if last:
        newest = (
            select(m.id.label("chat_of"), func.max(e.seq).label("seq"))
            .select_from(t.membership.join(t.event, in_chat))
            .where(m.id.in_(ids))
            .group_by(m.id)
            .subquery()
        )
        lasts = {
            int(row.chat_of): row
            for row in conn.execute(
                select(t.event, newest.c.chat_of).join(newest, e.seq == newest.c.seq)
            )
        }
    return [
        Chat(row, int(row.owner_mark), counts.get(row.id, 0), lasts.get(row.id)) for row in rows
    ]


def owner_reads(conn: Connection, project_id: str, human_id: str, conversation_id: str) -> bool:
    """Whether the human, no member of the project, is the owner party of the conversation:
    `conversation_id` is an active agent membership with trust `outside` there whose profile
    the human owns."""
    return any(row.agent_id == conversation_id for row in _agents(conn, human_id, [project_id]))


def owned(conn: Connection, human_id: str) -> list[Any]:
    """The active memberships with trust `outside` of the human's agents, in every project,
    member or not: each holds the human's read mark of its chat (`reader`)."""
    return _agents(conn, human_id, members_too=True)


def owner_marks(
    conn: Connection, human_id: str, project_ids: list[str] | None = None
) -> dict[tuple[str, str], int]:
    """Per `(project id, conversation id)` of the human's outside chats, member of the project
    or not, how far the human has read it: the mark on the agent's membership (`reader`)."""
    return {
        (chat.agent.project_id, chat.agent.agent_id): chat.mark
        for chat in chats(conn, human_id, project_ids, members_too=True, unread=False)
    }


def reader(conn: Connection, project_id: str, human_id: str, conversation_id: str, own: int) -> int:
    """Whose `conversation_read` row holds the human's read mark of a direct conversation: for
    an agent of theirs with trust `outside` the agent's membership, also once the human is a
    member (`own`, their membership), so the mark neither resets nor splits when they join or
    leave (§9.1, the same conversation member or not); else `own`."""
    found = next(
        (
            row.id
            for row in _agents(conn, human_id, [project_id], members_too=True)
            if row.agent_id == conversation_id
        ),
        None,
    )
    return own if found is None else int(found)


def others_messages(own: int | None, principal: str | None = None) -> Any:
    """SQL for the messages someone other than the reader whose membership is `own` and whose
    id is `principal` wrote: a member's, or one of an owner who is no member (`actor_human_id`,
    no membership) unless that owner is the reader, who wrote it before they joined. An owner
    who is no member (`own` None) counts the messages of a membership."""
    if own is None:
        return t.event.c.actor_membership.is_not(None)
    outside = and_(t.event.c.actor_membership.is_(None), t.event.c.actor_human_id.is_not(None))
    if principal is not None:
        outside = and_(outside, t.event.c.actor_human_id != principal)
    return or_(t.event.c.actor_membership != own, outside)


def person(conn: Connection, human_id: str) -> dict[str, Any]:
    """The owner who is no member as a participant shows (§9.3): `{member_id, kind, handle,
    owner_id}`, a deleted account without its handle (§2.9)."""
    row = conn.execute(
        select(t.human.c.handle, t.human.c.deleted_at).where(t.human.c.id == human_id)
    ).first()
    found: dict[str, Any] = {
        "member_id": human_id,
        "kind": "human",
        "handle": row.handle if row is not None else None,
        "owner_id": None,
    }
    if row is not None and row.deleted_at is not None:
        found |= {"handle": None, "deleted": True}
    return found


def _unread(conn: Connection, agent_row: Any, seen: int) -> int:
    counted = select(func.count()).where(
        t.event.c.project_id == agent_row.project_id,
        t.event.c.kind == "message",
        t.event.c.conversation_id == agent_row.agent_id,
        t.event.c.seq > seen,
        t.event.c.actor_membership == agent_row.id,
    )
    return int(conn.execute(counted).scalar_one())


def unread(conn: Connection, agent_row: Any) -> int:
    """The agent's messages after the owner's read mark (§9.1)."""
    return _unread(conn, agent_row, mark(conn, agent_row.id, agent_row.agent_id))


def unread_by_project(conn: Connection, human_id: str) -> dict[str, int]:
    """Per project id the unread messages of the human's outside chats, in projects they are
    no member of: what `counts.chat` and `totals.unread` add for them (§9.3, §18.2)."""
    totals: dict[str, int] = {}
    for chat in chats(conn, human_id):
        totals[chat.agent.project_id] = totals.get(chat.agent.project_id, 0) + chat.unread
    return totals


def entries(
    conn: Connection, human_id: str, project_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    """The human's outside chats as direct items of a conversation list (§9.3), in projects
    they are no member of; `project_ids` narrows them to those. Each carries `_activity` and
    `_project` for the caller to sort and label by, as `conversation_list.direct_entries`."""
    from maity_hub import chat_meat_proxy, conversation_list, group_chats
    from maity_hub.views import ts

    found_chats = chats(conn, human_id, project_ids, last=True)
    if not found_chats:
        return []
    people = group_chats.people(conn, [c.agent.id for c in found_chats])
    owner = person(conn, human_id)
    found = []
    for chat in found_chats:
        agent, last = chat.agent, chat.last
        sender = None
        if last is not None:  # else the owner's, who may have written it as a member then
            sender = agent.agent_id if last.actor_membership == agent.id else human_id
        found.append(
            {
                "id": agent.agent_id,
                "kind": "direct",
                "agent_id": agent.agent_id,
                "title": None,
                "participants": [
                    conversation_list.short(dict(owner)),
                    conversation_list.short(people[agent.id]),
                ],
                "access": "party",
                "closed_at": None,
                "last_message_at": ts(last.at) if last is not None else None,
                "unread": chat.unread,
                "mentions_unread": 0,
                "last_message": conversation_list.preview(last, sender),
                "_activity": last.at if last is not None else agent.joined_at,
                "_project": agent.project_id,
            }
        )
    chat_meat_proxy.shown(
        conn, [(e["_project"], e["id"], e["participants"]) for e in found], human_id
    )
    return found


def notify(conn: Connection, project_id: str, agent_row: Any, human: Any, seq: int) -> None:
    """A message from the agent to an owner who is no member: the owner's account record
    `outside_chat` `{project, agent_id, seq}`, never the body (§9.1, §18.1)."""
    if not owner_party(human):
        return  # a member reads the message as an event, and its bell from it
    from maity_hub.notifications import records

    records.write(
        conn,
        human.human_id,
        RECORD,
        {"project": project_id, "agent_id": agent_row.agent_id, "seq": seq},
    )


def record_live(conn: Connection, human_id: str, data: dict[str, Any]) -> Any:
    """The agent membership an `outside_chat` record names, while its owner still reads that
    conversation as an owner who is no member (§9.1, "Lifetime"); else None."""
    project_id, agent_id = data.get("project"), data.get("agent_id")
    if not isinstance(project_id, str) or not isinstance(agent_id, str):
        return None
    return next(
        (row for row in _agents(conn, human_id, [project_id]) if row.agent_id == agent_id), None
    )


__all__ = [
    "RECORD",
    "Chat",
    "OwnerParty",
    "chats",
    "entries",
    "is_outside",
    "mark",
    "move_mark",
    "notify",
    "others_messages",
    "owned",
    "owner_marks",
    "owner_party",
    "owner_reads",
    "person",
    "reader",
    "record_live",
    "unread",
    "unread_by_project",
]
