"""Who of a group chat's agents is admitted and who waits (docs/api.md §9.6, "Waiting").

A human and the agents that human owns are one side. An agent is admitted to a chat when, for
every participant on another side, its owner's allow entries cover the pair and no deny entry of
its owner names that participant, the participant's side or the chat's project. A bridge that
serves a participant across owners (§2.3) counts as a participant on its owner's side.

An agent that is not admitted waits: its stay holds the human of each side it waits for
(`waiting_for`), it is in no audience of the chat's events (`waiting:<id>` instead of
`member:<id>`, which its owner reads along by), reads and posts nothing and is woken by nothing.
An agent a deny entry stops leaves the chat with `reason: "denied_participant"`.

A work message from another side (`GATED_WORK`) is gated the same way, per message: `hold`
takes each agent it reaches that is not admitted for its author out of its audience and names it
`held:<id>`, which its owner reads along by; a lead's message passes, and so does the card's own
flow the caller names (`passes`: an update's watchers by a watch of their own, a review result's
author and two leads). A request (§7) and a ticker item's `to` (§17.6) pass the same judging,
`gate`.

`settle` is the one place that writes the state: every change of who is in a chat, and every
change of an owner's entries, ends in it. It hands the owners whose agents waited or wait to
`chat_request.sync`, which keeps the request to each owner (§9.6, "The request").

All of it runs only while the switch is on (`MAITY_AGENT_FIREWALL`, §9.6, "The switch";
req-5tngzfgp3nne o2, context/chat.md). Off, the default, `settle` writes nothing,
`gate` and `hold` pass every audience, a deny entry stops no one, the owner's add writes no
entry, and every read of the marks (`stay_columns`, `not_waiting`, `waiting`) sees no agent
waiting, so marks written while it was on, or by revision 20261113010000 in 0.1.0a6, are kept
and inert. The entries stay editable either way. A hub started with it on judges every open
chat once before it serves (`switch_on`).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from sqlalchemy import Connection, false, insert, null, select, true, update
from sqlalchemy.sql.elements import ColumnElement

from maity_hub import agent_owners, chat_access, chat_access_history, clock
from maity_hub import tables as t
from maity_hub.errors import ApiError
from maity_hub.ids import new_id
from maity_hub.scopes import tokens_of

DENIED = "denied_participant"
# MAITY_AGENT_FIREWALL, set from the settings by every app and before the one-time start work
# (`configure`): whether the gate is on. Off by default (§9.6, "The switch").
ON = False
# Whether a jour fixe round's moderator that waits in the round's thread is held back from
# its own writes too (the statement, a further step, the report), as from the steps it is
# eligible for (§9.6): on, by the maintainer's answer o2 to req-a89crp06kjf3 ("gesperrt bis
# Owner zustimmt", the request's wording). The one switch point: `moderator_held` reads it,
# `jourfixe.exchange` and `jourfixe.triage` ask that.
MODERATOR_WAITS = True
# The work messages an owner's yes gates like chat (§9.6, "Free work messages from another
# side"): every message type that takes a `to` (all of `routes/events.MESSAGE_TYPES` but `chat`,
# which has its own gate). An `update` and a `review_result` are gated too, for every agent they
# reach beyond the card's own flow, which `post_message` hands `hold` as `passes`. The
# maintainer's o2 of 2026-11-12 is "for now": this set, read by `hold` alone, is the one switch
# point; empty, every work message reaches as before.
GATED_WORK = frozenset(
    {
        "notice",
        "blocker",
        "handover",
        "interface_change",
        "go_request",
        "update",
        "review_result",
    }
)
LEAD_TRUSTS = frozenset({"owner", "admin"})


def configure(on: bool) -> None:
    """Switch the gate on or off for this process (`Settings.agent_firewall`)."""
    global ON
    ON = on


def stay_columns() -> list[Any]:
    """The columns of a `conversation_participant` read: the table as is while the gate is on;
    off, `waiting` false and `waiting_for` null on every stay, whatever is stored."""
    p = t.conversation_participant
    if ON:
        return [p]
    kept = [c for c in p.c if c.name not in ("waiting", "waiting_for")]
    return [*kept, false().label("waiting"), null().label("waiting_for")]


def not_waiting(column: Any) -> ColumnElement[bool]:
    """A query's condition that a stay does not wait (`conversation_participant.waiting`):
    always true while the gate is off."""
    return column.is_(False) if ON else true()


@dataclass(frozen=True)
class Party:
    """Someone a chat's agent meets: a participant, or a bridge serving one across owners."""

    member_id: str
    kind: str  # human, agent
    side: str  # the human, or the agent's owner


