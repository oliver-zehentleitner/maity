"""The request to chat with an owner's agents (docs/api.md §9.6, "The request").

For each owner and each side the owner's agents wait for (`chat_gate.settle`) or are held for
(a free work message, `chat_gate.hold`), the hub keeps one personal `consent` request to the
owner open, `filed_by: hub`, with no project. Its proposal names the side and the messages held
since the owner's last answer for that side; who waits is read from the chats when it is needed,
so the request never holds a stale list of chats.

`sync` is the one place that files, updates and withdraws it. Every path that changes who waits
ends in it: `chat_gate.settle` for the owners of the agents that waited or wait, `group_chats`
for a waiting agent that leaves or a chat that closes, the answer below, and the worker's minute
pass (`sweep`) for anything that ends a chat or a project without passing those. A batch of
changes of one owner (`deferred`) syncs once at its end, so a request is not filed and then
withdrawn again within one transaction.

No owner-wide lock is taken here (9s6p on #1718). Each open request is locked as its row
(`FOR UPDATE`); `sync` skips one another transaction holds (an answer, a held message), which syncs
that owner itself at its end. Two transactions that file for one pair at once give the request
the same id (`_request_id`, from the pair and how many of its requests are closed), so the
second insert waits for the first and fails and is dropped; a held message then joins the
request the first one filed. So a chat change that only brings an open request up to date, under
its project's lock, never waits for an entry change, which holds the owner's human row before
the projects'. Filing or withdrawing one writes the owner's notification record, which locks the
human's row as every record does (`records.lock_human`), and an answer meets a held message of
the same pair on the request's row: those orders can still meet, and the database rolls one back
as a transient deadlock that is run again (`db.TRANSIENT`).

While the agent firewall is off (`chat_gate.ON`, §9.6, "The switch") nothing here files,
updates or withdraws a request for a project's chats or a held message, and no agent counts as
waiting in one: a request still open from a time it was on stays as it is until it is switched
on again. An answer to it names the agents it was filed for from the stored marks
(`_stored_waiting`), so an allow or a block writes its entries as with the gate on, and sends no
agent out of a chat.

An agent chat (§9.8) does not depend on the switch: `sync` files, updates and withdraws the
request for a side an agent waits for in one, with the gate on or off. With the gate off the
proposal says how the request and the agent chats met (`OFF`): one filed then is about the agent
chats alone, and the stored marks of the project chats are no subjects of it; one from before
that an agent chat joined says so until that chat is gone and its text no longer names it.

The answer knows two kinds of yes (§9.6, "The request"). An allow reply writes one entry per
ticked agent, `direct` unless the answer names another mode. `chat_mode` is the yes to the
request's agent chats alone: one `manual` entry per ticked agent that is in one of them, for the
other agents of those chats, and for what the request asks about in a project it acts as `no`.
A request that is about agent chats alone, each of its agents in a foreign pair with the side
(`_foreign_alone`), takes an allow reply only while the answering owner has a working decision
model, and then as `screened`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any, NamedTuple

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import (
    agent_owners,
    chat_access,
    chat_access_history,
    clock,
    namespace,
    proposals,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.errors import invalid
from maity_hub.ids import derived_id
from maity_hub.notifications import records
from maity_hub.principals import handles_of

KIND = "chat_access"
DECLINED = "declined"
DURATION = {"allow_hour": "hour", "allow_day": "day", "allow_week": "week", "allow_always": None}
OPTIONS: list[dict[str, Any]] = [
    {"id": "allow_hour", "label": "Allow for an hour", "detail": None},
    {"id": "allow_day", "label": "Allow for a day", "detail": None},
    {"id": "allow_week", "label": "Allow for a week", "detail": None},
    {"id": "allow_always", "label": "Always allow", "detail": None},
    {"id": "no", "label": "No", "detail": "the waiting agents leave those chats"},
    {"id": "block", "label": "Block", "detail": "a deny entry for that side"},
]
# The reply a request offers beside `OPTIONS` while it is about an agent chat (§9.8): the yes to
# those chats alone, each message held for the owner's release (§9.6, "Modes of an allow").
CHAT_MODE = chat_access_history.CHAT_MODE
CHAT_MODE_OPTION: dict[str, Any] = {
    "id": CHAT_MODE,
    "label": "Chat mode",
    "detail": "in the agent chats each message waits for your release",
}
# The key of `details.fields` under which an answer's `needs_decision_model` is refused, the one
# `allow_only` and `use_chat_mode` of the mode have (`check_answer`). Provisional, pending the
# owner's answer (hub/context/chat-access.md): the lists and the opening of an agent chat say
# `incoming` for the same code, and so did this answer.
NEEDS_MODEL_FIELD = "chat_access.incoming"
# The key under which an answer's `format` is refused, for a value of `incoming` that is none of
# the three, `null` included: the same key, so all four refusals of an answer's mode have one.
# Provisional as the key above is, and for the same question to the owner: the lists and the
# opening of an agent chat say `incoming`, and so did this answer (`chat_access._incoming`).
FORMAT_FIELD = "chat_access.incoming"
_DEFERRED = "chat_request.deferred"
# A proposal's key while the gate is off and an agent chat (§9.8) moved the request; taken out
# again by the first write with the gate on, where every request is about all that waits.
OFF = "off"
FILED = "filed"  # filed with the gate off, for agent chats: no stored mark is a subject of it
JOINED = "joined"  # open from a time the gate was on; with it off its text came to name a chat
AGENT_CHAT = "agent_chat"  # `type` of a held item that is a message of an agent chat (§9.8)


# Who waits ------------------------------------------------------------------------------------


def _waiting(conn: Connection, owner: str) -> dict[str, dict[str, list[Any]]]:
    """Per side, per agent of `owner`, the agent's open chats where it waits for that side;
    none while the gate is off. What the gate acts on: filing (`sync`) and sending agents out
    of chats (`_decline`)."""
    from maity_hub import chat_gate

    if not chat_gate.ON:
        return {}
    return _stored_waiting(conn, owner)


def _stored_waiting(conn: Connection, owner: str) -> dict[str, dict[str, list[Any]]]:
    """`_waiting` as stored, whether the gate is on or off: the subjects of the owner's
    requests, which an answer names (`agents_of`, `_their_agents`, `_view`). A request still
    open while the gate is off was filed from these marks, and its answer writes its entries
    for them as it would with the gate on (v5vp on #1842); nothing else reads them then."""
    p, m, a, c = (
        t.conversation_participant.c,
        t.membership.c,
        t.agent_profile.c,
        t.conversation.c,
    )
    rows = conn.execute(
        select(
            p.conversation_id,
            p.waiting_for,
            p.added_by,
            m.agent_id,
            c.project_id,
            c.title,
        )
        .select_from(
            t.conversation_participant.join(t.membership, m.id == p.membership_id)
            .join(t.agent_profile, a.id == m.agent_id)
            .join(t.conversation, c.id == p.conversation_id)
        )
        .where(
            p.here.is_(True),
            p.waiting.is_(True),
            a.owner_id == owner,
            c.closed_at.is_(None),
        )
        .order_by(m.agent_id, c.project_id, c.id)
    ).all()
    found: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        for side in row.waiting_for or []:
            found[side][row.agent_id].append(row)
    return found


def _mine(owner: str, *columns: Any) -> Any:
    """The owner's requests the hub filed with a proposal: whole rows, or only `columns`."""
    r = t.request.c
    return select(*(columns or (t.request,))).where(
        r.to_human == owner,
        r.personal.is_(True),
        r.filed_by == "hub",
        r.proposal.is_not(None),
    )


def _by_side(rows: Iterable[Any]) -> dict[str, Any]:
    return {
        (row.proposal or {})["side"]: row
        for row in rows
        if (row.proposal or {}).get("kind") == KIND
    }


def _open(conn: Connection, owner: str, lock: str | None = None) -> dict[str, Any]:
    """The owner's open requests of this kind, by side; with `lock` "wait" their rows locked,
    with "skip" those rows locked that no other transaction holds (the rest left out)."""
    query = _mine(owner).where(t.request.c.status == "open").order_by(t.request.c.id)
    if lock == "wait":
        query = query.with_for_update()
    elif lock == "skip":
        query = query.with_for_update(skip_locked=True)
    return _by_side(conn.execute(query).all())


def _request_id(conn: Connection, owner: str, side: str) -> str:
    """The id the next request for this pair gets: the same in every transaction that files it
    from the same history, so that two of them collide on the key instead of filing two. Only
    the pair's closed requests are counted: a request another transaction files and commits
    between this one's read of the open requests and this count leaves the count as it was,
    so this one collides with it (hcrb on #1718). Filing happens only where no request of the
    pair is open, and closing one is what moves the count on. Every server engine runs at READ
    COMMITTED (`db._engine_options`), so the count sees what committed before it, on MariaDB as
    on PostgreSQL."""
    closed = _mine(owner, t.request.c.proposal).where(t.request.c.status != "open")
    asked = sum(
        1
        for row in conn.execute(closed).all()
        if (row.proposal or {}).get("kind") == KIND and row.proposal.get("side") == side
    )
    return derived_id("request", f"{KIND}|{owner}|{side}|{asked}".encode())


def _held_agents(proposal: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(a for h in proposal.get("held", []) for a in h["agents"]))


def _live(conn: Connection, owner: str, ids: Iterable[str]) -> set[str]:
    """Those of `ids` that are agents of `owner` and not deleted."""
    wanted = sorted(set(ids))
    if not wanted:
        return set()
    a = t.agent_profile.c
    return set(
        conn.execute(
            select(a.id).where(a.id.in_(wanted), a.owner_id == owner, a.deleted_at.is_(None))
        ).scalars()
    )


def pruned(conn: Connection, owner: str, proposal: dict[str, Any]) -> dict[str, Any]:
    """The proposal with each held message's agents cut to the owner's live agents, and a
    message left with none dropped: a deleted agent is asked about no more (9s6p on
    #1718). An author that is gone stays named, as the message stays. A message held in an
    agent chat (`AGENT_CHAT`) is dropped once that chat has closed: it takes no release there
    any more, so an answer could do nothing for it (§9.6, "The request")."""
    held = proposal.get("held", [])
    live = _live(conn, owner, _held_agents(proposal))
    open_chats = _open_agent_chats(conn, held)
    kept = []
    for h in held:
        if h["type"] == AGENT_CHAT and h["conversation_id"] not in open_chats:
            continue
        agents = [a for a in h["agents"] if a in live]
        if agents:
            kept.append({**h, "agents": agents})
    return {**proposal, "held": kept}


def _open_agent_chats(conn: Connection, held: list[dict[str, Any]]) -> set[str]:
    """Those of the agent chats the held messages name that are open; nothing is read for a
    request that counts no message of an agent chat."""
    named = sorted({h["conversation_id"] for h in held if h["type"] == AGENT_CHAT})
    if not named:
        return set()
    c = t.agent_chat.c
    return set(conn.execute(select(c.id).where(c.id.in_(named), c.is_open.is_(True))).scalars())


def _of_agent_chats(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [h for h in held if h["type"] == AGENT_CHAT]


def _marked(conn: Connection, owner: str, proposal: dict[str, Any]) -> Waiting:
    """The stored marks that are subjects of the owner's request with this proposal
    (`_stored_waiting`): all of them, but none for a request filed while the gate is off, which
    is about the agent chats alone (`FILED`)."""
    from maity_hub import chat_gate

    if not chat_gate.ON and proposal.get(OFF) == FILED:
        return {}
    return _stored_waiting(conn, owner)


class Subjects(NamedTuple):
    """What an open request is about now, as one read of it: per agent of the owner the chats of
    a project in which it waits for the request's side (`stays`), per agent the agent chats in
    which it waits for it (`chats`), and the messages held for the side that the request counts,
    each cut to the owner's live agents (`held`)."""

    stays: dict[str, list[Any]]
    chats: dict[str, list[Any]]
    held: list[dict[str, Any]]

    @property
    def agents(self) -> list[str]:
        """The request's agents: those waiting for its side, then those held for it."""
        held = _held_agents({"held": self.held})
        return list(dict.fromkeys([*self.stays, *self.chats, *held]))

    @property
    def agent_chats(self) -> list[str]:
        """The ids of the agent chats the request is about: those in which an agent waits for
        its side, and those with a message it counts (§9.6, "The request")."""
        waited = {c.conversation_id for listed in self.chats.values() for c in listed}
        return sorted(waited | {h["conversation_id"] for h in _of_agent_chats(self.held)})

    @property
    def project_chats(self) -> bool:
        """Whether an agent of the request waits in a project's chat or a work message is held
        for one (§9.6, `project_chats`); a message held in an agent chat is no work message."""
        return bool(self.stays) or len(_of_agent_chats(self.held)) < len(self.held)


NOTHING = Subjects({}, {}, [])  # what a closed request is about


def _subjects(conn: Connection, request: Any) -> Subjects:
    owner, side = request.to_human, request.proposal["side"]
    return Subjects(
        dict(_marked(conn, owner, request.proposal).get(side, {})),
        dict(_agent_chats(conn, owner).get(side, {})),
        pruned(conn, owner, request.proposal)["held"],
    )


def agents_of(conn: Connection, request: Any) -> list[str]:
    """The request's agents now: those waiting for its side, then those held for it."""
    return _subjects(conn, request).agents


def _foreign(conn: Connection, side: str, about: Subjects) -> bool:
    """`foreign` of a request (§9.6): whether every waiting and held agent is in a foreign pair
    with the side ("Team and foreign"). An agent is in one when one of the side's members it
    meets on the request is foreign to it now: the other agent of an agent chat, the side's
    agents and its human in a project's chat where it waits, the author of a message held for
    it. One foreign pair is enough for the agent, the reading that refuses more (`_foreign_alone`;
    hub/context/chat-access.md). False for a request about nothing."""
    from maity_hub import chat_gate

    met: dict[str, set[str]] = {agent: set() for agent in about.agents}
    for agent, chats in about.chats.items():
        met[agent].update(c.other_id for c in chats)
    stays = [s for listed in about.stays.values() for s in listed]
    rooms = _rooms(conn, dict.fromkeys(s.conversation_id for s in stays), side) if stays else {}
    for s in stays:
        theirs, human = rooms[s.conversation_id]
        met[s.agent_id].update(theirs)
        if human:
            met[s.agent_id].add(side)
    for h in about.held:
        for agent in h["agents"]:
            met[agent].add(h["author"])
    if not met:
        return False
    members = set(met).union(*met.values())
    team = chat_gate.team_projects(conn, members - {side})
    if side in members:
        team[side] = chat_gate.team_projects_of_human(conn, side)
    return all(
        any(not (team.get(agent, set()) & team.get(other, set())) for other in others)
        for agent, others in met.items()
    )


def _foreign_alone(conn: Connection, side: str, about: Subjects) -> bool:
    """Whether the request is about agent chats alone and all its agents are in foreign pairs
    with the side (§9.6: `foreign: true` and `project_chats: false`): the one case in which an
    allow reply is not taken as written (`_mode`)."""
    return bool(about.agent_chats) and not about.project_chats and _foreign(conn, side, about)


def _agent_chats(conn: Connection, owner: str) -> dict[str, dict[str, list[Any]]]:
    """Per side, per agent of `owner`, the open agent chats (§9.8) in which the agent waits for
    its owner's yes: the request is filed for them as for a project's chat, and whether the
    gate is on or off, since such a chat exists only through the entries."""
    from maity_hub import agent_chats

    return agent_chats.waiting_of(conn, owner)


# Filing, updating, withdrawing ------------------------------------------------------------------


def _handles(conn: Connection, ids: set[str]) -> dict[str, str]:
    """`principals.handles_of`, each id that names no handle standing for itself."""
    found = handles_of(conn, ids)
    return {i: found.get(i) or i for i in sorted(i for i in ids if i)}


def _rooms(
    conn: Connection, conversation_ids: Iterable[str], side: str
) -> dict[str, tuple[list[str], bool]]:
    """Per chat, the side's agents in it now (in the order they joined) and whether its human
    is: one read of the chats' current stays and one of their agents' owners, whatever the
    number of chats (in chunks of `chunks.CHUNK` ids, under the bind-parameter limits)."""
    p, m = t.conversation_participant.c, t.membership.c
    current: dict[str, list[Any]] = {i: [] for i in conversation_ids}
    for part in chunks(current):
        for row in conn.execute(
            select(p.conversation_id, m.agent_id, m.human_id)
            .join(t.membership, m.id == p.membership_id)
            .where(p.conversation_id.in_(part), p.here.is_(True))
            .order_by(p.joined_at, p.id)
        ):
            current[row.conversation_id].append(row)
    sides = agent_owners.owners_of(
        conn, [s.agent_id for stays in current.values() for s in stays if s.agent_id]
    )
    return {
        chat: (
            [s.agent_id for s in stays if s.agent_id and sides.get(s.agent_id) == side],
            any(s.human_id == side for s in stays if not s.agent_id),
        )
        for chat, stays in current.items()
    }


def _people_in(conn: Connection, conversation_id: str, side: str) -> tuple[list[str], bool]:
    """The side's agents in the chat now, and whether its human is."""
    return _rooms(conn, [conversation_id], side)[conversation_id]


Waiting = dict[str, dict[str, list[Any]]]


class Waits(NamedTuple):
    """Who of an owner's agents waits, as one caller read it: in the projects' chats (`stays`,
    `_waiting`) and in the agent chats (`chats`, `_agent_chats`), each per side and agent."""

    stays: Waiting
    chats: Waiting


def _read(conn: Connection, owner: str) -> Waits:
    """Who of the owner's agents waits now, for a caller that has not read it."""
    return Waits(_waiting(conn, owner), _agent_chats(conn, owner))


def _options(now: Waits, side: str, proposal: dict[str, Any]) -> list[dict[str, Any]]:
    """The replies the request offers: `chat_mode` beside the others while the request is about
    an agent chat, the one case in which it is taken (§9.6): an agent of the owner waits for
    the side in one, or a message of one is held that the request counts."""
    about_one = now.chats.get(side) or _of_agent_chats(proposal.get("held", []))
    return [*OPTIONS, CHAT_MODE_OPTION] if about_one else list(OPTIONS)


def _texts(
    conn: Connection,
    owner: str,
    side: str,
    proposal: dict[str, Any],
    now: Waits | None = None,
) -> tuple[str, str]:
    """The request's title and summary: what the owner decides on, per agent its chats and
    their projects, who added it, who of the side is there, and the free work messages held for
    it, never their text. From `now`, who waits when the caller has read it already (`sync`),
    else read here; the chats' people, the projects' names and the handles are read once
    each, for all the chats."""
    if now is None:
        now = _read(conn, owner)
    waiting = now.stays.get(side, {})
    chats = now.chats.get(side, {})
    held = proposal.get("held", [])
    agents = list(dict.fromkeys([*waiting, *chats, *_held_agents(proposal)]))
    named: set[str] = {side, *agents}
    named.update(c.other_id for listed in chats.values() for c in listed)
    stays = [s for listed in waiting.values() for s in listed]
    rooms = _rooms(conn, dict.fromkeys(s.conversation_id for s in stays), side)
    for s in stays:
        named.update(rooms[s.conversation_id][0])
        named.add(s.added_by or "")
    for h in held:
        named.add(h["author"])
    names = _handles(conn, named)
    projects = namespace.full_names(conn, {s.project_id for s in stays})
    heading = f"{names[side]} and their agents want to chat with your agents"[: t.TITLE]
    lines = [f"**{names[side]}** and their agents want to chat with your agents.", ""]
    for agent in agents:
        lines.append(f"- **{names[agent]}**")
        for s in waiting.get(agent, []):
            theirs, human = rooms[s.conversation_id]
            there = [names[a] for a in theirs] + ([names[side]] if human else [])
            added = names.get(s.added_by or "", "the hub") if s.added_by else "the hub"
            title = f'"{s.title}"' if s.title else "a chat"
            line = f"  - waits in {title} ({s.conversation_id}) in {projects[s.project_id]},"
            line += f" added by {added}; there: {', '.join(there) or 'nobody'}"
            if human:
                line += f" (admitted only when {names[side]} is ticked too)"
            lines.append(line)
        for c in chats.get(agent, []):
            lines.append(
                f"  - waits in an agent chat ({c.conversation_id}) with {names[c.other_id]},"
                f" opened by {names[side]}"
            )
        for h in held:
            if agent in h["agents"]:
                lines.append(f"  - held for it: {_held_item(h)} from {names[h['author']]}")
    return heading, "\n".join(lines)


def _held_item(held: dict[str, Any]) -> str:
    """A held item as the summary names it (§9.6): a request or a ticker item by its own
    name, a message with its type; by seq, never its text."""
    if held["type"] == "request":
        return f"request {held['seq']}"
    if held["type"] == "ticker":
        return f"ticker item {held['seq']}"
    if held["type"] == AGENT_CHAT:
        return f"message {held['seq']} of an agent chat ({held['conversation_id']})"
    return f"message {held['seq']} ({held['type']})"


def _file(
    conn: Connection,
    owner: str,
    side: str,
    held: list[dict[str, Any]],
    waiting: Waits | None = None,
) -> Any:
    """File the pair's request, or None when another transaction filed it first: its row then
    has the same id (`_request_id`), and the insert waits for that transaction and fails."""
    from maity_hub import chat_gate

    proposal: dict[str, Any] = {"kind": KIND, "side": side, "held": held}
    if not chat_gate.ON:
        proposal[OFF] = FILED  # only an agent chat files one then (`sync`)
    request_id = _request_id(conn, owner, side)
    try:
        with conn.begin_nested():
            _insert(conn, request_id, owner, side, proposal, waiting)
    except IntegrityError:
        return None
    row = conn.execute(select(t.request).where(t.request.c.id == request_id)).one()
    records.personal_request(conn, row)
    return row


def _insert(
    conn: Connection,
    request_id: str,
    owner: str,
    side: str,
    proposal: dict[str, Any],
    waiting: Waits | None = None,
) -> None:
    now = waiting or _read(conn, owner)
    title, summary = _texts(conn, owner, side, proposal, now)
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": None,
                "org_id": None,
                "class": "consent",
                "title": title,
                "summary": summary,
                "options": _options(now, side, proposal),
                "priority": "normal",
                "to_kind": "human",
                "to_human": owner,
                "personal": True,
                "filed_by": "hub",
                "asked_by": None,
                "asked_by_human": None,
                "asked_session_id": None,
                "while_open": "wait",
                "status": "open",
                "humans_only": True,
                "proposal": proposal,
                "created_at": clock.now(),
            }
        )
    )


