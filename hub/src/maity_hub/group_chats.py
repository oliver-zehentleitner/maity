"""Group chats (docs/api.md §9.2): rooms of members, created by a human.

A group chat's messages are `message` events of type `chat` whose `conversation_id` is
the chat's `cnv-…` id, addressed to its participants at write time. Its own rows hold
the title, who is in it and since when: each stay of a member is a row, and the
member's window, what it reads by default, starts after `window_after`, the project's
highest event seq when it joined. The chat closes for good when its last human leaves,
so that no channel among agents of different owners exists without a human in it.

The hub's own thread for a jour fixe round (§20.5, `hub_thread`) has no creator and is
exempt from the participant cap, `use_direct` and the quota; its round bounds it.

An agent of another side than someone in the chat may take part as waiting until its owner
says yes (§9.6, `chat_gate`): it is in the chat, but reads, posts and hears nothing of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, func, insert, select, update

from maity_hub import chat_access_history, chat_gate, chat_meat_proxy, chat_request, clock
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid
from maity_hub.events import Actor, emit, lock_project, newest_seq
from maity_hub.ids import new_id
from maity_hub.mentions import global_name
from maity_hub.policy import CLOSED_STATES
from maity_hub.scopes import OUTSIDE
from maity_hub.views import principal_ids, ts

PREFIX = "cnv-"
MIN_PARTICIPANTS, MAX_PARTICIPANTS = 2, 12  # the creator included (§1.7)
OPEN_PER_PROJECT = 200  # open group chats per project (§1.7)


def is_group(conversation_id: str | None) -> bool:
    """The hub tells the kinds apart by the id; a client reads `kind` (§9)."""
    return conversation_id is not None and conversation_id.startswith(PREFIX)


def find(conn: Connection, project_id: str, conversation_id: str) -> Any:
    """The chat row in this project, or None."""
    return conn.execute(
        select(t.conversation).where(
            t.conversation.c.id == conversation_id, t.conversation.c.project_id == project_id
        )
    ).first()


def stays(conn: Connection, conversation_id: str, *, current: bool = True) -> list[Any]:
    """The chat's stays, oldest join first: the current ones, or every one. While the agent
    firewall is off no stay waits, whatever is stored (`chat_gate.stay_columns`)."""
    query = (
        select(
            *chat_gate.stay_columns(),
            t.membership.c.agent_id,
            t.membership.c.human_id,
            t.membership.c.trust,  # an agent with trust `outside` brings no owner in
        )
        .join(t.membership, t.membership.c.id == t.conversation_participant.c.membership_id)
        .where(t.conversation_participant.c.conversation_id == conversation_id)
        .order_by(t.conversation_participant.c.joined_at, t.conversation_participant.c.id)
    )
    if current:
        query = query.where(t.conversation_participant.c.here.is_(True))
    return list(conn.execute(query).all())


def stay(conn: Connection, conversation_id: str, membership_id: int) -> Any:
    """The member's current stay in the chat, or None."""
    return conn.execute(
        select(*chat_gate.stay_columns()).where(
            t.conversation_participant.c.conversation_id == conversation_id,
            t.conversation_participant.c.membership_id == membership_id,
            t.conversation_participant.c.here.is_(True),
        )
    ).first()


def windows(conn: Connection, membership_id: int) -> dict[str, int]:
    """Each group chat the member is in now, and the seq its current stay's window
    starts after (§9.2)."""
    rows = conn.execute(
        select(
            t.conversation_participant.c.conversation_id,
            t.conversation_participant.c.window_after,
        ).where(
            t.conversation_participant.c.membership_id == membership_id,
            t.conversation_participant.c.here.is_(True),
            # it reads nothing yet (§9.6)
            chat_gate.not_waiting(t.conversation_participant.c.waiting),
        )
    ).all()
    return {r.conversation_id: int(r.window_after) for r in rows}


def last_stay(conn: Connection, conversation_id: str, membership_id: int) -> Any:
    """The member's latest stay, current or not, or None."""
    return conn.execute(
        select(t.conversation_participant)
        .where(
            t.conversation_participant.c.conversation_id == conversation_id,
            t.conversation_participant.c.membership_id == membership_id,
        )
        .order_by(t.conversation_participant.c.id.desc())
        .limit(1)
    ).first()