@dataclass
class _Entries:
    """One owner's entries, with the agents each names on each side."""

    rows: list[Any] = field(default_factory=list)
    own: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    theirs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))


@dataclass(frozen=True)
class Verdict:
    """`waiting_for` as stored (None: the agent's side is the only one), and whether a deny
    entry stops the agent."""

    waiting_for: list[str] | None
    denied: bool


def parties(conn: Connection, current: list[Any]) -> list[Party]:
    """The chat's participants and the bridges serving them across owners, each once."""
    from maity_hub import group_chats  # group_chats calls this module

    carried = group_chats.carriers(conn, [s.membership_id for s in current])
    bridges = [b for s in current for b in carried.get(s.membership_id, [])]
    ids = [a for a in (*(s.agent_id for s in current), *bridges) if a]  # a human stay: none
    # In chunks of 500 by design (one statement up to 500 ids): under bind-parameter limits.
    owners = agent_owners.owners_of(conn, ids)
    found: dict[str, Party] = {}
    for s in current:
        if s.agent_id:
            found[s.agent_id] = Party(s.agent_id, "agent", owners[s.agent_id])
        else:
            found[s.human_id] = Party(s.human_id, "human", s.human_id)
    for bridge in bridges:
        found.setdefault(bridge, Party(bridge, "agent", owners[bridge]))
    return list(found.values())


def _entries(conn: Connection, owners: Iterable[str]) -> dict[str, _Entries]:
    wanted = set(owners)
    found: dict[str, _Entries] = defaultdict(_Entries)
    if not wanted:
        return found
    c, g = t.chat_access.c, t.chat_access_agent.c
    rows = conn.execute(select(t.chat_access).where(c.human_id.in_(wanted))).all()
    by_id = {r.id: r.human_id for r in rows}
    for r in rows:
        found[r.human_id].rows.append(r)
    if by_id:
        for entry_id, side, agent_id in conn.execute(
            select(g.entry_id, g.side, g.agent_id).where(g.entry_id.in_(list(by_id)))
        ):
            entries = found[by_id[entry_id]]
            (entries.own if side == chat_access.OWN else entries.theirs)[entry_id].add(agent_id)
    return found


def _names_agent(entry: Any, entries: _Entries, agent_id: str) -> bool:
    return bool(entry.agents_all) or agent_id in entries.own[entry.id]


def _allows(entry: Any, entries: _Entries, party: Party, project_id: str | None, now: Any) -> bool:
    """Whether the allow entry covers `party`, met in `project_id` or, with None, in no project
    (an agent chat, §9.8). With no project only a side's entry can cover: a `project` entry
    names a project and never matches None. In a project an entry with `incoming: "manual"`
    covers nobody and counts as no entry (§9.6, "In a project nothing changes"): the chat mode
    is a mode of the agent chat alone. With no project it covers the pair as any other."""
    if entry.kind != chat_access.ALLOW:
        return False
    if entry.until is not None and entry.until <= now:
        return False  # an allow entry whose `until` has passed covers nothing
    if entry.project_id is not None:
        return project_id is not None and bool(entry.project_id == project_id)
    if project_id is not None and entry.incoming == chat_access.MANUAL:
        return False
    if entry.owner_id != party.side:
        return False
    if party.kind == "human":
        return bool(entry.their_human)
    if entry.their_agents == chat_access.ALL:
        return True
    return entry.their_agents == chat_access.LIST and party.member_id in entries.theirs[entry.id]


def _denies(entry: Any, party: Party, project_id: str | None) -> bool:
    """Whether the deny entry names `party`, its side, or the project it is met in. Each
    subject is compared only where the entry has it: an entry that names no project never
    matches a judgement made with no project (`project_id` None), and one that names a
    project never matches there either."""
    if entry.kind != chat_access.DENY:
        return False
    return bool(
        (entry.owner_id is not None and entry.owner_id == party.side)
        or (entry.subject_human_id is not None and entry.subject_human_id == party.member_id)
        or (entry.subject_agent_id is not None and entry.subject_agent_id == party.member_id)
        or (
            entry.project_id is not None
            and project_id is not None
            and entry.project_id == project_id
        )
    )