def _refresh(
    conn: Connection, row: Any, proposal: dict[str, Any], waiting: Waits | None = None
) -> None:
    from maity_hub import chat_gate

    if chat_gate.ON:  # about all that waits again, whatever it was while the gate was off
        proposal = {key: value for key, value in proposal.items() if key != OFF}
    now = waiting or _read(conn, row.to_human)
    title, summary = _texts(conn, row.to_human, proposal["side"], proposal, now)
    options = _options(now, proposal["side"], proposal)
    if summary == row.summary and proposal == row.proposal and options == row.options:
        return
    conn.execute(
        update(t.request)
        .where(t.request.c.id == row.id)
        .values(summary=summary, proposal=proposal, title=title, options=options)
    )


def _withdraw(conn: Connection, row: Any) -> None:
    """The hub's withdrawal (reason `withdrawn`): nothing waits for the side any more and no
    message is held for it. Its settlement applies nothing (`settle`): nothing is left to."""
    from maity_hub.routes.requests import close_request

    close_request(conn, row.id, "withdrawn", None, reason="withdrawn")


@contextmanager
def deferred(conn: Connection) -> Iterator[None]:
    """Sync each owner the changes inside touch once, at the end (the outermost one)."""
    outer = _DEFERRED not in conn.info
    if outer:
        conn.info[_DEFERRED] = set()
    try:
        yield
    except BaseException:
        if outer:
            conn.info.pop(_DEFERRED, None)
        raise
    if outer:
        owners: set[str] = conn.info.pop(_DEFERRED)
        for owner in sorted(owners):
            sync(conn, owner)


