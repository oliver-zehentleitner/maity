"""Conversations (docs/api.md §9): direct ones and group chats.

A direct conversation is a human's private chat with an agent it owns: `message`
events of type `chat` whose `conversation_id` is the agent's member id, between the
two of them, nobody else. A group chat (`group_chats`, §9.2) is a room of members whose
messages carry its `cnv-…` id. Both are read and written through the same endpoints;
the hub tells them apart by the id, a client by `kind`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field, StrictBool, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, func, select

from maity_hub import (
    access,
    attachments,
    chat_gate,
    chat_meat_proxy,
    chat_rules,
    chat_verdicts,
    conversation_list,
    events,
    group_chats,
    idempotency,
    instances,
    namespace,
    outside_chat,
    paging,
    pins,
)
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, ConversationsCaller, engine_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found
from maity_hub.models import Strict, Written, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.routes.events import (
    MessageIn,
    chat_parties,
    post_message,
    remember_read,
    writer,
)
from maity_hub.views import principal_id, principal_ids, sees_chat_reasons, shape_deleted, ts

router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200
SEQ_MAX = 2**63 - 1


class ChatIn(Written):
    """A chat message. A direct chat is never resolved for mentions, a group chat
    against its participants (§8.6); a client's `mentions` is `read_only` on both."""

    attachments: list[str] = Field(default_factory=list)
    body: str = markdown()
    to_instance: str | None = None  # a direct chat only (§9.1)

    @field_validator("body")
    @classmethod
    def _text_or_attachments(cls, value: str, info: ValidationInfo) -> str:
        """A message has text, or names attachments and may then have none (§8.7)."""
        if not value and not info.data.get("attachments"):
            raise PydanticCustomError(
                "string_too_short", "String should have at least 1 character", {"min_length": 1}
            )
        return value


class GroupIn(Strict):
    title: str | None = title(default=None)
    participants: list[str] = Field(max_length=200)


class GroupPatch(Strict):
    title: str | None = title()  # given, `null` clears it


class ParticipantIn(Strict):
    member_id: str


@dataclass(frozen=True)
class Outsider:
    """A human who is no member of the project but owns an agent that is one: it reads
    along in exactly the chats its agents are in, and nothing else of the project
    (§9.2). Shaped like a `Membership` where the chat code reads one."""

    project: Any
    principal_id: str
    kind: str = "human"
    id: int = -1  # names no membership row
    trust: str | None = None  # holds no trust in the project
    role: str | None = None  # nor a role

    def may(self, scope: str) -> bool:
        del scope
        return False


def outsider(conn: Connection, caller: Caller, slug: str) -> Outsider | None:
    """The caller as an owner outside the project, or None."""
    if caller.kind != "human" or caller.human_id is None:
        return None
    project = namespace.resolve(conn, slug)
    if project is None:
        return None
    agent = conn.execute(
        select(t.membership.c.id)
        .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.agent_profile.c.owner_id == caller.human_id,
        )
        .limit(1)
    ).first()
    return Outsider(project, caller.human_id) if agent is not None else None


def _reader(conn: Connection, caller: Caller, slug: str) -> Any:
    """A member, or an owner outside the project, who may read chats; `not_found` for
    anyone else, so the route says nothing of the project to an outsider (§9.2)."""
    try:
        return membership(conn, caller, slug)
    except ApiError:
        found = outsider(conn, caller, slug)
        if found is None:
            raise
        return found


def _observer() -> ApiError:
    return ApiError(
        403, "forbidden", "an owner reads along and does not act", {"reason": "observer"}
    )


def _redaction(row: Any, reader: Any, group_readers: set[str] | None) -> dict[str, Any] | None:
    """`{at, by, reason}` of a redacted message; the reason by §8.5's chat rule: the
    direct chat's human party, a group chat's humans as `group_readers` says, and the
    redactor; an agent and an owner reading along get null."""
    if not row.redacted:
        return None
    tomb = row.payload or {}
    mine = reader is not None and tomb.get("by") == reader.principal_id
    shown = sees_chat_reasons(reader, group_readers) or mine
    return {
        "at": tomb.get("at"),
        "by": tomb.get("by"),
        "reason": tomb.get("reason") if shown else None,
    }