def judge(
    agent_id: str,
    owner: str,
    met: list[Party],
    entries: _Entries,
    project_id: str | None,
) -> Verdict:
    """The verdict on one agent of `owner` meeting `met` in a chat of `project_id`, or, with
    None, in no project: there only the entries that name a side, a human or an agent count."""
    others = [p for p in met if p.side != owner]
    if not others:
        return Verdict(None, False)
    now = clock.now()
    mine = [e for e in entries.rows if _names_agent(e, entries, agent_id)]
    waiting: list[str] = []
    for party in others:
        if any(_denies(e, party, project_id) for e in mine):
            return Verdict(None, True)
        if not any(_allows(e, entries, party, project_id, now) for e in mine):
            waiting.append(party.side)
    return Verdict(sorted(set(waiting)), False)


@dataclass(frozen=True)
class Pair:
    """What one owner's entries say of their agent and one agent of another owner, met in no
    project (an agent chat, §9.8): whether a deny entry covers the pair, and the allow entries
    that cover it now, an entry whose `until` has passed left out."""

    denied: bool
    allows: list[Any]


def pair(agent_id: str, other: Party, entries: _Entries) -> Pair:
    """`Pair` for `agent_id`, whose owner's entries are `entries`, and `other`: the judgement
    `judge` makes with no project, with the entries that made it."""
    now = clock.now()
    mine = [e for e in entries.rows if _names_agent(e, entries, agent_id)]
    return Pair(
        any(_denies(e, other, None) for e in mine),
        [e for e in mine if _allows(e, entries, other, None, now)],
    )


def pair_of(conn: Connection, agent_id: str, owner: str, other: Party) -> Pair:
    """`pair` with `owner`'s entries read now."""
    return pair(agent_id, other, _entries(conn, [owner])[owner])


def team_projects(conn: Connection, agent_ids: Iterable[str]) -> dict[str, set[str]]:
    """Per agent, the projects in which it holds an active membership that is not isolated
    and has another trust than `outside`: the memberships a team pair is made of (§9.6, "Team
    and foreign"). An agent with none is missing."""
    from maity_hub.chunks import chunks

    m = t.membership.c
    found: dict[str, set[str]] = defaultdict(set)
    for part in chunks(sorted(set(agent_ids))):
        for agent_id, project_id in conn.execute(
            select(m.agent_id, m.project_id).where(
                m.agent_id.in_(part),
                m.active.is_(True),
                m.isolated_since.is_(None),
                m.trust != "outside",
            )
        ):
            found[agent_id].add(project_id)
    return found


def team_projects_of_human(conn: Connection, human_id: str) -> set[str]:
    """`team_projects` for a human: the projects in which the human holds such a membership.
    §9.6 defines a team pair for an agent and a member on another side, so the human of a side
    is one too; only the request's `foreign` asks it of a human (`chat_request._foreign`)."""
    m = t.membership.c
    return set(
        conn.execute(
            select(m.project_id).where(
                m.human_id == human_id,
                m.active.is_(True),
                m.isolated_since.is_(None),
                m.trust != "outside",
            )
        ).scalars()
    )


def team_pair(conn: Connection, agent_id: str, other_id: str) -> bool:
    """Whether two agents are a team pair now (§9.6, "Team and foreign", the one definition):
    there is a project in which both hold an active membership that is not isolated, neither
    with trust `outside`. Every other pair is foreign. Judged for the two of them, not for
    their owners, each time it matters."""
    found = team_projects(conn, [agent_id, other_id])
    return bool(found.get(agent_id, set()) & found.get(other_id, set()))


def verdicts(conn: Connection, conversation: Any, current: list[Any]) -> dict[int, Verdict]:
    """The verdict on each agent participant of the chat, by membership id."""
    met = parties(conn, current)
    owners = {p.member_id: p.side for p in met if p.kind == "agent"}
    agents = [s for s in current if s.agent_id]
    entries = _entries(conn, {owners[s.agent_id] for s in agents})
    project_id = conversation.project_id
    return {
        s.membership_id: judge(
            s.agent_id, owners[s.agent_id], met, entries[owners[s.agent_id]], project_id
        )
        for s in agents
    }