def sync(conn: Connection, owner: str) -> None:
    """File, update or withdraw the owner's requests so that each side the owner's agents wait
    for or are held for has one open request, and no other is open.

    While the gate is off only the agent chats (§9.8) move a request: one is filed or brought
    up to date for a side an agent waits for in an agent chat, and one that nothing supports
    any more is withdrawn. A request the project chats' stored marks or a held message still
    support stays as it is until the gate is switched on again, but for the agent chat it came
    to name: when that chat is gone its text is written once more, without it. The stored marks
    support a request from a time the gate was on, never one filed while it is off (`OFF`)."""
    from maity_hub import chat_gate

    pending: set[str] | None = conn.info.get(_DEFERRED)
    idle = not chat_gate.ON and pending is None
    if idle and not _agent_chats(conn, owner) and not _open(conn, owner):
        return
    if pending is not None:
        pending.add(owner)
        return
    seen = _open(conn, owner)
    open_ = _open(conn, owner, lock="skip")
    # Who waits is read after the requests are selected and locked, and the texts are built from
    # it: a rename or a change of the waiting that committed before is in them, not the state
    # of an earlier read (a clean-up of the reads must not change what the request says).
    stays = _stored_waiting(conn, owner)  # `_waiting` with the gate on; inert marks with it off
    chats = _agent_chats(conn, owner)
    for side in sorted(set(stays) | set(chats) | set(seen)):
        if not chat_gate.ON and not chats.get(side) and side not in seen:
            continue  # the gate is off: nothing is filed for a stored mark
        if side in seen and side not in open_ and _still_open(conn, seen[side].id):
            continue  # another transaction holds it (an answer, a held message) and syncs after
        row = open_.get(side)
        held = pruned(conn, owner, row.proposal)["held"] if row is not None else []
        state = None if chat_gate.ON or row is None else row.proposal.get(OFF)
        # What of the project chats is a subject of the request: all that waits with the gate
        # on; with it off the stored marks of a request from a time it was on, and nothing of
        # one filed since or to be filed now.
        mine = stays if chat_gate.ON or (row is not None and state != FILED) else {}
        now = Waits(mine, chats)
        if not mine.get(side) and not chats.get(side) and not held:
            if row is not None:
                _withdraw(conn, row)
            continue
        if row is None:
            _ensure(conn, owner, side, [], now)  # one filed meanwhile is found, not doubled
            continue
        proposal = {**row.proposal, "held": held}
        # A message of an agent chat that has closed is counted no more (`pruned`): the text is
        # written again without it, with the gate on or off.
        closed = len(_of_agent_chats(held)) < len(_of_agent_chats(row.proposal.get("held", [])))
        if not chat_gate.ON and not chats.get(side):
            if state != JOINED and not closed:
                continue  # the gate is off: what a stored mark or a held message supports waits
            if state == JOINED:
                del proposal[OFF]  # its agent chat is gone: named no more, then as it is
        elif not chat_gate.ON and state is None:
            proposal[OFF] = JOINED
        _refresh(conn, row, proposal, now)


