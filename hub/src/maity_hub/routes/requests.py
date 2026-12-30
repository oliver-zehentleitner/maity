"""Requests to humans: the inbox, answers, withdrawal, blocked cards (docs/api.md §7)."""

from __future__ import annotations

import hashlib
import heapq
import json
import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import islice
from types import SimpleNamespace
from typing import Any, Literal, cast

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import Connection, and_, case, func, insert, not_, or_, select, update

from maity_hub import (
    agent_owners,
    avatars,
    bridges,
    chat_gate,
    chat_request,
    clock,
    cover,
    cross_owner,
    events,
    foreign_agent,
    idempotency,
    inbox,
    instances,
    jcs,
    mentions,
    namespace,
    orgs,
    paging,
    placements,
    proposals,
    request_sql,
    seats,
    ticker,
)
from maity_hub import tables as t
from maity_hub.access import Membership, member_row, membership, reads_from_outside
from maity_hub.auth import second_factor
from maity_hub.auth.caller import Caller
from maity_hub.cards import CLOSED
from maity_hub.clock import ts
from maity_hub.db import read_transaction
from maity_hub.deleted_accounts import deleted, deleted_person, shape_deleted
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, reader_of, settings_of
from maity_hub.errors import (
    ApiError,
    action_needs_owner,
    envelope,
    forbidden,
    humans_only,
    invalid,
    not_found,
    runner_owner_only,
)
from maity_hub.events import Actor, emit, lock_project
from maity_hub.ids import new_id
from maity_hub.jourfixe import triage as jour_fixe_triage
from maity_hub.models import Strict, Written, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.notifications import records
from maity_hub.principals import handles_of, member_id, principal_id, principal_ids
from maity_hub.replies import replies
from maity_hub.scopes import tokens_of

log = logging.getLogger(__name__)
router = APIRouter(route_class=ProjectRoute)

PAGE_DEFAULT, PAGE_MAX = 50, 200
SORTS = ("priority", "date", "agent")


class OptionIn(Strict):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    label: str = title()
    detail: str | None = markdown(default=None)


class NeedsInSessionIn(Strict):
    reason: str = markdown(min_length=1)
    member_id: str
    session_id: str | None = None


ACTION_METHODS = ("POST", "PUT", "PATCH", "DELETE")
ACTION_CLASSES = ("decision", "consent")
# Below the 64 KiB of the whole request (§1.7): the title and the JSON around the body need room,
# and a body over this gets a name instead of the bare `payload_too_large`.
ACTION_BODY_MAX = 48 * 1024


class ActionIn(Strict):
    """The full call a proxy asks the owner's go for (§2.3, §7); `body` is checked by hand
    for its own error names."""

    method: str
    path: str = Field(max_length=2048)
    query: str | None = Field(default=None, max_length=8192)
    body: str | None = None


class RequestCreate(Written):
    class_: str = Field(alias="class")
    title: str = title()
    summary: str | None = markdown(default=None)
    tried: str | None = markdown(default=None)
    options: list[OptionIn] = Field(default_factory=list, max_length=inbox.MAX_OPTIONS)
    priority: str = "normal"
    to: str | None = None
    task_id: str | None = None
    while_open: str | None = None  # absent: what the class says (`_while_open`)
    needs_in_session: NeedsInSessionIn | None = None
    on_behalf_of: str | None = None
    ktw_ref: str | None = Field(default=None, max_length=255)
    humans_only: bool = False
    action: ActionIn | None = None


class ForwardIn(Strict):
    to: str
    reason: str | None = markdown(default=None)
    on_behalf_of: str | None = None  # the owner whose forward a proxy records (§2.3)


class ChatAccessIn(Strict):
    """What the owner sets beside an allow reply or `chat_mode` to the request to chat with
    their agents (§9.6): the ticked agents (never `"all"`), the reach on the other side, its
    human, the rules for the entries the answer writes, and with an allow reply their mode
    (`incoming`, checked by `chat_request`, which names its refusals)."""

    agents: list[str] | None = Field(default=None, max_length=1000)
    their_agents: Literal["all", "none"] | list[str] | None = None
    their_human: bool | None = None
    allowed: str | None = None
    denied: str | None = None
    incoming: str | None = Field(default=None, max_length=64)


class AnswerIn(Written):
    on_behalf_of: str | None = None  # the owner whose answer a proxy records (§2.3)
    reply_id: str | None = Field(default=None, max_length=64)
    text: str | None = markdown(default=None, min_length=1)
    talk: Literal[True] | None = None
    # A human's edit of a preference proposal, with the version it was made on (§19.4).
    markdown: str | None = Field(default=None, max_length=16384)
    base_version: int | None = Field(default=None, ge=0)
    chat_access: ChatAccessIn | None = None

    def chat_access_body(self) -> dict[str, Any] | None:
        """`chat_access` as the settlement reads it: what was sent, a `null` reach left out."""
        if self.chat_access is None:
            return None
        sent = self.chat_access.model_dump(exclude_unset=True)
        return {
            k: v
            for k, v in sent.items()
            if v is not None or k not in ("agents", "their_agents", "their_human")
        }


class WithdrawIn(Strict):
    reason: str | None = markdown(default=None)


def klass(row: Any) -> str:
    value: str = row._mapping["class"]
    return value


# --- views -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Known:
    """What the views of a page read of other tables, each in one query for all its rows
    (`request_views`): a single read is a page of one."""

    memberships: dict[int, Any]
    agent_names: dict[str, str | None]
    humans: dict[str, Any]
    avatars: dict[str, str | None]
    instances: dict[tuple[str, int], str | None]
    cards: dict[str, Any]
    reports: dict[str, Any]
    needs: dict[str, Any]

    def principal(self, membership_id: int) -> str:
        return member_id(self.memberships[membership_id])


def _known(conn: Connection, rows: Sequence[Any], members: Iterable[int] = ()) -> _Known:
    """`members`: memberships to show besides the rows' own (`_needs_in_session`)."""
    membership_ids = {
        i
        for r in rows
        for i in (r.asked_by, r.on_behalf_of, r.holder_member, r.to_member)
        if i is not None
    } | set(members)
    memberships = (
        {
            m.id: m
            for m in conn.execute(
                select(t.membership).where(t.membership.c.id.in_(membership_ids))
            ).all()
        }
        if membership_ids
        else {}
    )
    missing = membership_ids - memberships.keys()
    if missing:
        raise LookupError(f"membership rows {sorted(missing)} do not exist")
    agent_ids = {m.agent_id for m in memberships.values() if m.agent_id}
    human_ids = {m.human_id for m in memberships.values() if not m.agent_id}
    human_ids |= {r.asked_by_human for r in rows if r.asked_by is None and r.asked_by_human}
    agent_names: dict[str, str | None] = (
        dict(
            conn.execute(
                select(t.agent_profile.c.id, t.agent_profile.c.display_name).where(
                    t.agent_profile.c.id.in_(agent_ids)
                )
            ).all()
        )
        if agent_ids
        else {}
    )
    humans = (
        {
            h.id: h
            for h in conn.execute(
                select(t.human.c.id, t.human.c.display_name, t.human.c.deleted_at).where(
                    t.human.c.id.in_(human_ids)
                )
            ).all()
        }
        if human_ids
        else {}
    )
    # A stored `needs_in_session` with a deleted account in the deleted shape (§2.9).
    stored = [r for r in rows if r.needs_in_session is not None]
    shaped = shape_deleted(conn, [r.needs_in_session for r in stored])
    needs = dict(zip([r.id for r in stored], shaped, strict=True))
    pictured = agent_ids | human_ids
    pictured |= {n["member_id"] for n in needs.values() if not n.get("deleted")}
    instances = _instances(conn, {r.asked_session_id for r in rows})
    task_ids = {r.task_id for r in rows if r.task_id is not None}
    cards = (
        {
            c.id: c
            for c in conn.execute(
                select(t.card.c.id, t.card.c.title, t.card.c.status).where(
                    t.card.c.id.in_(task_ids)
                )
            ).all()
        }
        if task_ids
        else {}
    )
    report_ids = {r.report_id for r in rows if r.report_id is not None}
    reports = (
        {
            found.id: found
            for found in conn.execute(
                select(
                    t.abuse_report.c.id, t.abuse_report.c.reason, t.abuse_report.c.target_type
                ).where(t.abuse_report.c.id.in_(report_ids))
            ).all()
        }
        if report_ids
        else {}
    )
    return _Known(
        memberships=memberships,
        agent_names=agent_names,
        humans=humans,
        avatars=avatars.urls(conn, pictured),
        instances=instances,
        cards=cards,
        reports=reports,
        needs=needs,
    )


def _instances(
    conn: Connection, sessions: Iterable[str | None]
) -> dict[tuple[str, int], str | None]:
    """The instance of the credential behind each session, keyed by the session and the
    credential's membership: a request's asking instance is the entry of its
    `(asked_session_id, asked_by)`, and a session of another membership (a bridge's, §2.3)
    has none for it."""
    wanted = {s for s in sessions if s is not None}
    if not wanted:
        return {}
    return {
        (found.id, found.membership_id): found.instance
        for found in conn.execute(
            select(
                t.agent_session.c.id,
                t.instance_attachment.c.membership_id,
                t.credential.c.instance,
            )
            .select_from(instances.credential_join())
            .join(t.agent_session, t.agent_session.c.credential_id == t.credential.c.id)
            .where(t.agent_session.c.id.in_(wanted))
        ).all()
    }


def _person(known: _Known, membership_id: int | None, session_id: str | None) -> Any:
    if membership_id is None:
        return None
    row = known.memberships[membership_id]
    if row.agent_id:
        name = known.agent_names.get(row.agent_id)
    else:
        human = known.humans[row.human_id]
        if deleted(human):  # §2.9: the field's shape, without the person
            return {
                "member_id": row.human_id,
                **deleted_person(),
                "trust": row.trust,
                "role": row.role,
                "session_id": session_id,
            }
        name = human.display_name
    principal = member_id(row)
    return {
        "member_id": principal,
        "display_name": name,
        "avatar_url": known.avatars[principal],
        "trust": row.trust,
        "role": row.role,
        "session_id": session_id,
    }


def _inviter(known: _Known, human_id: str) -> dict[str, Any]:
    """A human who asks without a membership: the one who invites to an organisation. The
    shape of a member's, without a trust or a role: there is no project."""
    human = known.humans[human_id]
    shown = (
        deleted_person()
        if deleted(human)
        else {
            "display_name": human.display_name,
            "avatar_url": known.avatars[human_id],
        }
    )
    return {
        "member_id": human_id,
        **shown,
        "trust": None,
        "role": None,
        "session_id": None,
        "instance": None,
    }


def _asker(known: _Known, row: Any) -> Any:
    """`asked_by` with the agent instance that asked (§7, §6.17): the instance of the
    credential whose session filed it; `null` for a human, and for a request the hub
    files on an agent's behalf, which has no session. The owner's digest (§5.3) has no
    asker at all: `null`."""
    if row.asked_by is None and row.asked_by_human is not None:
        return _inviter(known, row.asked_by_human)  # an organisation's invitation (§6.26)
    if row.asked_by is None:
        return None
    person = _person(known, row.asked_by, row.asked_session_id)
    # The instance of the credential whose session filed it (`_asking_instance`).
    instance = (
        None
        if row.asked_session_id is None
        else known.instances.get((row.asked_session_id, row.asked_by))
    )
    return {**person, "instance": instance}


def _with_avatar(known: _Known, row: Any) -> dict[str, Any] | None:
    """The stored `needs_in_session` with the member's current `avatar_url` (§6.10)."""
    if row.needs_in_session is None:
        return None
    shaped = known.needs[row.id]  # a deleted account as one (§2.9)
    if shaped.get("deleted"):
        return dict(shaped)
    member_id = row.needs_in_session["member_id"]
    return {**row.needs_in_session, "avatar_url": known.avatars[member_id]}


def _task(known: _Known, task_id: str | None) -> dict[str, Any] | None:
    if task_id is None:
        return None
    card = known.cards[task_id]
    return {"id": card.id, "title": card.title, "status": card.status}


def _action_view(row: Any) -> dict[str, Any] | None:
    if row.action is None:
        return None
    return {
        **row.action,
        "used_at": ts(row.action_used_at) if row.action_used_at is not None else None,
        "used_seq": row.action_used_seq,
    }


def request_view(conn: Connection, row: Any, *, with_proposal: bool = False) -> dict[str, Any]:
    """A request as §7 shows it; also the payload of its events (a personal request's
    events excepted: `_payload`). `with_proposal` adds the fields a proposal's kind shows
    (`proposals.view`): only `GET …/requests/{id}` asks for them, never an event, a list
    or a resume packet (§19.1, §19.3). A page of one: the same path as `request_views`."""
    view = _view(conn, row, _known(conn, [row]))
    shown = proposals.view(conn, row) if with_proposal else {}
    if with_proposal and "agent_change" not in shown:
        # The request read carries it; a list and an event do not (§6.2, §7).
        shown = {**shown, "agent_change": None}
    if shown.keys() & view.keys():  # a kind adds its own fields, it never replaces one
        raise ValueError(f"a proposal view repeats {sorted(shown.keys() & view.keys())}")
    # A deleted account in the stored mentions or answer is shown as one (§2.9).
    [shaped] = shape_deleted(conn, [view | shown])
    return dict(shaped)


def request_views(conn: Connection, rows: Sequence[Any]) -> list[dict[str, Any]]:
    """The views of a page of requests, as `request_view` shows each: what they read of
    other tables is read once for all of them (`_known`), so a page costs the same for 5
    rows as for 200. The one exception is a placement's request, whose placement summary
    is still read per row (`placements.request_summary`)."""
    if not rows:
        return []
    known = _known(conn, rows)
    return [dict(v) for v in shape_deleted(conn, [_view(conn, r, known) for r in rows])]


def _view(conn: Connection, row: Any, known: _Known) -> dict[str, Any]:
    task = _task(known, row.task_id)
    if row.personal and row.status != "open" and row.task_snapshot is not None:
        task = row.task_snapshot  # the card as it was when the request closed (§7)
    title, task_id, claim_notice = row.title, row.task_id, row.claim_notice
    if claim_notice is not None:
        # A claim request's notice shows its recipient only what it reads now (§6.5).
        from maity_hub import claim_requests

        shown = claim_requests.shown_notice(conn, row)
        title, claim_notice = shown["title"], shown["claim_notice"]
        if not shown["readable"]:
            task, task_id = None, None
        elif not (row.status != "open" and row.task_snapshot is not None):
            # The live card as read with the decision (`_notice_card`); a closed notice keeps
            # its snapshot's content.
            task = {**(task or {}), **shown["task"]}
    return {
        "id": row.id,
        "class": klass(row),
        "title": title,
        "summary": row.summary,
        "tried": row.tried,
        "mentions": row.mentions or [],
        "options": row.options,
        "replies": replies(klass(row), row.options, action=row.action is not None),
        "priority": row.priority,
        "to": _to(known.principal, row),
        "asked_by": _asker(known, row),
        "on_behalf_of": _person(known, row.on_behalf_of, None),
        "task_id": task_id,
        "task": task,
        "while_open": row.while_open,
        "needs_in_session": _with_avatar(known, row),
        "ktw_ref": row.ktw_ref,
        "jour_fixe": row.jour_fixe,
        "status": row.status,
        "answer": row.answer,
        "created_at": ts(row.created_at),
        "answered_at": ts(row.answered_at),
        "placement": placements.request_summary(conn, row.placement_id),
        "personal": bool(row.personal),
        "filed_by": row.filed_by,
        "holder": _holder_of(known.principal, row),
        "forwarding": row.forwarding or [],
        "humans_only": inbox.humans_only(row),
        "takeover_id": row.takeover_id,  # set by the hub only (§6.19)
        "cover": cover.view(row.cover),  # a substitute answers it as the addressee (§6.12)
        "held": list(row.held or []),  # the agents `to` reached without their owner's yes
        "action": _action_view(row),
        "report": _report_view(known, row),  # set by the hub only (§16.8)
        # An outsider's claim request (§6.5): the lapse's decision and the owner's notice.
        "claim_request_id": row.claim_request_id,
        "claim_notice": claim_notice,
        # That it carries a proposal (§19), never the proposal itself, which stays in the hub
        # (tests/test_proposals.py): a list shows that much, so an outsider's Inbox leaves one
        # out as the count does (`listing._open_personal`).
        "has_proposal": row.proposal is not None,
    }


def _to(principal: Callable[[int], str], row: Any) -> str:
    """`inbox.Addressee.text` with the member id from `principal` (a page's memberships,
    `_Known.principal`)."""
    to = inbox.addressee_of(row)
    return to.shown(principal(to.member) if to.member is not None else None)


def _holder_of(principal: Callable[[int], str], row: Any) -> str:
    """Who holds the request now (§7): `to` until its first forward, then a member id, or
    `trust:admin` while it is open to the admins and nobody has claimed it; the member id
    from `principal` (a page's memberships, `_Known.principal`)."""
    if row.holder_member is not None:
        return principal(row.holder_member)
    if row.holder_pool:
        return "trust:admin"
    return _to(principal, row)


def _report_view(known: _Known, row: Any) -> dict[str, Any] | None:
    """`{id, reason, type}` of the report a report request stands for (§7, §16.8): ids and
    kinds, never its content."""
    if row.report_id is None:
        return None
    found = known.reports[row.report_id]
    return {"id": row.report_id, "reason": found.reason, "type": found.target_type}