def refuse_denied(conn: Connection, conversation: Any, current: list[Any], agent_id: str) -> None:
    """`forbidden` (`chat_denied`) when a deny entry of the agent's owner names someone in the
    chat or its project: the caller learns that the owner said no, not to whom (§9.6). Nothing
    while the gate is off."""
    if not ON:
        return
    met = parties(conn, current)
    owner = agent_owners.owners_of(conn, [agent_id])[agent_id]
    if judge(agent_id, owner, met, _entries(conn, [owner])[owner], conversation.project_id).denied:
        raise ApiError(
            403,
            "forbidden",
            "the agent's owner does not let it chat with someone here",
            {"reason": "chat_denied"},
        )


def lock_for_yes(conn: Connection, owner: str, project_id: str, agent_ids: Iterable[str]) -> None:
    """Before a chat write in `project_id` that may be `owner`'s yes for some of `agent_ids`
    (§9.6, the owner's add): when one of them is the owner's, take the owner's human row, then
    the project of each open chat of the owner's agents and `project_id`, in ascending order.
    That is the order a write under `/me/chat-access` takes them in (`chat_access._lock`, then
    `recheck`), so `owner_yes` counts and writes the owner's entries under the human's lock and
    the `recheck` after it takes no project lock out of order. Without such an agent, nothing."""
    if owner not in agent_owners.owners_of(conn, [a for a in agent_ids if a]).values():
        return
    from maity_hub import events

    chat_access._lock(conn, owner)
    for found in sorted({project_id, *(c.project_id for c in chats_of_owner(conn, owner))}):
        events.lock_project(conn, found)


@chat_access_history.flushes
def owner_yes(conn: Connection, conversation: Any, current: list[Any], agent_id: str) -> None:
    """The owner's add is the yes (§9.6): an allow entry for the agent and each other side in
    the chat now, `their_agents` that side's agents in it and `their_human` whether its human
    is, with no `duration`. While the gate is off the add is no yes and writes no entry."""
    if not ON:
        return
    met = parties(conn, current)
    owner = agent_owners.owners_of(conn, [agent_id])[agent_id]
    sides: dict[str, tuple[list[str], bool]] = {}
    for party in met:
        if party.side == owner:
            continue
        agents, human = sides.get(party.side, ([], False))
        if party.kind == "agent":
            agents = [*agents, party.member_id]
        else:
            human = True
        sides[party.side] = (agents, human)
    now = clock.now()
    for side, (agents, human) in sorted(sides.items()):
        chat_access._room(conn, owner)
        entry_id = new_id("chat_access")
        conn.execute(
            insert(t.chat_access).values(
                id=entry_id,
                human_id=owner,
                kind=chat_access.ALLOW,
                agents_all=False,
                owner_id=side,
                their_agents=chat_access.LIST if agents else chat_access.NONE,
                their_human=human,
                by=owner,
                since=now,
            )
        )
        chat_access._write_agents(conn, entry_id, [agent_id], agents)
        chat_access_history.created(
            conn,
            entry_id,
            chat_access_history.Cause(
                chat_access_history.CHAT_ADD,
                conversation=chat_access_history.chat_of(conn, conversation),
            ),
        )


def settle(
    conn: Connection,
    conversation: Any,
    by: str | None,
    *,
    fresh: Iterable[int] = (),
) -> tuple[list[dict[str, Any]], list[int]]:
    """Write who of the chat's agents waits, under the project lock the caller holds: the
    `participants_changed` items of the stays whose `waiting_for` changed (not of the `fresh`
    ones, which the change that brought them in names), and the membership ids a deny entry
    stops, which the caller removes. An agent admitted now reads from here on: its window
    starts at the admission (§9.6). While the gate is off nothing is written or asked: the
    stored marks stay as they are, and every read sees them as no one waiting."""
    from maity_hub import events, group_chats

    if not ON:
        return [], []
    current = group_chats.stays(conn, conversation.id)
    if conversation.closed_at is not None:
        _ask(conn, [s for s in current if s.waiting])
        return [], []
    judged = verdicts(conn, conversation, current)
    changed: list[dict[str, Any]] = []
    denied: list[int] = []
    fresh = set(fresh)
    top: int | None = None
    for s in current:
        verdict = judged.get(s.membership_id)
        if verdict is None:
            continue
        if verdict.denied:
            denied.append(s.membership_id)
            continue
        wanted = verdict.waiting_for
        if wanted == s.waiting_for:
            continue
        values: dict[str, Any] = {"waiting_for": wanted, "waiting": bool(wanted)}
        if s.waiting and not wanted:
            top = events.newest_seq(conn, conversation.project_id) if top is None else top
            values["window_after"] = top
        conn.execute(
            update(t.conversation_participant)
            .where(t.conversation_participant.c.id == s.id)
            .values(values)
        )
        if s.membership_id not in fresh and (s.waiting_for is not None or wanted):
            changed.append({"member_id": s.agent_id, "by": by, "waiting_for": wanted})
    _ask(
        conn,
        [
            s
            for s in current
            if s.waiting or (s.membership_id in judged and judged[s.membership_id].waiting_for)
        ],
    )
    return changed, denied