def _still_open(conn: Connection, request_id: str) -> bool:
    """Whether a request `sync` saw open and could not lock is still open as committed (READ
    COMMITTED on every server engine, `db.engine_options`, so a plain read sees the latest
    commit): one closed meanwhile (an answer that has committed) is no reason to leave the
    side alone."""
    status = conn.execute(select(t.request.c.status).where(t.request.c.id == request_id)).scalar()
    return status == "open"


def sync_agents(conn: Connection, agent_ids: list[str]) -> None:
    """`sync` for the owner of each agent."""
    # In chunks of 500 by design (one statement up to 500 ids): under bind-parameter limits.
    for owner in sorted(set(agent_owners.owners_of(conn, agent_ids).values())):
        sync(conn, owner)


def note_held(
    conn: Connection,
    project_id: str,
    seq: int,
    kind: str,
    author: tuple[str, str],
    side: str,
    agents: list[str],
) -> None:
    """A free work message from `side` held for `agents` (§9.6): it joins the open request of
    each agent's owner for that side, or a new one. A message an owner's deny entry stops is
    not asked about: the owner said no already. `author` is `(id, "agent" | "human")`."""
    from maity_hub import chat_gate

    # In chunks of 500 by design (one statement up to 500 ids): under bind-parameter limits.
    owners = agent_owners.owners_of(conn, agents)
    by_owner: dict[str, list[str]] = defaultdict(list)
    for agent in agents:
        by_owner[owners[agent]].append(agent)
    for owner, theirs in sorted(by_owner.items()):
        entries = chat_gate._entries(conn, [owner])[owner]
        party = chat_gate.Party(author[0], author[1], side)
        asked = [
            a for a in theirs if not chat_gate.judge(a, owner, [party], entries, project_id).denied
        ]
        if not asked:
            continue
        held = {
            "seq": seq,
            "project_id": project_id,
            "type": kind,
            "author": author[0],
            "author_kind": author[1],
            "agents": asked,
        }
        _hold(conn, owner, side, held)