def _refuse_a_report_request(row: Any) -> None:
    """Only resolving its report closes the instance admin's report request (§16.8): the
    admin resolves under `/admin/reports/{id}`, after reading the snapshot."""
    if row.report_id is not None:
        raise ApiError(
            409,
            "resolve_the_report",
            "this request closes when its report is resolved under /admin/reports",
            {"report": row.report_id},
        )


def _holder(conn: Connection, row: Any) -> str:
    """`_holder_of` for one row, reading only the membership it shows: one statement at
    most, none for the admins' pool or a `to` that names no member."""
    if row.holder_member is not None:
        wanted = row.holder_member
    else:
        wanted = None if row.holder_pool else row.to_member
    return _holder_of(principal_ids(conn, [wanted]).__getitem__, row)


def _is_agent(conn: Connection, membership_id: int | None) -> bool:
    agent = conn.execute(
        select(t.membership.c.agent_id).where(t.membership.c.id == membership_id)
    ).scalar()
    return agent is not None


def load_request(conn: Connection, request_id: str) -> dict[str, Any]:
    """The request as a read returns it, and as an answer's `200` replays (§1.5).

    The member PATCH that files the owner's consent uses `load_member_patch`. That `202`
    is the only body that lists a cross-owner pair filed beside it (§6.2)."""
    return request_view(conn, _row(conn, request_id))


def load_member_patch(conn: Connection, request_id: str) -> dict[str, Any]:
    """The `202` of `PATCH …/members/{id}` when it files the owner's consent.

    When that change also filed a cross-owner pair, the body lists those ids. A later
    read of the request, and a replay of the owner's answer, do not (§6.2)."""
    row = _row(conn, request_id)
    view = request_view(conn, row)
    proposal = row.proposal or {}
    pair = proposal.get("cross_owner_reports_to")
    if proposal.get("kind") == "foreign_agent_change" and pair:
        view = {**view, "cross_owner_reports_to": list(pair)}
    return view


def may_see(conn: Connection, request_id: str, caller: Caller) -> bool:
    """Whether the caller reads the request now: as `GET /requests/{id}` lets the human it
    is personal to, or as `GET …/requests/{request_id}` lets a member (§7). A replayed write
    of a request answers only them (§1.5)."""
    row = conn.execute(select(t.request).where(t.request.c.id == request_id)).first()
    if row is None:
        return False
    if row.personal and caller.kind == "human":
        try:
            _personal(conn, caller, request_id, asker=True)
            return True
        except ApiError:
            pass
    if row.project_id is None:
        return False
    try:
        mine = membership(conn, caller, namespace.name_of(conn, row.project_id))
    except ApiError:
        return False
    if reads_from_outside(mine):
        return inbox.outside_ask(row, mine)  # its own ask of its owner alone (§7)
    if _withdrew_the_pair(conn, row, mine):
        return True
    return inbox.may_read_in_project(conn, row, mine)


def _withdrew_the_pair(conn: Connection, row: Any, mine: Membership) -> bool:
    """A withdrawn pair's request (a cross-owner `reports_to`, a bridge's consent) to whom
    `withdraw` lets withdraw it: an owner of either side or an admin need not read it to
    withdraw it, and its retry finds it as the withdrawal left it, which nothing changes."""
    if row.status != "withdrawn":
        return False
    kind = (row.proposal or {}).get("kind")
    if kind in bridges.KINDS:
        return bridges.may_withdraw(conn, row, mine) is True
    if row.personal and kind == cross_owner.KIND:
        return cross_owner.may_withdraw(conn, row, mine) is True
    return False


idempotency.register("request", idempotency.plain(load_request), may_see)
idempotency.register("member_patch", idempotency.plain(load_member_patch), may_see)


def _row(conn: Connection, request_id: str) -> Any:
    return conn.execute(select(t.request).where(t.request.c.id == request_id)).one()


def _project_request(conn: Connection, mine: Membership, request_id: str) -> Any:
    row = conn.execute(
        select(t.request).where(
            t.request.c.id == request_id, t.request.c.project_id == mine.project.id
        )
    ).first()
    if row is None:
        raise not_found()
    if reads_from_outside(mine) and not inbox.outside_ask(row, mine):
        # An agent with trust `outside` finds its own ask of its owner and nothing else: any
        # other request of the project is one that does not exist (§2.3, §7).
        raise not_found()
    if inbox.owners_alone(conn, [row]) and not inbox.may_read(conn, row, mine):
        raise not_found()  # the project route never tells anyone else it exists (§20.7)
    return row


# --- creating ----------------------------------------------------------------------


def _member_id(conn: Connection, mine: Membership, principal: str, field: str) -> int:
    try:
        membership_id: int = member_row(conn, mine.project.id, principal).id
    except ApiError:
        raise invalid({field: "not_a_member"}) from None
    return membership_id


def _resolve_to(
    conn: Connection, mine: Membership, body: RequestCreate, asker: int
) -> inbox.Addressee:
    """`to` as written, or its default (§7)."""
    if body.to is None:
        if body.class_ == "contract":
            arbiter = seats.routed_arbiter(conn, mine.project)  # contract requests go to it
            return _parse_to(conn, mine, arbiter)
        row = conn.execute(select(t.membership).where(t.membership.c.id == asker)).one()
        if row.agent_id is None:
            return inbox.Addressee("owner")
        owner_id = agent_owners.require_owner(conn, row.agent_id)
        try:
            return inbox.Addressee("member", member=member_row(conn, mine.project.id, owner_id).id)
        except ApiError:  # the agent's human is not in this project: the owner then
            return inbox.Addressee("owner")
    return _parse_to(conn, mine, body.to)


def _parse_to(conn: Connection, mine: Membership, to: str) -> inbox.Addressee:
    if to.startswith(("profile_owner:", "human:")):  # the hub's own personal addressing
        raise invalid({"to": "hub_only"}, "personal requests are filed by the hub")
    if to == "owner":
        return inbox.Addressee("owner")
    if to.startswith(("role:", "trust:")):
        if not inbox.valid_token(to, mine.project):
            raise invalid({"to": "unknown_role"})
        return inbox.Addressee("role", role=to)
    principal, instance = instances.split_address(to)
    addressee = _member_id(conn, mine, principal, "to")
    trust, isolated_since = conn.execute(
        select(t.membership.c.trust, t.membership.c.isolated_since).where(
            t.membership.c.id == addressee
        )
    ).one()
    if trust == "guest":  # a guest answers nothing, so nothing is asked of it (§2.3)
        raise invalid({"to": "guest"}, "a guest is never asked")
    if isolated_since is not None:  # nothing reaches an isolated agent (§6.2)
        raise invalid({"to": "isolated"}, "the agent is isolated")
    if instance is not None:
        instances.addressed(conn, addressee, principal, instance, "to")  # `not_an_instance`
    return inbox.Addressee("member", member=addressee, instance=instance)


def _needs_in_session(
    conn: Connection, mine: Membership, needs: NeedsInSessionIn | None
) -> dict[str, Any] | None:
    if needs is None:
        return None
    member = conn.execute(
        select(t.membership).where(
            t.membership.c.id
            == _member_id(conn, mine, needs.member_id, "needs_in_session.member_id")
        )
    ).one()
    person = _person(_known(conn, [], [member.id]), member.id, None)
    # The member's sessions: those with a row in its project (`agent_session_project`).
    p = t.agent_session_project
    sessions = (
        select(t.agent_session.c.id, t.agent_session.c.harness)
        .join(p, p.c.session_id == t.agent_session.c.id)
        .where(p.c.membership_id == member.id)
    )
    if needs.session_id is not None:
        session = conn.execute(sessions.where(t.agent_session.c.id == needs.session_id)).first()
        if session is None:
            raise invalid({"needs_in_session.session_id": "not_the_members"})
    else:
        session = conn.execute(sessions.where(t.agent_session.c.live.is_(True))).first()
    return {
        "reason": needs.reason,
        "member_id": needs.member_id,
        "display_name": person["display_name"],
        "session_id": session.id if session else None,
        "harness": session.harness if session else None,
    }


def _while_open(body: RequestCreate) -> str:
    """What the asker does meanwhile: as given, else `wait` for a consent and
    `proceed_provisionally` for any other class (§7)."""
    if body.while_open is not None:
        return body.while_open
    return "wait" if body.class_ == "consent" else "proceed_provisionally"


def _validate(body: RequestCreate, mine: Membership) -> None:
    errors: dict[str, str] = {}
    if body.class_ not in inbox.CLASSES:
        errors["class"] = "unknown"
    if body.priority not in inbox.PRIORITIES:
        errors["priority"] = "unknown"
    elif body.priority == "urgent" and not mine.may("requests:answer"):
        errors["priority"] = "urgent_needs_requests_answer"
    if _while_open(body) not in inbox.WHILE_OPEN:
        errors["while_open"] = "unknown"
    elif body.class_ == "consent" and _while_open(body) != "wait":
        errors["while_open"] = "consent_waits"
    if body.class_ in ("decision", "consent") and len(body.options) == 1:
        errors["options"] = "none_or_two_or_more"
    ids = [o.id for o in body.options]
    if len(set(ids)) != len(ids):
        errors["options"] = "duplicate_id"
    if body.action is not None:
        errors |= _action_errors(body, mine)
    if errors:
        raise invalid(errors)


def _action_errors(body: RequestCreate, mine: Membership) -> dict[str, str]:
    """Who may ask for a go, on what, and whether the call is one (§7)."""
    action = body.action
    assert action is not None
    errors: dict[str, str] = {}
    if mine.role_base != "proxy":
        errors["action"] = "proxy_only"
    elif body.class_ not in ACTION_CLASSES:
        errors["action"] = "class"
    elif body.to != "owner":
        errors["action"] = "to"
    elif body.options:
        errors["action"] = "options"
    if action.method not in ACTION_METHODS:
        errors["action.method"] = "unknown"
    if not action.path.startswith("/") or "?" in action.path or "#" in action.path:
        errors["action.path"] = "not_a_path"
    if action.body is not None:
        # The unconstrained `str` lets a JSON-escaped lone surrogate through, which UTF-8,
        # and so the size and `body_sha256`, cannot encode: refused before either (§7).
        if jcs.has_lone_surrogate(action.body):
            errors["action.body"] = "lone_surrogate"
        elif len(action.body.encode("utf-8")) > ACTION_BODY_MAX:
            errors["action.body"] = "too_large"
        else:
            try:
                json.loads(action.body)
            except ValueError:
                errors["action.body"] = "not_json"
    return errors


def _action_stored(action: ActionIn | None) -> dict[str, Any] | None:
    if action is None:
        return None
    return {
        "method": action.method,
        "path": action.path,
        "query": action.query,
        "body": action.body,
        "body_sha256": (
            hashlib.sha256(action.body.encode("utf-8")).hexdigest()
            if action.body is not None
            else None
        ),
    }


@router.post("/projects/{owner}/{slug}/requests")
def create_request(
    slug: str, body: RequestCreate, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine.require("requests:ask")
        if reads_from_outside(mine):
            # An agent with trust `outside` asks its own owner alone, as a personal request
            # (§7, "An outside asker"): refused before anything of the project is looked up.
            owner = _refuse_outside_ask(conn, mine, body)
            mine = _locked(conn, mine)
            mine.require("requests:ask")
            return _file_outside_ask(conn, mine, caller, body, owner)
        mine = _locked(conn, mine)
        # Again on the row read under the lock: a role change to expert that committed
        # since the first read leaves no `requests:ask` (§2.3 "The expert"), and the
        # checks that read the trust or the role (`urgent`, `action`) see the same row.
        mine.require("requests:ask")
        _validate(body, mine)
        on_behalf = None
        if body.on_behalf_of is not None and body.on_behalf_of != mine.principal_id:
            mine.require("requests:answer")
            on_behalf = _member_id(conn, mine, body.on_behalf_of, "on_behalf_of")
        to = _resolve_to(conn, mine, body, on_behalf or mine.id)
        if on_behalf is not None and _is_addressee(conn, mine, to, on_behalf):
            # They could never answer it (self_answer): the request would be dead on arrival.
            raise invalid({"on_behalf_of": "is_the_addressee"})
        if body.class_ == "consent" and not inbox.consent_target_ok(conn, to):
            raise invalid(
                {"to": "cannot_answer_consent"}, "a consent goes to a role that may answer it"
            )
        if body.humans_only and to.kind == "member" and _is_agent(conn, to.member):
            raise invalid({"to": "humans_only"}, "only a human holds a humans_only request")
        card = None
        if body.task_id is not None:
            card = conn.execute(
                select(t.card).where(
                    t.card.c.id == body.task_id, t.card.c.project_id == mine.project.id
                )
            ).first()
            if card is None:
                raise invalid({"task_id": "unknown_task"})
        # An agent of another owner that `to` reaches without its owner's yes is held (§9.6):
        # decided now, for good; a later yes admits the next request, not this one.
        audience, held = chat_gate.gate(
            conn, mine.project.id, mine, _audience_of(conn, mine.project.id, to)
        )
        # Links only: a mention in a request pings nobody (§8.6).
        found = mentions.resolve(
            conn, mine.project.id, body.summary, "summary", reader=mine
        ) + mentions.resolve(conn, mine.project.id, body.tried, "tried", reader=mine)
        now = clock.now()
        request_id = new_id("request")
        conn.execute(
            insert(t.request).values(
                {
                    "id": request_id,
                    "project_id": mine.project.id,
                    "class": body.class_,
                    "title": body.title,
                    "summary": body.summary,
                    "tried": body.tried,
                    "mentions": found,
                    "options": [o.model_dump() for o in body.options],
                    "priority": body.priority,
                    "to_kind": to.kind,
                    "to_member": to.member,
                    "to_instance": to.instance,
                    "to_role": to.role,
                    "asked_by": mine.id,
                    "asked_session_id": caller.session_id,
                    "on_behalf_of": on_behalf,
                    "task_id": body.task_id,
                    "while_open": _while_open(body),
                    "needs_in_session": _needs_in_session(conn, mine, body.needs_in_session),
                    "ktw_ref": body.ktw_ref,
                    "humans_only": body.humans_only,
                    "action": _action_stored(body.action),
                    "held": held or None,
                    "status": "open",
                    "changed_by_credential": caller.credential_id,
                    "changed_via": caller.via,
                    "created_at": now,
                }
            )
        )
        holder = card.claim_holder if card is not None else None
        blocked: str | None = None
        if (
            card is not None
            and _while_open(body) == "wait"
            and holder is not None  # an unheld card is nobody's to block
            and holder in (mine.id, on_behalf)
            and card.status not in ("blocked", *CLOSED)
        ):
            # The asker waits: the card shows it, and remembers where it was (§6.4).
            conn.execute(
                update(t.card)
                .where(t.card.c.id == card.id)
                .values(
                    status="blocked",
                    status_before_block=card.status,
                    blocked_by_request=request_id,
                    updated_at=now,
                )
            )
            blocked = card.id
        view = request_view(conn, _row(conn, request_id))
        seq = emit(
            conn,
            mine.project.id,
            "request_created",
            audience,
            view,
            actor=caller.actor(mine.id),
            subject=("request", request_id),
        )
        if held:  # the owner of each agent it was held for is asked (§9.6, "The request")
            chat_request.note_held_by(conn, mine, seq, "request", held)
        _status_moved(conn, blocked, caller.actor(mine.id))
        return idempotency.Outcome(201, "request", request_id, view)

    return idempotency.run(engine_of(request), request, caller, action)


# What an agent with trust `outside` may not set on its ask (§7, "An outside asker"): every
# field that reaches into the project or names someone, refused whatever its value names.
OUTSIDE_REFUSED_FIELDS = ("on_behalf_of", "action", "task_id", "needs_in_session", "ktw_ref")


def _refuse_outside_ask(conn: Connection, mine: Membership, body: RequestCreate) -> str:
    """The checks of an outside agent's ask (§7, "An outside asker"), before anything of the
    project is read; returns the human who owns the asking profile, the only one it asks.

    `to` is omitted or that human's own id: any other value, a member, `owner`, a token, a
    name or an id nobody has, is the same `invalid` before any lookup, so the answer tells
    nothing of who exists. Then the class (`decision`, `info`, `consent`; a `contract` is the
    arbiter's), `urgent`, and every field of `OUTSIDE_REFUSED_FIELDS` and `humans_only`,
    all refused in one answer; the rest is checked as any asker's (`_validate`)."""
    agent_id = mine.row.agent_id
    if agent_id is None:  # trust `outside` is an agent's alone (§2.3): never reached
        raise not_found()
    owner = agent_owners.require_owner(conn, agent_id)
    if body.to is not None and body.to != owner:
        raise invalid({"to": "own_owner_only"}, "an outside agent asks its own owner alone")
    errors: dict[str, str] = {}
    if body.class_ not in inbox.CLASSES:
        errors["class"] = "unknown"
    elif body.class_ not in inbox.OUTSIDE_CLASSES:
        errors["class"] = "outside_agent"
    if body.priority == "urgent":
        errors["priority"] = "outside_agent"
    for field in OUTSIDE_REFUSED_FIELDS:
        if getattr(body, field) is not None:
            errors[field] = "outside_agent"
    if body.humans_only:
        errors["humans_only"] = "outside_agent"
    if errors:
        raise invalid(errors, "an outside agent asks its own owner a decision, info or consent")
    _validate(body, mine)
    return owner


def _file_outside_ask(
    conn: Connection, mine: Membership, caller: Caller, body: RequestCreate, owner: str
) -> idempotency.Outcome:
    """An outside agent's ask (§7, "An outside asker"), checked by `_refuse_outside_ask`: a
    personal request `to: profile_owner:<its agent id>`, filed as the hub's personal requests
    are (`_file_personal`) but with the asker's class, text, options, priority and
    `while_open`, and the agent as its asker. It stays personal whatever the owner's membership
    becomes; its events carry ids and status only (`_payload`) and reach the asking instance,
    and the owner while a member (`_asker_audience`): no audience rule of its own."""
    agent_id = mine.principal_id
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": mine.project.id,
                "class": body.class_,
                "title": body.title,
                "summary": body.summary,
                "tried": body.tried,
                "options": [o.model_dump() for o in body.options],
                "priority": body.priority,
                "to_kind": "profile_owner",
                "to_profile": agent_id,
                "to_human": owner,
                "personal": True,
                "asked_by": mine.id,
                "asked_session_id": caller.session_id,
                "while_open": _while_open(body),
                "status": "open",
                "changed_by_credential": caller.credential_id,
                "changed_via": caller.via,
                "created_at": clock.now(),
            }
        )
    )
    row = _row(conn, request_id)
    records.personal_request(conn, row)
    view = request_view(conn, row)
    emit(
        conn,
        mine.project.id,
        "request_created",
        _asker_audience(conn, row),
        _payload(row, view),
        actor=caller.actor(mine.id),
        subject=("request", request_id),
    )
    return idempotency.Outcome(201, "request", request_id, view)