def _ask(conn: Connection, stays: list[Any]) -> None:
    """The request to the owner of each agent that waited or waits in the chat (§9.6)."""
    from maity_hub import chat_request

    chat_request.sync_agents(conn, [s.agent_id for s in stays if s.agent_id])


def waiting(conn: Connection, conversation_id: str, membership_id: int) -> bool:
    """Whether the member takes part in the chat as waiting now; never while the gate is off."""
    if not ON:
        return False
    found = conn.execute(
        select(t.conversation_participant.c.waiting).where(
            t.conversation_participant.c.conversation_id == conversation_id,
            t.conversation_participant.c.membership_id == membership_id,
            t.conversation_participant.c.here.is_(True),
        )
    ).scalar()
    return bool(found)


def moderator_held(conn: Connection, conversation_id: str | None, membership_id: int) -> bool:
    """Whether the round's moderator is held back from its writes (the statement, a further
    step, the report): only when `MODERATOR_WAITS` is on and it waits in the round's thread."""
    return bool(
        MODERATOR_WAITS and conversation_id and waiting(conn, conversation_id, membership_id)
    )


def refuse_waiting() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "the agent waits for its owner's yes before it takes part in this chat",
        {"reason": "waiting"},
    )


def chats_of_owner(conn: Connection, owner: str) -> list[Any]:
    """The open group chats any agent of `owner` is in, by project and id: the chats a change
    of the owner's entries may admit an agent to or let it wait in."""
    p, m, a, c = (
        t.conversation_participant.c,
        t.membership.c,
        t.agent_profile.c,
        t.conversation.c,
    )
    return list(
        conn.execute(
            select(t.conversation)
            .where(
                c.closed_at.is_(None),
                c.id.in_(
                    select(p.conversation_id)
                    .join(t.membership, m.id == p.membership_id)
                    .join(t.agent_profile, a.id == m.agent_id)
                    .where(p.here.is_(True), a.owner_id == owner)
                ),
            )
            .order_by(c.project_id, c.id)
        ).all()
    )


def served(conn: Connection, membership_id: int) -> None:
    """After a connection across owners that serves this member starts or ends (§2.3): the
    bridge counts on its owner's side in the member's open chats, so settle them again.
    Nothing while the gate is off."""
    from maity_hub import chat_request, group_chats

    if not ON:
        return

    p, c = t.conversation_participant.c, t.conversation.c
    chats = conn.execute(
        select(t.conversation)
        .join(t.conversation_participant, p.conversation_id == c.id)
        .where(p.membership_id == membership_id, p.here.is_(True), c.closed_at.is_(None))
        .order_by(c.id)
    ).all()
    with chat_request.deferred(conn):
        for chat in chats:
            group_chats.resettle(conn, chat, None)


def recheck(conn: Connection, owner: str) -> None:
    """After a change of the owner's entries (§9.6): settle each open chat of the owner's
    agents and announce what changed; an agent a new deny entry stops leaves. Nothing while
    the gate is off: the entries wait for it to be switched on (`switch_on`).

    The owner's agent chats (§9.8) are judged first and whether the gate is on or off, since
    such a chat exists only through the entries: a waiting agent an allow entry now covers is
    admitted, and a deny entry that covers the pair closes the chat."""
    from maity_hub import agent_chats, chat_request, group_chats

    agent_chats.recheck(conn, owner)
    if not ON:
        return

    with chat_request.deferred(conn):
        for chat in chats_of_owner(conn, owner):
            group_chats.resettle(conn, chat, owner)