def note_held_by(conn: Connection, mine: Any, seq: int, kind: str, agents: list[str]) -> None:
    """`note_held` for what the member `mine` wrote: a work message, a request (`kind`
    `request`) or a ticker item (`ticker`), with its author and side read from `mine`."""
    me = mine.principal_id
    author = (me, "agent" if mine.row.agent_id else "human")
    side = agent_owners.owners_of(conn, [me]).get(me, me) if mine.row.agent_id else me
    note_held(conn, mine.project.id, seq, kind, author, side, agents)


def note_agent_chat(
    conn: Connection, chat_id: str, seq: int, author: str, side: str, agent: str, owner: str
) -> None:
    """A message of an agent chat (§9.8) held for `agent` of `owner` because no allow entry of
    that owner covers the pair (`delivery.reason: "no_entry"`): it joins the owner's open
    request for the author's side, or a new one, with the gate on or off, as the chat itself
    does. The request names the chat and the message's number there, never its text or its
    id. It counts the message until the chat closes (`pruned`)."""
    held = {
        "seq": seq,
        "project_id": None,
        "conversation_id": chat_id,
        "type": AGENT_CHAT,
        "author": author,
        "author_kind": "agent",
        "agents": [agent],
    }
    _hold(conn, owner, side, held)


def _hold(conn: Connection, owner: str, side: str, held: dict[str, Any]) -> None:
    """Add a held message to the pair's open request, or file one with it (`_ensure`)."""
    row = _ensure(conn, owner, side, [held])
    if row is not None:
        _refresh(conn, row, {**row.proposal, "held": [*row.proposal.get("held", []), held]})