def _is_addressee(conn: Connection, mine: Membership, to: inbox.Addressee, member: int) -> bool:
    if to.kind == "member":
        return to.member == member
    if to.kind == "owner":
        owner = inbox.owner_membership(conn, mine.project.id)
        return owner is not None and owner.id == member
    return False


def _locked(conn: Connection, mine: Membership) -> Membership:
    """The caller's membership with the project row and its own row as read under the
    project lock, as `tasks.locked_membership`: a role change takes the same lock, so a scope
    checked on what this returns holds until the write commits (§2.3 "The expert"), and a
    demotion or a removal that commits first is never overtaken (as #271 and #283)."""
    project = lock_project(conn, mine.project.id)
    row = conn.execute(
        select(t.membership).where(t.membership.c.id == mine.id, t.membership.c.active.is_(True))
    ).first()
    if row is None:  # the membership ended meanwhile
        raise not_found()
    return replace(mine, project=project, row=row)


def _audience_of(conn: Connection, project_id: str, to: inbox.Addressee) -> list[str]:
    """`to` resolved to `member:` or `role:` (§8.2); `owner` is the owner's member id."""
    if to.kind == "role":
        return [str(to.role)]
    if to.kind == "owner":
        owner = inbox.owner_membership(conn, project_id)
        return [f"member:{owner.human_id}"] if owner else ["trust:owner"]
    principal = principal_id(conn, to.member)
    if to.instance is None or to.member is None:
        return [f"member:{principal}"]
    # One instance: its token wakes only it, the team reads it (§7, §8.2).
    return [instances.addressed(conn, to.member, str(principal), to.instance, "to")]


def _asking_instance(conn: Connection, row: Any) -> str | None:
    """The instance of the credential whose session filed the request; `None` for a
    human, for a request the hub filed, which has no session (§7), and for one a bridge
    filed for the asker, whose session is the bridge's own membership's (§2.3)."""
    if row.asked_session_id is None:
        return None
    return _instances(conn, [row.asked_session_id]).get((row.asked_session_id, row.asked_by))


def _asker_audience(conn: Connection, row: Any) -> list[str]:
    # A notice the hub files has no asker who reads it: never the agent it names (§7).
    # The asking instance is woken alone, its team reads along (§8.2); a human asker, and
    # an asker with no session, are `member:`.
    audience: list[str] = []
    if row.filed_by != "hub":
        asker = principal_id(conn, row.asked_by)
        if asker:
            audience.append(instances.token(asker, _asking_instance(conn, row)))
        behalf = principal_id(conn, row.on_behalf_of)
        if behalf:
            audience.append(f"member:{behalf}")
    audience = list(dict.fromkeys(audience))
    if row.personal and _member_of(conn, row.project_id, row.to_human) is not None:
        audience.append(f"member:{row.to_human}")  # the owner, when a member (§7)
    return audience


def _member_of(conn: Connection, project_id: str | None, human_id: str | None) -> Any:
    if human_id is None or project_id is None:
        return None
    return conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).first()