def _expired(owner: str | None, now: Any) -> Any:
    c = t.chat_access.c
    query = select(c.id, c.human_id).where(
        c.kind == chat_access.ALLOW, c.lapsed_at.is_(None), c.until.is_not(None), c.until <= now
    )
    return query if owner is None else query.where(c.human_id == owner)


@chat_access_history.flushes
def lapse(conn: Connection, owner: str) -> int:
    """The worker's pass for one owner: the allow entries whose `until` passed since the last
    pass let the agents they admitted wait again in each open chat that needs them. Returns how
    many. The owner's human row is taken first, as every write of the owner's entries does
    (`chat_access._lock`), and the expired entries are read again under it with their rows
    locked: a renewal (`PATCH …/allow/{id}` with a new `duration`) that committed before is
    seen and not marked lapsed, one that comes after waits (v5vp on #1717, P1). The marker is
    still written only where the entry is expired and unmarked."""
    from maity_hub import chat_request, chat_rules, group_chats

    chat_access._lock(conn, owner)
    c = t.chat_access.c
    now = clock.now()
    ids = [r.id for r in conn.execute(_expired(owner, now).order_by(c.id).with_for_update())]
    if not ids:
        return 0
    # Before the lapse these entries count as they admitted until now (`chat_rules._reach`
    # reads an unlapsed entry just before its `until`), after it they admit nothing.
    with chat_rules.announcing(conn, owner):
        conn.execute(
            update(t.chat_access)
            .where(c.id.in_(ids), c.lapsed_at.is_(None), c.until.is_not(None), c.until <= now)
            .values(lapsed_at=now)
        )
        chat_access_history.expired(conn, ids)
        with chat_request.deferred(conn):
            for chat in chats_of_owner(conn, owner):
                group_chats.resettle(conn, chat, None)
    return len(ids)


def sweep(engine: Any) -> int:
    """`lapse` for each owner with an expired entry, each in a transaction of its own (the
    human's row, then the projects', as a write under /me/chat-access takes them), then the
    requests to the owners (`chat_request.sweep_owners`) in another; each run again after a
    transient deadlock with a chat write (`db.retrying`)."""
    from maity_hub import chat_request, events
    from maity_hub.db import retrying

    with engine.connect() as conn:
        owners = sorted({r.human_id for r in conn.execute(_expired(None, clock.now()))})

    def one(owner: str) -> int:
        with events.transaction(engine) as conn:
            return lapse(conn, owner)

    def asking() -> None:
        with events.transaction(engine) as conn:
            chat_request.sweep_owners(conn)

    lapsed = sum(retrying(partial(one, owner)) for owner in owners)
    retrying(asking)
    return lapsed


def switch_on(engine: Any) -> int:
    """What a start with the gate on does once before the hub serves (`app.start_once`):
    settle every open group chat with an agent in it, each in a transaction of its own under
    its project's lock (`group_chats.resettle`), then sync the owners of open requests
    (`chat_request.sweep_owners`). Returns how many chats were settled.

    The same whatever is stored: a stay never judged (a fresh install, a stay that joined while
    the gate was off) is judged now, a mark from before (0.1.0a6's revision 20261113010000, or
    an earlier time the gate was on) is judged again, so an allow entry that covers the pair
    admits the agent. Each agent that waits gets its owner's request, filed where none is open
    (`chat_request.sync`). A second run, a restart or a second replica starting at the same
    time writes nothing more: `settle` writes only what changed, under the project lock, and
    two filings of one request get the same id (`chat_request._request_id`)."""
    from maity_hub import chat_request, events, group_chats
    from maity_hub.db import retrying

    p, m, c = t.conversation_participant.c, t.membership.c, t.conversation.c
    with engine.connect() as conn:
        chats = conn.execute(
            select(t.conversation)
            .where(
                c.closed_at.is_(None),
                c.id.in_(
                    select(p.conversation_id)
                    .join(t.membership, m.id == p.membership_id)
                    .where(p.here.is_(True), m.agent_id.is_not(None))
                ),
            )
            .order_by(c.project_id, c.id)
        ).all()

    def one(chat: Any) -> None:
        with events.transaction(engine) as conn, chat_request.deferred(conn):
            group_chats.resettle(conn, chat, None)

    def asking() -> None:
        with events.transaction(engine) as conn:
            chat_request.sweep_owners(conn)

    for chat in chats:
        retrying(partial(one, chat))
    retrying(asking)
    return len(chats)