# How often `_ensure` files again after a collision before it gives up: each collision means a
# request of the pair committed with the id tried, and the next pass either finds it open or,
# as it is closed, counts it and tries the next id; another needs a whole filing and closing of
# the same pair between two passes.
FILE_ATTEMPTS = 5


def _ensure(
    conn: Connection,
    owner: str,
    side: str,
    held: list[dict[str, Any]],
    waiting: Waits | None = None,
) -> Any:
    """Make sure the pair has an open request: None when this call filed it with `held`, else
    the open request it found, its row locked (waited for, never skipped, so a held message is
    never lost). A collision (`_file` returns None) means another transaction filed that id and
    has committed: it is read again, open or closed, with the latest rows, and so is who waits
    (`waiting`, the caller's read after its locks, serves the first attempt only)."""
    for attempt in range(FILE_ATTEMPTS):
        row = _open(conn, owner, lock="wait").get(side)
        if row is not None:
            return row
        if _file(conn, owner, side, held, waiting if attempt == 0 else None) is not None:
            return None
    # Not expected to happen (see FILE_ATTEMPTS): the whole transaction rolls back and the call
    # answers 500 `internal`, so nothing is half written and the caller may send it again.
    raise RuntimeError(f"no request for {owner} and {side} after {FILE_ATTEMPTS} collisions")


def sweep_owners(conn: Connection) -> None:
    """The worker's pass: sync the owner of every open request of this kind, for what ended a
    chat or a project without passing a sync (a project deleted, a round's thread closed).
    Nothing while the gate is off."""
    from maity_hub import chat_gate

    if not chat_gate.ON:
        return
    r = t.request.c
    owners = conn.execute(
        select(r.to_human, r.proposal).where(
            r.personal.is_(True),
            r.status == "open",
            r.filed_by == "hub",
            r.proposal.is_not(None),
            r.to_human.is_not(None),
        )
    ).all()
    for owner in sorted({o for o, p in owners if (p or {}).get("kind") == KIND}):
        sync(conn, owner)


# The answer -------------------------------------------------------------------------------------


def check_answer(row: Any, reply_id: str | None, body: dict[str, Any] | None) -> None:
    """`chat_access` beside an answer: on this kind's request only, with an allow reply or
    `chat_mode`; and what of it goes with an allow reply alone."""
    if body is None:
        return
    if (row.proposal or {}).get("kind") != KIND:
        raise invalid({"chat_access": "not_a_chat_request"})
    if reply_id not in DURATION and reply_id != CHAT_MODE:
        raise invalid({"chat_access": "allow_only"}, "chat_access goes with an allow reply")
    if reply_id == CHAT_MODE and "incoming" in body:
        raise invalid(
            {"chat_access.incoming": "allow_only"},
            "chat_mode is a mode already: incoming goes with an allow reply",
        )
    # Provisional, pending the owner's answer (hub/context/chat-access.md): the entry of
    # `chat_mode` never covers the side's human, so a tick of the human is refused, not dropped.
    if reply_id == CHAT_MODE and body.get("their_human") is True:
        raise invalid(
            {"chat_access.their_human": "allow_only"},
            "chat_mode is about the agent chats alone: their_human goes with an allow reply",
        )
    if "incoming" in body and body["incoming"] == chat_access.MANUAL:
        raise invalid(
            {"chat_access.incoming": "use_chat_mode"},
            "the reply chat_mode is the way to answer with incoming: manual",
        )


def takes(row: Any, reply_id: str | None) -> bool:
    """Whether `reply_id` is a reply of this kind's request that its stored options may not
    list: `chat_mode`, offered only while the request is about an agent chat (`_options`). The
    answer to it is this module's, `no_agent_chat` on a request about none (`_mode`), not the
    route's `not_a_reply`."""
    return (row.proposal or {}).get("kind") == KIND and reply_id == CHAT_MODE