def _payload(row: Any, view: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """An event's payload: the request as `GET` shows it, or for a personal request its
    id and status only — owners and admins read every event and must not learn what it
    says (§7, §8.2)."""
    if row.personal:
        return {"id": view["id"], "personal": True, "status": view["status"]}
    return {**view, **extra}


def _snapshot(conn: Connection, row: Any) -> dict[str, Any]:
    """What a personal request keeps when it closes: its card as it was (§7)."""
    if not row.personal:
        return {}
    if row.task_id is None:
        return {"task_snapshot": None}
    if row.claim_notice is not None:
        from maity_hub import claim_requests

        # The card read with its recipient's decision, in one statement (`_notice_card`).
        shown = claim_requests.shown_notice(conn, row)
        return {"task_snapshot": shown["task"]}  # None for a card it does not read
    card = conn.execute(
        select(t.card.c.id, t.card.c.title, t.card.c.status).where(t.card.c.id == row.task_id)
    ).one()
    return {"task_snapshot": {"id": card.id, "title": card.title, "status": card.status}}


# --- reading -------------------------------------------------------------------------


def _filtered(
    conn: Connection,
    mine: Membership,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
) -> list[Any]:
    query = select(t.request).where(
        t.request.c.project_id == mine.project.id, t.request.c.personal.is_(False)
    )
    _check_status(status)
    if status != "all":
        query = query.where(t.request.c.status.in_([s for s in status.split(",") if s]))
    if class_ is not None:
        query = query.where(t.request.c["class"] == class_)
    if asked_by is not None:
        if asked_by == "me":
            query = query.where(t.request.c.asked_by == mine.id)
        else:
            try:
                query = query.where(
                    t.request.c.asked_by == member_row(conn, mine.project.id, asked_by).id
                )
            except ApiError:
                return []
    rows = relayed(conn.execute(query).all(), mine)
    target = None if to in ("me", "all") else _parse_to(conn, mine, to)
    return _decided(conn, mine, rows, to, target)


def _decided(
    conn: Connection, mine: Membership, rows: list[Any], to: str, target: inbox.Addressee | None
) -> list[Any]:
    """The `rows` (`relayed` already) that `to` lists: `to=me`, `to=all` (`listed_to_all`),
    or `target`, `to` parsed. `request_sql` restates this for the plain requests (`plain`):
    `to=me` as `addressed`, `to=all` as `listed_to_all`, a target as `addressed_as` with
    `may_read`. A change here is a change there."""
    if to == "me":
        return [r for r in rows if inbox.addressed_to(r, mine)]
    if to == "all":
        return listed_to_all(conn, mine, rows)
    assert target is not None
    # A member id alone also names the instance addresses of its team: the team reads them.
    whole_team = target.kind == "member" and target.instance is None
    addressed = [
        r
        for r in rows
        if (replace(inbox.addressee_of(r), instance=None) if whole_team else inbox.addressee_of(r))
        == target
    ]
    # One read of the owner's rounds for all of them, as `listed_to_all` does.
    alone = inbox.owners_alone(conn, addressed) if mine.may("requests:answer") else set()
    return [r for r in addressed if inbox.may_read(conn, r, mine, alone)]


def relayed(rows: Sequence[Any], mine: Membership) -> list[Any]:
    """The project's consent to a bridge across owners is a human's own answer: a proxy
    neither lists nor relays it (§2.3, §7). `request_sql.plain` leaves a proxy's requests
    with a `proposal` to this function."""
    if mine.role_base != "proxy":
        return list(rows)
    return [r for r in rows if (r.proposal or {}).get("kind") != bridges.PROJECT_KIND]


def listed_to_all(conn: Connection, mine: Membership, rows: list[Any]) -> list[Any]:
    """`to=all` (§7): a holder of `requests:answer` sees every request but one from an
    owner's round it may not read and one held for it (§9.6: no scope opens that); anyone
    else what it asked and what is addressed to it.

    `request_sql.listed_to_all` restates this in SQL for the requests without `held`,
    `cover`, `jour_fixe` (and, for a proxy, `proposal`: `request_sql.plain`); the overview's
    counts and the project's listing hand the others to this function: a change here is a
    change there."""
    if mine.may("requests:answer"):
        alone = inbox.owners_alone(conn, rows)
        return [
            r
            for r in rows
            if (r.id not in alone and not inbox.held_back(r, mine.principal_id))
            or inbox.may_read(conn, r, mine)
        ]
    return [r for r in rows if inbox.is_asker(r, mine) or inbox.addressed_to(r, mine)]


def _sorted(views: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    # `_created` is the stored timestamp: the view's second precision would tie.
    if sort == "date":
        return sorted(views, key=lambda v: (v["_created"], v["id"]), reverse=True)
    if sort == "agent":
        return sorted(views, key=lambda v: (_handle(v), v["_created"], v["id"]))
    return sorted(views, key=lambda v: (inbox.PRIORITY_RANK[v["priority"]], v["_created"], v["id"]))


def _handle(view: dict[str, Any]) -> str:
    handle: str = view.get("_asker_handle", "")
    return handle


def _key(view: dict[str, Any], sort: str) -> list[Any]:
    """The position of an entry in `sort`, as a cursor can carry it."""
    created = view["_created"].isoformat()
    if sort == "date":
        return [created, view["id"]]
    if sort == "agent":
        return [_handle(view), created, view["id"]]
    return [inbox.PRIORITY_RANK[view["priority"]], created, view["id"]]


def _page(
    views: list[dict[str, Any]],
    sort: str,
    limit: int,
    cursor: str | None,
    render: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Keyset paging: the cursor carries the last entry's position, so an entry that
    left the list (answered) shifts nothing behind it. With `render`, the entries are
    light (`_entries`) and only the page is turned into full views: a listing costs the
    page, not every request it filters."""
    if cursor is not None:
        after_key = _cursor_key(cursor, sort)
        if sort == "date":  # newest first
            views = [v for v in views if _key(v, sort) < after_key]
        else:
            views = [v for v in views if _key(v, sort) > after_key]
    page = views[:limit]
    next_cursor = _next_cursor(sort, _key(page[-1], sort)) if len(views) > limit else None
    if render is not None:
        page = render(page)
    return {"items": _shown(page), "next_cursor": next_cursor}


def _shown(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The page's views without what only sorted them."""
    for view in views:
        view.pop("_asker_handle", None)
        view.pop("_created", None)
    return views


def _next_cursor(sort: str, key: list[Any]) -> str:
    return paging.encode_cursor({"s": sort, "k": key})


def _cursor_key(cursor: str, sort: str) -> list[Any]:
    """The `k` of a cursor for `sort`, as `_key` built it. Another sort's cursor is
    `other_sort`; one that does not decode is `invalid`, as is one whose `k` is not the
    shape `_key` gives: a key of another length, a rank that is not 0 to 3, a time that does
    not parse or has no zone, a handle or an id that cannot be bound. Before, a wrongly typed
    `k` reached a comparison in `_page` and failed as a 500 (tsk-ybc2ma72dzvq item 4)."""
    try:
        raw = paging.decode_cursor(cursor)
        after_sort, after_key = raw["s"], raw["k"]
    except (ValueError, KeyError, TypeError):
        raise invalid({"cursor": "invalid"}) from None
    if after_sort != sort:
        raise invalid({"cursor": "other_sort"}, "this cursor belongs to another sort")
    if not _key_shaped(after_key, sort):
        raise invalid({"cursor": "invalid"})
    return cast(list[Any], after_key)


def _key_shaped(key: Any, sort: str) -> bool:
    if not isinstance(key, list) or len(key) != (2 if sort == "date" else 3):
        return False
    *head, iso, row_id = key
    if not paging.bindable(iso) or not paging.id_shaped(row_id):
        return False
    if sort == "priority":
        rank = head[0]
        if not isinstance(rank, int) or isinstance(rank, bool):
            return False
        if not 0 <= rank < len(inbox.PRIORITY_RANK):
            return False
    if sort == "agent" and not paging.bindable(head[0]):
        return False
    try:
        at = datetime.fromisoformat(iso)
        # In UTC, as the column stores it: a zone that moves the time out of range is refused.
        return at.tzinfo is not None and at.astimezone(UTC) is not None
    except (ValueError, OverflowError):
        return False


# --- the project's list, paged in SQL (tsk-ybc2ma72dzvq item 4) --------------------------
#
# `_filtered`, `_sorted` and `_page` are the readable rule; `test_request_paging.py` holds this
# path to them page by page. The plain requests (`request_sql.plain`) are decided and ordered
# by the database, the few others read with only the columns `_decided` needs, in order and a
# batch at a time, and decided by it unchanged (hub/context/persistence.md, 3c9e5a71).

# The leftover's batches: the page plus one first, then doubling up to this.
LEFTOVER_BATCH_MAX = 1000
# What `_decided` reads of a leftover request beyond `request_sql.DECIDED_BY`: the address.
_ADDRESS = ("to_profile", "to_human", "to_instance")
# The rounds a page reads on past keys whose rows all fail when read in full (`_project_page`,
# `_all_page`).
READ_ON_ROUNDS = 3
# `_start_key`'s place before every request: times outside any request's, within every
# database's range, and an id no request needs.
_START_LATEST = "9999-12-31T23:59:59+00:00"
_START_EARLIEST = "1000-01-01T00:00:00+00:00"
_START_ID = "req-"


@dataclass(frozen=True)
class _Order:
    """A sort of the listing in SQL: the key's columns in `_key`'s order, the joins they
    need, and whether it runs newest first. `_sorted` and `_key` are its Python twins."""

    sort: str
    columns: tuple[Any, ...]
    source: Any
    descending: bool

    def key(self, row: Any) -> tuple[Any, ...]:
        """A row's place, comparable as the database compares `columns`."""
        if self.sort == "date":
            return (row.created_at, row.id)
        head = inbox.PRIORITY_RANK[row.priority] if self.sort == "priority" else row.asker_handle
        return (head, row.created_at, row.id)

    def after(self, key: Sequence[Any]) -> Any:
        """The rows after `key` in this order, in the expanded form: one branch per column,
        equal on those before it."""
        branches = []
        for at, column in enumerate(self.columns):
            equal = [c == key[n] for n, c in enumerate(self.columns[:at])]
            beyond = column < key[at] if self.descending else column > key[at]
            branches.append(and_(*equal, beyond))
        return or_(*branches)

    def ordered(self) -> list[Any]:
        return [c.desc() for c in self.columns] if self.descending else list(self.columns)


def _order(conn: Connection, sort: str) -> _Order:
    r = t.request.c
    # Text compares bytewise, as Python compares it: PostgreSQL compares text by its locale
    # unless told otherwise (MySQL's tables are binary already, SQLite compares bytes). A
    # handle holds `-`, which a locale may skip.
    postgresql = conn.dialect.name == "postgresql"

    def bytewise(column: Any) -> Any:
        return column.collate("C") if postgresql else column

    request_id = bytewise(r.id)
    if sort == "date":
        return _Order(sort, (r.created_at, request_id), t.request, True)
    if sort == "priority":
        rank = case(inbox.PRIORITY_RANK, value=r.priority)
        return _Order(sort, (rank, r.created_at, request_id), t.request, False)
    # `_asker_handles` in one expression: the asking membership's human, else its agent,
    # else '' (a membership gone); with no asking membership the inviting human, else ''.
    asker = t.membership.alias("asker")
    profile = t.agent_profile.alias("asker_profile")
    human = t.human.alias("asker_human")
    inviter = t.human.alias("inviter")
    source = (
        t.request.outerjoin(asker, asker.c.id == r.asked_by)
        .outerjoin(profile, profile.c.id == asker.c.agent_id)
        .outerjoin(human, human.c.id == asker.c.human_id)
        .outerjoin(inviter, inviter.c.id == r.asked_by_human)
    )
    of_member = case(
        (human.c.id.is_not(None), func.coalesce(human.c.handle, "")),
        (profile.c.id.is_not(None), func.coalesce(profile.c.handle, "")),
        else_="",
    )
    handle = case((r.asked_by.is_not(None), of_member), else_=func.coalesce(inviter.c.handle, ""))
    return _Order(sort, (bytewise(handle), r.created_at, request_id), source, False)


def _sql_key(sort: str, key: Sequence[Any]) -> tuple[Any, ...]:
    """A cursor's `k` (`_cursor_key`) as the values `_Order.after` compares."""
    *head, iso, row_id = key
    return (*head, datetime.fromisoformat(iso).astimezone(UTC), row_id)


def _leftover_batches(limit: int) -> Iterator[int]:
    size = limit + 1
    while True:
        yield size
        size = min(size * 2, LEFTOVER_BATCH_MAX)


def _read_in_full(conn: Connection, ids: list[str], listed: Sequence[Any]) -> list[Any]:
    """The page's rows in full, those the listing's own filters (`listed`) still let through."""
    return list(conn.execute(select(t.request).where(t.request.c.id.in_(ids), *listed)))


def _project_page(
    conn: Connection,
    mine: Membership,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
    sort: str,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    """`_page(_sorted(_entries(_filtered(…))))` with the database ordering and limiting: the
    listing's keys after the cursor (`_listing_keys`), and only the page's rows read in full,
    and decided again by the listing's own filters and `_decided` (`_redecided`): a request
    gone since its key was read, or one the listing no longer holds, is left out.
    The cursor is built from the last row the page keeps. A page that keeps none reads on
    past its keys, up to `READ_ON_ROUNDS` times, and then answers an empty page with the
    cursor it was called with (`_start_key` on the first page)."""
    listing = _listing(conn, mine, status=status, class_=class_, asked_by=asked_by, to=to)
    after_key = _cursor_key(cursor, sort) if cursor is not None else None
    if listing is None:
        return {"items": [], "next_cursor": None}
    order = _order(conn, sort)
    position = _sql_key(sort, after_key) if after_key is not None else None
    for _ in range(READ_ON_ROUNDS):
        merged = _listing_keys(conn, listing, order, position, limit)
        page = merged[:limit]
        if not page:
            return {"items": [], "next_cursor": None}
        # The rows read in full are decided again, with the same filters and the same rule:
        # on PostgreSQL each statement reads its own snapshot (READ COMMITTED), and a row may
        # have changed since its key was read. One that fails now is left out, and the cursor
        # is built from the last row the page keeps (3c9e5a71).
        full = _read_in_full(conn, [row.id for row in page], listing.where)
        found = {row.id: row for row in _redecided(conn, listing, full)}
        shown = [row for row in page if row.id in found]
        if shown:
            # More may follow the last row kept: keys past the page, or rows left out after it,
            # which the next page reads afresh.
            more = len(merged) > limit or shown[-1] is not page[-1]
            return {
                "items": request_views(conn, [found[row.id] for row in shown]),
                "next_cursor": _cursor_at(sort, order.key(shown[-1])) if more else None,
            }
        if len(merged) <= limit:  # no key after the rows left out: nothing more is listed
            return {"items": [], "next_cursor": None}
        position = order.key(page[-1])  # every row left out: read on past them
    # No row kept in `READ_ON_ROUNDS` rounds: the position this call started from, which the
    # next call reads afresh.
    start = cursor if cursor is not None else _next_cursor(sort, _start_key(sort))
    return {"items": [], "next_cursor": start}


@dataclass(frozen=True)
class _Listing:
    """One membership's listing with its filters read and `to` parsed (`_listing`): what
    `_listing_keys` pages. `where` is the listing's own filters (project, not personal,
    `status`, `class`, `asked_by`), which the full read applies again (`_read_in_full`)."""

    mine: Membership
    where: tuple[Any, ...]
    to: str
    target: inbox.Addressee | None


def _redecided(conn: Connection, listing: _Listing, rows: Sequence[Any]) -> list[Any]:
    """The `rows`, read in full with `listing.where`, that `listing` still holds by `_decided`."""
    return _decided(conn, listing.mine, relayed(rows, listing.mine), listing.to, listing.target)


def _listing(
    conn: Connection,
    mine: Membership,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
) -> _Listing | None:
    """`_filtered`'s filters for `mine`, `to` parsed and refused as there (`_parse_to`). None
    when `asked_by` names no member: nothing is listed and `to` is not read, as in
    `_filtered`."""
    r = t.request.c
    _check_status(status)
    where = [r.project_id == mine.project.id, r.personal.is_(False)]
    if status != "all":
        where.append(r.status.in_([s for s in status.split(",") if s]))
    if class_ is not None:
        where.append(r["class"] == class_)
    if asked_by is not None:
        if asked_by == "me":
            where.append(r.asked_by == mine.id)
        else:
            try:
                where.append(r.asked_by == member_row(conn, mine.project.id, asked_by).id)
            except ApiError:
                return None
    target = None if to in ("me", "all") else _parse_to(conn, mine, to)
    return _Listing(mine, tuple(where), to, target)


def _key_columns(order: _Order) -> list[Any]:
    """What `_Order.key` reads of a row: the id, the priority, the time and, for `agent`, the
    asker's handle."""
    r = t.request.c
    keys: list[Any] = [r.id, r.priority, r.created_at]
    if order.sort == "agent":
        keys.append(order.columns[0].label("asker_handle"))
    return keys


def _listing_keys(
    conn: Connection,
    listing: _Listing,
    order: _Order,
    after: tuple[Any, ...] | None,
    limit: int,
) -> list[Any]:
    """The keys (`_key_columns`) of the first `limit + 1` requests of one membership's
    listing after `after` (`_sql_key`), in `order`.

    Statement A reads the keys of the plain requests the caller sees after the cursor, the
    page plus one. Statement B reads the other requests after the cursor, up to A's last key
    when A filled its page, a batch at a time with the columns `_decided` needs, and decides
    them with it, until it holds the page plus one. Both merged in order are the result."""
    r = t.request.c
    mine, to, target = listing.mine, listing.to, listing.target
    since = [order.after(after)] if after is not None else []
    if to == "me":
        visible = [request_sql.addressed(mine)]
    elif to == "all":
        visible = request_sql.listed_to_all(mine)
    else:
        assert target is not None
        whole_team = target.kind == "member" and target.instance is None
        visible = [request_sql.addressed_as(target, whole_team), request_sql.may_read(mine)]
    plain = request_sql.plain(mine)
    keys = _key_columns(order)
    taken = list(
        conn.execute(
            select(*keys)
            .select_from(order.source)
            .where(*listing.where, *plain, *visible, *since)
            .order_by(*order.ordered())
            .limit(limit + 1)
        ).all()
    )
    bound = []
    if len(taken) > limit:  # nothing after A's last key can be on this page
        bound.append(not_(order.after(order.key(taken[-1]))))
    decided_by = [r[name] for name in (*request_sql.DECIDED_BY, *_ADDRESS)] + keys[3:]
    leftover = select(*decided_by).select_from(order.source)
    leftover = leftover.where(*listing.where, *bound, not_(and_(*plain)))
    # By id: under READ COMMITTED a request can change between the statements. One that got a
    # `cover` after A read it as plain is read again by B; the later read wins, as its key is
    # the request's newer place and the rule that now decides it is B's (3c9e5a71).
    kept: dict[str, Any] = {}
    for size in _leftover_batches(limit):
        batch = list(
            conn.execute(leftover.where(*since).order_by(*order.ordered()).limit(size)).all()
        )
        decided = _decided(conn, mine, relayed(batch, mine), to, target)
        kept.update((row.id, row) for row in decided)
        if len(kept) > limit or len(batch) < size:
            break
        since = [order.after(order.key(batch[-1]))]
    rows = {row.id: row for row in taken} | kept
    return sorted(rows.values(), key=order.key, reverse=order.descending)[: limit + 1]


def _cursor_at(sort: str, key: tuple[Any, ...]) -> str:
    """A cursor at `_Order.key`'s `key`, in `_key`'s shape: the time as text."""
    *head, at, row_id = key
    return _next_cursor(sort, [*head, at.isoformat(), row_id])


def _start_key(sort: str) -> list[Any]:
    """A cursor's `k` before every request in `sort`'s order: it names no request."""
    if sort == "date":  # newest first
        return [_START_LATEST, _START_ID]
    return [0 if sort == "priority" else "", _START_EARLIEST, _START_ID]


def _all_redecided(
    conn: Connection,
    caller: Caller,
    listings: Sequence[tuple[_Listing, Any]],
    source: dict[str, int | None],
    status: str,
    class_: str | None,
    asked_by: str | None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """The rows of `GET /requests`' page in full, by id, those still listed: `source` maps
    each id to the index in `listings` of the listing its key came from, None for the
    personal inbox. One statement reads them all, each id with its own listing's filters
    (`_Listing.where`, `_personal_where`); a project's rows are decided again by their
    listing (`_redecided`), the personal ones by the inbox's rule (`_personal_decided`), as in
    `_project_page` (3c9e5a71). A row that fails is left out."""
    if not source:
        return {}
    r = t.request.c
    by_source: dict[int | None, list[str]] = {}
    for row_id, n in source.items():
        by_source.setdefault(n, []).append(row_id)
    personal = _personal_where(
        caller, status=status, class_=class_, asked_by=asked_by, project_id=project_id
    )
    each = [
        and_(r.id.in_(ids), *(personal if n is None else listings[n][0].where))
        for n, ids in by_source.items()
    ]
    full: dict[int | None, list[Any]] = {}
    for row in _read_in_full(conn, list(source), [or_(*each)]):
        full.setdefault(source[row.id], []).append(row)
    found: dict[str, Any] = {}
    for n, rows in full.items():
        if n is None:
            kept = _personal_decided(caller, rows)
        else:
            kept = _redecided(conn, listings[n][0], rows)
        found.update((row.id, row) for row in kept)
    return found


def _personal_keys(
    conn: Connection,
    caller: Caller,
    order: _Order,
    after: tuple[Any, ...] | None,
    limit: int,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
    project_id: str | None = None,
) -> list[Any]:
    """`_personal_inbox` paged: the keys (`_key_columns`) of the first `limit + 1` personal
    requests in the caller's inbox after `after`, in `order`. They are read in order, a batch
    at a time with what `_personal_inbox` decides by, and decided as it does; the asker filter
    is in SQL (`_personal_where`), so a page sends no statement per candidate.

    A request is kept once, at its first read: under the `agent` sort a handle renamed between
    two batches moves a request already read past the position the next batch starts from,
    and it would be read again under its new key. The first read is in this list's order; the
    page's rows are read in full and decided again anyway (`_all_redecided`)."""
    if to not in ("me", "all"):
        return []  # addressed to the caller, never to a member, role or the owner
    r = t.request.c
    where = _personal_where(
        caller, status=status, class_=class_, asked_by=asked_by, project_id=project_id
    )
    keys = _key_columns(order)
    decided_by = [*keys, r.to_human, r.proposal]
    query = select(*decided_by).select_from(order.source).where(*where)
    since = [order.after(after)] if after is not None else []
    kept: dict[str, Any] = {}
    for size in _leftover_batches(limit):
        batch = list(conn.execute(query.where(*since).order_by(*order.ordered()).limit(size)))
        for row in _personal_decided(caller, batch):
            kept.setdefault(row.id, row)
        if len(kept) > limit or len(batch) < size:
            break
        since = [order.after(order.key(batch[-1]))]
    return list(kept.values())[: limit + 1]


def _personal_where(
    caller: Caller,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None = None,
    project_id: str | None = None,
) -> list[Any]:
    """The personal inbox's filters in SQL: addressed to the caller, or a cross-owner
    `reports_to` request they asked as an owner outside the project (§7), as `_personal_inbox`
    reads them; then `status`, `class`, the asker (`_personal_asker`) and the project
    `GET /requests?project=` names (`list_all_requests`)."""
    r = t.request.c
    where: list[Any] = [
        r.personal.is_(True),
        (r.to_human == caller.human_id) | (r.asked_by_human == caller.human_id),
    ]
    if project_id is not None:
        where.append(r.project_id == project_id)
    if status != "all":
        where.append(r.status.in_([s for s in status.split(",") if s]))
    if class_ is not None:
        where.append(r["class"] == class_)
    if asked_by is not None:
        where.append(_personal_asker(caller, asked_by))
    return where


def _personal_asker(caller: Caller, asked_by: str) -> Any:
    """`_asker_matches` in SQL: the asking membership's member id (`principal_ids`: its agent,
    else its human) is `asked_by`, or, with no asking membership, the asking human is; `me` is
    the caller's human. One clause, so the filter costs no statement per request."""
    r = t.request.c
    asker = t.membership.alias("personal_asker")
    wanted = caller.human_id if asked_by == "me" else asked_by
    member = (
        select(asker.c.id)
        .where(
            asker.c.id == r.asked_by,
            or_(
                asker.c.agent_id == wanted,
                and_(asker.c.agent_id.is_(None), asker.c.human_id == wanted),
            ),
        )
        .exists()
    )
    return or_(
        and_(r.asked_by.is_not(None), member),
        and_(r.asked_by.is_(None), r.asked_by_human == wanted),
    )


def _personal_decided(caller: Caller, rows: Sequence[Any]) -> list[Any]:
    """The `rows` (read with `_personal_where`, the asker filter included) that
    `_personal_inbox` keeps: addressed to the caller, or a cross-owner request."""
    return [row for row in rows if row.to_human == caller.human_id or _is_cross_owner(row)]


def _all_page(
    conn: Connection,
    caller: Caller,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
    sort: str,
    limit: int,
    cursor: str | None,
    personal: bool | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """`GET /requests`: `_page(_sorted(_all_entries(…)))` with the database ordering and
    limiting. Each membership's listing gives its first page plus one after the cursor
    (`_listing_keys`), the personal inbox its own (`_personal_keys`); merged by key, the first
    page plus one are the page's keys, and only those rows are read in full and decided again
    (`_all_redecided`). The cursor is built from the last row the page keeps; a page that keeps
    none reads on, all streams merged again past its keys, as `_project_page` does. A project
    whose `to` is no address there is left out, as before (`_all_entries`).

    `personal` and `project_id` (§7, `GET /requests?personal=&project=`) leave streams out
    before anything is read: `personal=true` reads no membership's listing (a listing never
    holds a personal request), `personal=false` not the personal inbox, and `project_id` reads
    only that project's listing and its personal requests (`_personal_where`). So a project's
    personal inbox costs the same however many other projects the human is in."""
    listings: list[tuple[_Listing, dict[str, Any]]] = []
    for project in [] if personal is True else _member_projects(conn, caller, project_id):
        full_name = namespace.full_name(conn, project)
        mine = membership(conn, caller, full_name)
        if not mine.may("project:read"):
            continue
        try:
            listing = _listing(conn, mine, status=status, class_=class_, asked_by=asked_by, to=to)
        except ApiError as error:
            if error.code == "invalid" and "to" in error.details.get("fields", {}):
                continue  # that member is not in this project
            raise
        if listing is not None:
            inline = {
                "slug": project.slug,
                "full_name": full_name,
                "name": project.name,
                "state": project.state,
            }
            listings.append((listing, {"project": inline}))
    after_key = _cursor_key(cursor, sort) if cursor is not None else None
    order = _order(conn, sort)

    def keys_after(at: tuple[Any, ...] | None) -> list[tuple[Any, int | None]]:
        """The page plus one's keys after `at`, every stream merged. Each key with the listing
        it came from (its index in `listings`), None for the personal inbox: the row read in
        full is decided again by that listing's rule."""
        streams: list[list[tuple[Any, int | None]]] = [
            [(row, n) for row in _listing_keys(conn, listing, order, at, limit)]
            for n, (listing, _extra) in enumerate(listings)
        ]
        if personal is not False:
            own = _personal_keys(
                conn,
                caller,
                order,
                at,
                limit,
                status=status,
                class_=class_,
                asked_by=asked_by,
                to=to,
                project_id=project_id,
            )
            streams.append([(row, None) for row in own])
        merged = heapq.merge(
            *streams, key=lambda kept: order.key(kept[0]), reverse=order.descending
        )
        return list(islice(merged, limit + 1))

    # As in `_project_page`: the cursor is built from the last row the page keeps, and a page
    # that keeps none reads on past its keys, up to `READ_ON_ROUNDS` times (3c9e5a71).
    position = _sql_key(sort, after_key) if after_key is not None else None
    for _ in range(READ_ON_ROUNDS):
        merged = keys_after(position)
        page = merged[:limit]
        if not page:
            return {"items": [], "next_cursor": None}
        source = {row.id: n for row, n in page}
        decided = _all_redecided(
            conn, caller, listings, source, status, class_, asked_by, project_id
        )
        shown = [(row, n) for row, n in page if row.id in decided]
        if shown:
            # More may follow the last row kept: keys past the page, or rows left out after it,
            # which the next page reads afresh.
            more = len(merged) > limit or shown[-1][0] is not page[-1][0]
            next_cursor = _cursor_at(sort, order.key(shown[-1][0])) if more else None
            break
        if len(merged) <= limit:  # no key after the rows left out: nothing more is listed
            return {"items": [], "next_cursor": None}
        position = order.key(page[-1][0])  # every row left out: read on past them
    else:
        # No row kept in `READ_ON_ROUNDS` rounds: the position this call started from, which
        # the next call reads afresh.
        start = cursor if cursor is not None else _next_cursor(sort, _start_key(sort))
        return {"items": [], "next_cursor": start}
    extras = {row.id: None if n is None else listings[n][1] for row, n in shown}
    rows = [decided[row.id] for row, _ in shown]
    project_inline: dict[str, Any] = {}
    org_inline: dict[str, Any] = {}

    def extra_of(row: Any) -> dict[str, Any]:
        found = extras[row.id]
        if found is not None:
            return found
        # A personal request, member of its project or not (§7), as `_personal_inbox` has it.
        if row.project_id and row.project_id not in project_inline:
            project_inline[row.project_id] = _project_inline(conn, row.project_id)
        if row.org_id and row.org_id not in org_inline:
            org_inline[row.org_id] = _org_inline_of(conn, row.org_id)
        return {
            "project": project_inline[row.project_id] if row.project_id else None,
            "org": org_inline[row.org_id] if row.org_id else None,
        }

    # `_entries`' shape for `_render`; the handle has sorted already and is not shown.
    entries = [
        {
            "id": row.id,
            "priority": row.priority,
            "_created": row.created_at,
            "_asker_handle": "",
            "_row": row,
            **extra_of(row),
        }
        for row in rows
    ]
    return {"items": _shown(_render(conn)(entries)), "next_cursor": next_cursor}


def _asker_handles(conn: Connection, rows: list[Any]) -> dict[str, str]:
    """The asker's handle for every row (by the request's id), in a few queries: what the
    `agent` sort orders by. An organisation's invitation has no asking membership, its asker
    is the human who invites (`asked_by_human`). `_order`'s handle is its SQL twin."""
    ids = {r.asked_by for r in rows if r.asked_by is not None}
    humans = {r.asked_by_human for r in rows if r.asked_by is None and r.asked_by_human}
    if not ids and not humans:
        return {}
    found: dict[int, str] = {}
    for membership_id, handle in conn.execute(
        select(t.membership.c.id, t.agent_profile.c.handle)
        .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .where(t.membership.c.id.in_(ids))
    ):
        found[membership_id] = handle or ""
    for membership_id, handle in conn.execute(
        select(t.membership.c.id, t.human.c.handle)
        .join(t.human, t.human.c.id == t.membership.c.human_id)
        .where(t.membership.c.id.in_(ids))
    ):
        found[membership_id] = handle or ""
    inviters = handles_of(conn, humans)
    return {
        r.id: (
            found.get(r.asked_by, "")
            if r.asked_by is not None
            else inviters.get(r.asked_by_human, "")
        )
        for r in rows
    }


def _entries(
    conn: Connection,
    rows: list[Any],
    extra: Callable[[Any], dict[str, Any]] = lambda _row: {},
) -> list[dict[str, Any]]:
    """What sorting and paging need of each row, without its view (`_page`'s `render`);
    `extra` adds the row's inline fields (`project`)."""
    handles = _asker_handles(conn, rows)
    return [
        {
            "id": r.id,
            "priority": r.priority,
            "_created": r.created_at,
            "_asker_handle": handles.get(r.id, ""),
            "_row": r,
            **extra(r),
        }
        for r in rows
    ]


def _in_project(inline: dict[str, Any]) -> Callable[[Any], dict[str, Any]]:
    """`_entries`' extra for rows of one project: the same inline `project` on each."""
    return lambda _row: {"project": inline}


def _render(conn: Connection) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    """The entries of a page (`_entries`) as their full views, built in one batch
    (`request_views`), the inline `project` kept."""

    def render(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        views = request_views(conn, [entry.pop("_row") for entry in entries])
        for entry, view in zip(entries, views, strict=True):
            if "project" in entry:
                view["project"] = entry["project"]
            if "org" in entry:  # a personal request's organisation, or null (§7, §6.26)
                view["org"] = entry["org"]
            view["_asker_handle"] = entry["_asker_handle"]
            view["_created"] = entry["_created"]
        return views

    return render


def _check_status(status: str) -> None:
    """The `status` filter (`_filtered`); `GET /requests` checks it before any project is
    read, so a caller without memberships gets the same answer for a bad filter as a member
    does."""
    if status != "all" and any(s not in inbox.STATUSES for s in status.split(",") if s):
        raise invalid({"status": "unknown"})


def _check_sort(sort: str) -> None:
    if sort not in SORTS:
        raise invalid({"sort": "unknown"})


@router.get("/projects/{owner}/{slug}/requests")
def list_requests(
    slug: str,
    request: Request,
    caller: AnyCaller,
    status: str = "open",
    class_: str | None = Query(default=None, alias="class"),
    asked_by: str | None = None,
    to: str = "me",
    sort: str = "priority",
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    _check_sort(sort)
    with read_transaction(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        return JSONResponse(
            _project_page(
                conn,
                mine,
                status=status,
                class_=class_,
                asked_by=asked_by,
                to=to,
                sort=sort,
                limit=limit,
                cursor=cursor,
            )
        )


@router.get("/requests")
def list_all_requests(
    request: Request,
    caller: HumanCaller,
    status: str = "open",
    class_: str | None = Query(default=None, alias="class"),
    asked_by: str | None = None,
    to: str = "me",
    sort: str = "priority",
    scope: Literal["all"] | None = None,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
    personal: bool | None = None,
    project: str | None = None,
) -> JSONResponse:
    """The cross-project inbox (§7): every membership of the human, `project` inline.
    `personal` keeps only personal requests (`true`) or only the others (`false`); `project`
    (`<owner>/<slug>`, its current name or an alias) only the requests of that project. A
    name of no project, or of one the caller cannot see, lists nothing, the same answer as a
    project with nothing in this inbox, so the filter tells nobody which projects exist."""
    _check_sort(sort)
    _check_status(status)
    if cursor is not None:
        # Read before the project is resolved: a name of no project answers before
        # `_all_page` reads the cursor, so a bad cursor checked only there would be refused
        # for a project that exists and listed as empty for one that does not, telling
        # private names apart (the review of PR 2872).
        _cursor_key(cursor, sort)
    # The free-text filters reach SQL as bound text, after the name is resolved; a NUL, which
    # PostgreSQL cannot bind, failed there for a project that exists and never for a name of
    # none (the second review of PR 2872). Refused before, as a soul text with one is
    # (`memory.check_soul_text`). `status`, `sort` and `project` are checked against their
    # sets or shape above and below; `scope` and the numbers by their types.
    unbindable = {
        name: "control_character"
        for name, value in (("class", class_), ("asked_by", asked_by), ("to", to))
        if value is not None and not paging.bindable(value)
    }
    if unbindable:
        raise invalid(unbindable, "a filter holds no NUL or lone surrogate")
    if project is not None and namespace.FULL_NAME.fullmatch(project) is None:
        raise invalid({"project": "malformed"})
    with read_transaction(engine_of(request)) as conn:
        project_id: str | None = None
        if project is not None:
            named = namespace.resolve(conn, project)
            if named is None:
                return JSONResponse({"items": [], "next_cursor": None})
            project_id = named.id
        return JSONResponse(
            _all_page(
                conn,
                caller,
                status=status,
                class_=class_,
                asked_by=asked_by,
                to=to,
                sort=sort,
                limit=limit,
                cursor=cursor,
                personal=personal,
                project_id=project_id,
            )
        )


def _member_projects(conn: Connection, caller: Caller, project_id: str | None = None) -> list[Any]:
    """The projects of the human's active memberships, for `GET /requests`; with
    `project_id`, that one alone if the human is a member there."""
    query = (
        select(t.project)
        .join(t.membership, t.membership.c.project_id == t.project.c.id)
        .where(t.membership.c.human_id == caller.human_id, t.membership.c.active.is_(True))
    )
    if project_id is not None:
        query = query.where(t.project.c.id == project_id)
    return list(conn.execute(query).all())


def _all_entries(
    conn: Connection,
    caller: Caller,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
) -> list[dict[str, Any]]:
    """`GET /requests` as the readable rule, and `_all_page`'s test oracle with `_sorted`
    and `_page`: every listed request of every membership (`_filtered`), a project whose `to`
    is no address there left out, and the personal inbox (`_personal_inbox`)."""
    views: list[dict[str, Any]] = []
    for project in _member_projects(conn, caller):
        mine = membership(conn, caller, namespace.full_name(conn, project))
        if not mine.may("project:read"):
            continue
        try:
            rows = _filtered(conn, mine, status=status, class_=class_, asked_by=asked_by, to=to)
        except ApiError as error:
            if error.code == "invalid" and "to" in error.details.get("fields", {}):
                continue  # that member is not in this project
            raise
        inline = {
            "slug": project.slug,
            "full_name": namespace.full_name(conn, project),
            "name": project.name,
            "state": project.state,
        }
        views += _entries(conn, rows, _in_project(inline))
    # Personal requests, member of their project or not (§7). The project listings above
    # never contain them.
    views += _personal_inbox(conn, caller, status=status, class_=class_, asked_by=asked_by, to=to)
    return views


@router.get("/projects/{owner}/{slug}/requests/{request_id}")
def get_request(slug: str, request_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with read_transaction(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        row = _project_request(conn, mine, request_id)
        # `inbox.may_read_in_project` in two steps, for its two refusals: a ticker decision
        # item reaches exactly the members it answers yes for (§17.5).
        if row.personal and (row.filed_by == "hub" or not inbox.is_asker(row, mine)):
            raise not_found()  # the project route never tells anyone else it exists (§7)
        if not inbox.may_read(conn, row, mine):
            raise forbidden(
                "requests:answer", "only the asker, the addressee or an answerer reads this"
            )
        return JSONResponse(request_view(conn, row, with_proposal=True))


# --- answering and withdrawing --------------------------------------------------------------


def _status_moved(conn: Connection, card_id: str | None, actor: Any) -> None:
    """The status change a request caused, told after the request's own event: what happened
    first, then what followed from it (§6.4)."""
    if card_id is None:
        return
    from maity_hub.routes.tasks import status_moved  # tasks reads requests

    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    state = conn.execute(
        select(t.project.c.state).where(t.project.c.id == card.project_id)
    ).scalar_one()
    status_moved(conn, card, state, actor)
    if card.status == "review":
        from maity_hub import merged

        merged.returned_to_review(conn, card.id)  # a merge remembered is told now (§6.6)


def _unblock(conn: Connection, row: Any) -> str | None:
    """After `row` was answered or withdrawn: the card stays blocked while any other
    waiting request of its holder on it, filed at or after the current claim's start
    (`claim_since`), is open, naming the oldest; when none is left, the remembered status
    comes back (§7). Returns the card whose status moved, for `_status_moved` after the
    caller's event."""
    if row.task_id is None:
        return None
    card = conn.execute(select(t.card).where(t.card.c.id == row.task_id)).one()
    if card.status != "blocked":
        return None
    holder = card.claim_holder
    # Only the waits filed at or after this claim's start count: one filed while the card was
    # unheld blocked nothing, one from an earlier claim lost its block at the release. The cut
    # is a timestamp, so a wait at the claim's very instant still counts. Every change of
    # holder sets `claim_since` (a claim, the expired claim's move, a takeover, a cover's move
    # and its return), a renewal does not; a claim without it counts every wait.
    since = [] if card.claim_since is None else [t.request.c.created_at >= card.claim_since]
    still_waiting = conn.execute(
        select(t.request.c.id)
        .where(
            t.request.c.task_id == card.id,
            t.request.c.status == "open",
            t.request.c.while_open == "wait",
            t.request.c.personal.is_(False),  # never a card's blocker: its id stays hidden (§7)
            t.request.c.id != row.id,
            (t.request.c.asked_by == holder) | (t.request.c.on_behalf_of == holder),
            *since,
        )
        .order_by(t.request.c.created_at, t.request.c.id)
    ).first()
    if still_waiting is not None:
        values: dict[str, Any] = {"blocked_by_request": still_waiting.id}
    else:
        values = {
            "status": card.status_before_block or "in_progress",
            "status_before_block": None,
            "blocked_by_request": None,
        }
    conn.execute(
        update(t.card).where(t.card.c.id == card.id).values(**values, updated_at=clock.now())
    )
    return card.id if "status" in values else None


def _self_answer() -> ApiError:
    return ApiError(
        409, "self_answer", "nobody answers a request it asked or that was filed for it"
    )


def _check_answer(row: Any, body: AnswerIn) -> None:
    """One of reply_id, text, talk; text may go with reply_id or with talk, and talk is never
    with reply_id (§7); a reply it offers."""
    given = {k for k in ("reply_id", "text", "talk") if getattr(body, k) is not None}
    rule = proposals.answerer(row)
    if (
        rule is not None
        and rule.replies_only
        and given
        and ("talk" in given or body.reply_id is None)
    ):
        raise invalid({"reply_id": "unknown"}, "this request is answered with one of its replies")
    if not given or {"talk", "reply_id"} <= given:
        raise invalid({"answer": "reply_id_or_text_or_talk"})
    reply_ids = {r["id"] for r in replies(klass(row), row.options, action=row.action is not None)}
    offered = body.reply_id in reply_ids or chat_request.takes(row, body.reply_id)
    if body.reply_id is not None and not offered:
        raise invalid({"reply_id": "not_a_reply"})
    if rule is not None and rule.reply_required and body.reply_id is None:
        raise invalid({"reply_id": "required"}, "this request is answered with one of its replies")
    edits = body.markdown is not None or body.base_version is not None
    if edits and (row.proposal or {}).get("kind") != "preferences":
        raise invalid({"markdown": "not_a_preference_proposal"})
    if edits and (body.reply_id != "go" or body.markdown is None or body.base_version is None):
        raise invalid({"markdown": "go_with_markdown_and_base_version"})
    chat_request.check_answer(row, body.reply_id, body.chat_access_body())


def _relayed_owner(conn: Connection, mine: Membership, on_behalf_of: str | None) -> str | None:
    """The owner a proxy records the answer or the forward of (§2.3): it answers and
    forwards nothing in its own right, and nobody else names one."""
    if mine.role_base != "proxy":
        if on_behalf_of is not None:
            raise invalid({"on_behalf_of": "proxy_only"})
        return None
    if on_behalf_of is None:
        raise ApiError(
            403,
            "forbidden",
            "a proxy records its owner's answer, with on_behalf_of",
            {"reason": "proxy_relays_only"},
        )
    try:
        owner = member_row(conn, mine.project.id, on_behalf_of)
    except ApiError:
        raise invalid({"on_behalf_of": "not_a_member"}) from None
    if owner.trust != "owner":
        raise invalid({"on_behalf_of": "not_an_owner"})
    return on_behalf_of


def _refuse_by_kind(conn: Connection, row: Any, who: Any) -> None:
    """The proposal kind's own rule on who answers (`proposals.refusal`), for the one who
    answers, claims or is forwarded the request: `forbidden` with its reason."""
    reason = proposals.refusal(conn, row, who)
    if reason is not None:
        raise ApiError(403, "forbidden", "this request is not theirs to answer", {"reason": reason})


# The text of `runner_owner_only` on an answer and on a forward (§15.6), one for both.
_CONSENT_IS_THE_RUNNER_OWNERS = "only the runner's owner answers a placement's consent request"


def _refuse_unless_answerer(
    conn: Connection, row: Any, mine: Membership, on_behalf_of: str | None
) -> str | None:
    """Whoever forwards a request may answer it (§2.3, §7): the checks of `answer` that
    concern the one answering, in its order, refused with its reasons (the asker's own
    request included: `self_answer`, as `answer` refuses it). A holder demoted to
    `guest`, a human's call held by an agent, a proxy's call, a placement's consent request,
    and a proposal's kind the member's scope does not open, hold the request on paper only:
    the forward would hand on what the holder could not do itself. A proxy forwards only
    for its owner, as it answers (`_relayed_owner`, at the same place as in `answer`; the
    owner's decision req-mebqeep66nqe of 2026-12-09): returns that owner."""
    proposals.require_known(row)
    if inbox.needs_the_owner(row, mine):
        raise action_needs_owner()
    relayed = _relayed_owner(conn, mine, on_behalf_of)
    refusal = inbox.needs_a_human(row, mine)
    if refusal is not None:
        raise humans_only(refusal)
    if inbox.not_the_runner_owner(conn, row, mine):
        raise runner_owner_only(_CONSENT_IS_THE_RUNNER_OWNERS)
    _refuse_by_kind(conn, row, mine)
    if not inbox.may_answer(conn, row, mine):
        raise forbidden(inbox.answer_scope(row))
    if inbox.is_asker(row, mine):  # a role can make the asker the original addressee (§7)
        raise _self_answer()
    return relayed


def _refuse_unless_open(row: Any) -> None:
    if row.status != "open":
        raise ApiError(
            409, "request_not_open", f"the request is {row.status}", {"status": row.status}
        )


def _step_up_for_a_transfer(
    conn: Connection, request: Request, caller: Caller, row: Any, body: Any
) -> None:
    """The `go` that moves a project is as sensitive as the transfer that asked for it
    (§2.8.4); a `no` changes nothing and is not asked."""
    from maity_hub import project_names

    if body.reply_id == "go" and (row.proposal or {}).get("kind") == project_names.KIND:
        second_factor.require_step_up(conn, settings_of(request), caller)


def _answer_writes(
    conn: Connection,
    request: Request,
    caller: Caller,
    mine: Membership,
    row: Any,
    body: AnswerIn,
    stored: dict[str, Any],
    now: Any,
) -> Any:
    """An answer's writes: the request answered, what it unblocks, and the settlement of its
    placement, its proposal kind and its jour fixe proposal. Returns what `_unblock` moved."""
    done = conn.execute(
        update(t.request)
        .where(t.request.c.id == row.id, t.request.c.status == "open")
        .values(
            status="answered",
            answer=stored,
            answered_by=mine.id,
            answered_at=now,
            changed_by_credential=caller.credential_id,
            changed_via=caller.via,
        )
    ).rowcount
    if done != 1:
        _refuse_unless_open(_row(conn, row.id))
    moved = _unblock(conn, row)
    # A consent for a placement: `go` approves, any other answer refuses (§15.6).
    outcome = "go" if body.reply_id == "go" else "no"
    placements.settle(conn, row, outcome, caller.actor(mine.id), mine.principal_id)
    proposals.settle(
        conn,
        row,
        outcome,
        mine.principal_id,
        caller.actor(mine.id),
        reply_id=body.reply_id,
        hub=settings_of(request),
    )
    # An `adopt` of a jour fixe proposal opens its card (§20.6).
    jour_fixe_triage.settle(
        conn, row, body.reply_id, mine, caller.actor(mine.id), reader_of(request)
    )
    return moved


@router.post("/projects/{owner}/{slug}/requests/{request_id}/answer")
def answer(
    slug: str, request_id: str, body: AnswerIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        found = membership(conn, caller, slug)
        if found.project.owner_org_id is not None:  # a transfer out of it moves the owners'
            orgs.lock(conn, found.project.owner_org_id)  # seats: the organisation's row first
        mine = _locked(conn, found)
        if mine.project.owner_org_id != found.project.owner_org_id:
            raise orgs.project_moved()  # moved meanwhile: its new owner is unlocked
        row = _project_request(conn, mine, request_id)
        # No asker reads a hub notice through the project (§7); the decision an outsider's
        # waiting claim request files to `trust:admin` is answered there (§6.5, "The lapse").
        if row.filed_by == "hub" and (row.personal or row.claim_request_id is None):
            raise not_found()
        if row.personal:  # answered by its human through POST /requests/{id}/answer (§7)
            # `self_answer` is the membership's: every instance of the asking agent asked it.
            if inbox.is_asker(row, mine):
                raise _self_answer()
            raise not_found()
        _refuse_unless_open(row)
        proposals.require_known(row)
        if inbox.needs_the_owner(row, mine):
            raise action_needs_owner()
        relayed = _relayed_owner(conn, mine, body.on_behalf_of)
        refusal = inbox.needs_a_human(row, mine)
        if refusal is not None:
            raise humans_only(refusal)
        if inbox.not_the_runner_owner(conn, row, mine):
            raise runner_owner_only(_CONSENT_IS_THE_RUNNER_OWNERS)
        if inbox.forwarded(row) and row.holder_member != mine.id:
            raise _not_holder()  # once forwarded, only its holder answers (§7)
        _refuse_by_kind(conn, row, mine)
        if not inbox.may_answer(conn, row, mine):
            raise forbidden(inbox.answer_scope(row))
        if inbox.is_asker(row, mine):
            raise _self_answer()
        _check_answer(row, body)
        _step_up_for_a_transfer(conn, request, caller, row, body)
        conversation_id = None
        if body.talk:
            conversation_id = _talk_allowed(conn, row, caller)
        addressee = inbox.addressee_of(row)
        in_own_right = inbox.answered_in_own_right(row, mine)
        on_behalf = None
        if relayed is not None:
            on_behalf = relayed
        elif inbox.forwarded(row):  # answered for the one it was addressed to (§7)
            on_behalf = addressee.text(conn)
        elif not in_own_right and inbox.covers(row, mine):
            on_behalf = row.cover["for"]  # the covered addressee (§6.12)
        elif not in_own_right and addressee.kind != "role":
            on_behalf = (
                inbox.owner_membership(conn, mine.project.id).human_id
                if addressee.kind == "owner"
                else principal_id(conn, addressee.member)
            )
        now = clock.now()
        stored = {
            "reply_id": body.reply_id,
            "text": body.text,
            "talk": bool(body.talk),
            "by": mine.principal_id,
            "on_behalf_of": on_behalf,
            "at": clock.rfc3339(now),
            "conversation_id": conversation_id,
            "mentions": mentions.resolve(conn, mine.project.id, body.text, "text", reader=mine),
            # Given by a bridge for the answering agent (§2.3): only then.
            **({"via": caller.bridge.view()} if caller.bridge else {}),
        }
        try:
            # A savepoint under the project lock `_locked` took: a kind's settlement that no
            # longer applies and carries what stands after it (`Stale.then`: an outsider's
            # claim request a failed re-check declines, §6.5 "The lapse") rolls back the
            # answer alone and settles that in this transaction, before the lock is let go.
            with conn.begin_nested():
                moved = _answer_writes(conn, request, caller, mine, row, body, stored, now)
        except proposals.Stale as stale:
            if stale.then is None:
                raise  # the kind withdraws its request in a transaction of its own (below)
            stale.then(conn)
            close_request(conn, stale.request_id, "withdrawn", None, reason=stale.reason)
            error = stale.error
            return idempotency.Outcome(
                error.status, None, None, envelope(error.code, error.message, error.details)
            )
        view = request_view(conn, _row(conn, row.id))
        emit(
            conn,
            mine.project.id,
            "request_answered",
            _asker_audience(conn, row),
            view,
            actor=caller.actor(mine.id),
            subject=("request", row.id),
        )
        ticker.on_request_answered(conn, mine.project, _row(conn, row.id), caller.actor(mine.id))
        _status_moved(conn, moved, caller.actor(mine.id))
        return idempotency.Outcome(200, "request", row.id, view)

    try:
        return idempotency.run(engine_of(request), request, caller, action)
    except proposals.Stale as stale:
        # The go no longer applies: the request is withdrawn, and nothing else changes.
        with events.transaction(engine_of(request)) as conn:
            if stale.then is not None:
                stale.then(conn)
            close_request(conn, stale.request_id, "withdrawn", None, reason=stale.reason)
        raise stale.error from None


# --- forwarding and claiming (§7) --------------------------------------------------------


def _not_holder() -> ApiError:
    return ApiError(
        403, "forbidden", "only the request's holder does this", {"reason": "not_request_holder"}
    )


def _holds(conn: Connection, row: Any, mine: Membership) -> bool:
    """The caller holds the request: the member it was forwarded to, or before the first
    forward any member `to` resolves to. While the admins hold it as a pool, nobody does
    until one claims it."""
    if row.holder_pool:
        return False
    if row.holder_member is not None:
        return bool(row.holder_member == mine.id)
    return inbox.originally_addressed(row, mine)


def _holder_audience(conn: Connection, mine: Membership, row: Any) -> list[str]:
    """Who holds it, as an audience: the member, `to` before the first forward, or the
    pool's human admins only, so that opening it to the admins wakes no agent (§7)."""
    if row.holder_member is not None:
        return [f"member:{principal_id(conn, row.holder_member)}"]
    if row.holder_pool:
        humans = conn.execute(
            select(t.membership.c.human_id).where(
                t.membership.c.project_id == row.project_id,
                t.membership.c.trust == "admin",
                t.membership.c.role != "proxy",  # the pool is the admin team's (§2.3)
                t.membership.c.human_id.is_not(None),
                t.membership.c.active.is_(True),
            )
        ).scalars()
        return [f"member:{h}" for h in humans]
    return _filed_audience(conn, mine, row)


def _filed_audience(conn: Connection, mine: Membership, row: Any) -> list[str]:
    """`to` as filed, as an audience, with each agent it was held for (§9.6) named
    `held:<id>` in place of its own tokens, as the request's first event named it."""
    audience = _audience_of(conn, mine.project.id, inbox.addressee_of(row))
    held = list(row.held or [])
    if not held:
        return audience
    kept = [
        x
        for x in audience
        if not any(x == f"member:{a}" or x.startswith(f"instance:{a}#") for a in held)
    ]
    return [*kept, *(f"held:{a}" for a in held)]


def _forwarding_audience(conn: Connection, mine: Membership, before: Any, after: Any) -> list[str]:
    """The asker, the old and the new holder, and the original addressee (§7)."""
    return list(
        dict.fromkeys(
            [
                *_asker_audience(conn, before),
                *_holder_audience(conn, mine, before),
                *_holder_audience(conn, mine, after),
                *_filed_audience(conn, mine, before),
            ]
        )
    )


def _step(
    conn: Connection, before: Any, action: str, to: str, by: str, reason: str | None
) -> list[dict[str, Any]]:
    return [
        *(before.forwarding or []),
        {
            "action": action,
            "from": _holder(conn, before),
            "to": to,
            "by": by,
            "reason": reason,
            "at": clock.rfc3339(clock.now()),
        },
    ]


def _originally_for(row: Any, member: Any) -> bool:
    """Whether `to` as filed names this membership row: its member id, `owner` for an
    owner, a role it holds."""
    if row.to_kind == "member":
        return bool(row.to_member == member.id)
    if row.to_kind == "owner":
        return bool(member.trust == "owner")
    return bool(
        row.to_kind == "role"
        and row.to_role in tokens_of(member.trust, member.role, member.role_base)
    )


def _pool_open() -> Any:
    """The request is open to the admins: opened by a forward, or filed `to: trust:admin`
    and not yet forwarded or claimed (§7)."""
    return or_(
        t.request.c.holder_pool.is_(True),
        and_(
            t.request.c.holder_member.is_(None),
            t.request.c.holder_pool.is_(None),
            t.request.c.to_kind == "role",
            t.request.c.to_role == "trust:admin",
        ),
    )


def _open_decision(conn: Connection, mine: Membership, request_id: str) -> Any:
    """The request as forward and claim see it: readable by the caller, never a personal
    one (`not_found`), a `decision`, and open."""
    row = _project_request(conn, mine, request_id)
    if row.personal or not inbox.may_read(conn, row, mine):
        raise not_found()
    if klass(row) != "decision":
        raise invalid({"class": "not_forwardable"}, "only a decision request is forwarded")
    _refuse_unless_open(row)
    return row


def _refuse_held(
    conn: Connection, mine: Membership, row: Any, target: Any, then: str = "forward"
) -> None:
    """`forbidden` (`held_by_gate`) for a forward to an agent the request is held for, or
    that the gate of §9.6 would hold it for were the asker to file it to that agent now: the
    text is the asker's, so the asker's side is judged, whoever forwards it. The forward would
    otherwise hand the request to a holder that may not read it. A claim from the pool is
    judged the same way, with the claiming agent as the target (`then`: `claim`)."""
    if target.agent_id is None:
        return
    if target.agent_id in (row.held or []):
        raise ApiError(
            403,
            "forbidden",
            "the gate of §9.6 held this request for that agent when it was filed, and a later yes"
            " does not release it. Its owner can allow the asker's side, and the asker then asks"
            " again",
            {"reason": "held_by_gate"},
        )
    if row.asked_by is None:
        return
    asker = conn.execute(select(t.membership).where(t.membership.c.id == row.asked_by)).one()
    kind = "agent" if asker.agent_id is not None else "human"
    _, held_now = chat_gate.gate(
        conn,
        mine.project.id,
        Membership(mine.project, asker, kind),
        [f"member:{target.agent_id}"],
    )
    if target.agent_id in held_now:
        raise ApiError(
            403,
            "forbidden",
            "the gate of §9.6 holds this request for that agent: its owner has not said yes"
            f" to the asker's side. The owner can allow the asker's side and then {then}",
            {"reason": "held_by_gate"},
        )


@router.post("/projects/{owner}/{slug}/requests/{request_id}/forward")
def forward(
    slug: str, request_id: str, body: ForwardIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = _locked(conn, membership(conn, caller, slug))
        row = _open_decision(conn, mine, request_id)
        if not _holds(conn, row, mine):
            raise _not_holder()
        # A holder who may not answer passes nothing on; a proxy only its owner's forward.
        relayed = _refuse_unless_answerer(conn, row, mine, body.on_behalf_of)
        values: dict[str, Any]
        alone = bool(inbox.owners_alone(conn, [row]))
        if body.to == "trust:admin":
            if row.action is not None:  # no admin may answer it: it would strand there (§2.3)
                raise invalid({"to": "action_needs_owner"})
            if alone:  # the whole pool would read an owner's round (§20.7)
                raise invalid({"to": "owners_round"}, "this goes to one human, not to the admins")
            target_id = None
            values = {"holder_member": None, "holder_pool": True}
        else:
            try:
                target = member_row(conn, mine.project.id, body.to)
            except ApiError:
                raise invalid({"to": "not_a_member"}) from None
            if target.isolated_since is not None:
                raise invalid({"to": "isolated"}, "the agent is isolated")
            if target.id in (mine.id, row.holder_member) or target.id in (
                row.asked_by,
                row.on_behalf_of,
            ):
                raise invalid({"to": "self"}, "nobody holds a request it asked or holds already")
            if row.action is not None and (target.agent_id is not None or target.trust != "owner"):
                raise invalid({"to": "action_needs_owner"})
            original = _originally_for(row, target)
            if (
                "trust:admin" not in tokens_of(target.trust, target.role, target.role_base)
                and not original
            ):
                raise invalid({"to": "not_admin"}, "a member holding admin, or the addressee")
            if target.agent_id is not None and inbox.humans_only(row):
                raise humans_only("a humans_only request goes to a human or to the admins")
            if target.agent_id is not None and alone:
                raise invalid({"to": "owners_round"}, "this goes to one human, the owner's choice")
            # Nor to someone the proposal's kind would not let answer it (§6.19).
            _refuse_by_kind(conn, row, target)
            # Nor to an agent the gate holds the request for (§9.6): refused, never dropped.
            _refuse_held(conn, mine, row, target)
            target_id = target.id
            values = {"holder_member": target.id, "holder_pool": None}
        action_name = "opened" if target_id is None else "forwarded"
        steps = _step(conn, row, action_name, body.to, mine.principal_id, body.reason)
        if relayed is not None:  # the history shows that the owner decided (§2.3)
            steps[-1]["on_behalf_of"] = relayed
        conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id)
            .values(
                **values,
                forwarding=steps,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        after = _row(conn, row.id)
        view = request_view(conn, after)
        emit(
            conn,
            mine.project.id,
            "request_forwarded",
            _forwarding_audience(conn, mine, row, after),
            {**view, "step": steps[-1]},
            actor=caller.actor(mine.id),
            subject=("request", row.id),
        )
        return idempotency.Outcome(200, "request", row.id, view)

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/requests/{request_id}/claim")
def claim(slug: str, request_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = _locked(conn, membership(conn, caller, slug))
        row = _open_decision(conn, mine, request_id)
        if "trust:admin" not in tokens_of(mine.trust, mine.role, mine.role_base):
            raise ApiError(
                403, "forbidden", "only an admin claims from the pool", {"reason": "not_admin"}
            )
        if mine.kind == "agent" and inbox.humans_only(row):
            raise humans_only("only a human admin claims a humans_only request")
        _refuse_by_kind(conn, row, mine)  # a holder that may not answer would strand it
        if inbox.is_asker(row, mine):
            raise invalid({"to": "self"}, "nobody holds a request it asked")
        # Nor an agent the gate holds the request for (§9.6), as for a forward to it.
        _refuse_held(conn, mine, row, mine.row, then="claim")
        won = conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id, _pool_open())
            .values(
                holder_member=mine.id,
                holder_pool=None,
                forwarding=_step(conn, row, "claimed", mine.principal_id, mine.principal_id, None),
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        ).rowcount
        if won != 1:  # the first claim won, or it was never opened to the admins
            raise ApiError(
                409,
                "request_claimed",
                "another admin holds the request",
                {"holder": _holder(conn, _row(conn, row.id))},
            )
        after = _row(conn, row.id)
        view = request_view(conn, after)
        emit(
            conn,
            mine.project.id,
            "request_claimed",
            _forwarding_audience(conn, mine, row, after),
            {**view, "step": (after.forwarding or [])[-1]},
            actor=caller.actor(mine.id),
            subject=("request", row.id),
        )
        return idempotency.Outcome(200, "request", row.id, view)

    return idempotency.run(engine_of(request), request, caller, action)


def _talk_allowed(conn: Connection, row: Any, caller: Caller) -> str:
    """`talk` only from the human who owns the asking agent; the conversation is that agent."""
    if row.asked_by is None:  # an organisation's invitation: no agent asked
        raise invalid(
            {"talk": "only_the_owner_of_the_agent"}, "only the agent's own human can talk"
        )
    asker = conn.execute(select(t.membership).where(t.membership.c.id == row.asked_by)).one()
    if (
        caller.kind == "human"
        and asker.agent_id is not None
        and agent_owners.owner_of(conn, asker.agent_id) == caller.human_id
    ):
        agent_id: str = asker.agent_id
        return agent_id
    raise invalid({"talk": "only_the_owner_of_the_agent"}, "only the agent's own human can talk")


@router.post("/projects/{owner}/{slug}/requests/{request_id}/withdraw")
def withdraw(
    slug: str, request_id: str, body: WithdrawIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        found = membership(conn, caller, slug)
        if found.project.owner_org_id is not None:
            orgs.lock(conn, found.project.owner_org_id)
        mine = _locked(conn, found)
        if mine.project.owner_org_id != found.project.owner_org_id:
            raise orgs.project_moved()
        row = _project_request(conn, mine, request_id)
        # Only its human, or the hub, withdraws a personal request (§7); the one who started a
        # transfer into an organisation withdraws the requests that carry it (§6.26).
        org_transfer = row.personal and row.org_id is not None and inbox.is_asker(row, mine)
        # A cross-owner `reports_to` pair and a bridge's consents across owners have their
        # own withdrawal rule (§6.2, §2.3).
        kind = (row.proposal or {}).get("kind")
        pair = (row.personal and kind == cross_owner.KIND) or kind in bridges.KINDS
        if pair:
            allowed = (
                bridges.may_withdraw(conn, row, mine)
                if kind in bridges.KINDS
                else cross_owner.may_withdraw(conn, row, mine)
            )
            if allowed is None:
                raise not_found()
            if not allowed:
                raise ApiError(
                    403,
                    "forbidden",
                    "an agent that did not ask for the edge does not end the owners' decision",
                    {"reason": "pending_consent"},
                )
        elif (
            row.personal
            and not org_transfer
            and not _foreign_asker(row, mine)
            # An outside agent withdraws its own ask of its owner (§7, "An outside asker").
            and not inbox.outside_ask(row, mine)
        ):
            raise not_found()
        if not pair and not (inbox.is_asker(row, mine) or mine.may("requests:answer")):
            raise forbidden("requests:answer")
        _refuse_unless_open(row)
        proposals.require_known(row)
        now = clock.now()
        done = conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id, t.request.c.status == "open")
            .values(
                status="withdrawn",
                withdrawn_at=now,
                withdraw_reason=body.reason,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
                **_snapshot(conn, row),
            )
        ).rowcount
        if done != 1:
            _refuse_unless_open(_row(conn, row.id))
        moved = _unblock(conn, row)
        placements.settle(conn, row, "withdrawn", caller.actor(mine.id), mine.principal_id)
        proposals.settle(conn, row, "withdrawn", None, caller.actor(mine.id))
        closed = _row(conn, row.id)
        # One record per state change of a personal request, on this route too (§18.1).
        records.personal_request(conn, closed)
        view = request_view(conn, closed)
        emit(
            conn,
            mine.project.id,
            "request_withdrawn",
            _asker_audience(conn, row),
            _payload(row, view, reason=body.reason),
            actor=caller.actor(mine.id),
            subject=("request", row.id),
        )
        _status_moved(conn, moved, caller.actor(mine.id))
        return idempotency.Outcome(200, "request", row.id, view)

    return idempotency.run(engine_of(request), request, caller, action)


def return_held(conn: Connection, request_id: str, by: str, reason: str) -> None:
    """Give an open `decision` request its holder can no longer hold back to the admins
    (`holder: trust:admin`, §7), from inside the hub: a step `opened` in `forwarding` and
    `request_forwarded`, as a forward to the pool would write, with the hub as actor. One
    of an owner's round never reaches that pool (§20.7): it goes back to its addressee, a
    step `forwarded`, or is withdrawn when that member has left too. Nor does a proxy's call,
    which no admin may answer (§2.3): it goes back to the owner."""
    row = _row(conn, request_id)
    if row.status != "open" or row.holder_member is None:
        return
    project = lock_project(conn, row.project_id)
    alone = bool(inbox.owners_alone(conn, [row]))
    if alone and (row.holder_member == row.to_member or not _addressee_active(conn, row)):
        close_request(conn, row.id, "withdrawn", None, reason=reason)
        return
    to_addressee = alone or row.action is not None
    if to_addressee:
        steps = _step(conn, row, "forwarded", inbox.addressee_of(row).text(conn), by, reason)
    else:
        steps = _step(conn, row, "opened", "trust:admin", by, reason)
    conn.execute(
        update(t.request)
        .where(t.request.c.id == row.id)
        .values(
            holder_member=None,
            holder_pool=None if to_addressee else True,
            forwarding=steps,
            changed_by_credential=None,
            changed_via=None,
        )
    )
    after = _row(conn, row.id)
    view = request_view(conn, after)
    where = cast(Membership, SimpleNamespace(project=project))  # only the project is read
    emit(
        conn,
        row.project_id,
        "request_forwarded",
        _forwarding_audience(conn, where, row, after),
        {**view, "step": steps[-1]},
        subject=("request", row.id),
    )


def _addressee_active(conn: Connection, row: Any) -> bool:
    return bool(
        conn.execute(
            select(t.membership.c.active).where(t.membership.c.id == row.to_member)
        ).scalar()
    )


def return_held_by(conn: Connection, member_id: int, by: str) -> None:
    """A member leaves the project (§6.2): what it holds would lie with nobody to answer."""
    rows = conn.execute(
        select(t.request.c.id)
        .where(t.request.c.holder_member == member_id, t.request.c.status == "open")
        .order_by(t.request.c.created_at, t.request.c.id)
    ).scalars()
    for request_id in rows.all():
        return_held(conn, request_id, by, "the holder left the project")


def withdraw_owners_round(conn: Connection, member_id: int, actor: Actor | None) -> None:
    """The addressee of a request of an owner's round leaves (§6.2, §20.7): nobody else may
    read it, so it would lie open with nobody to answer it. One it forwarded stays with its
    holder, until `return_held_by` when that holder leaves too."""
    rows = conn.execute(
        select(t.request)
        .where(
            t.request.c.to_member == member_id,
            t.request.c.status == "open",
            or_(t.request.c.holder_member.is_(None), t.request.c.holder_member == member_id),
        )
        .order_by(t.request.c.created_at, t.request.c.id)
    ).all()
    for request_id in sorted(inbox.owners_alone(conn, rows)):
        close_request(conn, request_id, "withdrawn", actor, reason="the addressee left the project")


def close_request(
    conn: Connection,
    request_id: str,
    outcome: str,
    actor: Actor | None,
    *,
    by: str | None = None,
    reason: str | None = None,
) -> None:
    """Answer (`go`, in `by`'s name) or withdraw an open request from inside the hub, as
    the routes above would. A proposal it carries is settled here, like every other
    close; a placement is not settled again: the placement code that calls this settles
    its own side (§15.6). A proposal of a kind this hub does not know is withdrawn
    without its settle hook, and the reason and the log say so: a close the hub makes
    itself (the proposer's removal) must not fail on it, while an explicit answer still
    does (`proposals.require_known`)."""
    row = _row(conn, request_id)
    if row.status != "open":
        return
    unknown = not proposals.known(row)
    if unknown:
        outcome = "withdrawn"
        kind = (proposals.of(row) or {}).get("kind")
        note = f"its proposal's kind {kind!r} is unknown to this hub, so it was not settled"
        reason = f"{reason}; {note}" if reason else note
        log.warning("request %s withdrawn by the hub: %s", row.id, note)
    now = clock.now()
    audit = {
        "changed_by_credential": actor.credential_id if actor else None,
        "changed_via": actor.via if actor else None,
    }
    if outcome == "withdrawn":
        conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id)
            .values(
                status="withdrawn",
                withdrawn_at=now,
                withdraw_reason=reason,
                **_snapshot(conn, row),
                **audit,
            )
        )
        kind, extra = "request_withdrawn", {"reason": reason}
    else:
        stored: dict[str, Any] = {
            "reply_id": outcome,
            "text": None,
            "talk": False,
            "by": by,
            "on_behalf_of": None,
            "at": clock.rfc3339(now),
            "conversation_id": None,
            "mentions": [],
        }
        conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id)
            .values(
                status="answered",
                answer=stored,
                answered_by=actor.membership_id if actor else None,
                answered_at=now,
                **_snapshot(conn, row),
                **audit,
            )
        )
        kind, extra = "request_answered", {}
    moved = _unblock(conn, row)
    if not unknown:
        proposals.settle(
            conn,
            row,
            outcome,
            None if outcome == "withdrawn" else by,
            actor,
            reply_id=outcome if outcome in ("go", "no") else None,
        )
    closed = _row(conn, row.id)
    records.personal_request(conn, closed)
    if row.project_id is None:  # an organisation's request: no project, no project event
        return
    view = request_view(conn, closed)
    emit(
        conn,
        row.project_id,
        kind,
        _asker_audience(conn, row),
        _payload(row, view, **extra),
        actor=actor,
        subject=("request", row.id),
    )
    if kind == "request_answered":
        project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
        ticker.on_request_answered(conn, project, _row(conn, row.id), actor)
    _status_moved(conn, moved, actor)


def file_consent(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    title_text: str,
    summary: str,
    *,
    placement_id: str | None = None,
    proposal: dict[str, Any] | None = None,
) -> str:
    """A consent request to the owner, go/no, waiting, linked to the placement it
    settles (§15.6) or carrying the proposal it applies (`proposals`, §2.3 ᵃ), never
    both; returns its id."""
    if placement_id is not None and proposal is not None:
        raise ValueError("a consent settles a placement or carries a proposal, not both")
    if proposal is not None:
        proposals.check_kind(proposal)
    request_id = new_id("request")
    to = inbox.Addressee("owner")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": mine.project.id,
                "class": "consent",
                "title": title_text[:200],
                "summary": summary,
                "options": [],
                "priority": "normal",
                "to_kind": to.kind,
                "asked_by": mine.id,
                "asked_session_id": caller.session_id,
                "placement_id": placement_id,
                "proposal": proposal,
                "while_open": "wait",
                "status": "open",
                "changed_by_credential": caller.credential_id,
                "changed_via": caller.via,
                "created_at": clock.now(),
            }
        )
    )
    emit(
        conn,
        mine.project.id,
        "request_created",
        _audience_of(conn, mine.project.id, to),
        request_view(conn, _row(conn, request_id)),
        actor=caller.actor(mine.id),
        subject=("request", request_id),
    )
    return request_id


def file_proposal(
    conn: Connection,
    project_id: str,
    asked_by: int,
    class_: str,
    title_text: str,
    summary: str,
    proposal: dict[str, Any],
    *,
    to: inbox.Addressee,
    options: list[dict[str, str]],
    while_open: str,
    actor: Actor | None,
    tried: str | None = None,
    task_id: str | None = None,
    takeover_id: str | None = None,
) -> str:
    """A request the hub files on someone's behalf that carries a proposal of a registered
    kind: any class, addressee and options, unlike `file_consent` (§6.19's escalation is a
    `decision` to `trust:admin` with `transfer` and `keep`); returns its id."""
    proposals.check_kind(proposal)
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": project_id,
                "class": class_,
                "title": title_text[:200],
                "summary": summary,
                "tried": tried,
                "options": options,
                "priority": "normal",
                "to_kind": to.kind,
                "to_member": to.member,
                "to_role": to.role,
                "asked_by": asked_by,
                "asked_session_id": actor.session_id if actor else None,
                "task_id": task_id,
                "takeover_id": takeover_id,
                "proposal": proposal,
                "while_open": while_open,
                "status": "open",
                "changed_by_credential": actor.credential_id if actor else None,
                "changed_via": actor.via if actor else None,
                "created_at": clock.now(),
            }
        )
    )
    emit(
        conn,
        project_id,
        "request_created",
        _audience_of(conn, project_id, to),
        request_view(conn, _row(conn, request_id)),
        actor=actor,
        subject=("request", request_id),
    )
    return request_id


# --- personal requests (§7) ---------------------------------------------------------------


def file_personal(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    agent_id: str,
    class_: str,
    title_text: str,
    summary: str,
    *,
    options: list[dict[str, Any]] | None = None,
    task_id: str | None = None,
    proposal: dict[str, Any] | None = None,
) -> str:
    """A request the hub files to the human who owns the agent profile `agent_id`, member
    of the project or not (`to: profile_owner:<agent id>`); returns its id. Nothing else
    creates one, and nobody but the asker sees it through the project.

    It keeps the asker's project in `project_id`, so the project's paths find it for the
    asker and its events have a log. `to_human` is the profile's owner, who never
    changes (§6.3)."""
    if proposal is not None:
        proposals.check_kind(proposal)
    owner = agent_owners.require_owner(conn, agent_id)
    return _file_personal(
        conn,
        mine,
        caller,
        class_,
        title_text,
        summary,
        to_kind="profile_owner",
        to_profile=agent_id,
        to_human=owner,
        options=options,
        task_id=task_id,
        proposal=proposal,
    )


def file_to_human(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    human_id: str,
    title_text: str,
    summary: str,
    proposal: dict[str, Any],
) -> str:
    """A consent request the hub files to a human in person (`to: human:<human id>`,
    §19.4), with the proposal its go applies; personal like `file_personal`'s."""
    proposals.check_kind(proposal)
    return _file_personal(
        conn,
        mine,
        caller,
        "consent",
        title_text,
        summary,
        to_kind="human",
        to_profile=None,
        to_human=human_id,
        proposal=proposal,
    )


def file_to_runner_owner(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    human_id: str,
    title_text: str,
    summary: str,
    *,
    placement_id: str,
) -> str:
    """The consent request of an agent's placement proposal, to the runner's owner in
    person (`to: human:<id>`, §15.6): only that human gives the go, member of the project
    or not. Answered or withdrawn, it settles the placement as the project's request did."""
    return _file_personal(
        conn,
        mine,
        caller,
        "consent",
        title_text,
        summary,
        to_kind="human",
        to_profile=None,
        to_human=human_id,
        placement_id=placement_id,
    )


def file_to_human_outside(
    conn: Connection,
    project_id: str,
    caller: Caller,
    human_id: str,
    title_text: str,
    summary: str,
    proposal: dict[str, Any],
) -> str:
    """A consent request to a human in person, asked by a human who is no member of the
    project (`asked_by_human`): an agent's owner setting its boss across owners (§6.2). It
    carries the project, and no event reaches the asker or anyone else outside it."""
    row = file_human_to_human(
        conn,
        human_id,
        title_text,
        summary,
        proposal,
        asked_by_human=caller.human_id,
        project_id=project_id,
        via=caller.via,
    )
    request_id = str(row.id)
    emit(
        conn,
        project_id,
        "request_created",
        [],
        _payload(row, request_view(conn, row)),
        actor=caller.nonmember_actor(),  # as the line's change it files with (§8.1)
        subject=("request", request_id),
    )
    return request_id


def file_human_to_human(
    conn: Connection,
    human_id: str,
    title_text: str,
    summary: str,
    proposal: dict[str, Any],
    *,
    asked_by_human: str | None,
    project_id: str | None = None,
    org_id: str | None = None,
    via: str | None = None,
) -> Any:
    """A personal consent request from one human to another in person, asked by no member
    (`asked_by_human`), with its notification record; returns the row and emits nothing.
    `file_to_human_outside` carries a project and emits into its log; an organisation's
    invitation (§6.26) carries no project, only `org_id`, and has no log to emit into."""
    proposals.check_kind(proposal)
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": project_id,
                "org_id": org_id,
                "class": "consent",
                "title": title_text[: t.TITLE],  # a project name alone may fill it
                "summary": summary,
                "options": [],
                "priority": "normal",
                "to_kind": "human",
                "to_human": human_id,
                "personal": True,
                "proposal": proposal,
                "asked_by": None,
                "asked_by_human": asked_by_human,
                "while_open": "wait",
                "status": "open",
                "changed_via": via,
                "created_at": clock.now(),
            }
        )
    )
    row = _row(conn, request_id)
    records.personal_request(conn, row)
    return row