def message_views(conn: Connection, rows: list[Any], reader: Any = None) -> list[dict[str, Any]]:
    """Messages as §9.1 and §9.2 show them to `reader` (a `Membership`; None for its
    writer)."""
    readers = group_chats.reason_readers(
        conn, {r.conversation_id for r in rows if r.redacted and r.conversation_id}
    )
    delivered = (
        dict(
            conn.execute(
                select(t.message_delivery.c.seq, t.message_delivery.c.delivered_at).where(
                    t.message_delivery.c.seq.in_([r.seq for r in rows])
                )
            ).all()
        )
        if rows
        else {}
    )
    # The senders of the page in one read, not one per message.
    senders = principal_ids(conn, [r.actor_membership for r in rows])
    # A message from an agent names its instance (§9, §6.17); a human's has none.
    instance_of = instances.instances_of(conn, [r.actor_credential_id for r in rows])
    # Each human's current verdict, none on a redacted message (§9.7).
    verdicts = chat_verdicts.of_messages(conn, rows)
    # A deleted account among the mentions is shown as one (§2.9).
    payloads = attachments.with_tombstones(
        conn, shape_deleted(conn, [r.payload or {} for r in rows])
    )
    views = []
    for row, payload in zip(rows, payloads, strict=True):
        group = group_chats.is_group(row.conversation_id)
        view: dict[str, Any] = {
            "id": f"evt-{row.seq}",
            "seq": row.seq,
            "conversation_id": row.conversation_id,
            # An owner outside the project writes with no membership (§9.1): its human id.
            "from": senders.get(row.actor_membership) or row.actor_human_id,
            "from_instance": (
                None if row.actor_bridge else instance_of.get(row.actor_credential_id or "")
            ),
            "to": payload.get("to"),
            "to_instance": payload.get("to_instance"),  # a direct chat's, as written (§9.1)
            "body": None if row.redacted else payload.get("body"),
            "sent_at": ts(row.at),
        }
        if row.actor_bridge:  # carried by a bridge for the sender (§2.3)
            view["via"] = row.actor_bridge
        if not group:  # several recipients: no read receipt is modelled (§9.2)
            view["delivered_at"] = ts(delivered.get(row.seq))
        view |= {
            # A direct chat is never resolved; a group chat's resolved mentions (§8.6).
            "mentions": [] if row.redacted or not group else payload.get("mentions") or [],
            "attachments": [] if row.redacted else payload.get("attachments") or [],
            "redacted": bool(row.redacted),  # as in the list preview (§9.3)
            "redaction": _redaction(
                row, reader, readers.get(row.conversation_id) if group else None
            ),
            "verdicts": verdicts.get(row.seq, []),
        }
        views.append(view)
    return views


def message_view(conn: Connection, row: Any, reader: Any = None) -> dict[str, Any]:
    return message_views(conn, [row], reader)[0]


def _party(conn: Connection, mine: Any, agent_id: str, *, hidden: bool) -> tuple[Any, Any]:
    """The caller must be one of a direct conversation's two parties: anyone else gets
    `not_found` for the conversation itself (§9.1), `forbidden` on its messages, but
    `not_found` on those too in an outsider's agent's chat, which exists for its two parties
    alone (§9.1, "An outsider's agent and its owner"). The parties are told apart by their
    principal, since the owner of such an agent may hold no membership (`Outsider`); an
    `Outsider` is a party of no other direct chat. Returns the two."""
    try:
        agent, human = chat_parties(conn, mine, agent_id)
    except ApiError:
        raise not_found() from None
    outside = outside_chat.is_outside(agent)
    if isinstance(mine, Outsider) and not outside_chat.owner_party(human):
        raise not_found()  # an owner outside reads no member's direct chat
    if mine.principal_id not in (agent.agent_id, human.human_id):
        if hidden or outside:
            raise not_found()
        raise forbidden(message="a conversation is its two parties' alone")
    return agent, human


def _group(conn: Connection, mine: Membership, conversation_id: str) -> tuple[Any, str]:
    """The group chat and the caller's access to it; `not_found` without access, an agent
    with trust `outside` included (`group_chats.access`)."""
    group = group_chats.find(conn, mine.project.id, conversation_id)
    found = group_chats.access(conn, conversation_id, mine) if group is not None else None
    if found is None:
        raise not_found()
    return group, found


def reads_messages(conn: Connection, mine: Membership, conversation_id: str) -> bool:
    """Whether `…/conversations/{id}/messages` answers this member now (§9.1, §9.2), by the
    checks that route makes: one of a direct chat's two parties, a group chat's participant
    or a human reading it along. What `conversation_id` of one event shows (§8.9)."""
    try:
        if group_chats.is_group(conversation_id):
            _group(conn, mine, conversation_id)
        else:
            _party(conn, mine, conversation_id, hidden=True)
    except ApiError:
        return False
    return True


def _messages(project_id: str, conversation_id: str, reader: Any = None) -> Any:
    """A conversation's messages, but those in the reader's hidden isolation windows
    (§6.2, §9.2)."""
    query = select(t.event).where(
        t.event.c.project_id == project_id,
        t.event.c.kind == "message",
        t.event.c.conversation_id == conversation_id,
    )
    visible = events.outside_windows(reader)
    return query if visible is None else query.where(visible)


PREVIEW = 200  # code points (§9)


def _preview(conn: Connection, row: Any) -> dict[str, Any] | None:
    """A message as a list preview: text for the list, never mentions (§9.1)."""
    if row is None:
        return None
    body = None if row.redacted else (row.payload or {}).get("body")
    return {
        "seq": row.seq,
        # An owner outside the project writes with no membership (§9.1): its human id.
        "from": principal_id(conn, row.actor_membership) or row.actor_human_id,
        "body": body[:PREVIEW] if isinstance(body, str) else None,
        "sent_at": ts(row.at),
        "redacted": bool(row.redacted),
    }


def _read_mark(conn: Connection, reader: int, conversation_id: str) -> int:
    found = conn.execute(
        select(t.conversation_read.c.last_seq).where(
            t.conversation_read.c.reader == reader,
            t.conversation_read.c.conversation_id == conversation_id,
        )
    ).scalar()
    return int(found or 0)


# --- the list (§9.3) ---------------------------------------------------------------------


def _short(person: dict[str, Any]) -> dict[str, Any]:
    """A participant as the list shows it; an agent with its global name (§6.3)."""
    return {k: person[k] for k in conversation_list.SHORT if k in person}


def _with_meat_proxy(
    conn: Connection,
    project_id: str,
    conversation_id: str,
    participants: list[dict[str, Any]],
    caller: Caller,
) -> list[dict[str, Any]]:
    viewer = caller.human_id if caller.kind == "human" else None
    chat_meat_proxy.shown(conn, [(project_id, conversation_id, participants)], viewer)
    return participants