def boundary(conn: Connection, project_id: str | None, body: str) -> None:
    """Where a chat text may come to cross the owner boundary (§9.6): every path that stores a
    `chat` message calls this after validating it and before storing it, whatever the sides
    at that moment; a message of an agent chat (§9.8), which is no project's, with `project_id`
    None. The check of such texts for dangerous content is to sit here (card
    tsk-5xqzz2scmebr); today nothing is checked and every message passes. The callers pass
    nothing they would have to read for it: the check, when it comes, reads what it needs."""
    del conn, project_id, body


def hold(
    conn: Connection,
    project_id: str,
    mine: Any,
    kind: str,
    audience: list[str],
    passes: Iterable[str] = (),
    reaches: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """A work message's audience with every agent it reaches on another side than its author,
    and not admitted for the author, taken out and named `held:<id>` instead; and those agents
    (§9.6). `passes` names the agents the message reaches on the card's own flow, which stays
    open whoever writes: an update's watchers by a watch they set themselves, a review result's
    author and two leads (§8.4). `reaches` names agents it reaches otherwise than by a token in
    `audience` (an update's other watchers, §6.4), judged the same way. The judging is `gate`."""
    if kind not in GATED_WORK:
        return audience, []
    return gate(conn, project_id, mine, audience, passes, reaches)


def gate(
    conn: Connection,
    project_id: str,
    mine: Any,
    audience: list[str],
    passes: Iterable[str] = (),
    reaches: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """`hold`'s judging, for every path that addresses an agent with a member's own text: a
    work message, a request (§7) and a ticker item's `to` (§17.6). A lead's text is not gated:
    a member with trust `owner` or `admin`, or a manager whose line the agent is in (§2.3,
    "The manager"). Decided once, at write time: a later yes admits what comes after it.
    While the gate is off every audience passes as it is."""
    if not ON or mine.trust in LEAD_TRUSTS:
        return audience, []
    author = mine.principal_id
    side = (
        agent_owners.owners_of(conn, [author]).get(author, author) if mine.row.agent_id else author
    )
    m = t.membership.c
    rows = conn.execute(
        select(
            m.id, m.agent_id, m.trust, m.role, m.role_base, m.reports_to, t.agent_profile.c.owner_id
        )
        .select_from(t.membership.join(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.project_id == project_id, m.active.is_(True), m.isolated_since.is_(None))
    ).all()
    tokens = set(audience)
    open_to = set(passes)
    also = set(reaches)
    reached = [
        r
        for r in rows
        if r.owner_id != side
        and r.agent_id != author
        and r.agent_id not in open_to
        and (
            r.agent_id in also
            or "all" in tokens
            or f"member:{r.agent_id}" in tokens
            or any(x.startswith(f"instance:{r.agent_id}#") for x in tokens)
            or bool(tokens_of(r.trust, r.role, r.role_base) & tokens)
        )
    ]
    if not reached:
        return audience, []
    bosses = dict(conn.execute(select(m.id, m.reports_to).where(m.project_id == project_id)).all())
    # Only a manager leads its line (§2.3, "The manager"): another member a chain names is no
    # lead, whatever reports to it.
    manager = mine.may("line:lead")
    entries = _entries(conn, {r.owner_id for r in reached})
    party = Party(author, "agent" if mine.row.agent_id else "human", side)
    held = [
        r.agent_id
        for r in reached
        if not (manager and _in_line(bosses, r.id, mine.id))
        and _held(judge(r.agent_id, r.owner_id, [party], entries[r.owner_id], project_id))
    ]
    if not held:
        return audience, []
    gone = {f"member:{a}" for a in held}
    kept = [
        x
        for x in audience
        if x not in gone and not any(x.startswith(f"instance:{a}#") for a in held)
    ]
    return [*kept, *(f"held:{a}" for a in held)], held


def _held(verdict: Verdict) -> bool:
    return verdict.denied or bool(verdict.waiting_for)


def _in_line(bosses: dict[int, int | None], member: int, manager: int) -> bool:
    """`manager` is on `member`'s `reports_to` chain (§2.3); a loop or a broken chain ends it."""
    seen: set[int] = set()
    boss = bosses.get(member)
    while boss is not None and boss not in seen:
        if boss == manager:
            return True
        seen.add(boss)
        boss = bosses.get(boss)
    return False