def _mode(
    conn: Connection, request: Any, reply_id: str, body: dict[str, Any], about: Subjects
) -> str:
    """`incoming` of the entries the answer writes (§9.6, "The request"), or the refusal of
    the reply. `chat_mode` writes `manual`, and only on a request that is about an agent chat.
    An allow reply writes what the answer names, `direct` when it names none. One request
    takes less (`_foreign_alone`): without a working decision model of the answering owner no
    allow reply at all, with one `screened`, also when the answer names none, and never
    `direct`. The value itself is checked as on the lists (`chat_access._incoming`); a value
    that is none of the three, and `screened` without a working decision model, are refused
    here, under the answer's key (`FORMAT_FIELD`, `NEEDS_MODEL_FIELD`)."""
    owner, side = request.to_human, request.proposal["side"]
    if reply_id == CHAT_MODE:
        if not about.agent_chats:
            raise invalid(
                {"reply_id": "no_agent_chat"}, "chat_mode answers a request about an agent chat"
            )
        return chat_access.MANUAL
    wanted = body.get("incoming", chat_access.DIRECT)
    if _foreign_alone(conn, side, about):
        works = chat_access.decision_model_works(conn, owner)
        if not works or ("incoming" in body and wanted == chat_access.DIRECT):
            raise invalid(
                {NEEDS_MODEL_FIELD: "needs_decision_model"},
                "an agent chat outside your agents' project teams takes chat_mode, no or block,"
                " and an allow reply only as screened by a working decision model of yours",
            )
        wanted = body.get("incoming", chat_access.SCREENED)
    # Provisional (`FORMAT_FIELD`): without this block `chat_access._incoming` below refuses the
    # same values as `incoming: format`.
    if not isinstance(wanted, str) or wanted not in chat_access.INCOMING:
        raise invalid({FORMAT_FIELD: "format"}, "incoming is direct or screened")
    if wanted == chat_access.SCREENED and not chat_access.decision_model_works(conn, owner):
        raise invalid(
            {NEEDS_MODEL_FIELD: "needs_decision_model"},
            "incoming: screened needs a working decision model of yours",
        )
    return chat_access._incoming(conn, owner, wanted, project=False)


def _ticked(body: dict[str, Any], about: Subjects) -> list[str]:
    """The ticks of the answer (`chat_access.agents`): by default every agent of the request."""
    mine = about.agents
    ticked = list(body.get("agents", mine))
    if any(a not in mine for a in ticked):
        raise invalid(
            {"chat_access.agents": "not_on_this_request"},
            "chat_access.agents names only the request's waiting and held agents",
        )
    return ticked


def _check_reach_and_rules(conn: Connection, side: str, body: dict[str, Any]) -> None:
    """The reach and the rules, checked before any entry: an answer that writes none (no tick,
    or nothing to admit a ticked agent for) still records them in its history item (§9.6
    "History"), which takes only what an entry would take (#1988, zxjn A1433)."""
    if body.get("their_agents") is not None:
        # The side's `account_lock` before its agents' rows, the order every write keeps
        # (`write_guard`, `chat_access._human`): else a deletion of that side deadlocks with
        # this answer (#1988, 55bz A1453).
        write_guard.share(conn, side)
        chat_access._their_agents(conn, side, body["their_agents"])
    for field in ("allowed", "denied"):
        if field in body:
            chat_access._text(body[field], field)


def _their_agents(conn: Connection, side: str, about: Subjects, agent: str) -> list[str]:
    """The side's agents in the chats where `agent` waits for it, and the side's agents whose
    messages are held for it."""
    found: list[str] = []
    for s in about.stays.get(agent, []):
        found.extend(_people_in(conn, s.conversation_id, side)[0])
    found.extend(_in_agent_chats(about, agent))
    for h in about.held:
        if agent in h["agents"] and h["author_kind"] == "agent":
            found.append(h["author"])
    found = list(dict.fromkeys(found))
    live = _live(conn, side, found)  # an author deleted or given away since is admitted no more
    return [a for a in found if a in live]


def _in_agent_chats(about: Subjects, agent: str) -> list[str]:
    """The other agents of the request's agent chats in which `agent` waits or a message for it
    is held that the request counts, each once."""
    waited = [c.other_id for c in about.chats.get(agent, [])]
    wrote = [h["author"] for h in _of_agent_chats(about.held) if agent in h["agents"]]
    return list(dict.fromkeys([*waited, *wrote]))


def _allow(
    conn: Connection,
    request: Any,
    reply_id: str,
    body: dict[str, Any],
    about: Subjects,
    ticked: list[str],
    incoming: str,
) -> list[str]:
    """The entries of an allow reply, one per ticked agent with something to admit it for,
    each with the answer's mode (`_mode`); their ids."""
    owner, side = request.to_human, request.proposal["side"]
    human = body.get("their_human", False)
    written: list[str] = []
    for agent in dict.fromkeys(ticked):
        reach = body.get("their_agents")
        if reach is None:
            listed = _their_agents(conn, side, about, agent)
            if not listed and not human:
                continue  # nothing of that side to admit it for: it goes on waiting
            reach = listed or chat_access.NONE
        entry = {
            "agents": [agent],
            "owner_id": side,
            "their_agents": reach,
            "their_human": human,
            "duration": DURATION[reply_id],
            "incoming": incoming,
        }
        for field in ("allowed", "denied"):
            if field in body:
                entry[field] = body[field]
        written.append(chat_access.create_allow(conn, owner, entry))
    return written


def _chat_mode(
    conn: Connection, request: Any, body: dict[str, Any], about: Subjects, ticked: list[str]
) -> list[str]:
    """The entries of `chat_mode` (§9.6): one per ticked agent that is in one of the request's
    agent chats, without an end and `manual`, covering the other agents of those chats and
    nobody else, never the side's human; their ids. A reach the answer names can only cut that
    down (`their_agents` as a list or `"none"`; `"all"` adds nobody), and `their_human: true`
    was refused before (`check_answer`): this reply is about the agent chats alone
    (hub/context/chat-access.md). An agent left with nobody to be
    admitted for gets no entry and goes on waiting, as with an allow reply."""
    owner, side = request.to_human, request.proposal["side"]
    reach = body.get("their_agents")
    written: list[str] = []
    for agent in dict.fromkeys(ticked):
        others = _in_agent_chats(about, agent)
        if reach == chat_access.NONE:
            others = []
        elif isinstance(reach, list):
            others = [a for a in others if a in reach]
        live = _live(conn, side, others) if others else set()
        others = [a for a in others if a in live]
        if not others:
            continue
        entry = {
            "agents": [agent],
            "owner_id": side,
            "their_agents": others,
            "their_human": False,
            "duration": None,
            "incoming": chat_access.MANUAL,
        }
        for field in ("allowed", "denied"):
            if field in body:
                entry[field] = body[field]
        written.append(chat_access.create_allow(conn, owner, entry))
    return written