def _direct_item(conn: Connection, mine: Any, caller: Caller, agent_id: str) -> dict[str, Any]:
    agent, human = chat_parties(conn, mine, agent_id)
    query = _messages(mine.project.id, agent_id, getattr(mine, "row", None))
    last = conn.execute(query.order_by(t.event.c.seq.desc()).limit(1)).first()
    people = group_chats.people(conn, [m for m in (human.id, agent.id) if m is not None])
    owner = (
        outside_chat.person(conn, human.human_id)
        if outside_chat.owner_party(human)
        else people[human.id]
    )
    return {
        "id": agent_id,
        "kind": "direct",
        "agent_id": agent_id,
        "title": None,
        "participants": _with_meat_proxy(
            conn,
            mine.project.id,
            agent_id,
            [_short(owner), _short(people[agent.id])],
            caller,
        ),
        "access": "party",
        "closed_at": None,
        "last_message_at": ts(last.at) if last is not None else None,
        "unread": _direct_unread(conn, mine, caller, agent, human),
        "mentions_unread": 0,
        "last_message": _preview(conn, last),
        "_activity": last.at if last is not None else agent.joined_at,
    }


def _direct_unread(conn: Connection, mine: Any, caller: Caller, agent: Any, human: Any) -> int:
    """The other party's messages after what this reader has seen (§9.1): the owner of an
    agent with trust `outside` reads by its mark on the agent's membership, member or not
    (`outside_chat.reader`)."""
    agent_id = agent.agent_id
    if caller.kind == "human" and outside_chat.is_outside(agent):
        return outside_chat.unread(conn, agent)
    if caller.kind == "human":
        seen = _read_mark(conn, mine.id, agent_id)
    else:  # the agent's side is its event cursor
        seen = conversation_list.agent_cursor(conn, caller, mine.id)
    counted = select(func.count()).where(
        t.event.c.project_id == mine.project.id,
        t.event.c.kind == "message",
        t.event.c.conversation_id == agent_id,
        t.event.c.seq > seen,
        outside_chat.others_messages(mine.id, mine.principal_id),
    )
    visible = events.outside_windows(getattr(mine, "row", None))
    count = conn.execute(counted if visible is None else counted.where(visible)).scalar_one()
    return int(count)


def _window(conn: Connection, group: Any, mine: Membership, found: str) -> int:
    """The seq after which the caller's window starts (§9.2): its latest join, for an
    observer the earliest join of its agents in the chat (`group_chats.observer_window`)."""
    current = group_chats.stays(conn, group.id)
    if found == "participant":
        return int(next(s.window_after for s in current if s.membership_id == mine.id))
    owned = set(
        conn.execute(
            select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == mine.principal_id)
        ).scalars()
    )
    return group_chats.observer_window(current, owned)


def _owned_agents(conn: Connection, mine: Membership, caller: Caller) -> list[str]:
    # Kept on purpose, though the lists use `conversation_list.owned_agents`: it is the
    # independent reference `tests/test_conversation_list.py` compares them with.
    if caller.kind == "agent":
        return [caller.agent_id] if caller.agent_id else []
    return list(
        conn.execute(
            select(t.membership.c.agent_id)
            .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
            .where(
                t.membership.c.project_id == mine.project.id,
                t.membership.c.active.is_(True),
                t.agent_profile.c.owner_id == caller.human_id,
            )
            .order_by(t.agent_profile.c.handle)
        ).scalars()
    )