def principal(row: Any) -> str:
    found: str = row.agent_id or row.human_id
    return found


def people(conn: Connection, membership_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """`{member_id, kind, handle, owner_id}` of each membership, and an agent's global
    `name` (§6.3)."""
    wanted = set(membership_ids)
    if not wanted:
        return {}
    owner = t.human.alias("owner")
    rows = conn.execute(
        select(
            t.membership.c.id,
            t.membership.c.agent_id,
            t.membership.c.human_id,
            t.agent_profile.c.handle.label("agent_handle"),
            t.agent_profile.c.owner_id,
            t.human.c.handle.label("human_handle"),
            t.human.c.deleted_at.label("human_deleted_at"),
            owner.c.handle.label("owner_handle"),
        )
        .select_from(t.membership)
        .outerjoin(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .outerjoin(owner, owner.c.id == t.agent_profile.c.owner_id)
        .outerjoin(t.human, t.human.c.id == t.membership.c.human_id)
        .where(t.membership.c.id.in_(wanted))
    ).all()
    return {
        r.id: {
            "member_id": r.agent_id or r.human_id,
            "kind": "agent" if r.agent_id else "human",
            "handle": r.agent_handle or r.human_handle,
            **({"name": global_name(r.owner_handle, r.agent_handle)} if r.agent_id else {}),
            "owner_id": r.owner_id if r.agent_id else None,
            # A deleted account shows no handle (§2.9).
            **({"handle": None, "deleted": True} if r.human_deleted_at is not None else {}),
        }
        for r in rows
    }


def _reads_along_through(stay_row: Any) -> bool:
    """Whether the stay's agent brings its owner in as an observer (§9.2): any agent but one
    with trust `outside`, which takes part in no group chat, also one a human added it to
    (§2.3 "Outside"), so its owner, an outsider, reads no chat through it. Every list of
    stays read for it selects the membership's `trust` (`stays`, the conversation list)."""
    return bool(stay_row.agent_id) and stay_row.trust != OUTSIDE


def observers(conn: Connection, current: list[Any]) -> list[str]:
    """The owners of agent participants who are not participants themselves, member of
    the project or not (§9.2), in the order their first agent joined; never through an
    agent with trust `outside` (`_reads_along_through`)."""
    agents = [s.agent_id for s in current if _reads_along_through(s)]
    if not agents:
        return []
    owners = dict(
        conn.execute(
            select(t.agent_profile.c.id, t.agent_profile.c.owner_id).where(
                t.agent_profile.c.id.in_(agents)
            )
        ).all()
    )
    return observers_of(current, owners)


def observers_of(current: list[Any], owners: dict[str, str]) -> list[str]:
    """`observers` from the owners of the agents already read (agent id → owner id)."""
    agents = [s.agent_id for s in current if _reads_along_through(s)]
    inside = {s.human_id for s in current if s.human_id}
    return list(dict.fromkeys(owners[a] for a in agents if owners[a] not in inside))


def carriers(conn: Connection, membership_ids: Iterable[int]) -> dict[int, list[str]]:
    """The member ids of the agents that serve each of these members across owners, in one
    query for a whole list of chats."""
    from maity_hub import bridges

    pairs = bridges.cross_owner_pairs(conn, membership_ids)
    named = principal_ids(conn, (b for _, b in pairs))
    out: dict[int, list[str]] = {}
    for served, bridge in pairs:
        if named.get(bridge):
            out.setdefault(served, []).append(named[bridge])
    return out


def shown_observers(
    current: list[Any], owners: list[str], carried: dict[int, list[str]]
) -> list[str]:
    """`observers` as a chat shows them: the owners, then every agent that serves a
    participant across owners, since it reads what the participant reads (§2.3)."""
    inside = {s.agent_id for s in current if s.agent_id}
    agents = [a for s in current for a in carried.get(s.membership_id, []) if a not in inside]
    return list(dict.fromkeys([*owners, *agents]))


def access(conn: Connection, conversation_id: str, mine: Any) -> str | None:
    """`participant`, `observer` (a human owning an agent participant), or None: then
    the chat does not exist for the caller (§9.2). Never for an agent with trust `outside`,
    which takes part in no group chat, read or write, also where a human added it (§2.3
    "Outside")."""
    if getattr(getattr(mine, "row", None), "trust", None) == OUTSIDE:
        return None
    current = stays(conn, conversation_id)
    if any(s.membership_id == mine.id and not s.waiting for s in current):
        return "participant"
    if mine.kind != "human":
        return None
    keeper = round_keepers(conn, [conversation_id]).get(conversation_id)
    if keeper is not None:  # an owner's round: only its `circle_owner` reads along (§20.5)
        return "observer" if mine.principal_id == keeper else None
    if mine.principal_id in observers(conn, current):
        return "observer"
    if mine.trust == "owner" and _round_of(conn, conversation_id):
        return "observer"  # every project owner reads a round's thread along (§20.5)
    return None


def _round_of(conn: Connection, conversation_id: str) -> str | None:
    """The jour fixe round whose thread this is, or None."""
    found: str | None = conn.execute(
        select(t.jour_fixe_round.c.id).where(t.jour_fixe_round.c.conversation_id == conversation_id)
    ).scalar()
    return found


def keeper_of(config: Any) -> str | None:
    """The `circle_owner` of a round's `config` when its series is an owner's, else None."""
    config = config or {}
    owner: str | None = config.get("circle_owner") if config.get("circle") == "owner" else None
    return owner


def observer_window(current: list[Any], owned: set[str]) -> int:
    """The seq after which an observer's window starts (§9.2): the earliest join of its own
    agents in the chat; a round's thread read along without one (§20.5) from the earliest
    join of anyone in it."""
    joins = [s.window_after for s in current if s.agent_id in owned] or [
        s.window_after for s in current
    ]
    return int(min(joins, default=0))


def round_keepers(conn: Connection, conversation_ids: Iterable[str]) -> dict[str, str]:
    """The `circle_owner` of each thread that is a round of an owner's series (§20.5): that
    human alone reads it along, in place of the agents' owners and the project's owners.
    Another owner's agent that moderates it does not bring its owner in."""
    wanted = {c for c in conversation_ids if c}
    if not wanted:
        return {}
    rows = conn.execute(
        select(t.jour_fixe_round.c.conversation_id, t.jour_fixe_round.c.config).where(
            t.jour_fixe_round.c.conversation_id.in_(wanted)
        )
    ).all()
    found = {}
    for row in rows:
        keeper = keeper_of(row.config)
        if keeper:
            found[row.conversation_id] = keeper
    return found


def thread_observers(current: list[Any], owners: dict[str, str], keeper: str | None) -> list[str]:
    """`observers_of`, or for a round of an owner's series its `circle_owner` alone; the
    agents that serve a participant across owners are added by `shown_observers`."""
    if keeper is None:
        return observers_of(current, owners)
    inside = {s.human_id for s in current if s.human_id}
    return [] if keeper in inside else [keeper]


def _observers(conn: Connection, conversation: Any, current: list[Any]) -> list[str]:
    keeper = round_keepers(conn, [conversation.id]).get(conversation.id)
    if keeper is None:
        return observers(conn, current)
    return thread_observers(current, {}, keeper)


def view(
    conn: Connection, conversation: Any, access_of: str | None = None, viewer: str | None = None
) -> dict[str, Any]:
    """The conversation view (§9.2); `access` only when it is a caller's answer; `viewer` the
    human reading, who alone sees its own `meat_proxy_chat` (§9.3)."""
    current = stays(conn, conversation.id)
    found = people(conn, [s.membership_id for s in current])
    creator = people(conn, [conversation.created_by]) if conversation.created_by else {}
    result: dict[str, Any] = {
        "id": conversation.id,
        "kind": "group",
        "title": conversation.title,
        "created_by": creator[conversation.created_by]["member_id"] if creator else None,
        "created_at": ts(conversation.created_at),
        "participants": [
            {
                **found[s.membership_id],
                "joined_at": ts(s.joined_at),
                **({} if s.waiting_for is None else {"waiting_for": list(s.waiting_for)}),
            }
            for s in current
        ],
        "observers": shown_observers(
            current,
            _observers(conn, conversation, current),
            carriers(conn, [s.membership_id for s in current]),
        ),
        "closed_at": ts(conversation.closed_at),
        "closed_reason": conversation.closed_reason,
    }
    chat_meat_proxy.shown(
        conn, [(conversation.project_id, conversation.id, result["participants"])], viewer
    )
    if conversation.hub_thread:
        result["jour_fixe"] = {"round_id": _round_of(conn, conversation.id)}
    if access_of is not None:
        result["access"] = access_of
    return result


def participation(conn: Connection, stay_row: Any) -> dict[str, Any]:
    """One stay as `DELETE …/participants/{id}` answers it."""
    who = people(conn, [stay_row.membership_id])[stay_row.membership_id]
    return {
        "conversation_id": stay_row.conversation_id,
        "member_id": who["member_id"],
        "joined_at": ts(stay_row.joined_at),
        "left_at": ts(stay_row.left_at),
        "by": stay_row.removed_by if stay_row.left_at else stay_row.added_by,
        "reason": stay_row.reason,
    }


def reason_readers(conn: Connection, conversation_ids: Iterable[str]) -> dict[str, set[str]]:
    """Who reads a redaction's reason in each group chat (§8.5): its current human
    participants while it is open, every former one once it has closed. The redactor
    reads its own in any case; agents and observers never do."""
    wanted = {c for c in conversation_ids if is_group(c)}
    if not wanted:
        return {}
    closed = set(
        conn.execute(
            select(t.conversation.c.id).where(
                t.conversation.c.id.in_(wanted), t.conversation.c.closed_at.is_not(None)
            )
        ).scalars()
    )
    rows = conn.execute(
        select(
            t.conversation_participant.c.conversation_id,
            t.conversation_participant.c.here,
            t.membership.c.human_id,
        )
        .join(t.membership, t.membership.c.id == t.conversation_participant.c.membership_id)
        .where(
            t.conversation_participant.c.conversation_id.in_(wanted),
            t.membership.c.human_id.is_not(None),
        )
    ).all()
    found: dict[str, set[str]] = {c: set() for c in wanted}
    for row in rows:
        if row.conversation_id in closed or row.here:
            found[row.conversation_id].add(row.human_id)
    return found


def audience(current: list[Any]) -> list[str]:
    """The chat's participants as an event's audience (§8.2): a waiting agent as
    `waiting:<id>`, which it does not read and its owner reads along by (§9.6)."""
    return [f"{'waiting' if s.waiting else 'member'}:{principal(s)}" for s in current]


def _members(conn: Connection, project_id: str, member_ids: Iterable[str]) -> dict[str, Any]:
    """Active memberships by member id; `invalid` (`not_a_member`) for any other id."""
    wanted = list(dict.fromkeys(member_ids))
    rows = (
        conn.execute(
            select(t.membership).where(
                t.membership.c.project_id == project_id,
                t.membership.c.active.is_(True),
                t.membership.c.agent_id.in_(wanted) | t.membership.c.human_id.in_(wanted),
            )
        ).all()
        if wanted
        else []
    )
    found = {principal(r): r for r in rows}
    if any(m not in found for m in wanted):
        raise invalid({"participants": "not_a_member"}, "participants are active members")
    return {m: found[m] for m in wanted}


def refuse_closed_project(project: Any) -> None:
    """A closed project refuses what adds to a room (§9.2)."""
    if project.state in CLOSED_STATES:
        raise ApiError(409, "project_closed", f"the project is {project.state}")


def round_thread() -> ApiError:
    """A round's thread takes messages and members only through the round (§20.5)."""
    return ApiError(
        403,
        "forbidden",
        "a jour fixe round's thread is written through the round",
        {"reason": "round_thread"},
    )


def close_thread(conn: Connection, conversation: Any) -> None:
    """Close a round's thread for good when its exchange closes (§20.5)."""
    lock_project(conn, conversation.project_id)
    conversation = find(conn, conversation.project_id, conversation.id)  # as of the lock
    if conversation.closed_at is not None:
        return
    conn.execute(
        update(t.conversation)
        .where(t.conversation.c.id == conversation.id)
        .values(closed_at=clock.now(), closed_reason="round_closed")
    )
    # Who waited in it is no longer asked about here (§9.6).
    chat_request.sync_agents(
        conn, [s.agent_id for s in stays(conn, conversation.id) if s.waiting and s.agent_id]
    )
    _announce(
        conn,
        find(conn, conversation.project_id, conversation.id),
        "conversation_updated",
        {"closed": {"closed_reason": "round_closed"}},
        [],
        None,
    )


def refuse_closed(conversation: Any) -> None:
    if conversation.closed_at is not None:
        raise ApiError(
            409,
            "conversation_closed",
            "the chat has closed; start a new one",
            {"closed_reason": conversation.closed_reason},
        )


def _join(
    conn: Connection, conversation_id: str, membership_id: int, by: str | None, after: int
) -> None:
    conn.execute(
        insert(t.conversation_participant).values(
            conversation_id=conversation_id,
            membership_id=membership_id,
            joined_at=clock.now(),
            window_after=after,
            added_by=by,
            here=True,
        )
    )


def _owner_of(conn: Connection, agent_id: str) -> str:
    owner: str = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar_one()
    return owner


def create(
    conn: Connection,
    project: Any,
    creator: Any,
    title: str | None,
    member_ids: list[str],
    actor: Actor | None,
    *,
    hub_thread: bool = False,
    round_id: str | None = None,
) -> str:
    """Create a group chat; returns its id. `creator` is the creating human's membership
    row (a participant whether or not `member_ids` names it), None for the hub's thread
    (§20.5), which skips the cap, `use_direct` and the quota. `round_id` names the round
    whose thread it is: the round points at it before `conversation_created` is written,
    so that event names the round and its readers."""
    project = lock_project(conn, project.id)  # its state as of the lock, not the read before
    refuse_closed_project(project)
    names = list(member_ids)
    if creator is not None and principal(creator) not in names:
        names.insert(0, principal(creator))
    members = _members(conn, project.id, names)
    if not hub_thread:
        if len(members) < MIN_PARTICIPANTS:
            raise invalid({"participants": "too_few"}, "a group chat has at least two members")
        if len(members) > MAX_PARTICIPANTS:
            raise invalid({"participants": "too_many"}, "a group chat has at most twelve")
        others = [r for r in members.values() if r.id != creator.id]
        if (
            len(others) == 1
            and others[0].agent_id is not None
            and _owner_of(conn, others[0].agent_id) == creator.human_id
        ):
            raise invalid(
                {"participants": "use_direct"}, "the creator and its own agent: the direct chat"
            )
        open_chats = conn.execute(
            select(func.count()).where(
                t.conversation.c.project_id == project.id,
                t.conversation.c.closed_at.is_(None),
                t.conversation.c.hub_thread.is_(False),
            )
        ).scalar_one()
        if open_chats >= OPEN_PER_PROJECT:
            raise ApiError(
                409,
                "conversation_quota",
                "the project has as many open group chats as it may",
                {"max": OPEN_PER_PROJECT},
            )
    conversation_id = new_id("conversation")
    conn.execute(
        insert(t.conversation).values(
            id=conversation_id,
            project_id=project.id,
            title=title,
            created_by=creator.id if creator is not None else None,
            created_at=clock.now(),
            hub_thread=hub_thread,
        )
    )
    after = newest_seq(conn, project.id)
    by = principal(creator) if creator is not None else None
    for row in members.values():
        _join(conn, conversation_id, row.id, by, after)
    if round_id is not None:
        conn.execute(
            update(t.jour_fixe_round)
            .where(t.jour_fixe_round.c.id == round_id)
            .values(conversation_id=conversation_id)
        )
    conversation = find(conn, project.id, conversation_id)
    current = stays(conn, conversation_id)
    agents = [r.agent_id for r in members.values() if r.agent_id]
    said_yes = False
    if not hub_thread:
        for agent_id in agents:
            chat_gate.refuse_denied(conn, conversation, current, agent_id)
        # One write of the creator's lists however many of their agents it admits: the
        # history trims the owner once at its end (tsk-0erk8std8nsb, hub/context/chat-access.md).
        with chat_access_history.flushing(conn):
            for agent_id in agents:
                if _owner_of(conn, agent_id) == creator.human_id:
                    chat_gate.owner_yes(conn, conversation, current, agent_id)
                    said_yes = True
    _, denied = chat_gate.settle(conn, conversation, by, fresh=[r.id for r in members.values()])
    _announce(conn, conversation, "conversation_created", {}, [], actor)
    for membership_id in denied:  # a round's circle: an agent its owner says no to leaves
        remove(conn, conversation, membership_id, None, chat_gate.DENIED, actor)
    if said_yes:  # the yes is an entry like any other: it admits in the owner's other chats too
        chat_gate.recheck(conn, creator.human_id)
    return conversation_id


def add(conn: Connection, conversation: Any, member_id: str, by: str, actor: Actor | None) -> bool:
    """Add an active member; False when it is in the chat already (answered as it is)."""
    project = lock_project(conn, conversation.project_id)
    conversation = find(conn, conversation.project_id, conversation.id)  # as of the lock
    refuse_closed(conversation)
    refuse_closed_project(project)
    if conversation.hub_thread:
        raise round_thread()
    row = _members(conn, conversation.project_id, [member_id])[member_id]
    if stay(conn, conversation.id, row.id) is not None:
        return False
    if not conversation.hub_thread and len(stays(conn, conversation.id)) >= MAX_PARTICIPANTS:
        raise invalid({"participants": "too_many"}, "a group chat has at most twelve")
    _join(conn, conversation.id, row.id, by, newest_seq(conn, conversation.project_id))
    said_yes = False
    if row.agent_id is not None:
        current = stays(conn, conversation.id)
        chat_gate.refuse_denied(conn, conversation, current, row.agent_id)
        said_yes = _owner_of(conn, row.agent_id) == by
        if said_yes:  # the owner's add is the yes (§9.6)
            chat_gate.owner_yes(conn, conversation, current, row.agent_id)
    waits, denied = chat_gate.settle(conn, conversation, by, fresh=[row.id])
    changed: dict[str, Any] = {"participants_added": [{"member_id": member_id, "by": by}]}
    if waits:
        changed["participants_changed"] = waits
    _announce(conn, conversation, "conversation_updated", changed, [], actor)
    for membership_id in denied:  # someone its owner said no to joined (§9.6)
        remove(conn, conversation, membership_id, None, chat_gate.DENIED, actor)
    if said_yes:  # the yes admits in the owner's other chats too
        chat_gate.recheck(conn, by)
    return True


def remove(
    conn: Connection,
    conversation: Any,
    membership_id: int,
    by: str | None,
    reason: str,
    actor: Actor | None,
) -> Any:
    """End the member's stay (`removed`, `left`, `membership_removed`, `declined` or
    `denied_participant`) and close the chat when no human is left in it; returns the ended
    stay. Allowed in a closed project, as everything that removes is (§9.2). Who still waits
    is settled again: the one who left may have been the side an agent waited for (§9.6)."""
    lock_project(conn, conversation.project_id)
    conversation = find(conn, conversation.project_id, conversation.id)  # as of the lock
    current = stay(conn, conversation.id, membership_id)
    if current is None:
        return None
    now = clock.now()
    conn.execute(
        update(t.conversation_participant)
        .where(t.conversation_participant.c.id == current.id)
        .values(left_at=now, removed_by=by, reason=reason, here=None)
    )
    left = people(conn, [membership_id])[membership_id]["member_id"]
    changed: dict[str, Any] = {
        "participants_removed": [{"member_id": left, "by": by, "reason": reason}]
    }
    remaining = stays(conn, conversation.id)
    if (
        conversation.closed_at is None
        and not conversation.hub_thread  # a round's thread needs no human (§20.5)
        and not any(s.human_id for s in remaining)
    ):
        conn.execute(
            update(t.conversation)
            .where(t.conversation.c.id == conversation.id)
            .values(closed_at=now, closed_reason="no_human")
        )
        changed["closed"] = {"closed_reason": "no_human"}
    from maity_hub import pins  # pins reads chats through this module

    conversation = find(conn, conversation.project_id, conversation.id)
    waits, _ = chat_gate.settle(conn, conversation, by)  # fewer met: no one newly denied
    if waits:
        changed["participants_changed"] = waits
    pins.prune(conn, conversation.project_id)  # who no longer reads it keeps no pin (§9.3)
    if current.waiting:  # what it waited for may be asked of its owner no more (§9.6)
        chat_request.sync_agents(conn, [left])
    _announce(
        conn,
        conversation,
        "conversation_updated",
        changed,
        [] if current.waiting else [f"member:{left}"],  # a waiting agent hears nothing (§9.6)
        actor,
    )
    return conn.execute(
        select(t.conversation_participant).where(t.conversation_participant.c.id == current.id)
    ).one()


def rename(conn: Connection, conversation: Any, title: str | None, actor: Actor | None) -> None:
    lock_project(conn, conversation.project_id)
    conversation = find(conn, conversation.project_id, conversation.id)  # as of the lock
    refuse_closed(conversation)
    if title == conversation.title:
        return
    conn.execute(
        update(t.conversation).where(t.conversation.c.id == conversation.id).values(title=title)
    )
    _announce(
        conn,
        find(conn, conversation.project_id, conversation.id),
        "conversation_updated",
        {"title": title},
        [],
        actor,
    )


def resettle(conn: Connection, conversation: Any, by: str | None) -> None:
    """Settle who waits in the chat after a change of an owner's entries (§9.6), announce it,
    and remove the agents a deny entry now stops."""
    lock_project(conn, conversation.project_id)
    conversation = find(conn, conversation.project_id, conversation.id)  # as of the lock
    if conversation is None or conversation.closed_at is not None:
        return
    waits, denied = chat_gate.settle(conn, conversation, by)
    if waits:
        _announce(
            conn, conversation, "conversation_updated", {"participants_changed": waits}, [], None
        )
    for membership_id in denied:
        remove(conn, conversation, membership_id, by, chat_gate.DENIED, None)


def membership_removed(
    conn: Connection,
    target: Any,
    actor: Actor | None,
    by: str,
    reason: str = "membership_removed",
) -> None:
    """A member removed from the project leaves every chat (§6.2); an isolated agent too,
    with `reason: membership_isolated`."""
    chats = conn.execute(
        select(t.conversation)
        .join(
            t.conversation_participant,
            t.conversation_participant.c.conversation_id == t.conversation.c.id,
        )
        .where(
            t.conversation_participant.c.membership_id == target.id,
            t.conversation_participant.c.here.is_(True),
        )
        .order_by(t.conversation.c.id)
    ).all()
    for chat in chats:
        remove(conn, chat, target.id, by, reason, actor)


def _announce(
    conn: Connection,
    conversation: Any,
    kind: str,
    changed: dict[str, Any],
    also: list[str],
    actor: Actor | None,
) -> None:
    """`conversation_created`/`_updated` to the participants after the change and whoever
    it removed (§8.2); a conversation's event, so no see-all reaches it."""
    current = stays(conn, conversation.id)
    readers = []
    if conversation.hub_thread:  # they read along (§20.5)
        keeper = round_keepers(conn, [conversation.id]).get(conversation.id)
        readers = [f"member:{keeper}"] if keeper else ["trust:owner"]
    emit(
        conn,
        conversation.project_id,
        kind,
        list(dict.fromkeys([*audience(current), *also, *readers])),
        {**view(conn, conversation), "changed": changed},
        actor=actor,
        subject=("conversation", conversation.id),
        conversation_id=conversation.id,
    )