def file_org_consent(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    title_text: str,
    summary: str,
    proposal: dict[str, Any],
    *,
    to_human: str,
    org_id: str,
) -> str:
    """A consent request to one owner of an organisation about a project (§6.26): personal,
    with both the project and `org: {id, handle}`, the asker the project's member who started
    the transfer. Returns its id."""
    proposals.check_kind(proposal)
    return _file_personal(
        conn,
        mine,
        caller,
        "consent",
        title_text,
        summary,
        to_kind="human",
        to_profile=None,
        to_human=to_human,
        proposal=proposal,
        org_id=org_id,
    )


def _file_personal(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    class_: str,
    title_text: str,
    summary: str,
    *,
    to_kind: str,
    to_profile: str | None,
    to_human: str,
    options: list[dict[str, Any]] | None = None,
    task_id: str | None = None,
    proposal: dict[str, Any] | None = None,
    org_id: str | None = None,
    placement_id: str | None = None,
) -> str:
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": mine.project.id,
                "org_id": org_id,
                "placement_id": placement_id,
                "class": class_,
                "title": title_text[: t.TITLE],  # a project name alone may fill it
                "summary": summary,
                "options": options or [],
                "priority": "normal",
                "to_kind": to_kind,
                "to_profile": to_profile,
                "to_human": to_human,
                "personal": True,
                "proposal": proposal,
                "asked_by": mine.id,
                "asked_session_id": caller.session_id,
                "task_id": task_id,
                "while_open": "wait",
                "status": "open",
                "changed_by_credential": caller.credential_id,
                "changed_via": caller.via,
                "created_at": clock.now(),
            }
        )
    )
    row = _row(conn, request_id)
    records.personal_request(conn, row)
    emit(
        conn,
        mine.project.id,
        "request_created",
        _asker_audience(conn, row),
        _payload(row, request_view(conn, row)),
        actor=caller.actor(mine.id),
        subject=("request", request_id),
    )
    return request_id