@router.get("/projects/{owner}/{slug}/conversations")
def list_conversations(
    slug: str,
    request: Request,
    caller: ConversationsCaller,
    observed: bool = False,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    """Every conversation the caller is in, both kinds, newest activity first (§9.3).
    `renew=false` made the read renew no lease (`conversations_caller`); the answer is
    the same either way."""
    if request.query_params.get("renew", "true") not in ("true", "false"):
        raise invalid({"renew": "not_a_boolean"})
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        items = []
        if isinstance(mine, Membership):
            owned = conversation_list.owned_agents(conn, [mine], caller)
            items = conversation_list.direct_entries(conn, [mine], caller, owned)
            if not access.reads_from_outside(mine):  # in no group chat, also one it was put in
                items += conversation_list.group_entries(conn, [mine], observed)
        else:
            # An owner outside: the direct chat of each agent of theirs with trust `outside`,
            # with or without `observed` (§9.1), and on request exactly its agents' group
            # chats (§9.2).
            items = outside_chat.entries(conn, mine.principal_id, [mine.project.id])
            if observed:
                items += conversation_list.group_entries(conn, [mine], True)
        _mark_pinned(conn, caller, items)
        items.sort(key=lambda i: (i["_activity"], i["id"]), reverse=True)
        items.sort(key=_band)
        bound = paging.scope(observed=observed, bands=_BAND_ORDER)
        if cursor is not None:
            at, after = paging.uncursor(cursor, bound)
            band, after_id = _after_band(after)
            items = [
                i
                for i in items
                if _band(i) > band
                or (_band(i) == band and (i["_activity"], i["id"]) < (at, after_id))
            ]
        page = items[:limit]
        next_cursor = (
            paging.cursor(page[-1]["_activity"], f"{_band(page[-1])}\x1f{page[-1]['id']}", bound)
            if len(items) > limit
            else None
        )
        for item in page:
            del item["_activity"], item["_project"]
        return JSONResponse({"items": page, "next_cursor": next_cursor})


@router.get("/me/conversations")
def list_my_conversations(
    request: Request,
    caller: AnyCaller,
    observed: bool = False,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    """The conversations the human has in every project it is an active member of, and the
    direct chat of each agent of theirs with trust `outside` elsewhere (§9.1), as one list,
    newest activity first, then by project name and id (§9.3, "Across projects")."""
    if caller.kind == "agent":
        raise humans_only("the chat overview across projects is for humans")
    if caller.kind != "human" or caller.human_id is None:
        raise forbidden()
    with engine_of(request).begin() as conn:
        mines = conversation_list.memberships(conn, caller.human_id)
        owned = conversation_list.owned_agents(conn, mines, caller)
        items = conversation_list.direct_entries(conn, mines, caller, owned)
        items += conversation_list.group_entries(conn, mines, observed)
        # The direct chat of each agent of theirs with trust `outside` in a project they are
        # no member of, with or without `observed` (§9.1, the lead's ruling of 2026-11-28).
        outside = outside_chat.entries(conn, caller.human_id)
        items += outside
        names = namespace.full_names(conn, [i["_project"] for i in items])
        by_project = {m.project.id: m.project for m in mines}
        if outside:
            by_project |= {
                row.id: row
                for row in conn.execute(
                    select(t.project).where(t.project.c.id.in_({i["_project"] for i in outside}))
                )
            }
        for item in items:
            item["_name"] = names[item["_project"]]
        _mark_pinned(conn, caller, items)
        # Newest first; where the moment is the same, by project name and id; in bands.
        items.sort(key=lambda i: (i["_name"], i["id"]))
        items.sort(key=lambda i: i["_activity"], reverse=True)
        items.sort(key=_band)
        counted = [i for i in items if i["unread"] is not None]
        totals = {
            "unread": sum(i["unread"] for i in counted),
            "mentions_unread": sum(i["mentions_unread"] for i in counted),
        }
        bound = paging.scope(me=True, observed=observed, bands=_BAND_ORDER)
        if cursor is not None:
            at, after = paging.uncursor(cursor, bound)
            band, rest = _after_band(after)
            name, _, after_id = rest.partition("\x1f")
            items = [
                i
                for i in items
                if _band(i) > band
                or (
                    _band(i) == band
                    and (
                        i["_activity"] < at
                        or (i["_activity"] == at and (i["_name"], i["id"]) > (name, after_id))
                    )
                )
            ]
        page = items[:limit]
        last = page[-1] if page else None
        next_cursor = (
            paging.cursor(
                last["_activity"], f"{_band(last)}\x1f{last['_name']}\x1f{last['id']}", bound
            )
            if last is not None and len(items) > limit
            else None
        )
        for item in page:
            full_name = item.pop("_name")
            project = by_project[item["_project"]]
            owner, _, slug = full_name.partition("/")
            item["project"] = {
                "owner": owner,
                "slug": slug,
                "full_name": full_name,
                "name": project.name,
            }
            del item["_activity"], item["_project"]
        return JSONResponse({"items": page, "next_cursor": next_cursor, "totals": totals})


def _mark_pinned(conn: Connection, caller: Caller, items: list[dict[str, Any]]) -> None:
    """`pinned` on every item: the human's own pins, never an agent's (§9.3)."""
    held = (
        pins.pinned(conn, caller.human_id) if caller.kind == "human" and caller.human_id else set()
    )
    for item in items:
        item["pinned"] = (item["_project"], item["id"]) in held


# Names this band order in the cursor's scope (§1.4). A cursor minted for the earlier
# order, where a quiet pin sat below every chat with something new, is refused.
_BAND_ORDER = "pinned-top"


def _band(item: dict[str, Any]) -> int:
    """The item's band (§9.3 "Pinned"): pinned with unread, quietly pinned, unpinned with
    unread, the rest. An observer's `null` counts as no unread."""
    if item["pinned"]:
        return 0 if item["unread"] else 1
    return 2 if item["unread"] else 3


def _after_band(after: str) -> tuple[int, str]:
    """A cursor's band and the rest of its position."""
    band, _, rest = after.partition("\x1f")
    if band not in ("0", "1", "2", "3"):
        raise invalid({"cursor": "invalid"})
    return int(band), rest


PACKET_CONVERSATIONS = 50  # in the resume packet (§5.2)
PACKET_FIELDS = ("id", "kind", "title", "unread", "mentions_unread", "last_message_at", "closed_at")


def conversation_packet(conn: Connection, mine: Membership, caller: Caller) -> list[dict[str, Any]]:
    """`conversations` of the resume packet: the agent's direct one and its group chats,
    newest activity first, at most 50, with the list's counts (§5.2, §9.3)."""
    owned = conversation_list.owned_agents(conn, [mine], caller)
    items = conversation_list.direct_entries(conn, [mine], caller, owned)
    if not access.reads_from_outside(mine):  # its direct one alone (§2.3 "Outside", §9.1)
        items += conversation_list.group_entries(conn, [mine], False)
    items.sort(key=lambda i: (i["_activity"], i["id"]), reverse=True)
    return [
        {
            **{k: i[k] for k in PACKET_FIELDS},
            # The humans for whom the meat-proxy mode holds in this chat (§9.3).
            "meat_proxy": chat_meat_proxy.packet(i["participants"]),
        }
        for i in items[:PACKET_CONVERSATIONS]
    ]


# --- pins (§9.3 "Pinned") ------------------------------------------------------------------


def _pin_target(conn: Connection, caller: Caller, slug: str, conversation_id: str) -> Any:
    """The caller, as of the project lock, for a chat it reads; `not_found` as GET for
    any other (§9.1, §9.2)."""
    if caller.kind != "human" or caller.human_id is None:
        raise humans_only("only a human pins a chat")
    events.lock_project(conn, _reader(conn, caller, slug).project.id)
    mine = _reader(conn, caller, slug)
    if group_chats.is_group(conversation_id):
        _group(conn, mine, conversation_id)
    else:
        _party(conn, mine, conversation_id, hidden=True)
    return mine


@router.put("/projects/{owner}/{slug}/conversations/{conversation_id}/pin")
def pin_conversation(
    slug: str, conversation_id: str, request: Request, caller: AnyCaller
) -> Response:
    with engine_of(request).begin() as conn:
        mine = _pin_target(conn, caller, slug, conversation_id)
        pins.pin(conn, str(caller.human_id), mine.project.id, conversation_id)
    return Response(status_code=204)


@router.delete("/projects/{owner}/{slug}/conversations/{conversation_id}/pin")
def unpin_conversation(
    slug: str, conversation_id: str, request: Request, caller: AnyCaller
) -> Response:
    with engine_of(request).begin() as conn:
        mine = _pin_target(conn, caller, slug, conversation_id)
        pins.unpin(conn, str(caller.human_id), mine.project.id, conversation_id)
    return Response(status_code=204)


# --- group chats (§9.2) --------------------------------------------------------------------


@router.post("/projects/{owner}/{slug}/conversations")
def create_group(slug: str, body: GroupIn, request: Request, caller: AnyCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        # No chat to read along in yet: an owner outside gets not_found here (§9.2).
        project_id = membership(conn, caller, slug).project.id
        if caller.human_id is not None:  # the creator's own agents: the add is the yes (§9.6)
            chat_gate.lock_for_yes(conn, caller.human_id, project_id, body.participants)
        events.lock_project(conn, project_id)
        mine = membership(conn, caller, slug)  # as of the lock
        if mine.kind != "human":  # the hub's jour fixe thread is no route (§20.5)
            raise humans_only("only a human creates a group chat")
        if mine.trust == "guest":  # a guest chats where it is invited (§2.3, §9.2)
            raise forbidden("events:post", "a guest creates no group chat")
        conversation_id = group_chats.create(
            conn,
            mine.project,
            mine.row,
            body.title,
            body.participants,
            caller.actor(mine.id),
        )
        return idempotency.Outcome(
            201, "conversation", conversation_id, _load(conn, mine, conversation_id)
        )

    return idempotency.run(engine_of(request), request, caller, action)


def _locked(conn: Connection, caller: Caller, slug: str, conversation_id: str) -> Membership:
    """The caller's membership read after the project lock: a write to a chat decides on
    the membership, the chat, the caller's access and the audience as of the lock, so a
    leave, a close or a removal that commits first is never overtaken (§9.2)."""
    # An owner outside: observer for a chat it reads along, else not_found (§9.2).
    first = writer(conn, caller, slug, conversation_id=conversation_id)
    events.lock_project(conn, first.project.id)
    return membership(conn, caller, slug)


def _chat_writer(conn: Connection, caller: Caller, slug: str, conversation_id: str) -> Any:
    """`_locked` for a post in a chat, and for an owner outside the project the `Outsider`
    as of the lock in its own agent's direct chat with trust `outside`, which it writes in
    (§9.1); any other caller and chat answer as `_locked` does."""
    try:
        return _locked(conn, caller, slug, conversation_id)
    except ApiError as refused:
        if refused.code != "not_found" or group_chats.is_group(conversation_id):
            raise
        found = outsider(conn, caller, slug)
        if found is None:
            raise
        events.lock_project(conn, found.project.id)
        found = outsider(conn, caller, slug)  # as of the lock
        if found is None or not outside_chat.owner_reads(
            conn, found.project.id, found.principal_id, conversation_id
        ):
            raise
        return found


def _is_pinned(conn: Connection, mine: Any, conversation_id: str) -> bool:
    """Whether the caller pinned the chat; never for an agent (§9.3 "Pinned")."""
    if mine.kind != "human":
        return False
    return (mine.project.id, conversation_id) in pins.pinned(conn, mine.principal_id)


def _load(conn: Connection, mine: Membership, conversation_id: str) -> dict[str, Any]:
    group, found = _group(conn, mine, conversation_id)
    return {
        **group_chats.view(conn, group, found, _viewer(mine)),
        "pinned": _is_pinned(conn, mine, conversation_id),
        **_rules(conn, mine, found, conversation_id),
    }


def _rules(conn: Connection, mine: Any, found: str, conversation_id: str) -> dict[str, Any]:
    """`chat_rules` for the agent participant reading its own chat (§9.6, "Rules per side"):
    every other reader gets no such field, a bridge serving it included."""
    agent_id = getattr(getattr(mine, "row", None), "agent_id", None)  # an owner outside: none
    if agent_id is None or found != "participant" or getattr(mine, "bridged", False):
        return {}
    return {"chat_rules": chat_rules.for_chat(conn, agent_id, conversation_id)}


def _viewer(mine: Any) -> str | None:
    """The human reading, who alone sees its own `meat_proxy_chat` (§9.3)."""
    return str(mine.principal_id) if mine.kind == "human" else None


def _load_for_caller(conn: Connection, conversation_id: str, request: Request) -> dict[str, Any]:
    """A replay shows the chat to the caller as it is now."""
    row = conn.execute(select(t.conversation).where(t.conversation.c.id == conversation_id)).one()
    slug = namespace.name_of(conn, row.project_id)
    mine = membership(conn, request.state.caller, str(slug))
    found = group_chats.access(conn, conversation_id, mine)
    if found is None:  # a replay shows nothing the caller may no longer read (as #271)
        raise not_found()
    return {
        **group_chats.view(conn, row, found, _viewer(mine)),
        "pinned": _is_pinned(conn, mine, conversation_id),
        **_rules(conn, mine, found, conversation_id),
    }


idempotency.register(
    "conversation", _load_for_caller, idempotency.in_project(idempotency.column_of(t.conversation))
)


@router.get("/projects/{owner}/{slug}/conversations/{conversation_id}")
def get_conversation(
    slug: str, conversation_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        if group_chats.is_group(conversation_id):
            return JSONResponse(_load(conn, mine, conversation_id))
        # A direct one answers its list item, so any item opens by its id (§9.1).
        _party(conn, mine, conversation_id, hidden=True)
        item = _direct_item(conn, mine, caller, conversation_id)
        del item["_activity"]
        return JSONResponse({**item, "pinned": _is_pinned(conn, mine, conversation_id)})


def _manager(conn: Connection, mine: Membership, conversation_id: str) -> Any:
    """The chat, for a caller who may rename it or change who is in it (§9.2): its
    creator while a participant, a human participant with `members:admin`."""
    if not group_chats.is_group(conversation_id):
        _party(conn, mine, conversation_id, hidden=True)
        raise invalid({"conversation": "direct"}, "a direct conversation does not change")
    group, found = _group(conn, mine, conversation_id)
    if found == "observer":
        raise _observer()
    creator = group.created_by == mine.id
    if mine.kind != "human" or not (creator or mine.may("members:admin")):
        raise forbidden(message="the creator or a human admin in the chat manages it")
    return group


@router.patch("/projects/{owner}/{slug}/conversations/{conversation_id}")
def patch_conversation(
    slug: str, conversation_id: str, body: GroupPatch, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = _locked(conn, caller, slug, conversation_id)
        group = _manager(conn, mine, conversation_id)
        group_chats.rename(conn, group, body.title, caller.actor(mine.id))
        return idempotency.Outcome(
            200, "conversation", conversation_id, _load(conn, mine, conversation_id)
        )

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/conversations/{conversation_id}/participants")
def add_participant(
    slug: str, conversation_id: str, body: ParticipantIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        if caller.human_id is not None:  # its owner's add is the yes (§9.6)
            project_id = writer(conn, caller, slug, conversation_id=conversation_id).project.id
            chat_gate.lock_for_yes(conn, caller.human_id, project_id, [body.member_id])
        mine = _locked(conn, caller, slug, conversation_id)
        group = _manager(conn, mine, conversation_id)
        group_chats.add(conn, group, body.member_id, mine.principal_id, caller.actor(mine.id))
        return idempotency.Outcome(
            200, "conversation", conversation_id, _load(conn, mine, conversation_id)
        )

    return idempotency.run(engine_of(request), request, caller, action)


@router.delete("/projects/{owner}/{slug}/conversations/{conversation_id}/participants/{member_id}")
def remove_participant(
    slug: str, conversation_id: str, member_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = _locked(conn, caller, slug, conversation_id)
        leaving = member_id == mine.principal_id
        if leaving and group_chats.is_group(conversation_id):  # any participant leaves
            group, found = _group(conn, mine, conversation_id)
            if found == "observer":
                raise _observer()
        else:
            group = _manager(conn, mine, conversation_id)
        targets = conn.execute(
            select(t.membership.c.id)
            .where(
                t.membership.c.project_id == mine.project.id,
                (t.membership.c.agent_id == member_id) | (t.membership.c.human_id == member_id),
            )
            .order_by(t.membership.c.joined_at.desc())
        ).scalars()
        stays = [
            s for s in (group_chats.last_stay(conn, group.id, m) for m in targets) if s is not None
        ]
        if not stays:
            raise not_found()
        latest = max(stays, key=lambda s: s.id)
        if latest.here:
            latest = group_chats.remove(
                conn,
                group,
                latest.membership_id,
                mine.principal_id,
                "left" if leaving else "removed",
                caller.actor(mine.id),
            )
        # Not in the chat: its last stay as it is (§9.2).
        return idempotency.Outcome(
            200, "participation", str(latest.id), group_chats.participation(conn, latest)
        )

    return idempotency.run(engine_of(request), request, caller, action)


def _load_participation(conn: Connection, stay_id: str) -> dict[str, Any]:
    row = conn.execute(
        select(t.conversation_participant).where(t.conversation_participant.c.id == int(stay_id))
    ).one()
    return group_chats.participation(conn, row)


def _stay_project(conn: Connection, stay_id: str) -> str | None:
    found: str | None = conn.execute(
        select(t.conversation.c.project_id)
        .join(
            t.conversation_participant,
            t.conversation_participant.c.conversation_id == t.conversation.c.id,
        )
        .where(t.conversation_participant.c.id == int(stay_id))
    ).scalar()
    return found


# A stay ended by the call itself (leaving) is still the caller's to see: the project, not the
# chat, is what a replay of it re-checks.
idempotency.register(
    "participation", idempotency.plain(_load_participation), idempotency.in_project(_stay_project)
)


# --- messages (§9.1, §9.2) ---------------------------------------------------------------


class MeatProxyIn(Strict):
    meat_proxy: StrictBool | None


@router.put("/projects/{owner}/{slug}/conversations/{conversation_id}/meat-proxy")
def put_meat_proxy(
    slug: str, conversation_id: str, body: MeatProxyIn, request: Request, caller: AnyCaller
) -> Response:
    """A human's own choice of the meat-proxy mode for one chat it takes part in (§9.3, "Meat
    proxy per chat"): `204`, idempotent, no event, wakes nobody."""
    with engine_of(request).begin() as conn:
        if caller.kind != "human":
            raise humans_only("only a human sets the meat-proxy mode, for itself")
        mine = _reader(conn, caller, slug)
        if group_chats.is_group(conversation_id):
            _, found = _group(conn, mine, conversation_id)
            if found != "participant":  # it reads along without taking part
                raise _not_a_participant()
        elif isinstance(mine, Outsider):
            raise not_found()
        else:
            _party(conn, mine, conversation_id, hidden=True)
        chat_meat_proxy.put(
            conn, str(mine.principal_id), mine.project.id, conversation_id, body.meat_proxy
        )
    return Response(status_code=204)


def _not_a_participant() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "the chat is read along, not taken part in",
        {"reason": "not_a_participant"},
    )


@router.get("/projects/{owner}/{slug}/conversations/{conversation_id}/messages")
def read_messages(
    slug: str,
    conversation_id: str,
    request: Request,
    caller: AnyCaller,
    after: int | None = Query(default=None, ge=0, le=SEQ_MAX),
    before: int | None = Query(default=None, ge=1, le=SEQ_MAX),
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
) -> JSONResponse:
    if after is not None and before is not None:
        raise invalid({"before": "with_after"}, "after or before, not both")
    with engine_of(request).begin() as conn:
        mine = _reader(conn, caller, slug)
        group = None
        found = "party"
        window = 0
        agent: Any = None
        human: Any = None
        if group_chats.is_group(conversation_id):
            group, found = _group(conn, mine, conversation_id)
            window = _window(conn, group, mine, found)
        else:  # an owner outside: only its own agent's chat with trust `outside` (§9.1)
            agent, human = _party(conn, mine, conversation_id, hidden=False)
        query = _messages(mine.project.id, conversation_id, getattr(mine, "row", None))
        if before is not None:
            # The history, back to the conversation's first message, whenever the reader
            # joined; it marks nothing read and wakes nobody (§9.2).
            rows = list(
                reversed(
                    conn.execute(
                        query.where(t.event.c.seq < before)
                        .order_by(t.event.c.seq.desc())
                        .limit(limit)
                    ).all()
                )
            )
            cursor = 0
        else:
            start = max(after or 0, window)
            rows = list(
                conn.execute(
                    query.where(t.event.c.seq > start).order_by(t.event.c.seq).limit(limit)
                ).all()
            )
            cursor = rows[-1].seq if rows else start
            # A bridge reading for an agent delivers and marks nothing for it (§2.3).
            carried = caller.bridge is not None
            if group is None and not carried:
                events.mark_delivered(conn, rows, mine.principal_id)
            # A direct chat's human party, a group chat's participant; never an observer.
            marks = found == "participant" if group is not None else mine.kind == "human"
            if rows and marks and not carried and outside_chat.is_outside(agent):
                # The owner of an agent with trust `outside`, member or not: its mark on the
                # agent's membership (§9.1, `outside_chat.reader`).
                outside_chat.move_mark(
                    conn, agent.id, conversation_id, rows[-1].seq, mine.principal_id
                )
            elif rows and marks and not carried:
                remember_read(conn, mine.id, conversation_id, rows[-1].seq)
        earlier = None
        if rows:
            older = conn.execute(
                query.with_only_columns(t.event.c.seq).where(t.event.c.seq < rows[0].seq).limit(1)
            ).first()
            earlier = rows[0].seq if older is not None else None
        items = message_views(conn, rows, mine)
        return JSONResponse({"items": items, "cursor": cursor, "earlier": earlier})


def load_message(conn: Connection, seq: str) -> dict[str, Any]:
    row = conn.execute(select(t.event).where(t.event.c.seq == int(seq))).one()
    return message_view(conn, row)


def _reads_message(conn: Connection, mine: Membership, seq: str) -> bool:
    """As the conversation's messages read (§9.1, §9.2)."""
    conversation_id = conn.execute(
        select(t.event.c.conversation_id).where(t.event.c.seq == int(seq))
    ).scalar()
    return conversation_id is None or reads_messages(conn, mine, conversation_id)


_MESSAGE_IN_PROJECT = idempotency.in_project(
    idempotency.column_of(t.event, by="seq", key=int), _reads_message
)


def _sees_message(conn: Connection, seq: str, caller: Any) -> bool:
    """A member who reads the conversation, or an owner outside the project who reads its
    group chat along: a verdict's retry by them finds the message, as its first call did
    (§9.2, §9.7)."""
    if _MESSAGE_IN_PROJECT(conn, seq, caller):
        return True
    row = conn.execute(
        select(t.event.c.project_id, t.event.c.conversation_id).where(t.event.c.seq == int(seq))
    ).first()
    if row is None or row.conversation_id is None:
        return False
    # An outsider passes where a member does, as `_reader` hands one to the read routes: a
    # group chat it reads along, or its own agent's direct chat with trust `outside` (§9.1).
    mine: Any = outsider(conn, caller, namespace.name_of(conn, row.project_id))
    return mine is not None and reads_messages(conn, mine, row.conversation_id)


idempotency.register("message", idempotency.plain(load_message), _sees_message)


@router.post("/projects/{owner}/{slug}/conversations/{conversation_id}/messages")
def send_message(
    slug: str, conversation_id: str, body: ChatIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = _chat_writer(conn, caller, slug, conversation_id)
        if group_chats.is_group(conversation_id):
            if access.reads_from_outside(mine):
                raise not_found()  # no group chat is there for it, waiting or not (§2.3)
            if chat_gate.waiting(conn, conversation_id, mine.id):
                raise chat_gate.refuse_waiting()  # it does not post before its owner's yes
            _group(conn, mine, conversation_id)  # not_found for anyone without access
        else:
            _party(conn, mine, conversation_id, hidden=False)
        view = post_message(
            conn,
            mine,
            caller,
            MessageIn(
                kind="message",
                type="chat",
                body=body.body,
                attachments=body.attachments,
                conversation_id=conversation_id,
                to_instance=body.to_instance,
            ),
            settings_of(request),
        )
        return idempotency.Outcome(
            201, "message", str(view["seq"]), load_message(conn, str(view["seq"]))
        )

    return idempotency.run(engine_of(request), request, caller, action)


# --- verdicts (§9.7) -------------------------------------------------------------------------


class VerdictIn(Strict):
    """👍 or 👎 on a message; a sentence only with `disagree`, plain text that resolves no
    mention (§8.6), trimmed, an empty one read as none."""

    value: Literal["agree", "disagree"]
    sentence: str | None = None

    @field_validator("sentence")
    @classmethod
    def _sentence(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None or not value.strip():
            return None
        if info.data.get("value") == "agree":
            raise PydanticCustomError("agree_has_none", "a sentence goes with disagree only")
        value = value.strip()
        if len(value) > t.VERDICT_SENTENCE:  # code points
            raise PydanticCustomError(
                "string_too_long",
                "String should have at most {max_length} characters",
                {"max_length": t.VERDICT_SENTENCE},
            )
        return value


def _verdict(
    slug: str,
    conversation_id: str,
    seq: int,
    request: Request,
    caller: Caller,
    body: VerdictIn | None,
) -> JSONResponse:
    """`PUT` (`body`) or `DELETE` (None) of the caller's verdict on one message (§9.7)."""
    if caller.kind != "human" or caller.human_id is None or caller.bridge is not None:
        raise humans_only("only a human gives a verdict; an agent answers in text")
    human_id = caller.human_id

    def action(conn: Connection) -> idempotency.Outcome:
        # Everything as of the project's lock: a leave, a close or a redaction that commits
        # first is seen, and the audience is the chat's participants at the write (§9.2).
        events.lock_project(conn, _reader(conn, caller, slug).project.id)
        mine = _reader(conn, caller, slug)
        if group_chats.is_group(conversation_id):
            group, _ = _group(conn, mine, conversation_id)  # a participant or an observer
            group_chats.refuse_closed(group)
            current = group_chats.stays(conn, group.id)
            audience = group_chats.audience(current)  # a waiting agent reads none (§9.6)
            conversation = {"id": group.id, "kind": "group", "title": group.title}
            sides = chat_gate.sides_of(conn, current)
        else:  # a cross-project chat's id is none of this project's: not_found (§9.5)
            # An owner outside: only its own agent's chat with trust `outside` (§9.1).
            _, owner = _party(conn, mine, conversation_id, hidden=True)
            audience = [f"member:{conversation_id}", f"member:{owner.human_id}"]
            conversation = {"id": conversation_id, "kind": "direct", "title": None}
            sides = [owner.human_id]
        row = conn.execute(
            _messages(mine.project.id, conversation_id, getattr(mine, "row", None)).where(
                t.event.c.seq == seq
            )
        ).first()
        if row is None:
            raise not_found()
        if row.redacted:
            raise invalid({"seq": "redacted"}, "a redacted message takes no verdict")
        # An owner outside the project writes with no membership (§9.1): its human id.
        author = principal_id(conn, row.actor_membership) or row.actor_human_id
        if author == human_id:
            raise invalid({"seq": "own_message"}, "a verdict is on someone else's message")
        value = body.value if body is not None else None
        sentence = body.sentence if body is not None else None
        if sentence is not None:  # a text of its author in that chat (§9.6)
            chat_gate.boundary(conn, mine.project.id, human_id, sentence, sides)
        actor = (
            events.Actor(
                None,
                session_id=caller.session_id,
                credential_id=caller.credential_id,
                via=caller.via,
                human_id=human_id,
            )
            if isinstance(mine, Outsider)
            else caller.actor(mine.id)
        )
        chat_verdicts.change(
            conn,
            row,
            human_id,
            value,
            sentence,
            conversation=conversation,
            author=author,
            audience=audience,
            actor=actor,
        )
        return idempotency.Outcome(200, "message", str(seq), message_view(conn, row, mine))

    return idempotency.run(engine_of(request), request, caller, action)


@router.put("/projects/{owner}/{slug}/conversations/{conversation_id}/messages/{seq}/verdict")
def put_verdict(
    slug: str,
    conversation_id: str,
    seq: Annotated[int, Path(ge=1, le=SEQ_MAX)],
    body: VerdictIn,
    request: Request,
    caller: AnyCaller,
) -> JSONResponse:
    return _verdict(slug, conversation_id, seq, request, caller, body)


@router.delete("/projects/{owner}/{slug}/conversations/{conversation_id}/messages/{seq}/verdict")
def delete_verdict(
    slug: str,
    conversation_id: str,
    seq: Annotated[int, Path(ge=1, le=SEQ_MAX)],
    request: Request,
    caller: AnyCaller,
) -> JSONResponse:
    return _verdict(slug, conversation_id, seq, request, caller, None)