def _decline(
    conn: Connection,
    request: Any,
    reason: str,
    *,
    only: Iterable[str] | None = None,
    close_agent_chats: bool = True,
) -> None:
    """The waiting agents leave every chat in which they wait for the request's side; none
    while the gate is off, where no agent waits. An agent chat in which one of them waits
    closes (§9.8, "Closing"), with the gate on or off. For `chat_mode`, which acts as `no` for
    what the request asks about in a project and for its ticked agents: with `only`, those
    agents alone leave, and no agent chat closes."""
    from maity_hub import agent_chats, group_chats

    side = request.proposal["side"]
    if close_agent_chats:
        agent_chats.declined(conn, request.to_human, side)
    leaving = None if only is None else set(only)
    for agent, stays in _waiting(conn, request.to_human).get(side, {}).items():
        if leaving is not None and agent not in leaving:
            continue
        for s in stays:
            chat = group_chats.find(conn, s.project_id, s.conversation_id)
            membership = conn.execute(
                select(t.membership.c.id).where(
                    t.membership.c.project_id == s.project_id,
                    t.membership.c.agent_id == s.agent_id,
                    t.membership.c.active.is_(True),
                )
            ).scalar()
            if chat is not None and membership is not None:
                group_chats.remove(conn, chat, membership, request.to_human, reason, None)


@chat_access_history.flushes
def settle(conn: Connection, s: proposals.Settlement) -> None:
    """The owner's answer (§9.6): an allow reply writes one entry per ticked agent, `chat_mode`
    one `manual` entry per ticked agent in an agent chat and lets the ticked agents leave the
    chats of a project in which they wait, `no` lets the waiting agents leave, `block` writes a
    deny entry. Then each chat of the owner's agents is settled again, and a side still waited
    for gets a new request at once. The hub's own withdrawal applies nothing; the owner's
    counts as `no`.

    A reply is refused before anything is written, in the order §9.6 names: after the route's
    checks (`check_answer`), the reply itself and its mode (`_mode`: `no_agent_chat`,
    `needs_decision_model` for the request, the value of `incoming`), the ticks
    (`not_on_this_request`), the reach and the rules."""
    from maity_hub import chat_gate

    request = conn.execute(select(t.request).where(t.request.c.id == s.request.id)).one()
    owner, side = request.to_human, request.proposal["side"]
    if s.outcome == "withdrawn" and s.answerer is None:
        return
    reply = "no" if s.outcome == "withdrawn" else s.reply_id
    body: dict[str, Any] = s.chat_access or {}
    from maity_hub import chat_rules

    cause = chat_access_history.Cause(chat_access_history.REQUEST, request_id=request.id)
    with deferred(conn), chat_access_history.caused(cause):
        with chat_rules.announcing(conn, owner):  # takes the owner's row first (`_lock`)
            entries: list[str] = []
            incoming: str | None = None
            about = _subjects(conn, request)
            if reply in DURATION or reply == CHAT_MODE:
                incoming = _mode(conn, request, str(reply), body, about)
                ticked = _ticked(body, about)
                _check_reach_and_rules(conn, side, body)
                if reply == CHAT_MODE:
                    entries = _chat_mode(conn, request, body, about, ticked)
                    _decline(conn, request, DECLINED, only=ticked, close_agent_chats=False)
                else:
                    entries = _allow(conn, request, str(reply), body, about, ticked, incoming)
            else:
                ticked = about.agents
                if reply == "block":
                    if ticked:
                        entries = [
                            chat_access.create_deny(
                                conn, owner, {"agents": ticked, "owner_id": side}
                            )
                        ]
                else:
                    _decline(conn, request, DECLINED)
            chat_access_history.answered(
                conn,
                owner,
                request_id=request.id,
                side=side,
                reply_id=str(reply),
                withdrawn=s.outcome == "withdrawn",
                agents=ticked,
                body=body,
                entries=entries,
                incoming=incoming,
            )
            chat_gate.recheck(conn, owner)
        sync(conn, owner)


def _view(conn: Connection, request: Any, proposal: dict[str, Any]) -> dict[str, Any]:
    """What the inbox draws its checkboxes from: the side, and the agents waiting or held for
    it now (each ticked by default), with whether the side's human is in one of their chats;
    and what says which replies will be taken (`_mode`): `foreign`, `decision_model`,
    `agent_chats` and `project_chats`. A closed request is about nothing: no agent, no chat,
    and so neither `foreign` nor `project_chats`."""
    side = proposal["side"]
    about = _subjects(conn, request) if request.status == "open" else NOTHING
    # An agent chat has no human in it: only a project's chat can hold the side's human.
    human_in = any(
        _people_in(conn, s.conversation_id, side)[1]
        for stays in about.stays.values()
        for s in stays
    )
    waiting = {*about.stays, *about.chats}
    held = set(_held_agents({"held": about.held}))
    agents = about.agents
    names = _handles(conn, {side, *agents})
    return {
        "chat_access_request": {
            "side": {"id": side, "handle": names[side]},
            "agents": [
                {"id": a, "handle": names[a], "waiting": a in waiting, "held": a in held}
                for a in agents
            ],
            "their_human_in_chat": human_in,
            "foreign": _foreign(conn, side, about),
            "decision_model": chat_access.decision_model_works(conn, request.to_human),
            "agent_chats": about.agent_chats,
            "project_chats": about.project_chats,
        }
    }


proposals.register(
    KIND,
    settle,
    proposals.Answerer(
        refusal="only the owner of the waiting agents answers this",
        reply_required=True,
    ),
    view=_view,
)