def _preference_edit(conn: Connection, row: Any, body: AnswerIn) -> Any:
    """A preference proposal's go on a stale base is `conflict` before anything is
    answered (§19.4); the human's edit goes into the proposal its settlement applies."""
    from maity_hub import preferences

    edit = (
        {"markdown": body.markdown, "base_version": body.base_version}
        if body.markdown is not None
        else None
    )
    preferences.check_answer(conn, row, body.reply_id, edit)
    if edit is None:
        return row
    conn.execute(
        update(t.request)
        .where(t.request.c.id == row.id)
        .values(proposal={**row.proposal, "edit": edit})
    )
    return _row(conn, row.id)


def _human(caller: Caller) -> None:
    """§2.3: no agent reads, answers or withdraws a personal request on these routes."""
    if caller.kind != "human":
        raise humans_only("a personal request is its human's alone")


def _locked_personal(
    conn: Connection, caller: Caller, request_id: str, *, asker: bool = False
) -> Any:
    """`_personal` under its project's lock, read again after locking, as the project
    routes do: an answer and a withdrawal at once cannot both change it."""
    row = _personal(conn, caller, request_id, asker=asker)
    # The row its kind's settle writes under, before every other lock: an agent's public note
    # takes its profile row first, then the project, as the note's own writes do (§6.3).
    proposals.lock_first(conn, row)
    # An organisation's row before any project's, in the order of their ids (§6.26): the
    # request's own organisation, and the one that owns the project, which a transfer out of
    # it frees.
    wanted = {row.org_id, (row.proposal or {}).get("owner_id")}
    for org_id in sorted(i for i in wanted if isinstance(i, str) and i.startswith("org-")):
        orgs.lock(conn, org_id)
    if row.project_id is not None:
        lock_project(conn, row.project_id)
    elif (
        row.filed_by == "hub"
        and row.org_id is None
        and row.report_id is None
        and row.to_human is not None
    ):
        # The owner's digest (§5.3), found by its shape (hub, no project, no organisation, no
        # report), so a digest filed before the stored lines counts too: the hourly pass
        # withdraws it under the owner's row, and an answer takes the same lock first, never the
        # request's row first. A report's request has the same shape but is refused below.
        records.lock_human(conn, row.to_human)
    return _personal(conn, caller, request_id, asker=asker)


def _personal(conn: Connection, caller: Caller, request_id: str, *, asker: bool = False) -> Any:
    """A personal request addressed to the calling human; any other id is `not_found`. With
    `asker`, also a cross-owner `reports_to` request of the pair the caller is an owner of
    (§6.2): the one they asked as an owner outside the project, and the one addressed to the
    other owner; they read and withdraw it, never answer it."""
    row = conn.execute(
        select(t.request).where(t.request.c.id == request_id, t.request.c.personal.is_(True))
    ).first()
    if row is not None and row.to_human == caller.human_id:
        return row
    pair_owner = (
        row is not None
        and asker
        and _is_cross_owner(row)
        and (row.asked_by_human == caller.human_id or _addressed_in_pair(conn, row, caller))
    )
    if pair_owner:
        return row
    raise not_found()


def _addressed_in_pair(conn: Connection, row: Any, caller: Caller) -> bool:
    """The caller is the addressee of a request of the pair `row` belongs to."""
    named = (row.proposal or {}).get("requests") or []
    return (
        conn.execute(
            select(t.request.c.id).where(
                t.request.c.id.in_(named), t.request.c.to_human == caller.human_id
            )
        ).first()
        is not None
    )


def _scope_project(conn: Connection, row: Any) -> dict[str, Any] | None:
    """The request's project inline, or None for one that concerns an organisation only."""
    return None if row.project_id is None else _project_inline(conn, row.project_id)


def _org_inline_of(conn: Connection, org_id: str) -> dict[str, Any]:
    handle = conn.execute(select(t.org.c.handle).where(t.org.c.id == org_id)).scalar_one()
    return {"id": org_id, "handle": handle}


def _org_inline(conn: Connection, row: Any) -> dict[str, Any] | None:
    """`{id, handle}` of the organisation a personal request concerns (§7, §6.26), else None."""
    return None if row.org_id is None else _org_inline_of(conn, row.org_id)


def _project_inline(conn: Connection, project_id: str) -> dict[str, Any]:
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    return {
        "slug": project.slug,
        "full_name": namespace.full_name(conn, project),
        "name": project.name,
        "state": project.state,
    }


@router.get("/requests/{request_id}")
def get_personal(request_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    _human(caller)
    with engine_of(request).begin() as conn:
        row = _personal(conn, caller, request_id, asker=True)
        # The reading human reviews what a proposal would apply (§19.4), against their
        # current text, which only they see here.
        view = request_view(conn, row, with_proposal=True)
        if (row.proposal or {}).get("kind") == "preferences":
            from maity_hub import preferences

            view["memory_proposal"] = {
                **view["memory_proposal"],
                **preferences.review_view(conn, row),
            }
        return JSONResponse(
            {**view, "project": _scope_project(conn, row), "org": _org_inline(conn, row)}
        )


@router.post("/requests/{request_id}/answer")
def answer_personal(
    request_id: str, body: AnswerIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    _human(caller)
    if body.on_behalf_of is not None:  # only a proxy names one (§2.3), and none answers here
        raise invalid({"on_behalf_of": "proxy_only"})

    def action(conn: Connection) -> idempotency.Outcome:
        row = _locked_personal(conn, caller, request_id)
        _refuse_unless_open(row)
        _refuse_a_report_request(row)
        proposals.require_known(row)
        _check_answer(row, body)
        _step_up_for_a_transfer(conn, request, caller, row, body)
        if (row.proposal or {}).get("kind") == "preferences":
            row = _preference_edit(conn, row, body)
        conversation_id = _talk_allowed(conn, row, caller) if body.talk else None
        member = _member_of(conn, row.project_id, caller.human_id)
        now = clock.now()
        stored = {
            "reply_id": body.reply_id,
            "text": body.text,
            "talk": bool(body.talk),
            "by": caller.human_id,
            "on_behalf_of": None,
            "at": clock.rfc3339(now),
            "conversation_id": conversation_id,
            # Resolved for a member only: a non-member learns nobody's id through it (§6.2).
            "mentions": (
                mentions.resolve(conn, row.project_id, body.text, "text", reader=member)
                if member
                else []
            ),
        }
        done = conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id, t.request.c.status == "open")
            .values(
                status="answered",
                answer=stored,
                answered_by=member.id if member is not None else None,
                answered_at=now,
                changed_by_credential=None,
                changed_via=caller.via,
                **_snapshot(conn, row),
            )
        ).rowcount
        if done != 1:
            _refuse_unless_open(_row(conn, row.id))
        moved = _unblock(conn, row)
        if row.not_listening and caller.human_id is not None:  # the owner's digest (§5.3)
            from maity_hub import not_listening_digest

            not_listening_digest.record_seen(conn, row, caller.human_id)
        actor = caller.actor(member.id) if member is not None else None
        outcome = "go" if body.reply_id == "go" else "no"
        # A placement's consent (§15.6): `go` approves, any other answer refuses. The runner's
        # owner answers it member or not, and acts as the human who is none (§8.1), so the
        # go of a proposed change of spec clears flapping as their restart does (§15.14).
        placements.settle(conn, row, outcome, actor or caller.nonmember_actor(), caller.human_id)
        proposals.settle(
            conn,
            _row(conn, row.id),
            outcome,
            caller.human_id,
            actor,
            reply_id=body.reply_id,
            hub=settings_of(request),
            answerer=caller,
            chat_access=body.chat_access_body(),
        )
        closed = _row(conn, row.id)
        records.personal_request(conn, closed)
        view = request_view(conn, closed)
        if row.project_id is not None:  # an organisation's request has no project's events
            emit(
                conn,
                row.project_id,
                "request_answered",
                _asker_audience(conn, row),
                _payload(row, view),
                actor=caller.actor(member.id) if member is not None else None,
                subject=("request", row.id),
            )
            _status_moved(conn, moved, caller.actor(member.id) if member is not None else None)
        return idempotency.Outcome(200, "request", row.id, view)

    try:
        return idempotency.run(engine_of(request), request, caller, action)
    except proposals.Stale as stale:
        # The go no longer applies (an expired invitation): the request is withdrawn and the
        # kind's own clean-up runs, nothing else changes, as on the project route. Under its
        # project's lock first, as the answer took it: the clean-up of a project's invitation
        # (§3.4) writes the invitation as a revocation does, project before request.
        with events.transaction(engine_of(request)) as conn:
            project_id = conn.execute(
                select(t.request.c.project_id).where(t.request.c.id == stale.request_id)
            ).scalar()
            if project_id is not None:
                lock_project(conn, project_id)
            close_request(conn, stale.request_id, "withdrawn", None, reason=stale.reason)
        raise stale.error from None


@router.post("/requests/{request_id}/withdraw")
def withdraw_personal(
    request_id: str, body: WithdrawIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    _human(caller)

    def action(conn: Connection) -> idempotency.Outcome:
        row = _locked_personal(conn, caller, request_id, asker=True)
        _refuse_unless_open(row)
        _refuse_a_report_request(row)
        member = _member_of(conn, row.project_id, caller.human_id)
        done = conn.execute(
            update(t.request)
            .where(t.request.c.id == row.id, t.request.c.status == "open")
            .values(
                status="withdrawn",
                withdrawn_at=clock.now(),
                withdraw_reason=body.reason,
                changed_by_credential=None,
                changed_via=caller.via,
                **_snapshot(conn, row),
            )
        ).rowcount
        if done != 1:
            _refuse_unless_open(_row(conn, row.id))
        moved = _unblock(conn, row)
        actor = caller.actor(member.id) if member is not None else None
        placements.settle(conn, row, "withdrawn", actor, caller.human_id)
        # A proposal is settled wherever its request closes (`proposals`): the invited
        # human's own withdrawal of an organisation's invitation counts as their no.
        if row.proposal is not None:
            proposals.require_known(row)
            proposals.settle(
                conn,
                _row(conn, row.id),
                "withdrawn",
                None,
                caller.actor(member.id) if member is not None else None,
                answerer=caller,
            )
        closed = _row(conn, row.id)
        records.personal_request(conn, closed)
        view = request_view(conn, closed)
        if row.project_id is not None:
            emit(
                conn,
                row.project_id,
                "request_withdrawn",
                _asker_audience(conn, row),
                _payload(row, view),
                actor=caller.actor(member.id) if member is not None else None,
                subject=("request", row.id),
            )
            _status_moved(conn, moved, caller.actor(member.id) if member is not None else None)
        return idempotency.Outcome(200, "request", row.id, view)

    return idempotency.run(engine_of(request), request, caller, action)


SEEN = [{"id": "seen", "label": "Seen", "detail": None}]


def file_hub_notice(
    conn: Connection,
    project_id: str,
    member_id: int | None,
    agent_id: str,
    title_text: str,
    summary: str | None,
    *,
    task_id: str | None = None,
    claim_notice: dict[str, Any] | None = None,
    proposal: dict[str, Any] | None = None,
    consent: bool = False,
) -> str:
    """A notice the hub files to the owner of agent profile `agent_id` on the agent's
    behalf (`filed_by: hub`, §7): class `info`, one option `seen`, `asked_by` the agent's
    member with no instance, null for a profile that is no member yet (a placement's
    admitted profile, §15.14). Its events reach the owner only, and only when a member. The
    notice of an outsider's claim request carries the card and `claim_notice` (§6.5); the
    notice of a soul change its texts as a `proposal` of its own kind (§19.1).
    `consent`: a `consent` request instead, answered `go` or `no`, whose `proposal` its
    answer settles (a briefing layer of another owner's agent, §6.28)."""
    if proposal is not None:
        proposals.check_kind(proposal)
    owner = agent_owners.require_owner(conn, agent_id)
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": project_id,
                "class": "consent" if consent else "info",
                "title": title_text[: t.TITLE],
                "summary": summary,
                "options": [] if consent else SEEN,
                "priority": "normal",
                "to_kind": "profile_owner",
                "to_profile": agent_id,
                "to_human": owner,
                "personal": True,
                "filed_by": "hub",
                "asked_by": member_id,
                "asked_session_id": None,
                "task_id": task_id,
                "claim_notice": claim_notice,
                "proposal": proposal,
                "while_open": "wait",
                "status": "open",
                "created_at": clock.now(),
            }
        )
    )
    row = _row(conn, request_id)
    records.personal_request(conn, row)
    emit(
        conn,
        project_id,
        "request_created",
        _asker_audience(conn, row),
        _payload(row, request_view(conn, row)),
        subject=("request", request_id),
    )
    return request_id


def update_hub_notice(
    conn: Connection, request_id: str, title_text: str, summary: str, proposal: dict[str, Any]
) -> bool:
    """Rewrite a hub notice that is still open in place (§19.1: a further soul version before
    the owner has seen the notice): its title, summary and proposal. No event and no record:
    the owner was told once and reads the current state when they open it. False when it is
    no longer open (seen or withdrawn since it was read); the caller then files a new one."""
    proposals.check_kind(proposal)
    done = conn.execute(
        update(t.request)
        .where(t.request.c.id == request_id, t.request.c.status == "open")
        .values(title=title_text[: t.TITLE], summary=summary, proposal=proposal)
    ).rowcount
    return bool(done == 1)


def file_lapse(
    conn: Connection,
    project_id: str,
    title_text: str,
    proposal: dict[str, Any],
    *,
    to: inbox.Addressee,
    options: list[dict[str, str]],
    task_id: str,
    claim_request_id: str,
    humans_only: bool,
) -> str:
    """The `decision` request a waiting claim request of an outsider's agent files to
    `trust:admin` once it waited past the window (§6.5, "The lapse"): `filed_by: hub`, no
    asker, `claim_request_id` set, `while_open: proceed_provisionally`, its two replies
    settled by the proposal's kind (`claim_requests`)."""
    proposals.check_kind(proposal)
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": project_id,
                "class": "decision",
                "title": title_text[: t.TITLE],
                "summary": None,
                "options": options,
                "priority": "normal",
                "to_kind": to.kind,
                "to_member": to.member,
                "to_role": to.role,
                "filed_by": "hub",
                "asked_by": None,
                "asked_session_id": None,
                "task_id": task_id,
                "claim_request_id": claim_request_id,
                "proposal": proposal,
                "humans_only": humans_only,
                "while_open": "proceed_provisionally",
                "status": "open",
                "created_at": clock.now(),
            }
        )
    )
    emit(
        conn,
        project_id,
        "request_created",
        _audience_of(conn, project_id, to),
        request_view(conn, _row(conn, request_id)),
        subject=("request", request_id),
    )
    return request_id


def file_hub_digest(
    conn: Connection, human_id: str, title_text: str, summary: str, lines: list[dict[str, Any]]
) -> str:
    """The owner's digest of agent instances that are away (§5.3): a personal request to the
    human in person, `filed_by: hub`, class `info`, one option `seen`, with no asker, no
    project and no organisation, and the lines it shows (`not_listening`), which `seen`
    records. Without a project it has no events; the human hears of it through its record,
    as of an organisation's invitation."""
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": None,
                "org_id": None,
                "class": "info",
                "title": title_text[: t.TITLE],
                "summary": summary,
                "options": SEEN,
                "priority": "normal",
                "to_kind": "human",
                "to_human": human_id,
                "personal": True,
                "filed_by": "hub",
                "asked_by": None,
                "asked_by_human": None,
                "asked_session_id": None,
                "while_open": "wait",
                "status": "open",
                "not_listening": lines,
                "created_at": clock.now(),
            }
        )
    )
    records.personal_request(conn, _row(conn, request_id))
    return request_id


def file_hub_report(conn: Connection, human_id: str, report_id: str, title_text: str) -> str:
    """The instance admin's request about a new abuse report (§16.8): a personal request to
    the admin in person, `filed_by: hub`, class `info`, with no options and so no replies, no
    asker, no project and no organisation. It cannot be answered or withdrawn by the admin
    (`resolve_the_report`); `withdraw_report_request` closes it with its report. Without a
    project it has no events; the admin hears of it through its record, mailed by the
    `inbox` mode."""
    request_id = new_id("request")
    conn.execute(
        insert(t.request).values(
            {
                "id": request_id,
                "project_id": None,
                "org_id": None,
                "class": "info",
                "title": title_text[: t.TITLE],
                "summary": None,
                "options": [],
                "priority": "normal",
                "to_kind": "human",
                "to_human": human_id,
                "personal": True,
                "filed_by": "hub",
                "asked_by": None,
                "asked_by_human": None,
                "asked_session_id": None,
                "while_open": "wait",
                "status": "open",
                "report_id": report_id,
                "humans_only": True,
                "created_at": clock.now(),
            }
        )
    )
    records.personal_request(conn, _row(conn, request_id))
    return request_id


def withdraw_report_request(conn: Connection, report_id: str, reason: str) -> None:
    """Withdraw the open report request of `report_id`, if any (§16.8): `resolved` or
    `expired`."""
    found = conn.execute(
        select(t.request.c.id).where(
            t.request.c.report_id == report_id, t.request.c.status == "open"
        )
    ).scalars()
    for request_id in list(found):
        close_request(conn, request_id, "withdrawn", None, reason=reason)


def withdraw_hub_notice(conn: Connection, request_id: str | None, reason: str) -> None:
    """Withdraw a hub notice that is still open; one already answered or withdrawn by its
    owner stays as it is."""
    if request_id is None:
        return
    row = _row(conn, request_id)
    done = conn.execute(
        update(t.request)
        .where(t.request.c.id == request_id, t.request.c.status == "open")
        .values(
            status="withdrawn",
            withdrawn_at=clock.now(),
            withdraw_reason=reason,
            changed_by_credential=None,
            **_snapshot(conn, row),
        )
    ).rowcount
    if done != 1:
        return
    closed = _row(conn, request_id)
    records.personal_request(conn, closed)
    emit(
        conn,
        row.project_id,
        "request_withdrawn",
        _asker_audience(conn, row),
        _payload(row, request_view(conn, closed)),
        subject=("request", request_id),
    )


def _foreign_asker(row: Any, mine: Membership) -> bool:
    """The caller asked for a change of another owner's agent: they withdraw it, the owner
    answers it (§6.2, "Another owner's agent")."""
    return (row.proposal or {}).get("kind") == foreign_agent.KIND and inbox.is_asker(row, mine)


def _is_cross_owner(row: Any) -> bool:
    return (row.proposal or {}).get("kind") == cross_owner.KIND


def _asker_matches(conn: Connection, row: Any, caller: Caller, asked_by: str) -> bool:
    """`asked_by` of a personal request: a member id, or `me` for a request the caller asked
    themselves as an owner outside the project (§7). Its SQL twin is `_personal_asker`,
    which `GET /requests` filters by; this stays the readable rule (`_personal_inbox`)."""
    asker = principal_id(conn, row.asked_by) if row.asked_by is not None else row.asked_by_human
    return asker == asked_by or (asked_by == "me" and asker == caller.human_id)


def _personal_inbox(
    conn: Connection,
    caller: Caller,
    *,
    status: str,
    class_: str | None,
    asked_by: str | None,
    to: str,
) -> list[dict[str, Any]]:
    """The personal requests addressed to the caller, for `GET /requests` (§7)."""
    if to not in ("me", "all"):
        return []  # addressed to the caller, never to a member, role or the owner
    # Addressed to the caller, or a cross-owner `reports_to` request they asked as an owner
    # outside the project (§7): no one else's, whatever else carries `asked_by_human`.
    query = select(t.request).where(
        t.request.c.personal.is_(True),
        (t.request.c.to_human == caller.human_id) | (t.request.c.asked_by_human == caller.human_id),
    )
    if status != "all":
        query = query.where(t.request.c.status.in_([s for s in status.split(",") if s]))
    if class_ is not None:
        query = query.where(t.request.c["class"] == class_)
    rows = [
        row
        for row in conn.execute(query).all()
        if (row.to_human == caller.human_id or _is_cross_owner(row))
        and (asked_by is None or _asker_matches(conn, row, caller, asked_by))
    ]
    inline = {p: _project_inline(conn, p) for p in {r.project_id for r in rows if r.project_id}}
    orgs_inline = {o: _org_inline_of(conn, o) for o in {r.org_id for r in rows if r.org_id}}
    return _entries(
        conn,
        rows,
        lambda row: {
            "project": inline.get(row.project_id) if row.project_id else None,
            "org": orgs_inline.get(row.org_id) if row.org_id else None,
        },
    )
